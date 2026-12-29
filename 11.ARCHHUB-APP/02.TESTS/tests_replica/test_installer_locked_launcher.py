"""Run ArchHub.iss with tiny payloads and real Windows image locks, in temp only.

The test copy redirects the source files and Python, turns off OS registration, shortcuts, the retired
scheduled-task removal and the uninstall-time host clean-up, and supplies no-op host and assistant fixtures.
The installer's file copying, content checks, set-aside, rollback and uninstall deletions are unchanged.
The running programs are copies of Windows' ping.exe; the loaded bridge is a copy of python3.dll.
"""
from __future__ import annotations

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
BUILD_ONE = "20261216-1600-aaaaaaa"
BUILD_TWO = "20261217-1600-bbbbbbb"
CHECKED = ("runtime/node.exe", "runtime/goose/goose.exe", "runtime/betterleaks/betterleaks.exe",
           "runtime/acompiler/archhub-compiler.exe")
RELATIVES = CHECKED + ("runtime/whisper/bin/whisper-cli.exe",)
BRIDGE = "bridges/revit/2027/%s/RevitMCP.dll"
pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows image locking")


def _program():
    return (Path(os.environ["SystemRoot"]) / "System32/PING.EXE").read_bytes()


def compile_setup(work, build, program, bridge):
    installer = ROOT / "15.RELEASES/installer"
    # A bare Python, never an ArchHub environment: the stub modules Setup calls must be the only ones it finds.
    python = str(Path(sys.base_prefix) / "python.exe")
    script = (installer / "ArchHub.iss").read_text(encoding="utf-8")
    # OS effects are excluded; file copying and every staging callback stay real.
    script = re.sub(r"(?ms)^\[Icons\].*?(?=^\[Code\])", "", script)
    script = script.replace("AppId={{B6C0E10F-1F8E-4AAB-9A8F-4F2E3A2C4BAE}",
                            "AppId=ArchHubLockedFilesCourt\nCreateUninstallRegKey=no\nUsePreviousAppDir=no")
    assert "ArchHubLockedFilesCourt" in script
    script = script.replace("Compression=lzma2/max", "Compression=none")
    script = re.sub(r"(?ms)function FindPython\(\): String;.*?^end;",
                    lambda _: "function FindPython(): String;\nbegin\n  Result := '" +
                    python.replace("'", "''") + "';\nend;", script)
    script = re.sub(r"(?m)^      RemoveRetiredRuntimeTask\(.*?;", "", script)
    # Uninstall would look through this user's real Autodesk folders.
    script, count = re.subn(r"(?ms)^  if CurUninstallStep = usUninstall then\r?\n  begin\r?\n.*?^  end;", "", script)
    assert count == 1
    definitions = {name: str(work / name) for name in re.findall(r"#ifndef (\w+)", script)}
    definitions.update(BuildId=build, InstalledManifestSha256="a" * 64, RequirementsSha256="b" * 64)
    # The files whose SHA-256 the compiler reads.
    for name, inner in (("NodeRuntimePath", ""), ("GoosePayloadPath", "goose.exe"),
                        ("BetterleaksPayloadPath", "betterleaks.exe"), ("CompilerPayloadPath", "archhub-compiler.exe")):
        path = Path(definitions[name]) / inner if inner else Path(definitions[name])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(program)
    for name in ("PreflightFilesPath", "PreflightCodePath"):
        Path(definitions[name]).write_text("", encoding="utf-8")
    Path(definitions["PreflightCodePath"]).write_text(
        "    SaveStringToFile(ConnectorTemp + '\\nodelang\\assistant_registration.py', '', False);\n")
    script = re.sub(r'#include "([^"]+\.iss)"', lambda m: '#include "' + str(installer / m[1]) + '"', script)
    for name in ("PreflightFilesPath", "PreflightCodePath"):
        script = script.replace("#include " + name, '#include "' + definitions[name] + '"')
    counter = 0

    def source(match):
        nonlocal counter
        original, rest = match.groups()
        counter += 1
        folder = work / "sources" / str(counter)
        expanded = re.sub(r"\{#(\w+)\}", lambda m: definitions.get(m[1], m[0]), original)
        name = expanded.replace("\\", "/").rsplit("/", 1)[-1]
        data = program if name.endswith(".exe") or "NodeRuntimePath" in original else b"fixture\n"
        if name == "host_addin_retarget.py":
            data = b"# Host fixture: all operations confined to the temp install.\n"
        if name == "*":
            if "SpeechPayloadPath" in original:
                name, data = "whisper-cli.exe", program
            elif "GoosePayloadPath" in original and "goose.exe" not in rest:
                name, data = "goose.exe", program
            elif "bridges\\revit" in original:
                name, data = "2027/" + build + "/RevitMCP.dll", bridge
            else:
                name = "fixture.txt"
        elif name == "*.whl":
            name = "fixture.whl"
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        # The package the real pre- and post-install callbacks call.
        if "nodelang\\*" in original:
            for module in ("__init__.py", "assistant_registration.py", "host_addin_retarget.py"):
                (folder / module).write_text("")
        return 'Source: "' + str(folder / "*" if "*" in original else target) + '"' + rest
    script = re.sub(r'^Source: "([^"]+)"(.*)$', source, script, flags=re.M)
    script_file = work / "ArchHub.iss"
    script_file.write_text(script, encoding="utf-8")
    built = subprocess.run([str(ISCC), "/Q", "/O" + str(work / "out"),
                            *["/D%s=%s" % pair for pair in definitions.items()], str(script_file)],
                           capture_output=True, text=True, timeout=300)
    assert built.returncode == 0, built.stdout + built.stderr
    return work / "out/ArchHub-Setup-0.exe"


@pytest.fixture(scope="module")
def setup(tmp_path_factory):
    if not ISCC.is_file():
        pytest.skip("Needs Inno Setup 6")
    dll = (Path(sys.base_prefix) / "python3.dll").read_bytes()
    program = _program()
    builds = {}
    for build, tail in ((BUILD_ONE, b""), (BUILD_TWO, b"\nsecond build\n")):
        work = tmp_path_factory.mktemp("setup-" + build[-7:])
        builds[build] = (compile_setup(work, build, program + tail, dll + tail), program + tail, dll + tail)
    return builds


def run_setup(exe, app, work):
    log = work / ("setup-%d.log" % time.time_ns())
    short = exe.parent.parent / "T"  # Setup's own temp folder, short enough for Windows' path limit
    short.mkdir(exist_ok=True)
    result = subprocess.run([str(exe), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                             "/NOCLOSEAPPLICATIONS", "/NORESTARTAPPLICATIONS", "/SP-",
                             "/TASKS=", "/DIR=" + str(app), "/LOG=" + str(log)], timeout=180,
                            env=dict(os.environ, TMP=str(short), TEMP=str(short)))
    text = log.read_text(encoding="utf-8-sig", errors="replace")
    assert "Restarting Windows" not in text and "Closing applications" not in text
    return result.returncode, text


def _start(path):
    return subprocess.Popen([str(path), "-n", "300", "127.0.0.1"], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)


def _hold(dll):
    host = subprocess.Popen([sys.executable, "-c",
                             "import ctypes, sys; ctypes.WinDLL(sys.argv[1]); print('loaded', flush=True); sys.stdin.read()",
                             str(dll)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    assert host.stdout.readline().strip() == b"loaded"
    return host


def _stop(processes, host=None):
    for process in processes:
        process.kill()
        process.wait(timeout=30)
    if host is not None:
        host.stdin.close()
        host.wait(timeout=60)


def _uninstall(app):
    assert subprocess.run([str(app / "unins000.exe"), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"],
                          timeout=180).returncode == 0
    for _ in range(120):  # the uninstaller finishes from its own copy in TEMP
        if not (app / "unins000.exe").exists():
            return
        time.sleep(0.5)
    raise AssertionError("the uninstaller did not finish")


def test_first_install_same_build_again_and_an_update_over_it(setup, tmp_path):
    one, two = setup[BUILD_ONE], setup[BUILD_TWO]
    app = tmp_path / "ArchHub"
    code, log = run_setup(one[0], app, tmp_path)
    assert code == 0, log[-5000:]
    assert all((app / relative).read_bytes() == one[1] for relative in RELATIVES)
    bridge = app / (BRIDGE % BUILD_ONE)
    assert bridge.read_bytes() == one[2]
    processes, host = [_start(app / relative) for relative in RELATIVES], _hold(bridge)
    try:
        time.sleep(0.5)
        assert all(p.poll() is None for p in processes)
        # The same build again, every program running and the bridge loaded.
        stamp = bridge.stat().st_mtime_ns
        code, log = run_setup(one[0], app, tmp_path)
        assert code == 0 and "Rolling back changes" not in log, log[-5000:]
        assert bridge.stat().st_mtime_ns == stamp and bridge.read_bytes() == one[2]
        for relative in CHECKED:  # the same content is left alone, so nothing had to be set aside
            assert not list((app / relative).parent.glob(Path(relative).name + ".old-*")), relative
        # A new build over it.
        code, log = run_setup(two[0], app, tmp_path)
        assert code == 0 and "Rolling back changes" not in log, log[-5000:]
        assert all(p.poll() is None for p in processes) and host.poll() is None
        for relative in RELATIVES:
            assert (app / relative).read_bytes() == two[1], relative
        assert (app / (BRIDGE % BUILD_TWO)).read_bytes() == two[2] and bridge.read_bytes() == one[2]
        set_aside = list((app / "runtime").rglob("*.old-*"))
        assert set_aside
        qu.begin_update_boot(tmp_path / "while-running", app, attempts=1)
        assert any(path.exists() for path in set_aside), "a file in use is left for the next start"
    finally:
        _stop(processes, host)
    # A person's own file beside them stays through uninstall; what Setup set aside goes.
    own = app / "runtime/goose/notes.old-1-2"
    own.write_bytes(b"keep")
    assert list((app / "runtime").rglob("*.exe.old-*"))
    _uninstall(app)
    assert not list(app.rglob("*.exe.old-*")) and own.read_bytes() == b"keep"


def test_failed_install_restores_the_running_program_names(setup, tmp_path):
    one, two = setup[BUILD_ONE], setup[BUILD_TWO]
    app = tmp_path / "ArchHub"
    assert run_setup(one[0], app, tmp_path)[0] == 0
    (app / "BUILD_METADATA.json").unlink()
    (app / "BUILD_METADATA.json").mkdir()  # a file copied after the programs cannot be written
    processes = [_start(app / relative) for relative in RELATIVES]
    try:
        time.sleep(0.5)
        code, log = run_setup(two[0], app, tmp_path)
        assert code == 5 and "Rolling back changes" in log, log[-5000:]
        assert all(p.poll() is None for p in processes)
        assert all((app / relative).read_bytes() == one[1] for relative in RELATIVES)
        assert not list((app / "runtime").rglob("*.old-*"))
    finally:
        _stop(processes)


def _retired(folder, name="tool.exe.old-123-456"):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(b"set aside")
    return folder / name


def test_the_next_start_deletes_only_what_setup_set_aside(tmp_path):
    app = tmp_path / "ArchHub"
    gone = [_retired(app / "runtime"), _retired(app / "runtime/goose", "a.dll.old-1-2")]
    kept = [_retired(app / "runtime", "notes.txt.old-123-456"), _retired(app / "runtime", "tool.exe.old-abc"),
            _retired(app / "runtime", "tool.exe.old-1-2.bak"), _retired(app / "data")]
    (app / ".archhub-installing").touch()  # a Setup running by hand may still need them back
    qu.begin_update_boot(tmp_path / "state", app, attempts=1)
    assert all(path.exists() for path in gone + kept)
    (app / ".archhub-installing").unlink()
    qu.begin_update_boot(tmp_path / "state", app, attempts=1)
    assert not any(path.exists() for path in gone) and all(path.exists() for path in kept)


@pytest.mark.parametrize("linked", ["runtime", "runtime/goose"])
def test_the_next_start_never_follows_a_link(tmp_path, linked):
    app = tmp_path / "ArchHub"
    outside = tmp_path / "outside"
    other = _retired(outside)
    (app / linked).parent.mkdir(parents=True)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(app / linked), str(outside)], check=True,
                   capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    qu.begin_update_boot(tmp_path / "state", app, attempts=1)
    assert other.read_bytes() == b"set aside"


def test_the_next_start_leaves_a_set_aside_program_that_still_runs(tmp_path):
    app = tmp_path / "ArchHub"
    running = app / "runtime/tool.exe.old-123-456"
    running.parent.mkdir(parents=True)
    running.write_bytes(_program())
    (app / "runtime/tool.exe").write_bytes(b"new")  # what an update leaves under the name
    process = _start(running)
    try:
        time.sleep(0.5)
        qu.begin_update_boot(tmp_path / "state", app, attempts=1)
        assert running.exists() and process.poll() is None
    finally:
        _stop([process])
    qu.begin_update_boot(tmp_path / "state", app, attempts=1)
    assert not running.exists()


def test_the_next_start_puts_back_a_program_a_killed_setup_left_set_aside(tmp_path):
    app = tmp_path / "ArchHub"
    older = _retired(app / "runtime/goose", "goose.exe.old-9-9")
    newer = _retired(app / "runtime/goose", "goose.exe.old-1-1")
    older.write_bytes(b"older")
    newer.write_bytes(b"newer")
    os.utime(older, (1_000_000, 1_000_000))
    os.utime(newer, (2_000_000, 2_000_000))
    qu.begin_update_boot(tmp_path / "state", app, attempts=1)
    assert (app / "runtime/goose/goose.exe").read_bytes() == b"newer"
    assert not older.exists() and not newer.exists()


def test_uninstall_reaches_goose_subfolders_and_never_follows_a_link(setup, tmp_path):
    one = setup[BUILD_ONE]
    app = tmp_path / "ArchHub"
    assert run_setup(one[0], app, tmp_path)[0] == 0
    gone = [_retired(app / "runtime/goose/sub/deeper", "a.dll.old-3-4"), _retired(app / "runtime/goose/sub")]
    kept = [_retired(app / "runtime/goose/sub", "notes.old-1-2"), _retired(tmp_path / "outside")]
    subprocess.run(["cmd", "/c", "mklink", "/J", str(app / "runtime/goose/link"), str(tmp_path / "outside")],
                   check=True, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    _uninstall(app)
    assert not any(path.exists() for path in gone) and all(path.exists() for path in kept)
