"""The recovery record of an installation: who opens it, who closes it, and what damage it survives."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
from types import SimpleNamespace
import pytest

PRODUCT = Path(__file__).resolve().parents[3]
SECOND = 1_000_000_000
MADE = 1_797_000_000 * SECOND
SHARED = ('nodelang/__init__.py', 'nodelang/README.md', 'app/__init__.py', 'LICENSE.md')
OLD, NEW = '20261207-0900-aaaaaaa', '20261220-0900-bbbbbbb'
BUILT = {OLD: '2026-12-07T05:00:00Z', NEW: '2026-12-20T05:00:00Z'}


def _names(build):
    return (*SHARED, 'nodelang/only_%s.py' % build[-7:], 'bridges/revit/2025/%s/RevitMCP.dll' % build,
            'bridges/autocad/2025/%s/AcadMCP.dll' % build)


def _copy(root, inventory, build):
    """What Setup copies: the manifest first, every file with its own time."""
    rows = {}
    for name in _names(build):
        content = b'one licence' if name == 'LICENSE.md' else (name + build).encode()
        rows[name] = hashlib.sha256(content).hexdigest()
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(content)
        os.utime(root / name, ns=(MADE, MADE))
    raw = (inventory.HEADER + '\npath\tsha256\n' + ''.join(n + '\t' + rows[n] + '\n' for n in sorted(rows))).encode()
    (root / 'source-manifest.tsv').write_bytes(raw)
    return raw


def _identity(root, build):
    (root / 'BUILD_METADATA.json').write_text(json.dumps({'format': 1, 'build_id': build, 'built_at': BUILT[build]}))
    (root / 'BUILD_ID').write_text(build)


def _setup(inventory, tmp_path, root, build, stop=None):
    """ArchHub.iss in order: --prepare, copy, --prune, BUILD_ID, --finish-setup."""
    payload = tmp_path / 'payload' / build
    raw = _copy(payload, inventory, build)
    digest = hashlib.sha256(raw).hexdigest()
    assert inventory.main(['--prepare', str(root), str(payload / 'source-manifest.tsv'), digest]) == 0
    _copy(root, inventory, build)
    if stop != 'copied':
        inventory.prune(root, digest)
        _identity(root, build)
        assert inventory.main(['--finish-setup', str(root)]) == 0


def _start(inventory, root):
    """What launcher.py and ArchHub.vbs do when they find a record."""
    if (root / '.setup-recovery/transaction.json').exists():
        assert inventory.main(['--restore-transaction', str(root)]) == 0
        assert inventory.main(['--finish-transaction', str(root)]) == 0


def _whole(root, build):
    names = {path.relative_to(root).as_posix() for path in root.rglob('*') if path.is_file()}
    assert (root / 'BUILD_ID').read_text() == build
    assert all((root / n).read_bytes() == (n + build).encode() for n in _names(build) if n != 'LICENSE.md')
    return names - set(_names(build)) - {'BUILD_ID', 'BUILD_METADATA.json', 'source-manifest.tsv', 'installed-source-state.json'}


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
    return updater.apply_staged(state, root, runner=setup, stop_runtime=None, drain=None)


def test_the_updater_starts_the_next_setup_and_it_finishes(owners, tmp_path, installed):
    updater, inventory = owners
    assert (installed / 'LICENSE.md').exists() and (installed / 'bridges/autocad/2025' / OLD / 'AcadMCP.dll').exists()

    def setup(argv, **_options):
        _setup(inventory, tmp_path, installed, NEW)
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
            setup()
        raise _MachineStopped
    with pytest.raises(_MachineStopped):
        _update(updater, state, root, stopped)
    return state


@pytest.mark.parametrize('halfway', [False, True])
def test_a_setup_finished_by_hand_is_not_undone_by_a_dead_updater(owners, tmp_path, installed, halfway):
    updater, inventory = owners
    state = _updater_dies(owners, tmp_path, installed,
                          (lambda: _setup(inventory, tmp_path, installed, NEW, 'copied')) if halfway else None)
    _setup(inventory, tmp_path, installed, NEW)
    _start(inventory, installed)
    assert _whole(installed, NEW) == set()
    assert not (installed / '.setup-recovery').exists()
    assert updater.begin_update_boot(state, installed)['status'] == 'awaiting_boot'


def test_a_setup_after_a_failed_automatic_update_is_not_undone(owners, tmp_path, installed):
    updater, inventory = owners
    failed = _update(updater, _staged(updater, tmp_path / 'state'), installed, lambda *_a, **_o: SimpleNamespace(returncode=5))
    assert failed['status'] == 'failed'
    _setup(inventory, tmp_path, installed, NEW)
    _start(inventory, installed)
    assert _whole(installed, NEW) == set()


def test_the_updater_can_still_undo_a_finished_setup_it_does_not_accept(owners, tmp_path, installed, monkeypatch):
    updater, inventory = owners
    monkeypatch.setattr(updater, '_installed_matches_target', lambda *_a: False)

    def setup(argv, **_options):
        _setup(inventory, tmp_path, installed, NEW)
        return SimpleNamespace(returncode=0)
    result = _update(updater, _staged(updater, tmp_path / 'state'), installed, setup)
    assert result['rolled_back'] is True and not result['applied']
    _whole(installed, OLD)


def test_an_undo_that_stops_halfway_is_completed_by_the_next_start(owners, tmp_path, installed, monkeypatch):
    updater, inventory = owners
    monkeypatch.setattr(updater, '_installed_matches_target', lambda *_a: False)
    replace = os.replace

    def setup(argv, **_options):
        _setup(inventory, tmp_path, installed, NEW)

        def held(source, target):
            if Path(target).name == 'README.md':
                raise PermissionError('held by another program')
            replace(source, target)
        monkeypatch.setattr(os, 'replace', held)
        return SimpleNamespace(returncode=0)
    result = _update(updater, _staged(updater, tmp_path / 'state'), installed, setup)
    assert not result['applied'] and not result.get('rolled_back')
    monkeypatch.setattr(os, 'replace', replace)
    _start(inventory, installed)
    _whole(installed, OLD)


def test_a_setup_that_stops_after_a_finished_one_goes_back_to_the_finished_one(owners, tmp_path, installed):
    _, inventory = owners
    _updater_dies(owners, tmp_path, installed)
    _setup(inventory, tmp_path, installed, NEW)
    _setup(inventory, tmp_path, installed, OLD, 'copied')
    _start(inventory, installed)
    _whole(installed, NEW)


def test_the_app_opens_again_after_an_update_that_died(owners, tmp_path, installed):
    updater, inventory = owners
    state = _updater_dies(owners, tmp_path, installed, lambda: _setup(inventory, tmp_path, installed, NEW, 'copied'))
    _start(inventory, installed)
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
    assert calls == ['flush', 'flush', 'flush', 'transaction.json']
    calls.clear()
    inventory.begin_install_transaction(installed, {'nodelang/later.py': '0' * 64})
    assert calls == ['flush', 'transaction.json']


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
def test_a_whole_app_opens_although_nothing_can_be_restored(owners, tmp_path, installed, loss):
    _, inventory = owners
    inventory.begin_install_transaction(installed, {})
    LOSSES[loss](installed / '.setup-recovery')
    _start(inventory, installed)
    _whole(installed, OLD)
    assert not (installed / '.setup-recovery').exists()


@pytest.mark.parametrize('loss', LOSSES)
def test_half_an_app_says_what_to_do_and_the_next_setup_repairs_it(owners, tmp_path, installed, loss, monkeypatch):
    _, inventory = owners
    _setup(inventory, tmp_path, installed, NEW, 'copied')
    LOSSES[loss](installed / '.setup-recovery')
    launcher = installed / 'nodelang/launcher.py'
    shutil.copyfile(PRODUCT / '01.APP/nodelang/launcher.py', launcher)
    said = []
    monkeypatch.setattr(ctypes.windll.user32, 'MessageBoxW', lambda _owner, text, _title, _kind: said.append(text), raising=False)
    with pytest.raises(SystemExit) as stopped:
        runpy.run_path(str(launcher))
    assert stopped.value.code == 1
    assert len(said) == 1 and 'Setup' in said[0]
    assert (installed / '.setup-recovery/transaction.json').exists()  # nothing pretends it was restored
    launcher.unlink()
    _setup(inventory, tmp_path, installed, NEW)
    _start(inventory, installed)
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
        _setup(inventory, tmp_path, installed, NEW)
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


def test_a_short_name_in_the_manifest_never_removes_a_new_file(owners, tmp_path, installed):
    _, inventory = owners
    longer = installed / 'nodelang/a_file_with_a_long_name.py'
    longer.write_bytes(b'new')
    short = ctypes.create_unicode_buffer(500)
    ctypes.windll.kernel32.GetShortPathNameW(str(longer), short, 500)
    alias = Path(short.value).name.lower()
    if alias == longer.name:
        pytest.skip('this disk keeps no short names')
    digest = hashlib.sha256(b'new').hexdigest()

    def row(name):
        return ('nodelang/%s\t%s\n' % (name, digest)).encode()
    manifest = installed / 'source-manifest.tsv'
    before = manifest.read_bytes()
    manifest.write_bytes(before + row(alias))  # what a stopped Setup left
    payload = tmp_path / 'next.tsv'
    payload.write_bytes(before + row(longer.name))
    build = hashlib.sha256(payload.read_bytes()).hexdigest()
    inventory.prepare(installed, payload, build)
    manifest.write_bytes(payload.read_bytes())
    inventory.prune(installed, build)
    assert longer.read_bytes() == b'new'
