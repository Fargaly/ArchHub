"""The recovery record of an installation: who opens it, who closes it, and what damage it survives."""
import ctypes
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import threading
from types import SimpleNamespace
import _winapi
import pytest

PRODUCT = Path(__file__).resolve().parents[3]
INSTALLER = PRODUCT.parent / '15.RELEASES/installer'
SECOND = 1_000_000_000
MADE = 1_797_000_000 * SECOND
SHARED = ('nodelang/__init__.py', 'nodelang/README.md', 'app/__init__.py', 'LICENSE.md')
# OLD is past the build where an update stops marking addresses as written (host_addin_retarget.keep_addresses);
# that mark has its own court in test_install_prune.py.
OLD, NEW, LATER = '20261207-2200-aaaaaaa', '20261220-0900-bbbbbbb', '20261222-0900-eeeeeee'
BUILT = {OLD: '2026-12-07T18:00:00Z', NEW: '2026-12-20T05:00:00Z', LATER: '2026-12-22T05:00:00Z'}


def _names(build):
    return (*SHARED, 'nodelang/only_%s.py' % build[-7:], 'bridges/revit/2025/%s/RevitMCP.dll' % build,
            'bridges/autocad/2025/%s/AcadMCP.dll' % build)


def _copy(root, inventory, build):
    """What Setup copies: the manifest first, every file in two parts and with its own time."""
    contents = {name: b'one licence' if name == 'LICENSE.md' else (name + build).encode() for name in _names(build)}
    raw = (inventory.HEADER + '\npath\tsha256\n' + ''.join(
        name + '\t' + hashlib.sha256(contents[name]).hexdigest() + '\n' for name in sorted(contents))).encode()
    for name, content in {'source-manifest.tsv': raw, **contents}.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        with (root / name).open('wb') as stream:
            stream.write(content[:7])
            sys.audit('archhub.half', str(root / name))
            stream.write(content[7:])
        os.utime(root / name, ns=(MADE, MADE))
    return raw


def _hold(inventory, root, attempt):
    """ArchHub.iss HoldInstall: Setup's byte, and the updater's unless the record carries this Setup's attempt."""
    root.mkdir(parents=True, exist_ok=True)
    lock = inventory.InstallLock(root)
    try:
        lock.take(inventory.SETUP_BYTE)
        try:
            lock.take(inventory.UPDATER_BYTE)
        except inventory.InstallBusy:
            if '"attempt": "%s"' % attempt not in (root / '.setup-recovery/transaction.json').read_text():
                raise
    except inventory.InstallBusy:
        lock.close()
        raise
    return lock


def _prepare(inventory, root, manifest, digest, attempt):
    assert inventory.main(['--prepare', str(root), str(manifest), digest, attempt]) == 0


def _finish(inventory, root, attempt):
    assert inventory.main(['--finish-setup', str(root), attempt]) == 0


def _identity(root, build):
    (root / 'BUILD_METADATA.json').write_text(json.dumps({'format': 1, 'build_id': build, 'built_at': BUILT[build]}))
    (root / 'BUILD_ID').write_text(build)


def _setup(inventory, tmp_path, root, build, stop=None, attempt='by-hand', locked=True):
    """ArchHub.iss in order: the lock, --prepare, copy, --prune, BUILD_ID, --finish-setup."""
    payload = tmp_path / 'payload' / build
    if not payload.exists():
        _copy(payload, inventory, build)
    digest = hashlib.sha256((payload / 'source-manifest.tsv').read_bytes()).hexdigest()
    lock = _hold(inventory, root, attempt) if locked else None
    try:
        _prepare(inventory, root, payload / 'source-manifest.tsv', digest, attempt)
        _copy(root, inventory, build)
        if stop != 'copied':
            inventory.prune(root, digest)
            _identity(root, build)
            _finish(inventory, root, attempt)
    finally:
        if lock:
            lock.close()


class _Opened(BaseException):
    pass


@pytest.fixture
def start(monkeypatch):
    """The real launcher in the app folder: 'opened', or what it tells the user."""
    def opened(*_args):
        raise _Opened
    said = []
    monkeypatch.setitem(sys.modules, 'nodelang.hidden_children', SimpleNamespace(install=opened))
    monkeypatch.setattr(os, 'execv', opened)
    monkeypatch.setattr(ctypes.windll.user32, 'MessageBoxW', lambda _owner, text, _title, _kind: said.append(text), raising=False)

    def launch(root):
        launcher = root / 'nodelang/launcher.py'
        launcher.write_bytes((PRODUCT / '01.APP/nodelang/launcher.py').read_bytes())
        said.clear()
        try:
            with pytest.raises((_Opened, SystemExit)) as ended:
                runpy.run_path(str(launcher))
        finally:
            launcher.unlink()
        assert (ended.type is SystemExit) == (len(said) == 1)
        return said[0] if said else 'opened'
    return launch


def _whole(root, build):
    names = {path.relative_to(root).as_posix() for path in root.rglob('*') if path.is_file()}
    assert (root / 'BUILD_ID').read_text() == build
    assert all((root / n).read_bytes() == (n + build).encode() for n in _names(build) if n != 'LICENSE.md')
    return names - set(_names(build)) - {'BUILD_ID', 'BUILD_METADATA.json', 'source-manifest.tsv', 'installed-source-state.json',
                                         '.setup-recovery.lock'}


@pytest.fixture
def root(tmp_path, monkeypatch):
    for name in ('LOCALAPPDATA', 'APPDATA', 'ProgramData'):
        monkeypatch.setenv(name, str(tmp_path))
    return tmp_path / 'ArchHub'


@pytest.fixture
def installed(owners, tmp_path, root):
    _setup(owners[1], tmp_path, root, OLD)
    return root


def _staged(updater, state):
    (state / 'updates').mkdir(parents=True)
    package = state / 'updates' / updater.ASSET_NAME
    package.write_bytes(b'the next setup')
    (state / 'updates/staged.json').write_text(json.dumps(
        {'build_id': NEW, 'built_at': BUILT[NEW], 'sha256': hashlib.sha256(package.read_bytes()).hexdigest(), 'phase': 'staged'}))
    return state


def _update(updater, state, root, setup):
    return updater.apply_staged(state, root, runner=setup, stop_runtime=None, drain=lambda *_a: '')


def _attempt(argv):
    return next(part.partition('=')[2] for part in argv if part.startswith('/ARCHHUBDRAIN='))


def test_the_updater_starts_the_next_setup_and_it_finishes(owners, tmp_path, installed):
    updater, inventory = owners
    assert (installed / 'LICENSE.md').exists() and (installed / 'bridges/autocad/2025' / OLD / 'AcadMCP.dll').exists()

    def setup(argv, **_options):
        _setup(inventory, tmp_path, installed, NEW, attempt=_attempt(argv))
        return SimpleNamespace(returncode=0)
    result = _update(updater, _staged(updater, tmp_path / 'state'), installed, setup)
    assert result['applied'], result
    assert _whole(installed, NEW) == set()


def test_no_name_is_recorded_twice_in_two_spellings(owners, installed):
    _, inventory = owners
    rows = inventory.manifest_rows((installed / 'source-manifest.tsv').read_bytes())
    inventory.begin_install_transaction(installed, rows)
    recorded = json.loads((installed / '.setup-recovery/transaction.json').read_text())['files']
    assert len({name.casefold() for name in recorded}) == len(recorded)
    assert 'LICENSE.md' in recorded


@pytest.mark.parametrize('when', [0, 4_400_000_000])
def test_a_file_dated_outside_the_zip_calendar_does_not_block_setup(owners, tmp_path, installed, when):
    own = installed / 'nodelang/own.txt'
    own.write_bytes(b'his own')
    os.utime(own, (when, when))
    _setup(owners[1], tmp_path, installed, NEW)
    assert _whole(installed, NEW) == {'nodelang/own.txt'}


class _MachineStopped(BaseException):
    pass


def _updater_dies(owners, tmp_path, root, setup=None):
    updater, _ = owners
    state = _staged(updater, tmp_path / 'state')

    def stopped(argv, **_options):
        if setup:
            setup(_attempt(argv))
        raise _MachineStopped
    with pytest.raises(_MachineStopped):
        _update(updater, state, root, stopped)
    return state


@pytest.mark.parametrize('halfway', [False, True])
def test_a_setup_finished_by_hand_is_not_undone_by_a_dead_updater(owners, tmp_path, installed, halfway, start):
    updater, inventory = owners
    state = _updater_dies(owners, tmp_path, installed,
                          (lambda attempt: _setup(inventory, tmp_path, installed, NEW, 'copied', attempt)) if halfway else None)
    _setup(inventory, tmp_path, installed, NEW)
    assert start(installed) == 'opened'
    assert _whole(installed, NEW) == set()
    assert not (installed / '.setup-recovery').exists()
    assert updater.begin_update_boot(state, installed)['status'] == 'awaiting_boot'


def test_a_setup_after_a_failed_automatic_update_is_not_undone(owners, tmp_path, installed, start):
    updater, inventory = owners
    failed = _update(updater, _staged(updater, tmp_path / 'state'), installed, lambda *_a, **_o: SimpleNamespace(returncode=5))
    assert failed['status'] == 'failed'
    _setup(inventory, tmp_path, installed, NEW)
    assert start(installed) == 'opened'
    assert _whole(installed, NEW) == set()


def test_the_updater_can_still_undo_a_finished_setup_it_does_not_accept(owners, tmp_path, installed, monkeypatch):
    updater, inventory = owners
    monkeypatch.setattr(updater, '_installed_matches_target', lambda *_a: False)

    def setup(argv, **_options):
        _setup(inventory, tmp_path, installed, NEW, attempt=_attempt(argv))
        return SimpleNamespace(returncode=0)
    result = _update(updater, _staged(updater, tmp_path / 'state'), installed, setup)
    assert result['rolled_back'] is True and not result['applied']
    _whole(installed, OLD)


def test_an_undo_that_stops_halfway_is_completed_by_the_next_start(owners, tmp_path, installed, monkeypatch, start):
    updater, inventory = owners
    monkeypatch.setattr(updater, '_installed_matches_target', lambda *_a: False)
    replace = os.replace

    def setup(argv, **_options):
        _setup(inventory, tmp_path, installed, NEW, attempt=_attempt(argv))

        def held(source, target):
            if Path(target).name == 'README.md':
                raise PermissionError('held by another program')
            replace(source, target)
        monkeypatch.setattr(os, 'replace', held)
        return SimpleNamespace(returncode=0)
    result = _update(updater, _staged(updater, tmp_path / 'state'), installed, setup)
    assert not result['applied'] and not result.get('rolled_back')
    monkeypatch.setattr(os, 'replace', replace)
    assert start(installed) == 'opened'
    _whole(installed, OLD)


def test_a_setup_that_stops_after_a_finished_one_goes_back_to_the_finished_one(owners, tmp_path, installed, start):
    _, inventory = owners
    _updater_dies(owners, tmp_path, installed)
    _setup(inventory, tmp_path, installed, NEW)
    _setup(inventory, tmp_path, installed, OLD, 'copied')
    assert start(installed) == 'opened'
    _whole(installed, NEW)


def test_the_app_opens_again_after_an_update_that_died(owners, tmp_path, installed, start):
    updater, inventory = owners
    state = _updater_dies(owners, tmp_path, installed, lambda attempt: _setup(inventory, tmp_path, installed, NEW, 'copied', attempt))
    assert start(installed) == 'opened'
    assert _whole(installed, OLD) == set()
    boot = updater.begin_update_boot(state, installed)
    assert boot['status'] == 'rolled_back' and 'rolled_back' not in boot  # that key would restart the launcher
    assert updater.begin_update_boot(state, installed)['status'] == 'rolled_back'


def test_an_update_that_died_still_refuses_files_that_are_not_whole(owners, tmp_path, installed):
    updater, _ = owners
    state = _updater_dies(owners, tmp_path, installed)
    (installed / 'app/__init__.py').write_bytes(b'half a file')
    assert updater.begin_update_boot(state, installed)['status'] == 'applying'


def test_the_receipt_and_the_record_reach_the_disk_before_they_replace_the_old_ones(owners, installed, monkeypatch):
    _, inventory = owners
    calls, flush, replace = [], os.fsync, os.replace
    monkeypatch.setattr(os, 'fsync', lambda fd: (calls.append('flush'), flush(fd))[1])
    monkeypatch.setattr(os, 'replace', lambda a, b: (calls.append(Path(b).name), replace(a, b))[1])
    inventory.save_state(installed, {'manifest': None})
    assert calls == ['flush', inventory.RECEIPT]
    calls.clear()
    inventory.begin_install_transaction(installed, {})
    # The package and its reader first: a record without them asks for a restore nobody can do.
    assert calls == ['flush', 'recover.py', 'flush', 'flush', 'transaction.json']
    calls.clear()
    inventory.begin_install_transaction(installed, {'nodelang/later.py': '0' * 64})
    assert calls == ['flush', 'recover.py', 'flush', 'transaction.json']


def test_the_record_goes_first_when_the_transaction_closes(owners, installed, monkeypatch):
    _, inventory = owners
    inventory.begin_install_transaction(installed, {})
    seen = []
    monkeypatch.setattr(shutil, 'rmtree', lambda path, **_o: seen.append(sorted(p.name for p in Path(path).iterdir())))
    inventory.finish_install_transaction(installed)
    assert seen == [['previous.zip', 'recover.py']]


LOSSES = {'gone': lambda folder: (folder / 'previous.zip').unlink(),
          'cut': lambda folder: (folder / 'previous.zip').write_bytes((folder / 'previous.zip').read_bytes()[:50]),
          'record': lambda folder: (folder / 'transaction.json').write_bytes(b'\0' * 40)}


@pytest.mark.parametrize('loss', LOSSES)
def test_a_whole_app_opens_although_nothing_can_be_restored(owners, tmp_path, installed, loss, start):
    _, inventory = owners
    inventory.begin_install_transaction(installed, {})
    LOSSES[loss](installed / '.setup-recovery')
    assert start(installed) == 'opened'
    _whole(installed, OLD)
    assert not (installed / '.setup-recovery').exists()


@pytest.mark.parametrize('loss', LOSSES)
def test_half_an_app_says_what_to_do_and_the_next_setup_repairs_it(owners, tmp_path, installed, loss, start):
    _, inventory = owners
    _setup(inventory, tmp_path, installed, NEW, 'copied')
    LOSSES[loss](installed / '.setup-recovery')
    assert 'Setup' in start(installed)
    assert (installed / '.setup-recovery/transaction.json').exists()  # nothing pretends it was restored
    _setup(inventory, tmp_path, installed, NEW)
    assert start(installed) == 'opened'
    _whole(installed, NEW)


DAMAGE = {'not text': lambda raw: raw[:150] + b'\xff\xfe\x81' + raw[153:], 'cut': lambda raw: raw[:len(raw) // 2],
          'zeros': lambda raw: b'\0' * len(raw), 'empty': lambda raw: b''}


@pytest.mark.parametrize('receipt', ['kept', 'missing'])
@pytest.mark.parametrize('damage', DAMAGE)
def test_a_damaged_manifest_does_not_block_setup(owners, tmp_path, installed, damage, receipt):
    _, inventory = owners
    manifest, own = installed / 'source-manifest.tsv', installed / 'nodelang/own.py'
    manifest.write_bytes(DAMAGE[damage](manifest.read_bytes()))
    own.write_bytes(b'his own')
    os.utime(own, ns=(MADE, MADE))
    if receipt == 'missing':
        (installed / inventory.RECEIPT).unlink()
    _setup(inventory, tmp_path, installed, NEW)
    left = _whole(installed, NEW)
    assert 'nodelang/own.py' in left
    assert len(left) == (1 if receipt == 'kept' else 4)  # without any readable list nothing is removed


@pytest.mark.parametrize('damage', [*DAMAGE, 'list', 'no rows', 'bad pending'])
def test_a_damaged_receipt_does_not_block_setup(owners, tmp_path, installed, damage):
    _, inventory = owners
    receipt, own = installed / inventory.RECEIPT, installed / 'nodelang/own.py'
    own.write_bytes(b'his own')
    os.utime(own, ns=(MADE, MADE))
    other = {'list': b'[]', 'no rows': b'{"manifest": "x"}',
             'bad pending': json.dumps({**json.loads(receipt.read_bytes()), 'pending_prune': {'../x': {}}}).encode()}
    receipt.write_bytes(other[damage] if damage in other else DAMAGE[damage](receipt.read_bytes()))
    _setup(inventory, tmp_path, installed, NEW)
    assert _whole(installed, NEW) == {'nodelang/own.py'}  # the manifest on disk names the exact bytes of the rest


def test_a_damaged_receipt_and_manifest_remove_nothing(owners, tmp_path, installed):
    _, inventory = owners
    (installed / inventory.RECEIPT).write_bytes(b'\0' * 90)
    (installed / 'source-manifest.tsv').write_bytes(b'\0' * 90)
    (installed / 'LICENSE.md').write_bytes(b'the licence of an older version')
    _setup(inventory, tmp_path, installed, NEW)
    assert _whole(installed, NEW) == set(_names(OLD)) - set(_names(NEW))


def test_a_damaged_receipt_does_not_stop_the_updater(owners, tmp_path, installed):
    updater, inventory = owners
    (installed / inventory.RECEIPT).write_bytes(b'\0' * 90)

    def setup(argv, **_options):
        _setup(inventory, tmp_path, installed, NEW, attempt=_attempt(argv))
        return SimpleNamespace(returncode=0)
    assert _update(updater, _staged(updater, tmp_path / 'state'), installed, setup)['applied']
    assert _whole(installed, NEW) == set()


def test_files_of_a_stopped_upgrade_are_removed_by_the_next_setup(owners, tmp_path, installed):
    _, inventory = owners
    receipt = installed / inventory.RECEIPT
    receipt.write_text(json.dumps({**json.loads(receipt.read_bytes()), 'installed_at_ns': MADE - SECOND}))
    os.utime(installed / 'BUILD_ID', ns=(MADE - SECOND, MADE - SECOND))
    stopped = '20261215-0900-ccccccc'  # a published Setup without a recovery record, newer than the installed build
    _copy(installed, inventory, stopped)
    changed = installed / 'bridges/autocad/2025' / stopped / 'AcadMCP.dll'
    changed.write_bytes(b'changed on this machine')
    for name in _names(OLD):
        if (installed / name).exists():
            os.utime(installed / name, ns=(MADE - 2 * SECOND, MADE - 2 * SECOND))
    _setup(inventory, tmp_path, installed, NEW)
    assert _whole(installed, NEW) == {changed.relative_to(installed).as_posix()}


def test_one_user_file_in_the_manifest_does_not_stop_the_clean_up(owners, tmp_path, installed):
    _, inventory = owners
    canvas = installed / 'nodelang/mine.archhub'
    canvas.write_bytes(b'his canvas')
    manifest = installed / 'source-manifest.tsv'
    manifest.write_bytes(manifest.read_bytes() + ('nodelang/mine.archhub\t%s\n' % hashlib.sha256(b'his canvas').hexdigest()).encode())
    _setup(inventory, tmp_path, installed, NEW)
    assert _whole(installed, NEW) == {'nodelang/mine.archhub'}
    assert canvas.read_bytes() == b'his canvas'


def _short_name(path):
    short = ctypes.create_unicode_buffer(500)
    ctypes.windll.kernel32.GetShortPathNameW(str(path), short, 500)
    if Path(short.value).name.lower() == path.name.lower():
        pytest.skip('this disk keeps no short names')
    return Path(short.value).name.lower()


@pytest.mark.parametrize('listed', ['manifest', 'receipt', 'deferred', 'deferred build'])
def test_a_short_name_never_removes_a_new_file(owners, tmp_path, installed, listed):
    """Before: the short name of a file. Now: the new build lists that same file by its long name."""
    _, inventory = owners
    folder = 'bridges/revit/2025/20261224-0900-ddddddd' if listed == 'deferred build' else 'nodelang'
    longer = installed / folder / 'a_file_with_a_long_name.py'
    longer.parent.mkdir(parents=True, exist_ok=True)
    longer.write_bytes(b'new')
    os.utime(longer, ns=(MADE, MADE))
    alias = _short_name(longer.parent if listed == 'deferred build' else longer)
    alias = 'bridges/revit/2025/%s/%s' % (alias, longer.name) if listed == 'deferred build' else 'nodelang/' + alias
    digest = hashlib.sha256(b'new').hexdigest()
    manifest, receipt = installed / 'source-manifest.tsv', installed / inventory.RECEIPT
    before = manifest.read_bytes()
    old = before + ('%s\t%s\n' % (alias, digest)).encode()
    state = json.loads(receipt.read_bytes())
    if listed == 'manifest':  # what a stopped Setup left
        manifest.write_bytes(old)
    elif listed == 'receipt':
        manifest.write_bytes(old)
        receipt.write_text(json.dumps({**state, 'manifest': old.decode(), 'owned_manifest': old.decode()}))
    else:
        receipt.write_text(json.dumps({**state, 'pending_prune': {alias: {'sha256': digest, 'mtime_ns': MADE}}}))
    payload = tmp_path / 'next.tsv'
    payload.write_bytes(before + ('%s\t%s\n' % (longer.relative_to(installed).as_posix(), digest)).encode())
    build = hashlib.sha256(payload.read_bytes()).hexdigest()
    _prepare(inventory, installed, payload, build, 'by-hand')
    manifest.write_bytes(payload.read_bytes())
    inventory.prune(installed, build)
    assert longer.read_bytes() == b'new'


@pytest.mark.parametrize('dropped', ['manifest', 'pending_prune', 'bridge_years', 'installed_at_ns', 'owned_manifest', 'installed_files'])
def test_a_receipt_without_a_field_never_costs_the_user_a_file(owners, tmp_path, installed, dropped):
    _, inventory = owners
    receipt, own = installed / inventory.RECEIPT, installed / 'nodelang/own.py'
    own.write_bytes(b'his own')
    os.utime(own, ns=(MADE, MADE))
    state = json.loads(receipt.read_bytes())
    del state[dropped]
    receipt.write_text(json.dumps(state))
    _setup(inventory, tmp_path, installed, NEW)
    assert own.read_bytes() == b'his own'


PACKAGE = {'installer gone': Path.unlink, 'installer changed': lambda path: path.write_bytes(b'another file'),
           'installer empty': lambda path: path.write_bytes(b''),
           'installer kept': lambda path: None}


@pytest.mark.parametrize('package', PACKAGE)
@pytest.mark.parametrize('phase', ['applying', 'awaiting_boot', 'rolled_back'])
@pytest.mark.parametrize('by_hand', [NEW, LATER])
def test_a_complete_setup_by_hand_opens_whatever_the_updater_left(owners, tmp_path, installed, package, phase, by_hand):
    updater, inventory = owners
    state = _staged(updater, tmp_path / 'state')
    marker = state / 'updates/staged.json'
    marker.write_text(json.dumps({**json.loads(marker.read_text()), 'phase': phase}))
    PACKAGE[package](state / 'updates' / updater.ASSET_NAME)
    _setup(inventory, tmp_path, installed, by_hand)
    assert updater.begin_update_boot(state, installed)['status'] != 'applying'
    updater.confirm_when_free(state, installed, attempts=1)
    assert updater.begin_update_boot(state, installed)['status'] != 'applying'


def test_an_app_opened_from_the_last_page_of_setup_stays_the_new_version(owners, tmp_path, installed, start):
    _setup(owners[1], tmp_path, installed, NEW)  # the user has not left the last page yet
    assert start(installed) == 'opened'
    assert _whole(installed, NEW) == set()


SETUP = """import importlib.util, sys
from pathlib import Path
sys.path[:0] = [%r, %r]
import test_recovery_record as steps
from nodelang import host_addin_retarget as inventory
tmp, root, build, attempt = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4]
lock = steps._hold(inventory, root, attempt)
digest = steps.hashlib.sha256((tmp / 'payload' / build / 'source-manifest.tsv').read_bytes()).hexdigest()
steps._prepare(inventory, root, tmp / 'payload' / build / 'source-manifest.tsv', digest, attempt)
(root / 'app/__init__.py').write_bytes(b'half')
print('copying', flush=True)
if sys.stdin.readline().strip() != 'go on':
    raise SystemExit(9)
steps._copy(root, inventory, build)
inventory.prune(root, digest)
steps._identity(root, build)
steps._finish(inventory, root, attempt)
""" % (str(PRODUCT / '01.APP'), str(Path(__file__).parent))


def _real_setup(inventory, tmp_path, root, build, attempt):
    """Another process that works like Setup and has replaced one file."""
    _copy(tmp_path / 'payload' / build, inventory, build)
    child = subprocess.Popen([sys.executable, '-B', '-c', SETUP, str(tmp_path), str(root), build, attempt],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
    seen = []
    for line in child.stdout:
        seen.append(line)
        if line.strip() == 'copying':
            return child
    raise AssertionError(seen)


def test_a_start_while_setup_copies_changes_nothing_and_says_so(owners, tmp_path, installed, start):
    child = _real_setup(owners[1], tmp_path, installed, NEW, 'by-hand')
    try:
        assert 'being installed' in start(installed)
        assert (installed / 'app/__init__.py').read_bytes() == b'half'
    finally:
        child.communicate('go on')
    assert child.returncode == 0
    assert start(installed) == 'opened'
    assert _whole(installed, NEW) == set()


def test_a_setup_that_was_killed_while_copying_is_put_back(owners, tmp_path, installed, start):
    child = _real_setup(owners[1], tmp_path, installed, NEW, 'by-hand')
    child.kill()
    child.communicate()
    assert start(installed) == 'opened'
    assert _whole(installed, OLD) == set()


def test_setup_finishes_alone_when_its_updater_dies(owners, tmp_path, installed, start):
    updater, inventory = owners
    children = []
    state = _updater_dies(owners, tmp_path, installed,
                          lambda attempt: children.append(_real_setup(inventory, tmp_path, installed, NEW, attempt)))
    try:
        assert 'being installed' in start(installed)
        again = _update(updater, state, installed, lambda *_a, **_o: pytest.fail('a second Setup beside the first'))
        assert not again['applied']
    finally:
        children[0].communicate('go on')
    assert children[0].returncode == 0
    assert start(installed) == 'opened'
    assert _whole(installed, NEW) == set()
    assert updater.begin_update_boot(state, installed)['status'] == 'awaiting_boot'


def test_a_setup_by_hand_waits_for_the_updater(owners, tmp_path, installed):
    updater, inventory = owners

    def setup(argv, **_options):
        _setup(inventory, tmp_path, installed, NEW, attempt=_attempt(argv))
        with pytest.raises(inventory.InstallBusy):
            _setup(inventory, tmp_path, installed, LATER)
        return SimpleNamespace(returncode=0)
    assert _update(updater, _staged(updater, tmp_path / 'state'), installed, setup)['applied']
    assert _whole(installed, NEW) == set()


def test_the_updater_never_undoes_a_later_setup(owners, tmp_path, installed):
    """Even one that knows no lock."""
    updater, inventory = owners

    def setup(argv, **_options):
        _setup(inventory, tmp_path, installed, NEW, attempt=_attempt(argv))
        _setup(inventory, tmp_path, installed, LATER, locked=False)
        return SimpleNamespace(returncode=0)
    result = _update(updater, _staged(updater, tmp_path / 'state'), installed, setup)
    assert not result.get('rolled_back')
    assert _whole(installed, LATER) == set()


def _version(tmp_path, commit, name):
    path = tmp_path / ('%s_%s.py' % (name, commit))
    path.write_bytes(subprocess.check_output(
        ['git', 'show', commit + ':11.ARCHHUB-APP/01.APP/nodelang/' + name + '.py'], cwd=PRODUCT))
    spec = importlib.util.spec_from_file_location('nodelang.%s_%s' % (name, commit), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_next_start_never_uses_an_older_reader(owners, tmp_path, installed, start):
    _, inventory = owners
    _version(tmp_path, 'f5dec622c', 'host_addin_retarget').begin_install_transaction(installed, {}, external=True)
    _setup(inventory, tmp_path, installed, NEW)
    assert start(installed) == 'opened'
    assert _whole(installed, NEW) == set()


def test_setup_replaces_the_reader_of_a_record_it_goes_on_with(owners, tmp_path, installed):
    _, inventory = owners
    inventory.begin_install_transaction(installed, {})
    reader = installed / '.setup-recovery/recover.py'
    reader.write_text('# an older reader')
    _setup(inventory, tmp_path, installed, NEW, 'copied')
    assert reader.read_bytes() == Path(inventory.__file__).read_bytes()


def test_the_published_updater_accepts_this_setup_and_never_restores(owners, tmp_path, installed, start):
    """The first update to this version is started by 0b5c1c3's updater: it holds no lock and opens no record."""
    updater, inventory = owners
    published = _version(tmp_path, '0b5c1c3', 'quiet_update')
    state = _staged(updater, tmp_path / 'state')

    def setup(argv, **_options):
        _setup(inventory, tmp_path, installed, NEW, attempt=_attempt(argv))
        return SimpleNamespace(returncode=0)
    result = published.apply_staged(state, installed, runner=setup, stop_runtime=None, drain=lambda *_a: '')
    assert result['applied'], result
    assert _whole(installed, NEW) == set() and not (installed / '.setup-recovery').exists()
    assert start(installed) == 'opened'
    assert updater.begin_update_boot(state, installed)['status'] == 'awaiting_boot'
    assert updater.confirm_when_free(state, installed, attempts=1)['confirmed']
    assert _whole(installed, NEW) == set()


def _altered(record, change):
    files = record['files']
    if change == 'no files':
        files.clear()
    elif change == 'a file less':
        del files['app/__init__.py']
    elif change == 'deleted instead':
        files['app/__init__.py'] = None
    elif change == 'other bytes':
        files['app/__init__.py'] = '0' * 64
    elif change == 'one more to delete':
        files['nodelang/own.txt'] = None
    elif change == 'other owner':
        record['attempt'] = 'somebody'
    elif change == 'other starting state':
        record['whole'] = not record.get('whole')
    return record


CHANGES = ['no files', 'a file less', 'deleted instead', 'other bytes', 'one more to delete', 'other owner', 'other starting state']


@pytest.mark.parametrize('app', ['whole', 'half'])
@pytest.mark.parametrize('change, sealed', [*((change, False) for change in CHANGES), *((change, True) for change in CHANGES[:4])])
def test_an_altered_record_changes_no_file(owners, tmp_path, installed, start, change, app, sealed):
    """sealed: the digest was renewed too, so only the comparison with the package is left."""
    _, inventory = owners
    (installed / 'nodelang/own.txt').write_bytes(b'his own')
    if app == 'half':
        _setup(inventory, tmp_path, installed, NEW, 'copied')
    else:
        inventory.begin_install_transaction(installed, {})
    record = installed / '.setup-recovery/transaction.json'
    altered = _altered(json.loads(record.read_text()), change)
    if sealed:
        inventory._write_record(record.parent, altered)
    else:
        record.write_text(json.dumps(altered))
    before = {path: path.read_bytes() for path in installed.rglob('*') if path.is_file() and path.name != inventory.LOCK}
    answer = start(installed)
    if app == 'whole':
        assert answer == 'opened'
        assert _whole(installed, OLD) == {'nodelang/own.txt'}
    else:
        assert 'run ArchHub Setup again' in answer
        assert {path: path.read_bytes() for path in installed.rglob('*') if path.is_file() and path.name != inventory.LOCK} == before


@pytest.mark.parametrize('first', ['record', 'gone', 'published'])
def test_half_an_app_is_never_reported_as_restored(owners, tmp_path, installed, first, start):
    _, inventory = owners
    if first == 'published':  # an older Setup stopped while copying and left no record
        _copy(installed, inventory, LATER)
        (installed / 'nodelang/README.md').write_bytes(b'half')
    else:
        _setup(inventory, tmp_path, installed, NEW, 'copied')
        (installed / 'nodelang/README.md').write_bytes(b'half')
        LOSSES[first](installed / '.setup-recovery')
        assert 'Setup' in start(installed)
    _setup(inventory, tmp_path, installed, NEW, 'copied')
    for _ in range(2):
        assert 'run ArchHub Setup again' in start(installed)
    _setup(inventory, tmp_path, installed, NEW)
    assert start(installed) == 'opened'
    _whole(installed, NEW)


READERS = {'gone': Path.unlink, 'empty': lambda path: path.write_bytes(b''), 'zeros': lambda path: path.write_bytes(b'\0' * 900),
           'cut': lambda path: path.write_bytes(path.read_bytes()[:9000])}


@pytest.mark.parametrize('damage', READERS)
def test_a_whole_app_opens_without_the_copied_reader(owners, installed, start, damage):
    _, inventory = owners
    inventory.begin_install_transaction(installed, {})
    READERS[damage](installed / '.setup-recovery/recover.py')
    shutil.copyfile(inventory.__file__, installed / 'nodelang/host_addin_retarget.py')
    assert start(installed) == 'opened'
    assert _whole(installed, OLD) == {'nodelang/host_addin_retarget.py'}
    assert not (installed / '.setup-recovery').exists()


def test_a_start_waits_for_another_start(owners, tmp_path, installed, start):
    _, inventory = owners
    _setup(inventory, tmp_path, installed, NEW, 'copied')
    first = inventory.InstallLock(installed)
    first.take(inventory.UPDATER_BYTE, inventory.SETUP_BYTE)

    def ends():
        inventory.restore_install_transaction(installed)
        inventory.finish_install_transaction(installed)
        first.close()
    other = threading.Timer(1.5, ends)
    other.start()
    try:
        assert start(installed) == 'opened'
    finally:
        other.join()
    assert _whole(installed, OLD) == set()


@pytest.mark.parametrize('app', ['whole', 'half'])
def test_a_lock_file_windows_refuses_is_not_called_an_update(owners, tmp_path, installed, start, app):
    _, inventory = owners
    if app == 'half':
        _setup(inventory, tmp_path, installed, NEW, 'copied')
    (installed / inventory.LOCK).chmod(0o444)
    answer = start(installed)
    (installed / inventory.LOCK).chmod(0o666)
    assert answer == 'opened' if app == 'whole' else 'cannot use' in answer and 'being installed' not in answer


def test_a_held_lock_does_not_touch_the_running_app(owners, tmp_path, installed):
    updater, inventory = owners
    state = _staged(updater, tmp_path / 'state')
    with inventory.InstallLock(installed) as lock:
        lock.take(inventory.UPDATER_BYTE, inventory.SETUP_BYTE)
        assert updater._installed_inventory_matches(installed)
        assert updater.installed_build_id(installed) == OLD
        assert updater.begin_update_boot(state, installed)['status'] == 'staged'
        assert updater.staged_update(state, installed)['status'] == 'staged'
        refused = _update(updater, state, installed, lambda *_a, **_o: pytest.fail('Setup beside another one'))
        assert not refused['applied']
    assert updater.staged_update(state, installed)['status'] == 'staged'  # it stays ready for later


STOP = {'at': None, 'seen': 0, 'last': None, 'root': '', 'armed': False}


def _changes_a_file(event, args):
    if event == 'open':
        mode, flags = args[1], args[2]
        return any(letter in mode for letter in 'wax') if mode else bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT))
    return event in ('os.rename', 'os.remove', 'os.rmdir', 'os.mkdir', 'os.utime', 'archhub.half')


def _stop_hook(event, args):
    if STOP['at'] is None or not args or not str(args[0]).startswith(STOP['root']) or not _changes_a_file(event, args):
        return
    if (event, args) != STOP['last']:  # a swap tried again: Windows refused the first try, so nothing changed since
        STOP['seen'] += 1
    STOP['last'] = (event, args)
    if STOP['seen'] > STOP['at']:  # from here on nothing changes any more, not even in a finally clause
        raise _MachineStopped


@pytest.fixture
def stops(monkeypatch):
    if not STOP['armed']:
        sys.addaudithook(_stop_hook)  # cannot be removed; it does nothing while 'at' is None
        STOP['armed'] = True

    def run(root, work, after):
        """Stop the machine before the first change of a file, before the second, and so on until work ends."""
        saved = root.with_name('saved')
        shutil.copytree(root, saved)
        at, ended = -1, False
        while not ended:
            at += 1
            shutil.rmtree(root)
            shutil.copytree(saved, root)
            STOP.update(at=at, seen=0, last=None, root=str(root))
            try:
                work()
                ended = True
            except _MachineStopped:
                ended = False
            finally:
                STOP['at'] = None
            after(at)
        return at
    yield run
    STOP['at'] = None


def _is_one_version(root, start, at):
    assert start(root) == 'opened', at
    build = (root / 'BUILD_ID').read_text()
    left = {name for name in _whole(root, build) if not name.startswith('.setup-recovery/') and '/tmp' not in '/' + name}
    assert left == set(), (at, build)
    return build


def test_a_setup_that_stops_anywhere_leaves_one_whole_version(owners, tmp_path, installed, start, stops):
    _, inventory = owners
    _copy(tmp_path / 'payload' / NEW, inventory, NEW)
    seen = []
    count = stops(installed, lambda: _setup(inventory, tmp_path, installed, NEW),
                  lambda at: seen.append(_is_one_version(installed, start, at)))
    assert count > 30
    assert seen == sorted(seen) and set(seen) == {OLD, NEW}  # once finished, never back


def test_an_update_that_stops_anywhere_leaves_one_whole_version(owners, tmp_path, installed, start, stops):
    updater, inventory = owners
    _copy(tmp_path / 'payload' / NEW, inventory, NEW)
    state, seen = _staged(updater, tmp_path / 'state'), []
    marker = (state / 'updates/staged.json').read_bytes()

    def setup(argv, **_options):
        _setup(inventory, tmp_path, installed, NEW, attempt=_attempt(argv))
        return SimpleNamespace(returncode=0)

    def work():
        result = _update(updater, state, installed, setup)
        assert result['applied'], result

    def after(at):
        seen.append(_is_one_version(installed, start, at))
        assert updater.begin_update_boot(state, installed)['status'] != 'applying', at
        (state / 'updates/staged.json').write_bytes(marker)
    assert stops(installed, work, after) > 30
    assert seen == sorted(seen) and set(seen) == {OLD, NEW}


def test_a_recovery_that_stops_anywhere_is_completed(owners, tmp_path, installed, start, stops):
    _, inventory = owners
    _setup(inventory, tmp_path, installed, NEW, 'copied')
    seen = []
    assert stops(installed, lambda: inventory.recover_at_start(installed),
                 lambda at: seen.append(_is_one_version(installed, start, at))) > 10
    assert set(seen) == {OLD}


def test_an_app_that_opened_before_a_stopped_setup_opens_after_it(owners, tmp_path, installed, start):
    """An older Setup copied every file and stopped before its receipt: that app opens, so a start puts it back."""
    _, inventory = owners
    _copy(installed, inventory, NEW)
    before = {path: path.read_bytes() for path in installed.rglob('*') if path.is_file()}
    assert start(installed) == 'opened'
    _setup(inventory, tmp_path, installed, LATER, 'copied')
    assert start(installed) == 'opened'
    assert {path: path.read_bytes() for path in before} == before
    assert not (installed / ('nodelang/only_%s.py' % LATER[-7:])).exists()


RECOVERY_FILES = ('recover.tmp', 'recover.py', 'previous.zip', 'transaction.tmp', 'transaction.json')


def _files(folder):
    """Every file of the app but its lock; the recovery folder may be a link, so it is not entered."""
    found = {}
    for place, folders, names in os.walk(folder):
        folders[:] = [name for name in folders if name != '.setup-recovery']
        found.update({str(Path(place, name)): Path(place, name).read_bytes() for name in names if name != '.setup-recovery.lock'})
    return found


def _outside(tmp_path):
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'own.txt').write_bytes(b'his own')
    return outside


def _refused_by(way, owners, tmp_path, installed):
    """Setup by hand, or the updater: what it says when it refuses, and that Setup never copied a file."""
    updater, inventory = owners
    if way == 'setup':
        with pytest.raises(ValueError) as refused:
            _setup(inventory, tmp_path, installed, NEW)
        return str(refused.value)
    result = _update(updater, _staged(updater, tmp_path / 'state'), installed, lambda *_a, **_o: pytest.fail('Setup ran'))
    assert not result['applied']
    return result['reason']


@pytest.mark.parametrize('way', ['setup', 'update'])
@pytest.mark.parametrize('there', [(), RECOVERY_FILES[:4], RECOVERY_FILES])
def test_a_recovery_folder_that_leads_elsewhere_is_refused(owners, tmp_path, installed, way, there):
    outside = _outside(tmp_path)
    for name in there:
        (outside / name).write_bytes(b'not ours')
    _winapi.CreateJunction(str(outside), str(installed / '.setup-recovery'))
    app, other = _files(installed), _files(outside)
    assert 'is a link to another place' in _refused_by(way, owners, tmp_path, installed)
    assert (_files(installed), _files(outside)) == (app, other)
    assert (installed / '.setup-recovery').is_junction()


def _link(kind, outside, link):
    """outside: a file, or for a junction the folder it is in."""
    if kind == 'junction':
        _winapi.CreateJunction(str(outside.parent), str(link))
        return
    try:
        os.symlink(outside, link)
    except OSError as exc:
        pytest.skip('Windows allows no file links here: %s' % exc)


@pytest.mark.parametrize('way', ['setup', 'update'])
@pytest.mark.parametrize('kind', ['junction', 'file', 'missing file'])
@pytest.mark.parametrize('name', RECOVERY_FILES)
def test_a_recovery_file_that_leads_elsewhere_is_refused(owners, tmp_path, installed, way, kind, name):
    outside = _outside(tmp_path)
    target = outside / 'target.bin'
    if kind != 'missing file':
        target.write_bytes(b'not ours')
    (installed / '.setup-recovery').mkdir()
    _link(kind, target, installed / '.setup-recovery' / name)
    app, other = _files(installed), _files(outside)
    assert 'is a link to another place' in _refused_by(way, owners, tmp_path, installed)
    assert (_files(installed), _files(outside)) == (app, other)
    assert os.listdir(installed / '.setup-recovery') == [name]


@pytest.mark.parametrize('name', RECOVERY_FILES[:4])
def test_a_recovery_file_that_shares_its_bytes_with_another_file_is_replaced_not_overwritten(owners, tmp_path, installed, name):
    _, inventory = owners
    target = _outside(tmp_path) / 'target.bin'
    target.write_bytes(b'not ours')
    (installed / '.setup-recovery').mkdir()
    os.link(target, installed / '.setup-recovery' / name)
    _setup(inventory, tmp_path, installed, NEW, 'copied')
    inventory.recover_at_start(installed)
    assert target.read_bytes() == b'not ours'
    assert _whole(installed, OLD) == set()


def _shared(tmp_path, path):
    """A second name outside the app for the bytes of this file."""
    other = _outside(tmp_path) / 'shared.bin'
    os.link(path, other)
    return other


@pytest.mark.parametrize('stopped', [False, True])
def test_a_lock_file_that_shares_its_bytes_is_replaced_not_written(owners, tmp_path, installed, start, stopped):
    _, inventory = owners
    if stopped:
        _setup(inventory, tmp_path, installed, NEW, 'copied')
    else:  # without a record the installed reader takes the lock
        shutil.copyfile(inventory.__file__, installed / 'nodelang/host_addin_retarget.py')
    (installed / inventory.LOCK).write_bytes(b'')
    other = _shared(tmp_path, installed / inventory.LOCK)
    assert start(installed) == 'opened'
    assert other.read_bytes() == b''
    assert (installed / inventory.LOCK).stat().st_nlink == 1
    _whole(installed, OLD)
    with inventory.InstallLock(installed) as first, inventory.InstallLock(installed) as second:
        first.take(0, 1)
        with pytest.raises(inventory.InstallBusy):
            second.take(0)


def test_a_lock_file_in_use_is_never_replaced(owners, tmp_path, installed, start):
    _, inventory = owners
    shutil.copyfile(inventory.__file__, installed / 'nodelang/host_addin_retarget.py')
    with inventory.InstallLock(installed) as running:
        running.take(0)
        other = _shared(tmp_path, installed / inventory.LOCK)
        with pytest.raises(inventory.InstallBusy):
            inventory.InstallLock(installed)
        assert 'being installed' in start(installed)
        assert os.path.samefile(other, installed / inventory.LOCK)


@pytest.mark.parametrize('name', ['recover.py', 'previous.zip', 'transaction.json'])
def test_a_recovery_file_that_shares_its_bytes_is_read_from_a_copy_of_our_own(
        owners, tmp_path, installed, monkeypatch, name):
    _, inventory = owners
    _setup(inventory, tmp_path, installed, NEW, 'copied')
    other = _shared(tmp_path, installed / '.setup-recovery' / name)
    before, read, counts = other.read_bytes(), inventory._read_record, []

    def reading(recovery):
        counts.append({path.name: path.stat().st_nlink for path in recovery.iterdir()})
        return read(recovery)
    monkeypatch.setattr(inventory, '_read_record', reading)
    assert inventory.recover_at_start(installed)
    assert counts and all(set(seen.values()) == {1} for seen in counts)
    assert other.read_bytes() == before
    _whole(installed, OLD)


@pytest.mark.parametrize('stands_in', [True, False])
def test_a_start_does_not_run_a_reader_that_shares_its_bytes(owners, tmp_path, installed, start, stands_in):
    _, inventory = owners
    _setup(inventory, tmp_path, installed, NEW, 'copied')
    if stands_in:
        shutil.copyfile(inventory.__file__, installed / 'nodelang/host_addin_retarget.py')
    ran = tmp_path / 'ran'
    reader = installed / '.setup-recovery/recover.py'
    reader.write_text('import pathlib; pathlib.Path(%r).touch()' % str(ran))
    _shared(tmp_path, reader)
    said = start(installed)
    assert not ran.exists()
    if stands_in:
        assert said == 'opened'
        _whole(installed, OLD)
    else:
        assert 'previous version is not back yet' in said and 'None' not in said


def _moved_outside(inventory, tmp_path, installed):
    """A real record of a stopped Setup, reached through a junction, beside a reader that is not ours."""
    _setup(inventory, tmp_path, installed, NEW, 'copied')
    outside = _outside(tmp_path)
    for path in (installed / '.setup-recovery').iterdir():
        shutil.move(path, outside / path.name)
    (outside / 'recover.py').write_text("import pathlib; pathlib.Path(__file__).with_name('ran').touch()")
    (installed / '.setup-recovery').rmdir()
    _winapi.CreateJunction(str(outside), str(installed / '.setup-recovery'))
    return outside


def test_a_start_neither_runs_nor_reads_nor_removes_a_recovery_elsewhere(owners, tmp_path, installed, start):
    _, inventory = owners
    outside = _moved_outside(inventory, tmp_path, installed)
    shutil.copyfile(inventory.__file__, installed / 'nodelang/host_addin_retarget.py')
    app, other = _files(installed), _files(outside)
    assert 'is a link to another place' in start(installed)
    for act in (inventory.recover_at_start, inventory.finish_install_transaction, inventory.restore_install_transaction,
                inventory.retain_updater_for_rollback, lambda root: inventory.finish_setup(root, 'by-hand')):
        with pytest.raises(ValueError, match='is a link to another place'):
            act(installed)
    assert (_files(installed), _files(outside)) == (app, other)


@pytest.mark.parametrize('kind', ['file', 'missing file'])
def test_a_lock_file_that_leads_elsewhere_is_not_used(owners, tmp_path, installed, start, kind):
    _, inventory = owners
    target = _outside(tmp_path) / 'target.bin'
    if kind == 'file':
        target.write_bytes(b'')
    (installed / inventory.LOCK).unlink()
    _link(kind, target, installed / inventory.LOCK)
    app, other = _files(installed), _files(target.parent)
    with pytest.raises(inventory.LockRefused, match='is a link to another place'):
        inventory.InstallLock(installed)
    assert start(installed) == 'opened'
    assert (_files(installed), _files(target.parent)) == (app, other)


@pytest.mark.parametrize('where', ['folder', 'file'])
def test_a_drain_request_is_not_written_elsewhere(owners, tmp_path, installed, where):
    updater, _ = owners
    outside = _outside(tmp_path)
    folder = updater._runtime_connectors(installed)
    if where == 'folder':
        folder.parent.mkdir(parents=True)
        _winapi.CreateJunction(str(outside), str(folder))
    else:
        folder.mkdir(parents=True)
        _link('file', outside / 'own.txt', folder / (updater.DRAIN_REQUEST + '.tmp'))
    with pytest.raises(ValueError, match='links'):
        updater.drain_connectors(installed, 'attempt', acknowledgements=lambda *_a: [])
    assert _files(outside) == {str(outside / 'own.txt'): b'his own'}


@pytest.mark.parametrize('drained', ['', 'waited 1 s', None])
def test_setup_is_always_told_the_attempt_in_the_record(owners, tmp_path, installed, drained):
    updater, _ = owners
    seen = []

    def setup(argv, **_options):
        record = json.loads((installed / '.setup-recovery/transaction.json').read_text())
        seen.append(([part for part in argv if part.startswith('/ARCHHUBDRAIN')], record['attempt']))
        return SimpleNamespace(returncode=1)
    updater.apply_staged(_staged(updater, tmp_path / 'state'), installed, runner=setup, stop_runtime=None,
                         drain=lambda *_a: drained)
    [(told, recorded)] = seen
    assert recorded and told == ['/ARCHHUBDRAIN=' + recorded]


def test_without_a_drain_no_setup_starts(owners, tmp_path, installed):
    updater, _ = owners
    result = updater.apply_staged(_staged(updater, tmp_path / 'state'), installed, stop_runtime=None, drain=None,
                                  runner=lambda *_a, **_o: pytest.fail('Setup ran without the attempt of its record'))
    assert not result['applied']
    assert not (installed / '.setup-recovery').exists()


def _refused_twice(monkeypatch, name):
    """Windows refuses a swap while a virus scanner reads the file that was just written; it does so twice per target."""
    swap, refused = os.replace, {}

    def replace(source, target):
        if Path(target).name == name and refused.setdefault(str(target), 0) < 2:
            refused[str(target)] += 1
            raise PermissionError(13, 'Access is denied', str(source), 5, str(target))
        swap(source, target)
    monkeypatch.setattr(os, 'replace', replace)
    return refused


def test_a_file_that_a_scanner_reads_does_not_stop_a_recovery(owners, tmp_path, installed, start):
    _, inventory = owners
    _setup(inventory, tmp_path, installed, NEW, 'copied')
    scanned = (installed / 'nodelang/README.md').open('rb')  # Python opens without FILE_SHARE_DELETE
    threading.Timer(1, scanned.close).start()
    assert start(installed) == 'opened'
    _whole(installed, OLD)


def test_a_file_that_stays_held_stops_a_recovery_which_a_later_start_completes(owners, tmp_path, installed, start):
    _, inventory = owners
    _setup(inventory, tmp_path, installed, NEW, 'copied')
    with (installed / 'nodelang/README.md').open('rb'):
        assert 'previous version is not back yet' in start(installed)
    assert start(installed) == 'opened'
    _whole(installed, OLD)


@pytest.mark.parametrize('name', ['recover.py', 'transaction.json', 'installed-source-state.json', 'staged.json'])
def test_a_scanner_does_not_undo_an_update(owners, tmp_path, installed, monkeypatch, name):
    updater, inventory = owners
    state = _staged(updater, tmp_path / 'state')
    refused = _refused_twice(monkeypatch, name)

    def setup(argv, **_options):
        _setup(inventory, tmp_path, installed, NEW, attempt=_attempt(argv))
        return SimpleNamespace(returncode=0)
    result = _update(updater, state, installed, setup)
    assert result['applied'], result
    assert refused
    _whole(installed, NEW)


@pytest.fixture
def script(tmp_path, installed):
    """The real ArchHub.vbs under Windows' own script host, in a made-up folder. Its message goes to a file."""
    source = (INSTALLER / 'ArchHub.vbs').read_text(encoding='utf-8')
    box = 'MsgBox text, vbExclamation, "ArchHub"'
    assert source.count(box) == 1
    (installed / 'ArchHub.vbs').write_text(source.replace(box, 'fso.CreateTextFile(here & "\\said.txt", True).Write text'))
    (installed / 'colleague_setup.py').write_text("open('opened.txt', 'w').close()\n")  # the first step of a normal start
    (tmp_path / 'Python').mkdir()
    _winapi.CreateJunction(sys.base_prefix, str(tmp_path / 'Python/pythoncore-3.14'))

    def run(held=(), seconds=None):
        from nodelang import host_addin_retarget as inventory
        lock = inventory.InstallLock(installed) if held else None
        if held:
            lock.take(*held)
        free = threading.Timer(seconds or 0, lock.close) if seconds else None
        if free:
            free.start()
        try:
            code = subprocess.run(
                [os.path.join(os.environ['SystemRoot'], 'System32', 'wscript.exe'), str(installed / 'ArchHub.vbs')],
                env={**os.environ, 'ARCHHUB_TEST_STATE_DIR': str(tmp_path / 'state')}, cwd=installed, timeout=90).returncode
        finally:
            if free:
                free.join()
            elif lock:
                lock.close()
        said = (installed / 'said.txt').read_text() if (installed / 'said.txt').exists() else ''
        opened = (installed / 'opened.txt').exists()
        for name in ('said.txt', 'opened.txt'):
            (installed / name).unlink(missing_ok=True)
        assert opened != bool(said)
        return 'opened' if opened else (code, said)
    yield run
    (tmp_path / 'Python/pythoncore-3.14').rmdir()  # the link only


@pytest.mark.parametrize('byte', [0, 1])
def test_the_script_sees_a_running_installation(installed, script, byte):
    code, said = script(held=[byte])
    assert code == 3 and 'being installed' in said


def test_the_script_waits_a_few_seconds_for_another_start(installed, script):
    assert script(held=[0, 1], seconds=2) == 'opened'


@pytest.mark.parametrize('damage', [None, *READERS])
def test_the_script_puts_the_previous_version_back_and_opens_it(owners, tmp_path, installed, script, damage):
    _, inventory = owners
    kept = {name: (installed / name).read_bytes() for name in ('ArchHub.vbs', 'colleague_setup.py')}
    assert script() == 'opened'
    if damage:  # the app is whole, only the copy beside the record is not
        shutil.copyfile(inventory.__file__, installed / 'nodelang/host_addin_retarget.py')
        inventory.begin_install_transaction(installed, {})
        READERS[damage](installed / '.setup-recovery/recover.py')
    else:
        _setup(inventory, tmp_path, installed, NEW, 'copied')
    assert script() == 'opened'
    assert _whole(installed, OLD) == {*kept, *(['nodelang/host_addin_retarget.py'] if damage else [])}


def test_the_script_tells_a_refused_lock_from_a_running_installation(owners, tmp_path, installed, script):
    _, inventory = owners
    _setup(inventory, tmp_path, installed, OLD)
    (installed / inventory.LOCK).chmod(0o444)
    try:
        assert script() == 'opened'
        (installed / inventory.LOCK).chmod(0o666)
        _setup(inventory, tmp_path, installed, NEW, 'copied')
        (installed / inventory.LOCK).chmod(0o444)
        code, said = script()
    finally:
        (installed / inventory.LOCK).chmod(0o666)
    assert code == 5 and 'being installed' not in said and 'does not let ArchHub' in said


def test_the_script_refuses_half_an_app(owners, tmp_path, installed, script):
    _setup(owners[1], tmp_path, installed, NEW, 'copied')
    LOSSES['gone'](installed / '.setup-recovery')
    code, said = script()
    assert code == 4 and 'run ArchHub Setup again' in said


def test_the_script_does_not_run_a_reader_elsewhere(owners, tmp_path, installed, script):
    _, inventory = owners
    outside = _moved_outside(inventory, tmp_path, installed)
    shutil.copyfile(inventory.__file__, installed / 'nodelang/host_addin_retarget.py')
    app, other = _files(installed), _files(outside)
    code, said = script()
    assert code == 4 and 'cannot open' in said
    assert (_files(installed), _files(outside)) == (app, other)


def test_the_script_does_not_look_at_a_lock_elsewhere(owners, tmp_path, installed, script):
    _, inventory = owners
    outside = _outside(tmp_path)
    (installed / inventory.LOCK).unlink()
    _link('file', outside / inventory.LOCK, installed / inventory.LOCK)
    with inventory.InstallLock(outside) as other:  # looked at through the link it says that an update is running
        other.take(0, 1)
        assert script() == 'opened'
