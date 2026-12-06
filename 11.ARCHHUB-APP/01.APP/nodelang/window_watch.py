"""See every console window that appears, with the process chain that made it.

Founder (rule 33): "أنا مش عاوز ... اي حاجة تعمل بوب اب او فلاش على الشاشة بدون داعي"
(I don't want anything making a pop-up or flash on screen without reason).

One watcher, two uses:
  gate   `python -m nodelang.window_watch gate --seconds 300 --out DIR -- <command>`
         runs <command> (the installed build on the real-app rig's hidden desktop, isolated
         profile) and watches every rig desktop; any visible console window fails the gate.
  watch  `pythonw -m nodelang.window_watch watch` on the person's own desktop: each new console
         window goes to a log with its parent chain, and one Workshop line per new source.

It listens to the window manager's show event (SetWinEventHook, out of context): no polling,
no child process, no window of its own. A flash that lives a few milliseconds is still seen.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import sys
import threading
import time
from ctypes import wintypes as w
from pathlib import Path

CONSOLE_CLASSES = {"ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS"}
EVENT_OBJECT_SHOW = 0x8002
WINEVENT_SKIPOWNPROCESS = 0x0002
RIG_PREFIX = "ArchHubRealAppCheck-"
WINDOW_WATCH_NODE = {"id": "app.window_watch", "params": {
    "gate_seconds": 300,          # release scan length (founder: 5 minutes)
    "desktop_poll_seconds": 0.2,  # how often the gate looks for a new rig desktop
    "post_timeout_seconds": 10,   # one Workshop line may take this long, then it is logged unsent
    "watch_tick_seconds": 1}}     # the watchdog's own wake-up for a timed run
_PROC = ctypes.WINFUNCTYPE(None, w.HANDLE, w.DWORD, w.HWND, w.LONG, w.LONG, w.DWORD, w.DWORD)
_ENUM = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)


def _user32():
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.SetWinEventHook.restype = w.HANDLE
    u.SetWinEventHook.argtypes = (w.DWORD, w.DWORD, w.HMODULE, _PROC, w.DWORD, w.DWORD, w.DWORD)
    u.OpenDesktopW.restype = w.HANDLE
    u.OpenDesktopW.argtypes = (w.LPCWSTR, w.DWORD, w.BOOL, w.DWORD)
    u.SetThreadDesktop.argtypes = (w.HANDLE,)
    u.EnumDesktopWindows.argtypes = (w.HANDLE, _ENUM, w.LPARAM)
    return u


def desktops(prefix: str = RIG_PREFIX) -> list[str]:
    u, names = _user32(), []
    proc = ctypes.WINFUNCTYPE(w.BOOL, w.LPWSTR, w.LPARAM)(lambda name, _: (names.append(name), True)[1])
    u.EnumDesktopsW(u.GetProcessWindowStation(), proc, 0)
    return [name for name in names if name.startswith(prefix)]


def process_chain(pid: int, table: dict | None = None, depth: int = 8) -> list[dict]:
    """[{pid, name}] from the window's process up through its parents (names only, never command lines)."""
    if table is None:
        from .host_brokers import _windows_process_table
        try:
            table = _windows_process_table()
        except RuntimeError:
            table = {}
    chain, seen = [], set()
    while pid and pid not in seen and len(chain) < depth:
        seen.add(pid)
        row = table.get(pid)
        chain.append({"pid": pid, "name": row["name"] if row else "?"})
        pid = row["ppid"] if row else 0
    return chain


def _row(u, hwnd, desktop: str) -> dict | None:
    cls = ctypes.create_unicode_buffer(128)
    if not u.GetClassNameW(hwnd, cls, 128) or cls.value not in CONSOLE_CLASSES or not u.IsWindowVisible(hwnd):
        return None
    pid, title = w.DWORD(), ctypes.create_unicode_buffer(256)
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    u.GetWindowTextW(hwnd, title, 256)
    return {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "desktop": desktop, "hwnd": int(hwnd), "class": cls.value,
            "title": title.value[:120], "pid": int(pid.value), "owner": int(u.GetWindow(hwnd, 4) or 0),
            "chain": process_chain(int(pid.value))}


class Watcher(threading.Thread):
    """Watches one desktop (None = this process's own) until stop(); on_window(row) per visible console."""

    def __init__(self, desktop: str | None, on_window):
        super().__init__(name="window-watch:%s" % (desktop or "default"), daemon=True)
        self.desktop, self.on_window = desktop, on_window
        self.ready, self._stop, self.error = threading.Event(), threading.Event(), None
        self._seen = set()

    def stop(self):
        self._stop.set()

    def _report(self, u, hwnd):
        if hwnd in self._seen:
            return
        row = _row(u, hwnd, self.desktop or "default")
        if row:
            self._seen.add(hwnd)
            self.on_window(row)

    def run(self):
        u = _user32()
        try:
            if self.desktop:
                handle = u.OpenDesktopW(self.desktop, 0, False, 0x0001 | 0x0008 | 0x0040)
                if not handle or not u.SetThreadDesktop(handle):
                    raise ctypes.WinError(ctypes.get_last_error())
            def shown(_hook, _event, hwnd, obj, child, _thread, _ms):
                if obj == 0 and child == 0 and hwnd:  # OBJID_WINDOW, the window itself
                    self._report(u, hwnd)
            callback = _PROC(shown)
            hook = u.SetWinEventHook(EVENT_OBJECT_SHOW, EVENT_OBJECT_SHOW, None, callback, 0, 0, WINEVENT_SKIPOWNPROCESS)
            if not hook:
                raise ctypes.WinError(ctypes.get_last_error())
            u.EnumDesktopWindows(None, _ENUM(lambda hwnd, _: (self._report(u, hwnd), True)[1]), 0)
        except OSError as error:
            self.error = error
            self.ready.set()
            return
        self.ready.set()
        msg = w.MSG()
        while not self._stop.is_set():
            u.MsgWaitForMultipleObjects(0, None, False, 200, 0x04FF)  # QS_ALLINPUT
            while u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                u.TranslateMessage(ctypes.byref(msg))
                u.DispatchMessageW(ctypes.byref(msg))
        u.UnhookWinEvent(hook)


def gate(seconds: int, out: Path, command: list[str], prefix: str = RIG_PREFIX) -> int:
    """Run `command`, watch every rig desktop it opens; PASS = 0 visible console windows over >= seconds."""
    import subprocess
    out.mkdir(parents=True, exist_ok=True)
    found, watchers, lock = [], {}, threading.Lock()

    def seen(row):
        with lock:
            found.append(row)
    started = time.monotonic()
    child = subprocess.Popen(command, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    first = None
    while child.poll() is None:
        for name in desktops(prefix):
            if name not in watchers:
                watchers[name] = Watcher(name, seen)
                watchers[name].start()
                watchers[name].ready.wait(5)
                first = first or time.monotonic()
        time.sleep(WINDOW_WATCH_NODE["params"]["desktop_poll_seconds"])
    for watcher in watchers.values():
        watcher.stop()
    watched = round(time.monotonic() - (first or time.monotonic()), 1)
    errors = [str(x.error) for x in watchers.values() if x.error]
    verdict = "PASS" if not found and not errors and watched >= seconds and child.returncode == 0 else "FAIL"
    report = {"verdict": verdict, "visible_console_windows": len(found), "watched_seconds": watched,
              "required_seconds": seconds, "desktops": sorted(watchers), "command_exit": child.returncode,
              "watch_errors": errors, "windows": found, "total_seconds": round(time.monotonic() - started, 1)}
    (out / "window-scan.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    line = "%s: %d visible console windows in %.1f s on %d rig desktop(s) (required %d s, command exit %s)" % (
        verdict, len(found), watched, len(watchers), seconds, child.returncode)
    (out / "window-scan.txt").write_text(line + "\n" + "".join(
        "%s %s %s <- %s\n" % (r["time"], r["class"], r["title"], " <- ".join(c["name"] for c in r["chain"]))
        for r in found), encoding="utf-8")
    print(line)
    return 0 if verdict == "PASS" else 1


def source_key(row: dict) -> str:
    """One source = the window class plus the process names of its chain (pids change every run)."""
    return row["class"] + ":" + "<".join(c["name"] for c in row["chain"][:4])


def _post(text: str, key: str) -> str:
    """One Workshop room line; returns '' or the reason it could not be sent (logged, never shown)."""
    try:
        import psutil
        from .native_agent_mcp import _mailbox_call
        # Its own connector identity (the shape native_agent_mcp gives a named vendor), built here: never set in
        # os.environ, which every agent the app starts would inherit.
        context = {"archhub/sessionID": "mcp:window-watch:%d:%d" % (
            os.getpid(), round(psutil.Process().create_time() * 1000000))}
        answer = _mailbox_call("send", {"to": "*", "text": text, "idempotency_key": "window-watch:" + key[:80]},
                               context, one_shot=True,
                               timeout_seconds=WINDOW_WATCH_NODE["params"]["post_timeout_seconds"])
        return "" if answer.get("ok", True) else str(answer)[:200]
    except Exception as error:  # noqa: BLE001 - the watchdog never stops for the Workshop
        return "%s: %s" % (type(error).__name__, str(error)[:200])


def _watchdog(log: Path, post) -> Watcher:
    """Log every visible console window on this desktop; one Workshop line per new source."""
    log.parent.mkdir(parents=True, exist_ok=True)
    sources_file = log.with_suffix(".sources.json")
    try:
        known = set(json.loads(sources_file.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        known = set()
    lock = threading.Lock()

    def seen(row):
        key = source_key(row)
        with lock:
            fresh = key not in known
            if fresh:
                known.add(key)
                sources_file.write_text(json.dumps(sorted(known)), encoding="utf-8")
            row["new_source"] = fresh
            if fresh:
                row["workshop"] = post("Window watchdog: a visible console window appeared on the desktop (%s, %s). "
                                       "Process chain: %s. Logged in %s." % (row["class"], row["title"] or "untitled",
                                       " <- ".join(c["name"] for c in row["chain"]), log), key) or "sent"
            with log.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row) + "\n")
    watcher = Watcher(None, seen)
    watcher.start()
    watcher.ready.wait(10)
    if watcher.error:
        with log.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "error": str(watcher.error)}) + "\n")
    return watcher


def watch(log: Path, seconds: float, post=_post) -> int:
    """A timed watchdog run (scans, tests); the standing one is start_watchdog()."""
    watcher = _watchdog(log, post)
    deadline = time.monotonic() + seconds
    while not watcher.error and time.monotonic() < deadline:
        time.sleep(WINDOW_WATCH_NODE["params"]["watch_tick_seconds"])
    watcher.stop()
    return 1 if watcher.error else 0


_MUTEX = []
MUTEX_NAME = "Local\\ArchHubWindowWatch"  # one watcher per desktop session


def start_watchdog(log: Path | None = None, post=_post) -> Watcher | None:
    """The standing watchdog, inside the running app: one per desktop session (a named mutex), a daemon
    thread that sleeps in the window manager's queue and starts no process. None when one already runs."""
    if os.name != "nt" or _MUTEX:
        return None
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = w.HANDLE
    handle = kernel.CreateMutexW(None, False, MUTEX_NAME)
    if not handle or ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS: another app instance watches
        return None
    _MUTEX.append(handle)
    if log is None:
        from .user_paths import state_directory
        log = Path(state_directory()) / "logs" / "window-watch.jsonl"
    return _watchdog(log, post)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="window_watch")
    sub = parser.add_subparsers(dest="mode", required=True)
    g = sub.add_parser("gate")
    g.add_argument("--seconds", type=int, default=WINDOW_WATCH_NODE["params"]["gate_seconds"])
    g.add_argument("--out", type=Path, required=True)
    g.add_argument("--prefix", default=RIG_PREFIX)
    g.add_argument("command", nargs=argparse.REMAINDER)
    wa = sub.add_parser("watch")
    wa.add_argument("--log", type=Path, required=True)
    wa.add_argument("--seconds", type=float, required=True)
    args = parser.parse_args(argv)
    if args.mode == "gate":
        command = args.command[1:] if args.command[:1] == ["--"] else args.command
        if not command:
            parser.error("gate needs the command that runs the installed build after --")
        return gate(args.seconds, args.out, command, args.prefix)
    from .hidden_children import install
    install()  # under pythonw the Workshop post's imports must not open a console either
    return watch(args.log, args.seconds)


if __name__ == "__main__":
    if not globals().get("__package__"):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        __package__ = "nodelang"
    raise SystemExit(main())
