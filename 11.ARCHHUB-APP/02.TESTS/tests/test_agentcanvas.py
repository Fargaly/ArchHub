"""Task-owned workflow creation and automatic agent steps, with disposable state only."""
import pytest


@pytest.fixture
def history(tmp_path, monkeypatch):
    for name in ('USERPROFILE', 'HOME', 'LOCALAPPDATA', 'APPDATA', 'TEMP', 'TMP'):
        directory = tmp_path / name
        directory.mkdir()
        monkeypatch.setenv(name, str(directory))
    monkeypatch.setenv('ARCHHUB_TEST_STATE_DIR', str(tmp_path / 'state'))
    from nodelang.workshop_mailbox import application_history
    with application_history(database=tmp_path / 'messages.sqlite3') as held:
        yield held


def _work(document):
    """The canvas without the project and host nodes GRAPHRECORD (founder 2026-12-15) draws for its task."""
    task = (document.get('properties') or {}).get('taskContext', {}).get('task')
    record = {'project-' + task, 'host-' + task} if task else set()
    assert record <= {n['id'] for n in document['nodes']}
    return [n for n in document['nodes'] if n['id'] not in record]


def test_create_has_start_and_does_not_select_file(history):
    from nodelang import workshop_tasks as tasks
    from nodelang.session_files import SessionFiles, read_document
    row = tasks.create(history, 'Review drawings', 'founder')
    document = read_document(row['session_path'])
    start = document['nodes'][0]
    assert (start['id'], start['type'], start['title']) == ('start', 'thing.session', 'Session')
    assert start['params']['value'] == 'Review drawings'
    assert len(document['nodes']) == 4 and all(n['fixed'] for n in document['nodes'])
    assert document['properties']['taskContext']['task'] == row['id']
    assert not SessionFiles().current_path()
    assert tasks.open_session(history, row['id'], select=False)['path'] == row['session_path']


def test_backfill_all_94_preserves_data_and_is_idempotent(history):
    from nodelang import workshop_tasks as tasks
    from nodelang.session_files import read_document
    for i in range(94):
        tasks._write(history, "INSERT INTO workshop_tasks(id,title,status,created_by,created_at,updated_at,result) "
                     "VALUES(?,?,'open','founder','then','then','retained')", (str(i), 'Task ' + str(i)))
    before = [tuple(row) for row in history._db.execute('SELECT id,title,status,result,created_at FROM workshop_tasks')]
    assert tasks.backfill_sessions(history) == 94
    rows = tasks.rows(history)
    contents = {r['session_path']: read_document(r['session_path']) for r in rows}
    assert len(contents) == 94
    assert len([tasks.open_session(history, row['id'], select=False) for row in rows]) == 94
    assert tasks.backfill_sessions(history) == 0
    assert before == [tuple(row) for row in history._db.execute('SELECT id,title,status,result,created_at FROM workshop_tasks')]
    assert contents == {p: read_document(p) for p in contents}


def test_failed_backfill_rolls_back_bindings_and_reuses_written_file(history, monkeypatch):
    from nodelang import workshop_tasks as tasks, canvas_documents
    from nodelang.session_files import sessions_directory
    for key in ('a', 'b'):
        tasks._write(history, "INSERT INTO workshop_tasks(id,title,status,created_by,created_at,updated_at) "
                     "VALUES(?,?,'open','founder','then','then')", (key, key))
    edit = canvas_documents.edit
    def fail(path, *args, **kwargs):
        if path.stem == 'b':
            raise OSError('simulated disk failure')
        return edit(path, *args, **kwargs)
    monkeypatch.setattr(canvas_documents, 'edit', fail)
    with pytest.raises(OSError, match='simulated disk failure'):
        tasks.backfill_sessions(history)
    assert all(row['session_path'] is None for row in tasks.rows(history))
    path = sessions_directory() / 'a.archhub'
    written = path.read_bytes()
    monkeypatch.setattr(canvas_documents, 'edit', edit)
    assert tasks.backfill_sessions(history) == 2
    assert path.read_bytes() == written


def test_file_writes_do_not_hold_mailbox_transaction(history, monkeypatch):
    from nodelang import workshop_tasks as tasks, canvas_documents
    edit = canvas_documents.edit
    def unlocked(*args, **kwargs):
        assert not history._db.in_transaction
        return edit(*args, **kwargs)
    monkeypatch.setattr(canvas_documents, 'edit', unlocked)
    tasks.create(history, 'New task', 'founder')
    tasks._write(history, "INSERT INTO workshop_tasks(id,title,status,created_by,created_at,updated_at) "
                 "VALUES('old','Old task','open','founder','then','then')", ())
    assert tasks.backfill_sessions(history) == 1


def test_migration_only_on_first_writable_open(history, monkeypatch):
    from nodelang import workshop_tasks as tasks, workshop_mailbox as mailbox
    path = history._database_path if hasattr(history, '_database_path') else history._db.execute('PRAGMA database_list').fetchone()[2]
    mailbox._SESSION_MIGRATED.discard(str(__import__('pathlib').Path(path).resolve()))
    calls = []
    monkeypatch.setattr(tasks, 'backfill_sessions', lambda held: calls.append(held) or 0)
    with mailbox.application_history(database=path, read_only=True):
        pass
    assert calls == []
    for _ in range(2):
        with mailbox.application_history(database=path):
            pass
    assert len(calls) == 1


def test_declare_and_complete_write_ordered_steps_without_canvas_calls(history):
    from nodelang import workshop_tasks as tasks
    from nodelang.session_files import read_document
    task = tasks.create(history, 'Coordinate drawings', 'founder')
    for owner, label in [('codex-session', 'Codex'), ('claude-session', 'Claude Code')]:
        assert tasks.declared(history, 'root-' + owner, task['id'], 'Review drawings', 'working', owner, label)
        assert tasks.release(history, task['id'], owner)
    assert tasks.declared(history, 'root-codex-session', task['id'], 'Export drawings', 'working', 'codex-session', 'Codex')
    document = read_document(task['session_path'])
    steps = [n for n in document['nodes'] if n.get('params', {}).get('workshop_step')]
    assert len(steps) == 2
    # GRAPHRECORD: each declared step stays in order; a later one does not rename the earlier record.
    assert [n['title'] for n in steps] == ['Review drawings', 'Export drawings']
    assert steps[1]['params']['status'] == 'working' and steps[1]['params']['agent'] == 'Codex'
    scaffold_wires = {('fixed-agent', 'agent', 'start', 'agent'),
                      ('fixed-you', 'profile', 'start', 'profile'),
                      ('fixed-workshop', 'rules', 'start', 'rules')}
    step_wires = [w for w in document['wires']
                  if (w['from']['node'], w['from']['socket'], w['to']['node'], w['to']['socket']) not in scaffold_wires]
    assert all(w['to']['node'] != 'start' for w in step_wires)
    assert [(w['from']['node'], w['to']['node']) for w in step_wires] == [
        ('project-' + task['id'], 'host-' + task['id']),
        ('host-' + task['id'], steps[0]['id']), (steps[0]['id'], steps[1]['id'])]
    assert tasks.complete(history, task['id'], 'codex-session', 'commit 12345678')
    updated = read_document(task['session_path'])
    step = next(n for n in updated['nodes'] if n['id'] == steps[1]['id'])
    assert step['params']['status'] == 'done'
    assert step['params']['result'] == 'commit 12345678'
    assert len(updated['nodes']) == 8 and len(_work(updated)) == 6
    assert len([n for n in updated['nodes'] if n.get('fixed')]) == 4


def test_two_agents_declaring_one_step_title_keep_both_records(history):
    from nodelang import workshop_tasks as tasks
    from nodelang.session_files import read_document
    task = tasks.create(history, 'Coordinate drawings', 'founder')
    for owner, label in [('codex-session', 'Codex'), ('claude-session', 'Claude Code')]:
        assert tasks.declared(history, 'root-' + owner, task['id'], 'Review drawings', 'working', owner, label)
    steps = [n for n in read_document(task['session_path'])['nodes'] if n.get('params', {}).get('workshop_step')]
    assert [(n['title'], n['params']['agent']) for n in steps] == [
        ('Review drawings', 'Codex'), ('Review drawings', 'Claude Code')]


def test_legacy_open_creates_start_once(history):
    from nodelang import workshop_tasks as tasks
    from nodelang.session_files import read_document
    tasks._write(history, "INSERT INTO workshop_tasks(id,title,status,created_by,created_at,updated_at) "
                 "VALUES('legacy','Legacy task','open','founder','then','then')", ())
    first = tasks.open_session(history, 'legacy', select=False)
    second = tasks.open_session(history, 'legacy', select=False)
    assert first['path'] == second['path']
    document = read_document(first['path'])
    assert document['nodes'][0]['params'] == {'value': 'Legacy task', 'workspace': ''}
    assert len(document['nodes']) == 4 and len(document['wires']) == 3
    assert len([n for n in document['nodes'] if n['id'] == 'start']) == 1


def test_bound_open_reuses_workflow_even_with_another_path(history, tmp_path):
    from nodelang import workshop_tasks as tasks
    from nodelang.session_files import new_document, read_document, write_document
    row = tasks.create(history, 'Bound workflow', 'founder')
    other = tmp_path / 'other.archhub'
    write_document(other, new_document('Other workflow'))
    before = other.read_bytes()
    opened = tasks.open_session(history, row['id'], str(other), select=False)
    assert opened['path'] == row['session_path']
    assert opened['id'] == read_document(row['session_path'])['id']
    assert other.read_bytes() == before
    assert tasks.get(history, row['id'])['revision'] == row['revision']


def test_step_reads_its_own_mailbox_not_profile_database(history):
    from nodelang import workshop_tasks as tasks
    from nodelang.workshop_mailbox import ROOM, CATEGORY
    from nodelang.session_files import read_document
    row = tasks.create(history, 'Mailbox owner', 'founder')
    message = history.append(ROOM, author='Agent [agent]', content='Own mailbox message', category=CATEGORY,
                             idempotency_key='own-mailbox-message')
    tasks.record_step(history, row['id'], 'agent', 'Agent', 'Work', 'working')
    step = _work(read_document(row['session_path']))[-1]
    assert step['params']['message_id'] == message['id']
    assert step['params']['last_message'] == 'Own mailbox message'


def test_second_agent_joins_as_member_and_finishes_only_its_step(history):
    from nodelang import workshop_tasks as tasks
    from nodelang.session_files import read_document
    task = tasks.create(history, 'Held task', 'founder')
    tasks.claim(history, task['id'], 'first', 'First')
    assert tasks.declared(history, 'second-root', task['id'], 'Second step', 'working', 'second', 'Second') == task['id']
    steps = [n for n in read_document(task['session_path'])['nodes'] if n.get('params', {}).get('workshop_step')]
    assert len(steps) == 1 and steps[-1]['params']['agent'] == 'Second'
    assert sorted(m['owner'] for m in tasks.get(history, task['id'])['members']) == ['first', 'second']
    assert tasks.complete(history, task['id'], 'second', 'my part')          # its step is done; first still works
    assert tasks.get(history, task['id'])['status'] == 'claimed'
    assert not tasks.complete(history, task['id'], 'outsider', 'not a member')
    assert _work(read_document(task['session_path']))[-1]['params']['status'] == 'done'


def test_declared_task_and_new_purpose_have_files(history):
    from nodelang import workshop_tasks as tasks
    from nodelang.session_files import read_document
    # Agents are not sessions: a new purpose makes no row and no file; naming his task joins it.
    for request in ('FIRST', 'SECOND'):
        assert not tasks.declared(history, 'root', request, 'Declared work', 'working', 'agent', 'Agent')
    assert tasks.rows(history) == []
    task = tasks.create(history, 'Declared work', 'founder')
    assert tasks.declared(history, 'root', task['id'], 'Declared work', 'working', 'agent', 'Agent') == task['id']
    rows = tasks.rows(history)
    assert len(rows) == 1
    assert all(read_document(row['session_path']) for row in rows)


def test_completion_file_failure_reconciles_on_retry(history, monkeypatch):
    from nodelang import workshop_tasks as tasks, canvas_documents
    from nodelang.session_files import read_document
    row = tasks.create(history, 'Finish task', 'founder')
    tasks.claim(history, row['id'], 'agent', 'Agent')
    edit = canvas_documents.edit
    def fail(*args, **kwargs):
        raise OSError('disk unavailable')
    monkeypatch.setattr(canvas_documents, 'edit', fail)
    with pytest.raises(OSError, match='disk unavailable'):
        tasks.complete(history, row['id'], 'agent', 'commit 12345678')
    monkeypatch.setattr(canvas_documents, 'edit', edit)
    assert tasks.complete(history, row['id'], 'agent', 'commit 12345678')
    step = _work(read_document(row['session_path']))[-1]
    assert step['params']['result'] == 'commit 12345678'
    assert step['params']['status'] == 'done'


def test_done_declaration_never_copies_another_agents_result(history):
    from nodelang import workshop_tasks as tasks
    from nodelang.session_files import read_document
    row = tasks.create(history, 'Shared task', 'founder')
    tasks.claim(history, row['id'], 'first', 'First')
    tasks.complete(history, row['id'], 'first', 'commit first-agent')
    assert not tasks.declared(history, 'second-root', row['id'], 'My step finished', 'done', 'second', 'Second')
    steps = [n for n in read_document(row['session_path'])['nodes'] if n.get('params', {}).get('workshop_step')]
    # A failed completion writes no step (no ghost done card); the first agent's step keeps its own result.
    assert [s['params']['agent'] for s in steps] == ['First']
    assert steps[-1]['params']['result'] == 'commit first-agent' and steps[-1]['params']['status'] == 'done'
    assert tasks.get(history, row['id'])['result'] == 'commit first-agent'


@pytest.mark.parametrize('identity', ['../escape', 'app:workshop:declaration:legacy', 'CON', 'a/b'])
def test_legacy_task_ids_stay_inside_sessions_directory(history, identity):
    from pathlib import Path
    from nodelang import workshop_tasks as tasks
    from nodelang.session_files import sessions_directory, read_document
    tasks._write(history, "INSERT INTO workshop_tasks(id,title,status,created_by,created_at,updated_at) "
                 "VALUES(?,'Legacy task','open','founder','then','then')", (identity,))
    assert tasks.backfill_sessions(history) == 1
    row = tasks.get(history, identity)
    assert Path(row['session_path']).parent == sessions_directory()
    assert read_document(row['session_path'])['properties']['taskContext']['task'] == identity
    assert tasks.backfill_sessions(history) == 0


def test_native_transcripts_are_bounded_and_provider_scoped(history, monkeypatch, tmp_path):
    import json
    from nodelang.agent_status import read_transcript, transcript_path
    monkeypatch.setenv('ARCHHUB_AGENT_PROFILE', str(tmp_path))
    codex = tmp_path / '.codex/sessions/fixture/rollout-date-native-id.jsonl'
    claude = tmp_path / '.claude/projects/fixture/native-id.jsonl'
    for path in (codex, claude):
        path.parent.mkdir(parents=True, exist_ok=True)
    codex.write_text('\n'.join(json.dumps(row) for row in [None, [], {'type': 'response_item', 'payload': None},
        {'type': 'response_item', 'payload': {'type': 'message', 'role': 'assistant', 'content': [{'type': 'output_text', 'text': 'Codex answer'}]}}]), encoding='utf-8')
    claude.write_text(json.dumps({'type': 'assistant', 'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': 'Claude answer'}]}}), encoding='utf-8')
    assert read_transcript('codex', 'native-id')['messages'][0]['text'] == 'Codex answer'
    assert read_transcript('claude', 'native-id')['messages'][0]['text'] == 'Claude answer'
    assert transcript_path('codex', '../native-id') is None
    assert transcript_path('codex', '*') is None
    assert transcript_path('unsupported', 'native-id') is None
    with pytest.raises(ValueError, match='No native transcript'):
        read_transcript('claude', 'missing-id')


def test_agents_view_does_not_create_or_change_workflows(history, monkeypatch):
    import json
    import os
    import psutil
    from nodelang import workshop_tasks as tasks, workshop_mailbox as mailbox, nograph_server as server, canvas_documents
    task = tasks.create(history, 'Read only workflow', 'founder')
    before = __import__('pathlib').Path(task['session_path']).read_bytes()
    history._db.execute('CREATE TABLE workshop_declarations(root TEXT PRIMARY KEY,record TEXT NOT NULL)')
    declaration = {'root': 'root', 'agent': 'Agent', 'session': 'session', 'status': 'working', 'runtime': 'codex',
                   'request_id': task['id'], 'pid': os.getpid(), 'created_at': psutil.Process().create_time()}
    history._db.execute('INSERT INTO workshop_declarations VALUES(?,?)', ('root', json.dumps(declaration)))
    monkeypatch.setattr(mailbox, 'profile_database', lambda: __import__('pathlib').Path(history._db.execute('PRAGMA database_list').fetchone()[2]))
    monkeypatch.setattr(server, '_list_agents', lambda: [])
    def never(*args, **kwargs):
        raise AssertionError('A derived Agents view wrote a workflow')
    monkeypatch.setattr(canvas_documents, 'edit', never)
    graph = server.r_agents_canvas(None, None)
    assert len(graph['sessions']) == 1 and len(graph['wires']) == 1
    assert graph['tasks'][0]['id'] == task['id']
    assert __import__('pathlib').Path(task['session_path']).read_bytes() == before
    assert tasks.get(history, task['id'])['revision'] == task['revision']


def test_backfill_binding_failure_is_atomic(history):
    import sqlite3
    from nodelang import workshop_tasks as tasks
    for key in ('a', 'b'):
        tasks._write(history, "INSERT INTO workshop_tasks(id,title,status,created_by,created_at,updated_at) "
                     "VALUES(?,?,'open','founder','then','then')", (key, key))
    history._db.execute("CREATE TRIGGER fail_binding BEFORE UPDATE OF session_path ON workshop_tasks "
                        "WHEN NEW.id='b' BEGIN SELECT RAISE(ABORT,'simulated binding failure'); END")
    with pytest.raises(sqlite3.IntegrityError, match='simulated binding failure'):
        tasks.backfill_sessions(history)
    assert all(row['session_path'] is None for row in tasks.rows(history))
    history._db.execute('DROP TRIGGER fail_binding')
    assert tasks.backfill_sessions(history) == 2


def test_migration_does_not_block_other_mailbox_opens(history, monkeypatch):
    import threading
    from nodelang import workshop_mailbox as mailbox
    path = history._db.execute('PRAGMA database_list').fetchone()[2]
    lock, finished, errors = threading.Lock(), threading.Event(), []
    monkeypatch.setattr(mailbox, '_SESSION_MIGRATION_LOCK', lock)
    def open_mailbox():
        try:
            with mailbox.application_history(database=path):
                pass
        except Exception as error:
            errors.append(error)
        finally:
            finished.set()
    with lock:
        worker = threading.Thread(target=open_mailbox)
        worker.start()
        completed = finished.wait(1.5)
    worker.join(3)
    assert completed and not errors


def test_isolated_machine_agent_source_never_reads_processes(monkeypatch):
    from nodelang import agent_runtime_registry as registry
    def forbidden():
        raise AssertionError('Isolated owner enumerated real machine processes')
    monkeypatch.setattr(registry, '_runtime_process_table', forbidden)
    assert registry.discover_runtime_processes() == {'processes': [], 'complete': True}


def test_production_machine_agent_source_still_discovers_processes(monkeypatch):
    from nodelang import agent_runtime_registry as registry
    monkeypatch.delenv('ARCHHUB_TEST_STATE_DIR')
    calls = []
    monkeypatch.setattr(registry, '_runtime_process_table', lambda: calls.append(True) or {})
    monkeypatch.setattr(registry.time, 'time', lambda: 123.0)
    assert registry.discover_runtime_processes() == {'processes': [], 'complete': True, 'observed_at': 123.0}
    assert calls == [True]


def test_rendered_agents_and_task_steps():
    import os
    from pathlib import Path
    import subprocess
    import sys
    root = Path(__file__).resolve().parents[2]
    browser_cache = os.environ.get('PLAYWRIGHT_BROWSERS_PATH') or subprocess.check_output(
        ['node', '-p', "require('node:path').join(require('node:os').userInfo().homedir,'AppData/Local/ms-playwright')"],
        text=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).strip()
    for command in (['node', '--max-old-space-size=512', '03.TOOLS/packaging/compile_studio.cjs'],
                    ['node', '02.TESTS/tests_js/agentcanvas.cjs']):
        result = subprocess.run(command, cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=240,
                                env={**os.environ, 'PLAYWRIGHT_BROWSERS_PATH': browser_cache, 'ARCHHUB_COURT_PYTHON': sys.executable},
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        print(result.stdout)
        assert result.returncode == 0, result.stdout + result.stderr


def test_agents_on_different_requests_get_separate_rows_and_cannot_finish_each_other(history):
    from nodelang import workshop_tasks as tasks
    from nodelang.session_files import read_document
    a, b = tasks.create(history, 'Work A', 'founder'), tasks.create(history, 'Work B', 'founder')
    first = tasks.declared(history, 'root-a', a['id'], 'Work A', 'working', 'agent-a', 'Agent A', 'Tower')
    second = tasks.declared(history, 'root-b', b['id'], 'Work B', 'working', 'agent-b', 'Agent B', 'Tower')
    assert first and second and first != second
    assert not tasks.complete(history, first, 'agent-b', 'not my work')
    assert not tasks.complete(history, second, 'agent-a', 'not my work')
    for task, agent in ((first, 'Agent A'), (second, 'Agent B')):
        steps = [n for n in read_document(tasks.get(history, task)['session_path'])['nodes'] if n.get('params', {}).get('workshop_step')]
        assert [(s['params']['agent'], s['params']['status']) for s in steps] == [(agent, 'working')]


def test_home_duplicate_copies_clicked_task_downstream_without_authority(history):
    from pathlib import Path
    from nodelang import workshop_tasks as tasks
    from nodelang.session_files import SessionFiles, read_document, write_document
    files = SessionFiles()
    a, b = [tasks.create(history, title, 'founder') for title in ('Selected A', 'Clicked B')]
    tasks.open_session(history, a['id'])
    target = Path(b['session_path'])
    source = read_document(target)
    def step(identity, engine, params):
        return {'id':identity, 'type':engine, 'title':identity, 'params':params, 'position':{'x':20,'y':40}}
    source['nodes'] += [
        step('active', 'trigger.schedule', {'armed':True}),
        step('first', 'note', {'label':'keep', 'rows':[{'Owner':'Architect','Width':900}], 'headers':{'Authorization':'private'}}),
        {**step('second', 'thing.file.write', {'content':'answer', 'permissions':['write']}),
         'result':{'status':'Done'}, 'agentWork':{'role':'step','owner':'held'},
         'ports':{'source':[],'target':[{'id':'content','type':'string'}]}},
        step('other', 'note', {'value':'unrelated'})]
    wire = {'id':'typed','from':{'node':'first','socket':'value'},
            'to':{'node':'second','socket':'content'},'matching':'Longest','rule':'value > 1'}
    source['wires'] += [wire, {'id':'live','from':{'node':'active','socket':'fire'},
                               'to':{'node':'start','socket':'value'}}]
    write_document(target, source)
    before = target.read_bytes()
    with pytest.raises(ValueError, match='changed'):
        tasks.duplicate_home_task(history, b['id'], a['session_path'], files)
    made = tasks.duplicate_home_task(history, b['id'], str(target), files)
    row = tasks.get(history, made['taskId'])
    assert row['id'] not in (a['id'], b['id']) and row['title'] == 'Clicked B (fork)'
    assert row['session_path'] == made['path'] and Path(made['path']) != target
    assert not row['owner'] and not row['members']
    dest = read_document(made['path'])
    assert dest['properties']['taskContext']['task'] == row['id']
    steps = {n['id']: n for n in _work(dest) if not n.get('fixed')}
    assert steps.keys() == {'first','second'} and wire in dest['wires']
    assert steps['first']['params'] == {'label':'keep','rows':[{'Owner':'Architect','Width':900}],'headers':{}}
    assert steps['second']['params'] == {'content':'answer'}
    assert steps['second']['frozen'] and steps['second']['approvalRequired']
    assert not {'agentWork','result'} & steps['second'].keys()
    assert steps['second']['ports'] == source['nodes'][-2]['ports']
    assert target.read_bytes() == before and files.current_path() == a['session_path']


def test_home_paused_schedule_preserves_existing_start_trigger(history):
    from nodelang import workshop_tasks as tasks
    from nodelang.session_files import SessionFiles, read_document
    task = tasks.create(history, 'Existing schedule', 'founder')
    files = SessionFiles()
    args = {'action':'add-automation','trigger':'schedule','path':task['session_path']}
    original = files.dispatch(args)['node']
    before = read_document(args['path'])
    added = files.dispatch({**args, 'armed':False})['node']
    after = read_document(args['path'])
    assert before['wires'] == after['wires']
    assert any(w['from']['node'] == original and w['to'] == {'node':'start','socket':'value'}
               for w in after['wires'])
    assert next(n for n in after['nodes'] if n['id']==added)['params']['armed'] is False
    assert next(n for n in after['nodes'] if n['id']==original)['params'].get('armed', True)


def test_home_fork_retains_registered_project_and_relative_file(history, tmp_path, monkeypatch):
    from pathlib import Path
    from nodelang import workshop_tasks as tasks, workspace_roots_catalogue
    from nodelang.session_files import SessionFiles, new_document, read_document, resolve_file_parameter, write_document

    ws = tmp_path / 'registered'
    ws.mkdir()
    roots = {'project-fixture':{'label':'Registered fixture', 'path':str(ws)}}
    monkeypatch.setattr(workspace_roots_catalogue, 'read_registered_roots', lambda: (roots, None))
    files = SessionFiles()
    task = tasks.create(history, 'Assigned work', 'founder', workspace='project-fixture')
    doc = read_document(task['session_path'])
    node = {'id':'file', 'type':'thing.file', 'params':{'path':'attachment.txt'}, 'position':{'x':0,'y':0}}
    doc['nodes'].append(node)
    write_document(task['session_path'], doc)
    created = tasks.duplicate_home_task(history, task['id'], task['session_path'], files)
    fork = read_document(created['path'])
    assert tasks.get(history, created['taskId'])['project'] == 'Registered fixture'
    assert fork['properties']['taskContext']['workspace'] == 'project-fixture'

    source = tmp_path / 'external' / 'Source.archhub'
    source.parent.mkdir()
    target = source.with_name('attachment.txt')
    target.write_text('attachment', encoding='utf-8')
    original = new_document('External')
    original['nodes'].append(node)
    write_document(source, original)
    files.remember(str(source), original)
    made = tasks.duplicate_home_task(history, None, str(source), files)
    copied = next(n for n in read_document(made['path'])['nodes'] if n['id'] == 'file')
    assert Path(resolve_file_parameter(copied['params']['path'], made['path'])) == target


@pytest.mark.parametrize('previous', ['open', 'done'])
def test_home_archive_undo_restores_same_task_once(history, previous):
    from nodelang import workshop_tasks as tasks
    from nodelang.session_files import read_document
    row = tasks.create(history, 'Archive fixture', 'founder')
    key, path = row['id'], row['session_path']
    if previous == 'done':
        tasks.set_status(history, key, 'DONE')
    else:
        tasks.claim(history, key, 'fixture-agent', 'Fixture agent')
    tasks.archive(history, key)
    revision = tasks.get(history, key)['revision']
    with pytest.raises(tasks.TaskConflict):
        tasks.restore_archived(history, key, revision - 1)
    assert read_document(path)['properties']['state'] == 'archived'
    assert tasks.restore_archived(history, key, revision)
    after = tasks.get(history, key)
    assert after['status'] == previous and not after['archived'] and after['session_path'] == path
    assert all(not m.get('lease_until') for m in after['members'])
    assert read_document(path)['properties']['state'] == previous
    with pytest.raises(tasks.TaskConflict):
        tasks.restore_archived(history, key, revision)


def test_home_archive_undo_status_belongs_to_owner(history, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from nodelang import nograph_server, workshop_mailbox, workshop_tasks as tasks
    from nodelang.session_files import read_document
    monkeypatch.setattr(workshop_mailbox, 'application_history', lambda: nullcontext(history))
    def route(name, *args):
        request = SimpleNamespace(method='POST', body={'action':'data-api','function':name,'args':list(args)})
        return nograph_server.r_workshop(None, request)['result']
    row = tasks.create(history, 'Owner state fixture', 'founder')
    key = row['id']
    receipt = route('archiveTask', key)
    rev = receipt['revision']
    assert 'previous' not in receipt
    assert not route('restoreArchivedTask', key, rev, 'done')['ok']
    assert tasks.get(history, key)['archived']
    assert route('restoreArchivedTask', key, rev)['ok']
    assert tasks.get(history, key)['status'] == 'open'
    assert read_document(row['session_path'])['properties']['state'] == 'open'
    receipt = route('archiveTask', key)
    tasks.rename(history, key, 'Edited while archived')
    for obsolete in (receipt['revision'], tasks.get(history, key)['revision']):
        result = route('restoreArchivedTask', key, obsolete)
        assert not result['ok'] and 'Undo is no longer available' in result['error']
    assert tasks.get(history, key)['archived']
    tasks._write(history, 'UPDATE workshop_tasks SET archive_previous=NULL,archive_revision=NULL WHERE id=?',(key,))
    legacy = route('restoreArchivedTask', key, tasks.get(history, key)['revision'])
    assert not legacy['ok'] and 'not recorded' in legacy['error']
    assert read_document(row['session_path'])['properties']['state'] == 'archived'
