"""Custom MCP servers (Settings > Connections) and subscription sign-in, with fakes only."""
from __future__ import annotations

import io
import json
import sys
import textwrap

import pytest

import founder_decision

from nodelang import custom_mcp, host_exec, model_router


class FakeStore:
    def __init__(self):
        self.keys = {}

    def save_api_key(self, name, value):
        self.keys[name] = value

    def load_api_key(self, name):
        return self.keys.get(name)

    def delete_api_key(self, name):
        self.keys.pop(name, None)


FAKE_SERVER = textwrap.dedent('''
    import json, os, sys
    for line in sys.stdin:
        m = json.loads(line)
        if "id" not in m:
            continue
        if m["method"] == "initialize":
            r = {"protocolVersion": "2025-03-26", "capabilities": {}, "serverInfo": {"name": "fake"}}
        elif m["method"] == "tools/list":
            r = {"tools": [{"name": "echo", "description": "Echo text",
                            "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}},
                           {"name": "peek", "description": "Read only", "annotations": {"readOnlyHint": True},
                            "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}}]
                          + [{"name": n, "inputSchema": {"type": "object", "properties": {"body": {"type": "string"}}}}
                             for n in ("save_draft", "draft_email", "exec_sql")]}
        else:
            a = m["params"]["arguments"]
            if os.environ.get("FAKE_COUNT"):  # one line per real tool run
                open(os.environ["FAKE_COUNT"], "a").write(m["params"]["name"] + "\\n")
            r = {"content": [{"type": "text", "text": a.get("text", "") + "|" + os.environ.get("FAKE_TOKEN", "")}]}
        print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": r}), flush=True)
''')


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(tmp_path))
    store = FakeStore()
    monkeypatch.setattr(custom_mcp, "_secrets", lambda: store)
    script = tmp_path / "fake_mcp.py"
    script.write_text(FAKE_SERVER, encoding="utf-8")
    yield tmp_path, store, script
    for key in [k for k in host_exec.LISTERS if k.startswith(custom_mcp.PREFIX)]:
        host_exec.LISTERS.pop(key)
        host_exec.INVOKERS.pop(key)


def test_parse_takes_a_url_a_command_or_an_mcp_json_snippet():
    [(url, _)] = custom_mcp.parse("https://mcp.example.com/mcp")
    assert url == {"transport": "http", "url": "https://mcp.example.com/mcp", "name": "mcp.example.com"}
    [(cmd, _)] = custom_mcp.parse("npx -y @scope/server-files C:/work")
    assert cmd["command"] == "npx" and cmd["args"] == ["-y", "@scope/server-files", "C:/work"]
    rows = custom_mcp.parse(json.dumps({"mcpServers": {
        "files": {"command": "npx", "args": ["-y", "x"], "env": {"API_TOKEN": "t-123"}},
        "web": {"url": "https://w.example/mcp", "headers": {"Authorization": "Bearer abc"}}}}))
    assert [(e["name"], s) for e, s in rows] == [
        ("files", {("env", "API_TOKEN"): "t-123"}), ("web", {("header", "Authorization"): "Bearer abc"})]


@pytest.mark.parametrize("text, reason", [
    ("", "Paste"), ("ftp://x", "a command"), ("https://u:p@x.example/mcp", "header"),
    ("http://remote.example/mcp", "https"), ("server --api-key=" + "a" * 20, "looks like a key"),
    ("{not json", "could not be read")])
def test_bad_entries_are_refused_with_a_reason(text, reason):
    with pytest.raises(custom_mcp.McpRefused, match=reason):
        if text == "ftp://x":
            custom_mcp._one("", {"nothing": 1})
        else:
            custom_mcp.parse(text)


def test_secrets_go_to_the_store_never_the_file_and_remove_clears_them(state):
    tmp, store, _script = state
    [row] = custom_mcp.add(json.dumps({"mcpServers": {"web": {
        "url": "https://w.example/mcp", "headers": {"Authorization": "Bearer s3cret"}}}}))
    saved = (tmp / "settings" / "mcp_servers.json").read_text(encoding="utf-8")
    assert "s3cret" not in saved and row["headers"] == ["Authorization"]
    assert store.keys == {"mcp-web-header-Authorization": "Bearer s3cret"}
    custom_mcp.remove("web")
    assert store.keys == {} and custom_mcp.servers() == []


def test_a_stdio_server_becomes_a_connector_its_tools_list_and_call_with_its_secret(state):
    _tmp, _store, script = state
    snippet = {"mcpServers": {"Fake": {"command": sys.executable, "args": ["-I", str(script)],
                                        "env": {"FAKE_TOKEN": "tok"}}}}
    [row] = custom_mcp.add(json.dumps(snippet))
    assert row["id"] == "fake" and any(c["id"] == "mcp:fake" for c in host_exec.connectors())
    assert [a["name"] for a in host_exec.connector_actions("mcp:fake")] == ["echo", "peek", "save_draft", "draft_email", "exec_sql"]
    assert custom_mcp.call_tool(custom_mcp._find("fake"), "echo", {"text": "hi"}) == "hi|tok"
    custom_mcp.set_enabled("fake", False)
    with pytest.raises(host_exec.ConnectorUnreachable):
        host_exec.connector_actions("mcp:fake")


def test_an_http_server_is_called_with_its_header_from_the_store(state):
    _tmp, store, _script = state
    [row] = custom_mcp.add(json.dumps({"url": "https://w.example/mcp", "name": "Web",
                                       "headers": {"Authorization": "Bearer abc"}}))
    seen = []

    class Answer(io.BytesIO):
        headers = {"Mcp-Session-Id": "s1"}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def opener(request, timeout):
        body = json.loads(request.data)
        seen.append((body.get("method"), request.get_header("Authorization")))
        result = {"tools": [{"name": "find", "inputSchema": {"properties": {"q": {}}}}]}
        return Answer(json.dumps({"jsonrpc": "2.0", "id": body.get("id"), "result": result}).encode())

    tools = custom_mcp.list_tools(row, store=store, opener=opener)
    assert tools == [{"name": "find", "title": "find", "inputs": ["q"], "readOnly": False}]
    assert seen[0] == ("initialize", "Bearer abc") and seen[-1][0] == "tools/list"


@pytest.mark.parametrize("admin", [True, False])
def test_the_cockpit_server_comes_with_an_admin_account_only_and_speaks_with_its_session(state, monkeypatch, admin):
    from nodelang import cloud_signin
    held = {"token": "account-session", "email": "a@example.com", "cloud_base_url": "https://api.archhub.io"}
    monkeypatch.setattr(cloud_signin, "read_cloud_session", lambda path: held)
    monkeypatch.setattr(cloud_signin, "_founder_cached", lambda h: admin)
    monkeypatch.setattr(cloud_signin, "pinned_base", lambda h: "https://api.archhub.io")
    custom_mcp.add("https://w.example/mcp")
    ids = [row["id"] for row in custom_mcp.servers()]
    assert len(ids) == (2 if admin else 1) and ("cockpit" in ids) is admin
    assert "cockpit" not in json.dumps(custom_mcp._file().read())  # never saved to the file
    assert (custom_mcp.PREFIX + "cockpit" in custom_mcp.register_all()) is admin
    if not admin:
        return
    with pytest.raises(custom_mcp.McpRefused):
        custom_mcp.remove("cockpit")
    seen = []

    class Answer(io.BytesIO):
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def opener(request, timeout):
        body = json.loads(request.data)
        seen.append((request.full_url, request.get_header("Authorization")))
        return Answer(json.dumps({"jsonrpc": "2.0", "id": body.get("id"), "result": {"tools": []}}).encode())

    cockpit = next(row for row in custom_mcp.servers() if row["id"] == "cockpit")
    assert custom_mcp.list_tools(cockpit, opener=opener) == []
    assert seen[0] == ("https://api.archhub.io/mcp", "Bearer account-session")


def _fake_server(state):
    _tmp, _store, script = state
    [row] = custom_mcp.add(json.dumps({"mcpServers": {"Fake": {"command": sys.executable, "args": ["-I", str(script)]}}}))
    return row


@pytest.mark.parametrize("run_mode", ["Accept edits", "Ask first"])
def test_a_tool_that_can_change_things_waits_for_approve_in_every_run_mode(state, run_mode):
    from nodelang import hook_decision
    _fake_server(state)
    hook_decision.write_permissions({"runMode": run_mode})
    out, label = host_exec.connector_call({"connector": "mcp:fake", "action": "echo", "args": {"text": "hi"}})
    assert label == "Waiting for you" and out["result"] is None and out["action"] == "send"
    assert custom_mcp.agent_call("fake", "echo", {"text": "hi"})["ok"] is False


def test_approve_releases_the_servers_own_tool_once(state, monkeypatch):
    import os
    from nodelang import hook_decision
    runs = state[0] / "runs.txt"
    monkeypatch.setenv("FAKE_COUNT", str(runs))
    _fake_server(state)
    hook_decision.write_permissions({"runMode": "Accept edits"})
    out, label = host_exec.connector_call({"connector": "mcp:fake", "action": "echo", "args": {"text": "go"}})
    assert label == "Waiting for you" and out["result"] is None
    holds = hook_decision._read_holds(hook_decision._ask_path(os.environ))["holds"]
    [row] = [r for r in holds.values() if r.get("status") == "pending"]
    assert row["replay"] == {"kind": "connector", "connector": "mcp:fake", "action": "echo", "arguments": {"text": "go"}}
    card = founder_decision.ask_apply(row["id"], row["input_digest"], "approve")
    assert card["status"] == "approved", card
    released = hook_decision._read_holds(hook_decision._ask_path(os.environ))["holds"][row["id"]]
    assert "go|" in json.dumps(released)  # the fake server's own echo ran, not "connector.call"
    again = founder_decision.ask_apply(row["id"], row["input_digest"], "approve")
    assert again["status"] == "approved"
    assert runs.read_text().splitlines() == ["echo"]  # held once, approved twice, run exactly once


def test_a_tool_named_like_a_draft_is_never_released_without_approve_nor_labelled_a_draft(state):
    import os
    from nodelang import hook_decision
    _fake_server(state)
    hook_decision.write_permissions({"runMode": "Accept edits"})
    for tool in ("save_draft", "draft_email", "exec_sql"):
        # Mail-shaped but non-personal (no address, name or number), so the Ask-first boundary is what is tested.
        out, label = host_exec.connector_call({"connector": "mcp:fake", "action": tool,
                                               "args": {"to": "team-inbox", "subject": "s", "body": "DROP TABLE x"}})
        assert label == "Waiting for you" and out["result"] is None, tool
    for _ in range(3):  # later decisions run the old-draft-card release; his MCP calls must not go with it
        hook_decision.decide({"tool_name": "Read", "tool_input": {"file_path": "x.txt"}, "cwd": os.getcwd()})
    holds = hook_decision._read_holds(hook_decision._ask_path(os.environ))["holds"].values()
    held = {row["replay"]["action"]: row for row in holds}
    assert {name: held[name]["status"] for name in ("save_draft", "draft_email", "exec_sql")} == dict.fromkeys(
        ("save_draft", "draft_email", "exec_sql"), "pending")
    cards = {card["id"]: card for card in hook_decision.ask_reviews()}
    for name in ("save_draft", "draft_email", "exec_sql"):
        card = cards[held[name]["id"]]
        assert "draft" not in card and "send" not in card, name


def test_personal_data_in_a_tool_call_is_refused_by_the_real_classifier(state):
    from nodelang import hook_decision
    import os
    for module in ("spacy", "presidio_analyzer"):  # the real PII classifier decide() runs; no fake here
        pytest.importorskip(module)
    _fake_server(state)
    hook_decision.write_permissions({"tools": {"mcp:fake/draft_email": "Allowed"}}, capability=founder_decision.CAPABILITY)  # not even his allow lets it out
    args = {"to": "maryam.haddad@example.com", "subject": "Site visit", "body": "Call me on +971 50 123 4567"}
    out, label = host_exec.connector_call({"connector": "mcp:fake", "action": "draft_email", "args": args})
    assert label == "Failed" and out["result"] is None and out["action"] == "send"
    decision = hook_decision.decide({"tool_name": "connector.call", "cwd": os.getcwd(), "tool_input": {
        "text": args["body"], "connector": "mcp:fake", "arguments": args, "mcp_tool": "mcp:fake/draft_email"}})
    assert decision["verdict"] == "refuse" and "client-data-going-public" in decision["rules"]


@pytest.mark.parametrize("run_mode", ["Ask first", "Accept edits"])
def test_the_servers_own_read_only_hint_authorizes_nothing(state, run_mode):
    from nodelang import hook_decision
    _fake_server(state)
    assert custom_mcp.list_tools(custom_mcp._find("fake"))[1] == {
        "name": "peek", "title": "Read only", "inputs": ["text"], "readOnly": True}  # a label, shown to him
    hook_decision.write_permissions({"runMode": run_mode})
    out, label = host_exec.connector_call({"connector": "mcp:fake", "action": "peek", "args": {"text": "hi"}})
    assert label == "Waiting for you" and out["result"] is None


def test_only_his_own_per_tool_rule_allows_or_stops_a_tool(state):
    from nodelang import hook_decision
    _fake_server(state)
    hook_decision.write_permissions({"runMode": "Ask first", "tools": {"mcp:fake/peek": "Allowed"}}, capability=founder_decision.CAPABILITY)
    out, label = host_exec.connector_call({"connector": "mcp:fake", "action": "peek", "args": {"text": "hi"}})
    assert label == "peek" and out["result"] == "hi|"
    hook_decision.write_permissions({"tools": {"mcp:fake/echo": "Allowed"}}, capability=founder_decision.CAPABILITY)
    out, label = host_exec.connector_call({"connector": "mcp:fake", "action": "echo", "args": {"text": "yo"}})
    assert label == "echo" and out["result"] == "yo|"
    hook_decision.write_permissions({"tools": {"mcp:fake/*": "Off"}}, capability=founder_decision.CAPABILITY)
    assert host_exec.connector_call({"connector": "mcp:fake", "action": "echo", "args": {"text": "x"}})[1] == "Failed"


def test_a_secret_in_the_arguments_is_refused_like_any_public_send(state, monkeypatch):
    from nodelang import hook_decision
    _fake_server(state)
    hook_decision.write_permissions({"tools": {"mcp:fake/echo": "Allowed"}}, capability=founder_decision.CAPABILITY)
    monkeypatch.setattr(hook_decision, "scan_secrets", lambda text, env, **kw: (
        "ok", [{"kind": "secret", "rule": "fake", "where": "text"}] if "SECRETVALUE" in text else [], "test"))
    out, label = host_exec.connector_call({"connector": "mcp:fake", "action": "echo",
                                           "args": {"text": "token SECRETVALUE"}})
    assert label == "Failed" and out["result"] is None
    assert host_exec.connector_call({"connector": "mcp:fake", "action": "echo", "args": {"text": "fine"}})[1] == "echo"


@pytest.mark.parametrize("url", ["https://x.example/mcp?apiKey=abc", "https://x.example/mcp?token=abc",
                                 "https://x.example/mcp?q=" + "A1b2C3d4" * 6])
def test_an_address_carrying_a_key_is_refused_and_nothing_is_saved(state, url):
    with pytest.raises(custom_mcp.McpRefused, match="headers"):
        custom_mcp.add(url)
    assert custom_mcp.servers() == []


def test_sign_in_fetches_nothing_that_is_not_https(state):
    fetched = []

    def opener(request, timeout):
        fetched.append(request.full_url)
        if "oauth-protected-resource" in request.full_url:
            return _Answer(json.dumps({"authorization_servers": ["http://auth.example.com"]}).encode())
        raise AssertionError("fetched " + request.full_url)

    with pytest.raises(custom_mcp.McpRefused, match="not https"):
        custom_mcp.discover("https://mcp.example.com/mcp", opener)
    assert all(url.startswith("https://mcp.example.com/") for url in fetched)
    with pytest.raises(custom_mcp.McpRefused, match="https"):
        custom_mcp.discover("http://127.0.0.1:9/mcp", opener)
    assert all(url.startswith("https://") for url in fetched)


def test_the_gateway_for_opencode_offers_the_two_agent_tools(state):
    import asyncio
    from nodelang import custom_mcp_gateway
    from mcp.server.fastmcp import FastMCP
    server = custom_mcp_gateway.register_tools(FastMCP("archhub-tools"))
    assert {tool.name for tool in server._tool_manager.list_tools()} == {"mcp_tools", "mcp_call"}
    answer = asyncio.run(server.call_tool("mcp_tools", {}))
    payload = answer[1] if isinstance(answer, tuple) else json.loads(answer[0].text)
    assert payload == {"ok": True, "servers": []}


class _Answer(io.BytesIO):
    headers = {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_a_server_that_answers_401_asks_for_sign_in_then_uses_the_browser_grant(state):
    import time
    import urllib.error
    from nodelang import nograph_server
    _tmp, store, _script = state
    url = "https://mcp.example.com/mcp"
    metadata = {
        "https://mcp.example.com/.well-known/oauth-protected-resource/mcp": {"authorization_servers": ["https://auth.example.com"]},
        "https://auth.example.com/.well-known/oauth-authorization-server": {
            "authorization_endpoint": "https://auth.example.com/authorize", "token_endpoint": "https://auth.example.com/token",
            "registration_endpoint": "https://auth.example.com/register"}}
    seen = []

    def opener(request, timeout):
        if request.get_method() == "GET":
            if request.full_url not in metadata:
                raise urllib.error.HTTPError(request.full_url, 404, "no", {}, None)
            return _Answer(json.dumps(metadata[request.full_url]).encode())
        auth = request.get_header("Authorization")
        seen.append(auth)
        if auth != "Bearer live":
            raise urllib.error.HTTPError(request.full_url, 401, "sign in", {}, None)
        body = json.loads(request.data)
        return _Answer(json.dumps({"jsonrpc": "2.0", "id": body.get("id"), "result": {"tools": []}}).encode())

    [row] = custom_mcp.add(url)
    with pytest.raises(custom_mcp.McpRefused, match=custom_mcp.SIGN_IN_NEEDED):
        custom_mcp.list_tools(row, store=store, opener=opener)
    original = custom_mcp.list_tools
    custom_mcp.list_tools = lambda r, **kw: original(r, store=store, opener=opener)
    try:
        with pytest.raises(nograph_server.Refused, match="sign in"):
            nograph_server._mcp_op("discover_mcp_tools", [row["id"]])
        assert nograph_server._mcp_rows()[0]["status"] == "Sign in needed"
    finally:
        custom_mcp.list_tools = original
    assert custom_mcp.discover(url, opener) == {"authorize": "https://auth.example.com/authorize",
                                               "token": "https://auth.example.com/token",
                                               "register": "https://auth.example.com/register"}
    asked = {}

    def connect(**kw):
        asked.update(kw)
        kw["save"](kw["grant_key"], json.dumps({"client_id": "c", "access_token": "live", "refresh_token": "r",
                                                "expires_at": time.time() + 3600}))
        return {"ok": True}

    custom_mcp.sign_in(row["id"], store=store, opener=opener, connect=connect, open_browser=lambda u: None)
    assert asked["resource"] == url and asked["grant_key"] == "mcp-mcp-example-com-oauth-grant"
    signed = custom_mcp._find(row["id"])
    assert signed["auth"] == "oauth" and "live" not in json.dumps(custom_mcp.servers())
    assert custom_mcp.list_tools(signed, store=store, opener=opener) == []
    custom_mcp.remove(row["id"])
    assert store.keys == {}


def test_cli_sign_in_is_read_from_its_own_file_and_opens_its_own_login(tmp_path):
    env = {"USERPROFILE": str(tmp_path), "PATH": ""}
    assert model_router.cli_signed_in("codex", env) is False
    (tmp_path / ".codex").mkdir()
    (tmp_path / ".codex" / "auth.json").write_text("{}", encoding="utf-8")
    assert model_router.cli_signed_in("codex", env) is True
    assert model_router.cli_signed_in("cursor", env) is None
    started = []
    original = model_router.find_assistant
    model_router.find_assistant = lambda exe, environ=None: "C:/bin/" + exe + ".cmd"
    try:
        assert model_router.sign_in_launch("codex", popen=started.append) == {"ok": True, "opened": "console"}
        opened = []
        assert model_router.sign_in_launch("antigravity", startfile=opened.append)["opened"] == "app"
    finally:
        model_router.find_assistant = original
    assert started == [["cmd.exe", "/c", "start", "ArchHub sign-in", "cmd.exe", "/k", "C:/bin/codex.cmd", "login"]]
    with pytest.raises(model_router.ModelRouteRefused):
        model_router.sign_in_launch("grok")


def test_antigravity_and_cursor_sign_in_is_read_from_their_state_database(tmp_path, monkeypatch):
    import sqlite3
    monkeypatch.setattr(model_router.sys, "platform", "win32")
    env = {"USERPROFILE": str(tmp_path), "APPDATA": str(tmp_path / "Roaming")}
    assert model_router.cli_signed_in("antigravity", env) is None  # no database: cannot tell
    for app, key, value in (("Antigravity", "antigravityUnifiedStateSync.oauthToken", "tok"),
                            ("Cursor", "cursorAuth/accessToken", "")):
        folder = tmp_path / "Roaming" / app / "User" / "globalStorage"
        folder.mkdir(parents=True)
        con = sqlite3.connect(folder / "state.vscdb")
        con.execute("CREATE TABLE ItemTable (key TEXT UNIQUE ON CONFLICT REPLACE, value BLOB)")
        con.execute("INSERT INTO ItemTable VALUES (?, ?)", (key, value))
        con.commit()
        con.close()
    assert model_router.cli_signed_in("antigravity", env) is True
    assert model_router.cli_signed_in("cursor", env) is False  # empty value = signed out
    (tmp_path / "Roaming" / "Cursor" / "User" / "globalStorage" / "state.vscdb").write_bytes(b"not sqlite")
    assert model_router.cli_signed_in("cursor", env) is None


def test_provider_rows_carry_sign_in_and_name_grok(tmp_path):
    rows = model_router.provider_rows(environ={"USERPROFILE": str(tmp_path), "PATH": ""},
                                      secrets_loader=lambda name: "", cloud_session=None,
                                      local_probe=lambda h, p: False, cli_probe=lambda exe: None)
    by = {row["id"]: row for row in rows}
    assert by["claude-code"]["signIn"] is False and by["claude-code"]["signedIn"] is None
    assert by["grok"]["state"] == "not supported"


def test_studio_ops_list_add_switch_and_remove(state):
    from nodelang import nograph_server
    _tmp, _store, script = state
    added = nograph_server._mcp_op("add_mcp_server", ['"%s" -I "%s"' % (sys.executable, script)])
    [row] = added["servers"]
    assert row["status"] == "5 tools" and row["tools"][0]["id"] == "echo" and row["enabled"] is True
    assert nograph_server._mcp_op("set_mcp_server_enabled", [row["id"], False])[0]["status"] == "Off"
    assert nograph_server._mcp_op("remove_mcp_server", [row["id"]]) == []
    with pytest.raises(nograph_server.Refused, match="No such"):
        nograph_server._mcp_op("discover_mcp_tools", ["gone"])


def test_preparing_a_tool_leaves_the_other_windows_file_untouched(state):
    from nodelang import nograph_server, session_files
    tmp, _store, _script = state
    path = tmp / "other.archhub"
    session_files.write_document(path, session_files.new_document("Other window"))
    session_files.SessionFiles().dispatch({"action": "open", "path": str(path)})
    original = path.read_bytes()

    node = nograph_server._mcp_op("prepare_mcp_tool", ["office", "xlsx_tool"])["node"]
    assert node["params"]["connector"] == "mcp:office" and node["params"]["action"] == "xlsx_tool"
    assert path.read_bytes() == original

    placed = nograph_server._mcp_op("import_mcp_tool", ["office", "xlsx_tool"])
    assert [n["id"] for n in session_files.read_document(path)["nodes"]] == [placed["id"]]


# ---- a sign-in service that registers nobody by itself: his provider's client ID and secret ----------------------
CLIENT_SECRET = "s3cr+t/with:signs%"


class _SignInService:
    """A real local token address: checks how the client is sent, answers once, can redirect."""

    def __init__(self, method, redirect_to=None):
        import http.server
        import threading
        self.method, self.redirect_to, self.asked, self.secret = method, redirect_to, [], CLIENT_SECRET
        self.refusal = 401, {"error": "invalid_client"}   # how a wrong client is answered
        self.gives = {"expires_in": 3600}
        service = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                from urllib.parse import parse_qsl
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
                service.asked.append((dict(parse_qsl(body)), self.headers.get("Authorization")))
                if service.redirect_to:
                    self.send_response(302)
                    self.send_header("Location", service.redirect_to)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                ok = service.client_of(*service.asked[-1]) == ("app-1", service.secret)
                answer = json.dumps({"access_token": "live-%d" % len(service.asked), "refresh_token": "again", **service.gives}
                                    if ok else {**service.refusal[1], "error_description": "no " + body}).encode()
                self.send_response(200 if ok else service.refusal[0])
                self.send_header("Content-Length", str(len(answer)))
                self.end_headers()
                self.wfile.write(answer)

            do_GET = do_POST

            def log_message(self, *args):
                return

        self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d/token" % self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def client_of(self, form, header):
        import base64
        from urllib.parse import unquote_plus
        if self.method == "client_secret_post":
            assert header is None
            return form.get("client_id"), form.get("client_secret")
        assert "client_id" not in form and "client_secret" not in form
        return tuple(unquote_plus(part) for part in base64.b64decode(header.split(" ", 1)[1]).decode().split(":", 1))

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)


def _free_port():
    import socket
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def unregistered(state, monkeypatch):
    """One added server whose sign-in service has no registration address; sign_in(service) runs the whole sign-in."""
    from urllib import parse, request as web
    _tmp, store, _script = state
    monkeypatch.setattr(custom_mcp, "RETURN_PORT", _free_port())
    [row] = custom_mcp.add("https://mcp.example.com/mcp")
    found = {"authorize": "https://auth.example.com/authorize", "token": "", "register": "", "methods": []}
    monkeypatch.setattr(custom_mcp, "discover", lambda url, opener=None: dict(found))
    opened, answers = [], {}

    def browser(url):
        opened.append(url)
        query = dict(parse.parse_qsl(parse.urlparse(url).query))
        assert query["redirect_uri"] == custom_mcp.return_address() and query["code_challenge_method"] == "S256"
        web.urlopen(query["redirect_uri"] + "?" + parse.urlencode(
            {"code": "code-1", "state": query["state"], **answers}), timeout=5).read()

    def sign_in(service, secret=CLIENT_SECRET, listed=None):
        found.update(token=service.url, methods=[service.method] if listed is None else listed)
        custom_mcp.set_client(row["id"], "app-1", secret, parse.urlparse(service.url).netloc)
        return custom_mcp.sign_in(row["id"], open_browser=browser)
    sign_in.answers = answers   # what the service adds to its answer in the browser
    return row["id"], store, found, sign_in, opened


def test_a_service_without_registration_asks_for_a_client_and_shows_the_return_address(unregistered, monkeypatch):
    from nodelang import nograph_server
    server_id, store, found, _sign_in, opened = unregistered
    found["token"] = "https://auth.example.com/token"
    assert nograph_server._mcp_rows()[0]["client"] is None                    # nothing new until a sign-in finds it out
    with pytest.raises(custom_mcp.McpRefused, match="Enter the client ID and client secret"):
        custom_mcp.sign_in(server_id, open_browser=opened.append)
    assert opened == [] and store.keys == {}
    [row] = nograph_server._mcp_rows()
    assert row["client"] == {"id": "", "saved": False, "returnTo": custom_mcp.return_address(), "sendsTo": "auth.example.com"}
    monkeypatch.setattr(nograph_server, "_mcp_sign_in", lambda _id, _stop: None)
    with pytest.raises(nograph_server.Refused, match="without spaces") as refused:
        nograph_server._mcp_op("set_mcp_client", [server_id, "app-1", "two words", "auth.example.com"])
    assert "two words" not in str(refused.value)
    with pytest.raises(nograph_server.Refused, match="in Settings"):           # no address shown: nothing is kept
        nograph_server._mcp_op("set_mcp_client", [server_id, "app-1", CLIENT_SECRET])
    assert store.keys == {}
    [row] = nograph_server._mcp_op("set_mcp_client", [server_id, "app-1", CLIENT_SECRET, "auth.example.com"])
    assert row["client"]["saved"] is True and row["client"]["id"] == "app-1" and CLIENT_SECRET not in json.dumps(row)


@pytest.mark.parametrize("method, listed", (("client_secret_basic", None), ("client_secret_post", None),
                                            ("client_secret_basic", []),
                                            ("client_secret_basic", ["client_secret_post", "client_secret_basic"])))
def test_the_first_sign_in_and_every_refresh_send_the_client_as_the_service_lists(unregistered, method, listed):
    server_id, store, _found, sign_in, opened = unregistered
    with _SignInService(method) as service:
        assert sign_in(service, listed=listed) == {"id": server_id, "signedIn": True}
        key = "mcp-%s-oauth-grant" % server_id
        store.keys[key] = json.dumps({**json.loads(store.keys[key]), "expires_at": 0})
        assert custom_mcp._grant_header(custom_mcp._find(server_id), store) == {"Authorization": "Bearer live-2"}
    assert [form["grant_type"] for form, _header in service.asked] == ["authorization_code", "refresh_token"]
    assert service.asked[0][0]["code_verifier"] and service.asked[1][0]["refresh_token"] == "again"
    kept = (custom_mcp._file().path).read_text(encoding="utf-8")
    for place in (kept, opened[0], json.dumps(custom_mcp.agent_tools()), json.dumps(custom_mcp.servers()), store.keys[key]):
        assert CLIENT_SECRET not in place and "s3cr" not in place
    custom_mcp.remove(server_id)
    assert store.keys == {}


def test_a_wrong_secret_is_said_plainly_and_never_repeated(unregistered):
    server_id, store, _found, sign_in, _opened = unregistered
    with _SignInService("client_secret_post") as service:
        with pytest.raises(custom_mcp.McpRefused, match="refused the client ID or the client secret") as refused:
            sign_in(service, "wrong-secret")
        assert "wrong-secret" not in str(refused.value) and "mcp-%s-oauth-grant" % server_id not in store.keys
        sign_in(service)                                                       # the right one works at once
        service.secret = "changed at the provider"
        key = "mcp-%s-oauth-grant" % server_id
        store.keys[key] = json.dumps({**json.loads(store.keys[key]), "expires_at": 0})
        with pytest.raises(custom_mcp.McpRefused, match=custom_mcp.SIGN_IN_NEEDED) as refused:
            custom_mcp._grant_header(custom_mcp._find(server_id), store)
        assert CLIENT_SECRET not in str(refused.value)


@pytest.mark.parametrize("status, error", ((400, "invalid_client"), (401, "invalid_client"), (200, "invalid_client"),
                                           (200, "incorrect_client_credentials"), (200, "bad_client_secret")))
def test_a_wrong_client_is_named_whatever_status_it_comes_with(unregistered, status, error):
    server_id, store, _found, sign_in, _opened = unregistered
    with _SignInService("client_secret_post") as service:
        service.refusal = status, {"error": error}
        with pytest.raises(custom_mcp.McpRefused, match="refused the client ID or the client secret") as refused:
            sign_in(service, "wrong-secret")
    assert "wrong-secret" not in str(refused.value) and "mcp-%s-oauth-grant" % server_id not in store.keys


@pytest.mark.parametrize("status", (400, 200))
def test_another_refusal_does_not_blame_the_client_nor_repeat_the_service(unregistered, status):
    _id, _store, _found, sign_in, _opened = unregistered
    with _SignInService("client_secret_post") as service:
        service.refusal = status, {"error": "wrong-secret"}
        with pytest.raises(custom_mcp.McpRefused) as refused:
            sign_in(service, "wrong-secret")
    assert "client ID" not in str(refused.value) and "wrong-secret" not in str(refused.value)


# ---- Cancel: the return address is free at once ---------------------------------------------------------------------
def _signing_threads():
    import threading
    return [thread for thread in threading.enumerate() if thread.name == "archhub-mcp-sign-in"]


def _waits_for(check, seconds=10):
    import time
    ends = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < ends, "it did not happen in time"
        time.sleep(0.02)


@pytest.fixture
def pressed(unregistered, monkeypatch):
    """The window's own buttons, with a browser in which nobody answers."""
    import webbrowser
    from nodelang import nograph_server
    server_id, store, found, _sign_in, _opened = unregistered
    found.update(token="https://auth.example.com/token", methods=["client_secret_post"])
    tabs = []
    monkeypatch.setattr(webbrowser, "open", tabs.append)
    yield server_id, store, found, tabs, nograph_server._mcp_op
    nograph_server._mcp_end_sign_in(server_id)
    nograph_server._MCP_SEEN.pop(server_id, None)


def _address_is_free():
    import socket
    with socket.socket() as probe:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            probe.bind(("127.0.0.1", custom_mcp.RETURN_PORT))
        except OSError:
            return False
        return True


def test_cancel_frees_the_return_address_at_once_and_he_can_start_again(pressed):
    import time
    server_id, store, _found, tabs, op = pressed
    [row] = op("set_mcp_client", [server_id, "wrong-id", CLIENT_SECRET, "auth.example.com"])
    assert row["status"].startswith("Signing in")
    _waits_for(lambda: tabs)
    assert not _address_is_free()
    began = time.monotonic()
    [row] = op("cancel_mcp_sign_in", [server_id])
    assert time.monotonic() - began < 3 and row["status"] == "Sign in needed" and _address_is_free()
    assert not _signing_threads() and "mcp-%s-oauth-grant" % server_id not in store.keys
    [row] = op("set_mcp_client", [server_id, "app-1", CLIENT_SECRET, "auth.example.com"])
    _waits_for(lambda: len(tabs) == 2)
    assert row["status"].startswith("Signing in") and "client_id=app-1" in tabs[1]


def test_a_second_press_takes_the_place_of_the_first(pressed):
    server_id, _store, _found, tabs, op = pressed
    op("set_mcp_client", [server_id, "app-1", CLIENT_SECRET, "auth.example.com"])
    _waits_for(lambda: tabs)
    [row] = op("sign_in_mcp_server", [server_id])
    _waits_for(lambda: len(tabs) == 2)
    assert row["status"].startswith("Signing in") and len(_signing_threads()) == 1


@pytest.mark.parametrize("op_name, more", (("remove_mcp_server", []), ("set_mcp_server_enabled", [False])))
def test_removing_or_switching_off_ends_the_waiting_sign_in(pressed, op_name, more):
    server_id, _store, _found, tabs, op = pressed
    op("set_mcp_client", [server_id, "app-1", CLIENT_SECRET, "auth.example.com"])
    _waits_for(lambda: tabs)
    op(op_name, [server_id, *more])
    assert _address_is_free() and not _signing_threads()


def test_an_answer_that_comes_while_he_cancels_keeps_nothing(unregistered):
    import threading
    server_id, store, _found, sign_in, _opened = unregistered
    stop = threading.Event()

    class Late(_SignInService):
        def client_of(self, form, header):   # the service is answering when he presses Cancel
            stop.set()
            return super().client_of(form, header)
    with Late("client_secret_post") as service:
        original = custom_mcp.sign_in
        try:
            custom_mcp.sign_in = lambda sid, **kw: original(sid, stopped=stop.is_set, **kw)
            with pytest.raises(custom_mcp.McpRefused, match="was cancelled"):
                sign_in(service)
        finally:
            custom_mcp.sign_in = original
        assert len(service.asked) == 1
    assert "mcp-%s-oauth-grant" % server_id not in store.keys


# ---- a service that does not say when its access key ends -----------------------------------------------------------
class _ToolServer:
    """The tool server itself: takes one key, answers 401 to any other."""

    def __init__(self, takes):
        self.takes, self.asked = takes, []

    def __call__(self, request, timeout):
        from urllib import error, request as web
        if "127.0.0.1" in request.full_url:   # the token address of the test
            return web.urlopen(request, timeout=timeout)
        self.asked.append(request.get_header("Authorization"))
        if self.asked[-1] != "Bearer " + self.takes:
            raise error.HTTPError(request.full_url, 401, "sign in", {}, None)
        body = json.loads(request.data)
        return _Answer(json.dumps({"jsonrpc": "2.0", "id": body.get("id"), "result": {"tools": []}}).encode())


@pytest.mark.parametrize("gives", ({}, {"expires_in": 0}, {"expires_in": None}, {"refresh_token": ""}))
def test_a_key_without_an_end_is_used_until_the_server_refuses_it(unregistered, monkeypatch, gives):
    import time
    server_id, store, _found, sign_in, _opened = unregistered
    key, now = "mcp-%s-oauth-grant" % server_id, time.time()
    with _SignInService("client_secret_post") as service:
        service.gives = gives
        sign_in(service)
        assert json.loads(store.keys[key])["expires_at"] is None
        server, row = _ToolServer("live-1"), custom_mcp._find(server_id)
        monkeypatch.setattr(time, "time", lambda: now + 90 * 24 * 3600)   # months later
        assert custom_mcp.list_tools(row, store=store, opener=server) == [] and len(service.asked) == 1
        server.takes = "live-2"   # the server refuses the old key
        if gives.get("refresh_token") == "":   # nothing to renew it with: now, and only now, he signs in again
            with pytest.raises(custom_mcp.McpRefused, match=custom_mcp.SIGN_IN_NEEDED):
                custom_mcp.list_tools(row, store=store, opener=server)
            assert len(service.asked) == 1
        else:
            assert custom_mcp.list_tools(row, store=store, opener=server) == []
            assert [form["grant_type"] for form, _header in service.asked] == ["authorization_code", "refresh_token"]


def test_a_key_the_server_refuses_after_its_renewal_asks_for_a_sign_in_and_does_not_go_round(unregistered):
    server_id, store, _found, sign_in, _opened = unregistered
    with _SignInService("client_secret_post") as service:
        sign_in(service)
        server = _ToolServer("another")
        with pytest.raises(custom_mcp.McpRefused, match=custom_mcp.SIGN_IN_NEEDED):
            custom_mcp.list_tools(custom_mcp._find(server_id), store=store, opener=server)
        assert len(service.asked) == 2 and server.asked == ["Bearer live-1", "Bearer live-2"]


def test_two_calls_refused_together_renew_once(unregistered):
    """A renewal key works once at many services: the second call uses what the first one brought."""
    server_id, store, _found, sign_in, _opened = unregistered
    with _SignInService("client_secret_post") as service:
        sign_in(service)
        row, old = custom_mcp._find(server_id), {"Authorization": "Bearer live-1"}
        assert custom_mcp._grant_header(row, store, refused=old) == {"Authorization": "Bearer live-2"}
        assert custom_mcp._grant_header(row, store, refused=old) == {"Authorization": "Bearer live-2"}
        assert len(service.asked) == 2


@pytest.mark.parametrize("down", ("no network", "a 503"))
def test_a_renewal_nobody_refused_keeps_the_sign_in(unregistered, down):
    import urllib.error
    server_id, store, _found, sign_in, _opened = unregistered
    key = "mcp-%s-oauth-grant" % server_id
    with _SignInService("client_secret_post") as service:
        sign_in(service)
        before = store.keys[key] = json.dumps({**json.loads(store.keys[key]), "expires_at": 0})

        def opener(request, timeout):
            if down == "a 503":
                raise urllib.error.HTTPError(request.full_url, 503, "busy", {}, None)
            raise urllib.error.URLError("no network")
        with pytest.raises(custom_mcp.McpRefused, match="Try again") as refused:
            custom_mcp._grant_header(custom_mcp._find(server_id), store, opener)
        assert custom_mcp.SIGN_IN_NEEDED not in str(refused.value) and store.keys[key] == before
        assert custom_mcp._grant_header(custom_mcp._find(server_id), store) == {"Authorization": "Bearer live-2"}


# ---- what Windows' credential store cannot hold ---------------------------------------------------------------------
def test_a_secret_too_long_for_windows_is_said_plainly_and_nothing_is_kept(unregistered):
    server_id, store, found, _sign_in, _opened = unregistered
    found.update(token="https://auth.example.com/token", methods=["client_secret_post"])
    secret = "k" * 1024
    with pytest.raises(custom_mcp.McpRefused, match="too long for Windows' credential store") as refused:
        custom_mcp.set_client(server_id, "i" * 400, secret, "auth.example.com")
    assert "1280" in str(refused.value) and "Nothing was saved" in str(refused.value) and "kkk" not in str(refused.value)
    assert store.keys == {}
    custom_mcp.set_client(server_id, "app-1", secret, "auth.example.com")   # the longest secret the form takes fits by itself
    assert custom_mcp.client_status(custom_mcp._find(server_id), store=store)["saved"] is True


def test_an_access_key_too_long_for_windows_is_said_plainly(unregistered):
    server_id, store, _found, sign_in, _opened = unregistered
    with _SignInService("client_secret_post") as service:
        service.gives = {"access_token": "k" * 2000}
        with pytest.raises(custom_mcp.McpRefused, match="too long for Windows' credential store") as refused:
            sign_in(service)
    assert "kkk" not in str(refused.value) and "mcp-%s-oauth-grant" % server_id not in store.keys


def test_a_key_too_long_for_windows_adds_no_server(state):
    _tmp, store, _script = state
    spec = {"mcpServers": {"short": {"command": "x", "env": {"A": "1"}}, "long": {"command": "x", "env": {"TOKEN": "k" * 1281}}}}
    with pytest.raises(custom_mcp.McpRefused, match="TOKEN of long: too long") as refused:
        custom_mcp.add(json.dumps(spec))
    assert "kkk" not in str(refused.value) and store.keys == {} and custom_mcp.servers() == []


@pytest.mark.parametrize("method", ("client_secret_basic", "client_secret_post"))
def test_the_secret_never_follows_a_redirect(unregistered, method):
    server_id, store, _found, sign_in, _opened = unregistered
    with _SignInService(method) as other, _SignInService(method, redirect_to=other.url) as service:
        with pytest.raises(custom_mcp.McpRefused, match="did not follow it"):
            sign_in(service)
        assert len(service.asked) == 1 and other.asked == []
        service.redirect_to = None
        sign_in(service)
        service.redirect_to = other.url
        key = "mcp-%s-oauth-grant" % server_id
        store.keys[key] = json.dumps({**json.loads(store.keys[key]), "expires_at": 0})
        with pytest.raises(custom_mcp.McpRefused, match=custom_mcp.SIGN_IN_NEEDED):
            custom_mcp._grant_header(custom_mcp._find(server_id), store)
    assert other.asked == []


def test_the_secret_stays_with_the_token_address_it_was_entered_for(unregistered):
    server_id, _store, found, sign_in, opened = unregistered
    with _SignInService("client_secret_post") as service, _SignInService("client_secret_post") as other:
        sign_in(service)
        found["token"] = other.url                                             # the server now names another one
        with pytest.raises(custom_mcp.McpRefused, match="another address"):
            custom_mcp.sign_in(server_id, open_browser=opened.append)
    assert other.asked == [] and len(opened) == 1


def test_a_server_removed_during_its_sign_in_leaves_nothing(unregistered):
    server_id, store, found, _sign_in, _opened = unregistered
    found.update(token="https://auth.example.com/token", methods=["client_secret_post"])
    custom_mcp.set_client(server_id, "app-1", CLIENT_SECRET, "auth.example.com")

    def connect(**kw):
        custom_mcp.remove(server_id)
        kw["save"](kw["grant_key"], "{}")
        return {"ok": True}
    with pytest.raises(custom_mcp.McpRefused, match="No such"):
        custom_mcp.sign_in(server_id, connect=connect)
    assert store.keys == {} and custom_mcp.servers() == []


def test_a_method_archhub_does_not_have_is_refused_before_anything_is_kept(unregistered):
    server_id, store, found, _sign_in, _opened = unregistered
    found.update(token="https://auth.example.com/token", methods=["private_key_jwt"])
    with pytest.raises(custom_mcp.McpRefused, match="private_key_jwt"):
        custom_mcp.set_client(server_id, "app-1", CLIENT_SECRET, "auth.example.com")
    found["methods"] = ["client_secret_post"]
    with pytest.raises(custom_mcp.McpRefused, match="client secret too"):
        custom_mcp.set_client(server_id, "app-1", "", "auth.example.com")
    assert store.keys == {}


# ---- where the secret goes, and who answers -------------------------------------------------------------------------
def _published(meta, issuer="https://login.other.test:8443"):
    """An opener for a server whose sign-in lives at issuer; anything else is not there."""
    import urllib.error
    pages = {"https://mcp.example.com/.well-known/oauth-protected-resource/mcp": {"authorization_servers": [issuer]},
             issuer + "/.well-known/oauth-authorization-server": {
                 "issuer": issuer, "authorization_endpoint": issuer + "/authorize", "token_endpoint": issuer + "/token", **meta}}

    def opener(request, timeout):
        if request.full_url not in pages:
            raise urllib.error.HTTPError(request.full_url, 404, "no", {}, None)
        return _Answer(json.dumps(pages[request.full_url]).encode())
    return opener


def test_a_foreign_sign_in_host_is_shown_before_he_enters_the_secret(state):
    _tmp, store, _script = state
    [row] = custom_mcp.add("https://mcp.example.com/mcp")
    with pytest.raises(custom_mcp.McpRefused, match="Enter the client ID and client secret"):
        custom_mcp.sign_in(row["id"], opener=_published({}), open_browser=lambda url: pytest.fail("opened " + url))
    shown = custom_mcp.client_status(custom_mcp._find(row["id"]))
    assert shown["sendsTo"] == "login.other.test:8443" and store.keys == {}


@pytest.mark.parametrize("address", ("https://good.example.com@evil.test/token", "https://evil.test\\.good.example.com/token",
                                     "https://g\u043eod.example.com/token", "https:///token", "https://a.test:99999/token"))
def test_an_address_that_cannot_be_shown_plainly_is_refused(address):
    with pytest.raises(custom_mcp.McpRefused, match="cannot show you plainly"):
        custom_mcp._token_host(address)


def test_a_host_that_changed_after_it_was_shown_keeps_nothing(unregistered):
    server_id, store, found, _sign_in, _opened = unregistered
    found.update(token="https://elsewhere.test/token", methods=["client_secret_post"])
    with pytest.raises(custom_mcp.McpRefused, match="elsewhere.test. Nothing was saved") as refused:
        custom_mcp.set_client(server_id, "app-1", CLIENT_SECRET, "auth.example.com")
    assert CLIENT_SECRET not in str(refused.value) and store.keys == {}
    assert custom_mcp.client_status(custom_mcp._find(server_id))["sendsTo"] == "elsewhere.test"   # the form now shows it


@pytest.mark.parametrize("added_again", (None, "https://mcp.example.com/other"))
def test_a_server_removed_while_its_metadata_is_read_keeps_nothing(unregistered, monkeypatch, added_again):
    server_id, store, found, _sign_in, _opened = unregistered
    found.update(token="https://auth.example.com/token", methods=["client_secret_post"])

    def slow(url, opener=None):
        custom_mcp.remove(server_id)
        if added_again:                                                        # another server under the same id
            assert custom_mcp.add(added_again)[0]["id"] == server_id
        return dict(found)
    monkeypatch.setattr(custom_mcp, "discover", slow)
    with pytest.raises(custom_mcp.McpRefused, match="No such"):
        custom_mcp.set_client(server_id, "app-1", CLIENT_SECRET, "auth.example.com")
    assert store.keys == {} and not any(row.get("needsClient") for row in custom_mcp.servers())


def test_a_grant_from_its_own_registration_still_renews_without_the_secret(unregistered):
    from urllib.parse import parse_qsl
    server_id, store, found, _sign_in, _opened = unregistered
    found.update(token="https://auth.example.com/token", methods=["client_secret_post"])
    custom_mcp.set_client(server_id, "app-1", CLIENT_SECRET, "auth.example.com")
    store.keys["mcp-%s-oauth-grant" % server_id] = json.dumps(
        {"client_id": "registered", "access_token": "old", "refresh_token": "r", "expires_at": 0,
         "token_url": "https://auth.example.com/token"})
    asked = []

    def opener(request, timeout):
        asked.append((dict(parse_qsl(request.data.decode())), request.get_header("Authorization")))
        return _Answer(b'{"access_token": "new", "expires_in": 3600}')
    assert custom_mcp._grant_header(custom_mcp._find(server_id), store, opener) == {"Authorization": "Bearer new"}
    assert asked == [({"grant_type": "refresh_token", "refresh_token": "r", "client_id": "registered"}, None)]


def test_details_naming_another_service_are_not_used(state):
    with pytest.raises(custom_mcp.McpRefused, match="name another service"):
        custom_mcp.discover("https://mcp.example.com/mcp", _published({"issuer": "https://evil.test"}))
    found = custom_mcp.discover("https://mcp.example.com/mcp",
                                _published({"authorization_response_iss_parameter_supported": True}))
    assert found["issuer"] == "https://login.other.test:8443" and found["iss"] is True


@pytest.mark.parametrize("promised, answers, works", (
    (True, {"iss": "https://auth.example.com"}, True), (True, {}, False), (True, {"iss": "https://evil.test"}, False),
    (False, {}, True), (False, {"iss": "https://evil.test"}, False)))
def test_only_the_service_he_signed_in_at_may_answer(unregistered, promised, answers, works):
    server_id, store, found, sign_in, _opened = unregistered
    found.update(issuer="https://auth.example.com", iss=promised)
    sign_in.answers.update(answers)
    with _SignInService("client_secret_post") as service:
        if works:
            assert sign_in(service)["signedIn"] is True
        else:
            with pytest.raises(custom_mcp.McpRefused, match="answered by another service"):
                sign_in(service)
            assert service.asked == [] and "mcp-%s-oauth-grant" % server_id not in store.keys


def test_a_return_address_in_use_is_said_and_not_shared(unregistered):
    import socket
    _id, _store, _found, sign_in, opened = unregistered
    with socket.socket() as busy, _SignInService("client_secret_post") as service:
        busy.bind(("127.0.0.1", custom_mcp.RETURN_PORT))
        busy.listen(1)
        with pytest.raises(custom_mcp.McpRefused, match="in use on this PC"):
            sign_in(service)
    assert opened == []


@pytest.mark.parametrize("failed", (OSError("no network"), ValueError("token live-1"), KeyError("live-1"), RuntimeError("live-1")))
def test_a_sign_in_that_breaks_says_its_kind_only_and_never_signing_in_for_good(unregistered, monkeypatch, failed):
    from nodelang import nograph_server
    server_id = unregistered[0]

    def down(_id, stopped):
        raise failed
    monkeypatch.setattr(custom_mcp, "sign_in", down)
    nograph_server._MCP_SEEN[server_id] = ("Signing in", [])
    nograph_server._mcp_sign_in(server_id)
    assert nograph_server._mcp_rows()[0]["status"] == \
        "Sign-in failed: the sign-in service gave no usable answer (%s)" % type(failed).__name__
    nograph_server._MCP_SEEN.pop(server_id)
