"""Sync to central for any agent.

Saves and syncs the named open models. What protects the model stays: a sync still running or with an unknown result is
read, never sent a second time; a central held by someone else is reported, never forced; only what the sync borrowed
goes back; the result is read back from Revit; each sync leaves its record. Free scripts that sync stay refused.
"""
import hashlib
import json
import re
import time

from .canvas_documents import locked
from .user_paths import state_directory

# The bridge answers within 30 s whatever the script does (RevitEventHandler.WatchAsync), so:
# list_seconds: one listing read; list_total_seconds: how long a silent Revit is asked again for a model not found;
# call_seconds: one whole call (an install waits for calls; calling again reads the real end); pause_seconds: between reads.
SYNC_NODE = {"id": "revit.sync_central", "params": {
    "list_seconds": 35.0, "list_total_seconds": 120.0, "call_seconds": 600.0, "pause_seconds": 3.0}}
_OPEN_END = ("sent", "RUNNING", "UNCONFIRMED")  # outcomes a later call still has to read from Revit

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


def _names(row) -> set:
    """What he may call an open model: its title, the central file's name, or the title without his user suffix."""
    title, central, user = row[0], row[1], row[3]
    stem = re.split(r"[\\/]", central)[-1].removesuffix(".rvt")
    return {name for name in (title, stem, title.removesuffix("_" + user)) if name}


def _marker(title, central):
    """A new file for each sync sent: its record stays."""
    key = hashlib.sha256(json.dumps([title, central, time.time_ns()]).encode("utf-8")).hexdigest()
    return state_directory() / "revit-sync" / (key + ".json")


def _records():
    """(marker, record) of every sync sent from this PC."""
    for marker in (state_directory() / "revit-sync").glob("*.json"):
        try:
            record = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if type(record) is dict:
            yield marker, record


def _unfinished(record) -> bool:
    """Its end is not known yet: it is read before anything else is sent to that model."""
    return record.get("outcome") in _OPEN_END and not record.get("read")


def sync_to_central(models, comment, *, session, run, ports, clock=time.monotonic, sleep=time.sleep) -> dict:
    """run(port, code, wait=None) -> the script's result. A model whose last sync has no known end is only read; any
    other is synced now."""
    if models is not None and (type(models) is not list or not all(type(m) is str and m.strip() for m in models)):
        raise Refused("models is a list of exact model names.")
    until = clock() + SYNC_NODE["params"]["call_seconds"]
    wanted = list(dict.fromkeys(models or ()))
    unfinished = [(marker, record) for marker, record in _records() if _unfinished(record)]
    if wanted:
        sent = {model: found for model in wanted
                if (found := next((one for one in unfinished if model in one[1].get("names", ())), None))}
    else:  # calling again without a name reads what this session sent
        sent = {record["model"]: (marker, record) for marker, record in unfinished if record.get("session") == session}
    pending = [model for model in wanted if model not in sent]
    open_rows, silent = _find(pending, ports, run, clock, sleep) if pending or not (wanted or sent) else ([], [])
    unanswered = (". No answer from the Revit on " + ", ".join(silent) + ", so it may be open there") if silent else ""
    if not wanted and not sent:
        shared = [row for _port, row in open_rows if row[2] == "1"]
        if len(shared) != 1 or silent:
            raise Refused("Name the models to sync. Open workshared models: %s%s."
                          % (", ".join(sorted(row[0] for row in shared)) or "none", unanswered))
        pending = [shared[0][0]]
    chosen = []
    for model in pending:
        matches = [(port, row) for port, row in open_rows if model in _names(row)]
        if len(matches) != 1:
            if matches:
                raise Refused("%s is open more than once." % model)
            raise Refused("%s is not open in any Revit%s." % (model, " that answered" + unanswered if silent else ""))
        port, row = matches[0]
        if row[2] != "1":
            raise Refused("%s is not a workshared model with a central." % model)
        chosen.append((model, port, row))
    results = [_again(marker, record, ports, run, until, clock, sleep) for marker, record in sent.values()]
    for model, port, row in chosen:
        record = {"model": model, "names": sorted(_names(row)), "title": row[0], "central": row[1], "port": port,
                  "session": session, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        if clock() >= until:
            results.append({**record, "ok": False, "outcome": "NOT_STARTED",
                            "detail": "Not sent: this call ran out of time. Call again."})
            continue
        folder = state_directory() / "revit-sync"
        folder.mkdir(parents=True, exist_ok=True)
        with locked(folder / "claim"):  # two agents never send the same model at once
            busy = next((one for one in _records() if _unfinished(one[1]) and one[1].get("title") == row[0]
                         and one[1].get("central") == row[1]), None)
            if busy is None:
                marker = _marker(row[0], row[1])
                marker.write_text(json.dumps({**record, "outcome": "sent"}, ensure_ascii=False), encoding="utf-8")
        if busy:
            results.append(_again(*busy, ports, run, until, clock, sleep))
            continue
        code = _SYNC_ONE % {"title": json.dumps(row[0]), "key": json.dumps(_key(marker)),
                            "comment": json.dumps(str(comment or "Synced through ArchHub"))}
        try:
            outcome, detail = run(port, code)
        except Unanswered as error:
            if error.state == "not_started":
                outcome, detail = "NOT_STARTED", "Revit never ran it (%s). Call again." % error
            elif error.state == "running":
                outcome, detail = _await(run, port, _key(marker), until, clock, sleep)
            else:
                outcome, detail = "UNCONFIRMED", str(error)
        except Exception as error:  # noqa: BLE001 - no answer: it may have run; read the state, never send again
            outcome, detail = "UNCONFIRMED", str(error)
        results.append(_close(marker, record, outcome, detail, run))
    return {"ok": all(one["ok"] for one in results), "results": results}


def _key(marker) -> str:
    """Where one sync of one model leaves its outcome inside that Revit."""
    return "archhub-sync-" + marker.stem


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
                left = ("RUNNING", "Not done and not failed: Revit has not finished it. Call again to read the "
                                   "result; nothing is sent again.")
                break
            sleep(SYNC_NODE["params"]["pause_seconds"])
    return tuple(left) if left else ("UNCONFIRMED", "That Revit holds no outcome for this sync.")


def _again(marker, record, ports, run, until, clock, sleep) -> dict:
    """What became of a sync already sent. Nothing is sent to the model."""
    outcome, detail = record.get("outcome"), record.get("detail")
    if record["port"] in ports:
        outcome, detail = _await(run, record["port"], _key(marker), until, clock, sleep)
    else:
        outcome, detail = "UNCONFIRMED", "The Revit that ran it is closed, so its outcome can't be read."
    record = {name: value for name, value in record.items() if name not in ("state", "warning")}
    # Revit answered and runs no sync: an end that stays unknown is told once, and the next call may sync again.
    if outcome == "UNCONFIRMED":
        record["read"] = True
    return {**_close(marker, record, outcome, detail, run), "sent_now": False}


def _close(marker, record, outcome, detail, run) -> dict:
    """Keep the sync's record (none when nothing reached central), and add what Revit says about the model now."""
    record = {**record, "ok": outcome == "SYNCED", "outcome": outcome, "detail": detail}
    record["state"] = ({"unread": "still syncing"} if outcome == "RUNNING"
                       else _state(run, record["port"], record["title"]))
    if outcome == "SYNCED" and (record["state"].get("unsaved_changes")
                                or record["state"].get("has_all_central_changes") is False):
        record["warning"] = "The sync reported done, but the model now shows changes (see state)."
    if outcome in ("REFUSED", "LOCKED", "NOT_STARTED"):
        marker.unlink(missing_ok=True)  # nothing reached central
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
    async def revit_sync_central(ctx: Context, models: list[str] | None = None, order: str = "",
                                 comment: str = "") -> dict:
        """Save and sync the named open Revit models to central (no name needed when one workshared model is open).
        Outcome RUNNING means Revit is still syncing: it is not done; call again to read the result."""
        from .clean_revit_adapter import _call
        from .command_registry import _run_mode_scope
        from .hook_decision import _strictest, read_permissions
        from .host_brokers import EXEC_WAIT_LIMIT, broker_sessions
        from .native_agent_mcp import _caller_context
        from .native_host_tools import _allow_effect

        caller = _caller_context(ctx)
        session = next((str(value) for key, value in caller.items() if key.endswith(("sessionID", "threadId"))), "")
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
            sync_to_central, models, comment, session=session, run=run, ports=ports))
