"""Old notes, later sessions and hook sub-sessions are never pushed or chased; one escalation note per message.
Every pass is driven with an explicit time: no thread, no sleep."""
import json
import time
from datetime import datetime, timedelta, timezone

import pytest

from nodelang import workshop_live, workshop_mailbox as mailbox

FOLLOW_UPS = (65, 70, 125, 130, 245, 250, 500, 505, 510, 515)


class _Transport:
    def __init__(self, status="failed"):
        self.calls, self.status = [], status

    def inject(self, target, text, *, message_id, timeout_seconds=10.0, cancel_event=None, **_):
        self.calls.append((target["id"], message_id))
        return {"status": self.status, "dispatch_attempted": self.status != "failed"}


@pytest.fixture
def space(tmp_path, monkeypatch):
    state = tmp_path / "state"
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(state))
    monkeypatch.setattr(mailbox, "mailbox_label", lambda peer, context:
                        (context["threadId"], "archhub" if context["threadId"].startswith("hook-") else "codex"))
    monkeypatch.setattr(mailbox, "_sender_may_push", lambda *args: False)
    monkeypatch.setattr(workshop_live, "live_agents", lambda: [])
    monkeypatch.setattr(workshop_live, "discover_target", lambda target: [])
    (state / "settings").mkdir(parents=True, exist_ok=True)
    (state / "settings" / "workspaces.json").write_text(json.dumps({"roots": []}))
    return {"db": state / "workshop" / "messages.sqlite3", "dir": tmp_path}


def declare(space, who, task="Edit the thing", **extra):
    return mailbox.call("declare", {"task": task, "paths": [str(space["dir"] / who)], "status": "working",
                                    "request_id": "unassigned", **extra}, {"threadId": who},
                        database=space["db"])["declaration"]


def ask(history, to, key, **extra):
    return history.append(mailbox.ROOM, author="Asker [asker-1]", content="To " + to + ":\nPlease report status?",
                          category=mailbox.CATEGORY, idempotency_key=key, **extra)


def worker_for(monkeypatch, transport):
    worker = mailbox.WorkshopInjection(owner="test", transport=transport)
    monkeypatch.setattr(worker, "_paused", lambda runtime, native_id: False)
    return worker


def ticks(worker, history, start, count=3):
    for offset in range(count):
        worker._tick(history, start + offset)


def watch(worker, history, start):
    for elapsed in FOLLOW_UPS:
        worker._watched_at = -1e9
        worker._watch(history, start + elapsed, mailbox.read_declarations(history._db, include_archived=True))


def notes(history, message):
    return history._db.execute("SELECT COUNT(*) FROM messages WHERE reply_to=? AND idempotency_key LIKE "
                               "'workshop-escalation:%'", (message["id"],)).fetchone()[0]


def attempted(history, message):
    return [key for key, events in mailbox.delivery_events(history, message).items() if "attempt" in events]


def _waiting(history, message, to):
    with history._transaction(write=True):
        history._db.execute("CREATE TABLE IF NOT EXISTS workshop_waiting(message_id TEXT PRIMARY KEY, target TEXT NOT NULL)")
        history._db.execute("INSERT INTO workshop_waiting VALUES(?,?)", (message["id"], to))


def test_an_old_message_is_not_pushed_to_a_session_first_declared_after_it(space, monkeypatch):
    transport = _Transport()
    with mailbox.application_history(database=space["db"]) as history:
        earlier = (datetime.now(timezone.utc) - timedelta(minutes=11)).isoformat()
        message = ask(history, "worker", "old-message", created_at=earlier)
        _waiting(history, message, "worker")   # still on the waiting list, so the loop looks at it past ten minutes
    declare(space, "worker")
    with mailbox.application_history(database=space["db"]) as history:
        worker, start = worker_for(monkeypatch, transport), time.time()
        ticks(worker, history, start)
        watch(worker, history, start)
        assert transport.calls == [] and attempted(history, message) == [] and notes(history, message) == 0
        assert history.get(mailbox.ROOM, message["id"], principal=mailbox.DELIVERY_AUTHOR) is not None


def test_an_unanswered_live_agent_is_escalated_exactly_once(space, monkeypatch):
    declare(space, "worker")
    transport = _Transport()
    with mailbox.application_history(database=space["db"]) as history:
        message = ask(history, "worker", "live-unanswered")
        worker, start = worker_for(monkeypatch, transport), time.time()
        ticks(worker, history, start)
        watch(worker, history, start)
        watch(worker, history, start + 20)
        assert notes(history, message) == 1
        assert {native for native, _key in transport.calls} == {"worker"}


def test_a_message_to_someone_else_is_neither_pushed_nor_escalated(space, monkeypatch):
    declare(space, "bystander")
    transport = _Transport()
    with mailbox.application_history(database=space["db"]) as history:
        message = ask(history, "someone-else", "not-addressed")
        worker, start = worker_for(monkeypatch, transport), time.time()
        ticks(worker, history, start)
        watch(worker, history, start)
        assert transport.calls == [] and attempted(history, message) == [] and notes(history, message) == 0


def test_a_hook_sub_session_is_neither_pushed_nor_escalated_even_with_an_old_attempt(space, monkeypatch):
    row = declare(space, "hook-1", task="Session start", role="builder:mcp-0123abcd")
    transport = _Transport()
    with mailbox.application_history(database=space["db"]) as history:
        message = ask(history, "hook-1", "sub-session")
        worker, start = worker_for(monkeypatch, transport), time.time()
        ticks(worker, history, start)
        assert attempted(history, message) == []
        with history._transaction(write=True):
            mailbox._delivery_receipt(history, message, row, "attempt", now=start)   # as the older build left it
        watch(worker, history, start)
        assert transport.calls == [] and notes(history, message) == 0


@pytest.mark.parametrize("natives", [("worker-a", "worker-b"), ("worker-a",)])
def test_several_rows_of_one_named_agent_give_one_escalation(space, monkeypatch, natives):
    rows = [declare(space, native, display_name="Builder Seven") for native in natives]
    transport = _Transport()
    with mailbox.application_history(database=space["db"]) as history:
        twin = {**rows[0], "root": rows[0]["root"] + ":twin", "session": "agent:session:twin"}
        with history._transaction(write=True):   # a second declaration key of the first native session
            history._db.execute("INSERT INTO workshop_declarations VALUES(?,?)", (twin["root"], json.dumps(twin)))
        message = ask(history, "Builder Seven", "two-rows-%d" % len(natives))
        worker, start = worker_for(monkeypatch, transport), time.time()
        ticks(worker, history, start)
        watch(worker, history, start)
        watch(worker, history, start + 20)
        assert notes(history, message) == 1


def test_a_waiting_direct_message_survives_a_restart_and_a_new_session_only_reads_it(space, monkeypatch):
    before = declare(space, "worker", display_name="Builder Eight")
    with mailbox.application_history(database=space["db"]) as history:
        message = ask(history, "Builder Eight", "restart-waiting")
    after = declare(space, "worker", task="Back after a restart")
    assert after["first_declared"] == before["first_declared"] < after["updated_at"]
    newcomer = declare(space, "worker-new", display_name="Builder Eight")
    transport = _Transport("delivered")
    with mailbox.application_history(database=space["db"]) as history:
        ticks(worker_for(monkeypatch, transport), history, time.time())
        assert transport.calls == [("worker", message["id"] + ":initial")]
        identity = {"sender_key": newcomer["session"], "sender_label": newcomer["agent"],
                    "sender": newcomer["agent"] + " [" + newcomer["session"] + "]"}
        assert message["id"] in [row["id"] for row in mailbox._pending(history, identity, "codex")["pending"]]


def test_receipts_and_notes_from_before_the_update_bring_nothing_more(space, monkeypatch):
    row, keeper = declare(space, "worker"), declare(space, "keeper")
    transport = _Transport()
    with mailbox.application_history(database=space["db"]) as history:
        late = ask(history, "worker", "before-the-update-late")
        noted = ask(history, "keeper", "before-the-update-noted")
        start = time.time()
        history.append(mailbox.ROOM, author=mailbox.DELIVERY_AUTHOR, content="To 717:\nalready escalated",
                       category=mailbox.CATEGORY, reply_to=noted["id"], idempotency_key="workshop-escalation:v2:seed")
        # The row as an older build wrote it: no first_declared, and only a declaration later than the first note.
        with history._transaction(write=True):
            history._db.execute("UPDATE workshop_declarations SET record=json_set(json_remove(record,"
                                "'$.first_declared'),'$.updated_at','2099-01-01T00:00:00+00:00') "
                                "WHERE json_extract(record,'$.session')=?", (row["session"],))
            for message, to in ((late, row), (noted, keeper)):
                mailbox._delivery_receipt(history, message, to, "addressed", now=start,
                                          runtime=to["runtime"], native_session_id=to["native_session_id"])
                mailbox._delivery_receipt(history, message, to, "attempt", now=start)
        watch(worker_for(monkeypatch, transport), history, start)
        assert notes(history, late) == 0 and notes(history, noted) == 1
        assert transport.calls == []


def test_mail_sent_just_before_its_agent_declares_is_pushed_once_and_never_chased(space, monkeypatch):
    transport = _Transport()
    with mailbox.application_history(database=space["db"]) as history:
        message = ask(history, "717", "just-starting")
        _waiting(history, message, "717")
    declare(space, "worker", role="717")
    with mailbox.application_history(database=space["db"]) as history:
        worker, start = worker_for(monkeypatch, transport), time.time()
        ticks(worker, history, start)
        watch(worker, history, start)
        assert transport.calls == [("worker", message["id"] + ":initial")] and notes(history, message) == 0


def test_mail_a_later_holder_has_read_stops_waiting(space):
    with mailbox.application_history(database=space["db"]) as history:
        earlier = (datetime.now(timezone.utc) - timedelta(minutes=11)).isoformat()
        message = ask(history, "717", "read-later", created_at=earlier)
        _waiting(history, message, "717")
    declare(space, "worker", role="717")
    mailbox.call("seen", {"message_ids": [message["id"]], "channel": "hook"}, {"threadId": "worker"},
                 database=space["db"])
    with mailbox.application_history(database=space["db"]) as history:
        assert history._db.execute("SELECT count(*) FROM workshop_waiting").fetchone()[0] == 0


def test_an_old_note_about_a_sub_session_is_never_pushed(space, monkeypatch):
    row = declare(space, "hook-1", task="Session start", role="builder:mcp-0123abcd")
    transport = _Transport("delivered")
    with mailbox.application_history(database=space["db"]) as history:
        asked = ask(history, "hook-1", "old-asked")
        note = history.append(mailbox.ROOM, author=mailbox.DELIVERY_AUTHOR, content="To 717:\nold escalation",
                              category=mailbox.CATEGORY, refs=(row["session"],), reply_to=asked["id"],
                              idempotency_key="workshop-escalation:v2:old")
        worker = worker_for(monkeypatch, transport)
        monkeypatch.setattr(worker, "_coordinator", lambda declarations, history=None:
                            [{"session": "seat", "runtime": "claude", "native_session_id": "boss"}])
        watch(worker, history, time.time())
        assert transport.calls == []
        assert history._db.execute("SELECT outcome FROM workshop_claims WHERE message_id=? AND step='escalation'",
                                   (note["id"],)).fetchone()[0] == "refused"
