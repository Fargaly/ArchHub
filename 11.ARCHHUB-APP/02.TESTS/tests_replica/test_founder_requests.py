"""Founder requests: his words kept verbatim with a stable id; a brief is never refused for how it is
written; routine work passes untouched; the release court fails a change reviewed as covering only the example.

Real Workshop SQLite file in a temp state dir, the real call() entry agents use, a real git repo. No mocks.
"""
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import psutil
import pytest

from nodelang import founder_requests, workshop_tasks
from nodelang.workshop_mailbox import application_history, call

WORDS = "every screen must open in under a second, the whole app"
GOOD = ("Founder, verbatim: \"" + WORDS + "\"\n"
        "Principle: every screen opens in under a second, app-wide.\n"
        "Test cases:\n- the Settings screen he named opens in under a second\n- Home opens in under a second")


def _peer():
    process = psutil.Process()
    return SimpleNamespace(pid=process.pid, created_at=process.create_time(), cwd=os.getcwd())


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(tmp_path))
    return tmp_path


def _create(body):
    return call("task_create", body, {}, peer=_peer())


def test_relayed_words_are_kept_verbatim_with_a_stable_id_and_fed_to_the_writer(state):
    with application_history() as history:
        first = founder_requests.record(history, WORDS, "chat", by="coordinator")
        again = founder_requests.record(history, "  " + WORDS.replace(" ", "  ") + " ", "chat")
        assert first["new"] and not again["new"] and again["id"] == first["id"]
        row = founder_requests.get(history, first["id"])
        assert row["words"] == WORDS and row["source"] == "chat" and row["at"]
        # the row reaches the one workbook writer as a Workshop message to research (queued while none is live)
        state_, _, message = row["ledger"].partition(":")
        assert state_ in ("queued", "sent")
        content = history._db.execute("SELECT content FROM messages WHERE id=?", (message,)).fetchone()[0]
        assert content.startswith("To research:\n") and first["id"] in content and content.endswith(WORDS)


def test_founder_work_is_recorded_and_accepted_however_it_is_written(state):
    """His order 2026-12-29: no invented refusals. His words are still recorded, each time, and become the acceptance."""
    relay = {"words": WORDS, "source": "whatsapp"}
    for title in ("Make the Settings screen faster", "\"" + WORDS + "\"\nTest cases:\n- Settings",
                  "\"" + WORDS + "\"\nPrinciple: fast screens, e.g. Settings"):
        made = _create({"title": title, "founder": relay})
        assert made["request_id"].startswith("REQ-") and made["task"]["acceptance"]["request"] == made["request_id"]
        with application_history() as history:
            assert founder_requests.get(history, made["request_id"])["words"] == WORDS
    plain = _create({"title": "Another piece, no principle line", "founder": relay})["task"]["acceptance"]
    assert plain["criteria"] == ["What he asked for works: " + WORDS]
    unknown = _create({"title": "Work for a request nobody recorded", "intent": "REQ-00000000aa"})
    assert "request_id" not in unknown and unknown["task"]["purpose"] == "REQ-00000000aa"


def test_a_principle_and_test_cases_he_gives_become_the_acceptance(state):
    made = _create({"title": GOOD, "founder": {"words": WORDS, "source": "whatsapp"}})
    task = made["task"]
    assert task["purpose"] == made["request_id"]
    acceptance = task["acceptance"]
    assert acceptance["criteria"][0].startswith("Principle holds everywhere it applies, not only in the test cases: "
                                                "every screen opens in under a second, app-wide.")
    assert "Test case: the Settings screen he named opens in under a second" in acceptance["criteria"]
    # a later edit that names only the example keeps the principle beside it
    case = "Test case: the Settings screen he named opens in under a second"
    with application_history() as history:
        workshop_tasks.acceptance_update(history, task["id"], task["owner"], {"criteria": [case, case], "reviewer": "qa"})
        assert workshop_tasks.get(history, task["id"])["acceptance"]["criteria"] == [acceptance["principle"], case]


def test_a_relayed_message_is_recorded_and_sent_however_it_is_written(state):
    relay = {"words": WORDS, "source": "voice"}
    for text in ("Builder: make Settings fast", GOOD):
        sent = call("send", {"to": "*", "text": text, "founder": relay}, {}, peer=_peer())
        with application_history() as history:
            content = history._db.execute("SELECT content FROM messages WHERE id=?", (sent["message_id"],)).fetchone()[0]
            rid = founder_requests.REQUEST_ID.search(content).group(0)
            assert founder_requests.get(history, rid)["words"] == WORDS
        assert content == "To *:\nRequest " + rid + "\n" + text
    for body in ({"to": "*", "text": "new thread on " + rid}, {"to": "*", "text": "done " + rid, "reply_to": sent["message_id"]},
                 {"to": "founder", "text": "status on " + rid}, {"to": "*", "text": "rebased wt-x, e.g. tidy imports"}):
        call("send", body, {}, peer=_peer())


def test_routine_task_passes_untouched(state):
    made = _create({"title": "Housekeeping: prune stale worktrees, e.g. wt-old"})
    assert made["task"]["title"].startswith("Housekeeping") and "request_id" not in made
    assert not (made["task"].get("acceptance") or {}).get("criteria")


def test_whatsapp_founder_channel_messages_become_requests(state):
    found = [{"chat_id": "c@g.us", "from_me": True, "sender": "1", "text": "[voice] fix it everywhere", "ts": 1,
              "message_id": "m1"},
             {"chat_id": "c@g.us", "from_me": False, "sender": "9", "text": "someone else", "message_id": "m2"},
             {"chat_id": "other@g.us", "from_me": True, "sender": "1", "text": "not his channel", "message_id": "m3"},
             {"chat_id": "c@g.us", "from_me": False, "sender": "1", "text": "[image]", "message_id": "m4"}]
    ids = founder_requests.capture_whatsapp(found, "c@g.us", {"1"})
    with application_history() as history:
        rows = [founder_requests.get(history, rid) for rid in ids]
    assert [(r["source"], r["words"]) for r in rows] == [("voice", "fix it everywhere")]
    assert founder_requests.capture_whatsapp(found, "c@g.us", {"1"}) == ids   # same message, same request


def _git(repo, *args):
    done = subprocess.run(["git", "-c", "core.longpaths=true", "-C", str(repo), *args], capture_output=True, text=True,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def test_release_court_fails_example_only_and_unreviewed_changes(state, tmp_path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "03.TOOLS" / "tools" / "real_app_check"))
    import request_court
    with application_history() as history:
        rid = founder_requests.record(history, WORDS, "chat")["id"]
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "builder@example.invalid")
    _git(repo, "config", "user.name", "Builder")
    (repo / "a.txt").write_text("a")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "base")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "settings.js").write_text("fast")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "Settings opens fast\n\nRequest: " + rid)
    (repo / "chore.txt").write_text("x")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "chore: tidy")
    head = _git(repo, "rev-parse", "HEAD")
    report = request_court.check(repo, base, head)
    assert report["verdict"] == "FAIL" and report["requests"][0]["reason"].startswith("no recorded reviewer verdict")
    assert len(report["routine_commits"]) == 1 and report["requests"][0]["files"] == ["settings.js"]
    assert request_court.main(["verdict", rid, "--release", head, "--covers", "example_only", "--reviewer", "qa",
                               "--evidence", "only Settings changed; Home and Canvas still slow"]) == 0
    report = request_court.check(repo, base, head)
    assert report["verdict"] == "FAIL" and "covers only the example case" in report["requests"][0]["reason"]
    request_court.main(["verdict", rid, "--release", head, "--covers", "principle", "--reviewer", "Builder",
                        "--evidence", "x"])
    assert "reviewer authored" in request_court.check(repo, base, head)["requests"][0]["reason"]
    request_court.main(["verdict", rid, "--release", head, "--covers", "principle", "--reviewer", "qa",
                        "--evidence", "every screen measured under a second on the built app"])
    passed = request_court.check(repo, base, head)
    assert passed["verdict"] == "PASS" and passed["requests"][0]["words"] == WORDS
    assert json.dumps(passed)
