"""The cloud's front door (exposure audit 2026-12-08, SEC-2 and SEC-3).

* Every log line, from any logger, comes out with its one-time URL values redacted.
* Sign-in, invites, webhooks and writes are rate limited per address and per account (429).
* On Fly the caller's real address (Fly-Client-IP from Fly's proxy) is what the limits
  and the access log see; the header is ignored anywhere else.
"""
from __future__ import annotations

import asyncio
import logging
import secrets
import threading
import time

import httpx
import pytest


def _capture(logger_name: str):
    records = []

    class Keep(logging.Handler):
        def emit(self, record):
            records.append(self.format(record))

    handler = Keep()
    logger = logging.getLogger(logger_name)
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    return records, lambda: logger.removeHandler(handler)


def test_a_logged_url_with_token_comes_out_redacted():
    import main  # noqa: F401  (the app installs the redaction at import)
    records, done = _capture("archhub.test.redaction")
    secret = secrets.token_hex(16)
    log = logging.getLogger("archhub.test.redaction")
    try:
        log.info("GET %s", "/invite?token=%s&page=2" % secret)
        log.info("callback https://api.archhub.io/oauth/x/callback?code=%s&state=%s" % (secret, secret))
        log.warning("GET /v1/x?access_token=%s&api_key=%s&signature=%s&key=%s&ok=1",
                    secret, secret, secret, secret)
    finally:
        done()
    text = "\n".join(records)
    assert secret not in text, text
    assert "token=[redacted]" in text and "page=2" in text and "ok=1" in text
    assert "code=[redacted]" in text and "state=[redacted]" in text


def test_redaction_keeps_ordinary_text():
    import edge
    assert edge.redact("/v1/billing/plans?plan=pro&lang=en") == "/v1/billing/plans?plan=pro&lang=en"
    assert edge.redact("GET /founder/claim?code=abc HTTP/1.1") == "GET /founder/claim?code=[redacted] HTTP/1.1"


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    import main
    return TestClient(main.app)


def test_sign_in_past_the_limit_gets_429(client):
    import edge
    allowed = edge.LIMITS["sign-in"][0]
    codes = [client.post("/v1/auth/exchange", json={}).status_code for _ in range(allowed + 1)]
    assert 429 not in codes[:allowed], codes
    last = client.post("/v1/auth/exchange", json={})
    assert last.status_code == 429 and int(last.headers["Retry-After"]) >= 1
    assert last.json()["error"] == "rate_limited"
    assert last.headers.get("X-Frame-Options") == "DENY", "a 429 carries the security headers"


@pytest.mark.parametrize("method,path,kind", [
    ("get", "/v1/auth/google/callback?code=x&state=y", "sign-in"),
    ("get", "/oauth/linkedin/callback?code=x&state=y", "sign-in"),
    ("get", "/founder/claim?code=x", "sign-in"),
    ("post", "/oauth/token", "token"),
    ("post", "/v1/webhooks/stripe", "webhook"),
    ("post", "/webhooks/meta", "webhook"),
    ("post", "/v1/companies/c1/invites", "invite"),
    ("post", "/v1/feedback", "write"),
])
def test_each_route_class_has_its_429(client, monkeypatch, method, path, kind):
    import edge
    monkeypatch.setitem(edge.LIMITS, kind, (3, edge.LIMITS[kind][1] and 3))
    for _ in range(3):
        assert getattr(client, method)(path).status_code != 429
    assert getattr(client, method)(path).status_code == 429


def test_the_account_limit_counts_each_account_apart(client, monkeypatch):
    import edge
    monkeypatch.setitem(edge.LIMITS, "invite", (100, 2))
    one, two = {"Authorization": "Bearer one"}, {"Authorization": "Bearer two"}
    for _ in range(2):
        assert client.post("/v1/companies/c1/invites", headers=one).status_code != 429
    assert client.post("/v1/companies/c1/invites", headers=one).status_code == 429
    assert client.post("/v1/companies/c1/invites", headers=two).status_code != 429


def test_reads_and_the_desktop_wait_poll_are_not_limited(client, monkeypatch):
    import edge
    monkeypatch.setitem(edge.LIMITS, "sign-in", (1, 1))
    assert all(client.get("/healthz").status_code == 200 for _ in range(30))
    assert edge.route_class("GET", "/oauth/linkedin/status") is None
    assert edge.route_class("GET", "/v1/companies/invites/mine") is None
    # the MCP consent steps keep their own per-address ceiling with the founder's reserved slot
    assert edge.route_class("POST", "/oauth/consent") is None


def _asgi_get(app, path, peer, headers):
    async def go():
        transport = httpx.ASGITransport(app=app, client=peer)
        async with httpx.AsyncClient(transport=transport, base_url="http://api.test") as http:
            return await http.post(path, headers=headers, json={})
    return asyncio.run(go())


def test_on_fly_each_real_caller_has_its_own_bucket(monkeypatch):
    import edge
    import main
    monkeypatch.setenv("FLY_APP_NAME", "archhub-cloud")
    monkeypatch.setitem(edge.LIMITS, "sign-in", (2, 2))
    proxy = ("172.16.3.9", 40000)  # every request reaches the app from Fly's proxy
    first, second = {"Fly-Client-IP": "203.0.113.7"}, {"Fly-Client-IP": "198.51.100.4"}
    assert [_asgi_get(main.app, "/v1/auth/exchange", proxy, first).status_code for _ in range(3)][-1] == 429
    assert _asgi_get(main.app, "/v1/auth/exchange", proxy, second).status_code != 429


def test_the_header_is_believed_only_from_flys_proxy(monkeypatch):
    import edge
    scope = {"client": ("8.8.8.8", 1), "headers": [(b"fly-client-ip", b"203.0.113.7")]}
    assert edge.fly_client_ip(scope) == "", "a public peer is not Fly's proxy"
    scope["client"] = ("fdaa:0:1::3", 1)
    assert edge.fly_client_ip(scope) == "", "another app on the private 6PN network is not Fly's proxy"
    scope["client"] = ("172.16.3.9", 1)
    assert edge.fly_client_ip(scope) == "203.0.113.7"
    scope["headers"] = [(b"fly-client-ip", b"not-an-ip")]
    assert edge.fly_client_ip(scope) == ""
    # Off Fly the header is the caller's own claim: one spoofer cannot dodge its bucket.
    import main
    monkeypatch.delenv("FLY_APP_NAME", raising=False)
    monkeypatch.setitem(edge.LIMITS, "sign-in", (2, 2))
    codes = [_asgi_get(main.app, "/v1/auth/exchange", ("172.16.3.9", 1),
                       {"Fly-Client-IP": "203.0.113.%d" % n}).status_code for n in range(3)]
    assert codes[-1] == 429


def test_the_real_access_log_shows_the_caller_and_never_a_one_time_value(capfd, monkeypatch):
    """uvicorn as the Dockerfile runs it: the access line names Fly-Client-IP, not the proxy."""
    import ipaddress
    import uvicorn
    import edge
    import main
    monkeypatch.setenv("FLY_APP_NAME", "archhub-cloud")
    # here the "proxy" is this test's loopback client; on Fly it is 172.16.0.0/12
    monkeypatch.setattr(edge, "FLY_PROXY", ipaddress.ip_network("127.0.0.0/8"))
    server = uvicorn.Server(uvicorn.Config(main.app, host="127.0.0.1", port=0, log_level="info", access_log=True))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    secret = "T" + secrets.token_hex(12)
    try:
        deadline = time.time() + 30
        while not server.started and time.time() < deadline:
            time.sleep(0.05)
        assert server.started, "uvicorn did not start"
        port = server.servers[0].sockets[0].getsockname()[1]
        with httpx.Client(base_url="http://127.0.0.1:%d" % port) as http:
            http.get("/invite", params={"token": secret}, headers={"Fly-Client-IP": "203.0.113.77"})
            http.get("/founder/claim", params={"code": secret}, headers={"Fly-Client-IP": "203.0.113.77"})
            http.get("/healthz", params={"signature": secret, "key": secret},
                     headers={"Fly-Client-IP": "203.0.113.77"})
    finally:
        server.should_exit = True
        thread.join(timeout=15)
        logged = "".join(capfd.readouterr())
        for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
            logging.getLogger(name).handlers.clear()
    assert "GET /invite?token=[redacted]" in logged, logged[-3000:]
    assert "203.0.113.77" in logged, "the access line names the real caller"
    assert secret not in logged


def test_the_container_drops_root_before_serving_at_info_level(monkeypatch, tmp_path):
    """serve.py (the Dockerfile CMD): /data handed to archhub, root dropped, then uvicorn at info."""
    import sys
    import types
    import serve
    (tmp_path / "archhub_cloud.db").write_text("x")
    steps = []
    fake_pwd = types.SimpleNamespace(getpwnam=lambda name: types.SimpleNamespace(pw_uid=10001, pw_gid=10001))
    monkeypatch.setitem(sys.modules, "pwd", fake_pwd)
    monkeypatch.setattr(serve, "DATA", str(tmp_path))
    uid = {"now": 0}
    monkeypatch.setattr(serve.os, "getuid", lambda: uid["now"], raising=False)
    monkeypatch.setattr(serve.os, "geteuid", lambda: uid["now"], raising=False)
    monkeypatch.setattr(serve.os, "chown", lambda path, uid, gid, **kw: steps.append(("chown", uid)), raising=False)
    monkeypatch.setattr(serve.os, "setgroups", lambda groups: steps.append(("setgroups", groups)), raising=False)
    monkeypatch.setattr(serve.os, "setgid", lambda gid: steps.append(("setgid", gid)), raising=False)
    monkeypatch.setattr(serve.os, "setuid", lambda new: (steps.append(("setuid", new)), uid.update(now=new)), raising=False)
    monkeypatch.setattr(serve.os, "execvp", lambda exe, argv: steps.append(("exec", argv)))
    serve.main()
    names = [s[0] for s in steps]
    assert names.count("chown") >= 2 and names.index("setuid") < names.index("exec")
    assert max(i for i, n in enumerate(names) if n == "chown") < names.index("setuid")
    assert ("setuid", 10001) in steps and names.index("setgid") < names.index("setuid")
    argv = steps[-1][1]
    assert argv[argv.index("--log-level") + 1] == "info" and "--access-log" in argv


def test_the_website_logs_every_request_with_the_caller_and_the_same_redaction():
    """archhub.io (Caddy): a JSON access line on stdout, client_ip from Fly-Client-IP,
    and every query key it redacts is one the cloud's log redaction also hides."""
    import importlib.util
    from pathlib import Path
    import edge
    source = Path(__file__).resolve().parents[3] / "12.WEBSITE" / "build_site.py"
    spec = importlib.util.spec_from_file_location("archhub_build_site_log", source)
    site = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(site)
    caddy = site.CADDYFILE
    assert "output stdout" in caddy and "client_ip_headers Fly-Client-IP" in caddy
    assert "trusted_proxies static 172.16.0.0/12" in caddy  # Fly's proxy only, never the 6PN
    for key in site.LOG_SECRET_QUERY_KEYS:
        assert "replace %s [redacted]" % key in caddy
        assert edge.redact("/x?%s=v1" % key) == "/x?%s=[redacted]" % key, key


def test_a_traceback_carrying_a_url_is_redacted_too():
    import main  # noqa: F401
    records, done = _capture("archhub.test.redaction.exc")
    secret = secrets.token_hex(16)
    try:
        try:
            raise RuntimeError("GET https://graph.example/x?access_token=%s failed" % secret)
        except RuntimeError:
            logging.getLogger("archhub.test.redaction.exc").exception("upstream call failed")
    finally:
        done()
    text = "\n".join(records)
    assert "RuntimeError" in text and secret not in text, text


def test_a_429_still_carries_cors_for_the_website(client, monkeypatch):
    import edge
    monkeypatch.setitem(edge.LIMITS, "write", (1, 1))
    origin = {"Origin": "https://archhub.io"}
    client.post("/v1/feedback", headers=origin)
    refused = client.post("/v1/feedback", headers=origin)
    assert refused.status_code == 429
    assert refused.headers.get("access-control-allow-origin") == "https://archhub.io"
