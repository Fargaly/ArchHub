"""The safety checks' warm side: a small process of ArchHub's own answers over one pipe (HOOKLATENCY).

It runs apart from the app, above normal priority, so neither a busy PC nor the app's Python lock holds an answer.
{"op": "decide_tool"} is the app's quick answer: the same decide() as the hook's and only ever a plain allow.
{"op": "check"} (the current launcher) adds the agent's environment and folder: a call the quick answer does not
take is judged by hook_decision itself, in a process started ahead, one call each - the hook the agent would have
started, only already loaded. Anything else, and any failure, is {"_cold_required": true}: the launcher then runs
the full check itself.
"""
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

from . import hook_decision as hooks
from .user_paths import state_directory

_PREFIX = "\\\\.\\pipe\\ArchHub-decisions-"
_INSTANCES = 16  # a full check holds its instance while it runs
_REQUEST_BYTES = 1 << 20
_SPARES = 2  # checks loaded ahead
# step_timeout_ms: one read or write of a connection; a slower client is dropped
PIPE_NODE = {"id": "hooks.decision_pipe", "params": {"step_timeout_ms": 2000}}
_CLIENT_RIGHTS = (0x120089 | 0x120116) & ~0x4  # read and write without FILE_CREATE_PIPE_INSTANCE
_VENDORS = ("codex", "claude", "claude-code", "gemini", "gemini-cli")
_COLD = {"_cold_required": True}
_VARIABLE = re.compile(r"\$|%\w+%")
_ABOVE_NORMAL, _NO_WINDOW = 0x00008000, 0x08000000


def pipe_name(environment) -> str:
    # as the launcher names it: the resolved state folder, lower case
    folder = os.path.realpath(state_directory(environment)).rstrip("\\").lower()
    return _PREFIX + hashlib.sha256(folder.encode("utf-8")).hexdigest()[:24]


def _code() -> tuple:
    held = os.stat(hooks.__file__)
    return held.st_mtime_ns, held.st_size


def _stamp() -> int:
    """The newest change to any module a waiting check may already hold."""
    return max(entry.stat().st_mtime_ns for entry in os.scandir(Path(hooks.__file__).parent)
               if entry.name.endswith(".py"))


def _card_due(environment) -> bool:
    """A waiting card the hook would release on this call: the call is the hook's."""
    path = hooks._ask_path(environment)
    if not path.is_file():
        return False
    permissions = hooks.read_permissions(environment)
    if permissions["runMode"] == "Plan only":
        return False
    return any(row.get("status") == "pending" and (
        hooks._draft_card(row, permissions) or not row.get("rechecked")
        and (row.get("replay") or {}).get("kind") == "permit" and (row.get("replay") or {}).get("tool"))
        for row in hooks._read_holds(path)["holds"].values())


def _routine(payload, vendor, environment) -> bool:
    """A read, a plain file write or a shell line that names nothing protected, deletes, sends, installs or pays."""
    event = hooks._plain_local_call(payload, vendor, environment)
    if event is None or not isinstance(payload.get("cwd"), str) or not payload["cwd"]:
        return False  # without the agent's folder a relative path would be read against ArchHub's
    tool, data = event["tool"].casefold(), event["input"]
    action = hooks.classify(event, environment)[0]
    said = [str(data.get(key) or "") for key in
            ("command", "cmd", "file_path", "path", "filePath", "notebook_path", "workdir")]
    if any(_VARIABLE.search(value) for value in said):
        return False  # a variable may hold something else in ArchHub than in the agent
    if action == "read":
        return True
    if action == "write":
        landing = os.path.normpath(os.path.join(event["cwd"], said[2] or said[3] or said[4] or said[5]))
        return (tool in hooks._LATE_WRITES and not hooks._HOOK_FOLDER.search(landing)
                and not hooks._SECURITY_ANYWHERE.search(landing))
    command = data.get("command") or data.get("cmd")
    return bool(action == "shell" and isinstance(command, str) and not hooks._LATE_HARM.search(command)
                and not hooks._LATE_HARM.search(re.sub(r"[\"'\\]", "", command))
                and not hooks._SECURITY_ANYWHERE.search(command)
                and not hooks._money_or_deploy(tool, tool, data, event["cwd"]))


def answer_for(request, environment) -> dict:
    """{"decision": wire answer} for a plain allow, else _COLD."""
    if type(request) is not dict or request.get("op") != "decide_tool":
        return _COLD
    payload, vendor = request.get("payload"), request.get("vendor")
    if (type(payload) is not dict or vendor not in _VENDORS or "approval" in payload
            or payload.get("hook_event_name", "PreToolUse") not in ("PreToolUse", "BeforeTool")
            or not _routine(payload, vendor, environment) or _card_due(environment)):
        return _COLD
    decision = hooks.decide(payload, vendor, environment=environment, app=True)
    return _COLD if decision is None else {"decision": hooks.render(decision, vendor)}


class Checks:
    """Full checks loaded ahead. Each process judges one call with that agent's environment and ends."""

    def __init__(self):
        self.held, self.lock = [], threading.Lock()

    def _start(self):
        python = Path(sys.executable).with_name("python.exe")  # as the launcher's own full check
        return _stamp(), subprocess.Popen(
            [str(python if python.is_file() else sys.executable), str(hooks.__file__), "--warm"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=_NO_WINDOW | _ABOVE_NORMAL if os.name == "nt" else 0)

    def fill(self):
        with self.lock:
            while len(self.held) < _SPARES:
                self.held.append(self._start())

    def take(self):
        stamp = _stamp()
        with self.lock:
            while self.held:
                held, process = self.held.pop(0)
                if held == stamp and process.poll() is None:
                    return process
                process.stdin.close()  # loaded before an update: it ends without judging
        return self._start()[1]

    def run(self, vendor, raw, cwd, env, within) -> dict:
        process = self.take()
        call = json.dumps({"vendor": vendor, "raw": raw, "cwd": cwd, "env": env, "within": within})
        try:
            out, _ = process.communicate((call + "\n").encode("utf-8"), timeout=max(0.1, within - 0.2))
            return {"decision": json.loads(out), "code": process.returncode}
        except (subprocess.TimeoutExpired, ValueError, OSError):
            process.kill()
            logging.getLogger(__name__).warning("A warm check gave no answer", exc_info=True)
            return _COLD
        finally:
            threading.Thread(target=self.fill, daemon=True).start()

    def close(self):
        with self.lock:
            while self.held:
                self.held.pop()[1].stdin.close()


def check_for(request, environment, checks) -> dict:
    """The answer to {"op": "check"}: the quick plain allow, else the full check with the agent's environment."""
    vendor, raw, cwd = request.get("vendor"), request.get("raw"), request.get("cwd")
    env, within = request.get("env"), request.get("within")
    if (vendor not in _VENDORS or type(raw) is not str or type(cwd) is not str or not os.path.isdir(cwd)
            or type(env) is not dict or not all(type(v) is str for v in env.values())
            or type(within) not in (int, float) or within <= 0):
        return _COLD
    if pipe_name(env) != pipe_name(environment):
        return _COLD  # another state folder
    try:
        payload = json.loads(raw)
    except ValueError:
        return _COLD
    if type(payload) is not dict or "approval" in payload:
        return _COLD  # the hook says what these get
    quick = answer_for({"op": "decide_tool", "vendor": vendor, "payload": payload}, environment)
    return {**quick, "code": 0} if quick != _COLD else checks.run(vendor, raw, cwd, env, float(within))


def _owner_only(mask):
    import win32api, win32con, win32security
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    sid = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
    dacl = win32security.ACL()
    dacl.AddAccessAllowedAce(win32security.ACL_REVISION, mask, sid)  # his own SID only
    descriptor = win32security.SECURITY_DESCRIPTOR()
    descriptor.SetSecurityDescriptorOwner(sid, 0)
    descriptor.SetSecurityDescriptorDacl(1, dacl, 0)
    attributes = win32security.SECURITY_ATTRIBUTES()
    attributes.SECURITY_DESCRIPTOR = descriptor
    return attributes, dacl


def serve(environment=None, checks=None) -> str:
    """Hold the pipe in this process. The first instance refuses an already held name; all instances are made now
    and the DACL then drops the create right, so no other process can add one."""
    import pywintypes, win32event, win32file, win32pipe, win32security
    environment = os.environ if environment is None else environment
    name, code = pipe_name(environment), _code()
    attributes, _ = _owner_only(0x1F01FF)

    def instance(first):
        # overlapped, so every step has a deadline; the first also gets first-instance and WRITE_DAC
        return win32pipe.CreateNamedPipe(
            name, win32pipe.PIPE_ACCESS_DUPLEX | 0x40000000 | (0x00080000 | 0x00040000 if first else 0),
            win32pipe.PIPE_TYPE_MESSAGE | win32pipe.PIPE_READMODE_MESSAGE | win32pipe.PIPE_WAIT
            | win32pipe.PIPE_REJECT_REMOTE_CLIENTS, _INSTANCES, 65536, 65536, 0, attributes)

    def step(handle, overlapped) -> int:
        if win32event.WaitForSingleObject(overlapped.hEvent, PIPE_NODE["params"]["step_timeout_ms"]) != win32event.WAIT_OBJECT_0:
            win32file.CancelIo(handle)
        return win32file.GetOverlappedResult(handle, overlapped, True)  # raises for a cancelled step

    def one(handle, overlapped, buffer):
        win32file.ReadFile(handle, buffer, overlapped)
        size = step(handle, overlapped)
        try:
            request = json.loads(bytes(buffer[:size]).decode("utf-8"))
            # an updated hook file is judged by the hook until ArchHub starts again
            if _code() != code:
                reply = _COLD
            elif checks is not None and type(request) is dict and request.get("op") == "check":
                reply = check_for(request, environment, checks)
            else:
                reply = answer_for(request, environment)
        except Exception:  # noqa: BLE001 - whatever failed, the launcher runs the full check
            logging.getLogger(__name__).warning("Decision left to the hook", exc_info=True)
            reply = _COLD
        win32file.WriteFile(handle, json.dumps(reply).encode("utf-8"), overlapped)
        step(handle, overlapped)
        win32file.ReadFile(handle, buffer, overlapped)  # until the client has read the answer and closed
        step(handle, overlapped)

    def loop(handle):
        overlapped = pywintypes.OVERLAPPED()
        overlapped.hEvent = win32event.CreateEvent(None, True, False, None)
        buffer = win32file.AllocateReadBuffer(_REQUEST_BYTES)
        while True:
            try:
                if win32pipe.ConnectNamedPipe(handle, overlapped) == 997:  # ERROR_IO_PENDING: wait for a client
                    win32event.WaitForSingleObject(overlapped.hEvent, win32event.INFINITE)
                one(handle, overlapped, buffer)
            except pywintypes.error as ended:
                if ended.winerror != 109:  # the client closing is the normal end
                    logging.getLogger(__name__).debug("Decision pipe connection ended: %s", ended)
            finally:
                try:
                    win32pipe.DisconnectNamedPipe(handle)
                except pywintypes.error as reset:
                    logging.getLogger(__name__).warning("Decision pipe reset failed: %s", reset)

    handles = [instance(True)] + [instance(False) for _ in range(_INSTANCES - 1)]
    win32security.SetSecurityInfo(handles[0], win32security.SE_KERNEL_OBJECT,
                                  win32security.DACL_SECURITY_INFORMATION, None, None,
                                  _owner_only(_CLIENT_RIGHTS)[1], None)
    for handle in handles:
        threading.Thread(target=loop, args=(handle,), daemon=True, name="archhub-decisions").start()
    threading.Thread(target=hooks.scan_ahead, args=(environment,), daemon=True).start()
    if checks is not None:
        threading.Thread(target=checks.fill, daemon=True).start()
    return name


def start():
    """ArchHub starts the answering process. Its stdin is the lifeline: when ArchHub ends, it ends."""
    pythonw = Path(sys.executable).with_name("pythonw.exe")  # the launcher trusts only this shape of server
    return subprocess.Popen(
        [str(pythonw if pythonw.is_file() else sys.executable), "-m", "nodelang.decision_pipe"],
        cwd=str(Path(__file__).resolve().parents[1]), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, creationflags=_NO_WINDOW if os.name == "nt" else 0)


def main() -> None:
    if os.name == "nt":
        import ctypes
        kernel = ctypes.windll.kernel32
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.SetPriorityClass(ctypes.c_void_p(kernel.GetCurrentProcess()), _ABOVE_NORMAL)
    checks = Checks()
    serve(checks=checks)
    sys.stdin.buffer.read()  # returns when ArchHub is gone
    checks.close()
    hooks.end_scanner_ahead()
    os._exit(0)


if __name__ == "__main__":
    main()
