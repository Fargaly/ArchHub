"""Approve on phone in a real browser: the Settings rows on the compiled Studio, and the archhub.io phone page."""
import json
import os
import shutil
import subprocess
import tempfile
import winreg
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def _browser(script_input):
    cache = os.environ.get('PLAYWRIGHT_BROWSERS_PATH', '') or subprocess.check_output(
        ['node', '-p', "require('node:path').join(require('node:os').userInfo().homedir,'AppData/Local/ms-playwright')"],
        text=True, creationflags=NO_WINDOW).strip()
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Volatile Environment') as key:
        temp = tempfile.mkdtemp(prefix='ah-ph-', dir=Path(winreg.QueryValueEx(key, 'LOCALAPPDATA')[0]) / 'Temp')
    try:
        return subprocess.run(['node', '02.TESTS/tests_js/phone_approve_live.cjs'],
                              input=json.dumps({**script_input, 'browserCache': cache,
                                                'shots': os.environ.get('ARCHHUB_PHONE_SHOTS', '')}),
                              cwd=ROOT, capture_output=True, text=True, encoding='utf-8', timeout=300,
                              env={**os.environ, 'TEMP': temp, 'TMP': temp}, creationflags=NO_WINDOW)
    finally:
        shutil.rmtree(temp, ignore_errors=True)


def test_phone_rows_are_real_settings_controls_on_the_compiled_studio(tmp_path, monkeypatch):
    from test_task_session_roundtrip import _isolate
    subprocess.run(['node', '--max-old-space-size=512', '03.TOOLS/packaging/compile_studio.cjs'], cwd=ROOT, check=True,
                   capture_output=True, timeout=180, creationflags=NO_WINDOW)
    _isolate(monkeypatch, tmp_path / 'desk')
    from nodelang.nograph_server import NoGraphServer
    monkeypatch.setattr(NoGraphServer, '_probe_hosts', staticmethod(lambda: []))
    state = tmp_path / 'desk' / 'LOCALAPPDATA' / 'ArchHub'
    (state / 'settings').mkdir(parents=True, exist_ok=True)
    server = NoGraphServer(state).start()
    try:
        result = _browser({'mode': 'settings', 'url': server.public_url, 'cookie': server._cookie_token})
        print(result.stdout)
        assert result.returncode == 0 and 'PHONEAPPROVE SETTINGS OK' in result.stdout, result.stdout + result.stderr
        from nodelang.settings_owner import declared_setting
        assert declared_setting('Connections.Ask on the phone') is True  # re-read from the Settings owner file
    finally:
        server.close()


def test_the_phone_page_shows_the_designed_card_and_approves_the_exact_card():
    spec = spec_from_file_location('phone_page', ROOT.parent / '13.COCKPIT-CLOUD' / 'cloud_backend' / 'phone_page.py')
    page = module_from_spec(spec)
    spec.loader.exec_module(page)
    card = {'id': 'ask-1', 'digest': 'd-1', 'title': 'Send the tender email', 'who': 'Claude Code',
            'summary': 'To the client, with the drawing list', 'session': 'Tender pack', 'where': 'Tower A', 'secondsLeft': 96}
    result = _browser({'mode': 'phone', 'page': page.PAGE, 'card': card})
    print(result.stdout)
    assert result.returncode == 0 and 'PHONEAPPROVE PHONE OK' in result.stdout, result.stdout + result.stderr
