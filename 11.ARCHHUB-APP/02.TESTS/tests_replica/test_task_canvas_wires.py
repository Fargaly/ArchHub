"""Every task, subtask, plan step, agent step and approval node on a session canvas is wired (Node Spec §1/§4.1).

Real Workshop SQLite, real .archhub files written through canvas_documents.edit, no mocks.
"""
import pytest

from nodelang import canvas_documents as docs, session_files as files, workshop_tasks
from nodelang.workshop_mailbox import application_history


@pytest.fixture(autouse=True)
def work_column_lifetime(monkeypatch):
    from nodelang import nograph_server
    monkeypatch.setattr(nograph_server, "_STORE_VERSION_CLOSED", [False])
    yield
    nograph_server._close_store_version()


def _feed(document, node, socket):
    return next(((w["from"]["node"], w["from"]["socket"]) for w in document["wires"]
                 if w["to"] == {"node": node, "socket": socket}), None)


def _declared(document, node_id, side, socket):
    node = next(n for n in document["nodes"] if n["id"] == node_id)
    return any(p["id"] == socket for p in (node.get("ports") or {}).get(side, []))


def _build(history):
    parent = workshop_tasks.create(history, "Issue the door schedule", "founder")
    subs = [workshop_tasks.create(history, title, "founder", parent=parent["id"])
            for title in ("Count the doors", "Check fire ratings")]
    workshop_tasks.update_session(history, parent["id"], {"plan": ["Collect sheets", "Publish PDF"]})
    workshop_tasks.record_step(history, parent["id"], "agent-a", "Agent A", "Review", "working", result="Checked")
    path = parent["session_path"]
    step = next(n["id"] for n in files.read_document(path)["nodes"] if n["params"].get("workshop_step"))

    def approval(document):  # the node an agent's guarded command projects to (agent_work.project)
        document["nodes"].append({"id": "work-approval", "type": "note", "title": "Run git push origin HEAD",
                                  "params": {"command": "git push origin HEAD"}, "approvalRequired": True,
                                  "position": {"x": 900, "y": 400}, "ports": {"source": [], "target": []},
                                  "agentWork": {"role": "step", "owner": step, "task": parent["id"], "runnable": False}})
        return workshop_tasks.wire_task_nodes(document)
    docs.edit(path, "fixture", "agent tool step", approval, solve_changed=False)
    return parent, subs, step, path


def test_task_subtasks_plan_steps_and_approval_are_wired_on_creation(tmp_path, monkeypatch):
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(tmp_path))
    with application_history() as history:
        parent, subs, step, path = _build(history)
    document = files.read_document(path)
    root = parent["id"]
    assert _feed(document, root, "parent") == ("start", "value")                 # the task -> its session
    for sub in subs:                                                            # subtask -> parent
        assert _feed(document, sub["id"], "parent") == (root, "value")
        assert _declared(document, sub["id"], "target", "parent")
    plan = sorted((n for n in document["nodes"] if "plan_order" in n["params"]), key=lambda n: n["params"]["plan_order"])
    assert _feed(document, plan[0]["id"], "task") == ('host-' + root, 'sessions')
    assert _feed(document, plan[1]["id"], "task") == (plan[0]["id"], "next")
    # agent step -> its task; the canvas's own task keeps record_step's wire from the Session node it stands for
    assert _feed(document, step, "task") == (plan[-2]['id'], 'next')
    assert _feed(document, "work-approval", "step") == (step, "agent")           # approval -> the step it guards
    assert _declared(document, "work-approval", "target", "step")
    # No task node is left floating: everything the Workshop placed has an incoming wire.
    placed = [n["id"] for n in document["nodes"] if not n.get("fixed") and n["id"] not in ("start", 'project-' + root)]
    assert placed and all(any(w["to"]["node"] == identity for w in document["wires"]) for identity in placed)
    # Structure wires never execute: Run still accepts the canvas and no task value is fed from its parent.
    assert all(w.get("inferred") for w in document["wires"] if w["id"].startswith(workshop_tasks.TASK_WIRE))
    files.run_document(document, plan_only=True)


def test_plan_edit_rewires_order_and_removes_steps_without_refusing(tmp_path, monkeypatch):
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(tmp_path))
    with application_history() as history:
        parent, _subs, _step, path = _build(history)
        workshop_tasks.update_session(history, parent["id"], {"plan": ["Publish PDF", "Collect sheets", "Send"]})
        document = files.read_document(path)
        order = [n["id"] for n in sorted((n for n in document["nodes"] if "plan_order" in n["params"]),
                                         key=lambda n: n["params"]["plan_order"])]
        assert [_feed(document, identity, "task") for identity in order] == [
            ('host-' + parent['id'], 'sessions'), (order[0], "next"), (order[1], "next"), (order[2], 'next')]
        workshop_tasks.update_session(history, parent["id"], {"plan": ["Send"]})   # removing wired steps still works
        document = files.read_document(path)
        only = [n['id'] for n in sorted((n for n in document['nodes'] if 'plan_order' in n['params']), key=lambda n: n['params']['plan_order'])]
        assert len(only) == 2 and _feed(document, only[0], "task") == ('host-' + parent['id'], 'sessions')


def test_one_time_migration_rewires_existing_canvases(tmp_path, monkeypatch):
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(tmp_path))
    with application_history() as history:
        _parent, subs, _step, path = _build(history)
    wired =files.read_document(path)["wires"]

    def legacy(document):  # a canvas saved before this change: the same nodes, no task wires, no task sockets
        document["wires"] = [w for w in document["wires"] if w["id"].startswith("fixed-")]
        for node in document["nodes"]:
            if node["type"] == "param.value" or "plan_order" in node["params"]:
                node.pop("ports", None)
            if node.get("agentWork"):
                node["ports"] = {"source": [], "target": []}
    document = files.read_document(path)
    legacy(document)
    files.write_document(path, document)  # baseline source 70798c553 allowed this shape through edit; emulate those bytes
    assert _feed(files.read_document(path), subs[0]["id"], "parent") is None
    state = tmp_path / "migration-marker"
    state.mkdir()
    assert workshop_tasks.wire_existing_canvases(state) == 1
    after = files.read_document(path)["wires"]
    key = lambda w: (w["id"], w["from"]["node"], w["from"]["socket"], w["to"]["node"], w["to"]["socket"])
    assert sorted(map(key, after)) == sorted(map(key, wired))
    assert workshop_tasks.wire_existing_canvases(state) == 0                   # one time: the marker stops a rerun
    migrated = files.read_document(path)
    assert migrated['properties']['history'][-1]['op'] == 'wire task nodes'
    assert migrated['properties']['history'][-1]['undoable'] is False  # automatic invariant normalization is not offered as Undo


def test_hand_drawn_input_wire_is_kept(tmp_path, monkeypatch):
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(tmp_path))
    with application_history() as history:
        _parent, subs, _step, path = _build(history)

    def rewire(document):  # he feeds the subtask from its sibling instead of the parent
        document["wires"] = [w for w in document["wires"] if w["to"] != {"node": subs[1]["id"], "socket": "parent"}]
        document["wires"].append({"id": "his", "from": {"node": subs[0]["id"], "socket": "value"},
                                  "to": {"node": subs[1]["id"], "socket": "parent"}})
    docs.edit(path, "You", "rewire", rewire, solve_changed=False)
    docs.edit(path, "Workshop", "rewire tasks", workshop_tasks.wire_task_nodes, solve_changed=False)
    assert _feed(files.read_document(path), subs[1]["id"], "parent") == (subs[0]["id"], "value")
