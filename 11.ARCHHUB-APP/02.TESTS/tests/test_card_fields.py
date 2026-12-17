"""Frozen hook-latency call: classify and render without executing its command."""
from pathlib import Path

import pytest

from nodelang import hook_decision as hooks, whatsapp_approvals
from test_security_config_asks import _rig


COMMAND = (
    'Get-Content C:/Users/fargaly/00.ARCHUB/00.GOVERNANCE/03.AGENT-HOOKS/product-hooks/pre-commit -TotalCount 160; '
    'Get-ChildItem 11.ARCHHUB-APP/.cache -File -Name | Select-Object -First 10; '
    "Get-ChildItem 11.ARCHHUB-APP/03.TOOLS/tools/codex-hook-launcher/target/debug/deps -Filter '*.exe' -Name | Select-Object -First 4; "
    'Get-Content 11.ARCHHUB-APP/02.TESTS/tests_replica/hook_latency_probe.py | Select-Object -Skip 54 -First 15; '
    'git status --short'
)


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setenv('ARCHHUB_TEST_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setattr(hooks, 'scan_secrets', lambda *a, **k: ('ok', [], 'stub'))
    monkeypatch.setattr(hooks, 'session_file', lambda event: ('', {}, {}))
    return _rig(tmp_path, hooks.APPROVED_UP_FRONT)


@pytest.mark.parametrize('vendor', ['codex', 'claude-code', 'opencode', 'gemini-cli', 'goose'])
def test_frozen_latency_inspection_is_read_only_and_never_asks(rig, vendor):
    _, work, env = rig
    command = COMMAND.replace('C:/Users/fargaly/00.ARCHUB', work.as_posix())
    event = {'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': str(work),
             'session_id': 'card-fields-' + vendor, 'hook_event_name': 'PreToolUse'}
    result = hooks.decide(event, vendor, environment=env)
    assert result['action'] == 'read', result
    assert result['verdict'] in ('allow', 'organize') and not result.get('hold'), result


@pytest.mark.parametrize('suffix', [
    '; Set-Content 00.GOVERNANCE/03.AGENT-HOOKS/product-hooks/pre-commit changed',
    '; python -c "print(1)"',
    '; git push origin main',
    '; Remove-Item important.txt',
])
def test_inspection_with_an_effect_is_not_a_read(rig, suffix):
    _, work, env = rig
    event = hooks.normalize({'tool_name': 'Bash', 'tool_input': {'command': COMMAND + suffix},
                             'cwd': str(work), 'session_id': 'boundary'}, 'codex')
    assert hooks.classify(event, env)[0] != 'read'


def frozen_row():
    return {'id': 'app:ask:fixture', 'input_digest': 'fixture', 'title': 'Run a command',
            'who': 'Codex / 00.ARCHUB / session-abcdef123456', 'taskTitle': 'Inspect hook latency',
            'scope': {'project': 'workspace:fixture', 'projectName': '00.ARCHUB'},
            'payload': {'action': 'shell', 'run': COMMAND,
                        'what': 'Run hook latency probe and the remaining requested steps',
                        'undo': 'Only if the program you run can undo it.'},
            'replay': {'kind': 'permit', 'tool': 'Bash', 'arguments': {'command': COMMAND},
                       'cwd': 'C:/Users/fargaly/00.ARCHUB/10.PRODUCT/_WIP/hook-latency'}}


def test_shared_card_context_uses_known_project_task_and_read_steps():
    card = hooks._ask_card(frozen_row())
    context = card['approvalContext']
    assert context['project'] == '00.ARCHUB'
    assert context['requester'] == 'Codex · Inspect hook latency'
    assert context['why'] == 'Inspect hook latency'
    assert context['effect'].startswith('Read ')
    assert len(context['steps']) == 5
    assert any('Read hook latency probe' in step for step in context['steps'])
    assert not any('Run hook latency probe' in step for step in context['steps'])
    text = whatsapp_approvals.card_text(card)
    for value in (context['project'], *context['requester'].split(' · '), context['effect'], context['why'], *context['steps']):
        assert value in text
    assert 'not supplied' not in text.lower()


def test_unknown_context_is_omitted_and_code_never_becomes_steps():
    context = hooks.approval_context({'payload': {'code': 'System.IO.File.WriteAllText("x", "y");'}})
    assert not context.get('project') and not context.get('why') and not context.get('steps')
    text = whatsapp_approvals.card_text({'payload': {}})
    assert 'not supplied' not in text.lower()


def test_probe_execution_steps_include_agent_count_and_output():
    context = hooks.approval_context({'where': '00.ARCHUB', 'payload': {
        'action': 'shell', 'run': 'python hook_latency_probe.py --agents 12 --output results.json'}})
    assert context['steps'] == ['Run hook latency probe with 12 agents', 'Write results to results.json']


def test_placeholder_values_do_not_survive_shared_projection():
    context = hooks.approval_context({'project': 'Not supplied', 'why': 'Not supplied',
                                     'steps': ['Steps not supplied']})
    assert not any(context.get(key) for key in ('project', 'why', 'steps'))


def test_home_renders_shared_context_and_omits_unknown_rows_in_chromium():
    from playwright.sync_api import sync_playwright
    studio = Path(__file__).resolve().parents[2] / '01.APP/nodelang/studio'
    card = hooks._ask_card(frozen_row())
    with sync_playwright() as browser_tools:
        browser = browser_tools.chromium.launch(headless=True, executable_path='C:/Users/fargaly/AppData/Local/ms-playwright/chromium-1228/chrome-win64/chrome.exe')
        try:
            page = browser.new_page()
            page.set_content('<div id="root"></div>')
            for name in ('react.js', 'react-dom.js', 'babel.js'):
                page.add_script_tag(path=str(studio / 'vendor' / name))
            page.evaluate('''() => {window.AH={};window.AH_DS={};window.registerActions=()=>{};window.ArchHubAPI={
                approvalContext:c=>c.approvalContext,approvalSummary:c=>c.payload?.what||c.title||'',
                approvalMeta:()=>'',approvalCode:()=>''};}''')
            page.evaluate('source => (0,eval)(Babel.transform(source,{presets:["react"]}).code)',
                          (studio / 'ui.jsx').read_text(encoding='utf-8'))
            page.evaluate('''card => {window.root=ReactDOM.createRoot(document.getElementById('root'));
                ReactDOM.flushSync(()=>root.render(React.createElement(UI.ApprovalDescription,{card})));}''', card)
            rendered = page.locator('[data-approval-context]').inner_text()
            assert 'Project: 00.ARCHUB' in rendered
            assert 'Requested by: Codex · Inspect hook latency' in rendered
            assert 'Why: Inspect hook latency' in rendered
            assert 'Read hook latency probe' in rendered and 'Not supplied' not in rendered
            page.evaluate('''() => ReactDOM.flushSync(()=>root.render(React.createElement(UI.ApprovalDescription,
                {card:{approvalContext:{project:'',requester:'',effect:'',why:'',steps:[]}}})))''')
            assert page.locator('[data-approval-context]').inner_text() == ''
        finally:
            browser.close()
