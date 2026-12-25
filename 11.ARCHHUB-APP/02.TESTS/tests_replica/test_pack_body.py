"""archhub.body: the installed nodelang in one file gives the same files, folders and modules as the loose one."""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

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


def test_body_install_is_the_same_as_the_loose_one(tmp_path):
    hosts = tmp_path / 'hosts'
    hosts.mkdir()
    written = []
    for turn in ('one', 'two'):
        manifest = tmp_path / (turn + '.tsv')
        _run(APP / 'nodelang/host_addin_retarget.py', '--manifest', APP, hosts, manifest)
        _run(PACK, '--manifest', manifest, '--source', APP, '--build', 'court', '--time', '1766620800', '--out', tmp_path / turn)
        written.append((tmp_path / turn / 'archhub.body').read_bytes())
    assert written[0] == written[1], 'the same source must give the same body'
    root = tmp_path / 'one' / 'folder'
    (root / 'archhub.body').write_bytes(written[0])
    assert _run('-c', COMPARE, root, APP).strip() == 'same'
    # Every file has one place, and the installed manifest names what lies on the disk.
    listed = {row['path']: row for row in json.loads((tmp_path / 'one/archhub.body.files.json').read_text())['files']}
    rows = dict(line.split('\t') for line in (tmp_path / 'one.tsv').read_text().splitlines()[2:])
    assert rows['archhub.body'] == hashlib.sha256(written[0]).hexdigest()
    for name, row in listed.items():
        if name.startswith('nodelang/'):
            assert (root / name).exists() == (row['in'] == 'folder'), name
            assert row['in'] == 'folder' or name not in rows, name
