"""Speech to text comes inside the installer: our own whisper.cpp build, staged only when every byte matches its pin."""
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

PRODUCT = Path(__file__).resolve().parents[3]


def _stage():
    spec = importlib.util.spec_from_file_location('stage_speech', PRODUCT / '15.RELEASES/windows/stage_speech.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.stage_speech


def test_only_the_pinned_bytes_are_staged(tmp_path):
    source = tmp_path / 'build'
    source.mkdir()
    (source / 'whisper-cli.exe').write_bytes(b'ours')
    (source / 'extra.dll').write_bytes(b'not pinned')
    pin = tmp_path / 'pin.json'
    pin.write_text(json.dumps({'files': {'whisper-cli.exe': hashlib.sha256(b'ours').hexdigest()}}), encoding='utf-8')
    assert _stage()(source, tmp_path / 'one', pin_path=pin) == ['whisper-cli.exe']
    assert [f.name for f in (tmp_path / 'one').iterdir()] == ['whisper-cli.exe']
    (source / 'whisper-cli.exe').write_bytes(b'changed')
    with pytest.raises(ValueError, match='differs from its pinned SHA-256'):
        _stage()(source, tmp_path / 'two', pin_path=pin)
    (source / 'whisper-cli.exe').unlink()
    with pytest.raises(ValueError, match='lacks'):
        _stage()(source, tmp_path / 'three', pin_path=pin)


def test_the_release_pins_the_program_and_the_licence_beside_it():
    files = json.loads((PRODUCT / '15.RELEASES/windows/speech-pin.json').read_text(encoding='utf-8'))['files']
    assert {'whisper-cli.exe', 'libwhisper.dll', 'ggml.dll', 'ggml-base.dll', 'ggml-cpu-x64.dll',
            'LICENSE-whisper.cpp.txt'} <= set(files)
    assert not any(name.lower().startswith(('msvcp', 'vcomp', 'vcruntime')) for name in files)


def test_the_row_and_the_runtime_read_the_speech_program_that_is_on_the_pc(tmp_path, monkeypatch):
    from nodelang import daily_work_nodes as pinned
    monkeypatch.setattr(pinned, 'BUNDLED_SPEECH', tmp_path / 'runtime' / 'whisper')
    monkeypatch.setattr(pinned, '_missing', lambda names, folders: ['VCOMP140.DLL'])
    assert pinned.bundled_speech() is None and 'VCOMP140.DLL' in pinned.speech_lacks()
    assert pinned.runtime_home('whisper') != pinned.BUNDLED_SPEECH
    (pinned.BUNDLED_SPEECH / 'bin').mkdir(parents=True)
    (pinned.BUNDLED_SPEECH / 'bin' / 'whisper-cli.exe').write_bytes(b'x')
    assert pinned.speech_lacks() == ''
    assert pinned.ensure_runtime('whisper') == pinned.runtime_home('whisper') == pinned.BUNDLED_SPEECH
