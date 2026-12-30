"""One action catalogue; no live profile or host is opened by these courts."""
import sys
import asyncio
import pytest
import json
import subprocess
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / '01.APP'))


def test_registry_contexts_and_read_only():
    from nodelang.command_registry import commands_for_context, payload
    data = payload()
    assert data['commands']
    assert len({row['id'] for row in data['commands']}) == len(data['commands'])
    for row in data['commands']:
        assert {'id', 'label', 'group', 'contexts', 'action', 'effect', 'approve',
                'agent_callable', 'read_only', 'operation', 'enabled_when'} <= row.keys()
    for context in data['contexts']:
        assert all(row['read_only'] for row in commands_for_context(context, {'readOnly': True}))
    assert all(row['group'] in data['groups'] for row in data['commands'])
    assert all(set(row['contexts']) <= set(data['contexts']) for row in data['commands'])
    assert all(row['operation'] in ('search', 'read', 'write', 'delete') for row in data['commands'])
    assert all(not row['enabled_when'] or row['enabled_when']['reason'] for row in data['commands'])
    assert all('params' not in row and 'defaults' not in row for row in data['commands'])
    output = Path(__file__).resolve().parents[2] / '.cache' / 'testiso-commandregistry'
    output.mkdir(parents=True, exist_ok=True)
    (output / 'commands.json').write_text(json.dumps(data), encoding='utf-8')
    print('REGISTRY contexts: ' + json.dumps({context: len(commands_for_context(context)) for context in data['contexts']}))


def test_agent_tools_come_from_registry():
    from nodelang.command_registry import agent_commands
    from nodelang.native_agent_mcp import build_server
    full = build_server(mailbox_call=lambda *args, **kwargs: {})
    readonly = build_server(mailbox_call=lambda *args, **kwargs: {}, read_only=True)
    rows = agent_commands()
    assert {row['action']['tool'] for row in rows} == {tool.name for tool in full._tool_manager.list_tools()}
    assert {row['action']['tool'] for row in rows if row['read_only']} == {
        tool.name for tool in readonly._tool_manager.list_tools()}
    assert all(row['approve'] for row in rows if row['effect'])


def test_every_preexisting_agent_tool_keeps_its_schema_and_callable():
    from nodelang.native_agent_mcp import build_server
    source = subprocess.check_output(['git', 'show', 'e100ce93:01.APP/nodelang/native_agent_mcp.py'],
                                     text=True, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE)
    baseline = types.ModuleType('nodelang._command_registry_baseline')
    baseline.__file__ = str(Path(__file__).resolve().parents[2] / '01.APP/nodelang/native_agent_mcp.py')
    exec(compile(source, baseline.__file__, 'exec'), baseline.__dict__)
    before = baseline.build_server(mailbox_call=lambda *args, **kwargs: {})
    after = build_server(mailbox_call=lambda *args, **kwargs: {})
    previous = {tool.name: tool for tool in before._tool_manager.list_tools()}
    current = {tool.name: tool for tool in after._tool_manager.list_tools()}
    assert previous.keys() <= current.keys()
    from nodelang.agent_parity_tools import TOOLS as parity_tools  # AGENTPARITY: shell, files, web, memory
    assert current.keys() - previous.keys() <= {'social.whatsapp_messages', 'max_render_view', 'rhino_bake_geometry', 'blender_render_scene', *parity_tools,
                                                  # AGENTCAPS 2026-12-03: ArchHub's own browser, desktop and skill tools
                                                  'browse_read', 'browse_act', 'desktop_read', 'desktop_act', 'skill_adopt', 'skill_teach',
                                                  # his WhatsApp
                                                  'whatsapp.link', 'whatsapp.send', 'whatsapp.tell_founder', 'whatsapp.react',
                                                  'whatsapp.mark_read', 'whatsapp.asks', 'whatsapp.ask_done',
                                                  'whatsapp.allow_followups', 'whatsapp.answer_reply', 'whatsapp.chats',
                                                  'whatsapp.load_history', 'whatsapp.reply', 'release.status'}
    grown_optional = {
        'declare': {'continue_task'},
        'task.create': {'parent', 'canvas_task', 'piece', 'continue_task', 'intent', 'founder'},  # founder: his own words with the request
        'task.release': {'reason', 'handover'},
        'task.set_session': {'begin_write', 'reconcile', 'acceptance', 'handover'},
        'send': {'task', 'founder'},  # 8ba71476 SESSIONWORK: optional explicit task binding for a message
    }
    for tool_name, added_keys in grown_optional.items():
        prior_schema = previous.pop(tool_name).parameters
        now_schema = current[tool_name].parameters
        kept_prior = {k: v for k, v in prior_schema['properties'].items() if k not in added_keys}
        kept_now = {k: v for k, v in now_schema['properties'].items() if k not in added_keys}
        assert kept_now == kept_prior, tool_name
        assert now_schema.get('required', []) == prior_schema.get('required', []), tool_name
        assert not (added_keys & set(now_schema.get('required', []))), tool_name
    now = current['task.create'].parameters
    assert now['properties']['parent'] == {'default': '', 'title': 'Parent', 'type': 'string'}
    assert 'parent' not in now.get('required', [])
    sent = []
    recording = build_server(mailbox_call=lambda method, body, context, **kwargs: sent.append((method, body, context)) or {})
    create = recording._tool_manager.get_tool('task.create').fn
    meta = types.SimpleNamespace(model_dump=lambda **kwargs: {'claude/sessionID': 'registry-test'})
    ctx = types.SimpleNamespace(request_context=types.SimpleNamespace(meta=meta))
    create(title='Tower drawings', ctx=ctx)
    create(title='Sections', ctx=ctx, parent='abc123')
    who = {'claude/sessionID': 'registry-test'}
    assert sent == [('task_create', {'title': 'Tower drawings'}, who), ('task_create', {'title': 'Sections', 'parent': 'abc123'}, who)]
    sent.clear()
    send = recording._tool_manager.get_tool('send').fn
    send(to='*', text='hello', ctx=ctx)
    send(to='*', text='hello', ctx=ctx, task='abc123')
    assert [body for method, body, _ in sent if method == 'send'] == [{'to': '*', 'text': 'hello'}, {'to': '*', 'text': 'hello', 'task': 'abc123'}]
    for name, tool in previous.items():
        assert current[name].parameters == tool.parameters, name
        assert current[name].description == tool.description, name
        assert current[name].fn.__code__.co_code == tool.fn.__code__.co_code, name
    print('MAPPED existing agent tools: ' + str(len(previous)) + '; unmapped: 0')


def test_read_only_refuses_hidden_calls_and_write_dispatch_keeps_permission(monkeypatch):
    from nodelang.native_agent_mcp import build_server
    from nodelang import native_host_tools
    from mcp.server.fastmcp.exceptions import ToolError
    import pytest
    calls = []
    monkeypatch.setattr(native_host_tools, '_broker', lambda *args, **kwargs: calls.append(args))
    readonly = build_server(mailbox_call=lambda *args, **kwargs: {}, read_only=True)
    with pytest.raises(ToolError, match='Unknown tool'):
        asyncio.run(readonly.call_tool('revit_execute_csharp', {'code': 'result=1;'}))
    full = build_server(mailbox_call=lambda *args, **kwargs: {})
    with pytest.raises(ToolError, match='permission is disabled'):
        asyncio.run(full.call_tool('revit_execute_csharp', {'code': 'result=1;'}))
    assert not calls
    monkeypatch.setenv('ARCHHUB_CONNECTOR_TOOLS', 'library.')
    scoped = build_server(mailbox_call=lambda *args, **kwargs: {})
    assert {tool.name for tool in scoped._tool_manager.list_tools()} == {'library.search'}
    with pytest.raises(ToolError, match='Unknown tool'):
        asyncio.run(scoped.call_tool('revit_open_document', {'path': 'synthetic.rvt'}))


def test_served_registry_is_the_same_owner_and_never_waits_for_the_agent_tools(tmp_path, monkeypatch):
    from nodelang import command_registry
    from nodelang.nograph_server import NoGraphServer
    from nodelang.command_registry import payload
    expected = {**payload(), 'commands': [row for row in payload()['commands'] if not row['id'].startswith('agent.')]}
    asked = []
    monkeypatch.setattr(command_registry, 'agent_commands', lambda: asked.append(1) or [])
    import urllib.request
    server = NoGraphServer(tmp_path / 'server')
    try:
        import threading
        server.thread = threading.Thread(target=server.httpd.serve_forever, daemon=True)
        server.thread.start()
        request = urllib.request.Request(server.public_url + '/api/commands', headers={
            'X-ArchHub-Session': server.browser_session_token, 'X-ArchHub-CSRF': server.browser_csrf_token})
        with urllib.request.urlopen(request, timeout=10) as response:
            assert json.load(response) == json.loads(json.dumps(expected))
        assert expected['commands'] and not asked
    finally:
        server.close()


def test_agent_host_effect_stops_at_existing_approve_card(monkeypatch):
    from nodelang.native_agent_mcp import build_server
    from nodelang import native_host_tools
    calls = []
    monkeypatch.setattr(native_host_tools, '_allow_effect', lambda host: None)
    monkeypatch.setattr(native_host_tools, '_broker', lambda *args, **kwargs: calls.append(args) or {'ok': True})
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    answer = asyncio.run(server.call_tool('revit_open_document', {'path': 'synthetic.rvt'}))
    value = answer[1] if isinstance(answer, tuple) else json.loads(answer[0].text)
    assert value['approvalId']
    assert value['status'] == 'Waiting for approval'
    assert not calls
    from nodelang.hook_decision import ask_reviews, ask_apply
    import pytest
    from mcp.server.fastmcp.exceptions import ToolError
    before = [row['id'] for row in ask_reviews()]
    with pytest.raises(ToolError, match='Extra inputs are not permitted'):
        asyncio.run(server.call_tool('revit_open_document', {'path': 'synthetic.rvt', 'invented': True}))
    assert [row['id'] for row in ask_reviews()] == before and not calls
    card = next(row for row in ask_reviews() if row['id'] == value['approvalId'])
    approved = ask_apply(card['id'], card['input_digest'], 'approve', decided_by='isolated test')
    assert approved['status'] == 'approved'
    assert len(calls) == 1 and calls[0][:2] == ('revit', '/open')
    assert calls[0][2]['path'] == 'synthetic.rvt'
    again = ask_apply(card['id'], card['input_digest'], 'approve', decided_by='isolated test')
    assert again['status'] == 'approved' and len(calls) == 1


@pytest.mark.parametrize("pattern", ["revit", "Revit*", "revit_open_document"])
def test_a_host_command_he_set_to_allowed_runs_with_no_card(monkeypatch, pattern):
    """Founder 2026-12-01 ("you are blocking us"): Settings > Hooks Allowed for Revit, or for the command, is his
    decision: the command runs at once and no Approve card is made, even with the host_effects switch unset."""
    from nodelang import native_host_tools
    from nodelang.native_agent_mcp import build_server
    from nodelang.hook_decision import SETTINGS_WRITER, ask_reviews, write_permissions
    calls = []
    monkeypatch.setattr(native_host_tools, '_broker', lambda *args, **kwargs: calls.append(args) or {'ok': True})
    write_permissions({'tools': {pattern: 'Allowed'}}, writer=SETTINGS_WRITER)
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    answer = asyncio.run(server.call_tool('revit_open_document', {'path': 'synthetic.rvt'}))
    value = answer[1] if isinstance(answer, tuple) else json.loads(answer[0].text)
    assert not value.get('approvalId') and len(calls) == 1 and calls[0][:2] == ('revit', '/open'), value
    assert ask_reviews() == []
    write_permissions({'tools': {pattern: 'Allowed', 'revit_open*': 'Off'}}, writer=SETTINGS_WRITER)  # Off still wins over Allowed: it never runs
    from mcp.server.fastmcp.exceptions import ToolError
    try:
        asyncio.run(server.call_tool('revit_open_document', {'path': 'synthetic.rvt'}))
    except ToolError:
        pass  # refused at the program switch: a card is not even made
    assert len(calls) == 1


def _switch(host, value):
    from nodelang.user_paths import state_directory
    path = state_directory() / ('settings' + '.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'host_' 'effects': {host: value}}), encoding='utf-8')


@pytest.mark.parametrize("pattern", ["revit_open_document", "revit", "Revit*"])
def test_an_explicit_off_switch_beats_an_allowed_rule(monkeypatch, pattern):
    """Broker review 2026-12-01: Revit switched Off in Settings > Agents > Programs refuses even when a tool rule
    (the command) or a program rule (revit) says Allowed: nothing reaches the host and no card is made."""
    from mcp.server.fastmcp.exceptions import ToolError
    from nodelang import native_host_tools
    from nodelang.native_agent_mcp import build_server
    from nodelang.hook_decision import SETTINGS_WRITER, ask_reviews, write_permissions
    calls = []
    monkeypatch.setattr(native_host_tools, '_broker', lambda *args, **kwargs: calls.append(args) or {'ok': True})
    write_permissions({'tools': {pattern: 'Allowed'}}, writer=SETTINGS_WRITER)
    _switch('revit', False)
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    with pytest.raises(ToolError, match='permission is disabled for revit'):
        asyncio.run(server.call_tool('revit_open_document', {'path': 'synthetic.rvt'}))
    assert calls == [] and ask_reviews() == []
    with pytest.raises(native_host_tools.HostToolRefused):  # the release path refuses too, even marked Allowed
        token = native_host_tools.SETTING_ALLOWS.set(True)
        try:
            native_host_tools._allow_effect('revit')
        finally:
            native_host_tools.SETTING_ALLOWS.reset(token)


def test_with_nothing_set_the_approve_card_is_still_required(monkeypatch):
    from nodelang import native_host_tools
    from nodelang.native_agent_mcp import build_server
    from nodelang.hook_decision import ask_reviews
    real_allow = native_host_tools._allow_effect
    with pytest.raises(native_host_tools.HostToolRefused):  # unset switch, no Allowed rule: the effect itself refuses
        real_allow('revit')
    calls = []
    monkeypatch.setattr(native_host_tools, '_broker', lambda *args, **kwargs: calls.append(args) or {'ok': True})
    monkeypatch.setattr(native_host_tools, '_allow_effect', lambda host: None)  # the card, not the switch, is under test
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    answer = asyncio.run(server.call_tool('revit_open_document', {'path': 'synthetic.rvt'}))
    value = answer[1] if isinstance(answer, tuple) else json.loads(answer[0].text)
    assert value.get('status') == 'Waiting for approval' and value.get('approvalId'), value
    assert calls == [] and [row['id'] for row in ask_reviews()] == [value['approvalId']]


def test_approval_replays_the_original_tool_not_a_parallel_engine_adapter(monkeypatch):
    from nodelang import native_host_tools
    from nodelang.native_agent_mcp import build_server
    from nodelang.hook_decision import ask_reviews, ask_apply
    calls = []
    def register(server):
        @server.tool(name='revit_open_document')
        def original(path: str, activate: bool = True, view: str | None = None, port: int | None = None) -> dict:
            calls.append((path, activate, view, port))
            return {'ok': True, 'original': True}
    monkeypatch.setattr(native_host_tools, 'register_host_tools', register)
    monkeypatch.setattr(native_host_tools, '_allow_effect', lambda host: None)
    monkeypatch.setattr(native_host_tools, '_broker', lambda *args, **kwargs: {'ok': True})
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    answer = asyncio.run(server.call_tool('revit_open_document', {'path': 'original.rvt', 'activate': False}))
    value = answer[1] if isinstance(answer, tuple) else json.loads(answer[0].text)
    assert value['approvalId'] and not calls
    card = next(row for row in ask_reviews() if row['id'] == value['approvalId'])
    ask_apply(card['id'], card['input_digest'], 'approve', decided_by='isolated test')
    assert calls == [('original.rvt', False, None, None)]


def test_approved_replay_has_no_direct_call_bypass():
    from nodelang.command_registry import invoke_approved
    import pytest
    with pytest.raises(ValueError, match='Approve this action first'):
        invoke_approved('revit_open_document', {'path': 'synthetic.rvt'})


def test_group_context_keeps_every_former_frame_command():
    from nodelang.command_registry import commands_for_context, payload
    data = payload()
    expected = {'menu.rename.25', 'menu.colour', 'menu.select.contents', 'menu.remove.frame.keep.nodes',
                'menu.group.freeze', 'menu.group.bypass', 'menu.group.arrange'}
    embed_expected = {'menu.open', 'menu.embed.run', 'menu.embed.update', 'menu.embed.tab',
                      'menu.rename.25', 'menu.colour', 'menu.embed.improve', 'menu.embed.detach', 'menu.delete.50'}
    assert 'frame' not in data['contexts']
    assert 'embed' in data['contexts']
    assert all('frame' not in row['contexts'] for row in data['commands'])
    assert expected <= {row['id'] for row in commands_for_context('group')}
    assert embed_expected <= {row['id'] for row in commands_for_context('embed')}
    assert len({row['id'] for row in data['commands']}) == len(data['commands'])


def test_the_doors_that_left_the_library_shelf_are_command_list_rows():
    """MCP tools and Share session: one row each, naming the Studio action it runs (run in command_registry.test.cjs)."""
    from nodelang.command_registry import commands_for_context
    rows = {row['id']: row for row in commands_for_context('palette')}
    tools, share = rows['palette.mcp_tools'], rows['palette.share_session']
    assert (tools['label'], tools['action'], tools['paletteGroup']) == (
        'MCP tools', {'client': 'projects.ds_library.MCPTools.10'}, 'Hosts')
    assert (share['label'], share['action'], share['paletteGroup']) == (
        'Share session', {'client': 'projects.ds_library.ExportRecipe.8'}, 'Workflows')
    assert tools['enabled'] and share['enabled']
    # Looking is allowed in a read-only selection; writing a copy of the session is not.
    read_only = {row['id'] for row in commands_for_context('palette', {'readOnly': True})}
    assert 'palette.mcp_tools' in read_only and 'palette.share_session' not in read_only


def _call(server, name, arguments):
    answer = asyncio.run(server.call_tool(name, arguments))
    return answer[1] if isinstance(answer, tuple) else json.loads(answer[0].text)


def _revit(monkeypatch, answer=None):
    from nodelang import native_host_tools
    from nodelang.native_agent_mcp import build_server
    calls = []
    monkeypatch.setattr(native_host_tools, '_allow_effect', lambda host: None)
    monkeypatch.setattr(native_host_tools, '_broker',
                        lambda *args, **kwargs: calls.append(args) or (answer or {'ok': True, 'rows': ['x' * 900]}))
    return build_server(mailbox_call=lambda *args, **kwargs: {}), calls


INSIDE = {
    'read worksets': 'var names = new FilteredWorksetCollector(Doc).OfKind(WorksetKind.UserWorkset)\n'
                     '  .Select(w => $"{w.Id}: {w.Name}").ToList(); result = string.Join("; ", names);',
    'write a parameter': 'foreach (var w in new FilteredElementCollector(Doc).OfClass(typeof(Wall)))\n'
                         '  w.get_Parameter(BuiltInParameter.ALL_MODEL_MARK).Set("A"); // File.Delete is only a comment',
    'delete elements': 'Doc.Delete(new ElementId(5)); result = "Export and Save are only words here";',
    'namespaces': 'var b = new System.Text.StringBuilder(); b.Append(System.Math.Round(1.2));'
                  ' result = b + Environment.NewLine + System.IO.Path.GetFileName(Doc.PathName);',
    'schedule fields': 'var s = new FilteredElementCollector(Doc).OfClass(typeof(ViewSchedule)).Cast<ViewSchedule>().First();'
                       ' result = s.Definition.GetField(0).GetName();',
    'element ids': 'result = global::RevitMCPCore.RevitIds.Of(Doc.ActiveView.Id);',
    'words in a filled text': 'result = $"File: {Doc.Title}, Export {3} Saved";',
    'load a family': 'Family f; result = Doc.LoadFamily(@"C:\\Families\\Desk.rfa", out f);',
    'random': 'result = new System.Random(1).Next();',
    'own transaction': 'using (var t = new Transaction(Doc, "x")) { t.Start(); Doc.Regenerate(); t.Commit(); }',
}
OUTSIDE = {
    'file': 'System.IO.File.Delete("C:/x.txt");',
    'using io': 'using System.IO;\nresult = Path.GetTempPath();',
    'alias': 'using F = System . IO . File;\nF.Delete("x");',
    'network': 'using System.Net;\nresult = new WebClient().DownloadString("http://x");',
    'process': 'System.Diagnostics.Process.Start("cmd");',
    'reflection': 'result = Doc.GetType().GetMethod("Save").Invoke(Doc, null);',
    'reflection property': 'Doc.GetType().GetProperty("Title").GetValue(Doc);',
    'save': 'Doc.Save();', 'save as': 'Doc.SaveAs("C:/x.rvt");', 'close': 'Doc.Close(false);',
    'export': 'Doc.Export("C:/", "x", new DWGExportOptions());', 'print': 'Doc.Print(new ViewSet());',
    'open': 'App.OpenDocumentFile("x.rvt");', 'dialog': 'TaskDialog.Show("a", "b");',
    'command': 'UIApp.PostCommand(null);', 'spelled': 'Doc.\\u0053ave();', 'global': 'global::Addin.Tool.Send();',
    'line end': '// note\rDoc.Save();', 'filled text': 'result = $"{Doc.Title}{System.IO.Path.GetTempPath()}";',
    'nested text': 'result = $"{f("//")}"; Doc.Save();', 'event': 'App.DocumentClosing += Handler;',
    'exit': 'Environment.Exit(1);', 'shared parameters': 'var f = App.OpenSharedParameterFile(); f.Groups.Create("a");',
    'shared parameter setting': 'App.SharedParametersFilename = "x.txt";', 'open dialog': 'new FileOpenDialog("a|*.b").Show();',
    'colour dialog': 'new ColorSelectionDialog().Show();', 'new local': 'WorksharingUtils.CreateNewLocal(a, b);',
    'atom': 'family.ExtractPartAtom("x.xml");', 'by name': 'Action a = Doc.Save; a();',
    'other library': 'new RestSharp.RestClient("http://x").Execute(q);',
    'filled call': 'result = $"{System.IO.File.ReadAllText(p)}";', 'hidden mark': 'Doc.Sa\u200bve();', 'if line': '#if A /*\n#endif\nDoc.Save(); //*/',
    'at name': 'result = UIDoc.Selection.@PickPoint();', 'at save': 'Doc.@Save();',
    'copy a model file': 'App.CopyModel(source, "C:/x.rvt", true);',
    'bound by name': 'var p = (Func<XYZ>)Delegate.CreateDelegate(typeof(Func<XYZ>), UIDoc.Selection, "PickPoint"); p();',
    'library folders': 'App.SetLibraryPaths(paths);',
    'borrow from central': 'WorksharingUtils.CheckoutElements(Doc, ids);',
    'text ends inside': 'result = $"{(xs.Any(x => { return true; }) ? "a" : System.IO.File.ReadAllText(p) + "b")}";',
    'other addin': 'using Contoso.Addin;\nTool.Send();', 'empty': '  ',
}


@pytest.mark.parametrize('case', INSIDE)
def test_work_inside_the_revit_model_runs_with_no_card(monkeypatch, case):
    from nodelang.hook_decision import ask_reviews
    server, calls = _revit(monkeypatch)
    before = len(ask_reviews())
    value = _call(server, 'revit_execute_csharp', {'code': INSIDE[case]})
    if case == 'delete elements':  # in the default mode a delete waits for one Approve
        assert value.get('approvalId') and not calls, value
        return
    assert not value.get('approvalId') and value['rows'] == ['x' * 900], value
    assert len(calls) == 1 and calls[0][:2] == ('revit', '/exec') and len(ask_reviews()) == before


# What each run mode lets run with no card: (a change in the open model, a delete in it).
@pytest.mark.parametrize('mode,create_runs,delete_runs', [
    (None, True, False),  # a brand-new profile: nothing chosen
    ('Run, ask for risky', True, False),
    ('Ask me', False, False),
    ('Run without asking', True, True),
])
@pytest.mark.parametrize('scope_read', [True, False])
def test_the_run_mode_decides_which_model_work_asks_nothing(monkeypatch, mode, create_runs, delete_runs, scope_read):
    from nodelang import command_registry
    from nodelang.hook_decision import SETTINGS_WRITER, write_permissions
    server, calls = _revit(monkeypatch)
    if mode:
        write_permissions({'runMode': mode}, writer=SETTINGS_WRITER)
    if not scope_read:  # the session's scope cannot be named: the Everywhere mode decides
        monkeypatch.setattr(command_registry, '_run_mode_scope', lambda *args: None)
    for code, runs in (('var level = Level.Create(Doc, 3.0);', create_runs),
                       ('Doc.Delete(new ElementId(5));', delete_runs)):
        sent = len(calls)
        value = _call(server, 'revit_execute_csharp', {'code': code})
        assert (len(calls) == sent + 1, bool(value.get('approvalId'))) == (runs, not runs), (code, value)


@pytest.mark.parametrize('code,erases', [
    ('Doc.Delete(id);', True), ('doc . Delete (ids);', True), ('DeleteElements(Doc, ids);', True),
    ('Doc.GetUnusedElements(cats); PurgeUnused(Doc);', True), ('group.UngroupMembers();', True),
    ('wall.DemolishedPhaseId = phase;', True), ('p = w.get_Parameter(BuiltInParameter.PHASE_DEMOLISHED);', True),
    ('Action<ElementId> drop = Doc.Delete;', True), ('@Doc.@Delete(id);', True), (r'Doc.Del\u0065te(id);', True),
    ('result = $"{Doc.Delete(id).Count} gone";', True),
    ('names.Remove("a"); var t = title.Remove(3); // then Delete it', False),
    ('wall.LookupParameter("Mark").Set("Delete me"); /* Purge */', False),
    ('Doc.EraseSchemaAndAllEntities(schema);', True),
    ('Doc.FamilyManager.RemoveParameter(p);', True),
    ('Revision.CombineWithNext(Doc, id);', True),
    ('Revision.CombineWithPrevious(Doc, id);', True),
    ('AreaReinforcement.RemoveAreaReinforcementSystem(Doc, area);', True),
    ('PathReinforcement.RemovePathReinforcementSystem(Doc, path);', True),
    ('var c = (RebarContainer)e; c.RemoveItem(item);', True),
    ('RebarContainer c = Get(); c.ClearItems();', True),
    ('Doc.ParameterBindings.Remove(definition);', True),
    ('p.ClearValue(); p.Set("x");', False),
    ('entity.Clear(field);', False),
    ('line.RemoveSegment(curve);', False),
    ('editor.ResetSlabShape();', False),
    ('wall.RemoveProfileSketch();', False),
    ('schedule.Definition.RemoveField(field);', False),
    ('filter.ClearRules();', False),
    ('JoinGeometryUtils.UnjoinGeometry(Doc, a, b);', False),
    ('InstanceVoidCutUtils.RemoveInstanceVoidCut(Doc, a, b);', False),
    ('SolidSolidCutUtils.RemoveCutBetweenSolids(Doc, a, b);', False),
    ('instance.RemoveCoping(other);', False),
    ('system.Remove(set);', False),
    ('connector.DisconnectFrom(other);', False),
    ('link.Unload(null);', False),
    ('menu.RemoveItem(one); list.ClearItems();', False),
    ('Doc.LoadFamily("C:/made-up/a.rfa", out family);', False),
    ('Doc.Import("C:/made-up/a.dwg", options, view, out id);', False),
    ('Doc.Link("C:/made-up/a.dwg", options, view, out id);', False),
    ('ImageType.Create(Doc, new ImageTypeOptions(p, false, s));', False),
    ('Doc.LoadFamily(@"C:\\Users\\x\\Desk.rfa", out f);', False),
    ('Doc.LoadFamily("C:\\\\Users\\\\x\\\\updates\\\\Desk.rfa", out f);', False),
    (r'Doc.D\u0065lete(id);', True), (r'var s = @"a\u0065"; Doc.D\U00000065lete(id);', True),
])
def test_a_delete_is_seen_the_way_the_script_is_read(code, erases):
    from nodelang.command_registry import may_erase_in_revit
    assert may_erase_in_revit(code) is erases


@pytest.mark.parametrize('case', OUTSIDE)
def test_a_script_that_leaves_the_model_does_not_run_by_itself(monkeypatch, case):
    server, calls = _revit(monkeypatch)
    value = _call(server, 'revit_execute_csharp', {'code': OUTSIDE[case]})
    assert value.get('approvalId') and not calls, value


def test_a_sync_to_central_is_refused_with_no_card(monkeypatch):
    from mcp.server.fastmcp.exceptions import ToolError
    from nodelang.hook_decision import ask_reviews
    server, calls = _revit(monkeypatch)
    before = len(ask_reviews())
    with pytest.raises(ToolError, match='may not sync to central.*revit_sync_central'):
        _call(server, 'revit_execute_csharp', {'code': 'Doc.SynchronizeWithCentral(a, b);'})
    assert not calls and len(ask_reviews()) == before


def _approve(first, **changes):
    """Approve the card as the app does; changes: what the saved row says afterwards."""
    from nodelang import hook_decision
    card = next(row for row in hook_decision.ask_reviews() if row['id'] == first['approvalId'])
    hook_decision.ask_apply(card['id'], card['input_digest'], 'approve', decided_by='isolated test')
    if changes:
        import os
        path = hook_decision._ask_path(os.environ)
        held = hook_decision._read_holds(path)
        held['holds'][card['id']].update(changes)
        hook_decision._write_holds(path, held)


def _as_agent(monkeypatch, name):
    from nodelang import command_registry
    monkeypatch.setattr(command_registry, '_this_caller', lambda: name)


@pytest.mark.parametrize('kept', [True, False])
def test_one_approve_answers_the_same_request_for_good(monkeypatch, kept):
    from nodelang import command_registry
    from nodelang.hook_decision import ask_reviews
    server, calls = _revit(monkeypatch)
    _as_agent(monkeypatch, 'one')
    keep = command_registry._keep_result
    if not kept:  # the open ArchHub still has the old code: its answer is only the short one
        monkeypatch.setattr(command_registry, '_keep_result', lambda *a, **k: None)
    ask = {'path': 'again-%s.rvt' % kept}
    first = _call(server, 'revit_open_document', ask)
    assert _call(server, 'revit_open_document', ask)['approvalId'] == first['approvalId'] and not calls
    _approve(first)
    monkeypatch.setattr(command_registry, '_keep_result', keep)
    count = len(ask_reviews())
    second = _call(server, 'revit_open_document', ask)
    assert not second.get('approvalId') and len(calls) == 1, second  # the approved run's own answer; it did not run again
    assert (second.get('rows') == ['x' * 900] if kept else second['result']) and second['approvedRunAt']
    _as_agent(monkeypatch, 'two')  # another agent asked the same: its first answer runs nothing either
    assert _call(server, 'revit_open_document', ask)['approvedRunAt'] and len(calls) == 1
    third = _call(server, 'revit_open_document', ask)
    assert not third.get('approvalId') and len(calls) == 2 and len(ask_reviews()) == count
    assert _call(server, 'revit_open_document', {'path': 'other-%s.rvt' % kept}).get('approvalId')


def test_what_leaves_the_pc_is_answered_and_never_repeated(monkeypatch):
    server, calls = _revit(monkeypatch)
    ask = {'code': 'new System.Net.WebClient().UploadString("http://x", Doc.Title);'}
    _approve(_call(server, 'revit_execute_csharp', ask))
    for _repeat in range(3):
        value = _call(server, 'revit_execute_csharp', ask)
        assert 'not repeated' in value['approvedRunNote'] and len(calls) == 1


def test_model_work_he_approved_is_answered_before_it_runs_again(monkeypatch):
    from nodelang.hook_decision import SETTINGS_WRITER, write_permissions
    server, calls = _revit(monkeypatch)
    ask = {'code': 'result = Doc.Delete(new ElementId(5));'}
    write_permissions({'tools': {'revit_execute_csharp': 'Ask'}}, writer=SETTINGS_WRITER)
    _approve(_call(server, 'revit_execute_csharp', ask))
    write_permissions({'tools': {'revit_execute_csharp': 'Allowed'}}, writer=SETTINGS_WRITER)
    assert _call(server, 'revit_execute_csharp', ask)['approvedRunAt'] and len(calls) == 1
    assert not _call(server, 'revit_execute_csharp', ask).get('approvedRunAt') and len(calls) == 2


def test_a_tool_he_allows_after_approving_does_not_send_twice(monkeypatch):
    from nodelang.hook_decision import SETTINGS_WRITER, write_permissions
    server, calls = _revit(monkeypatch)
    ask = {'code': 'new System.Net.WebClient().UploadString("http://x", "allowed later");'}
    _approve(_call(server, 'revit_execute_csharp', ask))
    write_permissions({'tools': {'revit_execute_csharp': 'Allowed'}}, writer=SETTINGS_WRITER)
    assert _call(server, 'revit_execute_csharp', ask)['approvedRunAt'] and len(calls) == 1


def test_an_answer_nobody_fetched_is_still_there_two_days_later(monkeypatch):
    import time
    server, calls = _revit(monkeypatch)
    ask = {'path': 'two-days.rvt'}
    _approve(_call(server, 'revit_open_document', ask), releasing_at=time.time() - 172800)
    assert _call(server, 'revit_open_document', ask)['approvedRunAt'] and len(calls) == 1
    assert not _call(server, 'revit_open_document', ask).get('approvalId') and len(calls) == 2  # read now: a day from here


@pytest.mark.parametrize('error, runs', [('You are using this PC; Desktop acts only after 120 s without input', True),
                                         ('The read operation timed out', False), ('Sent, then the file is closed', False), ('', False)])
def test_a_failed_run_that_leaves_the_pc_never_repeats_in_silence(monkeypatch, error, runs):
    from nodelang import command_registry
    server, calls = _revit(monkeypatch)
    keep = command_registry._keep_result
    monkeypatch.setattr(command_registry, '_keep_result', lambda *a, **k: None)
    ask = {'code': 'new System.Net.WebClient().UploadString("http://x", "%s");' % (error or 'none')}
    _approve(_call(server, 'revit_execute_csharp', ask), status='failed', error=error)
    monkeypatch.setattr(command_registry, '_keep_result', keep)
    second = _call(server, 'revit_execute_csharp', ask)
    assert (len(calls) == 2 and not second.get('approvalId')) if runs else (second['ok'] is False and len(calls) == 1)
    if not runs:
        assert _call(server, 'revit_execute_csharp', ask).get('approvalId') and len(calls) == 1
    else:  # it is done now: it does not run a third time
        assert 'not repeated' in _call(server, 'revit_execute_csharp', ask)['approvedRunNote'] and len(calls) == 2


@pytest.mark.parametrize('state', ['not_started', 'running'])
def test_an_approved_call_a_busy_revit_answered_with_an_error(monkeypatch, state):
    from nodelang.hook_decision import ask_reviews
    busy = {'status': 'error', 'error': 'Revit is showing dialog Warning', 'execution_state': state}
    server, calls = _revit(monkeypatch, busy)
    ask = {'path': 'busy-%s.rvt' % state}
    _approve(_call(server, 'revit_open_document', ask))
    count = len(ask_reviews())
    value = _call(server, 'revit_open_document', ask)
    assert len(ask_reviews()) == count and not value.get('approvalId')
    if state == 'not_started':
        assert len(calls) == 2 and not value.get('approvedRunNote')  # nothing had run: this call runs it
    else:
        assert len(calls) == 1 and 'still be running' in value['approvedRunNote']


def test_approving_a_day_later_still_answers(monkeypatch):
    import time
    server, calls = _revit(monkeypatch)
    ask = {'path': 'late.rvt'}
    _approve(_call(server, 'revit_open_document', ask), at=time.time() - 90000)
    assert _call(server, 'revit_open_document', ask)['approvedRunAt'] and len(calls) == 1


@pytest.mark.parametrize('kept', [True, False])
def test_archhub_closed_during_the_approved_run_makes_no_second_card(monkeypatch, kept):
    import time
    from nodelang import command_registry
    server, calls = _revit(monkeypatch)
    if not kept:
        monkeypatch.setattr(command_registry, '_keep_result', lambda *a, **k: None)
    ask = {'path': 'closed-%s.rvt' % kept}
    _approve(_call(server, 'revit_open_document', ask), status='releasing', releasing_at=time.time())
    value = _call(server, 'revit_open_document', ask)
    assert value.get('approvedRunAt') if kept else value['status'] == 'Running', value
    if not kept:
        _approve_again = {'path': 'closed-later.rvt'}
        _approve(_call(server, 'revit_open_document', _approve_again), status='releasing', releasing_at=time.time() - 700)
        assert _call(server, 'revit_open_document', _approve_again)['status'] == 'Unconfirmed'
        assert len(calls) == 2


def test_plan_only_ask_and_off_still_hold_model_work_and_still_give_the_answer(monkeypatch):
    from nodelang.hook_decision import SETTINGS_WRITER, write_permissions
    from nodelang import hook_decision
    server, calls = _revit(monkeypatch)
    real = hook_decision.read_permissions
    monkeypatch.setattr(hook_decision, 'read_permissions', lambda *a, **k: {**real(*a, **k), 'runMode': 'Plan only'})
    ask = {'code': 'result = 1;'}
    first = _call(server, 'revit_execute_csharp', ask)
    assert first.get('approvalId') and not calls
    _approve(first)
    assert _call(server, 'revit_execute_csharp', ask)['approvedRunAt'] and len(calls) == 1
    monkeypatch.setattr(hook_decision, 'read_permissions', real)
    for number, mode in enumerate(('Ask', 'Off')):
        write_permissions({'tools': {'revit_execute_csharp': mode}}, writer=SETTINGS_WRITER)
        assert _call(server, 'revit_execute_csharp', {'code': 'result = %d;' % (number + 2)}).get('approvalId') and len(calls) == 1


def test_home_layout_saved_before_home_finished_reading_keeps_the_rest(tmp_path):
    from nodelang.nograph_server import JsonFile
    from nodelang.settings_owner import home_layout
    settings = JsonFile(tmp_path / 'settings.json', {})
    settings.update({'homeLayout': None})
    home_layout('setHomeLayout', [{'width': 320, 'collapsed': True, 'resume': 'a', 'order': ['a'], 'hidden': []}], settings)
    saved = home_layout('setHomeLayout', [{'sections': ['Today']}], settings)['homeLayout']
    assert saved == {'width': 320, 'collapsed': True, 'resume': 'a', 'order': ['a'], 'hidden': [], 'sections': ['Today']}
    with pytest.raises(ValueError, match='could not be saved'):
        home_layout('setHomeLayout', [{'unknown': 1}], settings)


# Scripts in the open model that take elements or their data away, and ordinary edits that he can undo.
TAKES_AWAY = {
    'demolish named in a text': 'wall.LookupParameter("Phase Demolished").Set(phase);',
    'demolish named in pieces': 'var p = (BuiltInParameter)Enum.Parse(typeof(BuiltInParameter), "PHASE_" + "DEMOLISHED");',
    'a parameter named at run time': 'BuiltInParameter p; Enum.TryParse(name, out p); wall.get_Parameter(p).Set(id);',
    'remove a project parameter': 'Doc.ParameterBindings.Remove(definition);',
    'erase the project parameters': 'var map = Doc.ParameterBindings; map.Erase(definition);',
    'clear the project parameters': 'var map = Doc.ParameterBindings; map.Clear();',
    'disassemble': 'assembly.Disassemble();',
    'resolve one failure': 'failures.ResolveFailure(message);',
    'resolve failures': 'failures.ResolveFailures(messages);',
    'clear the map held in a variable': 'var held = uidoc.Document.ParameterBindings; var n = held.Size; held.Clear();',
    'a map handed over as BindingMap': 'BindingMap map = bindings; map.Remove(definition);',
}
ORDINARY_EDITS = {
    'remove a field': 'schedule.Definition.RemoveField(fieldId);',
    'remove a filter': 'view.RemoveFilter(filterId);',
    'remove a segment': 'run.RemoveSegment(1);',
    'unload a link': 'link.Unload(null);',
    'clear a value': 'wall.get_Parameter(BuiltInParameter.ALL_MODEL_MARK).ClearValue();',
    'read a category from a text': 'BuiltInCategory c; Enum.TryParse("OST_Walls", out c); '
                                   'Enum.TryParse("OST_Doors", out BuiltInCategory d); '
                                   'var mark = BuiltInParameter.ALL_MODEL_MARK;',
    'read the bindings, clear a text': 'var n = Doc.ParameterBindings.Size; var sb = new System.Text.StringBuilder(); '
                                       'sb.Clear();',
    'add a binding, trim a list': 'Doc.ParameterBindings.Insert(definition, binding); names.Remove("a");',
    'walk the bindings, clear a list': 'var map = Doc.ParameterBindings; var it = map.ForwardIterator(); found.Clear();',
    'demolish only in a comment': '// Demolished walls stay\nwall.LookupParameter("Mark").Set("1");',
    'demolish only as a value': 'wall.LookupParameter("Comments").Set("Demolished in phase 2");',
}


@pytest.mark.parametrize('case', TAKES_AWAY)
def test_in_the_default_mode_taking_elements_or_their_data_away_waits(monkeypatch, case):
    server, calls = _revit(monkeypatch)
    value = _call(server, 'revit_execute_csharp', {'code': TAKES_AWAY[case]})
    assert value.get('approvalId') and not calls, value


@pytest.mark.parametrize('case', ORDINARY_EDITS)
def test_in_the_default_mode_an_ordinary_edit_runs_at_once(monkeypatch, case):
    server, calls = _revit(monkeypatch)
    value = _call(server, 'revit_execute_csharp', {'code': ORDINARY_EDITS[case]})
    assert not value.get('approvalId') and len(calls) == 1, value


def test_run_without_asking_runs_all_of_them(monkeypatch):
    from nodelang.hook_decision import SETTINGS_WRITER, write_permissions
    server, calls = _revit(monkeypatch)
    write_permissions({'runMode': 'Run without asking'}, writer=SETTINGS_WRITER)
    scripts = [*TAKES_AWAY.values(), *ORDINARY_EDITS.values()]
    for code in scripts:
        value = _call(server, 'revit_execute_csharp', {'code': code})
        assert not value.get('approvalId'), (code, value)
    assert len(calls) == len(scripts)


# (script, does it keep its one Approve in the default mode). Made-up server names.
SERVER_LOADS = [
    (r'Doc.LoadFamily(@"\\made-up\share\a.rfa", out f);', True),
    ('Doc.LoadFamily("\\\\\\\\made-up\\\\share\\\\a.rfa", out f);', True),
    (r'Doc.LoadFamilySymbol(@"\\made-up\share\a.rfa", "A", out s);', True),
    ('Doc.Import("//made-up/share/a.dwg", options, view, out id);', True),
    ('Doc.Link("file://made-up/share/a.dwg", options, view, out id);', True),
    (r'RevitLinkType.Create(Doc, ModelPathUtils.ConvertUserVisiblePathToModelPath(@"\\made-up\a.rvt"), o);', True),
    (r'type.LoadFrom(ModelPathUtils.ConvertUserVisiblePathToModelPath(@"\\made-up\a.rvt"), null);', True),
    (r'ImageType.Create(Doc, new ImageTypeOptions(@"\\made-up\a.png", false, source));', True),
    (r'var o = new ImageTypeOptions(@"\\made-up\a.png", false, s); ImageType.Create(Doc, o);', True),
    (r'UIApp.Application.OpenDocumentFile(@"\\made-up\a.rvt");', True),
    (r'var path = @"\\made-up\share\a.rfa"; Doc.LoadFamily(path, out f);', True),
    (r'string root = @"\\made-up\share"; var path = System.IO.Path.Combine(root, "a.rfa"); Doc.LoadFamily(path);', True),
    (r'foreach (var one in new[] { @"\\made-up\a.rfa" }) Doc.LoadFamily(one);', True),
    (r'var all = new List<string>(); all.Add(@"\\made-up\a.rfa"); foreach (var one in all) Doc.LoadFamily(one);', True),
    (r'var name = "a"; Doc.LoadFamily($@"\\made-up\share\{name}.rfa");', True),
    (r'type.ReloadFrom(new ImageTypeOptions(@"\\made-up\a.png", false, s));', True),
    (r'var info = BasicFileInfo.Extract(@"\\made-up\share\a.rvt");', True),
    (r'PointCloudType.Create(Doc, "rcp", @"\\made-up\share\a.rcp");', True),
    ('Doc.LoadFamily("C:/made-up/a.rfa", out f);', False),
    (r'Doc.LoadFamily(@"M:\share\a.rfa", out f);', False),
    (r'Doc.LoadFamily(@"C:\made-up\a.rfa"); wall.LookupParameter("Mark").Set(@"\\made-up\share");', False),
    (r'var note = @"\\made-up\share"; p.Set(note); Doc.LoadFamily(@"C:\a.rfa");', False),
    (r'p.Set(@"\\made-up\share");', False),
    (r'// Doc.LoadFamily(@"\\made-up\a.rfa")' + '\nDoc.LoadFamily(@"C:\\a.rfa");', False),
    ('Doc.LoadFamily("\\\\a single backslash is no server");', False),
]


@pytest.mark.parametrize('code,served', SERVER_LOADS)
def test_a_load_from_a_typed_server_address_is_seen(code, served):
    from nodelang.command_registry import loads_from_a_server
    assert loads_from_a_server(code) is served


@pytest.mark.parametrize('mode,runs', [(None, False), ('Run without asking', True)])
def test_a_load_from_a_server_keeps_its_approve_in_the_default_mode(monkeypatch, mode, runs):
    from nodelang.hook_decision import SETTINGS_WRITER, write_permissions
    server, calls = _revit(monkeypatch)
    if mode:
        write_permissions({'runMode': mode}, writer=SETTINGS_WRITER)
    value = _call(server, 'revit_execute_csharp', {'code': SERVER_LOADS[0][0]})
    assert (bool(calls), bool(value.get('approvalId'))) == (runs, not runs), value


def test_a_long_chain_of_names_is_followed_quickly():
    import time
    from nodelang.command_registry import loads_from_a_server
    chain = ''.join('var a%d = a%d;\n' % (line, line - 1) for line in range(1, 1500))
    code = 'var a0 = @"\\\\made-up\\share\\a.rfa";\n' + chain + 'Doc.LoadFamily(a1499);'
    start = time.perf_counter()
    assert loads_from_a_server(code) is True
    took = time.perf_counter() - start
    print('long chain: %.3f s' % took)
    assert took < 0.3
