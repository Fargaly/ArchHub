"""Group approve card (approvals triage design rev 11, §4.3.1, §4.3.9, §13): cards of one kind from one asker show as
one group card he decides once. Real code paths only: the real approval file in a temp profile, the real permit take,
the real WhatsApp decision loop over a temp bridge store."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path

import pytest

import founder_decision

from nodelang import whatsapp_approvals as wa
from nodelang import whatsapp_link


@pytest.fixture(autouse=True)
def bridge_signs(monkeypatch):
    """The rows here play what the spawned bridge signed (test-only signing helper, D-085 rev 2)."""
    founder_decision.bridge_signs_rows(monkeypatch)

GROUP_CHAT = "1203630@g.us"
FOUNDER = ["971500000001@s.whatsapp.net"]


@pytest.fixture(autouse=True)
def profile(tmp_path, monkeypatch):
    for name in ('LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'HOME', 'TEMP', 'TMP'):
        monkeypatch.setenv(name, str(tmp_path / name))
        (tmp_path / name).mkdir()
    monkeypatch.delenv('ARCHHUB_TEST_STATE_DIR', raising=False)


def _hd():
    from nodelang import hook_decision
    return hook_decision


def _rows():
    return json.loads(_hd()._ask_path(os.environ).read_text(encoding='utf-8'))['holds']


def _delete(name, session='session-a', rule='founder-data-delete', tmp=None):
    """One held delete, made the way decide() makes it."""
    hd = _hd()
    target = Path(tmp or os.environ['TEMP']) / name
    event = {'tool': 'Bash', 'input': {'command': 'rm -rf "%s"' % target}, 'vendor': 'claude-code',
             'session': session, 'cwd': str(target.parent)}
    digest = hd._call_digest(event, 'delete', rule)
    hold = hd._remember(event, 'delete', rule, digest, 'Claude: delete ' + name, os.environ,
                        replay={'kind': 'permit', 'tool': 'Bash', 'arguments': event['input'], 'cwd': str(target.parent)})
    assert hold
    return hold, digest


def _set_triage(hold, **values):
    hd = _hd()

    def change(path):
        held = hd._read_holds(path)
        held['holds'][hold].setdefault('triage', {}).update(values)
        hd._write_holds(path, held)
    hd._with_ask_file(os.environ, change)


def _legacy(count):
    """Cards as his store holds them today: no triage, no asker, no rule (made before both existed)."""
    # legacy-input fixture: these planted rows are deliberate migration input, as an older build left them
    hd = _hd()

    def change(path):
        held = hd._read_holds(path)
        for number in range(count):
            identity = 'app:ask:legacy%02d' % number
            held['holds'][identity] = {'id': identity, 'input_digest': 'd%02d' % number, 'status': 'pending',
                                       'at': time.time() + number, 'title': 'Delete', 'who': 'Claude', 'rule': None,
                                       'permit_open': False, 'replay': {'kind': 'permit', 'tool': 'Bash',
                                                                        'arguments': {'command': 'rm x%d' % number}}}
        hd._write_holds(path, held)
    hd._with_ask_file(os.environ, change)


# ---- T-KIND ----

def test_every_new_card_has_exactly_one_kind_and_a_legacy_card_reads_as_approval():
    hd = _hd()
    hold, _ = _delete('a')
    assert _rows()[hold]['triage']['kind'] == 'approval'                    # a delete is an effect with a preview
    event = {'tool': 'Write', 'input': {'file_path': 'x.txt'}, 'vendor': 'codex', 'session': 's'}
    other = hd._remember(event, 'write', 'tool-ask', hd._call_digest(event, 'write', 'tool-ask'), 'write', os.environ)
    assert _rows()[other]['triage']['kind'] == 'permission' and _rows()[other]['triage']['class'] == 'unsure'
    _legacy(1)
    legacy = hd._triage(_rows()['app:ask:legacy00'])
    assert (legacy['class'], legacy['priority'], legacy['kind']) == ('real', 'P1', 'approval')
    for card in hd.ask_reviews():
        assert card['cardKind'] in hd.CARD_KINDS and card['triage']['kind'] == card['cardKind']


def test_a_question_card_is_answered_never_approved():
    _hd()
    hold, digest = _delete('q')
    _set_triage(hold, kind='question')
    with pytest.raises(ValueError, match='reply with your answer'):
        founder_decision.ask_apply(hold, digest, 'approve')
    assert _rows()[hold]['status'] == 'pending'


# ---- T-FAILCLOSED ----

def test_missing_or_unknown_triage_fails_closed_to_real_p1_and_nothing_is_released(monkeypatch):
    hd = _hd()
    with monkeypatch.context() as patch:   # only this patch is undone; the temp profile stays
        patch.setattr(hd, 'founder_data_targeted', lambda *a, **k: (_ for _ in ()).throw(OSError('unreadable')))
        hold, _ = _delete('w')                                   # the triage could not be worked out: no field written
    assert 'triage' not in _rows()[hold]
    assert hd._triage(_rows()[hold])['class'] == 'real'
    other, _ = _delete('u')
    _set_triage(other, **{'class': 'unsure', 'reason': 'made-up-reason', 'kind': 'nonsense'})
    triage = hd._triage(_rows()[other])
    assert (triage['class'], triage['priority'], triage['kind']) == ('real', 'P1', 'approval')


def test_a_store_that_cannot_be_read_lists_no_group_and_releases_nothing(monkeypatch):
    hd = _hd()
    _delete('a'), _delete('b')
    groups = hd.ask_groups()
    assert len(groups) == 1
    with monkeypatch.context() as patch:   # only this patch is undone; the temp profile stays
        patch.setattr(hd, '_read_holds', lambda path: (_ for _ in ()).throw(OSError('busy')))
        assert hd.ask_groups() == []
        with pytest.raises(OSError):
            founder_decision.group_apply(groups[0]['id'], 'deny_all')
    assert {row['status'] for row in _rows().values()} == {'pending'}


# ---- T-GROUP-SNAPSHOT ----

def test_a_group_freezes_its_members_when_shown_and_later_cards_open_a_new_group():
    hd = _hd()
    first, second = _delete('a'), _delete('b')
    [group] = hd.ask_groups()
    assert [(m['id'], m['input_digest']) for m in group['members']] == [first, second]
    third = _delete('c')                                          # same kind, same asker, after the group was shown
    [same] = hd.ask_groups()
    assert same['id'] == group['id'] and len(same['members']) == 2
    fourth = _delete('d')
    groups = hd.ask_groups()
    assert len(groups) == 2
    newer = next(g for g in groups if g['id'] != group['id'])
    assert [(m['id'], m['input_digest']) for m in newer['members']] == [third, fourth]
    result = founder_decision.group_apply(group['id'], 'deny_all')
    assert {r['id'] for r in result['results']} == {first[0], second[0]}
    assert _rows()[third[0]]['status'] == 'pending' and _rows()[fourth[0]]['status'] == 'pending'


def test_cards_of_another_asker_or_another_kind_never_share_a_group():
    hd = _hd()
    _delete('a', session='session-a'), _delete('b', session='session-b')
    assert hd.ask_groups() == []
    _delete('c', session='session-c')
    two = _delete('e', session='session-c')
    _set_triage(two[0], kind='permission')
    assert hd.ask_groups() == []


def test_his_pending_legacy_deletes_group_into_one_card():
    hd = _hd()
    _legacy(10)
    [group] = hd.ask_groups()
    assert group['waiting'] == 10 and group['class'] == 'real' and group['cardKind'] == 'approval'
    assert group['bulkApprove'] is False


# ---- T-UNSURE-BULK and the permit ----

def test_a_real_group_is_pick_only():
    hd = _hd()
    _delete('a'), _delete('b')
    [group] = hd.ask_groups()
    assert group['bulkApprove'] is False
    with pytest.raises(ValueError, match='Approve each request'):
        founder_decision.group_apply(group['id'], 'approve_all')
    assert {row['status'] for row in _rows().values()} == {'pending'}
    member = group['members'][0]                                  # picking one still works
    assert founder_decision.ask_apply(member['id'], member['input_digest'], 'approve')['status'] == 'approved'


def _workspace(git=True):
    """His registered workspace in the temp profile (settings/workspaces.json), a git work tree unless git=False."""
    import subprocess
    hd = _hd()
    folder = Path(os.environ['TEMP']) / ('project-git' if git else 'project-plain')
    folder.mkdir(exist_ok=True)
    if git:
        subprocess.run(['git', 'init', '-q', str(folder)], check=True, capture_output=True)
    settings = hd._settings_dir(os.environ)
    settings.mkdir(parents=True, exist_ok=True)
    held = json.loads((settings / 'workspaces.json').read_text(encoding='utf-8')) \
        if (settings / 'workspaces.json').exists() else {'roots': []}
    held['roots'].append({'root_id': folder.name, 'path': str(folder), 'label': folder.name, 'settings': {}})
    (settings / 'workspaces.json').write_text(json.dumps(held), encoding='utf-8')
    return folder


def _card(tool, data, cwd, rule='tool-ask', action='write', session='session-a'):
    """One held call, made the way decide() makes it (its triage worked out by the real classifier)."""
    hd = _hd()
    event = {'tool': tool, 'input': data, 'vendor': 'claude-code', 'session': session, 'cwd': str(cwd)}
    digest = hd._call_digest(event, action, rule)
    hold = hd._remember(event, action, rule, digest, 'Claude: ' + tool, os.environ,
                        replay={'kind': 'permit', 'tool': tool, 'arguments': data, 'cwd': str(cwd)})
    assert hold
    return hold, digest


def _unsure_pair():
    """Two real, recoverable edits: Write to files in his registered git workspace, held as tool-ask (unsure)."""
    folder = _workspace()
    return [_card('Write', {'file_path': str(folder / name), 'content': 'x'}, folder) for name in ('a.md', 'b.md')]


def test_no_card_is_bulk_approvable_not_even_a_write_git_could_restore():
    """Codex effects review 853be2354b30 #5 and #6: a .git folder's presence was taken as proof a write can be undone,
    and Approve all let a group's effects run. Both are removed (fail closed): no card is ever recoverable and no
    group can be approved at once; a send, a delete, a host-model write, a shell line or a file outside git never were."""
    hd = _hd()
    holds = _unsure_pair()
    assert all(hd._triage(_rows()[hold])['recoverable'] is False for hold, _ in holds)
    [group] = hd.ask_groups()
    assert group['class'] == 'unsure' and group['bulkApprove'] is False
    with pytest.raises(ValueError):
        founder_decision.group_apply(group['id'], 'approve_all')
    assert all(_rows()[hold]['status'] == 'pending' for hold, _ in holds)
    folder, plain = Path(os.environ['TEMP']) / 'project-git', _workspace(git=False)
    others = [_card('mcp__mail__send_email', {'to': 'x@example.com', 'body': 'hi'}, folder, action='send'),
              _card('Bash', {'command': 'rm -rf "%s"' % (folder / 'old')}, folder, action='delete'),
              _card('Write', {'host': 'revit', 'code': 'x', 'file_path': str(folder / 'm.rvt')}, folder,
                    rule='host-effect-approval'),
              _card('Bash', {'command': 'echo x > "%s"' % (folder / 'c.md')}, folder, action='shell'),
              _card('Write', {'file_path': str(plain / 'd.md'), 'content': 'x'}, plain),
              _card('Write', {'file_path': str(folder / '.claude' / 'settings.json'), 'content': '{}'}, folder,
                    rule='security-config')]
    for hold, _ in others:
        assert hd._triage(_rows()[hold])['recoverable'] is False, _rows()[hold]


def test_approve_all_is_refused_unless_every_member_is_recoverable_and_not_his_data():
    """Real calls only: a group of edits outside any git work tree is unsure but not recoverable."""
    hd = _hd()
    plain = _workspace(git=False)
    for name in ('a.md', 'b.md'):
        _card('Write', {'file_path': str(plain / name), 'content': 'x'}, plain)
    [group] = hd.ask_groups()
    assert group['class'] == 'unsure' and group['bulkApprove'] is False
    with pytest.raises(ValueError):
        founder_decision.group_apply(group['id'], 'approve_all')


def test_approve_all_opens_no_permit_and_each_card_is_approved_on_its_own():
    """Codex effects review 853be2354b30 #5: Approve all is removed, so it can carry no substituted replay. A refused
    Approve all opens no permit; each member is still approved on its own card, once, for its own asker."""
    hd = _hd()
    holds = _unsure_pair()
    [group] = hd.ask_groups()
    assert group['bulkApprove'] is False
    with pytest.raises(ValueError):
        founder_decision.group_apply(group['id'], 'approve_all')
    for hold, digest in holds:
        row = _rows()[hold]
        assert row['status'] == 'pending' and 'permit_snapshot' not in row
        assert hd._take_permit(digest, os.environ, row['asker'], card=hold) is False
        founder_decision.ask_apply(hold, digest, 'approve')
        stranger = dict(row['asker'], session='session-z')
        assert hd._take_permit(digest, os.environ, stranger, card=hold) is False
        assert hd._take_permit(digest, os.environ, row['asker'], card=hold) is True
        assert hd._take_permit(digest, os.environ, row['asker'], card=hold) is False


def test_a_permit_whose_copied_snapshot_does_not_match_is_never_taken():
    hd = _hd()
    hold, digest = _delete('a', rule='tool-ask')
    founder_decision.ask_apply(hold, digest, 'approve', snapshot={'group': 'g', 'id': hold, 'digest': digest})
    assert hd._take_permit(digest, os.environ, _rows()[hold]['asker'], card=hold) is False   # no such group lists it

    def tamper(path):
        held = hd._read_holds(path)
        held['holds'][hold]['permit_snapshot']['digest'] = 'other'
        hd._write_holds(path, held)
    hd._with_ask_file(os.environ, tamper)
    assert hd._take_permit(digest, os.environ, _rows()[hold]['asker'], card=hold) is False
    with pytest.raises(ValueError):
        founder_decision.ask_apply(hold, digest, 'approve', snapshot={'group': 'g', 'id': hold, 'digest': 'other'})


# ---- deny all: never a silent close (§4.3 rule 10) ----

def test_deny_all_on_a_real_group_leaves_a_notice_until_he_has_seen_it():
    hd = _hd()
    _delete('a'), _delete('b')
    [group] = hd.ask_groups()
    result = founder_decision.group_apply(group['id'], 'deny_all', decided_by='founder')
    assert result['decided'] == 2
    for row in _rows().values():
        assert row['status'] == 'declined' and row['record']['decided']['outcome'] == 'denied'
        assert 'handled' not in json.dumps(row['record'])
    [shown] = hd.ask_groups()
    assert shown['status'] == 'closed' and shown['notice']['seen'] is False
    assert 'nothing ran' in shown['notice']['text'] and 'founder' in shown['notice']['text']
    again = founder_decision.group_apply(group['id'], 'deny_all', decided_by='someone else')   # repeated: changes nothing
    assert again['decided'] == 0 and hd.ask_groups()[0]['notice'] == shown['notice']
    hd.group_notice_seen(group['id'])
    assert hd.ask_groups() == []
    founder_decision.group_apply(group['id'], 'deny_all')                                     # a seen notice never comes back
    assert hd.ask_groups() == []


def test_the_notice_never_says_nothing_ran_for_a_member_already_approved_on_its_own():
    hd = _hd()
    first, _second = _delete('a'), _delete('b')
    [group] = hd.ask_groups()
    founder_decision.ask_apply(first[0], first[1], 'approve')
    founder_decision.group_apply(group['id'], 'deny_all', decided_by='founder')
    text = hd.ask_groups()[0]['notice']['text']
    assert text == 'Denied 1 by founder, nothing ran for them; 1 were already decided on their own'


def test_legacy_cards_of_different_askers_never_share_a_group():
    hd = _hd()
    _legacy(2)

    def relabel(path):
        held = hd._read_holds(path)
        held['holds']['app:ask:legacy01']['who'] = 'Codex'
        hd._write_holds(path, held)
    hd._with_ask_file(os.environ, relabel)
    assert hd.ask_groups() == []


def test_the_notice_is_written_before_any_member_closes(monkeypatch):
    hd = _hd()
    _delete('a'), _delete('b')
    [group] = hd.ask_groups()

    def broken(*args, **kwargs):
        raise OSError('the store went away mid-way')
    with monkeypatch.context() as patch:   # only this patch is undone; the temp profile stays
        patch.setattr(hd, 'ask_apply', broken)
        with pytest.raises(OSError):
            founder_decision.group_apply(group['id'], 'deny_all')
    founder_decision.group_apply(group['id'], 'deny_all')
    [shown] = hd.ask_groups()
    assert shown['status'] == 'closed' and shown['notice']['seen'] is False


# ---- T-GROUP-PARTIAL ----

def test_app_and_group_decisions_at_once_give_one_outcome_per_member_and_skip_closed_ones():
    hd = _hd()
    holds = [_delete(n) for n in ('a', 'b', 'c')]
    [group] = hd.ask_groups()
    start, picked = threading.Barrier(2), {}

    def app():
        start.wait()
        try:
            picked['card'] = founder_decision.ask_apply(holds[1][0], holds[1][1], 'approve')['status']
        except ValueError as closed:
            picked['card'] = str(closed)

    def whole():
        start.wait()
        picked['group'] = founder_decision.group_apply(group['id'], 'deny_all', receipt={'via': 'whatsapp', 'message': 'm1'})

    workers = [threading.Thread(target=app), threading.Thread(target=whole)]
    [w.start() for w in workers]
    [w.join(30) for w in workers]
    outcomes = {r['id']: r['outcome'] for r in picked['group']['results']}
    assert outcomes[holds[0][0]] == 'declined' and outcomes[holds[2][0]] == 'declined'
    middle = _rows()[holds[1][0]]['status']
    assert (middle, outcomes[holds[1][0]]) in (('approved', 'skipped'), ('declined', 'declined'))
    assert picked['group']['decided'] + picked['group']['skipped'] == 3


# ---- WhatsApp: one note per group, numbered answers, bare yes refused ----

@pytest.fixture
def root(tmp_path, monkeypatch):
    home = tmp_path / "whatsapp"
    home.mkdir()
    with sqlite3.connect(home / "link.sqlite3") as db:
        db.execute("CREATE TABLE messages (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE, chat TEXT,"
                   " sender TEXT, name TEXT, from_me INTEGER, ts INTEGER, text TEXT, quoted TEXT)")
    (home / "status.json").write_text(json.dumps({"state": "linked", "pid": 0, "me_ids": FOUNDER}), encoding="utf-8")
    whatsapp_link.set_channel(GROUP_CHAT, tmp_path)
    monkeypatch.setattr(whatsapp_link, "_links", lambda base=None: {"whatsapp-link/session.json": tmp_path})
    monkeypatch.setattr(whatsapp_link, "status", lambda base=None: {"state": "linked", "me_ids": FOUNDER})
    founder_decision.his_numbers(monkeypatch, FOUNDER)   # his numbers, confirmed in Studio (B13)
    monkeypatch.setattr(wa, "_quiet", lambda moment: False)   # daytime: quiet hours are not under test here
    return tmp_path


def _db(root):
    return sqlite3.connect(root / "whatsapp" / "link.sqlite3")


def _sent(root, message_id):
    founder_decision.bridge_sends(root / "whatsapp" / "link.sqlite3", [message_id])   # the real dispatch signs it


def _say(root, message_id, text, quoted="gnote"):
    with _db(root) as db:
        db.execute("INSERT INTO messages (id, chat, sender, name, from_me, ts, text, quoted) VALUES (?,?,?,?,?,?,?,?)",
                   (message_id, GROUP_CHAT, FOUNDER[0], "Owner", 0, int(time.time()), text, quoted))


def _react(root, message_id, emoji, target="gnote"):
    with _db(root) as db:
        db.execute("CREATE TABLE IF NOT EXISTS reactions (id TEXT PRIMARY KEY, chat TEXT, target TEXT, sender TEXT,"
                   " from_me INTEGER, emoji TEXT, ts INTEGER)")
        db.execute("INSERT INTO reactions VALUES (?,?,?,?,?,?,?)",   # his phone: from_me=0 (B13)
                   (message_id, GROUP_CHAT, target, FOUNDER[0], 0, emoji, int(time.time())))


def _cards():
    hd = _hd()
    groups = hd.ask_groups()
    member = {m['id']: g['id'] for g in groups for m in g['members']}
    return [dict(c, group=member[c['id']]) if c['id'] in member else c for c in hd.ask_reviews()] + groups


def _decide(kind, card_id, digest, decision, receipt):
    hd = _hd()
    return hd.decide(founder_decision.server_request({'approval': 'group' if kind == 'group' else 'ask', 'id': card_id,
                                                      'digest': digest, 'decision': decision, 'receipt': receipt}))


def _posted_group(root):
    for name in ('a', 'b', 'c'):
        _delete(name)
    cards = _cards()
    [group] = [c for c in cards if c['approvalKind'] == 'group']
    assert wa.post_cards(cards, lambda _id: True, base=root) == [group['id']]   # one note, no card on its own
    _sent(root, "gnote")
    with _db(root) as db:
        text = db.execute("SELECT text FROM outbox WHERE message_id = 'gnote'").fetchone()[0]
    return group, text


def test_a_group_posts_one_note_without_paths_or_session_names(root):
    _group, text = _posted_group(root)
    assert text.startswith("🤖 3 ") and "1." in text and "3." in text
    assert os.environ['TEMP'] not in text and 'session-a' not in text and 'rm ' not in text
    assert wa.post_cards(_cards(), lambda _id: True, base=root) == []           # never posted again


@pytest.mark.parametrize('bare', ['react', 'word'])
def test_a_bare_yes_on_a_group_note_is_refused_with_a_reply(root, bare):
    _posted_group(root)
    _react(root, "r1", "✅") if bare == 'react' else _say(root, "r1", "أيوة")
    assert wa.apply_decisions(_cards(), _decide, base=root) == [("r1", "refused: a group note takes a number")]
    assert {row['status'] for row in _rows().values()} == {'pending'}
    with _db(root) as db:
        assert db.execute("SELECT COUNT(*) FROM outbox WHERE trigger = 'approvalhelp:r1'").fetchone()[0] == 1


def test_a_cross_on_a_group_note_denies_every_frozen_member_with_the_receipt(root):
    group, _ = _posted_group(root)
    _react(root, "r1", "❌")
    assert wa.apply_decisions(_cards(), _decide, base=root) == [("r1", "deny")]
    rows = _rows()
    assert {rows[m['id']]['status'] for m in group['members']} == {'declined'}
    assert {rows[m['id']]['receipt']['message'] for m in group['members']} == {'r1'}
    assert _hd().ask_groups()[0]['notice']['seen'] is False


def test_a_numbered_cross_denies_that_one_request_only(root):
    group, _ = _posted_group(root)
    _say(root, "m1", "2 ❌")
    assert wa.apply_decisions(_cards(), _decide, base=root) == [("m1", "deny")]
    rows = _rows()
    assert [rows[m['id']]['status'] for m in group['members']] == ['pending', 'declined', 'pending']


def test_a_numbered_yes_posts_that_requests_own_note_and_approves_only_when_he_quotes_it(root):
    group, _ = _posted_group(root)
    _say(root, "m1", "2 ✅")
    assert wa.apply_decisions(_cards(), _decide, base=root) == [("m1", "own note")]
    assert {row['status'] for row in _rows().values()} == {'pending'}           # nothing approved from the group note
    _say(root, "m1b", "2 ✅")                                                     # asking twice never floods the chat
    assert wa.apply_decisions(_cards(), _decide, base=root) == [("m1b", "own note already sent")]
    _sent(root, "own2")
    _react(root, "r2", "✅", target="own2")
    assert wa.apply_decisions(_cards(), _decide, base=root) == [("r2", "approve")]
    rows = _rows()
    assert [rows[m['id']]['status'] for m in group['members']] == ['pending', 'approved', 'pending']


def test_a_group_is_decided_only_in_its_own_profile(tmp_path):
    """Codex release review 6bab86be9887: the group handler read the process-default approval store, so a Deny all
    sent with another profile's environment could close this profile's cards. It now reads the caller's store."""
    hd = _hd()
    for name in ('a', 'b', 'c'):
        _delete(name)
    [group] = hd.ask_groups()
    other = {**os.environ, 'LOCALAPPDATA': str(tmp_path / 'other'), 'APPDATA': str(tmp_path / 'other')}
    (tmp_path / 'other').mkdir()
    with pytest.raises(ValueError):
        hd.decide(founder_decision.server_request({'approval': 'group', 'id': group['id'],
                                                   'digest': hd._members_sha(group['members']), 'decision': 'deny'}),
                  environment=other)
    assert {row['status'] for row in _rows().values()} == {'pending'}


def test_an_old_group_never_decides_a_request_made_after_it_was_shown():
    """Codex release review 17fdb01b2ed4: a pruned request's id can be reused by a new identical request; a group shown
    before that new request never decides it (Deny all skips it, it stays pending for its own decision)."""
    hd = _hd()
    first = _delete('a')[0]
    for name in ('b', 'c'):
        _delete(name)
    [group] = hd.ask_groups()

    def newer(path):  # the same id and inputs, made again after the group was shown
        held = hd._read_holds(path)
        held['holds'][first]['at'] = time.time() + 60
        hd._write_holds(path, held)
    hd._with_ask_file(os.environ, newer)
    founder_decision.group_apply(group['id'], 'deny_all', os.environ)
    rows = _rows()
    assert rows[first]['status'] == 'pending'
    assert {rows[m['id']]['status'] for m in group['members'] if m['id'] != first} == {'declined'}


def test_listing_writes_nothing_and_no_write_ever_follows_a_planted_link(tmp_path):
    """Effects review a521a0be82fa: with two matching pending holds, opening the list found a new group and wrote the
    approvals file through a fixed ask-approvals.tmp that followed an existing link. Listing now writes nothing; a
    decision writes through a unique, exclusively created temp file, and refuses when the file itself is a link."""
    hd = _hd()
    first, second = _delete('a'), _delete('b')
    path = hd._ask_path(os.environ)
    victim = tmp_path / "victim.txt"
    victim.write_text("his file", encoding="utf-8")
    planted = path.with_suffix(".tmp")                    # the old fixed temp name, linked to his file
    os.symlink(victim, planted)
    before, names = path.read_bytes(), sorted(p.name for p in path.parent.iterdir())
    [group] = hd.ask_groups()
    assert [(m['id'], m['input_digest']) for m in group['members']] == [first, second]
    assert path.read_bytes() == before and sorted(p.name for p in path.parent.iterdir()) == names   # nothing written
    assert victim.read_text(encoding="utf-8") == "his file"
    result = founder_decision.group_apply(group['id'], 'deny_all')     # a decision writes beside it, never through the link
    assert {r['id']: r['outcome'] for r in result['results']} == {first[0]: 'declined', second[0]: 'declined'}
    assert victim.read_text(encoding="utf-8") == "his file" and planted.is_symlink()
    assert sorted(p.name for p in path.parent.iterdir()) == names                 # no temp file left behind
    third = _delete('c')
    elsewhere = tmp_path / "elsewhere.json"               # the approvals file itself replaced by a link
    os.replace(path, elsewhere)
    os.symlink(elsewhere, path)
    kept = elsewhere.read_bytes()
    with pytest.raises(ValueError, match="could not be saved"):   # refused: nothing written through the link
        founder_decision.ask_apply(third[0], third[1], 'deny')
    assert elsewhere.read_bytes() == kept and path.is_symlink()


@pytest.mark.parametrize('unsafe', [{}, {'kind': 'permit', 'tool': 'Bash', 'arguments': {'command': 'echo draft'}},
    {'kind': 'permit', 'tool': 'Write', 'arguments': {'file_path': 'x.md'}},
    {'kind': 'permit', 'tool': 'send_email', 'arguments': {}},
    {'kind': 'permit', 'tool': 'draft_email', 'arguments': {'send': True}},
    {'kind': 'permit', 'tool': 'unknown_draft', 'arguments': {}}])
def test_bulk_restore_refuses_a_mixed_or_unknown_group(unsafe):
    hd = _hd()
    holds = _unsure_pair()
    for hold, _ in holds:
        _set_triage(hold, recoverable=True)
    def change(path):
        held = hd._read_holds(path)
        held['holds'][holds[1][0]]['replay'] = unsafe
        hd._write_holds(path, held)
    hd._with_ask_file(os.environ, change)
    groups = hd.ask_groups()
    if groups:
        assert all(not g['bulkApprove'] for g in groups)
        with pytest.raises(ValueError):
            founder_decision.group_apply(groups[0]['id'], 'approve_all')
    assert all(_rows()[hold]['status'] == 'pending' for hold, _ in holds)


def test_recoverable_group_approve_all_preserves_frozen_permits_and_rejects_changed_digest():
    hd = _hd()
    folder = _workspace()
    holds = [_card('draft_email', {'body': name}, folder) for name in ('a', 'b')]
    # No stored recovery flag: eligibility comes from the known draft action.
    [group] = hd.ask_groups()
    assert group['bulkApprove'] is True
    result = founder_decision.group_apply(group['id'], 'approve_all')
    assert result['decided'] == len(holds)
    for hold, digest in holds:
        row = _rows()[hold]
        assert row['status'] == 'approved'
        assert hd._take_permit(digest, os.environ, dict(row['asker'], session='stranger'), card=hold) is False
        assert hd._take_permit(digest, os.environ, row['asker'], card=hold) is True
        assert hd._take_permit(digest, os.environ, row['asker'], card=hold) is False
    rows = _rows()
    rows[holds[0][0]]['input_digest'] = 'changed'
    assert hd._bulk_approvable({'class': 'unsure', 'members': group['members']}, rows) is False


def test_recovery_is_rechecked_after_group_was_shown():
    hd = _hd()
    folder = _workspace()
    holds = [_card('draft_email', {'body': name}, folder) for name in ('a', 'b')]
    [group] = hd.ask_groups()
    assert group['bulkApprove'] is True
    def change(path):
        held = hd._read_holds(path)
        held['holds'][holds[1][0]]['replay']['arguments']['send'] = True
        held['holds'][holds[1][0]]['triage']['recoverable'] = True
        hd._write_holds(path, held)
    hd._with_ask_file(os.environ, change)
    with pytest.raises(ValueError, match='cannot be undone'):
        founder_decision.group_apply(group['id'], 'approve_all')
    assert all(_rows()[hold]['status'] == 'pending' for hold, _ in holds)
