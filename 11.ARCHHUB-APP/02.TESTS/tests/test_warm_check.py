"""The warm full check answers exactly as the hook the agent would have started (HOOKLATENCY).

Each call goes through both routes on two equal state folders: the cold route is hook_decision.py run as the hook,
the warm route is the pipe's check handed to a process started ahead. Command strings are judged, never run.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from nodelang import decision_pipe
from nodelang import hook_decision as hooks

SCRIPT = Path(hooks.__file__)
# The hook as the agent starts it, with its "too late" timer off: a busy PC must not decide this comparison.
UNTIMED = (f"import sys; sys.path.insert(0, {str(SCRIPT.parent.parent)!r}); "
           "from nodelang import hook_decision as h; h._LATE_AFTER = 600; raise SystemExit(h.main(sys.argv[1:]))")
PYTHON = str(Path(sys.executable).with_name("python.exe")) if os.name == "nt" else sys.executable

CALLS = [
    ("Read", {"file_path": "a.txt"}),
    ("Read", {"file_path": ".env"}),
    ("Grep", {"pattern": "x", "path": "."}),
    ("Bash", {"command": "ls"}),
    ("Bash", {"command": "git status --short"}),
    ("Bash", {"command": "cat $LOCALAPPDATA/ArchHub/BUILD_ID"}),
    ("Bash", {"command": "cat $WARM_TARGET/a.txt"}),
    ("Bash", {"command": "python - <<'EOF'\nprint(1)\nEOF"}),
    ("Bash", {"command": "python - <<'EOF'\nimport os\nos.remove('a.txt')\nEOF"}),
    ("Bash", {"command": "rm a.txt"}),
    ("Bash", {"command": "rm -rf $WARM_TARGET/build"}),
    ("Bash", {"command": "rm -rf ../elsewhere"}),
    ("PowerShell", {"command": "Remove-Item -Recurse $env:WARM_TARGET"}),
    ("Bash", {"command": "git push origin main"}),
    ("Bash", {"command": "npm publish"}),
    ("Bash", {"command": "vercel deploy --prod"}),
    ("Bash", {"command": "curl -X POST https://api.stripe.com/v1/charges -d amount=5"}),
    ("Bash", {"command": "pip install requests"}),
    ("Bash", {"command": "cat ~/.ssh/id_rsa"}),
    ("Write", {"file_path": "a.txt", "content": "hello"}),
    ("Write", {"file_path": ".env", "content": "A=1"}),
    ("Write", {"file_path": ".claude/settings.json", "content": "{}"}),
    ("SendMessage", {"to": "someone", "message": "hi"}),
    ("mcp__gmail__send_message", {"to": "a@example.com", "body": "hi"}),
    ("mcp__shop__create_payment", {"amount": 5}),
    ("apply_patch", {"command": "*** Begin Patch\n*** Delete File: a.txt\n*** End Patch"}),
    ("SomethingNew", {"value": 1}),
]
MODES = ("Ask me", "Run, ask for risky", "Run without asking", "Plan only")


class UntimedChecks(decision_pipe.Checks):
    """The same spares, their "too late" timer off too."""

    def _start(self):
        code = UNTIMED.replace("h.main(sys.argv[1:])", "h._warm_call()")
        return decision_pipe._stamp(), subprocess.Popen([PYTHON, "-c", code], stdin=subprocess.PIPE,
                                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)


def _seed(root, mode, monkeypatch):
    work, state = root / "Workspace" / "Project", root / "state"
    work.mkdir(parents=True)
    state.mkdir()
    (work / "a.txt").write_text("x", encoding="utf-8")
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(state))
    hooks.write_permissions({"runMode": mode, "tools": {"Grep": "Ask", "SomethingNew": "Off"}},
                            writer=hooks.SETTINGS_WRITER)
    roots = hooks._settings_dir(os.environ) / "workspaces.json"
    roots.parent.mkdir(parents=True, exist_ok=True)
    roots.write_text(json.dumps({"roots": [{"root_id": "p1", "label": "Project", "path": str(work),
                                            "state": "registered"}]}), encoding="utf-8")
    return work, state


def _what_happened(environment, answer, code):
    """The answer plus the cards the decision made (ids and times differ between runs)."""
    held = hooks._ask_path(environment)
    rows = hooks._read_holds(held)["holds"].values() if held.is_file() else []
    cards = sorted((str(row.get("title")), str(row.get("rule")), str(row.get("status"))) for row in rows)
    return answer, code, cards


@pytest.mark.parametrize("mode", MODES)
def test_the_warm_check_answers_as_the_hook_does(tmp_path, monkeypatch, mode):
    work, state = _seed(tmp_path / "seed", mode, monkeypatch)
    start = tmp_path / "seed-state-copy"
    shutil.copytree(state, start)
    checks = UntimedChecks()
    agent = {**os.environ, "ARCHHUB_TEST_STATE_DIR": str(state), "WARM_TARGET": str(work)}
    different = []
    try:
        # one mode runs every call; the others only those a mode can change (each pair costs two full checks)
        reads = ("Read", "Grep")
        calls = CALLS if mode == "Ask me" else [c for c in CALLS if c[0] not in reads and c[1] not in (
            {"command": "ls"}, {"command": "git status --short"}, {"command": "cat $LOCALAPPDATA/ArchHub/BUILD_ID"})]
        for tool, data in calls:
            raw = json.dumps({"hook_event_name": "PreToolUse", "session_id": "warm-1", "cwd": str(work),
                              "tool_name": tool, "tool_input": data})
            routes = []
            for warm in (False, True):
                shutil.rmtree(state)
                shutil.copytree(start, state)
                if warm:
                    reply = decision_pipe.check_for(
                        {"op": "check", "vendor": "claude", "raw": raw, "cwd": str(work), "env": agent,
                         "within": 600}, agent, checks)
                    assert "decision" in reply, (tool, data, reply)
                    routes.append(_what_happened(agent, reply["decision"], reply["code"]))
                else:
                    ran = subprocess.run([PYTHON, "-c", UNTIMED, "--vendor", "claude"], input=raw.encode("utf-8"),
                                         capture_output=True, env=agent, cwd=str(work), timeout=120)
                    routes.append(_what_happened(agent, json.loads(ran.stdout), ran.returncode))
            if routes[0] != routes[1]:
                different.append((tool, data, routes))
            print("DIFF" if routes[0] != routes[1] else "same", mode, tool, json.dumps(data)[:60],
                  *(routes if routes[0] != routes[1] else ()), flush=True)
    finally:
        checks.close()
    assert not different, "\n".join(f"{tool} {json.dumps(data)[:80]}\n  cold {a!r}\n  warm {b!r}"
                                    for tool, data, (a, b) in different)


def test_a_check_for_another_state_folder_or_an_approval_is_left_to_the_launcher(tmp_path, monkeypatch):
    work, _state = _seed(tmp_path / "seed", "Ask me", monkeypatch)
    here = dict(os.environ)
    good = {"op": "check", "vendor": "claude", "raw": "{}", "cwd": str(work), "env": here, "within": 5}
    for wrong in ({"env": {**here, "ARCHHUB_TEST_STATE_DIR": str(tmp_path / "other")}}, {"vendor": "x"},
                  {"raw": "not json"}, {"raw": '{"approval": "social"}'}, {"within": 0},
                  {"cwd": str(tmp_path / "missing")}, {"env": {"A": 1}}):
        assert decision_pipe.check_for({**good, **wrong}, here, None) == {"_cold_required": True}, wrong


def test_a_late_check_holds_a_variable_read_and_a_delete(tmp_path, monkeypatch):
    work, _state = _seed(tmp_path / "seed", "Run, ask for risky", monkeypatch)

    def late(command):
        return hooks._late_event({"hook_event_name": "PreToolUse", "session_id": "late-1", "cwd": str(work),
                                  "tool_name": "Bash", "tool_input": {"command": command}}, "claude", os.environ)

    assert late("x=$(cat a.txt); echo $x") is None  # a variable can point at a private file
    for harm in ("rm a.txt", "cat a.txt > b.txt", "git push origin main", "cat ~/.ssh/id_rsa"):
        assert late(harm) is None, harm
    assert "saved hook rules" in hooks._REASONS["check-late"]
