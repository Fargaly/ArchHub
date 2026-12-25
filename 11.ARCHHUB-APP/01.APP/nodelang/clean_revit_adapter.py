"""Discover Revit sessions and use the one signed broker, without a model cache.

Use localhost: the listener's URL reservation rejects 127.0.0.1.
Each session owns its port. Capabilities and approval belong to the graph.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import tempfile
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path
from typing import Mapping

BROKER_PORTS = range(48884, 48900)
BROKER_HOST = "localhost"
_CONNECT_TIMEOUT = 0.15
_PING_TIMEOUT = 2.0
_READ_TIMEOUT = 30.0
_REVIT_WRITE_OPS = {
    "revit.set_parameter_by_name",
    "revit.create_sheets",
    "revit.export_ifc",
    "revit.export_dwg",
    "revit.renumber_rename",
}


class RevitUnreachable(RuntimeError):
    """No Revit session answered, and that is a fact worth recording."""


# Said wherever Revit is offered on a machine that cannot connect it. The
# add-in (bridges/sources/revit_mcp*) now refuses every caller without this
# install's bridge secret (host_bridge_auth.py). Setup registers it per Revit
# year only from a release payload whose custody review is recorded
# (host_broker_installation.py); without that no registration exists here.
REVIT_ADDIN_ABSENT = (
    "Revit connects through the ArchHub Revit add-in, which is not registered "
    "for any Revit year on this machine. Setup registers it only when this "
    "build carries a reviewed add-in for that year; then restart Revit."
)


def revit_addin_years() -> list[str]:
    """Revit years whose per-user Addins folder registers the ArchHub add-in."""
    base = Path(os.environ.get("APPDATA", "")) / "Autodesk" / "Revit" / "Addins"
    years = set()
    for manifest in base.glob("*/*.addin"):
        try:
            text = manifest.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        if "RevitMCP.RevitMCPApp" in text:
            years.add(manifest.parent.name)
    return sorted(years)


class CentralSyncRefused(ValueError):
    """The script syncs to the central model, or saves as one; it was not sent."""


# Syncing to central changes the model for the whole team, so only his own click in Revit does it.
_CENTRAL_SYNC = re.compile(
    r"SynchronizeWithCentral|SynchronizeNow|SynchronizeAndModifySettings|ID_FILE_SAVE_TO_(?:MASTER|CENTRAL)|"
    r"WriteTransmissionData|SaveAsCentral(?!\s*=\s*false\s*[;,}])", re.I)
_CS_TOKEN = re.compile(
    r'(?P<text>\$*"""(?s:.*?)"""|(?:@\$?|\$@)"(?:[^"]|"")*"|\$?"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])+\')|'
    r"(?P<note>//[^\n]*|/\*(?s:.*?)\*/)")
_CS_NESTED_TEXT = re.compile(r'\$@?"+[^"]*\{[^}"]*"')  # $"{f("//")}": where the text ends is unclear
_CS_ESCAPE = re.compile(r"\\(?:u([0-9a-fA-F]{4})|U([0-9a-fA-F]{8})|x([0-9a-fA-F]{1,4}))")
_CS_JOIN = re.compile(r'"\s*\+\s*[$@]*"')


def _unescaped(found) -> str:
    code = int(next(filter(None, found.groups())), 16)
    return chr(code) if code < 0x110000 else ""


def syncs_central(code: str) -> bool:
    """This C# names a sync to central or a save as central. Comments do not count; escaped names and names split
    over joined strings do. A name the script builds in another way passes: the bridge inside Revit must stop that."""
    code = str(code or "")
    if not _CS_NESTED_TEXT.search(code):
        code = _CS_TOKEN.sub(lambda token: " " if token["note"] else token[0], code)
    code = _CS_JOIN.sub("", _CS_ESCAPE.sub(_unescaped, code))
    return bool(_CENTRAL_SYNC.search("".join(c for c in code if unicodedata.category(c) != "Cf")))


def refuse_central_sync(code: str) -> None:
    if syncs_central(code):
        raise CentralSyncRefused("Syncing to the central model is his alone, by his own click in Revit. This script was not "
                                 "run. Remove the sync, or the save as central, and run it again.")


def _call(port: int, route: str, body: Mapping[str, object] | None = None,
          timeout: float = _READ_TIMEOUT) -> dict:
    # The one authenticated client (host_bridge_auth.bridge_request): every
    # route but /ping is signed per request; /ping is identity only.
    from .host_bridge_auth import bridge_request
    if route == "/exec":
        refuse_central_sync((body or {}).get("code"))
    url = "http://%s:%d%s" % (BROKER_HOST, port, route)
    status, answer = bridge_request(url, body, timeout=timeout, sign=route != "/ping")
    if status != 200:
        # A bridge refusal (401 unauthenticated, 403 browser, 503 no secret)
        # carries its reason; callers see it as a status "error".
        answer["status"] = "error"
        answer["http_status"] = status
    return answer


def live_sessions() -> list[dict]:
    """Every Revit session listening right now, newest port last."""
    found: list[dict] = []
    for port in BROKER_PORTS:
        # Ask the socket before asking HTTP. A closed port answers a TCP
        # connect immediately; an HTTP request to one waits out its own
        # timeout first, and sixteen of those turned a one-second read of a
        # live model into a fifty-second one -- all of it spent on ports
        # where nothing was listening.
        probe = socket.socket()
        probe.settimeout(_CONNECT_TIMEOUT)
        try:
            listening = probe.connect_ex((BROKER_HOST, port)) == 0
        except OSError:
            listening = False
        finally:
            probe.close()
        if not listening:
            continue
        try:
            answer = _call(port, "/ping", timeout=_PING_TIMEOUT)
        except (urllib.error.URLError, OSError, ValueError, TimeoutError):
            continue
        if answer.get("status") != "ok":
            continue
        # What a session can be asked about is which document it holds, so
        # discovery reports that rather than leaving every caller to ask
        # again and choose blindly.
        try:
            info = _call(port, "/info", timeout=_PING_TIMEOUT)
        except (urllib.error.URLError, OSError, ValueError, TimeoutError):
            info = {"status": "error"}
        document = info.get("document") if info.get("status") == "ok" else None
        if document is None and info.get("status") == "ok":
            # A title, or nothing. The whole /info dict used to stand in here
            # and carried document_path and username into every status line
            # and onto BABOOM's face (audit 2026-09-06). AutoCAD's /info names
            # its drawing document_name.
            document = (info.get("document_title") or info.get("title") or info.get("doc")
                        or info.get("document_name") or None)
        session = {
            "port": port,
            "pid": answer.get("pid"),
            "revit_version": answer.get("revit_version"),
            "service_version": answer.get("version"),
            "document": document,
        }
        # The AutoCAD broker shares this port range. It names itself on /ping
        # (service "acad-mcp") and its version on /info (acad_version); the
        # title-only document above dropped that dict, so AutoCAD read as
        # absent and was counted as Revit (founder report 2026-09-23).
        service = answer.get("service")
        if isinstance(service, str) and service:
            session["service"] = service
        if service == "acad-mcp" and info.get("status") == "ok" and info.get("acad_version"):
            session["acad_version"] = str(info["acad_version"])
        found.append(session)
    return found


def _session_for(instance: object, sessions: list[dict]) -> dict:
    """Resolve an explicit session, or the single open document.

    Naming a session that is not open is refused rather than silently
    answered by a different model: a read that quietly changes which
    building it describes is worse than a read that fails.
    """
    # The AutoCAD broker lives in the same port range and also reports a
    # document; a Revit read sent there dies in its compiler. Only a
    # session that names its Revit version is a Revit session.
    sessions = [s for s in sessions if s.get("revit_version")]
    if not sessions:
        if not revit_addin_years():
            raise RevitUnreachable(REVIT_ADDIN_ABSENT)
        raise RevitUnreachable(
            "no Revit session is listening on ports %d-%d"
            % (BROKER_PORTS.start, BROKER_PORTS.stop - 1)
        )
    wanted = str(instance or "").strip()
    if not wanted:
        opened = [session for session in sessions if session.get("document")]
        if len(opened) == 1:
            return opened[0]
        if len(opened) > 1:
            raise RevitUnreachable(
                "multiple Revit documents are open; select an explicit session port: %s"
                % ", ".join(str(session["port"]) for session in opened)
            )
        raise RevitUnreachable(
            "%d Revit session(s) are running and none has a document open"
            % len(sessions)
        )
    matches = [session for session in sessions
               if wanted in (str(session["pid"]), str(session["port"]))]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise RevitUnreachable("Revit session identity is ambiguous; select its unique port")
    raise RevitUnreachable(
        "no Revit session matches %r; open sessions are %s"
        % (wanted, ", ".join(str(s["pid"]) for s in sessions))
    )


# The C# each read runs inside Revit. The listener exposes no resource
# routes, so a read is a script that collects elements and leaves a
# JSON-serialisable value in ctx.result. Held here per declared operation
# so that what ArchHub runs inside a live model is readable, in full,
# without opening a DLL.
# IndependentTag.GetTaggedLocalElementIds arrived in the Revit 2022 API; older hosts are refused before the broker.
_NEEDS_REVIT_2022 = frozenset({"revit.list_double_tags", "revit.count_untagged_doors"})

# Every sheet (by element id: sheet numbers can repeat across sheet collections) that shows a view: each viewport
# placement (a legend can sit on many sheets) and the sheet itself.
_SHEETS_OF_VIEWS = """
var placedOn = new Dictionary<long, List<long>>();
foreach (ViewSheet sheetView in new FilteredElementCollector(Doc).OfClass(typeof(ViewSheet))) {
    long sheetKey = global::RevitMCPCore.RevitIds.Of(sheetView.Id);
    placedOn[sheetKey] = new List<long>{ sheetKey };
}
foreach (Viewport vp in new FilteredElementCollector(Doc).OfClass(typeof(Viewport))) {
    long sheetKey = global::RevitMCPCore.RevitIds.Of(vp.SheetId);
    var keys = new List<long>{ global::RevitMCPCore.RevitIds.Of(vp.ViewId) };
    // A dependent view shows the annotations its primary view owns: they count on the dependent's sheet too
    // (whole primary view, not only inside the dependent's crop: QA over-reports rather than marks a sheet clean).
    var placed = Doc.GetElement(vp.ViewId) as View;
    if (placed != null && placed.GetPrimaryViewId() != ElementId.InvalidElementId)
        keys.Add(global::RevitMCPCore.RevitIds.Of(placed.GetPrimaryViewId()));
    foreach (long key in keys) {
        if (!placedOn.ContainsKey(key)) placedOn[key] = new List<long>();
        if (!placedOn[key].Contains(sheetKey)) placedOn[key].Add(sheetKey);
    }
}
List<long> SheetsOf(long viewKey) {
    List<long> found;
    return placedOn.TryGetValue(viewKey, out found) ? new List<long>(found) : new List<long>();
}
"""
_READS: dict[str, str] = {
    "revit.list_doors": """
var col = new FilteredElementCollector(Doc)
    .OfCategory(BuiltInCategory.OST_Doors).WhereElementIsNotElementType();
var rows = new List<Dictionary<string,object>>();
foreach (var e in col) {
    var fi = e as FamilyInstance;
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(e.Id)},
        {"name", e.Name},
        {"family", (fi!=null && fi.Symbol!=null && fi.Symbol.Family!=null)
                   ? fi.Symbol.Family.Name : ""},
        {"level", (e.LevelId!=null && global::RevitMCPCore.RevitIds.Of(e.LevelId)>0
                   && Doc.GetElement(e.LevelId)!=null)
                   ? Doc.GetElement(e.LevelId).Name : ""}
    });
}
result = rows;
""",
    "revit.list_families": """
var col = new FilteredElementCollector(Doc).OfClass(typeof(Family));
var rows = new List<Dictionary<string,object>>();
foreach (Family f in col) {
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(f.Id)},
        {"name", f.Name},
        {"category", (f.FamilyCategory!=null) ? f.FamilyCategory.Name : ""}
    });
}
result = rows;
""",
    "revit.list_levels": """
var col = new FilteredElementCollector(Doc).OfClass(typeof(Level));
var rows = new List<Dictionary<string,object>>();
foreach (Level lv in col) {
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(lv.Id)},
        {"name", lv.Name},
        {"elevation", lv.Elevation}
    });
}
result = rows;
""",
    "revit.list_rooms": """
var col = new FilteredElementCollector(Doc)
    .OfCategory(BuiltInCategory.OST_Rooms).WhereElementIsNotElementType();
var rows = new List<Dictionary<string,object>>();
foreach (var e in col) {
    double area = 0;
    try { var ap = e.get_Parameter(BuiltInParameter.ROOM_AREA);
          if (ap != null) area = ap.AsDouble(); } catch {}
    string num = "";
    try { var np = e.get_Parameter(BuiltInParameter.ROOM_NUMBER);
          if (np != null) num = np.AsString() ?? ""; } catch {}
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(e.Id)},
        {"name", e.Name},
        {"number", num},
        {"area", area}
    });
}
result = rows;
""",
    "revit.get_selection": """
var rows = new List<Dictionary<string,object>>();
foreach (var id in UIDoc.Selection.GetElementIds()) {
    var e = Doc.GetElement(id);
    if (e == null) continue;
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(id)},
        {"name", e.Name},
        {"category", (e.Category!=null) ? e.Category.Name : ""}
    });
}
result = rows;
""",
    "revit.list_sheets": """
var col = new FilteredElementCollector(Doc).OfClass(typeof(ViewSheet));
var rows = new List<Dictionary<string,object>>();
foreach (ViewSheet sh in col) {
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(sh.Id)},
        {"number", sh.SheetNumber},
        {"name", sh.Name}
    });
}
result = rows;
""",
    "revit.list_views": """
var col = new FilteredElementCollector(Doc).OfClass(typeof(View));
var rows = new List<Dictionary<string,object>>();
foreach (View v in col) {
    if (v.IsTemplate) continue;
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(v.Id)},
        {"name", v.Name},
        {"view_type", v.ViewType.ToString()},
        {"is_template", v.IsTemplate}
    });
}
result = rows;
""",
    "revit.list_walls": """
var col = new FilteredElementCollector(Doc)
    .OfCategory(BuiltInCategory.OST_Walls).WhereElementIsNotElementType();
var rows = new List<Dictionary<string,object>>();
foreach (var e in col) {
    var w = e as Wall;
    double len = 0;
    try { var lp = e.get_Parameter(BuiltInParameter.CURVE_ELEM_LENGTH);
          if (lp != null) len = lp.AsDouble(); } catch {}
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(e.Id)},
        {"name", e.Name},
        {"type", (w!=null && w.WallType!=null) ? w.WallType.Name : ""},
        {"length", len},
        {"level", (e.LevelId!=null && global::RevitMCPCore.RevitIds.Of(e.LevelId)>0
                   && Doc.GetElement(e.LevelId)!=null)
                   ? Doc.GetElement(e.LevelId).Name : ""}
    });
}
result = rows;
""",
    "revit.list_warnings": """
var rows = new List<Dictionary<string,object>>();
foreach (var w in Doc.GetWarnings()) {
    rows.Add(new Dictionary<string,object>{
        {"description", w.GetDescriptionText()},
        {"severity", w.GetSeverity().ToString()},
        {"element_count", w.GetFailingElements().Count}
    });
}
result = rows;
""",
    "revit.list_windows": """
var col = new FilteredElementCollector(Doc)
    .OfCategory(BuiltInCategory.OST_Windows).WhereElementIsNotElementType();
var rows = new List<Dictionary<string,object>>();
foreach (var e in col) {
    var fi = e as FamilyInstance;
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(e.Id)},
        {"name", e.Name},
        {"family", (fi!=null && fi.Symbol!=null && fi.Symbol.Family!=null)
                   ? fi.Symbol.Family.Name : ""},
        {"level", (e.LevelId!=null && global::RevitMCPCore.RevitIds.Of(e.LevelId)>0
                   && Doc.GetElement(e.LevelId)!=null)
                   ? Doc.GetElement(e.LevelId).Name : ""}
    });
}
result = rows;
""",
    # Model-audit reads. Every one below was run against a live
    # workshared model before it was written down, because a read that
    # has never met a real project is a guess with a name on it.
    'revit.list_schedules': """
var rows = new List<Dictionary<string,object>>();
foreach (ViewSchedule v in new FilteredElementCollector(Doc).OfClass(typeof(ViewSchedule))) {
    if (v.IsTemplate) continue;
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(v.Id)},
        {"name", v.Name},
        {"is_revision_schedule", v.IsTitleblockRevisionSchedule}
    });
}
result = rows;
""",
    'revit.list_revisions': """
var rows = new List<Dictionary<string,object>>();
foreach (var e in new FilteredElementCollector(Doc).OfCategory(BuiltInCategory.OST_Revisions)) {
    var r = e as Revision;
    if (r == null) continue;
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(r.Id)},
        {"sequence", r.SequenceNumber},
        {"description", r.Description ?? ""},
        {"date", r.RevisionDate ?? ""},
        {"issued", r.Issued},
        {"issued_by", r.IssuedBy ?? ""},
        {"issued_to", r.IssuedTo ?? ""}
    });
}
result = rows;
""",
    'revit.list_grids': """
var rows = new List<Dictionary<string,object>>();
foreach (Grid g in new FilteredElementCollector(Doc).OfClass(typeof(Grid))) {
    rows.Add(new Dictionary<string,object>{ {"id", global::RevitMCPCore.RevitIds.Of(g.Id)}, {"name", g.Name} });
}
result = rows;
""",
    'revit.list_worksets': """
var rows = new List<Dictionary<string,object>>();
foreach (Workset w in new FilteredWorksetCollector(Doc).OfKind(WorksetKind.UserWorkset)) {
    rows.Add(new Dictionary<string,object>{
        {"id", w.Id.IntegerValue},
        {"name", w.Name},
        {"open", w.IsOpen},
        {"editable", w.IsEditable},
        {"owner", w.Owner ?? ""}
    });
}
result = rows;
""",
    'revit.list_links': """
var rows = new List<Dictionary<string,object>>();
foreach (RevitLinkType t in new FilteredElementCollector(Doc).OfClass(typeof(RevitLinkType))) {
    string status = "";
    try { status = t.GetLinkedFileStatus().ToString(); } catch {}
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(t.Id)},
        {"name", t.Name},
        {"status", status},
        {"nested", t.IsNestedLink}
    });
}
result = rows;
""",
    'revit.list_cad_imports': """
var rows = new List<Dictionary<string,object>>();
foreach (CADLinkType t in new FilteredElementCollector(Doc).OfClass(typeof(CADLinkType))) {
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(t.Id)},
        {"name", t.Name},
        {"linked", t.IsExternalFileReference()}
    });
}
foreach (ImportInstance i in new FilteredElementCollector(Doc).OfClass(typeof(ImportInstance))) {
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(i.Id)},
        {"name", i.Category != null ? i.Category.Name : "(import)"},
        {"linked", i.IsLinked}
    });
}
result = rows;
""",
    'revit.list_view_templates': """
var rows = new List<Dictionary<string,object>>();
foreach (View v in new FilteredElementCollector(Doc).OfClass(typeof(View))) {
    if (!v.IsTemplate) continue;
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(v.Id)},
        {"name", v.Name},
        {"view_type", v.ViewType.ToString()}
    });
}
result = rows;
""",
    'revit.list_phases': """
var rows = new List<Dictionary<string,object>>();
foreach (Phase p in Doc.Phases) {
    rows.Add(new Dictionary<string,object>{ {"id", global::RevitMCPCore.RevitIds.Of(p.Id)}, {"name", p.Name} });
}
result = rows;
""",
    'revit.list_design_options': """
var rows = new List<Dictionary<string,object>>();
foreach (DesignOption o in new FilteredElementCollector(Doc).OfClass(typeof(DesignOption))) {
    string setName = "";
    try {
        var sp = o.get_Parameter(BuiltInParameter.OPTION_SET_ID);
        if (sp != null) { var s = Doc.GetElement(sp.AsElementId()); if (s != null) setName = s.Name; }
    } catch {}
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(o.Id)},
        {"name", o.Name},
        {"option_set", setName},
        {"primary", o.IsPrimary}
    });
}
result = rows;
""",
    'revit.list_groups': """
var rows = new List<Dictionary<string,object>>();
foreach (Group g in new FilteredElementCollector(Doc).OfClass(typeof(Group))) {
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(g.Id)},
        {"name", g.Name},
        {"members", g.GetMemberIds().Count}
    });
}
result = rows;
""",
    'revit.list_in_place_families': """
var rows = new List<Dictionary<string,object>>();
foreach (Family f in new FilteredElementCollector(Doc).OfClass(typeof(Family))) {
    if (!f.IsInPlace) continue;
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(f.Id)},
        {"name", f.Name},
        {"category", f.FamilyCategory != null ? f.FamilyCategory.Name : ""}
    });
}
result = rows;
""",
    'revit.list_titleblocks': """
var col = new FilteredElementCollector(Doc)
    .OfCategory(BuiltInCategory.OST_TitleBlocks).WhereElementIsElementType();
var rows = new List<Dictionary<string,object>>();
foreach (var e in col) {
    var s = e as FamilySymbol;
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(e.Id)},
        {"name", e.Name},
        {"family", (s != null && s.Family != null) ? s.Family.Name : ""}
    });
}
result = rows;
""",
    'revit.list_materials': """
var rows = new List<Dictionary<string,object>>();
foreach (Material m in new FilteredElementCollector(Doc).OfClass(typeof(Material))) {
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(m.Id)},
        {"name", m.Name},
        {"material_class", m.MaterialClass ?? ""}
    });
}
result = rows;
""",
    'revit.list_project_parameters': """
var rows = new List<Dictionary<string,object>>();
var it = Doc.ParameterBindings.ForwardIterator();
while (it.MoveNext()) {
    var def = it.Key as Definition;
    if (def == null) continue;
    var b = it.Current as ElementBinding;
    bool instance = (it.Current is InstanceBinding);
    int cats = 0;
    if (b != null && b.Categories != null) { foreach (Category c in b.Categories) { cats++; } }
    rows.Add(new Dictionary<string,object>{
        {"name", def.Name},
        {"binding", instance ? "instance" : "type"},
        {"categories", cats}
    });
}
result = rows;
""",
    'revit.list_views_not_on_sheet': """
var placed = new HashSet<long>();
foreach (var vp in new FilteredElementCollector(Doc).OfClass(typeof(Viewport))) {
    var v = vp as Viewport;
    if (v != null) placed.Add(global::RevitMCPCore.RevitIds.Of(v.ViewId));
}
var rows = new List<Dictionary<string,object>>();
foreach (View v in new FilteredElementCollector(Doc).OfClass(typeof(View))) {
    if (v.IsTemplate) continue;
    if (v.ViewType == ViewType.DrawingSheet) continue;
    if (v.ViewType == ViewType.ProjectBrowser) continue;
    if (v.ViewType == ViewType.SystemBrowser) continue;
    if (placed.Contains(global::RevitMCPCore.RevitIds.Of(v.Id))) continue;
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(v.Id)},
        {"name", v.Name},
        {"view_type", v.ViewType.ToString()}
    });
}
result = rows;
""",
    'revit.list_rooms_unplaced': """
var col = new FilteredElementCollector(Doc)
    .OfCategory(BuiltInCategory.OST_Rooms).WhereElementIsNotElementType();
var rows = new List<Dictionary<string,object>>();
foreach (var e in col) {
    var r = e as SpatialElement;
    double area = 0;
    try { var ap = e.get_Parameter(BuiltInParameter.ROOM_AREA);
          if (ap != null) area = ap.AsDouble(); } catch {}
    bool unplaced = (r == null || r.Location == null || area <= 0);
    if (!unplaced) continue;
    string num = "";
    try { var np = e.get_Parameter(BuiltInParameter.ROOM_NUMBER);
          if (np != null) num = np.AsString() ?? ""; } catch {}
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(e.Id)},
        {"name", e.Name},
        {"number", num},
        {"reason", (r != null && r.Location == null) ? "not placed" : "zero area"}
    });
}
result = rows;
""",
    'revit.count_by_category': """
var tally = new Dictionary<string,int>();
foreach (var e in new FilteredElementCollector(Doc).WhereElementIsNotElementType()) {
    string name = (e.Category != null) ? e.Category.Name : "(no category)";
    if (!tally.ContainsKey(name)) tally[name] = 0;
    tally[name] = tally[name] + 1;
}
var rows = new List<Dictionary<string,object>>();
foreach (var kv in tally) {
    rows.Add(new Dictionary<string,object>{ {"category", kv.Key}, {"count", kv.Value} });
}
result = rows;
""",
    'revit.list_text_notes': """
var rows = new List<Dictionary<string,object>>();
foreach (TextNote t in new FilteredElementCollector(Doc).OfClass(typeof(TextNote))) {
    string owner = "";
    try { var v = Doc.GetElement(t.OwnerViewId); if (v != null) owner = v.Name; } catch {}
    string body = t.Text ?? "";
    if (body.Length > 120) body = body.Substring(0, 120);
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(t.Id)},
        {"view", owner},
        {"text", body.Replace((char)13, (char)32).Replace((char)10, (char)32)}
    });
}
result = rows;
""",
    'revit.list_floors': """
var col = new FilteredElementCollector(Doc)
    .OfCategory(BuiltInCategory.OST_Floors).WhereElementIsNotElementType();
var rows = new List<Dictionary<string,object>>();
foreach (var e in col) {
    double area = 0;
    try { var p = e.get_Parameter(BuiltInParameter.HOST_AREA_COMPUTED);
          if (p != null) area = p.AsDouble(); } catch {}
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(e.Id)},
        {"type", e.Name},
        {"level", (e.LevelId != null && Doc.GetElement(e.LevelId) != null)
                  ? Doc.GetElement(e.LevelId).Name : ""},
        {"area", area}
    });
}
result = rows;
""",
    'revit.list_ceilings': """
var col = new FilteredElementCollector(Doc)
    .OfCategory(BuiltInCategory.OST_Ceilings).WhereElementIsNotElementType();
var rows = new List<Dictionary<string,object>>();
foreach (var e in col) {
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(e.Id)},
        {"type", e.Name},
        {"level", (e.LevelId != null && Doc.GetElement(e.LevelId) != null)
                  ? Doc.GetElement(e.LevelId).Name : ""}
    });
}
result = rows;
""",
    'revit.list_roofs': """
var col = new FilteredElementCollector(Doc)
    .OfCategory(BuiltInCategory.OST_Roofs).WhereElementIsNotElementType();
var rows = new List<Dictionary<string,object>>();
foreach (var e in col) {
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(e.Id)},
        {"type", e.Name},
        {"level", (e.LevelId != null && Doc.GetElement(e.LevelId) != null)
                  ? Doc.GetElement(e.LevelId).Name : ""}
    });
}
result = rows;
""",
    'revit.list_columns': """
var rows = new List<Dictionary<string,object>>();
foreach (var category in new[] { BuiltInCategory.OST_Columns,
                                 BuiltInCategory.OST_StructuralColumns }) {
    foreach (var e in new FilteredElementCollector(Doc)
             .OfCategory(category).WhereElementIsNotElementType()) {
        rows.Add(new Dictionary<string,object>{
            {"id", global::RevitMCPCore.RevitIds.Of(e.Id)},
            {"type", e.Name},
            {"category", e.Category != null ? e.Category.Name : ""},
            {"level", (e.LevelId != null && Doc.GetElement(e.LevelId) != null)
                      ? Doc.GetElement(e.LevelId).Name : ""}
        });
    }
}
result = rows;
""",
    'revit.list_stairs': """
var col = new FilteredElementCollector(Doc)
    .OfCategory(BuiltInCategory.OST_Stairs).WhereElementIsNotElementType();
var rows = new List<Dictionary<string,object>>();
foreach (var e in col) {
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(e.Id)},
        {"type", e.Name},
        {"level", (e.LevelId != null && Doc.GetElement(e.LevelId) != null)
                  ? Doc.GetElement(e.LevelId).Name : ""}
    });
}
result = rows;
""",
    'revit.list_railings': """
var col = new FilteredElementCollector(Doc)
    .OfCategory(BuiltInCategory.OST_StairsRailing).WhereElementIsNotElementType();
var rows = new List<Dictionary<string,object>>();
foreach (var e in col) {
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(e.Id)},
        {"type", e.Name},
        {"level", (e.LevelId != null && Doc.GetElement(e.LevelId) != null)
                  ? Doc.GetElement(e.LevelId).Name : ""}
    });
}
result = rows;
""",
    'revit.list_curtain_walls': """
var rows = new List<Dictionary<string,object>>();
foreach (var e in new FilteredElementCollector(Doc)
         .OfCategory(BuiltInCategory.OST_Walls).WhereElementIsNotElementType()) {
    var wall = e as Wall;
    if (wall == null || wall.WallType == null) continue;
    if (wall.WallType.Kind != WallKind.Curtain) continue;
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(e.Id)},
        {"type", wall.WallType.Name},
        {"level", (e.LevelId != null && Doc.GetElement(e.LevelId) != null)
                  ? Doc.GetElement(e.LevelId).Name : ""}
    });
}
result = rows;
""",
    'revit.list_wall_types': """
var rows = new List<Dictionary<string,object>>();
foreach (WallType t in new FilteredElementCollector(Doc).OfClass(typeof(WallType))) {
    double width = 0;
    try { width = t.Width; } catch {}
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(t.Id)},
        {"name", t.Name},
        {"kind", t.Kind.ToString()},
        {"width", width}
    });
}
result = rows;
""",
    'revit.list_areas': """
var col = new FilteredElementCollector(Doc)
    .OfCategory(BuiltInCategory.OST_Areas).WhereElementIsNotElementType();
var rows = new List<Dictionary<string,object>>();
foreach (var e in col) {
    double area = 0;
    try { var p = e.get_Parameter(BuiltInParameter.ROOM_AREA);
          if (p != null) area = p.AsDouble(); } catch {}
    string scheme = "";
    try {
        var a = e as Area;
        if (a != null && a.AreaScheme != null) scheme = a.AreaScheme.Name;
    } catch {}
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(e.Id)},
        {"name", e.Name},
        {"scheme", scheme},
        {"area", area}
    });
}
result = rows;
""",
    'revit.list_line_styles': """
var rows = new List<Dictionary<string,object>>();
var lines = Doc.Settings.Categories.get_Item(BuiltInCategory.OST_Lines);
if (lines != null) {
    foreach (Category c in lines.SubCategories) {
        rows.Add(new Dictionary<string,object>{
            {"id", global::RevitMCPCore.RevitIds.Of(c.Id)},
            {"name", c.Name},
            {"line_weight", c.GetLineWeight(GraphicsStyleType.Projection) ?? 0}
        });
    }
}
result = rows;
""",
    'revit.list_sheet_revisions': """
var rows = new List<Dictionary<string,object>>();
foreach (ViewSheet s in new FilteredElementCollector(Doc).OfClass(typeof(ViewSheet))) {
    if (s.IsTemplate) continue;
    var ids = s.GetAllRevisionIds();
    var names = new List<string>();
    foreach (var id in ids) {
        var r = Doc.GetElement(id) as Revision;
        if (r != null) names.Add(r.SequenceNumber + ":" + (r.Description ?? ""));
    }
    rows.Add(new Dictionary<string,object>{
        {"sheet", s.SheetNumber},
        {"name", s.Name},
        {"revision_count", ids.Count},
        {"revisions", string.Join(" | ", names)}
    });
}
result = rows;
""",
    'revit.list_view_filters': """
var rows = new List<Dictionary<string,object>>();
foreach (ParameterFilterElement f in new FilteredElementCollector(Doc)
         .OfClass(typeof(ParameterFilterElement))) {
    int categories = 0;
    try { foreach (var c in f.GetCategories()) { categories++; } } catch {}
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(f.Id)},
        {"name", f.Name},
        {"categories", categories}
    });
}
result = rows;
""",
    'revit.list_scope_boxes': """
var col = new FilteredElementCollector(Doc)
    .OfCategory(BuiltInCategory.OST_VolumeOfInterest).WhereElementIsNotElementType();
var rows = new List<Dictionary<string,object>>();
foreach (var e in col) {
    rows.Add(new Dictionary<string,object>{ {"id", global::RevitMCPCore.RevitIds.Of(e.Id)}, {"name", e.Name} });
}
result = rows;
""",
    'revit.list_reference_planes': """
var rows = new List<Dictionary<string,object>>();
foreach (ReferencePlane p in new FilteredElementCollector(Doc)
         .OfClass(typeof(ReferencePlane))) {
    string owner = "";
    try { var v = Doc.GetElement(p.OwnerViewId); if (v != null) owner = v.Name; } catch {}
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(p.Id)},
        {"name", p.Name},
        {"view", owner}
    });
}
result = rows;
""",
    'revit.list_door_types': """
var col = new FilteredElementCollector(Doc)
    .OfCategory(BuiltInCategory.OST_Doors).WhereElementIsElementType();
var rows = new List<Dictionary<string,object>>();
foreach (var e in col) {
    var s = e as FamilySymbol;
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(e.Id)},
        {"type", e.Name},
        {"family", (s != null && s.Family != null) ? s.Family.Name : ""}
    });
}
result = rows;
""",
    'revit.list_window_types': """
var col = new FilteredElementCollector(Doc)
    .OfCategory(BuiltInCategory.OST_Windows).WhereElementIsElementType();
var rows = new List<Dictionary<string,object>>();
foreach (var e in col) {
    var s = e as FamilySymbol;
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(e.Id)},
        {"type", e.Name},
        {"family", (s != null && s.Family != null) ? s.Family.Name : ""}
    });
}
result = rows;
""",
    'revit.list_generic_models': """
var col = new FilteredElementCollector(Doc)
    .OfCategory(BuiltInCategory.OST_GenericModel).WhereElementIsNotElementType();
var rows = new List<Dictionary<string,object>>();
foreach (var e in col) {
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(e.Id)},
        {"type", e.Name},
        {"level", (e.LevelId != null && Doc.GetElement(e.LevelId) != null)
                  ? Doc.GetElement(e.LevelId).Name : ""}
    });
}
result = rows;
""",
    'revit.list_furniture': """
var rows = new List<Dictionary<string,object>>();
foreach (var category in new[] { BuiltInCategory.OST_Furniture,
                                 BuiltInCategory.OST_Casework,
                                 BuiltInCategory.OST_SpecialityEquipment }) {
    foreach (var e in new FilteredElementCollector(Doc)
             .OfCategory(category).WhereElementIsNotElementType()) {
        rows.Add(new Dictionary<string,object>{
            {"id", global::RevitMCPCore.RevitIds.Of(e.Id)},
            {"type", e.Name},
            {"category", e.Category != null ? e.Category.Name : ""}
        });
    }
}
result = rows;
""",
    'revit.list_dimensions': _SHEETS_OF_VIEWS + """
var rows = new List<Dictionary<string,object>>();
foreach (Dimension d in new FilteredElementCollector(Doc).OfClass(typeof(Dimension))) {
    string owner = "";
    try { var v = Doc.GetElement(d.OwnerViewId); if (v != null) owner = v.Name; } catch {}
    string over = "";
    try { over = d.ValueOverride ?? ""; } catch {}
    // A multi-segment string keeps its overrides on the segments.
    try { foreach (DimensionSegment s in d.Segments) if (!string.IsNullOrEmpty(s.ValueOverride)) over = s.ValueOverride; } catch {}
    long viewId = global::RevitMCPCore.RevitIds.Of(d.OwnerViewId);
    rows.Add(new Dictionary<string,object>{
        {"id", global::RevitMCPCore.RevitIds.Of(d.Id)},
        {"view", owner},
        {"view_id", viewId},
        {"sheet_ids", SheetsOf(viewId)},
        {"type", d.Name},
        {"overridden", over.Length > 0}
    });
}
result = rows;
""",
    # Two or more tags of one tag category on one element of this model in one view, with every sheet showing that view.
    'revit.list_double_tags': _SHEETS_OF_VIEWS + """
var groups = new Dictionary<string, List<long>>();
var heads = new Dictionary<string, Dictionary<string,object>>();
void Add(ElementId viewId, ElementId hostId, Element tag) {
    if (viewId == null || hostId == null || viewId == ElementId.InvalidElementId || hostId == ElementId.InvalidElementId) return;
    long view = global::RevitMCPCore.RevitIds.Of(viewId), host = global::RevitMCPCore.RevitIds.Of(hostId);
    string tagCategory = tag.Category != null ? tag.Category.Name : "";
    string key = view + "|" + host + "|" + tagCategory;
    if (!groups.ContainsKey(key)) {
        groups[key] = new List<long>();
        var v = Doc.GetElement(viewId) as View;
        var h = Doc.GetElement(hostId);
        heads[key] = new Dictionary<string,object>{
            {"view_id", view}, {"view", v != null ? v.Name : ""}, {"sheet_ids", SheetsOf(view)},
            {"host_id", host}, {"host_category", (h != null && h.Category != null) ? h.Category.Name : ""},
            {"tag_category", tagCategory}
        };
    }
    groups[key].Add(global::RevitMCPCore.RevitIds.Of(tag.Id));
}
foreach (Element e in new FilteredElementCollector(Doc).OfClass(typeof(IndependentTag))) {
    var t = e as IndependentTag;
    if (t == null) continue;
    foreach (var host in t.GetTaggedLocalElementIds()) Add(t.OwnerViewId, host, t);
}
foreach (Element e in new FilteredElementCollector(Doc).OfClass(typeof(SpatialElementTag))) {
    var rt = e as Autodesk.Revit.DB.Architecture.RoomTag;
    if (rt != null) { Add(rt.OwnerViewId, rt.TaggedLocalRoomId, rt); continue; }
    var at = e as AreaTag;
    if (at != null) { if (at.Area != null) Add(at.OwnerViewId, at.Area.Id, at); continue; }
    var st = e as Autodesk.Revit.DB.Mechanical.SpaceTag;
    if (st != null && st.Space != null) Add(st.OwnerViewId, st.Space.Id, st);
}
var rows = new List<Dictionary<string,object>>();
foreach (var pair in groups) {
    if (pair.Value.Count < 2) continue;
    var row = heads[pair.Key];
    row["tag_ids"] = pair.Value;
    row["count"] = pair.Value.Count;
    rows.Add(row);
}
result = rows;
""",
    # Floor plans placed on sheets: doors seen in the view that no door tag (or multi-category tag) in that view names.
    'revit.count_untagged_doors': """
var rows = new List<Dictionary<string,object>>();
foreach (Viewport vp in new FilteredElementCollector(Doc).OfClass(typeof(Viewport))) {
    var v = Doc.GetElement(vp.ViewId) as View;
    var sh = Doc.GetElement(vp.SheetId) as ViewSheet;
    if (v == null || sh == null || v.IsTemplate || v.ViewType != ViewType.FloorPlan) continue;
    // The collector can return elements outside the crop; only what lies inside an active crop is on the sheet.
    BoundingBoxXYZ crop = v.CropBoxActive ? v.CropBox : null;
    Func<XYZ,bool> shown = p => {
        if (crop == null) return true;
        if (p == null) return false;
        var q = crop.Transform.Inverse.OfPoint(p);
        return q.X >= crop.Min.X && q.X <= crop.Max.X && q.Y >= crop.Min.Y && q.Y <= crop.Max.Y;
    };
    var tagged = new HashSet<long>();
    foreach (Element e in new FilteredElementCollector(Doc, v.Id).OfClass(typeof(IndependentTag))) {
        var t = e as IndependentTag;
        if (t == null || t.Category == null || !shown(t.TagHeadPosition)) continue;
        var bic = (BuiltInCategory)global::RevitMCPCore.RevitIds.Of(t.Category.Id);
        if (bic != BuiltInCategory.OST_DoorTags && bic != BuiltInCategory.OST_MultiCategoryTags) continue;
        foreach (var id in t.GetTaggedLocalElementIds()) tagged.Add(global::RevitMCPCore.RevitIds.Of(id));
    }
    int doors = 0;
    var untagged = new List<long>();
    foreach (Element d in new FilteredElementCollector(Doc, v.Id).OfCategory(BuiltInCategory.OST_Doors).WhereElementIsNotElementType()) {
        var at = d.Location as LocationPoint;
        if (!shown(at != null ? at.Point : null)) continue;
        doors++;
        long id = global::RevitMCPCore.RevitIds.Of(d.Id);
        if (!tagged.Contains(id)) untagged.Add(id);
    }
    rows.Add(new Dictionary<string,object>{
        {"sheet_id", global::RevitMCPCore.RevitIds.Of(sh.Id)}, {"sheet_number", sh.SheetNumber}, {"sheet_name", sh.Name},
        {"view_id", global::RevitMCPCore.RevitIds.Of(v.Id)}, {"view", v.Name},
        {"doors", doors}, {"untagged", untagged.Count}, {"untagged_ids", untagged}
    });
}
result = rows;
""",
    'revit.list_legends': """
var rows = new List<Dictionary<string,object>>();
foreach (View v in new FilteredElementCollector(Doc).OfClass(typeof(View))) {
    if (v.IsTemplate) continue;
    if (v.ViewType != ViewType.Legend) continue;
    rows.Add(new Dictionary<string,object>{ {"id", global::RevitMCPCore.RevitIds.Of(v.Id)}, {"name", v.Name} });
}
result = rows;
""",
}


TITLE_BLOCK_READBACK = """
Doc.Regenerate();
bool matches = false;
foreach (Element block in new FilteredElementCollector(Doc).OwnedByView(sheet.Id).OfCategory(BuiltInCategory.OST_TitleBlocks).WhereElementIsNotElementType())
    if (block.GetTypeId() == tb) { matches = true; break; }
if (!matches) throw new InvalidOperationException("Created sheet has a different title block.");
"""


def title_block_lookup(selected, *, first_if_unset=False):
    lookup = "ElementId tb = ElementId.InvalidElementId;"
    symbols = "new FilteredElementCollector(Doc).OfCategory(BuiltInCategory.OST_TitleBlocks).OfClass(typeof(FamilySymbol))"
    if not selected:
        return lookup + (" foreach (Element e in %s) { tb = e.Id; break; }" % symbols if first_if_unset else "")
    return lookup + """
string wanted = %s;
foreach (FamilySymbol symbol in %s) {
    if (symbol.Name != wanted && symbol.FamilyName != wanted && symbol.FamilyName + " : " + symbol.Name != wanted) continue;
    if (tb != ElementId.InvalidElementId) throw new InvalidOperationException("Ambiguous title block: " + wanted);
    tb = symbol.Id;
}
if (tb == ElementId.InvalidElementId) throw new InvalidOperationException("Title block is not loaded: " + wanted);
""" % (_cs_string(selected), symbols)


def _cs_string(value: object) -> str:
    return json.dumps("" if value is None else str(value))


# ---------------------------------------------------------------------------
# Geometry verbs, folded from bimwright rvt-mcp (Apache-2.0, toolset
# "geometry", src/shared/Handlers/Geometry + Workflows/ClashDetectionHandler,
# upstream 4affa2aaae3f6e7b798d1067ce7e324ad92f0f91). Copyright the bimwright
# authors; licence text in ../15.RELEASES/windows/licenses/
# bimwright-rvt-mcp-Apache-2.0.txt. Modified: re-written as scripts for the
# one signed /exec broker (no second server, no named pipe), metric in and out.
#
# Each script = _GEO_PRELUDE + declarations built from checked arguments (data
# only, every value a C# literal) + a fixed body. Ids go through the one helper
# in the broker Core (RevitMCPCore.RevitIds, compiled per Revit year).
_GEO_PRELUDE = r"""
const double FT = 0.3048;
Func<ElementId,long> idv = global::RevitMCPCore.RevitIds.Of;
Func<long,ElementId> eid = global::RevitMCPCore.RevitIds.Id;
Func<XYZ,double[]> pt = gp => new double[] { Math.Round(gp.X * FT, 4), Math.Round(gp.Y * FT, 4), Math.Round(gp.Z * FT, 4) };
Func<double,double,double,XYZ> xyz = (gx, gy, gz) => new XYZ(gx / FT, gy / FT, gz / FT);
Func<string,ViewDetailLevel> detail = gs => { ViewDetailLevel gd; return Enum.TryParse(gs, true, out gd) ? gd : ViewDetailLevel.Medium; };
Func<Category,string,bool> isCategory = (gcat, gn) => gcat != null && (gcat.Name == gn || ((BuiltInCategory)idv(gcat.Id)).ToString() == gn);
List<Solid> SolidsOf(GeometryElement gge, List<Solid> gacc) {
    if (gge == null) return gacc;
    foreach (GeometryObject go in gge) {
        var gsol = go as Solid;
        if (gsol != null && gsol.Faces.Size > 0) gacc.Add(gsol);
        var ginst = go as GeometryInstance;
        if (ginst != null) SolidsOf(ginst.GetInstanceGeometry(), gacc);
    }
    return gacc;
}
Func<Element,ViewDetailLevel,List<Solid>> solids = (gel, glvl) =>
    SolidsOf(gel.get_Geometry(new Options { DetailLevel = glvl, ComputeReferences = true }), new List<Solid>());
Func<Element,View,BoundingBoxXYZ> box = (gel, gview) => gel.get_BoundingBox(gview);
var missing = new List<long>();
"""


def _ids(arguments: Mapping[str, object], *keys: str) -> list[int]:
    """Element ids from rows ({"id": n}) or plain numbers; anything else is refused."""
    found: list[int] = []
    for key in keys or ("elements", "element_ids"):
        value = arguments.get(key)
        if value in (None, ""):
            continue
        for row in value if isinstance(value, (list, tuple)) else [value]:
            raw = row.get("id") if isinstance(row, Mapping) else row
            if isinstance(raw, bool):
                raise ValueError("element id must be a number, not %r" % (raw,))
            try:
                found.append(int(str(raw).strip()))
            except (TypeError, ValueError):
                raise ValueError("element id must be a number, not %r" % (raw,)) from None
    return found


def _num(arguments: Mapping[str, object], key: str, default: float | None = None) -> float:
    value = arguments.get(key, default)
    if value in (None, ""):
        if default is None:
            raise ValueError("%s is required" % key)
        value = default
    if isinstance(value, bool):
        raise ValueError("%s must be a number" % key)
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")):
        raise ValueError("%s must be a finite number" % key)
    return number


def _cs_double(value: float) -> str:
    return repr(float(value))  # finite only (_num); "1e-05" is a valid C# double literal


def _cs_strings(values: object) -> str:
    if isinstance(values, str):
        values = [part.strip() for part in values.split(",")]
    items = [_cs_string(v) for v in (values or []) if str(v).strip()]
    return "new string[] { %s }" % ", ".join(items)


def _cs_longs(values: list[int]) -> str:
    return "new long[] { %s }" % ", ".join("%dL" % v for v in values)


def _flag(arguments: Mapping[str, object], key: str, default: bool = False) -> str:
    value = arguments.get(key, default)
    if isinstance(value, str):
        value = value.strip().lower() in ("1", "true", "yes", "on")
    return "true" if bool(value) else "false"


def _choice(arguments: Mapping[str, object], key: str, allowed: tuple[str, ...]) -> str:
    value = str(arguments.get(key) or allowed[0]).strip().lower()
    if value not in allowed:
        raise ValueError("%s must be one of %s" % (key, ", ".join(allowed)))
    return _cs_string(value)


def _view_decl(arguments: Mapping[str, object], key: str = "view_id") -> str:
    ids = _ids(arguments, key)
    return "long viewId = %dL;\nView view = viewId > 0 ? Doc.GetElement(eid(viewId)) as View : null;\n" % (
        ids[0] if ids else -1)


def _geo_bounding_box(a):
    ids = _ids(a)
    if not ids:
        raise ValueError("elements are required")
    return "var ids = %s;\n%sbool withTransform = %s;\n" % (_cs_longs(ids), _view_decl(a), _flag(a, "include_transform")) + r"""
var rows = new List<Dictionary<string,object>>();
foreach (var id in ids) {
    var el = Doc.GetElement(eid(id));
    if (el == null) { missing.Add(id); continue; }
    var bb = box(el, view);
    if (bb == null) { rows.Add(new Dictionary<string,object>{ {"id", id}, {"name", el.Name}, {"bounding_box", null} }); continue; }
    var row = new Dictionary<string,object>{
        {"id", id}, {"name", el.Name},
        {"category", el.Category != null ? el.Category.Name : ""},
        {"min_m", pt(bb.Min)}, {"max_m", pt(bb.Max)},
        {"size_m", new double[] { Math.Round((bb.Max.X - bb.Min.X) * FT, 4), Math.Round((bb.Max.Y - bb.Min.Y) * FT, 4), Math.Round((bb.Max.Z - bb.Min.Z) * FT, 4) }}
    };
    if (withTransform && bb.Transform != null)
        row["transform"] = new Dictionary<string,object>{ {"origin_m", pt(bb.Transform.Origin)},
            {"basis_x", new double[] { bb.Transform.BasisX.X, bb.Transform.BasisX.Y, bb.Transform.BasisX.Z }},
            {"basis_y", new double[] { bb.Transform.BasisY.X, bb.Transform.BasisY.Y, bb.Transform.BasisY.Z }} };
    rows.Add(row);
}
result = new Dictionary<string,object>{ {"elements", rows}, {"missing", missing} };
"""


def _geo_geometry(a):
    ids = _ids(a)
    if not ids:
        raise ValueError("elements are required")
    limit = int(_num(a, "sample_limit", 20))
    if not 0 <= limit <= 500:
        raise ValueError("sample_limit must be 0-500")
    return "var ids = %s;\nvar lvl = detail(%s);\nbool samples = %s;\nint sampleLimit = %d;\n" % (
        _cs_longs(ids), _cs_string(a.get("detail_level") or "Medium"), _flag(a, "include_samples"), limit) + r"""
var rows = new List<Dictionary<string,object>>();
foreach (var id in ids) {
    var el = Doc.GetElement(eid(id));
    if (el == null) { missing.Add(id); continue; }
    var ss = solids(el, lvl);
    int faces = 0, edges = 0; double volume = 0, area = 0;
    var points = new List<double[]>();
    foreach (var s in ss) {
        faces += s.Faces.Size; edges += s.Edges.Size; volume += s.Volume;
        foreach (Face f in s.Faces) area += f.Area;
        if (samples) foreach (Edge e in s.Edges) {
            if (points.Count >= sampleLimit) break;
            points.Add(pt(e.AsCurve().GetEndPoint(0)));
        }
    }
    var row = new Dictionary<string,object>{
        {"id", id}, {"name", el.Name}, {"category", el.Category != null ? el.Category.Name : ""},
        {"solids", ss.Count}, {"faces", faces}, {"edges", edges},
        {"volume_m3", Math.Round(volume * FT * FT * FT, 6)}, {"area_m2", Math.Round(area * FT * FT, 6)}
    };
    var loc = el.Location as LocationPoint;
    if (loc != null) row["location_m"] = pt(loc.Point);
    var lc = el.Location as LocationCurve;
    if (lc != null) { row["start_m"] = pt(lc.Curve.GetEndPoint(0)); row["end_m"] = pt(lc.Curve.GetEndPoint(1)); row["length_m"] = Math.Round(lc.Curve.Length * FT, 4); }
    if (samples) row["samples_m"] = points;
    rows.Add(row);
}
result = new Dictionary<string,object>{ {"elements", rows}, {"missing", missing} };
"""


def _geo_distance(a):
    first, second = _ids(a, "element_id_1"), _ids(a, "element_id_2")
    if len(first) != 1 or len(second) != 1:
        raise ValueError("element_id_1 and element_id_2 each name one element")
    return "long idA = %dL, idB = %dL;\nstring strategy = %s;\n" % (
        first[0], second[0], _choice(a, "strategy", ("bbox", "location"))) + r"""
var ea = Doc.GetElement(eid(idA)); var eb = Doc.GetElement(eid(idB));
if (ea == null || eb == null) throw new Exception("element not found: " + (ea == null ? idA : idB));
Func<Element,XYZ> anchor = el => {
    var lp = el.Location as LocationPoint; if (lp != null) return lp.Point;
    var lc = el.Location as LocationCurve; if (lc != null) return lc.Curve.Evaluate(0.5, true);
    var b = el.get_BoundingBox(null); return b == null ? null : (b.Min + b.Max) / 2;
};
double d; string used = strategy;
var ba = ea.get_BoundingBox(null); var bbx = eb.get_BoundingBox(null);
if (strategy == "bbox" && ba != null && bbx != null) {
    double dx = Math.Max(0, Math.Max(ba.Min.X - bbx.Max.X, bbx.Min.X - ba.Max.X));
    double dy = Math.Max(0, Math.Max(ba.Min.Y - bbx.Max.Y, bbx.Min.Y - ba.Max.Y));
    double dz = Math.Max(0, Math.Max(ba.Min.Z - bbx.Max.Z, bbx.Min.Z - ba.Max.Z));
    d = Math.Sqrt(dx * dx + dy * dy + dz * dz);
} else {
    var pa = anchor(ea); var pb = anchor(eb);
    if (pa == null || pb == null) throw new Exception("an element has no location or bounding box");
    d = pa.DistanceTo(pb); used = "location";
}
result = new Dictionary<string,object>{ {"element_id_1", idA}, {"element_id_2", idB}, {"strategy", used}, {"distance_m", Math.Round(d * FT, 4)} };
"""


def _geo_clash(a):
    max_pairs, max_results = int(_num(a, "max_pairs", 1000)), int(_num(a, "max_results", 100))
    if not (1 <= max_pairs <= 100000 and 1 <= max_results <= 10000):
        raise ValueError("max_pairs 1-100000 and max_results 1-10000")
    cats_a, cats_b = _cs_strings(a.get("categories_a")), _cs_strings(a.get("categories_b"))
    if cats_a.endswith("{  }") or cats_b.endswith("{  }"):
        raise ValueError("categories_a and categories_b are required")
    return "var catsA = %s;\nvar catsB = %s;\n%sstring strategy = %s;\nint maxPairs = %d, maxResults = %d;\n" % (
        cats_a, cats_b, _view_decl(a), _choice(a, "strategy", ("bbox_then_solid", "bbox")),
        max_pairs, max_results) + r"""
Func<string[],List<Element>> pick = names => {
    var col = view != null ? new FilteredElementCollector(Doc, view.Id) : new FilteredElementCollector(Doc);
    return col.WhereElementIsNotElementType().Where(e => names.Any(n => isCategory(e.Category, n))).ToList();
};
var A = pick(catsA); var B = pick(catsB);
var clashes = new List<Dictionary<string,object>>(); int tested = 0; bool truncated = false;
foreach (var ea in A) {
    var ba = ea.get_BoundingBox(null); if (ba == null) continue;
    var filter = new BoundingBoxIntersectsFilter(new Outline(ba.Min, ba.Max));
    foreach (var eb in B) {
        if (idv(eb.Id) == idv(ea.Id)) continue;
        if (catsA.SequenceEqual(catsB) && idv(eb.Id) < idv(ea.Id)) continue;
        if (!filter.PassesFilter(eb)) continue;
        if (++tested > maxPairs) { truncated = true; break; }
        double overlap = -1;
        if (strategy == "bbox_then_solid") {
            overlap = 0;
            foreach (var sa in solids(ea, ViewDetailLevel.Medium)) foreach (var sb in solids(eb, ViewDetailLevel.Medium)) {
                try { var i = BooleanOperationsUtils.ExecuteBooleanOperation(sa, sb, BooleanOperationsType.Intersect); if (i != null) overlap += i.Volume; } catch {}
            }
            if (overlap <= 1e-9) continue;
        }
        clashes.Add(new Dictionary<string,object>{ {"element_a", idv(ea.Id)}, {"category_a", ea.Category.Name},
            {"element_b", idv(eb.Id)}, {"category_b", eb.Category.Name},
            {"overlap_m3", overlap < 0 ? (object)null : Math.Round(overlap * FT * FT * FT, 6)} });
        if (clashes.Count >= maxResults) { truncated = true; break; }
    }
    if (truncated) break;
}
result = new Dictionary<string,object>{ {"strategy", strategy}, {"pairs_tested", Math.Min(tested, maxPairs)}, {"clashes", clashes}, {"truncated", truncated} };
"""


def _geo_raycast(a):
    view_ids = _ids(a, "view3d_id")
    if len(view_ids) != 1:
        raise ValueError("view3d_id names one 3D view")
    coords = [_num(a, k) for k in ("x", "y", "z", "dir_x", "dir_y", "dir_z")]
    if not any(coords[3:]):
        raise ValueError("the direction must not be zero")
    return "long view3dId = %dL;\nvar origin = xyz(%s, %s, %s);\nvar dir = new XYZ(%s, %s, %s).Normalize();\nvar cats = %s;\ndouble maxDistance = %s;\n" % (
        view_ids[0], *(_cs_double(c) for c in coords), _cs_strings(a.get("categories")),
        _cs_double(_num(a, "max_distance", 1000.0))) + r"""
var v3 = Doc.GetElement(eid(view3dId)) as View3D;
if (v3 == null) throw new Exception("view3d_id is not a 3D view");
var ri = new ReferenceIntersector(v3) { FindReferencesInRevitLinks = false };
var hits = ri.Find(origin, dir).Where(h => h.Proximity * FT <= maxDistance).OrderBy(h => h.Proximity);
foreach (var h in hits) {
    var el = Doc.GetElement(h.GetReference().ElementId);
    if (el == null) continue;
    if (cats.Length > 0 && !cats.Any(n => isCategory(el.Category, n))) continue;
    result = new Dictionary<string,object>{ {"hit", true}, {"id", idv(el.Id)}, {"name", el.Name},
        {"category", el.Category != null ? el.Category.Name : ""}, {"distance_m", Math.Round(h.Proximity * FT, 4)},
        {"point_m", pt(h.GetReference().GlobalPoint)} };
    break;
}
if (result == null) result = new Dictionary<string,object>{ {"hit", false} };
"""


def _geo_in_volume(a):
    limit = int(_num(a, "limit", 200))
    if not 1 <= limit <= 10000:
        raise ValueError("limit must be 1-10000")
    rooms = _ids(a, "room_id")
    volume = a.get("volume") or {}
    if rooms:
        bounds = "Outline outline = null;\nlong roomId = %dL;\n" % rooms[0]
    elif isinstance(volume, Mapping) and volume.get("min") and volume.get("max"):
        lo = [float(v) for v in volume["min"]][:3]
        hi = [float(v) for v in volume["max"]][:3]
        if len(lo) != 3 or len(hi) != 3:
            raise ValueError("volume min and max are [x, y, z] in metres")
        bounds = "Outline outline = new Outline(xyz(%s, %s, %s), xyz(%s, %s, %s));\nlong roomId = -1L;\n" % tuple(
            _cs_double(v) for v in (*map(min, lo, hi), *map(max, lo, hi)))
    else:
        raise ValueError("give room_id or volume {min:[x,y,z], max:[x,y,z]} in metres")
    return bounds + "var cats = %s;\n%sstring match = %s;\nint limit = %d;\n" % (
        _cs_strings(a.get("categories")), _view_decl(a), _choice(a, "match", ("intersects", "inside")), limit) + r"""
if (outline == null) {
    var room = Doc.GetElement(eid(roomId));
    var rb = room == null ? null : room.get_BoundingBox(null);
    if (rb == null) throw new Exception("room_id has no bounding box");
    outline = new Outline(rb.Min, rb.Max);
}
ElementFilter f = match == "inside" ? (ElementFilter)new BoundingBoxIsInsideFilter(outline) : new BoundingBoxIntersectsFilter(outline);
var col = view != null ? new FilteredElementCollector(Doc, view.Id) : new FilteredElementCollector(Doc);
var rows = new List<Dictionary<string,object>>(); bool truncated = false;
foreach (var el in col.WhereElementIsNotElementType().WherePasses(f)) {
    if (el.Category == null || (cats.Length > 0 && !cats.Any(n => isCategory(el.Category, n)))) continue;
    if (rows.Count >= limit) { truncated = true; break; }
    rows.Add(new Dictionary<string,object>{ {"id", idv(el.Id)}, {"name", el.Name}, {"category", el.Category.Name} });
}
result = new Dictionary<string,object>{ {"match", match}, {"min_m", pt(outline.MinimumPoint)}, {"max_m", pt(outline.MaximumPoint)}, {"elements", rows}, {"truncated", truncated} };
"""


def _geo_measure(kind: str):
    def build(a):
        ids = _ids(a)
        if not ids:
            raise ValueError("elements are required")
        return "var ids = %s;\nvar lvl = detail(%s);\nbool wantVolume = %s;\n" % (
            _cs_longs(ids), _cs_string(a.get("detail_level") or "Medium"),
            "true" if kind == "volume" else "false") + r"""
var rows = new List<Dictionary<string,object>>(); double total = 0;
foreach (var id in ids) {
    var el = Doc.GetElement(eid(id));
    if (el == null) { missing.Add(id); continue; }
    double v = 0;
    foreach (var s in solids(el, lvl)) {
        if (wantVolume) v += s.Volume;
        else foreach (Face f in s.Faces) v += f.Area;
    }
    v = wantVolume ? v * FT * FT * FT : v * FT * FT;
    total += v;
    rows.Add(new Dictionary<string,object>{ {"id", id}, {"name", el.Name}, {wantVolume ? "volume_m3" : "area_m2", Math.Round(v, 6)} });
}
result = new Dictionary<string,object>{ {"elements", rows}, {wantVolume ? "total_volume_m3" : "total_area_m2", Math.Round(total, 6)}, {"missing", missing} };
"""
    return build


def _geo_project(a):
    ids = _ids(a, "element_id")
    if len(ids) != 1:
        raise ValueError("element_id names one element")
    face = int(_num(a, "face_index", 0))
    if face < 0:
        raise ValueError("face_index must be 0 or more")
    return "long id = %dL;\nvar p = xyz(%s, %s, %s);\nint faceIndex = %d;\nvar lvl = detail(%s);\n" % (
        ids[0], *(_cs_double(_num(a, k)) for k in ("x", "y", "z")), face,
        _cs_string(a.get("detail_level") or "Medium")) + r"""
var el = Doc.GetElement(eid(id));
if (el == null) throw new Exception("element not found: " + id);
var faces = new List<Face>();
foreach (var s in solids(el, lvl)) foreach (Face f in s.Faces) faces.Add(f);
if (faceIndex >= faces.Count) throw new Exception("face_index " + faceIndex + " is beyond the " + faces.Count + " faces");
var r = faces[faceIndex].Project(p);
result = r == null
    ? new Dictionary<string,object>{ {"projected", false}, {"face_count", faces.Count} }
    : new Dictionary<string,object>{ {"projected", true}, {"point_m", pt(r.XYZPoint)}, {"distance_m", Math.Round(r.Distance * FT, 4)},
        {"uv", new double[] { r.UVPoint.U, r.UVPoint.V }}, {"face_count", faces.Count} };
"""


def _geo_overlapping(a):
    category = str(a.get("category") or "").strip()
    if not category:
        raise ValueError("category is required")
    max_pairs, max_results = int(_num(a, "max_pairs", 1000)), int(_num(a, "max_results", 100))
    if not (1 <= max_pairs <= 100000 and 1 <= max_results <= 10000):
        raise ValueError("max_pairs 1-100000 and max_results 1-10000")
    return "string category = %s;\n%sint maxPairs = %d, maxResults = %d;\n" % (
        _cs_string(category), _view_decl(a), max_pairs, max_results) + r"""
var col = view != null ? new FilteredElementCollector(Doc, view.Id) : new FilteredElementCollector(Doc);
var els = col.WhereElementIsNotElementType().Where(e => isCategory(e.Category, category)).ToList();
var pairs = new List<Dictionary<string,object>>(); int tested = 0; bool truncated = false;
for (int i = 0; i < els.Count && !truncated; i++) {
    var bi = els[i].get_BoundingBox(null); if (bi == null) continue;
    for (int j = i + 1; j < els.Count; j++) {
        var bj = els[j].get_BoundingBox(null); if (bj == null) continue;
        if (++tested > maxPairs) { truncated = true; break; }
        double ox = Math.Min(bi.Max.X, bj.Max.X) - Math.Max(bi.Min.X, bj.Min.X);
        double oy = Math.Min(bi.Max.Y, bj.Max.Y) - Math.Max(bi.Min.Y, bj.Min.Y);
        double oz = Math.Min(bi.Max.Z, bj.Max.Z) - Math.Max(bi.Min.Z, bj.Min.Z);
        if (ox <= 0 || oy <= 0 || oz <= 0) continue;
        pairs.Add(new Dictionary<string,object>{ {"element_a", idv(els[i].Id)}, {"element_b", idv(els[j].Id)},
            {"overlap_box_m3", Math.Round(ox * oy * oz * FT * FT * FT, 6)} });
        if (pairs.Count >= maxResults) { truncated = true; break; }
    }
}
result = new Dictionary<string,object>{ {"category", category}, {"elements", els.Count}, {"pairs_tested", Math.Min(tested, maxPairs)}, {"overlaps", pairs}, {"truncated", truncated} };
"""


def _geo_centroid(a):
    ids = _ids(a)
    if not ids:
        raise ValueError("elements are required")
    return "var ids = %s;\nstring strategy = %s;\n" % (
        _cs_longs(ids), _choice(a, "strategy", ("solid_then_bbox", "bbox", "solid"))) + r"""
var rows = new List<Dictionary<string,object>>();
foreach (var id in ids) {
    var el = Doc.GetElement(eid(id));
    if (el == null) { missing.Add(id); continue; }
    XYZ c = null; string used = "";
    if (strategy != "bbox") {
        double vol = 0; XYZ sum = XYZ.Zero;
        foreach (var s in solids(el, ViewDetailLevel.Medium)) {
            if (s.Volume <= 1e-9) continue;
            sum += s.ComputeCentroid() * s.Volume; vol += s.Volume;
        }
        if (vol > 0) { c = sum / vol; used = "solid"; }
    }
    if (c == null && strategy != "solid") {
        var b = el.get_BoundingBox(null);
        if (b != null) { c = (b.Min + b.Max) / 2; used = "bbox"; }
    }
    rows.Add(new Dictionary<string,object>{ {"id", id}, {"name", el.Name}, {"strategy", used}, {"centroid_m", c == null ? null : pt(c)} });
}
result = new Dictionary<string,object>{ {"elements", rows}, {"missing", missing} };
"""


def _geo_complexity(a):
    ids = _ids(a)
    limit = int(_num(a, "limit", 200))
    if not 1 <= limit <= 10000:
        raise ValueError("limit must be 1-10000")
    cats = _cs_strings(a.get("categories"))
    if not ids and cats.endswith("{  }"):
        raise ValueError("give elements or categories")
    return "var ids = %s;\nvar cats = %s;\n%svar lvl = detail(%s);\nint limit = %d;\n" % (
        _cs_longs(ids), cats, _view_decl(a), _cs_string(a.get("detail_level") or "Medium"), limit) + r"""
IEnumerable<Element> pool;
if (ids.Length > 0) pool = ids.Select(i => Doc.GetElement(eid(i))).Where(e => e != null);
else {
    var col = view != null ? new FilteredElementCollector(Doc, view.Id) : new FilteredElementCollector(Doc);
    pool = col.WhereElementIsNotElementType().Where(e => cats.Any(n => isCategory(e.Category, n)));
}
var rows = new List<Dictionary<string,object>>(); bool truncated = false;
foreach (var el in pool) {
    if (rows.Count >= limit) { truncated = true; break; }
    int faces = 0, edges = 0, curved = 0; var ss = solids(el, lvl);
    foreach (var s in ss) {
        faces += s.Faces.Size; edges += s.Edges.Size;
        foreach (Face f in s.Faces) if (!(f is PlanarFace)) curved++;
    }
    string band = faces == 0 ? "none" : faces <= 12 ? "simple" : faces <= 200 ? "moderate" : "complex";
    rows.Add(new Dictionary<string,object>{ {"id", idv(el.Id)}, {"name", el.Name}, {"category", el.Category != null ? el.Category.Name : ""},
        {"solids", ss.Count}, {"faces", faces}, {"curved_faces", curved}, {"edges", edges}, {"complexity", band} });
}
result = new Dictionary<string,object>{ {"elements", rows.OrderByDescending(r => (int)r["faces"]).ToList()}, {"truncated", truncated} };
"""


_GEOMETRY_VERBS = {
    "revit.get_element_bounding_box": _geo_bounding_box,
    "revit.get_element_geometry": _geo_geometry,
    "revit.measure_distance_between_elements": _geo_distance,
    "revit.clash_detection": _geo_clash,
    "revit.raycast_from_point": _geo_raycast,
    "revit.find_elements_in_volume": _geo_in_volume,
    "revit.compute_element_volume": _geo_measure("volume"),
    "revit.compute_element_area": _geo_measure("area"),
    "revit.project_point_onto_face": _geo_project,
    "revit.find_overlapping_elements": _geo_overlapping,
    "revit.get_element_centroid": _geo_centroid,
    "revit.analyze_geometry_complexity": _geo_complexity,
}


def _effect_arguments(arguments: Mapping[str, object]) -> dict:
    return {
        str(key): value for key, value in arguments.items()
        if key not in ("grant", "approval", "permit", "instance", "mods_store")
    }


def _require_write_grant(op_id: str, arguments: Mapping[str, object]) -> Mapping[str, object]:
    from . import nodeslib_v2_engines as nodeslib
    grant = nodeslib._require_grant(
        arguments, operation=op_id, scope="revit.write",
        input_digest=nodeslib._digest_payload(_effect_arguments(arguments)),
    )
    if op_id in ("revit.export_ifc", "revit.export_dwg"):
        dwg = op_id == "revit.export_dwg"
        pending = arguments.get("pending_write")
        if not isinstance(pending, Mapping) or pending.get("kind") != ("dwg-export" if dwg else "ifc-export"):
            raise PermissionError("Export requires a typed pending export")
        _source, _destination, target, _digest = _export_scoped_paths(arguments, "" if dwg else ".ifc")
        if pending.get("target") != target:
            raise PermissionError("Export requires a typed pending export bound to the approved path")
    # This hook compares pending content to the actual arguments and runs Enforce before host dispatch.
    from .domains.selfext import before_write_hooks
    annotations = before_write_hooks(arguments.get("mods_store"), op_id, arguments)
    if annotations:
        grant = dict(grant)
        grant["mods_before_write"] = annotations
    return grant



_IFC_SCHEMAS = {
    "IFC2x2": b"IFC2X2", "IFCBCA": b"IFC2X2",
    "IFC2x3": b"IFC2X3", "IFC2x3CV2": b"IFC2X3", "IFC2x3BFM": b"IFC2X3",
    "IFC2x3FM": b"IFC2X3", "IFCCOBIE": b"IFC2X3",
    "IFC4RV": b"IFC4", "IFC4DTV": b"IFC4", "IFCSG": b"IFC4",
    "IFC4x3RV": b"IFC4X3", "IFC4x3DTV": b"IFC4X3",
}


def _ifc_scoped_paths(arguments):
    return _export_scoped_paths(arguments, ".ifc")


def _export_scoped_paths(arguments, suffix_required):
    from .workspace_roots_catalogue import read_registered_roots, root_bound_registration

    project = arguments.get("project_id")
    roots, _pin = read_registered_roots()
    if not isinstance(project, str) or project not in roots:
        raise ValueError("Export requires a registered project")
    root = Path(roots[project]["path"]).resolve()
    paths = []
    for name, suffix in (("document", ".rvt"), ("path", suffix_required)):
        value = arguments.get(name)
        if not isinstance(value, str) or value.startswith(("\\\\", "//")):
            raise ValueError("Export %s must be an absolute local %s path" % (name, suffix))
        path = Path(value)
        if (not path.is_absolute() or (suffix and path.suffix.casefold() != suffix)
                or any(":" in part for part in path.parts[1:]) or path != path.resolve()
                or not path.is_relative_to(root)):
            raise ValueError("Export %s must be a canonical %s path in the registered project" % (name, suffix))
        paths.append(path)
    source, destination = paths
    if not suffix_required and (destination == root or destination.suffix.lower() == ".dwg"):
        raise ValueError("Choose a new DWG export folder inside the registered project.")
    logical = "workspace-roots/%s/%s" % (project, destination.relative_to(root).as_posix())
    _container, digest, current = root_bound_registration(logical)
    if current.get("privacy") != "private" or Path(current["path"]).resolve() != root:
        raise ValueError("Export requires the current private project workspace")
    if not source.is_file() or not destination.parent.is_dir():
        raise ValueError("Export needs a saved RVT and an existing output folder")
    if destination.exists():
        raise ValueError("Export output already exists")
    return source, destination, logical, digest


_IFC_EXPORT_SETUP = r"""
map.AddBuiltInConfigurations();
%s
if (!map.HasName(setup))
    throw new Exception("unknown IFC export setup: " + setup);
var configuration = map[setup];
if (configuration.IFCVersion != version)
    throw new Exception("IFC setup version differs from the approved version");
if (configuration.IFCFileType.ToString() != "Ifc" || %s ||
    configuration.ExportUserDefinedPsets || configuration.ExportUserDefinedParameterMapping)
    throw new Exception("IFC setup requires linked files, external mapping or a different output format");
if (configuration.VisibleElementsOfCurrentView != (viewId != ElementId.InvalidElementId) ||
    (configuration.UseActiveViewGeometry && viewId == ElementId.InvalidElementId))
    throw new Exception("IFC setup and approved view scope differ");
var geometryView = configuration.UseActiveViewGeometry ? viewId : ElementId.InvalidElementId;
configuration.ActiveViewId = %s;
%s
"""


def _ifc_named_setup(revit_year):
    if revit_year == "2027":
        return "var map = new Revit.IFC.Export.Utility.IFCExportConfigurationsMap(Doc);\n" + (
            _IFC_EXPORT_SETUP % (
                "map.AddSavedConfigurations(null);",
                "configuration.ExportLinkedFiles != Revit.IFC.Export.Utility.LinkedFileExportAs.DontExport",
                "geometryView",
                "configuration.UpdateOptions(Doc, options, viewId, "
                "!Revit.IFC.Common.Utility.OptionsUtil.UseLegacyParameterMapping());",
            )
        )
    if revit_year not in {"2020", "2023", "2024", "2025"}:
        raise RevitUnreachable(f"Named IFC setups have no reviewed adapter on Revit {revit_year}")

    owner = "BIM.IFC.Export.UI.IFCCommandOverrideApplication.TheDocument"
    saved = "map.AddSavedConfigurations();"
    if revit_year != "2020":
        # These Autodesk versions merge a session cache without a document key.
        saved = """
if (BIM.IFC.Export.UI.IFCExport.LastSelectedConfig.ContainsKey(setup))
    throw new Exception("Named IFC setup is shadowed by Revit's session cache: " + setup);
map.AddSavedConfigurations();
"""
    legacy = "var map = new BIM.IFC.Export.UI.IFCExportConfigurationsMap();\n" + (
        _IFC_EXPORT_SETUP % (
            saved,
            "configuration.ExportLinkedFiles" if revit_year in {"2020", "2023"}
            else 'configuration.ExportLinkedFiles.ToString() != "DontExport"',
            "geometryView.IntegerValue" if revit_year in {"2020", "2023"} else "geometryView",
            "configuration.UpdateOptions(options, viewId);",
        )
    )
    if revit_year == "2025":
        return (
            f"var previousSetupDocument = {owner};\ntry {{\n    {owner} = Doc;\n{legacy}}}\n"
            f"finally {{ {owner} = previousSetupDocument; }}\n"
        )
    # Older exporters expose a protected setter. Read only from an exact existing binding.
    return f"""
if (!Object.Equals({owner}, Doc))
    throw new Exception("Named IFC setup unavailable on Revit {revit_year}: the exporter has not bound the approved document");
{legacy}
"""


def _ifc_script(source, staged, version, setup, view, *, revit_year):
    return r"""
string source = %s, folder = %s, name = %s, requestedVersion = %s, setup = %s;
if (Doc == null || Doc.IsFamilyDocument || Doc.IsLinked || String.IsNullOrEmpty(Doc.PathName) ||
    !String.Equals(System.IO.Path.GetFullPath(Doc.PathName), source, StringComparison.OrdinalIgnoreCase))
    throw new Exception("active Revit document differs from the approved RVT");
var versionType = typeof(IFCVersion);
if (!Enum.IsDefined(versionType, requestedVersion))
    throw new Exception("IFC version unavailable on this Revit: " + String.Join(", ", Enum.GetNames(versionType)));
var version = (IFCVersion)Enum.Parse(versionType, requestedVersion);
var viewId = ElementId.InvalidElementId;
if (%dL != 0) {
    var view = Doc.GetElement(global::RevitMCPCore.RevitIds.Id(%dL)) as View;
    if (view == null || view.IsTemplate)
        throw new Exception("approved IFC view is unavailable in the source document");
    viewId = view.Id;
}
using (var options = new IFCExportOptions()) {
    options.FileVersion = version;
    options.FilterViewId = viewId;
    %s
    if (options.FileVersion != version || options.FilterViewId != viewId)
        throw new Exception("IFC setup changed the approved version or view");
    using (var transaction = new Transaction(Doc, "ArchHub IFC export")) {
        if (transaction.Start() != TransactionStatus.Started)
            throw new Exception("IFC export transaction did not start");
        bool exported = false;
        try { exported = Doc.Export(folder, name, options); }
        finally {
            if (transaction.RollBack() != TransactionStatus.RolledBack)
                throw new Exception("IFC export transaction did not roll back");
        }
        if (!exported) throw new Exception("Revit IFC export returned false");
    }
}
result = requestedVersion;
""" % (_cs_string(str(source)), _cs_string(str(staged.parent)), _cs_string(staged.name),
       _cs_string(version), _cs_string(setup), view, view, _ifc_named_setup(revit_year) if setup else "")


_IFC_STEP_TOKEN = re.compile(rb"/\*|\*/|'|[();]")
_IFC_STEP_SCHEMA = re.compile(rb"FILE_SCHEMA\s*\(\s*\(\s*'([A-Z0-9_]+)'\s*\)\s*\)")
_IFC_STEP_CHUNK = 1024 * 1024


def _ifc_step_digest(path, schema_family):
    """Hash one Revit STEP exchange while checking its HEADER and DATA framing."""
    markers = (b"ISO-10303-21", b"HEADER", b"ENDSEC", b"DATA", b"ENDSEC", b"END-ISO-10303-21")
    error = "Revit returned an incomplete IFC or the wrong schema"
    digest = hashlib.sha256()
    prefix = bytearray()
    phase, depth, skip = 0, 0, 0
    quoted, comment, schema_seen = False, False, False

    def remember(fragment):
        # Revit control statements and FILE_SCHEMA fit in this prefix.
        # Entity records can be larger than any read buffer.
        remaining = 1024 - len(prefix)
        if remaining:
            prefix.extend((fragment if prefix else fragment.lstrip())[:remaining])

    with path.open("rb") as stream:
        while block := stream.read(_IFC_STEP_CHUNK):
            digest.update(block)
            # A slash/star delimiter can straddle the buffer boundary.
            size = len(block)
            data = block + stream.peek(1)[:1] if block.endswith((b"/", b"*")) else block
            position = skip
            for match in _IFC_STEP_TOKEN.finditer(data, position):
                if match.start() >= size:
                    break
                token = match[0]
                if comment:
                    comment = token != b"*/"
                else:
                    remember(data[position:match.start()])
                    if quoted or token == b"'":
                        # Adjacent doubled quotes close and immediately reopen the value.
                        quoted = token != b"'" if quoted else True
                        remember(token)
                    elif token == b"/*":
                        comment = True
                        remember(b" ")
                    elif token == b";" and depth == 0:
                        statement = bytes(prefix).strip()
                        if (phase < len(markers) and len(prefix) < 1024
                                and statement == markers[phase]):
                            if phase == 2 and not schema_seen:
                                raise RevitUnreachable(error)
                            phase += 1
                        elif phase == 2 and statement.startswith(b"FILE_SCHEMA"):
                            schema = _IFC_STEP_SCHEMA.fullmatch(statement)
                            if (schema_seen or len(prefix) == 1024 or schema is None
                                    or schema[1].split(b"_", 1)[0] != schema_family):
                                raise RevitUnreachable(error)
                            schema_seen = True
                        elif not ((phase == 2 and b"(" in statement) or
                                  (phase == 4 and statement.startswith(b"#"))):
                            raise RevitUnreachable(error)
                        prefix.clear()
                    else:
                        depth += (token == b"(") - (token == b")")
                        if depth < 0 or token == b"*/":
                            raise RevitUnreachable(error)
                        remember(token)
                position = match.end()
            if not comment:
                remember(data[position:size])
            skip = max(0, position - size)
    if phase != len(markers) or depth or quoted or comment or prefix:
        raise RevitUnreachable(error)
    return digest.hexdigest()


def _dwg_script(source, stage, setup, version, views, layers="", shared_coords=None):
    return """
if (Doc == null || Doc.IsFamilyDocument || Doc.IsLinked || !String.Equals(Doc.PathName, %s, StringComparison.OrdinalIgnoreCase))
    throw new InvalidOperationException("The active document differs from the approved model.");
var views = new List<ElementId>();
foreach (long id in new long[] { %s }) {
    var view = Doc.GetElement(global::RevitMCPCore.RevitIds.Id(id)) as View;
    if (view == null || view.IsTemplate || !view.CanBePrinted)
        throw new InvalidOperationException("An approved view is missing or cannot be exported.");
    views.Add(view.Id);
}
string setup = %s;
using (var options = setup.Length == 0 ? new DWGExportOptions() : DWGExportOptions.GetPredefinedOptions(Doc, setup)) {
    if (options == null) throw new InvalidOperationException("The named DWG setup is unavailable.");
    options.FileVersion = ACADVersion.%s;
    string layers = %s;
    if (layers.Length > 0) options.LayerMapping = layers;
    %s
    string folder = %s;
    if (!Doc.Export(folder, "Export", views, options)) throw new InvalidOperationException("Revit declined DWG export.");
    var outputs = new List<string>();
    foreach (string file in System.IO.Directory.GetFiles(folder, "*", System.IO.SearchOption.AllDirectories))
        outputs.Add(file.Substring(folder.Length + 1).Replace(System.IO.Path.DirectorySeparatorChar, '/'));
    result = outputs;
}
""" % (_cs_string(str(source)), ", ".join(str(view) + "L" for view in views), _cs_string(setup),
       {"2013": "R2013", "2018": "R2018"}[version], _cs_string(layers),
       "" if shared_coords is None else "options.SharedCoords = %s;" % str(bool(shared_coords)).lower(), _cs_string(str(stage)))


def _dwg_files(folder):
    for path in folder.iterdir():
        if path.is_symlink() or path.is_junction() or path.resolve() != path:
            raise RevitUnreachable("The export contains a redirected path.")
        if path.is_dir():
            yield from _dwg_files(path)
        else:
            yield path


def _dwg_references(raw, drawing):
    source = str(drawing)
    handles = {"IMAGE": set(), "BLOCK_HEADER": set()}
    for handle, _, _, _, kind, _ in raw.list_object_headers_with_type(source):
        if kind in handles:
            handles[kind].add(handle)
    blocks = raw.decode_write_blocks(source)
    images = raw.decode_image_entities(source)
    if ({block["handle"] for block in blocks} != handles["BLOCK_HEADER"]
            or {image[0] for image in images} != handles["IMAGE"]):
        raise RevitUnreachable("Could not verify all block or raster references in " + drawing.name)
    paths = [block["xref_path"] for block in blocks if block["xref"] or block["overlay"]]
    if images:
        definitions = {row[0]: row[1] for row in raw.decode_image_defs(source)}
        for image in images:
            if image[-2] not in definitions:
                raise RevitUnreachable("Missing raster definition in " + drawing.name)
            paths.append(definitions[image[-2]])
    return paths


def _check_dwg_reference(sheet, reference, members):
    target = Path(reference)
    if not reference or target.anchor or ":" in reference:
        raise RevitUnreachable(f"{sheet}: choose a relative DWG or raster reference inside the export folder.")
    member = Path(os.path.normpath(sheet.parent / target))
    if member.parts[:1] == ("..",):
        raise RevitUnreachable(f"{sheet}: referenced file {reference} is outside the export folder.")
    if member not in members:
        raise RevitUnreachable(f"{sheet}: referenced file {reference} is missing from the export folder.")


def _dwg_manifest(folder, reported, version, *, decode=True):
    if not isinstance(reported, list) or not reported or any(not isinstance(name, str) for name in reported):
        raise RevitUnreachable("The DWG exporter returned no file manifest.")
    if folder.is_symlink() or folder.is_junction() or not folder.is_dir():
        raise RevitUnreachable("The export folder changed.")
    files = {}
    drawings = 0
    members = {Path(name) for name in reported}
    for path in _dwg_files(folder):
        if not path.is_file() or path.stat().st_nlink != 1:
            raise RevitUnreachable("The export contains an unexpected file.")
        # CAD references, plot tables and raster images may accompany the drawings.
        if path.suffix.lower() not in {".dwg", ".pcp", ".ctb", ".stb", ".pat", ".lin", ".shx",
                                     ".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".gif", ".pdf"}:
            raise RevitUnreachable("The DWG exporter produced an unrecognised sidecar.")
        with path.open("rb") as stream:
            if path.suffix.lower() == ".dwg":
                if stream.read(6) != {"2013": b"AC1027", "2018": b"AC1032"}[version]:
                    raise RevitUnreachable("DWG header differs from the approved version.")
                if decode:
                    try:
                        import ezdwg
                        drawing = ezdwg.read(str(path))
                        drawing.header_variables()
                        if not drawing.layouts():
                            raise ValueError("No readable DWG layout table.")
                        references = _dwg_references(ezdwg.raw, path)
                    except RevitUnreachable:
                        raise
                    except Exception as exc:
                        raise RevitUnreachable("Could not decode exported DWG: " + path.name) from exc
                    for reference in references:
                        _check_dwg_reference(path.relative_to(folder), reference, members)
                drawings += 1
                stream.seek(0)
            files[path.relative_to(folder).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
    if not drawings or len(files) != len(reported) or set(files) != set(reported):
        raise RevitUnreachable("The staged DWG file set differs from the exporter manifest.")
    return files


def _dwg_export(arguments):
    from .host_brokers import EXEC_WAIT_LIMIT
    from .nodeslib_v2_engines import validate_dwg_options
    validate_dwg_options(arguments)
    scope = _export_scoped_paths(arguments, "")
    source, destination, _, _ = scope
    session = _session_for(arguments["session"], live_sessions())
    if os.name != "nt":
        raise RevitUnreachable("DWG set publication requires Windows no-replace directory rename.")
    with tempfile.TemporaryDirectory(prefix=".archhub-dwg-", dir=destination.parent) as temporary:
        stage = Path(temporary) / "files"
        stage.mkdir()
        script = _dwg_script(source, stage, arguments["setup"], arguments["version"], arguments["views"],
                             arguments.get("layers", ""), arguments.get("shared_coords"))
        answer = _execute(session, script, "ArchHub DWG export", timeout=EXEC_WAIT_LIMIT, transaction_mode=False)
        if answer.get("status") != "ok":
            raise RevitUnreachable("Revit refused DWG export: %s" % answer.get("error"))
        reported = answer.get("result")
        manifest = _dwg_manifest(stage, reported, arguments["version"])
        if _export_scoped_paths(arguments, "") != scope:
            raise RevitUnreachable("Registered DWG workspace changed before publication.")
        os.rename(stage, destination)
    if _dwg_manifest(destination, reported, arguments["version"], decode=False) != manifest:
        raise RevitUnreachable("Published DWG set requires reconciliation.")
    return session, {"status": "ok", "result": [str(destination / name) for name in sorted(manifest)],
                     "dwg_manifest": manifest}


def _ifc_export(arguments):
    from .host_brokers import EXEC_WAIT_LIMIT

    version, setup, port = (arguments.get(key) for key in ("version", "setup", "session"))
    views = arguments.get("views", [])
    if not isinstance(version, str) or version not in _IFC_SCHEMAS:
        raise ValueError("choose an explicit IFC version: " + ", ".join(_IFC_SCHEMAS))
    if not isinstance(setup, str):
        raise ValueError("IFC setup must be a name or an empty string")
    if not isinstance(port, str) or port not in {str(value) for value in BROKER_PORTS}:
        raise ValueError("set the reviewed Revit session port")
    if (not isinstance(views, list) or len(views) > 1
            or any(type(view) is not int or not 0 < view < 2**63 for view in views)):
        raise ValueError("IFC export accepts at most one explicit Revit view ID")
    source, destination, logical, digest = _ifc_scoped_paths(arguments)
    session = _session_for(port, live_sessions())
    with tempfile.TemporaryDirectory(prefix=".archhub-ifc-", dir=destination.parent) as folder:
        staged = Path(folder) / destination.name
        script = _ifc_script(source, staged, version, setup, views[0] if views else 0,
                             revit_year=str(session["revit_version"]))
        answer = _execute(session, script, "ArchHub IFC export", timeout=EXEC_WAIT_LIMIT, transaction_mode=False)
        if answer.get("status") != "ok":
            raise RevitUnreachable("Revit refused IFC export: %s" % answer.get("error"))
        if answer.get("result") != version or staged.is_symlink() or not staged.is_file():
            raise RevitUnreachable("Revit did not produce the approved IFC export")
        file_digest = _ifc_step_digest(staged, _IFC_SCHEMAS[version])
        if _ifc_scoped_paths(arguments) != (source, destination, logical, digest):
            raise RevitUnreachable("registered IFC project changed before publication")
        os.link(staged, destination)  # An output created after review is never replaced.
    return session, {"status": "ok", "result": [str(destination)], "ifc_sha256": file_digest}


def _script_for(op_id: str, arguments: Mapping[str, object]) -> str | None:
    if op_id in _GEOMETRY_VERBS:
        return _GEO_PRELUDE + _GEOMETRY_VERBS[op_id](arguments)
    if op_id == "revit.list_rooms" and _flag(arguments, "include_links") == "true":
        # Read-only: each loaded link's document is collected too; its rows name the link they came from.
        return """
var rows = new List<Dictionary<string,object>>();
var docs = new List<KeyValuePair<string, Document>> { new KeyValuePair<string, Document>("", Doc) };
foreach (RevitLinkInstance li in new FilteredElementCollector(Doc).OfClass(typeof(RevitLinkInstance))) {
    var ld = li.GetLinkDocument();
    if (ld != null) docs.Add(new KeyValuePair<string, Document>(li.Name, ld));
}
foreach (var pair in docs) {
    var col = new FilteredElementCollector(pair.Value)
        .OfCategory(BuiltInCategory.OST_Rooms).WhereElementIsNotElementType();
    foreach (var e in col) {
        double area = 0;
        try { var ap = e.get_Parameter(BuiltInParameter.ROOM_AREA);
              if (ap != null) area = ap.AsDouble(); } catch {}
        string num = "";
        try { var np = e.get_Parameter(BuiltInParameter.ROOM_NUMBER);
              if (np != null) num = np.AsString() ?? ""; } catch {}
        rows.Add(new Dictionary<string,object>{
            {"id", global::RevitMCPCore.RevitIds.Of(e.Id)},
            {"name", e.Name},
            {"number", num},
            {"area", area},
            {"link", pair.Key}
        });
    }
}
result = rows;
"""
    if op_id == "revit.elements_of_category":
        category_name = _cs_string(arguments.get("category"))
        return """
string categoryName = %s;
var rows = new List<Dictionary<string,object>>();
foreach (Category cat in Doc.Settings.Categories) {
    if (cat.Name != categoryName) continue;
    var col = new FilteredElementCollector(Doc).OfCategoryId(cat.Id).WhereElementIsNotElementType();
    foreach (var e in col) {
        rows.Add(new Dictionary<string,object>{
            {"id", global::RevitMCPCore.RevitIds.Of(e.Id)}, {"name", e.Name},
            {"category", e.Category != null ? e.Category.Name : ""}
        });
    }
}
result = rows;
""" % category_name
    if op_id == "revit.get_parameter":
        name = _cs_string(arguments.get("name") or arguments.get("parameter"))
        ids = []
        for row in arguments.get("elements") or []:
            if isinstance(row, Mapping):
                try:
                    ids.append(int(row.get("id")))
                except (TypeError, ValueError):
                    pass
        id_list = ", ".join(str(item) for item in ids)
        return """
string parameterName = %s;
var wanted = new HashSet<int>(new int[] { %s });
var rows = new List<Dictionary<string,object>>();
foreach (int id in wanted) {
    var e = Doc.GetElement(global::RevitMCPCore.RevitIds.Id(id));
    if (e == null) continue;
    var p = e.LookupParameter(parameterName);
    rows.Add(new Dictionary<string,object>{
        {"id", id}, {"name", e.Name}, {"parameter", parameterName},
        {"value", p == null ? null : (object)(p.AsValueString() ?? p.AsString())}
    });
}
result = rows;
""" % (name, id_list)
    if op_id == "revit.set_parameter_by_name":
        name = _cs_string(arguments.get("name") or arguments.get("parameter"))
        value = _cs_string(arguments.get("value"))
        ids = []
        for row in arguments.get("elements") or []:
            if isinstance(row, Mapping):
                try:
                    ids.append(int(row.get("id")))
                except (TypeError, ValueError):
                    pass
        id_list = ", ".join(str(item) for item in ids)
        return """
string parameterName = %s;
string parameterValue = %s;
var wanted = new HashSet<int>(new int[] { %s });
var rows = new List<Dictionary<string,object>>();
foreach (int id in wanted) {
    var e = Doc.GetElement(global::RevitMCPCore.RevitIds.Id(id));
    if (e == null) continue;
    var p = e.LookupParameter(parameterName);
    if (p == null || p.IsReadOnly) continue;
    bool changed = false;
    if (p.StorageType == StorageType.String) changed = p.Set(parameterValue);
    else changed = p.SetValueString(parameterValue);
    rows.Add(new Dictionary<string,object>{ {"id", id}, {"name", e.Name}, {"changed", changed} });
}
result = rows;
""" % (name, value, id_list)
    if op_id == "revit.create_sheets":
        rows = []
        for row in arguments.get("rows") or []:
            if isinstance(row, Mapping):
                rows.append((_cs_string(row.get("number")), _cs_string(row.get("name"))))
        entries = ", ".join("new string[] { %s, %s }" % item for item in rows)
        selected = arguments.get("title_block")
        return """
%s
var rows = new List<Dictionary<string,object>>();
foreach (var pair in new string[][] { %s }) {
    var sheet = ViewSheet.Create(Doc, tb);
    if (pair[0].Length > 0) sheet.SheetNumber = pair[0];
    if (pair[1].Length > 0) sheet.Name = pair[1];
    %s
    rows.Add(new Dictionary<string,object>{ {"id", global::RevitMCPCore.RevitIds.Of(sheet.Id)}, {"number", sheet.SheetNumber}, {"name", sheet.Name}, {"title_block_type_id", global::RevitMCPCore.RevitIds.Of(tb)} });
}
result = rows;
""" % (title_block_lookup(selected), entries, TITLE_BLOCK_READBACK if selected else "")
    if op_id == "revit.renumber_rename":
        number_pattern = _cs_string(arguments.get("number_pattern") or arguments.get("number_format"))
        name_pattern = _cs_string(arguments.get("name_pattern") or arguments.get("name_format"))
        ids = []
        for row in arguments.get("elements") or []:
            if isinstance(row, Mapping):
                try:
                    ids.append(int(row.get("id")))
                except (TypeError, ValueError):
                    pass
        id_list = ", ".join(str(item) for item in ids)
        return """
string numberPattern = %s;
string namePattern = %s;
var wanted = new int[] { %s };
var rows = new List<Dictionary<string,object>>();
Func<string,int,string> applyIndexFormat = (pattern, number) => {
    if (String.IsNullOrEmpty(pattern)) return "";
    return System.Text.RegularExpressions.Regex.Replace(
        pattern,
        @"\\{index(?::([^}]+))?\\}",
        match => {
            var format = match.Groups[1].Success ? match.Groups[1].Value : "";
            if (format.Length == 0 || format == "d") return number.ToString();
            if (format.Length >= 2 && format.StartsWith("0") && format.EndsWith("d")) {
                int width;
                if (Int32.TryParse(format.Substring(1, format.Length - 2), out width))
                    return number.ToString("D" + width);
            }
            try { return String.Format("{0:" + format + "}", number); }
            catch { return number.ToString(); }
        });
};
for (int index = 0; index < wanted.Length; index++) {
    var e = Doc.GetElement(global::RevitMCPCore.RevitIds.Id(wanted[index]));
    if (e == null) continue;
    string number = applyIndexFormat(numberPattern, index + 1);
    string name = applyIndexFormat(namePattern, index + 1);
    var numberParam = e.LookupParameter("Sheet Number") ?? e.LookupParameter("Number");
    if (number.Length > 0 && numberParam != null && !numberParam.IsReadOnly) numberParam.Set(number);
    if (name.Length > 0) e.Name = name;
    rows.Add(new Dictionary<string,object>{ {"id", global::RevitMCPCore.RevitIds.Of(e.Id)}, {"number", number}, {"name", e.Name} });
}
result = rows;
""" % (number_pattern, name_pattern, id_list)
    return _READS.get(op_id)


def broker_sessions(service: str) -> list[dict]:
    """Live sessions of one broker, each by its own identity.

    Revit is only a session that names its Revit version (as _session_for
    reads it); AutoCAD only one that answers as acad-mcp. MaxMCP and anything
    else in the shared port range is neither, and is never sent their code.
    """
    if service == "revit":
        return [row for row in live_sessions()
                if row.get("revit_version") and row.get("service") in (None, "", "revit-mcp")]
    if service == "acad":
        return [row for row in live_sessions() if row.get("service") == "acad-mcp"]
    raise ValueError("unknown broker service")


def broker_call(service: str, route: str, body: Mapping[str, object] | None = None,
                *, port: int | None = None, timeout: float = _PING_TIMEOUT) -> dict:
    """One signed call to the one live Revit ("revit") or AutoCAD ("acad") broker.

    More than one live session needs ``port``; /open also accepts Home sessions.
    """
    rows = [row for row in broker_sessions(service) if port is None or row["port"] == port]
    name = "AutoCAD" if service == "acad" else "Revit"
    if not rows:
        raise RevitUnreachable("no %s session answers%s. Open %s with the ArchHub add-in loaded, then try again." % (
            name, "" if port is None else " on :%d" % port, name))
    if len(rows) > 1:
        raise RevitUnreachable("%d %s sessions answer (ports %s); name one with port" % (
            len(rows), name, ", ".join(str(row["port"]) for row in rows)))
    answer = _call(rows[0]["port"], route, body, timeout=timeout)
    return {"ok": answer.get("status") == "ok", "port": rows[0]["port"],
            "document": answer.get("title") if route == "/open" else rows[0].get("document"), **answer}


def _execute(session: Mapping[str, object], script: str, transaction: str,
             *, timeout: float | None = None, transaction_mode: bool = True) -> dict:
    """The one script transport; callers retain their admission and result contracts."""
    body = {"code": script, "transaction_name": transaction}
    if not transaction_mode:
        body["transaction"] = False
    if timeout is None:
        return _call(session["port"], "/exec", body)
    return _call(session["port"], "/exec", body, timeout=timeout)


_BUILD_WALLS = """
var data = %s;
var levelName = %s;
double heightMm = %s;
var levelNames = new List<string>();
Level level = null;
foreach (Level lv in new FilteredElementCollector(Doc).OfClass(typeof(Level))) {
    levelNames.Add(lv.Name);
    if (lv.Name == levelName) level = lv;
}
if (string.IsNullOrWhiteSpace(levelName))
    throw new Exception("level is required; levels in the model: " + string.Join(", ", levelNames));
if (level == null)
    throw new Exception("unknown level '" + levelName + "'; levels in the model: " + string.Join(", ", levelNames));
var built = new List<int>();
// The broker (RevitMCPCore.ExecAsync) runs this inside the transaction named
// by transaction_name and commits it; a second Transaction.Start here throws.
foreach (var seg in data) {
    double x1 = seg[0] / 304.8, y1 = seg[1] / 304.8;
    double x2 = seg[2] / 304.8, y2 = seg[3] / 304.8;
    if (Math.Abs(x2-x1) < 1e-6 && Math.Abs(y2-y1) < 1e-6) continue;
    var line = Line.CreateBound(new XYZ(x1, y1, 0), new XYZ(x2, y2, 0));
    var wall = Wall.Create(Doc, line, level.Id, false);
    var hp = wall.get_Parameter(BuiltInParameter.WALL_USER_HEIGHT_PARAM);
    if (hp != null) hp.Set(heightMm / 304.8);
    built.Add(global::RevitMCPCore.RevitIds.Of(wall.Id));
}
result = built;
"""


def build_walls(params: Mapping[str, object], lines: list):
    """Build one wall per wired line segment inside the live session."""
    if not lines:
        raise ValueError("no lines are wired in; nothing to build")
    sessions = [s for s in live_sessions() if s.get("revit_version")]
    wanted = str(params.get("session") or "").strip()
    if not wanted:
        listed = ", ".join(
            "%s (%s)" % (s["port"], s.get("document") or "no document")
            for s in sessions) or "none listening"
        raise ValueError(
            "set the session parameter to the Revit port to build into"
            " -- live: %s" % listed)
    session = _session_for(wanted, sessions)
    segments = ["new double[] {%s}" % ", ".join(json.dumps(float(v), allow_nan=False) for v in line[:4])
                for line in lines]
    script = _BUILD_WALLS % (
        "new double[][] {%s}" % ", ".join(segments),
        json.dumps(str(params.get("level") or "")),
        json.dumps(float(params.get("height_mm") or 3000.0), allow_nan=False),
    )
    answer = _execute(session, script, "ArchHub build walls")
    if answer.get("status") != "ok":
        raise ValueError("Revit refused: %s" % answer.get("error"))
    built = answer.get("result") or []
    return {"out": built}, "built %d walls on %s" % (
        len(built), session.get("document") or session["port"])




def sole_session():
    """The one live Revit session, or (None, why): two sessions means a wrong-model risk."""
    sessions = [s for s in live_sessions() if s.get("revit_version")]
    if not sessions:
        return None, "no Revit session is listening"
    if len(sessions) > 1:
        ports = ", ".join(str(s.get("port")) for s in sessions)
        return None, "%d Revit sessions are open (ports %s); close the others so the act lands in one model" % (len(sessions), ports)
    return sessions[0], ""


def sheet_target(instance=None):
    session = _session_for(instance, live_sessions())
    answer = _execute(session, "result = new [] {Doc.Title, Doc.PathName, Doc.ProjectInformation.UniqueId};", "ArchHub read", transaction_mode=False)
    identity = answer.get("result")
    if answer.get("status") != "ok" or not isinstance(identity, list) or len(identity) != 3 or not identity[2]:
        raise RevitUnreachable("Cannot identify the target Revit model.")
    return {"port": session["port"], "pid": session["pid"], "document": identity[0],
            "path": identity[1], "project_id": identity[2]}


def authoring(script: str, transaction: str, params: Mapping[str, object], *, timeout: float = 30.0):
    """One /exec against the one live Revit session; (session, answer) or (None, why)."""
    session, why = sole_session()
    if session is None:
        return None, why
    try:
        answer = _execute(session, script, transaction, timeout=timeout)
    except Exception as failed:
        return None, "Revit did not answer: %s" % str(failed)[:160]
    if not isinstance(answer, Mapping) or answer.get("status") != "ok":
        return None, "Revit refused: %s" % (answer.get("error") if isinstance(answer, Mapping) else answer)
    return session, answer.get("result") if isinstance(answer.get("result"), Mapping) else {}


def invoke(op_id: str, arguments: Mapping[str, object]) -> dict:
    """Carry out one declared Revit operation against a live session."""
    if op_id == "revit.create_sheets":
        from .nodeslib_v2_engines import sheet_title_block
        selected = sheet_title_block(arguments, {})
        arguments = dict(arguments)
        if selected:
            arguments["title_block"] = selected
        else:
            arguments.pop("title_block", None)
    write_grant = _require_write_grant(op_id, arguments) if op_id in _REVIT_WRITE_OPS else None
    if op_id == "revit.export_dwg":
        session, answer = _dwg_export(arguments)
    elif op_id == "revit.export_ifc":
        session, answer = _ifc_export(arguments)
    else:
        # Arguments are checked into the script before any host is asked.
        script = _script_for(op_id, arguments)
        if script is None:
            raise RevitUnreachable(
                "this adapter does not yet carry out %s" % op_id
            )
        sessions = live_sessions()
        target = arguments.get("sheet_target") if op_id == "revit.create_sheets" else None
        if op_id in ("revit.set_parameter_by_name", "revit.renumber_rename"):
            # A parameter or renumber write lands only in the reviewed model: no named target, no write.
            target = arguments.get("model_target")
            if not isinstance(target, Mapping) or not target.get("project_id") or not target.get("pid"):
                raise RevitUnreachable("The write names no reviewed Revit model.")
        elif op_id not in _REVIT_WRITE_OPS and isinstance(arguments.get("model_target"), Mapping):
            # A read bound to one model (a run's reads, or what an approval reviewed) refuses any other document.
            target = arguments["model_target"]
        session = _session_for(target["port"] if target else arguments.get("instance"), sessions)
        if op_id in _NEEDS_REVIT_2022:
            try:
                year = int(str(session.get("revit_version") or "")[:4])
            except ValueError:
                year = 0
            if year < 2022:
                raise RevitUnreachable("%s needs Revit 2022 or later; this session is Revit %s."
                                       % (op_id, session.get("revit_version") or "of unknown version"))
        if target:
            if target["pid"] != session["pid"]:
                raise RevitUnreachable("The approved Revit session changed.")
            script = ('if (Doc.Title != %s || Doc.PathName != %s || Doc.ProjectInformation.UniqueId != %s) '
                      'throw new InvalidOperationException("The approved Revit model changed.");\n'
                      % tuple(_cs_string(target[k]) for k in ("document", "path", "project_id"))) + script
        if op_id in _READS:
            # Pure typed reads must not commit an empty transaction (the bridge correctly holds unverified commits).
            answer = _execute(session, script, "ArchHub read", transaction_mode=False)
        else:
            answer = _execute(session, script, "ArchHub write" if write_grant else "ArchHub read")
    if answer.get("status") != "ok":
        raise RevitUnreachable(
            "Revit refused %s: %s" % (op_id, answer.get("error"))
        )
    result = {
        "port": session["port"],
        "pid": session["pid"],
        "revit_version": session["revit_version"],
        "document": session.get("document"),
        "result": answer.get("result"),
    }
    if write_grant:
        from . import nodeslib_v2_engines as nodeslib
        result["ok"] = True
        result["receipt"] = {
            "operation": op_id,
            "port": session["port"],
            "grant_digest": write_grant.get("digest"),
            "result_digest": nodeslib._digest_payload(answer.get("result")),
        }
        if "dwg_manifest" in answer:
            result["receipt"]["dwg_manifest"] = answer["dwg_manifest"]
        if "ifc_sha256" in answer:
            result["receipt"]["ifc_sha256"] = answer["ifc_sha256"]
        if write_grant.get("mods_before_write"):
            # Project the already-fired hook into the accepted count receipt;
            # retain its canonical scope evidence without firing it a second time.
            details = [dict(annotation) for annotation in write_grant["mods_before_write"]]
            result["receipt"]["mods_before_write_details"] = details
            result["receipt"]["mods_before_write"] = [
                {
                    "mod": annotation["mod"], "label": annotation["label"],
                    "host_count": int(bool(annotation.get("host"))),
                    "document_count": int(bool(annotation.get("document"))),
                    "element_count": annotation["elements"],
                } if annotation.get("mod") == "blast-radius" else dict(annotation)
                for annotation in details
            ]
    return result


__all__ = ["BROKER_PORTS", "REVIT_ADDIN_ABSENT", "RevitUnreachable", "broker_call", "broker_sessions", "invoke",
           "live_sessions", "revit_addin_years"]
