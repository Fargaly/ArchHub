"""GROUPCARD on the compiled Studio: his pending deletes from before triage (no triage, no asker) group into one Home
row; Reject all denies each one through the one decision and leaves a notice until he has seen it."""
import json
import os
import shutil
import subprocess
import tempfile
import time
import winreg
from pathlib import Path

from nodelang import hook_decision


def test_held_deletes_of_one_kind_are_one_row_and_reject_all_leaves_a_notice(tmp_path, monkeypatch):
    from test_task_session_roundtrip import _isolate, _Studio
    root = Path(__file__).resolve().parents[2]
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    subprocess.run(['node', '--max-old-space-size=512', '03.TOOLS/packaging/compile_studio.cjs'], cwd=root, check=True,
                   capture_output=True, timeout=180, creationflags=flags)
    browser_cache = os.environ.get('PLAYWRIGHT_BROWSERS_PATH', '') or subprocess.check_output(
        ['node', '-p', "require('node:path').join(require('node:os').userInfo().homedir,'AppData/Local/ms-playwright')"],
        text=True, creationflags=flags).strip()
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Volatile Environment') as key:
        short = Path(winreg.QueryValueEx(key, 'LOCALAPPDATA')[0]) / 'Temp'
    browser_temp = tempfile.mkdtemp(prefix='ah-gc-', dir=short)  # Chromium's profile paths need a short folder
    _isolate(monkeypatch, tmp_path / 'desk')
    from nodelang.nograph_server import NoGraphServer
    monkeypatch.setattr(NoGraphServer, '_probe_hosts', staticmethod(lambda: []))
    state = tmp_path / 'desk' / 'LOCALAPPDATA' / 'ArchHub'
    state.mkdir()
    held = {'revision': 1, 'holds': {}}
    for number in range(8):
        identity = 'app:ask:legacy%02d' % number
        held['holds'][identity] = {
            'id': identity, 'input_digest': 'legacy%02d' % number, 'status': 'pending', 'at': time.time() - 60 + number,
            'title': 'Delete', 'who': 'Claude', 'summary': 'this deletes files in your workspace',
            'payload': {'action': 'delete', 'what': 'Delete the trial cache %d' % number},
            'replay': {'kind': 'permit', 'tool': 'Bash', 'arguments': {'command': 'rm -rf cache%d' % number}}}
    store = hook_decision._ask_path(os.environ)
    store.parent.mkdir(parents=True, exist_ok=True)
    hook_decision._write_holds(store, held)
    server = NoGraphServer(state).start()
    client = _Studio(server)
    try:
        result = subprocess.run(['node', '02.TESTS/tests_js/group_card_live.cjs'],
                                input=json.dumps({'url': server.public_url, 'cookie': server._cookie_token,
                                                  'browserCache': browser_cache, 'count': 8,
                                                  'shots': os.environ.get('ARCHHUB_GROUP_CARD_SHOTS', '')}),
                                cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=300,
                                env={**os.environ, 'TEMP': browser_temp, 'TMP': browser_temp}, creationflags=flags)
        print(result.stdout)
        assert result.returncode == 0 and 'GROUPCARD OK' in result.stdout, result.stdout + result.stderr
        rows = hook_decision._read_holds(store)['holds']
        assert {row['status'] for row in rows.values()} == {'declined'}
        assert {row['record']['decided']['outcome'] for row in rows.values()} == {'denied'}
    finally:
        client.close()
        server.close()
        shutil.rmtree(browser_temp, ignore_errors=True)
