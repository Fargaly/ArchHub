"""api.archhub.io serves no Studio: what a PC sends is never shown, and an old browser worker retires itself."""
import base64

import pytest

from tests.test_cockpit_agent import FOUNDER_EMAIL, _auth, _sign_in  # noqa: F401

PAGE = {"Accept": "text/html"}
MINE = {"Sec-Fetch-Site": "same-origin"}


@pytest.fixture(autouse=True)
def _founder(monkeypatch):
    monkeypatch.setenv("FOUNDER_EMAIL", FOUNDER_EMAIL)


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    import main
    return TestClient(main.app, raise_server_exceptions=False, base_url="https://api.archhub.io")


@pytest.mark.parametrize("path", ["/studio", "/studio/", "/studio/compiled/app.js", "/assets/x.js", "/favicon.svg",
                                  "/api/commands", "/api/universal/x", "/m"])
def test_no_account_gets_a_studio_here(client, monkeypatch, path):
    import db
    import edge
    token = _sign_in(client, monkeypatch, FOUNDER_EMAIL)
    db.device_heartbeat(db.get_user_by_email(FOUNDER_EMAIL)["id"], "pc-a", "STUDIO-PC", token)
    client.cookies.set(edge.SESSION_COOKIE, token)
    for headers in ({}, MINE, {**MINE, **PAGE}):
        r = client.get(path, headers=headers, follow_redirects=False)
        assert r.status_code == 410 and "not available" in r.text, (path, r.status_code)
        assert "storage" in r.headers["clear-site-data"] and r.headers["cache-control"] == "no-store"


def test_an_api_post_is_not_available(client):
    r = client.post("/api/session-model", json={"action": "list"}, headers={"X-ArchHub-Session": "tunnel"})
    assert r.status_code == 410 and r.json() == {"ok": False, "error": "not available"}


def test_an_older_desktop_gets_no_work_keeps_its_session_and_stores_nothing(client, monkeypatch):
    import db
    token = _sign_in(client, monkeypatch, FOUNDER_EMAIL)
    assert client.post("/v1/studio-tunnel/claim", headers=_auth(token), json={"device_id": "pc-a"}).status_code == 410
    page = base64.b64encode(b"<script>from a pc</script>").decode()
    r = client.post("/v1/studio-tunnel/sc_1/answer", headers=_auth(token), json={"status": 200, "body_b64": page})
    assert r.status_code == 410 and "from a pc" not in r.text
    with db.connect() as con:
        assert con.execute("SELECT COUNT(*) FROM sqlite_master WHERE name = 'studio_calls'").fetchone()[0] == 0
    assert client.get("/v1/me", headers=_auth(token)).status_code == 200


@pytest.mark.parametrize("path,headers", [("/studio/sw.js", {}), ("/studio/other.js", {"Service-Worker": "script"}),
                                          ("/favicon.svg", {"Service-Worker": "script"}),
                                          ("/api/x", {"Service-Worker": "script"})])
def test_a_worker_left_by_the_studio_is_replaced_by_one_that_removes_itself(client, path, headers):
    r = client.get(path, headers=headers)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/javascript")
    assert "registration.unregister()" in r.text and "caches.delete" in r.text and "fetch" not in r.text


def test_the_separate_phone_approvals_stay_gone_and_sign_in_no_longer_points_at_a_studio(client):
    assert client.get("/v1/phone/approvals").status_code == 404
    assert "/studio/" not in client.get("/signin?next=studio").text
