"""D-074: the project canvas is a derived, read-only view built from the owners' reads (temp-folder fixtures only).

Lanes, their subsessions, workflows, live agents, release steps and pending Approve cards of one project become
nodes with live state; a subsession with no project follows its parent; the legacy folder label resolves; work
under the client tier never appears; an agent holding no task sits in "Not on a task".
"""
import re
import time

from nodelang import hook_decision, session_files


def _roots(tmp_path):
    return {"arch": {"root_id": "arch", "path": str(tmp_path / "00.ARCHUB"), "label": "ArchHub"},
            "other": {"root_id": "other", "path": str(tmp_path / "Other"), "label": "Other"}}


def test_legacy_label_and_parent_inheritance(tmp_path):
    roots = _roots(tmp_path)
    # The folder name of a registered root resolves the old label, still only when exactly one root matches.
    assert session_files._project_of({"taskContext": {"project": "00.ARCHUB"}}, roots)["id"] == "arch"
    twin = {**roots, "twin": {"root_id": "twin", "path": str(tmp_path / "x" / "00.ARCHUB"), "label": "Twin"}}
    assert session_files._project_of({"taskContext": {"project": "00.ARCHUB"}}, twin)["id"] == ""
    rows = {"lane": {"id": "lane", "project": "00.ARCHUB", "parent_id": None},
            "sub": {"id": "sub", "project": "", "parent_id": "lane"},
            "subsub": {"id": "subsub", "project": None, "parent_id": "sub"},
            "loop": {"id": "loop", "project": "", "parent_id": "loop"}}
    assert session_files.project_of_task(rows["subsub"], rows, roots) == "arch"
    assert session_files.project_of_task(rows["loop"], rows, roots) == ""


def _fixture(tmp_path):
    base = tmp_path / "00.ARCHUB"
    tasks = [
        {"id": "release", "title": "Release", "status": "claimed", "project": "arch", "parent_id": None, "members": []},
        {"id": "design", "title": "Design", "status": "open", "project": "00.ARCHUB", "parent_id": None, "members": []},
        {"id": "d1", "title": "Home exactly the design", "status": "done", "project": "", "parent_id": "design"},
        {"id": "d2", "title": "Canvas exactly the design", "status": "open", "project": "", "parent_id": "design"},
        {"id": "old", "title": "Old lane", "status": "done", "project": "arch", "parent_id": None, "archived": 1},
        {"id": "client", "title": "Client job", "status": "open", "project": "arch", "parent_id": None,
         "session_path": str(base / "CLIENTS-TIER" / "job.archhub")},
        {"id": "elsewhere", "title": "Other work", "status": "open", "project": "other", "parent_id": None},
    ]
    sessions = [{"id": "wf", "title": "Keep everything updated", "path": str(base / "keep.archhub"), "kind": "workflow",
                 "task": "", "project": {"id": "arch", "label": "ArchHub"}, "state": "open", "context": {"plan": []}}]
    declarations = [
        {"root": "a1", "agent": "Claude", "runtime": "claude-code", "status": "working", "cwd": str(base / "x"), "work": "release"},
        {"root": "a2", "agent": "Codex", "runtime": "codex", "status": "idle", "cwd": str(base)},
        {"root": "a3", "agent": "Gemini", "runtime": "gemini-cli", "status": "working", "cwd": str(tmp_path / "Other")}]
    approvals = [{"id": "c1", "title": "Publish the release", "status": "pending", "projectId": "arch", "taskId": "release"},
                 {"id": "c2", "title": "Done one", "status": "approved", "projectId": "arch"}]
    release = {"path": str(base / "Release.archhub"), "nodes": [
        {"id": "n2", "type": "script.python", "title": "Build", "position": {"x": 200}, "result": {"status": "Running"}},
        {"id": "n1", "type": "script.python", "title": "Fetch revision", "position": {"x": 300}, "result": {"status": "Done"}},
        {"id": "start", "type": "thing.session", "title": "Session", "fixed": True, "position": {"x": 0}}],
        "wires": [{"id": "w", "from": {"node": "n1", "socket": "result"}, "to": {"node": "n2", "socket": "a"}}]}
    return tasks, sessions, declarations, approvals, release


def _build(tmp_path, monkeypatch, **extra):
    monkeypatch.setattr(hook_decision, "_PRIVATE_PATH", re.compile(r"CLIENTS-TIER", re.I))
    roots = _roots(tmp_path)
    tasks, sessions, declarations, approvals, release = _fixture(tmp_path)
    rows = list(roots.values())
    of_path = lambda p: str((hook_decision._project_row(rows, path=p) or {}).get("root_id") or "")
    return session_files.project_canvas("arch", roots=roots, sessions=sessions, tasks=tasks, declarations=declarations,
                                        approvals=approvals, release=release, project_of_path=of_path, **extra)


def test_project_canvas_nodes_wires_and_states(tmp_path, monkeypatch):
    view = _build(tmp_path, monkeypatch)
    nodes = {n["id"]: n for n in view["nodes"]}
    assert {"release", "design", "d1", "d2", "wf", "release:n1", "release:n2", "agent:a1", "agent:a2", "approval:c1"} == set(nodes)
    assert nodes["design"]["kind"] == "session" and nodes["d1"]["kind"] == "subsession"
    assert nodes["design"]["steps"] == {"done": 1, "total": 2}
    assert nodes["release"]["state"] == "Needs you" and nodes["release"]["needsYou"] == 1
    assert nodes["d1"]["state"] == "Done" and nodes["d2"]["state"] == "Planned"
    assert nodes["wf"]["kind"] == "workflow" and nodes["wf"]["opens"] == {"kind": "file", "ref": str(tmp_path / "00.ARCHUB" / "keep.archhub")}
    assert [n["title"] for n in view["nodes"] if n["kind"] == "release-step"] == ["Fetch revision", "Build"]
    assert nodes["release:n2"]["state"] == "Working"
    assert nodes["agent:a1"]["group"] == "" and nodes["agent:a2"]["group"] == "Not on a task"
    assert nodes["approval:c1"]["opens"] == {"kind": "approval", "ref": "c1"}
    wires = {(w["from"], w["to"], w["kind"]) for w in view["wires"]}
    assert {("design", "d1", "subthread"), ("design", "d2", "subthread"), ("agent:a1", "release", "agent"),
            ("approval:c1", "release", "approval"), ("release:n1", "release:n2", "step")} <= wires
    assert view["counts"]["needsYou"] == 1 and view["project"]["name"] == "ArchHub"


def test_archived_work_sits_behind_one_filter(tmp_path, monkeypatch):
    assert "old" not in {n["id"] for n in _build(tmp_path, monkeypatch)["nodes"]}
    shown = {n["id"]: n for n in _build(tmp_path, monkeypatch, show_archived=True)["nodes"]}
    assert shown["old"]["state"] == "Archived"


def test_client_tier_work_and_other_projects_never_appear(tmp_path, monkeypatch):
    ids = {n["id"] for n in _build(tmp_path, monkeypatch)["nodes"]}
    assert "client" not in ids and "elsewhere" not in ids and "agent:a3" not in ids


def test_three_hundred_nodes_build_inside_the_scope_entry_budget(tmp_path, monkeypatch):
    monkeypatch.setattr(hook_decision, "_PRIVATE_PATH", re.compile(r"CLIENTS-TIER", re.I))
    roots = _roots(tmp_path)
    tasks = [{"id": "lane%d" % i, "title": "Lane %d" % i, "status": "open", "project": "arch", "parent_id": None}
             for i in range(20)]
    tasks += [{"id": "sub%d" % i, "title": "Sub %d" % i, "status": "claimed", "project": "", "parent_id": "lane%d" % (i % 20)}
              for i in range(200)]
    declarations = [{"root": "ag%d" % i, "agent": "A", "runtime": "codex", "status": "working",
                     "cwd": str(tmp_path / "00.ARCHUB"), "work": "sub%d" % i} for i in range(40)]
    approvals = [{"id": "c%d" % i, "title": "Card", "status": "pending", "projectId": "arch", "taskId": "sub%d" % i}
                 for i in range(40)]
    rows = list(roots.values())
    of_path = lambda p: str((hook_decision._project_row(rows, path=p) or {}).get("root_id") or "")
    started = time.perf_counter()
    view = session_files.project_canvas("arch", roots=roots, sessions=[], tasks=tasks, declarations=declarations,
                                        approvals=approvals, project_of_path=of_path)
    elapsed = (time.perf_counter() - started) * 1000
    print("project canvas: %d nodes in %.1f ms" % (len(view["nodes"]), elapsed))
    assert len(view["nodes"]) == 300 and elapsed <= 150


def test_an_empty_project_keeps_the_all_projects_answer(monkeypatch, tmp_path):
    """?project= empty answers exactly as before (roster view); a project id answers its project canvas."""
    from types import SimpleNamespace
    from nodelang import nograph_server, workshop_mailbox
    roster = [{"id": "codex", "name": "Codex", "runtime": "codex", "presence": "running", "evidence": "process"}]
    monkeypatch.setattr(nograph_server, "_list_agents", lambda: roster)
    monkeypatch.setattr(workshop_mailbox, "profile_database", lambda: tmp_path / "missing.sqlite3")
    before = nograph_server.r_agents_canvas(None, SimpleNamespace(query={}))
    assert before == {"ok": True, "agents": roster, "tasks": [], "wires": [], "sessions": [
        {"id": "runtime:codex", "name": "Codex", "vendor": "codex", "status": "running", "task": None,
         "taskTitle": "", "message": None}]}
    monkeypatch.setattr(nograph_server, "_list_approvals", lambda: [{"id": "c1"}])
    monkeypatch.setattr(session_files, "read_project_canvas",
                        lambda project, approvals, show_archived=False, processes=(): {"project": project, "cards": approvals})
    assert nograph_server.r_agents_canvas(None, SimpleNamespace(query={"project": ["arch"]})) == {
        "project": "arch", "cards": [{"id": "c1"}]}


def test_an_agent_that_never_declared_still_shows(tmp_path, monkeypatch):
    """A live agent app working in the project folder appears even with no Workshop declaration; a declared one once."""
    processes = [{"pid": 501, "runtime": "copilot", "name": "GitHub Copilot", "cwd": str(tmp_path / "00.ARCHUB" / "x")},
                 {"pid": 502, "runtime": "codex", "name": "Codex", "cwd": str(tmp_path / "Other")},
                 {"pid": 77, "runtime": "claude-code", "name": "Claude Code", "cwd": str(tmp_path / "00.ARCHUB")}]
    monkeypatch.setattr(hook_decision, "_PRIVATE_PATH", re.compile(r"CLIENTS-TIER", re.I))
    roots = _roots(tmp_path)
    tasks, sessions, declarations, approvals, _release = _fixture(tmp_path)
    declarations[0]["pid"] = 77
    rows = list(roots.values())
    of_path = lambda p: str((hook_decision._project_row(rows, path=p) or {}).get("root_id") or "")
    view = session_files.project_canvas("arch", roots=roots, sessions=sessions, tasks=tasks, declarations=declarations,
                                        approvals=approvals, project_of_path=of_path, processes=processes)
    nodes = {n["id"]: n for n in view["nodes"]}
    assert "process:501" in nodes and "process:502" not in nodes and "process:77" not in nodes
    assert nodes["process:501"]["group"] == "Not on a task"
    assert nodes["process:501"]["cover"] == "Not declared in the Workshop; follows the project mode for ArchHub tools only"
