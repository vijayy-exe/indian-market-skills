<p align="center"><img src="assets/banner.png" alt="Indian market skills for Claude. Shares you can buy when you risk 3,000 rupees with a 30 rupee stop: 100 is crossed out, and 92 is the answer once charges are counted." width="100%"></p>

<p align="center">
  <a href="https://github.com/vijayy-exe/indian-market-skills/actions/workflows/checks.yml"><img src="https://github.com/vijayy-exe/indian-market-skills/actions/workflows/checks.yml/badge.svg" alt="Checks"></a>
  <img src="https://img.shields.io/badge/python-3.9%2B-12192B" alt="Python 3.9 or later">
  <img src="https://img.shields.io/badge/packages_to_install-none-12192B" alt="No packages to install">
  <a href="LICENSE"><img src="https://img.shields.io/badge/licence-MIT-12192B" alt="MIT licence"></a>
</p>

Ask Claude about Indian markets in plain words. Twenty skills cover shares, options, futures, sectors, FII and DII activity, news, position size, risk, charges, your own holdings and a trade journal.

A small Python tool does the arithmetic and Claude explains the result, so prices and calculations aren't guessed. Every answer says how old its prices are.

> [!IMPORTANT]
> Prices come from **your own Upstox account**, through a free read-only token. Nothing works on shared or bundled data. Read [Data and permissions](#data-and-permissions) before you install.

## Try asking

- *How is HDFC Bank looking?*
- *I have ₹3 lakh. How many SBI shares can I buy at 1,000 with a stop at 970, risking 1%?*
- *Show me the payoff of an iron condor on Nifty for this expiry.*
- *I hold 500 Reliance shares. How do I protect them until January?*
- *By when do I have to buy Indian Oil to get the dividend?*
- *Have 20-day breakouts worked over the last year?*
- *I have 100 Reliance at 1,200 and 40 TCS at 2,600. How did I do today?*
- *Log this: bought 100 SBI at 1,080, stop 1,060, it was a breakout.* Later: *What mistakes do I repeat?*

### What you get back

*"I have ₹3 lakh and risk 1%. I buy at ₹1,000 with a stop at ₹970. How many shares?"*

₹3,000 divided by ₹30 is 100. But if the stop is hit you also pay ₹234 in charges, so you would lose ₹3,234. **The answer is 92**, which loses ₹2,977 with everything counted.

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

Then ask a question, or call a skill by name, such as `/vj:stock Reliance`.

**Then connect Upstox once.** Type `/vj:setup` and follow it: you make an Analytics Token on Upstox's developer page and paste it into your own terminal, never into the chat. The token can read prices and can't trade. Charges, position size, interest rates and headlines work without it.

- If you type a skill's name, its commands run without asking. If Claude picks the skill itself, it may ask before it first uses `vj-market`. Choose "always allow" to stop it asking again.
- The plugin adds a short note (about 290 words) to the start of each Claude Code session, listing which skill answers what. Without it Claude often answered from memory and got lot sizes and charges wrong. The note does nothing else, and you can read it in [hooks/when-to-use.txt](hooks/when-to-use.txt).
- The skills run in Claude Code. The regular chat at claude.ai can't run the tool.

## The skills

| | Skill | Ask it |
|---|---|---|
| **Market** | `/vj:market` | How is the market, and why did it move? |
| | `/vj:sectors` | Which sectors lead and lag? |
| | `/vj:flows` | What are FIIs and DIIs buying and selling? |
| | `/vj:news` | What is the news on this company? |
| | `/vj:events` | Holidays, expiries, dividends, IPOs, RBI dates |
| | `/vj:live` | What is the price now? |
| **Shares** | `/vj:stock` | Price, trend, levels, the year's range |
| | `/vj:company` | Results, ratios, owners, peers |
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
| | `/vj:setup` | Connect Upstox, check the install |

## How fresh is it?

| Data | From | Updated |
|---|---|---|
| Prices now, option chains, futures, GIFT Nifty, world indices | Upstox | Live during trading; otherwise the last trade, with its time |
| Averages, RSI, patterns, sectors, backtests | Upstox | After each session, from about 4 pm |
| FII and DII buying, FII positions | Upstox | In the evening |
| Results, ratios, owners, dividends, splits, IPOs, holidays | Upstox | As companies and exchanges report |
| SEBI and RBI releases, headlines | SEBI, RBI, Economic Times, Mint, Upstox | Usually within minutes |
| Repo rate, bond yields, the rupee | RBI | Daily |
| Delivery percentage, bulk deals, F&O ban, surveillance, results dates, Nifty PE | Web search, with links | Varies |

**Checked on a real account during trading.** On 30 December 2026, prices for shares, indices, futures and options, and the market overview, were live and seconds old. Everything was also tested after market hours the day before.

A year of history for one share is one request, so a first answer takes about a second. Scanning about 220 shares takes under ten seconds the first time each day and well under a second after that.

## Your holdings and trades

You type them in; nothing is read from a broker. They stay in one private file on your computer, `~/.config/indian-markets/mine.db`, which clearing the downloads doesn't touch. When you ask about them, Claude reads them to answer, so they pass through Anthropic like the rest of your chat.

The journal records your stop and your reason, works out each trade after charges, and shows what a broker's statement doesn't: whether you kept to your stops, how much charges took, and whether you have enough trades to judge a method at all. It refuses a price the share never traded at that day unless you confirm it. A wrong entry is marked void, not deleted.

## Limits

- It can't place orders. There is no code for it.
- It won't tell you to buy or sell, or predict a price.
- It leaves missing data missing, and says so.
- Web answers can be wrong. IPO dates in particular differ between sites, so check them before acting.
- It has no intraday history or margin figures, and no option prices for past dates.
- Scans cover shares with futures and options, or a list you give. There is no list of Nifty 50 members.
- A backtest uses today's shares, which makes past results look better than they were.
- Past prices are adjusted for splits and bonuses, not for dividends.
- Charge rates were checked on broker pages in November 2026. Your contract note is the final word.

## Data and permissions

**Upstox.** Its [API policy](https://upstox.com/developer/api-documentation/api-usage-policy/) allows private use and storing the data on your own computer, and forbids giving the data to others. Claude reads the figures to answer you, so they pass through Anthropic. The policy doesn't mention this, and Upstox has not been asked. Keep the answers for yourself.

**NSE and BSE.** The tool downloads nothing from the exchanges. Versions before 2.0 did, and NSE's terms prohibit that.

**This repo** contains no market data. Downloads stay on your computer, in `~/.cache/indian-markets` (about 20 to 40 MB). See [SECURITY.md](SECURITY.md) for every address the tool contacts.

This is for research and learning. It is not investment advice, and the author is not a SEBI-registered adviser. The project is not connected with or endorsed by NSE, SEBI, RBI, Upstox or Anthropic.

## For developers

```
python3 -m unittest discover tests
```

The tests use made-up prices and no network, and run on macOS, Linux and Windows. A separate set of 111 questions checks what Claude actually answers. See [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md).

[MIT licence](LICENSE) for the code and skills. It does not cover the market data.
