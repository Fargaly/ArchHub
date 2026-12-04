"""The design-parametric audit's build list (PROOF/design-parametric-audit/gaps.json): each gap in the compiled Studio
on a seeded isolated Workshop, one test per gap. The browser part is 02.TESTS/tests_js/design_gaps.cjs."""
import json
import os
from pathlib import Path
import subprocess

import pytest

from test_task_session_roundtrip import _isolate, _Studio

TASK = 'Check the model against the office standard'


@pytest.fixture
def studio(tmp_path, monkeypatch):
    browser_cache = os.environ.get('PLAYWRIGHT_BROWSERS_PATH', '') or subprocess.check_output(
        ['node', '-p', "require('node:path').join(require('node:os').userInfo().homedir,'AppData/Local/ms-playwright')"],
        text=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).strip()
    browser_env = dict(os.environ)  # the browser keeps the short session TEMP: the isolated one is past Windows' path limit
    _isolate(monkeypatch, tmp_path / 'desk')  # after the browser path: it moves USERPROFILE
    from nodelang.nograph_server import NoGraphServer
    monkeypatch.setattr(NoGraphServer, '_probe_hosts', staticmethod(lambda: []))
    state = tmp_path / 'desk' / 'LOCALAPPDATA' / 'ArchHub'
    state.mkdir()
    server = NoGraphServer(state).start()
    client = _Studio(server)
    client.workshop('createTask', TASK)

    def run(gap):
        result = subprocess.run(
            ['node', '02.TESTS/tests_js/design_gaps.cjs'],
            input=json.dumps({'url': server.public_url, 'cookie': server._cookie_token, 'browserCache': browser_cache, 'gap': gap,
                              'task': TASK, 'shots': os.environ.get('ARCHHUB_GAP_SHOTS', '')}),
            cwd=Path(__file__).resolve().parents[2], env=browser_env, capture_output=True, text=True, encoding='utf-8', timeout=300,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        print(result.stdout)
        assert result.returncode == 0, result.stdout + result.stderr
        return state
    try:
        yield run
    finally:
        client.close()
        server.close()


def test_gap01_home_remove_block_has_undo(studio):
    studio('home-undo')


def test_gap04_right_panel_width_owner_takes_the_design_limits(tmp_path):
    """Design app.js:31: Right panel width 240 to 560 px; the Inspector width owner keeps and refuses at those limits."""
    from nodelang.nograph_server import JsonFile, Refused
    from nodelang.settings_owner import appearance_settings
    owner = JsonFile(tmp_path / 'settings.json', {})
    for value in (240, 560):
        appearance_settings('setAppearance', ('Appearance.Inspector width', value), owner)
        assert owner.read()['appearanceInspectorWidth'] == value
    for value in (239, 561):
        with pytest.raises(Refused):
            appearance_settings('setAppearance', ('Appearance.Inspector width', value), owner)
    assert owner.read()['appearanceInspectorWidth'] == 560


def test_gap05_06_inspector_shows_this_task_on_an_open_canvas(studio):
    studio('inspector-task')


def test_gap07_08_09_session_tab_density_and_actions(studio):
    studio('session-tab')


def test_gap10_11_session_node_header_and_sockets(studio):
    studio('session-node')


def test_gap15_16_17_settings_put_on_canvas(studio):
    studio('settings-put')


def test_gap18_settings_on_this_page_answers_in_view(studio):
    studio('settings-outline')


def test_gap23_home_composer_has_no_agent_pill(studio):
    studio('home-composer')


def test_receipts_copy_report_says_when_the_clipboard_refuses(studio):
    studio('receipts-copy')
