"""Overlap notices: specific paths only, one per pair and path set per hour, never chased, cwd never a path."""
import json
import time
from datetime import datetime, timedelta, timezone

import pytest

from nodelang import workshop_live, workshop_mailbox as mailbox


@pytest.fixture
def space(tmp_path, monkeypatch):
    state = tmp_path / "state"
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(state))
    monkeypatch.setattr(mailbox, "mailbox_label", lambda peer, context: (context["threadId"], "codex"))
    monkeypatch.setattr(mailbox, "_sender_may_push", lambda *args: True)
    monkeypatch.setattr(workshop_live, "live_agents", lambda: [])
    monkeypatch.setattr(workshop_live, "discover_target", lambda target: [])
    workspace = tmp_path / "ws"
    (workspace / "proj" / ".git").mkdir(parents=True)
    (workspace / "proj" / "leaf").mkdir()
    (state / "settings").mkdir(parents=True, exist_ok=True)
    (state / "settings" / "workspaces.json").write_text(json.dumps({"roots": [
        {"root_id": "workspace:test", "label": "ws", "path": str(workspace), "state": "registered"}]}))
    return {"db": state / "workshop" / "messages.sqlite3", "ws": workspace, "proj": workspace / "proj",
            "leaf": workspace / "proj" / "leaf"}


def declare(space, who, paths, task="Edit the thing", request="R-1", **extra):
    return mailbox.call("declare", {"task": task, "paths": [str(p) for p in paths], "status": "working",
                                    "request_id": request, **extra}, {"threadId": who}, database=space["db"])


def notices(space):
    with mailbox.application_history(database=space["db"]) as history:
        return [row[0] for row in history._db.execute(
            "SELECT content FROM messages WHERE content LIKE '%Your work overlaps at%' ORDER BY sequence")]


def test_workspace_or_project_root_is_not_an_overlap(space):
    declare(space, "a", [space["ws"]])
    declare(space, "b", [space["leaf"] / "x.py"])
    declare(space, "c", [space["proj"]])
    declare(space, "d", [space["leaf"] / "y.py"])
    assert notices(space) == []
    declare(space, "e", [space["leaf"]])   # a leaf folder under a project does overlap its files
    assert len(notices(space)) == 2 and all("/leaf" in text for text in notices(space))


def test_one_notice_per_pair_and_path_set_per_hour(space):
    shared = space["leaf"] / "x.py"
    declare(space, "a", [shared])
    declare(space, "b", [shared])
    assert len(notices(space)) == 1
    for task in ("Edit the thing again", "Edit the thing a third time"):
        declare(space, "b", [shared], task=task)   # every declare bumps the version
    assert len(notices(space)) == 1
    declare(space, "a", [shared, space["leaf"] / "y.py"])
    declare(space, "b", [shared, space["leaf"] / "y.py"])   # a changed overlap set is news at once
    assert len(notices(space)) == 2
    old = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    with mailbox.application_history(database=space["db"]) as history, history._transaction(write=True):
        # Two hours ago, so the earlier notice also sits in an earlier hour bucket of its key.
        history._db.execute("UPDATE messages SET created_at=?, idempotency_key=idempotency_key || '-old' "
                            "WHERE content LIKE '%Your work overlaps at%'", (old,))
    declare(space, "b", [shared, space["leaf"] / "y.py"], task="Later")
    assert len(notices(space)) == 3


class _Transport:
    def __init__(self):
        self.calls = []

    def inject(self, target, text, *, message_id, timeout_seconds=10.0, cancel_event=None):
        self.calls.append(message_id)
        return {"status": "failed", "dispatch_attempted": False}


def test_overlap_notice_is_never_followed_up_or_escalated(space, monkeypatch):
    shared = space["leaf"] / "x.py"
    declare(space, "a", [shared])
    declare(space, "b", [shared])
    target = {"session": "worker", "agent": "b", "runtime": "codex", "native_session_id": "cdx-b"}
    t0 = time.time() - 600.0
    transport = _Transport()
    with mailbox.application_history(database=space["db"]) as history:
        row = history._db.execute("SELECT id FROM messages WHERE content LIKE '%Your work overlaps at%'").fetchone()
        message = history.get(mailbox.ROOM, row[0], principal=mailbox.DELIVERY_AUTHOR)
        assert not mailbox._asks_for_reply(message)
        assert mailbox.claim_delivery(history, message, target, "initial", "watch", now=t0)[0]
        mailbox.record_claim_outcome(history, message["id"], target, "initial", "refused")
        with history._transaction(write=True):
            mailbox._delivery_receipt(history, message, target, "addressed", now=t0, via="workshop",
                                      runtime="codex", native_session_id="cdx-b")
        worker = mailbox.WorkshopInjection(owner="test", transport=transport)
        monkeypatch.setattr(worker, "_paused", lambda runtime, native_id: False)
        before = history._db.execute("SELECT MAX(sequence) FROM messages").fetchone()[0]
        for elapsed in (65.0, 125.0, 245.0, 500.0):
            worker._watched_at = -1e9
            worker._watch(history, t0 + elapsed, [{**target, "current": True}])
        assert transport.calls == []
        assert history._db.execute("SELECT COUNT(*) FROM messages WHERE content LIKE '%has not answered%'"
                                   ).fetchone()[0] == 0
        assert history._db.execute("SELECT MAX(sequence) FROM messages").fetchone()[0] == before


def test_session_start_refresh_keeps_declared_paths(space):
    declare(space, "a", [space["leaf"] / "x.py"])
    row = declare(space, "a", [space["ws"]], task="Session start", request="unassigned", kind="refresh")
    assert row["declaration"]["paths"] == [mailbox.canonical_path(str(space["leaf"] / "x.py"), "")]
    declare(space, "b", [space["leaf"] / "z.py"])
    assert notices(space) == []
