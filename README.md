<p align="center"><img src="assets/banner.svg" alt="Indian market skills for Claude" width="100%"></p>

<p align="center">
  <a href="https://github.com/vijayy-exe/indian-market-skills/actions/workflows/checks.yml"><img src="https://github.com/vijayy-exe/indian-market-skills/actions/workflows/checks.yml/badge.svg" alt="Checks"></a>
  <img src="https://img.shields.io/badge/python-3.9%2B-12192B" alt="Python 3.9 or later">
  <img src="https://img.shields.io/badge/packages_to_install-none-12192B" alt="No packages to install">
  <a href="LICENSE"><img src="https://img.shields.io/badge/licence-MIT-12192B" alt="MIT licence"></a>
</p>

Ask Claude about Indian markets in plain words. Twenty skills cover shares, options, futures, sectors, FII and DII positions, news, position size, risk, charges, your own holdings and a trade journal.

A small Python tool does the arithmetic and Claude explains the result, so prices and calculations aren't guessed. Every answer says how old its prices are.

> [!IMPORTANT]
> The tool downloads NSE's daily files to your computer. [NSE's terms of use](https://www.nseindia.com/static/nse-terms-of-use) prohibit automated data collection and copying of its content. Read [Data and permissions](#data-and-permissions) before you install.

## Try asking

- *How is HDFC Bank looking?*
- *I have ₹3 lakh. How many SBI shares can I buy at 1,000 with a stop at 970, risking 1%?*
- *Show me the payoff of an iron condor on Nifty for this expiry.*
- *I hold 500 Reliance shares. How do I protect them until January?*
- *By when do I have to buy Indian Oil to get the dividend?*
- *Have 20-day breakouts in Nifty 50 shares worked over the last year?*
- *I have 100 Reliance at 1,200 and 40 TCS at 2,600. How did I do today?*
- *Log this: bought 100 SBI at 1,080, stop 1,060, it was a breakout.* Later: *What mistakes do I repeat?*

### What you get back

*"I bought 500 shares at ₹300 and sold them a month later at ₹312. What do I keep?"*

| | |
|---|---:|
| Gross profit | ₹6,000.00 |
| STT | −₹306.00 |
| Exchange, SEBI, stamp duty, DP charge and GST | −₹48.93 |
| Capital gains tax at 20%, plus 4% cess | −₹1,237.82 |
| **You keep** | **₹4,407.25** |

The price had to rise 0.23% just to cover the charges. This assumes a discount broker with no delivery brokerage.

## Install

You need [Claude Code](https://claude.com/claude-code), in the terminal or the desktop app's Code tab, and Python 3.9 or later. In Claude Code, type:

```
/plugin marketplace add vijayy-exe/indian-market-skills
/plugin install vj@indian-markets
```

Then ask a question, or call a skill by name, such as `/vj:stock Reliance`. No account or API key is needed.

- If you type a skill's name, its commands run without asking. If Claude picks the skill itself, it may ask before it first uses `vj-market`. Choose "always allow" to stop it asking again.
- The plugin adds a short note (about 240 words) to the start of each Claude Code session, listing which skill answers what. Without it Claude often answered from memory and got lot sizes and charges wrong. The note does nothing else, and you can read it in [hooks/when-to-use.txt](hooks/when-to-use.txt).
- The first question about a share takes about five minutes, while a year of history downloads. Later answers are much quicker.
- The skills run in Claude Code. The regular chat at claude.ai can't run the tool.

## The skills

| | Skill | Ask it |
|---|---|---|
| **Market** | `/vj:market` | How is the market, and why did it move? |
| | `/vj:sectors` | Which sectors lead and lag? |
| | `/vj:flows` | What are FIIs and DIIs doing? Bulk deals, F&O ban |
| | `/vj:news` | What is the news on this company? |
| | `/vj:events` | Dividends, expiries, results, RBI dates, holidays |
| | `/vj:live` | What is the price now? |
| **Shares** | `/vj:stock` | Trend, levels, delivery, surveillance |
| | `/vj:company` | Results, valuation, peers |
| | `/vj:scan` | Which shares are breaking out? |
| | `/vj:backtest` | Has that pattern worked before? |
| **F&O** | `/vj:options` | Option chain, IV, Greeks, open interest |
| | `/vj:strategy` | What can this position make and lose? |
| | `/vj:futures` | Premium, build-up, lot size |
| **Before a trade** | `/vj:size` | How many shares or lots for my risk? |
| | `/vj:risk` | What could go wrong? |
| | `/vj:costs` | Charges, tax and what is left |
| **Your own** | `/vj:portfolio` | How did my shares do? Watchlist, ex-dates |
| | `/vj:journal` | Log a trade, review my trades and habits |
| **Help** | `/vj:ask` | Anything else about Indian markets |
| | `/vj:setup` | Check the install, connect live prices |

## How fresh is it?

| Data | Updated |
|---|---|
| Prices, options, futures, delivery, positions, deals | After each session, in the evening |
| Exchange filings, SEBI, RBI, headlines | Usually within minutes |
| Repo rate, bond yields, the rupee | Daily, from the RBI |
| Results, valuation, FII and DII cash figures, IPOs, holidays | From a web search, with links |
| Live prices and option chains | Only if you connect Upstox |

**Live prices are experimental.** They need your own Upstox Analytics Token, and they were first tried on a real account on 29 December 2026, after market hours. They have not yet been checked during trading. Run `/vj:setup live` to connect. The token goes into your own terminal, never into the chat.

## Your holdings and trades

You type them in; nothing is read from a broker. They stay in one private file on your computer, `~/.config/indian-markets/mine.db`, which clearing the downloads doesn't touch. When you ask about them, Claude reads them to answer, so they pass through Anthropic like the rest of your chat.

The journal records your stop and your reason, works out each trade after charges, and shows what a broker's statement doesn't: whether you kept to your stops, how much charges took, and whether you have enough trades to judge a method at all. It refuses a price the share never traded at that day unless you confirm it. A wrong entry is marked void, not deleted.

## Limits

- It can't place orders. There is no code for it.
- It won't tell you to buy or sell, or predict a price.
- It leaves missing data missing, and says so.
- Web answers can be wrong. IPO dates in particular differ between sites, so check them before acting.
- It has no intraday history, margin figures, Sensex or Bankex options, or prices for shares listed only on BSE.
- Dividends and small bonus issues are not adjusted for in past prices. Large splits are, with a note.
- Charge rates were checked on broker pages in November 2026. Your contract note is the final word.

## Data and permissions

**NSE.** The terms of use on its website, read on 26 December 2026, prohibit "any systematic or automated data collection activities" and copying or storing its content. This project has no permission or licence from NSE. If you use the download, whether you may is between you and NSE; [NSE Data & Analytics](https://www.nseindia.com/static/market-data/nse-data-policy) licenses its data.

**Upstox.** Its [API policy](https://upstox.com/developer/api-documentation/api-usage-policy/) allows private use and forbids sharing the data with others.

**This repo** contains no market data. Downloads stay on your computer, in `~/.cache/indian-markets` (about 100 MB for a year). See [SECURITY.md](SECURITY.md) for every address the tool contacts.

This is for research and learning. It is not investment advice, and the author is not a SEBI-registered adviser. The project is not connected with or endorsed by NSE, SEBI, RBI, Upstox or Anthropic.

## For developers

```
python3 -m unittest discover tests
```

The tests use made-up prices and no network, and run on macOS, Linux and Windows. A separate set of 105 questions checks what Claude actually answers. See [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md).

[MIT licence](LICENSE) for the code and skills. It does not cover the market data.
