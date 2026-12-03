"""Phone T4 in a real browser at 390px: with no PC online the ONE Studio still opens from the account (the shell its PC
last served, kept by the cloud without the PC's session token), chat answers on the cloud model, and the Studio says
plainly that anything else waits for a PC."""
import json
import os
import shutil
import subprocess
import tempfile
import urllib.request
import winreg
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def _offline_studio():
    spec = spec_from_file_location('offline_studio_page', ROOT.parent / '13.COCKPIT-CLOUD' / 'cloud_backend' / 'offline_studio.py')
    module = module_from_spec(spec)
    import sys
    sys.path.insert(0, str(ROOT.parent / '13.COCKPIT-CLOUD' / 'cloud_backend'))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.pop(0)
    return module


def test_no_pc_online_the_studio_opens_and_chat_answers_on_the_cloud_model(tmp_path, monkeypatch):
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
        request = urllib.request.Request(server.public_url.rstrip('/') + '/studio/',
                                         headers={'Cookie': 'archhub_studio=' + server._cookie_token})
        served = urllib.request.urlopen(request, timeout=30).read()
        assert server.browser_session_token.encode() in served   # what the PC serves holds its session token
        html = _offline_studio().offline_html(served)
        assert html is not None and server.browser_session_token.encode() not in html   # the kept shell never does
        cache = os.environ.get('PLAYWRIGHT_BROWSERS_PATH', '') or subprocess.check_output(
            ['node', '-p', "require('node:path').join(require('node:os').userInfo().homedir,'AppData/Local/ms-playwright')"],
            text=True, creationflags=NO_WINDOW).strip()
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Volatile Environment') as key:
            temp = tempfile.mkdtemp(prefix='ah-off-', dir=Path(winreg.QueryValueEx(key, 'LOCALAPPDATA')[0]) / 'Temp')
        try:
            result = subprocess.run(
                ['node', '02.TESTS/tests_js/phone_offline_live.cjs'],
                input=json.dumps({'pc': server.public_url.rstrip('/'), 'cookie': server._cookie_token,
                                  'token': server.browser_session_token, 'csrf': server.browser_csrf_token,
                                  'html': html.decode('utf-8'), 'browserCache': cache,
                                  'shots': os.environ.get('ARCHHUB_PHONE_SHOTS', '')}),
                cwd=ROOT, capture_output=True, text=True, encoding='utf-8', timeout=300,
                env={**os.environ, 'TEMP': temp, 'TMP': temp}, creationflags=NO_WINDOW)
        finally:
            shutil.rmtree(temp, ignore_errors=True)
        print(result.stdout, result.stderr)
        assert result.returncode == 0 and 'PHONEOFFLINE OK' in result.stdout, result.stdout + result.stderr
    finally:
        server.close()
