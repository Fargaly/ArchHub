"""D-011 audit 2026-12-06: the installed launcher logged "Workshop injection deferred: database is locked" five times
(latest 12/06 18:09). The delivery worker ticks while every agent's own process sends, declares and reads on the
same file. Real processes and real SQLite in a disposable profile; no mock store."""
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest

PROGRAM = """from nodelang.workshop_mailbox import call
import json, sys, time
name, start = sys.argv[1], float(sys.argv[2])
ctx = {'threadId': name}
while time.time() < start:
    time.sleep(.01)
errors = 0
call('declare', {'task': name, 'paths': [name], 'status': 'working', 'request_id': name}, ctx)
for i in range(40):
    try:
        call('send', {'to': 'writer0, writer1, founder', 'text': name + ':' + str(i), 'idempotency_key': str(i)}, ctx)
        call('read', {'since': 0}, ctx)
    except Exception as exc:
        errors += 'locked' in str(exc)
print(json.dumps({'lock_errors': errors}))
"""


@pytest.fixture
def profile(tmp_path, monkeypatch):
    for name in ('LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'TEMP', 'TMP'):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.setenv('ARCHHUB_TEST_STATE_DIR', str(tmp_path))
    monkeypatch.setenv('ARCHHUB_COORDINATION_ENDPOINT', 'http://127.0.0.1:1/coordination')
    return tmp_path


def test_a_poll_whose_cursor_did_not_move_takes_no_write_lock(profile):
    import sqlite3
    from nodelang.workshop_mailbox import call, profile_database
    ctx = {'threadId': 'poller'}
    call('declare', {'task': 'poll', 'paths': [str(profile)], 'status': 'working', 'request_id': 'poll'}, ctx)
    sent = call('send', {'to': 'founder', 'text': 'one'}, ctx)
    call('read', {'since': sent['sequence']}, ctx)                 # records this reader's cursor once
    writer = sqlite3.connect(profile_database(), isolation_level=None, timeout=2)
    writer.execute('BEGIN IMMEDIATE')                              # another agent holds the writer lock
    try:
        started = time.monotonic()
        page = call('read', {'since': sent['sequence']}, ctx, timeout_seconds=0.5)
        assert time.monotonic() - started < 0.5
    finally:
        writer.execute('ROLLBACK')
        writer.close()
    assert page['messages'] == []


def test_delivery_ticks_never_hit_a_lock_while_six_agent_processes_write(profile):
    from nodelang import workshop_mailbox
    from nodelang.workshop_mailbox import WorkshopInjection, call
    call('declare', {'task': 'seed', 'paths': [str(profile)], 'status': 'working', 'request_id': 'seed'},
         {'threadId': 'seed'})
    worker = WorkshopInjection(owner=object(), transport=None, tick_seconds=0.05)
    failures, ticks, stop = [], [0], threading.Event()

    def deliver():
        while not stop.is_set():
            try:
                worker.tick()
            except Exception as exc:                      # the worker's own loop logs this as "deferred"
                failures.append(type(exc).__name__ + ': ' + str(exc))
            ticks[0] += 1
            time.sleep(0.05)
    thread = threading.Thread(target=deliver)
    thread.start()
    start = str(time.time() + 3)
    env = {**os.environ, 'PYTHONPATH': str(Path(workshop_mailbox.__file__).resolve().parents[1])}

    def run(name):
        result = subprocess.run([sys.executable, '-B', '-c', PROGRAM, name, start], capture_output=True, text=True,
                                timeout=180, env=env,
                                **({'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {}))
        assert result.returncode == 0, result.stderr[-2000:]
        return json.loads(result.stdout.strip().splitlines()[-1])['lock_errors']
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            agent_errors = list(pool.map(run, ['writer%d' % i for i in range(6)]))
    finally:
        stop.set()
        thread.join(30)
    assert ticks[0] > 20
    assert agent_errors == [0] * 6
    assert failures == []
