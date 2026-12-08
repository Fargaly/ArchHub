"""PROVENANCE: every agent answer carries where it came from, read from the agent's own tool calls, never its words.

Founder decision 2026-12-08 ("عاوز قرارات", I want decisions), on the research reel: without a dated source a model
answers from training consensus; nothing on the answer said which kind of answer it was. Each answer now carries a
provenance (training + cutoff / fetched URL + date / workspace files / mixed), the same for every agent, kept on the
answer's own Workshop message and read back with the thread. The agents are the fake CLIs of test_chat_acp, each in
its own mode (claude -p stream-json, codex app-server, ACP), extended here with a web fetch and a tool-less answer.
"""
import json
import re
from datetime import date

import pytest

import test_chat_acp as chat

installed, profile = chat.installed, chat.profile   # the fixtures of the chat tests: fake agents on PATH, a temp profile

URL = 'https://arxiv.org/abs/2611.07447'
# A tool-less answer that CLAIMS a fetch: the claim must not make it a fetched answer.
CLAIM = 'I fetched https://example.org/new today, so this is current.'


def _with(source, anchor, branch):
    assert source.count(anchor) == 1, anchor
    return source.replace(anchor, branch + anchor)


FAKE_CLAUDE = _with(chat.FAKE_CLAUDE, '    else:\n        delta("There are ")', '''    elif "fetch" in text:
        assistant({"type": "tool_use", "id": "w1", "name": "WebFetch", "input": {"url": "%s", "prompt": "newest"}})
        tool_result("w1", False)
        delta("Pikovski, Physics Today.")
        assistant({"type": "text", "text": "Pikovski, Physics Today."})
    elif "plain" in text:
        delta("%s")
        assistant({"type": "text", "text": "%s"})
''' % (URL, CLAIM, CLAIM))
FAKE_CODEX = _with(chat.FAKE_CODEX, '        else:\n            note("item/agentMessage/delta", itemId="m1", delta="There are ")', '''        elif "fetch" in text:
            note("item/started", item={"type": "webSearch", "id": "w1", "query": "graviton detection"})
            note("item/completed", item={"type": "webSearch", "id": "w1", "query": "graviton detection",
                                         "action": {"type": "openPage", "url": "%s"}})
            note("item/agentMessage/delta", itemId="m1", delta="Pikovski, Physics Today.")
        elif "plain" in text:
            note("item/agentMessage/delta", itemId="m1", delta="%s")
''' % (URL, CLAIM))
FAKE_CODEX = FAKE_CODEX.replace('{"thread": {"id": "thread-1"}, **started_as(params)}',
                                '{"thread": {"id": "thread-1"}, "model": "gpt-test", **started_as(params)}')
FAKE_ACP = _with(chat.FAKE_AGENT, '        else:\n            update(session, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "There are "}})', '''        elif "fetch" in text:
            update(session, {"sessionUpdate": "tool_call", "toolCallId": "w1", "title": "Fetch", "kind": "fetch",
                             "status": "in_progress", "rawInput": {"url": "%s"}})
            update(session, {"sessionUpdate": "tool_call_update", "toolCallId": "w1", "status": "completed"})
            update(session, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Pikovski, Physics Today."}})
        elif "plain" in text:
            update(session, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "%s"}})
''' % (URL, CLAIM))


@pytest.fixture(autouse=True)
def roaming(profile):  # noqa: F811
    # Windows answers the account folder lookup (cloud_session) only when the profile's Roaming folder exists.
    (profile / 'USERPROFILE' / 'AppData' / 'Roaming').mkdir(parents=True)


@pytest.fixture
def agents(installed, tmp_path, monkeypatch):  # noqa: F811
    install, _log = installed
    for name, source in (('fake_claude.py', FAKE_CLAUDE), ('fake_codex.py', FAKE_CODEX), ('fake_acp.py', FAKE_ACP)):
        (tmp_path / 'bin' / name).write_text(source, encoding='utf-8')
    monkeypatch.setenv('FAKE_CLAUDE_INIT', json.dumps({'mcp_servers': [], 'tools': ['Read', 'WebFetch'],
                                                       'model': 'claude-opus-5-5'}))
    return install


def _ask(handle, prompt):
    from nodelang import nograph_server
    task = chat._task('Graviton question')
    result = nograph_server._chat({'prompt': '@%s %s' % (handle, prompt), 'task': task}, lambda _text: None)
    return result, task


def _stored(task):
    """The answer's provenance as the thread reads it back from the Workshop history."""
    from nodelang import workshop_tasks
    from nodelang.workshop_mailbox import application_history
    with application_history() as history:
        row = next(r for r in workshop_tasks.column(history) if r['id'] == task)
    answers = [m for m in row['agentLog'] if 'provenance' in m]
    assert len(answers) == 1, row['agentLog']
    return answers[0]['provenance']


@pytest.mark.parametrize('handle, command', [('claude', 'claude'), ('codex', 'codex'), ('opencode', 'opencode')])
def test_an_answer_after_a_web_fetch_shows_the_url_and_the_fetch_date(agents, handle, command):
    agents(command)
    result, task = _ask(handle, 'fetch the newest graviton paper')
    expected = [{'url': URL, 'date': date.today().isoformat()}]
    assert result['provenance']['kind'] == 'fetched' and result['provenance']['fetched'] == expected
    stored = _stored(task)
    assert stored['kind'] == 'fetched' and stored['fetched'] == expected


@pytest.mark.parametrize('handle, command, model, cutoff', [('claude', 'claude', 'claude-opus-5-5', '2026-06'),
                                                            ('codex', 'codex', 'gpt-test', ''),
                                                            ('opencode', 'opencode', '', '')])
def test_an_answer_with_no_tool_call_is_training_with_its_cutoff_whatever_it_claims(agents, handle, command, model, cutoff):
    agents(command)
    result, task = _ask(handle, 'plain question')
    assert result['text'] == CLAIM   # the answer says it fetched; it made no call, so it is training
    assert result['provenance'] == {'kind': 'training', 'model': model, 'cutoff': cutoff}
    assert _stored(task) == {'kind': 'training', 'model': model, 'cutoff': cutoff}


def test_claude_and_codex_give_the_same_provenance_for_the_same_work(agents):
    agents('claude')
    agents('codex')
    seen = {}
    for handle in ('claude', 'codex'):
        for prompt in ('fetch the newest graviton paper', 'plain question'):
            result, _task = _ask(handle, prompt)
            seen.setdefault(prompt, []).append({k: v for k, v in result['provenance'].items() if k not in ('model', 'cutoff')})
    assert all(first == second for first, second in seen.values()), seen


def test_a_file_the_agent_read_is_a_workspace_source(agents):
    agents('claude')
    result, task = _ask('claude', 'how many sheets?')   # the fake reads the file "sheets" with Read
    assert result['provenance']['kind'] == 'workspace' and result['provenance']['workspace'] == [{'path': 'sheets'}]
    assert _stored(task)['workspace'] == [{'path': 'sheets'}]


def test_a_refused_call_brings_nothing_into_the_answer():
    from nodelang import provenance
    calls = {}
    provenance.track(calls, {'sessionUpdate': 'tool_call', 'toolCallId': 'w1', 'kind': 'fetch', 'rawInput': {'url': URL}})
    provenance.track(calls, {'sessionUpdate': 'tool_call_update', 'toolCallId': 'w1', 'status': 'failed'})
    provenance.track(calls, {'sessionUpdate': 'tool_call', 'toolCallId': 'r1', 'kind': 'read', 'status': 'completed',
                             'locations': [{'path': 'C:/work/a.txt'}]})
    assert provenance.of(calls) == {'kind': 'workspace', 'model': '', 'cutoff': '', 'workspace': [{'path': 'C:/work/a.txt'}]}


def test_many_long_sources_are_kept_on_the_message_within_its_bounds():
    """Seventy sources, Arabic paths of 1800 characters and long URLs: the answer is still recorded (the evidence field
    holds 64 entries of 512 bytes, no duplicates) and reads back as provenance."""
    from nodelang import provenance
    from nodelang.workshop_live import record_answer
    calls = {}
    for i in range(70):
        item = ({'kind': 'fetch', 'rawInput': {'url': 'https://example.org/%d/' % i + 'a' * 600}} if i % 2 else
                {'kind': 'read', 'rawInput': {'file_path': 'C:/مشروع/%d/' % i + 'ملف' * 600}})
        provenance.track(calls, {'sessionUpdate': 'tool_call', 'toolCallId': str(i), 'status': 'completed', **item})
    value = provenance.of(calls, 'claude-opus-5-5')
    assert value['kind'] == 'mixed' and len(value['fetched']) + len(value['workspace']) == 60
    task = chat._task('Many sources')
    record_answer('where from?', 'From many places.', 'Claude Code', task=task, to='Claude Code',
                  evidence=provenance.to_evidence(value))
    stored = _stored(task)
    assert stored['kind'] == 'mixed' and stored['cutoff'] == '2026-06' and stored['fetched'][0]['url'].startswith('https://example.org/')


def test_a_secret_in_a_fetched_url_is_never_kept():
    from nodelang import provenance
    calls = {}
    provenance.track(calls, {'sessionUpdate': 'tool_call', 'toolCallId': 'w1', 'kind': 'fetch', 'status': 'completed',
                             'rawInput': {'url': 'https://reader:pw9@example.org/page?id=5&access_token=abc123&sig=zz'}})
    provenance.track(calls, {'sessionUpdate': 'tool_call', 'toolCallId': 'w2', 'kind': 'fetch', 'status': 'completed',
                             'rawInput': {'url': 'https://api.example.org/bot123456:AAEhBOweik9ai2o4kVAJ_xyz/getMe?auth=q1w2'}})
    provenance.track(calls, {'sessionUpdate': 'tool_call', 'toolCallId': 'w9', 'kind': 'fetch', 'status': 'completed',
                             'title': 'WebFetch https://example.org/x?access_token=t0k3n9', 'rawInput': {}})
    shaped = ('sk' + '-example0123456789abcdef', 'gh' + 'p_example0123456789abcdefghijklmnopq')   # built here, not literal
    for number, query in enumerate(('Bear' + 'er abcdefgh/ijklmnopwq', 'https://example.org/?q=Bear' + 'er%20qrstuvwxyzabcd')):
        provenance.track(calls, {'sessionUpdate': 'tool_call', 'toolCallId': 'b%d' % number, 'kind': 'fetch',
                                 'status': 'completed', 'rawInput': {'query': query}})
    assert provenance.of({}, shaped[0])['model'] != shaped[0]
    for number, url in enumerate(('https://example.test/s?q=' + shaped[0], 'https://example.test/s?tag[%s]=1' % shaped[0],
                                  'https://example.test/login?next=https%3A%2F%2Fsite.test%2F%3Faccess_token%3Dnestedpw',
                                  'https://someone:portpw55@example.test:bad/page')):
        provenance.track(calls, {'sessionUpdate': 'tool_call', 'toolCallId': 'u%d' % number, 'kind': 'fetch',
                                 'status': 'completed', 'rawInput': {'url': url}})
    provenance.track(calls, {'sessionUpdate': 'tool_call', 'toolCallId': 'f1', 'kind': 'read', 'status': 'completed',
                             'rawInput': {'path': 'C:/work/%s.txt' % shaped[1]}})
    provenance.track(calls, {'sessionUpdate': 'tool_call', 'toolCallId': 'w11', 'kind': 'fetch', 'status': 'completed',
                             'rawInput': {'url': ' https://example.test/page?access_token=spacedtok'}})
    provenance.track(calls, {'sessionUpdate': 'tool_call', 'toolCallId': 'w12', 'kind': 'fetch', 'status': 'completed',
                             'rawInput': {'url': 'see http://example.test/a?token=embeddedtok'}})
    provenance.track(calls, {'sessionUpdate': 'tool_call', 'toolCallId': 'w10', 'kind': 'fetch', 'status': 'completed',
                             'rawInput': {'query': 'troubleshoot https://someone:basicpw77@example.org/'}})
    kept = provenance.to_evidence(provenance.of(calls))
    assert not any(secret in ''.join(kept) for secret in ('abc123', 'zz', 'pw9', 'reader', 'AAEhBOweik9ai2o4kVAJ', 'q1w2', 't0k3n9', 'basicpw77', 'spacedtok', 'embeddedtok',
                                                       shaped[0][3:], 'nestedpw', 'portpw55', shaped[1][4:],
                                                       'ijklmnopwq', 'qrstuvwxyzabcd'))
    assert 't0k3n9' not in json.dumps(calls)   # nothing kept for the chat's later answers holds it either
    # the address stays readable: host, path and the harmless id are kept, each secret value replaced
    assert re.fullmatch(r'https://example\.org/page\?id=5&access_token=(REDACTED|\[redacted\])&sig=REDACTED',
                        provenance.from_evidence(list(kept))['fetched'][0]['url'])


def test_a_failed_claude_server_search_is_not_a_fetched_source():
    """Claude's server-side web_search reports its failure inside its result content, not with is_error."""
    from nodelang import acp_client, provenance
    heard = []
    dialect = acp_client._ClaudeCode(lambda _line: None, heard.append)
    dialect.checked = True
    dialect.heard({'type': 'assistant', 'message': {'content': [
        {'type': 'server_tool_use', 'id': 's1', 'name': 'web_search', 'input': {'query': 'graviton detection 2026'}},
        {'type': 'web_search_tool_result', 'tool_use_id': 's1',
         'content': {'type': 'web_search_tool_result_error', 'error_code': 'unavailable'}}]}})
    calls = {}
    for message in heard:
        provenance.track(calls, message['params']['update'])
    assert provenance.of(calls)['kind'] == 'training'
    heard.clear()
    dialect.heard({'type': 'assistant', 'message': {'content': [
        {'type': 'server_tool_use', 'id': 's2', 'name': 'web_search', 'input': {'query': 'graviton detection 2026'}},
        {'type': 'web_search_tool_result', 'tool_use_id': 's2', 'content': [{'type': 'web_search_result', 'url': URL}]}]}})
    for message in heard:
        provenance.track(calls, message['params']['update'])
    # the pages the search returned are the sources, each with its date; a search that found nothing brings none
    assert provenance.of(calls)['fetched'] == [{'url': URL, 'date': date.today().isoformat()}]
    heard.clear()
    dialect.heard({'type': 'assistant', 'message': {'content': [
        {'type': 'server_tool_use', 'id': 's3', 'name': 'web_search', 'input': {'query': 'nothing at all'}},
        {'type': 'web_search_tool_result', 'tool_use_id': 's3', 'content': []}]}})
    empty = {}
    for message in heard:
        provenance.track(empty, message['params']['update'])
    assert provenance.of(empty)['kind'] == 'training'


def test_a_url_fragment_is_dropped_and_a_query_that_is_not_a_url_is_kept_as_text():
    from nodelang import provenance
    calls = {}
    provenance.track(calls, {'sessionUpdate': 'tool_call', 'toolCallId': 'w1', 'kind': 'fetch', 'status': 'completed',
                             'rawInput': {'url': 'https://example.org/cb#access_token=abc123'}})
    provenance.track(calls, {'sessionUpdate': 'tool_call', 'toolCallId': 'w2', 'kind': 'fetch', 'status': 'completed',
                             'rawInput': {'query': 'https://['}})
    provenance.track(calls, {'sessionUpdate': 'tool_call', 'toolCallId': 'w3', 'kind': 'fetch', 'status': 'completed',
                             'rawInput': {'url': 'https://[broken'}})
    provenance.track(calls, {'sessionUpdate': 'tool_call', 'toolCallId': 'w4', 'kind': 'fetch', 'status': 'completed',
                             'rawInput': {'url': 'https://hooks.example.com/services/T0001/B0002/abcDEF123ghiJKL456mnoPQR7'}})
    provenance.track(calls, {'sessionUpdate': 'tool_call', 'toolCallId': 'r1', 'kind': 'read', 'status': 'completed',
                             'rawInput': {'path': 'C:/work/\udc80bad.txt'}})
    value = provenance.of(calls)
    sources = [row.get('url') or row.get('query') for row in value['fetched']]
    assert sources[0] == 'https://example.org/cb' and 'abc123' not in ''.join(sources) and len(sources) == 4
    assert sources[3] == 'https://hooks.example.com/services/T0001/B0002/REDACTED'
    assert provenance.from_evidence(list(provenance.to_evidence(value)))['workspace'] == [{'path': 'C:/work/?bad.txt'}]


def test_a_follow_up_with_no_call_of_its_own_names_the_sources_read_earlier_in_its_chat(agents):
    """A follow-up in the same chat has the earlier fetch in its context but made no call itself: it shows the earlier
    source marked as carried, never as its own fetch and never as plain training. A new chat starts with none."""
    agents('claude')
    from nodelang import nograph_server
    task = chat._task('Graviton follow-up')
    first = nograph_server._chat({'prompt': '@claude fetch the newest graviton paper', 'task': task}, lambda _text: None)
    later = nograph_server._chat({'prompt': 'plain: shorter please', 'task': task, 'agent': 'claude', 'continue': True},
                                 lambda _text: None)
    assert 'carried' not in first['provenance']
    assert later['provenance']['carried'] is True and later['provenance']['fetched'][0]['url'] == URL
    assert _stored_all(task)[-1]['carried'] is True
    fresh, _other = _ask('claude', 'plain question')
    assert fresh['provenance']['kind'] == 'training' and 'carried' not in fresh['provenance']


def _stored_all(task):
    from nodelang import workshop_tasks
    from nodelang.workshop_mailbox import application_history
    with application_history() as history:
        row = next(r for r in workshop_tasks.column(history) if r['id'] == task)
    return [m['provenance'] for m in row['agentLog'] if 'provenance' in m]


def test_a_file_search_with_no_folder_is_kept_as_a_search_not_a_file():
    from nodelang import provenance
    calls = {}
    provenance.track(calls, {'sessionUpdate': 'tool_call', 'toolCallId': 'g1', 'kind': 'search', 'status': 'completed',
                             'title': 'Grep sheet', 'rawInput': {'pattern': 'sheet'}})
    provenance.track(calls, {'sessionUpdate': 'tool_call', 'toolCallId': 'g2', 'kind': 'search', 'status': 'completed',
                             'rawInput': {'pattern': 'level', 'path': 'C:/work', 'output': 'file text ' * 1000}})
    assert provenance.of(calls)['workspace'] == [{'search': 'sheet'}, {'search': 'level in C:/work'}]
    assert calls['g2']['rawInput'] == {'pattern': 'level', 'path': 'C:/work'}   # a call's whole input is never kept
    provenance.track(calls, {'sessionUpdate': 'tool_call', 'toolCallId': 'g3', 'kind': 'search', 'status': 'completed',
                             'rawInput': {'pattern': '"password": "example-only"'}})
    assert 'example-only' not in json.dumps(calls) and 'example-only' not in json.dumps(provenance.of(calls))
    slashed = 'Abcdef1234567890' + '/' + 'Ghijkl1234567890'   # a key with a slash, searched for as free text
    provenance.track(calls, {'sessionUpdate': 'tool_call', 'toolCallId': 'g4', 'kind': 'search', 'status': 'completed',
                             'rawInput': {'pattern': slashed}})
    assert 'Ghijkl1234567890' not in json.dumps(provenance.of(calls))
    provenance.track(calls, {'sessionUpdate': 'tool_call', 'toolCallId': 'f9', 'kind': 'read', 'status': 'completed',
                             'rawInput': {'path': 'C:\\work\\pass' + 'word=#Example123.txt'}})
    assert 'Example123' not in json.dumps(provenance.of(calls))


def test_a_standard_site_answer_lists_its_cited_pages_and_a_bad_link_loses_nothing(monkeypatch):
    from nodelang import baboom_nograph, nograph_server
    monkeypatch.setattr(baboom_nograph, 'ask', lambda prompt, context='': {
        'text': 'Sheets are numbered by level.', 'steps': [], 'actions': [], 'via': {'family': 'standard', 'model': 'shared-index'},
        'links': [{'title': 'Sheets', 'href': '/std/sheets/'}, {'title': 'Broken', 'href': 'https://[broken'}]})
    result = nograph_server._ask_baboom('how are sheets numbered?')
    urls = [row['url'] for row in result['provenance']['fetched']]
    assert result['answer'].startswith('Sheets are numbered') and urls[0].endswith('/std/sheets/') and len(urls) == 2


@pytest.mark.parametrize('evidence', [
    ['archhub-provenance', '{"kind": ["fetched"]}'],
    ['archhub-provenance', '{"kind": {"a": 1}}'],
    ['archhub-provenance', 'not json'],
    ['archhub-provenance', '[1, 2]'],
])
def test_a_record_that_does_not_read_shows_no_badge_and_breaks_nothing(evidence):
    from nodelang import provenance
    assert provenance.from_evidence(evidence) is None


def test_a_record_keeps_only_text_sources():
    from nodelang import provenance
    value = provenance.from_evidence(['archhub-provenance', '{"kind": "workspace", "model": "", "cutoff": ""}',
                                      '{"path": {"x": 1}}', '{"path": "C:/work/a.txt"}', '{"url": 5, "date": "2026-12-08"}'])
    assert value == {'kind': 'workspace', 'model': '', 'cutoff': '', 'workspace': [{'path': 'C:/work/a.txt'}]}
