"""SETTINGS5 / F32: Settings › Agents is one named row per agent app with live state."""
from __future__ import annotations

import types


def test_agent_apps_roster_labels_match_book_and_f32():
    from nodelang.agent_runtime_registry import AGENT_APPS
    assert AGENT_APPS == (
        ('claude', 'Claude Code'),
        ('codex', 'Codex'),
        ('opencode', 'OpenCode'),
        ('gemini', 'Gemini CLI'),
        ('goose', 'BABOOM'),
        ('antigravity', 'Antigravity'),
    )


def test_list_agents_always_returns_one_row_per_agent_app(monkeypatch):
    from nodelang import nograph_server as server

    monkeypatch.setattr(server, '_declarations', lambda: [])
    monkeypatch.setattr(server, '_SERVER', types.SimpleNamespace(
        _live_agents=types.SimpleNamespace(get=lambda: {'processes': [], 'complete': True})))
    rows = server._list_agents()
    assert [row['id'] for row in rows] == ['claude', 'codex', 'opencode', 'gemini', 'goose', 'antigravity']
    assert [row['name'] for row in rows] == [
        'Claude Code', 'Codex', 'OpenCode', 'Gemini CLI', 'BABOOM', 'Antigravity']
    assert all(row['presence'] == 'stopped' for row in rows)
    assert all(row['status_text'] == 'Not running' for row in rows)
    assert all(row['task'] == 'Connect' for row in rows)
    assert all(row['evidence'] == 'roster' for row in rows)
    joined = ' '.join(row['status_text'] + ' ' + row['task'] + ' ' + row['name'] for row in rows)
    assert 'Runtime-' not in joined
    assert 'No live presence' not in joined


def test_list_agents_merges_live_process_into_roster_row(monkeypatch):
    from nodelang import nograph_server as server

    monkeypatch.setattr(server, '_declarations', lambda: [
        {'root': 'root-claude', 'runtime': 'claude', 'app': 'claude', 'status': 'working',
         'task': 'Repair settings', 'request_id': 'req-1', 'current': True}])
    monkeypatch.setattr(server, '_SERVER', types.SimpleNamespace(
        _live_agents=types.SimpleNamespace(get=lambda: {
            'processes': [{'runtime': 'claude', 'pid': 1}], 'complete': True})))
    rows = {row['id']: row for row in server._list_agents()}
    assert rows['claude']['presence'] == 'working'
    assert rows['claude']['status_text'] == 'Working'
    assert rows['claude']['task'] == 'Repair settings'
    assert rows['claude']['evidence'] == 'process'
    assert rows['claude']['session_count'] == 1
    assert rows['codex']['presence'] == 'stopped'
    assert rows['codex']['task'] == 'Connect'


def test_agents_canvas_does_not_invent_sessions_for_idle_roster(tmp_path, monkeypatch):
    from nodelang import nograph_server as server
    from nodelang.workshop_mailbox import application_history

    for name in ('USERPROFILE', 'HOME', 'LOCALAPPDATA', 'APPDATA', 'TEMP', 'TMP'):
        directory = tmp_path / name
        directory.mkdir()
        monkeypatch.setenv(name, str(directory))
    monkeypatch.setenv('ARCHHUB_TEST_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setattr(server, '_list_agents', lambda: [
        {'id': 'claude', 'runtime': 'claude', 'name': 'Claude Code', 'presence': 'stopped',
         'evidence': 'roster'},
        {'id': 'codex', 'runtime': 'codex', 'name': 'Codex', 'presence': 'idle',
         'evidence': 'process', 'session_count': 1}])
    with application_history(database=tmp_path / 'messages.sqlite3') as history:
        monkeypatch.setattr(
            'nodelang.workshop_mailbox.profile_database',
            lambda: __import__('pathlib').Path(history._db.execute('PRAGMA database_list').fetchone()[2]))
        graph = server.r_agents_canvas(None, None)
    vendors = [row['vendor'] for row in graph['sessions']]
    assert 'claude' not in vendors
    assert vendors.count('codex') == 1


def _connect(monkeypatch, tmp_path, *, found=True, signed_in=True, presence='stopped'):
    from nodelang import model_router, nograph_server as server

    opened = []
    monkeypatch.setattr(server, '_list_agents', lambda: [
        {'id': name, 'presence': presence} for name in ('claude', 'codex', 'opencode', 'gemini', 'goose', 'antigravity')])
    monkeypatch.setattr(server, '_SERVER', types.SimpleNamespace(
        state_dir=tmp_path, public_url='http://127.0.0.1:1', require_desktop_access=None))
    monkeypatch.setattr(model_router, 'find_assistant', lambda executable, environ=None: 'agent.exe' if found else None)
    monkeypatch.setattr(model_router, 'cli_signed_in', lambda row: signed_in)
    monkeypatch.setattr(model_router, 'sign_in_launch', lambda row: opened.append(('sign in', row)) or {'opened': True})
    monkeypatch.setattr(model_router, 'start_assistant', lambda row: opened.append(('start', row)) or {'opened': True})
    return server._connect_agent, opened


def test_connect_names_the_next_step_and_opens_nothing_until_it_is_asked_to(monkeypatch, tmp_path):
    connect, opened = _connect(monkeypatch, tmp_path)
    assert connect('claude', act=False) == {'step': 'start'} and opened == []
    assert connect('claude', act=True)['step'] == 'start' and opened == [('start', 'claude-code')]


def test_connect_signs_in_first_when_the_agent_is_signed_out(monkeypatch, tmp_path):
    connect, opened = _connect(monkeypatch, tmp_path, signed_in=False)
    assert connect('codex', act=True)['step'] == 'sign_in' and opened == [('sign in', 'codex')]


def test_connect_installs_a_missing_agent_and_leaves_a_running_one_alone(monkeypatch, tmp_path):
    connect, opened = _connect(monkeypatch, tmp_path, found=False)
    assert connect('gemini', act=True) == {'step': 'install', 'dependency': 'gemini-cli'}
    connect, opened = _connect(monkeypatch, tmp_path, presence='idle')
    assert connect('gemini', act=True) == {'step': 'ready'} and opened == []


def test_connect_starts_baboom_and_shows_his_own_reason_when_he_cannot(monkeypatch, tmp_path):
    import pytest
    from nodelang import baboom_nograph, nograph_server as server

    connect, _opened = _connect(monkeypatch, tmp_path)
    started = []
    monkeypatch.setattr(baboom_nograph, 'start', lambda *args, **kwargs: started.append(args) or object())
    assert connect('goose', act=False) == {'step': 'start'} and started == []
    assert connect('goose', act=True) == {'step': 'start'} and started[0][0] == tmp_path
    monkeypatch.setattr(baboom_nograph, 'start', lambda *args, **kwargs: None)
    monkeypatch.setitem(baboom_nograph._STATE, 'error', 'The packaged Goose brain is missing.')
    with pytest.raises(server.Refused, match='packaged Goose brain is missing'):
        connect('goose', act=True)
    # A Workshop busy for longer than the button waits: Connect answers, and the start goes on by itself.
    import threading
    free = threading.Event()
    monkeypatch.setattr(server, '_CONNECT_REFRESH_S', 0.05)
    monkeypatch.setattr(baboom_nograph, 'start', lambda *args, **kwargs: free.wait(30) and object())
    assert connect('goose', act=True) == {'step': 'start'}
    free.set()


def test_an_open_desktop_app_is_open_but_a_helper_of_it_is_not():
    from nodelang.agent_runtime_registry import _open_app

    def process(name, path):
        return types.SimpleNamespace(name=lambda: name, cmdline=lambda: [path])
    folder = r'C:\Program Files\WindowsApps\OpenAI.Codex_1.0_x64__abc\app' + '\\'
    assert _open_app(process('ChatGPT.exe', folder + 'ChatGPT.exe')) == 'codex'
    assert _open_app(process('ChatGPT.exe', r'C:\Other\ChatGPT.exe')) is None
    assert _open_app(process('notepad.exe', r'C:\Windows\notepad.exe')) is None


def test_a_session_reports_the_model_it_last_answered_with(monkeypatch):
    from nodelang import agent_status

    rows = [{'message': {'model': 'claude-opus-5-6'}}, {'message': {'model': '<synthetic>'}}, {'message': 'text'}]
    monkeypatch.setattr(agent_status, 'indexed_transcript', lambda runtime, native: 'transcript')
    monkeypatch.setattr(agent_status, '_tail_rows', lambda path: rows)
    assert agent_status.session_model('claude', 'x') == 'claude-opus-5-6'
    rows[:] = [{'payload': {'model': 'gpt-6.1'}}, {'payload': {}}]
    assert agent_status.session_model('codex', 'x') == 'gpt-6.1'
    rows[:] = []
    assert agent_status.session_model('codex', 'x') == ''


def test_office_rules_come_from_the_published_list_or_the_documents(monkeypatch, tmp_path):
    import json
    from nodelang.library_engines import office_rules

    monkeypatch.setenv('ARCHHUB_OFFICE_LIBRARY_ROOT', str(tmp_path))
    assert office_rules()['rules'] == [] and str(tmp_path) in office_rules()['reason']
    documents = tmp_path / '04-DOCUMENTS'
    documents.mkdir()
    for name in ('AB-STD-01-FILE-NAMING-V1.docx', 'AB-STD-01-FILE-NAMING-V2.0.docx', 'AB-STD-02-SHEETS.docx', 'notes.docx'):
        (documents / name).write_bytes(b'')
    assert office_rules() == {'reason': '', 'rules': [
        {'code': 'AB-STD-01', 'title': 'File naming'}, {'code': 'AB-STD-02', 'title': 'Sheets'}]}
    (tmp_path / 'search.json').write_text(json.dumps([['AB-STD-03 Layers', 'Standard', 'u'], ['Door', 'Family', 'u']]), encoding='utf-8')
    assert office_rules()['rules'] == [{'code': 'AB-STD-03', 'title': 'Layers'}]
    # A published page gives the rule its own text, so opening the rule has something to show.
    (tmp_path / 'u').mkdir()
    (tmp_path / 'u' / 'index.html').write_text('<h1>Layers</h1><p class="sub">V1 &middot; Names <b>every</b>\n layer.</p>', encoding='utf-8')
    assert office_rules()['rules'] == [{'code': 'AB-STD-03', 'title': 'Layers', 'about': 'V1 \u00b7 Names every layer.'}]
