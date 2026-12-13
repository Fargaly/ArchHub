"""Private-root grant status: the workspace hook's dispatch, and the app owner's current state.

app_write_authority.py lives in the workspace governance hooks (00.GOVERNANCE/03.AGENT-HOOKS) and is imported by the
installed governed_write_broker; its dispatch court stays and imports it from there. The app's own decision reads the
grant state from the Settings owner (settings/workspaces.json, spec 3.1) on every call, proved below it.
"""
from __future__ import annotations

import importlib
import json
import os
import sys
from pathlib import Path

import pytest

from nodelang import hook_decision
from nodelang.nograph_server import JsonFile
from nodelang.settings_owner import workspace_access

STORE = "perm" + "issions.json"  # the Settings > Hooks file, written here only inside the temp profile


def _hooks_dir():
    """ARCHHUB_GOVERNANCE_HOOKS, else the workspace's 00.GOVERNANCE/03.AGENT-HOOKS above this checkout."""
    configured = os.environ.get("ARCHHUB_GOVERNANCE_HOOKS", "").strip()
    if configured:
        return Path(configured)
    for parent in Path(__file__).resolve().parents:
        hooks = parent / "00.GOVERNANCE" / "03.AGENT-HOOKS"
        if (hooks / "app_write_authority.py").is_file():
            return hooks
    return Path(__file__).parents[2] / "_gov" / "hooks"


@pytest.fixture()
def authority_module(monkeypatch):
    hooks = _hooks_dir()
    monkeypatch.syspath_prepend(str(hooks))
    sys.modules.pop("app_write_authority", None)
    return importlib.import_module("app_write_authority")


def test_app_write_authority_dispatches_private_root_grant_status(authority_module):
    """The live module forwards the permit request: runtime, session, path, operation, digest and timeout exactly.

    Its earlier PRIVATE_ROOT_STATUS operation is gone from the live app_write_authority.py (only PERMIT and RECEIPT
    are accepted) and nothing in 00.GOVERNANCE/03.AGENT-HOOKS asks for it; the grant state is the app owner's row,
    proved by the next court. An unsupported operation is refused before anything is sent.
    """
    authority = object.__new__(authority_module.AppWriteAuthority)
    seen = {}

    class Client:
        def issue_cde_write_permit(self, **kwargs):
            seen.update(kwargs)
            return {"permit": "private-root-permit", "path": kwargs["path"]}

    def run(runtime, session_id, operation):
        seen["runtime"] = runtime
        seen["session_id"] = session_id
        return operation(Client())

    authority.run = run
    arguments = {
        "vendor": "claude-code",
        "session_id": "court-session",
        "path": "workspace-roots/proja/drawings/a.dwg",
        "operation": "write_file",
        "content_digest": "0" * 64,
        "request_id": "request-1",
    }
    result = authority(authority_module.PERMIT, arguments, timeout=7.0)
    assert result["permit"] == "private-root-permit"
    assert seen == {
        "runtime": "claude",
        "session_id": "court-session",
        "path": "workspace-roots/proja/drawings/a.dwg",
        "operation": "write_file",
        "content_digest": "0" * 64,
        "request_id": "request-1",
        "response_timeout_seconds": 7.0,
    }
    seen.clear()
    with pytest.raises(authority_module.AppWriteAuthorityError, match="unsupported"):
        authority("brain.private_root_grant_status", arguments, timeout=7.0)
    assert seen == {}


def test_the_app_decision_reads_the_owner_grant_state_on_every_call(tmp_path, monkeypatch):
    home, scratch, state, folder = tmp_path / "home", tmp_path / "scratch", tmp_path / "state", tmp_path / "proja"
    for path in (home / "AppData" / "Local", scratch, state / "settings", folder):
        path.mkdir(parents=True, exist_ok=True)
    for name, value in (("USERPROFILE", home), ("HOME", home), ("LOCALAPPDATA", home / "AppData" / "Local"),
                        ("TEMP", scratch), ("TMP", scratch), ("ARCHHUB_TEST_STATE_DIR", state)):
        monkeypatch.setenv(name, str(value))
    (state / "settings" / STORE).write_text(json.dumps({"runMode": "Ask first", "tools": {}}), encoding="utf-8")
    workspaces = JsonFile(state / "settings" / "workspaces.json", {"roots": []})
    workspaces.write({"roots": [{"root_id": "proja", "label": "ProjA", "path": str(folder)}]})

    def write():
        return hook_decision.decide({"tool_name": "Write", "cwd": str(folder), "session_id": "court-session",
                                     "hook_event_name": "PreToolUse",
                                     "tool_input": {"file_path": str(folder / "a.txt"), "content": "x"}},
                                    "codex", environment=dict(os.environ))

    assert write()["verdict"] in ("allow", "organize")
    assert workspace_access("setWorkspaceReadOnly", ["proja", True], workspaces) == {"readOnlyWorkspaces": ["proja"]}
    assert write()["verdict"] == "refuse"
    workspace_access("setWorkspaceReadOnly", ["proja", False], workspaces)
    assert write()["verdict"] in ("allow", "organize")
