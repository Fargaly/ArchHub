"""The app runs windowless (pythonw). A child spawned without CREATE_NO_WINDOW opens a
console on the founder's desktop at every probe tick -- he saw `tasklist` windows while
working (2026-09-04). This court reads every spawn in the shipped app and asserts the flag
is passed, so the absence cannot come back unnoticed."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SHIPPED = sorted(ROOT.glob("01.APP/nodelang/*.py"))
SPAWN = re.compile(r"(?:subprocess|_sp|_sub)\.(?:run|Popen|call|check_output|check_call)\s*\(")


def _call_text(src: str, start: int) -> str:
    depth = 0
    for i in range(start, len(src)):
        if src[i] == "(":
            depth += 1
        elif src[i] == ")":
            depth -= 1
            if depth == 0:
                return src[start:i + 1]
    return src[start:]


def test_every_spawn_in_the_shipped_app_hides_its_console():
    naked = []
    for path in SHIPPED:
        src = path.read_text(encoding="utf-8")
        for m in SPAWN.finditer(src):
            if src[src.rfind("\n", 0, m.start()) + 1:m.start()].lstrip().startswith("#"):
                continue  # a comment naming a spawn is not a spawn
            call = _call_text(src, m.end() - 1)
            if "creationflags" not in call:
                line = src.count("\n", 0, m.start()) + 1
                naked.append("%s:%d %s" % (path.name, line, call[:70].replace("\n", " ")))
    assert not naked, "spawns without creationflags (console would pop on the desktop):\n" + "\n".join(naked)


def test_tasklist_probe_is_silent():
    """The host probe no longer spawns tasklist at all: it reads a Toolhelp32
    process snapshot in-process, so there is no child that could open a console."""
    import inspect

    from nodelang import host_brokers

    running = inspect.getsource(host_brokers._running)
    assert "_windows_process_names()" in running
    snapshot = inspect.getsource(host_brokers._windows_process_table)
    assert "CreateToolhelp32Snapshot" in snapshot
    src = (ROOT / "01.APP/nodelang" / "host_brokers.py").read_text(encoding="utf-8")
    assert "tasklist" not in src.lower()


def test_process_presence_probe_does_not_spawn(monkeypatch):
    from types import SimpleNamespace
    from nodelang import host_brokers as hosts
    def forbidden(*args, **kwargs):
        raise AssertionError("Process observation spawned a child")
    monkeypatch.setattr(hosts, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(hosts.subprocess, "run", forbidden)
    monkeypatch.setattr(hosts.subprocess, "Popen", forbidden)
    monkeypatch.setattr(hosts, "_windows_process_names", lambda: frozenset({"rhino.exe"}))
    assert hosts._running(("RHINO.EXE",))
    assert not hosts._running(("Rhino",))


# Every agent runs ArchHub's hooks on every tool call, started by a shell (Claude: Git Bash; Codex and
# Gemini: PowerShell `& exe`). PowerShell neither waits for nor reads a GUI exe, so a pythonw hook answered
# nothing and every Codex/Gemini hook was dead (2026-12-06); pythonw's own console children (keyring ->
# platform's `cmd /c ver`) flashed a window per call. Shell-started hooks run python.exe (rule 38).


def _installed(tmp_path):
    root = tmp_path / "ArchHub"
    for name in (".venv/Scripts/python.exe", ".venv/Scripts/pythonw.exe", "nodelang/native_stop_hook.py",
                 "nodelang/hook_decision.py", "nodelang/native_agent_mcp.py",
                 "runtime/hooks/codex_hook_launcher.exe", "BUILD_METADATA.json"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("{}", encoding="utf-8")
    (root / ".venv" / "pyvenv.cfg").write_text("executable = " + sys.executable + "\n", encoding="utf-8")
    import hashlib  # the launcher is registered only when its bytes match the install's shipped manifest
    (root / "source-manifest.tsv").write_text("ARCHHUB_INSTALLED_SOURCE_MANIFEST_V1\npath\tsha256\n"
                                              "runtime/hooks/codex_hook_launcher.exe\t%s\n" % hashlib.sha256(b"{}").hexdigest(),
                                              encoding="utf-8")
    return root


def _interpreter(command):
    from nodelang import workshop_config as config
    parts = config._hook_command_parts({"type": "command", "command": command})
    assert parts is not None, command
    return Path(parts[0]).name.casefold()


def _commands(settings):
    return [h["command"] for groups in settings.get("hooks", {}).values() for g in groups for h in g["hooks"]]


@pytest.mark.skipif(os.name != "nt", reason="console windows are a Windows behaviour")
def test_every_shell_started_hook_runs_the_console_interpreter(tmp_path, monkeypatch):
    from nodelang import native_agent_hooks, workshop_config as config
    root = _installed(tmp_path)
    commands = []
    for vendor in config._STOP_HOOKS:
        commands += _commands({"hooks": config.render_stop_hook(vendor, install_root=root)})
        commands += _commands({"hooks": config.render_decision_hook(vendor, install_root=root)})
    monkeypatch.setattr(native_agent_hooks.sys, "executable", str(root / ".venv/Scripts/pythonw.exe"))
    commands.append(native_agent_hooks.cursor_hook_command())
    assert len(commands) == 9  # 3 end-of-turn, Claude and Gemini before+after tool, Codex's launcher, Cursor
    found = {command: _interpreter(command) for command in commands}
    # every Python hook runs the console interpreter; the native console launcher is every vendor's pre-tool entry
    # and Claude's/Gemini's after-tool entry
    assert all(name in ("python.exe", "codex_hook_launcher.exe") for name in found.values()), found
    assert list(found.values()).count("codex_hook_launcher.exe") == 5


@pytest.mark.skipif(os.name != "nt", reason="console windows are a Windows behaviour")
@pytest.mark.parametrize("vendor, folder, file, stop_flag, decision_flag, before", [
    ("claude-code", ".claude", "settings.json", "claude-code", "claude", "PreToolUse"),
    ("codex", ".codex", "hooks.json", "codex", "codex", "PreToolUse")])
def test_existing_pythonw_hook_entries_move_back_to_python(tmp_path, vendor, folder, file, stop_flag, decision_flag, before):
    from nodelang import workshop_config as config
    root = _installed(tmp_path)
    home = tmp_path / "home"
    (home / folder).mkdir(parents=True)
    quiet = (root / ".venv/Scripts/pythonw.exe").as_posix()
    hook = lambda script, flag: {"type": "command", "timeout": 30,
                                 "command": '"%s" "%s" --vendor %s' % (quiet, (root / "nodelang" / script).as_posix(), flag)}
    theirs = {"type": "command", "command": "someone-elses-hook --keep"}
    (home / folder / file).write_text(json.dumps({"hooks": {
        "Stop": [{"hooks": [hook("native_stop_hook.py", stop_flag)]}],
        before: [{"matcher": "*", "hooks": [hook("hook_decision.py", decision_flag), theirs]}]}}), encoding="utf-8")
    plan = config.plan_client_hook_install(vendor, home=home, install_root=root, stop_root=root)
    merged = json.loads(plan["text"])
    commands = _commands(merged)
    assert plan["changed"] and plan["stop_binding"] == "ours"
    assert [c for c in commands if "pythonw.exe" in c] == []
    # migrated, never doubled: every vendor's pre-tool decision runs through its fail-closed launcher
    before_tool = [c for g in merged["hooks"][before] for c in _commands({"hooks": {before: [g]}})]
    assert sum("codex_hook_launcher.exe" in c for c in before_tool) == 1
    assert sum("hook_decision.py" in c for c in commands) == 0
    if vendor == "claude-code":  # the migrated config keeps exactly one native after-tool entry
        after_tool = [c for g in merged["hooks"].get("PostToolUse", []) for c in _commands({"hooks": {"PostToolUse": [g]}})]
        assert [c for c in after_tool if "codex_hook_launcher.exe" in c and "--after claude-code" in c] == after_tool
        assert len(after_tool) == 1
    assert sum("native_stop_hook.py" in c for c in commands) == 1
    assert theirs in [h for g in merged["hooks"][before] for h in g["hooks"]]
    (home / folder / file).write_text(plan["text"], encoding="utf-8")
    again = config.plan_client_hook_install(vendor, home=home, install_root=root, stop_root=root)
    assert not again["changed"]  # idempotent


def test_pythonw_hook_keeps_piped_stdio_and_the_block_exit_code(tmp_path):
    """Claude Code reads exit 2 plus stderr as a block; pythonw must carry both through pipes."""
    import subprocess
    import sys
    quiet = Path(sys.executable).with_name("pythonw.exe")
    if os.name != "nt" or not quiet.is_file():
        pytest.skip("pythonw.exe is the Windows windowless interpreter")
    probe = tmp_path / "probe.py"
    probe.write_text("import json, sys\nd = json.load(sys.stdin)\nprint(json.dumps(d))\n"
                     "sys.stderr.write('blocked: ' + d['tool'])\nsys.exit(2)\n", encoding="utf-8")
    ran = subprocess.run([str(quiet), str(probe)], input='{"tool": "Bash"}', capture_output=True, text=True,
                         timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert (ran.returncode, ran.stdout.strip(), ran.stderr) == (2, '{"tool": "Bash"}', "blocked: Bash")


# 2026-12-06 trace of new console processes while agents worked: OpenCode (a Bun program, and
# Bun ignores windowsHide) started ArchHub's Python as python.exe, the OpenCode probe went through
# cmd.exe, Bun's crash upload ran a visible powershell, and the Antigravity discovery polled powershell.
WORKSHOP = ROOT / "01.APP" / "nodelang" / "workshop"


@pytest.mark.skipif(os.name != "nt", reason="console windows are a Windows behaviour")
def test_opencode_tools_server_starts_windowless(tmp_path):
    from nodelang import assistant_registration as registration
    root = _installed(tmp_path)
    (root / "nodelang/workshop").mkdir(parents=True)
    (root / "nodelang/workshop/opencode-plugin.mjs").write_text("export {}", encoding="utf-8")
    text = registration.render_opencode_plugin(root, tmp_path / "state")
    quiet, console = (json.dumps(str(root / ".venv/Scripts" / name))[1:-1] for name in ("pythonw.exe", "python.exe"))
    assert quiet in text and console not in text


def test_opencode_probe_never_starts_cmd(tmp_path, monkeypatch):
    import subprocess
    from nodelang import model_router
    npm = tmp_path / "npm"
    real = npm / "node_modules/opencode-ai/bin/opencode.exe"
    real.parent.mkdir(parents=True)
    real.write_bytes(b"MZ")
    shim = npm / "opencode.cmd"  # the shim npm writes for a package that ships its own exe
    shim.write_text('@ECHO off\r\nGOTO start\r\n:find_dp0\r\nSET dp0=%~dp0\r\nEXIT /b\r\n:start\r\nSETLOCAL\r\n'
                    'CALL :find_dp0\r\n' r'"%dp0%\node_modules\opencode-ai\bin\opencode.exe"   %*' '\r\n',
                    encoding="ascii")
    started = []
    def run(argv, **options):
        started.append((argv[0], "creationflags" in options))
        return subprocess.CompletedProcess(argv, 0, b"", b"")
    monkeypatch.setattr(model_router.subprocess, "run", run)
    model_router.probe_opencode_status(str(shim))
    assert started == [(str(real), True), (str(real), True)]


def test_launcher_turns_off_the_bun_crash_upload(tmp_path):
    """Bun uploads a crash report through a visible powershell unless DO_NOT_TRACK=1; every agent
    the app starts inherits the launcher's environment."""
    import subprocess
    import sys
    seen = tmp_path / "seen.txt"
    stub = ("import os, runpy, sys, types\n"
            "def stop(*a, **k):\n"
            "    open(%r, 'w').write(os.environ.get('DO_NOT_TRACK', 'unset'))\n"
            "    raise SystemExit(0)\n"
            "package = types.ModuleType('nodelang'); package.__path__ = []\n"
            "paths = types.ModuleType('nodelang.user_paths'); paths.state_directory = stop\n"
            "hidden = types.ModuleType('nodelang.hidden_children'); hidden.install = lambda: None\n"
            "quiet = types.ModuleType('nodelang.quiet_update'); quiet.install_hotfix_imports = lambda *a, **k: None\n"
            "body = types.ModuleType('nodelang.body'); body.damage = lambda root: ''\n"
            "sys.modules.update({'nodelang': package, 'nodelang.user_paths': paths, 'nodelang.hidden_children': hidden,"
            " 'nodelang.quiet_update': quiet, 'nodelang.body': body})\n"
            "runpy.run_path(%r)\n") % (str(seen), str(ROOT / "01.APP/nodelang/launcher.py"))
    env = {k: v for k, v in os.environ.items() if k != "DO_NOT_TRACK"}
    subprocess.run([sys.executable, "-c", stub], env=env, timeout=60, capture_output=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert seen.read_text() == "1"


def _node(script, env):
    import shutil
    import subprocess
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    return subprocess.run([node, "--input-type=module", "-e", script], env=env, capture_output=True, text=True,
                          timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


@pytest.mark.skipif(os.name != "nt", reason="console windows are a Windows behaviour")
def test_workshop_starts_python_windowless(tmp_path):
    root = _installed(tmp_path)
    folder = root / "nodelang/workshop"
    folder.mkdir(parents=True)
    (folder / "paths.mjs").write_bytes((WORKSHOP / "paths.mjs").read_bytes())
    env = {k: v for k, v in os.environ.items() if k != "ARCHHUB_PYTHON"}
    ran = _node("import {workshopPython} from %s; console.log(workshopPython(%s));"
                % (json.dumps((folder / "paths.mjs").as_uri()), json.dumps(str(folder))), env)
    assert ran.stdout.strip() == str(root / ".venv/Scripts/pythonw.exe"), ran.stderr
    env["ARCHHUB_PYTHON"] = str(root / ".venv/Scripts/python.exe")
    ran = _node("import {workshopPython} from %s; console.log(workshopPython(%s));"
                % (json.dumps((folder / "paths.mjs").as_uri()), json.dumps(str(folder))), env)
    assert ran.stdout.strip() == str(root / ".venv/Scripts/pythonw.exe"), ran.stderr


@pytest.mark.skipif(os.name != "nt", reason="console windows are a Windows behaviour")
def test_antigravity_discovery_runs_no_powershell(tmp_path):
    """With powershell unreachable the discovery still answers: it lists processes in pythonw."""
    import shutil
    import sys
    # PATH holds only node and python, so powershell cannot resolve; SystemRoot stays valid because
    # hosted-runner node and python abort at start without it ("(nullptr, 0)"), which proves nothing.
    reach = os.pathsep.join({str(Path(shutil.which("node") or "node").parent), str(Path(sys.executable).parent)})
    env = dict(os.environ, PATH=reach, WORKSHOP_STATE_DIR=str(tmp_path / "state"), ARCHHUB_PYTHON=sys.executable)
    assert shutil.which("powershell", path=reach) is None and shutil.which("pwsh", path=reach) is None
    ran = _node("import {antigravityProcesses} from %s; const rows=await antigravityProcesses();"
                "console.log(Array.isArray(rows)&&rows.every(r=>Number.isInteger(r.pid)&&Array.isArray(r.ports)));"
                % json.dumps((WORKSHOP / "extra-apps.mjs").as_uri()), env)
    assert ran.stdout.strip() == "true", ran.stderr[-400:]


@pytest.mark.skipif(os.name != "nt", reason="console windows are a Windows behaviour")
def test_opencode_decision_hook_runs_the_console_interpreter(tmp_path):
    """The OpenCode decisionCommand is a hook (every tool call), so python.exe like every other agent's hook;
    only the supervised tools-server connector keeps pythonw."""
    import hashlib
    from nodelang import workshop_config as config
    root = _installed(tmp_path)
    (root / "runtime").mkdir(exist_ok=True)  # the install already carries runtime/hooks
    (root / "runtime" / "node.exe").write_bytes(b"node")
    module = root / "nodelang" / "workshop" / "opencode-governance.mjs"
    module.parent.mkdir(parents=True)
    module.write_bytes(b"export const x=1;\n")
    loader = ("import {tool} from '@opencode-ai/plugin/tool';\n"
              "import {createOpenCodeGovernance} from '%s?revision=%s';\n"
              "export const ArchHubGovernance = createOpenCodeGovernance({\n"
              " workToolFactory:tool,\n"
              " workshop:{node:'%s',stateDirectory:'C:/old/handoff',connections:{'ses_A1':['aaaaaaaaaaaaaaaa']}},\n"
              " expectedSessions:{'ses_A1':'app:agent-session:runtime:%s'},\n"
              " selectedWorks:{'ses_A1':'assembly-instance:%s'},\n"
              " gateCommand:'C:/py/python.exe',\n gateArgs:['C:/gov/hooks/opencode_native_gate.py'],\n});\n") % (
        module.as_uri(), hashlib.sha256(module.read_bytes()).hexdigest(), str(root / "runtime" / "node.exe").replace("\\", "/"),
        "a" * 32, "a" * 32)
    text = config.render_governance_loader(config.spec_from_loader(loader), install_root=root, state_dir=tmp_path / "state")
    assert (root / ".venv/Scripts/python.exe").as_posix() in text and "pythonw" not in text
