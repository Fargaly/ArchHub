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

import founder_decision


@pytest.fixture
def bound_script_card(monkeypatch):
    from nodelang import hook_decision as owner, host_brokers as brokers
    monkeypatch.setattr(owner, 'session_document', lambda event: None)
    monkeypatch.setattr(owner, '_hold_node', lambda *args: {})
    monkeypatch.setattr(owner, '_triage_facts', lambda *args: {})
    monkeypatch.setattr(brokers, '_LAST_DOCUMENT', {})

    def make(arguments=None, *, cache='', path='C:/fixture/B.rvt', title='Model B', binding=True, inferred=False):
        arguments = {'code': 'Doc.Regenerate();', 'transaction_name': 'Update model', **(arguments or {})}
        replay = {'kind': 'connector', 'connector': 'archhub.commands',
                  'action': 'revit_execute_csharp', 'arguments': arguments}
        model = {'path': path, 'title': title, 'incarnation': 'open-B'}
        expected = {'port': 48884, 'pid': 1, 'document': model} if binding else None
        monkeypatch.setattr(brokers, 'script_card_binding', lambda value: expected)
        monkeypatch.setitem(brokers._LAST_DOCUMENT, ('revit', 48884, 1), cache)
        monkeypatch.setattr(owner, '_ask_replay', lambda *args: replay)
        event = {'tool': 'revit_execute_csharp', 'input': arguments, 'vendor': 'Codex', 'session': 'cardname',
                 '_session_file': ('', {'title': 'Update model'}, {}), '_session_document': ({}, '')}
        digest = owner._call_digest(event, 'write', 'command')
        identity = owner._remember(event, 'write', 'command', digest, 'Update model', os.environ,
                                   replay=None if inferred else replay)
        row = owner._read_holds(owner._ask_path(os.environ))['holds'][identity]
        return row, expected
    return make


@pytest.mark.parametrize('inferred', [False, True])
def test_bound_card_uses_binding_instead_of_cached_model(bound_script_card, inferred):
    row, binding = bound_script_card(cache='Model A', inferred=inferred)
    assert row['script_binding'] == binding
    card = row['payload']
    assert card['model_name'] == 'Model B'
    assert card['what'] == 'Update model in Model B'
    assert card['effect'] == ('The script may change, delete in and save Model B (C:/fixture/B.rvt). '
                              'It runs on the model as it is when the script starts, including edits made while this card waits. If it saves, those edits are saved too.')


@pytest.mark.parametrize('key', ['model_name', 'model', 'document_name', 'document', 'host_document',
                                  'host_document_title', 'host_document_path', 'document_path', 'model_path'])
def test_bound_card_rejects_different_caller_model(bound_script_card, key):
    row, _ = bound_script_card({key: 'Model A'})
    assert 'script_binding' not in row
    assert row['payload']['model_name'] == 'Model A'


@pytest.mark.parametrize('path', ['C:/fixture/B.rvt', ''])
def test_bound_card_without_any_name_discloses_model_and_path(bound_script_card, path):
    row, _ = bound_script_card(path=path)
    assert row['payload']['model_name'] == 'Model B'
    assert row['payload']['what'] == 'Update model in Model B'
    assert (path or 'unsaved') in row['payload']['effect']


@pytest.mark.parametrize('path', ['C:/fixture/one/B.rvt', 'C:/fixture/two/B.rvt'])
def test_bound_card_same_title_discloses_distinct_path(bound_script_card, path):
    row, _ = bound_script_card({'model_name': 'Model B'}, path=path)
    assert row['payload']['model_name'] == 'Model B'
    assert path in row['payload']['effect']


def test_bound_card_long_path_effect_reaches_whatsapp(bound_script_card):
    from nodelang import hook_decision as owner, whatsapp_approvals
    row, _ = bound_script_card(path='C:/fixture/' + 'project-folder/' * 25 + 'B.rvt')
    card = next(card for card in owner.ask_reviews() if card['id'] == row['id'])
    assert card['scriptBound'] is True
    assert len(card['approvalContext']['effect']) > whatsapp_approvals._P['field_limit']
    assert card['approvalContext']['effect'] in whatsapp_approvals.card_text(card)


@pytest.mark.parametrize('title,path', [
    ('HVAC System', 'C:/Projects/HVAC System.rvt'),
    ('Tower', 'C:/Projects/{A1}/Tower.rvt'),
    ('Tower', 'C:/Projects/' + 'folder/' * 60 + 'Tower.rvt'),
])
@pytest.mark.parametrize('code', ['Doc.Regenerate();', ''])
def test_bound_effect_prose_paths_reach_home_and_whatsapp(bound_script_card, title, path, code):
    from nodelang import hook_decision as owner, whatsapp_approvals
    caller_effect = 'Only reads the model'
    row, _ = bound_script_card({'code': code, 'effect': caller_effect}, title=title, path=path)
    card = next(card for card in owner.ask_reviews() if card['id'] == row['id'])
    assert card['scriptBound'] is True
    for shown in (card['approvalContext']['effect'], whatsapp_approvals.card_text(card)):
        assert title in shown
        assert path in shown
        assert ('It runs on the model as it is when the script starts, including edits made while this card waits. '
                'If it saves, those edits are saved too.') in shown
        assert caller_effect not in shown
    assert row['payload']['effect'] == card['approvalContext']['effect']


@pytest.mark.parametrize('path,home_filtered', [
    ('C:/Projects/HVAC System.rvt', True),
    ('C:/Projects/{A1}/Tower.rvt', True),
    ('C:/Projects/' + 'folder/' * 60 + 'Tower.rvt', False),
])
def test_unbound_spoofed_bound_effect_stays_filtered(bound_script_card, path, home_filtered):
    from nodelang import hook_decision as owner, whatsapp_approvals
    effect = 'Change the model at ' + path
    row, _ = bound_script_card({'code': '', 'effect': effect, 'scriptBound': True,
                               'script_binding': {'document': {'path': path, 'title': 'Tower'}}}, binding=False)
    card = next(card for card in owner.ask_reviews() if card['id'] == row['id'])
    assert card['scriptBound'] is False
    if home_filtered:
        assert card['approvalContext']['effect'] == 'Edit the requested files.'
    else:
        assert card['approvalContext']['effect'] == effect
    assert effect not in whatsapp_approvals.card_text(card)


@pytest.mark.parametrize('spoof', [False, True])
def test_unbound_card_effect_keeps_whatsapp_limit(bound_script_card, spoof):
    from nodelang import hook_decision as owner, whatsapp_approvals
    effect = 'Change the requested model. ' * 25
    arguments = {'code': '', 'effect': effect}
    if spoof:
        arguments.update(scriptBound=True, script_binding={'document': {'title': 'Model B'}},
                         approvalContext={'effect': effect, 'scriptBound': True})
    row, _ = bound_script_card(arguments, binding=False)
    card = next(card for card in owner.ask_reviews() if card['id'] == row['id'])
    assert card['scriptBound'] is False
    shown = whatsapp_approvals._field(card['approvalContext']['effect'])
    assert len(shown) == whatsapp_approvals._P['field_limit']
    text = whatsapp_approvals.card_text(card)
    assert shown in text
    assert card['approvalContext']['effect'] not in text


@pytest.mark.parametrize('effect', [{'unexpected': 'object'}, ['unexpected', 'list'], 42])
def test_non_string_effect_card_has_safe_context(bound_script_card, effect):
    from nodelang import hook_decision as owner
    row, _ = bound_script_card({'code': '', 'effect': effect}, binding=False)
    card = next(card for card in owner.ask_reviews() if card['id'] == row['id'])
    assert card['payload']['effect'] == effect
    assert isinstance(card['approvalContext']['effect'], str)
    assert card['approvalContext']['effect'] == owner._card_value(card['approvalContext']['effect'])
    assert card['approvalContext']['effect'].startswith('Edit ')


def test_bound_card_unavailable_preserves_existing_payload(bound_script_card):
    from nodelang import hook_decision as owner
    row, _ = bound_script_card({'model_name': 'Model A'}, binding=False)
    assert 'script_binding' not in row
    expected = owner.ask_payload({'tool': 'revit_execute_csharp',
        '_session_file': ('', {'title': 'Update model'}, {})}, 'write', row['replay']['arguments'])
    assert row['payload'] == {**expected, 'project': 'Model A'}
    assert 'It runs on the model as it is when the script starts, including edits made while this card waits. If it saves, those edits are saved too.' not in row['payload']['effect']


def test_bound_card_stored_and_listed_model_agree(bound_script_card, monkeypatch):
    from nodelang import hook_decision as owner, host_brokers as brokers
    row, _ = bound_script_card(cache='Model A')
    monkeypatch.setattr(brokers, '_LAST_DOCUMENT', {('revit', 48884, 1): 'Model C'})
    monkeypatch.setattr(brokers, 'script_card_binding', lambda *_: pytest.fail('listing must not bind again'))
    listed = next(card for card in owner.ask_reviews() if card['id'] == row['id'])
    for card in (row['payload'], listed['payload']):
        assert card['model_name'] == 'Model B'
        assert card['what'] == 'Update model in Model B'
        assert card['effect'] == ('The script may change, delete in and save Model B (C:/fixture/B.rvt). '
                                  'It runs on the model as it is when the script starts, including edits made while this card waits. If it saves, those edits are saved too.')


def test_bound_card_busy_refusal_does_not_promise_kept_approval():
    from nodelang import hook_decision as owner
    shown = owner.render({'verdict': 'refuse', 'rules': ['app-busy'], 'notes': []}, 'codex')
    assert shown['hookSpecificOutput']['permissionDecisionReason'] == (
        'ArchHub refused: ArchHub could not answer this call; this call did not run. Run the same call again.. '
        'Everything else stays allowed.')


@pytest.mark.parametrize('key', ['document_path', 'model_path'])
def test_bound_card_reviewer_rejects_same_filename_different_full_path(bound_script_card, key):
    row, _ = bound_script_card({key: 'C:/other/B.rvt'})
    assert 'script_binding' not in row


@pytest.mark.parametrize('title,key,value', [
    ('Model B.rvt', 'model_name', 'Model B'),
    ('Model B', 'model_name', 'Model B.rvt'),
    ('Model B', 'document_path', 'c:/FIXTURE/b.RVT'),
    ('Model B', 'model_path', 'c:\\FIXTURE\\b.RVT'),
])
def test_bound_card_reviewer_equivalent_identity_still_binds(bound_script_card, title, key, value):
    row, binding = bound_script_card({key: value}, title=title)
    assert row.get('script_binding') == binding
    assert row['payload']['model_name'] == title
    assert row['payload']['what'] == 'Update model in ' + title
    assert row['payload']['effect'] == (
        'The script may change, delete in and save ' + title + ' (C:/fixture/B.rvt). '
        'It runs on the model as it is when the script starts, including edits made while this card waits. If it saves, those edits are saved too.')


def test_bound_card_reviewer_caller_effect_cannot_replace_binding_sentence(bound_script_card):
    from nodelang import hook_decision as owner
    row, binding = bound_script_card({'effect': 'Only reads the model'})
    assert row['script_binding'] == binding
    listed = next(card for card in owner.ask_reviews() if card['id'] == row['id'])
    for card in (row['payload'], listed['payload']):
        assert card['effect'] == ('The script may change, delete in and save Model B (C:/fixture/B.rvt). '
                                  'It runs on the model as it is when the script starts, including edits made while this card waits. If it saves, those edits are saved too.')


def test_decided_retention_bounds_5000_rows_and_read_cost(tmp_path):
    from nodelang import hook_decision as owner
    path = owner._ask_path(os.environ)
    old = time.time() - 8 * 86400
    rows = {}
    for i in range(5000):
        row = {'id': str(i), 'status': 'declined', 'at': old, 'input_digest': str(i)}
        row['record'] = {'decided': {'outcome': 'denied', 'when': '2020-01-01T00:00:00Z'}}
        rows[str(i)] = row
    rows['pending'] = {'id':'pending', 'status':'pending', 'at':time.time()}
    rows['recent'] = {'id':'recent', 'status':'approved', 'at':time.time(),
                      'record':{'decided':{'outcome':'approved', 'when':owner._approval_now()}}}
    owner._write_holds(path, {'holds': rows})
    started = time.perf_counter()
    for _ in range(20):
        read = owner._read_holds(path)
    elapsed = time.perf_counter() - started
    assert set(read['holds']) == {'pending', 'recent'}
    assert path.stat().st_size < 2_000
    assert elapsed / 20 < 0.05
    print(f"5000 decided rows: retained={len(read['holds'])}, bytes={path.stat().st_size}, read_ms={elapsed * 50:.2f}")


@pytest.mark.parametrize('loss', ['restart', 'expiry'])
def test_unused_approval_gets_one_refusal_then_one_new_card(tmp_path, monkeypatch, loss):
    from nodelang import hook_decision as owner
    monkeypatch.setattr(owner, '_private_pushes', lambda *args: False)
    first = _ask_push('restart-terminal', tmp_path)
    _approve(first['hold'])
    old = _rows()[first['hold']]
    if loss == 'restart':
        monkeypatch.setattr(owner, '_sealed', lambda *args: False)
        monkeypatch.setattr(owner, 'NOTICE_SECTIONS', [])
        owner._PERMITS.clear()
        owner.settle_unsealed_approvals()
    else:
        now = time.time()
        monkeypatch.setattr(time, 'time', lambda: now + owner.APPROVAL_NODE['params']['expire_seconds'] + 5)
    answer = _ask_push('restart-terminal', tmp_path)
    assert answer['rules'] == ['fresh-yes-needed']
    wire = owner.render(answer, 'codex')['hookSpecificOutput']
    assert wire['permissionDecision'] == 'deny'
    assert 'ask once more' in wire['permissionDecisionReason']
    assert 'already decided' not in wire['permissionDecisionReason']
    assert not any(c['status'] == 'pending' for c in owner.ask_reviews())
    fresh = _ask_push('restart-terminal', tmp_path)
    assert fresh['verdict'] == 'ask' and fresh['hold'] != first['hold']
    assert _ask_push('restart-terminal', tmp_path)['hold'] == fresh['hold']
    assert [c['id'] for c in owner.ask_reviews() if c['status'] == 'pending'] == [fresh['hold']]
    assert owner._take_permit_here(old['input_digest'], old['asker'], card=first['hold']) is False
    closed = _rows()[first['hold']]
    assert closed['status'] == 'expired' and closed['permit_open'] is False
    assert closed['record']['decided'] == old['record']['decided']


@pytest.mark.parametrize('outcome', ['denied', 'used'])
@pytest.mark.parametrize('restart', [False, True])
def test_denied_approvals_stay_quiet_and_used_approvals_get_a_new_card(tmp_path, monkeypatch, outcome, restart):
    from nodelang import hook_decision as owner
    first = _ask_push('quiet', tmp_path)
    if outcome == 'used':
        _approve(first['hold'])
        assert _ask_push('quiet', tmp_path)['verdict'] in ('allow', 'organize')
        assert _rows()[first['hold']]['permit_consumed'] is True
    else:
        founder_decision.ask_apply(first['hold'], _rows()[first['hold']]['input_digest'], 'deny')
    if restart:
        monkeypatch.setattr(owner, '_sealed', lambda *args: False)
        monkeypatch.setattr(owner, 'NOTICE_SECTIONS', [])
        owner._PERMITS.clear()
        owner.settle_unsealed_approvals()
    now = time.time()
    monkeypatch.setattr(time, 'time', lambda: now + 7 * 86400 - 5)
    if outcome == 'used':
        fresh = _ask_push('quiet', tmp_path)
        assert fresh['verdict'] == 'ask' and fresh['hold'] != first['hold']
        assert _ask_push('quiet', tmp_path)['hold'] == fresh['hold']
        assert [c['id'] for c in owner.ask_reviews() if c['status'] == 'pending'] == [fresh['hold']]
        return
    for _ in range(2):
        assert _ask_push('quiet', tmp_path)['rules'] == ['already-decided']
    assert not any(c['status'] == 'pending' for c in owner.ask_reviews())


@pytest.mark.parametrize('loss', ['restart', 'expiry'])
def test_parallel_retries_of_lost_approval_make_one_card(tmp_path, monkeypatch, loss):
    from nodelang import hook_decision as owner
    first = _ask_push('parallel-recovery', tmp_path)
    _approve(first['hold'])
    if loss == 'restart':
        monkeypatch.setattr(owner, '_sealed', lambda *args: False)
        monkeypatch.setattr(owner, 'NOTICE_SECTIONS', [])
        owner._PERMITS.clear()
        owner.settle_unsealed_approvals()
    else:
        now = time.time()
        monkeypatch.setattr(time, 'time', lambda: now + owner.APPROVAL_NODE['params']['expire_seconds'] + 5)
    start, answers, errors = threading.Barrier(8), [], []

    def retry():
        try:
            start.wait(timeout=10)
            answers.append(_ask_push('parallel-recovery', tmp_path))
        except Exception as error:
            errors.append(error)

    workers = [threading.Thread(target=retry) for _ in range(8)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(30)
    assert not errors and len(answers) == 8
    assert sum(answer['rules'] == ['fresh-yes-needed'] for answer in answers) == 1
    cards = {answer['hold'] for answer in answers if answer['verdict'] == 'ask'}
    assert len(cards) == 1 and first['hold'] not in cards
    assert {c['id'] for c in owner.ask_reviews() if c['status'] == 'pending'} == cards


@pytest.mark.parametrize('restart', [False, True])
def test_waiting_acp_agent_recovers_only_with_a_fresh_approval(monkeypatch, restart):
    from nodelang import acp_client, hook_decision as owner
    monkeypatch.setattr(acp_client, 'CHAT_ACTIONS', True)
    monkeypatch.setattr(acp_client, '_guards_refuse', lambda *args: None)
    monkeypatch.setattr(owner, 'NOTICE_SECTIONS', [])
    hold, digest = owner.agent_permission(os.environ, 'Codex', 'Edit model', 'write', {'path': 'model.rvt'}, 'waiter')
    founder_decision.ask_apply(hold, digest, 'approve', os.environ)
    owner._PERMITS.clear()
    if restart:
        sealed = owner._sealed
        monkeypatch.setattr(owner, '_sealed', lambda *args: False)
        owner.settle_unsealed_approvals()
        monkeypatch.setattr(owner, '_sealed', sealed)

        def approve_replacement(_seconds):
            pending = [card for card in owner.ask_reviews() if card['status'] == 'pending']
            assert len(pending) == 1 and pending[0]['id'] != hold
            assert owner._take_permit_here(digest, _rows()[hold]['asker'], card=hold) is False
            _approve(pending[0]['id'])

        monkeypatch.setattr(acp_client.time, 'sleep', approve_replacement)
    refused = []
    waiter = acp_client.approve_card('Codex', time.monotonic() + 30, refused=refused.append)
    answer = waiter({'sessionId': 'waiter', 'toolCall': {'title': 'Edit model', 'kind': 'edit', 'rawInput': {'path': 'model.rvt'}},
                     'options': [{'kind': 'allow_once', 'optionId': 'yes'}, {'kind': 'reject_once', 'optionId': 'no'}]}, {}, {})
    if restart:
        assert answer == {'outcome': 'selected', 'optionId': 'yes'}
        assert refused == []
        assert not any(card['status'] == 'pending' for card in owner.ask_reviews())
    else:
        assert answer == {'outcome': 'selected', 'optionId': 'no', 'reason': owner.DECIDED_REFUSAL}
        assert refused == [owner.DECIDED_REFUSAL]


def test_home_decided_approval_in_real_chromium(tmp_path, monkeypatch):
    import subprocess
    from test_task_session_roundtrip import _isolate, _Studio
    from nodelang import hook_decision as owner
    from nodelang.nograph_server import NoGraphServer
    cache = os.environ['PLAYWRIGHT_BROWSERS_PATH']
    _isolate(monkeypatch, tmp_path / 'desktop')
    (tmp_path / 'desktop/USERPROFILE/AppData/Roaming').mkdir(parents=True)
    monkeypatch.setattr(NoGraphServer, '_probe_hosts', staticmethod(lambda: []))
    monkeypatch.setattr(NoGraphServer, '_start_admitted_services', lambda self: None)
    server = NoGraphServer(Path(os.environ['ARCHHUB_TEST_STATE_DIR'])).start()
    client = _Studio(server)
    try:
        ids = []
        for number in range(4):
            params = {'code': '// C_SHARP_SENTINEL\n' + 'var a = 1;\n' * 300 + str(number),
                      'transaction_name':'Rename walls', 'transaction':True}
            event = {'tool':'revit_execute_csharp',
                     'input':{'connector':'archhub.commands','arguments':params},
                     'vendor':'archhub','session':'commands'}
            digest = owner._call_digest(event, 'write', 'command')
            ids.append(owner._remember(event, 'write', 'command', digest, 'Edit model', os.environ,
                replay={'kind':'connector','connector':'archhub.commands','action':'revit_execute_csharp','arguments':params}))
        held = owner._read_holds(owner._ask_path(os.environ))
        held['holds'][ids[2]]['at'] -= owner.APPROVAL_NODE['params']['expire_seconds'] + 1
        owner._stamp_decision(held['holds'][ids[3]], 'founder', 'denied')  # a legacy row wrongly left pending
        owner._write_holds(owner._ask_path(os.environ), held)
        assert not owner.needs_founder(ids[2]) and not owner.needs_founder(ids[3])
        root = Path(__file__).resolve().parents[2]
        result = subprocess.run(['node','02.TESTS/tests_js/home_decided_approval.cjs'], cwd=root,
            input=json.dumps({'url':server.public_url,'cookie':server._cookie_token,'browserCache':cache,
                'expired':ids[2],'decided':ids[3],'screenshot':str(tmp_path / 'home-closed.png')}),
            capture_output=True,text=True,encoding='utf-8',timeout=90,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        print(result.stdout, flush=True)
        if result.returncode:
            print(result.stderr, flush=True)
        assert result.returncode == 0, result.stdout + result.stderr
    finally:
        client.close()
        server.close()


@pytest.mark.parametrize('decided', [False, True])
def test_legacy_pending_row_is_terminal_to_its_waiter(decided):
    from nodelang import hook_decision as owner
    hold, _digest = _card()
    path = owner._ask_path(os.environ)
    held = owner._read_holds(path)
    row = held['holds'][hold]
    if decided:
        owner._stamp_decision(row, 'founder', 'denied')
    else:
        row['at'] -= owner.APPROVAL_NODE['params']['expire_seconds'] + 1
    owner._write_holds(path, held)
    assert owner.approval_status(os.environ, hold) == 'expired'
    assert not any(c['status'] == 'pending' for c in owner.ask_reviews())


def test_code_disclosure_keeps_every_command_in_the_reviewed_batch():
    from nodelang import hook_decision as owner
    payload = owner.ask_payload({'tool':'archhub.commands'}, 'write', {'commands':[
        {'arguments':{'code':'first();', 'transaction_name':'Rename walls', 'document_name':'Test model', 'view_name':'Ground Floor'}},
        {'arguments':{'code':'second();'}}]}, git=False)
    assert payload['code'] == 'first();\n\nsecond();'
    assert payload['what'] == 'Rename walls in Test model / Ground Floor'
    assert 'run' not in payload


def test_direct_revit_hold_returns_plain_refusal_after_its_decision():
    from nodelang import hook_decision as owner
    params = {'code':'result = 1;', 'transaction_name':'Edit walls', 'transaction':True}
    hold = owner.held_effect_card('revit_execute_csharp', params, 'Edit walls', os.environ)
    row = owner._read_holds(owner._ask_path(os.environ))['holds'][hold]
    founder_decision.ask_apply(hold, row['input_digest'], 'deny', os.environ)
    with pytest.raises(owner._AlreadyDecided, match='already decided') as refusal:
        owner.held_effect_card('revit_execute_csharp', params, 'Edit walls', os.environ)
    assert str(refusal.value) == owner.DECIDED_REFUSAL
    assert not any(c['status'] == 'pending' for c in owner.ask_reviews())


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
    hook_decision.write_permissions({"tools": {"revit": "Allowed", "revit_execute_csharp": "Allowed"}}, capability=founder_decision.CAPABILITY)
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


@pytest.mark.parametrize("session, data, tools, expected", [
    # a typed verb on his own Revit on this PC under a program-only Allowed: no sharing card, but the outbound-risk
    # check holds it as the installed build did (effects r5, 4b0a22526a19 #2)
    ("", {"engine": "revit.verb", "params": {"operation": "revit.set_parameter", "value": "A"}}, {"revit": "Allowed"},
     ("ask", "risky-action")),
    # relayed from another machine: keeps Review before sharing whatever he Allowed
    ("archhub-remote-relay", {"engine": "revit.verb", "params": {"operation": "revit.set_parameter", "value": "A"}},
     {"revit": "Allowed"}, ("ask", "review-before-sharing")),
    # an engine that itself shares or uploads leaves his account: keeps Review before sharing
    ("", {"engine": "excel.share_workbook", "params": {"path": "C:\\w\\a.xlsx"}}, {"office": "Allowed"},
     ("ask", "review-before-sharing")),
    # a typed verb whose target is a network share leaves his PC
    ("", {"engine": "revit.verb", "params": {"operation": "revit.export", "path": "\\\\server\\share\\a.ifc"}},
     {"revit": "Allowed"}, ("ask", "review-before-sharing")),
    # free code can write or send anywhere: an Allowed local script always keeps the sharing check
    ("", {"engine": "revit.verb", "params": {"code": 'doc.SaveAs(@"\\\\server\\share\\a.rvt");'}},
     {"revit": "Allowed"}, ("ask", "review-before-sharing")),
    ("", {"engine": "revit.verb", "params": {"code": 'new WebClient().UploadFile(u, f);'}}, {"revit": "Allowed"},
     ("ask", "review-before-sharing")),
    ("", {"engine": "revit.verb", "params": {"code": 'p.Set("A");'}}, {"revit": "Allowed"},
     ("ask", "review-before-sharing")),
], ids=["local-verb", "relayed", "share-engine", "unc-verb", "unc-script", "upload-script", "plain-script"])
def test_a_host_allowed_skips_the_sharing_card_only_for_a_local_host_effect(session, data, tools, expected):
    """Design owner, Codex effects judges c5b633f161a4 and 712a6a8b959c: only a typed verb with a local target skips
    the sharing card; a relayed call, a sending engine, an off-PC target and any free script keep it (fail closed)."""
    from nodelang import hook_decision
    permissions = hook_decision.read_permissions(os.environ)
    permissions["tools"] = tools
    event = {"tool": "host.exec", "input": data, "cwd": "", "session": session}
    assert hook_decision.mode_verdict(event, "send", permissions, os.environ,
                                      {"mode": "Run, ask for risky"}) == expected


def _host_verdict(tool, data, action, tools, mode, event_out=None, review=True):
    from nodelang import hook_decision
    permissions = hook_decision.read_permissions(os.environ)
    permissions["tools"] = tools
    permissions["reviewBeforeSharing"] = review
    event = {"tool": tool, "input": data, "cwd": "", "session": ""}
    if event_out is not None:
        event_out.append(event)
    return hook_decision.mode_verdict(event, action, permissions, os.environ, {"mode": mode})


@pytest.mark.parametrize("mode, tool, action", [
    ("Run, ask for risky", "host.exec", "send"),  # route 1: his Allowed in an asking run mode
    ("Approved up front", "write", "write"),      # route 2: Approved up front (the canvas {host, code} form)
], ids=["allowed", "approved-up-front"])
@pytest.mark.parametrize("program, destructive, edit", [
    ("max", ("resetMaxFile #noPrompt", 'saveMaxFile @"C:\\\\scene.max"', "delete $"), "$.wirecolor = red"),
    ("acad", ("acDoc.CloseAndSave(path);", "Application.DocumentManager.MdiActiveDocument.CloseAndSave(path);"),
     "var line = new Line(p1, p2); btr.AppendEntity(line);"),
], ids=["max", "acad"])
def test_the_one_risky_decision_holds_an_allowed_delete_on_every_route_but_runs_an_edit(
        mode, tool, action, program, destructive, edit):
    """Coordinator e81cf: one risky-action decision on every allow route for a program with no effect check; plain
    edits he Allowed still run, and only Run without asking skips it. A host.exec script keeps the sharing check
    (Codex effects judge 712a6a8b959c), so the risky decision is shown with Review before sharing switched off."""
    def data(code):
        return ({"engine": program + ".exec", "params": {"code": code}} if tool == "host.exec"
                else {"host": program, "code": code})
    for code in destructive:
        assert _host_verdict(tool, data(code), action, {program: "Allowed"}, mode, review=tool != "host.exec") == \
            ("ask", "risky-action"), code
        if tool == "host.exec":
            assert _host_verdict(tool, data(code), action, {program: "Allowed"}, mode) == \
                ("ask", "review-before-sharing"), code
    # Effects r5 (4b0a22526a19 #2, installed shape): a program-only Allowed host.exec edit in Run, ask for risky is
    # held by the outbound-risk check; on the Approved-up-front route the edit runs.
    assert _host_verdict(tool, data(edit), action, {program: "Allowed"}, mode, review=tool != "host.exec") == (
        ("ask", "risky-action") if tool == "host.exec" else None)
    assert _host_verdict(tool, data(destructive[0]), action, {program: "Allowed"}, "Run without asking",
                         review=tool != "host.exec") is None


@pytest.mark.parametrize("mode, tool, action", [
    ("Run, ask for risky", "host.exec", "send"), ("Approved up front", "write", "write"),
], ids=["allowed", "approved-up-front"])
def test_revit_risky_words_card_like_every_program(mode, tool, action):
    """Effects review 853be2354b30 #3 (design owner: remove, fail closed): the program-wide Revit route that ran a
    delete or sync under his Allowed with only the effect check is removed; it waits on the risky-action card like
    every other program. An edit still runs. Shown with Review before sharing off: a host.exec script keeps the
    sharing check (Codex effects judge 712a6a8b959c)."""
    def data(code):
        return ({"engine": "revit.verb", "params": {"code": code}} if tool == "host.exec"
                else {"host": "revit", "code": code})
    for code, risky in (("Doc.Delete(new ElementId(7));", True), ("Doc.SynchronizeWithCentral(t, s);", True),
                        ('w.LookupParameter("Mark").Set("A1");', False)):
        verdict = _host_verdict(tool, data(code), action, {"revit": "Allowed"}, mode, review=tool != "host.exec")
        # effects r5 (installed shape): under a program-only Allowed the host.exec edit is held too
        assert verdict == (("ask", "risky-action") if risky or tool == "host.exec" else None), code
        if tool == "host.exec":
            assert _host_verdict(tool, data(code), action, {"revit": "Allowed"}, mode) == \
                ("ask", "review-before-sharing"), code


@pytest.mark.parametrize("operation", ["revit.delete_elements", "revit.sync_with_central", "revit.save_as"])
def test_a_typed_revit_verb_under_allowed_makes_no_card_and_goes_to_the_effect_check(operation):
    """Design owner: effects review 853be2354b30 #3 is accepted for scripts only. A typed Revit verb (an operation,
    no script in the call) under the tool's own Allowed makes no card: it runs marked for B11's effect check. Under a
    program-only Allowed the installed build's outbound-risk check holds it (effects r5, 4b0a22526a19 #2, design
    owner: the installed shape wins). The same delete sent as a script waits on the card (control)."""
    events = []
    typed = {"engine": "revit.verb", "params": {"operation": operation, "ids": [7]}}
    assert _host_verdict("host.exec", typed, "send", {"host.exec": "Allowed"}, "Run, ask for risky", events,
                         review=False) is None, operation
    assert events[0].get("_effect_check") is True, operation
    assert _host_verdict("host.exec", typed, "send", {"revit": "Allowed"}, "Run, ask for risky",
                         review=False) == ("ask", "risky-action"), operation
    script = {"engine": "revit.verb", "params": {"code": "Doc.Delete(new ElementId(7));"}}
    assert _host_verdict("host.exec", script, "send", {"revit": "Allowed"}, "Run, ask for risky",
                         review=False) == ("ask", "risky-action")


def test_a_host_only_allowed_relay_script_that_sends_still_gets_its_card():
    """Effects r5 (4b0a22526a19 #2, design owner: installed build's shape): a host-only Allowed (the program, not the
    tool) no longer returns before the outbound-risk check. In Run, ask for risky with Review before sharing off, a
    relay script with no destructive model call that sends outward is held, as the base held it."""
    script = {"engine": "acad.exec", "params": {"code": 'var web = new System.Net.WebClient(); '
                                                         'web.UploadString("https://example.org/in", "x");'}}
    verdict = _host_verdict("host.exec", script, "send", {"acad": "Allowed"}, "Run, ask for risky", review=False)
    assert verdict is not None and verdict[0] == "ask", verdict


@pytest.mark.parametrize("mode", ["Run, ask for risky", "Approved up front"])
def test_a_canvas_host_write_honours_its_hosts_ask_even_with_write_allowed(mode):
    """Codex B8 P1 (reviews 2 and 3): _admit_write submits tool "write"; write Allowed must not bypass revit Ask, in
    an asking run mode or Approved up front."""
    assert _host_verdict("write", {"host": "revit", "code": "p.Set(3);"}, "write",
                         {"write": "Allowed", "revit": "Ask"}, mode) == ("ask", "tool-ask")


@pytest.mark.parametrize("code", [
    "Doc.SynchronizeWithCentral(t, s);", "Doc.SaveCloudModel(id, guid, name);", "otherDoc.Close(true);",
    "doc.CloseAndSave(path);", "saveMaxFile @\"C:\\\\x.max\"", "resetMaxFile #noPrompt", "doc.SaveAs(path, opts);",
    "typeof(Document).GetMethod(\"De\" + \"lete\").Invoke(Doc, args);", "execute (\"save\" + \"MaxFile\")",
    "Doc.GetType().InvokeMember(name, flags, null, Doc, args);", "delete $", "rs.DeleteObjects(ids)",
    "sc.doc.Objects.Delete(guid, True)", "bpy.ops.wm.save_mainfile()", "bpy.data.objects.remove(obj)",
    "Application.DocumentManager.MdiActiveDocument.CloseAndSave(path);", "typeof(Document).GetMethod(\"Delete\")",
    # Codex B8 review 3: a delegate built at run time
    "var f = (Func<ElementId,ICollection<ElementId>>)Delegate.CreateDelegate(\n"
    "    typeof(Func<ElementId,ICollection<ElementId>>), Doc, \"De\"+\"lete\");\nf(id);",
    "var m = typeof(Document).GetMethod(name); var d = m.CreateDelegate(t);",
    "var call = Expression.Lambda<Action>(body).Compile(); call();", "dynamic d = Doc; d.Run(id);",
])
def test_the_risky_filter_holds_delete_save_close_sync_reset_and_dynamic_calls(code):
    from nodelang.hook_decision import _risky_host_write
    assert _risky_host_write({"code": code}), code


@pytest.mark.parametrize("program, engine, code, risky", [
    # Codex B8 review 4 item 3: the host runtime handles are the application; simple aliases of a document count
    ("max", "max.python", "rt.delete(rt.objects)", True),
    ("max", "max.python", "rt.resetMaxFile(rt.name('noPrompt'))", True),
    ("max", "max.python", "import pymxs\npymxs.runtime.saveMaxFile(path)", True),
    ("revit", "revit.execute_csharp", "var d = Doc;\nd.Delete(id);", True),
    ("acad", "acad.execute_csharp", "Document d = acDoc;\nvar e = d;\ne.CloseAndSave(path);", True),
    ("rhino", "rhino.exec", "d = scriptcontext.doc\nd.Objects.Delete(guid, True)", True),
    ("rhino", "rhino.exec", "items = []\nd = items\nd.remove(x)", False),
    # Codex B8 review 4 item 5: each language's comments, with or without a following space; never inside strings
    ("rhino", "rhino.exec", "#rs.DeleteObjects(ids)\nx = 1", False),
    ("max", "max.exec", "--resetMaxFile #noPrompt\n$.wirecolor = red", False),
    ("max", "max.exec", "resetMaxFile #noPrompt -- reset the scene", True),
    ("revit", "revit.execute_csharp", "int i = 3; i--; Doc.Delete(id);", True),
    ("rhino", "rhino.exec", "label = 'see #1'; rs.DeleteObjects(ids)", True),
    ("revit", "revit.execute_csharp", "var url = \"http://x\"; Doc.Delete(id); // done", True),
])
def test_the_risky_filter_knows_host_runtimes_aliases_and_each_languages_comments(program, engine, code, risky):
    from nodelang.hook_decision import _risky_host_write, _script_language
    assert _risky_host_write({"code": code}, _script_language(program, engine)) is risky, code


@pytest.mark.parametrize("code, risky", [
    # Codex B8 review 5, on the Python syntax tree: an f-string's expressions are code, literal text is not
    ('label = f"{bpy.ops.object.delete()}"', True),
    ('label = f"bpy.ops.object.delete() is the old way"', False),
    # a # inside a string is not a comment, and the code exec runs is judged
    ('label = "#"; exec("bpy.ops.object.delete()")', True),
    ('exec("x = 1")', False),
    ("exec(prefix + 'delete()')", True),  # built at run time
    ("getattr(bpy.ops.object, name)()", True),
    # aliases in statement order: reassignment drops one, and a later handle makes one again
    ("d = scriptcontext.doc\nd = [1]\nd.remove(1)", False),
    ("d = [1]\nd = scriptcontext.doc\nd.Objects.Delete(g)", True),
    ("def f(:\n    pass", True),  # does not parse: asks
])
def test_python_host_code_is_judged_on_its_syntax_tree(code, risky):
    from nodelang.hook_decision import _risky_host_write
    assert _risky_host_write({"code": code}, "python") is risky, code


@pytest.mark.parametrize("code, risky", [
    # Codex B8 review 5 on the C# syntax tree (tree-sitter-c-sharp): verbatim text with "" and a trailing backslash is
    # text, an interpolation hole is code, literal text is not
    ('var p = @"C:\\temp\\"; Doc.Delete(id);', True),
    ('var q = @"say ""hi"" then Doc.Delete(id)"; p.Set(1);', False),
    ('var s = $"{Doc.Delete(id)}";', True),
    ('var s = $"Doc.Delete(id) was the old way {n}";', False),
    ('var s = $@"{uidoc.Document.Close(true)}";', True),
    ('var f = (Func<ElementId, ICollection<ElementId>>)Delegate.CreateDelegate(t, Doc, "De" + "lete"); f(id);', True),
    ('typeof(Document).GetMethod(name).Invoke(Doc, args);', True),
    ('typeof(Wall).GetMethod("Flip").Invoke(w, null);', False),
    ("dynamic d = Doc; d.Run(id);", True),
    ("items.Remove(item); form.Close(); Application.Current.Dispatcher.Invoke(work);", False),
    ("var x = ;", True),  # the parser does not accept it: asks
])
def test_csharp_host_code_is_judged_on_its_syntax_tree(code, risky):
    from nodelang.hook_decision import _risky_host_write
    assert _risky_host_write({"code": code}, "csharp") is risky, code


@pytest.mark.parametrize("code, risky", [
    # no maintained MAXScript grammar exists: what the rules cannot see through asks
    ("execute (cmd + \"()\")", True),
    ('fileIn "C:\\\\scripts\\\\cleanup.ms"', True),
    ('python.Execute "import os"', True),
    ('print "unterminated', True),
    ("for o in objects do (o.wirecolor = red", True),  # unbalanced brackets
    ("$.wirecolor = red\nfor o in selection do o.pos.z += 10", False),
])
def test_maxscript_the_rules_cannot_classify_fails_closed(code, risky):
    from nodelang.hook_decision import _risky_host_write
    assert _risky_host_write({"code": code}, "maxscript") is risky, code


@pytest.mark.parametrize("code, risky", [
    ("var d = Doc;\nd = other;\nd.Delete(id);", False),   # reassigned to something that is not a handle
    ("var d = other;\nd = Doc;\nd.Delete(id);", True),
])
def test_a_csharp_alias_is_judged_by_what_it_holds_at_the_call(code, risky):
    from nodelang.hook_decision import _risky_host_write
    assert _risky_host_write({"code": code}, "csharp") is risky, code


@pytest.mark.parametrize("code", [
    "using (var t = new Transaction(Doc, \"x\")) { t.Start(); p.Set(3.0); t.Commit(); }",
    "async Task Run() { await Task.Delay(1); }", "var rx = new Regex(\"a\"); m = re.compile(\"b\")",
    "$.wirecolor = red", "Application.Current.Dispatcher.BeginInvoke(work);",
    # coordinator e81cf (no card flood): ordinary collection and window calls on any other receiver
    "items.Remove(item);", "Application.Current.Dispatcher.Invoke(work);", "form.Close();", "lookup.Remove(key);",
    "Application.Current.MainWindow.Close();", "this.Close();", "typeof(Wall).GetMethod(\"Flip\")",
    # Codex B8 review 3: ordinary collection, cache, dialog and UI calls; a Max user property named "Save"
    "ids.Remove(id);", "cache.Remove(\"wall\");", "dialog.Close();", "rt.setUserProp(rt.selection[0], \"Save\", \"yes\")",
    # comments and string literals are not calls
    "// doc.Delete(id) was the old way\np.Set(1);", "/* resetMaxFile #noPrompt */ $.wirecolor = red",
    "TaskDialog.Show(\"Note\", \"call doc.Delete(id) to remove it\");", "# rs.DeleteObjects(ids) later\nx = 1",
])
def test_the_risky_filter_lets_plain_edits_run(code):
    from nodelang.hook_decision import _risky_host_write
    assert not _risky_host_write({"code": code}), code


@pytest.mark.parametrize("host", ["revit", "autocad", "max"])
def test_host_write_in_run_without_asking_waits_for_nothing_and_off_refuses(host):
    from nodelang import hook_decision

    settings = hook_decision.state_directory(os.environ) / "settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"host_effects": {host: True}}), encoding="utf-8")
    event = {"tool": "host.exec", "input": {"host": host}, "cwd": "", "session": ""}
    permissions = hook_decision.read_permissions(os.environ)
    for tools in ({}, {"host.exec": "Ask"}, {host: "Off", "host.exec": "Allowed"}):
        permissions["tools"] = tools
        verdict = hook_decision.mode_verdict(event, "write", permissions, os.environ, {"mode": "Run without asking"})
        assert verdict == (("refuse", "tool-off") if "Off" in tools.values() else None), (tools, verdict)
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
    founder_decision.ask_apply(hold, digest, "approve")
    then = hook_decision.time.time()
    limit = hook_decision.APPROVAL_NODE["params"]["expire_seconds"]
    monkeypatch.setattr(hook_decision.time, "time", lambda: then + limit + 1)
    assert not hook_decision._take_permit(digest, os.environ, _rows()[hold]['asker'])


def test_restart_releasing_approval_stays_decided_without_replacement(tmp_path, monkeypatch):
    from nodelang import hook_decision as owner

    first = _ask_push('interrupted-release', tmp_path)
    _approve(first['hold'])
    path = owner._ask_path(os.environ)
    held = owner._read_holds(path)
    held['holds'][first['hold']].update(status='releasing', releasing_at=time.time())
    owner._write_holds(path, held)
    monkeypatch.setattr(owner, '_sealed', lambda *args: False)
    monkeypatch.setattr(owner, 'NOTICE_SECTIONS', [])
    owner._PERMITS.clear()

    assert owner.settle_unsealed_approvals() == 1
    for _ in range(3):
        assert _ask_push('interrupted-release', tmp_path)['rules'] == ['already-decided']
    row = _rows()[first['hold']]
    assert row['status'] == 'failed' and row['permit_open'] is False
    assert row['error'] == 'Outcome unknown after interrupted release.'
    assert 'freshYes' not in row
    assert set(_rows()) == {first['hold']}
    assert not any(c['status'] == 'pending' for c in owner.ask_reviews())


def test_stale_releasing_approval_has_unknown_outcome():
    # legacy-input fixture: the planted rows below are deliberate migration input, as an older build left them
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
    assert founder_decision.ask_apply(hold, digest, decision)['status'] == status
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
            founder_decision.ask_apply(hold, digest, 'approve')
    finally:
        reader.close()
    assert _rows()[hold]['status'] == 'pending'                          # not `releasing`, not closed
    assert hook_decision._take_permit(digest, os.environ, _rows()[hold]['asker']) is False       # nothing was granted by the failed click
    assert founder_decision.ask_apply(hold, digest, 'approve')['status'] == 'approved'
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
    assert founder_decision.ask_apply(hold, digest, 'approve')['status'] == 'approved'
    assert ran == ['connector'] and _rows()[hold]['status'] == 'approved'
    assert founder_decision.ask_apply(hold, digest, 'approve')['status'] == 'approved' and ran == ['connector']   # never replayed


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
        assert founder_decision.ask_apply(hold, digest, 'deny')['status'] == 'declined'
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
    # legacy-input fixture: the planted rows below are deliberate migration input, as an older build left them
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
    assert founder_decision.ask_apply(hold, _rows()[hold]['input_digest'], 'approve')['status'] == 'approved'


def test_another_askers_identical_command_is_not_released_by_this_cards_approval(tmp_path):
    from nodelang import hook_decision
    # Two agents that report no session of their own send the identical command: the digest alone cannot tell them
    # apart, so a permit is never shared on it.
    first = _ask_push('', tmp_path)
    assert first['verdict'] == 'ask', first
    _approve(first['hold'])
    other = _ask_push('', tmp_path)
    assert other['verdict'] == 'refuse' and other['rules'] == ['already-decided'], other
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
        founder_decision.ask_apply(first['hold'], row['input_digest'], 'approve')
    assert hook_decision._take_permit(row['input_digest'], os.environ, row.get('asker')) is False
    assert _ask_push('session-a', tmp_path)['verdict'] == 'ask'
    assert _rows()[first['hold']]['status'] == 'withdrawn'


def test_an_expired_permit_stays_unusable_after_fresh_approval(tmp_path, monkeypatch):
    """Admission 9ad101ffc6da (design owner ruling b): a permit's age starts when its card was made, as in build
    20261207-1836-0b5c1c3; approving it never resets or extends that age. A card older than the expiry gives no
    usable permit. STALEAPPROVAL extends D-085 recovery to unused expiry: only a fresh card gives one use. Both cards are made by the hook and
    approved through his Approve (the product path), never planted."""
    from nodelang import hook_decision
    expiry = hook_decision.APPROVAL_NODE["params"]["expire_seconds"]
    now = time.time
    old = _ask_push('s-expiry', tmp_path)
    _approve(old['hold'])
    monkeypatch.setattr(time, 'time', lambda: now() + expiry + 5)
    row = _rows()[old['hold']]
    assert hook_decision._take_permit_here(row['input_digest'], row['asker']) is False
    assert _ask_push('s-expiry', tmp_path)['rules'] == ['fresh-yes-needed']
    assert hook_decision._take_permit_here(row['input_digest'], row['asker']) is False
    fresh = _ask_push('s-expiry', tmp_path)
    assert fresh['hold'] != old['hold']
    _approve(fresh['hold'])
    assert hook_decision._take_permit_here(row['input_digest'], row['asker'], card=old['hold']) is False
    row = _rows()[fresh['hold']]
    assert hook_decision._take_permit_here(row['input_digest'], row['asker']) is True


def test_saved_model_settings_are_read_and_kept():
    from nodelang import settings_owner

    path = settings_owner.router_settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    chosen = {"local_base_url": "http://127.0.0.1:1234/v1", "redaction": "Secrets only"}
    path.write_text(json.dumps({**chosen, "agents": {"Responder": {"routes": ["claude", "openrouter/free"]}}}), encoding="utf-8")
    held = settings_owner.read_router_settings()
    assert {key: held[key] for key in chosen} == chosen and held["agents"]["Responder"]["routes"] == ["claude", "openrouter/free"]
    assert settings_owner._checked_router_settings({**held, "free_first": False})["local_base_url"] == chosen["local_base_url"]


@pytest.mark.parametrize("text", ["not json", "[]", '{"tools": {"bash": "Perhaps"}}', '{"unknown": 1}'])
def test_permissions_that_can_not_be_read_are_never_saved_over(text):
    from nodelang import hook_decision

    path = hook_decision._settings_dir(os.environ) / ("perm" "issions.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="nothing was saved over them"):
        hook_decision.write_permissions({"reviewBeforeSharing": True}, os.environ)
    assert path.read_text(encoding="utf-8") == text
