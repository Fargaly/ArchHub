"""BABOOM's right-click menu and panel against the design (archhub-directions app.js pet ctxMenu, petTalk panel).

QA on build 81342e1: the menu was the retired graph menu (Brain, Graph, Work, Agents, Hosts, Know, ...), the
panel door read "Give BAB...M a task", and Home's "2 need you" showed no card in the panel. Real offscreen Qt.
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QPoint
from PyQt6.QtGui import QContextMenuEvent
from PyQt6.QtWidgets import QLabel, QMenu, QToolButton

from test_baboom_stays_with_archhub import APP, LEFT, RIGHT, _clock, _close, _composer, _with_archhub

DESIGN_MENU = ["BABOOM", "Message an agent\tCtrl J", "", "Home", "Workshop", "Canvas", "Automate", "Docs", "",
               "Approvals waiting (1)", "Run this task", "", "Stay where I put you", "Do not disturb", "BABOOM settings"]
WAITING = [{"id": "ap-1", "text": "Send to client in Export issue package needs your approval.", "task": "t1",
            "node": "step-1", "approve": True},
           {"id": "t2", "text": "Facade sheet set needs you.", "task": "t2", "node": "", "approve": False}]


def _standing(tmp_path, monkeypatch):
    _clock(monkeypatch)
    court = _with_archhub(tmp_path)
    acts = []
    court.window._greeting = False
    court.window.stand_with(court.owner, court.pin, lambda words="": acts.append(("ask", {"words": words})),
                            on_panel=lambda do, **fields: acts.append((do, fields)))
    court.window.follow_app(APP, _composer(APP), (), (LEFT, RIGHT), 2, False,
                            {"surface": "home", "task": "t1", "dnd": False, "moments": True, "running": None,
                             "panel": {"messages": [], "waiting": WAITING}})
    return court, acts


def _menu_rows(window, monkeypatch):
    seen = {}

    def capture(menu, _point):
        seen["menu"] = menu
    monkeypatch.setattr(QMenu, "exec", capture)
    window.contextMenuEvent(QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(), QPoint()))
    return seen["menu"], [a.text() for a in seen["menu"].actions()]


def test_the_right_click_menu_is_the_design_menu_and_every_row_acts(tmp_path, monkeypatch):
    court, acts = _standing(tmp_path, monkeypatch)
    window = court.window
    try:
        menu, rows = _menu_rows(window, monkeypatch)
        assert rows == DESIGN_MENU
        by = {a.text(): a for a in menu.actions()}
        for label in ("Message an agent\tCtrl J", "Home", "Workshop", "Canvas", "Automate", "Docs",
                      "Approvals waiting (1)", "Run this task", "BABOOM settings"):
            by[label].trigger()
        assert acts == [("ask", {"words": ""}), ("go", {"where": "home"}), ("go", {"where": "workshop"}),
                        ("go", {"where": "canvas"}), ("go", {"where": "automate"}), ("go", {"where": "docs"}),
                        ("task", {"task_id": "t1", "node_id": "step-1"}), ("go", {"where": "run"}),
                        ("go", {"where": "settings"})]
        by["Stay where I put you"].trigger()
        assert window._stay_put is True and court.pin.read()["stay_put"] is True
        by["Do not disturb"].trigger()
        assert window._dnd is True and acts[-1] == ("go", {"where": "dnd-on"})
        _menu, rows = _menu_rows(window, monkeypatch)
        assert "Follow my screen" in rows and "Turn off do not disturb" in rows
    finally:
        _close(court)


def test_panel_doors_keep_their_whole_label_and_every_need_has_a_card(tmp_path, monkeypatch):
    court, acts = _standing(tmp_path, monkeypatch)
    try:
        court.window.open_panel()
        court.app.processEvents()
        panel = court.window._panel
        for door in (panel.ask, panel.work, panel.teach):
            assert door.width() >= door.sizeHint().width(), door.text() + " is squeezed (Qt elides it)"
        assert panel.width() >= 380
        texts = [label.text() for label in panel.log.findChildren(QLabel)]
        assert WAITING[0]["text"] in texts and WAITING[1]["text"] in texts
        buttons = [b.accessibleName() for b in panel.log.findChildren(QToolButton)]
        assert buttons == ["Approve", "Show", "Show"], "a review: Approve and Show; other work that needs him: Show"
        next(b for b in panel.log.findChildren(QToolButton) if b.accessibleName() == "Approve").click()
        assert acts[-1] == ("approve", {"approval_id": "ap-1"})
    finally:
        _close(court)


def test_the_companion_door_admits_only_the_menu_places(tmp_path):
    from nodelang.baboom_companion_process import COMPANION_PLACES, CompanionLink
    told = []
    link = CompanionLink(tmp_path, tmp_path, "http://127.0.0.1:9", ui=told.append)
    for where in COMPANION_PLACES:
        assert link.answer({"op": "ui", "do": "go", "where": where}) == {"ok": True}
    assert [row["where"] for row in told] == list(COMPANION_PLACES)
    with pytest.raises(ValueError):
        link.answer({"op": "ui", "do": "go", "where": "javascript:alert(1)"})
