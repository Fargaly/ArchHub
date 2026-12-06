"""Founder requests: his exact words, kept once, with a stable id (brief standard rules 33 and 36).

Owner: the Workshop file (workshop/messages.sqlite3), table founder_requests, beside the messages his words came in.
Every channel lands here: his own Workshop messages, an agent's chat relay (send/task_create founder=...), his
WhatsApp founder channel and its transcribed voice notes. Each new record is fed to the one workbook writer (R&D) as a
Workshop message to "research"; with no research agent live it waits in the Workshop queue for one. Nothing here
writes the workbook.

The guard: work that comes from a founder request (cites a REQ id, or relays his words) must carry his words verbatim,
a "Principle:" line, and examples only under "Test cases:". Routine agent work never meets the guard (F4).
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from hashlib import sha256

SCHEMA = ("CREATE TABLE IF NOT EXISTS founder_requests(id TEXT PRIMARY KEY, words TEXT NOT NULL, source TEXT NOT NULL, "
          "at TEXT NOT NULL, message_id TEXT NOT NULL DEFAULT '', recorded_by TEXT NOT NULL DEFAULT '', "
          "ledger TEXT NOT NULL DEFAULT 'queued')")
VERDICTS = ("CREATE TABLE IF NOT EXISTS founder_request_verdicts(request_id TEXT NOT NULL, release TEXT NOT NULL, "
            "covers TEXT NOT NULL, reviewer TEXT NOT NULL, evidence TEXT NOT NULL, at TEXT NOT NULL, "
            "PRIMARY KEY(request_id, release))")
SOURCES = ("workshop", "chat", "whatsapp", "voice")
REQUEST_ID = re.compile(r"\bREQ-[0-9a-f]{10}\b")
_PRINCIPLE = re.compile(r"^[ \t>*-]*Principle:[ \t]*\S", re.I | re.M)
_TEST_CASES = re.compile(r"^[ \t>*-]*Test cases:", re.I | re.M)
_EXAMPLE = re.compile(r"\b(?:e\.g\.|for example|for instance|examples?:)", re.I)
WRITER = "research"   # the one workbook writer's Workshop role (R&D)


def _flat(text):
    return " ".join(str(text or "").split())


def _ensure(history):
    history._db.execute(SCHEMA)
    history._db.execute(VERDICTS)


def _row(cursor_row):
    return dict(zip(("id", "words", "source", "at", "message_id", "recorded_by", "ledger"), cursor_row)) if cursor_row else None


def _read(history, sql, args):
    try:
        return history._db.execute(sql, args).fetchone()
    except sqlite3.OperationalError as error:   # an older file has no table yet: nothing recorded (read-only safe)
        if "no such table" in str(error):
            return None
        raise


def get(history, request_id):
    return _row(_read(history, "SELECT id,words,source,at,message_id,recorded_by,ledger FROM founder_requests "
                               "WHERE id=?", (request_id,)))


def record(history, words, source, *, at=None, message_id="", by=""):
    """Keep his words exactly as given. The id is stable: the same source message (or the same words from the same
    source) is the same request, so a retried relay never mints a second one."""
    if type(words) is not str or not words.strip() or len(words.encode("utf-8")) > 20000 or "\0" in words:
        raise ValueError("Give the founder's exact words (1 to 20000 bytes).")
    if source not in SOURCES:
        raise ValueError("Request source must be one of " + ", ".join(SOURCES) + ".")
    key = [source, str(message_id)] if message_id else [source, _flat(words)]
    rid = "REQ-" + sha256(json.dumps(key, ensure_ascii=False).encode("utf-8")).hexdigest()[:10]
    with history._transaction(write=True):
        _ensure(history)
        known = get(history, rid)
        if known:
            return {**known, "new": False}
        history._db.execute("INSERT INTO founder_requests(id,words,source,at,message_id,recorded_by) VALUES(?,?,?,?,?,?)",
                            (rid, words, source, at or datetime.now(timezone.utc).isoformat(), str(message_id or ""),
                             str(by or "")[:256]))
        _feed_ledger(history, get(history, rid))
        return {**get(history, rid), "new": True}


def capture(history, founder, *, by=""):
    """An agent relaying his words: founder = {"words", "source"[, "at"]}."""
    if type(founder) is not dict or not {"words", "source"} <= set(founder) or set(founder) - {"words", "source", "at"}:
        raise ValueError("founder must be {words, source[, at]} with his exact words.")
    return record(history, founder["words"], founder["source"], at=founder.get("at") or None, by=by)


def _feed_ledger(history, row):
    """The workbook has one writer; rows reach it as a Workshop message to research, queued there while none is live."""
    from .workshop_mailbox import _send
    text = ("Ledger row, founder request " + row["id"] + " (" + row["source"] + ", " + row["at"] + "). "
            "His words, verbatim:\n" + row["words"])
    try:
        sent = _send(history, {"to": WRITER, "text": text, "idempotency_key": "ledger-row:" + row["id"]},
                     {"sender_key": "workshop:requests", "sender_label": "Workshop requests",
                      "sender": "Workshop requests"})
    except ValueError:
        return   # the record stands in the owner; the row stays queued here
    state = "sent:" + sent["message_id"] if sent.get("matched") else "queued:" + sent["message_id"]
    history._db.execute("UPDATE founder_requests SET ledger=? WHERE id=?", (state, row["id"]))


def capture_whatsapp(found, channel_chat, founder_ids, *, history=None):
    """His own messages in his WhatsApp founder channel become requests ("[voice] ..." = a transcribed voice note)."""
    from .workshop_mailbox import application_history
    mine = [m for m in found if m.get("chat_id") == channel_chat and channel_chat
            and (m.get("from_me") or str(m.get("sender") or "") in founder_ids)]
    picked = []
    for m in mine:
        text = str(m.get("text") or "")
        voice = text.startswith("[voice] ")
        words = text[len("[voice] "):] if voice else text
        if words.strip() and not re.fullmatch(r"\[(?:voice note|image|video|sticker|document)\]", words.strip()):
            picked.append((words, "voice" if voice else "whatsapp", m))
    if not picked:
        return []
    def keep(selected):
        return [record(selected, words, source, message_id=m.get("message_id") or "",
                       at=datetime.fromtimestamp(int(m["ts"]), timezone.utc).isoformat() if m.get("ts") else None,
                       by="whatsapp founder channel")["id"] for words, source, m in picked]
    if history is not None:
        return keep(history)
    with application_history() as selected:
        return keep(selected)


def brief_problem(history, text, *, relayed=False, request_ids=()):
    """None when the brief passes. A brief is founder work only when it cites a request id or relays his words;
    everything else is routine and passes untouched (F4: governance never blocks routine work)."""
    cited = list(dict.fromkeys([*REQUEST_ID.findall(text or ""), *[r for r in request_ids if r]]))
    if not cited and not relayed:
        return None
    if not cited:
        return ("Refused: founder work needs his request id. Fix: pass founder={words, source} so his words are "
                "recorded, or cite the REQ-... id of his recorded request.")
    rest = _flat(text)
    for rid in cited:
        row = get(history, rid)
        if not row:
            return ("Refused: " + rid + " is not a recorded founder request. Fix: record his words first "
                    "(founder={words, source}) and cite the id that returns.")
        if _flat(row["words"]) not in rest:
            return ("Refused: the brief for " + rid + " does not quote his words verbatim. Fix: paste his exact words "
                    "(as recorded) into the brief; never a summary.")
        rest = rest.replace(_flat(row["words"]), " ")   # his own words may say "for example"; only ours are checked
    principle = _PRINCIPLE.search(text)
    if not principle:
        return ("Refused: no \"Principle:\" line. Fix: state his principle on a line starting \"Principle:\" before "
                "any example, then list examples under \"Test cases:\".")
    cases = _TEST_CASES.search(text)
    if cases and cases.start() < principle.start():
        return "Refused: \"Test cases:\" comes before \"Principle:\". Fix: principle first, examples after it."
    head = text[:cases.start()] if cases else text
    for row in (get(history, rid) for rid in cited):
        head = head.replace(row["words"], " ")
    if _EXAMPLE.search(head):
        return ("Refused: an example sits outside \"Test cases:\". Fix: move every example under a \"Test cases:\" "
                "line; his examples are test cases, never the scope.")
    return None


def acceptance_from(text, request_id):
    """Acceptance written against the principle; each example is one test case."""
    principle = text[_PRINCIPLE.search(text).start():].split("\n", 1)[0].split(":", 1)[1].strip()  # brief passed
    cases_at = _TEST_CASES.search(text)
    cases = []
    if cases_at:
        for line in text[cases_at.end():].split("\n"):
            item = re.sub(r"^[ \t]*(?:[-*]|\d+[.)])[ \t]*", "", line).strip()
            if item:
                cases.append("Test case: " + item[:480])
    criterion = ("Principle holds everywhere it applies, not only in the test cases: " + principle)[:500]
    return {"criteria": list(dict.fromkeys([criterion, *cases])), "reviewer": "", "results": {}, "history": [],
            "request": request_id, "principle": criterion}


def record_verdict(history, request_id, release, covers, reviewer, evidence):
    """The release gate's recorded reviewer verdict for one request in one release."""
    if covers not in ("principle", "example_only"):
        raise ValueError("covers must be principle or example_only.")
    if not get(history, request_id):
        raise ValueError(request_id + " is not a recorded founder request.")
    for value, label in ((release, "release"), (reviewer, "reviewer"), (evidence, "evidence")):
        if type(value) is not str or not value.strip() or len(value) > 2000:
            raise ValueError("Give the " + label + ".")
    with history._transaction(write=True):
        _ensure(history)
        history._db.execute("INSERT OR REPLACE INTO founder_request_verdicts VALUES(?,?,?,?,?,?)",
                            (request_id, release, covers, reviewer, evidence, datetime.now(timezone.utc).isoformat()))


def verdict(history, request_id, release):
    row = _read(history, "SELECT covers,reviewer,evidence,at FROM founder_request_verdicts WHERE request_id=? "
                         "AND release=?", (request_id, release))
    return dict(zip(("covers", "reviewer", "evidence", "at"), row)) if row else None
