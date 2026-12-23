"""Faults found by the independent review: each one either stopped the channel or could stop the app."""
import io
import json
import runpy
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from nodelang import application_update, hotfix_security as security, quiet_update as qu
from test_signed_hotfix import signed_package

NAME = 'nodelang/example.py'


def admit(app, state, package, *, confirm=True):
    data = qu.apply_hotfix_package(state / 'updates', app, package)
    if confirm:
        qu.hotfix_boot(state, app)
        data = qu.hotfix_boot(state, app, action='confirm')
    return data


def offer(package):
    return {'url': 'https://fixture.invalid/patch', 'sha256': qu._digest(package)}


def check(app, state, package, monkeypatch, **options):
    latest = {'build_id': 'fixture', 'hotfix': offer(package)}
    monkeypatch.setattr(qu, 'read_latest_release_retrying', lambda *a, **kw: latest)
    return qu.stage_if_newer(state, app, opener=lambda *a, **kw: io.BytesIO(package.read_bytes()), **options)


def file_entry():
    """quiet_update.py started as a file, the way ArchHub.vbs and the background check start it."""
    return runpy.run_path(qu.__file__, run_name='updater_file')


def idle_lock():
    return SimpleNamespace(handle=1, close=lambda: None)


def test_recovery_as_a_file_puts_the_last_fix_back_once(tmp_path, fixture_app, signing_identity):
    app, state = fixture_app
    package = signed_package(tmp_path, signing_identity)
    admit(app, state, package, confirm=False)
    qu.hotfix_boot(state, app)
    recover = file_entry()['recover_failed_launch']
    assert recover(state, app, lock_factory=idle_lock)['rolled_back'] is True
    assert qu.hotfix_bytes(state, app, NAME) == b'old'
    assert not recover(state, app, lock_factory=idle_lock)['rolled_back'], 'a second failure must not relaunch for ever'
    with pytest.raises(ValueError, match='sequence'):
        qu.apply_hotfix_package(state / 'updates', app, package)
    qu.hotfix_boot(state, app)
    assert qu.hotfix_bytes(state, app, NAME) == b'old'
    with pytest.raises(ValueError, match='sequence'):
        qu.apply_hotfix_package(state / 'updates', app, package)
    admit(app, state, signed_package(tmp_path, signing_identity, number=2))
    assert qu.hotfix_bytes(state, app, NAME) == b'new'


def test_recovery_as_a_file_still_reaches_a_failed_full_update(fixture_app):
    app, state = fixture_app
    (state / 'updates/staged.json').write_text(json.dumps({'phase': 'confirmed', 'build_id': 'fixture'}))
    result = file_entry()['recover_failed_launch'](state, app, lock_factory=idle_lock)
    assert result['reason'] == 'no failed installation to roll back'


def test_background_check_as_a_file_admits_a_fix(tmp_path, fixture_app, signing_identity):
    app, state = fixture_app
    package = signed_package(tmp_path, signing_identity)
    entry = file_entry()
    with entry['_locked'](state) as updates:
        result = entry['_stage_hotfix'](updates, app, offer(package), lambda *a, **kw: io.BytesIO(package.read_bytes()), lambda: None)
    assert result['status'] == 'hotfixed'


@pytest.mark.parametrize('dies', ['vault-first', 'ledger', 'vault-last', 'selection'])
def test_a_swap_cut_off_anywhere_is_finished_by_the_next_check(tmp_path, fixture_app, signing_identity, monkeypatch, dies):
    app, state = fixture_app
    admit(app, state, signed_package(tmp_path, signing_identity, changes={NAME: (b'old', b'first')}))
    package = signed_package(tmp_path, signing_identity, number=2)
    anchor, replace, writes = security._anchor, qu.os.replace, []
    def vault(path, value=security._UNSET):
        if value is not security._UNSET:
            writes.append(value)
            if dies == ('vault-first', 'vault-last')[min(len(writes), 2) - 1]:
                raise KeyboardInterrupt('power lost')
        return anchor(path, value)
    def swap(source, target):
        if dies == 'ledger' and 'ledger' in Path(target).name or dies == 'selection' and Path(target).name == qu.HOTFIX_STATE:
            raise KeyboardInterrupt('power lost')
        replace(source, target)
    with monkeypatch.context() as cut:
        cut.setattr(security, '_anchor', vault)
        cut.setattr(qu.os, 'replace', swap)
        with pytest.raises(KeyboardInterrupt):
            qu.apply_hotfix_package(state / 'updates', app, package)
    assert qu.hotfix_bytes(state, app, NAME) in (b'first', b'new')
    qu.hotfix_boot(state, app)
    assert check(app, state, package, monkeypatch)['reason']
    qu.hotfix_boot(state, app)
    qu.hotfix_boot(state, app, action='confirm')
    assert qu.hotfix_bytes(state, app, NAME) == b'new'


def test_the_next_checks_do_not_report_an_installed_or_undone_fix_as_a_failure(tmp_path, fixture_app, signing_identity, monkeypatch):
    app, state = fixture_app
    package = signed_package(tmp_path, signing_identity)
    assert check(app, state, package, monkeypatch)['status'] == 'hotfixed'
    qu.hotfix_boot(state, app)
    qu.hotfix_boot(state, app, action='confirm')
    again = check(app, state, package, monkeypatch)
    assert application_update.update_decision(again, 'fixture')['state'] == 'idle', again
    qu.hotfix_boot(state, app, action='rollback')
    assert qu.hotfix_status(state, app)['hotfix_refusal'] == ''
    undone = check(app, state, package, monkeypatch)
    assert application_update.update_decision(undone, 'fixture')['state'] == 'idle', undone
    assert qu.hotfix_bytes(state, app, NAME) == b'old'


def test_a_withdrawn_earlier_fix_never_stops_the_start(tmp_path, fixture_app, signing_identity):
    import sys
    app, state = fixture_app
    admit(app, state, signed_package(tmp_path, signing_identity))
    admit(app, state, signed_package(tmp_path, signing_identity, number=2, edits={'withdrawn': [1]}), confirm=False)
    qu.hotfix_boot(state, app)
    security._VERIFIED_BUFFERS.clear()  # a new process
    finder = qu.install_hotfix_imports(state, app, recover_unconfirmed=True)
    sys.meta_path.remove(finder)
    qu.hotfix_boot(state, app)
    assert qu.hotfix_bytes(state, app, NAME) == b'old'


def test_a_held_file_at_start_never_stops_the_start(tmp_path, fixture_app, signing_identity, monkeypatch):
    app, state = fixture_app
    admit(app, state, signed_package(tmp_path, signing_identity), confirm=False)
    def held(*args, **kwargs):
        raise PermissionError('held by another program')
    with monkeypatch.context() as patch:
        patch.setattr(qu, '_hotfix_write', held)
        qu.hotfix_boot(state, app)
    qu.hotfix_boot(state, app)
    assert qu.hotfix_status(state, app)['hotfix_number'] in (0, 1)


def test_an_installed_fix_outlives_its_offer_and_a_moved_clock(tmp_path, fixture_app, signing_identity, monkeypatch):
    app, state = fixture_app
    package = signed_package(tmp_path, signing_identity)
    admit(app, state, package)
    real = datetime
    for days in (400, -400):
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return real.now(tz) + timedelta(days=days)
        monkeypatch.setattr(security, 'datetime', Clock)
        security._VERIFIED_BUFFERS.clear()
        assert qu.hotfix_bytes(state, app, NAME) == b'new'
        with pytest.raises(ValueError, match='expired or not yet valid'):
            security.verify(package.read_bytes(), 'fixture')


def test_a_damaged_ledger_ends_with_the_next_full_release(tmp_path, fixture_app, signing_identity):
    app, state = fixture_app
    admit(app, state, signed_package(tmp_path, signing_identity, number=5))
    for ledger in (state / 'updates').glob('hotfix-ledger*.dpapi'):
        ledger.unlink()
    with pytest.raises(ValueError, match='ledger'):
        qu.apply_hotfix_package(state / 'updates', app, signed_package(tmp_path, signing_identity, number=6))
    assert qu.hotfix_bytes(state, app, NAME) == b'old'
    (app / 'BUILD_ID').write_text('next-release')
    qu.hotfix_boot(state, app)
    admit(app, state, signed_package(tmp_path, signing_identity, number=1, edits={'build_ids': ['next-release']}))
    assert qu.hotfix_bytes(state, app, NAME) == b'new'


def test_a_broken_fix_offer_never_hides_the_full_release():
    tag = 'build-fixture'
    root = 'https://github.com/Fargaly/ArchHub/releases/download/' + tag + '/'
    release = {'tag_name': tag, 'body': 'BUILD_ID: fixture\nBUILT_AT: 2026-12-23T00:00:00Z\nSHA256 ' + qu.ASSET_NAME + ': ' + 'a' * 64,
               'assets': [{'name': name, 'browser_download_url': root + name} for name in (qu.ASSET_NAME, qu.HOTFIX_ASSET)]}
    found = qu._release_identity(release, 'stable')  # the asset is uploaded before the notes name its hash
    assert found['build_id'] == 'fixture' and 'hotfix' not in found


def test_ask_me_first_installs_a_fix_only_when_asked(tmp_path, fixture_app, signing_identity, monkeypatch):
    app, state = fixture_app
    package = signed_package(tmp_path, signing_identity)
    (state / 'settings').mkdir(exist_ok=True)
    settings = state / 'settings/settings.json'
    settings.write_text(json.dumps({'update_auto_apply_on_quit': False}))
    monkeypatch.setattr(application_update, 'saved_application_settings', lambda root=None: json.loads(settings.read_text()))
    result = check(app, state, package, monkeypatch)
    assert result['status'] == 'hotfix_available'
    assert qu.hotfix_bytes(state, app, NAME) == b'old' and not (state / 'updates/hotfixes').exists()
    owner = application_update.ApplicationUpdate(state, app, request_restart=None)
    download = lambda *a, **kw: io.BytesIO(package.read_bytes())
    stage = qu.stage_if_newer
    monkeypatch.setattr(qu, 'stage_if_newer', lambda s, a, **kw: stage(s, a, opener=download, **kw))
    def settled():
        while owner._worker is not None and owner._worker.is_alive():
            owner._worker.join()
    owner.check()
    settled()
    assert owner.status()['hotfix_available'] is True and owner.status()['hotfix_number'] == 0
    application_update.application_update_action(SimpleNamespace(application_update=owner), {'action': 'install_hotfix'})
    settled()
    assert owner.status()['hotfix_available'] is False and owner.status()['hotfix_number'] == 1
    assert qu.hotfix_bytes(state, app, NAME) == b'new'


def test_an_open_window_keeps_its_files_after_undo(tmp_path, fixture_app, signing_identity):
    app, state = fixture_app
    selected = admit(app, state, signed_package(tmp_path, signing_identity))
    assert qu.hotfix_bytes(state, app, NAME, generation=selected['generation']) == b'new'
    qu.hotfix_boot(state, app, action='rollback')
    assert qu.hotfix_bytes(state, app, NAME, generation=selected['generation']) == b'new'
    assert qu.hotfix_bytes(state, app, NAME) == b'old'


def test_undo_during_a_check_changes_nothing_and_says_so(tmp_path, fixture_app, signing_identity):
    app, state = fixture_app
    admit(app, state, signed_package(tmp_path, signing_identity))
    owner = application_update.ApplicationUpdate(state, app, request_restart=None)
    with qu._locked(state):
        with pytest.raises(ValueError, match='again'):
            owner.undo_hotfix()
    assert qu.hotfix_status(state, app)['hotfix_number'] == 1
    owner.undo_hotfix()
    assert qu.hotfix_status(state, app)['hotfix_number'] == 0


def test_the_window_pulse_never_rereads_every_fix_file(tmp_path, fixture_app, signing_identity, monkeypatch):
    """Measured on a busy PC: 8 s per status with 20 files, on the window's own thread, for as long as a fix was in."""
    app, state = fixture_app
    admit(app, state, signed_package(tmp_path, signing_identity))
    assert not qu.hotfix_unconfirmed(state)
    qu.hotfix_status(state, app)
    monkeypatch.setattr(security, 'generation', lambda *args: pytest.fail('a status read verified the files again'))
    assert qu.hotfix_status(state, app)['hotfix_number'] == 1
    assert qu.observe_hotfix_window(state, app, ready=True, failed=False)['phase'] == 'confirmed'
