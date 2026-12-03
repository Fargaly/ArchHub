"""Account sync upload limits: a gzip bomb is refused without inflating it,
and one account's stored versions are capped (refused, never deleted)."""
from __future__ import annotations

import base64
import gzip
import tracemalloc

import pytest


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    import main
    return TestClient(main.app)


def _token(email: str) -> str:
    import db
    return db.issue_token(db.get_or_create_user(email)["id"])


def _put(client, token, path, packed: bytes):
    return client.put("/v1/account-sync/item", headers={"Authorization": "Bearer " + token},
                      json={"logical_path": path, "base_sha256": "", "device_id": "pc-a",
                            "content_b64": base64.b64encode(packed).decode()})


def test_a_gzip_bomb_is_refused_without_inflating_it(client):
    bomb = gzip.compress(b"\0" * (96 * 1024 * 1024), compresslevel=9)   # ~96 KB on the wire
    token = _token("bomb@sync.test")
    tracemalloc.start()
    try:
        answer = _put(client, token, "notes/bomb.txt", bomb)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert answer.status_code == 413
    assert answer.json()["detail"] == "account_sync_item_too_large"
    assert peak < 32 * 1024 * 1024, peak        # the 96 MB never sat in memory


def test_a_normal_item_still_round_trips(client):
    token = _token("normal@sync.test")
    answer = _put(client, token, "notes/a.txt", gzip.compress(b"hello"))
    assert answer.status_code == 200, answer.text
    assert _put(client, token, "notes/b.txt", b"not gzip").status_code == 400


def test_a_full_account_refuses_new_versions_and_keeps_every_old_one(client, monkeypatch):
    import account_sync
    import db
    monkeypatch.setattr(account_sync, "_MAX_ACCOUNT_BYTES", 10)
    token = _token("full@sync.test")
    first = _put(client, token, "notes/a.txt", gzip.compress(b"version one " * 20))
    assert first.status_code == 200
    refused = _put(client, token, "notes/a.txt", gzip.compress(b"version two " * 20))
    assert refused.status_code == 413 and refused.json()["detail"] == "account_sync_storage_full"
    uid = db.user_for_token(token)["id"]
    assert account_sync.read_item(uid, "notes/a.txt")[1] == b"version one " * 20
    # The same bytes again add no new version, so they are not refused.
    assert _put(client, token, "notes/a.txt", gzip.compress(b"version one " * 20)).status_code == 200


def test_the_wrap_key_is_per_account_stable_and_never_cached(client):
    first, second = _token("wrap-a@sync.test"), _token("wrap-b@sync.test")
    one = client.post("/v1/account-sync/wrap-key", headers={"Authorization": "Bearer " + first})
    again = client.post("/v1/account-sync/wrap-key", headers={"Authorization": "Bearer " + first})
    other = client.post("/v1/account-sync/wrap-key", headers={"Authorization": "Bearer " + second})
    assert one.status_code == 200 and one.headers["cache-control"] == "no-store"
    assert len(base64.b64decode(one.json()["key_b64"])) == 32
    assert one.json()["key_b64"] == again.json()["key_b64"] != other.json()["key_b64"]
    assert client.post("/v1/account-sync/wrap-key").status_code == 401
