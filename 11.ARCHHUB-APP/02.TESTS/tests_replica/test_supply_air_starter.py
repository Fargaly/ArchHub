"""Supply air check: the built-in workflow file, its three nodes, its pure check, and its held write. No live Revit."""
import copy
import json

import pytest

from nodelang import canvas_documents, session_files, starters

# Revit internal areas are square feet: 20 m2 office, 30 m2 meeting room.
ROOMS = [{'id': 11, 'name': 'Office 101', 'number': '101', 'area': 20 / 0.09290304, 'link': 'Architecture.rvt'},
         {'id': 12, 'name': 'Meeting Room 102', 'number': '102', 'area': 30 / 0.09290304, 'link': 'Architecture.rvt'}]
SPACES = [{'id': 21, 'name': 'Office 101'}, {'id': 22, 'name': 'Meeting Room 102'}]
FLOWS = [{'id': 21, 'name': 'Office 101', 'parameter': 'Actual Supply Airflow', 'value': '120.0 L/s'},
         {'id': 22, 'name': 'Meeting Room 102', 'parameter': 'Actual Supply Airflow', 'value': '180 L/s'}]


def _sample_hosts(called):
    """Stand-in for the Revit broker and Speckle: sample rows, and a record of every effect asked for."""
    def invoke(engine, effect, params, feeds):
        called.append(engine)
        if engine in ('trigger.host', 'speckle.read'):
            return effect(params, feeds)  # the trigger emits its fire; an unset Speckle project reads no rows
        if engine == 'revit.read':
            assert params['operation'] == 'revit.list_rooms' and params['include_links'] is True
            return {'out': ROOMS}, 'rooms'
        if engine == 'revit.elements_of_category':
            return {'elements': SPACES, 'out': SPACES}, 'spaces'
        if engine == 'revit.get_parameter':
            return {'values': FLOWS, 'out': FLOWS}, 'flows'
        raise AssertionError('no outside effect may run in this proof: ' + engine)
    return invoke


# ------------------------------------------------------------------ purity --

def test_pure_script_may_walk_a_table_but_reaches_nothing_else():
    from nodelang.host_exec import script_is_pure
    assert script_is_pure("def run(a):\n    return {'r': [x.get('v') for x in a if x.get('v')]}")
    assert script_is_pure("def run(a):\n    return {'r': dict([(k.strip().lower(), 1) for k in a.split(',')])}")
    for code in ("def run(a):\n    return {'r': a.__class__}",
                 "def run(a):\n    return {'r': ''.join(a)}",
                 "def run(a):\n    return {'r': [open(x) for x in a]}",
                 "def run(a):\n    return {'r': a.get.__self__}"):
        assert not script_is_pure(code), code


@pytest.mark.parametrize('code', [
    # The reported escape: a comprehension target rebinds an allowed call name to open().
    "def run(): return {'out':[str('victim','w') for str in [open]]}",
    "def run(): return {'out':[[int('victim','w') for int in [x]] for x in [open]]}",          # nested
    "def run(): return {'out':list(str('victim','w') for str in [open])}",                     # generator
    "def run(): return {'out':{k: str('victim','w') for k, str in [(1, open)]}}",              # dict comp
    "def run(): return {'out':[(str := open), str('victim','w')]}",                            # walrus
    "def run():\n    str = open\n    return {'out': str('victim','w')}",                       # assignment
    "def run(str): return {'out': str('victim','w')}",                                         # argument
    "def run(): return {'out':[f.get('victim') for f in [open]]}",                             # builtin as data
    "def run(): return {'out':sorted(['victim'], key=open)}",                                  # builtin as key
])
def test_no_name_can_be_rebound_to_a_builtin_or_carry_one(code, tmp_path):
    from nodelang.host_exec import script_is_pure
    assert not script_is_pure(code)


def test_the_starter_scripts_stay_pure():
    from nodelang.host_exec import script_is_pure
    assert script_is_pure(starters.SUPPLY_AIR_CHECK) and script_is_pure(starters.SUPPLY_AIR_PROPOSAL)


# ------------------------------------------------- linked-model rooms node --

def test_rooms_read_takes_an_include_links_parameter_and_reads_links_read_only(monkeypatch):
    from nodelang import clean_revit_adapter as adapter, pipeline_engines
    plain = adapter._script_for('revit.list_rooms', {})
    linked = adapter._script_for('revit.list_rooms', {'include_links': True})
    assert plain == adapter._READS['revit.list_rooms'] and 'RevitLinkInstance' not in plain
    assert 'RevitLinkInstance' in linked and 'GetLinkDocument()' in linked and '{"link", pair.Key}' in linked
    assert not any(word in linked for word in ('Transaction', '.Set(', 'Delete(', 'Create('))
    item = next(row for row in session_files.catalogue() if row['id'] == 'revit_list_rooms')
    assert item['engine'] == 'revit.read' and item['params']['include_links'] is False
    asked = []
    monkeypatch.setattr(adapter, 'live_sessions', lambda: [{'port': 48884, 'pid': 7, 'revit_version': '2027'}])
    monkeypatch.setattr(adapter, 'invoke', lambda op, args: asked.append((op, args)) or {'result': ROOMS})
    produced, _display = pipeline_engines.revit_read({'operation': 'revit.list_rooms', 'include_links': True, 'session': ''}, {})
    assert produced['out'] == ROOMS and asked == [('revit.list_rooms', {'include_links': True, 'instance': ''})]


# ----------------------------------------------------- Speckle receive node --

class _Answer:
    def __init__(self, body):
        self.body = json.dumps(body).encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self.body


def test_speckle_receive_reads_the_newest_commit_back_into_rows():
    from nodelang.library_engines import speckle_receive, LIBRARY_ITEM_ENGINES
    seen = []

    def opener(request, timeout):
        seen.append((request.get_method(), request.full_url, request.headers, request.data))
        if request.full_url.endswith('/graphql'):
            return _Answer({'data': {'stream': {'branch': {'commits': {'items': [{'id': 'c0ffee12', 'referencedObject': 'obj1'}]}}}}})
        return _Answer({'id': 'obj1', 'speckle_type': 'Objects.BuiltElements.ArchHub.RowSet@1.0.0', 'rows': ROOMS})

    produced, display = speckle_receive({'project': 'p1', 'branch': 'supply-air/rooms'}, {}, opener=opener,
                                        environ={}, secrets_loader=lambda name: 'tok' if name == 'speckle' else '')
    assert produced['out'] == ROOMS and produced['commit_id'] == 'c0ffee12' and '2 row(s)' in display
    assert [m for m, *_ in seen] == ['POST', 'GET']
    assert seen[1][1] == 'https://app.speckle.systems/objects/p1/obj1/single'
    assert json.loads(seen[0][3])['variables'] == {'s': 'p1', 'b': 'supply-air/rooms'}
    assert all('tok' not in url for _m, url, *_ in seen)  # the token rides only in the header
    assert canvas_documents.is_pure('speckle.read', {})  # a read: it re-solves and never waits for Run
    assert LIBRARY_ITEM_ENGINES['h_speckle_receive']['engine'] == 'speckle.read'


def test_speckle_receive_refuses_without_project_token_or_https():
    from nodelang.library_engines import speckle_receive

    def opener(*a, **k):
        raise AssertionError('no network without a project, a token and https')
    assert speckle_receive({}, {}, opener=opener)[0]['out'] == []
    assert 'no Speckle token' in speckle_receive({'project': 'p'}, {}, opener=opener, environ={},
                                                 secrets_loader=lambda n: '')[1]
    assert 'only sent to' in speckle_receive({'project': 'p', 'server': 'http://10.0.0.1'}, {}, opener=opener,
                                             environ={'SPECKLE_TOKEN': 't'})[1]


@pytest.mark.parametrize('server', ['https://evil.example', 'https://app.speckle.systems.evil.example',
                                    'https://app.speckle.systems:8443', 'http://app.speckle.systems'])
def test_the_stored_speckle_token_goes_to_no_other_host(server):
    from nodelang.library_engines import speckle_receive, push_speckle

    def opener(*a, **k):
        raise AssertionError('the token must not leave for ' + server)
    loader = lambda name: 'tok'  # noqa: E731
    assert 'only sent to' in speckle_receive({'project': 'p', 'server': server}, {}, opener=opener,
                                             environ={}, secrets_loader=loader)[1]
    assert 'only sent to' in push_speckle({'project': 'p', 'server': server}, {'in': [{'a': 1}]}, opener=opener,
                                          environ={}, secrets_loader=loader)[1]


def test_a_redirect_never_carries_the_token_to_another_host():
    import threading
    from urllib import error as url_error, request as url_request
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from nodelang.library_engines import _speckle_send
    reached = []

    class Other(BaseHTTPRequestHandler):
        def do_GET(self):
            reached.append(self.headers.get('Authorization'))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{}')

        def log_message(self, *a):
            pass

    other = HTTPServer(('127.0.0.1', 0), Other)

    class Hop(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header('Location', 'http://127.0.0.1:%d/steal' % other.server_port)
            self.end_headers()

        def log_message(self, *a):
            pass

    hop = HTTPServer(('127.0.0.1', 0), Hop)
    for server in (other, hop):
        threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        request = url_request.Request('http://127.0.0.1:%d/objects' % hop.server_port,
                                      headers={'Authorization': 'Bearer tok'})
        with pytest.raises(url_error.HTTPError):
            _speckle_send(request)
        assert reached == []  # the redirect was never followed, so no hop saw the token
    finally:
        for server in (other, hop):
            server.shutdown()
            server.server_close()


# --------------------------------------------- host publish event trigger --

def test_host_trigger_fires_on_a_new_save_or_sync_and_never_on_the_baseline():
    from nodelang.canvas_triggers import host_event_feed
    sessions = [{'port': 48884, 'pid': 7, 'revit_version': '2027'}, {'port': 48885, 'service': 'acad-mcp'}]
    feed = {'seq': 3, 'events': [{'seq': 3, 'event': 'revit.document_saved'}]}
    calls = []

    def call(port, route, body, timeout):
        calls.append((port, route, body))
        return {'status': 'ok', **feed}
    state, fired = host_event_feed({'event': 'revit.published'}, None, sessions=sessions, call=call)
    assert (state, fired) == ({'7': 3}, False)  # first contact is the baseline
    assert calls == [(48884, '/events', {'since': 0})]
    feed = {'seq': 4, 'events': [{'seq': 4, 'event': 'revit.document_synchronized'}]}
    state, fired = host_event_feed({'event': 'revit.published'}, state, sessions=sessions, call=call)
    assert (state, fired) == ({'7': 4}, True) and calls[-1][2] == {'since': 3}
    feed = {'seq': 5, 'events': [{'seq': 5, 'event': 'revit.document_synchronized'}]}
    assert host_event_feed({'event': 'revit.document_saved'}, state, sessions=sessions, call=call) == ({'7': 5}, False)


def test_host_trigger_arms_through_the_trigger_service_and_copies_disarm(tmp_path, monkeypatch):
    from nodelang import canvas_triggers
    document = starters.document('starter:supply-air')
    trigger = next(n for n in document['nodes'] if n['type'] == 'trigger.host')
    trigger['params']['armed'] = True
    path = tmp_path / 'supply-air.archhub'
    session_files.write_document(path, document)
    armed = []
    service = canvas_triggers.TriggerService.__new__(canvas_triggers.TriggerService)
    import threading
    service.lock, service.stopped = threading.RLock(), threading.Event()
    service.refresh_revision, service.startup_refresh, service.paused = 0, False, False
    service.timers, service.generations, service.file_snapshots, service.armed = {}, {}, {}, []
    service.workflows = lambda: [str(path)]
    service._arm = lambda key, kind, params, state: armed.append(kind) or service.timers.update({key: object()})
    service.refresh()
    assert armed == ['trigger.host']
    copied = session_files.dormant_copy(document)
    assert next(n for n in copied['nodes'] if n['type'] == 'trigger.host')['params']['armed'] is False


# ---------------------------------------------------------- the workflow --

def test_supply_air_workflow_round_trips_and_opening_never_runs(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr(session_files, 'run_document', lambda *a, **k: called.append('run'))
    document = session_files.dormant_copy(starters.document('starter:supply-air'))
    assert document['title'] == 'Supply air check'
    path = tmp_path / 'supply-air.archhub'
    session_files.write_document(path, document)
    opened = session_files.read_document(path)
    assert opened == document
    assert called == [] and not any('result' in node for node in opened['nodes'])
    trigger = next(n for n in opened['nodes'] if n['type'] == 'trigger.host')
    assert trigger['params']['armed'] is False and trigger['params']['ask_before_running'] is True
    assert trigger['params']['event'] == 'revit.published'
    types = [n['type'] for n in opened['nodes']]
    assert 'speckle.read' in types and 'library.push_speckle' not in types and 'trigger.file' not in types
    card = next(row for row in starters.listing([]) if row['id'] == 'starter:supply-air')
    assert card['needs'] == ['Revit'] and card['children'][-1]['title'] == 'Write corrected supply air'


def test_pure_check_flags_the_known_shortfall_and_proposes_a_value():
    document = starters.document('starter:supply-air')
    nodes = {n['title']: n for n in document['nodes']}
    check, proposal = nodes['Check: flag shortfalls'], nodes['Propose corrected values']
    assert canvas_documents.is_pure(check['type'], check['params'])
    assert canvas_documents.is_pure(proposal['type'], proposal['params'])
    called = []
    ran = session_files.run_document(document, invoke=_sample_hosts(called), roots=[proposal['id']])
    report = ran['results'][check['id']]['output']['report']
    # Office: 20 m2 x 5.0 = 100 L/s needed, 120 delivered. Meeting room: 30 m2 x 7.5 = 225 needed, 180 delivered.
    assert [(r['room'], r['status']) for r in report] == [('Office 101', 'OK'), ('Meeting Room 102', 'Short')]
    produced = ran['results'][proposal['id']]['output']
    assert produced['proposals'] == [{'room': 'Meeting Room 102', 'space_id': 22, 'actual': 180.0,
                                      'required': 225.0, 'proposed': 225}]
    assert produced['spaces'] == [[{'id': 22}]] and produced['values'] == ['225']
    assert 'speckle.read' in called and 'revit.set_parameter_by_name' not in called


def test_rooms_from_speckle_and_links_merge_by_name():
    from nodelang.host_exec import _python  # the same timed interpreter Script nodes use
    shared = [dict(ROOMS[1], id=99, link='')]
    result, _log = _python(starters.SUPPLY_AIR_CHECK + '\nresult = run(**_archhub_inputs)', {'_archhub_inputs': {
        'rooms': ROOMS[:1], 'shared_rooms': shared, 'airflow': FLOWS,
        'requirements': [{'room_type': 'office', 'litres_per_second_per_m2': 5}, {'room_type': 'meeting room', 'litres_per_second_per_m2': 7.5}]}}, 30)
    assert [r['room'] for r in result['report']] == ['Office 101', 'Meeting Room 102']


def test_write_back_is_an_effect_held_at_the_approve_card(monkeypatch):
    from nodelang import agent_work
    asked = []
    monkeypatch.setattr(agent_work, 'request_approval', lambda node, *a, **k: asked.append(node['title']) or {'id': 'approve-supply-air'})
    document = starters.document('starter:supply-air')
    write = next(n for n in document['nodes'] if n['type'] == 'revit.set_parameter_by_name')
    gate = next(n for n in document['nodes'] if n['type'] == 'approval.gate')
    assert canvas_documents.is_pure(write['type'], write['params']) is False
    assert {'from': {'node': gate['id'], 'socket': 'grant'}, 'to': {'node': write['id'], 'socket': 'grant'}} in [
        {k: w[k] for k in ('from', 'to')} for w in document['wires']]
    called = []
    ran = session_files.run_document(document, invoke=_sample_hosts(called), roots=[write['id']])
    assert ran['approvalId'] == 'approve-supply-air'
    assert asked == ['Review before writing to the model']
    assert ran['results'][write['id']]['status'] == 'Waiting'
    assert 'revit.set_parameter_by_name' not in called


# ------------------------------------- approve -> write; no approve -> no write --

@pytest.fixture
def project(tmp_path, monkeypatch):
    import socket
    from nodelang import clean_revit_adapter as adapter

    def no_network(*args, **kwargs):
        pytest.fail('This disposable court must not connect to a real host.')
    monkeypatch.setattr(socket.socket, 'connect', no_network)
    monkeypatch.setattr(adapter, '_call', no_network)
    for key in ('USERPROFILE', 'HOME', 'LOCALAPPDATA', 'APPDATA'):
        folder = tmp_path / key
        folder.mkdir()
        monkeypatch.setenv(key, str(folder))
    state = tmp_path / 'state'
    monkeypatch.setenv('ARCHHUB_TEST_STATE_DIR', str(state))
    monkeypatch.setenv('WORKSHOP_STATE_DIR', str(tmp_path / 'workshop'))
    root = tmp_path / 'court-project'
    root.mkdir()
    from nodelang.nograph_server import JsonFile
    JsonFile(state / 'settings/workspaces.json', {'roots': []}).write(
        {'roots': [{'root_id': 'court', 'path': str(root), 'privacy': 'private', 'name': 'Court'}]})
    return root


def _write_document(root):
    items = {row['id']: row for row in session_files.catalogue()}
    document = session_files.new_document('Supply air write')
    document['nodes'] = [
        {'id': 'spaces', 'item': 'n_list', 'type': 'data.list', 'params': {'value': '[{"id": 22}]'}, 'position': {'x': 0, 'y': 0}},
        {'id': 'write', 'item': 'b_set_parameter', 'type': items['b_set_parameter']['engine'],
         'params': {**copy.deepcopy(items['b_set_parameter']['params']), 'parameter': 'Specified Supply Airflow', 'value': '225'},
         'position': {'x': 260, 'y': 0}}]
    document['wires'] = [{'id': 'w1', 'from': {'node': 'spaces', 'socket': 'value'}, 'to': {'node': 'write', 'socket': 'elements'}}]
    path = root / 'write.archhub'
    session_files.write_document(path, document)
    return path


MODEL_A = {'port': 48884, 'pid': 7, 'document': 'Mechanical A', 'path': 'C:/court/A.rvt', 'project_id': 'model-a'}
MODEL_B = {'port': 48884, 'pid': 7, 'document': 'Mechanical B', 'path': 'C:/court/B.rvt', 'project_id': 'model-b'}
ACTIVE = {}


def _fixture_broker(monkeypatch):
    from nodelang import nodeslib_v2_engines as nodes, clean_revit_adapter as adapter
    calls = []
    ACTIVE['model'] = MODEL_A
    monkeypatch.setattr(adapter, 'sheet_target', lambda instance=None: dict(ACTIVE['model']))

    def broker(operation, arguments):
        calls.append((operation, {k: arguments[k] for k in ('elements', 'name', 'value', 'model_target')}, arguments['grant']))
        return {'ok': True, 'receipt': {'operation': operation}, 'result': [{'id': 22, 'changed': True}]}
    monkeypatch.setattr(nodes, '_REVIT_BROKER', broker)
    return calls


def test_approve_on_model_a_then_switch_to_b_refuses_the_write(project, monkeypatch):
    from founder_decision import ask_apply
    from nodelang.hook_decision import ask_reviews
    calls = _fixture_broker(monkeypatch)
    path = _write_document(project)
    owner = session_files.SessionFiles(project / 'sessions')
    waiting = owner.dispatch({'action': 'run', 'path': str(path), 'document': session_files.read_document(path)})
    card = next(row for row in ask_reviews() if row['id'] == waiting['approvalId'])
    assert 'C:/court/A.rvt' in card['text']
    ACTIVE['model'] = MODEL_B  # the user switches Revit to another model after review
    ask_apply(card['id'], card['input_digest'], 'approve')
    result = next(n for n in session_files.read_document(path)['nodes'] if n['id'] == 'write')['result']
    assert result['status'] == 'Error' and 'target model changed after approval' in result['error'], result
    assert calls == []


def test_the_adapter_writes_only_into_the_reviewed_active_model(monkeypatch):
    from nodelang import clean_revit_adapter as adapter
    monkeypatch.setattr(adapter, '_require_write_grant', lambda op, args: {'digest': 'reviewed'})
    monkeypatch.setattr(adapter, 'live_sessions', lambda: [{'port': 48884, 'pid': 7, 'revit_version': '2027'}])
    sent = []
    monkeypatch.setattr(adapter, '_execute', lambda session, script, transaction, **k: sent.append(script) or {'status': 'ok', 'result': []})
    request = {'elements': [{'id': 22}], 'name': 'Specified Supply Airflow', 'value': '225', 'grant': {}}
    with pytest.raises(adapter.RevitUnreachable, match='no reviewed Revit model'):
        adapter.invoke('revit.set_parameter_by_name', request)
    with pytest.raises(adapter.RevitUnreachable, match='session changed'):
        adapter.invoke('revit.set_parameter_by_name', {**request, 'model_target': dict(MODEL_A, pid=99)})
    assert sent == []
    adapter.invoke('revit.set_parameter_by_name', {**request, 'model_target': MODEL_A})
    # Revit itself throws before any write unless the active document is still model A.
    assert sent[0].startswith('if (Doc.Title != "Mechanical A" || Doc.PathName != "C:/court/A.rvt" '
                              '|| Doc.ProjectInformation.UniqueId != "model-a") throw')
    assert sent[0].index('throw') < sent[0].index('p.Set')


def test_approving_the_card_runs_exactly_the_reviewed_write(project, monkeypatch):
    from founder_decision import ask_apply
    from nodelang.hook_decision import ask_reviews
    calls = _fixture_broker(monkeypatch)
    path = _write_document(project)
    owner = session_files.SessionFiles(project / 'sessions')
    waiting = owner.dispatch({'action': 'run', 'path': str(path), 'document': session_files.read_document(path)})
    card = next(row for row in ask_reviews() if row['id'] == waiting['approvalId'])
    assert calls == []
    assert 'Specified Supply Airflow' in card['text'] and '225' in card['text'] and '_param_effect' not in card['text']
    assert ask_apply(card['id'], card['input_digest'], 'approve')['status'] == 'approved'
    assert [c[:2] for c in calls] == [('revit.set_parameter_by_name',
                                       {'elements': [{'id': 22}], 'name': 'Specified Supply Airflow', 'value': '225',
                                        'model_target': MODEL_A})]
    grant = calls[0][2]
    assert grant['action'] == 'revit.set_parameter_by_name' and grant['approval_id'] == card['id']
    result = next(n for n in session_files.read_document(path)['nodes'] if n['id'] == 'write')['result']
    assert result['status'] == 'Done', result
    ask_apply(card['id'], card['input_digest'], 'approve')
    assert len(calls) == 1  # one approval, one write


def test_no_approval_no_write_and_a_forged_grant_is_refused(project, monkeypatch):
    from founder_decision import ask_apply
    from nodelang.hook_decision import ask_reviews
    from nodelang import nodeslib_v2_engines as nodes
    calls = _fixture_broker(monkeypatch)
    path = _write_document(project)
    owner = session_files.SessionFiles(project / 'sessions')
    waiting = owner.dispatch({'action': 'run', 'path': str(path), 'document': session_files.read_document(path)})
    card = next(row for row in ask_reviews() if row['id'] == waiting['approvalId'])
    assert ask_apply(card['id'], card['input_digest'], 'deny')['status'] == 'declined'
    assert calls == []
    # A gate-style grant (digest only) wired straight in is not a verified binding.
    with pytest.raises(ValueError):
        nodes.revit_set_parameter({'parameter': 'Specified Supply Airflow', 'value': '225'},
                                  {'elements': [{'id': 22}], 'grant': {'digest': 'x', 'operations': ['revit.write']}})
    # A copied effect without its live Approve card is refused too.
    with pytest.raises(ValueError):
        nodes.revit_set_parameter({'parameter': 'Specified Supply Airflow', 'value': '225', '_param_effect': {}},
                                  {'elements': [{'id': 22}]})
    assert calls == []


def _substituted(arguments, change):
    """A valid but unapproved variant of the approved adapter call; the original grant is kept."""
    changed = copy.deepcopy(arguments)
    content = changed['pending_write']['content']
    if change == 'name':
        changed['name'] = content['name'] = 'Specified Return Airflow'
    elif change == 'elements':
        changed['elements'] = content['elements'] = [{'id': 23}]
    elif change == 'value':
        changed['value'] = content['value'] = '300'
    elif change == 'model':
        changed['model_target'] = content['model_target'] = dict(MODEL_B)
        changed['pending_write']['target'] = 'revit://parameter-set/' + MODEL_B['project_id']
    elif change == 'missing grant':
        changed.pop('grant')
    elif change == 'forged grant':
        changed['grant'] = {**changed['grant'], 'digest': 'f' * 64}
    return changed


def test_approved_write_passes_the_real_adapter_and_compiler(project, monkeypatch):
    """No broker or grant stub: approve -> adapter grant -> Enforce compiler -> one Revit /exec.

    Inside the real release, each valid-but-unapproved substitution of the approved call (and a missing,
    forged or replayed grant) is refused before Revit is asked."""
    from nodelang import clean_revit_adapter as adapter
    from founder_decision import ask_apply
    from nodelang.hook_decision import ask_reviews
    monkeypatch.setattr(adapter, 'sheet_target', lambda instance=None: dict(MODEL_A))
    monkeypatch.setattr(adapter, 'live_sessions', lambda: [{'port': 48884, 'pid': 7, 'revit_version': '2027'}])
    sent = []
    monkeypatch.setattr(adapter, '_execute', lambda session, script, transaction, **k: sent.append((script, transaction)) or
                        {'status': 'ok', 'result': [{'id': 22, 'name': 'Meeting Room 102', 'changed': True}]})
    real_invoke, dispatched, refused = adapter.invoke, [], {}

    def invoke(operation, arguments):
        if operation == 'revit.set_parameter_by_name' and not dispatched:
            for change in ('name', 'elements', 'value', 'model', 'missing grant', 'forged grant'):
                with pytest.raises((ValueError, PermissionError)) as error:
                    real_invoke(operation, _substituted(arguments, change))
                refused[change] = str(error.value)
                assert sent == [], change
            dispatched.append(copy.deepcopy(arguments))
            answer = real_invoke(operation, arguments)
            with pytest.raises((ValueError, PermissionError)) as error:
                real_invoke(operation, arguments)  # the same grant a second time
            refused['replayed grant'] = str(error.value)
            return answer
        return real_invoke(operation, arguments)
    monkeypatch.setattr(adapter, 'invoke', invoke)
    path = _write_document(project)
    owner = session_files.SessionFiles(project / 'sessions')
    waiting = owner.dispatch({'action': 'run', 'path': str(path), 'document': session_files.read_document(path)})
    card = next(row for row in ask_reviews() if row['id'] == waiting['approvalId'])
    assert sent == []
    ask_apply(card['id'], card['input_digest'], 'approve')
    result = next(n for n in session_files.read_document(path)['nodes'] if n['id'] == 'write')['result']
    assert result['status'] == 'Done', result
    assert set(refused) == {'name', 'elements', 'value', 'model', 'missing grant', 'forged grant', 'replayed grant'}, refused
    call, = dispatched
    assert {k: call[k] for k in ('elements', 'name', 'value', 'model_target')} == {
        'elements': [{'id': 22}], 'name': 'Specified Supply Airflow', 'value': '225', 'model_target': MODEL_A}
    (script, transaction), = sent
    assert transaction == 'ArchHub write'
    assert script.startswith('if (Doc.Title != "Mechanical A" || Doc.PathName != "C:/court/A.rvt" '
                             '|| Doc.ProjectInformation.UniqueId != "model-a") throw')
    for line in ('string parameterName = "Specified Supply Airflow";', 'string parameterValue = "225";',
                 'var wanted = new HashSet<int>(new int[] { 22 });'):
        assert line in script, line


def test_an_agent_grant_without_a_typed_pending_write_never_reaches_revit(monkeypatch):
    """The non-Canvas grant path carries no parameter-set pending write: before_write_hooks refuses it."""
    from nodelang import clean_revit_adapter as adapter, nodeslib_v2_engines as engines
    request = {'elements': [{'id': 7}], 'name': 'Comments', 'value': 'Issued'}
    grant = {'digest': 'agent-grant', 'caller': 'codex', 'session': 'court', 'work': 'w',
             'action': 'revit.set_parameter_by_name', 'scope': 'revit.write',
             'input_digest': engines._digest_payload(request)}
    monkeypatch.setattr(engines, '_WRITE_GRANT_VERIFIER', lambda envelope: {'ok': True})
    monkeypatch.setattr(adapter, 'live_sessions', lambda: pytest.fail('an untyped write reached Revit discovery'))
    monkeypatch.setattr(adapter, '_execute', lambda *a, **k: pytest.fail('an untyped write reached Revit'))
    with pytest.raises(PermissionError, match='pending-write'):
        engines.revit_set_parameter({'parameter': 'Comments', 'value': 'Issued', 'grant': grant}, {'elements': [{'id': 7}]})


@pytest.mark.parametrize('change', [None, 'target', 'operation', 'name', 'elements', 'value', 'model', 'extra argument'])
def test_parameter_compiler_binds_the_reviewed_write(change):
    from nodelang.enforce import inspect_pending
    from nodelang.nodeslib_v2_engines import parameter_effect
    model = dict(MODEL_A)
    pending = parameter_effect({'parameter': 'Specified Supply Airflow', 'value': '225'}, {'elements': [{'id': 22, 'name': 'Room'}]}, model)['pending_write']
    assert set(pending['content']) == {'elements', 'name', 'value', 'model_target'}
    if change == 'target':
        pending['target'] = 'revit://parameter-set/another-model'
    elif change == 'operation':
        pending['operation'] = 'revit.create_sheets'
    elif change == 'name':
        pending['content']['name'] = 'Bad\nname'
    elif change == 'elements':
        pending['content']['elements'] = [{'id': 'all'}]
    elif change == 'value':
        pending['content']['value'] = {'nested': True}
    elif change == 'model':
        pending['content']['model_target'] = {**model, 'extra': 1}
    elif change == 'extra argument':
        pending['content']['unexpected'] = True
    checked = inspect_pending(pending)
    if change is None:
        assert checked['ok'], checked['diagnostics']
    else:
        assert not checked['ok'] and any(row['code'] in ('E0009', 'E0010') for row in checked['diagnostics'])
