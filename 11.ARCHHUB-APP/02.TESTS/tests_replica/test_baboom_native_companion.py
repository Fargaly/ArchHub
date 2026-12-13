"""Courts for the transparent physical BABOOM companion projection.

F277 supersedes PRESENCE1 (founder, 2026-11-06):
"هو بابوم مش ستيبل ليه وعمال يختفي أنا عاوز أشوفه طول الوقت"
(BABOOM must be visible all the time).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import time
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QLineEdit, QToolTip
from PyQt6.QtGui import QColor, QImage, QPainter
from PyQt6.QtCore import QEvent, QMimeData, QPoint, QPointF, QRect, Qt, QUrl
from PyQt6.QtGui import QDropEvent, QMouseEvent
from PyQt6.QtTest import QTest

from nodelang.baboom_companion_placement import BaboomCompanionLayout, Rect
from nodelang.baboom_native_companion import (
    BaboomNativeCompanionController,
    compact_baboom_response_report,
    create_baboom_native_companion_window,
    render_baboom_native_sprite,
)
from nodelang.baboom_native_host import BaboomNativeHost
from nodelang.baboom_native_visual import BaboomNativeVisualFrame
from nodelang.baboom_visual_assets import BaboomSpriteAtlas


def test_native_companion_renders_only_the_transparent_sprite_crop():
    atlas = QImage(8, 8, QImage.Format.Format_ARGB32_Premultiplied)
    atlas.fill(QColor(0, 0, 0, 0))
    atlas.setPixelColor(2, 2, QColor(28, 187, 171, 255))
    frame = BaboomNativeVisualFrame(
        revision=41,
        atlas_path=str(Path("C:/court/baboom.png")),
        source=Rect(0, 0, 8, 8),
        layout=BaboomCompanionLayout(
            sprite=Rect(10, 20, 8, 8),
            message=None,
            edge="bottom-right",
            overlap_area=0,
        ),
        motion="idle",
        persona_form="steward",
        report=None,
        action="",
        action_label="",
        report_style="flat-no-border",
    )

    sprite = render_baboom_native_sprite(atlas, frame)

    assert sprite.width() == 8
    assert sprite.height() == 8
    assert sprite.pixelColor(0, 0).alpha() == 0
    assert sprite.pixelColor(2, 2) == QColor(28, 187, 171, 255)


def test_native_companion_compacts_founder_safe_graph_detail_without_a_second_store():
    report = compact_baboom_response_report({
        "kind": "model-council-report",
        "summary": "Latest bounded founder-local Workshop entries.",
        "data": {
            "admitted_providers": ["claude", "gemini", "gpt", "local", "openrouter"],
            "reviewed_providers": ["claude", "gpt"],
            "state": "peer-review-in-progress",
            "next_provider": "gemini",
        },
    })

    assert report == "Two of five models have reviewed; peer review in progress. Gemini is next."


class _Transport:
    def __init__(self) -> None:
        self.agent_session_root = ""

    def bind_agent_session(self, **kwargs):
        self.agent_session_root = "app:agent-session:runtime:companion-court"
        return {"agent_session": self.agent_session_root}

    def renew_runtime_presence(self):
        return {
            "agent_session": self.agent_session_root,
            "runtime": "baboom",
            "expires_at": 1234.5,
        }

    def baboom_native_frame(self, **kwargs):
        now = time.time()
        context = {
            "revision": 41,
            "work": {"blocked": 0, "review": 0},
            "attention": {"blocked_obligations": 0},
            "workshop": {"entry_count": 0},
            "meeting_notes": {"active_sessions": 0},
        }
        governed_work = {
            "revision": 41,
            "active": 1,
            "items": [{"state": "review", "title": "Review native frame"}],
        }
        workshop = {"revision": 41, "count": 2}
        attention = {"revision": 41, "blocked_obligations": 0}
        return {
            "projection": "app:baboom-native-frame:v2",
            "revision": 41,
            "issued_at": now,
            "expires_at": now + 30.0,
            "context": context,
            "directive": {
                "revision": 41,
                "motion": "idle",
                "message": "No governed Work needs attention.",
                "compact_message": "1 Work item needs review.",
                "persona_form": "steward",
                "action": "review-work",
                "action_label": "Review Work",
                "ttl_seconds": 30.0,
            },
            "report": {
                "kind": "steward-briefing",
                "summary": "Founder-local Work, Workshop, and attention briefing.",
                "revision": 41,
                "data": {
                    "projection": "founder-local-baboom-steward-briefing",
                    "revision": 41,
                    "context": context,
                    "governed_work": governed_work,
                    "workshop": workshop,
                    "attention": attention,
                },
            },
        }

    def record_baboom_steward_signal(self, **kwargs):
        raise AssertionError("idle companion must not emit a signal")

    def resolve_baboom_command(self, **kwargs):
        return {
            "catalog": "app:baboom-command-catalog:v1",
            "intent": "open-question",
            "payload": kwargs["utterance"],
            "revision": 41,
        }

    def respond_baboom_command(self, **kwargs):
        return {
            "command": self.resolve_baboom_command(**kwargs),
            "response": {"kind": "command-guidance", "summary": "Ready.", "data": {}},
        }

    def execute_baboom_command(self, **kwargs):
        return {
            "catalog": "app:baboom-command-catalog:v1",
            "intent": "assign-task",
            "work": "assembly-instance:governed-work:companion-court",
            "external_key": "baboom-founder-task:v1:" + "b" * 64,
            "created": True,
            "state": "open",
            "revision": 42,
        }


def test_native_companion_controller_executes_only_the_host_confirmed_task(tmp_path):
    atlas_path = tmp_path / "controller.png"
    image = QImage(1536, 2288, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(0, 0, 0, 0))
    assert image.save(str(atlas_path))
    atlas = BaboomSpriteAtlas(
        path=atlas_path,
        width=1536,
        height=2288,
        columns=8,
        rows=11,
        cell_width=192,
        cell_height=208,
    )
    host = BaboomNativeHost(
        _Transport(),
        external_session_id="companion-execute-court",
        device_credential_provider=lambda challenge: {"proof": "approved"},
    )
    host.connect()

    controller = BaboomNativeCompanionController(host, atlas)
    # A desktop with a maximised window has no clear ground. A companion
    # that answers that by vanishing is one nobody ever sees, so it settles
    # into a screen corner above the work instead -- present, without the
    # report panel.
    crowded = BaboomNativeCompanionController(
        host,
        atlas,
        occupied_provider=lambda: (Rect(0, 0, 1920, 1080),),
    ).next_frame(Rect(0, 0, 1920, 1080))
    assert crowded is not None
    assert crowded.layout.sprite.contained_by(Rect(0, 0, 1920, 1080))

    result = controller.execute(
        "Assign task: review the bounded Workshop"
    )

    assert result["intent"] == "assign-task"
    assert result["created"] is True


def test_native_companion_window_is_transparent_outside_the_sprite_and_report(tmp_path):
    app = QApplication.instance() or QApplication([])
    atlas_image = QImage(1536, 2288, QImage.Format.Format_ARGB32_Premultiplied)
    atlas_image.fill(QColor(0, 0, 0, 0))
    painter = QPainter(atlas_image)
    # Every pose has the same opaque interior and transparent outer margin.
    for row in range(11):
        for column in range(8):
            painter.fillRect(column * 192 + 48, row * 208 + 50, 96, 120, QColor(28, 187, 171, 255))
    painter.end()
    atlas_path = tmp_path / "companion.png"
    assert atlas_image.save(str(atlas_path))
    atlas = BaboomSpriteAtlas(
        path=atlas_path,
        width=1536,
        height=2288,
        columns=8,
        rows=11,
        cell_width=192,
        cell_height=208,
    )
    host = BaboomNativeHost(
        _Transport(),
        external_session_id="companion-court",
        device_credential_provider=lambda challenge: {"proof": "approved"},
    )
    host.connect()
    controller = BaboomNativeCompanionController(
        host, atlas, occupied_provider=lambda: ()
    )
    window = create_baboom_native_companion_window(controller)
    try:
        window.start_projection()
        app.processEvents()
        rendered = window.grab().toImage()
        assert rendered.width() <= 56
        assert rendered.pixelColor(0, rendered.height() - 1).alpha() == 0
        assert any(
            rendered.pixelColor(x, y).alpha() == 255
            for x in range(rendered.width())
            for y in range(rendered.height())
        )
    finally:
        window.stop_projection()
        window.close()


def test_native_companion_keeps_reply_available_without_relaying_every_tick(tmp_path):
    app = QApplication.instance() or QApplication([])
    atlas_image = QImage(1536, 2288, QImage.Format.Format_ARGB32_Premultiplied)
    atlas_image.fill(QColor(0, 0, 0, 0))
    painter = QPainter(atlas_image)
    painter.fillRect(240, 50, 96, 120, QColor(28, 187, 171, 255))
    painter.end()
    atlas_path = tmp_path / "reply.png"
    assert atlas_image.save(str(atlas_path))
    atlas = BaboomSpriteAtlas(
        path=atlas_path,
        width=1536,
        height=2288,
        columns=8,
        rows=11,
        cell_width=192,
        cell_height=208,
    )
    host = BaboomNativeHost(
        _Transport(),
        external_session_id="companion-reply-court",
        device_credential_provider=lambda challenge: {"proof": "approved"},
    )
    host.connect()
    controller = BaboomNativeCompanionController(host, atlas, occupied_provider=lambda: ())
    window = create_baboom_native_companion_window(controller)
    try:
        window.start_projection()
        app.processEvents()
        first_geometry = window.geometry()
        window.refresh()
        app.processEvents()
        assert window.geometry() == first_geometry
        assert window._projection_timer.interval() >= 500
        assert window._animation_timer.interval() == 900
        assert bool(
            window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
        )
        assert bool(
            window.windowFlags() & Qt.WindowType.FramelessWindowHint
        )
        assert "border:0" in window._report.styleSheet()
        assert "border-radius:0" in window._report.styleSheet()
        assert window._report.font().family() == "Segoe UI"
        assert window._message_rect is None
        # He has no reply box (one-BABOOM spec 5b: the one input is ArchHub's composer, which has the
        # microphone too). A line of his menu still gets its answer in his report.
        assert window.findChildren(QLineEdit) == []
        window._say("BABOOM, brief me on ArchHub")
        app.processEvents()
        assert window._report.isVisible() and window._report.geometry() == window._message_rect
        deadline = time.monotonic() + 5
        while window._transient_report != "Ready." and time.monotonic() < deadline:
            QTest.qWait(20)
        assert window._transient_report == "Ready."
    finally:
        window.stop_projection()
        window.close()


def test_native_companion_stays_where_the_founder_puts_it(tmp_path):
    """The founder's placement outranks every search, and survives a restart.

    His report: "BABOOM has a transparent frame around it and keeps hopping
    left and right across the screen." The hop was the 750ms projection
    re-running the placement search as his foreground windows changed. A
    pinned companion answers a changed screen by staying put -- clamped
    inside the new bounds, never re-searched -- and a companion he drags
    stays exactly where he dropped it, across restarts.
    """
    app = QApplication.instance() or QApplication([])
    atlas_image = QImage(1536, 2288, QImage.Format.Format_ARGB32_Premultiplied)
    atlas_image.fill(QColor(0, 0, 0, 0))
    painter = QPainter(atlas_image)
    painter.fillRect(240, 50, 96, 120, QColor(28, 187, 171, 255))
    painter.end()
    atlas_path = tmp_path / "pinned.png"
    assert atlas_image.save(str(atlas_path))
    atlas = BaboomSpriteAtlas(
        path=atlas_path,
        width=1536,
        height=2288,
        columns=8,
        rows=11,
        cell_width=192,
        cell_height=208,
    )
    host = BaboomNativeHost(
        _Transport(),
        external_session_id="companion-pinned-court",
        device_credential_provider=lambda challenge: {"proof": "approved"},
    )
    host.connect()

    # A screen whose occupied windows keep changing must not move it.
    moving = [(), (Rect(0, 0, 1920, 200),), (Rect(0, 0, 1920, 1080),)]
    calls = {"n": 0}

    def shifting_windows():
        seen = moving[min(calls["n"], len(moving) - 1)]
        calls["n"] += 1
        return seen

    screen = Rect(0, 0, 1920, 1080)
    controller = BaboomNativeCompanionController(
        host, atlas, occupied_provider=shifting_windows
    )
    window = create_baboom_native_companion_window(controller)
    window._screen_rect = lambda: screen
    window.refresh()
    homes = {
        (
            window.x(), window.y(),
        )
        for _ in range(4)
        if window.refresh() is None
    }
    assert len(homes) == 1, "the companion re-placed itself as windows changed"

    # A narrower screen keeps it, clamped, rather than sending it hunting.
    narrow = controller.next_frame(Rect(0, 0, 1280, 720))
    assert narrow is not None
    assert narrow.layout.sprite.contained_by(Rect(0, 0, 1280, 720))

    # BABOOMALIVE (founder 2026-11-19): freely draggable anywhere on screen without snapping
    # to a perimeter edge or corner (supersedes PRESENCE1 forced edge-docking to y=0).
    controller.pin_sprite_origin(410, 260)
    window.refresh()
    assert (window.x(), window.y()) == (410, 260)
    window.refresh()
    assert (window.x(), window.y()) == (410, 260)
    window.stop_projection()
    window.close()

    # And it is remembered across a restart.
    position_path = tmp_path / "baboom-position.json"
    position_path.write_text('{"x": 410, "y": 260}', encoding="utf-8")
    restarted = BaboomNativeCompanionController(
        host, atlas, occupied_provider=lambda: ()
    )
    window = create_baboom_native_companion_window(
        restarted, position_path=position_path
    )
    try:
        window._screen_rect = lambda: screen
        window.refresh()
        assert window.x() == 410
        assert window.y() == 260
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()


def test_native_companion_report_closes_on_a_second_click_or_escape(tmp_path):
    """What he says opens beside him; a click on him or Escape closes it.

    His report: "I do not know how to deal with it." There was a press
    handler that only ever opened the input, and no way back -- no second
    click, no Escape, no drag. He has no reply box now (one-BABOOM spec 5b:
    the one input is ArchHub's composer); the way back from his report stays.
    """
    app = QApplication.instance() or QApplication([])
    atlas_image = QImage(1536, 2288, QImage.Format.Format_ARGB32_Premultiplied)
    atlas_image.fill(QColor(0, 0, 0, 0))
    painter = QPainter(atlas_image)
    painter.fillRect(240, 50, 96, 120, QColor(28, 187, 171, 255))
    painter.end()
    atlas_path = tmp_path / "click.png"
    assert atlas_image.save(str(atlas_path))
    atlas = BaboomSpriteAtlas(
        path=atlas_path,
        width=1536,
        height=2288,
        columns=8,
        rows=11,
        cell_width=192,
        cell_height=208,
    )
    host = BaboomNativeHost(
        _Transport(),
        external_session_id="companion-click-court",
        device_credential_provider=lambda challenge: {"proof": "approved"},
    )
    host.connect()
    controller = BaboomNativeCompanionController(
        host, atlas, occupied_provider=lambda: ()
    )
    window = create_baboom_native_companion_window(controller)
    try:
        window.start_projection()
        app.processEvents()
        window.refresh()
        app.processEvents()
        assert window.findChildren(QLineEdit) == [], "no reply box of his own"
        assert not window._report.isVisible()

        window._say("status")
        app.processEvents()
        assert window._report.isVisible(), "a line of his menu opens his report"

        window._close_interaction()
        app.processEvents()
        assert not window._report.isVisible(), "a second click must close it"
        assert not window._confirm.isVisible()

        # Escape is the same exit.
        window._say("status")
        app.processEvents()
        assert window._report.isVisible()
        QTest.keyClick(window, Qt.Key.Key_Escape)
        app.processEvents()
        assert not window._report.isVisible(), "Escape must close his report"
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()


def test_native_companion_report_box_fits_the_whole_briefing(tmp_path):
    """Every line of what BABOOM says must fit inside its box.

    His words: "the text of what it says is very long" -- and then, exactly:
    "I do not mean shorten the message, I mean I cannot see all of it." The
    box was sized from an assumed characters-per-line, the real font wrapped
    one line further, and the last line fell outside the box.
    """
    app = QApplication.instance() or QApplication([])
    atlas_image = QImage(1536, 2288, QImage.Format.Format_ARGB32_Premultiplied)
    atlas_image.fill(QColor(0, 0, 0, 0))
    painter = QPainter(atlas_image)
    painter.fillRect(240, 50, 96, 120, QColor(28, 187, 171, 255))
    painter.end()
    atlas_path = tmp_path / "fit.png"
    assert atlas_image.save(str(atlas_path))
    atlas = BaboomSpriteAtlas(
        path=atlas_path,
        width=1536,
        height=2288,
        columns=8,
        rows=11,
        cell_width=192,
        cell_height=208,
    )
    host = BaboomNativeHost(
        _Transport(),
        external_session_id="companion-fit-court",
        device_credential_provider=lambda challenge: {"proof": "approved"},
    )
    host.connect()
    controller = BaboomNativeCompanionController(
        host, atlas, occupied_provider=lambda: ()
    )
    window = create_baboom_native_companion_window(controller)
    try:
        window.refresh()
        app.processEvents()
        # The briefing his machine actually showed, whose last line was cut.
        briefing = (
            "Work: 2 active. Workshop: 563 entries. Attention: 0 blocked. "
            "Next open: A wire can own its parameters"
        )
        width, height = window._report_size(briefing)
        needed = window._report.fontMetrics().boundingRect(
            QRect(0, 0, width - 12, 1 << 16),
            int(Qt.TextFlag.TextWordWrap),
            briefing,
        )
        assert height >= needed.height(), "the briefing does not fit its box"

        # And the box the layout actually hands the label is that size.
        window._details_open = True
        window._transient_report = briefing
        window._transient_revision = None
        window.refresh()
        app.processEvents()
        assert window._message_rect is not None
        assert window._message_rect.height() >= needed.height()
        assert window._report.text() == briefing
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()


def test_native_companion_says_it_is_stale_rather_than_lie(tmp_path):
    """Past its lease the companion stays and SAYS the host is silent.

    It used to hide, and hiding on every brief lapse read as "keeps
    appearing and disappearing" on the founder's desktop (2026-09-04, again
    2026-09-06). The founder's design is that the sprite stays. The lie this
    court forbids is the other one: presenting an hour-old count as live.
    The notice must therefore reach the face even when the face is busy."""
    import time as _time
    from dataclasses import replace as _replace

    atlas_path = tmp_path / "lease.png"
    image = QImage(1536, 2288, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(0, 0, 0, 0))
    assert image.save(str(atlas_path))
    atlas = BaboomSpriteAtlas(path=atlas_path, width=1536, height=2288, columns=8, rows=11, cell_width=192, cell_height=208)
    host = BaboomNativeHost(_Transport(), external_session_id="companion-lease-court",
                            device_credential_provider=lambda challenge: {"proof": "approved"})
    host.connect()
    controller = BaboomNativeCompanionController(host, atlas, occupied_provider=lambda: ())
    screen = Rect(0, 0, 1920, 1080)
    assert controller.next_frame(screen) is not None, "a live lease must draw"
    stale = _replace(host.latest_snapshot, frame_expires_at=_time.time() - 3600.0)
    with host._lock:
        host._latest = stale
    frame = controller.next_frame(screen)
    assert frame is not None, "the sprite stays; the founder asked for that"
    assert controller.host_silent_seconds >= 3600.0

    # The face must carry the staleness, and must carry it even when there is
    # more to say than fits: the notice used to be appended last and dropped
    # by the truncation on exactly the busy faces that needed it.
    from nodelang.baboom_native_companion import baboom_face_line, FACE_MAX_CHARS
    quiet, _offer = baboom_face_line(
        {"host_silent_seconds": controller.host_silent_seconds}, None
    )
    assert "haven't heard from ArchHub in 60 minutes" in quiet
    crowded_context = {
        "host_silent_seconds": controller.host_silent_seconds,
        "work": {"open": 9, "blocked": 4, "review": 7},
        "agents": {"count": 3},
        "brain": {"ok": True, "facts": 999999},
    }
    crowded, _ = baboom_face_line(crowded_context, None)
    assert len(crowded) <= FACE_MAX_CHARS
    assert "haven't heard" in crowded, (
        "a busy face dropped the staleness notice: %r" % crowded
    )


# --- G2 Task 13 BABOOM first slice (CODEX-FRONTEND-TASKS.md section 13,
# items 1, 3, 7, 8). Founder rule for BABOOM: colours come from THEME, text is
# readable (>= 4.5:1 for the menu hover and disabled rows), the menu is lifted by
# a shadow not a hairline border, buttons carry words not glyphs, the brain
# crystal is cyan/red/off from THEME, and the face line drops internal chatter.
# Every check below FAILS on 3a6bf6ba and passes on the slice patch.
import re as _t13_re
import nodelang.baboom_native_companion as _t13_companion
from nodelang.settings_owner import THEME as _T13_THEME

_T13_SRC = Path(_t13_companion.__file__).read_text(encoding="utf-8")
_T13_HEX = _t13_re.compile(r"#[0-9a-fA-F]{6}")


def _t13_rgb(value):
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def _t13_luminance(rgb):
    def channel(raw):
        c = raw / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = rgb
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def _t13_contrast(fg, bg):
    hi, lo = sorted((_t13_luminance(_t13_rgb(fg)), _t13_luminance(_t13_rgb(bg))), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _t13_decl(style, selector):
    match = _t13_re.search(_t13_re.escape(selector) + r"\s*\{([^}]*)\}", style)
    return match.group(1) if match else ""


def _t13_prop(decl, name):
    match = _t13_re.search(r"(?:^|;|\s)" + name + r"\s*:\s*(#[0-9a-fA-F]{6})", decl)
    return match.group(1) if match else None


def _t13_window(tmp_path, name):
    app = QApplication.instance() or QApplication([])
    atlas_image = QImage(1536, 2288, QImage.Format.Format_ARGB32_Premultiplied)
    atlas_image.fill(QColor(0, 0, 0, 0))
    painter = QPainter(atlas_image)
    painter.fillRect(240, 50, 96, 120, QColor(28, 187, 171, 255))
    painter.end()
    atlas_path = tmp_path / name
    assert atlas_image.save(str(atlas_path))
    atlas = BaboomSpriteAtlas(
        path=atlas_path, width=1536, height=2288, columns=8, rows=11,
        cell_width=192, cell_height=208,
    )
    host = BaboomNativeHost(
        _Transport(), external_session_id="companion-t13-court",
        device_credential_provider=lambda challenge: {"proof": "approved"},
    )
    host.connect()
    controller = BaboomNativeCompanionController(host, atlas, occupied_provider=lambda: ())
    return app, create_baboom_native_companion_window(controller)


def test_t13_item1_companion_source_carries_no_raw_hex_colour():
    """item 1: every colour is a THEME token; no #rrggbb literal in the module."""
    hits = sorted(set(_T13_HEX.findall(_T13_SRC)))
    assert hits == [], "raw hex must be THEME tokens, found: %s" % hits


def _t13_hex(colour):
    return "#%02x%02x%02x" % (colour.red(), colour.green(), colour.blue())


def _t13_text_pixel(img, rect, bg_hex):
    """The row's solid text colour: the pixel whose luminance is furthest from bg.

    Works whether the text is lighter than the fill (white on accent, the base)
    or darker (on_fill on accent, the fix), so the ratio is the real text/bg one.
    """
    bg_lum = _t13_luminance(_t13_rgb(bg_hex))
    best = None
    best_dist = -1.0
    for y in range(max(0, rect.top()), min(img.height(), rect.bottom() + 1)):
        for x in range(max(0, rect.left()), min(img.width(), rect.right() + 1)):
            c = img.pixelColor(x, y)
            if c.alpha() == 0:
                continue
            dist = abs(_t13_luminance((c.red(), c.green(), c.blue())) - bg_lum)
            if dist > best_dist:
                best_dist, best = dist, c
    return best


def test_t13_item1_menu_hover_and_disabled_meet_4_5_contrast():
    """item 1: measured from the RENDERED menu pixels, not token math.

    Base is white on accent = 3.12:1. The hovered row's real text pixels vs its
    real fill, and the disabled row's real text vs the real menu surface, must
    each read >= 4.5:1.
    """
    from PyQt6.QtWidgets import QApplication, QMenu
    app = QApplication.instance() or QApplication([])
    menu = QMenu()
    menu.setStyleSheet(_t13_companion._MENU_STYLE)
    hovered = menu.addAction("Ask the brain")
    disabled = menu.addAction("Recall on the graph")
    disabled.setEnabled(False)
    menu.setActiveAction(hovered)          # force the :selected (hover) paint
    menu.resize(menu.sizeHint())
    menu.show()
    app.processEvents()
    img = menu.grab().toImage()
    try:
        hover_rect = menu.actionGeometry(hovered)
        dis_rect = menu.actionGeometry(disabled)
        hover_bg = img.pixelColor(hover_rect.right() - 15, hover_rect.center().y())
        hover_text = _t13_text_pixel(img, hover_rect, _t13_hex(hover_bg))
        menu_bg = img.pixelColor(3, 3)
        dis_text = _t13_text_pixel(img, dis_rect, _t13_hex(menu_bg))
        hover = _t13_contrast(_t13_hex(hover_text), _t13_hex(hover_bg))
        disabled_ratio = _t13_contrast(_t13_hex(dis_text), _t13_hex(menu_bg))
        assert hover >= 4.5, "rendered hover contrast %.2f < 4.5 (bg %s text %s)" % (
            hover, _t13_hex(hover_bg), _t13_hex(hover_text))
        assert disabled_ratio >= 4.5, "rendered disabled contrast %.2f < 4.5 (bg %s text %s)" % (
            disabled_ratio, _t13_hex(menu_bg), _t13_hex(dis_text))
    finally:
        menu.close()
        menu.deleteLater()
        app.processEvents()


def test_t13_item1_menu_surface_is_a_theme_token():
    """item 1: the menu surface is THEME['bg_raised'], not a hand-typed grey."""
    menu = _t13_decl(_t13_companion._MENU_STYLE, "QMenu")
    assert _t13_prop(menu, "background") == _T13_THEME["bg_raised"]


def test_t13_item1_menu_dropped_its_border_for_a_shadow():
    """item 1: no 1px hairline border; a QGraphicsDropShadowEffect lifts the menu."""
    menu = _t13_decl(_t13_companion._MENU_STYLE, "QMenu")
    assert "1px solid" not in menu, "menu must drop its hairline border; got %r" % menu
    assert "QGraphicsDropShadowEffect" in _T13_SRC, "the menu must be lifted by a drop shadow"


def test_t13_item3_act_glyphs_are_deleted():
    """item 3: the glyph table is gone; the confirm control speaks in words."""
    assert not hasattr(_t13_companion, "_BABOOM_ACT_GLYPHS"), (
        "delete _BABOOM_ACT_GLYPHS; the confirm button shows the action in words")


def test_t13_item3_confirm_and_cancel_carry_words(tmp_path):
    """item 3: confirm and cancel are labelled buttons, not a bare glyph."""
    app, window = _t13_window(tmp_path, "t13-buttons.png")
    try:
        confirm = window._confirm.text()
        assert confirm.strip() and any(c.isalpha() for c in confirm), (
            "the confirm button must carry a word, got %r" % confirm)
        assert hasattr(window, "_cancel"), "a labelled Cancel must sit beside Confirm"
        cancel = window._cancel.text()
        assert cancel.strip() and any(c.isalpha() for c in cancel), (
            "the cancel button must carry a word, got %r" % cancel)
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()


def _t13_crystal_frame(state):
    return BaboomNativeVisualFrame(
        revision=1, atlas_path="x", source=Rect(0, 0, 8, 8),
        layout=BaboomCompanionLayout(
            sprite=Rect(0, 0, 8, 8), message=None, edge="bottom-right", overlap_area=0),
        motion="idle", persona_form="steward", report=None, action="", action_label="",
        report_style="flat-no-border", orb=(4, 4), brain_state=state)


def test_t13_item7_crystal_colours_come_from_theme():
    """item 7: the crystal colours are THEME tokens, not hand-typed QColor rgb."""
    for literal in ("QColor(126, 223, 211)", "QColor(150, 150, 150)", "QColor(200, 68, 59)"):
        assert literal not in _T13_SRC, "crystal colour %s must come from THEME" % literal


def test_t13_item7_dim_crystal_draws_no_glow():
    """item 7: a lit crystal glows; a dim (answered-empty) one draws nothing."""
    atlas = QImage(8, 8, QImage.Format.Format_ARGB32_Premultiplied)
    atlas.fill(QColor(0, 0, 0, 0))
    lit = render_baboom_native_sprite(atlas, _t13_crystal_frame("lit"))
    dim = render_baboom_native_sprite(atlas, _t13_crystal_frame("dim"))
    lit_px = sum(1 for x in range(8) for y in range(8) if lit.pixelColor(x, y).alpha() > 0)
    dim_px = sum(1 for x in range(8) for y in range(8) if dim.pixelColor(x, y).alpha() > 0)
    assert lit_px > 0, "the lit crystal must glow"
    assert dim_px == 0, "the dim crystal must not glow"


def test_t13_item8_face_line_drops_brain_and_card_chatter():
    """item 8: the face line no longer emits brain chatter or a canvas card counter."""
    from nodelang.baboom_native_companion import baboom_face_line
    line, _offer = baboom_face_line({"brain": {"ok": True}}, None)
    assert "The brain is answering." not in line, (
        "face_line must not narrate a healthy brain")
    line2, _offer2 = baboom_face_line({"canvas": {"ran": 9, "answered": 4}}, None)
    assert "on the canvas" not in line2, "the canvas card counter is founder noise; drop it"


def test_t13_item1_primary_confirm_uses_accent_fill_and_on_fill_text(tmp_path):
    """item 1: the primary act button is accent fill + THEME['on_fill'] text (>= 4.5)."""
    app, window = _t13_window(tmp_path, "t13-primary.png")
    try:
        ss = window._confirm.styleSheet()
        assert _T13_THEME["accent"] in ss, "primary confirm must fill with THEME accent, got %r" % ss
        assert _T13_THEME["on_fill"] in ss, "primary confirm text must be THEME on_fill, got %r" % ss
        assert _t13_contrast(_T13_THEME["on_fill"], _T13_THEME["accent"]) >= 4.5
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()


class _ScreenTransport(_Transport):
    def baboom_native_frame(self, **kwargs):
        frame = super().baboom_native_frame(**kwargs)
        frame["context"] = dict(frame["context"], shows_as="Screen")
        return frame


def _screen_companion(tmp_path, monkeypatch, name, *, on_open_task=None):
    """A visible companion on the offscreen desktop, with every pose painted."""
    import nodelang.baboom_native_companion as companion

    monkeypatch.setattr(companion, "foreign_foreground_window", lambda: False)
    monkeypatch.setattr(companion, "desktop_input_idle_seconds", lambda: 30.0)
    app = QApplication.instance() or QApplication([])
    atlas_image = QImage(1536, 2288, QImage.Format.Format_ARGB32_Premultiplied)
    atlas_image.fill(QColor(0, 0, 0, 0))
    painter = QPainter(atlas_image)
    for row in range(11):
        for column in range(8):
            painter.fillRect(column * 192 + 48, row * 208 + 50, 96, 120, QColor(28, 187, 171, 255))
    painter.end()
    atlas_path = tmp_path / name
    assert atlas_image.save(str(atlas_path))
    atlas = BaboomSpriteAtlas(
        path=atlas_path, width=1536, height=2288, columns=8, rows=11,
        cell_width=192, cell_height=208,
    )
    host = BaboomNativeHost(
        _ScreenTransport(),
        external_session_id="companion-hit-court",
        device_credential_provider=lambda challenge: {"proof": "approved"},
    )
    host.connect()
    controller = BaboomNativeCompanionController(host, atlas, occupied_provider=lambda: ())
    opened: list[str] = []
    options = {"on_open_task": on_open_task} if on_open_task is not None else {}
    window = create_baboom_native_companion_window(controller, on_open=lambda: opened.append("archhub"), **options)
    window.start_projection()
    app.processEvents()
    window.refresh()
    app.processEvents()
    assert window.isVisible()
    assert window._sprite is not None
    return app, window, opened


def _sprite_points(window):
    sprite = window._sprite
    origin = window._sprite_rect.topLeft()
    transparent = opaque = None
    for y in range(sprite.height()):
        for x in range(sprite.width()):
            point = origin + QPoint(x, y)
            if sprite.pixelColor(x, y).alpha() == 0 and transparent is None:
                transparent = point
            elif sprite.pixelColor(x, y).alpha() > 16 and opaque is None:
                opaque = point
        if transparent is not None and opaque is not None:
            break
    assert transparent is not None and opaque is not None
    return transparent, opaque


def test_transparent_pixel_is_not_accepted_and_sprite_click_asks_baboom(tmp_path, monkeypatch):
    """A click on empty pixels falls through. A click on the character asks BABOOM: he has no reply box, so with
    no ArchHub window to stand with it opens ArchHub, where the one composer is (with one, the composer points at
    him: test_baboom_stays_with_archhub)."""
    app, window, opened = _screen_companion(tmp_path, monkeypatch, "hit.png")
    try:
        transparent, opaque = _sprite_points(window)
        assert not window.mask().contains(transparent)
        assert window.mask().contains(opaque)
        press = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(transparent),
            QPointF(window.mapToGlobal(transparent)),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        app.sendEvent(window, press)
        assert not press.isAccepted()
        assert opened == []

        QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=opaque)
        QTest.qWait(window._quiet_click.interval() + 80)
        app.processEvents()
        assert window.findChildren(QLineEdit) == [] and not window._report.isVisible()
        assert opened == ["archhub"]
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()


def test_double_click_opens_archhub_and_a_drag_keeps_the_pinned_corner(tmp_path, monkeypatch):
    """Double-click is the explicit Open ArchHub action. A drag past 4px still pins the sprite."""
    from threading import Event

    app, window, opened = _screen_companion(tmp_path, monkeypatch, "drag.png")
    started, release = Event(), Event()
    try:
        _transparent, opaque = _sprite_points(window)
        QTest.mouseDClick(window, Qt.MouseButton.LeftButton, pos=opaque)
        QTest.qWait(window._quiet_click.interval() + 80)
        app.processEvents()
        assert opened == ["archhub"]
        assert not window._report.isVisible()

        opened.clear()
        position_path = tmp_path / "baboom-position.json"
        window._position_path = tmp_path  # A directory cannot hold the position as a file.
        start = window.pos() + window._sprite_rect.topLeft()
        held = Qt.MouseButton.LeftButton

        def send(kind, point):
            event = QMouseEvent(
                kind, QPointF(point), QPointF(window.mapToGlobal(point)),
                held, held, Qt.KeyboardModifier.NoModifier,
            )
            app.sendEvent(window, event)

        def drag():
            send(QEvent.Type.MouseButtonPress, opaque)
            send(QEvent.Type.MouseMove, opaque + QPoint(12, 0))
            send(QEvent.Type.MouseButtonRelease, opaque + QPoint(12, 0))
            app.processEvents()

        save = window._position_writer.save

        def slow_save(*args):
            started.set()
            assert release.wait(4), "disk work blocked the GUI drag handler"
            save(*args)

        monkeypatch.setattr(window._position_writer, "save", slow_save)
        drag()
        # The drag handler has returned while the save is still held: the disk work is off the GUI thread.
        # Each wait below is on the save job itself, never a wall-clock window: a loaded disk only makes it later.
        assert started.wait() and not release.is_set()
        release.set()
        window._position_jobs.submit(lambda: None).result()
        app.processEvents()
        assert QToolTip.isVisible() and "Drag BABOOM again to retry" in QToolTip.text()
        window._position_path = position_path
        drag()
        window._position_jobs.submit(lambda: None).result()
        saved = json.loads(position_path.read_text(encoding="utf-8"))
        assert abs(saved["x"] - start.x()) > 4
        assert opened == []
        assert not window._report.isVisible()
    finally:
        release.set()
        window.close()
        window.deleteLater()
        app.processEvents()


def test_reduced_motion_keeps_a_static_think_frame(tmp_path, monkeypatch):
    """Reduced motion stays on the first think cell and does not advance."""
    app, window, opened = _screen_companion(tmp_path, monkeypatch, "still.png")
    try:
        window._reduced_motion = True
        window._work_rows = lambda: [{
            "status": "WIP",
            "title": "Index the sheets",
            "updated_at": "2026-11-02T12:00:00+00:00",
        }]
        window.refresh()
        app.processEvents()
        assert window._frame.motion == "think"
        assert window._frame.source.x == 0
        assert not window._state_bubble.isVisible()  # running work is a pose, never a line
        before = window._frame.source
        window._advance_animation()
        assert window._frame.source == before
        assert window._frame.motion == "think"
        assert opened == []
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()


def test_real_turn_activity_is_consumed_without_overriding_attention(tmp_path, monkeypatch):
    from dataclasses import replace

    turns = [1]
    original = BaboomNativeCompanionController.latest_snapshot.fget

    def snapshot(controller):
        held = original(controller)
        return replace(held, context={**held.context, "work": {"active_turns": turns[0]}})

    monkeypatch.setattr(BaboomNativeCompanionController, "latest_snapshot", property(snapshot))
    app, window, _opened = _screen_companion(tmp_path, monkeypatch, "live-turn.png")
    try:
        window._work_rows = lambda: []
        window.refresh()
        assert window._work_presence.state == "thinking"
        window._work_rows = lambda: [{"id": "approval", "status": "IN REVIEW", "title": "Review the tags"}]
        window.refresh()
        assert window._work_presence.state == "needs-you"
        window._work_rows = lambda: []
        turns[0] = 0
        window.refresh()
        assert window._work_presence.state == "idle"
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()


def test_state_notice_opens_its_existing_task_without_a_model_call(tmp_path, monkeypatch):
    opened = []
    app, window, _app_opened = _screen_companion(tmp_path, monkeypatch, "task-open.png", on_open_task=opened.append)
    try:
        window._work_rows = lambda: [{"id": "task-123", "status": "IN REVIEW", "title": "Index the sheets"}]
        window.refresh()
        assert window._state_bubble.isVisible()  # blocked work is the notice he still gets
        assert "Index the sheets" in window._state_bubble.text()
        QTest.mouseClick(window._state_bubble, Qt.MouseButton.LeftButton, pos=window._state_bubble.rect().center())
        app.processEvents()
        assert opened == ["task-123"]
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()


def test_a_silent_agent_pose_never_covers_blocked_work(tmp_path, monkeypatch):
    """Agents emit events all the time: a routine one (no words) must not hide the blocked task he must see."""
    from nodelang import baboom_reactions
    from nodelang.baboom_work_presence import BaboomWorkPresence
    app, window, _opened = _screen_companion(tmp_path, monkeypatch, "silent-pose.png")
    try:
        monkeypatch.setattr(baboom_reactions, "latest_soon", lambda: BaboomWorkPresence("editing", "", "cast", False, ""))
        window._work_rows = lambda: [{"id": "t1", "status": "IN REVIEW", "title": "Approve the sheet names"}]
        window.refresh()
        assert window._work_presence.state == "needs-you"
        assert window._work_presence.bubble == "Approve the sheet names"
        window._work_rows = lambda: []
        window.refresh()
        assert window._work_presence.state == "editing" and window._work_presence.bubble == ""
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()


def test_an_unavailable_answer_is_said_in_his_report(tmp_path, monkeypatch):
    """A line of his menu that cannot be answered says why in his report; the next answer replaces it.

    He has no reply box, so there is no draft to keep: the menu line is still there to pick again.
    """
    app, window, _opened = _screen_companion(tmp_path, monkeypatch, "retry-draft.png")
    try:
        window._details_open = True
        window._submitted_utterance = "Review the selected task"
        window._busy = True
        window._apply_response({"response": {"kind": "unavailable", "summary": "Connection lost", "data": {}}})
        assert window._transient_report == "Connection lost" and window._report.isVisible()
        assert not window._busy
        window._apply_response({"response": {"kind": "answer", "summary": "Review is ready", "data": {}}})
        assert window._transient_report == "Review is ready" and window._report.isVisible()
        assert window.findChildren(QLineEdit) == []
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()


@pytest.mark.parametrize("failure", [False, {"ok": False, "error": "Task is unavailable"}])
def test_task_open_failure_is_visible(tmp_path, monkeypatch, failure):
    app, window, _opened = _screen_companion(tmp_path, monkeypatch, "task-unavailable.png", on_open_task=lambda task: failure)
    try:
        window._work_rows = lambda: [{"id": "missing", "status": "WIP", "title": "Missing task"}]
        window.refresh()
        window._state_bubble.linkActivated.emit("task")
        assert window._details_open
        assert "Task could not open" in window._transient_report
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()


def test_hiding_the_companion_stops_its_timers(tmp_path, monkeypatch):
    """An explicit hide pauses projection and animation."""
    app, window, _opened = _screen_companion(tmp_path, monkeypatch, "timers.png")
    try:
        window._animation_timer.start()
        window._projection_timer.start()
        assert window._animation_timer.isActive()
        assert window._projection_timer.isActive()
        window.hide_until_next_launch()
        app.processEvents()
        assert window._animation_timer.isActive() is False
        assert window._projection_timer.isActive() is False
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()


def _write_skill(folder, filename, title, skill_id, note, spoken):
    from nodelang.session_files import new_document, write_document

    document = new_document(title)
    document["id"] = skill_id
    document["notes"] = [{"text": note}]
    document["nodes"] = [
        {
            "id": "file",
            "type": "param.value",
            "title": "File",
            "params": {"type": "text", "value": ""},
            "position": {"x": 0, "y": 0},
        },
        {
            "id": "said",
            "type": "note",
            "title": spoken,
            "params": {},
            "position": {"x": 40, "y": 0},
        },
    ]
    write_document(folder / filename, document)


def test_a_dropped_file_offers_the_matching_skill_and_run_reports_it(tmp_path, monkeypatch):
    """Dropping a file offers the matching saved skill. Run reports in the reply box."""
    app, window, opened = _screen_companion(tmp_path, monkeypatch, "drop.png")
    try:
        folder = tmp_path / "skills"
        folder.mkdir()
        _write_skill(folder, "read-pdf.archhub", "Read PDF", "read-pdf", "pdf drawings", "Read the sheet")
        _write_skill(folder, "walls.archhub", "Walls", "walls", "masonry", "Lay the course")
        window._sessions_directory = lambda: folder
        unknown = tmp_path / "zzzz.bin"
        unknown.write_bytes(b"bin")
        pdf = tmp_path / "plan.pdf"
        pdf.write_bytes(b"%PDF")

        _transparent, opaque = _sprite_points(window)

        def drop(path):
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(str(path))])
            event = QDropEvent(
                QPointF(opaque),
                Qt.DropAction.CopyAction,
                mime,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            # Qt does not deliver a hand-built QDropEvent through sendEvent.
            # The handler is what a real desktop drop calls.
            window.dropEvent(event)
            assert event.isAccepted()

        drop(unknown)
        app.processEvents()
        assert "No saved skill matches zzzz.bin." in window._report.text()
        assert window._skill_run.isVisible() is False

        _transparent, opaque = _sprite_points(window)
        drop(pdf)
        app.processEvents()
        assert window._skill_run.isVisible()
        assert window._skill_run.text() == "Run"
        assert "Read PDF" in window._report.text()
        assert "plan.pdf" in window._report.text()
        window._skill_run.click()
        app.processEvents()
        assert "Read the sheet" in window._report.text()
        assert "Lay the course" not in window._report.text()
        assert opened == []
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()
