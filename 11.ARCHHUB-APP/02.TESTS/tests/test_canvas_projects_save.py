"""Compiled Studio in Chromium writes actual files through the existing owner."""
import ast
import json
import os
from pathlib import Path
import subprocess
import sys

from test_task_session_roundtrip import _isolate


def test_canvas_projects_save_rendered(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[2]
    browser_cache = os.environ.get('PLAYWRIGHT_BROWSERS_PATH') or subprocess.check_output(
        ['node', '-p', "require('node:path').join(require('node:os').userInfo().homedir,'AppData/Local/ms-playwright')"],
        text=True, encoding='utf-8', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).strip()
    _isolate(monkeypatch, tmp_path / 'desk')
    from nodelang import nograph_server
    monkeypatch.setattr(nograph_server.NoGraphServer, '_probe_hosts', staticmethod(lambda: []))
    baseline = '--baseline' in sys.argv
    if baseline:
        source = subprocess.check_output(
            ['git', 'show', '70798c553:11.ARCHHUB-APP/01.APP/nodelang/nograph_server.py'], cwd=root, text=True, encoding='utf-8')
        tree = ast.parse(source)
        function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'r_settings_action')
        namespace = dict(vars(nograph_server))
        exec(compile(ast.Module(body=[function], type_ignores=[]), '<HEAD r_settings_action>', 'exec'), namespace)
        monkeypatch.setattr(nograph_server, 'r_settings_action', namespace['r_settings_action'])
        monkeypatch.setitem(nograph_server.ROUTES, '/api/universal/settings-action',
                            ('settings owner', namespace['r_settings_action']))
    state = tmp_path / 'desk/LOCALAPPDATA/ArchHub'
    server = nograph_server.NoGraphServer(state)
    chosen = tmp_path / 'Chosen folder/Chosen name.archhub'
    chosen.parent.mkdir()
    default = tmp_path / 'Default projects and workflows'
    picker_calls = []
    def save_picker(*args):
        picker_calls.append(args)
        return str(chosen)
    server.native_save_file_picker = save_picker
    project_parent = tmp_path / 'Project parent'
    project_parent.mkdir()
    server.native_folder_picker = lambda *_: str(project_parent)
    server.start()
    proof = root.parent / '_WIP/proof'
    proof.mkdir(parents=True, exist_ok=True)
    try:
        result = subprocess.run(
            ['node', '02.TESTS/tests_js/canvas_projects_save_live.cjs'],
            input=json.dumps({'url': server.public_url, 'cookie': server._cookie_token,
                              'browserCache': browser_cache,
                              'chosen': str(chosen), 'default': str(default), 'proof': str(proof), 'baseline': baseline,
                              'projectParent': str(project_parent),
                              'serverStudioPath': str(Path(nograph_server.__file__).resolve().parent / 'studio'),
                              'workspaceStore': str(state / 'settings/workspaces.json')}),
            cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=180,
            env={**os.environ, 'TEMP': str(tmp_path.parent), 'TMP': str(tmp_path.parent)},
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        (proof / ('save-before.log' if baseline else 'save-after.log')).write_text(result.stdout + result.stderr, encoding='utf-8')
        print(result.stdout)
        assert result.returncode == 0, result.stdout + result.stderr
        assert len(picker_calls) == 1
        assert json.loads(chosen.read_text(encoding='utf-8'))['title'] == 'Chosen name'
        saved = json.loads((default / 'New default workflow.archhub').read_text(encoding='utf-8'))
        assert saved['title'] == 'New default workflow'
        receipt = json.loads((proof / 'home-live-receipt.json').read_text(encoding='utf-8'))
        assert (project_parent / 'Browser project/keep.txt').read_text(encoding='utf-8') == 'Project files stay intact.'
        assert all(row['root_id'] != receipt['projectId'] for row in server.files['workspaces'].read()['roots'])
        from nodelang.workshop_mailbox import application_history
        from nodelang.workshop_tasks import get
        with application_history(read_only=True, existing_only=True) as history:
            archived = get(history, receipt['taskId'], settle=False)['archived']
            assert archived == 1
        assert Path(receipt['taskPath']).is_file()
        assert json.loads(Path(receipt['workflowPath']).read_text(encoding='utf-8'))['properties']['state'] == 'archived'
        assert receipt['workflowRestoreState'] == 'open'
    finally:
        server.close()


if __name__ == '__main__':
    import pytest
    raise SystemExit(pytest.main([str(Path(__file__)), '-q', '-s', '-p', 'no:cacheprovider']))
