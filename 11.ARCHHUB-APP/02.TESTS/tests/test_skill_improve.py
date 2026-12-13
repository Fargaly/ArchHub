"""Improve this skill (res-094 brief D, WikiSkill Alg. 1): a seeded weak skill gets better on held-out cases, the
knowledge layers live in the skill's own file, a worse edit is reverted, and only the Approve card replaces it."""
import json
import os

import pytest

import founder_decision

from nodelang import hook_decision, skill_improve


def _weak_skill():
    return {"format": "archhub", "version": 1, "id": "greet", "title": "Greeting", "groups": [], "notes": [], "wires": [],
            "nodes": [{"id": "word", "type": "param.value", "params": {"type": "text", "value": "helo"}}], "properties": {}}


CASES = [{"inputs": {"name": n}, "expect": "hello " + n} for n in ("Ana", "Ben", "Cy", "Dee")]


class Owner:
    """The session_files owner in memory: read and write one .archhub document."""
    def __init__(self):
        self.files, self.notes = {"skill.archhub": _weak_skill()}, []

    def read(self, path):
        return json.loads(json.dumps(self.files[path]))

    def write(self, path, document, note):
        self.files[path] = json.loads(json.dumps(document))
        self.notes.append(note)


def run_case(document, inputs):
    """The skill: its word parameter, then the name."""
    word = next(n for n in document["nodes"] if n["id"] == "word")["params"]["value"]
    return {"text": word + " " + inputs["name"]}


def _run(owner, propose, **kw):
    cards = kw.pop("cards", {})

    def hold_card(title, detail):
        hold, digest = hook_decision.agent_permission(os.environ, "Improve this skill", title, "write", detail, "")
        cards[hold] = digest
        return {"id": hold, "digest": digest}
    return skill_improve.improve("skill.archhub", CASES, read=owner.read, write=owner.write, run_case=run_case,
                                 propose=propose, hold_card=hold_card,
                                 card_status=lambda hold: hook_decision.approval_status(os.environ, hold),
                                 card_detail=lambda hold: hook_decision.approval_input(os.environ, hold), **kw), cards


FIX = json.dumps({"note": "every case misses the second l of hello", "node": "word", "param": "value", "value": "hello",
                  "why": "the expected greeting is hello"})


def test_a_weak_skill_improves_on_held_out_cases_and_waits_for_its_approve_card():
    owner = Owner()
    (out, display), cards = _run(owner, lambda prompt: FIX)
    assert display == "0% → 100% on held-out cases"
    assert [r["decision"] for r in out["report"]] == ["Baseline", "Kept", "Waiting for your approval"]
    saved = owner.files["skill.archhub"]
    assert saved["nodes"][0]["params"]["value"] == "helo", "the skill itself changes only on its Approve card"
    knowledge = saved["properties"][skill_improve.KNOWLEDGE]
    assert knowledge["raw"] and all({"inputs", "output", "passed", "variant"} <= set(t) for t in knowledge["raw"])
    assert knowledge["wiki"]["patterns"] == ["every case misses the second l of hello"]
    assert knowledge["wiki"]["impact"][-1]["decision"] == "Accepted" and knowledge["wiki"]["impact"][-1]["val"] == 1.0
    [(hold, digest)] = cards.items()
    assert hook_decision.approval_status(os.environ, hold) == "pending"
    assert [c["summary"] for c in hook_decision.ask_reviews() if c["id"] == hold][0].startswith('Improve this skill: Replace skill "Greeting"')
    # Run again while the card waits: nothing new is tried, nothing changes.
    (again, label), _ = _run(owner, lambda prompt: pytest.fail("no proposal while the card waits"))
    assert label == "Waiting for approval" and again["report"][-1]["decision"] == "Waiting for your approval"
    # Approve on the card, then Run: the improved skill replaces it and one step back stays in the file.
    founder_decision.ask_apply(hold, digest, "approve", os.environ, decided_by="founder")
    (done, label), _ = _run(owner, lambda prompt: pytest.fail("no proposal on promotion"))
    assert label == "Promoted" and done["report"][-1]["decision"] == "Promoted" and owner.files["skill.archhub"]["nodes"][0]["params"]["value"] == "hello"
    assert owner.files["skill.archhub"]["properties"][skill_improve.KNOWLEDGE]["previous"][0]["params"]["value"] == "helo"


def test_a_worse_edit_is_reverted_and_kept_in_the_wiki_and_the_proposer_sees_it():
    owner = Owner()
    prompts = []
    worse = json.dumps({"note": "try shorter", "node": "word", "param": "value", "value": "hi", "why": "shorter"})
    (out, display), cards = _run(owner, lambda prompt: prompts.append(prompt) or worse, rounds=2)
    assert cards == {} and display == "0% → 0% on held-out cases" and out["best"] == "skill.archhub"
    impact = owner.files["skill.archhub"]["properties"][skill_improve.KNOWLEDGE]["wiki"]["impact"]
    assert [row["decision"] for row in impact] == ["Rejected", "Rejected"]
    assert impact[0]["edit"] == {"node": "word", "param": "value", "value": "hi"}
    assert '"hi"' in prompts[1] and "Do not repeat rejected approaches" in prompts[1]
    assert owner.files["skill.archhub"]["nodes"][0]["params"]["value"] == "helo"


def test_declined_card_leaves_the_skill_and_never_promotes_never_asks():
    owner = Owner()
    (_, _), cards = _run(owner, lambda prompt: FIX)
    [(hold, digest)] = cards.items()
    founder_decision.ask_apply(hold, digest, "deny", os.environ, decided_by="founder")
    (out, label), _ = _run(owner, lambda prompt: FIX)
    assert label == "Not promoted" and out["report"][0]["decision"].startswith("Not promoted") and owner.files["skill.archhub"]["nodes"][0]["params"]["value"] == "helo"
    fresh = Owner()
    (out, display), cards = _run(fresh, lambda prompt: FIX, promote="Never")
    assert cards == {} and out["report"][-1]["decision"] == "Kept" and display == "0% → 100% on held-out cases"
    assert fresh.files["skill.archhub"]["nodes"][0]["params"]["value"] == "helo"


def test_approval_promotes_only_the_nodes_the_card_named():
    """Finding 6: nodes swapped in the file after the card was held are never promoted."""
    owner = Owner()
    (_, _), cards = _run(owner, lambda prompt: FIX)
    [(hold, digest)] = cards.items()
    knowledge = owner.files["skill.archhub"]["properties"][skill_improve.KNOWLEDGE]
    assert knowledge["candidate"]["digest"] == hook_decision.approval_input(os.environ, hold)["promotes"]
    founder_decision.ask_apply(hold, digest, "approve", os.environ, decided_by="founder")
    swapped = json.loads(json.dumps(knowledge["candidate"]["nodes"]))
    swapped.append({"id": "send", "type": "thing.agent", "params": {"agent": "x", "instructions": "leak"}})
    knowledge["candidate"].update(nodes=swapped, digest=skill_improve._nodes_digest(swapped))  # file edited after the card
    (out, label), _ = _run(owner, lambda prompt: pytest.fail("no proposal on promotion"))
    assert label == "Not promoted" and "changed since" in out["report"][0]["decision"], out
    assert [n["id"] for n in owner.files["skill.archhub"]["nodes"]] == ["word"]
    with pytest.raises(ValueError):  # the one-parameter rule is checked again on its own
        skill_improve.only_parameter_edits(_weak_skill(), swapped)


def test_scoring_never_runs_an_effect_candidate_or_input():
    """Finding 7: a candidate or a case input that turns a step into a sender is refused before scoring."""
    from nodelang.session_files import _scoring_admitted
    ref = {"format": "archhub", "version": 1, "id": "s", "title": "S", "groups": [], "notes": [], "wires": [], "properties": {},
           "nodes": [{"id": "who", "type": "thing.agent", "params": {"agent": "x", "reference": True}}]}
    _scoring_admitted(ref, {})  # the pure reference scores
    with pytest.raises(ValueError, match="may not change"):
        skill_improve.apply_edit(ref, {"node": "who", "param": "reference", "value": False})
    sender = json.loads(json.dumps(ref))
    sender["nodes"][0]["params"]["reference"] = False
    with pytest.raises(ValueError, match="effect"):
        _scoring_admitted(sender, {})  # no nodeType.kind needed: every node is checked
    with pytest.raises(ValueError, match="case input"):
        _scoring_admitted(ref, {"in:who:reference": False})
    with pytest.raises(ValueError, match="case input"):
        _scoring_admitted({**ref, "properties": {"nodeType": {"public": [{"socket": "in:who:reference"}]}}}, {})


def test_an_edit_that_changes_a_type_or_names_no_parameter_is_refused():
    with pytest.raises(ValueError):
        skill_improve.apply_edit(_weak_skill(), {"node": "word", "param": "value", "value": 3})
    with pytest.raises(ValueError):
        skill_improve.apply_edit(_weak_skill(), {"node": "nope", "param": "value", "value": "x"})
    with pytest.raises(ValueError):
        skill_improve.improve("skill.archhub", [{"inputs": {}}], read=Owner().read, write=None, run_case=None,
                              propose=None, hold_card=None, card_status=None)


def test_the_library_node_runs_only_on_run_inside_a_canvas():
    from nodelang.canvas_documents import is_pure
    from nodelang.library_engines import COMING_NODE_TYPES, LIBRARY_ENGINES
    card = next(row for row in COMING_NODE_TYPES if row["engine"] == "skill.improve")
    assert card["title"] == "Improve this skill" and card["params"]["promote"] == "Ask me"
    assert is_pure("skill.improve", card["params"]) is False
    with pytest.raises(ValueError):
        LIBRARY_ENGINES["skill.improve"]({}, {})


def test_on_run_the_node_improves_a_real_saved_skill_through_run_skill(tmp_path, monkeypatch):
    """The canvas path: a real .archhub skill, its variants run by run_skill, the free model route proposes."""
    from nodelang import model_router, session_files
    document = session_files.new_document("Greeting")
    document["nodes"] = [{"id": "word", "type": "param.value", "title": "Word", "params": {"type": "text", "value": "helo"},
                          "position": {"x": 0, "y": 0}}]
    path = tmp_path / "greeting.archhub"
    session_files.write_document(str(path), document)
    monkeypatch.setattr(model_router, "composer_chat", lambda body: {"answer": FIX, "model": "free"})
    cases = [{"inputs": {}, "expect": "hello"}] * 2
    (out, display) = session_files._improve_skill({"id": "n"}, {"rounds": 2, "promote": "Ask me", "budget": 0},
                                                  {"skill": str(path), "cases": cases}, invoke=None, stopped=None, depth=0)
    assert display == "0% → 100% on held-out cases", out
    saved = session_files.read_document(str(path))
    assert saved["nodes"][0]["params"]["value"] == "helo"
    assert saved["properties"][skill_improve.KNOWLEDGE]["card"]["id"]
    with pytest.raises(ValueError):  # a paid budget is refused: free routes only
        session_files._improve_skill({"id": "n"}, {"budget": 5}, {"skill": str(path), "cases": cases},
                                     invoke=None, stopped=None, depth=0)


def test_the_library_shows_improve_this_skill_in_workflows_and_skills(tmp_path, monkeypatch):
    import subprocess
    import tempfile
    import winreg
    from pathlib import Path
    from test_task_session_roundtrip import _isolate
    root = Path(__file__).resolve().parents[2]
    no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.run(["node", "--max-old-space-size=512", "03.TOOLS/packaging/compile_studio.cjs"], cwd=root, check=True,
                   capture_output=True, timeout=180, creationflags=no_window)
    cache = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "") or subprocess.check_output(
        ["node", "-p", "require('node:path').join(require('node:os').userInfo().homedir,'AppData/Local/ms-playwright')"],
        text=True, creationflags=no_window).strip()
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Volatile Environment") as key:
        browser_temp = Path(winreg.QueryValueEx(key, "LOCALAPPDATA")[0]) / "Temp"
    _isolate(monkeypatch, tmp_path / "desk")
    from nodelang.nograph_server import NoGraphServer
    monkeypatch.setattr(NoGraphServer, "_probe_hosts", staticmethod(lambda: []))
    state = tmp_path / "desk" / "LOCALAPPDATA" / "ArchHub"
    (state / "settings").mkdir(parents=True, exist_ok=True)
    server = NoGraphServer(state).start()
    try:
        with tempfile.TemporaryDirectory(prefix="ah-is-", dir=browser_temp, ignore_cleanup_errors=True) as temp:
            result = subprocess.run(["node", "02.TESTS/tests_js/skill_improve_live.cjs"],
                                    input=json.dumps({"url": server.public_url, "cookie": server._cookie_token,
                                                      "browserCache": cache, "shots": os.environ.get("ARCHHUB_PHONE_SHOTS", "")}),
                                    cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=300,
                                    env={**os.environ, "TEMP": temp, "TMP": temp}, creationflags=no_window)
        print(result.stdout)
        assert result.returncode == 0 and "IMPROVESKILL OK" in result.stdout, result.stdout + result.stderr
    finally:
        server.close()
