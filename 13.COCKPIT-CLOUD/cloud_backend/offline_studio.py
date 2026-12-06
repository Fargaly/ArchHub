"""ArchHub with no PC online (founder 2026-12-03, phone trains T3/T4): the one Studio still opens, chat answers on a
cloud model, and anything that changes files or programs waits for a PC, and the Studio says so.

While a PC is online the Studio is carried whole by studio_tunnel (T2) and nothing here is used. With no PC:
- the Studio shell: the static files the PC last served through the tunnel (js, css, fonts, images), kept per account
  by sha256. studio.html is kept only with its window.ARCHHUB_BOOT replaced by {"offline": true}: the PC's browser
  session token and CSRF never reach this store;
- chat: the cloud model through the same proxy as /v1/chat/completions (agnostic route, no new keys);
Canvases, Run and the Approve card need a PC: the offline Studio says so (studio/api.js offline mode).
PATCH only, so the browser session cookie stands in for the bearer (main._web_session_cookie).
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from fastapi import APIRouter, Header, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

import account_sync
import brain_replica

router = APIRouter()
OFFLINE_CHAT = ("Your PC is offline, so this answer is from the cloud model. Anything that changes your files or "
                "programs waits until ArchHub is open on a PC.")
SHELL_LIMIT = 64 * 1024 * 1024        # one account's kept Studio shell
# The shell, plus the command registry the Studio reads before its first frame (static; no account data in it).
_SHELL_PATH = re.compile(r"/(studio(/[A-Za-z0-9._/-]{0,200})?|assets/[A-Za-z0-9._/-]{1,200}|api/commands)")
_KEPT_TYPES = ("text/javascript", "application/javascript", "text/css", "font/", "image/", "application/json",
               "text/html", "application/manifest+json")
_BOOT = "window.ARCHHUB_BOOT = "
SHELL_CSP = ("default-src 'none'; connect-src 'self'; img-src 'self' data: https://*.googleusercontent.com; style-src 'self' 'unsafe-inline'; "
             "font-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval'; frame-ancestors 'none'")


# ------------------------------------------------------------------ shell --

def _shell_root(user: dict) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", str(user.get("id") or "")):
        raise ValueError("invalid account")
    root = Path(brain_replica.DEFAULT_REPLICAS_ROOT) / user["id"] / "studio_shell"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _shell_key(path: str) -> str:
    path = path.split("?", 1)[0]
    return "/studio/studio.html" if path in ("/studio", "/studio/") else path


def offline_html(raw: bytes) -> bytes | None:
    """studio.html with window.ARCHHUB_BOOT = {"offline": true}; None when the boot object cannot be found."""
    text = raw.decode("utf-8", "replace")
    at = text.find(_BOOT)
    if at < 0:
        return None
    try:
        _value, end = json.JSONDecoder().raw_decode(text, at + len(_BOOT))
    except ValueError:
        return None
    return (text[:at + len(_BOOT)] + '{"offline":true}' + text[end:]).encode("utf-8")


def keep(user: dict, method: str, path: str, status: int, headers: dict, body: bytes) -> bool:
    """A Studio file the PC just served through the tunnel, kept for the next time no PC is online."""
    kind = next((v for k, v in (headers or {}).items() if k.lower() == "content-type"), "")
    key = _shell_key(path)
    if (method != "GET" or int(status) != 200 or not _SHELL_PATH.fullmatch(key) or ".." in key
            or not kind.startswith(_KEPT_TYPES)):
        return False
    if kind.startswith("text/html"):
        body = offline_html(body)   # never store the PC's session token or CSRF
        if body is None:
            return False
    root = _shell_root(user)
    sha = hashlib.sha256(body).hexdigest()
    index_path = root / "index.json"
    try:
        index = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        index = {}
    blob = root / sha
    if not blob.exists():
        blob.write_bytes(body)
    index[key] = {"sha256": sha, "type": kind}
    temporary = index_path.with_suffix(".tmp")
    temporary.write_text(json.dumps(index), encoding="utf-8")
    temporary.replace(index_path)
    files = [p for p in root.iterdir() if p.name not in ("index.json", "index.tmp")]
    if sum(p.stat().st_size for p in files) > SHELL_LIMIT:
        live = {row["sha256"] for row in index.values()}
        for stale in files:   # older shells' files nothing points at any more
            if stale.name not in live:
                stale.unlink(missing_ok=True)
    return True


def serve(user: dict, request: Request) -> Response | None:
    """The kept Studio file for this GET, or None (then the tunnel says no PC is online)."""
    if request.method != "GET":
        return None
    key = _shell_key(request.url.path)
    try:
        root = _shell_root(user)
        row = json.loads((root / "index.json").read_text(encoding="utf-8")).get(key)
        content = (root / row["sha256"]).read_bytes() if row else None
    except (OSError, ValueError, TypeError, KeyError):
        return None
    if content is None:
        return None
    headers = {"Cache-Control": "no-store", "X-ArchHub-PC": "offline"}
    if row["type"].startswith("text/html"):
        headers.update({"Content-Security-Policy": SHELL_CSP, "X-Frame-Options": "DENY"})
    return Response(content=content, media_type=row["type"], headers=headers)


# ------------------------------------------------------------------ chat --

class ChatTurn(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=8000)


class ChatRequest(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    history: list[ChatTurn] = Field(default_factory=list, max_length=20)


@router.patch("/v1/offline/chat")
async def chat(req: ChatRequest, authorization: str | None = Header(None)):
    """No PC online: the cloud model answers (SSE, X-ArchHub-PC: offline). It cannot change files or programs."""
    import proxy
    user = account_sync._user(authorization)
    messages = [{"role": "system", "content": "You are BABOOM, the ArchHub assistant. " + OFFLINE_CHAT
                 + " You cannot change files or programs; say so when asked to."}]
    messages += [turn.model_dump() for turn in req.history] + [{"role": "user", "content": req.text}]
    response = await proxy.chat_completions(user=user, body={"model": "auto", "stream": True, "messages": messages})
    response.headers["X-ArchHub-PC"] = "offline"
    return response
