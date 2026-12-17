"""Every host-effect route passes the one shared effect boundary (enforce.guard_effect) exactly once.

Codex B8 review 3 / coordinator e81cf: whichever route reaches a host engine (a canvas node, the relay's host.exec or
connector.call, an Allowed native command through command_registry, every MCP host tool) is bound to its own program
and judged in one place. guard_effect is spied (it still runs), never mocked away; only the program side (the broker
call or the engine body) is recorded instead of touching a real program. The MCP host tools are discovered from the
host tool registry, so a new tool that skips the boundary fails here.

Run: python -m pytest 02.TESTS/tests_replica/test_host_effect_boundary.py -q
"""
import asyncio
import json

import pytest

import founder_decision


@pytest.fixture
def boundary(monkeypatch):
    """(guard_effect calls, program calls): the boundary still runs; only the program is recorded."""
    from nodelang import enforce, host_brokers, native_host_tools
    from nodelang.pipeline_engines import PIPELINE_ENGINES
    real, guarded, reached = enforce.guard_effect, [], []

    def counted(name, *args, **kwargs):
        guarded.append(name)
        return real(name, *args, **kwargs)

    def program(engine):
        return lambda params, feeds=None: reached.append(engine) or ({"ok": True}, "ran")
    monkeypatch.setattr(enforce, "guard_effect", counted)
    for table in (host_brokers.ENGINES, PIPELINE_ENGINES):
        for engine in [name for name in table if name.split(".")[0] in host_brokers.HOST_EFFECT_PROGRAMS]:
            monkeypatch.setitem(table, engine, program(engine))
    monkeypatch.setattr(native_host_tools, "_broker", lambda service, route, *a, **k: reached.append(service + route)
                        or {"ok": True})
    return guarded, reached


def _allow(*programs):
    from nodelang.hook_decision import write_permissions
    write_permissions({"tools": {program: "Allowed" for program in programs}}, capability=founder_decision.CAPABILITY)


def _value(answer):
    return answer[1] if isinstance(answer, tuple) else json.loads(answer[0].text)


@pytest.mark.parametrize("tool", ["host.exec", "connector.call"])
def test_the_relay_dispatches_its_engine_through_the_boundary_once(boundary, tool):
    from nodelang.cloud_relay import run_remote_effect
    guarded, reached = boundary
    key = "engine" if tool == "host.exec" else "name"
    run_remote_effect(tool, {key: "max.exec", "params": {"code": "$.wirecolor = red"}})
    assert guarded == ["max.exec"] and reached == ["max.exec"]


def test_a_canvas_node_reaches_its_engine_through_the_boundary_once(boundary):
    from nodelang import enforce
    from nodelang.session_files import new_document, run_document
    guarded, reached = boundary
    document = new_document("Boundary")
    document["nodes"] = [{"id": "m", "type": "max.exec", "title": "Max", "params": {"code": "$.wirecolor = red"},
                          "position": {"x": 0, "y": 0}}]
    run_document(document, invoke=enforce.guard_effect)
    assert guarded == ["max.exec"] and reached == ["max.exec"]


def test_a_canvas_max_reset_he_allowed_waits_on_the_card_and_never_reaches_max(boundary):
    """Codex B8 review 3 item 1: a max.exec node with resetMaxFile, no approvalRequired, went straight to Max."""
    from nodelang import enforce
    from nodelang.session_files import new_document, run_document
    _guarded, reached = boundary
    _allow("max")
    document = new_document("Boundary")
    document["nodes"] = [{"id": "m", "type": "max.exec", "title": "Max", "params": {"code": "resetMaxFile #noPrompt"},
                          "position": {"x": 0, "y": 0}}]
    ran = run_document(document, invoke=enforce.guard_effect)
    assert reached == [], ran
    assert ran["results"]["m"]["output"].get("approvalId"), ran["results"]["m"]


def _host_write_tools():
    """Discovered from the registry: every native host tool that writes into a program."""
    from nodelang.host_brokers import HOST_EFFECT_PROGRAMS
    from nodelang.native_host_tools import FOLDED_PROGRAMS, HOST_TOOLS, _program
    rows = []
    for spec in HOST_TOOLS:
        program = (spec.get("engine") or "").split(".")[0]
        if spec.get("kind") == "write" and program in HOST_EFFECT_PROGRAMS and spec.get("op") != "host.launch" \
                and _program(spec) not in FOLDED_PROGRAMS:
            rows.append((spec["id"], program))
    assert rows, "the host tool registry lists no writing host tool"
    return rows


def _arguments(tool):
    sample = {"string": "x", "integer": 1, "number": 1.0, "boolean": False, "array": [], "object": {}}
    schema = tool.parameters or {}
    return {name: sample.get((schema.get("properties", {}).get(name) or {}).get("type"), "x")
            for name in schema.get("required", [])}


@pytest.mark.parametrize("name, program", _host_write_tools())
def test_every_native_host_tool_he_allowed_reaches_its_program_through_the_boundary_once(boundary, name, program):
    """Through the tool manager, as an agent calls it: command_registry admits it (his Allowed), then the boundary."""
    from nodelang.native_agent_mcp import build_server
    guarded, reached = boundary
    _allow(program)
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    tool = server._tool_manager.get_tool(name)
    value = _value(asyncio.run(server.call_tool(name, _arguments(tool))))
    assert not value.get("approvalId"), value
    assert len(guarded) == 1 and len(reached) == 1, (guarded, reached)


def _folded_write_verbs():
    """Discovered from the registry: the folded Revit/AutoCAD write verbs, reached through <program>_run."""
    from nodelang.native_host_tools import FOLDED_PROGRAMS, RESTORED_BROKERS, _program
    rows = [(spec["id"], _program(spec)) for spec in RESTORED_BROKERS
            if _program(spec) in FOLDED_PROGRAMS and spec.get("kind") == "write"]
    assert rows, "the registry lists no folded write verb"
    return rows


@pytest.mark.parametrize("verb, program", _folded_write_verbs())
def test_every_folded_write_verb_he_allowed_reaches_its_program_through_the_boundary_once(boundary, verb, program):
    from nodelang.native_agent_mcp import build_server
    from nodelang.native_host_tools import RESTORED_BROKERS
    guarded, reached = boundary
    spec = next(spec for spec in RESTORED_BROKERS if spec["id"] == verb)
    _allow(program, verb)
    sample = {"text": "x", "integer": 1, "number": 1.0, "bool": False, "json": {}, "list": []}
    arguments = {name: sample.get(kind, "x") for name, kind in spec.get("types", {}).items()
                 if name in spec.get("required", ())}
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    from mcp.server.fastmcp.exceptions import ToolError
    try:  # R192: a folded write waits for Approve (a card, or its engine's grant refusal) even when he Allowed it
        value = _value(asyncio.run(server.call_tool(program + "_run", {"tool": verb, "arguments": arguments})))
    except ToolError as refused:
        value = {"refused": str(refused)}
    # no program is reached except through exactly one boundary pass
    assert len(guarded) <= 1 and (reached == [] or len(guarded) == 1), (verb, value, guarded, reached)


def _approve(card_id):
    from founder_decision import ask_apply
    from nodelang.hook_decision import ask_reviews
    card = next(c for c in ask_reviews() if c["id"] == card_id)
    return ask_apply(card["id"], card["input_digest"], "approve")


def _held_workflow(tmp_path, engine="max.exec", params=None):
    """Run the saved workflow as the canvas Run button and canvas.run do (canvas_tools.canvas_run: the effect boundary,
    the file's own run); answers the held node's saved result and its card id."""
    from nodelang.canvas_tools import canvas_run
    from nodelang.hook_decision import ask_reviews
    from nodelang.session_files import new_document, read_document, write_document
    document = new_document("Held boundary")
    document["nodes"] = [{"id": "m", "type": engine, "title": "Host",
                          "params": params or {"code": "resetMaxFile #noPrompt"}, "position": {"x": 0, "y": 0}}]
    path = tmp_path / "held.archhub"
    write_document(path, document)

    def run():
        canvas_run(str(path))
        node = next(n for n in read_document(path)["nodes"] if n["id"] == "m")
        cards = ask_reviews()
        return {"results": {"m": node.get("result") or {}}, "approvalId": cards[0]["id"] if len(cards) == 1 else None}
    return run


def test_a_held_workflow_node_reads_waiting_for_approval_with_its_card_and_resumes_once(boundary, tmp_path):
    """Coordinator e81cf: a held host effect is never a failed node; it waits on his one card and an approval
    resumes it exactly once."""
    from nodelang.hook_decision import ask_reviews
    _guarded, reached = boundary
    _allow("max")
    paused = _held_workflow(tmp_path)()
    node = paused["results"]["m"]
    assert node["status"] == "Waiting for approval" and paused["approvalId"] and reached == [], node
    assert [card["id"] for card in ask_reviews()] == [paused["approvalId"]]
    _approve(paused["approvalId"])
    assert reached == ["max.exec"]
    try:  # one card, decided once: a second approval runs nothing
        _approve(paused["approvalId"])
    except Exception:  # noqa: BLE001 - a refusal is also fine; only a second run is not
        pass
    assert reached == ["max.exec"]


def test_an_engine_that_holds_itself_becomes_the_same_card_with_its_counts(boundary, tmp_path, monkeypatch):
    """B11's Revit effect check answers {held, deleted_count, categories, attempted}: the same one card, its counts
    in the summary; the approved release runs it once."""
    from nodelang.hook_decision import _RELEASING, ask_reviews
    from nodelang.pipeline_engines import PIPELINE_ENGINES
    _guarded, reached = boundary

    def revit(params, feeds=None):
        reached.append("revit.execute_csharp")
        if _RELEASING.get(False):
            return {"ok": True}, "ran"
        return {"ok": False, "held": "risky-action", "deleted_count": 2, "categories": ["Walls"], "attempted": True}, ""
    monkeypatch.setitem(PIPELINE_ENGINES, "revit.execute_csharp", revit)
    paused = _held_workflow(tmp_path, "revit.execute_csharp", {"code": 'result = Doc.Title;'})()
    assert paused["results"]["m"]["status"] == "Waiting for approval", paused["results"]["m"]
    card = next(c for c in ask_reviews() if c["id"] == paused["approvalId"])
    # The one summary every card path uses (native_host_tools.effect_summary): the count and the category.
    assert "delete 2 elements (Walls)" in json.dumps(card), card
    _approve(paused["approvalId"])
    assert reached == ["revit.execute_csharp", "revit.execute_csharp"]


def test_a_held_relay_canvas_node_waits_on_one_card_and_resumes_once(boundary, tmp_path):
    from nodelang.cloud_relay import run_remote_effect
    from nodelang.hook_decision import ask_reviews
    from nodelang.session_files import new_document, write_document
    _guarded, reached = boundary
    _allow("max")
    document = new_document("Relay held")
    document["nodes"] = [{"id": "m", "type": "max.exec", "title": "Max", "params": {"code": "resetMaxFile #noPrompt"},
                          "position": {"x": 0, "y": 0}}]
    path = tmp_path / "relay.archhub"
    write_document(path, document)
    run_remote_effect("canvas.run", {"path": str(path)})
    cards = ask_reviews()
    assert len(cards) == 1 and reached == [], cards
    _approve(cards[0]["id"])
    assert reached == ["max.exec"]


def test_a_scheduled_automation_with_a_held_host_effect_asks_as_the_automation(boundary, tmp_path):
    """Coordinator e81cf: his own automations get a card from "automation: <workflow>", never the no-asker refusal."""
    from nodelang.canvas_triggers import TriggerService
    from nodelang.hook_decision import ask_reviews
    from nodelang.session_files import SessionFiles, catalogue, new_document, read_document, write_document
    _guarded, reached = boundary
    _allow("max")
    items = {row["id"]: row for row in catalogue()}
    document = new_document("Nightly reset")
    document["nodes"] = [
        {"id": "t", "item": "tr_schedule", "type": items["tr_schedule"]["engine"], "title": "Trigger",
         "params": {**items["tr_schedule"]["params"], "ask_before_running": False, "every_seconds": "600"},
         "position": {"x": 0, "y": 0}},
        {"id": "m", "type": "max.exec", "title": "Max", "params": {"code": "resetMaxFile #noPrompt"},
         "position": {"x": 300, "y": 0}}]
    document["wires"] = [{"id": "w", "from": {"node": "t", "socket": "payload"}, "to": {"node": "m", "socket": "in"}}]
    path = tmp_path / "nightly.archhub"
    write_document(path, document)
    SessionFiles().remember(path, document)
    service = TriggerService()
    try:
        service.refresh()
        service.fire((str(path), "t"), "trigger.schedule")
        node = next(n for n in read_document(path)["nodes"] if n["id"] == "m")
        assert node["result"]["status"] == "Waiting for approval" and reached == [], node
        cards = ask_reviews()
        assert len(cards) == 1 and "automation: Nightly reset" in json.dumps(cards[0]), cards
        _approve(cards[0]["id"])
        assert reached == ["max.exec"]
    finally:
        service.close()


# Every family that calls a host engine table entry directly, and why it is behind the boundary (Codex B8 review 4).
# A new caller fails test_every_route_family_is_behind_the_boundary until it is routed through guard_effect.
DIRECT_ENGINE_CALLERS = {
    ("native_host_tools.py", "_engine"): "reached only inside effect() (guard_effect) or read()",
    ("native_host_tools.py", "_run_engine"): "reached only inside effect() (guard_effect) or read()",
    ("host_exec.py", "_invoke_of.invoke"): "inside the host.exec engine, which runs only through guard_effect",
    ("cloud_relay.py", "host_read"): "the remote read path: HOST_READ_TOOLS only, never an effect",
}
BOUNDARY_NAMES = {"guard_effect", "invoke_admitted_effect"}


ENGINE_TABLES = ("ENGINES", "PIPELINE_ENGINES")  # the tables that hold host engines, by name or attribute


def _families(sources=None):
    """(direct engine-table callers, invoke= callbacks that skip the boundary) found by an AST scan of nodelang, or of
    the given {relative name: source} (the court's own counterexamples)."""
    import ast
    from pathlib import Path
    import nodelang
    if sources is None:
        root = Path(nodelang.__file__).parent
        sources = {path.relative_to(root).as_posix(): path.read_text(encoding="utf-8-sig")
                   for path in sorted(root.rglob("*.py"))}
    direct, unguarded = set(), []
    for relative, text in sources.items():
        tree = ast.parse(text)
        functions = {node.name: node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}

        def names_boundary(node):
            """A real CALL of the boundary on the path (Codex B8 review 5: naming it in a tuple proves nothing)."""
            return any(isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", "")) in BOUNDARY_NAMES
                       for n in ast.walk(node))

        def guarded(value, scopes, seen=()):
            """The invoke a route passes resolves to the boundary: guard_effect itself, a function or lambda that
            calls it, the caller's own invoke parameter passed on, or a local name assigned one of those."""
            if value is None or isinstance(value, ast.Constant) and value.value is None:
                return True
            if isinstance(value, ast.IfExp):
                return guarded(value.body, scopes, seen) and guarded(value.orelse, scopes, seen)
            if isinstance(value, ast.Attribute):
                return value.attr in BOUNDARY_NAMES or value.attr == "invoke"
            if isinstance(value, ast.Lambda):
                return names_boundary(value)
            if not isinstance(value, ast.Name) or value.id in seen:
                return False
            if value.id in BOUNDARY_NAMES:
                return True
            for scope in reversed(scopes):  # innermost first, as Python resolves a closure
                params = scope.args.args + scope.args.kwonlyargs + scope.args.posonlyargs
                if value.id in [a.arg for a in params]:
                    return True  # the caller's own invoke, passed on (it is judged where it is made)
                local = [n for n in ast.walk(scope) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                         and n.name == value.id and n is not scope]
                if local:
                    return all(names_boundary(n) for n in local)
                assigned = [n.value for n in ast.walk(scope) if isinstance(n, ast.Assign)
                            and any(isinstance(t, ast.Name) and t.id == value.id for t in n.targets)]
                if assigned:
                    return all(guarded(v, scopes, seen + (value.id,)) for v in assigned)
            body = functions.get(value.id)
            return body is not None and names_boundary(body)

        def visit(node, stack, scopes):
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    visit(child, stack + [child.name], scopes + [child])
                    continue
                if isinstance(child, ast.Call):
                    func = child.func
                    table = func.value if isinstance(func, ast.Subscript) else None
                    if getattr(table, "id", getattr(table, "attr", None)) in ENGINE_TABLES:  # ENGINES[...] or mod.ENGINES[...]
                        direct.add((relative, ".".join(stack) or "<module>"))
                    for keyword in child.keywords:
                        if keyword.arg == "invoke" and not guarded(keyword.value, scopes):
                            unguarded.append((relative, ".".join(stack), ast.unparse(keyword.value)))
                visit(child, stack, scopes)
        visit(tree, [], [])
    return direct, unguarded


def test_every_route_family_is_behind_the_boundary():
    direct, unguarded = _families()
    assert direct == set(DIRECT_ENGINE_CALLERS), sorted(direct ^ set(DIRECT_ENGINE_CALLERS))
    assert unguarded == [], unguarded


def test_the_family_court_catches_codex_counterexamples():
    """Codex B8 review 5: an engine table reached through a module attribute, and a callback that only names the
    boundary without calling it, are both caught."""
    direct, unguarded = _families({
        "via_attribute.py": "from nodelang import host_brokers\n"
                            "def run(params):\n    return host_brokers.ENGINES['max.exec'](params, {})\n",
        "names_only.py": "from nodelang.enforce import guard_effect\n"
                         "def go(document):\n"
                         "    return run_document(document, invoke=lambda e, f, p, d: (guard_effect, f(p, d))[1])\n",
    })
    assert direct == {("via_attribute.py", "run")}
    assert [(name, where) for name, where, _value in unguarded] == [("names_only.py", "go")]


def test_a_saved_skill_reaches_its_host_engine_through_the_boundary_once(boundary, tmp_path):
    """Codex B8 review 4 item 1: execute_saved_skill called effect(params, feeds) directly."""
    from nodelang.baboom_work_presence import execute_saved_skill
    from nodelang.session_files import new_document, write_document
    guarded, reached = boundary
    document = new_document("Skill")
    document["nodes"] = [{"id": "m", "type": "max.exec", "title": "Max", "params": {"code": "$.wirecolor = red"},
                          "position": {"x": 0, "y": 0}}]
    skill = tmp_path / "skill.archhub"
    write_document(skill, document)
    execute_saved_skill(skill, tmp_path / "dropped.txt")
    assert guarded == ["max.exec"] and reached == ["max.exec"]


def test_an_engine_ask_beats_a_program_allowed_on_the_native_route(boundary):
    """Codex B8 review 4 item 2: max.python Ask must win over max Allowed before the Allowed release."""
    from nodelang.hook_decision import write_permissions
    from nodelang.native_agent_mcp import build_server
    from mcp.server.fastmcp.exceptions import ToolError
    _guarded, reached = boundary
    write_permissions({"tools": {"max": "Allowed", "max.python": "Ask"}}, capability=founder_decision.CAPABILITY)
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    try:
        value = _value(asyncio.run(server.call_tool("max_execute_python", {"code": "x = 1"})))
        assert value.get("approvalId"), value
    except ToolError as refused:  # refused by the unset program switch on that card path: also never run
        assert "host effect permission" in str(refused), refused
    assert reached == []


def test_an_engine_only_allowed_runs_a_plain_native_command_with_no_card(boundary):
    """Codex B8 review 5 item 5: max.python Allowed alone lets a plain rt.box() run (strictest and Allowed read the
    same names)."""
    from nodelang.hook_decision import ask_reviews, write_permissions
    from nodelang.native_agent_mcp import build_server
    _guarded, reached = boundary
    write_permissions({"tools": {"max.python": "Allowed"}}, capability=founder_decision.CAPABILITY)
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    value = _value(asyncio.run(server.call_tool("max_execute_python", {"code": "rt.box()"})))
    assert not value.get("approvalId") and reached == ["max.python"] and ask_reviews() == [], value


def test_a_native_host_command_carrying_a_secret_is_refused_before_admission_and_never_carded(boundary, monkeypatch):
    """Codex B8 review 5 item 6: harm first on the native route; a secret is never saved on a card (stand-in
    scanner: it flags its marker)."""
    from mcp.server.fastmcp.exceptions import ToolError
    from nodelang import hook_decision
    from nodelang.native_agent_mcp import build_server
    _guarded, reached = boundary
    monkeypatch.setattr(hook_decision, "scan_secrets", lambda text, env, **kw: (
        "ok", [{"kind": "secret", "rule": "stand-in", "where": "input"}] if "SCANNER-FLAGS-THIS" in text else [],
        "test"))
    for tools in ({"max": "Allowed"}, {}):  # admitted by his Allowed, or bound for a card: refused either way
        write_permissions = hook_decision.write_permissions
        write_permissions({"tools": tools}, capability=founder_decision.CAPABILITY)
        server = build_server(mailbox_call=lambda *args, **kwargs: {})
        with pytest.raises(ToolError, match="(?i)refused"):
            asyncio.run(server.call_tool("max_execute_python", {"code": "token = 'SCANNER-FLAGS-THIS'"}))
    assert reached == [] and hook_decision.ask_reviews() == []


def test_a_native_command_the_program_held_itself_becomes_his_card(boundary, monkeypatch):
    """Codex B8 review 4 item 4: B11's held answer from an Allowed native command is his card, never Done."""
    from nodelang import host_brokers
    from nodelang.native_agent_mcp import build_server
    _guarded, reached = boundary
    _allow("max")
    held = {"ok": False, "held": "risky-action", "deleted_count": 3, "categories": ["Geometry"], "attempted": True}
    monkeypatch.setitem(host_brokers.ENGINES, "max.python",
                        lambda params, feeds=None: reached.append("max.python") or (held, ""))
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    value = _value(asyncio.run(server.call_tool("max_execute_python", {"code": "x = 1"})))
    assert value.get("approvalId") and value.get("status") == "Waiting for approval", value
    from nodelang.hook_decision import ask_reviews
    card = next(c for c in ask_reviews() if c["id"] == value["approvalId"])
    assert "delete 3 elements" in json.dumps(card), card  # B11 effect_summary, the one summary of a held run


def test_a_nested_held_canvas_answer_is_his_card(boundary, tmp_path, monkeypatch):
    """Codex B8 review 4 item 4: the canvas Revit engine answers {'out': <broker response>}; a held response inside
    it is the same card."""
    from nodelang.pipeline_engines import PIPELINE_ENGINES
    from nodelang.hook_decision import _RELEASING
    _guarded, reached = boundary

    def revit(params, feeds=None):
        reached.append("revit.execute_csharp")
        if _RELEASING.get(False):
            return {"out": {"ok": True}}, "ran"
        return {"out": {"ok": False, "held": "risky-action", "deleted_count": 1, "categories": ["Doors"]}}, ""
    monkeypatch.setitem(PIPELINE_ENGINES, "revit.execute_csharp", revit)
    paused = _held_workflow(tmp_path, "revit.execute_csharp", {"code": 'result = Doc.Title;'})()
    assert paused["results"]["m"]["status"] == "Waiting for approval", paused["results"]["m"]
    _approve(paused["approvalId"])
    assert reached == ["revit.execute_csharp", "revit.execute_csharp"]


def test_no_agent_tool_engine_dispatches_a_host_engine_around_the_boundary():
    """The agent tools are canvas nodes and MCP tools of their own; none of them is a host engine (if one becomes one,
    it must be added above)."""
    from nodelang.agent_parity_tools import AGENT_TOOL_ENGINES
    from nodelang.host_brokers import HOST_EFFECT_PROGRAMS
    assert not [engine for engine in AGENT_TOOL_ENGINES if engine.split(".")[0] in HOST_EFFECT_PROGRAMS]
