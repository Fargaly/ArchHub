"""Disposable test state, run attribution and a final real-profile scan."""
import json
import os
import site
from pathlib import Path
import subprocess
import tempfile
import time
from uuid import uuid4

import pytest

# Profile isolation must not relocate the interpreter's installed dependencies.
os.environ.setdefault('PYTHONUSERBASE', site.getuserbase())

# Use the existing child wrapper so grandchildren keep the same provenance.
import sys
sys.path[:0] = [str(Path(__file__).resolve().parents[1] / '03.TOOLS'),
                str(Path(__file__).resolve().parent / 'tests')]
from tools.real_app_check.profile_guard import harness_reads, install
from test_state_isolation import _sessions_snapshot, _profile_leaks, _run_context


VENDOR_CLIS = ('opencode', 'codex', 'claude', 'gemini', 'goose', 'cursor-agent', 'copilot', 'qwen', 'crush', 'amp')


def _vendor_stubs(folder, allowed=()):
    """A folder of stubs that fail, one per vendor agent CLI name except the allowed ones."""
    folder.mkdir(parents=True, exist_ok=True)
    for name in VENDOR_CLIS:
        if name not in allowed:
            (folder / (name + '.cmd')).write_text('@exit /b 1\r\n', encoding='ascii')
    return folder


@pytest.fixture(autouse=True)
def real_vendor_cli(request, monkeypatch):
    """A court marked real_vendor_cli("codex") proves that CLI's own behaviour: only that name resolves past the stubs
    to the real program, with no login and no network (an unroutable proxy); its own fixture gives it an isolated
    HOME. Every other court resolves every vendor name to a stub that fails."""
    marker = request.node.get_closest_marker('real_vendor_cli')
    if marker is None:
        return
    stubs = _vendor_stubs(request.getfixturevalue('tmp_path') / 'agent-stubs-except', set(marker.args))
    monkeypatch.setenv('PATH', str(stubs) + os.pathsep + request.config._path_without_stubs)
    for name in list(os.environ):
        if name.upper().endswith('_API_KEY') or name.upper() in ('OPENAI_BASE_URL', 'CODEX_API_KEY'):
            monkeypatch.delenv(name)
    for name in ('HTTPS_PROXY', 'HTTP_PROXY', 'ALL_PROXY'):
        monkeypatch.setenv(name, 'http://127.0.0.1:9')
    monkeypatch.setenv('NO_PROXY', '127.0.0.1,localhost')  # the court's own loopback listeners stay reachable


def pytest_configure(config):
    """Collection precedes fixtures, so prepare their guarded context before imports."""
    config.addinivalue_line('markers', 'real_scanner: the test runs the real secret scanner (no stand-in)')
    config.addinivalue_line('markers', 'real_broker_binding: decisions bind to the state folder this process serves')
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Volatile Environment') as key:
        home = Path(winreg.QueryValueEx(key, 'USERPROFILE')[0])
        local = Path(winreg.QueryValueEx(key, 'LOCALAPPDATA')[0])
    # A short base (gitignored .cache/t) and a unique per-run folder: the worktree path plus pytest's and Playwright's
    # own folders stayed under Windows' path limit only barely (ENAMETOOLONG in mkdtemp, git init) with the long names.
    directory = Path(__file__).resolve().parents[1] / '.cache' / 't'
    directory.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix='p', dir=directory))
    if not config.option.basetemp:   # tmp_path under the run folder, not TEMP\pytest-of-<user>\pytest-<n>
        config.option.basetemp = str(root / 'b')
    sentinel = root / 'sentinel'
    sentinel.mkdir()
    state = root / 'state'
    state.mkdir()
    temporary = root / 'tmp'
    temporary.mkdir()
    protected = [home / 'ArchHub', home / '.archhub', local / 'ArchHub', sentinel]
    marker = str(uuid4())
    context = {'before': {str(path): _sessions_snapshot(path) for path in protected},
               'run': {'marker': marker, 'started': time.time(), 'pids': [str(os.getpid())],
                       'sessions': [marker + ':' + str(os.getpid())]}}
    baseline = root / 'profile-snapshot.json'
    baseline.write_text(json.dumps(context), encoding='utf-8')
    log = root / 'writes.jsonl'
    patch = pytest.MonkeyPatch()
    config.add_cleanup(patch.undo)
    config._testiso_context = context
    config._testiso_untracked = _untracked_source_files()
    for name in ('USERPROFILE', 'HOME', 'LOCALAPPDATA', 'APPDATA'):
        patch.setenv(name, str(sentinel))
    # Courts never open, list or run the installed app's files (e81cf): the same guard refuses it, except the
    # interpreter's own venv and, in the release rig only (ARCHHUB_RELEASE_RIG=1), the pinned scanner it checks.
    installed = local / 'ArchHub'
    venv = installed / '.venv'  # read-only, and only the interpreter, its config and its libraries
    allowed = [venv / 'Scripts' / 'python.exe', venv / 'Scripts' / 'pythonw.exe', venv / 'pyvenv.cfg', venv / 'Lib']
    if os.environ.get('ARCHHUB_RELEASE_RIG') == '1':
        allowed += [installed / 'runtime' / 'betterleaks' / name for name in ('betterleaks.exe', 'manifest.json')]
    patch.setenv('ARCHHUB_PROFILE_GUARD_READ_ROOTS', json.dumps([str(installed)]))
    patch.setenv('ARCHHUB_PROFILE_GUARD_READ_ALLOW', json.dumps([str(path) for path in allowed]))
    config._testiso_installed_app = installed
    for name in ('TEMP', 'TMP'):
        patch.setenv(name, str(temporary))
    # Courts never start a real vendor agent CLI (it spends tokens, reaches the network and writes its XDG folders into
    # the session profile): every Studio server a court builds probes its providers on a background thread, so each
    # vendor name on PATH is a stub that fails. A court that needs an agent puts its own fake first on PATH.
    config._path_without_stubs = os.environ.get('PATH', '')
    patch.setenv('PATH', str(_vendor_stubs(root / 'agent-stubs')) + os.pathsep + config._path_without_stubs)
    config.addinivalue_line('markers', 'real_vendor_cli(name): this court proves a real vendor CLI\'s own behaviour; '
                                       'only that CLI resolves to the real program, every other vendor name stays a stub')
    for name, value in {
        'ARCHHUB_TEST_STATE_DIR': str(state),
        'ARCHHUB_TEST_RUN_ID': marker,
        'ARCHHUB_TEST_PROCESS_DIR': str(root / 'processes'),
        'ARCHHUB_TEST_PROFILE_SNAPSHOT': str(baseline),
        'ARCHHUB_PROFILE_GUARD_ROOTS': json.dumps([str(path) for path in protected]),
        'ARCHHUB_PROFILE_GUARD_LOG': str(log),
        'ARCHHUB_TEST_SECRET_STORE': 'memory',
        'PYTHONDONTWRITEBYTECODE': '1',
        # Windows PowerShell finds no LocalApplicationData under the sentinel profile and then writes its module
        # cache relative to the working folder (the source tree). Its own variable puts it in this run's temp root.
        'PSModuleAnalysisCachePath': str(temporary / 'ModuleAnalysisCache'),
    }.items():
        patch.setenv(name, value)
    patch.setattr(subprocess, 'Popen', subprocess.Popen)
    install()
    # D-085: the decision capability is issued once per process; the test process takes it first (after the
    # isolation above), as the running server does, so every NoGraphServer a test builds shares it.
    import founder_decision
    founder_decision.server_started()


@pytest.fixture(autouse=True)
def fresh_decision_memory(request, monkeypatch):
    """D-085 rev 2: open permits live in the running server's memory. Each test starts as a fresh server run, so a
    permit an earlier test left open is never taken by a later test's identical call. The test process plays the
    server for whatever temp state folder each test uses; a test marked real_broker_binding keeps the real binding
    of decisions to the state folder whose broker pipe this process holds (the D-085 courts)."""
    from nodelang import hook_decision
    hook_decision._PERMITS.clear()
    hook_decision._DECIDED.clear()
    if not request.node.get_closest_marker('real_broker_binding'):
        monkeypatch.setattr(hook_decision, '_serves', lambda environment=None, store=None: True)


@pytest.fixture(scope='session', autouse=True)
def testiso_run(request):
    """Own the final scan regardless of the scan test's position in the release list."""
    yield request.config._testiso_context
    context = _run_context()
    with harness_reads():  # the leak scan lists the real profile itself; the read guard is for the tests
        leaks = _profile_leaks(context['before'], context['run'], time.time())
    report = Path(os.environ['ARCHHUB_TEST_PROFILE_SNAPSHOT']).with_name('profile-leaks.json')
    report.write_text(json.dumps(leaks, indent=2), encoding='utf-8')
    assert not leaks, 'Test writes reached real profiles: ' + json.dumps(leaks)
    log = Path(os.environ['ARCHHUB_PROFILE_GUARD_LOG'])
    assert not log.exists() or not log.stat().st_size, 'Protected profile write attempts'
    stray = sorted(_untracked_source_files() - request.config._testiso_untracked)
    assert not stray, 'Test writes reached the source tree (only temp roots and gitignored .cache are allowed): ' + json.dumps(stray[:20])
    request.config.pluginmanager.get_plugin('terminalreporter').write_line(
        'TESTISO final profile leaks: ' + json.dumps(leaks) + '; protected write attempts: 0; source-tree writes: 0')


@pytest.fixture(scope='session')
def pinned_runtime(request, tmp_path_factory):
    """name -> this session's own copy of one of the app's pinned runtimes (daily_work_nodes), or None when this PC has
    not fetched it. The harness copies the verified folder once into the session's temp root; tests run the copy and
    never open the installed app's folder (the read guard refuses that)."""
    import shutil
    from nodelang import daily_work_nodes
    copies, root = {}, tmp_path_factory.mktemp('pinned-runtimes')  # session-wide: a test's own TEMP is gone after it

    def copy(name):
        if name not in copies:
            home = '%s-%s' % (name, daily_work_nodes._pin_digest(daily_work_nodes.RUNTIMES[name]))
            source = request.config._testiso_installed_app / 'runtimes' / home
            target = root / home
            with harness_reads():  # the harness reads the pinned folder once; the tests only ever see the copy
                if not target.is_dir() and (source / 'ready.json').is_file():
                    shutil.copytree(source, target)
            copies[name] = target if target.is_dir() else None
        return copies[name]
    return copy


def _untracked_source_files():
    """Untracked, not-ignored files of this checkout: a test that writes into the source tree adds one."""
    repo = Path(__file__).resolve().parents[2]
    listed = subprocess.run(['git', '-C', str(repo), 'ls-files', '--others', '--exclude-standard', '-z'],
                            capture_output=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if listed.returncode:   # no git checkout (an installed copy): nothing to compare
        return frozenset()
    return frozenset(name for name in listed.stdout.decode('utf-8', 'replace').split('\0') if name)


@pytest.fixture(autouse=True)
def working_secret_scanner(request, monkeypatch):
    """The installed app ships Betterleaks; a source checkout may not, and a send with no working scanner is refused
    (spec §11). Every test gets a working scanner that finds nothing, except tests marked real_scanner."""
    if request.node.get_closest_marker('real_scanner'):
        return
    try:
        from nodelang import hook_decision
    except ImportError:
        return
    monkeypatch.setattr(hook_decision, 'scan_secrets', lambda text, environment, **kw: ('ok', [], 'test'))


@pytest.fixture(autouse=True)
def account_folder_per_test(monkeypatch):
    """The account folder follows each test's own temp profile, not the first test's.

    cloud_session._roaming_directory asks Windows (SHGetFolderPathW, CSIDL_APPDATA). shell32 keeps its FIRST answer
    for the whole process, failure included (probe: USERPROFILE without AppData\\Roaming -> 0x80070003, then every
    later profile WITH Roaming -> 0x80070003 too; good first -> every later profile gets that first Roaming). A
    one-process batch switches profiles per test, so whichever test asked first decided for all the rest: 29 chat
    and task-session tests failed "profile directory lookup failed" in the merged run and passed alone. The app runs
    in one profile, so the OS answer is right there; here each lookup is answered as Windows expands it for the
    current profile (%USERPROFILE%\\AppData\\Roaming), failing closed the same way when that folder is missing.
    """
    if os.name != 'nt':
        return
    try:
        from nodelang import cloud_session
    except ImportError:
        return

    def roaming():
        folder = Path(os.environ.get('USERPROFILE') or '') / 'AppData' / 'Roaming'
        if not folder.is_absolute() or not folder.is_dir():
            raise OSError('Windows account profile directory lookup failed')
        return folder
    monkeypatch.setattr(cloud_session, '_roaming_directory', roaming)


@pytest.fixture(autouse=True)
def test_state_directory(tmp_path, monkeypatch, testiso_run):
    state = tmp_path / 'state'
    state.mkdir()
    monkeypatch.setenv('ARCHHUB_TEST_STATE_DIR', str(state))
    # Exercise the normal default, without changing a user's saved settings.
    (state / 'settings').mkdir()
    (state / 'settings' / 'settings.json').write_text(
        json.dumps({'sessionsFolder': str(state / 'Sessions')}), encoding='utf-8')
