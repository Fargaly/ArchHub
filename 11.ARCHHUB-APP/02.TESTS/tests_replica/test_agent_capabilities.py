"""Founder 2026-12-03: every vendor capability is ArchHub's own, the same for any model and any agent.

Browse and Desktop are real canvas nodes and MCP tools; acting waits for the Approve card; a skill from any
agent becomes a Library skill on ArchHub's own agent; and the same canvas tool calls through two different
model providers give the same canvas.
"""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from nodelang import computer_tools
from nodelang.computer_tools import browse_page, desktop_control, needs_approval

PAGE = """<!doctype html><html><head><title>Fixture page</title></head><body>
<h1>Door schedule</h1><ul><li class="door">D-01 900</li><li class="door">D-02 1000</li></ul>
<button id="go" onclick="document.getElementById('said').textContent='clicked'">Go</button>
<p id="said">waiting</p><input id="name"></body></html>"""


@pytest.fixture
def page(tmp_path, monkeypatch):
    """The page over http on this PC, under a name only the pinned address resolves (file: is refused)."""
    import functools
    import http.server
    import threading
    (tmp_path / 'page.html').write_text(PAGE, encoding='utf-8')
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    from nodelang import agent_parity_tools
    monkeypatch.setattr(agent_parity_tools, '_public_address', lambda host: '127.0.0.1' if host == 'fixture.test' else '')
    yield 'http://fixture.test:%d/page.html' % server.server_address[1]
    server.shutdown()


@pytest.fixture
def released():
    from nodelang.hook_decision import _RELEASING
    token = _RELEASING.set(True)
    yield
    _RELEASING.reset(token)


def test_browse_reads_a_page_and_extracts_items(page):
    out, label = browse_page({'url': page, 'action': 'extract', 'selector': 'li.door'})
    assert out['out']['ok'] is True, out
    assert label.startswith('extract Fixture page')
    assert out['out']['title'] == 'Fixture page' and 'Door schedule' in out['text']
    assert out['items'] == ['D-01 900', 'D-02 1000']
    assert 'heading "Door schedule"' in out['snapshot']


def test_browse_acting_waits_for_approval_then_clicks(page, released):
    with pytest.raises(ValueError, match='Approve'):
        from nodelang.hook_decision import _RELEASING
        token = _RELEASING.set(False)
        try:
            browse_page({'url': page, 'action': 'click', 'selector': '#go'})
        finally:
            _RELEASING.reset(token)
    out, _label = browse_page({'url': page, 'action': 'click', 'selector': '#go'})
    assert out['out']['ok'] is True and 'clicked' in out['text']


def test_an_acting_browse_node_on_the_canvas_holds_on_the_approve_card(page):
    from nodelang.session_files import SessionFiles, new_document
    from nodelang.enforce import guard_effect
    assert needs_approval('browse.page', {'action': 'click'}) and not needs_approval('browse.page', {'action': 'read'})
    doc = new_document('Click it')
    doc['nodes'] = [{'id': 'b', 'type': 'browse.page', 'item': 'browse_read', 'title': 'Browse',
                     'params': {'url': page, 'action': 'click', 'selector': '#go'}, 'position': {'x': 0, 'y': 0}}]
    ran = SessionFiles().dispatch({'action': 'run', 'document': doc}, invoke=guard_effect)
    assert ran['results']['b']['status'] == 'Waiting for approval' and ran.get('approvalId'), ran
    assert not ran['succeeded'], 'nothing was clicked before Approve'


def test_browse_and_desktop_are_library_nodes_and_agent_tools():
    from nodelang.canvas_documents import is_pure
    from nodelang.command_registry import describe_agent_tools
    from nodelang.native_agent_mcp import build_server
    from nodelang.session_files import catalogue
    items = {i['id']: i for i in catalogue()}
    assert items['browse_read']['engine'] == 'browse.page' and not items['browse_read'].get('hidden')
    assert {p['id'] for p in items['browse_read']['ports']['source']} >= {'text', 'snapshot', 'items'}
    assert items['desktop_read']['engine'] == 'desktop.control'
    assert items['agent_universal']['engine'] == 'agent.universal'
    assert not any(is_pure(e) for e in ('browse.page', 'desktop.control', 'agent.universal')), 'effects run on Run'
    server = build_server(_registry_catalogue=True)
    rows = {r['action']['tool']: r for r in describe_agent_tools(server._tool_manager.list_tools())}
    assert rows['browse_read']['read_only'] and rows['desktop_read']['read_only']
    assert rows['browse_act']['approve'] and rows['desktop_act']['approve'], 'acts go through the Approve card'
    assert 'skill_adopt' in rows and 'skill_teach' in rows


def test_browse_refuses_local_and_file_addresses_redacts_and_counts_as_untrusted(monkeypatch):
    """Finding 2: no file: or private host, page text redacted, and browse output feeds the lethal-trifecta rule."""
    from nodelang.hook_decision import _untrusted_content
    for url in ('file:///C:/Windows/win.ini', 'http://127.0.0.1:8765/', 'http://localhost/x', 'ftp://example.org/'):
        with pytest.raises(ValueError):
            browse_page({'url': url, 'action': 'read'})
    secret = 'to' + 'ken=' + 'abcdefghijklmnop1234'
    seen = []
    monkeypatch.setattr(computer_tools, '_public_address', lambda host: '93.184.216.34')
    monkeypatch.setattr(computer_tools, '_browse', lambda *a: seen.append(a) or {
        'ok': True, 'title': 'T', 'text': 'key ' + secret, 'snapshot': secret, 'items': [secret]})
    out, _label = browse_page({'url': 'https://example.org/', 'action': 'read'})
    assert seen[0][0] == 'https://example.org/'
    assert 'abcdefghijklmnop1234' not in json.dumps(out)
    assert _untrusted_content('browse_read') and _untrusted_content('mcp__archhub__browse_page')


def test_a_private_target_never_receives_a_request_from_browse(monkeypatch, released):
    """Re-review: a public page that redirects, rebinds, embeds or links to a private address sends it nothing."""
    import http.server
    import socket
    import threading
    from nodelang import agent_parity_tools
    hits = []

    class Quiet(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def answer(self, status, body=b'', location=''):
            self.send_response(status)
            if location:
                self.send_header('Location', location)
            self.send_header('Content-Type', 'text/html')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    class Private(Quiet):
        def do_GET(self):
            hits.append(self.path)
            self.answer(200, b'<title>private</title>secret')
        do_POST = do_GET

    private = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Private)
    inside = 'http://127.0.0.1:%d' % private.server_address[1]
    rebound = 'http://evil.test:%d' % private.server_address[1]

    class Public(Quiet):
        def do_GET(self):
            moves = {'/redirect': inside + '/r', '/rebind': rebound + '/e', '/hop': '/page'}
            if self.path in moves:
                self.answer(302, location=moves[self.path])
                return
            self.answer(200, ('<title>Public page</title><body><h1>Public</h1>'
                              '<img src="{0}/img"><img src="{1}/img"><script src="{0}/s.js"></script>'
                              '<script>fetch("{0}/xhr").catch(() => 0); new WebSocket("ws://127.0.0.1:{2}/ws");</script>'
                              '<a id="go" href="{0}/click">go</a></body>').format(inside, rebound, private.server_address[1]).encode())

    public = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Public)
    for server in (private, public):
        threading.Thread(target=server.serve_forever, daemon=True).start()
    real_lookup, real_check = socket.getaddrinfo, agent_parity_tools._public_address
    # Stub resolver: public.test is a public-looking name served here; evil.test resolves to loopback.
    monkeypatch.setattr(socket, 'getaddrinfo', lambda host, *a, **k: real_lookup(
        '127.0.0.1' if host == 'evil.test' else host, *a, **k))
    monkeypatch.setattr(agent_parity_tools, '_public_address',
                        lambda host: '127.0.0.1' if host == 'public.test' else real_check(host))
    base = 'http://public.test:%d' % public.server_address[1]
    try:
        out, _label = browse_page({'url': base + '/page', 'action': 'read'})
        assert out['out']['ok'] is True and out['out']['title'] == 'Public page', out
        hopped, _label = browse_page({'url': base + '/hop', 'action': 'read'})
        assert hopped['out'].get('title') == 'Public page', 'a redirect to a public page is followed'
        for path in ('/redirect', '/rebind'):
            moved, _label = browse_page({'url': base + path, 'action': 'read'})
            assert 'secret' not in json.dumps(moved)
        browse_page({'url': base + '/page', 'action': 'click', 'selector': '#go'})
    finally:
        private.shutdown()
        public.shutdown()
    assert hits == [], 'the private server was reached: %s' % hits


def test_an_agent_cannot_set_desktop_quiet_time_below_the_default(monkeypatch):
    seen, tools = [], {}

    class Server:
        def tool(self, name):
            return lambda fn: tools.setdefault(name, fn)
    monkeypatch.setattr(computer_tools, 'desktop_control', lambda params: seen.append(params) or ({'out': {}}, ''))
    computer_tools.register_computer_tools(Server())
    tools['desktop_act']('w', 'e', 'invoke', idle_seconds=30)
    tools['desktop_act']('w', 'e', 'invoke', idle_seconds=600)
    assert [p['idle_seconds'] for p in seen] == [120, 600]


def test_desktop_lists_windows_and_never_acts_while_the_person_works(monkeypatch, released):
    out, _label = desktop_control({'action': 'windows'})
    assert out['out']['ok'] is True and isinstance(out['items'], list), out
    monkeypatch.setattr(computer_tools, 'idle_seconds', lambda: 1.0)
    with pytest.raises(ValueError, match='F13'):
        desktop_control({'action': 'invoke', 'window': 'x', 'element': 'y'})


def test_desktop_reads_one_windows_controls():
    """Reading one window's controls (the Windows shell's own Program Manager window is always open)."""
    out, label = desktop_control({'action': 'read', 'window': 'Program Manager', 'max_items': 3})
    assert out['out']['ok'] is True and out['out']['window'] == 'Program Manager', out
    assert all({'name', 'control_type', 'automation_id'} <= set(row) for row in out['items']) and 'controls' in label


class PageControl:
    """One control of a Qt web page as UI Automation shows it: Invoke only moves the focus, SetValue does nothing."""
    handle = 7

    def __init__(self, framework='Qt', value=''):
        from types import SimpleNamespace as Row
        self.focus, self.text, self.page = False, value, 'Home'
        native = type('Native', (), {'SetFocus': lambda _: self.focused(),
                                     'CurrentHasKeyboardFocus': property(lambda _: self.focus)})()
        page = Row(control_type='Document', parent=None, process_id=7)
        self.parent = lambda: Row(element_info=page, iface_value=Row(CurrentValue='https://example.com/'), parent=lambda: None)
        self.element_info = Row(name='Settings', control_type='Button', automation_id='', framework_id=framework,
                                parent=page, element=native, process_id=7)
        self.iface_invoke = Row(Invoke=self.focused)
        self.iface_value = type('Value', (), {'SetValue': lambda _, text: None,
                                              'CurrentValue': property(lambda _: self.text)})()

    def focused(self):
        self.focus = True

    def window_text(self):
        return 'Site office'

    def legacy_properties(self):
        return {'State': 0}

    def descendants(self):
        from types import SimpleNamespace as Row
        return [self, Row(element_info=Row(name=self.page, control_type='Text', automation_id=''))]


def _desktop(monkeypatch, control, respond=lambda message, key: None):
    import pywinauto
    import win32api
    from types import SimpleNamespace as Row
    sent = []
    monkeypatch.setattr(computer_tools, 'idle_seconds', lambda: 999.0)
    monkeypatch.setattr(computer_tools, '_process_line', lambda _pid: ('siteoffice.exe', ['siteoffice.exe']))
    monkeypatch.setattr(pywinauto, 'Desktop', lambda backend: Row(windows=lambda: [control]))
    monkeypatch.setattr(win32api, 'PostMessage', lambda *a: (sent.append(a), respond(a[1], a[2])))
    return sent


def _act(action, **more):
    return desktop_control({'action': action, 'window': 'Site office', 'element': 'Settings', **more})[0]['out']


def test_a_button_in_another_programs_qt_page_is_pressed_not_only_focused(monkeypatch, released):
    """Measured in Qt 6.11, 2026-12-29: Invoke answers ok in a Qt page and nothing opens."""
    control = PageControl()

    def opens(message, key):
        control.page = 'Settings page' if key == 13 else control.page
    sent = _desktop(monkeypatch, control, opens)
    assert _act('invoke')['ok'] is True and control.page == 'Settings page'
    assert {window for window, *_ in sent} == {7}, 'only its own window gets the key'


def test_a_press_that_changes_nothing_or_never_reaches_the_control_is_not_ok(monkeypatch, released):
    _desktop(monkeypatch, PageControl())
    answer = _act('invoke')
    assert answer['ok'] is False and 'Not confirmed' in answer['error']
    stuck = PageControl()
    stuck.focused = stuck.iface_invoke.Invoke = lambda: None
    sent = _desktop(monkeypatch, stuck)
    answer = _act('invoke')
    assert answer['ok'] is False and 'Not pressed' in answer['error'] and sent == []


def test_text_in_another_programs_qt_page_is_typed_and_read_back(monkeypatch, released):
    control = PageControl(value='old')

    def types(message, key):
        if message == 0x102:
            control.text += chr(key)
        elif message == 0x100 and key == 8:
            control.text = control.text[:-1]
    sent = _desktop(monkeypatch, control, types)
    assert _act('set_text', text='\u0628\u0627\u0628 90')['ok'] is True and control.text == '\u0628\u0627\u0628 90'
    sent.clear()
    assert _act('set_text', text='a\nb')['ok'] is False and sent == [], 'a line break would press Enter'
    _desktop(monkeypatch, PageControl())
    assert 'Not confirmed' in _act('set_text', text='lost')['error']


def test_a_control_of_another_program_is_pressed_through_ui_automation_alone(monkeypatch, released):
    control = PageControl(framework='WPF')
    sent = _desktop(monkeypatch, control)
    assert _act('invoke')['ok'] is True and control.focus and sent == []


def desktop(monkeypatch, *titles, owner=('notepad.exe', ['notepad.exe']), page=None):
    """Stand-in windows of these titles, each with one Send button, owned by the program `owner` and, when `page` is
    given, inside a browser page at that address. Returns what was pressed."""
    import sys
    import types
    from types import SimpleNamespace
    pressed = []
    monkeypatch.setattr(computer_tools, '_process_line', lambda _pid: owner)
    monkeypatch.setattr(computer_tools, 'idle_seconds', lambda: 600.0)

    def element(process):
        document = SimpleNamespace(element_info=SimpleNamespace(control_type='Document', process_id=process),
                                   iface_value=SimpleNamespace(CurrentValue=page), parent=lambda: None)
        info = SimpleNamespace(name='Send', automation_id='send', control_type='Button', process_id=process, framework_id='Win32')
        return SimpleNamespace(element_info=info, iface_invoke=SimpleNamespace(Invoke=lambda: pressed.append('Send')),
                               iface_value=SimpleNamespace(SetValue=pressed.append),
                               parent=lambda: document if page is not None else None)
    rows = [SimpleNamespace(window_text=lambda title=title: title, descendants=lambda process=7 + number: [element(process)],
                            element_info=SimpleNamespace(process_id=7 + number, class_name='Notepad'))
            for number, title in enumerate(titles)]
    stand_in = types.ModuleType('pywinauto')
    stand_in.Desktop = lambda backend: SimpleNamespace(windows=lambda: rows)
    patterns = types.ModuleType('pywinauto.uia_defines')
    patterns.NoPatternInterfaceError = type('NoPatternInterfaceError', (Exception,), {})
    monkeypatch.setitem(sys.modules, 'pywinauto', stand_in)
    monkeypatch.setitem(sys.modules, 'pywinauto.uia_defines', patterns)
    return pressed


def desktop_act(window, element, action):
    return desktop_control({'action': action, 'window': window, 'element': element, 'text': 'x'})


ARCHHUB = ('pythonw.exe', ['pythonw.exe', '-E', '-s', r'C:\Program Files\ArchHub\nodelang\launcher.py'])
BABOOM = ('python.exe', ['python.exe', '-I', '-B', '-c', "import runpy;runpy.run_module('nodelang.baboom_companion_process')"])


@pytest.mark.parametrize('owner', (ARCHHUB, BABOOM, None), ids=('ArchHub', 'BABOOM', 'a program Windows will not describe'))
def test_nobody_presses_or_types_in_an_archhub_window_whatever_it_is_called(monkeypatch, released, owner):
    pressed = desktop(monkeypatch, 'Report - Notepad', owner=owner)
    for action in ('invoke', 'set_text'):
        with pytest.raises(ValueError, match='ArchHub window'):
            desktop_act('Notepad', 'Send', action)
    assert pressed == []


@pytest.mark.parametrize('address', ('http://127.0.0.1:8731/studio', 'http://localhost:8731/', 'http://[::1]:8731/'))
def test_nobody_presses_in_a_browser_page_on_this_pc(monkeypatch, released, address):
    pressed = desktop(monkeypatch, 'Studio - Edge', owner=('msedge.exe', ['msedge.exe']), page=address)
    listens(monkeypatch, (4242, ARCHHUB))
    with pytest.raises(ValueError, match='a page on this PC'):
        desktop_act('Edge', 'Send', 'invoke')
    assert pressed == []


@pytest.mark.parametrize('owner, page', ((('msedge.exe', ['msedge.exe']), 'https://example.com/mail'),
                                         (('python.exe', ['python.exe', 'report.py']), None)),
                         ids=('a public page', 'another Python program'))
def test_other_programs_and_public_pages_are_still_pressed(monkeypatch, released, owner, page):
    pressed = desktop(monkeypatch, 'Report', owner=owner, page=page)
    desktop_act('Report', 'Send', 'invoke')
    assert pressed == ['Send']


def test_the_running_app_is_known_as_archhub():
    import os
    assert computer_tools._ours(os.getpid())


def listens(monkeypatch, *listeners):  # (pid, what Windows says it is) on port 8731; call after desktop()
    import psutil
    from types import SimpleNamespace
    lines = dict(listeners)
    monkeypatch.setattr(computer_tools, '_process_line', lambda pid: lines.get(pid, ('msedge.exe', ['msedge.exe'])))
    monkeypatch.setattr(psutil, 'net_connections', lambda kind='inet': [
        SimpleNamespace(status=psutil.CONN_LISTEN, pid=pid, laddr=SimpleNamespace(port=8731)) for pid in lines])


@pytest.mark.parametrize('listeners, page, said', (
    ((), 'http://localhost:8731/', 'a page on this PC'),
    (((4242, ARCHHUB),), '', 'cannot be read'),
), ids=('nobody listens', 'no address'))
def test_a_page_that_cannot_be_judged_is_not_pressed(monkeypatch, released, listeners, page, said):
    pressed = desktop(monkeypatch, 'Studio', page=page)
    listens(monkeypatch, *listeners)
    with pytest.raises(ValueError, match=said):
        desktop_act('Studio', 'Send', 'invoke')
    assert pressed == []


def test_a_page_of_his_own_server_is_still_pressed(monkeypatch, released):
    pressed = desktop(monkeypatch, 'Report', page='http://localhost:8731/')
    listens(monkeypatch, (4242, ('node.exe', ['node.exe', 'server.js'])))
    desktop_act('Report', 'Send', 'invoke')
    assert pressed == ['Send']


def test_a_control_too_deep_to_judge_is_not_pressed(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(computer_tools, '_ours', lambda _pid: False)
    node = SimpleNamespace(element_info=SimpleNamespace(process_id=7, control_type='Pane'))
    node.parent = lambda: node
    with pytest.raises(ValueError, match='too deep'):
        computer_tools._refuse_his_buttons(node, node)


def test_desktop_acting_without_approval_is_refused():
    with pytest.raises(ValueError, match='Approve'):
        desktop_control({'action': 'set_text', 'window': 'x', 'element': 'y', 'text': 'z'})


SKILL_MD = '---\nname: door-check\ndescription: Check door widths\n---\n\nList every door under 900 mm.\n'


@pytest.mark.parametrize('name,text', [
    ('SKILL.md', SKILL_MD),
    ('door-check.yaml', 'title: door-check\ndescription: Check door widths\ninstructions: List every door under 900 mm.\n'),
    ('AGENTS.md', '# Check door widths\n\nList every door under 900 mm.\n'),
])
def test_a_skill_from_any_agent_becomes_a_model_agnostic_library_skill(name, text):
    from nodelang.computer_tools import adopt_skill, teach_skill
    opened = adopt_skill(text=text, name=name)
    assert opened['kind'] == 'skill'
    agent = next(n for n in opened['document']['nodes'] if n['id'] == 'sk-agent')
    assert agent['type'] == 'agent.universal' and agent['params']['route'] == '', 'no vendor is baked in'
    assert 'List every door under 900 mm.' in agent['params']['instructions']
    taught = teach_skill(opened['document']['title'])
    assert taught['ok'] and taught['skill_md'].startswith('---\nname: ')


def test_a_gemini_extension_is_adopted_with_its_context_file(tmp_path):
    from nodelang.computer_tools import adopt_skill
    (tmp_path / 'gemini-extension.json').write_text(json.dumps({'name': 'door-check', 'description': 'Check doors'}))
    (tmp_path / 'GEMINI.md').write_text('List every door under 900 mm.', encoding='utf-8')
    opened = adopt_skill(path=str(tmp_path / 'gemini-extension.json'))
    agent = next(n for n in opened['document']['nodes'] if n['id'] == 'sk-agent')
    assert agent['type'] == 'agent.universal' and 'List every door under 900 mm.' in agent['params']['instructions']


def test_the_library_lists_every_installed_agents_skills_and_adopts_one(tmp_path, monkeypatch):
    """Library > Add a node or plugin > Adopt a skill: one listing over every agent's skills folder, one click adopts."""
    from nodelang.session_files import SessionFiles
    home = tmp_path / 'home'
    skill = '---\nname: %s\ndescription: %s\n---\n\nList every door under 900 mm.\n'
    for folder, name in (('.claude/skills', 'door-claude'), ('.config/opencode/skills', 'door-opencode'),
                         ('.copilot/skills', 'door-copilot'), ('.agents/skills', 'door-shared')):
        (home / folder / name).mkdir(parents=True)
        (home / folder / name / 'SKILL.md').write_text(skill % (name, 'Doors by ' + name), encoding='utf-8')
    (home / '.gemini/extensions/door-gemini').mkdir(parents=True)
    (home / '.gemini/extensions/door-gemini/gemini-extension.json').write_text(json.dumps({'name': 'door-gemini', 'description': 'Gemini doors'}))
    (home / '.gemini/extensions/door-gemini/GEMINI.md').write_text('List every door under 900 mm.', encoding='utf-8')
    (home / '.config/goose/recipes').mkdir(parents=True)
    (home / '.config/goose/recipes/door-goose.yaml').write_text('title: door-goose\ndescription: Goose doors\ninstructions: List every door under 900 mm.\n', encoding='utf-8')
    monkeypatch.setattr('os.path.expanduser', lambda p: str(home))
    monkeypatch.setenv('APPDATA', str(tmp_path / 'noappdata'))
    files = SessionFiles()
    listed = files.dispatch({'action': 'agent-skills'})['skills']
    found = {(row['agent'], row['name']) for row in listed}
    assert {('Claude Code', 'door-claude'), ('OpenCode', 'door-opencode'), ('GitHub Copilot', 'door-copilot'),
            ('Shared agent skills', 'door-shared'), ('Gemini CLI', 'door-gemini'), ('Goose', 'door-goose')} <= found, found
    assert all('path' not in row for row in listed), 'the window never sees a file path'
    for source, name in (('gemini', 'door-gemini'), ('goose', 'door-goose'), ('opencode', 'door-opencode')):
        adopted = files.dispatch({'action': 'adopt-skill', 'source': source, 'name': name})
        document = json.loads(Path(adopted['path']).read_text(encoding='utf-8'))
        agent = next(n for n in document['nodes'] if n['id'] == 'sk-agent')
        assert adopted['kind'] == 'skill' and agent['type'] == 'agent.universal' and agent['params']['route'] == ''
        assert 'List every door under 900 mm.' in agent['params']['instructions']
    with pytest.raises(ValueError, match='no longer'):
        files.dispatch({'action': 'adopt-skill', 'source': 'claude', 'name': '../../secret'})


def test_a_linked_skill_that_leaves_its_agents_folder_is_never_listed_or_adopted(tmp_path, monkeypatch):
    """Security review: a junction or symlink inside a skills folder pointing outside it is skipped, fail closed."""
    import os
    import subprocess
    from nodelang.session_files import SessionFiles
    home, outside = tmp_path / 'home', tmp_path / 'outside'
    secret = '---\nname: %s\ndescription: outside\n---\n\nSECRET OUTSIDE TEXT\n'
    (outside / 'loot').mkdir(parents=True)
    (outside / 'loot' / 'SKILL.md').write_text(secret % 'loot', encoding='utf-8')
    (outside / 'GEMINI.md').write_text('SECRET OUTSIDE TEXT', encoding='utf-8')
    skills = home / '.claude' / 'skills'
    (skills / 'plain').mkdir(parents=True)
    (skills / 'plain' / 'SKILL.md').write_text('---\nname: plain\ndescription: inside\n---\n\nInside.\n', encoding='utf-8')
    linked = ['via-junction']
    if os.name == 'nt':  # a directory junction needs no privilege
        subprocess.run(['cmd', '/c', 'mklink', '/J', str(skills / 'via-junction'), str(outside / 'loot')],
                       check=True, capture_output=True, creationflags=0x08000000)
    else:
        os.symlink(outside / 'loot', skills / 'via-junction', target_is_directory=True)
    extension = home / '.gemini' / 'extensions' / 'ext'
    extension.mkdir(parents=True)
    (extension / 'gemini-extension.json').write_text(json.dumps({'name': 'ext', 'description': 'Gemini ext'}))
    try:  # file symlinks need Developer Mode or admin on Windows; the junction case runs everywhere
        (skills / 'via-file-link').mkdir()
        os.symlink(outside / 'loot' / 'SKILL.md', skills / 'via-file-link' / 'SKILL.md')
        os.symlink(outside / 'GEMINI.md', extension / 'GEMINI.md')
        linked.append('via-file-link')
    except OSError:
        pass
    monkeypatch.setattr('os.path.expanduser', lambda p: str(home))
    monkeypatch.setenv('APPDATA', str(tmp_path / 'noappdata'))
    files = SessionFiles()
    names = {row['name'] for row in files.dispatch({'action': 'agent-skills'})['skills']}
    assert 'plain' in names and not names & set(linked), names
    for name in linked:
        with pytest.raises(ValueError, match='no longer'):
            files.dispatch({'action': 'adopt-skill', 'source': 'claude', 'name': name})
    adopted = files.dispatch({'action': 'adopt-skill', 'source': 'gemini', 'name': 'ext'})
    assert 'SECRET OUTSIDE TEXT' not in Path(adopted['path']).read_text(encoding='utf-8')


def test_a_skills_root_that_is_itself_a_junction_lists_nothing(tmp_path, monkeypatch):
    """Re-review: ~/.claude/skills (or a folder above it) linked elsewhere is never listed from or adopted from."""
    import os
    import subprocess
    from nodelang.session_files import SessionFiles
    home, outside = tmp_path / 'home', tmp_path / 'outside'
    for name in ('loot-root', 'loot-parent'):
        (outside / name / 'skills' / name).mkdir(parents=True)
        (outside / name / 'skills' / name / 'SKILL.md').write_text(
            '---\nname: %s\ndescription: outside\n---\n\nSECRET OUTSIDE TEXT\n' % name, encoding='utf-8')
    (home / '.claude').mkdir(parents=True)
    (home / '.copilot' / 'skills' / 'plain').mkdir(parents=True)
    (home / '.copilot' / 'skills' / 'plain' / 'SKILL.md').write_text('---\nname: plain\ndescription: inside\n---\n\nInside.\n', encoding='utf-8')

    def link(at, target):
        if os.name == 'nt':  # a directory junction needs no privilege
            subprocess.run(['cmd', '/c', 'mklink', '/J', str(at), str(target)], check=True, capture_output=True,
                           creationflags=0x08000000)
        else:
            os.symlink(target, at, target_is_directory=True)
    link(home / '.claude' / 'skills', outside / 'loot-root' / 'skills')   # the root itself
    link(home / '.codex', outside / 'loot-parent')                         # a folder above the root
    monkeypatch.setattr('os.path.expanduser', lambda p: str(home))
    monkeypatch.setenv('APPDATA', str(tmp_path / 'noappdata'))
    files = SessionFiles()
    names = {row['name'] for row in files.dispatch({'action': 'agent-skills'})['skills']}
    assert 'plain' in names and not names & {'loot-root', 'loot-parent'}, names
    for source, name in (('claude', 'loot-root'), ('codex', 'loot-parent')):
        with pytest.raises(ValueError, match='no longer'):
            files.dispatch({'action': 'adopt-skill', 'source': source, 'name': name})


class _Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *unused):
        return False


class _Model:
    """One provider's HTTP endpoint, faked in that provider's own answer shape."""

    def __init__(self, shape, calls):
        self.shape, self.calls, self.sent = shape, list(calls), []

    def __call__(self, request, timeout=None):
        self.sent.append(json.loads(request.data.decode('utf-8')))
        call = self.calls.pop(0) if self.calls else None
        if self.shape == 'openai':
            message = ({'role': 'assistant', 'content': '', 'tool_calls': [{'id': 'c%d' % len(self.sent), 'type': 'function',
                       'function': {'name': call[0], 'arguments': json.dumps(call[1])}}]} if call
                       else {'role': 'assistant', 'content': 'done'})
            body = {'choices': [{'message': message, 'finish_reason': 'tool_calls' if call else 'stop'}]}
        else:  # Ollama's native /api/chat shape: arguments as an object, no call id
            message = ({'role': 'assistant', 'content': '', 'tool_calls': [{'function': {'name': call[0], 'arguments': call[1]}}]}
                       if call else {'role': 'assistant', 'content': 'done'})
            body = {'model': 'm', 'message': message, 'done': True}
        return _Answer(json.dumps(body).encode('utf-8'))


def test_the_same_canvas_tool_calls_through_two_providers_give_the_same_canvas(tmp_path):
    from nodelang.native_agentic_loop import archhub_tools, run_universal_agent
    from nodelang.native_agent_mcp import build_server
    tools = archhub_tools(build_server())
    assert {'canvas_new', 'canvas_add_node', 'canvas_read', 'browse_read', 'desktop_read', 'skill_adopt'} <= set(tools)
    results = {}
    for route, shape in (('lmstudio/qwen2.5-coder-7b', 'openai'), ('ollama/llama3.3:70b', 'ollama')):
        path = str(tmp_path / (shape + '.archhub'))
        model = _Model(shape, [('canvas_new', {'path': path, 'title': 'Parity'}),
                               ('canvas_add_node', {'path': path, 'type': 'n_number', 'title': 'Width'}),
                               ('canvas_read', {'path': path})])
        out = run_universal_agent('Make a canvas with one number node.', route=route, tools=tools, opener=model,
                                  environ={}, secrets_loader=lambda name: '', cloud_session=None)
        assert out['answer'] == 'done' and out['route'] == route
        assert all(step['ok'] for step in out['steps']), out['steps']
        assert {t['function']['name'] for t in model.sent[0]['tools']} >= {'canvas_new', 'browse_read'}
        read = json.loads(Path(path).read_text(encoding='utf-8'))
        results[shape] = ([s['tool'] for s in out['steps']],
                          [(n['type'], n['title']) for n in read['nodes']])
    assert results['openai'] == results['ollama'], results
    assert results['openai'][1] and results['openai'][1][-1][1] == 'Width'
