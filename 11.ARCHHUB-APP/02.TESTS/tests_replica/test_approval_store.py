"""The approval file under a reader: a waiting agent and the Studio read it while Approve or Deny replaces it.

On Windows a plain read that overlaps os.replace makes the replace fail (WinError 5), and a read that fails was
taken for an empty file. Found on the chat release: "The approval could not be saved", a row stuck in `releasing`,
and a waiter that could deny a live request. Every case here holds a real reader open at the exact step.
"""
import json
import io
import os
import sqlite3
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.mark.parametrize("tool, expected", [("Read", 0), ("Write", 2)])
def test_hook_database_failure_blocks_effects(monkeypatch, capsys, tool, expected):
    from nodelang import hook_decision

    def locked(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    payload = {"tool_name": tool, "tool_input": {"file_path": "example.txt"}}
    monkeypatch.setattr(hook_decision.sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(payload).encode())))
    monkeypatch.setattr(hook_decision, "decide", locked)
    assert hook_decision.main(["--vendor", "codex"]) == expected
    result = json.loads(capsys.readouterr().out)
    if expected:
        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"
    else:
        assert result == {}


@pytest.fixture(autouse=True)
def profile(tmp_path, monkeypatch):
    for name in ('LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'HOME', 'TEMP', 'TMP'):
        monkeypatch.setenv(name, str(tmp_path / name))
        (tmp_path / name).mkdir()
    monkeypatch.delenv('ARCHHUB_TEST_STATE_DIR', raising=False)


def _card(title='Write sheets.txt'):
    """One pending permit card, made the way a waiting agent makes it."""
    from nodelang import hook_decision
    event = {'tool': title, 'input': {'connector': 'Codex', 'input': {'path': 'sheets.txt'}}, 'vendor': 'Codex', 'session': 's1'}
    digest = hook_decision._call_digest(event, 'write', 'agent')
    hold = hook_decision._remember(event, 'write', 'agent', digest, 'Codex: ' + title, os.environ)
    assert hold
    return hold, digest


@pytest.mark.parametrize("tool, field", [("Write", "file_path"), ("Bash", "command")])
@pytest.mark.parametrize("name", ["ask-approvals.json", "ask-approvals.lock", "permissions.json"])
def test_agents_cannot_modify_approval_files(tool, field, name):
    from nodelang import hook_decision

    path = hook_decision._ask_path(os.environ).with_name(name)
    value = str(path) if field == "file_path" else f'echo changed > "{path}"'
    decision = hook_decision.decide({"tool_name": tool, "tool_input": {field: value}}, "codex")
    assert decision["verdict"] == "refuse"
    assert "approval-store-write" in decision["rules"]


@pytest.mark.parametrize("key", ["host_" "effects", "tool_" "policies"])
@pytest.mark.parametrize("tool, field", [("Write", "content"), ("Edit", "new_string"), ("Bash", "command")])
def test_agents_cannot_write_tool_modes_or_host_switches(tool, field, key):
    """Broker review 2026-12-01: only his Settings owner writes the program switches and the legacy tool modes."""
    from nodelang import hook_decision
    from nodelang.user_paths import state_directory

    path = state_directory() / ("settings" + ".json")
    body = json.dumps({key: {"revit": True, "revit_execute_csharp": "allow"}})
    data = {"file_path": str(path), field: body} if field != "command" else {
        "command": "python -c \"import json,pathlib; pathlib.Path(r'%s').write_text('%s')\"" % (path, body)}
    decision = hook_decision.decide({"tool_name": tool, "tool_input": data}, "codex")
    assert decision["verdict"] == "refuse" and "approval-store-write" in decision["rules"], decision


@pytest.mark.parametrize("action", ["set" "HostEffect", "set" "Permissions"])
def test_agents_cannot_call_the_settings_actions_that_set_them(action):
    from nodelang import hook_decision
    command = ("curl -X POST http://127.0.0.1:8765/api/universal/settings" "-action -d "
               "'{\"function\":\"%s\",\"args\":[\"revit\",true]}'" % action)
    decision = hook_decision.decide({"tool_name": "Bash", "tool_input": {"command": command}}, "codex")
    assert decision["verdict"] == "refuse" and "approval-store-write" in decision["rules"], decision


def test_the_hook_refuses_a_host_write_whose_program_is_switched_off_even_when_allowed():
    from nodelang import hook_decision
    from nodelang.user_paths import state_directory

    path = state_directory() / ("settings" + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    hook_decision.write_permissions({"tools": {"revit": "Allowed", "revit_execute_csharp": "Allowed"}}, writer=hook_decision.SETTINGS_WRITER)
    call = {"tool_name": "mcp__archhub__revit_execute_csharp", "tool_input": {"code": "return 1;"}}
    path.write_text(json.dumps({"host_" "effects": {"revit": False}}), encoding="utf-8")
    assert hook_decision.mode_verdict(hook_decision.normalize(call, "claude"), "write",
                                      hook_decision.read_permissions(), os.environ) == ("refuse", "host-off")
    path.write_text(json.dumps({}), encoding="utf-8")  # unset: his Allowed fills in
    assert hook_decision.mode_verdict(hook_decision.normalize(call, "claude"), "write",
                                      hook_decision.read_permissions(), os.environ) is None


def _rows():
    from nodelang import hook_decision
    return json.loads(hook_decision._ask_path(os.environ).read_text(encoding='utf-8'))['holds']


def test_scoped_mode_prefers_session_then_project_unless_everywhere_locked():
    from nodelang import hook_decision

    modes = ("Ask me", "Run, ask for risky", "Plan only")
    assert hook_decision.resolve_run_mode(modes[0], False, modes[1], modes[2]) == (modes[2], "Session")
    assert hook_decision.resolve_run_mode(modes[0], False, modes[1]) == (modes[1], "Project")
    assert hook_decision.resolve_run_mode(modes[0], True, modes[1], modes[2]) == (modes[0], "Everywhere")


def test_member_receives_office_approval_lock_and_mode():
    from nodelang import hook_decision, settings_owner
    from nodelang.nograph_server import JsonFile

    settings = JsonFile(hook_decision._settings_dir(os.environ) / "settings.json", {})
    lock = hook_decision.RUN_MODE_LOCK_KEY
    mode = hook_decision.RUN_MODE_KEY
    settings_owner.apply_office_policy(
        {"company_id": "office", "locked": False, "values": {lock: True, mode: "Ask me"}},
        "member", settings,
    )
    assert hook_decision.everywhere_run_mode(settings.path.parent) == ("Ask me", True)
    settings_owner.apply_office_policy(
        {"company_id": "office", "locked": False, "values": {lock: False}}, "member", settings,
    )
    assert hook_decision.everywhere_run_mode(settings.path.parent) == ("Ask me", False)


def test_plan_only_and_risky_modes_apply_to_effects():
    from nodelang import hook_decision

    event = {"tool": "Bash", "input": {}, "cwd": "", "session": ""}
    permissions = hook_decision.read_permissions(os.environ)
    permissions["tools"] = {"bash": "Allowed"}
    assert hook_decision.mode_verdict(event, "write", permissions, os.environ, {"mode": "Plan only"}) == (
        "refuse", "plan-only")
    permissions["tools"] = {}
    assert hook_decision.mode_verdict(event, "delete", permissions, os.environ,
                                     {"mode": "Run, ask for risky"}) == ("ask", "risky-action")


@pytest.mark.parametrize("host", ["revit", "autocad", "max"])
def test_host_write_always_asks_even_with_host_effects_enabled(host):
    from nodelang import hook_decision

    settings = hook_decision.state_directory(os.environ) / "settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"host_effects": {host: True}}), encoding="utf-8")
    event = {"tool": "host.exec", "input": {"host": host}, "cwd": "", "session": ""}
    permissions = hook_decision.read_permissions(os.environ)
    for tools in ({}, {"host.exec": "Ask"}, {host: "Off", "host.exec": "Allowed"}):
        permissions["tools"] = tools
        verdict = hook_decision.mode_verdict(event, "write", permissions, os.environ, {"mode": "Run without asking"})
        assert verdict in (("ask", "host-effect-approval"), ("ask", "tool-ask"), ("refuse", "tool-off")), (tools, verdict)
    # Founder 2026-12-01: his own Allowed for the tool or for the program is his decision: no card.
    for tools in ({"host.exec": "Allowed"}, {host: "Allowed"}):
        permissions["tools"] = tools
        assert hook_decision.mode_verdict(event, "write", permissions, os.environ, {"mode": "Run without asking"}) is None


@pytest.mark.parametrize("project, session_mode, writes", [
    ("A", "", True), ("B", "", False), ("A", "Ask me", False),
])
def test_canvas_write_uses_project_mode_and_session_override(project, session_mode, writes):
    from nodelang import hook_decision, session_files

    config = hook_decision._settings_dir(os.environ)
    config.mkdir(parents=True, exist_ok=True)
    key = hook_decision.RUN_MODE_ROW
    (config / "workspaces.json").write_text(json.dumps({"roots": [
        {"id": "A", "settings": {key: "Run without asking"}},
        {"id": "B", "settings": {key: "Ask me"}},
    ]}), encoding="utf-8")
    document = session_files.new_document("Scoped approval test")
    document["properties"] = {"project": project, "settings": {key: session_mode}}
    path = Path(os.environ["TEMP"]) / "result.txt"
    node = {"id": "write", "type": "thing.file.write", "title": "Write proof"}
    params = {"path": str(path), "content": "proof"}
    result, _ = session_files._dispatch_node(document, node, node["type"], params, {},
                                             invoke=None, stopped=None, depth=0)
    assert path.is_file() is writes
    if writes:
        assert path.read_text(encoding="utf-8") == "proof"
        assert "approvalId" not in result
    else:
        assert result["approvalId"]


def test_old_permit_cannot_be_consumed(monkeypatch):
    from nodelang import hook_decision

    hold, digest = _card()
    hook_decision.ask_apply(hold, digest, "approve")
    then = hook_decision.time.time()
    limit = hook_decision.APPROVAL_NODE["params"]["expire_seconds"]
    monkeypatch.setattr(hook_decision.time, "time", lambda: then + limit + 1)
    assert not hook_decision._take_permit(digest, os.environ, _rows()[hold]['asker'])


def test_stale_releasing_approval_has_unknown_outcome():
    from nodelang import hook_decision

    hold, _ = _card()
    now = time.time()
    limit = hook_decision.APPROVAL_NODE["params"]["expire_seconds"]

    def mark_releasing(path):
        store = hook_decision._read_holds(path)
        store["holds"][hold].update(status="releasing", releasing_at=now)
        hook_decision._write_holds(path, store)

    hook_decision._with_ask_file(os.environ, mark_releasing)
    assert hook_decision.settle_approvals(os.environ, now=now) == []
    assert hook_decision.settle_approvals(os.environ, now=now + limit) == [hold]
    row = _rows()[hold]
    assert row["status"] == "failed"
    assert "outcome unknown" in row["error"].lower()


@pytest.mark.real_scanner
def test_hook_scanner_reads_release_metadata_without_version_process(monkeypatch, tmp_path):
    from nodelang import hook_decision

    exe = tmp_path / "betterleaks.exe"
    (tmp_path / "manifest.json").write_text('{"version":"1.9.0"}', encoding="utf-8")
    monkeypatch.setattr(hook_decision, "betterleaks_path", lambda env: exe)
    commands = []

    def run(args, **kwargs):
        commands.append(args[1])
        if args[1] == "stdin":
            Path(args[args.index("-r") + 1]).write_text("[]", encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout=b"1.9.0")

    monkeypatch.setattr(hook_decision.subprocess, "run", run)
    assert hook_decision.scan_secrets("example", os.environ) == ("ok", [], "1.9.0")
    assert commands == ["stdin"]


def test_interrupted_trace_write_keeps_previous_record(monkeypatch):
    from nodelang import hook_decision

    event = {"session": "trace", "tool": "Read", "input": {}, "cwd": ""}
    facts = {"private": False, "untrusted": False}
    assert hook_decision.trace_rules(event, "read", facts, os.environ)[2] == "ok"
    path = hook_decision._trace_path("trace", os.environ)
    before = path.read_bytes()

    def interrupted(*args):
        raise OSError("interrupted replacement")

    monkeypatch.setattr(hook_decision.os, "replace", interrupted)
    assert hook_decision.trace_rules(event, "read", facts, os.environ)[2] == "unwritable: OSError"
    assert path.read_bytes() == before


def test_approval_mutex_ignores_legacy_lock_file():
    from nodelang import hook_decision

    lock = hook_decision._ask_path(os.environ).with_suffix(".lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.touch()
    assert hook_decision._with_ask_file(os.environ, lambda path: path) == lock.with_suffix(".json")


def _hold_reader_open(seconds):
    """A reader without share-delete, as Path.read_text is while it reads; closed by a timer."""
    from nodelang import hook_decision
    reader = open(hook_decision._ask_path(os.environ), 'rb')
    threading.Timer(seconds, reader.close).start()
    return reader


@pytest.mark.parametrize('decision, status', [('approve', 'approved'), ('deny', 'declined')])
def test_a_decision_made_while_the_file_is_being_read_is_saved_once(decision, status):
    from nodelang import hook_decision
    hold, digest = _card()
    _hold_reader_open(0.4)
    assert hook_decision.ask_apply(hold, digest, decision)['status'] == status
    assert _rows()[hold]['status'] == status
    assert hook_decision._take_permit(digest, os.environ, _rows()[hold]['asker']) is (decision == 'approve')   # exactly one grant, or none
    assert hook_decision._take_permit(digest, os.environ, _rows()[hold]['asker']) is False


def test_an_approval_that_cannot_be_saved_stays_pending_and_the_click_can_be_repeated(monkeypatch):
    from nodelang import hook_decision
    hold, digest = _card()
    monkeypatch.setattr(hook_decision, '_STORE_TRIES', 2)
    reader = open(hook_decision._ask_path(os.environ), 'rb')                 # held for the whole first click
    try:
        with pytest.raises(ValueError, match='could not be saved'):
            hook_decision.ask_apply(hold, digest, 'approve')
    finally:
        reader.close()
    assert _rows()[hold]['status'] == 'pending'                          # not `releasing`, not closed
    assert hook_decision._take_permit(digest, os.environ, _rows()[hold]['asker']) is False       # nothing was granted by the failed click
    assert hook_decision.ask_apply(hold, digest, 'approve')['status'] == 'approved'
    assert hook_decision._take_permit(digest, os.environ, _rows()[hold]['asker']) is True


def test_an_action_that_ran_is_recorded_once_even_when_the_file_is_being_read_at_the_finish(monkeypatch):
    from nodelang import hook_decision
    hold, digest = _card()
    path = hook_decision._ask_path(os.environ)
    data = json.loads(path.read_text(encoding='utf-8'))
    data['holds'][hold]['replay'] = {'kind': 'connector', 'tool': 'x', 'arguments': {}}   # an Approve that runs something
    path.write_text(json.dumps(data), encoding='utf-8')
    ran = []

    def release(replay):
        ran.append(replay['kind'])
        _hold_reader_open(0.4)                                           # a reader arrives between the action and the finish
        return {'ok': True}
    monkeypatch.setattr(hook_decision, '_release_ask', release)
    assert hook_decision.ask_apply(hold, digest, 'approve')['status'] == 'approved'
    assert ran == ['connector'] and _rows()[hold]['status'] == 'approved'
    assert hook_decision.ask_apply(hold, digest, 'approve')['status'] == 'approved' and ran == ['connector']   # never replayed


def test_a_read_that_fails_for_a_moment_is_read_again_and_never_taken_for_an_empty_file(monkeypatch):
    from nodelang import hook_decision
    hold, _digest = _card()
    path, real, failures = hook_decision._ask_path(os.environ), Path.read_text, [3]

    def busy(self, *args, **kwargs):
        if self == path and failures[0]:
            failures[0] -= 1
            raise PermissionError(13, 'Access is denied')
        return real(self, *args, **kwargs)
    monkeypatch.setattr(Path, 'read_text', busy)
    assert hold in hook_decision._read_holds(path)['holds']              # read again, the row is there
    assert hook_decision.approval_status(os.environ, hold) == 'pending'
    failures[0] = 10 ** 6                                                # it never becomes readable
    monkeypatch.setattr(hook_decision, '_STORE_TRIES', 3)
    with pytest.raises(OSError):                                         # unknown, said as unknown: not {"holds": {}}
        hook_decision._read_holds(path)
    with pytest.raises(OSError):
        hook_decision.approval_status(os.environ, hold)
    assert hook_decision.ask_reviews() == []                             # the list (display only) shows nothing rather than fail


def test_a_file_that_does_not_exist_is_an_empty_store():
    from nodelang import hook_decision
    assert hook_decision._read_holds(hook_decision._ask_path(os.environ)) == {'revision': 0, 'holds': {}}


def test_two_writers_wait_for_each_other_instead_of_failing_at_once():
    from app.credential_lock import exclusive
    from nodelang import hook_decision
    hold, digest = _card()
    ready = threading.Event()
    release = threading.Event()

    def hold_mutex():
        with exclusive(hook_decision._ask_path(os.environ)):
            ready.set()
            release.wait(3)

    writer = threading.Thread(target=hold_mutex)
    writer.start()
    try:
        assert ready.wait(2)
        threading.Timer(0.3, release.set).start()
        began = time.monotonic()
        assert hook_decision.ask_apply(hold, digest, 'deny')['status'] == 'declined'
        assert time.monotonic() - began >= 0.25
    finally:
        release.set()
        writer.join()


# ---- F1/A14: his own agents' routine work never makes a card; listing cards never runs git ----------------------

OWN_REPO = "https://github.com/Fargaly/ArchHub.git"


def _own_repo(monkeypatch, url=OWN_REPO, login="Fargaly"):
    from nodelang import hook_decision
    monkeypatch.setattr(hook_decision, "_git", lambda folder, *args: url if "get-url" in args else "")
    monkeypatch.setattr(hook_decision, "_github_login", lambda: login)
    monkeypatch.setattr(hook_decision, "_repo_visibility", lambda owner, repo: "PUBLIC")
    hook_decision._private_pushes.cache_clear()


def _bash(command, cwd):
    from nodelang import hook_decision
    return hook_decision.decide({"tool_name": "Bash", "cwd": cwd, "tool_input": {"command": command}}, "claude-code")


def test_routine_agent_work_in_his_workspace_never_makes_a_card(monkeypatch, tmp_path):
    """Behaviour with the routine exemptions switched on (they ship off in train 1, 5ff0783b; see the OFF case below)."""
    from nodelang import hook_decision
    monkeypatch.setattr(hook_decision, "ROUTINE_EXEMPTIONS", True)
    _own_repo(monkeypatch)
    for command in ("git push origin HEAD:main", "git fetch -q origin && git rebase origin/main && git push -q origin HEAD:main",
                    "cd /c/x/.claude/worktrees/gone && git push origin HEAD:main 2>&1 | tail -3",
                    "git commit -q -F msg.txt", "git tag v1.2.3"):
        decision = _bash(command, str(tmp_path))
        assert decision.get("hold") is None and "review-before-sharing" not in decision["rules"], (command, decision)
    note = hook_decision.decide({"tool_name": "Write", "cwd": str(tmp_path),
                                 "tool_input": {"file_path": str(tmp_path / "notes.md"), "content": "x"}}, "codex")
    assert note.get("hold") is None, note
    to_him = hook_decision.decide({"tool_name": "SendUserFile", "tool_input": {"files": ["a.png"], "caption": "x"}}, "claude-code")
    assert to_him.get("hold") is None, to_him
    assert [c for c in hook_decision.ask_reviews() if c["status"] == "pending"] == []


@pytest.mark.parametrize("exemptions", [False, True])
def test_a_workflow_run_asks_with_the_routine_exemptions_off_or_on(monkeypatch, tmp_path, exemptions):
    """gh workflow run is a deploy (_deploy_leaf): it asks in both switch states, as it does on main b8bb14bb; the
    routine exemptions ship off in train 1 (5ff0783b)."""
    from nodelang import hook_decision
    assert hook_decision.ROUTINE_EXEMPTIONS is False
    monkeypatch.setattr(hook_decision, "ROUTINE_EXEMPTIONS", exemptions)
    _own_repo(monkeypatch)
    decision = _bash("gh workflow run build.yml --ref main", str(tmp_path))
    assert decision["verdict"] == "ask" and decision.get("hold"), decision


def test_a_push_to_someone_elses_public_repo_still_asks(monkeypatch, tmp_path):
    _own_repo(monkeypatch, url="https://github.com/someone/else.git")
    decision = _bash("git push origin main", str(tmp_path))
    assert decision["rules"] == ["review-before-sharing"] and decision["hold"], decision


def test_listing_cards_never_starts_a_process(monkeypatch):
    import subprocess
    from nodelang import hook_decision
    calls, real = [], subprocess.run
    held = {"revision": 1, "holds": {}}
    for number in range(25):  # cards held before payloads were stored: the list used to work them out with git
        identity = "app:ask:old%02d" % number
        held["holds"][identity] = {"id": identity, "input_digest": "d%02d" % number, "status": "pending", "at": number,
                                   "title": "Post", "who": "Claude", "summary": "s", "payload": None,
                                   "replay": {"kind": "permit", "tool": "Bash",
                                              "arguments": {"command": "cd /c/repo && git push origin HEAD:main"}}}
    path = hook_decision._ask_path(os.environ)
    path.parent.mkdir(parents=True, exist_ok=True)
    hook_decision._write_holds(path, held)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: calls.append(a) or real(*a, **k))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: calls.append(a) or (_ for _ in ()).throw(AssertionError("Popen")))
    cards = hook_decision.ask_reviews()
    assert len(cards) == 25 and all(card["payload"]["run"] and card["payload"]["to"] == "origin, branch main" for card in cards)
    assert calls == []


def test_cards_from_the_old_classification_close_as_allowed_on_the_next_decision(monkeypatch, tmp_path):
    from nodelang import hook_decision
    _own_repo(monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    event = {"tool": "Bash", "input": {"command": "git push origin HEAD:main"}, "vendor": "codex", "session": "s", "cwd": str(repo)}
    digest = hook_decision._call_digest(event, "publish", "review-before-sharing")
    old = hook_decision._remember(event, "publish", "review-before-sharing", digest, "old card", os.environ)
    other = {**event, "input": {"command": "git push origin main"}, "cwd": str(tmp_path / "unknown")}
    monkeypatch.setattr(hook_decision, "_git", lambda folder, *args: (OWN_REPO if folder == str(repo) else
                                                                      "https://github.com/someone/else.git") if "get-url" in args else "")
    kept = hook_decision._remember(other, "publish", "review-before-sharing",
                                   hook_decision._call_digest(other, "publish", "review-before-sharing"), "foreign push", os.environ)
    hook_decision._private_pushes.cache_clear()
    hook_decision.decide({"tool_name": "Read", "tool_input": {"file_path": "x"}}, "codex")
    assert {card["id"]: card["status"] for card in hook_decision.ask_reviews()} == {old: "approved", kept: "pending"}
    assert hook_decision.approval_record(os.environ, old)["decided"]["who"] == "routine work never asks"


def test_a_project_approved_up_front_shows_no_card_except_a_host_model_write(tmp_path):
    """Founder 2026-12-01: "assign a project so the approvals inside it count as agreed". Marked from Home or Settings
    (one settings action), an agent working in that project's folder gets no card; Revit and the like still ask.
    Broker review 2026-12-01: approving up front covers routine and host work only, so a post to other people still asks."""
    from nodelang import hook_decision
    from nodelang.nograph_server import JsonFile
    from nodelang.settings_owner import PreferenceScope, approvals_action
    folder, other = tmp_path / "door-tower", tmp_path / "elsewhere"
    folder.mkdir(), other.mkdir()
    config = hook_decision._settings_dir(os.environ)
    workspaces = JsonFile(config / "workspaces.json", {"roots": []})
    workspaces.write({"roots": [{"root_id": "workspace:door", "label": "Door Tower", "path": str(folder)}]})
    settings = JsonFile(config / "settings.json", {})
    owner = PreferenceScope(settings, workspaces)
    post = {"channel": "general", "text": "Issue sheet is out."}

    def send(where):
        return hook_decision.decide({"tool_name": "mcp__slack__post_message", "cwd": str(where), "tool_input": post}, "codex")

    def remove(where):  # routine work in the project folder: a delete, which "Run, ask for risky" holds
        return hook_decision.decide({"tool_name": "mcp__fs__delete_file", "cwd": str(where),
                                     "tool_input": {"path": str(where / "old-sheet.txt")}}, "codex")

    assert send(folder)["hold"]  # before: a post to other people waits for Approve
    before = remove(folder)
    shown = approvals_action(owner, "setProjectApproved", ["workspace:door", True])
    assert shown["projects"] == [{"id": "workspace:door", "name": "Door Tower", "approved": True}]
    assert APPROVED_ROW(workspaces) == hook_decision.APPROVED_UP_FRONT
    after = remove(folder)
    assert after.get("hold") is None and after["verdict"] in ("allow", "organize"), (before, after)
    assert send(folder)["hold"]  # other people are never approved up front
    assert send(other)["hold"]  # another project is unchanged
    revit = hook_decision.decide({"tool_name": "mcp__archhub_agent_coordination__revit_execute_csharp", "cwd": str(folder),
                                  "tool_input": {"code": "Doc.Delete(id);"}}, "codex")
    assert revit["rules"] == ["host-effect-approval"] and revit["hold"], revit
    assert approvals_action(owner, "setProjectApproved", ["workspace:door", False])["projects"][0]["approved"] is False
    assert send(folder)["hold"]


def APPROVED_ROW(workspaces):
    from nodelang import hook_decision
    return (workspaces.read()["roots"][0].get("settings") or {}).get(hook_decision.RUN_MODE_ROW)


def test_a_card_says_who_asks_what_it_does_and_where_in_plain_words(tmp_path):
    from nodelang import hook_decision
    row = {"id": "app:ask:x", "input_digest": "x", "status": "pending", "title": "Post",
           "who": "Claude Code / 00.ARCHUB / session-693cb81cd9e6", "taskTitle": "Door schedule release",
           "replay": {"kind": "permit", "tool": "Bash", "arguments": {
               "command": "cd /c/Users/me/00.ARCHUB/10.PRODUCT/11.ARCHHUB-APP/.claude/worktrees/x && git push origin HEAD:main"}}}
    card = hook_decision._ask_card(row)
    assert card["who"] == "Claude Code / 00.ARCHUB" and card["session"] == "Door schedule release"
    assert card["where"] == "11.ARCHHUB-APP" and card["payload"]["what"] == "Push to origin main"
    assert hook_decision._ask_card({**row, "scope": {"projectName": "Door Tower"}})["where"] == "Door Tower"


# ---- a permit is bound to its card: the asker, the input and the scope it was approved for (security review) ----
_PUSH = {'command': 'git push -q origin HEAD:main'}


def _ask_push(session, tmp_path):
    from nodelang import hook_decision
    return hook_decision.decide({'tool_name': 'Bash', 'tool_input': dict(_PUSH), 'session_id': session,
                                 'cwd': str(tmp_path)}, 'claude-code')


def _approve(hold):
    from nodelang import hook_decision
    assert hook_decision.ask_apply(hold, _rows()[hold]['input_digest'], 'approve')['status'] == 'approved'


def test_another_askers_identical_command_is_not_released_by_this_cards_approval(tmp_path):
    from nodelang import hook_decision
    # Two agents that report no session of their own send the identical command: the digest alone cannot tell them
    # apart, so a permit is never shared on it.
    first = _ask_push('', tmp_path)
    assert first['verdict'] == 'ask', first
    _approve(first['hold'])
    other = _ask_push('', tmp_path)
    assert other['verdict'] == 'ask', other
    # A named session's card is never taken by another session, even when the digest is handed over.
    mine = _ask_push('session-a', tmp_path)
    _approve(mine['hold'])
    digest = _rows()[mine['hold']]['input_digest']
    stranger = hook_decision._asker({'vendor': 'claude-code', 'session': 'session-b'})
    assert hook_decision._take_permit(digest, os.environ, stranger) is False
    assert hook_decision._take_permit(digest, os.environ, stranger, card=mine['hold']) is False
    assert _rows()[mine['hold']]['permit_open'] is True                  # still there for its own asker


def test_the_same_askers_retry_is_released_once(tmp_path):
    first = _ask_push('session-a', tmp_path)
    assert first['verdict'] == 'ask', first
    _approve(first['hold'])
    assert _ask_push('session-a', tmp_path)['verdict'] in ('allow', 'organize')   # the approved call runs
    assert _ask_push('session-a', tmp_path)['verdict'] == 'ask'          # once


def test_twenty_parallel_takes_yield_exactly_one(tmp_path):
    from nodelang import hook_decision
    first = _ask_push('session-a', tmp_path)
    _approve(first['hold'])
    row = _rows()[first['hold']]
    start, results = threading.Barrier(20), []

    def take():
        start.wait()
        results.append(hook_decision._take_permit(row['input_digest'], os.environ, row.get('asker')))

    workers = [threading.Thread(target=take) for _ in range(20)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(30)
    assert sorted(results) == [False] * 19 + [True]


def test_a_withdrawn_card_releases_nothing(tmp_path):
    from nodelang import hook_decision
    first = _ask_push('session-a', tmp_path)
    row = _rows()[first['hold']]
    hook_decision.withdraw_approval(os.environ, first['hold'], 'Claude')
    with pytest.raises(ValueError, match='closed'):
        hook_decision.ask_apply(first['hold'], row['input_digest'], 'approve')
    assert hook_decision._take_permit(row['input_digest'], os.environ, row.get('asker')) is False
    assert _ask_push('session-a', tmp_path)['verdict'] == 'ask'
    assert _rows()[first['hold']]['status'] == 'withdrawn'
