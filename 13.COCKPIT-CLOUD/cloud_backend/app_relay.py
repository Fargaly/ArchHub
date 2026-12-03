"""Relay a founder instruction from the cockpit to the founder's RUNNING application.

The cockpit is the map and the map is the graph, and the graph lives in the
founder's application on his machine. A question about the graph, the agents,
the hosts, the brain or BABOOM is answered by THAT application, never invented
by the cloud. The cloud only queues the instruction as an agent task (kind
``app`` to ask, ``app-execute`` to act, ``host-read`` for one read of a host
tool, ``host-effect`` for canvas.run / host.exec / connector.call,
``workshop-call`` for one Workshop step of an MCP client's own agent) and waits for the application's relay thread to claim it and post the
answer.
"""
from __future__ import annotations

import json
import os
import time
from typing import Optional

import db

HOST_READ = "host-read"
HOST_EFFECT = "host-effect"
WORKSHOP_CALL = "workshop-call"
SESSION_CALL = "session-call"
APPROVAL_CALL = "approval-call"
APP_KINDS = ("app", "app-execute", HOST_READ, HOST_EFFECT, WORKSHOP_CALL, SESSION_CALL, APPROVAL_CALL)
# One agent_tasks.directive holds 2000 characters; a longer step is refused
# here rather than cut into JSON the app cannot read.
DIRECTIVE_LIMIT = 2000


def default_wait_seconds() -> float:
    """How long the cockpit waits for the app before answering 'not yet'."""
    try:
        return max(0.0, float(os.environ.get("COCKPIT_APP_RELAY_WAIT_S", "18")))
    except ValueError:
        return 18.0


def enqueue(text: str, *, actor: str, execute: bool = False) -> dict:
    return db.enqueue_agent_task(
        directive=text, created_by=actor,
        kind="app-execute" if execute else "app")


def wait_for(task_id: str, *, wait_s: Optional[float] = None,
             poll_s: float = 0.4) -> Optional[dict]:
    """Poll the task row until the app finished it or the wait runs out."""
    deadline = time.monotonic() + (
        default_wait_seconds() if wait_s is None else float(wait_s))
    while True:
        row = db.get_agent_task(task_id)
        if row is None:
            return None
        if row.get("status") in ("done", "failed"):
            return row
        if time.monotonic() >= deadline:
            return row
        time.sleep(poll_s)


def relay(text: str, *, actor: str, execute: bool = False,
          wait_s: Optional[float] = None) -> dict:
    """Queue `text` for the founder's app and return what it answered."""
    task = enqueue(text, actor=actor, execute=execute)
    row = wait_for(task["id"], wait_s=wait_s) or task
    status = str(row.get("status") or "queued")
    result = str(row.get("result") or "")
    base = {"action": "app", "task_id": task["id"], "status": status,
            "execute": bool(execute)}
    if status == "done":
        return {**base, "ok": True,
                "message": result or "Your app answered with no text."}
    if status == "failed":
        return {**base, "ok": False,
                "message": "Your app refused: " + (result or "no reason given")}
    return {**base, "ok": True, "pending_app": True,
            "message": ("Sent to your ArchHub app (%s); it has not answered "
                        "yet. Is ArchHub open and signed in on your machine? "
                        "The answer lands under Agent tasks when it does."
                        % task["id"])}


class DeviceOffline(RuntimeError):
    """No running, signed-in ArchHub app took the read in time."""


def host_read(tool: str, arguments: dict, *, actor: str,
              wait_s: Optional[float] = None) -> object:
    """One read of the founder's desktop, answered by his running application.

    The cloud carries only {tool, args}; the application runs its own local
    read function (nodelang/cloud_relay.py host_read, an allowlist) and posts
    the JSON back. Nothing is invented here: an application that never claims
    the read is reported offline, and the unclaimed row is closed so a device
    that comes back later never runs a read its caller already gave up on.
    """
    directive = json.dumps({"tool": str(tool), "args": dict(arguments or {})},
                           sort_keys=True, separators=(",", ":"))
    task = db.enqueue_agent_task(directive=directive, created_by=actor, kind=HOST_READ)
    row = wait_for(task["id"], wait_s=wait_s) or task
    status = str(row.get("status") or "queued")
    result = str(row.get("result") or "")
    if status == "done":
        try:
            return json.loads(result)
        except ValueError:
            raise RuntimeError("your ArchHub app answered with unreadable data") from None
    if status == "failed":
        raise RuntimeError("your ArchHub app refused: " + (result or "no reason given"))
    if db.expire_agent_task(task["id"], "device_offline: no running ArchHub app claimed this read"):
        raise DeviceOffline("device_offline: ArchHub is not open and signed in on your "
                            "desktop, so nothing was read")
    raise TimeoutError("your ArchHub app took this read but has not answered yet")


def host_effect(tool: str, arguments: dict, *, actor: str,
                wait_s: Optional[float] = None) -> object:
    """One effect on the founder's desktop (canvas.run, host.exec, connector.call).

    The application runs it only after hook_decision.decide() allows it.
    """
    directive = json.dumps({"tool": str(tool), "args": dict(arguments or {})},
                           sort_keys=True, separators=(",", ":"))
    if len(directive) > DIRECTIVE_LIMIT:
        raise ValueError("this effect is too long for one relay task; shorten it")
    task = db.enqueue_agent_task(directive=directive, created_by=actor, kind=HOST_EFFECT)
    row = wait_for(task["id"], wait_s=wait_s) or task
    status = str(row.get("status") or "queued")
    result = str(row.get("result") or "")
    if status == "done":
        try:
            return json.loads(result)
        except ValueError:
            raise RuntimeError("your ArchHub app answered with unreadable data") from None
    if status == "failed":
        raise RuntimeError("your ArchHub app refused: " + (result or "no reason given"))
    if db.expire_agent_task(task["id"], "device_offline: no running ArchHub app claimed this effect"):
        raise DeviceOffline("device_offline: ArchHub is not open and signed in on your "
                            "desktop, so nothing was run")
    raise TimeoutError("your ArchHub app took this effect but has not answered yet")


def workshop_call(client: dict, method: str, params: dict, *, actor: str,
                  wait_s: Optional[float] = None) -> object:
    """One Workshop step of an MCP client's own agent, answered by the founder's app.

    The cloud carries only {agent: {client_id, client_name}, method, params}. The
    app binds that client as its own runtime Agent Session and runs the step
    through the installed Workshop coordination client (nodelang/cloud_relay.py
    workshop_call, an allowlist). A step no running app claims is closed, so a
    post its caller gave up on is never delivered later; a post that was taken
    but not answered is retried with the same idempotency_key.
    """
    directive = json.dumps({"agent": {"client_id": str(client["client_id"]),
                                      "client_name": str(client.get("client_name") or "")[:200]},
                            "method": str(method), "params": dict(params or {})},
                           sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    if len(directive) > DIRECTIVE_LIMIT:
        raise ValueError("this Workshop step is too long for one relay task; shorten the message")
    task = db.enqueue_agent_task(directive=directive, created_by=actor, kind=WORKSHOP_CALL)
    row = wait_for(task["id"], wait_s=wait_s) or task
    status = str(row.get("status") or "queued")
    result = str(row.get("result") or "")
    if status == "done":
        try:
            return json.loads(result)
        except ValueError:
            raise RuntimeError("your ArchHub app answered with unreadable data") from None
    if status == "failed":
        raise RuntimeError("your ArchHub app refused: " + (result or "no reason given"))
    if db.expire_agent_task(task["id"], "device_offline: no running ArchHub app claimed this Workshop step"):
        raise DeviceOffline("device_offline: ArchHub is not open and signed in on the founder's "
                            "desktop, so nothing was read or posted")
    raise TimeoutError("your ArchHub app took this Workshop step but has not answered yet; "
                       "retry with the same idempotency_key")


def session_call(method: str, params: dict, *, actor: str,
                 wait_s: Optional[float] = None) -> object:
    """One remote session operation, answered by the user's running application."""
    account = str(actor or "").strip().lower()
    directive = json.dumps({"account": account, "method": str(method),
                            "params": dict(params or {})},
                           sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    if len(directive) > DIRECTIVE_LIMIT:
        raise ValueError("this session request is too long for one relay task; shorten it")
    task = db.enqueue_agent_task(directive=directive, created_by=actor, kind=SESSION_CALL)
    row = wait_for(task["id"], wait_s=wait_s) or task
    status = str(row.get("status") or "queued")
    result = str(row.get("result") or "")
    if status == "done":
        try:
            return json.loads(result)
        except ValueError:
            raise RuntimeError("your ArchHub app answered with unreadable data") from None
    if status == "failed":
        raise RuntimeError("your ArchHub app refused: " + (result or "no reason given"))
    if db.expire_agent_task(task["id"], "device_offline: no running ArchHub app claimed this session request"):
        raise DeviceOffline("device_offline: ArchHub is not open and signed in, so sessions are unavailable")
    raise TimeoutError("your ArchHub app took this session request but has not answered yet")


def approval_call(method: str, params: dict, *, actor: str,
                  wait_s: Optional[float] = None) -> object:
    """Approve on phone: list or answer this account's pending Ask cards, answered by its running application.

    The cloud keeps no approval: the cards and the decision stay in the app's one approvals file (hook_decision).
    """
    account = str(actor or "").strip().lower()
    directive = json.dumps({"account": account, "method": str(method), "params": dict(params or {})},
                           sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    if len(directive) > DIRECTIVE_LIMIT:
        raise ValueError("this approval request is too long for one relay task")
    task = db.enqueue_agent_task(directive=directive, created_by=account, kind=APPROVAL_CALL)
    row = wait_for(task["id"], wait_s=wait_s) or task
    status = str(row.get("status") or "queued")
    result = str(row.get("result") or "")
    if status == "done":
        try:
            return json.loads(result)
        except ValueError:
            raise RuntimeError("your ArchHub app answered with unreadable data") from None
    if status == "failed":
        raise RuntimeError("your ArchHub app refused: " + (result or "no reason given"))
    if db.expire_agent_task(task["id"], "device_offline: no running ArchHub app claimed this approval request"):
        raise DeviceOffline("device_offline: ArchHub is not open and signed in on your PC")
    raise TimeoutError("your ArchHub app took this approval request but has not answered yet")
