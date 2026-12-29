"""Run with: python3 -m unittest discover tests. Uses made-up prices and never touches the network."""
import contextlib
import gzip
import io
import json
import math
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import calc  # noqa: E402
import live  # noqa: E402
import market  # noqa: E402
import mine  # noqa: E402
import store  # noqa: E402
from store import Store, Unavailable  # noqa: E402

NOW = datetime(2026, 12, 24, 20, 0, tzinfo=calc.IST)
HOLIDAYS = {date(2026, 12, 25), date(2026, 12, 9), date(2026, 11, 11)}
SPECIAL = {date(2026, 11, 8)}  # a Sunday session
SPLIT_DAY = date(2026, 12, 15)


def trading(d):
    return d in SPECIAL or (d.weekday() < 5 and d not in HOLIDAYS)


def previous(d):
    d -= timedelta(days=1)
    while not trading(d):
        d -= timedelta(days=1)
    return d


KEYS = {"RELIANCE": "INE002A01018", "TCS": "INE467B01029", "INFY": "INE009A01021", "ITC": "INE154A01025", "SBIN": "INE062A01020", "SPLIT": "INE000S01010", "MISSED": "INE000M01010", "BREAK": "INE000B01010", "ONLYBSE": "INE000X01010"}
NAMES = {"RELIANCE": "RELIANCE INDUSTRIES LTD", "TCS": "TATA CONSULTANCY SERVICES LTD"}
EXPIRIES = (NOW.date(), date(2026, 12, 29), date(2027, 1, 5))


def price(symbol, d):
    """Adjusted for the split, as Upstox gives it. MISSED is a split Upstox did not adjust for."""
    n = (d - date(2025, 1, 1)).days
    p = {"RELIANCE": 1000, "TCS": 3000, "INFY": 1500, "ITC": 400, "SBIN": 800, "SPLIT": 400, "MISSED": 2000, "BREAK": 100, "ONLYBSE": 50}[symbol] * (1 + 0.02 * math.sin(n / 5))
    if symbol == "MISSED" and d >= SPLIT_DAY:
        p /= 5
    if symbol == "BREAK" and d == NOW.date():
        p = 120
    return round(p, 2)


def index_level(key, d):
    n = (d - date(2024, 1, 1)).days
    return 1000 + {"NSE_INDEX|Nifty 50": 1, "NSE_INDEX|Nifty IT": 2, "NSE_INDEX|Nifty Bank": 0.5}.get(key, 1) * n


def millis(d, hour=23, minute=59):
    return int(datetime(d.year, d.month, d.day, hour, minute, tzinfo=calc.IST).timestamp() * 1000)


class Upstox:
    """Answers like Upstox, with made-up prices. `now` is when the questions are asked."""

    def __init__(self, now=NOW):
        self.asked, self.now, self.rbi, self.dead = [], now, False, set()
        self.names = {f"{x}_EQ|{isin}": s for s, isin in KEYS.items() for x in (("BSE",) if s == "ONLYBSE" else ("NSE",))}

    def last_session(self):
        d = self.now.date()
        return d if trading(d) and self.now.hour >= 9 else previous(d)

    def bar(self, key, d):
        if key in self.names:
            s = self.names[key]
            c, p = price(s, d), price(s, previous(d))
            o = c if s == "MISSED" else p
            return [o, max(o, c) * 1.01, min(o, c) * 0.99, c, 900000 if s == "BREAK" and d == NOW.date() else 100000 + d.day * 100, 0]
        if key.startswith("NSE_FO|F"):
            return [25040, 25060, 25000, 25050, 100, 5850]
        c, p = index_level(key, d), index_level(key, previous(d))
        return [p, max(p, c), min(p, c), c, 0, 0]

    def get(self, path, **query):
        self.asked.append(path)
        if path.startswith("/v3/historical-candle/"):
            key, _, _, end, begin = path.removeprefix("/v3/historical-candle/").rsplit("/", 4)
            d, out = date.fromisoformat(end), []
            while d >= date.fromisoformat(begin):
                if trading(d) and d < self.now.date():  # today's candle appears only the next morning
                    out.append([f"{d}T00:00:00+05:30", *self.bar(key, d)])
                d -= timedelta(days=1)
            return {"candles": out}
        if path == "/v2/market-quote/quotes":
            out, d = {}, self.last_session()
            for key in query["instrument_key"].split(","):
                if key in self.dead:
                    continue
                o, h, l, c, v, _ = self.bar(key, d)
                before = 25000 if key.startswith("NSE_FO") else self.bar(key, previous(d))[3]
                at = min(datetime(d.year, d.month, d.day, 15, 59, 30, tzinfo=calc.IST), self.now - timedelta(seconds=3))
                out[key.replace("|", ":")] = {"instrument_token": key, "last_price": c, "net_change": c - before, "last_trade_time": str(int(at.timestamp() * 1000)), "volume": v, "average_price": c, "oi": 6500.0,
                                              "ohlc": {"open": o, "high": h, "low": l, "close": c}, "depth": {"buy": [{"price": c - 0.1}], "sell": [{"price": 0}]}, "lower_circuit_limit": round(c * 0.9, 2), "upper_circuit_limit": round(c * 1.1, 2)}
            return out
        if path == "/v2/option/chain":
            x, now = date.fromisoformat(query["expiry_date"]), min(self.now, datetime(2026, 12, 24, 15, 30, tzinfo=calc.IST))

            def side(price, volume=32500):
                return {"market_data": {"ltp": price, "bid_price": price, "ask_price": price, "volume": volume, "oi": 100, "prev_oi": 40}}
            if query["instrument_key"] == f"NSE_EQ|{KEYS['RELIANCE']}":
                return [{"strike_price": 950, "underlying_spot_price": 1000, "put_options": side(10)}, {"strike_price": 1050, "underlying_spot_price": 1000, "call_options": side(12)}]
            t = calc.years_left(now.date(), x, now)
            return [{"strike_price": k, "underlying_spot_price": 25000, **{name: side(calc.black76(cp == "CE", 25050, k, t, math.log(1.06), 0.12), 0 if k == 24000 else 32500) for name, cp in (("call_options", "CE"), ("put_options", "PE"))}} for k in range(24000, 26001, 250)]
        if path == "/v2/market/holidays":
            return [{"date": "2026-12-25", "description": "Christmas", "closed_exchanges": ["NSE", "BSE"], "open_exchanges": []},
                    {"date": "2027-01-01", "description": "New Year Day", "closed_exchanges": [], "open_exchanges": [{"exchange": "NSE", "start_time": millis(date(2027, 1, 1), 9, 15), "end_time": millis(date(2027, 1, 1), 15, 30)}]}]
        if path in ("/v2/market/fii", "/v2/market/dii"):
            row = {"buy_amount": 100.0, "sell_amount": 60.0, "total_long_contracts": 25, "total_short_contracts": 75, "total_call_long_contracts": 1, "total_call_short_contracts": 3, "total_put_long_contracts": 2, "total_put_short_contracts": 4}
            return {k: [{**row, "time_stamp": millis(NOW.date(), 0, 0)}, {**row, "time_stamp": millis(date(2026, 12, 23), 0, 0), "total_short_contracts": 70}] for k in query["data_type"].split(",")}
        if path == "/v2/ipos":
            return [{"name": "Thing IPO", "status": query["status"], "issue_type": "regular", "minimum_price": 90, "maximum_price": 100, "bidding_start_date": "2026-12-28", "bidding_end_date": "2026-12-30", "issue_size": 50.0, "total_subscription": "1.5"}]
        if path == "/v2/news":
            return {k: [{"heading": f"{self.names[k]} news", "summary": "x", "article_link": "https://u/1", "published_time": millis(NOW.date(), 12, 0)}] for k in query["instrument_keys"].split(",")}
        if path.endswith("/corporate-actions"):
            isin = path.split("/")[3]
            rows = {KEYS["RELIANCE"]: [("Dividend", "29 Dec 2026", None)], KEYS["SPLIT"]: [("Split", "15 Dec 2026", "2:10")], KEYS["TCS"]: [("Bonus", "15 Jan 2025", "1:1")]}.get(isin, [])
            return [{"name": n, "expiry_date": d, "ratio": r, "amount": 5.0 if n == "Dividend" else 0.0, "event_details": [{"name": "Details", "value": f"{n} details"}]} for n, d, r in rows]
        if path.endswith("/profile"):
            return {"sector": "Things", "company_profile": "Makes things."}
        if path.endswith("/key-ratios"):
            return [{"name": "P/E", "company_value": "17.4", "sector_value": "17.1"}]
        if path.endswith("/share-holdings"):
            return [{"category": "promoters", "history": [{"value": 50.4, "period": "Sep 2026"}]}]
        if path.endswith("/income-statement"):
            return {"type": "consolidated", "units_in": "crore", "income_statement": [{"category": "revenue", "history": [{"value": 10.0, "period": query.get("time_period", "yearly"), "change": "+1%"}]}]}
        raise live.LiveError(f"nothing at {path}")

    def fetch(self, url):
        self.asked.append(url)
        if "instruments/exchange/" in url:
            exchange = url.split("/")[-1].split(".")[0]
            out = [{"segment": f"{exchange}_EQ", "instrument_type": "EQ" if exchange == "NSE" else "A", "trading_symbol": s, "name": NAMES.get(s, s + " LTD"), "isin": KEYS[s], "instrument_key": k} for k, s in self.names.items() if k.startswith(exchange)]
            out.append({"segment": f"{exchange}_EQ", "instrument_type": "SG" if exchange == "NSE" else "F", "trading_symbol": "BOND", "name": "BOND", "isin": "X", "instrument_key": f"{exchange}_EQ|X"})
            if exchange == "NSE":
                for u, key, lot in (("NIFTY", live.INDEX_KEYS["NIFTY"], 65), ("NIFTYNXT50", live.INDEX_KEYS["NIFTYNXT50"], 25), *((s, f"NSE_EQ|{KEYS[s]}", 500) for s in ("RELIANCE", "TCS", "MISSED", "BREAK"))):
                    for i, x in enumerate(EXPIRIES if u == "NIFTY" else EXPIRIES[1:2]):
                        both = {"segment": "NSE_FO", "underlying_symbol": u, "underlying_key": key, "expiry": millis(x), "lot_size": lot, "weekly": i == 0}
                        out += [{**both, "instrument_type": "FUT", "instrument_key": f"NSE_FO|F{u}{i}"}, {**both, "instrument_type": "CE", "instrument_key": f"NSE_FO|O{u}{i}"}]
            return gzip.compress(json.dumps(out).encode())
        if "economictimes" in url:
            return b"<rss><channel><item><title>Reliance &amp;amp; rivals</title><link>https://e/1</link><description>&lt;b&gt;Up&lt;/b&gt;</description><pubDate>Thu, 24 Dec 2026 12:00:00 GMT</pubDate></item><item><title>Old</title><link>https://e/2</link><pubDate>Thu, 03 Dec 2026 12:00:00 GMT</pubDate></item></channel></rss>"
        if "rbi.org.in/pressreleases" in url:
            return b"<rss><channel><item><title>New rule</title><link>https://r/1</link><pubDate>Thu, 24 Dec 2026 12:00:00 GMT</pubDate></item><item><title>Old rule</title><link>https://r/2</link><pubDate>Thu, 01 Oct 2026 12:00:00 GMT</pubDate></item></channel></rss>"
        if url == "https://www.rbi.org.in/" and self.rbi:
            return b"<p>Policy Repo Rate</p> : 6.00% INR / 1 USD : 92.8311 (As at 1.00pm of December 24, 2026) 6.94% GS 2036 : 7.2472% # 91 day T-bills : 6.1077%* # as on December 23, 2026"
        raise Unavailable(f"{url} is down")


class Case(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        clean = {k: v for k, v in os.environ.items() if k != "UPSTOX_TOKEN"}
        for patch in (mock.patch.dict(os.environ, {**clean, "INDIAN_MARKETS_CONFIG": self.dir.name}, clear=True),):
            patch.start()
            self.addCleanup(patch.stop)
        self.upstox = Upstox()

    def store(self, now=NOW):
        self.upstox.now = now
        s = Store(self.dir.name, get=self.upstox.get, fetch=self.upstox.fetch, now=now)
        self.addCleanup(s.close)
        return s

    def run_tool(self, *argv, store=None):
        text = io.StringIO()
        with contextlib.redirect_stdout(text):
            market.main([str(x) for x in argv], store or self.store())
        return json.loads(text.getvalue())


class Prices(Case):
    def test_sessions_leave_out_holidays_and_include_special_ones(self):
        days = self.store().days(45)
        self.assertNotIn("2026-12-09", days)
        self.assertIn("2026-11-08", days)
        self.assertEqual((len(days), days[-1]), (45, "2026-12-24"))

    def test_todays_bar_counts_only_once_the_session_is_over(self):
        self.assertEqual(self.store(datetime(2026, 12, 24, 11, 0, tzinfo=calc.IST)).days(2)[-1], "2026-12-23")
        self.assertEqual(self.store(datetime(2026, 12, 24, 16, 4, tzinfo=calc.IST)).days(2)[-1], "2026-12-23")
        self.assertEqual(self.store(datetime(2026, 12, 24, 16, 5, tzinfo=calc.IST)).days(2)[-1], "2026-12-24")
        self.assertEqual(self.store(datetime(2026, 12, 26, 12, 0, tzinfo=calc.IST)).days(2)[-1], "2026-12-24")

    def test_history_is_fetched_once_a_day_and_again_the_next_morning(self):
        def asked():
            return sum("historical" in x and KEYS["TCS"] in x for x in self.upstox.asked)
        self.run_tool("stock", "TCS")
        self.run_tool("stock", "TCS", "--sessions", 260)
        self.assertEqual(asked(), 1)
        self.run_tool("stock", "TCS", store=self.store(datetime(2026, 12, 28, 7, 0, tzinfo=calc.IST)))
        self.assertEqual(asked(), 2)  # the last fetch was before 8 am on the 27th
        self.run_tool("stock", "TCS", store=self.store(datetime(2026, 12, 28, 9, 0, tzinfo=calc.IST)))
        self.assertEqual(asked(), 3)

    def test_a_longer_history_replaces_a_shorter_one(self):
        s = self.store()
        s.load([], NOW.date() - timedelta(days=30))
        self.assertEqual(len(s.days(1000)), 1000)

    def test_a_scan_asks_for_all_quotes_at_once(self):
        self.run_tool("scan")
        self.assertLessEqual(sum(x == "/v2/market-quote/quotes" for x in self.upstox.asked), 2)

    def test_requests_are_spaced_and_capped(self):
        s, waits = self.store(), []
        with mock.patch("store.time.sleep", waits.append), mock.patch("store.time.monotonic", return_value=1000.0):
            for _ in range(store.PER_MINUTE + 1):
                s.ask("/v2/market/holidays")
        self.assertAlmostEqual(waits[0], store.GAP)
        self.assertEqual(waits[-1], 60)

    def test_an_unreachable_upstox_is_an_error_not_a_guess(self):
        def down(*_, **__):
            raise live.LiveError("no network")
        self.upstox.get = down
        out = self.run_tool("stock", "RELIANCE")
        self.assertEqual((out["status"], "data" in out), ("error", False))

    def test_without_an_account_it_says_how_to_connect(self):
        s = self.store()
        s.get = live.get
        out = self.run_tool("live", "RELIANCE", store=s)
        self.assertEqual(out["status"], "error")
        self.assertIn("connect it first", out["message"])

    def test_a_changed_list_is_refused(self):
        s = self.store()
        s.fetch = lambda url: gzip.compress(b"[]")
        with self.assertRaises(Unavailable):
            s.listed()
        s.fetch = lambda url: b"<html>"
        with self.assertRaises(Unavailable):
            s.listed()

    def test_old_data_is_called_stale(self):
        later = self.store(datetime(2027, 1, 20, 20, 0, tzinfo=calc.IST))
        self.upstox.now = NOW + timedelta(days=1)
        self.assertEqual(self.run_tool("stock", "RELIANCE", "--sessions", 5, store=later)["freshness"], "STALE")

    def test_a_share_only_on_bse_is_found(self):
        self.assertEqual(self.run_tool("stock", "ONLYBSE")["data"]["session"]["close"], price("ONLYBSE", NOW.date()))
        self.assertEqual(self.run_tool("find", "onlybse")["data"]["matches"][0]["listed_on"], "BSE")
        self.assertEqual(self.run_tool("find", "bond")["data"]["found"], 0)


class Calculations(unittest.TestCase):
    def test_indicators_on_hand_worked_values(self):
        self.assertEqual(calc.sma([1, 2, 3, 4], 2), 3.5)
        self.assertEqual(calc.ema([2, 4, 6], 2)[1:], [3, 5])
        self.assertAlmostEqual(calc.rsi([1, 2, 1, 3], 2), 100 - 100 / (1 + 1.25 / 0.25))
        self.assertEqual(calc.rsi([5] * 20), 50)
        self.assertIsNone(calc.rsi([1, 2, 3]))
        self.assertEqual(calc.atr([10, 12, 13], [9, 10, 11], [9.5, 11, 12], 2), (2.5 + 2) / 2)

    def test_a_swing_needs_later_bars_to_confirm_it(self):
        high, low = [1, 2, 3, 9, 3, 2, 1], [1, 1, 1, 1, 1, 1, 1]
        self.assertEqual(calc.swings(high, low)[0], 9)
        self.assertIsNone(calc.swings(high[:-1], low[:-1])[0])

    def test_delivery_charges_by_hand(self):
        c = calc.round_trip("EQ_DELIVERY", 1000, 1100, 100, date(2026, 12, 1))
        self.assertEqual(c["stt"], Decimal("210"))  # 0.1% of 1,00,000 and of 1,10,000
        self.assertEqual(c["stamp_duty"], Decimal("15"))  # 0.015% of the buy
        self.assertEqual(c["exchange"], Decimal("6.237"))
        self.assertEqual(c["gst"], Decimal("0.18") * (Decimal("6.237") + Decimal("0.21")))
        self.assertEqual(c["total"], Decimal("247.95"))

    def test_rates_follow_the_trade_date(self):
        self.assertEqual(calc.charges("OPT", "SELL", 100, 1000, date(2026, 3, 31))["stt"], Decimal("100"))
        self.assertEqual(calc.charges("OPT", "SELL", 100, 1000, date(2026, 4, 1))["stt"], Decimal("150"))
        self.assertEqual(calc.charges("OPT", "BUY", 100, 1000, date(2026, 4, 1))["stt"], 0)
        with self.assertRaises(ValueError):
            calc.charges("FUT", "SELL", 100, 1, date(2020, 1, 1))

    def test_option_prices(self):
        f, k, t, r, v = 25000, 25200, 0.05, 0.06, 0.15
        call, put = calc.black76(True, f, k, t, r, v), calc.black76(False, f, k, t, r, v)
        self.assertAlmostEqual(call - put, math.exp(-r * t) * (f - k), places=6)
        self.assertAlmostEqual(calc.implied_vol(call, True, f, k, t, r)[0], v, places=6)
        g = calc.greeks(True, f, k, t, r, v)
        self.assertAlmostEqual(g["delta"], (calc.black76(True, f + 1, k, t, r, v) - calc.black76(True, f - 1, k, t, r, v)) / 2, places=5)
        self.assertAlmostEqual(g["vega"], (calc.black76(True, f, k, t, r, v + 0.005) - calc.black76(True, f, k, t, r, v - 0.005)), places=2)
        self.assertAlmostEqual(g["theta_per_day"] * 0.01, calc.black76(True, f, k, t - 0.01 / 365, r, v) - call, places=4)
        self.assertEqual(calc.implied_vol(50, True, f, k, t, r, lots=0), (None, "NOT_TRADED"))
        self.assertEqual(calc.implied_vol(1, False, f, 26000, t, r)[1], "NO_TIME_VALUE")

    def test_time_to_expiry_counts_minutes_during_the_day(self):
        now = datetime(2026, 12, 29, 14, 30, tzinfo=calc.IST)
        self.assertAlmostEqual(calc.years_left(now.date(), now.date(), now) * 365 * 24, 1)


class Answers(Case):
    def test_stock(self):
        out = self.run_tool("stock", "nse:reliance", "--sessions", 60, "--bars", 3)
        d = out["data"]
        self.assertEqual((out["status"], out["as_of"], out["freshness"]), ("ok", "2026-12-24", "END_OF_DAY"))
        self.assertAlmostEqual(d["session"]["close"], price("RELIANCE", NOW.date()))
        self.assertAlmostEqual(d["session"]["change_pct"], (price("RELIANCE", NOW.date()) / price("RELIANCE", date(2026, 12, 23)) - 1) * 100, places=3)
        self.assertAlmostEqual(d["todays_price_limits"]["upper"], price("RELIANCE", NOW.date()) * 1.1, 1)
        self.assertGreaterEqual(d["year"]["high"], d["high_low_in_period"]["high"])
        self.assertNotIn("now", d)
        self.assertEqual(len(d["recent_bars"]), 3)

    def test_during_a_session_the_indicators_stop_at_the_day_before(self):
        out = self.run_tool("stock", "BREAK", store=self.store(datetime(2026, 12, 24, 11, 0, tzinfo=calc.IST)))
        self.assertEqual((out["as_of"], out["data"]["now"]["price"], out["data"]["now"]["live"]), ("2026-12-23", 120, True))
        self.assertLess(out["data"]["high_low_in_period"]["high"], 110)
    def test_an_earlier_date_sees_nothing_later(self):
        out = self.run_tool("stock", "BREAK", "--sessions", 40, "--date", "2026-12-23")
        self.assertEqual(out["as_of"], "2026-12-23")
        self.assertLess(out["data"]["high_low_in_period"]["high"], 110)

    def test_a_split_upstox_missed_is_adjusted_and_reported(self):
        out = self.run_tool("stock", "MISSED", "--sessions", 60)
        self.assertLess(out["data"]["high_low_in_period"]["high"], 430)
        self.assertIn("1 share into 5", " ".join(out["warnings"]))
        self.assertNotIn("1 share into", " ".join(self.run_tool("stock", "SPLIT", "--sessions", 60)["warnings"]))
    def test_unknown_share(self):
        out = self.run_tool("stock", "NOPE", "--sessions", 5)
        self.assertEqual(out["status"], "error")
        self.assertIn("find", out["message"])

    def test_scan_finds_the_breakout_and_only_it(self):
        out = self.run_tool("scan", "--setups", "breakout")
        self.assertEqual([m["symbol"] for m in out["data"]["matches"]], ["BREAK"])
        self.assertEqual(out["data"]["checked"], 4)
        self.assertIn("no member list", self.run_tool("scan", "--universe", "nifty50")["message"])
        self.assertEqual(self.run_tool("scan", "--universe", "TCS,NOPE")["data"]["skipped"][-1]["reason"], "no prices for this symbol")

    def test_sector_strength(self):
        d = self.run_tool("sectors", "--lookback", 10, "--momentum", 5)["data"]["sectors"]
        self.assertEqual((d[0]["sector"], d[-1]["sector"], len(d)), ("Nifty IT", "Nifty Bank", 16))
        self.assertGreater(d[0]["strength_vs_nifty50"], 1)

    def test_options_recover_the_volatility_they_were_priced_with(self):
        out = self.run_tool("options", "nifty", "--rate", 6)
        d = out["data"]
        self.assertEqual(d["expiry"], "2026-12-29")  # not the contract that expired at today's close
        self.assertAlmostEqual(d["volatility"]["at_the_money_iv_pct"], 12, places=1)
        self.assertEqual((d["expiry_kind"], self.run_tool("options", "nifty", "--expiry", "2026-12-24")["status"]), ("monthly", "error"))
        self.assertEqual([x["expiry"] for x in d["volatility"]["by_expiry"]], ["2027-01-05"])
        noon = self.run_tool("options", "nifty", "--rate", 6, store=self.store(datetime(2026, 12, 24, 12, 0, tzinfo=calc.IST)))
        self.assertEqual((noon["data"]["expiry"], noon["freshness"]), ("2026-12-24", "LIVE"))  # still trading on its last day
        self.assertEqual(d["expiry_weekday"], "Tuesday")
        self.assertAlmostEqual(d["volatility"]["forward"], 25050, delta=0.5)
        self.assertEqual(d["volatility"]["contracts_by_status"]["NOT_TRADED"], 2)
        self.assertNotIn("volatility", self.run_tool("options", "nifty")["data"])

    def test_the_rbi_rate_is_used_when_none_is_given(self):
        self.upstox.rbi = True
        v = self.run_tool("options", "nifty")["data"]["volatility"]
        self.assertEqual((v["interest_rate_pct"], v["interest_rate_from"]), (6.1077, "RBI, 91-day Treasury bill, as on December 23, 2026"))
        self.assertEqual(self.run_tool("options", "nifty", "--rate", 5)["data"]["volatility"]["interest_rate_from"], "given")
        d = self.run_tool("rates")["data"]
        self.assertEqual((d["repo_rate_pct"], d["rupees_per_us_dollar"], d["government_bonds"][0]["yield_pct"]), (6, 92.83, 7.2472))

    def test_futures(self):
        d = self.run_tool("futures", "NIFTY", "--rate", 6)["data"]
        c = d["contracts"][0]
        self.assertEqual((c["change_pct"], c["open_interest"], c["oi_change"], c["price_and_oi"], c["lot_size"]), (0.2, 6500, 650, "long build-up", 65))
        self.assertAlmostEqual(c["basis"], 25050 - d["contracts"][0]["spot"], 1)
        self.assertEqual((d["all_expiries_together"]["oi_change"], d["all_expiries_together"]["price_and_oi"]), (1950, "long build-up"))
        self.assertEqual(self.run_tool("futures", "INFY")["status"], "error")
        self.assertEqual((d["contracts"][0]["expiry"], d["contracts"][-1]["expiry"], d["contracts"][-1]["finished"]), ("2026-12-29", "2026-12-24", True))
        noon = self.run_tool("futures", "NIFTY", "--rate", 6, store=self.store(datetime(2026, 12, 24, 12, 0, tzinfo=calc.IST)))
        self.assertEqual((noon["data"]["contracts"][0]["expiry"], noon["freshness"]), ("2026-12-24", "LIVE"))
    def test_rolling_to_the_next_month_is_not_build_up(self):
        bar = self.upstox.bar
        self.upstox.bar = lambda key, d: [*bar(key, d)[:5], 12000] if key == "NSE_FO|FNIFTY1" else bar(key, d)
        d = self.run_tool("futures", "NIFTY", "--rate", 6)["data"]
        self.assertEqual((d["contracts"][1]["price_and_oi"], d["all_expiries_together"]["price_and_oi"]), ("long build-up", "short covering"))
    def test_iron_condor(self):
        legs = ["sell 1 25250 CE @ 100", "buy 1 25500 CE @ 40", "sell 1 24750 PE @ 90", "buy 1 24500 PE @ 30"]
        d = self.run_tool("payoff", "NIFTY", *[x for leg in legs for x in ("--leg", leg)], "--rate", 6)["data"]
        self.assertEqual((d["most_you_can_make"], d["most_you_can_lose"]), (120 * 65, 130 * 65))
        self.assertEqual(d["break_even_at"], [24630, 25370])
        self.assertEqual(d["profitable_range"]["width_points"], 740)

    def test_a_naked_call_has_no_limit(self):
        out = self.run_tool("payoff", "NIFTY", "--leg", "sell 1 25500 CE @ 50")
        self.assertEqual(out["data"]["most_you_can_lose"], "no limit")
        self.assertIn("no limit", out["warnings"][0])
        hedge = self.run_tool("payoff", "NIFTY", "--leg", "buy 1 FUT @ 25050", "--leg", "sell 1 25500 CE @ 50")["data"]
        self.assertEqual((hedge["most_you_can_make"], hedge["break_even_at"]), (500 * 65, [25000]))

    def test_tax_on_a_delivery_gain_by_hand(self):
        trade = ("costs", "--segment", "EQ_DELIVERY", "--buy", 300, "--sell", 312, "--quantity", 500, "--tax-rate", 20)
        d = self.run_tool(*trade)["data"]
        gain = 6000 - (d["charges"]["total"] - 306)
        self.assertAlmostEqual(d["capital_gains_tax"]["tax_with_cess"], gain * 0.208, 1)
        self.assertAlmostEqual(d["capital_gains_tax"]["left_after_tax"], d["net_profit"] - gain * 0.208, 1)
        loss = self.run_tool("costs", "--segment", "EQ_DELIVERY", "--buy", 312, "--sell", 300, "--quantity", 500, "--tax-rate", 20)["data"]
        self.assertEqual(loss["capital_gains_tax"]["tax_with_cess"], 0)
        self.assertEqual(self.run_tool("costs", "--segment", "FUT", "--buy", 300, "--sell", 312, "--quantity", 500, "--tax-rate", 20)["status"], "error")

    def test_the_calendar_puts_events_on_the_right_day(self):
        d = self.run_tool("calendar", "--days", 7, "--symbols", "RELIANCE,NOPE")
        got = {x["day"]: x for x in d["data"]["days"]}
        self.assertEqual(list(got)[:4], ["Thu 2026-12-24", "Fri 2026-12-25", "Mon 2026-12-28", "Tue 2026-12-29"])
        self.assertEqual((got["Fri 2026-12-25"]["trading"], got["Fri 2026-12-25"]["events"]), (False, ["Market closed: Christmas"]))
        self.assertEqual(got["Mon 2026-12-28"]["events"], ["Last day to buy RELIANCE, Dividend: Dividend details"])
        self.assertEqual(got["Tue 2026-12-29"]["events"][0], "F&O expiry on NSE: NIFTY (monthly), NIFTYNXT50 (monthly), 4 shares (monthly)")
        self.assertEqual(got["Tue 2026-12-29"]["events"][1], "Ex-date: RELIANCE, Dividend: Dividend details")
        self.assertEqual((got["Fri 2027-01-01"]["trading"], got["Fri 2027-01-01"]["events"]), (True, ["New Year Day: shares trade 09:15 to 15:30"]))
        self.assertIn("NOPE", " ".join(d["warnings"]))
        self.assertEqual([(x["status"], x["times_subscribed"]) for x in d["data"]["ipos"]], [("open", 1.5), ("upcoming", None)])
    def test_the_last_day_to_buy_skips_a_holiday(self):
        s = self.store(datetime(2026, 12, 22, 12, 0, tzinfo=calc.IST))
        actions = [{"name": "Dividend", "expiry_date": "28 Dec 2026", "ratio": None, "amount": 1.0, "event_details": []}]
        get = s.get
        s.get = lambda path, **q: actions if path.endswith("corporate-actions") else get(path, **q)
        self.assertEqual(market.coming(s, "TCS")[0]["last_day_to_buy"], "Thu 2026-12-24")  # Friday is Christmas

    def test_failed_dividend_lookups_are_counted_and_not_remembered(self):
        def broken(path, **q):
            if path.endswith("corporate-actions"):
                raise live.LiveError("busy")
            return self.upstox.get(path, **q)
        s = self.store()
        s.get = broken
        self.assertIn("could not be read for 4 of 4", " ".join(self.run_tool("calendar", "--symbols", "fo", store=s)["warnings"]))
        self.assertIn("Ex-date: RELIANCE", json.dumps(self.run_tool("calendar", "--symbols", "fo")["data"]))
    def test_the_upstox_check_compares_prices_and_stays_on_its_list(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "dev"))
        import upstox_check
        candles = [["2026-12-24T00:00:00+05:30", 0, 0, 0, 100.0, 1, 0], ["2026-12-23T00:00:00+05:30", 0, 0, 0, 5.0, 1, 0]]
        self.assertEqual(upstox_check.compare(candles, {"2026-12-23": 100.0, "2026-12-24": 100.0, "2026-12-22": 9.0}), (2, ["2026-12-23"], 20.0))
        self.assertEqual(upstox_check.compare([], {"2026-12-23": 1.0}), (0, [], None))
        for path in ("/v2/order/place", "/v2/user/profile", "/v2/market/../order/place"):
            with self.assertRaises(ValueError):
                upstox_check.read(path)

    def test_old_releases_are_left_out(self):
        out = self.run_tool("filings")
        self.assertEqual([x["title"] for x in out["data"]["items"]], ["New rule"])
        self.assertIn("sebi could not be read", out["warnings"][0])
        self.assertIn("news --symbol", self.run_tool("filings", "--kind", "results")["message"])
    def test_a_feed_with_entities_is_refused(self):
        s = self.store()
        s.fetch = lambda url: b'<!DOCTYPE x [<!ENTITY a "b">]><rss/>'
        with self.assertRaises(market.Unavailable):
            market.feed(s, "https://x/feed")

    def test_how_many_shares_one_became(self):
        self.assertEqual([market.split_factor({"kind": k, "ratio": r}) for k, r in (("Split", "2:10"), ("Split", "1:5"), ("Bonus", "3:1"), ("Bonus", "1:2"), ("Dividend", None))], [5, 5, 4, 1.5, 1])
    def test_shares_already_held_can_be_hedged(self):
        legs = ["--leg", "hold 500 shares @ 990", "--leg", "buy 1 950 PE", "--leg", "sell 1 1050 CE"]
        d = self.run_tool("payoff", "RELIANCE", *legs)["data"]
        self.assertEqual((d["most_you_can_lose"], d["most_you_can_make"]), ((990 - 950 - 2) * 500, (1050 - 990 + 2) * 500))
        self.assertEqual(self.run_tool("payoff", "NIFTY", "--leg", "hold 5 shares")["status"], "error")

    def test_the_years_range_is_one_year(self):
        bars = [{"d": d, "h": h, "l": h - 1} for d, h in (("2025-12-24", 99), ("2025-12-26", 50), ("2026-12-24", 40))]
        year = market.year_range(bars)
        self.assertEqual((year["high"], year["high_on"], year["low"]), (50, "2025-12-26", 39))
    def test_size_never_risks_more_than_asked(self):
        for capital, entry, stop, segment in ((200000, 1230, 1200, "EQ_DELIVERY"), (50000, 100, 99, "EQ_INTRADAY"), (900000, 100, 102, "EQ_INTRADAY"), (900000, 25000, 24900, "FUT")):
            d = self.run_tool("size", "NIFTY", "--capital", capital, "--entry", entry, "--stop", stop, "--risk-pct", 1, "--segment", segment)["data"]
            self.assertGreater(d["quantity"], 0)
            self.assertLessEqual(d["loss_at_stop_charges_included"], capital * 0.01 + 0.01)
        self.assertEqual(d["quantity"] % 65, 0)

    def test_size_refuses_nonsense(self):
        base = ["size", "RELIANCE", "--capital", 100000]
        for rest in (["--entry", 100, "--stop", 100, "--risk-pct", 1], ["--entry", 100, "--stop", 90, "--risk-pct", 50], ["--entry", 100, "--stop", 110, "--risk-pct", 1], ["--entry", 100, "--stop", 90, "--risk-pct", 1, "--target", 95]):
            self.assertEqual(self.run_tool(*base, *rest)["status"], "error")

    def test_risk(self):
        p = price("RELIANCE", NOW.date())
        d = self.run_tool("risk", "RELIANCE", "--capital", 200000, "--entry", p, "--stop", p - 40, "--target", p + 100, "--risk-pct", 1)["data"]
        by = {c["check"]: c["result"] for c in d["checks"]}
        self.assertEqual((by["dividend, split or bonus ahead"], by["entry and stop inside today's price limits"]), ("WARNING", "PASS"))
        self.assertEqual((by["exchange surveillance flags"], by["results date"]), ("UNKNOWN", "UNKNOWN"))
        d = self.run_tool("risk", "RELIANCE", "--capital", 200000, "--entry", p * 1.5, "--stop", p, "--risk-pct", 5)["data"]
        self.assertEqual(d["verdict"], "BLOCK")

    def test_backtest_enters_after_the_match(self):
        out = self.run_tool("backtest", "breakout", "--universe", "BREAK", "--hold", 1, "--sessions", 90)
        self.assertEqual(out["data"]["after_a_match"], {})  # the only match is on the last day, with no later price
        self.assertIn("too few", out["warnings"][0])

    def test_flows(self):
        d = self.run_tool("flows")["data"]
        self.assertEqual(d["shares_bought_and_sold"][-1]["fii_net_crore"], 40)
        self.assertEqual((d["over_these_sessions"]["sessions"], d["over_these_sessions"]["dii_net_crore"]), (2, 80))
        held = d["fii_positions"]
        self.assertEqual((held["index_futures_long_share_pct"], held["index_futures"]["net_contracts"], held["index_futures"]["change_from_previous_session"]), (25, -50, -5))
        self.assertEqual((held["index_calls"]["net_contracts"], held["index_puts"]["net_contracts"]), (-2, -2))
        self.assertEqual(self.run_tool("flows", "--date", "2026-12-23")["as_of"], "2026-12-23")
        self.assertEqual(market.position(-100, -5)["in_words"], "net short, more than the session before")
        self.assertEqual(market.position(-100, 5)["in_words"], "net short, less than the session before")
        self.assertEqual(market.position(100, 5)["in_words"], "net long, more than the session before")
    def test_news(self):
        out = self.run_tool("news", "--about", "reliance")
        self.assertEqual([x["title"] for x in out["data"]["items"]], ["Reliance & rivals"])
        self.assertIn("mint could not be read", out["warnings"][0])
        both = self.run_tool("news", "--symbol", "RELIANCE")["data"]["items"]
        self.assertEqual({x["source"] for x in both}, {"upstox", "economic_times"})

    def test_company(self):
        d = self.run_tool("company", "RELIANCE")["data"]
        self.assertEqual((d["sector"], d["ratios"]["P/E"]["company"], d["owners_pct"]["promoters"][0]["value"]), ("Things", "17.4", 50.4))
        self.assertEqual((d["quarterly_results"]["revenue"][0]["period"], d["yearly_results"]["revenue"][0]["period"]), ("quarterly", "yearly"))
        self.assertEqual((d["coming_actions"][0]["last_day_to_buy"], d["past_actions"]), ("Mon 2026-12-28", []))
        asked = len(self.upstox.asked)
        self.run_tool("company", "RELIANCE")
        self.assertLessEqual(len(self.upstox.asked) - asked, 1)  # only the price
    def test_find(self):
        self.assertEqual(self.run_tool("find", "tata consultancy")["data"]["matches"][0]["symbol"], "TCS")

    def test_brief(self):
        d = self.run_tool("brief")
        self.assertEqual((d["as_of"], d["freshness"]), ("Thu 2026-12-24 15:59 IST", "AS_STATED"))
        self.assertEqual(d["next_weekdays"], ["Fri 2026-12-25", "Mon 2026-12-28", "Tue 2026-12-29", "Wed 2026-12-30", "Thu 2026-12-31"])
        self.assertEqual((d["data"]["breadth_fo_shares"]["counted"], d["data"]["largest_rises"][0]["symbol"]), (4, "BREAK"))
        level, k = index_level, live.INDEX_KEYS["NIFTY"]
        five = (level(k, NOW.date()) / level(k, date(2026, 12, 17)) - 1) * 100
        self.assertAlmostEqual(d["data"]["indices"][0]["change_5_sessions_pct"], five, 3)
        self.assertEqual({x["name"] for x in d["data"]["world"]}, set(market.WORLD))
        open_ = self.run_tool("brief", store=self.store(datetime(2026, 12, 24, 11, 0, tzinfo=calc.IST)))
        self.assertEqual(open_["freshness"], "LIVE")
        self.assertAlmostEqual(open_["data"]["indices"][0]["change_5_sessions_pct"], five, 3)
        past = self.run_tool("brief", "--date", "2026-12-23")
        self.assertEqual((past["as_of"], past["freshness"], past["data"]["breadth_fo_shares"]["counted"]), ("2026-12-23", "END_OF_DAY", 4))


class Live(Case):
    def test_a_fresh_trade_is_live_and_an_old_one_is_not(self):
        out = self.run_tool("live", "RELIANCE,NOPE", store=self.store(datetime(2026, 12, 24, 11, 0, tzinfo=calc.IST)))
        q = out["data"]["quotes"][0]
        self.assertEqual((out["freshness"], q["age_seconds"], q["best_offer"]), ("LIVE", 3, None))
        self.assertAlmostEqual(q["change_pct"], (price("RELIANCE", NOW.date()) / price("RELIANCE", previous(NOW.date())) - 1) * 100, 3)
        self.assertIn("NOPE", out["warnings"][0])
        # A weekday holiday at noon: the clock says open, the last trade says otherwise.
        shut = self.run_tool("live", "RELIANCE", store=self.store(datetime(2026, 12, 25, 12, 0, tzinfo=calc.IST)))
        self.assertEqual((shut["freshness"], shut["as_of"]), ("AS_STATED", "Thu 2026-12-24 15:59 IST"))
        self.assertIn("not trading now", shut["warnings"][0])
    def test_it_says_who_is_asking(self):
        """Upstox refuses Python's default program name."""
        with mock.patch.dict(os.environ, {"UPSTOX_TOKEN": "x" * 30}), mock.patch("urllib.request.OpenerDirector.open", side_effect=OSError) as sent, self.assertRaises(live.LiveError):
            live.get("/v2/news")
        self.assertEqual(sent.call_args[0][0].get_header("User-agent"), "vj-market")
    def test_option_prices_on_a_holiday_carry_the_last_sessions_time(self):
        out = self.run_tool("options", "NIFTY", "--rate", 6, store=self.store(datetime(2026, 12, 25, 12, 0, tzinfo=calc.IST)))
        self.assertEqual((out["freshness"], out["as_of"], out["data"]["days_left"]), ("AS_STATED", "Thu 2026-12-24 15:30 IST", 5))
        self.assertAlmostEqual(out["data"]["volatility"]["at_the_money_iv_pct"], 12, places=1)
    def test_it_can_only_read_prices(self):
        with mock.patch.dict(os.environ, {"UPSTOX_TOKEN": "x" * 30}), mock.patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("it asked")):
            for path in ("/v2/order/place", "/v2/user/profile", "/v2/portfolio/long-term-holdings", "/v2/market/../order/place", "/v2/news/x", "/v2/charges/brokerage", "/v3/historical-candle/NSE_EQ|X/minutes/1/2026-12-24/2026-12-24"):
                with self.assertRaises(ValueError, msg=path):
                    live.get(path)
        code = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "scripts").glob("*.py"))
        self.assertIsNone(re.search(r"/order|method=|data=|place_order|/portfolio|funds", code))

    def test_errors_do_not_show_the_token(self):
        secret = "SECRET" * 6
        error = urllib.error.HTTPError(f"https://x/?t={secret}", 401, secret, {}, io.BytesIO())
        s = self.store()
        s.get = live.get
        with mock.patch.dict(os.environ, {"UPSTOX_TOKEN": secret}), mock.patch("urllib.request.OpenerDirector.open", side_effect=error):
            out = self.run_tool("live", "RELIANCE", store=s)
        self.assertEqual(out["status"], "error")
        self.assertNotIn(secret, json.dumps(out))

    def test_the_token_is_only_taken_in_a_terminal(self):
        with mock.patch("sys.stdin", io.StringIO("x" * 40)):
            self.assertEqual(self.run_tool("connect")["status"], "error")
        with mock.patch("sys.stdin") as tty, mock.patch("getpass.getpass", return_value="t" * 40):
            tty.isatty.return_value = True
            self.assertEqual(self.run_tool("connect")["status"], "ok")
        if os.name != "nt":  # Windows keeps permissions another way
            self.assertEqual(live.token_file().stat().st_mode & 0o777, 0o600)


class Skills(unittest.TestCase):
    files = sorted((ROOT / "skills").glob("*/SKILL.md"))

    def test_nothing_is_downloaded_from_the_exchange(self):
        """NSE's terms do not allow automated downloads."""
        for p in (ROOT / "scripts").glob("*.py"):
            self.assertNotRegex(p.read_text(encoding="utf-8"), r"nseindia|nsearchives|bseindia", p.name)

    def test_every_command_in_a_skill_works(self):
        checked = 0
        for path in self.files:
            for text in re.findall(r"`vj-market ([^`]+)`", path.read_text(encoding="utf-8")):
                for word, value in (("COMMAND --help", "status"), ("SYMBOL,SYMBOL", "TCS"), ("YYYY-MM-DD", "2026-12-24"), (" R", " 5"), (" C ", " 1 "), (" E ", " 1 "), (" S ", " 2 "), (" P", " 1"), (" B ", " 1 "), (" N", " 1")):
                    text = re.sub(re.escape(word) + r"(?![A-Za-z])", value, text) if word[0] == " " else text.replace(word, value)
                if text in ("payoff", "scan", "risk SYMBOL", "size", "connect"):
                    continue
                with self.subTest(skill=path.parent.name, command=text), contextlib.redirect_stderr(io.StringIO()) as err:
                    try:
                        market.parser().parse_args(shlex.split(text))
                    except SystemExit:
                        self.fail(err.getvalue())
                checked += 1
        self.assertGreater(checked, 40)

    def test_form(self):
        rules = {p.read_text(encoding="utf-8").split("## Rules for every answer")[1] for p in self.files}
        self.assertEqual((len(self.files), len(rules)), (20, 1))
        for path in self.files:
            head = path.read_text(encoding="utf-8").split("---")[1]
            self.assertIn(f"name: {path.parent.name}\n", head)
            self.assertLess(len(re.search(r"description: (.+)", head).group(1)), 1000)


class Sizing(Case):
    def test_size_is_the_largest_that_fits_even_when_charges_exceed_the_stop(self):
        for segment, entry, stop, capital, pct in (("EQ_DELIVERY", 1229, 1227, 500000, 1), ("EQ_DELIVERY", 1000, 970, 300000, 1), ("EQ_INTRADAY", 100, 99.95, 100000, 0.5), ("EQ_INTRADAY", 1085, 1100, 500000, 1), ("EQ_DELIVERY", 50, 49.9, 1000000, 2)):
            d = self.run_tool("size", "TCS", "--segment", segment, "--capital", capital, "--entry", entry, "--stop", stop, "--risk-pct", pct)["data"]

            def loss(n):
                buy, sell = (entry, stop) if stop < entry else (stop, entry)
                return abs(entry - stop) * n + float(calc.round_trip(segment, buy, sell, n, NOW.date())["total"])
            self.assertGreater(d["quantity"], 0, segment)
            self.assertLessEqual(loss(d["quantity"]), capital * pct / 100)
            self.assertGreater(loss(d["quantity"] + 1), capital * pct / 100)


class OwnRecords(Case):
    def buy(self, *more, day="2026-12-21", price_=None):
        cost = price_ or price("SBIN", date.fromisoformat(day))
        return self.run_tool("trade-open", "SBIN", "--side", "buy", "--quantity", 100, "--price", cost, "--date", day, *more)

    def test_holdings_are_valued_and_weighted(self):
        self.run_tool("hold", "RELIANCE", "--quantity", 10, "--average", 900)
        self.run_tool("hold", "TCS", "--quantity", 5, "--average", 3000)
        out = self.run_tool("my")
        r, t = price("RELIANCE", NOW.date()), price("TCS", NOW.date())
        d = out["data"]
        self.assertAlmostEqual(d["total"]["value"], 10 * r + 5 * t, 1)
        self.assertAlmostEqual(d["total"]["profit"], 10 * r + 5 * t - 24000, 1)
        self.assertAlmostEqual(sum(h["share_of_total_pct"] for h in d["holdings"]), 100, 1)
        before = 10 * price("RELIANCE", previous(NOW.date())) + 5 * price("TCS", previous(NOW.date()))
        self.assertAlmostEqual(d["total"]["change_today"], 10 * r + 5 * t - before, 1)
        self.assertEqual(d["dividends_and_splits_ahead"][0]["symbol"], "RELIANCE")
        self.assertIn("last_day_to_buy", d["dividends_and_splits_ahead"][0])

    def test_a_holding_can_be_replaced_and_removed(self):
        self.run_tool("hold", "TCS", "--quantity", 5, "--average", 3000)
        out = self.run_tool("hold", "TCS", "--quantity", 8, "--average", 2900)
        self.assertEqual(out["data"]["before"], {"quantity": 5, "average": 3000})
        self.run_tool("hold", "TCS", "--remove")
        self.assertEqual(self.run_tool("my")["status"], "error")
        for bad in (("NIFTY", "--quantity", 1, "--average", 1), ("NOSUCH", "--quantity", 1, "--average", 1), ("TCS", "--quantity", 0, "--average", 1), ("TCS",)):
            self.assertEqual(self.run_tool("hold", *bad)["status"], "error", bad)

    def test_a_split_after_saving_is_pointed_out(self):
        early = datetime(2026, 12, 10, 20, 0, tzinfo=calc.IST)
        self.run_tool("hold", "SPLIT", "--quantity", 10, "--average", 2000, store=self.store(early))
        out = self.run_tool("my")
        self.assertTrue(any("may be out of date" in w and "2026-12-15" in w for w in out["warnings"]), out["warnings"])
        self.run_tool("hold", "SPLIT", "--quantity", 50, "--average", 400)
        self.assertFalse(any("out of date" in w for w in self.run_tool("my")["warnings"]))

    def test_an_average_far_from_the_price_is_questioned_every_time(self):
        self.assertIn("split", self.run_tool("hold", "TCS", "--quantity", 1, "--average", 90)["warnings"][0])
        self.assertTrue(any("do not present its profit" in w for w in self.run_tool("my")["warnings"]))
        found = self.run_tool("hold", "SPLIT", "--quantity", 1, "--average", 9000)["warnings"][0]
        self.assertIn("before a split", found)
        self.assertIn("2:10", found)

    def test_watchlist(self):
        self.assertEqual(self.run_tool("watch", "TCS,INFY")["data"]["watchlist"], ["INFY", "TCS"])
        self.assertEqual(self.run_tool("watch", "INFY", "--remove")["data"]["watchlist"], ["TCS"])
        self.assertAlmostEqual(self.run_tool("my")["data"]["watchlist"][0]["change_today_pct"], (price("TCS", NOW.date()) / price("TCS", previous(NOW.date())) - 1) * 100, 1)

    def test_a_trade_closed_at_once_costs_what_the_charges_command_says(self):
        self.buy("--stop", 500, "--why", "x")
        cost, out_at = price("SBIN", date(2026, 12, 21)), price("SBIN", date(2026, 12, 23))
        done = self.run_tool("trade-close", 1, "--price", out_at, "--date", "2026-12-23")["data"]["saved"]
        both = calc.round_trip("EQ_DELIVERY", cost, out_at, 100, date(2026, 12, 21), date(2026, 12, 23))
        self.assertAlmostEqual(done["charges"], float(both["total"]), 1)
        self.assertAlmostEqual(done["net"], (out_at - cost) * 100 - float(both["total"]), 1)
        self.assertEqual((done["open_quantity"], done["days_held"]), (0, 2))

    def test_part_exits_add_up(self):
        self.buy()
        at = price("SBIN", date(2026, 12, 23))
        self.assertEqual(self.run_tool("trade-close", 1, "--price", at, "--quantity", 40, "--date", "2026-12-23")["data"]["saved"]["open_quantity"], 60)
        self.assertEqual(self.run_tool("trade-close", 1, "--price", at, "--quantity", 61, "--date", "2026-12-23")["status"], "error")
        self.assertEqual(self.run_tool("trade-close", 1, "--price", at, "--date", "2026-12-23")["data"]["saved"]["open_quantity"], 0)
        self.assertEqual(self.run_tool("trade-close", 1, "--price", at)["status"], "error")

    def test_a_short_gains_when_the_price_falls(self):
        t = {"side": "SELL", "day": "2026-12-23", "segment": "FUT", "broker": "discount", "price": 100.0, "quantity": 50, "stop": 104.0}
        r = mine.result(t, [{"quantity": 50, "price": 106.0, "day": "2026-12-24"}])
        self.assertEqual((r["gross"], r["planned_loss"], r["lost_beyond_stop"]), (-300, 200, 100))
        self.assertEqual(mine.result(t, [{"quantity": 50, "price": 90.0, "day": "2026-12-24"}])["gross"], 500)

    def test_impossible_trades_are_refused_or_questioned(self):
        for more in (("--stop", 9999), ("--target", 1), ("--expiry", "2026-12-29"), ("--segment", "OPT")):
            self.assertEqual(self.buy(*more)["status"], "error", more)
        self.assertEqual(self.run_tool("trade-open", "SBIN", "--side", "sell", "--quantity", 1, "--price", 800)["status"], "error")
        self.assertEqual(self.buy(day="2026-12-28", price_=800)["status"], "error")
        self.assertEqual(self.run_tool("journal")["status"], "error")
        self.assertIn("does not fit that day", self.buy(price_=500)["message"])
        self.assertIn("weekend", self.buy(day="2026-12-20", price_=800)["message"])
        self.assertEqual(self.run_tool("journal")["status"], "error")
        self.assertEqual(self.buy("--sure", price_=500)["data"]["saved"]["price"], 500)
        self.assertIn("does not fit", self.run_tool("trade-close", 1, "--price", 5)["message"])

    def test_a_price_from_before_a_split_fits_the_day_it_was_paid(self):
        """History is adjusted, so a slip from before the split shows five times the stored price."""
        paid = price("SPLIT", date(2026, 12, 10)) * 5
        trade = ("trade-open", "SPLIT", "--side", "buy", "--quantity", 1, "--date", "2026-12-10", "--price")
        self.assertEqual(self.run_tool(*trade, paid)["status"], "ok")
        self.assertIn("does not fit that day", self.run_tool(*trade, paid * 2)["message"])

    def test_a_trade_made_during_the_session_can_be_checked(self):
        s = self.store(datetime(2026, 12, 24, 11, 0, tzinfo=calc.IST))
        self.assertIn("does not fit that day", self.run_tool("trade-open", "TCS", "--side", "buy", "--quantity", 1, "--price", 10, store=s)["message"])

    def test_option_trades_need_whole_lots_and_a_contract(self):
        def sell(n, *more):
            return self.run_tool("trade-open", "NIFTY", "--segment", "OPT", "--side", "sell", "--quantity", n, "--price", 60, "--stop", 90, *more)
        contract = ("--strike", 25500, "--type", "CE", "--expiry", "2026-12-29")
        self.assertEqual(sell(65)["status"], "error")
        self.assertIn("One lot of NIFTY is 65", sell(60, *contract)["message"])
        self.assertEqual(sell(65, *contract)["data"]["saved"]["what"], "NIFTY 25500 CE 2026-12-29")
        row = self.run_tool("my")["data"]["open_trades"][0]
        self.assertEqual(row["price"], 60)
        self.assertAlmostEqual(row["open_profit_before_charges"], (60 - row["latest_price"]) * 65, 0)

    def test_a_touched_stop_is_a_question_not_an_exit(self):
        low = price("SBIN", NOW.date()) * 0.995
        self.buy("--stop", round(low, 2), "--sure", price_=low + 5)
        out = self.run_tool("my")
        self.assertTrue(any("Ask the user whether they are out" in w for w in out["warnings"]), out["warnings"])
        self.assertEqual(out["data"]["open_trades"][0]["open_quantity"], 100)

    def test_a_void_trade_is_kept_but_not_counted(self):
        self.buy()
        self.run_tool("trade-void", 1, "--why", "typed twice")
        self.assertEqual(self.run_tool("journal")["status"], "error")
        with contextlib.closing(mine.open_file()) as db:
            self.assertEqual(db.execute("select count(*) from trades").fetchone()[0], 1)
        self.buy()
        self.assertEqual(self.run_tool("journal")["data"]["voided"], 1)

    def test_the_review_counts_habits(self):
        d = date(2026, 12, 23)
        cost = price("SBIN", date(2026, 12, 21))
        for n, (more, at) in enumerate((((), cost + 20), (("--stop", cost - 5, "--why", "dip", "--setup", "Dip"), cost - 9), (("--target", cost + 50), cost + 0.5)), 1):
            self.buy(*more)
            self.run_tool("trade-close", n, "--price", round(at, 2), "--date", d, "--lesson", f"lesson {n}", "--sure")
        out = self.run_tool("journal")
        d = out["data"]
        self.assertEqual((d["totals"]["trades"], d["totals"]["won"], d["totals"]["lost"]), (3, 1, 2))
        self.assertEqual(d["habits"]["trades_lost_only_because_of_charges"], 1)
        self.assertEqual((d["habits"]["trades_without_a_stop"], d["habits"]["exits_worse_than_the_stop"], d["habits"]["lost_beyond_stops"]), (2, 1, 400))
        self.assertEqual(set(d["by_setup"]), {"dip", "none given"})
        self.assertIn("too few to judge", out["warnings"][0])
        self.assertEqual(len(d["lessons"]), 3)

    def test_likely_range_matches_published_values(self):
        low, high = mine.likely_range(5, 10)  # Wilson interval for 5 of 10
        self.assertAlmostEqual(low, 23.66, 2)
        self.assertAlmostEqual(high, 76.34, 2)
        self.assertEqual(mine.likely_range(0, 1)[0], 0)

    @unittest.skipIf(os.name == "nt", "Windows has no owner-only file mode")
    def test_the_file_is_private_and_not_in_the_cache(self):
        self.run_tool("watch", "TCS")
        self.assertEqual((Path(self.dir.name) / "mine.db").stat().st_mode & 0o777, 0o600)
        self.assertNotIn("INDIAN_MARKETS_HOME", (ROOT / "scripts" / "mine.py").read_text())


class SkillSource(unittest.TestCase):
    def test_skill_files_match_the_script_that_writes_them(self):
        with tempfile.TemporaryDirectory() as d:
            subprocess.run([sys.executable, str(ROOT / "dev" / "build_skills.py"), d], check=True, stdout=subprocess.DEVNULL)
            made = {p.parent.name: p.read_text(encoding="utf-8") for p in Path(d).glob("*/SKILL.md")}
        kept = {p.parent.name: p.read_text(encoding="utf-8") for p in ROOT.glob("skills/*/SKILL.md")}
        self.assertEqual(made, kept)


if __name__ == "__main__":
    unittest.main()
