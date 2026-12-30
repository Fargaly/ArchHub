"""Portable sessions: real engines, atomic save and shareable file contracts."""
import copy
import json
import os
from pathlib import Path
import stat
import time
import pytest
from nodelang.session_files import SessionFiles, catalogue, new_document, read_document, run_document, write_document


def test_workflows_are_separate_from_agent_sessions_without_rewriting_old_files(tmp_path, monkeypatch):
    import json
    from nodelang import session_files
    directory = tmp_path / 'Sessions'
    directory.mkdir()
    monkeypatch.setattr(session_files, 'sessions_directory', lambda: directory)
    owner = SessionFiles(directory)
    for index in range(146):
        document = new_document('Workflow ' + str(index) if index < 31 else 'Agent ' + str(index))
        if index >= 31:
            document['properties']['taskContext'] = {'task': 'task-' + str(index)}
        # Legacy fixture bytes include noncanonical whitespace and no kind field.
        (directory / (str(index) + '.archhub')).write_text(json.dumps(document), encoding='utf-8')
    path = directory / '0.archhub'
    before = path.read_bytes()
    rows = owner.dispatch({'action': 'catalogue'})['sessions']
    assert len(rows) == 146
    assert len([row for row in rows if row['kind'] == 'workflow']) == 31
    assert len([row for row in rows if row['kind'] == 'agent-session']) == 115
    effects = []
    opened = owner.dispatch({'action': 'open', 'path': str(path)}, invoke=lambda *args: effects.append(args))
    owner.dispatch({'action': 'save', 'path': str(path), 'document': opened['document']})
    assert owner.dispatch({'action': 'open', 'path': str(path)})['document'] == opened['document']
    assert path.read_bytes() == before and effects == []


def test_legacy_agent_markers_and_explicit_workflow_kind():
    from nodelang.session_files import document_kind
    document = new_document('Replay')
    document['nodes'] = [{'type': 'thing.agent', 'params': {'session': 'native'}, 'agentWork': {'role': 'session'}}]
    assert document_kind(document) == 'workflow'
    document['properties']['taskContext'] = {'task': 'task-1'}
    assert document_kind(document) == 'agent-session'
    for kind in ('workflow', 'agent-session', 'skill'):
        document['properties']['kind'] = kind
        assert document_kind(document) == kind


def test_unsupported_kind_does_not_abort_catalogue(tmp_path, monkeypatch, caplog):
    import json
    from nodelang import session_files
    monkeypatch.setattr(session_files, 'sessions_directory', lambda: tmp_path)
    owner = SessionFiles(tmp_path)
    for name, properties in [('good', {}), ('bad', {'kind': 'unsupported'}),
                             ('agent', {'kind': 'unsupported', 'taskContext': {'task': 'task-1'}})]:
        document = new_document(name)
        document['properties'].update(properties)
        (tmp_path / (name + '.archhub')).write_text(json.dumps(document), encoding='utf-8')
    before = {path: path.read_bytes() for path in tmp_path.glob('*.archhub')}
    for _ in range(2):
        rows = owner.dispatch({'action': 'catalogue'})['sessions']
        assert {row['title']: row['kind'] for row in rows} == {'good': 'workflow', 'bad': 'workflow', 'agent': 'agent-session'}
    assert len([record for record in caplog.records if 'Unsupported document kind' in record.message]) == 2
    assert all(path.read_bytes() == data for path, data in before.items())


def test_library_collapse_and_list_filters_persist_and_reject_unknown(tmp_path):
    from nodelang.nograph_server import JsonFile, Refused, r_settings_action
    from nodelang.library_engines import LIBRARY_PRESENTATION
    from types import SimpleNamespace
    path = tmp_path / 'settings.json'
    def action(function, args=()):
        server = SimpleNamespace(files={'companion': None, 'settings': JsonFile(path, {})})
        return r_settings_action(server, SimpleNamespace(body={'function': function, 'args': args}))['result']
    categories = list(dict.fromkeys(category for category, _ in LIBRARY_PRESENTATION))
    assert action('readLibraryCollapsed')['libraryCategories'] == categories
    assert action('setLibraryCollapsed', [categories])['libraryCollapsed'] == categories
    assert action('readLibraryCollapsed')['libraryCollapsed'] == categories
    with pytest.raises(Refused, match='valid Library categories'):
        action('setLibraryCollapsed', [['unknown']])
    assert action('readSessionListFilters')['sessionListFilters'] == {}
    action('setSessionListFilter', ['home', 'workflow'])
    assert action('readSessionListFilters')['sessionListFilters'] == {'home': 'workflow'}
    with pytest.raises(Refused, match='session list and filter'):
        action('setSessionListFilter', ['home', 'skill'])
    # The Library shelf has no session list any more; Home is the one saved-document list.
    with pytest.raises(Refused, match='session list and filter'):
        action('setSessionListFilter', ['library', 'agent-session'])


def test_every_engine_has_one_declared_category_and_unavailable_cards_have_reasons(monkeypatch):
    from nodelang.library_engines import LIBRARY_PRESENTATION, library_catalogue, engine_categories, _engine_category
    from nodelang.pipeline_engines import PIPELINE_ENGINES
    groups = library_catalogue()
    declared = {category for category, _ in LIBRARY_PRESENTATION}
    seen = {}
    for group in groups:
        assert group['cat'] in declared, group['cat']
        for item in group['items']:
            seen.setdefault(item['engine'], set()).add(item['cat'])
            if item.get('noEngine'):
                assert item.get('reason') and not item.get('hidden'), item['id']
    assert set(PIPELINE_ENGINES) <= set(seen)
    assert not {engine: cats for engine, cats in seen.items() if len(cats) != 1}
    assert all(category in declared for category in engine_categories(groups).values())
    assert sum(item['title'] == 'Schedule' for group in groups for item in group['items']) == 1
    with pytest.raises(ValueError, match='unclassified.new_engine'):
        _engine_category('unclassified.new_engine')
    monkeypatch.setitem(PIPELINE_ENGINES, 'unclassified.new_engine', lambda params, feeds: ({}, ''))
    with pytest.raises(ValueError, match='unclassified.new_engine'):
        library_catalogue()


def test_external_filename_survives_open_autosave_save_and_reopen(tmp_path):
    owner = SessionFiles()
    path = tmp_path / 'bbc4-af-wfl-all-001-2026-11-08.archhub'
    document = new_document('Different document title')
    document['nodes'] = [{'id': 'effect', 'type': 'thing.file.write', 'params': {},
                          'position': {'x': 0, 'y': 0}}]
    write_document(path, document)
    before = path.read_bytes()
    effects = []
    opened = owner.dispatch({'action': 'open', 'path': str(path)}, invoke=lambda *args: effects.append(args))
    assert opened['path'] == str(path) and path.read_bytes() == before and effects == []
    edited = opened['document']
    edited['title'] = 'Updated internal title'
    edited['notes'].append({'id': 'edit', 'text': 'External edit persists'})
    saved = owner.dispatch({'action': 'autosave', 'path': str(path), 'document': edited})
    assert saved['path'] == str(path) and path.exists()
    assert read_document(path)['notes'] == edited['notes']
    saved['document']['title'] = 'Explicit save title'
    saved = owner.dispatch({'action': 'save', 'path': str(path), 'document': saved['document']})
    reopened = owner.dispatch({'action': 'open', 'path': str(path)}, invoke=lambda *args: effects.append(args))
    assert saved['path'] == reopened['path'] == str(path)
    assert reopened['document']['title'] == 'Explicit save title'
    assert read_document(path)['notes'] == edited['notes'] and path.read_bytes() != before
    assert list(tmp_path.glob('*.archhub')) == [path] and effects == []
    assert owner.current_path() == str(path)
    assert owner.recent()[0]['path'] == str(path)


def test_managed_open_keeps_filename_until_autosave_and_follows_identity():
    from nodelang import session_files
    owner = SessionFiles()
    saved = owner.dispatch({'action': 'save', 'document': new_document('Original')})
    path = Path(saved['path'])
    changed = saved['document']
    changed['title'] = 'Managed title'
    write_document(path, changed)
    before = path.read_bytes()
    opened = owner.dispatch({'action': 'open', 'path': str(path)})
    assert opened['path'] == str(path) and path.read_bytes() == before
    renamed = owner.dispatch({'action': 'autosave', 'path': str(path), 'document': opened['document']})
    target = owner.directory / 'Managed title.archhub'
    assert renamed['path'] == str(target) and target.exists() and not path.exists()
    assert owner.current_path() == str(target) and owner.recent()[0]['path'] == str(target)
    linked, document = session_files.linked_session({'session_file': str(path), 'skill': changed['id']})
    assert linked == str(target) and document['id'] == changed['id']


@pytest.mark.skipif(os.name != 'nt', reason='Windows read-only file attribute')
def test_readonly_external_open_preserves_file_and_save_reports_error(tmp_path):
    owner = SessionFiles()
    path = tmp_path / 'readonly-external.archhub'
    write_document(path, new_document('A different title'))
    before = path.read_bytes()
    path.chmod(stat.S_IREAD)
    try:
        opened = owner.dispatch({'action': 'open', 'path': str(path)})
        assert opened['path'] == str(path) and path.read_bytes() == before
        opened['document']['title'] = 'Cannot save this'
        for action in ('save', 'autosave'):
            with pytest.raises(PermissionError):
                owner.dispatch({'action': action, 'path': str(path), 'document': opened['document']})
            assert path.read_bytes() == before
        assert list(tmp_path.glob('*.archhub')) == [path]
    finally:
        path.chmod(stat.S_IREAD | stat.S_IWRITE)


def definition():
    items={row['id']:row for row in catalogue()}
    doc=new_document('File court')
    for index,item in enumerate([items['n_text'],items['data.convert'],items['w_watch']]):
        doc['nodes'].append({'id':str(index),'item':item['id'],'type':item['engine'],'title':item['title'],
                             'params':copy.deepcopy(item['params']),'position':{'x':80+index*300,'y':100}})
    doc['nodes'][0]['params']['value']='hello'
    doc['wires']=[{'id':'a','from':{'node':'0','socket':'value'},'to':{'node':'1','socket':'in'}},
                  {'id':'b','from':{'node':'1','socket':'out'},'to':{'node':'2','socket':'in'}}]
    return doc


def test_real_engines_and_second_profile(tmp_path):
    from nodelang.enforce import guard_effect
    doc=definition()
    result=run_document(doc,invoke=lambda n,f,p,v:guard_effect(n,f,p,v))
    assert result['succeeded'] and result['order']==['0','1','2']
    assert result['results']['2']['output']['out']=='hello'
    for node in doc['nodes']:
        node['result']=result['results'][node['id']]
    path=tmp_path/'test.archhub';write_document(path,doc)
    second=SessionFiles(tmp_path/'SECOND')
    reopened = second.dispatch({'action':'open','path':str(path)})['document']
    assert reopened['nodes'][1]['result']['output'] == {'out': 'hello'}
    assert reopened['nodes'][2]['result']['status'] == 'Done'
    for node in reopened['nodes']:
        node['result'] = doc['nodes'][int(node['id'])]['result']
    assert reopened == doc


def test_bad_file_preserves_previous_bytes(tmp_path):
    path=tmp_path/'test.archhub';doc=definition();write_document(path,doc);before=path.read_bytes()
    for bad in [{'children':{}},{'params':{'api_key':'secret'}},{'position':{'x':float('nan'),'y':0}},{'result':{'status':99}}]:
        changed=copy.deepcopy(doc);changed['nodes'][0].update(bad)
        with pytest.raises(ValueError):write_document(path,changed)
        assert path.read_bytes()==before


def test_atomic_save_retries_windows_read_handle_and_preserves_old_file(tmp_path, monkeypatch):
    from nodelang import session_files
    path = tmp_path / 'atomic.archhub'
    document = new_document('Before')
    write_document(path, document)
    before = path.read_bytes()
    replace = session_files.os.replace
    calls = []
    def busy_once(source, target):
        calls.append(target)
        assert path.read_bytes() == before
        if len(calls) == 1:
            error = PermissionError('reader holds the target')
            error.winerror = 5
            raise error
        return replace(source, target)
    monkeypatch.setattr(session_files.os, 'replace', busy_once)
    monkeypatch.setattr(session_files.time, 'sleep', lambda _: None)
    document['title'] = 'After'
    write_document(path, document)
    assert len(calls) == 2 and read_document(path)['title'] == 'After'
    saved = path.read_bytes()
    def denied(source, target):
        error = PermissionError('still busy')
        error.winerror = 32
        raise error
    monkeypatch.setattr(session_files.os, 'replace', denied)
    document['title'] = 'Never published'
    with pytest.raises(PermissionError, match='still busy'):
        write_document(path, document)
    assert path.read_bytes() == saved
    assert not list(tmp_path.glob('.*.tmp'))


def test_cycles_and_missing_sockets_refuse_before_effect():
    doc=definition();doc['wires'].append({'id':'cycle','from':{'node':'2','socket':'out'},'to':{'node':'0','socket':'value'}})
    with pytest.raises(ValueError,match='Cycle'):run_document(doc)
    doc=definition();doc['wires'][0]['from']['socket']='missing'
    with pytest.raises(ValueError,match='socket'):run_document(doc)


def _four_in_a_row():
    doc = definition()
    last = copy.deepcopy(doc['nodes'][2])
    last['id'], last['position'] = '3', {'x': 980, 'y': 100}
    doc['nodes'].append(last)
    doc['wires'].append({'id': 'c', 'from': {'node': '2', 'socket': 'out'}, 'to': {'node': '3', 'socket': 'in'}})
    return doc


def test_a_new_value_runs_every_later_step_again_and_an_unchanged_run_repeats_nothing():
    """The whole chain follows the first card, not only the card wired straight to it."""
    ran = []

    def invoke(engine, effect, params, feeds):
        ran.append(engine)
        return effect(params, feeds)
    doc = _four_in_a_row()
    first = run_document(doc, invoke=invoke)
    assert [first['results'][key]['output']['out'] for key in '123'] == ['hello'] * 3
    ran.clear()
    run_document(doc, invoke=invoke)
    assert ran == []
    doc['nodes'][0]['params']['value'] = 'world'          # as a file changed outside Studio: no step was marked
    second = run_document(doc, invoke=invoke)
    assert second['succeeded'] and ran
    assert [second['results'][key]['output']['out'] for key in '123'] == ['world'] * 3


def test_a_saved_skill_called_with_a_new_value_answers_with_that_value(tmp_path):
    from nodelang.session_files import run_skill
    doc = _four_in_a_row()
    doc['nodes'][0].update(type='param.value', item='param.value', params={'type': 'text', 'value': ''})
    path = tmp_path / 'skill.archhub'
    write_document(path, doc)
    for value in ('Tower A', 'Tower B'):
        run_skill({'session_file': str(path), 'skill': doc['id']}, feeds={'in:0': value}, stopped=None, depth=0,
                  invoke=lambda engine, effect, params, feeds: effect(params, feeds))
        assert [node['result']['output'].get('out') for node in read_document(path)['nodes'][1:]] == [value] * 3


def test_errors_and_rules_preserve_per_node_results():
    doc=definition();doc['nodes'][1]['params']['target_type']='number'
    from nodelang.enforce import guard_effect
    result=run_document(doc,invoke=lambda n,f,p,v:guard_effect(n,f,p,v))
    assert result['ok'] and not result['succeeded']
    assert result['results']['0']['status']=='Done'
    assert result['results']['1']['status']=='Error'
    assert result['results']['2']['status']=='Blocked'
    doc=definition();doc['wires'][0]['rule']='false'
    result=run_document(doc,invoke=lambda n,f,p,v:guard_effect(n,f,p,v))
    assert not result['succeeded']


def test_recovery_is_per_session(tmp_path):
    owner = SessionFiles(tmp_path)
    first, second = definition(), new_document('Second')
    saved = [owner.dispatch({'action': 'autosave', 'document': doc}) for doc in (first, second)]
    assert saved[0]['path'] != saved[1]['path']
    reopened = SessionFiles(tmp_path)
    assert reopened.dispatch({'action': 'initial'})['document'] == saved[1]['document']
    for original, receipt in zip((first, second), saved):
        on_disk = read_document(receipt['path'])
        assert on_disk == receipt['document']
        properties = dict(on_disk['properties'])
        assert properties.pop('revision') == receipt['revision'] == 1
        assert properties.pop('history')[-1]['revision'] == receipt['revision']
        assert {**on_disk, 'properties': properties} == original


def test_file_route_does_not_read_or_write_graph(tmp_path, monkeypatch):
    import json
    from urllib.request import Request, urlopen
    from urllib.error import HTTPError
    from nodelang.nograph_server import NoGraphServer
    monkeypatch.setenv('LOCALAPPDATA',str(tmp_path))
    server=NoGraphServer(tmp_path/'ArchHub')
    server.thread=__import__('threading').Thread(target=server.httpd.serve_forever,daemon=True)
    server.thread.start()
    try:
        def post(body,token=None,csrf=None):
            request=Request(server.public_url+'/api/session-files',data=json.dumps(body).encode(),headers={
                'Content-Type':'application/json','X-ArchHub-Session':server.browser_session_token if token is None else token,
                'X-ArchHub-CSRF':server.browser_csrf_token if csrf is None else csrf})
            try:
                with urlopen(request,timeout=15) as response:return response.status,json.load(response)
            except HTTPError as error:return error.code,json.load(error)
        assert post({'action':'catalogue'},token='unknown')[0]==403
        assert post({'action':'catalogue'},csrf='wrong')[0]==403
        assert post({'action':'catalogue'})[0]==200
        doc=definition();path=str(tmp_path/'test.archhub')
        assert post({'action':'save','path':path,'document':doc})[0]==200
        from pathlib import Path
        before = Path(path).read_bytes()
        from nodelang import canvas_documents, session_files
        with monkeypatch.context() as opening:
            opening.setattr(canvas_documents, 'solve', lambda *a, **k: pytest.fail('Opening solved a document'))
            opening.setattr(session_files, 'run_document',
                            lambda *a, **k: pytest.fail('Opening ran a document'))
            assert post({'action':'open','path':path})[1]['document']==doc
        assert Path(path).read_bytes()==before and read_document(path)==doc
        solved = post({'action':'solve','document':doc,'changed':[node['id'] for node in doc['nodes']]})[1]
        assert solved['results']['2']['output']['out']=='hello'
        assert post({'action':'run','document':doc})[1]['succeeded']
    finally:
        server.httpd.shutdown()
        server.httpd.server_close()
        server.thread.join(timeout=5)


def test_file_health_uses_http_and_real_workshop_database(tmp_path, monkeypatch):
    import sqlite3
    import threading
    from nodelang.nograph_server import NoGraphServer
    monkeypatch.setenv('LOCALAPPDATA',str(tmp_path))
    state=tmp_path/'ArchHub'
    server=NoGraphServer(state)
    server.thread=threading.Thread(target=server.httpd.serve_forever,daemon=True)
    server.thread.start()
    database=state/'workshop/messages.sqlite3'
    database.parent.mkdir()
    with sqlite3.connect(database) as connection:
        connection.execute('CREATE TABLE saved(value TEXT)')
        connection.execute("INSERT INTO saved VALUES ('untouched')")
    try:
        assert server.health_check()
        server.files['settings'].write({'sessionsFolder':str(tmp_path/'Documents/ArchHub')})
        assert server.health_check()
        # A settings file caught empty mid-write at boot (20261206-2232) clears on retry: the install confirms.
        held=server.files['settings'].path.read_text(encoding='utf-8')
        server.files['settings'].path.write_text('',encoding='utf-8')
        threading.Timer(0.3,lambda:server.files['settings'].path.write_text(held,encoding='utf-8')).start()
        assert server.health_check()
        server.files['settings'].path.write_text('é',encoding='utf-8')
        with pytest.raises(ValueError,match=r'settings/settings.json \(2 bytes\)'):
            server.health_check()
    finally:
        server.httpd.shutdown()
        server.httpd.server_close()
        server.thread.join(timeout=5)


def test_boot_health_budget_is_a_hard_total(tmp_path, monkeypatch):
    # A hanging /api/alive may not stretch boot confirmation past worker_join_ms (old code: one more full timeout).
    import socket
    import threading
    import time
    import urllib.request
    from nodelang.library_engines import LIBRARY_ITEM_ENGINES
    from nodelang.nograph_server import NoGraphServer
    monkeypatch.setenv('LOCALAPPDATA',str(tmp_path))
    monkeypatch.setitem(LIBRARY_ITEM_ENGINES['tool_workshop']['params'],'worker_join_ms',1000)
    timeouts=[]
    def hanging(url,timeout):
        timeouts.append(timeout)
        time.sleep(timeout)
        raise socket.timeout('timed out')
    monkeypatch.setattr(urllib.request,'urlopen',hanging)
    server=NoGraphServer(tmp_path/'ArchHub')
    server.thread=threading.Thread(target=server.httpd.serve_forever,daemon=True)
    server.thread.start()
    try:
        started=time.monotonic()
        with pytest.raises((socket.timeout,TimeoutError)):
            server.health_check()
        assert time.monotonic()-started<1.4
        assert timeouts and max(timeouts)<=1.0
    finally:
        server.httpd.shutdown()
        server.httpd.server_close()
        server.thread.join(timeout=5)


def test_stop_prevents_the_next_engine_effect():
    calls=[]
    def invoke(name,effect,params,feeds):
        calls.append(name)
        return effect(params,feeds)
    result=run_document(definition(),invoke=invoke,stopped=lambda:bool(calls))
    assert calls==['data.convert']
    assert result['results']['2']['status']=='Stopped'
    assert not result['succeeded']


def test_node_contract_pure_budget_loop_are_engine_owned():
    """C2: pure comes from the engine (a file cannot claim it), budget and loop are typed, catalogue carries defaults."""
    from nodelang.session_files import validate
    items = {row['id']: row for row in catalogue()}
    assert items['thing:model:default']['pure'] is False and items['thing:setting:temperature']['pure'] is True
    assert items['thing:setting:temperature']['ports']['source'] == [{'id': 'value', 'type': 'number'}]
    assert {'id': 'temperature', 'type': 'number'} in items['thing:model:default']['ports']['target']
    from nodelang.canvas_documents import BUDGET_DEFAULT, THING_ENGINES, node_contract
    assert all(set(node_contract(e)['loop']) == {'trigger', 'stop', 'evaluator', 'cap'} for e in ('library.loop', 'control.foreach'))
    assert node_contract('imported.unknown') == {'pure': False, 'budget': {'seconds': 60, 'calls': 1, 'cost_usd': 0.0}, 'loop': None}
    for row in items.values():
        if not row.get('engine'):
            continue
        expected = dict((THING_ENGINES.get(row['engine']) or {}).get('budget') or BUDGET_DEFAULT)
        assert row['budget'] == expected, row['id']
    doc = new_document('Contract')
    doc['nodes'].append({'id': 'm', 'type': 'thing.model', 'params': {}, 'position': {'x': 0, 'y': 0}, 'pure': True,
                         'budget': {'seconds': 30, 'calls': 2}})
    assert validate(doc)['nodes'][0]['pure'] is False
    for bad in ({'budget': {'seconds': -1}}, {'budget': {'tokens': 5}}, {'loop': {'trigger': 'Run', 'stop': '', 'evaluator': '', 'cap': 0}},
                {'loop': {'trigger': 'Run'}}):
        broken = copy.deepcopy(doc); broken['nodes'][0].update(bad)
        with pytest.raises(ValueError):
            validate(broken)


def _list_node(node_id, value, x):
    return {'id': node_id, 'type': 'param.value', 'item': 'param.value', 'title': 'List',
            'params': {'type': 'list', 'value': value}, 'position': {'x': x, 'y': 0}}


def test_wire_connection_parameters_round_trip_and_old_file(tmp_path):
    """A wire is the connection node: its parameters save in the .archhub file, and an old file still loads."""
    from nodelang.enforce import guard_effect
    from nodelang.session_files import wire_choice
    doc = definition()
    wire = doc['wires'][0]
    chosen = {'matching': 'Longest', 'order': 'Reverse', 'missing': 'Drop', 'units': 'From target', 'conversion': 'Text'}
    for name, value in chosen.items():
        wire[name] = value
    wire['route'] = 'Step'
    path = tmp_path / 'connection.archhub'
    write_document(path, doc)
    saved = read_document(path)['wires'][0]
    for name, value in chosen.items():
        assert saved[name] == value
    assert saved['route'] == 'Step'
    old_path = tmp_path / 'old.archhub'
    write_document(old_path, definition())
    opened = read_document(old_path)
    bare = opened['wires'][0]
    assert set(bare) == {'id', 'from', 'to'}
    for name, expected in (
        ('matching', 'By index'), ('order', 'Source order'), ('missing', 'Preserve'),
        ('units', 'From source'), ('conversion', 'None'),
    ):
        assert name not in bare and wire_choice(bare, name) == expected
    assert wire_choice(bare, 'route') == 'Bezier'
    ran = run_document(opened, invoke=lambda n, f, p, v: guard_effect(n, f, p, v))
    assert ran['succeeded'] and ran['results']['2']['output']['out'] == 'hello'
    refused = definition()
    refused['wires'][0]['matching'] = 'sideways'
    with pytest.raises(ValueError):
        write_document(tmp_path / 'bad.archhub', refused)
    carry = new_document('Carry')
    carry['nodes'] = [_list_node('0', [1, None, 3], 0),
                      {'id': '1', 'type': 'watch.preview', 'item': 'w_watch', 'title': 'Watch', 'params': {'as': 'list'}, 'position': {'x': 320, 'y': 0}}]
    carry['wires'] = [{'id': 'a', 'from': {'node': '0', 'socket': 'value'}, 'to': {'node': '1', 'socket': 'in'},
                       'order': 'Reverse', 'missing': 'Drop', 'conversion': 'Text'}]
    carried = run_document(carry)
    assert carried['succeeded'], carried
    assert carried['results']['1']['output']['out'] == ['3', '1']
    join = new_document('Match')
    join['nodes'] = [_list_node('0', [1, 2, 3], 0), _list_node('1', [4, 5], 40),
                     {'id': '2', 'type': 'shape.concat', 'item': 's_join', 'title': 'Join', 'params': {}, 'position': {'x': 320, 'y': 0}}]
    join['wires'] = [{'id': 'a', 'from': {'node': '0', 'socket': 'value'}, 'to': {'node': '2', 'socket': 'a'}, 'matching': 'Shortest'},
                      {'id': 'b', 'from': {'node': '1', 'socket': 'value'}, 'to': {'node': '2', 'socket': 'b'}, 'matching': 'Shortest'}]
    matched = run_document(join)
    assert matched['succeeded'], matched
    assert matched['results']['2']['output']['items_out'] == [1, 2, 4, 5]
    cross = new_document('Cross')
    cross['nodes'] = [_list_node('0', [1, 2], 0), _list_node('1', [3, 4], 40),
                      {'id': '2', 'type': 'shape.concat', 'item': 's_join', 'title': 'Join', 'params': {}, 'position': {'x': 320, 'y': 0}}]
    cross['wires'] = [{'id': 'a', 'from': {'node': '0', 'socket': 'value'}, 'to': {'node': '2', 'socket': 'a'}, 'matching': 'Cross'},
                       {'id': 'b', 'from': {'node': '1', 'socket': 'value'}, 'to': {'node': '2', 'socket': 'b'}, 'matching': 'Cross'}]
    crossed = run_document(cross)
    assert crossed['succeeded'], crossed
    assert crossed['results']['2']['output']['items_out'] == [1, 1, 2, 2, 3, 3, 4, 4]


def test_canvas_legacy_frame_opens_as_structural_group_without_rewriting_file(tmp_path):
    import json

    document = new_document('Legacy frame')
    parent = {'id': 'parent', 'children': ['legacy', 'member'], 'collapsed': False}
    frame = {'id': 'legacy', 'title': 'Frame', 'parent': 'parent', 'frameMembers': ['member']}
    member = {'id': 'member', 'parent': 'parent'}
    document['nodes'] = [
        {'type': 'note', 'params': {}, 'position': {'x': 0, 'y': 0}, **node}
        for node in (parent, frame, member)
    ]
    document['groups'] = [{'id': 'parent', 'nodes': ['legacy', 'member']}]
    file = tmp_path / 'legacy.archhub'
    original = json.dumps(document).encode('utf-8')
    file.write_bytes(original)

    loaded = read_document(file)
    nodes = {node['id']: node for node in loaded['nodes']}
    assert nodes['legacy']['title'] == 'Group'
    assert nodes['legacy']['children'] == ['member'] and nodes['legacy']['collapsed'] is False
    assert 'frameMembers' not in nodes['legacy']
    assert nodes['member']['parent'] == 'legacy' and nodes['parent']['children'] == ['legacy']
    assert loaded['groups'] == [{'id': 'parent', 'nodes': ['legacy']}, {'id': 'legacy', 'nodes': ['member']}]
    assert file.read_bytes() == original
    write_document(file, loaded)
    assert read_document(file) == loaded


def test_overlapping_legacy_frames_keep_original_memberships_on_read(tmp_path):
    import json

    document = new_document('Overlapping legacy frames')
    document['nodes'] = [
        {'type': 'note', 'params': {}, 'position': {'x': 0, 'y': 0}, **node}
        for node in (
            {'id': 'first', 'frameMembers': ['shared', 'unique']},
            {'id': 'second', 'frameMembers': ['shared']},
            {'id': 'shared'}, {'id': 'unique'}
        )
    ]
    file = tmp_path / 'overlap.archhub'
    original = json.dumps(document).encode('utf-8')
    file.write_bytes(original)
    assert read_document(file) == document
    assert file.read_bytes() == original


def test_nested_legacy_frames_convert_from_the_inside_out(tmp_path):
    import json

    document = new_document('Nested legacy frames')
    document['nodes'] = [
        {'type': 'note', 'params': {}, 'position': {'x': 0, 'y': 0}, **node}
        for node in (
            {'id': 'outer', 'frameMembers': ['inner']},
            {'id': 'inner', 'frameMembers': ['member']},
            {'id': 'member'}
        )
    ]
    file = tmp_path / 'nested-legacy.archhub'
    file.write_text(json.dumps(document), encoding='utf-8')

    projected = read_document(file)
    nodes = {node['id']: node for node in projected['nodes']}
    assert nodes['outer']['children'] == ['inner']
    assert nodes['inner']['children'] == ['member'] and nodes['inner']['parent'] == 'outer'
    assert nodes['member']['parent'] == 'inner'
    assert {group['id']: group['nodes'] for group in projected['groups']} == {
        'outer': ['inner'], 'inner': ['member']
    }


def test_saved_group_boundary_aliases_solve_and_run_without_rewriting_wire(tmp_path):
    document = definition()
    document['nodes'].pop()
    document['wires'].pop()
    def group(identity, children, parent=None):
        node = {'id': identity, 'type': 'note', 'title': identity, 'params': {},
                'position': {'x': 0, 'y': 0}, 'children': children, 'collapsed': True}
        if parent:
            node['parent'] = parent
        document['nodes'].append(node)
        document['groups'].append({'id': identity, 'nodes': children})

    document['nodes'][0]['parent'] = 'inner'
    document['nodes'][1]['parent'] = 'receiver'
    group('outer', ['inner'])
    group('inner', ['0'], parent='outer')
    group('receiver', ['1'])
    document['wires'][0].update(
        {'from': {'node': 'inner', 'socket': 'out:0:value'},
         'to': {'node': 'receiver', 'socket': 'in:1:in'}, 'route': 'Step'}
    )
    path = tmp_path / 'saved-boundary.archhub'
    write_document(path, document)
    original = path.read_bytes()
    loaded = read_document(path)
    loaded['nodes'][0]['params']['value'] = 'changed'
    before = copy.deepcopy(loaded['wires'])

    def only_convert(engine, source, params, feeds):
        assert engine == 'data.convert'
        return source(params, feeds)

    owner = SessionFiles(tmp_path / 'sessions')
    solved = owner.dispatch({'action': 'solve', 'document': loaded, 'changed': ['0']}, invoke=only_convert)
    assert solved['results']['1']['output']['out'] == 'changed'
    assert loaded['wires'] == before and path.read_bytes() == original
    ran = run_document(loaded, roots=['1'], invoke=only_convert)
    assert ran['results']['1']['output']['out'] == 'changed'
    assert loaded['wires'] == before and path.read_bytes() == original

    invalid = copy.deepcopy(loaded)
    invalid['wires'][0]['from']['socket'] = 'out:1:out'
    with pytest.raises(ValueError, match='Unknown or ambiguous group socket'):
        run_document(invalid, roots=['1'], invoke=only_convert)

    duplicate = copy.deepcopy(loaded)
    duplicate['wires'].append({'id': 'same-destination', 'from': {'node': '0', 'socket': 'value'},
                               'to': {'node': '1', 'socket': 'in'}})
    with pytest.raises(ValueError, match='An input socket accepts one wire'):
        run_document(duplicate, roots=['1'], invoke=only_convert)


def test_checkpoints_keep_the_newest_twenty_and_archive_older_ones_beside_the_file(tmp_path, monkeypatch):
    """Checkpoints used to accumulate inside the document until it passed 8 MiB and could no longer be saved."""
    from nodelang import session_files
    monkeypatch.setenv('ARCHHUB_TEST_STATE_DIR', str(tmp_path / 'state'))
    path = tmp_path / 'long.archhub'
    document = new_document('Long session')
    document['nodes'].append({'id': 'note', 'item': 'param.value', 'type': 'param.value', 'title': 'v0',
                              'params': {'type': 'text', 'value': 'x' * 1000}, 'position': {'x': 0, 'y': 0}})
    write_document(path, document)
    ids = [session_files.checkpoint(path, 'Checkpoint %d' % index)['id'] for index in range(25)]
    kept = read_document(path)['properties']['checkpoints']
    assert [row['id'] for row in kept] == ids[-20:]
    archived = session_files.archived_checkpoints(path)
    assert [row['id'] for row in archived] == ids[:5]          # nothing lost: the oldest five are beside the file
    assert archived[0]['document']['id'] == document['id']
    restored = session_files.restore_checkpoint(path, ids[0])   # an archived one still restores
    assert restored['id'] == document['id']
    assert [row['id'] for row in session_files.archived_checkpoints(path)] == ids[:5]   # no duplicates on rewrite


def test_session_summaries_survive_a_restart_and_notice_every_change(tmp_path, monkeypatch):
    import os
    from nodelang import session_files as files
    folder = tmp_path / 'sessions'
    folder.mkdir()
    old = 1_700_000_000_000_000_000
    paths = []
    for number in range(600):  # more than the 512 the summaries were once capped at
        document = new_document('Work %d' % number)
        path = folder / ('work-%03d.archhub' % number)
        path.write_text(json.dumps(document), encoding='utf-8')
        os.utime(path, ns=(old, old))
        paths.append(path)

    def restart():
        files._SESSION_FIELDS_CACHE.clear()
        files._DOCUMENTS.clear()
        files._SUMMARIES.update(loaded=None, dirty=False)

    read = []
    real = files.read_document
    monkeypatch.setattr(files, 'read_document', lambda path, **kw: (read.append(files.Path(path).name), real(path, **kw))[1])

    def listed():
        read.clear()
        return {row['path']: row['title'] for group in files.list_sessions(folder)['groups'] for row in group['sessions']}

    restart()
    first = listed()
    assert len(first) == 600 and len(read) == 600
    assert listed() == first and not read
    restart()
    assert listed() == first and not read  # from the disposable file, nothing reopened

    changed = new_document('Renamed work')
    paths[1].write_text(json.dumps(changed), encoding='utf-8')
    os.utime(paths[1], ns=(old + 10**9, old + 10**9))
    paths[2].unlink()
    paths[3].write_text('{damaged', encoding='utf-8')
    os.utime(paths[3], ns=(old, old))
    restart()
    after = listed()
    assert after[str(paths[1])] == 'Renamed work' and str(paths[2]) not in after and str(paths[3]) not in after
    assert sorted(read) == ['work-001.archhub', 'work-003.archhub']

    files._summaries_file().write_text('not json', encoding='utf-8')
    restart()
    assert listed() == after and len(read) == 599


    # An id lookup is usually the first reader after a restart: it starts from the file too and opens no session.
    monkeypatch.setattr(files, 'sessions_directory', lambda **_: folder)
    listed()
    restart()
    read.clear()
    assert files._find_skill_path('no-such-skill', folder).name == 'missing.archhub'
    assert read == ['work-003.archhub']  # only the damaged file is tried again
    read.clear()
    assert files._find_skill_path(changed['id'], folder) == paths[1] and not read
    # A linked file renamed away is found by its id, and only that one session is opened.
    found, document = files.linked_session({'session_file': str(folder / 'old-name.archhub'), 'skill': changed['id']})
    assert found == str(paths[1]) and document['id'] == changed['id']
    assert read == ['old-name.archhub', 'work-003.archhub', 'work-001.archhub']


def _wired_run(value, wire, **options):
    from nodelang.session_files import validate
    document = {**new_document('Wire settings'), 'id': 'wire-settings-test'}
    document['nodes'] = [_list_node('a', value, 0),
                         {'id': 'b', 'type': 'watch.preview', 'item': 'w_watch', 'title': 'Watch', 'params': {'as': 'list'}, 'position': {'x': 320, 'y': 0}}]
    document['wires'] = [{'id': 'w', 'from': {'node': 'a', 'socket': 'value'}, 'to': {'node': 'b', 'socket': 'in'}, **wire}]
    validate(document)
    return run_document(document, **options)['results']['b']


@pytest.mark.parametrize('value, wire, delivered', [
    ([1, [2, [3]]], {}, [1, [2, [3]]]),
    ([1, [2, [3]]], {'tree': 'Flatten'}, [1, 2, 3]),
    ([1, 2], {'tree': 'Graft'}, [[1], [2]]),
    ([1, '2', 3.5], {'operation': 'Sum'}, 6.5),
    (['a', 2, None], {'operation': 'Join as text'}, 'a, 2, '),
    ([7, 8], {'operation': 'First item'}, 7),
    ([[1, 2], [3]], {'tree': 'Flatten', 'operation': 'Sum'}, 6),
    ([1, 5, 9], {'rule': '> 4', 'onBlock': 'Skip item'}, [5, 9]),
])
def test_each_wire_setting_changes_what_the_next_step_receives(value, wire, delivered):
    result = _wired_run(value, wire)
    assert (result['status'], result['output'].get('out')) == ('Done', delivered), result


def test_a_rule_that_does_not_pass_follows_the_on_block_choice():
    from nodelang import session_files
    session_files._WIRE_LAST.clear()
    assert _wired_run([1], {'operation': 'First item', 'rule': '> 4'})['status'] == 'Error'
    assert _wired_run([1], {'operation': 'First item', 'rule': '> 4', 'onBlock': 'Skip item'})['status'] == 'Skipped'
    last = {'operation': 'First item', 'rule': '> 4', 'onBlock': 'Use last value'}
    never = _wired_run([1], last)
    assert never['status'] == 'Error' and 'no earlier value' in never['error']
    assert _wired_run([6], last)['output']['out'] == 6
    held = _wired_run([1], last)
    assert (held['status'], held['output']['out']) == ('Done', 6)


def test_throttle_spaces_deliveries_on_run_and_never_slows_editing(monkeypatch):
    from nodelang import session_files
    waits = []
    real = session_files._hold_throttle
    monkeypatch.setattr(session_files, '_hold_throttle', lambda wires, *rest: (waits.extend(wires), real(wires, *rest)))
    session_files._WIRE_SENT.clear()
    _wired_run([1], {'throttle': 400})
    sent = session_files._WIRE_SENT['wire-settings-test', 'w']
    _wired_run([1], {'throttle': 400}, pure_only=True)
    assert len(waits) == 1 and session_files._WIRE_SENT['wire-settings-test', 'w'] == sent
    _wired_run([1], {'throttle': 400})
    assert session_files._WIRE_SENT['wire-settings-test', 'w'] - sent >= .4
    for bad in (-1, 2001, '50', True):
        with pytest.raises(ValueError, match='throttle'):
            _wired_run([1], {'throttle': bad})


def test_a_large_workshop_store_never_makes_a_good_start_read_as_broken(tmp_path, monkeypatch, capsys):
    # His store passed 360 MB: the whole check no longer fitted in the start's own time, and every start failed it.
    import sqlite3
    import threading
    from nodelang.library_engines import LIBRARY_ITEM_ENGINES
    from nodelang.nograph_server import NoGraphServer
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    limits = LIBRARY_ITEM_ENGINES['tool_workshop']['params']
    server = NoGraphServer(tmp_path / 'ArchHub')
    server.thread = threading.Thread(target=server.httpd.serve_forever, daemon=True)
    server.thread.start()
    database = tmp_path / 'ArchHub/workshop/messages.sqlite3'
    database.parent.mkdir()
    with sqlite3.connect(database) as connection:
        connection.execute('CREATE TABLE saved(value TEXT)')
        connection.executemany('INSERT INTO saved VALUES (?)', [('x' * 3000,)] * 4000)
        connection.execute('CREATE INDEX by_value ON saved(value)')
    connection.close()
    try:
        assert server.health_check() and 'start check' not in capsys.readouterr().out   # read to its end
        monkeypatch.setitem(limits, 'worker_join_ms', 1000)
        real, asked = sqlite3.connect, []

        class Slow(sqlite3.Connection):   # a store too large for the time there is
            def __init__(self, *args, **options):
                super().__init__(*args, **options)
                self.set_progress_handler(lambda: time.sleep(0.005), 100)
                self.set_trace_callback(asked.append)
        monkeypatch.setattr(sqlite3, 'connect', lambda *a, **k: real(*a, factory=Slow, **k))
        assert server.health_check()   # it was stopped, and the store still answered
        assert 'SELECT count(*) FROM sqlite_master' in asked
        assert 'not to its end' in capsys.readouterr().out   # and the log says it was no full check
        monkeypatch.setattr(sqlite3, 'connect', real)
        with open(database, 'r+b') as file:   # real damage still refuses
            file.seek(4096)
            file.write(b'\xff' * 4096)
        with pytest.raises((sqlite3.DatabaseError, RuntimeError)):
            server.health_check()
    finally:
        server.httpd.shutdown()
        server.httpd.server_close()
        server.thread.join(timeout=5)
