"""2026-12-23: the app sat near 89% of a core and each idle connector burned seconds of CPU a poll, because the
Workshop store (27,000 declarations, 36,000 receipts) was read again and again. The answers stay the same; these
count reads, rebuilds and questions, never wall time."""
import json
import marshal
import os
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import psutil
import pytest

from nodelang import agent_declarations as ad
from nodelang import workshop_mailbox as mb
from nodelang import workshop_tasks as wt

CONTEXT = {'threadId': 'live-speed'}


@pytest.fixture(autouse=True)
def fresh_caches(monkeypatch):
    for name, value in (('_BUILT', {}), ('_RECORDS', {}), ('_ROUTED', {}), ('_SHARED', (None, None, None)),
                        ('_LAST_ENTRIES', (None, None))):
        monkeypatch.setattr(mb, name, value)
    monkeypatch.setattr(ad, '_VERDICTS', {})


def _declare(context=CONTEXT, **names):
    return mb.call('declare', {'task': 'live speed', 'paths': [str(Path.cwd())], 'status': 'working',
                               'request_id': 'F419', **names}, context)['declaration']


def _record(index, **changes):
    """A declared row of an ended program, as the store keeps thousands of them."""
    return {'root': 'room:declaration:%064x' % index, 'agent': 'Claude Code / proj / session-%012x' % index,
            'session': 'agent:session:%064x' % index, 'task': 'task', 'request_id': 'req-%d' % index, 'paths': ['c:/x'],
            'status': 'working', 'project': '', 'cwd': 'c:/x', 'runtime': 'claude', 'app': 'claude',
            'native_session_id': 'native-%d' % index, 'pid': 10_000_000 + index, 'created_at': 1.0, 'native_process': None,
            'version': 1, 'updated_at': datetime.now(timezone.utc).isoformat(), **changes}


def _put(db, *rows):
    db.executemany('INSERT INTO workshop_declarations VALUES(?,?)', [(row['root'], json.dumps(row)) for row in rows])


def _identity(row):
    return {'sender_key': row['session'], 'sender_label': row['agent'], 'sender': row['agent'] + ' [' + row['session'] + ']'}


def _post(history, content, key, author='Other agent', **values):
    return history.append(mb.ROOM, author=author, content=content, category=mb.CATEGORY, idempotency_key=key, **values)


@contextmanager
def _statements(db):
    seen = []
    db.set_trace_callback(seen.append)
    try:
        yield seen
    finally:
        db.set_trace_callback(None)


def _table_reads(statements):
    """Every read of declaration records: the whole table, or only the changed rows through the change log."""
    return [text for text in statements if 'record FROM workshop_declarations' in text]


@contextmanager
def _rebuilt(monkeypatch):
    """The number of whole rows rebuilt from the kept bytes."""
    built = []
    with monkeypatch.context() as patch:
        patch.setattr(mb, 'marshal', SimpleNamespace(dumps=marshal.dumps,
                                                     loads=lambda blob: built.append(1) or marshal.loads(blob)))
        yield built


def test_a_posted_message_does_not_make_a_watcher_read_the_declarations_again():
    mine = _declare()
    watch = mb.store_watch(5)
    try:
        with mb.application_history() as other:
            assert [row['session'] for row in watch.declarations()] == [mine['session']]
            _post(other, 'To Nobody Here:\nhello', 'post')
            with _statements(watch._db) as seen:
                assert [row['session'] for row in watch.declarations()] == [mine['session']]
            assert _table_reads(seen) == []
            other._db.execute("UPDATE workshop_declarations SET record=json_set(record,'$.title','Renamed')")
            with _statements(watch._db) as seen:
                assert [row['title'] for row in watch.declarations()] == ['Renamed']   # another writer is still seen
            assert len(_table_reads(seen)) == 1
    finally:
        watch.close()


def test_a_one_shot_poll_reads_the_declarations_once():
    mine = _declare()
    with mb.application_history() as history:
        note = _post(history, 'To ' + mine['agent'] + ':\nplease look', 'note')
        mb._RECORDS.clear()   # a hook is a new process
        with _statements(history._db) as seen:
            page = mb._pending(history, _identity(mine), mine['runtime'])
        assert [row['id'] for row in page['pending']] == [note['id']]
        assert len(_table_reads(seen)) == 1
        history._db.execute('BEGIN')   # a caller's own transaction gives the same page
        try:
            assert mb._pending(history, _identity(mine), mine['runtime']) == page
        finally:
            history._db.execute('ROLLBACK')


def test_one_sessions_row_asks_only_about_that_session_and_the_holders_of_its_role(monkeypatch):
    mine = _declare(role='builder:one', display_name='New Holder')
    with mb.application_history() as history:
        _put(history._db, _record(1, role='builder:one', display_name='Old Holder'), _record(2, role='builder:two'),
             *(_record(index) for index in range(3, 40)))
        everyone = mb.read_declarations(history._db, include_archived=True)
        asked, real = [], mb._session_alive
        monkeypatch.setattr(mb, '_session_alive', lambda meta: asked.append(meta['session']) or real(meta))
        for session in (mine['session'], 'agent:session:%064x' % 1, 'agent:session:%064x' % 7, 'agent:session:none'):
            for archived in (True, False):
                asked.clear()
                assert mb.read_declarations(history._db, include_archived=archived, session=session) == [
                    row for row in everyone if row['session'] == session and (archived or row['current'])]
                assert len(asked) <= 2
        assert 'old holder' in [name.casefold() for name in mb.read_declarations(
            history._db, session=mine['session'])[0]['aliases']]   # the role's names still follow its holder


def test_own_declaration_comes_from_the_list_in_hand_and_a_missing_row_from_the_table():
    mine = _declare()
    with mb.application_history() as history:
        known = mb._Known(mb.read_declarations(history._db, include_archived=True))
        with _statements(history._db) as seen:
            assert mb._declaration(history, _identity(mine), known=known) is known[0]
            assert mb._declaration(history, _identity(mine), known=list(known)) is known[0]
        assert _table_reads(seen) == []
        assert mb._declaration(history, _identity(mine)) == known[0]
        late = _record(9)
        _put(history._db, late)
        assert mb._declaration(history, _identity(late), known=known) == late
        nobody = {'sender_key': 'agent:session:none', 'sender_label': 'Nobody'}
        assert mb._declaration(history, nobody, 'claude', known=known) == {
            'runtime': 'claude', 'session': 'agent:session:none', 'agent': 'Nobody'}


def _idle_worker(history):
    worker = mb.WorkshopInjection(None, None)
    worker._watched_at = time.time()   # the stall watcher's own pass is not due
    worker._tick(history, time.time())
    return worker


def test_a_reply_costs_the_tick_no_declaration_scan_and_is_recorded_as_answered():
    asker, answerer = _declare(), _declare({'threadId': 'answerer'})
    with mb.application_history() as history:
        note = _post(history, 'To ' + answerer['agent'] + ':\nready?', 'question', _identity(asker)['sender'])
        worker = _idle_worker(history)
        _post(history, 'To ' + asker['agent'] + ':\nyes', 'answer', _identity(answerer)['sender'],
              reply_to=note['id'], reply_principal=_identity(answerer)['sender'])
        with _statements(history._db) as seen:
            worker._tick(history, time.time())
        assert _table_reads(seen) == []
        assert any('answered' in events for events in mb.delivery_events(history, note).values())


def test_a_composer_answer_does_not_keep_every_tick_a_full_pass(monkeypatch):
    mine = _declare()
    with mb.application_history() as history:
        asked = _post(history, 'To Router:\nwhat is next?', 'composer-question', 'Ahmed')
        worker = _idle_worker(history)
        answer = _post(history, 'To ' + mine['agent'] + ':\nthe roof', 'composer-answer', 'some-model',
                       reply_to=asked['id'], reply_principal='some-model')
        worker._tick(history, time.time())
        assert any('addressed' in events for events in mb.delivery_events(history, answer).values())   # still its own note
        for _ in range(2):   # its own delivery settles
            worker._tick(history, time.time())
        passes, real = [], mb.read_declarations
        monkeypatch.setattr(mb, 'read_declarations', lambda *a, **k: passes.append(1) or real(*a, **k))
        for _ in range(5):
            worker._tick(history, time.time())
        assert passes == []


def _steps(history, call):
    count = [0]

    def step():
        count[0] += 1
    history._db.set_progress_handler(step, 100)
    try:
        return call(), count[0]
    finally:
        history._db.set_progress_handler(None, 0)


def test_a_poll_reads_only_new_receipts_and_a_late_receipt_still_delivers_its_note():
    mine = _declare()
    with mb.application_history() as history:
        db = history._db
        start = db.execute('SELECT last_sequence FROM conversations WHERE id=?', (mb.ROOM,)).fetchone()[0]
        db.execute('BEGIN IMMEDIATE')
        row = "INSERT INTO messages VALUES(?,?,?,?,?,?,'[]','[]','[]',?,'2026-11-18T00:00:00+00:00',?,1)"
        for n in range(3000):
            db.execute(row, ('n%d' % n, mb.ROOM, start + 2 * n + 1, 'Other agent', 'To Somebody Else:\nx', mb.CATEGORY,
                             None, 'n%d' % n))
            db.execute(row, ('r%d' % n, mb.ROOM, start + 2 * n + 2, mb.DELIVERY_AUTHOR, json.dumps(
                {'recipient': 'agent:session:other', 'label': 'x', 'event': 'addressed'}), mb.DELIVERY_CATEGORY,
                'n%d' % n, mb.DELIVERY_PREFIX + str(n)))
        db.execute('UPDATE conversations SET last_sequence=? WHERE id=?', (start + 6000, mb.ROOM))
        db.execute('COMMIT')

        def poll():
            return [message['id'] for message in mb._pending(history, _identity(mine), mine['runtime'])['pending']]
        aliased = _post(history, 'To The Night Desk:\nfor whoever holds it', 'aliased')
        found, cold = _steps(history, poll)
        assert found == []   # its To line names nobody declared
        found, warm = _steps(history, poll)
        assert found == [] and warm * 20 < cold   # neither the notes nor the receipts are walked again
        mb._delivery_receipt(history, aliased, {'session': mine['session'], 'agent': mine['agent']}, 'addressed',
                             runtime=mine['runtime'], native_session_id=mine['native_session_id'])
        assert poll() == [aliased['id']]          # routed after the note was already polled
        assert poll() == [aliased['id']]          # and kept until it is handed over
        mb._ROUTED.clear()
        assert poll() == [aliased['id']]          # a new process finds the same page
        direct = _post(history, 'To ' + mine['agent'] + ':\nsecond', 'direct')
        assert poll() == [aliased['id'], direct['id']]
        mb._delivery_receipt(history, aliased, {'session': mine['session'], 'agent': mine['agent']}, 'delivered')
        assert poll() == [direct['id']]


def test_a_new_declaration_key_of_the_same_agent_matches_older_receipts_again():
    mine = _declare()
    with mb.application_history() as history:
        sibling = _record(77, runtime=mine['runtime'], app=mine['app'], native_session_id=mine['native_session_id'],
                          pid=os.getpid(), created_at=psutil.Process().create_time())
        note = _post(history, 'To The Night Desk:\nolder key', 'older')
        mb._delivery_receipt(history, note, {'session': sibling['session'], 'agent': 'x'}, 'addressed')

        def poll():
            return [message['id'] for message in mb._pending(history, _identity(mine), mine['runtime'])['pending']]
        assert poll() == []
        _put(history._db, sibling)   # that key now belongs to this agent's native session
        assert poll() == [note['id']]


def test_claiming_a_delivery_rebuilds_no_declaration_rows(monkeypatch):
    mine = _declare()
    with mb.application_history() as history:
        _put(history._db, *(_record(index) for index in range(50)))
        note = _post(history, 'To ' + mine['agent'] + ':\nx', 'claimed')
        native = {'session': 'native:x', 'agent': 'x', 'runtime': mine['runtime'],
                  'native_session_id': mine['native_session_id']}
        with _rebuilt(monkeypatch) as built:
            assert mb.claim_delivery(history, note, {'session': mine['session'], 'agent': 'x'}, 'initial', 'one') == (
                True, 'in-flight')
            assert mb.claim_delivery(history, note, native, 'initial', 'two') == (False, 'in-flight')   # the same agent
            mb.record_claim_outcome(history, note['id'], {'session': mine['session']}, 'initial', 'delivered')
            assert mb.claim_delivery(history, note, native, 'initial', 'two') == (False, 'delivered')
        assert built == []


def test_the_20_day_cleanup_deletes_the_same_rows_without_parsing_the_kept_ones(monkeypatch):
    _declare()
    old = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    with mb.application_history() as history:
        _put(history._db, _record(1, updated_at=old), _record(2, updated_at=old, role=''), _record(3, updated_at=old, role=None),
             _record(4), _record(5, updated_at=old, pid=os.getpid(), created_at=psutil.Process().create_time()),
             *(_record(index, updated_at=old, role='builder:kept') for index in range(10, 40)))
        parsed = []
        with monkeypatch.context() as patch:
            patch.setattr(mb, 'json', SimpleNamespace(**{name: getattr(json, name) for name in json.__all__}))
            real = json.loads
            patch.setattr(mb.json, 'loads', lambda text, *a, **k: parsed.append(text) or real(text, *a, **k))
            patch.setattr(mb, '_inherited_work', lambda *a: '')   # its own roster read is not this cleanup
            _declare(title='again')
        left = {int(root.rsplit(':', 1)[1], 16) for root, in history._db.execute(
            'SELECT root FROM workshop_declarations') if int(root.rsplit(':', 1)[1], 16) < 100}
    assert left == {4, 5, *range(10, 40)}
    kept = [text for text in parsed if 'builder:kept' in str(text)]
    assert len(kept) <= 30   # once each for the overlap check's roster, never a second time for the cleanup


def test_kept_rows_hold_no_socket_names_and_reads_still_carry_them():
    _declare(role='builder:one')
    with mb.application_history() as history:
        row, = mb.read_declarations(history._db, include_archived=True)
        (blob, *_kept), = mb._BUILT.values()
        assert 'sockets' not in marshal.loads(blob)
        fields = [field for field in row if field not in ('root', 'sockets', 'process_alive', 'current', 'role_current')]
        assert row['sockets'] == {field: row['root'] + ':' + field for field in fields}
        assert list(row)[-4:] == ['sockets', 'process_alive', 'current', 'role_current']


def test_a_second_message_listing_rebuilds_no_rows_and_shows_the_same_names(monkeypatch):
    from nodelang import nograph_server
    mine = _declare(display_name='Night Shift')
    with mb.application_history() as history:
        _put(history._db, *(_record(index) for index in range(50)))
        _post(history, 'To ' + mine['agent'] + ':\nhello', 'listed')
    first = nograph_server._list_messages()
    with _rebuilt(monkeypatch) as built:
        assert nograph_server._list_messages() == first
    assert built == []
    assert 'Night Shift' in json.dumps(first)


@pytest.mark.parametrize('name, key', [('_declared_id', lambda n: ('owner-%d' % n,)),
                                       ('_root_task_id', lambda n: ('root-%d' % n, 'req'))])
def test_id_caches_hold_the_whole_roster(name, key):
    cached = getattr(wt, name)
    cached.cache_clear()
    first = [cached(*key(n)) for n in range(27000)]
    assert [cached(*key(n)) for n in range(27000)] == first
    assert cached.cache_info().misses == 27000 and len(set(first)) == 27000


def _old_id(monkeypatch, quick):
    """This process's id under another program born before this Windows start; returns the full questions asked."""
    full, me = [], psutil.Process()

    class Other:
        _proc = quick

        def __init__(self, pid):
            pass

        def create_time(self):
            full.append(me.pid)
            return me.create_time()
    monkeypatch.setattr(ad, '_RUNNING', (None, 0, frozenset(), 0))
    monkeypatch.setattr(psutil, 'Process', Other)
    return full, {'pid': me.pid, 'created_at': psutil.boot_time() - 2 * 86400}


def test_a_reused_protected_id_from_before_this_windows_start_gets_no_slow_question(monkeypatch):
    def refused(fast_only=False):
        assert fast_only
        raise psutil.AccessDenied(1)
    full, row = _old_id(monkeypatch, SimpleNamespace(create_time=refused))
    assert ad._alive(row) is False and full == []
    assert ad._alive({**row, 'created_at': psutil.boot_time() - 3600}) is False and len(full) == 1   # in the clock slack
    assert ad._alive(row, strict=True) is False and len(full) == 2   # a strict caller always asks in full


def test_another_psutil_without_the_fast_question_is_asked_in_full(monkeypatch):
    full, row = _old_id(monkeypatch, SimpleNamespace())
    assert ad._alive(row) is False and len(full) == 1


def test_a_clock_moved_days_forward_ends_no_running_agent(monkeypatch):
    me, real = psutil.Process(), time.time
    ahead = real() - psutil.boot_time() + 3 * 86400   # whatever this computer's uptime
    monkeypatch.setattr(ad, '_RUNNING', (None, 0, frozenset(), 0))
    monkeypatch.setattr(time, 'time', lambda: real() + ahead)
    row = {'pid': me.pid, 'created_at': me.create_time()}
    assert psutil.boot_time() - 86400 > row['created_at']   # the start moved with the clock
    assert ad._alive(row) is True
    assert ad._alive({**row, 'created_at': row['created_at'] - 1}) is False   # an earlier owner of the same id
