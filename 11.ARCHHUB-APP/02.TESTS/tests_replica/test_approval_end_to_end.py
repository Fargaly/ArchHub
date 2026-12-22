"""D-085 standing court: the real approve -> permit -> retry flow, end to end, on real processes.

A REAL NoGraphServer runs in its own process (the app's venv pythonw.exe, as the installed app runs it, temp
profile). An agent's call goes through the REAL hook entry (hook_decision.py, its own process, the client that calls
_broker_call over the named pipe). His decision goes through the REAL Studio route over HTTP with the Studio
session and CSRF tokens, and once through the WhatsApp decision path with a test-signed row checked by
verify_bridge_event inside the server. The identical retry runs ONCE; a second retry is held again.
Group Approve all and Deny all go through the same Studio route.
Run after every B10 commit (merge-gate checklist). Not covered here: the native launcher exe (B9a, absent on this
branch) and the real WhatsApp bridge process. The WhatsApp case signs its row in the server with a test key; once
B13 lands, it must be driven through the real bridge signer (Node rowSig or B13's writer)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen

import pytest

from nodelang import hook_decision

APP = Path(hook_decision.__file__).resolve().parents[1]
VENV = Path(sys.prefix) / 'Scripts'

_SERVER = r'''
import sys, json, os, time, hmac, hashlib
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from nodelang import nograph_server as ns, whatsapp_approvals as wa, hook_decision as h
state = Path(sys.argv[2])
server = ns.NoGraphServer(state).start()
# his Settings: the Write tool asks (through the server's own settings path, as setting it in Studio does)
ns._server_write_permissions({'tools': {'Write': 'Ask'}}, h._settings_dir(os.environ) / h._PERMISSIONS_STORE)
key = hashlib.sha256(b'e2e bridge key, this run only').digest()
wa.set_bridge_key(key)
ready = Path(sys.argv[3])
ready.with_suffix('.tmp').write_text(json.dumps({'url': server.public_url, 'bootstrap': server.browser_bootstrap_token}))
os.replace(ready.with_suffix('.tmp'), ready)
ask = ready.with_name('whatsapp.json')
while True:
    if ask.exists():
        order = json.loads(ask.read_text())
        ask.unlink()
        event = {'id': 'wa-1', 'chat': 'c', 'sender': 's', 'from_me': False, 'ts': int(time.time()), 'text': None,
                 'target': 'n1', 'emoji': '✅'}
        event['sig'] = hmac.new(key, wa.bridge_event_material(event), hashlib.sha256).hexdigest()
        answer = {'verified': wa.verify_bridge_event(event)}
        if answer['verified']:
            try:
                answer['card'] = ns._decide_from_whatsapp('ask', order['id'], order['digest'], 'approve',
                                                          {'via': 'whatsapp', 'message': 'wa-1', 'card_message': 'n1'})
            except Exception as error:
                answer['error'] = repr(error)
        done = ready.with_name('whatsapp-done.json')
        done.with_suffix('.tmp').write_text(json.dumps(answer, default=str))
        os.replace(done.with_suffix('.tmp'), done)
    time.sleep(0.05)
'''


def _wait(path, seconds=90):
    end = time.time() + seconds
    while time.time() < end:
        if path.exists():
            return json.loads(path.read_text(encoding='utf-8'))
        time.sleep(0.1)
    raise AssertionError('no %s within %s s' % (path.name, seconds))


VENDOR_CLIS = ('opencode', 'codex', 'claude', 'gemini', 'goose', 'cursor-agent', 'copilot', 'qwen', 'crush', 'amp')


def _court_environment(tmp_path):
    """A court never starts a real vendor agent CLI (it spends tokens and reaches the network): the server's provider
    probes and agent paths find a stub for every vendor name first on PATH. The server also gets its own profile, so
    whatever it writes under HOME stays in this test's folder, never in the session's shared profile."""
    stubs = tmp_path / 'agent-stubs'
    stubs.mkdir(exist_ok=True)
    for name in VENDOR_CLIS:
        (stubs / (name + '.cmd')).write_text('@exit /b 1\r\n', encoding='ascii')
    home = tmp_path / 'e2e-profile'
    for folder in ('AppData/Roaming', 'AppData/Local'):
        (home / folder).mkdir(parents=True, exist_ok=True)
    return {'PATH': str(stubs) + os.pathsep + os.environ.get('PATH', ''), 'USERPROFILE': str(home), 'HOME': str(home),
            'APPDATA': str(home / 'AppData' / 'Roaming'), 'LOCALAPPDATA': str(home / 'AppData' / 'Local')}


class VendorWatch:
    """Every process named like a vendor agent CLI that the court's own server starts, directly or through its
    children (stubs run as cmd.exe). Only descendants of the followed process count, matched by PID and creation
    time up the parent chain, so programs the PC runs on its own (his installed tray probing OpenCode) never do.
    Each look is one process snapshot walked in memory (no live per-process calls, no lock), at most DEPTH parents up;
    the watch runs on its own daemon thread and never waits on the court. A look slower than SECONDS fails the court
    with a line saying so (the live per-process walk shifted the court's timing enough to expose a half-written
    order file in the Revit court: B11 hang on 663198131)."""
    DEPTH, SECONDS = 16, 5.0

    def __init__(self):
        import threading
        self.seen, self.slow, self._stop, self._root = set(), None, threading.Event(), None

        def watch():
            import psutil
            # One parent map per look. On Windows each Process.ppid() rebuilds the whole map (~18 ms with ~700
            # processes), so walking parents live costs seconds per look on a PC running other agent sessions.
            whole_map = getattr(psutil._psplatform, 'ppid_map', None)
            while not self._stop.is_set():
                if self._root is not None:
                    started = time.monotonic()
                    names = {p.pid: (p.info['name'] or '').lower() for p in psutil.process_iter(['name'])}
                    parents = whole_map() if whole_map else {p.pid: p.info['ppid'] for p in psutil.process_iter(['ppid'])}
                    for pid, name in names.items():
                        stem = name.rsplit('.', 1)[0]
                        if stem in VENDOR_CLIS and self.descends(parents, pid, self._root[0], self.DEPTH) \
                                and self._born_after_root(pid):
                            self.seen.add(stem)
                    took = time.monotonic() - started
                    if took > self.SECONDS:
                        self.slow = 'the vendor watch walk exceeded %.0f s (took %.1f s)' % (self.SECONDS, took)
                self._stop.wait(0.1)
        self._thread = threading.Thread(target=watch, daemon=True)
        self._thread.start()

    def follow(self, process):
        """The court's server: its process tree is what this watch judges."""
        import psutil
        self._root = (process.pid, psutil.Process(process.pid).create_time())
        return process

    @staticmethod
    def descends(parents, pid, root_pid, depth):
        """pid's parent chain in one snapshot {pid: ppid} reaches root_pid within depth steps."""
        for _ in range(depth):
            ppid = parents.get(pid)
            if ppid is None or ppid == pid:
                return False
            if ppid == root_pid:
                return True
            pid = ppid
        return False

    def _born_after_root(self, pid):
        """The root PID is the court's own server (same creation time) and the hit started after it: a reused PID on
        either end is not the court's."""
        import psutil
        try:
            return psutil.Process(self._root[0]).create_time() == self._root[1] <= psutil.Process(pid).create_time()
        except psutil.Error:
            return False

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=5)
        assert self.slow is None, self.slow
        return sorted(self.seen)


def _stop_tree(process):
    """End the server and everything it started, and wait for all of it, before the court returns."""
    import psutil
    try:
        family = psutil.Process(process.pid).children(recursive=True)
    except psutil.NoSuchProcess:
        family = []
    process.kill()
    process.wait(timeout=30)
    for child in family:
        try:
            child.kill()
        except psutil.NoSuchProcess:
            pass
    psutil.wait_procs(family, timeout=30)


@pytest.fixture
def app(tmp_path):
    state = tmp_path / 'e2e-state'
    (state / 'settings').mkdir(parents=True)
    env = dict(os.environ, ARCHHUB_TEST_STATE_DIR=str(state), **_court_environment(tmp_path))
    ready = tmp_path / 'ready.json'
    vendors = VendorWatch()
    server = vendors.follow(subprocess.Popen([str(VENV / 'pythonw.exe'), '-B', '-c', _SERVER, str(APP), str(state),
                                              str(ready)], env=env, cwd=str(tmp_path)))
    try:
        boot = _wait(ready)
        page = urlopen(boot['url'] + '/studio/studio.html?bootstrap=' + boot['bootstrap'], timeout=30).read().decode()
        studio = json.loads(re.search(r'window\.ARCHHUB_BOOT = (\{.*?\});', page).group(1))
        yield {'url': boot['url'], 'token': studio['token'], 'csrf': studio['csrf'], 'env': env, 'dir': tmp_path}
    finally:
        _stop_tree(server)
    assert vendors.stop() == [], 'the court started a real vendor agent CLI'


def _approve_in_studio(app, card):
    """His click in Studio, as his browser sends it: the session and CSRF headers from the bootstrapped page."""
    body = {'action': 'data-api', 'function': 'answerApproval', 'args': ['ask', card['id'], card['input_digest'], 'approve']}
    request = Request(app['url'] + '/api/universal/workshop', data=json.dumps(body).encode(), method='POST', headers={
        'Content-Type': 'application/json', 'X-ArchHub-Session': app['token'], 'X-ArchHub-CSRF': app['csrf']})
    with urlopen(request, timeout=30) as answer:
        return json.loads(answer.read().decode())


def _agent_write(app, name):
    """The agent's Write, through the real hook entry in its own process (the client that asks the server). A hook
    that crashed or printed nothing is a FAILURE, never an allow. When the hook allows, the agent writes the file
    (as its Write tool would), so the court can see the effect happened."""
    target = app['dir'] / name
    payload = {'tool_name': 'Write', 'tool_input': {'file_path': str(target), 'content': 'x'},
               'cwd': str(app['dir']), 'session_id': 'e2e-agent', 'hook_event_name': 'PreToolUse'}
    run = subprocess.run([str(VENV / 'python.exe'), '-B', str(APP / 'nodelang' / 'hook_decision.py'),
                          '--vendor', 'claude-code'], input=json.dumps(payload), capture_output=True, text=True,
                         timeout=60, env=app['env'], cwd=str(app['dir']))
    assert run.returncode == 0 and run.stdout.strip(), (run.returncode, run.stdout, run.stderr)
    out = json.loads(run.stdout)
    verdict = (out.get('hookSpecificOutput') or {}).get('permissionDecision') or 'allow'
    if verdict == 'allow':
        target.write_text('written once after his yes\n', encoding='utf-8')
    return verdict, run.stdout + run.stderr


def _pending(app):
    path = hook_decision._ask_path(app['env'])
    rows = json.loads(path.read_text(encoding='utf-8'))['holds'].values() if path.exists() else []
    return [r for r in rows if r.get('status') == 'pending']


def _held(app, name):
    verdict, said = _agent_write(app, name)
    assert verdict == 'ask', said                                                  # held: one card
    [card] = _pending(app)
    return card


def test_studio_approve_lets_the_identical_retry_run_once(app):
    card = _held(app, 'a.txt')
    assert not (app['dir'] / 'a.txt').exists()                                     # nothing before his yes
    answer = _approve_in_studio(app, card)
    assert answer['result']['status'] == 'approved', answer
    verdict, said = _agent_write(app, 'a.txt')
    assert verdict == 'allow', said                                                # runs once
    assert (app['dir'] / 'a.txt').read_text(encoding='utf-8') == 'written once after his yes\n'
    assert _agent_write(app, 'a.txt')[0] == 'ask'                                  # held again
    assert len(_pending(app)) == 1


def _studio_call(app, function, *args):
    body = {'action': 'data-api', 'function': function, 'args': list(args)}
    request = Request(app['url'] + '/api/universal/workshop', data=json.dumps(body).encode(), method='POST', headers={
        'Content-Type': 'application/json', 'X-ArchHub-Session': app['token'], 'X-ArchHub-CSRF': app['csrf']})
    with urlopen(request, timeout=30) as answer:
        return json.loads(answer.read().decode())['result']


def _group_of_two(app, first, second):
    assert _agent_write(app, first)[0] == 'ask' and _agent_write(app, second)[0] == 'ask'
    groups = [c for c in _studio_call(app, 'listApprovals')
              if c.get('approvalKind') == 'group' and c.get('status') == 'pending']
    assert len(groups) == 1 and len(groups[0]['members']) == 2, groups
    return groups[0]


def test_group_deny_all_through_the_studio_route_runs_nothing(app):
    group = _group_of_two(app, 'c.txt', 'd.txt')
    result = _studio_call(app, 'answerApproval', 'group', group['id'], group['input_digest'], 'deny')
    assert result['decided'] == 2, result
    assert _agent_write(app, 'c.txt')[0] == 'deny' and _agent_write(app, 'd.txt')[0] == 'deny'  # denied stays quiet
    assert len(_pending(app)) == 0


def test_group_approve_all_through_the_studio_route(app):
    """A pair of real file writes is not offered Approve all (bulkApprove False: they cannot be undone together);
    the route refuses it and nothing opens. Each member approved on its own then runs once."""
    group = _group_of_two(app, 'e.txt', 'f.txt')
    assert group['bulkApprove'] is False, group
    refused = _studio_call(app, 'answerApproval', 'group', group['id'], group['input_digest'], 'approve')
    assert refused.get('ok') is False and 'on its own' in refused.get('error', ''), refused
    assert _agent_write(app, 'e.txt')[0] == 'ask' and _agent_write(app, 'f.txt')[0] == 'ask'      # nothing opened
    for member in group['members']:
        answer = _studio_call(app, 'answerApproval', 'ask', member['id'], member['input_digest'], 'approve')
        assert answer['status'] == 'approved', answer
    assert _agent_write(app, 'e.txt')[0] == 'allow' and _agent_write(app, 'f.txt')[0] == 'allow'   # once each
    assert _agent_write(app, 'e.txt')[0] == 'ask' and _agent_write(app, 'f.txt')[0] == 'ask'


def test_whatsapp_check_lets_the_identical_retry_run_once(app):
    card = _held(app, 'b.txt')
    ask = app['dir'] / 'whatsapp.json'
    ask.with_suffix('.tmp').write_text(json.dumps({'id': card['id'], 'digest': card['input_digest']}))
    os.replace(ask.with_suffix('.tmp'), ask)   # whole or absent: the server never reads half an order
    done = _wait(app['dir'] / 'whatsapp-done.json')
    assert done.get('verified') is True and (done.get('card') or {}).get('status') == 'approved', done
    verdict, said = _agent_write(app, 'b.txt')
    assert verdict == 'allow', said
    assert _agent_write(app, 'b.txt')[0] == 'ask'
