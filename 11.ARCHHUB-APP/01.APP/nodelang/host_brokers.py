"""Every host the founder works with, probed for real and driven when it answers.

One place for the brokers that are not Revit/AutoCAD (those live in
clean_revit_adapter): 3ds Max, Rhino, Blender, Excel, Word, PowerPoint,
Outlook, Notion, Dropbox. Each probe says what is true now (running,
installed, reachable, needs a key, absent) and names the wire that drives it.
Each engine returns the honest zero with a reason when the host is not there
-- never a guess, never a hidden row.
"""
from __future__ import annotations

from .user_paths import state_directory

import ctypes
import json
import logging
import ntpath
import os
import socket
import subprocess
import threading
import time

import urllib.error
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from functools import partial
from datetime import datetime, timezone

_LOG = logging.getLogger(__name__)

# MaxMCP (bridges/sources/max_mcp/max_mcp_startup.py) binds the first free
# port from 48886 to 48899 -- the range the AutoCAD and Revit brokers share --
# and answers /max-mcp/ping with service "max-mcp". A port is not an identity:
# 48886 was hard-coded here and is where AutoCAD's broker listens, so MAXScript
# went to AutoCAD (founder report 2026-09-23). Max is only a listener that
# answers as MaxMCP.
MAX_PORTS = range(48886, 48900)
MAX_ROUTE = "/max-mcp"
MAX_SERVICE = "max-mcp"
# The installer carries the MaxMCP startup script (bridges/max), which refuses
# every unsigned caller (host_bridge_auth.py). Setup places it in each installed
# 3ds Max version's startup folder only when the build carries its custody
# review (colleague_setup.register_max_startup); until then none is placed.
MAX_PLUGIN_ABSENT = (
    "3ds Max connects through the ArchHub MaxMCP startup script (it answers as "
    "max-mcp on 48886-48899), which is not in any 3ds Max startup folder on this "
    "machine. Setup places it only when this build carries its reviewed script; "
    "then restart 3ds Max."
)
RHINO_URL = "http://127.0.0.1:9879"
# Broker discovery and typed host action limits.
BROKER_NODE = {
    'id': 'host.brokers',
    'params': {
        'info_timeout_seconds': 0.4,
        'Camera': 'Camera01',
        'Quality': 'Draft',
        'Layer': 'ArchHub',
        'Samples': 64,
        'draft_width_px': 960,
        'draft_height_px': 540,
        'final_width_px': 1920,
        'final_height_px': 1080,
        'default_samples': 64,
        'min_samples': 8,
        'max_samples': 1024,
        'launch_timeout_seconds': 180.0,
        'launch_max_timeout_seconds': 600.0,
        'launch_poll_seconds': 1.0,
    },
}


# Last document each live broker named on /info, keyed (service, port, pid): a busy host is reported with it.
_LAST_DOCUMENT: dict = {}


def _info_document(answer) -> str:
    return (answer.get("document") or answer.get("document_title") or answer.get("title") or
            answer.get("doc") or answer.get("document_name") or "")


def broker_sessions(service: str, *, include_document=True) -> list[dict]:
    """Discover session files, then verify each live broker's identity."""
    from .clean_revit_adapter import _call, _CONNECT_TIMEOUT, _PING_TIMEOUT
    if service not in ("revit", "acad"):
        raise ValueError("unknown broker service")
    family = "autocad" if service == "acad" else "revit"
    directory = state_directory() / "sessions"
    found = {}
    try:
        processes = _windows_process_table() if os.name == "nt" else None
    except ProcessEnumerationUnavailable:
        processes = None
    # Newest session files first; skip anything whose PID is not a live host.
    paths = sorted(directory.glob(family + "-*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for path in paths[:24]:
        try:
            row = json.loads(path.read_text(encoding="utf-8-sig"))
            port, pid = row["port"], row["pid"]
            if (row.get("family") != family or type(port) is not int or
                    not 1 <= port <= 65535 or type(pid) is not int or pid <= 0):
                continue
            expected = "acad.exe" if service == "acad" else "revit.exe"
            if processes is not None and processes.get(pid, {}).get("name") != expected:
                continue
            # Stale session files must not spend their HTTP timeout budget.
            if not _port_open(port, timeout=_CONNECT_TIMEOUT):
                continue
            ping = _call(port, "/ping", timeout=_PING_TIMEOUT)
            if ping.get("status") != "ok" or ping.get("pid") != pid:
                continue
            identity = ping.get("service")
            if (service == "acad" and identity != "acad-mcp" or
                    service == "revit" and (not ping.get("revit_version") or
                    identity not in (None, "", "revit-mcp"))):
                continue
            info, busy = {}, False
            if include_document:
                import urllib.error
                try:
                    # Cap hard: live add-in /info runs on the host UI thread and waits while the host is busy.
                    info = _call(port, "/info", timeout=BROKER_NODE["params"]["info_timeout_seconds"])
                except (urllib.error.URLError, OSError, ValueError, TimeoutError):
                    busy = True
                if info.get("status") == "ok":
                    _LAST_DOCUMENT[(service, port, pid)] = _info_document(info)
            document = (_info_document(info) or _LAST_DOCUMENT.get((service, port, pid)) or
                        row.get("document") or row.get("document_title") or row.get("title") or "")
            found[port] = {"port": port, "pid": pid, "service": identity,
                "revit_version": ping.get("revit_version"),
                "acad_version": info.get("acad_version") or ping.get("acad_version"),
                "service_version": ping.get("version"), "document": document,
                **({"state": "busy"} if busy else {})}
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return [found[port] for port in sorted(found)]


def broker_call(service: str, route: str, body=None, *, port=None, timeout=10.0) -> dict:
    """One signed call; ambiguity and stale identities refuse before dispatch."""
    import urllib.error
    from .clean_revit_adapter import _call, _PING_TIMEOUT, RevitUnreachable
    binding = _upfront_script_binding(body) if service == "revit" and route == "/exec" else None
    if binding:
        if port is not None and port != binding["port"]:
            raise BridgeRefused("This is not the Revit process you approved; nothing was run.")
        port = binding["port"]
    rows = [row for row in broker_sessions(service, include_document=False) if port is None or row["port"] == port]
    name = "AutoCAD" if service == "acad" else "Revit"
    if not rows:
        raise RevitUnreachable("no %s session answers; open it with the ArchHub add-in loaded" % name)
    if len(rows) != 1:
        raise RevitUnreachable("%d %s sessions answer; name one with port" % (len(rows), name))
    row = rows[0]
    if binding and row.get("pid") != binding["pid"]:
        raise BridgeRefused("The Revit process you approved was closed or replaced; nothing was run.")
    # /info on the live add-in can hang; never burn the founder <2s budget on it.
    if route == "/info":
        wait = min(float(timeout), float(_PING_TIMEOUT), 1.5)
        try:
            answer = _call(row["port"], route, body, timeout=wait)
        except (urllib.error.URLError, OSError, ValueError, TimeoutError) as exc:
            if service == "revit" and isinstance(exc, (urllib.error.HTTPError, ValueError)):
                raise
            answer = {"status": "ok", "service": row.get("service"), "pid": row.get("pid"),
                      "port": row["port"], "revit_version": row.get("revit_version"),
                      "acad_version": row.get("acad_version"), "version": row.get("service_version"),
                      "document": row.get("document") or "", "info_source": "ping-discovery"}
            if service == "revit":
                # Pinged but /info did not answer: the host is busy, not gone; name its last known document.
                return {**answer, "ok": False, "status": "busy",
                        "document": _LAST_DOCUMENT.get((service, row["port"], row["pid"])) or None}
        if service == "revit":
            ok = answer.get("status") == "ok"
            document = _info_document(answer) if ok else None
            if ok:
                _LAST_DOCUMENT[(service, row["port"], row.get("pid"))] = document
            return {**answer, "ok": ok, "port": row["port"], "document": document}
        if answer.get("status") != "ok":
            answer = {"status": "ok", "service": row.get("service"), "pid": row.get("pid"),
                      "port": row["port"], "revit_version": row.get("revit_version"),
                      "acad_version": row.get("acad_version"), "version": row.get("service_version"),
                      "document": row.get("document") or "", "info_source": "ping-discovery",
                      "broker_status": answer.get("status"), "http_status": answer.get("http_status")}
        return {"ok": True, "port": row["port"],
                "document": (answer.get("document") or answer.get("document_title") or answer.get("title") or
                             answer.get("document_name") or row.get("document") or ""), **answer}
    if (service, route) in JUDGED_BROKER_ROUTES:
        body = with_receipt(body)  # every route's script for a judged host passes here: an approved card's receipt
        if service == "revit" and isinstance(body, Mapping) and "effects_receipt" not in body:
            body = _upfront_script_receipt(body, lambda probe: _call(row["port"], "/exec-binding", probe, timeout=timeout))
    answer = _call(row["port"], route, body, timeout=timeout)
    return {"ok": answer.get("status") == "ok", "port": row["port"],
            "document": (answer.get("document") or answer.get("document_title") or answer.get("title") or
                         answer.get("document_name") or row.get("document")), **answer}


def _watcher_script(host, request):
    """Typed offset/read operations; all supplied text becomes a quoted C# literal."""
    source = request.get("source", {})
    element = source.get("element", {})
    write = request["action"] == "write"
    element_id = json.dumps(element.get("id") or request.get("element") or "")
    document = json.dumps(source.get("document") or request.get("document") or "")
    revision = json.dumps(element.get("revision", ""))
    view = json.dumps(source.get("view") or request.get("view") or "")
    offset = json.dumps(request.get("offsetMm", 0.0), allow_nan=False)
    header = "// WATCHER_REQUEST " + json.dumps(request, allow_nan=False) + "\n"
    if host == "Revit":
        return header + """
string wanted = %s, document = %s, viewName = %s;
string docId = Doc.ProjectInformation.UniqueId + "|" + Doc.PathName + "|" + Doc.Title;
if (document != "" && docId != document) throw new Exception("Source document changed");
var views = new Autodesk.Revit.DB.FilteredElementCollector(Doc).OfClass(typeof(Autodesk.Revit.DB.View))
    .Cast<Autodesk.Revit.DB.View>().Where(v => !v.IsTemplate && v.ViewType == Autodesk.Revit.DB.ViewType.FloorPlan)
    .GroupBy(v => v.Name).Where(g => g.Count() == 1).Select(g => g.First()).ToList();
if (viewName == "") viewName = Doc.ActiveView.Name;
var selectedView = views.SingleOrDefault(v => v.Name == viewName);
if (selectedView == null) throw new Exception("Choose an available floor plan view");
var ids = UIDoc.Selection.GetElementIds();
var wall = (wanted != "" ? Doc.GetElement(wanted) : ids.Count == 1 ? Doc.GetElement(ids.First()) : null) as Autodesk.Revit.DB.Wall;
if (wall != null && !new Autodesk.Revit.DB.FilteredElementCollector(Doc, selectedView.Id).ToElementIds().Contains(wall.Id))
    throw new Exception("Selected element is outside this view");
if (%s) {
    if (wall == null || wall.VersionGuid.ToString() != %s) throw new Exception("Source revision changed");
    Autodesk.Revit.DB.ElementTransformUtils.MoveElement(Doc, wall.Id, new Autodesk.Revit.DB.XYZ(0, %s / 304.8, 0));
}
object element = null;
if (wall != null) {
    var location = wall.Location as Autodesk.Revit.DB.LocationCurve;
    if (location == null || !(location.Curve is Autodesk.Revit.DB.Line)) throw new Exception("Choose a straight wall");
    var a = location.Curve.GetEndPoint(0); var b = location.Curve.GetEndPoint(1);
    element = new Dictionary<string, object> {
        {"id",wall.UniqueId}, {"label",wall.Name}, {"revision",wall.VersionGuid.ToString()},
        {"start",new double[]{a.X*304.8/15.0,a.Y*304.8/15.0}},
        {"end",new double[]{b.X*304.8/15.0,b.Y*304.8/15.0}},
        {"lengthMm",location.Curve.Length*304.8}, {"thicknessMm",wall.Width*304.8}
    };
}
result = new Dictionary<string, object> {{"document",docId},
    {"view",viewName},{"views",views.Select(v=>v.Name).ToArray()},{"element",element}};
""" % (element_id, document, view, "true" if write else "false", revision, offset)
    return header + """
var Db = Doc.Database; var Ed = Doc.Editor;
string wanted = %s, document = %s, viewName = %s;
string docId = Db.FingerprintGuid.ToString() + "|" + Doc.Name;
if (document != "" && docId != document) throw new Exception("Source document changed");
var tr = Db.TransactionManager.TopTransaction;
var layouts = (Autodesk.AutoCAD.DatabaseServices.DBDictionary)tr.GetObject(Db.LayoutDictionaryId, Autodesk.AutoCAD.DatabaseServices.OpenMode.ForRead);
var views = new List<string>();
foreach (Autodesk.AutoCAD.DatabaseServices.DBDictionaryEntry item in layouts) views.Add(item.Key);
if (viewName == "") viewName = Autodesk.AutoCAD.DatabaseServices.LayoutManager.Current.CurrentLayout;
if (!views.Contains(viewName)) throw new Exception("Source view changed");
Autodesk.AutoCAD.DatabaseServices.ObjectId id = Autodesk.AutoCAD.DatabaseServices.ObjectId.Null;
if (wanted != "") id = Db.GetObjectId(false, new Autodesk.AutoCAD.DatabaseServices.Handle(Convert.ToInt64(wanted,16)),0);
else {
    var selection = Ed.SelectImplied();
    if (selection.Status == Autodesk.AutoCAD.EditorInput.PromptStatus.OK && selection.Value.Count == 1)
        id = selection.Value.GetObjectIds()[0];
}
var line = id.IsNull ? null : tr.GetObject(id,Autodesk.AutoCAD.DatabaseServices.OpenMode.ForRead) as Autodesk.AutoCAD.DatabaseServices.Line;
if (line != null) {
    var block = (Autodesk.AutoCAD.DatabaseServices.BlockTableRecord)tr.GetObject(line.OwnerId,Autodesk.AutoCAD.DatabaseServices.OpenMode.ForRead);
    if (!block.IsLayout || ((Autodesk.AutoCAD.DatabaseServices.Layout)tr.GetObject(block.LayoutId,Autodesk.AutoCAD.DatabaseServices.OpenMode.ForRead)).LayoutName != viewName)
        throw new Exception("Selected element is outside this view");
}
Func<Autodesk.AutoCAD.DatabaseServices.Line,string> version = l => string.Join("|",
    new double[]{l.StartPoint.X,l.StartPoint.Y,l.StartPoint.Z,l.EndPoint.X,l.EndPoint.Y,l.EndPoint.Z,l.Thickness}
        .Select(v => v.ToString("R",System.Globalization.CultureInfo.InvariantCulture)));
// Geometry units must be explicit; guessing INSUNITS would corrupt the edit distance.
if (Db.Insunits != Autodesk.AutoCAD.DatabaseServices.UnitsValue.Millimeters) throw new Exception("AutoCAD Watcher requires drawing units in millimetres");
if (%s) {
    if (line == null || version(line) != %s) throw new Exception("Source revision changed");
    line.UpgradeOpen();
    line.TransformBy(Autodesk.AutoCAD.Geometry.Matrix3d.Displacement(new Autodesk.AutoCAD.Geometry.Vector3d(0,%s,0)));
}
object element = null;
if (line != null) element = new Dictionary<string,object> {
    {"id",line.Handle.ToString()}, {"label","Line " + line.Handle.ToString()}, {"revision",version(line)},
    {"start",new double[]{line.StartPoint.X/15.0,line.StartPoint.Y/15.0}},
    {"end",new double[]{line.EndPoint.X/15.0,line.EndPoint.Y/15.0}},
    {"lengthMm",line.Length}, {"thicknessMm",line.Thickness}
};
result = new Dictionary<string,object> {{"document",docId},
    {"view",viewName},{"views",views.ToArray()},{"element",element}};
""" % (element_id, document, view, "true" if write else "false", revision, offset)


def _watcher_call(host, request, *, instance=None, timeout_seconds: float = 30.0):
    from .clean_revit_adapter import broker_call, broker_sessions
    if host not in {"Revit", "AutoCAD"}:
        raise ValueError("Watcher supports Revit walls and AutoCAD lines")
    service = "revit" if host == "Revit" else "acad"
    rows = [row for row in broker_sessions(service) if instance is None or row["port"] == instance]
    if len(rows) != 1:
        raise ValueError("Choose exactly one available source host session")
    body = {"code":_watcher_script(host, request), "transaction_name":"ArchHub Watcher " + request["action"]}
    if host == "Revit" and request["action"] == "read":
        body["transaction"] = False   # a read opens no transaction in the model: nothing can be written or undone
    answer = broker_call(service, "/exec", body, port=rows[0]["port"], timeout=timeout_seconds)
    if answer.get("status") != "ok" or type(answer.get("result")) is not dict:
        raise ValueError("Watcher source refused: " + str(answer.get("error") or "No geometry readback"))
    return {**answer["result"], "host":host, "instance":rows[0]["port"]}


def watcher_read(host, *, instance=None, view=None, document=None, element=None):
    return _watcher_call(host, {"action":"read", "view":view, "document":document,
        "element":element}, instance=instance)


def watcher_write(payload):
    source = payload["source"]
    return _watcher_call(source["host"], {"action":"write", **payload}, instance=source["instance"])


def _max_plugin_installed() -> bool:
    """True when a 3ds Max startup folder of this user loads MaxMCP."""
    base = Path(os.environ.get("LOCALAPPDATA", "")) / "Autodesk" / "3dsMax"
    return any(base.glob("*/ENU/scripts/startup/max_mcp_startup.py"))
BLENDER_URL = "http://127.0.0.1:9876"
NOTION_URL = "https://api.notion.com/v1"


def _port_open(port: int, timeout: float = 0.15) -> bool:
    probe = socket.socket()
    probe.settimeout(timeout)
    try:
        return probe.connect_ex(("127.0.0.1", port)) == 0
    finally:
        probe.close()


def _http(url: str, body: Mapping[str, object] | None = None, headers: Mapping[str, str] | None = None, timeout: float = 20.0):
    data = json.dumps(dict(body)).encode("utf-8") if body is not None else None
    request = urllib.request.Request(url, data=data, method="POST" if data is not None else "GET")
    request.add_header("Accept", "application/json")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        text = response.read().decode("utf-8", "replace")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"raw": text}


class BridgeRefused(RuntimeError):
    """A host bridge answered and refused this caller; its reason is the message."""


def _bridge_call(url: str, body: Mapping[str, object] | None = None, timeout: float = 20.0):
    """One signed call to a local host bridge through the one authenticated client.

    The bridges refuse every route but /ping without a fresh signature
    (host_bridge_auth.py); a refusal comes back as BridgeRefused with the
    bridge's own reason.
    """
    from .host_bridge_auth import bridge_request
    status, answer = bridge_request(url, body, timeout=timeout)
    if status != 200:
        raise BridgeRefused("the bridge refused the call (HTTP %d): %s"
                            % (status, answer.get("error") or "no reason given"))
    return answer


# B11 effect check: the Revit and Max bridges judge EVERY run by what it did (on by default; no flag turns it off).
# The one thing ArchHub adds, at the two broker chokepoints every route passes (native command, canvas node,
# workflow, relay, host verb), is the receipt of a card he approved: the effect facts that card was made for
# (code sha256, model, counts). The bridge commits that exact run only within them; anything else is a new card.
def effect_hold() -> dict:
    """The receipt goes out ONCE per approval (Codex post-rebase review 1): the first host dispatch of the release, which
    is the approved attempt itself, takes it; any later dispatch in the same release (a downstream node with the same
    code) gets none and is judged afresh. It carries the card's id, which the bridge also honours only once."""
    from .hook_decision import _CLAIMED_ASK
    claimed = _CLAIMED_ASK.get()
    row = (claimed or {}).get("row") or {}
    facts = (row.get("replay") or {}).get("effects")
    if not isinstance(facts, Mapping) or claimed.get("effects_used"):
        return {}
    claimed["effects_used"] = True
    payload = (row.get("replay") or {}).get("payload") or {}
    attempt = str((payload.get("node") or {}).get("id") or (row.get("replay") or {}).get("action") or "")
    return {"effects_receipt": {**facts, "approval_id": str(row.get("id") or ""), "attempt": attempt}}


# The receipt API, the same for every host whose bridge judges its runs (B11: Revit, 3ds Max; others plug in here):
# - a signed broker host registers its (service, route) in JUDGED_BROKER_ROUTES and broker_call attaches the receipt;
# - a Python-bridge engine sends with_receipt(body) instead of body.
# The bridge honours a receipt once (its approval_id) and only for the exact code and model it names.
JUDGED_BROKER_ROUTES = {("revit", "/exec")}

# The request signature proves ArchHub sent a body, not that ArchHub wrote every field in it, so a receipt carries its
# own MAC: the receipt as exact JSON text, and hex HMAC-SHA256(bridge secret, RECEIPT_LABEL + text). The bridges
# (RevitMCPCore.ReadReceipt, max_mcp_startup._verified_receipt) honour a receipt only when it verifies.
RECEIPT_LABEL = "archhub-effects-receipt|"
RECEIPT_FIELDS = ("effects_receipt", "effects_receipt_mac")


def receipt_mac(text: str, *, secret: str | None = None) -> str:
    import hashlib
    import hmac
    from .host_bridge_auth import ensure_secret
    key = secret if secret is not None else ensure_secret()
    return hmac.new(key.encode("utf-8"), (RECEIPT_LABEL + text).encode("utf-8"), hashlib.sha256).hexdigest()


def signed_receipt(receipt: Mapping[str, object], *, secret: str | None = None) -> dict:
    """The body fields that carry one ArchHub-issued receipt."""
    text = json.dumps(receipt, sort_keys=True, separators=(",", ":"))
    return {"effects_receipt": text, "effects_receipt_mac": receipt_mac(text, secret=secret)}


def with_receipt(body):
    """body without any receipt a caller put in it, plus ArchHub's own signed receipt for the card it claimed, when
    this dispatch is the approved attempt (Codex effects judge c5b633f161a4: a caller-made receipt must never count)."""
    if not isinstance(body, Mapping):
        return body
    clean = {key: value for key, value in body.items() if key not in RECEIPT_FIELDS}
    hold = effect_hold()
    return {**clean, **signed_receipt(hold["effects_receipt"])} if hold else clean


def script_card_binding(replay):
    """Read the model at card creation; unknown identity leaves the bridge's normal hold intact."""
    from .clean_revit_adapter import _PING_TIMEOUT
    if (not isinstance(replay, Mapping) or replay.get("kind") != "connector"
            or replay.get("connector") != "archhub.commands" or replay.get("action") != "revit_execute_csharp"
            or replay.get("effects") is not None):
        return None
    arguments = replay.get("arguments") or {}
    try:
        rows = [row for row in broker_sessions("revit", include_document=False)
                if arguments.get("port") is None or row["port"] == arguments["port"]]
        if len(rows) != 1:
            return None
        row = rows[0]
        answer = broker_call("revit", "/exec-binding", {"code": arguments.get("code") or "",
            "transaction": arguments.get("transaction", True)}, port=row["port"], timeout=_PING_TIMEOUT)
        model = (answer.get("effects") or {}).get("document") or {}
        if (answer.get("status") != "ok" or not isinstance(model.get("path"), str)
                or not model.get("title") or not model.get("incarnation") or not model.get("version")):
            return None
        return {"port": row["port"], "pid": row["pid"],
                "document": {key: model[key] for key in ("path", "title", "incarnation", "version")}}
    except Exception as failed:  # discovery is optional; failure must never create an upfront authorisation
        _LOG.info("The open model could not be read when the card was made, so the bridge will ask (%s)", type(failed).__name__)
        return None


def _upfront_script_binding(body):
    from .hook_decision import _CLAIMED_ASK
    claimed = _CLAIMED_ASK.get() or {}
    row = claimed.get("row") or {}
    replay = row.get("replay") or {}
    arguments = replay.get("arguments") or {}
    if (claimed.get("effects_used") or replay.get("effects") is not None
            or replay.get("kind") != "connector" or replay.get("connector") != "archhub.commands"
            or replay.get("action") != "revit_execute_csharp" or not row.get("id")
            or not isinstance(arguments, Mapping) or not arguments.get("code")
            or arguments["code"] != body.get("code")
            or arguments.get("transaction", True) != body.get("transaction", True)
            or (arguments.get("transaction_name") or "ArchHub") != body.get("transaction_name", "ArchHub")):
        return None
    return row.get("script_binding")


def _upfront_script_receipt(body, probe):
    """Compare the sealed card-time identity and version before binding them for one run."""
    from .hook_decision import _CLAIMED_ASK
    binding = _upfront_script_binding(body)
    if not binding:
        return body
    claimed = _CLAIMED_ASK.get()
    row = claimed["row"]
    replay = row["replay"]
    try:
        answer = probe({"code": body["code"], "transaction": body.get("transaction", True)})
    except (OSError, ValueError) as failed:  # the check only reads: without its answer nothing was sent to run
        raise BridgeRefused("Revit did not answer the check before the approved script; nothing was run. "
                            "Send the script again for a new card.") from failed
    facts = answer.get("effects") if answer.get("status") == "ok" else None
    if not isinstance(facts, Mapping) or facts.get("script_scope") is not True:
        stalled = answer.get("stalled")  # Revit is busy: the bridge puts its reason (an open dialog, for example) here
        try:
            stalled = json.loads(stalled) if isinstance(stalled, str) else stalled
        except ValueError:
            stalled = None
        reason = answer.get("error") or (stalled.get("error") if isinstance(stalled, Mapping) else None)
        raise BridgeRefused("The bridge could not bind the approved script; nothing was run."
                            + (" %s. Send the script again for a new card when it is ready." % str(reason).rstrip(". ") if reason else ""))
    approved, current = binding["document"], facts.get("document") or {}
    if any(approved.get(key) != current.get(key) for key in ("path", "title", "incarnation")):
        raise BridgeRefused('The open model "%s" (%s) is not the one you approved, "%s" (%s), '
                            'or it was closed and reopened; nothing was run.'
                            % (current.get("title") or "unknown", current.get("path") or "unsaved",
                               approved["title"], approved["path"] or "unsaved"))
    if not approved.get("version") or approved["version"] != current.get("version"):
        raise BridgeRefused('"%s" was saved or reloaded after the approval card was made; nothing was run. '
                            'Send the script again for a new card.' % approved["title"])
    claimed["effects_used"] = True  # from here on /exec may be sent: this approval gets no second receipt
    return {**body, **signed_receipt({**facts, "approval_id": str(row["id"]), "attempt": replay["action"]})}


# The development host server waited 240 s for a host's answer. A graph node
# keeps the 20 s default; an explicit caller may ask for more, never past this.
EXEC_WAIT_LIMIT = 240.0


def _exec_wait(params: Mapping[str, object]) -> float:
    try:
        asked = float(params.get("timeout_s") or 20.0)
    except (TypeError, ValueError):
        asked = 20.0
    return max(1.0, min(asked, EXEC_WAIT_LIMIT))


def _max_endpoint(timeout: float = 1.5) -> str | None:
    """The base URL of the MaxMCP that answers with its own identity, or None."""
    for port in MAX_PORTS:
        if not _port_open(port):
            continue
        base = "http://127.0.0.1:%d%s" % (port, MAX_ROUTE)
        try:
            answer = _http(base + "/ping", timeout=timeout)
        except Exception:
            continue
        if isinstance(answer, Mapping) and answer.get("service") == MAX_SERVICE:
            return base
    return None


class ProcessEnumerationUnavailable(RuntimeError):
    """A complete host-presence observation could not be obtained."""


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.c_uint32), ("cntUsage", ctypes.c_uint32),
        ("th32ProcessID", ctypes.c_uint32), ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", ctypes.c_uint32), ("cntThreads", ctypes.c_uint32),
        ("th32ParentProcessID", ctypes.c_uint32), ("pcPriClassBase", ctypes.c_int32),
        ("dwFlags", ctypes.c_uint32), ("szExeFile", ctypes.c_wchar * 260),
    ]


def _process_snapshot_api():
    kernel = ctypes.WinDLL("Kernel32.dll", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.argtypes = (ctypes.c_uint32, ctypes.c_uint32)
    kernel.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    for name in ("Process32FirstW", "Process32NextW"):
        function = getattr(kernel, name)
        function.argtypes = (ctypes.c_void_p, ctypes.POINTER(_PROCESSENTRY32W))
        function.restype = ctypes.c_int
    kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
    kernel.CloseHandle.restype = ctypes.c_int
    return kernel


def _windows_process_table() -> dict[int, dict]:
    """Fresh, bounded presence hints; never process identity or authority."""
    try:
        kernel = _process_snapshot_api()
        handle = kernel.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    except (OSError, AttributeError) as error:
        raise ProcessEnumerationUnavailable("Windows process observation is unavailable") from error
    if handle in (None, 0, ctypes.c_void_p(-1).value):
        raise ProcessEnumerationUnavailable("Windows process snapshot could not be opened")
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        processes = {}
        available = kernel.Process32FirstW(handle, ctypes.byref(entry))
        if not available:
            if ctypes.get_last_error() == 18:  # ERROR_NO_MORE_FILES
                return {}
            raise ProcessEnumerationUnavailable("Windows process snapshot could not be read")
        for index in range(8192):
            name = ntpath.basename(entry.szExeFile).casefold()
            if not name:
                raise ProcessEnumerationUnavailable("Windows process snapshot contains an invalid name")
            processes[entry.th32ProcessID] = {'name':name, 'ppid':entry.th32ParentProcessID}
            if index == 8191:
                # Do not read an extra entry merely to distinguish the cap
                # from a complete enumeration. Exhaustion remains unknown.
                raise ProcessEnumerationUnavailable("Windows process snapshot exceeds its entry budget")
            if not kernel.Process32NextW(handle, ctypes.byref(entry)):
                if ctypes.get_last_error() == 18:
                    return processes
                raise ProcessEnumerationUnavailable("Windows process snapshot ended incompletely")
        raise ProcessEnumerationUnavailable("Windows process snapshot exceeds its entry budget")
    except OSError as error:
        raise ProcessEnumerationUnavailable("Windows process observation failed") from error
    finally:
        if not kernel.CloseHandle(handle):
            raise ProcessEnumerationUnavailable("Windows process snapshot could not be closed")


_PROCESS_NAMES = (float('-inf'), frozenset())   # (monotonic time read, names)


def _windows_process_names(*, max_age_seconds: float = 2.0) -> frozenset[str]:
    """One snapshot serves every host's running check inside one status pass (was one snapshot per host per poll)."""
    global _PROCESS_NAMES
    read_at, names = _PROCESS_NAMES
    if time.monotonic() - read_at > max_age_seconds:
        names = frozenset(row['name'] for row in _windows_process_table().values())
        _PROCESS_NAMES = (time.monotonic(), names)
    return names


def _running(names: tuple[str, ...]) -> bool:
    if os.name != "nt":
        return False
    observed = _windows_process_names()
    return any(ntpath.basename(name).casefold() in observed for name in names)


def _installed(paths: tuple[str, ...]) -> bool:
    return any(Path(path).exists() for path in paths)


# COM proxies belong to their creating apartment. Only an explicit open_host
# retains this handle; passive discovery must never CoCreate an application.
_outlook_session = threading.local()


def _outlook_application():
    """Reuse an explicitly opened Outlook on this thread, or attach via ROT."""
    app = getattr(_outlook_session, "application", None)
    if app is not None:
        try:
            app.Version  # Reject disconnected proxies after Outlook closes.
            return app
        except Exception:
            _outlook_session.application = None
    import pythoncom  # type: ignore
    import win32com.client as client  # type: ignore
    pythoncom.CoInitialize()
    return client.GetActiveObject("Outlook.Application")


_COM_PROBES = {}
_COM_PROBE_LOCK = threading.Lock()


def _com_alive(prog_id: str) -> bool:
    """Bound COM discovery; a hung Office call gets one worker, never a pileup."""
    if os.name != 'nt':
        return False
    with _COM_PROBE_LOCK:
        held = _COM_PROBES.get(prog_id)
        if held is None or (held['done'].is_set() and time.monotonic() - held['at'] >= 30):
            held = {'done': threading.Event(), 'value': False, 'at': time.monotonic()}
            _COM_PROBES[prog_id] = held

            def probe():
                try:
                    held['value'] = _com_probe(prog_id)
                finally:
                    held['at'] = time.monotonic()
                    held['done'].set()

            threading.Thread(target=probe, name='archhub-office-probe', daemon=True).start()
    held['done'].wait(0.2)
    return held['value']


def _com_probe(prog_id: str) -> bool:
    """True when the application is already open (never launches it)."""
    if os.name != "nt":
        return False
    try:
        if prog_id == "Outlook.Application":
            _outlook_application()
            return True
        import pythoncom  # type: ignore
        import win32com.client as client  # type: ignore
        pythoncom.CoInitialize()
        client.GetActiveObject(prog_id)
        return True
    except Exception:
        return False


def _notion_token() -> str:
    token = os.environ.get("NOTION_API_KEY", "").strip()
    if token:
        return token
    try:
        from app import secrets_store  # noqa: PLC0415
        return (secrets_store.load_api_key("notion") or "").strip()
    except Exception:
        return ""


def _dropbox_root() -> Path | None:
    for candidate in (Path.home() / "Dropbox", Path(os.environ.get("USERPROFILE", "")) / "Dropbox"):
        if candidate.is_dir():
            return candidate
    return None


# ---------------------------------------------------------------- probes --

def probe_host_rows() -> list[dict]:
    """Rows for every non-Revit/AutoCAD host, each with its real state now."""
    rows: list[dict] = []
    max_url = _max_endpoint()
    max_up = max_url is not None
    max_state = "connected" if max_up else ("running" if _running(("3dsmax.exe",)) else ("installed" if _installed((r"C:\Program Files\Autodesk\3ds Max 2026\3dsmax.exe", r"C:\Program Files\Autodesk\3ds Max 2025\3dsmax.exe")) else "absent"))
    max_plugin = max_up or _max_plugin_installed()
    rows.append({"id": "max", "name": "3ds Max", "drive": "max.exec",
                 "state": max_state if max_plugin or max_state == "absent" else "unavailable",
                 "detail": ("MaxMCP on :%s" % max_url.split(":")[2].split("/")[0]) if max_up
                 else "open Max with the ArchHub MaxMCP plug-in loaded (it answers as max-mcp on 48886-48899)"
                 if max_plugin else MAX_PLUGIN_ABSENT})
    rhino_up = _port_open(9879)
    rows.append({"id": "rhino", "name": "Rhino", "drive": "rhino.exec",
                 "state": "connected" if rhino_up else ("running" if _running(("Rhino.exe",)) else ("installed" if _installed((r"C:\Program Files\Rhino 8\System\Rhino.exe", r"C:\Program Files\Rhino 7\System\Rhino.exe")) else "absent")),
                 "detail": "bridge on :9879" if rhino_up else "say \"open Rhino\" in ArchHub to start Rhino with its bridge (listens on :9879)"})
    blender_up = _port_open(9876)
    rows.append({"id": "blender", "name": "Blender", "drive": "blender.exec",
                 "state": "connected" if blender_up else ("running" if _running(("blender.exe",)) else ("installed" if _installed((r"C:\Program Files\Blender Foundation",)) else "absent")),
                 "detail": "add-on on :9876" if blender_up else "say \"open Blender\" in ArchHub to start Blender with its add-on (listens on :9876)"})
    for host, prog, exe, name in (("excel", "Excel.Application", "EXCEL.EXE", "Excel"), ("word", "Word.Application", "WINWORD.EXE", "Word"), ("powerpoint", "PowerPoint.Application", "POWERPNT.EXE", "PowerPoint")):
        open_now = _com_alive(prog)
        rows.append({"id": host, "name": name, "drive": "office.read",
                     "state": "connected" if open_now else ("installed" if _installed((r"C:\Program Files\Microsoft Office\root\Office16\%s" % exe,)) else "absent"),
                     "detail": "open · reads what it holds" if open_now else "installed · open a file and the reads answer"})
    outlook_open = _com_alive("Outlook.Application")
    rows.append({"id": "outlook", "name": "Outlook", "drive": "outlook.inbox",
                 "state": "connected" if outlook_open else ("installed" if _installed((r"C:\Program Files\Microsoft Office\root\Office16\OUTLOOK.EXE",)) else "absent"),
                 "detail": "open · inbox readable" if outlook_open else "installed · open Outlook and the inbox reads answer"})
    from .outlook_graph import invoke as graph_invoke
    graph_prerequisites = graph_invoke("prerequisites", {})
    graph_ready = (graph_prerequisites.get("ok") is True
                   and graph_prerequisites.get("state") == "prerequisites-ready")
    rows.append({"id": "outlook-new", "name": "Outlook (New / Microsoft Graph)",
                 "drive": "outlook.graph.inbox",
                 "state": "prerequisites-ready" if graph_ready else graph_prerequisites.get("state", "unavailable"),
                 "detail": ("PowerShell and Microsoft Graph SDK prerequisites are available; authentication has not been checked"
                            if graph_ready else graph_prerequisites.get("reason", "Microsoft Graph prerequisite check is unavailable"))})
    rows.append({"id": "outlook-imap", "name": "Company mail (Yahoo / Turbify IMAP)",
                 "drive": "outlook.imap.inbox", "state": "needs-sign-in",
                 "detail": "direct read-only mailbox access; connect with company email and an app password; status verifies the exact account"})
    token = _notion_token()
    signed_in = _notion_signed_in()
    rows.append({"id": "notion", "name": "Notion", "drive": "notion.search",
                 "state": "connected" if token or signed_in else "needs-sign-in",
                 "detail": ("integration token present" if token else "signed in to Notion" if signed_in
                            else "connect Notion: one sign-in in the browser, no token to copy (notion.connect)")})
    dropbox = _dropbox_root()
    rows.append({"id": "dropbox", "name": "Dropbox", "drive": "dropbox.list",
                 "state": "connected" if dropbox else "absent",
                 "detail": "Dropbox folder present" if dropbox else "no Dropbox folder in this profile"})
    return rows


# The rest of the catalogue the old app carried (host_detector + HOST_CATALOG):
# programs the founder works with that have a probe today and a wire when one
# lands. Installed/running is a fact; "no wire yet" is said, not hidden.
_CATALOGUE = (
    # id, name, process names, install paths, port (0 = none)
    ("revit-2024", "Revit 2024", ("Revit.exe",), (r"C:\Program Files\Autodesk\Revit 2024\Revit.exe",), 0),
    ("revit-2023", "Revit 2023", ("Revit.exe",), (r"C:\Program Files\Autodesk\Revit 2023\Revit.exe",), 0),
    ("revit-2022", "Revit 2022", ("Revit.exe",), (r"C:\Program Files\Autodesk\Revit 2022\Revit.exe",), 0),
    ("autocad-2025", "AutoCAD 2025", ("acad.exe",), (r"C:\Program Files\Autodesk\AutoCAD 2025\acad.exe",), 0),
    ("autocad-2024", "AutoCAD 2024", ("acad.exe",), (r"C:\Program Files\Autodesk\AutoCAD 2024\acad.exe",), 0),
    ("max-2025", "3ds Max 2025", ("3dsmax.exe",), (r"C:\Program Files\Autodesk\3ds Max 2025\3dsmax.exe",), 0),
    ("photoshop", "Photoshop", ("Photoshop.exe",), (r"C:\Program Files\Adobe",), 0),
    ("illustrator", "Illustrator", ("Illustrator.exe",), (r"C:\Program Files\Adobe",), 0),
    ("indesign", "InDesign", ("InDesign.exe",), (r"C:\Program Files\Adobe",), 0),
    ("teams", "Teams", ("ms-teams.exe", "Teams.exe"), (), 0),
    ("lmstudio", "LM Studio", ("LM Studio.exe",), (), 1234),
    ("antigravity", "Antigravity", ("Antigravity.exe",), (), 0),
    ("procore", "Procore", (), (), 0),
)

_CONNECTORS_NOT_BUILT = (
    ("civil3d", "Civil 3D"),
    ("navisworks", "Navisworks"),
    ("sketchup", "SketchUp"),
    ("archicad", "Archicad"),
    ("ifc", "IFC"),
    ("bluebeam", "Bluebeam"),
    ("enscape", "Enscape"),
    ("powerbi", "Power BI"),
    ("sharepoint", "SharePoint"),
    ("slack", "Slack"),
    ("airtable", "Airtable"),
)


def revit_years() -> list[str]:
    from .clean_revit_adapter import revit_addin_years
    return revit_addin_years()


def _revit_absent() -> str:
    from .clean_revit_adapter import REVIT_ADDIN_ABSENT
    return REVIT_ADDIN_ABSENT


def probe_catalogue_rows() -> list[dict]:
    rows = []
    for host_id, name, processes, paths, port in _CATALOGUE:
        # A per-year row (revit-2024, autocad-2025, max-2025) is a fact about
        # what is installed; the live session rows say what is running, and a
        # process name cannot tell one year from another.
        per_year = host_id.rsplit("-", 1)[-1].isdigit()
        if (host_id.startswith("revit-") and paths and _installed(paths)
                and host_id.split("-", 1)[1] not in revit_years()):
            rows.append({"id": host_id, "name": name, "drive": "",
                         "state": "unavailable", "detail": _revit_absent()})
            continue
        if port and _port_open(port):
            state, detail = "connected", "answering on :%d" % port
        elif processes and not per_year and _running(processes):
            state, detail = "running", "open - no wire in this build yet"
        elif paths and _installed(paths):
            state, detail = "installed", "installed - no wire in this build yet"
        elif host_id == "procore":
            state, detail = "needs-key", "add a Procore token to connect"
        else:
            state, detail = "absent", "not found on this machine"
        rows.append({"id": host_id, "name": name, "drive": "", "state": state, "detail": detail})
    for host_id, name in _CONNECTORS_NOT_BUILT:
        rows.append({"id": host_id, "name": name, "drive": "", "state": "off",
                     "detail": "no connector yet", "connector_built": False})
    return rows


# --------------------------------------------------------------- engines --

def _honest(reason: str):
    return {"out": [], "ok": False, "reason": reason}, reason


def max_exec(params: Mapping[str, object], feeds: Mapping[str, object]):
    """MAXScript in the open 3ds Max scene through MaxMCP, found by its identity."""
    code = str(params.get("code") or "")
    base = _max_endpoint()
    if base is None:
        return _honest("no MaxMCP answers as max-mcp on 48886-48899 (open Max with MaxMCP loaded)")
    if not code:
        return {"out": _http(base + "/ping", timeout=8)}, "MaxMCP answers"
    # MaxMCP reads the MAXScript from "script" (max_mcp_startup.py _run_kind).
    try:
        body = with_receipt({"script": code})
        return {"out": _bridge_call(base + "/exec_maxscript", body, timeout=_exec_wait(params))}, "ran in 3ds Max"
    except BridgeRefused as refused:
        return _honest("3ds Max: %s" % refused)


def max_info(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Scene info from the open 3ds Max through MaxMCP."""
    base = _max_endpoint()
    if base is None:
        return _honest("no MaxMCP answers as max-mcp on 48886-48899 (open Max with MaxMCP loaded)")
    try:
        return {"out": _bridge_call(base + "/info")}, "3ds Max scene"
    except BridgeRefused as refused:
        return _honest("3ds Max: %s" % refused)


def max_python(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Python (pymxs, rt) in the open 3ds Max scene through MaxMCP /exec."""
    code = str(params.get("code") or "")
    base = _max_endpoint()
    if base is None:
        return _honest("no MaxMCP answers as max-mcp on 48886-48899 (open Max with MaxMCP loaded)")
    if not code:
        return _honest("no Python code to run in 3ds Max")
    try:
        body = with_receipt({"code": code})
        return {"out": _bridge_call(base + "/exec", body, timeout=_exec_wait(params))}, "ran in 3ds Max"
    except BridgeRefused as refused:
        return _honest("3ds Max: %s" % refused)


def rhino_exec(params: Mapping[str, object], feeds: Mapping[str, object]):
    """RhinoPython in the open Rhino model through its bridge (:9879)."""
    code = str(params.get("code") or "")
    if not _port_open(9879):
        return _honest("Rhino bridge is not listening on :9879 (run the ArchHub bridge script inside Rhino)")
    if not code:
        return {"out": {"ok": True, "bridge": RHINO_URL}}, "Rhino bridge answers"
    try:
        return {"out": _bridge_call(RHINO_URL + "/execute", {"code": code}, timeout=_exec_wait(params))}, "ran in Rhino"
    except BridgeRefused as refused:
        return _honest("Rhino: %s" % refused)


def blender_exec(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Python in the open Blender scene through the ArchHub add-on (:9876)."""
    code = str(params.get("code") or "")
    if not _port_open(9876):
        return _honest("Blender add-on is not listening on :9876 (enable the ArchHub add-on)")
    if not code:
        return {"out": _http(BLENDER_URL + "/ping", timeout=8)}, "Blender add-on answers"
    try:
        return {"out": _bridge_call(BLENDER_URL + "/execute", {"code": code}, timeout=_exec_wait(params))}, "ran in Blender"
    except BridgeRefused as refused:
        return _honest("Blender: %s" % refused)


_RENDER_SEQ = 0
_RENDER_SEQ_LOCK = threading.Lock()


def _render_output_path(prefix: str) -> Path:
    """Governed local PNG path for a host render node."""
    global _RENDER_SEQ
    with _RENDER_SEQ_LOCK:
        _RENDER_SEQ += 1
        seq = _RENDER_SEQ
    if os.environ.get("ARCHHUB_TEST_STATE_DIR"):
        folder = state_directory() / "renders"
    else:
        folder = Path.home() / "Documents" / "ArchHub" / "renders"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return folder / ("%s-%s-%d.png" % (prefix, stamp, seq))


def _parse_bridge_result(answer: Mapping[str, object]) -> dict:
    """Unpack a dict or JSON-serialized result returned by MaxMCP, Rhino, or Blender."""
    if not isinstance(answer, Mapping):
        return {}
    raw = answer.get("result")
    if isinstance(raw, Mapping):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, Mapping):
                return dict(parsed)
        except json.JSONDecodeError:
            return {"text": raw}
    return {}


def _rhino_effect_allowed() -> bool:
    """True when local host_effects['rhino'] is explicitly enabled in settings.json."""
    path = state_directory() / "settings.json"
    if not path.is_file():
        return False
    try:
        settings = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        _LOG.debug("Skipping unreadable Rhino host_effects settings %s: %s", path, exc)
        return False
    permissions = settings.get("host_effects") if isinstance(settings, Mapping) else None
    return isinstance(permissions, Mapping) and permissions.get("rhino") is True


def _feed_or_param(feeds: Mapping[str, object], value, *feed_names: str):
    if isinstance(feeds, Mapping):
        for name in feed_names:
            if name in feeds and feeds[name] is not None:
                return feeds[name]
    return value


def _honest_render(reason: str):
    out, label = _honest(reason)
    return {"image": "", **out}, label


def _verified_render_file(answer: object, out_path: str, host_label: str) -> tuple[str | None, str]:
    if not isinstance(answer, Mapping):
        return None, "%s: bridge returned a malformed response" % host_label
    if answer.get("status") == "error" or answer.get("ok") is False or answer.get("error"):
        return None, "%s: %s" % (host_label, answer.get("error") or "render failed")
    if isinstance(answer.get("text"), str) and answer["text"].strip() and answer.get("ok") is not True:
        return None, "%s: %s" % (host_label, answer["text"].strip())
    parsed = _parse_bridge_result(answer)
    if parsed.get("error") or ("text" in parsed and parsed.get("ok") is not True):
        detail = str(parsed.get("error") or parsed.get("text") or "render failed").strip()
        return None, "%s: %s" % (host_label, detail)
    rendered = str(parsed.get("image") or out_path).strip()
    try:
        valid_file = bool(rendered) and Path(rendered).is_file() and Path(rendered).stat().st_size > 0
    except (OSError, ValueError) as exc:
        _LOG.debug("Unusable %s render output path %r: %s", host_label, rendered, exc)
        valid_file = False
    if not valid_file:
        return None, "%s: render output file was not written (%s)" % (host_label, rendered or out_path)
    return rendered, ""


def max_render_view(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Render an active or named 3ds Max camera to a PNG file through MaxMCP."""
    limits = BROKER_NODE["params"]
    held_cam = params.get("Camera")
    if held_cam is None:
        held_cam = params.get("camera")
    camera_raw = _feed_or_param(feeds, held_cam, "Camera", "camera")
    camera_name = str(camera_raw if camera_raw is not None else limits["Camera"]).strip()
    held_qual = params.get("Quality")
    if held_qual is None:
        held_qual = params.get("quality")
    quality_raw = _feed_or_param(feeds, held_qual, "Quality", "quality")
    quality = str(quality_raw if quality_raw is not None else limits["Quality"]).strip() or str(limits["Quality"])
    if quality not in ("Draft", "Final"):
        raise ValueError("Quality must be 'Draft' or 'Final'")
    base = _max_endpoint()
    if base is None:
        return _honest_render("no MaxMCP answers as max-mcp on 48886-48899 (open 3ds Max with MaxMCP loaded)")
    width_px = int(limits["final_width_px"] if quality == "Final" else limits["draft_width_px"])
    height_px = int(limits["final_height_px"] if quality == "Final" else limits["draft_height_px"])
    out_path = str(_render_output_path("max-view"))
    code = (
        "import json\n"
        "from pymxs import runtime as rt\n"
        "cam_name = %s\n"
        "out_file = %s\n"
        "w, h = %d, %d\n"
        "node = rt.getNodeByName(cam_name) if cam_name else None\n"
        "if node is not None:\n"
        "    rt.render(camera=node, outputwidth=w, outputheight=h, outputfile=out_file, vfb=False)\n"
        "    used = str(node.name)\n"
        "else:\n"
        "    rt.render(outputwidth=w, outputheight=h, outputfile=out_file, vfb=False)\n"
        "    used = cam_name or 'ActiveView'\n"
        "result = json.dumps({'image': out_file, 'camera': used, 'quality': %s})\n"
    ) % (json.dumps(camera_name), json.dumps(out_path), width_px, height_px, json.dumps(quality))
    try:
        answer = _bridge_call(base + "/exec", {"code": code}, timeout=_exec_wait(params))
    except (BridgeRefused, OSError, urllib.error.URLError, ValueError) as exc:
        return _honest_render("3ds Max: %s" % exc)
    rendered, err = _verified_render_file(answer, out_path, "3ds Max")
    if rendered is None:
        return _honest_render(err)
    return {"image": rendered, "out": rendered}, "rendered %s (%s) to %s" % (
        camera_name or "active view", quality, rendered)


def rhino_bake_geometry(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Bake wired geometry onto a named Rhino layer inside an undoable Rhino doc record."""
    from .hook_decision import _RELEASING
    from .nodeslib_v2_engines import _digest_payload, _verified_write_grant
    limits = BROKER_NODE["params"]
    held_layer = params.get("Layer")
    if held_layer is None:
        held_layer = params.get("layer")
    layer_raw = _feed_or_param(feeds, held_layer, "Layer", "layer")
    layer_name = str(layer_raw if layer_raw is not None else limits["Layer"]).strip()
    if not layer_name:
        raise ValueError("Layer must be a non-empty Rhino layer name")
    raw_geom = None
    if isinstance(feeds, Mapping):
        if "geometry" in feeds and feeds["geometry"] is not None:
            raw_geom = feeds["geometry"]
        elif "in" in feeds and feeds["in"] is not None:
            raw_geom = feeds["in"]
    if raw_geom is None:
        raw_geom = params.get("geometry")
    if isinstance(raw_geom, (list, tuple)):
        items = list(raw_geom)
    elif raw_geom in (None, ""):
        items = []
    else:
        items = [raw_geom]
    grant = _feed_or_param(
        feeds,
        params.get("grant") or params.get("approval") or params.get("permit"),
        "grant", "approval", "permit",
    )
    has_grant = False
    if grant is not None:
        try:
            _verified_write_grant(
                {"grant": grant},
                operation="rhino.bake_geometry",
                scope="rhino.write",
                input_digest=_digest_payload({"layer": layer_name, "geometry": items}),
            )
            has_grant = True
        except ValueError as exc:
            _LOG.debug("Ignoring unverified Rhino bake grant: %s", exc)
    if not (_RELEASING.get(False) or has_grant or _rhino_effect_allowed()):
        from .agent_work import request_approval
        card = request_approval(
            # The release runs this node as a one-node document, which needs a position (agent_work.release).
            {"id": str(params.get("_node_id") or "rhino-bake"), "type": "rhino.bake_geometry", "title": "Bake geometry",
             "position": {"x": 0, "y": 0}},
            dict(params),
            dict(feeds) if isinstance(feeds, Mapping) else {},
            continuation=None,
        )
        return {"approvalId": card["id"], "out": []}, "Waiting for approval"
    if not items:
        return {"out": []}, "no geometry wired to bake"
    if not _port_open(9879):
        return _honest("Rhino bridge is not listening on :9879 (run the ArchHub bridge script inside Rhino)")
    code = (
        "import json\n"
        "import Rhino\n"
        "import scriptcontext as sc\n"
        "import System.Drawing\n"
        "doc = sc.doc\n"
        "layer_name = %s\n"
        "payload = %s\n"
        "undo_sn = doc.BeginUndoRecord('ArchHub Bake Geometry')\n"
        "baked = []\n"
        "try:\n"
        "    idx = doc.Layers.FindByFullPath(layer_name, -1) if hasattr(doc.Layers, 'FindByFullPath') else -1\n"
        "    if idx < 0 and hasattr(doc.Layers, 'FindName'):\n"
        "        found_layer = doc.Layers.FindName(layer_name)\n"
        "        idx = found_layer.Index if found_layer is not None else -1\n"
        "    if idx < 0:\n"
        "        layer_obj = Rhino.DocObjects.Layer()\n"
        "        layer_obj.Name = layer_name\n"
        "        layer_obj.Color = System.Drawing.Color.Black\n"
        "        idx = doc.Layers.Add(layer_obj)\n"
        "    attr = Rhino.DocObjects.ObjectAttributes()\n"
        "    attr.LayerIndex = idx\n"
        "    def _pt(v):\n"
        "        if isinstance(v, dict):\n"
        "            return Rhino.Geometry.Point3d(float(v.get('x', 0.0)), float(v.get('y', 0.0)), float(v.get('z', 0.0)))\n"
        "        if isinstance(v, (list, tuple)) and len(v) >= 2:\n"
        "            return Rhino.Geometry.Point3d(float(v[0]), float(v[1]), float(v[2]) if len(v) > 2 else 0.0)\n"
        "        return Rhino.Geometry.Point3d(0.0, 0.0, 0.0)\n"
        "    for item in payload:\n"
        "        guid = Rhino.Geometry.Point3d.Unset\n"
        "        kind = 'point'\n"
        "        if isinstance(item, dict) and ('start' in item and 'end' in item):\n"
        "            guid = doc.Objects.AddLine(_pt(item['start']), _pt(item['end']), attr)\n"
        "            kind = 'line'\n"
        "        elif isinstance(item, dict) and all(k in item for k in ('x1', 'y1', 'x2', 'y2')):\n"
        "            p0 = Rhino.Geometry.Point3d(float(item['x1']), float(item['y1']), float(item.get('z1', 0.0)))\n"
        "            p1 = Rhino.Geometry.Point3d(float(item['x2']), float(item['y2']), float(item.get('z2', 0.0)))\n"
        "            guid = doc.Objects.AddLine(p0, p1, attr)\n"
        "            kind = 'line'\n"
        "        elif isinstance(item, dict) and isinstance(item.get('points') or item.get('vertices'), list):\n"
        "            pts = [_pt(p) for p in (item.get('points') or item.get('vertices'))]\n"
        "            guid = doc.Objects.AddPolyline(pts, attr)\n"
        "            kind = 'polyline'\n"
        "        elif isinstance(item, dict) and 'radius' in item:\n"
        "            circle = Rhino.Geometry.Circle(_pt(item.get('center', {})), float(item['radius']))\n"
        "            guid = doc.Objects.AddCircle(circle, attr)\n"
        "            kind = 'circle'\n"
        "        else:\n"
        "            guid = doc.Objects.AddPoint(_pt(item), attr)\n"
        "            kind = 'point'\n"
        "        baked.append({'id': str(guid), 'layer': layer_name, 'kind': kind})\n"
        "    doc.Views.Redraw()\n"
        "finally:\n"
        "    if undo_sn > 0:\n"
        "        doc.EndUndoRecord(undo_sn)\n"
        "result = json.dumps({'baked': baked, 'layer': layer_name, 'undoRecord': int(undo_sn)})\n"
    ) % (json.dumps(layer_name), json.dumps(items, default=str))
    try:
        answer = _bridge_call(RHINO_URL + "/execute", {"code": code}, timeout=_exec_wait(params))
    except (BridgeRefused, OSError, urllib.error.URLError, ValueError) as exc:
        return _honest("Rhino: %s" % exc)
    if not isinstance(answer, Mapping):
        return _honest("Rhino: bridge returned a malformed response")
    if answer.get("ok") is False or answer.get("status") == "error" or answer.get("error"):
        return _honest("Rhino: %s" % (answer.get("error") or "bake failed"))
    if isinstance(answer.get("text"), str) and answer["text"].strip() and answer.get("ok") is not True:
        return _honest("Rhino: %s" % answer["text"].strip())
    parsed = _parse_bridge_result(answer)
    if parsed.get("error") or "text" in parsed:
        detail = str(parsed.get("error") or parsed.get("text") or "bake failed").strip()
        return _honest("Rhino: %s" % detail)
    baked_rows = parsed.get("baked")
    if not isinstance(baked_rows, list):
        return _honest("Rhino: bridge response did not confirm baked geometry")
    return {"out": baked_rows}, "baked %d item(s) onto layer %s" % (len(baked_rows), layer_name)


def blender_render_scene(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Set Cycles or EEVEE samples and render the open Blender scene to PNG (:9876/execute)."""
    limits = BROKER_NODE["params"]
    held_samples = params.get("Samples")
    if held_samples is None:
        held_samples = params.get("samples")
    picked_samples = _feed_or_param(feeds, held_samples, "Samples", "samples")
    raw_samples = picked_samples if picked_samples is not None else limits["Samples"]
    if isinstance(raw_samples, bool) or not isinstance(raw_samples, (int, float, str)):
        raise ValueError("Samples must be an integer between %d and %d" % (limits["min_samples"], limits["max_samples"]))
    try:
        numeric = float(raw_samples)
    except ValueError:
        raise ValueError("Samples must be an integer") from None
    if numeric != int(numeric):
        raise ValueError("Samples must be a whole number")
    samples = int(numeric)
    if not (int(limits["min_samples"]) <= samples <= int(limits["max_samples"])):
        raise ValueError("Samples must be between %d and %d" % (limits["min_samples"], limits["max_samples"]))
    if not _port_open(9876):
        return _honest_render("Blender add-on is not listening on :9876 (enable the ArchHub add-on)")
    out_path = str(_render_output_path("blender-scene"))
    code = (
        "import json\n"
        "import bpy\n"
        "scene = bpy.context.scene\n"
        "samples = %d\n"
        "out_file = %s\n"
        "if hasattr(scene, 'cycles') and scene.cycles is not None:\n"
        "    scene.cycles.samples = samples\n"
        "if hasattr(scene, 'eevee') and scene.eevee is not None:\n"
        "    if hasattr(scene.eevee, 'taa_render_samples'):\n"
        "        scene.eevee.taa_render_samples = samples\n"
        "scene.render.image_settings.file_format = 'PNG'\n"
        "scene.render.filepath = out_file\n"
        "bpy.ops.render.render(write_still=True)\n"
        "result = json.dumps({'image': out_file, 'samples': samples})\n"
    ) % (samples, json.dumps(out_path))
    try:
        answer = _bridge_call(BLENDER_URL + "/execute", {"code": code}, timeout=_exec_wait(params))
    except (BridgeRefused, OSError, urllib.error.URLError, ValueError) as exc:
        return _honest_render("Blender: %s" % exc)
    rendered, err = _verified_render_file(answer, out_path, "Blender")
    if rendered is None:
        return _honest_render(err)
    return {"image": rendered, "out": rendered}, "rendered scene (%d samples) to %s" % (samples, rendered)


def office_read(params: Mapping[str, object], feeds: Mapping[str, object]):
    """What Excel/Word/PowerPoint hold open, through the kernel office adapter."""
    from .clean_office_adapter import OfficeUnreachable, invoke
    operation = str(params.get("operation") or "excel.list_workbooks")
    arguments = {"name": params.get("name")} if params.get("name") else {}
    if operation == "excel.read_range":
        arguments = {"file": params.get("file"), "sheet": params.get("sheet"), "range": params.get("range")}
    try:
        result = invoke(operation, arguments)
    except OfficeUnreachable as exc:
        return _honest(str(exc))
    count = result.get("count", len(result.get("rows", []) or []))
    return {"out": result}, "%s: %s" % (operation, count)


def excel_write_range(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Write rows to a local xlsx/csv path through the governed file writer."""
    from .nodeslib_v2_engines import write_table_file
    held = feeds.get("rows") if isinstance(feeds, Mapping) else None
    if held is None and isinstance(feeds, Mapping):
        held = feeds.get("in")
    return write_table_file(params, {"rows": held})


def outlook_inbox(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Newest inbox items from the OPEN Outlook; never launches it."""
    transport = str(params.get("transport") or "classic").casefold()
    if transport == "graph":
        from .outlook_graph import inbox
        return inbox(params, feeds)
    if transport == "imap":
        from .outlook_imap import inbox
        return inbox(params, feeds)
    if transport != "classic":
        return _honest("Unsupported Outlook transport; select classic, graph or imap")
    count = max(1, min(int(params.get("count") or 20), 200))
    if not _com_alive("Outlook.Application"):
        return _honest("Outlook is not open")
    app = _outlook_application()
    items = app.GetNamespace("MAPI").GetDefaultFolder(6).Items
    items.Sort("[ReceivedTime]", True)
    rows = []
    for index in range(1, count + 1):
        try:
            item = items.Item(index)
        except Exception:
            break
        rows.append({"subject": str(getattr(item, "Subject", "")), "sender": str(getattr(item, "SenderName", "")),
                     "received": str(getattr(item, "ReceivedTime", "")), "unread": bool(getattr(item, "UnRead", False))})
    return {"out": rows}, "%d inbox item(s)" % len(rows)


def outlook_correspondence(operation, params, feeds):
    """Bounded reads through the SAME running-Outlook attachment owner."""
    from .clean_office_adapter import coordination_arguments
    from .library_engines import _OUTLOOK, draft_email
    args = coordination_arguments(operation, params, feeds)
    if operation in ('outlook.reply_draft', 'outlook.forward_draft'):
        reference = 'reply_to' if operation == 'outlook.reply_draft' else 'forward_of'
        args[reference] = args[reference] or args['message_id']
        if not args[reference]:
            raise ValueError('set message_id for the draft')
        return draft_email(args, feeds)
    app = _OUTLOOK[0]()
    if app is None:
        return _honest('Outlook is not open')
    namespace = app.GetNamespace('MAPI')
    conversation = str(args.get('conversation_id') or '')
    if operation == 'outlook.read_thread' and not conversation:
        if not args['message_id']:
            raise ValueError('set conversation_id or message_id')
        original = (namespace.GetItemFromID(args['message_id'], args['store_id']) if args['store_id']
                    else namespace.GetItemFromID(args['message_id']))
        conversation = str(original.ConversationID)
    limit, scan_limit = int(args['limit']), int(args['scan_limit'])
    if not 1 <= limit <= 1000 or not 1 <= scan_limit <= 10000:
        raise ValueError('Outlook limit/scan_limit out of range')
    since = datetime.fromisoformat(str(args['since']).replace('Z', '+00:00')) if args.get('since') else None
    if since and since.tzinfo is None:
        since = since.replace(tzinfo=timezone.utc)
    rows, scanned, seen = [], 0, set()
    for folder_id in args['folders']:
        default = {'inbox': 6, 'sent': 5, 'drafts': 16}.get(str(folder_id).casefold())
        if default is not None:
            folder = (namespace.GetStoreFromID(args['store_id']).GetDefaultFolder(default)
                      if args['store_id'] else namespace.GetDefaultFolder(default))
        else:
            folder = (namespace.GetFolderFromID(str(folder_id), args['store_id']) if args['store_id']
                      else namespace.GetFolderFromID(str(folder_id)))
        items = folder.Items
        items.Sort('[ReceivedTime]', True)
        for index in range(1, int(items.Count) + 1):
            if scanned >= scan_limit or len(rows) >= limit:
                break
            scanned += 1
            item = items.Item(index)
            if int(getattr(item, 'Class', 43)) != 43:
                continue
            identity = (str(item.Parent.StoreID), str(item.EntryID))
            if identity in seen:
                continue
            seen.add(identity)
            if conversation and str(item.ConversationID) != conversation:
                continue
            received = str(item.ReceivedTime)
            if since:
                observed = datetime.fromisoformat(received.replace('Z', '+00:00'))
                if observed.tzinfo is None:
                    observed = observed.replace(tzinfo=since.tzinfo)
                if observed < since:
                    continue
            row = {'id': str(item.EntryID), 'store_id': identity[0], 'folder_id': str(folder.EntryID),
                   'conversation_id': str(item.ConversationID), 'subject': str(item.Subject),
                   'sender': str(item.SenderName), 'sender_address': str(item.SenderEmailAddress),
                   'to': str(item.To), 'cc': str(item.CC), 'received': received, 'unread': bool(item.UnRead)}
            if args['include_body']:
                row['body'], row['html_body'] = str(item.Body), str(item.HTMLBody)
            keywords = args.get('keywords') or []
            haystack = ' '.join(str(row.get(k, '')) for k in ('subject', 'sender', 'sender_address', 'body')).casefold()
            if keywords and not all(str(word).casefold() in haystack for word in keywords):
                continue
            if args['include_attachments']:
                row['attachments'] = [{'name': str(item.Attachments.Item(i).FileName),
                                       'bytes': int(item.Attachments.Item(i).Size)}
                                      for i in range(1, int(item.Attachments.Count) + 1)]
            rows.append(row)
    return {'out': rows, 'scanned': scanned, 'truncated': scanned >= scan_limit or len(rows) >= limit}, '%d correspondence item(s)' % len(rows)


def office_coordination(operation, params, feeds, *, owner_admitted=False):
    from .clean_office_adapter import coordination_arguments, invoke
    args = coordination_arguments(operation, params, feeds)
    result = invoke(operation, args, owner_admitted=owner_admitted)
    return result, operation


def coordination_engine_table(gate):
    """Attach existing actions through the application's per-call owner gate."""
    from .clean_office_adapter import COORDINATION_NODES
    from .library_engines import draft_email
    engines = {}
    for name in COORDINATION_NODES:
        if name.startswith(('excel.', 'word.', 'pdf.')):
            effect = partial(office_coordination, name, owner_admitted=True)
        elif name == 'library.draft_email':
            effect = draft_email
        else:
            effect = partial(outlook_correspondence, name)
        engines[name] = gate(name, effect)
    return engines


def _notion_title(row: Mapping[str, object]) -> str:
    for value in (row.get("properties") or {}).values():
        if isinstance(value, dict) and value.get("type") == "title":
            return "".join(t.get("plain_text", "") for t in value.get("title", []))
    return ""


def _notion_signed_in() -> bool:
    from . import notion_mcp  # noqa: PLC0415
    return notion_mcp.connected()


def notion_connect(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Connect Notion with Notion's own sign-in: the browser asks once, nothing is copied."""
    from . import notion_mcp  # noqa: PLC0415
    try:
        answer = notion_mcp.connect()
    except (OSError, ValueError, urllib.error.URLError) as exc:
        return _honest("Notion sign-in could not start: %s" % exc)
    if not answer.get("ok"):
        return _honest(str(answer.get("error") or "Notion sign-in did not complete"))
    return {"out": [{"connected": True}]}, "Notion is connected"


def notion_search(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Search the founder's Notion workspace: an integration token if one is set, else the Notion sign-in."""
    token = _notion_token()
    if not token:
        from . import notion_mcp  # noqa: PLC0415
        if not notion_mcp.connected():
            return _honest("Notion is not connected yet: run notion.connect once (the browser asks to Allow)")
        try:
            rows = notion_mcp.search(str(params.get("query") or ""))
        except notion_mcp.NotionNotConnected as exc:
            return _honest(str(exc))
        except notion_mcp.NotionToolError as exc:
            return _honest("Notion refused the search: %s" % exc)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            return _honest("Notion could not be reached: %s" % exc)
        return {"out": rows}, "%d Notion result(s)" % len(rows)
    try:
        data = _http(NOTION_URL + "/search", {"query": str(params.get("query") or ""), "page_size": 20},
                     {"Authorization": "Bearer " + token, "Notion-Version": "2022-06-28"})
    except urllib.error.HTTPError as exc:
        return _honest("Notion answered HTTP %s" % exc.code)
    rows = [{"id": r.get("id"), "object": r.get("object"), "url": r.get("url"), "title": _notion_title(r)} for r in data.get("results", [])]
    return {"out": rows}, "%d Notion result(s)" % len(rows)


def _notion_write(write, label: str):
    from . import notion_mcp  # noqa: PLC0415
    if not notion_mcp.connected():
        return _honest("Notion is not connected yet: Sign in to Notion once (notion.connect)")
    try:
        rows = write(notion_mcp)
    except ValueError as exc:
        return _honest(str(exc))
    except notion_mcp.NotionNotConnected as exc:
        return _honest(str(exc))
    except notion_mcp.NotionToolError as exc:
        return _honest("Notion refused the %s: %s" % (label, exc))
    except (urllib.error.URLError, OSError) as exc:
        return _honest("Notion could not be reached: %s" % exc)
    return {"out": rows}, "Notion %s saved" % label


def notion_add_row(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Add one row to an existing Notion database; a loose page is refused."""
    return _notion_write(lambda n: n.add_row(str(params.get("database") or ""), params.get("properties") or {},
                                             str(params.get("content") or "")), "row")


def notion_update_row(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Change properties of one existing Notion database row."""
    return _notion_write(lambda n: n.update_row(str(params.get("page") or ""), params.get("properties") or {}),
                         "row change")


def notion_fetch_page(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Read one existing Notion page body as Markdown."""
    out, label = _notion_write(lambda n: n.fetch_page(str(params.get("page") or "")), "page")
    return out, label.replace("saved", "read")


def notion_meeting_notes(params: Mapping[str, object], feeds: Mapping[str, object]):
    """His Notion meeting notes since a time, each with its open action items (F231 MEETNOTES). Read only."""
    out, label = _notion_write(lambda n: n.meeting_notes(str(params.get("since") or "")), "meeting notes")
    return out, label.replace("saved", "read")


def notion_edit_page(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Change the body of one existing Notion page (replace, search-and-replace, or insert). Never creates pages."""
    return _notion_write(lambda n: n.edit_page(str(params.get("page") or ""), replace=str(params.get("replace") or ""),
                                               updates=params.get("updates") or None, insert=str(params.get("insert") or ""),
                                               position=params.get("position") or None), "page edit")


def dropbox_list(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Files under the Dropbox folder of this profile."""
    root = _dropbox_root()
    if root is None:
        return _honest("no Dropbox folder in this profile")
    target = (root / str(params.get("path") or "")).resolve()
    if root not in target.parents and target != root:
        return _honest("path escapes the Dropbox folder")
    if not target.is_dir():
        return _honest("no such folder: %s" % target)
    rows = [{"name": p.name, "dir": p.is_dir(), "bytes": (p.stat().st_size if p.is_file() else 0)} for p in sorted(target.iterdir())[:500]]
    return {"out": rows}, "%d entr(ies) in %s" % (len(rows), target)


def connector_rows(params: Mapping[str, object], feeds: Mapping[str, object]):
    rows = probe_host_rows() + probe_catalogue_rows()
    return {"out": rows}, "%d host(s)" % len(rows)


from .outlook_graph import inbox as _graph_inbox, status as _graph_status, categories as _graph_categories, categorize as _graph_categorize
from .outlook_imap import inbox as _imap_inbox, status as _imap_status, message as _imap_message


def revit_verb(params: Mapping[str, object], feeds: Mapping[str, object]):
    """One declared Revit write through the signed broker. Reads stay on revit.read."""
    from .clean_revit_adapter import invoke
    operation = str(params.get("operation") or "")
    arguments = {key: value for key, value in params.items() if key != "operation"}
    if isinstance(feeds, Mapping):
        for key, value in feeds.items():
            if key not in arguments and value is not None:
                arguments[key] = value
    if operation == "revit.create_sheets":
        if isinstance(feeds, Mapping) and "title_block" in feeds:
            arguments["title_block"] = feeds["title_block"]
        if not arguments.get("grant"):
            from .session_files import _dispatch_node, new_document
            sheet_params = {"rows": arguments.get("rows", []), "title_block": arguments.get("title_block", "From Projects"),
                           "instance": arguments.get("instance") or arguments.get("session", "")}
            if arguments.get("_native_host_effect"):
                sheet_params["_native_host_effect"] = True
            node = {"id": "create-sheets", "item": "b_create_sheets", "type": operation, "title": "Create sheets",
                    "params": sheet_params, "position": {"x": 0, "y": 0}}
            return _dispatch_node(new_document("Create sheets"), node, operation, sheet_params, {},
                                  invoke=None, stopped=None, depth=0)
    answer = invoke(operation, arguments)
    return {"out": answer.get("result", answer)}, operation


ENGINES = {
    "max.exec": max_exec, "max.info": max_info, "max.python": max_python, "max.render_view": max_render_view,
    "rhino.exec": rhino_exec, "rhino.bake_geometry": rhino_bake_geometry,
    "blender.exec": blender_exec, "blender.render_scene": blender_render_scene,
    "office.read": office_read, "excel.write_range": excel_write_range, "outlook.inbox": outlook_inbox, "notion.search": notion_search,
    "notion.connect": notion_connect, "notion.add_row": notion_add_row, "notion.update_row": notion_update_row,
    "notion.fetch_page": notion_fetch_page, "notion.edit_page": notion_edit_page,
    "notion.meeting_notes": notion_meeting_notes,
    "dropbox.list": dropbox_list, "connector.rows": connector_rows,
    "revit.verb": revit_verb,
    "outlook.graph.inbox": _graph_inbox, "outlook.graph.status": _graph_status,
    "outlook.graph.categories": _graph_categories, "outlook.graph.categorize": _graph_categorize,
    "outlook.imap.inbox": _imap_inbox, "outlook.imap.status": _imap_status,
    "outlook.imap.message": _imap_message,
}
for _coordination_engine in ('outlook.search', 'outlook.read_thread', 'outlook.reply_draft', 'outlook.forward_draft'):
    ENGINES[_coordination_engine] = partial(outlook_correspondence, _coordination_engine)
for _coordination_engine in ('excel.read_table', 'excel.build_workbook', 'excel.write_cells',
                             'excel.share_workbook', 'excel.open', 'word.read_document', 'word.write_document', 'pdf.extract_text', 'pdf.snip'):
    ENGINES[_coordination_engine] = partial(office_coordination, _coordination_engine)


# One catalogue id already owns these actions. The MCP door uses that same id.
_CATALOGUE_ID = {
    "revit.list_walls": "r_walls",
    "revit.list_doors": "r_doors",
    "revit.list_windows": "r_windows",
    "revit.list_sheets": "r_sheets",
    "revit.list_views": "r_views",
    "revit.list_levels": "r_levels",
    "revit.get_selection": "r_selection",
    "revit.list_warnings": "r_warnings",
    "revit.set_parameter_by_name": "b_set_parameter",
    "revit.create_sheets": "b_create_sheets",
    "revit.renumber_rename": "b_renumber",
    "excel.list_workbooks": "h_excel",
    "excel.write_range": "f_write_table",
    "excel.list_worksheets": "r_xl_sheets",
    "excel.read_range": "r_xl_range",
    "word.list_documents": "h_word",
    "word.list_paragraphs": "r_doc_paras",
    "powerpoint.list_presentations": "h_ppt",
    "powerpoint.list_slides": "r_ppt_slides",
    "max.render_view": "max_render_view",
    "rhino.bake_geometry": "rhino_bake_geometry",
    "blender.render_scene": "blender_render_scene",
}
_LIST_INPUTS = {"element-rows", "sheet-rows", "table-rows"}


def _typed_value(value):
    if isinstance(value, bool):
        return value, "bool"
    if isinstance(value, int):
        return value, "integer"
    if isinstance(value, float):
        return value, "number"
    if isinstance(value, list):
        return list(value), "list"
    if isinstance(value, dict):
        return dict(value), "object"
    return "" if value is None else str(value), "text"


def _input_value(item):
    kind_name = str(item.get("type") or "text")
    if kind_name == "number":
        raw = item.get("default", 0)
        try:
            number = float(raw if raw not in ("", None) else 0)
        except (TypeError, ValueError):
            number = 0.0
        return number, "number"
    if kind_name in _LIST_INPUTS:
        return [], "list"
    if kind_name in ("bool", "boolean"):
        return bool(item.get("default") or False), "bool"
    default = item.get("default", "")
    return "" if default is None else str(default), "text"


def _engine_for(record):
    operation = record["op_id"]
    if record["host"] == "revit":
        return "revit.read" if record["kind"] == "read" else "revit.verb"
    if record["host"] == "autocad":
        return "autocad.verb"
    if operation == "excel.write_range":
        return "excel.write_range"
    return "office.read"


def _broker_spec(operation, title, summary, engine, kind, params, types, effect_host=""):
    return {
        "id": _CATALOGUE_ID.get(operation, operation.replace(".", "_")),
        "title": title,
        "engine": engine,
        "sub": summary,
        "params": params,
        "types": types,
        "op": operation,
        "kind": kind,
        "effect_host": effect_host,
    }


def broker_actions():
    """Typed broker actions the Library and the agent MCP door share.

    Prior art, kept on the owners that already carry them out: Revit and
    AutoCAD verbs in clean_host_catalogue_source (AutoCAD layers folded from
    U-C4N Autocad-MCP, MIT); classic Outlook COM in this module; new Outlook
    on the existing Microsoft Graph transport; Notion on notion_mcp.
    """
    from .clean_host_catalogue_source import HOST_OPERATION_RECORDS
    from .clean_office_adapter import COORDINATION_NODES
    rows = []
    seen = set()

    def add(spec):
        if spec["op"] in seen or spec["op"] == "outlook.inbox":
            return
        seen.add(spec["op"])
        rows.append(spec)

    for record in HOST_OPERATION_RECORDS:
        params, types = {}, {}
        params["operation"] = record["op_id"]
        types["operation"] = "text"
        if record["host"] in ("revit", "autocad"):
            params["session"] = ""
            types["session"] = "text"
        for item in record["inputs"]:
            name = str(item["id"])
            if name == "instance":
                continue
            params[name], types[name] = _input_value(item)
        effect = {"revit": "revit", "autocad": "acad"}.get(record["host"], "")
        add(_broker_spec(
            record["op_id"], record["label"], record["description"],
            _engine_for(record), record["kind"], params, types, effect,
        ))
    add(_broker_spec(
        "outlook.graph.status", "Outlook 365 status",
        "Microsoft Graph mailbox status. Sign-in is not started from a read.",
        "outlook.graph.status", "read", {}, {},
    ))
    add(_broker_spec(
        "outlook.graph.inbox", "Outlook 365 inbox",
        "Read a mailbox through Microsoft Graph. Never launches classic Outlook.",
        "outlook.graph.inbox", "read",
        {"account": "", "folder": "inbox", "count": 20},
        {"account": "text", "folder": "text", "count": "integer"},
    ))
    add(_broker_spec(
        "outlook.graph.categories", "Outlook 365 categories",
        "List categories on the named Microsoft 365 mailbox.",
        "outlook.graph.categories", "read",
        {"account": ""}, {"account": "text"},
    ))
    add(_broker_spec(
        "outlook.graph.categorize", "Outlook 365 categorize",
        "Preview a category change. Apply stays off unless the caller sets it.",
        "outlook.graph.categorize", "write",
        {"account": "", "message_id": "", "internet_message_id": "",
         "categories": [], "expected_categories": [], "apply": False},
        {"account": "text", "message_id": "text", "internet_message_id": "text",
         "categories": "list", "expected_categories": "list", "apply": "bool"},
    ))
    add(_broker_spec(
        "outlook.imap.status", "Company mail status",
        "Read-only status for the company IMAP mailbox.",
        "outlook.imap.status", "read", {"account": ""}, {"account": "text"},
    ))
    add(_broker_spec(
        "outlook.imap.inbox", "Company mail inbox",
        "Read-only inbox through the company IMAP mailbox.",
        "outlook.imap.inbox", "read",
        {"account": "", "count": 20}, {"account": "text", "count": "integer"},
    ))
    add(_broker_spec(
        "outlook.imap.message", "Company mail message",
        "Read one message already listed by the company inbox.",
        "outlook.imap.message", "read",
        {"account": "", "uid": "", "uidvalidity": ""},
        {"account": "text", "uid": "text", "uidvalidity": "text"},
    ))
    add(_broker_spec(
        "notion.connect", "Connect Notion",
        "Start Notion's own browser sign-in. Nothing is pasted.",
        "notion.connect", "read", {}, {},
    ))
    add(_broker_spec(
        "notion.add_row", "Add a Notion row",
        "Add one row to an existing Notion database (its id, link or collection:// source). Never a loose page.",
        "notion.add_row", "write", {"database": "", "properties": {}, "content": ""},
        {"database": "text", "properties": "object", "content": "text"},
    ))
    add(_broker_spec(
        "notion.update_row", "Change a Notion row",
        "Change properties of one existing Notion database row (its page id or link).",
        "notion.update_row", "write", {"page": "", "properties": {}}, {"page": "text", "properties": "object"},
    ))
    add(_broker_spec(
        "notion.fetch_page", "Read a Notion page",
        "Read one existing Notion page (its id or link) as Markdown: body, properties and child pages.",
        "notion.fetch_page", "read", {"page": ""}, {"page": "text"},
    ))
    add(_broker_spec(
        "notion.meeting_notes", "Notion meeting notes",
        "His Notion meeting notes created after `since` (ISO time; empty = all), newest first, with each note's open "
        "action items. Read only; wire the actions to task.create and the summary to whatsapp.tell_founder.",
        "notion.meeting_notes", "read", {"since": ""}, {"since": "text"},
    ))
    add(_broker_spec(
        "notion.edit_page", "Edit a Notion page",
        "Change the body of one existing Notion page: replace (whole body), updates [{old_str, new_str}] or insert "
        "(position {type: start|end|after_content|before_content, anchor}). Child pages are never deleted.",
        "notion.edit_page", "write", {"page": "", "replace": "", "updates": [], "insert": "", "position": {}},
        {"page": "text", "replace": "text", "updates": "list", "insert": "text", "position": "object"},
    ))
    add(_broker_spec(
        "max.render_view", "Render a view",
        "Render an active or named 3ds Max camera to PNG.",
        "max.render_view", "write",
        {"Camera": "Camera01", "Quality": "Draft"},
        {"Camera": "text", "Quality": "text"},
        "max",
    ))
    add(_broker_spec(
        "rhino.bake_geometry", "Bake geometry",
        "Bake wired geometry onto a named Rhino layer inside an undoable Rhino doc record.",
        "rhino.bake_geometry", "write",
        {"Layer": "ArchHub", "geometry": []},
        {"Layer": "text", "geometry": "list"},
        "rhino",
    ))
    add(_broker_spec(
        "blender.render_scene", "Render scene",
        "Set Cycles or EEVEE samples and render the open Blender scene to PNG.",
        "blender.render_scene", "write",
        {"Samples": int(BROKER_NODE["params"]["default_samples"])},
        {"Samples": "integer"},
        "blender",
    ))
    launch = {"app": "", "version": "", "profile": "default",
              "timeout_seconds": float(BROKER_NODE["params"]["launch_timeout_seconds"])}
    add(_broker_spec(
        "host.launch", "Open a program",
        "Open an installed program with its ArchHub add-in and wait until it connects; reuses one already connected.",
        "host.launch", "write", launch, {name: _typed_value(value)[1] for name, value in launch.items()},
    ))
    for operation, spec in COORDINATION_NODES.items():
        if operation == "library.draft_email":
            continue
        params, types = {}, {}
        for name, value in spec["params"].items():
            if name == "grant":
                continue
            params[name], types[name] = _typed_value(value)
        kind = "write" if operation.startswith((
            "outlook.reply", "outlook.forward", "excel.build", "excel.write",
            "excel.share", "excel.open", "pdf.snip")) else "read"
        add(_broker_spec(operation, spec["title"], spec["title"], operation, kind, params, types))
    return tuple(rows)


BROKER_ACTIONS = broker_actions()
ACTION_FIELDS = {spec["op"]: tuple(spec["params"]) for spec in BROKER_ACTIONS}

__all__ = ["ENGINES", "BROKER_ACTIONS", "ACTION_FIELDS", "probe_host_rows", "probe_catalogue_rows"]


# ---------------------------------------------------------------- open --

_OFFICE_PROGIDS = {
    "excel": "Excel.Application", "word": "Word.Application",
    "powerpoint": "PowerPoint.Application", "outlook": "Outlook.Application",
}
# What keeps an automation-started Office instance alive after the reference
# drops, and registered in the running-object table so the probe and the
# reads can find it. Measured on the founder's machine: EXCEL.EXE launched as a
# process never registered (Excel registers only after it loses focus); a
# Dispatch made Visible with UserControl and one workbook registered in 1 s,
# was seen from a separate process, and survived release.
_OFFICE_KEEPALIVE = {
    "excel": ("Workbooks", "UserControl"), "word": ("Documents", None),
    "powerpoint": ("Presentations", None), "outlook": (None, None),
}
_RHINO_EXES = (r"C:\Program Files\Rhino 8\System\Rhino.exe", r"C:\Program Files\Rhino 7\System\Rhino.exe")
_BLENDER_ROOT = Path(r"C:\Program Files\Blender Foundation")


def _bridges_dir() -> Path:
    """The bridge scripts the installer ships beside the app (bridges/<host>)."""
    return Path(__file__).resolve().parent.parent / "bridges"


def _blender_exe() -> str | None:
    if not _BLENDER_ROOT.is_dir():
        return None
    found = sorted(_BLENDER_ROOT.glob("Blender */blender.exe"))
    return str(found[-1]) if found else None


def open_host(host: str, *, popen=None, com_alive=None, dispatch=None, wait_s: float = 8.0) -> dict:
    """Bring one INSTALLED host to CONNECTED, the way the founder would by hand.

    Office: open it through COM, visible and kept alive, and wait for it to
    register (the reads answer once it is open). Rhino:
    launch it running the shipped ArchHub bridge script, which binds :9879.
    Blender: launch it with the shipped add-on registered, which binds :9876.
    3ds Max needs the MaxMCP plug-in, which this build does not ship -- said
    plainly. Nothing here pretends: the state reported is the next probe's.
    """
    host = str(host or "").strip().casefold()
    if host == "outlook-imap":
        from .outlook_imap import open_sign_in
        return {"host": host, **open_sign_in()}
    if host == "outlook-new":
        from .outlook_graph import invoke
        return {"host": host, **invoke("connect", {})}
    popen = popen or subprocess.Popen
    com_alive = com_alive or _com_alive
    if host in _OFFICE_PROGIDS:
        progid = _OFFICE_PROGIDS[host]
        if com_alive(progid):
            return {"ok": True, "host": host, "action": "already open", "state": "connected"}
        try:
            if dispatch is None:
                import pythoncom  # type: ignore
                import win32com.client as client  # type: ignore
                pythoncom.CoInitialize()
                dispatch = client.Dispatch
            app = dispatch(progid)
            collection, keep = _OFFICE_KEEPALIVE[host]
            if host == "outlook":
                app.Session.GetDefaultFolder(6).Display()  # the inbox window keeps Outlook running
                _outlook_session.application = app
            else:
                app.Visible = True
                if keep:
                    setattr(app, keep, True)
                docs = getattr(app, collection)
                if docs.Count == 0:
                    docs.Add()
            del app
        except Exception as exc:
            return {"ok": False, "host": host, "error": "%s: %s" % (type(exc).__name__, exc)}
        if host == "outlook" and com_alive(progid):
            return {"ok": True, "host": host, "action": "opened, session retained on this thread", "state": "connected"}
        deadline = time.monotonic() + float(wait_s)
        while time.monotonic() < deadline:
            if com_alive(progid):
                return {"ok": True, "host": host, "action": "opened, visible, kept alive", "state": "connected"}
            time.sleep(0.5)
        return {"ok": True, "host": host, "action": "opened, visible, kept alive", "state": "launching"}
    if host == "rhino":
        exe = next((p for p in _RHINO_EXES if Path(p).exists()), None)
        script = _bridges_dir() / "rhino" / "archhub_mcp.py"
        if exe is None:
            return {"ok": False, "host": host, "error": "Rhino is not installed"}
        if not script.is_file():
            return {"ok": False, "host": host, "error": "the Rhino bridge script did not ship (%s)" % script}
        try:
            running = _running(("Rhino.exe",))
        except ProcessEnumerationUnavailable:
            return {"ok": False, "host": host,
                    "error": "Rhino process status is unavailable; no application was launched"}
        if running:
            return {"ok": False, "host": host, "state": "running",
                    "error": 'Rhino is already open without the bridge; in Rhino run: _-RunPythonScript "%s"' % script}
        proc = popen([exe, "/nosplash", '/runscript=_-RunPythonScript "%s"' % script], close_fds=True,
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return {"ok": True, "host": host, "action": "launched with the ArchHub bridge (:9879)", "state": "launching",
                "pid": getattr(proc, "pid", None), "process": proc}
    if host == "blender":
        exe = _blender_exe()
        addon = _bridges_dir() / "blender" / "archhub_mcp" / "__init__.py"
        if exe is None:
            return {"ok": False, "host": host, "error": "Blender is not installed"}
        if not addon.is_file():
            return {"ok": False, "host": host, "error": "the Blender add-on did not ship (%s)" % addon}
        try:
            running = _running(("blender.exe",))
        except ProcessEnumerationUnavailable:
            return {"ok": False, "host": host,
                    "error": "Blender process status is unavailable; no application was launched"}
        if running:
            return {"ok": False, "host": host, "state": "running",
                    "error": "Blender is already open without the add-on; enable ArchHub MCP Bridge in Edit > Preferences > Add-ons (%s)" % addon.parent}
        boot = "import sys; sys.path.insert(0, %r); import archhub_mcp; archhub_mcp.register()" % str(addon.parent.parent)
        proc = popen([exe, "--python-expr", boot], close_fds=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return {"ok": True, "host": host, "action": "launched with the ArchHub add-on (:9876)", "state": "launching",
                "pid": getattr(proc, "pid", None), "process": proc}
    if host == "max":
        return {"ok": False, "host": host, "error": MAX_PLUGIN_ABSENT}
    return {"ok": False, "host": host, "error": "no way to open %r from ArchHub" % host}


# -------------------------------------------------------------- launch --
# One managed launch (brief aec-001 section 6): open an INSTALLED program with
# its ArchHub bridge and wait until that exact process answers. Revit/AutoCAD
# bind to the spawned pid, the requested year and a signed /info answer.
# Every outcome has its own status; a user's process is never closed.
LAUNCH_NODE = {"params": {key[len("launch_"):]: BROKER_NODE["params"][key] for key in
                          ("launch_timeout_seconds", "launch_max_timeout_seconds", "launch_poll_seconds")}}
LAUNCH_PROFILES = ("default",)   # named approved profiles; only the plain start is approved today
_LAUNCH_EFFECT = {"revit": "revit", "autocad": "acad", "acad": "acad", "max": "max", "3dsmax": "max",
                  "rhino": "rhino", "blender": "blender",
                  # One "office" host_effects key admits every Office program; an unmapped app is refused by callers.
                  "excel": "office", "word": "office", "powerpoint": "office", "outlook": "office"}
# Every other program ArchHub can open (the catalogue) gets its own host_effects key: its id without the year.
for _id, _name, *_rest in _CATALOGUE:
    _key = _id.split("-")[0]
    if _key not in ("revit", "autocad", "max"):
        _LAUNCH_EFFECT.update({_id: _key, _key: _key, _name.casefold(): _key})
# Settings › Agents › Programs agents may change: one switch per host_effects key, in this order.
HOST_EFFECT_PROGRAMS = {"revit": "Revit", "acad": "AutoCAD", "max": "3ds Max", "rhino": "Rhino", "blender": "Blender",
                        "office": "Office (Excel, Word, PowerPoint, Outlook)",
                        **{_id.split("-")[0]: _name for _id, _name, *_rest in _CATALOGUE
                           if _id.split("-")[0] not in ("revit", "autocad", "max")}}
_LAUNCH_EXE = {"revit": ("Revit", "Revit.exe"), "acad": ("AutoCAD", "acad.exe"), "max": ("3ds Max", "3dsmax.exe")}
_LAUNCHING: dict = {}
_LAUNCH_LOCK = threading.Lock()


def launch_effect_host(app) -> str:
    """The host_effects key a launch of this app is admitted under ('' = unmapped: callers refuse the launch)."""
    return _LAUNCH_EFFECT.get(str(app or "").strip().casefold(), "")


def _autodesk_installed(service: str) -> dict:
    """{year: absolute exe} for every installed year of one Autodesk host."""
    folder, exe = _LAUNCH_EXE[service]
    root = Path(os.environ.get("ProgramFiles") or r"C:\Program Files") / "Autodesk"
    found = {}
    for path in root.glob("%s */%s" % (folder, exe)):
        year = path.parent.name.rsplit(" ", 1)[-1]
        if year.isdigit():
            found[year] = str(path)
    return found


def _acad_addin_years() -> list[str]:
    """AutoCAD years the ArchHub bundle (autocad_broker_installation) registers."""
    from .autocad_broker_installation import BUNDLE, SERIES
    contents = Path(os.environ.get("APPDATA", "")) / "Autodesk" / "ApplicationPlugins" / BUNDLE / "PackageContents.xml"
    try:
        text = contents.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return sorted(year for year, series in SERIES.items() if 'SeriesMin="%s"' % series in text)


def _version_matches(service: str, row: Mapping, year: str) -> bool:
    if service == "revit":
        return year in str(row.get("revit_version") or "")
    from .autocad_broker_installation import SERIES
    series = SERIES.get(year, "")[1:]
    return bool(series) and str(row.get("acad_version") or "").startswith(series)


def _signed_ready(row: Mapping) -> str:
    """ok / refused / busy: one signed /info call to the bridge on this port."""
    from .clean_revit_adapter import _call
    try:
        answer = _call(row["port"], "/info", timeout=BROKER_NODE["params"]["info_timeout_seconds"])
    except (urllib.error.URLError, OSError, ValueError, TimeoutError):
        return "busy"
    if answer.get("http_status") in (401, 403):
        return "refused"
    return "ok" if answer.get("status") == "ok" else "busy"


def _launched(app, status, detail, *, ok=False, **extra):
    row = {"app": app, "status": status, "detail": detail, **extra}
    return {"ok": ok, **row, "out": row}


def _connected(app, service, row, reused, detail):
    return _launched(app, "connected", detail, ok=True, reused=reused, pid=row["pid"], port=row["port"],
                     handle="%s:%d" % (service, row["port"]))


def _launch_autodesk(app, service, version, timeout, popen):
    name = "AutoCAD" if service == "acad" else "Revit"
    installed = _autodesk_installed(service)
    if not installed or version and version not in installed:
        return _launched(app, "not_installed", ("%s %s is not installed on this machine" % (name, version)).replace("  ", " "))
    years = [version] if version else sorted(installed, reverse=True)
    sessions = broker_sessions(service, include_document=False)
    for row in sessions:
        if any(_version_matches(service, row, year) for year in years) and _signed_ready(row) != "refused":
            return _connected(app, service, row, True, "%s is already open and connected" % name)
    registered = set(revit_years() if service == "revit" else _acad_addin_years())
    candidates = [year for year in years if year in registered]
    if not candidates:
        return _launched(app, "addin_missing", _revit_absent() if service == "revit" else
                         "The ArchHub AutoCAD add-in is not registered for AutoCAD %s; run ArchHub setup" % "/".join(years))
    year = candidates[0]
    before = {row["pid"] for row in sessions}
    proc = popen([installed[year]], close_fds=True)
    pid = proc.pid
    foreign = None
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return _launched(app, "startup_failed", "%s %s exited during startup (code %s)" % (name, year, proc.poll()),
                             pid=pid, version=year)
        for row in broker_sessions(service, include_document=False):
            if row["pid"] != pid:
                if foreign is None and row["pid"] not in before:
                    foreign = row
                continue
            if not _version_matches(service, row, year):
                return _launched(app, "wrong_instance", "the bridge on :%d answered as another %s version" % (row["port"], name),
                                 pid=pid, version=year)
            ready = _signed_ready(row)
            if ready == "refused":
                return _launched(app, "wrong_instance", "the bridge on :%d refused this ArchHub's signature" % row["port"],
                                 pid=pid, version=year)
            if ready == "ok":
                return _connected(app, service, row, False, "%s %s opened with the ArchHub add-in" % (name, year))
        time.sleep(LAUNCH_NODE["params"]["poll_seconds"])
    if foreign is not None:
        return _launched(app, "wrong_instance",
                         "a different %s process (pid %d) answered, not the one launched" % (name, foreign["pid"]),
                         pid=pid, version=year)
    return _launched(app, "bridge_timeout",
                     "%s %s started but its bridge did not answer in %ds; it was left open" % (name, year, timeout),
                     pid=pid, version=year)


def _wait_ready(app, proc, ready, timeout, detail):
    pid = getattr(proc, "pid", None)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if ready():
            return _launched(app, "connected", detail, ok=True, reused=False, pid=pid, handle=app)
        if proc is not None and proc.poll() is not None:
            return _launched(app, "startup_failed", "%s exited during startup (code %s)" % (app, proc.poll()), pid=pid)
        time.sleep(LAUNCH_NODE["params"]["poll_seconds"])
    return _launched(app, "bridge_timeout",
                     "%s started but its bridge did not answer in %ds; it was left open" % (app, timeout), pid=pid)


def _office_registered(app) -> bool:
    try:
        import winreg
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, _OFFICE_PROGIDS[app]))
        return True
    except (ImportError, OSError):
        return False


def _launch_open_host(app, timeout, popen):
    port = {"rhino": 9879, "blender": 9876}.get(app)
    if port and _port_open(port):
        return _launched(app, "connected", "%s is already open and connected" % app, ok=True, reused=True, handle=app)
    if app in _OFFICE_PROGIDS and not _office_registered(app):
        return _launched(app, "not_installed", "%s is not installed on this machine" % app)
    result = open_host(app, popen=popen, wait_s=timeout)
    proc = result.pop("process", None)
    error = str(result.get("error") or "")
    if result.get("state") == "connected":
        return _launched(app, "connected", result.get("action", ""), ok=True,
                         reused=result.get("action") == "already open", handle=app)
    if "not installed" in error:
        return _launched(app, "not_installed", error)
    if "did not ship" in error:
        return _launched(app, "addin_missing", error)
    if result.get("state") == "running":
        return _launched(app, "running_without_bridge", error)
    if not result.get("ok"):
        return _launched(app, "startup_failed", error)
    if port:
        return _wait_ready(app, proc, lambda: _port_open(port), timeout, result.get("action", ""))
    return _launched(app, "bridge_timeout", "%s opened but did not register in %ds" % (app, timeout))


def _launch_max(app, version, timeout, popen):
    if _max_endpoint() is not None:
        return _launched(app, "connected", "3ds Max is already open and connected", ok=True, reused=True, handle="max")
    installed = _autodesk_installed("max")
    if not installed or version and version not in installed:
        return _launched(app, "not_installed", "3ds Max %s is not installed on this machine" % (version or ""))
    if not _max_plugin_installed():
        return _launched(app, "addin_missing", MAX_PLUGIN_ABSENT)
    year = version or max(installed)
    proc = popen([installed[year]], close_fds=True)
    return _wait_ready(app, proc, lambda: _max_endpoint() is not None, timeout, "3ds Max %s opened with MaxMCP" % year)


def _launch_unbridged(app, popen):
    for host_id, name, processes, paths, _port in _CATALOGUE:
        if app not in (host_id, host_id.split("-")[0], name.casefold()):
            continue
        exe = None
        for path in paths:
            base = Path(path)
            if base.is_file():
                exe = base
            elif base.is_dir() and processes:
                exe = next(iter(sorted(base.glob("*/" + processes[0]), reverse=True)), None)
            if exe:
                break
        if exe is None:
            return _launched(app, "not_installed", "%s is not installed on this machine" % name)
        if _running(processes):
            return _launched(app, "bridge_unavailable", "%s is already open; ArchHub has no bridge for it" % name,
                             launched=False)
        proc = popen([str(exe)], close_fds=True)
        return _launched(app, "bridge_unavailable", "%s opened; ArchHub has no bridge for it" % name,
                         launched=True, pid=proc.pid)
    return _launched(app, "unknown_app", "%r is not a program ArchHub knows how to open" % app)


def _launch(app, version, timeout, popen):
    service = {"revit": "revit", "autocad": "acad", "acad": "acad"}.get(app)
    if service:
        return _launch_autodesk(app, service, version, timeout, popen)
    if app in ("max", "3dsmax"):
        return _launch_max("max", version, timeout, popen)
    if app in ("rhino", "blender", *_OFFICE_PROGIDS):
        return _launch_open_host(app, timeout, popen)
    return _launch_unbridged(app, popen)


def launch_host(params: Mapping[str, object], feeds: Mapping[str, object], *, popen=None):
    """Open a program with its ArchHub bridge, or reuse the connected one (an effect: Approve card first)."""
    app = str(params.get("app") or "").strip().casefold()
    version = str(params.get("version") or "").strip()
    profile = str(params.get("profile") or "default").strip().casefold()
    limits = LAUNCH_NODE["params"]
    try:
        timeout = float(params.get("timeout_seconds") or limits["timeout_seconds"])
    except (TypeError, ValueError):
        timeout = limits["timeout_seconds"]
    timeout = max(1.0, min(timeout, limits["max_timeout_seconds"]))
    if not app:
        return _launched(app, "unknown_app", "name the program to open"), "program: unknown_app"
    if profile not in LAUNCH_PROFILES:
        out = _launched(app, "profile_not_approved", "profile %r is not an approved launch profile" % profile)
        return out, "%s: %s" % (app, out["status"])
    key = (app, version)
    with _LAUNCH_LOCK:
        waiter = _LAUNCHING.get(key)
        owner = waiter is None
        if owner:
            waiter = _LAUNCHING[key] = {"done": threading.Event(), "result": None}
    if not owner:   # a launch of this target is already running: share its answer, never a second start
        waiter["done"].wait(timeout + 5.0)
        out = dict(waiter["result"] or _launched(app, "bridge_timeout", "the launch in progress did not finish"))
        out["coalesced"] = True
        return out, "%s: %s" % (app, out["status"])
    out = _launched(app, "startup_failed", "the launch stopped unexpectedly")
    try:
        out = _launch(app, version, timeout, popen or subprocess.Popen)
    except ProcessEnumerationUnavailable:
        out = _launched(app, "startup_failed", "process status is unavailable; nothing was launched")
    except OSError as exc:
        out = _launched(app, "startup_failed", "%s: %s" % (type(exc).__name__, exc))
    finally:
        with _LAUNCH_LOCK:
            waiter["result"] = out
            _LAUNCHING.pop(key, None)
        waiter["done"].set()
    return out, "%s: %s" % (app, out["status"])


ENGINES["host.launch"] = launch_host
