"""Raw agent tools cannot replace pending social-card state; reads stay admitted."""
import pytest

from nodelang import hook_decision
from nodelang.user_paths import state_directory


def _target():
    target = state_directory() / 'settings' / 'social.json'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text('{"sentinel":"unchanged"}', encoding='utf-8')
    return target


def _decision(tool, data, tmp_path):
    return hook_decision.decide({'tool_name': tool, 'tool_input': data,
                                'cwd': str(tmp_path), 'session_id': 'social-state-court'}, 'claude-code')


@pytest.mark.parametrize('tool', ['Write', 'Edit', 'mcp__filesystem__write_file', 'Bash'])
def test_raw_state_changes_are_refused(tmp_path, tool):
    target = _target()
    path = target.as_posix()
    data = {'file_path': path, 'content': '{}'}
    if tool == 'Edit':
        data = {'file_path': path, 'old_string': 'unchanged', 'new_string': 'changed'}
    elif tool == 'mcp__filesystem__write_file':
        data = {'path': path, 'content': '{}'}
    elif tool == 'Bash':
        data = {'command': "printf '{}' > '" + path + "'"}
    result = _decision(tool, data, tmp_path)
    assert result['verdict'] == 'refuse', result
    assert target.read_text(encoding='utf-8') == '{"sentinel":"unchanged"}'


@pytest.mark.parametrize('tool', ['Read', 'Bash'])
def test_state_reads_remain_allowed(tmp_path, tool):
    target = _target()
    data = {'file_path': target.as_posix()} if tool == 'Read' else {
        'command': "cat -- '" + target.as_posix() + "'"}
    result = _decision(tool, data, tmp_path)
    assert result['verdict'] == 'allow', result
    assert target.read_text(encoding='utf-8') == '{"sentinel":"unchanged"}'
