"""A task whose session file was moved or deleted opens with a plain refusal, never an HTTP 400.

The release crawl saw "400 /api/universal/workshop" on Home and Settings: the Studio's openTaskGraph for a task whose
.archhub file was gone raised FileNotFoundError, which the server answered as a bad request."""
from test_task_session_roundtrip import _isolate, _post, _Studio


def test_open_task_with_a_missing_session_file_is_a_plain_refusal(tmp_path, monkeypatch):
    _isolate(monkeypatch, tmp_path / 'desk')
    from nodelang.nograph_server import NoGraphServer

    monkeypatch.setattr(NoGraphServer, '_probe_hosts', staticmethod(lambda: []))
    state = tmp_path / 'desk' / 'LOCALAPPDATA' / 'ArchHub'
    state.mkdir()
    server = NoGraphServer(state).start()
    client = _Studio(server)
    try:
        task = client.workshop('createTask', 'Drawing set review')['taskId']
        view = client.workshop('openTaskGraph', task)
        from pathlib import Path
        Path(view['path']).unlink()
        status, body = _post(client.connection, '/api/universal/workshop', {
            'action': 'data-api', 'function': 'openTaskGraph', 'args': [task],
            'root': 'app:workshop', 'scope': 'app:workshop', 'request_id': 'missing-file'}, client.headers)
        assert status == 200, (status, body)
        assert body['result']['ok'] is False
        assert body['result']['error'].startswith("This task's session file is no longer on this PC")
        assert str(tmp_path) not in body['result']['error']
    finally:
        client.close()
        server.close()
