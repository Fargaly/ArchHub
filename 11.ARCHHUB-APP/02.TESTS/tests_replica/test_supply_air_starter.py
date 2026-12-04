"""Supply air check: the built-in workflow file, its pure check, and its held write. No live Revit."""
from nodelang import canvas_documents, session_files, starters

# Revit internal areas are square feet: 20 m2 office, 30 m2 meeting room.
ROOMS = [{'id': 11, 'name': 'Office 101', 'number': '101', 'area': 20 / 0.09290304},
         {'id': 12, 'name': 'Meeting Room 102', 'number': '102', 'area': 30 / 0.09290304}]
SPACES = [{'id': 21, 'name': 'Office 101'}, {'id': 22, 'name': 'Meeting Room 102'}]
FLOWS = [{'id': 21, 'name': 'Office 101', 'parameter': 'Actual Supply Airflow', 'value': '120.0 L/s'},
         {'id': 22, 'name': 'Meeting Room 102', 'parameter': 'Actual Supply Airflow', 'value': '180 L/s'}]


def _sample_hosts(called):
    """Stand-in for the Revit broker and Speckle: sample rows, and a record of every effect asked for."""
    def invoke(engine, effect, params, feeds):
        called.append(engine)
        if engine == 'trigger.file':
            return effect(params, feeds)  # the trigger only emits its fire event
        if engine == 'revit.read':
            return {'out': ROOMS}, 'rooms'
        if engine == 'revit.elements_of_category':
            return {'elements': SPACES, 'out': SPACES}, 'spaces'
        if engine == 'revit.get_parameter':
            return {'values': FLOWS, 'out': FLOWS}, 'flows'
        raise AssertionError('no outside effect may run in this proof: ' + engine)
    return invoke


def test_pure_script_may_walk_a_table_but_reaches_nothing_else():
    from nodelang.host_exec import script_is_pure
    assert script_is_pure("def run(a):\n    return {'r': [x.get('v') for x in a if x.get('v')]}")
    assert script_is_pure("def run(a):\n    return {'r': dict([(k.strip().lower(), 1) for k in a.split(',')])}")
    for code in ("def run(a):\n    return {'r': a.__class__}",
                 "def run(a):\n    return {'r': ''.join(a)}",
                 "def run(a):\n    return {'r': [open(x) for x in a]}",
                 "def run(a):\n    return {'r': a.get.__self__}"):
        assert not script_is_pure(code), code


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
    trigger = next(n for n in opened['nodes'] if n['type'] == 'trigger.file')
    assert trigger['params']['armed'] is False and trigger['params']['ask_before_running'] is True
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
    assert 'library.push_speckle' not in called and 'revit.set_parameter_by_name' not in called


def test_write_back_is_an_effect_held_at_the_approve_card(monkeypatch):
    from nodelang import agent_work
    asked = []
    monkeypatch.setattr(agent_work, 'request_approval', lambda node, *a, **k: asked.append(node['title']) or {'id': 'approve-supply-air'})
    document = starters.document('starter:supply-air')
    write = next(n for n in document['nodes'] if n['type'] == 'revit.set_parameter_by_name')
    assert canvas_documents.is_pure(write['type'], write['params']) is False
    called = []
    ran = session_files.run_document(document, invoke=_sample_hosts(called), roots=[write['id']])
    assert ran['approvalId'] == 'approve-supply-air'
    assert asked == ['Review before writing to the model']
    assert ran['results'][write['id']]['status'] == 'Waiting'
    assert 'revit.set_parameter_by_name' not in called
