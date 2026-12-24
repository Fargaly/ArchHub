def test_choice_blocks_left_and_older_and_requires_one_explicit_update(tmp_path, owners):
    qu, _ = owners
    app, state = tmp_path / 'app', tmp_path / 'state'
    app.mkdir()
    (app / 'BUILD_ID').write_text('chosen')
    qu.record_version_choice(state, app, {'build_id': 'left', 'built_at': '2026-12-22T00:00:00Z'})
    for build, date in [('left', '2026-12-22T00:00:00Z'), ('earlier', '2026-12-20T00:00:00Z')]:
        assert qu.version_choice_refusal(state, {'build_id': build, 'built_at': date}, automatic=True)
    newer = {'build_id': 'future', 'built_at': '2026-12-24T00:00:00Z'}
    assert not qu.version_choice_refusal(state, newer, automatic=False)
    assert qu.version_choice_refusal(state, newer, automatic=True)
    qu.accept_version_update(state)
    assert not qu.version_choice_refusal(state, newer, automatic=True)

def test_hotfix_for_another_build_is_not_admitted(tmp_path, owners):
    qu, _ = owners
    assert qu.version_choice_refusal(tmp_path, {'build_id': 'future', 'built_at': None}, automatic=True) is None
