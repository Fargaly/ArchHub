"""Approve cards decided from the founder's WhatsApp channel (whatsapp_approvals). No real WhatsApp: the bridge's
store is a temp SQLite file, and "the bridge sent it" is simulated by marking the outbox row sent."""
from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path

import pytest

from nodelang import whatsapp_approvals as wa
from nodelang import whatsapp_link

GROUP = "1203630@g.us"
FOUNDER = ["971500000001@s.whatsapp.net", "500000002@lid"]
STRANGER = "201099999999@s.whatsapp.net"
CARD = {"id": "app:ask:abc", "input_digest": "d1", "approvalKind": "ask", "status": "pending",
        "title": "Send", "who": "Codex", "summary": "Codex: sends the weekly report to the client"}


@pytest.fixture
def root(tmp_path, monkeypatch):
    home = tmp_path / "whatsapp"
    home.mkdir()
    with sqlite3.connect(home / "link.sqlite3") as db:
        db.execute("CREATE TABLE messages (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE, chat TEXT,"
                   " sender TEXT, name TEXT, from_me INTEGER, ts INTEGER, text TEXT, quoted TEXT)")
    (home / "status.json").write_text(json.dumps({"state": "linked", "pid": 0, "me_ids": FOUNDER}), encoding="utf-8")
    whatsapp_link.set_channel(GROUP, tmp_path)
    monkeypatch.setattr(whatsapp_link, "_links", lambda base=None: {"whatsapp-link/session.json": tmp_path})
    monkeypatch.setattr(whatsapp_link, "status", lambda base=None: {"state": "linked", "me_ids": FOUNDER})
    return tmp_path


def _db(root: Path):
    return sqlite3.connect(root / "whatsapp" / "link.sqlite3")


def _bridge_sends(root: Path, message_id: str) -> None:
    """The bridge took the oldest approved row and WhatsApp accepted it."""
    with _db(root) as db:
        seq = db.execute("SELECT MIN(seq) FROM outbox WHERE state = 'approved'").fetchone()[0]
        db.execute("UPDATE outbox SET state = 'sent', message_id = ? WHERE seq = ?", (message_id, seq))


def _posted(root: Path, card=CARD, message_id="note1") -> int:
    assert wa.post_cards([card], lambda _id: True, base=root) == [card["id"]]
    _bridge_sends(root, message_id)
    with _db(root) as db:
        return db.execute("SELECT created FROM outbox WHERE message_id = ?", (message_id,)).fetchone()[0]


def _say(root, message_id, text, *, sender=FOUNDER[1], from_me=0, quoted="note1", ts=None, chat=GROUP):
    with _db(root) as db:
        db.execute("INSERT INTO messages (id, chat, sender, name, from_me, ts, text, quoted) VALUES (?,?,?,?,?,?,?,?)",
                   (message_id, chat, sender, "Owner", from_me, int(time.time()) if ts is None else ts, text, quoted))


def _react(root, message_id, emoji, *, sender=FOUNDER[0], from_me=1, target="note1", ts=None, chat=GROUP):
    with _db(root) as db:
        db.execute("CREATE TABLE IF NOT EXISTS reactions (id TEXT PRIMARY KEY, chat TEXT, target TEXT, sender TEXT,"
                   " from_me INTEGER, emoji TEXT, ts INTEGER)")
        db.execute("INSERT INTO reactions VALUES (?,?,?,?,?,?,?)",
                   (message_id, chat, target, sender, from_me, emoji, int(time.time()) if ts is None else ts))


class Decider:
    def __init__(self):
        self.calls = []

    def __call__(self, kind, card_id, digest, decision, receipt):
        self.calls.append((kind, card_id, digest, decision, receipt))
        return {"status": "approved" if decision == "approve" else "declined", "receipt": receipt}


def test_a_card_posts_once_to_his_channel_as_a_short_robot_note(root):
    _posted(root)
    with _db(root) as db:
        chat, text, trigger, ref = db.execute("SELECT chat, text, trigger, ref FROM outbox").fetchone()
    assert chat == GROUP and ref is None and text.startswith("🤖")
    assert "Send" in text and "Codex" in text and "weekly report" in text            # what, who asks, the effect
    assert "app:ask" not in text and "d1" not in text                                  # no ids on his phone
    assert trigger == wa._trigger(CARD["id"], "d1", text)
    assert wa.post_cards([CARD], lambda _id: True, base=root) == []                   # once only
    assert wa.post_cards([{**CARD, "id": "app:ask:closed", "status": "approved"}], lambda _id: True, base=root) == []


def test_routine_agent_work_never_posts_a_card(root):
    """F4: a card the classifier calls routine (or a self-releasing draft) never reaches his phone."""
    assert wa.post_cards([CARD], lambda _id: False, base=root) == []
    assert wa.post_cards([{**CARD, "approvalKind": "hostskills", "id": "h1"}], lambda _id: True, base=root) == []
    with _db(root) as db:
        assert db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0] == 0


def test_secrets_in_a_card_are_redacted_before_they_leave(root):
    fake = "sk-" + "x" * 16  # built at run time: no key-shaped literal in the repo
    card = {**CARD, "summary": "curl -H 'Authorization: Bearer %s' example" % fake}
    assert fake not in wa.card_text(card)


def test_his_check_reaction_approves_with_the_message_id_as_receipt_and_answers(root):
    _posted(root)
    _react(root, "r1", "✅")
    decide = Decider()
    assert wa.apply_decisions([CARD], decide, base=root) == [("r1", "approve")]
    assert decide.calls == [("ask", "app:ask:abc", "d1", "approve",
                             {"via": "whatsapp", "message": "r1", "card_message": "note1"})]
    with _db(root) as db:
        text, ref, chat = db.execute("SELECT text, ref, chat FROM outbox WHERE ref IS NOT NULL").fetchone()
    assert text.startswith("🤖") and ref == "note1" and chat == GROUP


@pytest.mark.parametrize("word, decision", [("أيوة", "approve"), ("ايوه", "approve"), ("لأ", "deny"), ("لا", "deny")])
def test_a_quoted_yes_or_no_decides(root, word, decision):
    _posted(root)
    _say(root, "m1", word)
    decide = Decider()
    assert wa.apply_decisions([CARD], decide, base=root) == [("m1", decision)]
    assert decide.calls[0][3] == decision


def test_his_cross_reaction_denies(root):
    _posted(root)
    _react(root, "r1", "❌")
    decide = Decider()
    assert wa.apply_decisions([CARD], decide, base=root) == [("r1", "deny")]


@pytest.mark.parametrize("case", ["other_member", "spoofed_name_and_text", "lookalike_jid", "not_channel"])
def test_only_his_own_jid_in_his_channel_decides(root, case):
    _posted(root)
    if case == "other_member":
        _react(root, "x", "✅", sender=STRANGER, from_me=0)
    elif case == "spoofed_name_and_text":  # display name and text claim to be him; WhatsApp's sender says otherwise
        _say(root, "x", "أيوة", sender=STRANGER)
    elif case == "lookalike_jid":
        _say(root, "x", "أيوة", sender="9715000000011@s.whatsapp.net")
    else:  # quoting the card from another chat is never even read
        _say(root, "x", "أيوة", chat="201000000001@s.whatsapp.net")
    decide = Decider()
    out = wa.apply_decisions([CARD], decide, base=root)
    assert decide.calls == [] and all(o.startswith("refused") for _i, o in out)
    assert out or case == "not_channel"


def test_his_device_suffix_is_still_him(root):
    _posted(root)
    _say(root, "m1", "أيوة", sender="500000002:7@lid")
    assert wa.apply_decisions([CARD], Decider(), base=root) == [("m1", "approve")]


def test_old_and_replayed_messages_are_refused(root):
    created = _posted(root)
    _say(root, "before", "أيوة", ts=created - 600)                                   # older than the card
    _say(root, "stale", "أيوة", ts=int(time.time()) - wa._P["decision_window"] - 5)  # outside the window
    decide = Decider()
    out = dict(wa.apply_decisions([CARD], decide, base=root))
    assert out == {"before": "refused: too old", "stale": "refused: too old"} and decide.calls == []
    _say(root, "fresh", "أيوة")
    assert wa.apply_decisions([CARD], decide, base=root) == [("fresh", "approve")]
    assert wa.apply_decisions([CARD], decide, base=root) == []                      # the same id never again
    with _db(root) as db:                                                            # even if re-delivered
        db.execute("DELETE FROM messages WHERE id = 'fresh'")
    _say(root, "fresh", "أيوة")
    assert wa.apply_decisions([CARD], decide, base=root) == [] and len(decide.calls) == 1


def test_a_quote_of_any_other_message_is_refused(root):
    _posted(root)
    _say(root, "chat", "hello", quoted=None)
    _say(root, "q1", "أيوة", quoted="some-other-message")
    _react(root, "r1", "✅", target="some-other-message")
    decide = Decider()
    out = dict(wa.apply_decisions([CARD], decide, base=root))
    assert out == {"q1": "refused: not an approval card", "r1": "refused: not an approval card"} and decide.calls == []
    # ArchHub's own result note is not a card either.
    _react(root, "r2", "✅")
    wa.apply_decisions([CARD], decide, base=root)
    _bridge_sends(root, "result1")
    _say(root, "q2", "أيوة", quoted="result1")
    assert wa.apply_decisions([CARD], decide, base=root) == [("q2", "refused: not an approval card")]


def test_a_message_the_bridge_sent_never_decides(root):
    _posted(root)
    _say(root, "echo", "أيوة", sender=FOUNDER[0], from_me=1)
    with _db(root) as db:
        db.execute("INSERT INTO outbox (chat, text, state, message_id, created, kind) VALUES (?, 'أيوة', 'sent', 'echo', 0, 'text')",
                   (GROUP,))
    decide = Decider()
    assert wa.apply_decisions([CARD], decide, base=root) == [("echo", "refused: sent by ArchHub")]
    assert decide.calls == []


def test_his_reply_already_used_as_a_read_anchor_never_decides(root):
    """Codex release review 6b3fa1d1f22e: a read receipt keeps his message id as its anchor with state 'read'; that id
    never decides a card (as 0b5c1c3, where receipts finished as 'sent')."""
    _posted(root)
    _say(root, "m1", "أيوة")
    with _db(root) as db:
        db.execute("INSERT INTO outbox (chat, text, state, message_id, created, kind, ref) VALUES (?, '', 'read', 'm1', 0, 'read', 'm1')",
                   (GROUP,))
    decide = Decider()
    assert wa.apply_decisions([CARD], decide, base=root) == [("m1", "refused: sent by ArchHub")]
    assert decide.calls == []


def test_anything_but_a_bare_yes_or_no_is_not_a_decision(root):
    _posted(root)
    _say(root, "m1", "أيوة بس غير العنوان")
    _react(root, "r1", "👍")
    decide = Decider()
    assert all(o.startswith("refused") for _i, o in wa.apply_decisions([CARD], decide, base=root)) and decide.calls == []


def test_the_decision_applies_the_recorded_card_not_what_is_listed_now(root):
    _posted(root)
    _react(root, "r1", "✅")
    decide = Decider()
    wa.apply_decisions([{**CARD, "input_digest": "changed"}], decide, base=root)
    assert decide.calls[0][2] == "d1"   # the digest recorded when the note was posted


def test_a_card_already_decided_in_the_app_is_not_decided_again(root):
    _posted(root)
    _react(root, "r1", "✅")
    decide = Decider()
    assert wa.apply_decisions([{**CARD, "status": "approved"}], decide, base=root) == [("r1", "closed")]
    assert decide.calls == []


def test_send_never_accepts_an_approval_trigger(root, monkeypatch):
    """An agent cannot use whatsapp.send with an approval trigger to post its own text into his channel."""
    import nodelang.social_surface as surface
    held = []
    monkeypatch.setattr(surface.SocialSurface, "__init__", lambda self, *a, **k: None)
    monkeypatch.setattr(surface.SocialSurface, "prepare_whatsapp_reply",
                        lambda self, chat, text, label="": held.append(text) or {"id": "card-1"})
    text = "anything"
    answer = whatsapp_link.send(GROUP, text, root=root, trigger=wa._trigger("app:ask:abc", "d1", text))
    assert answer["state"] == "refused" and held == []  # his own channel: refused, never a card (2026-12-01)


# ---- first decision wins, on the real approval store (hook_decision) ----

@pytest.fixture
def profile(tmp_path, monkeypatch):
    for name in ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME"):
        monkeypatch.setenv(name, str(tmp_path / ("p-" + name)))
        (tmp_path / ("p-" + name)).mkdir()
    monkeypatch.delenv("ARCHHUB_TEST_STATE_DIR", raising=False)


def _hold():
    from nodelang import hook_decision
    event = {"tool": "Send report", "input": {"connector": "Codex", "input": {"to": "client"}}, "vendor": "Codex", "session": "s1"}
    digest = hook_decision._call_digest(event, "send", "agent")
    hold = hook_decision._remember(event, "send", "agent", digest, "Codex: Send report", os.environ,
                                   replay={"kind": "permit", "tool": "Send report", "arguments": event["input"]})
    assert hold
    return hold, digest


def _ask_decide(kind, card_id, digest, decision, receipt):
    from nodelang.nograph_server import _decide_from_whatsapp
    return _decide_from_whatsapp(kind, card_id, digest, decision, receipt)


def _row(hold):
    from nodelang import hook_decision
    return hook_decision._read_holds(hook_decision._ask_path(os.environ))["holds"][hold]


def test_whatsapp_first_wins_and_the_receipt_is_kept(root, profile):
    from nodelang import hook_decision
    hold, digest = _hold()
    card = {"id": hold, "input_digest": digest, "approvalKind": "ask", "status": "pending", "title": "Send"}
    _posted(root, card)
    _react(root, "r1", "✅")
    assert wa.apply_decisions([card], _ask_decide, base=root) == [("r1", "approve")]
    row = _row(hold)
    assert row["status"] == "approved" and row["receipt"]["message"] == "r1"
    assert row["record"]["decided"]["who"] == "founder (WhatsApp)"
    # The app's Approve afterwards changes nothing and opens no second permit.
    row_before = dict(row)
    hook_decision.ask_apply(hold, digest, "approve", os.environ)
    assert _row(hold)["receipt"] == row_before["receipt"]
    with pytest.raises(ValueError):
        hook_decision.ask_apply(hold, digest, "deny", os.environ)


def test_a_second_reaction_after_his_decision_does_nothing(root, profile):
    """Coordinator check on 637e7e63: one card, one decision. A later ✅ or ❌ (new reaction ids, card still listed as
    pending) is closed and changes neither the decision nor its receipt."""
    hold, digest = _hold()
    card = {"id": hold, "input_digest": digest, "approvalKind": "ask", "status": "pending", "title": "Send"}
    _posted(root, card)
    _react(root, "r1", "✅")
    assert wa.apply_decisions([card], _ask_decide, base=root) == [("r1", "approve")]
    _react(root, "r2", "✅")
    _react(root, "r3", "❌")
    assert sorted(wa.apply_decisions([card], _ask_decide, base=root)) == [("r2", "closed"), ("r3", "closed")]
    row = _row(hold)
    assert row["status"] == "approved" and row["receipt"]["message"] == "r1"


def test_app_first_wins_and_whatsapp_runs_nothing_again(root, profile):
    from nodelang import hook_decision
    hold, digest = _hold()
    card = {"id": hold, "input_digest": digest, "approvalKind": "ask", "status": "pending", "title": "Send"}
    _posted(root, card)
    hook_decision.ask_apply(hold, digest, "deny", os.environ)          # he decided in the app first
    _react(root, "r1", "✅")
    assert wa.apply_decisions([card], _ask_decide, base=root) == [("r1", "closed")]  # listed as pending a moment ago
    row = _row(hold)
    assert row["status"] == "declined" and "receipt" not in row and not row.get("permit_open")


def test_whatsapp_approve_of_an_app_approved_card_is_closed(root, profile):
    from nodelang import hook_decision
    hold, digest = _hold()
    card = {"id": hold, "input_digest": digest, "approvalKind": "ask", "status": "pending", "title": "Send"}
    _posted(root, card)
    hook_decision.ask_apply(hold, digest, "approve", os.environ)
    assert hook_decision._take_permit(digest, os.environ, _row(hold)['asker'])                # the agent used its one permit
    _react(root, "r1", "✅")
    assert wa.apply_decisions([card], _ask_decide, base=root) == [("r1", "closed")]
    assert not hook_decision._take_permit(digest, os.environ, _row(hold)['asker'])            # no second effect


def _permit(tool, arguments, cwd):
    from nodelang import hook_decision
    event = {"tool": tool, "input": arguments, "vendor": "claude-code", "session": "s1", "cwd": cwd}
    digest = hook_decision._call_digest(event, "write", "agent")
    return hook_decision._remember(event, "write", "agent", digest, tool, os.environ,
                                   replay={"kind": "permit", "tool": tool, "arguments": arguments, "cwd": cwd})


def test_only_cards_that_are_truly_his_decision_reach_his_phone(profile, tmp_path):
    """F4 on the real classifier: a card today's rules would not ask for (routine work) is never posted;
    a publish to the public is."""
    from nodelang import hook_decision
    work = tmp_path / "work"
    work.mkdir()
    routine = _permit("Write", {"file_path": str(work / "note.txt"), "content": "x"}, str(work))
    public = _permit("Bash", {"command": "npm publish"}, str(work))
    assert not hook_decision.needs_founder(routine)
    assert hook_decision.needs_founder(public)
    hook_decision.withdraw_approval(os.environ, public, "test")
    assert not hook_decision.needs_founder(public)            # closed cards are never posted


def test_twenty_parallel_decisions_make_exactly_one_decision_and_one_effect(root, profile, monkeypatch):
    """Brief rule 41 (atomic single use): 20 decisions at once on one card, from the app and from WhatsApp (the same
    message id twice, and different ids). Exactly one decision and one effect; every other call is closed.
    The store read is slowed so any check-then-mark outside the lock would interleave."""
    import threading
    from nodelang import hook_decision, host_exec
    effects = []
    monkeypatch.setitem(host_exec.INVOKERS, "waap-test", lambda action, arguments: effects.append(action) or {"ok": True})
    event = {"tool": "Send report", "input": {"to": "client"}, "vendor": "Codex", "session": "s1"}
    digest = hook_decision._call_digest(event, "send", "agent")
    hold = hook_decision._remember(event, "send", "agent", digest, "Codex: Send report", os.environ,
                                   replay={"kind": "connector", "connector": "waap-test", "action": "send", "arguments": {}})
    card = {"id": hold, "input_digest": digest, "approvalKind": "ask", "status": "pending", "title": "Send"}
    _posted(root, card)
    _react(root, "r1", "✅")
    _react(root, "r2", "✅")
    _say(root, "m1", "أيوة")
    stamps, slow_read = [], hook_decision._read_holds
    stamp = hook_decision._stamp_decision
    monkeypatch.setattr(hook_decision, "_stamp_decision", lambda row, who, outcome: stamps.append(outcome) or stamp(row, who, outcome))
    monkeypatch.setattr(hook_decision, "_read_holds", lambda path: (time.sleep(0.02), slow_read(path))[1])
    start, results = threading.Barrier(20), []

    def app():
        start.wait()
        try:
            results.append(("app", hook_decision.ask_apply(hold, digest, "approve", os.environ)["status"]))
        except ValueError as closed:
            results.append(("app", str(closed)))

    def whatsapp():
        start.wait()
        results.extend(("whatsapp", outcome) for _id, outcome in wa.apply_decisions([card], _ask_decide, base=root))

    threads = [threading.Thread(target=app if n % 2 else whatsapp) for n in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert effects == ["send"]                                     # one effect
    assert stamps == ["approved"]                                  # one decision written
    assert _row(hold)["status"] == "approved"
    decided = [r for r in results if r == ("whatsapp", "approve")]
    assert len(decided) <= 1 and sorted(o for k, o in results if k == "whatsapp") == ["approve"] * len(decided) + ["closed"] * (3 - len(decided))
    with _db(root) as db:                                          # each WhatsApp message evaluated once, by one thread
        assert sorted(i for (i,) in db.execute("SELECT id FROM decisions")) == ["m1", "r1", "r2"]


def test_receipt_must_be_short_named_values(profile):
    from nodelang import hook_decision
    hold, digest = _hold()
    with pytest.raises(ValueError):
        hook_decision.ask_apply(hold, digest, "approve", os.environ, receipt={"message": ["x"]})
    assert _row(hold)["status"] == "pending"


# ---- the bridge's own checks, run for real in Node ----

def _bridge_node(module_js: str) -> list:
    import shutil
    import subprocess
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js not on PATH")
    here = (Path(whatsapp_link.__file__).resolve().parent.parent / "bridges" / "whatsapp").as_uri()
    run = subprocess.run([node, "--input-type=module", "-e", here.join(module_js.split("BRIDGE"))],
                         capture_output=True, text=True, encoding="utf-8", timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert run.returncode == 0, run.stderr[-800:]
    return [json.loads(line) for line in run.stdout.strip().splitlines()]


def test_bridge_sends_an_approval_note_only_to_his_channel_once_for_its_text():
    out = _bridge_node("""
import { DatabaseSync } from 'node:sqlite';
import { createHash } from 'node:crypto';
import { authorize, nextRow } from 'BRIDGE/authorize.mjs';
const db = new DatabaseSync(':memory:');
db.exec(`CREATE TABLE messages (id TEXT, chat TEXT, sender TEXT, from_me INTEGER, ts INTEGER, text TEXT, quoted TEXT);
         CREATE TABLE asks (id TEXT, chat TEXT, target TEXT, ts INTEGER);
         CREATE TABLE outbox (seq INTEGER PRIMARY KEY AUTOINCREMENT, chat TEXT, text TEXT, state TEXT, message_id TEXT,
                              error TEXT, created INTEGER, kind TEXT, ref TEXT, ref_from_me INTEGER, trigger TEXT)`);
const now = 1000000, G = 'g@g.us';
const sha = (t) => createHash('sha256').update(t).digest('hex');
const trig = (t) => 'approval:app:ask:abc:d1:' + sha(t);
const check = (row, at = now, channel = G) => authorize({ db, channelDb: db, row, founderIds: new Set(), channel, now: at,
                                  triggerWindowS: 1800, cardWindowS: 60 });
const row = (chat, text, trigger, kind = 'text') => ({ seq: 99, chat, text, kind, trigger, created: now });
const out = [
  check(row(G, 'note', trig('note'))),                 // his channel, this text
  check(row('x@s.whatsapp.net', 'note', trig('note'))), // anyone else's chat
  check(row(G, 'other text', trig('note'))),           // a different text
  check(row(G, 'note', trig('note'), 'react')),        // not a text
  check(row(G, 'note', trig('note')), now + 61),        // too late
  check(row(G, 'note', trig('note')), now, ''),         // no channel set
];
db.prepare("INSERT INTO outbox (chat, text, state, created, kind, trigger) VALUES (?, 'note', 'sent', ?, 'text', ?)").run(G, now, trig('note'));
out.push(check(row(G, 'note', trig('note'))));           // used once
console.log(JSON.stringify(out));
""")
    assert out[0] == [True, False, False, False, False, False, False]


def test_bridge_never_stores_an_edit():
    out = _bridge_node("""
import { isEdit, DECISION_EMOJI } from 'BRIDGE/authorize.mjs';
console.log(JSON.stringify([
  isEdit({ message: { conversation: 'أيوة' } }),
  isEdit({ message: { protocolMessage: { type: 14, editedMessage: { conversation: 'أيوة' } } } }),
  isEdit({ message: { editedMessage: { message: { conversation: 'أيوة' } } } }),
  [...DECISION_EMOJI]]));
""")
    assert out[0] == [False, True, True, ["✅", "❌"]]



# ---- FOUNDER-NOW: informational notes to his own channel only ----

def _outbox(root):
    with _db(root) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'outbox'").fetchone():
            return []
        return db.execute("SELECT chat, text, kind, ref, trigger FROM outbox ORDER BY seq").fetchall()


def test_tell_founder_reaches_only_his_channel_as_plain_text(root):
    assert whatsapp_link.tell_founder("The release build failed at the installer step", root)["state"] == "queued"
    ((chat, text, kind, ref, trigger),) = _outbox(root)
    assert chat == GROUP and kind == "text" and ref is None and text.startswith("🤖") and trigger.startswith("notice:")


def test_tell_founder_with_no_channel_sends_nothing(tmp_path, monkeypatch):
    (tmp_path / "whatsapp").mkdir()
    monkeypatch.setattr(whatsapp_link, "status", lambda base=None: {"state": "linked", "me_ids": FOUNDER})
    assert whatsapp_link.tell_founder("hello", tmp_path)["state"] == "refused"
    assert not (tmp_path / "whatsapp" / "link.sqlite3").exists()


def test_tell_founder_is_rate_limited_and_deduplicated(root):
    assert whatsapp_link.tell_founder("same warning", root)["state"] == "queued"
    assert whatsapp_link.tell_founder("same warning", root)["state"] == "already_told"
    for n in range(whatsapp_link._live()["waNoticePerHour"] - 1):
        assert whatsapp_link.tell_founder("warning %d" % n, root)["state"] == "queued"
    assert whatsapp_link.tell_founder("one too many", root)["state"] == "refused"
    assert len(_outbox(root)) == whatsapp_link._live()["waNoticePerHour"]


def test_tell_founder_redacts_secrets(root):
    fake = "sk-" + "y" * 16
    whatsapp_link.tell_founder("token=%s leaked in a log" % fake, root)
    assert fake not in _outbox(root)[0][1]


def test_send_never_accepts_a_notice_trigger_for_any_chat(root, monkeypatch):
    import hashlib
    import nodelang.social_surface as surface
    monkeypatch.setattr(surface.SocialSurface, "__init__", lambda self, *a, **k: None)
    monkeypatch.setattr(surface.SocialSurface, "prepare_whatsapp_reply", lambda self, chat, text, label="": {"id": "c"})
    text = "🤖 hi"
    notice = "notice:" + hashlib.sha256(text.encode()).hexdigest()
    assert whatsapp_link.send("201000000001@s.whatsapp.net", text, root=root, trigger=notice)["state"] == "held_for_approval"
    assert whatsapp_link.send(GROUP, text, root=root, trigger=notice)["state"] == "refused"  # his channel: no card
    assert _outbox(root) == []


def test_bridge_sends_a_notice_only_to_his_channel_within_its_rate():
    out = _bridge_node("""
import { DatabaseSync } from 'node:sqlite';
import { createHash } from 'node:crypto';
import { authorize } from 'BRIDGE/authorize.mjs';
const db = new DatabaseSync(':memory:');
db.exec(`CREATE TABLE messages (id TEXT, chat TEXT, sender TEXT, from_me INTEGER, ts INTEGER, text TEXT, quoted TEXT);
         CREATE TABLE asks (id TEXT, chat TEXT, target TEXT, ts INTEGER);
         CREATE TABLE outbox (seq INTEGER PRIMARY KEY AUTOINCREMENT, chat TEXT, text TEXT, state TEXT, message_id TEXT,
                              error TEXT, created INTEGER, kind TEXT, ref TEXT, ref_from_me INTEGER, trigger TEXT)`);
const now = 1000000, G = 'g@g.us';
const n = (t) => 'notice:' + createHash('sha256').update(String.fromCodePoint(0x1F916) + ' ' + t).digest('hex');  // the sent text
const check = (row, channel = G) => authorize({ db, channelDb: db, row: { seq: 999, created: now, kind: 'text', ...row },
  founderIds: new Set(), channel, now, triggerWindowS: 1800, cardWindowS: 60, noticePerHour: 2, noticeDedupeS: 3600 });
const out = [
  check({ chat: G, text: 'a', trigger: n('a') }),                        // his channel
  check({ chat: 'x@s.whatsapp.net', text: 'a', trigger: n('a') }),       // any other destination
  check({ chat: 'other@g.us', text: 'a', trigger: n('a') }),             // another group
  check({ chat: G, text: 'a', trigger: n('a') }, ''),                    // no channel chosen
  check({ chat: G, text: 'b', trigger: n('a') }),                        // text changed
  check({ chat: G, text: 'a', trigger: n('a'), ref: 'm1' }),             // a reply to someone
  check({ chat: G, text: '👍', trigger: n('👍'), kind: 'react' }),        // not a text
];
const sent = db.prepare("INSERT INTO outbox (chat, text, state, created, kind, trigger) VALUES (?, ?, 'sent', ?, 'text', ?)");
sent.run(G, 'a', now - 10, n('a'));
out.push(check({ chat: G, text: 'a', trigger: n('a') }));              // the same text again within the hour
out.push(check({ chat: G, text: 'b', trigger: n('b') }));              // a new text: 1 of 2 this hour
sent.run(G, 'b', now - 5, n('b'));
out.push(check({ chat: G, text: 'c', trigger: n('c') }));              // over the rate
console.log(JSON.stringify(out));
""")
    assert out[0] == [True, False, False, False, False, False, False, False, True, False]


def test_a_notice_with_or_without_the_robot_is_one_notice():
    """Codex release review a062e39ca7f5: the dedupe digest is the sent text, so the same notice queued once bare and
    once robot-prefixed is sent only once within the window."""
    out = _bridge_node("""
import { DatabaseSync } from 'node:sqlite';
import { createHash } from 'node:crypto';
import { authorize } from 'BRIDGE/authorize.mjs';
const db = new DatabaseSync(':memory:');
db.exec(`CREATE TABLE messages (id TEXT, chat TEXT, sender TEXT, from_me INTEGER, ts INTEGER, text TEXT, quoted TEXT);
         CREATE TABLE asks (id TEXT, chat TEXT, target TEXT, ts INTEGER);
         CREATE TABLE outbox (seq INTEGER PRIMARY KEY AUTOINCREMENT, chat TEXT, text TEXT, state TEXT, message_id TEXT,
                              error TEXT, created INTEGER, kind TEXT, ref TEXT, ref_from_me INTEGER, trigger TEXT)`);
const now = 1000000, G = 'g@g.us', R = String.fromCodePoint(0x1F916);
const n = 'notice:' + createHash('sha256').update(R + ' a').digest('hex');
const check = (text) => authorize({ db, channelDb: db, row: { seq: 999, created: now, kind: 'text', chat: G, text, trigger: n },
  founderIds: new Set(), channel: G, now, triggerWindowS: 1800, cardWindowS: 60, noticePerHour: 5, noticeDedupeS: 3600 });
const first = [check('a'), check(R + ' a')];
db.prepare("INSERT INTO outbox (chat, text, state, created, kind, trigger) VALUES (?, ?, 'sent', ?, 'text', ?)").run(G, R + ' a', now - 10, n);
const afterSend = [check('a'), check(R + ' a')];
// 50d717688dfe: a bare-text notice sent by an older release still dedupes after the upgrade
db.exec("DELETE FROM outbox");
db.prepare("INSERT INTO outbox (chat, text, state, created, kind, trigger) VALUES (?, 'a', 'sent', ?, 'text', ?)")
  .run(G, now - 10, 'notice:' + createHash('sha256').update('a').digest('hex'));
console.log(JSON.stringify([...first, ...afterSend, check('a'), check(R + ' a')]));
""")
    assert out[0] == [True, True, False, False, False, False]


def test_an_agent_telling_the_founder_never_becomes_an_approve_card(tmp_path):
    """Today such a send became a card on his Home and the warning never reached him. Decided in its own process:
    decide() loads scanners and caches that change later tests' decisions in a shared process."""
    import subprocess
    import sys
    state, work = tmp_path / "state", tmp_path / "Project"
    (state / "settings").mkdir(parents=True, exist_ok=True)
    work.mkdir(exist_ok=True)
    (state / "settings" / "workspaces.json").write_text(json.dumps({"roots": [
        {"root_id": "waap-founder-now", "path": str(work), "label": "FounderNow", "settings": {}}]}), encoding="utf-8")
    call = {"tool_name": "mcp__archhub_agent_coordination__whatsapp_tell_founder", "tool_input": {"text": "build failed"},
            "cwd": str(work), "session_id": "founder-now", "hook_event_name": "PreToolUse"}
    code = ("import json, os, sys; from nodelang import hook_decision as h; "
            "d = h.decide(json.loads(sys.argv[1]), 'claude', environment=dict(os.environ)); "
            "print(json.dumps({'verdict': d.get('verdict'), 'hold': d.get('hold')}))")
    app = Path(whatsapp_link.__file__).resolve().parent.parent
    run = subprocess.run([sys.executable, "-c", code, json.dumps(call)], capture_output=True, text=True, encoding="utf-8",
                         timeout=120, cwd=str(app), env={**os.environ, "ARCHHUB_TEST_STATE_DIR": str(state)},
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert run.returncode == 0, run.stderr[-800:]
    decision = json.loads(run.stdout.strip().splitlines()[-1])
    assert decision["verdict"] == "allow" and not decision["hold"], decision


# ---- his own channel never gets an Approve card; an agent can withdraw the reply card it made ----

def _card_recorder(monkeypatch):
    import nodelang.social_surface as surface
    held = []
    monkeypatch.setattr(surface.SocialSurface, "__init__", lambda self, *a, **k: None)
    monkeypatch.setattr(surface.SocialSurface, "prepare_whatsapp_reply",
                        lambda self, chat, text, label="": held.append(chat) or {"id": "card-x"})
    return held


def test_a_send_to_his_own_channel_without_a_live_trigger_is_refused_with_no_card(root, monkeypatch):
    """Founder rule 2026-12-01: agent work never lands as an Approve card. A text to his own channel goes through
    whatsapp.tell_founder; a stale or reused trigger is refused, nothing is sent and no card is made."""
    held = _card_recorder(monkeypatch)
    answer = whatsapp_link.send(GROUP, "🤖 status", root=root, trigger="AC0D5405")
    assert answer["state"] == "refused" and "card" not in answer
    assert answer["reason"] == "Use whatsapp.tell_founder for messages to him; nothing was sent."
    assert held == [] and _outbox(root) == []


def test_a_send_to_another_person_without_a_trigger_is_still_held_for_his_approve(root, monkeypatch):
    held = _card_recorder(monkeypatch)
    answer = whatsapp_link.send(STRANGER, "drawings attached", root=root, trigger="AC0D5405")
    assert answer["state"] == "held_for_approval" and held == [STRANGER] and _outbox(root) == []


def test_a_reply_prepared_for_his_own_channel_is_refused_with_no_card(root, monkeypatch):
    from nodelang import native_agent_mcp
    held = _card_recorder(monkeypatch)
    monkeypatch.setattr(whatsapp_link, "channel", lambda base=None: GROUP)
    answer = native_agent_mcp.whatsapp_reply(GROUP, "🤖 status")
    assert answer["state"] == "refused" and held == []


def _surface(tmp_path, monkeypatch):
    from nodelang import session_files
    from nodelang.social_surface import SocialSurface
    monkeypatch.setattr(session_files, "profile_directory", lambda *a, **k: tmp_path)
    (tmp_path / "settings").mkdir(exist_ok=True)
    sent = []
    monkeypatch.setattr(whatsapp_link, "send", lambda chat, text, **_: sent.append(chat) or {"ok": True, "id": "WA1"})
    return SocialSurface, sent


def test_a_card_pending_across_the_update_is_fingerprinted_only_when_he_approves(tmp_path, monkeypatch):
    """Coordinator check on fc00eb03: a pending reply card stores no fingerprint, only its exact inputs. His Approve
    after the update makes the trigger then, in the current card-v2 format, for the exact text he saw: it sends
    once, never an older-format fingerprint, and a changed text is refused visibly ("Review the exact post shown")."""
    import hashlib
    from nodelang.social_surface import SocialSurface
    _surface(tmp_path, monkeypatch)
    sent = []
    monkeypatch.setattr(whatsapp_link, "send", lambda chat, text, **kw: sent.append((chat, text, kw.get("trigger")))
                        or {"ok": True, "id": "WA1"})
    card = SocialSurface().prepare_whatsapp_reply(GROUP, "🤖 x", "Channel")       # made by the installed release
    assert "card:" not in json.dumps(SocialSurface().card(card["id"]))            # no fingerprint is stored
    with pytest.raises(ValueError, match="exact"):
        SocialSurface().apply(card["id"], "changed-digest", "approve")           # a changed card: refused, nothing sent
    assert sent == []
    done = SocialSurface().apply(card["id"], card["input_digest"], "approve")      # his Approve after the update
    old = "card:%s:%s" % (card["id"], hashlib.sha256("🤖 x".encode()).hexdigest())  # 0b5c1c3 format
    assert done["status"] == "posted" and len(sent) == 1
    assert sent[0][2] == whatsapp_link.card_trigger(card["id"], "🤖 x", chat=GROUP) != old


def test_with_social_withdraw_off_no_agent_can_close_a_reply_card(tmp_path, monkeypatch):
    """Codex release review 989d4ee2325a: the reply rows record no asker, so train 1 ships social withdraw off: a
    social-post id passed to withdraw_approval never reaches the social store and the card stays pending."""
    from nodelang import hook_decision
    assert hook_decision.SOCIAL_WITHDRAW is False
    SocialSurface, sent = _surface(tmp_path, monkeypatch)
    card = SocialSurface().prepare_whatsapp_reply(GROUP, "🤖 someone else's note", "Channel")
    with pytest.raises((KeyError, ValueError, OSError)):
        hook_decision.withdraw_approval(os.environ, card["id"], "Another agent", "not mine")
    assert SocialSurface().card(card["id"])["status"] == "pending" and sent == []


def test_withdrawing_a_social_reply_card_is_not_a_deny_and_runs_nothing(tmp_path, monkeypatch):
    """Behaviour with social withdraw switched on (it ships off in train 1; see the OFF case above)."""
    from nodelang import hook_decision
    monkeypatch.setattr(hook_decision, "SOCIAL_WITHDRAW", True)
    SocialSurface, sent = _surface(tmp_path, monkeypatch)
    card = SocialSurface().prepare_whatsapp_reply(GROUP, "🤖 duplicate note", "Channel")
    with pytest.raises(ValueError):  # a withdraw needs a reason
        hook_decision.withdraw_approval(os.environ, card["id"], "Claude")
    closed = hook_decision.withdraw_approval(os.environ, card["id"], "Claude", "duplicate of tell_founder delivery")
    assert closed["status"] == "withdrawn" and closed["status"] != "denied"
    assert closed["notice"]["text"] == "Withdrawn by Claude, nothing ran: duplicate of tell_founder delivery"
    assert closed["notice"]["seen"] is False
    again = SocialSurface().card(card["id"])
    assert again["status"] == "withdrawn" and "denied" not in json.dumps(again).lower()
    with pytest.raises(ValueError):  # a withdrawn card can never be approved after
        SocialSurface().apply(card["id"], card["input_digest"], "approve")
    assert sent == []
    assert SocialSurface().notice_seen(card["id"])["notice"]["seen"] is True


def test_a_post_from_his_own_draft_cannot_be_withdrawn_by_an_agent(tmp_path, monkeypatch):
    SocialSurface, _sent = _surface(tmp_path, monkeypatch)
    owner = SocialSurface()
    with owner.lock:
        owner.store.update({"posts": [{"id": "social-post:mine", "draft": "d1", "platform": "LinkedIn", "account": "me",
                                       "inputs": {}, "input_digest": "x", "operation": "linkedin.post", "text": "hi",
                                       "status": "pending", "created": time.time()}]})
    with pytest.raises(ValueError):
        owner.withdraw("social-post:mine", "Claude", "not needed")
    assert owner.card("social-post:mine")["status"] == "pending"
