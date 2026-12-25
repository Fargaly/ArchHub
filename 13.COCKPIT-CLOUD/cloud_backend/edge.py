"""The cloud's front door: who is really calling, how often they may, and what the logs keep.

Four things every request passes through (exposure audit 2026-12-08, SEC-2/SEC-3):

* ``FlyClientAddress``: on Fly every request arrives from Fly's proxy, so the
  socket peer is a private 172.16/fdaa address. The proxy writes the caller's
  real address into ``Fly-Client-IP`` and overwrites any value a client sent.
  The header is believed only when this process runs on Fly (FLY_APP_NAME) and
  the peer is a private address (the proxy); then it replaces scope["client"],
  so request.client, the rate limits and uvicorn's access log all see the caller.
* ``RateLimit``: fixed one-minute windows per address and per account, by route
  class (sign-in, invites, webhooks, writes). Over the limit is a 429 with
  Retry-After. Reads are not limited here.
* ``AccountCookies``: the account and Cockpit cookies count only on a request
  that a page of this origin made (or, for account reads, the website's). On
  any other request they are taken off before a route sees them, so a route
  added later is covered without naming it. Authorization headers are untouched.
* ``install_log_redaction``: one log-record factory for the whole process, so
  every log line from any logger (uvicorn's access line included) has its
  one-time URL values (code=, token=, state=, *_token=, *key=, signature=, ...)
  replaced before any handler sees it.
"""
from __future__ import annotations

import hashlib
import ipaddress
import logging
import os
import re
import threading
import time
from urllib.parse import urlsplit

from starlette.responses import JSONResponse

# -- log redaction -------------------------------------------------------------
# A query key that names a secret: the exact one-time keys, plus any key ending
# in token / key / secret / signature / password (access_token, api_key, ...).
_SECRET_KEY = r"(?:^|(?<=[?&;\s]))(?:code|state|c|sig|[\w.-]*(?:token|key|secret|signature|password))="
_SECRET_QUERY = re.compile(r"(" + _SECRET_KEY + r")[^&#\s\"'<>]*", re.IGNORECASE)
# "...?token=%s" with the secret in args: the line is formatted first, then redacted.
_SECRET_PLACEHOLDER = re.compile(_SECRET_KEY + r"%", re.IGNORECASE)
REDACTED = "[redacted]"


def redact(text: str) -> str:
    """`text` with the value of every secret-named URL query key replaced."""
    return _SECRET_QUERY.sub(r"\1" + REDACTED, text)


def _redact_arg(value):
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    if isinstance(value, str):
        return redact(value)
    text = str(value)  # a URL object or similar is formatted with %s
    cleaned = redact(text)
    return cleaned if cleaned != text else value


_BASE_FACTORY = logging.getLogRecordFactory()
_FORMATTER = logging.Formatter()


def _redacting_factory(*args, **kwargs):
    record = _BASE_FACTORY(*args, **kwargs)
    if record.args and isinstance(record.msg, str) and _SECRET_PLACEHOLDER.search(record.msg):
        try:
            formatted = record.getMessage()
        except Exception:  # a malformed call: leave it for logging's own error report
            formatted = None
        if formatted is not None:
            record.msg, record.args = redact(formatted), ()
            return record
    if record.exc_info and not record.exc_text:
        # a traceback (an httpx error, say) carries full URLs; format it now, redacted
        record.exc_text = redact(_FORMATTER.formatException(record.exc_info))
    if isinstance(record.msg, str):
        record.msg = redact(record.msg)
    if isinstance(record.args, tuple):
        record.args = tuple(_redact_arg(a) for a in record.args)
    elif isinstance(record.args, dict):
        record.args = {k: _redact_arg(v) for k, v in record.args.items()}
    return record


_redacting_factory.archhub_redaction = True


def install_log_redaction() -> None:
    """Make every LogRecord in this process redacted at creation (idempotent)."""
    if not getattr(logging.getLogRecordFactory(), "archhub_redaction", False):
        logging.setLogRecordFactory(_redacting_factory)


install_log_redaction()


# -- the real client address ---------------------------------------------------
def _on_fly() -> bool:
    return bool(os.environ.get("FLY_APP_NAME"))


# Fly's edge proxy reaches the app from 172.16.0.0/12. Other apps on the org's private
# 6PN network (fdaa::/16) reach it directly and could send any header: never trusted.
FLY_PROXY = ipaddress.ip_network("172.16.0.0/12")


def fly_client_ip(scope) -> str:
    """The caller Fly's proxy vouches for, or '' when nothing trustworthy says so."""
    peer = (scope.get("client") or ("", 0))[0]
    try:
        if ipaddress.ip_address(peer) not in FLY_PROXY:
            return ""  # only Fly's proxy can vouch for an address
    except ValueError:
        return ""
    for name, value in scope.get("headers") or ():
        if name == b"fly-client-ip":
            try:
                return str(ipaddress.ip_address(value.decode("latin-1").strip()))
            except ValueError:
                return ""
    return ""


class FlyClientAddress:
    """Pure ASGI: on Fly, scope["client"] becomes the caller's real address, in place
    (uvicorn's access log reads the same scope dict)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket") and _on_fly():
            real = fly_client_ip(scope)
            if real:
                scope["client"] = (real, 0)
        await self.app(scope, receive, send)


# -- account cookies --------------------------------------------------------------
# __Host-: Secure, Path=/, and never settable by another archhub.io host.
SESSION_COOKIE = "__Host-archhub_session"
FOUNDER_COOKIE = "__Host-founder_session"
# Pages a person opens from a link or a bookmark. They hold no account data; what they read comes from the routes.
FOUNDER_PAGES = frozenset({"/founder", "/founder/", "/founder/map", "/founder/claim"})


def _header(scope, name: bytes) -> str:
    return next((value.decode("latin-1").strip() for key, value in scope.get("headers") or () if key == name), "")


def own_origin(scope) -> bool:
    """A page of this origin made this request: its Origin is this host, or with no Origin (a same-origin GET) the
    browser says so in Sec-Fetch-Site. Neither header means no."""
    origin = _header(scope, b"origin")
    if not origin:
        return _header(scope, b"sec-fetch-site").lower() == "same-origin"
    try:
        parts = urlsplit(origin)
    except ValueError:
        return False
    return (parts.scheme in (("https",) if _on_fly() else ("https", "http"))
            and bool(parts.netloc) and parts.netloc.lower() == _header(scope, b"host").lower())


class AccountCookies:
    """Pure ASGI: drop the account cookies from a request no trusted page made.

    `site_origins` are the website's origins: its account page reads /v1/ and saves the profile (PATCH /v1/me).
    """

    def __init__(self, app, site_origins=()):
        self.app, self.site_origins = app, frozenset(site_origins)

    def _dropped(self, scope) -> set:
        if own_origin(scope):
            return set()
        method, path = scope.get("method", "GET"), scope.get("path", "")
        kept = set()
        if (_header(scope, b"origin") in self.site_origins
                and (method in ("GET", "HEAD") and path.startswith("/v1/") or (method, path) == ("PATCH", "/v1/me"))):
            kept.add(SESSION_COOKIE)
        if method in ("GET", "HEAD") and path in FOUNDER_PAGES:
            kept.add(FOUNDER_COOKIE)
        return {SESSION_COOKIE, FOUNDER_COOKIE} - kept

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            dropped = self._dropped(scope)
            headers = []
            for name, value in scope.get("headers") or ():
                if name == b"cookie" and dropped:
                    value = b"; ".join(part for part in (p.strip() for p in value.split(b";"))
                                       if part.partition(b"=")[0].strip().decode("latin-1") not in dropped)
                    if not value:
                        continue
                headers.append((name, value))
            scope["headers"] = headers
        await self.app(scope, receive, send)


# -- rate limits ---------------------------------------------------------------
WINDOW_SECONDS = 60
# class: (per address, per account) requests per window; None = no account bucket.
LIMITS = {
    "sign-in": (60, 20),
    # Code-spending endpoints: a hosted MCP client calls them from a few shared addresses.
    "token": (300, None),
    "invite": (30, 10),
    "webhook": (300, None),
    "write": (1200, 600),
}
_SIGN_IN = ("/signin", "/v1/auth/", "/auth/return", "/oauth/", "/founder/login", "/founder/claim")
# The MCP OAuth door's consent steps already hold their own per-address and per-network
# ceilings with a reserved founder slot (oauth_mcp MAX_PENDING_PER_ADDRESS); a second
# per-address count here would let a flood from his address lock the founder out.
# Its code-spending endpoints (/oauth/token, /oauth/bearer) stay limited.
_OWN_CEILING = ("/oauth/register", "/oauth/authorize", "/oauth/consent", "/oauth/continue",
                "/oauth/email-link")
_WRITES = ("POST", "PUT", "PATCH", "DELETE")


def route_class(method: str, path: str):
    """Which limit a request counts against, or None (reads, health)."""
    if path.startswith(("/v1/webhooks/", "/webhooks/")):
        return "webhook"
    if path in _OWN_CEILING:
        return None
    if "/invite" in path and (method in _WRITES or path == "/invite"):
        return "invite"
    if path.startswith(_SIGN_IN) and not path.endswith("/status"):
        return "token" if path in ("/oauth/token", "/oauth/bearer") else "sign-in"  # /oauth/{provider}/status is the desktop's wait poll: a read
    if method in _WRITES:
        return "write"
    return None


def _account(scope) -> str:
    """A stable, non-reversible key for the caller's credential, or ''."""
    held = ""
    for name, value in scope.get("headers") or ():
        if name == b"authorization":
            held = (value.decode("latin-1").split() or [""])[-1]  # the credential, not its scheme
            break
        if name == b"cookie" and not held:
            for part in value.decode("latin-1").split(";"):
                key, _, val = part.strip().partition("=")
                if key == SESSION_COOKIE and val:
                    held = val
    return hashlib.sha256(held.encode("utf-8")).hexdigest()[:24] if held else ""


_HITS: dict = {}
_LOCK = threading.Lock()
_MAX_KEYS = 100_000


def reset() -> None:
    with _LOCK:
        _HITS.clear()


def _spend(bucket, limit: int, now: float) -> int:
    """Count one request in `bucket`; 0 when allowed, else seconds until the window resets."""
    window = int(now // WINDOW_SECONDS)
    with _LOCK:
        if len(_HITS) > _MAX_KEYS:
            for key in [k for k, (w, _) in _HITS.items() if w != window]:
                del _HITS[key]
            if len(_HITS) > _MAX_KEYS:  # a flood of fresh keys: start the window over, never scan per request
                _HITS.clear()
        seen_window, count = _HITS.get(bucket, (window, 0))
        if seen_window != window:
            count = 0
        if count >= limit:
            _HITS[bucket] = (window, count)
            return max(1, int((window + 1) * WINDOW_SECONDS - now))
        _HITS[bucket] = (window, count + 1)
        return 0


def _address_key(host: str) -> str:
    """IPv4 per address; IPv6 per /64 (one subscriber), so rotating within it buys nothing."""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host
    if ip.version == 6 and ip.ipv4_mapped is None:
        return str(ipaddress.ip_network("%s/64" % ip, strict=False))
    return str(getattr(ip, "ipv4_mapped", None) or ip)


class RateLimit:
    """Pure ASGI: refuse with 429 when the caller's address or account is over its class limit.

    shortcut: counters live in this process; the app runs one uvicorn worker on one
    Fly machine (fly.toml). Move them to a shared store if it ever runs more.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        kind = route_class(scope.get("method", "GET"), scope.get("path", ""))
        if kind is not None:
            per_address, per_account = LIMITS[kind]
            now = time.time()
            address = _address_key((scope.get("client") or ("-", 0))[0])
            wait = _spend((kind, "address", address), per_address, now)
            account = _account(scope) if per_account else ""
            if not wait and account:
                wait = _spend((kind, "account", account), per_account, now)
            if wait:
                response = JSONResponse(
                    {"error": "rate_limited",
                     "detail": "Too many requests. Try again in %d seconds." % wait},
                    status_code=429, headers={"Retry-After": str(wait)})
                return await response(scope, receive, send)
        await self.app(scope, receive, send)
