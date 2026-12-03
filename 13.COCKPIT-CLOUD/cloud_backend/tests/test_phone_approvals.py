"""Approve on phone (res-094 brief A): the phone page lists and answers the account's Ask cards through its running
app over the existing relay queue; the cloud stores no card and no decision."""
import json
import threading
import time

import pytest

from tests.test_cockpit_agent import FOUNDER_EMAIL, _auth, _sign_in  # noqa: F401


@pytest.fixture(autouse=True)
def _founder(monkeypatch):
    monkeypatch.setenv("FOUNDER_EMAIL", FOUNDER_EMAIL)


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    import main
    return TestClient(main.app, raise_server_exceptions=False)


def _app_answers(answer, account=FOUNDER_EMAIL):
    """The account's running app: claim the next approval-call (only its own account's) and answer it."""
    seen = {}

    def run():
        import db
        for _ in range(30):
            time.sleep(0.2)
            task = db.claim_next_agent_task(claimed_by="archhub-app", creators=(account,), kinds=("approval-call",))
            if task:
                seen["task"] = task
                db.finish_agent_task(task["id"], ok=True, result=json.dumps(answer(json.loads(task["directive"]))))
                return
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return seen, thread


CARD = {"id": "ask-1", "digest": "d1", "title": "Send email", "who": "Claude Code", "summary": "To the client",
        "session": "Tender pack", "where": "Tower A", "secondsLeft": 90}


def test_the_phone_lists_the_cards_its_app_holds_with_the_web_session_cookie(client, monkeypatch):
    token = _sign_in(client, monkeypatch, FOUNDER_EMAIL)
    seen, thread = _app_answers(lambda request: {"armed": True, "away": True, "cards": [CARD]})
    client.cookies.set("archhub_session", token)
    r = client.get("/v1/phone/approvals")
    thread.join(8)
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "armed": True, "away": True, "cards": [CARD]}
    request = json.loads(seen["task"]["directive"])
    assert request == {"account": FOUNDER_EMAIL, "method": "list", "params": {}}
    assert seen["task"]["created_by"] == FOUNDER_EMAIL


def test_approve_on_the_phone_goes_to_the_app_as_the_exact_card_and_digest(client, monkeypatch):
    token = _sign_in(client, monkeypatch, FOUNDER_EMAIL)
    seen, thread = _app_answers(lambda request: {"id": request["params"]["id"], "status": "approved"})
    r = client.patch("/v1/phone/approvals", headers=_auth(token),
                     json={"id": "ask-1", "digest": "d1", "decision": "approve"})
    thread.join(8)
    assert r.json() == {"ok": True, "id": "ask-1", "status": "approved"}, r.text
    assert json.loads(seen["task"]["directive"])["params"] == {"id": "ask-1", "digest": "d1", "decision": "approve"}


def test_only_approve_or_deny_and_never_a_cookie_post(client, monkeypatch):
    token = _sign_in(client, monkeypatch, FOUNDER_EMAIL)
    bad = client.patch("/v1/phone/approvals", headers=_auth(token), json={"id": "ask-1", "digest": "d1", "decision": "run"})
    assert bad.status_code == 422
    assert client.post("/v1/phone/approvals", json={"id": "a", "digest": "d", "decision": "approve"}).status_code == 405
    assert client.get("/v1/phone/approvals").status_code == 401


def test_no_running_app_says_the_pc_is_offline_and_leaves_nothing_queued(client, monkeypatch):
    import app_relay
    import db
    token = _sign_in(client, monkeypatch, FOUNDER_EMAIL)
    monkeypatch.setattr(app_relay, "wait_for", lambda task_id, wait_s=None: db.get_agent_task(task_id))
    r = client.get("/v1/phone/approvals", headers=_auth(token))
    assert r.json()["ok"] is False and "not open" in r.json()["message"], r.text
    assert db.claim_next_agent_task(claimed_by="late-app", creators=(FOUNDER_EMAIL,), kinds=("approval-call",)) is None


def test_the_phone_page_is_the_designed_approve_card_and_sign_in_returns_to_it(client):
    page = client.get("/m")
    assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
    assert "Needs your approval" in page.text and "Approve" in page.text and "Reject" in page.text
    assert "/signin?next=phone" in page.text
    assert "https://api.archhub.io/m" in client.get("/signin?next=phone").text
