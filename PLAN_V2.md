# Plan: a version without NSE downloads

Written 26 December 2026. Only the data check (`dev/upstox_check.py`) is written; the new version is not built.

**Decided 26 December 2026:** every user needs their own Upstox account.

## The idea

Each person connects their own Upstox account with a free, read-only token. All prices come from Upstox. The tool never contacts an NSE address.

**Why Upstox.** Its [usage policy](https://upstox.com/developer/api-documentation/api-usage-policy/) says that, for private use:
- no separate NSE or BSE data licence is needed
- storing data on your own computer and backtesting on it are allowed
- showing or giving the data to other people is not allowed

**The cost to users.** Today the skills work with no account. The new version needs an Upstox account and a token, which is free and lasts a year. Without one, only the calculators and web-based answers work.

## Two questions to settle first

Each could change or stop the plan, so they come before any building.

**1. Does Upstox allow this use?** Its policy doesn't mention two things we do:
- Claude reads the prices in order to answer, so they pass through Anthropic. Is that "giving third parties access"?
- We would share a free tool that each person runs with their own account. Is that still private use?

New access for apps that serve other people is on hold, so a clear written answer matters. A draft email is at the end.

**2. Does the data hold up?** With your token, `python3 dev/upstox_check.py` makes about 35 read-only requests and checks:

| Check | Why |
|---|---|
| Are past prices adjusted for splits? | Bosch turned 1 share into 20 on 23 December. A split can also change a share's ID and cut off its history |
| Do prices match the figures we have already checked? | Compare 20 shares over a year |
| Does the free token open the FII, results, dividend and IPO pages? | The documentation says yes |
| Does the option chain still answer after hours? | Most questions come in the evening |
| Do sector indices have a year of history? | `sectors` needs them. All 16 are in Upstox's public list |

## What happens to each skill

| Skill | Result | What changes |
|---|---|---|
| `live` | Better | Becomes a normal feature. Adds BSE shares |
| `options` | Better | Prices during the session. Adds Sensex and Bankex. Loses past dates |
| `strategy` | Better | Uses the same option prices |
| `events` | Better | Official holiday list, dividends, splits and IPO dates, instead of web searches |
| `company` | Better | Results, ratios and shareholding from one source, not several websites |
| `stock` | Mixed | Adds intraday and BSE. Loses delivery percentage and surveillance flags |
| `flows` | Mixed | Adds FII and DII cash figures. Loses bulk and block deals, the F&O ban list, and broker and retail positions |
| `market` | Mixed | Adds GIFT Nifty and world indices. Counts rises and falls across F&O shares, not the Nifty 500 |
| `scan`, `backtest` | Mixed | Cover all F&O shares (218 today) or your own list. Upstox has no Nifty 50 or Nifty 500 member list |
| `risk` | Slightly weaker | Surveillance and ban checks become "unknown, check your broker" |
| `news` | Mixed | Company news from Upstox. Market-wide news from web search |
| `futures`, `sectors` | About the same | New source only |
| `portfolio`, `journal` | About the same | Your records stay; prices come from Upstox |
| `size`, `costs`, `ask` | Same | |
| `setup` | Changes | Connecting becomes the first step |

**Lost entirely:** delivery percentage, bulk and block deals, surveillance flags, the ban list, broker and retail positions, and NSE's filing feed. The skills would say these aren't available and point to where a person can look them up. They would not guess.

FII and DII history on Upstox starts on 1 April 2026.

## Other sources

| Source | Plan |
|---|---|
| RBI | Keep, naming RBI as the source. Its terms allow accurate reproduction with acknowledgement |
| SEBI | Remove until its terms have been read. The page I tried was missing |
| Economic Times and Mint feeds | Remove. Their terms have not been checked, and Claude's web search covers the news |

## Building it

Each step ends with something that can be checked.

1. **Connection.** One module for Upstox: a fixed list of read-only addresses, no redirects, and at most 4 requests a second, well under the limit of 500 a minute.
   *Done when* tests show no other address, and no order address, can be reached.
2. **Storage.** Fetch the instrument list and daily prices, and keep them on the user's computer. A year for 218 shares is about 218 requests, so roughly a minute. After that, daily updates need only a few requests.
   *Done when* prices for 20 shares match our earlier checked figures, splits included.
3. **Commands.** Move each command to the new source. The calculations don't change, so their tests stay.
   *Done when* indicators, charges and option figures still match the earlier comparison.
4. **Skills.** Update all 20, including what to say when data isn't available or no account is connected.
   *Done when* the 105 questions (`dev/ask.py`) are asked again and every answer is read.
5. **Live session.** Test during market hours against the Upstox app.
   *Done when* prices, times and option chains agree on a normal day and on an expiry day.
6. **Release checks.** Clean installs on Mac, Linux and Windows, a secret scan, a new README, and a test that fails if an NSE address appears in the code.

## Publishing

- **Use a new public repo with a fresh history.** Making the current one public would also publish the old NSE download code in its past versions.
- **Keep the current repo private.** NSE's terms may apply to your own use too, so I'd move your installed copy to the new version once it works.
- **Get the legal check before publishing**, covering SEBI's research and advice rules as well as data. The new version makes the data question much smaller. It doesn't settle the SEBI one.

## What I need from you

1. Send the email below, or tell me to change it.
2. Create the token: Upstox Developer Apps page, Analytics tab, Generate Token. Then run `/vj:setup live` and enter it in your own terminal, never in the chat. Upstox allows one token per account, so if BharatQuant will use Upstox too, both must share it.

## Draft email to support@upstox.com

> **Subject: Is this use allowed under the API Usage Policy?**
>
> Hello,
>
> I am building a free, open-source tool for personal market research. Each user would install it on their own computer and connect their own Upstox account with their own Analytics Token. I would not receive, store or see any user's data. It only reads data and cannot place orders.
>
> Two points are not clear to me from the policy:
>
> 1. The user asks questions through an AI assistant (Claude, by Anthropic). Prices fetched with the user's token are sent to that assistant so it can answer the same user. Is this private use, or does it count as giving a third party access?
> 2. May I publish the tool's code publicly, if every user has to connect their own account?
>
> Could you please reply in writing before I release it?
>
> Thank you.
