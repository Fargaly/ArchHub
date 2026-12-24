"""Founder 2026-12-24: "Run without asking" means nothing waits, except money or a deploy, an agent deleting his
files and a mandate. Refusals stay refusals, and "Ask me" is unchanged."""
import os

import pytest

from nodelang import hook_decision

MCP = {"connector": "mcp:notes", "mcp_tool": "add_note", "arguments": {}}
# (tool, input, tool modes, the ask "Ask me" gives)
NOW_RUNS = [
    ("host.exec", {"host": "revit", "code": "return 1;"}, {}, "host-effect-approval"),
    ("write", {"host": "autocad", "code": "1"}, {}, "host-effect-approval"),
    ("Bash", {}, {"bash": "Ask"}, "tool-ask"),
    ("mcp__x__create_post", {"text": "hello"}, {}, "review-before-sharing"),
    ("connector.call", MCP, {}, "mcp-tool-approval"),
    ("connector.call", MCP, {"add_note": "Ask"}, "tool-ask"),
]


def _verdict(tool, data, tools=None, mode="Run without asking", action="write", **extra):
    permissions = hook_decision.checked_permissions({})
    permissions["tools"] = tools or {}
    permissions["reviewBeforeSharing"] = True
    event = {"tool": tool, "input": data, "cwd": os.getcwd(), "session": "", **extra}
    if tool.startswith("mcp__"):
        action = "publish"
    return hook_decision.mode_verdict(event, action, permissions, os.environ, {"mode": mode})


@pytest.mark.parametrize("tool, data, tools, asked", NOW_RUNS)
def test_run_without_asking_does_not_wait(tool, data, tools, asked):
    assert _verdict(tool, data, tools) is None
    assert _verdict(tool, data, tools, mode="Ask me") == ("ask", asked)


@pytest.mark.parametrize("mode", ["Run without asking", "Ask me"])
def test_money_his_files_and_mandates_still_ask(mode):
    assert _verdict("mcp__stripe__create_payment", {"amount": 10}, mode=mode)[0] == "ask"
    assert _verdict("Bash", {"command": "fly deploy"}, mode=mode)[0] == "ask"
    assert _verdict("Bash", {"command": "rm x"}, mode=mode, action="delete",
                    _founder_ask=True) == ("ask", "founder-data-delete")
    assert _verdict("memory.write", {"kind": "mandate"}, mode=mode) == ("ask", "mandate-approval")
    paid = {**MCP, "mcp_tool": "create_payment"}
    assert _verdict("connector.call", paid, {"create_payment": "Allowed"}, mode=mode) == ("ask", "money-or-deploy")


def test_refusals_stay_refusals(monkeypatch):
    assert _verdict("Bash", {}, {"bash": "Off"}) == ("refuse", "tool-off")
    assert _verdict("Bash", {}, {"bash": "Off"}, action="delete", _founder_ask=True) == ("refuse", "tool-off")
    assert _verdict("connector.call", MCP, {"add_note": "Off"}) == ("refuse", "tool-off")
    assert _verdict("Bash", {}, mode="Plan only") == ("refuse", "plan-only")
    monkeypatch.setattr(hook_decision, "host_switched_off", lambda names, environment: True)
    assert _verdict("host.exec", {"host": "revit"}) == ("refuse", "host-off")
