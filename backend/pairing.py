"""
EifelRP Career Edition - who may talk to the local server (not part of upstream EifelRP).

This PC (loopback) needs no token. Every other device needs the pairing token: it is part of the QR
link, and the first page load swaps it for a cookie. The token lives in data/lan_token.txt (never in
Git or a release ZIP) and is replaced whenever Wi-Fi access is switched on in the Settings.
"""

from __future__ import annotations

import hmac
import ipaddress
from pathlib import Path
import re
import secrets
from urllib.parse import urlsplit

TOKEN_FILE = Path(__file__).resolve().parent.parent / "data" / "lan_token.txt"
QUERY_KEY = "pair"
COOKIE_NAME = "eifelrp_pair"
COOKIE_MAX_AGE_S = 365 * 24 * 3600
STATE_CHANGING = ("POST", "PUT", "DELETE", "PATCH")

ERR_PAIRING = "This device is not paired. Scan the QR code on the PC again."
ERR_ORIGIN = "Request from another website blocked."
ERR_HOST = "Unknown host name. Open EifelRP with 127.0.0.1."


def load_token() -> str:
    try:
        saved = TOKEN_FILE.read_text(encoding="ascii").strip()
        if re.fullmatch(r"[A-Za-z0-9_-]{20,64}", saved):
            return saved
    except (OSError, ValueError):
        pass
    return new_token()


def new_token() -> str:
    token = secrets.token_urlsafe(16)
    try:
        TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        TOKEN_FILE.write_text(token + "\n", encoding="ascii")
    except OSError as exc:
        print(f"[LAN] Could not save the pairing token, it is valid until EifelRP closes: {exc}", flush=True)
    return token


def is_loopback(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip.split("%", 1)[0])
    except ValueError:
        return False
    return (getattr(addr, "ipv4_mapped", None) or addr).is_loopback


def peer_ip(peer: object) -> str:
    """IP from asyncio's `peername`. Empty (= not local) when it is unknown."""
    return str(peer[0]) if isinstance(peer, (tuple, list)) and peer else ""


def query_token_ok(token: str, query: dict[str, list[str]]) -> bool:
    return _matches(token, (query.get(QUERY_KEY) or [""])[0])


def access_error(
    token: str, method: str, query: dict[str, list[str]], headers: dict[str, str], *, local: bool, websocket: bool
) -> str | None:
    """Reason to refuse the request, or None. Requests without Origin (overlay start, curl) stay allowed."""
    host = headers.get("host", "")
    if local:
        # A website can point its own domain at 127.0.0.1 (DNS rebinding), but not an IP address.
        if host and not _is_ip_or_localhost(_split(host)[0]):
            return ERR_HOST
    elif not (query_token_ok(token, query) or _matches(token, _cookie(headers))):
        return ERR_PAIRING
    if (websocket or method in STATE_CHANGING) and "origin" in headers:
        if not _same_origin(headers["origin"], host):
            return ERR_ORIGIN
    return None


def cookie_header(token: str) -> str:
    return f"Set-Cookie: {COOKIE_NAME}={token}; Path=/; Max-Age={COOKIE_MAX_AGE_S}; HttpOnly; SameSite=Strict\r\n"


def _matches(token: str, given: str) -> bool:
    return bool(token) and hmac.compare_digest(token.encode("utf-8"), given.encode("utf-8", "replace"))


def _cookie(headers: dict[str, str]) -> str:
    for part in headers.get("cookie", "").split(";"):
        name, _, value = part.strip().partition("=")
        if name == COOKIE_NAME:
            return value
    return ""


def _split(netloc: str) -> tuple[str, int]:
    try:
        parts = urlsplit("//" + netloc)
        return parts.hostname or "", parts.port or 80
    except ValueError:
        return "", 0


def _is_ip_or_localhost(name: str) -> bool:
    if name == "localhost":
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


def _same_origin(origin: str, host: str) -> bool:
    scheme, sep, netloc = origin.partition("://")
    if not sep or scheme not in ("http", "https"):
        return False  # includes "null" (sandboxed frames, local files)
    o_name, o_port = _split(netloc)
    h_name, h_port = _split(host)
    if not o_name or not h_name or o_port != h_port:
        return False
    both_local = all(n == "localhost" or is_loopback(n) for n in (o_name, h_name))
    return o_name == h_name or both_local
