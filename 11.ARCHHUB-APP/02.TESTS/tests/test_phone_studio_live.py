"""ArchHub on any device, end to end (phone train T2): a real cloud (uvicorn), this PC's real Studio server, the real
tunnel between them, and a real phone-sized browser on the cloud address. The phone runs the same Studio."""
import base64
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import winreg
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLOUD = ROOT.parent / '13.COCKPIT-CLOUD' / 'cloud_backend'
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
EMAIL = 'phone-owner@example.test'


def _free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def _cloud(tmp_path):
    env = {**os.environ, 'DATABASE_URL': str(tmp_path / 'cloud.db'), 'REPLICAS_ROOT': str(tmp_path / 'replicas')}
    env.pop('ENV', None)
    token = subprocess.check_output([sys.executable, '-c', (
        'import db;db.init_schema();u=db.get_or_create_user(%r);t=db.issue_token(u["id"]);'
        'db.device_heartbeat(u["id"],"pc-a","STUDIO-PC",t);print(t)') % EMAIL],
        cwd=CLOUD, env=env, text=True, creationflags=NO_WINDOW).strip().splitlines()[-1]
    port = _free_port()
    proc = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'main:app', '--host', '127.0.0.1', '--port', str(port),
                             '--log-level', 'warning'], cwd=CLOUD, env=env, creationflags=NO_WINDOW)
    url = 'http://127.0.0.1:%d' % port
    for _ in range(100):
        try:
            urllib.request.urlopen(url + '/healthz', timeout=1)
            break
        except OSError:
            time.sleep(0.2)
    return proc, url, token


def _seed():
    from nodelang.workshop_mailbox import CATEGORY, ROOM, application_history
    from nodelang import workshop_tasks
    with application_history() as history:
        tender = workshop_tasks.create(history, 'Export issue package', 'test')
        workshop_tasks.create(history, 'Model view audit', 'test')
        for who, text, key in (('You', 'Package the structural coordination set for the client.', 'p1'),
                               ('Package builder', 'Transmittal zipped (18 files, 64 MB). It waits for your approval '
                                                   'before sending.', 'p2')):
            history.append(ROOM, author=who, category=CATEGORY, content=text, refs=[tender['id'] if isinstance(
                tender, dict) else tender], idempotency_key='seed-' + key)


def _browser(script_input):
    cache = os.environ.get('PLAYWRIGHT_BROWSERS_PATH', '') or subprocess.check_output(
        ['node', '-p', "require('node:path').join(require('node:os').userInfo().homedir,'AppData/Local/ms-playwright')"],
        text=True, creationflags=NO_WINDOW).strip()
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Volatile Environment') as key:
        temp = tempfile.mkdtemp(prefix='ah-ps-', dir=Path(winreg.QueryValueEx(key, 'LOCALAPPDATA')[0]) / 'Temp')
    try:
        return subprocess.run(['node', '02.TESTS/tests_js/phone_studio_live.cjs'],
                              input=json.dumps({**script_input, 'browserCache': cache,
                                                'shots': os.environ.get('ARCHHUB_PHONE_SHOTS', '')}),
                              cwd=ROOT, capture_output=True, text=True, encoding='utf-8', timeout=300,
                              env={**os.environ, 'TEMP': temp, 'TMP': temp}, creationflags=NO_WINDOW)
    finally:
        shutil.rmtree(temp, ignore_errors=True)


def test_the_phone_opens_this_pcs_studio_through_the_account(tmp_path, monkeypatch):
    from test_task_session_roundtrip import _isolate
    subprocess.run(['node', '--max-old-space-size=512', '03.TOOLS/packaging/compile_studio.cjs'], cwd=ROOT, check=True,
                   capture_output=True, timeout=180, creationflags=NO_WINDOW)
    proc, cloud_url, token = _cloud(tmp_path)
    _isolate(monkeypatch, tmp_path / 'desk')
    from nodelang.nograph_server import NoGraphServer
    from nodelang.studio_tunnel import StudioTunnel
    monkeypatch.setattr(NoGraphServer, '_probe_hosts', staticmethod(lambda: []))
    state = tmp_path / 'desk' / 'LOCALAPPDATA' / 'ArchHub'
    (state / 'settings').mkdir(parents=True, exist_ok=True)
    server = NoGraphServer(state).start()
    tunnel = None
    try:
        _seed()
        tunnel = StudioTunnel(studio_url=server.public_url, device_id='pc-a',
                              session=lambda: {'base_url': cloud_url, 'token': token},
                              secrets=lambda: {'token': server.browser_session_token, 'csrf': server.browser_csrf_token,
                                               'cookie': server._cookie_token}).start()
        timings, replay, refused = [], tunnel.replay, []

        def timed(call):
            begun = time.monotonic()
            answer = (0, {}, b'')
            try:
                answer = replay(call)
                return answer
            finally:
                body = base64.b64decode(call.get('body_b64') or '').decode('utf-8', 'replace')
                what = ','.join(re.findall(r'"(?:action|function|op)"\s*:\s*"([^"]+)"', body))
                if answer[0] == 403:
                    refused.append((call['method'], call['path'].split('?')[0] + ' ' + what))
                timings.append((round((time.monotonic() - begun) * 1000), call['method'], call['path'][:60] + (' ' + what if what else '')))
        tunnel.replay = timed
        result = _browser({'url': cloud_url, 'token': token,
                           'direct': server.public_url + '/studio/?bootstrap=' + server.browser_bootstrap_token,
                           'secrets': [server.browser_session_token,
                                                                         server.browser_csrf_token,
                                                                         server._cookie_token]})
        print(result.stdout)
        print('tunnel calls', len(timings), 'pc ms total', sum(t[0] for t in timings), 'slowest', sorted(timings)[-6:])
        print('api calls', sorted({(m, p.split('?')[0]) for _, m, p in timings if p.startswith('/api/')}))
        print('refused on the phone', sorted(set(refused)))
        assert result.returncode == 0 and 'PHONE STUDIO OK' in result.stdout, result.stdout + result.stderr
        assert tunnel.answered > 5  # the Studio's files and calls really came from this PC
    finally:
        if tunnel is not None:
            tunnel.close()
        server.close()
        proc.terminate()
        proc.wait(10)
