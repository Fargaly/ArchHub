"""Founder: "BABOOM, why isn't it running outside the program?" The companion is its own process: the app starts it,
answers it through one door on its local server, restarts it when it dies, and is unaffected when it is off or dead."""
import json
import sys
import threading
import time
import urllib.request

import psutil

# The companion stand-in: asks the app's door for a frame the way the real host does, then keeps running.
CHILD = (
    "import json,os,time,urllib.request;"
    "r=urllib.request.Request(os.environ['ARCHHUB_COMPANION_URL']+'/baboom/companion',"
    "data=json.dumps({'op':'frame'}).encode(),method='POST',"
    "headers={'Content-Type':'application/json','X-ArchHub-Companion':os.environ['ARCHHUB_COMPANION_TOKEN']});"
    "assert json.load(urllib.request.urlopen(r,timeout=10))['ok'];"
    "open(os.environ['MARK'],'a').write('%d\\n'%os.getpid());"
    "time.sleep(600)"
)


def _server(tmp_path):
    from nodelang.nograph_server import NoGraphServer
    server = NoGraphServer(tmp_path / 'server')
    server.thread = threading.Thread(target=server.httpd.serve_forever, daemon=True)
    server.thread.start()
    return server


def _post(server, body, token):
    request = urllib.request.Request(server.public_url + '/baboom/companion', data=json.dumps(body).encode(),
                                     method='POST', headers={'Content-Type': 'application/json', 'X-ArchHub-Companion': token})
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)


def _alive(server):
    """The app answering on its own: its liveness route, timed."""
    started = time.monotonic()
    with urllib.request.urlopen(server.public_url + '/api/alive', timeout=10) as response:
        assert response.status == 204
    return time.monotonic() - started


def test_the_door_answers_only_its_own_companion_and_hands_clicks_to_the_app(tmp_path):
    from unittest.mock import Mock
    from nodelang.baboom_companion_process import CompanionLink, _follow_home
    server = _server(tmp_path)
    asked = []
    link = CompanionLink(tmp_path / 'server', tmp_path, server.public_url, pin=server.files['companion'], ui=asked.append)
    try:
        assert _post(server, {'op': 'frame'}, 'wrong')['ok'] is False
        frame = _post(server, {'op': 'frame'}, link.token)
        assert frame['ok'] and frame['frame']['directive']['motion'] in ('idle', 'working')
        assert _post(server, {'op': 'ui', 'do': 'task', 'task_id': 't-1'}, link.token)['ok']
        assert asked == [{'do': 'task', 'task_id': 't-1'}]
        assert _post(server, {'op': 'ui', 'do': 'format the disk'}, link.token)['ok'] is False
        assert _post(server, {'op': 'ui', 'do': 'task', 'task_id': 'x"));alert(1)//'}, link.token)['ok'] is False
        assert asked == [{'do': 'task', 'task_id': 't-1'}]          # a bad task id never reaches the app window
        assert _post(server, {'op': 'ui', 'do': 'ask', 'words': 'tell codex: '}, link.token)['ok']
        assert asked[-1] == {'do': 'ask', 'task_id': None, 'words': 'tell codex: '}
        assert _post(server, {'op': 'pin', 'write': {'pinned': True}}, link.token)['result']['pinned'] is True
        assert server.files['companion'].read()['pinned'] is True   # the app's own setting file holds it
        # "Stay where I put you" (the design's pet menu, ppin) is kept in the same file, and leaves "pinned" alone.
        assert _post(server, {'op': 'pin', 'write': {'stay_put': True}}, link.token)['result']['stay_put'] is True
        assert server.files['companion'].read()['stay_put'] is True and server.files['companion'].read()['pinned'] is True
        from nodelang.baboom_companion_placement import Rect
        replies = []
        waiter = threading.Thread(target=lambda: replies.append(_post(server, {'op': 'home', 'after': link.revision}, link.token)))
        waiter.start()
        time.sleep(0.2)
        app, composer, screen = Rect(10, 20, 800, 600), Rect(30, 500, 400, 60), Rect(0, 0, 1920, 1080)
        link.follow_app(app, composer, (), [screen], 3, True)
        waiter.join(10)
        window = Mock()
        _follow_home(window, replies[0]['home'])
        window.follow_app.assert_called_once_with(app, composer, [], [screen], 3, True)
        link.tell('open')
        assert _post(server, {'op': 'home', 'after': replies[0]['revision']}, link.token)['commands'] == ['open']
        # A BABOOM setting written in Settings reaches the companion at once (it re-reads its cached pin).
        after = link.revision
        settings = urllib.request.Request(server.public_url + '/api/universal/settings-action', method='POST',
            data=json.dumps({'function': 'setCompanionState', 'args': [{'pinned': False}]}).encode(),
            headers={'Content-Type': 'application/json', 'X-ArchHub-Session': server.browser_session_token,
                     'X-ArchHub-CSRF': server.browser_csrf_token})
        with urllib.request.urlopen(settings, timeout=10) as response:
            assert json.load(response)['ok']
        told = _post(server, {'op': 'home', 'after': after}, link.token)
        assert told['commands'] == ['settings'] and server.files['companion'].read()['pinned'] is False
    finally:
        link.close()
        server.close()


def test_a_dead_companion_is_restarted_and_the_app_never_waits_on_it(tmp_path):
    from nodelang.baboom_companion_process import CompanionLink, PROCESS_NODE
    server = _server(tmp_path)
    mark = tmp_path / 'started.txt'
    link = CompanionLink(tmp_path / 'server', tmp_path, server.public_url, pin=server.files['companion'],
                         command=[sys.executable, '-c', CHILD], environment={**__import__('os').environ, 'MARK': str(mark)})
    try:
        link.supervise()
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not (mark.is_file() and mark.read_text().split()):
            time.sleep(0.1)
        first = int(mark.read_text().split()[0])
        assert psutil.pid_exists(first)
        psutil.Process(first).kill()                        # BABOOM crashes
        assert _alive(server) < 1                           # the app answers at once, as before
        deadline = time.monotonic() + PROCESS_NODE['params']['restart_cap_seconds'] + 20
        while time.monotonic() < deadline and len(mark.read_text().split()) < 2:
            assert _alive(server) < 1
            time.sleep(0.2)
        second = int(mark.read_text().split()[1])
        assert second != first and psutil.pid_exists(second)   # the app started it again
        frozen = psutil.Process(second)
        frozen.suspend()                                    # BABOOM hangs
        try:
            for _ in range(5):
                assert _alive(server) < 1                   # the app does not wait on it
        finally:
            frozen.resume()
    finally:
        link.close()
        server.close()
    time.sleep(0.5)
    assert not psutil.pid_exists(second) or psutil.Process(second).status() == psutil.STATUS_ZOMBIE   # it ends with the app


def test_the_companion_never_sends_its_credential_to_a_redirect_or_a_proxy_or_off_this_computer(monkeypatch):
    # Review finding: urllib follows 301/302/303 (as a GET) and copies custom headers, the per-boot credential among
    # them, to the new target; it also sends them through any proxy named in the environment.
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import pytest
    from nodelang import baboom_companion_process as process
    seen = []

    class Recorder(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(dict(self.headers))
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(b'{"ok": true, "frame": {}}')
        do_GET = do_POST

        def log_message(self, *args):
            pass
    elsewhere = ThreadingHTTPServer(('127.0.0.1', 0), Recorder)
    status = {'code': 302}

    class Redirects(BaseHTTPRequestHandler):
        def do_POST(self):
            self.send_response(status['code'])
            self.send_header('Location', 'http://127.0.0.1:%d/baboom/companion' % elsewhere.server_port)
            self.end_headers()
        do_GET = do_POST

        def log_message(self, *args):
            pass
    door = ThreadingHTTPServer(('127.0.0.1', 0), Redirects)
    for server in (elsewhere, door):
        threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv('ARCHHUB_COMPANION_TOKEN', 'per-boot-secret')
        for name in ('NO_PROXY', 'no_proxy', 'HTTP_PROXY', 'http_proxy'):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv('ARCHHUB_COMPANION_URL', 'http://127.0.0.1:%d' % door.server_port)
        for code in (301, 302, 303, 307, 308):
            status['code'] = code
            with pytest.raises(Exception):
                process._call('frame')                      # fails closed
            assert seen == [], code                         # nothing, and no credential, reached the redirect target
        # A proxy in the environment: the door is called directly, never through it.
        monkeypatch.setenv('HTTP_PROXY', 'http://127.0.0.1:%d' % elsewhere.server_port)
        monkeypatch.setenv('ARCHHUB_COMPANION_URL', 'http://127.0.0.1:%d' % door.server_port)
        status['code'] = 302
        with pytest.raises(Exception):
            process._call('frame')
        assert seen == []                                   # the recording proxy got nothing
        monkeypatch.setenv('ARCHHUB_COMPANION_URL', 'http://example.com')
        with pytest.raises(RuntimeError, match='this computer'):
            process._call('frame')
    finally:
        for server in (elsewhere, door):
            server.shutdown()
            server.server_close()


def test_a_click_into_archhub_tells_baboom_to_come_back_above_it():
    # BABOOM runs in its own process and no ArchHub window owns it: activating ArchHub (a click into it, Alt+Tab)
    # must tell it where ArchHub is again, so it raises itself above the window without taking the keyboard.
    import os
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from types import SimpleNamespace
    from PyQt6.QtCore import QEvent, QObject, QUrl
    from PyQt6.QtWidgets import QApplication, QWidget
    from nodelang.window_commands import CompanionFollows, WindowCommands
    app = QApplication.instance() or QApplication([])
    window = QWidget()
    window.setGeometry(100, 100, 800, 600)
    window.show()
    app.processEvents()
    page = QObject()
    view = SimpleNamespace(page=lambda: page, url=lambda: QUrl('http://127.0.0.1:1234/studio'),
                           urlChanged=SimpleNamespace(connect=lambda _f: None), mapToGlobal=window.mapToGlobal,
                           zoomFactor=lambda: 1.0)
    told = []
    companion = SimpleNamespace(follow_app=lambda *state: told.append(state), isVisible=lambda: False)
    follows = CompanionFollows(window, view, WindowCommands(view, window, lambda: None, 'http://127.0.0.1:1234'), companion)
    try:
        before = len(told)
        app.sendEvent(window, QEvent(QEvent.Type.WindowActivate))
        assert len(told) == before + 1 and told[-1][0] is not None   # told again, with the window's place
        # Another program came forward: BABOOM is told too, so he leaves the top and stays just above ArchHub.
        app.sendEvent(window, QEvent(QEvent.Type.WindowDeactivate))
        assert len(told) == before + 2 and told[-1][0] is not None
    finally:
        del follows
        window.close()


class _User32:
    """user32 as the companion sees it: which window is in front, whose it is, and every SetWindowPos it is asked."""

    def __init__(self, front, front_pid):
        self.front, self.front_pid, self.calls = front, front_pid, []

    def GetForegroundWindow(self):
        return self.front

    def GetWindowThreadProcessId(self, hwnd, pid):
        pid._obj.value = self.front_pid
        return 1

    def SetWindowPos(self, hwnd, after, *_rest):
        self.calls.append((hwnd, after))
        return 1


def test_with_archhub_in_front_baboom_is_topmost_so_he_is_never_hidden_behind_it():
    # Measured 1 Dec 2026 on the installed app: BABOOM at z-order 66 under the maximised ArchHub at 57.
    # HWND_TOP from his background process is not honoured; topmost is.
    from nodelang.baboom_companion_process import _stack_beside_archhub
    user32 = _User32(front=0x5000, front_pid=4242)
    assert _stack_beside_archhub(0x77, 4242, user32=user32) == 'topmost'
    assert user32.calls == [(0x77, -1)]                     # HWND_TOPMOST, nothing else


def test_with_another_program_in_front_baboom_drops_just_under_it_still_above_archhub():
    from nodelang.baboom_companion_process import _stack_beside_archhub
    user32 = _User32(front=0x9000, front_pid=31337)          # Revit, say
    assert _stack_beside_archhub(0x77, 4242, user32=user32) == 'under-front'
    assert user32.calls == [(0x77, -2), (0x77, 0x9000)]     # off the top, then directly beneath the front window
