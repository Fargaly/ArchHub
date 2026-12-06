"""One account identity (founder 2026-12-06): the account picture comes live from the account owner.

"Why does the account panel show initials instead of the account photo ... why isn't everything
connected and propagated across the whole application?"

settings_owner.read passes the account's Google picture through as profile.picture (every Studio
surface reads it via UI.accountIdentity), keeps it out of the local account file, and drops any
value that is not https on Google's image host (the one host the Studio's img-src admits).
"""
import pytest

from nodelang.settings_owner import AccountFiles, SettingsOwner

PICTURE = 'https://lh3.googleusercontent.com/a/test-avatar=s96-c'


def _owner(tmp_path, picture):
    me = {'user_id': 'u-1', 'email': 'architect@studio.test', 'full_name': 'Test Architect', 'plan': 'solo',
          'picture': picture}

    def cloud(method, route, body=None):
        return {'/v1/me': me, '/v1/companies/mine': {'companies': []}, '/v1/billing/plans': {},
                '/v1/companies/invites/mine': {'invitations': []}}.get(route, {})

    class NoDependencies:
        pass
    return SettingsOwner(AccountFiles(tmp_path / 'account.json'), cloud=cloud, dependencies=NoDependencies())


def test_the_account_picture_reaches_the_profile_and_no_file(tmp_path):
    profile = _owner(tmp_path, PICTURE).read()['profile']
    assert profile['picture'] == PICTURE and profile['name'] == 'Test Architect'
    assert not (tmp_path / 'account.json').exists() or PICTURE not in (tmp_path / 'account.json').read_text()


@pytest.mark.parametrize('bad', ['http://lh3.googleusercontent.com/a/x', 'https://evil.test/a.png',
                                 'javascript:alert(1)', 'https://lh3.googleusercontent.com.evil.test/a', 7])
def test_a_picture_off_googles_image_host_never_reaches_the_studio(tmp_path, bad):
    assert 'picture' not in _owner(tmp_path, bad).read()['profile']


def test_the_studio_admits_only_that_image_host():
    import inspect
    from nodelang import nograph_server
    source = inspect.getsource(nograph_server)
    assert 'https://*.googleusercontent.com; ' in source and 'img-src *' not in source and 'img-src https:' not in source
