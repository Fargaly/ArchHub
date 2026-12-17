"""The actual Studio save payload round-trips through the Home owner."""
import json
from pathlib import Path
import subprocess

import pytest


def test_actual_client_payload_on_a_fresh_home_round_trips(tmp_path):
    from nodelang.nograph_server import JsonFile
    from nodelang.settings_owner import home_layout
    app = Path(__file__).resolve().parents[2]
    body = json.loads(subprocess.check_output(
        ['node', str(app / '02.TESTS/tests_js/home_layout_payload.cjs')], text=True, cwd=app))
    settings = JsonFile(tmp_path / 'settings.json', {})
    result = home_layout(body['function'], body['args'], settings)
    assert result['homeLayout']['board'] == body['args'][0]['board']
    assert result['homeLayout']['width'] == 300
    assert home_layout(settings=settings) == result


def test_partial_board_save_keeps_existing_session_preferences(tmp_path):
    from nodelang.nograph_server import JsonFile
    from nodelang.settings_owner import home_layout
    settings = JsonFile(tmp_path / 'settings.json', {'homeLayout': {
        'width': 360, 'collapsed': True, 'resume': 'task-1', 'order': ['task-1'], 'hidden': []}})
    result = home_layout('setHomeLayout', [{'board': {'v': 3, 'blocks': []}}], settings)
    assert result['homeLayout']['resume'] == 'task-1'
    assert result['homeLayout']['width'] == 360


@pytest.mark.parametrize('value', [{'unexpected': True}, {'width': 12}, {'order': ['x', 'x']}])
def test_invalid_home_save_preserves_the_file(tmp_path, value):
    from nodelang.nograph_server import JsonFile
    from nodelang.settings_owner import home_layout
    settings = JsonFile(tmp_path / 'settings.json', {})
    before = settings.read()
    with pytest.raises(ValueError):
        home_layout('setHomeLayout', [value], settings)
    assert settings.read() == before
