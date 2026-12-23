"""D-080: ArchHub's own WhatsApp responder. One reply per event under concurrency, failover to the next agent,
other people's text never reaches a file-reading agent, no replay after a restart."""
from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

import pytest

from nodelang import telegram_link, whatsapp_link
from nodelang import whatsapp_responder as wr

GROUP = "100@g.us"
OTHER = "200@s.whatsapp.net"
FOUNDER = ["999@s.whatsapp.net"]


@pytest.fixture
def root(tmp_path, monkeypatch):
    home = tmp_path / "whatsapp"
    home.mkdir()
    with sqlite3.connect(home / "link.sqlite3") as db:
        db.execute("CREATE TABLE messages (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE, chat TEXT,"
                   " sender TEXT, name TEXT, from_me INTEGER, ts INTEGER, text TEXT, quoted TEXT)")
        db.execute("CREATE TABLE asks (id TEXT PRIMARY KEY, chat TEXT, target TEXT, ts INTEGER, state TEXT)")
        db.execute(whatsapp_link._OUTBOX)
    whatsapp_link.set_channel(GROUP, tmp_path)
    monkeypatch.setattr(whatsapp_link, "_links", lambda base=None: {"whatsapp-link/session.json": tmp_path})
    monkeypatch.setattr(whatsapp_link, "numbers", lambda base=None: [("main", tmp_path)])
    monkeypatch.setattr(whatsapp_link, "status", lambda base=None: {"state": "linked", "me_ids": FOUNDER})
    monkeypatch.setattr(whatsapp_link, "tell_founder", lambda text, root=None: {"ok": True})
    monkeypatch.setattr(telegram_link, "numbers", lambda base=None: [])
    monkeypatch.setattr(wr, "_P", {**wr._P, "tick": 0})
    stop = threading.Event()

    def bridge():  # the bridge takes approved rows and WhatsApp accepts them
        while not stop.is_set():
            with sqlite3.connect(home / "link.sqlite3", timeout=10) as db:
                db.execute("UPDATE outbox SET state = 'sent', message_id = 'out' || seq WHERE state = 'approved'")
            time.sleep(0.05)
    threading.Thread(target=bridge, daemon=True).start()
    yield tmp_path
    stop.set()


def _store(root: Path) -> Path:
    return root / "whatsapp" / "link.sqlite3"


def _say(root, mid, text, *, chat=GROUP, from_me=1, quoted=None):
    with sqlite3.connect(_store(root)) as db:
        db.execute("INSERT INTO messages (id, chat, sender, name, from_me, ts, text, quoted) VALUES (?,?,?,?,?,?,?,?)",
                   (mid, chat, FOUNDER[0] if from_me else OTHER, "x", from_me, int(time.time()), text, quoted))


def _outbox(root):
    with sqlite3.connect(_store(root)) as db:
        return db.execute("SELECT chat, text, ref FROM outbox ORDER BY seq").fetchall()


def _voice_event(root, mid="voice"):
    return {"id": "ask:voice-ask", "kind": "ask", "owner": whatsapp_link, "root": root,
            "chat": OTHER, "message_id": mid, "trigger": "voice-ask", "context": "[voice note]"}


def test_voicefix_unheard_ask_is_transcribed_before_composing(root, monkeypatch):
    _say(root, "voice", "[voice note]", chat=OTHER, from_me=0)
    calls = []
    monkeypatch.setattr(whatsapp_link, "transcribe_voice", lambda mid, root=None: (
        calls.append(mid) or {"ok": True, "text": "synthetic spoken request"}), raising=False)
    monkeypatch.setattr(whatsapp_link, "send", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(whatsapp_link, "close_ask", lambda *a: True)
    prompts = []
    wr.handle(_voice_event(root), _store(root), composer=lambda p, **k: (
        prompts.append(p) or ("synthetic", "synthetic answer")))
    assert calls == ["voice"]
    assert "synthetic spoken request" in prompts[0]


def test_voicefix_failed_hearing_sends_nothing_to_contact_and_one_founder_cause(root, monkeypatch):
    _say(root, "voice", "[voice note]", chat=OTHER, from_me=0)
    notes, sends, composed = [], [], []
    monkeypatch.setattr(whatsapp_link, "transcribe_voice", lambda *a: {
        "ok": False, "cause": "insufficient memory"}, raising=False)
    monkeypatch.setattr(whatsapp_link, "tell_founder", lambda text, root=None: notes.append(text))
    monkeypatch.setattr(whatsapp_link, "send", lambda *a, **k: sends.append(a) or {"ok": True})
    event = _voice_event(root)
    wr.handle(event, _store(root), composer=lambda *a, **k: composed.append(a) or ("x", "send it as text"))
    wr.handle(event, _store(root), composer=lambda *a, **k: ("x", "unused"))
    assert sends == [] and composed == []
    assert len(notes) == 1 and "insufficient memory" in notes[0] and "\n" not in notes[0]


def test_voicefix_missing_chat_waits_for_storage_then_answers(root, monkeypatch):
    sent, backfill = [], []
    monkeypatch.setattr(whatsapp_link, "load_history", lambda chat, root=None: backfill.append(chat))
    monkeypatch.setattr(whatsapp_link, "close_ask", lambda *a: True)

    def send(*a, **k):
        with sqlite3.connect(_store(root)) as db:
            assert db.execute("SELECT 1 FROM messages WHERE id='new' AND chat=?", (OTHER,)).fetchone()
        sent.append(a)
        return {"ok": True}

    monkeypatch.setattr(whatsapp_link, "send", send)
    event = {**_voice_event(root, "new"), "context": "synthetic incoming request"}
    wr.handle(event, _store(root), composer=lambda *a, **k: ("x", "synthetic answer"))
    assert sent == [] and backfill == [OTHER]
    _say(root, "new", "synthetic incoming request", chat=OTHER, from_me=0)
    wr.handle(event, _store(root), composer=lambda *a, **k: ("x", "synthetic answer"))
    assert len(sent) == 1


@pytest.mark.parametrize("words", ["I couldn't listen to the voice note.", "Could you send it as text?"])
def test_voicefix_model_hearing_excuse_never_reaches_contact(root, monkeypatch, words):
    _say(root, "voice", "[voice] synthetic words", chat=OTHER, from_me=0)
    notes, sends = [], []
    monkeypatch.setattr(whatsapp_link, "send", lambda *a, **k: sends.append(a))
    monkeypatch.setattr(whatsapp_link, "tell_founder", lambda text: notes.append(text))
    wr.handle(_voice_event(root), _store(root), composer=lambda *a, **k: ("synthetic", words))
    assert sends == [] and len(notes) == 1


def test_voicefix_quoted_voice_is_heard_and_channel_does_not_use_video_perception(root, monkeypatch):
    _say(root, "voice", "[voice note]")
    _say(root, "question", "synthetic question", quoted="voice")
    monkeypatch.setattr(whatsapp_link, "transcribe_voice", lambda *a: {"ok": True, "text": "synthetic quoted speech"})
    monkeypatch.setattr(wr, "perceive", lambda mid, *a: pytest.fail("voice already heard") if mid == "voice" else "")
    monkeypatch.setattr(whatsapp_link, "send", lambda *a, **k: {"ok": True})
    prompts = []
    event = {**_voice_event(root, "question"), "kind": "channel", "chat": GROUP, "quoted": ("voice", "[voice note]")}
    wr.handle(event, _store(root), composer=lambda p, **k: prompts.append(p) or ("synthetic", "synthetic answer"))
    assert "synthetic quoted speech" in prompts[0]


def test_first_pass_replays_nothing_then_answers_his_channel_message_once(root):
    _say(root, "old", "قديمة")
    seen = {}
    assert wr.tick(seen, composer=lambda p, untrusted: ("a", "رد")) == []
    _say(root, "m1", "ازيك؟")
    done = wr.tick({}, composer=lambda p, untrusted: ("local-cli/opencode", "تمام 😄\nWORKSHOP: "))
    assert [d[0] for d in done] == ["channel:whatsapp_link:main:m1"]
    assert _outbox(root) == [(GROUP, "🤖 تمام 😅", "m1")]
    assert wr.tick({}, composer=lambda p, untrusted: ("a", "تاني")) == []  # restart: cursor and claim survive
    assert len(_outbox(root)) == 1


def test_the_agent_answers_what_his_picture_and_his_video_link_show_not_only_their_words(root, monkeypatch):
    from nodelang import agent_parity_tools as senses
    monkeypatch.setattr(whatsapp_link, "download_media", lambda mid, root=None: {
        "ok": True, "kind": "image", "path": str(root / "door.jpg")} if mid == "pic" else {"ok": False})
    monkeypatch.setattr(senses, "read_image", lambda path, *a, **k: {"text": "a red fire door, no rating label"})
    monkeypatch.setattr(senses, "watch_video", lambda src, *a, **k: {
        "summary": "a talk on 1-bit LLM compression", "transcript": "138 gigabytes"} if "youtu" in src else {})
    wr.tick({}, composer=lambda p, untrusted: ("a", "x"))  # first pass only sets the cursor
    prompts = []
    _say(root, "pic", "")
    _say(root, "link", "شوف ده https://youtu.be/abc")
    wr.tick({}, composer=lambda p, untrusted: (prompts.append(p), ("a", "تمام"))[1])
    assert "a red fire door, no rating label" in prompts[0]
    assert "a talk on 1-bit LLM compression" in prompts[1] and "138 gigabytes" in prompts[1]


def test_a_webm_video_is_read_without_the_mp4_only_option(tmp_path, monkeypatch):
    from nodelang import agent_parity_tools as senses
    calls = []
    monkeypatch.setattr(senses, "_quiet", lambda args, timeout, stdin=None, cwd=None: calls.append((args, stdin.read(4))))
    webm, mp4 = tmp_path / "a.webm", tmp_path / "a.mp4"
    webm.write_bytes(b"\x1a\x45\xdf\xa3rest")
    mp4.write_bytes(b"\x00\x00\x00\x1cftyp")
    senses._ffmpeg("ffmpeg", webm, [], [], 5, tmp_path)
    senses._ffmpeg("ffmpeg", mp4, [], [], 5, tmp_path)
    assert "-enable_drefs" not in calls[0][0] and "-enable_drefs" in calls[1][0]
    assert calls[0][1] == b"\x1a\x45\xdf\xa3"  # ffmpeg gets the file from its first byte


def test_his_second_number_in_his_channel_is_answered_and_a_stranger_is_not(root, monkeypatch):
    """2026-12-15: he wrote all night from his second number (from_me=0, a recorded founder id) and nothing answered,
    because only the bridge account's own messages counted as his."""
    second = "208@lid"
    monkeypatch.setattr(whatsapp_link, "founder_jids", lambda base=None: {FOUNDER[0], second})
    assert wr.tick({}, composer=lambda p, untrusted: ("a", "x")) == []  # first pass sets the cursor
    with sqlite3.connect(_store(root)) as db:
        for mid, who in (("h2", second), ("s1", OTHER)):
            db.execute("INSERT INTO messages (id, chat, sender, name, from_me, ts, text) VALUES (?,?,?,?,0,?,?)",
                       (mid, GROUP, who, "x", int(time.time()), "شوف ده"))
    done = wr.tick({}, composer=lambda p, untrusted: ("a", "تمام"))
    assert [d[0] for d in done] == ["channel:whatsapp_link:main:h2"]
    assert _outbox(root) == [(GROUP, "🤖 تمام", "h2")]


def test_his_message_already_used_as_a_read_anchor_never_reaches_a_model(root):
    """Codex release review 3967e0f879d1: read receipts record their anchor as 'read'; if a receipt completes before
    the responder reads his channel message, that message is skipped like a sent one (as 0b5c1c3): no model call."""
    assert wr.tick({}, composer=lambda p, untrusted: ("a", "x")) == []  # first pass sets the cursor
    _say(root, "m1", "ازيك؟")
    with sqlite3.connect(_store(root)) as db:
        db.execute("INSERT INTO outbox (chat, text, state, message_id, created) VALUES (?, '', 'read', 'm1', ?)",
                   (GROUP, int(time.time())))
    called = []
    assert wr.tick({}, composer=lambda p, untrusted: called.append(p) or ("a", "رد")) == []
    assert called == []


def test_a_quote_of_a_read_anchor_is_never_a_follow_up_to_the_agent(root):
    """Codex release review 6b3fa1d1f22e (staged review 3387235c2fcd): a follow-up quotes a text this bridge sent; a
    read receipt's anchor is someone else's message, so quoting it is no follow-up and reaches no model."""
    assert wr.tick({}, composer=lambda p, untrusted: ("a", "x")) == []  # first pass sets the cursor
    with sqlite3.connect(_store(root)) as db:
        for column in ("kind TEXT", "ref TEXT"):
            db.execute("ALTER TABLE outbox ADD COLUMN " + column)
        db.execute("INSERT INTO outbox (chat, text, state, message_id, created, kind, ref) VALUES (?, '', 'read', 'm0', ?, 'read', 'm0')",
                   (OTHER, int(time.time())))
    _say(root, "q1", "about that", chat=OTHER, from_me=0, quoted="m0")
    called = []
    assert wr.tick({}, composer=lambda p, untrusted: called.append(p) or ("a", "رد")) == []
    assert called == []


def test_n_parallel_passes_send_exactly_one_reply(root):
    wr.tick({}, composer=lambda p, untrusted: ("a", "x"))  # first pass sets the cursor
    _say(root, "m2", "رد عليا")
    event = wr.events(whatsapp_link, "whatsapp_link:main", root, _store(root))[0]
    start = threading.Barrier(12)
    results = []

    def one():
        start.wait()
        results.append(wr.handle(dict(event), _store(root), composer=lambda p, untrusted: ("a", "حاضر")))
    threads = [threading.Thread(target=one) for _ in range(12)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(_outbox(root)) == 1
    assert sum(r.get("state") == "sent" for r in results) == 1


class _Broker:
    def __init__(self, answers):
        self.answers, self.asked = answers, []

    def local_cli_executable(self, assistant):
        return "x" if assistant in self.answers else None

    def chat(self, assistant, model, rows, timeout_seconds=None):
        self.asked.append(assistant)
        return self.answers[assistant]


def test_failover_goes_to_the_next_installed_agent():
    broker = _Broker({"opencode": {"ok": False, "error_code": "provider_timeout"}, "copilot": {"ok": True, "text": "اهلا"}})
    agent, text = wr.compose("hi", untrusted=False, broker=broker,
                             agents=["local-cli/codex", "local-cli/opencode/opencode/big-pickle", "local-cli/copilot"])
    assert (agent, text, broker.asked) == ("local-cli/copilot", "اهلا", ["opencode", "copilot"])


def test_other_peoples_text_never_reaches_a_file_reading_agent():
    broker = _Broker({"opencode": {"ok": True, "text": "no"}, "gemini": {"ok": True, "text": "no"},
                      "claude": {"ok": True, "text": "ok"}})
    agent, _ = wr.compose("ask", untrusted=True, broker=broker,
                          agents=["local-cli/opencode", "local-cli/gemini", "local-cli/claude"])
    assert agent == "local-cli/claude" and broker.asked == ["claude"]


def test_an_ask_is_answered_in_its_chat_and_closed(root):
    wr.tick({}, composer=lambda p, untrusted: ("a", "x"))
    _say(root, "t1", "هتيجي بكرة؟", chat=OTHER, from_me=0)
    with sqlite3.connect(_store(root)) as db:
        db.execute("INSERT INTO asks VALUES ('k1', ?, 't1', ?, 'open')", (OTHER, int(time.time())))
    asked = []
    wr.tick({}, composer=lambda p, untrusted: (asked.append(untrusted), ("a", "ان شاء الله"))[1])
    assert asked == [True] and _outbox(root) == [(OTHER, "🤖 ان شاء الله", "t1")]
    assert whatsapp_link.asks(root) == []


class _Timed(_Broker):
    """Each assistant answers from a list in turn (the real 13:04 ask: copilot refused, claude signed out, codex slow)."""
    def chat(self, assistant, model, rows, timeout_seconds=None):
        self.asked.append((assistant, timeout_seconds))
        return self.answers[assistant].pop(0)


def test_an_ask_gives_a_slow_agent_of_his_more_time_and_never_asks_one_he_did_not_choose(monkeypatch):
    """2026-12-17 ask:3EB0EC246316BCAEF57D12 ended no_agent: copilot provider_failed, claude provider_failed, codex
    provider_timeout at its 120 s budget. A slow agent in his order is asked once more with a longer budget before
    giving up. Bound (release review): an installed assistant outside his Settings order is never asked, and a
    file-reading one never sees other people's text."""
    failed = {"ok": False, "error_code": "provider_failed"}
    broker = _Timed({"copilot": [failed], "claude": [failed], "gemini": [{"ok": True, "text": "no"}],
                     "opencode": [{"ok": True, "text": "not his choice"}],
                     "codex": [{"ok": False, "error_code": "provider_timeout"}, {"ok": True, "text": "حاضر"}]})
    monkeypatch.setattr(wr, "responder_routes",
                        lambda: ["local-cli/copilot", "local-cli/claude", "local-cli/codex", "local-cli/gemini"])
    agent, text = wr.compose("ask", untrusted=True, broker=broker)
    budget = wr._P["answer_budget"]
    assert (agent, text) == ("local-cli/codex", "حاضر")
    assert broker.asked == [("copilot", budget), ("claude", budget), ("codex", budget), ("codex", budget * 3)]
    monkeypatch.setattr(wr, "responder_routes", lambda: ["local-cli/copilot"])
    broker = _Timed({"copilot": [failed], "codex": [{"ok": True, "text": "not his choice"}]})
    assert wr.compose("ask", untrusted=True, broker=broker) == ("", "") and broker.asked == [("copilot", budget)]


def test_an_ask_nobody_can_answer_tells_him_in_one_plain_line(root, monkeypatch):
    told = []
    monkeypatch.setattr(whatsapp_link, "tell_founder", lambda text, root=None: told.append(text) or {"ok": True})
    wr.tick({}, composer=lambda p, untrusted: ("a", "x"))
    _say(root, "t2", "Revit 2025 add-in refused", chat=OTHER, from_me=0)
    with sqlite3.connect(_store(root)) as db:
        db.execute("INSERT INTO asks VALUES ('k2', ?, 't2', ?, 'open')", (OTHER, int(time.time())))
    done = wr.tick({}, composer=lambda p, untrusted: ("", ""))
    assert [d[1]["state"] for d in done] == ["no_agent"]
    with sqlite3.connect(_store(root)) as db:
        sent = db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0]
    assert len(told) == 1 and told[0].startswith("🤖") and sent == 0  # nothing guessed into their chat


def test_a_reply_quoting_an_older_message_is_answered_about_that_message(root, monkeypatch):
    """2026-12-17 16:16: "هو انت شفت ده؟" quoted his 09:03 YouTube link; the 12 newest messages were approval cards,
    so the reply took up the secrets-scan card. The quoted message comes first, and its video is watched."""
    from nodelang import agent_parity_tools as senses
    monkeypatch.setattr(whatsapp_link, "download_media", lambda mid, root=None: {"ok": False})
    monkeypatch.setattr(senses, "watch_video", lambda src, *a, **k: {"summary": "AI news: one goal for a team of agents"}
                        if "p_pHo5fP3_0" in src else {})
    wr.tick({}, composer=lambda p, untrusted: ("a", "x"))  # first pass sets the cursor
    _say(root, "v0", "https://youtu.be/p_pHo5fP3_0")
    for n in range(14):
        _say(root, "card%d" % n, "🤖 موافقة مطلوبة: secrets scan %d" % n)
    wr.tick({}, composer=lambda p, untrusted: ("a", "x"))  # the link is answered on its own
    prompts = []
    _say(root, "q5", "هو انت شفت ده؟", quoted="v0")
    wr.tick({}, composer=lambda p, untrusted: (prompts.append(p), ("a", "اه"))[1])
    assert prompts[0].startswith("His last message replies to this earlier message")
    assert "p_pHo5fP3_0" in prompts[0] and "one goal for a team of agents" in prompts[0]


def test_no_agent_still_tells_him_in_his_channel(root):
    wr.tick({}, composer=lambda p, untrusted: ("a", "x"))
    _say(root, "m3", "فينك")
    wr.tick({}, composer=lambda p, untrusted: ("", ""))
    assert _outbox(root)[0][0] == GROUP and _outbox(root)[0][1].startswith("🤖")
