"""Is Upstox's data good enough to replace the NSE downloads? About 35 read-only requests, one pass, nothing saved.

Needs a saved token (`vj-market connect`) and the prices already stored by this tool to compare with.
Prints yes, no or look for each question in PLAN_V2.md. It never prints the token.
"""
import gzip
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import live  # noqa: E402
from store import Store  # noqa: E402

INSTRUMENTS = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
SHARES = "RELIANCE TCS INFY HDFCBANK ICICIBANK SBIN ITC LT BHARTIARTL MARUTI SUNPHARMA TATASTEEL ONGC NTPC WIPRO TITAN AXISBANK HINDUNILVR IOC BOSCHLTD".split()
SECTORS = ("Nifty Bank|Nifty Pvt Bank|Nifty PSU Bank|Nifty Fin Service|Nifty IT|Nifty Auto|Nifty Pharma|NIFTY HEALTHCARE|Nifty FMCG|Nifty Metal|"
           "Nifty Energy|NIFTY OIL AND GAS|Nifty Realty|Nifty Infra|Nifty Media|NIFTY CONSR DURBL").split("|")
ALLOWED = ("/v2/market/", "/v2/fundamentals/", "/v2/ipos", "/v2/news", "/v2/option/chain", "/v3/historical-candle/")


def read(path, **query):
    """(HTTP code, body). GET only, one host, a short list of paths, no redirects."""
    if not path.startswith(ALLOWED) or ".." in path:
        raise ValueError(f"{path} is not on the list")
    url = live.HOST + urllib.parse.quote(path, safe="/") + ("?" + urllib.parse.urlencode(query) if query else "")
    request = urllib.request.Request(url, headers={"Accept": "application/json", "Authorization": f"Bearer {live.token()}"})
    time.sleep(0.3)
    try:
        with urllib.request.build_opener(live._NoRedirect).open(request, timeout=20) as answer:
            return answer.status, json.loads(answer.read()).get("data")
    except urllib.error.HTTPError as e:
        return e.code, None
    except (OSError, ValueError) as e:
        return type(e).__name__, None


def compare(candles, stored):
    """Days in both, days whose close differs by more than 0.1%, and the price ratio on the oldest shared day."""
    theirs = {c[0][:10]: c[4] for c in candles or []}
    both = sorted(d for d in stored if d in theirs and stored[d])
    wrong = [d for d in both if abs(theirs[d] / stored[d] - 1) > 0.001]
    return len(both), wrong, round(stored[both[0]] / theirs[both[0]], 2) if both else None


def say(verdict, question, detail=""):
    print(f"{verdict:5} {question}{': ' + str(detail) if detail != '' else ''}")


def main():
    if not live.token():
        print("No token is saved. Run `vj-market connect` in your own terminal first.")
        return 1
    with urllib.request.urlopen(INSTRUMENTS, timeout=60) as answer:
        listed = json.loads(gzip.decompress(answer.read()))
    share = {x["trading_symbol"]: x for x in listed if x["segment"] == "NSE_EQ" and x["instrument_type"] == "EQ"}
    index = {x["instrument_key"] for x in listed if x["segment"] == "NSE_INDEX"}
    missing = [s for s in SECTORS if f"NSE_INDEX|{s}" not in index]
    say("no" if missing else "yes", "all 16 sector indices are listed", missing or "")

    store = Store()
    last, first = store.last_day("shares"), store.recent_days("shares", 250, store.last_day("shares"))[0]
    same = 0
    for s in SHARES:
        code, data = read(f"/v3/historical-candle/{share[s]['instrument_key']}/days/1/{last}/{first}")
        if code in (401, 403):
            say("no", "price history opens with this token", f"HTTP {code}")
            return 1
        stored = dict(store.db.execute("select d, c from shares where s = ? and d between ? and ?", (s, first, last)))
        n, wrong, ratio = compare((data or {}).get("candles"), stored)
        if s == "BOSCHLTD":
            say("yes" if ratio and abs(ratio - 20) < 0.2 and n > 200 else "look", "Bosch's past prices are adjusted for the split and go back a year", f"{n} of {len(stored)} days, stored price is {ratio} times theirs")
        elif n >= len(stored) - 2 and not wrong:
            same += 1
        else:
            say("look", f"{s} differs", f"HTTP {code}, {n} of {len(stored)} days, {len(wrong)} closes differ, first {wrong[:1]}")
    say("yes" if same == len(SHARES) - 1 else "look", "a year of closes matches our checked prices", f"{same} of {len(SHARES) - 1} shares")
    code, data = read(f"/v3/historical-candle/NSE_INDEX|Nifty IT/days/1/{last}/{first}")
    say("yes" if data and len(data.get("candles", [])) > 200 else "no", "a sector index has a year of history", f"HTTP {code}")

    isin, since = share["RELIANCE"]["isin"], (store.now.date() - timedelta(days=10)).isoformat()
    for name, path, query in (
        ("FII figures", "/v2/market/fii", {"data_type": "NSE_FO|INDEX_FUTURES,NSE_EQ|CASH", "interval": "1D", "from": since}),
        ("DII figures", "/v2/market/dii", {"data_type": "NSE_EQ|CASH", "interval": "1D", "from": since}),
        ("holidays", "/v2/market/holidays", {}), ("open IPOs", "/v2/ipos", {}),
        ("dividends and splits", f"/v2/fundamentals/{isin}/corporate-actions", {}), ("ratios", f"/v2/fundamentals/{isin}/key-ratios", {}),
        ("shareholding", f"/v2/fundamentals/{isin}/share-holdings", {}), ("results", f"/v2/fundamentals/{isin}/income-statement", {}),
        ("company news", "/v2/news", {"category": "instrument_keys", "instrument_keys": share["RELIANCE"]["instrument_key"]}),
    ):
        code, data = read(path, **query)
        say("yes" if code == 200 and data else "look" if code == 200 else "no", f"{name} open with this token", f"HTTP {code}" + ("" if data else ", empty"))

    code, data = read("/v2/option/chain", instrument_key="NSE_INDEX|Nifty 50", expiry_date="current_month")
    priced = sum(1 for r in data or [] for side in ("call_options", "put_options") if (r.get(side) or {}).get("market_data", {}).get("oi"))
    say("yes" if priced > 50 else "no", f"the Nifty option chain answers now ({store.now:%a %H:%M})", f"HTTP {code}, {priced} contracts with open interest")
    return 0


if __name__ == "__main__":
    sys.exit(main())
