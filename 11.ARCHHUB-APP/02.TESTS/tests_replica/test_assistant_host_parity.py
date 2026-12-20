"""Installer registration must expose the same native owner in disposable homes."""
import json
import pytest
import yaml

from nodelang import assistant_registration as registration
from nodelang.native_workshop_profile import SERVER_NAME


def test_reviewfix11_item6_copilot_tools_match_exposed_server(tmp_path, monkeypatch):
    import asyncio
    from nodelang.native_agent_mcp import build_server
    root, home, state, env = rig(tmp_path)
    monkeypatch.setattr(registration, 'install_roots', lambda environment=None: (root, state))
    entry = registration.mcp_server_spec('copilot', environment=env)['add'][SERVER_NAME]
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    names = sorted(tool.name for tool in asyncio.run(server.list_tools()))
    assert entry['tools'] == names and '*' not in entry['tools']
    monkeypatch.setattr(registration, '_HOOK_FOLDERS', {})
    (home / '.copilot').mkdir(parents=True)
    registration.connect_hooks_on_setup(consent=True, environment=env)
    saved = json.loads((home / '.copilot/mcp-config.json').read_text())
    assert saved['mcpServers'][SERVER_NAME]['tools'] == names


def rig(tmp_path):
    root, home, state = (tmp_path / name for name in ('install', 'home', 'state'))
    for relative in ('.venv/Scripts/python.exe', 'nodelang/native_agent_mcp.py',
                     'nodelang/workshop/opencode-plugin.mjs', 'BUILD_METADATA.json'):
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('{}', encoding='utf-8')
    env = {'USERPROFILE': str(home), 'HOME': str(home), 'PATH': '',
           'XDG_CONFIG_HOME': str(home / '.config')}
    return root, home, state, env


@pytest.mark.parametrize('client,relative,table', [
    ('opencode', '.config/opencode/opencode.json', 'mcp'),
    ('gemini-cli', '.gemini/settings.json', 'mcpServers'),
    ('cursor', '.cursor/mcp.json', 'mcpServers'),
    ('copilot', '.copilot/mcp-config.json', 'mcpServers'),
    ('goose', '.config/goose/config.yaml', 'extensions'),
    ('antigravity-ide', '.gemini/antigravity/mcp_config.json', 'mcpServers'),
])
def test_registration_writes_native_owner_and_preserves_other_servers(tmp_path, monkeypatch, client, relative, table):
    root, home, state, env = rig(tmp_path)
    monkeypatch.setattr(registration, 'install_roots', lambda environment=None: (root, state))
    path = home / relative
    path.parent.mkdir(parents=True)
    foreign = {'type': 'remote', 'url': 'https://example.test/mcp'}
    data = {'keep': 'setting', table: {'other': foreign}}
    path.write_text(yaml.safe_dump(data) if client == 'goose' else json.dumps(data), encoding='utf-8')
    result = registration.register(client, consent=True, environment=env)
    assert result['state'] == 'registered', result
    saved = yaml.safe_load(path.read_text(encoding='utf-8'))
    assert saved['keep'] == 'setting'
    assert saved[table]['other'] == foreign
    spec = registration.mcp_server_spec(client, environment=env)
    entry = saved[table][spec['server_name']]
    assert entry == spec['add'][spec['server_name']]
    assert 'SESSION_ID' not in json.dumps(entry)
    before = path.read_bytes()
    assert registration.register(client, consent=True, environment=env)['state'] == 'registered'
    assert path.read_bytes() == before


@pytest.mark.parametrize('client,relative,table', [
    ('opencode', '.config/opencode/opencode.json', 'mcp'),
    ('gemini-cli', '.gemini/settings.json', 'mcpServers'),
    ('cursor', '.cursor/mcp.json', 'mcpServers'),
    ('copilot', '.copilot/mcp-config.json', 'mcpServers'),
    ('goose', '.config/goose/config.yaml', 'extensions'),
    ('antigravity-ide', '.gemini/antigravity/mcp_config.json', 'mcpServers'),
])
def test_foreign_same_name_is_preserved(tmp_path, monkeypatch, client, relative, table):
    root, home, state, env = rig(tmp_path)
    monkeypatch.setattr(registration, 'install_roots', lambda environment=None: (root, state))
    path = home / relative
    path.parent.mkdir(parents=True)
    name = 'archhub-agent' if client == 'opencode' else SERVER_NAME
    path.write_text(json.dumps({table: {name: {'command': 'foreign'}}}), encoding='utf-8')
    before = path.read_bytes()
    assert registration.register(client, consent=True, environment=env)['state'] == 'conflict'
    assert path.read_bytes() == before


def test_plugin_upgrade_repairs_missing_persistent_entry(tmp_path):
    root, home, state, env = rig(tmp_path)
    target = home / '.config/opencode/plugins/workshop.js'
    target.parent.mkdir(parents=True)
    target.write_text(registration.render_opencode_plugin(root, state), encoding='utf-8')
    assert registration.register_opencode(root, state, consent=True, environment=env)['state'] == 'registered'
    assert 'archhub-agent' in json.loads((target.parent.parent / 'opencode.json').read_text())['mcp']


def test_setup_connects_all_installed_native_clients(tmp_path, monkeypatch):
    root, home, state, env = rig(tmp_path)
    monkeypatch.setattr(registration, 'install_roots', lambda environment=None: (root, state))
    # Hook installation is covered separately; exercise Setup's real MCP registration path.
    monkeypatch.setattr(registration, '_HOOK_FOLDERS', {})
    clients = [('opencode', '.config/opencode/opencode.json', 'mcp'),
               ('gemini-cli', '.gemini/settings.json', 'mcpServers'),
               ('cursor', '.cursor/mcp.json', 'mcpServers'),
               ('copilot', '.copilot/mcp-config.json', 'mcpServers'),
               ('goose', '.config/goose/config.yaml', 'extensions'),
               ('antigravity-ide', '.gemini/antigravity/mcp_config.json', 'mcpServers')]
    for _client, relative, _table in clients:
        (home / relative).parent.mkdir(parents=True, exist_ok=True)
    results = registration.connect_hooks_on_setup(consent=True, environment=env)
    assert {row['client']: row['state'] for row in results} == {client: 'registered' for client, _, _ in clients}
    for client, relative, table in clients:
        data = yaml.safe_load((home / relative).read_text())
        spec = registration.mcp_server_spec(client, environment=env)
        assert data[table][spec['server_name']] == spec['add'][spec['server_name']]
