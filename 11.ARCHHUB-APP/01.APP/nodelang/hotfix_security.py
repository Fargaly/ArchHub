"""Admission for the existing updater. No network, signer, environment or development override.

Same-user code execution can replace this verifier or access the OS vault. This
protects the update supply chain and detects folder tampering, not a compromised PC.
"""
import base64
import functools
import hashlib
import io
import json
from pathlib import Path
import re
import stat
from datetime import datetime, timezone
import zipfile

PRODUCT = 'archhub'
# Optional full-release Ed25519 pins; never populated from runtime configuration.
# Production uses the keyless workflow identity below, not a repository secret.
TRUSTED_KEYS = {}
# GitHub's numeric ids: a renamed, transferred or re-created repository of the same name does not match.
RELEASE_IDENTITY = {
    'workflow': 'https://github.com/Fargaly/ArchHub/.github/workflows/release.yml@refs/heads/main',
    'repository': '1230560534', 'owner': '20355933'}
TRUST_ROOT_SHA256 = '6494e21ea73fa7ee769f85f57d5a3e6a08725eae1e38c755fc3517c9e6bc0b66'
_UNSET = object()
_VERIFIED_BUFFERS = {}


def trusted_root_bytes():
    raw = Path(__file__).with_name('hotfix-trust.json').read_bytes()
    if hashlib.sha256(raw).hexdigest() != TRUST_ROOT_SHA256:
        raise ValueError('Installed hotfix trust root changed; nothing applied.')
    return raw


def verify_release_signature(manifest_bytes, signature_bytes):
    """Verify the complete manifest offline against installed release custody."""
    from .quiet_update import _unique_object
    signature = json.loads(signature_bytes, object_pairs_hook=_unique_object)
    if 'key_id' in signature:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        public = TRUSTED_KEYS.get(signature['key_id'])
        if public is None:
            raise ValueError('Hotfix signing identity is not trusted; nothing applied.')
        Ed25519PublicKey.from_public_bytes(public).verify(base64.b64decode(signature['signature'], validate=True), manifest_bytes)
        return
    revision = json.loads(manifest_bytes, object_pairs_hook=_unique_object).get('after_revision')
    if not isinstance(revision, str) or not re.fullmatch('[0-9a-f]{40}', revision):
        raise ValueError('Signed hotfix source revision is required.')
    _verify_workflow_signature(manifest_bytes, signature_bytes, revision)


@functools.lru_cache(maxsize=4)  # the same bytes against the same installed roots: the window pulse asks again and again
def _verify_workflow_signature(raw, bundle, revision):
    """Our release workflow, on main, started by hand on a GitHub-hosted runner, at this exact revision. Offline."""
    try:
        from sigstore.models import Bundle, TrustedRoot
        from sigstore.verify import Verifier
        from sigstore.verify.policy import (AllOf, Identity, GitHubWorkflowTrigger, GitHubWorkflowSHA,
            OIDCRunnerEnvironment, OIDCSourceRepositoryIdentifier, OIDCSourceRepositoryOwnerIdentifier,
            OIDCSourceRepositoryRef)
        from sigstore_models.trustroot.v1 import TrustedRoot as RootDocument
    except ImportError:
        raise ValueError('Bundled hotfix signature verifier is unavailable; nothing applied.') from None
    # Built from the checked buffer: no mutable trust cache, TUF refresh or network.
    root = TrustedRoot(RootDocument.from_json(trusted_root_bytes()))
    policy = AllOf([
        Identity(identity=RELEASE_IDENTITY['workflow'], issuer='https://token.actions.githubusercontent.com'),
        OIDCSourceRepositoryIdentifier(RELEASE_IDENTITY['repository']),
        OIDCSourceRepositoryOwnerIdentifier(RELEASE_IDENTITY['owner']),
        OIDCSourceRepositoryRef('refs/heads/main'),
        OIDCRunnerEnvironment('github-hosted'),
        GitHubWorkflowTrigger('workflow_dispatch'), GitHubWorkflowSHA(revision),
    ])
    Verifier(trusted_root=root).verify_artifact(raw, Bundle.from_json(bundle), policy)


def ledger_path(updates, build):
    """One ledger per installed build: a package names its exact build, so a new full release always starts clean."""
    return Path(updates) / ('hotfix-ledger-%s.dpapi' % hashlib.sha256(build.encode()).hexdigest())


def _anchor(path, value=_UNSET):
    try:
        from keyring.backends.Windows import WinVaultKeyring
        vault = WinVaultKeyring()
        name = hashlib.sha256(str(Path(path).resolve()).casefold().encode()).hexdigest()
        if value is _UNSET:
            return vault.get_password('ArchHub.Hotfix', name)
        vault.set_password('ArchHub.Hotfix', name, value)
        return value
    except Exception:
        raise ValueError('Windows Credential Manager unavailable; hotfix not applied.') from None


def _protect(raw, *, protect):
    from app.secrets_store import _dpapi
    return _dpapi(raw, protect=protect)


def _ledger_digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else 'none'


def ledger(updates, build):
    from .quiet_update import _plain, _unique_object
    path = ledger_path(updates, build)
    _plain(path)
    found = _ledger_digest(path)
    if found not in (_anchor(path) or 'none').split():
        raise ValueError('Hotfix security ledger is missing or changed; installed code retained.')
    if found == 'none':
        return {}
    return json.loads(_protect(path.read_bytes(), protect=False), object_pairs_hook=_unique_object)


def _save_ledger(updates, build, value):
    import os
    import tempfile
    from nodelang.host_addin_retarget import when_free
    path = ledger_path(updates, build)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = _protect(json.dumps(value, sort_keys=True).encode(), protect=True)
    digest = hashlib.sha256(raw).hexdigest()
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        # Power can fail between the file and the vault: until both are written, the old or the new one is valid.
        _anchor(path, _ledger_digest(path) + ' ' + digest)
        when_free(os.replace, temporary, path)
        _anchor(path, digest)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _date(value):
    if not isinstance(value, str):
        raise ValueError('Hotfix creation and expiry are required.')
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        raise ValueError('Invalid hotfix date.') from None
    if result.tzinfo is None:
        raise ValueError('Hotfix dates require a timezone.')
    return result


def verify(raw, build, *, admitted=False):
    """Verify an immutable package buffer; return exactly the bytes permitted to load.

    Expiry limits how long an offer can be taken. An admitted fix keeps working: dropping it on a date, or because
    the PC clock moved, would put the fault it repaired back.
    """
    from .quiet_update import _unique_object, hotfix_path, _INSTALLER_BYTES, _RELEASE_BYTES
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            names = archive.namelist()
            if len(names) != len({name.casefold() for name in names}):
                raise ValueError('Duplicate hotfix archive entry.')
            if sum(info.file_size for info in archive.infolist()) > _INSTALLER_BYTES:
                raise ValueError('Hotfix exceeds the update budget.')
            for info in archive.infolist():
                mode = info.external_attr >> 16
                if stat.S_ISLNK(mode) or stat.S_ISDIR(mode) or info.external_attr & 0x400:
                    raise ValueError('Hotfix links and directories are forbidden.')
            if any(archive.getinfo(name).file_size > _RELEASE_BYTES for name in ('hotfix.json', 'hotfix.sig')):
                raise ValueError('Hotfix manifest exceeds the existing release metadata budget.')
            manifest_bytes = archive.read('hotfix.json')
            verify_release_signature(manifest_bytes, archive.read('hotfix.sig'))
            manifest = json.loads(manifest_bytes, object_pairs_hook=_unique_object)
            clock = datetime.now(timezone.utc)
            created, expiry = _date(manifest.get('created_at')), _date(manifest.get('expires_at'))
            if created >= expiry or not admitted and not created <= clock < expiry:
                raise ValueError('Hotfix is expired or not yet valid.')
            if (manifest.get('product') != PRODUCT or type(manifest.get('format')) is not int or manifest['format'] != 1
                    or not isinstance(manifest.get('build_ids'), list) or any(not isinstance(b, str) for b in manifest['build_ids'])
                    or build not in manifest['build_ids']
                    or type(manifest.get('number')) is not int or manifest['number'] <= 0):
                raise ValueError('Hotfix product, build or sequence is invalid.')
            withdrawn = manifest.get('withdrawn', [])
            if not isinstance(withdrawn, list) or any(type(n) is not int or not 0 < n < manifest['number'] for n in withdrawn):
                raise ValueError('Invalid signed withdrawal list.')
            rows = manifest.get('files')
            if not isinstance(rows, dict) or not rows or len(rows) != len({n.casefold() for n in rows}):
                raise ValueError('Invalid signed file inventory.')
            payload = {}
            for name, row in rows.items():
                hotfix_path(name)
                if not isinstance(row, dict) or set(row) != {'before', 'after'}:
                    raise ValueError('Invalid signed file hashes.')
                for digest in row.values():
                    if digest is not None and (not isinstance(digest, str) or len(digest) != hashlib.sha256().digest_size * 2
                                               or any(c not in '0123456789abcdef' for c in digest)):
                        raise ValueError('Invalid signed file hash.')
                if row['after'] is not None:
                    payload[name] = archive.read(name)
                    if hashlib.sha256(payload[name]).hexdigest() != row['after']:
                        raise ValueError('hotfix after hash mismatch: signed payload changed.')
            if set(names) != {'hotfix.json', 'hotfix.sig', *payload}:
                raise ValueError('Extra, missing or renamed hotfix file.')
            return manifest, payload
    except Exception as error:
        if isinstance(error, ValueError):
            raise
        raise ValueError('Hotfix signature or package verification failed; nothing applied.') from None


def generation(updates, app, identity):
    from .quiet_update import _plain, installed_build_id
    if not isinstance(identity, str) or not re.fullmatch('[0-9a-f]{64}', identity):
        raise ValueError('Invalid signed generation.')
    path = Path(updates) / 'hotfixes' / identity / 'package.zip'
    entries = list(path.parent.rglob('*'))
    _plain(path, *entries)
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != identity:
        raise ValueError('Signed hotfix package changed on disk.')
    build = installed_build_id(app)
    manifest, payload = verify(raw, build, admitted=True)
    if manifest['number'] in ledger(updates, build).get('withdrawn', []):
        raise ValueError('Hotfix was withdrawn; installed code retained.')
    for name, content in payload.items():
        if (path.parent / name).read_bytes() != content:
            raise ValueError('Signed hotfix file changed on disk.')
    expected = {'package.zip', 'files.json', *payload}
    if {entry.relative_to(path.parent).as_posix() for entry in entries if entry.is_file()} != expected:
        raise ValueError('Extra or missing staged hotfix file.')
    inventory = json.loads((path.parent / 'files.json').read_text(encoding='utf-8'))
    if inventory != {name: row['after'] for name, row in manifest['files'].items()}:
        raise ValueError('Staged hotfix inventory changed.')
    _VERIFIED_BUFFERS[(str(Path(updates).absolute()).casefold(), identity)] = (manifest, payload)
    return manifest, payload


def snapshot(updates, app, identity):
    """The bytes this process already verified, or a fresh verification of the updater's own selection.

    A window or a Python process keeps its bytes after an undo, a withdrawal or a newer fix; the next load reselects.
    """
    from .quiet_update import installed_build_id
    value = _VERIFIED_BUFFERS.get((str(Path(updates).absolute()).casefold(), identity))
    if value is not None:
        return value
    state = ledger(updates, installed_build_id(app)).get('state', {})
    if identity not in (state.get('generation'), state.get('previous', {}).get('generation')):
        raise ValueError('Hotfix generation is not selected by the updater.')
    return generation(updates, app, identity)


def refuse_replay(saved, number, package):
    """A number is used once. The same package may finish a swap that was cut off, never return after an undo."""
    maximum = saved.get('maximum', 0)
    if number < maximum or number == maximum and saved.get('state', {}).get('package_sha256') != package:
        raise ValueError('Hotfix sequence refused: repeated or older signed number.')


def commit(updates, app, state, *, manifest=None):
    from .quiet_update import installed_build_id
    build = installed_build_id(app)
    saved = ledger(updates, build)
    old = saved.get('state', {})
    clock = datetime.now(timezone.utc)
    if manifest is not None:
        refuse_replay(saved, manifest['number'], state['package_sha256'])
        if saved.get('admitted_at') and clock < _date(saved['admitted_at']):
            raise ValueError('Hotfix clock rollback detected; nothing applied.')
        saved = {**saved, 'maximum': manifest['number'], 'admitted_at': clock.isoformat(),
                 'withdrawn': sorted(set(saved.get('withdrawn', [])) | set(manifest.get('withdrawn', [])))}
    elif state.get('generation') and state['generation'] != old.get('generation'):
        if state['generation'] != old.get('previous', {}).get('generation'):
            raise ValueError('Hotfix selection change was not authorized by the updater.')
        generation(updates, app, state['generation'])
    if state.get('number', 0) in saved.get('withdrawn', []):
        raise ValueError('Withdrawn hotfix cannot be restored.')
    _save_ledger(updates, build, {**saved, 'state': state})


def checked_state(updates, app, on_disk, *, reread=True):
    """Never trust a selection record or mutable extracted inventory as authority.

    A start and a new window read every file again; a status read may use what this process verified.
    """
    from .quiet_update import installed_build_id
    state = ledger(updates, installed_build_id(app)).get('state', {})
    if on_disk == state and not state.get('generation'):
        return state  # the installed code, chosen by an undo
    for candidate in ([state] if on_disk == state else []) + [state.get('previous', {})]:
        if candidate.get('generation'):
            try:
                (generation if reread else snapshot)(updates, app, candidate['generation'])
                return candidate
            except (OSError, ValueError):
                continue
    return {}


if __name__ == '__main__':
    # Source/full-release preflight checks the embedded public roots without signing.
    from cryptography.x509 import load_der_x509_certificate
    root = json.loads(trusted_root_bytes())
    if not root.get('tlogs') or not root.get('ctlogs') or not root.get('certificateAuthorities'):
        raise SystemExit('Incomplete installed hotfix trust root; nothing published.')
    for authority in root['certificateAuthorities']:
        for certificate in authority['certChain']['certificates']:
            load_der_x509_certificate(base64.b64decode(certificate['rawBytes'], validate=True))
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    for public in TRUSTED_KEYS.values():
        Ed25519PublicKey.from_public_bytes(public)
