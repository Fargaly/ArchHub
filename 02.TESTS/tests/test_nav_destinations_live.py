"""Every shell control goes where the design says: compiled Studio on a seeded temporary Workshop, real clicks."""
import json
import os
from pathlib import Path
import subprocess

from test_task_session_roundtrip import _isolate, _Studio


def test_nav(tmp_path, monkeypatch):
    """Every shell control goes where the design says (a short name: Chrome's profile path under tmp_path must stay below MAX_PATH)."""
    browser_cache = os.environ.get('PLAYWRIGHT_BROWSERS_PATH', '')
    if not browser_cache:
        browser_cache = subprocess.check_output(['node', '-p', "require('node:path').join(require('node:os').userInfo().homedir,'AppData/Local/ms-playwright')"], text=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).strip()
    _isolate(monkeypatch, tmp_path / 'desk')
    from nodelang.nograph_server import NoGraphServer

    monkeypatch.setattr(NoGraphServer, '_probe_hosts', staticmethod(lambda: []))
    state = tmp_path / 'desk' / 'LOCALAPPDATA' / 'ArchHub'
    state.mkdir()
    monkeypatch.setenv('ARCHHUB_TEST_STATE_DIR', str(state))
    server = NoGraphServer(state).start()
    client = _Studio(server)
    try:
        client.workshop('openTaskGraph', client.workshop('createTask', 'Drawing set review')['taskId'])
        result = subprocess.run(
            ['node', '02.TESTS/tests_js/nav_destinations_live.cjs'],
            input=json.dumps({'url': server.public_url, 'cookie': server._cookie_token, 'browserCache': browser_cache}),
            cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, encoding='utf-8', timeout=300,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        print(result.stdout.encode('ascii', 'backslashreplace').decode('ascii'))  # the console may be cp1252
        assert result.returncode == 0, result.stdout + result.stderr
    finally:
        client.close()
        server.close()
