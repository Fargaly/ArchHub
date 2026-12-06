"""Founder requests: his words kept verbatim with a stable id; founder briefs need his words + a Principle line;
routine work passes untouched; the release court fails a change reviewed as covering only the example.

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


def test_founder_brief_without_his_words_is_refused_and_with_them_accepted(state):
    relay = {"words": WORDS, "source": "whatsapp"}
    with pytest.raises(ValueError, match=r"^Refused: the brief for REQ-[0-9a-f]{10} does not quote his words verbatim"):
        _create({"title": "Make the Settings screen faster", "founder": relay})
    with pytest.raises(ValueError, match=r"^Refused: no \"Principle:\" line"):
        _create({"title": "Founder: \"" + WORDS + "\"\nTest cases:\n- Settings", "founder": relay})
    with pytest.raises(ValueError, match=r"^Refused: an example sits outside"):
        _create({"title": "\"" + WORDS + "\"\nPrinciple: fast screens, e.g. Settings", "founder": relay})
    with pytest.raises(ValueError, match=r"^Refused: REQ-00000000aa is not a recorded founder request"):
        _create({"title": GOOD, "intent": "REQ-00000000aa"})
    made = _create({"title": GOOD, "founder": relay})
    task = made["task"]
    assert made["request_id"].startswith("REQ-") and task["purpose"] == made["request_id"]
    acceptance = task["acceptance"]
    assert acceptance["request"] == made["request_id"]
    assert acceptance["criteria"][0].startswith("Principle holds everywhere it applies, not only in the test cases: "
                                                "every screen opens in under a second, app-wide.")
    assert "Test case: the Settings screen he named opens in under a second" in acceptance["criteria"]
    # a later edit cannot drop the principle and keep only the example
    with application_history() as history:
        owner = task["owner"]
        with pytest.raises(ValueError, match="Keep the founder's principle"):
            workshop_tasks.acceptance_update(history, task["id"], owner,
                {"criteria": ["Test case: the Settings screen he named opens in under a second"], "reviewer": "qa"})
    # citing the recorded id (no relay) needs the same quote
    with pytest.raises(ValueError, match="does not quote his words"):
        _create({"title": "Follow-up for " + made["request_id"] + "\nPrinciple: faster"})


def test_send_brief_is_guarded_but_replies_reports_and_routine_notes_pass(state):
    relay = {"words": WORDS, "source": "voice"}
    with pytest.raises(ValueError, match="^Refused: the brief for REQ-"):
        call("send", {"to": "*", "text": "Builder: make Settings fast", "founder": relay}, {}, peer=_peer())
    sent = call("send", {"to": "*", "text": GOOD, "founder": relay}, {}, peer=_peer())
    with application_history() as history:
        content = history._db.execute("SELECT content FROM messages WHERE id=?", (sent["message_id"],)).fetchone()[0]
    rid = founder_requests.REQUEST_ID.search(content).group(0)
    assert content.startswith("To *:\nRequest " + rid + "\n")
    # a report back citing the id, a message to the founder, and routine notes are never refused (F4)
    call("send", {"to": "*", "text": "done " + rid, "reply_to": sent["message_id"]}, {}, peer=_peer())
    call("send", {"to": "founder", "text": "status on " + rid}, {}, peer=_peer())
    call("send", {"to": "*", "text": "rebased wt-x, e.g. tidy imports"}, {}, peer=_peer())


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
