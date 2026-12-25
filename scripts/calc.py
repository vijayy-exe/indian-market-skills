"""Calculations only: no files, no network. Lists are oldest first, and None means not enough history."""
from __future__ import annotations

import json
import math
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from statistics import fmean, median, pstdev

IST = timezone(timedelta(hours=5, minutes=30))
RATES = json.loads((Path(__file__).parent / "rates.json").read_text(encoding="utf-8"))
SEGMENTS = ("EQ_DELIVERY", "EQ_INTRADAY", "FUT", "OPT")


# ---------------------------------------------------------------- indicators

def sma(x, n):
    return fmean(x[-n:]) if len(x) >= n else None


def smooth(x, n, alpha):
    """Exponential smoothing seeded with the plain average of the first n values."""
    if len(x) < n:
        return [None] * len(x)
    out = [None] * (n - 1) + [fmean(x[:n])]
    for v in x[n:]:
        out.append(out[-1] + alpha * (v - out[-1]))
    return out


def ema(x, n):
    return smooth(x, n, 2 / (n + 1))


def wilder(x, n):
    return smooth(x, n, 1 / n)


def rsi(close, n=14):
    if len(close) < n + 1:
        return None
    moves = [b - a for a, b in zip(close, close[1:])]
    up = wilder([max(m, 0.0) for m in moves], n)[-1]
    down = wilder([max(-m, 0.0) for m in moves], n)[-1]
    if down == 0:
        return 50.0 if up == 0 else 100.0
    return 100 - 100 / (1 + up / down)


def macd(close, fast=12, slow=26, signal=9):
    if len(close) < slow:
        return None, None
    line = [a - b for a, b in zip(ema(close, fast), ema(close, slow)) if b is not None]
    return line[-1], ema(line, signal)[-1]


def true_ranges(high, low, close):
    return [max(h - l, abs(h - p), abs(l - p)) for h, l, p in zip(high[1:], low[1:], close)]


def atr(high, low, close, n=14):
    return wilder(true_ranges(high, low, close), n)[-1] if len(close) > n else None


def adx(high, low, close, n=14):
    """(adx, +DI, -DI), Wilder smoothing throughout."""
    if len(close) <= n:
        return None, None, None
    plus, minus = [], []
    for i in range(1, len(close)):
        up, down = high[i] - high[i - 1], low[i - 1] - low[i]
        plus.append(up if up > down and up > 0 else 0.0)
        minus.append(down if down > up and down > 0 else 0.0)
    rng = wilder(true_ranges(high, low, close), n)
    dx, p, m = [], None, None
    for r, a, b in zip(rng, wilder(plus, n), wilder(minus, n)):
        if not r:
            continue
        p, m = 100 * a / r, 100 * b / r
        if p + m:
            dx.append(100 * abs(p - m) / (p + m))
    return (wilder(dx, n)[-1] if dx else None), p, m


def bollinger(close, n=20, width=2.0):
    if len(close) < n:
        return None, None
    mid, dev = fmean(close[-n:]), pstdev(close[-n:])
    return mid - width * dev, mid + width * dev


def swings(high, low, k=3):
    """Last swing high and low, counted only once k later bars confirm them."""
    top = bottom = None
    for i in range(k, len(high) - k):
        around_h = high[i - k:i] + high[i + 1:i + k + 1]
        around_l = low[i - k:i] + low[i + 1:i + k + 1]
        top = high[i] if high[i] > max(around_h) else top
        bottom = low[i] if low[i] < min(around_l) else bottom
    return top, bottom


def percentile(x, q):
    s = sorted(x)
    at = (len(s) - 1) * q / 100
    lo = int(at)
    return s[lo] + (s[min(lo + 1, len(s) - 1)] - s[lo]) * (at - lo)


# ---------------------------------------------------------------- setups

SETUPS = {
    "breakout": "close above the highest high of the previous 20 sessions, on at least 1.5 times their average volume",
    "breakdown": "close below the lowest low of the previous 20 sessions, on at least 1.5 times their average volume",
    "volume_anomaly": "volume at least 2 standard deviations above the previous 20 sessions",
    "ma_crossover": "20-day EMA crossing the 50-day EMA today",
    "momentum": "close at least 8% up or down over 20 sessions",
    "unusual_move": "one-day move of at least 2.5 times the previous 20 sessions' daily volatility",
}


def setup(name, bars):
    """None when it does not match, a reason string when it cannot be checked, else the evidence."""
    need = {"ma_crossover": 51, "unusual_move": 22}.get(name, 21)
    if len(bars) < need:
        return f"needs {need} sessions, has {len(bars)}"
    c, v = [b["c"] for b in bars], [b["v"] for b in bars]
    if name in ("breakout", "breakdown"):
        down = name == "breakdown"
        edge = min(b["l"] for b in bars[-21:-1]) if down else max(b["h"] for b in bars[-21:-1])
        usual = fmean(v[-21:-1])
        if (c[-1] < edge if down else c[-1] > edge) and usual > 0 and v[-1] >= 1.5 * usual:
            return {"direction": "down" if down else "up", "level_crossed": edge, "volume_times_average": v[-1] / usual}
    elif name == "volume_anomaly":
        usual, dev = fmean(v[-21:-1]), pstdev(v[-21:-1])
        if dev and (v[-1] - usual) / dev >= 2:
            return {"direction": "none", "volume_z_score": (v[-1] - usual) / dev}
    elif name == "ma_crossover":
        f, s = ema(c, 20), ema(c, 50)
        if (f[-2] <= s[-2] and f[-1] > s[-1]) or (f[-2] >= s[-2] and f[-1] < s[-1]):
            return {"direction": "up" if f[-1] > s[-1] else "down", "ema20": f[-1], "ema50": s[-1]}
    elif name == "momentum":
        change = c[-1] / c[-21] - 1
        if abs(change) >= 0.08:
            return {"direction": "up" if change > 0 else "down", "change_20d_pct": change * 100}
    elif name == "unusual_move":
        r = [b / a - 1 for a, b in zip(c, c[1:])]
        dev = pstdev(r[-21:-1])
        if dev and abs(r[-1]) / dev >= 2.5:
            return {"direction": "up" if r[-1] > 0 else "down", "change_pct": r[-1] * 100, "times_usual_move": abs(r[-1]) / dev}
    return None


# ---------------------------------------------------------------- charges

def _rate(table, segment, on, side=None):
    for row in RATES[table]:
        if row["segment"] == segment and row["from"] <= on.isoformat() <= row.get("to", "9999"):
            return Decimal(row["rate"]) if side is None or row["side"] in ("BOTH", side) else Decimal(0)
    raise ValueError(f"no {table} rate is stored for {segment} on {on}; rates start on 2024-10-01")


def charges(segment, side, price, quantity, on, broker="discount"):
    """Every charge on one order. Price is the premium for options."""
    turnover = Decimal(str(price)) * quantity
    rule = RATES["brokers"][broker][segment]
    brokerage = Decimal(rule["flat"]) if "flat" in rule else min(Decimal(rule["pct"]) * turnover, Decimal(rule["cap"]))
    out = {
        "brokerage": brokerage,
        "stt": _rate("stt", segment, on, side) * turnover,
        "exchange": _rate("exchange", segment, on) * turnover,
        "sebi": Decimal(RATES["sebi"]) * turnover,
        "stamp_duty": _rate("stamp_buy", segment, on) * turnover if side == "BUY" else Decimal(0),
        "depository": Decimal(RATES["brokers"][broker]["dp_sell"]) if (segment, side) == ("EQ_DELIVERY", "SELL") else Decimal(0),
    }
    # GST is on the fees, never on STT or stamp duty.
    out["gst"] = Decimal(RATES["gst"]) * (out["brokerage"] + out["exchange"] + out["sebi"])
    return out


def round_trip(segment, buy, sell, quantity, buy_on, sell_on=None, broker="discount"):
    a = charges(segment, "BUY", buy, quantity, buy_on, broker)
    b = charges(segment, "SELL", sell, quantity, sell_on or buy_on, broker)
    out = {k: a[k] + b[k] for k in a}
    out["total"] = sum(out.values()).quantize(Decimal("0.01"), ROUND_HALF_UP)
    return out


# ---------------------------------------------------------------- options

def years_left(on: date, expiry: date, now: datetime | None = None) -> float:
    """To the 15:30 close on expiry day, from the 15:30 close on one day or from a moment in the session."""
    if now is None:
        return max((expiry - on).days, 0) / 365
    end = datetime(expiry.year, expiry.month, expiry.day, 15, 30, tzinfo=IST)
    return max((end - now).total_seconds(), 0) / (365 * 86400)


def _cdf(x):
    return 0.5 * math.erfc(-x / math.sqrt(2))


def black76(call, f, k, t, r, sigma):
    sign, disc, spread = (1 if call else -1), math.exp(-r * t), sigma * math.sqrt(t)
    if spread == 0:
        return disc * max(sign * (f - k), 0.0)
    d1 = math.log(f / k) / spread + spread / 2
    return disc * sign * (f * _cdf(sign * d1) - k * _cdf(sign * (d1 - spread)))


def greeks(call, f, k, t, r, sigma):
    """Delta and gamma per unit of the forward, theta per calendar day, vega per volatility point."""
    sign, disc, root = (1 if call else -1), math.exp(-r * t), math.sqrt(t)
    d1 = math.log(f / k) / (sigma * root) + sigma * root / 2
    pdf = math.exp(-d1 * d1 / 2) / math.sqrt(2 * math.pi)
    price = black76(call, f, k, t, r, sigma)
    return {
        "delta": disc * sign * _cdf(sign * d1),
        "gamma": disc * pdf / (f * sigma * root),
        "theta_per_day": (r * price - f * disc * pdf * sigma / (2 * root)) / 365,
        "vega": f * disc * pdf * root / 100,
    }


def implied_vol(price, call, f, k, t, r, lots=None, min_lots=10):
    """(volatility, status). A price that implies no volatility gets none."""
    if lots == 0:
        return None, "NOT_TRADED"
    if lots is not None and lots < min_lots:
        return None, "THINLY_TRADED"
    lo, hi = 1e-4, 5.0
    if price <= 0 or t <= 0 or black76(call, f, k, t, r, lo) >= price:
        return None, "NO_TIME_VALUE"
    if black76(call, f, k, t, r, hi) <= price:
        return None, "NO_SOLUTION"
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if black76(call, f, k, t, r, mid) < price else (lo, mid)
    return (lo + hi) / 2, "OK"


def parity_forward(quotes, spot, t, r, strikes=5):
    """Forward implied by call and put prices at the strikes nearest the spot; the median of several."""
    traded = {(q["k"], q["cp"]): q["c"] for q in quotes if q["v"] > 0 and q["c"] > 0}
    both = sorted((k for k, cp in traded if cp == "CE" and (k, "PE") in traded), key=lambda k: abs(k - spot))[:strikes]
    return median(k + (traded[k, "CE"] - traded[k, "PE"]) * math.exp(r * t) for k in both) if both else None


def interpolate(points, at):
    points = sorted(points)
    for (a, x), (b, y) in zip(points, points[1:]):
        if a <= at <= b:
            return x if a == b else x + (y - x) * (at - a) / (b - a)
    return None


def open_interest(quotes):
    total = {cp: sum(q["oi"] for q in quotes if q["cp"] == cp) for cp in ("CE", "PE")}
    volume = {cp: sum(q["v"] for q in quotes if q["cp"] == cp) for cp in ("CE", "PE")}

    def payout(at):
        return sum(q["oi"] * max(at - q["k"] if q["cp"] == "CE" else q["k"] - at, 0) for q in quotes)

    def largest(cp):
        rows = sorted((q for q in quotes if q["cp"] == cp and q["oi"] > 0), key=lambda q: -q["oi"])[:5]
        return [{"strike": q["k"], "open_interest": q["oi"], "change": q["doi"]} for q in rows]

    return {
        "call_open_interest": total["CE"], "put_open_interest": total["PE"],
        "put_call_ratio": total["PE"] / total["CE"] if total["CE"] else None,
        "put_call_ratio_volume": volume["PE"] / volume["CE"] if volume["CE"] else None,
        "max_pain": min(sorted({q["k"] for q in quotes}), key=payout) if sum(total.values()) else None,
        "largest_calls": largest("CE"), "largest_puts": largest("PE"),
    }


def build_up(price_change, oi_change):
    """The market's usual names for two signs. It does not say who traded or why."""
    if not price_change or not oi_change:
        return "unchanged"
    if oi_change > 0:
        return "long build-up" if price_change > 0 else "short build-up"
    return "short covering" if price_change > 0 else "long unwinding"


def now_ist() -> datetime:
    return datetime.now(IST)
