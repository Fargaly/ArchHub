"""The running app answers routine safety checks, so no new Python starts for each agent action (HOOKLATENCY).

The native launcher sends {"op": "decide_tool"} over this pipe after checking that ArchHub's own process holds it.
The answer is the same decide() as the hook's and only ever a plain allow; anything else, and any failure, is
{"_cold_required": true}, which the launcher does not accept, so it runs its full check. Nothing here approves,
takes a permit, makes a card or releases one.
"""
import hashlib
import json
import logging
import os
import re
import threading

from . import hook_decision as hooks
from .user_paths import state_directory

_PREFIX = "\\\\.\\pipe\\ArchHub-decisions-"
_INSTANCES = 4
# step_timeout_ms: one read or write of a connection; a slower client is dropped
PIPE_NODE = {"id": "hooks.decision_pipe", "params": {"step_timeout_ms": 2000}}
_CLIENT_RIGHTS = (0x120089 | 0x120116) & ~0x4  # read and write without FILE_CREATE_PIPE_INSTANCE
_VENDORS = ("codex", "claude", "claude-code", "gemini", "gemini-cli")
_COLD = {"_cold_required": True}
_VARIABLE = re.compile(r"\$|%\w+%")


def pipe_name(environment) -> str:
    # as the launcher names it: the resolved state folder, lower case
    folder = os.path.realpath(state_directory(environment)).rstrip("\\").lower()
    return _PREFIX + hashlib.sha256(folder.encode("utf-8")).hexdigest()[:24]


def _code() -> tuple:
    held = os.stat(hooks.__file__)
    return held.st_mtime_ns, held.st_size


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


def serve(environment=None) -> str:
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

    def one(handle, overlapped):
        buffer = win32file.AllocateReadBuffer(65536)
        win32file.ReadFile(handle, buffer, overlapped)
        size = step(handle, overlapped)
        try:
            request = json.loads(bytes(buffer[:size]).decode("utf-8"))
            # an updated hook file is judged by the hook until ArchHub starts again
            reply = answer_for(request, environment) if _code() == code else _COLD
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
        while True:
            try:
                if win32pipe.ConnectNamedPipe(handle, overlapped) == 997:  # ERROR_IO_PENDING: wait for a client
                    win32event.WaitForSingleObject(overlapped.hEvent, win32event.INFINITE)
                one(handle, overlapped)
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
    return name
