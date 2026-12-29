"""An idle Workshop reads nothing: 2026-12-29 the installed app spent a core re-reading 874 waiting messages and
their ~80,000 receipts every second, because a waiting message counted as progress on every tick."""
import os
import time
from hashlib import sha256
from types import SimpleNamespace

import psutil
import pytest

from nodelang import workshop_mailbox as mb


@pytest.fixture
def database(tmp_path):
    path = tmp_path / 'messages.sqlite3'
    with mb.application_history(database=path):
        pass
    return path


class Doors:
    def __init__(self):
        self.pushed = []

    def inject(self, target, text, *, message_id, **_):
        self.pushed.append((target['id'], message_id))
        return {'status': 'injected', 'dispatch_attempted': True}


def declare(database, session, role):
    process = psutil.Process(os.getpid())
    peer = SimpleNamespace(pid=process.pid, created_at=process.create_time(), cwd=os.getcwd())
    return mb.call('declare', {'task': 'Idle reads', 'paths': [os.getcwd()], 'status': 'working',
                               'request_id': 'unassigned', 'role': role}, {'threadId': session},
                   database=database, peer=peer)


def post(history, count, target, key):
    history._db.execute("CREATE TABLE IF NOT EXISTS workshop_waiting(message_id TEXT PRIMARY KEY, target TEXT NOT NULL)")
    ids = []
    with history._transaction(write=True):
        for number in range(count):
            row = history.append(mb.ROOM, author='Writer [writer]', content='To %s:\nnote %d' % (target, number),
                                 category=mb.CATEGORY, idempotency_key='%s-%d' % (key, number))
            history._db.execute('INSERT INTO workshop_waiting VALUES(?,?)', (row['id'], target))
            ids.append(row['id'])
    return ids


def counting(monkeypatch):
    read = []
    real = mb.delivery_events
    monkeypatch.setattr(mb, 'delivery_events', lambda history, message: (read.append(message['id']), real(history, message))[1])
    return read


def test_idle_ticks_over_a_thousand_waiting_messages_read_none_of_them(database, monkeypatch):
    with mb.application_history(database=database) as history:
        ids = post(history, 1200, 'coordinator', 'backlog')
        worker = mb.WorkshopInjection(None, Doors())
        now = time.time()
        for _ in range(12):   # the start-up read of the room is 128 rows a tick
            worker._tick(history, now)
        read = counting(monkeypatch)
        probes, real = [], mb.read_declarations
        monkeypatch.setattr(mb, 'read_declarations', lambda *a, **k: (probes.append(1), real(*a, **k))[1])
        for second in range(1, 9):   # no watcher pass due
            worker._tick(history, now + second)
        assert read == [] and probes == []
        worker._tick(history, now + 11)   # the watcher's pass: the roster, not the waiting mail
        assert read == [] and len(probes) == 1
        new = post(history, 1, 'coordinator', 'later')
        worker._tick(history, now + 12)
        assert set(read) == set(new)   # only the note that is new
        read.clear()
        worker._tick(history, now + 13)   # its addressed/attempt rows, if any, are its own
        assert set(read) <= set(new)
        read.clear()
        history.append(mb.ROOM, author='Writer [writer]', content='a room note', category=mb.CATEGORY,
                       reply_to=ids[5], idempotency_key='reply-to-one')
        worker._tick(history, now + 14)
        assert set(read) == {ids[5]}   # a row answering it makes that one message worth reading again


def test_an_absent_agent_returning_gets_its_waiting_mail_in_order(database):
    doors = Doors()
    with mb.application_history(database=database) as history:
        ids = post(history, 3, 'coordinator', 'held')
        worker = mb.WorkshopInjection(None, doors)
        now = time.time()
        for second in range(4):
            worker._tick(history, now + second)
        assert doors.pushed == []
    declare(database, 'returner', 'coordinator')
    with mb.application_history(database=database) as history:
        for second in range(4, 9):   # before the next watcher pass is due
            worker._tick(history, now + second)
    assert doors.pushed == [('returner', message + ':initial') for message in reversed(ids)]


# 2026-12-29 notice flood: every new app connection was handed each old "To <app>:" note, then each silence was told
# to the coordinator on its own.
@pytest.mark.parametrize('target,handed', [
    ('codex', 0), ('Codex, session-%s' % sha256(b'returner').hexdigest()[:12], 1)])
def test_an_old_note_to_the_app_is_not_a_new_sessions_mail_unless_it_names_it(database, target, handed):
    doors = Doors()
    with mb.application_history(database=database) as history:
        post(history, 1, target, 'old')
    declare(database, 'returner', 'builder:x')
    with mb.application_history(database=database) as history:
        worker = mb.WorkshopInjection(None, doors)
        for second in range(4):
            worker._tick(history, time.time() + second)
    assert len(doors.pushed) == handed


@pytest.mark.parametrize('closed,notices', [(False, 1), (True, 0)])
def test_many_unanswered_notes_to_one_session_are_one_notice_and_none_once_it_closed(database, closed, notices):
    silent = {'current': not closed, 'runtime': 'archhub', 'session': 'silent', 'native_session_id': 'n-silent',
              'agent': 'Agent'}
    with mb.application_history(database=database) as history:
        for row in [history.append(mb.ROOM, author='Writer [writer]', content='To Agent:\nquestion %d?' % number,
                                   category=mb.CATEGORY, idempotency_key='ask-%d' % number) for number in range(15)]:
            with history._transaction(write=True):
                for event in ('addressed', 'attempt'):
                    mb._delivery_receipt(history, row, {'session': 'silent', 'agent': 'Agent'}, event,
                                         runtime='archhub', native_session_id='n-silent')
        worker = mb.WorkshopInjection(None, Doors())
        for pass_number in range(20):
            worker._watched_at = -1e9
            worker._watch(history, time.time() + 500 + pass_number, [silent])
        found = [row[0] for row in history._db.execute(
            "SELECT content FROM messages WHERE idempotency_key LIKE 'workshop-escalation:%'")]
    assert len(found) == notices
    assert not notices or '14 more message(s)' in found[0]


# 2026-12-29: after every start the installed app read the whole room again, 128 notes a second (28,409 notes, 52 s of
# processor time over four minutes, nothing written).
def test_a_restarted_watcher_goes_on_where_it_stopped_and_hands_over_what_arrived_meanwhile(database):
    from datetime import datetime, timedelta, timezone
    old = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    with mb.application_history(database=database) as history:
        for number in range(400):
            history.append(mb.ROOM, author='Writer [writer]', content='a room note %d' % number, category=mb.CATEGORY,
                           idempotency_key='past-%d' % number)
        first = mb.WorkshopInjection(None, Doors())
        for second in range(5):
            first._tick(history, time.time() + second)
        stopped = first._cursor
        assert stopped == history._db.execute('SELECT max(sequence) FROM messages').fetchone()[0]
        for trigger, in history._db.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='messages'").fetchall():
            history._db.execute('DROP TRIGGER "%s"' % trigger)   # the room refuses edits; the fixture ages its notes
        history._db.execute('UPDATE messages SET created_at=?', (old,))
    declare(database, 'returner', 'coordinator')
    doors = Doors()
    with mb.application_history(database=database) as history:
        note = history.append(mb.ROOM, author='Writer [writer]', content='To coordinator:\nwhile it was closed',
                              category=mb.CATEGORY, idempotency_key='meanwhile')
        again = mb.WorkshopInjection(None, doors)
        again._tick(history, time.time())
        assert again._cursor == note['sequence'] > stopped   # one pass, not four
    assert [message for _agent, message in doors.pushed] == [note['id'] + ':initial']


def test_a_restarted_watcher_reads_again_every_note_recent_enough_to_be_handed_over(database):
    with mb.application_history(database=database) as history:
        ids = post(history, 200, 'coordinator', 'recent')
        history._db.execute('DELETE FROM workshop_waiting')
        first = mb.WorkshopInjection(None, Doors())
        for second in range(4):
            first._tick(history, time.time() + second)
        again = mb.WorkshopInjection(None, Doors())
        for second in range(4):
            again._tick(history, time.time() + second)
        assert set(ids) <= set(again._pending)
