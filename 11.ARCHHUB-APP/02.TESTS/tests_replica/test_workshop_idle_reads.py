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


# 2026-12-29: 31,337 agent records (32 MB, nearly all of ended sessions) were read, parsed and indexed again whenever
# one agent reported, and 1,300 waiting messages with their receipts after it.
def _fresh(database):
    """The full read with nothing kept from before."""
    held = mb._RECORDS, mb._BUILT, mb._SHARED, mb._LAST_ENTRIES
    mb._RECORDS, mb._BUILT, mb._SHARED, mb._LAST_ENTRIES = {}, {}, (None, None, None), (None, None)
    try:
        with mb.application_history(database=database) as history:
            return mb.read_declarations(history._db, include_archived=True)
    finally:
        mb._RECORDS, mb._BUILT, mb._SHARED, mb._LAST_ENTRIES = held


def test_one_report_reads_one_record_and_rebuilds_one_row(database):
    import json
    for number in range(30):
        declare(database, 'agent-%d' % number, 'builder:%d' % (number % 7))
    with mb.application_history(database=database) as history:
        def shared():
            return mb.read_declarations(history._db, include_archived=True, shared=True)

        def looked_up(rows):
            keys = {'sessions': mb._sessions, 'roles': mb._roles, 'agents': mb._agents}
            return {name: {key: [row['root'] for row in found] for key, found in rows.grouped(name, by).items() if found}
                    for name, by in keys.items()}

        def same():
            assert json.dumps(shared(), sort_keys=True) == json.dumps(_fresh(database), sort_keys=True)
            assert looked_up(shared()) == looked_up(mb._Known(_fresh(database)))   # followed, not built again
        first, asked = shared(), []
        by_session = first.by_session
        assert shared().by_session is by_session   # an unchanged roster is indexed once
        history._db.set_trace_callback(asked.append)
        declare(database, 'agent-3', 'builder:3')
        second = shared()
        history._db.set_trace_callback(None)
        assert not [text for text in asked if 'SELECT root,record FROM workshop_declarations ORDER' in text]
        kept = {id(row) for row in first}
        changed = {row['role'] for row in second if id(row) not in kept}
        assert changed == {'builder:3'} and second.by_session is not by_session
        same()
        for change in ("DELETE FROM workshop_declarations WHERE root=(SELECT min(root) FROM workshop_declarations)",
                       "UPDATE workshop_declarations SET record=json_set(record,'$.status','done','$.role','builder:1') "
                       "WHERE root=(SELECT max(root) FROM workshop_declarations)",
                       "UPDATE workshop_declarations SET record=json_set(record,'$.task','all of them')"):
            history._db.execute(change)
            same()
        declare(database, 'agent-new', 'builder:2')
        same()
        # A writer whose changes the log missed (its trigger gone for a while) is still seen: the numbers disagree.
        history._db.execute('DROP TRIGGER workshop_declarations_changes_update')
        history._db.execute("UPDATE workshop_declarations SET record=json_set(record,'$.task','unlogged')")
        same()


def test_a_report_reads_again_only_the_messages_that_reach_that_agent(database, monkeypatch):
    for session in ('one', 'two'):
        declare(database, session, 'builder:' + session)
    with mb.application_history(database=database) as history:
        ids = {target: post(history, 5, target, target) for target in ('builder:one', 'builder:two', 'builder:three')}
        worker = mb.WorkshopInjection(None, None)
        now = time.time()
        for second in range(6):
            worker._tick(history, now + second)
        read = counting(monkeypatch)
        declare(database, 'one', 'builder:one')
        worker._tick(history, now + 6)
        assert set(read) == set(ids['builder:one'])
        read.clear()
        declare(database, 'three', 'builder:three')   # the holder two of them waited for arrives
        worker._tick(history, now + 7)
        assert set(ids['builder:three']) <= set(read) and not set(read) & set(ids['builder:two'])


def test_the_watcher_goes_on_after_the_escalations_already_claimed(database):
    with mb.application_history(database=database) as history:
        worker = mb.WorkshopInjection(None, None)
        worker._tick(history, time.time())

        def escalate(key):
            return history.append(mb.ROOM, author=mb.DELIVERY_AUTHOR, content='To 717:\nsilent', category=mb.CATEGORY,
                                  idempotency_key=mb._ESCALATION_KEY + key)
        note = escalate('a')
        worker._watched_at = -1e9
        worker._watch(history, time.time(), [])
        assert worker._claimed_to == note['sequence'] - 1   # nobody took it: every pass asks again
        assert mb.claim_delivery(history, note, {**mb._ESCALATION_CLAIM, 'agent': 'x'}, 'escalation', 'watch')[0]
        for _ in range(2):
            worker._watched_at = -1e9
            worker._watch(history, time.time(), [])
        assert worker._claimed_to >= note['sequence']
        later = escalate('b')
        worker._watched_at = -1e9
        worker._watch(history, time.time(), [])
        assert worker._claimed_to == later['sequence'] - 1


def test_the_work_list_is_encoded_once_while_nothing_changes_and_his_own_write_shows_at_once(monkeypatch):
    from nodelang import nograph_server as ng
    from nodelang import workshop_tasks as wt
    encoded, real = [], ng._encoded
    monkeypatch.setattr(ng, '_encoded', lambda payload: (encoded.append(1), real(payload))[1])
    ng._drop_column()
    with mb.application_history() as history:
        made = wt.create(history, 'First piece of work', 'tester')
        os.utime(wt.get(history, made['id'])['session_path'], (time.time() - 60,) * 2) if made.get('session_path') else None
        settings = mb.profile_database().parent.parent / 'settings/workspaces.json'
        if settings.is_file():
            os.utime(settings, (time.time() - 60,) * 2)
        first = ng._task_answer(True)
        assert [ng._task_answer(True).sent() for _ in range(4)] == [real(first)] * 4 and len(encoded) == 1
        ng._list_tasks(True)[0]['title'] = 'changed by a reader'
        assert ng._task_answer(True)['result'][0]['title'] == first['result'][0]['title']
        wt.create(history, 'Second piece of work', 'tester')
        assert len(ng._task_answer(True)['result']) == 2


def test_a_change_to_one_task_builds_only_its_row_and_the_list_equals_a_fresh_one(monkeypatch, tmp_path):
    import json
    from nodelang import nograph_server as ng
    from nodelang import workshop_tasks as wt
    built, real = [], wt._column_entry
    monkeypatch.setattr(wt, '_column_entry', lambda row, *a, **k: (built.append(row['id']), real(row, *a, **k))[1])
    clock, now = [0.0], time.time
    monkeypatch.setattr(wt.time, 'time', lambda: now() + clock[0])
    with mb.application_history() as history:
        ids = [wt.create(history, 'Piece %d' % n, 'tester')['id'] for n in range(12)]
        for path in {row['session_path'] for row in wt.rows(history, settle=False) if row.get('session_path')}:
            os.utime(path, (now() - 60,) * 2)

        def after(change, *changed):
            """The list after one change: the rows that were built for it, and the same content as a list built whole."""
            change()
            ng._drop_column()
            built.clear()
            answer = ng._task_answer(True)
            assert sorted(built) == sorted(changed)
            fresh = wt.column(history, include_archived=True, settle=False)
            assert json.loads(answer.sent()) == json.loads(json.dumps({'ok': True, 'result': fresh}))
            return {row['id']: row for row in answer['result']}
        after(lambda: None, *ids)
        after(lambda: None)
        after(lambda: history.append(mb.ROOM, author='A', content='To x:\nnames no task', category=mb.CATEGORY, idempotency_key='n1'))
        rows = after(lambda: history.append(mb.ROOM, author='A', content='To x:\nabout it', category=mb.CATEGORY,
                                            refs=(ids[3],), idempotency_key='n2'), ids[3])
        assert rows[ids[3]]['agentLog'][-1]['text'] == 'about it'
        assert after(lambda: wt.claim(history, ids[4], 'agent-a', 'Agent A'), ids[4])[ids[4]]['status'] == 'WIP'
        # a file written just now may change again with the same date: its row is not kept until the file is 2 s old
        fresh = next(row for row in wt.rows(history, settle=False) if row.get('session_path') and row['id'] not in (ids[3], ids[4]))
        after(lambda: os.utime(fresh['session_path'], (now(),) * 2), fresh['id'])
        after(lambda: None, fresh['id'])
        after(lambda: os.utime(fresh['session_path'], (now() - 60,) * 2), fresh['id'])
        after(lambda: None)
        # only the clock moves: the lease has lapsed
        assert after(lambda: clock.__setitem__(0, 86400.0), ids[4])[ids[4]]['status'] != 'WIP'
        after(lambda: history._db.execute('UPDATE workshop_tasks SET archived=1 WHERE id=?', (ids[5],)), ids[5])
        after(lambda: history._db.execute('DELETE FROM workshop_tasks WHERE id=?', (ids[6],)))
    ng._drop_column()
    first = ng._task_answer(True)
    with mb.application_history() as history:   # another program's note, nothing in the list changes
        history.append(mb.ROOM, author='B', content='To y:\nhello', category=mb.CATEGORY, idempotency_key='n3')
    assert ng._task_answer(True)['result'] == first['result']


def test_the_dates_of_many_session_files_come_from_one_listing_and_equal_the_files_own(tmp_path, monkeypatch):
    from nodelang import workshop_tasks as wt
    monkeypatch.setattr(wt, '_FULL_STAMPS', {})
    paths = [str(tmp_path / ('Session %02d.archhub' % n)) for n in range(12)]
    for path in paths:
        open(path, 'w').write('one')

    def own():
        found = {}
        for path in paths:
            try:
                stat = os.stat(path)
                found[path] = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
            except OSError:
                found[path] = None
        return found
    assert wt.file_stamps(paths) == own()
    asked, real = [], os.stat
    monkeypatch.setattr(wt.os, 'stat', lambda path, *a, **k: (asked.append(str(path)), real(path, *a, **k))[1])
    wt.file_stamps(paths)
    assert not set(asked) & set(paths)
    open(paths[1], 'w').write('longer text')
    (tmp_path / 'new').write_text('two')
    os.replace(tmp_path / 'new', paths[2])
    os.unlink(paths[3])
    assert wt.file_stamps(paths) == own()
    assert wt.file_stamps(paths)[paths[3]] is None


def test_transcripts_are_found_from_folder_changes_only(tmp_path, monkeypatch):
    from nodelang import agent_status as st
    monkeypatch.setattr(st, '_TRANSCRIPT_INDEX', {})
    monkeypatch.setattr(st, '_LISTED', {})
    monkeypatch.setenv('ARCHHUB_AGENT_PROFILE', str(tmp_path))
    claude, codex = tmp_path / '.claude/projects/c--work', tmp_path / '.codex/sessions/2026/12/29'
    for folder in (claude, codex):
        folder.mkdir(parents=True)
    (claude / 'abc.jsonl').write_text('{}')
    (codex / 'rollout-2026-12-29T10-00-00-0199-aa.jsonl').write_text('{}')
    past = time.time() - 60
    for folder in (claude, codex, *codex.parents[:3], claude.parent):
        os.utime(folder, (past, past))
    assert st.indexed_transcript('claude', 'abc') == claude / 'abc.jsonl'
    assert st.indexed_transcript('codex', '0199-aa').name.endswith('0199-aa.jsonl')
    scanned, real = [], os.scandir
    monkeypatch.setattr(st.os, 'scandir', lambda folder: (scanned.append(str(folder)), real(folder))[1])
    st._TRANSCRIPT_INDEX.clear()
    assert st.indexed_transcript('claude', 'abc') and st.indexed_transcript('codex', '0199-aa') and scanned == []
    (claude / 'new.jsonl').write_text('{}')
    st._TRANSCRIPT_INDEX.clear()
    assert st.indexed_transcript('claude', 'new') == claude / 'new.jsonl' and scanned == [str(claude)]


def test_a_program_not_installed_is_searched_again_only_after_a_path_folder_changes(tmp_path, monkeypatch):
    import shutil
    from nodelang import model_router as router
    monkeypatch.setattr(router, '_WHICH', {})
    monkeypatch.setattr(router, '_PATH_TIMES', {})
    env, asked, real = {'PATH': str(tmp_path)}, [], shutil.which
    monkeypatch.setattr(shutil, 'which', lambda *a, **k: (asked.append(1), real(*a, **k))[1])
    for _ in range(3):
        assert router.find_assistant('idle-probe', env) is None
    assert len(asked) == 1
    program = tmp_path / ('idle-probe.exe' if os.name == 'nt' else 'idle-probe')
    program.write_bytes(b'')
    program.chmod(0o755)
    router._PATH_TIMES.clear()   # a second later
    assert router.find_assistant('idle-probe', env).lower() == str(program).lower()


def test_whatsapp_key_files_are_opened_again_only_when_they_changed(tmp_path, monkeypatch):
    from pathlib import Path
    from nodelang import whatsapp_link as link
    monkeypatch.setattr(link, '_KEY_TEXTS', {})
    for number in range(20):
        (tmp_path / ('key-%02d.json' % number)).write_text('{"n": %d}' % number, encoding='utf-8')
    (tmp_path / 'other.txt').write_text('no')
    first, opened, real = link._key_texts(tmp_path), [], Path.read_text
    assert first == {p.name: real(p, encoding='utf-8') for p in sorted(tmp_path.glob('*.json'))}
    monkeypatch.setattr(Path, 'read_text', lambda self, *a, **k: (opened.append(self.name), real(self, *a, **k))[1])
    assert link._key_texts(tmp_path) == first and opened == []
    (tmp_path / 'key-03.json').write_text('{"n": 3000}', encoding='utf-8')
    (tmp_path / 'key-04.json').unlink()
    again = link._key_texts(tmp_path)
    assert opened == ['key-03.json'] and again['key-03.json'] == '{"n": 3000}' and 'key-04.json' not in again
