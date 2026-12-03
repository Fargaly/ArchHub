"""ArchHub on any device: the account's own Studio, carried from one of its PCs (phone train T2, founder 2026-12-03:
"BABOOM on mobile IS ArchHub").

A browser signed in to the ArchHub account opens api.archhub.io/studio/. Every request it makes (/studio/*, /assets/*,
/api/*) is queued here for ONE of the account's PCs; that PC claims it (long poll, outbound only, so the PC server stays
loopback-only), replays it on its own Studio server and posts the answer back. The cloud stores no Studio and no answer
after it is delivered: the Studio files, the session token and the data all stay on the PC, which also drops client and
personal folders before anything leaves (nodelang/studio_tunnel.py). Prior art: VS Code Remote Tunnels, Claude Code
Remote Control.
"""
from __future__ import annotations

import base64
import json
import threading
import time
import uuid

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

import db

router = APIRouter(tags=["studio-tunnel"])

PC_COOKIE = "archhub_pc"
REQUEST_LIMIT = 2 * 1024 * 1024
ANSWER_LIMIT = 12 * 1024 * 1024
WAIT_S = 60.0            # a Studio request waits this long for its PC (the chat route streams a model answer)
CLAIM_WAIT_S = 25.0      # a PC's long poll
TICK_S = 0.25  # the longest a waiter sleeps; in one process a new call or answer wakes it at once
_CHANGED = threading.Condition()


# Only these request headers travel: the Studio's own ones. The account cookie never does.
PASS_IN = ("content-type", "accept", "x-archhub-session", "x-archhub-csrf", "x-archhub-desktop-subject",
           "x-archhub-sign-in", "x-archhub-canvas-key")
PASS_OUT = ("content-type", "cache-control", "content-security-policy", "x-frame-options")


# In flight only, in this process's memory (security review of e06f38f2): a request body or an answer is never
# written to a database or a file. A call lives until it is answered or its wait ends, then it is gone. The service
# runs one worker (Dockerfile: --workers 1), so every waiter and every PC lane meet here.
_CALLS: dict[str, dict] = {}


def _user(token: str) -> dict:
    user = db.user_for_token(token) if token else None
    if user is None:
        raise HTTPException(status_code=401, detail="invalid_token")
    return user


def _account(user: dict) -> str:
    return (user.get("email") or "").strip().lower()


def _online_pcs(user: dict) -> list[dict]:
    return [{"id": d["device_id"], "name": d["name"]} for d in db.list_devices(user["id"]) if d["online"]]


def _pick_pc(request: Request, user: dict) -> str:
    """The PC this browser works on: ?pc= (kept in a cookie), else the one that was seen last."""
    pcs = _online_pcs(user)
    wanted = request.query_params.get("pc") or request.cookies.get(PC_COOKIE, "")
    for pc in pcs:
        if pc["id"] == wanted:
            return pc["id"]
    return pcs[0]["id"] if pcs else ""


def _queue(account: str, device: str, method: str, path: str, headers: dict, body: bytes) -> str:
    call = "sc_" + uuid.uuid4().hex
    with _CHANGED:
        _CALLS[call] = {"id": call, "account": account, "device": device, "created_at": time.monotonic(),
                        "method": method, "path": path, "headers": dict(headers), "body": body, "status": "queued"}
        _CHANGED.notify_all()
    return call


def _wait(call: str, wait_s: float) -> dict:
    deadline = time.monotonic() + wait_s
    with _CHANGED:
        while True:
            row = _CALLS.get(call)
            if row is None or row["status"] == "done" or time.monotonic() >= deadline:
                # Delivered, or never run later: a call nobody took, or took and left unanswered, is dropped.
                _CALLS.pop(call, None)
                return row or {"status": "gone"}
            _CHANGED.wait(max(0.0, min(TICK_S, deadline - time.monotonic())))


def _offline(request: Request, user: dict, why: str) -> Response:
    if request.url.path.startswith("/api/"):
        return JSONResponse({"ok": False, "error": why}, status_code=503, headers={"X-ArchHub-PC": "offline"})
    return HTMLResponse("<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>"
                        "<title>ArchHub</title><body style='margin:0;padding:32px 16px;background:#0e0e11;color:#ece8e0;"
                        "font:15px/1.5 Inter,system-ui,sans-serif'><h1 style='font-size:20px'>ArchHub</h1><p>" + why +
                        "</p><p style='color:#9b938a'>Open ArchHub on a PC signed in as " + _account(user) +
                        ", then reload.</p></body>", status_code=503, headers={"Cache-Control": "no-store", "X-ArchHub-PC": "offline"})


async def carry(request: Request) -> Response:
    """One Studio request from the browser, answered by the account's PC."""
    token = request.cookies.get("archhub_session", "")
    if not token:
        if request.url.path.startswith("/api/"):
            return JSONResponse({"ok": False, "error": "Sign in to ArchHub."}, status_code=401)
        return RedirectResponse("/signin?next=studio", status_code=303)
    try:
        user = _user(token)
    except HTTPException:
        return RedirectResponse("/signin?next=studio", status_code=303)
    if request.method == "POST":
        # CSRF: the account cookie is SameSite=Lax (never sent on a cross-site POST) and every Studio POST carries
        # its own header, which no other site can add without a CORS preflight this origin never grants.
        if not (request.headers.get("x-archhub-session") or request.headers.get("x-archhub-sign-in")):
            return JSONResponse({"ok": False, "error": "Studio request required."}, status_code=403)
    body = await request.body() if request.method == "POST" else b""
    if len(body) > REQUEST_LIMIT:
        return JSONResponse({"ok": False, "error": "This request is too large to send to your PC."}, status_code=413)
    import offline_studio  # T4: the Studio its PC last served, when no PC answers
    pc = _pick_pc(request, user)
    if not pc:
        return offline_studio.serve(user, request) or _offline(request, user, "ArchHub is not open on any of your PCs.")
    path = request.url.path + ("?" + request.url.query if request.url.query else "")
    headers = {k: v for k, v in request.headers.items() if k.lower() in PASS_IN}
    from starlette.concurrency import run_in_threadpool
    call = _queue(_account(user), pc, request.method, path, headers, body)
    row = await run_in_threadpool(_wait, call, WAIT_S)
    if row.get("status") != "done":
        return offline_studio.serve(user, request) or _offline(
            request, user, "Your PC did not answer in time." if row.get("status") == "claimed" else "ArchHub is not open on that PC.")
    out = {k: v for k, v in row["answer_headers"].items() if k.lower() in PASS_OUT}
    try:
        offline_studio.keep(user, request.method, request.url.path, int(row["answer_status"] or 502),
                            dict(row["answer_headers"]), row["answer_body"] or b"")
    except (OSError, ValueError):  # a full or unwritable shell store never fails the answer itself
        pass
    response = Response(content=row["answer_body"] or b"", status_code=int(row["answer_status"] or 502), headers=out)
    if request.query_params.get("pc") == pc:
        response.set_cookie(PC_COOKIE, pc, httponly=True, secure=True, samesite="lax", path="/")
    return response


for _prefix in ("/studio", "/studio/{rest:path}", "/assets/{rest:path}", "/favicon.svg"):
    router.add_api_route(_prefix, carry, methods=["GET"], include_in_schema=False)
router.add_api_route("/api/{rest:path}", carry, methods=["GET", "POST"], include_in_schema=False)


@router.get("/m", include_in_schema=False)
def phone_link() -> RedirectResponse:
    """The phone link given out before (api.archhub.io/m) opens the one Studio."""
    return RedirectResponse("/studio/", status_code=308)


# --- The PC side: outbound only, with the account's own token --------------------------------------------------------
def _bearer_user(authorization: str | None) -> dict:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="missing_or_invalid_authorization")
    return _user(authorization.split(None, 1)[1].strip())


def _bound_device(user: dict, token: str, device: str) -> None:
    """A PC claims only as the device that this very session registered (its heartbeat stored the token digest)."""
    with db.connect() as con:
        row = con.execute("SELECT token_digest FROM devices WHERE user_id = ? AND device_id = ? AND disconnected_at IS NULL",
                          (user["id"], device)).fetchone()
        if row is None or row["token_digest"] != db.token_digest(token):
            raise HTTPException(status_code=403, detail="device_not_bound_to_this_session")
        con.execute("UPDATE devices SET last_heartbeat = ? WHERE user_id = ? AND device_id = ?",
                    (int(time.time()), user["id"], device))  # a PC waiting here is online: its poll is its heartbeat


@router.post("/v1/studio-tunnel/claim")
def claim(body: dict, authorization: str | None = Header(None)) -> JSONResponse:
    """The PC takes the oldest Studio request addressed to it; {call: null} after CLAIM_WAIT_S of nothing."""
    user = _bearer_user(authorization)
    device = str((body or {}).get("device_id") or "")
    if not device:
        raise HTTPException(status_code=400, detail="device_id required")
    _bound_device(user, authorization.split(None, 1)[1].strip(), device)
    account = _account(user)
    wait = max(0.0, min(float((body or {}).get("wait_s") or CLAIM_WAIT_S), CLAIM_WAIT_S))
    deadline = time.monotonic() + wait
    with _CHANGED:
        while True:
            queued = [row for row in _CALLS.values()
                      if row["account"] == account and row["device"] == device and row["status"] == "queued"]
            if queued:
                row = min(queued, key=lambda item: item["created_at"])
                row["status"], row["claimed_by"] = "claimed", device
                return JSONResponse({"ok": True, "call": {
                    "id": row["id"], "method": row["method"], "path": row["path"], "headers": row["headers"],
                    "body_b64": base64.b64encode(row["body"] or b"").decode("ascii")}})
            if time.monotonic() >= deadline:
                return JSONResponse({"ok": True, "call": None})
            _CHANGED.wait(max(0.0, min(TICK_S, deadline - time.monotonic())))


@router.post("/v1/studio-tunnel/{call}/answer")
def answer(call: str, body: dict, authorization: str | None = Header(None)) -> JSONResponse:
    user = _bearer_user(authorization)
    try:
        content = base64.b64decode(str((body or {}).get("body_b64") or ""), validate=True)
    except ValueError:
        raise HTTPException(status_code=400, detail="body_b64 invalid") from None
    if len(content) > ANSWER_LIMIT:
        raise HTTPException(status_code=413, detail="answer too large")
    headers = {str(k): str(v) for k, v in dict((body or {}).get("headers") or {}).items()}
    with _CHANGED:
        row = _CALLS.get(call)
        done = bool(row and row["account"] == _account(user) and row["status"] == "claimed")
        if done:
            row.update(status="done", answer_status=int((body or {}).get("status") or 502), answer_headers=headers,
                       answer_body=content, body=b"")
            _CHANGED.notify_all()
    return JSONResponse({"ok": done})
