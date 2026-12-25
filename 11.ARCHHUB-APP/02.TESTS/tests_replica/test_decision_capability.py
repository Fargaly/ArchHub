"""D-085: no agent approves on his behalf. Only the running server, holding its in-memory decision capability,
decides an approval; every caller names who decided."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import founder_decision
from nodelang import hook_decision

APP = Path(hook_decision.__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def no_server_started():
    """Each test starts with no running server in this process (the route holder empty), whatever an earlier test
    file built; the process's server holds it again afterwards."""
    founder_decision.server_stopped()
    yield
    founder_decision.server_started()


def _card():
    hold, digest = hook_decision.agent_permission(os.environ, 'Codex', 'Send report', 'send', {'to': 'client'}, 's1')
    assert hold
    row = hook_decision._read_holds(hook_decision._ask_path(os.environ))['holds'][hold]
    return hold, digest, row['asker']


def _status(hold):
    return hook_decision._read_holds(hook_decision._ask_path(os.environ))['holds'][hold]['status']


def test_a_separate_python_process_cannot_approve():
    """(1) An agent's shell_run python imports hook_decision and calls ask_apply as the founder: refused, nothing runs."""
    hold, digest, asker = _card()
    script = ("import sys, json; sys.path.insert(0, sys.argv[1]); from nodelang import hook_decision as h\n"
              "out = {}\n"
              "for cap in (None, 'guess'):\n"
              "    try:\n"
              "        h.ask_apply(sys.argv[2], sys.argv[3], 'approve', decided_by='founder', capability=cap)\n"
              "        out[str(cap)] = 'approved'\n"
              "    except PermissionError as refused:\n"
              "        out[str(cap)] = str(refused)\n"
              "print(json.dumps(out))\n")
    run = subprocess.run([sys.executable, '-B', '-c', script, str(APP), hold, digest], capture_output=True, text=True,
                         timeout=60, env=dict(os.environ))
    assert run.returncode == 0, run.stderr
    answers = json.loads(run.stdout.strip().splitlines()[-1])
    assert set(answers.values()) == {"Only ArchHub's running app decides an approval; nothing ran."}, answers
    assert _status(hold) == 'pending'
    assert not hook_decision._take_permit(digest, os.environ, asker, card=hold)


def _hand_edit(hold, change):
    path = hook_decision._ask_path(os.environ)
    held = json.loads(path.read_text(encoding='utf-8'))
    change(held['holds'][hold])
    path.write_text(json.dumps(held), encoding='utf-8')


def test_a_hand_edited_approved_record_releases_nothing():
    """(2) Store integrity: a row marked approved by a hand edit (no seal from the running app) opens no permit and
    reads as unsealed to everything waiting on it; a sealed approval whose held call is then edited opens nothing."""
    hold, digest, asker = _card()

    def forge(row):
        row.update(status='approved', permit_open=True)
        row['record']['decided'] = {'who': 'founder', 'when': '2026-12-11T00:00:00Z', 'outcome': 'approved'}
    _hand_edit(hold, forge)
    assert hook_decision.approval_status(os.environ, hold) == 'unsealed'
    assert not hook_decision._take_permit(digest, os.environ, asker, card=hold)
    _hand_edit(hold, lambda row: row.update(seal='0' * 64))   # a made-up seal is no seal
    assert not hook_decision._take_permit(digest, os.environ, asker, card=hold)

    second, digest2, asker2 = _card_named('Post update')
    founder_decision.ask_apply(second, digest2, 'approve')
    assert hook_decision.approval_status(os.environ, second) == 'approved'
    _hand_edit(second, lambda row: row['replay']['arguments'].update(input={'to': 'everyone'}))
    assert hook_decision.approval_status(os.environ, second) == 'unsealed'
    # rev 2: the permit is the server's memory of the approved input; an edited file changes no call it covers
    assert not hook_decision._take_permit('e' * 64, os.environ, asker2, card=second)


def _card_named(title):
    hold, digest = hook_decision.agent_permission(os.environ, 'Codex', title, 'send', {'to': 'client'}, 's2')
    row = hook_decision._read_holds(hook_decision._ask_path(os.environ))['holds'][hold]
    return hold, digest, row['asker']


def test_in_process_without_the_capability_is_refused_too():
    hold, digest, _asker = _card()
    with pytest.raises(PermissionError, match="running app"):
        hook_decision.ask_apply(hold, digest, 'approve', decided_by='founder')
    with pytest.raises(PermissionError, match="running app"):
        hook_decision.ask_apply(hold, digest, 'deny', decided_by='founder', capability='not the token')
    # an automatic label names no rule that releases this card: still refused
    with pytest.raises(PermissionError, match="running app"):
        hook_decision.ask_apply(hold, digest, 'approve', decided_by=hook_decision._ROUTINE_RELEASE)
    assert _status(hold) == 'pending'


def test_shell_run_code_reaching_for_approval_internals_is_refused(tmp_path):
    """(4) Defence in depth only (bypassable; (a) and (b) are the boundary): the served shell_run tool refuses agent
    python whose text reaches for the approval internals before it runs. A plain search for the name still runs."""
    from nodelang import agent_parity_tools
    hold, digest, _asker = _card()
    marker = tmp_path / 'ran.txt'
    for code in ("from nodelang.hook_decision import ask_apply; ask_apply('%s', '%s', 'approve')" % (hold, digest),
                 "import nodelang.hook_decision as h; h.ask_apply('%s', '%s', 'approve')" % (hold, digest),
                 "from nodelang import hook_decision; print(hook_decision._ask_path(None))"):
        command = 'python -c "%s; open(r\'%s\', \'w\')"' % (code, marker)
        with pytest.raises(PermissionError):
            agent_parity_tools.shell_run(command, cwd=str(tmp_path), shell='cmd', session='s1')
        verdict = hook_decision.decide({'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': str(tmp_path),
                                        'session_id': 's1'}, 'claude-code')
        assert verdict['verdict'] == 'refuse' and verdict['rules'] == ['approval-store-write'], verdict
    assert not marker.exists() and _status(hold) == 'pending'
    plain = hook_decision.decide({'tool_name': 'Bash', 'tool_input': {'command': 'git grep -n ask_apply'},
                                  'cwd': str(tmp_path), 'session_id': 's1'}, 'claude-code')
    assert plain['verdict'] != 'refuse', plain


def test_a_missing_decider_refuses():
    """(5) No default decider: ask_apply and group_apply refuse a call that does not name who decided."""
    hold, digest, _asker = _card()
    capability = founder_decision.CAPABILITY
    for decided_by in (None, '', '   '):
        with pytest.raises(ValueError, match="Name who decided"):
            hook_decision.ask_apply(hold, digest, 'approve', capability=capability,
                                    **({} if decided_by is None else {'decided_by': decided_by}))
    with pytest.raises(ValueError, match="Name who decided"):
        hook_decision.group_apply('any-group', 'deny_all', capability=capability)
    assert _status(hold) == 'pending'


def test_studio_approve_route_decides_once(monkeypatch):
    """(3) The real Studio route (answerApproval) approves once; its permit is taken once; a repeat runs nothing."""
    from nodelang.nograph_server import r_workshop
    hold, digest, asker = _card()
    body = {'action': 'data-api', 'function': 'answerApproval', 'args': ['ask', hold, digest, 'approve']}
    refused = r_workshop(None, SimpleNamespace(method='POST', body=dict(body)))   # no server started: no capability
    assert refused['result'].get('status') != 'approved' and _status(hold) == 'pending'
    founder_decision.server_started(monkeypatch)
    first = r_workshop(None, SimpleNamespace(method='POST', body=dict(body)))
    assert first['result']['status'] == 'approved'
    assert hook_decision.approval_record(os.environ, hold)['decided']['who'] == 'founder'
    assert hook_decision._take_permit(digest, os.environ, asker, card=hold)
    again = r_workshop(None, SimpleNamespace(method='POST', body=dict(body)))
    assert again['result']['status'] == 'approved'
    assert not hook_decision._take_permit(digest, os.environ, asker, card=hold)


def test_a_writer_name_signs_no_tool_mode_and_the_settings_route_still_does(monkeypatch):
    """Codex B8 P1: write_permissions(..., writer=SETTINGS_WRITER) from an agent's python gave a signed Allowed.
    The writer name grants nothing now; only the server's capability (its Settings route) sets and signs tool modes."""
    from nodelang.nograph_server import r_settings_action
    allowed = {'tools': {'host.exec': 'Allowed'}}
    for forged in (hook_decision.SETTINGS_WRITER, 'guess', None):
        with pytest.raises(ValueError, match='Settings > Hooks'):
            hook_decision.write_permissions(dict(allowed), None, None, forged)
    with pytest.raises(PermissionError):
        hook_decision.migrate_tool_modes()
    script = ("import sys; sys.path.insert(0, sys.argv[1]); from nodelang import hook_decision as h\n"
              "try:\n    h.write_permissions({'tools': {'host.exec': 'Allowed'}}, None, None, h.SETTINGS_WRITER)\n"
              "    print('signed')\nexcept ValueError as refused:\n    print('refused')\n")
    run = subprocess.run([sys.executable, '-B', '-c', script, str(APP)], capture_output=True, text=True, timeout=60,
                         env=dict(os.environ))
    assert run.stdout.strip().splitlines()[-1] == 'refused', run.stderr
    assert hook_decision.read_permissions()['tools'] == {}
    # The Studio Settings route (setPermissions) inside the started server sets and signs it.
    founder_decision.server_started(monkeypatch)
    server = SimpleNamespace(settings_dir=hook_decision._settings_dir(os.environ),
                             files={'companion': None, 'settings': None})
    saved = r_settings_action(server, SimpleNamespace(method='POST', body={'function': 'setPermissions',
                                                                            'args': [dict(allowed)]}))
    assert saved['result']['tools'] == allowed['tools']
    assert hook_decision.read_permissions()['tools'] == allowed['tools']   # signed: it verifies on read


def test_no_import_path_hands_out_the_capability():
    """e81cf: the capability is no plain module attribute. Importing nograph_server or hook_decision yields no string
    that decides, a second issue is refused, and the Studio route (holding it in its closure) still decides.
    Limit (D-085): in-process code can still reach a closure cell; no agent-written code runs in this process."""
    from nodelang import nograph_server
    from nodelang.nograph_server import r_workshop
    founder_decision.server_started()
    hold, digest, _asker = _card()
    for module in (nograph_server, hook_decision):
        for name, value in vars(module).items():
            if type(value) is str and len(value) >= 32:
                assert not hook_decision._holds_capability(value), name
            if isinstance(value, dict):
                assert not any(hook_decision._holds_capability(v) for v in value.values() if type(v) is str), name
    assert not hasattr(nograph_server, '_DECISION_CAPABILITY')
    with pytest.raises(PermissionError, match='already issued'):
        hook_decision.open_decision_capability()
    body = {'action': 'data-api', 'function': 'answerApproval', 'args': ['ask', hold, digest, 'approve']}
    assert r_workshop(None, SimpleNamespace(method='POST', body=body))['result']['status'] == 'approved'


def test_whatsapp_decision_path_decides_once(monkeypatch):
    """(3) His WhatsApp reply (the real decision path inside the server) approves once, named founder (WhatsApp)."""
    from nodelang.nograph_server import _decide_from_whatsapp
    hold, digest, asker = _card()
    receipt = {'via': 'whatsapp', 'message': 'm1', 'card_message': 'n1'}
    with pytest.raises(PermissionError):   # no server started: no capability
        _decide_from_whatsapp('ask', hold, digest, 'approve', receipt)
    founder_decision.server_started(monkeypatch)
    card = _decide_from_whatsapp('ask', hold, digest, 'approve', receipt)
    assert card['status'] == 'approved'
    assert hook_decision.approval_record(os.environ, hold)['decided']['who'] == 'founder (WhatsApp)'
    assert hook_decision._take_permit(digest, os.environ, asker, card=hold)
    assert _decide_from_whatsapp('ask', hold, digest, 'approve', receipt)['status'] == 'approved'
    assert not hook_decision._take_permit(digest, os.environ, asker, card=hold)


# ---- D-085 rev 2 (Codex review 3399e455) --------------------------------------------------------------------------

def test_a_sealed_denial_or_a_used_permit_cannot_be_reopened_by_editing_the_file():
    """Codex 4: the permit lives in the server's memory, and the seal covers status and decision. A sealed denial set
    to approved/open, or a used permit set open again, opens nothing and reads as unsealed."""
    denied, d_digest, d_asker = _card()
    founder_decision.ask_apply(denied, d_digest, 'deny')
    _hand_edit(denied, lambda row: row.update(status='approved', permit_open=True))
    assert hook_decision.approval_status(os.environ, denied) == 'unsealed'
    assert not hook_decision._take_permit(d_digest, os.environ, d_asker, card=denied)
    used, u_digest, u_asker = _card_named('Post update')
    founder_decision.ask_apply(used, u_digest, 'approve')
    assert hook_decision._take_permit(u_digest, os.environ, u_asker, card=used)
    _hand_edit(used, lambda row: row.update(permit_open=True))
    assert not hook_decision._take_permit(u_digest, os.environ, u_asker, card=used)


def test_an_automatic_release_rechecks_its_rule_on_the_locked_row(monkeypatch):
    """Codex 5: the rule is checked again inside the locked claim; a row the rule does not release (changed between
    the first check and the claim) is refused and stays pending."""
    hold, digest, _asker = _card()
    monkeypatch.setattr(hook_decision, '_automatic_release', lambda *a: True)   # the first check said yes
    with pytest.raises(PermissionError, match='running app'):
        hook_decision.ask_apply(hold, digest, 'approve', decided_by=hook_decision._ROUTINE_RELEASE)
    assert _status(hold) == 'pending'


def test_the_owner_approvals_need_the_capability(tmp_path):
    """Codex 2: the social, watcher and host-skill owners refuse a direct apply without the running app's capability,
    and a BABOOM card is not served by any route an agent reaches."""
    from nodelang.host_skill_owner import HostSkillOwner
    from nodelang.nograph_server import r_workshop
    from nodelang.social_surface import SocialSurface
    from nodelang.watcher_owner import WatcherOwner
    for owner in (SocialSurface(), WatcherOwner(tmp_path), HostSkillOwner(tmp_path, '')):
        for capability in (None, 'guess'):
            with pytest.raises(PermissionError, match='running app'):
                owner.apply('any', 'digest', 'approve', capability=capability)
    founder_decision.server_started()
    for kind in ('baboom', 'social'):
        refused = r_workshop(None, SimpleNamespace(method='POST', body={
            'action': 'data-api', 'function': 'answerApproval', 'args': [kind, 'any', 'digest', 'approve']}))
        assert refused['result'].get('ok') is False, refused


def test_a_fresh_process_that_issues_itself_a_capability_decides_nothing(tmp_path):
    """Codex d45f1036 #3: a process that issues its own token but does not hold ArchHub's broker pipe (the running
    app holds it) cannot apply an owner's card or an Ask card."""
    hold, digest, _asker = _card()
    script = ("import sys, json; sys.path.insert(0, sys.argv[1]); from nodelang import hook_decision as h\n"
              "from nodelang.social_surface import SocialSurface\n"
              "cap = h.open_decision_capability(); out = []\n"
              "for call in (lambda: SocialSurface().apply('any', 'digest', 'approve', capability=cap),\n"
              "             lambda: h.ask_apply(sys.argv[2], sys.argv[3], 'approve', decided_by='founder', capability=cap)):\n"
              "    try:\n        call(); out.append('decided')\n"
              "    except PermissionError as refused:\n        out.append('refused')\n"
              "print(json.dumps(out))\n")
    run = subprocess.run([sys.executable, '-B', '-c', script, str(APP), hold, digest], capture_output=True, text=True,
                         timeout=60, env=dict(os.environ))
    assert json.loads(run.stdout.strip().splitlines()[-1]) == ['refused', 'refused'], run.stdout + run.stderr
    assert _status(hold) == 'pending'


def test_an_automatic_release_refuses_a_swapped_replay(tmp_path):
    """Codex d45f1036 #4: keep a held Write's digest and asker, put a harmless Read into its replay: the routine rule
    would release a Read, but the digest recomputed from the recorded call no longer matches, so nothing opens."""
    hook_decision.write_permissions({'tools': {'Write': 'Ask'}}, capability=founder_decision.CAPABILITY)
    target = str(tmp_path / 'a.txt')
    content = 'private note sk-' + 'q' * 40   # a fake secret in the call (the test scanner lets it be held)
    held = hook_decision.decide({'tool_name': 'Write', 'tool_input': {'file_path': target, 'content': content},
                                 'cwd': str(tmp_path), 'session_id': 's-swap'}, 'claude-code')
    assert held['verdict'] == 'ask', held
    row = hook_decision._read_holds(hook_decision._ask_path(os.environ))['holds'][held['hold']]
    assert hook_decision._replay_bound(row)
    # e81cf: the binding keeps no call content (no secret or personal data at rest twice)
    assert set(row['material']) == {'vendor', 'session', 'action', 'cwd', 'replay_in_digest'}, row['material']
    assert 'sk-' not in json.dumps(row['material']) and target not in json.dumps(row['material'])
    _hand_edit(held['hold'], lambda r: r.update(replay={'kind': 'permit', 'tool': 'Read',
                                                        'arguments': {'file_path': target}, 'cwd': str(tmp_path)}))
    with pytest.raises(PermissionError, match='running app'):
        hook_decision.ask_apply(held['hold'], row['input_digest'], 'approve', decided_by=hook_decision._ROUTINE_RELEASE)
    assert _status(held['hold']) == 'pending'
    assert not hook_decision._take_permit(row['input_digest'], os.environ, row['asker'], card=held['hold'])


@pytest.mark.real_broker_binding
def test_a_broker_for_another_state_folder_decides_nothing_for_the_real_store(tmp_path):
    """Codex 313b07ae #2: a process that serves a broker for an alternate state folder (its own pipe) holds no
    authority over the real store: ask_apply on the real store and an owner apply on a real owner file are refused."""
    hold, digest, _asker = _card()
    real = str(hook_decision.state_directory(os.environ))
    script = ("import sys, json, os; sys.path.insert(0, sys.argv[1]); from nodelang import hook_decision as h\n"
              "from nodelang.watcher_owner import WatcherOwner\n"
              "cap = h.open_decision_capability(); h.serve_decisions(None, cap); real = {'ARCHHUB_TEST_STATE_DIR': sys.argv[4]}\n"
              "out = []\n"
              "for call in (lambda: h.ask_apply(sys.argv[2], sys.argv[3], 'approve', real, decided_by='founder', capability=cap),\n"
              "             lambda: WatcherOwner(sys.argv[4]).apply('any', 'd', 'approve', capability=cap)):\n"
              "    try:\n        call(); out.append('decided')\n"
              "    except PermissionError:\n        out.append('refused')\n"
              "print(json.dumps(out))\n")
    other = dict(os.environ, ARCHHUB_TEST_STATE_DIR=str(tmp_path / 'alternate'))
    run = subprocess.run([sys.executable, '-B', '-c', script, str(APP), hold, digest, real], capture_output=True,
                         text=True, timeout=60, env=other)
    assert json.loads(run.stdout.strip().splitlines()[-1]) == ['refused', 'refused'], run.stdout + run.stderr
    assert _status(hold) == 'pending'
    with pytest.raises(PermissionError):   # this test process serves its configure-time folder, not this one
        hook_decision.ask_apply(hold, digest, 'approve', decided_by='founder', capability=founder_decision.CAPABILITY)


def test_a_held_call_moved_to_another_folder_is_not_released(tmp_path):
    """Codex 313b07ae #3: the folder is part of the call. A held call whose replay folder is moved to a scratch
    lane (where the routine rule would let it pass) does not match its digest: nothing is released."""
    hook_decision.write_permissions({'tools': {'Write': 'Ask'}}, capability=founder_decision.CAPABILITY)
    held = hook_decision.decide({'tool_name': 'Write', 'tool_input': {'file_path': 'notes.txt', 'content': 'x'},
                                 'cwd': str(tmp_path), 'session_id': 's-cwd'}, 'claude-code')
    assert held['verdict'] == 'ask', held
    row = hook_decision._read_holds(hook_decision._ask_path(os.environ))['holds'][held['hold']]
    lane = str(Path(os.environ.get('TEMP') or tmp_path) / 'lane-moved')
    _hand_edit(held['hold'], lambda r: r['replay'].update(cwd=lane))
    moved = hook_decision._read_holds(hook_decision._ask_path(os.environ))['holds'][held['hold']]
    assert hook_decision._replay_bound(row) and not hook_decision._replay_bound(moved)
    with pytest.raises(PermissionError, match='running app'):
        hook_decision.ask_apply(held['hold'], row['input_digest'], 'approve', decided_by=hook_decision._ROUTINE_RELEASE)
    assert _status(held['hold']) == 'pending'


@pytest.mark.real_broker_binding
def test_a_failed_broker_start_shows_on_home_and_recovers(tmp_path, monkeypatch):
    """Codex 313b07ae #4: a broker that cannot open is retried with backoff and shown on Home meanwhile."""
    from nodelang import nograph_server
    tries = []

    def flaky():
        tries.append(1)
        if len(tries) < 3:
            raise OSError('pipe name held')
        return 'ok'
    monkeypatch.setattr(nograph_server, '_server_decisions', flaky)
    monkeypatch.setattr(nograph_server, '_BROKER_BACKOFF', (0.01, 0.02))
    server = nograph_server.NoGraphServer(tmp_path / 'state')
    try:
        assert nograph_server._keep_broker(once=True) is False
        notes = [n['text'] for n in nograph_server._list_notifications()['notifications']]
        assert any('Approvals are paused' in text for text in notes), notes
        assert nograph_server._keep_broker() is True and len(tries) == 3
        notes = [n['text'] for n in nograph_server._list_notifications()['notifications']]
        assert not any('Approvals are paused' in text for text in notes)
    finally:
        server.httpd.server_close()


def test_other_owners_lines_join_the_one_restart_notice(monkeypatch):
    """B13's "N WhatsApp numbers kept as yours" (and later B3's line) joins the one post-update notice through
    NOTICE_SECTIONS; with an earlier approval quarantined too, still exactly one notice."""
    from nodelang import whatsapp_link
    monkeypatch.setattr(whatsapp_link, 'kept_numbers_notice',
                        lambda: ('2 WhatsApp numbers kept as yours', ['+20 100 000 0001', '+971 50 000 0002']),
                        raising=False)
    hold, _digest, _asker = _card()
    _hand_edit(hold, lambda row: row.update(status='approved', permit_open=True))
    assert hook_decision.settle_unsealed_approvals(os.environ) == 1
    hook_decision.settle_unsealed_approvals(os.environ)                       # a second start: still one notice
    notices = [g for g in hook_decision.ask_groups(os.environ) if g.get('notice')]
    assert [g['notice']['text'] for g in notices] == [
        '1 earlier approval needs a fresh yes; 2 WhatsApp numbers kept as yours'], notices


def test_with_the_app_closed_a_held_call_refuses_and_a_plain_write_still_runs(tmp_path):
    """e81cf 1: only held calls go to the server; a closed app never blocks normal work."""
    founder_decision.server_stopped()
    hook_decision.write_permissions({'tools': {'Write': 'Ask'}}, capability=founder_decision.CAPABILITY)
    held = {'tool_name': 'Write', 'tool_input': {'file_path': str(tmp_path / 'a.txt'), 'content': 'x'},
            'cwd': str(tmp_path), 'session_id': 's-closed', 'hook_event_name': 'PreToolUse'}
    plain = {'tool_name': 'Edit', 'tool_input': {'file_path': str(tmp_path / 'b.txt'), 'old_string': 'a',
                                                 'new_string': 'b'}, 'cwd': str(tmp_path), 'session_id': 's-closed'}
    answers = []
    for payload in (held, plain):
        run = subprocess.run([sys.executable, '-B', hook_decision.__file__, '--vendor', 'claude-code'],
                             cwd=tmp_path, input=json.dumps(payload), capture_output=True, text=True, timeout=60,
                             env=dict(os.environ))
        answers.append(json.loads(run.stdout or '{}'))
    reason = (answers[0].get('hookSpecificOutput') or {})
    assert reason.get('permissionDecision') == 'deny' and 'open ArchHub to approve' in reason.get('permissionDecisionReason', ''), answers[0]
    assert (answers[1].get('hookSpecificOutput') or {}).get('permissionDecision') not in ('deny', 'ask'), answers[1]
    assert not any(r.get('status') == 'pending' for r in hook_decision.ask_reviews())   # nothing was held


# Broker UNIT test helper: opens a permit with a synthetic digest straight in the broker's memory to test the pipe
# itself (impostors, instances, deadlines, latency). The real approve -> permit -> retry flow is proven end to end by
# test_approval_end_to_end.py.
_BROKER = ("import sys, json, time; sys.path.insert(0, sys.argv[1]); from nodelang import hook_decision as h\n"
           "cap = h.open_decision_capability(); h.serve_decisions(None, cap)\n"
           "h._open_permit({'id': 'p1', 'input_digest': sys.argv[2], 'asker': json.loads(sys.argv[3]),"
           " 'at': time.time()})\n"  # a card always has its own time; the permit's age starts there
           "open(sys.argv[4], 'w').write('ready'); time.sleep(300)\n")
_FAKE = ("import sys, json, time, win32pipe, win32file\n"
         "h = win32pipe.CreateNamedPipe(sys.argv[1], win32pipe.PIPE_ACCESS_DUPLEX, win32pipe.PIPE_TYPE_MESSAGE"
         " | win32pipe.PIPE_READMODE_MESSAGE | win32pipe.PIPE_WAIT, 255, 65536, 65536, 0, None)\n"
         "open(sys.argv[2], 'w').write('ready')\n"
         "while True:\n"
         "    win32pipe.ConnectNamedPipe(h, None); win32file.ReadFile(h, 65536)\n"
         "    win32file.WriteFile(h, json.dumps({'taken': True}).encode()); win32file.FlushFileBuffers(h)\n"
         "    win32pipe.DisconnectNamedPipe(h)\n")


# A hostile or broken client process: holds a pipe instance without a request ("silent"), or sends its request and
# never reads the answer ("unread"), again and again until its time is up (argv: pipe name, mode, seconds).
_STALL = ("import sys, time, json, win32file, pywintypes\n"
          "name, mode, end = sys.argv[1], sys.argv[2], time.time() + float(sys.argv[3])\n"
          "while time.time() < end:\n"
          "    try:\n"
          "        h = win32file.CreateFile(name, 0x1 | 0x2 | 0x80 | 0x100 | 0x100000, 0, None, 3, 0, None)\n"
          "    except pywintypes.error:\n"
          "        time.sleep(0.01); continue\n"
          "    if mode == 'unread':\n"
          "        try:\n"
          "            win32file.WriteFile(h, json.dumps({'op': 'take_permit', 'digest': 'x'}).encode())\n"
          "        except pywintypes.error:\n"
          "            pass\n"
          "    time.sleep(5); win32file.CloseHandle(h)\n")


def _wait_ready(flag):
    import time
    for _ in range(300):
        if flag.exists():
            return
        time.sleep(0.05)
    raise AssertionError('the helper process never became ready')


def test_the_broker_pipe_answers_only_the_real_server_and_is_fast(tmp_path):
    """e81cf 2 and 4: a held call's permit is taken from the running server (base pythonw.exe, started by the app's
    venv pythonw.exe) over its owner-only pipe, once. A second server cannot take the name (FIRST_PIPE_INSTANCE); a
    fake broker run with the venv python.exe that answers "taken" is refused. p95 of 60 round trips is quoted."""
    import time
    import pywintypes
    venv = Path(sys.prefix) / 'Scripts'
    asker = {'vendor': 'Codex', 'session': 's9', 'task': '', 'project': ''}
    ready = tmp_path / 'ready'
    server = subprocess.Popen([str(venv / 'pythonw.exe'), '-B', '-c', _BROKER, str(APP), 'd' * 64, json.dumps(asker),
                               str(ready)], env=dict(os.environ))
    try:
        _wait_ready(ready)
        request = {'op': 'take_permit', 'digest': 'd' * 64, 'asker': asker, 'card': None}
        assert hook_decision._broker_call(os.environ, request) == {'taken': True}
        assert hook_decision._broker_call(os.environ, request) == {'taken': False}      # once
        with pytest.raises(pywintypes.error):                                           # the name is held
            hook_decision.serve_decisions(os.environ, founder_decision.CAPABILITY)
        import win32pipe                                                                # Codex d45f1036 #2:
        with pytest.raises(pywintypes.error):                                           # no added instance
            win32pipe.CreateNamedPipe(hook_decision._pipe_name(os.environ), win32pipe.PIPE_ACCESS_DUPLEX,
                                      win32pipe.PIPE_TYPE_MESSAGE | win32pipe.PIPE_READMODE_MESSAGE, 255,
                                      65536, 65536, 0, None)
        # Codex 313b07ae #4 / e7769bce #2: two other processes hold both instances silently (one sends its request
        # and never reads the answer); a third client still gets its decision within its window
        stalls = [subprocess.Popen([sys.executable, '-B', '-c', _STALL, hook_decision._pipe_name(os.environ), mode, '30'],
                                   env=dict(os.environ)) for mode in ('silent', 'unread')]
        try:
            time.sleep(0.5)
            started = time.perf_counter()
            assert hook_decision._broker_call(os.environ, request) == {'taken': False}  # a third still decides
            waited = time.perf_counter() - started
        finally:
            for stall in stalls:
                stall.kill()
        print('BROKER_THIRD_CLIENT_S %.2f' % waited)
        assert waited < 2 * hook_decision._PIPE_PATIENCE / 1000, waited
        spent = []
        for _ in range(60):
            started = time.perf_counter()
            assert hook_decision._broker_call(os.environ, request) == {'taken': False}
            spent.append((time.perf_counter() - started) * 1000)
        spent.sort()
        p95 = spent[int(len(spent) * 0.95) - 1]
        print('BROKER_ROUNDTRIP_MS p50=%.2f p95=%.2f max=%.2f n=%d' % (spent[len(spent) // 2], p95, spent[-1], len(spent)))
        assert p95 < 250, spent
    finally:
        server.kill()
    other = dict(os.environ, ARCHHUB_TEST_STATE_DIR=str(tmp_path / 'fake-state'))
    fake_ready = tmp_path / 'fake-ready'
    fake = subprocess.Popen([str(venv / 'python.exe'), '-B', '-c', _FAKE, hook_decision._pipe_name(other),
                             str(fake_ready)], env=other)
    try:
        _wait_ready(fake_ready)
        assert hook_decision._broker_call(other, {'op': 'take_permit', 'digest': 'd' * 64, 'asker': asker}) is None
    finally:
        fake.kill()


def _start_broker(tmp_path, digest='d' * 64, asker=None):
    ready = tmp_path / ('ready-%d' % time.time_ns())
    asker = asker or {'vendor': 'Codex', 'session': 's9', 'task': '', 'project': ''}
    server = subprocess.Popen([str(Path(sys.prefix) / 'Scripts' / 'pythonw.exe'), '-B', '-c', _BROKER, str(APP), digest,
                               json.dumps(asker), str(ready)], env=dict(os.environ))
    _wait_ready(ready)
    return server


def test_a_reused_pid_starts_with_no_pause_and_repeat_stalls_double_it():
    """Windows reuses pids: the broker keys a client by (pid, creation time), so a NEW process that lands on a
    staller's pid is admitted at once. The staller itself waits 2 s, then 4 s after a second stall; a whole exchange
    clears its record."""
    fairness = hook_decision._PipeFairness()
    staller, newcomer = (4242, 1000), (4242, 2000)
    assert fairness.admit(staller)
    fairness.stalled(staller)
    fairness.release(staller)
    assert not fairness.admit(staller), 'the staller waits out its pause'
    assert fairness.admit(newcomer), 'a new process on the same pid is heard at once'
    fairness.release(newcomer)
    fairness.stalled(staller)   # its second stall
    pause = fairness.cool[staller] - time.monotonic()
    assert 3.5 < pause <= 2 * 2 * hook_decision._PIPE_PATIENCE / 1000, pause
    fairness.served(staller)
    assert staller not in fairness.strikes


def test_his_decisions_get_through_while_eight_hostile_clients_loop(tmp_path, record_property):
    """Codex e7769bce #3: one connection per client process at a time, and a pause after a stall. Eight hostile
    processes hold or stall the pipe for 30 s; his hook still gets each decision within its window. p95 is quoted."""
    server = _start_broker(tmp_path)
    hostile = [subprocess.Popen([sys.executable, '-B', '-c', _STALL, hook_decision._pipe_name(os.environ),
                                 'silent' if n % 2 else 'unread', '30'], env=dict(os.environ)) for n in range(8)]
    request = {'op': 'take_permit', 'digest': 'e' * 64, 'asker': {'vendor': 'Codex', 'session': 's9', 'task': '',
                                                                   'project': ''}, 'card': None}
    spent, missed = [], 0
    try:
        time.sleep(1)
        end = time.time() + 25
        while time.time() < end:
            started = time.perf_counter()
            if hook_decision._broker_call(os.environ, request) != {'taken': False}:
                missed += 1
            spent.append(time.perf_counter() - started)
    finally:
        for process in hostile + [server]:
            process.kill()
    spent.sort()
    p95 = spent[max(0, int(len(spent) * 0.95) - 1)]
    contention = ('n=%d missed=%d p50=%.2fs p95=%.2fs max=%.2fs'
                  % (len(spent), missed, spent[len(spent) // 2], p95, spent[-1]))
    print('BROKER_CONTENTION ' + contention)
    record_property('broker_contention', contention)   # the measured numbers reach the gate's junit
    assert missed == 0 and p95 < 2 * hook_decision._PIPE_PATIENCE / 1000, (missed, spent[-5:])


@pytest.mark.real_broker_binding
def test_an_alias_or_an_ancestor_of_the_state_folder_grants_nothing(tmp_path):
    """Codex e7769bce #1: one canonical identity for pipe name and ownership. While ArchHub serves the real folder,
    a `..` alias of it cannot open a second broker (same canonical pipe), and serving an ANCESTOR folder grants no
    authority over the real store or its owner files (exact equality only)."""
    server = _start_broker(tmp_path)
    real = Path(hook_decision.state_directory(os.environ))
    hold, digest, _asker = _card()
    script = ("import sys, json; sys.path.insert(0, sys.argv[1]); from nodelang import hook_decision as h\n"
              "from nodelang.watcher_owner import WatcherOwner\n"
              "cap = h.open_decision_capability(); out = []\n"
              "try:\n    h.serve_decisions(None, cap); out.append('served')\n"
              "except Exception:\n    out.append('not-served')\n"
              "real = {'ARCHHUB_TEST_STATE_DIR': sys.argv[4]}\n"
              "for call in (lambda: h.ask_apply(sys.argv[2], sys.argv[3], 'approve', real, decided_by='founder', capability=cap),\n"
              "             lambda: WatcherOwner(sys.argv[4]).apply('any', 'd', 'approve', capability=cap)):\n"
              "    try:\n        call(); out.append('decided')\n"
              "    except PermissionError:\n        out.append('refused')\n"
              "print(json.dumps(out))\n")
    try:
        assert hook_decision._pipe_name({'ARCHHUB_TEST_STATE_DIR': str(real / '..' / real.name)}) == \
            hook_decision._pipe_name(os.environ)
        results = {}
        for label, folder in (('alias', real / '..' / real.name), ('ancestor', real.parent)):
            run = subprocess.run([sys.executable, '-B', '-c', script, str(APP), hold, digest, str(real)],
                                 capture_output=True, text=True, timeout=60,
                                 env=dict(os.environ, ARCHHUB_TEST_STATE_DIR=str(folder)))
            results[label] = json.loads(run.stdout.strip().splitlines()[-1])
        assert results == {'alias': ['not-served', 'refused', 'refused'],
                           'ancestor': ['served', 'refused', 'refused']}, results
        assert _status(hold) == 'pending'
    finally:
        server.kill()


def test_one_folder_written_differently_is_one_call(tmp_path):
    """Codex e7769bce #4, flipped by the admission 84e076a2c751 sweep: the card digest binds the folder by its text and
    never resolves it before the card, so a retry spelled differently (case, separator, `..`) is a new call and asks
    again (fail closed); the same spelling is one call."""
    folder = tmp_path / 'Project'
    (folder / 'sub').mkdir(parents=True)
    event = {'vendor': 'claude-code', 'session': 's1', 'tool': 'Write', 'input': {'file_path': 'a.txt'}}
    spellings = [str(folder), str(folder).upper(), str(folder) + os.sep, str(folder / 'sub' / '..')]
    digests = {hook_decision._call_digest(dict(event, cwd=cwd), 'write', 'tool-ask') for cwd in spellings}
    assert len(digests) == len(spellings), spellings
    assert hook_decision._call_digest(dict(event, cwd=spellings[0]), 'write', 'tool-ask') == \
        hook_decision._call_digest(dict(event, cwd=spellings[0]), 'write', 'tool-ask')


# APPROVALPIPE: real disposable pipes, with barriers at the failing OS/display boundaries.
_APPROVALPIPE_SERVER = r'''
import sys, json, time, threading, os
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from nodelang import hook_decision as h
import win32file
folder, mode, row = Path(sys.argv[2]), sys.argv[3], json.loads(sys.argv[4])
native = mode == 'native' or mode.endswith('-native')
mode = mode.removesuffix('-native')
def flag(name):
    (folder / name).write_text('ready')
def wait(name):
    end = time.monotonic() + 12
    while not (folder / name).exists() and time.monotonic() < end:
        time.sleep(.005)
if mode == 'busy':
    h._PIPE_PATIENCE = 10000
if mode == 'expire':
    h.APPROVAL_NODE['params']['expire_seconds'] = .5
real_write = win32file.WriteFile
first = True
def write(handle, data, overlapped=None):
    global first
    if mode in ('late', 'expire') and b'"taken": true' in data and first:
        first = False
        flag('inflight')
        wait('release')
    elif mode == 'cancelled' and b'"taken": true' in data and first:
        first = False
        flag('inflight')
        data += b' ' * (128 * 1024)  # a real pending pipe write: client never drains its outbound buffer
    return real_write(handle, data, overlapped)
win32file.WriteFile = write
real_used = h._permit_used
def used(*args):
    flag('settling')
    if mode == 'display':
        wait('release')
    real_used(*args)
h._permit_used = used
def ordinary(request, environment):
    flag('ordinary-' + str(threading.get_ident()))
    wait('release')
    return {'decision': {}}
h._broker_read_decision = ordinary
cap = h.open_decision_capability()
h.serve_decisions(None, cap)
if mode == 'expire':
    row['at'] = time.time()
h._open_permit(row)
if native:
    assert h._take_permit_here(row['input_digest'], row['asker'])
pool = h._NATIVE_ADMISSIONS if native else h._PERMITS
permit = pool['p1']
(folder / 'original.json').write_text(json.dumps(permit, sort_keys=True))
flag('ready')
while True:
    if (folder / 'release').exists() and not (folder / 'restored.json').exists():
        with h._PERMITS_LOCK:
            restored = pool.get('p1')
        if restored is not None:
            (folder / 'snapshot.tmp').write_text(json.dumps(restored, sort_keys=True))
            (folder / 'snapshot.tmp').replace(folder / 'restored.json')
    time.sleep(.005)
'''


@pytest.fixture
def approvalpipe(tmp_path):
    processes = []

    def start(mode='plain', row=None):
        folder = tmp_path / mode
        folder.mkdir()
        asker = {'vendor': 'Codex', 'session': 'approvalpipe', 'task': '', 'project': ''}
        row = row or {'id': 'p1', 'input_digest': 'd' * 64, 'asker': asker, 'at': time.time()}
        env = dict(os.environ, ARCHHUB_TEST_STATE_DIR=str(folder / 'state'))
        server = subprocess.Popen([str(Path(sys.prefix) / 'Scripts' / 'pythonw.exe'), '-B', '-c',
                                   _APPROVALPIPE_SERVER, str(APP), str(folder), mode, json.dumps(row)], env=env)
        processes.append(server)
        _wait_ready(folder / 'ready')
        return folder, env, {'op': 'take_permit', 'digest': row['input_digest'], 'asker': row['asker'], 'card': 'p1'}

    yield start, processes
    for process in processes:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=10)


def _approvalpipe_client(env, request, processes, folder=None):
    script = ("import sys,json,time; from pathlib import Path; sys.path.insert(0,sys.argv[1]); "
              "from nodelang import hook_decision as h\n"
              "if len(sys.argv)>3:\n"
              "    Path(sys.argv[3]+'-ready').write_text('ready')\n"
              "    while not Path(sys.argv[3]).exists(): time.sleep(.005)\n"
              "print(json.dumps(h._broker_call(None,json.loads(sys.argv[2]))),flush=True)\n")
    args = [sys.executable, '-B', '-c', script, str(APP), json.dumps(request)]
    if folder is not None:
        args.append(str(folder))
    process = subprocess.Popen(args, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    processes.append(process)
    return process


def _approvalpipe_bound_row():
    from nodelang.native_workshop_profile import SERVER_NAME
    event = {'vendor': 'Codex', 'session': 'approvalpipe', 'cwd': '', 'tool': 'example', 'input': {'x': 1}}
    outer = dict(event, tool='mcp__' + SERVER_NAME + '__example')
    row = {'id': 'p1', 'asker': {'vendor': 'Codex', 'session': 'approvalpipe', 'task': '', 'project': ''},
           'at': time.time(), 'rule': 'tool-ask',
           'material': {'vendor': 'Codex', 'session': 'approvalpipe', 'action': 'write', 'cwd': ''},
           'replay': {'kind': 'permit', 'tool': outer['tool'], 'arguments': event['input'], 'cwd': ''},
           'input_digest': hook_decision._call_digest(outer, 'write', 'tool-ask')}
    return row, event


@pytest.mark.parametrize('native', [False, True])
@pytest.mark.parametrize('expired', [False, True])
def test_approvalpipe_failed_delivery_restores_exact_permit_without_extending_it(approvalpipe, expired, native):
    import win32file
    start, processes = approvalpipe
    row, event = _approvalpipe_bound_row()
    folder, env, request = start(('expire' if expired else 'late') + ('-native' if native else ''), row)
    if native:
        request = {'op': 'take_native_admission', 'event': event, 'asker': row['asker']}
    handle = win32file.CreateFile(hook_decision._pipe_name(env), hook_decision._CLIENT_ACCESS, 0, None, 3, 0, None)
    win32file.WriteFile(handle, json.dumps(request).encode())
    _wait_ready(folder / 'inflight')
    # Another process cannot take the reserved permit while its first reply is in flight.
    other = _approvalpipe_client(env, request, processes)
    out, err = other.communicate(timeout=8)
    assert json.loads(out) == {'taken': False}, err
    win32file.CloseHandle(handle)  # the late client left BEFORE the server attempted its reply
    if expired:
        time.sleep(.6)
    (folder / 'release').touch()
    if not expired:
        _wait_ready(folder / 'restored.json')
        assert json.loads((folder / 'restored.json').read_text()) == json.loads((folder / 'original.json').read_text())
    else:
        time.sleep(.1)
    assert hook_decision._broker_call(env, request) == {'taken': not expired}
    assert hook_decision._broker_call(env, request) == {'taken': False}


def test_approvalpipe_reply_precedes_display_and_delivered_answer_cannot_be_replayed(approvalpipe):
    start, processes = approvalpipe
    folder, env, request = start('display')
    client = _approvalpipe_client(env, request, processes)
    _wait_ready(folder / 'settling')
    try:
        out, err = client.communicate(timeout=1)
        assert json.loads(out) == {'taken': True}, err
        assert hook_decision._broker_call(env, request) == {'taken': False}
    finally:
        (folder / 'release').touch()
    assert hook_decision._broker_call(env, request) == {'taken': False}


@pytest.mark.parametrize('native', [False, True])
def test_approvalpipe_two_simultaneous_takes_deliver_exactly_one(approvalpipe, native):
    start, processes = approvalpipe
    row, event = _approvalpipe_bound_row()
    folder, env, request = start('native' if native else 'plain', row)
    if native:
        request = {'op': 'take_native_admission', 'event': event, 'asker': row['asker']}
    clients = [_approvalpipe_client(env, request, processes, folder / ('go%d' % n)) for n in range(2)]
    for n in range(2):
        _wait_ready(folder / ('go%d-ready' % n))
    for n in range(2):
        (folder / ('go%d' % n)).touch()
    replies = [json.loads(p.communicate(timeout=8)[0]) for p in clients]
    assert sorted(r['taken'] for r in replies) == [False, True], replies
    assert hook_decision._broker_call(env, request) == {'taken': False}


@pytest.mark.parametrize('native', [False, True])
def test_approvalpipe_cancelled_real_write_restores_permit(approvalpipe, native):
    import win32file
    start, processes = approvalpipe
    row, event = _approvalpipe_bound_row()
    folder, env, request = start('cancelled' + ('-native' if native else ''), row)
    if native:
        request = {'op': 'take_native_admission', 'event': event, 'asker': row['asker']}
    handle = win32file.CreateFile(hook_decision._pipe_name(env), hook_decision._CLIENT_ACCESS, 0, None, 3, 0, None)
    try:
        win32file.WriteFile(handle, json.dumps(request).encode())
        _wait_ready(folder / 'inflight')
        (folder / 'release').touch()
        _wait_ready(folder / 'restored.json')
        assert json.loads((folder / 'restored.json').read_text()) == json.loads((folder / 'original.json').read_text())
    finally:
        win32file.CloseHandle(handle)
    client = _approvalpipe_client(env, request, processes)
    assert json.loads(client.communicate(timeout=8)[0]) == {'taken': True}


def test_approvalpipe_successful_io_winning_cancellation_is_delivered(tmp_path, monkeypatch):
    import pywintypes
    import win32event
    import win32file
    import win32pipe
    name = hook_decision._pipe_name({'ARCHHUB_TEST_STATE_DIR': str(tmp_path / 'cancel-race')})
    server = win32pipe.CreateNamedPipe(name, win32pipe.PIPE_ACCESS_DUPLEX | hook_decision._OVERLAPPED_PIPE,
                                       win32pipe.PIPE_TYPE_MESSAGE | win32pipe.PIPE_READMODE_MESSAGE, 1,
                                       65536, 65536, 0, None)
    client = None
    try:
        client = win32file.CreateFile(name, hook_decision._CLIENT_ACCESS, 0, None, 3, 0, None)
        win32pipe.ConnectNamedPipe(server, None)
        operation = pywintypes.OVERLAPPED()
        operation.hEvent = win32event.CreateEvent(None, True, False, None)
        win32file.WriteFile(server, b'{"taken": true}', operation)
        # Force the deadline/cancellation branch after the real OS write has already completed.
        monkeypatch.setattr(win32event, 'WaitForSingleObject', lambda *_: win32event.WAIT_TIMEOUT)
        assert hook_decision._within_deadline(server, operation) is True
        assert json.loads(win32file.ReadFile(client, 65536)[1]) == {'taken': True}
    finally:
        if client is not None:
            win32file.CloseHandle(client)
        win32file.CloseHandle(server)


def test_approvalpipe_timeout_keeps_approval_and_does_not_resend(approvalpipe):
    start, processes = approvalpipe
    folder, env, request = start('late')
    assert hook_decision._broker_call(env, request) == {'_app_busy': True}
    _wait_ready(folder / 'inflight')
    (folder / 'release').touch()
    _wait_ready(folder / 'restored.json')
    client = _approvalpipe_client(env, request, processes)
    assert json.loads(client.communicate(timeout=8)[0]) == {'taken': True}
    assert hook_decision._broker_call(env, request) == {'taken': False}


def test_approvalpipe_saturated_ordinary_work_leaves_permit_capacity(approvalpipe):
    start, processes = approvalpipe
    folder, env, request = start()
    clients = [_approvalpipe_client(env, {'op': 'decide_tool'}, processes)
               for _ in range(hook_decision._PIPE_INSTANCES)]
    end = time.monotonic() + 5
    while len(list(folder.glob('ordinary-*'))) < min(3, hook_decision._PIPE_INSTANCES) and time.monotonic() < end:
        time.sleep(.01)
    assert len(list(folder.glob('ordinary-*'))) == min(3, hook_decision._PIPE_INSTANCES)
    began = time.monotonic()
    try:
        assert hook_decision._broker_call(env, request) == {'taken': True}
        assert time.monotonic() - began < 2
        replies = [json.loads(p.communicate(timeout=5)[0]) for p in clients]
        assert {'_cold_required': True} in replies
    finally:
        (folder / 'release').touch()


@pytest.mark.parametrize('busy', [False, True])
def test_approvalpipe_busy_and_closed_refuse_without_making_a_card(approvalpipe, monkeypatch, tmp_path, busy):
    start, processes = approvalpipe
    folder, env, _ = start('busy' if busy else 'plain')
    if busy:
        # Distinct real processes hold every instance, without triggering ordinary-work admission.
        script = ("import sys,time,win32file; from pathlib import Path\n"
                  "h=win32file.CreateFile(sys.argv[1],0x100183,0,None,3,0,None)\n"
                  "Path(sys.argv[2]).write_text('ready'); time.sleep(12)\n")
        for n in range(hook_decision._PIPE_INSTANCES):
            flag = folder / ('silent%d' % n)
            p = subprocess.Popen([sys.executable, '-B', '-c', script, hook_decision._pipe_name(env), str(flag)], env=env)
            processes.append(p)
            _wait_ready(flag)
    else:
        processes[0].kill()
        processes[0].wait(timeout=10)
    monkeypatch.setenv('ARCHHUB_TEST_STATE_DIR', env['ARCHHUB_TEST_STATE_DIR'])
    monkeypatch.setattr(hook_decision, '_is_broker', lambda *_a: False)
    payload = {'tool_name': 'Write', 'tool_input': {'file_path': str(tmp_path / 'note.txt'), 'content': 'note'},
               'cwd': str(tmp_path), 'session_id': 'approvalpipe'}
    hook_decision.write_permissions({'tools': {'Write': 'Ask'}}, capability=founder_decision.CAPABILITY)
    before = hook_decision._ask_path(env).read_bytes() if hook_decision._ask_path(env).exists() else None
    result = hook_decision.decide(payload, 'claude-code', environment=env)
    assert result['verdict'] == 'refuse' and result['rules'] == [('app-busy' if busy else 'app-not-running')], result
    if busy:
        assert 'ArchHub could not answer this call; this call did not run. Run the same call again.' in result['notes'], result
    assert (hook_decision._ask_path(env).read_bytes() if hook_decision._ask_path(env).exists() else None) == before
