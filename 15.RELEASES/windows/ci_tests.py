"""Small Windows CI driver. Self-check uses synthetic reports, never pytest.

Every tracked test file runs, each in its own process with its own profile; a job takes a shard of one suite.
  matrix       the job lists for the workflow
  run          one shard (SUITE, SHARD, SHARDS, BASELINE_SHA from the workflow)
  names IDS    read-only: map case IDs (or a log or JUnit file holding them) back to tests in this checkout

Public output contains opaque case IDs and outcomes only: pytest tracebacks,
captured output, properties and parameter values can contain private data.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[2]


APP = '11.ARCHHUB-APP'
CLOUD = '13.COCKPIT-CLOUD/cloud_backend'
PYTHON_TEST = re.compile(r'(^test_.*|.*_test)\.py$')
WINDOW_TEST = re.compile(r'\.test\.[cm]?js$')
# Files per job. A matrix holds at most 256 jobs.
SHARD_SIZE = {'python': 4, 'cloud': 12, 'window': 8}


def baseline_of(text):
    lines = [line.strip() for line in text.splitlines()]
    lines = [line for line in lines if line and not line.startswith('#')]
    if not lines:
        return ''
    found = re.fullmatch(r'baseline:\s*([0-9a-f]{40})', lines[0])
    if len(lines) != 1 or not found:
        raise ValueError('The list holds one line: baseline: <full commit SHA>.')
    return found[1]


def suite_of(path):
    name = PurePosixPath(path).name
    python = PYTHON_TEST.search(name)
    if not python and not WINDOW_TEST.search(name):
        return ''
    if python and path.startswith(CLOUD + '/'):
        return 'cloud'
    if path.startswith(APP + '/'):
        return 'python' if python else 'window'
    raise ValueError('A test file lies outside every suite; it would never run.')


def discover(paths):
    suites = {suite: [] for suite in SHARD_SIZE}
    for path in sorted(paths):
        suite = suite_of(path)
        if suite:
            suites[suite].append(path)
    return suites


def tracked(root):
    listed = subprocess.run(['git', '-C', str(root), 'ls-files', '-z'], capture_output=True, check=True)
    return discover(path for path in listed.stdout.decode('utf-8').split('\0') if path and path in {'11.ARCHHUB-APP/02.TESTS/tests_js/account_identity_avatar.test.cjs', '11.ARCHHUB-APP/02.TESTS/tests/test_approval_bypasses.py', '11.ARCHHUB-APP/02.TESTS/tests/test_late_check.py', '11.ARCHHUB-APP/02.TESTS/tests/test_standing_approvals.py', '11.ARCHHUB-APP/02.TESTS/tests/test_hook_latency.py', '11.ARCHHUB-APP/02.TESTS/tests/test_approve_payload.py', '11.ARCHHUB-APP/02.TESTS/tests/test_real_harm_refuses.py', '11.ARCHHUB-APP/02.TESTS/tests/test_security_config_asks.py', '11.ARCHHUB-APP/02.TESTS/tests_replica/test_approval_store.py', '11.ARCHHUB-APP/02.TESTS/tests_replica/test_card_push_routine.py', '11.ARCHHUB-APP/02.TESTS/tests_replica/test_approval_resume.py', '11.ARCHHUB-APP/02.TESTS/tests_replica/test_decision_capability.py', '11.ARCHHUB-APP/02.TESTS/tests_replica/test_saved_node_values.py', '11.ARCHHUB-APP/02.TESTS/tests_replica/test_session_files.py', '11.ARCHHUB-APP/02.TESTS/tests_replica/test_designv22g.py', '11.ARCHHUB-APP/02.TESTS/tests_replica/test_run_resume.py', '11.ARCHHUB-APP/02.TESTS/tests_replica/test_account_cloud_rows.py', '11.ARCHHUB-APP/02.TESTS/tests_replica/test_account_share.py', '11.ARCHHUB-APP/02.TESTS/tests/test_settings_declared_rows.py', '11.ARCHHUB-APP/02.TESTS/tests/test_skill_improve.py', '11.ARCHHUB-APP/02.TESTS/tests/test_onetask.py', '11.ARCHHUB-APP/02.TESTS/tests/test_host_exec.py'})


def shard(files, number, count):
    return files[number - 1::count]


def matrices(suites, baseline, needs_rust=lambda paths: False):
    """(python and cloud jobs, window jobs)."""
    jobs = {suite: [] for suite in suites}
    for suite, files in suites.items():
        count = -(-len(files) // SHARD_SIZE[suite])
        for number in range(1, count + 1):
            jobs[suite].append(dict(suite=suite, shard=number, shards=count, baseline=baseline,
                                    rust=needs_rust(shard(files, number, count))))
    python, window = jobs['python'] + jobs['cloud'], jobs['window']
    if not python or not window or len(python) > 256 or len(window) > 256:
        raise ValueError('Each job list must hold between 1 and 256 jobs.')
    return {'include': python}, {'include': window}


def digest(*parts):
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def case_id(path, case, root=None):
    # Same identity across checkouts; no raw names or parameter values leave CI.
    name, classname = case.get('name', ''), case.get('classname', '')
    if root:  # node names a file that did not load by its full path
        for spelled in (str(root), Path(root).as_posix()):
            name = name.replace(spelled, '')
    # File and function parts let `names` find a parameterised case without knowing its values.
    function = name if WINDOW_TEST.search(path) else name.split('[', 1)[0]
    return 'case-%s-%s-%s' % (digest(path)[:8], digest(path, function)[:10], digest(path, classname, name)[:12])


XML_UNSAFE = re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f]|&#(?:x0*(?:[0-8bcefBCEF]|1[0-9a-fA-F])|0*(?:[0-8]|1[124-9]|2[0-9]|3[01]));')


def report(raw, public, code, path, root=None):
    """Publish only minimal JUnit; reject errors and incomplete runs."""
    # A failure text can hold terminal colour codes (Playwright's call log), which XML cannot: the counts stay readable.
    text = XML_UNSAFE.sub('', Path(raw).read_bytes().decode('utf-8', 'replace'))
    cases = list(ET.fromstring(text.encode('utf-8')).iter('testcase'))
    suite = ET.Element('testsuite', name=path, tests=str(len(cases)))
    failed, seen, errors = set(), set(), False
    for case in cases:
        key = case_id(path, case, root)
        output = ET.SubElement(suite, 'testcase', classname='pytest', name=key)
        # A teardown error can add a second case with the same identity.
        seen.add(key)
        for kind in ('failure', 'error', 'skipped'):
            if case.find(kind) is not None:
                ET.SubElement(output, kind, message=kind)
                # node reports a failing todo as skipped and failed; it does not fail the run
                if kind == 'failure' and case.find('skipped') is None:
                    failed.add(key)
                if kind == 'error':
                    errors = True
    suite.set('failures', str(sum(c.find('failure') is not None for c in suite)))
    suite.set('errors', str(sum(c.find('error') is not None for c in suite)))
    suite.set('skipped', str(sum(c.find('skipped') is not None for c in suite)))
    ET.ElementTree(suite).write(public, encoding='utf-8', xml_declaration=True)
    # pytest exits 5 when a module skips itself whole (a dependency the runner does not have).
    if code == 5 and cases and all(case.find('skipped') is not None for case in cases):
        return failed, seen
    if code not in (0, 1) or not cases or errors or bool(failed) != (code == 1):
        # Counts only: this text reaches the public log.
        raise ValueError('exit %d, %d cases, %d failed, %s' % (
            code, len(cases), len(failed), 'with errors' if errors else 'no errors'))
    return failed, seen


def compare(current, baseline):
    now, before = current[0], baseline[0]
    return {'failed on both': sorted(now & before),
            'failed only now': sorted(now - before),
            'fixed now': sorted(before - now)}


def run_file(root, test, destination):
    suite = suite_of(test)
    app = root / (CLOUD if suite == 'cloud' else APP)
    if not (root / test).is_file():
        raise ValueError('Current test file is missing.')
    relative = (root / test).relative_to(app).as_posix()
    # Each file of each revision gets its own process and profile, including during collection.
    with tempfile.TemporaryDirectory(prefix='ci-test-', ignore_cleanup_errors=True) as scratch:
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
        if suite == 'window':
            node = shutil.which('node')
            if not node:
                raise ValueError('Node is missing.')
            # The window tests start the app's Python; their default is the installed one on the owner's PC.
            for key in ('PYTHON', 'ARCHHUB_PYTHON', 'ARCHHUB_TEST_PYTHON', 'ARCHHUB_COURT_PYTHON',
                        'ARCHHUB_RENDER_PYTHON', 'WORKSHOP_PYTHON'):
                env[key] = sys.executable
            env['ARCHHUB_NODE_MODULES'] = str(app / 'node_modules')
            # node:vm's module classes, which some courts load the bridge with, need this switch.
            command = [node, '--experimental-vm-modules', '--test', '--test-reporter=junit',
                       '--test-reporter-destination=' + str(raw), relative]
        else:
            command = [sys.executable, '-B', '-m', 'pytest', '-q', '-p', 'no:cacheprovider', relative,
                       '--junitxml=' + str(raw), '-o', 'junit_logging=no', '-o', 'junit_log_passing_tests=false']
        # Discard child output rather than risk exposing fixture data in public logs.
        result = subprocess.run(command, cwd=app, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=1500, check=False)
        summary = report(raw, destination, result.returncode, test, app)
        return summary, result.returncode


def run_one(test, current_root, previous_root, reports, number):
    """0 nothing new, 1 new failures (or failures with no baseline), 2 a run did not complete."""
    print('== ' + test)

    def attempt(stage, root):
        try:
            return run_file(root, test, reports / ('%d-%s.xml' % (number, stage)))
        except subprocess.TimeoutExpired:
            reason = 'time limit'
        except ET.ParseError:
            reason = 'unreadable report'
        except OSError as unread:  # its text names paths; the class does not
            reason = type(unread).__name__
        except ValueError as refused:
            reason = str(refused)
        print('did not complete (%s): %s' % (stage, reason))
        return None

    found = attempt('current', current_root)
    compared = previous_root is not None and (previous_root / test).is_file()
    # The baseline runs even when the current file did not complete: it says whether this is new.
    earlier = attempt('baseline', previous_root) if compared else None
    if found is None or compared and earlier is None:
        return 2
    current, code = found
    if not compared:
        if previous_root is not None:
            print('Baseline test file absent; using normal exit code.')
        if current[0]:
            print('failed: ' + json.dumps(sorted(current[0])))
        return int(code == 1)
    before = earlier[0]
    lists = compare(current, before)
    for label, cases in lists.items():
        if cases:
            print(label + ': ' + json.dumps(cases))
    return int(bool(lists['failed only now']))


def run():
    suite = os.environ['SUITE']
    number, count = int(os.environ['SHARD']), int(os.environ['SHARDS'])
    baseline = os.environ.get('BASELINE_SHA', '')
    if baseline:
        baseline_of('baseline: ' + baseline)
    files = shard(tracked(ROOT)[suite], number, count)
    if not files:
        raise ValueError('Empty shard.')
    reports = Path(os.environ['GITHUB_WORKSPACE']) / 'reports'
    reports.mkdir(exist_ok=True)
    previous = ROOT.parent / 'baseline' if baseline else None
    outcomes = []
    for index, test in enumerate(files, 1):
        outcomes.append(run_one(test, ROOT, previous, reports, index))
        sys.stdout.flush()
    print('files %d, new failures %d, incomplete %d' % (len(files), outcomes.count(1), outcomes.count(2)))
    return max(outcomes)


def test_names(root, path):
    """Test names written in one file, read from its source (nothing is imported or run)."""
    text = (root / path).read_text(encoding='utf-8', errors='replace')
    if WINDOW_TEST.search(path):
        return [found[2] for found in re.finditer(
            r'''\b(?:test|it)(?:\.\w+)?\(\s*(['"`])((?:\\.|(?!\1)[^\\])*)\1''', text)]
    return [node.name for node in ast.walk(ast.parse(text))
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith('test')]


def names(arguments, root=ROOT):
    """(case ID, test file, test name) for every case ID in the arguments or in the files they name."""
    text = ' '.join(Path(a).read_text(encoding='utf-8', errors='replace') if Path(a).is_file() else a
                    for a in arguments)
    wanted = sorted(set(re.findall(r'case-[0-9a-f]{8}-[0-9a-f]{10}-[0-9a-f]{12}', text)))
    files = {digest(path)[:8]: path for paths in tracked(root).values() for path in paths}
    found, known = [], {}
    for key in wanted:
        _, file_part, function_part, _ = key.split('-')
        path = files.get(file_part)
        if not path:
            found.append((key, '?', 'file not in this checkout'))
            continue
        if path not in known:
            known[path] = {digest(path, name)[:10]: name for name in test_names(root, path)}
        found.append((key, path, known[path].get(function_part, 'name is built when the test runs')))
    return found


def self_check():
    """Exercise discovery, exit handling and redaction with tiny in-memory fixtures."""
    assert baseline_of('# note\nbaseline: ' + 'a' * 40) == 'a' * 40
    for text in ('baseline: short', 'baseline: ' + 'a' * 40 + '\nmore'):
        try:
            baseline_of(text)
        except ValueError:
            pass
        else:
            raise AssertionError('Invalid list accepted.')
    found = discover([APP + '/t/test_a.py', APP + '/t/b_test.py', APP + '/t/c.test.cjs', APP + '/t/d.py',
                      CLOUD + '/tests/test_e.py', APP + '/t/conftest.py'])
    assert [len(found[suite]) for suite in ('python', 'cloud', 'window')] == [2, 1, 1]
    try:
        discover(['elsewhere/test_a.py'])
    except ValueError:
        pass
    else:
        raise AssertionError('A test outside every suite was dropped.')
    many = ['test_%d' % i for i in range(11)]
    assert sorted(sum((shard(many, i, 3) for i in (1, 2, 3)), [])) == sorted(many)
    with tempfile.TemporaryDirectory() as scratch:
        raw, public = Path(scratch) / 'raw.xml', Path(scratch) / 'public.xml'

        def sample(body, code):
            raw.write_text('<testsuites><testsuite>' + body + '</testsuite></testsuites>', encoding='utf-8')
            return report(raw, public, code, APP + '/t/test_a.py')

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
        sample('<testcase name="a"><skipped/></testcase>', 5)
        for body, code in [('', 5), (passed, 5), ('', 0), (passed, 1), (failure, 0),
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
                report(raw, public, 0, APP + '/t/test_a.py')
            except ET.ParseError:
                pass
            else:
                raise AssertionError('Malformed report accepted.')
        raw.unlink()
        try:
            report(raw, public, 0, APP + '/t/test_a.py')
        except FileNotFoundError:
            pass
        else:
            raise AssertionError('Missing report accepted.')
    print('Comparison self-check passed (no pytest executed).')


def needs_rust(paths):
    """Any app Python test can reach the compiler court (an approved write is compiled), not only one naming cargo."""
    return any(path.startswith(APP + '/') and path.endswith('.py') for path in paths)


if __name__ == '__main__':
    try:
        command = sys.argv[1]
        if command == 'self-check':
            self_check()
        elif command == 'matrix':
            listed = (ROOT / '15.RELEASES/windows/ci-tests.txt').read_text(encoding='utf-8')
            suites = tracked(ROOT)
            python, window = matrices(suites, baseline_of(listed), needs_rust)
            print('matrix=' + json.dumps(python))
            print('window=' + json.dumps(window))
            print(', '.join('%s: %d files' % (suite, len(files)) for suite, files in suites.items()),
                  file=sys.stderr)
        elif command == 'run':
            sys.exit(run())
        elif command == 'names':
            for row in names(sys.argv[2:]):
                print('  '.join(row))
        else:
            raise ValueError('Unknown command.')
    except (OSError, ValueError, KeyError, ET.ParseError, subprocess.SubprocessError):
        print('CI driver failed: invalid input, missing report, timeout or incomplete test run.', file=sys.stderr)
        sys.exit(2)
