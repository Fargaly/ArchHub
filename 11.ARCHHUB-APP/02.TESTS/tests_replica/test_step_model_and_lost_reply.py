"""A typed Revit or AutoCAD write stays on the model it last ran on, and a write sent to a program with no reply is
Unconfirmed and is not sent again. The real run and approve path; only the program's socket or adapter call is faked."""
import contextlib
import io
import json
import urllib.error

import pytest

from nodelang import clean_revit_adapter as revit
from nodelang import hook_decision, host_bridge_auth, host_brokers, session_files
from nodelang.enforce import guard_effect
from test_host_verbs_folded import DRAWING_A, DRAWING_B, MODEL_A, MODEL_B, _acad_host, _renumber_node, _run_held, court  # noqa: F401
from test_run_without_asking_hotfix import _project

assert court  # the pytest fixture the cases below take by name

ROWS = '[{"id": 31}, {"id": 32}]'
_REAL_CALL = revit._call  # the signed bridge client, taken before any court replaces it


def _cards():
    from nodelang.hook_decision import ask_reviews
    return ask_reviews()


def _pending():
    return [card for card in _cards() if card["status"] == "pending"]


def _approve(identity):
    from founder_decision import ask_apply
    card = next(row for row in _cards() if row["id"] == identity)
    ask_apply(card["id"], card["input_digest"], "approve")


def _run(root, path, again=False):
    return session_files.SessionFiles(root / "sessions").dispatch(
        {"action": "run", "path": str(path), "document": session_files.read_document(path), "again": again},
        invoke=guard_effect)


def _saved_result(path, node="write"):
    return next(row for row in session_files.read_document(path)["nodes"] if row["id"] == node)["result"]


@pytest.fixture
def open_revit(monkeypatch):
    """One Revit; ``now[0]`` is the model open in it, ``sent`` the write scripts that reached it."""
    now, sent = [dict(MODEL_A)], []
    monkeypatch.setattr(revit, "sheet_target", lambda instance=None: dict(now[0]))
    # An add-in that gives no per-open token.
    monkeypatch.setattr(revit, "_call", lambda *a, **k: {"status": "error", "error": "Unknown route"})
    monkeypatch.setattr(revit, "live_sessions", lambda: [{"port": 48884, "pid": 7, "revit_version": "2027"}])
    monkeypatch.setattr(revit, "_execute", lambda session, script, transaction, **k: sent.append(script) or
                        {"status": "ok", "result": [{"id": 31, "number": "A-001", "name": "Plan 1"},
                                                    {"id": 32, "number": "A-002", "name": "Plan 2"}]})
    return now, sent


# ------------------------------------------------------------------ the step's model --

def test_another_open_model_waits_at_a_card_naming_both_even_in_run_without_asking(court, open_revit):
    now, sent = open_revit
    path, card = _run_held(court, "Renumber", _renumber_node(), ROWS)
    assert "last ran on" not in card["summary"]  # a step never run before asks as it did
    _approve(card["id"])
    assert len(sent) == 1
    _project("Run without asking")
    now[0] = dict(MODEL_B)
    held = _run(court, path, again=True)
    assert held["results"]["write"]["status"] == "Waiting for approval" and len(sent) == 1
    second = next(row for row in _cards() if row["id"] == held["approvalId"])
    assert "This step last ran on C:/court/A.rvt. Open now: C:/court/B.rvt." in second["summary"]
    _approve(second["id"])
    assert len(sent) == 2 and '"C:/court/B.rvt"' in sent[1]
    _run(court, path, again=True)  # the model he just approved: no new card
    assert _pending() == []
    assert "C:/court/" not in path.read_text(encoding="utf-8")  # the canvas file never names his model


def test_a_step_never_run_makes_no_card_in_run_without_asking(court, open_revit):
    _project("Run without asking")
    document = session_files.new_document("Renumber")
    document["nodes"] = [
        {"id": "rows", "item": "n_list", "type": "data.list", "params": {"value": ROWS}, "position": {"x": 0, "y": 0}},
        {**_renumber_node(), "id": "write", "position": {"x": 260, "y": 0}}]
    document["wires"] = [{"id": "w1", "from": {"node": "rows", "socket": "value"},
                          "to": {"node": "write", "socket": "elements"}}]
    path = court / "first.archhub"
    session_files.write_document(path, document)
    _run(court, path)
    assert _cards() == []


def test_a_pasted_step_starts_without_a_model(court, open_revit):
    now, _sent = open_revit
    path, card = _run_held(court, "Renumber", _renumber_node(), ROWS)
    _approve(card["id"])
    document = session_files.read_document(path)
    document["nodes"][1]["id"] = "pasted"
    document["wires"][0]["to"]["node"] = "pasted"
    session_files.write_document(path, document)
    _project("Run without asking")
    now[0] = dict(MODEL_B)
    _run(court, path, again=True)
    assert _pending() == []


def test_a_model_never_saved_is_not_recognised_again(court, open_revit):
    now, sent = open_revit
    now[0] = {**MODEL_A, "path": ""}
    path, card = _run_held(court, "Renumber", _renumber_node(), ROWS)
    _approve(card["id"])
    _project("Run without asking")
    held = _run(court, path, again=True)
    assert held["results"]["write"]["status"] == "Waiting for approval" and len(sent) == 1
    second = next(row for row in _cards() if row["id"] == held["approvalId"])
    assert "A model that was never saved cannot be recognised again." in second["summary"]


def test_a_model_that_cannot_be_identified_gets_nothing(court, open_revit, monkeypatch):
    _now, sent = open_revit
    path, card = _run_held(court, "Renumber", _renumber_node(), ROWS)
    _approve(card["id"])
    _project("Run without asking")

    def unreadable(instance=None):
        raise revit.RevitUnreachable("Cannot identify the target Revit model.")
    monkeypatch.setattr(revit, "sheet_target", unreadable)
    held = _run(court, path, again=True)
    assert held["results"]["write"]["status"] == "Error" and len(sent) == 1 and _pending() == []


def test_another_open_drawing_waits_at_a_card_naming_both(court, monkeypatch):
    drawing = dict(DRAWING_A)
    calls = _acad_host(monkeypatch, drawing)
    writes = lambda: [call for call in calls if call[2]["transaction_name"] == "ArchHub write"]
    item = next(row for row in session_files.catalogue() if row["id"] == "autocad_layer_freeze")
    document = session_files.new_document("Freeze")
    document["nodes"] = [{"id": "write", "item": item["id"], "type": item["engine"],
                          "params": {**item["params"], "name": "A-WALL"}, "position": {"x": 0, "y": 0}}]
    path = court / "freeze.archhub"
    session_files.write_document(path, document)
    _approve(_run(court, path)["approvalId"])
    assert len(writes()) == 1
    _project("Run without asking")
    drawing.update(DRAWING_B)
    held = _run(court, path, again=True)
    card = next(row for row in _cards() if row["id"] == held["approvalId"])
    assert "This step last ran on C:/court/plan.dwg. Open now: C:/court/site.dwg." in card["summary"]
    assert len(writes()) == 1


# ------------------------------------------------------------------ a lost reply --

class _Reply:
    status = 200

    def __init__(self, body):
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self):
        return self._body


def _bridge(monkeypatch, outcome):
    """Every signed request is recorded; ``outcome(url)`` then answers it or raises."""
    sent = []

    def urlopen(request, timeout=None):
        sent.append(request.full_url)
        return outcome(request.full_url)
    monkeypatch.setattr(host_bridge_auth.urllib.request, "urlopen", urlopen)
    return sent


def _silent(url):
    raise TimeoutError("timed out")


def _script_canvas(root, monkeypatch, host):
    monkeypatch.setattr(host_brokers, "_port_open", lambda *a, **k: True)
    monkeypatch.setattr(host_brokers, "_max_endpoint", lambda *a, **k: "http://127.0.0.1:48886/max-mcp")
    _project("Run without asking")
    item = next(row for row in session_files.catalogue() if row["id"] == "host_exec")
    document = session_files.new_document("Cube")
    document["nodes"] = [{"id": "write", "item": item["id"], "type": "host.exec", "position": {"x": 0, "y": 0},
                          "params": {**item["params"], "host": host, "code": "add_cube()",
                                     "transaction_name": "Add cube"}}]
    path = root / "cube.archhub"
    session_files.write_document(path, document)
    return path


@pytest.mark.parametrize("host", ["blender", "rhino", "max"])
def test_a_time_out_after_the_send_is_unconfirmed_and_is_not_sent_again(court, monkeypatch, host):
    path = _script_canvas(court, monkeypatch, host)
    sent = _bridge(monkeypatch, _silent)
    first = _run(court, path)
    assert first["results"]["write"]["status"] == "Unconfirmed" and len(sent) == 1
    assert _saved_result(path)["error"] == session_files.NO_REPLY_MESSAGE
    for again in (False, True):  # Run again, then Run all
        assert _run(court, path, again=again)["results"]["write"]["status"] == "Unconfirmed"
        assert len(sent) == 1
    session_files.SessionFiles(court / "sessions").dispatch(
        {"action": "recover-run", "path": str(path), "node": "write", "decision": "retry"})
    _run(court, path)  # his "Run this step again"
    assert len(sent) == 2


def test_an_error_the_program_answered_stays_an_error_and_may_run_again(court, monkeypatch):
    path = _script_canvas(court, monkeypatch, "blender")

    def refused(url):
        raise urllib.error.HTTPError(url, 400, "Bad Request", {}, io.BytesIO(json.dumps({"error": "bad"}).encode()))
    sent = _bridge(monkeypatch, refused)
    assert _run(court, path)["results"]["write"]["status"] == "Error"
    assert _run(court, path)["results"]["write"]["status"] == "Error" and len(sent) == 2


def test_an_approved_typed_write_with_no_reply_is_not_sent_again(court, monkeypatch):
    monkeypatch.setattr(revit, "_call", _REAL_CALL)
    monkeypatch.setattr(revit, "sheet_target", lambda instance=None: dict(MODEL_A))
    monkeypatch.setattr(revit, "live_sessions", lambda: [{"port": 48884, "pid": 7, "revit_version": "2027"}])
    sent = _bridge(monkeypatch, _silent)
    path, card = _run_held(court, "Renumber", _renumber_node(), ROWS)
    _approve(card["id"])
    assert _saved_result(path)["status"] == "Unconfirmed" and len(sent) == 1
    assert "outcome" not in session_files.read_document(path)["properties"]["canvasRun"]["attempts"]["write"]
    held = _run(court, path, again=True)
    assert held["results"]["write"]["status"] == "Unconfirmed" and len(sent) == 1 and _pending() == []


def test_a_read_that_times_out_is_an_error_and_runs_again(court, monkeypatch):
    """The model's identity read is a read: no write was sent, so the step is not Unconfirmed."""
    monkeypatch.setattr(revit, "_call", _REAL_CALL)
    monkeypatch.setattr(revit, "live_sessions", lambda: [
        {"port": 48884, "pid": 7, "revit_version": "2027", "document": "Plans A"}])
    sent = _bridge(monkeypatch, _silent)
    document = session_files.new_document("Renumber")
    document["nodes"] = [
        {"id": "rows", "item": "n_list", "type": "data.list", "params": {"value": ROWS}, "position": {"x": 0, "y": 0}},
        {**_renumber_node(), "id": "write", "position": {"x": 260, "y": 0}}]
    document["wires"] = [{"id": "w1", "from": {"node": "rows", "socket": "value"},
                          "to": {"node": "write", "socket": "elements"}}]
    path = court / "read.archhub"
    session_files.write_document(path, document)
    assert _run(court, path)["results"]["write"]["status"] == "Error"
    assert _run(court, path)["results"]["write"]["status"] == "Error" and len(sent) == 2


# ------------------------------------------------------------------ Off wins --

def test_a_switched_off_program_refuses_at_release_and_before_the_card(court, open_revit, monkeypatch):
    now, sent = open_revit
    path, card = _run_held(court, "Renumber", _renumber_node(), ROWS)
    _approve(card["id"])
    _project("Run without asking")
    now[0] = dict(MODEL_B)
    held = _run(court, path, again=True)  # another model: a card
    # Revit reads as switched off from here on; no switch file is written.
    monkeypatch.setattr(hook_decision, "host_switched_off", lambda names, environment=None: "revit" in names)
    _approve(held["approvalId"])
    released = _saved_result(path)
    assert released["status"] == "Error" and "switched off" in released["error"] and len(sent) == 1
    before = len(_cards())
    result = _run(court, path, again=True)["results"]["write"]
    assert result["status"] == "Error" and "switched off" in result["error"] and len(_cards()) == before


# ------------------------------------------------------------------ a damaged record --

def test_a_damaged_record_asks_once_and_is_set_aside(court, open_revit, monkeypatch):
    record = court / "models-record.json"
    record.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(session_files, "_step_models_path", lambda: record)
    _project("Run without asking")
    path, card = _run_held(court, "Renumber", _renumber_node(), ROWS)
    assert "Approve only if that is the right model." in card["summary"]
    _approve(card["id"])
    assert record.with_name(record.name + ".damaged").read_text(encoding="utf-8") == "{not json"
    _run(court, path, again=True)
    assert _pending() == []


# ------------------------------------------------------------------ whose record --

def _saved_node_on_two_canvases(root, child):
    paths = []
    for index in range(2):
        document = session_files.new_document("Parent %d" % index)
        node = session_files.insert_session(document, str(child))["id"]
        path = root / ("parent%d.archhub" % index)
        session_files.write_document(path, document)
        paths.append((path, node))
    return paths


def test_two_canvases_using_one_saved_node_keep_their_own_models(court, open_revit):
    now, sent = open_revit
    document = session_files.new_document("Renumber type")
    document["nodes"] = [
        {"id": "rows", "item": "n_list", "type": "data.list", "params": {"value": ROWS}, "position": {"x": 0, "y": 0}},
        {**_renumber_node(), "id": "write", "position": {"x": 260, "y": 0}}]
    document["wires"] = [{"id": "w1", "from": {"node": "rows", "socket": "value"},
                          "to": {"node": "write", "socket": "elements"}}]
    child = court / "type.archhub"
    session_files.write_document(child, document)
    (first, one), (second, two) = _saved_node_on_two_canvases(court, child)

    def edit():  # the node's author changes it, so it runs again rather than reusing its last result
        saved = session_files.read_document(child)
        saved["nodes"][0]["params"]["value"] += " "
        session_files.write_document(child, saved)

    _approve(_run(court, first)["results"][one]["output"]["approvalId"])
    edit()
    now[0] = dict(MODEL_B)
    _approve(_run(court, second)["results"][two]["output"]["approvalId"])
    assert len(sent) == 2
    edit()
    _project("Run without asking")
    held = _run(court, first, again=True)  # B is open, and this canvas's step last ran on A
    assert held["results"][one]["status"] == "Waiting for approval" and len(sent) == 2


def test_a_copy_of_a_canvas_keeps_its_own_record(court, open_revit):
    now, sent = open_revit
    path, card = _run_held(court, "Renumber", _renumber_node(), ROWS)
    _approve(card["id"])
    copy = court / "copy.archhub"
    copy.write_bytes(path.read_bytes())  # a file copy keeps the same ids
    _project("Run without asking")
    now[0] = dict(MODEL_B)
    held = _run(court, copy, again=True)
    assert held["results"]["write"]["status"] == "Waiting for approval"
    _approve(held["approvalId"])
    assert len(sent) == 2
    held = _run(court, path, again=True)  # the original is still A's
    assert held["results"]["write"]["status"] == "Waiting for approval" and len(sent) == 2


def test_a_renamed_canvas_keeps_its_model(court, open_revit):
    now, sent = open_revit
    path, card = _run_held(court, "Renumber", _renumber_node(), ROWS)
    _approve(card["id"])
    renamed = path.with_name("renamed.archhub")
    path.rename(renamed)
    _project("Run without asking")
    now[0] = dict(MODEL_B)
    held = _run(court, renamed, again=True)
    assert held["results"]["write"]["status"] == "Waiting for approval" and len(sent) == 1


# ------------------------------------------------------------------ a never-saved model --

def test_the_same_never_saved_revit_model_still_open_runs_as_before(court, open_revit, monkeypatch):
    now, sent = open_revit
    now[0] = {**MODEL_A, "path": ""}
    token = ["first opening"]
    monkeypatch.setattr(revit, "_call", lambda port, route, body=None, timeout=None: {
        "status": "ok", "effects": {"document": {"path": "", "title": now[0]["document"], "incarnation": token[0]}}})
    path, card = _run_held(court, "Renumber", _renumber_node(), ROWS)
    _approve(card["id"])
    _project("Run without asking")
    _run(court, path, again=True)
    assert _pending() == [] and len(sent) == 2
    token[0] = "opened again"
    held = _run(court, path, again=True)
    assert held["results"]["write"]["status"] == "Waiting for approval" and len(sent) == 2


# ------------------------------------------------------------------ files follow the open model too --

@pytest.mark.parametrize("item_id", ["daily:model_quantities_xlsx", "file_export_dwg"])
def test_a_workbook_and_an_export_of_the_open_model_stay_on_it(court, open_revit, monkeypatch, item_id):
    now, _sent = open_revit
    for name in ("A.rvt", "B.rvt"):
        (court / name).write_bytes(b"model")
    now[0] = {**MODEL_A, "path": str(court / "A.rvt")}

    def not_read(*a, **k):  # the record is written on release, before the program is asked for anything
        raise ValueError("not read in this test")
    monkeypatch.setattr(revit, "invoke", not_read)
    item = next(row for row in session_files.catalogue() if row["id"] == item_id)
    params = {**item["params"], "path": str(court / "quantities.xlsx"), "include_rooms": False}
    if item_id == "file_export_dwg":
        params = {**item["params"], "project_id": "court", "session": "48884", "path": str(court / "CAD"),
                  "views": [41]}
    document = session_files.new_document("Files")
    document["nodes"] = [{"id": "write", "item": item_id, "type": item["engine"], "params": params,
                          "paramDefs": item.get("paramDefs", []), "position": {"x": 0, "y": 0}}]
    path = court / "files.archhub"
    session_files.write_document(path, document)
    with contextlib.suppress(ValueError):
        _approve(_run(court, path)["approvalId"])
    _project("Run without asking")
    now[0] = {**MODEL_B, "path": str(court / "B.rvt")}
    held = _run(court, path, again=True)
    assert held["results"]["write"]["status"] == "Waiting for approval", held["results"]["write"]
    second = next(row for row in _cards() if row["id"] == held["approvalId"])
    assert "This step last ran on %s." % (court / "A.rvt") in second["summary"]


# ------------------------------------------------------------------ unknown results --

def test_a_lost_reply_inside_a_saved_node_stays_with_the_calling_canvas(court, monkeypatch):
    child = _script_canvas(court, monkeypatch, "blender")
    (first, one), (second, two) = _saved_node_on_two_canvases(court, child)
    sent = _bridge(monkeypatch, _silent)
    assert _run(court, first)["results"][one]["status"] == "Unconfirmed" and len(sent) == 1
    saved = session_files.read_document(child)
    assert saved["nodes"][0]["result"]["status"] != "Unconfirmed"
    assert all("outcome" in row for row in saved["properties"]["canvasRun"]["attempts"].values())
    assert _run(court, first)["results"][one]["status"] == "Unconfirmed" and len(sent) == 1
    session_files.SessionFiles(court / "sessions").dispatch(
        {"action": "recover-run", "path": str(first), "node": one, "decision": "retry"})
    _run(court, first)  # his "Run this step again" on the canvas reaches the step inside
    assert len(sent) == 2
    answered = _bridge(monkeypatch, lambda url: _Reply(b'{"status": "ok", "result": "done"}'))
    assert _run(court, second)["results"][two]["status"] != "Unconfirmed" and len(answered) == 1


def test_revit_still_running_is_a_lost_reply_and_is_not_sent_again(court, monkeypatch):
    path = _script_canvas(court, monkeypatch, "blender")
    running = json.dumps({"status": "error", "execution_state": "running", "retry_safe": False,
                          "error": "Still running; do not retry."}).encode()
    sent = _bridge(monkeypatch, lambda url: _Reply(running))
    assert _run(court, path)["results"]["write"]["status"] == "Unconfirmed" and len(sent) == 1
    assert _run(court, path, again=True)["results"]["write"]["status"] == "Unconfirmed" and len(sent) == 1


def test_reading_lines_that_times_out_is_an_error_and_runs_again(court, monkeypatch):
    monkeypatch.setattr(revit, "_call", _REAL_CALL)
    monkeypatch.setattr(revit, "live_sessions", lambda: [{"port": 48890, "pid": 7, "service": "acad-mcp"}])
    sent = _bridge(monkeypatch, _silent)
    document = session_files.new_document("Lines")
    document["nodes"] = [{"id": "write", "item": "h_autocad", "type": "cad.host_lines", "params": {},
                          "position": {"x": 0, "y": 0}}]
    path = court / "lines.archhub"
    session_files.write_document(path, document)
    assert _run(court, path)["results"]["write"]["status"] == "Error"
    assert _run(court, path)["results"]["write"]["status"] == "Error" and len(sent) == 2
    # One engine serves AutoCAD's reads and layer writes: only the declared read is a read.
    reads = [spec["op"] for spec in host_brokers.BROKER_ACTIONS
             if spec["engine"] == "autocad.verb" and spec["kind"] == "read"]
    assert reads and session_files._only_reads("autocad.verb", {"operation": reads[0]})
    layer = next(row for row in session_files.catalogue() if row["id"] == "autocad_layer_freeze")
    assert not session_files._only_reads("autocad.verb", dict(layer["params"]))


def test_an_approved_write_inside_a_saved_node_is_marked_on_disk_while_it_is_sent(court, open_revit, monkeypatch):
    _now, sent = open_revit
    document = session_files.new_document("Renumber type")
    document["nodes"] = [
        {"id": "rows", "item": "n_list", "type": "data.list", "params": {"value": ROWS}, "position": {"x": 0, "y": 0}},
        {**_renumber_node(), "id": "write", "position": {"x": 260, "y": 0}}]
    document["wires"] = [{"id": "w1", "from": {"node": "rows", "socket": "value"},
                          "to": {"node": "write", "socket": "elements"}}]
    child = court / "type.archhub"
    session_files.write_document(child, document)
    (canvas, node), _other = _saved_node_on_two_canvases(court, child)
    card = _run(court, canvas)["results"][node]["output"]["approvalId"]
    marked, send = [], revit._execute

    def at_send(*a, **k):  # what is on disk if ArchHub dies now
        for file, key in ((canvas, node), (child, "write")):
            run = session_files.read_document(file)["properties"]["canvasRun"]
            attempt = run.get("attempts", {}).get(key)
            marked.append(bool(attempt) and "outcome" not in attempt)
        return send(*a, **k)

    monkeypatch.setattr(revit, "_execute", at_send)
    _approve(card)
    assert len(sent) == 1 and any(marked)


def test_review_a_read_only_script_step_is_a_read():
    assert session_files._only_reads("host.exec", {"host": "revit", "code": "result = Doc.Title;"})
    assert not session_files._only_reads("host.exec", {"host": "revit", "code": "Doc.Delete(id);"})
    assert not session_files._only_reads("host.exec", {"host": "blender", "code": "add_cube()"})


def test_review_an_export_on_a_canvas_with_no_drawing_set_keeps_its_model(court, open_revit, monkeypatch):
    now, _sent = open_revit
    for name in ("A.rvt", "B.rvt"):
        (court / name).write_bytes(b"model")
    now[0] = {**MODEL_A, "path": str(court / "A.rvt")}

    def not_read(*a, **k):
        raise ValueError("not read in this test")
    monkeypatch.setattr(revit, "invoke", not_read)
    _project("Run without asking")
    item = next(row for row in session_files.catalogue() if row["id"] == "file_export_dwg")
    document = session_files.new_document("Files")
    document["nodes"] = [{"id": "write", "item": item["id"], "type": item["engine"],
                          "params": {**item["params"], "project_id": "court", "session": "48884",
                                     "path": str(court / "CAD"), "views": [41]},
                          "paramDefs": item.get("paramDefs", []), "position": {"x": 0, "y": 0}}]

    def run():  # a canvas with no file yet: there is no continuation to remember the unfilled values
        return session_files._dispatch_node(document, document["nodes"][0], item["engine"],
                                            dict(document["nodes"][0]["params"]), {}, invoke=guard_effect,
                                            stopped=lambda: False, depth=0)
    with contextlib.suppress(ValueError):
        run()
    now[0] = {**MODEL_B, "path": str(court / "B.rvt")}
    produced, display = run()
    assert display == "Waiting for approval", produced
