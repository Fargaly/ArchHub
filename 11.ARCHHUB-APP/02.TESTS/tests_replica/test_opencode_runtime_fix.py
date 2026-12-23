"""OPENCODEFIX: executable ancestry and private-pipe failure boundaries."""
import logging
import os
import subprocess
import sys
import time
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
import win32file
import win32pipe

from nodelang import agent_runtime_registry as registry, hook_decision as hooks, quiet_update

TEST_NODE = {'id': 'test.opencodefix', 'params': {'barrier_seconds': 10, 'pipe_instances': 1}}


def test_opencode_cli_executable_resolution(tmp_path, monkeypatch):
    from nodelang.model_execution_broker import ModelExecutionBroker
    monkeypatch.setattr('shutil.which', lambda name: 'resolved-opencode-cli' if name == 'opencode-cli.exe' else None)
    broker = ModelExecutionBroker(workspace_root=tmp_path)
    assert broker.local_cli_executable('opencode') == 'resolved-opencode-cli'


@pytest.mark.parametrize('name', ['opencode.exe', 'opencode-cli.exe', 'OPENCODE-CLI.EXE'])
def test_opencode_tool_ancestor_and_runtime(monkeypatch, name):
    host = SimpleNamespace(pid=23, name=lambda: name, create_time=lambda: 1,
                           cmdline=lambda: [name, 'run'])
    child = SimpleNamespace(pid=24, name=lambda: 'python.exe', create_time=lambda: 2)
    monkeypatch.setattr('psutil.Process', lambda pid: {23: host, 24: child}[pid])
    monkeypatch.setattr(registry, 'parent_map', lambda: {24: 23})
    found = registry.agent_host_process(SimpleNamespace(pid=24, created_at=2))
    assert found and found['runtime'] == 'opencode'
    assert registry._process_runtime(host) == 'opencode'


def test_update_preserves_opencode_hosted_connector(tmp_path):
    root = tmp_path / 'install'
    chain = [(str(root / 'python.exe'), 'python helper.py'),
             (str(tmp_path / 'vendor' / 'opencode-cli.exe'), 'opencode-cli run')]
    assert quiet_update._agent_transport(chain, root) == 'agent_run'


def test_disconnected_private_pipe_is_busy_without_retry(tmp_path, monkeypatch, caplog):
    env = {'ARCHHUB_TEST_STATE_DIR': str(tmp_path)}
    name = hooks._pipe_name(env)
    server = win32pipe.CreateNamedPipe(name, win32pipe.PIPE_ACCESS_DUPLEX,
        win32pipe.PIPE_TYPE_MESSAGE | win32pipe.PIPE_READMODE_MESSAGE | win32pipe.PIPE_WAIT,
        TEST_NODE['params']['pipe_instances'], 0, 0, 0, None)
    disconnected = threading.Event()
    fairness = hooks._PipeFairness()
    key = (os.getpid(), hooks._process_facts(os.getpid())[3])
    assert fairness.admit(key)

    def close_first():
        win32pipe.ConnectNamedPipe(server, None)
        assert not fairness.admit(key)
        win32pipe.DisconnectNamedPipe(server)
        disconnected.set()

    thread = threading.Thread(target=close_first)
    thread.start()
    create = win32file.CreateFile
    calls = []

    def connect(*args):
        calls.append(args[0])
        assert len(calls) == 1, 'Disconnected, unauthenticated server must not be retried'
        handle = create(*args)
        assert disconnected.wait(TEST_NODE['params']['barrier_seconds'])
        return handle

    monkeypatch.setattr(win32file, 'CreateFile', connect)
    try:
        with caplog.at_level(logging.WARNING):
            assert hooks._broker_call(env, {'op': 'take_permit', 'digest': 'unused'}) == {'_app_busy': True}
        assert 'server pid' in caplog.text.lower()
        assert 'not ArchHub' not in caplog.text
    finally:
        thread.join(TEST_NODE['params']['barrier_seconds'])
        assert not thread.is_alive()
        win32file.CloseHandle(server)


@pytest.mark.parametrize('failure', ['image', 'owner', 'parent', 'parent-image', 'parent-owner', 'parent-age', 'none', 'server-facts', 'expected'])
def test_private_pipe_identity_checks_preserved(tmp_path, monkeypatch, caplog, failure):
    env = {'ARCHHUB_TEST_STATE_DIR': str(tmp_path)}
    server = win32pipe.CreateNamedPipe(hooks._pipe_name(env), win32pipe.PIPE_ACCESS_DUPLEX,
        win32pipe.PIPE_TYPE_MESSAGE | win32pipe.PIPE_READMODE_MESSAGE | win32pipe.PIPE_WAIT,
        TEST_NODE['params']['pipe_instances'], 0, 0, 0, None)
    real_facts = hooks._process_facts(os.getpid())
    image, owner, parent, created = real_facts
    monkeypatch.setattr(hooks, '_expected_server', lambda: (hooks.canonical_path(image), hooks.canonical_path('expected-parent')))
    if failure == 'expected':
        monkeypatch.setattr(hooks, '_expected_server', lambda: None)
    facts = {'image': ('wrong-image', owner, parent, created),
             'owner': (image, 'wrong-owner', parent, created),
             'parent': real_facts, 'server-facts': None}.get(failure, real_facts)
    parent_facts = {'parent': None, 'parent-image': ('wrong-parent', owner, 0, created),
                    'parent-owner': ('expected-parent', 'wrong-owner', 0, created),
                    'parent-age': ('expected-parent', owner, 0, created + 1)}.get(
                        failure, ('expected-parent', owner, 0, created))
    monkeypatch.setattr(hooks, '_process_facts', lambda pid: facts if pid == os.getpid() else parent_facts)
    create = win32file.CreateFile
    calls = []
    def connect(*args):
        calls.append(args[0])
        assert len(calls) == 1
        return create(*args)
    monkeypatch.setattr(win32file, 'CreateFile', connect)
    try:
        with caplog.at_level(logging.WARNING):
            handle = connect(hooks._pipe_name(env), hooks._CLIENT_ACCESS, 0, None,
                             win32file.OPEN_EXISTING, hooks._OVERLAPPED_PIPE, None)
            try:
                assert hooks._trusted_server(handle) is (failure == 'none')
            finally:
                win32file.CloseHandle(handle)
        if failure == 'none':
            assert not caplog.text
            return
        check = 'image' if failure in ('server-facts', 'expected') else failure.split('-')[0]
        assert check in caplog.text.lower()
        assert 'not ArchHub' not in caplog.text  # failed verification does not prove process identity
    finally:
        win32file.CloseHandle(server)


def test_untrusted_broker_refuses_before_state_probe_or_write(tmp_path, monkeypatch):
    # A bad identity must not reach a second OS probe, a request write, or a retry.
    calls = []
    monkeypatch.setattr(win32file, 'CreateFile', lambda *args: calls.append('connect') or object())
    monkeypatch.setattr(win32file, 'CloseHandle', lambda handle: calls.append('close'))
    monkeypatch.setattr(hooks, '_trusted_server', lambda handle: False)
    monkeypatch.setattr(win32pipe, 'GetNamedPipeHandleState', lambda handle: pytest.fail('untrusted state probe'))
    monkeypatch.setattr(win32file, 'WriteFile', lambda *args: pytest.fail('untrusted write'))
    assert hooks._broker_call({'ARCHHUB_TEST_STATE_DIR': str(tmp_path)}, {'op': 'take_permit'}) == {'_server_untrusted': True}
    assert calls == ['connect', 'close']


def test_unverified_identity_is_false_and_distinct_from_closed_app(monkeypatch):
    monkeypatch.setattr(hooks, '_is_broker', lambda env: False)
    monkeypatch.setattr(hooks, '_broker_call', lambda *args: {'_server_untrusted': True})
    asker = {'session': 'private-test'}
    result = hooks._take_permit('unused', {}, asker)
    assert result is hooks._PIPE_UNTRUSTED and not result
    result = hooks._take_native_admission({}, asker, {})
    assert result is hooks._PIPE_UNTRUSTED and not result
    assert 'could not be verified' in hooks.APP_UNVERIFIED
    rendered = hooks.render({'verdict': 'refuse', 'rules': ['app-unverified'], 'notes': []}, 'codex')
    assert 'could not be verified' in rendered['hookSpecificOutput']['permissionDecisionReason']


def test_permit_remains_bound_to_one_call_one_asker_once(tmp_path, monkeypatch):
    asker = {'session': 'private-test', 'vendor': 'opencode'}
    monkeypatch.setattr(hooks, '_PERMITS', {'private-card': {
        'digest': 'exact-call', 'asker': asker, 'at': time.time()}})
    env = {'ARCHHUB_TEST_STATE_DIR': str(tmp_path)}
    assert not hooks._take_permit_here('other-call', asker, environment=env)
    assert not hooks._take_permit_here('exact-call', dict(asker, session='other-session'), environment=env)
    assert not hooks._take_permit_here('exact-call', asker, card='other-card', environment=env)
    assert hooks._take_permit_here('exact-call', asker, card='private-card', environment=env)
    assert not hooks._take_permit_here('exact-call', asker, environment=env)


@pytest.mark.parametrize('executable,trusted', [('pythonw.exe', True), ('python.exe', False)])
def test_real_private_server_launcher_identity(tmp_path, executable, trusted):
    import win32event
    from uuid import uuid4
    ready_name = 'Local\\opencodefix-' + uuid4().hex
    ready = win32event.CreateEvent(None, True, False, ready_name)
    release_name = ready_name + '-release'
    release = win32event.CreateEvent(None, True, False, release_name)
    env = dict(os.environ, ARCHHUB_TEST_STATE_DIR=str(tmp_path))
    script = '''
import sys
sys.path.insert(0, sys.argv[1])
import win32event, win32file, win32pipe
from nodelang import hook_decision as h
pipe = win32pipe.CreateNamedPipe(h._pipe_name(None), win32pipe.PIPE_ACCESS_DUPLEX,
    win32pipe.PIPE_TYPE_MESSAGE | win32pipe.PIPE_WAIT, int(sys.argv[4]), 0, 0, 0, None)
win32event.SetEvent(win32event.OpenEvent(2, False, sys.argv[2]))
win32event.WaitForSingleObject(win32event.OpenEvent(0x100000, False, sys.argv[3]), win32event.INFINITE)
win32file.CloseHandle(pipe)
'''
    process = subprocess.Popen([str(Path(sys.prefix) / 'Scripts' / executable), '-B', '-c', script,
        str(Path(hooks.__file__).parents[1]), ready_name, release_name,
        str(TEST_NODE['params']['pipe_instances'])], env=env)
    try:
        assert win32event.WaitForSingleObject(ready, TEST_NODE['params']['barrier_seconds'] * 1000) == win32event.WAIT_OBJECT_0
        handle = win32file.CreateFile(hooks._pipe_name(env), hooks._CLIENT_ACCESS, 0, None,
                                     win32file.OPEN_EXISTING, hooks._OVERLAPPED_PIPE, None)
        try:
            assert hooks._trusted_server(handle) is trusted
        finally:
            win32file.CloseHandle(handle)
    finally:
        win32event.SetEvent(release)
        try:
            process.wait(timeout=TEST_NODE['params']['barrier_seconds'])
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            win32file.CloseHandle(ready)
            win32file.CloseHandle(release)
