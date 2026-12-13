"""Verbs folded from bimwright rvt-mcp (Apache-2.0) and U-C4N Autocad-MCP (MIT).

Each verb is a C# script for the one signed broker /exec. These courts compile
every folded script, wrapped exactly as bridges/sources/shared/ScriptCompiler.cs
wraps it, against the host API assemblies installed on this machine (files only;
no host process is started), and drive the adapters with a recorded broker.
"""
import json
import re

import founder_decision
import shutil
import subprocess
from pathlib import Path

import pytest

from nodelang import clean_autocad_adapter as acad
from nodelang import clean_revit_adapter as revit
from nodelang import library_engines, pipeline_engines
from nodelang.clean_host_catalogue_source import AUTOCAD_OPERATIONS, REVIT_OPERATIONS

PROGRAMS = Path(r"C:\Program Files\Autodesk")
ROOT = Path(__file__).resolve().parents[2]
GEOMETRY = set(revit._GEOMETRY_VERBS)
REVIT_SAMPLE = {"elements": [11, {"id": 12}], "element_id_1": 11, "element_id_2": 12,
                "categories_a": ["Walls"], "categories_b": "OST_Doors, Windows", "view3d_id": 5,
                "x": 1.5, "y": -2, "z": 1e-05, "dir_x": 1, "dir_y": 0, "dir_z": 0, "room_id": 9,
                "element_id": 11, "category": "Walls", "include_samples": True}
ACAD_SAMPLE = {"name": "A-WALL", "color": 3, "linetype": "DASHED", "lineweight": 0.35, "file": "acadiso.lin"}


def _csc():
    dotnet = shutil.which("dotnet")
    if not dotnet:
        pytest.skip("no .NET SDK to compile with")
    dotnet = Path(dotnet)
    listed = subprocess.run([str(dotnet), "--list-sdks"], capture_output=True, text=True, check=True)
    version, root = listed.stdout.splitlines()[-1].split(" [", 1)
    packs = sorted((dotnet.parent / "packs/Microsoft.NETCore.App.Ref").glob("*"))
    refs = sorted((packs[-1] / "ref").glob("net*/*.dll"))
    return [str(dotnet), str(Path(root.rstrip("]")) / version / "Roslyn/bincore/csc.dll")], refs


def _compile(tmp_path, context, usings, scripts, api, context_name):
    """Compile scripts with the broker's wrapper (ScriptCompiler.BuildSource) at C# 7.3."""
    command, refs = _csc()
    units = [context]
    for index, (label, code) in enumerate(scripts):
        units.append("namespace Gen%d {\n%s\n  public static class Entry {\n"
                     "    public static object Run(%s ctx) {\n      var UIApp = ctx.UIApp;\n"
                     "      var UIDoc = ctx.UIDoc;\n      var Doc   = ctx.Doc;\n      object result = null;\n"
                     "      // %s\n%s\n      ctx.result = result;\n      return result;\n    }\n  }\n}"
                     % (index, "".join("  using %s;\n" % u for u in usings), context_name, label, code))
    source = tmp_path / "verbs.cs"
    source.write_text("\n".join(units), encoding="utf-8")
    built = subprocess.run(command + ["/nologo", "/noconfig", "/nostdlib+", "/target:library", "/langversion:7.3",
                                      "/nowarn:1701,1702", "/out:" + str(tmp_path / "verbs.dll"), str(source)]
                           + ["/r:" + str(p) for p in refs] + ["/r:" + str(p) for p in api],
                           capture_output=True, text=True, timeout=300)
    assert built.returncode == 0, built.stdout[-6000:] + built.stderr[-2000:]


def _build_core(tmp_path, folder):
    """The real broker Core for this Revit year (REVIT2024_OR_GREATER, as the csproj sets it)."""
    command, refs = _csc()
    shared = ROOT / "01.APP/bridges/sources/shared"
    core = tmp_path / "RevitMCPCore.dll"
    built = subprocess.run(command + ["/nologo", "/noconfig", "/nostdlib+", "/target:library", "/langversion:latest",
                                      "/define:REVIT2024_OR_GREATER", "/nowarn:1701,1702", "/out:" + str(core),
                                      str(ROOT / "01.APP/bridges/sources/revit_mcp_core/RevitMCPCore.cs")]
                           + [str(shared / n) for n in ("ScriptCompiler.cs", "ICoreEntryPoint.cs", "ReviewedCore.cs", "BridgeAuth.cs")]
                           + ["/r:" + str(p) for p in refs]
                           + ["/r:" + str(folder / "RevitAPI.dll"), "/r:" + str(folder / "RevitAPIUI.dll")],
                           capture_output=True, text=True, timeout=300)
    assert built.returncode == 0, built.stdout[-6000:] + built.stderr[-2000:]
    return core

def _net8_revit_years():
    years = []
    for folder in sorted(PROGRAMS.glob("Revit 20[2-9][0-9]")):
        if int(folder.name[-4:]) >= 2025 and (folder / "RevitAPI.dll").is_file():
            years.append(folder)
    return years


@pytest.mark.parametrize("folder", _net8_revit_years() or [pytest.param(None, marks=pytest.mark.skip("no Revit 2025+ API installed"))],
                         ids=lambda f: getattr(f, "name", "none"))
def test_every_revit_script_compiles_against_the_installed_revit_api_and_core(tmp_path, folder):
    """Rule F20: every revit.* script, old reads included, on Revit 2025+ where IntegerValue is gone."""
    core = _build_core(tmp_path, folder)
    scripts = [(op, revit._script_for(op, REVIT_SAMPLE)) for op in sorted(GEOMETRY)]
    scripts.append(("volume-box", revit._script_for("revit.find_elements_in_volume",
                                                   {"volume": {"min": [0, 0, 0], "max": [3, 4, 2.5]}, "match": "inside"})))
    scripts.append(("complexity-by-category", revit._script_for("revit.analyze_geometry_complexity", {"categories": ["Walls"]})))
    rows = {"elements": [{"id": 11}], "parameter": "Mark", "value": "A1", "category": "Walls",
            "rows": [{"number": "A101", "name": "Plan"}], "number_format": "A{index:03d}", "name_format": "S{index}"}
    for op in sorted(set(revit._READS) | {"revit.elements_of_category", "revit.get_parameter",
                                          "revit.set_parameter_by_name", "revit.create_sheets", "revit.renumber_rename"}):
        scripts.append((op, revit._script_for(op, rows)))
    for version in ("2013", "2018"):
        scripts.append(("dwg-export-" + version, revit._dwg_script(Path(r"C:\Model.rvt"), Path(r"C:\Output"),
                                                               "Office DWG export", version, [101, 202], "ISO13567", True)))
    # The library authoring cards send their scripts through the same broker.
    scripts += [("tag-rooms", library_engines._TAG_ROOMS),
                ("place-tags", library_engines._PLACE_TAGS % (json.dumps("Doors"), "true")),
                ("place-on-existing-or-new-sheet", library_engines._PLACE_ON_SHEET % (json.dumps("A101"), json.dumps("Plan"), revit.title_block_lookup("", first_if_unset=True), "")),
                ("place-on-new-sheet-with-title-block", library_engines._PLACE_ON_SHEET % (json.dumps("A102"), json.dumps("Plan"), revit.title_block_lookup("Office A1 title block"), revit.TITLE_BLOCK_READBACK)),
                ("create-sheet-with-title-block", revit._script_for("revit.create_sheets", {**rows, "title_block": "Office A1 title block"})),
                *[("export-pdf-" + fmt + "-" + mode,
                   library_engines._EXPORT_PDF % (json.dumps(r"C:\out"), wanted, mode, json.dumps(project_set), fmt, "BlackLine"))
                  for fmt in library_engines.PDF_PAPER_FORMATS.values()
                  for wanted, mode, project_set in ((json.dumps("A101"), "false", ""), ("", "true", ""),
                                                  ("", "true", "Office issue set"), ("", "true", "Current sheet only"))]]
    _compile(tmp_path, "", ["System", "System.Collections.Generic", "System.Linq", "Autodesk.Revit.DB",
                            "Autodesk.Revit.UI"], scripts, [folder / "RevitAPI.dll", folder / "RevitAPIUI.dll", core],
             "global::RevitMCPCore.ScriptContext")

def _autocad_years():
    return [f for f in sorted(PROGRAMS.glob("AutoCAD 20[2-9][0-9]"))
            if int(f.name[-4:]) >= 2025 and (f / "acdbmgd.dll").is_file()]


@pytest.mark.parametrize("folder", _autocad_years() or [pytest.param(None, marks=pytest.mark.skip("no AutoCAD 2025+ API installed"))],
                         ids=lambda f: getattr(f, "name", "none"))
def test_every_autocad_verb_compiles_against_the_installed_autocad_api(tmp_path, folder):
    context = ("namespace AcadMCP { public class AcadScriptContext { public Autodesk.AutoCAD.ApplicationServices.Document Doc; "
               "public Autodesk.AutoCAD.DatabaseServices.Database Db; public Autodesk.AutoCAD.EditorInput.Editor Ed; "
               "public object UIApp; public object UIDoc; public object result; } }")
    scripts = [(op, acad._script_for(op, ACAD_SAMPLE)) for op in sorted(acad.AUTOCAD_VERBS)]
    scripts.append(("modify-colour-only", acad._script_for("autocad.layer_modify", {"name": "A-WALL", "color": 1})))
    scripts.append(("drawing-identity", acad._IDENTITY))
    guarded = _Broker({"status": "ok", "result": {}})
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(acad, "_call", guarded)
        patch.setattr(acad, "_require_write_grant", lambda op, a: {"digest": "g"})
        patch.setattr(acad, "broker_sessions", lambda service: [{"port": 48890, "pid": 7, "service": "acad-mcp"}])
        acad.invoke("autocad.layer_freeze", {"name": "A-WALL", "drawing_target": DRAWING_A})
    scripts.append(("drawing-guard", guarded.calls[0][2]["code"]))
    _compile(tmp_path, context, ["System", "System.Collections.Generic", "System.Linq",
                                 "Autodesk.AutoCAD.ApplicationServices", "Autodesk.AutoCAD.DatabaseServices",
                                 "Autodesk.AutoCAD.EditorInput", "Autodesk.AutoCAD.Geometry", "Autodesk.AutoCAD.Runtime"],
             scripts, [folder / name for name in ("acdbmgd.dll", "acmgd.dll", "accoremgd.dll")],
             "global::AcadMCP.AcadScriptContext")


def test_every_folded_verb_is_declared_and_carried_out_both_ways():
    declared_revit = {row["op_id"] for row in REVIT_OPERATIONS}
    assert GEOMETRY <= declared_revit and len(GEOMETRY) == 12
    declared_acad = {row["op_id"]: row for row in AUTOCAD_OPERATIONS}
    assert set(declared_acad) == set(acad.AUTOCAD_VERBS) and len(declared_acad) == 13
    for op, row in declared_acad.items():
        assert (row["kind"] == "write") == (op in acad.AUTOCAD_WRITE_OPS)
        if row["kind"] == "write":
            assert row["inputs"][-1]["id"] == "grant" and row["destructive"]
    for row in REVIT_OPERATIONS:
        if row["op_id"] in GEOMETRY:
            assert row["kind"] == "read" and not row["destructive"]
            arguments = {f["id"]: REVIT_SAMPLE.get(f["id"], f["default"]) for f in row["inputs"] if f["id"] != "instance"}
            if row["op_id"] == "revit.find_elements_in_volume":
                arguments.pop("volume")
            assert revit._script_for(row["op_id"], arguments).startswith(revit._GEO_PRELUDE)


class _Broker:
    """A recorded broker: every /exec body it was sent, and one canned answer."""

    def __init__(self, answer):
        self.calls, self.answer = [], answer

    def __call__(self, port, route, body=None, timeout=None):
        self.calls.append((port, route, body))
        return dict(self.answer)


def _no_host(*_a, **_k):
    raise AssertionError("a refused verb must not reach any host")


# tests/test_symbol_names.py upstream: anything that could end a macro segment.
PAYLOADS = ["CENTER\n_ERASE ALL\n", "CENTER;_ERASE ALL", "CENTER\r_QUIT", 'CENTER"', "CENTER|X", "CENTER<X",
            "CENTER>X", "CENTER?X", "CENTER*X", "CENTER,X", "CENTER=X", "CENTER:X", "CENTER/X", "CENTER\\X", "   "]


@pytest.mark.parametrize("payload", PAYLOADS)
def test_an_illegal_symbol_name_is_refused_before_autocad_is_asked(monkeypatch, payload):
    monkeypatch.setattr(acad, "_call", _no_host)
    monkeypatch.setattr(acad, "broker_sessions", _no_host)
    monkeypatch.setattr(acad, "_require_write_grant", lambda op, args: {"digest": "g"})
    for op, args in (("autocad.layer_create", {"name": payload}), ("autocad.layer_lock", {"name": payload}),
                     ("autocad.layer_create", {"name": "OK", "linetype": payload}),
                     ("autocad.linetype_load", {"name": payload})):
        with pytest.raises(ValueError) as refused:
            acad.invoke(op, args)
        assert payload.strip() == "" or payload not in str(refused.value)  # never echoed back


@pytest.mark.parametrize("name", ["CENTER", "HIDDEN2", "DASHDOT", "ACAD_ISO02W100", "My-Linetype_01"])
def test_ordinary_names_pass_the_symbol_rule(name):
    assert acad.sanitize_symbol_name(name, kind="linetype") == name


@pytest.mark.parametrize("given,stored", [(0.25, 25), (0.35, 35), (2.0, 200), (25, 25), (211, 211),
                                          (-3, -3), (-1, -1), (0, 0), (0.5, 50)])
def test_lineweight_millimetres_and_hundredths_both_land_on_autocad_values(given, stored):
    assert acad.normalize_lineweight(given) == stored


@pytest.mark.parametrize("bad", [0.27, 33, 300, True])
def test_a_lineweight_autocad_does_not_have_is_refused(bad):
    with pytest.raises(ValueError):
        acad.normalize_lineweight(bad)


@pytest.mark.parametrize("args", [{"name": "A", "color": 0}, {"name": "A", "color": 256}, {"name": "A", "color": 2.5},
                                  {"name": "A", "color": "red"}])
def test_layer_colour_must_be_an_aci_index(monkeypatch, args):
    monkeypatch.setattr(acad, "_call", _no_host)
    monkeypatch.setattr(acad, "_require_write_grant", lambda op, a: {"digest": "g"})
    with pytest.raises(ValueError):
        acad.invoke("autocad.layer_modify", args)


@pytest.mark.parametrize("name", ["0", "Defpoints", "DEFPOINTS"])
def test_autocad_owned_layers_are_never_deleted(monkeypatch, name):
    monkeypatch.setattr(acad, "_call", _no_host)
    monkeypatch.setattr(acad, "_require_write_grant", lambda op, a: {"digest": "g"})
    with pytest.raises(ValueError):
        acad.invoke("autocad.layer_delete", {"name": name})


@pytest.mark.parametrize("file", [r"C:\evil\x.lin", "../x.lin", "x.txt", "a;b.lin"])
def test_linetype_file_is_a_bare_lin_name_only(monkeypatch, file):
    monkeypatch.setattr(acad, "_call", _no_host)
    monkeypatch.setattr(acad, "_require_write_grant", lambda op, a: {"digest": "g"})
    with pytest.raises(ValueError):
        acad.invoke("autocad.linetype_load", {"name": "CENTER", "file": file})


@pytest.mark.parametrize("op", sorted(acad.AUTOCAD_WRITE_OPS))
def test_every_autocad_write_needs_an_approval_before_any_host(monkeypatch, op):
    monkeypatch.setattr(acad, "_call", _no_host)
    monkeypatch.setattr(acad, "broker_sessions", _no_host)
    with pytest.raises(ValueError, match="approval grant"):
        acad.invoke(op, dict(ACAD_SAMPLE))


def test_autocad_read_runs_on_the_one_acad_broker_and_returns_its_rows(monkeypatch):
    broker = _Broker({"status": "ok", "result": [{"name": "0", "current": True}]})
    monkeypatch.setattr(acad, "_call", broker)
    monkeypatch.setattr(acad, "broker_sessions", lambda service: [
        {"port": 48890, "pid": 7, "document": "plan.dwg", "acad_version": "25.1", "service": "acad-mcp"}]
        if service == "acad" else _no_host())
    answer = acad.invoke("autocad.layer_list", {})
    assert answer["result"] == [{"name": "0", "current": True}] and answer["port"] == 48890
    (port, route, body), = broker.calls
    assert (port, route, body["transaction_name"]) == (48890, "/exec", "ArchHub read")
    assert "receipt" not in answer


def test_autocad_write_with_approval_sends_names_as_data_and_returns_a_receipt(monkeypatch):
    broker = _Broker({"status": "ok", "result": {"ok": True, "layer": "A-WALL", "frozen": True}})
    monkeypatch.setattr(acad, "_call", broker)
    monkeypatch.setattr(acad, "broker_sessions", lambda service: [{"port": 48891, "pid": 8, "service": "acad-mcp"}])
    monkeypatch.setattr(acad, "_require_write_grant", lambda op, a: {"digest": "grant-1"})
    with pytest.raises(acad.AutoCADUnreachable, match="no reviewed AutoCAD drawing"):
        acad.invoke("autocad.layer_freeze", {"name": "A-WALL", "grant": {}})
    with pytest.raises(acad.AutoCADUnreachable, match="session changed"):
        acad.invoke("autocad.layer_freeze", {"name": "A-WALL", "grant": {}, "drawing_target": {**DRAWING_A, "port": 48891}})
    assert broker.calls == []
    answer = acad.invoke("autocad.layer_freeze", {"name": "A-WALL", "grant": {},
                                                  "drawing_target": {**DRAWING_A, "port": 48891, "pid": 8}})
    assert answer["ok"] and answer["receipt"]["grant_digest"] == "grant-1"
    code = broker.calls[0][2]["code"]
    assert code.startswith('if (Doc.Name != "plan.dwg" || Doc.Database.Filename != "C:/court/plan.dwg" '
                           "|| Doc.Database.FingerprintGuid.Trim('{', '}') != \"0a1b2c3d-0000-4000-8000-000000000001\") throw")
    declared = re.search(r'string name = (".*?");', code).group(1)
    assert json.loads(declared) == "A-WALL" and broker.calls[0][2]["transaction_name"] == "ArchHub write"


def test_two_autocad_sessions_without_a_choice_are_refused(monkeypatch):
    monkeypatch.setattr(acad, "_call", _no_host)
    monkeypatch.setattr(acad, "broker_sessions", lambda service: [{"port": 48890, "pid": 1}, {"port": 48891, "pid": 2}])
    with pytest.raises(acad.AutoCADUnreachable, match="2 AutoCAD sessions"):
        acad.invoke("autocad.layer_list", {})


def test_an_unknown_autocad_verb_is_refused_by_name():
    with pytest.raises(acad.AutoCADUnreachable):
        acad.invoke("autocad.invented", {})
    with pytest.raises(acad.AutoCADUnreachable):
        acad.invoke("revit.list_levels", {})


@pytest.mark.parametrize("op,args", [
    ("revit.get_element_bounding_box", {}),
    ("revit.get_element_bounding_box", {"elements": ["11; Doc.Delete"]}),
    ("revit.get_element_bounding_box", {"elements": [True]}),
    ("revit.measure_distance_between_elements", {"element_id_1": 1}),
    ("revit.clash_detection", {"categories_a": ["Walls"]}),
    ("revit.clash_detection", {"categories_a": ["W"], "categories_b": ["D"], "strategy": "magic"}),
    ("revit.raycast_from_point", {"view3d_id": 1, "x": 0, "y": 0, "z": 0, "dir_x": 0, "dir_y": 0, "dir_z": 0}),
    ("revit.raycast_from_point", {"view3d_id": 1, "x": float("nan"), "y": 0, "z": 0, "dir_x": 1, "dir_y": 0, "dir_z": 0}),
    ("revit.find_elements_in_volume", {}),
    ("revit.find_elements_in_volume", {"room_id": 3, "limit": 0}),
    ("revit.project_point_onto_face", {"element_id": 1, "x": 0, "y": 0, "z": 0, "face_index": -1}),
    ("revit.find_overlapping_elements", {}),
    ("revit.analyze_geometry_complexity", {}),
    ("revit.get_element_geometry", {"elements": [1], "sample_limit": 10000}),
])
def test_bad_geometry_arguments_are_refused_before_revit_is_asked(monkeypatch, op, args):
    monkeypatch.setattr(revit, "_call", _no_host)
    monkeypatch.setattr(revit, "live_sessions", _no_host)
    with pytest.raises(ValueError):
        revit.invoke(op, args)


def test_a_hostile_category_reaches_revit_as_one_string_literal(monkeypatch):
    hostile = 'Walls"); Doc.Delete(new ElementId(1)); //'
    broker = _Broker({"status": "ok", "result": {"overlaps": []}})
    monkeypatch.setattr(revit, "_call", broker)
    monkeypatch.setattr(revit, "live_sessions", lambda: [{"port": 48884, "pid": 3, "revit_version": "2027", "document": "A"}])
    answer = revit.invoke("revit.find_overlapping_elements", {"category": hostile})
    assert answer["result"] == {"overlaps": []} and answer["revit_version"] == "2027"
    (port, route, body), = broker.calls
    assert (port, route, body["transaction_name"]) == (48884, "/exec", "ArchHub read")
    literal = re.search(r'string category = (".*?(?<!\\)");', body["code"]).group(1)
    assert json.loads(literal) == hostile


def test_the_revit_read_node_hands_verb_inputs_through_but_never_an_approval(monkeypatch):
    seen = {}
    monkeypatch.setattr(revit, "live_sessions", lambda: [{"port": 48884, "pid": 3, "revit_version": "2027"}])
    monkeypatch.setattr(revit, "invoke", lambda op, args: seen.update(op=op, args=args) or {"result": [{"id": 11}]})
    out, _ = pipeline_engines.revit_read({"operation": "revit.compute_element_volume", "session": "48884",
                                             "elements": [11], "grant": {"digest": "x"}}, {})
    assert out == {"out": [{"id": 11}]} and seen["op"] == "revit.compute_element_volume"
    assert seen["args"] == {"elements": [11], "instance": "48884"}


def test_autocad_verb_node_runs_the_verb_and_carries_the_wired_approval(monkeypatch):
    seen = {}

    def fake_invoke(op, args):
        seen.update(op=op, args=args)
        return {"result": {"ok": True, "layer": "A-WALL", "locked": True}, "port": 48890,
                "receipt": {"operation": op, "grant_digest": "g"}}

    monkeypatch.setattr(acad, "invoke", fake_invoke)
    out, said = pipeline_engines.PIPELINE_ENGINES["autocad.verb"](
        {"operation": "autocad.layer_lock", "name": "A-WALL", "session": "48890"}, {"grant": {"digest": "g"}})
    assert seen == {"op": "autocad.layer_lock", "args": {"name": "A-WALL", "grant": {"digest": "g"}, "instance": "48890"}}
    assert out["out"]["locked"] is True and out["receipt"]["operation"] == "autocad.layer_lock"
    assert "autocad.layer_lock" in said


def test_every_folded_verb_carries_the_node_contract_effect_flag():
    """C2: anything that writes to a host model is side-effect; reads are pure."""
    for row in [*AUTOCAD_OPERATIONS, *(r for r in REVIT_OPERATIONS if r["op_id"] in GEOMETRY)]:
        assert row["effect"] == ("side-effect" if row["kind"] == "write" else "pure"), row["op_id"]
        assert all(field["type"] for field in row["inputs"])  # every socket is typed

def test_an_approved_autocad_write_still_passes_the_one_pending_write_decision(monkeypatch):
    """C3: approval alone is not enough; the exact pending value goes through enforce, as Revit writes do."""
    from nodelang import nodeslib_v2_engines as nodeslib
    monkeypatch.setattr(nodeslib, "_require_grant", lambda arguments, **_: {"digest": "g"})
    monkeypatch.setattr(acad, "_call", _no_host)
    monkeypatch.setattr(acad, "broker_sessions", _no_host)
    with pytest.raises(PermissionError, match="pending-write"):
        acad.invoke("autocad.layer_freeze", {"name": "A-WALL", "grant": {"digest": "g"}})
    with pytest.raises(PermissionError, match="pending-write"):
        acad.invoke("autocad.layer_freeze", {"name": "A-WALL", "grant": {"digest": "g"},
                                             "pending_write": {"operation": "autocad.layer_freeze",
                                                               "content": {"name": "OTHER"}}})


# --------------------------------------- typed host writes on the real approve path --

MODEL_A = {"port": 48884, "pid": 7, "document": "Plans A", "path": "C:/court/A.rvt", "project_id": "model-a"}
MODEL_B = {"port": 48884, "pid": 7, "document": "Plans B", "path": "C:/court/B.rvt", "project_id": "model-b"}
DRAWING_A = {"port": 48890, "pid": 7, "document": "plan.dwg", "path": "C:/court/plan.dwg",
             "project_id": "0a1b2c3d-0000-4000-8000-000000000001"}
DRAWING_B = {**DRAWING_A, "document": "site.dwg", "path": "C:/court/site.dwg",
             "project_id": "0a1b2c3d-0000-4000-8000-000000000002"}


@pytest.fixture
def court(tmp_path, monkeypatch):
    """A disposable profile and registered workspace; no socket may connect anywhere."""
    import socket
    from nodelang.nograph_server import JsonFile
    founder_decision.server_started(monkeypatch)  # the Studio approve route and WhatsApp path hold its capability

    def no_network(*args, **kwargs):
        pytest.fail("This disposable court must not connect to a real host.")
    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(revit, "_call", no_network)
    monkeypatch.setattr(acad, "_call", no_network)
    for key in ("USERPROFILE", "HOME", "LOCALAPPDATA", "APPDATA"):
        (tmp_path / key).mkdir()
        monkeypatch.setenv(key, str(tmp_path / key))
    state = tmp_path / "state"
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(state))
    monkeypatch.setenv("WORKSHOP_STATE_DIR", str(tmp_path / "workshop"))
    root = tmp_path / "court-project"
    root.mkdir()
    JsonFile(state / "settings/workspaces.json", {"roots": []}).write(
        {"roots": [{"root_id": "court", "path": str(root), "privacy": "private", "name": "Court"}]})
    return root


def _run_held(root, title, writer, value):
    """Write a two-node Canvas document (rows -> writer), Run it, and return its path and Approve card."""
    from nodelang import session_files
    from nodelang.hook_decision import ask_reviews
    document = session_files.new_document(title)
    document["nodes"] = [
        {"id": "rows", "item": "n_list", "type": "data.list", "params": {"value": value}, "position": {"x": 0, "y": 0}},
        {**writer, "id": "write", "position": {"x": 260, "y": 0}}]
    document["wires"] = [{"id": "w1", "from": {"node": "rows", "socket": "value"}, "to": {"node": "write", "socket": "elements"}}]
    path = root / "write.archhub"
    session_files.write_document(path, document)
    waiting = session_files.SessionFiles(root / "sessions").dispatch(
        {"action": "run", "path": str(path), "document": session_files.read_document(path)})
    return path, next(row for row in ask_reviews() if row["id"] == waiting["approvalId"])


def _renumber_node():
    from nodelang import session_files
    item = next(row for row in session_files.catalogue() if row["id"] == "b_renumber")
    return {"item": item["id"], "type": item["engine"],
            "params": {**item["params"], "number_format": "A-{index:03d}", "name_format": "Plan {index}"}}


def _renumber_substituted(arguments, change):
    """A valid but unapproved variant of the approved adapter call; the original grant is kept."""
    import copy
    changed = copy.deepcopy(arguments)
    content = changed["pending_write"]["content"]
    if change == "number":
        changed["number_pattern"] = content["number_pattern"] = "B-{index:03d}"
    elif change == "name":
        changed["name_pattern"] = content["name_pattern"] = "Section {index}"
    elif change == "elements":
        changed["elements"] = content["elements"] = [{"id": 32}, {"id": 31}]
    elif change == "model":
        changed["model_target"] = content["model_target"] = dict(MODEL_B)
        changed["pending_write"]["target"] = "revit://renumber-rename/" + MODEL_B["project_id"]
    elif change == "missing grant":
        changed.pop("grant")
    elif change == "forged grant":
        changed["grant"] = {**changed["grant"], "digest": "f" * 64}
    return changed


def test_an_approved_renumber_passes_the_real_adapter_and_compiler_once(court, monkeypatch):
    """No broker, grant or compiler stub: Run -> card -> approve -> adapter grant -> compiler -> one Revit /exec.

    Inside the real release a valid but unapproved number format, name format, element list or model, and a
    missing, forged or replayed grant, are each refused before Revit is asked."""
    import copy
    from nodelang import session_files
    from founder_decision import ask_apply
    monkeypatch.setattr(revit, "sheet_target", lambda instance=None: dict(MODEL_A))
    monkeypatch.setattr(revit, "live_sessions", lambda: [{"port": 48884, "pid": 7, "revit_version": "2027"}])
    sent = []
    monkeypatch.setattr(revit, "_execute", lambda session, script, transaction, **k: sent.append((script, transaction)) or
                        {"status": "ok", "result": [{"id": 31, "number": "A-001", "name": "Plan 1"},
                                                    {"id": 32, "number": "A-002", "name": "Plan 2"}]})
    real_invoke, dispatched, refused = revit.invoke, [], {}

    def invoke(operation, arguments):
        if operation == "revit.renumber_rename" and not dispatched:
            for change in ("number", "name", "elements", "model", "missing grant", "forged grant"):
                with pytest.raises((ValueError, PermissionError)) as error:
                    real_invoke(operation, _renumber_substituted(arguments, change))
                refused[change] = str(error.value)
                assert sent == [], change
            dispatched.append(copy.deepcopy(arguments))
            answer = real_invoke(operation, arguments)
            with pytest.raises((ValueError, PermissionError)) as error:
                real_invoke(operation, arguments)  # the same grant a second time
            refused["replayed grant"] = str(error.value)
            return answer
        return real_invoke(operation, arguments)
    monkeypatch.setattr(revit, "invoke", invoke)
    path, card = _run_held(court, "Renumber", _renumber_node(), '[{"id": 31}, {"id": 32}]')
    assert sent == []
    assert "31  number: A-001  name: Plan 1" in card["text"] and "32  number: A-002  name: Plan 2" in card["text"]
    ask_apply(card["id"], card["input_digest"], "approve")
    result = next(n for n in session_files.read_document(path)["nodes"] if n["id"] == "write")["result"]
    assert result["status"] == "Done", result
    assert set(refused) == {"number", "name", "elements", "model", "missing grant", "forged grant", "replayed grant"}, refused
    call, = dispatched
    assert {k: v for k, v in call.items() if k not in ("grant", "mods_store")} == {
        "elements": [{"id": 31}, {"id": 32}], "number_pattern": "A-{index:03d}", "name_pattern": "Plan {index}",
        "model_target": MODEL_A, "pending_write": {
            "kind": "renumber-rename", "operation": "revit.renumber_rename", "intent": "RENUMBER",
            "author": "archhub/canvas", "why": "Renumber or rename the reviewed elements in the Revit model.",
            "target": "revit://renumber-rename/model-a",
            "content": {"elements": [{"id": 31}, {"id": 32}], "number_pattern": "A-{index:03d}",
                        "name_pattern": "Plan {index}", "model_target": MODEL_A}}}
    assert call["grant"]["action"] == "revit.renumber_rename" and call["grant"]["approval_id"] == card["id"]
    (script, transaction), = sent
    assert transaction == "ArchHub write"
    assert script.startswith('if (Doc.Title != "Plans A" || Doc.PathName != "C:/court/A.rvt" '
                             '|| Doc.ProjectInformation.UniqueId != "model-a") throw')
    for line in ('string numberPattern = "A-{index:03d}";', 'string namePattern = "Plan {index}";',
                 "var wanted = new int[] { 31, 32 };"):
        assert line in script, line
    ask_apply(card["id"], card["input_digest"], "approve")
    assert len(sent) == 1  # one approval, one write


@pytest.mark.parametrize("change", [None, "target", "operation", "intent", "author", "wildcard id", "duplicate id",
                                    "no elements", "format spec", "positional brace", "lone brace", "control",
                                    "too long", "no format", "model", "extra argument", "missing field"])
def test_renumber_compiler_binds_the_reviewed_write(change):
    from nodelang.enforce import inspect_pending
    from nodelang.nodeslib_v2_engines import renumber_effect
    pending = renumber_effect({"number_format": "A-{index:03d}", "name_format": "Plan {index}"},
                              {"elements": [{"id": 31, "name": "Plan"}, {"id": "32"}]}, dict(MODEL_A))["pending_write"]
    content = pending["content"]
    assert set(content) == {"elements", "number_pattern", "name_pattern", "model_target"}
    edit = {
        "target": lambda: pending.update(target="revit://renumber-rename/model-b"),
        "operation": lambda: pending.update(operation="revit.set_parameter_by_name"),
        "intent": lambda: pending.update(intent="PARAMSET"),
        "author": lambda: pending.update(author="codex"),
        "wildcard id": lambda: content.update(elements=[{"id": "*"}]),
        "duplicate id": lambda: content.update(elements=[{"id": 31}, {"id": "31"}]),
        "no elements": lambda: content.update(elements=[]),
        "format spec": lambda: content.update(number_pattern="A-{index:N2}"),
        "positional brace": lambda: content.update(name_pattern="Plan {0}"),
        "lone brace": lambda: content.update(name_pattern="Plan }"),
        "control": lambda: content.update(name_pattern="Plan\n{index}"),
        "too long": lambda: content.update(name_pattern="P" * 129),
        "no format": lambda: content.update(number_pattern="", name_pattern=""),
        "model": lambda: content.update(model_target={**MODEL_A, "extra": 1}),
        "extra argument": lambda: content.update(unexpected=True),
        "missing field": lambda: content.pop("name_pattern"),
    }
    if change:
        edit[change]()
    checked = inspect_pending(pending)
    if change is None:
        assert checked["ok"], checked["diagnostics"]
    else:
        assert not checked["ok"] and any(row["code"] in ("E0009", "E0010") for row in checked["diagnostics"]), checked


def test_a_renumber_format_outside_the_reviewed_grammar_never_reaches_a_card():
    from nodelang.nodeslib_v2_engines import index_format, renumber_effect
    assert [index_format("A-{index:03d}/{index}/{index:d}", 7)] == ["A-007/7/7"]
    for bad in ({"name_format": "{0:N2}"}, {"name_format": "x" * 129}, {}):
        with pytest.raises(ValueError):
            renumber_effect(bad, {"elements": [{"id": 31}]}, dict(MODEL_A))


def test_an_agent_grant_without_a_typed_renumber_never_reaches_revit(monkeypatch):
    """The non-Canvas grant path carries no renumber-rename pending write: before_write_hooks refuses it."""
    from nodelang import nodeslib_v2_engines as engines
    request = {"elements": [{"id": 7}], "number_pattern": "A{index}", "name_pattern": ""}
    grant = {"digest": "agent-grant", "caller": "codex", "session": "court", "work": "w",
             "action": "revit.renumber_rename", "scope": "revit.write", "input_digest": engines._digest_payload(request)}
    monkeypatch.setattr(engines, "_WRITE_GRANT_VERIFIER", lambda envelope: {"ok": True})
    monkeypatch.setattr(revit, "live_sessions", lambda: pytest.fail("an untyped write reached Revit discovery"))
    monkeypatch.setattr(revit, "_execute", lambda *a, **k: pytest.fail("an untyped write reached Revit"))
    with pytest.raises(PermissionError, match="pending-write"):
        engines.revit_renumber_rename({"number_format": "A{index}", "grant": grant}, {"elements": [{"id": 7}]})


def _acad_host(monkeypatch, drawing):
    """Only the AutoCAD socket is faked: one acad-mcp session; the identity read answers ``drawing``."""
    calls = []
    monkeypatch.setattr(acad, "broker_sessions", lambda service: [
        {"port": 48890, "pid": 7, "service": "acad-mcp", "document": "plan.dwg"}] if service == "acad" else [])

    def call(port, route, body=None, timeout=None):
        calls.append((port, route, dict(body or {})))
        if body["code"] == acad._IDENTITY:
            return {"status": "ok", "result": [drawing["document"], drawing["path"], "{%s}" % drawing["project_id"]]}
        return {"status": "ok", "result": {"name": "A-WALL", "color": 3, "linetype": "DASHED", "lineweight": 35}}
    monkeypatch.setattr(acad, "_call", call)
    return calls


def _layer_substituted(arguments, change):
    """A valid but unapproved variant of the approved adapter call; the original grant is kept."""
    import copy
    changed = copy.deepcopy(arguments)
    content = changed["pending_write"]["content"]
    if change in ("name", "color", "linetype", "lineweight"):
        changed[change] = content[change] = {"name": "A-DOOR", "color": 4, "linetype": "CENTER", "lineweight": 50}[change]
    elif change == "drawing":
        changed["drawing_target"] = content["drawing_target"] = dict(DRAWING_B)
        changed["pending_write"]["target"] = "autocad://layer-create/" + DRAWING_B["project_id"]
    elif change == "missing grant":
        changed.pop("grant")
    elif change == "forged grant":
        changed["grant"] = {**changed["grant"], "digest": "f" * 64}
    return changed


def test_an_approved_autocad_layer_write_passes_the_real_adapter_and_compiler_once(court, monkeypatch):
    """No broker, grant or compiler stub: Run -> card -> approve -> adapter grant -> compiler -> one AutoCAD /exec.

    Inside the real release a valid but unapproved name, colour, linetype, lineweight or drawing, and a missing,
    forged or replayed grant, are each refused before AutoCAD is asked to write."""
    import copy
    from nodelang import session_files
    from founder_decision import ask_apply
    from nodelang.hook_decision import ask_reviews
    calls = _acad_host(monkeypatch, DRAWING_A)
    writes = lambda: [c for c in calls if c[2]["transaction_name"] == "ArchHub write"]
    real_invoke, dispatched, refused = acad.invoke, [], {}

    def invoke(operation, arguments):
        if operation == "autocad.layer_create" and not dispatched:
            for change in ("name", "color", "linetype", "lineweight", "drawing", "missing grant", "forged grant"):
                with pytest.raises((ValueError, PermissionError, acad.AutoCADUnreachable)) as error:
                    real_invoke(operation, _layer_substituted(arguments, change))
                refused[change] = str(error.value)
                assert writes() == [], change
            dispatched.append(copy.deepcopy(arguments))
            answer = real_invoke(operation, arguments)
            with pytest.raises((ValueError, PermissionError)) as error:
                real_invoke(operation, arguments)  # the same grant a second time
            refused["replayed grant"] = str(error.value)
            return answer
        return real_invoke(operation, arguments)
    monkeypatch.setattr(acad, "invoke", invoke)
    item = next(row for row in session_files.catalogue() if row["id"] == "autocad_layer_create")
    document = session_files.new_document("Layer")
    document["nodes"] = [{"id": "write", "item": item["id"], "type": item["engine"], "position": {"x": 0, "y": 0},
                          "params": {**item["params"], "name": "A-WALL", "color": 3, "linetype": "DASHED", "lineweight": 0.35}}]
    path = court / "layer.archhub"
    session_files.write_document(path, document)
    waiting = session_files.SessionFiles(court / "sessions").dispatch(
        {"action": "run", "path": str(path), "document": session_files.read_document(path)})
    card = next(row for row in ask_reviews() if row["id"] == waiting["approvalId"])
    assert writes() == []
    for line in ("Drawing: C:/court/plan.dwg", "Layer: A-WALL", "Colour index: 3", "Linetype: DASHED", "Lineweight: 35"):
        assert line in card["text"], card["text"]
    ask_apply(card["id"], card["input_digest"], "approve")
    result = next(n for n in session_files.read_document(path)["nodes"] if n["id"] == "write")["result"]
    assert result["status"] == "Done", result
    assert set(refused) == {"name", "color", "linetype", "lineweight", "drawing", "missing grant", "forged grant",
                            "replayed grant"}, refused
    call, = dispatched
    content = {"name": "A-WALL", "color": 3, "linetype": "DASHED", "lineweight": 35, "drawing_target": DRAWING_A}
    assert {k: v for k, v in call.items() if k not in ("grant", "mods_store", "instance")} == {**content, "pending_write": {
        "kind": "autocad-layer", "operation": "autocad.layer_create", "intent": "ACADLAYER", "author": "archhub/canvas",
        "why": "Change the reviewed layer in the AutoCAD drawing.",
        "target": "autocad://layer-create/" + DRAWING_A["project_id"], "content": content}}
    assert call["grant"]["action"] == "autocad.layer_create" and call["grant"]["scope"] == "autocad.write"
    (port, route, body), = writes()
    assert (port, route) == (48890, "/exec")
    assert body["code"].startswith('if (Doc.Name != "plan.dwg" || Doc.Database.Filename != "C:/court/plan.dwg" '
                                   "|| Doc.Database.FingerprintGuid.Trim('{', '}') != \"%s\") throw" % DRAWING_A["project_id"])
    for line in ('string name = "A-WALL";', "int color = 3;", 'string linetype = "DASHED";', "int lineweight = 35;"):
        assert line in body["code"], line
    ask_apply(card["id"], card["input_digest"], "approve")
    assert len(writes()) == 1  # one approval, one write


def test_a_layer_write_on_another_drawing_at_release_is_refused(court, monkeypatch):
    from nodelang import session_files
    from founder_decision import ask_apply
    from nodelang.hook_decision import ask_reviews
    held = {"drawing": DRAWING_A}
    calls = []
    monkeypatch.setattr(acad, "broker_sessions", lambda service: [{"port": 48890, "pid": 7, "service": "acad-mcp"}])
    monkeypatch.setattr(acad, "_call", lambda port, route, body=None, timeout=None: calls.append(body) or (
        {"status": "ok", "result": [held["drawing"]["document"], held["drawing"]["path"], held["drawing"]["project_id"]]}
        if body["code"] == acad._IDENTITY else pytest.fail("a write reached AutoCAD")))
    item = next(row for row in session_files.catalogue() if row["id"] == "autocad_layer_freeze")
    document = session_files.new_document("Freeze")
    document["nodes"] = [{"id": "write", "item": item["id"], "type": item["engine"], "position": {"x": 0, "y": 0},
                          "params": {**item["params"], "name": "A-WALL"}}]
    path = court / "freeze.archhub"
    session_files.write_document(path, document)
    waiting = session_files.SessionFiles(court / "sessions").dispatch(
        {"action": "run", "path": str(path), "document": session_files.read_document(path)})
    card = next(row for row in ask_reviews() if row["id"] == waiting["approvalId"])
    held["drawing"] = DRAWING_B
    ask_apply(card["id"], card["input_digest"], "approve")
    result = next(n for n in session_files.read_document(path)["nodes"] if n["id"] == "write")["result"]
    assert result["status"] != "Done" and "drawing changed" in str(result), result


_LAYER_VERBS = sorted(op for op in acad.LAYER_WRITE_OPS)


@pytest.mark.parametrize("op", _LAYER_VERBS)
def test_every_layer_verb_has_one_exact_compiler_rule(op):
    from nodelang.enforce import inspect_pending
    pending = acad.layer_effect(op, {"name": "A-WALL", "color": 3, "linetype": "DASHED", "lineweight": 0.35},
                                dict(DRAWING_A))["pending_write"]
    style = op in ("autocad.layer_create", "autocad.layer_modify")
    assert set(pending["content"]) == ({"name", "color", "linetype", "lineweight", "drawing_target"} if style
                                       else {"name", "drawing_target"})
    checked = inspect_pending(pending)
    assert checked["ok"], checked["diagnostics"]
    pending["target"] = pending["target"].replace(op[len("autocad.layer_"):].replace("_", "-"), "create" if not style else "delete")
    assert not inspect_pending(pending)["ok"]  # a valid write named as another verb


@pytest.mark.parametrize("change", ["target", "operation", "linetype verb", "intent", "author", "name control",
                                    "name forbidden", "name padded", "name long", "name list", "color zero",
                                    "color 256", "color text", "linetype forbidden", "lineweight", "lineweight mm",
                                    "drawing", "extra argument", "missing field", "delete protected"])
def test_layer_compiler_binds_the_reviewed_write(change):
    from nodelang.enforce import inspect_pending
    pending = acad.layer_effect("autocad.layer_create", {"name": "A-WALL", "color": 3, "linetype": "DASHED",
                                                         "lineweight": 0.35}, dict(DRAWING_A))["pending_write"]
    content = pending["content"]
    edit = {
        "target": lambda: pending.update(target="autocad://layer-create/" + DRAWING_B["project_id"]),
        "operation": lambda: pending.update(operation="autocad.layer_purge"),
        "linetype verb": lambda: pending.update(operation="autocad.linetype_load"),
        "intent": lambda: pending.update(intent="PARAMSET"),
        "author": lambda: pending.update(author="codex"),
        "name control": lambda: content.update(name="A-WALL\n_ERASE"),
        "name forbidden": lambda: content.update(name="A*"),
        "name padded": lambda: content.update(name=" A-WALL"),
        "name long": lambda: content.update(name="A" * 256),
        "name list": lambda: content.update(name=["A-WALL"]),
        "color zero": lambda: content.update(color=0),
        "color 256": lambda: content.update(color=256),
        "color text": lambda: content.update(color="3"),
        "linetype forbidden": lambda: content.update(linetype="DASHED;X"),
        "lineweight": lambda: content.update(lineweight=33),
        "lineweight mm": lambda: content.update(lineweight=0.35),
        "drawing": lambda: content.update(drawing_target={**DRAWING_A, "extra": 1}),
        "extra argument": lambda: content.update(file="acad.lin"),
        "missing field": lambda: content.pop("lineweight"),
        "delete protected": lambda: (pending.update(operation="autocad.layer_delete",
                                                    target="autocad://layer-delete/" + DRAWING_A["project_id"]),
                                     [content.pop(k) for k in ("color", "linetype", "lineweight")],
                                     content.update(name="Defpoints")),
    }
    edit[change]()
    checked = inspect_pending(pending)
    assert not checked["ok"] and any(row["code"] in ("E0009", "E0010") for row in checked["diagnostics"]), checked


def test_an_agent_grant_without_a_typed_layer_write_never_reaches_autocad(monkeypatch):
    """A grant from outside the Canvas card carries no autocad-layer pending write: before_write_hooks refuses it."""
    from nodelang import nodeslib_v2_engines as engines
    request = {"name": "A-WALL"}
    grant = {"digest": "agent-grant", "caller": "codex", "session": "court", "work": "w",
             "action": "autocad.layer_freeze", "scope": "autocad.write", "input_digest": engines._digest_payload(request)}
    monkeypatch.setattr(engines, "_WRITE_GRANT_VERIFIER", lambda envelope: {"ok": True})
    monkeypatch.setattr(acad, "broker_sessions", _no_host)
    monkeypatch.setattr(acad, "_call", _no_host)
    with pytest.raises(PermissionError, match="pending-write"):
        pipeline_engines.autocad_verb({"operation": "autocad.layer_freeze", "name": "A-WALL"}, {"grant": grant})


import socket as _socket
_REAL_CONNECT = _socket.socket.connect  # read at import, before any court fixture refuses connections

# kind -> (Library item, rows for its elements socket, Text nodes wired into sockets, parameters set, effect key).
# The Revit write cards take their values on sockets (as in the Library); the AutoCAD verb has them as parameters.
_AGENT_KINDS = {
    "parameter-set": ("b_set_parameter", '[{"id": 22}]', {"parameter": "Comments", "value": "Issued"}, {}, "_param_effect"),
    "renumber-rename": ("b_renumber", '[{"id": 31}, {"id": 32}]',
                        {"number_format": "A-{index:03d}", "name_format": "Plan {index}"}, {}, "_renumber_effect"),
    "autocad-layer": ("autocad_layer_freeze", None, {}, {"name": "A-WALL"}, "_acad_effect"),
}


@pytest.mark.parametrize("kind", sorted(_AGENT_KINDS))
def test_an_agent_reaches_the_same_one_approve_card_through_the_served_canvas_tools(court, monkeypatch, kind):
    """Spec 4.6: an agent builds and runs the write with the served MCP canvas tools (tool manager, agent caller
    identity) and lands on the same Approve card a human Canvas Run makes: no host call before, exactly one after."""
    import asyncio
    import os
    import shutil
    from types import SimpleNamespace
    from nodelang import session_files
    from founder_decision import ask_apply
    from nodelang.hook_decision import ask_reviews
    from nodelang.native_agent_mcp import build_server
    item_id, rows, wired, params, effect_key = _AGENT_KINDS[kind]
    monkeypatch.setattr(revit, "sheet_target", lambda instance=None: dict(MODEL_A))
    monkeypatch.setattr(revit, "live_sessions", lambda: [{"port": 48884, "pid": 7, "revit_version": "2027"}])
    host = []
    monkeypatch.setattr(revit, "_execute", lambda session, script, transaction, **k: host.append(script) or
                        {"status": "ok", "result": [{"id": 22, "changed": True}]})
    acad_calls = _acad_host(monkeypatch, DRAWING_A)
    writes = lambda: host + [c for c in acad_calls if c[2]["transaction_name"] == "ArchHub write"]
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    ctx = SimpleNamespace(session=SimpleNamespace(client_params=SimpleNamespace(clientInfo=SimpleNamespace(name="codex"))))
    import socket
    with monkeypatch.context() as patch:  # the event loop's own self-pipe only; every other connect stays refused
        patch.setattr(socket.socket, "connect", _REAL_CONNECT)
        loop = asyncio.new_event_loop()
    tool = lambda name, **arguments: loop.run_until_complete(server._tool_manager.call_tool(name, arguments, context=ctx))
    path = str(court / "agent.archhub")
    tool("canvas.new", path=path, title="Agent write")
    writer = tool("canvas.add_node", path=path, type=item_id, x=260)["node"]
    if rows:
        source = tool("canvas.add_node", path=path, type="n_list", params={"value": rows})["node"]
        tool("canvas.wire", path=path, source=source + ".value", target=writer + ".elements")
    for socket_id, value in wired.items():
        text = tool("canvas.add_node", path=path, type="n_text", y=120)["node"]
        tool("canvas.set_param", path=path, node=text, key="value", value=value)
        tool("canvas.wire", path=path, source=text + ".value", target=writer + "." + socket_id)
    for key, value in params.items():
        tool("canvas.set_param", path=path, node=writer, key=key, value=value)
    from nodelang.hook_decision import _ask_path, _read_holds
    reviewed = lambda identity: _read_holds(_ask_path(os.environ))["holds"][identity]["replay"]["payload"]["node"]["params"][effect_key]
    # First the same document, run by a human from the Canvas: its card and reviewed write, then declined.
    human_path = court / "human.archhub"
    shutil.copyfile(path, human_path)
    waiting = session_files.SessionFiles(court / "sessions").dispatch(
        {"action": "run", "path": str(human_path), "document": session_files.read_document(human_path)})
    human = next(row for row in ask_reviews() if row["id"] == waiting["approvalId"])
    human_effect = reviewed(human["id"])
    assert ask_apply(human["id"], human["input_digest"], "deny")["status"] == "declined" and writes() == []
    # Then the agent runs it through the served canvas.run tool.
    summary = tool("canvas.run", path=path)
    loop.close()
    held = next(n for n in summary["nodes"] if n["id"] == writer)
    assert held["status"] == "Waiting for approval" and writes() == [], held
    assert {edit["by"] for edit in summary["last_edits"]} == {"agent:codex"}, summary["last_edits"]
    card = next(row for row in ask_reviews() if row["id"] == held["output"]["approvalId"])
    agent_effect = reviewed(card["id"])
    assert agent_effect["pending_write"]["kind"] == kind
    assert (card["text"], card.get("textLabel"), agent_effect) == (human["text"], human.get("textLabel"), human_effect)
    assert writes() == []
    ask_apply(card["id"], card["input_digest"], "approve")
    assert len(writes()) == 1, writes()
    saved = next(n for n in session_files.read_document(path)["nodes"] if n["id"] == writer)["result"]
    assert saved["status"] == "Done", saved
    ask_apply(card["id"], card["input_digest"], "approve")
    assert len(writes()) == 1  # one approval, one write


def _agent_tools(monkeypatch, name="codex"):
    """The served MCP canvas tools, called through the tool manager as one MCP client (its verified identity)."""
    import asyncio
    import socket
    from types import SimpleNamespace
    from nodelang.native_agent_mcp import build_server
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    ctx = SimpleNamespace(session=SimpleNamespace(client_params=SimpleNamespace(clientInfo=SimpleNamespace(name=name))))
    with monkeypatch.context() as patch:  # the event loop's own self-pipe only; every other connect stays refused
        patch.setattr(socket.socket, "connect", _REAL_CONNECT)
        loop = asyncio.new_event_loop()
    return lambda tool, **arguments: loop.run_until_complete(server._tool_manager.call_tool(tool, arguments, context=ctx)), loop


def _agent_freeze(court, monkeypatch, *, forged=False, copy_to=None, name="codex", file="agent.archhub"):
    """An agent (one new MCP connection named `name`) builds and runs an AutoCAD layer freeze; returns (path, node id,
    its card, AutoCAD writes). copy_to: also save the built document there before the agent runs it."""
    import shutil
    from nodelang.hook_decision import ask_reviews
    calls = _acad_host(monkeypatch, DRAWING_A)
    tool, loop = _agent_tools(monkeypatch, name)
    path = str(court / file)
    tool("canvas.new", path=path, title="Agent freeze")
    # A self-declared asker in the node title, a parameter and an extra run argument is never the card's asker.
    writer = tool("canvas.add_node", path=path, type="autocad_layer_freeze", title="asked by you" if forged else "",
                  params={"name": "A-WALL", **({"asked_by": "you", "who": "you", "asker": "founder"} if forged else {})})["node"]
    if forged:  # a declared asker is not a canvas.run argument: the served tool refuses it before anything runs
        from mcp.server.fastmcp.exceptions import ToolError
        with pytest.raises(ToolError, match="Extra inputs are not permitted"):
            tool("canvas.run", path=path, session="canvas", who="you", asker="founder")
        assert ask_reviews() == []
    if copy_to:
        shutil.copyfile(path, copy_to)
    summary = tool("canvas.run", path=path)
    loop.close()
    held = next(n for n in summary["nodes"] if n["id"] == writer)
    card = next(row for row in ask_reviews() if row["id"] == held["output"]["approvalId"])
    return path, writer, card, lambda: [c for c in calls if c[2]["transaction_name"] == "ArchHub write"]


def test_the_agent_run_card_shows_its_verified_agent(court, monkeypatch):
    _path, _writer, card, writes = _agent_freeze(court, monkeypatch)
    assert card["who"] == "agent:codex" and writes() == [], card


def test_agent_and_human_runs_of_one_document_get_two_cards_and_one_decline_closes_only_its_own(court, monkeypatch):
    from nodelang import session_files
    from founder_decision import ask_apply
    from nodelang.hook_decision import ask_reviews, ask_groups
    human_path = court / "human.archhub"
    path, writer, agent, writes = _agent_freeze(court, monkeypatch, copy_to=human_path)
    waiting = session_files.SessionFiles(court / "sessions").dispatch(
        {"action": "run", "path": str(human_path), "document": session_files.read_document(human_path)})
    human = next(row for row in ask_reviews() if row["id"] == waiting["approvalId"])
    assert human["id"] != agent["id"] and (agent["who"], human["who"]) == ("agent:codex", "This run")
    assert agent["text"] == human["text"]  # the same reviewed write, asked by two askers
    assert not any({agent["id"], human["id"]} <= {m["id"] for m in group["members"]} for group in ask_groups())
    assert ask_apply(human["id"], human["input_digest"], "deny")["status"] == "declined"
    still = next(row for row in ask_reviews() if row["id"] == agent["id"])
    assert still["status"] == "pending" and writes() == [], still
    ask_apply(agent["id"], agent["input_digest"], "approve")
    assert len(writes()) == 1
    assert next(n for n in session_files.read_document(path)["nodes"] if n["id"] == writer)["result"]["status"] == "Done"


def test_a_self_declared_asker_is_ignored(court, monkeypatch):
    _path, _writer, card, writes = _agent_freeze(court, monkeypatch, forged=True)
    assert card["who"] == "agent:codex" and writes() == [], card


def test_an_agent_can_never_approve_its_own_run(court, monkeypatch):
    from founder_decision import ask_apply
    from nodelang.hook_decision import ask_reviews
    _path, _writer, card, writes = _agent_freeze(court, monkeypatch)
    for agent in ("agent:codex", "agent", "Agent:codex"):
        with pytest.raises(PermissionError, match="never approves"):
            ask_apply(card["id"], card["input_digest"], "approve", decided_by=agent)
    still = next(row for row in ask_reviews() if row["id"] == card["id"])
    assert still["status"] == "pending" and writes() == [], still
    ask_apply(card["id"], card["input_digest"], "approve")  # the founder's own Approve still releases it once
    assert len(writes()) == 1


def test_a_later_card_in_a_resumed_agent_run_keeps_its_verified_asker(court, monkeypatch):
    """Approving an agent's first write resumes its run; the next write's card still names agent:codex (from the
    released card's own record, not from anything the agent sets), and the agent cannot approve that card either."""
    from nodelang import session_files
    from founder_decision import ask_apply
    from nodelang.hook_decision import ask_reviews
    from nodelang.nograph_server import _decide_from_whatsapp
    monkeypatch.setattr(revit, "sheet_target", lambda instance=None: dict(MODEL_A))
    monkeypatch.setattr(revit, "live_sessions", lambda: [{"port": 48884, "pid": 7, "revit_version": "2027"}])
    sent = []
    monkeypatch.setattr(revit, "_execute", lambda session, script, transaction, **k: sent.append(script) or
                        {"status": "ok", "result": [{"id": 22, "changed": True}]})
    tool, loop = _agent_tools(monkeypatch)
    path = str(court / "agent.archhub")
    tool("canvas.new", path=path, title="Write then renumber")
    rows = tool("canvas.add_node", path=path, type="n_list", params={"value": '[{"id": 22}]'})["node"]
    write = tool("canvas.add_node", path=path, type="b_set_parameter", x=260)["node"]
    renumber = tool("canvas.add_node", path=path, type="b_renumber", x=520)["node"]
    tool("canvas.wire", path=path, source=rows + ".value", target=write + ".elements")
    tool("canvas.wire", path=path, source=write + ".elements", target=renumber + ".elements")
    for target, value in ((write + ".parameter", "Comments"), (write + ".value", "Issued"),
                          (renumber + ".number_format", "A-{index:03d}")):
        text = tool("canvas.add_node", path=path, type="n_text", y=160)["node"]
        tool("canvas.set_param", path=path, node=text, key="value", value=value)
        tool("canvas.wire", path=path, source=text + ".value", target=target)
    summary = tool("canvas.run", path=path)
    loop.close()
    first = next(row for row in ask_reviews() if row["id"] == next(
        n for n in summary["nodes"] if n["id"] == write)["output"]["approvalId"])
    assert first["who"] == "agent:codex" and sent == []
    ask_apply(first["id"], first["input_digest"], "approve")  # the founder, in the app
    assert len(sent) == 1 and "Comments" in sent[0]
    later = [row for row in ask_reviews() if row["status"] == "pending"]
    assert len(later) == 1 and later[0]["id"] != first["id"], later
    assert later[0]["who"] == "agent:codex", later[0]
    with pytest.raises(PermissionError, match="never approves"):
        ask_apply(later[0]["id"], later[0]["input_digest"], "approve", decided_by="agent:codex")
    assert len(sent) == 1
    _decide_from_whatsapp("ask", later[0]["id"], later[0]["input_digest"], "approve", {"message_id": "court-1"})
    assert len(sent) == 2 and 'string numberPattern = "A-{index:03d}";' in sent[1]
    saved = {n["id"]: n["result"]["status"] for n in session_files.read_document(path)["nodes"] if n["id"] in (write, renumber)}
    assert saved == {write: "Done", renumber: "Done"}, saved


def test_no_agent_route_into_the_approve_path_can_approve(court, monkeypatch):
    """decided_by is the route's own identity, never a field the caller sends: the hook stdin, the served MCP tools
    and the Studio data API with a declared decider all leave the card pending; the founder's Studio route approves once."""
    import json
    import subprocess
    import sys
    from types import SimpleNamespace
    from nodelang import hook_decision, integrations
    from nodelang.nograph_server import r_workshop
    _path, _writer, card, writes = _agent_freeze(court, monkeypatch)
    pending = lambda: next(row for row in hook_decision.ask_reviews() if row["id"] == card["id"])["status"] == "pending"
    for decider in ("founder", "you", "This run"):
        # 1. An agent's own hook process: its stdin can never answer an app approval.
        hooked = subprocess.run([sys.executable, "-B", hook_decision.__file__, "--vendor", "codex"], cwd=court,
                                input=json.dumps({"approval": "ask", "id": card["id"], "digest": card["input_digest"],
                                                  "decision": "approve", "decided_by": decider}),
                                capture_output=True, text=True, timeout=20)
        assert json.loads(hooked.stdout or "{}") == {} and "Answer approvals in the ArchHub app." in hooked.stderr
        # 2. The Studio data API takes no decider: an extra argument is refused, a body field is never read.
        refused = r_workshop(None, SimpleNamespace(method="POST", body={
            "action": "data-api", "function": "answerApproval", "decided_by": decider,
            "args": ["ask", card["id"], card["input_digest"], "approve", "", decider]}))
        assert refused["result"]["ok"] is False
        assert pending() and writes() == []
    # 3. No served MCP tool reaches the approve path.
    approve_path = {"ask_apply", "decide", "_decide_approval", "_answer_approval", "_decide_from_whatsapp", "_ask", "_group"}
    integrations._derive()
    engines = [str(spec["engine"]) for row in integrations.INTEGRATIONS for spec in row["tools"] if spec["engine"]]
    assert not [e for e in engines if e.split(":")[-1] in approve_path], engines
    assert pending() and writes() == []
    # The founder's own Studio route (session-token gated in the server) approves once.
    approved = r_workshop(None, SimpleNamespace(method="POST", body={
        "action": "data-api", "function": "answerApproval", "args": ["ask", card["id"], card["input_digest"], "approve"]}))
    assert approved["result"]["status"] == "approved" and len(writes()) == 1


@pytest.mark.parametrize("second", ["codex", "agent:codex"])
def test_two_connections_with_one_client_name_never_share_a_card_or_group(court, monkeypatch, second):
    """The asker key is the MCP connection, minted by ArchHub; the client's name is only display. Another connection
    calling itself codex (or "agent:codex") gets its own card, never grouped with the real codex card."""
    import os
    from nodelang.hook_decision import ask_groups, ask_reviews, _ask_path, _read_holds
    from founder_decision import ask_apply  # B10 (D-085): the founder names the decider and holds the capability
    _p1, _w1, real, _writes = _agent_freeze(court, monkeypatch, name="codex", file="real.archhub")
    _p2, _w2, other, writes = _agent_freeze(court, monkeypatch, name=second, file="other.archhub")
    holds = _read_holds(_ask_path(os.environ))["holds"]
    assert real["id"] != other["id"] and holds[real["id"]]["asker"] != holds[other["id"]]["asker"]
    assert real["who"] == "agent:codex"  # the name stays the display text
    assert not any({real["id"], other["id"]} <= {m["id"] for m in group["members"]} for group in ask_groups())
    assert ask_apply(other["id"], other["input_digest"], "deny")["status"] == "declined"
    assert next(row for row in ask_reviews() if row["id"] == real["id"])["status"] == "pending" and writes() == []


def test_the_studio_approve_route_needs_the_window_token_and_csrf_on_loopback(tmp_path, monkeypatch):
    """The real server on 127.0.0.1 only (no outside network): an approve without the window's session token, with a
    wrong CSRF, or with the sign-in cookie alone is refused and the card stays pending; the window's own pair approves."""
    import json
    import os
    from http.client import HTTPConnection
    from nodelang import hook_decision
    from nodelang.nograph_server import NoGraphServer
    for name in ("USERPROFILE", "HOME", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP"):
        (tmp_path / name).mkdir()
        monkeypatch.setenv(name, str(tmp_path / name))
    state = tmp_path / "LOCALAPPDATA" / "ArchHub"
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(state))
    monkeypatch.setenv("ARCHHUB_TEST_NO_OPEN", "1")
    card, digest = hook_decision.agent_permission(os.environ, "Claude Code", "Write fixture", "write", {}, "fixture")
    pending = lambda: next(row for row in hook_decision.ask_reviews() if row["id"] == card)["status"] == "pending"
    server = NoGraphServer(state).start()

    def post(path, body, headers):  # one connection each: the server closes a connection it refused
        connection = HTTPConnection("127.0.0.1", server.port, timeout=20)
        try:
            connection.request("POST", path, json.dumps(body).encode("utf-8"), {"Content-Type": "application/json", **headers})
            response = connection.getresponse()
            raw = response.read()
            return response.status, json.loads(raw.decode("utf-8") if raw else "{}")
        finally:
            connection.close()
    approve = {"action": "data-api", "function": "answerApproval", "args": ["ask", card, digest, "approve"]}
    try:
        status, signed = post("/api/universal/session", {}, {"X-ArchHub-Sign-In": "1",
                                                               "Cookie": "archhub_studio=%s" % server._cookie_token})
        assert status == 200 and signed["ok"] is True
        for headers in ({}, {"X-ArchHub-Session": signed["token"], "X-ArchHub-CSRF": "wrong"},
                        {"X-ArchHub-CSRF": signed["csrf"]}, {"X-ArchHub-Session": "forged", "X-ArchHub-CSRF": signed["csrf"]},
                        {"Cookie": "archhub_studio=%s" % server._cookie_token}):
            status, _body = post("/api/universal/workshop", approve, headers)
            assert status == 403 and pending(), (headers, status)
        status, body = post("/api/universal/workshop", approve,
                            {"X-ArchHub-Session": signed["token"], "X-ArchHub-CSRF": signed["csrf"]})
        assert status == 200 and body["result"]["status"] == "approved" and not pending(), body
    finally:
        server.close()


def test_two_same_name_connections_never_share_a_write_card_or_its_permit(court, monkeypatch):
    """Codex P1 (#1, admission): two connections both named codex make the identical file.write under Ask first.
    They get two cards; the founder approves A's; B's identical call stays held and only A's retry writes."""
    from nodelang import hook_decision
    from test_host_exec import _mode  # Settings > Hooks run mode, saved as the settings route saves it
    _mode("Ask first")
    target = court.parent / "outside" / "note.txt"
    target.parent.mkdir()
    tool_a, loop_a = _agent_tools(monkeypatch, "codex")
    tool_b, loop_b = _agent_tools(monkeypatch, "codex")
    write = {"path": str(target), "content": "same words"}
    try:
        held_a, held_b = tool_a("file.write", **write), tool_b("file.write", **write)
        assert held_a["status"] == held_b["status"] == "Waiting for approval", (held_a, held_b)
        assert held_a["approvalId"] != held_b["approvalId"]  # two cards, never one
        card = next(row for row in hook_decision.ask_reviews() if row["id"] == held_a["approvalId"])
        founder_decision.ask_apply(card["id"], card["input_digest"], "approve")
        again_b = tool_b("file.write", **write)
        assert again_b.get("status") == "Waiting for approval" and not target.exists(), again_b  # B cannot take A's permit
        assert next(row for row in hook_decision.ask_reviews() if row["id"] == held_b["approvalId"])["status"] == "pending"
        tool_a("file.write", **write)  # A's identical call again, as its card asks
        assert target.read_text(encoding="utf-8") == "same words"
    finally:
        loop_a.close()
        loop_b.close()


def test_a_same_name_connection_never_reads_another_connections_cached_page(court, monkeypatch):
    """The page-outline cache is per connection, never per client name: A (who can read the page) opens it in outline
    mode; B, also named codex but without access, asks to read block 1 of the same address and gets no cached page."""
    from urllib import error as urlerror
    from mcp.server.fastmcp.exceptions import ToolError
    from nodelang import agent_parity_tools as tools
    address = "https://example.org/team-page"
    served = []

    def page(url):
        if served:  # every later request: this caller has no access to the page
            raise urlerror.HTTPError(url, 403, "Forbidden", {}, None)
        served.append(url)
        return url, 200, "text/html", "<html><body><h1>Private plan</h1><p>Only A may read this.</p></body></html>"
    monkeypatch.setattr(tools, "_checked_url", lambda url: url)
    monkeypatch.setattr(tools, "_get_page", page)
    monkeypatch.setattr(tools, "_browser_may_retry", lambda address, refused: False)
    tool_a, loop_a = _agent_tools(monkeypatch, "codex")
    tool_b, loop_b = _agent_tools(monkeypatch, "codex")
    try:
        first = tool_a("web.fetch", url=address, mode="outline")
        assert "Private plan" in first["text"], first
        assert "Private plan" in tool_a("web.fetch", url=address, go="read 1")["text"]  # A's own cache still serves A
        with pytest.raises(ToolError, match="403"):
            tool_b("web.fetch", url=address, go="read 1")  # B goes to the page itself, and is refused there
        assert served == [address]
    finally:
        loop_a.close()
        loop_b.close()