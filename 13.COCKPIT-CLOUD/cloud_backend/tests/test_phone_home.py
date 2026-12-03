"""ArchHub on any device (phone train T2): the account's own Studio, carried from one of its PCs."""
import base64
import json
import threading
import time

import pytest

from tests.test_cockpit_agent import FOUNDER_EMAIL, _auth, _sign_in  # noqa: F401


@pytest.fixture(autouse=True)
def _founder(monkeypatch):
    import studio_tunnel
    monkeypatch.setenv("FOUNDER_EMAIL", FOUNDER_EMAIL)
    monkeypatch.setattr(studio_tunnel, "_CALLS", {}, raising=False)  # in-flight calls live in memory: each test starts with none


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    import main
    return TestClient(main.app, raise_server_exceptions=False, base_url="https://api.archhub.io")


def _pc(client, token, device, answer, *, calls=1):
    """One of the account's PCs: long-polls for Studio requests addressed to it and answers them."""
    seen = []

    def run():
        while len(seen) < calls:
            got = client.post("/v1/studio-tunnel/claim", headers=_auth(token), json={"device_id": device, "wait_s": 3})
            call = got.json().get("call")
            if not call:
                continue
            seen.append(call)
            status, headers, body = answer(call)
            client.post("/v1/studio-tunnel/%s/answer" % call["id"], headers=_auth(token),
                        json={"status": status, "headers": headers, "body_b64": base64.b64encode(body).decode()})
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return seen, thread


def _online(token, *pcs):
    import db
    user = db.get_user_by_email(FOUNDER_EMAIL)
    for device, name in pcs:
        db.device_heartbeat(user["id"], device, name, token)


def test_the_studio_opens_from_the_pc_that_is_online_and_no_secret_or_cookie_travels(client, monkeypatch):
    token = _sign_in(client, monkeypatch, FOUNDER_EMAIL)
    _online(token, ("pc-a", "STUDIO-PC"))
    seen, pc = _pc(client, token, "pc-a", lambda call: (200, {"Content-Type": "text/html; charset=utf-8",
                                                              "Set-Cookie": "archhub_studio=pc-secret"},
                                                       b"<!doctype html><title>ArchHub</title>"))
    client.cookies.set("archhub_session", token)
    r = client.get("/studio/")
    pc.join(5)
    assert r.status_code == 200 and "<title>ArchHub</title>" in r.text
    assert "set-cookie" not in {k.lower() for k in r.headers}  # the PC's own cookie never reaches the browser
    assert seen[0]["method"] == "GET" and seen[0]["path"] == "/studio/"
    assert token not in json.dumps(seen[0]["headers"])  # the account session stays in the cloud


def test_an_api_post_is_carried_with_its_studio_headers_and_body(client, monkeypatch):
    token = _sign_in(client, monkeypatch, FOUNDER_EMAIL)
    _online(token, ("pc-a", "STUDIO-PC"))
    seen, pc = _pc(client, token, "pc-a", lambda call: (200, {"Content-Type": "application/json"},
                                                       json.dumps({"ok": True, "echo": base64.b64decode(
                                                           call["body_b64"]).decode()}).encode()))
    client.cookies.set("archhub_session", token)
    r = client.post("/api/session-model", content=b'{"action":"list"}', headers={
        "X-ArchHub-Session": "tunnel", "X-ArchHub-CSRF": "tunnel", "Content-Type": "application/json"})
    pc.join(5)
    assert r.json() == {"ok": True, "echo": '{"action":"list"}'}, r.text
    assert seen[0]["headers"]["x-archhub-session"] == "tunnel"


def test_a_cross_site_post_without_the_studio_header_is_refused(client, monkeypatch):
    token = _sign_in(client, monkeypatch, FOUNDER_EMAIL)
    client.cookies.set("archhub_session", token)
    assert client.post("/api/session-model", json={"action": "list"}).status_code == 403


def test_signed_out_goes_to_sign_in_and_back_to_the_studio(client):
    r = client.get("/studio/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/signin?next=studio"
    assert client.post("/api/x", headers={"X-ArchHub-Session": "tunnel"}).status_code == 401
    assert "https://api.archhub.io/studio/" in client.get("/signin?next=studio").text
    # The separate phone page is gone: its link opens the one Studio.
    assert client.get("/m", follow_redirects=False).headers["location"] == "/studio/"
    assert client.get("/v1/phone/approvals").status_code == 404


def test_each_pc_gets_only_its_own_requests_and_pc_picks_it(client, monkeypatch):
    token = _sign_in(client, monkeypatch, FOUNDER_EMAIL)
    _online(token, ("pc-a", "STUDIO-PC"), ("pc-b", "LAPTOP"))
    wrong, a = _pc(client, token, "pc-a", lambda call: (200, {}, b"A"))
    seen, b = _pc(client, token, "pc-b", lambda call: (200, {}, b"B"))
    client.cookies.set("archhub_session", token)
    r = client.get("/studio/?pc=pc-b")
    b.join(5)
    assert r.text == "B" and not wrong and "archhub_pc=pc-b" in r.headers.get("set-cookie", "")


def test_no_pc_online_says_so_and_leaves_nothing_queued(client, monkeypatch):
    import studio_tunnel
    token = _sign_in(client, monkeypatch, FOUNDER_EMAIL)
    client.cookies.set("archhub_session", token)
    assert "not open on any of your PCs" in client.get("/studio/").text
    _online(token, ("pc-a", "STUDIO-PC"))
    monkeypatch.setattr(studio_tunnel, "WAIT_S", 0.3)
    r = client.get("/api/universal/x", headers={"X-ArchHub-Session": "tunnel"})
    assert r.status_code == 503 and r.json()["ok"] is False and r.headers["x-archhub-pc"] == "offline"
    assert studio_tunnel._CALLS == {}


def test_another_account_cannot_claim_or_answer(client, monkeypatch):
    token = _sign_in(client, monkeypatch, FOUNDER_EMAIL)
    other = _sign_in(client, monkeypatch, "someone@example.test")
    _online(token, ("pc-a", "STUDIO-PC"))
    import studio_tunnel
    call = studio_tunnel._queue(FOUNDER_EMAIL, "pc-a", "GET", "/studio/", {}, b"")
    assert client.post("/v1/studio-tunnel/claim", headers=_auth(other),
                       json={"device_id": "pc-a", "wait_s": 0}).status_code == 403
    assert client.post("/v1/studio-tunnel/%s/answer" % call, headers=_auth(other),
                       json={"status": 200, "body_b64": ""}).json()["ok"] is False


def test_a_claim_is_bound_to_the_session_that_registered_that_pc(client, monkeypatch):
    """Security review finding 3: a caller-supplied device id is not enough; it must be this session's own PC."""
    token = _sign_in(client, monkeypatch, FOUNDER_EMAIL)
    second = _sign_in(client, monkeypatch, FOUNDER_EMAIL)  # same account, another session (another PC or a thief)
    _online(token, ("pc-a", "STUDIO-PC"))
    import studio_tunnel
    studio_tunnel._queue(FOUNDER_EMAIL, "pc-a", "GET", "/studio/", {}, b"")
    for session, device in ((second, "pc-a"), (token, "pc-unknown")):
        r = client.post("/v1/studio-tunnel/claim", headers=_auth(session), json={"device_id": device, "wait_s": 0})
        assert r.status_code == 403 and r.json()["detail"] == "device_not_bound_to_this_session"
    assert client.post("/v1/studio-tunnel/claim", headers=_auth(token),
                       json={"device_id": "pc-a", "wait_s": 0}).json()["call"]["path"] == "/studio/"


def test_request_bodies_never_reach_a_database_or_file(client, monkeypatch, tmp_path):
    """Security review finding 2: a credential POST is relayed in memory only, and gone once answered."""
    import config
    import studio_tunnel
    token = _sign_in(client, monkeypatch, FOUNDER_EMAIL)
    _online(token, ("pc-a", "STUDIO-PC"))
    marker = b"credential-marker-" + b"7" * 24
    seen, pc = _pc(client, token, "pc-a", lambda call: (403, {"Content-Type": "application/json"}, b'{"ok":false}'))
    client.cookies.set("archhub_session", token)
    client.post("/api/universal/social-credential", content=b'{"token":"' + marker + b'"}',
                headers={"X-ArchHub-Session": "tunnel", "Content-Type": "application/json"})
    pc.join(5)
    assert base64.b64decode(seen[0]["body_b64"]).count(marker) == 1, seen  # the PC got it (and refuses it there)
    assert studio_tunnel._CALLS == {}
    from pathlib import Path
    stored = [p for p in [Path(config.DATABASE_URL)] + list(Path(config.DATABASE_URL).parent.rglob("*")) if p.is_file()]
    assert stored and not any(marker in p.read_bytes() for p in stored)
