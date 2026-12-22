"""B11 standing court (sibling of test_approval_end_to_end.py): the Revit approve -> receipt -> save path, end to end.

A REAL NoGraphServer runs in its own process (the app's venv pythonw.exe, temp profile, his Settings: Revit Allowed).
The REAL Revit core runs in the fixture's HTTP mode (RevitMCPCore.cs with the revit_open_fixture API doubles: one
open model A, a model B the script opens). The agent's revit_execute_csharp goes through the real MCP tool manager
inside the server process, the real signed broker_call and the real bridge; only bridge session discovery and the
fixture's bridge secret are stubbed. His decision goes through the REAL Studio route over HTTP (session and CSRF
tokens). The receipt the bridge gets back is parsed by the REAL bridge (the version-drop bug lived there).
Run after every B11 commit (merge checklist, beside test_approval_end_to_end.py)."""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen

import pytest

import test_revit_open
from nodelang import hook_decision
from test_approval_end_to_end import VendorWatch, _court_environment, _stop_tree

fixture_exe = test_revit_open.fixture_exe  # the compiled Revit core + API doubles (module-scoped fixture)

APP = Path(hook_decision.__file__).resolve().parents[1]
VENV = Path(sys.prefix) / 'Scripts'
# The fixture's agent script: saves the open model (Revit refuses it inside the run's group; the lone open model is the
# one target Revit's refusal can name, so it is the one an Approve can save). A model Revit does not name is never saved
# on Approve (test_revit_open: Codex eef2c0dff28c).
SCRIPT = 'save-catch'

_SERVER = r'''
import sys, json, os, time, asyncio
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from nodelang import nograph_server as ns, hook_decision as h, host_brokers, host_bridge_auth
state, ready, port = Path(sys.argv[2]), Path(sys.argv[3]), int(sys.argv[4])
sys.stderr = open(ready.with_name('server-stderr.txt'), 'w', buffering=1)  # pythonw has none; a failure names itself
# Only the bridge's discovery and its secret are stand-ins: the fixture core is on a court-owned port.
host_bridge_auth.ensure_secret = lambda: 'revit-open-fixture-only-not-a-credential'
host_brokers.broker_sessions = lambda service, include_document=False: [
    {'port': port, 'pid': 0, 'service': 'revit-mcp', 'document': None}]
server = ns.NoGraphServer(state).start()
# his Settings: Revit Allowed (through the server's own settings path, as setting it in Studio does)
ns._server_write_permissions({'tools': {'revit': 'Allowed'}}, h._settings_dir(os.environ) / h._PERMISSIONS_STORE)
ready.with_suffix('.tmp').write_text(json.dumps({'url': server.public_url, 'bootstrap': server.browser_bootstrap_token}))
os.replace(ready.with_suffix('.tmp'), ready)
from nodelang.native_agent_mcp import build_server
agent = build_server(mailbox_call=lambda *args, **kwargs: {})
order_file, done_file = ready.with_name('agent.json'), ready.with_name('agent-done.json')
ready.with_name('agent-alive').write_text('true')  # JSON: the court's _wait parses what it waits for
# The agent stand-in never dies on one bad turn: anything that goes wrong is its answer, written whole (temp + replace).
while True:
    if order_file.exists():
        try:
            order = json.loads(order_file.read_text())
            order_file.unlink()
            answer = asyncio.run(agent.call_tool('revit_execute_csharp', order))
            value = answer[1] if isinstance(answer, tuple) else json.loads(answer[0].text)
        except Exception as error:
            value = {'error': repr(error)}
            order_file.unlink(missing_ok=True)
        done_file.with_suffix('.tmp').write_text(json.dumps(value, default=str))
        os.replace(done_file.with_suffix('.tmp'), done_file)
    time.sleep(0.05)
'''


def _wait(path, seconds=90, server=None, what=None):
    """A bounded wait for a file the court's server writes. It fails at once, with the reason, if the server is gone."""
    end = time.time() + seconds
    while time.time() < end:
        if path.exists():
            try:
                return json.loads(path.read_text(encoding='utf-8'))
            except ValueError:
                pass
        if server is not None and server.poll() is not None:
            break
        time.sleep(0.1)
    errors = path.with_name('server-stderr.txt')
    tail = errors.read_text(encoding='utf-8', errors='replace')[-1500:] if errors.exists() else ''
    gone = '' if server is None or server.poll() is None else 'the court server exited (%s); ' % server.poll()
    raise AssertionError('%s%s: no %s within %s s\n%s' % (gone, what or 'the court server did not answer', path.name,
                                                          seconds, tail))


@pytest.fixture
def app(tmp_path, fixture_exe, request):  # noqa: F811
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    model = tmp_path / 'revit-state.json'
    model_path = getattr(request, 'param', '')
    bridge = subprocess.Popen([*fixture_exe, str(port), str(model), model_path], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    state = tmp_path / 'e2e-state'
    (state / 'settings').mkdir(parents=True)
    env = dict(os.environ, ARCHHUB_TEST_STATE_DIR=str(state), **_court_environment(tmp_path))
    ready = tmp_path / 'ready.json'
    server = None
    vendors = VendorWatch()
    try:
        assert bridge.stdout.readline().strip() == 'READY'
        server = vendors.follow(subprocess.Popen([str(VENV / 'pythonw.exe'), '-B', '-c', _SERVER, str(APP), str(state),
                                                  str(ready), str(port)], env=env, cwd=str(tmp_path)))
        boot = _wait(ready, server=server, what='the court server never started')
        page = urlopen(boot['url'] + '/studio/studio.html?bootstrap=' + boot['bootstrap'], timeout=30).read().decode()
        studio = json.loads(re.search(r'window\.ARCHHUB_BOOT = (\{.*?\});', page).group(1))
        yield {'url': boot['url'], 'token': studio['token'], 'csrf': studio['csrf'], 'env': env, 'dir': tmp_path,
               'model': model, 'server': server}
    finally:
        if server is not None:
            _stop_tree(server)
        bridge.stdin.close()
        bridge.wait(timeout=30)
    assert vendors.stop() == [], 'the court started a real vendor agent CLI'


def _agent_run(app, code=SCRIPT):
    """The agent's revit_execute_csharp, through the real tool manager in the server process."""
    done, order = app['dir'] / 'agent-done.json', app['dir'] / 'agent.json'
    _wait(app['dir'] / 'agent-alive', server=app['server'], what='the agent stand-in never ran')
    done.unlink(missing_ok=True)
    order.with_suffix('.tmp').write_text(json.dumps({'code': code, 'project': 'BRIDGEONCE fixture',
        'why': 'Verify one approved receipt resumes the exact held script', 'steps': ['Run the held fixture script'],
        'model_name': 'Fixture', 'view_name': 'Default'}))
    os.replace(order.with_suffix('.tmp'), order)   # whole or absent: the stand-in never reads half an order
    return _wait(done, server=app['server'], what='the agent stand-in did not answer')


def _approve_in_studio(app, card):
    """His click in Studio, as his browser sends it: the session and CSRF headers from the bootstrapped page."""
    body = {'action': 'data-api', 'function': 'answerApproval', 'args': ['ask', card['id'], card['input_digest'], 'approve']}
    request = Request(app['url'] + '/api/universal/workshop', data=json.dumps(body).encode(), method='POST', headers={
        'Content-Type': 'application/json', 'X-ArchHub-Session': app['token'], 'X-ArchHub-CSRF': app['csrf']})
    with urlopen(request, timeout=60) as answer:
        return json.loads(answer.read().decode())


def _pending(app):
    path = hook_decision._ask_path(app['env'])
    rows = json.loads(path.read_text(encoding='utf-8'))['holds'].values() if path.exists() else []
    return [row for row in rows if row.get('status') == 'pending']


def _model(app):
    return json.loads(app['model'].read_text(encoding='utf-8'))


def _held_card(app):
    value = _agent_run(app)
    assert value.get('status') == 'Waiting for approval' and value.get('approvalId'), value  # held: one card
    [card] = _pending(app)
    assert card['id'] == value['approvalId']
    [target] = card['replay']['effects']['targets']
    assert (target['kind'], target['path'], target['title'], target['version']) == ('save', '', 'Fixture', 'v1#0'), target
    assert target['incarnation']  # the model object the card was made for (a close and reopen is a new one)
    assert _model(app)['saved_by_title'] == {}  # nothing saved by the held run
    return card


# BRIDGEOPEN: Approve resumes the exact script once and performs its bound plain Save after groups finish.


def _studio_card(app, card):
    """His card as Studio lists it on Home (the Workshop read listApprovals), after his decision."""
    body = {'action': 'data-api', 'function': 'listApprovals', 'args': []}
    request = Request(app['url'] + '/api/universal/workshop', data=json.dumps(body).encode(), method='POST', headers={
        'Content-Type': 'application/json', 'X-ArchHub-Session': app['token'], 'X-ArchHub-CSRF': app['csrf']})
    with urlopen(request, timeout=60) as answer:
        cards = json.loads(answer.read().decode())['result']
    [shown] = [c for c in cards if c.get('id') == card['id']]
    return shown


def _assert_approved_in_studio(app, card, answer):
    """His approval reaches the real bridge and the same card completes."""
    assert answer['ok'] and answer['result']['status'] == 'approved', answer
    shown = _studio_card(app, card)
    assert shown['status'] == 'approved' and not shown.get('error'), shown
    assert shown['id'] == card['id'] and not shown['summary'].startswith('Nothing ran.'), shown


@pytest.mark.parametrize('app', [
    'cloud://EMEA/11111111-2222-3333-4444-555555555555/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
], indirect=True)
def test_upfront_script_card_cloud_edit_and_save_once(app):
    value = _agent_run(app, code='Doc.Delete(new [] { new ElementId(11), new ElementId(12), new ElementId(21) }); '
                       'try { Doc.Save(); } catch (Exception) { }')
    assert value.get('status') == 'Waiting for approval' and value.get('approvalId'), value
    [card] = _pending(app)
    assert card['id'] == value['approvalId'] and 'effects' not in card['replay'], card
    assert not app['model'].exists() or _model(app)['Calls'] == 0
    _assert_approved_in_studio(app, card, _approve_in_studio(app, card))
    model = _model(app)
    assert model['path'].startswith('cloud://EMEA/')
    assert model['Calls'] == model['active_saves'] == 1 and model['gone'] == 3, model
    assert _pending(app) == []
    _assert_approved_in_studio(app, card, _approve_in_studio(app, card))
    assert _model(app) == model  # the repeated click cannot execute the approved id again


def test_studio_approve_resumes_once_and_a_repeat_request_is_refused(app):
    card = _held_card(app)
    _assert_approved_in_studio(app, card, _approve_in_studio(app, card))
    model = _model(app)
    assert model['Calls'] == 2 and model['saved_by_title'] == {'Fixture': 1} and model['active_saves'] == 1, model
    assert _pending(app) == []
    _assert_approved_in_studio(app, card, _approve_in_studio(app, card))  # the click cannot re-run the script
    assert _model(app)['Calls'] == 2
    retry = _agent_run(app)
    # Save changed NumberOfSaves: a fresh request needs a new card, never the already consumed receipt.
    assert retry['status'] == 'Waiting for approval' and retry['approvalId'] != card['id'], retry
    [fresh] = _pending(app)
    assert fresh['id'] == retry['approvalId'] and fresh['replay']['effects']['document']['version'] == 'v1#1'
    assert _model(app)['saved_by_title'] == {'Fixture': 1} and _model(app)['Calls'] == 3


def test_studio_shows_the_completed_approval_after_its_script_runs(app):
    card = _held_card(app)
    result = _approve_in_studio(app, card)['result']
    assert result['status'] == 'approved' and result['id'] == card['id'], result
    assert _studio_card(app, card)['status'] == 'approved'
    assert _model(app)['saved_by_title'] == {'Fixture': 1} and _model(app)['active_saves'] == 1 and _model(app)['Calls'] == 2


def test_a_reload_between_card_and_approve_saves_nothing(app):
    card = _held_card(app)
    (app['dir'] / 'revit-state.json.reload').write_text('reload')  # the models changed on disk since the card
    answer = _approve_in_studio(app, card)
    assert answer['ok'], answer
    model = _model(app)
    assert model['Calls'] == 1 and model['saved_by_title'] == {} and model['active_saves'] == 0, model
    [replacement] = _pending(app)
    assert replacement['id'] != card['id']
