import hashlib
import json


def test_rollback_keeps_one_current_updater_and_records_actual_hashes(tmp_path, owners):
    _, inventory = owners
    app = tmp_path / 'app'
    app.mkdir()
    names = ('nodelang/quiet_update.py', 'nodelang/application_update.py', 'nodelang/host_addin_retarget.py', 'nodelang/hotfix_security.py', 'nodelang/hotfix-trust.json', 'ArchHub.vbs')
    rows = {}
    for name in (*names, 'app/entry.py', 'bridges/bridge.dll'):
        path = app / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'current updater' if name in names else b'current app')
        if name != 'ArchHub.vbs':
            rows[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    raw = (inventory.HEADER + '\npath\tsha256\n' + ''.join(name + '\t' + sha + '\n' for name, sha in rows.items())).encode()
    (app / 'source-manifest.tsv').write_bytes(raw)
    inventory.begin_install_transaction(app, rows)
    for name in names:
        (app / name).write_bytes(b'old updater')
    (app / 'app/entry.py').write_bytes(b'chosen old app')
    rows['app/entry.py'] = hashlib.sha256(b'chosen old app').hexdigest()
    for name in names:
        if name in rows:
            rows[name] = hashlib.sha256(b'old updater').hexdigest()
    (app / 'source-manifest.tsv').write_text(inventory.HEADER + '\npath\tsha256\n' + ''.join(name + '\t' + sha + '\n' for name, sha in rows.items()))
    inventory.retain_updater_for_rollback(app)
    assert all((app / name).read_bytes() == b'current updater' for name in names)
    assert (app / 'app/entry.py').read_bytes() == b'chosen old app'
    actual = inventory.manifest_rows((app / 'source-manifest.tsv').read_bytes())
    assert all(actual[name] == hashlib.sha256((app / name).read_bytes()).hexdigest() for name in actual)
    receipt = json.loads((app / inventory.RECEIPT).read_text())
    assert receipt['installed_files']['nodelang/quiet_update.py'] == actual['nodelang/quiet_update.py']


def test_boot_verifier_accepts_the_full_manifest_extension(tmp_path, owners):
    qu, inventory = owners
    app = tmp_path / 'app'
    app.mkdir()
    rows = {}
    for name in ('nodelang/a.py', 'app/a.py', 'bridges/RevitMCP.dll', 'runtime/hooks/codex_hook_launcher.exe'):
        path = app / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'owned bytes')
        rows[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    raw = (inventory.HEADER + '\npath\tsha256\n' + ''.join(name + '\t' + sha + '\n' for name, sha in rows.items())).encode()
    (app / 'source-manifest.tsv').write_bytes(raw)
    inventory.save_receipt(app, raw, {}, set())
    (app / 'BUILD_ID').write_text('chosen')
    assert qu._installed_inventory_matches(app)
    receipt = json.loads((app / inventory.RECEIPT).read_text())
    assert receipt['owned_manifest'].encode() == raw
    launcher = [line for line in raw.decode().splitlines(keepends=True) if line.startswith('runtime/')]
    assert len(launcher) == 1 and receipt['manifest'] == raw.decode().replace(launcher[0], '')
