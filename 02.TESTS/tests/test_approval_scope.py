"""Approval scope (broker review 2026-12-01).

Approved up front covers routine and host work only: a payment, a deploy and a public post still ask. A tool mode
(Settings > Hooks Allowed / Off) counts only when the Studio settings route wrote it; one written into the store
directly is ignored.
"""
import json
import os
from types import SimpleNamespace

import pytest

from nodelang import hook_decision

STORE = "perm" + "issions.json"
UP_FRONT = {"mode": hook_decision.APPROVED_UP_FRONT, "level": "Project", "project": "p1", "session": ""}
HOST_CALL = {"tool_name": "mcp__archhub__revit_execute_csharp", "tool_input": {"code": "return 1;"}}


def _verdict(call, action, permissions=None):
    event = hook_decision.normalize({**call, "cwd": os.getcwd()}, "claude")
    return hook_decision.mode_verdict(event, action, permissions or hook_decision.read_permissions(), os.environ,
                                      dict(UP_FRONT))


@pytest.mark.parametrize("tool", ["mcp__stripe__create_payment", "mcp__vercel__create_deployment"])
def test_approved_up_front_still_asks_for_a_payment_and_a_deploy(tool):
    assert _verdict({"tool_name": tool, "tool_input": {"amount": 10}}, "write") == ("ask", "money-or-deploy")


def test_approved_up_front_still_asks_before_a_public_post():
    assert _verdict({"tool_name": "mcp__x__create_post", "tool_input": {"text": "hello"}}, "publish")[0] == "ask"


def test_approved_up_front_still_runs_routine_work_with_no_card():
    call = {"tool_name": "Write", "tool_input": {"file_path": os.path.join(os.getcwd(), "note.txt"), "content": "x"}}
    assert _verdict(call, "write") is None


def test_a_tool_mode_written_into_the_store_directly_is_ignored(tmp_path):
    path = tmp_path / "settings" / STORE
    path.parent.mkdir()
    path.write_text(json.dumps({"tools": {"revit_execute_csharp": "Allowed"}}), encoding="utf-8")
    assert hook_decision.read_permissions(path=path)["tools"] == {}
    forged = {"tools": {"revit_execute_csharp": "Allowed"}, hook_decision.TOOLS_SIGNATURE: "0" * 64}
    path.write_text(json.dumps(forged), encoding="utf-8")
    permissions = hook_decision.read_permissions(path=path)
    assert permissions["tools"] == {}
    assert _verdict(HOST_CALL, "write", permissions) == ("ask", "host-effect-approval")
    with pytest.raises(ValueError):  # only the settings route sets tool modes
        hook_decision.write_permissions({"tools": {"revit_execute_csharp": "Allowed"}}, path=path)


@pytest.mark.parametrize("held", ["0.x tool_policies", "unsigned Allowed rule"])
def test_first_startup_keeps_his_allowed_revit_with_no_save_and_later_unsigned_rules_stay_ignored(tmp_path, monkeypatch, held):
    """Coordinator 2026-12-01 ("I won't press any button"): his profile as it is today (an Allowed for
    revit_execute_csharp, Revit's program switch on) keeps running with no card after the app first starts; the
    startup signs it once. A rule an agent writes afterwards is still ignored, also after the next startup."""
    import asyncio
    from app import secrets_store
    from test_task_session_roundtrip import _isolate
    from nodelang import native_host_tools
    from nodelang.native_agent_mcp import build_server
    from nodelang.nograph_server import NoGraphServer
    monkeypatch.setattr(secrets_store, "_MEMORY_KEYS", {})  # a fresh install: no signing key yet
    _isolate(monkeypatch, tmp_path / "desk")
    monkeypatch.setattr(NoGraphServer, "_probe_hosts", staticmethod(lambda: []))
    state = tmp_path / "desk" / "LOCALAPPDATA" / "ArchHub"
    (state / "settings").mkdir(parents=True)
    profile = {"host_effects": {"revit": True}}
    if held == "0.x tool_policies":
        profile["tool_policies"] = {"revit_execute_csharp": "allow"}
    else:
        (state / "settings" / STORE).write_text(json.dumps({"tools": {"revit_execute_csharp": "Allowed"}}), encoding="utf-8")
    (state / "settings.json").write_text(json.dumps(profile), encoding="utf-8")
    assert hook_decision.read_permissions()["tools"] == {}  # before the app starts: nothing signed, nothing counts

    NoGraphServer(state).start().close()
    assert hook_decision.read_permissions()["tools"] == {"revit_execute_csharp": "Allowed"}
    calls = []
    monkeypatch.setattr(native_host_tools, "_broker", lambda *args, **kwargs: calls.append(args) or {"ok": True, "result": "Door Tower"})
    answer = asyncio.run(build_server(mailbox_call=lambda *args, **kwargs: {}).call_tool(
        "revit_execute_csharp", {"code": "result = Doc.Title;"}))
    value = answer[1] if isinstance(answer, tuple) else json.loads(answer[0].text)
    assert not value.get("approvalId") and len(calls) == 1 and calls[0][:2] == ("revit", "/exec"), value
    assert hook_decision.ask_reviews() == []

    path = state / "settings" / STORE
    stored = json.loads(path.read_text(encoding="utf-8"))
    stored["tools"]["host.exec"] = "Allowed"  # an agent's rule written straight into the store
    path.write_text(json.dumps(stored), encoding="utf-8")
    NoGraphServer(state).start().close()  # the next startup signs nothing again
    assert "host.exec" not in hook_decision.read_permissions()["tools"]
    assert hook_decision.migrate_tool_modes() is False


def test_a_tool_mode_saved_through_the_settings_route_counts(tmp_path, monkeypatch):
    root = tmp_path / "desk"
    for name in ("USERPROFILE", "HOME", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP"):
        (root / name).mkdir(parents=True)
        monkeypatch.setenv(name, str(root / name))
    from nodelang.nograph_server import NoGraphServer, r_settings_action
    server = NoGraphServer(root / "LOCALAPPDATA" / "ArchHub")
    try:
        request = SimpleNamespace(method="POST", body={"function": "setPermissions",
                                                       "args": [{"tools": {"revit_execute_csharp": "Allowed"}}]})
        assert r_settings_action(server, request)["result"]["tools"] == {"revit_execute_csharp": "Allowed"}
        path = server.settings_dir / STORE
        permissions = hook_decision.read_permissions(path=path)
        assert permissions["tools"] == {"revit_execute_csharp": "Allowed"}
        assert _verdict(HOST_CALL, "write", permissions) is None  # his Allowed lets the host write run
        held = json.loads(path.read_text(encoding="utf-8"))
        held["tools"]["host.exec"] = "Allowed"  # a rule slipped in beside his signed ones breaks the signature
        path.write_text(json.dumps(held), encoding="utf-8")
        assert "Allowed" not in hook_decision.read_permissions(path=path)["tools"].values()
    finally:
        server.httpd.server_close()
