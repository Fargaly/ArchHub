"""Approve cards in the founder's WhatsApp channel chat (founder 2026-12-06: "I must be able to approve from WhatsApp").

No second approval store. The cards stay with their owners (hook_decision's ask file, social, watcher) and are
decided through the one decision (hook_decision.decide), so the app and WhatsApp share one first-wins claim.
This module only carries them over the linked device that already exists (whatsapp_link + bridges/whatsapp):

- a pending card that is truly his decision (hook_decision.needs_founder: never routine agent work) is posted
  once to his channel as a short "🤖" note: what, who asks, the effect in plain words;
- his ✅/❌ reaction on that note, or a reply quoting it that says only "أيوة"/"لأ", decides it. Accepted only
  from his own JIDs on his phone (from_me=0 as WhatsApp reports the sender, never message text; the linked
  account's own from_me=1 never decides), signed by the bridge this app spawned, in his channel, newer than the note,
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
import hmac
import json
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
    # Descriptions are prose, never a second disclosure surface for executable/held bytes.
    if not isinstance(value, str) or re.search(
            r"gAAAAA|```|[{}]|^\s*\[|[A-Za-z0-9_+/=-]{80,}|"
            r"\busing\s+[\w.]+\s*;|\b(?:result|var\s+\w+)\s*=|"
            r"\bimport\s+[\w.]+|\bfrom\s+[\w.]+\s+import\b|\bdef\s+\w+\s*\(|"
            r"\b(?:Doc|UIDoc|UIApp)\.|\b(?:print|console\.log)\s*\(|"
            r"^\s*(?:curl|echo|powershell|pwsh|python|node)\s", value):
        return "مش متاح"
    text = " ".join(str(redact(value)).split()) or "مش متاح"
    return text if len(text) <= _P["field_limit"] else text[:_P["field_limit"] - 1] + "…"


def card_text(card: dict) -> str:
    """Home/Workshop's recorded context, as short questions and answers; no payload execution or decryption."""
    payload = card.get("payload") if isinstance(card.get("payload"), dict) else {}
    what = next((value for value in (payload.get("what"), card.get("what"), payload.get("summary"),
                                    card.get("summary"), card.get("description"), card.get("title"))
                 if _field(value) != "مش متاح"), None)
    asker = card.get("asker") if isinstance(card.get("asker"), dict) else {}
    task = card.get("taskTitle") or asker.get("session") or card.get("session")
    who = _field(card.get("who")) + (" لـ " + _field(task) if task else "")
    # Same field precedence as studio/api.js approvalContext; no inferred project, effect or plan.
    effect = payload.get("effect") or payload.get("changeSummary") or payload.get("target") or payload.get("model_name") or card.get("where")
    steps = payload.get("steps") or card.get("steps") or []
    steps = [step if isinstance(step, str) else next((step.get(key) for key in ("title", "what", "name") if step.get(key)), None)
             if isinstance(step, dict) else None for step in steps] if isinstance(steps, list) else []
    lines = ["🤖 موافقة مطلوبة" + (": " + _field(card["title"]) if card.get("title") else ""),
             "المشروع: " + _field(card.get("project") or payload.get("project")),
             "مين طالب: " + who, "هيعمل إيه: " + _field(what),
             "التأثير: " + _field(effect) + (" · " + _field(payload["undo"]) if payload.get("undo") else ""),
             "ليه: " + _field(payload.get("why") or card.get("why") or card.get("taskTitle")),
             "الخطوات: " + (_field(" ".join("%d. %s" % (i, _field(step)) for i, step in enumerate(steps, 1))) if steps else "مش متاح")]
    if payload.get("to"):
        lines.append("هيوصل لمين: " + _field(payload["to"]))
    detail = card.get("text") or payload.get("text")
    if detail and not (payload.get("code") or payload.get("run")):
        shown = _field(detail)
        hidden = shown == "مش متاح" or payload.get("held") or payload.get("encrypted") or card.get("held") or card.get("encrypted")
        if hidden:
            size = len(detail.encode("utf-8")) if isinstance(detail, str) else len(json.dumps(detail, default=str).encode("utf-8"))
            kind = "نص مشفّر" if isinstance(detail, str) and "gAAAAA" in detail else _field(
                payload.get("content_type") or ("JSON" if isinstance(detail, (dict, list)) else "نص"))
            lines.append("النص: المحتوى مخفي (%s، %d بايت محفوظ)" % (kind, size))
        else:
            lines.append("النص: " + shown)
    return "\n".join(lines + ["✅ أو ❌ على الرسالة دي، أو رد عليها بـ أيوة / لأ"])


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
    lines = ["🤖 %d طلبات من %s: %s %s" % (sum(m.get("status") == "pending" for m in group["members"]), _field(who), verb, place)]
    for number, member in enumerate(group["members"], 1):
        if member.get("status") != "pending":
            continue
        made = member.get("at")
        summary = (member.get("payload") or {}).get("what") or member.get("what") or member.get("summary") or member.get("title") or verb
        lines.append("%d. %s%s" % (number, _field(summary), time.strftime(" (%H:%M)", time.localtime(made)) if made else ""))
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
    for column in ("kind TEXT", "ref TEXT", "ref_from_me INTEGER", "trigger TEXT", "sig TEXT"):
        if column.split()[0] not in {row[1] for row in db.execute("PRAGMA table_info(outbox)")}:
            db.execute("ALTER TABLE outbox ADD COLUMN " + column)
    db.execute(_DECISIONS)
    db.execute("CREATE TABLE IF NOT EXISTS reactions (id TEXT PRIMARY KEY, chat TEXT, target TEXT, sender TEXT,"
               " from_me INTEGER, emoji TEXT, ts INTEGER)")
    return db


def _notes(folder: Path) -> dict:
    """B13: the app's own sealed record in the main link folder: every approval note it queued (outbox seq -> its
    trigger) and every decision message it consumed (id -> outcome, or 'evaluating' while it is applied). A note or a
    consumption the app did not record is not one, whatever the outbox or decisions rows say."""
    held = whatsapp_link._seal_read(folder, "notes")
    held = held if isinstance(held, dict) else {}
    return {"queued": dict(held.get("queued") or {}), "used": dict(held.get("used") or {}),
            "bound": dict(held.get("bound") or {})}


def _bind_notes(folder: Path, store: Path) -> dict:
    """Every note the app queued that its bridge signed as sent (under this run's key) is bound in the sealed record
    (message id -> seq), so the binding outlives the key: after a restart the note is checked against the record."""
    held = _notes(folder)
    waiting = {int(seq): trigger for seq, trigger in held["queued"].items() if seq not in held["bound"].values()}
    if not waiting:
        return held
    with _db(store) as db:
        rows = db.execute("SELECT seq, chat, text, trigger, message_id, sig FROM outbox WHERE state = 'sent' AND seq IN (%s)"
                          % ",".join("?" * len(waiting)), list(waiting)).fetchall()
    fresh = {m: str(seq) for seq, chat, text, trigger, m, sig in rows
             if m and waiting[seq] == trigger and verify_bridge_event(_sent_event(seq, chat, text, m, sig))}
    if fresh:
        held["bound"].update(fresh)
        whatsapp_link._seal_write(folder, "notes", held)
    return held


def _queue_note(store: Path, chat: str, text: str, trigger: str) -> int:
    """Queue one approval note and record it as the app's own (sealed), so only this row can carry that card."""
    seq = whatsapp_link.queue(store, chat, text, trigger=trigger)
    held = _notes(store.parent)
    held["queued"][str(seq)] = trigger
    whatsapp_link._seal_write(store.parent, "notes", held)
    return seq


def _sent_event(seq, chat: str, text: str, message_id: str, sig) -> dict:
    """The bytes the bridge signed when WhatsApp took outbox row seq (authorize.sentSig)."""
    return {"id": "sent:%s" % seq, "chat": chat, "sender": "", "from_me": True, "ts": 0, "text": _sha(text),
            "target": message_id, "emoji": None, "sig": sig}


def _consume(folder: Path, message_id: str, outcome: str) -> None:
    held = _notes(folder)
    held["used"][str(message_id)] = outcome
    whatsapp_link._seal_write(folder, "notes", held)


_CLAIM = "evaluating:"  # a sealed claim names its card: "evaluating:<card id>"


def _reconcile(folder: Path, store: Path, listed: dict) -> None:
    """A decision a stopped run left half-claimed, in either store: the sealed claim is written first, then the
    decisions row. A claim whose card is still pending was never taken by its owner, so the message is a candidate
    again (both claims removed); otherwise it is consumed as closed."""
    held = _notes(folder)
    with _db(store) as db:
        open_rows = dict(db.execute("SELECT id, card FROM decisions WHERE outcome = 'evaluating'").fetchall())
        claims = {m: o[len(_CLAIM):] for m, o in held["used"].items() if o.startswith(_CLAIM)}
        # the earlier format ("evaluating", no card): its card is the decisions row's, when there is one
        claims.update({m: open_rows.get(m, "") for m, o in held["used"].items() if o == "evaluating"})
        claims.update({m: card for m, card in open_rows.items() if m not in held["used"]})
        if not claims:
            return
        for message_id, card in claims.items():
            if (listed.get(card) or {}).get("status") == "pending":
                db.execute("DELETE FROM decisions WHERE id = ? AND outcome = 'evaluating'", (message_id,))
                held["used"].pop(message_id, None)
            else:
                held["used"][message_id] = "closed"
    whatsapp_link._seal_write(folder, "notes", held)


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
        _queue_note(store, chat, text, _trigger(group["id"], group["input_digest"], text))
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
        _queue_note(store, chat, text, _trigger(identity, digest, text))
        queued.append(identity)
    return queued


def _bare(jid: str) -> str:
    """A JID without its device suffix (as the bridge's bare()), so his phone and his linked PC are one identity."""
    return re.sub(r":\d+(?=@)", "", str(jid or ""))


def _bridge_acted(db: sqlite3.Connection, chat: str, event: dict) -> bool:
    """An outbox row in any state (queued, sending, sent, even failed: a send that threw may have landed) by which the
    bridge itself reacts on, or sends this text quoting, the message this event targets."""
    if event.get("emoji") is not None:
        return bool(db.execute("SELECT 1 FROM outbox WHERE chat = ? AND ref = ? AND kind = 'react'",
                               (chat, event["target"])).fetchone())
    said = _plain(str(event.get("text") or "").replace("🤖", ""))
    return any(_plain(str(text or "").replace("🤖", "")) == said for text, in db.execute(
        "SELECT text FROM outbox WHERE chat = ? AND ref = ? AND COALESCE(kind, 'text') = 'text'", (chat, event["target"])))


def verdict(event: dict, *, chat: str, founders: set, store: Path, now: float):
    """(decision, card id, digest, card message id) for one candidate decision, or (None, reason)."""
    decision = emoji_decision(event["emoji"]) if event.get("emoji") is not None else word_decision(event.get("text"))
    pick = _numbered(event.get("text")) if event.get("emoji") is None else None
    if decision is None and pick is None:
        return None, "not a yes or no"
    if not chat or event["chat"] != chat:
        return None, "not his channel"
    # His phone only: the bridge is a further linked number, so his reactions and quotes arrive from_me=0 from his own
    # ids. from_me=1 is the linked account itself acting, which is what an agent sending through the bridge produces.
    if event["from_me"] or _bare(event["sender"]) not in founders:
        return None, "not the founder"
    if event.get("text") is not None and str(event["text"]).lstrip().startswith("🤖"):
        return None, "sent by ArchHub"  # every text the bridge sends carries the robot (authorize.mjs agentText)
    with sqlite3.connect(f"file:{store}?mode=ro", uri=True, timeout=_P["store_timeout"]) as db:
        # an id this bridge used (a sent message or a read receipt's anchor) never decides (Codex 6b3fa1d1f22e)
        if db.execute("SELECT 1 FROM outbox WHERE message_id = ?", (event["id"],)).fetchone():
            return None, "sent by ArchHub"
        # An agent's react or quoting text on this note (whatsapp.react / whatsapp.send) comes back from WhatsApp as
        # from_me, possibly before the bridge records its message id: the bridge's own outbox row on that note says so.
        if event["from_me"] and _bridge_acted(db, chat, event):
            return None, "sent by ArchHub"
        note = db.execute("SELECT chat, text, trigger, created, ref, seq, sig FROM outbox WHERE message_id = ?"
                          " AND state = 'sent'", (event["target"],)).fetchone()
    parsed = _parse(note[2]) if note else None
    if not parsed or note[0] != chat or note[4] is not None or _sha(note[1]) != parsed[2]:
        return None, "not an approval card"
    # B13: the row must be a note the app queued (sealed record) and bound to this message id: by the record (a note
    # a bridge signed as sent, under any run's key) or by the bridge's signature under this run's key
    held = _notes(store.parent)
    if (held["queued"].get(str(note[5])) != note[2]
            or (held["bound"].get(str(event["target"])) != str(note[5])
                and not verify_bridge_event(_sent_event(note[5], note[0], note[1], event["target"], note[6])))):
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


def bridge_event_material(event: dict) -> bytes:
    """The bytes the bridge signs for one decision row (B13 writes the same in the bridge)."""
    return json.dumps([event.get(k) for k in ("id", "chat", "sender", "from_me", "ts", "text", "target", "emoji")],
                      ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")


def _bridge_vault():
    """D-085 rev 2: the per-spawn bridge secret, held in this closure only. The server sets it once when it spawns
    the bridge (B13: handed to the bridge over its stdin, never env, argv or disk)."""
    held = []

    def give(key: bytes) -> None:
        if not held and type(key) is bytes and len(key) >= 32:
            held.append(key)

    def verify(event: dict) -> bool:
        """True only for a row the spawned bridge signed (its "sig" column) with this run's secret. FAILS CLOSED:
        with no secret set, or no signature, or a wrong one, the row decides nothing (finding 3, Codex 3399e455).
        The from_me=0-from-his-number rule stays in verdict()."""
        if not held or type(event) is not dict or type(event.get("sig")) is not str:
            return False
        expected = hmac.new(held[0], bridge_event_material(event), hashlib.sha256).hexdigest()
        return hmac.compare_digest(event["sig"], expected)
    return give, verify


set_bridge_key, verify_bridge_event = _bridge_vault()


def _candidates(store: Path, now: float, chat: str) -> list:
    """New reactions and quoting messages in his channel only (other chats are never read here)."""
    since = int(now - 2 * _P["decision_window"])
    with sqlite3.connect(f"file:{store}?mode=ro", uri=True, timeout=_P["store_timeout"]) as db:
        have = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        columns = {name: {row[1] for row in db.execute("PRAGMA table_info(%s)" % name)}
                   for name in ("messages", "reactions") if name in have}
        quoted = "quoted" in columns.get("messages", set())
        # sig: the spawned bridge's signature of the row (D-085 rev 2); a row without one decides nothing
        signed = {name: ("sig" if "sig" in cols else "NULL") for name, cols in columns.items()}
        rows = []
        if quoted:
            rows += [{"id": i, "chat": c, "sender": s, "from_me": bool(f), "ts": t, "text": x, "target": q, "emoji": None,
                      "sig": g}
                     for i, c, s, f, t, x, q, g in db.execute(
                         "SELECT id, chat, sender, from_me, ts, text, quoted, %s FROM messages WHERE quoted IS NOT NULL"
                         " AND chat = ? AND ts >= ? AND id NOT IN (SELECT id FROM decisions)" % signed["messages"],
                         (chat, since))]
        rows += [{"id": i, "chat": c, "sender": s, "from_me": bool(f), "ts": t, "text": None, "target": q, "emoji": e,
                  "sig": g}
                 for i, c, s, f, t, q, e, g in db.execute(
                     "SELECT id, chat, sender, from_me, ts, target, emoji, %s FROM reactions WHERE chat = ? AND ts >= ?"
                     " AND id NOT IN (SELECT id FROM decisions)" % signed.get("reactions", "NULL"), (chat, since))]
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
        _queue_note(store, chat, text, _trigger(member["id"], member["input_digest"], text))
        return "own note"
    whatsapp_link.queue(store, chat, reply, ref=str(event["id"]), ref_from_me=True,
                        trigger=_trigger(member["id"], member["input_digest"], reply))
    return outcome


_PASS = threading.Lock()  # one WhatsApp decision pass at a time: the sealed record is read, changed and written whole


def apply_decisions(cards: list, decide: Callable, *, base: Optional[Path] = None, now: Optional[float] = None) -> list:
    """Evaluate every new decision message once; apply the accepted ones through decide(kind, id, digest, decision,
    receipt) and post the outcome back. Returns [(message id, outcome)]."""
    with _PASS:
        return _apply_decisions(cards, decide, base=base, now=now)


def _apply_decisions(cards: list, decide: Callable, *, base: Optional[Path] = None, now: Optional[float] = None) -> list:
    now = time.time() if now is None else now
    chat, founders, store = whatsapp_link.channel(base), set(map(_bare, whatsapp_link.founder_jids(base))), _store(base)
    if not chat or not store.exists():
        return []
    if not founders:
        return []  # paused (no confirmed founder): nothing is read, so nothing he sends meanwhile is used up
    _db(store).close()
    listed = {str(c.get("id")): c for c in cards}
    _reconcile(store.parent, store, listed)   # claims a stopped run left open: back to candidates, or closed
    _bind_notes(store.parent, store)          # notes signed as sent under this run's key: bound in the sealed record
    done = []
    for event in _candidates(store, now, chat):
        if not verify_bridge_event(event):   # D-085 rev 2: a row the spawned bridge did not sign decides nothing
            continue
        if str(event["id"]) in _notes(store.parent)["used"]:
            continue  # consumed (sealed): a deleted decisions row never makes it decide again
        with _db(store) as db:
            if db.execute("SELECT 1 FROM decisions WHERE id = ?", (event["id"],)).fetchone():
                continue
        found = verdict(event, chat=chat, founders=founders, store=store, now=now)
        # claim the message id first, sealed then in the decisions table: a replay or a second tick never applies it
        # again, and a stop between the two writes is reconciled from either (_reconcile)
        _consume(store.parent, event["id"], _CLAIM + (found[1] if found[0] else ""))
        with _db(store) as db:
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
            quote = str(event["id"]) if event["emoji"] is None else str(note_id)
            if said == "closed":  # "already decided" answers of one minute go out as one reply (_flush_closed)
                _CLOSED.setdefault(str(store), {"since": now, "items": []})["items"].append((card_id, digest, title, quote))
            else:
                result = _RESULT[said] + _field(title or "the request")
                whatsapp_link.queue(store, chat, result, ref=quote, ref_from_me=True, trigger=_trigger(card_id, digest, result))
        with _db(store) as db:
            db.execute("UPDATE decisions SET outcome = ? WHERE id = ?", (outcome, event["id"]))
        _consume(store.parent, event["id"], outcome)
        done.append((event["id"], outcome))
    _flush_closed(store, chat, now)
    return done


# "Already decided" answers waiting for their minute to end: str(store) -> {"since", "items": [(card, digest, title,
# quoted message)]}. In memory: a stop loses only this notice; the decisions themselves are already recorded.
_CLOSED: dict = {}


def _flush_closed(store: Path, chat: str, now: float) -> None:
    """Once a minute (20 ticks) has passed since the first "already decided" answer: one reply. A single one keeps
    its own line, quoting what he reacted to; several say how many (his 9 reactions on old cards, 16:55)."""
    held = _CLOSED.get(str(store))
    if not held or now - held["since"] < 20 * _P["tick"]:
        return
    del _CLOSED[str(store)]
    card_id, digest, title, quote = held["items"][-1]
    count = len(held["items"])
    text = (_RESULT["closed"] + _field(title or "the request") if count == 1
            else "🤖 %d طلبات، كل واحد منهم اتقرر قبل كده" % count)
    whatsapp_link.queue(store, chat, text, ref=quote, ref_from_me=True, trigger=_trigger(card_id, digest, text))


def tick(cards_fn: Callable[[], list], decide: Callable, needs_founder: Callable[[str], bool], *,
         base: Optional[Path] = None, skip: frozenset = frozenset()) -> dict:
    """One pass: decisions first (so a decided card is not posted again), then new cards."""
    if whatsapp_link.status(base).get("state") != "linked" or not whatsapp_link.channel(base):
        return {"decided": [], "posted": []}
    whatsapp_link.settle_legacy_cards(base)  # an older-format card the bridge failed: its card and asker are told
    cards = cards_fn()
    decided = apply_decisions(cards, decide, base=base)
    return {"decided": decided, "posted": post_cards(cards_fn() if decided else cards, needs_founder, base=base, skip=skip)}


def watch_in_background(cards_fn: Callable[[], list], decide: Callable, needs_founder: Callable[[str], bool],
                        stop: threading.Event) -> threading.Thread:
    """The trigger he set (a linked WhatsApp with a channel chat): a thread that reads the bridge's store every
    `tick` seconds until `stop` is set (the app closing); no process, no shell. Cards already pending at start are
    not posted (no flood after an update)."""
    def work():
        skip = None
        while not stop.is_set():
            try:
                if whatsapp_link.channel() and whatsapp_link.status().get("state") == "linked":
                    if skip is None:
                        skip = frozenset(str(c.get("id")) for c in cards_fn() if c.get("status") == "pending")
                    tick(cards_fn, decide, needs_founder, skip=skip)
            except Exception as failed:  # noqa: BLE001 - the app keeps the cards; the next pass tries again
                _log.warning("WhatsApp approvals pass skipped: %s", str(failed)[:200])
            stop.wait(_P["tick"])
    thread = threading.Thread(target=work, name="whatsapp-approvals", daemon=True)
    thread.start()
    return thread
