"""No personal name or folder in code: the user's name comes from Settings › Account › Display name and personal
folders come from the workspace registry plus the NN.PERSONAL area name, failing safe when the registry is unreadable."""
import json

from nodelang import hook_decision, settings_owner, workshop_live


def _state(tmp_path, settings=None, roots=None):
    state = tmp_path / 'pstate'
    (state / 'settings').mkdir(parents=True)
    if settings is not None:
        (state / 'settings' / 'settings.json').write_text(json.dumps(settings), encoding='utf-8')
    if roots is not None:
        (state / 'settings' / 'workspaces.json').write_text(
            json.dumps({'roots': [{'root_id': 'w%d' % i, 'path': str(p), 'privacy': 'private'} for i, p in enumerate(roots)]}),
            encoding='utf-8')
    return {'ARCHHUB_TEST_STATE_DIR': str(state), 'USERPROFILE': str(tmp_path / 'home'), 'LOCALAPPDATA': str(tmp_path / 'local')}


def test_display_name_is_read_live_with_a_neutral_fallback(tmp_path, monkeypatch):
    env = _state(tmp_path)
    monkeypatch.setenv('ARCHHUB_TEST_STATE_DIR', env['ARCHHUB_TEST_STATE_DIR'])
    assert settings_owner.display_name() == 'You' and workshop_live.FOUNDER == 'You'
    (tmp_path / 'pstate' / 'settings' / 'settings.json').write_text(json.dumps({'profileName': ' Sam '}), encoding='utf-8')
    assert settings_owner.display_name() == 'Sam' and workshop_live.FOUNDER == 'Sam'
    assert {'founder', 'you', 'sam'} <= settings_owner.user_handles()


def test_a_registered_personal_root_stays_denied(tmp_path):
    personal, work = tmp_path / '07.PERSONAL', tmp_path / 'work'
    (personal / 'drawings').mkdir(parents=True)
    (work / 'scratch').mkdir(parents=True)
    env = _state(tmp_path, roots=[personal, work])
    inside = personal / 'drawings' / 'synthetic.dwg'
    assert hook_decision._personal_roots(env) == [personal]
    assert hook_decision._hard_delete(inside, env) is True
    assert hook_decision._delete_path_safe(inside, env) is False
    assert hook_decision._hard_delete(work / 'scratch' / 'old.txt', env) is False


def test_an_unreadable_registry_keeps_the_deny(tmp_path):
    personal = tmp_path / '07.PERSONAL'
    personal.mkdir()
    env = _state(tmp_path)
    (tmp_path / 'pstate' / 'settings' / 'workspaces.json').write_text('{not json', encoding='utf-8')
    (personal / 'a.txt').write_text('his file', encoding='utf-8')
    assert hook_decision._hard_delete(personal / 'a.txt', env) is True
    assert hook_decision._delete_path_safe(personal / 'a.txt', env) is False
    found = hook_decision._founder_targets('Remove-Item -LiteralPath "%s"' % (personal / 'a.txt'), str(tmp_path), env)
    assert [path.name for path in found] == ['a.txt']
