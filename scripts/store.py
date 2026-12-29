"""Keeps the user's own Upstox prices on this computer, and fetches only what is missing."""
from __future__ import annotations

import gzip
import json
import os
import sqlite3
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

import live as broker
from calc import IST, now_ist

AGENT = "vj-market/2 (personal research)"
INSTRUMENTS = "https://assets.upstox.com/market-quote/instruments/exchange/{}.json.gz"
NIFTY = broker.INDEX_KEYS["NIFTY"]
SHARE_TYPES = {"NSE": ("EQ", "BE", "BZ", "SM", "ST"), "BSE": ("A", "B", "T", "X", "XT", "Z", "M", "MT")}
SETTLED = (16, 5)  # IST. By then the closing session is over and the day's figures are final
KEEP = 730  # days of history fetched at once; one request brings up to ten years, so asking for less saves nothing
AT_ONCE, GAP, PER_MINUTE = 8, 0.03, 450  # Upstox allows 50 requests a second and 500 a minute

SCHEMA = """
create table if not exists candles(k text, d text, o real, h real, l real, c real, v real, oi real, primary key(k, d)) without rowid;
create table if not exists got(k text primary key, first text, at real) without rowid;
create table if not exists files(name text primary key, body blob, at real) without rowid;
"""


class Unavailable(Exception):
    pass


def number(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def fetch(url: str, timeout=25) -> bytes:
    """A public page or file. Nothing about the user is sent."""
    request = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept": "*/*"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            return answer.read()
    except urllib.error.HTTPError as e:
        raise Unavailable(f"{url} answered HTTP {e.code}. Wait a few minutes before trying again.") from None
    except (urllib.error.URLError, OSError) as e:
        # Some Python installs on macOS have no certificate list. curl has the system's own.
        if isinstance(getattr(e, "reason", e), ssl.SSLCertVerificationError):
            return _curl(url, timeout)
        raise Unavailable(f"could not reach {url}: {getattr(e, 'reason', e)}") from None


def _curl(url, timeout):
    try:
        done = subprocess.run(["curl", "-sSL", "-A", AGENT, "-m", str(timeout), "-w", "%{http_code}", url], capture_output=True)
    except FileNotFoundError:
        raise Unavailable("this Python has no certificate list and curl is not installed") from None
    code, body = done.stdout[-3:], done.stdout[:-3]
    if done.returncode or code != b"200":
        raise Unavailable(f"could not fetch {url}: {done.stderr.decode(errors='replace').strip() or 'HTTP ' + code.decode()}")
    return body


def broker_time(value):
    try:
        if str(value).isdigit():
            return datetime.fromtimestamp(int(value) / 1000, IST)
        return datetime.fromisoformat(value).astimezone(IST)
    except (TypeError, ValueError):
        return None


class Store:
    def __init__(self, folder=None, get=None, fetch=fetch, now=None):
        base = Path(folder or os.environ.get("INDIAN_MARKETS_HOME") or Path.home() / ".cache" / "indian-markets")
        base.mkdir(parents=True, exist_ok=True)
        self.path = base / "prices.db"
        self.db = sqlite3.connect(self.path, timeout=30)
        self.db.executescript(SCHEMA)
        self.get, self.fetch, self.now = get or broker.get, fetch, now or now_ist()
        self.asked, self.gate = deque(), threading.Lock()
        self.quotes: dict = {}  # what the market showed during this command
        self.lists: dict = {}
        self.failed: set = set()
        self.own = None  # the user's records, if a command opened them

    def close(self):
        self.db.close()
        if self.own:
            self.own.close()

    # ------------------------------------------------------------ asking

    def ask(self, path, **query):
        """One request to Upstox, kept under its limits."""
        with self.gate:
            now = time.monotonic()
            while self.asked and now - self.asked[0] > 60:
                self.asked.popleft()
            wait = max(self.asked[-1] + GAP - now if self.asked else 0, self.asked[0] + 60 - now if len(self.asked) >= PER_MINUTE else 0, 0)
            if wait:
                time.sleep(wait)
            self.asked.append(time.monotonic())
        return self.get(path, **query)

    def together(self, work, items):
        """[(item, result or the error)], several at a time."""
        def one(item):
            try:
                return item, work(item)
            except (broker.LiveError, Unavailable) as e:
                return item, e
        items = list(items)
        if len(items) < 2:
            return [one(i) for i in items]
        with ThreadPoolExecutor(AT_ONCE) as pool:
            return list(pool.map(one, items))

    def morning(self):
        """Upstox updates its lists and history overnight, so what was fetched before the last 8 am is out of date."""
        at = self.now.replace(hour=8, minute=0, second=0, microsecond=0)
        return (at if self.now >= at else at - timedelta(days=1)).timestamp()

    def kept(self, name, hours, make):
        """A small JSON answer, reused for `hours`, or until 8 am if hours is None."""
        row = self.db.execute("select body, at from files where name = ?", (name,)).fetchone()
        now = self.now.timestamp()
        if row and row[1] <= now and (row[1] >= self.morning() if hours is None else now - row[1] < hours * 3600):
            return json.loads(row[0])
        made = make()
        with self.db:
            self.db.execute("delete from files where at < ?", (now - 30 * 86400,))
            self.db.execute("insert or replace into files values(?, ?, ?)", (name, json.dumps(made), now))
        return made

    def small(self, url: str, hours: float) -> bytes:
        return self.kept(url, hours, lambda: self.fetch(url).decode("utf-8", errors="replace")).encode()

    # ------------------------------------------------------------ what is listed

    def listed(self, exchange="NSE") -> dict:
        """Shares, futures and options on one exchange, from the public list Upstox updates each morning."""
        if exchange not in self.lists:
            self.lists[exchange] = self.kept(f"listed {exchange}", None, lambda: self._listed(exchange))
        return self.lists[exchange]

    def _listed(self, exchange):
        try:
            rows = json.loads(gzip.decompress(self.fetch(INSTRUMENTS.format(exchange))))
        except (OSError, ValueError):
            raise Unavailable("Upstox's list of shares and contracts could not be read") from None
        shares, futures, options, keys = {}, {}, {}, {}
        for r in rows:
            kind, segment = r.get("instrument_type"), r.get("segment")
            if segment == f"{exchange}_EQ" and kind in SHARE_TYPES[exchange]:
                shares[r["trading_symbol"]] = [r["name"], r["isin"], r["instrument_key"]]
            elif segment == f"{exchange}_FO":
                u, x = r["underlying_symbol"], broker_time(r["expiry"]).date().isoformat()
                keys[u] = r["underlying_key"]
                if kind == "FUT":
                    futures.setdefault(u, []).append([x, r["instrument_key"], int(r["lot_size"])])
                else:
                    options.setdefault(u, {})[x] = [int(r["lot_size"]), bool(r.get("weekly"))]
        if not shares:
            raise Unavailable("Upstox changed the form of its list of shares")
        return {"shares": shares, "futures": {u: sorted(f) for u, f in futures.items()}, "options": options, "keys": keys}

    def share(self, symbol):
        """[name, isin, key] of a share on NSE, or on BSE if NSE does not have it."""
        return self.listed()["shares"].get(symbol) or self.listed("BSE")["shares"].get(symbol)

    def key(self, symbol):
        found = broker.INDEX_KEYS.get(symbol)
        if not found and "|" in symbol:
            return symbol
        return found or (self.share(symbol) or [None] * 3)[2]

    def contracts(self, underlying):
        """The exchange list that holds this underlying's futures and options."""
        nse = self.listed()
        return nse if underlying in nse["keys"] else self.listed("BSE") if underlying in broker.INDEX_KEYS else None

    def fo_shares(self):
        nse = self.listed()
        return sorted(u for u in nse["futures"] if u in nse["shares"])

    # ------------------------------------------------------------ prices

    def latest(self, keys) -> dict:
        """{instrument key: the newest quote}. One request covers 500."""
        want = [k for k in dict.fromkeys(keys) if k not in self.quotes]
        for i in range(0, len(want), 500):
            for q in self.ask("/v2/market-quote/quotes", instrument_key=",".join(want[i:i + 500])).values():
                try:
                    bar, book, moved = q.get("ohlc") or {}, q.get("depth") or {}, q.get("net_change")
                    price = float(q["last_price"])
                    self.quotes[q["instrument_token"]] = {
                        "price": price, "before": price - moved if moved is not None else None, "o": bar.get("open"), "h": bar.get("high"), "l": bar.get("low"), "v": q.get("volume"),
                        "average": q.get("average_price"), "oi": q.get("oi"), "at": broker_time(q.get("last_trade_time")) or broker_time(q.get("timestamp")),
                        "bid": next((x["price"] for x in book.get("buy", []) if x.get("price")), None), "offer": next((x["price"] for x in book.get("sell", []) if x.get("price")), None),
                        "lower": q.get("lower_circuit_limit"), "upper": q.get("upper_circuit_limit"),
                    }
                except (KeyError, TypeError, ValueError):
                    raise broker.LiveError("Upstox sent a quote in a form this tool does not know") from None
        return {k: self.quotes[k] for k in keys if k in self.quotes}

    def newest(self) -> date:
        """The latest day whose figures can be final."""
        today = self.now.date()
        return today if (self.now.hour, self.now.minute) >= SETTLED else today - timedelta(days=1)

    def load(self, keys, first: date):
        """Make sure daily candles from `first` are stored. Fetched again each morning, because a split changes the past."""
        keys = [k for k in dict.fromkeys([NIFTY, *keys])]
        have = {k: (f, at) for k, f, at in self.db.execute("select k, first, at from got")}
        first = min(first, self.now.date() - timedelta(days=KEEP))
        want = [k for k in keys if k not in have or have[k][1] < self.morning() or have[k][0] > first.isoformat()]

        def one(key):
            start = min(first.isoformat(), have.get(key, ("9999",))[0])
            answer, end = [], self.now.date()
            while end.isoformat() >= start:  # ten years at most in one request
                begin = max(date.fromisoformat(start), end - timedelta(days=3600))
                answer += self.ask(f"/v3/historical-candle/{key}/days/1/{end}/{begin}").get("candles") or []
                end = begin - timedelta(days=1)
            return start, answer
        failed = {}
        for key, got in self.together(one, want):
            if isinstance(got, Exception):
                failed[key] = got
                continue
            today = self.now.date().isoformat()
            rows = [(key, c[0][:10], *map(float, c[1:5]), c[5], c[6] if len(c) > 6 else None) for c in got[1] if c[0][:10] < today and c[4]]
            with self.db:
                self.db.execute("delete from candles where k = ?", (key,))
                self.db.executemany("insert or replace into candles values(?,?,?,?,?,?,?,?)", rows)
                self.db.execute("insert or replace into got values(?, ?, ?)", (key, got[0], self.now.timestamp()))
        if failed and (NIFTY in failed or len(failed) == len(want)):
            raise next(iter(failed.values()))
        return failed

    def bars(self, key, first: str, end: str) -> list:
        """Stored candles, plus the newest finished session if the history does not have it yet."""
        out = [dict(zip("dohlcv", r)) for r in self.db.execute("select d, o, h, l, c, v from candles where k = ? and d between ? and ? order by d", (key, first, end))]
        if out and out[-1]["d"] >= end:
            return out
        q = self.latest([key]).get(key)
        if q and q["at"] and q["o"]:
            d = q["at"].date().isoformat()
            if (out[-1]["d"] if out else "") < d <= end and d <= self.newest().isoformat():
                out.append({"d": d, "o": q["o"], "h": q["h"], "l": q["l"], "c": q["price"], "v": q["v"]})
        return out

    def days(self, sessions, end: date | None = None) -> list:
        """The last trading days up to `end`, taken from the Nifty 50, oldest first."""
        last = min(end or self.newest(), self.newest())
        first = last - timedelta(days=int(sessions * 1.5) + 15)
        self.load([], first)
        return [b["d"] for b in self.bars(NIFTY, first.isoformat(), last.isoformat())][-sessions:]
