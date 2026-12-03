"""Stripe webhook replay: test-mode event payloads, signed exactly as Stripe
signs them (t=<ts>,v1=HMAC-SHA256), posted to the real route. Nothing is
mocked between the HTTP request and the database except the network-free
stripe secret key.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from pathlib import Path
from unittest.mock import patch

import pytest

FIXTURES = json.loads((Path(__file__).parent / "fixtures" / "stripe-webhook-replay.json").read_text("utf-8"))
SECRET = "whsec_test_replay"


@pytest.fixture
def client(monkeypatch):
    import config
    from fastapi.testclient import TestClient
    import main
    monkeypatch.setattr(config, "STRIPE_SECRET_KEY", "sk_test_replay")
    monkeypatch.setattr(config, "STRIPE_WEBHOOK_SECRET", SECRET)
    return TestClient(main.app, raise_server_exceptions=False)


def _post(client, name: str, user_id: str):
    body = json.dumps(FIXTURES[name]).replace("{USER}", user_id).encode()
    ts = int(time.time())
    sig = hmac.new(SECRET.encode(), b"%d." % ts + body, hashlib.sha256).hexdigest()
    return client.post("/v1/webhooks/stripe", content=body,
                       headers={"stripe-signature": "t=%d,v1=%s" % (ts, sig),
                                "content-type": "application/json"})


def test_an_unpaid_checkout_grants_nothing_until_the_async_payment_succeeds(client):
    import db
    u = db.get_or_create_user("replay-pack@example.com")
    r = _post(client, "pack_unpaid", u["id"])
    assert r.status_code == 200, r.text
    assert db.credit_balance(user_id=u["id"]) == 0
    r = _post(client, "pack_async_succeeded", u["id"])
    assert r.status_code == 200 and r.json()["granted"] is True
    assert db.credit_balance(user_id=u["id"]) == 1000
    _post(client, "pack_async_succeeded", u["id"])            # Stripe redelivery
    assert db.credit_balance(user_id=u["id"]) == 1000


def test_a_failed_grant_answers_500_so_stripe_retries(client):
    import db
    u = db.get_or_create_user("replay-fail@example.com")
    with patch("billing.db.grant_credits", side_effect=RuntimeError("disk full")):
        r = _post(client, "pack_async_succeeded", u["id"])
    assert r.status_code == 500
    r = _post(client, "pack_async_succeeded", u["id"])        # the retry lands
    assert r.status_code == 200 and db.credit_balance(user_id=u["id"]) == 1000


def test_past_due_and_a_late_update_after_cancel_keep_no_paid_plan(client):
    import db
    u = db.get_or_create_user("replay-sub@example.com")
    assert _post(client, "sub_active", u["id"]).status_code == 200
    assert db.get_user_by_email("replay-sub@example.com")["plan"] == "solo"
    assert _post(client, "sub_past_due", u["id"]).status_code == 200
    assert db.get_user_by_email("replay-sub@example.com")["plan"] == "trial"
    _post(client, "sub_active", u["id"])
    _post(client, "sub_deleted", u["id"])
    assert _post(client, "sub_late_updated_canceled", u["id"]).status_code == 200
    assert db.get_user_by_email("replay-sub@example.com")["plan"] == "trial"
