"""Brief B (R77, R74, R138): Outlook drafts sit inside his own signature with no parameter; Notion gets rows in an
existing database through its OAuth sign-in; Settings never asks for a Notion token.

Temp signature folders and a captured Notion call only: no real mailbox, signature folder or Notion workspace.
"""
from __future__ import annotations

import pytest

from nodelang import connector_operation_evidence as E
from nodelang import host_brokers as B
from nodelang import library_engines as L
from nodelang import notion_mcp as N


class _Mail:
    EntryID = 'synthetic-draft'
    To = ''

    def __init__(self):
        self.HTMLBody = ''
        self.calls = []

    def Save(self):
        self.calls.append('Save')

    def Send(self):
        self.calls.append('Send')


class _Outlook:
    def __init__(self):
        self.mail = _Mail()

    def CreateItem(self, kind):
        return self.mail


def _saved(folder, name, close='Thank you and best regards,'):
    folder.mkdir(exist_ok=True)
    (folder / (name + '.htm')).write_text(
        '<html><body><p>Dear,</p><p>%s</p><p>%s Studio</p></body></html>' % (close, name), encoding='utf-8')


def _draft(monkeypatch, folder, **extra):
    outlook = _Outlook()
    monkeypatch.setattr(L, '_OUTLOOK', [lambda: outlook])
    monkeypatch.setattr(L, '_SIGNATURE_KEYS', ())  # his real profile registry is never read here
    out, said = L.draft_email({'body': 'Sheets attached', 'signature_dir': str(folder), **extra}, {})
    return outlook.mail, out, said


def test_draft_with_no_signature_named_sits_inside_his_saved_signature(tmp_path, monkeypatch):
    _saved(tmp_path / 'Signatures', 'House')
    mail, out, said = _draft(monkeypatch, tmp_path / 'Signatures')
    words = L._visible_mail_text(mail.HTMLBody)
    assert out['out']['draft_only'] is True, said
    assert 'House Studio' in words, 'his own signature, not a bare skeleton'
    assert words.count('Dear,') == 1 and words.count('Thank you and best regards') == 1, words
    assert words.find('Dear,') < words.find('Sheets attached') < words.find('Thank you and best regards')
    assert mail.calls == ['Save'], 'a draft, never a send'


def test_two_saved_signatures_and_no_profile_choice_pick_none(tmp_path, monkeypatch):
    _saved(tmp_path / 'Signatures', 'House')
    _saved(tmp_path / 'Signatures', 'Other')
    assert L.default_signature(tmp_path / 'Signatures', False) == ''
    assert L.default_signature(tmp_path / 'missing', True) == ''


def test_notion_add_row_goes_into_a_database_never_a_loose_page(monkeypatch):
    calls = []
    monkeypatch.setattr(N, 'call_tool', lambda name, arguments, **kw: calls.append((name, arguments)) or {
        'content': [{'type': 'text', 'text': '{"pages": [{"id": "p1"}]}'}]})
    rows = N.add_row('https://www.notion.so/Research-26ab1f9f4c5f80b18d3bd10a6b1d2f4e?v=9', {'Name': 'Link'}, 'Body')
    assert rows == [{'pages': [{'id': 'p1'}]}]
    assert calls[-1] == ('notion-create-pages', {
        'parent': {'type': 'database_id', 'database_id': '26ab1f9f4c5f80b18d3bd10a6b1d2f4e'},
        'pages': [{'properties': {'Name': 'Link'}, 'content': 'Body'}]})
    N.add_row('collection://f336d0bc-b841-465b-8045-024475c079dd', {'Name': 'Link'})
    assert calls[-1][1]['parent'] == {'type': 'data_source_id', 'data_source_id': 'f336d0bc-b841-465b-8045-024475c079dd'}
    for database, properties in (('', {'Name': 'x'}), ('not an id', {'Name': 'x'}),
                                 ('26ab1f9f4c5f80b18d3bd10a6b1d2f4e', {})):
        with pytest.raises(ValueError):
            N.add_row(database, properties)
    N.update_row('26ab1f9f-4c5f-80b1-8d3b-d10a6b1d2f4e', {'Status': 'Done'})
    assert calls[-1] == ('notion-update-page', {'page_id': '26ab1f9f-4c5f-80b1-8d3b-d10a6b1d2f4e',
                                                'command': 'update_properties', 'properties': {'Status': 'Done'}})
    assert len(calls) == 3, 'refused rows never reach Notion'


def test_notion_rows_are_broker_actions_every_agent_gets(monkeypatch):
    specs = {spec['op']: spec for spec in B.BROKER_ACTIONS}
    for op in ('notion.add_row', 'notion.update_row'):
        assert specs[op]['kind'] == 'write' and op in B.ENGINES
    monkeypatch.setattr(N, 'connected', lambda load=None: False)
    out, said = B.ENGINES['notion.add_row']({'database': 'x', 'properties': {'Name': 'y'}}, {})
    assert out['ok'] is False and 'Sign in to Notion' in said and 'token' not in said


def test_meeting_notes_keep_only_new_notes_and_their_open_action_items(monkeypatch):
    """F231 MEETNOTES: only "- [ ]" lines under "## Action Items" are actions (citations dropped); older notes are left."""
    listing = {'content': [{'type': 'text', 'text': '{"results": ['
                            '{"Title": "New", "url": "https://app.notion.com/p/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "Created time": "2026-12-15T09:00:00Z"},'
                            '{"Title": "Old", "url": "https://app.notion.com/p/bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "Created time": "2026-12-01T09:00:00Z"}]}'}]}
    body = {'content': [{'type': 'text', 'text': '## Action Items\n- [ ] Ahmed: send the brief [^https://x#1]\n- [x] closed\n'
                                                  '## Decisions\n- [ ] not an action'}]}
    monkeypatch.setattr(N, 'call_tool', lambda name, args, **kw: listing if name == 'notion-query-meeting-notes' else body)
    notes = N.meeting_notes('2026-12-10T00:00:00Z')
    assert [n['title'] for n in notes] == ['New']
    assert notes[0]['actions'] == ['Ahmed: send the brief']
    assert N.meeting_notes('2026-12-16T00:00:00Z') == []


def test_settings_never_asks_for_a_notion_token():
    for op in ('notion.search', 'notion.connect', 'notion.add_row', 'notion.update_row'):
        text = E.EVIDENCE[op]['unavailable']
        assert 'Sign in to Notion' in text and 'integration token' not in text
