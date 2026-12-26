"""Downloads NSE's public end-of-day files to this computer, one at a time, and keeps what is needed."""
from __future__ import annotations

import csv
import gzip
import io
import os
import sqlite3
import ssl
import subprocess
import time
import urllib.error
import urllib.request
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

from calc import now_ist

AGENT = "indian-market-skills/1 (personal research)"
HOST = "https://nsearchives.nseindia.com"
URLS = {
    "shares": HOST + "/products/content/sec_bhavdata_full_{:%d%m%Y}.csv",
    "indices": HOST + "/content/indices/ind_close_all_{:%d%m%Y}.csv",
    "fo": HOST + "/content/fo/BhavCopy_NSE_FO_0_0_0_{:%Y%m%d}_F_0000.csv.zip",
}
DATED = {"shares": ("DATE1", "%d-%b-%Y"), "indices": ("Index Date", "%d-%m-%Y"), "fo": ("TradDt", "%Y-%m-%d")}
FIRST_DAY = date(2020, 7, 1)  # the exchange has no shares file in this format before mid-2020
PUBLISHED_AFTER = 18  # hour, IST
PAUSE = 1.0  # seconds between requests to the exchange
KEEP_FO_DAYS = 5
MEMBERS = {"nifty50": "ind_nifty50list.csv", "niftynext50": "ind_niftynext50list.csv", "nifty500": "ind_nifty500list.csv"}
SERIES = ("SM", "ST", "BZ", "BE", "EQ")  # later wins if a share appears twice

SCHEMA = """
create table if not exists shares(s text, d text, o real, h real, l real, c real, p real, v real, t real, dq real, primary key(s, d)) without rowid;
create table if not exists indices(s text, d text, c real, p real, pct real, pe real, pb real, primary key(s, d)) without rowid;
create table if not exists fo(s text, d text, x text, k real, cp text, c real, p real, settle real, spot real, oi integer, doi integer, v integer, lot integer, primary key(s, d, x, k, cp)) without rowid;
create table if not exists days(kind text, d text, found integer, primary key(kind, d)) without rowid;
create table if not exists members(list text, s text, name text, industry text, at text, primary key(list, s)) without rowid;
create table if not exists files(url text primary key, body blob, at real) without rowid;
"""


class Unavailable(Exception):
    pass


class NotFound(Exception):
    pass


def number(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def fetch(url: str, timeout=25) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept": "*/*"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            return answer.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise NotFound(url) from None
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
    if code == b"404":
        raise NotFound(url)
    if done.returncode or code != b"200":
        raise Unavailable(f"could not fetch {url}: {done.stderr.decode(errors='replace').strip() or 'HTTP ' + code.decode()}")
    return body


def rows(content: bytes, needed: set):
    if content[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            content = z.read(z.namelist()[0])
    elif content[:2] == b"\x1f\x8b":
        content = gzip.decompress(content)
    text = content.decode("utf-8", errors="replace")
    # Some files open with a title or a disclaimer before the column names.
    lines = text.splitlines()
    top = next((i for i, x in enumerate(lines[:5]) if all(n in x for n in needed)), 0)
    reader = csv.DictReader(lines[top:], skipinitialspace=True)
    reader.fieldnames = [n.strip() for n in reader.fieldnames or []]
    missing = needed - set(reader.fieldnames or [])
    if missing:
        raise Unavailable(f"the exchange changed its file format: no column {', '.join(sorted(missing))}")
    return reader


class Store:
    def __init__(self, folder=None, get=fetch, budget=85.0, pause=PAUSE, now=None):
        base = Path(folder or os.environ.get("INDIAN_MARKETS_HOME") or Path.home() / ".cache" / "indian-markets")
        base.mkdir(parents=True, exist_ok=True)
        self.path = base / "market.db"
        self.db = sqlite3.connect(self.path, timeout=30)
        self.db.executescript(SCHEMA)
        self.get, self.pause, self.now = get, pause, now or now_ist()
        self.deadline, self.last = time.monotonic() + budget, 0.0
        self.waiting: list = []  # what a further run would still fetch
        self.unpublished: list = []
        self.own = None  # the user's records, if a command opened them

    def close(self):
        self.db.close()
        if self.own:
            self.own.close()

    # ------------------------------------------------------------ downloading

    def _fetch(self, url):
        time.sleep(max(0.0, self.last + self.pause - time.monotonic()))
        self.last = time.monotonic()
        return self.get(url)

    def newest(self) -> date:
        today = self.now.date()
        return today if self.now.hour >= PUBLISHED_AFTER else today - timedelta(days=1)

    def load(self, kind: str, sessions: int, end: date | None = None):
        """Make sure the last `sessions` trading days up to `end` are stored, newest first."""
        end = min(end or self.newest(), self.newest())
        self._special_sessions(kind)
        known = dict(self.db.execute("select d, found from days where kind = ?", (kind,)))
        day, have, misses = end, 0, 0
        while have < sessions and day >= FIRST_DAY:
            state = known.get(day.isoformat())
            if state is None and day.weekday() < 5:
                if time.monotonic() > self.deadline:
                    self.waiting.append({"kind": kind, "have": have, "want": sessions})
                    break
                state = self._one(kind, day)
                misses = 0 if state else misses + 1
                if misses > 8:
                    raise Unavailable(f"no {kind} file for eight weekdays before {end}. The exchange may have moved its files.")
            have += state or 0
            day -= timedelta(days=1)
        self._special_sessions(kind)

    def _one(self, kind, day):
        try:
            content = self._fetch(URLS[kind].format(day))
            # On some holidays the exchange serves the previous session's file under the holiday's name.
            column, form = DATED[kind]
            first = next(iter(rows(content, {column})), None)
            if first is None or datetime.strptime(first[column].strip(), form).date() != day:
                raise NotFound(day)
        except NotFound:
            if (self.now.date() - day).days > 4:
                self.db.execute("insert or replace into days values(?, ?, 0)", (kind, day.isoformat()))
                self.db.commit()
            else:
                self.unpublished.append(day.isoformat())
            return 0
        with self.db:
            getattr(self, "_save_" + kind)(day.isoformat(), content)
            self.db.execute("insert or replace into days values(?, ?, 1)", (kind, day.isoformat()))
        return 1

    def _special_sessions(self, kind):
        """The exchange sometimes trades at a weekend. The next day's 'previous close' gives it away."""
        if kind == "fo":
            return
        names = ("Nifty 50",) if kind == "indices" else ("RELIANCE", "TCS", "INFY", "ITC", "SBIN")
        marks = ",".join("?" * len(names))
        wrong: dict = {}
        before: dict = {}
        for s, d, c, p in self.db.execute(f"select s, d, c, p from {kind} where s in ({marks}) order by s, d", names):
            if s in before and p and abs(p - before[s][1]) > 0.06:
                wrong.setdefault((before[s][0], d), []).append(s)
            before[s] = (d, c)
        known = {d for (d,) in self.db.execute("select d from days where kind = ?", (kind,))}
        for (a, b), who in wrong.items():
            day = date.fromisoformat(a) + timedelta(days=1)
            while len(who) * 2 > len(names) and day < date.fromisoformat(b) and time.monotonic() < self.deadline + 15:
                if day.weekday() >= 5 and day.isoformat() not in known:
                    self._one(kind, day)
                day += timedelta(days=1)

    def _save_shares(self, d, content):
        keys = ("OPEN_PRICE", "HIGH_PRICE", "LOW_PRICE", "CLOSE_PRICE", "PREV_CLOSE", "TTL_TRD_QNTY", "TURNOVER_LACS", "DELIV_QTY")
        found = [r for r in rows(content, {"SYMBOL", "SERIES", *keys}) if r["SERIES"] in SERIES and number(r["CLOSE_PRICE"])]
        found.sort(key=lambda r: SERIES.index(r["SERIES"]))
        out = []
        for r in found:
            o, h, l, c, p, v, lakh, dq = (number(r[k]) for k in keys)
            out.append((r["SYMBOL"], d, o, h, l, c, p, v, lakh and lakh * 1e5, dq))
        self.db.executemany("insert or replace into shares values(?,?,?,?,?,?,?,?,?,?)", out)

    def _save_indices(self, d, content):
        need = {"Index Name", "Closing Index Value", "Points Change", "Change(%)", "P/E", "P/B"}
        out = []
        for r in rows(content, need):
            c, change = number(r["Closing Index Value"]), number(r["Points Change"])
            if c:
                out.append((r["Index Name"].strip(), d, c, c - change if change is not None else None, number(r["Change(%)"]), number(r["P/E"]), number(r["P/B"])))
        self.db.executemany("insert or replace into indices values(?,?,?,?,?,?,?)", out)

    def _save_fo(self, d, content):
        need = {"TckrSymb", "XpryDt", "StrkPric", "OptnTp", "ClsPric", "PrvsClsgPric", "SttlmPric", "UndrlygPric", "OpnIntrst", "ChngInOpnIntrst", "TtlTradgVol", "NewBrdLotQty"}
        out = []
        for r in rows(content, need):
            cp = r["OptnTp"].strip()
            cp = cp if cp in ("CE", "PE") else ""
            whole = [int(number(r[k]) or 0) for k in ("OpnIntrst", "ChngInOpnIntrst", "TtlTradgVol", "NewBrdLotQty")]
            money = [number(r[k]) for k in ("ClsPric", "PrvsClsgPric", "SttlmPric", "UndrlygPric")]
            out.append((r["TckrSymb"], d, r["XpryDt"], (number(r["StrkPric"]) or 0.0) if cp else 0.0, cp, *money, *whole))
        self.db.executemany("insert or replace into fo values(?,?,?,?,?,?,?,?,?,?,?,?,?)", out)
        old = [x for (x,) in self.db.execute("select distinct d from days where kind = 'fo' and found = 1 order by d desc")]
        for x in [y for y in old if y != d][KEEP_FO_DAYS - 1:]:
            self.db.execute("delete from fo where d = ?", (x,))
            self.db.execute("delete from days where kind = 'fo' and d = ?", (x,))

    def small(self, url: str, hours: float) -> bytes:
        """A small file, kept for `hours` so that repeated questions do not fetch it again."""
        kept = self.db.execute("select body, at from files where url = ?", (url,)).fetchone()
        if kept and 0 <= self.now.timestamp() - kept[1] < hours * 3600:
            return kept[0]
        body = self._fetch(url)
        with self.db:
            self.db.execute("delete from files where at < ?", (self.now.timestamp() - 30 * 86400,))
            self.db.execute("insert or replace into files values(?, ?, ?)", (url, body, self.now.timestamp()))
        return body

    def listing(self) -> dict:
        """{symbol: (company, isin)} for every share on NSE's main board."""
        found = rows(self.small(HOST + "/content/equities/EQUITY_L.csv", 7 * 24), {"SYMBOL", "NAME OF COMPANY", "ISIN NUMBER"})
        return {r["SYMBOL"].strip(): (r["NAME OF COMPANY"].strip(), r["ISIN NUMBER"].strip()) for r in found}

    def members(self, name: str) -> list:
        """[(symbol, company, industry)] of an index today. Refreshed weekly."""
        if name not in MEMBERS:
            raise ValueError(f"unknown list {name!r}. Use {', '.join(MEMBERS)}, or symbols separated by commas")
        stored = self.db.execute("select s, name, industry, at from members where list = ? order by s", (name,)).fetchall()
        fresh = stored and (self.now.date() - date.fromisoformat(stored[0][3])).days < 7
        if not fresh:
            try:
                found = [
                    (name, r["Symbol"].strip(), r["Company Name"].strip(), r["Industry"].strip(), self.now.date().isoformat())
                    for r in rows(self._fetch(f"{HOST}/content/indices/{MEMBERS[name]}"), {"Symbol", "Company Name", "Industry"})
                ]
                with self.db:
                    self.db.execute("delete from members where list = ?", (name,))
                    self.db.executemany("insert into members values(?,?,?,?,?)", found)
                stored = [r[1:] for r in found]
            except (Unavailable, NotFound):
                if not stored:
                    raise Unavailable(f"could not download the {name} list") from None
        return [r[:3] for r in stored]

    # ------------------------------------------------------------ reading

    def table(self, sql, args=()):
        cursor = self.db.execute(sql, args)
        names = [c[0] for c in cursor.description]
        return [dict(zip(names, r)) for r in cursor]

    def last_day(self, kind, end: date | None = None):
        found = self.db.execute("select max(d) from days where kind = ? and found = 1 and d <= ?", (kind, (end or date(9999, 1, 1)).isoformat())).fetchone()[0]
        return found

    def recent_days(self, kind, sessions, end):
        return [d for (d,) in self.db.execute("select d from days where kind = ? and found = 1 and d <= ? order by d desc limit ?", (kind, end, sessions))][::-1]
