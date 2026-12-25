"""Run with: python3 -m unittest discover tests. Uses made-up prices and never touches the network."""
import contextlib
import io
import json
import math
import os
import re
import shlex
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
from store import MEMBERS, NotFound, Store, Unavailable  # noqa: E402

NOW = datetime(2026, 12, 24, 20, 0, tzinfo=calc.IST)
HOLIDAYS = {date(2026, 12, 9), date(2026, 11, 11)}
COPIED = {date(2026, 12, 9): date(2026, 12, 8)}  # the exchange serves the day before under a holiday's name
SPECIAL = {date(2026, 11, 8)}  # a Sunday session
SPLIT_DAY = date(2026, 12, 15)


def trading(d):
    return d in SPECIAL or (d.weekday() < 5 and d not in HOLIDAYS)


def previous(d):
    d -= timedelta(days=1)
    while not trading(d):
        d -= timedelta(days=1)
    return d


def price(symbol, d):
    n = (d - date(2025, 1, 1)).days
    p = {"RELIANCE": 1000, "TCS": 3000, "INFY": 1500, "ITC": 400, "SBIN": 800, "SPLIT": 2000, "BREAK": 100}[symbol] * (1 + 0.02 * math.sin(n / 5))
    if symbol == "SPLIT" and d >= SPLIT_DAY:
        p /= 5
    if symbol == "BREAK" and d == NOW.date():
        p = 120
    return round(p, 2)


class Exchange:
    """Answers like the exchange's file server."""

    def __init__(self):
        self.asked = []
        self.rbi = False

    def __call__(self, url):
        self.asked.append(url)
        if "sec_bhavdata_full" in url:
            d = datetime.strptime(url[-12:-4], "%d%m%Y").date()
            d = COPIED.get(d, d)
            if not trading(d):
                raise NotFound(url)
            out = ["SYMBOL, SERIES, DATE1, PREV_CLOSE, OPEN_PRICE, HIGH_PRICE, LOW_PRICE, LAST_PRICE, CLOSE_PRICE, AVG_PRICE, TTL_TRD_QNTY, TURNOVER_LACS, NO_OF_TRADES, DELIV_QTY, DELIV_PER"]
            for s in ("RELIANCE", "TCS", "INFY", "ITC", "SBIN", "SPLIT", "BREAK"):
                c, p = price(s, d), price(s, previous(d))
                v = 900000 if s == "BREAK" and d == NOW.date() else 100000 + d.day * 100
                o = c if s == "SPLIT" else p
                out.append(f"{s}, EQ, {d:%d-%b-%Y}, {p}, {o}, {max(o, c) * 1.01:.2f}, {min(o, c) * 0.99:.2f}, {c}, {c}, {c}, {v}, {c * v / 1e5:.2f}, 10, {v // 2}, 50.00")
            return "\n".join(out).encode()
        if "ind_close_all" in url:
            d = datetime.strptime(url[-12:-4], "%d%m%Y").date()
            if not trading(d):
                raise NotFound(url)
            head = "Index Name,Index Date,Open Index Value,High Index Value,Low Index Value,Closing Index Value,Points Change,Change(%),Volume,Turnover (Rs. Cr.),P/E,P/B,Div Yield"
            n, m = (d - date(2026, 1, 1)).days, (previous(d) - date(2026, 1, 1)).days
            return "\n".join([head] + [f"{name},{d:%d-%m-%Y},1,1,1,{1000 + k * n},{k * (n - m)},{k * (n - m) / 10:.2f},1,1,20,3,1" for name, k in (("Nifty 50", 1), ("Nifty IT", 2), ("Nifty Bank", 0.5))]).encode()
        if "BhavCopy_NSE_FO" in url:
            d = datetime.strptime(re.search(r"_(\d{8})_F", url).group(1), "%Y%m%d").date()
            if not trading(d):
                raise NotFound(url)
            out = ["TradDt,TckrSymb,XpryDt,StrkPric,OptnTp,ClsPric,PrvsClsgPric,SttlmPric,UndrlygPric,OpnIntrst,ChngInOpnIntrst,TtlTradgVol,NewBrdLotQty"]
            out += [f"{d},RELIANCE,2026-12-29,{k},{cp},{c},1,0,1000,500,0,50,500" for k, cp, c in ((950, "PE", 10), (1050, "CE", 12))]
            for x in (NOW.date(), date(2026, 12, 29), date(2027, 1, 5)):
                t = calc.years_left(d, x)
                out.append(f"{d},NIFTY,{x},-1,XX,25050,25000,25050,25000,6500,650,100,65")
                for k in range(24000, 26001, 250):
                    for cp in ("CE", "PE"):
                        c = calc.black76(cp == "CE", 25050, k, t, math.log(1.06), 0.12)
                        out.append(f"{d},NIFTY,{x},{k},{cp},{c:.4f},1,0,25000,{k},10,{0 if k == 24000 else 500},65")
            return "\n".join(out).encode()
        if "EQUITY_L" in url:
            return b"SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, PAID UP VALUE, MARKET LOT, ISIN NUMBER, FACE VALUE\nRELIANCE,Reliance Industries Limited,EQ,x,1,1,INE002A01018,10\nTCS,Tata Consultancy Services Limited,EQ,x,1,1,INE467B01029,1\n"
        if any(f in url for f in MEMBERS.values()):
            return b"Company Name,Industry,Symbol,Series,ISIN Code\n" + b"".join(b"%s Ltd.,Things,%s,EQ,X\n" % (s, s) for s in (b"RELIANCE", b"TCS", b"SPLIT", b"BREAK"))
        if "fo_secban" in url:
            return b"Securities in Ban For Trade Date 28-DEC-2026:\n1,SAIL\n2,TCS\n"
        if "sec_list" in url:
            return b'Symbol,Series,Security Name,Band,Remarks\nRELIANCE,EQ,X,No Band,"-"\nTCS,EQ,X,5,"-"\n'
        if "REG1_IND" in url:
            asm = "Long_Term_Additional_Surveillance_Measure (Long Term ASM)"
            return f"Symbol,GSM,{asm},ESM\nRELIANCE,100,100,100\nTCS,100,2,100\n".encode()
        if "52_wk" in url:
            return b'"Disclaimer - adjusted"\n"Effective for 24-Dec-2026"\n"SYMBOL","SERIES","Adjusted_52_Week_High","52_Week_High_Date","Adjusted_52_Week_Low","52_Week_Low_DT"\n"RELIANCE","EQ","   1611.80","05-JAN-2026","1152.20","01-JUN-2026"\n'
        if "participant_oi" in url:
            head = "Client Type,Future Index Long,Future Index Short,Future Stock Long,Future Stock Short       ,Option Index Call Long,Option Index Put Long,Option Index Call Short,Option Index Put Short"
            return ('""Participant wise Open Interest""\n' + head + "\nFII,25,75,10,5,1,2,3,4\nDII,60,40,1,1,1,1,1,1\n").encode()
        if url.endswith("bulk.csv") or url.endswith("block.csv"):
            return b"Date,Symbol,Security Name,Client Name,Buy/Sell,Quantity Traded,Trade Price / Wght. Avg. Price\n24-DEC-2026,TCS,Tata,A FUND,BUY,100000,3000.00\n24-DEC-2026,ITC,Itc,B FUND,SELL,1000,400.00\n"
        if "Corporate_action" in url:
            return b"<rss><channel><item><title>Reliance Industries Limited - Ex-Date: 29-Dec-2026</title><link>https://x</link><description>SERIES:EQ |PURPOSE:DIVIDEND |BOOK CLOSURE START DATE:-</description><pubDate>24-Dec-2026 06:12:19</pubDate></item></channel></rss>"
        if "/RSS/" in url:
            return b"<rss><channel></channel></rss>"
        if "economictimes" in url:
            return b"<rss><channel><item><title>Reliance &amp;amp; rivals</title><link>https://e/1</link><description>&lt;b&gt;Up&lt;/b&gt;</description><pubDate>Thu, 24 Dec 2026 12:00:00 GMT</pubDate></item><item><title>Old</title><link>https://e/2</link><pubDate>Thu, 03 Dec 2026 12:00:00 GMT</pubDate></item></channel></rss>"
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
        self.exchange = Exchange()

    def store(self, now=NOW, **options):
        s = Store(self.dir.name, get=self.exchange, pause=0, now=now, **options)
        self.addCleanup(s.db.close)
        return s

    def run_tool(self, *argv, store=None):
        text = io.StringIO()
        with contextlib.redirect_stdout(text):
            market.main([str(x) for x in argv], store or self.store())
        return json.loads(text.getvalue())


class Downloads(Case):
    def test_a_copied_file_on_a_holiday_is_not_a_session(self):
        s = self.store()
        s.load("shares", 20)
        days = s.recent_days("shares", 99, "2026-12-24")
        self.assertNotIn("2026-12-09", days)
        self.assertIn("2026-12-08", days)

    def test_a_weekend_session_is_found_from_the_next_previous_close(self):
        s = self.store()
        s.load("shares", 45)
        self.assertIn("2026-11-08", s.recent_days("shares", 99, "2026-12-24"))

    def test_nothing_is_fetched_twice(self):
        self.store().load("shares", 10)
        asked = len(self.exchange.asked)
        self.store().load("shares", 10)
        self.assertEqual(len(self.exchange.asked), asked)

    def test_a_file_not_yet_published_is_asked_for_again_later(self):
        early = datetime(2026, 12, 9, 19, 0, tzinfo=calc.IST)
        self.store(early).load("shares", 3)
        found = self.store(early).db.execute("select count(*) from days where d = '2026-12-09'").fetchone()[0]
        self.assertEqual(found, 0)

    def test_todays_file_is_not_expected_before_evening(self):
        self.assertEqual(self.store(datetime(2026, 12, 24, 11, 0, tzinfo=calc.IST)).newest(), date(2026, 12, 23))

    def test_running_out_of_time_says_partial_and_continues(self):
        out = self.run_tool("stock", "RELIANCE", store=self.store(budget=-1))
        self.assertEqual(out["status"], "error")
        s = self.store()
        s.load("shares", 30)
        s.deadline = 0
        out = self.run_tool("stock", "RELIANCE", "--sessions", 60, store=s)
        self.assertEqual(out["status"], "partial")
        self.assertIn("same command again", out["next"])
        self.assertEqual(self.run_tool("stock", "RELIANCE", "--sessions", 60)["status"], "ok")

    def test_an_unreachable_exchange_is_an_error_not_a_guess(self):
        def down(url):
            raise Unavailable("no network")
        self.exchange = down
        out = self.run_tool("stock", "RELIANCE")
        self.assertEqual((out["status"], "data" in out), ("error", False))

    def test_a_changed_file_format_is_refused(self):
        self.exchange = lambda url: b"A,B\n1,2\n"
        with self.assertRaises(Unavailable):
            self.store().load("shares", 1)

    def test_only_a_few_derivative_days_are_kept(self):
        s = self.store()
        for back in range(8):
            s.load("fo", 1, NOW.date() - timedelta(days=back))
        self.assertLessEqual(s.db.execute("select count(distinct d) from fo").fetchone()[0], 5)

    def test_old_data_is_called_stale(self):
        s = self.store(datetime(2026, 12, 24, 20, 0, tzinfo=calc.IST))
        s.load("shares", 30)
        later = self.store(datetime(2027, 1, 20, 20, 0, tzinfo=calc.IST), budget=-1)
        out = self.run_tool("stock", "RELIANCE", "--sessions", 5, store=later)
        self.assertEqual(out["freshness"], "STALE")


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
        self.assertEqual(d["delivery"]["latest_pct"], 50)
        self.assertEqual(d["exchange_flags"]["year"]["high"], 1611.8)
        self.assertEqual(d["exchange_flags"]["surveillance"], [])
        self.assertEqual(len(d["recent_bars"]), 3)

    def test_surveillance_and_ban_are_reported(self):
        flags = self.run_tool("stock", "TCS", "--sessions", 30)["data"]["exchange_flags"]
        self.assertEqual(flags["surveillance"], ["long-term additional surveillance (ASM), stage 2"])
        self.assertEqual((flags["price_band"], flags["fo_ban"]["banned"]), ("5%", True))

    def test_an_earlier_date_sees_nothing_later(self):
        out = self.run_tool("stock", "BREAK", "--sessions", 40, "--date", "2026-12-23")
        self.assertEqual(out["as_of"], "2026-12-23")
        self.assertLess(out["data"]["high_low_in_period"]["high"], 110)

    def test_a_split_is_adjusted_and_reported(self):
        out = self.run_tool("stock", "SPLIT", "--sessions", 60)
        self.assertLess(out["data"]["high_low_in_period"]["high"], 430)
        self.assertIn("1 share into 5", " ".join(out["warnings"]))
        self.assertAlmostEqual(self.run_tool("stock", "SPLIT", "--sessions", 60)["data"]["delivery"]["average_20d_pct"], 50)

    def test_unknown_share(self):
        out = self.run_tool("stock", "NOPE", "--sessions", 5)
        self.assertEqual(out["status"], "error")
        self.assertIn("find", out["message"])

    def test_scan_finds_the_breakout_and_only_it(self):
        out = self.run_tool("scan", "--universe", "nifty50", "--setups", "breakout")
        self.assertEqual([m["symbol"] for m in out["data"]["matches"]], ["BREAK"])
        self.assertEqual(out["data"]["checked"], 4)

    def test_sector_strength(self):
        d = self.run_tool("sectors", "--lookback", 10, "--momentum", 5)["data"]["sectors"]
        self.assertEqual([r["sector"] for r in d], ["Nifty IT", "Nifty Bank"])
        self.assertGreater(d[0]["strength_vs_nifty50"], 1)

    def test_options_recover_the_volatility_they_were_priced_with(self):
        out = self.run_tool("options", "nifty", "--rate", 6)
        d = out["data"]
        self.assertEqual(d["expiry"], "2026-12-29")  # not the contract that expired at today's close
        self.assertAlmostEqual(d["volatility"]["at_the_money_iv_pct"], 12, places=1)
        self.assertEqual((d["expiry_kind"], self.run_tool("options", "nifty", "--expiry", "2026-12-24")["status"]), ("monthly", "error"))
        self.assertEqual(d["expiry_weekday"], "Tuesday")
        self.assertAlmostEqual(d["volatility"]["forward"], 25050, delta=0.5)
        self.assertEqual(d["volatility"]["contracts_by_status"]["NOT_TRADED"], 2)
        self.assertNotIn("volatility", self.run_tool("options", "nifty")["data"])

    def test_the_rbi_rate_is_used_when_none_is_given(self):
        self.exchange.rbi = True
        v = self.run_tool("options", "nifty")["data"]["volatility"]
        self.assertEqual((v["interest_rate_pct"], v["interest_rate_from"]), (6.1077, "RBI, 91-day Treasury bill, as on December 23, 2026"))
        self.assertEqual(self.run_tool("options", "nifty", "--rate", 5)["data"]["volatility"]["interest_rate_from"], "given")
        d = self.run_tool("rates")["data"]
        self.assertEqual((d["repo_rate_pct"], d["rupees_per_us_dollar"], d["government_bonds"][0]["yield_pct"]), (6, 92.83, 7.2472))
        self.assertIsNone(self.run_tool("futures", "nifty", "--date", "2026-10-01")["data"]["interest_rate_pct"])

    def test_futures(self):
        d = self.run_tool("futures", "NIFTY", "--rate", 6)["data"]["contracts"]
        self.assertEqual((d[1]["basis"], d[1]["price_and_oi"]), (50, "long build-up"))

    def test_rolling_to_the_next_month_is_not_build_up(self):
        s = self.store()
        s.load("fo", 1)
        s.db.execute("update fo set doi = -5000 where cp = '' and x = '2026-12-29'")
        d = self.run_tool("futures", "NIFTY", "--rate", 6, store=s)["data"]
        self.assertEqual((d["contracts"][2]["price_and_oi"], d["all_expiries_together"]["price_and_oi"]), ("long build-up", "short covering"))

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
        d = self.run_tool("calendar", "--days", 4)["data"]
        got = {x["day"]: x["events"] for x in d["days"]}
        self.assertEqual(list(got), ["Thu 2026-12-24", "Fri 2026-12-25", "Mon 2026-12-28", "Tue 2026-12-29"])
        self.assertEqual(got["Mon 2026-12-28"], ["Last day to buy Reliance Industries Limited for: DIVIDEND"])
        self.assertIn("NIFTY (monthly)", got["Tue 2026-12-29"][0])
        self.assertEqual(got["Tue 2026-12-29"][1], "Ex-date: Reliance Industries Limited, DIVIDEND")

    def test_newer_indices_are_not_counted_as_shares(self):
        s = self.store()
        s.load("fo", 1)
        for name in ("NIFTYNXT50", "NIFTYFPI"):
            s.db.execute("insert into fo select ?, d, x, k, cp, c, p, settle, spot, oi, doi, v, lot from fo where s = 'NIFTY'", (name,))
        event = self.run_tool("calendar", "--days", 4, store=s)["data"]["days"][3]["events"][0]
        self.assertIn("NIFTYFPI (monthly), NIFTYNXT50 (monthly)", event)
        self.assertIn(" 1 shares", event)

    def test_the_upstox_check_compares_prices_and_stays_on_its_list(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "dev"))
        import upstox_check
        candles = [["2026-12-24T00:00:00+05:30", 0, 0, 0, 100.0, 1, 0], ["2026-12-23T00:00:00+05:30", 0, 0, 0, 5.0, 1, 0]]
        self.assertEqual(upstox_check.compare(candles, {"2026-12-23": 100.0, "2026-12-24": 100.0, "2026-12-22": 9.0}), (2, ["2026-12-23"], 20.0))
        self.assertEqual(upstox_check.compare([], {"2026-12-23": 1.0}), (0, [], None))
        for path in ("/v2/order/place", "/v2/user/profile", "/v2/market/../order/place"):
            with self.assertRaises(ValueError):
                upstox_check.read(path)

    def test_old_and_repeated_filings_are_left_out(self):
        one = "<item><title>{}</title><link>https://x/IT_1_2_{}044642_WEB.xml</link><description>TYPE:Equity</description></item>"
        feed = "<rss><channel>" + one.format("New Ltd", "20122026") * 2 + one.format("Old Ltd", "02052026") + "</channel></rss>"
        s = self.store()
        get = s.get
        s.get = lambda url: feed.encode() if "Insider_Trading" in url else get(url)
        out = self.run_tool("filings", "--kind", "insider_trading", store=s)
        self.assertEqual([(x["company"], x["published_ist"]) for x in out["data"]["items"]], [("New Ltd", "2026-12-20")])
        self.assertIn("1 insider_trading", out["warnings"][0])

    def test_a_feed_with_entities_is_refused(self):
        s = self.store()
        s.get = lambda url: b'<!DOCTYPE x [<!ENTITY a "b">]><rss/>'
        with self.assertRaises(market.Unavailable):
            market.feed(s, "https://x/feed")

    def test_the_last_day_to_buy_before_an_ex_date(self):
        today = date(2026, 12, 26)
        tuesday, monday = market.ex_date("29-Dec-2026", today), market.ex_date("04-Jan-2027", today)
        self.assertEqual((tuesday["ex_date"], tuesday["last_day_to_buy"][:14]), ("Tue 2026-12-29", "Mon 2026-12-28"))
        self.assertEqual(monday["last_day_to_buy"][:14], "Fri 2027-01-01")
        self.assertTrue(market.ex_date("24-Dec-2026", today)["already_passed"])
        self.assertEqual(market.ex_date("soon", today), {"ex_date": "soon"})

    def test_shares_already_held_can_be_hedged(self):
        legs = ["--leg", "hold 500 shares @ 990", "--leg", "buy 1 950 PE", "--leg", "sell 1 1050 CE"]
        d = self.run_tool("payoff", "RELIANCE", *legs)["data"]
        self.assertEqual((d["most_you_can_lose"], d["most_you_can_make"]), ((990 - 950 - 2) * 500, (1050 - 990 + 2) * 500))
        self.assertEqual(self.run_tool("payoff", "NIFTY", "--leg", "hold 5 shares")["status"], "error")

    def test_the_years_range_includes_the_latest_session(self):
        flags = market.flags_for(self.store(), "RELIANCE", "2026-12-24", {"h": 1700, "l": 1160})
        self.assertEqual((flags["year"]["high"], flags["year"]["high_on"], flags["year"]["low"]), (1700, "24-DEC-2026", 1152.2))

    def test_size_never_risks_more_than_asked(self):
        for capital, entry, stop, segment in ((200000, 1230, 1200, "EQ_DELIVERY"), (50000, 100, 99, "EQ_INTRADAY"), (900000, 100, 102, "EQ_INTRADAY"), (900000, 25000, 24900, "FUT")):
            d = self.run_tool("size", "NIFTY", "--capital", capital, "--entry", entry, "--stop", stop, "--risk-pct", 1, "--segment", segment)["data"]
            self.assertGreater(d["quantity"], 0)
            self.assertLessEqual(d["loss_at_stop"], capital * 0.01 + 0.01)
        self.assertEqual(d["quantity"] % 65, 0)

    def test_size_refuses_nonsense(self):
        base = ["size", "RELIANCE", "--capital", 100000]
        for rest in (["--entry", 100, "--stop", 100, "--risk-pct", 1], ["--entry", 100, "--stop", 90, "--risk-pct", 50], ["--entry", 100, "--stop", 110, "--risk-pct", 1], ["--entry", 100, "--stop", 90, "--risk-pct", 1, "--target", 95]):
            self.assertEqual(self.run_tool(*base, *rest)["status"], "error")

    def test_risk(self):
        p = price("RELIANCE", NOW.date())
        d = self.run_tool("risk", "RELIANCE", "--capital", 200000, "--entry", p, "--stop", p - 40, "--target", p + 100, "--risk-pct", 1)["data"]
        by = {c["check"]: c["result"] for c in d["checks"]}
        self.assertEqual(by["ex-date or board meeting in NSE's feed"], "WARNING")
        self.assertEqual(by["exchange surveillance flags"], "PASS")
        d = self.run_tool("risk", "RELIANCE", "--capital", 200000, "--entry", p * 1.5, "--stop", p, "--risk-pct", 5)["data"]
        self.assertEqual(d["verdict"], "BLOCK")

    def test_backtest_enters_after_the_match(self):
        out = self.run_tool("backtest", "breakout", "--universe", "BREAK", "--hold", 1, "--sessions", 90)
        self.assertEqual(out["data"]["after_a_match"], {})  # the only match is on the last day, with no later price
        self.assertIn("too few", out["warnings"][0])

    def test_flows(self):
        d = self.run_tool("flows")["data"]
        self.assertEqual((d["positions"][0]["who"], d["positions"][0]["index_futures_long_share_pct"]), ("FII", 25))
        self.assertEqual(market.position(-100, -5)["in_words"], "net short, more than the session before")
        self.assertEqual(market.position(-100, 5)["in_words"], "net short, less than the session before")
        self.assertEqual(market.position(100, 5)["in_words"], "net long, more than the session before")
        self.assertEqual(d["bulk_deals"]["largest"][0]["value_crore"], 30)
        self.assertEqual(d["fo_ban"]["symbols"], ["SAIL", "TCS"])

    def test_filings_and_news(self):
        d = self.run_tool("filings", "--symbol", "RELIANCE")["data"]["items"]
        self.assertEqual((d[0]["ex_date"], d[0]["detail"]), ("Tue 2026-12-29", "SERIES:EQ | PURPOSE:DIVIDEND"))
        out = self.run_tool("news", "--about", "reliance")
        self.assertEqual([x["title"] for x in out["data"]["items"]], ["Reliance & rivals"])
        self.assertIn("mint could not be read", out["warnings"][0])

    def test_find(self):
        self.assertEqual(self.run_tool("find", "tata consultancy")["data"]["matches"][0]["symbol"], "TCS")

    def test_brief(self):
        d = self.run_tool("brief")
        self.assertEqual(d["as_of"], "2026-12-24")
        self.assertEqual(d["next_weekdays"], ["Fri 2026-12-25", "Mon 2026-12-28", "Tue 2026-12-29", "Wed 2026-12-30", "Thu 2026-12-31"])
        self.assertEqual(d["data"]["breadth_nifty500"]["counted"], 4)


class Live(Case):
    def test_without_a_broker_it_gives_the_last_close_and_says_so(self):
        out = self.run_tool("live", "RELIANCE")
        self.assertEqual((out["freshness"], out["data"]["live"]), ("END_OF_DAY", False))
        self.assertIn("not live", out["warnings"][0])

    def quote(self, now, age):
        at = int((now - timedelta(seconds=age)).timestamp() * 1000)
        answer = {"NSE_EQ:RELIANCE": {"instrument_token": "NSE_EQ|INE002A01018", "last_price": 1010.0, "net_change": 10.0, "last_trade_time": str(at), "ohlc": {}, "depth": {"buy": [{"price": 1009.9}], "sell": [{"price": 0}]}}}
        with mock.patch.dict(os.environ, {"UPSTOX_TOKEN": "x" * 30}), mock.patch.object(live, "get", return_value=answer):
            return self.run_tool("live", "RELIANCE", store=self.store(now))

    def test_a_fresh_trade_is_live_and_an_old_one_is_not(self):
        now = datetime(2026, 12, 24, 11, 0, tzinfo=calc.IST)
        out = self.quote(now, 5)
        self.assertEqual((out["freshness"], out["data"]["quotes"][0]["change_pct"], out["data"]["quotes"][0]["best_offer"]), ("LIVE", 1.0, None))
        self.assertEqual(self.quote(now, 600)["freshness"], "AS_STATED")

    def test_live_option_chain(self):
        now = datetime(2026, 12, 24, 11, 0, tzinfo=calc.IST)
        t = calc.years_left(now.date(), date(2026, 12, 29), now)

        def side(cp, k):
            c = calc.black76(cp == "CE", 25050, k, t, math.log(1.06), 0.14)
            return {"market_data": {"ltp": 1, "bid_price": c - 0.05, "ask_price": c + 0.05, "volume": 65000, "oi": 100, "prev_oi": 40}}
        chain = [{"strike_price": k, "underlying_spot_price": 25000, "call_options": side("CE", k), "put_options": side("PE", k)} for k in range(24500, 25751, 250)]
        with mock.patch.object(live, "get", return_value=chain):
            out = self.run_tool("options", "NIFTY", "--live", "--expiry", "2026-12-29", "--rate", 6, store=self.store(now))
        self.assertEqual(out["freshness"], "LIVE")
        self.assertAlmostEqual(out["data"]["volatility"]["at_the_money_iv_pct"], 14, places=1)
        self.assertEqual(out["data"]["chain"][0]["call"]["oi_change"], 60)

    def test_it_can_only_read_prices(self):
        self.assertEqual(set(live.PATHS.values()), {"/v2/market-quote/quotes", "/v2/option/chain", "/v2/option/contract"})
        code = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "scripts").glob("*.py"))
        self.assertIsNone(re.search(r"/order|method=|data=|place_order|portfolio|funds", code))

    def test_errors_do_not_show_the_token(self):
        secret = "SECRET" * 6
        error = urllib.error.HTTPError(f"https://x/?t={secret}", 401, secret, {}, io.BytesIO())
        with mock.patch.dict(os.environ, {"UPSTOX_TOKEN": secret}), mock.patch("urllib.request.OpenerDirector.open", side_effect=error):
            out = self.run_tool("live", "RELIANCE")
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
        self.assertEqual((len(self.files), len(rules)), (18, 1))
        for path in self.files:
            head = path.read_text(encoding="utf-8").split("---")[1]
            self.assertIn(f"name: {path.parent.name}\n", head)
            self.assertLess(len(re.search(r"description: (.+)", head).group(1)), 1000)


if __name__ == "__main__":
    unittest.main()
