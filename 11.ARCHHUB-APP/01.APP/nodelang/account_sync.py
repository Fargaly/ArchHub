"""Account sync, desktop side (D-051): the ArchHub account is the source, this PC caches.

One client for the cloud owner (/v1/account-sync/*). A namespace (logical-path
prefix such as "connections/") registers three local callbacks and gets: put
and delete that follow every local change to the account, and pull_and_restore()
after sign-in, which uploads local-only items once (migration), brings account
items this PC lacks or holds an older copy of, and drops items the account
removed. Inert when signed out or when DesktopAccess does not admit work. The
sync watermark (logical path -> last agreed sha256, per account) is machine-local
metadata in settings/sync-state.json and never synced. The app and the MCP process
both write it: each save lays only what that call changed over the file as it is now.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import json
import logging
import os
import threading
import time
import urllib.parse
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from . import cloud_social_oauth as _cloud
from .user_paths import _metadata_io

MISSING = object()  # the account says this item was removed
_NEEDS_RECONNECT: set = set()  # account items sealed under a key the cloud lost (last restore)
_NAMESPACES: dict[str, dict] = {}
_OWED: dict = {}  # (account, path) -> the account took it: a removal the sync file did not record (see delete)
# Lock order, outermost first: _LOCK (this process, one account operation at a time); then whatever a namespace's hooks
# take (canvas_documents.locked of a canvas or settings file, the secrets store, the Workshop database); then the sync
# file's lock (_file_lock, between processes). The sync file's lock is innermost: under it the file is only read, merged
# and written, with no network call, no hook and no other lock. No caller of put, delete, mark, pull_and_restore, wrap or
# unwrap holds a canvas_documents lock (a save starts a thread for its upload).
_LOCK = threading.RLock()
_http = None     # tests replace the cloud request
_access = None   # tests replace the DesktopAccess admission
_LOG = logging.getLogger(__name__)


def register(prefix, *, items, cache, drop, conflict_copies=True, keep_copy=None, merge=None, keep_theirs=None,
             enabled=None, descends=None, checks_disk=False):
    """items() -> {logical_path: (meta, bytes)}; cache(path, bytes); drop(path, meta).

    cache answers False when it wrote nothing here: the agreement then stays as it was.
    enabled() False: a restore leaves the whole namespace alone.
    keep_theirs(path, bytes) marks a namespace of documents, where no version may be lost: it keeps the account's version
    an upload of this PC replaced. descends(newer, older) says whether newer holds what was edited in older. keep_copy
    and keep_theirs may answer the account path of the copy they made: keep_theirs, which meets the same version again,
    does not make a removed one twice.

    conflict_copies=False for items whose newest version is simply right (a rotated token).
    keep_copy(path, bytes) keeps a conflicting local copy on this PC instead of uploading it beside the head
    (a shared item: only its owner's path exists on the account). With descends, it is called before this PC's document
    is written over or removed, as keep_copy(path, held, arriving, agreed): the owner decides there whether a copy is
    needed (agreed: the bytes the account and this PC last both held, None when unknown).
    checks_disk: cache(path, content, expected) writes nothing and answers False when this PC's file is no longer the
    one compared (expected: its sha256, passed only when this PC held one).
    merge(path, local, account) -> bytes joins this PC's copy into the account's the first time this PC meets an
    item it already holds (no agreement yet), so joining an account never drops what was only on this PC.
    """
    _NAMESPACES[prefix] = {"items": items, "cache": cache, "drop": drop, "conflicts": conflict_copies,
                           "keep_copy": keep_copy, "merge": merge, "keep_theirs": keep_theirs, "enabled": enabled,
                           "descends": descends, "checks_disk": checks_disk}


def _hooks(path):
    return next((hooks for prefix, hooks in _NAMESPACES.items() if path.startswith(prefix)), {})


def _agreed(state, path, sha):
    """Both sides hold sha, and this PC's own file really had it (remembered for documents, see _doubted)."""
    state["base"][path] = sha
    if _hooks(path).get("keep_theirs"):
        state["marks"].setdefault("had", {})[path] = sha


def _doubted(state, path):
    """A document's agreement that nothing shows this PC's file ever had: the version before this one recorded the
    account's hash also when it wrote nothing."""
    base = state["base"].get(path)
    return bool(base and _hooks(path).get("keep_theirs") and state["marks"].get("had", {}).get(path) != base)


def _keep(hook, path, content, state, *compared):
    """One version kept through its owner's hook. False: not kept, so nothing may take its place."""
    try:
        made = hook(path, content, *compared)
    except Exception as refused:
        _LOG.warning("copy of %s not kept yet (%s)", path, type(refused).__name__)
        return False
    if made and made not in state["marks"].get("made", []):
        state["marks"].setdefault("made", []).append(made)
    return True


def _keep_replaced(state, only=None):
    """Each version an upload of this PC replaced on the account is kept here; one not fetched stays on the list."""
    for waiting in list(state["marks"].get("replaced", [])):
        path, sha = waiting
        hook = _hooks(path).get("keep_theirs") if only in (None, path) else None
        content = _fetch(path, sha) if hook else None
        if content is not None and _keep(hook, path, content, state):
            state["marks"]["replaced"].remove(waiting)
            _save_state(state)


def _forget_replaced(state, gone):
    """A removed document's waiting versions are not fetched any more: removed stays removed."""
    if "replaced" in state["marks"]:
        state["marks"]["replaced"] = [row for row in state["marks"]["replaced"] if row[0] not in gone]


def _read_again(held):
    """This PC's document as it is now: a save may have landed since the list was read."""
    try:
        return held[0], Path(held[0]["path"]).read_bytes()
    except OSError as gone:
        _LOG.debug("local item not read again (%s)", type(gone).__name__)
        return held


def _keep_unsent(hooks, path, held, state):
    """Before a document removed elsewhere is removed here, what the account never got is kept. False: not kept."""
    held = _read_again(held)
    if hashlib.sha256(held[1]).hexdigest() == state["base"][path]:
        return True
    agreed = _fetch(path, state["base"][path])
    return _keep(hooks["keep_copy"], path, held[1], state, agreed, agreed)  # only what the account has survives


def canonical(record):
    """The one byte form of a JSON item, shared with the cloud so hashes agree."""
    return json.dumps(record, separators=(",", ":"), sort_keys=True, ensure_ascii=True).encode("ascii")


def _admitted():
    global _access
    if _access is None:
        from .cloud_session import DesktopAccess
        _access = DesktopAccess()
    try:
        return _access.check().get("admitted") is True
    except Exception:
        return False


def _request(method, url, *, bearer, body=None):
    # A blob answer carries up to one 8 MiB session (gzip, base64), a Brain pull the whole memory list.
    return _cloud._request(method, url, bearer=bearer, body=body, limit=16 * 1024 * 1024)


def _call(method, route, body=None, query=""):
    token, base = _cloud._session(None)
    if not token or not _admitted():
        return None, {}
    try:
        return (_http or _request)(method, base + route + query, bearer=token, body=body)
    except OSError:
        return None, {}


def _account():
    from .cloud_signin import cloud_session_path, read_cloud_session
    held = read_cloud_session(cloud_session_path())
    return str(held.get("user_id") or held.get("email") or "").strip().casefold()


def _state_path():
    from .user_paths import state_directory
    return state_directory() / "settings" / "sync-state.json"


@contextmanager
def _file_lock():
    """The sync file, between processes. A request's admission is checked before each account call, not here."""
    from .canvas_documents import lock_admission, locked
    with lock_admission(None), locked(_state_path()):
        yield


def _read():
    """The whole sync file, under _file_lock. Empty only when there is none. A read that keeps failing raises, so
    nothing is written over it. A file that is not a JSON object is set aside under its own name."""
    path = _state_path()
    try:
        content = _metadata_io(path.read_bytes)
    except FileNotFoundError:
        return {}
    try:
        whole = json.loads(content.decode("utf-8"))
    except ValueError:
        whole = None
    if isinstance(whole, dict):
        return whole
    aside = path.with_name("%s.unreadable-%s-%s.json" % (path.stem, time.strftime("%Y%m%d-%H%M%S"), uuid4().hex[:6]))
    _metadata_io(os.rename, path, aside)
    _LOG.warning("sync state was not readable; set aside as %s", aside.name)
    return {}


def _rows(mine):
    """One account's part of the file, as copies a call may change."""
    return {"base": dict(mine.get("base", {})), "pending_delete": set(mine.get("pending_delete", [])),
            "marks": json.loads(json.dumps(mine.get("marks", {})))}


def _held(account, mine):
    """What a call works on; "was" is what it read, so a save writes only what the call changed."""
    return {**_rows(mine), "account": account, "was": _rows(mine)}


def _state():
    """{"base": {path: sha256}, "pending_delete": set, "marks": dict} for the signed-in account.

    Raises OSError when the sync file cannot be read: it is then not taken for empty."""
    account = _account()
    with _file_lock():
        whole = _read()
    return _held(account, whole.get(account, {}))


def _merged(current, was, now):
    """current with what changed from was to now laid over it: added, changed and removed, at every depth."""
    if isinstance(now, dict):
        current, was = dict(current or {}), was or {}
        for key in was.keys() - now.keys():
            current.pop(key, None)
        for key, value in now.items():
            if key not in was or was[key] != value:
                current[key] = _merged(current.get(key), was.get(key), value)
        return current
    if isinstance(now, (list, set)):
        was = was or ()
        kept = [row for row in current or () if row in now or row not in was]
        kept += [row for row in now if row not in was and row not in kept]
        return sorted(kept) if isinstance(now, set) else kept
    return now


def _save_state(state):
    """Lay what this call changed since it read (or last saved) over the file as it is now. False: not written; it stays
    in the state, so the next save of this call carries it."""
    now = {key: state[key] for key in ("base", "pending_delete", "marks")}
    try:
        from .canvas_documents import write_json_atomic
        with _file_lock():
            whole = _read()
            whole[state["account"]] = _merged(whole.get(state["account"]), state["was"], now)
            write_json_atomic(_state_path(), json.dumps(whole, indent=1, sort_keys=True))
    except OSError as unwritten:
        _LOG.warning("sync state not written (%s); the next restore checks again", type(unwritten).__name__)
        return False
    state["was"] = _rows(now)
    return True


def _device():
    return "desktop-" + hashlib.sha256(os.environ.get("COMPUTERNAME", "pc").encode()).hexdigest()[:16]


def _upload(path, content, state):
    code, answer = _call("PUT", "/v1/account-sync/item", {
        "logical_path": path, "base_sha256": "" if _doubted(state, path) else state["base"].get(path, ""),
        "device_id": _device(),  # no base in doubt: the server then names whatever this upload replaces
        "content_b64": base64.b64encode(gzip.compress(content)).decode("ascii")})
    if code == 200 and isinstance(answer.get("sha256"), str):
        _agreed(state, path, answer["sha256"])
        state["pending_delete"].discard(path)
        if answer.get("conflict_sha256") and _hooks(path).get("keep_theirs"):  # the server takes any upload of the owner
            state["marks"].setdefault("replaced", []).append([path, answer["conflict_sha256"]])
            _save_state(state)  # remembered before it is fetched: a failed fetch or a closed app retries
            _keep_replaced(state, path)
        if len(state["base"]) % 25 == 0:  # a first upload of many sessions keeps its progress
            _save_state(state)
        return True
    return False


def put(path, content):
    """Follow a local save to the account; False when not reached (pull_and_restore retries)."""
    with _LOCK:
        try:
            state = _state()
        except OSError as unread:  # nothing goes up without what both sides last held; the next restore sends it
            _LOG.warning("sync state not read (%s); this save goes up at the next restore", type(unread).__name__)
            return False
        done = _upload(path, content, state)
        if done:
            _OWED.pop((state["account"], path), None)
            _save_state(state)
        return done


def delete(path):
    """Follow a local removal to the account; an unreached account is retried on restore."""
    with _LOCK:
        if not _cloud._session(None)[0]:
            return False
        try:
            state, read = _state(), True
        except OSError as unread:  # the removal still goes up; the file takes it at the next restore
            _LOG.warning("sync state not read (%s); a removal is recorded at the next restore", type(unread).__name__)
            state, read = _held(_account(), {}), False
        code, _answer = _call("PUT", "/v1/account-sync/item", {"logical_path": path, "deleted": True, "device_id": _device(),
                                              "base_sha256": state["base"].get(path, "")})
        state["base"].pop(path, None)
        _forget_replaced(state, {path})
        (state["pending_delete"].discard if code == 200 else state["pending_delete"].add)(path)
        if not (_save_state(state) and read):
            _OWED[(state["account"], path)] = code == 200  # a removal the account took is never sent again
        return code == 200


def mark(name, value=None):
    """A per-account sync watermark of another account owner (the Brain's last pull); value=None reads it."""
    with _LOCK:
        state = _state()
        if value is None:
            return state["marks"].get(name)
        state["marks"][name] = value
        _save_state(state)
        return value


def signed_in():
    """True when a request would reach the account (signed in, and DesktopAccess admits work)."""
    return bool(_cloud._session(None)[0]) and _admitted()


def call(method, route, body=None):
    """One signed-in, admitted request to the account's cloud: (status, answer) or (None, {})."""
    return _call(method, route, body)


def share(path, email, role):
    """Share one of this account's items with another account (role viewer|editor) or end it (role removed).

    Callers send it only after the Approve card. (status, answer) or (None, {}) when not signed in.
    """
    body = {"logical_path": path, "grantee_email": email, "role": role}
    return _call("DELETE" if role == "removed" else "POST", "/v1/account-sync/share", body)


def connection(entry):
    """The account's record for one connection call: dict, MISSING if the account removed it, None if unknown."""
    entry = urllib.parse.quote(entry, safe="")
    code, answer = _call("POST", f"/v1/account-sync/connection/{entry}")
    if code == 200 and isinstance(answer.get("record"), dict):
        return answer["record"]
    if code == 410 and answer == {"removed": True}:
        return MISSING  # only the account-sync route's explicit removal answer revokes
    return None  # a missing route, a bare 404, 5xx or no answer: unavailable, this PC's cache serves


def _fetch(path, sha256):
    code, answer = _call("GET", f"/v1/account-sync/blob/{sha256}", query="?" + urllib.parse.urlencode({"logical_path": path}))
    try:
        content = gzip.decompress(base64.b64decode(answer["content_b64"])) if code == 200 else None
    except (KeyError, TypeError, ValueError, OSError, EOFError):
        content = None
    return content if isinstance(content, bytes) and hashlib.sha256(content).hexdigest() == sha256 else None


def pull_and_restore(prefix=None):
    """Sign-in restore for one namespace or all: {prefix: counts}, or {} when not signed in."""
    with _LOCK:
        code, listing = _call("GET", "/v1/account-sync/manifest", query="?since=0")
        if code != 200 or not isinstance(listing.get("items"), list):
            return {}
        heads = {row["logical_path"]: row for row in listing["items"] if isinstance(row, dict)}
        try:
            state = _state()
        except OSError as unread:
            _LOG.warning("sync state not read (%s); the account restore waits for the next one", type(unread).__name__)
            return {}
        owed = {path: sent for (account, path), sent in _OWED.items() if account == state["account"]}
        for path, sent in owed.items():
            (state["pending_delete"].discard if sent else state["pending_delete"].add)(path)
        for path in state["pending_delete"] | set(owed):
            state["base"].pop(path, None)  # removed here: never taken for "removed on another PC"
        for path in list(state["pending_delete"]):
            if _call("PUT", "/v1/account-sync/item", {"logical_path": path, "deleted": True, "device_id": _device()})[0] == 200:
                state["pending_delete"].discard(path)
                heads[path] = {"deleted": True}  # listed before the removal went up: not to be pulled back
        if owed and _save_state(state):
            for path in owed:
                _OWED.pop((state["account"], path), None)
        _forget_replaced(state, {path for path, row in heads.items() if row.get("deleted")} | state["pending_delete"] | set(owed))
        _keep_replaced(state)  # a fetch that failed earlier, this run or before a restart
        done = {}
        for name in ([prefix] if prefix else list(_NAMESPACES)):
            hooks = _NAMESPACES.get(name)
            if hooks is None:  # its owner never registered in this process: nothing to restore into, never a crash
                _LOG.warning("account restore skipped %s: no owner registered in this process", name)
                done[name] = {"skipped": "no owner registered"}
                continue
            done[name] = _restore(name, hooks, heads, state)
            _save_state(state)  # a long first restore keeps what it agreed even if the app closes mid-way
        return done


def _restore(prefix, hooks, heads, state):
    counts = {"uploaded": 0, "pulled": 0, "dropped": 0}
    if hooks.get("enabled") and not hooks["enabled"]():
        return counts  # decided once: nothing listed as absent is then written over
    remote = {path: row for path, row in heads.items() if path.startswith(prefix) and not row.get("deleted")
              and path not in state["pending_delete"]}
    local = hooks["items"]()
    for path, (meta, content) in local.items():
        if path in remote or path in state["pending_delete"]:
            continue
        if path in state["base"] and heads.get(path, {}).get("deleted") is True:  # removed on another PC (tombstone)
            if hooks.get("descends") and not _keep_unsent(hooks, path, (meta, content), state):
                continue
            hooks["drop"](path, meta)
            state["base"].pop(path)
            counts["dropped"] += 1
        elif _upload(path, content, state):  # migration: a local-only item joins the account once
            counts["uploaded"] += 1
    for path, row in remote.items():
        held = local.get(path)
        _NEEDS_RECONNECT.discard(path)
        if row.get("needs_reconnect"):
            # The account lost the key that sealed this item: this PC's copy heals it, else it must be reconnected.
            if held and _upload(path, held[1], state):
                counts["healed"] = counts.get("healed", 0) + 1
            else:
                _NEEDS_RECONNECT.add(path)
            continue
        mine = hashlib.sha256(held[1]).hexdigest() if held else None
        if held and mine == row["sha256"]:
            _agreed(state, path, row["sha256"])
            continue
        agreed = state["base"].get(path)
        # A head this PC uploaded itself is one it had; another PC's head on a doubted agreement proves nothing.
        doubted = agreed == row["sha256"] and _doubted(state, path) and row.get("device_id") != _device()
        # The head is this PC's own upload and the agreement is older: it was never written. What this PC holds is newer.
        # Where a copy can be kept (canvases, shared ones) that is not assumed: a canvas must hold the head's edits, below.
        own = row.get("device_id") == _device()
        unrecorded = own and bool(agreed) and mine != agreed and not hooks.get("keep_copy")
        if held and not doubted and (agreed == row["sha256"] or unrecorded):
            # Only this PC changed since the last agreement (its follow never reached the account): send, never overwrite.
            _agreed(state, path, row["sha256"])
            if _upload(path, held[1], state):
                counts["uploaded"] += 1
            continue
        content = _fetch(path, row["sha256"])
        if content is None:
            continue
        if held and hooks.get("keep_copy"):
            held = _read_again(held)
            mine = hashlib.sha256(held[1]).hexdigest()
        descends, compared = hooks.get("descends"), ()
        if held and descends:
            if (agreed == row["sha256"] or own) and descends(held[1], content):  # this PC's file holds the head: newer
                _agreed(state, path, row["sha256"])
                if _upload(path, held[1], state):
                    counts["uploaded"] += 1
                continue
            sent = None if doubted or not agreed else held[1] if mine == agreed else _fetch(path, agreed)
            compared, both = (content, sent), True  # the document owner decides whether a copy is needed
        else:
            both = bool(held) and agreed not in (None, row["sha256"]) and mine != agreed
        if hooks["conflicts"] and both:
            # Both sides changed, or cannot be told apart: the account's head wins (LWW); this PC's copy goes up
            # beside it (or stays on this PC as its own copy) so nothing is lost.
            if hooks.get("keep_copy"):
                if not _keep(hooks["keep_copy"], path, held[1], state, *compared):
                    continue  # not kept, so not written over
                if not compared:
                    counts["kept"] = counts.get("kept", 0) + 1
            else:
                _upload(path.rsplit(".", 1)[0] + " (conflict " + _device() + ")." + path.rsplit(".", 1)[-1],
                        held[1], state)
        if held and path not in state["base"] and hooks.get("merge"):
            content = hooks["merge"](path, held[1], content)
        try:
            seen = (hashlib.sha256(held[1]).hexdigest(),) if held and hooks.get("checks_disk") else ()
            written = hooks["cache"](path, content, *seen)
        except Exception as refused:  # one unreadable account item never fails the read; it shows as Reconnect
            _LOG.warning("account item %s not cached on this PC (%s)", path, type(refused).__name__)
            _NEEDS_RECONNECT.add(path)
            continue
        if written is False:
            continue  # nothing was written here: the agreement stays as it was
        if hashlib.sha256(content).hexdigest() != row["sha256"] and _upload(path, content, state):
            counts["uploaded"] += 1  # the merged copy becomes the account's head
        else:
            _agreed(state, path, row["sha256"])
        counts["pulled"] += 1
        if sum(counts.values()) % 25 == 0:
            _save_state(state)
    return counts


def needs_reconnect(prefix):
    """Account items under prefix that no PC can open any more (shown as Reconnect, never dropped)."""
    return sorted(path for path in _NEEDS_RECONNECT if path.startswith(prefix))


def restore_in_background():
    """After sign-in: restore every namespace without holding the caller."""
    def work():
        try:
            pull_and_restore()
        except Exception as missed:
            _LOG.warning("account restore did not finish (%s); retried at the next sign-in", type(missed).__name__)
    threading.Thread(target=work, name="archhub-account-restore", daemon=True).start()


class KeyUnavailable(RuntimeError):
    """Signed out, or the account's wrap key could not be reached: nothing is wrapped or unwrapped."""


_WRAP_KEYS: dict = {}  # account -> 32-byte key, this process only; the account service holds the key
_WRAP_MAGIC, _WRAP_AAD = b"AW1", b"archhub-account-wrap-1"


def _wrap_key():
    account = _account()
    with _LOCK:
        if account and account in _WRAP_KEYS:
            return _WRAP_KEYS[account]
        code, answer = _call("POST", "/v1/account-sync/wrap-key")
        try:
            key = base64.b64decode(answer["key_b64"], validate=True) if code == 200 else b""
        except (KeyError, TypeError, ValueError):
            key = b""
        if not account or len(key) != 32:
            raise KeyUnavailable("account wrap key unavailable")
        _WRAP_KEYS[account] = key
        return key


def wrap(data: bytes) -> bytes:
    """Seal bytes with the signed-in account's own key (AES-256-GCM); only that account opens them, on any PC."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce = os.urandom(12)
    return _WRAP_MAGIC + nonce + AESGCM(_wrap_key()).encrypt(nonce, bytes(data), _WRAP_AAD)


def unwrap(blob: bytes) -> bytes:
    """Open bytes sealed by wrap() for the signed-in account; another account's or tampered bytes raise."""
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    blob = bytes(blob)
    if not blob.startswith(_WRAP_MAGIC) or len(blob) < len(_WRAP_MAGIC) + 12 + 16:
        raise ValueError("not an account-wrapped value")
    nonce = blob[len(_WRAP_MAGIC):len(_WRAP_MAGIC) + 12]
    try:
        return AESGCM(_wrap_key()).decrypt(nonce, blob[len(_WRAP_MAGIC) + 12:], _WRAP_AAD)
    except InvalidTag:
        raise ValueError("this value was wrapped by another account or changed") from None
