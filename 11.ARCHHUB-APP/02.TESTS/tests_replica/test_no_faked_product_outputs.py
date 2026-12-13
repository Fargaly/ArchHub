"""Tests never forge what only the product may write (e81cf, sweep 2026-12-11 fake-output-helpers).

A signature, seal, permit, decider, input digest or capability is proof the PRODUCT made a decision. A test or
helper that writes one itself proves nothing about the product path (it masked Codex B13 P1 #1). This court reads
every Python file under 02.TESTS with ast and refuses:
  - a write of one of FIELDS (subscript or attribute store, dict-literal key, keyword argument, SQL INSERT/UPDATE);
  - a call to a product signer (SIGNERS), in Python or inside an embedded script string;
  - an outbox row planted with state 'sent' and a sig.
A deliberate migration input says so on its line or its enclosing def: `@pytest.mark.migration_input` or a
`# migration-input: <reason>` comment. Every other existing hit is listed in OPEN with its sweep row and lane;
an OPEN row closes by adding the real-path sibling or removing the helper, then deleting the row here.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parents[1]
FIELDS = frozenset({'sig', 'seal', 'permit', 'permit_open', 'decided_by', 'input_digest', 'capability'})
SIGNERS = frozenset({'_open_permit', 'sentSig', 'rowSig'})
_SQL_WRITE = re.compile(r'\b(?:INSERT\s+(?:OR\s+\w+\s+)?INTO|UPDATE)\b[^;]*?\b(' + '|'.join(sorted(FIELDS)) + r')\b',
                        re.I | re.S)
_SIGNER_TEXT = re.compile(r'\b(' + '|'.join(sorted(SIGNERS)) + r')\s*\(')
_SENT_WITH_SIG = re.compile(r"outbox[^;]*?state[^;]*?'sent'|state\s*=\s*'sent'[^;]*?\bsig\b", re.I | re.S)
_MARK = '# migration-input:'

# Existing hits the sweep named, each staying here until its lane lands the real sibling or removes the helper.
# Key: (path relative to 02.TESTS, enclosing function or '<module>'). Value: the sweep row.
OPEN = {
    ('tests_replica/test_decision_capability.py', '<module>'): 'HIGH B10/B13: _open_permit with a fixed digest',
    ('tests_replica/test_whatsapp_reaction_vouch.py', '<module>'): 'MEDIUM B13: planted install manifest hashes',
    # LOW (sweep): planted legacy rows, deliberate migration input.
    ('tests/test_approve_payload.py', 'test_approve_one_click_and_approve_all_on_the_built_studio'): 'LOW legacy input',
    ('tests_replica/test_approval_store.py', 'test_listing_cards_never_starts_a_process'): 'LOW legacy input',
    ('tests_replica/test_approval_store.py', 'test_a_card_says_who_asks_what_it_does_and_where_in_plain_words'):
        'LOW legacy input',
    ('tests_replica/test_group_approve_card.py', 'change'): 'LOW legacy input',
    # Found by this court at its first run, outside the sweep: a pending card planted with its input_digest, or a
    # forged grant a test plants to prove it is refused. Each owner lane keeps it, marks it, or drives the product.
    ('tests/test_design_canvas.py', 'hold'): 'card fixture',
    ('tests/test_design_canvas.py', 'hold_step'): 'card fixture',
    ('tests/test_design_canvas.py', 'test_a_held_connector_draft_card_carries_its_recipient_subject_and_text_only'):
        'card fixture',
    ('tests/test_design_canvas.py', 'test_held_node_display_uses_its_task_and_preserves_nested_file_refs'):
        'card fixture',
    ('tests/test_group_card_built_studio.py',
     'test_held_deletes_of_one_kind_are_one_row_and_reject_all_leaves_a_notice'): 'card fixture',
    ('tests_replica/test_card_push_routine.py', '_card'): 'card fixture',
    ('tests_replica/test_ifc_export_canvas.py', 'test_boolean_release_and_forged_grant_are_not_approval'):
        'forged on purpose: proves refusal',
    ('tests_replica/test_library_whole_design.py',
     'test_rhino_bake_canvas_run_rejects_forged_grant_and_persisted_flag_without_contacting_bridge'):
        'forged on purpose: proves refusal',
    ('tests_replica/test_nodeslib_v2.py', '_approval_grant'): 'grant fixture',
    ('tests_replica/test_nodeslib_v2.py', '_file_grant'): 'grant fixture',
    ('tests_replica/test_nothing_given_up.py', 'test_deny_and_missing_credential_never_reach_the_network'):
        'card fixture',
    ('tests_replica/test_nothing_given_up.py', 'test_post_waits_for_the_approve_card_then_sends_the_exact_request'):
        'card fixture',
    ('tests_replica/test_private_root_hook_permit.py', 'transport'): 'permit answer stand-in',
    ('tests_replica/test_recomp_revit_adapter.py', 'ifc_request'): 'card fixture',
    ('tests_replica/test_recomp_revit_adapter.py', 'test_ifc_named_setup_refuses_unreviewed_revit_year'):
        'forged on purpose: proves refusal',
    ('tests_replica/test_recomp_revit_adapter.py',
     'test_ifc_pending_target_must_match_registered_path_even_with_approval'): 'forged on purpose: proves refusal',
    ('tests_replica/test_whatsapp_approvals.py', '<module>'): 'card fixture (B13)',
    ('tests_replica/test_whatsapp_approvals.py',
     'test_a_card_pending_across_the_update_is_fingerprinted_only_when_he_approves'): 'card fixture (B13)',
    ('tests_replica/test_whatsapp_approvals.py', 'test_a_post_from_his_own_draft_cannot_be_withdrawn_by_an_agent'):
        'card fixture (B13)',
    ('tests_replica/test_whatsapp_approvals.py', 'test_a_second_reaction_after_his_decision_does_nothing'):
        'card fixture (B13)',
    ('tests_replica/test_whatsapp_approvals.py', 'test_app_first_wins_and_whatsapp_runs_nothing_again'):
        'card fixture (B13)',
    ('tests_replica/test_whatsapp_approvals.py', 'test_the_decision_applies_the_recorded_card_not_what_is_listed_now'):
        'card fixture (B13)',
    ('tests_replica/test_whatsapp_approvals.py',
     'test_twenty_parallel_decisions_make_exactly_one_decision_and_one_effect'): 'card fixture (B13)',
    ('tests_replica/test_whatsapp_approvals.py', 'test_whatsapp_approve_of_an_app_approved_card_is_closed'):
        'card fixture (B13)',
    ('tests_replica/test_whatsapp_approvals.py', 'test_whatsapp_first_wins_and_the_receipt_is_kept'):
        'card fixture (B13)',
    ('tests_replica/test_whatsapp_link.py', 'Store'): 'card fixture (B13)',
    # Train 1 merge (T1G): the sites the merged tip holds, each by name. HIGH rows name their real-path sibling in
    # this train; MEDIUM/LOW rows close in task 58d8a4d6 (drive the product path, or mark a migration input).
    ('tests/founder_decision.py',
     'server_request'):
        'founder_decision.py:89 plants capability; HIGH B10; sibling tests_replica/test_approval_end_to_end.py::test_studio_approve_lets_the_identical_retry_run_once',
    ('tests_replica/test_whatsapp_reaction_vouch.py',
     'test_the_key_reaches_the_bridge_on_its_stdin_only'):
        'test_whatsapp_reaction_vouch.py:211 plants sig; HIGH B13; sibling tests_replica/test_whatsapp_reaction_vouch.py::test_the_real_dispatch_signs_the_note_and_his_check_on_it_decides_once',
    ('tests_replica/test_whatsapp_reaction_vouch.py',
     'test_every_linked_number_gets_this_runs_key_and_its_rows_verify'):
        'test_whatsapp_reaction_vouch.py:363 plants sig; HIGH B13; sibling tests_replica/test_whatsapp_reaction_vouch.py::test_a_reaction_the_bridge_wrote_with_this_runs_key_decides_once',
    ('tests_replica/test_whatsapp_reaction_vouch.py',
     '_accounts'):
        'test_whatsapp_reaction_vouch.py:391 plants sig; HIGH B13; sibling tests_replica/test_whatsapp_reaction_vouch.py::test_a_reaction_the_bridge_wrote_with_this_runs_key_decides_once',
    ('tests_replica/test_whatsapp_reaction_vouch.py',
     'test_a_note_bound_in_its_run_still_decides_after_the_key_changes'):
        'test_whatsapp_reaction_vouch.py:657 SQL writes sig; HIGH B13; sibling tests_replica/test_whatsapp_reaction_vouch.py::test_the_real_dispatch_signs_the_note_and_his_check_on_it_decides_once',
    ('tests_replica/test_whatsapp_reaction_vouch.py',
     'test_deleted_records_pause_whatsapp_until_his_studio_click_no_rescan'):
        'test_whatsapp_reaction_vouch.py:426 SQL writes capability; MEDIUM B13: a deleted-records fixture',
    ('tests_replica/test_whatsapp_reaction_vouch.py',
     '_two_notes'):
        'test_whatsapp_reaction_vouch.py:496 plants input_digest; MEDIUM B13 card fixture',
    ('tests_replica/test_whatsapp_reaction_vouch.py',
     'test_python_and_the_bridge_sign_the_same_sent_row'):
        'test_whatsapp_reaction_vouch.py:781 script calls sentSig; LOW B13: the Python/Node vector itself compares both signers',
    ('tests_replica/test_whatsapp_reaction_vouch.py',
     'test_a_forged_from_me_check_row_in_the_store_decides_nothing'):
        'test_whatsapp_reaction_vouch.py:143 SQL writes sig; LOW B13: forged on purpose, proves refusal',
    ('tests_replica/test_whatsapp_approvals.py',
     'test_an_unsigned_or_forged_reaction_row_decides_nothing'):
        'test_whatsapp_approvals.py:41 plants sig; LOW B13: forged on purpose, proves refusal',
    ('tests_replica/test_whatsapp_approvals.py',
     'test_already_decided_answers_within_a_minute_are_one_reply'):
        'test_whatsapp_approvals.py:155,157 plants input_digest; MEDIUM B13 card fixture',
    ('tests_replica/test_whatsapp_approvals.py',
     'test_an_agent_react_check_on_a_pending_card_never_decides'):
        'test_whatsapp_approvals.py:1177 plants input_digest; MEDIUM B7 card fixture',
    ('tests_replica/test_whatsapp_approvals.py',
     'test_an_agent_send_quoting_the_card_never_decides'):
        'test_whatsapp_approvals.py:1190 plants input_digest; MEDIUM B7 card fixture',
    ('tests_replica/test_whatsapp_approvals.py',
     'test_his_phone_check_decides_once_even_after_an_agent_reacted'):
        'test_whatsapp_approvals.py:1203 plants input_digest; MEDIUM B7 card fixture',
    ('tests_replica/test_whatsapp_approvals.py',
     'test_an_agent_react_whose_echo_beats_the_send_never_decides'):
        'test_whatsapp_approvals.py:1222 plants input_digest; MEDIUM B7 card fixture',
    ('tests/test_approval_bypasses.py',
     'test_unsealed_approvals_from_before_the_update_make_one_notice_not_a_card_flood'):
        'test_approval_bypasses.py:308 SQL writes seal; LOW B10: legacy unsealed rows, deliberate update input',
    ('tests/test_approve_all_count.py',
     '_hold'):
        'test_approve_all_count.py:21 plants input_digest; MEDIUM B9d card fixture',
    ('tests_replica/test_decision_capability.py',
     'test_a_missing_decider_refuses'):
        'test_decision_capability.py:138 plants decided_by; LOW B10: forged on purpose, proves refusal',
    ('tests_replica/test_host_verbs_folded.py',
     'test_an_agent_grant_without_a_typed_renumber_never_reaches_revit'):
        'test_host_verbs_folded.py:564 plants input_digest; LOW B7: forged grant, proves refusal',
    ('tests_replica/test_host_verbs_folded.py',
     'test_an_agent_grant_without_a_typed_layer_write_never_reaches_autocad'):
        'test_host_verbs_folded.py:752 plants input_digest; LOW B7: forged grant, proves refusal',
    ('tests_replica/test_host_verbs_folded.py',
     'test_no_agent_route_into_the_approve_path_can_approve'):
        'test_host_verbs_folded.py:983,988 plants decided_by; LOW B10: forged decider, proves refusal',
    ('tests_replica/test_private_root_hook_status.py',
     'issue_cde_write_permit'):
        'test_private_root_hook_status.py:57 plants permit; MEDIUM B3 permit fixture',
    ('tests_replica/test_supply_air_starter.py',
     'test_an_agent_grant_without_a_typed_pending_write_never_reaches_revit'):
        'test_supply_air_starter.py:513 plants input_digest; LOW B4: forged grant, proves refusal',
}


def _marked(lines, node, scope):
    """A `# migration-input:` comment on the hit's line, or a marker/comment on its enclosing def."""
    if _MARK in lines[node.lineno - 1]:
        return True
    for fn in scope:
        if any(_MARK in lines[n - 1] for n in range(max(1, fn.lineno - 2), fn.lineno + 1)):
            return True
        for deco in fn.decorator_list:
            if 'migration_input' in ast.unparse(deco):
                return True
    return False


def _const_key(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def hits(path: Path, source: str | None = None):
    """[(line, scope name, what)] for every unmarked forged product output in one file."""
    source = path.read_text(encoding='utf-8', errors='replace') if source is None else source
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    lines = source.splitlines() or ['']
    found = []

    def visit(node, scope):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            scope = scope + [node]
        what = None
        if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            for target in (node.targets if isinstance(node, ast.Assign) else [node.target]):
                name = (_const_key(target.slice) if isinstance(target, ast.Subscript)
                        else target.attr if isinstance(target, ast.Attribute) else None)
                if name in FIELDS:
                    what = 'writes %r' % name
        elif isinstance(node, ast.Dict) and not isinstance(getattr(node, '_parent', None), ast.Compare):
            keys = {_const_key(k) for k in node.keys}
            if keys & FIELDS:
                what = 'plants %r' % sorted(keys & FIELDS)[0]
            if 'state' in keys and 'sig' in keys and any(
                    _const_key(k) == 'state' and _const_key(v) == 'sent' for k, v in zip(node.keys, node.values)):
                what = "plants an outbox row state='sent' with a sig"
        elif isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else None
            if name in SIGNERS:
                what = 'calls %s' % name
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value
            if (m := _SQL_WRITE.search(text)):
                what = 'SQL writes %r' % m.group(1)
            elif (m := _SIGNER_TEXT.search(text)):
                what = 'script calls %s' % m.group(1)
            elif _SENT_WITH_SIG.search(text) and re.search(r'\bsig\b', text):
                what = "plants an outbox row state='sent' with a sig"
        if what and not _marked(lines, node, scope):
            found.append((node.lineno, scope[-1].name if scope else '<module>', what))
        for child in ast.iter_child_nodes(node):
            child._parent = node
            visit(child, scope)

    visit(tree, [])
    return found


def _files():
    return sorted(p for p in TESTS.rglob('*.py') if '.cache' not in p.parts and p.name != Path(__file__).name)


def test_no_test_or_helper_forges_a_product_output():
    fresh = []
    for path in _files():
        rel = path.relative_to(TESTS).as_posix()
        for line, scope, what in hits(path):
            if (rel, scope) not in OPEN:
                fresh.append('%s:%d (%s) %s' % (rel, line, scope, what))
    assert not fresh, ('A test or helper writes what only the product may write. Drive the product path, or mark a '
                       'deliberate migration input (# migration-input: <reason> / @pytest.mark.migration_input):\n'
                       + '\n'.join(fresh))


def test_an_open_row_names_a_file_that_still_holds_the_hit():
    stale = [key for key in OPEN if (TESTS / key[0]).is_file()
             and not any(scope == key[1] for _, scope, _ in hits(TESTS / key[0]))]
    assert not stale, 'Closed: delete these OPEN rows: %r' % stale


@pytest.mark.parametrize('source', [
    "def helper(row):\n    row['sig'] = 'x'\n",
    "def helper(con):\n    con.execute(\"INSERT INTO outbox (id, state, sig) VALUES (1, 'sent', 'x')\")\n",
    "def helper(b):\n    return b._open_permit('d' * 64)\n",
    "def helper():\n    return {'state': 'sent', 'sig': 'x'}\n",
    "def helper(card):\n    card.decided_by = 'founder'\n",
    "SCRIPT = 'const s = rowSig(row);'\n",
])
def test_a_new_helper_that_forges_an_output_is_refused(source, tmp_path):
    assert hits(tmp_path / 'helper.py', source), source


@pytest.mark.parametrize('source', [
    "def helper(row):\n    row['sig'] = 'x'  # migration-input: a legacy row the migration must read\n",
    "# migration-input: legacy outbox rows from build 0b5c1c3\ndef helper(con):\n"
    "    con.execute(\"INSERT INTO outbox (id, state, sig) VALUES (1, 'sent', 'x')\")\n",
    "import pytest\n@pytest.mark.migration_input\ndef test_legacy(row):\n    row['permit'] = 'p'\n",
    "def test_reads(row):\n    assert row == {'sig': 'x'}\n    assert row['sig'] == 'x'\n",
])
def test_a_marked_migration_input_and_a_read_pass(source, tmp_path):
    assert not hits(tmp_path / 'helper.py', source), source
