"""Approve cards decided from the founder's WhatsApp channel (whatsapp_approvals). No real WhatsApp: the bridge's
store is a temp SQLite file, and "the bridge sent it" is simulated by marking the outbox row sent."""
from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path

import pytest

import founder_decision

from nodelang import whatsapp_approvals as wa
from nodelang import whatsapp_link

_UNSIGNED = wa._candidates

GROUP = "1203630@g.us"
FOUNDER = ["971500000001@s.whatsapp.net", "500000002@lid"]
STRANGER = "201099999999@s.whatsapp.net"
CARD = {"id": "app:ask:abc", "input_digest": "d1", "approvalKind": "ask", "status": "pending",
        "title": "Send", "who": "Codex", "summary": "Codex: sends the weekly report to the client"}


def test_group_note_omits_closed_members_without_renumbering():
    text = wa.group_text({'who':'Codex', 'action':'Edit', 'members':[
        {'id':'closed','status':'expired'}, {'id':'open','status':'pending'}]})
    assert '\n1.' not in text and '\n2.' in text


def test_context_held_encrypted_send_never_posts_ciphertext(root, monkeypatch):
    from cryptography.fernet import Fernet
    monkeypatch.setattr(wa, "_quiet", lambda now: False)
    encrypted = Fernet(Fernet.generate_key()).encrypt(b"held outgoing message").decode()
    card = {**CARD, "text": encrypted, "project": "Tower B", "taskTitle": "Weekly report",
            "payload": {"what": "Send the weekly report", "to": "Client", "text": encrypted,
                        "why": "Report progress", "undo": "A sent message stays sent"}}
    assert wa.post_cards([card], lambda identity: True, base=root) == [card["id"]]
    with _db(root) as db:
        text, = db.execute("SELECT text FROM outbox").fetchone()
    assert "gAAAAA" not in text and encrypted not in text
    assert "المشروع: Tower B" in text and "مين طالب: Codex لـ Weekly report" in text
    assert "المحتوى مخفي" in text and str(len(encrypted.encode("utf-8"))) in text
    assert "بايت" in text and "نص مشفّر" in text and "Client" in text


def test_context_revit_read_posts_recorded_project_effect_and_steps_without_code(root, monkeypatch):
    monkeypatch.setattr(wa, "_quiet", lambda now: False)
    code = "using Autodesk.Revit.DB; result = new FilteredElementCollector(Doc).ToElements();"
    card = {**CARD, "project": "Tower B", "taskTitle": "Review rooms", "text": code,
            "payload": {"host": "Revit", "model_name": "Tower B.rvt", "code": code,
                        "what": "Read room areas", "effect": "Read rooms in Tower B.rvt",
                        "undo": "Read only; nothing changes", "why": "Review room areas",
                        "steps": ["Read rooms", {"title": "Measure areas"}, {"what": "Return the list"}]}}
    assert wa.post_cards([card], lambda identity: True, base=root) == [card["id"]]
    with _db(root) as db:
        text, = db.execute("SELECT text FROM outbox").fetchone()
    assert "المشروع: Tower B" in text
    assert "هيعمل إيه: Read room areas" in text
    assert "التأثير: Read rooms in Tower B.rvt" in text and "nothing changes" in text
    assert "ليه: Review room areas" in text
    assert "الخطوات: 1. Read rooms 2. Measure areas 3. Return the list" in text
    assert code not in text and "FilteredElementCollector" not in text and "using Autodesk" not in text


def test_context_missing_fields_are_explicit():
    text = wa.card_text({})
    for label in ("المشروع", "مين طالب", "هيعمل إيه", "التأثير", "ليه", "الخطوات"):
        assert label + ":" not in text
    assert 'مش متاح' not in text and 'Not supplied' not in text


@pytest.mark.parametrize("unsafe", ["gAAAAA" + "x" * 100,
                                  '{"code":"result = 1;"}',
                                  "using Autodesk.Revit.DB; result = 1;"])
def test_context_never_echoes_unsafe_description_fields(unsafe):
    card = {"project": unsafe, "who": unsafe, "summary": unsafe, "taskTitle": unsafe,
            "payload": {"what": unsafe, "effect": unsafe, "undo": unsafe,
                        "why": unsafe, "steps": [unsafe]}}
    text = wa.card_text(card)
    assert unsafe not in text and "gAAAAA" not in text and "result =" not in text


def test_context_code_description_uses_the_record_summary():
    card = {"payload": {"what": "using Autodesk.Revit.DB; result = 1;",
                        "summary": "Read room areas", "code": "result = 1;"}}
    text = wa.card_text(card)
    assert "هيعمل إيه: Read room areas" in text and "result =" not in text


@pytest.mark.parametrize("flag", ["held", "encrypted"])
def test_context_held_content_is_hidden_even_if_it_looks_readable(flag):
    detail = "A held payload must stay with its owner"
    card = {"payload": {flag: True, "text": detail, "content_type": "text/plain"}}
    text = wa.card_text(card)
    assert detail not in text and "المحتوى مخفي" in text
    assert "text/plain" in text and str(len(detail.encode("utf-8"))) in text


@pytest.mark.parametrize("decision,restart", [("deny", False), ("approve", False), ("approve", True)])
def test_decided_revit_retry_never_notifies(root, monkeypatch, decision, restart):
    from nodelang import hook_decision as owner
    from nodelang import studio_tunnel
    notified = []
    monkeypatch.setattr(studio_tunnel, "notify_phone", lambda *args: notified.append(args))
    monkeypatch.setattr(wa, "_quiet", lambda now: False)
    event = {"tool": "revit_execute_csharp", "input": {"code": "result = 1;", "transaction": True},
             "vendor": "codex", "session": "revit-session"}
    digest = owner._call_digest(event, "write", "tool-ask")
    def request():
        return owner._remember(event, "write", "tool-ask", digest, "Revit change", os.environ,
                               replay={"kind": "permit", "tool": event["tool"], "arguments": event["input"]})
    hold = request()
    assert wa.post_cards(owner.ask_reviews(), lambda identity: True, base=root) == [hold]
    founder_decision.ask_apply(hold, digest, decision, os.environ)
    recorded = owner.approval_record(os.environ, hold)
    notified.clear()
    if restart:
        monkeypatch.setattr(owner, "_SEAL_KEY", b"new server run" * 3)
        monkeypatch.setattr(owner, "_PERMITS", {})
        monkeypatch.setattr(owner, "_DECIDED", {})
        monkeypatch.setattr(owner, "NOTICE_SECTIONS", [])
        owner.settle_unsealed_approvals(os.environ)
        assert not owner._take_permit_here(digest, owner._asker(event), hold, os.environ)
    with pytest.raises(owner._AlreadyDecided, match='already decided'):
        request()
    assert owner.approval_record(os.environ, hold) == recorded
    assert not [card for card in owner.ask_reviews() if card["status"] == "pending"]
    assert owner.ask_groups() == []
    assert wa.post_cards(owner.ask_reviews(), lambda identity: True, base=root) == []
    assert notified == []


def test_undecided_revit_retry_posts_exactly_once(root, monkeypatch):
    from nodelang import hook_decision as owner
    monkeypatch.setattr(wa, "_quiet", lambda now: False)
    def request():
        return owner.agent_permission(os.environ, "Codex", "revit_execute_csharp", "write",
                                      {"code": "result = 1;", "transaction": True}, "revit-session")
    hold, digest = request()
    assert request() == (hold, digest)
    assert wa.post_cards(owner.ask_reviews(), lambda identity: True, base=root) == [hold]
    assert wa.post_cards(owner.ask_reviews(), lambda identity: True, base=root) == []


def test_old_requeued_decision_is_suppressed_and_retained(root, monkeypatch):
    from nodelang import hook_decision as owner
    monkeypatch.setattr(wa, "_quiet", lambda now: False)
    hold, digest = owner.agent_permission(os.environ, "Codex", "revit_execute_csharp", "write",
                                         {"code": "result = 1;"}, "revit-session")
    founder_decision.ask_apply(hold, digest, "deny", os.environ)
    duplicate = hold + ":2"
    def requeue(path):
        saved = owner._read_holds(path)
        saved["holds"][duplicate] = json.loads(json.dumps(saved["holds"][hold]))
        saved["holds"][duplicate].update(id=duplicate, status="pending", record={"decided": None})
        # Exercise the real owner's history pruning, not a separate dedup fixture/store.
        for index in range(201):
            identity = "expired-" + str(index)
            saved["holds"][identity] = {"id": identity, "input_digest": identity,
                                        "status": "expired", "at": time.time()}
        owner._write_holds(path, saved)
    owner._with_ask_file(os.environ, requeue)
    assert owner.approval_record(os.environ, hold)["decided"]["outcome"] == "denied"
    assert not owner.needs_founder(duplicate)
    assert not [card for card in owner.ask_reviews() if card["status"] == "pending"]
    assert owner.ask_groups() == []
    assert wa.post_cards(owner.ask_reviews(), lambda identity: True, base=root) == []
    changed, _ = owner.agent_permission(os.environ, "Codex", "revit_execute_csharp", "write",
                                        {"code": "result = 2;"}, "revit-session")
    assert changed != hold
    assert wa.post_cards(owner.ask_reviews(), lambda identity: True, base=root) == [changed]


@pytest.fixture(autouse=True)
def bridge_signs(monkeypatch):
    """The rows here play what the spawned bridge signed (test-only signing helper, D-085 rev 2)."""
    founder_decision.bridge_signs_rows(monkeypatch)


def test_an_unsigned_or_forged_reaction_row_decides_nothing(root, monkeypatch):
    """D-085 rev 2, Codex finding 3: a same-user process that inserts a ✅ row into link.sqlite3 decides nothing; only
    a row the spawned bridge signed with this run's secret counts (fail closed)."""
    _posted(root)
    _react(root, "forged", "✅")
    monkeypatch.setattr(wa, "_candidates", _UNSIGNED)          # the server reading the store as it is
    decide = Decider()
    assert wa.apply_decisions([CARD], decide, base=root) == [] and decide.calls == []
    assert not wa.verify_bridge_event({"id": "forged", "sig": "0" * 64})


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
    founder_decision.his_numbers(monkeypatch, FOUNDER)   # his numbers, confirmed in Studio (B13)
    return tmp_path


def _db(root: Path):
    return sqlite3.connect(root / "whatsapp" / "link.sqlite3")


def _bridge_sends(root: Path, message_id: str) -> None:
    """The bridge took the oldest approved row and WhatsApp accepted it."""
    founder_decision.bridge_sends(root / "whatsapp" / "link.sqlite3", [message_id])   # the real dispatch signs it


def _posted(root: Path, card=CARD, message_id="note1") -> int:
    assert wa.post_cards([card], lambda _id: True, base=root) == [card["id"]]
    _bridge_sends(root, message_id)
    with _db(root) as db:
        return db.execute("SELECT created FROM outbox WHERE message_id = ?", (message_id,)).fetchone()[0]


def _say(root, message_id, text, *, sender=FOUNDER[1], from_me=0, quoted="note1", ts=None, chat=GROUP):
    with _db(root) as db:
        db.execute("INSERT INTO messages (id, chat, sender, name, from_me, ts, text, quoted) VALUES (?,?,?,?,?,?,?,?)",
                   (message_id, chat, sender, "Owner", from_me, int(time.time()) if ts is None else ts, text, quoted))


def _react(root, message_id, emoji, *, sender=FOUNDER[0], from_me=0, target="note1", ts=None, chat=GROUP):
    # from_me=0: his phone; the bridge is a further linked number (B13: from_me=1 is the linked account itself)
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


def _answers(root) -> list:
    """The bot's answers in his channel (rows that quote a message), oldest first."""
    with _db(root) as db:
        return [t for (t,) in db.execute("SELECT text FROM outbox WHERE ref IS NOT NULL ORDER BY seq")]


def test_already_decided_answers_within_a_minute_are_one_reply(root):
    """Design owner, 16:55 burst: he reacts to 9 old cards already decided; one reply carries the count, not nine. A
    real decision inside the burst is still answered on its own; a single already-decided reaction keeps today's line."""
    cards = [{**CARD, "id": "app:ask:old%d" % n, "input_digest": "d%d" % n, "summary": "old request %d" % n}
             for n in range(9)]
    live = {**CARD, "id": "app:ask:live", "input_digest": "dl", "summary": "the one still pending"}
    for start in (0, 5):
        wa.post_cards(cards[start:start + 5], lambda _id: True, base=root)
    wa.post_cards([live], lambda _id: True, base=root)
    founder_decision.bridge_sends(root / "whatsapp" / "link.sqlite3", ["old%d" % n for n in range(9)] + ["livenote"])
    decided = [{**card, "status": "approved"} for card in cards] + [live]
    now = time.time()
    for n in range(9):
        _react(root, "r%d" % n, "✅", target="old%d" % n, ts=int(now) + n)
    _react(root, "rlive", "✅", target="livenote", ts=int(now) + 4)
    decide = Decider()
    first = wa.apply_decisions(decided, decide, base=root, now=now + 10)
    assert sorted(first) == sorted([("r%d" % n, "closed") for n in range(9)] + [("rlive", "approve")])
    assert [t for t in _answers(root) if t.startswith(wa._RESULT["approve"])]   # the real one, answered at once
    assert not [t for t in _answers(root) if "اتقرر قبل كده" in t]                 # the minute is not over yet
    assert wa.apply_decisions(decided, decide, base=root, now=now + 70) == []
    closed = [t for t in _answers(root) if "اتقرر قبل كده" in t]
    assert len(closed) == 1 and "9" in closed[0]
    _react(root, "r-one", "✅", target="old0", ts=int(now) + 100)                 # later, one on its own
    wa.apply_decisions(decided, decide, base=root, now=now + 101)
    wa.apply_decisions(decided, decide, base=root, now=now + 170)
    closed = [t for t in _answers(root) if "اتقرر قبل كده" in t]
    assert len(closed) == 2 and closed[1] == wa._RESULT["closed"] + wa._field("Send")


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
    _say(root, "echo2", "أيوة", sender=FOUNDER[0], from_me=0)   # an id the bridge used, even as his own sender
    with _db(root) as db:
        for used in ("echo", "echo2"):
            db.execute("INSERT INTO outbox (chat, text, state, message_id, created, kind) VALUES (?, 'أيوة', 'sent', ?, 0, 'text')",
                       (GROUP, used))
    decide = Decider()
    # B13: the bridge's own message is from_me=1, which never decides; an id it used never decides either
    assert sorted(wa.apply_decisions([CARD], decide, base=root)) == [("echo", "refused: not the founder"),
                                                                     ("echo2", "refused: sent by ArchHub")]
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
                        lambda self, chat, text, label="": held.append((chat, text, label)) or {"id": "card-1"})
    text = "anything"
    answer = whatsapp_link.send(GROUP, text, root=root, trigger=wa._trigger("app:ask:abc", "d1", text))
    assert answer["state"] == "refused" and held == []  # his own channel: refused, never a card (2026-12-01)
    assert answer == {"ok": False, "state": "refused", "reason": whatsapp_link.OWN_CHANNEL_REFUSAL}
    assert _outbox(root) == []
    # the same approval trigger for another person: one card for that exact chat and text, nothing written
    answer = whatsapp_link.send(STRANGER, text, root=root, trigger=wa._trigger("app:ask:abc", "d1", text))
    assert answer == {"ok": False, "state": "held_for_approval", "card": "card-1",
                      "reason": "Waiting for the user's Approve in ArchHub; nothing was sent."}
    assert held == [(STRANGER, text, "")] and _outbox(root) == []


# ---- first decision wins, on the real approval store (hook_decision) ----

@pytest.fixture
def profile(tmp_path, monkeypatch):
    for name in ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME"):
        monkeypatch.setenv(name, str(tmp_path / ("p-" + name)))
        (tmp_path / ("p-" + name)).mkdir()
    monkeypatch.delenv("ARCHHUB_TEST_STATE_DIR", raising=False)
    founder_decision.server_started(monkeypatch)  # the WhatsApp decision path runs inside the started server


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


def _social_apply(root, digest, decision):
    """His Approve on a social card, as the running app's decision path applies it (D-085: with its capability)."""
    from nodelang.social_surface import SocialSurface
    return SocialSurface().apply(root, digest, decision, capability=founder_decision.CAPABILITY)


def _row(hold):
    from nodelang import hook_decision
    return hook_decision._read_holds(hook_decision._ask_path(os.environ))["holds"][hold]


def test_whatsapp_first_wins_and_the_receipt_is_kept(root, profile):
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
    founder_decision.ask_apply(hold, digest, "approve", os.environ)
    assert _row(hold)["receipt"] == row_before["receipt"]
    with pytest.raises(ValueError):
        founder_decision.ask_apply(hold, digest, "deny", os.environ)


def test_a_second_reaction_after_his_decision_does_nothing(root, profile):
    """Coordinator check on 637e7e63: one card, one decision. A later ✅ or ❌ (new reaction ids, card still listed as
    pending) is closed and changes neither the decision nor its receipt."""
    from nodelang import hook_decision
    hold, digest = _hold()
    card = {"id": hold, "input_digest": digest, "approvalKind": "ask", "status": "pending", "title": "Send"}
    created = _posted(root, card)
    _react(root, "r1", "✅", ts=created)
    assert wa.apply_decisions([card], _ask_decide, base=root, now=created + 5) == [("r1", "approve")]
    assert _row(hold)["receipt"] == {"via": "whatsapp", "message": "r1", "card_message": "note1"}
    assert _row(hold)["permit_open"] is True
    asked_as = {"vendor": "Codex", "session": "s1", "task": "", "project": ""}   # who _hold() asked as
    assert hook_decision._take_permit(digest, os.environ, asked_as)            # the one effect
    first = _row(hold)                                   # the complete decided row after its one effect
    assert first["permit_open"] is False
    answers = len(_outbox(root))
    # later reactions in time order (r9 before r2: not id order); each is closed, and (design owner, 16:55 burst)
    # the "already decided" answers of one minute go out as one reply that counts them
    _react(root, "r9", "✅", ts=created + 1)
    _react(root, "r2", "❌", ts=created + 2)
    assert wa.apply_decisions([card], _ask_decide, base=root, now=created + 5) == [("r9", "closed"), ("r2", "closed")]
    assert wa.apply_decisions([card], _ask_decide, base=root, now=created + 70) == []
    assert [text for _c, text, *_ in _outbox(root)[answers:]] == ["🤖 2 طلبات، كل واحد منهم اتقرر قبل كده"]
    row = _row(hold)
    assert row["status"] == "approved" and row["receipt"]["message"] == "r1"
    assert row == first                                  # same receipt, same record, no second permit opened
    assert not hook_decision._take_permit(digest, os.environ, asked_as)        # never a second effect


def test_app_first_wins_and_whatsapp_runs_nothing_again(root, profile):
    hold, digest = _hold()
    card = {"id": hold, "input_digest": digest, "approvalKind": "ask", "status": "pending", "title": "Send"}
    _posted(root, card)
    founder_decision.ask_apply(hold, digest, "deny", os.environ)          # he decided in the app first
    _react(root, "r1", "✅")
    assert wa.apply_decisions([card], _ask_decide, base=root) == [("r1", "closed")]  # listed as pending a moment ago
    row = _row(hold)
    assert row["status"] == "declined" and "receipt" not in row and not row.get("permit_open")


def test_whatsapp_approve_of_an_app_approved_card_is_closed(root, profile):
    from nodelang import hook_decision
    hold, digest = _hold()
    card = {"id": hold, "input_digest": digest, "approvalKind": "ask", "status": "pending", "title": "Send"}
    _posted(root, card)
    founder_decision.ask_apply(hold, digest, "approve", os.environ)
    original = {"vendor": "Codex", "session": "s1", "task": "", "project": ""}   # known from _hold(), not read back
    others = [{**original, "session": "s2"}, {**original, "vendor": "Claude"}, {**original, "task": "other-task"}]
    assert _row(hold)["asker"] == original
    for other in others:
        assert not hook_decision._take_permit(digest, os.environ, other)       # another actor cannot consume it
    assert hook_decision._take_permit(digest, os.environ, original)            # the agent used its one permit
    _react(root, "r1", "✅")
    assert wa.apply_decisions([card], _ask_decide, base=root) == [("r1", "closed")]
    assert not hook_decision._take_permit(digest, os.environ, _row(hold)['asker'])            # no second effect
    for anyone in [original] + others:
        assert not hook_decision._take_permit(digest, os.environ, anyone)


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
            results.append(("app", founder_decision.ask_apply(hold, digest, "approve", os.environ)["status"]))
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
    hold, digest = _hold()
    with pytest.raises(ValueError):
        founder_decision.ask_apply(hold, digest, "approve", os.environ, receipt={"message": ["x"]})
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
    # the cap is the shipped Settings value, written out here (Codex test review a05a83aa3fef): 6 an hour
    assert whatsapp_link._live()["waNoticePerHour"] == 6
    for n in range(6 - 1):
        assert whatsapp_link.tell_founder("warning %d" % n, root)["state"] == "queued"
    assert whatsapp_link.tell_founder("one too many", root)["state"] == "refused"
    assert len(_outbox(root)) == 6


def test_tell_founder_reads_the_cap_and_repeat_gap_from_live_settings(root, monkeypatch):
    """Settings › WhatsApp is read on every notice: a changed cap or repeat gap applies to the next call, at the exact
    boundaries (a notice counts while created > now - window), under a fixed clock."""
    from nodelang.settings_owner import whatsapp_bridge_settings
    settings = Path(whatsapp_bridge_settings()[0])
    settings.parent.mkdir(parents=True, exist_ok=True)

    def choose(**values):
        held = json.loads(settings.read_text(encoding="utf-8")) if settings.exists() else {}
        settings.write_text(json.dumps({**held, **values}), encoding="utf-8")

    clock = {"now": 1_800_000_000}
    monkeypatch.setattr(time, "time", lambda: clock["now"])
    t0 = clock["now"]

    def tell(text, at):
        clock["now"] = t0 + at
        return whatsapp_link.tell_founder(text, root)

    def sent():
        return [text for _c, text, *_ in _outbox(root)]

    choose(waNoticePerHour=2, waNoticeDedupeMin=90)
    assert tell("a", 0) == {"ok": True, "state": "queued"}
    assert tell("b", 0) == {"ok": True, "state": "queued"}
    assert tell("c", 0) == {"ok": False, "state": "refused", "reason": "He was told 2 things this hour; wait."}
    assert sent() == ["🤖 a", "🤖 b"]
    choose(waNoticePerHour=3)                                         # changed between calls: the next call uses it
    assert tell("c", 0) == {"ok": True, "state": "queued"}
    assert tell("d", 3599) == {"ok": False, "state": "refused", "reason": "He was told 3 things this hour; wait."}
    assert tell("d", 3600) == {"ok": True, "state": "queued"}           # the hour boundary: a, b, c no longer count
    assert tell("a", 3600) == {"ok": True, "state": "already_told"}     # 90 minutes, not a fixed 60
    assert tell("a", 5399) == {"ok": True, "state": "already_told"}
    choose(waNoticeDedupeMin=120)                                     # the repeat gap changed between calls
    assert tell("a", 5400) == {"ok": True, "state": "already_told"}
    assert tell("a", 7199) == {"ok": True, "state": "already_told"}
    assert sent() == ["🤖 a", "🤖 b", "🤖 c", "🤖 d"]
    assert tell("a", 7200) == {"ok": True, "state": "queued"}           # the repeat boundary: told again
    assert sent() == ["🤖 a", "🤖 b", "🤖 c", "🤖 d", "🤖 a"]


def test_tell_founder_redacts_secrets(root):
    fake = "sk-" + "y" * 16
    whatsapp_link.tell_founder("token=%s leaked in a log" % fake, root)
    assert fake not in _outbox(root)[0][1]


def test_send_never_accepts_a_notice_trigger_for_any_chat(root, monkeypatch):
    import hashlib
    import nodelang.social_surface as surface
    monkeypatch.setattr(surface.SocialSurface, "__init__", lambda self, *a, **k: None)
    held = []
    monkeypatch.setattr(surface.SocialSurface, "prepare_whatsapp_reply",
                        lambda self, chat, text, label="": held.append((chat, text, label)) or {"id": "c"})
    text = "🤖 hi"
    notice = "notice:" + hashlib.sha256(text.encode()).hexdigest()
    other = whatsapp_link.send("201000000001@s.whatsapp.net", text, root=root, trigger=notice)
    assert other["state"] == "held_for_approval"
    assert other == {"ok": False, "state": "held_for_approval", "card": "c",
                     "reason": "Waiting for the user's Approve in ArchHub; nothing was sent."}
    assert held == [("201000000001@s.whatsapp.net", text, "")] and _outbox(root) == []
    own = whatsapp_link.send(GROUP, text, root=root, trigger=notice)
    assert own["state"] == "refused"  # his channel: no card
    assert own == {"ok": False, "state": "refused", "reason": whatsapp_link.OWN_CHANNEL_REFUSAL}
    assert held == [("201000000001@s.whatsapp.net", text, "")]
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


@pytest.mark.parametrize("legacy", [False, True], ids=["fresh-store", "older-release-notice-stored"])
@pytest.mark.parametrize("first, second", [("a", "🤖 a"), ("🤖 a", "a")], ids=["bare-first", "robot-first"])
def test_tell_founder_bare_or_robot_is_one_row_and_one_dispatch(root, first, second, legacy):
    """The same notice told bare and robot-prefixed, in either order, through tell_founder: one queued row whose
    trigger is the digest of the text actually sent, and the bridge (run for real on this store) dispatches it once.
    A bare-digest notice an older release already sent counts as that notice: nothing more is dispatched."""
    import hashlib
    store = root / "whatsapp" / "link.sqlite3"
    digest = lambda text: "notice:" + hashlib.sha256(text.encode("utf-8")).hexdigest()
    if legacy:
        seq = whatsapp_link.queue(store, GROUP, "a", trigger=digest("a"))
        with _db(root) as db:
            db.execute("UPDATE outbox SET state = 'sent', message_id = 'old1', created = ? WHERE seq = ?",
                       (int(time.time()) - 10, seq))
    before = _outbox(root)
    assert whatsapp_link.tell_founder(first, root) == {"ok": True, "state": "queued"}
    assert whatsapp_link.tell_founder(second, root) == {"ok": True, "state": "already_told"}
    assert _outbox(root)[len(before):] == [(GROUP, "🤖 a", "text", None, digest("🤖 a"))]
    out = _bridge_node("""
import { DatabaseSync } from 'node:sqlite';
import { authorize, nextRow } from 'BRIDGE/authorize.mjs';
const db = new DatabaseSync(%s);
const sent = [];
for (let row = nextRow(db); row; row = nextRow(db)) {
  db.prepare("UPDATE outbox SET state = 'sending' WHERE seq = ?").run(row.seq);
  const ok = authorize({ db, channelDb: db, row, founderIds: new Set(), channel: %s, now: Number(row.created),
    triggerWindowS: 1800, cardWindowS: 60, noticePerHour: 6, noticeDedupeS: 3600 });
  db.prepare("UPDATE outbox SET state = ?, message_id = ? WHERE seq = ?").run(ok ? 'sent' : 'refused', ok ? 'wa' + row.seq : null, row.seq);
  if (ok) sent.push([row.chat, row.text, row.trigger]);
}
db.close();
console.log(JSON.stringify(sent));
""" % (json.dumps(str(store)), json.dumps(GROUP)))
    assert out[0] == ([] if legacy else [[GROUP, "🤖 a", digest("🤖 a")]])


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
                        lambda self, chat, text, label="": held.append((chat, text, label)) or {"id": "card-x"})
    return held


def test_a_send_to_his_own_channel_without_a_live_trigger_is_refused_with_no_card(root, monkeypatch):
    """Founder rule 2026-12-01: agent work never lands as an Approve card. A text to his own channel goes through
    whatsapp.tell_founder; a stale or reused trigger is refused, nothing is sent and no card is made."""
    held = _card_recorder(monkeypatch)
    answer = whatsapp_link.send(GROUP, "🤖 status", root=root, trigger="AC0D5405")
    assert answer["state"] == "refused" and "card" not in answer
    assert answer["reason"] == "Use whatsapp.tell_founder for messages to him; nothing was sent."
    assert held == [] and _outbox(root) == []


@pytest.mark.parametrize("case", ["missing", "expired", "consumed", "valid"])
def test_a_send_to_his_own_channel_is_sent_only_on_his_live_unused_message(root, monkeypatch, case):
    """His own channel through whatsapp.send: no trigger, his message older than waTriggerMin, or an id already used
    (a read receipt's anchor) is refused with no card and nothing written; his fresh message queues exactly one row."""
    held = _card_recorder(monkeypatch)
    now = int(time.time())
    _say(root, "m-old", "send the status", ts=now - whatsapp_link._live()["waTriggerMin"] * 60 - 5, quoted=None)
    _say(root, "m-used", "send the status", quoted=None)
    _say(root, "m-ok", "send the status", quoted=None)
    store = root / "whatsapp" / "link.sqlite3"
    seq = whatsapp_link.queue(store, GROUP, "", kind="read", ref="m-used")
    with _db(root) as db:
        db.execute("UPDATE outbox SET state = 'read', message_id = 'm-used' WHERE seq = ?", (seq,))
    before = _outbox(root)
    trigger = {"missing": "", "expired": "m-old", "consumed": "m-used", "valid": "m-ok"}[case]
    answer = whatsapp_link.send(GROUP, "🤖 status", root=root, trigger=trigger, wait=0)
    assert held == []
    if case == "valid":
        assert answer == {"ok": False, "state": "timeout",
                          "reason": "WhatsApp has not confirmed yet; check the chat before resending."}
        assert _outbox(root) == before + [(GROUP, "🤖 status", "text", None, "m-ok")]
    else:
        assert answer == {"ok": False, "state": "refused", "reason": whatsapp_link.OWN_CHANNEL_REFUSAL}
        assert _outbox(root) == before


@pytest.mark.parametrize("case", ["absent", "unknown", "stale"])
def test_a_send_to_another_person_without_a_trigger_is_still_held_for_his_approve(root, monkeypatch, case):
    held = _card_recorder(monkeypatch)
    now = int(time.time())
    with _db(root) as db:
        db.execute("CREATE TABLE asks (id TEXT PRIMARY KEY, chat TEXT, target TEXT, ts INTEGER)")
        db.execute("INSERT INTO asks VALUES ('ask-old', ?, 'm1', ?)", (STRANGER, now - whatsapp_link._live()["waTriggerMin"] * 60 - 5))
        db.execute("INSERT INTO asks VALUES ('ask-new', ?, 'm1', ?)", (STRANGER, now))
    assert whatsapp_link.authorized("ask-new", STRANGER, root)   # the same ask, fresh, would act: only age refuses
    trigger = {"absent": "", "unknown": "AC0D5405", "stale": "ask-old"}[case]
    answer = whatsapp_link.send(STRANGER, "drawings attached", root=root, trigger=trigger)
    assert answer["state"] == "held_for_approval" and _outbox(root) == []
    assert answer == {"ok": False, "state": "held_for_approval", "card": "card-x",
                      "reason": "Waiting for the user's Approve in ArchHub; nothing was sent."}
    assert held == [(STRANGER, "drawings attached", "")]


def test_a_reply_prepared_for_his_own_channel_is_refused_with_no_card(root, monkeypatch):
    from nodelang import native_agent_mcp
    held = _card_recorder(monkeypatch)
    monkeypatch.setattr(whatsapp_link, "channel", lambda base=None: GROUP)
    sends = []
    monkeypatch.setattr(whatsapp_link, "send", lambda *a, **k: sends.append((a, k)) or {"ok": True})
    monkeypatch.setattr(whatsapp_link, "queue", lambda *a, **k: sends.append((a, k)) or 1)
    answer = native_agent_mcp.whatsapp_reply(GROUP, "🤖 status")
    assert answer["state"] == "refused" and held == []
    assert answer == {"ok": False, "state": "refused", "reason": whatsapp_link.OWN_CHANNEL_REFUSAL}
    assert sends == [] and _outbox(root) == []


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
    monkeypatch.setattr(whatsapp_link, "send", lambda chat, text, **kw: sent.append((chat, text, kw))
                        or {"ok": True, "id": "WA1"})
    # The pending row exactly as release 0b5c1c3 wrote it to settings/social.json (its _prepare_reply), read back
    # by the current code: no fingerprint field, only the exact inputs.
    inputs = {"chat": GROUP, "text": "🤖 x"}
    digest = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    root_id = "social-post:" + hashlib.sha256(("whatsapp\n" + digest).encode()).hexdigest()[:32]
    release_row = {"id": root_id, "draft": "", "platform": "WhatsApp", "account": "Channel", "inputs": inputs,
                   "input_digest": digest, "operation": "whatsapp.reply", "text": "🤖 x", "status": "pending",
                   "created": 1765000000.0}
    store = tmp_path / "settings" / "social.json"
    store.write_text(json.dumps({"state": {}, "posts": [release_row]}), encoding="utf-8")
    assert SocialSurface()._post(root_id) == release_row                           # exact stored inputs, unchanged
    card = SocialSurface().card(root_id)
    assert (card["id"], card["input_digest"], card["text"], card["status"], card["operation"]) == (
        root_id, digest, "🤖 x", "pending", "whatsapp.reply")
    assert SocialSurface().prepare_whatsapp_reply(GROUP, "🤖 x", "Channel")["id"] == root_id  # the same card, not a new one
    assert [row["id"] for row in json.loads(store.read_text(encoding="utf-8"))["posts"]] == [root_id]
    assert "card:" not in json.dumps(SocialSurface().card(card["id"]))            # no fingerprint is stored
    assert "card2:" not in json.dumps(SocialSurface().card(card["id"]))
    changed = hashlib.sha256(json.dumps({"chat": GROUP, "text": "🤖 y"}, sort_keys=True).encode()).hexdigest()
    with pytest.raises(ValueError, match="exact"):
        _social_apply(card["id"], "changed-digest", "approve")           # a changed card: refused, nothing sent
    with pytest.raises(ValueError, match="exact"):
        _social_apply(card["id"], changed, "approve")                    # the digest of a changed text
    assert sent == [] and SocialSurface()._post(root_id) == release_row
    done = _social_apply(card["id"], card["input_digest"], "approve")      # his Approve after the update
    old = "card:%s:%s" % (card["id"], hashlib.sha256("🤖 x".encode()).hexdigest())  # 0b5c1c3 format
    assert done["status"] == "posted" and len(sent) == 1
    assert sent[0][2]["trigger"] == whatsapp_link.card_trigger(card["id"], "🤖 x", chat=GROUP) != old
    v2 = hashlib.sha256(("card-v2\n%s\n%s" % (GROUP, "🤖 x")).encode("utf-8")).hexdigest()  # worked out here
    assert sent == [(GROUP, "🤖 x", {"trigger": "card2:%s:%s" % (root_id, v2)})]   # the current card prefix
    assert done["receipt"] == {"message_id": "WA1"}
    persisted = SocialSurface()._post(root_id)
    assert persisted["status"] == "posted" and persisted["receipt"] == {"message_id": "WA1"}
    assert _social_apply(card["id"], card["input_digest"], "approve")["status"] == "posted"  # repeat Approve
    assert len(sent) == 1


@pytest.mark.parametrize("field, changed", [("text", "🤖 y"), ("chat", STRANGER)], ids=["text", "destination"])
def test_a_reply_card_changed_in_the_store_after_review_is_refused_on_the_original_digest(tmp_path, monkeypatch,
                                                                                         field, changed):
    """Codex test review of 3d2cf0e1: the stored inputs (text, then destination) change after he reviewed the card,
    while the digest he approved is kept. His Approve with that original digest is refused and nothing is sent."""
    from nodelang.social_surface import SocialSurface
    _surface(tmp_path, monkeypatch)
    sent = []
    monkeypatch.setattr(whatsapp_link, "send", lambda chat, text, **kw: sent.append((chat, text, kw))
                        or {"ok": True, "id": "WA1"})
    card = SocialSurface().prepare_whatsapp_reply(GROUP, "🤖 x", "Channel")       # what he reviewed
    owner = SocialSurface()
    with owner.lock:
        posts = owner._posts()
        posts[0]["inputs"][field] = changed                                        # changed after review
        owner.store.update({"posts": posts})
    tampered = SocialSurface()._post(card["id"])
    assert tampered["inputs"][field] == changed and tampered["input_digest"] == card["input_digest"]
    with pytest.raises(ValueError, match="exact"):
        _social_apply(card["id"], card["input_digest"], "approve")
    assert sent == []
    assert SocialSurface()._post(card["id"]) == tampered                          # still pending, nothing recorded


@pytest.mark.parametrize("platform, chat, named, shown", [
    ("WhatsApp", STRANGER, "Site Engineer (fake)", "Site Engineer (fake) · +201099999999"),
    ("WhatsApp", "201088888888@s.whatsapp.net", "", "+201088888888"),       # no stored name: the number, formatted
    ("Telegram", "-1001234", "Project Group (fake)", "Project Group (fake) · -1001234"),
    ("Telegram", "5550001", "", "5550001"),                                 # no stored title: the chat id
], ids=["whatsapp-named", "whatsapp-unnamed", "telegram-named", "telegram-unnamed"])
def test_a_reply_card_shows_the_destination_and_text_that_approve_sends(tmp_path, monkeypatch, platform, chat, named,
                                                                       shown):
    """His card rule (what, who, where): the reply card shows the exact destination by its name in his app and the
    exact text that is sent, both from the stored inputs the digest covers, never the agent's label or row text."""
    from nodelang import telegram_link
    SocialSurface, _sent = _surface(tmp_path, monkeypatch)
    link = whatsapp_link if platform == "WhatsApp" else telegram_link
    home = link.link_directory()
    home.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(home / "link.sqlite3") as db:   # the bridge's own tables (bridges/*/link.mjs)
        db.execute("CREATE TABLE names (%s TEXT PRIMARY KEY, name TEXT)" % ("jid" if platform == "WhatsApp" else "id"))
        db.execute("CREATE TABLE messages (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE, chat TEXT,"
                   " sender TEXT, name TEXT, from_me INTEGER, ts INTEGER, text TEXT, quoted TEXT)")
        db.execute("INSERT INTO messages (id, chat, sender, name, from_me, ts, text) VALUES ('in1', ?, ?, '', 0, ?, 'hi')",
                   (chat, chat, int(time.time())))  # the message being answered; the sender carries no name
        if named:
            db.execute("INSERT INTO names VALUES (?, ?)", (chat, named))
    sent = []
    monkeypatch.setattr(link, "send", lambda to, text, **kw: sent.append((to, text)) or {"ok": True, "id": "M1"})
    prepare = (SocialSurface().prepare_whatsapp_reply if platform == "WhatsApp"
               else SocialSurface().prepare_telegram_reply)
    card = prepare(chat, "🤖 drawings attached", "label the agent chose")
    owner = SocialSurface()
    with owner.lock:                                       # the row's display copies drift from the inputs
        posts = owner._posts()
        posts[0].update(text="🤖 something else", account="Somebody else")
        owner.store.update({"posts": posts})
    card = SocialSurface().card(card["id"])
    stored = SocialSurface()._post(card["id"])["inputs"]
    rows = {row["element"]: row["after"] for row in card["rows"]}
    assert [row["element"] for row in card["rows"]] == ["Account", "To", "Post"]
    assert all(set(row) == {"element", "before", "after"} for row in card["rows"])
    assert rows["Post"] == card["text"] == stored["text"] == "🤖 drawings attached"
    assert rows["To"] == shown
    # no raw WhatsApp id; a Telegram chat id is its number, shown only as the To row's number part
    assert chat not in json.dumps(rows) or (platform == "Telegram" and rows["To"] in (chat, named + " · " + chat))
    # the title names the same destination as To; the agent's label (and the row's account copy) is never shown
    assert card["title"] == "Reply on %s to %s" % (platform, rows["To"])
    assert rows["Account"] == platform
    assert "label the agent chose" not in json.dumps(card) and "Somebody else" not in json.dumps(card)
    _social_apply(card["id"], card["input_digest"], "approve")
    assert sent == [(stored["chat"], rows["Post"])]                      # what was shown is what was sent


def _reply_card(tmp_path, monkeypatch, platform, chat, tables):
    """A reply card over a temp bridge store holding exactly `tables` ({table: [rows]}, the bridge's own schema)."""
    from nodelang import telegram_link
    SocialSurface, _sent = _surface(tmp_path, monkeypatch)
    link = whatsapp_link if platform == "WhatsApp" else telegram_link
    home = link.link_directory()
    home.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(home / "link.sqlite3") as db:
        db.execute("CREATE TABLE IF NOT EXISTS names (%s TEXT PRIMARY KEY, name)" % ("jid" if platform == "WhatsApp" else "id"))
        db.execute("CREATE TABLE IF NOT EXISTS messages (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE, chat TEXT,"
                   " sender TEXT, name TEXT, from_me INTEGER, ts INTEGER, text TEXT, quoted TEXT)")
        db.executemany("INSERT OR IGNORE INTO names VALUES (?, ?)", tables.get("names", []))
        db.executemany("INSERT OR IGNORE INTO messages (id, chat, sender, name, from_me, ts, text)"
                       " VALUES (?, ?, ?, ?, 0, 1, 'hi')", tables.get("messages", []))
    prepare = (SocialSurface().prepare_whatsapp_reply if platform == "WhatsApp"
               else SocialSurface().prepare_telegram_reply)
    card = prepare(chat, "🤖 noted", "label the agent chose")
    return card, home


def test_a_whatsapp_reply_card_names_one_chat_without_scanning_the_chat_list(tmp_path, monkeypatch):
    """Codex review of 34d55893: the name is one bounded lookup in whatsapp_link, never the whole chat list; a
    one-to-one chat with no contact name shows its newest push name, a group never shows a member's push name."""
    monkeypatch.setattr(whatsapp_link, "chat_choices", lambda *a, **k: pytest.fail("the chat list was scanned"))
    person, group = "201077777777@s.whatsapp.net", "120363000000001@g.us"
    messages = [("p1", person, person, "Old Push Name (fake)"), ("p2", person, person, "Site Engineer (fake)"),
                ("g1", group, "201066666666@s.whatsapp.net", "A Member (fake)")]
    card, _home = _reply_card(tmp_path, monkeypatch, "WhatsApp", person, {"messages": messages})
    assert card["title"] == "Reply on WhatsApp to Site Engineer (fake) · +201077777777"
    card, _home = _reply_card(tmp_path, monkeypatch, "WhatsApp", group, {"messages": messages})
    assert card["title"] == "Reply on WhatsApp to 120363000000001"
    assert whatsapp_link.chat_name(group) is None and whatsapp_link.chat_name(person) == "Site Engineer (fake)"


def test_a_telegram_reply_card_names_the_exact_chat(tmp_path, monkeypatch):
    """Codex review of 34d55893: an exact-id title, never a substring search that a busier chat with a longer id can
    crowd out, and a chat with a stored title but no stored messages still has its name."""
    busy = [("b%d" % n, "-10012345", "-10012345", "") for n in range(60)]           # 60 messages in a competing chat
    names = [("-10012345", "Other Group (fake)"), ("-1001234", "Project Group (fake)"), ("-1009999", "Quiet Group (fake)")]
    card, _home = _reply_card(tmp_path, monkeypatch, "Telegram", "-1001234",
                              {"names": names, "messages": busy + [("t1", "-1001234", "-1001234", "")]})
    assert card["title"] == "Reply on Telegram to Project Group (fake) · -1001234"
    card, _home = _reply_card(tmp_path, monkeypatch, "Telegram", "-1009999", {"names": names, "messages": busy})
    assert card["title"] == "Reply on Telegram to Quiet Group (fake) · -1009999"     # names only, no messages


@pytest.mark.parametrize("case", ["malformed-status", "non-string-name", "lookup-raises", "lookup-returns-a-number"])
def test_a_reply_card_name_lookup_failure_shows_the_number(tmp_path, monkeypatch, case):
    """Codex review of 34d55893: any failure in the optional name lookup renders the card with the number."""
    from nodelang import telegram_link
    names = [("5550001", 42 if case == "non-string-name" else "Project Lead (fake)")]
    if case == "lookup-raises":
        monkeypatch.setattr(telegram_link, "chat_title", lambda *a, **k: {}.get("x").strip(), raising=False)
    if case == "lookup-returns-a-number":
        monkeypatch.setattr(telegram_link, "chat_title", lambda *a, **k: 42, raising=False)
    card, home = _reply_card(tmp_path, monkeypatch, "Telegram", "5550001",
                             {"names": names, "messages": [("t1", "5550001", "5550001", "")]})
    if case == "malformed-status":
        (home / "status.json").write_text("[]", encoding="utf-8")              # a list where an object belongs
    from nodelang.social_surface import SocialSurface
    shown = SocialSurface().card(card["id"])
    expected = "Project Lead (fake) · 5550001" if case == "malformed-status" else "5550001"
    assert shown["title"] == "Reply on Telegram to %s" % expected
    assert {row["element"]: row["after"] for row in shown["rows"]}["To"] == expected


def test_two_chats_with_one_push_name_show_their_own_numbers(tmp_path, monkeypatch):
    """Integrations rerun of f9dbb14cc: a push name is sender-controlled, so it never stands alone; two chats that
    share one push name get different To rows and titles, and each shows the number the reply goes to."""
    first, second = "201001110001@s.whatsapp.net", "201002220002@s.whatsapp.net"
    messages = [("a1", first, first, "Site Engineer (fake)"), ("b1", second, second, "Site Engineer (fake)")]
    shown = []
    for chat in (first, second):
        card, _home = _reply_card(tmp_path, monkeypatch, "WhatsApp", chat, {"messages": messages})
        to = {row["element"]: row["after"] for row in card["rows"]}["To"]
        assert card["title"] == "Reply on WhatsApp to %s" % to
        shown.append(to)
    assert shown == ["Site Engineer (fake) · +201001110001", "Site Engineer (fake) · +201002220002"]


def test_with_social_withdraw_off_no_agent_can_close_a_reply_card(tmp_path, monkeypatch):
    """Codex release review 989d4ee2325a: the reply rows record no asker, so train 1 ships social withdraw off: a
    social-post id passed to withdraw_approval never reaches the social store and the card stays pending."""
    from nodelang import hook_decision
    assert hook_decision.SOCIAL_WITHDRAW is False
    SocialSurface, sent = _surface(tmp_path, monkeypatch)
    card = SocialSurface().prepare_whatsapp_reply(GROUP, "🤖 someone else's note", "Channel")
    withdrawn = []
    monkeypatch.setattr(SocialSurface, "withdraw", lambda self, *a: withdrawn.append(a) or {"status": "withdrawn"})
    with pytest.raises(KeyError) as refused:   # not an approval-store card: the social store is never asked
        hook_decision.withdraw_approval(os.environ, card["id"], "Another agent", "not mine")
    assert refused.value.args == (card["id"],)
    assert SocialSurface().card(card["id"])["status"] == "pending" and sent == []
    assert withdrawn == []


def test_a_withdrawn_social_card_keeps_no_caller_text(tmp_path, monkeypatch):
    """Integrations+social review on 98708ce26 #2: a withdrawal never stores or shows the caller's who or reason (they
    were persisted and returned unfiltered). The card closes as withdrawn, runs nothing, and its notice is a fixed
    text; behaviour with social withdraw switched on (it ships off in train 1)."""
    from nodelang import hook_decision
    monkeypatch.setattr(hook_decision, "SOCIAL_WITHDRAW", True)
    SocialSurface, sent = _surface(tmp_path, monkeypatch)
    card = SocialSurface().prepare_whatsapp_reply(GROUP, "🤖 duplicate note", "Channel")
    secret_who, secret_reason = "Claude sk-live-PROBE", "token sk-live-PROBE for +20 100 123 4567"
    closed = hook_decision.withdraw_approval(os.environ, card["id"], secret_who, secret_reason)
    assert closed["status"] == "withdrawn" and closed["notice"]["text"] == "Withdrawn, nothing ran"
    stored = SocialSurface()._post(card["id"])
    assert "PROBE" not in json.dumps(stored) and "PROBE" not in json.dumps(closed), stored
    assert "4567" not in json.dumps(stored) and sent == []
    assert SocialSurface().notice_seen(card["id"])["notice"]["seen"] is True
    with pytest.raises(ValueError):  # a withdrawn card can never be approved after
        _social_apply(card["id"], card["input_digest"], "approve")
    assert sent == []


def test_a_post_from_his_own_draft_cannot_be_withdrawn_by_an_agent(tmp_path, monkeypatch):
    from nodelang import hook_decision, social_surface
    monkeypatch.setattr(hook_decision, "SOCIAL_WITHDRAW", True)
    SocialSurface, _sent = _surface(tmp_path, monkeypatch)
    hosts = []
    monkeypatch.setattr(social_surface, "http_host", lambda: hosts.append("http_host") or None)
    owner = SocialSurface()
    with owner.lock:
        owner.store.update({"posts": [{"id": "social-post:mine", "draft": "d1", "platform": "LinkedIn", "account": "me",
                                       "inputs": {}, "input_digest": "x", "operation": "linkedin.post", "text": "hi",
                                       "status": "pending", "created": time.time()}]})
    store = tmp_path / "settings" / "social.json"
    before = store.read_bytes()
    with pytest.raises(ValueError, match="^Only an agent's own reply card can be withdrawn; this one waits for the user.$"):
        hook_decision.withdraw_approval(os.environ, "social-post:mine", "Claude", "not needed")   # the public path
    assert store.read_bytes() == before and _sent == [] and hosts == []
    with pytest.raises(ValueError):
        owner.withdraw("social-post:mine", "Claude", "not needed")
    assert owner.card("social-post:mine")["status"] == "pending"
    assert store.read_bytes() == before and _sent == [] and hosts == []


def test_a_closed_app_leaves_no_whatsapp_watcher_on_the_store(tmp_path, monkeypatch):
    """The gate's 'database is locked' and a responder that never saw its ask: an earlier server in the same process
    had closed, but its two watcher threads kept ticking on whatever store the next caller pointed at. The watchers
    belong to the server: close() ends them."""
    import threading
    from nodelang import account_sync, brain_files, telegram_link
    from nodelang.nograph_server import NoGraphServer
    for module in (whatsapp_link, telegram_link):
        monkeypatch.setattr(module, "register_with_account", lambda: None)
        monkeypatch.setattr(module, "resume_in_background", lambda: None)
    monkeypatch.setattr(account_sync, "restore_in_background", lambda: None)
    monkeypatch.setattr(brain_files, "sync_in_background", lambda force=False: None)
    monkeypatch.setattr(NoGraphServer, "_start_admitted_services", lambda _server: None)
    monkeypatch.setattr(NoGraphServer, "ensure_cloud_relay", lambda _server: None)
    names = {"whatsapp-approvals", "whatsapp-responder"}
    mine = lambda: [t for t in threading.enumerate() if t.name in names and t not in before]
    before = set(threading.enumerate())
    server = NoGraphServer(tmp_path / "app").start()
    try:
        server._warm_after_listen()
        assert sorted(t.name for t in mine()) == sorted(names)
    finally:
        server.close()
    for thread in mine():
        thread.join(timeout=10)
    assert mine() == []


# ---- an agent's react or send through ArchHub never decides a card (only his own phone does) ----

HIS_LID = FOUNDER[1]  # his phone as the channel reports it: from_me = 0, the same sender as his group messages


def _agent_acts(root, kind, text, *, state="sending", message_id=None):
    """An agent's whatsapp.react / whatsapp.send on the card note, as whatsapp_link.queue writes it (trigger: one of
    his recent messages); 'sending' is the moment before the bridge records WhatsApp's id for it."""
    with _db(root) as db:
        db.execute("INSERT INTO outbox (chat, text, state, message_id, created, kind, ref, ref_from_me, trigger)"
                   " VALUES (?, ?, ?, ?, ?, ?, 'note1', 1, 'his-message')",
                   (GROUP, text, state, message_id, int(time.time()), kind))


@pytest.mark.parametrize("state", ["sending", "sent"])
def test_an_agent_react_check_on_a_pending_card_never_decides(root, profile, state):
    hold, digest = _hold()
    card = {"id": hold, "input_digest": digest, "approvalKind": "ask", "status": "pending", "title": "Send"}
    _posted(root, card)
    _agent_acts(root, "react", "✅", state=state, message_id="agent-react" if state == "sent" else None)
    _react(root, "agent-react", "✅", sender=FOUNDER[0], from_me=1)  # WhatsApp's echo of the bridge's own reaction
    before = _outbox(root)
    decided = wa.apply_decisions([card], _ask_decide, base=root)  # B13 (signed rows win) refuses from_me before B7's check
    assert [i for i, _o in decided] == ["agent-react"] and {o for _i, o in decided} <= {"refused: sent by ArchHub", "refused: not the founder"}, decided
    assert _row(hold)["status"] == "pending" and _outbox(root) == before  # nothing decided, nothing sent


@pytest.mark.parametrize("words", ["موافق", "approve", "أيوة"])
def test_an_agent_send_quoting_the_card_never_decides(root, profile, words):
    hold, digest = _hold()
    card = {"id": hold, "input_digest": digest, "approvalKind": "ask", "status": "pending", "title": "Send"}
    _posted(root, card)
    _agent_acts(root, "text", words)
    _say(root, "agent-say", "🤖 " + words, sender=FOUNDER[0], from_me=1)  # the bridge sends every text with the robot
    _say(root, "agent-say-bare", words, sender=FOUNDER[0], from_me=1)  # and its outbox row marks it even unprefixed
    before = _outbox(root)
    outcomes = dict(wa.apply_decisions([card], _ask_decide, base=root))
    assert set(outcomes.values()) <= {"refused: sent by ArchHub", "refused: not a yes or no", "refused: not the founder"}, outcomes
    assert _row(hold)["status"] == "pending" and _outbox(root) == before


def test_his_phone_check_decides_once_even_after_an_agent_reacted(root, profile):
    hold, digest = _hold()
    card = {"id": hold, "input_digest": digest, "approvalKind": "ask", "status": "pending", "title": "Send"}
    _posted(root, card)
    _agent_acts(root, "react", "✅")
    _react(root, "agent-react", "✅", sender=FOUNDER[0], from_me=1)
    _react(root, "phone-check", "✅", sender=HIS_LID, from_me=0)
    decided = wa.apply_decisions([card], _ask_decide, base=root)
    assert [i for i, _o in decided] == ["agent-react", "phone-check"] and decided[1][1] == "approve", decided
    assert decided[0][1] in {"refused: sent by ArchHub", "refused: not the founder"}, decided
    row = _row(hold)
    assert row["status"] == "approved" and row["receipt"]["message"] == "phone-check"
    assert row["record"]["decided"]["who"] == "founder (WhatsApp)"
    assert wa.apply_decisions([dict(card, status="approved")], _ask_decide, base=root) == []  # once


def test_an_agent_react_whose_echo_beats_the_send_never_decides(root, profile):
    """The real authorize + outboxDispatcher with a fake socket that delivers WhatsApp's echo of the reaction BEFORE
    sendMessage resolves (the window Codex found): the id is already on the row, the bridge does not keep the echo,
    and even a stored echo is refused by the app; the card stays pending."""
    hold, digest = _hold()
    card = {"id": hold, "input_digest": digest, "approvalKind": "ask", "status": "pending", "title": "Send"}
    _posted(root, card)
    _say(root, "his-message", "شوف ده", sender=HIS_LID, from_me=0, quoted=None)  # the trigger an agent may use
    _agent_acts(root, "react", "✅", state="approved")  # what whatsapp_link.send(kind='react') queues for the agent
    store = json.dumps(str(root / "whatsapp" / "link.sqlite3"))
    out = _bridge_node("""
import { DatabaseSync } from 'node:sqlite';
import { authorize, decisionReaction, outboxDispatcher } from 'BRIDGE/authorize.mjs';
const db = new DatabaseSync(STORE);
for (const c of ['done INTEGER']) { try { db.exec('ALTER TABLE outbox ADD COLUMN ' + c); } catch {} }
db.exec('CREATE TABLE IF NOT EXISTS asks (id TEXT PRIMARY KEY, chat TEXT, target TEXT, ts INTEGER, state TEXT)');
const G = GROUP, now = Date.now() / 1000, seen = [];
const sock = { sendMessage: async (jid, content, options) => {
  const echo = { key: { id: options.messageId, remoteJid: G, fromMe: true, participant: 'bridge@s.whatsapp.net' },
                 message: { reactionMessage: { key: { id: content.react.key.id }, text: content.react.text } },
                 messageTimestamp: Math.floor(now) };
  const row = db.prepare('SELECT state, message_id FROM outbox WHERE kind = ? ORDER BY seq DESC LIMIT 1').get('react');
  seen.push(['during send', row.state, row.message_id === options.messageId, decisionReaction(db, echo, G)]);
  // the worst case: an older bridge kept the echo anyway, before the send resolved
  db.prepare('INSERT INTO reactions (id, chat, target, sender, from_me, emoji, ts) VALUES (?, ?, ?, ?, 1, ?, ?)')
    .run(options.messageId, G, content.react.key.id, 'bridge@s.whatsapp.net', content.react.text, Math.floor(now));
  await new Promise((r) => setTimeout(r, 20));
  return { key: { id: options.messageId } };
} };
const dispatch = outboxDispatcher(db, { historyPage: 50, historyPerHour: 20, historySpacingS: 30 });
const authorized = (row) => authorize({ db, channelDb: db, row, founderIds: new Set([HIS]), channel: G, now,
  triggerWindowS: 1800, cardWindowS: 60 });
await dispatch(sock, { authorized, admitted: () => true, now });
const row = db.prepare("SELECT state FROM outbox WHERE kind = 'react'").get();
console.log(JSON.stringify([seen, row.state]));
""".replace("STORE", store).replace("GROUP", json.dumps(GROUP)).replace("HIS", json.dumps(HIS_LID)))
    seen, state = out[0]
    if seen:  # B7: the react left with its pre-chosen id, so its echo arriving first is already known as ours
        assert seen == [["during send", "sending", True, None]] and state == "sent", out
    else:     # B13 (signed rows win): the bridge never sends a reaction onto an approval note at all
        assert state != "sent", out
    before = _outbox(root)
    decided = wa.apply_decisions([card], _ask_decide, base=root)
    assert all(outcome in {"refused: sent by ArchHub", "refused: not the founder"} for _id, outcome in decided), decided
    assert _row(hold)["status"] == "pending" and _outbox(root) == before


def test_bridge_never_stores_its_own_decision_reaction_but_keeps_his_phone():
    out = _bridge_node("""
import { DatabaseSync } from 'node:sqlite';
import { decisionReaction } from 'BRIDGE/authorize.mjs';
const db = new DatabaseSync(':memory:');
db.exec(`CREATE TABLE outbox (seq INTEGER PRIMARY KEY AUTOINCREMENT, chat TEXT, text TEXT, state TEXT, message_id TEXT,
                              error TEXT, created INTEGER, kind TEXT, ref TEXT, ref_from_me INTEGER, trigger TEXT)`);
const G = 'g@g.us';
const react = (id, fromMe, sender, text = '✅', target = 'note1') => ({ key: { id, remoteJid: G, fromMe, participant: sender },
  message: { reactionMessage: { key: { id: target }, text } }, messageTimestamp: 5 });
db.prepare("INSERT INTO outbox (chat, text, state, kind, ref, trigger) VALUES (?, '✅', 'sending', 'react', 'note1', 'his')").run(G);
db.prepare("INSERT INTO outbox (chat, text, state, message_id, kind, ref, trigger) VALUES (?, '✅', 'sending', '3EB0OWN', 'react', 'note3', 'his')").run(G);
console.log(JSON.stringify([
  decisionReaction(db, react('agent', true, 'bridge@s.whatsapp.net'), G),   // the agent's own ✅ echo: never stored
  decisionReaction(db, react('agent-x', true, 'bridge@s.whatsapp.net', '❌'), G), // any from_me reaction on that note
  decisionReaction(db, react('3EB0OWN', false, '500000002@lid', '✅', 'note3'), G), // its pre-chosen id: ours
  decisionReaction(db, react('phone', false, '500000002@lid'), G),          // his phone: kept
  decisionReaction(db, react('mine', true, 'bridge@s.whatsapp.net', '❌', 'note2'), G), // from_me where the bridge never reacted
  decisionReaction(db, react('other', false, '500000002@lid'), 'x@g.us'),   // not his channel
]));
""")
    assert out[0] == [None, None, None, ["phone", "g@g.us", "note1", "500000002@lid", 0, "✅", 5],
                      ["mine", "g@g.us", "note2", "bridge@s.whatsapp.net", 1, "❌", 5], None]
