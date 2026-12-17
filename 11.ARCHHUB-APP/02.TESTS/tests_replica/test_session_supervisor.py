"""The session supervisor: stopped work resumes by itself; nobody pushes it.

Real temp Workshop SQLite file (ARCHHUB_TEST_STATE_DIR), real Workshop delivery, real races on threads.
"""
import threading
import time

import pytest

from nodelang import workshop_tasks
from nodelang.workshop_mailbox import application_history


@pytest.fixture(autouse=True)
def work_column_lifetime(monkeypatch, tmp_path):
    from nodelang import nograph_server
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(nograph_server, "_STORE_VERSION_CLOSED", [False])
    yield
    nograph_server._close_store_version()


def _agent(session, label):
    return {"session": session, "agent": label, "current": True, "project": "Example",
            "runtime": "codex", "native_session_id": session + "-native"}


def _stopped_task(history):
    """A child task its owner 'first' claimed, whose lease then expired."""
    parent = workshop_tasks.create(history, "Parent", "founder")
    task = workshop_tasks.create(history, "Child", "founder", parent=parent["id"])["id"]
    history._db.execute("UPDATE workshop_tasks SET project='Example' WHERE id=?", (task,))
    assert workshop_tasks.claim(history, task, "first", "First")
    history._db.execute("UPDATE workshop_tasks SET lease_until=0 WHERE id=?", (task,))
    workshop_tasks.reap_stalled(history)
    return task


def _messages(history, pattern):
    return history._db.execute("SELECT count(*) FROM messages WHERE content LIKE ?", (pattern,)).fetchone()[0]


def test_live_owner_is_asked_to_resume_with_the_reason():
    with application_history() as history:
        task = _stopped_task(history)
        workshop_tasks.offer_handovers(history, [_agent("first", "First")])
        workshop_tasks.offer_handovers(history, [_agent("first", "First")])      # still inside its lease: no repeat
        assert _messages(history, "To First:%Resume task " + task + "%lease_expired%") == 1
        route = workshop_tasks.get(history, task)["handover_route"]
        assert route["offered"] == "first" and [t["to"] for t in route["tried"]] == ["first"]
        assert workshop_tasks.claim(history, task, "first", "First")             # the owner resumes it
        assert workshop_tasks.get(history, task)["handover_route"] == {}


def test_dead_owner_goes_to_another_live_agent_of_any_vendor():
    with application_history() as history:
        task = _stopped_task(history)                                            # 'first' has no live declaration
        other = {**_agent("second", "Second"), "runtime": "gemini"}
        workshop_tasks.offer_handovers(history, [{**other, "project": "Elsewhere"}])
        assert "offered" not in workshop_tasks.get(history, task)["handover_route"]   # never across projects
        workshop_tasks.offer_handovers(history, [other])
        assert _messages(history, "To Second:%Workshop handover for task " + task + "%") == 1
        assert not workshop_tasks.claim(history, task, "third", "Third")         # the offer is exclusive
        assert workshop_tasks.claim(history, task, "second", "Second")


def test_unanswered_attempts_keep_undone_work_open_and_reclaimable():
    with application_history() as history:
        task = _stopped_task(history)
        history._db.execute("UPDATE workshop_tasks SET result='Partial builder evidence' WHERE id=?", (task,))
        agents = [_agent("first", "First"), _agent("second", "Second")]
        now, lease = time.time(), workshop_tasks.TASKS_NODE["params"]["lease_seconds"]
        workshop_tasks.offer_handovers(history, agents, now=now)                 # attempt 1: the owner
        workshop_tasks.offer_handovers(history, agents, now=now + lease + 1)     # attempt 2: another agent
        assert [t["to"] for t in workshop_tasks.get(history, task)["handover_route"]["tried"]] == ["first", "second"]
        workshop_tasks.offer_handovers(history, agents, now=now + 2 * lease + 2)
        row = workshop_tasks.get(history, task)
        assert not row["archived"] and row["status"] == "open"
        assert row["result"].startswith("Still open: nobody resumed it after 2 attempts (lease_expired)")
        assert "Partial builder evidence" in row["result"]
        assert row["handover_route"]["exhausted"] is True
        assert "offered" not in row["handover_route"]
        assert history._db.execute("SELECT count(*) FROM workshop_activity WHERE action='resume' AND target=?",
                                   (task,)).fetchone()[0] == 2                  # each attempt recorded
        for step in range(3, 6):
            workshop_tasks.offer_handovers(history, agents, now=now + step * (lease + 1))
        assert workshop_tasks.get(history, task)["revision"] == row["revision"]
        assert workshop_tasks.claim(history, task, "first", "First")
        assert workshop_tasks.get(history, task)["handover_route"] == {}


def test_one_live_agent_is_asked_again_until_attempts_run_out():
    with application_history() as history:
        task = _stopped_task(history)
        agents = [_agent("second", "Second")]
        now, lease = time.time(), workshop_tasks.TASKS_NODE["params"]["lease_seconds"]
        for step in range(3):
            workshop_tasks.offer_handovers(history, agents, now=now + step * (lease + 1))
        assert _messages(history, "To Second:%Workshop handover for task " + task + "%") == 2
        row = workshop_tasks.get(history, task)
        assert not row["archived"] and row["status"] == "open"
        assert workshop_tasks.claim(history, task, "second", "Second")


def test_released_task_named_successor_can_reclaim_without_archiving():
    with application_history() as history:
        task = _stopped_task(history)
        assert workshop_tasks.claim(history, task, "first", "First")
        workshop_tasks.update_session(history, task, {"handover": {"successor": "Second"}})
        assert workshop_tasks.release(history, task, "first", reason="manual")
        workshop_tasks.offer_handovers(history, [_agent("second", "Second")])
        assert workshop_tasks.claim(history, task, "second", "Second")
        row = workshop_tasks.get(history, task)
        assert row["status"] == "claimed" and not row["archived"]


def test_owner_now_in_another_project_is_not_asked():
    with application_history() as history:
        task = _stopped_task(history)
        workshop_tasks.offer_handovers(history, [{**_agent("first", "First"), "project": "Elsewhere"}])
        assert _messages(history, "%" + task + "%") == 0


def test_auto_resume_off_keeps_named_successors_only(monkeypatch):
    from nodelang import application_update
    monkeypatch.setattr(application_update, "saved_application_settings", lambda *a: {"auto_resume": False})
    with application_history() as history:
        task = _stopped_task(history)
        workshop_tasks.offer_handovers(history, [_agent("first", "First"), _agent("second", "Second")])
        assert "offered" not in workshop_tasks.get(history, task)["handover_route"]
        assert _messages(history, "%" + task + "%") == 0


def test_parallel_supervisors_send_exactly_one_resume():
    with application_history() as history:
        task = _stopped_task(history)
    gate, agents = threading.Barrier(8), [_agent("first", "First")]

    def supervisor():
        with application_history(busy_timeout_seconds=5.0) as history:
            gate.wait()
            workshop_tasks.offer_handovers(history, agents)

    racers = [threading.Thread(target=supervisor) for _ in range(8)]
    [racer.start() for racer in racers]
    [racer.join() for racer in racers]
    with application_history() as history:
        assert _messages(history, "To First:%Resume task " + task + "%") == 1
        assert len(workshop_tasks.get(history, task)["handover_route"]["tried"]) == 1
