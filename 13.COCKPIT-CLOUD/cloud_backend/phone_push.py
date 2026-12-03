"""Notifications on the account's phones: standard Web Push (RFC 8030 / 8291 / 8292), no paid service.

The phone's browser subscribes once (Settings > Connections > Phone and cloud on the phone); the subscription is kept
sealed beside that account's synced items. A PC of the account says "something needs you"; a task that finishes arrives
through account sync. The note carries a short title only: client and personal folders never appear in it.
"""
from __future__ import annotations

import base64
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import urlparse

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import JSONResponse

router = APIRouter(tags=["phone-push"])

PUSH_HOSTS = ("fcm.googleapis.com", "updates.push.services.mozilla.com", "push.apple.com", "notify.windows.com")
_PRIVATE = re.compile(r"(20\.CLIENTS|60\.PERSONAL|62\.LIFE-AREAS)", re.I)
MAX_SUBSCRIPTIONS = 10


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(str(text) + "=" * (-len(str(text)) % 4))


def _hkdf(salt: bytes, ikm: bytes, info: bytes, length: int) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(ikm)


def _point(key) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def encrypt(plain: bytes, ua_public: bytes, auth: bytes, *, sender_private: bytes | None = None,
            salt: bytes | None = None) -> bytes:
    """RFC 8291 aes128gcm body: one record, header salt | rs | idlen | sender key."""
    sender = (ec.derive_private_key(int.from_bytes(sender_private, "big"), ec.SECP256R1()) if sender_private
              else ec.generate_private_key(ec.SECP256R1()))
    salt = salt or os.urandom(16)
    as_public = _point(sender)
    shared = sender.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public))
    ikm = _hkdf(auth, shared, b"WebPush: info\x00" + ua_public + as_public, 32)
    cek = _hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = _hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)
    sealed = AESGCM(cek).encrypt(nonce, plain + b"\x02", None)
    return salt + (4096).to_bytes(4, "big") + bytes([len(as_public)]) + as_public + sealed


# --- keys and subscriptions, sealed with the account-sync key --------------------------------------------------------
def _seal():
    import account_sync
    return account_sync._fernet()


def _vapid_key():
    import brain_replica
    path = Path(brain_replica.DEFAULT_REPLICAS_ROOT) / "phone_push_vapid.key"
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value.to_bytes(32, "big")
        try:
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
                out.write(_seal().encrypt(raw))
        except FileExistsError:
            pass  # another worker made it first: read theirs
    raw = _seal().decrypt(path.read_bytes())
    return ec.derive_private_key(int.from_bytes(raw, "big"), ec.SECP256R1())


def public_key() -> str:
    return _b64(_point(_vapid_key()))


def _subs_path(user_id: str) -> Path:
    import account_sync
    return account_sync._root(user_id) / "push.json"


def subscriptions(user_id: str) -> list[dict]:
    path = _subs_path(user_id)
    return json.loads(_seal().decrypt(path.read_bytes())) if path.is_file() else []


def _keep(user_id: str, subs: list[dict]) -> None:
    path = _subs_path(user_id)
    temp = path.with_suffix(".tmp")
    temp.write_bytes(_seal().encrypt(json.dumps(subs[-MAX_SUBSCRIPTIONS:]).encode("utf-8")))
    os.replace(temp, path)


def valid_subscription(sub) -> dict:
    """Only a real push service address with real keys: the cloud never posts to an address a page chose."""
    if not isinstance(sub, dict) or not isinstance(sub.get("keys"), dict):
        raise ValueError("not a push subscription")
    url = urlparse(str(sub.get("endpoint") or ""))
    host = url.hostname or ""
    if url.scheme != "https" or not any(host == h or host.endswith("." + h) for h in PUSH_HOSTS):
        raise ValueError("not a push service address")
    p256dh, auth = _unb64(sub["keys"].get("p256dh", "")), _unb64(sub["keys"].get("auth", ""))
    if len(p256dh) != 65 or len(auth) != 16:
        raise ValueError("push keys are not valid")
    return {"endpoint": url.geturl(), "keys": {"p256dh": _b64(p256dh), "auth": _b64(auth)}}


# --- sending ----------------------------------------------------------------------------------------------------------
def notification(note: dict) -> dict:
    title = str(note.get("title") or "")[:120]
    if _PRIVATE.search(title):
        title = "a private folder"
    if note.get("kind") == "done":
        return {"title": "Task finished", "body": title, "url": "/studio/"}
    count = int(note.get("count") or 1)
    return {"title": "Needs you" if count == 1 else "%d things need you" % count, "body": title, "url": "/studio/"}


def _vapid_header(endpoint: str) -> str:
    url = urlparse(endpoint)
    head = _b64(json.dumps({"typ": "JWT", "alg": "ES256"}).encode())
    claims = _b64(json.dumps({"aud": "%s://%s" % (url.scheme, url.netloc), "exp": int(time.time()) + 12 * 3600,
                              "sub": "https://archhub.io"}).encode())
    key = _vapid_key()
    r, s = decode_dss_signature(key.sign((head + "." + claims).encode(), ec.ECDSA(hashes.SHA256())))
    jwt = head + "." + claims + "." + _b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return "vapid t=%s, k=%s" % (jwt, _b64(_point(key)))


def _post(url: str, headers: dict, body: bytes) -> int:
    import httpx
    return httpx.post(url, headers=headers, content=body, timeout=10).status_code


def notify(user_id: str, note: dict) -> int:
    """Send one note to every phone of the account; a subscription the service says is gone is dropped."""
    plain = json.dumps(notification(note)).encode("utf-8")
    kept, sent = [], 0
    for sub in subscriptions(user_id):
        try:
            status = _post(sub["endpoint"], {
                "Authorization": _vapid_header(sub["endpoint"]), "Content-Encoding": "aes128gcm",
                "Content-Type": "application/octet-stream", "TTL": "86400", "Urgency": "high"},
                encrypt(plain, _unb64(sub["keys"]["p256dh"]), _unb64(sub["keys"]["auth"])))
        except Exception:  # noqa: BLE001 - one unreachable phone never stops the others
            kept.append(sub)
            continue
        if status in (404, 410):
            continue
        kept.append(sub)
        sent += 200 <= status < 300
    if len(kept) != len(subscriptions(user_id)):
        _keep(user_id, kept)
    return sent


# --- routes -----------------------------------------------------------------------------------------------------------
def _user(authorization):
    import db
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="missing_or_invalid_authorization")
    user = db.user_for_token(authorization.split(None, 1)[1].strip())
    if user is None:
        raise HTTPException(status_code=401, detail="invalid_token")
    return user


@router.get("/v1/phone/push-key")
def push_key(authorization: str | None = Header(None)) -> JSONResponse:
    _user(authorization)
    return JSONResponse({"ok": True, "key": public_key()})


@router.patch("/v1/phone/push")
def subscribe(body: dict, authorization: str | None = Header(None)) -> JSONResponse:
    """PATCH (the session cookie stands in only on GET and PATCH): add this phone, or {subscription: null} removes all."""
    user = _user(authorization)
    if (body or {}).get("subscription") is None:
        _keep(user["id"], [])
        return JSONResponse({"ok": True, "phones": 0})
    try:
        sub = valid_subscription(body["subscription"])
    except (ValueError, KeyError) as bad:
        raise HTTPException(status_code=422, detail=str(bad)) from None
    subs = [s for s in subscriptions(user["id"]) if s["endpoint"] != sub["endpoint"]] + [sub]
    _keep(user["id"], subs)
    return JSONResponse({"ok": True, "phones": len(subs[-MAX_SUBSCRIPTIONS:])})


@router.post("/v1/phone/notify")
def notify_route(body: dict, authorization: str | None = Header(None)) -> JSONResponse:
    """A PC of the account: something needs him. Bearer only (a POST never takes the cookie)."""
    user = _user(authorization)
    if (body or {}).get("kind") not in ("needs", "done"):
        raise HTTPException(status_code=422, detail="kind is needs or done")
    return JSONResponse({"ok": True, "sent": notify(user["id"], body)})


def task_changed(user_id: str, before: bytes | None, after: bytes | None) -> None:
    """Account sync saw a task item change: a task that just became done is pushed once."""
    try:
        old = json.loads(before) if before else {}
        new = json.loads(after) if after else {}
    except ValueError:
        return
    if new.get("status") == "done" and old.get("status") != "done" and not new.get("archived"):
        notify(user_id, {"kind": "done", "title": new.get("title") or ""})
