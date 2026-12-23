"""Workshop declaration nodes; the mailbox remains the only coordination channel."""
from hashlib import sha256
import ntpath
from pathlib import Path


SESSION_KEYS = {"threadId": "codex", "ai.opencode/sessionID": "opencode",
                "claude/sessionID": "claude", "gemini/sessionID": "gemini",
                "goose/sessionID": "goose", "archhub/sessionID": "archhub"}
SESSION_KEYS.update({"antigravity/sessionID": "antigravity", "antigravity-ide/sessionID": "antigravity-ide",
                     "cursor/conversationID": "cursor"})


# Liveness per process incarnation: dead stays dead; alive is re-checked after session_poll_ms. Every connector
# read every declaration's lineage through psutil each second (80% of an idle connector's CPU).
_VERDICTS = {}
_RUNNING = (None, 0, frozenset(), 0)   # (monotonic, wall time, process ids Windows listed then, Windows start)


def _was_gone(pid, created_at, recheck):
    """True when a process born before the last process list is not in it: dead for good, with no question of its own.

    27,187 old rows each asked Windows on their own: 27 s per agent check on the founder's PC (2026-12-23).
    """
    global _RUNNING
    import psutil
    import time
    now = time.monotonic()
    if _RUNNING[0] is None or now - _RUNNING[0] >= recheck:
        wall = time.time()   # before the list: a process born while it is read is asked on its own
        _RUNNING = (now, wall, frozenset(psutil.pids()), psutil.boot_time())
    if pid not in _RUNNING[2]:
        return created_at < _RUNNING[1]
    if created_at >= _RUNNING[3] - 86400:
        return False
    # Born before this Windows start: almost surely an old id given to another program, but the start moves with the
    # clock, so Windows still decides. Only the fast question: a protected process refuses it at once, where the full
    # one costs 86 ms.
    try:
        born = psutil.Process(pid)._proc.create_time(fast_only=True)
    except (AttributeError, TypeError):   # another psutil: the caller's full question answers
        return False
    except psutil.Error:                  # protected or ended: not the agent of this row
        return True
    return abs(born - created_at) >= 0.00001


def _alive(row, *, strict=False):
    key = (row["pid"], row["created_at"])
    known = None if strict else _VERDICTS.get(key)
    if known is not None and known[0] is False:
        return False   # before the imports below: thousands of dead rows are asked on every poll
    import psutil
    import time
    from .library_engines import LIBRARY_ITEM_ENGINES
    recheck = LIBRARY_ITEM_ENGINES['tool_workshop']['params']['session_poll_ms'] / 1000
    if known is not None and (known[0] is False or time.monotonic() - known[1] < recheck):
        return known[0]
    try:
        verdict = ((strict or not _was_gone(*key, recheck))
                   and abs(psutil.Process(row["pid"]).create_time() - row["created_at"]) < 0.00001)
    except (psutil.Error, OSError) as exc:
        if strict and not isinstance(exc, psutil.NoSuchProcess):
            raise
        verdict = False
    # Dead verdicts never change and live ones expire above. Dropping the live ones here walked the whole table again
    # for every new row once it passed 4096.
    if len(_VERDICTS) > 262144:  # shortcut: bound memory at ~260k dead rows; a row sweep is the next step
        _VERDICTS.clear()
    _VERDICTS[key] = (verdict, time.monotonic())
    return verdict


def _lineage(peer):
    """OS-observed task-control provenance, never sender-selected process data."""
    import psutil
    result = [{"pid":peer.pid, "created_at":peer.created_at}]
    try:
        from .agent_runtime_registry import parent_map, parent_of
        process = psutil.Process(peer.pid)
        if abs(process.create_time()-peer.created_at) >= 0.00001:
            return result
        parents = parent_map()
        for _ in range(7):
            process = parent_of(process, parents)
            if process is None:
                break
            result.append({"pid":process.pid, "created_at":process.create_time()})
    except (psutil.Error, OSError):
        return result
    return result


def declarations(owner=None, *, include_archived=False):
    from .workshop_mailbox import application_history, read_declarations
    with application_history() as history:
        return read_declarations(history._db, include_archived=include_archived)


def canonical_path(value, cwd):
    if type(value) is not str or not value.strip() or "\0" in value or len(value.encode()) > 4096:
        raise ValueError("declare exact bounded file, folder or host paths")
    value = value.strip()
    if "://" in value:
        return value.replace("\\", "/").rstrip("/").casefold()
    # Resolve junctions/symlinks as well as dot segments; retain the actual host
    # name/drive so two unrelated workspaces never claim the same relative path.
    path = value if ntpath.isabs(value) else ntpath.join(cwd, value)
    return ntpath.normcase(ntpath.normpath(str(Path(path).resolve()))).replace("\\", "/").rstrip("/")


def overlaps(first, second):
    return sorted({a if len(a) >= len(b) else b for a in first for b in second
                   if a == b or a.startswith(b + "/") or b.startswith(a + "/")})


def founder_inbox(history, space):
    """A filtered lens of addressed notes, never a separate inbox/store."""
    rows = history._db.execute("SELECT * FROM messages WHERE conversation_id=? AND public=1 "
        "AND content LIKE 'To founder:%' ORDER BY sequence DESC LIMIT 100", (space,))
    result = []
    for row in rows:
        message = history._message(row)
        content = message["content"]
        result.append({"id":message["id"], "sequence":message["sequence"], "author":message["author"],
                       "content":content[:500], "truncated":len(content)>500, "created_at":message["created_at"]})
    return result


def reminder(*, mailbox=None):
    """Advisory Stop/commit context; never refuses or grants an operation."""
    notice = "Workshop: declare(task, paths, status, request_id); keep it current. Send findings to founder in the same mailbox."
    try:
        if mailbox is None:
            from .native_agent_mcp import _mailbox_call, _default_context
            from .library_engines import LIBRARY_ITEM_ENGINES
            budget = min(0.75, LIBRARY_ITEM_ENGINES['tool_workshop']['params']['preflight_database_ms'] / 1000)
            context = _default_context()
            if not context:
                return ""  # A human commit is not an undeclared agent session.
            page = _mailbox_call("read", {"since": 0}, context, timeout_seconds=budget)
            native = next(iter(context.values()), None)
        else:
            page, native = mailbox(), None
        if any(row.get("request_id") != "unassigned" and
               (row["session"] == page["sender_key"] or
                native is not None and row.get("native_session_id") == native)
               for row in page.get("declarations", [])):
            return ""
    except (OSError, RuntimeError, ValueError, KeyError):
        # App off or an older version is not a reason to stop routine work.
        return notice
    return notice


def declared_baboom(function):
    """Built-in turns declare through the same application-owned MCP sink."""
    from functools import wraps

    @wraps(function)
    def run(*args, **kwargs):
        owner = getattr(kwargs.get("agent_mail"), "__self__", None)
        if owner is None:
            return function(*args, **kwargs)
        utterance = kwargs.get("utterance", "")
        request = "baboom:" + sha256(utterance.encode()).hexdigest()[:24]
        with declaration_scope(owner, task="Respond to a founder BABOOM request", request_id=request):
            result = function(*args, **kwargs)
            report = result.get("response", result) if type(result) is dict else {}
            if type(report) is dict and report.get("kind") in {"finding", "proposal", "needs-approval", "decision-needed"}:
                notify_founder(owner, "BABOOM has a new " + report["kind"] + " for your review (request " + request + ").")
            return result
    return run


def declaration_scope(owner, *, task, request_id, session=None, paths=None):
    from contextlib import contextmanager
    from .model_router import redact_user_visible
    import logging

    def publish_status(body):
        try:
            owner.shared_agent_mail("declare", body)
        except Exception:
            logging.getLogger(__name__).warning("Workshop declaration unavailable; task continues. Call declare to reconcile.")

    @contextmanager
    def scope():
        line = " ".join(redact_user_visible(task).split()).encode()[:1000].decode(errors="ignore")
        body = {"task": line or "Working on a founder request",
                "paths": paths or [str(owner.universal_workspace_root)], "request_id":request_id,
                "status":"working"}
        if session:
            body["context"] = {"archhub/sessionID":session}
        publish_status(body)
        try:
            yield
        except BaseException:
            publish_status({**body, "status":"blocked"})
            raise
        else:
            publish_status({**body, "status":"done"})
    return scope()


def notify_founder(owner, text, *, context=None):
    """A metadata-only notice never copies private conversation/host content."""
    import logging
    try:
        return owner.shared_agent_mail("send", {"to":"founder", "text":text,
            **({"context":context} if context else {})})
    except Exception:
        logging.getLogger(__name__).warning("Founder notice unavailable; result remains in its source conversation.")
        return None
