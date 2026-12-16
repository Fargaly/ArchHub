from nodelang import hook_decision, whatsapp_approvals


def test_model_code_is_a_disclosure_and_whatsapp_uses_the_same_plain_summary():
    code = 'using Autodesk.Revit.DB; /* OPTION_C_CODE_SENTINEL */'
    payload = hook_decision.ask_payload({'tool': 'mcp__revit_execute_csharp'}, 'write', {
        'code': code, 'transaction_name': 'Rename walls', 'model_name': 'Tower.rvt', 'view_name': 'L01'}, git=False)
    assert payload['what'] == 'Rename walls in Tower.rvt / L01'
    assert payload['code'] == code and 'run' not in payload
    card = {'payload': payload, 'who': 'Builder', 'title': 'Apply model changes'}
    note = whatsapp_approvals.card_text(card)
    assert payload['what'] in note and 'OPTION_C_CODE_SENTINEL' not in note
    group = {'who': 'Builder', 'action': 'Edit', 'members': [
        {'status': 'pending', 'what': payload['what']},
        {'status': 'approved', 'what': 'Already completed'}]}
    text = whatsapp_approvals.group_text(group)
    assert payload['what'] in text and 'Already completed' not in text


def test_shell_commands_never_become_the_visible_sentence():
    payload = hook_decision.ask_payload({'tool': 'exec_command'}, 'run', {'cmd': 'echo OPTION_C_SHELL_SENTINEL'}, git=False)
    assert 'OPTION_C_SHELL_SENTINEL' not in payload['what']
    assert hook_decision._command_summary('python -m pytest 02.TESTS/tests/test_canvas_rails.py -q') == 'Run tests for canvas rails'
    assert hook_decision._command_summary('node --test 02.TESTS/tests_js/canvas_rails.cjs') == 'Run tests for canvas rails'
    assert hook_decision._command_summary('npm run build:studio') == 'Build studio'


def test_whatsapp_still_shows_the_actual_message_before_approving_a_send():
    card = {'payload': {'what': 'Send the weekly report', 'to': 'Client'}, 'who': 'Builder',
            'text': 'The complete proposed message.', 'summary': 'Weekly report'}
    assert card['text'] in whatsapp_approvals.card_text(card)
    card['payload']['code'] = 'do_not_show_inline();'
    assert card['text'] not in whatsapp_approvals.card_text(card)
