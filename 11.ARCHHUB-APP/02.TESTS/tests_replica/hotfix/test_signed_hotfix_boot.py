import json
import pytest
from nodelang import hotfix_security as security, quiet_update as qu
from test_signed_hotfix import signed_package


def test_python_load_uses_the_verified_buffer_even_if_disk_changes(tmp_path, fixture_app, signing_identity, monkeypatch):
    import importlib
    import sys
    import nodelang
    app, state = fixture_app
    name = 'nodelang/safe_example.py'
    (app / name).write_bytes(b'value="base"\n')
    selected = qu.apply_hotfix_package(state / 'updates', app, signed_package(tmp_path, signing_identity,
        changes={name: (b'value="base"\n', b'value="signed"\n')}))
    finder = qu.install_hotfix_imports(state, app)
    monkeypatch.setattr(nodelang, '__path__', [*nodelang.__path__, str(app / 'nodelang')])
    try:
        (state / 'updates/hotfixes' / selected['generation'] / name).write_bytes(b'value="injected"\n')
        assert importlib.import_module('nodelang.safe_example').value == 'signed'
    finally:
        sys.meta_path.remove(finder)
        sys.modules.pop('nodelang.safe_example', None)


def test_running_window_keeps_its_verified_bytes_and_new_load_rechecks_disk(tmp_path, fixture_app, signing_identity):
    app, state = fixture_app
    selected = qu.apply_hotfix_package(state / 'updates', app, signed_package(tmp_path, signing_identity))
    assert qu.hotfix_bytes(state, app, 'nodelang/example.py', generation=selected['generation']) == b'new'
    (state / 'updates/hotfixes' / selected['generation'] / 'nodelang/example.py').write_bytes(b'injected')
    assert qu.hotfix_bytes(state, app, 'nodelang/example.py', generation=selected['generation']) == b'new'
    assert qu.hotfix_bytes(state, app, 'nodelang/example.py') == b'old'


def test_new_window_rechecks_selection_even_with_an_explicit_snapshot_url(tmp_path, fixture_app, signing_identity, monkeypatch):
    import http.server
    import threading
    import urllib.request
    from types import SimpleNamespace
    from urllib.parse import urlparse
    from nodelang import nograph_server as server
    app, state = fixture_app
    studio = app / 'nodelang/studio'
    studio.mkdir()
    (studio / 'studio.html').write_bytes(b'<script src="/studio/example.js"></script>')
    (studio / 'example.js').write_bytes(b'old')
    selected = []
    for number in (1, 2):
        selected.append(qu.apply_hotfix_package(state / 'updates', app, signed_package(tmp_path, signing_identity,
            number=number, changes={'nodelang/studio/example.js': (b'old', str(number).encode())})))
        qu.hotfix_boot(state, app)
        qu.hotfix_boot(state, app, action='confirm')
    monkeypatch.setattr(server, 'STUDIO_DIR', studio)
    monkeypatch.setattr(server, '_runtime_parameters', lambda state: {'home_load_ms': 1, 'toast_visible_ms': 1})
    owner = SimpleNamespace(state_dir=state, _cookie_token='fixture-cookie', desktop_access=object(),
                            studio_first_run=False, browser_session_token='fixture-session',
                            browser_csrf_token='fixture-csrf', _send_bytes=server.NoGraphServer._send_bytes)
    class Handler(http.server.BaseHTTPRequestHandler):
        def cookie(self): return 'fixture-cookie'
        def do_GET(self): server.NoGraphServer._studio(owner, self, urlparse(self.path))
        def log_message(self, *args): pass
    listener = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=listener.serve_forever, daemon=True)
    thread.start()
    def read(identity):
        with urllib.request.urlopen('http://127.0.0.1:%s/studio/~%s/studio.html' % (listener.server_port, identity)) as response:
            return response.read()
    try:
        assert ('/studio/~' + selected[1]['generation'] + '/example.js').encode() in read(selected[0]['generation'])
        (state / 'updates/hotfixes' / selected[1]['generation'] / 'nodelang/studio/example.js').write_bytes(b'injected')
        assert ('/studio/~' + selected[0]['generation'] + '/example.js').encode() in read(selected[1]['generation'])
    finally:
        listener.shutdown()
        listener.server_close()
        thread.join()


@pytest.mark.parametrize('tamper', ['file', 'selection', 'package', 'inventory', 'ledger', 'link'])
def test_between_starts_tampering_never_runs_changed_bytes(tmp_path, fixture_app, signing_identity, tamper):
    app, state = fixture_app
    one = signed_package(tmp_path, signing_identity)
    selected = qu.apply_hotfix_package(state / 'updates', app, one)
    qu.hotfix_boot(state, app)
    qu.hotfix_boot(state, app, action='confirm')
    root = state / 'updates/hotfixes' / selected['generation']
    if tamper == 'file': (root / 'nodelang/example.py').write_bytes(b'injected')
    if tamper == 'package': (root / 'package.zip').write_bytes(b'injected')
    if tamper == 'inventory': (root / 'files.json').write_text('{}')
    if tamper == 'ledger': security.ledger_path(state / 'updates', 'fixture').write_bytes(b'injected')
    if tamper == 'selection':
        value = json.loads((state / 'updates/hotfix.json').read_text());value['generation'] = 'a' * 64
        (state / 'updates/hotfix.json').write_text(json.dumps(value))
    if tamper == 'link':
        (root / 'nodelang/example.py').unlink()
        try: (root / 'nodelang/example.py').symlink_to(app / 'nodelang/example.py')
        except OSError: pytest.skip('OS does not permit disposable symlink creation')
    qu.hotfix_boot(state, app)
    assert qu.hotfix_bytes(state, app, 'nodelang/example.py') == b'old'


def test_withdrawn_previous_fix_cannot_be_restored(tmp_path, fixture_app, signing_identity):
    app, state = fixture_app
    qu.apply_hotfix_package(state / 'updates', app, signed_package(tmp_path, signing_identity))
    qu.hotfix_boot(state, app);qu.hotfix_boot(state, app, action='confirm')
    qu.apply_hotfix_package(state / 'updates', app, signed_package(tmp_path, signing_identity, number=2, edits={'withdrawn': [1]}))
    qu.hotfix_boot(state, app, action='rollback')
    assert qu.hotfix_bytes(state, app, 'nodelang/example.py') == b'old'
