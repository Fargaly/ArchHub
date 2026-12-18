"""Real typelib generation stays in the court run, including isolated Python descendants."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


GUARD = Path(__file__).resolve().parents[2] / '03.TOOLS/tools/real_app_check/profile_guard.py'
PROBE = r'''
import json, os, runpy, subprocess, sys
from pathlib import Path
guard, mode, depth, script = sys.argv[1:]
namespace = runpy.run_path(guard)
attempts = []
protected = (namespace['_profile_path'](sys.prefix),)
sys.addaudithook(lambda event, args: namespace['_deny_profile_write'](
    event, args, protected=protected, attempts=attempts))
import comtypes, comtypes.client
expected = Path(os.environ['ARCHHUB_PROFILE_GUARD_LOG']).parent / 'comtypes-gen'
if mode == 'installed':
    # Exercise install even when the inherited marker entrypoint already configured this process.
    comtypes.client.gen_dir = str(expected.parent / 'unbound-gen')
    comtypes.gen.__path__ = [comtypes.client.gen_dir]
    namespace['install']()
cache = Path(comtypes.client.gen_dir)
assert cache == expected, ('generation still targets another store', str(cache), str(expected))
modules = [comtypes.client.GetModule(name) for name in ('stdole2.tlb', 'UIAutomationCore.dll')]
files = [Path(module.__file__) for module in modules]
assert all(file.is_relative_to(cache) and file.is_file() for file in files), files
assert not attempts, attempts
child = None
if int(depth):
    run = subprocess.run([sys.executable, '-I', '-B', '-c', script, guard, mode, '0', script],
                         capture_output=True, text=True, timeout=90)
    assert run.returncode == 0, (run.stdout, run.stderr)
    child = json.loads(run.stdout.strip().splitlines()[-1])
print(json.dumps({'pid': os.getpid(), 'cache': str(cache), 'files': [p.name for p in files], 'child': child}))
'''


@pytest.mark.skipif(os.name != 'nt', reason='Windows typelib generation')
@pytest.mark.parametrize('mode', ['marked', 'installed'])
@pytest.mark.parametrize('isolated', [False, True])
def test_real_generation_uses_run_cache_in_child_and_grandchild(tmp_path, mode, isolated):
    env = dict(os.environ, ARCHHUB_PROFILE_GUARD_LOG=str(tmp_path / 'guard.jsonl'))
    command = [sys.executable, '-B', *(['-I'] if isolated else []), '-c', PROBE,
               str(GUARD), mode, '1', PROBE]
    run = subprocess.run(command, env=env, capture_output=True, text=True, timeout=180)
    assert run.returncode == 0, (run.stdout, run.stderr)
    report = json.loads(run.stdout.strip().splitlines()[-1])
    assert report['cache'] == str(tmp_path / 'comtypes-gen')
    assert report['child']['cache'] == report['cache']
    assert report['child']['pid'] != report['pid']
    assert len(report['files']) == len(report['child']['files']) == 2
    assert not (tmp_path / 'guard.jsonl').exists()
