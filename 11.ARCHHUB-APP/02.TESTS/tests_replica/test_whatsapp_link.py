from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from nodelang import whatsapp_link


def _store(root: Path) -> None:
    home = root / "whatsapp"
    home.mkdir(parents=True)
    with sqlite3.connect(home / "link.sqlite3") as db:
        db.execute("CREATE TABLE messages (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE, chat TEXT,"
                   " sender TEXT, name TEXT, from_me INTEGER, ts INTEGER, text TEXT)")
        db.executemany("INSERT INTO messages (id, chat, sender, name, from_me, ts, text) VALUES (?,?,?,?,?,?,?)", [
            ("a", "201000000001@s.whatsapp.net", "201000000001@s.whatsapp.net", "Omar", 0, 10, "BABOOM: legend is off"),
            ("b", "1203630@g.us", "201000000002@s.whatsapp.net", "Sara", 0, 11, "standard sheet title"),
            ("c", "201000000001@s.whatsapp.net", "201000000001@s.whatsapp.net", "", 1, 12, "noted"),
        ])
    (home / "status.json").write_text(json.dumps({"state": "linked", "pid": 0}), encoding="utf-8")


def test_linked_messages_filter_and_cursor(tmp_path):
    _store(tmp_path)
    first = whatsapp_link.messages(root=tmp_path, limit=2)
    assert first["ok"] and [m["text"] for m in first["messages"]] == ["BABOOM: legend is off", "standard sheet title"]
    assert first["messages"][1]["group"] and first["messages"][0]["chat"] == "201000000001"
    rest = whatsapp_link.messages(since=first["next"], root=tmp_path)
    assert [m["text"] for m in rest["messages"]] == ["noted"] and rest["messages"][0]["from_me"]
    assert [m["name"] for m in whatsapp_link.messages("Sara", root=tmp_path)["messages"]] == ["Sara"]
    assert len(whatsapp_link.messages("+201000000001", root=tmp_path)["messages"]) == 2
    # A dead bridge process with stored credentials reads as linked but stopped.
    assert whatsapp_link.status(tmp_path)["state"] == "not_linked"


def test_chats_by_name_and_keep_only(tmp_path):
    _store(tmp_path)
    with sqlite3.connect(tmp_path / "whatsapp" / "link.sqlite3") as db:
        db.execute("CREATE TABLE names (jid TEXT PRIMARY KEY, name TEXT)")
        db.execute("INSERT INTO names VALUES ('1203630@g.us', 'Sample Group')")
        db.execute(whatsapp_link._OUTBOX)
    assert [c["chat_id"] for c in whatsapp_link.chats("Sample Group", root=tmp_path)] == ["1203630@g.us"]
    assert [c["chat_id"] for c in whatsapp_link.chats("Omar", root=tmp_path)] == ["201000000001@s.whatsapp.net"]
    kept = whatsapp_link.keep_only(["1203630@g.us"], root=tmp_path)
    assert kept["dropped"] == 2 and len(whatsapp_link.messages(root=tmp_path)["messages"]) == 1
    assert whatsapp_link.keep_only([], root=tmp_path) == {"ok": True, "chats": [], "dropped": 0}


def test_robot_reaction_asks_are_listed_and_closed(tmp_path):
    _store(tmp_path)
    with sqlite3.connect(tmp_path / "whatsapp" / "link.sqlite3") as db:
        db.execute("CREATE TABLE asks (id TEXT PRIMARY KEY, chat TEXT, target TEXT, ts INTEGER, state TEXT DEFAULT 'open')")
        db.execute("INSERT INTO asks (id, chat, target, ts) VALUES ('r1', '201000000001@s.whatsapp.net', 'a', 20)")
    (ask,) = whatsapp_link.asks(tmp_path)
    assert ask["message_id"] == "a" and ask["text"] == "BABOOM: legend is off" and not ask["message_from_me"]
    assert whatsapp_link.close_ask("r1", tmp_path) and whatsapp_link.asks(tmp_path) == []


def test_bridge_never_writes_library_console_output():
    source = (Path(whatsapp_link.__file__).resolve().parent.parent / "bridges" / "whatsapp" / "link.mjs").read_text(encoding="utf-8")
    assert "console.log = console.info = console.warn = console.debug = console.error = () => {}" in source


def test_link_key_is_dpapi_protected_and_travels_with_the_session(tmp_path):
    home = tmp_path / "whatsapp"
    key = whatsapp_link.link_key(home)
    assert len(key) == 64 and key.encode() not in (home / "auth.key").read_bytes()  # never stored in clear
    assert whatsapp_link.link_key(home) == key
    (home / "auth").mkdir()
    (home / "auth" / "creds.json").write_text("ah1:sealed", encoding="utf-8")
    (path, (_meta, content)), = whatsapp_link._session_items(tmp_path).items()
    other = tmp_path / "pc2"
    whatsapp_link._session_cache(path, content, other)
    assert whatsapp_link.link_key(other / "whatsapp") == key
    try:
        whatsapp_link.link_key(other / "whatsapp", "abcd")
        raise AssertionError("short key accepted")
    except ValueError:
        pass


def test_bridge_seals_credentials_and_never_logs_the_key():
    source = (Path(whatsapp_link.__file__).resolve().parent.parent / "bridges" / "whatsapp" / "link.mjs").read_text(encoding="utf-8")
    assert "aes-256-gcm" in source and "useMultiFileAuthState" not in source
    assert "delete process.env.ARCHHUB_WA_KEY" in source


def test_no_store_reports_not_linked(tmp_path):
    answer = whatsapp_link.messages(root=tmp_path)
    assert answer == {"ok": False, "state": "not_linked", "messages": [], "next": 0}


def test_bridge_sends_only_approved_outbox_rows():
    source = (Path(whatsapp_link.__file__).resolve().parent.parent / "bridges" / "whatsapp" / "link.mjs").read_text()
    assert source.count("sendMessage(") == 1 and "relayMessage" not in source
    assert "WHERE state = 'approved'" in source


def test_send_refuses_bad_input_and_an_unlinked_phone(tmp_path):
    _store(tmp_path)
    assert whatsapp_link.send("201000000001", "hi", root=tmp_path)["state"] == "refused"  # no full chat id
    assert whatsapp_link.send("201000000001@s.whatsapp.net", " ", root=tmp_path)["state"] == "refused"
    assert whatsapp_link.send("201000000001@s.whatsapp.net", "👍", kind="react", root=tmp_path)["state"] == "refused"
    assert whatsapp_link.send("x@s.whatsapp.net", "hi", kind="delete", root=tmp_path)["state"] == "refused"
    assert whatsapp_link.load_history(root=tmp_path)["state"] == "not_linked"
    # status.json names a dead process: nothing is queued while the link is down.
    assert whatsapp_link.send("201000000001@s.whatsapp.net", "hi", root=tmp_path)["state"] == "not_linked"
    assert whatsapp_link.messages(root=tmp_path)["messages"][0]["message_id"] == "a"


def test_session_follows_the_account_and_restores_on_another_pc(tmp_path):
    first, second = tmp_path / "pc1", tmp_path / "pc2"
    auth = first / "whatsapp" / "auth"
    auth.mkdir(parents=True)
    (auth / "creds.json").write_text('{"me": "x"}', encoding="utf-8")
    (auth / "pre-key-1.json").write_text('{"k": 1}', encoding="utf-8")
    items = whatsapp_link._session_items(first)
    (path, (_meta, content)), = items.items()
    assert path == "whatsapp-link/session.json"
    whatsapp_link._session_cache(path, content, second)
    assert (second / "whatsapp" / "auth" / "creds.json").read_text(encoding="utf-8") == '{"me": "x"}'
    assert (second / "whatsapp" / "auth" / "pre-key-1.json").exists()
    bad = json.dumps({"format": "archhub-whatsapp-link-1", "files": {"../evil.json": "{}"}}).encode()
    try:
        whatsapp_link._session_cache(path, bad, second)
        raise AssertionError("unsafe name accepted")
    except ValueError:
        pass
    whatsapp_link._session_drop(path, {}, second)
    assert not (second / "whatsapp" / "auth").exists()
    # A further number is its own account item and lands in its own folder on the other PC.
    extra = whatsapp_link.account_root("eg", first) / "whatsapp" / "auth"
    extra.mkdir(parents=True)
    (extra / "creds.json").write_text('{"me": "eg"}', encoding="utf-8")
    items = whatsapp_link._session_items(first)
    assert sorted(items) == ["whatsapp-link/eg.json", "whatsapp-link/session.json"]
    whatsapp_link._session_cache("whatsapp-link/eg.json", items["whatsapp-link/eg.json"][1], second)
    assert (whatsapp_link.account_root("eg", second) / "whatsapp" / "auth" / "creds.json").read_text(encoding="utf-8") == '{"me": "eg"}'


def test_reply_waits_for_approve_then_sends_exactly_once(monkeypatch):
    from nodelang.social_surface import SocialSurface

    class Store:
        held = {"state": {}}

        def read(self):
            return self.held

        def update(self, patch):
            self.held = {**self.held, **patch}

    sent = []
    monkeypatch.setattr(whatsapp_link, "send", lambda chat, text, **_: sent.append((chat, text)) or {"ok": True, "id": "WA1"})
    owner = SocialSurface(Store())
    card = owner.prepare_whatsapp_reply("201000000001@s.whatsapp.net", "Noted, fixing the legend", "Omar")
    assert card["status"] == "pending" and card["title"] == "Reply on WhatsApp to Omar" and sent == []
    try:
        owner.apply(card["id"], "wrong-digest", "approve")
        raise AssertionError("approved a different request")
    except ValueError:
        assert sent == []
    done = owner.apply(card["id"], card["input_digest"], "approve")
    assert done["status"] == "posted" and done["receipt"] == {"message_id": "WA1"}
    assert sent == [("201000000001@s.whatsapp.net", "Noted, fixing the legend")]
    assert owner.apply(card["id"], card["input_digest"], "approve")["status"] == "posted" and len(sent) == 1
    denied = owner.prepare_whatsapp_reply("1203630@g.us", "no", "Group")
    assert owner.apply(denied["id"], denied["input_digest"], "deny")["status"] == "denied" and len(sent) == 1
