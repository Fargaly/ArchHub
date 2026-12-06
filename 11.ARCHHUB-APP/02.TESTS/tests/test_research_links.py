"""Research Library (Brief A): every link becomes a result by one built-in workflow any agent runs.

Founder: "هو أنا ببعتلك كسم الريسرش ده علشان تعمل لي تسجيل في اللايبراري وخلاص" (do I send you research only so you
file it in the library?). A verdict without a trial is refused; the workbook row waits for its one writer.
Every case runs on temporary folders; web reads are injected, never the network.
"""
import asyncio
import json

import pytest


def _isolate(monkeypatch, root):
    for name in ("USERPROFILE", "HOME", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP"):
        (root / name).mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv(name, str(root / name))
    (root / "state").mkdir(exist_ok=True)
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(root / "state"))
    monkeypatch.delenv("ARCHHUB_STATE_DIR", raising=False)


def _offline(monkeypatch):
    from nodelang import agent_parity_tools as tools
    monkeypatch.setattr(tools, "web_fetch", lambda url, max_chars=0, session="": {
        "ok": True, "url": url, "status": 200, "text": "Example tool\nIt converts A to B.", "cut": False})
    repos = [{"full_name": "maker/one", "html_url": "https://github.com/maker/one", "pushed_at": "2026-12-01",
              "description": "first"}, {"full_name": "maker/two", "html_url": "https://github.com/maker/two",
                                        "pushed_at": "2026-11-01", "description": "second"}]
    monkeypatch.setattr(tools, "fetch_pinned", lambda url, **_k: (200, {}, json.dumps(repos).encode(), url))


def test_a_verdict_without_a_trial_is_refused(tmp_path, monkeypatch):
    _isolate(monkeypatch, tmp_path)
    _offline(monkeypatch)
    from nodelang import research_links as research
    first = research.read("https://github.com/maker/one")
    assert first["read_depth"].startswith("Read: ")
    with pytest.raises(ValueError, match="No trial ran"):
        research.verdict(first["id"], "adopt", "looks good")
    assert "verdict" not in research.rows()[0]


def test_the_whole_workflow_ends_in_a_verdict_a_library_row_and_a_waiting_workbook_row(tmp_path, monkeypatch):
    _isolate(monkeypatch, tmp_path)
    _offline(monkeypatch)
    from nodelang import research_links as research
    first = research.read("https://github.com/maker/one", session="agent:a")
    scan = research.creator_scan(first["id"])
    assert scan["depth"] == "2 recent public posts listed" and scan["posts"][1]["title"] == "maker/two"
    tried = research.trial(first["id"], "echo tried-it> out.txt && type out.txt")
    assert tried["exit_code"] == 0 and "tried-it" in tried["log"]
    decided = research.verdict(first["id"], "fit", "The A-to-B step fits our importer node.", "converter", "importers")
    assert decided["workbook"] == research.WAITING and decided["feed"] == str(research.feed_path())
    waiting = research.listing(waiting=True)["rows"]
    assert [r["id"] for r in waiting] == [first["id"]] and waiting[0]["verdict"] == "fit"
    assert waiting[0]["workbook"]["row"]["Read depth"].startswith("Read: ")
    research.filed(first["id"], "LEDGER!R900")
    assert research.listing(waiting=True)["rows"] == []
    stored = json.loads(research.feed_path().read_text(encoding="utf-8"))["rows"][0]
    assert stored["workbook"]["state"] == "Filed" and stored["trials"][0]["exit_code"] == 0
    with pytest.raises(ValueError, match="adopt, fit or drop"):
        research.verdict(first["id"], "maybe", "x")


def test_a_trial_needs_a_command_unless_the_link_is_a_repository(tmp_path, monkeypatch):
    _isolate(monkeypatch, tmp_path)
    _offline(monkeypatch)
    from nodelang import research_links as research
    first = research.read("https://example.org/article")
    with pytest.raises(ValueError, match="Give the trial command"):
        research.trial(first["id"])


def test_research_is_on_the_mcp_connector_and_the_canvas(tmp_path, monkeypatch):
    _isolate(monkeypatch, tmp_path)
    _offline(monkeypatch)
    from nodelang.native_agent_mcp import build_server
    server = build_server(_registry_catalogue=True)
    names = {tool.name for tool in server._tool_manager.list_tools()}
    assert {"research.run", "research.trial", "research.verdict", "research.list", "research.filed",
            "research.workflow"} <= names
    ran = asyncio.run(server._tool_manager.call_tool("research.run", {"source": "https://github.com/maker/one",
                                                                      "command": "echo hands-on"}))
    assert ran["trial"]["exit_code"] == 0 and ran["creator"]["depth"] == "2 recent public posts listed"
    from nodelang.canvas_documents import THING_ENGINES, thing_items
    items = {item["id"]: item for item in thing_items() if item["id"].startswith("research:")}
    for engine in ("research.read", "research.creator_scan", "research.trial", "research.verdict"):
        assert engine in THING_ENGINES
    assert "research:row:" + ran["id"] in items  # the row shows in the Library, read live from the owner
    from nodelang.session_files import catalogue
    shown = {item["id"]: item["cat"] for item in catalogue()}
    assert shown["research:row:" + ran["id"]] == "skill" and shown["research:trial"] == "skill"


def test_the_workflow_file_is_a_saved_skill_with_four_wired_nodes(tmp_path, monkeypatch):
    _isolate(monkeypatch, tmp_path)
    from nodelang import research_links as research
    from nodelang.session_files import load_skills
    made = research.workflow("agent:a")
    assert made["created"] is True and research.workflow()["created"] is False
    skill = next(row["skill"] for row in load_skills() if str(row["path"]) == made["path"])
    assert [n["type"] for n in skill["nodes"]] == ["research.read", "research.creator_scan", "research.trial",
                                                   "research.verdict"]
    assert len(skill["wires"]) == 3


def test_studio_research_rows_have_one_owner(tmp_path, monkeypatch):
    _isolate(monkeypatch, tmp_path)
    from nodelang import research_links as research
    from nodelang.nograph_server import JsonFile
    from nodelang.social_surface import SocialSurface
    social = JsonFile(tmp_path / "social.json", {"state": {"social": {"research": [{"id": "old1", "source": "s"}]}}})
    surface = SocialSurface(store=social)
    assert [r["id"] for r in surface.get_state()["social"]["research"]] == ["old1"]  # moved on first read
    surface._record_source({"id": "new1", "title": "t", "source": "s2", "status": "Page read", "sha256": "0",
                            "summary": "x", "transcript": ["x"], "keyFrames": []})
    assert {r["id"] for r in research.rows()} == {"old1", "new1"}
    assert social.read()["state"]["social"]["research"] == []
