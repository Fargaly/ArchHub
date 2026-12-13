"""The agent hook entries' state folder, pending-ask markers and the Codex hook health record (standard library only).

Codex's pre-tool entry and Claude's/Gemini's after-tool entry are the native launcher
`runtime/hooks/codex_hook_launcher.exe` (03.TOOLS/tools/codex-hook-launcher). Pre-tool, when its hook decision cannot
answer, it denies the call and writes `<state>/hooks/codex-hook-health.json` ({"failing", "cause", "at", "fix", "seen"}); the next good
answer clears it. This module owns that record's reading for Home and his OK on its notice.
"""
import json
import os
import sys
import time

REPAIR = "ArchHub > Settings > Agents > Codex > Review channel repair, then Apply reviewed repair"
HEALTH_FILE = "codex-hook-health.json"


def state_directory(environment):
    # The same order as nodelang.user_paths.state_directory (not imported: hook entries load nothing of ArchHub).
    if "ARCHHUB_TEST_STATE_DIR" in environment:
        return environment["ARCHHUB_TEST_STATE_DIR"]
    if environment.get("ARCHHUB_STATE_DIR"):
        return os.path.expanduser(environment["ARCHHUB_STATE_DIR"])
    return os.path.join(environment.get("LOCALAPPDATA") or os.path.expanduser("~\\AppData\\Local"), "ArchHub")


def marker_name(vendor, session) -> str:
    """The pending-ask marker of one asking session (the launcher's --after mode computes the same: hex of UTF-8)."""
    return ("%s\n%s" % (vendor, session)).encode("utf-8").hex()


def marker(environment, vendor, session) -> str:
    return os.path.join(state_directory(environment), "hooks", "pending-asks", marker_name(vendor, session))


def _health_path(environment):
    return os.path.join(state_directory(environment), "hooks", HEALTH_FILE)


def _read(environment) -> dict:
    """The health record: {} when there is none; a record that cannot be read is shown as a failure."""
    path = _health_path(environment)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as handle:
            held = json.load(handle)
    except (OSError, ValueError) as error:
        held = {"failing": True, "cause": "the hook health record is unreadable (%s)" % type(error).__name__,
                "fix": REPAIR}
    return held if isinstance(held, dict) else {"failing": True, "cause": "the hook health record is not an object",
                                                "fix": REPAIR}


def health(environment=None):
    """The last launcher failure Home shows, or None when the last call was answered (or he pressed OK)."""
    held = _read(os.environ if environment is None else environment)
    return held if held.get("failing") is True and not held.get("seen") else None


def seen(environment=None):
    """He pressed OK on Home's notice: it leaves Home until the next failure."""
    environment = os.environ if environment is None else environment
    held = health(environment)
    if not held:
        return
    from .hook_decision import _STORE_PAUSE, _STORE_TRIES  # the approval store's own retry for a held file
    path = _health_path(environment)
    try:
        temporary = path + ".%d.tmp" % os.getpid()
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump({**held, "seen": True, "seenAt": time.time()}, handle)
        for attempt in range(_STORE_TRIES):  # a scanner or reader may hold the file a moment
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if attempt == _STORE_TRIES - 1:
                    raise
                time.sleep(_STORE_PAUSE)
    except OSError as error:  # the notice stays on Home; say why
        sys.stderr.write("ArchHub: the Codex hook notice could not be marked seen (%s).\n" % error)
        raise
