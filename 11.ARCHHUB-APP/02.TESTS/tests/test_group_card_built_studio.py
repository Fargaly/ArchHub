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


def test_a_group_card_shows_each_request_in_full_before_approve(tmp_path, monkeypatch):
    """Card rule (what, who, where): three posts held through the real hook decision from one asker form one group.
    Home's group row and the Canvas Workshop dock show each one's exact text and destination; its Approve waits until
    every request has rendered."""
    from test_task_session_roundtrip import _isolate, _Studio
    from test_approve_payload import _ask_first
    root = Path(__file__).resolve().parents[2]
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    subprocess.run(['node', '--max-old-space-size=512', '03.TOOLS/packaging/compile_studio.cjs'], cwd=root, check=True,
                   capture_output=True, timeout=180, creationflags=flags)
    browser_cache = os.environ.get('PLAYWRIGHT_BROWSERS_PATH', '') or subprocess.check_output(
        ['node', '-p', "require('node:path').join(require('node:os').userInfo().homedir,'AppData/Local/ms-playwright')"],
        text=True, creationflags=flags).strip()
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Volatile Environment') as key:
        short = Path(winreg.QueryValueEx(key, 'LOCALAPPDATA')[0]) / 'Temp'
    browser_temp = tempfile.mkdtemp(prefix='ah-gr-', dir=short)
    _isolate(monkeypatch, tmp_path / 'desk')
    from nodelang.nograph_server import NoGraphServer
    monkeypatch.setattr(NoGraphServer, '_probe_hosts', staticmethod(lambda: []))
    state = tmp_path / 'desk' / 'LOCALAPPDATA' / 'ArchHub'
    state.mkdir()
    _ask_first()
    texts = ['Door schedule is out for review. Level 2 doors now match the fire strategy; comments by Friday.',
             'Stair core section updated:\nriser 165 mm, going 280 mm.', 'Site visit moved to Thursday 09:00.']
    held = [hook_decision.decide({'tool_name': 'connector.call', 'session_id': 'native-group', 'cwd': str(tmp_path),
                                  'tool_input': {'connector': 'linkedin', 'action': 'post', 'arguments': {
                                      'platform': 'LinkedIn', 'account': 'ArchHub page', 'text': text}}}, 'claude-code')
            for text in texts]
    assert all(h['verdict'] == 'ask' and h['hold'] for h in held), held
    groups = [g for g in hook_decision.ask_groups() if g['status'] == 'pending']
    assert len(groups) == 1 and [m['id'] for m in groups[0]['members']] == [h['hold'] for h in held], groups
    assert [m['text'] for m in groups[0]['members']] == texts  # the owner carries each request's full text
    server = NoGraphServer(state).start()
    client = _Studio(server)
    try:
        task = client.workshop('createTask', 'Door schedule release')['taskId']  # a session whose Canvas has the dock
        client.workshop('openTaskGraph', task)
        members = [{'id': h['hold'], 'text': text, 'to': 'LinkedIn · ArchHub page'} for h, text in zip(held, texts)]
        result = subprocess.run(['node', '02.TESTS/tests_js/group_readable_live.cjs'],
                                input=json.dumps({'url': server.public_url, 'cookie': server._cookie_token,
                                                  'browserCache': browser_cache, 'members': members, 'task': task,
                                                  'shots': os.environ.get('ARCHHUB_GROUP_CARD_SHOTS', '')}),
                                cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=300,
                                env={**os.environ, 'TEMP': browser_temp, 'TMP': browser_temp}, creationflags=flags)
        print(result.stdout)
        assert result.returncode == 0 and 'GROUPREAD OK' in result.stdout, result.stdout + result.stderr
    finally:
        client.close()
        server.close()
        shutil.rmtree(browser_temp, ignore_errors=True)
