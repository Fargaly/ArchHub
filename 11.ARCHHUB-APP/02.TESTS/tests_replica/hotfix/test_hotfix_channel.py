"""Disposable code/profile fixtures only; run with --confcutdir at this directory."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from urllib.parse import urlparse
import zipfile

import pytest

PRODUCT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PRODUCT / '01.APP'))
from nodelang import quiet_update as qu


def digest(raw):
    return hashlib.sha256(raw).hexdigest() if raw is not None else None


@pytest.fixture
def installed(tmp_path):
    app, state = tmp_path / 'app', tmp_path / 'profile'
    (app / 'nodelang/studio').mkdir(parents=True)
    (state / 'updates').mkdir(parents=True)
    (app / 'BUILD_ID').write_text('fixture-build')
    (app / 'nodelang/example.py').write_bytes(b'value = "old"\n')
    (app / 'nodelang/studio/example.js').write_bytes(b'old studio')
    return app, state


def package(tmp_path, *, number=1, previous=0, build='fixture-build', files=None):
    files = files or {'nodelang/example.py': (b'value = "old"\n', b'value = "new"\n'),
                      'nodelang/studio/example.js': (b'old studio', b'new studio')}
    target = tmp_path / ('patch-%s.zip' % number)
    manifest = {'format': 1, 'build_ids': [build], 'number': number,
                'files': {name: {'before': digest(left), 'after': digest(right)} for name, (left, right) in files.items()}}
    with zipfile.ZipFile(target, 'w') as archive:
        archive.writestr('hotfix.json', json.dumps(manifest))
        for name, (_, right) in files.items():
            if right is not None:
                archive.writestr(name, right)
    return target


def apply(app, state, archive, **kwargs):
    with qu._locked(state) as updates:
        return qu.apply_hotfix_package(updates, app, archive, **kwargs)


def test_a_scanner_that_reads_the_new_files_does_not_refuse_a_fix(installed, tmp_path, monkeypatch):
    app, state = installed
    swap, refused = os.replace, set()

    def replace(source, target):
        if target not in refused:
            refused.add(target)
            raise PermissionError(13, 'Access is denied', str(source), 5, str(target))
        swap(source, target)
    monkeypatch.setattr(os, 'replace', replace)
    assert apply(app, state, package(tmp_path))['number'] == 1
    assert qu.hotfix_file(state, app, 'nodelang/example.py').read_bytes() == b'value = "new"\n'


def test_apply_is_atomic_selection_and_does_not_change_installer_bytes(installed, tmp_path):
    app, state = installed
    prior = {p: p.read_bytes() for p in app.rglob('*') if p.is_file()}
    result = apply(app, state, package(tmp_path))
    assert result['number'] == 1
    assert qu.hotfix_file(state, app, 'nodelang/example.py').read_bytes() == b'value = "new"\n'
    assert qu.hotfix_file(state, app, 'nodelang/studio/example.js').read_bytes() == b'new studio'
    assert {p: p.read_bytes() for p in prior} == prior


def test_wrong_build_refused(installed, tmp_path):
    app, state = installed
    with pytest.raises(ValueError, match='build'):
        apply(app, state, package(tmp_path, build='different-build'))
    assert qu.hotfix_status(state, app)['hotfix_number'] == 0


@pytest.mark.parametrize('tamper', ['installed', 'payload', 'download'])
def test_tampered_file_refused(installed, tmp_path, tamper):
    app, state = installed
    archive = package(tmp_path)
    if tamper == 'installed':
        (app / 'nodelang/example.py').write_bytes(b'locally changed')
    elif tamper == 'payload':
        with zipfile.ZipFile(archive) as original:
            contents = {name: original.read(name) for name in original.namelist()}
        contents['nodelang/example.py'] = b'tampered'
        with zipfile.ZipFile(archive, 'w') as changed:
            for name, raw in contents.items():
                changed.writestr(name, raw)
    if tamper == 'download':
        with qu._locked(state) as updates, pytest.raises(ValueError, match='SHA-256'):
            qu._stage_hotfix(updates, app, {'url': 'http://fixture/asset', 'sha256': '0' * 64},
                             lambda *a, **kw: io.BytesIO(archive.read_bytes()), lambda: None)
    else:
        with pytest.raises(ValueError, match='hash mismatch'):
            apply(app, state, archive)
    assert qu.hotfix_status(state, app)['hotfix_number'] == 0


@pytest.mark.parametrize('boundary', ['generation-before', 'generation-after', 'selection-before', 'selection-after'])
def test_interrupted_swap_never_exposes_mixed_files(installed, tmp_path, monkeypatch, boundary):
    app, state = installed
    real = qu.os.replace
    def interrupted(source, target):
        selection = Path(target).name == qu.HOTFIX_STATE
        generation = Path(target).parent.name == 'hotfixes'
        hit = (selection and boundary.startswith('selection')) or (generation and boundary.startswith('generation'))
        if hit and boundary.endswith('before'):
            raise KeyboardInterrupt('simulated process death before replace')
        real(source, target)
        if hit:
            raise KeyboardInterrupt('simulated process death after replace')
    monkeypatch.setattr(qu.os, 'replace', interrupted)
    with pytest.raises(KeyboardInterrupt):
        apply(app, state, package(tmp_path))
    actual = tuple(qu.hotfix_file(state, app, name).read_bytes() for name in
                   ('nodelang/example.py', 'nodelang/studio/example.js'))
    assert actual in ((b'value = "old"\n', b'old studio'), (b'value = "new"\n', b'new studio'))


def test_failed_start_rolls_back_through_existing_recovery(installed, tmp_path):
    app, state = installed
    apply(app, state, package(tmp_path))
    assert qu.hotfix_boot(state, app)['phase'] == 'booting'
    lock = SimpleNamespace(handle=1, close=lambda: None)
    assert qu.recover_failed_launch(state, app, lock_factory=lambda: lock)['rolled_back']
    assert qu.hotfix_file(state, app, 'nodelang/example.py').read_bytes() == b'value = "old"\n'
    with pytest.raises(ValueError, match='sequence'):
        apply(app, state, package(tmp_path))


def test_unacknowledged_start_rolls_back_and_confirmed_start_does_not(installed, tmp_path):
    app, state = installed
    archive = package(tmp_path)
    apply(app, state, archive)
    qu.hotfix_boot(state, app)
    assert qu.hotfix_boot(state, app)['rolled_back']
    archive = package(tmp_path, number=2)
    apply(app, state, archive)
    qu.hotfix_boot(state, app)
    qu.hotfix_boot(state, app, action='confirm')
    assert qu.hotfix_boot(state, app)['phase'] == 'confirmed'


def test_full_update_supersedes_hotfix(installed, tmp_path):
    app, state = installed
    apply(app, state, package(tmp_path))
    (app / 'BUILD_ID').write_text('new-full-build')
    assert qu.hotfix_status(state, app)['hotfix_number'] == 0
    assert qu.hotfix_file(state, app, 'nodelang/example.py').read_bytes() == b'value = "old"\n'
    qu.hotfix_boot(state, app)
    assert not (state / 'updates/hotfixes').exists()


@pytest.mark.parametrize('changed', ['build', 'file'])
def test_baseline_is_rechecked_at_selection(installed, tmp_path, changed):
    app, state = installed
    count = 0
    def race():
        nonlocal count
        count += 1
        if count == 3:
            (app / ('BUILD_ID' if changed == 'build' else 'nodelang/example.py')).write_bytes(b'changed during staging')
    with pytest.raises(ValueError, match='changed while staging'):
        apply(app, state, package(tmp_path), check_cancelled=race)
    assert not (state / 'updates/hotfix.json').exists()


def test_next_cumulative_hotfix_and_rollback_one_patch(installed, tmp_path):
    app, state = installed
    apply(app, state, package(tmp_path))
    qu.hotfix_boot(state, app)
    qu.hotfix_boot(state, app, action='confirm')
    second = package(tmp_path, number=2, files={
        'nodelang/example.py': (b'value = "old"\n', b'value = "second"\n'),
        'nodelang/studio/example.js': (b'old studio', b'new studio')})
    apply(app, state, second)
    assert qu.hotfix_file(state, app, 'nodelang/studio/example.js').read_bytes() == b'new studio'
    qu.hotfix_boot(state, app)
    assert qu.hotfix_boot(state, app, action='rollback')['rolled_back']
    assert qu.hotfix_status(state, app)['hotfix_number'] == 1
    assert qu.hotfix_file(state, app, 'nodelang/example.py').read_bytes() == b'value = "new"\n'


def test_offline_client_can_skip_numbers_and_later_patch_can_revert_files(installed, tmp_path):
    app, state = installed
    apply(app, state, package(tmp_path, number=3))
    qu.hotfix_boot(state, app)
    qu.hotfix_boot(state, app, action='confirm')
    apply(app, state, package(tmp_path, number=7,
          files={'nodelang/example.py': (b'value = "old"\n', b'value = "seventh"\n')}))
    assert qu.hotfix_file(state, app, 'nodelang/studio/example.js').read_bytes() == b'old studio'
    qu.hotfix_boot(state, app)
    qu.hotfix_boot(state, app, action='confirm')
    apply(app, state, package(tmp_path, number=8))
    qu.hotfix_boot(state, app)
    qu.hotfix_boot(state, app, action='confirm')
    assert len(list((state / 'updates/hotfixes').iterdir())) == 2


@pytest.mark.parametrize('outcome', ['ready', 'error', 'deadline'])
def test_window_readiness_controls_confirmation(installed, tmp_path, outcome):
    app, state = installed
    apply(app, state, package(tmp_path))
    data = qu.hotfix_boot(state, app)
    assert qu.observe_hotfix_window(state, app, ready=False, failed=False)['phase'] == 'booting'
    now = data['boot_started_at']
    if outcome == 'deadline':
        now += qu.UPDATE_INSTALL_NODE['params']['boot_confirm_timeout_minutes'] * 60
    result = qu.observe_hotfix_window(state, app, ready=outcome == 'ready', failed=outcome == 'error', now=now)
    assert result.get('phase') == 'confirmed' if outcome == 'ready' else result['rolled_back']


def test_existing_update_lock_never_refuses_startup(installed, tmp_path):
    app, state = installed
    apply(app, state, package(tmp_path))
    with qu._locked(state):
        assert qu.hotfix_boot(state, app)['phase'] == 'pending'
    assert qu.hotfix_boot(state, app)['phase'] == 'booting'


@pytest.mark.parametrize('boundary', ['generation-before', 'generation-after', 'selection-before', 'selection-after'])
def test_process_death_during_swap_leaves_a_complete_snapshot(installed, tmp_path, boundary):
    app, state = installed
    archive = package(tmp_path)
    code = '''
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from nodelang import quiet_update as qu
app, state, archive = map(Path, sys.argv[2:5])
boundary = sys.argv[5]
real = os.replace
def die(source, target):
    selection = Path(target).name == qu.HOTFIX_STATE
    generation = Path(target).parent.name == 'hotfixes'
    hit = (selection and boundary.startswith('selection')) or (generation and boundary.startswith('generation'))
    if hit and boundary.endswith('before'): os._exit(71)
    real(source, target)
    if hit: os._exit(71)
qu.os.replace = die
with qu._locked(state) as updates:
    qu.apply_hotfix_package(updates, app, archive)
'''
    result = subprocess.run([sys.executable, '-B', '-c', code, str(PRODUCT / '01.APP'),
                             str(app), str(state), str(archive), boundary], capture_output=True)
    assert result.returncode == 71, result.stderr
    actual = tuple(qu.hotfix_file(state, app, name).read_bytes() for name in
                   ('nodelang/example.py', 'nodelang/studio/example.js'))
    assert actual in ((b'value = "old"\n', b'old studio'), (b'value = "new"\n', b'new studio'))


def test_studio_http_load_pins_all_assets_to_one_generation(installed, tmp_path, monkeypatch):
    import http.server
    import threading
    import urllib.request
    from nodelang import nograph_server as server
    app, state = installed
    (app / 'nodelang/studio/studio.html').write_bytes(b'<script src="/studio/example.js"></script>')
    monkeypatch.setattr(server, 'STUDIO_DIR', app / 'nodelang/studio')
    monkeypatch.setattr(server, '_runtime_parameters', lambda state: {'home_load_ms': 1, 'toast_visible_ms': 1})
    owner = SimpleNamespace(state_dir=state, _cookie_token='fixture-cookie', desktop_access=object(),
                            studio_first_run=False, browser_session_token='fixture-session',
                            browser_csrf_token='fixture-csrf', _send_bytes=server.NoGraphServer._send_bytes)
    class Handler(http.server.BaseHTTPRequestHandler):
        def cookie(self):
            return 'fixture-cookie'
        def do_GET(self):
            server.NoGraphServer._studio(owner, self, urlparse(self.path))
        def log_message(self, *args):
            pass
    listener = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=listener.serve_forever, daemon=True)
    thread.start()
    def read(path):
        with urllib.request.urlopen('http://127.0.0.1:%s%s' % (listener.server_port, path)) as response:
            return response.read()
    try:
        assert b'/studio/~base/example.js' in read('/studio')
        selected = apply(app, state, package(tmp_path))
        assert read('/studio/~base/example.js') == b'old studio'
        assert ('/studio/~' + selected['generation'] + '/example.js').encode() in read('/studio')
        assert read('/studio/~' + selected['generation'] + '/example.js') == b'new studio'
    finally:
        listener.shutdown()
        listener.server_close()
        thread.join()


def test_python_imports_stay_pinned_until_next_start(installed, tmp_path):
    app, state = installed
    finder = qu.install_hotfix_imports(state, app)
    # A real import from a disposable namespace under the fixture install.
    import nodelang
    nodelang.__path__.append(str(app / 'nodelang'))
    try:
        import nodelang.example as old
        apply(app, state, package(tmp_path))
        assert old.value == 'old'
        sys.modules.pop('nodelang.example')
        assert importlib.import_module('nodelang.example').value == 'old'
        sys.meta_path.remove(finder)
        finder = qu.install_hotfix_imports(state, app)
        sys.modules.pop('nodelang.example')
        module = importlib.import_module('nodelang.example')
        assert module.value == 'new' and module.__file__ == str(app / 'nodelang/example.py')
    finally:
        sys.meta_path.remove(finder)
        sys.modules.pop('nodelang.example', None)
        nodelang.__path__.remove(str(app / 'nodelang'))


@pytest.mark.parametrize('name', ['../evil.py', 'nodelang/../evil.py', 'nodelang/launcher.py',
    'nodelang/runtime.py', 'nodelang/schema.py', 'nodelang/bridge.py', 'requirements.txt',
    'nodelang/studio/vendor/react.js', 'nodelang/payload.dll'])
def test_non_hotfixable_paths_refused(name):
    with pytest.raises(ValueError):
        qu.hotfix_path(name)


def test_release_identity_discovers_hotfix_on_existing_feed(monkeypatch):
    monkeypatch.delenv('ARCHHUB_UPDATE_FEED', raising=False)
    tag = 'build-fixture-build'
    root = 'https://github.com/Fargaly/ArchHub/releases/download/' + tag + '/'
    data = {'tag_name': tag, 'body': 'BUILD_ID: fixture-build\nBUILT_AT: 2026-12-23T00:00:00Z\nSHA256 '
            + qu.ASSET_NAME + ': ' + 'a' * 64 + '\nSHA256 ' + qu.HOTFIX_ASSET + ': ' + 'b' * 64,
            'assets': [{'name': name, 'browser_download_url': root + name} for name in (qu.ASSET_NAME, qu.HOTFIX_ASSET)]}
    assert qu._release_identity(data, 'stable')['hotfix'] == {'url': root + qu.HOTFIX_ASSET, 'sha256': 'b' * 64}
    data['assets'][1]['browser_download_url'] = 'https://elsewhere/patch.zip'
    assert 'hotfix' not in qu._release_identity(data, 'stable')


def test_stage_uses_existing_check_without_restart(installed, tmp_path, monkeypatch):
    app, state = installed
    archive = package(tmp_path)
    latest = {'build_id': 'fixture-build', 'hotfix': {'url': 'http://fixture/patch', 'sha256': qu._digest(archive)}}
    monkeypatch.setattr(qu, 'read_latest_release_retrying', lambda *a, **kw: latest)
    result = qu.stage_if_newer(state, app, opener=lambda *a, **kw: io.BytesIO(archive.read_bytes()))
    assert result['status'] == 'hotfixed' and not result['staged']
    from nodelang.application_update import update_decision, ApplicationUpdate
    assert update_decision(result, 'fixture-build')['state'] == 'idle'
    owner = ApplicationUpdate(state, app, request_restart=lambda: pytest.fail('hotfix must never restart'))
    assert owner.status()['hotfix_number'] == 1
    assert not owner.install_if_safe(closing=True)


def test_builder_uses_two_real_revisions_and_refuses_non_main(tmp_path):
    spec = importlib.util.spec_from_file_location('build_hotfix_fixture', PRODUCT / '03.TOOLS/tools/build_hotfix.py')
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    repo = tmp_path / 'repository'
    repo.mkdir()
    def git(*args):
        return subprocess.check_output(['git', '-C', str(repo), *args]).decode().strip()
    git('init', '-b', 'main')
    git('config', 'user.name', 'Fixture')
    git('config', 'user.email', 'fixture@example.invalid')
    source = repo / builder.PREFIX / 'nodelang/example.py'
    source.parent.mkdir(parents=True)
    source.write_bytes(b'old')
    git('add', '.')
    git('commit', '-m', 'before')
    before = git('rev-parse', 'HEAD')
    source.write_bytes(b'new')
    git('add', '.')
    git('commit', '-m', 'after')
    after = git('rev-parse', 'HEAD')
    target = tmp_path / qu.HOTFIX_ASSET
    assert builder.build(repo, before, after, ['fixture-build'], 1, target)['files'] == 1
    with zipfile.ZipFile(target) as archive:
        assert set(archive.namelist()) == {'hotfix.json', 'nodelang/example.py'}
        assert json.loads(archive.read('hotfix.json'))['files']['nodelang/example.py']['before'] == digest(b'old')
    git('checkout', '-b', 'feature')
    with pytest.raises(ValueError, match='main only'):
        builder.build(repo, before, after, ['fixture-build'], 1, tmp_path / 'refused.zip')


def test_studio_package_uses_existing_compiler_and_applies_generated_assets(tmp_path, monkeypatch):
    import shutil
    spec = importlib.util.spec_from_file_location('build_hotfix_studio_fixture', PRODUCT / '03.TOOLS/tools/build_hotfix.py')
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    # Only read the source dependency installation beside the requested test interpreter.
    dependencies = Path(sys.executable).resolve().parents[2]
    for name in ('@xyflow/react', 'react-resizable-panels'):
        if not (dependencies / 'node_modules' / name / 'package.json').is_file():
            pytest.skip('Pinned Studio compiler dependency unavailable: ' + name + '; compiler not retried')
    monkeypatch.setattr(builder, 'PRODUCT', dependencies)
    repo = tmp_path / 'repo'
    product = repo / '11.ARCHHUB-APP'
    shutil.copytree(PRODUCT / '01.APP/nodelang/studio', product / '01.APP/nodelang/studio',
                    ignore=shutil.ignore_patterns('compiled', '__pycache__'))
    shutil.copytree(PRODUCT / '03.TOOLS/packaging', product / '03.TOOLS/packaging')
    for name in ('package.json', 'package-lock.json'):
        shutil.copyfile(PRODUCT / name, product / name)
    def git(*args):
        return subprocess.check_output(['git', '-C', str(repo), *args], stderr=subprocess.DEVNULL).decode().strip()
    git('init', '-b', 'main')
    git('config', 'user.name', 'Fixture')
    git('config', 'user.email', 'fixture@example.invalid')
    git('config', 'core.autocrlf', 'false')
    git('add', '.')
    git('commit', '-m', 'before')
    before = git('rev-parse', 'HEAD')
    api = product / '01.APP/nodelang/studio/icons.jsx'
    api.write_text(api.read_text(encoding='utf-8').replace('strokeWidth="1.65"', 'strokeWidth="1.66"'), encoding='utf-8')
    git('add', '.')
    git('commit', '-m', 'after')
    after = git('rev-parse', 'HEAD')
    target = tmp_path / qu.HOTFIX_ASSET
    result = builder.build(repo, before, after, ['fixture-build'], 1, target)
    assert result['files'] >= 3
    baseline = builder._studio_snapshot(repo, before, tmp_path / 'baseline')
    app, state = tmp_path / 'installed', tmp_path / 'profile'
    for name, raw in baseline.items():
        path = app / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    (app / 'BUILD_ID').write_text('fixture-build')
    state.mkdir()
    apply(app, state, target)
    manifest = json.loads(qu.hotfix_file(state, app, 'nodelang/studio/compiled/manifest.json').read_bytes())
    api_entry = next(row for row in manifest['files'] if row['source'] == 'icons.jsx')
    compiled = qu.hotfix_file(state, app, 'nodelang/studio/compiled/' + api_entry['output']).read_bytes()
    assert digest(compiled) == api_entry['sha256']
    assert b'1.66' in compiled
