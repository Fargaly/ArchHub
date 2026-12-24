"""A published Setup, run by hand over this build: its own cleanup code reads the receipt this build wrote."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import pytest

PRODUCT = Path(__file__).resolve().parents[3]
INSTALLER = PRODUCT.parent / '15.RELEASES/installer/ArchHub.iss'
NEW_ONLY = 'nodelang/only_in_the_new_build.py'
SHARED = ('nodelang/start.py', 'app/secrets_store.py', 'LICENSE.md')


def _published(commit, folder):
    path = folder / ('setup_' + commit + '.py')
    path.write_bytes(subprocess.check_output(
        ['git', 'show', commit + ':11.ARCHHUB-APP/01.APP/nodelang/host_addin_retarget.py'], cwd=PRODUCT))
    spec = importlib.util.spec_from_file_location('published_setup_' + commit, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _copy(root, inventory, names, content, when=None):
    contents = {name: b'the same licence in every version' if name == 'LICENSE.md' else content for name in names}
    for name, raw in contents.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(raw)
        if when is not None:  # Setup keeps each file's own time
            os.utime(root / name, ns=(when, when))
    raw = (inventory.HEADER + '\npath\tsha256\n' + ''.join(
        name + '\t' + hashlib.sha256(contents[name]).hexdigest() + '\n' for name in sorted(names))).encode()
    (root / 'source-manifest.tsv').write_bytes(raw)
    return raw


def _run_by_hand(setup, tmp_path, root, names, content, when=None):
    raw = _copy(tmp_path / 'payload', setup, names, content)
    digest = hashlib.sha256(raw).hexdigest()
    setup.prepare(root, tmp_path / 'payload/source-manifest.tsv', digest)
    _copy(root, setup, names, content, when)
    setup.prune(root, digest)
    return raw


def _files(root):
    return {path.relative_to(root).as_posix() for path in root.rglob('*') if path.is_file()}


@pytest.fixture
def root(tmp_path, monkeypatch):
    for name in ('LOCALAPPDATA', 'APPDATA', 'ProgramData'):
        monkeypatch.setenv(name, str(tmp_path))
    return tmp_path / 'ArchHub'


@pytest.mark.parametrize('commit, left_behind', [('0b5c1c3', {'runtime/hooks/codex_hook_launcher.exe'}), ('b7d895b', set())])
def test_a_published_setup_finishes_over_this_build(tmp_path, owners, root, commit, left_behind):
    _, inventory = owners
    new = (*SHARED, NEW_ONLY, 'bridges/revit/2025/new/RevitMCP.dll', inventory.HOOK_LAUNCHER)
    raw = _copy(root, inventory, new, b'new build')
    inventory.save_receipt(root, raw, {}, {'bridges/revit/2025'})
    (root / 'BUILD_ID').write_text('new')
    (root / 'nodelang/my_notes.txt').write_text('his own file')

    setup = _published(commit, tmp_path)
    old = [*SHARED, 'bridges/revit/2025/old/RevitMCP.dll']
    if hasattr(setup, 'HOOK_LAUNCHER'):
        old.append(setup.HOOK_LAUNCHER)
    _run_by_hand(setup, tmp_path, root, old, b'old build')

    known = {*old, 'BUILD_ID', 'source-manifest.tsv', setup.RECEIPT, 'nodelang/my_notes.txt'}
    assert _files(root) - known == left_behind
    assert all((root / name).read_bytes() == b'old build' for name in old if name != 'LICENSE.md')
    assert (root / 'nodelang/my_notes.txt').read_text() == 'his own file'


def test_this_setup_finishes_over_a_going_back_that_stopped_halfway(tmp_path, owners, root):
    """0b5c1c3's Setup stopped in its cleanup over b7d895b: its files and manifest, the later version's receipt."""
    updater, inventory = owners
    second = 1_000_000_000
    built_old, built_later, installed = 1_796_644_000 * second, 1_797_900_000 * second, 1_798_020_000 * second
    dropped, fixed = 'nodelang/dropped_by_both.py', ('nodelang/launcher.py', 'nodelang/quiet_update.py')
    later = _published('b7d895b', tmp_path)
    raw = _copy(root, later, [*SHARED, *fixed, dropped, 'nodelang/path_identity.py', 'nodelang/dropped_later.py',
                              'bridges/revit/2025/later/RevitMCP.dll', later.HOOK_LAUNCHER], b'later build', built_later)
    later.save_receipt(root, raw, {}, set())
    receipt = json.loads((root / later.RECEIPT).read_text())
    (root / later.RECEIPT).write_text(json.dumps({**receipt, 'installed_at_ns': installed}))
    old_setup = _published('0b5c1c3', tmp_path)
    old = [*SHARED, *fixed, dropped, 'nodelang/dropped_changed.py', 'nodelang/dropped_old.py',
           'bridges/revit/2025/old/RevitMCP.dll']
    with pytest.raises(ValueError, match='PRUNE refused'):
        _run_by_hand(old_setup, tmp_path, root, old, b'old build', built_old)
    (root / 'BUILD_ID').write_text('old')
    for name in (*fixed, 'nodelang/dropped_changed.py'):
        (root / name).write_bytes(b'changed on this machine')
    retired = 'runtime/hooks/codex_hook_launcher.exe.old-1-2'
    user = {name: name.encode() for name in ('nodelang/my_notes.txt', 'settings/user.json', 'workshop/messages.sqlite3')}
    for name, content in {**user, retired: b'renamed', 'runtime/hooks/provenance.json': b'{}'}.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(content)

    new = [*SHARED, *fixed, 'nodelang/path_identity.py', 'bridges/revit/2025/new/RevitMCP.dll', inventory.HOOK_LAUNCHER]
    raw = _run_by_hand(inventory, tmp_path, root, new, b'new build')
    (root / 'BUILD_ID').write_text('new')
    inventory.finish_install_transaction(root)

    receipt = json.loads((root / inventory.RECEIPT).read_text())
    assert receipt['owned_manifest'].encode() == raw and receipt['pending_prune'] == {}
    assert 'copied_manifest' not in receipt
    assert updater._installed_inventory_matches(root)
    # Everything both earlier versions copied is gone, except the file somebody changed. User data stays as it was.
    assert _files(root) == {*new, *user, retired, 'nodelang/dropped_changed.py', 'runtime/hooks/provenance.json',
                            'BUILD_ID', 'source-manifest.tsv', inventory.RECEIPT}
    assert all((root / name).read_bytes() == content for name, content in user.items())
    updater._cleanup_retired_runtime_binaries(root)  # the first start of the app
    assert not (root / retired).exists() and (root / inventory.HOOK_LAUNCHER).exists()

    _run_by_hand(old_setup, tmp_path, root, old, b'old build', built_old)
    assert {inventory.HOOK_LAUNCHER, *user} <= _files(root)
    assert not {'nodelang/path_identity.py', 'bridges/revit/2025/new/RevitMCP.dll'} & _files(root)


def test_no_later_file_enters_the_manifest_that_the_published_setup_refuses(tmp_path, owners):
    """Every file the installer ships is offered to the manifest, so a new row outside 0b5c1c3's roots shows up here."""
    _, inventory = owners
    stage, root = tmp_path / 'stage', tmp_path / 'ArchHub'
    shipped = {inventory.LEGACY_IDENTITY_FILE, 'nodelang/data/baboom/persona.json', 'bridges/sources/max_mcp/max_mcp_startup.py'}
    for source, folder, name in re.findall(r'^Source: "([^"]+)"; DestDir: "{app}([^"]*)"(?:; DestName: "([^"]+)")?',
                                           INSTALLER.read_text(encoding='utf-8'), re.M):
        file = name or source.rsplit('\\', 1)[-1].replace('*', 'shipped')
        shipped.add((folder + '\\' + file).strip('\\').replace('\\', '/'))
    assert {inventory.HOOK_LAUNCHER, 'runtime/node.exe', 'ArchHub.vbs', 'packed/shipped'} <= shipped
    for name in shipped:
        (stage / name).parent.mkdir(parents=True, exist_ok=True)
        (stage / name).write_bytes(b'shipped')
    output = tmp_path / 'source-manifest.tsv'
    inventory.write_manifest(stage, stage, output)
    root.mkdir()
    inventory.save_receipt(root, output.read_bytes(), {}, set())
    receipt = json.loads((root / inventory.RECEIPT).read_text())
    accepted = _published('0b5c1c3', tmp_path).manifest_rows(receipt['manifest'].encode())
    # The launcher is the one known file that version leaves behind. Anything else here is a new effect on going back.
    assert inventory.manifest_rows(output.read_bytes()).keys() - accepted.keys() == {inventory.HOOK_LAUNCHER}
