"""Production release enrollment uses public infrastructure, never a private key file."""
import json
from pathlib import Path
import subprocess
import sys

import pytest
from nodelang import hotfix_security as security, quiet_update as qu
from test_signed_hotfix import signed_package


def test_production_release_preflight_needs_no_manual_key_enrollment():
    result = subprocess.run([sys.executable, '-B', security.__file__], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_changed_local_trust_roots_are_refused(tmp_path, monkeypatch):
    raw = security.trusted_root_bytes()
    assert json.loads(raw)['certificateAuthorities']
    verifier = tmp_path / 'hotfix_security.py'
    monkeypatch.setattr(security, '__file__', str(verifier))
    (tmp_path / 'hotfix-trust.json').write_bytes(raw + b' ')
    with pytest.raises(ValueError, match='trust root'):
        security.trusted_root_bytes()


def test_keyless_verifier_requires_the_bundled_library_without_downloading(monkeypatch):
    import builtins
    original = builtins.__import__
    def unavailable(name, *args, **kwargs):
        if name == 'sigstore' or name.startswith('sigstore.'):
            raise ImportError('disposable missing dependency')
        return original(name, *args, **kwargs)
    monkeypatch.setattr(builtins, '__import__', unavailable)
    with pytest.raises(ValueError, match='verifier is unavailable'):
        security.verify_release_signature(b'{"after_revision":"%s"}' % (b'0' * 40), b'{"mediaType":"application/vnd.dev.sigstore.bundle.v0.3+json"}')


FIXTURES = Path(__file__).with_name('fixtures')
# A genuine public Sigstore bundle by another repository's GitHub workflow (sigstore-conformance, Apache-2.0). Its
# certificate has the same shape as ours: started by hand, on main, on a GitHub-hosted runner.
OTHER = {'workflow': 'https://github.com/sigstore-conformance/extremely-dangerous-public-oidc-beacon/.github/workflows/'
                     'extremely-dangerous-oidc-beacon.yml@refs/heads/main', 'repository': '632596897', 'owner': '131804563'}
REVISION = 'c7b3dfb335f051e1c86bda4c716fac97df62ad81'


@pytest.fixture
def genuine(monkeypatch):
    pytest.importorskip('sigstore', reason='the real verifier is not installed in this environment')
    import socket
    def network(*args, **kwargs):
        raise AssertionError('verification must stay offline')
    monkeypatch.setattr(socket.socket, 'connect', network)
    monkeypatch.setattr(socket, 'getaddrinfo', network)
    return (FIXTURES / 'sigstore-artifact.txt').read_bytes(), (FIXTURES / 'sigstore-other-workflow.json').read_bytes()


def test_a_genuine_signature_of_another_workflow_is_refused(genuine):
    from sigstore.errors import VerificationError
    with pytest.raises(VerificationError, match='SAN'):
        security._verify_workflow_signature(*genuine, REVISION)


def test_the_same_checks_accept_the_workflow_they_name(genuine, monkeypatch):
    monkeypatch.setattr(security, 'RELEASE_IDENTITY', OTHER)
    security._verify_workflow_signature.__wrapped__(*genuine, REVISION)


@pytest.mark.parametrize('wrong', ['workflow', 'branch', 'repository', 'owner', 'revision', 'artifact', 'signature'])
def test_one_wrong_fact_refuses_a_genuine_signature(genuine, monkeypatch, wrong):
    from sigstore.errors import VerificationError
    raw, bundle = genuine
    identity = {**OTHER, **{'workflow': {'workflow': OTHER['workflow'].replace('beacon.yml', 'other.yml')},
                            'branch': {'workflow': OTHER['workflow'].replace('heads/main', 'heads/fix')},
                            'repository': {'repository': '1'}, 'owner': {'owner': '1'}}.get(wrong, {})}
    monkeypatch.setattr(security, 'RELEASE_IDENTITY', identity)
    if wrong == 'artifact':
        raw += b' '
    if wrong == 'signature':
        value = json.loads(bundle)
        signature = value['messageSignature']['signature']
        value['messageSignature']['signature'] = signature[:10] + ('A' if signature[10] != 'A' else 'B') + signature[11:]
        bundle = json.dumps(value).encode()
    with pytest.raises(VerificationError):
        security._verify_workflow_signature.__wrapped__(raw, bundle, REVISION[::-1] if wrong == 'revision' else REVISION)


@pytest.mark.parametrize('library', ['present', 'missing'])
def test_a_package_signed_by_another_workflow_changes_nothing_and_the_app_goes_on(tmp_path, fixture_app, signing_identity,
                                                                                  monkeypatch, library):
    """The whole admission path with the production trust: no local key, the bundle format our workflow writes."""
    app, state = fixture_app
    if library == 'present':
        pytest.importorskip('sigstore', reason='the real verifier is not installed in this environment')
    else:
        for name in ('sigstore', 'sigstore.models'):
            monkeypatch.setitem(sys.modules, name, None)
    bundle = (FIXTURES / 'sigstore-other-workflow.json').read_bytes()
    package = signed_package(tmp_path, signing_identity, edits={'after_revision': REVISION},
                             tamper=lambda entries: entries.update({'hotfix.sig': bundle}))
    monkeypatch.setattr(security, 'TRUSTED_KEYS', {})
    with pytest.raises(ValueError, match='nothing applied'):
        qu.apply_hotfix_package(state / 'updates', app, package)
    qu.hotfix_boot(state, app)
    assert qu.hotfix_bytes(state, app, 'nodelang/example.py') == b'old'
    assert not (state / 'updates/hotfix.json').exists()
