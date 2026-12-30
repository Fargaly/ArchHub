"""Home's Projects block: its number and its list agree, and a waiting approval counts under its own project."""
import json
import os
from pathlib import Path
import subprocess
import threading

import pytest

import test_canvas_parametric as fixtures

profile = fixtures.profile


@pytest.mark.timeout(300)
def test_projects_agree_and_an_approval_keeps_its_project(profile):
    from nodelang import hook_decision
    from nodelang.nograph_server import NoGraphServer, _create_task
    office = profile / 'Office tower'
    office.mkdir()
    root = {'root_id': 'workspace:0123456789ab', 'label': office.name, 'path': str(office), 'privacy': 'private',
            'state': 'registered', 'available': True}
    held = hook_decision._ask_path(os.environ)
    held.parent.mkdir(parents=True, exist_ok=True)
    # As the hook keeps it when the asking session has no session file: only the scope names the project.
    hold = {'id': 'app:ask:home-projects', 'input_digest': 'home-projects', 'status': 'pending', 'at': 1.0,
            'title': 'Delete', 'who': 'Codex', 'taskTitle': '', 'project': '', 'text': 'rm old.txt', 'textLabel': '',
            'summary': 'Delete one file', 'permit_open': False, 'payload': {'what': 'Delete one old file'},
            'replay': {'kind': 'hook', 'tool': 'Bash', 'arguments': {}, 'cwd': str(office)},
            'scope': {'project': root['root_id'], 'projectName': root['label'], 'remember': []},
            'record': {'asked': {'who': 'Codex', 'when': '', 'what': ''}, 'decided': None}}
    hook_decision._write_holds(held, {'holds': {hold['id']: hold}})
    before = held.read_bytes()
    server = NoGraphServer(profile / 'server')
    (server.settings_dir / 'workspaces.json').write_text(json.dumps({'roots': [root]}), encoding='utf-8')
    _create_task(server, 'A session without a project')
    server.thread = threading.Thread(target=server.httpd.serve_forever, daemon=True)
    server.thread.start()
    try:
        result = subprocess.run(['node', str(Path(__file__).parents[1] / 'tests_js/home_projects.mjs')],
            input=json.dumps({'url': server.public_url + '/studio/?bootstrap=' + server.browser_bootstrap_token,
                              'project': root['label']}),
            text=True, encoding='utf-8', capture_output=True, timeout=120, env=os.environ.copy(),
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        assert result.returncode == 0, result.stdout + result.stderr
        assert held.read_bytes() == before, 'looking at Home changed the file of waiting approvals'
    finally:
        server.close()
