"""Real JSONL files: repeat polls must not walk or parse unchanged native logs."""
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from nodelang import agent_status, workshop_tasks


def transcript(tmp_path, monkeypatch, runtime='codex', native='perf-session'):
    monkeypatch.setenv('ARCHHUB_AGENT_PROFILE', str(tmp_path))
    path = (tmp_path / '.codex/sessions/2026/12/15' / ('rollout-test-' + native + '.jsonl')
            if runtime == 'codex' else tmp_path / '.claude/projects/project' / (native + '.jsonl'))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'')
    return path


def message(text):
    return json.dumps({'type': 'response_item', 'payload': {'type': 'message', 'role': 'assistant',
                       'content': [{'type': 'output_text', 'text': text}]}}).encode() + b'\n'


@pytest.mark.parametrize('runtime', ['codex', 'claude'])
def test_second_path_lookup_does_no_directory_walk(tmp_path, monkeypatch, runtime):
    path = transcript(tmp_path, monkeypatch, runtime)
    assert agent_status.transcript_path(runtime, 'perf-session') == path
    with patch.object(Path, 'rglob', side_effect=AssertionError('second recursive walk')), \
            patch.object(Path, 'glob', side_effect=AssertionError('second directory walk')):
        assert agent_status.transcript_path(runtime, 'perf-session') == path
    path.unlink()
    assert agent_status.transcript_path(runtime, 'perf-session') is None
    path.write_bytes(b'')
    assert agent_status.transcript_path(runtime, 'perf-session') == path


def test_transcript_reads_only_appended_bytes_and_recovers_partial_line(tmp_path, monkeypatch):
    path = transcript(tmp_path, monkeypatch)
    first = message('first')
    path.write_bytes(first)
    assert agent_status.read_transcript('codex', 'perf-session')['messages'][0]['text'] == 'first'
    real_open, reads = open, []

    class Observed:
        def __init__(self, stream):
            self.stream = stream
        def __enter__(self):
            return self
        def __exit__(self, *args):
            self.stream.close()
        def __getattr__(self, name):
            return getattr(self.stream, name)
        def read(self, *args):
            reads.append(self.stream.tell())
            return self.stream.read(*args)

    def observed(name, *args, **kwargs):
        stream = real_open(name, *args, **kwargs)
        return Observed(stream) if Path(name) == path else stream

    with patch('builtins.open', observed):
        with patch.object(agent_status.json, 'loads', side_effect=AssertionError('unchanged JSON parsed')):
            again = agent_status.read_transcript('codex', 'perf-session')
        assert reads == []
        again['messages'].clear()  # a consumer cannot mutate another poll's cached result
        second = message('second')
        with real_open(path, 'ab') as stream:
            stream.write(second[:25])
        assert len(agent_status.read_transcript('codex', 'perf-session')['messages']) == 1
        with real_open(path, 'ab') as stream:
            stream.write(second[25:])
        assert [m['text'] for m in agent_status.read_transcript('codex', 'perf-session')['messages']] == ['first', 'second']
    assert reads == [len(first), len(first) + 25]
    path.write_bytes(message('reset'))
    assert [m['text'] for m in agent_status.read_transcript('codex', 'perf-session')['messages']] == ['reset']


def test_refresh_coalesces_repeated_poll_and_skips_unchanged_projection(tmp_path, monkeypatch):
    from nodelang import canvas_documents, session_files
    from nodelang.workshop_mailbox import application_history
    monkeypatch.setenv('ARCHHUB_TEST_STATE_DIR', str(tmp_path / 'state'))
    with application_history() as history:
        task = workshop_tasks.create_session(history, 'Performance repair', select=False)['taskId']
        workshop_tasks.record_step(history, task, 'perf-owner', 'Builder', 'Fix transcript', 'working')
        path = Path(workshop_tasks.get(history, task)['session_path'])
    now = [100.0]
    monkeypatch.setattr(workshop_tasks.time, 'monotonic', lambda: now[0])
    with patch.object(workshop_tasks, 'record_step', wraps=workshop_tasks.record_step) as record:
        workshop_tasks.refresh_steps(path)
        count = record.call_count
        assert count == 1
        with patch.object(session_files, 'read_document', side_effect=AssertionError('per-request refresh')):
            workshop_tasks.refresh_steps(path)
        now[0] += 10
        with patch.object(canvas_documents, 'edit', side_effect=AssertionError('unchanged canvas copied')):
            workshop_tasks.refresh_steps(path)
        assert record.call_count == count


@pytest.mark.parametrize('runtime', ['codex', 'claude'])
def test_incremental_projection_matches_bounded_reader(tmp_path, monkeypatch, runtime):
    path = transcript(tmp_path, monkeypatch, runtime)
    monkeypatch.setattr(agent_status, '_TRANSCRIPT_LIMIT', 900)
    if runtime == 'codex':
        rows = [
            {'type': 'turn_context', 'payload': {'turn_id': 'turn', 'model': 'model'}},
            {'type': 'response_item', 'payload': {'type': 'function_call', 'call_id': 'call', 'name': 'file.read', 'arguments': '{"path":"a"}'}},
            {'type': 'response_item', 'payload': {'type': 'function_call_output', 'call_id': 'call', 'output': 'answer'}},
        ]
        rows += [json.loads(message('text' * 12)) for _ in range(12)]
    else:
        rows = [
            {'type': 'user', 'uuid': 'turn', 'message': {'role': 'user', 'content': [{'type': 'text', 'text': 'hello'}]}},
            {'type': 'assistant', 'message': {'model': 'model', 'content': [{'type': 'tool_use', 'id': 'call', 'name': 'Read', 'input': {'path': 'a'}}]}},
            {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 'call', 'content': 'answer'}]}},
        ]
        rows += [{'type': 'assistant', 'message': {'role': 'assistant', 'content': 'text' * 12}} for _ in range(12)]
    for row in rows:
        with path.open('ab') as stream:
            stream.write(json.dumps(row).encode() + b'\n')
        actual = agent_status.read_transcript(runtime, 'perf-session')
        expected = agent_status._project_transcript(runtime, agent_status._tail_rows(path, 900), path.stat().st_size)
        assert actual == expected
    # Replacement at the same path must discard offsets and prior messages/calls.
    replacement = path.with_suffix('.new')
    replacement.write_bytes(message('replacement') if runtime == 'codex' else b'{}\n')
    replacement.replace(path)
    actual = agent_status.read_transcript(runtime, 'perf-session')
    assert actual == agent_status._project_transcript(runtime, agent_status._tail_rows(path, 900), path.stat().st_size)


def test_path_cache_is_scoped_to_profile_and_rechecks_only_after_deletion(tmp_path, monkeypatch):
    first = transcript(tmp_path / 'first', monkeypatch)
    assert agent_status.transcript_path('codex', 'perf-session') == first
    second = transcript(tmp_path / 'second', monkeypatch)
    assert agent_status.transcript_path('codex', 'perf-session') == second
    monkeypatch.setenv('ARCHHUB_AGENT_PROFILE', str(tmp_path / 'first'))
    with patch.object(Path, 'rglob', side_effect=AssertionError('profile cache lost')):
        assert agent_status.transcript_path('codex', 'perf-session') == first


def test_large_append_and_unfinished_line_keep_bounded_tail(tmp_path, monkeypatch):
    path = transcript(tmp_path, monkeypatch)
    monkeypatch.setattr(agent_status, '_TRANSCRIPT_LIMIT', 900)
    path.write_bytes(message('first'))
    agent_status.read_transcript('codex', 'perf-session')
    with path.open('ab') as stream:
        stream.write(b'x' * 4000 + b'\n' + message('last'))
    actual = agent_status.read_transcript('codex', 'perf-session')
    assert [m['text'] for m in actual['messages']] == ['last']
    for _ in range(4):
        with path.open('ab') as stream:
            stream.write(b'x' * 800)
        agent_status.read_transcript('codex', 'perf-session')
        cached = agent_status._TRANSCRIPT_READS[('codex', str(path))]
        assert len(cached['pending']) <= 900
    with path.open('ab') as stream:
        stream.write(message('continuation is not a new row') + message('real row'))
    actual = agent_status.read_transcript('codex', 'perf-session')
    assert [m['text'] for m in actual['messages']] == ['real row']


def test_unchanged_revision_does_not_deepcopy_canvas(tmp_path):
    from nodelang import canvas_documents, session_files
    path = tmp_path / 'snapshot.archhub'
    document = session_files.new_document('Snapshot')
    canvas_documents.remember(path, document)
    with patch.object(canvas_documents.copy, 'deepcopy', side_effect=AssertionError('unchanged snapshot copied')):
        canvas_documents.remember(path, document)
    document['title'] = 'Replaced at same revision'
    canvas_documents.remember(path, document)
    assert canvas_documents._SNAPSHOTS[str(path).lower()][canvas_documents.revision(document)]['title'] == document['title']
