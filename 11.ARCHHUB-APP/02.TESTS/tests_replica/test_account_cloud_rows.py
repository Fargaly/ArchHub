"""Settings > Account rows that live on the ArchHub account (D-055): Brain follows your account, Sync .archhub files,
Office policy, Access ends. Two disposable profiles share one fake account cloud, as two PCs share one account."""
import base64
import gzip
import hashlib
import json
import types

import pytest

from nodelang import account_sync, brain_files, session_files, settings_owner


class Cloud:
    """The account's two cloud owners this slice talks to: /v1/brain/sync (LWW by hlc) and /v1/account-sync/*."""

    def __init__(self):
        self.brain, self.items, self.seq, self.sent = {}, {}, 0, []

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
            return 200, {'items': [{'logical_path': path, 'sha256': sha, 'deleted': deleted}
                                   for path, (sha, _content, deleted) in self.items.items()]}
        if route == '/v1/account-sync/item':
            self.seq += 1
            if body.get('deleted'):
                self.items[body['logical_path']] = ('', b'', True)
                return 200, {'sha256': ''}
            content = gzip.decompress(base64.b64decode(body['content_b64']))
            sha = hashlib.sha256(content).hexdigest()
            self.items[body['logical_path']] = (sha, content, False)
            return 200, {'sha256': sha}
        if route.startswith('/v1/account-sync/blob/'):
            sha = route.split('/blob/', 1)[1].split('?', 1)[0]
            content = next(c for s, c, _d in self.items.values() if s == sha)
            return 200, {'content_b64': base64.b64encode(gzip.compress(content)).decode()}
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
    document = session_files.new_document(title)
    path = session_files.write_document(session_files.document_path(session_files.sessions_directory(), document), document)
    return document, path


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
