"""Settings > Account rows that live on the ArchHub account (D-055): Brain follows your account, Sync .archhub files,
Office policy, Access ends. Two disposable profiles share one fake account cloud, as two PCs share one account."""
import base64
import gzip
import hashlib
import json
import os
import subprocess
import sys
import time
import types

import pytest

from nodelang import account_sync, brain_files, canvas_documents, canvas_triggers, session_files, settings_owner
from nodelang.enforce import guard_effect


class Cloud:
    """The account's two cloud owners this slice talks to: /v1/brain/sync (LWW by hlc) and /v1/account-sync/*."""

    def __init__(self):
        self.brain, self.items, self.seq, self.sent = {}, {}, 0, []
        self.blobs, self.devices, self.blobs_down = {}, {}, False  # every version is kept, as the cloud owner does
        self.deaf = False  # an upload arrives, but its answer is lost: that PC records no agreement

    def __call__(self, method, url, bearer=None, body=None):
        self.sent.append((method, url, body))
        route = url.split('https://x', 1)[1]
        if route == '/v1/brain/sync':
            for fragment in body['delta']['fragments']:
                held = self.brain.get(fragment['id'])
                if held is None or fragment['hlc'] > held['hlc']:
                    self.brain[fragment['id']] = fragment
            return 200, {'accepted': len(body['delta']['fragments']), 'rejected': [],
                         'merged': {'fragments': list(self.brain.values())}}
        if route.startswith('/v1/account-sync/manifest'):
            return 200, {'items': [{'logical_path': path, 'sha256': sha, 'deleted': deleted,
                                    'device_id': self.devices.get(path)}
                                   for path, (sha, _content, deleted) in self.items.items()]}
        if route == '/v1/account-sync/item':
            self.seq += 1
            if body.get('deleted'):
                self.items[body['logical_path']] = ('', b'', True)
                return 200, {'sha256': ''}
            content = gzip.decompress(base64.b64decode(body['content_b64']))
            sha = hashlib.sha256(content).hexdigest()
            head = self.items.get(body['logical_path'])
            displaced = head[0] if head and not head[2] else ''
            self.items[body['logical_path']] = (sha, content, False)
            self.blobs[sha], self.devices[body['logical_path']] = content, body.get('device_id')
            if self.deaf:
                return 503, {}
            if displaced and displaced not in (body.get('base_sha256'), sha):  # last writer wins, the head is named
                return 200, {'sha256': sha, 'conflict_sha256': displaced}
            return 200, {'sha256': sha}
        if route.startswith('/v1/account-sync/blob/'):
            sha = route.split('/blob/', 1)[1].split('?', 1)[0]
            if self.blobs_down:
                return 503, {}
            return 200, {'content_b64': base64.b64encode(gzip.compress(self.blobs[sha])).decode()}
        return 404, {}


@pytest.fixture
def pcs(tmp_path, monkeypatch):
    cloud = Cloud()
    monkeypatch.setattr(account_sync, '_http', cloud)
    monkeypatch.setattr(account_sync, '_access', type('A', (), {'check': lambda self: {'admitted': True}})())
    monkeypatch.setattr(account_sync._cloud, '_session', lambda _o: ('t', 'https://x'))
    monkeypatch.setattr(account_sync, '_account', lambda: 'qa')
    session_files.register_sessions_sync()

    def on(name, **settings):
        """Switch this process to PC ``name`` (its own state folder), holding these Settings values."""
        brain_files.close()
        monkeypatch.setenv('ARCHHUB_TEST_STATE_DIR', str(tmp_path / name))
        path = session_files.profile_directory() / 'settings' / 'settings.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        if settings or not path.exists():
            path.write_text(json.dumps(settings), encoding='utf-8')
    on.cloud = cloud
    yield on
    brain_files.close()


def facts():
    return {fact['id']: fact['body'] for folder in brain_files._call('brain.list_facts', {})['folders']
            for fact in folder['facts']}


def write(fact_id, text):
    brain_files._call('brain.write', {'ops': [{'op': 'add', 'fragment': {'id': fact_id, 'kind': 'practice', 'text': text}}]})


def test_a_memory_written_on_one_pc_is_read_on_the_other(pcs):
    pcs('A')
    write('ramps', 'Car park ramps are 1:6 with 1:12 transitions')
    assert brain_files.sync_with_account()['ok'] is True
    pcs('B')
    assert facts() == {}
    assert brain_files.sync_with_account()['pulled'] == 1
    assert facts() == {'ramps': 'Car park ramps are 1:6 with 1:12 transitions'}
    assert pcs.cloud.brain['ramps']['extra'] == {'kind': 'practice'}  # the desktop kind survives the round trip


def test_an_edit_and_a_forget_follow_the_account(pcs):
    pcs('A')
    write('lift', 'Lifts are 1.1 x 1.4 m')
    brain_files.sync_with_account()
    pcs('B')
    brain_files.sync_with_account()
    brain_files._call('brain.edit_fact', {'fragment_id': 'lift', 'text': 'Lifts are 1.1 x 2.1 m (stretcher)'})
    brain_files.sync_with_account()
    pcs('A')
    brain_files.sync_with_account()
    assert facts() == {'lift': 'Lifts are 1.1 x 2.1 m (stretcher)'}
    brain_files._call('brain.delete_fact', {'fragment_id': 'lift'})
    brain_files.sync_with_account()
    pcs('B')
    brain_files.sync_with_account()
    assert facts() == {}


def test_a_client_area_memory_never_leaves_this_pc(pcs):
    pcs('A')
    write('secret-job', 'The 20.CLIENTS tower uses a 9 m grid')
    brain_files.sync_with_account()
    assert 'secret-job' not in pcs.cloud.brain


def test_brain_stays_on_this_pc_when_the_row_is_off(pcs):
    pcs('A', syncBrain=False)
    write('local', 'Only here')
    assert brain_files.sync_with_account() == {'ok': False, 'skipped': 'Brain follows your account is off'}
    assert pcs.cloud.sent == []


def _session(title):
    """A canvas created as the app creates one: with its first history row."""
    path = session_files.document_path(session_files.sessions_directory(), {'title': title, 'id': ''})
    document = canvas_documents.edit(path, 'You', 'create', lambda _document: [], create_title=title)[0]
    return document, str(path)


def test_a_session_saved_on_one_pc_opens_on_the_other(pcs):
    pcs('A', syncFiles='ArchHub account')
    document, path = _session('Tower massing')
    account_sync.pull_and_restore('sessions/')  # the save's own upload, or this restore, puts it on the account
    assert 'sessions/' + document['id'] + '.archhub' in pcs.cloud.items
    pcs('B', syncFiles='ArchHub account')
    assert account_sync.pull_and_restore('sessions/')['sessions/']['pulled'] == 1
    arrived = session_files.sessions_directory() / 'Tower massing.archhub'
    assert arrived.read_bytes() == open(path, 'rb').read()
    assert session_files.read_document(arrived)['id'] == document['id']


def test_a_session_removed_on_one_pc_leaves_the_other(pcs):
    pcs('A', syncFiles='ArchHub account')
    document = _session('Old option')[0]
    account_sync.pull_and_restore('sessions/')
    pcs('B', syncFiles='ArchHub account')
    account_sync.pull_and_restore('sessions/')
    pcs('A')
    account_sync.delete('sessions/' + document['id'] + '.archhub')
    pcs('B')
    assert account_sync.pull_and_restore('sessions/')['sessions/']['dropped'] == 1
    assert not (session_files.sessions_directory() / 'Old option.archhub').exists()


def test_sessions_stay_on_this_pc_when_the_row_is_off(pcs):
    pcs('A', syncFiles='Off')
    _session('Private sketch')
    assert account_sync.pull_and_restore('sessions/')['sessions/']['uploaded'] == 0
    assert pcs.cloud.items == {}


@pytest.fixture
def two(pcs, tmp_path, monkeypatch):
    """Two named PCs. A save's own upload waits until sent(), as its thread would run it; lost() is an app that
    closed before it ran."""
    waiting = []
    monkeypatch.setattr(session_files, '_FOLLOW', {})
    monkeypatch.setattr(session_files, 'threading', types.SimpleNamespace(
        Thread=lambda target, args=(), **_kw: types.SimpleNamespace(start=lambda: waiting.append((target, args)))))
    monkeypatch.setattr(canvas_triggers.TriggerService, '_post', lambda self, *_args: {})  # no Workshop message here

    def on(name, sync='ArchHub account'):
        monkeypatch.setenv('COMPUTERNAME', name)
        for variable in ('LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'HOME'):  # a Run reads nothing of this machine's
            folder = tmp_path / name / variable
            folder.mkdir(parents=True, exist_ok=True)
            monkeypatch.setenv(variable, str(folder))
        pcs(name, syncFiles=sync)

    def sent():
        while waiting:
            target, args = waiting.pop(0)
            target(*args)

    def lost():
        waiting.clear()
        session_files._FOLLOW.clear()
    on.sent, on.lost, on.cloud = sent, lost, pcs.cloud
    return on


def _save(path, title):
    """A change saved as the app saves one, with its history row. Signed by the PC: two saves of a test share one
    second, which two people's saves do not."""
    canvas_documents.edit(path, 'You on ' + os.environ.get('COMPUTERNAME', ''), 'rename',
                          lambda document: document.__setitem__('title', title) or [])


def _canvas(title):
    held = (session_files.read_document(p) for p in session_files.sessions_directory().glob('*.archhub'))
    return next(document for document in held if document['title'] == title)


def _schedule(document):
    item = next(row for row in session_files.catalogue() if row['id'] == 'tr_schedule')
    params = {**item['params'], 'every_seconds': '600', 'armed': True, 'ask_before_running': False}
    document['nodes'] = [{'id': 't', 'type': item['engine'], 'item': 'tr_schedule', 'title': 'Trigger',
                          'params': params, 'position': {'x': 0, 'y': 0}}]
    return []


def _fire(path, reason='scheduled'):
    """The schedule's fire, through the trigger service ('manual' is Run now)."""
    fired = canvas_triggers.TriggerService().fire((str(path), 't'), 'trigger.schedule', reason=reason)
    assert fired['outcome'] == 'ran', fired


def _press_run(path):
    """The Run button."""
    session_files.SessionFiles().dispatch({'action': 'run', 'path': str(path), 'again': True,
                                           'document': session_files.read_document(path)}, invoke=guard_effect)


def _run_without_row(path):
    """A Run that writes its record and no history row: canvas.run and Run to here before their last write, or a Run
    cut short."""
    session_files.run_document(session_files.read_document(path), path=str(path), again=True)


def _sends_older(cloud, logical, content):
    """A PC not updated yet sends its old file over the newer one."""
    sha = hashlib.sha256(content).hexdigest()
    cloud.items[logical], cloud.blobs[sha], cloud.devices[logical] = (sha, content, False), content, 'desktop-old'


def _titles():
    return sorted(session_files.read_document(p)['title']
                  for p in session_files.sessions_directory().glob('*.archhub'))


def _restore():
    account_sync.pull_and_restore('sessions/')


def _on_both(two):
    """A canvas 'Tower' saved on A and restored on B: its account path and the file on each."""
    two('A')
    document, on_a = _session('Tower')
    two.sent()
    two('B')
    _restore()
    return 'sessions/' + document['id'] + '.archhub', on_a, session_files.sessions_directory() / 'Tower.archhub'


def _newer_from_b(two):
    logical, on_a, on_b = _on_both(two)
    _save(on_b, 'Tower from B')
    two.sent()
    return logical, on_a, two.cloud.items[logical]


def _as_the_installed_version_left_it(logical, cloud):
    state = account_sync._state()
    state['base'][logical] = cloud.items[logical][0]  # recorded although the file was never written
    state['marks'].pop('had', None)                   # and it kept no record of what the file had
    account_sync._save_state(state)


def test_a_newer_canvas_arrives_when_sync_is_switched_back_on(two):
    logical, _on_a, head = _newer_from_b(two)
    two('A', sync='Off')
    _restore()
    two('A')  # a restart with the row back on
    _restore()
    two.sent()
    assert two.cloud.items[logical] == head  # nothing went up
    assert _titles() == ['Tower from B']


def test_a_restore_that_writes_nothing_leaves_the_agreement_alone(two, monkeypatch):
    logical, _on_a, _head = _newer_from_b(two)
    two('A', sync='Off')
    agreed = account_sync._state()['base'][logical]
    monkeypatch.setitem(account_sync._NAMESPACES['sessions/'], 'enabled', None)  # switched off during a restore
    _restore()
    assert account_sync._state()['base'][logical] == agreed


def test_a_change_on_both_sides_while_sync_was_off_keeps_both(two):
    logical, on_a, head = _newer_from_b(two)
    two('A', sync='Off')
    _save(on_a, 'Tower from A')
    two('A')
    _restore()
    two.sent()
    assert two.cloud.items[logical] == head
    assert _titles() == ['Tower from A (version from A)', 'Tower from B']


def test_two_files_and_no_agreement_are_both_kept_once(two):
    two('A')
    _document, on_a = _session('Tower')
    two.sent()
    two('B')
    on_b = session_files.sessions_directory() / 'Tower.archhub'
    on_b.write_bytes(session_files.Path(on_a).read_bytes())
    _save(on_b, 'Tower from B')
    two.lost()
    for _start in range(2):
        _restore()
        two.sent()
    assert _titles() == ['Tower', 'Tower from B (version from B)']


def test_the_same_file_on_both_pcs_makes_no_copy(two):
    two('A')
    _document, on_a = _session('Tower')
    two.sent()
    two('B')
    (session_files.sessions_directory() / 'Tower.archhub').write_bytes(session_files.Path(on_a).read_bytes())
    _restore()
    two.sent()
    assert _titles() == ['Tower']


@pytest.mark.parametrize('named', [True, False])  # a server that sends no device_id: the history alone decides
def test_an_older_file_on_a_wrong_agreement_takes_the_newer_one_without_a_copy(two, named):
    logical, _on_a, head = _newer_from_b(two)
    two('A')
    _as_the_installed_version_left_it(logical, two.cloud)
    if not named:
        two.cloud.devices.clear()
    _restore()
    two.sent()
    assert two.cloud.items[logical] == head  # the old file did not go up
    assert _titles() == ['Tower from B']     # and what arrived holds everything edited in it


def test_a_save_on_a_wrong_agreement_keeps_the_version_it_replaces(two):
    logical, on_a, _head = _newer_from_b(two)
    two('A')
    _as_the_installed_version_left_it(logical, two.cloud)
    _save(on_a, 'Tower from A')
    two.sent()
    assert _titles() == ['Tower from A', 'Tower from B (replaced by the save from A)']


@pytest.mark.parametrize('named', [True, False])
def test_this_pcs_own_unsent_change_goes_up_without_a_copy(two, named):
    two('A')
    document, on_a = _session('Tower')
    two.sent()
    _save(on_a, 'Tower later')
    two.lost()
    _as_the_installed_version_left_it('sessions/' + document['id'] + '.archhub', two.cloud)
    if not named:
        two.cloud.devices.clear()
    assert account_sync.pull_and_restore('sessions/')['sessions/']['uploaded'] == 1
    two.sent()
    assert _titles() == ['Tower later']


def test_a_save_from_a_pc_that_had_not_restored_leaves_both_versions_on_both_pcs(two):
    _logical, on_a, _head = _newer_from_b(two)
    two('A')
    _save(on_a, 'Tower from A')
    two.sent()
    both = ['Tower from A', 'Tower from B (replaced by the save from A)']
    for name in ('A', 'B'):
        two(name)
        _restore()
        two.sent()
        assert _titles() == both


def test_a_replaced_version_not_fetched_is_fetched_after_a_restart_and_only_once(two):
    _logical, on_a, _head = _newer_from_b(two)
    two('A')
    two.cloud.blobs_down = True
    _save(on_a, 'Tower from A')
    two.sent()
    assert _titles() == ['Tower from A']
    two.cloud.blobs_down = False
    for _start in range(2):
        two('A')
        _restore()
        two.sent()
    assert _titles() == ['Tower from A', 'Tower from B (replaced by the save from A)']


def _armed(two):
    """The canvas of _on_both with a schedule switched on, held by both PCs."""
    logical, on_a, on_b = _on_both(two)
    two('A')
    canvas_documents.edit(on_a, 'You', 'add', _schedule)
    two.sent()
    two('B')
    _restore()
    return logical, on_a, on_b


def test_a_kept_copy_has_its_automations_off_and_the_canvas_keeps_them(two):
    logical, on_a, on_b = _armed(two)
    two('A')
    _save(on_a, 'Tower from A')
    two.lost()
    two('B')
    _save(on_b, 'Tower from B')
    two.sent()
    two('A')
    _restore()
    two.sent()
    assert _canvas('Tower from A (version from A)')['nodes'][0]['params']['armed'] is False
    assert session_files.Path(on_a).read_bytes() == two.cloud.items[logical][1]  # the canvas is as B saved it
    assert _canvas('Tower from B')['nodes'][0]['params']['armed'] is True


def test_six_alternating_fires_on_two_running_pcs_make_no_new_canvas(two):
    logical, on_a, on_b = _armed(two)
    for turn in range(6):  # neither restores in between: each fire replaces the other's
        name, path = (('A', on_a), ('B', on_b))[turn % 2]
        two(name)
        _fire(path)
        two.sent()
    for name in ('A', 'B'):
        two(name)
        _restore()
        two.sent()
        assert _titles() == ['Tower']
    assert list(two.cloud.items) == [logical]


def test_one_real_edit_among_the_fires_makes_one_copy_and_one_he_removed_stays_removed(two):
    _logical, on_a, on_b = _armed(two)
    two('B')
    _save(on_b, 'Tower from B')
    two.sent()

    def fire(turns):
        for turn in turns:
            name, path = (('A', on_a), ('B', on_b))[turn % 2]
            two(name)
            _fire(path)
            two.sent()

    fire(range(6))
    both = ['Tower', 'Tower from B (replaced by the save from A)']
    two('B')
    assert _titles() == ['Tower from B']
    two('A')
    assert _titles() == both and len(two.cloud.items) == 2
    kept = _canvas(both[1])
    assert kept['nodes'][0]['params']['armed'] is False
    session_files.document_path(session_files.sessions_directory(), kept).unlink()
    account_sync.delete('sessions/' + kept['id'] + '.archhub')
    fire(range(6, 10))
    two('A')
    assert _titles() == ['Tower']  # the same version comes round again: not made again
    for name in ('A', 'B'):
        two(name)
        _restore()
        two.sent()
        assert _titles() == ['Tower from B']


def test_an_older_file_another_pc_uploads_never_takes_the_newer_one_without_a_copy(two):
    logical, on_a, on_b = _on_both(two)
    old = on_b.read_bytes()
    two('A')
    _save(on_a, 'Tower newer')
    two.sent()
    _sends_older(two.cloud, logical, old)
    _restore()
    two.sent()
    assert _titles() == ['Tower', 'Tower newer (version from A)']


def test_the_first_start_sends_an_unsent_edit_of_a_canvas_from_the_other_pc(two):
    logical, _on_a, on_b = _on_both(two)
    two('B')
    _save(on_b, 'Tower edited on B')
    two.lost()
    _as_the_installed_version_left_it(logical, two.cloud)
    assert account_sync.pull_and_restore('sessions/')['sessions/']['uploaded'] == 1
    two.sent()
    assert _titles() == ['Tower edited on B']
    assert two.cloud.items[logical][1] == on_b.read_bytes()


def test_a_save_before_the_first_restore_makes_no_copy_of_its_own_earlier_version(two):
    two('A')
    document, on_a = _session('Tower')
    two.sent()
    _as_the_installed_version_left_it('sessions/' + document['id'] + '.archhub', two.cloud)
    _save(on_a, 'Tower later')
    two.sent()
    assert _titles() == ['Tower later']


def test_a_save_from_a_process_that_registered_nothing_keeps_the_version_it_replaces(two, monkeypatch):
    _logical, on_a, _head = _newer_from_b(two)
    two('A')
    monkeypatch.delitem(account_sync._NAMESPACES, 'sessions/')  # an agent's MCP process starts no server
    _save(on_a, 'Tower from A')
    two.sent()
    assert _titles() == ['Tower from A', 'Tower from B (replaced by the save from A)']


def test_an_edit_the_account_never_got_is_kept_before_a_removal(two):
    logical, _on_a, on_b = _on_both(two)
    two('B')
    _save(on_b, 'Tower edited on B')
    two.lost()
    two('A')
    account_sync.delete(logical)
    two('B')
    _restore()
    two.sent()
    assert _titles() == ['Tower edited on B (version from B)']


def test_a_canvas_only_fired_since_is_removed_without_a_copy(two):
    logical, _on_a, on_b = _armed(two)
    two('B')
    _fire(on_b)
    two.lost()
    two('A')
    account_sync.delete(logical)
    two('B')
    _restore()
    two.sent()
    assert _titles() == []


def test_a_replaced_version_is_not_fetched_after_he_deleted_the_canvas(two):
    logical, on_a, _head = _newer_from_b(two)
    two('A')
    two.cloud.blobs_down = True
    _save(on_a, 'Tower from A')
    two.sent()
    session_files.Path(on_a).unlink()
    account_sync.delete(logical)
    two.cloud.blobs_down = False
    _restore()
    two.sent()
    assert _titles() == []


def test_a_save_made_while_a_restore_fetches_is_kept(two, monkeypatch):
    _logical, on_a, _head = _newer_from_b(two)
    two('A')
    fetch = account_sync._fetch

    def saved_meanwhile(path, sha):
        content = fetch(path, sha)
        _save(on_a, 'Tower from A')
        return content
    monkeypatch.setattr(account_sync, '_fetch', saved_meanwhile)
    _restore()
    two.lost()
    assert _titles() == ['Tower from A (version from A)', 'Tower from B']


def test_a_copy_has_no_task_link_and_is_made_however_long_or_large_the_canvas(two, monkeypatch):
    two('A')
    document = _session('Tower')[0]
    linked = {**document, 'title': 'T' * 400, 'notes': [{'text': ''}] * 150,
              'properties': {**document['properties'], 'taskContext': {'anchor': 'task-1'}}}
    content = json.dumps(linked, separators=(',', ':')).encode('utf-8')
    monkeypatch.setattr(session_files, 'MAX_BYTES', len(content) + 1000)  # near the limit: indented it would not fit
    session_files._account_keep_mine('sessions/' + document['id'] + '.archhub', content)
    kept = _canvas('T' * 80 + ' (version from A)')
    assert 'taskContext' not in kept['properties'] and len(kept['notes']) == 150


DOES = {'nothing': lambda _path: None, 'edit': lambda path: _save(path, 'Tower from A'), 'run': _press_run,
        'run, no row': _run_without_row, 'fire': _fire}
# session_files._kept's table: what A does, did A hear it reached the account, does what arrives hold it, is it kept.
TABLE = [('nothing', True, True, False), ('nothing', True, False, False),
         ('edit', False, True, False), ('edit', False, False, True),
         ('edit', True, True, False), ('edit', True, False, True),
         ('run', False, True, False), ('run', False, False, True),
         ('run', True, True, False), ('run', True, False, False),
         ('run, no row', False, True, False), ('run, no row', False, False, True),
         ('run, no row', True, True, False), ('run, no row', True, False, False),
         ('fire', False, True, False), ('fire', False, False, False),
         ('fire', True, True, False), ('fire', True, False, False)]


@pytest.mark.parametrize('full', [False, True])  # the history log full of fires on top of what A did
@pytest.mark.parametrize('does, heard, held, kept', TABLE)
def test_every_row_of_what_is_kept(two, monkeypatch, does, heard, held, kept, full):
    logical, on_a, on_b = _armed(two)
    two('A')
    older = session_files.Path(on_a).read_bytes()
    two.cloud.deaf = held and not heard  # it reaches the account, so B gets it, and A never hears
    DOES[does](on_a)
    if full:
        monkeypatch.setitem(canvas_documents.DOCUMENT_NODE['params'], 'history_limit', 3)
        for _turn in range(4):
            _fire(on_a)
    if heard or held:
        two.sent()
    else:
        two.lost()
    two.cloud.deaf = False
    record = (session_files.read_document(on_a)['properties'].get('canvasRun') or {}).get('hand')
    if heard and not held:
        _sends_older(two.cloud, logical, older)
    else:
        two('B')
        if held:
            _restore()
        _save(on_b, 'Tower from B')
        two.sent()
    two('A')
    for _start in range(2):
        _restore()
        two.sent()
    assert len(_titles()) == (2 if kept else 1), _titles()
    if kept and does.startswith('run'):
        beside = next(title for title in _titles() if title.endswith('(version from A)'))
        assert _canvas(beside)['properties']['canvasRun']['hand'] == record


@pytest.mark.parametrize('heard, kept', [(False, True), (True, False)])
def test_a_log_with_no_edit_left_keeps_only_an_edit_the_account_never_got(two, monkeypatch, heard, kept):
    logical, on_a, on_b = _armed(two)
    two('A')
    older = session_files.Path(on_a).read_bytes()
    monkeypatch.setitem(canvas_documents.DOCUMENT_NODE['params'], 'history_limit', 1)  # as a log full of fires is
    _save(on_a, 'Tower from A')
    _fire(on_a)
    if heard:
        two.sent()
        _sends_older(two.cloud, logical, older)
    else:
        two.lost()
        two('B')
        _save(on_b, 'Tower from B')
        two.sent()
    two('A')
    _restore()
    two.sent()
    assert len(_titles()) == (2 if kept else 1), _titles()


def test_300_alternating_fires_and_20_starts_end_with_one_canvas(two):
    logical, on_a, on_b = _armed(two)
    for turn in range(300):  # past the history limit, neither restoring in between
        name, path = (('A', on_a), ('B', on_b))[turn % 2]
        two(name)
        _fire(path)
        two.sent()
    for start in range(20):
        two(('A', 'B', 'C', 'A')[start % 4])  # C never fired
        _restore()
        two.sent()
        assert _titles() == ['Tower']
    assert list(two.cloud.items) == [logical]


def test_run_now_is_his_run_and_the_schedule_is_not(two):
    _logical, on_a, _on_b = _armed(two)
    two('A')

    def hand():
        return session_files.read_document(on_a)['properties']['canvasRun']['hand']
    _fire(on_a)
    assert hand() == ''
    _fire(on_a, 'manual')
    his = hand()
    assert his
    _fire(on_a)
    assert hand() == his  # carried on, so his unsent Run is still there to keep


def _three_steps(document):
    document['nodes'] = [{'id': 'step%d' % n, 'type': 'param.value', 'params': {'type': 'number', 'value': n},
                          'position': {'x': n * 200, 'y': 0}} for n in (1, 2, 3)]
    return []


@pytest.mark.parametrize('lands', [False, True])  # does the Run's last upload reach the account
def test_a_run_whose_steps_upload_as_it_goes_is_kept_only_when_its_end_did_not(two, monkeypatch, lands):
    logical, on_a, on_b = _on_both(two)
    two('A')
    canvas_documents.edit(on_a, 'You', 'add', _three_steps)
    two.sent()
    two('B')
    _restore()
    two('A')
    dispatch, during = session_files._dispatch_node, []

    def step(*args, **kwargs):
        two.sent()  # what the Run has saved so far reaches the account
        during.append(_titles())
        return dispatch(*args, **kwargs)
    with monkeypatch.context() as running:
        running.setattr(session_files, '_dispatch_node', step)
        _press_run(on_a)
    assert during == [['Tower']] * 3
    half = json.loads(two.cloud.items[logical][1])
    assert 'result' in half['nodes'][0] and 'result' not in half['nodes'][2]  # the account has a half-done Run
    if lands:
        two.sent()
    else:
        two.lost()
    assert _titles() == ['Tower']
    two('B')
    _restore()
    _save(on_b, 'Tower from B')
    two.sent()
    two('A')
    _restore()
    two.sent()
    if lands:
        assert _titles() == ['Tower from B']
        assert list(two.cloud.items) == [logical]
    else:
        assert _titles() == ['Tower (version from A)', 'Tower from B']
        kept = _canvas('Tower (version from A)')
        assert [node['result']['status'] for node in kept['nodes']] == ['Done'] * 3


def _linked(title):
    """A parent canvas calling a saved session of one value: (the files owner, the session's path, parent, node)."""
    files = session_files.SessionFiles()
    child = session_files.new_document(title)
    child['nodes'] = [{'id': 'input', 'type': 'param.value', 'params': {'type': 'number', 'value': 5},
                       'position': {'x': 0, 'y': 0}}]
    path = files.directory / (title + '.archhub')
    session_files.write_document(path, child)
    parent = session_files.new_document('Parent of ' + title)
    node = session_files.insert_session(parent, str(path))
    return files, path, parent, node


def test_a_skill_an_automation_calls_is_not_taken_for_his_run_or_edit(two):
    two('A')
    _files, path, parent, _node = _linked('Step')
    token = session_files.AUTOMATION_FIRE.set(True)
    try:
        assert session_files.run_document(parent)['succeeded']
    finally:
        session_files.AUTOMATION_FIRE.reset(token)
    properties = session_files.read_document(path)['properties']
    assert properties['canvasRun']['hand'] == ''
    assert properties['history'][-1]['no_edit'] is True


def _starter():
    return session_files.SessionFiles().dispatch({'action': 'starter', 'id': 'starter:supply-air'})['path']


def _detached():
    files, _path, parent, node = _linked('Linked')
    return files.dispatch({'action': 'detach-session', 'document': parent, 'node': node['id']})['path']


@pytest.mark.parametrize('made', [_starter, _detached])
def test_a_starter_and_a_detached_copy_are_known_by_their_first_row(two, made):
    two('A')
    two.cloud.deaf = True  # the first upload reaches the account and this PC never hears
    on_a = session_files.Path(made())
    [row] = session_files.read_document(on_a)['properties']['history']
    assert row['undoable'] is False
    two.sent()
    two.cloud.deaf = False
    two('B')
    _restore()
    canvases = len(_titles())
    _save(session_files.sessions_directory() / on_a.name, 'Edited on B')
    two.sent()
    two('A')
    _restore()
    two.sent()
    assert len(_titles()) == canvases
    assert session_files.read_document(on_a)['title'] == 'Edited on B'


def test_a_canvas_with_no_history_takes_the_other_pcs_change_without_a_copy(two):
    two('A')
    on_a = session_files.SessionFiles().dispatch({'action': 'save',
                                                  'document': session_files.new_document('Bare')})['path']
    assert not (session_files.read_document(on_a).get('properties') or {}).get('history')
    two.sent()
    two('B')
    _restore()
    _save(session_files.sessions_directory() / 'Bare.archhub', 'Bare from B')
    two.sent()
    two('A')
    _restore()
    two.sent()
    assert _titles() == ['Bare from B']


def test_two_edits_in_the_same_second_under_the_same_name_are_two_edits(two, monkeypatch):
    monkeypatch.setattr(canvas_documents.time, 'strftime', lambda *_args: '2026-12-25T10:00:00Z')
    _logical, on_a, on_b = _on_both(two)

    def rename(path, title):
        canvas_documents.edit(path, 'You', 'rename', lambda document: document.__setitem__('title', title) or [])
    two('A')
    rename(on_a, 'Tower from A')
    two.lost()
    two('B')
    rename(on_b, 'Tower from B')
    two.sent()
    two('A')
    _restore()
    two.sent()
    assert _titles() == ['Tower from A (version from A)', 'Tower from B']


def test_onedrive_moves_the_sessions_folder_into_the_drive_and_off_brings_it_back(pcs, tmp_path, monkeypatch):
    pcs('A')
    drive = tmp_path / 'OneDrive'
    drive.mkdir()
    monkeypatch.setenv('OneDrive', str(drive))
    _session('Drive plan')
    session_files.apply_files_sync('Off', 'OneDrive')
    assert (drive / 'ArchHub' / 'Sessions' / 'Drive plan.archhub').is_file()
    session_files.apply_files_sync('OneDrive', 'Off')
    assert (session_files.sessions_directory() / 'Drive plan.archhub').is_file()
    assert not (drive / 'ArchHub' / 'Sessions' / 'Drive plan.archhub').exists()


def test_a_drive_that_is_not_on_this_pc_is_refused(pcs, monkeypatch):
    pcs('A')
    monkeypatch.setattr(session_files, 'drive_folder', lambda name, office_folder=None: None)
    with pytest.raises(ValueError, match='not set up on this PC'):
        session_files.apply_files_sync('Off', 'Google Drive')


def _rows():
    return {row['storageKey']: row for row in settings_owner.preference_settings()['appearanceSettings']}


def test_the_four_rows_are_controls_not_off_notices(pcs):
    pcs('A')
    rows = _rows()
    for key in ('syncBrain', 'syncFiles', 'policyLock', 'accessEnds'):
        assert 'unavailable' not in rows[key], key
    assert 'ArchHub account' in rows['syncFiles']['options']
    # A choice that needs one more value says what to set and carries that control in its own row.
    assert rows['accessEnds']['disabledOptions'] == {'When the project ends': 'Set the project end date in this row first'}
    assert rows['accessEnds']['companion']['kind'] == 'date'
    assert rows['syncFiles']['disabledOptions']['Office server'] == 'Choose the office server folder in this row first'
    assert rows['syncFiles']['companion']['kind'] == 'folder'


def test_a_choice_missing_its_value_is_refused_not_stored(pcs):
    pcs('A')
    with pytest.raises(ValueError, match='project end date'):
        settings_owner.preference_scope().change({'Account.Access ends': 'When the project ends'})
    with pytest.raises(ValueError, match='office server folder'):
        settings_owner.preference_scope().change({'Account.Sync .archhub files': 'Office server'})
    assert _rows()['accessEnds']['value'] == 'Never' and _rows()['syncFiles']['value'] == 'ArchHub account'


def test_office_server_folder_set_in_the_row_moves_the_sessions_folder(pcs, tmp_path):
    pcs('A')
    office = tmp_path / 'OfficeServer'
    office.mkdir()
    _session('Office plan')
    settings_owner.preference_scope().change({'Account.Office server folder': str(office)})
    assert 'Office server' not in _rows()['syncFiles']['disabledOptions']
    settings_owner.preference_scope().change({'Account.Sync .archhub files': 'Office server'})
    assert (office / 'ArchHub' / 'Sessions' / 'Office plan.archhub').is_file()
    assert _rows()['syncFiles']['value'] == 'Office server'


def _project(end=None):
    from nodelang.nograph_server import JsonFile, r_workspace_roots
    from types import SimpleNamespace
    folder = session_files.profile_directory().parent / 'Tower project'
    folder.mkdir(exist_ok=True)
    settings = session_files.profile_directory() / 'settings'
    roots = JsonFile(settings / 'workspaces.json', {})
    roots.write({'roots': [{'root_id': 'tower', 'path': str(folder), 'label': 'Tower'}], 'imported_legacy': True})
    server = SimpleNamespace(files={'settings': JsonFile(settings / 'settings.json', {}), 'workspaces': roots},
                             workspace_built_in=lambda: '')

    def call(action, **body):
        return r_workspace_roots(server, SimpleNamespace(body={'action': action, **body}))
    call('select', id='tower')
    return call


def test_project_end_date_lives_on_the_project_register_and_enables_the_choice(pcs):
    from datetime import date, timedelta
    pcs('A')
    call = _project()
    end = (date.today() + timedelta(days=120)).isoformat()
    answer = call('update-register', id='tower', expected={'number': '', 'override': False}, number='', override=False,
                  endDate=end)
    assert answer['register']['endDate'] == end
    with pytest.raises(Exception, match='from today on'):
        call('update-register', id='tower', expected=answer['register'], number='', override=False, endDate='2001-01-01')
    rows = _rows()
    assert rows['accessEnds']['disabledOptions'] == {} and rows['accessEnds']['companion']['value'] == end
    settings_owner.preference_scope().change({'Account.Access ends': 'When the project ends'})
    sent = []

    def cloud(method, path, body=None):
        sent.append(body)
        return {'companies': [{'id': 'c1', 'is_current': True}]} if path.endswith('mine') else {'email': 'x'}
    settings_owner.SettingsOwner(None, cloud=cloud, dependencies=object()).invitePerson('x@studio.example')
    assert sent[-1]['access_until'] == end and 'access_days' not in sent[-1]


def test_a_relative_session_path_is_refused_and_nothing_lands_under_the_repo(pcs, tmp_path, monkeypatch):
    from pathlib import Path
    from nodelang.cloud_session import cloud_session_path
    from nodelang.cloud_signin import write_cloud_session
    pcs('A')
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match='absolute'):
        write_cloud_session(Path('brain') / 'cloud.json', {'email': 'qa@example.org'})
    assert not (tmp_path / 'brain').exists()
    state = session_files.profile_directory().resolve()
    assert state in cloud_session_path().resolve().parents  # the account session lives in the profile folder
    repo = Path(__file__).resolve().parents[2]
    assert not (repo / 'brain' / 'cloud.json').exists()  # and nothing at the repository root


def test_an_invite_carries_the_access_period(pcs):
    pcs('A', accessEnds='30 days', inviteRole='Member')
    sent = []

    def cloud(method, path, body=None):
        sent.append((method, path, body))
        if path == '/v1/companies/mine':
            return {'companies': [{'id': 'c1', 'is_current': True, 'role': 'owner'}]}
        return {'email': body['email']}
    owner = settings_owner.SettingsOwner(None, cloud=cloud, dependencies=object())
    owner.invitePerson('new@studio.example')
    assert sent[-1] == ('POST', '/v1/companies/c1/invites', {'email': 'new@studio.example', 'role': 'member', 'access_days': 30})


def test_never_sends_no_access_period(pcs):
    pcs('A', accessEnds='Never')
    sent = []

    def cloud(method, path, body=None):
        sent.append(body)
        return {'companies': [{'id': 'c1', 'is_current': True}]} if path.endswith('mine') else {'email': 'x'}
    settings_owner.SettingsOwner(None, cloud=cloud, dependencies=object()).invitePerson('x@studio.example')
    assert 'access_days' not in sent[-1]


def test_a_locked_office_value_replaces_the_members_and_refuses_an_edit(pcs):
    pcs('A', lenUnit='Millimetres')
    file = settings_owner._settings_file()
    settings_owner.apply_office_policy({'locked': True, 'values': {'lenUnit': 'Metres'}, 'company_id': 'c1'}, 'member', file)
    assert _rows()['lenUnit']['value'] == 'Metres'
    assert _rows()['policyLock']['value'] == settings_owner.OFFICE_LOCKED
    with pytest.raises(ValueError, match='locked by your office admin'):
        settings_owner.preference_scope().change({'Projects.Length': 'Feet and inches'})
    settings_owner.apply_office_policy({'locked': False, 'values': {'lenUnit': 'Metres'}}, 'member', file)
    settings_owner.preference_scope().change({'Projects.Length': 'Feet and inches'})
    assert _rows()['lenUnit']['value'] == 'Feet and inches'


def test_an_admin_locking_publishes_the_offices_values(pcs, monkeypatch):
    pcs('A', lenUnit='Metres')
    sent = []

    def cloud(method, path, body=None):
        sent.append((method, path, body))
        if path == '/v1/companies/mine':
            return {'companies': [{'id': 'c1', 'is_current': True, 'role': 'admin'}]}
        if method == 'GET':  # the office's current policy, read before the PUT so its run-mode lock is kept
            return {'locked': False, 'values': {}}
        return {'locked': body['locked'], 'values': body['values']}
    monkeypatch.setattr(settings_owner, 'cloud_call', cloud)
    settings_owner.preference_scope().change({'Account.Office policy': settings_owner.OFFICE_LOCKED})
    method, path, body = sent[-1]
    assert (method, path, body['locked'], body['values']['lenUnit']) == ('PUT', '/v1/companies/c1/policy', True, 'Metres')
    assert _rows()['policyLock']['value'] == settings_owner.OFFICE_LOCKED


def test_a_member_cannot_lock_the_office(pcs, monkeypatch):
    pcs('A')
    monkeypatch.setattr(settings_owner, 'cloud_call', lambda method, path, body=None: {
        'companies': [{'id': 'c1', 'is_current': True, 'role': 'member'}]})
    with pytest.raises(ValueError, match='Only an office owner or admin'):
        settings_owner.preference_scope().change({'Account.Office policy': settings_owner.OFFICE_LOCKED})
    assert _rows()['policyLock']['value'] == settings_owner.OFFICE_OPEN


# F426 (D-051 NEWPC-PORTABILITY): the rest of the work moves with the account, and nothing is overwritten.
from nodelang import workshop_mailbox, workshop_tasks  # noqa: E402


def _task(task_id, title, status='open', owner=None, session=''):
    with workshop_mailbox.application_history() as history:
        workshop_tasks._write(history, "INSERT INTO workshop_tasks(id,title,status,owner,created_by,created_at,updated_at,"
                              "session_path,revision) VALUES(?,?,?,?,?,?,?,?,1)",
                              (task_id, title, status, owner, 'qa', '2026-12-03T10:00:00', '2026-12-03T10:00:00',
                               session or None))


def _tasks():
    with workshop_mailbox.application_history(read_only=True) as history:
        workshop_tasks._ensure(history)
        return {row[0]: row[1:] for row in history._db.execute(
            "SELECT id,title,status,owner,archived,session_path FROM workshop_tasks")}


@pytest.fixture
def every(pcs, monkeypatch):
    monkeypatch.setattr(workshop_tasks, 'follow_tasks_to_account', lambda delay=0: None)  # the test restores by hand
    settings_owner.register_settings_sync()
    workshop_tasks.register_tasks_sync()
    yield pcs
    account_sync._NAMESPACES.pop('tasks/', None)


def test_new_pc_gets_files_by_default_with_no_setting(every):
    every('A')
    document = _session('Default follows')[0]
    account_sync.pull_and_restore('sessions/')
    assert 'sessions/' + document['id'] + '.archhub' in every.cloud.items


def test_registered_workspaces_move_and_a_missing_folder_shows_unavailable(every, tmp_path):
    every('A')
    folder = tmp_path / 'Project X'
    folder.mkdir()
    settings_owner._workspaces_file().write({'roots': [
        {'root_id': 'workspace:1', 'label': 'Project X', 'path': str(folder), 'privacy': 'private',
         'state': 'registered', 'available': True, 'identity': [1, 2], 'readOnly': True},
        {'root_id': 'workspace:2', 'label': 'Old disk', 'path': str(tmp_path / 'gone'), 'privacy': 'private',
         'state': 'registered', 'available': True}]})
    account_sync.pull_and_restore('settings/')
    every('B')
    account_sync.pull_and_restore('settings/')
    roots = {row['root_id']: row for row in settings_owner._workspaces_file().read()['roots']}
    assert roots['workspace:1']['readOnly'] is True and roots['workspace:1']['available'] is True
    assert 'identity' not in roots['workspace:1']  # which disk holds it is the other PC's
    assert roots['workspace:2']['available'] is False


def test_an_unsent_local_edit_goes_up_and_is_never_overwritten(every):
    every('A')
    settings_owner._workspaces_file().write({'roots': [{'root_id': 'workspace:1', 'label': 'First', 'path': 'C:/x'}]})
    account_sync.pull_and_restore('settings/')
    settings_owner._workspaces_file().write({'roots': [{'root_id': 'workspace:1', 'label': 'Renamed', 'path': 'C:/x'}]})
    assert account_sync.pull_and_restore('settings/')['settings/']['uploaded'] == 1  # the edit whose follow was missed
    assert settings_owner._workspaces_file().read()['roots'][0]['label'] == 'Renamed'
    every('B')
    account_sync.pull_and_restore('settings/')
    assert settings_owner._workspaces_file().read()['roots'][0]['label'] == 'Renamed'


def test_tasks_move_with_their_session_and_a_claim_stays_on_its_pc(every):
    every('A')
    document, path = _session('Tower massing')
    _task('t1', 'Tower massing', status='claimed', owner='agent-on-A', session=str(path))
    _task('t2', 'Facade study', status='done')
    account_sync.pull_and_restore()
    every('B')
    account_sync.pull_and_restore()
    held = _tasks()
    assert held['t1'][:3] == ('Tower massing', 'open', None)  # A's agent is not on B
    assert held['t2'][1] == 'done'
    assert held['t1'][4] == str(session_files.sessions_directory() / 'Tower massing.archhub')
    assert session_files.read_document(held['t1'][4])['id'] == document['id']


def test_a_task_removed_on_one_pc_is_archived_not_deleted_on_the_other(every):
    every('A')
    _task('t3', 'Old option')
    account_sync.pull_and_restore('tasks/')
    every('B')
    account_sync.pull_and_restore('tasks/')
    every('A')
    account_sync.delete('tasks/t3.json')
    every('B')
    assert account_sync.pull_and_restore('tasks/')['tasks/']['dropped'] == 1
    assert _tasks()['t3'][3] == 1


def test_a_wrapped_secret_opens_only_for_its_account_on_any_pc(every, monkeypatch):
    keys = {'qa': b'k' * 32, 'other': b'o' * 32}
    owner = {'name': 'qa'}
    monkeypatch.setattr(account_sync, '_account', lambda: owner['name'])
    every.cloud.wrap = lambda: (200, {'key_b64': base64.b64encode(keys[owner['name']]).decode()})
    original = every.cloud.__class__.__call__
    monkeypatch.setattr(every.cloud.__class__, '__call__', lambda self, method, url, bearer=None, body=None:
                        self.wrap() if url.endswith('/v1/account-sync/wrap-key') else original(self, method, url, bearer, body))
    account_sync._WRAP_KEYS.clear()
    every('A')
    sealed = account_sync.wrap(b'link key bytes')
    assert b'link key bytes' not in sealed
    every('B')
    account_sync._WRAP_KEYS.clear()  # another PC: a new process asks the account again
    assert account_sync.unwrap(sealed) == b'link key bytes'
    owner['name'] = 'other'
    with pytest.raises(ValueError, match='another account'):
        account_sync.unwrap(sealed)
    monkeypatch.setattr(account_sync._cloud, '_session', lambda _o: (None, ''))  # signed out
    account_sync._WRAP_KEYS.clear()
    with pytest.raises(account_sync.KeyUnavailable):
        account_sync.wrap(b'x')


def test_a_workspace_change_follows_the_account_even_before_the_server_registered_settings(pcs, monkeypatch):
    """F426: a process that never ran the server start (the workspace access action, an agent process) still follows;
    the restore thread used to die on KeyError 'settings/' and the change silently stayed on this PC."""
    pcs('A')
    monkeypatch.delitem(account_sync._NAMESPACES, 'settings/', raising=False)
    # The follow runs inline, so a crash in it fails this test instead of vanishing with a daemon thread.
    monkeypatch.setattr(settings_owner.threading, 'Thread',
                        lambda target, args=(), **_kw: types.SimpleNamespace(start=lambda: target(*args)))
    settings_owner._workspaces_file().write({'roots': [{'root_id': 'workspace:9', 'label': 'Follows', 'path': 'C:/x'}]})
    settings_owner.follow_settings_files()
    assert 'settings/workspaces.json' in pcs.cloud.items


def test_a_restore_of_a_namespace_no_owner_registered_is_skipped_not_crashed(pcs):
    pcs('A')
    assert account_sync.pull_and_restore('nobody/') == {'nobody/': {'skipped': 'no owner registered'}}


def test_joining_the_account_keeps_the_workspaces_only_this_pc_had(every):
    every('A')
    settings_owner._workspaces_file().write({'roots': [{'root_id': 'workspace:1', 'label': 'On A', 'path': 'C:/a'}]})
    account_sync.pull_and_restore('settings/')
    every('B')
    settings_owner._workspaces_file().write({'roots': [{'root_id': 'workspace:2', 'label': 'On B', 'path': 'C:/b'}]})
    account_sync.pull_and_restore('settings/')
    assert {row['label'] for row in settings_owner._workspaces_file().read()['roots']} == {'On A', 'On B'}
    every('A')
    account_sync.pull_and_restore('settings/')
    assert {row['label'] for row in settings_owner._workspaces_file().read()['roots']} == {'On A', 'On B'}


def test_a_first_restore_cut_short_keeps_what_it_already_agreed(every, monkeypatch):
    every('A')
    _task('t1', 'Moves first')
    _session('Big file')
    sessions = account_sync._NAMESPACES.pop('sessions/')
    account_sync._NAMESPACES['sessions/'] = sessions  # the server's order: tasks before the session files
    real = every.cloud.__call__

    def closes_on_a_session(method, url, bearer=None, body=None):
        if body and str(body.get('logical_path', '')).startswith('sessions/'):
            raise SystemExit('the app closed')
        return real(method, url, bearer=bearer, body=body)
    monkeypatch.setattr(account_sync, '_http', closes_on_a_session)
    with pytest.raises(SystemExit):
        account_sync.pull_and_restore()
    assert 'tasks/t1.json' in account_sync._state()['base']


# ----------------------------------------------- the sync file itself --

def _windows_holds(monkeypatch, owner, operation, times=10 ** 6):
    """owner.operation on the sync file fails the first `times` tries, as Windows fails it while another holds it."""
    real, tries = getattr(owner, operation), []

    def held(*args, **kwargs):
        if len(tries) < times and 'sync-state.json' in [os.path.basename(str(arg)) for arg in args]:
            tries.append(True)
            raise PermissionError(13, 'Access is denied', 'sync-state.json', 5)
        return real(*args, **kwargs)
    monkeypatch.setattr(owner, operation, held)
    return tries


def _unreached(*_args, **_kwargs):
    raise OSError('the account is not reached')


def test_the_sync_file_held_twice_is_replaced_on_the_third_try_and_leaves_no_temporary(pcs, monkeypatch):
    pcs('A')
    state = account_sync._state()
    state['base']['x/a'] = '1'
    tries = _windows_holds(monkeypatch, os, 'replace', 2)
    assert account_sync._save_state(state) is True
    assert len(tries) == 2
    path = account_sync._state_path()
    assert account_sync._state()['base'] == {'x/a': '1'}
    assert list(path.parent.glob('*.tmp')) == []
    before = path.read_bytes()
    _windows_holds(monkeypatch, os, 'replace')  # for good
    state['base']['x/b'] = '2'
    assert account_sync._save_state(state) is False
    assert path.read_bytes() == before
    assert list(path.parent.glob('*.tmp')) == []


def test_a_sync_file_that_cannot_be_read_is_left_as_it_is_and_the_next_restore_puts_it_right(two, monkeypatch):
    logical, on_a, _on_b = _on_both(two)
    two('A')
    before, head = account_sync._state_path().read_bytes(), two.cloud.items[logical]
    with monkeypatch.context() as stuck:
        _windows_holds(stuck, session_files.Path, 'read_bytes')
        _save(on_a, 'Tower from A')  # the canvas is saved
        two.sent()
        _restore()
        with pytest.raises(PermissionError):
            account_sync._state()  # not taken for an empty file
    assert account_sync._state_path().read_bytes() == before
    assert session_files.read_document(on_a)['title'] == 'Tower from A'
    assert two.cloud.items[logical] == head
    _restore()
    two.sent()
    assert json.loads(two.cloud.items[logical][1])['title'] == 'Tower from A'
    assert _titles() == ['Tower from A']
    assert account_sync._state()['base'][logical] == two.cloud.items[logical][0]


def test_an_upload_that_landed_without_its_agreement_costs_no_copy_and_no_edit(two, monkeypatch):
    logical, on_a, _on_b = _on_both(two)
    two('A')
    with monkeypatch.context() as stuck:
        _windows_holds(stuck, os, 'replace')
        _save(on_a, 'Tower from A')
        two.sent()
    assert json.loads(two.cloud.items[logical][1])['title'] == 'Tower from A'  # it landed
    _save(on_a, 'Tower from A again')
    two.lost()
    _restore()
    two.sent()
    assert _titles() == ['Tower from A again']
    assert json.loads(two.cloud.items[logical][1])['title'] == 'Tower from A again'


def test_a_plain_item_changed_after_an_unrecorded_upload_is_not_put_back(pcs, monkeypatch):
    pcs('A')
    monkeypatch.setenv('COMPUTERNAME', 'A')
    held = {'plain/a.json': b'1'}
    monkeypatch.setitem(account_sync._NAMESPACES, 'plain/', {})  # taken out again after the test
    account_sync.register('plain/', items=lambda: {path: ({}, content) for path, content in held.items()},
                          cache=held.__setitem__, drop=held.pop, conflict_copies=False)
    assert account_sync.put('plain/a.json', b'1')
    held['plain/a.json'] = b'2'
    with monkeypatch.context() as stuck:
        _windows_holds(stuck, os, 'replace')
        assert account_sync.put('plain/a.json', b'2')  # it is on the account
    held['plain/a.json'] = b'3'
    account_sync.pull_and_restore('plain/')
    assert held == {'plain/a.json': b'3'}
    assert pcs.cloud.items['plain/a.json'][1] == b'3'


def test_a_removal_the_account_took_is_not_sent_again_over_a_newer_save(two, monkeypatch):
    monkeypatch.setattr(account_sync, '_OWED', type(account_sync._OWED)())
    logical, on_a, on_b = _on_both(two)
    two('A')
    session_files.Path(on_a).unlink()
    with monkeypatch.context() as stuck:
        _windows_holds(stuck, session_files.Path, 'read_bytes')
        assert account_sync.delete(logical) is True  # the account has it; only this PC's record is owed
    two('B')
    _save(on_b, 'Tower edited on B')
    two.sent()
    two('A')
    _restore()
    assert two.cloud.items[logical][2] is False
    assert _titles() == ['Tower edited on B']
    assert not account_sync._OWED
    two('B')
    _restore()
    assert two.cloud.items[logical][2] is False
    assert _titles() == ['Tower edited on B']


def test_a_removal_made_while_the_sync_file_is_held_is_sent_and_stays_removed(two, monkeypatch):
    monkeypatch.setattr(account_sync, '_OWED', {})
    logical, on_a, _on_b = _on_both(two)
    two('A')
    session_files.Path(on_a).unlink()
    with monkeypatch.context() as stuck:
        _windows_holds(stuck, session_files.Path, 'read_bytes')
        stuck.setattr(account_sync, '_http', _unreached)
        assert account_sync.delete(logical) is False
    _restore()
    assert two.cloud.items[logical][2] is True
    assert _titles() == []
    assert logical not in account_sync._state()['base']
    assert account_sync._OWED == {}


@pytest.mark.parametrize('content', [b'{"qa": {"base": ', b'[1]', b''])
def test_a_sync_file_that_is_not_valid_is_set_aside_once_and_never_written_over(pcs, content):
    pcs('A')
    path = account_sync._state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    for _start in range(3):
        assert account_sync._state()['base'] == {}
    [aside] = path.parent.glob('sync-state.unreadable-*.json')
    assert aside.read_bytes() == content and not path.exists()


def test_a_save_lays_only_its_own_changes_over_what_another_wrote_meanwhile(pcs):
    pcs('A')
    first = account_sync._state()
    first['marks']['replaced'] = [['sessions/a', '1']]
    first['pending_delete'].add('sessions/gone')
    account_sync._save_state(first)
    slow, other = account_sync._state(), account_sync._state()  # slow: a restore that holds its state over a fetch
    other['marks']['replaced'] = [['sessions/b', '2']]
    other['pending_delete'].discard('sessions/gone')
    account_sync._save_state(other)
    slow['base']['sessions/c'] = '3'
    account_sync._save_state(slow)
    held = account_sync._state()
    assert held['marks']['replaced'] == [['sessions/b', '2']]  # removed stays removed, added is not dropped
    assert held['pending_delete'] == set()
    assert held['base'] == {'sessions/c': '3'}


_WRITER = '''
import sys, time
from pathlib import Path
from nodelang import account_sync
account_sync._account = lambda: 'qa'
mine, go, holds, limit = sys.argv[1], Path(sys.argv[2]), sys.argv[3] == 'holds', float(sys.argv[4])
account_sync._state()  # everything is imported before the start
(go.parent / ('ready-' + mine)).write_text('')
until = time.monotonic() + limit
while not go.exists():
    assert time.monotonic() < until
    time.sleep(.01)
state = account_sync._state()
for number in range(100):
    if not holds:
        state = account_sync._state()
    old, new = '%s/old%d' % (mine, number), '%s/new%d' % (mine, number)
    state['base'].pop(old)
    state['base'][new] = str(number)
    state['pending_delete'].discard(old)
    state['pending_delete'].add(new)
    state['marks']['replaced'].remove([old, 'sha'])
    state['marks']['replaced'].append([new, 'sha'])
    assert account_sync._save_state(state)
'''


def test_two_processes_writing_at_once_lose_nothing_and_bring_nothing_back(pcs, tmp_path):
    limit = 120
    pcs('A')
    start = account_sync._state()
    for name in ('app', 'mcp'):
        for number in range(100):
            old = '%s/old%d' % (name, number)
            start['base'][old] = 'sha'
            start['pending_delete'].add(old)
            start['marks'].setdefault('replaced', []).append([old, 'sha'])
    account_sync._save_state(start)
    go = tmp_path / 'go'
    environment = {**os.environ, 'PYTHONPATH': str(session_files.Path(account_sync.__file__).parents[1])}
    writers = [subprocess.Popen([sys.executable, '-c', _WRITER, name, str(go), how, str(limit)], env=environment)
               for name, how in (('app', 'holds'), ('mcp', 'reads'))]
    try:
        until = time.monotonic() + limit
        while not all((tmp_path / ('ready-' + name)).exists() for name in ('app', 'mcp')):
            assert time.monotonic() < until and all(writer.poll() is None for writer in writers)
            time.sleep(.05)
        go.write_text('')
        assert [writer.wait(timeout=limit) for writer in writers] == [0, 0]
    finally:
        for writer in writers:
            writer.kill()
    held = account_sync._state()
    expected = {'%s/new%d' % (name, number) for name in ('app', 'mcp') for number in range(100)}
    assert set(held['base']) == expected
    assert held['pending_delete'] == expected
    assert sorted(path for path, _sha in held['marks']['replaced']) == sorted(expected)


def test_a_save_landing_during_a_restore_is_kept_and_reaches_the_account(two, monkeypatch):
    _logical, on_a, on_b = _on_both(two)
    assert on_b.is_file()  # a new canvas still arrives
    two('A')
    _save(on_a, 'Tower from A')
    two.sent()
    two('B')
    real, saved = session_files._account_cache, []

    def save_first(logical, content, *seen):  # the save lands after the re-read and before the write
        if not saved:
            _save(on_b, 'Tower from B')
            saved.append(on_b.read_bytes())
        return real(logical, content, *seen)
    monkeypatch.setattr(session_files, '_account_cache', save_first)  # a save re-registers the hooks from the module
    session_files.register_sessions_sync()
    _restore()
    assert saved and on_b.read_bytes() == saved[0]
    two.sent()
    _restore()  # the next pass compares again: B's save is kept, whichever version wins
    two.sent()
    assert any(title.startswith('Tower from B') for title in _titles()), _titles()
