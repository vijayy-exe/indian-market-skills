# Changes

## 1.2.1
- Fixed: Upstox refused every request, because the tool did not say which program was asking.
- Fixed: a broker's option chain could be called live on a weekday holiday, and closing prices were given the time of the question. Both now use the time of the last trade.

## 1.2.0
- New: `/vj:portfolio` for your holdings and watchlist, and `/vj:journal` for logging and reviewing trades.
- Claude now opens the right skill for sums and rules. Before, it often answered from memory, for example with Nifty's old lot size of 75. A short note at the start of each session fixes this.
- Fixed: position size came out as zero, or too small, when the stop was so close that charges cost more than the stop itself.
- The loss at the stop is now named as including charges, so they are not counted twice.
- Questions wanting a yes or no on buying or on where a price will go now get the points on each side instead.
- 105 questions with known answers, and a script that asks them.

## 1.1.1
- Nifty Next 50 and Nifty FPI 150 are treated as indices, not shares, so their options are no longer said to settle in shares.

## 1.1.0
- Works on Windows and Linux as well as macOS, and is tested on all three.
- Old and repeated filings are left out, and insider trading filings show their date.
- A damaged data file or a missing Python now gives a clear message.
- Feeds that could exhaust memory are refused.
- The README says what NSE's terms allow.

## 1.0.4
- MIT licence.

## 1.0.1 to 1.0.3
- Calendar of expiries, ex-dates and last days to buy.
- Capital gains tax with cess on delivery trades.
- Hedges on shares you already hold, and interest rates from the RBI.

## 1.0.0
- First version: 18 skills and the `vj-market` tool.
