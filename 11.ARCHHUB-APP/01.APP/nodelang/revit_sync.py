"""Sync to central, only on his order.

He orders it in his own words, in the session that asks. The command takes the exact model names and those words,
finds them in a message the host marked as typed by him, and only then saves and syncs the named open models.
Nothing else syncs: free scripts that sync stay refused.
"""
import datetime
import hashlib
import json
import re
import time

from .user_paths import state_directory

ORDER_SECONDS = 24 * 3600
# The bridge answers within 30 s whatever the script does (RevitEventHandler.WatchAsync), so:
# list_seconds: one listing read; list_total_seconds: how long a silent Revit is asked again for a model not found;
# call_seconds: one whole call (an install waits for calls; calling again reads the real end); pause_seconds: between reads.
SYNC_NODE = {"id": "revit.sync_central", "params": {
    "list_seconds": 35.0, "list_total_seconds": 120.0, "call_seconds": 600.0, "pause_seconds": 3.0}}
_OPEN_END = ("sent", "RUNNING", "UNCONFIRMED")  # outcomes a later call still has to read from Revit

_SYNC = r"(?:\bsync\w*|\bsynchroni[sz]\w*|سينك|مزامنة)"
# A negator close before the sync word. In his dialect "ما تعمل سينك" (no final ش) is an order, so only ش forms forbid.
# A negated verb ("verb") may instead be speaking of the sync not happening; every other negator always forbids.
_VERB_NOT = r"\bdon['’]?t\b|\bdo\s+not\b|متعمل\w*ش|ما\s*تعمل\w*ش"
_NOT = r"(?:" + _VERB_NOT + r"|\bnever\b|\bno\b|\bnot\b|\bwithout\b|\bstop\b|بلاش|من\s*غير|ممنوع)"
# The lookahead keeps every negator of a sentence its own match; متسينكش carries the sync word itself.
_FORBIDDEN = re.compile(r"(?P<self>(?:مت|ما\s*ت)\w*سينك\w*ش)|(?=" + _NOT + r"(?P<gap>[^.!?؟\n]{0,30}?)" + _SYNC
                        + r")" + _NOT, re.I)
# "When / if / why ... you don't": the condition or question word sits right before the negated verb.
_HANGS = re.compile(r"(?:(?<!\w)[وف]?(?:لما|لو|ليه|[إا]زاي|طول\s+ما)|\b(?:when|if|why|unless|until)\b"
                    r"(?:\s+(?:you|we|i|it|they))?)\s+$", re.I)
# "Better if you don't" is a stop order.
_WISH = re.compile(r"[أا]حسن|[أا]فضل|يا\s*ريت|\bbetter\b|\bprefer|\bwish\b", re.I)
_ALL_MODELS = re.compile(r"\ball\s+(?:(?:the|of\s+the|open|my)\s+)*models\b|كل\s+(?:ال)?(?:مو?ديل|مودل)\w*|"
                         r"جميع\s+(?:ال)?(?:مو?ديل|مودل)\w*", re.I)
# Text he pasted, or a program put beside his words, is not his order.
_WRAPPED = re.compile(r"<([A-Za-z][\w-]*)\b[^>]*>.*?</\1\s*>", re.S)
_UNCLOSED = re.compile(r"<(?:pasted_content|system-reminder|cross-session-message)\b.*", re.S)

# Returns the open models, or syncs one. No transaction; a dialog is cancelled so Revit never waits.
_LIST = """var rows = new System.Collections.Generic.List<string[]>();
foreach (Autodesk.Revit.DB.Document d in UIApp.Application.Documents) {
    if (d.IsLinked || d.IsFamilyDocument) continue;
    var central = "";
    if (d.IsWorkshared) { var p = d.GetWorksharingCentralModelPath();
        if (p != null) central = Autodesk.Revit.DB.ModelPathUtils.ConvertModelPathToUserVisiblePath(p); }
    rows.Add(new[] { d.Title, central, d.IsWorkshared && !d.IsDetached ? "1" : "0", UIApp.Application.Username,
        d.IsModified ? "1" : "0", d.IsWorkshared && d.HasAllChangesFromCentral() ? "1" : "0" });
}
result = rows;
"""

# The bridge puts the script inside a method; the last lines close it so a class can sit beside it (the only way
# to tell Revit not to wait for a locked central), then reopen a method for the bridge's own closing lines.
# What the sync borrowed goes back, as with Revit's Synchronize Now; a workset he opened as editable stays his.
_SYNC_ONE = """System.AppDomain.CurrentDomain.SetData(%(key)s, null);
var title = %(title)s;
Document doc = null;
foreach (Document d in UIApp.Application.Documents) if (!d.IsLinked && d.Title == title) doc = d;
if (doc == null || !doc.IsWorkshared || doc.IsDetached || doc.IsReadOnly || doc.IsModifiable)
    result = new[] { "REFUSED", "the model is not open, not workshared, detached, read-only or busy" };
else {
    System.EventHandler<Autodesk.Revit.UI.Events.DialogBoxShowingEventArgs> quiet = (s, e) => e.OverrideResult((int)TaskDialogResult.Cancel);
    UIApp.DialogBoxShowing += quiet;
    var stage = "local save";
    try {
        doc.Save();
        stage = "sync";
        var central = new TransactWithCentralOptions();
        central.SetLockCallback(new NoWait());
        var sync = new SynchronizeWithCentralOptions();
        sync.Comment = %(comment)s;
        sync.Compact = false;
        var back = new RelinquishOptions(false);
        back.CheckedOutElements = back.ViewWorksets = back.FamilyWorksets = back.StandardWorksets = true;
        sync.SetRelinquishOptions(back);
        doc.SynchronizeWithCentral(central, sync);
        result = new[] { "SYNCED", System.DateTime.Now.ToString("s") };
    }
    catch (Autodesk.Revit.Exceptions.CentralModelContentionException e) { result = new[] { "LOCKED", e.Message }; }
    catch (System.Exception e) { result = new[] { "FAILED", stage + ": " + e.Message }; }
    finally { UIApp.DialogBoxShowing -= quiet; }
}
System.AppDomain.CurrentDomain.SetData(%(key)s, result);
ctx.result = result;
return result;
}
sealed class NoWait : ICentralLockedCallback { public bool ShouldWaitForLockAvailability() { return false; } }
static object Rest(global::RevitMCPCore.ScriptContext ctx) {
object result = null;
"""


_READ = """result = System.AppDomain.CurrentDomain.GetData(%s) as string[];
"""


class Unanswered(RuntimeError):
    """The bridge gave no result; state is its execution_state: "running", "not_started" or unknown (None)."""

    def __init__(self, message, state=None):
        super().__init__(message)
        self.state = state


class Refused(ValueError):
    """Nothing was sent to any model."""


def _typed(row) -> str | None:
    """The words he typed, when this transcript row is a message the host marked as his; else None."""
    attached = row.get("attachment") if row.get("type") == "attachment" else None
    if attached is not None:
        if attached.get("type") != "queued_command" or attached.get("commandMode") != "prompt":
            return None
        origin, meta, content = attached.get("origin"), attached.get("isMeta"), attached.get("prompt")
    elif row.get("type") == "user":
        origin, meta = row.get("origin"), row.get("isMeta")
        content = (row.get("message") or {}).get("content")
    else:
        return None
    if (type(origin) is not dict or origin.get("kind") != "human" or meta or row.get("isSidechain")
            or row.get("entrypoint") != "claude-desktop"):  # a script-started CLI session has no typing to prove
        return None
    if type(content) is list:
        content = "\n".join(str(b.get("text") or "") for b in content if type(b) is dict and b.get("type") == "text")
    if type(content) is not str:
        return None
    return _UNCLOSED.sub(" ", _WRAPPED.sub(" ", content))


def typed_messages(path) -> list:
    """(seconds, row id, words) of every message he typed in this session, oldest first."""
    found = []
    with open(path, encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if '"human"' not in line:
                continue
            try:
                row = json.loads(line)
                words = _typed(row)
                if words:
                    at = datetime.datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00")).timestamp()
                    found.append((at, str(row.get("uuid") or row["timestamp"]), words))
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
    return found


def _negations(text: str):
    """(start, end, whether it only speaks of a sync not happening) of each negated sync in text."""
    for found in _FORBIDDEN.finditer(text):
        end = found.end() if found["self"] else re.compile(_SYNC, re.I).search(text, found.end()).end()
        verb = found["self"] or re.fullmatch(_VERB_NOT, found.group(), re.I)
        yield found.start(), end, bool(verb and _HANGS.search(text[:found.start()]) and not _WISH.search(text)
                                       and not re.search(r"[,،;؛:]", found["gap"] or ""))


def _forbids(text: str) -> bool:
    return not all(about for _start, _end, about in _negations(text))


def the_order(messages, order: str, now: float) -> tuple:
    """(message id, the message) that carries his order; refused with the reason otherwise."""
    order = str(order or "").strip()
    if not re.search(_SYNC, order, re.I):
        raise Refused("The quoted words do not name a sync. Quote the words in which he ordered it.")
    for index in range(len(messages) - 1, -1, -1):
        at, identity, words = messages[index]
        if order not in words:
            continue
        if now - at > ORDER_SECONDS:
            raise Refused("He typed those words more than 24 hours ago. A new order is needed.")
        start = words.index(order)
        head = max(words.rfind(mark, 0, start) for mark in ".!?؟\n") + 1
        sentence = words[head:start + len(order)]
        if _forbids(sentence) or any(_forbids(later) for _at, _id, later in messages[index + 1:]):
            raise Refused("His words forbid the sync.")
        for first, end, _about in _negations(sentence):  # words about a sync not happening order nothing
            sentence = sentence[:first] + " " * (end - first) + sentence[end:]
        if not re.search(_SYNC, sentence[start - head:], re.I):
            raise Refused("Those words speak of a sync that did not happen; they do not order one.")
        return identity, words
    raise Refused("Those words are not, word for word, in a message he typed in this session.")


def _names(row) -> set:
    """What he may call an open model: its title, the central file's name, or the title without his user suffix."""
    title, central, user = row[0], row[1], row[3]
    stem = re.split(r"[\\/]", central)[-1].removesuffix(".rvt")
    return {name for name in (title, stem, title.removesuffix("_" + user)) if name}


def _whole(word: str, text: str, flags=0) -> bool:
    return bool(re.search(r"(?<![\w-])" + re.escape(word) + r"(?![\w-])", text, flags))


def named(row, others, typed: str, order_message: str) -> bool:
    """He named this model: in full, by a code that only it carries, or he said all the models."""
    if _ALL_MODELS.search(order_message) or any(_whole(name, typed, re.I) for name in _names(row)):
        return True
    codes = lambda one: {part for name in _names(one) for part in re.split(r"[-_ .]+", name)
                         if len(part) > 1 and part.isupper()}
    rest = set().union(*(codes(one) for one in others if one is not row), set())
    return any(_whole(code, typed) for code in codes(row) - rest)


def _marker(session, message, title):
    key = hashlib.sha256(json.dumps([session, message, title]).encode("utf-8")).hexdigest()
    return state_directory() / "revit-sync" / (key + ".json")


def sync_to_central(models, order, comment, *, session, transcript, run, ports, now=None,
                    clock=time.monotonic, sleep=time.sleep) -> dict:
    """run(port, code, wait=None) -> the script's result. Each order syncs each model at most once; calling again
    with the same order only reads what happened."""
    if not models or type(models) is not list or not all(type(m) is str and m.strip() for m in models):
        raise Refused("Name the exact models to sync.")
    if transcript is None:
        raise Refused("This session has no transcript to read his order from.")
    messages = typed_messages(transcript)
    message, words = the_order(messages, order, time.time() if now is None else now)
    typed = "\n".join(text for _at, _id, text in messages)
    until = clock() + SYNC_NODE["params"]["call_seconds"]
    wanted = list(dict.fromkeys(models))
    sent = {model: found for model in wanted if (found := _sent(session, message, model))}
    pending = [model for model in wanted if model not in sent]
    open_rows, silent = _find(pending, ports, run, clock, sleep) if pending else ([], [])
    chosen = []
    for model in pending:
        matches = [(port, row) for port, row in open_rows if model in _names(row)]
        if len(matches) != 1:
            if matches:
                raise Refused("%s is open more than once." % model)
            raise Refused("%s is not open in any Revit%s." % (model, " that answered. No answer from the Revit on "
                          + ", ".join(silent) + ", so it may be open there" if silent else ""))
        port, row = matches[0]
        if row[2] != "1":
            raise Refused("%s is not a workshared model with a central." % model)
        if not named(row, [one for _port, one in open_rows], typed, words):
            raise Refused("He did not name %s in a message he typed here." % model)
        chosen.append((model, port, row))
    results = [_again(marker, record, run, until, clock, sleep) for marker, record in sent.values()]
    for model, port, row in chosen:
        marker = _marker(session, message, row[0])
        record = {"model": model, "names": sorted(_names(row)), "title": row[0], "central": row[1], "port": port,
                  "order": order, "session": session, "message": message}
        if clock() >= until:
            results.append({**record, "ok": False, "outcome": "NOT_STARTED",
                            "detail": "Not sent: this call ran out of time. Call again with the same order."})
            continue
        marker.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(marker, "x", encoding="utf-8") as stream:
                json.dump({**record, "outcome": "sent"}, stream, ensure_ascii=False)
        except FileExistsError:
            results.append(_again(marker, json.loads(marker.read_text(encoding="utf-8")), run, until, clock, sleep))
            continue
        code = _SYNC_ONE % {"title": json.dumps(row[0]), "key": json.dumps(_key(marker)),
                            "comment": json.dumps(str(comment or "Sync ordered by the user"))}
        try:
            outcome, detail = run(port, code)
        except Unanswered as error:
            if error.state == "not_started":
                outcome, detail = "NOT_STARTED", "Revit never ran it (%s). Call again with the same order." % error
            elif error.state == "running":
                outcome, detail = _await(run, port, _key(marker), until, clock, sleep)
            else:
                outcome, detail = "UNCONFIRMED", str(error)
        except Exception as error:  # noqa: BLE001 - no answer: it may have run; read the state, never send again
            outcome, detail = "UNCONFIRMED", str(error)
        results.append(_close(marker, record, outcome, detail, run))
    return {"ok": all(one["ok"] for one in results), "results": results}


def _key(marker) -> str:
    """Where one order's sync of one model leaves its outcome inside that Revit."""
    return "archhub-sync-" + marker.stem


def _sent(session, message, model):
    """(marker, record) of the sync this order already sent for this model; else None."""
    folder = state_directory() / "revit-sync"
    for marker in folder.glob("*.json"):
        try:
            record = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if record.get("session") == session and record.get("message") == message and model in record.get("names", ()):
            return marker, record
    return None


def _find(models, ports, run, clock, sleep):
    """([(port, row)] of the open models, the Revits that gave no answer). Listing only reads, so a silent Revit is
    asked again while a named model is still not found."""
    until = clock() + SYNC_NODE["params"]["list_total_seconds"]
    rows, waiting, silent = [], list(ports), {}
    while True:
        for port in list(waiting):
            try:
                rows += [(port, row) for row in _open(run, port)]
            except Exception as error:  # noqa: BLE001 - busy or no answer: nothing but this read goes to that Revit
                silent[port] = "port %s (%s)" % (port, error)
                continue
            waiting.remove(port)
            silent.pop(port, None)
        if (not waiting or clock() >= until
                or all(any(model in _names(row) for _port, row in rows) for model in models)):
            break
        sleep(SYNC_NODE["params"]["pause_seconds"])
    return rows, list(silent.values())


def _await(run, port, key, until, clock, sleep):
    """The outcome the sync script left, read until there is one or this call's time is up. Revit runs one script at
    a time, so a read that answers without an outcome means no sync is running."""
    left = None
    while True:
        try:
            left = run(port, _READ % json.dumps(key))
            break
        except Exception as error:  # noqa: BLE001 - a read, safe to repeat
            if "No active document" in str(error):
                break
            if clock() >= until:
                left = ("RUNNING", "Not done and not failed: Revit has not finished it. Call again with the same "
                                   "order to read the result; nothing is sent again.")
                break
            sleep(SYNC_NODE["params"]["pause_seconds"])
    return tuple(left) if left else ("UNCONFIRMED", "That Revit holds no outcome for this sync.")


def _again(marker, record, run, until, clock, sleep) -> dict:
    """What became of a sync already sent. Nothing is sent to the model."""
    outcome, detail = record.get("outcome"), record.get("detail")
    if outcome in _OPEN_END:
        outcome, detail = _await(run, record["port"], _key(marker), until, clock, sleep)
    record = {name: value for name, value in record.items() if name not in ("state", "warning")}
    return {**_close(marker, record, outcome, detail, run), "sent_now": False}


def _close(marker, record, outcome, detail, run) -> dict:
    """Keep or free the order's marker by its outcome, and add what Revit says about the model now."""
    record = {**record, "ok": outcome == "SYNCED", "outcome": outcome, "detail": detail}
    record["state"] = ({"unread": "still syncing"} if outcome == "RUNNING"
                       else _state(run, record["port"], record["title"]))
    if outcome == "SYNCED" and (record["state"].get("unsaved_changes")
                                or record["state"].get("has_all_central_changes") is False):
        record["warning"] = "The sync reported done, but the model now shows changes (see state)."
    if outcome in ("REFUSED", "LOCKED", "NOT_STARTED"):
        marker.unlink(missing_ok=True)  # nothing reached central: the same order may run once it can
    else:
        marker.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    return record


def _open(run, port) -> list:
    """The models one Revit holds; one sitting at Home has none."""
    try:
        return run(port, _LIST, SYNC_NODE["params"]["list_seconds"])
    except RuntimeError as error:
        if "No active document" not in str(error):
            raise
        return []


def _state(run, port, title):
    """What Revit says about the model now."""
    try:
        for row in run(port, _LIST):
            if row[0] == title:
                return {"unsaved_changes": row[4] == "1", "has_all_central_changes": row[5] == "1", "central": row[1]}
    except Exception as error:  # noqa: BLE001 - reported, never a reason to send again
        return {"unread": str(error)}
    return {"unread": "the model is no longer open"}


def register(server) -> None:
    from functools import partial

    import anyio
    from mcp.server.fastmcp import Context

    @server.tool(name="revit_sync_central")
    async def revit_sync_central(models: list[str], order: str, ctx: Context, comment: str = "") -> dict:
        """Save and sync the named open Revit models to central, only when the user ordered it in this session.
        models = exact model names; order = the user's own words that ordered it, copied word for word.
        Outcome RUNNING is not done: call again with the same order to read the result; nothing is sent twice."""
        from .agent_status import transcript_path
        from .clean_revit_adapter import _call
        from .command_registry import _run_mode_scope
        from .hook_decision import _strictest, read_permissions
        from .host_brokers import EXEC_WAIT_LIMIT, broker_sessions
        from .native_agent_mcp import _caller_context
        from .native_host_tools import _allow_effect

        caller = _caller_context(ctx)
        session = caller.get("claude/sessionID")
        if not session:
            raise Refused(
                "Only a Claude desktop session can prove he typed the order. Other agents need their app to mark, in "
                "the session log, which messages the person typed (as Claude's origin.kind = human does); Codex, "
                "Gemini, OpenCode and the rest give no such mark that ArchHub reads today.")
        permissions = read_permissions()
        scope = _run_mode_scope("revit_sync_central", {"models": models}, ctx)
        if ("Plan only" in (permissions["runMode"], scope and scope[1]["mode"])
                or _strictest(permissions, {"revit_sync_central", "revit"}) == "Off"):
            raise Refused("Sync is switched off: Plan only, or the tool is Off in Settings.")
        _allow_effect("revit")

        def run(port, code, wait=None):
            answer = _call(port, "/exec", {"code": code, "transaction_name": "ArchHub sync", "transaction": False},
                           timeout=wait or EXEC_WAIT_LIMIT, ordered_sync=True)
            if answer.get("status") != "ok":
                raise Unanswered(str(answer.get("error") or answer.get("message") or "Revit did not run it"),
                                 answer.get("execution_state"))
            return answer["result"]

        ports = [row["port"] for row in broker_sessions("revit", include_document=False)]
        # in a thread: a sync takes minutes, and the connector must keep answering its other calls meanwhile
        return await anyio.to_thread.run_sync(partial(
            sync_to_central, models, order, comment, session=session,
            transcript=transcript_path("claude", session), run=run, ports=ports))
