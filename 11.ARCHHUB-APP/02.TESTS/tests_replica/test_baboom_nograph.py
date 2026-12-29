"""BABOOM's companion window runs on the existing BaboomNativeHost, fed by the app instead of the graph."""
import pytest


@pytest.fixture
def brain(monkeypatch):
    from nodelang import baboom_nograph
    from nodelang import settings_owner

    # The owner's real shape (settings_owner.read_router_settings): free_first off, so the shared default is used.
    configured = {'default_model': 'openrouter/free', 'agents': {}, 'providerPreferences': {}, 'free_first': False,
                  'providers': {'openrouter': {'enabled': True}}}
    monkeypatch.setattr(settings_owner, 'read_router_settings', lambda: configured)

    class Brain:
        asked = []
        models = []
        stop_checks = []
        active_counts = []
        frame_counts = []
        fail = False
        settings = configured

        def ask(self, prompt, context, model, turn_seconds, is_halted=None, before_dispatch=None):
            if before_dispatch is not None:
                before_dispatch()
            self.asked.append(prompt)
            self.models.append(model)
            self.stop_checks.append(is_halted)
            self.active_counts.append(baboom_nograph._STATE['turns'])
            self.frame_counts.append(baboom_nograph.NoGraphTransport().baboom_native_frame()['context']['work'].get('active_turns'))
            if self.fail:
                raise RuntimeError('Provider did not finish')
            return {'text': '{"answer": "Revit is connected.", "actions": []}', 'steps': [{'tool': 'hosts_state', 'status': 'ok'}]}

    monkeypatch.setitem(baboom_nograph._STATE, 'brain', Brain())
    monkeypatch.setattr(baboom_nograph, 'own_session', lambda state_dir=None: 'session-baboom')
    return Brain

def _host():
    """The companion's host over the app's transport, as its own process builds it (door answers come from this)."""
    from nodelang import baboom_nograph
    from nodelang.baboom_native_host import BaboomNativeHost
    host = BaboomNativeHost(baboom_nograph.NoGraphTransport(), external_session_id='founder-desktop-baboom',
                            device_credential_provider=lambda _request: {}, emit_steward_signals=False,
                            activity_provider=lambda: None)
    host.connect()
    return host


def test_companion_host_connects_and_projects_a_live_quiet_frame(brain):
    host = _host()
    snapshot = host.latest_snapshot
    assert host.connection_state == 'live' and snapshot.directive['motion'] == 'idle'
    assert snapshot.context['brain'] == {'ok': True, 'facts': 1} and snapshot.report is None
    assert host.poll().revision == snapshot.revision + 1


def test_companion_ask_and_act_reach_the_goose_brain(brain):
    from nodelang import baboom_nograph
    from nodelang.baboom_native_companion import compact_baboom_response_report
    host = _host()
    answer = host.respond_input('which programs are connected?')
    assert compact_baboom_response_report(answer['response']) == 'Revit is connected.'
    assert host.execute_input('check Revit')['summary'] == 'Revit is connected.'
    assert brain.asked[-2:] == ['which programs are connected?', 'check Revit']
    assert baboom_nograph._STATE['turns'] == 0


def test_a_whole_chat_answer_reaches_the_thread_with_credentials_redacted(brain, monkeypatch):
    """QA 81342e1 overlay: Goose answered, but the 140-character face filter showed the fallback line instead."""
    import json
    from nodelang import baboom_nograph
    fake_key = "sk-" + "x" * 20  # built at run time: a credential shape, not a credential
    long_answer = ("I can read the programs you have open, start a task on its own Canvas and wire its steps.\n"
                   "Writes wait for your Approve. Key: " + fake_key)
    reply = {'text': json.dumps({'answer': long_answer, 'actions': []}), 'steps': []}
    monkeypatch.setattr(brain, 'ask', lambda self, *a, **k: reply, raising=False)
    result = baboom_nograph.ask('what can you do?')
    assert result['text'].startswith('I can read the programs you have open')
    assert 'Writes wait for your Approve.' in result['text']
    assert fake_key not in result['text'] and '[redacted]' in result['text']


@pytest.mark.parametrize('second,failed', [
    ({'args': {'path': 'a.txt', 'content': 'right'}, 'status': 'succeeded'}, False),  # tried again, and it worked
    ({'args': {'path': 'a.txt', 'content': 'right'}, 'status': 'failed'}, True),
    ({'args': {'path': 'b.txt', 'content': 'wrong'}, 'status': 'succeeded'}, True),  # another file
    ({'tool': 'file_read', 'args': {'path': 'a.txt'}, 'status': 'succeeded'}, True),  # another tool
    ({'args': {'path': 'a.txt', 'content': 'right'}, 'status': 'succeeded', 'result': {'ok': False}}, True),
])
def test_a_failed_step_is_said_until_it_is_done_and_never_hides_the_answer(brain, monkeypatch, second, failed):
    from nodelang import baboom_nograph
    first = {'tool': 'file_write', 'args': {'path': 'a.txt', 'content': 'wrong'}, 'status': 'failed'}
    reply = {'text': 'The list is in a.txt.', 'steps': [first, {'tool': 'file_write', **second}]}
    monkeypatch.setattr(brain, 'ask', lambda self, *a, **k: reply, raising=False)
    said = 'A tool failed. Open the task for its status.\n\n' if failed else ''
    assert baboom_nograph.ask('write the list')['text'] == said + 'The list is in a.txt.'


def test_a_success_before_the_failure_does_not_clear_it():
    from nodelang.baboom_persona import host_outcome
    step = {'tool': 'file_write', 'args': {'path': 'a.txt'}}
    assert host_outcome([{**step, 'status': 'succeeded'}, {**step, 'status': 'refused'}]) is not None
    assert host_outcome([{**step, 'status': 'refused'}, {**step, 'status': 'succeeded'}]) is None


@pytest.mark.parametrize('failed,worked', [
    ({'code': 'delete the walls'}, {'code': 'count the walls'}),
    ({'code': 'delete the walls', 'port': 48884}, {'code': 'count the walls', 'port': 48884}),  # on the same Revit
    ({'type': 'A-101'}, {'type': 'A-102'}),  # nothing says where it was typed
    ({}, {}),
])
def test_another_script_or_a_call_with_no_target_never_clears_a_failure(failed, worked):
    from nodelang.baboom_persona import host_outcome
    step = {'tool': 'revit_execute_csharp'}
    assert host_outcome([{**step, 'args': failed, 'status': 'failed'}, {**step, 'args': worked, 'status': 'succeeded'}]) is not None


def test_without_the_brain_the_orb_is_down_and_asks_fail_with_the_reason(monkeypatch):
    from nodelang import baboom_nograph
    monkeypatch.setitem(baboom_nograph._STATE, 'brain', None)
    monkeypatch.setitem(baboom_nograph._STATE, 'error', 'BABOOM is turned off in Settings.')
    transport = baboom_nograph.NoGraphTransport()
    assert transport.baboom_native_frame()['context']['brain']['ok'] is False
    with pytest.raises(RuntimeError, match='turned off'):
        transport.respond_baboom_command(utterance='hi')


def test_each_baboom_turn_uses_the_current_shared_default_and_profile(brain):
    from nodelang import baboom_nograph

    brain.settings['default_model'] = 'ollama/qwen3:8b'
    first = baboom_nograph.ask('which programs are connected?')
    assert brain.models[-1] == 'ollama/qwen3:8b'
    assert first['steps'] == [{'tool': 'hosts_state', 'status': 'ok'}]
    brain.settings['agents']['BABOOM'] = {'model': 'openrouter/qwen/qwen3-coder:free'}
    baboom_nograph.ask('check Revit')
    assert brain.models[-1] == 'openrouter/qwen/qwen3-coder:free'
    brain.settings['agents'].clear()
    brain.settings['default_model'] = 'openrouter/free'
    baboom_nograph.ask('check again')
    assert brain.models[-1] == 'openrouter/free'


def test_any_route_runs_on_the_one_loop_with_that_model(brain, monkeypatch):
    """D-093: every model runs BABOOM's own loop with its tools, never a text-only side path."""
    from nodelang import baboom_nograph, model_router
    monkeypatch.setattr(model_router, 'composer_chat', lambda body: pytest.fail('no text-only side path'))
    brain.settings['default_model'] = 'local-cli/codex'
    baboom_nograph.ask('check Revit')
    assert brain.models[-1] == 'local-cli/codex'


def test_own_loop_runs_baboom_instructions_every_tool_and_the_route_list(monkeypatch):
    """BABOOM's brain is native_agentic_loop: its instructions, the whole archhub-agent connector, the router's
    route list (fallbacks reach route_chat), tokens counted for the budget."""
    from nodelang import baboom_nograph, model_router, native_agentic_loop
    from nodelang.native_agentic_loop import ToolSpec
    sent = []
    target = 'C:/plans/brief.txt'

    def route_chat(route, messages, tools=None, **options):
        sent.append({'route': route, 'system': messages[0]['content'], 'tools': [t['function']['name'] for t in tools],
                     'fallbacks': options.get('fallback_routes')})
        if messages[-1]['role'] == 'tool':
            return {'text': 'Read it.', 'tool_calls': [], 'model': route, 'usage': {'total_tokens': 30}}
        return {'text': '', 'tool_calls': [{'id': 'c1', 'name': 'file_read', 'arguments': {'path': target}}],
                'model': route, 'usage': {'total_tokens': 12}}
    monkeypatch.setattr(model_router, 'route_chat', route_chat)
    monkeypatch.setattr(native_agentic_loop, 'archhub_tools', lambda: {
        'file_read': ToolSpec('file_read', lambda name, args: {'ok': True, 'text': 'brief'}),
        'canvas_add_node': ToolSpec('canvas_add_node', lambda name, args: {'ok': True})})
    answer = baboom_nograph.OwnLoop().ask('read the brief', 'Project: Tower A', 'lmstudio/qwen2.5-coder-7b',
                                          turn_seconds=30, fallbacks=['openrouter/free'])
    assert answer['text'] == 'Read it.' and answer['tokens'] == 42
    assert answer['via'] == {'family': 'lmstudio', 'provider': 'BABOOM', 'model': 'lmstudio/qwen2.5-coder-7b'}
    assert [step['tool'] for step in answer['steps']] == ['file_read'] and answer['steps'][0]['ok']
    assert sent[0]['route'] == 'lmstudio/qwen2.5-coder-7b' and sent[0]['fallbacks'] == ['openrouter/free']
    assert set(sent[0]['tools']) == {'file_read', 'canvas_add_node'}
    assert 'Project: Tower A' in sent[0]['system'] and 'BABOOM' in sent[0]['system']


def test_a_question_asked_on_the_canvas_names_the_open_file(monkeypatch):
    from nodelang import baboom_nograph, nograph_server
    asked = []

    def ask(prompt, context=''):
        asked.append(context)
        return {'text': 'Read it.', 'steps': [], 'via': {'model': 'm'}}
    monkeypatch.setattr(baboom_nograph, 'ask', ask)
    monkeypatch.setattr('nodelang.workshop_live.record_answer', lambda *args, **options: None)
    monkeypatch.setattr('nodelang.model_router.request_profiles', lambda *args: None)
    for body in ({'canvas': 'C:/plans/tower.archhub'}, {}):
        assert nograph_server._chat({'prompt': 'What is on this canvas?', **body}, None)['answer'] == 'Read it.'
    assert 'C:/plans/tower.archhub' in asked[0] and asked[1] == ''


def test_baboom_loop_is_offered_the_whole_archhub_connector(monkeypatch, tmp_path):
    from nodelang.native_agent_mcp import build_server
    from nodelang.native_agentic_loop import archhub_tools
    for name in ('LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'HOME'):
        monkeypatch.setenv(name, str(tmp_path / name))
    names = set(archhub_tools(build_server()))
    assert {'declare', 'send', 'read', 'canvas_add_node', 'browse_read', 'desktop_read', 'file_read',
            'skill_adopt'} <= names, sorted(names)


def test_native_baboom_obeys_stop_everything_before_dispatch(brain, monkeypatch):
    from types import SimpleNamespace
    from nodelang import baboom_nograph, nograph_server

    monkeypatch.setattr(nograph_server, '_SERVER', SimpleNamespace(is_halted=lambda: True))
    with pytest.raises(RuntimeError, match='Stopped by you'):
        baboom_nograph.NoGraphTransport().respond_baboom_command(utterance='check Revit')
    assert brain.asked == []
    assert baboom_nograph._STATE['turns'] == 0


def test_native_baboom_uses_the_existing_agent_budget(brain, monkeypatch):
    from nodelang import agent_budget, baboom_nograph
    from nodelang.model_router import ModelRouteRefused

    monkeypatch.setattr(agent_budget, 'paused', lambda agent: agent == 'BABOOM')
    with pytest.raises(ModelRouteRefused, match='token cap'):
        baboom_nograph.ask('check Revit')
    assert brain.asked == []


def test_disabled_provider_refuses_before_goose_dispatch(brain):
    from nodelang import baboom_nograph
    from nodelang.model_router import ModelRouteRefused

    brain.settings['providers']['openrouter']['enabled'] = False
    with pytest.raises(ModelRouteRefused, match='OpenRouter is disabled in Settings'):
        baboom_nograph.ask('check Revit')
    assert brain.asked == []
    brain.settings['default_model'] = 'ollama/qwen3:8b'
    baboom_nograph.ask('check Revit locally')
    assert brain.models[-1] == 'ollama/qwen3:8b'


def test_shared_stop_signal_reaches_the_running_goose_turn(brain, monkeypatch):
    from types import SimpleNamespace
    from nodelang import baboom_nograph, nograph_server

    stopped = [False]
    monkeypatch.setattr(nograph_server, '_SERVER', SimpleNamespace(is_halted=lambda: stopped[0]))
    baboom_nograph.ask('check Revit')
    check = brain.stop_checks[-1]
    assert callable(check) and check() is False
    stopped[0] = True
    assert check() is True


def test_composer_and_native_turns_expose_actual_activity_and_return_to_idle(brain):
    from nodelang import baboom_nograph

    baboom_nograph.ask('from the composer')
    baboom_nograph.NoGraphTransport().respond_baboom_command(utterance='from the desktop')
    assert brain.active_counts == [1, 1]
    assert brain.frame_counts == [1, 1]
    assert baboom_nograph._STATE['turns'] == 0
    brain.fail = True
    with pytest.raises(RuntimeError, match='Provider did not finish'):
        baboom_nograph.ask('fails while running')
    assert baboom_nograph._STATE['turns'] == 0


def test_refused_concurrent_goose_ask_is_not_counted_as_another_active_turn(brain, monkeypatch):
    from nodelang import baboom_nograph
    from nodelang.goose_adapter import GooseAdapter, GooseRefused

    seen = []

    class HeldLock:
        def acquire(self, blocking=False):
            seen.append(baboom_nograph._STATE['turns'])
            return False

    adapter = GooseAdapter(object())
    adapter.lock = HeldLock()
    monkeypatch.setitem(baboom_nograph._STATE, 'brain', adapter)
    monkeypatch.setitem(baboom_nograph._STATE, 'turns', 1)
    with pytest.raises(GooseRefused, match='answering another request'):
        baboom_nograph.ask('another request')
    assert seen == [1]
    assert baboom_nograph._STATE['turns'] == 1


def test_goose_is_offered_only_the_workshop_and_canvas_tools(monkeypatch, tmp_path):
    from nodelang.goose_adapter import WORKSHOP_TOOLS
    from nodelang.native_agent_mcp import build_server
    for name in ('LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'HOME'):
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.setenv('ARCHHUB_CONNECTOR_TOOLS', WORKSHOP_TOOLS)
    names = {tool.name for tool in build_server()._tool_manager.list_tools()}
    assert {'declare', 'send', 'read', 'canvas.read', 'library.search'} <= names
    assert all(n in ('declare', 'send', 'read', 'library.search') or n.startswith('canvas.') for n in names)


def test_join_publishes_only_a_credential_reference_and_keeps_token_checks(tmp_path, monkeypatch, no_real_credential_store):
    import json
    from app import secrets_store
    from nodelang import baboom_nograph, workshop_mailbox

    monkeypatch.setenv('ARCHHUB_TEST_SECRET_STORE', 'memory')
    monkeypatch.setattr(secrets_store, 'load_credential', no_real_credential_store.load_api_key)
    monkeypatch.setattr(workshop_mailbox, 'call', lambda *args: {'declaration': {'session': 'app-baboom'}})
    monkeypatch.setitem(baboom_nograph._STATE, 'token', '')
    baboom_nograph._join_workshop(tmp_path, 'http://127.0.0.1:12345')
    raw = (tmp_path / 'settings/baboom-session.json').read_text(encoding='utf-8')
    held = json.loads(raw)
    token = baboom_nograph._STATE['token']
    assert 'token' not in held and token not in raw
    assert held['credential'].startswith('wcm://ArchHub/baboom-turn:')
    assert baboom_nograph.load_turn_credential(tmp_path, held['credential']) == token
    received = []
    monkeypatch.setattr(baboom_nograph, '_adapter', lambda *args: (received.append(args) or ('delivered', 'goose-acp', '')))
    assert baboom_nograph.accept_turn(token, 'hello', 'request-1')['ok']
    assert not baboom_nograph.accept_turn('wrong', 'hello', 'request-2')['ok']
    assert not baboom_nograph.accept_turn(None, 'hello', 'request-3')['ok']
    assert len(received) == 1


def test_unconfirmed_credential_does_not_publish_a_session(tmp_path, monkeypatch):
    from app import secrets_store
    from nodelang import baboom_nograph, workshop_mailbox

    monkeypatch.setenv('ARCHHUB_TEST_SECRET_STORE', 'memory')
    monkeypatch.setattr(secrets_store, '_MEMORY_KEYS', {})
    monkeypatch.setattr(secrets_store, 'load_credential', lambda name: None)
    monkeypatch.setattr(workshop_mailbox, 'call', lambda *args: {'declaration': {'session': 'app-baboom'}})
    with pytest.raises(RuntimeError, match='secure credential'):
        baboom_nograph._join_workshop(tmp_path, 'http://127.0.0.1:12345')
    assert not (tmp_path / 'settings/baboom-session.json').exists()


def test_isolated_profile_does_not_rotate_another_profiles_credential(tmp_path, monkeypatch, no_real_credential_store):
    import json
    from app import secrets_store
    from nodelang import baboom_nograph, workshop_mailbox

    monkeypatch.setattr(secrets_store, 'load_credential', no_real_credential_store.load_api_key)
    monkeypatch.setattr(workshop_mailbox, 'call', lambda *args: {'declaration': {'session': 'app-baboom'}})
    first, second = tmp_path / 'live', tmp_path / 'isolated'
    baboom_nograph._join_workshop(first, 'http://127.0.0.1:12345')
    held = json.loads((first / 'settings/baboom-session.json').read_text())
    first_token = baboom_nograph._STATE['token']
    baboom_nograph._join_workshop(second, 'http://127.0.0.1:23456')
    other = json.loads((second / 'settings/baboom-session.json').read_text())
    assert held['credential'] != other['credential']
    assert no_real_credential_store.load_api_key(held['credential'].removeprefix('wcm://ArchHub/')) == first_token
    with pytest.raises(ValueError, match='does not match this profile'):
        baboom_nograph.load_turn_credential(first, other['credential'])


def test_join_failure_leaves_no_brain_and_says_why(tmp_path, monkeypatch):
    from nodelang import baboom_nograph
    for name, value in (('brain', None), ('error', ''), ('state_dir', tmp_path)):
        monkeypatch.setitem(baboom_nograph._STATE, name, value)

    def refused(*args):
        raise RuntimeError('secure credential unavailable')

    monkeypatch.setattr(baboom_nograph, '_join_workshop', refused)
    assert baboom_nograph.start(tmp_path, tmp_path) is None
    assert baboom_nograph.brain() is None
    assert 'Workshop' in baboom_nograph.reason()
    monkeypatch.setattr(baboom_nograph, '_join_workshop', lambda *args: None)
    assert isinstance(baboom_nograph.start(tmp_path, tmp_path), baboom_nograph.OwnLoop)


def test_a_busy_workshop_delays_the_join_and_never_ends_it(tmp_path, monkeypatch, no_real_credential_store):
    """2026-12-23, installed app: the store was busy past the call's deadline, BABOOM blamed its credential and stayed
    out until the next launch. A real writer holds the real store here; it lets go at the second try."""
    import functools
    import sqlite3
    from app import secrets_store
    from nodelang import baboom_nograph, workshop_mailbox
    monkeypatch.setenv('ARCHHUB_TEST_STATE_DIR', str(tmp_path))
    monkeypatch.setattr(secrets_store, 'load_credential', no_real_credential_store.load_api_key)
    for name, value in (('brain', None), ('error', ''), ('state_dir', tmp_path)):
        monkeypatch.setitem(baboom_nograph._STATE, name, value)
    with workshop_mailbox.application_history():
        pass  # the store exists before the writer takes it
    monkeypatch.setattr(workshop_mailbox, 'call', functools.partial(
        workshop_mailbox.call, timeout_seconds=0.5, store_busy_timeout_seconds=0.1))
    writer = sqlite3.connect(workshop_mailbox.profile_database(), isolation_level=None)
    writer.execute('BEGIN IMMEDIATE')
    said = []

    join = baboom_nograph._join_workshop

    def joining(*args):
        said.append((baboom_nograph.reason(), baboom_nograph.brain()))
        if len(said) == 2:
            writer.execute('ROLLBACK')
        return join(*args)
    monkeypatch.setattr(baboom_nograph, '_join_workshop', joining)
    try:
        assert isinstance(baboom_nograph.start(tmp_path, tmp_path), baboom_nograph.OwnLoop)
    finally:
        writer.close()
    assert len(said) == 2 and 'busy' in said[1][0] and 'credential' not in said[1][0] and said[1][1] is None
    assert baboom_nograph._STATE['error'] == '' and baboom_nograph.own_session(tmp_path)


def test_starting_baboom_again_keeps_the_one_that_runs_and_replaces_one_that_ended(tmp_path, monkeypatch):
    from nodelang import baboom_nograph

    joined = []
    monkeypatch.setattr(baboom_nograph, '_join_workshop', lambda *args: joined.append(args))
    for name, value in (('brain', None), ('error', ''), ('state_dir', tmp_path), ('require_access', None)):
        monkeypatch.setitem(baboom_nograph._STATE, name, value)
    first = baboom_nograph.start(tmp_path, tmp_path)
    assert first is not None and baboom_nograph.start(tmp_path, tmp_path) is first and len(joined) == 1
    baboom_nograph._STATE['brain'] = None
    with baboom_nograph._START:  # someone else is starting it: this caller neither waits nor joins a second time
        assert baboom_nograph.start(tmp_path, tmp_path) is None and len(joined) == 1
    second = baboom_nograph.start(tmp_path, tmp_path)
    assert second is not None and second is not first and len(joined) == 2


# 2026-12-29: asked in his own window which tasks are in the Workshop, BABOOM picked task_list and every call failed
# with "'NoneType' object has no attribute 'request_context'": the loop inside the app named no calling session.
def test_baboom_loop_reads_the_workshop_as_its_own_session_and_leaves_no_poller(tmp_path):
    import json
    import threading
    from nodelang.native_agent_mcp import build_server
    from nodelang.native_agentic_loop import archhub_tools
    seen = []

    def mailbox(method, body, context):
        seen.append((method, dict(context)))
        return {'tasks': [{'title': 'Check door widths'}]}
    before = {t.ident for t in threading.enumerate()}
    tools = archhub_tools(build_server(mailbox_call=mailbox))
    assert 'Check door widths' in json.dumps(tools['task_list'].run('task_list', {}), default=str)
    assert seen == [('task_list', {'goose/sessionID': 'baboom'})]
    for thread in threading.enumerate():
        if thread.ident not in before and thread.name == 'Workshop MCP delivery':
            thread.join(5)
            assert not thread.is_alive()


def test_spent_steps_end_in_an_answer_from_the_results_not_in_a_step_count():
    from nodelang.native_agentic_loop import ToolSpec, run_agentic_tool_loop
    offered = []

    def model(transcript, schemas):
        offered.append(len(schemas))
        if schemas:
            return {'tool_calls': [{'name': 'look', 'arguments': {}}]}
        assert any('two doors' in str(row.get('content')) for row in transcript)
        return {'answer': 'Two doors are too narrow.'}
    tools = {'look': ToolSpec('look', lambda name, args: 'two doors')}
    out = run_agentic_tool_loop(model, tools, [{'role': 'user', 'content': 'check'}], max_steps=2)
    assert out['answer'] == 'Two doors are too narrow.' and out['stopped'] is True and offered == [1, 1, 0]

    def refuses(transcript, schemas):
        if schemas:
            return {'tool_calls': [{'name': 'look', 'arguments': {}}]}
        raise RuntimeError('empty')
    out = run_agentic_tool_loop(refuses, tools, [{'role': 'user', 'content': 'check'}], max_steps=2)
    assert out['answer'] == 'stopped after 2 steps' and len(out['steps']) == 2


def test_a_late_turn_says_it_ran_out_of_time_never_that_he_stopped_it(monkeypatch):
    from nodelang import baboom_nograph, native_agentic_loop

    def late(task, *, is_halted, **_options):
        return {'answer': 'Stopped by you', 'steps': [], 'stopped': is_halted(), 'tokens': None}
    monkeypatch.setattr(native_agentic_loop, 'run_universal_agent', late)
    ask = lambda **options: baboom_nograph.OwnLoop().ask('q', '', 'ollama/m', turn_seconds=-1, **options)['text']
    assert 'ran out of time' in ask()
    assert ask(is_halted=lambda: True) == 'Stopped by you'


def test_his_window_waits_longer_than_a_turn_may_take(monkeypatch):
    import io
    from nodelang import baboom_companion_process as companion
    from nodelang.baboom_nograph import BABOOM_NODE
    waits = {}

    class Door:
        def open(self, request, timeout):
            waits[json_op(request)] = timeout
            return io.BytesIO(b'{"ok": true, "result": {}}')

    def json_op(request):
        import json
        return json.loads(request.data)['op']
    monkeypatch.setenv('ARCHHUB_COMPANION_URL', 'http://127.0.0.1:1')
    monkeypatch.setenv('ARCHHUB_COMPANION_TOKEN', 'court')
    monkeypatch.setattr(companion, '_door_opener', Door)
    for op in ('respond', 'execute', 'presence'):
        companion._call(op)
    assert min(waits['respond'], waits['execute']) > BABOOM_NODE['params']['turn_seconds'] > waits['presence']
