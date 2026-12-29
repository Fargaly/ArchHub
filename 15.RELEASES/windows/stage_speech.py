"""Stage ArchHub's own build of whisper.cpp (speech-parts.yml) for the installer.

The files come from a build folder; every one must match speech-pin.json by SHA-256 or no installer is compiled. The
build is made to repeat byte for byte from the pinned source, so a new run of the workflow gives the same files.
Licences go beside the program: whisper.cpp (MIT), and gcc's runtime and winpthreads which are linked inside it.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import sys


def stage_speech(source, destination, *, pin_path=Path(__file__).with_name('speech-pin.json')):
    source, destination = Path(source), Path(destination)
    pins = json.loads(Path(pin_path).read_text(encoding='utf-8'))['files']
    if destination.exists() and any(destination.iterdir()):
        raise ValueError('Speech staging destination must be empty')
    for name, sha256 in pins.items():
        file = source / name
        if not file.is_file():
            raise ValueError('The speech build lacks %s' % name)
        if hashlib.sha256(file.read_bytes()).hexdigest() != sha256:
            raise ValueError('%s differs from its pinned SHA-256' % name)
    destination.mkdir(parents=True, exist_ok=True)
    for name in pins:
        shutil.copyfile(source / name, destination / name)
    return sorted(pins)


if __name__ == '__main__':
    print('Staged %d speech files.' % len(stage_speech(sys.argv[1], sys.argv[2])))
