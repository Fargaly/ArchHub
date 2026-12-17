"""Real-app acceptance check: the INSTALLED ArchHub desktop app, driven on a hidden Windows desktop.

The founder's binding order: no ArchHub task is accepted without real-app evidence, meaning the
installed build, isolated, on a hidden desktop, with one screenshot per step (what was asked, what the
real window did). Every agent uses this one tool.

    python -B tools/real_app_check/real_app_check.py --scenario tools/real_app_check/scenarios/smoke.mjs \
        --out <new evidence dir> [--app <installed dir>] [--overlay <candidate dir>] [--input <json file>]

Guarantees:
  * A hidden desktop with a run-unique name (CreateDesktopW). The report proves the app's window is on
    it and belongs to this run's own processes. Native dialogs open there and are driven there by window messages.
  * Isolated profile: APPDATA, LOCALAPPDATA, USERPROFILE (with its shell folders), HOME, TEMP,
    CLAUDE_CONFIG_DIR and ARCHHUB_TEST_STATE_DIR point into the run folder; agent/session variables
    are dropped; own profile lock and CDP port; no bytecode; the launch directory is the run folder. The
    report proves the app wrote its state there.
  * The installed tree is never modified: its code is hashed before and after the run. With --overlay,
    only files under the code allowlist are laid over a copy of that code (contained, no links), and
    every report row says "CANDIDATE OVERLAY". Overlay Studio .jsx sources are compiled with this
    repository's packaging/compile_studio.cjs.
  * One Windows Job object (kill on close) owns the app, the probe and every winapp helper; every wait
    is bounded; the job is terminated in `finally` on every exit path.
  * Signing controls are refused; the retired CNG owner-key layer is never opened.
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import queue
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid
from ctypes import wintypes as w
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
if REPO.name == "03.TOOLS":
    REPO = REPO.parent
DEFAULT_WINAPP = shutil.which("winapp") or ""
# The installed tree's code; never its data (the installed folder also holds the founder's state).
CODE_ENTRIES = ("nodelang", "app", "runtime", "governed-bin", "workflows", "library", "custom_nodes",
                "ui_widgets", "skills", "VERSION", "BUILD_ID",
                "BUILD_METADATA.json", "version.json", "archhub.ico", "HOST_ARTIFACTS.json", "LICENSE",
                "requirements.txt")
# An overlay may only replace or add files under these code roots.
OVERLAY_ROOTS = ("nodelang", "app", "runtime", "workflows", "library", "custom_nodes", "ui_widgets",
                 "skills")
DROPPED_ENV = ("CLAUDE", "ARCHHUB", "WORKSHOP", "CODEX", "ANTHROPIC", "PYTHON")
OVERLAY_LABEL = "CANDIDATE OVERLAY"
INSTALLED_LABEL = "INSTALLED BUILD"


def free_port() -> int:
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


def isolated_env(base: dict, root: Path, *, cdp_port: int | None = None, lock_port: int | None = None) -> dict:
    """The app's whole environment: base minus agent/session variables, every profile path in root."""
    env = {key: value for key, value in base.items() if not key.upper().startswith(DROPPED_ENV)}
    for key in ("ARCHHUB_PROFILE_GUARD_LOG", "ARCHHUB_PROFILE_GUARD_ROOTS",
                "ARCHHUB_COURT_SOURCE", "ARCHHUB_OLD_GRAPH_SOURCE"):
        if key in base:
            env[key] = base[key]
    env.setdefault("ARCHHUB_PROFILE_GUARD_LOG", str(root / "PROFILE-WRITES.jsonl"))
    for name in ("APPDATA", "LOCALAPPDATA", "USERPROFILE", "TEMP"):
        env[name] = str(root / name)
    env.update(HOME=env["USERPROFILE"], TMP=env["TEMP"], CLAUDE_CONFIG_DIR=str(root / "claude-config"),
               ARCHHUB_TEST_STATE_DIR=str(root / "state"), ARCHHUB_VERIFY_NO_GPU="1",
               ARCHHUB_TEST_SECRET_STORE="profile",
               PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    if cdp_port is not None:
        env["QTWEBENGINE_REMOTE_DEBUGGING"] = "127.0.0.1:%d" % cdp_port
    if lock_port is not None:
        env["ARCHHUB_TEST_LOCK_PORT"] = str(lock_port)
    for name in ("APPDATA", "LOCALAPPDATA", "USERPROFILE", "TEMP", "ARCHHUB_TEST_STATE_DIR"):
        Path(env[name]).mkdir(parents=True, exist_ok=True)
    return env


def _profile_guard():
    # Absolute sibling import also works when loaded by path or from installed Python with -I.
    import importlib.util
    spec = importlib.util.spec_from_file_location("release_profile_guard", HERE / "profile_guard.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def tree_digest(root: Path, entries=CODE_ENTRIES) -> str:
    """sha256 over every source file's path and bytes under the given code entries. Bytecode caches
    are left out: the founder's own running app shares the installed tree and may write them."""
    digest = hashlib.sha256()
    for entry in entries:
        base = root / entry
        files = ([base] if base.is_file() else
                 sorted(path for path in base.rglob("*") if path.is_file() and "__pycache__" not in path.parts
                        and path.suffix.lower() not in (".pyc", ".pyo", ".dpapi")) if base.is_dir() else [])
        for path in files:
            digest.update(path.relative_to(root).as_posix().encode("utf-8") + b"\0")
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def overlay_files(overlay: Path) -> list:
    """The overlay's files, each under an allowed code root, contained, and not a link."""
    root = overlay.resolve()
    chosen = []
    for path in sorted(overlay.rglob("*")):
        if path.is_symlink() or path.is_junction():
            raise ValueError("overlay holds a link: %s" % path)
        if not path.is_file():
            continue
        relative = path.relative_to(overlay)
        resolved = path.resolve()
        if not resolved.is_relative_to(root) or ".." in relative.parts:
            raise ValueError("overlay path escapes its folder: %s" % relative)
        if "__pycache__" in relative.parts or path.suffix in (".pyc", ".pyo"):
            continue
        if path.suffix.lower() == ".dpapi" or (relative.parts[0] not in OVERLAY_ROOTS and relative.as_posix() != "archhub.ico"):
            raise ValueError("overlay path is outside the code allowlist: %s" % relative.as_posix())
        chosen.append(relative)
    return chosen


def stage_app(installed: Path, overlay: Path | None, run_dir: Path, *, repo: Path = REPO) -> tuple[Path, str, list]:
    """The tree to launch and its label. Without an overlay that is the installed tree itself."""
    if overlay is None:
        return installed, INSTALLED_LABEL, []
    files = overlay_files(overlay)
    app = run_dir / "app"
    app.mkdir(parents=True)
    for entry in CODE_ENTRIES:
        source = installed / entry
        if source.is_dir():
            shutil.copytree(source, app / entry, ignore=shutil.ignore_patterns("__pycache__", "*.dpapi"))
        elif source.is_file():
            shutil.copy2(source, app / entry)
    laid = []
    for relative in files:
        target = (app / relative).resolve()
        if not target.is_relative_to(app.resolve()):
            raise ValueError("overlay target escapes the copy: %s" % relative.as_posix())
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(overlay / relative, target)
        laid.append(relative.as_posix())
    if any(name.startswith("nodelang/studio/") and name.endswith(".jsx") for name in laid):
        (app / "packaging").mkdir(exist_ok=True)
        for name in ("compile_studio.cjs", "design_source.cjs"):  # the compiler requires its design-source reader
            shutil.copy2((repo / "03.TOOLS/packaging" if (repo / "03.TOOLS").is_dir() else repo / "packaging") / name, app / "packaging" / name)
        for name in ("package.json", "package-lock.json"):
            shutil.copy2(repo / name, app / name)
        compiled = subprocess.run(["node", "packaging/compile_studio.cjs"], cwd=app, capture_output=True,
                                  env={**os.environ, "ARCHHUB_NODE_MODULES": str(repo / "node_modules")},
                                  text=True, timeout=600)
        if compiled.returncode != 0:
            raise SystemExit("Studio recompile refused: " + (compiled.stdout + compiled.stderr)[-600:])
        laid.append("compiled Studio: " + compiled.stdout.strip()[-200:])
    return app, OVERLAY_LABEL, laid


def json_tail(raw: str):
    """winapp prints progress before its JSON; parse from the first object or array."""
    starts = [index for index in (raw.find("{"), raw.find("[")) if index >= 0]
    if not starts:
        raise ValueError("no JSON in winapp output")
    return json.loads(raw[min(starts):])


def pick_edit_slug(search: object, label: str) -> str:
    """From `winapp ui search <label> --json`, the selector of the one Edit with that label.

    The folder dialog names both its Text label and its Edit field "Folder:"; the Edit is chosen by
    element type, and exactly one must exist."""
    rows = search
    if isinstance(search, dict):
        lists = [value for value in search.values() if isinstance(value, list)
                 and all(isinstance(item, dict) for item in value)]
        rows = lists[0] if len(lists) == 1 else []
    edits = [row for row in rows or () if isinstance(row, dict)
             and str(row.get("type") or row.get("controlType") or "").lower() in ("edit", "textbox")
             and str(row.get("name") or "") == label]
    if len(edits) != 1:
        raise ValueError("expected exactly one Edit named %r, found %d" % (label, len(edits)))
    return str(edits[0].get("slug") or edits[0].get("selector"))


def run_result(steps: list, problems: list) -> str:
    """PASS only when every step passed and no run-level gate failed. A step that was not exercised
    makes the run INCOMPLETE, never PASS; any failed step or gate makes it FAIL."""
    failed = [row["asked"] for row in steps if row.get("result") not in ("PASS", "NOT EXERCISED")]
    skipped = [row["asked"] for row in steps if row.get("result") == "NOT EXERCISED"]
    if not steps:
        problems = [*problems, "FAIL: no step ran"]
    if failed:
        problems = [*problems, "FAIL: step(s) failed: " + "; ".join(failed)]
    if problems:
        return "; ".join(problems)
    if skipped:
        return "INCOMPLETE: not exercised: " + "; ".join(skipped)
    return "PASS"


def probe_deadline(started: float, probe_seconds: int, step_seconds, lines: list) -> float:
    """The probe gets --probe-seconds, and never less than --step-seconds for each step it declared
    (plus two minutes to start and finish), so a long crawl runs all its steps instead of the first few.
    The scenario is handed the same --step-seconds and ends each step within it."""
    declared = [str(line)[len("DECLARED "):] for line in lines if str(line).startswith("DECLARED ")]
    try:
        count = len(json.loads(declared[0])) if declared else 0
    except (ValueError, TypeError):
        count = 0
    return started + max(probe_seconds, count * step_seconds + 120 if count and step_seconds else 0)


def probe_problems(lines: list, exit_code, timed_out: bool, steps: list) -> list:
    """The probe passes only when it declared its steps, ran exactly those, said DONE and exited 0.
    Anything else is a failed run, whatever the rows say."""
    problems = []
    if timed_out:
        problems.append("FAIL: the scenario probe timed out")
    if exit_code != 0:
        problems.append("FAIL: the scenario probe exited with %r" % (exit_code,))
    if not any(str(line).startswith("DONE ") for line in lines):
        problems.append("FAIL: the scenario probe never reported DONE")
    declared = None
    for line in lines:
        if str(line).startswith("DECLARED "):
            try:
                declared = json.loads(str(line)[len("DECLARED "):])
            except ValueError:
                declared = None
            break
    observed = [row.get("asked") for row in steps]
    if not isinstance(declared, list) or not declared:
        problems.append("FAIL: the scenario declared no steps")
    elif observed != declared:
        problems.append("FAIL: the steps that ran differ from the declared steps (declared %d, ran %d)"
                        % (len(declared), len(observed)))
    return problems


# --- Windows plumbing: one hidden desktop and one Job object own everything this run starts. -------

class _StartupInfo(ctypes.Structure):
    _fields_ = [("cb", w.DWORD), ("r", w.LPWSTR), ("lpDesktop", w.LPWSTR), ("t", w.LPWSTR)] + \
               [(n, w.DWORD) for n in ("x", "y", "xs", "ys", "xc", "yc", "fa", "flags")] + \
               [("show", w.WORD), ("cb2", w.WORD), ("r2", ctypes.c_void_p),
                ("i", w.HANDLE), ("o", w.HANDLE), ("e", w.HANDLE)]


class _ProcessInfo(ctypes.Structure):
    _fields_ = [("hProcess", w.HANDLE), ("hThread", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD)]


class _BasicLimits(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", w.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", w.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", w.DWORD), ("SchedulingClass", w.DWORD)]


class _IoCounters(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _BasicLimits), ("IoInfo", _IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


class RunJob:
    """A Job object with KILL_ON_JOB_CLOSE: every process this run starts belongs to it, and closing
    it ends them all. No numeric PID is ever killed."""

    def __init__(self):
        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.k32.CreateJobObjectW.restype = w.HANDLE
        self.handle = self.k32.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = _ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = 0x2000          # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self.k32.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())

    def adopt(self, process_handle) -> None:
        if not self.k32.AssignProcessToJobObject(self.handle, w.HANDLE(process_handle)):
            raise ctypes.WinError(ctypes.get_last_error())

    def pids(self) -> list:
        class List(ctypes.Structure):
            _fields_ = [("assigned", w.DWORD), ("listed", w.DWORD), ("ids", ctypes.c_size_t * 4096)]
        listed = List()
        if not self.k32.QueryInformationJobObject(self.handle, 3, ctypes.byref(listed), ctypes.sizeof(listed), None):
            return []
        return [int(listed.ids[index]) for index in range(listed.listed)]

    def close(self) -> None:
        if self.handle:
            self.k32.TerminateJobObject(self.handle, 1)
            self.k32.CloseHandle(self.handle)
            self.handle = None


class JobRunner:
    """subprocess.run for the run's helper children. Each starts suspended and, before its first
    instruction, joins the run's Job and its own Job nested inside it (both verified); it keeps its handle
    and is waited on with a bound. When it ends (or passes its bound) its own Job is terminated, which
    ends every descendant it left (a python.exe redirector leaves one), and the runner waits, bounded,
    until that Job is empty. leftovers() lists every process still alive in the run's Job."""

    job_owned = True
    SETTLE_SECONDS = 15

    def __init__(self, job: RunJob):
        self.job, self.children = job, []
        self.ntdll = ctypes.WinDLL("ntdll")
        self.ntdll.NtResumeProcess.argtypes = [w.HANDLE]
        self.ntdll.NtResumeProcess.restype = ctypes.c_long

    def __call__(self, command, *, env=None, cwd=None, capture_output=True, text=True, timeout=120):
        own = RunJob()
        process = None
        try:
            process = subprocess.Popen(_profile_guard().command(command), env=env, cwd=cwd,
                                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       text=True, encoding="utf-8", errors="replace",
                                       creationflags=0x00000004 | 0x08000000)
            record = {"pid": process.pid, "command": [str(part)[:80] for part in command[:3]]}
            self.children.append(record)
            self.job.adopt(int(process._handle))
            own.adopt(int(process._handle))          # nested in the run's Job
            if process.pid not in self.job.pids() or process.pid not in own.pids():
                raise RuntimeError("helper %d did not join the run's Job" % process.pid)
            if self.ntdll.NtResumeProcess(w.HANDLE(int(process._handle))) != 0:
                raise RuntimeError("helper %d could not be resumed" % process.pid)
            try:
                out, err = process.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                self._end(own, record)
                out, err = process.communicate(timeout=10)
                record.update(timed_out=True, exit_code=process.returncode)
                return subprocess.CompletedProcess(command, -1, out, (err or "") + "\ntimed out after %ds" % timeout)
            record["exit_code"] = process.returncode
            return subprocess.CompletedProcess(command, process.returncode, out, err)
        finally:
            if process is not None and self.children and self.children[-1].get("pid") == process.pid:
                self._end(own, self.children[-1])
            own.close()
            if process is not None and process.poll() is None:
                process.kill()                       # its own handle, never a PID lookup
                process.communicate(timeout=10)

    def _end(self, own: RunJob, record: dict) -> None:
        """Terminate the helper's own Job and wait, bounded, until nothing in it is still alive."""
        own.k32.TerminateJobObject(own.handle, 1)
        deadline = time.monotonic() + self.SETTLE_SECONDS
        while own.pids() and time.monotonic() < deadline:
            time.sleep(0.1)
        record["left_alive"] = own.pids()
        if record["left_alive"]:
            raise RuntimeError("helper %d left %r alive past %ds" % (record["pid"], record["left_alive"],
                                                                   self.SETTLE_SECONDS))

    def leftovers(self) -> list:
        return self.job.pids()


class HiddenDesktop:
    """A new hidden desktop with a run-unique name; processes started here draw nowhere visible."""

    def __init__(self, job: RunJob, name: str | None = None):
        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.u32 = ctypes.WinDLL("user32", use_last_error=True)
        self.job, self.name = job, name or "ArchHubRealAppCheck-" + uuid.uuid4().hex[:12]
        self.u32.OpenDesktopW.restype = w.HANDLE
        if self.u32.OpenDesktopW(self.name, 0, False, 0x0001):
            raise RuntimeError("desktop %s already exists; refusing to share it" % self.name)
        self.u32.CreateDesktopW.restype = w.HANDLE
        self.handle = self.u32.CreateDesktopW(self.name, None, None, 0, 0x10000000, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())

    def spawn(self, cmdline: str, *, env: dict | None = None, cwd: str | None = None) -> _ProcessInfo:
        """Start a process on this desktop, suspended, inside the run's Job, then let it run."""
        si, pi = _StartupInfo(), _ProcessInfo()
        si.cb, si.lpDesktop = ctypes.sizeof(si), self.name
        block = (ctypes.create_unicode_buffer("".join("%s=%s\0" % kv for kv in env.items()) + "\0")
                 if env is not None else None)
        flags = 0x08000000 | 0x00004000 | 0x00000004 | (0x400 if env is not None else 0)
        if not self.k32.CreateProcessW(None, ctypes.create_unicode_buffer(cmdline), None, None, False, flags,
                                       block, cwd, ctypes.byref(si), ctypes.byref(pi)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            self.job.adopt(pi.hProcess)
        except OSError:
            self.k32.TerminateProcess(pi.hProcess, 1)
            raise
        self.k32.ResumeThread(pi.hThread)
        return pi

    def run(self, cmdline: str, timeout: int = 30, *, env=None, cwd=None) -> str:
        """Run one short command ON the hidden desktop (UI Automation sees that desktop only)."""
        handle, name = tempfile.mkstemp(suffix=".txt", dir=cwd)
        os.close(handle)
        out = Path(name)
        pi = self.spawn('cmd.exe /d /c "%s > "%s" 2>&1"' % (cmdline, out), env=env, cwd=cwd)
        try:
            if self.k32.WaitForSingleObject(pi.hProcess, timeout * 1000) != 0:
                self.k32.TerminateProcess(pi.hProcess, 1)   # its own handle, never a PID lookup
            return out.read_text(encoding="utf-8", errors="replace")
        finally:
            self.k32.CloseHandle(pi.hProcess); self.k32.CloseHandle(pi.hThread)
            try:
                out.unlink(missing_ok=True)
            except OSError:
                pass

    def windows(self, *, with_handles=False) -> list:
        """Visible top-level windows on THIS desktop, optionally with their HWND."""

        found = []
        callback = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)

        def visit(hwnd, _):
            if self.u32.IsWindowVisible(hwnd):
                pid, length = w.DWORD(), self.u32.GetWindowTextLengthW(hwnd)
                self.u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                title = ctypes.create_unicode_buffer(length + 1)
                self.u32.GetWindowTextW(hwnd, title, length + 1)
                row = (int(pid.value), title.value)
                found.append((*row, int(hwnd)) if with_handles else row)
            return True
        self.u32.EnumDesktopWindows(w.HANDLE(self.handle), callback(visit), 0)
        return found

    def close(self) -> None:
        if self.handle:
            self.u32.CloseDesktop(w.HANDLE(self.handle))
            self.handle = None


def native_folder_action(request):
    """Operate only the requested native dialog in this rig on its hidden desktop."""
    user = ctypes.windll.user32
    user.GetThreadDesktop.argtypes, user.GetThreadDesktop.restype = (w.DWORD,), w.HANDLE
    user.GetUserObjectInformationW.argtypes = (w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD))
    user.GetWindowThreadProcessId.argtypes = (w.HWND, ctypes.POINTER(w.DWORD))
    user.GetWindowTextLengthW.argtypes = (w.HWND,)
    user.GetWindowTextW.argtypes = (w.HWND, w.LPWSTR, ctypes.c_int)
    desktop = user.GetThreadDesktop(ctypes.windll.kernel32.GetCurrentThreadId())
    name, needed = ctypes.create_unicode_buffer(256), w.DWORD()
    if not user.GetUserObjectInformationW(desktop, 2, name, ctypes.sizeof(name), ctypes.byref(needed)):
        raise RuntimeError("Cannot verify the native worker desktop")
    if name.value.casefold() != request['desktop'].split('\\')[-1].casefold() or name.value.casefold() == 'default':
        raise RuntimeError("Native worker is outside the rig desktop")
    cancel_save = request.get('kind') == 'cancel-save'
    if cancel_save and request['title'] != 'Save session':
        raise ValueError('Only the Save session dialog may be cancelled')
    allowed = set(request['pids'])
    handles = []
    callback = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)

    def visit(handle, _):
        pid = w.DWORD()
        user.GetWindowThreadProcessId(handle, ctypes.byref(pid))
        title = ctypes.create_unicode_buffer(user.GetWindowTextLengthW(handle) + 1)
        user.GetWindowTextW(handle, title, len(title))
        if pid.value in allowed and title.value == request['title']:
            # Qt also makes a hidden same-titled top-level window; only the visible native dialog counts.
            kind = ctypes.create_unicode_buffer(80)
            user.GetClassNameW(w.HWND(handle), kind, len(kind))
            if kind.value != '#32770' or not user.IsWindowVisible(w.HWND(handle)):
                return True
            handles.append(handle)
        return True
    user.EnumDesktopWindows.argtypes = (w.HANDLE, callback, w.LPARAM)
    # Both native dialogs are created asynchronously after the Studio click.
    deadline = time.monotonic() + 5
    while True:
        user.EnumDesktopWindows(desktop, callback(visit), 0)
        if handles or time.monotonic() >= deadline:
            break
        time.sleep(min(.05, max(0, deadline - time.monotonic())))
    if len(handles) != 1:
        raise RuntimeError("Expected one matching native dialog owned by the rig")
    if cancel_save:
        dialog = w.HWND(handles[0])
        user.GetDlgItem.argtypes, user.GetDlgItem.restype = (w.HWND, ctypes.c_int), w.HWND
        cancel = user.GetDlgItem(dialog, 2)
        if not cancel or not user.GetDlgItem(dialog, 1):
            raise RuntimeError('Expected Save and Cancel in the file dialog')
        if not user.PostMessageW(dialog, 0x0111, 2, w.LPARAM(cancel)):  # WM_COMMAND, IDCANCEL
            raise ctypes.WinError()
        deadline = time.monotonic() + 5
        while user.IsWindow(dialog) and time.monotonic() < deadline:
            time.sleep(min(.05, max(0, deadline - time.monotonic())))
        if user.IsWindow(dialog):
            raise RuntimeError('The native Save session dialog did not close')
        return {'title': request['title'], 'cancelled': True, 'closed': True}
    # UI Automation raises COMError on the rig desktop; the #32770 dialog takes plain window messages.
    dialog = w.HWND(handles[0])
    user.GetDlgCtrlID.argtypes, user.GetParent.argtypes, user.GetParent.restype = (w.HWND,), (w.HWND,), w.HWND
    user.SendMessageW.argtypes, user.SendMessageW.restype = (w.HWND, w.UINT, w.WPARAM, ctypes.c_void_p), ctypes.c_ssize_t
    edits = []

    def child(handle, _):
        kind = ctypes.create_unicode_buffer(80)
        user.GetClassNameW(w.HWND(handle), kind, len(kind))
        if kind.value == 'Edit' and user.IsWindowVisible(w.HWND(handle)):
            # The Folder / File name field is the edit inside combo box 1148 (cmb13).
            parent, ids = handle, []
            while parent and parent != dialog.value:
                ids.append(user.GetDlgCtrlID(w.HWND(parent)))
                parent = user.GetParent(w.HWND(parent))
            edits.append((handle, ids))
        return True
    user.EnumChildWindows.argtypes = (w.HWND, callback, w.LPARAM)
    user.EnumChildWindows(dialog, callback(child), 0)
    named = [handle for handle, ids in edits if 1148 in ids]
    chosen = named if named else [handle for handle, _ in edits]
    if len(chosen) != 1:
        raise RuntimeError("Folder dialog Edit is ambiguous: " + json.dumps([ids for _, ids in edits]))
    edit = w.HWND(chosen[0])
    text = ctypes.create_unicode_buffer(request['folder'])
    if not user.SendMessageW(edit, 0x000C, 0, ctypes.cast(text, ctypes.c_void_p)):  # WM_SETTEXT
        raise RuntimeError("Folder field refused the text")
    readback = ctypes.create_unicode_buffer(len(request['folder']) + 2)
    user.SendMessageW(edit, 0x000D, len(readback), ctypes.cast(readback, ctypes.c_void_p))  # WM_GETTEXT
    if readback.value != request['folder']:
        raise RuntimeError("Folder field readback differs")
    user.GetDlgItem.argtypes, user.GetDlgItem.restype = (w.HWND, ctypes.c_int), w.HWND
    ok = user.GetDlgItem(dialog, 1)
    if not ok:
        raise RuntimeError('Expected the OK button in the folder dialog')
    # The first press may only navigate into the typed folder; the next one selects it.
    for _ in range(3):
        if not user.PostMessageW(w.HWND(ok), 0x00F5, 0, 0):  # BM_CLICK
            raise ctypes.WinError()
        deadline = time.monotonic() + 3
        while user.IsWindow(dialog) and time.monotonic() < deadline:
            time.sleep(min(.05, max(0, deadline - time.monotonic())))
        if not user.IsWindow(dialog):
            break
    if user.IsWindow(dialog):
        raise RuntimeError('The native folder dialog did not close')
    return {'title': request['title'], 'folder': request['folder'], 'closed': True}


def reopen_rig_window(desktop, state, pid):
    """Use the isolated launcher's Open ArchHub handler, also used by its tray."""
    import psutil
    port = int((state / "launcher-ipc-port").read_text().strip())
    owner = psutil.Process(pid)
    if pid not in desktop.job.pids():
        return {"error": "launcher is outside the rig job"}
    def owns_listener():
        return owner.is_running() and any(
            c.status == psutil.CONN_LISTEN and c.laddr == ("127.0.0.1", port)
            for c in owner.net_connections(kind="tcp"))
    if not owns_listener():
        return {"error": "isolated launcher does not own its Open listener"}
    with socket.create_connection(("127.0.0.1", port), timeout=JobRunner.SETTLE_SECONDS) as connection:
        if not owns_listener():
            return {"error": "isolated launcher changed before Open"}
        connection.sendall(b"[]\n")
    return {"requested": True}


def window_frame(desktop: HiddenDesktop, client_size=None) -> dict:
    """The rig's own ArchHub window as Windows holds it: maximised or not, and its client size in physical pixels."""
    user, ours, found = desktop.u32, set(desktop.job.pids()), []
    callback = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)

    def visit(hwnd, _):
        pid, title = w.DWORD(), ctypes.create_unicode_buffer(64)
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        user.GetWindowTextW(hwnd, title, 64)
        if pid.value in ours and title.value == 'ArchHub':
            found.append(hwnd)
        return True
    user.EnumDesktopWindows(w.HANDLE(desktop.handle), callback(visit), 0)
    if len(found) != 1:
        return {'error': 'expected one ArchHub window on the rig desktop, found %d' % len(found)}
    user.SetThreadDpiAwarenessContext.argtypes, user.SetThreadDpiAwarenessContext.restype = (w.HANDLE,), w.HANDLE
    previous = user.SetThreadDpiAwarenessContext(w.HANDLE(-4))  # per monitor: physical pixels, as the page reports them
    try:
        hwnd = w.HWND(found[0])
        client = w.RECT()
        if client_size is not None:
            if not (isinstance(client_size, list) and len(client_size) == 2 and
                    all(type(value) is int and 320 <= value <= 4096 for value in client_size)):
                return {'error': 'Invalid QA window size'}
            if user.IsZoomed(hwnd):
                user.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE, on the job-owned private desktop
            outer = w.RECT()
            if not user.GetWindowRect(hwnd, ctypes.byref(outer)) or not user.GetClientRect(hwnd, ctypes.byref(client)):
                return {'error': 'Could not measure the QA window frame'}
            width = client_size[0] + outer.right - outer.left - client.right
            height = client_size[1] + outer.bottom - outer.top - client.bottom
            if not user.SetWindowPos(hwnd, None, 0, 0, width, height, 0x0016):  # no move, z-order or activation
                return {'error': 'Could not resize the QA window'}
        if not user.GetClientRect(hwnd, ctypes.byref(client)):
            return {'error': 'Could not read back the QA window'}
        return {'zoomed': bool(user.IsZoomed(w.HWND(found[0]))), 'visible': bool(user.IsWindowVisible(w.HWND(found[0]))),
                'client': [client.right - client.left, client.bottom - client.top]}
    finally:
        if previous:
            user.SetThreadDpiAwarenessContext(previous)


def pick_folder(desktop: HiddenDesktop, python: str, title: str, folder: str, evidence: Path, env, *, kind='pick-folder') -> dict:
    request = evidence / 'native-folder-request.json'
    request.write_text(json.dumps({'kind': kind, 'title': title, 'folder': folder, 'desktop': desktop.name,
                                  'pids': desktop.job.pids()}), encoding='utf-8')
    command = subprocess.list2cmdline([python, str(HERE / 'real_app_check.py'), '--native-folder', str(request)])
    raw = desktop.run(command, 30, env=env, cwd=str(evidence))
    try:
        return json_tail(raw)
    except ValueError:
        return {'closed': False, 'error': 'The hidden native dialog worker returned no readable receipt.'}




def _graph_owner():
    import importlib.util
    spec = importlib.util.spec_from_file_location("graph_owner", HERE / "graph_owner.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _lines(stream, sink: queue.Queue) -> None:
    for line in stream:
        sink.put(line)
    sink.put(None)


def wait_for_studio_target(cdp: int, owner_endpoint: str, deadline: float) -> float | None:
    """Timestamp the first /studio page at the admitted NoGraph origin in this run's Qt debugger."""
    endpoint = "http://127.0.0.1:%d/json" % cdp
    owner = urlsplit(owner_endpoint)
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            with urllib.request.urlopen(endpoint, timeout=min(1, remaining)) as response:
                pages = json.load(response)
        except (OSError, ValueError):
            pages = None
        if isinstance(pages, list):
            for page in pages:
                if not isinstance(page, dict) or page.get("type") != "page" or not isinstance(page.get("url"), str):
                    continue
                try:
                    target = urlsplit(page["url"])
                except ValueError:
                    continue
                if (target.scheme, target.netloc, target.path) == (owner.scheme, owner.netloc, "/studio"):
                    observed = time.monotonic()
                    return observed if observed <= deadline else None
        time.sleep(min(0.25, max(0, deadline - time.monotonic())))
    return None


def clear_account_test_flags(state: Path) -> list[str]:
    """The probe can time out before its simulated outage or launcher observation ends."""
    removed = []
    for name in ("account-outage.active", "account-outage.observed", "account-browser-launch.observe", "account-browser-launch.count"):
        try:
            (state / name).unlink()
        except FileNotFoundError:
            continue
        removed.append(name)
    return removed


def prior_qa_profile(evidence: Path, out: Path, installed: Path):
    """Reuse only a completed synthetic QA run's own profile. Its screenshots stay in the prior report."""
    evidence = evidence.resolve(strict=True)
    if evidence.parent != out.parent or evidence == out:
        raise ValueError("A prior QA report in the same proof folder is required")
    report = json.loads((evidence / "report.json").read_text(encoding="utf-8"))
    root = Path(report["isolated_root"]).resolve(strict=True)
    if root.parent != evidence or not root.name.startswith("run-") or report.get("label") != INSTALLED_LABEL:
        raise ValueError("The selected profile did not belong to an isolated installed run")
    if Path(report["installed"]).resolve() != installed or not report.get("studio_open"):
        raise ValueError("The prior report must have opened this installed app")
    for name in ("state", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP"):
        if (root / name).resolve(strict=True).parent != root:
            raise ValueError("Isolated QA directories must remain inside their run")
    email = (evidence / "qa-owner-ready.txt").read_text(encoding="utf-8-sig").strip().lower()
    rows = json.loads((evidence / "steps.json").read_text(encoding="utf-8"))
    if not (email.startswith("qa+") and email.endswith("@archhub-cockpit-test.com")
            and any(row.get("result") == "PASS" and (row.get("got") or {}).get("verifiedAccount") is True for row in rows)):
        raise ValueError("The previous run lacks an admitted synthetic account receipt")
    return root, email


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    arguments = list(sys.argv[1:] if argv is None else argv)
    if len(arguments) == 2 and arguments[0] == '--native-folder':
        request = Path(arguments[1])
        if request.stat().st_size > 65536:
            raise ValueError('Native request exceeds its bound')
        try:
            result = native_folder_action(json.loads(request.read_text(encoding='utf-8')))
        except Exception as exc:
            result = {'closed': False, 'error': f'{type(exc).__name__}: {str(exc)[:240]}'}
        print(json.dumps(result), flush=True)
        return 0
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scenario", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--app", type=Path, default=Path(os.environ["LOCALAPPDATA"]) / "ArchHub")
    parser.add_argument("--overlay", type=Path)
    parser.add_argument("--input", type=Path, help="JSON handed to the scenario as ctx.input")
    parser.add_argument("--reuse-qa-profile", type=Path, help="Prior installed QA report whose synthetic Windows profile is reused in place")
    parser.add_argument("--winapp", default=os.environ.get("ARCHHUB_WINAPP", DEFAULT_WINAPP))
    parser.add_argument("--boot-seconds", type=int, default=600)
    parser.add_argument("--probe-seconds", type=int, default=1200)
    parser.add_argument("--step-seconds", type=int,
                        help="bound on each declared step; the probe gets at least steps x this (the crawl needs it)")
    parser.add_argument("--verify-warm-close", action="store_true")
    args = parser.parse_args(argv)
    if args.verify_warm_close and (args.overlay or args.scenario or args.input):
        parser.error("--verify-warm-close is a native installed-only check")
    if not args.verify_warm_close and args.scenario is None:
        parser.error("--scenario is required for the Studio check")
    if args.reuse_qa_profile and args.verify_warm_close:
        parser.error("Reusing QA sign-in is for Studio scenarios only")

    out = args.out.resolve()
    if out.exists() and any(out.iterdir()):
        raise SystemExit("evidence directory must be new or empty: %s" % out)
    out.mkdir(parents=True, exist_ok=True)
    _profile_guard().install(out / "PROFILE-WRITES.jsonl")
    installed = args.app.resolve()
    python = installed / ".venv" / "Scripts" / "python.exe"
    report = {"installed": str(installed), "installed_code_before": tree_digest(installed)}
    job = desktop = probe = profile_lease = qa_state = staged_copy = None
    qa_email = None
    failures, lines, timed_out, exit_code = [], [], False, None
    warm_trace, readbacks, warm_close_check, recent_writer = None, {}, None, None
    native_commands = []
    if args.verify_warm_close:
        report["native_f38"] = True
    try:
        job = RunJob()
        if args.reuse_qa_profile:
            import msvcrt
            run_dir, qa_email = prior_qa_profile(args.reuse_qa_profile, out, installed)
            profile_lease = (run_dir / "qa-profile.lock").open("a+b")
            profile_lease.seek(0)
            msvcrt.locking(profile_lease.fileno(), msvcrt.LK_NBLCK, 1)
            report["prior_qa_report"] = str(args.reuse_qa_profile.resolve())
        else:
            run_dir = Path(tempfile.mkdtemp(prefix="run-", dir=out))
        qa_state = run_dir / "state"
        report["stale_account_test_flags_cleared"] = clear_account_test_flags(qa_state)
        # A reused QA profile stays data only. The candidate copy goes outside any governed workspace
        # (the app derives its governed root from where its code runs) and is removed after the run.
        if args.reuse_qa_profile and args.overlay:
            staged_copy = Path(tempfile.mkdtemp(prefix="archhub-overlay-"))
        app, label, laid = stage_app(installed, args.overlay.resolve() if args.overlay else None, staged_copy or run_dir)
        for name in ("APPDATA", "LOCALAPPDATA", "USERPROFILE", "TEMP", "claude-config", "state"):
            (run_dir / name).mkdir(parents=True, exist_ok=True)
        # Shell folders the Windows file dialogs list; without them a second error window opens.
        for name in ("Desktop", "Documents", "Downloads", "Music", "Pictures", "Videos"):
            (run_dir / "USERPROFILE" / name).mkdir(exist_ok=True)
        cdp = free_port()
        env = isolated_env(dict(os.environ), run_dir, cdp_port=cdp, lock_port=free_port())
        if args.verify_warm_close:
            import f38_warm_close as warm_close_check
            warm_trace = run_dir / "state" / "f38-warm-close.jsonl"
            env["ARCHHUB_F38_WARM_CLOSE_TRACE"] = str(warm_trace)
            recent_writer = warm_close_check.RecentWriter(app, warm_trace)
        desktop = HiddenDesktop(job)
        report.update(label=label, build=(app / "BUILD_ID").read_text(encoding="utf-8").strip(), app=str(app),
                      overlay=str(args.overlay) if args.overlay else None, overlay_files=laid,
                      desktop=desktop.name, isolated_root=str(run_dir), launch_cwd=str(run_dir), cdp_port=cdp)
        # The run's NoGraph listener is admitted by profile paths, marker, endpoint and Job ownership.
        owner_module = _graph_owner()
        owner_plan = owner_module.plan_graph_owner(run_dir, env)
        report["boot_budget_seconds"] = args.boot_seconds
        report["boot_observation"] = "Qt launch request to discovery of the /studio page in the isolated Qt CDP target list"
        owner = owner_module.launch_nograph_owner(desktop, owner_plan, str(python), app,
                                                  runner=JobRunner(job), health_seconds=args.boot_seconds)
        started = owner.pop("launch_started_monotonic")
        report["nograph_owner"] = owner
        env = owner_plan["env"]
        report["owner_pid"] = owner["pid"]
        if args.verify_warm_close:
            report["boot_observation"] = "Qt launch to native owned ArchHub window; Studio readiness is not awaited"
            report["state_written_in_run_folder"] = sorted(path.name for path in (run_dir / "state").iterdir())[:20]
            try:
                warm_close_check.run_native_actions(desktop, owner, recent_writer,
                                                    time.monotonic() + args.probe_seconds, JobRunner.SETTLE_SECONDS,
                                                    readbacks, native_commands)
            finally:
                report["app_windows_on_desktop"] = ["ArchHub" for _ in readbacks.get("before", {}).get("visible_windows", [])]
        else:
            observed = wait_for_studio_target(cdp, owner["endpoint"], started + args.boot_seconds)
            report["studio_open"] = observed is not None
            if observed is None:
                raise RuntimeError("The isolated Qt debugger did not list the Studio page within the boot budget")
            report["boot_seconds"] = round(observed - started, 3)
            ours = set(job.pids())
            report["app_windows_on_desktop"] = [title for pid, title in desktop.windows() if pid in ours and title]
            report["state_written_in_run_folder"] = sorted(path.name for path in (run_dir / "state").iterdir())[:20]
            probe = subprocess.Popen(["node", str(HERE / "harness.mjs"), str(args.scenario.resolve())], cwd=str(HERE),
                                     text=True, encoding="utf-8", stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, env=env)
            job.adopt(int(probe._handle))
            scenario_input = json.loads(args.input.read_text(encoding="utf-8")) if args.input else None
            if args.scenario.name == 'settings_right_click.mjs':
                scenario_input = {**(scenario_input or {}), 'installedRoot': str(installed),
                                  'build': (installed / 'BUILD_ID').read_text(encoding='utf-8').strip()}
            if args.scenario.name in ('settings.mjs', 'settings_right_click.mjs'):
                scenario_input = {**(scenario_input or {}), 'installedPython': str(python)}
            probe.stdin.write(json.dumps({"cdp": cdp, "out": str(out), "label": label, "input": scenario_input,
                                          "isolated_root": str(run_dir), "qa_email": qa_email,
                                          "step_seconds": args.step_seconds}) + "\n")
            probe.stdin.flush()
            natives, sink = [], queue.Queue()
            report["native"] = natives
            threading.Thread(target=_lines, args=(probe.stdout, sink), daemon=True).start()
            probe_started = time.monotonic()
            deadline = probe_deadline(probe_started, args.probe_seconds, args.step_seconds, lines)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    timed_out = True
                    break
                try:
                    line = sink.get(timeout=remaining)
                except queue.Empty:
                    timed_out = True
                    break
                if line is None:
                    break
                lines.append(line.rstrip())
                if line.startswith("DECLARED "):
                    deadline = probe_deadline(probe_started, args.probe_seconds, args.step_seconds, lines)
                if line.startswith("NATIVE "):
                    request = json.loads(line[len("NATIVE "):])
                    if request.get("kind") == "pick-folder":
                        answer = pick_folder(desktop, str(python), request["title"], request["folder"], out, env)
                    elif request.get("kind") == "cancel-save":
                        answer = pick_folder(desktop, str(python), request["title"], "", out, env, kind="cancel-save")
                    elif request.get("kind") == "window-frame":
                        answer = window_frame(desktop, request.get("client"))
                    elif request.get("kind") == "reopen-rig-window":
                        answer = reopen_rig_window(desktop, run_dir / "state", owner["listener_pid"])
                    else:
                        answer = {"error": "unknown native request"}
                    natives.append(answer)
                    probe.stdin.write(json.dumps(answer) + "\n")
                    probe.stdin.flush()
        if probe is not None and not timed_out:
            try:
                exit_code = probe.wait(timeout=30)
            except subprocess.TimeoutExpired:
                timed_out = True
    except BaseException as exc:  # noqa: BLE001 - the report records it; the run fails
        import traceback
        failures.append("FAIL: the run raised %s: %s" % (type(exc).__name__, str(exc)[:300]))
        if getattr(exc, "problems", None):
            report["graph_owner_refused"] = list(exc.problems)
        report["exception"] = traceback.format_exc()[-3000:]
    finally:
        if warm_trace is not None:
            try:
                listener = report.get("nograph_owner", {}).get("listener_pid")
                writer = recent_writer.close() if recent_writer is not None else {}
                trace = sorted([*warm_close_check.events(warm_trace, listener), *native_commands],
                               key=lambda row: row["monotonic_ns"])
                report["f38"] = warm_close_check.verdict(trace, readbacks,
                                                         (warm_trace.parent / "nograph-http-port").exists(), writer)
                if report["f38"]["result"] == "FAIL":
                    failures.append("FAIL: " + report["f38"]["reason"])
            except (OSError, ValueError, KeyError, RuntimeError) as trace_error:
                failures.append("FAIL: the F38 lifecycle receipt failed: " + str(trace_error))
        if job is not None:
            job.close()                      # ends the app, the probe and any helper, by Job, not by PID
        if desktop is not None:
            desktop.close()
        if qa_state is not None:
            try:
                report["account_test_flags_cleared_on_exit"] = clear_account_test_flags(qa_state)
            except OSError as cleanup_error:
                failures.append("FAIL: could not restore the isolated QA account connection: " + str(cleanup_error))
        if profile_lease is not None:
            profile_lease.close()
        if staged_copy is not None:
            shutil.rmtree(staged_copy, ignore_errors=True)
            report["staged_copy_removed"] = not staged_copy.exists()
        report["probe"], report["probe_exit_code"], report["probe_timed_out"] = lines, exit_code, timed_out
        result = finalize_report(report, out, installed, failures)
    return result


def finalize_report(report: dict, out: Path, installed: Path, failures: list) -> int:
    """Always record the code digest, every gate and report.json."""
    for name, read in (("installed_code_after", lambda: tree_digest(installed)),):
        try:
            report[name] = read()
        except Exception as exc:  # noqa: BLE001 - an unreadable state is not a pass
            report[name] = "unreadable:%s" % type(exc).__name__
    steps_file = out / "steps.json"
    try:
        steps = json.loads(steps_file.read_text(encoding="utf-8")) if steps_file.exists() else []
    except ValueError:
        steps, failures = [], [*failures, "FAIL: steps.json is unreadable"]
    problems = [*failures, *[problem for problem in (
        None if report["installed_code_after"] == report.get("installed_code_before") else "FAIL: the installed code changed",
        None if report.get("app_windows_on_desktop") else "FAIL: no window of this run's app was found on its hidden desktop",
        None if report.get("state_written_in_run_folder") else "FAIL: the app wrote no state in the run folder",
    ) if problem]]
    if report.get("native_f38"):
        result = report.get("f38", {}).get("result")
        report["result"] = (problems[0] if problems else "PASS" if result == "PASS" else
                            "INCOMPLETE: F38 overlap was not exercised" if result == "NOT EXERCISED" else
                            "FAIL: no verified native F38 lifecycle")
    else:
        problems.extend(probe_problems(report.get("probe", []), report.get("probe_exit_code"),
                                       report.get("probe_timed_out", True), steps))
        report["result"] = run_result(steps, problems)
    (out / "report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key not in ("probe", "exception")},
                     indent=1, ensure_ascii=False)[:4000])
    for row in steps:
        print("%s | %s | %s | %s" % (row.get("result"), row.get("asked"), row.get("did"), Path(str(row.get("shot"))).name))
    return 0 if report["result"] == "PASS" else 2 if report["result"].startswith("INCOMPLETE") else 1


if __name__ == "__main__":
    sys.exit(main())
