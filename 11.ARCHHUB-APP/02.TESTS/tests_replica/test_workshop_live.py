"""Workshop live delivery: pushed now or failed now with a reason; never pending; gateway onboarding."""
import pytest


@pytest.fixture(autouse=True)
def profile(tmp_path, monkeypatch):
    for name in ('LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'HOME'):
        monkeypatch.setenv(name, str(tmp_path / name))
        (tmp_path / name).mkdir()
    monkeypatch.delenv('ARCHHUB_TEST_STATE_DIR', raising=False)
    yield tmp_path


def declare(context, name):
    from nodelang.workshop_mailbox import call
    return call('declare', {'task': 'live test', 'paths': [str(__import__('pathlib').Path.cwd())], 'status': 'working', 'request_id': 'LIVE', 'display_name': name}, context)


def test_a_new_users_first_store_holds_receipts_and_cursors_before_any_push():
    # A brand-new profile: the first open creates the receipt and cursor tables an upgraded store already has, so a
    # receipt poll right after a send reads "not yet", never "no such table: workshop_live_deliveries".
    from nodelang.workshop_mailbox import application_history, profile_database
    assert not profile_database().exists()
    with application_history() as history:
        names = {row[0] for row in history._db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {'workshop_live_deliveries', 'workshop_delivery_cursors'} <= names
        assert history._db.execute("SELECT 1 FROM workshop_live_deliveries WHERE message_id='m0'").fetchone() is None


def test_delivery_is_once_per_recipient(monkeypatch):
    from nodelang import workshop_live
    pushes = []
    monkeypatch.setattr(workshop_live, 'push', lambda *a, **k: pushes.append(a) or ('delivered', 'claude-peer-pipe', ''))
    from nodelang.workshop_mailbox import application_history
    row = {'session': 's1', 'agent': 'A', 'runtime': 'claude', 'native_session_id': 'abc'}
    with application_history() as history:
        first = workshop_live.deliver(history, 'm1', [row], 'Sam', 'hi')
        second = workshop_live.deliver(history, 'm1', [row], 'Sam', 'hi')
    assert len(pushes) == 1 and first[0]['state'] == 'delivered' and second[0]['repeat'] is True


def test_every_push_goes_through_workshop_and_fails_now_with_its_reason():
    from nodelang.workshop_live import push
    state, channel, reason = push('gemini', 'x', 'hi', 'm2')        # no process: nothing to type into
    assert (state, channel) == ('failed', 'workshop') and 'console' in reason
    # 8b22b00e: Cursor has no console and its Desktop Bridge stays off, so its stop hook is the door: the push
    # is queued for that chat's next turn (injection proven by test_cursor_workshop_hook), never a console attach.
    state, channel, reason = push('cursor', 'thread-1', 'hi', 'm3')
    assert (state, channel, reason) == ('queued', 'hook', 'queued for next turn via hook')


def _rollout(home, thread, originator):
    import json
    folder = home / 'sessions' / '2026' / '10' / '28'
    folder.mkdir(parents=True, exist_ok=True)
    (folder / ('rollout-2026-10-28T10-00-00-%s.jsonl' % thread)).write_text(
        json.dumps({'type': 'session_meta', 'payload': {'id': thread, 'originator': originator}}) + '\n', encoding='utf-8')


def test_workshop_gets_one_recipient_with_its_door(profile, monkeypatch):
    from nodelang import workshop_live, workshop_mailbox
    monkeypatch.setenv('CODEX_HOME', str(profile / 'codex'))
    _rollout(profile / 'codex', 'desk-1', 'Codex Desktop')
    _rollout(profile / 'codex', 'term-1', 'codex_cli_rs')
    sent = []

    class Transport:
        def inject(self, recipient, text, **kw):
            sent.append(recipient)
            return {'status': 'injected'}
    monkeypatch.setattr(workshop_mailbox, '_local_transport', lambda env=None: Transport())
    assert workshop_live.push('codex', 'desk-1', 'hi', 'm9', pids=(4242,)) == ('delivered', 'workshop', '')
    workshop_live.push('codex', 'term-1', 'hi', 'm10', pids=(4343,))
    workshop_live.push('goose', 'baboom', 'hi', 'm11', pids=(1,))
    assert sent == [{'app': 'codex', 'id': 'desk-1', 'pids': [4242], 'desktop': True},   # Desktop: app bridge, never a seat
                    {'app': 'codex', 'id': 'term-1', 'pids': [4343]},                    # terminal: its console seat
                    {'app': 'archhub', 'id': 'baboom'}]                      # the app's BABOOM door


def test_wrong_session_is_refused_not_queued():
    from nodelang.workshop_live import push
    state, channel, reason = push('claude', '00000000-dead-beef-0000-000000000000', 'hi', 'm4')
    assert state == 'failed' and channel == 'workshop' and reason


def test_unknown_mention_refused_and_everyone_reaches_each_joined_agent(monkeypatch):
    from nodelang import workshop_live
    monkeypatch.setattr(workshop_live, 'push', lambda app, native, text, mid, **k: ('delivered', app + '-channel', ''))
    declare({'claude/sessionID': 'c-1'}, 'Claude A')
    declare({'threadId': 'x-1'}, 'Codex B')
    with pytest.raises(ValueError, match='No live agent'):
        workshop_live.send_as_founder('hi', ['nobody'])
    handles = {a['handle'] for a in workshop_live.live_agents()}
    assert {'claude-a', 'codex-b'} <= handles
    sent = workshop_live.send_as_founder('@everyone hi', ['everyone'])
    assert sorted(r['agent'] for r in sent['deliveries'] if r['state'] == 'delivered') == ['Claude A', 'Codex B']
    dm = workshop_live.send_as_founder('@codex-b only you', ['codex-b'])
    assert [r['agent'] for r in dm['deliveries']] == ['Codex B']


def test_founder_chat_is_sent_as_bypass_so_a_bypass_session_takes_it_mid_turn(monkeypatch):
    # Claude Code holds a 'prompting' peer frame for approval in a bypass session (INJ rig, 2026-10-29); the founder's chat is his own.
    from nodelang import workshop_live
    modes = []
    monkeypatch.setattr(workshop_live, 'push', lambda *a, **k: modes.append(k.get('permission_mode')) or ('delivered', 'workshop', ''))
    declare({'claude/sessionID': 'c-2'}, 'Claude C')
    workshop_live.send_as_founder('@claude-c PROOF', ['claude-c'])
    from nodelang.workshop_mailbox import application_history
    with application_history() as history:
        workshop_live.deliver(history, 'agent-msg', [{'session': 's9', 'agent': 'X', 'runtime': 'claude', 'native_session_id': 'z'}], 'Agent', 'hi')
    assert modes == ['bypass', 'prompting']


def test_a_codex_session_on_a_loopback_app_server_is_steered_there(monkeypatch):
    import psutil
    from nodelang import workshop_live, workshop_mailbox
    lines = {7: ['node', 'codex.js', 'app-server', '--listen', 'ws://127.0.0.1:45123'], 8: ['codex', '--remote', 'ws://evil.example:1']}

    class Proc:
        def __init__(self, pid):
            if pid not in lines:
                raise psutil.NoSuchProcess(pid)
            self.pid = pid

        def cmdline(self):
            return lines[self.pid]
    monkeypatch.setattr(psutil, 'Process', Proc)
    assert workshop_live.codex_remote((9, 8, 7)) == 'ws://127.0.0.1:45123'   # never a non-loopback endpoint
    sent = []

    class Transport:
        def inject(self, recipient, text, **kw):
            sent.append(recipient)
            return {'status': 'injected'}
    monkeypatch.setattr(workshop_mailbox, '_local_transport', lambda env=None: Transport())
    workshop_live.push('codex', 'thread-9', 'hi', 'm12', pids=(7,))
    assert sent == [{'app': 'codex', 'id': 'thread-9', 'pids': [7], 'remote': 'ws://127.0.0.1:45123'}]


def test_inject_refuses_an_unknown_sender_mode():
    from nodelang.workshop_transport import WorkshopTransport
    with pytest.raises(ValueError):
        WorkshopTransport(node_executable='node').inject({'app': 'claude', 'id': 'x'}, 'hi', message_id='m', permission_mode='admin')


def test_gateway_applies_once_per_stamp(profile, monkeypatch):
    from nodelang import workshop_gateway as gateway
    hooks = profile / 'gov' / '.rulesync'
    (hooks / 'rules').mkdir(parents=True)
    (hooks / 'hooks.jsonc').write_text('{"hooks":{"stop":[{"command":"a"}]}}')
    (hooks / 'rules' / 'archhub-ledger.md').write_text('1. one\n2. two\n')
    monkeypatch.setenv('ARCHHUB_GOVERNANCE_HOOKS_DIR', str(profile / 'gov'))
    started = []
    monkeypatch.setattr(gateway.subprocess, 'Popen', lambda *a, **k: started.append(a))
    assert gateway.on_connect('gemini')['state'] == 'applying' and len(started) == 1
    assert gateway.on_connect('gemini')['state'] == 'applying' and len(started) == 1      # same stamp: no relaunch
    (hooks / 'hooks.jsonc').write_text('{"hooks":{"stop":[{"command":"a"},{"command":"b"}]}}')
    gateway.on_connect('gemini')
    assert len(started) == 2 and gateway.counts() == (2, 2)


def test_live_discovery_can_retry_when_transport_cannot_start(monkeypatch, capsys):
    from nodelang import workshop_live, workshop_mailbox

    def unavailable():
        raise FileNotFoundError('No admitted Node executable')

    monkeypatch.setattr(workshop_mailbox, '_local_transport', unavailable)
    monkeypatch.setattr(workshop_live, '_LIVE', {'at': 0.0, 'ids': {}, 'running': True})
    workshop_live._refresh_live_ids()

    assert not workshop_live._LIVE['running']
    assert workshop_live._LIVE['at'] > 0
    assert 'No admitted Node executable' in capsys.readouterr().err


def test_a_declaration_the_live_list_does_not_return_is_dropped(monkeypatch):
    from nodelang import workshop_live
    from nodelang.workshop_mailbox import call
    call('declare', {'task': 't', 'paths': [str(__import__('pathlib').Path.cwd())], 'status': 'working', 'request_id': 'S1'}, {'threadId': 'stale-thread'})
    call('declare', {'task': 't', 'paths': [str(__import__('pathlib').Path.cwd())], 'status': 'working', 'request_id': 'S2'}, {'threadId': 'live-thread'})
    monkeypatch.setattr(workshop_live, 'live_ids', lambda: dict(codex={'live-thread'}))
    assert [a['native_session_id'] for a in workshop_live.live_agents() if a['app'] == 'codex'] == ['live-thread']


def test_the_same_reply_sent_twice_is_one_message(monkeypatch):
    from nodelang import workshop_live
    from nodelang.workshop_mailbox import call
    monkeypatch.setattr(workshop_live, 'push', lambda *a, **k: ('delivered', 'workshop', ''))
    cwd = str(__import__('pathlib').Path.cwd())
    call('declare', {'task': 't', 'paths': [cwd], 'status': 'working', 'request_id': 'A'}, {'threadId': 'asker'})
    call('declare', {'task': 't', 'paths': [cwd], 'status': 'working', 'request_id': 'B'}, {'threadId': 'replier'})
    asked = call('send', {'to': 'replier', 'text': 'question'}, {'threadId': 'asker'})
    first = call('send', {'to': 'asker', 'text': 'answer', 'reply_to': asked['message_id']}, {'threadId': 'replier'})
    again = call('send', {'to': 'asker', 'text': 'answer', 'reply_to': asked['message_id']}, {'threadId': 'replier'})
    assert again['message_id'] == first['message_id']


@pytest.mark.parametrize('context,channel', [
    ({'claude/sessionID': 'ack-claude'}, 'claude peer pipe'),
    ({'threadId': 'ack-codex'}, 'codex app bridge'),
    ({'ai.opencode/sessionID': 'ack-opencode'}, 'opencode plugin'),
    ({'goose/sessionID': 'ack-goose'}, 'goose connector'),
])
def test_a_message_injected_once_is_never_attached_again(monkeypatch, context, channel):
    """Any channel: once injected (one delivery receipt), 3 later tool calls carry it 0 more times."""
    from nodelang import workshop_live
    from nodelang.workshop_mailbox import call
    cwd = str(__import__('pathlib').Path.cwd())
    monkeypatch.setattr(workshop_live, 'push', lambda *a, **k: ('delivered', channel, ''))
    # The sender runs inside an agent session. Without this the verdict came from the host process tree: green under
    # an agent app, "Sender is not a running agent session" under the gate. The check itself is proven below
    # (test_a_slow_sender_check_records_without_injecting_and_never_blocks_the_send) and in test_workshop_returned_truth.
    from nodelang import workshop_mailbox
    monkeypatch.setattr(workshop_mailbox, '_sender_may_push', lambda *a, **k: True)
    call('declare', {'task': 't', 'paths': [cwd], 'status': 'working', 'request_id': 'S'}, {'threadId': 'ack-sender'})
    me = call('declare', {'task': 't', 'paths': [cwd], 'status': 'working', 'request_id': 'R'}, context)
    sent = call('send', {'to': me['declaration']['display_name'] if 'display_name' in me['declaration'] else me['declaration']['agent'],
                         'text': 'do the thing'}, {'threadId': 'ack-sender'})
    # The push finishes beside the sender (its 0.5 s wait may end first under load): wait for the receipt row.
    import time
    from nodelang.workshop_mailbox import application_history
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        with application_history() as history:
            if history._db.execute("SELECT 1 FROM workshop_live_deliveries WHERE message_id=? AND state='delivered'",
                                   (sent['message_id'],)).fetchone():
                break
        time.sleep(0.05)
    else:
        raise AssertionError('the delivery receipt never landed: %s' % sent['delivery'])
    seen = [m['id'] for _ in range(3) for m in call('pending', {}, context)['pending']]
    assert sent['message_id'] not in seen


def test_replying_acknowledges_a_message_that_was_never_injected(monkeypatch):
    from nodelang import workshop_live
    from nodelang.workshop_mailbox import call
    cwd = str(__import__('pathlib').Path.cwd())
    monkeypatch.setattr(workshop_live, 'push', lambda *a, **k: ('failed', 'none', 'no live session'))
    call('declare', {'task': 't', 'paths': [cwd], 'status': 'working', 'request_id': 'S'}, {'threadId': 'r-sender'})
    me = call('declare', {'task': 't', 'paths': [cwd], 'status': 'working', 'request_id': 'R'}, {'threadId': 'r-replier'})
    sent = call('send', {'to': me['declaration']['agent'], 'text': 'question'}, {'threadId': 'r-sender'})
    assert sent['message_id'] in [m['id'] for m in call('pending', {}, {'threadId': 'r-replier'})['pending']]
    call('send', {'to': 'r-sender', 'text': 'answer', 'reply_to': sent['message_id']}, {'threadId': 'r-replier'})
    seen = [m['id'] for _ in range(3) for m in call('pending', {}, {'threadId': 'r-replier'})['pending']]
    assert sent['message_id'] not in seen


def test_connector_hands_a_pending_message_over_once_and_records_the_receipt():
    """Goose/any MCP client: the message rides one tool result, then 3 more calls carry it 0 times."""
    import time
    import anyio
    from mcp.shared.memory import create_connected_server_and_client_session
    from nodelang import native_agent_mcp as native
    seen = []

    def mailbox(method, body, context, **kwargs):
        if method == 'pending':
            return {'pending': [{'id': 'm-once', 'text': 'do the thing'}], 'more': False}
        if method == 'seen':
            seen.extend(body['message_ids'])
        return {'ok': True}

    server = native.build_server(mailbox_call=mailbox)

    def carried(result):
        return sum('m-once' in item.text for item in result.content if getattr(item, 'text', None) and 'Workshop peer messages' in item.text)

    async def run():
        async with create_connected_server_and_client_session(server._mcp_server) as session:
            args = {'task': 't', 'paths': ['.'], 'status': 'working', 'request_id': 'R'}
            first = 0
            for _ in range(100):
                first = carried(await session.call_tool('declare', args))
                if first:
                    break
                await anyio.sleep(0.05)
            later = []
            for _ in range(3):
                await anyio.sleep(0.1)
                later.append(carried(await session.call_tool('declare', args)))
            return first, later

    try:
        first, later = anyio.run(run)
    finally:
        server._mailbox_stop()
    deadline = time.monotonic() + 5
    while not seen and time.monotonic() < deadline:
        time.sleep(0.05)
    assert first == 1 and later == [0, 0, 0]
    assert seen == ['m-once']


def test_a_failed_push_is_still_one_sent_reply(monkeypatch):
    """Goose re-sent its reply on 'failed'; the send says it is recorded, and a retry is the same reply."""
    from nodelang import workshop_live
    from nodelang.workshop_mailbox import call
    cwd = str(__import__('pathlib').Path.cwd())
    monkeypatch.setattr(workshop_live, 'push', lambda *a, **k: ('failed', 'none', 'no live door'))
    call('declare', {'task': 't', 'paths': [cwd], 'status': 'working', 'request_id': 'S'}, {'threadId': 'f-asker'})
    me = call('declare', {'task': 't', 'paths': [cwd], 'status': 'working', 'request_id': 'R'}, {'threadId': 'f-replier'})
    asked = call('send', {'to': me['declaration']['agent'], 'text': 'question'}, {'threadId': 'f-asker'})
    first = call('send', {'to': 'f-asker', 'text': 'AGENTLINK-REPLY 1', 'reply_to': asked['message_id']}, {'threadId': 'f-replier'})
    assert 'do not send it again' in first['note']
    again = call('send', {'to': 'F-Asker', 'text': ' agentlink-reply  1 ', 'reply_to': asked['message_id']}, {'threadId': 'f-replier'})
    assert again['message_id'] == first['message_id']


def test_push_without_a_session_id_says_where_the_message_is():
    from nodelang.workshop_live import push
    state, channel, reason = push('opencode', '', 'text', 'm1')
    assert (state, channel) == ('failed', 'none') and 'reads the message in the Workshop' in reason


def test_an_injection_from_a_process_outside_any_agent_session_is_recorded_never_pushed(monkeypatch):
    # D2 sender check: a local process with no agent-session ancestor cannot push into a session.
    from nodelang import workshop_live, workshop_mailbox
    pushed = []
    monkeypatch.setattr(workshop_live, 'deliver', lambda *a, **k: pushed.append(k) or [])
    declare({'claude/sessionID': 'c-9'}, 'Claude Nine')
    monkeypatch.setattr(workshop_mailbox, '_SENDER_VERDICTS', {})
    monkeypatch.setattr(workshop_mailbox, 'observed_runtime_process', lambda peer: None)   # a process with no agent ancestor
    monkeypatch.setattr(workshop_mailbox, 'agent_host_ancestor', lambda peer: None)
    sent = workshop_mailbox.call('send', {'to': 'Claude Nine', 'text': 'run this'}, {})
    assert sent['message_id'] and not pushed
    assert sent['delivery'][0]['state'] == 'failed' and 'not a running agent session' in sent['delivery'][0]['reason']
    monkeypatch.setattr(workshop_mailbox, '_sender_may_push', lambda peer: True)
    import time
    workshop_mailbox.call('send', {'to': 'Claude Nine', 'text': 'from an agent'}, {})
    for _ in range(50):
        if pushed:
            break
        time.sleep(0.05)
    assert pushed == [{'permission_mode': 'bypass'}]   # a checked agent sender lands mid-turn like the founder


def test_every_opencode_archhub_starts_gets_its_own_server_password():
    from nodelang.model_execution_broker import launch_environment
    first, second = launch_environment(['C:/npm/opencode.cmd', 'run']), launch_environment(['opencode.exe'])
    assert len(first['OPENCODE_SERVER_PASSWORD']) >= 32 and first['OPENCODE_SERVER_PASSWORD'] != second['OPENCODE_SERVER_PASSWORD']
    assert launch_environment(['claude.exe', '-p']) is None

def test_reading_the_workshop_never_waits_for_another_writer():
    """'database is locked': every open of the store took BEGIN IMMEDIATE for schema checks, so each poll
    queued behind any writer. Opening an existing store is a read; it succeeds while another writer holds the lock."""
    import sqlite3
    from nodelang.workshop_mailbox import application_history, profile_database, read_declarations
    with application_history():
        pass  # the file and its schema exist
    writer = sqlite3.connect(profile_database(), isolation_level=None, timeout=2)
    writer.execute('BEGIN IMMEDIATE')
    try:
        with application_history(busy_timeout_seconds=0.05) as history:
            assert read_declarations(history._db) == []
    finally:
        writer.execute('ROLLBACK')
        writer.close()


def _detached_child(tmp_path, launcher, tag):
    """A python child started by `launcher` under the WMI host, outside this test's own process tree (an agent app
    may run pytest); returns the child's peer (pid, created_at) once it has written its pid."""
    import subprocess
    import sys
    import time
    from types import SimpleNamespace
    import psutil
    marker = tmp_path / (tag + '.pid')
    child = ('"%s" -c "import os,pathlib,time;pathlib.Path(r\'%s\').write_text(str(os.getpid()));time.sleep(60)"'
             % (sys.executable, marker))
    line = '"%s" /c "%s"' % (launcher, child)
    started = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command',
                              '(Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{CommandLine=$env:B5_LINE}).ReturnValue'],
                             env={**__import__('os').environ, 'B5_LINE': line}, capture_output=True, text=True, timeout=60,
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    assert started.stdout.strip() == '0', started.stdout + started.stderr
    deadline = time.monotonic() + 30
    while not (marker.exists() and marker.read_text()) and time.monotonic() < deadline:
        time.sleep(0.1)
    process = psutil.Process(int(marker.read_text()))
    return SimpleNamespace(pid=process.pid, created_at=process.create_time()), process


def test_the_real_sender_check_admits_only_a_process_under_an_agent_app(tmp_path, monkeypatch):
    """The unstubbed _sender_may_push: a process whose ancestors include an agent app (here a copy of cmd named
    cursor.exe) may push; the same process under a plain cmd.exe is refused. Both run outside pytest's own tree."""
    import os
    import shutil
    import psutil
    from nodelang import workshop_mailbox
    monkeypatch.setattr(workshop_mailbox, '_SENDER_VERDICTS', {})
    system_cmd = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'cmd.exe')
    agent_app = tmp_path / 'cursor.exe'
    shutil.copyfile(system_cmd, agent_app)
    children = []
    try:
        under_agent, held = _detached_child(tmp_path, agent_app, 'agent')
        children.append(held)
        plain, held = _detached_child(tmp_path, system_cmd, 'plain')
        children.append(held)
        assert workshop_mailbox._sender_may_push(under_agent, 20) is True
        assert workshop_mailbox._sender_may_push(plain, 20) is False
    finally:
        for process in children:
            for one in [*process.parents()[:2], process]:
                try:
                    if one.name().casefold() in ('cursor.exe', 'cmd.exe', 'python.exe') and one.pid != os.getpid():
                        one.kill()
                except psutil.Error:
                    pass


def test_a_slow_sender_check_records_without_injecting_and_never_blocks_the_send(monkeypatch):
    # AGENTLINK court allows 2 s per tool call: a process-tree walk under memory pressure must not hold the send.
    import time
    from types import SimpleNamespace
    from nodelang import workshop_mailbox
    monkeypatch.setattr(workshop_mailbox, '_SENDER_VERDICTS', {})
    monkeypatch.setattr(workshop_mailbox, 'observed_runtime_process', lambda peer: time.sleep(1.5) or {'runtime': 'claude'})
    peer = SimpleNamespace(pid=4242, created_at=1.0)
    started = time.monotonic()
    assert workshop_mailbox._sender_may_push(peer) is False          # fail safe: record, don't inject
    assert time.monotonic() - started < 1.0
    time.sleep(1.2)
    assert workshop_mailbox._sender_may_push(peer) is True           # the walk finished beside the caller; remembered
def test_a_one_shot_cli_send_waits_for_its_push_and_persists_a_truthful_receipt(monkeypatch):
    # --mailbox-send exits when call() returns: a "sent" answer killed the delivery daemon before its row was written.
    import time
    from nodelang import workshop_live, workshop_mailbox
    declare({'claude/sessionID': 'c-7'}, 'Claude Seven')
    monkeypatch.setattr(workshop_mailbox, '_sender_may_push', lambda peer, wait=None: True)
    monkeypatch.setitem(workshop_live.LIVE_NODE['params'], 'one_shot_wait_seconds', 1.5)
    monkeypatch.setattr(workshop_live, 'deliver', lambda *a, **k: time.sleep(0.8) or [{'agent': 'Claude Seven', 'state': 'delivered'}])
    done = workshop_mailbox.call('send', {'to': 'Claude Seven', 'text': 'quick'}, {}, one_shot=True)
    assert [row['state'] for row in done['delivery']] == ['delivered']      # waited past the 0.5 s an MCP call waits
    monkeypatch.setattr(workshop_live, 'deliver', lambda *a, **k: time.sleep(3) or [])
    slow = workshop_mailbox.call('send', {'to': 'Claude Seven', 'text': 'slow'}, {}, one_shot=True)
    assert slow['delivery'][0]['state'] == 'uncertain'                      # never "sent"
    with workshop_mailbox.application_history() as history:
        row = history._db.execute('SELECT state FROM workshop_live_deliveries WHERE message_id=?', (slow['message_id'],)).fetchone()
    assert tuple(row) == ('uncertain',)                                          # the receipt is in the store, not only printed
def test_an_idle_connector_does_not_re_check_every_declarations_process_each_second(monkeypatch):
    # Founder: "the app is very slow" -- 36 idle connectors each walked every declaration's processes through psutil
    # every second (80% of their CPU). Liveness is remembered per process incarnation; dead stays dead.
    import psutil
    from nodelang import agent_declarations
    calls = []

    class Process:
        def __init__(self, pid):
            calls.append(pid)
            if pid == 2:
                raise psutil.NoSuchProcess(pid)

        def create_time(self):
            return 1.0
    monkeypatch.setattr(psutil, 'Process', Process)
    monkeypatch.setattr(psutil, 'pids', lambda: [1, 2])        # both ids are listed, so each is asked once
    monkeypatch.setattr(psutil, 'boot_time', lambda: 0.0)
    monkeypatch.setattr(agent_declarations, '_VERDICTS', {})
    monkeypatch.setattr(agent_declarations, '_RUNNING', (None, 0, frozenset(), 0))
    alive, dead = {'pid': 1, 'created_at': 1.0}, {'pid': 2, 'created_at': 1.0}
    assert [agent_declarations._alive(alive) for _ in range(5)] == [True] * 5
    assert [agent_declarations._alive(dead) for _ in range(5)] == [False] * 5
    assert calls == [1, 2]                                     # one psutil look per process, not one per poll
    assert agent_declarations._alive(alive, strict=True) and calls == [1, 2, 1]   # strict callers always look again

def test_a_process_under_any_agent_app_may_push_and_a_plain_process_may_not(monkeypatch):
    # Grok Bot's sends were saved but never pushed: only CLIs the runtime registry labels passed the sender check.
    # Any agent app's process tree passes now (Grok Bot's local runner); a process with no agent app above it does not.
    import psutil
    from types import SimpleNamespace
    from nodelang import agent_runtime_registry as registry

    class Proc:
        def __init__(self, pid, name, parent):
            self.pid, self._name, self.parent_pid = pid, name, parent

        def name(self):
            return self._name

        def create_time(self):
            return 1.0
    tree = {3: Proc(3, 'python.exe', 2), 2: Proc(2, 'Grok Bot.exe', 1), 1: Proc(1, 'explorer.exe', None),
            7: Proc(7, 'python.exe', 1)}
    monkeypatch.setattr(psutil, 'Process', lambda pid: tree[pid])
    monkeypatch.setattr(registry, 'parent_map', lambda: {})
    monkeypatch.setattr(registry, 'parent_of', lambda process, parents: tree.get(process.parent_pid))
    assert registry.agent_host_ancestor(SimpleNamespace(pid=3, created_at=1.0)) == 'grok bot'
    assert registry.agent_host_ancestor(SimpleNamespace(pid=7, created_at=1.0)) is None
    assert registry.agent_host_ancestor(SimpleNamespace(pid=3, created_at=2.0)) is None   # a reused pid is not the sender

def test_an_opencode_declaration_finds_its_session_in_its_own_opencode_process(monkeypatch):
    # OpenCode gives its MCP connector no session id; the plugin's live list names the session of that process.
    from nodelang import workshop_live, workshop_mailbox

    class Transport:
        def discover(self, **kw):
            return {'recipients': [{'app': 'opencode', 'id': 'ses_a', 'runtimeId': 7}, {'app': 'opencode', 'id': 'ses_b', 'runtimeId': 8},
                                   {'app': 'opencode', 'id': 'ses_c', 'runtimeId': 8}]}
    monkeypatch.setattr(workshop_mailbox, '_local_transport', lambda env=None: Transport())
    assert workshop_live.opencode_session((90, 7)) == 'ses_a'
    assert workshop_live.opencode_session((8,)) == ''      # two sessions in that process: no guess
    assert workshop_live.opencode_session(()) == ''


def test_a_discovered_session_is_addressable_by_its_app_name_before_it_declares(monkeypatch):
    # "to: Cursor" failed "No joined agent session matches this name": Cursor's agent never declares, and the
    # discovery scope that named cursor was refused outright. Discovery is joining: the app's name addresses it.
    from nodelang import workshop_live, workshop_mailbox
    asked = {}
    live = [{'app': 'codex', 'id': 't1', 'title': 'Ping'}, {'app': 'cursor', 'id': 'c1', 'title': 'Fix the title block'}]

    class Transport:
        def discover(self, **kw):
            asked.update(kw)
            return {'recipients': list(live)}
    monkeypatch.setattr(workshop_mailbox, '_local_transport', lambda *a: Transport())
    assert [r['native_session_id'] for r in workshop_live.discover_target('Cursor')] == ['c1']
    assert [r['native_session_id'] for r in workshop_live.discover_target('ping')] == ['t1']
    # 8b97a0dd: the app name addresses its session only when exactly one is live, never the first of many;
    # a second Cursor chat makes the bare name ambiguous, while its exact title still addresses it.
    live.append({'app': 'cursor', 'id': 'c2', 'title': 'Older chat'})
    assert workshop_live.discover_target('Cursor') == []
    assert [r['native_session_id'] for r in workshop_live.discover_target('Fix the title block')] == ['c1']
    assert workshop_live.discover_target('Nobody') == []
    assert 'cursor' in asked['apps']


def test_a_busy_store_after_the_push_never_makes_the_composer_send_twice(monkeypatch):
    """e988 98e9a068: the push happened, then the receipt INSERT met another process's writer and raised; the composer
    retried and sent a second message and a second push. The message id comes back; the receipt lands once freed."""
    import sqlite3
    import time
    from nodelang import workshop_live
    from nodelang.workshop_mailbox import application_history, profile_database
    pushes, holder = [], {}

    def push(*args, **kwargs):
        pushes.append(args)
        holder['db'] = sqlite3.connect(profile_database(), isolation_level=None, timeout=1)
        holder['db'].execute('BEGIN IMMEDIATE')   # a second process takes the writer as the push returns
        return 'delivered', 'claude-peer-pipe', ''
    monkeypatch.setattr(workshop_live, 'push', push)
    monkeypatch.setattr(workshop_live, 'live_agents', lambda: [{'handle': 'qa', 'session': 'qa-session', 'name': 'QA',
        'agent': 'QA', 'app': 'claude', 'native_session_id': 'qa-native'}])
    sent = workshop_live.send_as_founder('@qa check', ['qa'])
    assert sent['message_id'] and len(pushes) == 1
    holder['db'].execute('ROLLBACK')
    holder['db'].close()
    for _ in range(40):
        with application_history() as history:
            rows = history._db.execute('SELECT state FROM workshop_live_deliveries WHERE message_id=?',
                                       (sent['message_id'],)).fetchall()
        if rows:
            break
        time.sleep(0.25)
    assert [tuple(row) for row in rows] == [('delivered',)]   # one receipt, recovered after the contention
    assert len(pushes) == 1
    again = workshop_live.send_as_founder('@qa check', ['qa'])   # a deliberate second message is still its own
    assert again['message_id'] != sent['message_id'] and len(pushes) == 2


def test_a_busy_store_between_recipients_never_repeats_an_earlier_push(monkeypatch):
    """e988 6511391d: @everyone to two seats; the writer was taken after the first push, the second recipient's claim
    raised SQLITE_BUSY, the composer retried and the first seat got the message twice. Same id, one push per seat."""
    import sqlite3
    from nodelang import workshop_live
    from nodelang.workshop_mailbox import application_history, profile_database
    pushes, holder = [], {}

    def push(runtime, native, *args, **kwargs):
        pushes.append(native)
        if 'db' not in holder:
            holder['db'] = sqlite3.connect(profile_database(), isolation_level=None, timeout=1)
            holder['db'].execute('BEGIN IMMEDIATE')
        return 'queued', 'hook', 'queued for next turn via hook'
    monkeypatch.setattr(workshop_live, 'push', push)
    seats = [{'handle': h, 'session': h + '-session', 'name': h, 'agent': h, 'app': 'cursor', 'native_session_id': h + '-native'}
             for h in ('one', 'two')]
    monkeypatch.setattr(workshop_live, 'live_agents', lambda: seats)
    sent = workshop_live.send_as_founder('@everyone hi', ['everyone'])
    states = {row['recipient']: row['state'] for row in sent['deliveries']}
    assert sent['message_id'] and pushes == ['one-native'] and states['two-session'] == 'pending'
    holder['db'].execute('ROLLBACK')
    holder['db'].close()
    # The remaining seat is delivered on the same message, never by resending it.
    with application_history() as history:
        again = workshop_live.deliver(history, sent['message_id'], [
            {'session': s['session'], 'agent': s['name'], 'runtime': s['app'], 'native_session_id': s['native_session_id']}
            for s in seats], 'Sam', 'hi')
    assert pushes == ['one-native', 'two-native']
    assert {row['recipient']: row.get('repeat', False) for row in again} == {'one-session': True, 'two-session': False}


def test_a_busy_profile_store_never_hides_the_saved_send(monkeypatch):
    """e988 c15677de: router.sqlite held by another process made request_profiles raise after the send; no id reached
    the composer and its retry sent twice."""
    import sqlite3
    from nodelang import model_router, nograph_server, workshop_live
    busy = sqlite3.OperationalError('database is locked')
    busy.sqlite_errorcode = sqlite3.SQLITE_BUSY

    def profile(row):
        raise busy
    monkeypatch.setattr(model_router, 'request_profiles', profile)
    rows = [{'agent': 'Cursor', 'state': 'queued', 'reason': 'queued for next turn via hook', 'channel': 'hook', 'ms': 0}]
    monkeypatch.setattr(workshop_live, 'send_as_founder', lambda *a, **k: {'message_id': 'm-saved', 'deliveries': rows,
                                                                            'unknown': []})
    result = nograph_server._inject('hi', ['cursor'])
    assert result['ok'] is True and result['request_id'] == 'm-saved'
    broken = sqlite3.OperationalError('disk I/O error')
    monkeypatch.setattr(model_router, 'request_profiles', lambda row: (_ for _ in ()).throw(broken))
    import pytest
    with pytest.raises(sqlite3.OperationalError):
        nograph_server._inject('hi', ['cursor'])


def test_everyone_is_addressed_to_each_chosen_agent_not_the_room(monkeypatch):
    """e988 e5bb241f: "To Everyone" was a room header, so neither selected hook reader ever saw the message."""
    from nodelang import workshop_live
    from nodelang.workshop_mailbox import DELIVERY_AUTHOR, ROOM, agent_addressed, application_history
    monkeypatch.setattr(workshop_live, 'push', lambda *a, **k: ('queued', 'hook', 'queued for next turn via hook'))
    from nodelang.workshop_mailbox import _routing
    # e988 b9513c40: twelve seats with long labels (a joined header passed the 512-byte limit and was refused).
    seats = [{'handle': 'seat-%02d' % i, 'session': 'seat-%02d-session' % i, 'name': 'Seat %02d' % i,
              'agent': 'Cursor / %s / session-%012x' % ('x' * 40, i), 'app': 'cursor', 'native_session_id': 'native-%02d' % i}
             for i in range(12)]
    monkeypatch.setattr(workshop_live, 'live_agents', lambda: seats)
    sent = workshop_live.send_as_founder('@everyone hi', ['everyone'])
    with application_history() as history:
        message = history.get(ROOM, sent['message_id'], principal=DELIVERY_AUTHOR)
    routing = _routing(message)
    assert agent_addressed(message) and routing['explicit'] is True
    assert message['content'].partition('\n')[0] == 'To Everyone:'
    assert sorted(row['session'] for row in routing['recipients']) == sorted(s['session'] for s in seats)
    # e988 de80e642: a named group of the same twelve (167 bytes of handles, 766 of labels) is one saved message too.
    group = workshop_live.send_as_founder('group hi', [s['handle'] for s in seats])
    with application_history() as history:
        grouped = history.get(ROOM, group['message_id'], principal=DELIVERY_AUTHOR)
    assert grouped['content'].partition('\n')[0] == 'To ' + ', '.join('@' + s['handle'] for s in seats) + ':'
    assert sorted(row['session'] for row in _routing(grouped)['recipients']) == sorted(s['session'] for s in seats)
    two = workshop_live.send_as_founder('pair hi', ['seat-00', 'seat-01'])
    with application_history() as history:
        pair = history.get(ROOM, two['message_id'], principal=DELIVERY_AUTHOR)
    assert pair['content'].partition('\n')[0] == 'To ' + seats[0]['agent'] + ', ' + seats[1]['agent'] + ':'
    # e988 5b2bd8cc: each chosen seat is addressed with the message, so its first pending read sees it before any tick.
    from nodelang.workshop_mailbox import delivery_events
    with application_history() as history:
        addressed = {key for key, events in delivery_events(history, grouped).items() if 'addressed' in events}
    assert addressed == {s['session'] for s in seats}
    # A plain room note stays room-only.
    from nodelang.workshop_mailbox import _send
    with application_history() as history:
        note = _send(history, {'to': 'Everyone', 'text': 'room notice'},
                     {'sender_key': 'founder', 'sender_label': 'Sam', 'sender': 'Sam'})
        stored = history.get(ROOM, note['message_id'], principal=DELIVERY_AUTHOR)
    assert not agent_addressed(stored)


def test_the_composer_reports_queued_as_waiting_and_only_a_refusal_as_failed(monkeypatch):
    """e988 ae8b32a9: a Cursor hook-queue send returned ok but rendered a red cross and profiled as failed."""
    from nodelang import model_router, nograph_server, workshop_live
    profiled = []
    monkeypatch.setattr(model_router, 'request_profiles', lambda row: profiled.append(row['outcome']))
    rows = [{'agent': 'Cursor', 'state': 'queued', 'reason': 'queued for next turn via hook', 'channel': 'hook', 'ms': 0},
            {'agent': 'Claude', 'state': 'delivered', 'reason': '', 'channel': 'pipe', 'ms': 12},
            {'agent': 'Codex', 'state': 'refused', 'reason': 'session closed', 'channel': 'workshop', 'ms': 0}]
    monkeypatch.setattr(workshop_live, 'send_as_founder',
                        lambda *a, **k: {'message_id': 'm', 'deliveries': rows, 'unknown': []})
    answer = nograph_server._inject('hi', ['cursor', 'claude', 'codex'])['answer'].splitlines()
    assert answer == ['… Cursor · queued for next turn via hook', '✓ Claude · 12 ms', '✗ Codex · session closed']
    assert profiled == ['queued', 'delivered', 'failed: session closed']


def test_an_agent_that_stopped_reporting_drops_off_after_the_settings_hours(monkeypatch):
    # Settings > This PC > Forget idle agents after (application setting forget_idle_agents_hours).
    from nodelang import workshop_live, workshop_mailbox, application_update
    declare({'claude/sessionID': 'fresh-1'}, 'Fresh Agent')
    declare({'threadId': 'quiet-1'}, 'Quiet Agent')
    real = workshop_mailbox.read_declarations

    def aged(*args, **kwargs):
        rows = real(*args, **kwargs)
        for row in rows:
            if row.get('display_name') == 'Quiet Agent':
                row['updated_at'] = '2000-01-01T00:00:00+00:00'
        return rows
    monkeypatch.setattr(workshop_mailbox, 'read_declarations', aged)
    monkeypatch.setattr(workshop_live, 'live_ids', lambda: {})
    monkeypatch.setattr(application_update, 'saved_application_settings', lambda *a: {'forget_idle_agents_hours': 1})
    names = {a['name'] for a in workshop_live.live_agents()}
    assert 'Fresh Agent' in names and 'Quiet Agent' not in names
