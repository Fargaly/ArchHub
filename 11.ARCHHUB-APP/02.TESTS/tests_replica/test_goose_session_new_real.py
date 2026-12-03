"""BABOOM chat: the session/new request GooseAdapter.ask really sends is accepted by the real packaged goose.exe.

The QA run on build 81342e1 showed every BABOOM chat failing: Goose 1.54.0 refused session/new with -32602
"enabledExtensions: data did not match any variant of untagged enum McpServer" (the archhub-agent stdio server
lacked ACP's required "env"). This drives the real binary headless over ACP, in a temporary GOOSE_PATH_ROOT,
with no provider key and no host program. The archhub-agent command is swapped for a no-op process (same keys),
so no Workshop connector starts.
"""
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from nodelang import goose_adapter
from nodelang.acp_client import AcpRefused, AcpTransport


def _goose_exe():
    for candidate in (os.environ.get("ARCHHUB_GOOSE_EXE"),
                      os.path.join(os.environ.get("LOCALAPPDATA", ""), "ArchHub", "runtime", "goose", "goose.exe")):
        if candidate and Path(candidate).is_file():
            return candidate
    return None


@pytest.mark.skipif(_goose_exe() is None, reason="no packaged goose.exe on this machine (set ARCHHUB_GOOSE_EXE)")
def test_real_goose_accepts_baboom_session_new(tmp_path, monkeypatch):
    real_server = goose_adapter.workshop_mcp_server

    def inert_workshop(session_id):
        value = real_server(session_id)
        value["server"] = {**value["server"], "args": ["-c", "pass"]}  # same request shape, no connector process
        return value
    monkeypatch.setattr(goose_adapter, "workshop_mcp_server", inert_workshop)

    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "TEMP", "TMP", "COMSPEC", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "PATH"}}
    env.update(GOOSE_PATH_ROOT=str(tmp_path), GOOSE_PROVIDER="openrouter", GOOSE_MODEL="openrouter/free",
               GOOSE_MODE="approve", GOOSE_TELEMETRY_ENABLED="false")
    process = subprocess.Popen([_goose_exe(), "acp"], cwd=str(tmp_path), env=env, stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    transport = AcpTransport(process, label="Goose")
    errors, methods = [], []
    request = transport.request

    def recording(method, params, **kwargs):
        methods.append(method)
        kwargs["response_error"] = lambda error: errors.append((method, error))
        return request(method, params, **kwargs)
    transport.request = recording
    runtime = SimpleNamespace(transport=transport, work_dir=tmp_path, close=transport.close,
                              host_extension={"type": "http", "name": "archhub-hosts", "url": "http://127.0.0.1:9/mcp",
                                              "headers": [{"name": "Authorization", "value": "Bearer ${ARCHHUB_HOSTS_TOKEN}"}]})
    try:
        import time
        init = transport.request("initialize", {"protocolVersion": 1, "clientInfo": {"name": "test", "version": "1"},
            "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}},
            deadline=time.monotonic() + 30)
        assert init.get("protocolVersion") == 1
        try:
            goose_adapter.GooseAdapter(runtime).ask("Say hello.", "", "openrouter/free", turn_seconds=60)
        except AcpRefused:
            pass  # no provider key here: the prompt may fail; session/new is what this proves
        assert not [e for m, e in errors if m == "session/new"], errors
        assert "session/prompt" in methods, (methods, errors)
    finally:
        transport.close()
        if process.poll() is None:
            process.kill()


def test_workshop_server_is_an_acp_stdio_server():
    """The shape the pinned ACP schema requires of a stdio McpServer, read from the value the adapter sends."""
    server = goose_adapter.workshop_mcp_server("connector-test")["server"]
    assert "type" not in server
    assert {"name", "command", "args", "env"} <= set(server)
    assert server["env"] == [] and isinstance(server["args"], list)
