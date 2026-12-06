"""Court: a workspace gate routed through the fixed hook launcher is still the same gate.

The workspace calls every governance hook as `python hook_entry.py <script> args` so a moved
script never breaks a running agent session. The app's hook reader must see the script behind
the launcher, or it loses the existing scope-gate binding and its in-place spelling repair."""
import json
import sys

from nodelang import workshop_config as config


def _gate(tmp_path):
    hooks = tmp_path / "00.GOVERNANCE" / "03.AGENT-HOOKS"
    hooks.mkdir(parents=True)
    for name in ("hook_entry.py", "agent_scope_gate.py"):
        (hooks / name).write_text("", encoding="utf-8")
    return hooks / "hook_entry.py", hooks / "agent_scope_gate.py"


def test_the_launcher_spelling_reads_as_the_script_behind_it(tmp_path):
    entry, gate = _gate(tmp_path)
    python = sys.executable.replace("\\", "/")
    direct = {"type": "command", "command": f'"{python}" "{gate.as_posix()}" --vendor claude'}
    routed = {"type": "command", "command": f'& "{python}" {entry.as_posix()} {gate.as_posix()} --vendor claude'}
    assert config._hook_command_parts(routed) == (python, gate.as_posix(), ("--vendor", "claude"))
    assert config._hook_command_identity(routed) == config._hook_command_identity(direct)


def test_an_existing_routed_gate_is_still_the_observed_binding(tmp_path):
    entry, gate = _gate(tmp_path)
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    python = sys.executable.replace("\\", "/")
    hook = {"type": "command", "command": f'"{python}" {entry.as_posix()} {gate.as_posix()} --vendor claude'}
    (home / ".claude" / "settings.json").write_text(json.dumps({"hooks": {
        "PreToolUse": [{"matcher": "Write|Edit|Bash", "hooks": [hook]}],
        "PostToolUse": [{"matcher": "Write|Edit", "hooks": [hook]}]}}), encoding="utf-8")
    # the gate markers name 00.GOVERNANCE/03.AGENT-HOOKS/agent_scope_gate.py
    binding = config.observed_client_hook_binding("claude-code", home=home, optional=True)
    assert binding is not None and binding[1] == gate.as_posix()
