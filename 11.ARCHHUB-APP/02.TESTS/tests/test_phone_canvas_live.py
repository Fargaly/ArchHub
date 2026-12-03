"""Phone T3 in a real browser at 390px: a canvas in the one Studio fits the phone, the Inspector opens as a bottom
sheet, and a parameter edit lands in the .archhub file (re-read from disk)."""
import json
import os
import shutil
import subprocess
import tempfile
import winreg
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def test_a_canvas_on_the_phone_fits_and_takes_a_parameter_edit(tmp_path, monkeypatch):
    from test_task_session_roundtrip import _isolate
    subprocess.run(['node', '--max-old-space-size=512', '03.TOOLS/packaging/compile_studio.cjs'], cwd=ROOT, check=True,
                   capture_output=True, timeout=180, creationflags=NO_WINDOW)
    _isolate(monkeypatch, tmp_path / 'desk')
    from nodelang import session_files
    from nodelang.nograph_server import NoGraphServer
    monkeypatch.setattr(NoGraphServer, '_probe_hosts', staticmethod(lambda: []))
    state = tmp_path / 'desk' / 'LOCALAPPDATA' / 'ArchHub'
    (state / 'settings').mkdir(parents=True, exist_ok=True)
    document = session_files.new_document('Tower on the phone')
    document['nodes'] = [
        {'id': 'width', 'type': 'data.constant', 'item': 'n_number', 'title': 'Width', 'params': {'value': 31},
         'position': {'x': 40, 'y': 120}},
        {'id': 'label', 'type': 'reroute', 'item': 'reroute', 'title': 'Label', 'params': {}, 'position': {'x': 80, 'y': 320}}]
    document['wires'] = [{'id': 'w1', 'from': {'node': 'width', 'socket': 'value'}, 'to': {'node': 'label', 'socket': 'in'}}]
    path = str(session_files.write_document(session_files.document_path(session_files.sessions_directory(), document), document))
    server = NoGraphServer(state).start()
    try:
        cache = os.environ.get('PLAYWRIGHT_BROWSERS_PATH', '') or subprocess.check_output(
            ['node', '-p', "require('node:path').join(require('node:os').userInfo().homedir,'AppData/Local/ms-playwright')"],
            text=True, creationflags=NO_WINDOW).strip()
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Volatile Environment') as key:
            temp = tempfile.mkdtemp(prefix='ah-pc-', dir=Path(winreg.QueryValueEx(key, 'LOCALAPPDATA')[0]) / 'Temp')
        try:
            result = subprocess.run(
                ['node', '02.TESTS/tests_js/phone_canvas_live.cjs'],
                input=json.dumps({'url': server.public_url, 'cookie': server._cookie_token, 'file': path,
                                  'browserCache': cache, 'shots': os.environ.get('ARCHHUB_PHONE_SHOTS', '')}),
                cwd=ROOT, capture_output=True, text=True, encoding='utf-8', timeout=300,
                env={**os.environ, 'TEMP': temp, 'TMP': temp}, creationflags=NO_WINDOW)
        finally:
            shutil.rmtree(temp, ignore_errors=True)
        print(result.stdout, result.stderr)
        assert result.returncode == 0 and 'PHONECANVAS OK' in result.stdout, result.stdout + result.stderr
        saved = json.loads(Path(path).read_text(encoding='utf-8'))
        assert next(n for n in saved['nodes'] if n['id'] == 'width')['params']['value'] == 42   # re-read from the file
    finally:
        server.close()
