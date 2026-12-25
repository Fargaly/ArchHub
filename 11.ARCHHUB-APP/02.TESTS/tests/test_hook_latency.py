"""Read admission keeps restrictions without loading grant credentials or running effects."""
import json
import os

import pytest

from nodelang import hook_decision as hooks


@pytest.mark.parametrize("command", [
    "Get-Content C:/Users/fargaly/00.ARCHUB/00.GOVERNANCE/03.AGENT-HOOKS/hook_entry.py",
    "Get-ChildItem C:/Users/fargaly/00.ARCHUB/00.GOVERNANCE/03.AGENT-HOOKS | Select-Object Name",
    "Get-Process -Name hook_entry -ErrorAction SilentlyContinue",
    "Get-Content C:/Users/fargaly/.claude/settings.json; Get-Process -Name hook_entry",
    "Get-ChildItem 00.GOVERNANCE/03.AGENT-HOOKS | Select-Object Name,Length; git status --short",
    'Get-Content "$HOME/.claude/hooks/hook_entry.py" | Select-Object -First 3; Get-Process python',
    'Get-ChildItem "$env:LOCALAPPDATA/ArchHub/runtime-context/hook-decision" | Select-Object Name',
])
def test_read_only_hook_file_commands_are_not_settings_changes(command, tmp_path):
    payload = {"tool_name": "exec_command", "tool_input": {"cmd": command}, "cwd": str(tmp_path)}
    event = hooks.normalize(payload, "codex")
    action, _ = hooks.classify(event, os.environ)
    assert hooks.protected_config_for(event, action, os.environ) == ("", "")
    decision = hooks.decide(payload, "codex")
    assert decision["verdict"] in ("allow", "organize"), decision


def test_hook_reader_does_not_hide_a_settings_write(tmp_path):
    path = str(tmp_path / "00.GOVERNANCE/03.AGENT-HOOKS/hook_entry.py")
    command = f"Get-Content '{path}'; Set-Content '{path}' x"
    event = hooks.normalize({"tool_name": "exec_command", "tool_input": {"cmd": command},
                             "cwd": str(tmp_path)}, "codex")
    action, _ = hooks.classify(event, os.environ)
    assert hooks.protected_config_for(event, action, os.environ) == ("ask", "security-config")


def test_read_keeps_off_and_ask_without_loading_grant_credentials(tmp_path, monkeypatch):
    path = tmp_path / "permissions.json"
    path.write_text(json.dumps({"tools": {"read": "Allowed", "fetch": "Ask", "search": "Off"}}))

    def vault(*args):
        pytest.fail("A read loaded the credential store to verify an unused Allowed grant")

    monkeypatch.setattr(hooks, "_credential", vault)
    permissions = hooks.read_permissions(path=path, read_only=True)
    assert permissions["tools"] == {"fetch": "Ask", "search": "Off"}
    for tool, expected in (("read", None), ("fetch", ("ask", "tool-ask")),
                           ("search", ("refuse", "tool-off"))):
        event = hooks.normalize({"tool_name": tool, "tool_input": {}}, "codex")
        assert hooks.mode_verdict(event, "read", permissions, os.environ) == expected


def test_plain_read_never_releases_other_approval_cards(monkeypatch, tmp_path):
    def release(*args):
        pytest.fail("An unrelated read tried to replay an approval card")

    monkeypatch.setattr(hooks, "_release_draft_cards", release)
    monkeypatch.setattr(hooks, "_release_routine_cards", release)
    decision = hooks.decide({"tool_name": "Read", "tool_input": {"file_path": str(tmp_path / "source.py")},
                             "cwd": str(tmp_path)}, "codex")
    assert decision["verdict"] in ("allow", "organize")
    assert decision["action"] == "read"


@pytest.mark.parametrize("tool,args,scans", [
    ("mcp__archhub_agent_coordination__send", {"to": "*", "text": "Milestone 20261217"}, False),
    ("mcp__gmail__send_email", {"to": "someone@example.com", "body": "Contact +12025550123"}, True),
])
def test_pii_scans_the_account_boundary(tool, args, scans, monkeypatch, tmp_path):
    called = []

    def scan(text):
        called.append(text)
        return "failed", [], "test scanner unavailable"

    monkeypatch.setattr(hooks, "scan_pii", scan)
    monkeypatch.setattr(hooks, "scan_secrets", lambda *a, **k: ("ok", [], "test"))
    decision = hooks.decide({"tool_name": tool, "tool_input": args, "cwd": str(tmp_path)}, "codex")
    assert bool(called) is scans
    if scans:
        assert decision["verdict"] == "refuse"
        assert "pii-scan-unavailable" in decision["rules"]
    else:
        assert decision["verdict"] in ("allow", "organize")


def test_effect_permissions_still_verify_allowed_signature(tmp_path, monkeypatch):
    path = tmp_path / "permissions.json"
    path.write_text(json.dumps({"tools": {"write": "Allowed", "fetch": "Ask", "search": "Off"}}))
    calls = []
    monkeypatch.setattr(hooks, "_signed_tools", lambda *args: calls.append(args) or False)
    permissions = hooks.read_permissions(path=path)
    assert calls
    assert permissions["tools"] == {"fetch": "Ask", "search": "Off"}


def test_read_still_verifies_standing_grants(tmp_path, monkeypatch):
    path = tmp_path / "permissions.json"
    path.write_text(json.dumps({"tools": {"read": "Ask"},
                                "standing": {"General": {"read": "Allow", "send": "Ask"}}}))
    calls = []
    monkeypatch.setattr(hooks, "_signed_tools", lambda *args: calls.append(args) or False)
    permissions = hooks.read_permissions(path=path, read_only=True)
    assert calls, "Standing Allow must still verify its signature"
    assert permissions["standing"]["General"] == {"send": "Ask"}
    assert permissions["tools"]["read"] == "Ask"


@pytest.mark.parametrize("payload", [
    {"approval": "ask", "tool_name": "Read", "tool_input": {}},
    {"tool_name": "Write", "tool_input": {"file_path": "new.py", "content": "pass"}},
    {"tool_name": "Read"},
    {"hook_event_name": "PostToolUse", "tool_name": "Read", "tool_input": {}},
])
def test_warm_broker_cannot_approve_or_execute_effects(payload, monkeypatch):
    def decision(*args, **kwargs):
        pytest.fail("Warm read broker entered an effect or malformed request")
    monkeypatch.setattr(hooks, "decide", decision)
    assert hooks._broker_read_decision({"payload": payload, "vendor": "codex"}, os.environ) == {}


@pytest.mark.parametrize("vendor", ["codex", "claude", "gemini"])
def test_warm_broker_uses_the_real_decision_and_vendor_wire(vendor, tmp_path):
    payload = {"tool_name": "Read", "tool_input": {"file_path": str(tmp_path / "source.py")}}
    if vendor == "gemini":
        payload["hook_event_name"] = "BeforeTool"
    result = hooks._broker_read_decision({"payload": payload, "vendor": vendor}, os.environ)
    assert "decision" in result
    assert result["decision"] == hooks.render(hooks.decide(payload, vendor), vendor)


def test_warm_ask_read_never_consumes_a_permit(monkeypatch):
    permissions = {**hooks.checked_permissions({}), "tools": {"read": "Ask"}}
    monkeypatch.setattr(hooks, "read_permissions", lambda *a, **k: permissions)
    monkeypatch.setattr(hooks, "standing_verdict", lambda *a, **k: (False, None))
    monkeypatch.setattr(hooks, "_take_permit", lambda *a, **k: pytest.fail("Warm read consumed a permit"))
    payload = {"tool_name": "Read", "tool_input": {}}
    assert hooks._broker_read_decision({"payload": payload, "vendor": "codex"}, os.environ) == {}


@pytest.mark.parametrize("tool,args", [
    ("Write", {"file_path": "new.py", "content": "pass"}),
    ("Bash", {"command": "git status"}),
    ("Bash", {"command": "mkdir build && echo done"}),
    ("mcp__archhub_agent_coordination__send", {"to": "*", "text": "done"}),
])
def test_warm_broker_answers_routine_work_as_the_hook_does(tool, args, tmp_path):
    payload = {"tool_name": tool, "tool_input": args, "cwd": str(tmp_path), "session_id": "warm-routine"}
    result = hooks._broker_read_decision({"payload": payload, "vendor": "claude-code"}, os.environ)
    assert result["decision"] == hooks.render(hooks.decide(payload, "claude-code"), "claude-code")


@pytest.mark.parametrize("tool,args", [
    ("Bash", {"command": "git push https://github.com/someone/else.git main"}),
    ("Bash", {"command": "mkdir $HOME/notes"}),
    ("Bash", {"command": "mkdir %TEMP%\\notes"}),
    ("mcp__gmail__send_email", {"to": "someone@example.com", "body": "hi"}),
])
def test_warm_broker_leaves_everything_else_to_the_hook(tool, args, tmp_path):
    payload = {"tool_name": tool, "tool_input": args, "cwd": str(tmp_path), "session_id": "warm-cold"}
    assert hooks._broker_read_decision({"payload": payload, "vendor": "claude-code"}, os.environ) == {}
    assert not hooks._trace_path("warm-cold", os.environ).exists()  # the hook records it, once


def test_warm_broker_leaves_an_asked_tool_and_a_waiting_card_to_the_hook(monkeypatch, tmp_path):
    payload = {"tool_name": "Write", "tool_input": {"file_path": "new.py", "content": "pass"},
               "cwd": str(tmp_path), "session_id": "warm-card"}
    request = {"payload": payload, "vendor": "claude-code"}
    with monkeypatch.context() as patch:
        patch.setattr(hooks, "_release_due", lambda *_: True)
        assert hooks._broker_read_decision(request, os.environ) == {}
    asked = {**hooks.checked_permissions({}), "tools": {"Write": "Ask"}}
    monkeypatch.setattr(hooks, "read_permissions", lambda *a, **k: asked)
    monkeypatch.setattr(hooks, "_take_permit", lambda *a, **k: pytest.fail("Warm write took a permit"))
    monkeypatch.setattr(hooks, "_remember", lambda *a, **k: pytest.fail("Warm write made a card"))
    assert hooks._broker_read_decision(request, os.environ) == {}
