"""Settings > Connections > WhatsApp chat picker: real clicks in the compiled Studio on an isolated real server over a
real link store; the choice lands in the one file the bridge reads (whatsapp/allow.json) and survives a reload."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess

from test_task_session_roundtrip import _isolate


def test_whatsapp_chat_picker_saves_the_choice(tmp_path, monkeypatch):
    browser_cache = os.environ.get('PLAYWRIGHT_BROWSERS_PATH', '')
    if not browser_cache:
        browser_cache = subprocess.check_output(['node', '-p', "require('node:path').join(require('node:os').userInfo().homedir,'AppData/Local/ms-playwright')"], text=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).strip()
    _isolate(monkeypatch, tmp_path / 'desk')
    from nodelang import whatsapp_link
    from nodelang.nograph_server import NoGraphServer
    monkeypatch.setattr(NoGraphServer, '_probe_hosts', staticmethod(lambda: []))
    state = tmp_path / 'desk' / 'LOCALAPPDATA' / 'ArchHub'
    home = state / 'whatsapp'
    home.mkdir(parents=True)
    with sqlite3.connect(home / 'link.sqlite3') as db:
        db.execute('CREATE TABLE messages (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE, chat TEXT,'
                   ' sender TEXT, name TEXT, from_me INTEGER, ts INTEGER, text TEXT)')
        db.execute('CREATE TABLE names (jid TEXT PRIMARY KEY, name TEXT)')
        db.execute(whatsapp_link._OUTBOX)
        db.executemany('INSERT INTO messages (id, chat, sender, name, from_me, ts, text) VALUES (?,?,?,?,?,?,?)', [
            ('a', '201000000001@s.whatsapp.net', '201000000001@s.whatsapp.net', 'Test Contact', 0, 10, 'hello'),
            ('b', '1203630@g.us', '201000000002@s.whatsapp.net', 'Member', 0, 11, 'sheet title'),
            ('c', '1203631@g.us', '201000000003@s.whatsapp.net', 'Member', 0, 12, 'site visit')])
        db.executemany('INSERT INTO names VALUES (?, ?)', [('1203630@g.us', 'Sample Group'), ('1203631@g.us', 'Site Group')])
    server = NoGraphServer(state).start()
    try:
        result = subprocess.run(
            ['node', '02.TESTS/tests_js/whatsapp_chat_picker_live.cjs'],
            input=json.dumps({'url': server.public_url, 'cookie': server._cookie_token, 'browserCache': browser_cache,
                              'shots': os.environ.get('ARCHHUB_SETTINGS_SHOTS', '')}),
            cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, encoding='utf-8', timeout=600,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        print(result.stdout, result.stderr[-3000:])
        assert result.returncode == 0, result.stdout + result.stderr
        report = json.loads(result.stdout[result.stdout.index('{'):])
        assert report['before'] == 'All chats' and report['greyed'] is True, report
        assert report['after'] == '1 chat chosen' and report['reloaded'] == '1 chat chosen', report
        assert report['ticked'] == ['Sample Group'], report
        assert report['errors'] == [], report
        assert json.loads((home / 'allow.json').read_text(encoding='utf-8')) == {'mode': 'chosen', 'chats': ['1203630@g.us']}
        assert whatsapp_link.chat_choice(state)['chats'] == ['1203630@g.us']
    finally:
        server.close()
