"""BABOOM site guests get real answers before sign-in (founder 2026-12-23), only through the chat box's key,
on one shared free-tier actor."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", str(tmp_path / "t.db"))
    import importlib
    import config, db, proxy, main
    for m in (config, db, proxy):
        importlib.reload(m)
    db.init_schema()
    monkeypatch.setattr(main, "db", db)
    monkeypatch.setattr(main, "proxy", proxy)
    monkeypatch.setattr("config.FREE_DEFAULT_ENABLED", True)
    monkeypatch.setattr("config.FREE_PROVIDER", "groq")
    monkeypatch.setattr("config.FREE_PROVIDER_BASE_URL", "https://api.groq.com/openai/v1")
    monkeypatch.setattr("config.ARCHHUB_FREE_MODEL", "llama-3.3-70b-versatile")
    monkeypatch.setattr("config.FREE_PROVIDER_API_KEY", "free-server-key")
    monkeypatch.setattr("config.NVIDIA_API_KEY", "")
    monkeypatch.setattr("config.GOOGLE_API_KEY", "")
    seen = []

    async def fake_free(model, body):
        seen.append(body)
        yield b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n'
    monkeypatch.setattr("proxy._stream_free", fake_free)
    c = TestClient(main.app)
    c.seen = seen
    return c


ASK = {"messages": [{"role": "user", "content": "hello"}], "max_tokens": 99999}


def test_no_key_configured_means_no_route(client, monkeypatch):
    monkeypatch.delenv("BABOOM_GUEST_KEY", raising=False)
    assert client.post("/v1/guest/chat/completions", json=ASK, headers={"X-Guest-Key": "x"}).status_code == 404


def test_wrong_or_missing_key_refused(client, monkeypatch):
    monkeypatch.setenv("BABOOM_GUEST_KEY", "right-key")
    assert client.post("/v1/guest/chat/completions", json=ASK, headers={"X-Guest-Key": "wrong"}).status_code == 404
    assert client.post("/v1/guest/chat/completions", json=ASK).status_code == 404


def test_right_key_gets_a_free_answer_with_capped_length(client, monkeypatch):
    monkeypatch.setenv("BABOOM_GUEST_KEY", "right-key")
    r = client.post("/v1/guest/chat/completions", json=ASK, headers={"X-Guest-Key": "right-key"})
    assert r.status_code == 200 and "hi" in r.text
    assert r.headers.get("X-ArchHub-Tier") == "free-default"
    assert client.seen[-1]["max_tokens"] == 1500


def test_guests_are_bounded_by_the_daily_free_cap_not_the_trial_quota(client, monkeypatch):
    import main
    monkeypatch.setenv("BABOOM_GUEST_KEY", "right-key")
    monkeypatch.setattr("config.FREE_DAILY_CAP_PER_USER", 3)
    guest = main.db.get_or_create_user(main.GUEST_EMAIL)
    with main.db.connect() as con:
        con.execute("UPDATE users SET msg_used = msg_limit WHERE id = ?", (guest["id"],))
    codes = [client.post("/v1/guest/chat/completions", json=ASK, headers={"X-Guest-Key": "right-key"}).status_code
             for _ in range(4)]
    assert codes == [200, 200, 200, 402], codes

def test_the_baboom_site_server_reaches_guest_chat_with_no_cookie_and_no_origin(client, monkeypatch):
    """The site's own server calls this for a signed-out visitor and names itself by its key alone. A browser page
    never does, so the page-origin rule neither helps nor stops it, and no account cookie matters to it."""
    import edge
    monkeypatch.setenv("BABOOM_GUEST_KEY", "right-key")

    def ask(headers):
        return client.post("/v1/guest/chat/completions", json=ASK, headers=headers).status_code
    key = {"X-Guest-Key": "right-key"}
    assert ask(key) == 200
    assert ask({**key, "Origin": "https://baboom.archhub.io", "Sec-Fetch-Site": "same-site"}) == 200
    assert ask({**key, "Cookie": edge.SESSION_COOKIE + "=stale"}) == 200
    assert ask({"Origin": "https://baboom.archhub.io"}) == 404
