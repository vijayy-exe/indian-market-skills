"""The user's own holdings, watchlist and trade journal, kept in one private file on this computer.

It is not in the download cache, so clearing the cache cannot delete it. Trades are never changed or removed:
a mistake is marked void with a reason and stays in the file.
"""
from __future__ import annotations

import math
import os
import sqlite3
from datetime import date

import calc
from live import token_file

SCHEMA = """
create table if not exists holdings(s text primary key, quantity integer not null, average real not null, as_of text not null) without rowid;
create table if not exists watch(s text primary key, since text not null) without rowid;
create table if not exists trades(
    id integer primary key, s text not null, segment text not null, side text not null, quantity integer not null, price real not null, day text not null,
    stop real, target real, setup text, why text, strike real, kind text, expiry text, broker text not null, logged text not null);
create table if not exists exits(
    id integer primary key, trade integer not null references trades(id), quantity integer not null, price real not null, day text not null, why text, lesson text, logged text not null);
create table if not exists voided(trade integer primary key references trades(id), why text not null, logged text not null);
"""
ENOUGH = 30  # closed trades below which a win rate says very little


def open_file():
    path = token_file().parent / "mine.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
    db = sqlite3.connect(path, timeout=30)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def result(trade, exits):
    """One trade's money, with charges on both sides. The entry's charges are shared out by quantity closed."""
    sign = 1 if trade["side"] == "BUY" else -1
    day, segment, broker = date.fromisoformat(trade["day"]), trade["segment"], trade["broker"]
    other = "SELL" if sign > 0 else "BUY"
    closed = sum(x["quantity"] for x in exits)
    gross = sum(sign * (x["price"] - trade["price"]) * x["quantity"] for x in exits)
    entry = float(sum(calc.charges(segment, trade["side"], trade["price"], trade["quantity"], day, broker).values()))
    charges = entry * closed / trade["quantity"] + sum(float(sum(calc.charges(segment, other, x["price"], x["quantity"], date.fromisoformat(x["day"]), broker).values())) for x in exits)
    out = {"closed_quantity": closed, "open_quantity": trade["quantity"] - closed, "gross": gross, "charges": charges, "net": gross - charges}
    if exits:
        out["last_exit"] = max(x["day"] for x in exits)
        out["days_held"] = (date.fromisoformat(out["last_exit"]) - day).days
    if trade["stop"] is not None and closed:
        planned = sign * (trade["price"] - trade["stop"]) * closed
        out["planned_loss"] = planned
        out["times_planned_risk"] = (gross - charges) / planned if planned > 0 else None
        # How much worse than the stop the exits were, for exits beyond it.
        out["lost_beyond_stop"] = sum(max(sign * (trade["stop"] - x["price"]), 0) * x["quantity"] for x in exits)
    return out


def likely_range(wins, n, z=1.96):
    """Wilson's 95% range for the real win rate behind `wins` out of `n`, in percent."""
    share, spread = wins / n, z * z / n
    mid = (share + spread / 2) / (1 + spread)
    half = z * math.sqrt(share * (1 - share) / n + spread / (4 * n)) / (1 + spread)
    return max(mid - half, 0) * 100, min(mid + half, 1) * 100


def summary(done):
    """Totals for finished trades. `done` is a list of (trade, result)."""
    net = [r["net"] for _, r in done]
    won, lost = [x for x in net if x > 0], [x for x in net if x <= 0]
    out = {
        "trades": len(net), "won": len(won), "lost": len(lost), "win_rate_pct": len(won) / len(net) * 100,
        "net": sum(net), "charges": sum(r["charges"] for _, r in done), "average_per_trade": sum(net) / len(net),
        "average_win": sum(won) / len(won) if won else None, "average_loss": sum(lost) / len(lost) if lost else None,
    }
    if won and lost and sum(lost):
        size = out["average_win"] / -out["average_loss"]
        out["average_win_over_average_loss"] = size
        out["win_rate_needed_to_break_even_pct"] = 100 / (1 + size)
    return out
