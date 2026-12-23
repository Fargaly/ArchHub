"""TESTISO: the test-state override owns every application write destination."""
import json
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import subprocess
import sys
import sqlite3
import shutil
import tempfile
import time
from datetime import datetime
from contextlib import closing
from uuid import uuid4

import pytest


@pytest.fixture
def locked_audit_file(tmp_path):
    """A real Windows writer handle that denies sharing with the audit reader."""
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                  wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    path = tmp_path / 'active.archhub'
    path.write_text('live app telemetry', encoding='utf-8')
    handle = None
    def lock():
        nonlocal handle
        handle = kernel.CreateFileW(str(path), 0x40000000, 0, None, 3, 0, None)
        assert handle != wintypes.HANDLE(-1).value, ctypes.WinError(ctypes.get_last_error())
    def unlock():
        nonlocal handle
        if handle is not None:
            assert kernel.CloseHandle(handle)
            handle = None
    try:
        lock()
        yield path, unlock, lock
    finally:
        unlock()


@pytest.mark.parametrize('leak', [False, True])
def test_audit_reads_after_real_writer_handle_releases(locked_audit_file, monkeypatch, leak):
    path, unlock, _ = locked_audit_file
    marker = 'locked-audit-marker'
    sleep = time.sleep
    waits = []
    def release(delay):
        waits.append(delay)
        sleep(delay)
        unlock()
        path.write_text(marker if leak else 'live app telemetry', encoding='utf-8')
    monkeypatch.setattr(time, 'sleep', release)
    assert _marked_files(path.parent, marker) == ({str(path)} if leak else set())
    assert len(waits) == 1


def test_audit_persistent_real_writer_handle_is_not_proven_clean(locked_audit_file):
    path, _, _ = locked_audit_file
    started = time.monotonic()
    with pytest.raises(PermissionError, match='unreadable, not proven clean') as caught:
        _marked_files(path.parent, 'locked-audit-marker')
    assert str(path) in str(caught.value)
    assert .9 <= time.monotonic() - started < 3


@pytest.mark.parametrize('release', [True, False])
def test_writer_record_audit_retries_real_handle_without_hiding_leak(locked_audit_file, monkeypatch, release):
    path, unlock, lock = locked_audit_file
    unlock()
    run = _fixture_run()
    path.write_text(json.dumps({'writer_session': 'test-session', 'created_at': time.time()}))
    scan = _marked_files
    def scan_then_lock(*args, **kwargs):
        result = scan(*args, **kwargs)
        lock()  # The owner writer opens after the marker scan, before the record read.
        return result
    monkeypatch.setattr(sys.modules[__name__], '_marked_files', scan_then_lock)
    sleep = time.sleep
    def wait(delay):
        sleep(delay)
        if release:
            unlock()
    monkeypatch.setattr(time, 'sleep', wait)
    leaks = _profile_leaks({str(path.parent): []}, run, time.time())
    assert len(leaks) == 1
    assert ('test writer record' if release else 'unreadable, not proven clean') in leaks[0]


def test_state_override_isolates_owners(tmp_path):
    sentinel = tmp_path / 'sentinel'
    sentinel.mkdir()
    state = tmp_path / 'state'
    state.mkdir(exist_ok=True)
    env = dict(os.environ, ARCHHUB_TEST_STATE_DIR=str(state),
               ARCHHUB_STATE_DIR=str(sentinel / 'wrong-state'),
               USERPROFILE=str(sentinel), HOME=str(sentinel),
               LOCALAPPDATA=str(sentinel), APPDATA=str(sentinel),
               PYTHONDONTWRITEBYTECODE='1')
    # Fail before any owner can create a file outside the selected state.
    probe = r'''
import os, sys
from pathlib import Path
sys.path[:0] = ['01.APP', '03.TOOLS']
from tools.real_app_check.profile_guard import install
state = Path(os.environ['ARCHHUB_TEST_STATE_DIR'])
install(state / 'guard.jsonl', protected=[os.environ['USERPROFILE']])
from nodelang import session_files, agent_budget, settings_owner, workshop_mailbox
assert session_files._default_sessions_directory().is_relative_to(state), 'sessions escape test state'
assert agent_budget.router_database().is_relative_to(state), 'router database escapes test state'
assert settings_owner.router_settings_path().is_relative_to(state), 'router settings escape test state'
assert workshop_mailbox.profile_database().is_relative_to(state), 'workshop escapes test state'
sessions = session_files.sessions_directory()
assert sessions.is_relative_to(state)
with agent_budget.connect() as db:
    assert db.execute('SELECT count(*) FROM requests').fetchone() == (0,)
from nodelang.model_router import _application_state_dir
assert _application_state_dir() == state
from nodelang import brain_files, workshop_config
from nodelang.runtime_credentials import BrowserCredentialVault
from nodelang.user_paths import state_directory
for name in ('USERPROFILE', 'HOME', 'LOCALAPPDATA', 'APPDATA'):
    os.environ.pop(name, None)
for path in (brain_files._path(), workshop_config.app_state_dir(),
             BrowserCredentialVault.default_path(), session_files.SessionFiles().metadata):
    assert path.is_relative_to(state), str(path)
from nodelang.quiet_update import _profile_instance
lock = _profile_instance(state)
try:
    assert lock.handle is not None, 'isolated recovery selected an existing profile mutex'
finally:
    lock.close()
for invalid in ('relative-state', '', '~'):
    os.environ['ARCHHUB_TEST_STATE_DIR'] = invalid
    try:
        state_directory()
    except ValueError:
        pass
    else:
        raise AssertionError('invalid test state was accepted: ' + repr(invalid))
'''
    before = _snapshot(sentinel)
    result = subprocess.run([sys.executable, '-B', '-c', probe], env=env,
                            capture_output=True, text=True, timeout=90,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    assert _snapshot(sentinel) == before
    assert result.returncode == 0, result.stdout + result.stderr


def _snapshot(root):
    """Read metadata only; never create, repair, or remove profile contents."""
    if not root.exists():
        return None
    result = {}
    def walk(directory):
        with os.scandir(directory) as entries:
            for entry in entries:
                stat = entry.stat(follow_symlinks=False)
                result[os.path.relpath(entry.path, root)] = [stat.st_mtime_ns, stat.st_size]
                if entry.is_dir(follow_symlinks=False) and not os.path.isjunction(entry.path):
                    walk(entry.path)
    stat = root.stat()
    result['.'] = [stat.st_mtime_ns, stat.st_size]
    walk(root)
    return result


# These files belong to live agent hooks/app telemetry, not verifier owners.
# Their writes can overlap every test run; never infer test leakage from them.
_LIVE_HOOK_FILES = {'governance/ledger.jsonl', 'last_gate_decision.json', 'spans.jsonl'}


def _profile_entries(root):
    """(path relative to root, folder entry) of every file. The real profile holds about 80,000 files, so nothing here
    opens one: the entry already carries the times Windows lists for it."""
    prefix, folders = len(str(root)) + 1, [str(root)]
    while folders:
        try:
            with os.scandir(folders.pop()) as listing:
                entries = list(listing)
        except FileNotFoundError:
            continue  # a live owner removed the folder, or this root does not exist
        for entry in entries:
            if entry.is_symlink() or entry.is_junction():
                continue
            if entry.is_dir(follow_symlinks=False):
                folders.append(entry.path)
            # GRAPHOUT: historical journals and sidecars are outside the run's ownership.
            elif entry.is_file(follow_symlinks=False) and '.universal.sqlite3' not in entry.name.casefold():
                yield entry.path[prefix:].replace(os.sep, '/'), entry


def _profile_files(root):
    return (Path(entry.path) for _relative, entry in _profile_entries(root))


def _child_still_running(pids):
    """Windows lists a write when its handle closes. Only a process that is still running can hold one open, so then
    the scan asks every file itself (minutes instead of seconds)."""
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    for pid in {int(pid) for pid in pids} - {os.getpid()}:
        handle = kernel.OpenProcess(0x100000, False, pid)  # SYNCHRONIZE
        if not handle:
            if ctypes.get_last_error() == 5:  # it runs, and may not be asked
                return True
            continue
        try:
            if kernel.WaitForSingleObject(handle, 0) == 258:  # WAIT_TIMEOUT: not ended
                return True
        finally:
            kernel.CloseHandle(handle)
    return False


def _sessions_snapshot(root):
    # Only the created .archhub set is stable evidence here, never settings or hook mtimes.
    return sorted(str(p.relative_to(root)) for p in _profile_files(root / 'Sessions')
                  if p.suffix.casefold() == '.archhub')


def _created_at(value, fallback):
    try:
        if isinstance(value, (int, float)):
            return value / 1000 if value > 1e11 else value
        return datetime.fromisoformat(str(value).replace('Z', '+00:00')).timestamp()
    except (ValueError, TypeError):
        return fallback


def _owned_record(value, run, end, fallback):
    if isinstance(value, list):
        return any(_owned_record(row, run, end, fallback) for row in value)
    if not isinstance(value, dict):
        return False
    created = _created_at(value.get('created_at', value.get('ts')), fallback)
    ours = (str(value.get('writer_pid', value.get('pid', ''))) in run['pids'] or
            str(value.get('writer_session', value.get('session_id', ''))) in run['sessions'])
    if ours and run['started'] <= created <= end:
        return True
    return any(_owned_record(row, run, end, fallback) for row in value.values())


def _audit_read(path, read):
    """Restart the entire read after a transient Windows sharing failure only."""
    for attempt in range(5):
        try:
            with path.open('rb') as stream:
                return read(stream)
        except OSError as error:
            winerror = getattr(error, 'winerror', None)
            retryable = (isinstance(error, PermissionError) and winerror in (None, 5, 32, 33)
                         or winerror in (32, 33))
            if not retryable:
                raise
            if attempt == 4:
                raise PermissionError(f'{path}: unreadable, not proven clean after 5 attempts') from error
            time.sleep(.25)
    raise AssertionError('Profile audit retry budget exhausted')


def _marked_files(root, marker, *, since=None, entries=None, exact=True):
    patterns = [marker.encode(encoding) for encoding in ('utf-8', 'utf-16-le', 'utf-16-be')]
    # Retain enough bytes for the longest encoded marker crossing a read boundary.
    overlap = max(map(len, patterns)) - 1
    def contains_marker(stream):
        tail = b''
        while chunk := stream.read(1024 * 1024):
            chunk = tail + chunk
            if any(pattern in chunk for pattern in patterns):
                return True
            tail = chunk[-overlap:] if overlap else b''
        return False
    marked = set()
    for relative, entry in _profile_entries(root) if entries is None else entries:
        if relative.startswith('runtime-context/') or relative in _LIVE_HOOK_FILES:
            continue
        if marker in relative:
            marked.add(entry.path)
            continue
        path = Path(entry.path)
        try:
            if since is not None:
                stat = path.stat() if exact else entry.stat(follow_symlinks=False)
                if stat.st_mtime < since and getattr(stat, 'st_birthtime', stat.st_ctime) < since:
                    continue  # A fresh run marker cannot predate this run; writes are also audit-guarded.
            if _audit_read(path, contains_marker):
                marked.add(str(path))
        except FileNotFoundError:
            # Live owners may atomically replace files between enumeration and read.
            continue
    return marked


@pytest.mark.parametrize('winerror,failures,attempts', [(32, 1, 2), (32, 99, 5), (2, 1, 1)])
def test_marker_scan_restarts_locked_reads_and_never_skips_unreadable_files(tmp_path, monkeypatch, winerror, failures, attempts):
    path = tmp_path / 'owner.json'
    marker = 'profile-audit-read-fixture'
    path.write_text(marker, encoding='utf-8')
    original = Path.open
    calls = []
    class LockedRead:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def read(self, *args):
            error = PermissionError('Simulated Windows read handle')
            error.winerror = winerror
            raise error
    def open_file(target, *args, **kwargs):
        if target == path:
            calls.append(target)
            if len(calls) <= failures:
                return LockedRead()
        return original(target, *args, **kwargs)
    monkeypatch.setattr(Path, 'open', open_file)
    if failures == 1 and winerror == 32:
        assert _marked_files(tmp_path, marker) == {str(path)}
    else:
        with pytest.raises(PermissionError) as caught:
            _marked_files(tmp_path, marker)
        if winerror == 32:
            assert str(path) in str(caught.value)
            assert 'unreadable, not proven clean' in str(caught.value)
    assert len(calls) == attempts


def _sqlite_records(path):
    # SQLite may create -shm even with mode=ro. Only open a disposable DB+WAL copy.
    # Never copy an entire profile, and bound temporary disk use on the founder's machine.
    sources = (path, Path(str(path) + '-wal'))
    def versions():
        return [(p.stat().st_size, p.stat().st_mtime_ns) if p.exists() else None for p in sources]
    with tempfile.TemporaryDirectory(prefix='testiso-scan-') as temporary:
        target = Path(temporary) / path.name
        for _ in range(5):
            before = versions()
            if sum(item[0] for item in before if item) > 128 * 1024 * 1024:
                raise ValueError('Owner database exceeds the 128 MiB read-only scan budget')
            for source, version in zip(sources, before):
                destination = Path(temporary) / source.name
                if version is not None:
                    shutil.copyfile(source, destination)
                else:
                    destination.unlink(missing_ok=True)
            if before == versions():
                break
        else:
            raise ValueError('Owner database changed throughout snapshot retries')
        with closing(sqlite3.connect(target)) as db:
            db.execute('PRAGMA query_only=ON')
            db.row_factory = sqlite3.Row
            tables = [row[0] for row in db.execute('SELECT name FROM sqlite_master WHERE type="table"')]
            for table in tables:
                quoted = '"' + table.replace('"', '""') + '"'
                for row in db.execute('SELECT * FROM ' + quoted):
                    record = dict(row)
                    for key, value in list(record.items()):
                        if isinstance(value, str) and value[:1] in ('{', '['):
                            try:
                                record[key] = json.loads(value)
                            except ValueError:
                                pass
                    yield table, record


def _profile_leaks(before, run, end):
    leaks = []
    marker = run['marker']
    since = run['started'] - 1  # Windows file timestamps can lag the wall clock at a write boundary.
    exact = _child_still_running(run['pids'])
    for name in before:
        root = Path(name)
        if not root.exists():
            continue
        entries = list(_profile_entries(root))  # one walk for every check below
        marked = _marked_files(root, marker, since=since, entries=entries, exact=exact)
        for relative, entry in entries:
            if relative.startswith('runtime-context/') or relative in _LIVE_HOOK_FILES:
                continue
            try:
                if marker in relative or entry.path in marked:
                    leaks.append(entry.path + ': test run marker')
                    continue
                parts = relative.casefold().split('/')
                owner_file = (parts[-1].endswith('.archhub') or 'settings' in parts or 'router' in parts[-1] or
                              relative in ('data/sessions/current.json', 'data/sessions/recent.json'))
                if not owner_file:
                    continue
                path = Path(entry.path)
                stat = path.stat()
                born = getattr(stat, 'st_birthtime', stat.st_ctime)
                if stat.st_mtime < since and born < since:
                    continue
                if path.suffix.casefold() in ('.sqlite', '.sqlite3', '.db'):
                    for table, record in _sqlite_records(path):
                        if _owned_record(record, run, end, born):
                            leaks.append(str(path) + ': test writer row in ' + table)
                            break
                elif path.suffix.casefold() in ('.json', '.jsonl', '.archhub'):
                    # Existing documents may be updated, so still inspect their writer records.
                    raw = _audit_read(path, lambda stream: stream.read().decode('utf-8-sig'))
                    rows = [json.loads(line) for line in raw.splitlines() if line] if path.suffix == '.jsonl' else json.loads(raw)
                    if _owned_record(rows, run, end, born):
                        leaks.append(str(path) + ': test writer record')
            except FileNotFoundError:
                # A live owner may atomically replace/remove a file between enumeration and read.
                continue
            except PermissionError as error:
                leaks.append(str(path) + ': unreadable, not proven clean (' + str(error) + ')')
            except (OSError, ValueError, sqlite3.Error) as error:
                leaks.append(str(path) + ': scan incomplete (' + type(error).__name__ + ')')
    return leaks


def _assert_profiles_clean(before, run, end):
    leaks = _profile_leaks(before, run, end)
    assert not leaks, 'Test writes reached real profiles: ' + json.dumps(leaks)


def _run_context():
    context = json.loads(Path(os.environ['ARCHHUB_TEST_PROFILE_SNAPSHOT']).read_text(encoding='utf-8'))
    run = context['run']
    registry = Path(os.environ['ARCHHUB_TEST_PROCESS_DIR'])
    for path in registry.glob('*.json'):
        writer = json.loads(path.read_text(encoding='utf-8'))
        if writer['test_run_id'] == run['marker']:
            run['pids'].append(str(writer['writer_pid']))
            run['sessions'].append(writer['writer_session'])
    return context


def test_release_profiles_unchanged(testiso_run):
    """The session fixture scans after every test and session fixture has finished."""
    context = _run_context()
    assert context['before'] == testiso_run['before']
    assert context['run']['started'] == testiso_run['run']['started']
    assert context['run']['marker'] == os.environ['ARCHHUB_TEST_RUN_ID']
    writer = Path(os.environ['ARCHHUB_TEST_PROCESS_DIR']) / (str(os.getpid()) + '.json')
    assert json.loads(writer.read_text(encoding='utf-8')) == {
        'test_run_id': context['run']['marker'], 'writer_pid': os.getpid(),
        'writer_session': context['run']['marker'] + ':' + str(os.getpid()),
    }


def test_installed_guard_refuses_mixed_case_environment_root(tmp_path):
    protected = tmp_path / 'Protected'
    protected.mkdir()
    log = tmp_path / 'guard.jsonl'
    probe = '''
import sys
from pathlib import Path
sys.path.insert(0, '03.TOOLS')
from tools.real_app_check.profile_guard import install
install()
try:
    Path(sys.argv[1]).write_text('refused')
except AssertionError:
    pass
'''
    target = protected / 'leak.txt'
    env = dict(os.environ, ARCHHUB_PROFILE_GUARD_ROOTS=json.dumps([str(protected).upper()]),
               ARCHHUB_PROFILE_GUARD_LOG=str(log))
    done = subprocess.run([sys.executable, '-B', '-c', probe, str(target)], env=env,
                          capture_output=True, text=True, timeout=30,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    assert done.returncode == 3, done.stdout + done.stderr
    assert not target.exists()
    assert json.loads(log.read_text(encoding='utf-8'))[0] == 'open'


def _fixture_run():
    return {'marker': str(uuid4()), 'started': time.time(),
            'pids': [str(os.getpid())], 'sessions': ['test-session']}


def test_owners_persist_marker_without_changing_values(tmp_path):
    from nodelang import agent_budget, model_router, session_files, settings_owner, workshop_tasks
    from nodelang.nograph_server import JsonFile
    from nodelang.workshop_mailbox import application_history
    marker = os.environ['ARCHHUB_TEST_RUN_ID']
    document = session_files.new_document('TESTISO owner probe')
    path = tmp_path / 'probe.archhub'
    session_files.write_document(path, document)
    assert json.loads(path.read_text())['properties']['_test_writer']['test_run_id'] == marker
    assert session_files.read_document(path) == document
    with_properties = {**document, 'properties': {}}
    session_files.write_document(path, with_properties)
    assert session_files.read_document(path) == with_properties
    owner = JsonFile(tmp_path / 'settings.json', {})
    owner.write({'theme': 'light'})
    assert owner.read() == {'theme': 'light'}
    assert json.loads(owner.path.read_text())['_test_writer']['test_run_id'] == marker
    owner.write([{'path': 'example.archhub'}])
    assert owner.read() == [{'path': 'example.archhub'}]
    assert json.loads(owner.path.read_text())[0]['_test_writer']['test_run_id'] == marker
    sessions = session_files.SessionFiles(tmp_path / 'metadata')
    sessions.remember(path, document)
    sessions._current(document['id'], str(path))
    assert marker in (sessions.metadata / 'recent.json').read_text()
    assert marker in (sessions.metadata / 'current.json').read_text()
    account = settings_owner.AccountFiles(tmp_path / 'account.json')
    account.write('account:test', {'theme': 'light'})
    assert account.read('account:test') == {'theme': 'light'}
    assert json.loads(account.path.read_text())['_test_writer']['test_run_id'] == marker
    model_router.request_profiles({'id': 'probe', 'ts': time.time(), 'agent': 'test',
                                  'model': 'test', 'provider': 'test', 'tokens': 0, 'ms': 0, 'outcome': 'ok'})
    with agent_budget.connect() as db:
        assert marker in db.execute('SELECT writer FROM test_write_provenance WHERE row_id="probe"').fetchone()[0]
    with application_history() as history:
        task = workshop_tasks.create(history, 'TESTISO task', 'test')
        assert marker in history._db.execute('SELECT writer FROM test_write_provenance WHERE row_id=?',
                                            (task['id'],)).fetchone()[0]


def test_child_with_explicit_environment_keeps_marker():
    grandchild = 'import os; print(os.environ["ARCHHUB_TEST_RUN_ID"])'
    child = ('import subprocess,sys; subprocess.run([sys.executable,"-B","-c",' +
             repr(grandchild) + '],env={})')
    done = subprocess.run([sys.executable, '-B', '-c', child],
                          env={'PATH': os.environ.get('PATH', '')}, capture_output=True, text=True,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == os.environ['ARCHHUB_TEST_RUN_ID']
    version = subprocess.run([sys.executable, '--version'], capture_output=True, text=True,
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    assert version.returncode == 0, version.stderr
    assert version.stdout.startswith('Python ')


def test_concurrent_live_writers_are_not_test_leaks(tmp_path):
    root = tmp_path / 'real'
    root.mkdir()
    before = {str(root): _sessions_snapshot(root)}
    run = _fixture_run()
    for name in ('runtime-context/other-session.json', 'governance/ledger.jsonl',
                 'last_gate_decision.json', 'spans.jsonl', 'settings/account.json',
                 'Sessions/live.archhub'):
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps({'writer_pid': -1, 'created_at': time.time()}))
    _assert_profiles_clean(before, run, time.time())


def test_wal_scan_preserves_real_root_bytes_and_mtimes(tmp_path):
    root = tmp_path / 'real'
    root.mkdir()
    run = _fixture_run()
    path = root / 'router.sqlite'
    with sqlite3.connect(path) as writer:
        writer.execute('PRAGMA journal_mode=WAL')
        writer.execute('CREATE TABLE requests (writer_pid INTEGER, ts REAL)')
        writer.execute('INSERT INTO requests VALUES (?, ?)', (os.getpid(), time.time()))
        writer.commit()
        before = _snapshot(root)
        contents = {p.name: p.read_bytes() for p in root.iterdir()}
        with pytest.raises(AssertionError, match='test writer row'):
            _assert_profiles_clean({str(root): []}, run, time.time())
        assert _snapshot(root) == before
        assert {p.name: p.read_bytes() for p in root.iterdir()} == contents


@pytest.mark.parametrize('kind', ['filename', 'content', 'utf16', 'boundary', 'session', 'settings', 'router'])
def test_deliberate_leak_is_refused(tmp_path, kind):
    root = tmp_path / 'real'
    root.mkdir()
    before = {str(root): _sessions_snapshot(root)}
    run = _fixture_run()
    if kind == 'filename':
        (root / (run['marker'] + '.txt')).write_text('leaked')
    elif kind in ('content', 'utf16', 'boundary'):
        raw = ('x' * (1024 * 1024 - 3) if kind == 'boundary' else '') + run['marker']
        (root / 'leak.txt').write_text(raw, encoding='utf-16' if kind == 'utf16' else 'utf-8')
    elif kind == 'router':
        with sqlite3.connect(root / 'router.sqlite') as db:
            db.execute('CREATE TABLE requests (writer_pid INTEGER, ts REAL)')
            db.execute('INSERT INTO requests VALUES (?, ?)', (os.getpid(), time.time()))
    else:
        path = root / ('Sessions/leak.archhub' if kind == 'session' else 'settings/account.json')
        path.parent.mkdir()
        path.write_text(json.dumps({'writer_session': 'test-session', 'created_at': time.time()}))
    with pytest.raises(AssertionError, match='Test writes reached real profiles'):
        _assert_profiles_clean(before, run, time.time())


@pytest.mark.parametrize('kind', ['content', 'settings'])
def test_fresh_leak_with_lagging_file_timestamp_is_refused(tmp_path, kind):
    root = tmp_path / 'real'
    root.mkdir()
    before = {str(root): _sessions_snapshot(root)}
    run = _fixture_run()
    path = root / ('leak.txt' if kind == 'content' else 'settings/account.json')
    path.parent.mkdir(exist_ok=True)
    path.write_text(run['marker'] if kind == 'content' else json.dumps({
        'writer_session': 'test-session', 'created_at': time.time()}), encoding='utf-8')
    _set_times(path, run['started'] - .25)
    with pytest.raises(AssertionError, match='Test writes reached real profiles'):
        _assert_profiles_clean(before, run, time.time())


def _set_times(path, moment):
    """Real created, accessed and written times, as an installed file from before the run has."""
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.restype = wintypes.HANDLE
    handle = wintypes.HANDLE(kernel.CreateFileW(str(path), 0x100, 7, None, 3, 0, None))  # FILE_WRITE_ATTRIBUTES
    ticks = int((moment + 11644473600) * 10_000_000)
    stamp = ctypes.byref(wintypes.FILETIME(ticks & 0xffffffff, ticks >> 32))
    try:
        assert kernel.SetFileTime(handle, stamp, stamp, stamp), ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.CloseHandle(handle)


@pytest.fixture
def installed_profile(tmp_path):
    """A stand-in profile of files from before the run; never the real one."""
    root = tmp_path / 'real'
    for name in ('.venv/Lib/module.py', 'workshop/note.json', 'tool-calls/log.jsonl'):
        path = root / name
        path.parent.mkdir(parents=True)
        path.write_text('installed', encoding='utf-8')
        _set_times(path, time.time() - 86400)
    return root


@pytest.mark.parametrize('name', ['.venv/Lib/module.py', '.venv/Lib/new/added.py', 'workshop/note.json', 'tool-calls/log.jsonl'])
def test_a_write_by_an_unguarded_child_is_refused_anywhere(installed_profile, name):
    root, run = installed_profile, _fixture_run()
    _assert_profiles_clean({str(root): []}, run, time.time())
    target = root / name
    target.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run('echo %s>>"%s"' % (run['marker'], target), shell=True, check=True,  # cmd.exe: no Python guard in it
                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    with pytest.raises(AssertionError, match='test run marker'):
        _assert_profiles_clean({str(root): []}, run, time.time())


def test_a_child_still_holding_its_write_open_is_refused(installed_profile):
    root, run = installed_profile, _fixture_run()
    hold = ('import sys; f = open(sys.argv[1], "ab", buffering=0); f.write(sys.argv[2].encode()); '
            'print("held", flush=True); sys.stdin.read()')
    child = subprocess.Popen([sys.executable, '-c', hold, str(root / 'workshop' / 'note.json'), run['marker']],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    try:
        assert child.stdout.readline().strip() == 'held'
        listed = {name: entry.stat(follow_symlinks=False).st_mtime for name, entry in _profile_entries(root)}
        assert listed['workshop/note.json'] < run['started'] - 1  # Windows does not list it yet: the case this covers
        run['pids'].append(str(child.pid))
        with pytest.raises(AssertionError, match='test run marker'):
            _assert_profiles_clean({str(root): []}, run, time.time())
    finally:
        child.communicate()
    assert not _child_still_running([str(child.pid)])


def test_the_scan_opens_no_unchanged_file(installed_profile, monkeypatch):
    """One stat per file over the real profile's 80,000 files took 10 minutes at the end of every run."""
    asked = []
    real = Path.stat
    monkeypatch.setattr(Path, 'stat', lambda path, **k: asked.append(path) or real(path, **k))
    _assert_profiles_clean({str(installed_profile): []}, _fixture_run(), time.time())
    assert [path for path in asked if path != installed_profile] == []


@pytest.mark.parametrize('encoding', ['utf-8', 'utf-8-sig', 'utf-16-le', 'utf-16-be'])
@pytest.mark.parametrize('bom', [False, True])
def test_marker_scan_is_read_only_across_chunk_boundary(tmp_path, encoding, bom):
    root = tmp_path / 'real'
    root.mkdir()
    marker = str(uuid4())
    encoded = marker.encode(encoding)
    prefix = (b'\xff\xfe' if encoding == 'utf-16-le' else b'\xfe\xff') if bom and encoding.startswith('utf-16') else b''
    target = root / 'content.bin'
    target.write_bytes(prefix + b'x' * (1024 * 1024 - len(prefix) - 1) + encoded)
    named = root / (marker + '.txt')
    named.write_bytes(b'filename only')
    excluded = ['runtime-context/nested/leak.txt', *_LIVE_HOOK_FILES]
    for name in excluded:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(encoded)
    contents = {str(path): path.read_bytes() for path in _profile_files(root)}
    # Enumerate the completed fixture before recording Windows directory metadata.
    _snapshot(root)
    before = _snapshot(root)
    assert _marked_files(root, marker) == {str(target), str(named)}
    assert _snapshot(root) == before
    assert {str(path): path.read_bytes() for path in _profile_files(root)} == contents
