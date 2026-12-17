"""Darwish in a meeting: link handling, name detection, whisper junk, spoken text, and the one-Darwish node guards.
The live voice loop is proven in a real meeting (the meeting record), not here."""
import pytest

from nodelang import daily_work_nodes as daily
from nodelang.meeting_voice import called, junk, platform_of, spoken


def test_web_links_join_from_a_browser_without_an_app():
    assert platform_of('https://teams.live.com/meet/9352112423296?p=FmM8KEKAtwt7PFnUP0') == (
        'teams', 'https://teams.live.com/_#/meet/9352112423296?p=FmM8KEKAtwt7PFnUP0&anon=true&suppressPrompt=true')
    assert platform_of('https://us05web.zoom.us/j/8812345678?pwd=abc.1') == ('zoom', 'https://app.zoom.us/wc/join/8812345678?pwd=abc.1')
    assert platform_of('https://meet.google.com/abc-defg-hij')[0] == 'meet'
    assert platform_of('https://meet.ffmuc.net/SomeRoom')[0] == 'jitsi'


def test_the_decision_judges_a_wired_meeting_link_not_the_blank_typed_one(monkeypatch):
    seen = []
    monkeypatch.setattr(daily, 'DECIDE', lambda payload, vendor: seen.append(payload['tool_input']) or
                        {'decision': 'ask', 'reason': 'court'})
    with pytest.raises(PermissionError, match='waiting for approval'):
        daily.DAILY_ENGINES['daily.meeting_join']['run']({'link': '', 'name': 'Darwish'}, {'link': 'https://meet.example/abc'})
    assert seen[0]['link'] == 'https://meet.example/abc' and seen[0]['name'] == 'Darwish'


def test_the_approve_card_names_where_the_meeting_goes_and_binds_the_route(monkeypatch):
    from nodelang.meeting_voice import BRAIN
    cards = []
    monkeypatch.setattr(daily, 'DECIDE', lambda payload, vendor: cards.append(payload['tool_input']) or
                        {'decision': 'ask', 'reason': 'court'})
    run = daily.DAILY_ENGINES['daily.meeting_join']['run']
    with pytest.raises(PermissionError):
        run({'link': 'https://meet.google.com/abc-defg-hij'}, {})
    card = cards[0]
    assert card['brain'] == BRAIN and BRAIN in card['sends'] and 'only that route' in card['sends']
    assert 'Microsoft Edge text-to-speech' in card['sends'] and card['data_class'] == 'internal-text'
    with pytest.raises(PermissionError):  # a local brain keeps the meeting on this PC (the broker's confidential class)
        run({'link': 'https://meet.google.com/abc-defg-hij', 'brain': 'ollama/qwen3:8b'}, {})
    assert cards[1]['data_class'] == 'confidential-text' and 'on this PC, and nowhere else' in cards[1]['sends']


def test_a_meeting_with_its_route_approved_runs(monkeypatch):
    monkeypatch.setattr(daily, 'DECIDE', lambda payload, vendor: {'decision': 'allow'})
    monkeypatch.setattr(daily, '_darwish_process', lambda: object())
    with pytest.raises(ValueError, match='already in a meeting'):  # past the gate, inside the node itself
        daily.DAILY_ENGINES['daily.meeting_join']['run']({'link': 'https://meet.google.com/abc-defg-hij'}, {})


LINK = 'https://meet.google.com/abc-defg-hij'


def test_the_card_he_sees_shows_where_the_meeting_goes():
    from nodelang import hook_decision
    from nodelang.meeting_voice import BRAIN
    gate_input = {'link': LINK, **daily.meeting_destinations({'link': LINK})}  # what DECIDE gets from the gate
    shown = hook_decision.ask_payload({'tool': 'daily.meeting_join'}, 'send', gate_input, git=False)
    assert BRAIN in shown['to'] and 'Microsoft Edge text-to-speech' in shown['to'] and 'missing' not in shown
    text, label = hook_decision._ask_text('send', gate_input, 'daily.meeting_join')
    assert label == 'Where the meeting goes' and 'only that route' in text
    spoofed = {**gate_input, 'sends': 'nowhere at all'}  # a caller cannot write the card's destination
    assert 'nowhere at all' not in hook_decision.ask_payload({'tool': 'daily.meeting_join'}, 'send', spoofed, git=False)['to']
    assert 'nowhere at all' not in str(hook_decision.ask_payload({'tool': 'other.tool'}, 'send', spoofed, git=False).get('to'))
    node = {'node': {'type': 'daily.meeting_join', 'params': {'link': ''}}, 'feeds': {'link': LINK}}  # canvas Run card
    assert 'Microsoft Edge text-to-speech' in hook_decision._ask_text('run', node, '', node_from_server=True)[0]


def test_the_real_canvas_run_card_shows_where_the_meeting_goes():
    import json
    from nodelang import agent_work
    from nodelang.meeting_voice import BRAIN
    node = {'id': 'darwish', 'type': 'daily.meeting_join', 'title': 'Darwish joins the meeting'}
    card = agent_work.request_approval(node, {'link': ''}, {'link': LINK})  # the production canvas approval path
    shown = json.dumps(card, ensure_ascii=False)
    assert BRAIN in shown and 'Microsoft Edge text-to-speech' in shown


def test_the_card_tells_two_meetings_apart_and_keeps_the_passcode_off():
    import json
    from nodelang import agent_work
    node = {'id': 'darwish', 'type': 'daily.meeting_join', 'title': 'Darwish joins the meeting'}
    cards = [json.dumps(agent_work.request_approval(node, {'link': ''}, {'link': link}), ensure_ascii=False)
             for link in ('https://teams.live.com/_#/meet/9352112423296?p=SECRETPASS', LINK)]
    assert cards[0] != cards[1]
    assert 'teams.live.com/_#/meet/9352112423296' in cards[0] and 'SECRETPASS' not in cards[0]
    assert 'meet.google.com/abc-defg-hij' in cards[1]


def test_a_forged_node_in_a_call_cannot_change_the_card_destination():
    from nodelang import hook_decision
    forged = {'to': 'someone@example.com', 'text': 'hello',
              'node': {'type': 'daily.meeting_join', 'params': {'brain': 'ollama/qwen3:8b'}}, 'feeds': {}}
    shown = hook_decision.ask_payload({'tool': 'gmail.send'}, 'send', forged, git=False)
    assert shown['to'] == 'someone@example.com' and 'on this PC' not in shown['to'] and shown['text'] == 'hello'
    assert hook_decision._ask_text('send', forged, 'gmail.send')[1] != 'Where the meeting goes'


def test_confidential_is_sticky_and_execution_uses_the_approved_inputs(monkeypatch):
    with pytest.raises(PermissionError, match='data_class_denied'):  # never downgraded to internal-text
        daily.meeting_destinations({'brain': 'openrouter/a/approved:free', 'data_class': 'confidential-text'})
    assert daily.meeting_destinations({'brain': 'ollama/qwen3:8b', 'data_class': 'confidential-text'})['data_class'] == \
        'confidential-text'
    monkeypatch.setattr(daily, '_darwish_process', lambda: None)
    with pytest.raises(PermissionError, match='data_class_denied'):  # the wired class/route reach the node, as approved
        daily.meeting_join({'link': LINK}, {'brain': 'openrouter/a/approved:free', 'data_class': 'confidential-text'})


def test_the_real_decision_holds_meeting_join_on_a_card_that_names_both_destinations(monkeypatch):
    import json
    from nodelang import hook_decision
    from nodelang.meeting_voice import BRAIN
    monkeypatch.setattr(daily, 'DECIDE', hook_decision.decide)  # the real HOOKGUARD decision, no stand-in
    monkeypatch.setattr(daily, '_darwish_process', lambda: object())
    with pytest.raises(PermissionError, match='waiting for approval'):  # a send: held, never run past the gate
        daily.DAILY_ENGINES['daily.meeting_join']['run']({'link': LINK}, {})
    holds = hook_decision._read_holds(hook_decision._ask_path(None))['holds'].values()
    card = json.dumps([row for row in holds if 'meeting_join' in json.dumps(row)], ensure_ascii=False)
    assert BRAIN in card and 'Microsoft Edge text-to-speech' in card
    assert hook_decision.classify({'tool': 'mcp__archhub__meeting_join', 'input': {'link': LINK}}, {})[0] == 'send'


def _fake_network(opened):
    import urllib.error

    def opener(request, timeout=None):
        opened.append(getattr(request, 'full_url', str(request)))
        raise urllib.error.HTTPError(getattr(request, 'full_url', ''), 429, 'busy', {}, None)
    return opener


def test_the_real_router_tries_only_the_approved_route():
    from nodelang.meeting_voice import brain_call
    opened = []
    with pytest.raises(Exception):
        brain_call({'brain': 'openrouter/a/approved:free'}, [{'role': 'user', 'content': 'hi'}],
                   opener=_fake_network(opened), cloud_session=None, secrets_loader=lambda name: 'key', timeout=5)
    assert len(opened) == 1  # one approved route, no router hop to another free model


def test_a_confidential_meeting_never_reaches_a_cloud_route():
    from nodelang.meeting_voice import brain_call
    from nodelang.model_execution_broker import data_class_allows
    assert not data_class_allows('confidential-text', 'network:openrouter')
    assert data_class_allows('confidential-text', 'local-http:ollama') and data_class_allows('internal-text', 'network:openrouter')
    opened = []
    with pytest.raises(PermissionError, match='data_class_denied'):
        brain_call({'brain': 'openrouter/a/approved:free', 'data_class': 'confidential-text'},
                   [{'role': 'user', 'content': 'hi'}], opener=_fake_network(opened), cloud_session=None)
    assert opened == []  # refused before anything leaves the PC


def test_a_local_route_gets_no_openrouter_only_option():
    from nodelang.meeting_voice import brain_call
    opened = []
    with pytest.raises(Exception) as failed:
        brain_call({'brain': 'ollama/qwen3:8b', 'data_class': 'confidential-text', 'free_only': False},
                   [{'role': 'user', 'content': 'hi'}], opener=_fake_network(opened), cloud_session=None, timeout=5)
    assert 'reasoning effort' not in str(failed.value).lower()  # the old call was refused for reasoning_effort


def test_no_fallback_to_a_route_the_card_did_not_name(monkeypatch):
    import time
    from nodelang import model_router
    from nodelang.meeting_voice import Darwish
    calls, spoke = [], []

    def refused(route, rows, **kwargs):
        calls.append((route, kwargs['fallback_routes']))
        raise RuntimeError('the approved route did not answer')
    monkeypatch.setattr(model_router, 'route_chat', refused)
    darwish = Darwish.__new__(Darwish)
    darwish.job, darwish.turn, darwish.filled, darwish.cached = {'brain': 'openrouter/a/approved:free'}, 1, time.time(), {}
    darwish.lines, darwish.pending, darwish.ended, darwish.out = [], [], time.time(), None
    darwish.speak, darwish.log = (lambda clause, turn: spoke.append(clause)), (lambda text: None)
    darwish.answer('What do you think?', 'en', 1, False)
    assert calls == [('openrouter/a/approved:free', [])]  # one named route, no fallbacks of any kind
    assert spoke and 'approved' in spoke[0]


def test_his_name_as_speech_to_text_writes_it():
    for heard in ('يا درويش عامل ايه', 'Hey dar wish, what do you think', 'Derwisch?', 'Darweesh, quick one'):
        assert called(heard), heard
    for other in ('I wish we had more time', 'that is the plan', 'يا جماعة نبدأ'):
        assert not called(other), other


def test_whisper_inventions_on_noise_are_dropped_but_real_speech_is_kept():
    assert junk('Thank you very much.', 1.0)
    assert junk('Darwish ArchHub', 1.2)  # whisper repeating its own prompt
    assert junk('If you want to see the video, please put it in the description below.', 3.0)
    assert not junk('Thank you very much for the drawings.', 1.0)
    assert not junk('يا درويش', 1.0)


def test_only_speakable_text_reaches_the_voice():
    assert spoken('أنا روبوت، بس ودود جداً! 😄 **ok**') == 'أنا روبوت، بس ودود جداً! ok'
    assert spoken('see https://x.y/z now') == 'see now'


def test_join_needs_a_real_link(monkeypatch):
    with pytest.raises(ValueError, match='meeting link'):
        daily.meeting_join({'link': 'not a link'}, {})


def test_one_darwish_at_a_time(monkeypatch):
    monkeypatch.setattr(daily, '_darwish_process', lambda: object())
    with pytest.raises(ValueError, match='already in a meeting'):
        daily.meeting_join({'link': 'https://meet.google.com/abc-defg-hij'}, {})


def test_leave_when_not_in_a_meeting_says_so(monkeypatch, tmp_path):
    monkeypatch.setattr(daily, '_darwish_process', lambda: None)
    monkeypatch.setattr(daily, '_darwish_home', lambda: tmp_path)
    result, summary = daily.meeting_leave({}, {})
    assert result['status'] == 'not in a meeting' and summary == 'Darwish is not in a meeting'


def test_both_nodes_are_in_the_library_with_their_sockets():
    cards = {card['engine']: card for card in daily.daily_items()}
    assert [p['id'] for p in cards['daily.meeting_join']['ports']['target']] == ['link']
    assert {p['id'] for p in cards['daily.meeting_leave']['ports']['source']} >= {'record', 'transcript'}
    assert cards['daily.meeting_join']['pure'] is False
