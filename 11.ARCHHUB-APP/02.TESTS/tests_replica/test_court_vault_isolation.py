"""Court entrypoints must use disposable credentials, including direct backend calls."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / '03.TOOLS/tools/real_app_check/real_app_check.py'


def test_profile_mode_refuses_the_real_state_before_opening_a_store(monkeypatch):
    import winreg
    from app import secrets_store as store
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Volatile Environment') as key:
        real = Path(winreg.QueryValueEx(key, 'LOCALAPPDATA')[0]) / 'ArchHub'
    monkeypatch.setenv('ARCHHUB_TEST_SECRET_STORE', 'profile')
    monkeypatch.setenv('ARCHHUB_TEST_STATE_DIR', str(real))
    monkeypatch.setattr(store, 'APP_DIR', real)
    with pytest.raises(RuntimeError, match='real profile'):
        store.credential_backend()


def _rig():
    spec = importlib.util.spec_from_file_location('vault_isolation_rig', TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_direct_backend_uses_the_existing_memory_store(monkeypatch):
    from app import secrets_store as store
    attempts = []

    def forbidden(*args, **kwargs):
        attempts.append(True)
        raise AssertionError('court reached OS keyring')

    monkeypatch.setenv('ARCHHUB_TEST_SECRET_STORE', 'memory')
    monkeypatch.setattr('keyring.get_keyring', forbidden)
    before = dict(store._MEMORY_KEYS)
    try:
        backend = store.credential_backend()
        backend.set_password(store.SERVICE, 'court-vault-probe', 'synthetic')
        assert store.load_credential('court-vault-probe') == 'synthetic'
        backend.delete_password(store.SERVICE, 'court-vault-probe')
        assert store.load_credential('court-vault-probe') is None
        assert attempts == []
    finally:
        store._MEMORY_KEYS.clear()
        store._MEMORY_KEYS.update(before)


def test_real_app_credentials_survive_a_child_without_reaching_os_keyring(tmp_path):
    env = _rig().isolated_env({}, tmp_path / 'qa')
    env['SystemRoot'] = os.environ.get('SystemRoot', r'C:\Windows')
    program = r'''
import importlib.util, json, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import keyring
attempts = []
def forbidden(*args, **kwargs):
    attempts.append(True)
    raise AssertionError('isolated app reached OS keyring')
keyring.get_keyring = forbidden
keyring.get_password = forbidden
keyring.set_password = forbidden
keyring.delete_password = forbidden
from app import secrets_store as store
if sys.argv[2] == 'save':
    store.credential_backend().set_password(store.SERVICE, 'court-vault-probe', 'synthetic')
    store.save_session_secret('archhub-account-session:v1:' + 'a' * 64, 'synthetic-session')
    assert store.mutate_credential('court-vault-probe', lambda entries: entries.update(
        {'court-vault-probe': 'synthetic-updated'}) or True)
else:
    assert store.load_credential('court-vault-probe') == 'synthetic-updated'
    assert store.load_session_secret('archhub-account-session:v1:' + 'a' * 64) == 'synthetic-session'
    store.credential_backend().delete_password(store.SERVICE, 'court-vault-probe')
    assert store.load_credential('court-vault-probe') is None
assert attempts == [], attempts
print(json.dumps({'os_keyring_attempts': len(attempts)}))
'''
    for action in ('save', 'read'):
        done = subprocess.run([sys.executable, '-B', '-c', program, str(ROOT / '01.APP'), action],
                              env=env, capture_output=True, text=True, timeout=45)
        assert done.returncode == 0, done.stdout + done.stderr
        assert json.loads(done.stdout.strip().splitlines()[-1]) == {'os_keyring_attempts': 0}
    encrypted = Path(env['ARCHHUB_TEST_STATE_DIR']) / 'secrets.dat'
    assert encrypted.read_bytes().startswith(b'ARCHHUB-DPAPI-1:')
    assert b'synthetic' not in encrypted.read_bytes()
