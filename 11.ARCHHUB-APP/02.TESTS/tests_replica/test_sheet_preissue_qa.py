"""SHEETQA: Sheet pre-issue QA, the double-tag and untagged-door reads, and Model quantities to xlsx.

Revit is never started: the adapter's broker and sessions are recorded fakes, and the
node tests replace the adapter's invoke with canned model answers.
"""

import pytest

from nodelang import clean_revit_adapter as revit
from nodelang import daily_work_nodes as daily

SESSION = {"port": 48884, "pid": 7, "revit_version": "2025", "document": "Tower.rvt"}
REVIEWED = {'port': 48884, 'pid': 7, 'document': 'Tower', 'path': r'C:\models\Tower.rvt', 'project_id': 'p-1'}


@pytest.fixture(autouse=True)
def profile(tmp_path, monkeypatch):
    for name in ('LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'HOME'):
        monkeypatch.setenv(name, str(tmp_path / name))
        (tmp_path / name).mkdir()
    monkeypatch.setenv('ARCHHUB_TEST_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('WORKSHOP_STATE_DIR', str(tmp_path / 'transport'))
    yield tmp_path


class Broker:
    def __init__(self, result):
        self.calls, self.result = [], result

    def __call__(self, port, route, body=None, timeout=None):
        self.calls.append((port, route, body))
        return {"status": "ok", "result": self.result}


MODEL = {
    'revit.list_sheets': [{'id': 1, 'number': 'A-101', 'name': 'Ground plan'},
                          {'id': 2, 'number': 'A-102', 'name': 'First plan'},
                          {'id': 3, 'number': 'A-201', 'name': 'Sections'}],
    'revit.list_dimensions': [
        {'id': 50, 'view': 'Level 0', 'view_id': 10, 'sheet_ids': [1], 'type': 'Linear', 'overridden': True},
        {'id': 51, 'view': 'Level 0', 'view_id': 10, 'sheet_ids': [1], 'type': 'Linear', 'overridden': False},
        {'id': 52, 'view': 'Working', 'view_id': 99, 'sheet_ids': [], 'type': 'Linear', 'overridden': True}],
    'revit.count_untagged_doors': [
        {'sheet_id': 1, 'sheet_number': 'A-101', 'sheet_name': 'Ground plan', 'view_id': 10, 'view': 'Level 0',
         'doors': 4, 'untagged': 0, 'untagged_ids': []},
        {'sheet_id': 2, 'sheet_number': 'A-102', 'sheet_name': 'First plan', 'view_id': 11, 'view': 'Level 1',
         'doors': 5, 'untagged': 2, 'untagged_ids': [701, 702]}],
    'revit.list_double_tags': [
        {'view_id': 11, 'view': 'Level 1', 'sheet_ids': [2], 'host_id': 703,
         'host_category': 'Doors', 'tag_category': 'Door Tags', 'tag_ids': [901, 902], 'count': 2}],
    'revit.elements_of_category': [{'id': 11, 'name': 'Basic Wall 200', 'category': 'Walls'},
                                   {'id': 12, 'name': 'Basic Wall 100', 'category': 'Walls'}],
    'revit.compute_element_area': {'elements': [{'id': 11, 'name': 'Basic Wall 200', 'area_m2': 30.5},
                                                {'id': 12, 'name': 'Basic Wall 100', 'area_m2': 12.25}],
                                   'total_area_m2': 42.75, 'missing': []},
    'revit.compute_element_volume': {'elements': [{'id': 11, 'name': 'Basic Wall 200', 'volume_m3': 3.0},
                                                  {'id': 12, 'name': 'Basic Wall 100', 'volume_m3': 0.6}],
                                     'total_volume_m3': 3.6, 'missing': []},
    'revit.list_rooms': [{'id': 21, 'name': 'Office 101', 'number': '101', 'area': 215.278}],
}


@pytest.fixture
def model(monkeypatch):
    asked = []

    def invoke(operation, arguments):
        asked.append((operation, dict(arguments)))
        return {'port': 48884, 'pid': 7, 'result': MODEL[operation]}
    monkeypatch.setattr(revit, 'invoke', invoke)
    # The one open model (a blank session picks it) unless the node names a port.
    monkeypatch.setattr(revit, 'sheet_target', lambda instance=None: {**REVIEWED, 'port': int(instance or 48884)})
    return asked


@pytest.mark.parametrize('operation', ['revit.list_double_tags', 'revit.count_untagged_doors'])
def test_new_reads_are_declared_and_run_as_a_read_on_the_one_broker(monkeypatch, operation):
    from nodelang.clean_host_catalogue_source import REVIT_OPERATIONS
    row = next(r for r in REVIT_OPERATIONS if r['op_id'] == operation)
    assert row['kind'] == 'read' and row['effect'] == 'pure' and not row['destructive']
    broker = Broker([{'sheet_number': 'A-101'}])
    monkeypatch.setattr(revit, '_call', broker)
    monkeypatch.setattr(revit, 'live_sessions', lambda: [SESSION])
    answer = revit.invoke(operation, {})
    assert answer['result'] == [{'sheet_number': 'A-101'}] and 'receipt' not in answer
    (port, route, body), = broker.calls
    assert (port, route, body['transaction_name']) == (48884, '/exec', 'ArchHub read')
    assert body['code'] == revit._script_for(operation, {})


def test_a_read_bound_to_a_model_refuses_another_session_and_guards_the_document(monkeypatch):
    broker = Broker([])
    monkeypatch.setattr(revit, '_call', broker)
    monkeypatch.setattr(revit, 'live_sessions', lambda: [SESSION])
    revit.invoke('revit.compute_element_area', {'elements': [11], 'model_target': REVIEWED})
    code = broker.calls[0][2]['code']
    assert code.startswith('if (Doc.Title != "Tower"') and 'The approved Revit model changed.' in code
    with pytest.raises(revit.RevitUnreachable, match='session changed'):
        revit.invoke('revit.compute_element_area', {'elements': [11], 'model_target': {**REVIEWED, 'pid': 99}})
    assert len(broker.calls) == 1


@pytest.mark.parametrize('operation', ['revit.list_double_tags', 'revit.count_untagged_doors'])
def test_tag_reads_refuse_revit_before_2022_without_asking_the_broker(monkeypatch, operation):
    monkeypatch.setattr(revit, '_call', lambda *a, **k: pytest.fail('an old Revit is never sent the tag script'))
    monkeypatch.setattr(revit, 'live_sessions', lambda: [{**SESSION, 'revit_version': '2020'}])
    with pytest.raises(revit.RevitUnreachable, match='needs Revit 2022 or later'):
        revit.invoke(operation, {})


def test_double_tags_reach_any_agent_through_revit_search_and_revit_run(monkeypatch):
    """No new MCP tool: the folded revit_search / revit_run pair finds and runs the verb under the one decision."""
    from nodelang import native_host_tools as tools
    registered = {}

    class Server:
        def tool(self, name, **_kw):
            def keep(function):
                registered[name] = function
                return function
            return keep
    specs = {s['id']: s for s in tools.RESTORED_BROKERS if tools._program(s) == 'revit'}
    tools._register_program(Server(), 'revit', specs, read=lambda run: run(),
                            effect=lambda *_a: pytest.fail('a read never takes the effect path'))
    assert set(registered) == {'revit_search', 'revit_run'}
    found = registered['revit_search']('double tags')['tools']
    assert [t['kind'] for t in found] == ['read'] and found[0]['title'] == 'Double tags'
    decided = []
    monkeypatch.setattr('nodelang.hook_decision.decide',
                        lambda payload, *a, **k: decided.append(payload['tool_name']) or {'verdict': 'allow', 'action': 'read'})
    broker = Broker([{'host_id': 703, 'count': 2}])
    monkeypatch.setattr(revit, '_call', broker)
    monkeypatch.setattr(revit, 'live_sessions', lambda: [SESSION])
    answer = registered['revit_run'](found[0]['tool'], {})
    assert answer['out'] == [{'host_id': 703, 'count': 2}] and decided == [found[0]['tool']]
    assert broker.calls[0][2]['code'] == revit._script_for('revit.list_double_tags', {})


def test_sheet_qa_reports_each_issue_on_its_sheet_and_ignores_views_not_issued(model):
    out, summary = daily.sheet_preissue_qa({'instance': '48884', 'budget_s': 60}, {})
    by_sheet = {row['sheet_number']: row for row in out['sheets']}
    assert by_sheet['A-101'] == {'sheet_id': 1, 'sheet_number': 'A-101', 'sheet_name': 'Ground plan', 'overridden_dimensions': 1,
                                 'untagged_doors': 0, 'double_tags': 0, 'ok': False}
    assert by_sheet['A-102']['untagged_doors'] == 2 and by_sheet['A-102']['double_tags'] == 1
    assert by_sheet['A-201']['ok'] is True
    assert sorted((i['sheet_number'], i['ids'][0]) for i in out['issues']) == [('A-101', 50), ('A-102', 701), ('A-102', 901)]
    assert 52 not in [i for issue in out['issues'] for i in issue['ids']]  # dimension in a view on no sheet
    assert summary.startswith('3 sheet(s), 2 need attention: 1 overridden dimension(s), 2 untagged door(s), 1 double tag(s)')
    assert {op for op, _ in model} == {'revit.list_sheets', 'revit.list_dimensions', 'revit.count_untagged_doors',
                                       'revit.list_double_tags'}
    assert all(args['instance'] == '48884' for _, args in model)


def test_a_legend_on_two_sheets_and_a_dimension_drawn_on_a_sheet_flag_every_sheet(model, monkeypatch):
    monkeypatch.setitem(MODEL, 'revit.list_dimensions', [
        {'id': 60, 'view': 'Door legend', 'view_id': 30, 'sheet_ids': [1, 3], 'overridden': True},
        {'id': 61, 'view': 'A-102 - First plan', 'view_id': 2, 'sheet_ids': [2], 'overridden': True}])
    monkeypatch.setitem(MODEL, 'revit.count_untagged_doors', [])
    monkeypatch.setitem(MODEL, 'revit.list_double_tags', [])
    out, _ = daily.sheet_preissue_qa({}, {})
    assert {r['sheet_number']: r['overridden_dimensions'] for r in out['sheets']} == {'A-101': 1, 'A-102': 1, 'A-201': 1}
    assert not any(r['ok'] for r in out['sheets'])


def test_two_sheets_sharing_a_number_in_different_collections_stay_two_rows(model, monkeypatch):
    monkeypatch.setitem(MODEL, 'revit.list_sheets', [{'id': 1, 'number': 'A-101', 'name': 'Tower'},
                                                     {'id': 4, 'number': 'A-101', 'name': 'Podium'}])
    monkeypatch.setitem(MODEL, 'revit.list_dimensions', [{'id': 70, 'view': 'Podium L0', 'sheet_ids': [4], 'overridden': True}])
    monkeypatch.setitem(MODEL, 'revit.count_untagged_doors', [])
    monkeypatch.setitem(MODEL, 'revit.list_double_tags', [])
    out, _ = daily.sheet_preissue_qa({}, {})
    assert [(r['sheet_name'], r['ok']) for r in out['sheets']] == [('Tower', True), ('Podium', False)]
    assert out['issues'][0]['sheet_id'] == 4


def test_a_late_model_identity_read_fails_the_run(model, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(daily.time, 'monotonic', lambda: now[0])
    monkeypatch.setattr(revit, 'sheet_target', lambda instance=None: now.__setitem__(0, 999.0) or dict(REVIEWED))
    with pytest.raises(TimeoutError, match='identity read ran past'):
        daily.model_quantities_xlsx({'include_rooms': False}, {'elements': []})
    assert model == []


def test_a_slow_release_time_identity_read_counts_against_the_budget(model, tmp_path, monkeypatch):
    from nodelang.hook_decision import _RELEASING
    from nodelang.session_files import _dispatch_node, catalogue, new_document
    now = [100.0]
    monkeypatch.setattr(daily.time, 'monotonic', lambda: now[0])
    monkeypatch.setattr(revit, 'sheet_target', lambda instance=None: now.__setitem__(0, 1000.0) or dict(REVIEWED))
    card = next(row for row in catalogue() if row['id'] == 'daily:model_quantities_xlsx')
    target = tmp_path / 'project' / 'quantities.xlsx'
    params = {**card['params'], 'path': str(target), 'include_rooms': False, '_quantities_model': dict(REVIEWED)}
    node = {'id': 'qty', 'item': card['id'], 'type': card['engine'], 'title': card['title'], 'params': params,
            'position': {'x': 0, 'y': 0}}
    token = _RELEASING.set(True)
    try:
        with pytest.raises(TimeoutError, match='budget'):
            _dispatch_node(new_document('Quantities'), node, card['engine'], params, {'elements': []},
                           invoke=None, stopped=None, depth=0)
    finally:
        _RELEASING.reset(token)
    assert not target.exists()


def test_the_element_limit_counts_each_element_once(model):
    daily.model_quantities_xlsx({'max_elements': 1, 'include_rooms': False}, {'elements': [12, '12', '012']})
    assert model[0][1]['elements'] == [12]


def test_an_edit_never_reads_the_live_model_and_run_reports_without_a_card(model):
    """Both nodes read live Revit, so a solve leaves them out of date; on Run the QA reads and reports, no card."""
    from nodelang.canvas_documents import solve
    from nodelang.session_files import _dispatch_node, catalogue, new_document
    cards = {row['id']: row for row in catalogue()}
    doc = new_document('Pre-issue')
    for key, item in (('qa', 'daily:sheet_preissue_qa'), ('qty', 'daily:model_quantities_xlsx')):
        doc['nodes'].append({'id': key, 'item': item, 'type': cards[item]['engine'], 'title': cards[item]['title'],
                             'params': dict(cards[item]['params']), 'position': {'x': 0, 'y': 0}})
    result = solve(doc, ['qa', 'qty'])
    assert result['solved'] == [] and sorted(result['stale']) == ['qa', 'qty'] and model == []
    qa = doc['nodes'][0]
    produced, display = _dispatch_node(doc, qa, qa['type'], qa['params'], {}, invoke=None, stopped=None, depth=0)
    assert 'approvalId' not in produced and len(produced['sheets']) == 3 and display.startswith('3 sheet(s)')


def test_quantities_without_a_path_return_rows_and_room_areas_and_write_nothing(model, tmp_path):
    out, summary = daily.model_quantities_xlsx(dict(daily.DAILY_ENGINES['daily.model_quantities_xlsx']['params']), {})
    assert out['rows'] == [
        {'id': 11, 'name': 'Basic Wall 200', 'category': 'Walls', 'surface_area_m2': 30.5, 'volume_m3': 3.0},
        {'id': 12, 'name': 'Basic Wall 100', 'category': 'Walls', 'surface_area_m2': 12.25, 'volume_m3': 0.6}]
    assert out['rooms'] == [{'id': 21, 'number': '101', 'name': 'Office 101', 'area_m2': 20.0}]
    assert (out['total_area_m2'], out['total_volume_m3'], out['file']) == (42.75, 3.6, '')
    # A blank session binds the one open model for every read of the run.
    assert {args['instance'] for _, args in model} == {'48884'}
    assert all(args['model_target'] == REVIEWED for _, args in model)
    assert ('revit.elements_of_category', {'category': 'Walls', 'instance': '48884', 'model_target': REVIEWED}) in model
    assert 'no file' in summary


def test_quantities_take_wired_elements_instead_of_a_category_read(model):
    out, _ = daily.model_quantities_xlsx({'include_rooms': False}, {'elements': [{'id': 11, 'name': 'Basic Wall 200'}]})
    assert [op for op, _ in model] == ['revit.compute_element_area', 'revit.compute_element_volume']
    assert model[0][1]['elements'] == [11] and out['rooms'] == []


def test_one_element_wired_twice_is_measured_once(model):
    daily.model_quantities_xlsx({'include_rooms': False}, {'elements': [12, '12', '012', {'id': 12}]})
    assert model[0] == ('revit.compute_element_area', {'elements': [12], 'instance': '48884', 'model_target': REVIEWED})


def test_a_read_that_ends_past_the_budget_fails_the_run(model, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(daily.time, 'monotonic', lambda: now[0])
    late = revit.invoke

    def slow(operation, arguments):  # the first read starts in time and returns after the budget
        answer = late(operation, arguments)
        now[0] = 999.0
        return answer
    monkeypatch.setattr(revit, 'invoke', slow)
    with pytest.raises(TimeoutError, match='revit.list_sheets ran past its budget'):
        daily.sheet_preissue_qa({'budget_s': 60}, {})
    assert [op for op, _ in model] == ['revit.list_sheets']


def test_a_wired_empty_selection_measures_nothing_and_never_reads_the_whole_category(model):
    out, _ = daily.model_quantities_xlsx({'include_rooms': False}, {'elements': []})
    assert model == [] and out['rows'] == []


def test_elements_revit_could_not_find_are_reported_not_dropped(model, monkeypatch):
    monkeypatch.setitem(MODEL, 'revit.compute_element_area', {'elements': [], 'missing': [11]})
    monkeypatch.setitem(MODEL, 'revit.compute_element_volume', {'elements': [], 'missing': [11]})
    out, summary = daily.model_quantities_xlsx({'include_rooms': False}, {'elements': [11]})
    assert out['missing'] == [11] and '1 element(s) not found' in summary


def test_a_wired_bare_id_is_never_labelled_with_the_node_category(model):
    out, summary = daily.model_quantities_xlsx({'include_rooms': False, 'category': 'Walls'},
                                               {'elements': [11, {'id': '12', 'category': 'Doors'}]})
    assert [(r['id'], r['category']) for r in out['rows']] == [(11, ''), (12, 'Doors')]
    assert summary.startswith('2 wired element(s):') and 'walls' not in summary


def test_a_workbook_path_holds_the_node_at_the_approve_card_before_any_model_read_or_disk(model, tmp_path, monkeypatch):
    from nodelang.session_files import _dispatch_node, catalogue, new_document
    identified = []
    monkeypatch.setattr(revit, 'sheet_target', lambda instance=None: identified.append(instance) or dict(REVIEWED))
    card = next(row for row in catalogue() if row['id'] == 'daily:model_quantities_xlsx')
    target = tmp_path / 'project' / 'quantities.xlsx'
    params = {**card['params'], 'path': str(target)}
    node = {'id': 'qty', 'item': card['id'], 'type': card['engine'], 'title': card['title'], 'params': params,
            'position': {'x': 0, 'y': 0}}
    produced, display = _dispatch_node(new_document('Quantities'), node, card['engine'], params, {},
                                       invoke=None, stopped=None, depth=0)
    assert display == 'Waiting for approval' and produced['approvalId']
    # Before the card the node only names the model it binds (sheet_target: session discovery and the identity read);
    # no model data is read and nothing is written.
    assert identified == [''] and model == [] and not target.exists()
    without_path = {**card['params'], 'include_rooms': False}
    produced, _ = _dispatch_node(new_document('Quantities'), {**node, 'params': without_path}, card['engine'],
                                 without_path, {'elements': []}, invoke=None, stopped=None, depth=0)
    assert produced['file'] == '' and 'approvalId' not in produced  # rows only: a read, no card


def test_a_released_workbook_from_a_different_model_is_refused_before_any_read(model, tmp_path, monkeypatch):
    from nodelang.hook_decision import _RELEASING
    from nodelang.session_files import _dispatch_node, catalogue, new_document
    card = next(row for row in catalogue() if row['id'] == 'daily:model_quantities_xlsx')
    target = tmp_path / 'project' / 'quantities.xlsx'
    params = {**card['params'], 'path': str(target), '_quantities_model': dict(REVIEWED)}
    node = {'id': 'qty', 'item': card['id'], 'type': card['engine'], 'title': card['title'], 'params': params,
            'position': {'x': 0, 'y': 0}}
    monkeypatch.setattr(revit, 'sheet_target', lambda instance=None: {**REVIEWED, 'project_id': 'p-2'})
    token = _RELEASING.set(True)
    try:
        with pytest.raises(ValueError, match='model changed after approval'):
            _dispatch_node(new_document('Quantities'), node, card['engine'], params, {}, invoke=None, stopped=None, depth=0)
    finally:
        _RELEASING.reset(token)
    assert model == [] and not target.exists()


def test_an_approved_run_reads_only_the_approved_session(model):
    daily.model_quantities_xlsx({'include_rooms': True, '_quantities_model': {**REVIEWED, 'port': 48885}}, {})
    assert {args['instance'] for _, args in model} == {'48885'}


def test_an_unreleased_write_without_a_grant_is_refused_and_leaves_no_file(model, tmp_path):
    target = tmp_path / 'project' / 'quantities.xlsx'
    with pytest.raises(ValueError, match='verified file grant'):
        daily.model_quantities_xlsx({'path': str(target)}, {})
    assert not target.exists()


def test_a_released_write_still_refuses_outside_a_registered_workspace(model, tmp_path):
    from nodelang.hook_decision import _RELEASING
    target = tmp_path / 'loose' / 'quantities.xlsx'
    token = _RELEASING.set(True)
    try:
        with pytest.raises(ValueError, match='registered project workspace'):
            daily.model_quantities_xlsx({'path': str(target)}, {})
    finally:
        _RELEASING.reset(token)
    assert not target.exists()


@pytest.fixture
def released_writer(monkeypatch):
    from nodelang import clean_office_adapter
    from nodelang.hook_decision import _RELEASING
    admitted = []
    monkeypatch.setattr(clean_office_adapter, '_authorize_coordination_write',
                        lambda operation, arguments, destination, owner_admitted=False: admitted.append((operation, owner_admitted)))
    token = _RELEASING.set(True)
    yield admitted
    _RELEASING.reset(token)


def test_quantities_write_one_workbook_with_quantities_and_rooms_sheets(model, tmp_path, released_writer):
    import openpyxl
    target = tmp_path / 'project' / 'quantities.xlsx'
    out, summary = daily.model_quantities_xlsx({'path': str(target)}, {})
    assert summary.endswith(' written to ' + str(target))
    assert out['file'] == str(target) and released_writer == [('excel.build_workbook', True)]
    book = openpyxl.load_workbook(target)
    assert book.sheetnames == ['Quantities', 'Rooms']
    assert [c.value for c in book['Quantities'][1]] == ['id', 'name', 'category', 'surface_area_m2', 'volume_m3']
    assert [c.value for c in book['Quantities'][3]] == [12, 'Basic Wall 100', 'Walls', 12.25, 0.6]
    assert [c.value for c in book['Rooms'][2]] == [21, '101', 'Office 101', 20.0]


@pytest.mark.parametrize('overwrite', [False, 'false', 'False'])
def test_an_existing_workbook_is_kept_unless_overwrite_is_really_on(model, tmp_path, released_writer, overwrite):
    target = tmp_path / 'project' / 'quantities.xlsx'
    target.parent.mkdir()
    target.write_bytes(b'kept')
    with pytest.raises((FileExistsError, ValueError)):
        daily.model_quantities_xlsx({'path': str(target), 'overwrite': overwrite}, {})
    assert target.read_bytes() == b'kept'


def test_quantities_refuse_more_elements_than_the_node_allows(model):
    with pytest.raises(ValueError, match='raise max_elements'):
        daily.model_quantities_xlsx({'max_elements': 1, 'include_rooms': False}, {})
    assert [op for op, _ in model] == ['revit.elements_of_category']


def test_quantities_pass_the_c3_decision_before_they_read_or_write(model, monkeypatch):
    monkeypatch.setattr(daily, 'DECIDE', lambda payload, vendor: {'decision': 'ask', 'reason': 'court'})
    with pytest.raises(PermissionError):
        daily.DAILY_ENGINES['daily.model_quantities_xlsx']['run']({'path': ''}, {})
    assert model == []
