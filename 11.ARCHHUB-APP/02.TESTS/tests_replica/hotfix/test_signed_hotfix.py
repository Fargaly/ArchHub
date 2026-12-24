import base64
import hashlib
import json
import zipfile
from datetime import datetime, timedelta, timezone

import pytest
from nodelang import quiet_update as qu


def test_unsigned_package_is_refused_without_changing_files(tmp_path):
    app = tmp_path / 'app'
    updates = tmp_path / 'state/updates'
    app.mkdir()
    updates.mkdir(parents=True)
    (app / 'BUILD_ID').write_text('fixture')
    (app / 'nodelang').mkdir()
    (app / 'nodelang/example.py').write_bytes(b'old')
    manifest = {'format': 1, 'build_ids': ['fixture'], 'number': 1, 'files': {
        'nodelang/example.py': {'before': hashlib.sha256(b'old').hexdigest(), 'after': hashlib.sha256(b'new').hexdigest()}}}
    package = tmp_path / 'unsigned.zip'
    with zipfile.ZipFile(package, 'w') as archive:
        archive.writestr('hotfix.json', json.dumps(manifest))
        archive.writestr('nodelang/example.py', b'new')
    with pytest.raises(ValueError):
        qu.apply_hotfix_package(updates, app, package)
    assert (app / 'nodelang/example.py').read_bytes() == b'old'


def signed_package(folder, key, *, number=1, changes=None, edits=None, tamper=None):
    changes = changes or {'nodelang/example.py': (b'old', b'new')}
    manifest = {'format': 1, 'product': 'archhub', 'build_ids': ['fixture'], 'number': number,
                'created_at': datetime.now(timezone.utc).isoformat(),
                'expires_at': (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(), 'withdrawn': [],
                'files': {name: {'before': hashlib.sha256(before).hexdigest(), 'after': hashlib.sha256(after).hexdigest()}
                          for name, (before, after) in changes.items()}}
    manifest.update(edits or {})
    raw = json.dumps(manifest).encode()
    entries = {'hotfix.json': raw, 'hotfix.sig': json.dumps({'key_id': 'release', 'signature': base64.b64encode(key.sign(raw)).decode()}).encode(),
               **{name: after for name, (_, after) in changes.items()}}
    if tamper:
        tamper(entries)
    path = folder / ('signed-%s.zip' % number)
    with zipfile.ZipFile(path, 'w') as archive:
        for name, value in entries.items():
            archive.writestr(name, value)
    return path


@pytest.mark.parametrize('case', ['wrong-signature', 'unknown-key', 'product', 'build', 'expired', 'future', 'extra', 'missing', 'renamed', 'changed', 'outside', 'verifier', 'trust', 'launcher', 'updater', 'protection', 'link', 'uppercase-updater', 'compiled-api', 'bootstrap', 'server'])
def test_signed_refusals_keep_app_unchanged(tmp_path, fixture_app, signing_identity, case):
    app, state = fixture_app
    edits, changes, mutate = {}, None, None
    if case == 'product': edits['product'] = 'other'
    if case == 'build': edits['build_ids'] = ['other']
    if case == 'expired': edits.update(created_at=(datetime.now(timezone.utc)-timedelta(days=2)).isoformat(), expires_at=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat())
    if case == 'future': edits.update(created_at=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat(), expires_at=(datetime.now(timezone.utc)+timedelta(days=2)).isoformat())
    if case == 'extra': mutate = lambda entries: entries.update({'nodelang/extra.py': b'extra'})
    if case == 'missing': mutate = lambda entries: entries.pop('nodelang/example.py')
    if case == 'renamed': mutate = lambda entries: entries.update({'nodelang/renamed.py': entries.pop('nodelang/example.py')})
    if case == 'changed': mutate = lambda entries: entries.update({'nodelang/example.py': b'changed'})
    if case == 'wrong-signature': mutate = lambda entries: entries.update({'hotfix.sig': json.dumps({'key_id': 'release', 'signature': base64.b64encode(signing_identity.sign(b'other manifest')).decode()}).encode()})
    if case == 'unknown-key': mutate = lambda entries: entries.update({'hotfix.sig': b'{"key_id":"other","signature":"AA=="}'})
    paths = {'outside': '../escape.py', 'verifier': 'nodelang/hotfix_security.py', 'trust': 'nodelang/trust.py',
             'launcher': 'nodelang/launcher.py', 'updater': 'nodelang/quiet_update.py', 'protection': 'nodelang/permission.py',
             'uppercase-updater': 'nodelang/QUIET_UPDATE.py', 'compiled-api': 'nodelang/studio/compiled/API.js',
             'bootstrap': 'nodelang/studio/STUDIO.html', 'server': 'nodelang/nograph_server.py'}
    if case in paths:
        changes = {paths[case]: (b'old', b'new')}
        baseline = app / paths[case]
        baseline.parent.mkdir(parents=True, exist_ok=True)
        baseline.write_bytes(b'old')
    package = signed_package(tmp_path, signing_identity, edits=edits, changes=changes, tamper=mutate)
    if case == 'link':
        with zipfile.ZipFile(package) as archive: entries = {n: archive.read(n) for n in archive.namelist()}
        with zipfile.ZipFile(package, 'w') as archive:
            for name, raw in entries.items():
                item = zipfile.ZipInfo(name)
                if name == 'nodelang/example.py': item.external_attr = 0o120777 << 16
                archive.writestr(item, raw)
    with pytest.raises(ValueError): qu.apply_hotfix_package(state / 'updates', app, package)
    assert (app / 'nodelang/example.py').read_bytes() == b'old'
    assert not (state / 'updates/hotfix.json').exists()
    if case in paths: assert (app / paths[case]).read_bytes() == b'old'


def test_valid_signed_fix_repeat_refusal_and_offline_undo(tmp_path, fixture_app, signing_identity):
    app, state = fixture_app
    one = signed_package(tmp_path, signing_identity)
    qu.apply_hotfix_package(state / 'updates', app, one)
    qu.hotfix_boot(state, app)
    qu.hotfix_boot(state, app, action='confirm')
    selected = json.loads((state / 'updates/hotfix.json').read_text())
    assert qu.apply_hotfix_package(state / 'updates', app, one) == selected  # already installed: nothing is written
    assert json.loads((state / 'updates/hotfix.json').read_text()) == selected
    two = signed_package(tmp_path, signing_identity, number=2, changes={'nodelang/example.py': (b'old', b'newer')})
    qu.apply_hotfix_package(state / 'updates', app, two)
    qu.hotfix_boot(state, app);qu.hotfix_boot(state, app, action='confirm')
    assert qu.hotfix_bytes(state, app, 'nodelang/example.py') == b'newer'
    qu.hotfix_boot(state, app, action='rollback')
    assert qu.hotfix_bytes(state, app, 'nodelang/example.py') == b'new'
    with pytest.raises(ValueError, match='sequence'): qu.apply_hotfix_package(state / 'updates', app, two)


def test_sealer_verifies_detached_signature_without_private_key_files(tmp_path, signing_identity):
    import importlib.util
    from pathlib import Path
    source = Path(__file__).resolve().parents[3] / '03.TOOLS/tools/build_hotfix.py'
    spec = importlib.util.spec_from_file_location('signing_candidate_tool', source)
    tool = importlib.util.module_from_spec(spec);spec.loader.exec_module(tool)
    package = signed_package(tmp_path, signing_identity)
    with zipfile.ZipFile(package) as archive: entries = {n: archive.read(n) for n in archive.namelist()}
    signature = tmp_path / 'detached.sig'
    signature.write_bytes(entries.pop('hotfix.sig'))
    with zipfile.ZipFile(package, 'w') as archive:
        for name, raw in entries.items(): archive.writestr(name, raw)
    tool.seal(package, signature)
    from nodelang import hotfix_security
    assert hotfix_security.verify(package.read_bytes(), 'fixture')[1]['nodelang/example.py'] == b'new'


