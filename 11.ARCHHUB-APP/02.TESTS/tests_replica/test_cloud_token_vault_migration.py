"""Spec §9.3: the cloud bearer lives only in Credential Manager, never in settings.json.

The 2026-05 client wrote it to settings.json as "archhub_cloud_token". These courts run on a
temporary profile with a fake vault; no real profile or real Credential Manager is touched.
"""
import json
import logging
import secrets

import pytest

from app import secrets_store
from nodelang.cloud_signin import write_cloud_session


class _Vault:
    def __init__(self, broken=False, lossy=False):
        self.items, self.broken, self.lossy = {}, broken, lossy

    def set_password(self, service, name, value):
        if self.broken:
            raise OSError("vault refused")
        self.items[(service, name)] = value[:-1] if self.lossy else value

    def get_password(self, service, name):
        return self.items.get((service, name))


@pytest.fixture
def profile(tmp_path, monkeypatch):
    settings = tmp_path / "settings.json"
    monkeypatch.setattr(secrets_store, "SETTINGS_FILE", settings)
    monkeypatch.setattr(secrets_store, "os_store_refused", lambda: False)
    return tmp_path, settings


def _write(settings, token):
    settings.write_text(json.dumps({"theme": "dark", secrets_store.LEGACY_CLOUD_TOKEN: token}), encoding="utf-8")


def test_migration_moves_token_into_vault_and_removes_key(profile, monkeypatch):
    _, settings = profile
    token = "t-" + secrets.token_hex(16)
    _write(settings, token)
    vault = _Vault()
    monkeypatch.setattr(secrets_store, "credential_backend", lambda: vault)

    assert secrets_store.migrate_legacy_cloud_token() is True

    assert vault.get_password(secrets_store.SERVICE, secrets_store.LEGACY_CLOUD_TOKEN) == token
    saved = json.loads(settings.read_text(encoding="utf-8"))
    assert secrets_store.LEGACY_CLOUD_TOKEN not in saved and saved["theme"] == "dark"
    assert token not in settings.read_text(encoding="utf-8")
    assert secrets_store.migrate_legacy_cloud_token() is False  # once only


@pytest.mark.parametrize("vault", [None, _Vault(broken=True), _Vault(lossy=True)],
                         ids=["no-vault", "vault-refuses", "read-back-differs"])
def test_vault_failure_keeps_token_and_logs_no_value(profile, monkeypatch, caplog, vault):
    _, settings = profile
    token = "t-" + secrets.token_hex(16)
    _write(settings, token)
    before = settings.read_bytes()
    monkeypatch.setattr(secrets_store, "credential_backend", lambda: vault)

    with caplog.at_level(logging.WARNING):
        assert secrets_store.migrate_legacy_cloud_token() is False

    assert settings.read_bytes() == before
    assert "Legacy cloud token left in settings.json" in caplog.text
    assert token not in caplog.text and token[-8:] not in caplog.text


def test_fresh_sign_in_writes_token_to_no_file(profile, monkeypatch):
    root, settings = profile
    monkeypatch.setattr(secrets_store, "os_store_refused", lambda: True)  # memory vault for the session
    settings.write_text("{}", encoding="utf-8")
    token = "t-" + secrets.token_hex(16)

    write_cloud_session(root / "brain" / "cloud.json", {"token": token, "email": "user@example.test"})
    with pytest.raises(ValueError):
        secrets_store.save_setting(secrets_store.LEGACY_CLOUD_TOKEN, token)

    for path in root.rglob("*"):
        if path.is_file():
            assert token.encode() not in path.read_bytes(), path.name
