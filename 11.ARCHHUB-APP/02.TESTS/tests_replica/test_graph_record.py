"""REQ-db636db6cf: one file-owned work sequence, never plan/run twins."""
import pytest

from nodelang import canvas_documents as docs, session_files as files, workshop_tasks as tasks
from nodelang.workshop_mailbox import application_history


def setup_task(tmp_path, monkeypatch):
    monkeypatch.setenv('ARCHHUB_TEST_STATE_DIR', str(tmp_path))
    with application_history() as history:
        row = tasks.create(history, 'Door tags', 'founder')
        tasks.update_session(history, row['id'], {'plan': ['Category filter', 'Tag', 'Compare']})
    return row


def test_record_promotes_plan_node_and_retains_each_completed_step(tmp_path, monkeypatch):
    row = setup_task(tmp_path, monkeypatch)
    before = files.read_document(row['session_path'])
    planned = {n['title']: n['id'] for n in before['nodes'] if 'plan_order' in n['params']}
    with application_history() as history:
        for title in planned:
            tasks.record_step(history, row['id'], 'builder', 'Builder', title, 'working', settle=False)
            tasks.record_step(history, row['id'], 'builder', 'Builder', title, 'done', result=title + ' read back', settle=False)
    document = files.read_document(row['session_path'])
    steps = [n for n in document['nodes'] if n['params'].get('workshop_step')]
    assert {n['title']: n['id'] for n in steps} == planned
    assert all(n['params']['status'] == 'done' for n in steps)
    assert files.session_plan(document) == list(planned)
    context = tasks._held_context(document)
    assert all(context['progress'][title] == 'done' for title in planned)


def test_owner_repairs_record_chain_on_any_edit_and_reopen(tmp_path, monkeypatch):
    row = setup_task(tmp_path, monkeypatch)
    path = row['session_path']
    def record(document):
        document['nodes'].extend([
            {'id': 'project-input', 'type': 'param.value', 'title': 'Project',
             'params': {'value': 'Tower', 'type': 'text'}, 'position': {'x': 0, 'y': 0}},
            {'id': 'revit', 'type': 'thing.host', 'title': 'Revit',
             'params': {'host': 'revit', 'document': 'Tower.rvt'}, 'position': {'x': 0, 'y': 0}}])
        document['wires'] = []
        return []
    docs.edit(path, 'Builder', 'record host', record, solve_changed=False)
    document = files.read_document(path)
    steps = sorted((n for n in document['nodes'] if 'plan_order' in n['params']), key=lambda n: n['params']['plan_order'])
    chain = ['project-input', 'revit'] + [n['id'] for n in steps]
    edges = {(w['from']['node'], w['to']['node']) for w in document['wires'] if not w.get('inferred')}
    assert set(zip(chain, chain[1:])) <= edges
    saved = document['wires']
    docs.edit(path, 'Builder', 'repeat', lambda d: [], solve_changed=False)
    assert files.read_document(path)['wires'] == saved


def test_recorded_result_never_sends_an_agent_message():
    for value in ('original input', 'changed category filter'):
        with pytest.raises(ValueError, match='Historical.*fresh results'):
            docs._run_agent({'workshop_step': True, 'status': 'done', 'result': '17 tags checked', 'agent': 'Builder'}, {'task': value})


def test_unfinished_record_cannot_execute_as_completed():
    with pytest.raises(ValueError, match='record|finished|complete'):
        docs._run_agent({'workshop_step': True, 'status': 'working', 'agent': 'Builder'}, {'task': 'input'})


def test_ordinary_workflow_requires_connected_real_ports(tmp_path, monkeypatch):
    row = setup_task(tmp_path, monkeypatch)
    path = row['session_path']
    def actual(document):
        # A real executable branch, with no plan_order or workshop_step markers.
        document['nodes'] = [n for n in document['nodes'] if 'plan_order' not in n['params']]
        document['wires'] = [w for w in document['wires'] if not w['id'].startswith('record-')]
        project = next(n for n in document['nodes'] if n['id'] == 'project-' + row['id'])
        project['params']['value'] = 'Tower'
        host = next(n for n in document['nodes'] if n['type'] == 'thing.host')
        host['params'].update(host='revit', document='Tower.rvt')
        for identity, engine, params in [('category-filter', 'library.filter_field', {'field': 'category', 'value': 'Doors'}),
                                          ('tag', 'script.python', {'code': 'result = {"out": a}'}),
                                          ('compare', 'script.python', {'code': 'result = {"out": a}'})]:
            document['nodes'].append({'id': identity, 'type': engine, 'title': identity, 'params': params,
                'position': {'x': 0, 'y': 0}, **({'ports': {'source': [{'id': 'out', 'type': 'any'}],
                'target': [{'id': 'a', 'type': 'any'}]}} if engine == 'script.python' else {})})
        for source, output, target, receiving in [(host['id'], 'elements', 'category-filter', 'in'),
                                                  ('category-filter', 'out', 'tag', 'a'), ('tag', 'out', 'compare', 'a')]:
            document['wires'].append({'id': target, 'from': {'node': source, 'socket': output},
                                     'to': {'node': target, 'socket': receiving}})
    docs.edit(path, 'Builder', 'executable door workflow', actual, solve_changed=False)
    document = files.read_document(path)
    tasks.check_work_record(document)
    disconnected = __import__('copy').deepcopy(document)
    disconnected['wires'] = [w for w in disconnected['wires'] if w['id'] != 'tag']
    with pytest.raises(ValueError, match='disconnected'):
        tasks.check_work_record(disconnected)
    broken = __import__('copy').deepcopy(document)
    next(w for w in broken['wires'] if w['id'] == 'tag')['from']['socket'] = 'imaginary'
    with pytest.raises(ValueError, match='unknown socket'):
        tasks.check_work_record(broken)
    bypass = __import__('copy').deepcopy(document)
    host_id = next(n['id'] for n in bypass['nodes'] if n['type'] == 'thing.host')
    next(w for w in bypass['wires'] if w['id'] == 'tag')['from'] = {'node': host_id, 'socket': 'elements'}
    with pytest.raises(ValueError, match='consume the visible filter output'):
        tasks.check_work_record(bypass)
    next(n for n in document['nodes'] if n['type'] == 'thing.host')['params']['document'] = ''
    with pytest.raises(ValueError, match='exact document'):
        tasks.check_work_record(document)


def test_completion_without_title_updates_current_record_in_place(tmp_path, monkeypatch):
    row = setup_task(tmp_path, monkeypatch)
    with application_history() as history:
        tasks.record_step(history, row['id'], 'builder', 'Builder', 'Tag', 'working', settle=False)
        before = files.read_document(row['session_path'])
        tasks.record_step(history, row['id'], 'builder', 'Builder', None, 'done', result='17 tags', settle=False)
    after = files.read_document(row['session_path'])
    assert len(after['nodes']) == len(before['nodes'])
    assert next(n for n in after['nodes'] if n['title'] == 'Tag')['params']['result'] == '17 tags'


def test_refresh_keeps_completed_and_active_step_evidence_separate(tmp_path, monkeypatch):
    row = setup_task(tmp_path, monkeypatch)
    with application_history() as history:
        tasks.record_step(history, row['id'], 'builder', 'Builder', 'Category filter', 'done', result='Doors only', settle=False)
        tasks.record_step(history, row['id'], 'builder', 'Builder', 'Tag', 'working', result='Applying tags', settle=False)
    tasks._refresh_steps(row['session_path'], {'signature': None})
    saved = files.read_document(row['session_path'])
    observed = {n['title']: (n['params']['status'], n['params']['result']) for n in saved['nodes'] if n['params'].get('workshop_step')}
    assert observed == {'Category filter': ('done', 'Doors only'), 'Tag': ('working', 'Applying tags')}


def test_undo_restores_user_parameters_while_required_wiring_stays_valid(tmp_path, monkeypatch):
    row = setup_task(tmp_path, monkeypatch)
    path = row['session_path']
    before = files.read_document(path)
    identity = next(n['id'] for n in before['nodes'] if n['title'] == 'Tag')
    def change(document):
        next(n for n in document['nodes'] if n['id'] == identity)['params']['user_note'] = 'Temporary note'
    docs.edit(path, 'Builder', 'user parameter', change, solve_changed=False)
    docs.undo_last(path, 'Builder')
    restored = files.read_document(path)
    assert 'user_note' not in next(n for n in restored['nodes'] if n['id'] == identity)['params']
    assert restored['wires'] == before['wires']


def test_invariant_maintenance_is_recorded_but_not_offered_as_undo(tmp_path):
    path = str(tmp_path / 'maintenance.archhub')
    files.write_document(path, files.new_document('Before normalization'))
    def normalize(document):
        document['title'] = 'Normalized'
    docs.edit(path, 'Migration', 'normalize invariant', normalize, solve_changed=False, undoable=False)
    saved = files.read_document(path)
    assert saved['properties']['history'][-1]['undoable'] is False
    with pytest.raises(ValueError, match='Nothing to undo'):
        docs.undo_last(path, 'Reviewer')
    assert files.read_document(path)['title'] == 'Normalized'


def test_missing_filter_and_wrong_host_refuse_before_execution(tmp_path, monkeypatch):
    row = setup_task(tmp_path, monkeypatch)
    document = files.read_document(row['session_path'])
    project = next(n for n in document['nodes'] if n['id'].startswith('project-'))
    project['params']['value'] = 'Tower'
    host = next(n for n in document['nodes'] if n['type'] == 'thing.host')
    host['params'].update(host='acad', document='Tower.rvt')
    document['nodes'].append({'id': 'tag', 'type': 'revit.tag', 'title': 'Tag doors',
                              'params': {}, 'position': {'x': 0, 'y': 0}})
    with pytest.raises(ValueError, match='wrong host'):
        tasks.check_work_record(document)
    host['params']['host'] = 'revit'
    with pytest.raises(ValueError, match='visible selection/filter'):
        tasks.check_work_record(document)


def test_legacy_plan_run_twins_merge_without_losing_evidence(tmp_path, monkeypatch):
    row = setup_task(tmp_path, monkeypatch)
    path = row['session_path']
    document = files.read_document(path)
    planned = next(n for n in document['nodes'] if n['title'] == 'Tag')
    document['nodes'].append({'id': 'step-old', 'type': 'thing.agent', 'title': 'Tag',
        'params': {'workshop_step': True, 'status': 'done', 'result': '17 tags'},
        'position': {'x': 44, 'y': 88}, 'agentWork': {'role': 'session'}})
    files.write_document(path, document)
    docs.edit(path, 'Builder', 'reconcile old record', lambda d: [], solve_changed=False)
    saved = files.read_document(path)
    tags = [n for n in saved['nodes'] if n['title'] == 'Tag']
    assert len(tags) == 1 and tags[0]['id'] == planned['id']
    assert tags[0]['params']['result'] == '17 tags'


def test_transcript_calls_belong_to_the_step_that_recorded_them(tmp_path, monkeypatch):
    import json
    from nodelang import agent_work, agent_status
    row = setup_task(tmp_path, monkeypatch)
    calls = [
        {'id': 'd1', 'tool': 'declare', 'input': {'request_id': 'request', 'task': 'Tag'}},
        {'id': 't1', 'tool': 'tag', 'input': {}},
        {'id': 'd2', 'tool': 'declare', 'input': {'request_id': 'request', 'task': 'Compare'}},
        {'id': 't2', 'tool': 'compare', 'input': {}}]
    projected = {}
    monkeypatch.setattr(agent_status, 'read_transcript', lambda *args: {'calls': calls})
    monkeypatch.setattr(agent_work, 'project', lambda document, node, detail, transcript:
                        projected.update({node['title']: [call['id'] for call in transcript['calls']]}))
    with application_history() as history:
        history._db.execute('CREATE TABLE IF NOT EXISTS workshop_declarations(record TEXT)')
        history._db.execute('INSERT INTO workshop_declarations(record) VALUES (?)',
                            (json.dumps({'session': 'builder', 'runtime': 'codex', 'native_session_id': 'native'}),))
        for title in ('Tag', 'Compare'):
            tasks.record_step(history, row['id'], 'builder', 'Builder', title, 'done', request='request', settle=False)
    assert projected == {'Tag': ['d1', 't1'], 'Compare': ['d2', 't2']}


def _run_with_steps(tmp_path, monkeypatch, *steps):
    path = setup_task(tmp_path, monkeypatch)['session_path']

    def add(document):  # a normal edit: the record wiring adds its own empty host
        document['nodes'].extend({'id': 'step%d' % at, 'type': kind, 'title': kind, 'params': dict(params),
                                  'position': {'x': 300 * at, 'y': 400}} for at, (kind, params) in enumerate(steps))
        return []
    docs.edit(path, 'Builder', 'add steps', add, solve_changed=False)
    document = files.read_document(path)
    assert any(n['type'] == 'thing.host' and not n['params'].get('host') for n in document['nodes'])
    return files.SessionFiles(tmp_path / 'sessions').dispatch(
        {'action': 'run', 'path': str(path), 'document': document}, invoke=lambda *args, **kwargs: {})


@pytest.mark.parametrize('kind', ['approval.gate', 'ai.master', 'thing.file.write'])
def test_run_admits_a_session_canvas_with_no_program_in_it(tmp_path, monkeypatch, kind):
    try:
        _run_with_steps(tmp_path, monkeypatch, (kind, {}))
    except ValueError as refused:  # the step itself may lack input; admission must not be what stops it
        assert 'Work record' not in str(refused)


def test_run_still_refuses_a_program_step_with_no_named_host(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match='explicit host'):
        _run_with_steps(tmp_path, monkeypatch, ('approval.gate', {}), ('revit.create_sheets', {}))


@pytest.mark.parametrize('step', [('daily.model_quantities_xlsx', {}), ('host.read', {'host': 'revit'}),
                                  ('skill', {}), ('daily.sheet_preissue_qa', {}), ('integration.mcp_call', {})])
def test_every_step_that_reaches_a_program_still_needs_a_named_host(tmp_path, monkeypatch, step):
    with pytest.raises(ValueError, match='explicit host'):
        _run_with_steps(tmp_path, monkeypatch, step)


@pytest.mark.parametrize('mark', ['agentWork', 'fixed'])
def test_a_program_step_counts_even_when_an_agent_or_fixed_card_holds_it(mark):
    def card(identity, kind, **extra):
        return {'id': identity, 'type': kind, 'title': identity, 'params': {}, **extra}
    document = {'properties': {'taskContext': {'task': 't'}}, 'wires': [],
                'nodes': [card('gate', 'approval.gate'),
                          card('held', 'revit.create_sheets', **{mark: {'owner': 'x'} if mark == 'agentWork' else True})]}
    with pytest.raises(ValueError, match='explicit host'):
        tasks.check_work_record(document)


def test_a_task_only_recorded_by_agents_keeps_its_step_as_the_plan(tmp_path, monkeypatch):
    monkeypatch.setenv('ARCHHUB_TEST_STATE_DIR', str(tmp_path))
    with application_history() as history:
        row = tasks.create(history, 'Tower drawings', 'founder')
        tasks.record_step(history, row['id'], 'a', 'A', None, 'done', settle=False)
    assert files.session_plan(files.read_document(row['session_path'])) == ['Tower drawings']


def test_a_planned_card_keeps_its_place_when_its_record_joins_it(tmp_path, monkeypatch):
    row = setup_task(tmp_path, monkeypatch)
    document = files.read_document(row['session_path'])
    planned = next(n for n in document['nodes'] if 'plan_order' in n['params'])
    record = {**planned, 'id': 'step-record', 'params': {'workshop_step': True, 'unplanned': True, 'status': 'done'}}
    document['nodes'].append(record)
    tasks._wire_work_record(document)
    assert planned['title'] in files.session_plan(document)
