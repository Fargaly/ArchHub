import hashlib
import io
import json
from datetime import datetime, timezone
import pytest


def test_published_rollback_verifies_asset_and_keeps_the_left_build(tmp_path, owners, monkeypatch):
    qu, _ = owners
    app, state = tmp_path / 'app', tmp_path / 'state'
    app.mkdir()
    (app / 'BUILD_ID').write_text('left')
    payload = b'published setup fixture'
    record = {'build_id': 'chosen', 'built_at': '2026-12-07T00:00:00Z',
              'asset_name': qu.ASSET_NAME, 'asset_sha256': hashlib.sha256(payload).hexdigest(),
              'asset_bytes': len(payload)}
    monkeypatch.setattr(qu, '_installed_build_time', lambda *args: datetime(2026, 12, 22, tzinfo=timezone.utc))
    def opener(request, **options):
        return io.BytesIO(json.dumps(record).encode() if request.full_url.endswith('release.json') else payload)
    result = qu.stage_chosen_release(state, app, 'chosen', opener)
    assert result['staged'] and result['deliberate_rollback']
    assert (state / 'updates' / qu.ASSET_NAME).read_bytes() == payload
    assert qu.version_choice(state)['left_build'] == 'left'
    def no_feed(*args, **kwargs):
        pytest.fail('automatic check must preserve the explicit staged selection')
    assert qu.stage_if_newer(state, app, opener=no_feed)['build_id'] == 'chosen'
    refusal = qu.apply_staged(state, app, automatic=True, expect=('different', '0' * 64))
    assert not refusal['applied']


def test_failed_published_hash_does_not_change_choice_or_installed_files(tmp_path, owners, monkeypatch):
    qu, _ = owners
    app, state = tmp_path / 'app', tmp_path / 'state'
    app.mkdir()
    (app / 'BUILD_ID').write_text('left')
    monkeypatch.setattr(qu, '_installed_build_time', lambda *args: datetime(2026, 12, 22, tzinfo=timezone.utc))
    record = {'build_id': 'chosen', 'built_at': '2026-12-07T00:00:00Z', 'asset_name': qu.ASSET_NAME,
              'asset_sha256': '0' * 64, 'asset_bytes': 8}
    def opener(request, **options):
        return io.BytesIO(json.dumps(record).encode() if request.full_url.endswith('release.json') else b'tampered')
    with pytest.raises(ValueError):
        qu.stage_chosen_release(state, app, 'chosen', opener)
    assert not qu.version_choice(state)
    assert (app / 'BUILD_ID').read_text() == 'left'


def test_version_picker_follows_official_pagination(tmp_path, owners, monkeypatch):
    qu, _ = owners
    app = tmp_path / 'app'
    app.mkdir()
    (app / 'BUILD_ID').write_text('current')
    monkeypatch.setattr(qu, '_installed_build_time', lambda *args: datetime(2026, 12, 22, tzinfo=timezone.utc))
    def release(build):
        return {'tag_name': 'build-' + build, 'body': 'BUILD_ID: ' + build + '\nBUILT_AT: 2026-12-07T00:00:00Z\nSHA256 ' + qu.ASSET_NAME + ': ' + 'a' * 64,
                'assets': [{'name': qu.ASSET_NAME, 'browser_download_url': 'https://github.com/Fargaly/ArchHub/releases/download/build-' + build + '/' + qu.ASSET_NAME}]}
    reads = []
    class Response(io.BytesIO):
        pass
    def opener(request, **options):
        reads.append(request.full_url)
        response = Response(json.dumps([release('first' if len(reads) == 1 else 'second')]).encode())
        response.headers = {'Link': '<' + qu.RELEASE_LIST_API + '&page=2>; rel="next"'} if len(reads) == 1 else {}
        return response
    assert [row['build_id'] for row in qu.published_previous_versions(app, opener)] == ['first', 'second']
    assert len(reads) == 2


def test_reinstall_does_not_accept_automatic_updates(tmp_path, owners, monkeypatch):
    qu, _ = owners
    from nodelang.application_update import ApplicationUpdate
    app, state = tmp_path / 'app', tmp_path / 'state'
    app.mkdir()
    (app / 'BUILD_ID').write_text('chosen')
    qu.record_version_choice(state, app, {'build_id': 'left', 'built_at': '2026-12-22T00:00:00Z'})
    monkeypatch.setattr(qu, 'staged_update', lambda *args: {'staged': True, 'status': 'staged', 'build_id': 'chosen', 'repair': True})
    owner = ApplicationUpdate(state, app, request_restart=lambda: None, initial_stage={'staged': False}, first_boot=True)
    owner.reload()
    assert qu.version_choice(state)['manual_update_required'] is True
