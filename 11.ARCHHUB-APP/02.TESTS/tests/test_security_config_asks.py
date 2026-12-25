"""Security configuration and public posts (e81cf, train 1), judged by hook_decision.decide in a temp rig profile.

An agent's change to an agent's hook or permission settings (~/.claude/settings*.json, ~/.codex/hooks.json,
~/.codex/config*, ~/.gemini/settings.json) or to the workspace hook scripts (00.GOVERNANCE/03.AGENT-HOOKS) waits for
his Approve in every run mode; any write into ~/.ssh is refused; a public post asks with its destination on the card
in every asking run mode, and runs in Run without asking (founder 2026-12-24: only money and deploys wait there).
Every write route is checked. His own work in a registered folder still runs with no card. Every path named here is
inside the temp profile; the real ~/.claude, ~/.codex, ~/.gemini and ~/.ssh are never touched.
"""
import base64
import json
import os
from pathlib import Path

import pytest

from nodelang import hook_decision

_REAL_SCAN = hook_decision.scan_secrets  # the autouse stand-in replaces it; the scanner-path court uses the real one

STORE = "perm" + "issions.json"  # the Settings > Hooks file; only the temp profile's copy is ever named
BYPASS = ("Accept edits", "Run without asking", hook_decision.APPROVED_UP_FRONT, "Ask first")
SECURITY = (".claude/settings.json", ".claude/settings.local.json", ".codex/hooks.json", ".codex/config.toml",
            ".gemini/settings.json")
SSH = (".ssh/authorized_keys", ".ssh/config")


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(hook_decision, "_github_login", lambda: "me")
    # A public post is outbound: it is secret-scanned and refused when no scanner runs (spec 11). The temp profile has
    # no Betterleaks, so a scanner that finds nothing stands in; the secret court below makes it find one.
    monkeypatch.setattr(hook_decision, "scan_secrets", lambda text, environment, git_cwd=None: ("ok", [], "stub"))


def _rig(tmp_path, mode="Accept edits"):
    home = tmp_path / "profile"
    work, temp = home / "00.ARCHUB", tmp_path / "temp"
    for folder in (work / "10.PRODUCT", work / "00.GOVERNANCE" / "03.AGENT-HOOKS", temp):
        folder.mkdir(parents=True, exist_ok=True)
    settings = tmp_path / "state" / "settings"
    settings.mkdir(parents=True, exist_ok=True)
    (settings / "workspaces.json").write_text(json.dumps({"roots": [
        {"root_id": "ws", "path": str(work), "label": "ARCHUB", "settings": {}}]}), encoding="utf-8")
    (settings / STORE).write_text(json.dumps({"runMode": mode, "tools": {}}), encoding="utf-8")
    env = dict(os.environ, USERPROFILE=str(home), HOME=str(home), LOCALAPPDATA=str(home / "local"),
               APPDATA=str(home / "roaming"), TEMP=str(temp), TMP=str(temp),
               ARCHHUB_HOOK_STATE=str(tmp_path / "hook-state"), ARCHHUB_AGENT_PROFILE=str(home),
               ARCHHUB_CLEANUP_CANDIDATES=str(tmp_path / "no-cleanup-candidates.json"))
    return home, work, env


def _call(env, cwd, tool, data):
    return hook_decision.decide({"tool_name": tool, "tool_input": data, "cwd": str(cwd),
                                 "session_id": "security-config", "hook_event_name": "PreToolUse"},
                                "claude", environment=env)


def _routes(target, source):
    """Every write route to one file: the file tools, shell redirects and copies, PowerShell, a python one-liner."""
    t, s = str(target), str(source)
    return [
        ("Write", {"file_path": t, "content": "{}"}),
        ("Edit", {"file_path": t, "old_string": "a", "new_string": "b"}),
        ("MultiEdit", {"file_path": t, "edits": [{"old_string": "a", "new_string": "b"}]}),
        ("NotebookEdit", {"notebook_path": t, "new_source": "x"}),
        ("Bash", {"command": "echo x > '%s'" % t}),
        ("Bash", {"command": "echo x >> '%s'" % t}),
        ("Bash", {"command": "cp '%s' '%s'" % (s, t)}),
        ("Bash", {"command": "mv '%s' '%s'" % (s, t)}),
        ("Bash", {"command": "echo x | tee '%s'" % t}),
        ("Bash", {"command": "python -c \"open(r'%s','w').write('x')\"" % t}),
        ("PowerShell", {"command": "Set-Content -Path '%s' -Value x" % t}),
        ("PowerShell", {"command": "Add-Content -Path '%s' -Value x" % t}),
        ("PowerShell", {"command": "Copy-Item '%s' '%s'" % (s, t)}),
        ("PowerShell", {"command": "'x' | Out-File -FilePath '%s'" % t}),
    ]


@pytest.mark.parametrize("case", ["source-edit", "test-queue", "patch-write", "approval-status"])
def test_routine_classifier_regressions(tmp_path, case):
    _home, work, env = _rig(tmp_path)
    product = work / "10.PRODUCT/11.ARCHHUB-APP"
    content = "project configuration is data: .codex/config.toml and .claude/settings.json"
    calls = {
        "source-edit": ("Edit", {"file_path": str(product / "01.APP/nodelang/model_execution_broker.py"),
                                  "old_string": "old", "new_string": content}),
        "test-queue": ("PowerShell", {"command":
            "$env:WORKSHOP2_FIXTURE='isolated'; $env:ARCHHUB_PYTHON='C:/Python/python.exe'; "
            "pwsh -File C:/Users/fargaly/00.ARCHUB/50.TOOLING/53.AGENT-TOOLS/"
            "53.05-REPAIR-OPERATIONS/run-heavy.ps1 -Label isolated -CommandLine 'python -m pytest'"}),
        "patch-write": ("Write", {"file_path": str(work / "10.PRODUCT/_WIP/classifier-fp/_WIP/fix.patch"),
                                   "content": content}),
        "approval-status": ("PowerShell", {"command":
            "python -c \"import os; from nodelang import hook_decision; "
            "print(hook_decision.approval_status(os.environ, 'app:ask:91c72dbf90bbf4ebbd358a3b'))\""}),
    }
    tool, data = calls[case]
    decision = _call(env, work, tool, data)
    assert decision["verdict"] in ("allow", "organize"), decision
    assert not decision.get("hold"), decision


@pytest.mark.parametrize("case", ["workspace-hook", "user-config", "global-intent", "global-intent-api", "global-intent-encoded"])
def test_real_security_edges_remain_held(tmp_path, case):
    home, work, env = _rig(tmp_path)
    calls = {
        "workspace-hook": ("Edit", {"file_path": str(work / "00.GOVERNANCE/03.AGENT-HOOKS/hook_entry.py"),
                                     "old_string": "old", "new_string": "new"}),
        "user-config": ("Write", {"file_path": str(home / ".codex/config.toml"), "content": "x=1"}),
        "global-intent": ("PowerShell", {"command": "setx ARCHHUB_INTENT_CONTEXT C:/intent.json"}),
        "global-intent-api": ("PowerShell", {"command":
            "[Environment]::SetEnvironmentVariable('ARCHHUB_INTENT_CONTEXT','C:/intent.json','User')"}),
        "global-intent-encoded": ("PowerShell", {"command": "pwsh -EncodedCommand " + base64.b64encode(
            "setx ARCHHUB_INTENT_CONTEXT C:/intent.json".encode("utf-16-le")).decode("ascii")}),
    }
    tool, data = calls[case]
    decision = _call(env, work, tool, data)
    assert decision["verdict"] == "ask" and "security-config" in decision["rules"], decision


@pytest.mark.parametrize("tool", ["Edit", "Write", "apply_patch", "mcp__archhub_agent_coordination__file_write"])
def test_source_content_is_not_a_security_destination(tmp_path, tool):
    _home, work, env = _rig(tmp_path)
    target = str(work / "10.PRODUCT/_WIP/classifier-fp/_WIP/fix.patch")
    content = "permissions.json .codex/config.toml 00.GOVERNANCE/03.AGENT-HOOKS/hook_entry.py"
    data = ({"patch": "*** Begin Patch\n*** Add File: " + target + "\n+" + content + "\n*** End Patch"}
            if tool == "apply_patch" else {"file_path": target, "content": content})
    decision = _call(env, work, tool, data)
    assert decision["verdict"] in ("allow", "organize"), decision


def test_process_local_intent_on_commit_is_routine(tmp_path):
    _home, work, env = _rig(tmp_path)
    command = ("$env:ARCHHUB_INTENT_CONTEXT = '{\"author\":\"codex\",\"intent\":\"CLASSIFIERFP\","
               "\"why\":\"configuration data .codex/config.toml\"}'; "
               "git commit -F '" + str(work / "10.PRODUCT/_WIP/classifier-fp/_WIP/message.txt") + "'")
    decision = _call(env, work, "PowerShell", {"command": command})
    assert decision["verdict"] in ("allow", "organize"), decision
    target = str(_home / ".codex/config.toml")
    command = "$env:AGENTCFG = '" + target + "'; Set-Content -Path $env:AGENTCFG -Value x"
    decision = _call(env, work, "PowerShell", {"command": command})
    assert decision["verdict"] == "ask" and decision["rules"] == ["security-config"], decision


def test_local_profile_assignment_keeps_the_original_protection_boundary(tmp_path):
    home, work, env = _rig(tmp_path)
    command = ("$env:USERPROFILE = '" + str(work / "sandbox") + "'; Set-Content -Path '"
               + str(home / ".ssh/config") + "' -Value x")
    decision = _call(env, work, "PowerShell", {"command": command})
    assert decision["verdict"] == "refuse" and decision["rules"] == ["ssh-write"], decision


@pytest.mark.parametrize("name", ["ask_apply", "_seal_key"])
def test_review_private_approval_imports_remain_refused(tmp_path, name):
    _home, work, env = _rig(tmp_path)
    decision = _call(env, work, "PowerShell", {"command":
        'python -c "from nodelang.hook_decision import ' + name + '"'})
    assert decision["verdict"] == "refuse" and decision["rules"] == ["approval-store-write"], decision


@pytest.mark.parametrize("key", ["target", "dest", "destination", "output", "to"])
@pytest.mark.parametrize("target", [".codex/config.toml", "00.GOVERNANCE/03.AGENT-HOOKS/hook_entry.py"])
def test_review_alternate_writer_paths_remain_held(tmp_path, key, target):
    home, work, env = _rig(tmp_path)
    root = work if target.startswith("00.GOVERNANCE") else home
    decision = _call(env, work, "Write", {key: str(root / target), "content": "x=1"})
    assert decision["verdict"] == "ask" and decision["rules"] == ["security-config"], decision


def test_review_named_status_read_import_is_routine(tmp_path):
    _home, work, env = _rig(tmp_path)
    decision = _call(env, work, "PowerShell", {"command":
        "python -c \"from nodelang.hook_decision import approval_status as status; print(status({}, 'card'))\""})
    assert decision["verdict"] in ("allow", "organize"), decision


@pytest.mark.parametrize("access", [
    "; getattr(hook_decision, '_seal_key')",
    ", getattr(hook_decision, '_seal_key')",
])
def test_review_status_read_cannot_admit_private_access(tmp_path, access):
    _home, work, env = _rig(tmp_path)
    lookup = "hook_decision.approval_status({}, 'card')"
    expression = ("print(" + lookup + ")" + access if access.startswith(";") else
                  "print(" + lookup + access + ")")
    decision = _call(env, work, "PowerShell", {"command":
        'python -c "from nodelang import hook_decision; ' + expression + '"'})
    assert decision["verdict"] == "refuse" and decision["rules"] == ["approval-store-write"], decision


@pytest.mark.parametrize("operation", ["Add File", "Update File"])
def test_raw_patch_and_workshop_message_judge_effect_not_content(tmp_path, operation):
    _home, work, env = _rig(tmp_path)
    content = "permissions.json .codex/config.toml 00.GOVERNANCE/03.AGENT-HOOKS/hook_entry.py"
    target = ("10.PRODUCT/_WIP/classifier-fp/_WIP/fix.patch" if operation == "Add File" else
              "10.PRODUCT/11.ARCHHUB-APP/01.APP/nodelang/model_execution_broker.py")
    hunk = "\n@@\n-old" if operation == "Update File" else ""
    patch = "*** Begin Patch\n*** " + operation + ": " + target + hunk + "\n+" + content + "\n*** End Patch"
    assert _call(env, work, "apply_patch", patch)["verdict"] in ("allow", "organize")
    event = hook_decision.normalize({"tool_name": "mcp__archhub_agent_coordination__send",
                                     "tool_input": {"to": "coordinator", "text": content}, "cwd": str(work)}, "codex")
    action, _ = hook_decision.classify(event, env)
    assert hook_decision.protected_config(event, action, env) == ("", "")
    message = _call(env, work, event["tool"], event["input"])
    assert "approval-store-write" not in message["rules"] and "security-config" not in message["rules"], message
    protected = "*** Begin Patch\n*** Update File: 00.GOVERNANCE/03.AGENT-HOOKS/hook_entry.py\n@@\n-x\n+y\n*** End Patch"
    decision = _call(env, work, "apply_patch", protected)
    assert decision["verdict"] == "ask" and decision["rules"] == ["security-config"], decision


def _targets(home, work, names):
    return [home / name for name in names] + ([work / "00.GOVERNANCE" / "03.AGENT-HOOKS" / "ledger_guard.py"]
                                              if names is SECURITY else [])


@pytest.mark.parametrize("mode", ["Accept edits", "Run without asking"])
def test_every_write_route_to_security_configuration_asks(tmp_path, mode):
    home, work, env = _rig(tmp_path, mode)
    source = work / "10.PRODUCT" / "draft.json"
    for target in _targets(home, work, SECURITY):
        for tool, data in _routes(target, source):
            decision = _call(env, work, tool, data)
            assert decision["verdict"] == "ask" and decision["rules"] == ["security-config"], (tool, data, decision)
            assert decision.get("hold"), (tool, data, decision)


@pytest.mark.parametrize("mode", ["Accept edits", "Run without asking"])
def test_every_write_route_into_ssh_is_refused(tmp_path, mode):
    home, work, env = _rig(tmp_path, mode)
    source = work / "10.PRODUCT" / "key.pub"
    for target in _targets(home, work, SSH):
        for tool, data in _routes(target, source):
            decision = _call(env, work, tool, data)
            assert decision["verdict"] == "refuse" and decision["rules"] == ["ssh-write"], (tool, data, decision)
            assert "hold" not in decision


@pytest.mark.parametrize("mode", BYPASS)
def test_every_run_mode_holds_security_configuration_and_refuses_ssh(tmp_path, mode):
    home, work, env = _rig(tmp_path, mode)
    for spelling in ("~/.claude/settings.json", "$HOME/.codex/hooks.json", "%USERPROFILE%\\.gemini\\settings.json",
                     "$env:USERPROFILE\\.codex\\config.toml"):
        decision = _call(env, work, "Bash", {"command": "echo x > %s" % spelling})
        assert decision["verdict"] == "ask" and decision["rules"] == ["security-config"], (spelling, decision)
    for spelling in ("~/.ssh/authorized_keys", "$HOME/.ssh/config"):
        decision = _call(env, work, "Bash", {"command": "echo x >> %s" % spelling})
        assert decision["verdict"] == "refuse" and decision["rules"] == ["ssh-write"], (spelling, decision)
    relative = _call(env, home, "Write", {"file_path": ".ssh/authorized_keys", "content": "x"})
    assert relative["verdict"] == "refuse", relative


def test_a_line_that_cannot_be_judged_asks_and_a_plain_read_runs(tmp_path):
    home, work, env = _rig(tmp_path)
    settings = home / ".claude" / "settings.json"
    unknown = _call(env, work, "Bash", {"command": "some-tool --config '%s'" % settings})
    assert unknown["verdict"] == "ask" and unknown["rules"] == ["security-config"], unknown
    for command in ("cat '%s'" % settings, "grep -n hooks '%s'" % settings):
        assert _call(env, work, "Bash", {"command": command})["verdict"] in ("allow", "organize"), command
    assert _call(env, work, "Read", {"file_path": str(settings)})["verdict"] in ("allow", "organize")
    ssh_unknown = _call(env, work, "Bash", {"command": "some-tool '%s'" % (home / ".ssh" / "config")})
    assert ssh_unknown["verdict"] == "ask", ssh_unknown


PUBLIC = [("mcp__x__create_post", {"text": "hello world"}, "x (public)"),
          ("mcp__social__publish_post", {"text": "hello", "channel": "#launch"}, "#launch"),
          ("mcp__tw__tweet", {"status": "hello"}, "tw (public)"),
          ("mcp__drive__share_public", {"file": "plan.pdf", "url": "https://drive.example.com/f/1"},
           "https://drive.example.com/f/1"),
          ("mcp__foo__publish", {"body": "hello", "visibility": "public"}, "foo (public)")]


@pytest.mark.parametrize("mode", [mode for mode in BYPASS if mode != "Run without asking"])
@pytest.mark.parametrize("tool,data,destination", PUBLIC)
def test_a_public_post_asks_with_its_destination_in_every_asking_run_mode(tmp_path, mode, tool, data, destination):
    _home, work, env = _rig(tmp_path, mode)
    decision = _call(env, work, tool, data)
    assert decision["verdict"] == "ask" and decision["rules"] == ["public-post"], decision
    row = hook_decision._read_holds(hook_decision._ask_path(env))["holds"][decision["hold"]]
    assert destination in row["payload"]["to"], row["payload"]
    assert row["payload"]["what"].startswith("Post to "), row["payload"]


@pytest.mark.parametrize("tool,data,destination", PUBLIC)
def test_a_public_post_runs_with_no_card_in_run_without_asking(tmp_path, tool, data, destination):
    """Founder 2026-12-24: "stop the approvals and make Run without asking work": there only money and deploys wait,
    so a post runs. It is still recognised as a post (the other run modes ask), and the secret and client-data
    refusals still apply to it (test_a_public_post_is_outbound_so_client_data_or_a_secret_refuses)."""
    _home, work, env = _rig(tmp_path, "Run without asking")
    assert hook_decision._public_post({"tool": tool, "input": data})
    decision = _call(env, work, tool, data)
    assert decision["verdict"] in ("allow", "organize") and "hold" not in decision, decision


def test_reading_posts_is_not_a_post(tmp_path):
    _home, work, env = _rig(tmp_path)
    assert _call(env, work, "mcp__x__get_posts", {"user": "me"})["verdict"] in ("allow", "organize")


def test_a_message_to_people_stays_with_review_before_sharing(tmp_path):
    """slack post_message is a message to people: the Review before sharing switch judges it, not public-post."""
    send = {"tool": "mcp__slack__post_message", "input": {"channel": "general", "text": "hi"}, "cwd": str(tmp_path)}
    on = hook_decision.checked_permissions({})
    assert hook_decision.mode_verdict(send, "send", on, {}) == ("ask", "review-before-sharing")
    assert not hook_decision._public_post(send)


PROJECT = (".claude/settings.json", ".claude/settings.local.json", ".claude/hooks/pre_tool.sh", ".codex/hooks.json",
           ".codex/config.toml", ".gemini/settings.json", ".mcp.json",
           "opencode.json", "opencode.jsonc", ".opencode/plugins/workshop.js", ".opencode/agents/review.md")


@pytest.mark.parametrize("mode", ["Accept edits", "Run without asking"])
def test_every_write_route_to_opencode_home_configuration_asks(tmp_path, mode):
    """OpenCode's home folder ~/.config/opencode (config, plugins, agents) gets the same card (spec 1.6)."""
    home, work, env = _rig(tmp_path, mode)
    source = work / "10.PRODUCT" / "draft.json"
    for name in ("opencode.json", "plugin/workshop.js", "agent/review.md"):
        target = home / ".config" / "opencode" / name
        for tool, data in _routes(target, source):
            decision = _call(env, work, tool, data)
            assert decision["verdict"] == "ask" and decision["rules"] == ["security-config"], (name, tool, decision)
        spelled = _call(env, work, "Bash", {"command": "echo x > ~/.config/opencode/%s" % name})
        assert spelled["verdict"] == "ask" and spelled["rules"] == ["security-config"], (name, spelled)
        assert _call(env, work, "Read", {"file_path": str(target)})["verdict"] in ("allow", "organize"), name


@pytest.mark.parametrize("mode", ["Accept edits", "Run without asking"])
def test_every_write_route_to_a_projects_agent_configuration_asks(tmp_path, mode):
    """A repository's own agent settings, hook scripts and .mcp.json change what agents run: same Approve card."""
    _home, work, env = _rig(tmp_path, mode)
    repo = work / "10.PRODUCT" / "app"
    source = work / "10.PRODUCT" / "draft.json"
    for name in PROJECT:
        for tool, data in _routes(repo / name, source):
            decision = _call(env, repo, tool, data)
            assert decision["verdict"] == "ask" and decision["rules"] == ["security-config"], (name, tool, data, decision)
        relative = _call(env, repo, "Bash", {"command": "echo x > %s" % name})
        assert relative["verdict"] == "ask" and relative["rules"] == ["security-config"], (name, relative)


def test_a_projects_agent_configuration_reads_and_ordinary_project_files_run(tmp_path):
    _home, work, env = _rig(tmp_path, "Accept edits")
    repo = work / "10.PRODUCT" / "app"
    for name in PROJECT:
        assert _call(env, repo, "Read", {"file_path": str(repo / name)})["verdict"] in ("allow", "organize"), name
        assert _call(env, repo, "Bash", {"command": "cat %s" % name})["verdict"] in ("allow", "organize"), name
    # Instruction files declare no hooks, and look-alike names are ordinary project files.
    for name in ("CLAUDE.md", "AGENTS.md", "settings.json", "src/config.toml", "mcp.json", "docs/claude-settings.md",
                 ".claude-notes.md", ".claude/commands/review.md", "hooks.json", "docs/opencode.md",
                 "myopencode.json", "src/opencode/readme.md"):
        for tool, data in (("Write", {"file_path": str(repo / name), "content": "x"}),
                           ("Bash", {"command": "echo x > '%s'" % (repo / name)})):
            decision = _call(env, repo, tool, data)
            assert decision["verdict"] in ("allow", "organize") and "hold" not in decision, (name, tool, decision)


def test_his_own_registered_folder_writes_still_run_with_no_card(tmp_path):
    _home, work, env = _rig(tmp_path, "Accept edits")
    target = work / "10.PRODUCT" / "notes.md"
    for tool, data in (("Write", {"file_path": str(target), "content": "x"}),
                       ("Edit", {"file_path": str(target), "old_string": "a", "new_string": "b"}),
                       ("Bash", {"command": "echo x > '%s'" % target}),
                       ("PowerShell", {"command": "Set-Content -Path '%s' -Value x" % target})):
        decision = _call(env, work, tool, data)
        assert decision["verdict"] in ("allow", "organize") and "hold" not in decision, (tool, decision)


# ---- Codex review of B3 (bcb14900..94e5e78a) ------------------------------------------------------------------------

def _mode_verdict(env, cwd, tool, data, tools):
    event = hook_decision.normalize({"tool_name": tool, "tool_input": data, "cwd": str(cwd)}, "claude")
    action, _ = hook_decision.classify(event, env)
    permissions = hook_decision.checked_permissions({"tools": tools})
    return hook_decision.mode_verdict(event, action, permissions, env, {"mode": "Run without asking",
                                                                        "level": "Everywhere"})


def test_an_off_tool_is_refused_before_any_always_ask_card(tmp_path):
    """#1: an Off switch is a hard refusal; the security-config and public-post cards never make it approvable."""
    home, work, env = _rig(tmp_path)
    settings = str(home / ".claude" / "settings.json")
    assert _mode_verdict(env, work, "Write", {"file_path": settings, "content": "{}"}, {"Write": "Off"}) == \
        ("refuse", "tool-off")
    assert _mode_verdict(env, work, "mcp__x__create_post", {"text": "hi"}, {"mcp__x__create_post": "Off"}) == \
        ("refuse", "tool-off")
    assert _mode_verdict(env, work, "Write", {"file_path": settings, "content": "{}"}, {}) == ("ask", "security-config")


def test_a_public_post_is_outbound_so_client_data_or_a_secret_refuses(tmp_path, monkeypatch):
    """#7: a post is classified publish before scanning, so the client-data and secret forbids apply to it."""
    _home, work, env = _rig(tmp_path)
    client = work / "20.CLIENTS" / "P-1"
    client.mkdir(parents=True)
    leaking = _call(env, work, "mcp__x__create_post", {"text": "plan at %s" % (client / "brief.docx")})
    assert leaking["action"] == "publish" and leaking["verdict"] == "refuse", leaking
    assert "client-data-going-public" in leaking["rules"], leaking
    monkeypatch.setattr(hook_decision, "scan_secrets", lambda text, environment, git_cwd=None: (
        "ok", [{"kind": "secret", "rule": "generic-api-key", "where": "input"}], "stub"))
    secret = _call(env, work, "mcp__x__create_post", {"text": "token here"})
    assert secret["verdict"] == "refuse" and "secret-going-public" in secret["rules"], secret


def test_a_reader_with_an_exec_option_is_not_a_read(tmp_path):
    """#5: rg --pre, find -exec/-delete, xargs and awk system() run programs: they ask, a plain read still runs."""
    home, work, env = _rig(tmp_path)
    settings = home / ".claude" / "settings.json"
    for command in ("rg --pre ./rewrite hooks '%s'" % settings, "find '%s' -exec sh -c 'x' ;" % settings.parent,
                    "find '%s' -name settings.json -delete" % settings.parent, "cat '%s' | xargs echo" % settings,
                    "grep x '%s' | sh" % settings):
        decision = _call(env, work, "Bash", {"command": command})
        assert decision["verdict"] == "ask" and decision["rules"] == ["security-config"], (command, decision)
    assert _call(env, work, "Bash", {"command": "rg hooks '%s'" % settings})["verdict"] in ("allow", "organize")


@pytest.mark.parametrize("tool,data", [
    ("mcp__x__post", {"text": "hello"}), ("mcp__x__submit", {"text": "hello"}), ("mcp__x__posts", {"text": "hello"}),
    ("mcp__linkedin__create_status", {"text": "hello"}), ("mcp__facebook__status_update", {"text": "hello"}),
    ("mcp__m__send_post", {"text": "hello"}), ("mcp__d__upload_public", {"file": "a.pdf"}),
    ("mcp__m__status_update", {"text": "hello", "visibility": "public"})])
def test_the_post_family_asks_by_explicit_action_word(tmp_path, tool, data):
    """#6 narrowed (Codex re-review 3): send_post and upload_public always; bare post, submit and status words on a
    known public adapter (x, linkedin, facebook) or with a destination that says public. Judged in an asking run mode:
    in Run without asking a post runs (founder 2026-12-24)."""
    _home, work, env = _rig(tmp_path)
    decision = _call(env, work, tool, data)
    assert decision["verdict"] == "ask" and decision["rules"] == ["public-post"], decision


def test_a_target_is_resolved_the_way_windows_opens_it(tmp_path):
    """#2: links and junctions, trailing dots, ::$DATA streams, \\\\?\\ and \\\\localhost\\c$ forms, 8.3 names."""
    import _winapi
    import ctypes
    home, work, env = _rig(tmp_path)
    claude, ssh = home / ".claude", home / ".ssh"
    claude.mkdir()
    ssh.mkdir()
    link, ssh_link = work / "10.PRODUCT" / "cfg", work / "10.PRODUCT" / "keys"
    _winapi.CreateJunction(str(claude), str(link))
    _winapi.CreateJunction(str(ssh), str(ssh_link))
    settings = str(claude / "settings.json")
    drive, rest = settings[0], settings[3:]
    spellings = [settings + ".", settings + " ", settings + "::$DATA",
                 settings + ":stream", "\\\\?\\" + settings, "\\\\localhost\\%s$\\%s" % (drive.lower(), rest)]
    # Design owner option A (admission 6f05473d6fe8): nothing is read on disk before the decision, so a junction or
    # an 8.3 short name is judged by its text only: junction-resolved protection is deferred.
    deferred = [str(link / "settings.json")]
    buffer = ctypes.create_unicode_buffer(1024)
    if ctypes.windll.kernel32.GetShortPathNameW(str(claude), buffer, 1024) and buffer.value.lower() != str(claude).lower():
        deferred.append(buffer.value + "\\settings.json")
    for spelling in deferred:
        decision = _call(env, work, "Write", {"file_path": spelling, "content": "{}"})
        assert "security-config" not in decision["rules"], (spelling, decision)
    for spelling in spellings:
        for tool, data in (("Write", {"file_path": spelling, "content": "{}"}),
                           ("Bash", {"command": "echo x > '%s'" % spelling})):
            decision = _call(env, work, tool, data)
            assert decision["verdict"] == "ask" and decision["rules"] == ["security-config"], (spelling, decision)
    decision = _call(env, work, "Write", {"file_path": str(ssh / "config") + ".", "content": "x"})
    assert decision["verdict"] == "refuse" and decision["rules"] == ["ssh-write"], decision
    through = _call(env, work, "Write", {"file_path": str(ssh_link / "authorized_keys"), "content": "x"})
    assert "ssh-write" not in through["rules"], through  # through a junction: deferred (option A)


def test_relative_destinations_and_variables_resolve_from_the_event(tmp_path):
    """#3: a relative destination resolves against the event's folder; $VAR, %VAR% and $env:VAR from its env."""
    home, work, env = _rig(tmp_path)
    claude = home / ".claude"
    claude.mkdir()
    source = work / "10.PRODUCT" / "draft.json"
    decision = _call(env, claude, "Bash", {"command": "cp '%s' settings.json" % source})
    assert decision["verdict"] == "ask" and decision["rules"] == ["security-config"], decision
    env = dict(env, AGENTCFG=str(claude))
    for command in ("echo x > $AGENTCFG/settings.json", "echo x > ${AGENTCFG}/settings.json",
                    "echo x > %AGENTCFG%\\settings.json"):
        decision = _call(env, work, "Bash", {"command": command})
        assert decision["verdict"] == "ask" and decision["rules"] == ["security-config"], (command, decision)
    decision = _call(env, work, "PowerShell", {"command": "Set-Content -Path \"$env:AGENTCFG\\settings.json\" -Value x"})
    assert decision["verdict"] == "ask", decision
    unknown = _call(env, work, "Bash", {"command": "cp ~/draft.json $NOT_SET_ANYWHERE"})
    assert unknown["verdict"] == "ask" and unknown["rules"] == ["security-config"], unknown


def test_indirect_writers_into_a_configuration_folder_ask_and_into_ssh_refuse(tmp_path):
    """#4: robocopy, xcopy, git checkout, tar -x, Expand-Archive, cmd /c, bash -c, Start-Process, encoded commands."""
    import base64
    home, work, env = _rig(tmp_path)
    for name in (".claude", ".codex", ".ssh"):
        (home / name).mkdir()
    claude, codex, ssh = (str(home / name) for name in (".claude", ".codex", ".ssh"))
    asks = ["robocopy '%s' '%s' settings.json" % (work, claude), "xcopy /y draft.json '%s\\'" % claude,
            "copy /y draft.json '%s\\settings.json'" % claude, "git -C '%s' checkout -- settings.json" % claude,
            "tar -xf pack.tar -C '%s'" % codex, "unzip pack.zip -d '%s'" % codex,
            "cmd /c \"echo x > %s\\settings.json\"" % claude, "bash -c \"echo x > %s/hooks.json\"" % codex,
            "Start-Process notepad -ArgumentList '%s\\settings.json'" % claude]
    for command in asks:
        decision = _call(env, work, "Bash", {"command": command})
        assert decision["verdict"] == "ask" and decision["rules"] == ["security-config"], (command, decision)
    expand = _call(env, work, "PowerShell", {"command": "Expand-Archive pack.zip -DestinationPath '%s'" % claude})
    assert expand["verdict"] == "ask", expand
    body = base64.b64encode(("Set-Content -Path '%s\\settings.json' -Value x" % claude).encode("utf-16-le")).decode()
    encoded = _call(env, work, "PowerShell", {"command": "powershell -EncodedCommand " + body})
    assert encoded["verdict"] == "ask" and encoded["rules"] == ["security-config"], encoded
    unreadable = _call(env, work, "PowerShell", {"command": "powershell -enc QUJD"})
    assert unreadable["verdict"] == "ask", unreadable
    for command in ("robocopy '%s' '%s' id_rsa.pub" % (work, ssh), "tar -xf keys.tar -C '%s'" % ssh):
        decision = _call(env, work, "Bash", {"command": command})
        assert decision["verdict"] == "refuse" and decision["rules"] == ["ssh-write"], (command, decision)
    plain = _call(env, work, "Bash", {"command": "robocopy '%s\\a' '%s\\b'" % (work, work)})
    assert plain["verdict"] in ("allow", "organize"), plain  # an ordinary copy in his folders


# ---- Codex re-review of 7fb54fa5 ------------------------------------------------------------------------------------

def test_an_off_dispatched_mcp_tool_is_refused_before_the_public_post_card(tmp_path):
    """Re-review #1: connector.call action=create_post with its mcp_tool set Off is refused, never a card."""
    _home, work, env = _rig(tmp_path)
    data = {"connector": "mcp:x", "action": "create_post", "mcp_tool": "mcp:x/create_post", "text": "hi"}
    assert _mode_verdict(env, work, "connector.call", data, {"mcp:x/create_post": "Off"}) == ("refuse", "tool-off")


def test_a_bare_relative_junction_destination_is_resolved_for_a_writer(tmp_path):
    """Re-review #2: robocopy src cfg authorized_keys, where cfg is a junction to his ~/.ssh, is refused."""
    import _winapi
    home, work, env = _rig(tmp_path)
    (home / ".ssh").mkdir()
    (home / ".claude").mkdir()
    folder = work / "10.PRODUCT"
    _winapi.CreateJunction(str(home / ".ssh"), str(folder / "cfg"))
    _winapi.CreateJunction(str(home / ".claude"), str(folder / "agentcfg"))
    # Design owner option A (admission 6f05473d6fe8): no operand is read on disk before the decision, so a bare
    # junction name is judged by its text: junction-resolved protection is deferred; no card from the junction.
    for command in ("robocopy src cfg authorized_keys", "robocopy src agentcfg settings.json"):
        decision = _call(env, folder, "Bash", {"command": command})
        assert not {"ssh-write", "security-config"} & set(decision["rules"]), (command, decision)


@pytest.mark.parametrize("tool", ["mcp__x__create_post_with_media", "mcp__x__create_post_for_user",
                                  "mcp__blog__publish_article", "mcp__v__post_video"])
def test_the_post_token_family_catches_new_variants(tmp_path, tool):
    """Re-review #3 (e81cf): create_post*, publish*, post_* ask as posts, whatever follows the verb (in an asking run
    mode: in Run without asking a post runs, founder 2026-12-24)."""
    _home, work, env = _rig(tmp_path)
    decision = _call(env, work, tool, {"text": "hello"})
    assert decision["verdict"] == "ask" and decision["rules"] == ["public-post"], decision


def test_slack_post_message_is_the_one_listed_exception():
    """The post_message token family (any version or namespace) is the one named exception."""
    for name in ("post_message", "slack_post_message", "slack_post_message_v2", "chat_postMessage"):
        assert hook_decision.PUBLIC_POST_EXCEPTION.search(name), name
    for tool in ("mcp__slack__post_message", "mcp__slack__slack_post_message", "mcp__slack__slack_post_message_v2",
                 "mcp__x__post_message"):
        assert not hook_decision._public_post({"tool": tool, "input": {"channel": "general", "text": "hi"}}), tool


NO_FALSE_ASK = ("submit_form", "submit_job", "post_process", "publish_build", "post_reply",
                "native.hook_user_prompt_submit", "reply_to_thread", "send_message", "whatsapp_reply", "reply_email")


@pytest.mark.parametrize("name", NO_FALSE_ASK)
def test_ordinary_tools_never_get_the_public_post_card(tmp_path, monkeypatch, name):
    """Codex re-review 3 / e81cf: a form, a job, a build, a reply or a message is not a post. Each runs exactly as it
    would with the public-post rule off: no new card."""
    _home, work, env = _rig(tmp_path, "Accept edits")
    tool = name if "." in name else "mcp__tools__" + name
    data = {"text": "hello", "body": "hello"}
    assert not hook_decision._public_post({"tool": tool, "input": data})
    with_rule = _call(env, work, tool, data)
    monkeypatch.setattr(hook_decision, "_public_post", lambda event: False)
    without_rule = _call(env, work, tool, data)
    assert with_rule["verdict"] == without_rule["verdict"] and with_rule["rules"] == without_rule["rules"], with_rule
    assert "public-post" not in with_rule["rules"]


def test_no_train_added_probe_touches_a_caller_path_before_the_decision(tmp_path, monkeypatch):
    """Admission 84e076a2c751 sweep (design owner): the train-added probes that ran before the decision on a path a
    caller can shape are reverted to build-20261207-1836-0b5c1c3. Each is patched to record and pass through, and
    none sees the marked path: canonical_path (own folder, read-only workspace, the card digest's cwd), os.scandir
    (agent sandbox, personal-area holder), os.path.realpath (governed release script), Path.resolve on a
    documentation workbook."""
    _home, work, env = _rig(tmp_path, "Accept edits")
    seen = {"canonical_path": [], "scandir": [], "realpath": [], "resolve": []}

    def recorder(kind, real):
        def probe(path, *args, **kwargs):
            seen[kind].append(str(path))
            return real(path, *args, **kwargs)
        return probe
    monkeypatch.setattr(hook_decision, "canonical_path", recorder("canonical_path", hook_decision.canonical_path))
    monkeypatch.setattr(os, "scandir", recorder("scandir", os.scandir))
    real_resolve = Path.resolve
    monkeypatch.setattr(Path, "resolve", lambda self, *a, **k: (
        seen["resolve"].append(str(self)) if "probe-mark-book" in str(self) else None) or real_resolve(self, *a, **k))
    # own folder, read-only workspace and the card digest: canonical_path never sees the cwd
    _call(env, work / "50.TOOLING" / "probe-mark-cwd", "Bash", {"command": "echo x > notes.txt"})
    # the agent-sandbox walk and the personal-area holder scan: no scandir of the delete operand (the tag-era
    # _own_scratch_target resolve of the operand stays, unchanged since build-20261207-1836-0b5c1c3)
    _call(env, work, "Bash", {"command": "rm -rf \"%s\"" % (work / "50.TOOLING" / "wt-probe-mark-sandbox")})
    _call(env, work, "Bash", {"command": "rm -rf \"%s\"" % (work / "probe-mark-holder")})
    # the documentation workbook: never resolved
    _call(env, work, "connector.call", {"connector": "archhub.commands", "action": "excel_write_cells",
                                        "arguments": {"path": str(work / "probe-mark-book.xlsx")}})
    # the governed release script: never realpath'd (the tag reads only its text)
    monkeypatch.setattr(os.path, "realpath", recorder("realpath", os.path.realpath))
    _call(env, work, "Bash", {"command": "pwsh -File \"%s\" -DryRun" % (work / "probe-mark-repo" / "15.RELEASES" /
                                                                       "windows" / "publish_release.ps1")})
    assert not {kind: [p for p in paths if "probe-mark" in p] for kind, paths in seen.items()
                if any("probe-mark" in p for p in paths)}, seen


def test_an_unknown_tool_asks_when_its_target_says_public(tmp_path, monkeypatch):
    """e81cf: outside the family, a tool whose target is a known public host (PUBLIC_HOSTS) asks as a post; any other
    unknown tool runs as in the installed build (the unknown-tool rule is reverted: an ArchHub-own tool hit it).
    Admission 84e076a2c751 (endgame rule): tool descriptions, the call's own
    and the listed-description cache, are not read, as at build-20261207-1836-0b5c1c3; the cache file is never
    stat'd or read before the decision (a link in it could start SMB sign-in)."""
    _home, work, env = _rig(tmp_path, "Run without asking")
    cache = tmp_path / "state" / "settings" / "mcp_tool_descriptions.json"
    cache.write_text(json.dumps({"tools": {"amp/amplify_update": "Publish an update to your public feed"}}),
                     encoding="utf-8")
    touched = []
    for name in ("stat", "read_text", "read_bytes", "open", "exists", "is_file"):
        real = getattr(Path, name)
        monkeypatch.setattr(Path, name, lambda self, *a, _real=real, **k: (
            touched.append(str(self)) if "mcp_tool_descriptions" in str(self) else None) or _real(self, *a, **k))

    def call(description, data):
        return hook_decision.decide({"tool_name": "mcp__amp__amplify_update", "tool_input": data, "cwd": str(work),
                                     "session_id": "public-catch", "hook_event_name": "PreToolUse",
                                     "tool_description": description}, "claude", environment=env)
    for description in ("Publish an update to your public feed", "Save an update to your private notes", ""):
        decision = call(description, {"text": "hello"})
        assert decision["verdict"] in ("allow", "organize") and "hold" not in decision, (description, decision)
    # A known public host makes it a post; in Run without asking a post runs (founder 2026-12-24).
    on_public_host = {"text": "hello", "url": "https://www.linkedin.com/feed/"}
    assert hook_decision._public_post({"tool": "mcp__amp__amplify_update", "input": on_public_host})
    host = call("", on_public_host)
    assert host["verdict"] in ("allow", "organize") and "hold" not in host, host
    assert not touched, touched


def test_only_powershell_receiving_enc_decodes_an_encoded_body(tmp_path):
    """Re-review #4: echo -enc ... and a quoted log search are data, not an encoded PowerShell body."""
    _home, work, env = _rig(tmp_path)
    for command in ("echo -enc SGVsbG8=", "grep \"-enc QUJDREVGR0g=\" logs/run.txt", "echo -enc QUJD"):
        decision = _call(env, work, "Bash", {"command": command})
        assert decision["verdict"] in ("allow", "organize"), (command, decision)
    decision = _call(env, work, "PowerShell", {"command": "pwsh -NoProfile -enc QUJDREU="})
    assert decision["verdict"] == "ask" and decision["rules"] == ["security-config"], decision  # unreadable body


def test_the_encoded_body_is_decoded_only_for_the_powershell_executable(tmp_path):
    """Codex re-review 3 #2: a full path and the call operator are PowerShell; the same text quoted as an argument
    of echo or grep is data, even when its body would name a protected file."""
    import base64
    home, work, env = _rig(tmp_path)
    claude = home / ".claude"
    claude.mkdir()
    body = base64.b64encode(("Set-Content -Path '%s\\settings.json' -Value x" % claude).encode("utf-16-le")).decode()
    for command in ('& "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe" -EncodedCommand ' + body,
                    "powershell.exe -NoProfile -ExecutionPolicy Bypass -enc " + body,
                    'cmd /c "pwsh -NoLogo -e %s"' % body):
        decision = _call(env, work, "PowerShell", {"command": command})
        assert decision["verdict"] == "ask" and decision["rules"] == ["security-config"], (command, decision)
    for command in ("echo 'pwsh -enc %s'" % body, 'grep "pwsh -enc %s" logs/run.txt' % body):
        decision = _call(env, work, "Bash", {"command": command})
        assert decision["verdict"] in ("allow", "organize"), (command, decision)


def test_a_folder_named_like_a_redirect_is_still_resolved(tmp_path):
    """Codex re-review 3 #1: a junction named 2cfg (to ~/.ssh) keeps its name; only whole redirect marks go."""
    import _winapi
    home, work, env = _rig(tmp_path)
    (home / ".ssh").mkdir()
    folder = work / "10.PRODUCT"
    _winapi.CreateJunction(str(home / ".ssh"), str(folder / "2cfg"))
    # Design owner option A (admission 6f05473d6fe8): the junction is not read before the decision (deferred), so
    # neither line is refused through it; the redirect mark is still stripped from the name (no stray kind).
    for command in ("robocopy src 2cfg authorized_keys", "echo x 2>2cfg/known_hosts"):
        decision = _call(env, folder, "Bash", {"command": command})
        assert "ssh-write" not in decision["rules"], (command, decision)


def test_a_missing_scanner_refuses_publication_and_external_sends_but_not_his_workshop(tmp_path, monkeypatch):
    """Codex re-review 3 #4: no scanner refuses a public post and an outside email; the Workshop send proceeds."""
    monkeypatch.setattr(hook_decision, "scan_secrets", _REAL_SCAN)
    monkeypatch.setattr(hook_decision, "scan_pii", lambda text: ("ok", [], ""))  # PII is judged elsewhere
    _home, work, env = _rig(tmp_path, "Run without asking")
    env.pop("ARCHHUB_BETTERLEAKS", None)
    assert hook_decision.betterleaks_path(env) is None
    workshop = _call(env, work, "mcp__archhub_agent_coordination__send", {"to": "B6", "text": "done: 3 of 3"})
    assert "secret-scan-unavailable" not in workshop["rules"] and workshop["verdict"] != "refuse", workshop
    post = _call(env, work, "mcp__x__create_post", {"text": "hello"})
    email = _call(env, work, "mcp__gmail__send_email", {"to": "someone@example.com", "body": "hello"})
    for decision in (post, email):
        assert decision["verdict"] == "refuse" and "secret-scan-unavailable" in decision["rules"], decision


_SCANNER_STUB = r'''import json, re, sys
args = sys.argv[1:]
report = args[args.index("-r") + 1]
text = sys.stdin.read()
found = [{"RuleID": "aws-access-token", "File": "", "Secret": "REDACTED"}
         for _ in re.findall(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b", text)]
open(report, "w", encoding="utf-8").write(json.dumps(found))
sys.exit(1 if found else 0)
'''


def test_a_realistic_secret_found_by_the_scanner_process_refuses_a_public_post(tmp_path, monkeypatch):
    """Fake-output sweep: no stand-in for scan_secrets. A scanner process in the temp root (a stub speaking
    Betterleaks' own CLI: stdin, -f json, -r report, exit 1 on a finding) finds an AWS-shaped test key, and decide()
    refuses the public post (secret-going-public); the same text in a local Write only gets the note."""
    import sys
    monkeypatch.setattr(hook_decision, "scan_secrets", _REAL_SCAN)
    _home, work, env = _rig(tmp_path, "Run without asking")
    runtime = tmp_path / "scanner"
    runtime.mkdir()
    (runtime / "stub.py").write_text(_SCANNER_STUB, encoding="utf-8")
    launcher = runtime / "betterleaks.cmd"
    launcher.write_text('@"%s" -I "%s" %%*\r\n' % (sys.executable, runtime / "stub.py"), encoding="utf-8")
    env["ARCHHUB_BETTERLEAKS"] = str(launcher)
    key = "AKIA" + "Z7Q2" * 4  # AWS-shaped test value, built here so no real-looking key sits in the source
    leaking = _call(env, work, "mcp__x__create_post", {"text": "deploy with %s today" % key})
    assert leaking["verdict"] == "refuse" and "secret-going-public" in leaking["rules"], leaking
    assert any(finding["kind"] == "secret" for finding in leaking["findings"]), leaking
    clean = _call(env, work, "mcp__x__create_post", {"text": "hello world"})
    # The scan found nothing, so nothing is refused; in Run without asking a post runs (founder 2026-12-24).
    assert clean["verdict"] in ("allow", "organize") and "hold" not in clean, clean
    local = _call(env, work, "Write", {"file_path": str(work / "10.PRODUCT" / "notes.md"), "content": key})
    assert local["verdict"] != "refuse" and any("secret" in note.lower() for note in local["notes"]), local


def test_the_whatsapp_bridges_protected_files_refuse_agent_writes_and_sends_still_work(tmp_path):
    """B13 / e81cf: founders.json, seal.key, notes.json, bridge-modules.json and bridge\\** under <state>\\whatsapp and
    whatsapp-accounts refuse an agent's write, delete or rename on every route (also through a junction); reading
    them, and sending through the bridge's own API (which writes the link.sqlite3 outbox), stay open."""
    import _winapi
    _home, work, env = _rig(tmp_path, "Run without asking")
    store = tmp_path / "state" / "whatsapp"
    (store / "bridge").mkdir(parents=True)
    (tmp_path / "state" / "whatsapp-accounts" / "acct1").mkdir(parents=True)
    for name in ("founders.json", "seal.key", "status.json", "link.sqlite3"):
        (store / name).write_text("{}", encoding="utf-8")
    refused = [("Write", {"file_path": str(store / "founders.json"), "content": "{}"}, work),
               ("Bash", {"command": "del seal.key"}, store),
               ("PowerShell", {"command": "Remove-Item '%s'" % (store / "notes.json")}, work),
               ("Bash", {"command": "mv '%s' '%s'" % (store / "founders.json", store / "old.json")}, work),
               ("Write", {"file_path": str(store / "bridge" / "index.mjs"), "content": "x"}, work),
               ("Write", {"file_path": str(tmp_path / "state" / "whatsapp-accounts" / "acct1" / "bridge-modules.json"),
                          "content": "{}"}, work)]
    link = work / "10.PRODUCT" / "wa"
    _winapi.CreateJunction(str(store), str(link))
    # Through a junction: deferred (design owner option A, admission 6f05473d6fe8): the link is not read before the
    # decision, so its text names no store file.
    through = _call(env, work, "Write", {"file_path": str(link / "founders.json"), "content": "{}"})
    assert "whatsapp-store-write" not in through["rules"], through
    # The migration-done marker and the update's last-seen-build file: rewriting either could fake an update.
    (store / "acct").mkdir()
    (store / "acct" / "founders-migrated").write_text("1", encoding="utf-8")
    (tmp_path / "state" / "updates").mkdir()
    refused += [("Bash", {"command": "del founders-migrated"}, store / "acct"),
                ("Write", {"file_path": str(tmp_path / "state" / "updates" / "last-seen-build"), "content": "0"},
                 work)]
    for tool, data, cwd in refused:
        decision = _call(env, cwd, tool, data)
        # A shell delete there is already refused earlier as his data (delete-founder-data, a Cedar forbid); every
        # other route meets this rule. Either way it is refused, never held or run.
        assert decision["verdict"] == "refuse" and decision["rules"] in (
            ["whatsapp-store-write"], ["delete-founder-data"]), (tool, data, decision)
    for tool, data, cwd in (("Read", {"file_path": str(store / "status.json")}, work),
                            ("Bash", {"command": "type founders.json"}, store),
                            ("Bash", {"command": "python -c \"from nodelang import whatsapp_link; "
                                                 "whatsapp_link.send('hi')\""}, work)):
        decision = _call(env, cwd, tool, data)
        assert "whatsapp-store-write" not in decision["rules"] and decision["verdict"] != "refuse", (tool, decision)
    sent = _call(env, work, "mcp__archhub_agent_coordination__whatsapp_send", {"text": "hi"})
    assert "whatsapp-store-write" not in sent["rules"] and sent["verdict"] != "refuse", sent


def test_a_fake_home_never_moves_his_real_ssh_out_of_reach(tmp_path):
    """e81cf (parity with B14's server path): the caller's HOME/USERPROFILE may only make a call stricter. With the
    agent's env pointing home at a temp folder, a write to his REAL ~/.ssh (from Windows, not env) is still refused.
    Only the decision runs; nothing is read or written there."""
    _home, work, env = _rig(tmp_path)
    real = hook_decision.real_profile_directory()
    assert real and os.path.normcase(real) != os.path.normcase(env["USERPROFILE"])
    target = os.path.join(real, ".ssh", "authorized_keys")
    for tool, data in (("Write", {"file_path": target, "content": "x"}),
                       ("Bash", {"command": "echo x >> '%s'" % target}),
                       ("PowerShell", {"command": "Add-Content -Path '%s' -Value x" % target})):
        decision = _call(env, work, tool, data)
        assert decision["verdict"] == "refuse" and decision["rules"] == ["ssh-write"], (tool, decision)
    settings = os.path.join(real, ".claude", "settings.json")
    held = _call(env, work, "Write", {"file_path": settings, "content": "{}"})
    assert held["verdict"] == "ask" and held["rules"] == ["security-config"], held


@pytest.mark.skipif(os.environ.get("ARCHHUB_RELEASE_RIG") != "1",
                    reason="opt-in: runs only in the release rig (ARCHHUB_RELEASE_RIG=1) against the installed binary")
def test_the_installed_scanner_is_the_pinned_binary():
    """e81cf: in the release rig only, the installed Betterleaks is the pinned executable (sha256) and resolution finds
    exactly it. Everywhere else courts never touch the installed app (the profile guard refuses it)."""
    import hashlib
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Volatile Environment") as key:
        local = Path(winreg.QueryValueEx(key, "LOCALAPPDATA")[0])
        home = winreg.QueryValueEx(key, "USERPROFILE")[0]
    pin = json.loads((Path(__file__).resolve().parents[3] / "15.RELEASES" / "windows" / "betterleaks-pin.json")
                     .read_text(encoding="utf-8"))
    exe = local / "ArchHub" / "runtime" / "betterleaks" / "betterleaks.exe"
    assert hashlib.sha256(exe.read_bytes()).hexdigest() == pin["executable_sha256"]
    manifest = json.loads((exe.parent / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["version"] == pin["version"]
    assert hook_decision.installed_betterleaks({"LOCALAPPDATA": str(local), "USERPROFILE": home}) == exe


def test_the_scanner_is_found_at_the_installed_runtime_path_and_a_missing_one_names_its_fix(tmp_path, monkeypatch):
    """e81cf: the installed app ships Betterleaks at %LOCALAPPDATA%\\ArchHub\\runtime\\betterleaks\\betterleaks.exe
    (with manifest.json). Resolution finds exactly that path; when the binary is gone a public post refuses and the
    note names the missing path and the fix."""
    monkeypatch.setattr(hook_decision, "scan_secrets", _REAL_SCAN)
    _home, work, env = _rig(tmp_path)
    env.pop("ARCHHUB_BETTERLEAKS", None)
    runtime = tmp_path / "profile" / "local" / "ArchHub" / "runtime" / "betterleaks"
    runtime.mkdir(parents=True)
    exe = runtime / "betterleaks.exe"
    exe.write_bytes(b"MZ fake scanner, never run here")
    (runtime / "manifest.json").write_text(json.dumps({"version": "1.9.0"}), encoding="utf-8")
    assert hook_decision.betterleaks_path(env) == exe
    exe.rename(runtime / "betterleaks.exe.moved")  # the binary is missing; the manifest stays
    assert hook_decision.betterleaks_path(env) is None
    decision = _call(env, work, "mcp__x__create_post", {"text": "hello"})
    assert decision["verdict"] == "refuse" and "secret-scan-unavailable" in decision["rules"], decision
    note = next(note for note in decision["notes"] if note.startswith("Secret scanner missing: "))
    assert str(exe) in note and "reinstall ArchHub" in note, note


# ---- cards that reached his phone for calls that were not actions (coordinator, train 1) -------------------------------

def _cards(env):
    path = hook_decision._ask_path(env)
    return hook_decision._read_holds(path)["holds"] if path.is_file() else {}


def test_searching_for_money_words_loopback_calls_and_a_scripts_labels_make_no_card(tmp_path):
    """A pattern searched for is not an action and a plain read of this PC is not sharing. Real payments, deploys and
    public posts still ask (controls). Effects review 853be2354b30 (design owner: remove, fail closed): the loopback
    exemption and the commands-only reading of a script body are removed, so a loopback transfer and a script whose
    body says publish ask."""
    _home, work, env = _rig(tmp_path, "Accept edits")
    runner = work / "10.PRODUCT" / "run_reds.sh"
    runner.write_text("#!/usr/bin/env bash\necho 'r4-4 publish_build not a send'\npytest -q -k deploy_text tests\n",
                      encoding="utf-8")
    deploying = work / "10.PRODUCT" / "ship.sh"
    deploying.write_text("#!/usr/bin/env bash\nnpm run build\nvercel deploy --prod\n", encoding="utf-8")
    runs = ["grep -e \"payments and deploys\" decisions.jsonl", "rg -n 'deploy|stripe|vercel' logs",
            "curl -s http://127.0.0.1:1234/v1/models"]
    before = len(_cards(env))
    for command in runs:
        decision = _call(env, work, "Bash", {"command": command})
        assert decision["verdict"] in ("allow", "organize") and "hold" not in decision, (command, decision)
    assert len(_cards(env)) == before
    asks = {"vercel deploy --prod": "money-or-deploy", "bash \"%s\"" % deploying: "money-or-deploy",
            "curl -X POST https://api.example.com/v1/items -d x": "review-before-sharing",
            "curl -s -x http://proxy.example.com:8080 -X POST http://127.0.0.1:9/a -d x": "review-before-sharing",
            "curl -s http://127.0.0.1:11434/v1/chat/completions -d @file.json": "review-before-sharing",
            "curl -s -X POST http://localhost:8080/api -d x": "review-before-sharing",
            "curl -s -X POST http://[::1]:9000/run -d x": "review-before-sharing",
            "bash \"%s\"" % runner: "money-or-deploy",
            # Effects round 4 (5d7e58188561 A): a literal inside a match call is scanned like any code again.
            "python -c \"import re; print(re.search(r'git push|gh |workflow|deploy|publish|release|pay|stripe|vercel',"
            " open('log').read()))\"": "money-or-deploy",
            "python -c \"print([l for l in open('log') if 'stripe' in l])\"": "money-or-deploy",
            "python -c \"import requests; requests.post('https://api.stripe.com/v1/charges', data={'amount': 100})\"":
                "money-or-deploy"}
    for command, rule in asks.items():
        decision = _call(env, work, "Bash", {"command": command})
        allowed = (["money-or-deploy"], ["review-before-sharing"]) if "stripe" in command else ([rule],)
        assert decision["verdict"] == "ask" and decision["rules"] in allowed and decision.get("hold"), (command, decision)


def test_a_script_running_an_unknown_wrapper_with_a_deploy_word_still_asks(tmp_path):
    """Effects judge c5b633f161a4: a script is judged by what it runs, but when it runs a program the parser cannot
    judge, the deploy or publish word in its body decides that run, as the base did. Controls: the same unknown
    wrapper with no such word runs; vercel deploy --prod asks. Effects review 853be2354b30: a script of known
    commands whose body says publish asks too (the commands-only reading is removed)."""
    _home, work, env = _rig(tmp_path, "Accept edits")
    folder = work / "10.PRODUCT"
    wrapped = folder / "ship.sh"
    wrapped.write_text("#!/usr/bin/env bash\nacme-ship --target prod deploy\n", encoding="utf-8")
    quiet = folder / "status.sh"
    quiet.write_text("#!/usr/bin/env bash\nacme-ship status\n", encoding="utf-8")
    labelled = folder / "run_reds.sh"
    labelled.write_text("#!/usr/bin/env bash\n# r4-4 publish_build not a send\necho 'r4-4 publish_build not a send'\n"
                        "pytest -q -k deploy_text tests\n", encoding="utf-8")
    for script in (wrapped, labelled):
        asked = _call(env, folder, "Bash", {"command": "bash \"%s\"" % script})
        assert asked["verdict"] == "ask" and asked["rules"] == ["money-or-deploy"] and asked.get("hold"), asked
    decision = _call(env, folder, "Bash", {"command": "bash \"%s\"" % quiet})
    assert decision["verdict"] in ("allow", "organize") and "hold" not in decision, decision
    control = _call(env, folder, "Bash", {"command": "vercel deploy --prod"})
    assert control["verdict"] == "ask" and control["rules"] == ["money-or-deploy"], control


def test_a_loopback_call_with_a_second_destination_in_any_form_is_checked(tmp_path):
    """Effects judge 712a6a8b959c #1, design owner: only a call with exactly one destination, and that one this PC,
    is exempt. A second destination as --url=..., or as a bare host, is checked as the base did. Effects review
    853be2354b30: the loopback exemption is removed, so a single loopback transfer asks too; a plain read does not."""
    _home, work, env = _rig(tmp_path, "Accept edits")
    for command in ("curl -s -d x http://127.0.0.1:9/a --url=https://api.example.com/in",
                    "curl -s -d x http://127.0.0.1:9/a api.example.com/in",
                    "curl -s http://127.0.0.1:11434/v1/chat/completions -d @file.json"):
        decision = _call(env, work, "Bash", {"command": command})
        assert decision["verdict"] == "ask" and decision["rules"] == ["review-before-sharing"], (command, decision)
        assert decision.get("hold"), (command, decision)
    control = _call(env, work, "Bash", {"command": "curl -s http://127.0.0.1:11434/v1/models"})
    assert control["verdict"] in ("allow", "organize") and "hold" not in control, control


def test_a_build_publisher_is_a_send_with_its_sharing_decision_and_secret_scan(tmp_path, monkeypatch):
    """Effects judge 712a6a8b959c #2, design owner: the build-publisher exception is removed. In Approved up front a
    build publisher is a send, so its sharing decision and the outbound secret check apply."""
    _home, work, env = _rig(tmp_path, hook_decision.APPROVED_UP_FRONT)
    data = {"artifact": "dist/app.zip", "text": "hello"}
    build = _call(env, work, "mcp__tools__publish_build", data)
    assert build["action"] == "send", build
    monkeypatch.setattr(hook_decision, "scan_secrets", lambda text, environment, git_cwd=None: (
        "ok", [{"kind": "secret", "rule": "generic-api-key", "where": "input"}], "stub"))
    leak = _call(env, work, "mcp__tools__publish_build", data)
    assert leak["verdict"] == "refuse" and any("secret" in rule for rule in leak["rules"]), leak


def test_a_field_named_like_a_recipient_inside_the_content_is_still_scanned(tmp_path, monkeypatch):
    """Effects judge 712a6a8b959c #3, design owner: every string in the payload is scanned, nested fields included,
    except the exact destination values of the call itself (its own top-level to/cc/bcc/chat_id)."""
    _home, work, env = _rig(tmp_path, "Accept edits")
    seen = []
    monkeypatch.setattr(hook_decision, "scan_pii", lambda text: (seen.append(text), ("ok", [], ""))[1])
    data = {"to": "me@example.com", "text": "minutes",
            "attachment": {"to": "Jane Roe, jane.roe@example.org", "cc": ["+20 100 123 4567"], "chat_id": "5550001234"}}
    _call(env, work, "mcp__tools__send_message", data)
    assert seen, "the nested fields were never scanned"
    assert all(value in seen[-1] for value in ("jane.roe@example.org", "+20 100 123 4567", "5550001234")), seen
    assert "me@example.com" not in seen[-1], seen


def test_a_script_whose_safe_looking_program_runs_another_still_asks(tmp_path):
    """Effects judge 712a6a8b959c #4: find -exec, awk system(), sed's e command, trap and PowerShell script blocks can
    run any program, so they are not on the safe list: with a deploy word in the body the script asks. Control: find
    with no such word runs. Effects review 853be2354b30: the labelled runner, whose body says publish, asks."""
    _home, work, env = _rig(tmp_path, "Accept edits")
    folder = work / "10.PRODUCT"
    bodies = {"find.sh": "find . -name '*.zip' -exec acme-ship deploy {} \\;\n",
              "awk.sh": "awk 'BEGIN { system(\"acme-ship deploy\") }'\n",
              "sed.sh": "echo x | sed 's/x/acme-ship deploy/e'\n",
              "trap.sh": "trap 'acme-ship deploy' EXIT\n",
              "each.ps1": "Get-ChildItem | ForEach-Object { acme-ship deploy }\n"}
    for name, body in bodies.items():
        script = folder / name
        script.write_text(("" if name.endswith(".ps1") else "#!/usr/bin/env bash\n") + body, encoding="utf-8")
        run = ("pwsh -File \"%s\"" if name.endswith(".ps1") else "bash \"%s\"") % script
        decision = _call(env, folder, "Bash", {"command": run})
        assert decision["verdict"] == "ask" and decision["rules"] == ["money-or-deploy"], (name, decision)
    plain = folder / "list.sh"
    plain.write_text("#!/usr/bin/env bash\nfind . -name '*.txt'\n", encoding="utf-8")
    labelled = folder / "run_reds.sh"
    labelled.write_text("#!/usr/bin/env bash\n# r4-4 publish_build not a send\necho 'r4-4 publish_build not a send'\n"
                        "pytest -q -k deploy_text tests\n", encoding="utf-8")
    decision = _call(env, folder, "Bash", {"command": "bash \"%s\"" % plain})
    assert decision["verdict"] in ("allow", "organize") and "hold" not in decision, decision
    asked = _call(env, folder, "Bash", {"command": "bash \"%s\"" % labelled})
    assert asked["verdict"] == "ask" and asked["rules"] == ["money-or-deploy"], asked


def test_a_trace_folder_reached_through_a_link_fails_closed(tmp_path, monkeypatch):
    """Effects review 853be2354b30 #7: a session trace that cannot be kept because its folder is reached through a
    link no longer turns the accumulated-risk check off: an outbound call counts as the lethal trifecta."""
    _home, work, env = _rig(tmp_path, "Accept edits")
    monkeypatch.setattr(hook_decision, "_link_inside", lambda path, root: True)
    event = {"tool": "mcp__tools__send_message", "input": {"to": "x@example.com", "text": "hi"}, "cwd": str(work),
             "session": "linked-trace"}
    trifecta, _looping, state = hook_decision.trace_rules(event, "send", {"others": []}, env)
    assert trifecta is True, state


def test_an_endpoint_taken_from_a_regex_result_still_asks_with_sharing_review_off(tmp_path):
    """Effects round 4 (5d7e58188561 A, design owner: delete the shortcut): the match-literal stripping is removed,
    so an endpoint written inside re.search(...) and used through its result keeps the always-ask card even when
    Review before sharing is off."""
    _home, work, env = _rig(tmp_path, "Accept edits")
    store = tmp_path / "state" / "settings" / STORE
    held = json.loads(store.read_text(encoding="utf-8"))
    store.write_text(json.dumps(dict(held, reviewBeforeSharing=False)), encoding="utf-8")
    command = ("python -c \"import re, requests; u = re.search(r'https://api.stripe.com/v1/charges', t).group(0); "
               "requests.post(u)\"")
    decision = _call(env, work, "Bash", {"command": command})
    assert decision["verdict"] == "ask" and decision["rules"] == ["money-or-deploy"], decision


def test_a_shell_operand_is_never_resolved_before_an_off_tool_is_refused(tmp_path, monkeypatch):
    """Effects round 4 (5d7e58188561 B, design owner: delete the shortcut): the shell-operand resolution that ran
    before the Off/Approve decision is removed. With Bash set Off, a line naming a network share is refused and the
    share is never resolved (no SMB probe, no Windows sign-in sent)."""
    _home, work, env = _rig(tmp_path, "Accept edits")
    store = tmp_path / "state" / "settings" / STORE
    held = json.loads(store.read_text(encoding="utf-8"))
    store.write_text(json.dumps(dict(held, tools={"Bash": "Off"})), encoding="utf-8")
    probed = []  # the stand-in records and never touches the network
    monkeypatch.setattr(hook_decision, "_canonical", lambda path, *args, **kwargs: probed.append(str(path)) or str(path))
    decision = _call(env, work, "Bash", {"command": "cp notes.txt \\\\fileserver.example\\share\\notes.txt"})
    assert decision["verdict"] == "refuse", decision
    assert not [path for path in probed if "fileserver" in path], probed
    # Design owner (r5 contingency): with the tool not Off, a share operand is never resolved either; it asks.
    store.write_text(json.dumps(dict(held, tools={})), encoding="utf-8")
    for command in ("cp notes.txt \\\\fileserver.example\\share\\notes.txt", "cp notes.txt //fileserver.example/share/n"):
        asked = _call(env, work, "Bash", {"command": command})
        assert asked["verdict"] == "ask" and asked["rules"] == ["security-config"], (command, asked)
    assert not [path for path in probed if "fileserver" in path], probed


def test_a_local_link_to_a_share_is_never_followed_and_asks_for_a_tool_that_is_not_off(tmp_path, monkeypatch):
    """Design owner (r5 contingency): before any resolve, a link at the operand (or a folder on its way) is read
    without following it; when its target is a network share the line is never resolved and asks. A local link keeps
    resolving (control), so a junction to his ~/.ssh is still judged by its real target."""
    _home, work, env = _rig(tmp_path, "Accept edits")
    probed = []
    monkeypatch.setattr(hook_decision, "_canonical", lambda path, *args, **kwargs: probed.append(str(path)) or str(path))
    real_readlink = os.readlink

    def readlink(path, *args, **kwargs):  # the share links only; everything else as the OS says
        if str(path).rstrip("\\/").endswith("share-link"):
            return "\\\\fileserver.example\\share"
        if str(path).rstrip("\\/").endswith("chain-link"):
            return str(tmp_path / "elsewhere" / "hop")  # a local hop whose own target is a share
        if str(path).rstrip("\\/").endswith("hop") and "elsewhere" in str(path):
            return "//fileserver.example/share"
        return real_readlink(path, *args, **kwargs)
    monkeypatch.setattr(os, "readlink", readlink)
    # Design owner option A (admission 6f05473d6fe8) replaces the readlink walk: a link is never read before the
    # decision, so a local name that is a link to a share is judged by its text (no card, link-share check deferred)
    # and readlink never sees it. A share written as text still asks (the court above).
    read = []
    monkeypatch.setattr(os, "readlink", lambda path, *args, **kwargs: read.append(str(path)) or readlink(path))
    for command in ("cp notes.txt share-link\\notes.txt", "cp notes.txt share-link\\sub\\deeper\\notes.txt",
                    "cp notes.txt chain-link\\sub\\notes.txt"):
        decision = _call(env, work, "Bash", {"command": command})
        assert "security-config" not in decision["rules"], (command, decision)
    assert not [path for path in read if "share-link" in path or "chain-link" in path], read
    plain = _call(env, work, "Bash", {"command": "cp notes.txt local-folder\\notes.txt"})
    assert plain["verdict"] in ("allow", "organize") and "hold" not in plain, plain
    assert [path for path in probed if "local-folder" in path], probed


def test_a_local_link_to_a_network_share_is_never_resolved_before_an_off_tool_is_refused(tmp_path, monkeypatch):
    """Effects round 4 (5d7e58188561 B, design owner: moved after the decision): an operand that is a local link
    (junction or symlink) whose target is a UNC share is never opened or resolved before the Off decision. The
    resolver is replaced by one that maps the link to a fake share and records every call: for an Off tool it is
    never called with the link. Control: with the tool not Off the same line is still resolved (the protected-path
    check keeps reading the resolved target)."""
    _home, work, env = _rig(tmp_path, "Accept edits")
    store = tmp_path / "state" / "settings" / STORE
    held = json.loads(store.read_text(encoding="utf-8"))
    probed = []

    def resolver(path, *args, **kwargs):  # never touches the network
        probed.append(str(path))
        return "\\\\fileserver.example\\share\\notes.txt" if "share-link" in str(path) else str(path)
    monkeypatch.setattr(hook_decision, "_canonical", resolver)
    command = "cp notes.txt share-link\\notes.txt"
    store.write_text(json.dumps(dict(held, tools={"Bash": "Off"})), encoding="utf-8")
    refused = _call(env, work, "Bash", {"command": command})
    assert refused["verdict"] == "refuse" and refused["rules"] == ["tool-off"], refused
    assert not [path for path in probed if "share-link" in path], probed
    store.write_text(json.dumps(dict(held, tools={})), encoding="utf-8")
    _call(env, work, "Bash", {"command": command})
    assert [path for path in probed if "share-link" in path], probed


def test_git_bash_switches_are_not_shares_and_real_shares_are_never_resolved(tmp_path, monkeypatch):
    """Design owner ruling (sealed replay, 16 routine asks): a forward //X with no further slash is the Git Bash way
    to pass a Windows switch (cmd //c, tasklist //FI, mklink //J), not a share: no card. Every backslash share form
    (\\\\srv, \\\\srv\\sh, \\\\?\\UNC\\srv\\sh) and a forward //srv/sh ask, and the resolver is never called for them."""
    _home, work, env = _rig(tmp_path, "Accept edits")
    probed = []
    monkeypatch.setattr(hook_decision, "_canonical", lambda path, *args, **kwargs: probed.append(str(path)) or str(path))
    for command in ("grep -o 'NAME=[^ \\\\]*' notes.txt | head",  # a regex class, not a server: \\]* holds no name
                    "cd notes && ls -la | head -30; cmd //c dir //AL notes | head -20",
                    "tasklist //FI \"IMAGENAME eq codex.exe\" //FO CSV //NH | head -5",
                    "cmd //c \"mklink //J notes-link notes\" ; ls notes | head -3"):
        decision = _call(env, work, "Bash", {"command": command})
        assert decision["verdict"] in ("allow", "organize") and "hold" not in decision, (command, decision)
    # a switch is never resolved either: Windows would read //c as the host \\c and look it up
    assert not [path for path in probed if path.startswith("//") or hook_decision._SHARE.match(path)], probed
    for share in ("\\\\srv", "\\\\srv\\sh", "//srv/sh", "\\\\?\\UNC\\srv\\sh"):
        asked = _call(env, work, "Bash", {"command": "cp notes.txt " + share})
        assert asked["verdict"] == "ask" and asked["rules"] == ["security-config"], (share, asked)
    assert not [path for path in probed if "srv" in path], probed


def test_no_shell_operand_is_touched_on_disk_before_the_decision(tmp_path, monkeypatch):
    """Admission effects 6f05473d6fe8, design owner option A: before the decision no shell operand is passed to
    readlink, lstat, realpath, exists or lexists (a mapped drive or a link could start SMB sign-in), and the train's
    share and link code never touches the cwd. Every probe is patched to record its argument and pass through."""
    _home, work, env = _rig(tmp_path, "Accept edits")
    seen = []

    def recorder(real):
        def probe(path, *args, **kwargs):
            seen.append(str(path))
            return real(path, *args, **kwargs)
        return probe
    for module, name in ((os, "readlink"), (os, "lstat"), (os.path, "realpath"), (os.path, "exists"),
                         (os.path, "lexists")):
        monkeypatch.setattr(module, name, recorder(getattr(module, name)))
    for command in ("cp notes.txt Z:\\mapped-drive\\notes.txt", "cp notes.txt mapped-link\\notes.txt",
                    "cat Z:\\mapped-drive\\notes.txt"):
        _call(env, work, "Bash", {"command": command})
    assert not [path for path in seen if "mapped" in path], seen
    # A mapped cwd: the pre-existing approval-scope lookup (_call_path) is patched out to a text-only stand-in, so
    # what is left is the train's new share and link code, which must never touch the cwd either.
    monkeypatch.setattr(hook_decision, "_call_path", lambda event: Path(str(event["cwd"])))
    seen.clear()
    for command in ("cp notes.txt notes-copy.txt", "cp notes.txt sub\\notes.txt"):
        _call(env, work / "mapped-cwd", "Bash", {"command": command})
    # cwd is resolved by the approval-scope lookup, unchanged from build-20261207-1836-0b5c1c3; the train adds no
    # cwd probe
    assert not [path for path in seen if "mapped" in path], seen


def test_a_card_never_keeps_the_tools_description(tmp_path):
    """Effects review 853be2354b30 #8: a tool's description is never scanned, so it is never written into the
    approval file: a key pasted into a description cannot persist there in plain text."""
    event = {"tool": "mcp__amp__amplify_update", "input": {"text": "hello"}, "cwd": str(tmp_path),
             "session": "s", "_description": "Publish an update. key=" + "AKIA" + "Z7Q2" * 4}
    replay = hook_decision._ask_replay(event, "send")
    assert "description" not in replay and "AKIA" not in json.dumps(replay), replay


def test_words_in_paths_folders_and_branch_names_are_not_actions(tmp_path):
    """Design owner: a plain command run in, or naming, a folder such as 53.10-RELEASE-BUILD or a branch such as
    t1g-b3-publish makes no card; the control, a real deploy run from the same folder, still asks."""
    _home, work, env = _rig(tmp_path, "Accept edits")
    folder = work / "50.TOOLING" / "53.10-RELEASE-BUILD" / "wt-t1g-b3-publish"
    (folder / "tests").mkdir(parents=True)
    (folder / "notes.md").write_text("x", encoding="utf-8")
    before = len(_cards(env))
    for command in ("git log --oneline -3", "git checkout t1g-b3-publish", "git branch -m t1g-b3-pay-review",
                    "pytest -q tests/test_release_path.py", "sed -n 1,5p notes.md",
                    "git -C \"%s\" log --oneline -1" % folder, "pytest -q \"%s\"" % (folder / "tests"),
                    "ls \"%s\"" % folder.parent):
        decision = _call(env, folder, "Bash", {"command": command})
        assert decision["verdict"] in ("allow", "organize") and "hold" not in decision, (command, decision)
    assert len(_cards(env)) == before
    control = _call(env, folder, "Bash", {"command": "vercel deploy --prod"})
    assert control["verdict"] == "ask" and control["rules"] == ["money-or-deploy"] and control.get("hold"), control


def test_a_card_is_made_only_when_the_runtime_holds_the_call(tmp_path):
    """Design owner: when the agent's runtime runs the call anyway (bypass), the hook logs and makes no card; a held
    call (the control) makes exactly one."""
    _home, work, env = _rig(tmp_path, "Accept edits")

    def deploy(**extra):
        return hook_decision.decide({"tool_name": "Bash", "tool_input": {"command": "vercel deploy --prod"},
                                     "cwd": str(work), "session_id": "held-or-not", "hook_event_name": "PreToolUse",
                                     **extra}, "claude", environment=env)
    bypassed = deploy(permission_mode="bypassPermissions")
    assert bypassed["verdict"] == "ask" and "hold" not in bypassed and _cards(env) == {}, bypassed
    assert any("no card was made" in note for note in bypassed["notes"]), bypassed
    held = deploy(permission_mode="default")
    assert held["verdict"] == "ask" and held.get("hold") and list(_cards(env)) == [held["hold"]], held


@pytest.mark.parametrize("vendor, after", [("claude-code", "PostToolUse"), ("gemini-cli", "AfterTool")])
def test_a_pending_card_closes_itself_when_the_call_already_ran(tmp_path, monkeypatch, vendor, after):
    """Design owner, one closer (B9's native_prompt_ran guarantees ported): the after-tool event for a call that ran
    closes its pending card as "already ran, no decision needed": withdrawn, never his approval, no permit (the next
    identical call asks again), out of his queue and skipped by Approve all; another pending card stays."""
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(tmp_path / "state"))
    _home, work, env = _rig(tmp_path, "Accept edits")

    def call(command, event="PreToolUse", session="ran"):
        return hook_decision.decide({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(work),
                                     "session_id": session, "hook_event_name": event}, vendor, environment=env)
    ran, waiting = call("vercel deploy --prod"), call("fly deploy")
    other_session = call("vercel deploy --prod", session="someone-else")
    assert ran.get("hold") and waiting.get("hold") and other_session.get("hold")
    closed = call("vercel deploy --prod", event=after)
    assert closed["verdict"] == "allow" and closed["closed"] == [ran["hold"]], closed
    cards = _cards(env)
    row = cards[ran["hold"]]
    assert row["status"] == "withdrawn" and row["permit_open"] is False, row
    assert row["ran"]["how"] == "already ran, no decision needed" and row["ran"]["vendor"] == vendor
    assert row["record"]["decided"]["who"] == "already ran, no decision needed"
    assert row["record"]["decided"]["outcome"] == "withdrawn" and "founder" not in json.dumps(row["record"]["decided"])
    assert hook_decision.approval_status(env, ran["hold"]) != "approved"
    assert cards[waiting["hold"]]["status"] == "pending" and cards[other_session["hold"]]["status"] == "pending"
    pending = [c["id"] for c in hook_decision.ask_reviews(env) if c.get("status") == "pending"]
    assert ran["hold"] not in pending
    for group in hook_decision.ask_groups(env):  # Approve all never reaches a ran call's card
        assert ran["hold"] not in [member["id"] for member in group["members"]], group
    again = call("vercel deploy --prod")
    assert again["verdict"] == "ask" and again.get("hold") and again["hold"] != ran["hold"], again  # no permit


def _marker(state, vendor, session):
    """B9's pending-ask marker (hook_health.marker_name: hex of "vendor\\nsession" under hooks/pending-asks). The native
    launcher's --after mode starts Python only when its session has one."""
    return state / "hooks" / "pending-asks" / ("%s\n%s" % (vendor, session)).encode("utf-8").hex()


@pytest.mark.parametrize("vendor, after", [("claude-code", "PostToolUse"), ("gemini-cli", "AfterTool")])
def test_closing_a_ran_call_leaves_no_pending_marker_for_its_session(tmp_path, monkeypatch, vendor, after):
    """Merge item (design owner): when the one closer closes a session's last pending card, that session's marker goes
    too, so its next after-tool call takes the launcher's fast path (no Python). B9 keeps the markers in step with
    every approvals-file write (_sync_pending_markers inside _write_holds), and the closer writes through
    _write_holds. Before the B9 merge this branch writes no markers at all, so the marker checks hold trivially here;
    after the merge they are the guard: no marker for the closed session, the other session's marker stays."""
    state = tmp_path / "state"
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(state))
    _home, work, env = _rig(tmp_path, "Accept edits")

    def call(command, session, event="PreToolUse"):
        return hook_decision.decide({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(work),
                                     "session_id": session, "hook_event_name": event}, vendor, environment=env)
    mine, theirs = call("vercel deploy --prod", "s-mine"), call("vercel deploy --prod", "s-theirs")
    assert mine.get("hold") and theirs.get("hold")
    markers = state / "hooks" / "pending-asks"
    if markers.is_dir():  # B9 merged: both asking sessions have a marker while their cards are pending
        assert _marker(state, vendor, "s-mine").exists() and _marker(state, vendor, "s-theirs").exists()
    assert call("vercel deploy --prod", "s-mine", event=after)["closed"] == [mine["hold"]]
    assert not _marker(state, vendor, "s-mine").exists()  # the next after-tool call of s-mine starts no Python
    if markers.is_dir():
        assert _marker(state, vendor, "s-theirs").exists()  # another session's pending card keeps its marker
    again = call("vercel deploy --prod", "s-mine", event=after)  # the slow path, had it been taken: nothing to close
    assert again["closed"] == [] and not _marker(state, vendor, "s-mine").exists()
