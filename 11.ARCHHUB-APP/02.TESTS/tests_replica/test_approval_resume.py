"""Explicit card decisions wake only their native asker; no real agent or host runs."""
import os

import pytest

import founder_decision
from nodelang import hook_decision as hooks, nograph_server, workshop_live, workshop_mailbox as mailbox


VENDORS = [('claude-code', 'claude', {'claude/sessionID': 'resume-origin'}),
           ('codex', 'codex', {'threadId': 'resume-origin'}),
           ('opencode', 'opencode', {'ai.opencode/sessionID': 'resume-origin'}),
           ('gemini-cli', 'gemini', {'gemini/sessionID': 'resume-origin'}),
           ('cursor', 'cursor', {'cursor/conversationID': 'resume-origin'}),
           ('goose', 'goose', {'goose/sessionID': 'resume-origin'})]


@pytest.fixture
def pushes(monkeypatch):
    sent = []
    monkeypatch.setattr(hooks, '_private_pushes', lambda *a: False)
    monkeypatch.setattr(workshop_live, 'push', lambda *a, **k:
                        sent.append((a, k)) or ('delivered', 'workshop', ''))
    monkeypatch.setattr(hooks, '_release_ask', lambda *a:
                        pytest.fail('a held native call was replayed server-side'))
    return sent


def held(tmp_path, vendor):
    payload = {'tool_name': 'Bash', 'tool_input': {'command': 'git push -q origin HEAD:main'},
               'session_id': 'resume-origin', 'cwd': str(tmp_path)}
    first = hooks.decide(payload, vendor)
    assert first['verdict'] == 'ask', first
    row = hooks._read_holds(hooks._ask_path(os.environ))['holds'][first['hold']]
    return payload, row


def answer(row, decision, via):
    if via == 'WhatsApp':
        return nograph_server._decide_from_whatsapp('ask', row['id'], row['input_digest'], decision,
                                                   {'via': 'whatsapp', 'message': 'test-1'})
    return nograph_server._answer_approval('', 'ask', row['id'], row['input_digest'], decision)


@pytest.mark.parametrize('vendor,runtime,context', VENDORS)
@pytest.mark.parametrize('via', ['Home', 'WhatsApp'])
def test_approve_resumes_exactly_once_and_identical_retry_is_one_time(tmp_path, pushes, vendor, runtime, context, via):
    payload, row = held(tmp_path, vendor)
    assert pushes == []
    for _ in range(2):
        answer(row, 'approve', via)
    assert len(pushes) == 1
    args, options = pushes[0]
    assert args[:2] == (runtime, 'resume-origin')
    assert 'Approved: %s. Run the same call again now; the one-time permit is ready.' % row['title'] in args[2]
    assert options['permission_mode'] == 'bypass'
    assert hooks.decide(payload, vendor)['verdict'] in ('allow', 'organize')
    assert hooks.decide(payload, vendor)['verdict'] == 'ask'
    assert len(pushes) == 1


@pytest.mark.parametrize('vendor,runtime,context', VENDORS)
@pytest.mark.parametrize('via', ['Home', 'WhatsApp'])
def test_deny_sends_stop_message_without_a_permit(tmp_path, pushes, vendor, runtime, context, via):
    _, row = held(tmp_path, vendor)
    answer(row, 'deny', via)
    assert len(pushes) == 1
    assert pushes[0][0][:2] == (runtime, 'resume-origin')
    assert 'Denied: %s. Do not retry; continue without it.' % row['title'] in pushes[0][0][2]
    assert not hooks._take_permit(row['input_digest'], os.environ, row['asker'])


@pytest.mark.parametrize('vendor,runtime,context', VENDORS)
@pytest.mark.parametrize('decision', ['approve', 'deny'])
def test_offline_session_reads_decision_on_its_next_turn(tmp_path, monkeypatch, pushes, decision, vendor, runtime, context):
    monkeypatch.setattr(workshop_live, 'push', lambda *a, **k: ('failed', 'workshop', 'session offline'))
    _, row = held(tmp_path, vendor)
    founder_decision.ask_apply(row['id'], row['input_digest'], decision)
    # On reconnect the same native session declares through its existing connector, then reads pending.
    mailbox.call('declare', {'task': 'resume test', 'paths': [str(tmp_path)],
                            'status': 'working', 'request_id': 'TEST-RESUME'}, context)
    pending = mailbox.call('pending', {}, context)
    text = str(pending)
    assert ('Approved: ' if decision == 'approve' else 'Denied: ') + row['title'] in text
    assert row['title'] not in str(mailbox.call('pending', {}, {'threadId': 'unrelated-session'}))


@pytest.mark.parametrize('outcome', ['expired', 'withdrawn'])
def test_non_decision_never_resumes(tmp_path, pushes, outcome):
    _, row = held(tmp_path, 'codex')
    if outcome == 'expired':
        hooks.expire_approval(os.environ, row['id'])
    else:
        hooks.withdraw_approval(os.environ, row['id'], 'test owner')
    assert pushes == []


def test_automatic_approval_never_resumes(tmp_path, monkeypatch, pushes):
    _, row = held(tmp_path, 'codex')
    monkeypatch.setattr(hooks, '_automatic_release', lambda *a: True)
    monkeypatch.setattr(hooks, '_automatic_row', lambda *a: True)
    hooks.ask_apply(row['id'], row['input_digest'], 'approve', decided_by='standing rule')
    assert pushes == []


@pytest.mark.parametrize('decision', ['approve', 'deny'])
def test_nogate2_resume_names_card_and_exact_call(tmp_path, monkeypatch, decision):
    sent = []
    monkeypatch.setattr(workshop_live, 'deliver', lambda history, message_id, recipients, sender, text, **kw:
                        sent.append(text))
    target = {'tool': 'mcp__archhub_agent_coordination__revit_run',
              'arguments': {'tool': 'revit_execute_csharp', 'arguments': {'code': 'Doc.Save();'}}}
    mailbox.approval_decision({'vendor': 'codex', 'session': 'resume-origin'}, 'Run',
                             decision, 'app:ask:exact-card', target=target)
    assert len(sent) == 1
    assert 'app:ask:exact-card' in sent[0]
    assert target['tool'] in sent[0]
    assert 'revit_execute_csharp' in sent[0] and 'Doc.Save();' in sent[0]
