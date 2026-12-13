"""The integrity gate's own test environments, one per suite (per-suite envs, as tox/nox do).

integrity_gate.py never runs tests in the installed app's venv (it has the previous build's packages): desktop tests
run in <root>/desktop/venv, cloud_backend tests in <root>/cloud/venv, each built offline from THIS revision's lock.
This is a prep step, run by hand, never by the gate; the gate itself has no network.

    python gate_test_env.py SUITE STEP [--root DIR] [--repo DIR]

    desktop wheelhouse  (network) the installer's own recipe: pip download --only-binary=:all: for cp314 win_amd64 of
                        11.ARCHHUB-APP/requirements.txt (no second lock), plus wheelhouse.sha256 in the installer's format
    cloud lock          (network) pin cloud_backend/requirements.txt with hashes into requirements-gate.txt; commit it
    cloud wheelhouse    (network) pip download --require-hashes the pinned set
    SUITE venv          (offline) python -m venv, pip install --no-index --require-hashes from the wheelhouse only,
                        then manifest.json: the sha256 of every venv file and of the lock it was built from

<root> is %LOCALAPPDATA%/ArchHub-gate, the only place the gate reads; --root builds elsewhere for a trial. Rebuild a
suite's wheelhouse + venv whenever its lock changes (the gate refuses a venv built from another lock). A changed cloud
lock also needs CLOUD_LOCK_SHA256 in integrity_gate.py, in a reviewed commit.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

from integrity_gate import SUITE_LOCKS, gate_root, venv_manifest


def hashed_requirements(wheels: Path) -> str:
    """Every wheel in wheelhouse.sha256 as name==version --hash: the complete, hash-checked install set."""
    lines = []
    for row in (wheels / "wheelhouse.sha256").read_text(encoding="utf-8").splitlines():
        digest, name = row.split("  ", 1)
        project, version = name.split("-")[:2]
        lines.append(f"{project}=={version} --hash=sha256:{digest}")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("suite", choices=tuple(SUITE_LOCKS))
    parser.add_argument("step", choices=("lock", "wheelhouse", "venv"))
    parser.add_argument("--root", type=Path, default=gate_root())
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[4])
    args = parser.parse_args(argv)
    suite, step, py = args.suite, args.step, sys.executable
    root = args.root / suite
    lock, wheels, venv = args.repo / SUITE_LOCKS[suite], root / "wheelhouse", root / "venv"
    installs = root / "install-set.txt" if suite == "desktop" else lock
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    commands = {
        ("cloud", "lock"): [["uv", "pip", "compile", str(lock.with_name("requirements.txt")), "--generate-hashes",
                             "--no-annotate", "--python-version", version, "--python-platform", "x86_64-pc-windows-msvc",
                             "--custom-compile-command", "python gate_test_env.py cloud lock", "-o", str(lock)]],
        ("cloud", "wheelhouse"): [[py, "-m", "pip", "download", "--require-hashes", "--only-binary=:all:",
                                   "-r", str(lock), "-d", str(wheels)]],
        # the installer's desktop wheelhouse recipe, argument for argument
        ("desktop", "wheelhouse"): [[py, "-m", "pip", "download", "--disable-pip-version-check", "--only-binary=:all:",
                                     "--platform", "win_amd64", "--python-version", "3.14", "--implementation", "cp",
                                     "-d", str(wheels), "-r", str(lock)]],
        (suite, "venv"): [[py, "-m", "venv", "--clear", str(venv)],
                          [str(venv / "Scripts" / "python.exe"), "-m", "pip", "install", "--no-index", "--find-links",
                           str(wheels), "--require-hashes", "--only-binary=:all:", "-r", str(installs)]],
    }.get((suite, step))
    if commands is None:
        print(f"gate test env: {suite} has no {step} step", file=sys.stderr)
        return 2
    if (suite, step) == ("desktop", "venv"):
        installs.write_text(hashed_requirements(wheels), encoding="utf-8")
    for command in commands:
        code = subprocess.run(command).returncode
        if code:
            return code
    if (suite, step) == ("desktop", "wheelhouse"):
        (wheels / "wheelhouse.sha256").write_text("".join(
            f"{hashlib.sha256(w.read_bytes()).hexdigest()}  {w.name}\n" for w in sorted(wheels.glob("*.whl"))), encoding="utf-8")
    if (suite, step) == ("desktop", "venv"):
        # comtypes writes its generated wrappers into its own package the first time a UI-automation court runs, which
        # changed the venv after its manifest; generate them now (UIAutomationClient, stdole and their typelib modules)
        code = subprocess.run([str(venv / "Scripts" / "python.exe"), "-I", "-c",
                               "import comtypes.client as c; c.GetModule('UIAutomationCore.dll'); c.GetModule('stdole2.tlb')"]
                              ).returncode
        if code:
            return code
    if step == "venv":
        (root / "manifest.json").write_text(json.dumps({
            "lock_sha256": hashlib.sha256(lock.read_bytes()).hexdigest(), "files": venv_manifest(venv)}, indent=1),
            encoding="utf-8")
    print(f"gate test env: {suite} {step} done under {root}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
