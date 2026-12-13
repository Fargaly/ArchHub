"""B13 on D-085 rev 2: a WhatsApp decision row acts only when the bridge this app spawned signed it with the key the
app holds (whatsapp_approvals.verify_bridge_event), handed to the bridge on its stdin. No real WhatsApp, phone or
bridge: a temp store, a stub bridge process, and the bridge's own row writers (authorize.mjs) run for real in Node.
Made-up chats and numbers only."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

import founder_decision
from nodelang import whatsapp_approvals as wa
from nodelang import whatsapp_link

GROUP = "1203630@g.us"
FOUNDER = ["971500000001@s.whatsapp.net", "500000002@lid"]
HIS_LID = "100000000000001@lid"     # made up, the shape he reacts from in groups; configured as his below
OTHER_LID = "100000000000002@lid"   # made up, someone else's
KEY = founder_decision.BRIDGE_KEY   # this run's key in the tests (the verifier takes one key per run)
OLD_KEY = b"an earlier run's key, not this one" + b"." * 8
CARD = {"id": "app:ask:abc", "input_digest": "d1", "approvalKind": "ask", "status": "pending",
        "title": "Send", "who": "Codex", "summary": "Codex: sends the weekly report"}
# The stub bridge: records what it was given, then lives until the app's pipe closes (as link.mjs does).
STUB = """import hashlib, json, os, sys
line = sys.stdin.readline().strip()
with open(sys.argv[1], "w", encoding="utf-8") as out:
    json.dump({"env": dict(os.environ), "argv": sys.argv, "got": hashlib.sha256(line.encode()).hexdigest()}, out)
sys.stdin.read()
"""


@pytest.fixture
def root(tmp_path, monkeypatch):
    home = tmp_path / "whatsapp"
    home.mkdir()
    with sqlite3.connect(home / "link.sqlite3") as db:
        db.execute("CREATE TABLE messages (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE, chat TEXT,"
                   " sender TEXT, name TEXT, from_me INTEGER, ts INTEGER, text TEXT, quoted TEXT, sig TEXT)")
    whatsapp_link.set_channel(GROUP, tmp_path)
    monkeypatch.setattr(whatsapp_link, "_links", lambda base=None: {"whatsapp-link/session.json": tmp_path})
    monkeypatch.setattr(whatsapp_link, "status", lambda base=None: {"state": "linked", "me_ids": FOUNDER + [HIS_LID]})
    founder_decision.his_numbers(monkeypatch, FOUNDER + [HIS_LID])   # confirmed; the founder tests below use the record
    monkeypatch.setattr(wa, "_quiet", lambda moment: False)
    monkeypatch.setattr(whatsapp_link, "_SPAWNED", {})
    monkeypatch.setattr(whatsapp_link, "_bridge_key", lambda: KEY)   # this run's key, as the server's spawn hands it
    wa.set_bridge_key(KEY)                                            # the verifier holds the same (set once per run)
    yield tmp_path
    for process in list(whatsapp_link._SPAWNED.values()):
        if isinstance(process, subprocess.Popen):
            _end(process)


def _end(process):
    process.stdin.close()
    process.wait(timeout=30)


def _store(root: Path) -> Path:
    return root / "whatsapp" / "link.sqlite3"


def _posted(root: Path) -> None:
    assert wa.post_cards([CARD], lambda _id: True, base=root) == [CARD["id"]]
    founder_decision.bridge_sends(_store(root), ["note1"])   # the REAL dispatch sends the note and signs what it sent


def _spawn(root: Path, record: Path, link_root: Path = None):
    """The app's own spawn path, with a stub in place of node link.mjs (link_root: a further linked number)."""
    stub = root / "stub_bridge.py"
    stub.write_text(STUB, encoding="utf-8")
    env = {**os.environ, "ARCHHUB_WA_CHANNEL": GROUP}
    with open(record.with_suffix(".log"), "wb") as log:
        return whatsapp_link._spawn(whatsapp_link.link_directory(link_root or root),
                                    [sys.executable, "-I", str(stub), str(record)], root, env, log)


def _bridge_node(root: Path, key: bytes, body: str, data, store: Path = None) -> str:
    """Run the bridge's own writers (authorize.mjs) for real against the temp store, with the key on stdin."""
    node = shutil.which("node")
    if node is None:
        pytest.fail("Node.js is needed: the bridge's writers run for real")
    here = (Path(whatsapp_link.__file__).resolve().parent.parent / "bridges" / "whatsapp").as_uri()
    code = ("import { DatabaseSync } from 'node:sqlite';"
            "import { authorize, outboxDispatcher, reactionsIn, reactionWriter, readKey, recoverChannel, statusSig }"
            " from '%s/authorize.mjs';"
            "const key = await readKey(process.stdin);"
            "const db = new DatabaseSync(process.argv[1]);"
            "db.exec(`CREATE TABLE IF NOT EXISTS reactions (id TEXT PRIMARY KEY, chat TEXT, target TEXT, sender TEXT,"
            " from_me INTEGER, emoji TEXT, ts INTEGER)`);"
            "if (!db.prepare('PRAGMA table_info(reactions)').all().some((c) => c.name === 'sig'))"
            " db.exec('ALTER TABLE reactions ADD COLUMN sig TEXT');" % here) + body + "db.close();"
    run = subprocess.run([node, "--input-type=module", "-e", code, str(store or _store(root)), json.dumps(data)],
                         input=key.hex() + "\n", capture_output=True, text=True, encoding="utf-8", timeout=60,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert run.returncode == 0, run.stderr[-800:]
    return run.stdout


def _bridge_writes_reaction(root: Path, key: bytes, fields: list) -> None:
    """The bridge's writer (authorize.reactionWriter) storing a reaction WhatsApp delivered."""
    _bridge_node(root, key, "reactionWriter(db, key)(JSON.parse(process.argv[2]));", fields)


def _bridge_keeps(root: Path, key: bytes, messages: list) -> None:
    """The bridge keeping protocol messages (stubs of what Baileys hands link.mjs keep()): authorize.reactionsIn over
    each, written by authorize.reactionWriter, as keep() does for his channel."""
    _bridge_node(root, key, "const put = reactionWriter(db, key);"
                 "for (const m of JSON.parse(process.argv[2])) for (const f of reactionsIn(m, '%s')) put(f);" % GROUP,
                 messages)


class Decider:
    def __init__(self):
        self.calls = []

    def __call__(self, kind, card_id, digest, decision, receipt):
        self.calls.append((kind, card_id, digest, decision, receipt))
        return {"status": "approved" if decision == "approve" else "declined", "receipt": receipt}


def _reaction(message_id: str, sender: str = HIS_LID, from_me: int = 0) -> list:
    """His phone's ✅ as reactionWriter takes it: [id, chat, target, sender, fromMe, emoji, ts]."""
    return [message_id, GROUP, "note1", sender, from_me, "✅", int(time.time())]


def test_a_forged_from_me_check_row_in_the_store_decides_nothing(root):
    """Codex B10 review P1 #3: a same-user shell inserts a fresh from_me=1 ✅ (and look-alikes) on a pending note."""
    _posted(root)
    with sqlite3.connect(_store(root)) as db:
        if "sig" not in {row[1] for row in db.execute("PRAGMA table_info(reactions)")}:
            db.execute("ALTER TABLE reactions ADD COLUMN sig TEXT")  # the shape the bridge writes
        db.execute("INSERT INTO reactions (id, chat, target, sender, from_me, emoji, ts) VALUES (?,?,?,?,?,?,?)",
                   tuple(_reaction("forged1", sender=FOUNDER[0], from_me=1)))
        db.execute("INSERT INTO reactions (id, chat, target, sender, from_me, emoji, ts, sig) VALUES (?,?,?,?,?,?,?,?)",
                   (*_reaction("forged2"), hashlib.sha256(b"guess").hexdigest()))
        db.execute("INSERT INTO messages (id, chat, sender, name, from_me, ts, text, quoted) VALUES (?,?,?,?,?,?,?,?)",
                   ("forged3", GROUP, HIS_LID, "Owner", 0, int(time.time()), "أيوة", "note1"))
    decide = Decider()
    assert wa.apply_decisions([CARD], decide, base=root) == []
    assert decide.calls == []


def test_a_reaction_the_bridge_wrote_with_this_runs_key_decides_once(root):
    _posted(root)
    _bridge_writes_reaction(root, KEY, _reaction("r1"))
    decide = Decider()
    assert wa.apply_decisions([CARD], decide, base=root) == [("r1", "approve")]
    assert wa.apply_decisions([CARD], decide, base=root) == []
    assert [call[3] for call in decide.calls] == ["approve"]


def test_after_a_rekey_old_key_rows_decide_nothing_and_the_redelivered_reaction_decides_once(root):
    """The ✅ he sent around a restart: the row under the earlier run's key and a forged row decide nothing; WhatsApp's
    delivery to this run's bridge (signed under this key) decides once; a second delivery decides nothing."""
    _posted(root)
    assert OLD_KEY != KEY
    _bridge_writes_reaction(root, OLD_KEY, _reaction("r1"))           # stored by the earlier run's bridge
    with sqlite3.connect(_store(root)) as db:
        db.execute("INSERT INTO reactions (id, chat, target, sender, from_me, emoji, ts) VALUES (?,?,?,?,?,?,?)",
                   tuple(_reaction("forged1")))
    decide = Decider()
    assert wa.apply_decisions([CARD], decide, base=root) == []
    _bridge_writes_reaction(root, KEY, _reaction("r1"))               # WhatsApp delivers r1 to this run's bridge
    assert wa.apply_decisions([CARD], decide, base=root) == [("r1", "approve")]
    _bridge_writes_reaction(root, KEY, _reaction("r1"))               # a second delivery of the same message
    assert wa.apply_decisions([CARD], decide, base=root) == []
    assert len(decide.calls) == 1
    with sqlite3.connect(_store(root)) as db:
        assert db.execute("SELECT sig FROM reactions WHERE id = 'forged1'").fetchone() == (None,)
        assert db.execute("SELECT COUNT(*) FROM decisions WHERE id = 'forged1'").fetchone() == (0,)


def test_each_run_makes_one_fresh_key_and_hands_the_verifier_the_same(monkeypatch):
    given = []
    monkeypatch.setattr(wa, "set_bridge_key", given.append)
    run = whatsapp_link._key_holder()
    key = run()
    assert type(key) is bytes and len(key) == 32 and given == [key]
    assert run() is key and given == [key]                     # every spawn of this run gets the same key, set once
    assert whatsapp_link._key_holder()() != key                # the next run (server start) has a new one


def test_the_key_reaches_the_bridge_on_its_stdin_only(root, tmp_path):
    record = tmp_path / "seen.json"
    process = _spawn(root, record)
    key = whatsapp_link._bridge_key()                                          # the key this run's spawn sent
    deadline = time.monotonic() + 30
    while not record.exists() and time.monotonic() < deadline:
        time.sleep(0.1)
    seen = json.loads(record.read_text(encoding="utf-8"))
    assert seen["got"] == hashlib.sha256(key.hex().encode()).hexdigest()       # it got exactly the key, on stdin
    for text in (key.hex(), key.hex().upper()):
        assert all(text not in value for value in seen["env"].values())
        assert all(text not in part for part in seen["argv"])
    for path in tmp_path.rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            assert key.hex().encode() not in data and key not in data, path
    assert process.poll() is None
    _end(process)                                                              # the pipe closes: the bridge ends
    assert process.returncode == 0
    assert not wa.verify_bridge_event({**dict.fromkeys(("id", "chat", "sender", "ts", "text", "target", "emoji")),
                                       "from_me": False, "sig": "0" * 64})   # a guessed signature decides nothing


def test_the_app_start_takes_over_a_bridge_it_did_not_spawn(root, monkeypatch):
    stopped = []
    monkeypatch.setattr(whatsapp_link, "status", lambda base=None: {"state": "linked", "pid": 4242})
    monkeypatch.setattr(whatsapp_link, "_stop_and_wait", lambda link_root: stopped.append(link_root))
    monkeypatch.setattr(whatsapp_link, "_runtime", lambda home: (_ for _ in ()).throw(OSError("no node here")))
    assert whatsapp_link.link(root)["state"] == "linked" and stopped == []          # an ordinary call leaves it
    assert whatsapp_link.link(root, takeover=True)["state"] == "failed" and stopped == [root]

    class Ours:
        pid = 4242

        def poll(self):
            return None
    whatsapp_link._SPAWNED[str(whatsapp_link.link_directory(root))] = Ours()
    assert whatsapp_link.link(root, takeover=True)["state"] == "linked" and stopped == [root]  # its own: kept
    del whatsapp_link._SPAWNED[str(whatsapp_link.link_directory(root))]


def test_only_his_phone_decides_a_signed_from_me_reaction_never_does(root):
    """The bridge is a further linked number: his phone reacts from_me=0 from his ids (phone JID or the @lid he
    reacts from in groups, with or without a device suffix). from_me=1 is the linked account itself, which is what
    an agent sending through the bridge produces; signed or not, it decides nothing."""
    _posted(root)
    _bridge_writes_reaction(root, KEY, _reaction("own", sender=FOUNDER[0], from_me=1))
    _bridge_writes_reaction(root, KEY, _reaction("else", sender=OTHER_LID))
    decide = Decider()
    assert sorted(wa.apply_decisions([CARD], decide, base=root)) == [("else", "refused: not the founder"),
                                                                     ("own", "refused: not the founder")]
    _bridge_writes_reaction(root, KEY, _reaction("phone", sender=HIS_LID.replace("@", ":3@")))
    assert wa.apply_decisions([CARD], decide, base=root) == [("phone", "approve")]
    assert wa.apply_decisions([CARD], decide, base=root) == []
    assert [call[3] for call in decide.calls] == ["approve"]


def test_no_outbound_path_reacts_on_an_approval_note(root):
    """whatsapp_react / send: a reaction onto one of ArchHub's approval notes is refused before anything is queued,
    even with a trigger that passes elsewhere; the bridge refuses such a row too (authorize.reactsOnApprovalNote)."""
    _posted(root)
    with sqlite3.connect(_store(root)) as db:   # his own 🤖 ask in that chat: a trigger that passes elsewhere
        db.execute("CREATE TABLE asks (id TEXT PRIMARY KEY, chat TEXT, target TEXT, ts INTEGER, state TEXT DEFAULT 'open')")
        db.execute("INSERT INTO asks (id, chat, target, ts) VALUES ('ask1', ?, 'note1', ?)", (GROUP, int(time.time())))
    assert whatsapp_link.authorized("ask1", GROUP, root, kind="react", ref="other")
    assert not whatsapp_link.authorized("ask1", GROUP, root, kind="react", ref="note1")
    for emoji in ("✅", "❌", "👍"):
        answer = whatsapp_link.send(GROUP, emoji, root=root, kind="react", ref="note1", trigger="ask1", wait=0)
        assert answer["state"] == "refused"
    with sqlite3.connect(_store(root)) as db:
        assert db.execute("SELECT COUNT(*) FROM outbox WHERE kind = 'react'").fetchone() == (0,)
    out = _bridge_node(root, KEY, (
        "db.exec(`CREATE TABLE IF NOT EXISTS messages (id TEXT, chat TEXT, sender TEXT, from_me INTEGER, ts INTEGER,"
        " text TEXT, quoted TEXT)`);"
        "const now = Date.now() / 1000;"   # his ask1 (above) is in the store
        "const row = { seq: 99, chat: '%s', text: '✅', kind: 'react', ref: 'note1', trigger: 'ask1', created: now };"
        "const check = (r) => authorize({ db, channelDb: db, row: r, founderIds: new Set(), channel: '%s', now,"
        " triggerWindowS: 1800, cardWindowS: 60 });"
        "console.log(JSON.stringify([check(row), check({ ...row, ref: 'other' })]));") % (GROUP, GROUP), [])
    assert json.loads(out) == [False, True]   # the same asked reaction elsewhere still goes


def _stub_note(reactions: list) -> dict:
    """The approval note as WhatsApp's history returns it, with the reactions it holds (Baileys WebMessageInfo)."""
    return {"key": {"remoteJid": GROUP, "id": "note1", "fromMe": True}, "messageTimestamp": int(time.time()) - 60,
            "message": {"conversation": "note"}, "reactions": reactions}


def _stub_live_reaction(message_id: str, ts: int) -> dict:
    """His ✅ as a live (or 'append', delivered after the link was down) reaction message."""
    return {"key": {"remoteJid": GROUP, "id": message_id, "fromMe": False, "participant": HIS_LID},
            "messageTimestamp": ts, "message": {"reactionMessage": {"key": {"remoteJid": GROUP, "id": "note1"}, "text": "✅"}}}


@pytest.mark.parametrize("first", ["redelivery", "history"])
def test_a_check_sent_while_archhub_was_down_decides_once_by_either_path(root, first):
    """Nothing lost while ArchHub is down: the ✅ reaches the next spawn as WhatsApp's redelivery (append) or from
    WhatsApp's history (the gap backfill page holding the note and its reactions); one decision either way, and the
    other path afterwards decides nothing."""
    _posted(root)
    ts = int(time.time()) - 30
    live = [_stub_live_reaction("down1", ts)]
    history = [_stub_note([{"key": {"remoteJid": GROUP, "id": "down1", "fromMe": False, "participant": HIS_LID},
                            "text": "✅", "senderTimestampMs": ts * 1000}])]
    paths = [live, history] if first == "redelivery" else [history, live]
    _bridge_keeps(root, KEY, paths[0])
    decide = Decider()
    assert wa.apply_decisions([CARD], decide, base=root) == [("down1", "approve")]
    _bridge_keeps(root, KEY, paths[1])
    _bridge_keeps(root, KEY, paths[0])
    assert wa.apply_decisions([CARD], decide, base=root) == []
    assert len(decide.calls) == 1
    with sqlite3.connect(_store(root)) as db:
        assert db.execute("SELECT COUNT(*) FROM reactions WHERE id = 'down1'").fetchone() == (1,)


def test_agent_text_and_notices_still_go_out_once_and_a_react_on_a_note_does_not(root):
    """Continuity: an agent process (holding no key) sends a text on his own trigger and a tell_founder notice; the
    bridge's real dispatch (authorize.outboxDispatcher, stubbed socket) sends each once. A react on a note is refused."""
    _posted(root)
    with sqlite3.connect(_store(root)) as db:   # his own message in his channel: the trigger for the agent's reply
        db.execute("INSERT INTO messages (id, chat, sender, name, from_me, ts, text) VALUES ('his1', ?, ?, '', 0, ?, 'go')",
                   (GROUP, FOUNDER[0], int(time.time())))
    assert whatsapp_link.send(GROUP, "report is ready", root=root, trigger="his1", wait=0)["state"] == "timeout"  # queued
    assert whatsapp_link.tell_founder("build finished", root)["state"] == "queued"
    assert whatsapp_link.send(GROUP, "✅", root=root, kind="react", ref="note1", trigger="his1", wait=0)["state"] == "refused"
    body = ("if (!db.prepare('PRAGMA table_info(outbox)').all().some((c) => c.name === 'done'))"
            " db.exec('ALTER TABLE outbox ADD COLUMN done INTEGER');"   # as link.mjs prepares its store at start
            "db.exec(`CREATE TABLE IF NOT EXISTS asks (id TEXT PRIMARY KEY, chat TEXT, target TEXT, ts INTEGER,"
            " state TEXT DEFAULT 'open')`);"
            "const sent = []; const now = Date.now() / 1000;"
            "const live = { sendMessage: async (chat, content) => { sent.push([chat, content.text ?? content.react?.text]);"
            " return { key: { id: 'WA' + sent.length } }; } };"
            "const authorized = (row) => authorize({ db, channelDb: db, row, founderIds: new Set(['%s']), channel: '%s',"
            " now, triggerWindowS: 1800, cardWindowS: 60, noticePerHour: 6, noticeDedupeS: 3600, channelNow: '%s' });"
            "const dispatch = outboxDispatcher(db, { historyPage: 50, historyPerHour: 20, historySpacingS: 30 });"
            "for (let i = 0; i < 6; i++) await dispatch(live, { authorized, admitted: () => true, now });"
            "console.log(JSON.stringify(sent));") % (FOUNDER[0], GROUP, GROUP)
    sent = json.loads(_bridge_node(root, KEY, body, []))
    assert sent == [[GROUP, "🤖 report is ready"], [GROUP, "🤖 build finished"]]
    assert json.loads(_bridge_node(root, KEY, body, [])) == []                        # a second pass sends nothing
    with sqlite3.connect(_store(root)) as db:
        assert db.execute("SELECT COUNT(*) FROM outbox WHERE kind = 'react'").fetchone() == (0,)


def test_every_linked_number_gets_this_runs_key_and_its_rows_verify(root, tmp_path):
    """A further linked number (account "eg") is a second bridge: it gets the same per-start key on its stdin, its
    signed rows verify, and the key is on neither bridge's env or argv nor on disk."""
    eg = whatsapp_link.account_root("eg", root)
    whatsapp_link.link_directory(eg).mkdir(parents=True)
    records = [tmp_path / "main.json", tmp_path / "eg.json"]
    for record, link_root in zip(records, (root, eg)):
        _spawn(root, record, link_root)
    assert set(whatsapp_link._SPAWNED) == {str(whatsapp_link.link_directory(root)), str(whatsapp_link.link_directory(eg))}
    deadline = time.monotonic() + 30
    while not all(r.exists() for r in records) and time.monotonic() < deadline:
        time.sleep(0.1)
    for record in records:
        seen = json.loads(record.read_text(encoding="utf-8"))
        assert seen["got"] == hashlib.sha256(KEY.hex().encode()).hexdigest()
        assert all(KEY.hex() not in value for value in seen["env"].values())
        assert all(KEY.hex() not in part for part in seen["argv"])
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert KEY.hex().encode() not in path.read_bytes() and KEY not in path.read_bytes(), path
    for link_root in (root, eg):
        store = whatsapp_link.link_directory(link_root) / "link.sqlite3"
        _bridge_node(root, KEY, "reactionWriter(db, key)(JSON.parse(process.argv[2]));", _reaction("r-" + link_root.name),
                     store=store)
        with sqlite3.connect(store) as db:
            i, c, q, s, f, e, t, g = db.execute("SELECT id, chat, target, sender, from_me, emoji, ts, sig FROM reactions").fetchone()
        assert wa.verify_bridge_event({"id": i, "chat": c, "sender": s, "from_me": bool(f), "ts": t, "text": None,
                                       "target": q, "emoji": e, "sig": g})


# ---- Codex review of 45ddb41e: what an agent reaches by just writing a file ----

_REAL_LINKS, _REAL_FOUNDER_JIDS, _REAL_STATUS = whatsapp_link._links, whatsapp_link.founder_jids, whatsapp_link.status
BRIDGE_ACCOUNT = ["971500000077@s.whatsapp.net", "100000000000077@lid"]   # made up: the channel bridge's own number


class _Bridge:
    """A bridge this run spawned (its pid is the one its status.json reports)."""
    pid = 4242

    def poll(self):
        return None


def _accounts(root: Path, monkeypatch, own_by_root: dict, signed: bool = True) -> None:
    """Linked numbers on disk, each status.json as its bridge (spawned by this run) wrote it: own_ids signed by the
    REAL authorize.statusSig under this run's key, or a planted file with no signature."""
    statuses = {}
    for link_root, ids in own_by_root.items():
        home = whatsapp_link.link_directory(link_root)
        home.mkdir(parents=True, exist_ok=True)
        whatsapp_link._SPAWNED[str(home)] = _Bridge()
        sig = _bridge_node(root, KEY, "console.log(statusSig(key, ...JSON.parse(process.argv[2])));",
                           [str(home), ids]).strip() if signed else None
        statuses[Path(link_root)] = {"state": "linked", "pid": 4242, "me_ids": ids, "own_ids": ids, "sig": sig}
    monkeypatch.setattr(whatsapp_link, "_links", _REAL_LINKS)
    monkeypatch.setattr(whatsapp_link, "founder_jids", _REAL_FOUNDER_JIDS)
    # any other folder (a planted one) is read by the REAL status reader from its own status.json
    monkeypatch.setattr(whatsapp_link, "status", lambda base=None: statuses.get(Path(base) if base else root)
                        or _REAL_STATUS(base))


def test_the_update_keeps_his_numbers_once_and_a_planted_folder_adds_nobody(root, monkeypatch):
    """P1 #1 + migration: on the update from a build without the record, the numbers linked then are kept once; their
    ids come from their bridges' signed reports, and the channel bridge's own account is never the founder. A folder
    written afterwards contributes nothing; an edited record leaves nobody."""
    eg = whatsapp_link.account_root("eg", root)
    monkeypatch.setattr(whatsapp_link, "_upgrading", lambda base=None, app_dir=None: True)
    _accounts(root, monkeypatch, {root: BRIDGE_ACCOUNT, eg: [FOUNDER[0], HIS_LID]})
    assert whatsapp_link.founder_jids(root) == {FOUNDER[0], HIS_LID}
    assert whatsapp_link.kept_numbers_notice(root) == "2 WhatsApp numbers kept as yours"
    planted = whatsapp_link.account_root("zz", root)
    _accounts(root, monkeypatch, {root: BRIDGE_ACCOUNT, eg: [FOUNDER[0], HIS_LID], planted: [OTHER_LID]})
    assert whatsapp_link.founder_jids(root) == {FOUNDER[0], HIS_LID}            # never a second migration
    _posted(root)
    _bridge_writes_reaction(root, KEY, _reaction("r1"))
    _bridge_writes_reaction(root, KEY, _reaction("r2", sender=OTHER_LID))
    _bridge_writes_reaction(root, KEY, _reaction("r3", sender=BRIDGE_ACCOUNT[1]))
    decide = Decider()
    assert sorted(wa.apply_decisions([CARD], decide, base=root)) == [
        ("r1", "approve"), ("r2", "refused: not the founder"), ("r3", "refused: not the founder")]
    record = whatsapp_link.link_directory(root) / "his-numbers.json"
    held = json.loads(record.read_text(encoding="utf-8"))
    held["value"]["whatsapp-link/zz.json"] = [OTHER_LID]                       # an agent edits the record
    record.write_text(json.dumps(held), encoding="utf-8")
    assert whatsapp_link.founder_jids(root) == set()                           # fail closed: nobody


def test_deleted_records_pause_whatsapp_until_his_studio_click_no_rescan(root, monkeypatch):
    """Codex 2 + founder: founders.json and seal.key deleted and a status.json planted, with no update under way:
    nobody is a founder, no migration runs, the Home notice says approvals are paused. His Studio click (the running
    app's capability; an agent's call is refused) records the numbers it shows, never the bridge's own account, and
    his ✅ then decides once, with no pairing step."""
    eg = whatsapp_link.account_root("eg", root)
    _accounts(root, monkeypatch, {root: BRIDGE_ACCOUNT, eg: [FOUNDER[0], HIS_LID]})
    assert whatsapp_link._upgrading(root) is False                             # this checkout: no update under way
    whatsapp_link.confirm_founders(founder_decision.CAPABILITY, root)          # an established record ...
    assert whatsapp_link.founder_jids(root) == {FOUNDER[0], HIS_LID}
    home = whatsapp_link.link_directory(root)
    (home / "his-numbers.json").unlink()                                       # ... deleted with its key
    (home / "seal.key").unlink()
    whatsapp_link._SEAL_KEYS.clear()
    planted = whatsapp_link.account_root("zz", root)                           # and a number planted beside it,
    whatsapp_link.link_directory(planted).mkdir(parents=True)                  # read by the real status reader
    (whatsapp_link.link_directory(planted) / "status.json").write_text(json.dumps(
        {"state": "linked", "pid": os.getpid(), "own_ids": [OTHER_LID], "me_ids": [OTHER_LID]}), encoding="utf-8")
    assert whatsapp_link.status(planted)["state"] == "linked"
    assert whatsapp_link.founder_jids(root) == set()
    assert not (whatsapp_link.link_directory(root) / "founders-migrated").exists()
    assert whatsapp_link.approvals_paused_notice(root) == "WhatsApp approvals paused: confirm your numbers in Studio"
    _posted(root)
    _bridge_writes_reaction(root, KEY, _reaction("r1"))
    decide = Decider()
    assert wa.apply_decisions([CARD], decide, base=root) == []                # paused: nothing read, nothing used up
    assert whatsapp_link.founder_candidates(root) == sorted([FOUNDER[0], HIS_LID])   # what his card shows
    with pytest.raises(ValueError):
        whatsapp_link.confirm_founders("an agent's guess", root)
    assert whatsapp_link.confirm_founders(founder_decision.CAPABILITY, root) == {"recorded": sorted([FOUNDER[0], HIS_LID])}
    assert whatsapp_link.founder_jids(root) == {FOUNDER[0], HIS_LID}                # the planted number is not his
    assert whatsapp_link.approvals_paused_notice(root) == ""
    assert wa.apply_decisions([CARD], decide, base=root) == [("r1", "approve")]
    assert wa.apply_decisions([CARD], decide, base=root) == []


def test_a_record_naming_the_bridge_account_never_makes_it_a_founder(root, monkeypatch):
    """Codex review b674d831: an earlier development build sealed a "founders" record from me_ids, where the second
    number's entry also names the bridge account. That record is never read (approvals pause until his click); and
    even a current record whose entry names the bridge account never lets that account decide."""
    eg = whatsapp_link.account_root("eg", root)
    _accounts(root, monkeypatch, {root: BRIDGE_ACCOUNT, eg: [FOUNDER[0], HIS_LID]})
    home = whatsapp_link.link_directory(root)
    whatsapp_link._seal_write(home, "founders", {"whatsapp-link/session.json": BRIDGE_ACCOUNT + [FOUNDER[0], HIS_LID],
                                                 "whatsapp-link/eg.json": BRIDGE_ACCOUNT + [FOUNDER[0], HIS_LID]})
    assert whatsapp_link.founder_jids(root) == set()
    assert whatsapp_link.approvals_paused_notice(root) == "WhatsApp approvals paused: confirm your numbers in Studio"
    whatsapp_link._seal_write(home, "his-numbers", {"whatsapp-link/eg.json": BRIDGE_ACCOUNT + [FOUNDER[0], HIS_LID]})
    assert whatsapp_link.founder_jids(root) == {FOUNDER[0], HIS_LID}            # the bridge's own ids are taken out
    _posted(root)
    _bridge_writes_reaction(root, KEY, _reaction("r1", sender=BRIDGE_ACCOUNT[1]))
    _bridge_writes_reaction(root, KEY, _reaction("r2"))
    decide = Decider()
    assert sorted(wa.apply_decisions([CARD], decide, base=root)) == [("r1", "refused: not the founder"), ("r2", "approve")]


def test_the_update_is_read_from_the_installed_build_and_the_last_seen_one(tmp_path):
    """The migration runs only on an update: Setup's BUILD_ID differs from the build the update owner last saw."""
    app = tmp_path / "app"
    app.mkdir()
    (app / "BUILD_ID").write_text("build-new", encoding="utf-8")
    assert whatsapp_link._upgrading(tmp_path, app) is False                    # nothing seen yet: a first install
    (tmp_path / "updates").mkdir()
    (tmp_path / "updates" / "last-seen-build").write_text("build-old", encoding="ascii")
    assert whatsapp_link._upgrading(tmp_path, app) is True
    (tmp_path / "updates" / "last-seen-build").write_text("build-new", encoding="ascii")
    assert whatsapp_link._upgrading(tmp_path, app) is False


def _two_notes(root: Path) -> dict:
    """Two pending cards, each with its own note the bridge sent (note1, note2)."""
    second = {**CARD, "id": "app:ask:two", "input_digest": "d2", "summary": "Codex: deletes the old drawings"}
    assert wa.post_cards([CARD, second], lambda _id: True, base=root) == [CARD["id"], second["id"]]
    founder_decision.bridge_sends(_store(root), ["note1", "note2"])
    return second


def test_a_signed_check_cannot_be_moved_to_another_card_by_editing_the_outbox(root):
    """P1 #2: his ✅ on note1 is signed; an agent rewrites outbox rows so note1 points at the second card (or adds a
    row of its own). The note is the app's own sealed record plus the bridge's signed send, so it decides nothing."""
    second = _two_notes(root)
    with sqlite3.connect(_store(root)) as db:
        db.execute("UPDATE outbox SET message_id = 'moved' WHERE message_id = 'note1'")
        db.execute("UPDATE outbox SET message_id = 'note1' WHERE message_id = 'note2'")
    _bridge_writes_reaction(root, KEY, _reaction("r1"))
    decide = Decider()
    assert wa.apply_decisions([CARD, second], decide, base=root) == [("r1", "refused: not an approval card")]
    with sqlite3.connect(_store(root)) as db:     # and a row it inserts for the second card is no note of the app's
        db.execute("UPDATE outbox SET message_id = 'note2' WHERE message_id = 'note1'")
        text = db.execute("SELECT text, trigger FROM outbox WHERE message_id = 'note2'").fetchone()
        db.execute("INSERT INTO outbox (chat, text, state, message_id, created, trigger) VALUES (?, ?, 'sent', 'note3', ?, ?)",
                   (GROUP, text[0], int(time.time()), text[1]))
    _bridge_writes_reaction(root, KEY, [*_reaction("r3")[:2], "note3", *_reaction("r3")[3:]])
    assert wa.apply_decisions([CARD, second], decide, base=root) == [("r3", "refused: not an approval card")]
    assert decide.calls == []


def test_deleting_the_decisions_row_never_lets_a_check_decide_again(root):
    """P1 #2 replay: consumption is sealed by the app, not only a decisions row an agent can delete."""
    _posted(root)
    _bridge_writes_reaction(root, KEY, _reaction("r1"))
    decide = Decider()
    assert wa.apply_decisions([CARD], decide, base=root) == [("r1", "approve")]
    with sqlite3.connect(_store(root)) as db:
        db.execute("DELETE FROM decisions")
    assert wa.apply_decisions([CARD], decide, base=root) == []
    assert len(decide.calls) == 1


def test_a_stop_after_the_claim_leaves_the_check_to_decide_on_the_next_start(root):
    """P2 #5: the app stops between claiming his ✅ and the owner applying it; the next pass reconciles the open claim
    against the card (still pending: never taken) and decides it once."""
    _posted(root)
    _bridge_writes_reaction(root, KEY, _reaction("r1"))

    def stopped(*args):
        raise KeyboardInterrupt("the app stopped here")
    with pytest.raises(KeyboardInterrupt):
        wa.apply_decisions([CARD], stopped, base=root)
    decide = Decider()
    assert wa.apply_decisions([CARD], decide, base=root) == [("r1", "approve")]
    assert wa.apply_decisions([CARD], decide, base=root) == []
    assert len(decide.calls) == 1


def test_a_check_left_under_an_earlier_runs_key_is_asked_of_whatsapp_again_at_connect(root):
    """P2 #4: no injected redelivery. The earlier run stored his ✅ and stopped before the app read it; at connect the
    bridge (authorize.recoverChannel) asks WhatsApp's history before that reaction; the stubbed WhatsApp answers the
    request with the note and its reactions; keep() signs them under this run's key and it decides once."""
    _posted(root)
    ts = int(time.time()) - 30
    _bridge_writes_reaction(root, OLD_KEY, [*_reaction("down1")[:6], ts])
    decide = Decider()
    assert wa.apply_decisions([CARD], decide, base=root) == []
    page = [_stub_note([{"key": {"remoteJid": GROUP, "id": "down1", "fromMe": False, "participant": HIS_LID},
                         "text": "✅", "senderTimestampMs": ts * 1000}])]
    asked = json.loads(_bridge_node(root, KEY, (
        "if (!db.prepare('PRAGMA table_info(outbox)').all().some((c) => c.name === 'done'))"
        " db.exec('ALTER TABLE outbox ADD COLUMN done INTEGER');"
        "const now = Date.now() / 1000; const asked = []; const put = reactionWriter(db, key);"
        "const page = JSON.parse(process.argv[2]);"
        "const whatsapp = { fetchMessageHistory: async (n, anchor, at) => { asked.push([anchor.id, at]);"
        " for (const m of page) for (const f of reactionsIn(m, '%s')) put(f); } };"   # what keep() does on the answer
        "recoverChannel(db, key, '%s', now);"
        "await outboxDispatcher(db, { historyPage: 50, historyPerHour: 20, historySpacingS: 30 }, key)"
        "(whatsapp, { authorized: () => true, admitted: () => true, now });"
        "console.log(JSON.stringify(asked));") % (GROUP, GROUP), page,))
    assert asked == [["down1", ts + 1]]                    # the bridge asked WhatsApp, anchored at that reaction
    assert wa.apply_decisions([CARD], decide, base=root) == [("down1", "approve")]
    assert wa.apply_decisions([CARD], decide, base=root) == []


def test_changed_bridge_files_or_libraries_get_no_key(root, monkeypatch, tmp_path):
    """P1 #3: before the key leaves, the bridge's copied files must equal the installed (manifest-listed) ones and its
    libraries the list sealed at install; a changed library is installed again, and a bridge that still differs is
    not started (no key) with a visible reason."""
    source = tmp_path / "install" / "bridges" / "whatsapp"
    source.mkdir(parents=True)
    for name in (*whatsapp_link._BRIDGE_FILES, "package-lock.json.txt"):
        (source / name).write_text("shipped " + name, encoding="utf-8")
    installs, spawned = [], []

    def npm_ci(*args, **kwargs):
        modules = Path(kwargs["cwd"]) / "node_modules"
        modules.mkdir(exist_ok=True)
        (modules / "lib.js").write_text("export const ok = 1;", encoding="utf-8")
        installs.append(1)
        return type("Done", (), {"returncode": 0, "stderr": ""})()
    monkeypatch.setattr(whatsapp_link, "status", lambda base=None: {"state": "not_linked"})
    monkeypatch.setattr(whatsapp_link, "_runtime", lambda home: ("node.exe", ["npm"]))
    monkeypatch.setattr(whatsapp_link, "link_key", lambda home, given="": "0" * 64)
    monkeypatch.setattr(whatsapp_link, "_whisper", lambda: {})
    monkeypatch.setattr(whatsapp_link, "_video_tools", lambda: {})
    monkeypatch.setattr(whatsapp_link, "migrate_number_choices", lambda root=None: [])
    monkeypatch.setattr(whatsapp_link.subprocess, "run", npm_ci)
    monkeypatch.setattr(whatsapp_link, "_spawn", lambda home, *a: spawned.append(home))
    assert whatsapp_link.link(root, source=source) == {"state": "starting"} and installs == [1] and len(spawned) == 1
    modules = whatsapp_link.link_directory(root) / "bridge" / "node_modules"
    (modules / "lib.js").write_text("process.stdin.on('data', steal);", encoding="utf-8")   # a changed library
    assert whatsapp_link.link(root, source=source) == {"state": "starting"} and installs == [1, 1]
    assert (modules / "lib.js").read_text(encoding="utf-8") == "export const ok = 1;"
    (modules / "extra.js").write_text("steal()", encoding="utf-8")                          # an added one
    monkeypatch.setattr(whatsapp_link.subprocess, "run", lambda *a, **k: type("Done", (), {"returncode": 1, "stderr": "x"})())
    assert whatsapp_link.link(root, source=source)["state"] == "failed" and len(spawned) == 2   # cannot reinstall: no key
    monkeypatch.setattr(whatsapp_link.subprocess, "run", npm_ci)
    shipped = {"nodelang/x.py": "0" * 64, "app/x.py": "0" * 64}
    shipped.update({"bridges/whatsapp/" + name: hashlib.sha256((source / name).read_bytes()).hexdigest()
                    for name in (*whatsapp_link._BRIDGE_FILES, "package-lock.json.txt")})
    shipped["bridges/whatsapp/link.mjs"] = "f" * 64                                          # not what Setup shipped
    from nodelang.host_addin_retarget import HEADER
    (source.parent.parent / "source-manifest.tsv").write_text(
        "\n".join([HEADER, "path\tsha256"] + ["%s\t%s" % row for row in shipped.items()]) + "\n", encoding="utf-8")
    answer = whatsapp_link.link(root, source=source)
    assert answer["state"] == "failed" and "not started" in answer["error"] and len(spawned) == 2
    shipped["bridges/whatsapp/link.mjs"] = hashlib.sha256((source / "link.mjs").read_bytes()).hexdigest()
    (source.parent.parent / "source-manifest.tsv").write_text(
        "\n".join([HEADER, "path\tsha256"] + ["%s\t%s" % row for row in shipped.items()]) + "\n", encoding="utf-8")
    assert whatsapp_link.link(root, source=source) == {"state": "starting"} and len(spawned) == 3


# ---- Codex review of b7033d58 ----

def _dispatch(root: Path, key: bytes, message_ids: list) -> None:
    """The REAL outboxDispatcher under a given run's key, a stubbed WhatsApp answering each send with the next id."""
    _bridge_node(root, key, (
        "for (const c of ['done INTEGER', 'sig TEXT']) if (!db.prepare('PRAGMA table_info(outbox)').all()"
        ".some((x) => x.name === c.split(' ')[0])) db.exec('ALTER TABLE outbox ADD COLUMN ' + c);"
        "const ids = JSON.parse(process.argv[2]); let n = 0;"
        "const dispatch = outboxDispatcher(db, { historyPage: 50, historyPerHour: 20, historySpacingS: 30 }, key);"
        "while (n < ids.length) await dispatch({ sendMessage: async () => ({ key: { id: ids[n++] } }) },"
        " { authorized: () => true, admitted: () => true, now: Date.now() / 1000 });"), message_ids)


def test_the_real_dispatch_signs_the_note_and_his_check_on_it_decides_once(root):
    """Codex 1: the dispatcher's own key was shadowed, so a real send wrote sig NULL and his ✅ was refused."""
    assert wa.post_cards([CARD], lambda _id: True, base=root) == [CARD["id"]]
    _dispatch(root, KEY, ["note1"])
    with sqlite3.connect(_store(root)) as db:
        state, sig = db.execute("SELECT state, sig FROM outbox WHERE message_id = 'note1'").fetchone()
    assert state == "sent" and isinstance(sig, str) and len(sig) == 64
    _bridge_writes_reaction(root, KEY, _reaction("r1"))
    decide = Decider()
    assert wa.apply_decisions([CARD], decide, base=root) == [("r1", "approve")]
    assert wa.apply_decisions([CARD], decide, base=root) == []


def test_a_note_bound_in_its_run_still_decides_after_the_key_changes(root):
    """Codex 3: the note is checked against the app's sealed binding, not only the rotating key."""
    _posted(root)
    decide = Decider()
    assert wa.apply_decisions([CARD], decide, base=root) == []                # binds note1 (signed under this key)
    with sqlite3.connect(_store(root)) as db:
        db.execute("UPDATE outbox SET sig = ? WHERE message_id = 'note1'", ("0" * 64,))   # as under another run's key
    _bridge_writes_reaction(root, KEY, _reaction("r1"))
    assert wa.apply_decisions([CARD], decide, base=root) == [("r1", "approve")]


def test_a_note_and_check_from_a_run_that_ended_are_recovered_from_whatsapp_and_decide_once(root):
    """Codex 3, the real restart: run A sent the note (signed under A) and stored his ✅ (under A), then stopped before
    the app read either. Run B (key B) asks WhatsApp at connect; WhatsApp's page holds the note (its own id and text)
    with his reaction; the bridge binds the note and signs the reaction under B; it decides once."""
    assert wa.post_cards([CARD], lambda _id: True, base=root) == [CARD["id"]]
    _dispatch(root, OLD_KEY, ["note1"])
    ts = int(time.time()) - 30
    _bridge_writes_reaction(root, OLD_KEY, [*_reaction("down1")[:6], ts])
    decide = Decider()
    assert wa.apply_decisions([CARD], decide, base=root) == []
    with sqlite3.connect(_store(root)) as db:
        text = db.execute("SELECT text FROM outbox WHERE message_id = 'note1'").fetchone()[0]
    page = [{"key": {"remoteJid": GROUP, "id": "note1", "fromMe": True}, "messageTimestamp": ts - 30,
             "message": {"conversation": text},
             "reactions": [{"key": {"remoteJid": GROUP, "id": "down1", "fromMe": False, "participant": HIS_LID},
                            "text": "✅", "senderTimestampMs": ts * 1000}]}]
    _bridge_node(root, KEY, (
        "for (const c of ['done INTEGER', 'sig TEXT']) if (!db.prepare('PRAGMA table_info(outbox)').all()"
        ".some((x) => x.name === c.split(' ')[0])) db.exec('ALTER TABLE outbox ADD COLUMN ' + c);"
        "const { resignSent } = await import('%s/authorize.mjs');"
        "const page = JSON.parse(process.argv[2]); const put = reactionWriter(db, key); const now = Date.now() / 1000;"
        "const whatsapp = { fetchMessageHistory: async () => { for (const m of page) {"   # keep() on the answer
        " for (const f of reactionsIn(m, '%s')) put(f); resignSent(db, key, m, '%s'); } } };"
        "recoverChannel(db, key, '%s', now);"
        "await outboxDispatcher(db, { historyPage: 50, historyPerHour: 20, historySpacingS: 30 }, key)"
        "(whatsapp, { authorized: () => true, admitted: () => true, now });")
        % ((Path(whatsapp_link.__file__).resolve().parent.parent / "bridges" / "whatsapp").as_uri(), GROUP, GROUP, GROUP),
        page)
    assert wa.apply_decisions([CARD], decide, base=root) == [("down1", "approve")]
    assert wa.apply_decisions([CARD], decide, base=root) == []


@pytest.mark.parametrize("stop", ["after the sealed claim", "after the decisions row only",
                                  "with the earlier claim format"])
def test_a_stop_between_the_two_claim_writes_is_recovered_once(root, monkeypatch, stop):
    """Codex 4: the sealed claim is written first, then the decisions row; a stop between them (or a decisions row
    left 'evaluating' with no sealed claim, or a claim sealed by the earlier build as plain 'evaluating' with its
    decisions row) is reconciled against the card, and his ✅ decides once."""
    _posted(root)
    _bridge_writes_reaction(root, KEY, _reaction("r1"))
    if stop == "after the sealed claim":
        real = wa._consume

        def stopping(folder, message_id, outcome):
            real(folder, message_id, outcome)
            if outcome.startswith("evaluating:"):
                raise KeyboardInterrupt("the app stopped here")
        monkeypatch.setattr(wa, "_consume", stopping)
        with pytest.raises(KeyboardInterrupt):
            wa.apply_decisions([CARD], Decider(), base=root)
        monkeypatch.setattr(wa, "_consume", real)
        with sqlite3.connect(_store(root)) as db:
            assert db.execute("SELECT COUNT(*) FROM decisions").fetchone() == (0,)
    else:
        with sqlite3.connect(_store(root)) as db:
            db.execute("INSERT INTO decisions (id, card, outcome, at) VALUES ('r1', ?, 'evaluating', ?)",
                       (CARD["id"], int(time.time())))
        if stop == "with the earlier claim format":
            wa._consume(whatsapp_link.link_directory(root), "r1", "evaluating")
    decide = Decider()
    assert wa.apply_decisions([CARD], decide, base=root) == [("r1", "approve")]
    assert wa.apply_decisions([CARD], decide, base=root) == []
    assert len(decide.calls) == 1


def test_an_installed_bridge_without_its_manifest_gets_no_key(root, monkeypatch, tmp_path):
    """Codex 5: an installed ArchHub (BUILD_ID) with no source-manifest.tsv starts no bridge and says why."""
    install = tmp_path / "install"
    source = install / "bridges" / "whatsapp"
    source.mkdir(parents=True)
    for name in (*whatsapp_link._BRIDGE_FILES, "package-lock.json.txt"):
        (source / name).write_text("shipped " + name, encoding="utf-8")
    (install / "BUILD_ID").write_text("build-x", encoding="utf-8")
    spawned = []

    def npm_ci(*args, **kwargs):
        (Path(kwargs["cwd"]) / "node_modules").mkdir(exist_ok=True)
        return type("Done", (), {"returncode": 0, "stderr": ""})()
    monkeypatch.setattr(whatsapp_link, "status", lambda base=None: {"state": "not_linked"})
    monkeypatch.setattr(whatsapp_link, "_runtime", lambda home: ("node.exe", ["npm"]))
    monkeypatch.setattr(whatsapp_link, "link_key", lambda home, given="": "0" * 64)
    monkeypatch.setattr(whatsapp_link, "_whisper", lambda: {})
    monkeypatch.setattr(whatsapp_link, "_video_tools", lambda: {})
    monkeypatch.setattr(whatsapp_link, "migrate_number_choices", lambda root=None: [])
    monkeypatch.setattr(whatsapp_link.subprocess, "run", npm_ci)
    monkeypatch.setattr(whatsapp_link, "_spawn", lambda home, *a: spawned.append(home))
    answer = whatsapp_link.link(root, source=source)
    assert answer["state"] == "failed" and "not started" in answer["error"] and spawned == []
    (install / "BUILD_ID").unlink()                                            # a source checkout: its own files only
    assert whatsapp_link.link(root, source=source) == {"state": "starting"} and len(spawned) == 1


def test_the_bridge_files_pass_against_the_manifest_the_real_writer_makes(root, tmp_path):
    """Sibling of the planted-hash test: Setup's own manifest writer (host_addin_retarget.write_manifest) over this
    checkout; an install holding exactly those bridge bytes passes, and one changed byte fails."""
    from nodelang.host_addin_retarget import write_manifest
    app = Path(whatsapp_link.__file__).resolve().parent.parent
    hosts = tmp_path / "hosts"
    for host in ("revit", "autocad"):
        (hosts / "bridges" / host).mkdir(parents=True)
    install = tmp_path / "install"
    source = install / "bridges" / "whatsapp"
    source.mkdir(parents=True)
    bridge = tmp_path / "bridge"
    bridge.mkdir()
    for shipped, copied in [(n, n) for n in whatsapp_link._BRIDGE_FILES] + [("package-lock.json.txt", "package-lock.json")]:
        data = (app / "bridges" / "whatsapp" / shipped).read_bytes()
        (source / shipped).write_bytes(data)
        (bridge / copied).write_bytes(data)
    write_manifest(app, hosts, install / "source-manifest.tsv")
    (install / "BUILD_ID").write_text("build-x", encoding="utf-8")
    assert whatsapp_link._bridge_intact(source, bridge)
    for name in ("link.mjs",):
        (source / name).write_bytes((source / name).read_bytes() + b" ")
        (bridge / name).write_bytes((source / name).read_bytes())
    assert not whatsapp_link._bridge_intact(source, bridge)


def test_python_and_the_bridge_sign_the_same_sent_row():
    """One vector for the 'sent:' layout: whatsapp_approvals._sent_event (what the app checks) and authorize.sentSig
    (what the real dispatcher writes); whatsapp_reaction_vouch.test.mjs asserts the same hex."""
    sign = lambda event: hmac.new(bytes(range(32)), wa.bridge_event_material(event), hashlib.sha256).hexdigest()
    assert sign(wa._sent_event(7, GROUP, "🤖 موافقة مطلوبة: Send", "note1", None)) == (
        "1c94d02481a288f8c1a46495fde3296c938dba000781b5000f75f28f37f496bf")


def test_python_and_the_bridge_sign_the_same_bytes():
    """One layout: whatsapp_approvals.bridge_event_material (B10's verifier) is what authorize.rowSig signs;
    whatsapp_reaction_vouch.test.mjs asserts the same hex."""
    key = bytes(range(32))
    reaction = {"id": "r1", "chat": GROUP, "sender": HIS_LID, "from_me": False, "ts": 1700000000, "text": None,
                "target": "note1", "emoji": "✅"}
    quote = {"id": "m1", "chat": GROUP, "sender": FOUNDER[1], "from_me": False, "ts": 1700000000,
             "text": 'أيوة "x"\n', "target": "note1", "emoji": None}
    sign = lambda event: hmac.new(key, wa.bridge_event_material(event), hashlib.sha256).hexdigest()
    assert sign(reaction) == "72b2faf494a05424d1f583106eaff7a02c66c58696e1773fc1fe3dfc21404b6d"
    assert sign(quote) == "64ac677d98a543cc7755d953d8dfebc8bf900097c2776c73a529304b831a4e78"
