"""Codex's native PreToolUse hook cannot hold a call: it parses "ask" but runs the call (developers.openai.com/codex/hooks,
"parsed but not supported yet ... continues the tool call"). So for Codex an ask is a deny naming the card; his
Approve opens a one-shot permit that the exact same call (tool, input, cwd, session) takes once on retry.

Driven through the real hook entry (hook_decision.py --vendor codex, the command ~/.codex/hooks.json runs) with
Codex's documented PreToolUse payload; the approval store is the test state directory, never his.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

HOOK = Path(__file__).resolve().parents[2] / "01.APP" / "nodelang" / "hook_decision.py"
import test_approval_end_to_end as e2e  # noqa: E402

app = e2e.app  # B10 real server process (D-085 rev 2): a held call needs the running app

PATCH = "*** Begin Patch\n*** Add File: notes.txt\n+hello\n*** End Patch\n"


def _codex(cwd, patch=PATCH, session="codex-session-1", env=None):
    payload = {"session_id": session, "transcript_path": None, "cwd": str(cwd), "hook_event_name": "PreToolUse",
               "model": "gpt-test", "turn_id": "turn-1", "permission_mode": "default", "tool_name": "apply_patch",
               "tool_use_id": "call-1", "tool_input": {"command": patch}}
    done = subprocess.run([sys.executable, "-B", str(HOOK), "--vendor", "codex"], input=json.dumps(payload).encode(),
                          capture_output=True, timeout=120, env=dict(env or os.environ))
    assert done.returncode == 0, done.stderr.decode(errors="replace")
    return json.loads(done.stdout)


def _ask_me(env=None):
    from nodelang import hook_decision
    settings = hook_decision._settings_dir(env or os.environ)
    settings.mkdir(parents=True, exist_ok=True)
    (settings / "settings.json").write_text(json.dumps({hook_decision.RUN_MODE_KEY: "Ask me"}), encoding="utf-8")


def _holds(env=None):
    from nodelang import hook_decision
    path = hook_decision._ask_path(env or os.environ)
    return json.loads(path.read_text(encoding="utf-8"))["holds"] if path.is_file() else {}


def _denied_card(out, env=None):
    hook = out["hookSpecificOutput"]
    assert hook["permissionDecision"] == "deny", out   # base ccf819d9 returned "ask": Codex ran the call
    card = next(row for row in _holds(env).values() if "(%s)" % row["id"] in hook["permissionDecisionReason"])
    assert card["status"] == "pending" and 'card "Edit"' in hook["permissionDecisionReason"]
    return card


def test_codex_ask_is_a_deny_with_the_card_and_his_approve_lets_the_exact_retry_run_once(app):
    """D-085 rev 2 (B10 merge): a held call needs the running app, so this runs against B10's real server process
    (test_approval_end_to_end's app fixture); his Approve is Studio's answerApproval route with session and CSRF."""
    env, tmp_path = app["env"], app["dir"]
    _ask_me(env)
    outside = tmp_path / "outside"
    other = tmp_path / "other"
    outside.mkdir()
    other.mkdir()
    card = _denied_card(_codex(outside, env=env), env)
    assert _denied_card(_codex(outside, env=env), env)["id"] == card["id"]  # waiting: the same card, not a second one

    assert e2e._approve_in_studio(app, card)["result"]["status"] == "approved"
    assert _codex(outside, patch=PATCH.replace("hello", "changed"), env=env)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert _codex(other, env=env)["hookSpecificOutput"]["permissionDecision"] == "deny"           # another folder
    assert _codex(outside, session="codex-session-2", env=env)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert _codex(outside, env=env) == {}                                                          # the exact retry runs
    replay = _denied_card(_codex(outside, env=env), env)                                           # once
    assert replay["id"] != card["id"] and _holds(env)[card["id"]]["permit_open"] is False


def test_codex_write_in_a_registered_folder_runs_with_no_card(tmp_path):
    from nodelang import hook_decision
    _ask_me()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (hook_decision._settings_dir(os.environ) / "workspaces.json").write_text(
        json.dumps({"roots": [{"path": str(workspace)}]}), encoding="utf-8")
    assert _codex(workspace) == {}
    assert not [row for row in _holds().values() if row["status"] == "pending"]


def test_codex_ask_with_no_saved_card_still_denies():
    from nodelang import hook_decision
    out = hook_decision.render({"verdict": "ask", "action": "write", "rules": ["ask-first"], "notes": ["x"]}, "codex")
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "No approval card could be saved" in out["hookSpecificOutput"]["permissionDecisionReason"]
