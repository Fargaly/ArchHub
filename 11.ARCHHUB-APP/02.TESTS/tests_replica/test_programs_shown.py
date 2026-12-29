"""The two lists behind Settings' Dependencies page, and where a missing chat agent is fetched."""
import json


def _owner(tmp_path):
    from nodelang.managed_dependencies import ManagedDependencies

    def run(args):
        return str(tmp_path / 'npm' / 'node_modules') + '\n' if args[0] == 'root' else json.dumps('2.0.0')
    return ManagedDependencies(run=run, find=lambda exe: None)


def test_the_npm_programs_and_the_others_are_two_lists_and_the_page_gets_both(tmp_path):
    from nodelang.managed_dependencies import PACKAGES, PROGRAMS
    from nodelang.settings_owner import SettingsOwner
    owner = _owner(tmp_path)
    packages, tools = [r['id'] for r in owner.check()], [r['id'] for r in owner.tools()]
    assert packages == list(PACKAGES)
    assert {'git', 'node', 'uv', 'gh', 'pwsh', 'whisper'} <= set(tools) and not set(tools) & set(PACKAGES)
    page = [r['id'] for r in SettingsOwner(None, dependencies=owner).checkDependencies()['dependencies']]
    assert page == list(PROGRAMS) and set(page) == set(packages) | set(tools)


def test_a_missing_chat_agent_says_where_to_get_it_beside_its_reason(monkeypatch):
    from nodelang import acp_client, managed_dependencies
    monkeypatch.setattr(acp_client.shutil, 'which', lambda name: None)
    monkeypatch.setattr(managed_dependencies, 'can_bring', lambda: False)
    rows = acp_client.chat_agents()
    assert rows and all(r['where'] == 'Get it in Settings › This PC › Dependencies.' for r in rows)
    monkeypatch.setattr(managed_dependencies, 'can_bring', lambda: True)
    brought = [r for r in acp_client.chat_agents() if r['startable']]
    assert brought and all('where' not in r and not r['reason'] for r in brought)
