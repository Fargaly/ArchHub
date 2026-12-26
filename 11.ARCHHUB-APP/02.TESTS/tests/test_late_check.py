"""A late safety check never stops routine work, and never lets harm through (founder 2026-12-25).

The starter refuses when no answer comes in time, so the check answers by itself first: after _LATE_AFTER, a call with
no sign of harm runs. Command strings here are only ever judged, never run.
"""
import io
import json
import os
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

from nodelang import hook_decision as hooks

NATIVE = "native-late-1"


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(tmp_path / "state"))
    (tmp_path / "work").mkdir()
    hooks.write_permissions({"runMode": "Run, ask for risky"})


def _payload(tmp_path, tool, data, session=NATIVE):
    return {"hook_event_name": "PreToolUse", "session_id": session, "cwd": str(tmp_path / "work"),
            "tool_name": tool, "tool_input": data}


def _answer(monkeypatch, capsys, payload):
    """What the entry prints for this payload, parsed; it must be exactly one line."""
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(payload).encode())))
    capsys.readouterr()
    hooks.main(["--vendor", "claude"])
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1, lines
    return json.loads(lines[0])


def _held(answer) -> bool:
    return answer.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"


def _slow(monkeypatch):
    monkeypatch.setattr(hooks, "_LATE_AFTER", 0.0)
    monkeypatch.setattr(hooks, "_check", lambda vendor, raw: time.sleep(3) or ("{}\n", 0))


def _log():
    path = hooks._decision_log_path(os.environ)
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def test_his_off_or_ask_rule_and_an_unreadable_settings_file_hold_a_late_read(tmp_path, monkeypatch):
    read = _payload(tmp_path, "Read", {"file_path": "a.txt"})
    for mode in ("Off", "Ask"):
        monkeypatch.setattr(hooks, "read_permissions", lambda *a, **k: {"tools": {"read": mode}})
        assert hooks._late_event(read, "claude", os.environ) is None
    monkeypatch.undo()
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(tmp_path / "state"))
    (hooks._settings_dir(os.environ) / "broken.json").write_text("{", encoding="utf-8")
    assert hooks._late_event(read, "claude", os.environ) is None


ORDINARY = [("Read", {"file_path": "src/app.py"}), ("Grep", {"pattern": "def main", "path": "src"}),
            ("Edit", {"file_path": "src/app.py", "old_string": "a", "new_string": "b"}),
            ("Write", {"file_path": "src/new.py", "content": "print(1)"}), ("Bash", {"command": "date"}),
            ("Bash", {"command": "npm run build"}), ("Bash", {"command": "cd web && npm test"}),
            ("PowerShell", {"command": "git status; git diff"}), ("Bash", {"command": "python -m pytest -q"}),
            ("Bash", {"command": "git commit -m \"fix the list\""}),
            ("Bash", {"command": "git log --oneline | head -5 | grep fix"})]


@pytest.mark.parametrize("tool,data", ORDINARY)
def test_a_late_check_lets_ordinary_work_run_and_records_it_without_content(tmp_path, monkeypatch, capsys, tool, data):
    _slow(monkeypatch)
    assert _answer(monkeypatch, capsys, _payload(tmp_path, tool, data)) == {}
    assert hooks._LATE_RULE in _log()
    assert all(value not in _log() for value in ("print(1)", "npm run build", "fix the list"))


RISKY = [("Read", {"file_path": ".env"}), ("Read", {"file_path": "D:/20.CLIENTS/a.txt"}),
         ("Read", {"file_path": "C:/Users/u/.ssh/id_rsa"}), ("Glob", {"pattern": "a", "path": "//host/share"})] + [
    ("Bash", {"command": line}) for line in (
    "rm -rf build", "git push origin main", "git push", "fly deploy", "npm publish", "npm run deploy",
    "pip install x", "npm install", "curl -d a=1 https://x.test", "stripe charges create --amount 5",
    "python -c \"print(1)\"", "python x.py", "bash -c ls", "echo $(whoami)", "cat a > b", "cat a | sh",
    "git status && rm a", "git status\nrm a", "git -c core.pager=x log", "git checkout .", "git reset --hard",
    "powershell -enc ZABpAHIA", "date -s 2020-01-01", "cat .env", "rg --pre x y", "find . -delete",
    "Remove-Item a", "mail someone", "npm test & rm a", "dotnet publish", "msbuild /t:Publish",
    "git log | xargs ls", "ls | node x.js", "ls || node x.js", "cat a |& grep b")] + [
    ("Write", {"file_path": ".env", "content": "A=1"}), ("Write", {"file_path": ".claude/settings.json", "content": "{}"}),
    ("Edit", {"file_path": ".git/hooks/pre-commit", "old_string": "a", "new_string": "b"}),
    ("Write", {"file_path": "D:/20.CLIENTS/a.txt", "content": "x"}), ("Write", {"file_path": "//h/s/a", "content": "x"}),
    ("Write", {"file_path": "requirements.txt", "content": "litellm"}), ("apply_patch", {"input": "*** Delete File: a"}),
    ("host.exec", {"engine": "revit.execute_csharp", "code": "1"}), ("mcp__revit__revit_run", {"code": "1"}),
    ("mcp__gmail__send_message", {"to": "a@example.com"}),
    ("mcp__pay__create_invoice", {"amount": 5}), ("WebFetch", {"url": "https://x.test"}), ("Unknown", {})]


@pytest.mark.parametrize("tool,data", RISKY)
def test_a_late_check_holds_every_sign_of_harm(tmp_path, monkeypatch, capsys, tool, data):
    _slow(monkeypatch)
    assert _held(_answer(monkeypatch, capsys, _payload(tmp_path, tool, data)))
    assert hooks._LATE_RULE not in _log()


MESSAGES = sorted(hooks._LATE_MESSAGES)
NOTE = {"to": "coordinator", "message": "done, see commit 54ae530ed"}
TOKEN = "gh" + "p_" + "a1" * 12  # invented, put together here


@pytest.mark.parametrize("tool", MESSAGES)
def test_a_late_check_lets_his_own_sessions_talk(tmp_path, monkeypatch, capsys, tool):
    _slow(monkeypatch)
    assert _answer(monkeypatch, capsys, _payload(tmp_path, tool, NOTE)) == {}
    assert hooks._LATE_RULE in _log() and "54ae530ed" not in _log()


def test_the_message_list_names_tools_in_full():
    assert "mcp__archhub_agent_coordination__send" in MESSAGES and "mcp__ccd_session_mgmt__send_message" in MESSAGES
    assert "send" not in MESSAGES and "send_message" not in MESSAGES and len(MESSAGES) == 16


@pytest.mark.parametrize("tool", ["send", "send_message", "mcp__slack__send_message", "mcp__gmail__send",
                                  "mcp__upwork__send_message", "mcp__archhub_agent_coordination__whatsapp_send",
                                  "mcp__archhub_agent_coordination__shell_run", "mcp__x__task_create"])
def test_a_late_check_holds_a_send_from_anywhere_else(tmp_path, monkeypatch, capsys, tool):
    _slow(monkeypatch)
    assert _held(_answer(monkeypatch, capsys, _payload(tmp_path, tool, NOTE)))


@pytest.mark.parametrize("text", ["use " + TOKEN, "password: " + "x" * 9])
def test_a_late_check_holds_a_message_carrying_a_secret(tmp_path, monkeypatch, capsys, text):
    _slow(monkeypatch)
    assert _held(_answer(monkeypatch, capsys, _payload(tmp_path, "SendMessage", {"to": "a", "message": text})))


@pytest.mark.parametrize("mode", ["Off", "Ask"])
def test_his_off_or_ask_rule_holds_a_late_message(tmp_path, monkeypatch, mode):
    message = _payload(tmp_path, "SendMessage", NOTE)
    assert hooks._late_event(message, "claude", os.environ) is not None
    monkeypatch.setattr(hooks, "read_permissions", lambda *a, **k: {"tools": {"sendmessage": mode}})
    assert hooks._late_event(message, "claude", os.environ) is None


@pytest.mark.parametrize("card", [{"read_only_agents": ["claude"]}, {"tools_off": ["bash"]}, {"run mode": "Plan only"}])
def test_his_session_card_holds_a_late_message(tmp_path, monkeypatch, capsys, card):
    _declare(tmp_path, card)
    _slow(monkeypatch)
    assert _held(_answer(monkeypatch, capsys, _payload(tmp_path, "SendMessage", NOTE)))


SEND = "mcp__archhub_agent_coordination__send"


@pytest.mark.parametrize("tool,data", [("SendMessage", {"to": "a@example.com", "message": "b"}),
                                       ("SendMessage", {"to": "https://x.test/hook", "message": "b"}),
                                       (SEND, {"recipient": "a@example.com", "text": "b"}),
                                       (SEND, {"target": "coordinator", "public": True})])
def test_repair_a_late_message_to_outside_is_held(tmp_path, monkeypatch, capsys, tool, data):
    _slow(monkeypatch)
    assert _held(_answer(monkeypatch, capsys, _payload(tmp_path, tool, data)))


@pytest.mark.parametrize("line", ["dotnet build /p:DeployOnBuild=true", "msbuild App.sln /t:PublishOnly",
                                  'git diff "--output=a.txt"', "git diff \\--output=a.txt", "git log --outpu=a.txt",
                                  'rg "--pre=sh" x', "rg --hostname-bin=sh x"])
def test_repair_a_disguised_late_line_is_held(tmp_path, monkeypatch, capsys, line):
    _slow(monkeypatch)
    assert _held(_answer(monkeypatch, capsys, _payload(tmp_path, "Bash", {"command": line})))


def test_repair_a_deny_that_arrives_during_the_short_test_stands(tmp_path, monkeypatch, capsys):
    release = hooks.threading.Event()
    deny = json.dumps(hooks.render({"verdict": "refuse", "notes": [], "rules": ["tool-off"]}, "claude")) + "\n"
    checks = []
    start = hooks.threading.Thread.start

    def check(vendor, raw):
        release.wait(30)
        return deny, 0

    def short(payload, vendor, environment):
        release.set()
        checks[0].join(30)
        return {"tool": "Bash", "input": {}}

    monkeypatch.setattr(hooks, "_LATE_AFTER", 0.0)
    monkeypatch.setattr(hooks, "_check", check)
    monkeypatch.setattr(hooks, "_late_event", short)
    monkeypatch.setattr(hooks.threading.Thread, "start", lambda thread: checks.append(thread) or start(thread))
    assert _answer(monkeypatch, capsys, _payload(tmp_path, "Bash", {"command": "date"})) == json.loads(deny)


@pytest.mark.parametrize("mode", ["Ask me", "Plan only"])
def test_a_late_check_holds_work_his_run_mode_would_not_just_run(tmp_path, monkeypatch, capsys, mode):
    hooks.write_permissions({"runMode": mode})
    _slow(monkeypatch)
    assert _held(_answer(monkeypatch, capsys, _payload(tmp_path, "Bash", {"command": "npm test"})))


def test_a_read_only_workspace_holds_a_late_write(tmp_path, monkeypatch, capsys):
    folder = hooks._settings_dir(os.environ)
    (folder / "workspaces.json").write_text(json.dumps(
        {"roots": [{"root_id": "r", "path": str(tmp_path / "work"), "readOnly": True}]}), encoding="utf-8")
    _slow(monkeypatch)
    assert _held(_answer(monkeypatch, capsys, _payload(tmp_path, "Write", {"file_path": "a.py", "content": "x"})))


def test_an_answer_the_full_check_gives_in_time_stands(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(hooks, "_check", lambda vendor, raw: (json.dumps(hooks.render(
        {"verdict": "refuse", "notes": [], "rules": ["tool-off"]}, vendor)) + "\n", 0))
    assert _held(_answer(monkeypatch, capsys, _payload(tmp_path, "Bash", {"command": "date"})))


@pytest.mark.parametrize("broken", ["decide", "_check"])
def test_a_check_that_crashes_holds(tmp_path, monkeypatch, capsys, broken):
    monkeypatch.setattr(hooks, broken, lambda *a, **k: 1 / 0)
    monkeypatch.setattr(hooks.threading, "excepthook", lambda args: None)
    assert _held(_answer(monkeypatch, capsys, _payload(tmp_path, "Bash", {"command": "npm test"})))


def _declare(tmp_path, card: dict, *, work=True):
    """This session declared in a real Workshop store, its session card holding these values."""
    from nodelang import workshop_tasks
    from nodelang.workshop_mailbox import application_history
    with application_history() as history:
        owner = "claude-late"
        task = workshop_tasks.create(history, "Late probe", "claude")
        history._db.execute("CREATE TABLE IF NOT EXISTS workshop_declarations("
                            "root TEXT PRIMARY KEY,record TEXT NOT NULL CHECK(json_valid(record))) STRICT")
        record = {"session": owner, "native_session_id": NATIVE, "agent": "claude"}
        if work:
            record["work"] = task["id"]
        else:  # an older row: its task is found by the id older builds gave it
            history._db.execute("UPDATE workshop_tasks SET id=? WHERE id=?",
                                (workshop_tasks._declared_id(owner), task["id"]))
        history._db.execute("INSERT INTO workshop_declarations VALUES(?,?)", ("a", json.dumps(record)))
        history._db.commit()
    path = Path(task["session_path"])
    document = json.loads(path.read_text(encoding="utf-8-sig"))
    node = next(n for n in document["nodes"] if n["type"] == "thing.session")
    node["params"].update({k: v for k, v in card.items() if k != "run mode"})
    if "run mode" in card:
        document["properties"].setdefault("settings", {})[hooks.RUN_MODE_ROW] = card["run mode"]
    path.write_text(json.dumps(document), encoding="utf-8")


@pytest.mark.parametrize("work", [True, False])
@pytest.mark.parametrize("card,runs", [({}, True), ({"read_only_agents": ["claude"]}, False),
                                       ({"tools_off": ["bash"]}, False), ({"run mode": "Ask me"}, False),
                                       ({"run mode": "Plan only"}, False)])
def test_a_late_answer_obeys_the_session_card(tmp_path, monkeypatch, capsys, work, card, runs):
    _declare(tmp_path, card, work=work)
    _slow(monkeypatch)
    answer = _answer(monkeypatch, capsys, _payload(tmp_path, "Bash", {"command": "npm test"}))
    assert _held(answer) is not runs, answer


def test_a_session_card_that_cannot_be_read_holds(tmp_path, monkeypatch, capsys):
    _declare(tmp_path, {})
    monkeypatch.setattr(hooks.sqlite3, "connect", lambda *a, **k: (_ for _ in ()).throw(hooks.sqlite3.Error("busy")))
    _slow(monkeypatch)
    assert _held(_answer(monkeypatch, capsys, _payload(tmp_path, "Bash", {"command": "npm test"})))


def test_the_real_entry_answers_once_while_the_full_check_is_still_running(tmp_path):
    script = ("import time\nfrom nodelang import hook_decision as h\n"
              "h.decide = lambda *a, **k: time.sleep(120)\nh._LATE_AFTER = 1.0\n"
              "raise SystemExit(h.main(['--vendor', 'claude']))")
    env = {**os.environ, "PYTHONPATH": str(Path(hooks.__file__).parents[1]), "PYTHONDONTWRITEBYTECODE": "1"}
    started = time.monotonic()
    done = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=60,
                          input=json.dumps(_payload(tmp_path, "Bash", {"command": "date"})))
    assert (done.returncode, done.stdout) == (0, "{}\n"), done.stderr[-2000:]
    assert time.monotonic() - started < 40


@pytest.mark.parametrize("seconds,runs", [(1.0, True), (10.0, False)])
def test_a_slow_session_card_lookup_still_passes_and_one_past_the_limit_holds(tmp_path, monkeypatch, seconds, runs):
    _declare(tmp_path, {})
    from nodelang.workshop_mailbox import application_history
    with application_history() as history:  # enough rows that the query's progress handler is asked
        history._db.executemany("INSERT INTO workshop_declarations VALUES(?,?)",
                                [("z%04d" % i, json.dumps({"session": "other-%d" % i})) for i in range(3000)])
        history._db.commit()
    clock = iter([100.0])  # the first reading sets the deadline; every later one is `seconds` after it
    monkeypatch.setattr(hooks, "time", types.SimpleNamespace(
        monotonic=lambda: next(clock, 100.0 + seconds), time=time.time, time_ns=time.time_ns))
    event = hooks.normalize(_payload(tmp_path, "Bash", {"command": "npm test"}, session="absent"), "claude")
    if runs:
        assert hooks._session_card_allows(event, os.environ) is True
    else:
        with pytest.raises(hooks.sqlite3.OperationalError):  # main() holds on it
            hooks._session_card_allows(event, os.environ)


@pytest.mark.parametrize("line", ['msbuild App.sln /p:"Dep""loyOnBuild"=true', "cat settings/a.json",
                                  "cat token.txt src/a", "ls hooks/x"])
def test_a_late_check_holds_a_split_switch_and_protected_words_in_a_line(tmp_path, monkeypatch, capsys, line):
    _slow(monkeypatch)
    assert _held(_answer(monkeypatch, capsys, _payload(tmp_path, "Bash", {"command": line})))


@pytest.mark.parametrize("folder,runs", [("repo/.claude/worktrees/agent-1", True), ("repo/03.AGENT-HOOKS", True),
                                         ("repo/tokenizer", True), ("repo/hooks", False), ("repo/.claude", False),
                                         ("repo/.claude/worktrees/a/.git/hooks", False)])
def test_the_working_folder_is_protected_except_agent_hooks_and_tokenizer(tmp_path, folder, runs):
    payload = {**_payload(tmp_path, "Bash", {"command": "npm test"}), "cwd": "C:/Users/u/" + folder}
    assert (hooks._late_event(payload, "claude", os.environ) is not None) is runs


@pytest.mark.parametrize("name,runs", [("03.AGENT-HOOKS/a.py", False), ("hooks/pre.py", False),
                                       ("pre-commit-hook.py", False), ("token.json", False)])
def test_a_written_file_is_protected_by_its_name_or_a_whole_folder_name(tmp_path, name, runs):
    payload = _payload(tmp_path, "Write", {"file_path": "C:/Users/u/repo/" + name, "content": "x"})
    assert (hooks._late_event(payload, "claude", os.environ) is not None) is runs


def test_a_late_write_of_a_new_loose_file_at_a_governed_root_is_held(tmp_path):
    root = tmp_path / "governed"
    root.mkdir()
    for name in ("README.md", "REGISTER.md"):
        (root / name).write_text("x", encoding="utf-8")
    for target, runs in ((root / "loose.txt", False), (root / "_WIP" / "a.txt", True)):
        payload = _payload(tmp_path, "Write", {"file_path": str(target), "content": "x"})
        assert (hooks._late_event(payload, "claude", os.environ) is not None) is runs


@pytest.mark.parametrize("text,runs", [("task-completion-notes-for-review and risk-assessment-of-the-build", True),
                                       ("run the Bearer token test", True), ("sk-" + "a1" * 12, False),
                                       ("Bearer " + "a1B2" * 6, False)])
def test_a_late_message_is_held_for_a_key_not_for_a_word_that_holds_one(tmp_path, text, runs):
    payload = _payload(tmp_path, "SendMessage", {"to": "a", "message": text})
    assert (hooks._late_event(payload, "claude", os.environ) is not None) is runs


@pytest.mark.parametrize("folder", [".githooks", "git-hooks", "hooks.d", "hooks-local", "startup.d", "Startup Items",
                                    ".settings", ".tokens", ".oauth_tokens", "tokencache", "token-store", "TokenBroker"])
def test_repair_a_folder_named_for_hooks_tokens_settings_or_startup_is_held(tmp_path, folder):
    inside = {**_payload(tmp_path, "Write", {"file_path": "a.txt", "content": "x"}), "cwd": "C:/Users/u/" + folder}
    named = _payload(tmp_path, "Write", {"file_path": "C:/Users/u/%s/a.txt" % folder, "content": "x"})
    for payload in (inside, named):
        assert hooks._late_event(payload, "claude", os.environ) is None


@pytest.mark.parametrize("folder,target", [("repo/.claude/worktrees/abc", "../../agents/a.md"),
                                           ("repo/.claude/worktrees/..", "a.md"),
                                           ("repo/.claude/worktrees/.", "a.md")])
def test_repair_a_path_that_climbs_out_of_a_worktree_is_held(tmp_path, folder, target):
    payload = {**_payload(tmp_path, "Write", {"file_path": target, "content": "x"}), "cwd": "C:/Users/u/" + folder}
    assert hooks._late_event(payload, "claude", os.environ) is None


@pytest.mark.parametrize("text", ["Bearer " + "a1|:%" * 5, 'Bearer "' + "a1B2" * 6, "key%3Dsk-" + "a1" * 12,
                                  "line\\nsk-" + "a1" * 12])
def test_repair_a_key_written_another_way_is_held(tmp_path, text):
    payload = _payload(tmp_path, "SendMessage", {"to": "a", "message": text})
    assert hooks._late_event(payload, "claude", os.environ) is None


def test_repair_an_agent_alias_still_gets_the_loose_root_rule(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(hooks, "_rule_applies", lambda rule, vendor: seen.append(vendor) or True)
    alias = next(iter(hooks._ALIAS))
    hooks._late_event(_payload(tmp_path, "Write", {"file_path": str(tmp_path / "a.txt"), "content": "x"}), alias, os.environ)
    assert seen == [hooks._ALIAS[alias]]


@pytest.mark.parametrize("target,runs", [("src/a.py", True), ("../../settings.json", False),
                                         (".claude/settings.json", False), ("../../commands/a.md", False)])
def test_a_write_by_full_path_inside_an_agent_worktree(tmp_path, target, runs):
    worktree = "C:/Users/u/repo/.claude/worktrees/fix-a"
    payload = {**_payload(tmp_path, "Write", {"file_path": worktree + "/" + target, "content": "x"}), "cwd": worktree}
    assert (hooks._late_event(payload, "claude", os.environ) is not None) is runs


@pytest.mark.parametrize("folder,target", [
    ("repo", "00.GOVERNANCE/03.AGENT-HOOKS/agent_onboard.py"), ("repo/00.GOVERNANCE/03.AGENT-HOOKS", "agent_onboard.py"),
    ("repo", ".mcp.json"), ("repo", "opencode.json"), ("repo", "opencode.jsonc"), ("repo", ".opencode/plugin/x.js"),
    ("repo", ".opencode/agent/x.md"), ("repo/.claude/worktrees/a1", "C:/Users/u/repo/.claude/worktrees/a2/x.py"),
    ("repo/.claude/worktrees/a1", "../a2/x.py"),
    ("repo/.claude/worktrees/a1", "C:/Users/u/repo/.claude/worktrees/a1/../a2/x.py")])
def test_a_late_write_the_full_check_protects_is_held(tmp_path, folder, target):
    payload = {**_payload(tmp_path, "Write", {"file_path": target, "content": "x"}), "cwd": "C:/Users/u/" + folder}
    assert hooks._late_event(payload, "claude", os.environ) is None


@pytest.mark.parametrize("folder,line", [
    ("repo", 'tsc a.ts --outDir ~/.cla""ude/ho""oks'), ("repo", 'msbuild x.proj /p:OutDir=C:/Users/x/.co""dex/'),
    ("repo", "tsc a.ts --outDir 00.GOVERNANCE/03.AGENT-HOOKS"),
    ("repo", 'tsc a.ts --outDir 00.GOVERNANCE/03.AGENT-HO""OKS')])
def test_a_late_line_that_would_write_a_protected_place_is_held(tmp_path, folder, line):
    payload = {**_payload(tmp_path, "Bash", {"command": line}), "cwd": "C:/Users/u/" + folder}
    assert hooks._late_event(payload, "claude", os.environ) is None


@pytest.mark.parametrize("folder,tool,data", [
    ("repo/00.GOVERNANCE/03.AGENT-HOOKS", "Bash", {"command": "git status"}),
    ("repo/00.GOVERNANCE/03.AGENT-HOOKS", "Bash", {"command": "ls"}),
    ("repo", "Read", {"file_path": "00.GOVERNANCE/03.AGENT-HOOKS/agent_onboard.py"}),
    ("repo/.claude/worktrees/a1", "Write", {"file_path": "src/x.py", "content": "x"}),
    ("repo/.claude/worktrees/a1", "Bash", {"command": "npm test"})])
def test_ordinary_work_still_runs_late(tmp_path, folder, tool, data):
    payload = {**_payload(tmp_path, tool, data), "cwd": "C:/Users/u/" + folder}
    assert hooks._late_event(payload, "claude", os.environ) is not None


@pytest.mark.parametrize("key", ["AKIA" + "ABCD1234" * 2, "xoxb-" + "1234567890-ab", "github_pat_" + "a1" * 12,
                                 "AIza" + "a1B2c" * 7, "-----BEGIN RSA " + "PRIVATE KEY-----"])
def test_a_late_message_with_a_key_inside_a_sentence_is_held(tmp_path, key):
    payload = _payload(tmp_path, "SendMessage", {"to": "a", "message": "here is %s for the run" % key})
    assert hooks._late_event(payload, "claude", os.environ) is None


@pytest.mark.parametrize("target", [
    "C:/Users/u/repo/.claude/worktrees/x.json",  # a file placed there is no worktree
    "C:/Users/u/repo/.claude/worktrees/a1/00.GOVERNANCE/03.AGENT-HOOKS/persist_gate.py",
    "C:/Users/u/repo/.claude/worktrees/a1/.claude/settings.local.json",
    "C:/Users/u/repo/.claude/settings.json", "C:/Users/u/repo/.codex/config.toml", "C:/Users/u/repo/src/settings.json"])
def test_a_late_write_of_an_agent_settings_or_hook_file_is_held(tmp_path, target):
    worktree = "C:/Users/u/repo/.claude/worktrees/a1"
    for cwd in (worktree, "C:/Users/u/repo"):
        payload = {**_payload(tmp_path, "Write", {"file_path": target, "content": "x"}), "cwd": cwd}
        assert hooks._late_event(payload, "claude", os.environ) is None


@pytest.mark.parametrize("name", ["src/settings.py", "src/user_settings.ts", "web/settings.css", "src/Settings.js"])
def test_an_ordinary_source_file_named_settings_runs_late(tmp_path, name):
    worktree = "C:/Users/u/repo/.claude/worktrees/a1"
    for tool in ("Write", "Read"):
        payload = {**_payload(tmp_path, tool, {"file_path": worktree + "/" + name, "content": "x"}), "cwd": worktree}
        assert hooks._late_event(payload, "claude", os.environ) is not None


@pytest.mark.parametrize("mode", ["Ask me", "Run, ask for risky", "Run without asking", hooks.APPROVED_UP_FRONT])
@pytest.mark.parametrize("client", ["", "bypassPermissions"])
def test_no_run_mode_lets_the_full_check_pass_a_hook_script_write(tmp_path, mode, client):
    hooks.write_permissions({"runMode": mode})
    worktree = "C:/Users/u/repo/.claude/worktrees/a1"
    payload = {**_payload(tmp_path, "Write", {"file_path": worktree + "/00.GOVERNANCE/03.AGENT-HOOKS/persist_gate.py",
                                              "content": "x"}), "cwd": worktree, "permission_mode": client}
    assert hooks.decide(payload, "claude")["verdict"] in ("ask", "refuse")


@pytest.mark.parametrize("target,runs", [("a1/src/a.py", True), ("a1/src/settings.py", True), ("x.json", False),
                                         ("a1/.githooks/pre-commit", False), ("a1/../../settings.json", False)])
def test_a_late_write_from_the_main_folder_into_an_agent_worktree(tmp_path, target, runs):
    payload = {**_payload(tmp_path, "Write", {"file_path": "C:/Users/u/repo/.claude/worktrees/" + target,
                                              "content": "x"}), "cwd": "C:/Users/u/repo"}
    assert (hooks._late_event(payload, "claude", os.environ) is not None) is runs


# Made-up shapes only, assembled from parts as above.
FAKE_KEYS = ["sk-" + "a1" * 12, "AKIA" + "ABCD1234" * 2, "github_pat_" + "a1" * 14, "ghp_" + "a1" * 12,
             "password: " + "x1" * 5]
MESSAGE_SENDS = ["mcp__archhub_agent_coordination__send", "mcp__archhub_agent_coordination__whatsapp_send",
                 "mcp__ccd_session_mgmt__send_message", "SendMessage"]


@pytest.mark.parametrize("key", FAKE_KEYS)
@pytest.mark.parametrize("tool", MESSAGE_SENDS)
def test_the_full_check_holds_a_message_carrying_a_key(tmp_path, tool, key):
    answer = hooks.decide(_payload(tmp_path, tool, {"to": "a", "text": "use " + key}), "claude")
    assert answer["verdict"] == "refuse" and key not in json.dumps(answer)


@pytest.mark.parametrize("text", ["the api key lives in Credential Manager; rotate the secret next week",
                                  "run the Bearer token test", "skill-creator", "password reset flow is done"])
@pytest.mark.parametrize("tool", ["mcp__archhub_agent_coordination__send", "SendMessage"])
def test_the_full_check_lets_a_message_about_keys_pass(tmp_path, tool, text):
    assert hooks.decide(_payload(tmp_path, tool, {"to": "a", "text": text}), "claude")["verdict"] == "allow"


def test_an_ordinary_command_passes_the_full_check(tmp_path):
    assert hooks.decide(_payload(tmp_path, "Bash", {"command": "git status"}), "claude")["verdict"] == "allow"


SAID = ["secret: " + "tomorrow", "Token: " + "expired.", "the token: " + "expired",
        "secret: " + "later, ask me"]
STILL_HELD = ["password: " + "x", "api key: " + "x", "secret: " + "x1", "secret: " + "a-b", "secret: " + "Tomorrow",
              "token: " + "abc123", "token: " + "a" * 16, "secret: " + "a" * 16, "the access token: " + "expired"]


@pytest.mark.parametrize("text", SAID)
def test_a_sentence_after_secret_or_token_passes_the_full_check(tmp_path, text):
    assert hooks.decide(_payload(tmp_path, "SendMessage", {"to": "a", "message": text}), "claude")["verdict"] == "allow"


@pytest.mark.parametrize("text", STILL_HELD)
def test_a_value_after_a_label_stays_held_by_both_checks(tmp_path, text):
    message = _payload(tmp_path, "SendMessage", {"to": "a", "message": text})
    assert hooks.decide(message, "claude")["verdict"] == "refuse"
    assert hooks._late_event(message, "claude", os.environ) is None


def test_the_late_check_stays_as_strict_about_a_sentence(tmp_path):
    message = _payload(tmp_path, "SendMessage", {"to": "a", "message": "secret: " + "tomorrow"})
    assert hooks._late_event(message, "claude", os.environ) is None


def test_a_remembered_push_answer_never_outlives_one_decision(tmp_path, monkeypatch):
    seen = ["PRIVATE"]
    monkeypatch.setattr(hooks, "_repo_visibility", lambda owner, repo: seen[0])
    monkeypatch.setattr(hooks, "_github_login", lambda: "me")
    payload = _payload(tmp_path, "Bash", {"command": "git push https://github.com/someone/else.git main"})
    assert hooks.decide(payload, "claude-code")["verdict"] == "allow"
    seen[0] = "PUBLIC"  # git remote set-url, or the repository made public
    assert hooks.decide(payload, "claude-code")["verdict"] != "allow"


@pytest.mark.parametrize("command", ["kubectl delete pod web", "git push https://github.com/someone/else.git main"])
def test_the_running_app_leaves_what_the_callers_environment_decides_to_the_hook(tmp_path, monkeypatch, command):
    config = tmp_path / "kube.yaml"
    config.write_text("current-context: docker-desktop\n", encoding="utf-8")
    monkeypatch.setenv("KUBECONFIG", str(config))
    monkeypatch.setattr(hooks, "_repo_visibility", lambda owner, repo: "PRIVATE")
    monkeypatch.setattr(hooks, "_github_login", lambda: "me")
    payload = _payload(tmp_path, "Bash", {"command": command})
    assert hooks.decide(payload, "claude-code")["verdict"] == "allow"
    assert hooks._broker_read_decision({"payload": payload, "vendor": "claude-code"}, os.environ) == {}


def test_the_running_app_answers_nothing_once_the_rule_files_differ(tmp_path, monkeypatch):
    request = {"payload": _payload(tmp_path, "Read", {"file_path": str(tmp_path / "a.py")}), "vendor": "claude-code"}
    assert "decision" in hooks._broker_read_decision(request, os.environ)
    monkeypatch.setattr(hooks, "_LOADED_RULES", hooks._LOADED_RULES[:-1])
    assert hooks._broker_read_decision(request, os.environ) == {}


@pytest.mark.skipif(os.name != "nt", reason="the decision pipe is Windows only")
def test_one_failed_decision_never_ends_a_pipe_worker(monkeypatch):
    import founder_decision
    import pywintypes
    import win32file
    import win32pipe

    def broken(request, environment):
        raise ZeroDivisionError("one bad decision")

    monkeypatch.setattr(hooks, "_broker_read_decision", broken)
    name = hooks.serve_decisions(os.environ, founder_decision.CAPABILITY)
    for _turn in range(hooks._PIPE_INSTANCES + 2):
        win32pipe.WaitNamedPipe(name, 3000)
        handle = win32file.CreateFile(name, hooks._CLIENT_RIGHTS, 0, None, win32file.OPEN_EXISTING, 0, None)
        try:
            win32file.WriteFile(handle, json.dumps({"op": "decide_tool", "payload": {}}).encode())
            with pytest.raises(pywintypes.error):
                win32file.ReadFile(handle, 65536)
        finally:
            handle.Close()


# The label and one word were cut off and the rest was never read: a real password passed (made-up shapes).
AFTER_A_WORD = ["secret: " + "correct horse Tr0ub4dor&3", "secret: " + "is Hunter2!", "secret = " + "use Zx9!kLm2pQ",
                "client secret: " + "qwertyuiopasdf", "password: " + "secret: hunter",
                "token: " + "is 9f8a7b6c5d4e3f2a1b0c"]
SENTENCES = ["secret: " + "tomorrow", "secret: " + "hunter", "token: " + "12,000 used",
             "token: " + "40% of budget used", "token: " + "OK", "tokens: " + "12,000 used"]


@pytest.mark.parametrize("text", AFTER_A_WORD)
def test_a_password_after_a_first_word_is_held(text):
    assert hooks._carries_a_key({"message": text})
    assert hooks._carries_a_key({"message": text}, late=True)


@pytest.mark.parametrize("text", SENTENCES)
def test_a_plain_sentence_or_a_count_after_the_label_passes(text):
    assert not hooks._carries_a_key({"message": text})


@pytest.mark.parametrize("tool", ["mcp__x__publish_post", "mcp__linkedin__create_post", "mcp__x__publish_version"])
def test_a_post_carrying_a_key_shape_is_held_like_a_message(tmp_path, tool):
    answer = hooks.decide(_payload(tmp_path, tool, {"text": "pass" + "word: " + "x" * 9}), "claude")
    assert answer["verdict"] == "refuse" and "key-shape" in json.dumps(answer)


@pytest.mark.parametrize("tool,data", [("Write", {"file_path": "src/new.py", "content": "print(1)"}),
                                       ("Bash", {"command": "npm run build"}), ("SendMessage", NOTE)])
def test_a_late_check_holds_a_class_he_saved_ask_for(tmp_path, monkeypatch, tool, data):
    call = _payload(tmp_path, tool, data)
    real, row = hooks.read_permissions, {"local write": "Ask"}
    monkeypatch.setattr(hooks, "read_permissions", lambda *a, **k: {**real(*a, **k), "standing": {"General": row}})
    assert hooks._late_event(call, "claude", os.environ) is None
    hooks.write_permissions({"runMode": "Run without asking"})
    assert hooks._late_event(call, "claude", os.environ) is not None
    hooks.write_permissions({"runMode": "Run, ask for risky"})
    row["local write"] = "Allow"
    assert hooks._late_event(call, "claude", os.environ) is not None
