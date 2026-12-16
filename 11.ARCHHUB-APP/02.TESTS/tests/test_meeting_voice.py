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
