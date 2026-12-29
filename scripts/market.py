#!/usr/bin/env python3
"""Indian market data and calculations for the skills in this plugin. Prints JSON.

Needs only Python 3.9 or later. Run with --help for the commands.
"""
from __future__ import annotations

import argparse
import html
import json
import math
import re
import sqlite3
import sys
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import calc  # noqa: E402
import live as broker  # noqa: E402
import mine  # noqa: E402
from store import KEEP, Store, Unavailable, broker_time, number  # noqa: E402

BENCHMARK, BENCHMARK_KEY = "Nifty 50", broker.INDEX_KEYS["NIFTY"]
UPSTOX = ["Upstox, your own account"]
HEADLINE = {n: f"NSE_INDEX|{k}" for n, k in {
    BENCHMARK: "Nifty 50", "Nifty Bank": "Nifty Bank", "Nifty Next 50": "Nifty Next 50", "Nifty Midcap 100": "NIFTY MIDCAP 100", "Nifty Smallcap 100": "NIFTY SMLCAP 100", "Nifty 500": "Nifty 500", "India VIX": "India VIX",
}.items()}
HEADLINE["Sensex"] = broker.INDEX_KEYS["SENSEX"]
SECTORS = {n: f"NSE_INDEX|{k}" for n, k in {
    "Nifty Bank": "Nifty Bank", "Nifty Private Bank": "Nifty Pvt Bank", "Nifty PSU Bank": "Nifty PSU Bank", "Nifty Financial Services": "Nifty Fin Service", "Nifty IT": "Nifty IT", "Nifty Auto": "Nifty Auto",
    "Nifty Pharma": "Nifty Pharma", "Nifty Healthcare": "NIFTY HEALTHCARE", "Nifty FMCG": "Nifty FMCG", "Nifty Metal": "Nifty Metal", "Nifty Energy": "Nifty Energy", "Nifty Oil & Gas": "NIFTY OIL AND GAS",
    "Nifty Realty": "Nifty Realty", "Nifty Infrastructure": "Nifty Infra", "Nifty Media": "Nifty Media", "Nifty Consumer Durables": "NIFTY CONSR DURBL",
}.items()}
WORLD = {"Gift Nifty": "GLOBAL_INDEX|SGX NIFTY", "S&P 500": "GLOBAL_INDEX|^GSPC", "Dow Jones": "GLOBAL_INDEX|^DJI", "Nikkei 225": "GLOBAL_INDEX|^N225", "Hang Seng": "GLOBAL_INDEX|^HSI"}
FEEDS = {
    "economic_times": "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms",
    "mint": "https://www.livemint.com/rss/markets",
}
REGULATORS = {"sebi": "https://www.sebi.gov.in/sebirss.xml", "rbi": "https://www.rbi.org.in/pressreleases_rss.xml"}
GAP_DOWN, GAP_UP = 0.82, 1.25
SPLITS = (1 / 2, 1 / 3, 1 / 4, 1 / 5, 1 / 6, 1 / 10, 1 / 20)


class Problem(Exception):
    """The question cannot be answered as asked. The message says why."""


def tidy(x):
    if isinstance(x, dict):
        return {k: tidy(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [tidy(v) for v in x]
    if isinstance(x, float):
        return None if math.isnan(x) or math.isinf(x) else round(x, 2 if abs(x) >= 10 else 4)
    return x if isinstance(x, (str, int, bool)) or x is None else float(x)


def change(now, then):
    return (now / then - 1) * 100 if now is not None and then else None


def symbol_of(text):
    s = text.upper().strip().replace("NSE:", "").split(":")[0].replace(".NS", "")
    return {"NIFTY50": "NIFTY", "NIFTY 50": "NIFTY", "BANK NIFTY": "BANKNIFTY", "NIFTY BANK": "BANKNIFTY"}.get(s, s)


def bars_for(store, symbol, sessions, end=None):
    """(bars, notes). Upstox adjusts past prices for splits and bonuses; this looks for anything it missed.

    An opening gap close to a common split ratio is adjusted for. Any other very large gap cuts the
    history there, because it could be a demerger, a rights issue or a real fall.
    """
    days, key = store.days(sessions, end), store.key(symbol)
    if not days or not key:
        return [], []
    store.load([key], date.fromisoformat(days[0]))
    bars = store.bars(key, days[0], days[-1])
    notes, factor = [], 1.0
    for i in range(len(bars) - 1, 0, -1):
        now, before = bars[i], bars[i - 1]
        ratio = (now["o"] or now["c"]) / before["c"]
        if factor != 1:
            scale(now, factor)
        if GAP_DOWN < ratio < GAP_UP:
            continue
        split = next((f for f in SPLITS if abs(ratio / f - 1) < 0.08), None)
        if split is None:
            notes.append(f"{symbol} opened at {ratio:.2f} times its previous close on {now['d']}, which may be a demerger or a real move. Only sessions from that date are used.")
            return bars[i:], notes
        factor *= split
        notes.append(f"{symbol} opened at {ratio:.2f} times its previous close on {now['d']}. This looks like a split or bonus that turned 1 share into {round(1 / split)}, so earlier prices are divided by {round(1 / split)}. The price alone does not show which it was; confirm it before naming it.")
    if factor != 1 and bars:
        scale(bars[0], factor)
    return bars, notes


def scale(bar, factor):
    for k in "ohlc":
        bar[k] = bar[k] and bar[k] * factor
    bar["v"] = bar["v"] and bar["v"] / factor


def traded(bar):
    """About how many rupees changed hands: volume at the day's typical price."""
    return (bar["v"] or 0) * (bar["h"] + bar["l"] + bar["c"]) / 3


def stamp(at):
    return f"{at:%a %Y-%m-%d %H:%M} IST"


def is_live(store, at):
    return bool(at) and (store.now - at).total_seconds() < 120


def moment_line(store, at, warnings):
    """(whether prices are live, the time to show). Says so if the market is not trading."""
    if is_live(store, at):
        return True, stamp(store.now)
    warnings.append(f"The market is not trading now. These prices are from {stamp(at)}. Do not call them live.")
    return False, stamp(at)


def universe(store, text):
    if text == "fo":
        return store.fo_shares()
    if re.fullmatch(r"nifty(next)?\d+", text.lower()):
        raise Problem(f"there is no member list for {text} here. Look up its members on the web and pass them as symbols separated by commas, or use `fo` for every share with futures and options.")
    return [symbol_of(s) for s in text.split(",") if s.strip()]


def many_bars(store, symbols, sessions, end):
    """[(symbol, bars, notes)], with the downloads done together first."""
    days = store.days(sessions, end)
    keys = {s: store.key(s) for s in symbols}
    if days:
        store.load([k for k in keys.values() if k], date.fromisoformat(days[0]))
        store.latest([k for k in keys.values() if k])
    return days, [(s, *(bars_for(store, s, sessions, end) if k else ([], []))) for s, k in keys.items()]


# ---------------------------------------------------------------- commands
# Each returns (data, sources, as_of, warnings, limits).

def snapshot(store, keys, end):
    """{key: {price, before}} now, or for a past session."""
    if not end:
        return store.latest(keys)
    days = store.days(2, end)
    store.load(keys, date.fromisoformat(days[0]))
    out = {}
    for k in keys:
        b = store.bars(k, days[0], days[-1])
        if len(b) == 2:
            out[k] = {"price": b[1]["c"], "before": b[0]["c"], **b[1], "average": None}
    return out


def brief(a, store):
    warnings, names = [], {**HEADLINE, **SECTORS}
    listed = store.listed()["shares"]
    shares = {listed[s][2]: s for s in store.fo_shares()}
    if a.date and a.date > store.newest():
        raise Problem("that session has not finished")
    now = snapshot(store, [*names.values(), *shares], a.date)
    if BENCHMARK_KEY not in now:
        raise Problem("no prices came back for the Nifty 50")
    week = store.days(6, a.date)
    store.load(names.values(), date.fromisoformat(week[0]))

    def line(name):
        q = now.get(names[name])
        if not q:
            return None
        old = [b for b in store.bars(names[name], week[0], week[-1])]
        # During a session the newest finished day is already one session back.
        back = 5 if a.date or q["at"].date().isoformat() > week[-1] else 6
        then = old[-back]["c"] if len(old) >= back else None
        return {"index": name, "price": q["price"], "change_pct": change(q["price"], q["before"]), "change_5_sessions_pct": change(q["price"], then)}

    data = {
        "indices": [x for x in map(line, HEADLINE) if x],
        "sectors": sorted((x for x in map(line, SECTORS) if x and x["change_pct"] is not None), key=lambda x: -x["change_pct"]),
    }
    moves = []
    for k, s in shares.items():
        q = now.get(k)
        if q and q["before"] and q["price"]:
            value = (q["average"] or (q["h"] + q["l"] + q["price"]) / 3) * (q["v"] or 0) if q["h"] else 0
            moves.append({"symbol": s, "company": listed[s][0], "price": q["price"], "change_pct": change(q["price"], q["before"]), "traded_value_crore": value / 1e7})
    if moves:
        up, down = sum(m["change_pct"] > 0 for m in moves), sum(m["change_pct"] < 0 for m in moves)
        moves.sort(key=lambda m: -m["change_pct"])
        data["breadth_fo_shares"] = {"rose": up, "fell": down, "unchanged": len(moves) - up - down, "counted": len(moves)}
        data["largest_rises"], data["largest_falls"] = moves[:5], moves[:-6:-1]
        data["most_traded"] = sorted(moves, key=lambda m: -m["traded_value_crore"])[:5]
    if a.date:
        return data, UPSTOX, week[-1], warnings, BRIEF_LIMITS
    try:
        now = {**now, **store.latest(WORLD.values())}
    except broker.LiveError as e:
        warnings.append(f"World markets could not be read: {e}")
    data["world"] = [{"name": n, "price": q["price"], "change_pct": change(q["price"], q["before"]), "at": stamp(q["at"]) if q["at"] else None, "live": is_live(store, q["at"])} for n, k in WORLD.items() for q in [now.get(k)] if q]
    data["options_near_expiry"] = []
    for u in ("NIFTY", "BANKNIFTY"):
        try:
            quotes, expiry, _, _ = chain(store, u, "near")
        except (Problem, broker.LiveError) as e:
            warnings.append(str(e))
            continue
        oi = calc.open_interest(quotes)
        data["options_near_expiry"].append({"underlying": u, "expiry": expiry, "expiry_kind": expiry_kind(store, u, expiry), "put_call_ratio": oi["put_call_ratio"], "largest_call_strike": oi["largest_calls"][0]["strike"], "largest_put_strike": oi["largest_puts"][0]["strike"]})
    data["live"], when = moment_line(store, now[BENCHMARK_KEY]["at"], warnings)
    return data, UPSTOX, when, warnings, BRIEF_LIMITS


BRIEF_LIMITS = [
    "Rises and falls are counted across shares that have futures and options, which are the larger ones, not the whole market.",
    "This describes what has happened. It does not say what happens next.",
    "Nifty's PE is not in this data.",
]


def report(bars):
    o, h, l, c, v = ([b[k] for b in bars] for k in "ohlcv")
    line, signal = calc.macd(c)
    strength, plus, minus = calc.adx(h, l, c)
    low, high = calc.bollinger(c)
    top, bottom = calc.swings(h, l)
    span = calc.atr(h, l, c)
    averages = {n: calc.sma(c, n) for n in (20, 50, 200)}
    order = [c[-1], *averages.values()]
    stack = None
    if None not in order:
        stack = "price above all, shorter above longer" if order == sorted(order, reverse=True) else "price below all, shorter below longer" if order == sorted(order) else "mixed"
    return {
        "bars": len(bars), "close": c[-1],
        "averages": {f"sma{n}": x for n, x in averages.items()}, "average_order": stack,
        "adx14": strength, "plus_di": plus, "minus_di": minus,
        "rsi14": calc.rsi(c), "macd": line, "macd_signal": signal,
        "change_20_bars_pct": change(c[-1], c[-21]) if len(c) > 20 else None,
        "atr14": span, "atr_pct_of_price": span / c[-1] * 100 if span else None,
        "bollinger_20_2": {"lower": low, "upper": high},
        "last_confirmed_swing_high": top, "last_confirmed_swing_low": bottom,
        "high_20": max(h[-20:]), "low_20": min(l[-20:]),
    }


def weekly(bars):
    weeks = {}
    for b in bars:
        weeks.setdefault(tuple(date.fromisoformat(b["d"]).isocalendar())[:2], []).append(b)
    return [{"d": w[-1]["d"], "o": w[0]["o"], "h": max(b["h"] for b in w), "l": min(b["l"] for b in w), "c": w[-1]["c"], "v": sum(b["v"] for b in w)} for w in weeks.values()]


def need_bars(store, symbol, sessions, end):
    bars, notes = bars_for(store, symbol, sessions, end)
    if not bars:
        raise Problem(f"there are no prices for {symbol} in this period. Use the `find` command to look up its symbol.")
    return bars, notes


def year_range(bars):
    since = (date.fromisoformat(bars[-1]["d"]) - timedelta(days=365)).isoformat()
    year = [b for b in bars if b["d"] > since]
    high, low = max(year, key=lambda b: b["h"]), min(year, key=lambda b: b["l"])
    return {"high": high["h"], "high_on": high["d"], "low": low["l"], "low_on": low["d"], "adjusted_for": "splits and bonuses", **({} if len(year) > 230 else {"note": f"only {len(year)} sessions of history"})}


def stock(a, store):
    symbol = symbol_of(a.symbol)
    bars, warnings = need_bars(store, symbol, a.sessions, a.date)
    last, day = bars[-1], store.days(1, a.date)[-1]
    if last["d"] != day:
        warnings.append(f"{symbol} last traded on {last['d']}, before the latest session {day}.")
    values = [traded(b) for b in bars[-20:]]
    usual = sum(b["v"] for b in bars[-21:-1]) / len(bars[-21:-1]) if len(bars) > 1 else 0
    year, _ = bars_for(store, symbol, 260, a.date)
    q = store.latest([store.key(symbol)]).get(store.key(symbol)) if not a.date else None
    data = {
        "symbol": symbol,
        "session": {"open": last["o"], "high": last["h"], "low": last["l"], "close": last["c"], "change_pct": change(last["c"], bars[-2]["c"]) if len(bars) > 1 else None, "volume": last["v"],
                    "volume_vs_average_of_20_sessions_before": last["v"] / usual if usual else None},
        "returns_pct": {f"{n}_sessions": change(last["c"], bars[-1 - n]["c"]) for n in (5, 20, 60, 120, 250) if len(bars) > n},
        "high_low_in_period": {"from": bars[0]["d"], "sessions": len(bars), "high": max(b["h"] for b in bars), "low": min(b["l"] for b in bars)},
        "year": year_range(year) if year else None,
        "median_traded_value_20d_crore": calc.median(values) / 1e7,
        "daily": report(bars),
        "weekly": report(weekly(bars)),
        "patterns_today": [{"setup": n, "definition": calc.SETUPS[n], **r} for n in calc.SETUPS for r in [calc.setup(n, bars)] if isinstance(r, dict)],
    }
    if q:
        data["todays_price_limits"] = {"lower": q["lower"], "upper": q["upper"]} if q["lower"] else None
        if q["at"] and q["at"].date().isoformat() > last["d"]:
            data["now"] = {"price": q["price"], "change_pct": change(q["price"], q["before"]), "open": q["o"], "high": q["h"], "low": q["l"], "volume": q["v"], "last_trade": stamp(q["at"]), "live": is_live(store, q["at"])}
            warnings.append("Today's session is not finished. `now` holds today's price; everything else is up to the last finished session.")
    if a.bars:
        data["recent_bars"] = [{"date": b["d"], "open": b["o"], "high": b["h"], "low": b["l"], "close": b["c"], "volume": b["v"]} for b in bars[-a.bars:]]
    if len(bars) < 200:
        warnings.append(f"The 200-day average needs 200 sessions; {len(bars)} are used here. Add --sessions 260 for a full year.")
    return data, UPSTOX, last["d"], warnings, [
        "Indicators describe past prices. They are not forecasts.",
        "Prices are adjusted for splits and bonuses, not for dividends.",
        "The latest weekly bar may be an unfinished week.",
        NOT_HERE,
    ]


NOT_HERE = "Delivery percentage, surveillance (ASM, GSM) and the F&O ban list are not in this data. Do not guess them: the exchange's website and the user's broker app show them."


def sectors(a, store):
    want = a.lookback + a.momentum + 1
    days = store.days(want, a.date)
    if not days:
        raise Problem("no session could be downloaded")
    store.load(SECTORS.values(), date.fromisoformat(days[0]))
    store.latest(SECTORS.values())
    day = days[-1]
    closes = {n: {b["d"]: b["c"] for b in store.bars(k, days[0], day)} for n, k in {BENCHMARK: BENCHMARK_KEY, **SECTORS}.items()}

    def ratio(name, at):
        try:
            then, now = days[at - a.lookback], days[at]
            return closes[name][now] / closes[name][then] / (closes[BENCHMARK][now] / closes[BENCHMARK][then])
        except (KeyError, IndexError):
            return None

    out, enough = [], len(days) == want
    for name in SECTORS:
        if day not in closes[name]:
            continue
        now = ratio(name, len(days) - 1) if len(days) > a.lookback else None
        before = ratio(name, len(days) - 1 - a.momentum) if enough else None
        move = now - before if None not in (now, before) else None
        where = None if move is None else ("leading" if move > 0 else "weakening") if now > 1 else ("improving" if move > 0 else "lagging")
        out.append({"sector": name, "change_1d_pct": change(closes[name][day], closes[name].get(days[-2])), "strength_vs_nifty50": now, "strength_change": move, "position": where})
    out.sort(key=lambda r: -(r["strength_vs_nifty50"] or 0))
    warnings = [] if enough else [f"Only {len(days)} of the {want} sessions needed exist, so some columns are empty."]
    return {"lookback_sessions": a.lookback, "momentum_sessions": a.momentum, "sectors": out}, UPSTOX, day, warnings, [
        "Strength is the sector's return divided by the Nifty 50's over the lookback. Above 1 means it did better.",
        "The four positions describe the chosen window only, and change with it.",
        "This is up to the last finished session. For today's moves while the market is open, use `brief`.",
    ]


def scan(a, store):
    names = list(calc.SETUPS) if a.setups == "all" else a.setups.split(",")
    unknown = [n for n in names if n not in calc.SETUPS]
    if unknown:
        raise Problem(f"unknown setup {', '.join(unknown)}. Choose from {', '.join(calc.SETUPS)}")
    symbols = universe(store, a.universe)
    days, found = many_bars(store, symbols, 60, a.date)
    day = days[-1] if days else ""
    hits, skipped, warnings = [], [], []
    for s, bars, notes in found:
        if not bars or bars[-1]["d"] != day:
            skipped.append({"symbol": s, "reason": "did not trade in the latest session" if bars else "no prices for this symbol"})
            continue
        warnings += notes
        for n in names:
            r = calc.setup(n, bars)
            if isinstance(r, str):
                skipped.append({"symbol": s, "setup": n, "reason": r})
            elif r:
                hits.append({"symbol": s, "setup": n, "close": bars[-1]["c"], "median_traded_value_crore": calc.median([traded(b) for b in bars[-20:]]) / 1e7, **r})
    return {"universe": a.universe, "checked": len(symbols), "definitions": {n: calc.SETUPS[n] for n in names}, "matches": hits, "skipped": skipped}, UPSTOX, day, warnings, [
        "A match means the definition was met. It says nothing about what the price does next.",
        "Matches are in list order, not ranked.",
        "`fo` is today's list of shares with futures and options, so past dates leave out shares that have since been removed.",
    ]


def expiry_kind(store, underlying, expiry):
    """Monthly is the last expiry listed in its month."""
    listed = store.contracts(underlying)["options"].get(underlying, {})
    return "monthly" if expiry == max((x for x in listed if x[:7] == expiry[:7]), default=expiry) else "weekly"


def trading_expiries(store, underlying):
    """Option expiries that have not settled. On expiry day the near contract trades until 15:30."""
    listed = store.contracts(underlying)
    if not listed or underlying not in listed["options"]:
        raise Problem(f"{underlying} has no listed options. Use `find` to look up the symbol; only larger shares and the main indices have them.")
    today, over = store.now.date().isoformat(), (store.now.hour, store.now.minute) >= (15, 30)
    return {x: lot for x, (lot, _) in sorted(listed["options"][underlying].items()) if x > today or (x == today and not over)}


def pick_expiry(store, underlying, which):
    open_ = trading_expiries(store, underlying)
    if not open_:
        raise Problem(f"{underlying} has no options left to trade")
    dates = list(open_)
    if which == "month":
        chosen = [x for x in dates if x[:7] == dates[0][:7]][-1]
    elif which in ("near", "next"):
        chosen = dates[min(which == "next", len(dates) - 1)]
    elif which in open_:
        chosen = which
    else:
        raise Problem(f"no {underlying} options expire on {which}. Listed expiries: {', '.join(dates)}")
    return chosen, open_[chosen]


def chain(store, underlying, which):
    """(contracts, expiry, when the prices are from, lot size). One request a chain."""
    expiry, lot = pick_expiry(store, underlying, which)
    key, out = store.contracts(underlying)["keys"][underlying], []
    try:
        for row in store.ask("/v2/option/chain", instrument_key=key, expiry_date=expiry):
            for side, cp in (("call_options", "CE"), ("put_options", "PE")):
                q = (row.get(side) or {}).get("market_data")
                if q:
                    bid, ask = q.get("bid_price") or None, q.get("ask_price") or None
                    price = (bid + ask) / 2 if bid and ask else q.get("ltp") or 0
                    oi = int(q.get("oi") or 0)
                    out.append({"k": float(row["strike_price"]), "cp": cp, "c": price, "v": int(q.get("volume") or 0) // lot, "oi": oi, "doi": oi - int(q.get("prev_oi") or 0), "spot": float(row["underlying_spot_price"]), "lot": lot, "bid": bid, "ask": ask})
    except (KeyError, TypeError, ValueError):
        raise Problem("Upstox sent an option chain in a form this tool does not know") from None
    if not out:
        raise Problem(f"Upstox has no {underlying} options for {expiry}")
    q = store.latest([key]).get(key)
    if not q or not q["at"]:
        raise Problem("Upstox did not say when these prices are from")
    at = q["at"]
    if not is_live(store, at):  # options stop trading at 15:30, a little before the index's last stamp
        at = min(at, at.replace(hour=15, minute=30, second=0, microsecond=0))
    return sorted(out, key=lambda q: (q["k"], q["cp"])), expiry, at, lot


def backtest(a, store):
    """What followed each past match of a setup, against every other day in the same shares."""
    if a.setup not in calc.SETUPS:
        raise Problem(f"unknown setup {a.setup}. Choose from {', '.join(calc.SETUPS)}")
    if not 1 <= a.hold <= 60:
        raise Problem("--hold takes 1 to 60 sessions")
    if not 70 <= a.sessions <= 2500:
        raise Problem("--sessions takes 70 to 2500, which is about ten years")
    symbols = universe(store, a.universe)
    days, found = many_bars(store, symbols, a.sessions, a.date)
    after = {"up": [], "down": [], "none": []}
    usual, dates, used = [], set(), 0
    for _, bars, _ in found:
        used += len(bars) > 60
        for i in range(59, len(bars) - a.hold):
            entry = bars[i + 1]["o"]  # known only after the match, so the first price anyone could get
            if not entry:
                continue
            gain = (bars[i + a.hold]["c"] / entry - 1) * 100
            usual.append(gain)
            hit = calc.setup(a.setup, bars[i - 59 : i + 1])
            if isinstance(hit, dict):
                after[hit["direction"]].append(gain)
                dates.add(bars[i]["d"])
    if not usual:
        raise Problem(f"at least {60 + a.hold} sessions of history are needed, and these shares do not have them")

    def summary(x):
        return {"count": len(x), "average_pct": calc.fmean(x), "median_pct": calc.median(x), "rose_pct": sum(v > 0 for v in x) / len(x) * 100, "worst_pct": min(x), "best_pct": max(x)} if x else {"count": 0}

    index = store.bars(BENCHMARK_KEY, days[0], days[-1])
    cost = calc.round_trip("EQ_DELIVERY", 500.0, 500.0, 200, store.now.date())["total"]
    total = sum(map(len, after.values()))
    warnings = []
    if total < 100 or len(dates) < 30:
        warnings.append(f"Only {total} matches on {len(dates)} different days. That is too few to conclude anything.")
    return {
        "setup": a.setup, "definition": calc.SETUPS[a.setup], "universe": a.universe, "shares_used": used, "held_sessions": a.hold,
        "period": {"from": days[0], "to": days[-1], "nifty_50_change_pct": change(index[-1]["c"], index[0]["c"])},
        "after_a_match": {k: summary(v) for k, v in after.items() if v}, "different_days_with_a_match": len(dates), "any_day": summary(usual),
        "delivery_charges_pct_on_1_lakh": float(cost) / 1000,
    }, UPSTOX, days[-1], warnings, [
        "Bought at the next session's open and sold at the close, before charges and slippage. A 'down' result below zero is a fall.",
        "Compare with 'any_day'. A setup is only interesting if it beats that by more than charges.",
        "Matches on the same day move together, so there is less evidence than the count suggests.",
        "The list is today's, so shares that did badly and were dropped are missing. That flatters past results, more so over many years.",
        "One period of history is not proof that a setup works.",
    ]


HOLD = re.compile(r"^hold\s+(\d+)\s+shares(?:\s*(?:@|at)\s*(\d+(?:\.\d+)?))?$", re.I)
LEG = re.compile(r"^(buy|sell)\s+(\d+)\s+(?:(\d+(?:\.\d+)?)\s*(ce|pe|call|put)|(fut))(?:\s*(?:@|at)\s*(\d+(?:\.\d+)?))?$", re.I)


def payoff(a, store):
    """Profit and loss at expiry of up to eight legs."""
    u = symbol_of(a.underlying)
    quotes, expiry, at_time, lot = chain(store, u, a.expiry)
    legs, warnings, charges = [], [], 0.0
    fresh, when = moment_line(store, at_time, warnings)
    day, source = at_time.date().isoformat(), "price now" if fresh else f"price at {when}"
    spot, closes = quotes[0]["spot"], {(q["k"], q["cp"]): q for q in quotes}
    for text in a.leg[:8]:
        held = HOLD.match(text.strip())
        if held:
            if u in broker.INDEX_KEYS:
                raise Problem(f"{u} is an index, so there are no shares of it to hold")
            n, at = int(held.group(1)), float(held.group(2) or spot)
            legs.append({"side": "hold", "shares": n, "contract": "shares", "price": at, "price_from": "given" if held.group(2) else source, "_": (n, 0.0, "", at)})
            continue
        m = LEG.match(text.strip())
        if not m:
            raise Problem(f"could not read the leg {text!r}. Write it like 'sell 1 25500 CE', or 'buy 1 25500 PE @ 95' to give a price, or 'buy 1 FUT @ 25300', or 'hold 500 shares @ 1210'")
        side, lots, strike, kind, fut, price = m.groups()
        k, cp = float(strike or 0), "" if fut else "CE" if kind.lower() in ("ce", "call") else "PE"
        if fut:
            key = next((f for x, f, _ in store.contracts(u)["futures"].get(u, []) if x == expiry), None)
            row = key and store.latest([key]).get(key)
            if not price and not row:
                raise Problem(f"no {u} future expires on {expiry}; give its price in the leg, or use --expiry month")
            q = {"c": row["price"] if row else None, "v": 1}
        else:
            q = closes.get((k, cp))
            if not q:
                raise Problem(f"{u} has no {k:g} {cp} for {expiry}")
            if q["v"] == 0 and not price:
                warnings.append(f"{k:g} {cp} did not trade on {day}, so its price is not reliable. Give the price you see.")
        n, at = (1 if side.lower() == "buy" else -1) * int(lots) * lot, float(price) if price else q["c"]
        if not n:
            raise Problem("a leg needs at least one lot")
        charges += float(sum(calc.charges("FUT" if fut else "OPT", "BUY" if n > 0 else "SELL", at, abs(n), store.now.date()).values()))
        legs.append({"side": side.lower(), "lots": int(lots), "contract": "FUT" if fut else f"{k:g} {cp}", "price": at, "price_from": "given" if price else source, "_": (n, k, cp, at)})

    def at_expiry(s):
        return sum(n * ((max(s - k, 0) if cp == "CE" else max(k - s, 0) if cp == "PE" else s) - p) for n, k, cp, p in (x["_"] for x in legs))

    top = 10 * max([spot, *(x["_"][1] for x in legs)])
    points = sorted({0.0, top, *(x["_"][1] for x in legs if x["_"][2])})
    values = [at_expiry(x) for x in points]
    slope = sum(n for n, _, cp, _ in (x["_"] for x in legs) if cp != "PE")  # above every strike
    even = [x + (y - x) * -v / (w - v) for x, y, v, w in zip(points, points[1:], values, values[1:]) if v * w < 0] + [x for x, v in zip(points, values) if abs(v) < 1e-9]
    premium = -sum(n * p for n, _, cp, p in (x["_"] for x in legs) if cp)
    width = max(abs(x["_"][1] - spot) for x in legs if x["_"][2]) if any(x["_"][2] for x in legs) else spot * 0.05
    step = max(width * 1.5, spot * 0.03) / 5
    data = {
        "underlying": u, "live": fresh, "expiry": expiry, "expiry_weekday": f"{date.fromisoformat(expiry):%A}", "days_left": (date.fromisoformat(expiry) - at_time.date()).days, "spot": spot, "lot_size": lot,
        "premium_received" if premium >= 0 else "premium_paid": abs(premium), "most_you_can_make": "no limit" if slope > 0 else max(values), "most_you_can_lose": "no limit" if slope < 0 else -min(values),
        "break_even_at": sorted(even), "break_even_move_from_spot_pct": [change(x, spot) for x in sorted(even)], "profitable_range": {"from": min(even), "to": max(even), "width_points": max(even) - min(even)} if len(even) == 2 and at_expiry(sum(even) / 2) > 0 else None, "charges_to_open": charges,
        "at_expiry": [{"spot": round(spot + i * step, 1), "change_pct": i * step / spot * 100, "profit": at_expiry(round(spot + i * step, 1))} for i in range(-5, 6)],
    }
    a.rate, rate_from = interest(a, store)
    if a.rate is not None:
        r = yearly(a.rate)
        forward, t, solved, _ = solve(quotes, spot, day, expiry, r, at_time)
        known = {(q["k"], q["cp"]): iv for q, iv, _ in solved if iv}
        if forward and all(not x["_"][2] or x["_"][1:3] in known for x in legs):
            total = {"delta": 0.0, "gamma": 0.0, "theta_per_day": 0.0, "vega": 0.0}
            for n, k, cp, _ in (x["_"] for x in legs):
                g = calc.greeks(cp == "CE", forward, k, t, r, known[k, cp]) if cp else {"delta": 1.0}
                total = {name: total[name] + n * g.get(name, 0.0) for name in total}
            data["greeks_for_the_whole_position"] = total
            data["interest_rate_pct"], data["interest_rate_from"] = a.rate, rate_from
        else:
            warnings.append("Greeks are left out, because at least one leg has no usable volatility.")
    if slope < 0:
        warnings.insert(0, "The loss has no limit if the price rises.")
    data["legs"] = [{k: v for k, v in x.items() if k != "_"} for x in legs]
    return data, UPSTOX, when, warnings, [
        "Figures are at expiry, before charges and tax. Before expiry the result also depends on time and volatility.",
        "Margin is not worked out. Your broker's margin calculator has it.",
        "Stock options are settled in shares at expiry, so an open position can require full delivery value." if u not in broker.INDEX_KEYS else "Index options settle in cash.",
    ]


RBI_PANEL = {
    "repo_rate_pct": r"Policy Repo Rate : ([\d.]+)%", "crr_pct": r"CRR : ([\d.]+)%", "slr_pct": r"SLR : ([\d.]+)%",
    "rupees_per_us_dollar": r"INR / 1 USD : ([\d.]+)", "rupees_per_pound": r"INR / 1 GBP : ([\d.]+)", "rupees_per_euro": r"INR / 1 EUR : ([\d.]+)",
    "treasury_bill_91_day_pct": r"91 day T-bills : ([\d.]+)%",
}


def rbi_panel(store):
    """The current rates the RBI shows on its front page."""
    page = html.unescape(store.small("https://www.rbi.org.in/", 6).decode("utf-8", errors="replace"))
    text = plain(re.sub(r"(?s)<(script|style).*?</\1>", " ", page))
    out = {k: float(m.group(1)) for k, pattern in RBI_PANEL.items() for m in [re.search(pattern, text)] if m}
    bonds = [{"bond": f"{c}% {y}", "matures": int(y), "yield_pct": float(v)} for c, y, v in re.findall(r"([\d.]+)% GS (\d{4}) : ([\d.]+)%", text)]
    dates = re.findall(r"(?:as on|As at [\d.]+[ap]m of) (\w+ \d{1,2}, \d{4})", text)
    if "treasury_bill_91_day_pct" not in out or not dates:
        raise Unavailable("the RBI front page no longer shows the rates in the form this tool knows")
    return {**out, "government_bonds": bonds, "exchange_rates_on": dates[0], "yields_on": dates[-1]}


def rates(a, store):
    """Repo rate, Treasury bill and bond yields, and the rupee."""
    data = rbi_panel(store)
    return data, ["RBI front page"], data["yields_on"], [], ["Exchange rates are the reference rates fixed once a day, not live ones."]


def interest(a, store):
    """(percent, where it came from). The caller's own, or the RBI's newest 91-day Treasury bill yield."""
    if a.rate is not None:
        return a.rate, "given"
    if getattr(a, "date", None) and (store.now.date() - a.date).days > 60:
        return None, "today's rate would be wrong for a date this old"
    try:
        panel = rbi_panel(store)
        return panel["treasury_bill_91_day_pct"], f"RBI, 91-day Treasury bill, as on {panel['yields_on']}"
    except Unavailable as e:
        return None, str(e)


def yearly(percent):
    return math.log(1 + percent / 100)


def solve(quotes, spot, on, expiry, r, now=None):
    t = calc.years_left(date.fromisoformat(on), date.fromisoformat(expiry), now)
    forward = calc.parity_forward(quotes, spot, t, r)
    if forward is None:
        return None, t, [], None
    legs = []
    for q in quotes:
        iv, status = calc.implied_vol(q["c"] or 0, q["cp"] == "CE", forward, q["k"], t, r, q["v"])
        legs.append((q, iv, status))
    # Out-of-the-money options carry the time value, so only they set the smile.
    smile = [(q["k"], iv) for q, iv, _ in legs if iv and (q["cp"] == "CE") == (q["k"] >= forward)]
    return forward, t, legs, calc.interpolate(smile, forward)


def options(a, store):
    u = symbol_of(a.underlying)
    quotes, expiry, at, lot = chain(store, u, a.expiry)
    warnings = []
    fresh, when = moment_line(store, at, warnings)
    day, spot = at.date().isoformat(), quotes[0]["spot"]
    data = {"underlying": u, "live": fresh, "expiry": expiry, "expiry_weekday": f"{date.fromisoformat(expiry):%A}", "expiry_kind": expiry_kind(store, u, expiry), "days_left": (date.fromisoformat(expiry) - at.date()).days, "spot": spot, "lot_size": lot, "contracts": len(quotes), "open_interest_unit": "shares, not contracts"}
    pairs = {}
    for q in quotes:
        if q["v"] and q["c"]:
            pairs.setdefault(q["k"], {})[q["cp"]] = q["c"]
    pairs = {k: x["CE"] + x["PE"] for k, x in pairs.items() if len(x) == 2}
    if pairs:
        k = min(pairs, key=lambda x: abs(x - spot))
        data["move_priced_in"] = {"points": pairs[k], "pct": pairs[k] / spot * 100, "from": spot - pairs[k], "to": spot + pairs[k], "how": f"price of the {k:g} call plus the {k:g} put; a typical size of move to expiry, not a limit"}
    data["open_interest"] = calc.open_interest(quotes)
    table, greeks = {}, {}
    a.rate, rate_from = interest(a, store)
    if a.rate is None:
        warnings.append(f"Implied volatility and Greeks are left out, because there is no interest rate: {rate_from}. Look up the 91-day T-bill yield for the date and add --rate.")
    else:
        r = yearly(a.rate)
        forward, t, legs, atm = solve(quotes, spot, day, expiry, r, at)
        if forward is None:
            warnings.append("No strike traded both a call and a put, so implied volatility cannot be worked out.")
        else:
            counts = {}
            for q, iv, status in legs:
                counts[status] = counts.get(status, 0) + 1
                greeks[q["k"], q["cp"]] = {"iv_pct": iv and iv * 100, "iv_status": status, **(calc.greeks(q["cp"] == "CE", forward, q["k"], t, r, iv) if iv else {})}
            data["volatility"] = {"at_the_money_iv_pct": atm and atm * 100, "forward": forward, "interest_rate_pct": a.rate, "interest_rate_from": rate_from, "contracts_by_status": counts, "by_expiry": []}
            later = [x for x in trading_expiries(store, u) if x > expiry][:3]
            for x, got in store.together(lambda x: chain(store, u, x), later):
                if not isinstance(got, Exception):
                    _, _, _, iv = solve(got[0], got[0][0]["spot"], day, x, r, at)
                    data["volatility"]["by_expiry"].append({"expiry": x, "at_the_money_iv_pct": iv and iv * 100})
    strikes = sorted({q["k"] for q in quotes}, key=lambda k: abs(k - spot))[: a.width * 2 + 1]
    for q in quotes:
        if q["k"] in strikes:
            table.setdefault(q["k"], {"strike": q["k"]})["call" if q["cp"] == "CE" else "put"] = {"price": q["c"], "bid": q["bid"], "ask": q["ask"], "volume_lots": q["v"], "open_interest": q["oi"], "oi_change": q["doi"], **greeks.get((q["k"], q["cp"]), {})}
    data["chain"] = [table[k] for k in sorted(table)]
    return data, UPSTOX, when, warnings, [
        "Prices are the middle of the bid and offer where both exist.",
        "Put-call ratio, max pain and open interest describe positions. None of them is shown to predict prices.",
        "Open interest is in shares, not lots.",
        *([] if u in broker.INDEX_KEYS else ["Whether this share is in the F&O ban is not in this data. The user's broker app shows it, and it should be checked before a new position."]),
    ]


def futures(a, store):
    u = symbol_of(a.underlying)
    listed = store.contracts(u)
    today = store.now.date().isoformat()
    rows = [f for f in (listed or {"futures": {}})["futures"].get(u, []) if f[0] >= today]
    if not rows:
        raise Problem(f"{u} has no listed futures")
    under, warnings, out = listed["keys"][u], [], []
    quotes = store.latest([under, *(k for _, k, _ in rows)])
    spot, at = quotes[under]["price"], quotes[under]["at"]
    store.load([k for _, k, _ in rows], store.now.date() - timedelta(days=30))
    a.rate, rate_from = interest(a, store)
    for x, key, lot in rows:
        q = quotes.get(key)
        if not q or not q["at"]:
            continue
        days = (date.fromisoformat(x) - at.date()).days
        before = previous_oi(store, key, q["at"].date().isoformat())
        gap, fair = change(q["price"], spot), spot * math.exp(yearly(a.rate) * days / 365) if a.rate is not None else None
        moved = int(q["oi"]) - before if q["oi"] is not None and before is not None else None
        price_moved = q["price"] - q["before"] if q["before"] else 0
        out.append({
            "expiry": x, "expiry_weekday": f"{date.fromisoformat(x):%A}", "days_left": days, "price": q["price"], "spot": spot, "lot_size": lot, "one_lot_value": lot * q["price"],
            "basis": q["price"] - spot, "basis_pct": gap, "basis_annualised_pct": gap * 365 / days if days else None,
            "fair_value": fair, "rupees_or_points_above_fair_value": q["price"] - fair if fair else None,
            "change_pct": change(q["price"], q["before"]), "volume_lots": int(q["v"] or 0) // lot, "open_interest": int(q["oi"] or 0), "oi_change": moved,
            "price_and_oi": calc.build_up(price_moved, moved) if moved is not None else None, "_": price_moved,
        })
    if not out:
        raise Problem(f"Upstox has no prices for {u} futures")
    total = sum(r["open_interest"] for r in out)
    moves = [r["oi_change"] for r in out]
    moved = sum(moves) if None not in moves else None
    over = [r for r in out if r["expiry"] == today and (store.now.hour, store.now.minute) >= (15, 30)]
    if over and len(out) > 1:
        out = [r for r in out if r not in over] + [{**r, "finished": True} for r in over]
        warnings.append(f"The {over[0]['expiry']} contract finished trading today, so {out[0]['expiry']} is now the near month.")
    first = out[0]["_"]
    for r in out:
        r.pop("_")
        r["share_of_open_interest_pct"] = r["open_interest"] / total * 100 if total else None
    if a.rate is None:
        warnings.append(f"Fair value is left out, because there is no interest rate: {rate_from}. Look up the 91-day T-bill yield for the date and add --rate.")
    if moved is None:
        warnings.append("The open interest of the session before is missing for a contract, so build-up is left out.")
    fresh, when = moment_line(store, at, warnings)
    return {"underlying": u, "live": fresh, "open_interest_unit": "shares, not contracts", "interest_rate_pct": a.rate, "interest_rate_from": rate_from, "all_expiries_together": {
        "open_interest": total, "oi_change": moved, "oi_change_pct": change(total, total - moved) if moved is not None else None,
        "price_and_oi": calc.build_up(first, moved) if moved is not None else None,
        "note": "Use this for build-up or unwinding. One month alone mostly shows positions rolling to the next, above all near expiry.",
    }, "contracts": out}, UPSTOX, when, warnings, [
        "Fair value ignores dividends, so a stock or index about to pay them trades below it.",
        "Names such as 'long build-up' describe two signs, the price change and the open interest change. They do not show who traded.",
    ]


def previous_oi(store, key, day):
    row = store.db.execute("select oi from candles where k = ? and d < ? order by d desc limit 1", (key, day)).fetchone()
    return int(row[0]) if row and row[0] is not None else None


def money(d):
    return {k: float(round(v, 2)) for k, v in d.items()}


def costs(a, store):
    on = a.date or store.now.date()
    out = calc.round_trip(a.segment, a.buy, a.sell, a.quantity, on, a.sell_date, a.broker)
    gross = (a.sell - a.buy) * a.quantity
    flat = calc.round_trip(a.segment, a.buy, a.buy, a.quantity, on, a.sell_date, a.broker)
    tax = None
    if a.tax_rate is not None:
        if a.segment != "EQ_DELIVERY":
            raise Problem("--tax-rate is for delivery trades. Intraday and F&O profit is business income, taxed with the rest of the user's income.")
        if not 0 <= a.tax_rate <= 50:
            raise Problem("give --tax-rate as a percent, such as 20")
        gain = gross - float(out["total"] - out["stt"])  # STT cannot be taken off a capital gain
        due = max(gain, 0) * a.tax_rate / 100 * 1.04
        tax = {"taxable_gain": gain, "rate_pct": a.tax_rate, "cess_pct": 4, "tax_with_cess": due, "left_after_tax": gross - float(out["total"]) - due,
               "assumes": "every charge except STT is deductible, 4% cess, no surcharge, no losses to set off and no exemption"}
    return {
        "capital_gains_tax": tax, "segment": a.segment, "quantity": a.quantity, "charges": money(out), "gross_profit": gross, "net_profit": gross - float(out["total"]),
        "break_even_move_pct": float(flat["total"]) / (a.buy * a.quantity) * 100, "broker_profile": a.broker,
    }, [f"Charge rates checked {calc.RATES['checked']}"], on.isoformat(), [calc.RATES["note"]], [
        "Brokerage follows a typical discount broker. Yours may differ.",
        "Slippage is not included." if tax else "Income tax and slippage are not included.",
    ]


def lot_size(a, store, symbol):
    if a.segment not in ("FUT", "OPT"):
        return 1
    if a.lot:
        return a.lot
    listed, today = store.contracts(symbol), store.now.date().isoformat()
    for x, _, lot in (listed or {"futures": {}})["futures"].get(symbol, []):
        if x >= today:
            return lot
    lots = [lot for x, (lot, _) in sorted((listed or {"options": {}})["options"].get(symbol, {}).items()) if x >= today]
    if not lots:
        raise Problem(f"no lot size found for {symbol}. Pass --lot from the contract you are looking at.")
    return lots[0]


def plan(a, store):
    """Quantity, loss at the stop with charges, and reward to risk."""
    if min(a.capital, a.entry, a.stop, a.risk_pct) <= 0 or a.entry == a.stop:
        raise Problem("capital, entry, stop and risk must be above zero, and the stop must differ from the entry")
    if a.risk_pct > 10:
        raise Problem(f"risk of {a.risk_pct}% looks like a mistake. Use 0.5 for half a percent.")
    long = a.stop < a.entry
    if not long and a.segment == "EQ_DELIVERY":
        raise Problem("a stop above the entry is a short. Shares cannot be sold short overnight in the cash market; use EQ_INTRADAY or FUT.")
    if a.target and (a.target > a.entry) != long:
        raise Problem("the target is on the wrong side of the entry")
    symbol, on = symbol_of(a.symbol), store.now.date()
    lot = lot_size(a, store, symbol)
    each, budget = abs(a.entry - a.stop) * lot, a.capital * a.risk_pct / 100
    most = int(budget / each + 1e-9)

    def cost(exit_at, n):
        buy, sell = (a.entry, exit_at) if long else (exit_at, a.entry)
        return calc.round_trip(a.segment, buy, sell, n, on, broker=a.broker)

    # Charges count towards the risk, so find the largest number of blocks whose whole loss fits.
    blocks = 0
    while blocks < most:
        middle = (blocks + most + 1) // 2
        if each * middle + float(cost(a.stop, middle * lot)["total"]) <= budget:
            blocks = middle
        else:
            most = middle - 1
    n = blocks * lot
    out = {"symbol": symbol, "segment": a.segment, "direction": "long" if long else "short", "entry": a.entry, "stop": a.stop, "target": a.target, "risk_budget": budget, "quantity": n, "lot_size": lot if lot > 1 or a.segment in ("FUT", "OPT") else None, "lots": n // lot if a.segment in ("FUT", "OPT") else None}
    if not n:
        out["smallest_possible_risk"] = each + float(cost(a.stop, lot)["total"])
        return out
    charges = cost(a.stop, n)
    loss = each * n / lot + float(charges["total"])
    out.update(position_value=a.entry * n, position_pct_of_capital=a.entry * n / a.capital * 100, loss_at_stop_charges_included=loss, loss_pct_of_capital=loss / a.capital * 100, charges_if_stopped=money(charges))
    out["break_even_move_pct"] = float(cost(a.entry, n)["total"]) / (a.entry * n) * 100
    if a.target:
        gain = abs(a.target - a.entry) * n - float(cost(a.target, n)["total"])
        out.update(gain_at_target=gain, reward_to_risk=gain / loss)
    return out


SIZE_LIMITS = [
    "The loss assumes the stop fills at its price. A gap or a fast market can make it larger.",
    "Capital is used for this answer only and is not saved.",
]


def size(a, store):
    data = plan(a, store)
    warnings = [calc.RATES["note"]]
    if not data["quantity"]:
        warnings.insert(0, "The risk budget is too small for even one unit at this stop.")
    if data.get("position_pct_of_capital", 0) > 100 and a.segment != "OPT":
        warnings.insert(0, "The position is larger than the capital, so it needs margin.")
    if a.segment == "FUT":
        warnings.append("Margin is not worked out. The position value is the full contract value, not the margin.")
    if a.segment == "OPT" and data["direction"] == "short":
        warnings.insert(0, "Selling an option can lose far more than the figure at the stop.")
    return data, [f"Charge rates checked {calc.RATES['checked']}"], store.now.date().isoformat(), warnings, SIZE_LIMITS


def risk(a, store):
    if a.segment not in ("EQ_DELIVERY", "EQ_INTRADAY"):
        raise Problem("this check covers shares. Use `size` for futures and options.")
    data, symbol = plan(a, store), symbol_of(a.symbol)
    bars, notes = need_bars(store, symbol, 60, None)
    q = price_now(store, symbol)
    checks = []

    def check(name, value, ok, limit, explain):
        result = "UNKNOWN" if value is None else "PASS" if ok(value) is True else "BLOCK" if ok(value) is None else "WARNING"
        checks.append({"check": name, "result": result, "value": value, "limit": limit, "meaning": explain})

    def band(warn, block, high=True):
        """True within the first limit, False past it, None past the second."""
        return lambda v: True if (v <= warn if high else v >= warn) else None if (v > block if high else v < block) else False

    span = calc.atr([b["h"] for b in bars], [b["l"] for b in bars], [b["c"] for b in bars])
    away = abs(a.entry - a.stop)
    value = calc.median([traded(b) for b in bars[-20:]]) if len(bars) >= 20 else None
    gaps = [abs(y["o"] / x["c"] - 1) * 100 for x, y in zip(bars, bars[1:]) if y["o"]]
    n = data["quantity"]
    check("loss at stop, % of capital", data.get("loss_pct_of_capital"), band(1, 2), "warn above 1, block above 2", "what a stopped trade costs, charges included")
    check("position, % of capital", data.get("position_pct_of_capital"), band(100, 500), "warn above 100, block above 500", "above 100 needs margin")
    check("stop distance, in ATR", span and away / span, lambda v: 0.5 <= v <= 3, "0.5 to 3", "closer than usual daily noise, or very wide")
    check("reward to risk after charges", data.get("reward_to_risk"), band(1.5, 1, high=False), "warn below 1.5, block below 1", "gain at target over loss at stop")
    check("break-even move, share of stop distance", data["break_even_move_pct"] / 100 * a.entry / away if n else None, band(0.25, 1), "warn above 0.25", "how much of the move charges take")
    check("position, % of a usual day's trading", a.entry * n / value * 100 if n and value else None, band(1, 5), "warn above 1, block above 5", "whether you could get out")
    check("usual day's trading, crore", value and value / 1e7, band(1, 1, high=False), "block below 1", "thin shares are hard to exit at any size")
    check("daily range, % of price", span and span / bars[-1]["c"] * 100, band(5, 10), "warn above 5, block above 10", "how much it normally moves in a day")
    if a.segment == "EQ_DELIVERY":
        rough = calc.percentile(gaps, 95) if len(gaps) >= 40 else None
        check("rough overnight gap, share of stop distance", rough and rough / 100 * a.entry / away, lambda v: v <= 1, "warn above 1", "1 in 20 nights gapped at least this much, past which the stop would not hold")
    check("entry, % away from the latest price", abs(change(a.entry, q["price"] if q else bars[-1]["c"])), band(5, 20), "warn above 5, block above 20", "whether the prices given still fit the market")
    if q and q["lower"]:
        inside = all(q["lower"] <= x <= q["upper"] for x in (a.entry, a.stop))
        check("entry and stop inside today's price limits", "yes" if inside else f"no, today's limits are {q['lower']:g} to {q['upper']:g}", lambda v: v == "yes", "warn if not", "the exchange allows no trade outside these today, so a stop beyond them could not fill")
    check("exchange surveillance flags", None, bool, "warn if any", "not in this data; the user's broker app shows ASM and GSM flags, which make a share harder to exit")
    ahead = coming(store, symbol)
    check("dividend, split or bonus ahead", "; ".join(f"{x['kind']} {x['detail']}, ex-date {x['ex_date']}" for x in ahead)[:300] or "none listed", lambda v: v == "none listed", "warn if any", "the price adjusts on the ex-date")
    check("results date", None, bool, "warn if near", "not in this data; look it up on the web, because prices often jump on results")
    order = ("PASS", "UNKNOWN", "WARNING", "BLOCK")
    data = {"verdict": max((c["result"] for c in checks if c["result"] != "UNKNOWN"), key=order.index, default="UNKNOWN"), "checks": checks, "idea": data, "last_close": bars[-1]["c"], "latest_price": q and q["price"], "latest_price_at": q and q["at"] and stamp(q["at"])}
    return data, [*UPSTOX, f"Charge rates checked {calc.RATES['checked']}"], bars[-1]["d"], notes + [calc.RATES["note"]], [
        "PASS means the idea is inside these limits. It does not mean the trade is good.",
        "The limits are common starting points, not rules. Change them to suit yourself.",
        *SIZE_LIMITS,
    ]


def feed(store, url):
    """[(title, link, summary, time in IST or None)] from one RSS feed."""
    out, body = [], store.small(url, 0.05).lstrip(b"\xef\xbb\xbf")
    if b"<!ENTITY" in body:  # a feed has no use for these, and they can be made to fill the memory
        raise Unavailable(f"{url} is not a plain feed")
    for item in ET.fromstring(body).iter("item"):
        out.append((plain(item.findtext("title")), (item.findtext("link") or "").strip(), plain(item.findtext("description")), moment(item.findtext("pubDate"))))
    return out


def holidays(store):
    """{day: (name, what is closed)} for NSE, from Upstox's calendar for the year."""
    out = {}
    for h in store.kept("holidays", 24, lambda: store.ask("/v2/market/holidays")):
        hours = [o for o in h.get("open_exchanges") or [] if o.get("exchange") == "NSE"]
        shut = "NSE" in (h.get("closed_exchanges") or [])
        if shut or hours:
            when = f"{broker_time(hours[0]['start_time']):%H:%M} to {broker_time(hours[0]['end_time']):%H:%M}" if hours else None
            out[h["date"]] = {"name": h["description"], "closed": shut and not hours, "hours": when}
    return out


def trading_day(d, shut):
    h = shut.get(d.isoformat())
    return (d.weekday() < 5 and not (h and h["closed"])) or bool(h and h["hours"])


def actions_of(store, symbol):
    """Dividends, splits, bonuses and the like for one share, newest first, as Upstox lists them."""
    name = store.share(symbol)
    if not name:
        return []
    if f"actions {name[1]}" in store.failed:
        return []
    rows = store.kept(f"actions {name[1]}", 12, lambda: store.ask(f"/v2/fundamentals/{name[1]}/corporate-actions"))
    out = []
    for r in rows or []:
        try:
            ex = datetime.strptime(r["expiry_date"], "%d %b %Y").date()
        except (KeyError, TypeError, ValueError):
            continue
        details = next((e["value"] for e in r.get("event_details") or [] if e.get("name") == "Details"), "")
        out.append({"symbol": symbol, "kind": r.get("name"), "ex_date": ex, "amount": r.get("amount") or None, "ratio": r.get("ratio"), "detail": details})
    return sorted(out, key=lambda x: x["ex_date"], reverse=True)


def coming(store, symbol):
    """Actions still ahead, each with the last day to buy."""
    today, shut, out = store.now.date(), holidays(store), []
    for x in actions_of(store, symbol):
        if x["ex_date"] < today:
            continue
        buy = x["ex_date"] - timedelta(days=1)
        while not trading_day(buy, shut):
            buy -= timedelta(days=1)
        late = {"last_day_to_buy": f"{buy:%a %Y-%m-%d}"} if buy >= today else {"already_passed": "it is too late to buy for this"}
        out.append({**x, "ex_date": f"{x['ex_date']:%a %Y-%m-%d}", **late})
    return out


def split_factor(x):
    """How many shares one share became. A 2:10 split and a 1:1 bonus are written differently."""
    try:
        a, b = (float(n) for n in x["ratio"].split(":"))
        return b / a if "split" in x["kind"].lower() else 1 + a / b if "bonus" in x["kind"].lower() else 1.0
    except (AttributeError, TypeError, ValueError, ZeroDivisionError):
        return 1.0


def moment(text):
    """RSS dates, and the plain dates the Indian feeds use, which are in IST."""
    text = (text or "").strip()
    try:
        at = parsedate_to_datetime(text)
        return at.replace(tzinfo=calc.IST) if at.tzinfo is None else at.astimezone(calc.IST)
    except (TypeError, ValueError, IndexError):
        pass
    for form in ("%d-%b-%Y %H:%M:%S", "%d %b, %Y %z", "%d-%b-%Y"):
        try:
            return datetime.strptime(text, form).replace(tzinfo=calc.IST)
        except ValueError:
            continue
    return None


def filings(a, store):
    """Newest SEBI and RBI releases."""
    kinds = list(REGULATORS) if a.kind == "all" else a.kind.split(",")
    unknown = [k for k in kinds if k not in REGULATORS]
    if unknown:
        raise Problem(f"unknown kind {', '.join(unknown)}. This covers {' and '.join(REGULATORS)} only. For one company, use `company` and `news --symbol`; for its exchange filings, search the web.")
    out, warnings = [], []
    cutoff = (store.now.date() - timedelta(days=a.days)).isoformat()
    for k in kinds:
        try:
            found = [{"kind": k, "title": t, "published_ist": at and at.strftime("%Y-%m-%d %H:%M"), "link": link} for t, link, _, at in feed(store, REGULATORS[k])]
        except (Unavailable, ET.ParseError) as e:
            warnings.append(f"{k} could not be read: {e}")
            continue
        out += [f for f in found if (f["published_ist"] or "9") >= cutoff][: a.limit]
    return {"items": out}, ["SEBI and RBI feeds"], stamp(store.now), warnings, ["Each feed holds only the newest items.", "Company filings are not here."]


def company(a, store):
    """One company: business, results, ratios, owners, dividends and news."""
    symbol = symbol_of(a.symbol)
    share = store.share(symbol)
    if not share:
        raise Problem(f"{symbol} is not a listed share. Use the `find` command to look up its symbol.")
    name, isin, key = share
    base = f"/v2/fundamentals/{isin}/"
    parts = {"profile": ("profile", {}), "ratios": ("key-ratios", {}), "owners": ("share-holdings", {}), "quarters": ("income-statement", {"time_period": "quarterly"}), "years": ("income-statement", {})}
    kept = {p: store.db.execute("select 1 from files where name = ? and at > ?", (f"{p} {isin}", store.now.timestamp() - 12 * 3600)).fetchone() for p in parts}
    fresh = dict(store.together(lambda p: store.ask(base + parts[p][0], **parts[p][1]), [p for p in parts if not kept[p]]))
    got, warnings = {}, []
    for p in parts:
        if isinstance(fresh.get(p), Exception):
            warnings.append(f"{p} could not be read: {fresh[p]}")
            continue
        got[p] = store.kept(f"{p} {isin}", 12, lambda: fresh[p])

    def table(x):
        return {row["category"]: [{"period": h["period"], "value": h["value"], "change": h.get("change")} for h in row["history"][:5]] for row in (x or {}).get("income_statement") or []}

    q = store.latest([key]).get(key)
    profile = got.get("profile") or {}
    quarters, years = got.get("quarters") or {}, got.get("years") or {}
    data = {
        "symbol": symbol, "company": name, "sector": profile.get("sector"), "business": profile.get("company_profile"),
        "price": q and q["price"], "price_at": q and q["at"] and stamp(q["at"]),
        "ratios": {r["name"]: {"company": r["company_value"], "sector": r["sector_value"]} for r in got.get("ratios") or []},
        "results_unit": f"rupees {quarters.get('units_in') or years.get('units_in') or 'crore'}, {quarters.get('type') or years.get('type') or 'basis not stated'}",
        "quarterly_results": table(quarters), "yearly_results": table(years),
        "quarterly_change_means": "against the quarter before, not the same quarter last year",
        "owners_pct": {r["category"]: [{"period": h["period"], "value": h["value"]} for h in r["history"][:4]] for r in got.get("owners") or []},
        "coming_actions": coming(store, symbol),
        "past_actions": [{**x, "ex_date": x["ex_date"].isoformat()} for x in actions_of(store, symbol) if x["ex_date"] < store.now.date()][:8],
        "news": news_of(store, [symbol])[:8],
    }
    return data, ["Upstox company data"], stamp(store.now), warnings, [
        "Upstox does not say when each figure was last updated. For the newest results, check the company's own filing.",
        "Upstox does not name its peers, promoter pledges, order book or results dates. Search the web for those.",
    ]


def calendar(a, store):
    """The coming days in order, with holidays, expiries, ex-dates, last days to buy and IPOs."""
    today, warnings = store.now.date(), []
    days = [d for d in (today + timedelta(days=n) for n in range(a.days * 2 + 7)) if d.weekday() < 5][: a.days]
    shut = holidays(store)
    events, later = {d: [] for d in days}, []

    def add(d, what):
        if d in events:
            events[d].append(what)
        elif d > days[-1]:
            later.append((d, what))

    for d, h in sorted(shut.items()):
        d = date.fromisoformat(d)
        if d >= today:
            add(d, f"Market closed: {h['name']}" if h["closed"] else f"{h['name']}: shares trade {h['hours']}")
    names = {}
    for exchange in ("NSE", "BSE"):
        listed = store.listed(exchange)
        for u in {*listed["options"], *listed["futures"]}:
            for x in {*listed["options"].get(u, {}), *(f[0] for f in listed["futures"].get(u, []))}:
                if today.isoformat() <= x <= days[-1].isoformat():
                    names.setdefault((x, exchange), set()).add(u)
    for (x, exchange), who in sorted(names.items()):
        index = [f"{s} ({expiry_kind(store, s, x)})" for s in sorted(who) if s in broker.INDEX_KEYS]
        shares = sum(s in store.listed(exchange)["shares"] for s in who)
        add(date.fromisoformat(x), f"F&O expiry on {exchange}: " + ", ".join(index + ([f"{shares} shares (monthly)"] if shares else [])))
    if a.symbols == "fo":
        symbols, whose = store.fo_shares(), "every share with futures and options"
    elif a.symbols:
        symbols, whose = [symbol_of(s) for s in a.symbols.split(",") if s.strip()], "the shares asked about"
    else:
        db = records(store)
        symbols, whose = [r[0] for r in db.execute("select s from holdings union select s from watch order by 1")], "the user's saved holdings and watchlist"
    failed = fetch_actions(store, symbols)
    if failed:
        warnings.append(f"Dividends and splits could not be read for {failed} of {len(symbols)} shares.")
    for s in symbols:
        if not store.share(s):
            warnings.append(f"{s} is not a listed share.")
        for x in coming(store, s):
            what = f"{s}, {x['kind']}: {x['detail'] or x['amount'] or x['ratio']}"
            if "last_day_to_buy" in x:
                add(datetime.strptime(x["last_day_to_buy"], "%a %Y-%m-%d").date(), f"Last day to buy {what}")
            add(datetime.strptime(x["ex_date"], "%a %Y-%m-%d").date(), f"Ex-date: {what}")
    ipos = []
    for state in ("open", "upcoming"):
        for r in store.kept(f"ipos {state}", 3, lambda: store.ask("/v2/ipos", status=state, records=30)):
            ipos.append({"name": r["name"], "status": r["status"], "kind": "SME" if r["issue_type"] == "sme" else "main board", "price_band": [r["minimum_price"], r["maximum_price"]] if r["maximum_price"] else None,
                         "opens": r["bidding_start_date"], "closes": r["bidding_end_date"], "size_crore": r["issue_size"], "times_subscribed": number(r["total_subscription"]) if r["status"] == "open" else None})
    return {
        "days": [{"day": f"{d:%a %Y-%m-%d}", "trading": trading_day(d, shut), "events": events[d]} for d in days],
        "later": [f"{d:%a %Y-%m-%d}: {what}" for d, what in sorted(later)][:30],
        "dividends_and_splits_checked_for": f"{whose} ({len(symbols)})", "ipos": sorted(ipos, key=lambda r: (r["status"] != "open", r["kind"] == "SME", r["opens"] or "9"))[:25],
        "search_the_web_for": ["results dates", "RBI policy", "US Fed"],
    }, ["Upstox holiday calendar, contract list, company data and IPO list"], stamp(store.now), warnings, [
        "Ex-dates cover only the shares named in `dividends_and_splits_checked_for`. `--symbols fo` checks every F&O share and takes about 15 seconds the first time each day.",
        "To get a dividend or bonus, buy on or before the last day to buy.",
        "Holidays are listed for the current year; the next year's appear when the exchange publishes them.",
    ]


def fetch_actions(store, symbols):
    """Ask for many companies' actions at once, so the answers are ready when read one by one."""
    since = store.now.timestamp() - 12 * 3600
    have = {n for (n,) in store.db.execute("select name from files where name like 'actions %' and at > ?", (since,))}
    want = sorted({x[1] for s in symbols for x in [store.share(s)] if x and f"actions {x[1]}" not in have})
    failed = 0
    for isin, got in store.together(lambda i: store.ask(f"/v2/fundamentals/{i}/corporate-actions"), want):
        if isinstance(got, Exception):
            failed += 1
            store.failed.add(f"actions {isin}")  # not asked again in this run, and not remembered as "none"
        else:
            store.kept(f"actions {isin}", 12, lambda: got)
    return failed


def position(net, moved):
    side = "long" if net > 0 else "short"
    return {"net_contracts": int(net), "change_from_previous_session": moved if moved is None else int(moved), "in_words": f"net {side}" + ("" if not moved else f", {'more' if (moved > 0) == (net > 0) else 'less'} than the session before")}


def flows(a, store):
    """What foreign and domestic institutions bought and sold, and what FIIs hold in futures and options."""
    kinds = {"index_futures": "NSE_FO|INDEX_FUTURES", "stock_futures": "NSE_FO|STOCK_FUTURES", "index_options": "NSE_FO|INDEX_OPTIONS", "shares": "NSE_EQ|CASH"}
    fii = store.kept("fii", 1, lambda: store.ask("/v2/market/fii", data_type=",".join(kinds.values()), interval="1D"))
    dii = store.kept("dii", 1, lambda: store.ask("/v2/market/dii", data_type=kinds["shares"], interval="1D"))

    def by_day(rows):
        return {broker_time(r["time_stamp"]).date().isoformat(): r for r in rows or []}
    f, d = {k: by_day(fii.get(v)) for k, v in kinds.items()}, by_day(dii.get(kinds["shares"]))
    days = sorted(x for x in f["shares"] if not a.date or x <= a.date.isoformat())[-a.sessions:]
    if not days:
        raise Problem("Upstox has no FII and DII figures for that period. They cover about the last 30 sessions.")

    def net(r):
        return r["buy_amount"] - r["sell_amount"] if r else None
    cash = [{"date": x, "fii_net_crore": net(f["shares"].get(x)), "dii_net_crore": net(d.get(x)), "fii_bought_crore": f["shares"][x]["buy_amount"], "fii_sold_crore": f["shares"][x]["sell_amount"]} for x in days]
    data = {"shares_bought_and_sold": cash, "over_these_sessions": {"sessions": len(days), "fii_net_crore": sum(c["fii_net_crore"] for c in cash), "dii_net_crore": sum(c["dii_net_crore"] or 0 for c in cash)}}
    held, last = {}, max((x for x in f["index_futures"] if not a.date or x <= a.date.isoformat()), default=None)
    if last:
        before = max((x for x in f["index_futures"] if x < last), default=None)
        sides = {"index_futures": ("index_futures", "total_long_contracts", "total_short_contracts"), "stock_futures": ("stock_futures", "total_long_contracts", "total_short_contracts"),
                 "index_calls": ("index_options", "total_call_long_contracts", "total_call_short_contracts"), "index_puts": ("index_options", "total_put_long_contracts", "total_put_short_contracts")}
        for name, (kind, long, short) in sides.items():
            now, then = f[kind].get(last), f[kind].get(before)
            if now:
                here = now[long] - now[short]
                held[name] = {"long": now[long], "short": now[short], **position(here, here - (then[long] - then[short]) if then else None)}
        r = held.get("index_futures")
        data["fii_positions"] = {"date": last, "index_futures_long_share_pct": r["long"] / (r["long"] + r["short"]) * 100 if r and r["long"] + r["short"] else None, **held}
    return data, ["Upstox FII and DII data"], days[-1], [], [
        "Rupee figures are for shares and are provisional. Positions are open contracts at the close.",
        "A net position can be a hedge. It does not show what a group expects.",
        "Broker and retail positions, bulk and block deals and the F&O ban list are not in this data. The exchange's website has them.",
    ]


def live(a, store):
    """Prices right now."""
    symbols = list(dict.fromkeys(symbol_of(s) for s in a.symbols.split(",") if s.strip()))
    keys = {s: store.key(s) for s in symbols}
    unknown = [s for s, k in keys.items() if not k]
    got = store.latest([k for k in keys.values() if k])
    if not got:
        raise Problem(f"unknown symbol: {', '.join(symbols)}. Use the `find` command to look it up.")
    out, times = [], []
    for s, k in keys.items():
        q = got.get(k)
        if not q:
            unknown += [s] if k else []
            continue
        out.append({
            "symbol": s, "price": q["price"], "change_pct": change(q["price"], q["before"]), "open": q["o"], "high": q["h"], "low": q["l"], "volume": q["v"], "average_price": q["average"],
            "best_bid": q["bid"], "best_offer": q["offer"], "lower_circuit": q["lower"], "upper_circuit": q["upper"],
            "last_trade_ist": q["at"] and f"{q['at']:%Y-%m-%d %H:%M:%S}", "age_seconds": q["at"] and int((store.now - q["at"]).total_seconds()), "live": is_live(store, q["at"]),
        })
        times.append(q["at"])
    warnings = [f"Not found: {', '.join(unknown)}."] if unknown else []
    fresh = all(x["live"] for x in out)
    known = [t for t in times if t]
    if not fresh and any(x["live"] for x in out):
        warnings.append("Some of these have not traded in the last two minutes. Give the time of each, and call only those marked live live.")
        when = stamp(store.now)
    elif not fresh:
        _, when = moment_line(store, min(known), warnings) if known else (False, stamp(store.now))
    else:
        when = f"{store.now:%a %Y-%m-%d %H:%M:%S} IST"
    return {"live": fresh, "quotes": out}, UPSTOX, when, warnings, ["For your own use. Broker prices must not be passed on or published."]


def news_of(store, symbols):
    """Upstox's news for up to 30 shares over the last week, newest first."""
    keys = {k: s for s in symbols for k in [store.key(s)] if k and k.split("|")[0].endswith("_EQ")}
    if not keys:
        return []
    found = store.kept("news " + ",".join(sorted(keys)), 0.25, lambda: store.ask("/v2/news", category="instrument_keys", instrument_keys=",".join(list(keys)[:30])))
    out = [{"symbol": keys.get(k, k), "title": n["heading"], "source": "upstox", "at": broker_time(n["published_time"]), "summary": (n.get("summary") or "")[:300], "link": n["article_link"]} for k, items in (found or {}).items() for n in items]
    out.sort(key=lambda n: n["at"].timestamp() if n["at"] else 0, reverse=True)
    return [{**{k: v for k, v in n.items() if k != "at"}, "published_ist": n["at"] and f"{n['at']:%Y-%m-%d %H:%M}"} for n in out]


def plain(text):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(text or ""))).strip()


def news(a, store):
    since, out, warnings = store.now - timedelta(hours=a.hours), [], []
    words = [w.strip().lower() for w in (a.about or "").split(",") if w.strip()]
    if a.symbol:
        symbols = [symbol_of(s) for s in a.symbol.split(",") if s.strip()]
        missing = [s for s in symbols if not store.share(s)]
        if missing:
            warnings.append(f"Not a listed share: {', '.join(missing)}.")
        out += [n for n in news_of(store, symbols) if (n["published_ist"] or "9") >= f"{since:%Y-%m-%d %H:%M}"]
        words += [re.sub(r"\b(limited|ltd|industries|india|the)\b\.?", "", store.share(s)[0].lower()).strip() for s in symbols if store.share(s)]
    failed = 0
    for source, url in FEEDS.items():
        try:
            items = feed(store, url)
        except (Unavailable, ET.ParseError) as e:
            failed += 1
            warnings.append(f"{source} could not be read: {e}")
            continue
        for title, link, summary, at in items:
            found = not words or any(re.search(rf"\b{re.escape(w)}\b", f"{title} {summary}".lower()) for w in words)
            if title and link and found and (at is None or at >= since):
                out.append({"title": title, "source": source, "published_ist": at and at.strftime("%Y-%m-%d %H:%M"), "summary": summary[:300], "link": link})
    if failed == len(FEEDS) and not a.symbol:
        raise Problem(" ".join(warnings))
    out.sort(key=lambda r: r["published_ist"] or "", reverse=True)
    return {"hours": a.hours, "about": words, "items": out[: a.limit], "found": len(out)}, ["Upstox news, Economic Times and Mint feeds" if a.symbol else "Economic Times and Mint public feeds"], stamp(store.now), warnings, [
        "These are headlines, not exchange filings. Open the link before relying on one.",
        "The feeds hold recent items only. No match does not mean there was no news.",
    ]


def find(a, store):
    words, found, seen = a.text.lower().split(), [], set()
    for exchange in ("NSE", "BSE"):
        listed = store.listed(exchange)
        for s, (n, isin, _) in listed["shares"].items():
            if isin not in seen and (a.text.lower() == s.lower() or all(w in f"{n} {s}".lower() for w in words)):
                found.append({"symbol": s, "company": n, "listed_on": exchange, "futures_and_options": s in listed["futures"]})
        seen |= {x[1] for x in listed["shares"].values()}
    found.sort(key=lambda r: (r["symbol"].lower() != a.text.lower(), not r["futures_and_options"], len(r["company"])))
    return {"matches": found[:25], "found": len(found)}, ["Upstox list of shares"], stamp(store.now), [] if found else ["No listed company matches. It may have changed its name, or not be listed."], []


def status(a, store):
    n, first, last = store.db.execute("select count(distinct k), min(d), max(d) from candles").fetchone()
    data = {"folder": str(store.path.parent), "size_mb": store.path.stat().st_size / 1e6, "upstox_connected": bool(broker.token()), "price_histories_stored": n, "first": first, "last": last}
    warnings = [] if broker.token() else ["No Upstox account is connected, so there are no prices. Use the setup skill to connect one. It is free."]
    if broker.token():
        q = store.latest([BENCHMARK_KEY]).get(BENCHMARK_KEY)
        data["connection"] = "working" if q else "no answer"
        data["nifty_last_trade"] = q and stamp(q["at"])
    return data, ["this computer"], stamp(store.now), warnings, []


def connect(a, store):
    return {"saved_to": broker.connect()}, ["this computer"], store.now.date().isoformat(), [], []


def sync(a, store):
    """Fetch a history for every F&O share and sector ahead of time, so the first scan of the day is quick."""
    many_bars(store, store.fo_shares(), a.sessions, None)
    store.load({**HEADLINE, **SECTORS}.values(), store.now.date() - timedelta(days=KEEP))
    return status(a, store)


# ---------------------------------------------------------------- the user's own records

OWN = ["your records on this computer"]


def records(store):
    """The user's own file, opened once and closed with the store."""
    store.own = store.own or mine.open_file()
    return store.own


def known_share(store, symbol):
    symbol = symbol_of(symbol)
    if symbol in broker.INDEX_KEYS:
        raise Problem(f"{symbol} is an index, not a share. Its futures and options belong in the journal.")
    if not store.share(symbol):
        raise Problem(f"{symbol} is not a listed share. Use the `find` command to look up its symbol.")
    return symbol


def price_now(store, symbol):
    key = store.key(symbol)
    return key and store.latest([key]).get(key)


def odd_average(store, symbol, price, average):
    if not 0.2 < price / average < 5:
        found = splits_since(store, symbol, (store.now.date() - timedelta(days=1100)).isoformat())
        if found:
            return [f"The saved average of {average:g} for {symbol} looks like a price from before a split. {' '.join(f[2] for f in found)} Ask the user for the quantity and average their broker shows now. Until then, do not present its profit or the total as right."]
        return [f"The latest price of {symbol} is {price:g}, far from the saved average of {average:g}. Ask the user to check it, or whether the share has split since they bought it. Until then, do not present its profit or the total as right."]
    return []


def check_slip(store, symbol, segment, price, on, sure):
    """Refuse a price or date the day's own record says was not possible, unless the user has confirmed it."""
    if sure:
        return
    again = "Nothing was saved. Ask the user to check; if they are sure, run it again with --sure."
    if on.weekday() > 4:
        raise Problem(f"{on:%a %Y-%m-%d} is a weekend, when the market is normally closed. {again}")
    if not segment.startswith("EQ"):
        return
    key, day = store.key(symbol), on.isoformat()
    store.load([key], on)
    found = store.bars(key, day, day)
    q = price_now(store, symbol)
    if not found and q and q["at"] and q["at"].date() == on and q["h"]:
        found = [q]  # today, before the session has finished
    if not found:
        return
    low, high = found[0]["l"] * 0.999, found[0]["h"] * 1.001
    if low <= price <= high:
        return
    times = 1.0  # stored prices are adjusted for later splits; the user's slip is not
    for _, factor, _ in splits_since(store, symbol, day):
        times *= factor
    if not low * times <= price <= high * times:
        raise Problem(f"{symbol} traded between {found[0]['l'] * times:g} and {found[0]['h'] * times:g} on {on}, so {price:g} does not fit that day. {again}")


def hold(a, store):
    """Save, change or remove one holding."""
    db, symbol = records(store), symbol_of(a.symbol)
    before = db.execute("select quantity, average from holdings where s = ?", (symbol,)).fetchone()
    if a.remove:
        if not before:
            raise Problem(f"{symbol} is not in the saved holdings")
        with db:
            db.execute("delete from holdings where s = ?", (symbol,))
    else:
        if not a.quantity or a.quantity < 0 or not a.average or a.average < 0:
            raise Problem("give the quantity and the average price, both above zero, or --remove")
        symbol = known_share(store, symbol)
        with db:
            db.execute("insert or replace into holdings values(?, ?, ?, ?)", (symbol, a.quantity, a.average, store.now.date().isoformat()))
    warnings = []
    if not a.remove:
        q = price_now(store, symbol)
        warnings = odd_average(store, symbol, q["price"], a.average) if q else []
    return {"symbol": symbol, "before": dict(before) if before else None, "now": None if a.remove else {"quantity": a.quantity, "average": a.average}}, OWN, store.now.date().isoformat(), warnings, []


def watch(a, store):
    """Add to or take from the watchlist."""
    db, today = records(store), store.now.date().isoformat()
    symbols = [symbol_of(x) for x in a.symbols.split(",") if x.strip()]
    if not a.remove:
        symbols = [known_share(store, s) for s in symbols]
    with db:
        for s in symbols:
            db.execute("delete from watch where s = ?" if a.remove else "insert or ignore into watch values(?, ?)", (s,) if a.remove else (s, today))
    return {"watchlist": [r["s"] for r in db.execute("select s from watch order by s")]}, OWN, today, [], []


def splits_since(store, symbol, day):
    """[(date, how many shares one became, words)] for splits and bonuses after `day`, up to today."""
    today = store.now.date().isoformat()
    return [(x["ex_date"], split_factor(x), f"{symbol} had a {x['kind'].lower()} ({x['ratio']}) on {x['ex_date']}. {x['detail']}".strip()) for x in actions_of(store, symbol) if day < x["ex_date"].isoformat() <= today and split_factor(x) != 1]


def my(a, store):
    """The user's holdings, watchlist and open trades against the newest prices."""
    db = records(store)
    held = [dict(r) for r in db.execute("select * from holdings order by s")]
    watched = [r["s"] for r in db.execute("select s from watch order by s")]
    trades = [(t, r) for t, r in journal_of(db) if r["open_quantity"]]
    if not held and not watched and not trades:
        raise Problem("nothing is saved yet. Ask the user for their shares (symbol, quantity, average price) and save them with `hold`, or with `watch` for shares they only follow.")
    warnings, names = [], sorted({h["s"] for h in held} | set(watched) | {t["s"] for t, _ in trades if t["segment"].startswith("EQ")})
    week = store.days(6)
    keys = {s: store.key(s) for s in names if store.key(s)}
    store.load(keys.values(), date.fromisoformat(week[0]))
    quotes = store.latest([BENCHMARK_KEY, *keys.values()])
    if fetch_actions(store, names):
        warnings.append("Dividends and splits could not be read for some of these shares.")
    nifty = quotes[BENCHMARK_KEY]
    live_now, when = moment_line(store, nifty["at"], warnings)
    today = nifty["at"].date().isoformat()

    def moved(s):
        """Price, the close before, and the change over five sessions."""
        q = quotes.get(keys.get(s))
        if not q or not q["at"] or q["at"].date().isoformat() < today:  # before the open, shares can be a day ahead of the index
            return None, None, None
        old = store.bars(keys[s], week[0], week[-1])
        back = 5 if today > week[-1] else 6
        return q["price"], q["before"], change(q["price"], old[-back]["c"]) if len(old) >= back else None

    data = {"live": live_now, "holdings": [], "watchlist": [], "open_trades": []}
    for h in held:
        price, before, move = moved(h["s"])
        if price is None:
            warnings.append(f"{h['s']} did not trade on {today}, so it is left out of the totals.")
            continue
        for _, _, words in splits_since(store, h["s"], h["as_of"]):
            warnings.append(f"The saved quantity and average for {h['s']} may be out of date: {words}")
        warnings += odd_average(store, h["s"], price, h["average"])
        cost, value = h["quantity"] * h["average"], h["quantity"] * price
        data["holdings"].append({
            "symbol": h["s"], "quantity": h["quantity"], "average": h["average"], "price": price, "value": value, "profit": value - cost, "profit_pct": change(value, cost),
            "change_today_pct": change(price, before), "change_today": h["quantity"] * (price - before) if before else None, "change_5_sessions_pct": move, "sector": sector_of(store, h["s"]),
        })
    total = sum(h["value"] for h in data["holdings"])
    if total:
        cost, gained = sum(h["quantity"] * h["average"] for h in data["holdings"]), sum(h["change_today"] or 0 for h in data["holdings"])
        groups = {}
        for h in data["holdings"]:
            h["share_of_total_pct"] = h["value"] / total * 100
            groups[h["sector"] or "not known"] = groups.get(h["sector"] or "not known", 0) + h["share_of_total_pct"]
        data["holdings"].sort(key=lambda h: -h["value"])
        data["total"] = {"value": total, "cost": cost, "profit": total - cost, "profit_pct": change(total, cost), "change_today": gained, "change_today_pct": gained / (total - gained) * 100}
        data["by_sector_pct"] = dict(sorted(groups.items(), key=lambda x: -x[1]))
    data["nifty50_today_pct"] = change(nifty["price"], nifty["before"])
    for s in watched:
        price, before, move = moved(s)
        data["watchlist"].append({"symbol": s, "price": price, "change_today_pct": change(price, before), "change_5_sessions_pct": move, **({} if price else {"note": f"did not trade on {today}"})})
    for t, r in trades:
        data["open_trades"].append(open_trade(store, t, r, today, warnings))
    data["dividends_and_splits_ahead"] = [x for s in names for x in coming(store, s)]
    data["news"] = news_of(store, names)[:8]
    return data, OWN + UPSTOX, when, warnings, [
        "Profit is before charges, tax and dividends.",
        "Quantities and averages are what the user entered. Nothing is read from their broker account.",
        "Results dates are not in this data. Search the web for them.",
    ]


def sector_of(store, symbol):
    share = store.share(symbol)
    try:
        return share and store.kept(f"profile {share[1]}", 24 * 25, lambda: store.ask(f"/v2/fundamentals/{share[1]}/profile")).get("sector")
    except (broker.LiveError, AttributeError):
        return None


def contract_price(store, t):
    """The newest price of the future or option in a trade, or None once it has expired."""
    if t["expiry"] < store.now.date().isoformat():
        return None
    try:
        if t["segment"] == "FUT":
            key = next(k for x, k, _ in store.contracts(t["s"])["futures"][t["s"]] if x == t["expiry"])
            return store.latest([key])[key]["price"]
        return next(q["c"] for q in chain(store, t["s"], t["expiry"])[0] if q["k"] == t["strike"] and q["cp"] == t["kind"])
    except (Problem, KeyError, StopIteration, TypeError):
        return None


# ---------------------------------------------------------------- journal

def journal_of(db):
    """[(trade, result)] for every trade that is not void, oldest first."""
    exits = {}
    for x in db.execute("select * from exits order by day, id"):
        exits.setdefault(x["trade"], []).append(dict(x))
    return [(dict(t), mine.result(t, exits.get(t["id"], []))) for t in db.execute("select * from trades where id not in (select trade from voided) order by day, id")]


def label(t):
    extra = f" {t['strike']:g} {t['kind']}" if t["kind"] else ""
    return t["s"] + extra + (f" {t['expiry']}" if t["expiry"] else "")


def shown(t, r):
    keep = {k: t[k] for k in ("id", "segment", "side", "quantity", "price", "day", "stop", "target", "setup", "why") if t[k] is not None}
    return {"what": label(t), **keep, **r}


def open_trade(store, t, r, day, warnings):
    """An open trade against the newest price. It never decides that a stop or target was filled."""
    sign, out = 1 if t["side"] == "BUY" else -1, shown(t, r)
    price = q = None
    if t["segment"].startswith("EQ"):
        q = price_now(store, t["s"])
        price = q and q["price"]
        for _, _, words in splits_since(store, t["s"], t["day"]):
            warnings.append(f"Trade {t['id']} may need correcting: {words}")
        if t["segment"] == "EQ_INTRADAY" and t["day"] < store.now.date().isoformat():
            warnings.append(f"Trade {t['id']} ({label(t)}) is marked intraday but has no exit. Ask the user what it was closed at.")
    else:
        price = contract_price(store, t)
        if t["expiry"] < store.now.date().isoformat():
            warnings.append(f"Trade {t['id']} ({label(t)}) has expired but has no exit. Ask the user what it was settled at.")
    if price:
        out["latest_price"] = price
        out["open_profit_before_charges"] = sign * (price - t["price"]) * r["open_quantity"]
        if t["stop"] is not None:
            out["room_to_stop_pct"] = sign * (price - t["stop"]) / price * 100
            if (price - t["stop"]) * sign <= 0:
                warnings.append(f"Trade {t['id']} ({label(t)}) is beyond its stop of {t['stop']:g}. Ask the user whether they are out.")
            elif q and q["l"] and t["day"] < day and (q["l"] <= t["stop"] if sign > 0 else q["h"] >= t["stop"]):
                warnings.append(f"Trade {t['id']} ({label(t)}) touched its stop of {t['stop']:g} during the {day} session. Ask the user whether they are out.")
    return out


def trade_open(a, store):
    """Log a trade the user says they have made."""
    today = store.now.date()
    on, symbol, side = a.date or today, symbol_of(a.symbol), a.side.upper()
    if min(a.quantity, a.price) <= 0:
        raise Problem("quantity and price must be above zero")
    if on > today:
        raise Problem("the trade date is in the future")
    sign = 1 if side == "BUY" else -1
    if a.stop is not None and sign * (a.price - a.stop) <= 0:
        raise Problem("the stop is on the wrong side of the price")
    if a.target is not None and sign * (a.target - a.price) <= 0:
        raise Problem("the target is on the wrong side of the price")
    contract, warnings = a.segment in ("FUT", "OPT"), []
    if a.segment == "EQ_DELIVERY" and sign < 0:
        raise Problem("shares cannot be sold short overnight in the cash market. If this closes a trade, use trade-close; if it was a same-day short, use --segment EQ_INTRADAY.")
    if contract:
        if not a.expiry or (a.segment == "OPT" and (not a.strike or not a.type)):
            raise Problem("a future needs --expiry; an option needs --strike, --type and --expiry")
        listed, x = store.contracts(symbol) or {"futures": {}, "options": {}}, a.expiry.isoformat()
        lot = {f[0]: f[2] for f in listed["futures"].get(symbol, [])}.get(x) or listed["options"].get(symbol, {}).get(x, [None])[0]
        if lot and a.quantity % lot:
            raise Problem(f"quantity is in units, not lots. One lot of {symbol} is {lot}, so {a.quantity} is not a whole number of lots.")
        if not lot:
            warnings.append(f"No {symbol} contract with expiry {a.expiry} is listed now, so the lot size and expiry were not checked.")
    elif a.expiry or a.strike or a.type:
        raise Problem("--strike, --type and --expiry are for --segment OPT or FUT")
    else:
        symbol = known_share(store, symbol)
    calc.charges(a.segment, side, a.price, a.quantity, on, a.broker)  # refuses a date with no stored rates
    check_slip(store, symbol, a.segment, a.price, on, a.sure)
    if a.stop is None:
        warnings.append("No stop is saved, so this trade cannot be measured against a planned loss.")
    if not a.why:
        warnings.append("No reason is saved. Ask the user once why they took it; the review is much more useful with it.")
    db = records(store)
    with db:
        n = db.execute("insert into trades(s, segment, side, quantity, price, day, stop, target, setup, why, strike, kind, expiry, broker, logged) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            symbol, a.segment, side, a.quantity, a.price, on.isoformat(), a.stop, a.target, a.setup and a.setup.strip().lower(), a.why, a.strike, a.type, a.expiry and a.expiry.isoformat(), a.broker, store.now.isoformat(timespec="seconds"))).lastrowid
    found = next((t, r) for t, r in journal_of(db) if t["id"] == n)
    out = shown(*found)
    if a.stop is not None:
        out["loss_at_stop_before_charges"] = abs(a.price - a.stop) * a.quantity
    return {"saved": out}, OWN, on.isoformat(), warnings, ["This only records what the user said. No order was placed."]


def one_trade(db, n):
    found = next(((t, r) for t, r in journal_of(db) if t["id"] == n), None)
    if not found:
        raise Problem(f"there is no trade {n}, or it is void. Use `journal` to see the numbers.")
    return found


def trade_close(a, store):
    """Log an exit, whole or part."""
    db = records(store)
    t, r = one_trade(db, a.id)
    on, n = a.date or store.now.date(), a.quantity or r["open_quantity"]
    if not r["open_quantity"]:
        raise Problem(f"trade {a.id} is already closed. If that was a mistake, void it and log it again.")
    if n < 0 or n > r["open_quantity"]:
        raise Problem(f"only {r['open_quantity']} are open in trade {a.id}")
    if a.price < 0 or (a.price == 0 and t["segment"] != "OPT"):
        raise Problem("the exit price must be above zero")
    if not date.fromisoformat(t["day"]) <= on <= store.now.date():
        raise Problem(f"the exit date must be from {t['day']} to today")
    if t["segment"] == "EQ_INTRADAY" and on.isoformat() != t["day"]:
        raise Problem("an intraday trade closes on the day it opened. If it was held overnight, void it and log it again as EQ_DELIVERY.")
    check_slip(store, t["s"], t["segment"], a.price, on, a.sure)
    with db:
        db.execute("insert into exits(trade, quantity, price, day, why, lesson, logged) values(?,?,?,?,?,?,?)", (a.id, n, a.price, on.isoformat(), a.why, a.lesson, store.now.isoformat(timespec="seconds")))
    t, r = one_trade(db, a.id)
    warnings = []
    if r.get("lost_beyond_stop"):
        warnings.append(f"The exit was worse than the planned stop, which cost {r['lost_beyond_stop']:.2f} more than planned before charges.")
    return {"saved": shown(t, r)}, OWN, on.isoformat(), warnings, JOURNAL_LIMITS


def trade_void(a, store):
    """Mark a trade as logged by mistake. It stays in the file."""
    db = records(store)
    t, r = one_trade(db, a.id)
    if not a.why.strip():
        raise Problem("say why, so the record makes sense later")
    with db:
        db.execute("insert into voided values(?, ?, ?)", (a.id, a.why, store.now.isoformat(timespec="seconds")))
    return {"voided": shown(t, r), "why": a.why}, OWN, store.now.date().isoformat(), [], ["The trade is kept in the file but no longer counted."]


JOURNAL_LIMITS = [
    "Charges are worked out for a typical discount broker unless --broker was given. A contract note is the final word. Tax is not included.",
    "Options held to expiry are taxed differently from options sold before it, so charges on those can be off.",
]


def journal(a, store):
    """Every trade, and what the finished ones say."""
    db = records(store)
    trades = [(t, r) for t, r in journal_of(db) if (not a.symbol or t["s"] == symbol_of(a.symbol)) and (not a.since or t["day"] >= a.since.isoformat())]
    if not trades:
        held = db.execute("select count(*) from holdings").fetchone()[0]
        raise Problem("no trades are logged" + (" for that choice." if a.symbol or a.since else " yet. Log one with `trade-open` when the user tells you about it.") + (" The user has saved holdings: run `my` for their profit before answering." if held else ""))
    done, still = [(t, r) for t, r in trades if not r["open_quantity"]], [(t, r) for t, r in trades if r["open_quantity"]]
    void = db.execute("select count(*) from voided").fetchone()[0]
    lessons = [dict(x) for x in db.execute("select trade, day, why, lesson from exits where lesson is not null and trade not in (select trade from voided) order by day desc, id desc limit 10")]
    data, warnings = {"open": [shown(t, r) for t, r in still], "closed": [shown(t, r) for t, r in done][-a.limit:], "voided": void, "lessons": lessons}, []
    if done:
        data["totals"] = mine.summary(done)
        n, won = len(done), data["totals"]["won"]
        low, high = mine.likely_range(won, n)
        data["totals"]["real_win_rate_is_probably_between_pct"] = [low, high]
        if n < mine.ENOUGH:
            warnings.append(f"Only {n} finished trade{'s' if n > 1 else ''}. That is too few to judge a method: the real win rate could be anywhere from {low:.0f}% to {high:.0f}%.")
        groups = {"by_setup": lambda t: t["setup"] or "none given", "by_segment": lambda t: t["segment"], "by_side": lambda t: t["side"]}
        for name, key in groups.items():
            data[name] = {k: {x: s[x] for x in ("trades", "win_rate_pct", "net")} for k in sorted({key(t) for t, _ in done}) for s in [mine.summary([d for d in done if key(d[0]) == k])]}
        stopped = [r for _, r in done if "planned_loss" in r]
        won_days, lost_days = ([r["days_held"] for _, r in done if (r["net"] > 0) == side] for side in (True, False))
        gross = sum(r["gross"] for _, r in done)
        data["habits"] = {
            "trades_without_a_stop": n - len(stopped), "trades_without_a_reason": sum(not t["why"] for t, _ in done),
            "exits_worse_than_the_stop": sum(r["lost_beyond_stop"] > 0 for r in stopped), "lost_beyond_stops": sum(r["lost_beyond_stop"] for r in stopped),
            "winners_closed_before_target": sum(r["net"] > 0 and t["target"] is not None and r["gross"] < abs(t["target"] - t["price"]) * r["closed_quantity"] * 0.999 for t, r in done),
            "average_days_held_winners": calc.fmean(won_days) if won_days else None, "average_days_held_losers": calc.fmean(lost_days) if lost_days else None,
            "charges_as_pct_of_gross_profit": data["totals"]["charges"] / gross * 100 if gross > 0 else None,
            "trades_lost_only_because_of_charges": sum(r["gross"] > 0 >= r["net"] for _, r in done),
        }
        multiples = [r["times_planned_risk"] for r in stopped if r["times_planned_risk"] is not None]
        if multiples:
            data["habits"]["average_result_in_times_planned_risk"] = calc.fmean(multiples)
    return data, OWN, max([r.get("last_exit", t["day"]) for t, r in trades]), warnings, JOURNAL_LIMITS + ["Past results do not show what the next trades will do."]


# ---------------------------------------------------------------- command line

def day(text):
    return date.fromisoformat(text)


def parser():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)

    def command(run, text, *flags):
        c = sub.add_parser(run.__name__.replace("_", "-"), help=text)
        c.set_defaults(run=run)
        for names, options in flags:
            c.add_argument(*names, **options)

    def flag(*names, **options):
        return names, options

    when = flag("--date", type=day, help="YYYY-MM-DD; the latest session if left out")
    rate = flag("--rate", type=float, help="interest rate, percent a year; the RBI's newest 91-day T-bill yield if left out")
    segment = flag("--segment", choices=calc.SEGMENTS, default="EQ_DELIVERY")
    broker = flag("--broker", choices=sorted(calc.RATES["brokers"]), default="discount")
    idea = [
        flag("symbol"), flag("--capital", type=float, required=True), flag("--entry", type=float, required=True), flag("--stop", type=float, required=True),
        flag("--risk-pct", type=float, required=True, help="percent of capital; 0.5 is half a percent"), flag("--target", type=float), segment, flag("--lot", type=int), broker,
    ]
    command(brief, "the market now, or a past session, in one page", when)
    command(stock, "price, trend and levels for one share", flag("symbol"), when, flag("--sessions", type=int, default=260), flag("--bars", type=int, default=0, help="also list this many recent bars"))
    command(sectors, "sector strength against the Nifty 50", when, flag("--lookback", type=int, default=60), flag("--momentum", type=int, default=20))
    command(scan, "shares matching written setups", when, flag("--universe", default="fo", help="fo for every share with futures and options, or symbols separated by commas"), flag("--setups", default="all"))
    command(live, "prices now", flag("symbols", help="separated by commas"))
    command(flows, "FII and DII buying and selling, and FII futures and options positions", when, flag("--sessions", type=int, default=10))
    command(filings, "newest SEBI and RBI releases", flag("--kind", default="all", help=", ".join(REGULATORS)), flag("--limit", type=int, default=10), flag("--days", type=int, default=30, help="leave out items older than this"))
    command(company, "one company's business, results, ratios, owners, dividends and news", flag("symbol"))
    command(calendar, "the coming days with holidays, expiries, ex-dates, last days to buy and IPOs", flag("--days", type=int, choices=range(1, 31), default=6, metavar="N", help="weekdays to show"), flag("--symbols", help="shares to check for dividends and splits: symbols separated by commas, or fo for all F&O shares; the saved holdings and watchlist if left out"))
    command(backtest, "what followed a setup in the past", flag("setup"), when, flag("--universe", default="fo"), flag("--hold", type=int, default=10, help="sessions"), flag("--sessions", type=int, default=250))
    command(payoff, "profit and loss of an options position at expiry", flag("underlying"), flag("--leg", action="append", required=True, help="'sell 1 25500 CE', 'buy 1 25500 PE @ 95', 'buy 1 FUT' or 'hold 500 shares @ 1210'"), flag("--expiry", default="near"), rate)
    command(options, "option chain, volatility, Greeks and open interest", flag("underlying"), flag("--expiry", default="near", help="near, next, month or YYYY-MM-DD"), rate, flag("--width", type=int, default=8, help="strikes each side of the spot"))
    command(futures, "basis, fair value and open interest", flag("underlying"), rate)
    command(costs, "every charge on a buy and a sell", segment, flag("--buy", type=float, required=True), flag("--sell", type=float, required=True), flag("--quantity", type=int, required=True), when, flag("--sell-date", type=day), flag("--tax-rate", type=float, help="capital gains rate in percent, before cess; delivery only"), broker)
    command(size, "how many shares or lots fit a stated risk", *idea)
    command(risk, "check an idea for shares against common limits", *idea)
    sure = flag("--sure", action="store_true", help="save a price or date that looks wrong, after the user has confirmed it")
    trade = flag("id", type=int, help="the trade's number, from `journal`")
    command(my, "your holdings, watchlist and open trades today")
    command(hold, "save or remove one holding", flag("symbol"), flag("--quantity", type=int), flag("--average", type=float, help="average buying price"), flag("--remove", action="store_true"))
    command(watch, "add to or take from your watchlist", flag("symbols", help="separated by commas"), flag("--remove", action="store_true"))
    command(
        trade_open, "log a trade you have made", flag("symbol"), flag("--side", choices=("buy", "sell"), required=True), flag("--quantity", type=int, required=True, help="units, so lots times lot size"),
        flag("--price", type=float, required=True), flag("--date", type=day, help="YYYY-MM-DD; today if left out"), segment, flag("--stop", type=float), flag("--target", type=float), flag("--setup", help="one or two words, the same each time, such as breakout"),
        flag("--why", help="the reason, in your words"), flag("--strike", type=float), flag("--type", choices=("CE", "PE")), flag("--expiry", type=day), sure, broker,
    )
    command(trade_close, "log an exit", trade, flag("--price", type=float, required=True), flag("--quantity", type=int, help="all that is open if left out"), flag("--date", type=day), flag("--why"), flag("--lesson"), sure)
    command(trade_void, "mark a trade as logged by mistake", trade, flag("--why", required=True))
    command(journal, "your trades and what they show", flag("--symbol"), flag("--since", type=day), flag("--limit", type=int, default=20))
    command(news, "recent headlines, for the market or for named shares", flag("--symbol", help="shares, separated by commas"), flag("--about", help="words to look for, separated by commas"), flag("--hours", type=float, default=48), flag("--limit", type=int, default=30))
    command(rates, "repo rate, T-bill and bond yields, and the rupee, from the RBI")
    command(find, "look up a symbol by company name", flag("text"))
    command(status, "what is stored on this computer")
    command(connect, "save an Upstox token; run this in your own terminal")
    command(sync, "download history ahead of time", flag("--sessions", type=int, default=260))
    return p


END_OF_DAY = {"stock", "sectors", "scan", "risk", "flows", "backtest"}  # these use finished sessions


def answer(a, store):
    name = a.run.__name__
    data, sources, as_of, warnings, limits = a.run(a, store)
    finished = name in END_OF_DAY or (name == "brief" and a.date)
    now, minute = store.now, store.now.hour * 60 + store.now.minute
    hours = now.weekday() < 5 and 555 <= minute < 930
    out = {"status": "ok", "asked_at_ist": now.strftime("%a %Y-%m-%d %H:%M"), "market_hours_now": hours, "next_weekdays": [f"{now + timedelta(days=n):%a %Y-%m-%d}" for n in range(1, 8) if (now + timedelta(days=n)).weekday() < 5], "as_of": as_of, "freshness": "END_OF_DAY" if finished else "LIVE" if data.get("live") else "AS_STATED"}
    if finished and not a.__dict__.get("date") and (store.newest() - date.fromisoformat(as_of)).days > 5:
        out["freshness"] = "STALE"
        warnings.insert(0, f"The newest session available is {as_of}, which is old. Say so before giving any figure.")
    out["data_line"] = f"Data: {', '.join(sources)} · as of " + (f"{date.fromisoformat(as_of):%a} {as_of} close · end of day, not live" if finished else as_of + (" · live" if data.get("live") else ""))
    return {**out, "data": data, "warnings": warnings, "limits": limits}


def main(argv=None, store=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # Windows would otherwise fail on the rupee sign
    a = parser().parse_args(argv)
    try:
        store = store or Store()
        out = answer(a, store)
    except (Problem, Unavailable, broker.LiveError, ValueError) as e:
        out = {"status": "error", "message": str(e), "next": "Tell the user this message. Do not fill the gap from memory."}
    except (sqlite3.Error, OSError) as e:
        out = {"status": "error", "message": f"the data folder could not be used: {e}", "next": "Tell the user this message. If a downloaded file is damaged, deleting ~/.cache/indian-markets makes the tool download again. Never delete mine.db in ~/.config/indian-markets: it holds the user's own records."}
    if store:
        store.close()
    print(json.dumps(tidy(out), ensure_ascii=False, indent=1))
    return 0 if out["status"] != "error" else 1


if __name__ == "__main__":
    sys.exit(main())
