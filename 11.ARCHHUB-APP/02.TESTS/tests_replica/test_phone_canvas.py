"""Run a canvas from another device (founder 2026-12-03, T3): a relay canvas.run waits at the one Approve card, and
Approve (here answered as the phone) runs it once. It was held as kind 'canvas' with no node, so Approve failed with
KeyError 'node' and the run never happened."""
import os

from nodelang import cloud_relay, hook_decision, session_files
import founder_decision

PHONE = 'You · phone'  # the Studio's own Approve card, opened on the phone through the account tunnel


def _canvas():
    document = session_files.new_document('Phone run')
    document['nodes'] = [{'id': 'width', 'type': 'data.constant', 'item': 'n_number', 'title': 'Width',
                          'params': {'value': 31}, 'position': {'x': 0, 'y': 0}}]
    return str(session_files.write_document(
        session_files.document_path(session_files.sessions_directory(), document), document))


def test_a_relay_run_waits_at_one_approve_card_and_approve_runs_it_once():
    path = _canvas()
    decision = cloud_relay.remote_gate('canvas.run', {'path': path})
    assert decision['verdict'] == 'ask' and decision.get('hold'), decision
    row = hook_decision._read_holds(hook_decision._ask_path(os.environ))['holds'][decision['hold']]
    assert row['replay'] == {'kind': 'remote', 'tool': 'canvas.run', 'arguments': {'path': path}}, row['replay']
    card = founder_decision.ask_apply(row['id'], row['input_digest'], 'approve', decided_by=PHONE)
    assert card['status'] == 'approved', card
    record = hook_decision.approval_record(os.environ, row['id'])
    assert record['decided']['who'] == PHONE
    held = hook_decision._read_holds(hook_decision._ask_path(os.environ))['holds'][row['id']]
    assert '"width"' in held.get('result', ''), held   # the run's outcome, written once
    again = founder_decision.ask_apply(row['id'], row['input_digest'], 'approve', decided_by=PHONE)
    assert again['status'] == 'approved'   # a second Approve does not run it again
