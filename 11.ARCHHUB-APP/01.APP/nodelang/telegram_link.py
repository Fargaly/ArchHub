"""Owner of the Telegram link (D-075): one signed-in Telegram account per slot, stored in <state>/telegram.

The bridge (bridges/telegram/link.mjs) signs in through TDLib, Telegram's own client library, with a QR code
shown inside ArchHub, and writes incoming messages to link.sqlite3. It sends only outbox rows, and only send()
below writes them: after the user's Approve card, or for his own message in his Saved Messages (his channel).
TDLib's database is encrypted with a key held DPAPI-protected here; the session follows the ArchHub account
(account-sync namespace telegram-link/), so another PC needs no new scan. Message content never goes to the
Brain, memory or embeddings (Telegram API terms 1.5): it stays in link.sqlite3 on this PC.
Same interface as whatsapp_link, so the connections owner plugs it in the same way.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
from pathlib import Path
from typing import Optional

from .user_paths import state_directory
from .whatsapp_link import _alive, _dpapi, _runtime

_SOURCE = Path(__file__).resolve().parent.parent / "bridges" / "telegram"

# The Telegram link node's typed parameters (seconds); every wait in this owner reads them.
TELEGRAM_LINK_NODE = {"id": "telegram.link", "params": {
    "install_timeout": 600, "resume_delay": 20, "store_timeout": 10, "read_timeout": 5, "send_poll": 1,
    "trigger_window": 1800, "card_window": 60, "qr_refresh": 5}}
_P = TELEGRAM_LINK_NODE["params"]
_UNAVAILABLE = "Telegram linking waits for ArchHub's Telegram app id"  # held item TELEGRAM-API-ID: ArchHub's own Telegram app id
_CHAT = re.compile(r"-?\d{1,20}")


def link_directory(root: Optional[Path] = None) -> Path:
    return (root or state_directory()) / "telegram"


def _signed_in(home: Path) -> bool:
    return (home / "td" / "td.binlog").is_file()


def status(root: Optional[Path] = None) -> dict:
    record = link_directory(root) / "status.json"
    try:
        data = json.loads(record.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"state": "not_linked"}
    if data.get("state") in ("starting", "scan", "linked", "reconnecting") and not _alive(int(data.get("pid") or 0)):
        data["state"] = "linked_stopped" if _signed_in(link_directory(root)) else "not_linked"
    return data


def link_key(home: Path, given: str = "") -> str:
    """TDLib's database encryption key, hex. Stored only DPAPI-protected (auth.key); `given` installs a key
    restored from the account."""
    import secrets
    record = home / "auth.key"
    if given and len(given) != 64:
        raise ValueError("a Telegram link key is 32 bytes of hex")
    home.mkdir(parents=True, exist_ok=True)
    if given:
        record.write_bytes(_dpapi(bytes.fromhex(given), True))
        return given
    if record.is_file():
        try:
            return _dpapi(record.read_bytes(), False).hex()
        except OSError:
            # The account is the source: a copy this Windows user cannot open is replaced from the account.
            from . import account_sync
            record.unlink(missing_ok=True)
            register_with_account()
            account_sync.pull_and_restore("telegram-link/")
            if record.is_file():
                return _dpapi(record.read_bytes(), False).hex()
            raise
    key = secrets.token_hex(32)
    record.write_bytes(_dpapi(bytes.fromhex(key), True))
    return key


def _app_id() -> tuple:
    # shortcut: read from the environment; fetched from the ArchHub cloud at link time once TELEGRAM-API-ID exists.
    api_id, api_hash = os.environ.get("ARCHHUB_TG_API_ID", "").strip(), os.environ.get("ARCHHUB_TG_API_HASH", "").strip()
    return (api_id, api_hash) if api_id.isdigit() and re.fullmatch(r"[0-9a-f]{32}", api_hash) else ("", "")


def link(root: Optional[Path] = None, source: Path = _SOURCE) -> dict:
    """Start the bridge if it is not running. state 'scan' carries qr.png in the state folder."""
    current = status(root)
    if current.get("state") in ("starting", "scan", "linked", "reconnecting"):
        return current
    api_id, api_hash = _app_id()
    if not api_id:
        return {"state": "failed", "error": _UNAVAILABLE}
    home = link_directory(root)
    from .whatsapp_link import link_directory as runtime_home
    try:
        node, npm = _runtime(runtime_home())  # one pinned Node for every linked bridge
    except (OSError, RuntimeError) as failed:
        return {"state": "failed", "error": "Node.js for the Telegram link could not be prepared: " + str(failed)[:200]}
    bridge = home / "bridge"
    bridge.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "ARCHHUB_TG_KEY": link_key(home),  # handed to the bridge only; never on a command line
           "ARCHHUB_TG_API_ID": api_id, "ARCHHUB_TG_API_HASH": api_hash}
    for name in ("link.mjs", "authorize.mjs", "package.json"):
        shutil.copyfile(source / name, bridge / name)
    # Shipped as .txt (the compiler would read a .json lockfile as configuration); npm needs its real name.
    shutil.copyfile(source / "package-lock.json.txt", bridge / "package-lock.json")
    hidden = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    lock = (source / "package-lock.json.txt").read_bytes()
    stamp = bridge / "node_modules" / ".archhub-lock"
    if not stamp.is_file() or stamp.read_bytes() != lock:
        # npm ci installs exactly the shipped lockfile (versions and integrity hashes), or fails.
        done = subprocess.run([*npm, "ci", "--omit=dev", "--no-audit", "--no-fund"], cwd=bridge,
                              capture_output=True, text=True, timeout=_P["install_timeout"], creationflags=hidden)
        if done.returncode:
            return {"state": "failed", "error": "Installing the Telegram link failed: " + done.stderr[-300:]}
        stamp.write_bytes(lock)
    detached = getattr(subprocess, "DETACHED_PROCESS", 0) | hidden
    with open(home / "bridge.log", "wb") as log:  # the bridge's own warnings only; TDLib logs fatal errors only
        subprocess.Popen([node, str(bridge / "link.mjs"), str(home)], cwd=bridge, creationflags=detached, env=env,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=log, close_fds=True)
    return {"state": "starting"}


def stop(root: Optional[Path] = None) -> None:
    """Stop the bridge process this owner started; the sign-in itself stays."""
    pid = int(status(root).get("pid") or 0)
    if _alive(pid):
        import signal
        os.kill(pid, signal.SIGTERM)


def unlink(root: Optional[Path] = None) -> dict:
    """Stop the bridge and forget this PC's Telegram session (stored messages stay). Link again to rescan."""
    stop(root)
    shutil.rmtree(link_directory(root) / "td", ignore_errors=True)
    (link_directory(root) / "status.json").unlink(missing_ok=True)
    return {"state": "not_linked"}


_ACCOUNT_ITEM = "telegram-link/session.json"


def account_root(name: str, root: Optional[Path] = None) -> Path:
    """The state root of a further Telegram account (telegram-accounts/<name>); the first uses root itself."""
    if not name.isidentifier():
        raise ValueError("an account name is letters, digits and _")
    return (root or state_directory()) / "telegram-accounts" / name


def _links(root: Optional[Path] = None) -> dict:
    """Account item path -> link state root, for the first account and every further one."""
    found = {_ACCOUNT_ITEM: root}
    extra = (root or state_directory()) / "telegram-accounts"
    if extra.is_dir():
        found.update({f"telegram-link/{d.name}.json": d for d in sorted(extra.iterdir()) if d.is_dir() and d.name.isidentifier()})
    return found


def numbers(root: Optional[Path] = None) -> list:
    """(name, state root) of every account slot on this PC: "main" first, then each telegram-accounts/<name>."""
    return [("main" if path == _ACCOUNT_ITEM else path[len("telegram-link/"):-len(".json")], link_root)
            for path, link_root in _links(root).items()]


def _link_for(path: str, root: Optional[Path] = None) -> Optional[Path]:
    return root if path == _ACCOUNT_ITEM else account_root(path[len("telegram-link/"):-len(".json")], root)


def _session_items(root: Optional[Path] = None) -> dict:
    """Each account's TDLib binlog (its sign-in, encrypted by TDLib under the link key) as one account item, with
    the key only wrapped by the account's own key. Messages never leave the PC."""
    import base64
    from . import account_sync
    items = {}
    for path, link_root in _links(root).items():
        home = link_directory(link_root)
        if not _signed_in(home):
            continue
        record = {"format": "archhub-telegram-link-1",
                  "binlog": base64.b64encode((home / "td" / "td.binlog").read_bytes()).decode("ascii")}
        wrap = getattr(account_sync, "wrap", None)
        if (home / "auth.key").is_file() and wrap is not None:
            try:
                record["wrapped_key"] = base64.b64encode(wrap(bytes.fromhex(link_key(home)))).decode("ascii")
            except Exception as unavailable:  # account_sync.KeyUnavailable: signed out or unreachable
                import logging
                logging.getLogger(__name__).warning("Telegram link key not on the account: %s", type(unavailable).__name__)
        items[path] = ({}, account_sync.canonical(record))
    return items


def _session_cache(path: str, content: bytes, root: Optional[Path] = None) -> None:
    import base64
    record = json.loads(content)
    if record.get("format") != "archhub-telegram-link-1" or not isinstance(record.get("binlog"), str):
        raise ValueError("not a Telegram link session")
    home = link_directory(_link_for(path, root))
    if record.get("wrapped_key"):
        from . import account_sync
        link_key(home, account_sync.unwrap(base64.b64decode(record["wrapped_key"])).hex())
    (home / "td").mkdir(parents=True, exist_ok=True)
    (home / "td" / "td.binlog").write_bytes(base64.b64decode(record["binlog"]))


def _session_drop(path: str, meta: dict, root: Optional[Path] = None) -> None:
    # Signed out on another PC: this PC forgets the session too.
    shutil.rmtree(link_directory(_link_for(path, root)) / "td", ignore_errors=True)


def register_with_account() -> None:
    """The telegram-link/ namespace of the account-sync owner (idempotent)."""
    from . import account_sync
    account_sync.register("telegram-link/", items=_session_items, cache=_session_cache, drop=_session_drop,
                          conflict_copies=False)


def resume_in_background() -> None:
    """Restart the bridge for an account the user signed in (held here or restored from the account)."""
    import threading
    import time

    def work():
        time.sleep(_P["resume_delay"])  # let the account restore bring the session first
        for link_root in _links().values():
            if _signed_in(link_directory(link_root)):
                link(link_root)
        keep_on_account()
    threading.Thread(target=work, name="telegram-link-resume", daemon=True).start()


def keep_on_account() -> bool:
    """Push every signed-in account's current session to the ArchHub account."""
    from . import account_sync
    items = _session_items()
    return bool(items) and all(account_sync.put(path, content) for path, (_meta, content) in items.items())


_OUTBOX = ("CREATE TABLE IF NOT EXISTS outbox (seq INTEGER PRIMARY KEY AUTOINCREMENT, chat TEXT, text TEXT,"
           " state TEXT, message_id TEXT, error TEXT, created INTEGER, kind TEXT, ref TEXT, trigger TEXT)")


def channel(root: Optional[Path] = None) -> str:
    """His channel: his own Saved Messages chat (its chat id is his user id, as the bridge reads it from TDLib)."""
    ids = status(root).get("me_ids") or []
    return str(ids[0]) if ids else ""


def card_trigger(card_id: str, text: str, chat: str = "") -> str:  # chat: the shared interface (WhatsApp binds it)
    """The trigger for one approved card: bound to the sha256 of its exact text (see authorized)."""
    import hashlib
    return f"card:{card_id}:{hashlib.sha256(str(text).encode('utf-8')).hexdigest()}"


def authorized(trigger: str, chat_id: str, root: Optional[Path] = None, now: Optional[float] = None,
               text: str = "") -> bool:
    """True only for an action the user himself asked for, from this account (same rules as WhatsApp):
    - card_trigger(id, text): his Approve on that card, for this exact text, within card_window, used once;
    - a message id: his own message (from_me as TDLib reports it, never message text) in his Saved Messages,
      within trigger_window.
    Nothing this bridge itself sent (outbox message ids) can be a trigger, so agent output can never renew
    its own permission."""
    import hashlib
    import time
    if not trigger:
        return False
    now = time.time() if now is None else now
    store = link_directory(root) / "link.sqlite3"
    if not store.exists():
        return False
    with sqlite3.connect(f"file:{store}?mode=ro", uri=True, timeout=_P["read_timeout"]) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        one = lambda table, sql, args: db.execute(sql, args).fetchone() if table in tables else None
        if one("outbox", "SELECT 1 FROM outbox WHERE message_id = ? AND state = 'sent'", (trigger,)):
            return False
        if trigger.startswith("card:"):
            digest = trigger.rsplit(":", 1)[-1]
            card_id = trigger[len("card:"):-(len(digest) + 1)]
            from .social_surface import SocialSurface
            try:
                row = SocialSurface()._post(card_id)
            except (KeyError, ValueError, OSError):
                return False
            sha = lambda value: hashlib.sha256(str(value).encode("utf-8")).hexdigest()
            reused = one("outbox", "SELECT 1 FROM outbox WHERE trigger = ? AND state IN ('sending', 'sent', 'approved')",
                         (trigger,))
            return (row.get("operation") == "telegram.reply" and row.get("status") == "dispatching"
                    and row.get("inputs", {}).get("chat") == chat_id and digest == sha(row.get("text")) == sha(text)
                    and now - float(row.get("dispatched_at") or 0) <= _P["card_window"] and not reused)
        said = one("messages", "SELECT chat, from_me, ts FROM messages WHERE id = ?", (trigger,))
    chan = channel(root)
    return bool(said and chan and said[0] == chan and said[1] and now - said[2] <= _P["trigger_window"])


def send(chat_id: str, text: str, wait: float = 30.0, root: Optional[Path] = None, *, ref: str = "",
         trigger: str = "") -> dict:
    """Send one text from the user's Telegram (ref = message to reply to). Only an authorized trigger approves
    the row; any other request is held on the Approve card. The bridge checks the trigger again."""
    import time
    chat_id = str(chat_id)
    if not _CHAT.fullmatch(chat_id) or not str(text or "").strip():
        return {"ok": False, "state": "refused", "reason": "Use a chat_id from telegram messages, and text."}
    if status(root).get("state") != "linked":
        return {"ok": False, "state": "not_linked", "reason": "Sign in to Telegram first; nothing was sent."}
    if not authorized(trigger, chat_id, root, text=text):
        from .social_surface import SocialSurface
        card = SocialSurface().prepare_telegram_reply(chat_id, text)
        return {"ok": False, "state": "held_for_approval", "card": card["id"],
                "reason": "Waiting for the user's Approve in ArchHub; nothing was sent."}
    home = link_directory(root)
    with sqlite3.connect(home / "link.sqlite3", timeout=_P["store_timeout"]) as db:
        db.execute(_OUTBOX)
        seq = db.execute("INSERT INTO outbox (chat, text, state, created, kind, ref, trigger)"
                         " VALUES (?, ?, 'approved', ?, 'text', ?, ?)",
                         (chat_id, str(text)[:4000], int(time.time()), ref or None, trigger or None)).lastrowid
    (home / "outbox.signal").write_text(str(seq), encoding="utf-8")  # the bridge watches this file; no polling
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        with sqlite3.connect(home / "link.sqlite3", timeout=_P["store_timeout"]) as db:
            state, message_id, error = db.execute("SELECT state, message_id, error FROM outbox WHERE seq = ?",
                                                  (seq,)).fetchone()
        if state == "sent":
            return {"ok": True, "state": "sent", "id": message_id}
        if state in ("failed", "refused"):
            return {"ok": False, "state": "failed", "reason": error or "Telegram refused the message."}
        time.sleep(_P["send_poll"])
    return {"ok": False, "state": "timeout", "reason": "Telegram has not confirmed yet; check the chat before resending."}


def chat_title(chat_id: str, root: Optional[Path] = None) -> Optional[str]:
    """One chat's title as the bridge stored it (names, by its exact id), read-only, one row; None if none."""
    return messages(root=root, title_of=str(chat_id)).get("title")  # the module's own read-only store reader


def messages(contact: str = "", since: int = 0, limit: int = 50, root: Optional[Path] = None, *,
             title_of: str = "") -> dict:
    """Stored messages after cursor `since`, oldest first; `contact` matches chat id, sender id or name.
    title_of: instead, only that one chat's title ({"ok", "title"}; see chat_title)."""
    store = link_directory(root) / "link.sqlite3"
    if not store.exists():
        return {"ok": False, "state": status(root).get("state", "not_linked"), "messages": [], "next": since}
    limit = max(1, min(int(limit or 50), 200))
    query = ("SELECT m.seq, m.chat, m.sender, m.name, m.from_me, m.ts, m.text, m.id,"
             " (SELECT name FROM names WHERE id = m.chat) FROM messages m WHERE m.seq > ?")
    args: list = [int(since or 0)]
    if contact:
        needle = "%" + str(contact)[:120].lstrip("+@") + "%"
        query += " AND (m.chat LIKE ? OR m.sender LIKE ? OR m.name LIKE ? OR (SELECT name FROM names WHERE id = m.chat) LIKE ?)"
        args += [needle] * 4
    with sqlite3.connect(f"file:{store}?mode=ro", uri=True, timeout=_P["read_timeout"]) as db:
        if title_of:  # names by its exact id, one row (a chat with no stored messages still has its title)
            named = db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'names'").fetchone()
            found = db.execute("SELECT name FROM names WHERE id = ? LIMIT 1", (title_of,)).fetchone() if named else None
            return {"ok": True, "title": found[0].strip() if found and isinstance(found[0], str) and found[0].strip()
                    else None}
        rows = db.execute(query + " ORDER BY m.seq LIMIT ?", args + [limit]).fetchall()
    found = [{"chat_id": chat, "chat": title or chat, "group": chat.startswith("-"), "sender": sender, "name": name,
              "from_me": bool(mine), "ts": ts, "text": text, "message_id": message_id}
             for _seq, chat, sender, name, mine, ts, text, message_id, title in rows]
    return {"ok": True, "state": status(root).get("state"), "messages": found,
            "next": rows[-1][0] if rows else int(since or 0)}
