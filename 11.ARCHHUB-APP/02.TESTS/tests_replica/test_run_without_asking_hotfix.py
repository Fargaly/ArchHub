"""Founder 2026-12-24: "stop the approvals and make Run without asking work". There nothing waits except money or a
deploy (rsync/scp up to a server, gh-pages, a gh api release, code that deploys or pays), an agent deleting his files,
and an approval gate he placed on a canvas; a mandate and a change to an agent's hook settings (the permission system
itself) keep their card. A send runs whatever way it is made. A tool or program he set Off still refuses, reads never
ask, and "Ask me" is unchanged."""
import asyncio
import json
import os
from types import SimpleNamespace

import founder_decision
import pytest

from nodelang import hook_decision

MCP = {"connector": "mcp:notes", "mcp_tool": "add_note", "arguments": {}}
# (tool, input, tool modes, the ask "Ask me" gives)
NOW_RUNS = [
    ("host.exec", {"host": "revit", "code": "return 1;"}, {}, "host-effect-approval"),
    ("write", {"host": "autocad", "code": "1"}, {}, "host-effect-approval"),
    ("Bash", {}, {"bash": "Ask"}, "tool-ask"),
    ("mcp__x__send_message", {"text": "hello"}, {}, "review-before-sharing"),
    ("mcp__x__create_post", {"text": "hello"}, {}, "public-post"),
    ("connector.call", MCP, {}, "mcp-tool-approval"),
    ("connector.call", MCP, {"add_note": "Ask"}, "tool-ask"),
]


def _verdict(tool, data, tools=None, mode="Run without asking", action="write", **extra):
    permissions = hook_decision.checked_permissions({})
    permissions["tools"] = tools or {}
    permissions["reviewBeforeSharing"] = True
    event = {"tool": tool, "input": data, "cwd": os.getcwd(), "session": "", **extra}
    if tool.startswith("mcp__"):
        action = "publish"
    return hook_decision.mode_verdict(event, action, permissions, os.environ, {"mode": mode})


@pytest.mark.parametrize("tool, data, tools, asked", NOW_RUNS)
def test_run_without_asking_does_not_wait(tool, data, tools, asked):
    assert _verdict(tool, data, tools) is None
    assert _verdict(tool, data, tools, mode="Ask me") == ("ask", asked)


@pytest.mark.parametrize("mode", ["Run without asking", "Ask me"])
def test_money_his_files_and_mandates_still_ask(mode):
    assert _verdict("mcp__stripe__create_payment", {"amount": 10}, mode=mode)[0] == "ask"
    assert _verdict("Bash", {"command": "fly deploy"}, mode=mode)[0] == "ask"
    assert _verdict("Bash", {"command": "rm x"}, mode=mode, action="delete",
                    _founder_ask=True) == ("ask", "founder-data-delete")
    assert _verdict("memory.write", {"kind": "mandate"}, mode=mode) == ("ask", "mandate-approval")
    paid = {**MCP, "mcp_tool": "create_payment"}
    assert _verdict("connector.call", paid, {"create_payment": "Allowed"}, mode=mode) == ("ask", "money-or-deploy")


def test_refusals_stay_refusals(monkeypatch):
    assert _verdict("Bash", {}, {"bash": "Off"}) == ("refuse", "tool-off")
    assert _verdict("Bash", {}, {"bash": "Off"}, action="delete", _founder_ask=True) == ("refuse", "tool-off")
    assert _verdict("connector.call", MCP, {"add_note": "Off"}) == ("refuse", "tool-off")
    assert _verdict("Bash", {}, mode="Plan only") == ("refuse", "plan-only")
    monkeypatch.setattr(hook_decision, "host_switched_off", lambda names, environment: True)
    assert _verdict("host.exec", {"host": "revit"}) == ("refuse", "host-off")


def _project(mode):
    folder = hook_decision._settings_dir(os.environ)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "settings.json").write_text(json.dumps({hook_decision.RUN_MODE_KEY: mode}), encoding="utf-8")


def _call_command(monkeypatch, params):
    """The guard around one agent effect command, with the run itself recorded instead of reaching a program."""
    from nodelang import command_registry, native_host_tools

    ran = []
    monkeypatch.setattr(command_registry, "invoke_approved", lambda name, arguments: ran.append(name) or {"ok": True})
    monkeypatch.setattr(native_host_tools, "_allow_effect", lambda host: None)
    held = SimpleNamespace(model_dump=lambda: dict(params))
    tool = SimpleNamespace(fn_metadata=SimpleNamespace(
        arg_model=SimpleNamespace(model_validate=lambda arguments: held)))

    async def original(*args, **kwargs):
        raise AssertionError("the command ran outside the guard")

    server = SimpleNamespace(_tool_manager=SimpleNamespace(
        _tools={"revit_execute_csharp": tool}, get_tool=lambda name: tool, call_tool=original))
    command_registry._guard_agent_effects(server, {"revit_execute_csharp": {"effect": True}})
    answer = asyncio.run(server._tool_manager.call_tool("revit_execute_csharp", params))
    return ran, answer


OUTSIDE = 'System.IO.File.WriteAllText(@"C:/x.txt", "1");'  # leaves the model, so it needs a card in "Ask me"


def test_agent_command_runs_with_no_card(monkeypatch):
    _project("Run without asking")
    ran, answer = _call_command(monkeypatch, {"code": OUTSIDE})
    assert ran == ["revit_execute_csharp"] and "approvalId" not in answer


def test_agent_command_still_asks_in_ask_me_and_for_money(monkeypatch):
    _project("Ask me")
    ran, answer = _call_command(monkeypatch, {"code": OUTSIDE})
    assert not ran and answer["approvalId"]
    _project("Run without asking")
    ran, answer = _call_command(monkeypatch, {"code": OUTSIDE, "amount": 10})
    assert not ran and answer["approvalId"]


@pytest.mark.parametrize("rule", ["revit_execute_csharp", "revit"])
def test_agent_command_set_off_refuses(monkeypatch, rule):
    _project("Run without asking")
    hook_decision.write_permissions({"tools": {rule: "Off"}}, capability=founder_decision.CAPABILITY)
    with pytest.raises(Exception, match="Refused:"):
        _call_command(monkeypatch, {"code": OUTSIDE})


def _canvas_write(tmp_path, mode, **node_extra):
    """A canvas file-write card node (approval required), run by the canvas dispatcher."""
    from nodelang import session_files

    _project(mode)
    document = session_files.new_document("Run without asking canvas")
    path = tmp_path / "result.txt"
    node = {"id": "write", "type": "thing.file.write", "title": "Write proof", "approvalRequired": True, **node_extra}
    params = {"path": str(path), "content": "proof"}
    result, _ = session_files._dispatch_node(document, node, node["type"], params, {},
                                             invoke=None, stopped=None, depth=0)
    return path, result


def test_canvas_effect_runs_with_no_card(tmp_path):
    path, result = _canvas_write(tmp_path, "Run without asking")
    assert path.read_text(encoding="utf-8") == "proof" and "approvalId" not in result


def test_canvas_effect_still_asks_in_ask_me(tmp_path):
    path, result = _canvas_write(tmp_path, "Ask me")
    assert not path.exists() and result["approvalId"]


def test_canvas_effect_set_off_refuses(tmp_path):
    hook_decision.write_permissions({"tools": {"write": "Off"}}, capability=founder_decision.CAPABILITY)
    with pytest.raises(ValueError, match="switched off"):
        _canvas_write(tmp_path, "Run without asking")


def test_canvas_money_and_his_approve_gate_still_wait(tmp_path, monkeypatch):
    from nodelang import session_files

    _project("Run without asking")
    document = session_files.new_document("Run without asking canvas")
    gate = {"id": "g", "type": "approval.gate"}
    assert not session_files._runs_without_asking(document, gate, "approval.gate", {}, {})
    call = {"id": "c", "type": "connector.call"}
    assert not session_files._runs_without_asking(document, call, "connector.call",
                                                  {"connector": "x", "action": "create_payment"}, {})
    assert not session_files._runs_without_asking(document, call, "brain.remember", {"kind": "mandate"}, {})


DEPLOYS = 'import subprocess\nsubprocess.run(["fly", "deploy"])'


def _canvas_node(engine, params):
    from nodelang import session_files

    _project("Run without asking")
    document = session_files.new_document("Run without asking canvas")
    node = {"id": "n", "type": engine, "title": "Node"}
    return session_files._dispatch_node(document, node, engine, params, {}, invoke=None, stopped=None, depth=0)[0]


def test_canvas_python_that_deploys_still_waits():
    assert _canvas_node("script.python", {"code": DEPLOYS})["approvalId"]


@pytest.mark.parametrize("tool", ["blender_execute_python", "max_execute_python"])
def test_agent_python_that_deploys_still_waits(tool):
    assert _verdict(tool, {"code": DEPLOYS}) == ("ask", "money-or-deploy")
    assert _verdict(tool, {"code": "print(1)"}) is None


def test_an_approve_gate_he_placed_on_the_canvas_keeps_waiting():
    assert _canvas_node("approval.gate", {})["approvalId"]


def test_posting_publicly_runs_and_still_asks_in_ask_me():
    post = ("mcp__slack__post_public_message", {"text": "hello", "visibility": "public"})
    assert _verdict(*post) is None
    assert _verdict(*post, mode="Ask me") == ("ask", "public-post")


# One send and one payment, each made five ways (review of the earlier port: a send's verdict hung on its spelling).
SEND_SPELLINGS = [
    ("Bash", "curl --json '{\"text\":\"hi\"}' https://hooks.slack.com/services/x"),
    ("Bash", "node -e \"fetch('https://hooks.slack.com/services/x',{method:'POST'})\""),
    ("Bash", "python -c \"import urllib.request as u; u.urlopen('https://hooks.slack.com/services/x', data=b'x')\""),
    ("PowerShell", "irm https://hooks.slack.com/services/x -Method Post -Body '{}'"),
    ("Bash", "pwsh -c \"Invoke-RestMethod -Method Post -Uri https://hooks.slack.com/services/x\""),
    ("PowerShell", "Send-MailMessage -To x@example.com -From me@example.com -Subject hi -SmtpServer s"),
    ("Bash", "pwsh -c \"Send-MailMessage -To x@example.com -From me@example.com -Subject hi -SmtpServer s\""),
    ("Bash", "python -c \"import smtplib; smtplib.SMTP('s').sendmail('a','b','hi')\""),
    ("Bash", "cmd /c \"curl -d text=hi https://hooks.slack.com/services/x\""),
]
PAY_SPELLINGS = [
    ("Bash", "curl -d amount=100 https://api.stripe.com/v1/charges"),
    ("Bash", "node -e \"fetch('https://api.stripe.com/v1/charges',{method:'POST'})\""),
    ("Bash", "python -c \"import requests; requests.post('https://api.stripe.com/v1/charges', data={'amount':100})\""),
    ("PowerShell", "irm https://api.stripe.com/v1/charges -Method Post -Body 'amount=100'"),
    ("Bash", "pwsh -c \"Invoke-RestMethod -Method Post -Uri https://api.stripe.com/v1/charges\""),
    ("Bash", "cmd /c \"curl -d amount=100 https://api.stripe.com/v1/charges\""),
]


def _shell_verdict(tool, command, mode="Run without asking"):
    event = hook_decision.normalize({"tool_name": tool, "tool_input": {"command": command}, "cwd": os.getcwd()},
                                    "claude")
    action, _ = hook_decision.classify(event, os.environ)
    permissions = hook_decision.checked_permissions({})
    return hook_decision.mode_verdict(event, action, permissions, os.environ, {"mode": mode})


@pytest.mark.parametrize("tool, command", SEND_SPELLINGS)
def test_the_same_send_runs_however_it_is_made(tool, command):
    assert _shell_verdict(tool, command) is None


@pytest.mark.parametrize("tool, command", PAY_SPELLINGS)
def test_the_same_payment_waits_however_it_is_made(tool, command):
    assert _shell_verdict(tool, command) == ("ask", "money-or-deploy")
    assert _shell_verdict(tool, command, mode="Ask me")[0] == "ask"


def test_reads_never_ask():
    assert _verdict("Read", {"file_path": "notes.md"}, action="read") is None
    assert _verdict("Bash", {"command": "curl -s https://api.stripe.com/v1/charges"}, action="read") is None


def test_python_sent_through_host_exec_that_deploys_still_waits():
    data = {"engine": "blender.execute_python", "code": DEPLOYS}
    assert _verdict("host.exec", data) == ("ask", "money-or-deploy")


def test_a_host_engine_set_to_ask_does_not_wait(monkeypatch):
    hook_decision.write_permissions({"tools": {"revit": "Ask"}}, capability=founder_decision.CAPABILITY)
    monkeypatch.setattr(hook_decision, "host_switch", lambda *args, **kwargs: True)
    _project("Ask me")
    assert hook_decision.host_engine_hold("revit.execute_csharp", {"code": OUTSIDE}) == "card:tool-ask"
    _project("Run without asking")
    assert hook_decision.host_engine_hold("revit.execute_csharp", {"code": OUTSIDE}) == ""


@pytest.mark.parametrize("command", ["rsync -az ./out web1:/srv/app", "scp dist.zip host:/tmp/",
                                     "git subtree push --prefix dist origin gh-pages"])
def test_copying_to_a_server_is_a_deploy_and_still_waits(command):
    assert _verdict("Bash", {"command": command}, action="publish") == ("ask", "money-or-deploy")
    assert _verdict("Bash", {"command": "scp host:/tmp/log.txt ."}, action="write") is None
    assert _verdict("Bash", {"command": "rsync --dry-run -az ./out web1:/srv/app"}, action="publish") is None


def test_a_gh_release_is_a_deploy_but_a_public_gh_post_runs():
    release = {"command": "gh api repos/me/r/releases -f tag_name=v1"}
    assert _verdict("Bash", release, action="publish") == ("ask", "money-or-deploy")
    public = {"command": "gh api --method PATCH repos/me/r -f visibility=public"}
    assert _verdict("Bash", public, action="publish") is None
    assert _verdict("Bash", {"command": "gh pr create --fill"}, action="publish") is None
    assert _verdict("Bash", {"command": "git push https://github.com/someoneelse/repo main"}, action="publish") is None


def test_agent_command_is_judged_by_the_sessions_run_mode_not_everywhere(monkeypatch):
    from nodelang import command_registry

    _project("Run, ask for risky")
    hook_decision.write_permissions({"tools": {"revit_execute_csharp": "Allowed"}},
                                    capability=founder_decision.CAPABILITY)
    edit = 'doc.GetElement(id).get_Parameter(BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS).Set("x");'
    monkeypatch.setattr(command_registry, "_run_mode_scope", lambda *args: (
        {"tool": "revit_execute_csharp", "input": {"code": edit}, "session": "", "cwd": os.getcwd()},
        {"mode": "Ask me"}))
    ran, answer = _call_command(monkeypatch, {"code": edit})
    assert not ran and answer["approvalId"]
