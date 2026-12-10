"""Approve cards in the founder's WhatsApp channel chat (founder 2026-12-06: "I must be able to approve from WhatsApp").

No second approval store. The cards stay with their owners (hook_decision's ask file, social, watcher) and are
decided through the one decision (hook_decision.decide), so the app and WhatsApp share one first-wins claim.
This module only carries them over the linked device that already exists (whatsapp_link + bridges/whatsapp):

- a pending card that is truly his decision (hook_decision.needs_founder: never routine agent work) is posted
  once to his channel as a short "🤖" note: what, who asks, the effect in plain words;
- his ✅/❌ reaction on that note, or a reply quoting it that says only "أيوة"/"لأ", decides it. Accepted only
  from his own JIDs (as WhatsApp reports the sender, never message text), in his channel, newer than the note,
  within decision_window, once per message id, never from a message the bridge itself sent, never for a quote of
  any other message; edits are never stored by the bridge;
- the decision applies exactly the card and input digest recorded when the note was posted, with the WhatsApp
  message id as its receipt, and the outcome is posted back.

Bridge-side tables in the main number's link.sqlite3: outbox (the note and its result, trigger
"approval:<card>:<digest>:<sha256 text>"), reactions (written by the bridge) and decisions (each decision message
evaluated once, with its outcome).
"""
from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from . import whatsapp_link

# The node's typed parameters (seconds, counts).
WHATSAPP_APPROVALS_NODE = {"id": "whatsapp.approvals", "params": {
    "tick": 3, "decision_window": 1800, "clock_skew": 120, "store_timeout": 10, "posts_per_tick": 5, "field_limit": 300}}
# Quiet hours are Settings › Connections › Notifications (quietFrom, quietTo); the card titles that still go then are
# Settings › Connections › WhatsApp (waUrgent). Both are read from settings_owner on each pass.
_P = WHATSAPP_APPROVALS_NODE["params"]
# hostskills is decided in the app only: its owner admits only the founder's Studio session (host_skill_owner.apply).
KINDS = ("ask", "canvas", "social", "watcher")
_EMOJI = {"✅": "approve", "❌": "deny"}
_WORDS = {"ايوه": "approve", "لا": "deny"}  # أيوة / لأ after _plain()
_DECISIONS = ("CREATE TABLE IF NOT EXISTS decisions (id TEXT PRIMARY KEY, card TEXT, outcome TEXT, at INTEGER)")
_log = logging.getLogger(__name__)


def _sha(text: str) -> str:
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def _plain(text: str) -> str:
    """One Arabic word as he types it: no diacritics or tatweel, one alef, final ta marbuta as ha, no punctuation."""
    text = re.sub(r"[ً-ْـ\s.!؟?،,]+", "", str(text or ""))
    text = re.sub("[أإآ]", "ا", text)
    return re.sub("ة$", "ه", text)


def word_decision(text: str) -> Optional[str]:
    return _WORDS.get(_plain(text))


def emoji_decision(emoji: str) -> Optional[str]:
    return _EMOJI.get(str(emoji or "").replace("️", ""))


def _field(value) -> str:
    from .agent_work import redact
    text = " ".join(str(redact(str(value or ""))).split())
    return text if len(text) <= _P["field_limit"] else text[:_P["field_limit"] - 1] + "…"


def card_text(card: dict) -> str:
    """The note in his channel: what happens, the exact target, who asks and why, in plain words (no ids)."""
    payload = card.get("payload") if isinstance(card.get("payload"), dict) else {}
    what = payload.get("what") or card.get("title") or "Approval needed"
    target = payload.get("target") or payload.get("to") or card.get("where") or ""
    who = " · ".join(dict.fromkeys(str(x) for x in (card.get("who") or "ArchHub", card.get("session")) if x))
    effect = card.get("summary") or card.get("description") or ""
    detail = card.get("text") if card.get("text") and card.get("text") != effect else ""
    return "\n".join(["🤖 موافقة مطلوبة: " + _field(what)] + (["فين: " + _field(target)] if target else []) + [
        "مين بيطلب: " + _field(who)] + (["ليه: " + _field(effect)] if effect else []) + (
        ["النص: " + _field(detail)] if detail else []) + [
        "✅ أو ❌ على الرسالة دي، أو رد عليها بـ أيوة / لأ"])


def _quiet(moment: float) -> bool:
    """Inside his quiet hours (Settings › Notifications; local time, may cross midnight; Off is never quiet)."""
    from .settings_owner import declared_setting, quiet_hours
    return quiet_hours(declared_setting("Connections.Quiet hours from"), declared_setting("Connections.Quiet hours until"),
                       time.strftime("%H:%M", time.localtime(moment)))


def _urgent() -> set:
    """Card titles that still go in quiet hours (Settings › WhatsApp, comma-separated)."""
    from .settings_owner import declared_setting
    return {part.strip() for part in str(declared_setting("Connections.Approvals that still go in quiet hours")).split(",")
            if part.strip()}


def _trigger(card_id: str, digest: str, text: str) -> str:
    return "approval:%s:%s:%s" % (card_id, digest, _sha(text))


def _parse(trigger: str):
    """(card id, input digest, text sha) of an approval trigger, else None. A group note's card id is its group id
    and its digest the hash of its frozen (card id, digest) pairs."""
    if not str(trigger or "").startswith("approval:"):
        return None
    head, digest, text_sha = trigger.rsplit(":", 2)
    return head[len("approval:"):], digest, text_sha


_VERBS = {"Delete": "يمسح", "Send": "يبعت", "Post": "ينشر", "Edit": "يعدّل", "Run a command": "يشغّل أمر"}
_PLACES = {"his files": "في ملفاتك", "workspace": "في مساحة شغل", "unknown": ""}


def group_text(group: dict) -> str:
    """One note for a group card. No paths, file names or session names (design §4.3.7): the asker's generic label,
    the verb, the path class and the count; each request by number. A numbered ✅ asks for that request's own note."""
    who = re.split(r"\s*/\s*", str(group.get("who") or "an agent"))[0] or "an agent"
    verb, place = _VERBS.get(group.get("action"), group.get("action") or ""), _PLACES.get(group.get("pathClass"), "")
    lines = ["🤖 %d طلبات من %s: %s %s" % (len(group["members"]), _field(who), verb, place)]
    for number, member in enumerate(group["members"], 1):
        made = member.get("at")
        lines.append("%d. %s%s" % (number, verb, time.strftime(" (%H:%M)", time.localtime(made)) if made else ""))
    return "\n".join(lines + ["❌ ترفض الكل. رقم + ✅ يبعتلك الطلب ده لوحده تراجعه وتوافق عليه، ورقم + ❌ يرفضه."])


def _numbered(text: str):
    """(item number, decision) of "2 ✅" / "2 أيوة" / "2 ❌" / "2 لأ", else None."""
    found = re.match(r"^\s*(\d{1,3})\s*[.:-]?\s*(\S+)\s*$", str(text or ""))
    if not found:
        return None
    said = emoji_decision(found.group(2)) or word_decision(found.group(2))
    return (int(found.group(1)), said) if said else None


def _store(base: Optional[Path] = None) -> Path:
    return whatsapp_link.link_directory(base) / "link.sqlite3"


def _db(store: Path) -> sqlite3.Connection:
    db = sqlite3.connect(store, timeout=_P["store_timeout"])
    db.execute(whatsapp_link._OUTBOX)
    for column in ("kind TEXT", "ref TEXT", "ref_from_me INTEGER", "trigger TEXT"):
        if column.split()[0] not in {row[1] for row in db.execute("PRAGMA table_info(outbox)")}:
            db.execute("ALTER TABLE outbox ADD COLUMN " + column)
    db.execute(_DECISIONS)
    db.execute("CREATE TABLE IF NOT EXISTS reactions (id TEXT PRIMARY KEY, chat TEXT, target TEXT, sender TEXT,"
               " from_me INTEGER, emoji TEXT, ts INTEGER)")
    return db


def post_cards(cards: list, needs_founder: Callable[[str], bool], *, base: Optional[Path] = None,
               skip: frozenset = frozenset(), now: Optional[float] = None) -> list:
    """Post each pending card of a listed kind once to his channel; returns the card ids queued. In quiet hours
    only urgent cards go; the rest go after them, behind one morning line."""
    chat = whatsapp_link.channel(base)
    if not chat:
        return []
    now = time.time() if now is None else now
    quiet, told = _quiet(now), False
    store, queued = _store(base), []
    with _db(store) as db:
        posted = {(_parse(t) or ("",))[0] for (t,) in db.execute(
            "SELECT trigger FROM outbox WHERE trigger LIKE 'approval:%' AND ref IS NULL")}
    grouped = set()
    for group in [c for c in cards if c.get("approvalKind") == "group" and c.get("status") == "pending"]:
        members = [m["id"] for m in group.get("members") or []]
        grouped.update(members)  # a grouped card is never posted on its own: its group note carries it
        if (len(queued) >= _P["posts_per_tick"] or group["id"] in posted or all(m in skip for m in members)
                or not any(m.get("status") == "pending" and needs_founder(m["id"]) for m in group["members"])
                or quiet and group.get("action") not in _urgent()):
            continue
        text = group_text(group)
        whatsapp_link.queue(store, chat, text, trigger=_trigger(group["id"], group["input_digest"], text))
        queued.append(group["id"])
    for card in cards:
        if str(card.get("id") or "") in grouped:
            continue
        identity, digest = str(card.get("id") or ""), str(card.get("input_digest") or "")
        if (len(queued) >= _P["posts_per_tick"] or card.get("status") != "pending" or not identity or not digest
                or identity in posted or identity in skip or (card.get("approvalKind") or card.get("kind")) not in KINDS):
            continue
        if card.get("approvalKind") in ("ask", "canvas") and not needs_founder(identity):
            continue  # F4: routine agent work and self-releasing drafts never reach his phone
        if quiet and card.get("title") not in _urgent():
            continue  # the night: it waits for the morning
        made = card.get("at")
        if not quiet and not told and isinstance(made, (int, float)) and _quiet(made) and now - made < 86400:
            day = time.strftime("%Y-%m-%d", time.localtime(now))
            whatsapp_link.tell_founder("🤖 صباح الخير: دي الطلبات اللي استنت من بالليل (%s)" % day, base)
            told = True
        text = card_text(card)
        whatsapp_link.queue(store, chat, text, trigger=_trigger(identity, digest, text))
        queued.append(identity)
    return queued


def _bare(jid: str) -> str:
    """A JID without its device suffix (as the bridge's bare()), so his phone and his linked PC are one identity."""
    return re.sub(r":\d+(?=@)", "", str(jid or ""))


def verdict(event: dict, *, chat: str, founders: set, store: Path, now: float):
    """(decision, card id, digest, card message id) for one candidate decision, or (None, reason)."""
    decision = emoji_decision(event["emoji"]) if event.get("emoji") is not None else word_decision(event.get("text"))
    pick = _numbered(event.get("text")) if event.get("emoji") is None else None
    if decision is None and pick is None:
        return None, "not a yes or no"
    if not chat or event["chat"] != chat:
        return None, "not his channel"
    if not (event["from_me"] or _bare(event["sender"]) in founders):
        return None, "not the founder"
    with sqlite3.connect(f"file:{store}?mode=ro", uri=True, timeout=_P["store_timeout"]) as db:
        # an id this bridge used (a sent message or a read receipt's anchor) never decides (Codex 6b3fa1d1f22e)
        if db.execute("SELECT 1 FROM outbox WHERE message_id = ? AND state IN ('sent', 'read')", (event["id"],)).fetchone():
            return None, "sent by ArchHub"
        note = db.execute("SELECT chat, text, trigger, created, ref FROM outbox WHERE message_id = ? AND state = 'sent'",
                          (event["target"],)).fetchone()
    parsed = _parse(note[2]) if note else None
    if not parsed or note[0] != chat or note[4] is not None or _sha(note[1]) != parsed[2]:
        return None, "not an approval card"
    # A message can only quote a note that existed; clock_skew allows for this PC's clock against WhatsApp's.
    if int(event["ts"]) < int(note[3]) - _P["clock_skew"] or now - int(event["ts"]) > _P["decision_window"]:
        return None, "too old"
    if parsed[0].startswith("app:group:"):
        # A note listing several requests: ❌ denies all, a number picks one; a bare yes is never an approve-all.
        if pick is not None:
            return ("pick",) + pick, parsed[0], parsed[1], event["target"]
        if decision != "deny":
            return None, "a group note takes a number"
    elif pick is not None:
        return None, "not a yes or no"
    return decision, parsed[0], parsed[1], event["target"]


def _candidates(store: Path, now: float, chat: str) -> list:
    """New reactions and quoting messages in his channel only (other chats are never read here)."""
    since = int(now - 2 * _P["decision_window"])
    with sqlite3.connect(f"file:{store}?mode=ro", uri=True, timeout=_P["store_timeout"]) as db:
        have = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        quoted = "quoted" in {row[1] for row in db.execute("PRAGMA table_info(messages)")} if "messages" in have else False
        rows = []
        if quoted:
            rows += [{"id": i, "chat": c, "sender": s, "from_me": bool(f), "ts": t, "text": x, "target": q, "emoji": None}
                     for i, c, s, f, t, x, q in db.execute(
                         "SELECT id, chat, sender, from_me, ts, text, quoted FROM messages WHERE quoted IS NOT NULL"
                         " AND chat = ? AND ts >= ? AND id NOT IN (SELECT id FROM decisions)", (chat, since))]
        rows += [{"id": i, "chat": c, "sender": s, "from_me": bool(f), "ts": t, "text": None, "target": q, "emoji": e}
                 for i, c, s, f, t, q, e in db.execute(
                     "SELECT id, chat, sender, from_me, ts, target, emoji FROM reactions WHERE chat = ? AND ts >= ?"
                     " AND id NOT IN (SELECT id FROM decisions)", (chat, since))]
    return sorted(rows, key=lambda row: (row["ts"], row["id"]))


_RESULT = {"approve": "🤖 تمام، اتوافق: ", "deny": "🤖 اترفض: ", "closed": "🤖 الطلب ده اتقرر قبل كده: ",
           "failed": "🤖 اتوافق بس التنفيذ فشل، شوفه في ArchHub: "}


_GROUP_HOW = "🤖 الرسالة دي فيها كذا طلب: رد برقم الطلب + ✅ أو ❌ (مثلاً 2 ✅)، أو ❌ لرفض الكل."


def _group_pick(found, listed: dict, decide: Callable, store: Path, chat: str, event: dict) -> str:
    """A numbered answer on a group note. A deny decides that one frozen member. An approve never approves from the
    group note: it posts that request's own note (its target in plain words), which he then quotes with ✅."""
    (_, number, said), group_id, members_sha, note_id = found
    group = listed.get(group_id) or {}
    members = group.get("members") or []
    if group.get("input_digest") != members_sha or not 1 <= number <= len(members):
        return "refused: no such request"
    member = members[number - 1]
    card = listed.get(member["id"]) or {}
    if member.get("status") != "pending" or card.get("input_digest") != member["input_digest"]:
        reply = _RESULT["closed"] + str(number)
        outcome = "closed"
    elif said == "deny":
        receipt = {"via": "whatsapp", "message": str(event["id"]), "card_message": str(note_id)}
        try:
            decide(card.get("approvalKind") or "ask", member["id"], member["input_digest"], "deny", receipt)
            reply, outcome = _RESULT["deny"] + str(number), "deny"
        except ValueError:
            reply, outcome = _RESULT["closed"] + str(number), "closed"
    else:
        with _db(store) as db:  # one own note per request: asking twice never floods the chat
            sent = db.execute("SELECT 1 FROM outbox WHERE trigger LIKE ? AND ref IS NULL",
                              ("approval:%s:%s:%%" % (member["id"], member["input_digest"]),)).fetchone()
        if sent:
            return "own note already sent"
        text = card_text(card)
        whatsapp_link.queue(store, chat, text, trigger=_trigger(member["id"], member["input_digest"], text))
        return "own note"
    whatsapp_link.queue(store, chat, reply, ref=str(event["id"]), ref_from_me=True,
                        trigger=_trigger(member["id"], member["input_digest"], reply))
    return outcome


def apply_decisions(cards: list, decide: Callable, *, base: Optional[Path] = None, now: Optional[float] = None) -> list:
    """Evaluate every new decision message once; apply the accepted ones through decide(kind, id, digest, decision,
    receipt) and post the outcome back. Returns [(message id, outcome)]."""
    now = time.time() if now is None else now
    chat, founders, store = whatsapp_link.channel(base), set(map(_bare, whatsapp_link.founder_jids(base))), _store(base)
    if not chat or not store.exists():
        return []
    _db(store).close()
    listed = {str(c.get("id")): c for c in cards}
    done = []
    for event in _candidates(store, now, chat):
        found = verdict(event, chat=chat, founders=founders, store=store, now=now)
        with _db(store) as db:  # claim the message id first: a replay or a second tick never applies it again
            try:
                db.execute("INSERT INTO decisions (id, card, outcome, at) VALUES (?, ?, 'evaluating', ?)",
                           (event["id"], found[1] if found[0] else "", int(now)))
            except sqlite3.IntegrityError:
                continue
        if found[0] is None:
            outcome = "refused: " + found[1]
            if found[1] == "a group note takes a number":
                whatsapp_link.queue(store, chat, _GROUP_HOW, ref=str(event["id"]) if event["emoji"] is None
                                    else str(event["target"]), ref_from_me=True, trigger="approvalhelp:" + str(event["id"]))
        elif isinstance(found[0], tuple):
            outcome = _group_pick(found, listed, decide, store, chat, event)
        else:
            decision, card_id, digest, note_id = found
            card = listed.get(card_id) or {}
            kind, title = card.get("approvalKind") or card.get("kind"), card.get("title") or ""
            receipt = {"via": "whatsapp", "message": str(event["id"]), "card_message": str(note_id)}
            said = "closed"  # decided in the app first, expired, withdrawn or no longer listed: nothing runs again
            if (kind in KINDS or kind == "group") and card.get("status") == "pending":
                try:
                    answer = decide(kind, card_id, digest, decision, receipt)
                    mine = kind not in ("ask", "canvas") or (answer.get("receipt") or {}).get("message") == receipt["message"]
                    said = "closed" if not mine else "failed" if answer.get("status") == "failed" else decision
                except ValueError as refused:  # the owner's own refusal: closed, changed, or the approved run failed
                    said = "failed" if "fail" in str(refused).lower() else "closed"
                    _log.info("WhatsApp decision on a card: %s", str(refused)[:200])
            outcome = said
            result = _RESULT[said] + _field(title or "the request")
            whatsapp_link.queue(store, chat, result, ref=str(event["id"]) if event["emoji"] is None else str(note_id),
                                ref_from_me=True, trigger=_trigger(card_id, digest, result))
        with _db(store) as db:
            db.execute("UPDATE decisions SET outcome = ? WHERE id = ?", (outcome, event["id"]))
        done.append((event["id"], outcome))
    return done


def tick(cards_fn: Callable[[], list], decide: Callable, needs_founder: Callable[[str], bool], *,
         base: Optional[Path] = None, skip: frozenset = frozenset()) -> dict:
    """One pass: decisions first (so a decided card is not posted again), then new cards."""
    if whatsapp_link.status(base).get("state") != "linked" or not whatsapp_link.channel(base):
        return {"decided": [], "posted": []}
    cards = cards_fn()
    decided = apply_decisions(cards, decide, base=base)
    return {"decided": decided, "posted": post_cards(cards_fn() if decided else cards, needs_founder, base=base, skip=skip)}


def watch_in_background(cards_fn: Callable[[], list], decide: Callable, needs_founder: Callable[[str], bool]) -> None:
    """The trigger he set (a linked WhatsApp with a channel chat): a thread that reads the bridge's store every
    `tick` seconds; no process, no shell. Cards already pending at start are not posted (no flood after an update)."""
    def work():
        skip = None
        while True:
            try:
                if whatsapp_link.channel() and whatsapp_link.status().get("state") == "linked":
                    if skip is None:
                        skip = frozenset(str(c.get("id")) for c in cards_fn() if c.get("status") == "pending")
                    tick(cards_fn, decide, needs_founder, skip=skip)
            except Exception as failed:  # noqa: BLE001 - the app keeps the cards; the next pass tries again
                _log.warning("WhatsApp approvals pass skipped: %s", str(failed)[:200])
            time.sleep(_P["tick"])
    threading.Thread(target=work, name="whatsapp-approvals", daemon=True).start()
