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
                                                  'browse_read', 'browse_act', 'desktop_read', 'desktop_act', 'skill_adopt', 'skill_teach'}
    grown_optional = {
        'declare': {'continue_task'},
        'task.create': {'parent', 'canvas_task', 'piece', 'continue_task', 'intent'},
        'task.release': {'reason', 'handover'},
        'task.set_session': {'begin_write', 'reconcile', 'acceptance', 'handover'},
        'send': {'task'},  # 8ba71476 SESSIONWORK: optional explicit task binding for a message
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


def test_served_registry_is_the_same_owner(tmp_path):
    from nodelang.nograph_server import NoGraphServer
    from nodelang.command_registry import payload
    import urllib.request
    server = NoGraphServer(tmp_path / 'server')
    try:
        import threading
        server.thread = threading.Thread(target=server.httpd.serve_forever, daemon=True)
        server.thread.start()
        request = urllib.request.Request(server.public_url + '/api/commands', headers={
            'X-ArchHub-Session': server.browser_session_token, 'X-ArchHub-CSRF': server.browser_csrf_token})
        with urllib.request.urlopen(request, timeout=10) as response:
            assert json.load(response) == payload()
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
    'namespaces': 'using Autodesk.Revit.DB.Architecture;\nusing System.Text;\nvar b = new StringBuilder();'
                  ' b.Append(System.Math.Round(1.2)); result = b.ToString();',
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
    'exit': 'Environment.Exit(1);', 'hidden mark': 'Doc.Sa\u200bve();', 'if line': '#if A /*\n#endif\nDoc.Save(); //*/',
    'other addin': 'using Contoso.Addin;\nTool.Send();', 'empty': '  ',
}


@pytest.mark.parametrize('case', INSIDE)
def test_work_inside_the_revit_model_runs_with_no_card(monkeypatch, case):
    from nodelang.hook_decision import ask_reviews
    server, calls = _revit(monkeypatch)
    before = len(ask_reviews())
    value = _call(server, 'revit_execute_csharp', {'code': INSIDE[case]})
    assert not value.get('approvalId') and value['rows'] == ['x' * 900], value
    assert len(calls) == 1 and calls[0][:2] == ('revit', '/exec') and len(ask_reviews()) == before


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
    with pytest.raises(ToolError, match='his alone'):
        _call(server, 'revit_execute_csharp', {'code': 'Doc.SynchronizeWithCentral(a, b);'})
    assert not calls and len(ask_reviews()) == before


@pytest.mark.parametrize('kept', [True, False])
def test_one_approve_answers_the_same_request_for_good(monkeypatch, kept):
    from nodelang import command_registry
    from nodelang.hook_decision import ask_apply, ask_reviews
    server, _calls = _revit(monkeypatch)
    keep = command_registry._keep_result
    if not kept:  # the open ArchHub still has the old code: its answer is only the short one
        monkeypatch.setattr(command_registry, '_keep_result', lambda *a, **k: None)
    ask = {'path': 'again-%s.rvt' % kept}
    first = _call(server, 'revit_open_document', ask)
    assert _call(server, 'revit_open_document', ask)['approvalId'] == first['approvalId']
    card = next(row for row in ask_reviews() if row['id'] == first['approvalId'])
    ask_apply(card['id'], card['input_digest'], 'approve', decided_by='isolated test')
    monkeypatch.setattr(command_registry, '_keep_result', keep)
    server, more = _revit(monkeypatch)
    count = len(ask_reviews())
    second = _call(server, 'revit_open_document', ask)
    assert not second.get('approvalId') and not more, second  # the approved run's own answer; it did not run again
    assert second.get('rows') == ['x' * 900] if kept else second['result']
    third = _call(server, 'revit_open_document', ask)
    assert not third.get('approvalId') and len(more) == 1 and len(ask_reviews()) == count
    assert _call(server, 'revit_open_document', {'path': 'other-%s.rvt' % kept}).get('approvalId')


def test_plan_only_ask_and_off_still_hold_model_work(monkeypatch):
    from nodelang.hook_decision import SETTINGS_WRITER, write_permissions
    from nodelang import hook_decision
    server, calls = _revit(monkeypatch)
    real = hook_decision.read_permissions
    monkeypatch.setattr(hook_decision, 'read_permissions', lambda *a, **k: {**real(*a, **k), 'runMode': 'Plan only'})
    assert _call(server, 'revit_execute_csharp', {'code': 'result = 1;'}).get('approvalId') and not calls
    monkeypatch.setattr(hook_decision, 'read_permissions', real)
    for number, mode in enumerate(('Ask', 'Off')):
        write_permissions({'tools': {'revit_execute_csharp': mode}}, writer=SETTINGS_WRITER)
        assert _call(server, 'revit_execute_csharp', {'code': 'result = %d;' % (number + 2)}).get('approvalId') and not calls


def test_home_layout_saved_before_home_finished_reading_keeps_the_rest(tmp_path):
    from nodelang.nograph_server import JsonFile
    from nodelang.settings_owner import home_layout
    settings = JsonFile(tmp_path / 'settings.json', {})
    home_layout('setHomeLayout', [{'width': 320, 'collapsed': True, 'resume': 'a', 'order': ['a'], 'hidden': []}], settings)
    saved = home_layout('setHomeLayout', [{'sections': ['Today']}], settings)['homeLayout']
    assert saved == {'width': 320, 'collapsed': True, 'resume': 'a', 'order': ['a'], 'hidden': [], 'sections': ['Today']}
    with pytest.raises(ValueError, match='could not be saved'):
        home_layout('setHomeLayout', [{'unknown': 1}], settings)
