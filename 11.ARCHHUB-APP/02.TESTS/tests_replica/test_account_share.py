"""A second ArchHub account works on a shared session (F426, D-067): two disposable profiles, two accounts, one
fake account cloud with the share route. Prior art: Google Drive / Figma share by email."""
import base64
import gzip
import hashlib
import json

import pytest

from nodelang import account_sync, library_engines, session_files


class Cloud:
    """/v1/account-sync/* for many accounts (bearer = account), with shares as the cloud owner keeps them."""

    def __init__(self):
        self.items, self.shares = {}, {}

    def _target(self, me, path, need):
        if not path.startswith('shared/'):
            return me, path
        _shared, owner, owned = path.split('/', 2)
        return (owner, owned) if self.shares.get((owner, owned, me + '@qa.test')) in need else None

    def __call__(self, method, url, bearer=None, body=None):
        me, route = bearer, url.split('https://x', 1)[1]
        if route.startswith('/v1/account-sync/manifest'):
            rows = [{'logical_path': p, 'sha256': sha, 'deleted': gone}
                    for (owner, p), (sha, _c, gone) in self.items.items() if owner == me]
            for (owner, path, email), role in self.shares.items():
                if email == me + '@qa.test':
                    sha, _c, gone = self.items.get((owner, path), ('', b'', True))
                    dead = gone or role == 'removed'
                    rows.append({'logical_path': 'shared/' + owner + '/' + path, 'sha256': '' if dead else sha,
                                 'deleted': dead, 'role': role})
            return 200, {'items': rows}
        if route == '/v1/account-sync/share':
            self.shares[(me, body['logical_path'], body['grantee_email'])] = (
                'removed' if method == 'DELETE' else body['role'])
            return 200, {'grantee_email': body['grantee_email'], 'role': body['role']}
        if route == '/v1/account-sync/item':
            held = self._target(me, body['logical_path'], ('editor',))
            if held is None:
                return 403, {'detail': 'account_share_not_granted'}
            content = gzip.decompress(base64.b64decode(body['content_b64']))
            sha = hashlib.sha256(content).hexdigest()
            if held[0] != me and self.items[held][0] not in (body['base_sha256'], sha):
                return 409, {'error': 'account_share_conflict', 'head_sha256': self.items[held][0]}
            self.items[held] = (sha, content, False)
            return 200, {'sha256': sha}
        if route.startswith('/v1/account-sync/blob/'):
            path = route.split('logical_path=', 1)[1].replace('%2F', '/').replace('+', ' ')
            held = self._target(me, path, ('viewer', 'editor'))
            if held is None:
                return 403, {}
            return 200, {'content_b64': base64.b64encode(gzip.compress(self.items[held][1])).decode()}
        return 404, {}


@pytest.fixture
def pcs(tmp_path, monkeypatch):
    cloud, current = Cloud(), {}
    monkeypatch.setattr(account_sync, '_http', cloud)
    monkeypatch.setattr(account_sync, '_access', type('A', (), {'check': lambda self: {'admitted': True}})())
    monkeypatch.setattr(account_sync._cloud, '_session', lambda _o: (current['account'], 'https://x'))
    monkeypatch.setattr(account_sync, '_account', lambda: current['account'])
    session_files.register_sessions_sync()

    def on(account):
        """This process becomes ``account`` on its own PC (own state folder); session files stay on the PC."""
        current['account'] = account
        monkeypatch.setenv('ARCHHUB_TEST_STATE_DIR', str(tmp_path / account))
        path = session_files.profile_directory() / 'settings' / 'settings.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'syncFiles': 'Off'}), encoding='utf-8')
    on.cloud = cloud
    return on


def _session(title, folder=None):
    document = session_files.new_document(title)
    directory = folder or session_files.sessions_directory()
    path = session_files.write_document(session_files.document_path(directory, document), document)
    return document, session_files.Path(path)


def _share(path, role='Editor', data_class='Not client data'):
    """The Share session node's engine, as the Approve card releases it."""
    from nodelang.hook_decision import _RELEASING
    token = _RELEASING.set(True)
    try:
        return library_engines.share_session_engine(
            {'session': str(path), 'email': 'colleague@qa.test', 'role': role, 'data_class': data_class}, {})
    finally:
        _RELEASING.reset(token)


def _edit(path, title):
    document = json.loads(path.read_bytes())
    path.write_text(json.dumps({**document, 'title': title}), encoding='utf-8')  # a raw edit: no follow thread


def test_the_share_node_is_an_effect_behind_the_approve_card():
    item = library_engines.LIBRARY_ITEM_ENGINES['share_session']
    assert item['approvalRequired'] is True and item['effect'] is True
    assert 'account.share' not in library_engines.PURE_LIBRARY_ENGINES
    assert {'session', 'email', 'role', 'data_class'} <= {row['id'] for row in item['paramDefs']}


def test_a_share_always_waits_for_the_approve_card_even_without_the_flag(pcs):
    """Finding 1: a share node with no approvalRequired flag still holds; the engine itself refuses unreleased."""
    from nodelang.enforce import guard_effect
    pcs('owner@qa.test')
    path = _session('Unflagged share')[1]
    with pytest.raises(ValueError, match='Approve'):
        library_engines.share_session_engine({'session': str(path), 'email': 'colleague@qa.test', 'role': 'Editor',
                                              'data_class': 'Not client data'}, {})
    doc = session_files.new_document('Share it')
    doc['nodes'] = [{'id': 's', 'type': 'account.share', 'title': 'Share', 'position': {'x': 0, 'y': 0},
                     'params': {'session': str(path), 'email': 'colleague@qa.test', 'role': 'Editor',
                                'data_class': 'Not client data'}}]
    ran = session_files.SessionFiles().dispatch({'action': 'run', 'document': doc}, invoke=guard_effect)
    assert ran['results']['s']['status'] == 'Waiting for approval' and ran.get('approvalId'), ran
    assert not pcs.cloud.items, 'nothing reached the account before Approve'


def test_a_shared_session_lands_in_the_colleagues_sessions_folder_and_not_on_their_own_account(pcs):
    pcs('owner')
    document, path = _session('Tower massing')
    assert _share(path, role='Viewer')[1] == 'Shared with colleague@qa.test'
    pcs('colleague')
    assert account_sync.pull_and_restore('shared/')['shared/']['pulled'] == 1
    arrived = session_files.sessions_directory() / 'Tower massing.archhub'
    assert arrived.read_bytes() == path.read_bytes()
    assert document['id'] not in session_files._account_files()          # theirs, never uploaded as the colleague's
    assert not [key for key in pcs.cloud.items if key[0] == 'colleague']


def test_an_editors_change_reaches_the_owner(pcs):
    pcs('owner')
    document, path = _session('Plan A')
    _share(path)
    pcs('colleague')
    account_sync.pull_and_restore('shared/')
    copy = session_files.sessions_directory() / 'Plan A.archhub'
    _edit(copy, 'Plan A (colleague)')
    assert account_sync.pull_and_restore('shared/')['shared/']['uploaded'] == 1
    assert json.loads(pcs.cloud.items[('owner', 'sessions/' + document['id'] + '.archhub')][1])['title'] == \
        'Plan A (colleague)'


def test_a_conflicting_edit_keeps_both_and_never_overwrites_the_owner(pcs):
    pcs('owner')
    document, path = _session('Plan B')
    _share(path)
    pcs('colleague')
    account_sync.pull_and_restore('shared/')
    _edit(session_files.sessions_directory() / 'Plan B.archhub', 'Plan B colleague')
    pcs('owner')
    _edit(path, 'Plan B owner')
    assert account_sync.put('sessions/' + document['id'] + '.archhub', path.read_bytes())
    pcs('colleague')
    counts = account_sync.pull_and_restore('shared/')['shared/']
    assert counts['kept'] == 1 and counts['pulled'] == 1
    titles = sorted(session_files.read_document(p)['title'] for p in session_files.sessions_directory().glob('*.archhub'))
    assert titles == ['Plan B colleague (my copy)', 'Plan B owner']           # both kept, the user chooses
    assert json.loads(pcs.cloud.items[('owner', 'sessions/' + document['id'] + '.archhub')][1])['title'] == 'Plan B owner'


def test_a_shared_session_never_writes_over_the_colleagues_own_file_with_that_id(pcs):
    pcs('owner')
    _document, path = _session('Plan C')
    _share(path)
    pcs('colleague')
    mine = {**json.loads(path.read_bytes()), 'title': 'Plan C mine'}
    (session_files.sessions_directory() / 'Plan C.archhub').write_text(json.dumps(mine), encoding='utf-8')
    account_sync.pull_and_restore('shared/')
    titles = sorted(session_files.read_document(p)['title'] for p in session_files.sessions_directory().glob('*.archhub'))
    assert titles == ['Plan C', 'Plan C mine (my copy)']


def test_a_kept_copy_of_a_shared_canvas_has_its_automations_off(pcs):
    pcs('owner')
    _document, path = _session('Plan D')
    _share(path)
    pcs('colleague')
    schedule = {'id': 't', 'type': 'trigger.schedule', 'item': 'tr_schedule',
                'params': {'every_seconds': '600', 'armed': True}, 'position': {'x': 0, 'y': 0}}
    mine = {**json.loads(path.read_bytes()), 'title': 'Plan D mine', 'nodes': [schedule]}
    arrived = session_files.sessions_directory() / 'Plan D.archhub'
    arrived.write_text(json.dumps(mine), encoding='utf-8')
    account_sync.pull_and_restore('shared/')
    held = [session_files.read_document(p) for p in session_files.sessions_directory().glob('*.archhub')]
    kept = next(document for document in held if document['title'] == 'Plan D mine (my copy)')
    assert kept['nodes'][0]['params']['armed'] is False
    assert arrived.read_bytes() == path.read_bytes()  # the shared canvas is as its owner saved it


def test_a_client_file_is_shared_only_when_the_card_names_client_data(pcs, tmp_path):
    pcs('owner')
    folder = tmp_path / '20.CLIENTS' / 'P-1'
    folder.mkdir(parents=True)
    _document, path = _session('Client scheme', folder)
    with pytest.raises(ValueError, match='client data'):
        _share(path)
    assert pcs.cloud.shares == {}
    assert _share(path, data_class=session_files.CLIENT_DATA)[1] == 'Shared with colleague@qa.test'


def test_ending_the_share_removes_an_untouched_copy(pcs):
    pcs('owner')
    _document, path = _session('Old option')
    _share(path)
    pcs('colleague')
    account_sync.pull_and_restore('shared/')
    pcs('owner')
    assert _share(path, role='Remove')[1] == 'Stopped sharing with colleague@qa.test'
    pcs('colleague')
    assert account_sync.pull_and_restore('shared/')['shared/']['dropped'] == 1
    assert not list(session_files.sessions_directory().glob('*.archhub'))
