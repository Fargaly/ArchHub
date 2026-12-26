"""archhub.body: the installed nodelang in one file gives the same files, folders and modules as the loose one."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.request import url2pathname

import pytest

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / '01.APP'
PACK = ROOT / '03.TOOLS' / 'packaging' / 'pack_body.py'

COMPARE = '''
import sys; from pathlib import Path
root, source = map(Path, sys.argv[1:3]); sys.path.insert(0, str(root))
from nodelang import body
import importlib, os
listed = lambda top: sorted(str(Path(at).relative_to(top) / name) for at, _, names in os.walk(top / 'nodelang')
                            for name in names if '__pycache__' not in at)
assert body.attach(root).files and listed(root) == listed(source)
for name in listed(source):
    mine, loose = root / name, source / name
    assert mine.is_file() and mine.read_bytes() == loose.read_bytes() and mine.stat().st_size == loose.stat().st_size, name
assert not (root / 'nodelang/not-here.py').exists()
module = importlib.import_module('nodelang.workspace_root')
assert type(module.__loader__).__name__ == 'BodyLoader' and Path(module.__file__) == root / 'nodelang/workspace_root.py'
importlib.import_module('nodelang.agent_runtime_defs.claude')
try:
    open(root / 'nodelang/workspace_root.py', 'w')
except PermissionError:
    pass
else:
    raise AssertionError('the body can be written through a path')
from nodelang.host_addin_retarget import on_disk
assert not on_disk((root / 'nodelang/workspace_root.py').exists)()
assert (root / 'nodelang/workspace_root.py').stat().st_mtime_ns == 1766620800 * 10 ** 9
print('same')
'''


def _run(*command):
    done = subprocess.run([sys.executable, '-E', '-s', '-B', *map(str, command)], capture_output=True, text=True, timeout=240)
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


def _pack(work, turn, check=True):
    (work / 'hosts').mkdir(exist_ok=True)
    _run(APP / 'nodelang/host_addin_retarget.py', '--manifest', work / 'source', work / 'hosts', work / (turn + '.tsv'))
    # The packer before the list came in runs too, so every other test here can be seen failing on its own fault.
    tracked = ['--tracked', work / 'tracked.txt'] if "'tracked'" in PACK.read_text(encoding='utf-8') else []
    done = subprocess.run([sys.executable, '-E', '-s', '-B', *map(str, (
        PACK, '--manifest', work / (turn + '.tsv'), '--source', work / 'source', *tracked, '--build', 'court',
        '--time', '1766620800', '--out', work / turn))], capture_output=True, text=True, timeout=240)
    assert not check or done.returncode == 0, done.stdout + done.stderr
    return done


@pytest.fixture(scope='module')
def packed(tmp_path_factory):
    """work/source: the tracked files and a small Studio output; work/one: its body; work/one/folder: that install."""
    work = tmp_path_factory.mktemp('body')
    listed = subprocess.run(['git', '-C', str(APP), 'ls-files', '-z', '--', 'nodelang', 'app', 'bridges'],
                            capture_output=True, text=True, encoding='utf-8', check=True).stdout
    names = [name for name in listed.split('\0') if name]
    for name in names:
        (work / 'source' / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(APP / name, work / 'source' / name)
    (work / 'tracked.txt').write_text('\n'.join(names) + '\n', encoding='utf-8')
    compiled = work / 'source/nodelang/studio/compiled'
    compiled.mkdir()
    scripts = ['tokens.js', 'ds-index.js', 'api.js', 'icons.js', 'ui.js', 'app.js']
    for name in scripts:
        (compiled / name).write_text('window.made = %r;\n' % name, encoding='utf-8')
    (compiled / 'manifest.json').write_text(json.dumps({'files': [{'output': name} for name in scripts], 'vendor': []}), encoding='utf-8')
    _pack(work, 'one')
    root = work / 'one/folder'
    shutil.copyfile(work / 'one/archhub.body', root / 'archhub.body')
    shutil.copyfile(work / 'one.tsv', root / 'source-manifest.tsv')
    return work


def _damaged(packed, target):
    """The same install with every block of its body spoiled; the body's own list of files stays whole."""
    shutil.copytree(packed / 'one/folder', target)
    data = bytearray((target / 'archhub.body').read_bytes())
    for place in range(24 + 64, int.from_bytes(data[8:16], 'little'), 64):  # the list starts there, after the blocks
        data[place] ^= 0xFF
    (target / 'archhub.body').write_bytes(data)
    return target


def test_body_install_is_the_same_as_the_loose_one(packed):
    tmp_path = packed
    _pack(packed, 'two')
    written = [(packed / turn / 'archhub.body').read_bytes() for turn in ('one', 'two')]
    assert written[0] == written[1], 'the same source must give the same body'
    root = tmp_path / 'one' / 'folder'
    assert _run('-c', COMPARE, root, packed / 'source').strip() == 'same'
    # Every file has one place, and the installed manifest names what lies on the disk.
    listed = {row['path']: row for row in json.loads((tmp_path / 'one/archhub.body.files.json').read_text())['files']}
    rows = dict(line.split('\t') for line in (tmp_path / 'one.tsv').read_text().splitlines()[2:])
    assert rows['archhub.body'] == hashlib.sha256(written[0]).hexdigest()
    for name, row in listed.items():
        if name.startswith('nodelang/'):
            assert (root / name).exists() == (row['in'] == 'folder'), name
            assert row['in'] == 'folder' or name not in rows, name


def test_the_approval_card_finds_its_files_on_the_disk(packed):
    page = _run('-c', """import sys; sys.path.insert(0, sys.argv[1])
from nodelang.baboom_native_companion import baboom_approval_html
sys.stdout.reconfigure(encoding='utf-8'); print(baboom_approval_html({'id': 'a'}, 'a'))""", packed / 'one/folder')
    links = re.findall(r'(?:src|href)="file:([^"]+)"', page)
    assert len(links) == 8
    assert [link for link in links if not Path(url2pathname(link)).is_file()] == []


def test_programs_started_by_their_path_are_on_the_disk(packed):
    # Asked of the disk: the test harness starts scripts through its own guard, so Python's message for a missing one differs.
    folder = packed / 'one/folder/nodelang'
    assert [name for name in ('pdftoppm.py', 'daily_work_worker.py') if not (folder / name).is_file()] == []
    done = subprocess.run([sys.executable, '-I', '-B', str(folder / 'pdftoppm.py'), '-v'], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr


def test_the_safety_hook_reads_its_list_beside_a_damaged_body(packed, tmp_path):
    root = _damaged(packed, tmp_path / 'damaged')
    count = ('import sys; sys.path.insert(0, sys.argv[1]); from nodelang import hook_decision; '
             'print(len(hook_decision._HOST_REVIT_READ_MEMBERS))')
    assert int(_run('-c', count, root)) > 0
    (root / 'nodelang/data/revit_read_members.txt').write_bytes(b'\xff\xfe\xff')
    assert int(_run('-c', count, root)) == 0, 'a damaged list must allow nothing'


def test_a_damaged_block_is_a_file_that_cannot_be_read(packed, tmp_path):
    assert _run('-c', """import sys; from pathlib import Path; root = Path(sys.argv[1]); sys.path.insert(0, str(root))
import nodelang
try:
    (root / 'nodelang/workspace_root.py').read_bytes()
except OSError as error:
    print(error.errno)""", _damaged(packed, tmp_path / 'damaged')).strip() == '5'


def test_a_whole_body_of_another_version_does_not_start(packed, tmp_path):
    ask = 'import sys; sys.path.insert(0, sys.argv[1]); from nodelang.body import damage; print(bool(damage(sys.argv[1])))'
    root = packed / 'one/folder'
    assert _run('-c', ask, root).strip() == 'False'
    other = tmp_path / 'other'
    shutil.copytree(root, other)
    manifest = (other / 'source-manifest.tsv').read_text(encoding='utf-8')
    digest = hashlib.sha256((root / 'archhub.body').read_bytes()).hexdigest()
    assert digest in manifest
    (other / 'source-manifest.tsv').write_text(manifest.replace(digest, '0' * 64), encoding='utf-8', newline='\n')
    assert _run('-c', ask, other).strip() == 'True'


def test_a_file_that_is_not_in_git_stops_the_build(packed):
    stray = packed / 'source/nodelang/data/stray_note.txt'
    stray.write_text('not committed', encoding='utf-8')
    try:
        done = _pack(packed, 'stray', check=False)
    finally:
        stray.unlink()
    assert done.returncode != 0 and 'stray_note.txt' in done.stderr


@pytest.mark.skipif(os.name != 'nt', reason='Windows file sharing')
def test_the_previous_body_goes_back_while_a_process_reads_the_new_one(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(APP))
    from nodelang import body, host_addin_retarget as setup
    monkeypatch.setattr(setup, 'SWAP_PAUSE', 0)
    path = tmp_path / 'archhub.body'
    path.write_bytes(b'version 1')
    setup.begin_install_transaction(tmp_path, ['archhub.body'])
    path.write_bytes(b'version 2')
    with body._open_shared(path) as held:
        assert setup.restore_install_transaction(tmp_path)
        assert path.read_bytes() == b'version 1' and held.read() == b'version 2'
