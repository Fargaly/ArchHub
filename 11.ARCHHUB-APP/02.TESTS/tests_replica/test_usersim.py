"""USERSIM (D-012) gate verdict: refuse only on a freeze, a lost app or a lost job; report the rest."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / '03.TOOLS/tools/real_app_check'
spec = importlib.util.spec_from_file_location('usersim', TOOL / 'usersim.py')
usersim = importlib.util.module_from_spec(spec)
spec.loader.exec_module(usersim)

ALIVE = {'app_windows_on_desktop': ['ArchHub'], 'probe_timed_out': False}


def run_of(*rows, froze=False, report=ALIVE):
    jobs = [{'id': i, 'job': i, 'outcome': o, 'detail': '' if o == 'DONE' else 'why'} for i, o in rows]
    return {'sim': {'persona': 'P', 'froze': froze, 'jobs': jobs}, 'report': report}


def test_every_job_done_passes():
    assert usersim.verdict(run_of(('a', 'DONE'), ('b', 'DONE')))['result'] == 'PASS'


def test_broken_job_without_a_baseline_is_reported_not_blocking():
    v = usersim.verdict(run_of(('a', 'DONE'), ('b', 'BROKEN'), ('c', 'UNREACHED')))
    assert v['result'] == 'PASS' and len(v['reported']) == 2


def test_freeze_refuses():
    v = usersim.verdict(run_of(('a', 'FREEZE'), ('b', 'UNREACHED'), froze=True))
    assert v['result'] == 'REFUSE' and v['refuse'][0].startswith('FREEZE')


def test_lost_app_refuses():
    assert usersim.verdict(run_of(('a', 'DONE'), report={'app_windows_on_desktop': [], 'probe_timed_out': True}))['result'] == 'REFUSE'
    assert usersim.verdict({'sim': None, 'report': {}})['result'] == 'REFUSE'


def test_lost_job_against_the_last_good_build_refuses():
    v = usersim.verdict(run_of(('a', 'DONE'), ('b', 'BROKEN')), run_of(('a', 'DONE'), ('b', 'DONE')))
    assert v['result'] == 'REFUSE' and v['refuse'] == ['LOST JOB: b worked on the last good build, now BROKEN (why)']
    assert usersim.verdict(run_of(('a', 'DONE')), run_of(('a', 'DONE'), ('b', 'DONE')))['result'] == 'REFUSE'


def test_persona_files_are_complete():
    for file in sorted((TOOL / 'personas').glob('*.json')):
        persona = json.loads(file.read_text(encoding='utf-8'))
        ids = [job['id'] for job in persona['jobs']]
        assert persona['name'] and persona['role'] and len(ids) == len(set(ids)), file
        for job in persona['jobs']:
            assert job['job'] and job['done'].startswith(('() =>', '(before) =>')), (file, job['id'])
            assert all(need in ids[:ids.index(job['id'])] for need in job.get('needs', [])), (file, job['id'])
