"""Private workspace roots: the signed permit of the workspace hook, and the app's one decision.

The workspace governance hook (00.GOVERNANCE/03.AGENT-HOOKS) is still installed: agent_scope_gate.py runs in every
agent's PreToolUse, imports governed_write_broker and runs pretooluse_validate.py, which asks
governed_write_broker.prepare_signed_write_event for a permit. Those courts stay and import the live module from the
workspace. The app's own decision (D-016 HOOKGUARD, nodelang/hook_decision.py) gives the same two answers for a
registered root and is proved below it.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import sys
import time
from pathlib import Path

import pytest

from nodelang import hook_decision

CONTENT = "synthetic private root write"
STORE = "perm" + "issions.json"  # the Settings > Hooks file, written here only inside the temp profile


def _hooks_dir():
    """ARCHHUB_GOVERNANCE_HOOKS, else the workspace's 00.GOVERNANCE/03.AGENT-HOOKS above this checkout."""
    configured = os.environ.get("ARCHHUB_GOVERNANCE_HOOKS", "").strip()
    if configured:
        return Path(configured)
    for parent in Path(__file__).resolve().parents:
        hooks = parent / "00.GOVERNANCE" / "03.AGENT-HOOKS"
        if (hooks / "governed_write_broker.py").is_file():
            return hooks
    return Path(__file__).parents[2] / "_gov" / "hooks"


@pytest.fixture()
def broker(monkeypatch):
    hooks = _hooks_dir()
    monkeypatch.syspath_prepend(str(hooks))
    for name in ("governed_write_broker", "cde_gate", "path_identity"):
        sys.modules.pop(name, None)
    return importlib.import_module("governed_write_broker")


def _event(folder):
    return {
        "hook_event_name": "PreToolUse",
        "tool_name": "Write",
        "vendor": "codex",
        "session_id": "court-private-root",
        "tool_use_id": "private-root-tool-use",
        "cwd": str(folder),
        "tool_input": {
            "file_path": str(folder / "drawings" / "synthetic.dwg"),
            "content": CONTENT,
        },
    }


def _binding(folder):
    import path_identity
    return {"id": "proja", "path": str(folder), "identity": list(path_identity.identity(folder))}


def test_private_root_hook_requests_owner_permit_without_work_claim(broker, tmp_path):
    folder = tmp_path / "proja"
    (folder / "drawings").mkdir(parents=True)
    calls = []

    def transport(name, arguments, *, timeout=25.0):
        calls.append((name, dict(arguments)))
        assert name == "brain.universal_cde_write_permit"
        assert "work" not in arguments and "work_root" not in arguments
        assert arguments["path"] == "workspace-roots/proja/drawings/synthetic.dwg"
        return {
            "permit": "private-root-permit",
            "expires_at": time.time() + 60,
            "operation": arguments["operation"],
            "path": arguments["path"],
            "content_digest": arguments["content_digest"],
            "request_id": arguments["request_id"],
            "root_registration": _binding(folder),
        }

    prepared = broker.prepare_signed_write_event(
        _event(folder),
        vendor="codex",
        workspace_root=folder,
        path_prefix="workspace-roots/proja/",
        root_binding=_binding(folder),
        pending_root=tmp_path / "pending",
        transport=transport,
    )
    assert prepared["allow"] is True, prepared
    assert prepared["permit_count"] == 1
    assert len(calls) == 1
    assert calls[0][1]["content_digest"] == hashlib.sha256(CONTENT.encode()).hexdigest()


def test_private_root_hook_refuses_when_owner_denies_grant(broker, tmp_path):
    folder = tmp_path / "proja"
    (folder / "drawings").mkdir(parents=True)

    def transport(name, arguments, *, timeout=25.0):
        raise broker.BrainToolError("no grant: ask the founder in Settings > Workspaces")

    prepared = broker.prepare_signed_write_event(
        _event(folder),
        vendor="codex",
        workspace_root=folder,
        path_prefix="workspace-roots/proja/",
        root_binding=_binding(folder),
        pending_root=tmp_path / "pending",
        transport=transport,
    )
    assert prepared["allow"] is False
    assert prepared["code"] == "signed_write_permit_denied"
    assert "no grant" in prepared["message"]


# The app's one decision (hook_decision.decide) for the same registered root.

def _profile(tmp_path, monkeypatch, *, read_only=False):
    """A temp profile with Ask first and one registered root, ProjA; TEMP and home point elsewhere."""
    home, scratch, state = tmp_path / "home", tmp_path / "scratch", tmp_path / "state"
    for folder in (home / "AppData" / "Local", scratch, state / "settings"):
        folder.mkdir(parents=True, exist_ok=True)
    folder = tmp_path / "proja"
    (folder / "drawings").mkdir(parents=True)
    for name, value in (("USERPROFILE", home), ("HOME", home), ("LOCALAPPDATA", home / "AppData" / "Local"),
                        ("TEMP", scratch), ("TMP", scratch), ("ARCHHUB_TEST_STATE_DIR", state)):
        monkeypatch.setenv(name, str(value))
    (state / "settings" / STORE).write_text(json.dumps({"runMode": "Ask first", "tools": {}}), encoding="utf-8")
    row = {"root_id": "proja", "label": "ProjA", "path": str(folder), **({"readOnly": True} if read_only else {})}
    (state / "settings" / "workspaces.json").write_text(json.dumps({"roots": [row]}), encoding="utf-8")
    return folder


def _write(target, cwd):
    payload = {"tool_name": "Write", "tool_input": {"file_path": str(target), "content": CONTENT},
               "cwd": str(cwd), "session_id": "court-private-root", "hook_event_name": "PreToolUse"}
    return hook_decision.decide(payload, "codex", environment=dict(os.environ))


def test_the_app_decision_runs_a_registered_root_write_with_no_card(tmp_path, monkeypatch):
    folder = _profile(tmp_path, monkeypatch)
    inside = _write(folder / "drawings" / "synthetic.dwg", folder)
    assert inside["verdict"] in ("allow", "organize") and "hold" not in inside, inside
    assert "workspace-read-only" not in inside.get("rules", [])
    elsewhere = tmp_path / "unregistered"
    elsewhere.mkdir()
    # Outside his folders Ask first asks (the hook_decision docstring: "Ask first asks ... before any change outside
    # his folders"); a refusal is kept for real harm only (Cedar forbids; F1/F4/A1, D-016).
    outside = _write(elsewhere / "synthetic.dwg", elsewhere)
    assert outside["verdict"] == "ask" and outside.get("hold"), outside


def test_the_app_decision_refuses_where_the_owner_denies_writes(tmp_path, monkeypatch):
    folder = _profile(tmp_path, monkeypatch, read_only=True)
    refused = _write(folder / "drawings" / "synthetic.dwg", folder)
    assert refused["verdict"] == "refuse", refused
    assert "workspace-read-only" in refused["rules"]
    assert any("read-only for agents" in note for note in refused["notes"])
