"""Approval scope is selected by text; caller paths never trigger filesystem lookup."""
import json
import os
from pathlib import Path

import pytest

from nodelang import hook_decision as decision


@pytest.fixture(params=['local', 'mapped', 'unc'])
def scope_root(request, tmp_path, monkeypatch):
    roots = {
        'local': tmp_path / 'mapped-scope-court',
        'mapped': Path('Z:/mapped-scope-court'),
        'unc': Path('//scope-server/mapped-scope-court/root'),
    }
    root = roots[request.param]
    settings = decision._settings_dir(os.environ)
    settings.mkdir(parents=True, exist_ok=True)
    rows = [
        {'root_id': 'parent', 'path': str(root), 'readOnly': True},
        {'root_id': 'child', 'path': str(root / 'deep'),
         'settings': {decision.RUN_MODE_ROW: 'Ask me'}},
    ]
    (settings / 'workspaces.json').write_text(json.dumps({'roots': rows}), encoding='utf-8')

    def forbid_target(real):
        def guarded(path, *args, **kwargs):
            assert 'mapped-scope-court' not in str(path).casefold(), ('caller path probed', str(path))
            return real(path, *args, **kwargs)
        return guarded

    for name in ('resolve', 'exists', 'stat', 'lstat', 'readlink'):
        monkeypatch.setattr(Path, name, forbid_target(getattr(Path, name)))
    for module, name in ((os.path, 'realpath'), (os.path, 'exists'), (os.path, 'lexists'),
                         (os, 'stat'), (os, 'lstat'), (os, 'readlink'), (os, 'scandir')):
        monkeypatch.setattr(module, name, forbid_target(getattr(module, name)))
    return root


def test_call_path_folds_relative_components_without_a_probe(scope_root):
    event = {'input': {'file_path': 'deep/../new.txt'}, 'cwd': str(scope_root)}
    assert decision._call_path(event) == scope_root / 'new.txt'


def test_scope_lookup_selects_deepest_registered_project_without_a_probe(scope_root):
    result = decision.approval_scope(None, os.environ, scope_root / 'deep' / 'new.txt')
    assert result['project'] == 'child'
    assert result['mode'] == 'Ask me' and result['level'] == 'Project'
    outside = decision.approval_scope(None, os.environ, Path(str(scope_root) + '-other') / 'new.txt')
    assert outside['project'] == ''


def test_standing_context_keeps_registered_ancestry_without_a_probe(scope_root):
    event = {'input': {'file_path': 'deep/new.txt'}, 'cwd': str(scope_root)}
    assert decision._standing_context(event, {'project': 'child'}, os.environ) == (['parent', 'child'], 'child')
    event['input']['file_path'] = str(Path(str(scope_root) + '-other') / 'new.txt')
    assert decision._standing_context(event, {'project': 'child'}, os.environ) == ([], '')


def test_read_only_workspace_still_blocks_writes_without_a_probe(scope_root):
    event = {'input': {'file_path': 'deep/new.txt'}, 'cwd': str(scope_root)}
    assert decision.read_only_workspace(event, 'write', os.environ) == str(scope_root)
    assert decision.read_only_workspace(event, 'read', os.environ) == ''
