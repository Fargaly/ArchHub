"""Second-account sharing on the account-sync owner (F426, D-067): share by email as viewer or editor,
the grantee reads it under shared/<owner>/..., an editor's stale write never overwrites the owner's head."""
from __future__ import annotations

import base64
import gzip
import hashlib

import pytest


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    import main
    return TestClient(main.app)


def _account(email):
    import db
    user = db.get_or_create_user(email)
    return user, {"Authorization": "Bearer " + db.issue_token(user["id"])}


def _put(client, headers, path, content, base=""):
    return client.put("/v1/account-sync/item", headers=headers, json={
        "logical_path": path, "base_sha256": base, "device_id": "pc-a",
        "content_b64": base64.b64encode(gzip.compress(content)).decode()})


def _manifest(client, headers):
    return {row["logical_path"]: row for row in
            client.get("/v1/account-sync/manifest?since=0", headers=headers).json()["items"]}


def _blob(client, headers, path, sha):
    return client.get(f"/v1/account-sync/blob/{sha}", headers=headers, params={"logical_path": path})


def test_a_shared_session_reaches_the_grantee_and_only_the_grantee(client):
    owner, oh = _account("owner@share.test")
    _grantee, gh = _account("colleague@share.test")
    _other, xh = _account("stranger@share.test")
    first = _put(client, oh, "sessions/s1.archhub", b'{"id":"s1"}').json()["sha256"]
    shared = "shared/" + owner["id"] + "/sessions/s1.archhub"
    assert _blob(client, gh, shared, first).status_code == 403            # not shared yet
    granted = client.post("/v1/account-sync/share", headers=oh, json={
        "logical_path": "sessions/s1.archhub", "grantee_email": "Colleague@share.test", "role": "viewer"})
    assert granted.status_code == 200, granted.text
    row = _manifest(client, gh)[shared]
    assert row["sha256"] == first and row["role"] == "viewer" and row["owner_email"] == "owner@share.test"
    assert gzip.decompress(base64.b64decode(_blob(client, gh, shared, first).json()["content_b64"])) == b'{"id":"s1"}'
    assert shared not in _manifest(client, xh) and _blob(client, xh, shared, first).status_code == 403
    assert _put(client, gh, shared, b'{"id":"s1","x":1}', base=first).status_code == 403   # a viewer cannot write


def test_an_editor_writes_on_the_head_and_a_stale_write_keeps_both(client):
    owner, oh = _account("owner2@share.test")
    _grantee, gh = _account("editor@share.test")
    first = _put(client, oh, "sessions/s2.archhub", b'{"id":"s2","v":1}').json()["sha256"]
    client.post("/v1/account-sync/share", headers=oh, json={
        "logical_path": "sessions/s2.archhub", "grantee_email": "editor@share.test", "role": "editor"})
    shared = "shared/" + owner["id"] + "/sessions/s2.archhub"
    edited = _put(client, gh, shared, b'{"id":"s2","v":2}', base=first)
    assert edited.status_code == 200, edited.text
    second = hashlib.sha256(b'{"id":"s2","v":2}').hexdigest()
    assert _manifest(client, oh)["sessions/s2.archhub"]["sha256"] == second       # the owner sees the edit
    # The owner moves on; the editor's next write still names the old head: refused, owner's head kept.
    third = _put(client, oh, "sessions/s2.archhub", b'{"id":"s2","v":3}', base=second).json()["sha256"]
    stale = _put(client, gh, shared, b'{"id":"s2","v":"editor"}', base=second)
    assert stale.status_code == 409 and stale.json() == {"error": "account_share_conflict", "head_sha256": third}
    assert _manifest(client, oh)["sessions/s2.archhub"]["sha256"] == third


def test_a_removed_share_is_a_tombstone_and_closes_reads(client):
    owner, oh = _account("owner3@share.test")
    _grantee, gh = _account("gone@share.test")
    sha = _put(client, oh, "sessions/s3.archhub", b'{"id":"s3"}').json()["sha256"]
    body = {"logical_path": "sessions/s3.archhub", "grantee_email": "gone@share.test", "role": "editor"}
    client.post("/v1/account-sync/share", headers=oh, json=body)
    assert client.request("DELETE", "/v1/account-sync/share", headers=oh, json=body).status_code == 200
    shared = "shared/" + owner["id"] + "/sessions/s3.archhub"
    assert _manifest(client, gh)[shared]["deleted"] is True
    assert _blob(client, gh, shared, sha).status_code == 403


def test_only_an_owners_existing_session_can_be_shared(client):
    _owner, oh = _account("owner4@share.test")
    _put(client, oh, "settings/preferences.json", b'{"a":1}')
    for path, email, role, code in (("settings/preferences.json", "x@share.test", "viewer", 400),
                                    ("sessions/none.archhub", "x@share.test", "viewer", 404),
                                    ("sessions/none.archhub", "owner4@share.test", "viewer", 400),
                                    ("sessions/none.archhub", "x@share.test", "admin", 400)):
        answer = client.post("/v1/account-sync/share", headers=oh,
                             json={"logical_path": path, "grantee_email": email, "role": role})
        assert answer.status_code == code, (path, answer.text)
    assert client.post("/v1/account-sync/share", json={}).status_code == 401
