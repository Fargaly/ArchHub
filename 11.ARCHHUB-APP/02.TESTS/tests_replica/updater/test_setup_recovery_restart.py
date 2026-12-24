"""After a Setup recovery the launcher starts itself again; that process must be known as the running ArchHub."""
import ast
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest

LAUNCHER = Path(__file__).resolve().parents[3] / '01.APP/nodelang/launcher.py'
NAMES = {'MachinePipePeer', '_desktop_launch_is_admitted'}
RECOVER = '''from pathlib import Path
def recover_at_start(root):
    record = Path(root) / '.setup-recovery/transaction.json'
    if not record.exists():
        return False
    record.unlink()
    return True
'''
# The first module the launcher imports after the recovery: it records the real command line and ends there.
SEEN = '''import json, os, sys
from pathlib import Path
import psutil
seen = Path(__file__).resolve().parents[1] / 'seen.json'
seen.with_suffix('.part').write_text(json.dumps(psutil.Process().cmdline()), encoding='utf-8')
os.replace(seen.with_suffix('.part'), seen)
raise SystemExit(0)
'''


@pytest.mark.parametrize('arguments', [[], ['--tray']])
def test_the_restarted_launcher_is_recognised_also_in_a_folder_with_a_space(tmp_path, arguments):
    app = tmp_path / 'First Last' / 'ArchHub'
    (app / 'nodelang').mkdir(parents=True)
    (app / '.setup-recovery').mkdir()
    launcher = app / 'nodelang/launcher.py'
    shutil.copyfile(LAUNCHER, launcher)
    (app / 'nodelang/__init__.py').write_text('', encoding='utf-8')
    (app / 'nodelang/hidden_children.py').write_text(SEEN, encoding='utf-8')
    (app / '.setup-recovery/recover.py').write_text(RECOVER, encoding='utf-8')
    (app / '.setup-recovery/transaction.json').write_text('{}', encoding='utf-8')

    subprocess.run([sys.executable, '-E', '-s', str(launcher), *arguments], check=True, timeout=60,
                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    deadline = time.monotonic() + 30
    while not (app / 'seen.json').exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    command = tuple(json.loads((app / 'seen.json').read_text(encoding='utf-8')))

    nodes = [node for node in ast.parse(LAUNCHER.read_text(encoding='utf-8')).body if getattr(node, 'name', '') in NAMES]
    scope = {'Path': Path, 'os': os, 'sys': sys, 'dataclass': dataclass, '__name__': __name__}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(LAUNCHER), 'exec'), scope)
    peer = scope['MachinePipePeer'](1, 1.0, sys.executable, command, str(app))
    assert command[-len(arguments):] == tuple(arguments) or not arguments
    assert scope['_desktop_launch_is_admitted'](peer, product_root=app, python_executable=sys.executable), command
