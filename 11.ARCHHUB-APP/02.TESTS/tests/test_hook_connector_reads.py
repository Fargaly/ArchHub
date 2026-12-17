"""LOCK 4c: connector reads and durable approval cards, using disposable state only."""
import json
import os

import pytest

from nodelang import hook_decision as hooks


@pytest.mark.parametrize("namespace", [
    "mcp__codex_apps__microsoft_sharepoint_",
    "mcp__microsoft_sharepoint__",
    "mcp__graph__",
    "mcp__google_drive__",
])
@pytest.mark.parametrize("verb", [
    "fetch", "search_drive_items", "get_profile", "list_drive_item_children",
    "read_file", "find_files", "query_items", "describe_item", "count_items",
])
def test_connector_reads_never_request_outbound_approval(namespace, verb, tmp_path):
    event = hooks.normalize({"tool_name": namespace + verb, "tool_input": {},
                             "cwd": str(tmp_path)}, "codex")
    action, _facts = hooks.classify(event, os.environ)
    assert action == "read"
    for mode in ("Ask first", "Accept edits", "Plan only"):
        permissions = {**hooks.DEFAULT_PERMISSIONS, "runMode": mode}
        assert hooks.mode_verdict(event, action, permissions, os.environ) is None


@pytest.mark.parametrize("verb", [
    "upload_drive_item_content", "send_mail", "share_item", "create_drive_item_link",
    "update_file_exact", "delete_drive_item", "move_drive_item", "copy_item",
    "get_and_send", "search_and_upload", "read_and_delete", "send_get", "upload_read",
    "delete_get", "reset_read", "execute_list", "set_info", "run_ping", "create_event_search",
])
def test_connector_effects_still_require_approval(verb, tmp_path):
    event = hooks.normalize({"tool_name": "mcp__codex_apps__microsoft_sharepoint_" + verb,
                             "tool_input": {}, "cwd": str(tmp_path)}, "codex")
    action, _facts = hooks.classify(event, os.environ)
    assert action != "read"
    assert hooks.mode_verdict(event, action, {**hooks.DEFAULT_PERMISSIONS, "runMode": "Ask first"},
                              os.environ)[0] == "ask"


@pytest.mark.parametrize('tool', ['mcp__billing__pay_info', 'mcp__billing__refund_get'])
def test_effectful_suffix_names_cannot_skip_mandatory_approval(tool, tmp_path):
    result = hooks.decide({'tool_name': tool, 'tool_input': {'account': 'court-account'},
                           'cwd': str(tmp_path), 'session_id': 'effect-name-court'}, 'codex')
    assert result['action'] != 'read', result
    assert result['verdict'] == 'ask' and result['rules'] == ['money-or-deploy'], result
    assert result.get('hold')
    assert hooks.approval_record(os.environ, result['hold'])['decided'] is None
    row = hooks._read_holds(hooks._ask_path(os.environ))['holds'][result['hold']]
    assert row['status'] == 'pending' and row['permit_open'] is False


@pytest.mark.parametrize('tool', ['calendar_event_get', 'mcp__calendar__create_event_get'])
def test_read_suffix_cannot_hide_an_external_recipient(tool, tmp_path):
    result = hooks.decide({'tool_name': tool, 'tool_input': {
        'attendees': ['reviewer@example.test'], 'text': 'Court meeting'},
        'cwd': str(tmp_path), 'session_id': 'recipient-name-court'}, 'codex')
    assert result['action'] == 'send', result
    assert result['verdict'] == 'ask' and result.get('hold'), result


@pytest.mark.parametrize('tool', ['mcp__court__execute_list', 'mcp__court__set_info'])
def test_unknown_read_suffix_cannot_skip_a_failed_secret_scanner(tool, tmp_path, monkeypatch):
    seen = []

    def failed_scan(text, environment, git_cwd=None):
        seen.append(text)
        return 'failed', [], 'unavailable-court'

    monkeypatch.setattr(hooks, 'scan_secrets', failed_scan)
    result = hooks.decide({'tool_name': tool, 'tool_input': {'payload': 'court payload'},
                           'cwd': str(tmp_path)}, 'codex')
    assert seen == ['court payload']
    assert result['verdict'] == 'refuse' and result['rules'] == ['secret-scan-unavailable'], result


def test_read_permission_rules_still_apply(tmp_path):
    event = hooks.normalize({"tool_name": "mcp__graph__get_profile", "tool_input": {},
                             "cwd": str(tmp_path)}, "codex")
    for setting, verdict in (("Off", "refuse"), ("Ask", "ask")):
        permissions = {**hooks.DEFAULT_PERMISSIONS, "tools": {"*get_profile": setting}}
        assert hooks.mode_verdict(event, "read", permissions, os.environ)[0] == verdict


def test_saved_card_survives_transient_windows_replace_failure(monkeypatch, tmp_path):
    path = tmp_path / "state" / "settings" / hooks._ASK_FILE
    original = hooks.os.replace
    failures = []

    def busy(source, target):
        if target == path and not failures:
            failures.append(True)
            error = PermissionError("reader holds the approvals file")
            error.winerror = 32
            raise error
        return original(source, target)

    monkeypatch.setattr(hooks.os, "replace", busy)
    hooks._write_holds(path, {"revision": 0, "holds": {"card": {"status": "pending"}}})
    assert json.loads(path.read_text())["holds"]["card"]["status"] == "pending"
    assert failures == [True]
    assert list(path.parent.glob("*.tmp")) == []


def test_card_saved_before_cleanup_error_is_not_reported_missing(monkeypatch, tmp_path):
    """A completed replace is durable even if cleanup cannot stat the vanished temp file."""
    env = {"ARCHHUB_TEST_STATE_DIR": str(tmp_path / "state")}
    event = {"tool": "mcp__graph__send_mail", "input": {}, "vendor": "codex", "session": ""}
    digest = hooks._call_digest(event, "send", "review-before-sharing")
    monkeypatch.setattr(hooks, "_triage_facts", lambda *a: {})

    def cleanup_failed(*args):
        raise PermissionError("transient cleanup failure after replace")

    monkeypatch.setattr(hooks, "_remove_owned", cleanup_failed)
    hold = hooks._remember(event, "send", "review-before-sharing", digest, "Send mail", env)
    assert hold, "The durable card must not become 'No approval card could be saved'"
    rows = hooks._read_holds(hooks._ask_path(env))["holds"]
    assert rows[hold]["input_digest"] == digest
    assert rows[hold]["status"] == "pending"
    assert rows[hold]["permit_open"] is False


@pytest.mark.parametrize("policy_key", ["approval_policy", "approvalPolicy"])
def test_codex_never_policy_still_saves_card_before_deny(policy_key, tmp_path, monkeypatch):
    """Codex ask is rendered as deny even in never mode: it needs a real retry card."""
    monkeypatch.setattr(hooks, "_broker_call", lambda *a: {"taken": False})
    payload = {"tool_name": "mcp__microsoft_sharepoint__send_mail", "tool_input": {},
               "session_id": "isolated-codex", "cwd": str(tmp_path), policy_key: "never"}
    decision = hooks.decide(payload, "codex")
    assert decision["verdict"] == "ask", decision
    assert decision.get("hold"), decision
    rendered = hooks.render(decision, "codex")["hookSpecificOutput"]
    assert rendered["permissionDecision"] == "deny"
    assert decision["hold"] in rendered["permissionDecisionReason"]
    assert "No approval card could be saved" not in rendered["permissionDecisionReason"]
    row = hooks._read_holds(hooks._ask_path(os.environ))["holds"][decision["hold"]]
    assert row["status"] == "pending" and row["permit_open"] is False


@pytest.mark.parametrize("verb", ["fetch", "search_drive_items", "get_profile"])
def test_codex_connector_read_runs_without_a_card(verb, tmp_path):
    decision = hooks.decide({"tool_name": "mcp__codex_apps__microsoft_sharepoint_" + verb,
                             "tool_input": {}, "cwd": str(tmp_path), "approval_policy": "never"}, "codex")
    assert decision["action"] == "read", decision
    assert decision["verdict"] in ("allow", "organize"), decision
    assert not decision.get("hold")
    assert hooks.ask_reviews() == []


def test_fetching_a_public_url_is_still_a_read(tmp_path):
    event = hooks.normalize({"tool_name": "mcp__sharepoint__fetch", "tool_input": {
        "url": "https://www.linkedin.com/example"}, "cwd": str(tmp_path)}, "codex")
    assert hooks.classify(event, os.environ)[0] == "read"


@pytest.mark.parametrize("verb", ["read_image", "watch_video", "read_and_execute", "send_get"])
def test_model_calls_and_mixed_effects_are_not_connector_reads(verb):
    assert not hooks._connector_read("mcp__archhub__" + verb)


def test_failed_card_write_keeps_previous_store_and_reports_error(monkeypatch, tmp_path, caplog):
    env = {"ARCHHUB_TEST_STATE_DIR": str(tmp_path / "state")}
    path = hooks._ask_path(env)
    hooks._write_holds(path, {"revision": 0, "holds": {"previous": {"status": "pending"}}})
    before = path.read_bytes()

    def denied(*args):
        raise PermissionError("test-only replace refusal")

    monkeypatch.setattr(hooks.os, "replace", denied)
    monkeypatch.setattr(hooks, "_triage_facts", lambda *a: {})
    event = {"tool": "mcp__graph__send_mail", "input": {}, "vendor": "codex", "session": ""}
    digest = hooks._call_digest(event, "send", "review-before-sharing")
    assert hooks._remember(event, "send", "review-before-sharing", digest, "Send mail", env) == ""
    assert path.read_bytes() == before
    assert list(path.parent.glob("*.tmp")) == []
    assert "Approval card save failed (PermissionError" in caplog.text
