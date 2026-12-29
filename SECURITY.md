# Security

**Reporting a problem:** use "Report a vulnerability" on this repo's Security tab, not a public issue. Leave tokens and account details out of the report.

**What the tool can reach**
- With your token, it reads prices, options, company data, news, IPOs and holidays from `api.upstox.com`. A fixed list in `scripts/live.py` sets which addresses it may read; orders, funds, holdings and your profile are not on it. Upstox sees which shares you look up.
- Without your token, it downloads the list of symbols from `assets.upstox.com`, and releases, rates and headlines from `sebi.gov.in`, `rbi.org.in`, `economictimes.indiatimes.com` and `livemint.com`. Nothing about you or your question is sent to them.
- It has no code to place, change or cancel an order.
- Web searches are made by Claude, not by this tool.

**What it adds to Claude**
- A session note: at the start of a session, Claude Code prints `hooks/when-to-use.txt` for Claude to read. It is fixed text. It reads nothing of yours and contacts nothing.

**Your holdings and trades**
- They are kept unencrypted in `~/.config/indian-markets/mine.db`, readable only by your user account on macOS and Linux. The tool sends them nowhere. Claude sees them when it runs a command that prints them.

**Your Upstox token**
- `vj-market connect` only runs in your own terminal, so the token never enters a chat.
- It is stored unencrypted in `~/.config/indian-markets/upstox_token`. On macOS and Linux only your user account can read that file; on Windows it has your user folder's permissions.
- To disconnect, delete that file and withdraw the token in your Upstox account.
