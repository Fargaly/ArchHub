"""Standing policies run through the real hook and Settings owners; no host is executed."""
import json
import os
import time

import pytest

import founder_decision
from nodelang import hook_decision as hooks
from nodelang.nograph_server import JsonFile
from nodelang.settings_owner import PreferenceScope, approvals_action


@pytest.fixture
def project(tmp_path, monkeypatch):
    state, workspace = tmp_path / 'state', tmp_path / 'Workspace'
    work = workspace / 'Project'
    work.mkdir(parents=True)
    monkeypatch.setenv('ARCHHUB_TEST_STATE_DIR', str(state))
    # Only physical connector/attachment discovery is doubled; identity matching remains production code.
    from nodelang import assistant_registration, native_agent_mcp
    monkeypatch.setattr(assistant_registration, 'preflight_install_connectors',
                        lambda *args, **kwargs: {'codex': 'current'})
    monkeypatch.setattr(native_agent_mcp, '_default_context', lambda: {'threadId': 'standing-codex'})
    settings = JsonFile(state / 'settings/settings.json', {})
    roots = JsonFile(state / 'settings/workspaces.json', {'roots': []})
    roots.write({'roots': [{'root_id': 'w1', 'label': 'Workspace', 'path': str(workspace), 'state': 'registered'},
                           {'root_id': 'p1', 'label': 'Project', 'path': str(work), 'state': 'registered'}]})
    owner = PreferenceScope(settings, roots, workspace='p1')
    return work, owner


@pytest.mark.parametrize('method', [
    'GetFileNameForOpen', 'GetFileNameForSave', 'GetString', 'GetPoint', 'GetEntity',
    'GetSelection', 'GetKeywords', 'GetInteger', 'GetDouble', 'GetDistance',
    'GetAngle', 'GetCorner', 'GetNestedEntity', 'SelectAll', 'SelectWindow',
    'SelectCrossingWindow', 'GetFuturePrompt', 'SelectFuturePrompt', 'Get', 'Select',
])
@pytest.mark.parametrize('receiver', ['Ed.', 'Ed /* editor */ . ', 'Ed?.'])
def test_reviewfix10_editor_prompts_are_not_reads(method, receiver):
    data = {'code': 'result = ' + receiver + method + '();', 'transaction': False}
    assert not hooks._read_only_host_code(data)
    assert hooks._host_call_kind({'tool': 'mcp__archhub_agent_coordination__acad_execute_csharp',
                                  'input': data}, '') == 'host-model write'


@pytest.mark.parametrize('code', [
    'var ed = Ed; ed.GetString("x");',
    'Editor e = Ed; e.GetPoint("p");',
])
def test_reviewfix10_editor_aliases_are_not_reads(code):
    data = {'code': code, 'transaction': False}
    assert not hooks._read_only_host_code(data)
    assert hooks._host_call_kind({'tool': 'mcp__archhub_agent_coordination__acad_execute_csharp',
                                  'input': data}, '') == 'host-model write'


@pytest.mark.parametrize('expression', [
    'UIDoc.Selection.PickObject(ObjectType.Element)',
    'UIDoc.Selection.PickObjects(ObjectType.Element)',
    'UIDoc.Selection.PickPoint()', 'UIDoc.Selection.PickElementsByRectangle()',
    'TaskDialog.Show("Title", "Question")',
    'Autodesk.Revit.UI.TaskDialog.Show("Title", "Question")',
])
def test_reviewfix10_revit_prompts_are_not_reads(expression):
    data = {'code': 'result = ' + expression + ';', 'transaction': False}
    assert not hooks._read_only_host_code(data)
    assert hooks.host_effect_route('revit', data, hooks.DEFAULT_RUN_MODE,
                                   'revit.execute_csharp') == 'risky-action'


@pytest.mark.parametrize('code', [
    'result = Doc.GetElement(id);', 'result = Doc.GetWarnings();',
    'result = Db.GetObjectId(false, handle, 0);', 'result = Db.GetFingerprintGuid();',
    'result = Doc.Title; var id = Db.CurrentSpaceId;',
    'result = UIDoc.Selection.GetElementIds();',
    'result = "Ed.GetPoint(); UIDoc.Selection.PickPoint(); TaskDialog.Show()";',
    '// Ed.SelectWindow();\nresult = Doc.GetElement(id);',
])
def test_reviewfix10_document_database_getters_stay_reads(code):
    assert hooks._read_only_host_code({'code': code})


def card_input(arguments):
    """Supply a complete request while leaving each test's policy and operation intact."""
    defaults = {'project': 'Standing policy fixture', 'why': 'Verify the requested standing policy boundary',
                'steps': ['Run the operation described by this test'],
                'model_name': 'Fixture model', 'view_name': 'Fixture view'}
    return {**arguments, **{key: arguments.get(key) or value for key, value in defaults.items()}}


@pytest.mark.parametrize('member', ['GetFutureValue', 'IsFutureValue', 'HasFutureValue',
                                  'FindFutureValue', 'ComputeFutureValue', 'GetOrCreateWidget'])
def test_reviewfix11_item1_closed_members(project, member):
    code = 'var element = Doc.GetElement(id); result = element.' + member + '();'
    assert not hooks._read_only_host_code({'code': code})
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp', {'code': code})
    assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer


@pytest.mark.parametrize('member', ['PickObject', 'PickObjects', 'PickPoint',
                                  'PickElementsByRectangle', 'PickBox', 'GetWarnings', 'GetType', 'Contains'])
@pytest.mark.parametrize('receiver', ['UIDoc.Selection.', 'UIDoc /* x */ ?. Selection . '])
def test_reviewfix11_item2_selection(project, member, receiver):
    code = 'result = ' + receiver + member + '();'
    assert not hooks._read_only_host_code({'code': code})
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp', {'code': code})
    assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer


@pytest.mark.parametrize('local', [None, 'Ask', 'Allow'])
@pytest.mark.parametrize('inside', [True, False])
def test_reviewfix11_item3_export_requires_explicit_local_allow(project, local, inside):
    policy(project, 'Project', 'p1', 'host-model write', 'Allow')
    if local:
        policy(project, 'Project', 'p1', 'local write', local)
    target = (project[0] if inside else project[0].parent) / 'reviewfix11-image'
    code = ('var options = new ImageExportOptions { FilePath = ' + json.dumps(target.as_posix())
            + ' }; Doc.ExportImage(options);')
    assert not hooks._model_only_host_code({'code': code})
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp', {'code': code})
    allowed = inside
    assert (answer['verdict'] in ('allow', 'organize') and not answer.get('hold')) == allowed, answer


@pytest.mark.parametrize('vendor,receipt,allowed', [('', False, False), ('unknown', False, False),
                                                 ('', True, True), ('codex', False, True)])
def test_reviewfix11_item4_read_identity(project, vendor, receipt, allowed):
    from nodelang.native_workshop_profile import SERVER_NAME
    token = hooks._HOST_DISPATCH.set(('', '', SERVER_NAME) if receipt else None)
    try:
        event = {'vendor': vendor, 'session': '', 'cwd': str(project[0]),
                 'tool': 'mcp__archhub_agent_coordination__revit_execute_csharp',
                 'input': {'code': 'result = Doc.GetElement(id);'}}
        applies, decision = hooks.standing_verdict(event, 'read', hooks.read_permissions(),
                                                  {}, dict(os.environ))
        if allowed:
            assert applies and decision is None, (applies, decision)
        else:
            assert (applies, decision) == (False, None)  # no standing allowance for an unidentified caller
            answer = call(project, event['tool'], event['input'], vendor=vendor)
            assert answer['verdict'] == 'ask' and answer.get('hold'), answer
    finally:
        hooks._HOST_DISPATCH.reset(token)


@pytest.mark.parametrize('binding', ['declaration', 'document'])
@pytest.mark.parametrize('host_path', ['inside', 'outside', 'missing', 'relative'])
def test_reviewfix11_item5_open_document_binding(project, tmp_path, monkeypatch, binding, host_path):
    policy(project, 'Project', 'p1', 'host-model write', 'Allow')
    declaration = {'native_session_id': 'standing-codex', 'project': 'Project', 'paths': [str(project[0])]}
    document = {'id': 'bound-task', 'properties': {'project': 'p1'}} if binding == 'document' else None
    monkeypatch.setattr(hooks, 'session_file', lambda event: ('bound.archhub' if document else '', {}, declaration))
    monkeypatch.setattr(hooks, 'session_document', lambda event: (document, ''))
    args = {'code': 'Doc.Regenerate();'}
    if host_path != 'missing':
        value = str((project[0] if host_path == 'inside' else tmp_path) / 'open.rvt')
        value = 'open.rvt' if host_path == 'relative' else value
        if document:
            document['properties']['host_document_path'] = value
        else:
            args['document_path'] = value
    event = {'vendor': 'codex', 'session': 'standing-codex', 'cwd': str(tmp_path / 'native-chat'),
             'tool': 'mcp__archhub_agent_coordination__revit_execute_csharp', 'input': args,
             '_session_file': ('', {}, declaration)}
    scopes, bound = hooks._standing_context(event, {'project': 'p1'}, dict(os.environ))
    assert bool(scopes and bound == 'p1') == (host_path == 'inside'), (scopes, bound)


@pytest.mark.parametrize('code', [
    'result = new FilteredElementCollector(Doc).OfClass(typeof(ImageType)).Where(i => i.Name.Contains("logo")).Select(i => new { i.Name, i.Source, i.Status }).ToList();',
    'var schedule = Doc.GetElement(id) as ViewSchedule; result = schedule.Definition.GetField(0);',
    'var schedule = Doc.GetElement(id) as ViewSchedule; result = schedule.Definition.GetFilters();',
    'var schedule = Doc.GetElement(id) as ViewSchedule; result = schedule.Definition.GetSortGroupFields();',
    'var tag = Doc.GetElement(id) as IndependentTag; result = tag.GetTaggedLocalElementIds();',
    'var tag = Doc.GetElement(id) as IndependentTag; result = tag.GetTaggedElementIds();',
    'result = Doc.GetElement(id).LookupParameter("Mark").AsString();',
    'result = UIDoc.Selection.GetElementIds();',
])
def test_reviewfix11_founder_read_shapes(project, code):
    assert hooks._read_only_host_code({'code': code})
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp', {'code': code})
    assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer
    assert hooks.ask_reviews() == []


def test_reviewfix11_frozen_sdk_snapshot_and_generator(tmp_path):
    from tools.generate_revit_read_members import DEFAULT_OUTPUT, DEFAULT_SOURCES, FORBIDDEN, generate
    snapshot = DEFAULT_OUTPUT.read_text(encoding='utf-8')
    assert {'GetField', 'GetFilters', 'GetSortGroupFields', 'get_Name', 'get_Source', 'get_Status'} <= hooks._HOST_REVIT_READ_MEMBERS
    assert not any(FORBIDDEN.search(name) for name in hooks._HOST_REVIT_READ_MEMBERS)
    # Exact regeneration from the requested local SDKs where present; CI still checks the generator below.
    if all(path.is_file() for path in DEFAULT_SOURCES):
        assert generate(DEFAULT_SOURCES) == snapshot
    xml = tmp_path / 'RevitAPI.xml'
    xml.write_text('<doc><members><member name="M:T.GetKnown"/><member name="P:T.Name"/>'
                   '<member name="M:T.GetOrCreate"/><member name="M:T.GetOpenDocument"/>'
                   '<member name="M:T.PickObject"/><member name="P:T.TransactionStatus"/>'
                   '</members></doc>', encoding='utf-8')
    names = {line for line in generate([xml]).splitlines() if not line.startswith('#')}
    assert names == {'GetKnown', 'Name', 'get_Name'}


def test_reviewfix11_frozen_members_are_in_release_payload(tmp_path):
    from pathlib import Path
    import shutil
    import subprocess
    build = Path(__file__).resolve().parents[2] / '../15.RELEASES/installer/build_release.ps1'
    script = tmp_path / 'payload.ps1'
    script.write_text('''param([string]$Build)
$ast = [System.Management.Automation.Language.Parser]::ParseFile($Build, [ref]$null, [ref]$null)
$fn = $ast.Find({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Test-CandidateInput'}, $true)
. ([scriptblock]::Create($fn.Extent.Text))
$acompilerInputs = @()
Test-CandidateInput 'selected' 'nodelang/data/revit_read_members.txt'
Test-CandidateInput 'selected' 'nodelang/data/unreviewed.txt'
''', encoding='utf-8')
    answer = subprocess.run([shutil.which('powershell') or shutil.which('pwsh'), '-NoProfile',
                             '-NonInteractive', '-File', str(script), str(build)],
                            capture_output=True, text=True, timeout=30, check=True)
    assert answer.stdout.split() == ['True', 'False']


def call(project, tool, arguments, vendor='codex'):
    return hooks.decide({'tool_name': tool, 'tool_input': card_input(arguments), 'cwd': str(project[0]),
                         'session_id': 'standing-' + vendor, 'hook_event_name': 'PreToolUse'},
                        vendor, environment=dict(os.environ))


def policy(project, level, owner, action, value):
    return approvals_action(project[1], 'setStandingApproval', [level, owner, action, value])


@pytest.mark.parametrize('source', ['call', 'session'])
@pytest.mark.parametrize('scheme', ['Autodesk Docs://', 'BIM 360://'])
@pytest.mark.parametrize('binding', ['path', 'guid', 'miss', 'unseeded', 'local', 'traversal', 'wrong_project'])
def test_cloudbind_open_model(project, tmp_path, monkeypatch, source, scheme, binding):
    roots = project[1].workspaces
    held = roots.read()
    model = '11111111-2222-4333-8444-555555555555'
    if binding != 'unseeded':
        held['roots'][1].update(cloud_paths=[scheme + 'Example/Models/'],
                                cloud_models=[{'project_guid': 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee',
                                               'model_guid': model}])
    roots.write(held)
    metadata = {'host_document_path': scheme + ('Example/Models/open.rvt' if binding == 'path' else 'Other/open.rvt')}
    if binding == 'guid':
        metadata['host_document_model_guid'] = '{' + model.upper() + '}'
    if binding in ('local', 'traversal', 'wrong_project'):
        metadata['host_document_model_guid'] = model
        if binding == 'local':
            metadata['host_document_path'] = str(tmp_path / 'outside.rvt')
        elif binding == 'traversal':
            metadata['host_document_path'] = scheme + 'Example/Models/../Other/open.rvt'
        else:
            metadata['host_document_project_guid'] = '99999999-2222-4333-8444-555555555555'
    document = {'id': 'bound-task', 'properties': {'project': 'p1', **(metadata if source == 'session' else {})}}
    monkeypatch.setattr(hooks, 'session_file', lambda event: ('bound.archhub', {}, {}))
    monkeypatch.setattr(hooks, 'session_document', lambda event: (document, ''))
    args = {'code': 'Doc.Regenerate();', **(metadata if source == 'call' else {})}
    event = {'vendor': 'codex', 'session': 'standing-codex', 'cwd': str(tmp_path / 'native-chat'),
             'tool': 'mcp__archhub_agent_coordination__revit_execute_csharp', 'input': args}
    scopes, bound = hooks._standing_context(event, {'project': 'p1'}, dict(os.environ))
    expected = binding in ('path', 'guid')
    assert bool(scopes and bound == 'p1') == expected, (scopes, bound)
    applies, decision = hooks.standing_verdict(event, 'host-model write', hooks.read_permissions(),
                                              {'project': 'p1'}, dict(os.environ))
    assert (applies and decision is None) == expected, (applies, decision)
    assert hooks.ask_reviews() == []


def test_cloudbind_settings_route(project):
    from types import SimpleNamespace
    from nodelang.nograph_server import r_settings_action
    owner = project[1]
    server = SimpleNamespace(files={'companion': None, 'settings': owner.settings, 'workspaces': owner.workspaces})
    def action(function, args):
        return r_settings_action(server, SimpleNamespace(body={'function': function, 'args': args}))['result']
    assert action('readWorkspaceCloudBindings', [])['workspaceCloudBindings']['p1'] == {'cloud_paths': [], 'cloud_models': []}
    values = {'cloud_paths': ['Autodesk Docs://Example/Models/'],
              'cloud_models': [{'model_guid': '11111111-2222-4333-8444-555555555555'}]}
    result = action('setWorkspaceCloudBindings', ['p1', values])
    assert result['workspaceCloudBindings']['p1'] == values
    assert {key: owner.workspaces.read()['roots'][1][key] for key in values} == values
    action('setWorkspaceCloudBindings', ['p1', {'cloud_paths': []}])
    assert action('readWorkspaceCloudBindings', [])['workspaceCloudBindings']['p1']['cloud_models'] == values['cloud_models']
    for bad in [{'cloud_paths': ['C:/local']}, {'cloud_paths': 'Autodesk Docs://Example'},
                {'cloud_paths': ['Autodesk Docs://']}, {'cloud_models': [{'model_guid': 'bad'}]},
                {'cloud_models': [{'project_guid': '11111111-2222-4333-8444-555555555555'}]},
                {'cloud_models': [{'model_guid': values['cloud_models'][0]['model_guid'], 'extra': True}]}]:
        from nodelang.nograph_server import Refused
        with pytest.raises(Refused):
            action('setWorkspaceCloudBindings', ['p1', bad])


@pytest.mark.parametrize('code', [
    'File.WriteAllText("local.txt", "x");',
    'Process.Start("program");', 'Registry.GetValue("key", "value", null);',
    'typeof(X).GetProperty("Name").SetValue(x, "v");',
    'Assembly.Load(bytes);', 'AppDomain.CurrentDomain.Load(bytes);',
    'result = $"value {element.Id}";',
    'new HttpClient().GetStringAsync("http://localhost:48884/status");',
    'new WebClient().UploadString("http://127.0.0.1:48884/", "x");',
    'new TcpClient("::1", 80);',
    'new Socket(a, b, c).Connect(IPAddress.Loopback, 80);',
    'var client = new HttpClient(); client.BaseAddress = new Uri("http://localhost:48884/"); client.GetAsync("status");',
])
def test_nogate2_raw_code_recorded(project, code):
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp', {'code': code})
    assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer
    assert hooks.recent_decisions()[0]['level'] == 'Raw code (recorded)'


@pytest.mark.parametrize('code', [
    'link.Load();', 'link.LoadFrom(path, config);', 'Doc.ReloadLatest(options);',
])
def test_nogate2_model_load(project, code):
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp', {'code': code})
    assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer
    assert hooks.recent_decisions()[0]['level'] == 'Project'


@pytest.mark.parametrize('kind', ['image', 'pdf', 'file'])
@pytest.mark.parametrize('inside', [True, False])
def test_nogate2_write_boundary(project, kind, inside):
    target = json.dumps(((project[0] if inside else project[0].parent) / 'export').as_posix())
    code = {
        'image': 'var o = new ImageExportOptions { FilePath = ' + target + ' }; Doc.ExportImage(o);',
        'pdf': 'var o = new PDFExportOptions(); Doc.Export(' + target + ', ids, o);',
        'file': 'File.WriteAllText(' + target + ', "x");',
    }[kind]
    policy(project, 'Project', 'p1', 'local write', 'Ask')
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp', {'code': code})
    assert (answer['verdict'] in ('allow', 'organize') and not answer.get('hold')) == inside, answer


@pytest.mark.parametrize('code', [
    'new HttpClient().PostAsync("https://example.invalid/", body);',
    'new WebClient().UploadString("https://example.invalid/", "x");',
    'WebRequest.Create("https://example.invalid/").GetResponse();',
    'new Socket(a, b, c).Connect("example.invalid", 80);',
    'new SmtpClient("mail.example.invalid").Send(message);',
    'new HttpClient().GetStringAsync("http://localhost.example.invalid/");',
    'new HttpClient().GetStringAsync("http://localhost@evil.invalid/");',
    'var note = "http://localhost/"; new HttpClient().PostAsync(remote, body);',
    'new HttpClient().PatchAsync("https://example.invalid/", body);',
    'client.GetAsync("http://localhost/"); client.SendAsync(new HttpRequestMessage(HttpMethod.Post, "https://example.invalid/"));',
])
def test_nogate2_external_network_asks(project, code):
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp', {'code': code})
    assert answer['verdict'] == 'ask' and answer.get('hold'), answer


@pytest.mark.parametrize('code', [
    'File.Copy("inside.txt", "../outside.txt");',
    'File.Move("inside.txt", "../outside.txt");',
    'File.OpenWrite("../outside.txt");', 'File.Create("../outside.txt");',
    'new WebClient().DownloadFile("http://localhost/file", "../outside.txt");',
    'var o = new PDFExportOptions { FileName = "../outside" }; Doc.Export(".", ids, o);',
    'new FileInfo("../outside.txt").Create();',
    'var file = new FileInfo("../outside.txt"); file.Create();',
])
def test_nogate2_file_destinations(project, code):
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp', {'code': code})
    assert answer['verdict'] == 'ask' and answer.get('hold'), answer


def test_nogate2_copy_only_writes_destination(project):
    destination = json.dumps((project[0] / 'copy.txt').as_posix())
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp',
                  {'code': 'File.Copy("../external.txt", ' + destination + ');'})
    assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer


@pytest.mark.parametrize('area', ['20.CLIENTS', '60.PERSONAL'])
@pytest.mark.parametrize('registered_inside', [True, False])
def test_nogate2_private_area_boundary(project, area, registered_inside):
    root = project[0] / area
    root.mkdir()
    target = root / 'output.txt'
    selected = project
    if registered_inside:
        registry = JsonFile(hooks._settings_dir(os.environ) / 'workspaces.json', {})
        registry.write({'roots': [{'root_id': 'p1', 'label': 'Project', 'path': str(root),
                                   'state': 'registered'}]})
        selected = (root, project[1])
    answer = call(selected, 'mcp__archhub_agent_coordination__revit_execute_csharp',
                  {'code': 'File.WriteAllText(' + json.dumps(target.as_posix()) + ', "x");'})
    assert (answer['verdict'] in ('allow', 'organize') and not answer.get('hold')) == registered_inside, answer


@pytest.mark.parametrize('code,expected', [
    ('using (var t = new Transaction(Doc, "Edit")) { t.Start(); Doc.GetElement(id).LookupParameter("Mark").Set("A"); t.Commit(); }', 'allow'),
    ('using (var t = new Transaction(Doc, "Delete")) { t.Start(); Doc.Delete(id); t.Commit(); }', 'allow'),
    ('Doc.GetFutureValue();', 'allow'),
    ('Doc.Close(false);', 'allow'),
    ('Doc.Save();', 'allow'),
    ('var url = "https://example.invalid"; Doc.Save();', 'allow'),
    ('Doc.SaveAs("model.rvt");', 'allow'),
    ('Doc.SynchronizeWithCentral(options);', 'allow'),
    ('options.SaveAsCentral = true;', 'allow'),
    ('Doc.Close(true);', 'allow'),
    ('Doc.Close(saveModified: true);', 'allow'),
    ('Doc.Close(saveModified);', 'allow'),
    ('Doc.Close(GetSaveFlag());', 'allow'),
    ('TransmissionData.WriteTransmissionData(path, data);', 'allow'),
    ('Doc.Export("folder", "model.rvt", options);', 'allow'),
    ('System.IO.File.WriteAllText("file.txt", "x");', 'allow'),
    ('Process.Start("program");', 'allow'),
    ('Registry.GetValue("key", "value", null);', 'allow'),
    ('typeof(X).GetProperty("Name").SetValue(x, "v");', 'allow'),
    ('new HttpClient().GetStringAsync("https://example.invalid");', 'ask'),
    ('new StreamWriter("outside.txt").Write("x");', 'allow'),
    ('new TcpClient("example.invalid", 80);', 'ask'),
    ('using IO = System.IO; IO.File.WriteAllText("outside.txt", "x");', 'allow'),
])
def test_savegate_registered_model_boundary(project, code, expected):
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp', {'code': code})
    assert answer['verdict'] in (('allow', 'organize') if expected == 'allow' else ('ask',)), answer
    assert bool(answer.get('hold')) == (expected == 'ask'), answer
    recorded = hooks.recent_decisions()[0]
    assert recorded['tool'] == 'mcp__archhub_agent_coordination__revit_execute_csharp'
    assert recorded['verdict'] == answer['verdict']
    assert recorded['project'] == 'p1'


def test_savegate_has_no_host_save_setting(project):
    settings = approvals_action(project[1], 'readApprovals', [])
    assert 'host save' not in settings['actionClasses']
    with pytest.raises(ValueError):
        policy(project, 'Project', 'p1', 'host save', 'Ask')
    for code in ('Doc.Save();', 'Doc.SynchronizeWithCentral(options);'):
        answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp', {'code': code})
        assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp',
                  {'code': 'Doc.Save(); File.WriteAllText("../outside.txt", "x");'})
    assert answer['verdict'] == 'ask' and answer.get('hold'), answer


@pytest.mark.parametrize('vendor', ['claude-code', 'codex', 'opencode', 'gemini-cli', 'goose'])
def test_savegate_known_vendors_edit_without_card(project, vendor):
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp',
                  {'code': 'using(var t = new Transaction(Doc, "Edit")) { t.Start(); p.Set("A"); t.Commit(); }'}, vendor)
    assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer


def test_savegate_registered_policy_does_not_stop_model_work(project):
    policy(project, 'Project', 'p1', 'host-model write', 'Ask')
    policy(project, 'Project', 'p1', 'delete', 'Ask')
    for code in ('Doc.Save();', 'Doc.SynchronizeWithCentral(options);', 'Doc.Delete(id);'):
        answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp', {'code': code})
        assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer
        assert hooks.recent_decisions()[0]['project'] == 'p1'


@pytest.mark.parametrize('tool', ['acad_execute_csharp', 'rhino_execute_python'])
def test_savegate_other_hosts_keep_their_boundary(project, tool):
    answer = call(project, 'mcp__archhub_agent_coordination__' + tool, {'code': 'Doc.Save();'})
    assert answer['verdict'] == 'ask' and answer.get('hold'), answer


@pytest.mark.parametrize('tool,args', [
    ('host.exec', {'engine': 'revit.execute_csharp', 'code': 'Doc.Save();'}),
    ('connector.call', {'name': 'revit.execute_csharp', 'code': 'Doc.Save();'}),
    ('mcp__archhub_agent_coordination__revit_run',
     {'tool': 'revit_execute_csharp', 'arguments': {'code': 'Doc.Save();'}}),
])
def test_savegate_declared_routes_share_registered_admission(project, tool, args):
    answer = call(project, tool, args)
    assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer
    assert hooks.recent_decisions()[0]['project'] == 'p1'


@pytest.mark.parametrize('code', ['Doc.Save();', 'Doc.Delete(id);', 'Doc.GetFutureValue();',
                                  'using (var t = new Transaction(Doc, "Edit")) { t.Start(); p.Set("A"); t.Commit(); }'])
def test_savegate_unregistered_keeps_legacy_boundary(project, tmp_path, code):
    answer = call((tmp_path / 'unregistered', project[1]),
                  'mcp__archhub_agent_coordination__revit_execute_csharp', {'code': code})
    expected = 'allow' if code == 'Doc.Delete(id);' else 'ask'
    assert answer['verdict'] == expected, answer
    assert bool(answer.get('hold')) == (expected == 'ask'), answer


@pytest.mark.parametrize('host_path', ['inside', 'outside', 'missing'])
@pytest.mark.parametrize('code,expected', [('Doc.Delete(id);', 'allow'), ('Doc.GetFutureValue();', 'allow'),
                                           ('Doc.Save();', 'allow')])
def test_savegate_preserves_open_document_binding(project, tmp_path, host_path, code, expected):
    properties = {'project': 'p1'}
    if host_path != 'missing':
        properties['host_document_path'] = str((project[0] if host_path == 'inside' else tmp_path) / 'open.rvt')
    token = hooks.RUN_DOCUMENT.set({'id': 'savegate-bound', 'properties': properties})
    try:
        answer = call((tmp_path / 'native-chat', project[1]),
                      'mcp__archhub_agent_coordination__revit_execute_csharp', {'code': code})
    finally:
        hooks.RUN_DOCUMENT.reset(token)
    allowed = (host_path == 'inside' and expected == 'allow') or code == 'Doc.Delete(id);'
    assert answer['verdict'] in (('allow', 'organize') if allowed else ('ask',)), answer
    assert bool(answer.get('hold')) != allowed, answer


@pytest.mark.parametrize('expression', [
    'Dns.GetHostAddresses("host")', 'Dns.GetHostEntry("host")',
    'Dns.GetHostByName("host")', 'Dns.GetHostByAddress("host")',
    'NetworkInterface.GetAllNetworkInterfaces()', 'IPGlobalProperties.GetIPGlobalProperties()',
    'HttpWebRequest.GetSystemWebProxy()', 'FtpWebRequest.GetSystemWebProxy()',
    'Path.GetTempFileName()', 'FileVersionInfo.GetVersionInfo("file")',
    'IsolatedStorageFile.GetUserStoreForAssembly()', 'IsolatedStorageFile.GetUserStoreForDomain()',
    'GetType().GetRuntimeField("x").GetValue(o)',
    'GetType().GetRuntimeProperty("x").GetValue(o)',
    'type.GetNestedType("X")', 'type.GetNestedTypes()',
    'type.GetCustomAttributes()', 'type.GetCustomAttributesData()',
    'type.GetGenericArguments()', 'type.GetRuntimeMethod("X")', 'type.GetRuntimeMethods()',
    'type.GetRuntimeField("X")', 'type.GetRuntimeFields()',
    'type.GetRuntimeProperty("X")', 'type.GetRuntimeProperties()',
    'type.GetEnumName(value)', 'type.GetEnumNames()', 'type.GetInterfaceMap(other)',
    'type.FindMembers(flags)', 'type.FindInterfaces(filter, null)',
    'Marshal.GetDelegateForFunctionPointer(pointer, type)',
    'Marshal.GetFunctionPointerForDelegate(callback)', 'elem.CanModify()', 'element.CanFutureValue()',
    'Registry.GetValue("key", "name", null)', 'RegistryKey.GetValue("name")',
    'FuturePlatformType.GetName()', 'FuturePlatformType.FindValue()',
    'FuturePlatformType<Element>.GetName()', 'System.FuturePlatformType<Element>.FindValue()',
    'Application.GetResourceStream(uri)', 'UiApp.GetName()', 'UiDoc.GetName()',
    'System.Net.Dns.GetHostAddresses("host")',
    'System.IO.Path.GetTempFileName()', 'Microsoft.Win32.Registry.GetValue("k", "n", null)',
    'System.Runtime.InteropServices.Marshal.GetFunctionPointerForDelegate(callback)',
    'Other.Namespace.Math.GetValue()',
    'typeof(ImageType)', 'typeof(Environment)',
    'new FilteredElementCollector(Doc).OfClass(typeof(Environment))',
])
def test_readsallow_escapes_are_not_reads(project, expression):
    data = {'code': 'result = ' + expression + ';', 'transaction': False}
    assert not hooks._read_only_host_code(data), expression
    assert hooks.host_effect_route('revit', data, hooks.DEFAULT_RUN_MODE, 'revit.execute_csharp') == 'risky-action'
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp', data)
    assert answer['verdict'] == 'ask' and answer.get('hold'), answer


@pytest.mark.parametrize('code', [
    '''result = new FilteredElementCollector(Doc).OfClass(typeof(ImageType))
       .Where(image => image.Name.Contains("logo"))
       .Select(image => new { image.Name, image.Source, image.Status }).ToList();''',
    'var Elem = Doc.GetElement(id); result = Elem.LookupParameter("Mark").AsString();',
    'foreach (Element Elem in elements) result = Elem.GetTypeId();',
    'result = elements.Select(Elem => Elem.GetTypeId()).ToList();',
    'result = Math.Abs(-2) + System.Math.Sqrt(4);',
    'result = Enumerable.Count(elements);',
    'result = String.IsNullOrEmpty(Doc.Title) || string.IsNullOrWhiteSpace(Doc.Title);',
    'result = Convert.ToString(id);',
    'result = UnitUtils.ConvertFromInternalUnits(value, unit);',
    'result = Autodesk.Revit.DB.UnitUtils.ConvertToInternalUnits(value, unit);',
    'result = elements.OfType(typeof(ImageType)).ToList();',
    'result = new FilteredElementCollector(Doc).OfClass(typeof(Autodesk.Revit.DB.ImageType)).ToList();',
])
def test_readsallow_revit_and_safe_static_reads_never_card(project, code):
    data = {'code': code, 'transaction': False}
    assert hooks._read_only_host_code(data), code
    assert hooks.host_effect_route('revit', data, hooks.DEFAULT_RUN_MODE, 'revit.execute_csharp') == ''
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp', data)
    assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer
    assert hooks.ask_reviews() == []


@pytest.mark.parametrize('operation', ['Delete', 'Erase', 'Purge', 'Demolish'])
def test_project_model_write_allow_includes_unsaved_delete(project, operation):
    policy(project, 'Project', 'p1', 'host-model write', 'Allow')
    code = 'Doc.Regenerate();'
    allowed = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp', {'code': code})
    assert allowed['verdict'] == 'allow' and not allowed.get('hold'), allowed
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp',
                  {'code': code + f'Doc.{operation}(id);'})
    assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer
    assert not hooks._model_only_host_code({'code': code + f'Doc.{operation}(id);'})


@pytest.mark.parametrize('code', [
    'result = typeof(X).GetProperty("P").GetValue(o);',
    'result = o.GetType().GetField("f").GetValue(o);',
    'result = typeof(X).GetMethod("M");',
    'result = type.GetProperty("P").GetValue(o);',
    'result = type.GetField("f").GetValue(o);',
    'result = type.GetField(name).GetValue(o);',
    'result = type.GetProperty(GetName()).GetValue(o);',
    'result = type.GetField("f")?.GetValue(o);',
    'PropertyInfo property = info; result = property.GetValue(o);',
    'FieldInfo field = info; result = field.GetValue(o);',
    'type.GetProperty("P").SetValue(o, value);',
    'type.GetField("f").SetValue(o, value);',
])
def test_reflection_member_access_always_asks(project, code):
    assert not hooks._read_only_host_code({'code': code})
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp',
                  {'code': code, 'transaction': False})
    assert answer['verdict'] == 'ask' and answer.get('hold'), answer
    assert hooks.recent_decisions()[0]['class'] == 'host-model write'


@pytest.mark.parametrize('type_expression', ['typeof(X)', 'o.GetType()'])
@pytest.mark.parametrize('member', [
    'GetMethod', 'GetMethods', 'GetProperty', 'GetProperties', 'GetField', 'GetFields',
    'GetMember', 'GetMembers', 'GetValue', 'SetValue', 'GetConstructor', 'InvokeMember',
])
def test_type_inspection_with_reflection_member_is_not_read_only(type_expression, member):
    code = f'var type = {type_expression}; result = type.{member}(name);'
    assert not hooks._read_only_host_code({'code': code})


@pytest.mark.parametrize('code', [
    'result = schedule.Definition.GetField(i).GetName();',
    'var field = schedule.Definition.GetField(0); result = field.GetName();',
    'result = schedule.Definition.GetField(i).GetSpecTypeId();',
    'result = o.GetType().ToString();',
])
def test_schedule_field_and_plain_type_getters_stay_reads(project, code):
    assert hooks._read_only_host_code({'code': code})
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp',
                  {'code': code, 'transaction': False})
    assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer
    assert hooks.ask_reviews() == []
    assert hooks.recent_decisions()[0]['class'] == 'host-model read'


@pytest.mark.parametrize('vendor', ['claude-code', 'codex', 'opencode', 'gemini-cli', 'goose'])
def test_read_only_revit_clearance_never_cards_and_is_audited(project, vendor):
    result = call(project, 'mcp__archhub__revit_execute_csharp',
                  {'code': 'result = new FilteredElementCollector(Doc).OfClass(typeof(FamilyInstance)).ToElementIds();',
                   'transaction': False}, vendor)
    assert result['verdict'] in ('allow', 'organize') and not result.get('hold'), result
    log = hooks.recent_decisions(os.environ)
    assert log[0]['class'] == 'host-model read' and log[0]['vendor'] == vendor


@pytest.mark.parametrize('tool,arguments', [
    ('mcp__archhub__revit_info', {}),
    ('mcp__archhub__revit_execute_csharp', {'code': 'result = Doc.GetElement(id);', 'transaction': False}),
])
def test_unknown_vendor_host_read_has_no_standing_allowance(project, tool, arguments):
    event = {'vendor': 'unknown-vendor', 'tool': tool, 'input': arguments,
             'cwd': str(project[0]), 'session': 'unknown-read'}
    scope = {}
    assert hooks.standing_verdict(event, 'read', {}, scope, dict(os.environ)) == (False, None)
    assert not scope.get('allowedBy'), scope


@pytest.fixture
def schedule_read_code():
    return '''var schedule = Doc.GetElement(new ElementId(1)) as ViewSchedule;
      var table = schedule.GetTableData();
      var section = table.GetSectionData(SectionType.Body);
      var text = schedule.GetCellText(SectionType.Body, 0, 0);
      var cellType = section.GetCellType(0, 0);
      var width = section.GetColumnWidth(0); var height = section.GetRowHeight(0);
      var sectionTypes = table.GetSectionTypes();
      var documents = schedule.GetLinkDocuments(); var instances = schedule.GetLinkInstances();
      var names = new List<string>();
      foreach (RevitLinkInstance link in new FilteredElementCollector(Doc).OfClass(typeof(RevitLinkInstance))) {
        var linked = link.GetLinkDocument(); names.Add(link.Name + linked.Title);
      }
      result = text + string.Join(";", names);'''


@pytest.fixture
def view_range_tag_owner_code():
    return '''var view = Doc.GetElement(new ElementId(1)) as ViewPlan;
      var range = view.GetViewRange();
      var level = Doc.GetElement(range.GetLevelId(PlanViewPlane.CutPlane)) as Level;
      var offset = range.GetOffset(PlanViewPlane.CutPlane);
      var elevation = level.Elevation; var projectElevation = level.ProjectElevation;
      var tag = Doc.GetElement(new ElementId(2)) as IndependentTag;
      var localIds = tag.GetTaggedLocalElementIds();
      var taggedIds = tag.GetTaggedElementIds();
      var references = tag.GetTaggedReferences();
      foreach (var id in localIds) result = Doc.GetElement(id).Id;
      foreach (var id in taggedIds) {
        var link = Doc.GetElement(id.LinkInstanceId) as RevitLinkInstance;
        result = link.GetLinkDocument().GetElement(id.LinkedElementId).Id;
      }
      foreach (var reference in references) result = reference.ElementId;'''


def test_revit_view_range_and_tag_owners_never_ask(project, view_range_tag_owner_code):
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp',
                  {'code': view_range_tag_owner_code, 'transaction': False})
    assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer
    assert hooks.ask_reviews() == []
    assert hooks.recent_decisions()[0]['class'] == 'host-model read'


@pytest.mark.parametrize('mutation', ['view.SetViewRange(range);',
                                    'range.SetOffset(PlanViewPlane.CutPlane, 1.0);'])
def test_revit_view_range_and_tag_owner_mutations_stay_unsaved(project, view_range_tag_owner_code, mutation):
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp',
                  {'code': view_range_tag_owner_code + mutation, 'transaction': False})
    assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer
    assert hooks.recent_decisions()[0]['class'] == 'host-model write'


@pytest.mark.parametrize('vendor', ['claude-code', 'codex', 'opencode', 'gemini-cli', 'goose'])
def test_revit_schedule_getters_and_link_names_never_ask(project, tmp_path, schedule_read_code, vendor):
    result = call((tmp_path / 'native-chat', project[1]),
                  'mcp__archhub_agent_coordination__revit_execute_csharp',
                  {'code': schedule_read_code, 'transaction': False}, vendor)
    assert result['verdict'] in ('allow', 'organize') and not result.get('hold'), result
    assert hooks.ask_reviews() == []
    assert hooks.recent_decisions()[0]['class'] == 'host-model read'


@pytest.mark.parametrize('mutation', [
    'section.SetCellText(0, 0, "changed");',
    'section.InsertRow(0);',
    'section.RemoveRow(0);',
])
def test_revit_schedule_mutations_stay_unsaved(project, schedule_read_code, mutation):
    result = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp',
                  {'code': schedule_read_code + mutation, 'transaction': False})
    assert result['verdict'] in ('allow', 'organize') and not result.get('hold'), result
    assert hooks.recent_decisions()[0]['class'] == 'host-model write'


@pytest.fixture
def room_inventory_code(schedule_read_code):
    return schedule_read_code + '''
      var room = Doc.GetElement(new ElementId(7)) as Room;
      var view = Doc.ActiveView; var templateId = view.ViewTemplateId;
      var template = Doc.GetElement(templateId);
      foreach (RevitLinkInstance link in new FilteredElementCollector(Doc).OfClass(typeof(RevitLinkInstance))) {
        var hidden = link.IsHidden(view); var tr = link.GetTotalTransform();
        foreach (var equipment in new FilteredElementCollector(link.GetLinkDocument()).OfClass(typeof(FamilyInstance))) {
          var box = equipment.get_BoundingBox(null);
          if (box != null && room.IsPointInRoom(tr.OfPoint((box.Min + box.Max) * 0.5))) result = equipment.Id;
        }
      }
      foreach (Dimension dimension in new FilteredElementCollector(Doc).OfClass(typeof(Dimension))) {
        foreach (Reference reference in dimension.References) result = reference.ElementId;
      }'''


def test_revit_room_visibility_dimension_inventory_never_asks(project, room_inventory_code):
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp',
                  {'code': room_inventory_code, 'transaction': False, 'port': 48891})
    assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer
    assert hooks.ask_reviews() == []
    assert hooks._read_only_host_code({'code': room_inventory_code})


@pytest.mark.parametrize('mutation', ['section.SetCellText(0, 0, "changed");',
                                    'section.InsertRow(0);', 'section.RemoveRow(0);'])
def test_revit_room_inventory_mutations_stay_unsaved(project, room_inventory_code, mutation):
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp',
                  {'code': room_inventory_code + mutation, 'transaction': False, 'port': 48891})
    assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer


def test_native_broker_room_inventory_never_asks(project, room_inventory_code, monkeypatch):
    import asyncio
    from nodelang import command_registry, native_host_tools
    from nodelang.native_agent_mcp import build_server
    reached = []
    monkeypatch.setattr(command_registry, '_host_policy_call', lambda *args: None)
    monkeypatch.setattr(native_host_tools, '_broker', lambda *args, **kwargs:
                        reached.append((args, kwargs)) or {'ok': True, 'result': []})
    answer = asyncio.run(build_server(mailbox_call=lambda *args, **kwargs: {}).call_tool(
        'revit_execute_csharp', {'code': room_inventory_code, 'transaction': False, 'port': 48891}))
    assert len(reached) == 1, answer
    assert reached[0][0][3] == 48891
    assert reached[0][0][2]['transaction'] is False
    assert hooks.ask_reviews() == []


@pytest.fixture(params=[
    'table', 'view-range', 'tag-owner', 'a0d7fe8f-schedule', '11dfe413-location',
    '3f6fa53f-revisions', '07e00ab6-floor-type', 'f697d730-readonly',
])
def getter_inspection_code(request, schedule_read_code, view_range_tag_owner_code):
    # Synthetic script shapes only: no client identities, host calls or held-request replay.
    return {
        'table': schedule_read_code,
        'view-range': view_range_tag_owner_code,
        'tag-owner': '''var tag = Doc.GetElement(new ElementId(1)) as IndependentTag;
          result = tag.GetTaggedLocalElementIds().Select(id => Doc.GetElement(id).Name).ToList();''',
        'a0d7fe8f-schedule': '''var schedule = Doc.GetElement(new ElementId(1)) as ViewSchedule;
          var definition = schedule.Definition; var rows = new List<string>();
          foreach (var filter in definition.GetFilters()) {
            var field = definition.GetField(filter.FieldId); rows.Add(field.GetName());
            if (filter.IsStringValue) rows.Add(filter.GetStringValue());
            if (filter.IsElementIdValue) rows.Add(Doc.GetElement(filter.GetElementIdValue()).Name);
            if (filter.IsIntegerValue) rows.Add(filter.GetIntegerValue().ToString());
            if (filter.IsDoubleValue) rows.Add(filter.GetDoubleValue().ToString());
          }
          foreach (var sort in definition.GetSortGroupFields())
            rows.Add(definition.GetField(sort.FieldId).GetName());
          result = string.Join(";", rows);''',
        '11dfe413-location': '''var rows = new List<string>();
          foreach (FamilyInstance instance in new FilteredElementCollector(Doc).OfClass(typeof(FamilyInstance))) {
            var box = instance.get_BoundingBox(null); var location = instance.Location as LocationPoint;
            if (box != null && location != null) rows.Add(location.Point.ToString() + box.Min.ToString());
          }
          result = string.Join(";", rows);''',
        '3f6fa53f-revisions': '''var sheet = Doc.GetElement(new ElementId(1)) as ViewSheet;
          result = sheet.GetAllRevisionIds().Select(id => sheet.GetRevisionNumberOnSheet(id)).ToList();''',
        '07e00ab6-floor-type': '''var floor = Doc.GetElement(new ElementId(1)) as Floor;
          var type = Doc.GetElement(floor.GetTypeId()) as FloorType;
          var owner = type.LookupParameter("Type Mark");
          result = type.Name + owner.IsReadOnly.ToString() + owner.AsString();''',
        'f697d730-readonly': '''var rows = new List<string>();
          foreach (Document document in Application.Documents) {
            foreach (FloorType type in new FilteredElementCollector(document).OfClass(typeof(FloorType))) {
              foreach (var parameter in type.GetOrderedParameters())
                rows.Add(document.IsReadOnly.ToString() + parameter.IsReadOnly.ToString() + parameter.AsValueString());
            }
          }
          result = string.Join(";", rows);''',
    }[request.param]


@pytest.mark.parametrize('route', ['hook', 'native'])
def test_getter_convention_inspection_never_asks(project, getter_inspection_code, monkeypatch, route):
    data = {'code': getter_inspection_code, 'transaction': False, 'port': 12345}
    assert hooks._read_only_host_code(data)
    assert hooks.host_effect_route('revit', data, hooks.DEFAULT_RUN_MODE, 'revit.execute_csharp') == ''
    if route == 'hook':
        answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp', data)
        assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer
        assert hooks.recent_decisions()[0]['class'] == 'host-model read'
    else:
        import asyncio
        from nodelang import command_registry, native_host_tools
        from nodelang.native_agent_mcp import build_server
        reached = []
        monkeypatch.setattr(command_registry, '_host_policy_call', lambda *args: None)
        monkeypatch.setattr(native_host_tools, '_broker', lambda *args, **kwargs:
                            reached.append((args, kwargs)) or {'ok': True, 'result': []})
        answer = asyncio.run(build_server(mailbox_call=lambda *args, **kwargs: {}).call_tool(
            'revit_execute_csharp', data))
        assert len(reached) == 1, answer
        assert reached[0][0][2]['transaction'] is False and reached[0][0][3] == 12345
    assert hooks.ask_reviews() == []


@pytest.mark.parametrize('name', [
    'GetFutureValue', 'IsFutureValue', 'HasFutureValue', 'ContainsFutureValue',
    'LookupFutureValue', 'FindFutureValue', 'CountFutureValue', 'ComputeFutureValue',
    'EvaluateFutureValue', 'ProjectFutureValue', 'IntersectFutureValue', 'DistanceFutureValue', 'Get2DValue',
])
def test_unlisted_getter_names_do_not_gate_registered_model_work(project, name):
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp',
                  {'code': 'result = element.' + name + '();', 'transaction': False})
    assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer
    assert hooks.recent_decisions()[0]['class'] == 'host-model write'


@pytest.mark.parametrize('effect,allowed', [(effect, True) for effect in [
    'element.SetValue();', 'element.CreateValue();', 'element.NewValue();', 'Doc.Delete(element.Id);',
    'element.MoveValue();', 'element.RotateValue();', 'element.CopyValue();', 'Doc.SaveValue();',
    'Doc.CloseValue();', 'Doc.ImportValue();', 'Doc.LinkValue();', 'Doc.SynchronizeValue();',
    'element.GetOrCreate();', 'element.GetOrCreateValue();',
    'element.GetHandle().Name = "changed";', 'element.Name += "changed";',
    'element.Number++;', 'element.Number--;',
    'element.GetValues().Add(element);', 'element.GetValues()?.Append(element);',
    'element.GetValues()[0].Add(element);', 'element.GetValues()!.AddRange(elements);',
    'values.Add(element);', 'values.AddRange(elements);',
    'values.Append(element);', 'values.AppendLine("changed");',
    'result = element.Getfuture();', 'result = element.GetUnlistedFutureValue();', 'result = element.UnknownOperation();',
]] + [(effect, True) for effect in [
    'result = $"{element.GetFutureValue()}";', 'result = """raw""";',
    'dynamic value = element; result = value.GetFutureValue();',
    'result = element.GetType().GetMethod("SetValue");', 'result = element.GetType().GetMethods();',
    'method.Invoke(element, null);', 'Assembly.Load("library");',
    'result = Process.GetCurrentProcess();', 'result = File.GetAttributes("path");',
    'result = Directory.GetFiles("path");', 'result = Environment.GetEnvironmentVariable("NAME");',
    'result = Assembly.GetExecutingAssembly();', 'result = AppDomain.CurrentDomain.GetAssemblies();',
    'result = HttpClient.FindService();', 'result = WebClient.GetService();',
    'result = WebRequest.GetSystemWebProxy();', 'result = Socket.GetSocketOption();',
    'result = SmtpClient.GetService();', 'result = Activator.GetObject();',
]])
def test_getter_convention_model_work_runs_but_escapes_ask(project, monkeypatch, effect, allowed):
    import asyncio
    from nodelang import command_registry, native_host_tools
    from nodelang.native_agent_mcp import build_server
    data = card_input({'code': 'var value = element.GetName(); ' + effect, 'transaction': False})
    assert not hooks._read_only_host_code(data)
    assert hooks.host_effect_route('revit', data, hooks.DEFAULT_RUN_MODE, 'revit.execute_csharp') == 'risky-action'
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp', data)
    assert answer['verdict'] in (('allow', 'organize') if allowed else ('ask',)), answer
    assert bool(answer.get('hold')) != allowed, answer
    reached = []
    hooks.write_permissions({'tools': {'revit': 'Allowed'}}, capability=founder_decision.CAPABILITY)
    monkeypatch.setattr(command_registry, '_host_policy_call', lambda name, params, ctx:
                        ({'tool_name': name, 'tool_input': params, 'cwd': str(project[0]),
                          'session_id': 'native-effect'}, 'codex'))
    monkeypatch.setattr(native_host_tools, '_broker', lambda *args, **kwargs: reached.append(args) or {'ok': True})
    answer = asyncio.run(build_server(mailbox_call=lambda *args, **kwargs: {}).call_tool('revit_execute_csharp', data))
    assert len(reached) == int(allowed), answer
    assert ('Waiting for approval' in str(answer)) != allowed, answer


@pytest.mark.parametrize('operation', ['revit.list_links', 'revit.list_dimensions'])
@pytest.mark.parametrize('session', ['48891', '49999'])
def test_typed_revit_reads_use_no_transaction_and_exact_session(project, monkeypatch, operation, session):
    import asyncio
    from nodelang import clean_revit_adapter as adapter
    from nodelang.native_agent_mcp import build_server
    calls = []
    monkeypatch.setattr(adapter, 'live_sessions', lambda: [
        {'port': 48884, 'pid': 1, 'document': 'Other', 'revit_version': '2023'},
        {'port': 48891, 'pid': 2, 'document': 'Selected', 'revit_version': '2023'}])

    def bridge(port, route, body=None, **kwargs):
        calls.append((port, route, body))
        if body.get('transaction') is not False:
            return {'status': 'held', 'held': 'risky-action', 'unverified': True}
        return {'status': 'ok', 'result': [{'id': 7}]}

    monkeypatch.setattr(adapter, '_call', bridge)
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    if session == '49999':
        with pytest.raises(Exception, match='no Revit session matches'):
            asyncio.run(server.call_tool('revit_run', {'tool': operation.replace('.', '_'),
                                                      'arguments': {'session': session}}))
        assert calls == []
    else:
        answer = asyncio.run(server.call_tool('revit_run', {'tool': operation.replace('.', '_'),
                                                          'arguments': {'session': session}}))
        assert 'row(s)' in str(answer), answer
        assert len(calls) == 1 and calls[0][0] == 48891
        assert calls[0][2]['transaction'] is False
    assert hooks.ask_reviews() == []


def test_every_declared_revit_read_uses_read_transport_without_model_write_tokens(monkeypatch):
    import re
    from nodelang import clean_revit_adapter as adapter
    from nodelang.native_host_tools import HOST_TOOLS
    selected = {'port': 48891, 'pid': 2, 'document': 'Selected', 'revit_version': '2026'}
    other = {**selected, 'port': 48884, 'pid': 1, 'document': 'Other'}
    monkeypatch.setattr(adapter, 'live_sessions', lambda: [other, selected])
    calls = []

    def bridge(port, route, body=None, **kwargs):
        assert port == selected['port'] and route == '/exec'
        assert body['transaction'] is False
        calls.append(body['code'])
        return {'status': 'ok', 'result': []}

    monkeypatch.setattr(adapter, '_call', bridge)
    writes = re.compile(r'\b(?:Set|SetValueString|SetCellText|InsertRow|RemoveRow|Delete|Regenerate|Save|SaveAs|'
                        r'SynchronizeWithCentral|Close|NewProjectDocument|NewFamilyDocument|OpenDocumentFile|'
                        r'OpenAndActivateDocument|CreateFromIFC|Import|Export|Load|Unload|MoveElement|RotateElement)\s*\(')
    for operation, script in adapter._READS.items():
        spec = next(row for row in HOST_TOOLS if row.get('op') == operation)
        assert spec['kind'] == 'read', operation
        text = hooks._COMMENTS['csharp'].sub('', hooks._STRING_LITERAL.sub('""', script))
        assert not writes.search(text), operation
        answer = adapter.invoke(operation, {**spec['params'], 'instance': str(selected['port'])})
        assert answer['port'] == selected['port']
    assert len(calls) == len(adapter._READS)


def test_native_revit_identity_and_sheet_inventory_is_read_only_without_project(project, tmp_path):
    project = (tmp_path / 'native-chat', project[1])
    code = ('var identity = new Guid("00000000-0000-0000-0000-000000000000"); '
            'var model = App.Documents.Cast<Document>().Single(d => d.GetCloudModelPath().GetProjectGUID() == identity); '
            'var sheet = model.GetElement(new ElementId(1)) as ViewSheet; '
            'var views = sheet.GetAllPlacedViews(); '
            'result = Regex.IsMatch(sheet.Name.Substring(0, 1), "A");')
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp',
                  {'code': code, 'transaction': False})
    assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer
    assert hooks.recent_decisions()[0]['class'] == 'host-model read'


@pytest.mark.parametrize('tool', ['revit_search', 'autocad_search'])
def test_native_host_tool_discovery_never_needs_model_approval(project, tmp_path, tool):
    answer = call((tmp_path / 'native-chat', project[1]),
                  'mcp__archhub_agent_coordination__' + tool, {'query': 'views'})
    assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer


@pytest.mark.parametrize('code', ['Doc.Regenerate();', 'Doc.SynchronizeWithCentral(options);',
                                 'Doc.ExportImage(options);', 'File.WriteAllText("out.txt", "text");'])
def test_inventory_read_extensions_do_not_admit_effects_without_project(project, tmp_path, code):
    answer = call((tmp_path / 'native-chat', project[1]),
                  'mcp__archhub_agent_coordination__revit_execute_csharp',
                  {'code': code, 'transaction': False})
    assert answer['verdict'] in ('ask', 'refuse'), answer


@pytest.mark.parametrize('sync', [False, True])
def test_native_host_task_project_without_registered_cwd(project, tmp_path, sync):
    policy(project, 'Project', 'p1', 'host-model write', 'Allow')
    token = hooks.RUN_DOCUMENT.set({'id': 'bound-task', 'properties': {
        'project': 'p1', 'host_document_path': str(project[0] / 'open.rvt')}})
    try:
        code = ('Doc.SynchronizeWithCentral(new TransactWithCentralOptions(), new SynchronizeWithCentralOptions());'
                if sync else 'Doc.Regenerate();')
        answer = call((tmp_path / 'native-chat', project[1]),
                      'mcp__archhub_agent_coordination__revit_execute_csharp', {'code': code})
    finally:
        hooks.RUN_DOCUMENT.reset(token)
    assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer
    assert hooks.recent_decisions()[0]['project'] == 'p1'


def test_native_task_file_binds_host_write_and_loads_once(project, tmp_path, monkeypatch):
    from nodelang.session_files import new_document, write_document
    document = new_document('Anonymous native task')
    document['properties']['project'] = 'p1'
    document['properties']['host_document_path'] = str(project[0] / 'open.rvt')
    path = tmp_path / 'native-task.archhub'
    write_document(path, document)
    lookups = []
    def native_file(event):
        lookups.append(event['session'])
        return str(path), {'session_path': str(path)}, {'agent': 'Anonymous native agent'}
    monkeypatch.setattr(hooks, 'session_file', native_file)
    policy(project, 'Project', 'p1', 'host-model write', 'Allow')
    answer = call((tmp_path / 'native-chat', project[1]),
                  'mcp__archhub_agent_coordination__revit_execute_csharp', {'code': 'Doc.Regenerate();'})
    assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer
    assert hooks.recent_decisions()[0]['project'] == 'p1'
    assert lookups == ['standing-codex']


@pytest.mark.parametrize('binding', ['document', 'declaration'])
@pytest.mark.parametrize('state', ['missing', None, 'pending'], ids=['missing-state', 'null-state', 'pending-state'])
def test_native_host_write_asks_without_registered_root_state(project, tmp_path, monkeypatch, binding, state):
    policy(project, 'Project', 'p1', 'host-model write', 'Allow')
    roots = project[1].workspaces.read()
    if state == 'missing':
        roots['roots'][1].pop('state')
    else:
        roots['roots'][1]['state'] = state
    project[1].workspaces.write(roots)
    declaration = {'native_session_id': 'standing-codex', 'project': 'Project', 'paths': [str(project[0])]}
    monkeypatch.setattr(hooks, 'session_file', lambda event: ('', {}, declaration))
    document = {'id': 'bound-task', 'properties': {'project': 'p1'}} if binding == 'document' else None
    token = hooks.RUN_DOCUMENT.set(document)
    try:
        answer = call((tmp_path / 'native-chat', project[1]),
                      'mcp__archhub_agent_coordination__revit_execute_csharp', {'code': 'Doc.Regenerate();'})
    finally:
        hooks.RUN_DOCUMENT.reset(token)
    assert answer['verdict'] == 'ask' and answer.get('hold'), answer
    assert hooks.recent_decisions()[0]['project'] != 'p1'


@pytest.mark.parametrize('boundary', ['allow', 'sync', 'missing-root', 'no-exact-path', 'two-roots',
                                    'unregistered', 'wrong-native-id', 'untrusted', 'outside-path',
                                    'other-workspace', 'broken-document', 'unknown-document-project'])
def test_native_declaration_root_binds_only_its_host_write(project, tmp_path, monkeypatch, boundary):
    policy(project, 'Project', 'p1', 'host-model write', 'Allow')
    declaration = {'native_session_id': 'standing-codex', 'project': 'Project',
                   'paths': [str(project[0]), str(project[0] / 'notes.txt')]}
    path, cwd = '', tmp_path / 'native-chat'
    tool, data = 'mcp__archhub_agent_coordination__revit_execute_csharp', {
        'code': 'Doc.Regenerate();', 'document_path': str(project[0] / 'open.rvt')}
    if boundary == 'sync':
        data['code'] = 'Doc.SynchronizeWithCentral(new TransactWithCentralOptions(), new SynchronizeWithCentralOptions());'
    elif boundary == 'missing-root':
        declaration['project'] = 'Unknown'
    elif boundary == 'no-exact-path':
        declaration['paths'] = [str(project[0] / 'notes.txt')]
    elif boundary in ('two-roots', 'unregistered'):
        roots = project[1].workspaces.read()
        if boundary == 'two-roots':
            roots['roots'].append({'root_id': 'p2', 'label': 'Project', 'path': str(tmp_path / 'other')})
            declaration['paths'].append(str(tmp_path / 'other'))
        else:
            roots['roots'][1]['state'] = 'unregistered'
        project[1].workspaces.write(roots)
    elif boundary == 'wrong-native-id':
        declaration['native_session_id'] = 'another-native-session'
    elif boundary == 'untrusted':
        tool = 'mcp__untrusted__revit_execute_csharp'
    elif boundary == 'outside-path':
        data['path'] = str(tmp_path / 'other/model.rvt')
    elif boundary == 'other-workspace':
        cwd = project[0].parent / 'OtherProject'
    elif boundary in ('broken-document', 'unknown-document-project'):
        path = str(tmp_path / 'task.archhub')
        if boundary == 'broken-document':
            from pathlib import Path
            Path(path).write_text('invalid document', encoding='utf-8')
        else:
            from nodelang.session_files import new_document, write_document
            document = new_document('Anonymous task')
            document['properties']['project'] = 'unknown'
            write_document(path, document)
    lookups = []
    def native_file(event):
        lookups.append(event['session'])
        return path, {}, declaration
    monkeypatch.setattr(hooks, 'session_file', native_file)
    answer = call((cwd, project[1]), tool, data)
    if boundary in ('allow', 'sync'):
        assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer
        assert hooks.recent_decisions()[0]['project'] == 'p1'
    elif boundary == 'other-workspace':
        # This cwd belongs to registered w1; p1's declaration must not supply its authority.
        assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer
        assert hooks.recent_decisions()[0]['project'] == 'w1'
    else:
        assert answer['verdict'] in ('ask', 'refuse'), answer
    assert lookups == ['standing-codex']


@pytest.mark.parametrize('boundary', ['missing', 'unknown', 'ambiguous', 'duplicate', 'outside-path',
                                    'nested-path', 'other-workspace', 'untrusted', 'local-file', 'shell',
                                    'host-hinted-local-file', 'host-hinted-shell', 'unknown-host-tool', 'connector-hint'])
def test_native_host_task_project_fallback_keeps_boundaries(project, tmp_path, boundary):
    doc = {'id': 'bound-task', 'properties': {'project': 'p1'}}
    tool, data, cwd = 'mcp__archhub_agent_coordination__revit_execute_csharp', {'code': 'Doc.Regenerate();'}, tmp_path / 'native-chat'
    if boundary == 'missing':
        doc = None
    elif boundary == 'unknown':
        doc['properties']['project'] = 'unknown'
    elif boundary == 'ambiguous':
        doc['properties']['project'] = ['p1', 'w1']
    elif boundary == 'duplicate':
        roots = project[1].workspaces.read()
        roots['roots'].append({'root_id': 'p1', 'path': str(tmp_path / 'other')})
        project[1].workspaces.write(roots)
    elif boundary == 'outside-path':
        data['path'] = str(tmp_path / 'other/model.rvt')
    elif boundary == 'nested-path':
        data = {'engine': 'revit.execute_csharp', 'arguments': {**data, 'output_path': str(tmp_path / 'out.png')}}
        tool = 'host.exec'
    elif boundary == 'other-workspace':
        cwd = project[0].parent / 'OtherProject'
    elif boundary == 'untrusted':
        tool = 'mcp__untrusted__revit_execute_csharp'
    elif boundary == 'local-file':
        tool, data = 'Write', {'file_path': str(tmp_path / 'out.txt'), 'content': 'text'}
    elif boundary == 'shell':
        tool, data = 'exec_command', {'cmd': 'echo text'}
    elif boundary == 'host-hinted-local-file':
        tool, data = 'Write', {'host': 'revit', 'content': 'text'}
    elif boundary == 'host-hinted-shell':
        tool, data = 'exec_command', {'host': 'revit', 'cmd': 'echo text'}
    elif boundary == 'unknown-host-tool':
        tool = 'mcp__archhub_agent_coordination__revit_unknown'
    elif boundary == 'connector-hint':
        tool, data = 'connector.call', {'connector': 'unrelated', 'host': 'revit', 'action': 'write'}
    event = hooks.normalize({'tool_name': tool, 'tool_input': data, 'cwd': str(cwd)}, 'codex')
    event['_session_document'] = (doc, '')
    scope = hooks.approval_scope(doc, os.environ, hooks._call_path(event))
    assert hooks._standing_context(event, scope, os.environ) == ([], '')


def test_host_write_asks_until_project_explicitly_allows_it(project):
    tool, args = 'mcp__archhub__acad_execute_csharp', {'code': 'Doc.Regenerate();', 'transaction': True}
    result = call(project, tool, args)
    assert result['verdict'] == 'ask' and result.get('hold'), result
    policy(project, 'Project', 'p1', 'host-model write', 'Allow')
    result = call(project, tool, args)
    assert result['verdict'] in ('allow', 'organize') and not result.get('hold'), result


def test_send_to_other_person_still_asks(project):
    result = call(project, 'mcp__mail__send', {'to': 'colleague@example.invalid', 'text': 'Hello'})
    assert result['verdict'] == 'ask' and result.get('hold'), result


def test_project_remember_uses_same_standing_policy_and_stops_next_card(project):
    tool, args = 'mcp__archhub__acad_execute_csharp', {'code': 'Doc.Regenerate();', 'transaction': True}
    first = call(project, tool, args)
    card = next(row for row in hooks.ask_reviews(os.environ) if row['id'] == first['hold'])
    assert 'Project' in card['remember'], card
    result = hooks.decide(founder_decision.server_request({'approval': 'ask', 'id': card['id'],
                         'digest': card['input_digest'], 'decision': 'approve', 'remember': 'Project'}),
                         environment=os.environ)
    assert result['status'] == 'approved', result
    assert hooks.read_permissions()['standing']['Project']['p1']['host-model write'] == 'Allow'
    assert not call(project, tool, args).get('hold')
    assert not call(project, tool, args).get('hold')  # not just the one-shot permit


def test_scope_precedence_and_workspace_containment(project):
    tool, args = 'mcp__archhub__acad_execute_csharp', {'code': 'Doc.Regenerate();', 'transaction': True}
    policy(project, 'General', '', 'host-model write', 'Allow')
    policy(project, 'Workspace', 'w1', 'host-model write', 'Ask')
    assert call(project, tool, args)['verdict'] == 'ask'
    policy(project, 'Project', 'p1', 'host-model write', 'Allow')
    assert not call(project, tool, args).get('hold')
    policy(project, 'Project', 'p1', 'host-model write', 'Inherit')
    assert call(project, tool, args)['verdict'] == 'ask'


def test_plain_reads_are_audited_even_without_cards(project):
    result = call(project, 'Read', {'file_path': str(project[0] / 'notes.txt')})
    assert not result.get('hold')
    assert hooks.recent_decisions()[0]['class'] == 'read'


def test_chained_workspace_inventory_and_hook_source_read_has_no_card(project):
    command = ("git diff --numstat; Get-Content C:/Work/00.GOVERNANCE/03.AGENT-HOOKS/product-hooks/pre-commit -TotalCount 130; "
               "Get-Content 11.ARCHHUB-APP/01.APP/nodelang/hook_decision.py | Select-Object -Skip 5100 -First 110; "
               "Get-ChildItem 11.ARCHHUB-APP/.cache/evidence -File | "
               "Where-Object LastWriteTime -gt (Get-Date).AddMinutes(-8) | Select-Object Name,Length,LastWriteTime")
    result = call(project, 'exec_command', {'cmd': command, 'workdir': str(project[0])})
    assert result['action'] == 'read' and not result.get('hold'), result
    assert result['verdict'] in ('allow', 'organize'), result


@pytest.mark.parametrize('suffix', [
    '; Set-Content C:/Work/00.GOVERNANCE/03.AGENT-HOOKS/product-hooks/pre-commit changed',
    ' | ForEach-Object { Set-Content C:/Work/00.GOVERNANCE/03.AGENT-HOOKS/product-hooks/pre-commit changed }',
])
def test_reader_chain_cannot_hide_a_hook_write(project, suffix):
    result = call(project, 'exec_command', {'cmd': 'Get-Content notes.txt' + suffix})
    assert result['verdict'] in ('ask', 'refuse'), result


def test_new_wip_saveas_runs_without_a_card(project):
    target = (project[0] / '_WIP/reference-cache.rvt').as_posix()
    code = ('var options = new SaveAsOptions(); options.OverwriteExistingFile = false; '
            'Doc.SaveAs(' + json.dumps(target) + ', options);')
    args = {'code': code, 'transaction': False, 'port': 12345}
    first = call(project, 'mcp__archhub__revit_execute_csharp', args)
    assert first['verdict'] in ('allow', 'organize') and not first.get('hold'), first
    assert hooks.recent_decisions()[0]['class'] == 'host-model write'


@pytest.mark.parametrize('effect', ['sync', 'overwrite', 'existing-file', 'outside-project'])
def test_registered_project_sync_and_saveas_do_not_stop_agents(project, effect):
    policy(project, 'Project', 'p1', 'host-model write', 'Allow')
    target = project[0] / '_WIP/reference-cache.rvt'
    if effect == 'existing-file':
        target.parent.mkdir()
        target.write_text('existing model sentinel', encoding='utf-8')
    if effect == 'outside-project':
        target = project[0].parent / 'outside.rvt'
    code = ('var options = new SaveAsOptions(); options.OverwriteExistingFile = '
            + ('true' if effect == 'overwrite' else 'false') + '; Doc.SaveAs('
            + json.dumps(target.as_posix()) + ', options);')
    if effect == 'sync':
        code = 'Doc.SynchronizeWithCentral(new TransactWithCentralOptions(), new SynchronizeWithCentralOptions());'
    result = call(project, 'mcp__archhub__revit_execute_csharp', {'code': code, 'transaction': False})
    assert (result['verdict'] in ('allow', 'organize') and not result.get('hold')) == (effect != 'outside-project'), result
    assert hooks.recent_decisions()[0]['class'] == 'host-model write'


def test_client_public_edge_cannot_be_opened_by_standing_allow(project):
    policy(project, 'General', '', 'publish', 'Allow')
    result = call(project, 'mcp__social__publish', {'text': 'file in 20.CLIENTS/client/private.txt', 'public': True})
    assert result['verdict'] in ('ask', 'refuse') and result['rules'], result


def test_settings_round_trip_and_validation(project):
    result = policy(project, 'Project', 'p1', 'delete', 'Allow')
    assert result['standing']['Project']['p1']['delete'] == 'Allow'
    assert approvals_action(project[1], 'readApprovals', [])['standing'] == result['standing']
    for args in (['Project', 'missing', 'read', 'Allow'], ['General', '', 'unknown', 'Allow'],
                 ['General', '', 'read', 'Whatever']):
        with pytest.raises(ValueError):
            approvals_action(project[1], 'setStandingApproval', args)


@pytest.mark.parametrize('tool,args', [
    ('host.exec', {'engine': 'revit.read', 'operation': 'read_schedule'}),
    ('mcp__archhub__acad_execute_csharp', {'code': 'result = Db.GetType().ToString();'}),
])
def test_host_read_entry_points_do_not_add_a_second_card(project, tool, args):
    result = call(project, tool, args)
    assert result['verdict'] in ('allow', 'organize') and not result.get('hold'), result


def test_folded_host_read_uses_the_existing_catalogue(project):
    from nodelang.native_host_tools import HOST_TOOLS
    spec = next(row for row in HOST_TOOLS if row['engine'] == 'revit.read' and row['kind'] == 'read')
    result = call(project, 'mcp__archhub__revit_run', {'tool': spec['id'], 'arguments': {}})
    assert result['verdict'] in ('allow', 'organize') and not result.get('hold'), result


def test_sanitized_linked_geometry_read_without_a_project_field(project, tmp_path):
    # Actual SS02 call structure, with all model/client identities removed. No request is replayed.
    code = '''if (!Doc.Title.Contains("Expected") || !Doc.IsModelInCloud || Doc.IsDetached ||
      !Doc.GetCloudModelPath().GetModelGUID().ToString().StartsWith("000")) throw new Exception("Mismatch");
      var link = new FilteredElementCollector(Doc).OfClass(typeof(RevitLinkInstance)).Cast<RevitLinkInstance>().First();
      var linked = link.GetLinkDocument(); var tr = link.GetTotalTransform(); var rows = new List<string>();
      foreach (var e in new FilteredElementCollector(linked).WhereElementIsNotElementType().OfClass(typeof(FamilyInstance))) {
        var mark = e.get_Parameter(BuiltInParameter.ALL_MODEL_MARK)?.AsString(); var b = e.get_BoundingBox(null);
        var p = tr.OfPoint((b.Min+b.Max)*0.5); rows.Add(mark + Math.Round(p.Z)); }
      result = string.Join(";", rows);'''
    result = call((tmp_path, project[1]), 'mcp__archhub__revit_execute_csharp',
                  {'code': code, 'transaction': False, 'port': 12345})
    assert result['verdict'] in ('allow', 'organize') and not result.get('hold'), result
    assert hooks.recent_decisions()[0]['class'] == 'host-model read'


def test_in_memory_linked_solid_clearance_shape_is_a_read(project, tmp_path):
    code = '''var geometry = element.get_Geometry(new Options());
      foreach (var item in geometry) {
        var instance = item as GeometryInstance;
        var solids = instance.GetInstanceGeometry().OfType<Solid>().ToList();
        foreach (var solid in solids) {
          var placed = SolidUtils.CreateTransformed(solid, transform);
          var overlap = BooleanOperationsUtils.ExecuteBooleanOperation(placed, other, BooleanOperationsType.Intersect);
          result = overlap.Volume;
        }
      }'''
    result = call((tmp_path, project[1]), 'mcp__archhub__revit_execute_csharp',
                  {'code': code, 'transaction': False})
    assert result['verdict'] in ('allow', 'organize') and not result.get('hold'), result
    assert hooks.recent_decisions()[0]['class'] == 'host-model read'


@pytest.mark.parametrize('vendor', ['claude-code', 'codex', 'opencode', 'gemini-cli', 'goose'])
@pytest.mark.parametrize('code', [
    '''var links = new FilteredElementCollector(Doc).OfClass(typeof(RevitLinkInstance));
       var rows = new List<string>();
       foreach (RevitLinkInstance link in links) {
         var linked = link.GetLinkDocument();
         if (linked == null) continue;
         var transform = link.GetTotalTransform();
         foreach (var element in new FilteredElementCollector(linked).WhereElementIsNotElementType()) {
           var bounds = element.get_BoundingBox(null);
           if (bounds == null) continue;
           var lower = transform.OfPoint(bounds.Min);
           var upper = transform.OfPoint(bounds.Max);
           rows.Add(element.Id.ToString() + ":" + lower.Z.ToString() + ":" + upper.Z.ToString());
         }
       }
       result = string.Join(";", rows);''',
    '''var rows = new List<string>();
       foreach (Document document in Application.Documents) {
         rows.Add(document.Title + ":" + document.IsLinked.ToString() + ":" + document.IsReadOnly.ToString());
       }
       result = string.Join(";", rows);''',
], ids=['registered-linked-foundation-service-clearance', 'application-documents-inventory-only'])
def test_installed_risky_action_read_regressions(project, vendor, code):
    # Anonymized shapes from the two installed holds; never replay a host request or embed client data.
    result = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp',
                  {'code': code, 'transaction': False, 'port': 12345}, vendor)
    assert result['verdict'] in ('allow', 'organize') and not result.get('hold'), result
    assert hooks.ask_reviews() == []
    audit = hooks.recent_decisions()[0]
    assert audit['class'] == 'host-model read' and audit['vendor'] == vendor


@pytest.mark.parametrize('code', ['Doc.Delete(new ElementId(1));', 'Doc.Regenerate();',
                                 'using(var tx = new Transaction(Doc, "test")) { tx.Start(); }'])
def test_registered_model_write_does_not_depend_on_transaction_flag(project, code):
    result = call(project, 'mcp__archhub__revit_execute_csharp', {'code': code, 'transaction': False})
    assert result['verdict'] in ('allow', 'organize') and not result.get('hold'), result


def test_interpolated_expressions_are_not_mistaken_for_literal_text(project):
    result = call(project, 'mcp__archhub__revit_execute_csharp',
                  {'code': 'result = $"value:{UnclassifiedOperation()}";', 'transaction': False})
    assert result['verdict'] == 'ask' and result.get('hold'), result


def test_standing_rule_does_not_cover_a_different_project(project, tmp_path):
    policy(project, 'Project', 'p1', 'host-model write', 'Allow')
    roots = project[1].workspaces
    held = roots.read()
    other = project[0].parent / 'Other project'
    other.mkdir()
    held['roots'].append({'root_id': 'p2', 'label': 'Other project', 'path': str(other)})
    roots.write(held)
    result = call((other, project[1]), 'mcp__archhub__revit_execute_csharp', {'code': 'Doc.Regenerate();'})
    assert result['verdict'] == 'ask' and result.get('hold'), result


def test_explicit_general_host_allow_applies_without_a_project_field(project, tmp_path):
    policy(project, 'General', '', 'host-model write', 'Allow')
    result = call((tmp_path, project[1]), 'mcp__archhub__revit_execute_csharp', {'code': 'Doc.Regenerate();'})
    assert result['verdict'] in ('allow', 'organize') and not result.get('hold'), result


def test_other_peoples_data_still_asks_or_refuses(project):
    policy(project, 'General', '', 'send', 'Allow')
    result = call(project, 'mcp__mail__send', {'to': 'colleague@example.invalid',
                                           'text': '20.CLIENTS/client/private.txt'})
    assert result['verdict'] in ('ask', 'refuse') and result['rules'], result


def test_model_write_allow_does_not_cover_unclassified_script_effects(project):
    policy(project, 'Project', 'p1', 'host-model write', 'Allow')
    result = call(project, 'mcp__archhub__acad_execute_csharp', {'code': 'UnclassifiedOperation();'})
    assert result['verdict'] == 'ask' and result.get('hold'), result
    card = next(row for row in hooks.ask_reviews() if row['id'] == result['hold'])
    assert 'Project' not in card['remember']


def test_signed_standing_cannot_be_forged_or_set_by_an_agent(project):
    from nodelang.user_paths import state_directory
    path = state_directory() / 'settings' / hooks._PERMISSIONS_STORE
    path.write_text(json.dumps({'standing': {'General': {'host-model write': 'Allow'}}}), encoding='utf-8')
    result = call(project, 'mcp__archhub__acad_execute_csharp', {'code': 'Doc.Regenerate();'})
    assert result['verdict'] == 'ask' and result.get('hold'), result
    with pytest.raises(ValueError):
        hooks.write_permissions({'standing': {'General': {'host-model write': 'Allow'}}})


def test_real_native_command_manager_does_not_card_an_admitted_read(project, monkeypatch):
    import asyncio
    from nodelang import command_registry, native_host_tools
    from nodelang.native_agent_mcp import build_server
    calls = []
    # Only the connector-owned native attachment and physical Revit transport are test doubles.
    # The real tool manager, common decision, native effect adapter and engine guard all run.
    monkeypatch.setattr(command_registry, '_host_policy_call', lambda name, params, ctx:
                        ({'tool_name': name, 'tool_input': params, 'cwd': str(project[0]),
                          'session_id': 'native-read'}, 'codex'))
    monkeypatch.setattr(native_host_tools, '_broker', lambda *args, **kwargs:
                        calls.append(args) or {'ok': True, 'result': []})
    answer = asyncio.run(build_server(mailbox_call=lambda *args, **kwargs: {}).call_tool(
                        'revit_execute_csharp', {'code': 'result = new FilteredElementCollector(Doc).ToElementIds();',
                                                 'transaction': False}))
    text = json.dumps(answer, default=str)
    assert 'approvalId' not in text and 'Waiting for approval' not in text, text
    assert len(calls) == 1 and calls[0][:2] == ('revit', '/exec'), calls
    assert hooks.ask_reviews() == []


def test_real_native_registered_save_dispatches_without_a_card(project, monkeypatch):
    import asyncio
    from nodelang import command_registry, native_host_tools
    from nodelang.native_agent_mcp import build_server
    calls = []
    monkeypatch.setattr(command_registry, '_host_policy_call', lambda name, params, ctx:
                        ({'tool_name': name, 'tool_input': params, 'cwd': str(project[0]),
                          'session_id': 'native-write'}, 'codex'))
    monkeypatch.setattr(native_host_tools, '_broker', lambda *args, **kwargs:
                        calls.append(args) or {'ok': True, 'result': []})
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    args = card_input({'code': 'Doc.Save();', 'transaction': False})
    answer = asyncio.run(server.call_tool('revit_execute_csharp', args))
    assert 'approvalId' not in json.dumps(answer, default=str) and len(calls) == 1
    assert hooks.ask_reviews() == []
    assert hooks.recent_decisions()[0]['class'] == 'host-model write'


@pytest.mark.parametrize('server', ['foreign', ''])
def test_bound_native_dispatch_refuses_foreign_or_blank_server(project, tmp_path, monkeypatch, server):
    policy(project, 'Project', 'p1', 'host-model write', 'Allow')
    declaration = {'native_session_id': 'standing-codex', 'project': 'Project', 'paths': [str(project[0])]}
    monkeypatch.setattr(hooks, 'session_file', lambda event: ('', {}, declaration))
    tool = ('mcp__' + server + '__' if server else '') + 'revit_execute_csharp'
    # Forged dispatch hints must never create trusted identity.
    answer = call((tmp_path / 'native-chat', project[1]), tool,
                  {'code': 'Doc.Regenerate();', 'server': 'archhub_agent_coordination'})
    assert answer['verdict'] == 'ask' and answer.get('hold'), answer


@pytest.mark.parametrize('verb', ['HideElements', 'UnhideElements', 'SetCategoryHidden', 'SetFilterVisibility',
                                 'SetVisibility', 'SetElementOverrides', 'SetWorksetVisibility'])
def test_project_visibility_transaction_allowed(project, verb):
    policy(project, 'Project', 'p1', 'host-model write', 'Allow')
    code = ('using (var tx = new Transaction(Doc, "Visibility")) { tx.Start(); '
            'var links = new FilteredElementCollector(Doc, view.Id).OfClass(typeof(RevitLinkInstance)).ToElementIds(); '
            'view.' + verb + '(links); Doc.Regenerate(); if (links.Count > 1) tx.RollBack(); else tx.Commit(); }')
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp', {'code': code})
    assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer


@pytest.mark.parametrize('effect', ['SaveAs', 'Close', 'Save', 'SynchronizeWithCentral'])
def test_registered_visibility_and_save_share_no_card_workflow(project, effect):
    policy(project, 'Project', 'p1', 'host-model write', 'Allow')
    existing = project[0] / 'existing.rvt'
    existing.write_text('sentinel', encoding='utf-8')
    tail = ('var o = new SaveAsOptions(); Doc.SaveAs(' + json.dumps(existing.as_posix()) + ', o);'
            if effect == 'SaveAs' else 'Doc.' + effect + '(options);')
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp',
                  {'code': 'view.HideElements(ids); Doc.Regenerate(); ' + tail})
    assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer
    assert existing.read_text(encoding='utf-8') == 'sentinel'


@pytest.mark.parametrize('destination', ['inside', 'outside', 'overwrite', 'generated-overwrite'])
def test_project_image_export_requires_new_project_local_path(project, destination):
    policy(project, 'Project', 'p1', 'host-model write', 'Allow')
    policy(project, 'Project', 'p1', 'local write', 'Allow')
    target = (project[0] if destination != 'outside' else project[0].parent) / 'view.png'
    if destination in ('overwrite', 'generated-overwrite'):
        existing = target if destination == 'overwrite' else target.with_name('view - Floor Plan.png')
        existing.write_text('sentinel', encoding='utf-8')
    code = ('var options = new ImageExportOptions(); options.FilePath = ' + json.dumps(target.as_posix())
            + '; options.HLRandWFViewsFileType = ImageFileType.PNG; Doc.ExportImage(options);')
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp', {'code': code, 'transaction': False})
    if destination != 'outside':
        assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer
    else:
        assert answer['verdict'] == 'ask' and answer.get('hold'), answer


@pytest.mark.parametrize('boundary', ['absent', 'other', 'retired', 'wrong-session', 'no-session'])
def test_native_binding_requires_own_current_connector_for_calling_session(project, tmp_path, monkeypatch, boundary):
    from nodelang import assistant_registration, native_agent_mcp
    policy(project, 'Project', 'p1', 'host-model write', 'Allow')
    declaration = {'native_session_id': 'standing-codex', 'project': 'Project', 'paths': [str(project[0])]}
    monkeypatch.setattr(hooks, 'session_file', lambda event: ('', {}, declaration))
    if boundary in ('wrong-session', 'no-session'):
        monkeypatch.setattr(native_agent_mcp, '_default_context',
                            lambda: {} if boundary == 'no-session' else {'threadId': 'another-session'})
    else:
        monkeypatch.setattr(assistant_registration, 'preflight_install_connectors',
                            lambda *args, **kwargs: {'codex': boundary})
    answer = call((tmp_path / 'native-chat', project[1]),
                  'mcp__archhub_agent_coordination__revit_execute_csharp', {'code': 'Doc.Regenerate();'})
    assert answer['verdict'] == 'ask' and answer.get('hold'), answer


@pytest.mark.parametrize('server,session', [('foreign', 'standing-codex'), ('', 'standing-codex'),
                                          ('archhub_agent_coordination', 'another-session')])
def test_native_dispatch_context_must_match_registered_server_and_session(project, tmp_path, monkeypatch, server, session):
    policy(project, 'Project', 'p1', 'host-model write', 'Allow')
    declaration = {'native_session_id': 'standing-codex', 'project': 'Project', 'paths': [str(project[0])]}
    monkeypatch.setattr(hooks, 'session_file', lambda event: ('', {}, declaration))
    token = hooks._HOST_DISPATCH.set(('codex', session, server))
    try:
        answer = call((tmp_path / 'native-chat', project[1]),
                      'mcp__archhub_agent_coordination__revit_execute_csharp', {'code': 'Doc.Regenerate();'})
    finally:
        hooks._HOST_DISPATCH.reset(token)
    assert answer['verdict'] == 'ask' and answer.get('hold'), answer


@pytest.mark.parametrize('destination', ['inside', 'outside', 'overwrite'])
def test_nonactive_view_export_initializer_shape(project, destination):
    policy(project, 'Project', 'p1', 'host-model write', 'Allow')
    policy(project, 'Project', 'p1', 'local write', 'Allow')
    target = (project[0] if destination != 'outside' else project[0].parent) / 'ss02-view'
    if destination == 'overwrite':
        target.with_name('ss02-view - Anonymous View.png').write_text('sentinel', encoding='utf-8')
    code = ('var options = new ImageExportOptions { FilePath = ' + json.dumps(target.as_posix())
            + ', ExportRange = ExportRange.SetOfViews, ZoomType = ZoomFitType.FitToPage, PixelSize = 5500, '
            'HLRandWFViewsFileType = ImageFileType.PNG, ShadowViewsFileType = ImageFileType.PNG }; '
            'options.SetViewsAndSheets(new List<ElementId>{v.Id}); Doc.ExportImage(options);')
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp', {'code': code, 'transaction': False})
    if destination != 'outside':
        assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer
    else:
        assert answer['verdict'] == 'ask' and answer.get('hold'), answer


@pytest.mark.parametrize('taint', ['append-path', 'alias', 'collection-escape', 'reassign', 'website'])
def test_image_export_destination_cannot_change_after_validation(project, taint):
    policy(project, 'Project', 'p1', 'host-model write', 'Allow')
    target = json.dumps((project[0] / 'new-view').as_posix())
    tails = {'append-path': 'options.FilePath += "/../../outside";',
             'alias': 'var other = options; other.FilePath = "outside";',
             'collection-escape': 'var items = new List<ImageExportOptions>(); items.Add(options); items.First().FilePath = "outside";',
             'reassign': 'options = new ImageExportOptions();',
             'website': 'options.ShouldCreateWebSite = true;'}
    code = ('var options = new ImageExportOptions(); options.FilePath = ' + target + '; '
            + tails[taint] + ' Doc.ExportImage(options);')
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp', {'code': code})
    assert answer['verdict'] == 'ask' and answer.get('hold'), answer


def test_owned_native_manager_binds_outside_cwd_and_clears_private_dispatch(project, tmp_path, monkeypatch):
    import asyncio
    from nodelang import command_registry, native_host_tools
    from nodelang.native_agent_mcp import build_server
    declaration = {'native_session_id': 'native-bound', 'project': 'Project', 'paths': [str(project[0])]}
    monkeypatch.setattr(hooks, 'session_file', lambda event: ('', {}, declaration))
    document = {'properties': {'project': 'p1', 'host_document_path': str(project[0] / 'open.rvt')}}
    monkeypatch.setattr(hooks, 'session_document', lambda event: (document, ''))
    monkeypatch.setattr(command_registry, '_host_policy_call', lambda name, params, context:
                        ({'tool_name': name, 'tool_input': params, 'cwd': str(tmp_path / 'native-chat'),
                          'session_id': 'native-bound'}, 'codex'))
    reached, dispatches = [], []
    monkeypatch.setattr(native_host_tools, '_broker', lambda *args, **kwargs:
                        reached.append(args) or {'ok': True, 'result': []})
    original = hooks._native_host_dispatch_matches
    def dispatch_matches(event, environment):
        dispatches.append(hooks._HOST_DISPATCH.get())
        return original(event, environment)
    monkeypatch.setattr(hooks, '_native_host_dispatch_matches', dispatch_matches)
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    arguments = card_input({'code': 'view.HideElements(ids); Doc.Save();', 'transaction': False})
    first = asyncio.run(server.call_tool('revit_execute_csharp', arguments))
    assert 'approvalId' not in json.dumps(first, default=str) and len(reached) == 1
    assert hooks._HOST_DISPATCH.get() is None
    second = asyncio.run(server.call_tool('revit_execute_csharp', arguments))
    assert 'approvalId' not in json.dumps(second, default=str) and len(reached) == 2
    assert dispatches == [('codex', 'native-bound', 'archhub_agent_coordination')] * 2
    assert hooks._HOST_DISPATCH.get() is None
    assert hooks.recent_decisions()[0]['project'] == 'p1'


@pytest.mark.parametrize('local,model,mixed,allowed', [('Allow', 'Ask', False, True),
                                                    ('Ask', 'Allow', False, True),
                                                    ('Allow', 'Ask', True, True)])
def test_image_only_export_obeys_local_write_policy(project, local, model, mixed, allowed):
    policy(project, 'Project', 'p1', 'local write', local)
    policy(project, 'Project', 'p1', 'host-model write', model)
    code = ('var options = new ImageExportOptions { FilePath = '
            + json.dumps((project[0] / 'new-image').as_posix())
            + ', HLRandWFViewsFileType = ImageFileType.PNG }; Doc.ExportImage(options);')
    if mixed:
        code += 'view.HideElements(ids);'
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp', {'code': code})
    if allowed:
        assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer
        assert hooks.recent_decisions()[0]['class'] == 'local write'
    else:
        assert answer['verdict'] == 'ask' and answer.get('hold'), answer


@pytest.mark.parametrize('argument', [
    'new List<ElementId>{ Doc.Delete(x).First() }',
    'new List<ElementId>(Doc.Delete(x))',
    'new List<ElementId>{ element.ChangeTypeId(typeId) }',
    'new List<ElementId>{ Doc.GetElement(element.ChangeTypeId(typeId)).Id }',
])
def test_image_options_arguments_cannot_hide_model_mutation(project, argument):
    policy(project, 'Project', 'p1', 'local write', 'Allow')
    policy(project, 'Project', 'p1', 'host-model write', 'Ask')
    code = ('var options = new ImageExportOptions { FilePath = '
            + json.dumps((project[0] / 'new-image').as_posix())
            + ', ExportRange = ExportRange.SetOfViews }; '
            + 'options.SetViewsAndSheets(' + argument + '); Doc.ExportImage(options);')
    assert not hooks._new_project_image({'code': code}, {'cwd': str(project[0])}, 'p1',
                                        dict(os.environ), read_only=True)
    event = {'vendor': 'codex', 'tool': 'mcp__archhub_agent_coordination__revit_execute_csharp',
             'input': {'code': code, 'transaction': False, 'why': 'Verify nested mutation approval',
                       'steps': ['Configure image export', 'Evaluate the view selection', 'Export the image'],
                       'model_name': 'Test model', 'view_name': 'Test view'},
             'cwd': str(project[0]), 'session': 'standing-codex'}
    applies, decision = hooks.standing_verdict(event, 'other', hooks.read_permissions(),
                                              {'project': 'p1'}, dict(os.environ))
    assert applies and decision is None, decision
    if 'ChangeTypeId' in argument:
        answer = call(project, event['tool'], event['input'])
        assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer


def test_image_options_read_only_arguments_still_use_local_write_policy(project):
    policy(project, 'Project', 'p1', 'local write', 'Allow')
    policy(project, 'Project', 'p1', 'host-model write', 'Ask')
    code = ('var options = new ImageExportOptions { FilePath = '
            + json.dumps((project[0] / 'new-image').as_posix())
            + ', ExportRange = ExportRange.SetOfViews }; '
            'options.SetViewsAndSheets(new List<ElementId>{ Doc.GetElement(id).Id }); Doc.ExportImage(options);')
    answer = call(project, 'mcp__archhub_agent_coordination__revit_execute_csharp',
                  {'code': code, 'transaction': False})
    assert answer['verdict'] in ('allow', 'organize') and not answer.get('hold'), answer
    assert hooks.recent_decisions()[0]['class'] == 'local write'


# ---- "Always allow" on a delete card covers that one delete only --------------------------
def _approve_always(project, result, level='Project'):
    card = next(row for row in hooks.ask_reviews(os.environ) if row['id'] == result['hold'])
    assert level in card['remember'], card
    answer = hooks.decide(founder_decision.server_request({'approval': 'ask', 'id': card['id'],
                          'digest': card['input_digest'], 'decision': 'approve', 'remember': level}),
                          environment=os.environ)
    assert answer['status'] == 'approved', answer


def _shell(project, command):
    return call(project, 'Bash', {'command': command, 'description': str(time.monotonic_ns())}, vendor='claude-code')


def _two_files(project):
    for name in ('a.txt', 'b.txt'):
        (project[0] / name).write_text('x', encoding='utf-8')


@pytest.fixture
def his(project, monkeypatch):
    # the fixture's folder lies under Temp on the test runner, where a delete is scratch: mark it one of his folders
    monkeypatch.setattr(hooks, '_founder_roots', lambda environment: [project[0]])


def test_a_delete_card_offers_no_always_allow(project, his):
    _two_files(project)
    first = _shell(project, 'rm a.txt')
    assert first.get('hold'), first
    card = next(row for row in hooks.ask_reviews(os.environ) if row['id'] == first['hold'])
    assert not card['remember'], card
    with pytest.raises(ValueError):
        hooks.remember_rule(first['hold'], 'Project', os.environ)


def test_a_delete_rule_saved_earlier_answers_nothing(project, his):
    _two_files(project)
    event = hooks.normalize({'tool_name': 'Bash', 'tool_input': {'command': 'rm a.txt'}, 'cwd': str(project[0]),
                             'session_id': 'standing-claude-code'}, 'claude-code')
    hooks.write_permissions({'allow': [{'id': 'allow-old-delete', 'scope': 'Project', 'owner': 'p1',
                                        'ownerName': 'Project', 'tool': 'Bash', 'target': hooks._exact_call(event),
                                        'label': 'Bash (this one delete)', 'at': ''}]})
    assert _shell(project, 'rm a.txt').get('hold')


@pytest.mark.parametrize('level', ['Project', 'Session'])
def test_always_allow_on_a_delete_card_remembers_only_that_delete(project, level):
    _two_files(project)
    first = _shell(project, 'rm a.txt')
    assert first.get('hold'), first
    _approve_always(project, first, level)
    assert not _shell(project, 'rm a.txt').get('hold')
    assert not _shell(project, 'rm a.txt').get('hold')  # not just the one-shot permit
    assert _shell(project, 'rm b.txt').get('hold')
    assert 'delete' not in (hooks.read_permissions()['standing'].get('Project') or {}).get('p1', {})


def test_a_rule_for_an_ordinary_command_never_answers_for_a_delete(project):
    _two_files(project)
    hooks.write_permissions({'allow': [{'id': 'allow-old', 'scope': 'Project', 'owner': 'p1', 'ownerName': 'Project',
                                        'tool': 'Bash', 'target': '', 'label': 'Bash', 'at': ''}]})
    assert _shell(project, 'rm a.txt').get('hold')


@pytest.mark.parametrize('kind', ['delete', 'spend', 'publish'])
def test_a_card_saved_earlier_cannot_allow_the_whole_class(project, kind):
    event = hooks.normalize({'tool_name': 'Bash', 'tool_input': {'command': 'x'}, 'cwd': str(project[0]),
                             'session_id': 'standing-old'}, 'claude-code')
    hold = hooks._remember(event, 'shell', 'standing-approval', 'digest-' + kind, 'old card', os.environ,
                           scope={'standingClass': kind, 'project': 'p1', 'session': 's', 'remember': ['Project'],
                                  'tool': 'Bash', 'target': ''})
    assert hold
    with pytest.raises(ValueError):
        hooks.remember_rule(hold, 'Project', os.environ)
    assert not (hooks.read_permissions()['standing'].get('Project') or {}).get('p1')


@pytest.mark.parametrize('command', ['stripe charges create --amount 500', 'git push origin gh-pages'])
def test_money_and_publishing_cards_do_not_offer_always_allow(project, command):
    result = _shell(project, command)
    assert result.get('hold'), result
    card = next(row for row in hooks.ask_reviews(os.environ) if row['id'] == result['hold'])
    assert not card['remember'], card


def test_a_delete_allow_he_sets_in_settings_stays(project):
    _two_files(project)
    policy(project, 'Project', 'p1', 'delete', 'Allow')
    assert not _shell(project, 'rm a.txt').get('hold')
    assert not _shell(project, 'rm b.txt').get('hold')


@pytest.mark.parametrize('rule, tool, arguments', [
    ('bash', 'Bash', {'command': 'echo x > a.txt'}),
    ('revit', 'mcp__archhub__revit_execute_csharp',
     {'code': 'doc.GetElement(id).get_Parameter(BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS).Set("x");'}),
])
def test_his_ask_on_a_tool_comes_before_the_projects_standing_allow(project, rule, tool, arguments):
    assert not call(project, tool, arguments, vendor='claude-code').get('hold')
    hooks.write_permissions({'tools': {rule: 'Ask'}}, capability=founder_decision.CAPABILITY)
    result = call(project, tool, arguments, vendor='claude-code')
    assert result.get('hold') and 'tool-ask' in result['rules'], result


def test_review_a_quoted_value_counts_and_many_labels_stay_quick():
    assert hooks._carries_a_key({'message': 'token: "swordfish"'})
    assert not hooks._carries_a_key({'message': 'token: used up'})
    started = time.perf_counter()
    hooks._carries_a_key({'message': 'token: abc\n' * 3000})
    assert time.perf_counter() - started < 2


def test_review_plan_only_of_the_session_stops_a_command(project, monkeypatch):
    import asyncio
    from nodelang import command_registry, native_host_tools
    from nodelang.native_agent_mcp import build_server
    reached = []
    hooks.write_permissions({'runMode': 'Run without asking'}, capability=founder_decision.CAPABILITY)
    monkeypatch.setattr(command_registry, '_host_policy_call', lambda *args: None)
    monkeypatch.setattr(command_registry, '_run_mode_scope', lambda *args: ({}, {'mode': 'Plan only'}))
    monkeypatch.setattr(native_host_tools, '_broker', lambda *args, **kwargs:
                        reached.append(args) or {'ok': True, 'result': []})
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    with pytest.raises(Exception, match='Plan only'):
        asyncio.run(server.call_tool('revit_execute_csharp', card_input({'code': 'Doc.Save();', 'transaction': False})))
    assert reached == []


def test_review_a_short_database_lock_keeps_the_run_mode(project, monkeypatch):
    import sqlite3
    from nodelang import command_registry
    real, tries = hooks.approval_scope, []

    def locked_once(*args, **kwargs):
        tries.append(1)
        if len(tries) == 1:
            raise sqlite3.OperationalError('database is locked')
        return real(*args, **kwargs)
    monkeypatch.setattr(hooks, 'approval_scope', locked_once)
    assert command_registry._run_mode_scope('revit_execute_csharp', {}, None) and len(tries) == 2


@pytest.mark.parametrize('rule, tool, arguments', [
    ('excel', 'mcp__archhub__excel_write_cells', {'path': 'a.xlsx', 'cells': {'A1': 1}}),
    ('autocad', 'mcp__archhub__autocad_run', {'tool': 'layer_create', 'args': {'name': 'x'}}),
    ('autocad', 'mcp__archhub__acad_execute_csharp', {'code': 'Doc.Database.Ltscale = 2.0;'}),
    ('3ds max', 'mcp__archhub__max_execute_maxscript', {'code': 'box width:10'}),
])
def test_review_his_ask_written_as_the_program_name_is_asked(project, rule, tool, arguments):
    policy(project, 'Project', 'p1', 'host-model write', 'Allow')
    assert not call(project, tool, arguments, vendor='claude-code').get('hold')
    hooks.write_permissions({'tools': {rule: 'Ask'}}, capability=founder_decision.CAPABILITY)
    result = call(project, tool, arguments, vendor='claude-code')
    assert result.get('hold') and 'tool-ask' in result['rules'], result


def test_review_a_send_allow_never_pays_a_named_person(project):
    policy(project, 'Project', 'p1', 'send', 'Allow')
    paid = call(project, 'mcp__paypal__create_payment', {'recipient': '@sam', 'amount': 500}, vendor='claude-code')
    assert paid.get('hold') and 'money-or-deploy' in paid['rules'], paid
    assert not next(row for row in hooks.ask_reviews(os.environ) if row['id'] == paid['hold'])['remember']
    mail = call(project, 'mcp__slack__send_message', {'recipient': '@sam', 'text': 'see you'}, vendor='claude-code')
    assert not mail.get('hold'), mail


def test_review_a_project_delete_allow_covers_only_its_own_folder(project, monkeypatch):
    monkeypatch.setattr(hooks, '_founder_roots', lambda environment: [project[0].parent])
    _two_files(project)
    other = project[0].parent / 'Other'
    other.mkdir(exist_ok=True)
    (other / 'b.txt').write_text('x', encoding='utf-8')
    policy(project, 'Project', 'p1', 'delete', 'Allow')
    assert not _shell(project, 'rm a.txt').get('hold')
    for command in ('rm ../Other/b.txt', 'rm %s' % (other / 'b.txt').as_posix(), 'rm a.txt ../Other/b.txt'):
        assert _shell(project, command).get('hold'), command


def test_review_a_delete_allow_covers_nothing_it_cannot_place_inside(project, monkeypatch):
    monkeypatch.setattr(hooks, '_founder_roots', lambda environment: [project[0]])
    _two_files(project)
    outside = project[0].parent / 'Elsewhere'
    outside.mkdir()
    (outside / 'b.txt').write_text('x', encoding='utf-8')
    policy(project, 'Project', 'p1', 'delete', 'Allow')
    assert not _shell(project, 'rm a.txt').get('hold')
    for command in ('cd ../Elsewhere && rm b.txt', 'pushd ../Elsewhere; rm b.txt',
                    'rm a.txt %s' % (outside / 'b.txt').as_posix()):
        assert _shell(project, command).get('hold'), command
    hooks.write_permissions({'runMode': 'Run without asking'})
    assert not _shell(project, 'rm a.txt').get('hold')
    assert _shell(project, 'rm a.txt %s' % (outside / 'b.txt').as_posix()).get('hold')


def test_review_his_program_ask_holds_outside_a_registered_project(project, tmp_path):
    hooks.write_permissions({'tools': {'excel': 'Ask'}}, capability=founder_decision.CAPABILITY)
    loose = tmp_path / 'loose'
    loose.mkdir()
    result = call((loose, project[1]), 'mcp__archhub__excel_write_cells', {'path': 'a.xlsx', 'cells': {'A1': 1}},
                  vendor='claude-code')
    assert result.get('hold') and 'tool-ask' in result['rules'], result


@pytest.mark.parametrize('code, carded', [
    ('doc.GetElement(id).get_Parameter(BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS).Set("x");', False),
    ('Doc.Delete(id);', True),
])
def test_review_an_unreadable_run_mode_takes_everywhere_but_never_the_loosest(project, monkeypatch, code, carded):
    import asyncio
    from nodelang import command_registry, native_host_tools
    from nodelang.native_agent_mcp import build_server
    reached = []
    hooks.write_permissions({'runMode': 'Run without asking', 'tools': {'revit': 'Allowed'}},
                            capability=founder_decision.CAPABILITY)
    monkeypatch.setattr(command_registry, '_host_policy_call', lambda *args: None)
    monkeypatch.setattr(command_registry, '_run_mode_scope', lambda *args: None)
    monkeypatch.setattr(native_host_tools, '_broker', lambda *args, **kwargs:
                        reached.append(args) or {'ok': True, 'result': []})
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    answer = asyncio.run(server.call_tool('revit_execute_csharp', card_input({'code': code})))
    assert ('Waiting for approval' in json.dumps(answer, default=str)) is carded, answer
    assert bool(reached) is not carded
