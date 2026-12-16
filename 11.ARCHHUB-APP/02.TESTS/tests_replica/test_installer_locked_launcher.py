"""Run ArchHub.iss with tiny payloads and real Windows image locks, in temp only.

The test copy redirects source files and Python, disables OS registration,
shortcuts and retired scheduled-task removal, and supplies no-op host/assistant
fixtures. The installer file-copy, runtime staging, rollback and lifecycle code
are unchanged. ARCHHUB_LOCK_TEST_LAUNCHER supplies a real packaged launcher.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import time

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "11.ARCHHUB-APP/01.APP"))
from nodelang import quiet_update as qu

ISCC = Path("C:/Program Files (x86)/Inno Setup 6/ISCC.exe")
BUILD = "20261216-1600-aaaaaaa"
RELATIVES = ("runtime/hooks/codex_hook_launcher.exe", "runtime/node.exe",
             "runtime/goose/goose.exe", "runtime/betterleaks/betterleaks.exe",
             "runtime/acompiler/archhub-compiler.exe")
pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows image locking")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def setup(tmp_path_factory):
    work = tmp_path_factory.mktemp("locked-installer-build")
    location = os.environ.get("ARCHHUB_LOCK_TEST_LAUNCHER")
    if not location or not ISCC.is_file():
        pytest.skip("Needs Inno Setup and ARCHHUB_LOCK_TEST_LAUNCHER pointing to a packaged launcher")
    launcher = Path(location)
    assert launcher.is_file()
    old = launcher.read_bytes()
    new = old + b"\nlocked-launcher-court-new-build\n"
    installer = ROOT / "15.RELEASES/installer"
    script = (installer / "ArchHub.iss").read_text(encoding="utf-8")
    # OS effects are excluded; file copying and all staging callbacks stay real.
    script = re.sub(r"(?ms)^\[Icons\].*?(?=^\[Code\])", "", script)
    script = script.replace("AppId={{B6C0E10F-1F8E-4AAB-9A8F-4F2E3A2C4BAE}",
                            "AppId=ArchHubLockedLauncherCourt\nUninstallable=no\nCreateUninstallRegKey=no\nUsePreviousAppDir=no")
    script = script.replace("Compression=lzma2/max", "Compression=none")
    script = re.sub(r"(?ms)function FindPython\(\): String;.*?^end;",
                    lambda _: "function FindPython(): String;\nbegin\n  Result := '" +
                    sys.executable.replace("'", "''") + "';\nend;", script)
    script = re.sub(r"(?m)^      RemoveRetiredRuntimeTask\(.*?;", "", script)
    definitions = {}
    for name in re.findall(r"#ifndef (\w+)", script):
        definitions[name] = str(work / name)
    definitions.update(BuildId=BUILD, InstalledManifestSha256="a" * 64,
                       RequirementsSha256="b" * 64)
    definitions["HookLauncherPath"] = str(work / "HookLauncherPath")
    # Empty preflight code + a no-op module isolate assistant migration.
    for name in ("PreflightFilesPath", "PreflightCodePath"):
        Path(definitions[name]).write_text("", encoding="utf-8")
    Path(definitions["PreflightCodePath"]).write_text(
        "    SaveStringToFile(ConnectorTemp + '\\nodelang\\assistant_registration.py', '', False);\n")
    script = script.replace('#include "host_registrations.iss"',
                            '#include "' + str(installer / "host_registrations.iss") + '"')
    script = script.replace('#include "host_file_staging.iss"',
                            '#include "' + str(installer / "host_file_staging.iss") + '"')
    for name in ("PreflightFilesPath", "PreflightCodePath"):
        script = script.replace("#include " + name, '#include "' + definitions[name] + '"')
    counter = 0
    def source(match):
        nonlocal counter
        original, rest = match.groups()
        expanded = re.sub(r"\{#(\w+)\}", lambda m: definitions[m[1]], original)
        source_path = Path(expanded.replace("\\", "/"))
        if original.startswith("..") or not source_path.is_absolute():
            source_path = work / "sources" / str(counter) / source_path.name
        counter += 1
        if "*" in source_path.name:
            source_path = source_path.with_name("goose.exe" if "GoosePayloadPath" in original else
                                                "fixture.whl" if "whl" in source_path.name else "fixture.txt")
        source_path.parent.mkdir(parents=True, exist_ok=True)
        data = new if source_path.suffix == ".exe" or "NodeRuntimePath" in original else b"fixture\n"
        if source_path.name == "host_addin_retarget.py":
            data = b"# Host fixture: all operations confined to the temp install.\n"
        source_path.write_bytes(data)
        # Supply the package invoked by the real pre/post-install callbacks.
        if "nodelang\\*" in original:
            (source_path.parent / "__init__.py").write_text("")
            (source_path.parent / "assistant_registration.py").write_text("")
            (source_path.parent / "host_addin_retarget.py").write_text("")
        return 'Source: "' + str(source_path if "*" not in original else source_path.parent / "*") + '"' + rest
    script = re.sub(r'^Source: "([^"]+)"(.*)$', source, script, flags=re.M)
    # The selected Node digest must describe the actual fixture payload.
    node = Path(definitions["NodeRuntimePath"])
    if not node.exists():
        node.write_bytes(new)
    script_file = work / "ArchHub.iss"
    script_file.write_text(script, encoding="utf-8")
    built = subprocess.run([str(ISCC), "/Q", "/O" + str(work / "out"),
                            *["/D%s=%s" % pair for pair in definitions.items()], str(script_file)],
                           capture_output=True, text=True, timeout=180)
    assert built.returncode == 0, built.stdout + built.stderr
    return work / "out/ArchHub-Setup-0.exe", old, new


def run_setup(exe, app, work):
    log = work / ("setup-%d.log" % time.time_ns())
    result = subprocess.run([str(exe), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                             "/NOCLOSEAPPLICATIONS", "/NORESTARTAPPLICATIONS", "/SP-",
                             "/TASKS=", "/DIR=" + str(app), "/LOG=" + str(log)], timeout=180)
    text = log.read_text(encoding="utf-8-sig", errors="replace")
    assert "Restarting Windows" not in text and "Closing applications" not in text
    return result.returncode, text


@pytest.mark.parametrize("relatives", [RELATIVES, RELATIVES[:1]], ids=["all-runtime", "launcher-only"])
def test_running_launchers_survive_replacement_and_unlocked_old_files_are_collected(setup, tmp_path, monkeypatch, relatives):
    exe, old, new = setup
    app = tmp_path / "ArchHub"
    processes = []
    for relative in relatives:
        target = app / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(old)
        processes.append(subprocess.Popen([str(target), "--within", "120"], stdin=subprocess.PIPE,
                                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                          creationflags=subprocess.CREATE_NO_WINDOW))
    try:
        time.sleep(0.3)
        assert all(p.poll() is None for p in processes)
        for relative in relatives:
            with pytest.raises(PermissionError):
                (app / relative).unlink()
        code, log = run_setup(exe, app, tmp_path)
        print("REAL SETUP exit=%d rollback=%s old_processes_alive=%s" %
              (code, "Rolling back changes" in log, all(p.poll() is None for p in processes)))
        assert code == 0, log[-5000:]
        expected = hashlib.sha256(new).hexdigest()
        for relative in relatives:
            target = app / relative
            assert sha(target) == expected
            retired = list(target.parent.glob(target.name + ".old-*"))
            assert len(retired) == 1 and retired[0].read_bytes() == old
        assert all(p.poll() is None for p in processes)
        qu.begin_update_boot(tmp_path / "boot-while-locked", app, attempts=1)
        assert len(list(app.rglob("*.old-*"))) == len(relatives)
        # A second real update cannot delete images still held by the old agents.
        assert run_setup(exe, app, tmp_path)[0] == 0
        assert len(list(app.rglob("*.old-*"))) == len(relatives)
        # Exercise the actual updater branch, including its independent hash check.
        state = tmp_path / "state"
        data = dict(staged=True, status="staged", installed_build_id="old", build_id=BUILD,
                    installer=str(exe), hook_launcher_sha256=expected)
        monkeypatch.setattr(qu, "_status", lambda *a, **k: dict(data))
        monkeypatch.setattr(qu, "_ordering_refusal", lambda *a: None)
        monkeypatch.setattr(qu, "_installed_matches_target", lambda a, d: (a / "BUILD_ID").read_text() == BUILD)
        for digest, wanted in ((expected, "awaiting_boot"), ("0" * 64, "failed")):
            data["hook_launcher_sha256"] = digest
            result = qu.apply_staged(state, app, runner=lambda *a, **k: subprocess.CompletedProcess([], 0),
                                     stop_runtime=None, drain=None)
            assert result["status"] == wanted, result
        print("POST-INSTALL launcher_sha256=%s hash_check=PASS mismatch_check=PASS" % expected)
    finally:
        for process in processes:
            process.stdin.close()  # release stdin naturally; never terminate an agent
        for process in processes:
            process.wait(timeout=20)
    qu.begin_update_boot(tmp_path / "next-start", app, attempts=1)
    assert not list(app.rglob("*.old-*"))
    assert run_setup(exe, app, tmp_path)[0] == 0
    print("NEXT START cleanup=PASS")


def test_failed_install_restores_the_running_launcher_name(setup, tmp_path):
    exe, old, _ = setup
    app = tmp_path / "ArchHub"
    target = app / RELATIVES[0]
    target.parent.mkdir(parents=True)
    target.write_bytes(old)
    # A file copied after the launcher is impossible to replace.
    (app / "BUILD_METADATA.json").mkdir()
    process = subprocess.Popen([str(target), "--within", "120"], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        time.sleep(0.3)
        code, log = run_setup(exe, app, tmp_path)
        assert code == 5 and "Rolling back changes" in log, log[-5000:]
        assert process.poll() is None and target.read_bytes() == old
        assert not list(target.parent.glob("*.old-*"))
        print("ROLLBACK exit=5 original_name_restored=PASS old_process_alive=PASS")
    finally:
        process.stdin.close()
        process.wait(timeout=20)


def test_boot_cleanup_preserves_active_setup_and_unrelated_files(tmp_path):
    app = tmp_path / "ArchHub"
    runtime = app / "runtime/hooks"
    runtime.mkdir(parents=True)
    retired = runtime / "codex_hook_launcher.exe.old-123-456"
    retired.write_bytes(b"rollback image")
    unrelated = runtime / "notes.txt.old-123-456"
    unrelated.write_bytes(b"keep")
    marker = app / ".archhub-installing"
    marker.touch()
    qu.begin_update_boot(tmp_path / "state", app, attempts=1)
    assert retired.exists() and unrelated.exists()
    marker.unlink()
    qu.begin_update_boot(tmp_path / "state", app, attempts=1)
    assert not retired.exists() and unrelated.read_bytes() == b"keep"
