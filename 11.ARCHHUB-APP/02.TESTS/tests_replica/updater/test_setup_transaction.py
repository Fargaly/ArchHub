import hashlib
import subprocess
import sys
import pytest

@pytest.mark.parametrize('step', ['copy', 'prune', 'identity', 'postinstall'])
def test_failure_restores_complete_app_with_old_bridge_locked(tmp_path, owners, step):
    _, inventory = owners
    app = tmp_path / 'app'
    original = {'nodelang/__init__.py': b'', 'nodelang/start.py': b'print("ready")',
                'app/entry.py': b'old', 'bridges/revit/2025/old/Bridge.dll': b'old bridge',
                'BUILD_ID': b'old', 'installed-source-state.json': b'{"original":true}'}
    for name, raw in original.items():
        path = app / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    locked = app / 'bridges/revit/2025/old/Bridge.dll'
    code = '''import ctypes,sys
k=ctypes.windll.kernel32
k.CreateFileW.restype=ctypes.c_void_p
h=k.CreateFileW(sys.argv[1],0x80000000,1,None,3,0,None)
assert h != ctypes.c_void_p(-1).value
print('held',flush=True)
sys.stdin.read()
k.CloseHandle(ctypes.c_void_p(h))
'''
    child = subprocess.Popen([sys.executable, '-B', '-c', code, str(locked)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == 'held'
        incoming = {'nodelang/__init__.py': hashlib.sha256(b'').hexdigest(),
                    'nodelang/start.py': hashlib.sha256(b'new').hexdigest(),
                    'app/entry.py': hashlib.sha256(b'new').hexdigest(),
                    'bridges/revit/2025/new/Bridge.dll': hashlib.sha256(b'new bridge').hexdigest()}
        inventory.begin_install_transaction(app, incoming)
        (app / 'nodelang/start.py').write_bytes(b'broken')
        if step != 'copy':
            (app / 'app/entry.py').unlink()
        if step in ('identity', 'postinstall'):
            (app / 'BUILD_ID').write_text('new')
        if step == 'postinstall':
            (app / 'installed-source-state.json').write_text('{}')
        assert inventory.restore_install_transaction(app)
        assert all((app / name).read_bytes() == raw for name, raw in original.items())
        result = subprocess.run([sys.executable, '-B', str(app / 'nodelang/start.py')], capture_output=True, text=True)
        assert result.stdout.strip() == 'ready'
    finally:
        child.communicate('')

def test_future_safe_row_is_preserved_but_traversal_is_refused(owners):
    _, inventory = owners
    header = inventory.HEADER + '\npath\tsha256\n'
    rows = ''.join(name + '\t' + '0' * 64 + '\n' for name in
                   ('nodelang/a.py', 'app/a.py', 'bridges/a.dll', 'runtime/future/tool.exe'))
    assert 'runtime/future/tool.exe' in inventory.manifest_rows((header + rows).encode(), previous=True)
    with pytest.raises(ValueError):
        inventory.manifest_rows((header + rows + '../escape\t' + '0' * 64 + '\n').encode(), previous=True)


def test_projected_receipt_is_readable_by_the_issued_older_reader(tmp_path, owners):
    import importlib.util
    import json
    _, inventory = owners
    code = subprocess.check_output(['git', 'show', '0b5c1c3:11.ARCHHUB-APP/01.APP/nodelang/host_addin_retarget.py'])
    path = tmp_path / 'issued_reader.py'
    path.write_bytes(code)
    spec = importlib.util.spec_from_file_location('issued_inventory_reader', path)
    reader = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(reader)
    rows = inventory.HEADER + '\npath\tsha256\n' + ''.join(name + '\t' + '0' * 64 + '\n' for name in
        ('nodelang/a.py', 'app/a.py', 'bridges/a.dll', 'license.md', 'runtime/hooks/codex_hook_launcher.exe'))
    (tmp_path / inventory.RECEIPT).write_text(json.dumps({'manifest': rows, 'pending_prune': {}}))
    inventory.project_legacy_receipt(tmp_path)
    projected = json.loads((tmp_path / inventory.RECEIPT).read_text())
    assert set(reader.manifest_rows(projected['manifest'].encode())) == {'nodelang/a.py', 'app/a.py', 'bridges/a.dll', 'license.md'}
