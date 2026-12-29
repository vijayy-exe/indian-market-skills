"""Live prices from the user's own Upstox account. Reads prices only: it can call the three addresses in PATHS and no other."""
from __future__ import annotations

import getpass
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HOST = "https://api.upstox.com"
# Upstox turns away Python's default program name (Cloudflare error 1010), so say who is asking.
HEADERS = {"Accept": "application/json", "User-Agent": "vj-market"}
PATHS = {"quotes": "/v2/market-quote/quotes", "chain": "/v2/option/chain", "contracts": "/v2/option/contract"}
INDEX_KEYS = {
    "NIFTY": "NSE_INDEX|Nifty 50", "BANKNIFTY": "NSE_INDEX|Nifty Bank", "FINNIFTY": "NSE_INDEX|Nifty Fin Service",
    "MIDCPNIFTY": "NSE_INDEX|NIFTY MID SELECT", "NIFTYNXT50": "NSE_INDEX|Nifty Next 50", "NIFTYFPI": "NSE_INDEX|Nifty FPI 150", "INDIAVIX": "NSE_INDEX|India VIX", "SENSEX": "BSE_INDEX|SENSEX",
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


def get(name: str, **query):
    """One read. Error messages never include the request, because the request carries the token."""
    key = token()
    if not key:
        raise LiveError("no live price source is connected")
    url = f"{HOST}{PATHS[name]}?{urllib.parse.urlencode(query)}"
    request = urllib.request.Request(url, headers={**HEADERS, "Authorization": f"Bearer {key}"})
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=15) as answer:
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
