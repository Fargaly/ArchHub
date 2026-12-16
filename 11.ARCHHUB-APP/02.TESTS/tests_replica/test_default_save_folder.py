"""A default changes future saves, never the location of existing work."""
from pathlib import Path

import pytest

from nodelang import session_files


def test_catalogue_retains_archived_files_and_projects_their_state(tmp_path, monkeypatch):
    monkeypatch.setenv('ARCHHUB_TEST_STATE_DIR', str(tmp_path / 'state'))
    owner = session_files.SessionFiles()
    saved = owner.dispatch({'action': 'save', 'document': session_files.new_document('Archive me')})
    session_files.set_session_fields(saved['path'], {'state': 'archived'})
    row = next(row for row in owner.dispatch({'action': 'catalogue'})['sessions'] if row['path'] == saved['path'])
    assert row['state'] == 'archived'
    assert session_files.read_document(saved['path'])['title'] == 'Archive me'


def test_default_save_folder_keeps_existing_files_and_uses_new_folder(tmp_path, monkeypatch):
    monkeypatch.setenv('ARCHHUB_TEST_STATE_DIR', str(tmp_path / 'state'))
    original = session_files.SessionFiles().dispatch({
        'action': 'save', 'document': session_files.new_document('Existing')})
    original_path = Path(original['path'])
    original_bytes = original_path.read_bytes()
    selected = tmp_path / 'Projects and workflows'

    session_files.set_default_sessions_directory(str(selected))

    assert session_files.sessions_directory().resolve() == selected.resolve()
    assert original_path.read_bytes() == original_bytes
    owner = session_files.SessionFiles()
    saved = owner.dispatch({'action': 'save', 'document': session_files.new_document('New workflow')})
    assert Path(saved['path']).parent == selected.resolve()
    assert session_files.read_document(saved['path'])['title'] == 'New workflow'
    assert any(Path(row['path']) == original_path for row in owner.recent())
    assert any(Path(row['path']) == original_path for row in owner.dispatch({'action': 'catalogue'})['sessions'])
    from types import SimpleNamespace
    from nodelang.nograph_server import r_session_model
    listed = r_session_model(SimpleNamespace(desktop_access=None, triggers=None),
                             SimpleNamespace(body={'action': 'list'}))
    assert any(Path(row['path']) == original_path for group in listed['groups'] for row in group['sessions'])


def test_save_as_chosen_path_preserves_original(tmp_path, monkeypatch):
    monkeypatch.setenv('ARCHHUB_TEST_STATE_DIR', str(tmp_path / 'state'))
    owner = session_files.SessionFiles()
    original = owner.dispatch({'action': 'save', 'document': session_files.new_document('Original')})
    before = Path(original['path']).read_bytes()
    folder = tmp_path / 'Chosen folder'
    folder.mkdir()
    selected = folder / 'Chosen name.archhub'

    saved = owner.dispatch({'action': 'save', 'save_as': True, 'path': str(selected),
                            'copy_source': original['path'], 'document': original['document']})

    assert Path(saved['path']) == selected.resolve()
    assert session_files.read_document(selected)['title'] == 'Chosen name'
    assert Path(original['path']).read_bytes() == before
    assert owner.current_path() == str(selected.resolve())


@pytest.mark.parametrize('path', ['', 'relative/folder', '//server/share'])
def test_default_save_folder_rejects_nonlocal_or_relative_paths(path):
    with pytest.raises(ValueError, match='absolute local'):
        session_files.set_default_sessions_directory(path)


@pytest.mark.parametrize('root_name,child', [('profile', ''), ('profile', 'settings'),
    ('profile', 'settings/nested'), ('profile', 'other/nested'),
    ('install', ''), ('install', 'nested')])
def test_default_save_folder_refuses_internal_directories(tmp_path, monkeypatch, root_name, child):
    from nodelang import assistant_registration
    profile, install = tmp_path / 'state', tmp_path / 'app'
    monkeypatch.setenv('ARCHHUB_TEST_STATE_DIR', str(profile))
    monkeypatch.setattr(assistant_registration, 'install_roots', lambda: (install, profile))
    destination = {'profile': profile, 'install': install}[root_name] / child
    before = {str(p): p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    with pytest.raises(ValueError, match='outside the ArchHub'):
        session_files.set_default_sessions_directory(str(destination))
    assert {str(p): p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()} == before


def test_default_save_folder_allows_sibling_of_internal_directory(tmp_path, monkeypatch):
    from nodelang import assistant_registration
    profile, install = tmp_path / 'state', tmp_path / 'app'
    monkeypatch.setenv('ARCHHUB_TEST_STATE_DIR', str(profile))
    monkeypatch.setattr(assistant_registration, 'install_roots', lambda: (install, profile))
    destination = tmp_path / 'app-workflows'
    session_files.set_default_sessions_directory(str(destination))
    assert session_files.sessions_directory().resolve() == destination.resolve()
