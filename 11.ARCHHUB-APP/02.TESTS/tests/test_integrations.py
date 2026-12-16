"""D-076: ArchHub is one integration layer. One declaration becomes the MCP tool, the command, the canvas node
and the Settings row; its class decides through the one guard; an unclassified tool is an effect.

Every case runs on temporary folders and stubbed engines; nothing reaches the network or a host program.
"""
import asyncio
import time

import pytest


def _isolate(monkeypatch, root):
    for name in ("USERPROFILE", "HOME", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP"):
        (root / name).mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv(name, str(root / name))
    monkeypatch.delenv("ARCHHUB_TEST_STATE_DIR", raising=False)


@pytest.fixture
def layer(tmp_path, monkeypatch):
    _isolate(monkeypatch, tmp_path)
    from nodelang import integrations
    added = []

    def declare(row):
        added.append(row['id'])
        return integrations.declare(row)
    yield integrations, declare
    for identity in added:
        integrations.withdraw(identity)


def _server():
    from mcp.server.fastmcp import FastMCP
    return FastMCP("test")


def _tools(server):
    return {tool.name: tool for tool in server._tool_manager.list_tools()}


def _call(server, name, arguments):
    return asyncio.run(server._tool_manager.call_tool(name, arguments))


# (a) adding one integration = one declaration; it appears everywhere with no other file changed -------------

def test_one_declaration_appears_as_mcp_tool_command_node_and_settings_row(layer):
    integrations, declare = layer
    seen = []

    def echo(text, times=1, session=''):
        seen.append((text, times, session))
        return {'ok': True, 'echo': text * times}
    declare(integrations.integration('court-echo', 'Court echo', 'capability', 'test', tools=[
        integrations.tool('court.echo', 'read', 'read', echo, 'Echo text back.',
                          {'text': ('text', integrations.REQUIRED), 'times': ('integer', 1)})]))
    server = _server()
    direct, tail = integrations.register(server)
    assert 'court.echo' in direct and not tail
    tool = _tools(server)['court.echo']
    assert tool.parameters['required'] == ['text'] and 'ctx' not in tool.parameters['properties']
    assert tool.annotations.readOnlyHint is True
    assert _call(server, 'court.echo', {'text': 'ab', 'times': 2}) == {'ok': True, 'echo': 'abab'}
    assert seen[-1][2] == 'agent', 'the session is injected by the layer, never offered to the agent'
    command = integrations.command('court.echo')
    assert command['agent_callable'] and command['read_only'] and not command['effect']
    node = integrations.node_engines()['integration.court.echo']
    assert [port['id'] for port in node['in']] == ['text', 'times']
    out, _label = node['run']({'text': 'x', 'times': 3}, {})
    assert out == {'out': {'ok': True, 'echo': 'xxx'}}
    assert any(item['id'] == 'integration:court.echo' for item in integrations.library_items())
    row = next(r for r in integrations.settings_rows() if r['id'] == 'court-echo')
    assert row['state'] == 'Ready' and row['tools'] == [{'name': 'court.echo', 'op': 'read', 'class': 'read'}]


_LEAK = ' '.join(('key ' + 'sk-court', 'https://someone' + ':' + 'pw' + '@example.invalid/x', 'a.person' + '@example.invalid'))


def test_a_broken_health_probe_shows_a_fixed_reason_and_the_type_only(layer):
    """Integrations rerun of 0931be40b: a probe's exception text can carry a key, a credential-bearing URL or
    personal data; Settings shows "Check failed" and the exception type, never the text."""
    integrations, declare = layer

    def probe():
        raise RuntimeError(_LEAK)
    declare(integrations.integration('court-broken-probe', 'Broken probe', 'capability', 'test', health=probe))
    deadline = time.monotonic() + 10
    while True:  # the probe's answer is kept by its done-callback, which can land just after the read
        row = next(r for r in integrations.settings_rows(budget=2) if r['id'] == 'court-broken-probe')
        if row['reason'] != 'Still checking' or time.monotonic() > deadline:
            break
    assert (row['state'], row['reason'], row['fix']) == ('Off', 'Check failed: RuntimeError', 'Check again')
    assert 'sk-court' not in repr(row) and 'example.invalid' not in repr(row)


def test_a_tool_call_outside_a_request_logs_no_exception_text(layer, caplog):
    """Same sweep: the no-connection debug line names the exception type only."""
    integrations, _declare = layer

    class Outside:
        @property
        def session(self):
            raise ValueError(_LEAK)
    caplog.set_level('DEBUG', logger=integrations.__name__)
    assert integrations._session_key(Outside()) is None
    assert 'Tool call with no MCP connection: ValueError' in caplog.text
    assert 'sk-court' not in caplog.text and 'example.invalid' not in caplog.text


def test_a_declaration_that_breaks_the_contract_or_carries_a_secret_is_refused(layer):
    integrations, declare = layer
    with pytest.raises(ValueError, match='contract'):
        declare(integrations.integration('court-bad', 'Bad', 'vendor-feature', 'test'))
    with pytest.raises(ValueError, match='secret'):
        declare(integrations.integration('court-secret', 'Secret', 'connection', 'test', tools=[
            integrations.tool('court.secret', 'write', 'send-others', print, '', {'token': ('text', '')})]))
    with pytest.raises(ValueError, match='twice'):
        declare(integrations.integration('court-twice', 'Twice', 'capability', 'test', tools=[
            integrations.tool('shell.run', 'read', 'read', print)]))
    assert integrations.find('shell.run')[0]['id'] == 'shell'


# (b) classification comes from the manifest; an unclassified tool is an effect -------------------------------

def test_classification_comes_from_the_manifest_and_unclassified_fails_closed(layer):
    integrations, declare = layer
    declare(integrations.integration('court-classes', 'Classes', 'connection', 'test', account='oauth', tools=[
        integrations.tool('court.read', 'read', 'read', print),
        integrations.tool('court.own', 'write', 'write-own', print),
        integrations.tool('court.send', 'write', 'send-others', print),
        integrations.tool('court.unknown', 'write', None, print)]))
    assert integrations.is_read('court.read') and not integrations.needs_approval('court.read')
    assert not integrations.needs_approval('court.own')
    assert integrations.needs_approval('court.send') and integrations.decision_action('court.send') == 'send'
    assert integrations.needs_approval('court.unknown') and integrations.decision_action('court.unknown') == 'send'
    assert integrations.needs_approval('not.declared.anywhere')
    assert integrations.command('court.unknown')['effect'] is True
    assert integrations.command('court.read')['operation'] == 'read'
    assert integrations.decision_action('file.read') == 'read' and integrations.untrusted('web.fetch')
    # A vendor hook names ArchHub's tools through its MCP prefix, dots shown as underscores: still untrusted
    # (review finding); another server's tool of the same name is never taken for ArchHub's.
    from nodelang.hook_decision import _untrusted_content
    for name in ('mcp__archhub_agent_coordination__read_image', 'mcp__archhub__meeting_minutes',
                 'mcp__archhub__telegram_messages', 'whatsapp.asks'):
        assert integrations.untrusted(name) and _untrusted_content(name), name
    assert not integrations.untrusted('mcp__someone_else__meeting_minutes')
    assert integrations.decision_action('mcp__archhub__browse_act') is None  # its engine holds it: no second ask


def test_core_canvas_tools_are_not_derived_nodes_and_a_failed_derivation_keeps_nothing(layer, monkeypatch):
    integrations, _declare = layer
    engines = integrations.node_engines()
    assert 'integration.canvas.run' not in engines and 'integration.whatsapp.send' in engines
    from nodelang import model_router
    declared = [row['id'] for row in integrations.INTEGRATIONS]
    monkeypatch.setitem(integrations._DERIVED, 'done', False)
    monkeypatch.setattr(integrations, 'INTEGRATIONS', [row for row in integrations.INTEGRATIONS
                                                       if not row['id'].startswith(('host-', 'model-'))])
    hosts = next(row for row in integrations.INTEGRATIONS if row['id'] == 'hosts')
    monkeypatch.setitem(hosts, 'tools', [spec for spec in hosts['tools'] if spec['name'] == 'hosts.status'])
    integrations._reindex()
    before = [row['id'] for row in integrations.INTEGRATIONS]
    monkeypatch.setattr(model_router, 'SUBSCRIPTION_CLIS', None)  # the model rows break mid-derivation
    with pytest.raises(TypeError):
        integrations.rows()
    assert [row['id'] for row in integrations.INTEGRATIONS] == before and not integrations._DERIVED['done']
    monkeypatch.undo()
    integrations._reindex()
    assert [row['id'] for row in integrations.INTEGRATIONS] == declared


# (c) the one guard holds send-others and lets read pass ------------------------------------------------------

def test_the_one_guard_holds_send_others_and_lets_read_pass(layer, monkeypatch):
    integrations, declare = layer
    from nodelang import hook_decision
    decided, ran = [], []

    def decide(payload, vendor='', **_):
        decided.append(payload['tool_name'])
        return {'verdict': 'ask', 'hold': 'approval-1', 'notes': ['It sends to someone else.'], 'rules': []}
    monkeypatch.setattr(hook_decision, 'decide', decide)
    declare(integrations.integration('court-mail', 'Court mail', 'connection', 'test', account='oauth', tools=[
        integrations.tool('court.inbox', 'read', 'read', lambda: ran.append('inbox') or {'ok': True}),
        integrations.tool('court.send_mail', 'write', 'send-others',
                          lambda to: ran.append('send') or {'ok': True}, '', {'to': ('text', integrations.REQUIRED)})]))
    server = _server()
    integrations.register(server)
    assert _call(server, 'court.inbox', {}) == {'ok': True}
    held = _call(server, 'court.send_mail', {'to': 'someone@example.org'})
    assert held['status'] == 'Waiting for approval' and held['approvalId'] == 'approval-1'
    assert ran == ['inbox'] and decided == ['court.send_mail'], 'the read never asks; the send never ran'


def test_a_refused_effect_raises_and_runs_nothing(layer, monkeypatch):
    integrations, declare = layer
    from nodelang import hook_decision
    monkeypatch.setattr(hook_decision, 'decide', lambda payload, vendor='', **_: {
        'verdict': 'refuse', 'notes': ['Off in Settings.'], 'rules': []})
    ran = []
    declare(integrations.integration('court-off', 'Court off', 'capability', 'test', tools=[
        integrations.tool('court.delete', 'delete', 'delete-his-data', lambda: ran.append(1))]))
    with pytest.raises(PermissionError, match='Refused: Off in Settings'):
        integrations.call('court.delete', {})
    assert ran == []


# (d) over the tool budget the long tail is reached through integrations.search / call ------------------------

def test_over_the_tool_budget_the_tail_goes_behind_search_and_call(layer, monkeypatch):
    integrations, declare = layer
    monkeypatch.setitem(integrations.LAYER, 'tool_budget', 8)
    declare(integrations.integration('court-many', 'Court many', 'mcp', 'test', tools=[
        integrations.tool('court.many_%02d' % index, 'read', 'read', lambda index=index: {'ok': True, 'n': index})
        for index in range(12)] + [integrations.tool('court.many_write', 'write', 'write-own', lambda: {'ok': True})]))
    server = _server()
    _direct, tail = integrations.register(server)
    names = set(_tools(server))
    assert len(names) <= 8 and {'integrations.search', 'integrations.call', 'integrations.call_write'} <= names
    court = [name for name in tail if name.startswith('court.')]
    assert court and not set(tail) & names
    found = _call(server, 'integrations.search', {'query': 'court many'})
    assert {row['name'] for row in found['tools']} >= set(court)
    last_read = [name for name in court if name != 'court.many_write'][-1]
    assert _call(server, 'integrations.call', {'name': last_read, 'arguments': {}})['ok'] is True
    from mcp.server.fastmcp.exceptions import ToolError
    with pytest.raises(ToolError, match='call_write'):
        _call(server, 'integrations.call', {'name': 'court.many_write', 'arguments': {}})
    assert _call(server, 'integrations.call_write', {'name': 'court.many_write', 'arguments': {}}) == {'ok': True}
    # a direct tool is never "a read" or "not a read" here: both name the one supported path, its own tool
    direct_one = _direct[0]
    for meta in ('integrations.call', 'integrations.call_write'):
        with pytest.raises(ToolError, match='listed as its own tool; call %s directly' % direct_one):
            _call(server, meta, {'name': direct_one, 'arguments': {}})


def test_whatsapp_tools_that_save_on_his_pc_are_write_own_writes_with_no_card(layer):
    integrations, _declare = layer
    for name in ('whatsapp.download_media', 'whatsapp.load_history'):
        spec = integrations.find(name)[1]
        assert (spec['op'], spec['class']) == ('write', 'write-own') and not integrations.needs_approval(name)


# (e) /api/universal/integrations answers within 3 s with every probe stubbed slow ----------------------------

def test_settings_list_answers_within_budget_when_every_probe_is_slow(layer, monkeypatch):
    integrations, declare = layer
    for index in range(12):
        declare(integrations.integration('court-slow-%d' % index, 'Slow %d' % index, 'host', 'test',
                                         health=lambda: time.sleep(8) or {'state': 'Ready'}, account='local_host'))
    from nodelang import nograph_server
    handler = nograph_server.ROUTES['/api/universal/integrations'][1]
    started = time.monotonic()
    answer = handler(None, None)
    elapsed = time.monotonic() - started
    assert elapsed <= 3.5, elapsed
    slow_rows = [row for row in answer['integrations'] if row['id'].startswith('court-slow-')]
    assert len(slow_rows) == 12 and all(row['state'] == 'Off' and row['reason'] == 'Still checking' for row in slow_rows)
    shell = next(row for row in answer['integrations'] if row['id'] == 'shell')
    assert shell['state'] == 'Ready' and answer['counts']['capability'] >= 7


# Telegram (D-077) is one connection row: its health reads its owner's status file; its send holds itself -------

def test_telegram_is_a_linked_connection_whose_send_waits_for_approve(layer, monkeypatch):
    integrations, _declare = layer
    import json
    from nodelang import native_agent_mcp, social_surface, telegram_link
    row, spec = integrations.find('telegram.send')
    assert row['type'] == 'connection' and row['account'] == 'linked' and spec['class'] == 'send-others'
    assert integrations.is_read('telegram.messages') and integrations.untrusted('telegram.messages')
    assert integrations._telegram_health()['state'] == 'Needs sign-in'  # nothing linked in the temp profile
    home = telegram_link.link_directory()
    home.mkdir(parents=True, exist_ok=True)
    (home / 'status.json').write_text(json.dumps({'state': 'linked', 'pid': 0}), encoding='utf-8')
    monkeypatch.setattr(telegram_link, 'status', lambda root=None: {'state': 'linked'})
    assert integrations._telegram_health()['state'] == 'Ready'
    held = []
    monkeypatch.setattr(social_surface.SocialSurface, 'prepare_telegram_reply',
                        lambda self, chat_id, text, label='': held.append((chat_id, text)) or {'id': 'card-1'})
    server = _server()
    integrations.register(server)
    assert 'telegram.send' in _tools(server) and 'whatsapp.tell_founder' in _tools(server)
    answer = native_agent_mcp.telegram_send('12345', 'hello', trigger='not-his-message')
    assert answer['state'] == 'held_for_approval' and held == [('12345', 'hello')]


def test_a_telegram_send_from_mcp_or_canvas_gets_his_card_not_a_direct_run(layer, monkeypatch):
    """Integrations+social review on 98708ce26 #1 (design owner: delete admits=True only): telegram.send no longer
    skips admit(). Called through the one guard (MCP and canvas both reach integrations.call), it gets his card like
    every other send to a person; the engine (and its own Saved-Messages check) is never reached before he decides."""
    integrations, _declare = layer
    from nodelang import telegram_link
    spec = integrations.find('telegram.send')[1]
    assert spec['admits'] is False and integrations.needs_approval('telegram.send')
    sent, asked = [], []
    monkeypatch.setattr(telegram_link, 'send', lambda *a, **k: sent.append((a, k)) or {'state': 'sent'})
    monkeypatch.setattr(integrations, 'admit', lambda name, given, session: asked.append((name, given)) or {
        'state': 'held_for_approval', 'approval': 'card-1'})
    answer = integrations.call('telegram.send', {'chat_id': '12345', 'text': 'hello', 'trigger': 'any-saved-message'})
    assert answer['state'] == 'held_for_approval' and asked and asked[0][0] == 'telegram.send', answer
    assert sent == [], sent
