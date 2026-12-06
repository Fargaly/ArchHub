"""D-074: a project's run mode never widens past the real edges (spec 9.6, Book Ch.10).

In every mode set at the Project level, a send to other people, a deploy or spend, and a write into a host model
still reach the Approve card (Plan only refuses them); client data leaving its folder is a Cedar forbid in every mode.
A path under the client or personal tier never takes the project's mode, and a locked Everywhere mode still wins.
The tier is a temp folder this test registers (never a real folder name).
"""
import json
import os
import re

import pytest

from nodelang import hook_decision

SEND = ({"tool_name": "mcp__mail__send_message", "tool_input": {"to": "someone@example.com", "body": "hello"}}, "send")
DEPLOY = ({"tool_name": "mcp__vercel__create_deployment", "tool_input": {"project": "site"}}, "write")
HOST = ({"tool_name": "mcp__archhub__revit_execute_csharp", "tool_input": {"code": "return 1;"}}, "write")
EDGES = {"send": SEND, "deploy": DEPLOY, "host-write": HOST}


def _verdict(call, action, mode, permissions):
    event = hook_decision.normalize({**call, "cwd": os.getcwd()}, "claude")
    scope = {"mode": mode, "level": "Project", "project": "p1", "session": ""}
    return hook_decision.mode_verdict(event, action, permissions, os.environ, scope)


@pytest.mark.parametrize("mode", hook_decision.RUN_MODES)
@pytest.mark.parametrize("edge", sorted(EDGES))
def test_every_project_mode_still_stops_at_the_real_edges(mode, edge):
    call, action = EDGES[edge]
    # Review before sharing off: the project mode alone must still keep the edge.
    permissions = {**hook_decision.read_permissions(), "reviewBeforeSharing": False, "tools": {}, "allow": []}
    verdict = _verdict(call, action, mode, permissions)
    assert verdict is not None, (mode, edge)
    assert verdict[0] == ("refuse" if mode == "Plan only" else "ask"), (mode, edge, verdict)


def test_client_data_going_public_is_refused_in_every_mode():
    for mode in hook_decision.RUN_MODES:
        _status, rules = hook_decision.cedar_forbids("publish", {"secret": False, "client_data": True,
                                                                 "founder_data": False, "trifecta": False,
                                                                 "banned_package": False}, "claude")
        assert rules, mode


def _settings(tmp_path, monkeypatch, everywhere=None, locked=False):
    state, work = tmp_path / "state", tmp_path / "Project"
    (state / "settings").mkdir(parents=True, exist_ok=True)
    (work / "CLIENTS-TIER" / "job").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(state))
    monkeypatch.setattr(hook_decision, "_PRIVATE_PATH", re.compile(r"CLIENTS-TIER", re.I))
    (state / "settings" / "workspaces.json").write_text(json.dumps({"roots": [
        {"root_id": "p1", "path": str(work), "label": "Project",
         "settings": {hook_decision.RUN_MODE_ROW: "Run without asking"}}]}), encoding="utf-8")
    held = {}
    if everywhere:
        held[hook_decision.RUN_MODE_KEY] = everywhere
    if locked:
        held[hook_decision.RUN_MODE_LOCK_KEY] = True
    (state / "settings" / "settings.json").write_text(json.dumps(held), encoding="utf-8")
    return work


def test_a_path_under_the_client_tier_takes_the_everywhere_mode(tmp_path, monkeypatch):
    work = _settings(tmp_path, monkeypatch, everywhere="Ask me")
    env = dict(os.environ)
    assert hook_decision.approval_scope(None, env, path=work / "notes.txt")["level"] == "Project"
    floored = hook_decision.approval_scope(None, env, path=work / "CLIENTS-TIER" / "job" / "a.txt")
    assert (floored["mode"], floored["level"]) == ("Ask me", "Everywhere")
    session = {"id": "s1", "properties": {"project": "p1", "settings": {hook_decision.RUN_MODE_ROW: "Run without asking"}}}
    floored = hook_decision.approval_scope(session, env, path=work / "CLIENTS-TIER" / "job" / "a.txt")
    assert floored["level"] == "Everywhere", floored


def test_a_locked_everywhere_mode_still_wins_over_the_project(tmp_path, monkeypatch):
    work = _settings(tmp_path, monkeypatch, everywhere="Ask me", locked=True)
    scope = hook_decision.approval_scope(None, dict(os.environ), path=work / "notes.txt")
    assert (scope["mode"], scope["level"]) == ("Ask me", "Everywhere")


def test_a_project_registered_inside_the_client_tier_still_takes_the_everywhere_mode(tmp_path, monkeypatch):
    """Security review of D-074 (reproduction): Everywhere "Ask me", a registered project root inside the client tier
    with Project "Run without asking". Any path under the tier, a registered root or not, takes the office-wide mode."""
    state, job = tmp_path / "state", tmp_path / "Review" / "CLIENTS-TIER" / "Job"
    (state / "settings").mkdir(parents=True, exist_ok=True)
    job.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(state))
    monkeypatch.setattr(hook_decision, "_PRIVATE_PATH", re.compile(r"CLIENTS-TIER", re.I))
    (state / "settings" / "workspaces.json").write_text(json.dumps({"roots": [
        {"root_id": "job", "path": str(job), "label": "Job",
         "settings": {hook_decision.RUN_MODE_ROW: "Run without asking"}}]}), encoding="utf-8")
    (state / "settings" / "settings.json").write_text(json.dumps({hook_decision.RUN_MODE_KEY: "Ask me"}), encoding="utf-8")
    env = dict(os.environ)
    for scope in (hook_decision.approval_scope(None, env, path=job / "model.rvt"),
                  hook_decision.approval_scope({"id": "s", "properties": {"project": "job"}}, env)):
        assert (scope["mode"], scope["level"]) == ("Ask me", "Everywhere"), scope
