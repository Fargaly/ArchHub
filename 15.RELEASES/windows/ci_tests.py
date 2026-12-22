"""Small Windows CI driver. Self-check uses synthetic reports, never pytest.

Public output contains opaque case IDs and outcomes only: pytest tracebacks,
captured output, properties and parameter values can contain private data.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[2]


def matrix(text):
    baseline, tests = '', []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('baseline:'):
            if baseline or tests:
                raise ValueError('Baseline must appear once before the test paths.')
            baseline = line.partition(':')[2].strip()
            if not re.fullmatch(r'[0-9a-f]{40}', baseline):
                raise ValueError('Baseline must be a full commit SHA.')
            continue
        path = PurePosixPath(line)
        if (not re.fullmatch(r'11\.ARCHHUB-APP/[A-Za-z0-9_./-]+\.py', line)
                or '..' in path.parts or str(path) != line or line in tests):
            raise ValueError('Invalid or duplicate test path.')
        tests.append(line)
    if not tests or len(tests) > 256:
        raise ValueError('Test list must contain between 1 and 256 paths.')
    return {'include': [dict(test=test, baseline=baseline, id=str(i))
                        for i, test in enumerate(tests, 1)]}


def case_id(case):
    # Same identity across checkouts; no raw names or parameter values leave CI.
    identity = json.dumps([case.get('classname', ''), case.get('name', '')])
    return 'case-' + hashlib.sha256(identity.encode()).hexdigest()[:24]


def report(raw, public, code):
    """Publish only minimal JUnit; reject errors and incomplete pytest runs."""
    cases = list(ET.parse(raw).getroot().iter('testcase'))
    suite = ET.Element('testsuite', name='pytest', tests=str(len(cases)))
    failed, seen, errors = set(), set(), False
    for case in cases:
        key = case_id(case)
        output = ET.SubElement(suite, 'testcase', classname='pytest', name=key)
        # A teardown error can add a second case with the same identity.
        seen.add(key)
        for kind in ('failure', 'error', 'skipped'):
            if case.find(kind) is not None:
                ET.SubElement(output, kind, message=kind)
                if kind == 'failure':
                    failed.add(key)
                if kind == 'error':
                    errors = True
    suite.set('failures', str(sum(c.find('failure') is not None for c in suite)))
    suite.set('errors', str(sum(c.find('error') is not None for c in suite)))
    suite.set('skipped', str(sum(c.find('skipped') is not None for c in suite)))
    ET.ElementTree(suite).write(public, encoding='utf-8', xml_declaration=True)
    if code not in (0, 1) or not cases or errors or bool(failed) != (code == 1):
        raise ValueError('Test file did not complete normally (crash, collection or run error).')
    return failed, seen


def compare(current, baseline):
    now, before = current[0], baseline[0]
    return {'failed on both': sorted(now & before),
            'failed only now': sorted(now - before),
            'fixed now': sorted(before - now)}


def run_file(root, test, destination):
    app = root / '11.ARCHHUB-APP'
    if not (root / test).is_file():
        raise ValueError('Current test file is missing.')
    # Each revision gets its own profile, including during collection.
    with tempfile.TemporaryDirectory(prefix='ci-test-') as scratch:
        temporary = Path(scratch)
        env = dict(os.environ)
        for key, suffix in (('USERPROFILE', 'profile'), ('HOME', 'profile'),
                            ('LOCALAPPDATA', 'profile/AppData/Local'),
                            ('APPDATA', 'profile/AppData/Roaming'),
                            ('TEMP', 'temp'), ('TMP', 'temp')):
            folder = temporary / suffix
            folder.mkdir(parents=True, exist_ok=True)
            env[key] = str(folder)
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        env['PYTEST_DISABLE_PLUGIN_AUTOLOAD'] = '1'
        raw = temporary / 'raw.xml'
        # Discard child output rather than risk exposing fixture data in public logs.
        result = subprocess.run(
            [sys.executable, '-B', '-m', 'pytest', '-q', '-p', 'no:cacheprovider',
             test.removeprefix('11.ARCHHUB-APP/'), '--junitxml=' + str(raw),
             '-o', 'junit_logging=no', '-o', 'junit_log_passing_tests=false'],
            cwd=app, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=1500, check=False)
        summary = report(raw, destination, result.returncode)
        return summary, result.returncode


def run():
    test = os.environ['TEST_FILE']
    baseline = os.environ.get('BASELINE_SHA', '')
    matrix(('baseline: ' + baseline + '\n' if baseline else '') + test)
    reports = Path(os.environ['GITHUB_WORKSPACE']) / 'reports'
    reports.mkdir(exist_ok=True)
    current, code = run_file(ROOT, test, reports / 'current.xml')
    if not baseline:
        return code
    previous = ROOT.parent / 'baseline'
    if not (previous / test).is_file():
        print('Baseline test file absent; using normal pytest exit code.')
        return code
    before, _ = run_file(previous, test, reports / 'baseline.xml')
    lists = compare(current, before)
    for label, cases in lists.items():
        print(label + ': ' + json.dumps(cases))
    return int(bool(lists['failed only now']))


def self_check():
    """Exercise exit handling and redaction with tiny in-memory fixture reports."""
    assert len(matrix('11.ARCHHUB-APP/tests/test_a.py')['include']) == 1
    assert matrix('baseline: ' + 'a' * 40 + '\n11.ARCHHUB-APP/test_a.py')['include'][0]['baseline'] == 'a' * 40
    for text in ('', 'baseline: short', '../test_a.py',
                 '11.ARCHHUB-APP/../test_a.py',
                 '11.ARCHHUB-APP/test_a.py\n11.ARCHHUB-APP/test_a.py'):
        try:
            matrix(text)
        except ValueError:
            pass
        else:
            raise AssertionError('Invalid list accepted.')
    with tempfile.TemporaryDirectory() as scratch:
        raw, public = Path(scratch) / 'raw.xml', Path(scratch) / 'public.xml'

        def sample(body, code):
            raw.write_text('<testsuites><testsuite>' + body + '</testsuite></testsuites>', encoding='utf-8')
            return report(raw, public, code)

        passed = '<testcase classname="tests" name="a"/>'
        failure = '<testcase classname="tests" name="a"><failure>PRIVATE</failure></testcase>'
        bad = sample(failure, 1)
        good = sample(passed, 0)
        assert compare(bad, bad)['failed only now'] == []
        assert compare(bad, bad)['failed on both'] == sorted(bad[0])
        assert compare(bad, good)['failed only now'] == sorted(bad[0])
        assert compare(good, bad)['fixed now'] == sorted(bad[0])
        assert compare(good, good) == {label: [] for label in
                                       ('failed on both', 'failed only now', 'fixed now')}
        sample('<testcase name="PRIVATE"><properties/><system-out>PRIVATE</system-out>'
               '<skipped message="PRIVATE"/></testcase>', 0)
        assert 'PRIVATE' not in public.read_text(encoding='utf-8')
        for body, code in [('', 5), ('', 0), (passed, 1), (failure, 0),
                           (passed, 2), (passed, 3), (passed, 4), (passed, -1),
                           ('<testcase name="a"><error/></testcase>', 1)]:
            try:
                sample(body, code)
            except ValueError:
                pass
            else:
                raise AssertionError('Incomplete run accepted.')
        for content in ('<broken', ''):
            raw.write_text(content, encoding='utf-8')
            try:
                report(raw, public, 0)
            except ET.ParseError:
                pass
            else:
                raise AssertionError('Malformed report accepted.')
        raw.unlink()
        try:
            report(raw, public, 0)
        except FileNotFoundError:
            pass
        else:
            raise AssertionError('Missing report accepted.')
    print('Comparison self-check passed (no pytest executed).')


if __name__ == '__main__':
    try:
        command = sys.argv[1]
        if command == 'self-check':
            self_check()
        elif command == 'matrix':
            print('matrix=' + json.dumps(matrix((ROOT / '15.RELEASES/windows/ci-tests.txt').read_text(encoding='utf-8'))))
        elif command == 'run':
            sys.exit(run())
        else:
            raise ValueError('Unknown command.')
    except (OSError, ValueError, KeyError, ET.ParseError, subprocess.TimeoutExpired):
        print('CI driver failed: invalid input, missing report, timeout or incomplete test run.', file=sys.stderr)
        sys.exit(2)
