"""His deletes pressed in the compiled Studio: what he chose goes, nothing else, and Undo brings it back."""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

import pytest
import test_canvas_parametric as fixtures

profile = fixtures.profile


@pytest.mark.timeout(300)
def test_every_reported_delete_does_what_it_says(profile):
    from nodelang.nograph_server import NoGraphServer, _create_task
    from nodelang.session_files import read_document, write_document
    from nodelang.workshop_mailbox import application_history
    from nodelang.workshop_tasks import open_session
    server = NoGraphServer(profile / 'server')

    def canvas(title):
        task = _create_task(server, title)
        with application_history() as history:
            path = open_session(history, task['taskId'])['path']
        document, parts = read_document(path), fixtures.workflow()
        for node in parts['nodes']:
            node['position'] = {'x': node['position']['x'] * 1.7, 'y': -340}  # room for the wires between them
        document['nodes'] += parts['nodes']
        document['wires'] += parts['wires']
        write_document(path, document)
        return {'id': task['taskId'], 'path': str(path)}

    main, inner = canvas('Delete presses'), canvas('Embedded piece')
    kept = profile / 'brief.txt'
    kept.write_text('his file', encoding='utf-8')
    other = profile / 'other.txt'
    other.write_text('his other file', encoding='utf-8')
    rows = [{'id': 'file:%016x' % n, 'name': path.name, 'path': str(path), 'kind': 'Project file'}
            for n, path in enumerate((kept, other))]
    server.files['project-files'].write({'files': rows})
    server.thread = threading.Thread(target=server.httpd.serve_forever, daemon=True)
    server.thread.start()
    try:
        result = subprocess.run(['node', str(Path(__file__).parents[1] / 'tests_js/delete_presses.mjs')],
            input=json.dumps({'url': server.public_url + '/studio/?bootstrap=' + server.browser_bootstrap_token,
                              'main': main, 'inner': inner, 'rows': rows,
                              'python': sys.executable, 'app': str(Path(__file__).parents[2] / '01.APP'),
                              'list': str(server.settings_dir / 'project-files.json')}),
            text=True, encoding='utf-8', capture_output=True, timeout=240, env=os.environ.copy(),
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        assert result.returncode == 0, result.stdout + result.stderr
        assert kept.read_text(encoding='utf-8') == 'his file'
        assert server.files['project-files'].read()['files'] == rows
    finally:
        server.close()
