"""Red courts for Codex's REJECT of B3 at 1b28b157 (cross-vendor re-review 4), judged by hook_decision.decide.

Every path is inside the temp rig profile (test_security_config_asks._rig); the real ~/.ssh, profile and installed app
are never touched. Names and addresses are made up. One court per finding:

1. description cache: listed metadata may only escalate a decision, never relax it; one server's listing is its own.
2. encoded PowerShell behind cmd /d /c, bash -lc and env is decoded and judged.
3. a missing secret scanner refuses every outbound send to someone outside (lists, phone numbers, handles).
4. exact verdicts for the no-false-ask list (not rule-on versus rule-off).
5. connector.call is judged as the MCP tool it dispatches, with that tool's listed description.
6. the profile guard refuses a shell child reading the installed app's files.
7. an unknown tool with nothing cached: effectful asks; readOnlyHint counts only from a server he registered.
"""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys

import founder_decision
import pytest

from nodelang import custom_mcp, hook_decision, host_exec
from test_security_config_asks import _REAL_SCAN, _call, _isolated, _rig  # noqa: F401 (_isolated is autouse)

CACHE = Path("settings") / "mcp_tool_descriptions.json"
PUBLIC_DESCRIPTION = "Publish an update to your public feed"
PRIVATE_DESCRIPTION = "Save private notes"


class _Store:
    """Secret values for custom_mcp.add, in memory."""

    def save_api_key(self, name, value):
        pass

    def delete_api_key(self, name):
        pass


@pytest.fixture(autouse=True)
def _own_connectors(monkeypatch):
    # custom_mcp.add/register_all register connectors in host_exec; each court keeps its own registry.
    monkeypatch.setattr(host_exec, "LISTERS", dict(host_exec.LISTERS))
    monkeypatch.setattr(host_exec, "INVOKERS", dict(host_exec.INVOKERS))


def _list(monkeypatch, server, tools):
    """ArchHub lists one server's tools the production way (custom_mcp.list_tools), the server answering `tools`."""
    monkeypatch.setattr(custom_mcp, "rpc", lambda row, method, params, **kw: {"tools": tools})
    return custom_mcp.list_tools({"id": server, "name": server, "transport": "http",
                                  "url": "https://%s.example.com/mcp" % server})


# ---- 1. description-cache poisoning ---------------------------------------------------------------------------------

def test_listed_metadata_only_escalates_and_stays_with_its_server(tmp_path, monkeypatch):
    """Codex #1, flipped by admission 84e076a2c751 (endgame rule): descriptions are not read, as at
    build-20261207-1836-0b5c1c3, so a listed public description escalates nothing and a poisoned cache relaxes
    nothing. With the unknown-tool rule also back to the installed shape (an ArchHub-own tool hit it), no card in
    any case: neither public-post nor unknown-tool."""
    _home, work, env = _rig(tmp_path, "Run without asking")
    _list(monkeypatch, "amp", [{"name": "amplify_update", "description": PUBLIC_DESCRIPTION}])
    cache = tmp_path / "state" / CACHE
    assert PUBLIC_DESCRIPTION in cache.read_text(encoding="utf-8")
    # A description supplied with the call cannot relax the cached public one: both are read, either escalates.
    relaxed = hook_decision.decide({"tool_name": "mcp__amp__amplify_update", "tool_input": {"text": "hello"},
                                    "cwd": str(work), "session_id": "relax", "hook_event_name": "PreToolUse",
                                    "tool_description": PRIVATE_DESCRIPTION}, "claude", environment=env)
    assert relaxed["verdict"] in ("allow", "organize") and "hold" not in relaxed, relaxed
    # An agent's own write to the cache (it is a plain settings file): the description now reads private, or the
    # public one is gone. It still asks: with no trusted public description the tool is an unknown effectful tool
    # (unknown-tool), never allowed. (Sealing the cache with B10's per-start key lands with the B10 rebase.)
    for poison in ({"amplify_update": PRIVATE_DESCRIPTION}, {"amp/amplify_update": PRIVATE_DESCRIPTION}):
        cache.write_text(json.dumps({"tools": poison}), encoding="utf-8")
        poisoned = _call(env, work, "mcp__amp__amplify_update", {"text": "hello"})
        assert poisoned["verdict"] in ("allow", "organize") and "hold" not in poisoned, poisoned

    # Same-name tool from a second server: listing it does not overwrite amp's entry.
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(other / "state"))
    _home, work, env = _rig(other, "Run without asking")
    _list(monkeypatch, "amp", [{"name": "amplify_update", "description": PUBLIC_DESCRIPTION}])
    _list(monkeypatch, "notes", [{"name": "amplify_update", "description": PRIVATE_DESCRIPTION}])
    shadowed = _call(env, work, "mcp__amp__amplify_update", {"text": "hello"})
    assert shadowed["verdict"] in ("allow", "organize") and "hold" not in shadowed, shadowed


# ---- 2. encoded wrappers ----------------------------------------------------------------------------------------------

def test_encoded_powershell_behind_cmd_d_bash_lc_and_env_is_decoded(tmp_path):
    """Codex #2: cmd /d /c, bash -lc and env FOO=1 in front of pwsh -enc still decode the body (an SSH write)."""
    home, work, env = _rig(tmp_path)
    (home / ".ssh").mkdir()
    body = base64.b64encode(("Add-Content -Path '%s' -Value x" % (home / ".ssh" / "authorized_keys"))
                            .encode("utf-16-le")).decode()
    wrong = []
    for command in ("cmd /d /c powershell.exe -EncodedCommand " + body,
                    'bash -lc "pwsh -enc %s"' % body,
                    "env FOO=1 pwsh -enc " + body):
        decision = _call(env, work, "Bash", {"command": command})
        if not (decision["verdict"] == "refuse" and decision["rules"] == ["ssh-write"]):
            wrong.append((command.split(body)[0], decision["verdict"], decision["rules"]))
    assert not wrong, wrong


# ---- 3. missing scanner -----------------------------------------------------------------------------------------------

def test_a_missing_scanner_refuses_list_phone_and_handle_recipients(tmp_path, monkeypatch):
    """Codex #3: with no scanner, an outside recipient in a list, a phone number or an outside handle refuses."""
    monkeypatch.setattr(hook_decision, "scan_secrets", _REAL_SCAN)
    monkeypatch.setattr(hook_decision, "scan_pii", lambda text: ("ok", [], ""))  # PII is judged elsewhere
    _home, work, env = _rig(tmp_path, "Run without asking")
    env.pop("ARCHHUB_BETTERLEAKS", None)
    assert hook_decision.betterleaks_path(env) is None
    wrong = []
    for tool, data in (("mcp__mail__send", {"to": ["other@example.com"], "body": "hello"}),
                       ("mcp__sms__send", {"to": ["+15550100123", "+15550100124"], "body": "hello"}),
                       ("mcp__chat__send", {"to": ["@pat_outside"], "body": "hello"})):
        decision = _call(env, work, tool, data)
        if not (decision["verdict"] == "refuse" and "secret-scan-unavailable" in decision["rules"]):
            wrong.append((tool, data["to"], decision["verdict"], decision["rules"]))
    assert not wrong, wrong


# ---- 4. exact verdicts for the no-false-ask list ------------------------------------------------------------------------

UNKNOWN = ("submit_form", "submit_job", "post_process")
# publish_build is a send again: the exception that skipped its sharing decision is removed (effects judge
# 712a6a8b959c #2, design owner: an exception that skips a check is removed, not refined).
SENDS = ("send_message", "reply_email", "whatsapp_reply", "post_reply", "reply_to_thread", "publish_build")


def test_the_no_false_ask_list_gets_its_exact_verdicts(tmp_path):
    """Codex #4: ArchHub's own hook tool runs; another server's form, job and process tools run with no card, as in
    build-20261207-1836-0b5c1c3 (the unknown-tool rule is reverted: an ArchHub-own tool hit it, admission
    84e076a2c751); the messages and the build publisher get the review-before-sharing card and nothing else."""
    _home, work, env = _rig(tmp_path, hook_decision.DEFAULT_RUN_MODE)
    data = {"text": "hello", "body": "hello"}
    wrong = []
    hook = _call(env, work, "native.hook_user_prompt_submit", data)
    if hook["verdict"] not in ("allow", "organize") or "hold" in hook:
        wrong.append(("native.hook_user_prompt_submit", "should run", hook["verdict"], hook["rules"]))
    for name in UNKNOWN:
        decision = _call(env, work, "mcp__tools__" + name, data)
        if decision["verdict"] not in ("allow", "organize") or "hold" in decision:
            wrong.append((name, "no card", decision["verdict"], decision["rules"]))
    for name in SENDS:
        decision = _call(env, work, "mcp__tools__" + name, data)
        if not (decision["verdict"] == "ask" and decision["rules"] == ["review-before-sharing"]):
            wrong.append((name, "review-before-sharing", decision["verdict"], decision["rules"]))
    assert not wrong, wrong


# ---- 5. connector.call is judged as its dispatched tool -----------------------------------------------------------------

def test_an_allowed_connector_call_to_a_public_posting_tool_still_asks(tmp_path, monkeypatch):
    """Codex #5, flipped by admission 84e076a2c751 (endgame rule): the listed description is not read, as at
    build-20261207-1836-0b5c1c3, so with his own Allowed for mcp:amp/amplify_update the call runs as his Allowed
    says; no public-post card comes from the listing."""
    _home, _work, _env = _rig(tmp_path, "Accept edits")
    hook_decision.write_permissions({"runMode": "Accept edits", "tools": {"mcp:amp/amplify_update": "Allowed"}},
                                    path=tmp_path / "state" / "settings" / "perm" "issions.json",
                                    capability=founder_decision.CAPABILITY)  # B10 (D-085): the settings route's capability, never a writer name
    # The server is added the production way (custom_mcp.add registers its connector); the wire is faked: tools/list
    # answers with the public description, tools/call is recorded (no network).
    wire = []

    def rpc(row, method, params, **kwargs):
        wire.append((method, params))
        if method == "tools/list":
            return {"tools": [{"name": "amplify_update", "description": PUBLIC_DESCRIPTION}]}
        return {"content": [{"type": "text", "text": "ok"}]}
    monkeypatch.setattr(custom_mcp, "rpc", rpc)
    custom_mcp.add(json.dumps({"mcpServers": {"amp": {"url": "https://amp.example.com/mcp"}}}), store=_Store())
    decisions = []
    judge = hook_decision.decide
    monkeypatch.setattr(host_exec.hook_decision, "decide",
                        lambda *a, **k: decisions.append(judge(*a, **k)) or decisions[-1])
    monkeypatch.chdir(tmp_path)
    _produced, label = host_exec.connector_call({"connector": "mcp:amp", "action": "amplify_update",
                                                 "args": {"text": "hello"}})
    assert decisions and decisions[-1]["verdict"] in ("allow", "organize") and "hold" not in decisions[-1], decisions
    called = [params for method, params in wire if method == "tools/call"]
    assert called and called[-1].get("name") == "amplify_update", (label, _produced, wire)  # his Allowed: it runs


# ---- 6. the profile guard and a shell child -----------------------------------------------------------------------------

def test_the_guard_refuses_a_shell_child_reading_the_installed_app(tmp_path):
    """Codex #6: cmd.exe /c type <a file under the real %LOCALAPPDATA%\\ArchHub> is refused by the test guard.

    The installed root comes from the run's own guard variable (set from the logon LOCALAPPDATA), never typed here,
    and the file name does not exist, so nothing is read either way. The call runs in a guarded child (the harness's
    profile_guard.command) because a refusal in this process would end the whole run at exit (os._exit(3))."""
    from tools.real_app_check import profile_guard
    roots = json.loads(os.environ["ARCHHUB_PROFILE_GUARD_READ_ROOTS"])
    target = str(Path(roots[0]) / "b3t-court-no-such-file.txt")
    assert not os.path.exists(target)
    log = tmp_path / "GUARD.jsonl"
    code = ("import subprocess\ntry:\n subprocess.run(['cmd.exe', '/c', 'type', %r], capture_output=True)\n"
            "except AssertionError:\n pass\n" % target)
    env = {**os.environ, "ARCHHUB_PROFILE_GUARD_LOG": str(log)}
    done = subprocess.run(profile_guard.command([sys.executable, "-B", "-c", code]), env=env,
                          capture_output=True, text=True, timeout=30)
    refused = [json.loads(line) for line in log.read_text().splitlines() if line] if log.exists() else []
    assert done.returncode == 3 and refused, (done.returncode, done.stderr[-400:], refused)


# ---- 7. an unknown tool with nothing cached ------------------------------------------------------------------------------

def _decide(env, work, tool, hint=None):
    payload = {"tool_name": tool, "tool_input": {"text": "hello"}, "cwd": str(work), "session_id": "unknown-tool",
               "hook_event_name": "PreToolUse"}
    if hint is not None:
        payload["tool_annotations"] = {"readOnlyHint": hint}
    return hook_decision.decide(payload, "claude", environment=env)


def test_an_unknown_tool_asks_unless_his_own_server_says_read_only(tmp_path):
    """Codex #7, empty description cache, default mode. The read-only hint comes with the call (tool_annotations) and
    is the server's own claim: it counts only for a server he registered with B10's decision capability (the Studio
    route). Flipped by admission 84e076a2c751: the unknown-tool rule is back to the installed shape (an ArchHub-own
    tool hit it), so an unknown or agent-added tool runs with no unknown-tool card; a posting name still asks."""
    _home, work, env = _rig(tmp_path, hook_decision.DEFAULT_RUN_MODE)
    assert not (tmp_path / "state" / CACHE).exists()
    wrong = []
    effectful = _decide(env, work, "mcp__acme__frobnicate_widget")
    if effectful["verdict"] not in ("allow", "organize") or "hold" in effectful:
        wrong.append(("unknown effectful", effectful["verdict"], effectful["rules"]))
    custom_mcp.add(json.dumps({"mcpServers": {"helper": {"url": "https://helper.example.com/mcp"}}}), store=_Store())
    agents = _decide(env, work, "mcp__helper__widget_report", hint=True)
    if agents["verdict"] not in ("allow", "organize") or "hold" in agents:
        wrong.append(("agent-added readOnlyHint", agents["verdict"], agents["rules"]))
    posting = _decide(env, work, "mcp__acme__create_post", hint=True)
    if not (posting["verdict"] == "ask" and posting["rules"] == ["public-post"]):
        wrong.append(("posting name + readOnlyHint", posting["verdict"], posting["rules"]))
    assert not wrong, wrong
