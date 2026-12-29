"""Behavioral courts for BABOOM whole-design alignment (AG-01..AG-08, app.js:1120-1181).

Exercises real offscreen Qt widgets (CompanionWindow, WindowCommands, CompanionFollows)
and real DOM execution of COMPANION_BRIDGE; BABOOM's panel is his own desktop window, never the page.
"""
from __future__ import annotations

import html
import json
import os
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QObject, QPoint, QUrl, Qt
from PyQt6.QtGui import QEnterEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QLabel, QToolButton, QWidget

import nodelang.baboom_native_companion as native
from nodelang.baboom_companion_placement import (
    Rect,
    place_baboom_beside_composer,
    place_baboom_work_area,
)
from nodelang.baboom_native_companion import baboom_state_tooltip
from nodelang.baboom_native_visual import bbm_state
from nodelang.window_commands import COMPANION_BRIDGE, CompanionFollows, WindowCommands
from test_baboom_stays_with_archhub import (
    APP,
    LEFT,
    RIGHT,
    _BrainUp,
    _beside,
    _clock,
    _close,
    _composer,
    _stands,
    _with_archhub,
)
from test_baboom_native_companion import _sprite_points


def test_ag01_poses_dnd_moments_and_step_progress_bar(tmp_path, monkeypatch):
    """AG-01: bbmState poses (ponder, cast, wave 900 ms, present 1500 ms, idle), DND/moments, and pp progress bar."""
    assert bbm_state() == "idle"
    assert bbm_state(running=True) == "cast"
    assert bbm_state(needs=2, running=True) == "ponder"
    assert bbm_state(needs=2, running=True, dnd=True) == "idle"
    assert bbm_state(needs=1, running=True, moments=False) == "idle"

    now = _clock(monkeypatch)
    court = _with_archhub(tmp_path, transport=_BrainUp())
    window = court.window
    try:
        window._greeting = False
        window.refresh()
        assert window._frame.motion == "idle"
        assert not window._step_bar.isVisible()

        # Running step -> cast pose + horizontal progress bar with width = round(progress * 100)% and tooltip
        step_state = {
            "surface": "task-file",
            "task": "t-permit",
            "dnd": False,
            "moments": True,
            "running": {"session": "Permit set", "step": "Export sheets", "progress": 0.646},
        }
        window.follow_app(APP, _composer(APP), (), (LEFT, RIGHT), 0, False, step_state)
        assert window._frame.motion == "cast"
        assert window._step_bar.isVisible()
        assert window._step_progress_pct == "65%"
        assert window._step_bar.toolTip() == "Permit set: Export sheets"
        assert window._step_fill.width() == round(window._step_bar.width() * 65 / 100)

        # Approval waiting outranks running -> ponder pose + count badge
        window.follow_app(APP, _composer(APP), (), (LEFT, RIGHT), 2, False, step_state)
        assert window._frame.motion == "ponder"
        assert window._state_badge.isVisible() and window._state_badge.text() == "2"

        # Back to idle when step finishes and approvals clear
        idle_step = {"surface": "task-file", "task": "t-permit", "dnd": False, "moments": True, "running": None}
        window.follow_app(APP, _composer(APP), (), (LEFT, RIGHT), 0, False, idle_step)
        assert window._frame.motion == "idle"
        assert not window._step_bar.isVisible()

        # Click triggers 900 ms wave one-shot, then returns to state pose
        _transparent, opaque = _sprite_points(window)
        QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=opaque)
        QTest.qWait(window._quiet_click.interval() + 60)
        court.app.processEvents()
        assert window._frame.motion == "wave"
        now[0] += 0.95
        window.refresh()
        assert window._frame.motion == "idle"

        # Tutorial completion triggers 1500 ms present one-shot, then returns to state pose
        window.follow_app(
            APP,
            _composer(APP),
            (),
            (LEFT, RIGHT),
            0,
            False,
            {**idle_step, "tutorial_done": "canvas-intro"},
        )
        assert window._frame.motion == "present"
        now[0] += 1.0
        window.refresh()
        assert window._frame.motion == "present"
        now[0] += 0.6
        window.refresh()
        assert window._frame.motion == "idle"

        # Do Not Disturb hides count badge, step progress bar, live dot, and forces idle pose
        dnd_step = {**step_state, "dnd": True}
        window.follow_app(APP, _composer(APP), (), (LEFT, RIGHT), 4, False, dnd_step)
        assert window._frame.motion == "idle"
        assert not window._state_badge.isVisible()
        assert not window._step_bar.isVisible()
        assert not window._dot_shown()
        window.bbm("wave", 900)
        assert window._frame.motion == "idle"

        # moments=False suppresses poses and one-shots while keeping non-DND dot
        quiet_moments = {**step_state, "dnd": False, "moments": False}
        window.follow_app(APP, _composer(APP), (), (LEFT, RIGHT), 2, False, quiet_moments)
        assert window._frame.motion == "idle"
        window.bbm("present", 1500)
        assert window._frame.motion == "idle"
    finally:
        _close(court)


def test_ag02_collision_stepping_bottom_left_peek_and_walk(tmp_path, monkeypatch):
    """AG-02: y-24, y-48, x-48, bottom-left fallback, peek on form pages, and 900 ms walk on intra-route moves."""
    # With room beside the window he stands outside it, bottom right (the website's place).
    assert place_baboom_beside_composer(APP, RIGHT, sprite_size=(80, 87), composer=_composer(APP)) == _beside(APP)
    # The window reaches the screen's right edge: the composer covers its corner, so he lives above its right end.
    full = Rect(240, 66, RIGHT.right - 240, 900)
    composer = _composer(full)
    dock_row = Rect(full.x + 64, full.y, 268, full.height)   # the open left dock
    home = Rect(composer.right - 80, composer.y - 4 - 87, 80, 87)
    assert place_baboom_beside_composer(full, RIGHT, sprite_size=(80, 87), composer=composer, busy=(dock_row,)) == home
    corner = Rect(full.right - 20 - 80, full.bottom - 16 - 87, 80, 87)

    # 1. Step y-24 when a 20 px control sits at the bottom of home
    low_bar = Rect(home.x, home.bottom - 20, 80, 20)
    spot_24 = place_baboom_beside_composer(full, RIGHT, sprite_size=(80, 87), composer=composer, busy=(dock_row, low_bar))
    assert (spot_24.x, home.y - spot_24.y) == (home.x, 24)

    # 2. Step y-48 when a 30 px control covers both home and y-24
    tall_bar = Rect(home.x, home.bottom - 30, 80, 30)
    spot_48 = place_baboom_beside_composer(full, RIGHT, sprite_size=(80, 87), composer=composer, busy=(dock_row, tall_bar))
    assert (spot_48.x, home.y - spot_48.y) == (home.x, 48)

    # 3. Step x-48 when vertical column blocks (0,0), (0,-24), (0,-48) at home.x
    right_col = Rect(home.right - 20, home.y - 60, 30, 160)
    spot_left48 = place_baboom_beside_composer(full, RIGHT, sprite_size=(80, 87), composer=composer, busy=(dock_row, right_col))
    assert (home.x - spot_left48.x, spot_left48.y) == (48, home.y)

    # 4. The whole right side busy: above the left end of the composer is free
    right_half = Rect(full.x + 500, full.y, full.width - 500, full.height)
    spot_bl, peek_bl = place_baboom_work_area(
        full, RIGHT, sprite_size=(80, 87), composer=composer, busy=(right_half,), surface="docs"
    )
    assert spot_bl == Rect(full.x + 16, composer.y - 4 - 87, 80, 87) and not peek_bl

    # 5. Peek mode: on form pages (docs/settings) when ALL candidates overlap, peek=True; on canvas, peek=False
    full_form = Rect(full.x, full.y, full.width, full.height)
    _spot_canvas, peek_canvas = place_baboom_work_area(
        full, RIGHT, sprite_size=(80, 87), composer=composer, busy=(full_form,), surface="task-file"
    )
    _spot_form, peek_form = place_baboom_work_area(
        full, RIGHT, sprite_size=(80, 87), composer=composer, busy=(full_form,), surface="settings"
    )
    assert peek_canvas is False
    assert peek_form is True

    # 6. Live CompanionWindow: peek tuck/rise on hover + 900 ms walk on intra-route move (skipped on route switch & reduceMotion)
    now = _clock(monkeypatch)
    court = _with_archhub(tmp_path, app_rect=full)
    window = court.window
    try:
        window._greeting = False
        # Route switch to task-file: initial placement does NOT trigger walk
        now[0] = 5.0
        window.follow_app(
            full,
            composer,
            (dock_row,),
            (LEFT, RIGHT),
            0,
            False,
            {"surface": "task-file", "task": "t1", "dnd": False, "moments": True, "running": None},
        )
        assert window._frame.motion == "idle"

        # Intra-route move after route settles (>1 s): walks for 900 ms and faces left when stepping left
        now[0] = 7.0
        window.follow_app(
            full,
            composer,
            (dock_row, right_col),
            (LEFT, RIGHT),
            0,
            False,
            {"surface": "task-file", "task": "t1", "dnd": False, "moments": True, "running": None},
        )
        assert window._frame.motion == "walk"
        assert window._frame.facing_left is True
        now[0] = 8.0
        window.refresh()
        assert window._frame.motion == "idle"

        # Reduced motion skips walk on intra-route move
        now[0] = 10.0
        window.follow_app(
            full,
            composer,
            (),
            (LEFT, RIGHT),
            0,
            False,
            {"surface": "task-file", "task": "t1", "dnd": False, "moments": True, "reduced_motion": True, "running": None},
        )
        assert window._frame.motion == "idle"

        # Route switch to docs with full-form busy controls: peek keeps him whole at his place, faint until hovered.
        now[0] = 12.0
        window.follow_app(
            full,
            composer,
            (full_form,),
            (LEFT, RIGHT),
            0,
            False,
            {"surface": "docs", "task": "", "dnd": False, "moments": True, "reduced_motion": False, "running": None},
        )
        assert window._peek is True
        assert window._frame.motion == "idle", "no walk across screen on route switch"
        assert _stands(window) == corner, "peek never moves him off his place or under the screen edge"
        enter = QEnterEvent(QPoint(10, 10).toPointF(), QPoint(10, 10).toPointF(), QPoint(10, 10).toPointF())
        court.app.sendEvent(window, enter)
        assert _stands(window) == corner
        court.app.sendEvent(window, QEvent(QEvent.Type.Leave))
        assert _stands(window) == corner
    finally:
        _close(court)


def test_maximised_archhub_on_a_settings_page_keeps_baboom_whole_on_the_work_area(tmp_path, monkeypatch):
    """The measured fault (1 Dec 2026): ArchHub maximised on his left monitor (work area -1920,0 1920x1032), a
    busy settings page. BABOOM's window stood at (-1844, 991) 80x102: the figure 1004..1091, 59 of 87 px under
    the taskbar and past the monitor's edge. He must stand whole inside the work area."""
    _clock(monkeypatch)
    work = Rect(-1920, 0, 1920, 1032)
    app_rect = Rect(-1920, 0, 1920, 1032)
    court = _with_archhub(tmp_path, app_rect=app_rect)
    window = court.window
    try:
        window._greeting = False
        window.follow_app(app_rect, _composer(app_rect), (app_rect,), (work, RIGHT), 0, False,
                          {"surface": "settings", "task": "", "dnd": False, "moments": True, "running": None})
        court.app.processEvents()
        assert window._peek is True
        assert _stands(window).contained_by(work), _stands(window)
        frame = window.geometry()
        assert frame.y() + frame.height() <= work.bottom, (frame.y(), frame.height())
    finally:
        _close(court)


def test_ag03_live_state_tooltips_and_window_commands_feed(tmp_path, monkeypatch):
    """AG-03: exact live tooltip strings on the sprite widget across all 5 states + WindowCommands.companionStep."""
    assert baboom_state_tooltip("idle") == "BABOOM: click to talk"
    assert baboom_state_tooltip("listening") == "BABOOM is listening: type in the composer"
    assert baboom_state_tooltip("working", session_title="Tower A", step_title="Tag rooms") == "BABOOM: Tower A is on Tag rooms"
    assert baboom_state_tooltip("needs", needs=3) == "BABOOM: 3 waiting for you, in the Workshop"
    assert baboom_state_tooltip("quiet") == "BABOOM: do not disturb"

    _clock(monkeypatch)
    court = _with_archhub(tmp_path)
    window = court.window
    host_win = QWidget()
    host_win.setGeometry(APP.x, APP.y, APP.width, APP.height)
    host_win.show()
    court.app.processEvents()
    page = QObject()
    view = SimpleNamespace(
        page=lambda: page,
        url=lambda: QUrl("http://127.0.0.1:4321/studio"),
        urlChanged=SimpleNamespace(connect=lambda _f: None),
        mapToGlobal=host_win.mapToGlobal,
        zoomFactor=lambda: 1.0,
    )
    commands = WindowCommands(view, host_win, lambda: None, "http://127.0.0.1:4321")
    follows = CompanionFollows(host_win, view, commands, window)
    try:
        window._greeting = False
        commands.companionHome([280.0, 804.0, 1120.0, 72.0], [])
        commands.companionSees(0, False)
        assert window.toolTip() == "BABOOM: click to talk"

        # Listening via open panel or composer focus
        commands.companionSees(0, True)
        assert window.toolTip() == "BABOOM is listening: type in the composer"
        commands.companionSees(0, False)
        commands.companionStep({"surface": "home", "composerListening": True})
        assert window.toolTip() == "BABOOM is listening: type in the composer"

        # Working via active step
        commands.companionStep({
            "surface": "task-file",
            "composerListening": False,
            "running": {"session": "Tower A", "step": "Tag rooms", "progress": 0.4},
        })
        assert window.toolTip() == "BABOOM: Tower A is on Tag rooms"

        # Needs approval outranks working
        commands.companionSees(3, False)
        assert window.toolTip() == "BABOOM: 3 waiting for you, in the Workshop"

        # Quiet (DND) outranks everything
        commands.companionStep({
            "surface": "task-file",
            "dnd": True,
            "running": {"session": "Tower A", "step": "Tag rooms", "progress": 0.4},
        })
        assert window.toolTip() == "BABOOM: do not disturb"
    finally:
        del follows
        host_win.close()
        _close(court)


def test_ag06_first_visit_greeting_copy_timing_and_dismiss_button(tmp_path, monkeypatch):
    """AG-06: exact design greeting copy, 1.2 s delay, 8 s duration, once per session, and × Dismiss button."""
    params = native.GREETING_NODE["params"]
    assert params["after_ms"] == 1200
    assert params["for_ms"] == 8000
    # The archhub.io BABOOM's bubble, word for word (founder: one BABOOM, same greeting on website and app).
    assert params["text"] == "Looking for a standard or a family? Ask me."

    now = _clock(monkeypatch)
    now[0] = 100.0
    court = _with_archhub(tmp_path)
    window = court.window
    try:
        assert not window._state_bubble.isVisible()
        assert not window._greeting_dismiss.isVisible()

        # Appears at 1.2 s with Dismiss × button
        now[0] = 101.25
        window.refresh()
        assert window._state_bubble.isVisible()
        assert window._state_bubble.text() == html.escape(params["text"])
        assert window._greeting_dismiss.isVisible()
        assert window._greeting_dismiss.accessibleName() == "Dismiss"
        assert window._greeting_dismiss.text() == "×"

        # Clicking × dismisses immediately and never shows again this session
        QTest.mouseClick(window._greeting_dismiss, Qt.MouseButton.LeftButton)
        court.app.processEvents()
        assert not window._state_bubble.isVisible()
        assert not window._greeting_dismiss.isVisible()
        now[0] = 103.0
        window.refresh()
        assert not window._state_bubble.isVisible()
    finally:
        _close(court)


def test_ag04_ag05_ag08_baboom_panel_lives_in_his_own_window(tmp_path, monkeypatch):
    """Founder: nothing of BABOOM inside the app page. A click on him opens his panel in his own desktop window:
    the website's header and first words, three doors, the thread's last six lines and what waits, each button
    handed to ArchHub."""
    _clock(monkeypatch)
    court = _with_archhub(tmp_path)
    window = court.window
    acts = []
    try:
        window._greeting = False
        window.stand_with(court.owner, court.pin, lambda words="": acts.append(("ask", words)),
                          on_panel=lambda do, **fields: acts.append((do, fields)))
        panel_data = {"messages": [{"text": "Message %d" % i, "own": i % 2 == 1} for i in range(1, 9)],
                      "waiting": [{"id": "ap-1", "text": "Publish sheets in Permit set needs your approval.",
                                   "task": "t1", "node": "step-1"}]}
        window.follow_app(APP, _composer(APP), (), (LEFT, RIGHT), 0, False,
                          {"surface": "home", "task": "t1", "dnd": False, "moments": True, "running": None,
                           "panel": panel_data})
        _transparent, opaque = _sprite_points(window)
        QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=opaque)
        QTest.qWait(window._quiet_click.interval() + 80)
        court.app.processEvents()
        panel = window._panel
        assert panel is not None and panel.isVisible(), "a click opens his panel"
        assert panel.isWindow() and panel.parent() is window, "in his own desktop window, not the ArchHub page"
        assert acts == [], "opening his panel hands nothing to ArchHub"
        assert window._listening is True, "his ground listens while the panel is open"
        texts = [label.text() for label in panel.log.findChildren(QLabel)]
        assert texts[:2] == [native.GREETING_NODE["params"]["welcome"], native.GREETING_NODE["params"]["welcome_ar"]]
        assert texts[0] == "Welcome! Ask me about ArchHub Canvas, workflows, or BIM standards.", "the website's words"
        assert texts[2:8] == ["Message %d" % i for i in range(3, 9)], "the thread's last six lines"
        assert texts[8] == "Publish sheets in Permit set needs your approval."
        labels = [b.accessibleName() for b in panel.findChildren(QToolButton)]
        assert labels[:4] == ["Close BABOOM", "Ask BABOOM", "Give BABOOM a task", "Teach me this page"]
        stood, box = _stands(window), panel.geometry()
        assert box.bottom() < stood.y and box.right() == stood.right - 1, "above him, right edges aligned"

        panel.teach.click()
        assert panel.tip.isVisible() and panel.tip.text() == native.baboom_panel_tip("home")
        panel.ask.click()
        panel.work.click()
        approve = next(b for b in panel.findChildren(QToolButton) if b.accessibleName() == "Approve")
        approve.click()
        assert acts == [("ask", ""), ("work", {}), ("approve", {"approval_id": "ap-1"})]
        show = next(b for b in panel.findChildren(QToolButton) if b.accessibleName() == "Show")
        show.click()
        court.app.processEvents()
        assert acts[-1] == ("task", {"task_id": "t1", "node_id": "step-1"})
        assert not panel.isVisible() and window._listening is False, "Show closes the panel"

        # A menu line with words still points ArchHub's composer at him; a second click closes the panel.
        window._open_interaction("remember: ")
        assert acts[-1] == ("ask", "remember: ")
        window.open_panel()
        assert panel.isVisible()
        window._open_interaction()
        assert not panel.isVisible()
    finally:
        _close(court)


def test_the_page_feeds_his_panel_and_answers_its_buttons():
    """COMPANION_BRIDGE (in the page): the panel's lines and reviews go to his window; its buttons come back."""
    import subprocess

    repo_root = Path(__file__).resolve().parents[2]
    node_harness = f"""
import {{ JSDOM }} from 'jsdom';
const dom = new JSDOM(`<!doctype html><html><body>
  <div class="dock left"></div>
  <div data-screen="home">
    <form data-design="composer.surface">
      <span class="recipient-name">@BABOOM</span>
      <button type="button" data-design="composer.to" aria-pressed="false">Session</button>
      <textarea data-design="composer.msg" placeholder="Ask for anything"></textarea>
    </form>
  </div>
  <div id="mount"></div>
</body></html>`, {{ url: 'http://127.0.0.1:4321/studio', pretendToBeVisual: true }});

const {{ window }} = dom;
window.ResizeObserver = class {{ observe() {{}} disconnect() {{}} }};
window.requestAnimationFrame = cb => {{ cb(); return 1; }};
window.cancelAnimationFrame = () => {{}};
if (!window.document.elementsFromPoint) window.document.elementsFromPoint = () => [];
Object.defineProperty(window, 'innerWidth', {{ value: 900, configurable: true }});
Object.defineProperty(window, 'innerHeight', {{ value: 700, configurable: true }});
Object.assign(globalThis, {{
  window,
  document: window.document,
  innerWidth: 900,
  innerHeight: 700,
  HTMLElement: window.HTMLElement,
  MutationObserver: window.MutationObserver,
  ResizeObserver: window.ResizeObserver,
  requestAnimationFrame: window.requestAnimationFrame,
  cancelAnimationFrame: window.cancelAnimationFrame,
  CustomEvent: window.CustomEvent,
  Event: window.Event,
  KeyboardEvent: window.KeyboardEvent,
}});

const composerForm = document.querySelector('[data-design="composer.surface"]');
const composerTa = document.querySelector('[data-design="composer.msg"]');
for (const el of [composerForm, composerTa]) {{
  Object.defineProperty(el, 'offsetParent', {{ get: () => document.body }});
  el.getBoundingClientRect = () => ({{ left: 540, top: 620, right: 876, bottom: 684, width: 336, height: 64 }});
}}

window.__approved = [];
window.__shown = [];
window.__scopeClicked = 0;
document.querySelector('[data-design="composer.to"]').addEventListener('click', function() {{
  window.__scopeClicked++;
  this.setAttribute('aria-pressed', 'true');
}});

const listeners = new Set();
window.__state = {{
  desktopView: {{ route: 'home', task: '', homeThread: 't1' }},
  graph: {{ id: 'g1', name: 'Permit workflow', nodes: [{{ id: 'n1', title: 'Export IFC', status: 'Running', progress: 0.72 }}] }},
  tasks: [{{
    id: 't1',
    title: 'Permit set',
    sessionOpen: true,
    status: 'WIP',
    workflow: [{{ id: 'step-1', title: 'Publish sheets' }}],
    messages: Array.from({{ length: 8 }}, (_, i) => ({{ id: 'm' + (i + 1), who: i % 2 ? 'BABOOM' : 'You', text: 'Message ' + (i + 1) }})),
  }}],
  approvals: [{{ id: 'ap-1', status: 'pending', work: 't1', nodeId: 'step-1', title: 'Fallback title' }}],
  settings: [],
}};
window.executeAction = (id, a, b) => {{
  if (id === 'ui.state') return a(b);
  if (id === 'ui.select') return a();
  return undefined;
}};
window.ArchHubAPI = {{
  executeAction: window.executeAction,
  getSnapshot: () => window.__state,
  subscribe: fn => {{ listeners.add(fn); return () => listeners.delete(fn); }},
  approve: async id => {{ window.__approved.push(id); return {{ ok: true }}; }},
  listTasks: async () => window.__state.tasks,
}};
// Home's own rows: t1 is held by ap-1 (its card), t2 is a task in review (Needs you, no review card).
window.UI = {{ api: window.ArchHubAPI, homeRows: () => {{
  const rows = [{{ id: 't1', title: 'Permit set' }}, {{ id: 't2', title: 'Facade sheet set' }}, {{ id: 't3', title: 'Done work' }}];
  return {{ sessionRows: rows, heldRuns: window.__state.approvals, shown: () => true, needs: r => r.id !== 't3', heldOf: r => r.id === 't1' ? {{ id: 'ap-1' }} : undefined }};
}} }};
window.__opened = 0;
window.__bridgeSteps = [];
{{
  const channel = {{ objects: {{ desktopWindow: {{
    companionHome() {{}},
    companionSees() {{}},
    companionStep(d) {{ window.__bridgeSteps.push(d); }},
    companionOpen() {{ window.__opened++; }},
  }} }} }};
  {COMPANION_BRIDGE}
}}
await new Promise(resolve => setTimeout(resolve, 10));
const step = window.__bridgeSteps.at(-1);
window.ARCHHUB_BABOOM_OPEN();
window.dispatchEvent(new window.CustomEvent('archhub:baboom-approve', {{ detail: {{ id: 'ap-1' }} }}));
await new Promise(resolve => setTimeout(resolve, 10));
console.log('RESULT_JSON:' + JSON.stringify({{
  panel: step.panel, running: step.running, opened: window.__opened, approved: window.__approved,
  inPage: !!document.querySelector('[aria-label="BABOOM companion"]'),
}}));
process.exit(0);
"""
    proc = subprocess.run(
        ["node", "--max-old-space-size=512", "--input-type=module", "-"],
        input=node_harness,
        text=True,
        encoding="utf-8",
        capture_output=True,
        cwd=str(repo_root),
        timeout=30,
    )
    assert proc.returncode == 0, f"node failed ({proc.returncode}):\n{proc.stderr}\n{proc.stdout}"
    marker = next(line for line in proc.stdout.splitlines() if line.startswith("RESULT_JSON:"))
    data = json.loads(marker.removeprefix("RESULT_JSON:"))
    # The thread's last six lines (own ones marked) and the review that waits, for his own window.
    assert [row["text"] for row in data["panel"]["messages"]] == [f"Message {i}" for i in range(3, 9)]
    assert [row["own"] for row in data["panel"]["messages"][:2]] == [True, False]
    assert data["panel"]["waiting"] == [{"id": "ap-1", "text": "Publish sheets in Permit set needs your approval.",
                                         "task": "t1", "node": "step-1"},
                                        {"id": "t2", "text": "Facade sheet set needs you.", "task": "t2", "node": "",
                                         "approve": False}], "every row his badge counts has a card"
    assert data["running"] == {"session": "Permit set", "step": "Export IFC", "progress": 0.72}
    assert data["opened"] == 1, "a page's BABOOM control opens his panel in his window"
    assert data["approved"] == ["ap-1"], "his Approve is the page's own approve"
    assert data["inPage"] is False, "nothing of BABOOM in the page"
    # The app keeps only plain, bounded panel data; ids it cannot hand back are dropped.
    from nodelang.window_commands import _panel
    kept = _panel({"messages": [{"text": "x" * 900, "own": "yes"}], "waiting": [{"id": "bad id!", "text": "t"}]})
    assert kept == {"messages": [{"text": "x" * 400, "own": False}], "waiting": []}
