"""ArchHub with no PC online (T3/T4): the Studio shell the PC last served is kept per account without its session
secrets and served when no PC answers; chat answers on the cloud model and says that changes wait for a PC."""
import json

import pytest
from starlette.requests import Request

HTML = (b'<!doctype html><script>window.ARCHHUB_AUTHORITY = null; window.ARCHHUB_BOOT = '
        b'{"token": "tunnel", "csrf": "tunnel", "dock_layout": {"a": "};"}};(function(){})();</script>')


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    import main
    return TestClient(main.app, raise_server_exceptions=False)


def _user(email="a@offline.test"):
    import db
    user = db.get_or_create_user(email)
    return user, db.issue_token(user["id"])


def _get(path):
    return Request({"type": "http", "method": "GET", "path": path, "query_string": b"", "headers": []})


def test_the_kept_shell_has_no_session_secret_and_serves_offline():
    import offline_studio
    user, _ = _user()
    assert offline_studio.keep(user, "GET", "/studio/", 200, {"Content-Type": "text/html; charset=utf-8"}, HTML)
    assert offline_studio.keep(user, "GET", "/studio/compiled/app.js?v=1", 200, {"content-type": "text/javascript"}, b"app()")
    page = offline_studio.serve(user, _get("/studio"))
    assert page is not None and page.headers["X-ArchHub-PC"] == "offline"
    assert b'window.ARCHHUB_BOOT = {"offline":true};(function(){})()' in page.body and b"tunnel" not in page.body
    assert "frame-ancestors 'none'" in page.headers["Content-Security-Policy"]
    assert offline_studio.serve(user, _get("/studio/compiled/app.js")).body == b"app()"
    other, _ = _user("b@offline.test")
    assert offline_studio.serve(other, _get("/studio")) is None   # one account's shell never serves another


def test_only_successful_studio_files_are_kept():
    import offline_studio
    user, _ = _user()
    js = {"content-type": "text/javascript"}
    assert not offline_studio.keep(user, "GET", "/api/universal/canvas", 200, {"content-type": "application/json"}, b"{}")
    assert not offline_studio.keep(user, "POST", "/studio/x.js", 200, js, b"x")
    assert not offline_studio.keep(user, "GET", "/studio/x.js", 404, js, b"x")
    assert not offline_studio.keep(user, "GET", "/studio/../etc", 200, js, b"x")
    assert not offline_studio.keep(user, "GET", "/studio/", 200, {"content-type": "text/html"}, b"<html>no boot</html>")
    assert offline_studio.serve(user, _get("/studio/x.js")) is None
    # the command registry the Studio reads before its first frame is kept; other API answers never are
    assert offline_studio.keep(user, "GET", "/api/commands", 200, {"content-type": "application/json"}, b'{"ok":true}')
    assert offline_studio.serve(user, _get("/api/commands")).body == b'{"ok":true}'


def test_a_new_shell_replaces_files_nothing_points_at_when_the_store_is_full(monkeypatch):
    import offline_studio
    user, _ = _user()
    js = {"content-type": "text/javascript"}
    monkeypatch.setattr(offline_studio, "SHELL_LIMIT", 10)
    offline_studio.keep(user, "GET", "/studio/a.js", 200, js, b"version-1")
    offline_studio.keep(user, "GET", "/studio/a.js", 200, js, b"version-2")
    root = offline_studio._shell_root(user)
    assert sorted(p.name for p in root.iterdir() if p.name != "index.json") == [
        __import__("hashlib").sha256(b"version-2").hexdigest()]


def test_offline_chat_is_the_cloud_model_and_says_changes_wait_for_a_pc(client, monkeypatch):
    import proxy
    from fastapi.responses import StreamingResponse
    asked = []

    async def cloud(*, user, body):
        asked.append((user["email"], body))

        async def stream():
            yield b'data: {"choices":[{"delta":{"content":"cloud answer"}}]}\n\ndata: [DONE]\n\n'
        return StreamingResponse(stream(), media_type="text/event-stream")
    monkeypatch.setattr(proxy, "chat_completions", cloud)
    _, token = _user()
    answer = client.patch("/v1/offline/chat", headers={"Authorization": "Bearer " + token},
                          json={"text": "still there?", "history": [{"role": "user", "content": "hi"}]})
    assert answer.status_code == 200 and answer.headers["X-ArchHub-PC"] == "offline" and "cloud answer" in answer.text
    email, body = asked[0]
    assert email == "a@offline.test" and body["model"] == "auto" and body["stream"] is True
    assert body["messages"][1:] == [{"role": "user", "content": "hi"}, {"role": "user", "content": "still there?"}]
    assert "waits until ArchHub is open on a PC" in body["messages"][0]["content"]


def test_offline_chat_needs_the_account(client):
    assert client.patch("/v1/offline/chat", json={"text": "hi"}).status_code == 401
    assert client.post("/v1/offline/chat", json={"text": "hi"}).status_code == 405   # no cookie-POST route (CSRF)


def test_through_the_tunnel_the_pc_shell_is_kept_and_served_when_no_pc_answers(monkeypatch):
    """studio_tunnel.carry() keeps what the PC served; with no PC online the same Studio opens offline."""
    from fastapi.testclient import TestClient
    import main
    import studio_tunnel
    from tests.test_cockpit_agent import FOUNDER_EMAIL, _sign_in
    from tests.test_phone_home import _online, _pc
    monkeypatch.setenv("FOUNDER_EMAIL", FOUNDER_EMAIL)
    client = TestClient(main.app, raise_server_exceptions=False, base_url="https://api.archhub.io")
    token = _sign_in(client, monkeypatch, FOUNDER_EMAIL)
    _online(token, ("pc-a", "STUDIO-PC"))
    files = {"/studio/": ("text/html; charset=utf-8", HTML), "/studio/compiled/app.js": ("text/javascript", b"app()")}
    seen, pc = _pc(client, token, "pc-a", lambda call: (200, {"Content-Type": files[call["path"]][0]},
                                                       files[call["path"]][1]), calls=2)
    client.cookies.set("archhub_session", token)
    assert client.get("/studio/").status_code == 200 and client.get("/studio/compiled/app.js").text == "app()"
    pc.join(5)
    monkeypatch.setattr(studio_tunnel, "_pick_pc", lambda request, user: "")   # the PC is switched off
    page = client.get("/studio/")
    assert page.status_code == 200 and page.headers["x-archhub-pc"] == "offline"
    assert '{"offline":true}' in page.text and "tunnel" not in page.text
    assert client.get("/studio/compiled/app.js").text == "app()"
    api = client.get("/api/universal/canvas")   # anything else says no PC is online
    assert api.status_code == 503 and api.headers["x-archhub-pc"] == "offline"
