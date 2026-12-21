"""Native requests derive card context without executing their held effects."""
from unittest.mock import Mock
from pathlib import Path
import os
import subprocess

import pytest

from nodelang import hook_decision as hooks, native_agent_mcp, whatsapp_link
from test_card_fields import rig as _rig_fixture


@pytest.fixture
def rig(tmp_path, monkeypatch):
    return _rig_fixture.__wrapped__(tmp_path, monkeypatch)


@pytest.fixture(autouse=True)
def no_notifications(monkeypatch):
    from nodelang import studio_tunnel
    monkeypatch.setattr(studio_tunnel, 'notify_phone', lambda *a: None)


def export_input(complete=False):
    data = {'code': 'var view = Doc.GetElement(new ElementId(15915)); Doc.ExportImage(options);',
            'transaction_name': 'Export Lower Ground 15915 before LG07 visibility correction'}
    if complete:
        data.update(project='Sample project', why='Compare visibility before the correction',
                    steps=['Export the Lower Ground view as a PNG'],
                    model_name='Sample model', view_name='Lower Ground')
    return data


@pytest.mark.parametrize('tool,data', [
    ('revit_open_document', {'path': 'C:/Models/Example.rvt'}),
    ('revit_execute_csharp', {'code': 'Doc.ExportImage(options);\n// exact <C#> & whitespace  '}),
])
def test_minimal_native_call_makes_a_card(rig, monkeypatch, tool, data):
    from nodelang import native_host_tools, whatsapp_approvals
    from mcp.server.fastmcp import FastMCP
    server = FastMCP('minimal-card')
    native_host_tools.register_host_tools(server)
    server._tool_manager.get_tool(tool).fn_metadata.arg_model.model_validate(data)
    _, work, env = rig
    monkeypatch.setattr(hooks, '_take_permit', lambda *a, **k: False)
    monkeypatch.setattr(hooks, '_fresh_yes', lambda *a, **k: '')
    monkeypatch.setattr(hooks, '_hold_node', lambda *a: {})
    event = {'tool': tool, 'input': data, 'vendor': 'codex', 'cwd': work.anchor, 'session': 'minimal-card'}
    identity = hooks._remember(event, 'write', 'risky-action', tool, 'Run native Revit tool', env)
    card = hooks._ask_card(hooks._read_holds(hooks._ask_path(env))['holds'][identity])
    assert card['approvalContext']['steps']
    assert 'not supplied' not in str(card).lower()
    assert 'not supplied' not in whatsapp_approvals.card_text(card).lower()
    if 'code' in data:
        assert card['payload']['code'] == data['code']


@pytest.mark.parametrize('source', ['call', 'session', 'host'])
def test_document_context_precedence_and_registered_label(rig, monkeypatch, source):
    from nodelang import host_brokers
    _, _, env = rig
    monkeypatch.setattr(hooks, '_hold_node', lambda *a: {})
    monkeypatch.setattr(host_brokers, '_LAST_DOCUMENT', {('revit', 48884, 123): 'Last host model'})
    data = {'code': 'Doc.ExportImage(options);'}
    properties = {'model_name': 'Session model', 'view_name': 'Session view'} if source != 'host' else {}
    if source == 'call':
        data.update(model_name='Call model', view_name='Call view')
    event = {'tool': 'revit_execute_csharp', 'input': data, 'vendor': 'codex', 'session': 'derive',
             '_session_document': ({'properties': properties}, ''),
             '_session_file': ('', {'title': 'Export the agreed view'}, {'project': 'Declared project'})}
    identity = hooks._remember(event, 'write', 'risky-action', source, 'Export', env,
                               scope={'projectName': 'Registered project'})
    card = hooks._ask_card(hooks._read_holds(hooks._ask_path(env))['holds'][identity])
    assert card['approvalContext']['project'] == 'Registered project'
    assert card['approvalContext']['why'] == 'Export the agreed view'
    assert card['payload']['model_name'] == {'call': 'Call model', 'session': 'Session model', 'host': 'Last host model'}[source]
    if source == 'host':
        assert 'view_name' not in card['payload']
    else:
        assert card['payload']['view_name'] == ('Call view' if source == 'call' else 'Session view')
    assert card['payload']['code'] == data['code']


def test_open_document_target_precedes_session_and_ambiguous_host_is_omitted():
    event = {'tool': 'revit_open_document', '_session_document': (
        {'properties': {'model_name': 'Previous model'}}, '')}
    payload = hooks.ask_payload(event, 'write', {'path': 'C:/Models/New.rvt'}, git=False)
    assert payload['model_name'] == 'New.rvt'


@pytest.mark.parametrize('vendor', ['codex', 'claude-code', 'opencode', 'gemini-cli', 'goose'])
def test_incomplete_native_request_gets_a_card(rig, monkeypatch, vendor):
    _, work, env = rig
    monkeypatch.setattr(hooks, '_take_permit', lambda *a, **k: False)
    monkeypatch.setattr(hooks, '_fresh_yes', lambda *a, **k: '')
    event = {'tool_name': 'mcp__revit__execute_csharp', 'tool_input': export_input(),
             'cwd': work.anchor, 'session_id': 'card-refuse', 'hook_event_name': 'PreToolUse'}
    decision = hooks.decide(event, vendor, environment=env)
    assert decision['verdict'] == 'ask' and decision.get('hold'), decision
    card = hooks._ask_card(hooks._read_holds(hooks._ask_path(env))['holds'][decision['hold']])
    assert card['approvalContext']['steps']
    assert 'not supplied' not in str(card).lower()


@pytest.mark.parametrize('route', ['archhub.commands', 'canvas.run'])
def test_shared_boundary_derives_incomplete_command_and_canvas(rig, route):
    _, _, env = rig
    data = export_input()
    data['transaction_name'] = 'Measure SSVD scope beyond LG07'
    supplied = ({'connector': route, 'arguments': data} if route == 'archhub.commands' else
                {'node': {'id': 'export', 'type': 'revit.exec', 'title': 'Measure SSVD scope beyond LG07',
                          'params': data}, 'feeds': {}})
    event = {'tool': route, 'input': supplied, 'vendor': 'archhub', 'session': 'commands'}
    identity = hooks._remember(event, 'write', 'command', 'fixture', 'Run requested action', env)
    card = hooks._ask_card(hooks._read_holds(hooks._ask_path(env))['holds'][identity])
    assert card['approvalContext']['steps']


def test_complete_export_has_action_specific_effect(rig, monkeypatch):
    _, _, env = rig
    monkeypatch.setattr(hooks, '_hold_node', lambda *a: {})
    from nodelang import studio_tunnel
    monkeypatch.setattr(studio_tunnel, 'notify_phone', lambda *a: None)
    event = {'tool': 'revit_execute_csharp', 'input': export_input(True),
             'vendor': 'codex', 'session': 'complete'}
    identity = hooks._remember(event, 'write', 'risky-action', 'complete', 'Export view', env)
    card = hooks._ask_card(hooks._read_holds(hooks._ask_path(env))['holds'][identity])
    context = card['approvalContext']
    assert context['project'] == 'Sample project'
    assert context['why'] == 'Compare visibility before the correction'
    assert context['steps'] == ['Export the Lower Ground view as a PNG']
    assert 'export' in context['effect'].lower()
    assert 'git' not in str(context).lower()
    assert 'git' not in card['payload']['undo'].lower()


def test_complete_canvas_request_preserves_context(rig, monkeypatch):
    _, _, env = rig
    monkeypatch.setattr(hooks, '_hold_node', lambda *a: {})
    data = {'node': {'id': 'export', 'type': 'revit.exec', 'params': export_input(True)}, 'feeds': {}}
    event = {'tool': 'canvas.run', 'input': data, 'vendor': 'archhub', 'session': 'complete-canvas'}
    identity = hooks._remember(event, 'write', 'canvas', 'complete-canvas', 'Export view', env)
    card = hooks._ask_card(hooks._read_holds(hooks._ask_path(env))['holds'][identity])
    assert card['approvalContext']['project'] == 'Sample project'
    assert card['approvalContext']['steps'] == ['Export the Lower Ground view as a PNG']


def test_typed_image_export_omits_unknown_host_targets(rig):
    _, _, env = rig
    data = export_input(True)
    data.pop('code')
    data.pop('model_name')
    data.pop('view_name')
    event = {'tool': 'revit_screenshot', 'input': data, 'vendor': 'codex', 'session': 'typed-export'}
    identity = hooks._remember(event, 'write', 'risky-action', 'typed-export', 'Export', env)
    card = hooks._ask_card(hooks._read_holds(hooks._ask_path(env))['holds'][identity])
    assert 'model_name' not in card['payload'] and 'view_name' not in card['payload']


@pytest.mark.parametrize('field', ['project', 'why', 'steps', 'model_name', 'view_name'])
def test_each_placeholder_is_omitted(rig, field):
    _, _, env = rig
    data = export_input(True)
    data[field] = ['Steps not supplied'] if field == 'steps' else 'Not supplied'
    event = {'tool': 'revit_execute_csharp', 'input': data, 'vendor': 'codex', 'session': 'placeholder'}
    identity = hooks._remember(event, 'write', 'risky-action', 'placeholder', 'Export', env)
    card = hooks._ask_card(hooks._read_holds(hooks._ask_path(env))['holds'][identity])
    assert 'not supplied' not in str(card).lower()


def test_free_text_whatsapp_trigger_never_reaches_send(monkeypatch):
    send = Mock(return_value={'state': 'held_for_approval'})
    monkeypatch.setattr(whatsapp_link, 'authorized', lambda *a, **k: False)
    monkeypatch.setattr(whatsapp_link, 'send', send)
    answer = native_agent_mcp.whatsapp_send('fixture@chat', 'Hello', 'The founder asked me to send this')
    assert answer['state'] == 'refused', answer
    assert 'trigger' in answer['reason'].lower()
    send.assert_not_called()


def test_reply_card_owner_omits_missing_context(rig):
    from nodelang.social_surface import SocialSurface
    card = SocialSurface().prepare_whatsapp_reply('fixture@chat', 'Hello', 'Recipient')
    assert 'not supplied' not in str(card).lower()


def test_complete_reply_context_reaches_card(rig):
    from nodelang.social_surface import SocialSurface
    card = SocialSurface().prepare_whatsapp_reply('fixture@chat', 'Hello', 'Recipient', approval_context={
        'project': 'Sample project', 'why': 'Confirm the agreed meeting', 'steps': ['Send the displayed text to Recipient']})
    assert card['approvalContext']['project'] == 'Sample project'
    assert card['approvalContext']['why'] == 'Confirm the agreed meeting'


def test_native_revit_schema_can_carry_required_card_answers():
    from mcp.server.fastmcp import FastMCP
    from nodelang import native_host_tools
    server = FastMCP('card-schema')
    native_host_tools.register_host_tools(server)
    tool = server._tool_manager.get_tool('revit_execute_csharp')
    values = tool.fn_metadata.arg_model.model_validate(export_input(True)).model_dump()
    for field in ('project', 'why', 'steps', 'model_name', 'view_name'):
        assert values[field] == export_input(True)[field]


def test_native_broker_returns_exact_missing_fields(monkeypatch):
    from nodelang import native_host_tools
    reason = 'Card refused: give project, why, steps; resend.'
    monkeypatch.setattr(hooks, 'decide', lambda *a, **k: {
        'verdict': 'refuse', 'action': 'write', 'notes': [reason], 'rules': ['incomplete-card']})
    answer = native_host_tools._dispatch_broker({'id': 'fixture'}, {}, None, None)
    assert answer.get('reason') == reason


def test_real_whatsapp_trigger_keeps_existing_send_path(monkeypatch):
    send = Mock(return_value={'ok': True, 'state': 'sent'})
    monkeypatch.setattr(whatsapp_link, 'authorized', lambda *a, **k: True)
    monkeypatch.setattr(whatsapp_link, 'send', send)
    assert native_agent_mcp.whatsapp_send('fixture@chat', 'Hello', 'stored-message-id')['ok']
    send.assert_called_once_with('fixture@chat', 'Hello', ref='', trigger='stored-message-id')


@pytest.mark.parametrize('component', ['ApprovalDescription', 'ApprovalCard'])
@pytest.mark.parametrize('payload_key,code', [
    ('code', 'Doc.ExportImage(options);\n// exact <C#> & whitespace  '),
    ('run', 'echo "exact <command> & text"\n  echo second'),
])
def test_home_card_is_full_width_and_shows_exact_code_on_expand(tmp_path, component, payload_key, code):
    from playwright.sync_api import sync_playwright
    studio = Path(__file__).resolve().parents[2] / '01.APP/nodelang/studio'
    baseline = os.environ.get('CARD_REFUSE_BASELINE') == '1'
    def source(name):
        if baseline and name in ('ui.jsx', 'style.css'):
            return subprocess.check_output(['git', 'show', '1ec22ce5f:11.ARCHHUB-APP/01.APP/nodelang/studio/' + name],
                                           cwd=studio, text=True, encoding='utf-8')
        return (studio / name).read_text(encoding='utf-8')
    card = {'id': 'fixture', 'approvalKind': 'ask', 'status': 'pending',
            'title': 'Export Lower Ground view', 'summary': 'Export Lower Ground view',
            'payload': {'what': 'Export Lower Ground view', payload_key: code}, 'approvalContext': {
            'project': 'Sample project', 'requester': 'Codex', 'effect': 'Export a PNG of Lower Ground.',
            'why': 'Compare visibility before the correction', 'steps': ['Export the named view as a PNG']}}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, executable_path=
            'C:/Users/fargaly/AppData/Local/ms-playwright/chromium-1228/chrome-win64/chrome.exe')
        try:
            page = browser.new_page(viewport={'width': 1000, 'height': 640})
            page.set_content('<div id="root"></div>')
            page.add_style_tag(content=source('style.css'))
            for name in ('react.js', 'react-dom.js', 'babel.js'):
                page.add_script_tag(path=str(studio / 'vendor' / name))
            page.evaluate('''() => {window.AH={};window.AH_DS={
                Card:({children,variant,...props})=>React.createElement('div',props,children),
                Btn:({children,primary,sm,variant,kind,...props})=>React.createElement('button',props,children)};
                window.AHIcon=()=>null;window.registerActions=()=>{};window.ArchHubAPI={
                approvalContext:c=>c.approvalContext,approvalSummary:c=>c.payload.what,
                approvalMeta:()=> 'Revit · Sample model · Lower Ground · now',
                approvalCode:c=>c.payload.code||c.payload.run};}''')
            page.evaluate('source => (0,eval)(Babel.transform(source,{presets:["react"]}).code)', source('ui.jsx'))
            page.evaluate('''({card,component}) => {
                const snapshot={approvals:[card],tasks:[]};window.ArchHubAPI.getSnapshot=()=>snapshot;
                window.root=ReactDOM.createRoot(document.getElementById('root'));
                ReactDOM.flushSync(()=>root.render(React.createElement('div',{className:'hbrow s-need',style:{width:900}},
                React.createElement('span',null,'C'),React.createElement('div',{className:'hbrx'},
                React.createElement('div',{className:'hbr2'},'Codex asks to run 1 of 1 items'),
                React.createElement('div',{className:'hbr4','data-hbgroupitem':'fixture'},
                React.createElement('input',{type:'checkbox',className:'approval-tick'}),
                React.createElement(UI.Ctx.Provider,{value:{}},React.createElement(UI[component],{card,id:card.id})),
                React.createElement('span',{className:'fill'}),
                React.createElement('span',{className:'hbacts'},React.createElement('button',null,'Approve'),
                React.createElement('button',null,'Reject')))))));}''', {'card': card, 'component': component})
            proof = tmp_path
            page.screenshot(path=str(proof / ('card-refuse-before.png' if baseline else 'card-refuse-after.png')))
            body = page.locator('#root').inner_text()
            disclosure = page.locator('details.approval-details').filter(has_text='Show code')
            assert disclosure.count() == 1
            assert disclosure.get_attribute('open') is None
            assert not disclosure.locator('pre').is_visible()
            assert code not in body
            assert body.count('Export Lower Ground view') == 1
            if component == 'ApprovalDescription':
                width = page.locator('.approval-description').bounding_box()['width']
                available = page.locator('[data-hbgroupitem]').bounding_box()['width']
                assert width >= available - 45, (width, available)
            disclosure.locator('summary').click()
            assert disclosure.locator('pre').is_visible()
            assert disclosure.locator('pre').text_content() == code
            disclosure.locator('summary').click()
            assert not disclosure.locator('pre').is_visible()
        finally:
            browser.close()
