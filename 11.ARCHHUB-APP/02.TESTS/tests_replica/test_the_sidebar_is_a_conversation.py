"""The sidebar is a conversation with the app, not a log you watch.

He drew a composer under the sessions and bubbles around the exchange: what
the founder said right in an accent bubble, what the app answered left in a
bordered card. The shipped panel had only a refresh button, took the relay
as a prop and never used it, and stacked both sides as full-width blocks
(2026-09-07).
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SIDE = ROOT / "01.APP/nodelang" / "studio" / "atlas-side.jsx"
CLOUD = ROOT / "../13.COCKPIT-CLOUD/cloud_backend" / "cockpit_assets" / "atlas-side.jsx"


def test_the_composer_sends_through_the_relay_and_refreshes_the_list():
    text = SIDE.read_text(encoding="utf-8")
    block = text[text.index("function SessionComposer"):text.index("function AgenticPanel")]
    assert "onRelay(said, true)" in block, "it must act, not just ask"
    assert "onReloadTasks()" in block, "the answer belongs in the list at once"
    assert "e.key === 'Enter'" in block, "Enter sends, as he drew it"
    assert "disabled={busy || !draft.trim()}" in block
    assert "'Not sent: '" in block, "a refusal is said, never swallowed"


def test_the_panel_actually_mounts_the_composer_with_the_relay_it_is_given():
    text = SIDE.read_text(encoding="utf-8")
    assert "<SessionComposer onRelay={onRelay} onReloadTasks={onReloadTasks} flash={flash}/>" in text
    signature = text[text.index("function AgenticPanel({"):]
    signature = signature[:signature.index(")")]
    for prop in ("onRelay", "onReloadTasks", "flash"):
        assert prop in signature, prop


def test_the_exchange_reads_as_a_conversation():
    text = SIDE.read_text(encoding="utf-8")
    assert text.count("row-reverse") >= 2, "what the founder said is right-aligned"
    assert "maxWidth: '82%'" in text, "a bubble is capped, not full width"
    assert "background: HB.accent, color: '#fff'" in text, "his accent bubble"
    assert "CONVERSATIONS WITH YOUR AGENTS" in text, "the heading his design gives it"


def test_each_exchange_is_a_card_that_folds_open():
    """His Sessions design: one card per exchange, a header with the chevron, the
    conversation inside, the newest open by itself. The rows are the real task queue."""
    text = SIDE.read_text(encoding="utf-8")
    block = text[text.index("{tab === 'sessions'"):text.index("{tab === 'history'")]
    assert "aria-expanded={open}" in block, "the card header is the toggle"
    assert "setOpenRows(o => ({ ...o, [r.id]: !open }))" in block
    assert ": i === 0" in block, "the newest exchange opens by itself"
    assert "{open && (" in block, "the conversation sits inside the card"
    assert "seedSessions" not in text


def test_the_cloud_holds_no_second_sidebar():
    """One surface, one file: the cloud build compiles this one."""
    assert not CLOUD.is_file(), "a second atlas-side.jsx sits in the cloud tree"
