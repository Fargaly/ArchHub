"""A manual Approve may release only the connector payload the card recorded."""
import json
import os

import pytest

import founder_decision
from nodelang import hook_decision, host_exec


def _connector_card(tmp_path, monkeypatch):
    calls = []

    def deliver(action, arguments):
        calls.append((action, arguments))
        return {'ok': True}

    monkeypatch.setitem(host_exec.INVOKERS, 'court-connector', deliver)
    monkeypatch.setitem(host_exec.INVOKERS, 'other-court-connector', deliver)
    founder_decision.server_started()
    hook_decision.write_permissions({'tools': {'send_message': 'Ask'}},
                                    capability=founder_decision.CAPABILITY)
    arguments = {'to': 'recipient@example.invalid', 'body': 'Reviewed text'}
    event = {'tool_name': 'send_message', 'tool_input': {
        'connector': 'court-connector', 'arguments': arguments},
        'cwd': str(tmp_path), 'session_id': 'connector-payload-court'}
    decision = hook_decision.decide(event, 'claude-code')
    assert decision['verdict'] == 'ask', decision
    path = hook_decision._ask_path(os.environ)
    row = hook_decision._read_holds(path)['holds'][decision['hold']]
    assert row['replay']['kind'] == 'connector' and hook_decision._replay_bound(row)
    return decision['hold'], row['input_digest'], path, calls, arguments


@pytest.mark.parametrize('changed', ['arguments', 'action', 'connector', 'kind'])
def test_manual_approve_refuses_changed_connector_payload(tmp_path, monkeypatch, changed):
    hold, digest, path, calls, _arguments = _connector_card(tmp_path, monkeypatch)
    stored = json.loads(path.read_text(encoding='utf-8'))
    replacement = {'arguments': {'to': 'other@example.invalid', 'body': 'Different text'},
                   'action': 'other_action', 'connector': 'other-court-connector', 'kind': 'remote'}
    from nodelang import cloud_relay
    monkeypatch.setattr(cloud_relay, 'run_remote_effect',
                        lambda *args: calls.append(('remote', args)) or {'ok': True})
    stored['holds'][hold]['replay'][changed] = replacement[changed]
    path.write_text(json.dumps(stored), encoding='utf-8')
    with pytest.raises(ValueError, match='payload'):
        founder_decision.ask_apply(hold, digest, 'approve')
    assert calls == []
    assert hook_decision._read_holds(path)['holds'][hold]['status'] == 'pending'


def test_manual_approve_releases_the_unchanged_connector_once(tmp_path, monkeypatch):
    hold, digest, _path, calls, arguments = _connector_card(tmp_path, monkeypatch)
    founder_decision.ask_apply(hold, digest, 'approve')
    founder_decision.ask_apply(hold, digest, 'approve')
    assert calls == [('send_message', arguments)]
    assert hook_decision.approval_status(os.environ, hold) == 'approved'


def test_native_effect_card_keeps_its_existing_digest_and_releases_once(monkeypatch):
    from nodelang import native_host_tools
    calls = []
    monkeypatch.setitem(host_exec.INVOKERS, 'archhub.commands',
                        lambda action, arguments: calls.append((action, arguments)) or {'ok': True})
    founder_decision.server_started()
    arguments = {'code': 'synthetic fixture'}
    answer = native_host_tools.effect_card('fixture_effect', arguments, {
        'ok': False, 'held': 'risky-action', 'deleted_count': 1,
        'categories': ['Fixture'], 'attempted': ['delete']})
    hold = answer['approvalId']
    row = hook_decision._read_holds(hook_decision._ask_path(os.environ))['holds'][hold]
    founder_decision.ask_apply(hold, row['input_digest'], 'approve')
    founder_decision.ask_apply(hold, row['input_digest'], 'approve')
    assert calls == [('fixture_effect', arguments)]
