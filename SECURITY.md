# Security

**Reporting a problem:** use "Report a vulnerability" on this repo's Security tab, not a public issue. Leave tokens and account details out of the report.

**What the tool can reach**
- It downloads from `nsearchives.nseindia.com`, `sebi.gov.in`, `rbi.org.in`, `economictimes.indiatimes.com` and `livemint.com`. Nothing about you or your question is sent to them.
- If you connect Upstox, it reads from three fixed addresses on `api.upstox.com`. It has no code to place, change or cancel an order.
- Web searches are made by Claude, not by this tool.

**Your Upstox token**
- `vj-market connect` only runs in your own terminal, so the token never enters a chat.
- It is stored unencrypted in `~/.config/indian-markets/upstox_token`. On macOS and Linux only your user account can read that file; on Windows it has your user folder's permissions.
- To disconnect, delete that file and withdraw the token in your Upstox account.
