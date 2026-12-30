"""Settings › Agents rows: one owner (settings.json), validated writes, and the code that does the work reads them."""
import time

import pytest


@pytest.fixture
def owner(tmp_path, monkeypatch):
    monkeypatch.setenv('ARCHHUB_TEST_STATE_DIR', str(tmp_path))
    from nodelang.nograph_server import JsonFile
    from nodelang.settings_owner import preference_settings
    settings = JsonFile(tmp_path / 'settings' / 'settings.json', {})

    def write(label, value):
        preference_settings('setAppearance', ['Agents.' + label, value], settings)
    return write


def test_rows_are_setting_nodes_with_defaults_and_refuse_bad_values(owner):
    from nodelang.canvas_documents import thing_items
    from nodelang.settings_owner import preference_settings
    rows = {row['label']: row for row in preference_settings()['appearanceSettings'] if row['id'].startswith('Agents.')}
    assert rows['Effort']['value'] == 'Medium' and rows['Effort']['options'] == ['Low', 'Medium', 'High']
    assert rows['Time per run']['value'] == rows['Questions an agent may ask you a day']['value'] == 'No limit'
    assert '1 hour' in rows['Time per run']['options']
    assert {'thing:setting:Agents.' + label for label in rows} <= {item['id'] for item in thing_items()}
    with pytest.raises(ValueError):
        owner('Effort', 'Extreme')
    with pytest.raises(ValueError):
        owner('Time per run', '5 seconds')
    owner('Effort', 'High')
    assert next(r for r in preference_settings()['appearanceSettings'] if r['id'] == 'Agents.Effort')['value'] == 'High'


def test_budget_trigger_reaction_stop_and_loop_follow_the_rows(owner):
    from nodelang import agent_budget
    from nodelang.baboom_reactions import emit
    from nodelang.canvas_triggers import missed_while_closed
    from nodelang.native_stop_hook import local_idle_stop_decision
    from nodelang.stem_graph_evaluation import run_stem_operation
    assert agent_budget.cap_for('x') is None and agent_budget.window_seconds() == 86400
    owner('Daily tokens per agent', '50k tokens')
    owner('Token budget counts over', '7 days')
    assert agent_budget.cap_for('x') == 50000 and agent_budget.window_seconds() == 604800
    last = time.time() - 3600
    assert not missed_while_closed({'every_seconds': '600'}, last)
    owner('Runs missed while closed', 'Run once')
    assert missed_while_closed({'every_seconds': '600'}, last)
    owner('Reactions', False)
    assert emit({'hook_event_name': 'Stop', 'session_id': 's'}, 'claude-code') is False
    owner('Agents finish and report', False)
    assert local_idle_stop_decision({'transcript_path': __file__}, 'claude-code') is None
    owner('Loop rounds', 10)
    produced, shown = run_stem_operation('control.foreach', {}, {'items': list(range(25))})
    assert produced['results'] == list(range(10)) and '10 of 25' in shown


def test_a_run_has_no_time_limit_until_he_sets_one(owner, monkeypatch):
    """Each clock read is 1000 s later: with the old 600 s stop no step would run."""
    from nodelang import session_files

    def work():   # a new document each time: a finished step is reused, never run twice
        document = session_files.new_document('Long work')
        document['nodes'] = [{'id': 'note', 'type': 'data.constant', 'item': 'n_text', 'title': 'Text', 'params': {'value': 'ok'},
                              'position': {'x': 0, 'y': 0}}]
        return document
    ticks = iter(range(10000))
    monkeypatch.setattr(session_files.time, 'monotonic', lambda: next(ticks) * 1000.0)
    assert session_files.run_document(work())['results']['note']['status'] == 'Done'
    owner('Time per run', '10 minutes')
    held = session_files.run_document(work())['results']['note']
    assert held['status'] == 'Stopped' and held['error'] == 'Run budget of 600 s reached before this step.'


def test_an_agent_in_a_run_keeps_its_last_model_call_for_the_answer(owner, monkeypatch):
    from nodelang import model_router
    from nodelang.native_agentic_loop import ToolSpec, run_universal_agent
    made = []

    def route(route, messages, *, tools=None, **options):
        counted = model_router.RUN_CALLS.get()
        assert counted is None or counted[0] < counted[1]
        if counted:
            counted[0] += 1
        made.append(bool(tools))
        done = not tools or len(made) == 40
        return {'answer': 'Found it'} if done else {'tool_calls': [{'name': 'look', 'arguments': {}}]}
    monkeypatch.setattr(model_router, 'route_chat', route)
    tools = {'look': ToolSpec('look', lambda name, args: 'more')}
    token = model_router.RUN_CALLS.set([0, 20])
    try:
        assert run_universal_agent('check', route='x', tools=tools)['answer'] == 'Found it'
    finally:
        model_router.RUN_CALLS.reset(token)
    assert made == [True] * 19 + [False]
    made.clear()   # outside a run (BABOOM) nothing counts its steps: it works until it has the answer
    result = run_universal_agent('check', route='x', tools=tools)
    assert result['answer'] == 'Found it' and result['stopped'] is False and len(made) == 40


def test_a_run_stops_at_its_model_calls_before_any_send(owner):
    from nodelang.model_router import RUN_CALLS, ModelRouteRefused, route_chat
    token = RUN_CALLS.set([1, 1])
    try:
        with pytest.raises(ModelRouteRefused, match='Model calls per run'):
            route_chat('openrouter/free', [{'role': 'user', 'content': 'hi'}], opener=lambda *a, **k: pytest.fail('sent'))
    finally:
        RUN_CALLS.reset(token)


def test_a_run_started_inside_a_run_never_waits_for_its_own_slot(owner, monkeypatch):
    import threading
    from nodelang import session_files
    owner('Running agents at once', 1)
    calls = []

    def inner(document, **options):
        calls.append(document)
        return session_files.run_document('nested') if document == 'outer' else {'ok': True}
    monkeypatch.setattr(session_files, '_run_document', inner)
    done = threading.Thread(target=session_files.run_document, args=('outer',), daemon=True)
    done.start()
    done.join(10)
    assert not done.is_alive() and calls == ['outer', 'nested']


def test_workshop_rules_refuse_by_setting_and_hold_questions_over_the_cap(owner):
    from nodelang.workshop_mailbox import _agent_send_rules, application_history
    identity = {'sender': 'Agent [agent:1:2]', 'sender_key': 'agent:1:2', 'sender_label': 'Agent'}
    question = {'to': 'ahmed', 'text': 'Which folder do you want?'}
    assert _agent_send_rules(None, {'to': 'codex', 'text': 'hi'}, identity)['to'] == 'codex'   # default: anyone
    owner('Who may message whom', 'Coordinator')
    with pytest.raises(ValueError, match='coordinator'):
        _agent_send_rules(None, {'to': 'codex', 'text': 'hi'}, identity)
    assert _agent_send_rules(None, {'to': '717', 'text': 'hi'}, identity)['to'] == '717'
    with application_history() as history:
        assert _agent_send_rules(history, question, identity) == question   # no cap until he sets one
    owner('Questions an agent may ask you a day', '0')
    with application_history() as history:
        held = _agent_send_rules(history, question, identity)
    assert held['to'] == 'workshop' and held['reply_to'] and held['text'].startswith('Waiting for you')


def test_every_program_archhub_opens_has_its_own_host_effects_switch():
    from nodelang.host_brokers import HOST_EFFECT_PROGRAMS, launch_effect_host
    assert {'revit', 'acad', 'max', 'rhino', 'blender', 'office', 'photoshop', 'teams', 'lmstudio'} <= set(HOST_EFFECT_PROGRAMS)
    assert [launch_effect_host(app) for app in ('Photoshop', 'LM Studio', 'teams', 'excel', 'notepad')] == \
        ['photoshop', 'lmstudio', 'teams', 'office', '']


_HOLDER = '''
import sys, time
sys.path.insert(0, sys.argv[1])
from nodelang.canvas_documents import locked
with locked(sys.argv[2]):
    print("held", flush=True)
    time.sleep(1.5)
'''


@pytest.mark.parametrize('writer', ['settings', 'router'])
def test_settings_and_router_writes_wait_for_another_process_and_fsync(tmp_path, monkeypatch, writer):
    """Agents write settings from their own processes: a write must wait for another process's
    read-modify-write (cross-process lock), and land flushed + fsynced through a unique temporary."""
    import os
    import subprocess
    import sys
    from pathlib import Path
    monkeypatch.setenv('ARCHHUB_TEST_STATE_DIR', str(tmp_path))
    from nodelang.nograph_server import JsonFile
    from nodelang.settings_owner import SettingsOwner, router_settings_path
    target = tmp_path / 'settings' / 'settings.json' if writer == 'settings' else router_settings_path()
    app = str(Path(__file__).resolve().parents[2] / '01.APP')
    holder = subprocess.Popen([sys.executable, '-c', _HOLDER, app, str(target)], stdout=subprocess.PIPE, text=True,
                              env={**os.environ, 'ARCHHUB_TEST_STATE_DIR': str(tmp_path)})
    try:
        assert holder.stdout.readline().strip() == 'held'
        synced = []
        real_fsync = os.fsync
        monkeypatch.setattr(os, 'fsync', lambda fd: synced.append(fd) or real_fsync(fd))
        started = time.monotonic()
        if writer == 'settings':
            JsonFile(target, {}).update({'theme': 'dark'})
        else:
            SettingsOwner.setRouterSettings(object.__new__(SettingsOwner), {'free_first': True})
        waited = time.monotonic() - started
    finally:
        holder.wait(timeout=10)
    assert waited >= 0.5, waited          # it waited for the other process instead of writing over it
    assert synced                         # flushed to disk before the replace
    assert not list(target.parent.glob('*.tmp'))


@pytest.mark.parametrize('key, saved, shown', [
    ('runSecs', 300, '5 minutes'), ('runSecs', 600, '10 minutes'), ('runSecs', 120, '5 minutes'), ('runSecs', 500, '10 minutes'),
    ('questionsDay', 0, '0'), ('questionsDay', 50, '50'), ('questionsDay', 7, '5'), ('questionsDay', 30, '20')])
def test_a_number_he_saved_before_the_lists_keeps_its_meaning(tmp_path, monkeypatch, key, saved, shown):
    from nodelang import settings_owner
    held = {'agents.' + key: saved}

    class Settings:
        def read(self):
            return dict(held)
    assert settings_owner.agent_setting(key, Settings()) == shown
    _function, _args, rows = settings_owner._agent_rows('readControls', (), Settings())
    assert next(row for row in rows if row['storageKey'] == 'agents.' + key)['value'] == shown


def _agent_step(max_steps):
    return {'id': 'agent', 'type': 'agent.universal', 'item': 'agent_universal', 'title': 'Agent', 'position': {'x': 0, 'y': 0},
            'params': {'route': 'x', 'instructions': '', 'task': 'Check', 'max_steps': max_steps}}


@pytest.mark.parametrize('max_steps, run_calls, made_calls', [(2, 20, 3), (0, 4, 4)])   # Max steps; the run's model calls
def test_a_used_up_limit_keeps_the_answer_and_the_next_step_gets_it(owner, monkeypatch, max_steps, run_calls, made_calls):
    from nodelang import model_router, session_files
    owner('Model calls per run', run_calls)

    def route(route, messages, *, tools=None, **options):
        model_router.RUN_CALLS.get()[0] += 1
        return {'tool_calls': [{'name': 'not_a_tool', 'arguments': {}}]} if tools else {'answer': 'Two doors are too narrow.'}
    calls = []
    monkeypatch.setattr(model_router, 'route_chat', lambda *a, **k: calls.append(1) or route(*a, **k))
    document = session_files.new_document('Agent, then a step')
    document['nodes'] = [_agent_step(max_steps), {'id': 'next', 'item': 'data.convert', 'type': 'data.convert', 'title': 'Convert',
                                                  'params': {'target_type': 'text'}, 'position': {'x': 300, 'y': 0}}]
    document['wires'] = [{'id': 'w', 'from': {'node': 'agent', 'socket': 'result'}, 'to': {'node': 'next', 'socket': 'in'}}]
    results = session_files.run_document(document, invoke=lambda engine, effect, params, feeds: effect(params, feeds),
                                         stopped=lambda: False)['results']
    assert len(calls) == made_calls
    assert results['agent']['status'] == 'Done' and results['agent']['output']['result'] == 'Two doors are too narrow.'
    assert results['next']['status'] == 'Done' and 'Two doors are too narrow.' in results['next']['output'].values()


def test_an_agent_step_released_from_its_card_stops_on_the_apps_stop(owner, monkeypatch):
    from types import SimpleNamespace
    from nodelang import enforce, model_router, nograph_server
    from nodelang.agent_work import release
    from nodelang.host_exec import StoppedByUser
    halted, turns = [False], []

    def route(route, messages, *, tools=None, **options):
        turns.append(1)
        halted[0] = True
        return {'tool_calls': [{'name': 'not_a_tool', 'arguments': {}}]}
    monkeypatch.setattr(model_router, 'route_chat', route)
    monkeypatch.setattr(nograph_server, '_SERVER', SimpleNamespace(is_halted=lambda: halted[0]))
    monkeypatch.setattr(enforce, 'guard_effect', lambda engine, effect, params, feeds: effect(params, feeds))
    with pytest.raises(StoppedByUser, match='Stopped by you'):
        release({'node': _agent_step(0), 'feeds': {}})
    assert len(turns) == 1


def test_stop_reaches_an_agent_step_between_its_turns(owner, monkeypatch):
    from nodelang import model_router, session_files
    halted, turns = [False], []

    def route(route, messages, *, tools=None, **options):
        turns.append(1)
        halted[0] = len(turns) == 2   # he presses Stop while the second answer is on its way
        return {'tool_calls': [{'name': 'not_a_tool', 'arguments': {}}]}
    monkeypatch.setattr(model_router, 'route_chat', route)
    document = session_files.new_document('Long agent step')
    document['nodes'] = [_agent_step(0)]
    result = session_files.run_document(document, invoke=lambda engine, effect, params, feeds: effect(params, feeds),
                                        stopped=lambda: halted[0])['results']['agent']
    assert result['status'] == 'Stopped' and result['error'] == 'Stopped by you.' and len(turns) == 2
