"""Reads from the user's own Upstox account. It can call the addresses in ALLOWED and no others: no orders, no account details."""
from __future__ import annotations

import getpass
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HOST = "https://api.upstox.com"
# Upstox turns away Python's default program name (Cloudflare error 1010), so say who is asking.
HEADERS = {"Accept": "application/json", "User-Agent": "vj-market"}
ALLOWED = re.compile(
    r"/v2/market-quote/quotes|/v2/option/chain|/v2/news|/v2/ipos|/v2/market/(fii|dii|holidays)"
    r"|/v2/fundamentals/[A-Z0-9]{12}/(profile|key-ratios|share-holdings|income-statement|corporate-actions)"
    r"|/v3/historical-candle/[A-Z_]+\|[^/]+/days/1/\d{4}-\d\d-\d\d/\d{4}-\d\d-\d\d"
)
INDEX_KEYS = {
    "NIFTY": "NSE_INDEX|Nifty 50", "BANKNIFTY": "NSE_INDEX|Nifty Bank", "FINNIFTY": "NSE_INDEX|Nifty Fin Service",
    "MIDCPNIFTY": "NSE_INDEX|NIFTY MID SELECT", "NIFTYNXT50": "NSE_INDEX|Nifty Next 50", "NIFTYFPI": "NSE_INDEX|Nifty FPI 150", "INDIAVIX": "NSE_INDEX|India VIX",
    "SENSEX": "BSE_INDEX|SENSEX", "BANKEX": "BSE_INDEX|BANKEX", "SENSEX50": "BSE_INDEX|SENSEX50", "GIFTNIFTY": "GLOBAL_INDEX|SGX NIFTY",
}


class LiveError(Exception):
    pass


def token_file() -> Path:
    return Path(os.environ.get("INDIAN_MARKETS_CONFIG") or Path.home() / ".config" / "indian-markets") / "upstox_token"


def token():
    value = os.environ.get("UPSTOX_TOKEN", "").strip()
    if not value and token_file().exists():
        value = token_file().read_text(encoding="utf-8").strip()
    return value or None


def connect() -> str:
    """Asks for the token in the user's own terminal, so it is never typed into a chat."""
    if not sys.stdin.isatty():
        raise LiveError("run this in your own terminal, not through Claude, so the token stays out of the chat")
    value = getpass.getpass("Paste your Upstox Analytics Token (it stays hidden): ").strip()
    if len(value) < 20:
        raise LiveError("that does not look like a token; nothing was saved")
    path = token_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        f.write(value)
    path.chmod(0o600)
    return str(path)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a redirect could carry the token to another address


def get(path: str, **query):
    """One read. Error messages never include the request, because the request carries the token."""
    if not ALLOWED.fullmatch(path):
        raise ValueError(f"{path} is not on the list of addresses this tool may read")
    key = token()
    if not key:
        raise LiveError("no Upstox account is connected. Prices come from the user's own free Upstox account, so connect it first with the setup skill")
    url = HOST + urllib.parse.quote(path, safe="/") + ("?" + urllib.parse.urlencode(query) if query else "")
    request = urllib.request.Request(url, headers={**HEADERS, "Authorization": f"Bearer {key}"})
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=20) as answer:
            body = json.loads(answer.read())
    except urllib.error.HTTPError as e:
        why = {401: "the token has expired or was withdrawn; make a new one and connect again", 429: "too many requests; wait a minute"}
        raise LiveError(f"Upstox: {why.get(e.code, f'HTTP {e.code}')}") from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise LiveError(f"Upstox could not be reached ({type(getattr(e, 'reason', e)).__name__}){_hint(e)}") from None
    if not isinstance(body, dict) or body.get("status") != "success" or "data" not in body:
        raise LiveError("Upstox sent an answer in a form this tool does not know")
    return body["data"]


def _hint(e):
    if "CERTIFICATE" in str(e):
        return ". This Python has no certificate list; on macOS run its Install Certificates command"
    return ""
