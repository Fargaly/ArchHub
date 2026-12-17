"""Secure storage for API keys and small settings."""
from __future__ import annotations
import base64, hashlib, importlib.util, json, os, re, tempfile, threading
from contextlib import contextmanager, ExitStack
from pathlib import Path

SERVICE = "ArchHub"
from nodelang.user_paths import state_directory
APP_DIR = state_directory()
SECRETS_FILE = APP_DIR / "secrets.dat"
SETTINGS_FILE = APP_DIR / "settings.json"
# Serialize this application's read-modify-write operations. Atomic replacement
# protects file contents, but alone cannot prevent two callbacks losing updates.
# Writers of secrets.dat also hold its cross-process named mutex
# (credential_lock.py beside this file) and refuse an observed outside change.
_SAVE_LOCK = threading.RLock()
_UNCHECKED = object()
_CREDENTIAL_LOCK_MODULE = None
# Legacy pad: only ever used to READ a file written before the DPAPI
# migration below; nothing is written with it any more.
_PAD = b"ArchHub-fallback-not-secure-use-keyring"
_DPAPI_MARK = b"ARCHHUB-DPAPI-1:"
_DPAPI_ENTROPY = b"ArchHub secrets.dat"
# Courts set ARCHHUB_TEST_SECRET_STORE=memory (tests_replica/conftest.py). That
# process, any copy of this file it loads by path, and every child it starts keep
# keys in this dict and never reach keyring, secrets.dat, an alias resolver or
# settings.json's provider index.
TEST_STORE_ENV = "ARCHHUB_TEST_SECRET_STORE"
_MEMORY_KEYS: dict = {}


def os_store_refused() -> bool:
    """True when this process must keep keys in memory, never in the OS store.

    Only a court may ask for that: pytest sets PYTEST_VERSION for its process
    and the children it starts. The variable anywhere else is refused, so a
    stray setting can never switch a real install to keys that vanish.
    """
    if os.environ.get(TEST_STORE_ENV) != "memory":
        return False
    if not os.environ.get("PYTEST_VERSION"):
        raise RuntimeError("ARCHHUB_TEST_SECRET_STORE=memory is for courts only; unset it")
    return True


def _dpapi(data: bytes, *, protect: bool) -> bytes:
    """Windows DPAPI bound to the current user; the OS holds the key."""
    import ctypes
    from ctypes import wintypes

    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def _blob(raw: bytes) -> _Blob:
        buf = ctypes.create_string_buffer(raw, len(raw))
        return _Blob(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    inp, ent, out = _blob(data), _blob(_DPAPI_ENTROPY), _Blob()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    if not fn(ctypes.byref(inp), None, ctypes.byref(ent), None, None, 0, ctypes.byref(out)):
        raise OSError("DPAPI refused (%s)" % ("protect" if protect else "unprotect"))
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)

def _court_store():
    if os_store_refused():
        return 'memory'
    if os.environ.get(TEST_STORE_ENV) != 'profile':
        return None
    state = os.environ.get('ARCHHUB_TEST_STATE_DIR', '')
    if not state or not Path(state).is_absolute() or APP_DIR.resolve() != Path(state).resolve():
        raise RuntimeError('profile credential store requires its isolated test state')
    if os.name == 'nt':
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Volatile Environment') as key:
            real = Path(winreg.QueryValueEx(key, 'LOCALAPPDATA')[0]) / 'ArchHub'
        if Path(state).resolve().is_relative_to(real.resolve()):
            raise RuntimeError('court credential store refuses the real profile')
    return 'profile'


class _CourtKeyring:
    """Adapt the existing court memory/DPAPI file stores for direct backend callers."""

    def __init__(self, mode):
        self.mode = mode

    def get_password(self, service, name):
        if service != SERVICE:
            raise ValueError('court credential service is not ArchHub')
        return _MEMORY_KEYS.get(name) if self.mode == 'memory' else _file_load(name)

    def set_password(self, service, name, value):
        self.get_password(service, name)
        if self.mode == 'memory':
            _MEMORY_KEYS[name] = value
        else:
            _file_save(name, value)

    def delete_password(self, service, name):
        self.get_password(service, name)
        if self.mode == 'memory':
            _MEMORY_KEYS.pop(name, None)
        else:
            _file_delete(name)


def _try_keyring():
    if _court_store():
        return None
    try:
        import keyring; return keyring
    except Exception:
        return None

def _xor(data: bytes) -> bytes:
    return bytes(b ^ _PAD[i % len(_PAD)] for i, b in enumerate(data))

def _read_file_state() -> tuple[bytes | None, dict]:
    """The exact bytes read and their entries; (None, {}) when no store exists."""
    if not SECRETS_FILE.exists(): return None, {}
    try:
        raw = SECRETS_FILE.read_bytes()
        if raw.startswith(_DPAPI_MARK):
            data = json.loads(_dpapi(base64.b64decode(raw[len(_DPAPI_MARK):], validate=True), protect=False).decode("utf-8"))
        else:
            # Pre-migration file: rewritten protected only after a successful read.
            data = json.loads(_xor(base64.b64decode(raw, validate=True)).decode("utf-8"))
        if type(data) is not dict:
            raise ValueError("invalid credential entries")
        return raw, data
    except Exception:
        # An unreadable existing store is not an empty store. Refuse saves and
        # deletes instead of replacing other providers' protected credentials.
        raise OSError("protected credential store is unreadable") from None


def _read_file() -> dict:
    return _read_file_state()[1]

def _replace_bytes(path: Path, payload: bytes, expected=_UNCHECKED) -> None:
    """Flush a sibling file before replacement; never truncate the saved value.

    With expected bytes (None when no file was read), replacement is refused if
    the file changed since that read; the other writer's file is left intact.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix="." + path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        if expected is not _UNCHECKED and (path.read_bytes() if path.exists() else None) != expected:
            raise OSError("protected credential store changed; it was not replaced")
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _write_file(data: dict, expected=_UNCHECKED) -> None:
    """Written with the user's DPAPI key; the hardcoded pad is never written again."""
    if os.name != "nt":
        raise OSError("the file fallback protects secrets with Windows DPAPI only; use keyring")
    payload = _DPAPI_MARK + base64.b64encode(_dpapi(json.dumps(data).encode("utf-8"), protect=True))
    _replace_bytes(SECRETS_FILE, payload, expected)





def _read_settings() -> dict:
    from nodelang.nograph_server import JsonFile
    try:
        data = JsonFile(SETTINGS_FILE, {}).read()
    except (OSError, ValueError) as error:
        raise OSError('saved settings are unreadable; existing file preserved') from error
    if type(data) is not dict:
        raise OSError('saved settings are unreadable; existing file preserved')
    return data


def save_setting(key: str, value) -> None:
    from nodelang.nograph_server import JsonFile
    with _SAVE_LOCK:
        owner = JsonFile(SETTINGS_FILE, {})
        # Only the new entry is checked: a legacy key still awaiting migration must not block other saves.
        owner.write({**_read_settings(), **_safe_settings({key: value})})


def load_setting(key: str):
    return _read_settings().get(key)


# The 2026-05 cloud client kept its bearer in plain settings.json under this key (Spec §9.3).
LEGACY_CLOUD_TOKEN = "archhub_cloud_token"


def migrate_legacy_cloud_token() -> bool:
    """Move a plain settings.json cloud bearer into Credential Manager once; never lose it.

    The key leaves settings.json only after the vault read-back matches. Any failure keeps
    the file unchanged and logs a warning that names no value. True when the key was removed.
    """
    import logging
    from nodelang.nograph_server import JsonFile
    with _SAVE_LOCK:
        try:
            settings = _read_settings()
        except OSError:
            return False
        if LEGACY_CLOUD_TOKEN not in settings:
            return False
        value = settings[LEGACY_CLOUD_TOKEN]
        if isinstance(value, str) and value:
            try:
                if os_store_refused():
                    _MEMORY_KEYS[LEGACY_CLOUD_TOKEN] = value
                    confirmed = _MEMORY_KEYS.get(LEGACY_CLOUD_TOKEN)
                else:
                    kr = credential_backend()
                    if kr is None:
                        raise OSError("Windows Credential Manager is unavailable")
                    kr.set_password(SERVICE, LEGACY_CLOUD_TOKEN, value)
                    confirmed = kr.get_password(SERVICE, LEGACY_CLOUD_TOKEN)
                if confirmed != value:
                    raise OSError("Credential Manager read-back did not match")
            except Exception as error:  # noqa: BLE001 - any vault failure keeps the file as it is
                logging.getLogger(__name__).warning(
                    "Legacy cloud token left in settings.json: Credential Manager save not confirmed (%s)",
                    type(error).__name__)
                return False
        JsonFile(SETTINGS_FILE, {}).update({}, remove=(LEGACY_CLOUD_TOKEN,))
        return True


def _updated_provider_index(provider: str, *, remove=False) -> list[str]:
    if type(provider) is not str or not provider:
        raise ValueError("provider name must be a nonempty string")
    saved = load_setting("known_providers")
    if saved is None:
        saved = []
    if type(saved) is not list or any(type(item) is not str or not item for item in saved):
        raise OSError("saved provider index is unreadable; existing credentials preserved")
    known = set(saved)
    if remove:
        known.discard(provider)
    else:
        known.add(provider)
    return sorted(known)


def _track_provider(provider: str) -> None:
    with _SAVE_LOCK:
        save_setting("known_providers", _updated_provider_index(provider))

def _exclusive_secrets_file():
    """Cross-process exclusion for secrets.dat through credential_lock.py beside this file."""
    global _CREDENTIAL_LOCK_MODULE
    with _SAVE_LOCK:
        if _CREDENTIAL_LOCK_MODULE is None:
            spec = importlib.util.spec_from_file_location(
                "_archhub_credential_lock", Path(__file__).resolve().with_name("credential_lock.py"))
            if spec is None or spec.loader is None:
                raise OSError("credential file lock is unavailable")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            _CREDENTIAL_LOCK_MODULE = module
    return _CREDENTIAL_LOCK_MODULE.exclusive(SECRETS_FILE)

def _file_save(provider: str, value: str) -> None:
    with _SAVE_LOCK, _exclusive_secrets_file():
        raw, data = _read_file_state()
        known = _updated_provider_index(provider)
        data[provider] = value; _write_file(data, expected=raw)
        save_setting("known_providers", known)

def _file_load(provider: str) -> str | None:
    return _read_file().get(provider)

def _file_delete(provider: str) -> None:
    with _SAVE_LOCK, _exclusive_secrets_file():
        raw, data = _read_file_state()
        known = _updated_provider_index(provider, remove=True)
        data.pop(provider, None); _write_file(data, expected=raw)
        save_setting("known_providers", known)


def credential_names() -> list[str]:
    """Names only, from the existing Settings index; never enumerate the vault."""
    if os_store_refused():
        return sorted(_MEMORY_KEYS)
    names = load_setting("known_providers") or []
    if (type(names) is not list or len(names) > 4096 or any(
            type(name) is not str or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,255}", name)
            for name in names)):
        raise OSError("known_providers index is unreadable")
    return sorted(set(names))


def credential_backend():
    """Accept only the app's Windows OS vault, never a plaintext keyring plugin."""
    if mode := _court_store():
        return _CourtKeyring(mode)
    kr = _try_keyring()
    if kr is not None:
        from keyring.backends.Windows import WinVaultKeyring
        if type(kr.get_keyring()) is not WinVaultKeyring:
            raise OSError("Windows Credential Manager is unavailable")
    return kr


def load_credential(name: str) -> str | None:
    """Read one named OS item, with no aliases, environment or metadata fragments."""
    if type(name) is not str or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,255}", name):
        raise ValueError("invalid credential name")
    if os_store_refused():
        return _MEMORY_KEYS.get(name)
    kr = credential_backend()
    return kr.get_password(SERVICE, name) if kr is not None else None


@contextmanager
def _archive_file(path, *, create=False):
    """Hold one plain Windows file against replacement; delete by its held handle."""
    import ctypes
    import msvcrt
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
        wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    kernel.GetFileInformationByHandleEx.argtypes = (wintypes.HANDLE, ctypes.c_int,
        wintypes.LPVOID, wintypes.DWORD)
    kernel.GetFileInformationByHandleEx.restype = wintypes.BOOL
    kernel.SetFileInformationByHandle.argtypes = (wintypes.HANDLE, ctypes.c_int,
        wintypes.LPVOID, wintypes.DWORD)
    kernel.SetFileInformationByHandle.restype = wintypes.BOOL
    # READ + DELETE, optional WRITE; no sharing, CREATE_NEW/OPEN_EXISTING, OPEN_REPARSE_POINT.
    handle = kernel.CreateFileW(str(path), 0x80010000 | (0x40000000 if create else 0),
        0, None, 1 if create else 3, 0x00200000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    def remove():
        disposition = ctypes.c_ubyte(1)
        if not kernel.SetFileInformationByHandle(handle, 4, ctypes.byref(disposition),
                                                ctypes.sizeof(disposition)):
            raise ctypes.WinError(ctypes.get_last_error())
    stream = descriptor = None
    yielded = False
    try:
        attributes = (wintypes.DWORD * 2)()
        if not kernel.GetFileInformationByHandleEx(handle, 9, attributes, ctypes.sizeof(attributes)):
            raise ctypes.WinError(ctypes.get_last_error())
        if attributes[0] & 0x400:
            raise OSError('secrets.dat archive file is a reparse point; original preserved')
        descriptor = msvcrt.open_osfhandle(handle, os.O_BINARY | (os.O_RDWR if create else os.O_RDONLY))
        stream = os.fdopen(descriptor, 'r+b' if create else 'rb')
        yielded = True
        yield stream, remove
    finally:
        try:
            if create and not yielded:
                remove()
        finally:
            if stream is not None:
                stream.close()
            elif descriptor is not None:
                os.close(descriptor)
            else:
                kernel.CloseHandle(handle)


def archive_legacy_credentials() -> None:
    """Archive non-DPAPI bytes once into the managed Backups destination."""
    from nodelang.model_router import _credential_file_bytes
    if os_store_refused():
        return
    if os.name != 'nt':
        raise OSError("legacy credential archival requires Windows")
    with _SAVE_LOCK, _exclusive_secrets_file():
        raw = _credential_file_bytes(SECRETS_FILE)
        if raw is None or raw.startswith(_DPAPI_MARK):
            return
        digest = hashlib.sha256(raw).hexdigest()
        directory = _local_backup_directory()
        archive = directory / ('secrets-legacy-' + digest + '.dat')
        receipt = archive.with_suffix('.sha256')
        # Validate every ancestor before mkdir or any archive/receipt write.
        existing = _credential_file_bytes(archive)
        previous_receipt = _credential_file_bytes(receipt)
        if existing is not None or previous_receipt is not None:
            raise OSError("secrets.dat archive already exists; original preserved")
        directory.mkdir(parents=True, exist_ok=True)
        with _archive_file(SECRETS_FILE) as (source, remove_source), ExitStack() as files:
            if source.read(len(raw) + 1) != raw:
                raise OSError("secrets.dat changed; original preserved")
            created = []
            try:
                # Exclusive copies work across volumes; keep all handles through confirmation.
                for target, payload in ((archive, raw), (receipt, (digest + "\n").encode('ascii'))):
                    stream, remove = files.enter_context(_archive_file(target, create=True))
                    created.append(remove)
                    stream.write(payload)
                    stream.flush()
                    os.fsync(stream.fileno())
                    stream.seek(0)
                    if stream.read(len(payload) + 1) != payload:
                        raise OSError("secrets.dat archive could not be confirmed; original preserved")
                remove_source()
            except Exception:
                for remove in reversed(created):
                    remove()
                raise


def mutate_credential(name, mutate, *, before_replace=None, unconfirmed="save_unconfirmed"):
    """Mutate one OS item and its existing names index; preserve legacy peers."""
    from nodelang.model_router import ProviderCredentialError
    with _SAVE_LOCK, _exclusive_secrets_file():
        kr = credential_backend()
        if kr is None:
            raise OSError("Windows Credential Manager is unavailable")
        if before_replace is not None:
            before_replace()
        archive_legacy_credentials()
        # A court backend already owns this same file; it has no second legacy store to drain.
        raw, legacy = (None, {}) if isinstance(kr, _CourtKeyring) else _read_file_state()
        current = kr.get_password(SERVICE, name)
        previous = current if current is not None else legacy.get(name)
        entries = {} if previous is None else {name: previous}
        if not mutate(entries):
            return False
        if set(entries) - {name}:
            raise ValueError("credential mutation changed another item")
        value = entries.get(name)
        known = _updated_provider_index(name, remove=value is None)
        if before_replace is not None:
            before_replace()
        # Register before adding: a failed write remains a named, repairable item.
        if value is not None:
            save_setting("known_providers", known)
        if kr.get_password(SERVICE, name) != current:
            raise ProviderCredentialError("secure_store_changed")
        if before_replace is not None:
            before_replace()
        if value is None:
            if current is not None:
                kr.delete_password(SERVICE, name)
        else:
            kr.set_password(SERVICE, name, value)
        if kr.get_password(SERVICE, name) != value:
            raise ProviderCredentialError(unconfirmed)
        if name in legacy:
            del legacy[name]
            _write_file(legacy, expected=raw)
        if value is None:
            save_setting("known_providers", known)
        return True


def _session_secret(reference: str, value=_UNCHECKED):
    """One session backend, fresh reads and the existing cross-process lock."""
    prefixes = ("archhub-account-session:v1:", "archhub-account-session:v0:")
    suffix = next((reference[len(prefix):] for prefix in prefixes
                   if isinstance(reference, str) and reference.startswith(prefix)), "")
    if len(suffix) != 64 or any(character not in "0123456789abcdef" for character in suffix):
        raise ValueError("invalid account session reference")
    with _SAVE_LOCK:
        if os_store_refused():
            if value is _UNCHECKED:
                return _MEMORY_KEYS.get(reference)
            if value is None:
                _MEMORY_KEYS.pop(reference, None)
            else:
                _MEMORY_KEYS[reference] = value
            return value
        keyring = _try_keyring()
        backend = None
        if keyring is not None:
            from keyring.backends.Windows import WinVaultKeyring
            backend = keyring.get_keyring()
            if type(backend) is not WinVaultKeyring:
                raise OSError("account session requires Windows Credential Manager")
        if backend is not None and value is _UNCHECKED:
            current = backend.get_password(SERVICE, reference)
            if current is not None:
                return current
        with _exclusive_secrets_file():
            raw, cached = _read_file_state()
            if backend is None:
                if value is _UNCHECKED:
                    return cached.get(reference)
                if value is None:
                    cached.pop(reference, None)
                else:
                    cached[reference] = value
                if raw is not None or value is not None:
                    _write_file(cached, expected=raw)
                return value
            current = backend.get_password(SERVICE, reference)
            chosen = (current if current is not None else cached.get(reference)) if value is _UNCHECKED else value
            if chosen is not None:
                if chosen != current:
                    backend.set_password(SERVICE, reference, chosen)
                if backend.get_password(SERVICE, reference) != chosen:
                    raise OSError("account session secure save could not be verified")
            elif current is not None:
                backend.delete_password(SERVICE, reference)
                if backend.get_password(SERVICE, reference) is not None:
                    raise OSError("account session secure deletion could not be verified")
            if reference in cached:
                del cached[reference]
                _write_file(cached, expected=raw)
            return chosen


def save_session_secret(reference: str, value: str) -> None:
    if not isinstance(value, str) or not value:
        raise ValueError("account session bearer is empty")
    _session_secret(reference, value)


def load_session_secret(reference: str) -> str | None:
    value = _session_secret(reference)
    if value is not None and (not isinstance(value, str) or not value):
        raise OSError("protected account session is unreadable")
    return value


def delete_session_secret(reference: str) -> None:
    _session_secret(reference, None)

def save_api_key(provider: str, api_key: str) -> None:
    if isinstance(provider, str) and provider.startswith("social-"):
        raise ValueError("Social credentials require account enrollment")
    if os_store_refused():
        _MEMORY_KEYS[provider] = api_key
        return
    with _SAVE_LOCK:
        known = _updated_provider_index(provider)
        kr = _try_keyring()
        if kr:
            kr.set_password(SERVICE, provider, api_key)
            save_setting("known_providers", known)
            return
        _file_save(provider, api_key)

_ENV_VAR_MAP = {
    "anthropic": ["ANTHROPIC_API_KEY"],
    "openai":    ["OPENAI_API_KEY"],
    "google":    ["GOOGLE_API_KEY", "GOOGLE_GENERATIVEAI_API_KEY"],
    "nvidia":    ["NVIDIA_API_KEY"],
}

# Per-call breadcrumb showing where the last loaded key came from.
# Read by Settings → Secrets UI (agent-3-owned) to render the source row.
# Shape: {"source": "alias|keyring|file|env|none", "resolver": str|None,
#         "last4": str|None}
provider_meta: dict = {}


def _set_meta(provider: str, source: str, resolver: str | None,
              value: str | None) -> None:
    global provider_meta
    last4 = None
    if value:
        last4 = ("..." + value[-4:]) if len(value) >= 4 else ("..." + value)
    provider_meta = {
        "provider": provider,
        "source": source,
        "resolver": resolver,
        "last4": last4,
    }


def load_api_key(provider: str) -> str | None:
    if isinstance(provider, str) and provider.startswith("social-"):
        _set_meta(provider, source="none", resolver=None, value=None)
        return None
    if os_store_refused():
        value = _MEMORY_KEYS.get(provider)
        _set_meta(provider, source="memory" if value else "none", resolver=None, value=value)
        return value
    # 1. ResolverRegistry alias path (op://, wcm://, env://, file://, inline:)
    #    — refs only, never plain values. Per BRAIN-FIRST mandate.
    try:
        from resolver_registry import ResolverRegistry  # local import to dodge cycle
        reg = ResolverRegistry()
        result = reg.resolve_alias(provider)
        if "value" in result:
            _set_meta(provider, source="alias",
                      resolver=result.get("resolver"),
                      value=result["value"])
            return result["value"]
    except Exception:
        # Registry missing or import error — fall through to legacy.
        pass

    # 2. Legacy keyring / obfuscated file (user-entered via Settings)
    kr = _try_keyring()
    if kr:
        try:
            v = kr.get_password(SERVICE, provider)
            if v:
                _set_meta(provider, source="keyring", resolver=None, value=v)
                return v
        except Exception:
            pass
    stored = _file_load(provider)
    if stored:
        _set_meta(provider, source="file", resolver=None, value=stored)
        return stored

    # 3. Environment-variable fallback (auto-detected, no Settings needed)
    for env_name in _ENV_VAR_MAP.get(provider, []):
        v = os.environ.get(env_name)
        if v:
            _set_meta(provider, source="env", resolver=env_name, value=v)
            return v

    _set_meta(provider, source="none", resolver=None, value=None)
    return None

def delete_api_key(provider: str) -> None:
    if isinstance(provider, str) and provider.startswith("social-"):
        raise ValueError("Social credentials require account revocation")
    if os_store_refused():
        _MEMORY_KEYS.pop(provider, None)
        return
    with _SAVE_LOCK:
        _updated_provider_index(provider, remove=True)
        # Refuse known damaged local state before touching another store.
        _read_file()
        kr = _try_keyring()
        if kr:
            try:
                if kr.get_password(SERVICE, provider) is not None:
                    kr.delete_password(SERVICE, provider)
            except Exception:
                raise OSError("credential deletion failed; saved provider entry retained") from None
        _file_delete(provider)

def list_keys() -> list[str]:
    if os_store_refused():
        return [name for name in _MEMORY_KEYS if not name.startswith("social-")]
    kr = _try_keyring()
    names = (load_setting("known_providers") or []) if kr else _read_file().keys()
    return [name for name in names if isinstance(name, str) and not name.startswith("social-")]


def _local_backup_directory():
    """The legacy-credential archive stays beside the app state, never on another drive.

    F17: the retired installer backup preference ("auto") sent copies to another drive (E:) and to
    the 100 MB System Reserved D: partition; it is no longer read (guarded by R136's never-return test).
    """
    selected = APP_DIR / 'backups'
    for ancestor in (selected, *selected.parents):
        if ancestor.is_symlink() or ancestor.is_junction():
            raise ValueError('backup directory contains a link')
    return selected


def _safe_settings(value):
    if not isinstance(value, dict):
        raise ValueError("settings must be an object")
    forbidden = {"token", "api_key", "password", "secret", "private_key", "access_token", "refresh_token"}
    def inspect(item):
        if isinstance(item, dict):
            for key, child in item.items():
                if key.casefold() in forbidden or key.casefold().endswith("_token"):
                    raise ValueError("secret-bearing settings cannot enter plain preferences")
                inspect(child)
        elif isinstance(item, list):
            for child in item:
                inspect(child)
    inspect(value)
    return value
