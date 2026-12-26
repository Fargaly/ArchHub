"""No unrequested window: founder rule 33, "أنا مش عاوز ... اي حاجة تعمل بوب اب او فلاش على الشاشة بدون داعي".

Real windows, real processes, on a hidden desktop this test creates (never the person's screen):
- the window watcher sees a console window the moment it is shown, with its process chain;
- a console-less process (pythonw, like the app) that starts `cmd` shows a console window, and
  with hidden_children installed it shows none.
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
import uuid
from ctypes import wintypes as w
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "01.APP"
pytestmark = pytest.mark.skipif(os.name != "nt", reason="console windows are a Windows behaviour")


class _StartupInfo(ctypes.Structure):
    _fields_ = [("cb", w.DWORD), ("lpReserved", w.LPWSTR), ("lpDesktop", w.LPWSTR), ("lpTitle", w.LPWSTR),
                ("dwX", w.DWORD), ("dwY", w.DWORD), ("dwXSize", w.DWORD), ("dwYSize", w.DWORD),
                ("dwXCountChars", w.DWORD), ("dwYCountChars", w.DWORD), ("dwFillAttribute", w.DWORD),
                ("dwFlags", w.DWORD), ("wShowWindow", w.WORD), ("cbReserved2", w.WORD),
                ("lpReserved2", ctypes.c_void_p), ("hStdInput", w.HANDLE), ("hStdOutput", w.HANDLE),
                ("hStdError", w.HANDLE)]


class _ProcessInfo(ctypes.Structure):
    _fields_ = [("hProcess", w.HANDLE), ("hThread", w.HANDLE), ("dwProcessId", w.DWORD), ("dwThreadId", w.DWORD)]


@pytest.fixture
def desktop():
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.CreateDesktopW.restype = w.HANDLE
    name = "nw-test-" + uuid.uuid4().hex[:10]
    handle = u.CreateDesktopW(name, None, None, 0, 0x10000000, None)
    assert handle, ctypes.WinError(ctypes.get_last_error())
    yield name
    u.CloseDesktop(w.HANDLE(handle))


def _run_on(desktop: str, cmdline: str, flags: int, timeout: float = 30.0) -> int:
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    si, pi = _StartupInfo(), _ProcessInfo()
    si.cb, si.lpDesktop = ctypes.sizeof(si), desktop
    env = dict(os.environ, PYTHONPATH=str(APP))
    block = ctypes.create_unicode_buffer("".join("%s=%s\0" % kv for kv in env.items()) + "\0")
    assert k.CreateProcessW(None, ctypes.create_unicode_buffer(cmdline), None, None, False, flags | 0x400,
                            block, None, ctypes.byref(si), ctypes.byref(pi)), ctypes.WinError(ctypes.get_last_error())
    try:
        assert k.WaitForSingleObject(pi.hProcess, int(timeout * 1000)) == 0, "child did not finish"
        code = w.DWORD()
        k.GetExitCodeProcess(pi.hProcess, ctypes.byref(code))
        return code.value
    finally:
        k.CloseHandle(pi.hProcess)
        k.CloseHandle(pi.hThread)


def _watch(desktop: str):
    sys.path.insert(0, str(APP))
    from nodelang.window_watch import Watcher
    rows = []
    watcher = Watcher(desktop, rows.append)
    watcher.start()
    assert watcher.ready.wait(10) and watcher.error is None, watcher.error
    return watcher, rows


def test_watcher_sees_a_console_window_with_its_process_chain(desktop):
    watcher, rows = _watch(desktop)
    try:
        assert _run_on(desktop, 'cmd.exe /d /c "ping -n 2 127.0.0.1 >nul"', 0x00000010) == 0  # CREATE_NEW_CONSOLE
        time.sleep(0.5)
    finally:
        watcher.stop()
    assert rows and rows[0]["class"] == "ConsoleWindowClass", rows
    assert any(c["name"] == "cmd.exe" for c in rows[0]["chain"]), rows[0]["chain"]


def test_watcher_reports_nothing_for_a_hidden_console(desktop):
    watcher, rows = _watch(desktop)
    try:
        assert _run_on(desktop, 'cmd.exe /d /c "ping -n 2 127.0.0.1 >nul"', 0x08000000) == 0  # CREATE_NO_WINDOW
        time.sleep(0.5)
    finally:
        watcher.stop()
    assert rows == []


_CHILD = ("import sys; sys.path.insert(0, %r)\n"
          "%s"
          "import subprocess; subprocess.run(['cmd.exe', '/d', '/c', 'ping -n 2 127.0.0.1 >nul'])\n"
          "import os; os.system('ping -n 2 127.0.0.1 >nul')\n")


@pytest.mark.parametrize("installed, expected_windows", [(False, True), (True, False)])
def test_a_windowless_process_starts_children_hidden_only_with_the_default(desktop, tmp_path, installed,
                                                                          expected_windows):
    quiet = Path(sys.executable).with_name("pythonw.exe")
    if not quiet.is_file():
        pytest.skip("no pythonw.exe beside this interpreter")
    script = tmp_path / "child.py"
    script.write_text(_CHILD % (str(APP), "from nodelang.hidden_children import install; assert install()\n"
                                if installed else ""), encoding="utf-8")
    watcher, rows = _watch(desktop)
    try:
        assert _run_on(desktop, '"%s" "%s"' % (quiet, script), 0) == 0
        time.sleep(0.5)
    finally:
        watcher.stop()
    assert bool(rows) is expected_windows, rows


def test_a_console_process_is_left_alone_and_the_visible_marker_is_kept(tmp_path):
    sys.path.insert(0, str(APP))
    from nodelang import hidden_children as hidden
    probe = "import sys; sys.path.insert(0, %r)\nfrom nodelang.hidden_children import install\nprint(install())" % str(APP)
    ran = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, timeout=60,
                         creationflags=hidden.CREATE_NO_WINDOW)  # a hidden console is still a console
    assert ran.stdout.strip() == "False", ran.stderr
    assert hidden.hidden_flags(0) == hidden.CREATE_NO_WINDOW
    assert hidden.hidden_flags(hidden.CREATE_NEW_CONSOLE) == hidden.CREATE_NEW_CONSOLE  # user-visible on purpose
    assert hidden.hidden_flags(hidden.DETACHED_PROCESS | 0x4000) == hidden.CREATE_NO_WINDOW | 0x4000


def test_the_launcher_installs_the_default_before_anything_else(tmp_path):
    seen = tmp_path / "order.txt"
    stub = ("import os, runpy, sys, types\n"
            "log = lambda s: open(%r, 'a').write(s + ' ')\n"
            "def stop(*a, **k):\n"
            "    log('state'); raise SystemExit(0)\n"
            "package = types.ModuleType('nodelang'); package.__path__ = []\n"
            "hidden = types.ModuleType('nodelang.hidden_children'); hidden.install = lambda: log('hidden')\n"
            "paths = types.ModuleType('nodelang.user_paths'); paths.state_directory = stop\n"
            "quiet = types.ModuleType('nodelang.quiet_update'); quiet.install_hotfix_imports = lambda *a, **k: None\n"
            "body = types.ModuleType('nodelang.body'); body.damage = lambda root: ''\n"
            "sys.modules.update({'nodelang': package, 'nodelang.user_paths': paths, 'nodelang.hidden_children': hidden,\n"
            "                    'nodelang.quiet_update': quiet, 'nodelang.body': body})\n"
            "runpy.run_path(%r)\n") % (str(seen), str(APP / "nodelang" / "launcher.py"))
    subprocess.run([sys.executable, "-c", stub], timeout=60, capture_output=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert seen.read_text().split() == ["hidden", "state"]


def test_the_standing_watchdog_runs_once_per_desktop_session(tmp_path):
    """The app starts it at boot; a second app instance (another process) gets None, never a second watcher."""
    log = tmp_path / "window-watch.jsonl"
    probe = ("import sys; sys.path.insert(0, %r)\n"
             "from pathlib import Path\n"
             "import nodelang.window_watch as ww\n"
             "ww.MUTEX_NAME = %r  # never the running app's own session mutex\n"
             "w = ww.start_watchdog(Path(%r), post=lambda text, key: 'not sent (test)')\n"
             "print(w is not None and w.error is None, ww.start_watchdog(Path(%r)) is None)\n"
             "sys.stdout.flush(); sys.stdin.readline()\n") % (str(APP), "Local\\nw-test-" + uuid.uuid4().hex[:8],
                                                             str(log), str(log))
    first = subprocess.Popen([sys.executable, "-c", probe], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                             creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        assert first.stdout.readline().split() == ["True", "True"]
        second = subprocess.run([sys.executable, "-c", probe.replace("sys.stdin.readline()", "pass")],
                                capture_output=True, text=True, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
        assert second.stdout.split()[0] == "False", second.stderr  # the first process holds the session's watcher
    finally:
        first.communicate("\n", timeout=60)


def test_a_fresh_install_writes_no_pythonw_hook_for_any_vendor(tmp_path, monkeypatch):
    """Setup's "Connect my AI assistants" into a temp HOME (every assistant folder present, even when the app
    itself runs under pythonw): no hook command names pythonw. Only OpenCode's supervised tools-server
    connector may (Bun ignores windowsHide); its decision hook does not."""
    import json
    sys.path.insert(0, str(APP))
    from nodelang import agent_onboard, assistant_registration as registration, native_agent_hooks
    install = tmp_path / "LocalAppData" / "ArchHub"
    for name in (".venv/Scripts/python.exe", ".venv/Scripts/pythonw.exe", "nodelang/native_stop_hook.py",
                 "nodelang/hook_decision.py", "BUILD_METADATA.json"):
        (install / name).parent.mkdir(parents=True, exist_ok=True)
        (install / name).write_text("{}", encoding="utf-8")
    (install / "nodelang/workshop").mkdir(parents=True)
    (install / "nodelang/workshop/opencode-plugin.mjs").write_text("export function createWorkshopPlugin(){}\n",
                                                                   encoding="utf-8")
    profile = tmp_path / "profile"
    for folder in (".claude", ".codex", ".gemini/config", ".cursor"):
        (profile / folder).mkdir(parents=True)
    local = tmp_path / "LocalAppData"
    (local / "Programs/@opencode-aidesktop").mkdir(parents=True)
    (local / "Programs/@opencode-aidesktop/OpenCode.exe").write_bytes(b"MZ")
    env = {"USERPROFILE": str(profile), "LOCALAPPDATA": str(local), "APPDATA": str(local), "PATH": "",
           "TEMP": str(local), "TMP": str(local)}
    monkeypatch.setattr(registration, "install_roots", lambda environment=None: (install, local / "ArchHub-Test"))
    monkeypatch.setattr(agent_onboard, "install_rules", lambda *a, **k: None)  # rules, not hooks; no rulesync here
    rows = {r["client"]: r["state"] for r in registration.connect_hooks_on_setup(consent=True, environment=env)}
    assert rows["claude-code"] == rows["codex"] == rows["gemini-cli"] == "configured", rows
    monkeypatch.setattr(native_agent_hooks.sys, "executable", str(install / ".venv/Scripts/pythonw.exe"))
    native_agent_hooks.install_cursor_hook_entries(profile)
    written = [p for p in profile.rglob("*") if p.is_file()]
    hooks = [p for p in written if "opencode" not in p.parts]
    assert {p.name for p in hooks} >= {"settings.json", "hooks.json"}
    assert [str(p) for p in hooks if "pythonw" in p.read_text(encoding="utf-8", errors="replace")] == []
    commands = [h["command"] for p in hooks if p.suffix == ".json"
                for groups in json.loads(p.read_text(encoding="utf-8")).get("hooks", {}).values()
                for g in groups for h in (g.get("hooks", [g]) if isinstance(g, dict) else [])
                if isinstance(h, dict) and "command" in h]
    assert commands and all("python.exe" in c for c in commands), commands
    for plugin in (p for p in written if "opencode" in p.parts):
        text = plugin.read_text(encoding="utf-8")
        assert "hook_decision" not in text or "pythonw" not in text.split("hook_decision")[0].rsplit("\n", 1)[-1]
