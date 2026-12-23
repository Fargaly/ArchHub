"""BRAINJUNK: synthetic telemetry never becomes a personal memory."""
from types import SimpleNamespace

import pytest

from nodelang import brain_files


TOOL_ROWS = [
    "Grep(keys{glob, path, pattern}) → keys{filenames, mode}",
    "StructuredOutput(keys{schema}) → Structured output provided successfully",
    "mcp__visualize__read_me(keys{modules, platform}) → Error: result exceeds maximum allowed tokens",
    "Bash(keys{command, description}) → keys{backgroundTaskId}",
    "mcp__Claude_Browser__tabs_context(keys{}) → list[1]",
]


@pytest.fixture
def brain(monkeypatch):
    brain_files.close()
    monkeypatch.setattr(brain_files, 'sync_in_background', lambda **kwargs: None)
    yield brain_files
    brain_files.close()


def seed(brain):
    connection = brain._db()
    with brain._tx(connection):
        for index, text in enumerate(TOOL_ROWS + ['Prefers short replies']):
            brain._open_belief(connection, str(index), 'fact', text, 100.0 + index, 'synthetic', text)
    return connection


def test_tool_call_feed_writes_no_brain_memory(brain):
    # The current owner receives historical PostToolUse facts via account sync.
    connection = brain._db()
    with brain._tx(connection):
        for index, text in enumerate(TOOL_ROWS):
            assert brain._incoming(connection, {'id': 'observe:' + str(index), 'text': text,
                                   'kind': 'fact', 'scope': 'user', 'hlc': '0000000000200000.pc',
                                   'extra': {'source': 'hook.observe'}}) == 0
    result = brain.call('brain.write', {'ops': [
        {'op': 'add', 'fragment': {'id': 'tool', 'text': TOOL_ROWS[0]}},
        {'op': 'add', 'fragment': {'id': 'real', 'text': 'Prefers short replies'}}]})
    assert result['written'] == 1
    assert connection.execute('SELECT count(*) FROM beliefs').fetchone()[0] == 1


def test_purge_is_count_only_idempotent_and_preserves_real_memories(brain):
    connection = seed(brain)
    assert brain.purge_tool_call_memories(connection, dry_run=True) == len(TOOL_ROWS)
    assert connection.execute('SELECT count(*) FROM beliefs').fetchone()[0] == 6
    assert brain.purge_tool_call_memories(connection) == len(TOOL_ROWS)
    assert brain.purge_tool_call_memories(connection) == 0
    assert connection.execute('SELECT text FROM beliefs').fetchall() == [('Prefers short replies',)]
    assert connection.execute('SELECT count(*) FROM evidence').fetchone()[0] == 1
    for table in ('chunks', 'chunk_fts', 'chunk_vec'):
        assert connection.execute('SELECT count(*) FROM ' + table).fetchone()[0] == 1
    assert connection.execute('PRAGMA foreign_key_check').fetchall() == []


def test_settings_list_api_migrates_existing_tool_rows_once(brain):
    seed(brain)
    # Simulate an existing store predating the one-time migration.
    connection = brain._db()
    connection.execute("DELETE FROM brain_migrations WHERE name='BRAINJUNK'")
    brain.close()
    from nodelang.nograph_server import r_brain
    reply = r_brain(None, SimpleNamespace(path='/api/universal/brain-export', body={}))
    assert reply['ok'] is True
    assert [fact['body'] for folder in reply['facts']['folders'] for fact in folder['facts']] == ['Prefers short replies']
    brain.close()
    assert brain.call('brain.list_facts', {})['held'] == 1


def test_purge_and_rejected_cloud_telemetry_propagate_deletion_without_text(brain):
    connection = seed(brain)
    brain.purge_tool_call_memories(connection)
    outgoing = brain._outgoing(connection, 0)
    tombstones = [fragment for fragment in outgoing if fragment.get('valid_until')]
    assert {fragment['id'] for fragment in tombstones} == {str(i) for i in range(len(TOOL_ROWS))}
    assert all(fragment['text'] == 'Tool-call telemetry removed' for fragment in tombstones)
    with brain._tx(connection):
        assert brain._incoming(connection, {'id': 'cloud-only', 'text': TOOL_ROWS[0],
                                           'hlc': '0000000000200000.pc'}) == 0
    assert any(fragment['id'] == 'cloud-only' and fragment.get('valid_until')
               for fragment in brain._outgoing(connection, 0))
    assert brain.call('brain.list_facts', {})['held'] == 1


def test_edit_and_legacy_import_preserve_facts_without_telemetry(brain, tmp_path):
    brain.write([{'op': 'add', 'fragment': {'id': 'real', 'text': 'Prefers short replies'}}])
    assert brain.call('brain.edit_fact', {'fragment_id': 'real', 'text': TOOL_ROWS[0]})['edited'] is False
    import json
    legacy = tmp_path / 'brain.json'
    legacy.write_text(json.dumps({'facts': [{'id': 'old-tool', 'text': TOOL_ROWS[1]},
                                           {'id': 'old-fact', 'text': 'Uses metric units'}]}), encoding='utf-8')
    brain._import_json(brain._db(), legacy)
    assert brain.call('brain.list_facts', {})['held'] == 2


def test_tombstone_advances_past_future_cloud_clock_and_real_memory_can_replace_it(brain):
    connection = brain._db()
    future = 4000000000.0
    with brain._tx(connection):
        brain._open_belief(connection, 'future', 'fact', TOOL_ROWS[0], future, 'synthetic', '')
    brain.purge_tool_call_memories(connection)
    first = connection.execute('SELECT at FROM brain_telemetry_tombstones').fetchone()[0]
    assert first > future
    with brain._tx(connection):
        assert brain._incoming(connection, {'id': 'future', 'text': TOOL_ROWS[0],
                                           'hlc': str(int((future + 100) * 1000)) + '.pc'}) == 0
    second = connection.execute('SELECT at FROM brain_telemetry_tombstones').fetchone()[0]
    assert second > future + 100
    with brain._tx(connection):
        brain._incoming(connection, {'id': 'future', 'text': TOOL_ROWS[0],
                                     'hlc': str(int((future + 100) * 1000)) + '.pc'})
    assert connection.execute('SELECT at FROM brain_telemetry_tombstones').fetchone()[0] == second
    with brain._tx(connection):
        assert brain._incoming(connection, {'id': 'future', 'text': 'Prefers short replies',
                                           'hlc': '0000000000200000.pc'}) == 0
    brain.write([{'op': 'add', 'fragment': {'id': 'future', 'text': 'Prefers short replies'}}])
    assert connection.execute('SELECT count(*) FROM brain_telemetry_tombstones').fetchone()[0] == 0
    assert not any(fragment.get('valid_until') for fragment in brain._outgoing(connection, 0))
    assert int(brain._outgoing(connection, 0)[0]['hlc'].split('.')[0]) / 1000 > second
