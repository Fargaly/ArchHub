"""Chat with no PC online (founder 2026-12-03, phone trains T3/T4): the cloud model answers through the same proxy as
/v1/chat/completions (agnostic route, no new keys), and says that anything that changes files or programs waits for a PC.
PATCH only, so the browser session cookie stands in for the bearer (main._web_session_cookie).
"""
from __future__ import annotations

from fastapi import APIRouter, Header
from pydantic import BaseModel, Field

import account_sync

router = APIRouter()
OFFLINE_CHAT = ("Your PC is offline, so this answer is from the cloud model. Anything that changes your files or "
                "programs waits until ArchHub is open on a PC.")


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
