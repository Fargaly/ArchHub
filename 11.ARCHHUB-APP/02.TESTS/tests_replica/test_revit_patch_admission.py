"""Temp-only registration and pruning regressions; never load or start Revit."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest

import colleague_setup
from nodelang import host_broker_installation as broker
from nodelang import host_addin_retarget as retarget


def pin(path):
    return {"size": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


@pytest.fixture
def rig(tmp_path):
    root = tmp_path / "ArchHub"
    profile = tmp_path / "user"
    env = {"LOCALAPPDATA": str(tmp_path), "USERPROFILE": str(profile),
           "APPDATA": str(profile / "Roaming"), "ProgramData": str(tmp_path / "machine"),
           "ProgramFiles": str(tmp_path / "programs")}
    profile.mkdir()
    host = Path(env["ProgramFiles"]) / "Autodesk/Revit 2025/Revit.exe"
    host.parent.mkdir(parents=True)
    host.write_bytes(b"fixture host; never executed")
    api = {}
    for name in ("RevitAPI.dll", "RevitAPIUI.dll"):
        path = host.parent / name
        path.write_bytes(b"reviewed API patch")
        api[name] = pin(path)
    rows = []
    for name in ("RevitMCP.dll", "RevitMCPCore.dll"):
        path = root / "bridges/revit/2025/new" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"hash-pinned new bridge " + name.encode())
        rows.append({"path": path.relative_to(root).as_posix(), **pin(path)})
    manifest = {"schema": "archhub-host-artifacts/v1", "source_revision": "a" * 40,
                "host": "revit", "host_version": "2025", "assembly": rows[0]["path"],
                "files": rows, "runtime_closure_reviewed": True, "host_api": api,
                "activation": {"eligibility": "reviewed-authenticated-broker", "review_sha256": "b" * 64}}
    old = root / "bridges/revit/2025/old/RevitMCP.dll"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"working old DLL")
    sibling = old.with_name("RevitMCPCore.dll")
    sibling.write_bytes(b"working old core")
    registration = Path(env["APPDATA"]) / "Autodesk/Revit/Addins/2025/RevitMCP.addin"
    registration.parent.mkdir(parents=True)
    registration.write_bytes(broker._registration(old))
    return root, env, host, manifest, registration, old, sibling


def publish(rig):
    root, _, _, manifest, *_ = rig
    path = root / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    (root / "HOST_ARTIFACTS.json").write_text(json.dumps({"revit": {
        "2025": {"manifest": path.name, "sha256": pin(path)["sha256"], "reviewed": True}}}))


def setup(rig, **kwargs):
    publish(rig)
    return colleague_setup.register_revit_add_ins(rig[0], environment=rig[1], detected_years=["2025"], **kwargs)


def test_refused_patch_preserves_registration_and_entire_old_closure(rig, capsys):
    _, _, host, _, registration, old, sibling = rig
    before = [p.read_bytes() for p in (registration, old, sibling)]
    (host.parent / "RevitAPI.dll").write_bytes(b"different API patch")
    rows = setup(rig)
    assert rows[0]["status"] == "refused", rows
    assert [p.read_bytes() for p in (registration, old, sibling)] == before
    assert len(list(registration.parent.iterdir())) == 1
    assert "existing registration kept" in capsys.readouterr().out


def test_known_hash_registers(rig):
    rows = setup(rig)
    assert rows[0]["registered"], rows
    assert "/new/" in ET.parse(rig[4]).findtext("./AddIn/Assembly").replace("\\", "/")
    assert rig[5].read_bytes() == b"working old DLL"


def test_install_failure_restores_retired_registration(rig):
    before = rig[4].read_bytes()
    rows = setup(rig, install=lambda **kw: {"status": "refused", "registered": False, "reason": "late refusal"})
    assert rows[0]["status"] == "refused"
    assert rig[4].read_bytes() == before
    assert len(list(rig[4].parent.iterdir())) == 1


def test_late_failure_restores_exact_name_even_after_retirement_collision(rig):
    registration = rig[4]
    before = registration.read_bytes()
    collision = registration.with_suffix(".addin.retired")
    collision.write_bytes(b"earlier retirement")
    setup(rig, install=lambda **kw: {"status": "failed", "registered": False, "reason": "I/O failure"})
    assert registration.read_bytes() == before
    assert collision.read_bytes() == b"earlier retirement"
    assert sorted(p.name for p in registration.parent.iterdir()) == [registration.name, collision.name]


def test_partial_retirement_failure_restores_every_already_moved_registration(rig):
    user = rig[4]
    before = user.read_bytes()
    machine = Path(rig[1]["ProgramData"]) / "Autodesk/Revit/Addins/2025/Mixed.addin"
    machine.parent.mkdir(parents=True)
    mixed = before.replace(b"</RevitAddIns>", b"<AddIn><Name>Foreign</Name></AddIn></RevitAddIns>")
    machine.write_bytes(mixed)
    rows = setup(rig)
    assert rows[0]["status"] == "failed"
    assert user.read_bytes() == before and machine.read_bytes() == mixed


def test_missing_payload_keeps_existing_registration(rig):
    root, env, _, _, registration, *_ = rig
    (root / "HOST_ARTIFACTS.json").write_text('{"revit": {}}')
    before = registration.read_bytes()
    colleague_setup.register_revit_add_ins(root, environment=env, detected_years=["2025"])
    assert registration.read_bytes() == before


def contract(rig):
    rig[3]["host_api_contract"] = {"min_version": "25.0.0.0", "max_version_exclusive": "26.0.0.0"}


@pytest.mark.parametrize("version,accepted", [("25.4.41.0", True), ("25.4.60.0", True), ("26.0.0.0", False), ("24.4.41.0", False)])
def test_reviewed_patch_range_and_unknown_major(rig, monkeypatch, version, accepted):
    contract(rig)
    monkeypatch.setattr(broker, "_assembly_identity", lambda path: (path.stem, version))
    (rig[2].parent / "RevitAPI.dll").write_bytes(b"different patch bytes")
    before = rig[4].read_bytes()
    rows = setup(rig)
    assert bool(rows[0].get("registered")) == accepted, rows
    if not accepted:
        assert rows[0]["status"] == "refused"
        assert rig[4].read_bytes() == before
        assert rig[5].read_bytes() == b"working old DLL"


def test_contract_cannot_admit_bridge_tampering(rig, monkeypatch):
    contract(rig)
    monkeypatch.setattr(broker, "_assembly_identity", lambda path: (path.stem, "25.4.41.0"))
    (rig[0] / rig[3]["assembly"]).write_bytes(b"tampered bridge")
    before = rig[4].read_bytes()
    assert setup(rig)[0]["status"] == "refused"
    assert rig[4].read_bytes() == before


@pytest.mark.parametrize("contract_value", [None, {}, {"min_version": "25.0.0.0", "max_version_exclusive": "27.0.0.0"}])
def test_invalid_contract_does_not_fall_back_to_matching_hashes(rig, contract_value):
    rig[3]["host_api_contract"] = contract_value
    before = rig[4].read_bytes()
    assert setup(rig)[0]["status"] == "refused"
    assert rig[4].read_bytes() == before


@pytest.mark.parametrize("identity", [("OtherAPI", "25.4.41.0"), ("RevitAPIUI", "26.0.0.0")])
def test_mismatched_ui_assembly_is_refused(rig, monkeypatch, identity):
    contract(rig)
    monkeypatch.setattr(broker, "_assembly_identity", lambda p: ("RevitAPI", "25.4.41.0") if p.stem == "RevitAPI" else identity)
    before = rig[4].read_bytes()
    assert setup(rig)[0]["status"] == "refused"
    assert rig[4].read_bytes() == before


@pytest.mark.parametrize("version,accepted", [("25.4.41.0", True), ("25.4.60.0", True), ("26.0.0.0", False)])
def test_real_assembly_metadata_admits_different_patch_without_loading_revit(rig, tmp_path, version, accepted):
    contract(rig)
    csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    for name in ("RevitAPI", "RevitAPIUI"):
        source = tmp_path / (name + ".cs")
        source.write_text('[assembly:System.Reflection.AssemblyVersion("' + version + '")] public class Api {}')
        result = subprocess.run([str(csc), "/nologo", "/target:library", "/out:" + str(rig[2].parent / (name + ".dll")), str(source)], capture_output=True, text=True)
        assert result.returncode == 0, result.stdout + result.stderr
    before = rig[4].read_bytes()
    assert bool(setup(rig)[0].get("registered")) == accepted
    if not accepted:
        assert rig[4].read_bytes() == before


@pytest.mark.parametrize("standalone", [False, True])
def test_prune_keeps_unloaded_dll_and_siblings_referenced_by_existing_registration(rig, monkeypatch, standalone):
    root, env, _, _, _, old, sibling = rig
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    rows = [retarget.HEADER, "path\tsha256"]
    for name in ("nodelang/current.py", "app/__init__.py"):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"current code")
        rows.append(name + "\t" + pin(path)["sha256"])
    for entry in rig[3]["files"]:
        rows.append(entry["path"] + "\t" + entry["sha256"])
    if standalone:
        for name in ("__init__.py", "host_addin_retarget.py", "host_broker_installation.py",
                     "client_mcp_installation.py", "native_workshop_profile.py"):
            path = root / "nodelang" / name
            path.write_bytes((Path(retarget.__file__).parent / name).read_bytes())
            rows.append(path.relative_to(root).as_posix() + "\t" + pin(path)["sha256"])
    raw = ("\n".join(rows) + "\n").encode()
    (root / "source-manifest.tsv").write_bytes(raw)
    previous = raw + b"".join((p.relative_to(root).as_posix() + "\t" + pin(p)["sha256"] + "\n").encode() for p in (old, sibling))
    retarget.save_receipt(root, previous, {}, {"bridges/revit/2025"})
    if standalone:
        result = subprocess.run([sys.executable, "-E", "-s", "-B", str(root / "nodelang/host_addin_retarget.py"),
                                 "--prune", str(root), hashlib.sha256(raw).hexdigest()],
                                env=dict(os.environ, **env), capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stdout + result.stderr
    else:
        retarget.prune(root, hashlib.sha256(raw).hexdigest())
    assert old.read_bytes() == b"working old DLL"
    assert sibling.read_bytes() == b"working old core"


def test_release_binds_contract_to_independent_review_and_rejects_wider_range(rig, tmp_path):
    from nodelang import host_artifact_review as review
    contract(rig)
    bridges = tmp_path / "reviewed-sources"
    bridges.mkdir()
    record = {"schema": review.SCHEMA, "source_revision": "a" * 40,
              "bridges_tree_sha256": review.bridges_tree_sha256(bridges),
              "reviewer": "independent fixture reviewer", "decision": review.DECISION,
              "hosts": ["revit"], "revit_api_contracts": {"2025": rig[3]["host_api_contract"]}}
    path = tmp_path / "review.json"
    path.write_text(json.dumps(record))
    decision = review.load_review(path, source_revision="a" * 40, bridges_root=bridges)
    rig[3]["activation"] = decision["activation"]
    publish(rig)
    assert review.check_index(rig[0] / "HOST_ARTIFACTS.json", decision) == (["revit 2025"], [])
    rig[3]["host_api_contract"] = {"min_version": "24.0.0.0", "max_version_exclusive": "26.0.0.0"}
    publish(rig)
    assert review.check_index(rig[0] / "HOST_ARTIFACTS.json", decision) == ([], ["revit 2025"])
    record["revit_api_contracts"]["2025"]["max_version_exclusive"] = "27.0.0.0"
    path.write_text(json.dumps(record))
    with pytest.raises(review.ReviewRefused, match="crosses selected major"):
        review.load_review(path, source_revision="a" * 40, bridges_root=bridges)
