# Indian market skills for Claude

Eighteen skills that let Claude answer questions about Indian markets with real numbers: shares, options, futures, sectors, FII and DII positions, filings, news, position size, risk and charges.

The numbers come from NSE's official daily files, which your own computer downloads, and are worked out by a small Python tool in this repo. Claude reads the results and explains them. There is no server, database, account or API key to set up.

## Install

You need [Claude Code](https://claude.com/claude-code) (the terminal, or the Code tab of the desktop app) and Python 3.9 or later. In Claude Code, type:

```
/plugin marketplace add vijayy-exe/indian-market-skills
/plugin install vj@indian-markets
```

Then ask a question in plain words, or call a skill by name:

```
/vj:market
/vj:stock Reliance
/vj:strategy iron condor on Nifty
```

The first time a skill runs, Claude asks whether it may use the skill and the `vj-market` command. Choose the option to always allow it. It only downloads public files and does sums.

## The skills

| Skill | Ask it |
|---|---|
| `/vj:ask` | Anything about Indian markets. It picks the right data. |
| `/vj:market` | How is the market, and why did it move? |
| `/vj:live` | What is the price now? |
| `/vj:stock` | How is this share looking? Trend, levels, delivery, surveillance. |
| `/vj:company` | Is the business doing well? Results, valuation, peers. |
| `/vj:scan` | Which shares are breaking out? |
| `/vj:backtest` | Has that pattern worked? |
| `/vj:sectors` | Which sectors lead and lag? |
| `/vj:options` | What does the option chain show? IV, Greeks, open interest. |
| `/vj:strategy` | What can this options position make and lose? |
| `/vj:futures` | Premium, open interest build-up, lot size. |
| `/vj:flows` | What are FIIs and DIIs doing? Bulk deals, F&O ban. |
| `/vj:news` | What is the news on this company? |
| `/vj:events` | Results, dividends, expiries, RBI dates, holidays. |
| `/vj:size` | How many shares or lots for the risk I want to take? |
| `/vj:risk` | What could go wrong with this trade? |
| `/vj:costs` | What do I pay in charges, and what is left? |
| `/vj:setup` | Check the install, download history, connect live prices. |

## How fresh the data is

| Data | Updated |
|---|---|
| Prices, options, futures, delivery, positions, deals | After each session, in the evening |
| Exchange filings, SEBI, RBI, headlines | Within minutes of publication |
| Repo rate, Treasury bill and bond yields, the rupee | Daily, from the RBI |
| Results, valuation, FII and DII cash figures, IPOs, holidays | Claude searches the web and cites the page |
| Live prices and option chains | Only if you connect an Upstox account, which is optional: `/vj:setup live` |

Every answer says the date of its prices. Without a broker, prices are closing prices and are described that way.

The first question about a share takes about five minutes while a year of history downloads, because the tool asks NSE for one file a second. After that, answers take seconds. A year of history is about 100 MB, in `~/.cache/indian-markets`.

## What it will not do

- Place orders. It has no code for it, and the live price connection can only read prices.
- Tell you to buy or sell, or predict prices.
- Fill a gap with a guess. If data is missing, it says so.

It also does not cover intraday history, margins, or price history for shares listed only on BSE.

## Good to know

- Brokerage follows a typical discount broker, and charge rates were checked on broker pages in November 2026. Your contract note is the final word. The rates are in [`scripts/rates.json`](scripts/rates.json).
- Large splits are found from the price and adjusted for, with a note. Dividends and small bonus issues are not.
- NSE's files are for your own use and must not be passed on. Each user downloads their own copy, and this repo contains no market data.
- These skills run in Claude Code. The regular chat at claude.ai cannot run the tool.

For research and learning. This is not investment advice, and the author is not a SEBI-registered adviser.

## For developers

```
python3 -m unittest discover tests
claude plugin validate --strict .
```

`scripts/calc.py` has the calculations, `scripts/store.py` the downloads, `scripts/market.py` the commands and `scripts/live.py` the optional live prices. The tests use made-up prices and no network.

## Licence

[MIT](LICENSE). It covers the code and skills in this repo, not the market data they download, which stays under its publishers' own terms.
