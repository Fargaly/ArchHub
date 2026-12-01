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
