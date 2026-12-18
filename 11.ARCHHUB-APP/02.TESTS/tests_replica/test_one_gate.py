"""One founder permit crosses the outer hook and native manager; fake hosts only."""
import asyncio
import json
import os

import pytest

import founder_decision
from nodelang import command_registry, hook_decision as decision, native_agent_mcp, native_host_tools
from nodelang.native_workshop_profile import SERVER_NAME


@pytest.fixture
def gate(monkeypatch, tmp_path):
    state = decision.state_directory(os.environ)
    (state / 'settings').mkdir(parents=True, exist_ok=True)
    (state / 'settings.json').write_text(json.dumps({'host_effects': {'revit': True}}))
    (state / 'settings' / 'permissions.json').write_text(json.dumps({'runMode': 'Ask first'}))
    monkeypatch.setattr(decision, 'session_document', lambda event: (None, 'Test agent'))
    monkeypatch.setattr(decision, 'session_file', lambda event: ('', {}, {}))
    monkeypatch.setattr(decision, 'require_approval_context', lambda row: None)
    monkeypatch.setattr(decision, '_hold_node', lambda *args: {})
    monkeypatch.setattr(decision, '_PERMITS', {})
    monkeypatch.setattr(decision, '_NATIVE_ADMISSIONS', {})
    # The fixture represents one real native attachment. Input arguments cannot choose its identity.
    def caller(name, params, context):
        return {'tool_name': name, 'tool_input': params, 'cwd': str(tmp_path),
                'session_id': 'one-gate-session'}, 'codex'
    monkeypatch.setattr(command_registry, '_host_policy_call', caller)
    calls = []
    monkeypatch.setattr(native_host_tools, '_broker',
                        lambda *args, **kwargs: calls.append((args, kwargs)) or {'ok': True})
    server = native_agent_mcp.build_server()

    def outer(arguments, tool='revit_execute_csharp', **changes):
        payload = {**caller(tool, arguments, None)[0],
                   'tool_name': 'mcp__' + SERVER_NAME + '__' + tool, **changes}
        return decision.decide(payload, 'codex')

    def native(arguments, tool='revit_execute_csharp'):
        result = asyncio.run(server.call_tool(tool, arguments))
        return result[1] if isinstance(result, tuple) else json.loads(result[0].text)

    def approve(arguments, tool='revit_execute_csharp'):
        held = outer(arguments, tool)
        assert held['verdict'] == 'ask' and held.get('hold'), held
        card = next(row for row in decision.ask_reviews() if row['id'] == held['hold'])
        result = founder_decision.ask_apply(card['id'], card['input_digest'], 'approve')
        assert result['status'] == 'approved', result
        admitted = outer(arguments, tool)
        assert admitted['verdict'] in ('allow', 'organize'), admitted
        assert calls == []  # Approve opens the permit; it does not replay the native action.

    return approve, native, outer, calls


def test_approved_identical_retry_executes_once_without_second_card(gate):
    approve, native, outer, calls = gate
    arguments = {'code': 'doc.Delete(new ElementId(42));'}
    approve(arguments)
    answer = native(arguments)
    assert answer.get('status') != 'Waiting for approval', answer
    assert len(calls) == 1
    assert not any(row['status'] == 'pending' for row in decision.ask_reviews())
    again = outer(arguments)
    assert again['verdict'] == 'ask', again
    assert len(calls) == 1


def test_different_call_does_not_take_the_admission(gate):
    approve, native, _, calls = gate
    approve({'code': 'doc.Delete(new ElementId(42));'})
    different = native({'code': 'doc.Delete(new ElementId(43));'})
    assert different.get('status') == 'Waiting for approval', different
    assert calls == []
    identical = native({'code': 'doc.Delete(new ElementId(42));'})
    assert identical.get('status') != 'Waiting for approval', identical
    assert len(calls) == 1


def test_native_cannot_reuse_consumed_permit(gate):
    approve, native, _, calls = gate
    arguments = {'code': 'doc.Delete(new ElementId(42));'}
    approve(arguments)
    first = native(arguments)
    assert first.get('status') != 'Waiting for approval', first
    second = native(arguments)
    assert second.get('status') == 'Waiting for approval', second
    assert len(calls) == 1


@pytest.mark.parametrize('changed', ['session', 'cwd', 'vendor', 'input'])
def test_receipt_is_bound_to_original_request_and_asker(gate, changed, tmp_path):
    approve, _, _, calls = gate
    arguments = {'code': 'doc.Delete(new ElementId(42));'}
    approve(arguments)
    event = {'vendor': 'codex', 'session': 'one-gate-session', 'cwd': str(tmp_path),
             'tool': 'revit_execute_csharp', 'input': arguments}
    asker = decision._asker(event)
    wrong = {**event, changed: {'code': 'doc.Delete(new ElementId(43));'} if changed == 'input' else 'other'}
    assert not decision._take_native_admission_here(wrong, asker, os.environ)
    assert decision._take_native_admission_here(event, asker, os.environ)
    assert not decision._take_native_admission_here(event, asker, os.environ)
    assert calls == []


@pytest.mark.parametrize('restriction', ['Plan only', 'Off'])
def test_current_refusals_still_win_over_outer_admission(gate, restriction):
    approve, native, _, calls = gate
    arguments = {'code': 'doc.Delete(new ElementId(42));'}
    approve(arguments)
    state = decision.state_directory(os.environ)
    if restriction == 'Off':
        (state / 'settings.json').write_text(json.dumps({'host_effects': {'revit': False}}))
    else:
        (state / 'settings' / 'permissions.json').write_text(json.dumps({'runMode': restriction}))
    with pytest.raises(Exception, match='Refused'):
        native(arguments)
    assert calls == []


def test_native_receipt_is_claimed_over_existing_owner_pipe(gate, monkeypatch):
    approve, native, _, calls = gate
    arguments = {'code': 'doc.Delete(new ElementId(42));'}
    approve(arguments)
    exchanges = []
    monkeypatch.setattr(decision, '_is_broker', lambda environment: False)
    def pipe(environment, request):
        request = json.loads(json.dumps(request))  # same envelope the real trusted pipe serializes
        assert request['op'] == 'take_native_admission'
        exchanges.append(request)
        return {'taken': decision._take_native_admission_here(request['event'], request['asker'], environment)}
    monkeypatch.setattr(decision, '_broker_call', pipe)
    assert native(arguments).get('status') != 'Waiting for approval'
    assert len(exchanges) == len(calls) == 1
    assert exchanges[0]['event']['input'] == arguments


@pytest.mark.parametrize('invalidated', ['expiry', 'settings', 'restart'])
def test_expired_revoked_or_forgotten_receipt_cannot_execute(gate, monkeypatch, invalidated):
    approve, native, _, calls = gate
    arguments = {'code': 'doc.Delete(new ElementId(42));'}
    approve(arguments)
    if invalidated == 'restart':
        decision._NATIVE_ADMISSIONS.clear()
    elif invalidated == 'expiry':
        for permit in decision._NATIVE_ADMISSIONS.values():
            permit['at'] = 0
    else:
        revision = decision._tools_version_floor(decision._settings_dir(os.environ))
        monkeypatch.setattr(decision, '_tools_version_floor', lambda path: revision + 1)
    answer = native(arguments)
    assert answer.get('status') == 'Waiting for approval', answer
    assert calls == []
