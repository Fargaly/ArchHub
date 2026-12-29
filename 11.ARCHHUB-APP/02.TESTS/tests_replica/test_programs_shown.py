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


def test_a_program_that_comes_on_first_use_has_its_row_and_is_asked_for_when_needed(tmp_path, monkeypatch):
    from nodelang import managed_dependencies as programs
    monkeypatch.setattr(programs, '_here', lambda id: False)
    rows = {r['id']: r for r in _owner(tmp_path).tools()}
    for id in ('ffmpeg', 'ytdlp', 'ifc', 'bcf'):
        assert rows[id]['state'] == 'Not installed' and rows[id]['button'] == {'action': 'Install', 'label': 'Get'}
        assert rows[id]['detail'].startswith('Not here yet; comes the first time it is used.')
    asked = []
    monkeypatch.setattr(programs, 'need', lambda id, action, **_: asked.append((id, action)))
    monkeypatch.setattr(programs, 'can_bring', lambda: True)
    programs.first_use('ffmpeg', 'Reading the media')
    monkeypatch.setattr(programs, '_here', lambda id: True)
    programs.first_use('ytdlp', 'Reading the media')
    assert asked == [('ffmpeg', 'Reading the media')]


def test_the_speech_row_names_what_windows_has(monkeypatch):
    import winreg
    from nodelang import baboom_native_voice as voice
    monkeypatch.setattr(voice.sys, 'platform', 'win32')

    class _Key:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False
    monkeypatch.setattr(winreg, 'OpenKey', lambda *a: _Key())
    monkeypatch.setattr(winreg, 'QueryInfoKey', lambda key: (1, 0, 0))
    monkeypatch.setattr(winreg, 'EnumKey', lambda key, i: 'TOKEN')
    monkeypatch.setattr(winreg, 'QueryValue', lambda key, name: 'A recognizer')
    assert voice.installed_recognizers() == ['A recognizer']

    def missing(*a):
        raise OSError()
    monkeypatch.setattr(winreg, 'OpenKey', missing)
    assert voice.installed_recognizers() == []
