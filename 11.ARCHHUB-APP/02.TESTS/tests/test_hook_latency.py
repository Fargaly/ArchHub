"""The running app answers routine safety checks over its pipe: a plain allow only (HOOKLATENCY).

Command strings here are only ever judged, never run.
"""
import json
import os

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
