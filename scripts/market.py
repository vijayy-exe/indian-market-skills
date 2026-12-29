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
from store import HOST, MEMBERS, NotFound, Store, Unavailable, number, rows  # noqa: E402

BENCHMARK = "Nifty 50"
HEADLINE = (BENCHMARK, "Nifty Next 50", "Nifty Bank", "NIFTY Midcap 100", "NIFTY Smallcap 100", "India VIX")
SECTORS = (
    "Nifty Bank", "Nifty Private Bank", "Nifty PSU Bank", "Nifty Financial Services", "Nifty IT", "Nifty Auto",
    "Nifty Pharma", "Nifty Healthcare Index", "Nifty FMCG", "Nifty Metal", "Nifty Energy", "Nifty Oil & Gas",
    "Nifty Realty", "Nifty Infrastructure", "Nifty Media", "Nifty Consumer Durables",
)
FEEDS = {
    "economic_times": "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms",
    "mint": "https://www.livemint.com/rss/markets",
}
REGULATORS = {"sebi": "https://www.sebi.gov.in/sebirss.xml", "rbi": "https://www.rbi.org.in/pressreleases_rss.xml"}
FILINGS = {
    "announcements": "Online_announcements", "results": "Financial_Results", "board_meetings": "Board_Meetings",
    "corporate_actions": "Corporate_action", "insider_trading": "Insider_Trading",
}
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


def bars_for(store, symbol, end, sessions):
    """(bars, notes). NSE's files are not adjusted for splits, so this looks for them.

    An opening gap close to a common split ratio is adjusted for. Any other very large gap cuts the
    history there, because it could be a demerger, a rights issue or a real fall.
    """
    days = store.recent_days("shares", sessions, end)
    if not days:
        return [], []
    bars = store.table("select d, o, h, l, c, v, t, dq from shares where s = ? and d between ? and ? order by d", (symbol, days[0], end))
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
            notes.append(f"{symbol} opened at {ratio:.2f} times its previous close on {now['d']}, which may be a demerger, a bonus or a real move. Only sessions from that date are used.")
            return bars[i:], notes
        factor *= split
        notes.append(f"{symbol} opened at {ratio:.2f} times its previous close on {now['d']}. This looks like a split or bonus that turned 1 share into {round(1 / split)}, so earlier prices are divided by {round(1 / split)}. The price alone does not show which it was; confirm it before naming it.")
    if factor != 1 and bars:
        scale(bars[0], factor)
    return bars, notes


def scale(bar, factor):
    for k in "ohlc":
        bar[k] = bar[k] and bar[k] * factor
    for k in ("v", "dq"):
        bar[k] = bar[k] and bar[k] / factor


# ---------------------------------------------------------------- commands
# Each returns (data, sources, as_of, warnings, limits).

def brief(a, store):
    store.load("indices", 6, a.date)
    store.load("shares", 1, a.date)
    store.load("fo", 1, a.date)
    day = store.last_day("indices", a.date)
    if not day:
        raise Problem("no session could be downloaded")
    week = store.recent_days("indices", 6, day)
    now = {r["s"]: r for r in store.table("select * from indices where d = ?", (day,))}
    then = {r["s"]: r["c"] for r in store.table("select s, c from indices where d = ?", (week[0],))} if len(week) == 6 else {}

    def line(name):
        r = now.get(name)
        return r and {"index": name, "close": r["c"], "change_pct": r["pct"], "change_5_sessions_pct": change(r["c"], then.get(name)), "pe": r["pe"], "pb": r["pb"]}

    warnings, data = [], {
        "indices": [x for x in map(line, HEADLINE) if x],
        "sectors": sorted((x for x in map(line, SECTORS) if x and x["change_pct"] is not None), key=lambda x: -x["change_pct"]),
    }
    if store.last_day("shares", a.date) == day:
        listed = {s: n for s, n, _ in store.members("nifty500")}
        moves = []
        for r in store.table("select * from shares where d = ?", (day,)):
            if r["s"] in listed and r["p"]:
                if r["o"] and not GAP_DOWN < r["o"] / r["p"] < GAP_UP:
                    warnings.append(f"{r['s']} opened at {r['o'] / r['p']:.2f} times its previous close, which may be a split or bonus. It is left out of the movers.")
                    continue
                moves.append({"symbol": r["s"], "company": listed[r["s"]], "close": r["c"], "change_pct": change(r["c"], r["p"]), "traded_value_crore": (r["t"] or 0) / 1e7})
        up = sum(m["change_pct"] > 0 for m in moves)
        down = sum(m["change_pct"] < 0 for m in moves)
        moves.sort(key=lambda m: -m["change_pct"])
        data["breadth_nifty500"] = {"rose": up, "fell": down, "unchanged": len(moves) - up - down, "counted": len(moves)}
        data["largest_rises"], data["largest_falls"] = moves[:5], moves[:-6:-1]
        data["most_traded"] = sorted(moves, key=lambda m: -m["traded_value_crore"])[:5]
    else:
        warnings.append("The shares file for this session is missing, so there is no breadth or list of movers.")
    if store.last_day("fo", a.date) == day:
        data["options_near_expiry"] = []
        for u in ("NIFTY", "BANKNIFTY"):
            try:
                quotes, expiry = quotes_for(store, u, day, "near")
            except Problem as e:
                warnings.append(str(e))
                continue
            oi = calc.open_interest(quotes)
            data["options_near_expiry"].append({"underlying": u, "expiry": expiry, "expiry_kind": expiry_kind(store, u, day, expiry), "put_call_ratio": oi["put_call_ratio"], "largest_call_strike": oi["largest_calls"][0]["strike"], "largest_put_strike": oi["largest_puts"][0]["strike"]})
    return data, ["NSE index closes", "NSE daily shares file", "NSE daily derivatives file"], day, warnings, [
        "This describes a finished session. It does not say what happens next.",
        "Nifty 500 membership is today's list, not the list on an earlier date.",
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


def need_bars(store, symbol, end, sessions):
    day = store.last_day("shares", end)
    if not day:
        raise Problem("no session could be downloaded")
    bars, notes = bars_for(store, symbol, day, sessions)
    if not bars:
        raise Problem(f"{symbol} is not in the NSE shares files for this period. Use the `find` command to look up its symbol.")
    return bars, notes, day


def flags_for(store, symbol, day, last=None):
    """What the exchange itself has marked against a share, its price band, and any F&O ban."""
    d = date.fromisoformat(day)
    out = {}
    marks = {
        "GSM": "graded surveillance (GSM), stage", "Long_Term_Additional_Surveillance_Measure (Long Term ASM)": "long-term additional surveillance (ASM), stage",
        "Short_Term_Additional_Surveillance_Measure (Short Term ASM)": "short-term additional surveillance (ASM), stage",
        "ESM": "enhanced surveillance (ESM), stage", "Insolvency_Resolution_Process(IRP)": "insolvency process, stage",
    }
    yes = {
        "Default": "default on payments", "Pledge": "high promoter pledge", "Loss making": "loss making",
        "Under BZ/SZ Series": "trade-for-trade for breaking listing rules", "Derivative contracts in the scrip to be moved out of F and O": "leaving futures and options",
    }
    out["year"] = year_range(store, symbol, d)
    if out["year"] and last:  # NSE's file stops at the session before
        for side, k, better in (("high", "h", max), ("low", "l", min)):
            if better(last[k], out["year"][side]) != out["year"][side]:
                out["year"].update({side: last[k], f"{side}_on": f"{d:%d-%b-%Y}".upper()})
    try:
        for r in rows(store.small(f"{HOST}/content/cm/REG1_IND{d:%d%m%y}.csv", 24 * 30), {"Symbol", "GSM", "ESM"}):
            if r["Symbol"].strip() == symbol:
                found = [f"{text} {r[k]}" for k, text in marks.items() if r.get(k, "100") != "100"]
                out["surveillance"] = found + [text for k, text in yes.items() if r.get(k, "100") != "100"]
        for r in rows(store.small(f"{HOST}/content/equities/sec_list.csv", 12), {"Symbol", "Band"}):
            if r["Symbol"].strip() == symbol:
                out["price_band"] = f"{r['Band']}%" if number(r["Band"]) else "no fixed band"
        when, banned = ban_list(store)
        out["fo_ban"] = {"for_trade_date": when, "banned": symbol in banned}
    except (Unavailable, NotFound):
        out["note"] = "Some exchange flags could not be downloaded."
    return out


def year_range(store, symbol, d):
    """NSE's own 52-week high and low, which it adjusts for splits and bonuses."""
    names = ("Adjusted_52_Week_High", "52_Week_High_Date", "Adjusted_52_Week_Low", "52_Week_Low_DT")
    try:
        for r in rows(store.small(f"{HOST}/content/CM_52_wk_High_low_{d:%d%m%Y}.csv", 24 * 30), {"SYMBOL", "SERIES", *names}):
            if r["SYMBOL"].strip() == symbol and number(r[names[0]]):
                return {"high": number(r[names[0]]), "high_on": r[names[1]].strip(), "low": number(r[names[2]]), "low_on": r[names[3]].strip()}
    except (Unavailable, NotFound):
        pass
    return None


def ban_list(store):
    lines = store.small(f"{HOST}/content/fo/fo_secban.csv", 1).decode("utf-8", errors="replace").splitlines()
    when = re.search(r"\d{1,2}-[A-Za-z]{3}-\d{4}", lines[0] if lines else "")
    return when.group(0) if when else None, [x.split(",")[1].strip() for x in lines[1:] if x.count(",") and x.split(",")[1].strip()]


def stock(a, store):
    symbol = symbol_of(a.symbol)
    store.load("shares", a.sessions, a.date)
    bars, warnings, day = need_bars(store, symbol, a.date, a.sessions)
    last = bars[-1]
    if last["d"] != day:
        warnings.append(f"{symbol} last traded on {last['d']}, before the latest session {day}.")
    values = [b["t"] for b in bars[-20:] if b["t"]]
    delivered = [b["dq"] / b["v"] * 100 for b in bars[-20:] if b["dq"] and b["v"]]
    data = {
        "symbol": symbol,
        "session": {"open": last["o"], "high": last["h"], "low": last["l"], "close": last["c"], "change_pct": change(last["c"], bars[-2]["c"]) if len(bars) > 1 else None, "volume": last["v"]},
        "returns_pct": {f"{n}_sessions": change(last["c"], bars[-1 - n]["c"]) for n in (5, 20, 60, 120, 250) if len(bars) > n},
        "high_low_in_period": {"from": bars[0]["d"], "sessions": len(bars), "high": max(b["h"] for b in bars), "low": min(b["l"] for b in bars)},
        "median_traded_value_20d_crore": calc.median(values) / 1e7 if values else None,
        "delivery": {"latest_pct": delivered[-1] if delivered else None, "average_20d_pct": calc.fmean(delivered) if delivered else None},
        "exchange_flags": flags_for(store, symbol, last["d"], last) if not a.date else {"note": "Shown for the latest session only."},
        "daily": report(bars),
        "weekly": report(weekly(bars)),
        "patterns_today": [{"setup": n, "definition": calc.SETUPS[n], **r} for n in calc.SETUPS for r in [calc.setup(n, bars)] if isinstance(r, dict)],
    }
    if a.bars:
        data["recent_bars"] = [{"date": b["d"], "open": b["o"], "high": b["h"], "low": b["l"], "close": b["c"], "volume": b["v"]} for b in bars[-a.bars:]]
    if len(bars) < 200:
        warnings.append(f"The 200-day average needs 200 sessions; {len(bars)} are used here. Add --sessions 260 for a full year.")
    return data, ["NSE daily shares file"], last["d"], warnings, [
        "Indicators describe past prices. They are not forecasts.",
        "Prices are not adjusted for dividends, or for bonus issues smaller than 1 for 1.",
        "The latest weekly bar may be an unfinished week.",
        "Company results, valuation and shareholding are not in this output.",
    ]


def sectors(a, store):
    want = a.lookback + a.momentum + 1
    store.load("indices", want, a.date)
    day = store.last_day("indices", a.date)
    days = store.recent_days("indices", want, day or "")
    if not days:
        raise Problem("no session could be downloaded")
    closes = {}
    for r in store.table("select s, d, c, pct from indices where d >= ? and d <= ?", (days[0], day)):
        closes.setdefault(r["s"], {})[r["d"]] = r

    def ratio(name, at):
        try:
            then, now = days[at - a.lookback], days[at]
            return closes[name][now]["c"] / closes[name][then]["c"] / (closes[BENCHMARK][now]["c"] / closes[BENCHMARK][then]["c"])
        except (KeyError, IndexError):
            return None

    out, enough = [], len(days) == want
    for name in SECTORS:
        if day not in closes.get(name, {}):
            continue
        now = ratio(name, len(days) - 1) if len(days) > a.lookback else None
        before = ratio(name, len(days) - 1 - a.momentum) if enough else None
        move = now - before if None not in (now, before) else None
        where = None if move is None else ("leading" if move > 0 else "weakening") if now > 1 else ("improving" if move > 0 else "lagging")
        out.append({"sector": name, "change_1d_pct": closes[name][day]["pct"], "strength_vs_nifty50": now, "strength_change": move, "position": where})
    out.sort(key=lambda r: -(r["strength_vs_nifty50"] or 0))
    warnings = [] if enough else [f"{len(days)} of the {want} sessions needed are stored, so some columns are empty."]
    return {"lookback_sessions": a.lookback, "momentum_sessions": a.momentum, "sectors": out}, ["NSE index closes"], day, warnings, [
        "Strength is the sector's return divided by the Nifty 50's over the lookback. Above 1 means it did better.",
        "The four positions describe the chosen window only, and change with it.",
    ]


def scan(a, store):
    names = list(calc.SETUPS) if a.setups == "all" else a.setups.split(",")
    unknown = [n for n in names if n not in calc.SETUPS]
    if unknown:
        raise Problem(f"unknown setup {', '.join(unknown)}. Choose from {', '.join(calc.SETUPS)}")
    symbols = [m[0] for m in store.members(a.universe)] if a.universe in MEMBERS else [symbol_of(s) for s in a.universe.split(",")]
    store.load("shares", 60, a.date)
    day = store.last_day("shares", a.date)
    hits, skipped, warnings = [], [], []
    for s in symbols:
        bars, notes = bars_for(store, s, day or "", 60)
        if not bars or bars[-1]["d"] != day:
            skipped.append({"symbol": s, "reason": "did not trade in the latest session"})
            continue
        warnings += notes
        for n in names:
            r = calc.setup(n, bars)
            if isinstance(r, str):
                skipped.append({"symbol": s, "setup": n, "reason": r})
            elif r:
                value = calc.median([b["t"] or 0 for b in bars[-20:]]) / 1e7
                hits.append({"symbol": s, "setup": n, "close": bars[-1]["c"], "median_traded_value_crore": value, **r})
    return {"universe": a.universe, "checked": len(symbols), "definitions": {n: calc.SETUPS[n] for n in names}, "matches": hits, "skipped": skipped}, ["NSE daily shares file"], day, warnings, [
        "A match means the definition was met. It says nothing about what the price does next.",
        "Matches are in list order, not ranked.",
        "Index lists are today's members, so past dates leave out shares that have since been removed.",
    ]


def expiry_kind(store, underlying, day, expiry):
    """Monthly is the last expiry listed in its month."""
    last = store.db.execute("select max(x) from fo where s = ? and d = ? and substr(x, 1, 7) = ?", (underlying, day, expiry[:7])).fetchone()[0]
    return "monthly" if expiry == last else "weekly"


def quotes_for(store, underlying, day, which):
    expiries = [r["x"] for r in store.table("select distinct x from fo where s = ? and d = ? and cp <> '' order by x", (underlying, day))]
    # On expiry day the near contract has already settled at the close.
    live = [x for x in expiries if x > day]
    if not live:
        raise Problem(f"{underlying} has no listed options in the NSE file for {day}")
    if which == "month":
        chosen = [x for x in live if x[:7] == live[0][:7]][-1]
    elif which in ("near", "next"):
        chosen = live[min(which == "next", len(live) - 1)]
    elif which in live:
        chosen = which
    else:
        raise Problem(f"no {underlying} options expire on {which}. Listed expiries: {', '.join(live)}")
    return store.table("select * from fo where s = ? and d = ? and x = ? and cp <> '' order by k, cp", (underlying, day, chosen)), chosen


def backtest(a, store):
    """What followed each past match of a setup, against every other day in the same shares."""
    if a.setup not in calc.SETUPS:
        raise Problem(f"unknown setup {a.setup}. Choose from {', '.join(calc.SETUPS)}")
    if not 1 <= a.hold <= 60:
        raise Problem("--hold takes 1 to 60 sessions")
    symbols = [m[0] for m in store.members(a.universe)] if a.universe in MEMBERS else [symbol_of(s) for s in a.universe.split(",")]
    store.load("shares", a.sessions, a.date)
    day = store.last_day("shares", a.date)
    after = {"up": [], "down": [], "none": []}
    usual, dates, used = [], set(), 0
    for s in symbols:
        bars, _ = bars_for(store, s, day or "", a.sessions)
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
        raise Problem(f"at least {60 + a.hold} sessions are needed. Run the same command again if history is still downloading.")

    def summary(x):
        return {"count": len(x), "average_pct": calc.fmean(x), "median_pct": calc.median(x), "rose_pct": sum(v > 0 for v in x) / len(x) * 100, "worst_pct": min(x), "best_pct": max(x)} if x else {"count": 0}

    days = store.recent_days("shares", a.sessions, day)
    index = [store.db.execute("select c from indices where s = ? and d = ?", (BENCHMARK, d)).fetchone() for d in (days[0], days[-1])]
    cost = calc.round_trip("EQ_DELIVERY", 500.0, 500.0, 200, store.now.date())["total"]
    total = sum(map(len, after.values()))
    warnings = []
    if total < 100 or len(dates) < 30:
        warnings.append(f"Only {total} matches on {len(dates)} different days. That is too few to conclude anything.")
    return {
        "setup": a.setup, "definition": calc.SETUPS[a.setup], "universe": a.universe, "shares_used": used, "held_sessions": a.hold,
        "period": {"from": days[0], "to": days[-1], "nifty_50_change_pct": change(index[1][0], index[0][0]) if all(index) else None},
        "after_a_match": {k: summary(v) for k, v in after.items() if v}, "different_days_with_a_match": len(dates), "any_day": summary(usual),
        "delivery_charges_pct_on_1_lakh": float(cost) / 1000,
    }, ["NSE daily shares file"], day, warnings, [
        "Bought at the next session's open and sold at the close, before charges and slippage. A 'down' result below zero is a fall.",
        "Compare with 'any_day'. A setup is only interesting if it beats that by more than charges.",
        "Matches on the same day move together, so there is less evidence than the count suggests.",
        "The list is today's index members, which flatters past results.",
        "One period of history is not proof that a setup works.",
    ]


HOLD = re.compile(r"^hold\s+(\d+)\s+shares(?:\s*(?:@|at)\s*(\d+(?:\.\d+)?))?$", re.I)
LEG = re.compile(r"^(buy|sell)\s+(\d+)\s+(?:(\d+(?:\.\d+)?)\s*(ce|pe|call|put)|(fut))(?:\s*(?:@|at)\s*(\d+(?:\.\d+)?))?$", re.I)


def payoff(a, store):
    """Profit and loss at expiry of up to eight legs."""
    u = symbol_of(a.underlying)
    store.load("fo", 1, None)
    day = store.last_day("fo")
    if not day:
        raise Problem("no derivatives file could be downloaded")
    quotes, expiry = quotes_for(store, u, day, a.expiry)
    spot, lot, closes = quotes[0]["spot"], quotes[0]["lot"], {(q["k"], q["cp"]): q for q in quotes}
    legs, warnings, charges = [], [], 0.0
    for text in a.leg[:8]:
        held = HOLD.match(text.strip())
        if held:
            if u in broker.INDEX_KEYS:
                raise Problem(f"{u} is an index, so there are no shares of it to hold")
            n, at = int(held.group(1)), float(held.group(2) or spot)
            legs.append({"side": "hold", "shares": n, "contract": "shares", "price": at, "price_from": "given" if held.group(2) else f"close of {day}", "_": (n, 0.0, "", at)})
            continue
        m = LEG.match(text.strip())
        if not m:
            raise Problem(f"could not read the leg {text!r}. Write it like 'sell 1 25500 CE', or 'buy 1 25500 PE @ 95' to give a price, or 'buy 1 FUT @ 25300', or 'hold 500 shares @ 1210'")
        side, lots, strike, kind, fut, price = m.groups()
        k, cp = float(strike or 0), "" if fut else "CE" if kind.lower() in ("ce", "call") else "PE"
        if fut:
            row = store.table("select * from fo where s = ? and d = ? and x = ? and cp = ''", (u, day, expiry))
            if not price and not row:
                raise Problem(f"no {u} future expires on {expiry}; give its price in the leg, or use --expiry month")
            q = row[0] if row else {"c": None, "v": 1}
        else:
            q = closes.get((k, cp))
            if not q:
                raise Problem(f"{u} has no {k:g} {cp} for {expiry} in the NSE file of {day}")
            if q["v"] == 0 and not price:
                warnings.append(f"{k:g} {cp} did not trade on {day}, so its closing price is old. Give the price you see.")
        n, at = (1 if side.lower() == "buy" else -1) * int(lots) * lot, float(price) if price else q["c"]
        if not n:
            raise Problem("a leg needs at least one lot")
        charges += float(sum(calc.charges("FUT" if fut else "OPT", "BUY" if n > 0 else "SELL", at, abs(n), store.now.date()).values()))
        legs.append({"side": side.lower(), "lots": int(lots), "contract": "FUT" if fut else f"{k:g} {cp}", "price": at, "price_from": "given" if price else f"close of {day}", "_": (n, k, cp, at)})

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
        "underlying": u, "expiry": expiry, "expiry_weekday": f"{date.fromisoformat(expiry):%A}", "days_left": (date.fromisoformat(expiry) - date.fromisoformat(day)).days, "spot": spot, "lot_size": lot,
        "premium_received" if premium >= 0 else "premium_paid": abs(premium), "most_you_can_make": "no limit" if slope > 0 else max(values), "most_you_can_lose": "no limit" if slope < 0 else -min(values),
        "break_even_at": sorted(even), "break_even_move_from_spot_pct": [change(x, spot) for x in sorted(even)], "profitable_range": {"from": min(even), "to": max(even), "width_points": max(even) - min(even)} if len(even) == 2 and at_expiry(sum(even) / 2) > 0 else None, "charges_to_open": charges,
        "at_expiry": [{"spot": round(spot + i * step, 1), "change_pct": i * step / spot * 100, "profit": at_expiry(round(spot + i * step, 1))} for i in range(-5, 6)],
    }
    a.rate, rate_from = interest(a, store)
    if a.rate is not None:
        r = yearly(a.rate)
        forward, t, solved, _ = solve(quotes, spot, day, expiry, r)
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
    return data, ["NSE daily derivatives file"], day, warnings, [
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
    except (Unavailable, NotFound) as e:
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


def live_quotes(store, underlying, expiry, lot):
    """The chain now, from the user's broker, in the same shape as the end-of-day one."""
    key = broker.INDEX_KEYS.get(underlying) or f"NSE_EQ|{store.listing()[underlying][1]}"
    out = []
    try:
        for row in broker.get("chain", instrument_key=key, expiry_date=expiry):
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
    return sorted(out, key=lambda q: (q["k"], q["cp"]))


def last_traded(store, underlying):
    """When the prices in a live chain are from, and whether that is now. The chain itself carries no time."""
    key = broker.INDEX_KEYS.get(underlying) or f"NSE_EQ|{store.listing()[underlying][1]}"
    q = next(iter(broker.get("quotes", instrument_key=key).values()), {})
    at = broker_time(q.get("last_trade_time")) or broker_time(q.get("timestamp"))
    if not at:
        raise Problem("Upstox did not say when these prices are from")
    if (store.now - at).total_seconds() < 120:
        return store.now, True
    return min(at, at.replace(hour=15, minute=30, second=0, microsecond=0)), False  # options stop trading at 15:30


def options(a, store):
    u = symbol_of(a.underlying)
    store.load("fo", 1, a.date)
    day = store.last_day("fo", a.date)
    if not day:
        raise Problem("no derivatives file could be downloaded")
    quotes, expiry = quotes_for(store, u, day, a.expiry)
    kind = expiry_kind(store, u, day, expiry)
    at, fresh = None, False
    if a.live:
        quotes = live_quotes(store, u, expiry, quotes[0]["lot"])
        at, fresh = last_traded(store, u)
        day = at.date().isoformat()
    spot = quotes[0]["spot"]
    data = {"underlying": u, "expiry": expiry, "expiry_weekday": f"{date.fromisoformat(expiry):%A}", "expiry_kind": kind, "days_left": (date.fromisoformat(expiry) - date.fromisoformat(day)).days, "spot": spot, "lot_size": quotes[0]["lot"], "contracts": len(quotes), "open_interest_unit": "shares, not contracts"}
    pairs = {}
    for q in quotes:
        if q["v"] and q["c"]:
            pairs.setdefault(q["k"], {})[q["cp"]] = q["c"]
    pairs = {k: x["CE"] + x["PE"] for k, x in pairs.items() if len(x) == 2}
    if pairs:
        k = min(pairs, key=lambda x: abs(x - spot))
        data["move_priced_in"] = {"points": pairs[k], "pct": pairs[k] / spot * 100, "from": spot - pairs[k], "to": spot + pairs[k], "how": f"price of the {k:g} call plus the {k:g} put; a typical size of move to expiry, not a limit"}
    data["open_interest"] = calc.open_interest(quotes)
    warnings, table, greeks = [], {}, {}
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
            for (x,) in () if a.live else store.db.execute("select distinct x from fo where s = ? and d = ? and cp <> '' and x > ? order by x limit 5", (u, day, day)).fetchall():
                other = store.table("select * from fo where s = ? and d = ? and x = ? and cp <> ''", (u, day, x))
                level = atm if x == expiry else solve(other, spot, day, x, r)[3]
                data["volatility"]["by_expiry"].append({"expiry": x, "at_the_money_iv_pct": level and level * 100})
    for q in quotes:
        book = {"bid": q["bid"], "ask": q["ask"]} if a.live else {}
        table.setdefault(q["k"], {"strike": q["k"]})["call" if q["cp"] == "CE" else "put"] = {"price" if a.live else "close": q["c"], **book, "volume_lots": q["v"], "open_interest": q["oi"], "oi_change": q["doi"], **greeks.get((q["k"], q["cp"]), {})}
    near = sorted(sorted(table), key=lambda k: abs(k - spot))[: 2 * a.width + 1]
    data["chain"] = [table[k] for k in sorted(near)]
    if a.live:
        data["live"] = fresh
        if not fresh:
            warnings.append(f"The market is not trading now. These prices are from {at:%a %Y-%m-%d %H:%M} IST. Do not call them live.")
    if u not in broker.INDEX_KEYS and not a.date:
        try:
            when, banned = ban_list(store)
            if u in banned:
                warnings.insert(0, f"{u} is on the F&O ban list for {when}: no new positions are allowed, only closing ones.")
        except (Unavailable, NotFound):
            warnings.append("The F&O ban list could not be checked.")
    return data, ["Upstox, your own account" if a.live else "NSE daily derivatives file"], at.strftime("%Y-%m-%d %H:%M IST") if a.live else day, warnings, [
        "Prices are the middle of the bid and offer where both exist." if a.live else "Volatility comes from closing prices, not from bids and offers, so thinly traded strikes can mislead.",
        "Put-call ratio, max pain and open interest describe positions. None of them is shown to predict prices.",
        "Open interest is in shares, not lots.",
    ]


def futures(a, store):
    u = symbol_of(a.underlying)
    store.load("fo", 1, a.date)
    day = store.last_day("fo", a.date)
    rows = store.table("select * from fo where s = ? and d = ? and cp = '' order by x", (u, day or ""))
    if not rows:
        raise Problem(f"{u} has no futures in the NSE file for {day}")
    total, out = sum(r["oi"] for r in rows), []
    a.rate, rate_from = interest(a, store)
    for r in rows:
        days = (date.fromisoformat(r["x"]) - date.fromisoformat(day)).days
        gap = change(r["settle"], r["spot"])
        fair = r["spot"] * math.exp(yearly(a.rate) * days / 365) if a.rate is not None else None
        out.append({
            "expiry": r["x"], "expiry_weekday": f"{date.fromisoformat(r['x']):%A}", "days_left": days, "settlement": r["settle"], "spot": r["spot"], "lot_size": r["lot"], "one_lot_value": r["lot"] * r["settle"],
            "basis": r["settle"] - r["spot"], "basis_pct": gap, "basis_annualised_pct": gap * 365 / days if days else None,
            "fair_value": fair, "rupees_or_points_above_fair_value": r["settle"] - fair if fair else None,
            "change_pct": change(r["c"], r["p"]), "volume_lots": r["v"], "open_interest": r["oi"], "oi_change": r["doi"],
            "share_of_open_interest_pct": r["oi"] / total * 100 if total else None,
            "price_and_oi": calc.build_up((r["c"] or 0) - (r["p"] or 0), r["doi"]),
        })
    warnings = [] if a.rate is not None else [f"Fair value is left out, because there is no interest rate: {rate_from}. Look up the 91-day T-bill yield for the date and add --rate."]
    return {"underlying": u, "open_interest_unit": "shares, not contracts", "interest_rate_pct": a.rate, "interest_rate_from": rate_from, "all_expiries_together": {
        "open_interest": total, "oi_change": sum(r["doi"] for r in rows), "oi_change_pct": change(total, total - sum(r["doi"] for r in rows)),
        "price_and_oi": calc.build_up((rows[0]["c"] or 0) - (rows[0]["p"] or 0), sum(r["doi"] for r in rows)),
        "note": "Use this for build-up or unwinding. One month alone mostly shows positions rolling to the next, above all near expiry.",
    }, "contracts": out}, ["NSE daily derivatives file"], day, warnings, [
        "Fair value ignores dividends, so a stock or index about to pay them trades below it.",
        "Names such as 'long build-up' describe two signs, the price change and the open interest change. They do not show who traded.",
    ]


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
    store.load("fo", 1, None)
    rows = store.table("select x, lot from fo where s = ? and d = ? order by x limit 1", (symbol, store.last_day("fo") or ""))
    if not rows or not rows[0]["lot"]:
        raise Problem(f"no lot size found for {symbol}. Pass --lot from the contract you are looking at.")
    return rows[0]["lot"]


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
    store.load("shares", 60, None)
    bars, notes, day = need_bars(store, symbol, None, 60)
    checks = []

    def check(name, value, ok, limit, explain):
        result = "UNKNOWN" if value is None else "PASS" if ok(value) is True else "BLOCK" if ok(value) is None else "WARNING"
        checks.append({"check": name, "result": result, "value": value, "limit": limit, "meaning": explain})

    def band(warn, block, high=True):
        """True within the first limit, False past it, None past the second."""
        return lambda v: True if (v <= warn if high else v >= warn) else None if (v > block if high else v < block) else False

    span = calc.atr([b["h"] for b in bars], [b["l"] for b in bars], [b["c"] for b in bars])
    away = abs(a.entry - a.stop)
    value = calc.median([b["t"] or 0 for b in bars[-20:]]) if len(bars) >= 20 else None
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
    check("entry, % away from last close", abs(change(a.entry, bars[-1]["c"])), band(5, 20), "warn above 5, block above 20", "whether the prices given still fit the market")
    flags = flags_for(store, symbol, bars[-1]["d"])
    marked = flags.get("surveillance")
    check("exchange surveillance flags", marked and "; ".join(marked) if marked is None or marked else "none", lambda v: v == "none", "warn if any", f"price band {flags.get('price_band', 'unknown')}; flagged shares can be hard to exit")
    coming = [f for f in filings_of(store, "corporate_actions") + filings_of(store, "board_meetings") if same_company(store, symbol, f["company"]) and not f.get("already_passed")]
    check("ex-date or board meeting in NSE's feed", "; ".join(f"{f['company']}: " + (f"ex-date {f['ex_date']}, " if f.get("ex_date") else "") + f['detail'] for f in coming)[:300] or None, lambda v: False, "warn if any", "the feed lists the newest items only, so UNKNOWN does not mean none. Look up the next results date")
    order = ("PASS", "UNKNOWN", "WARNING", "BLOCK")
    data = {"verdict": max((c["result"] for c in checks if c["result"] != "UNKNOWN"), key=order.index, default="UNKNOWN"), "checks": checks, "idea": data, "last_close": bars[-1]["c"]}
    return data, ["NSE daily shares file", f"Charge rates checked {calc.RATES['checked']}"], bars[-1]["d"], notes + [calc.RATES["note"]], [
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


def ex_date(text, today):
    """The ex-date with its weekday, and the last day to buy: the weekday before it."""
    try:
        ex = datetime.strptime(text.strip(), "%d-%b-%Y").date()
    except ValueError:
        return {"ex_date": text.strip()}
    buy = ex - timedelta(days=1)
    while buy.weekday() > 4:
        buy -= timedelta(days=1)
    late = {"already_passed": True} if buy < today else {"last_day_to_buy": f"{buy:%a %Y-%m-%d}, or the trading day before if that is a holiday"}
    return {"ex_date": f"{ex:%a %Y-%m-%d}", **late}


def filings_of(store, kind):
    out = []
    try:
        for title, link, detail, at in feed(store, f"{HOST}/content/RSS/{FILINGS[kind]}.xml"):
            company, _, when = title.partition(" - Ex-Date:")
            detail = " | ".join(x.strip() for x in detail.split("|") if x.strip() and not x.strip().endswith(":-"))[:400]
            at = at and at.strftime("%Y-%m-%d %H:%M")
            stamp = re.search(r"_(\d\d)(\d\d)(20\d\d)\d{6}_WEB", link)
            if not at and stamp:  # insider trading items carry their date in the link only
                at = "-".join(reversed(stamp.groups()))
            item = {"kind": kind, "company": company.strip(), **(ex_date(when, store.now.date()) if when else {}), "detail": detail, "published_ist": at, "link": link}
            if item not in out:
                out.append(item)
    except (Unavailable, NotFound, ET.ParseError):
        pass
    return out


def same_company(store, symbol, company):
    def short(name):
        return re.sub(r"\b(limited|ltd|the)\b|[^a-z0-9 ]", "", name.lower()).split()
    name = store.listing().get(symbol, ("",))[0]
    return bool(name) and short(name) == short(company)


def filings(a, store):
    """Newest exchange filings, and SEBI and RBI releases."""
    kinds = list(FILINGS) + list(REGULATORS) if a.kind == "all" else a.kind.split(",")
    unknown = [k for k in kinds if k not in FILINGS and k not in REGULATORS]
    if unknown:
        raise Problem(f"unknown kind {', '.join(unknown)}. Choose from {', '.join([*FILINGS, *REGULATORS])}")
    symbol, out, counts, warnings, old = a.symbol and symbol_of(a.symbol), [], {}, [], []
    cutoff = (store.now.date() - timedelta(days=a.days)).isoformat()
    for k in kinds:
        if k in FILINGS:
            found = filings_of(store, k)
            if symbol:
                found = [f for f in found if same_company(store, symbol, f["company"])]
        elif symbol:
            continue
        else:
            try:
                found = [{"kind": k, "title": t, "published_ist": at and at.strftime("%Y-%m-%d %H:%M"), "link": link} for t, link, _, at in feed(store, REGULATORS[k])]
            except (Unavailable, NotFound, ET.ParseError) as e:
                warnings.append(f"{k} could not be read: {e}")
                continue
        if k != "corporate_actions":  # those are about a coming date, whenever they were announced
            recent = [f for f in found if (f["published_ist"] or "9") >= cutoff]
            if len(recent) < len(found):
                old.append(f"{len(found) - len(recent)} {k}")
            found = recent
        counts[k] = len(found)
        out += found[: a.limit]
    if old:
        warnings.append(f"Left out as older than {a.days} days: {', '.join(old)}.")
    empty = [k for k, n in counts.items() if not n]
    if empty:
        warnings.append(f"Nothing in the feed now for: {', '.join(empty)}. NSE clears some feeds overnight, so this does not mean nothing was filed.")
    return {"counts": counts, "items": out}, ["NSE filing feeds" + ("" if symbol else ", SEBI and RBI feeds")], store.now.strftime("%Y-%m-%d %H:%M IST"), warnings, [
        "Each feed holds only the newest items. For older filings, search the company's page on the exchange site.",
    ]


def calendar(a, store):
    """The coming weekdays in order, with expiries, ex-dates and last days to buy on the right day."""
    today, warnings = store.now.date(), []
    days = [d for d in (today + timedelta(days=n) for n in range(a.days * 2 + 7)) if d.weekday() < 5][: a.days]
    events = {d: [] for d in days}
    later = []

    def add(d, what):
        if d in events:
            events[d].append(what)
        elif d > days[-1]:
            later.append((d, what))

    store.load("fo", 1, None)
    newest = store.last_day("fo")
    if newest:
        for expiry in sorted({r["x"] for r in store.table("select distinct x from fo where d = ? and x >= ? and x <= ?", (newest, today.isoformat(), days[-1].isoformat()))}):
            names = [r["s"] for r in store.table("select distinct s from fo where d = ? and x = ? order by s", (newest, expiry))]
            index = [f"{s} ({expiry_kind(store, s, newest, expiry)})" for s in names if s in broker.INDEX_KEYS]
            shares = len(names) - len(index)
            add(date.fromisoformat(expiry), "F&O expiry on NSE: " + ", ".join(index + ([f"{shares} shares (monthly)"] if shares else [])))
    else:
        warnings.append("Expiry dates could not be downloaded.")
    for f in filings_of(store, "corporate_actions"):
        if "ex_date" not in f or f.get("already_passed"):
            continue
        purpose = re.search(r"PURPOSE:([^|]*)", f["detail"])
        purpose = purpose.group(1).strip() if purpose else f["detail"]
        try:
            ex = datetime.strptime(f["ex_date"], "%a %Y-%m-%d").date()
        except ValueError:
            continue
        buy = datetime.strptime(f["last_day_to_buy"][:14], "%a %Y-%m-%d").date()
        add(buy, f"Last day to buy {f['company']} for: {purpose}")
        add(ex, f"Ex-date: {f['company']}, {purpose}")
    return {
        "days": [{"day": f"{d:%a %Y-%m-%d}", "events": events[d]} for d in days],
        "later": [f"{d:%a %Y-%m-%d}: {what}" for d, what in sorted(later)],
        "search_the_web_for": ["exchange holidays", "results dates", "IPO dates", "RBI policy", "US Fed", "Sensex and Bankex expiry (BSE)"],
    }, ["NSE daily derivatives file, NSE corporate actions feed"], store.now.strftime("%Y-%m-%d %H:%M IST"), warnings, [
        "These are weekdays, not confirmed trading days. If a day is a holiday, the last day to buy moves to the trading day before.",
        "The corporate actions feed holds only the newest items, so other ex-dates may exist.",
    ]


def position(net, moved):
    side = "long" if net > 0 else "short"
    return {"net_contracts": int(net), "change_from_previous_session": moved if moved is None else int(moved), "in_words": f"net {side}" + ("" if not moved else f", {'more' if (moved > 0) == (net > 0) else 'less'} than the session before")}


def flows(a, store):
    """Who holds what in futures and options, large deals, and the F&O ban list."""
    store.load("indices", 2, a.date)
    days = store.recent_days("indices", 2, store.last_day("indices", a.date) or "")
    if not days:
        raise Problem("no session could be downloaded")
    warnings, held = [], {}
    pairs = {
        "index_futures": ("Future Index Long", "Future Index Short"), "stock_futures": ("Future Stock Long", "Future Stock Short"),
        "index_calls": ("Option Index Call Long", "Option Index Call Short"), "index_puts": ("Option Index Put Long", "Option Index Put Short"),
    }
    for d in days:
        try:
            url = f"{HOST}/content/nsccl/fao_participant_oi_{date.fromisoformat(d):%d%m%Y}.csv"
            for r in rows(store.small(url, 24 * 30), {"Client Type", *(x for p in pairs.values() for x in p)}):
                held.setdefault(r["Client Type"].strip(), {})[d] = {k: (number(r[x]) or 0, number(r[y]) or 0) for k, (x, y) in pairs.items()}
        except (Unavailable, NotFound):
            warnings.append(f"The participant file for {d} is not available.")
    data = {"positions": []}
    for who in ("FII", "DII", "Pro", "Client"):
        now, before = held.get(who, {}).get(days[-1]), held.get(who, {}).get(days[0]) if len(days) > 1 else None
        if now:
            long, short = now["index_futures"]
            data["positions"].append({"who": who, "index_futures_long_share_pct": long / (long + short) * 100 if long + short else None, **{
                k: position(x - y, (x - y) - (before[k][0] - before[k][1]) if before else None) for k, (x, y) in now.items()}})
    if not a.date:
        for kind in ("bulk", "block"):
            try:
                deals = [r for r in rows(store.small(f"{HOST}/content/equities/{kind}.csv", 1), {"Symbol", "Client Name", "Buy/Sell"}) if number(r["Quantity Traded"])]
            except (Unavailable, NotFound):
                warnings.append(f"The {kind} deals file is not available.")
                continue
            price = next(k for k in deals[0] if k.startswith("Trade Price")) if deals else ""
            out = [{"date": r["Date"], "symbol": r["Symbol"], "client": r["Client Name"], "side": r["Buy/Sell"], "quantity": int(number(r["Quantity Traded"])), "price": number(r[price]), "value_crore": number(r["Quantity Traded"]) * (number(r[price]) or 0) / 1e7} for r in deals]
            if a.symbol:
                out = [x for x in out if x["symbol"] == symbol_of(a.symbol)]
            data[f"{kind}_deals"] = {"count": len(out), "largest": sorted(out, key=lambda x: -x["value_crore"])[: a.limit]}
        try:
            when, banned = ban_list(store)
            data["fo_ban"] = {"for_trade_date": when, "symbols": banned}
        except (Unavailable, NotFound):
            warnings.append("The F&O ban list is not available.")
    return data, ["NSE participant positions", "NSE bulk and block deals", "NSE F&O ban list"], days[-1], warnings, [
        "Positions are open contracts at the close, not money. FII and DII buying and selling of shares in rupees is not in these files.",
        "A net position can be a hedge. It does not show what a group expects.",
    ]


def live(a, store):
    """Prices right now, if the user has connected a broker."""
    symbols = [symbol_of(s) for s in a.symbols.split(",") if s.strip()]
    if not broker.token():
        store.load("shares", 1, None)
        store.load("indices", 1, None)
        names = {"NIFTY": "Nifty 50", "BANKNIFTY": "Nifty Bank", "INDIAVIX": "India VIX", "FINNIFTY": "Nifty Financial Services"}
        last = []
        for s in symbols:
            table, key = ("indices", names[s]) if s in names else ("shares", s)
            day = store.last_day(table)
            last += [{"symbol": s, "last_close": r["c"], "session": day} for r in store.table(f"select c from {table} where s = ? and d = ?", (key, day))]
        return {"live": False, "last_close": last}, ["NSE end-of-day files"], store.last_day("shares"), ["No live price source is connected, so these are the last closing prices, not live ones."], [
            "For a price now, search the web and give the site and the time it shows. To connect live prices, use the setup skill.",
        ]
    listing = store.listing() if any(s not in broker.INDEX_KEYS for s in symbols) else {}
    keys = {broker.INDEX_KEYS.get(s) or (f"NSE_EQ|{listing[s][1]}" if s in listing else None): s for s in symbols}
    unknown = [s for s in symbols if s not in keys.values()]
    keys.pop(None, None)
    if not keys:
        raise Problem(f"unknown symbol: {', '.join(symbols)}. Use the `find` command to look it up.")
    out, oldest = [], None
    for q in broker.get("quotes", instrument_key=",".join(keys)).values():
        try:
            price, moved = q["last_price"], q.get("net_change")
            at = broker_time(q.get("last_trade_time")) or broker_time(q.get("timestamp"))
            book = q.get("depth") or {}
            best = {side: next((x["price"] for x in book.get(side, []) if x.get("price")), None) for side in ("buy", "sell")}
            bar = q.get("ohlc") or {}
            out.append({
                "symbol": keys.get(q.get("instrument_token"), q.get("symbol")), "price": price, "change_pct": change(price, price - moved) if moved is not None else None,
                "open": bar.get("open"), "high": bar.get("high"), "low": bar.get("low"), "volume": q.get("volume"), "average_price": q.get("average_price"),
                "best_bid": best["buy"], "best_offer": best["sell"], "lower_circuit": q.get("lower_circuit_limit"), "upper_circuit": q.get("upper_circuit_limit"),
                "last_trade_ist": at and at.strftime("%Y-%m-%d %H:%M:%S"), "age_seconds": at and int((store.now - at).total_seconds()),
            })
            oldest = min(filter(None, (oldest, at)), default=None)
        except (KeyError, TypeError):
            raise Problem("Upstox sent a quote in a form this tool does not know") from None
    warnings = [f"Not found: {', '.join(unknown)}."] if unknown else []
    fresh = oldest and (store.now - oldest).total_seconds() < 120
    if not fresh:
        warnings.append("The last trade is more than two minutes old, so the market is closed or this is thinly traded. Do not call it live.")
    return {"live": bool(fresh), "quotes": out}, ["Upstox, your own account"], (store.now if fresh or not oldest else oldest).strftime("%Y-%m-%d %H:%M:%S IST"), warnings, ["For your own use. Broker prices must not be passed on or published."]


def broker_time(value):
    try:
        if str(value).isdigit():
            return datetime.fromtimestamp(int(value) / 1000, calc.IST)
        return datetime.fromisoformat(value).astimezone(calc.IST)
    except (TypeError, ValueError):
        return None


def plain(text):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(text or ""))).strip()


def news(a, store):
    since, out, warnings = store.now - timedelta(hours=a.hours), [], []
    words = [w.strip().lower() for w in (a.about or "").split(",") if w.strip()]
    for source, url in FEEDS.items():
        try:
            items = feed(store, url)
        except (Unavailable, NotFound, ET.ParseError) as e:
            warnings.append(f"{source} could not be read: {e}")
            continue
        for title, link, summary, at in items:
            found = not words or any(re.search(rf"\b{re.escape(w)}\b", f"{title} {summary}".lower()) for w in words)
            if title and link and found and (at is None or at >= since):
                out.append({"title": title, "source": source, "published_ist": at and at.strftime("%Y-%m-%d %H:%M"), "summary": summary[:300], "link": link})
    if len(warnings) == len(FEEDS):
        raise Problem(" ".join(warnings))
    out.sort(key=lambda r: r["published_ist"] or "", reverse=True)
    return {"hours": a.hours, "about": words, "items": out[: a.limit], "found": len(out)}, ["Economic Times and Mint public feeds"], store.now.strftime("%Y-%m-%d %H:%M IST"), warnings, [
        "These are headlines from two outlets, not exchange filings. Open the link before relying on one.",
        "The feeds hold recent items only. No match does not mean there was no news.",
    ]


def find(a, store):
    words = a.text.lower().split()
    found = [{"symbol": s, "company": n} for s, (n, _) in store.listing().items() if a.text.lower() == s.lower() or all(w in f"{n} {s}".lower() for w in words)]
    found.sort(key=lambda r: (r["symbol"].lower() != a.text.lower(), len(r["company"])))
    return {"matches": found[:25], "found": len(found)}, ["NSE list of shares"], store.now.date().isoformat(), [] if found else ["No NSE main-board company matches. It may be listed only on BSE, be an SME, or not be listed."], []


def status(a, store):
    data = {"folder": str(store.path.parent), "size_mb": store.path.stat().st_size / 1e6, "live_prices_connected": bool(broker.token())}
    for kind in ("shares", "indices", "fo"):
        n, first, last = store.db.execute("select count(*), min(d), max(d) from days where kind = ? and found = 1", (kind,)).fetchone()
        data[kind] = {"sessions": n, "first": first, "last": last}
    data["fo"]["note"] = "Only the newest few sessions of futures and options are kept. That is by design; there is nothing to fill in."
    return data, ["this computer"], store.now.date().isoformat(), [], []


def connect(a, store):
    return {"saved_to": broker.connect()}, ["this computer"], store.now.date().isoformat(), [], []


def sync(a, store):
    for kind in a.kinds.split(","):
        if kind not in ("shares", "indices", "fo"):
            raise Problem("--kinds takes shares, indices or fo")
        store.load(kind, min(a.sessions, 5) if kind == "fo" else a.sessions, None)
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
    store.load("shares", 1, None)
    if not store.table("select 1 from shares where s = ? and d = ?", (symbol, store.last_day("shares") or "")):
        raise Problem(f"{symbol} did not trade on NSE in the latest session. Use the `find` command to look up its symbol.")
    return symbol


def odd_average(store, symbol, close, average):
    if not 0.2 < close / average < 5:
        found = [n for n in bars_for(store, symbol, store.last_day("shares"), 130)[1] if "split or bonus" in n]
        if found:
            return [f"The saved average of {average:g} for {symbol} looks like a price from before a split. {found[0]} Ask the user for the quantity and average their broker shows now. Until then, do not present its profit or the total as right."]
        return [f"The latest close of {symbol} is {close:g}, far from the saved average of {average:g}. Ask the user to check it, or whether the share has split since they bought it. Until then, do not present its profit or the total as right."]
    return []


def check_slip(store, symbol, segment, price, on, sure):
    """Refuse a price or date the exchange's own files say was not possible, unless the user has confirmed it."""
    if sure:
        return
    again = "Nothing was saved. Ask the user to check; if they are sure, run it again with --sure."
    if on.weekday() > 4:
        raise Problem(f"{on:%a %Y-%m-%d} is a weekend, when the market is normally closed. {again}")
    if segment.startswith("EQ"):
        store.load("shares", 1, on)
        found = store.table("select h, l from shares where s = ? and d = ?", (symbol, on.isoformat()))
        if found and not found[0]["l"] * 0.999 <= price <= found[0]["h"] * 1.001:
            raise Problem(f"{symbol} traded between {found[0]['l']:g} and {found[0]['h']:g} on NSE on {on}, so {price:g} does not fit that day. {again}")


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
        close = store.table("select c from shares where s = ? and d = ?", (symbol, store.last_day("shares")))[0]["c"]
        warnings = odd_average(store, symbol, close, a.average)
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


def sessions_since(store, day):
    """Enough sessions to look for splits since a date, without downloading years of files."""
    return min(max((store.now.date() - date.fromisoformat(day)).days * 5 // 7 + 3, 6), 130)


def splits_since(store, symbol, day):
    """Notes about any split or other large gap after `day`, which would make a saved quantity and price out of date."""
    _, notes = bars_for(store, symbol, store.last_day("shares"), sessions_since(store, day))
    return [n for n in notes if (re.search(r"on (\d{4}-\d\d-\d\d)", n) or [0, "9999"])[1] > day]


def my(a, store):
    """The user's holdings, watchlist and open trades against the latest session."""
    db = records(store)
    held = [dict(r) for r in db.execute("select * from holdings order by s")]
    watched = [r["s"] for r in db.execute("select s from watch order by s")]
    trades = [(t, r) for t, r in journal_of(db) if r["open_quantity"]]
    if not held and not watched and not trades:
        raise Problem("nothing is saved yet. Ask the user for their shares (symbol, quantity, average price) and save them with `hold`, or with `watch` for shares they only follow.")
    since = [h["as_of"] for h in held] + [t["day"] for t, _ in trades]
    store.load("shares", max([sessions_since(store, d) for d in since] or [6]), None)
    store.load("indices", 1, None)
    day, warnings = store.last_day("shares"), []
    if not day:
        raise Problem("no session could be downloaded")
    prices = {r["s"]: r for r in store.table("select * from shares where d = ?", (day,))}
    sector = {s: i for s, _, i in store.members("nifty500")}

    def moved(s):
        """Close and change on the day. A split makes the raw change meaningless, so it is measured on adjusted prices."""
        bars, _ = bars_for(store, s, day, 6)
        if s not in prices or not bars or bars[-1]["d"] != day:
            return None, None, None
        before = bars[-2]["c"] if len(bars) > 1 else None
        return bars[-1]["c"], before, change(bars[-1]["c"], bars[-6]["c"]) if len(bars) > 5 else None

    data = {"holdings": [], "watchlist": [], "open_trades": []}
    for h in held:
        close, before, week = moved(h["s"])
        if close is None:
            warnings.append(f"{h['s']} did not trade on {day}, so it is left out of the totals.")
            continue
        for note in splits_since(store, h["s"], h["as_of"]):
            warnings.append(f"The saved quantity and average for {h['s']} may be out of date: {note}")
        warnings += odd_average(store, h["s"], close, h["average"])
        cost, value = h["quantity"] * h["average"], h["quantity"] * close
        data["holdings"].append({
            "symbol": h["s"], "quantity": h["quantity"], "average": h["average"], "close": close, "value": value, "profit": value - cost, "profit_pct": change(value, cost),
            "change_today_pct": change(close, before), "change_today": h["quantity"] * (close - before) if before else None, "change_5_sessions_pct": week, "sector": sector.get(h["s"]),
        })
    total = sum(h["value"] for h in data["holdings"])
    if total:
        cost, today = sum(h["quantity"] * h["average"] for h in data["holdings"]), sum(h["change_today"] or 0 for h in data["holdings"])
        groups = {}
        for h in data["holdings"]:
            h["share_of_total_pct"] = h["value"] / total * 100
            groups[h["sector"] or "not known"] = groups.get(h["sector"] or "not known", 0) + h["share_of_total_pct"]
        data["holdings"].sort(key=lambda h: -h["value"])
        data["total"] = {"value": total, "cost": cost, "profit": total - cost, "profit_pct": change(total, cost), "change_today": today, "change_today_pct": today / (total - today) * 100}
        data["by_sector_pct"] = dict(sorted(groups.items(), key=lambda x: -x[1]))
    nifty = store.table("select pct from indices where s = ? and d = ?", (BENCHMARK, day))
    data["nifty50_today_pct"] = nifty[0]["pct"] if nifty else None
    for s in watched:
        close, before, week = moved(s)
        data["watchlist"].append({"symbol": s, "close": close, "change_today_pct": change(close, before), "change_5_sessions_pct": week, **({} if close else {"note": f"did not trade on {day}"})})
    for t, r in trades:
        data["open_trades"].append(open_trade(store, t, r, day, warnings))
    names = {h["s"] for h in held} | set(watched) | {t["s"] for t, _ in trades if t["segment"].startswith("EQ")}
    due = []
    for kind in ("corporate_actions", "board_meetings", "results"):
        for f in filings_of(store, kind):
            who = next((s for s in names if same_company(store, s, f["company"])), None)
            if who and not f.get("already_passed"):
                due.append({"symbol": who, **f})
    data["filings_and_dates"] = due[:20]
    return data, OWN + ["NSE daily shares file"], day, warnings, [
        "Profit is before charges, tax and dividends.",
        "Quantities and averages are what the user entered. Nothing is read from a broker account.",
        "NSE's filing feeds hold only the newest items, so an empty list does not mean nothing is due.",
    ]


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
    """An open trade against the latest close. It never decides that a stop or target was filled."""
    sign, out = 1 if t["side"] == "BUY" else -1, shown(t, r)
    bar = None
    if t["segment"].startswith("EQ"):
        found = store.table("select h, l, c from shares where s = ? and d = ?", (t["s"], day))
        bar = found[0] if found else None
        for note in splits_since(store, t["s"], t["day"]):
            warnings.append(f"Trade {t['id']} may need correcting: {note}")
        if t["segment"] == "EQ_INTRADAY" and t["day"] < store.now.date().isoformat():
            warnings.append(f"Trade {t['id']} ({label(t)}) is marked intraday but has no exit. Ask the user what it was closed at.")
    else:
        store.load("fo", 1, None)
        found = store.table("select c from fo where s = ? and d = ? and x = ? and k = ? and cp = ?", (t["s"], store.last_day("fo") or "", t["expiry"], t["strike"] or 0.0, t["kind"] or ""))
        bar = found[0] if found else None
        if t["expiry"] < store.now.date().isoformat():
            warnings.append(f"Trade {t['id']} ({label(t)}) has expired but has no exit. Ask the user what it was settled at.")
    if bar:
        out["close"] = bar["c"]
        out["open_profit_before_charges"] = sign * (bar["c"] - t["price"]) * r["open_quantity"]
        if t["stop"] is not None:
            out["room_to_stop_pct"] = sign * (bar["c"] - t["stop"]) / bar["c"] * 100
            if (bar["c"] - t["stop"]) * sign <= 0:
                warnings.append(f"Trade {t['id']} ({label(t)}) closed beyond its stop of {t['stop']:g}. Ask the user whether they are out.")
            elif "l" in bar and t["day"] <= day and (bar["l"] <= t["stop"] if sign > 0 else bar["h"] >= t["stop"]):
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
        store.load("fo", 1, None)
        lot = store.table("select lot from fo where s = ? and x = ? limit 1", (symbol, a.expiry.isoformat()))
        if lot and lot[0]["lot"] and a.quantity % lot[0]["lot"]:
            raise Problem(f"quantity is in units, not lots. One lot of {symbol} is {lot[0]['lot']}, so {a.quantity} is not a whole number of lots.")
        if not lot:
            warnings.append(f"No {symbol} contract with expiry {a.expiry} is in the latest file, so the lot size and expiry were not checked.")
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
        raise Problem("no trades are logged" + (" for that choice" if a.symbol or a.since else " yet. Log one with `trade-open` when the user tells you about it."))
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
    p.add_argument("--budget", type=float, default=85, help="seconds to spend downloading before answering with what there is")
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
    command(brief, "the latest session in one page", when)
    command(stock, "price, trend and levels for one share", flag("symbol"), when, flag("--sessions", type=int, default=130), flag("--bars", type=int, default=0, help="also list this many recent bars"))
    command(sectors, "sector strength against the Nifty 50", when, flag("--lookback", type=int, default=60), flag("--momentum", type=int, default=20))
    command(scan, "shares matching written setups", when, flag("--universe", default="nifty50", help="nifty50, niftynext50, nifty500, or symbols separated by commas"), flag("--setups", default="all"))
    command(live, "prices now, if a broker is connected", flag("symbols", help="separated by commas"))
    command(flows, "FII, DII and other positions, large deals, F&O ban list", when, flag("--symbol", help="only this share's deals"), flag("--limit", type=int, default=10))
    command(filings, "newest exchange filings, SEBI and RBI releases", flag("--symbol"), flag("--kind", default="all", help=", ".join([*FILINGS, *REGULATORS])), flag("--limit", type=int, default=10), flag("--days", type=int, default=30, help="leave out items older than this"))
    command(calendar, "the coming weekdays with expiries, ex-dates and last days to buy", flag("--days", type=int, choices=range(1, 31), default=6, metavar="N", help="weekdays to show"))
    command(backtest, "what followed a setup in the past", flag("setup"), when, flag("--universe", default="nifty50"), flag("--hold", type=int, default=10, help="sessions"), flag("--sessions", type=int, default=250))
    command(payoff, "profit and loss of an options position at expiry", flag("underlying"), flag("--leg", action="append", required=True, help="'sell 1 25500 CE', 'buy 1 25500 PE @ 95', 'buy 1 FUT' or 'hold 500 shares @ 1210'"), flag("--expiry", default="near"), rate)
    command(options, "option chain, volatility, Greeks and open interest", flag("underlying"), when, flag("--live", action="store_true", help="prices now, if a broker is connected"), flag("--expiry", default="near", help="near, next, month or YYYY-MM-DD"), rate, flag("--width", type=int, default=8, help="strikes each side of the spot"))
    command(futures, "basis, fair value and open interest", flag("underlying"), when, rate)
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
    command(news, "recent market headlines", flag("--about", help="words to look for, separated by commas"), flag("--hours", type=float, default=48), flag("--limit", type=int, default=30))
    command(rates, "repo rate, T-bill and bond yields, and the rupee, from the RBI")
    command(find, "look up a symbol by company name", flag("text"))
    command(status, "what is stored on this computer")
    command(connect, "save an Upstox token; run this in your own terminal")
    command(sync, "download history ahead of time", flag("--sessions", type=int, default=130), flag("--kinds", default="shares,indices"))
    return p


END_OF_DAY = {"brief", "stock", "sectors", "scan", "options", "futures", "risk", "flows", "payoff", "backtest", "my"}


def answer(a, store):
    name = a.run.__name__
    data, sources, as_of, warnings, limits = a.run(a, store)
    end_of_day = name in END_OF_DAY and not getattr(a, "live", False) or (name == "live" and not broker.token())
    now, minute = store.now, store.now.hour * 60 + store.now.minute
    hours = now.weekday() < 5 and 555 <= minute < 930
    out = {"status": "ok", "asked_at_ist": now.strftime("%a %Y-%m-%d %H:%M"), "market_hours_now": hours, "next_weekdays": [f"{now + timedelta(days=n):%a %Y-%m-%d}" for n in range(1, 8) if (now + timedelta(days=n)).weekday() < 5], "as_of": as_of, "freshness": "END_OF_DAY" if end_of_day else "LIVE" if data.get("live") else "AS_STATED"}
    if end_of_day and not a.__dict__.get("date"):
        if (store.newest() - date.fromisoformat(as_of)).days > 5:
            out["freshness"] = "STALE"
            warnings.insert(0, f"The newest session available is {as_of}, which is old. Say so before giving any figure.")
        if store.unpublished:
            warnings.append(f"These are the {as_of} prices. {', '.join(sorted(set(store.unpublished)))} had no trading, or its file is not out yet.")
    out["data_line"] = f"Data: {', '.join(sources)} · as of {as_of if not end_of_day else f'{date.fromisoformat(as_of):%a} {as_of}'}" + (" close · end of day, not live" if end_of_day else "")
    if store.waiting and name != "status":
        out["status"] = "partial"
        w = store.waiting[0]
        out["next"] = f"Still downloading history ({w['have']} of {w['want']} sessions of {w['kind']}). Run the same command again to continue; it carries on from here."
    return {**out, "data": data, "warnings": warnings, "limits": limits}


def main(argv=None, store=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # Windows would otherwise fail on the rupee sign
    a = parser().parse_args(argv)
    try:
        store = store or Store(budget=a.budget)
        out = answer(a, store)
    except (Problem, Unavailable, broker.LiveError, ValueError) as e:
        out = {"status": "error", "message": str(e), "next": "Tell the user this message. Do not fill the gap from memory."}
    except NotFound as e:
        out = {"status": "error", "message": f"NSE has no file at {e}", "next": "Tell the user this message. Do not fill the gap from memory."}
    except (sqlite3.Error, OSError) as e:
        out = {"status": "error", "message": f"the data folder could not be used: {e}", "next": "Tell the user this message. If a downloaded file is damaged, deleting ~/.cache/indian-markets makes the tool download again. Never delete mine.db in ~/.config/indian-markets: it holds the user's own records."}
    if store:
        store.close()
    print(json.dumps(tidy(out), ensure_ascii=False, indent=1))
    return 0 if out["status"] != "error" else 1


if __name__ == "__main__":
    sys.exit(main())
