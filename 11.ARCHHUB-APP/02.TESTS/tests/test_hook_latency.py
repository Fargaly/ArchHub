"""The running app answers routine safety checks over its pipe: a plain allow only (HOOKLATENCY).

Command strings here are only ever judged, never run.
"""
import json
import os
import sqlite3
from pathlib import Path

import pytest

from nodelang import decision_pipe
from nodelang import hook_decision as hooks

COLD = {"_cold_required": True}


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(tmp_path / "state"))
    (tmp_path / "state").mkdir(exist_ok=True)
    (tmp_path / "work").mkdir(exist_ok=True)
    hooks.write_permissions({"runMode": "Run, ask for risky"})


def _payload(tmp_path, tool, data):
    return {"hook_event_name": "PreToolUse", "session_id": "native-warm-1", "cwd": str(tmp_path / "work"),
            "tool_name": tool, "tool_input": data}


def _ask(tmp_path, tool, data, vendor="claude", **more):
    request = {"op": "decide_tool", "vendor": vendor, "payload": _payload(tmp_path, tool, data)}
    request["payload"].update(more)
    return decision_pipe.answer_for(request, os.environ)


def _traces(tmp_path):
    return list((tmp_path / "state").rglob("hook-decision/*.json"))


@pytest.mark.parametrize("tool,data", [
    ("Bash", {"command": "ls"}),
    ("Bash", {"command": "git status --short"}),
    ("Read", {"file_path": "a.txt"}),
    ("Write", {"file_path": "a.txt", "content": "hello"}),
])
def test_routine_work_gets_the_hooks_own_allow(tmp_path, tool, data):
    expected = hooks.render(hooks.decide(_payload(tmp_path, tool, data), "claude"), "claude")
    assert _ask(tmp_path, tool, data) == {"decision": expected}


@pytest.mark.parametrize("tool,data", [
    ("Bash", {"command": "rm a.txt"}),
    ("Bash", {"command": "git push origin main"}),
    ("Bash", {"command": "npm publish"}),
    ("Bash", {"command": "pip install requests"}),
    ("Bash", {"command": "cat $SOMEWHERE/a.txt"}),
    ("Bash", {"command": "cat ~/.ssh/id_rsa"}),
    ("Write", {"file_path": ".claude/settings.json", "content": "{}"}),
    ("Write", {"file_path": ".env", "content": "A=1"}),
    ("apply_patch", {"command": "*** Begin Patch\n*** Delete File: a.txt\n*** End Patch"}),
    ("SendMessage", {"to": "someone", "message": "hi"}),
    ("mcp__gmail__send_message", {"to": "a@example.com", "body": "hi"}),
    ("mcp__shop__create_payment", {"amount": 5}),
    ("SomethingNew", {"value": 1}),
])
def test_everything_else_goes_to_the_hook(tmp_path, tool, data):
    assert _ask(tmp_path, tool, data) == COLD


def test_a_call_without_a_folder_or_an_approval_goes_to_the_hook(tmp_path):
    assert _ask(tmp_path, "Bash", {"command": "ls"}, cwd="") == COLD
    assert _ask(tmp_path, "Bash", {"command": "ls"}, approval="social") == COLD
    assert _ask(tmp_path, "Bash", {"command": "ls"}, hook_event_name="PostToolUse") == COLD
    assert _ask(tmp_path, "Bash", {"command": "ls"}, vendor="other") == COLD
    assert decision_pipe.answer_for({"op": "take_permit", "digest": "x"}, os.environ) == COLD


def test_an_asked_call_makes_no_card_takes_no_permit_and_leaves_no_trace(tmp_path, monkeypatch):
    hooks.write_permissions({"tools": {"Write": "Ask"}}, writer=hooks.SETTINGS_WRITER)

    def never(*args, **kwargs):
        raise AssertionError("the app took, made, released or recorded something")

    for name in ("_take_permit", "_remember", "log_decision", "_release_draft_cards", "_release_routine_cards"):
        monkeypatch.setattr(hooks, name, never)
    payload = _payload(tmp_path, "Write", {"file_path": "a.txt", "content": "x"})
    assert hooks.decide(payload, "claude", app=True) is None
    assert not _traces(tmp_path)


def test_a_refused_call_is_left_to_the_hook_and_not_traced_by_the_app(tmp_path):
    hooks.write_permissions({"tools": {"Read": "Off"}}, writer=hooks.SETTINGS_WRITER)
    assert _ask(tmp_path, "Read", {"file_path": "a.txt"}) == COLD
    assert not _traces(tmp_path)
    assert hooks.decide(_payload(tmp_path, "Read", {"file_path": "a.txt"}), "claude")["verdict"] == "refuse"


def test_a_waiting_card_the_hook_would_release_keeps_the_call_cold(tmp_path):
    path = hooks._ask_path(os.environ)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"revision": 1, "holds": {"a": {
        "id": "a", "status": "pending", "replay": {"kind": "permit", "tool": "Bash"}}}}), encoding="utf-8")
    assert _ask(tmp_path, "Bash", {"command": "ls"}) == COLD


# ---- the scanner started ahead, and the declaration row kept between calls ---------------------------------------

# the tests run with a redirected profile, so the installed scanner is named from outside
_REAL_SCANNER = Path(os.environ.get("ARCHHUB_TEST_BETTERLEAKS") or "betterleaks-not-named")


class _Scanner:
    """A stand-in for one betterleaks process; how it misbehaves is its mode."""

    def __init__(self, args, mode="ok", rule="waiting"):
        self.report, self.mode, self.rule = Path(args[args.index("-r") + 1]), mode, rule
        self.returncode, self.texts, self.ended = (2 if mode == "dead" else None), [], False

    def poll(self):
        return self.returncode

    def kill(self):
        self.ended, self.returncode = True, -9

    def communicate(self, text=None, timeout=None):
        if text is None:
            return b"", b""
        self.texts.append(text)
        if self.mode == "slow":
            raise hooks.subprocess.TimeoutExpired("betterleaks", timeout)
        self.report.write_text({"garbage": "{not json", "empty": "", "silent-fail": "[]"}.get(
            self.mode, json.dumps([{"RuleID": self.rule}])), encoding="utf-8")
        self.returncode = 1
        return b"", b""


@pytest.fixture
def scanners(tmp_path, monkeypatch):
    """Fake waiting and cold scans; returns (environment, started processes, cold texts, the next mode)."""
    exe = tmp_path / "betterleaks.exe"
    exe.write_bytes(b"x")
    started, cold, mode = [], [], {"next": "ok"}
    monkeypatch.setattr(hooks, "_SCANNER_AHEAD", {"on": False, "held": []})

    def popen(args, **kwargs):
        started.append(_Scanner(args, mode["next"]))
        return started[-1]

    def run(args, input=None, **kwargs):
        cold.append(input)
        Path(args[args.index("-r") + 1]).write_text(json.dumps([{"RuleID": "cold"}]), encoding="utf-8")
        return hooks.subprocess.CompletedProcess(args, 1)

    monkeypatch.setattr(hooks.subprocess, "Popen", popen)
    monkeypatch.setattr(hooks.subprocess, "run", run)
    return {"ARCHHUB_BETTERLEAKS": str(exe)}, started, cold, mode


def _rules(result):
    assert result[0] == "ok"
    return [row["rule"] for row in result[1]]


@pytest.mark.parametrize("mode", ["dead", "slow", "garbage", "empty", "silent-fail", "busy"])
def test_a_waiting_scanner_without_a_sure_answer_means_a_cold_scan(scanners, mode):
    environment, _started, cold, following = scanners
    following["next"] = "ok" if mode == "busy" else mode
    hooks.scan_ahead(environment)
    hooks._SCANNER_AHEAD["on"] = False  # no refill in this test
    if mode == "busy":
        hooks._SCANNER_AHEAD["held"].pop()  # another call has it
    assert _rules(hooks.scan_secrets("text", environment)) == ["cold"]
    assert cold == [b"text"]


def test_each_scanner_process_judges_one_text_only(scanners):
    environment, started, cold, _mode = scanners
    hooks.scan_ahead(environment)
    hooks._SCANNER_AHEAD["on"] = False
    assert _rules(hooks.scan_secrets("first", environment)) == ["waiting"]
    assert _rules(hooks.scan_secrets("second", environment)) == ["cold"]
    assert started[0].texts == [b"first"] and cold == [b"second"] and not hooks._SCANNER_AHEAD["held"]


def test_no_scanner_is_left_when_archhub_quits(scanners):
    environment, started, _cold, _mode = scanners
    hooks.scan_ahead(environment)
    folder = started[0].report.parent
    hooks.end_scanner_ahead()
    hooks.scan_ahead(environment)  # a refill still on its way starts nothing
    assert started[0].ended and len(started) == 1 and not hooks._SCANNER_AHEAD["held"] and not folder.exists()


@pytest.mark.skipif(not _REAL_SCANNER.is_file(), reason="no installed betterleaks")
def test_the_real_waiting_scanner_answers_alone_and_ends_with_its_stdin(tmp_path, monkeypatch):
    environment = {"ARCHHUB_BETTERLEAKS": str(_REAL_SCANNER)}
    monkeypatch.setattr(hooks, "_SCANNER_AHEAD", {"on": False, "held": []})
    hooks.scan_ahead(environment)
    hooks._SCANNER_AHEAD["on"] = False
    with monkeypatch.context() as held:
        held.setattr(hooks.subprocess, "run", lambda *a, **k: pytest.fail("scanned cold"))
        assert hooks.scan_secrets("meeting notes", environment)[:2] == ("ok", [])
    hooks.scan_ahead(environment)
    _binary, process, folder = hooks._SCANNER_AHEAD["held"].pop()
    process.stdin.close()  # what a stopped ArchHub leaves behind
    assert process.wait(timeout=30) in (0, 1)
    folder.cleanup()


def test_the_declaration_row_is_dropped_when_the_counter_changes_or_cannot_be_read(tmp_path, monkeypatch):
    monkeypatch.setattr(hooks, "_DECLARATION_SEEN", {})
    db = sqlite3.connect(tmp_path / "store.sqlite3")
    db.execute("CREATE TABLE workshop_declarations(root TEXT, record TEXT)")
    db.execute("CREATE TABLE workshop_declarations_version(singleton INTEGER PRIMARY KEY, counter INTEGER)")
    db.execute("INSERT INTO workshop_declarations_version VALUES (1, 1)")

    def put(task):
        db.execute("DELETE FROM workshop_declarations")
        db.execute("INSERT INTO workshop_declarations VALUES ('a', ?)",
                   (json.dumps({"session": "native-1", "work": task}),))

    def work():
        return json.loads(hooks._declaration_record(db, "native-1"))["work"]

    put("one")
    assert work() == "one"
    put("two")
    assert work() == "one"  # nothing said it changed
    db.execute("UPDATE workshop_declarations_version SET counter=2")
    assert work() == "two"
    put("three")
    db.execute("DELETE FROM workshop_declarations_version")
    assert work() == "three" and not hooks._DECLARATION_SEEN
    db.close()
