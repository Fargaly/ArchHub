"""BABOOM is a companion, not a notifier: he moves with agent work but speaks only when it helps the founder.

Founder, 2026-12-08: "مش بانيينه عدل ككومبانيون عاملينه كانه حاجة ... مالهاش لازمة بتدي نوتفيكيشنز" (you made it a
useless thing that gives notifications). He speaks for blocked work the founder must see and for a finished task the
founder asked for; every other agent event is a silent pose.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

import pytest

from nodelang import baboom_reactions
from nodelang.baboom_work_presence import baboom_work_presence


def _seed_reaction(tmp_path, kind):
    environment = {'ARCHHUB_TEST_STATE_DIR': str(tmp_path / 'state')}
    folder = tmp_path / 'state' / 'workshop'
    folder.mkdir(parents=True)
    with sqlite3.connect(folder / 'messages.sqlite3') as db:
        db.execute('CREATE TABLE workshop_activity(sequence INTEGER PRIMARY KEY, at TEXT, action TEXT, detail TEXT)')
        db.execute("INSERT INTO workshop_activity(at, action, detail) VALUES(?, 'baboom.reaction', ?)",
                   (datetime.now(timezone.utc).isoformat(), json.dumps({'reaction': kind})))
    return environment


@pytest.mark.parametrize('kind', ['thinking', 'editing', 'testing', 'success', 'error'])
def test_routine_agent_events_are_a_silent_pose(tmp_path, kind):
    shown = baboom_reactions.latest(environment=_seed_reaction(tmp_path, kind))
    assert shown is not None and shown.state == kind, 'he still reacts: the pose follows the agent'
    assert shown.motion == baboom_reactions.REACTIONS[kind][0]
    assert shown.bubble == '', 'no words for routine agent activity'


def test_an_agent_waiting_for_his_decision_speaks(tmp_path):
    shown = baboom_reactions.latest(environment=_seed_reaction(tmp_path, 'waiting'))
    assert shown.bubble == 'An agent is waiting for your decision.'
    assert shown.badge is True


def _row(status, created_by, **extra):
    return {'id': 't1', 'title': 'Rename the sheets', 'status': status, 'created_by': created_by,
            'updated_at': datetime.now(timezone.utc).isoformat(), **extra}


@pytest.mark.parametrize('created_by', ['founder', 'Codex lane'])
def test_running_work_never_speaks(created_by):
    shown = baboom_work_presence([_row('WIP', created_by)])
    assert shown.state == 'thinking' and shown.task_name == 'Rename the sheets'
    assert shown.bubble == ''


def test_an_agents_own_finished_task_is_not_announced():
    assert baboom_work_presence([_row('DONE', 'Codex lane', result='shipped')]).state == 'idle'
    assert baboom_work_presence([_row('DONE', 'Codex lane', result='failed: the sheet')]).state == 'idle'


@pytest.mark.parametrize('extra', [{'created_by': 'founder'}, {'created_by': 'You'},
                                   {'created_by': 'Codex lane', 'purpose': 'REQ-0123456789'}])
def test_a_task_he_asked_for_reports_when_it_finishes(extra):
    row = {**_row('DONE', ''), **extra, 'result': '42 sheets renamed'}
    shown = baboom_work_presence([row])
    assert shown.state == 'done' and shown.bubble == '42 sheets renamed'
    failed = baboom_work_presence([{**row, 'result': 'failed: Revit did not answer'}])
    assert failed.state == 'error' and 'Revit did not answer' in failed.bubble


def test_blocked_work_speaks_whoever_made_it():
    shown = baboom_work_presence([_row('IN REVIEW', 'Codex lane')])
    assert shown.state == 'needs-you' and shown.badge is True
    assert shown.bubble == 'Rename the sheets'
