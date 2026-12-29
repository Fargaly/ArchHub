"""A PC without Microsoft's Visual C++ files: Windows' own copy wins, else the one PyQt6 brought; speech says it plainly."""
import ctypes
from types import SimpleNamespace

import pytest

from nodelang import daily_work_worker as worker


def _loads(monkeypatch, tmp_path, in_windows):
    window = tmp_path / 'PyQt6'
    folder = window / 'Qt6' / 'bin'
    folder.mkdir(parents=True)
    for name in ('msvcp140.dll', 'vcruntime140.dll'):
        (folder / name).write_bytes(b'stand-in')
    asked = []

    def load(name, winmode=None):
        asked.append(name)
        if winmode == 0x800 and not in_windows:
            raise OSError('not found')
    monkeypatch.setattr(ctypes, 'WinDLL', load)
    monkeypatch.setattr('importlib.util.find_spec', lambda name: SimpleNamespace(submodule_search_locations=[str(window)]))
    worker.vc_runtime()
    return asked, folder


def test_windows_own_copy_wins(monkeypatch, tmp_path):
    asked, _folder = _loads(monkeypatch, tmp_path, in_windows=True)
    assert asked == ['msvcp140.dll']


def test_without_one_the_copy_of_the_window_is_loaded_by_full_path(monkeypatch, tmp_path):
    asked, folder = _loads(monkeypatch, tmp_path, in_windows=False)
    assert asked == ['msvcp140.dll', str(folder / 'vcruntime140.dll'), str(folder / 'msvcp140.dll')]


@pytest.mark.parametrize('code', [0xC0000135, 0xC0000135 - (1 << 32)])
def test_speech_that_cannot_start_says_so_and_never_says_install(monkeypatch, code):
    monkeypatch.setattr(worker.subprocess, 'run', lambda *a, **k: SimpleNamespace(returncode=code, stdout='', stderr=''))
    with pytest.raises(RuntimeError, match='does not work on this PC yet') as said:
        worker.whisper({'binary': 'x', 'model': 'm', 'audio': 'a', 'language': 'en', 'threads': 1})
    assert 'install' not in str(said.value).lower()
