"""Web Push to the account's phones (phone train T2): RFC 8291 encryption, VAPID, push-service hosts only, no private
folder in a note, and a task that finishes on any PC pushed once."""
import base64
import gzip
import hashlib
import json
import time

import pytest

from tests.test_cockpit_agent import FOUNDER_EMAIL, _auth, _sign_in  # noqa: F401

# RFC 8291 Appendix A, the published example (public test values, not secrets).
RFC = {
    "as_private": "yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw",  # gitleaks:allow
    "ua_public": "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
    "auth": "BTBZMqHH6r4Tts7J_aSIgg",  # gitleaks:allow
    "salt": "DGv6ra1nlYgDCS1FRnbzlw",
    "body": ("DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru"
             "3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN"),
    "plain": "When I grow up, I want to be a watermelon",
}


def _b64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


@pytest.fixture(autouse=True)
def _founder(monkeypatch):
    monkeypatch.setenv("FOUNDER_EMAIL", FOUNDER_EMAIL)


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    import main
    return TestClient(main.app, raise_server_exceptions=False)


def test_web_push_encryption_is_rfc_8291():
    import phone_push
    body = phone_push.encrypt(RFC["plain"].encode(), _b64(RFC["ua_public"]), _b64(RFC["auth"]),
                              sender_private=_b64(RFC["as_private"]), salt=_b64(RFC["salt"]))
    assert base64.urlsafe_b64encode(body).rstrip(b"=").decode() == RFC["body"]


def test_the_phone_subscribes_and_a_note_is_pushed_signed_and_without_private_text(client, monkeypatch):
    import phone_push
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
    token = _sign_in(client, monkeypatch, FOUNDER_EMAIL)
    sent = []
    monkeypatch.setattr(phone_push, "_post", lambda url, headers, body: sent.append((url, headers, body)) or 201)
    key = client.get("/v1/phone/push-key", headers=_auth(token)).json()["key"]
    assert len(_b64(key)) == 65
    sub = {"endpoint": "https://fcm.googleapis.com/fcm/send/abc",
           "keys": {"p256dh": RFC["ua_public"], "auth": RFC["auth"]}}
    client.cookies.set("__Host-archhub_session", token)  # the phone's own page: PATCH takes the session cookie
    page = {"Origin": str(client.base_url).rstrip("/")}
    assert client.patch("/v1/phone/push", json={"subscription": sub}, headers=page).json() == {"ok": True, "phones": 1}
    bad = dict(sub, endpoint="https://evil.example/collect")
    assert client.patch("/v1/phone/push", json={"subscription": bad}, headers=page).status_code == 422
    client.cookies.clear()
    assert client.post("/v1/phone/notify", json={"kind": "needs", "title": "x"}).status_code == 401
    r = client.post("/v1/phone/notify", headers=_auth(token), json={"kind": "needs", "title": "Send to client"})
    assert r.json() == {"ok": True, "sent": 1}, r.text
    url, headers, body = sent[0]
    assert url == sub["endpoint"] and headers["Content-Encoding"] == "aes128gcm" and body[16:20] == b"\x00\x00\x10\x00"
    jwt = headers["Authorization"].split("t=")[1].split(",")[0]
    head, claims, sig = jwt.split(".")
    assert json.loads(_b64(claims))["aud"] == "https://fcm.googleapis.com" and headers["Authorization"].endswith("k=" + key)
    raw = _b64(sig)
    public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), _b64(key))
    public.verify(encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")),
                  (head + "." + claims).encode(), ec.ECDSA(hashes.SHA256()))  # a push service accepts this JWT
    assert "20.CLIENTS" not in json.dumps(phone_push.notification({"kind": "needs", "title": "C:/x/20.CLIENTS/a"}))


def test_a_gone_phone_is_dropped(client, monkeypatch):
    import db
    import phone_push
    token = _sign_in(client, monkeypatch, FOUNDER_EMAIL)
    sub = {"endpoint": "https://fcm.googleapis.com/fcm/send/old", "keys": {"p256dh": RFC["ua_public"], "auth": RFC["auth"]}}
    client.patch("/v1/phone/push", headers=_auth(token), json={"subscription": sub})
    monkeypatch.setattr(phone_push, "_post", lambda url, headers, body: 410)
    user = db.get_user_by_email(FOUNDER_EMAIL)
    assert phone_push.notify(user["id"], {"kind": "needs", "title": "x"}) == 0
    assert phone_push.subscriptions(user["id"]) == []


def _put_task(client, token, record):
    body = json.dumps(record).encode()
    r = client.put("/v1/account-sync/item", headers=_auth(token), json={
        "logical_path": "tasks/%s.json" % record["id"], "base_sha256": "", "device_id": "pc-a",
        "content_b64": base64.b64encode(gzip.compress(body)).decode()})
    assert r.status_code == 200, r.text


def test_a_task_finishing_on_a_pc_pushes_once(client, monkeypatch):
    import phone_push
    token = _sign_in(client, monkeypatch, FOUNDER_EMAIL)
    pushed = []
    monkeypatch.setattr(phone_push, "notify", lambda user_id, note: pushed.append(note) or 0)
    _put_task(client, token, {"id": "t9", "title": "Sheet register", "status": "open"})
    _put_task(client, token, {"id": "t9", "title": "Sheet register", "status": "done"})
    _put_task(client, token, {"id": "t9", "title": "Sheet register", "status": "done", "result": "again"})
    deadline = time.time() + 3
    while time.time() < deadline and not pushed:
        time.sleep(0.05)
    time.sleep(0.3)
    assert pushed == [{"kind": "done", "title": "Sheet register"}]
