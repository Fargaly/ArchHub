"""No route sends Revit a script that syncs to central: that is his alone, by his own click in Revit.

Real routes down to the signed request; only the request itself and the list of open sessions are made up.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from nodelang import clean_revit_adapter, hook_decision, host_brokers, host_bridge_auth, host_exec
from nodelang.clean_revit_adapter import CentralSyncRefused, _call as real_call
from nodelang.enforce import guard_effect
from nodelang.native_host_tools import register_host_tools
from nodelang.session_files import catalogue, new_document, run_document

SYNCS = {
    "method": "Doc.SynchronizeWithCentral(new TransactWithCentralOptions(), new SynchronizeWithCentralOptions());",
    "button": "UIApp.PostCommand(RevitCommandId.LookupPostableCommandId(PostableCommand.SynchronizeNow));",
    "settings button": "UIApp.PostCommand(RevitCommandId.LookupPostableCommandId(PostableCommand.SynchronizeAndModifySettings));",
    "command id": 'UIApp.PostCommand(RevitCommandId.LookupCommandId("ID_FILE_SAVE_TO_MASTER"));',
    "command shortcut": 'UIApp.PostCommand(RevitCommandId.LookupCommandId("ID_FILE_SAVE_TO_MASTER_SHORTCUT"));',
    "save as central": "var w = new WorksharingSaveAsOptions(); w.SaveAsCentral = true;",
    "save as central, set later": "w.SaveAsCentral = false || true;",
    "transmission": "TransmissionData.WriteTransmissionData(path, data);",
    "escaped name": r"Doc.\u0053ynchronizeWithCentral(a, b);",
    "long escape": r"Doc.\U00000053ynchronizeWithCentral(a, b);",
    "escaped text": r'RevitCommandId.LookupCommandId("ID_FILE_\x0053AVE_TO_MASTER");',
    "split text": 'typeof(Document).GetMethod("Synchronize" + "With" +\n @"Central").Invoke(Doc, a);',
    "invisible letter": "Doc.Synchronize\u200dWithCentral(a, b);",
    "after a text with slashes": 'var u = "http://x"; Doc.SynchronizeWithCentral(a, b);',
    "after an escaped quote": r'var u = "\" // "; Doc.SynchronizeWithCentral(a, b);',
    "after a verbatim text": 'var u = @"C:\\" + "//"; Doc.SynchronizeWithCentral(a, b);',
    "after a text inside a text": 'var u = $"{F("//")}"; Doc.SynchronizeWithCentral(a, b);',
}
RUNS = {
    "save": "Doc.Save(); result = Doc.IsWorkshared;",
    "save as a local copy": "Doc.SaveAs(path, new SaveAsOptions()); w.SaveAsCentral = false;",
    "delete": "Doc.Delete(new ElementId(5));",
    "a level called Central": 'level.Name = "Central"; room.Name = "Sync " + "central plant";',
    "a comment": "// never call SynchronizeWithCentral here\n/* SaveAsCentral = true */ wall.LookupParameter(\"Mark\").Set(\"1\");",
    "asks what is central": "result = Doc.GetWorksharingCentralModelPath();",
}


@pytest.fixture
def sent(monkeypatch):
    """The scripts that reached the signed request."""
    codes = []

    def request(url, body=None, **_named):
        if url.endswith("/exec"):
            codes.append(body["code"])
        return 200, {"status": "ok", "result": 1, "title": "A.rvt", "document": "A.rvt"}
    row = {"port": 48884, "pid": 1, "revit_version": "2025", "service_version": "1", "document": "A.rvt"}
    monkeypatch.setattr(clean_revit_adapter, "_call", real_call)
    monkeypatch.setattr(host_bridge_auth, "bridge_request", request)
    monkeypatch.setattr(clean_revit_adapter, "live_sessions", lambda: [dict(row)])
    monkeypatch.setattr(host_brokers, "broker_sessions", lambda service, **_named: [dict(row)] if service == "revit" else [])
    monkeypatch.setattr("nodelang.native_host_tools._allow_effect", lambda host: None)
    return codes


def _tool(code):
    tools = {}
    register_host_tools(SimpleNamespace(tool=lambda name, **_named: lambda run: tools.setdefault(name, run)))
    tools["revit_execute_csharp"](code=code)


def _canvas_node(code):
    item = next(row for row in catalogue() if row["engine"] == "revit.execute_csharp")
    document = new_document("Sync court")
    document["nodes"].append({"id": "a", "item": item["id"], "type": item["engine"], "title": item["title"],
                              "params": {**item["params"], "code": code}, "position": {"x": 0, "y": 0}})
    result = run_document(document, invoke=guard_effect)
    if not result["succeeded"]:
        raise ValueError(str(result["results"]["a"]))


def _run_in_program(code):
    host_exec._dispatch("revit", code, "ArchHub", True, "", {}, 500, 50, 0, 1, "", "", "", "", 30)


def _library_step(code):
    clean_revit_adapter._execute({"port": 48884}, code, "ArchHub")


ROUTES = {"tool": _tool, "canvas node": _canvas_node, "run in program": _run_in_program, "library step": _library_step,
          "adapter": lambda code: clean_revit_adapter.broker_call("revit", "/exec", {"code": code})}


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("form", SYNCS)
def test_a_sync_to_central_never_reaches_revit(sent, route, form):
    with pytest.raises(ValueError, match="his alone, by his own click in Revit"):
        ROUTES[route](SYNCS[form])
    assert sent == []


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("form", RUNS)
def test_ordinary_model_work_still_runs(sent, route, form, monkeypatch, tmp_path):
    # A writing script waits on its Approve card in the default run mode; "Run without asking" runs it at once.
    (tmp_path / "settings.json").write_text(json.dumps({hook_decision.RUN_MODE_KEY: "Run without asking"}),
                                            encoding="utf-8")
    monkeypatch.setattr(hook_decision, "_settings_dir", lambda environment: tmp_path)
    ROUTES[route](RUNS[form])
    assert len(sent) == 1 and RUNS[form] in sent[0]


def test_the_refusal_is_not_an_unanswered_host():
    assert not issubclass(CentralSyncRefused, OSError)  # an OSError reads as "it may have run; check the host"
