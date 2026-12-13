"""Workspace roots hold no key at all: the registry is the Settings owner's plain file.

Ping review 2026-10-12 (AGENTS T3) required the Settings app signing key never to be stored in the clear. D-009
NOKEY ("no signed-owner key layer may block the app", spec section 9.5) retired the signed workspace-roots
projection, and 9afdeaa4 (GRAPHOUT) deleted AppWorkspaceRootSigner, default_app_key_path and
approve_in_this_window. The registry is now settings/workspaces.json (spec section 3.1), so the custody guarantee
is stronger: no private key is created, read or stored anywhere, no CNG key is opened, and reading the registry
never writes or regenerates anything.
"""
import json
import os
import sys
from pathlib import Path

import pytest

from nodelang import workspace_roots_catalogue as roots


@pytest.fixture()
def state(tmp_path, monkeypatch):
    state = tmp_path / "roots-state"
    (state / "settings").mkdir(parents=True)
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(state))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "profile" / "LocalAppData"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "profile"))
    return state


def _register(state, folder, **extra):
    folder.mkdir(parents=True, exist_ok=True)
    rows = [{"root_id": "proja", "label": "ProjA", "path": str(folder), **extra}]
    (state / "settings" / "workspaces.json").write_text(json.dumps({"roots": rows}), encoding="utf-8")


def _files(tmp_path):
    return sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file())


def test_the_registry_reads_from_the_settings_file_and_no_key_is_created(state, tmp_path):
    _register(state, tmp_path / "proja")
    before = _files(tmp_path)
    registered, pin = roots.read_registered_roots()
    assert pin is None and registered["proja"]["path"] == str(tmp_path / "proja")
    assert registered["proja"]["privacy"] == "private"
    assert _files(tmp_path) == before, "reading the registry writes no key, pin or copy"
    assert not [p for p in tmp_path.rglob("*") if p.suffix in (".dpapi", ".pem", ".pub", ".pin")]


def test_no_signer_or_key_path_remains_on_the_workspace_roots_owner():
    for retired in ("AppWorkspaceRootSigner", "default_app_key_path", "approve_in_this_window", "verify_projection"):
        assert not hasattr(roots, retired), retired


def test_a_root_bound_write_is_admitted_without_opening_any_key(state, tmp_path, monkeypatch):
    from nodelang import workspace_roots_signing as signing

    def refuse(*_args, **_kwargs):
        raise AssertionError("a workspace key was opened")

    monkeypatch.setattr(signing, "CngSigner", refuse)
    monkeypatch.setattr(signing, "CngVerifier", refuse, raising=False)
    _register(state, tmp_path / "proja", writers=["codex"])
    container, digest, entry = roots.root_bound_registration("workspace-roots/proja/drawings/a.dwg", runtime="codex")
    assert container == "workspace-root:proja" and len(digest) == 64 and entry["root_id"] == "proja"
    with pytest.raises(ValueError, match="not enabled"):
        roots.root_bound_registration("workspace-roots/proja/a.dwg", runtime="gemini")
    with pytest.raises(ValueError, match="not registered"):
        roots.root_bound_registration("workspace-roots/other/a.dwg", runtime="codex")


def test_a_stale_signed_snapshot_or_verifier_is_never_consulted(state, tmp_path):
    _register(state, tmp_path / "proja")
    snapshot, pin = tmp_path / "workspace-roots.json", tmp_path / "workspace-roots.pin"
    snapshot_bytes = b'{"roots":[{"path":"C:\\\\DECOY"}]}'
    snapshot.write_bytes(snapshot_bytes)
    pin.write_bytes(b"decoy unpinned projection")

    class NoKeyStore:
        def verify_blob(self, *_args, **_kwargs):
            raise AssertionError("key store verifier was used")

    registered, _ = roots.read_registered_roots(NoKeyStore(), snapshot_path=snapshot, pin_path=pin)
    assert list(registered) == ["proja"]
    assert snapshot.read_bytes() == snapshot_bytes and pin.read_bytes() == b"decoy unpinned projection"


def test_a_corrupt_registry_refuses_and_is_never_overwritten(state):
    target = state / "settings" / "workspaces.json"
    target.write_bytes(b"not json")
    with pytest.raises(ValueError):
        roots.read_registered_roots()
    assert target.read_bytes() == b"not json", "a failed read never regenerates or overwrites the registry"


# A key left by an earlier build: the base build migrated a plaintext workspace-roots.app-key.pem into the DPAPI
# file beside default_app_key_path() = <state>/governance/workspace-roots.app-key.dpapi (or beside the snapshot in
# ~/.archhub) and removed it. The app now holds no key; its guarantee is that a leftover key is never opened, read,
# kept in memory or sent, by the registry read, a write admission or startup. Removal stays the owner's choice.
_FAKE_KEY = ("-----BEGIN " + "PRIVATE KEY-----\nZmFrZS1rZXktZm9yLWEtdGVzdA==\n-----END " + "PRIVATE KEY-----\n")
_OPENS = []


def _audit(event, args):
    if event == "open" and _OPENS and args and isinstance(args[0], (str, bytes, os.PathLike)):
        name = os.fsdecode(args[0]).replace("\\", "/").lower()
        if "workspace-roots.app-key" in name:
            _OPENS[0].append(name)


sys.addaudithook(_audit)


def _leftover_keys(state, home):
    paths = [state / "governance" / "workspace-roots.app-key.pem", state / "governance" / "workspace-roots.app-key.dpapi",
             home / ".archhub" / "workspace-roots.app-key.pem"]
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_FAKE_KEY, encoding="ascii")
    return paths


def test_a_leftover_key_is_never_opened_by_the_registry_read_or_a_write_admission(state, tmp_path):
    keys = _leftover_keys(state, tmp_path / "profile")
    _register(state, tmp_path / "proja", writers=["codex"])
    _OPENS.append([])
    try:
        roots.read_registered_roots()
        roots.root_bound_registration("workspace-roots/proja/drawings/a.dwg", runtime="codex")
        seen = list(_OPENS[0])
    finally:
        _OPENS.clear()
    assert seen == [], seen
    # Founder rule: the app never deletes his files; removing the retired key waits for his yes (open item).
    # D-009 NOKEY: the retired key is never opened and never trusted (the assertion above and the court below).
    assert all(path.read_text(encoding="ascii") == _FAKE_KEY for path in keys), (
        "a leftover key is left as it was: the app never deletes his files (removal waits for his yes, open item); "
        "D-009: it is never opened and never trusted")


def test_a_leftover_key_is_never_opened_by_app_startup(tmp_path, monkeypatch):
    import importlib.util
    gate_path = Path(__file__).resolve().parents[1] / "tests" / "test_zero_idle_growth.py"
    spec = importlib.util.spec_from_file_location("zero_idle_custody", gate_path)
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    state = tmp_path / "RUN" / "STATE"
    state.mkdir(parents=True)
    report = tmp_path / "KEY-OPENS.json"
    probe = tmp_path / "BOOT.py"
    probe.write_text(
        "import json, os, runpy, sys\nfrom pathlib import Path\n"
        "ns = runpy.run_path(%r, run_name='release_profile_probe')\n" % str(gate.DRIVER) +
        "state = Path(os.environ['ARCHHUB_TEST_STATE_DIR']); local = Path(os.environ['LOCALAPPDATA']) / 'ArchHub'\n"
        "keys = [d / 'governance' / n for d in (state, local) for n in ('workspace-roots.app-key.pem',"
        " 'workspace-roots.app-key.dpapi')] + [Path(os.environ['USERPROFILE']) / '.archhub' / 'workspace-roots.app-key.pem']\n"
        "for k in keys:\n    k.parent.mkdir(parents=True, exist_ok=True); k.write_text(%r, encoding='ascii')\n" % _FAKE_KEY +
        "opens, armed = [], [True]\n"
        "def hook(event, args):\n"
        "    if armed[0] and event == 'open' and args and isinstance(args[0], (str, bytes, os.PathLike)) and"
        " 'workspace-roots.app-key' in os.fsdecode(args[0]).lower():\n        opens.append(os.fsdecode(args[0]))\n"
        "sys.addaudithook(hook)\n"
        "server = ns['boot'](); server.close(); armed[0] = False\n"
        "intact = all(k.read_text(encoding='ascii') == %r for k in keys)\n" % _FAKE_KEY +
        "Path(%r).write_text(json.dumps({'opens': [o for o in opens], 'intact': intact}))\n" % str(report))
    gate.DRIVER = probe
    gate._run("key-custody-probe", Path(__file__).resolve().parents[2] / "01.APP", state)
    result = json.loads(report.read_text())
    assert result["opens"] == [], result["opens"]  # recorded from boot to close only
    assert result["intact"] is True


def test_the_retired_key_is_never_trusted_by_any_product_code():
    """Codex review B3 #9 (cleanup stays the founder's call): no product file loads the retired key or verifies
    anything with it, its pin or its signature format, so a leftover key can grant nothing."""
    app = Path(__file__).resolve().parents[2] / "01.APP"
    tokens = ("workspace-roots.app-key", "AppWorkspaceRootSigner", "default_app_key_path", "_ecdsa_verify_blob",
              "verify_projection", "pin_document", "APP_KEY_ID", "approve_in_this_window", "workspace-roots.pin")
    hits = []
    for path in app.rglob("*"):
        if path.suffix in (".py", ".js", ".mjs", ".cjs", ".jsx", ".ps1", ".json") and "node_modules" not in path.parts:
            text = path.read_text(encoding="utf-8", errors="ignore")
            hits += ["%s: %s" % (path.relative_to(app), token) for token in tokens if token in text]
    assert hits == [], hits


def test_product_workspace_roots_code_has_no_cng_signer_or_verifier_calls():
    product = Path(__file__).resolve().parents[2] / "01.APP/nodelang" / "workspace_roots_catalogue.py"
    text = product.read_text(encoding="utf-8")
    forbidden = ("CngSigner(", "CngVerifier(", "workspace_roots_signing import Cng")
    assert not [token for token in forbidden if token in text]
