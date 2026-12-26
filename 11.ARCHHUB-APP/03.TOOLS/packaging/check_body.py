"""Build archhub.body from this commit and start ArchHub from it, beside a normal install of the same commit
and that install without the two changes that make opening faster.

    python check_body.py --work <empty folder> --out measurements.json [--runs 3]

Inputs are only what git tracks at HEAD and the pinned packages (package-lock.json, requirements.txt); anything else
stops it. All copies run on a hidden desktop in an empty profile (tools/real_app_check). It prints and writes only
sizes, times, counts and pass or fail.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import shutil
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE.parents[1]
REPO = APP.parent
# The staged tree of build_release.ps1 ($productAreas): where each tracked folder goes.
AREAS = {'11.ARCHHUB-APP/01.APP/': '', '11.ARCHHUB-APP/03.TOOLS/packaging/': 'packaging/', '12.WEBSITE/': 'packaging/website/',
         '15.RELEASES/windows/': 'packaging/windows/', '15.RELEASES/installer/': 'installer/'}
ROOT_FILES = {'11.ARCHHUB-APP/package.json': 'package.json', '11.ARCHHUB-APP/requirements.txt': 'requirements.txt', 'LICENSE.md': 'LICENSE.md'}
CHECK_NODE = {'id': 'body.check', 'params': {'boot_seconds': 300, 'probe_seconds': 300, 'step_seconds': 240,
                                               'child_seconds': 300,  # Python children on a cold cloud machine
                                               'answer_seconds': 120,  # one short command
                                               'settle_seconds': 0.05,  # so BUILD_ID is written after the files
                                               'look_seconds': 0.25}}  # between two looks for the message
STARTS = 3  # of each copy: enough for a middle value


class Failed(Exception):
    pass


def run(name, *command, **options):
    done = subprocess.run([str(part) for part in command], capture_output=True, text=True, encoding='utf-8', errors='replace', **options)
    if done.returncode:
        raise Failed('%s failed (exit %d)' % (name, done.returncode))
    return done.stdout


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def stage(target):
    """Exactly the tracked bytes of HEAD; their names go to tracked.txt beside it, for the packer."""
    listed = run('git', 'git', '-C', REPO, 'ls-tree', '-r', '-z', '--name-only', 'HEAD').split('\0')
    if run('git', 'git', '-C', REPO, 'status', '--porcelain', '--untracked-files=no').strip():
        raise Failed('the checkout has changes that are not in the commit')
    names = []
    for name in filter(None, listed):
        area = next((area for area in AREAS if name.startswith(area)), None)
        relative = ROOT_FILES.get(name) or (area is not None and AREAS[area] + name[len(area):])
        if relative:
            place = target / relative
            place.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO / name, place)
            names.append(relative)
    (target.parent / 'tracked.txt').write_text('\n'.join(names) + '\n', encoding='utf-8')
    return len(names)


def install(source, target, folder, packages, build):
    """The product files as the installer lays them, and an environment with the pinned packages."""
    target.mkdir()
    ignore = shutil.ignore_patterns('__pycache__')
    shutil.copytree(folder, target / 'nodelang', ignore=ignore)
    for name in ('app', 'bridges'):
        shutil.copytree(source / name, target / name, ignore=ignore)
    for name in ('colleague_setup.py', 'requirements.txt', 'archhub.ico', 'LICENSE.md'):
        shutil.copyfile(source / name, target / name)
    for name in ('ArchHub.vbs', 'ArchHub.bat'):
        shutil.copyfile(source / 'installer' / name, target / name)
    (target / 'bridges/max').mkdir()
    shutil.copyfile(source / 'bridges/sources/max_mcp/max_mcp_startup.py', target / 'bridges/max/max_mcp_startup.py')
    (target / 'BUILD_ID').write_text(build, encoding='ascii')
    (target / 'BUILD_METADATA.json').write_text(json.dumps(
        {'format': 1, 'build_id': build, 'built_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}), encoding='utf-8')
    run('environment', sys.executable, '-m', 'venv', '--without-pip', target / '.venv')
    (target / '.venv/Lib/site-packages/packages.pth').write_text(
        'import site; site.addsitedir(%r)\n' % str(packages), encoding='utf-8')


def load_rig():
    folder = APP / '03.TOOLS/tools/real_app_check'
    sys.path.insert(0, str(folder))
    spec = importlib.util.spec_from_file_location('real_app_check', folder / 'real_app_check.py')
    rig = importlib.util.module_from_spec(spec)
    sys.modules['real_app_check'] = rig
    spec.loader.exec_module(rig)
    return rig, folder / 'scenarios/first_screen.mjs'


def start_once(tree, out):
    """One start in a new empty profile, in its own process: this file with --start."""
    params = CHECK_NODE['params']
    log = open(str(out) + '.log', 'w', encoding='utf-8')
    with log:
        subprocess.run([sys.executable, '-B', __file__, '--start', str(tree), str(out)], stdout=log, stderr=log,
                       timeout=params['boot_seconds'] + params['probe_seconds'] + 60)
    result = Path(str(out) + '.json')
    if not result.is_file():
        raise Failed('a start gave no result')
    return json.loads(result.read_text(encoding='utf-8'))


def start_child(tree, out):
    import psutil
    rig, scenario = load_rig()
    jobs, first, seen, over = [], {}, {}, threading.Event()
    adopt, spawn = rig.RunJob.__init__, rig.HiddenDesktop.spawn

    def job(self):
        adopt(self)
        jobs.append(self)

    def launch(self, *args, **options):
        first.setdefault('ms', time.time() * 1000)
        return spawn(self, *args, **options)
    rig.RunJob.__init__, rig.HiddenDesktop.spawn = job, launch

    def watch():
        while not over.wait(1):
            total = {'private': 0, 'resident': 0, 'processes': 0}
            for pid in jobs[0].pids() if jobs and jobs[0].handle else []:
                try:
                    process = psutil.Process(pid)
                    if process.name().lower() in ('node.exe', 'cmd.exe', 'conhost.exe'):
                        continue  # the check's own helpers
                    memory = process.memory_info()
                except psutil.Error:
                    continue
                total['private'] += memory.private
                total['resident'] += memory.rss
                total['processes'] += 1
            if total['processes']:
                seen.update(total)
    threading.Thread(target=watch, daemon=True).start()
    params = CHECK_NODE['params']
    code = rig.main(['--scenario', str(scenario), '--out', str(out), '--app', str(tree), '--boot-seconds', str(params['boot_seconds']),
                     '--probe-seconds', str(params['probe_seconds']), '--step-seconds', str(params['step_seconds'])])
    over.set()
    report = json.loads((out / 'report.json').read_text(encoding='utf-8'))
    steps = json.loads((out / 'steps.json').read_text(encoding='utf-8')) if (out / 'steps.json').is_file() else []
    shown = (steps[0].get('got') or {}).get('shown_at_ms') if steps else None
    Path(str(out) + '.json').write_text(json.dumps({
        'pass': code == 0 and bool(shown), 'window': 'ArchHub' in report.get('app_windows_on_desktop', []),
        'sign_in_seconds': round((shown - first['ms']) / 1000, 2) if shown else None,
        'memory_after_60s_private_mb': round(seen.get('private', 0) / 1e6), 'memory_after_60s_resident_mb': round(seen.get('resident', 0) / 1e6),
        'processes': seen.get('processes', 0)}), encoding='utf-8')
    return 0


CHILDREN = """
import sys, subprocess; from pathlib import Path
root = sys.argv[1]
code = 'import sys; sys.path.insert(0, sys.argv[1]); import nodelang.workspace_root as m; print(type(m.__loader__).__name__)'
first = subprocess.run([sys.executable, '-E', '-s', '-B', '-c', code, root], capture_output=True, text=True).stdout.strip()
sys.path.insert(0, root)
from nodelang.hidden_children import install; install()
second = subprocess.run([sys.executable, '-E', '-s', '-B', '-c', code, root], capture_output=True, text=True).stdout.strip()
third = subprocess.run([sys.executable, '-E', '-s', '-B', '-m', 'nodelang.workspace_root'], cwd=root, capture_output=True).returncode
print('ok' if (first, second, third) == ('BodyLoader', 'BodyLoader', 0) else 'no')
"""


def children(root, python):
    """Python child processes load ArchHub's modules from the body too."""
    done = subprocess.run([str(python), '-E', '-s', '-B', '-c', CHILDREN, str(root)], capture_output=True, text=True, timeout=CHECK_NODE['params']['child_seconds'])
    return done.stdout.strip() == 'ok'


def product(root):
    """What an update may change and undo must restore: every file but Setup's own records."""
    return {path.relative_to(root).as_posix(): digest(path) for path in root.rglob('*')
            if path.is_file() and '.setup-recovery' not in path.parts and '__pycache__' not in path.parts and path.name != 'installed-source-state.json'}


def setup(tree, manifest, root, build, environment):
    """Setup's own steps (ArchHub.iss): prepare, copy, prune. True when Setup would call it installed."""
    tool = [sys.executable, '-E', '-s', '-B']
    script = tree / 'nodelang/host_addin_retarget.py'
    if subprocess.run([*tool, script, '--prepare', root, manifest, digest(manifest), build], env=environment, capture_output=True).returncode:
        return False
    shutil.copyfile(manifest, root / 'source-manifest.tsv')
    shutil.copytree(tree, root, dirs_exist_ok=True, ignore=lambda folder, names: [
        name for name in names if name in ('.venv', '__pycache__') or name == 'BUILD_ID' and Path(folder) == tree])
    if subprocess.run([*tool, root / 'nodelang/host_addin_retarget.py', '--prune', root, digest(manifest)], env=environment, capture_output=True).returncode:
        return False
    time.sleep(CHECK_NODE['params']['settle_seconds'])
    (root / 'BUILD_ID').write_text(build, encoding='ascii')
    return True


def undo(root, build, environment):
    return subprocess.run([sys.executable, '-E', '-s', '-B', root / 'nodelang/host_addin_retarget.py', '--restore-transaction', root, build],
                          env=environment, capture_output=True).returncode == 0


def finish(root, build, environment):
    subprocess.run([sys.executable, '-E', '-s', '-B', root / 'nodelang/host_addin_retarget.py', '--finish-setup', root, build],
                   env=environment, capture_output=True, check=True)


def versions(work):
    """Loose install -> body version 1 -> version 2 -> back; then a damaged version 3 that Setup must refuse."""
    local = work / 'local'
    root = local / 'ArchHub'
    root.mkdir(parents=True)
    environment = {**os.environ, 'LOCALAPPDATA': str(local), 'APPDATA': str(local / 'roaming'), 'USERPROFILE': str(local / 'user')}
    result = {'loose_installed': setup(work / 'normal', work / 'normal.tsv', root, 'version-0', environment)}
    finish(root, 'version-0', environment)
    learned = root / 'learned/what-it-learned'  # stands in for the learned file: any file Setup's manifest does not name
    learned.parent.mkdir()
    learned.write_bytes(b'learned by version 0')
    before = product(root)
    result['update_to_body'] = setup(work / 'body', work / 'body-1.tsv', root, 'version-1', environment) and (root / 'archhub.body').is_file()
    result['no_old_copies_left'] = not (root / 'nodelang/workspace_root.py').exists()
    result['files_before'], result['files_after'] = len(before), len(product(root))
    result['undo_to_loose_exact'] = undo(root, 'version-1', environment) and product(root) == before
    finish(root, 'version-0', environment)
    setup(work / 'body', work / 'body-1.tsv', root, 'version-1', environment)
    finish(root, 'version-1', environment)
    learned.write_bytes(b'learned by version 1')
    one = product(root)
    result['update_body_to_body'] = setup(work / 'body-new', work / 'body-new.tsv', root, 'version-2', environment)
    result['learned_kept_forward'] = learned.read_bytes() == b'learned by version 1'
    result['back_to_version_1_exact'] = undo(root, 'version-2', environment) and product(root) == one
    result['learned_kept_back'] = learned.read_bytes() == b'learned by version 1'
    finish(root, 'version-1', environment)
    # A damaged body: Setup refuses the version and puts the one before back.
    spoiled = work / 'body-new/archhub.body'
    data = bytearray(spoiled.read_bytes())
    data[len(data) // 2] ^= 0xFF
    spoiled.write_bytes(data)
    result['damaged_update_refused'] = not setup(work / 'body-new', work / 'body-new.tsv', root, 'version-3', environment)
    result['version_1_back_after_damage'] = undo(root, 'version-3', environment) and product(root) == one
    result['version_1_runs_after_damage'] = children(root, work / 'body/.venv/Scripts/python.exe')
    return result


def damaged_start(work):
    """The installed body is damaged later: a clear message, and the safety hook still answers."""
    import ctypes
    tree = work / 'body-new'  # versions() has spoiled its body
    rig, _ = load_rig()
    profile = work / 'damaged-profile'
    environment = rig.isolated_env(dict(os.environ), profile)
    said = subprocess.run([str(tree / '.venv/Scripts/python.exe'), '-E', '-s', '-B', '-c',
                           'import sys; sys.path.insert(0, sys.argv[1]); from nodelang.body import damage; print(bool(damage(sys.argv[1])))', str(tree)],
                          capture_output=True, text=True, env=environment, timeout=CHECK_NODE['params']['answer_seconds']).stdout.strip() == 'True'
    event = json.dumps({'hook_event_name': 'PreToolUse', 'tool_name': 'Read', 'tool_input': {'file_path': str(profile / 'a.txt')},
                        'session_id': 'check', 'cwd': str(profile)})
    answer = subprocess.run([str(tree / '.venv/Scripts/python.exe'), '-E', '-s', '-B', str(tree / 'nodelang/hook_decision.py'), '--vendor', 'claude'],
                            input=event, capture_output=True, text=True, env=environment, timeout=CHECK_NODE['params']['answer_seconds'])
    job = rig.RunJob()
    desktop = rig.HiddenDesktop(job)
    shown = False
    try:
        desktop.spawn('"%s" -E -s "%s"' % (tree / '.venv/Scripts/pythonw.exe', tree / 'nodelang/launcher.py'), env=environment, cwd=str(profile))
        until = time.monotonic() + 60
        while not shown and time.monotonic() < until:
            for _, title, handle in desktop.windows(with_handles=True):
                kind = ctypes.create_unicode_buffer(64)
                desktop.u32.GetClassNameW(ctypes.c_void_p(handle), kind, 64)
                shown = shown or title == 'ArchHub' and kind.value == '#32770'  # a Windows message box
            time.sleep(CHECK_NODE['params']['look_seconds'])
    finally:
        job.close()
        desktop.close()
    return {'damage_found': said, 'message_shown': shown, 'safety_hook_still_answers': answer.returncode == 0 and answer.stdout.strip() == '{}'}


def before(work):
    """The normal install with the two files that changed how ArchHub opens as they were before the body came in."""
    nodelang = '11.ARCHHUB-APP/01.APP/nodelang/'
    came_in = run('git', 'git', '-C', REPO, 'log', '--diff-filter=A', '--format=%H', '--', nodelang + 'body.py').split()
    if not came_in:
        raise Failed('the commit that added the body is not in this checkout')
    shutil.copytree(work / 'normal', work / 'before')
    for name in ('brain_files.py', 'nograph_launcher.py'):
        old = subprocess.run(['git', '-C', str(REPO), 'show', '%s^:%s' % (came_in[-1], nodelang + name)], capture_output=True)
        if old.returncode:
            raise Failed('the files before the body are not in this checkout')
        if old.stdout == (work / 'before/nodelang' / name).read_bytes().replace(b'\r\n', b'\n'):
            raise Failed('a file is the same before and after: ' + name)
        (work / 'before/nodelang' / name).write_bytes(old.stdout)


def check(work, runs):
    result = {'pass': False, 'python': sys.version.split()[0], 'commit': run('git', 'git', '-C', REPO, 'rev-parse', 'HEAD').strip()}
    source, build = work / 'source', 'body-check-' + result['commit'][:12]
    result['source_files'] = stage(source)
    clock = time.monotonic()
    node = shutil.which('node')
    environment = {**os.environ, 'ARCHHUB_NODE_MODULES': str(APP / 'node_modules')}
    run('Studio compile', node, '--max-old-space-size=256', source / 'packaging/compile_studio.cjs', cwd=source, env=environment)
    (work / 'hosts').mkdir()
    manifests = [work / 'normal.tsv', work / 'body-1.tsv', work / 'body-2.tsv']
    for manifest in manifests:
        run('manifest', sys.executable, '-B', source / 'nodelang/host_addin_retarget.py', '--manifest', source, work / 'hosts', manifest)
    stamp = run('git', 'git', '-C', REPO, 'show', '-s', '--format=%ct', 'HEAD').strip()
    for turn in ('body-1', 'body-2'):
        run('body build', sys.executable, '-I', '-B', source / 'packaging/pack_body.py', '--manifest', work / (turn + '.tsv'),
            '--source', source, '--tracked', work / 'tracked.txt', '--build', build, '--time', stamp, '--out', work / turn)
    result['build_seconds'] = round(time.monotonic() - clock, 1)
    body = work / 'body-1/archhub.body'
    result['same_bytes_twice'] = digest(body) == digest(work / 'body-2/archhub.body')
    listed = json.loads((work / 'body-1/archhub.body.files.json').read_text(encoding='utf-8'))
    inside = [row for row in listed['files'] if row['in'] == 'body']
    result.update(body_bytes=body.stat().st_size, body_sha256=listed['body_sha256'], files_in_body=len(inside),
                  files_in_body_bytes=sum((source / row['path']).stat().st_size for row in inside))
    packages = work / 'packages'
    run('packages', sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check', '--only-binary=:all:', '--target', packages,
        '-r', source / 'requirements.txt')
    install(source, work / 'normal', source / 'nodelang', packages, build)
    install(source, work / 'body', work / 'body-1/folder/nodelang', packages, build)
    shutil.copyfile(body, work / 'body/archhub.body')
    shutil.copyfile(work / 'body-1.tsv', work / 'body/source-manifest.tsv')
    # A second version for the swap: the same files under another build name give another body.
    shutil.copyfile(work / 'normal.tsv', work / 'body-new.tsv')
    run('second version', sys.executable, '-I', '-B', source / 'packaging/pack_body.py', '--manifest', work / 'body-new.tsv',
        '--source', source, '--tracked', work / 'tracked.txt', '--build', build + '-2', '--time', stamp, '--out', work / 'body-3')
    install(source, work / 'body-new', work / 'body-3/folder/nodelang', packages, build + '-2')
    shutil.copyfile(work / 'body-3/archhub.body', work / 'body-new/archhub.body')
    shutil.copyfile(work / 'body-new.tsv', work / 'body-new/source-manifest.tsv')
    before(work)
    kinds = ('before', 'normal', 'body')
    starts = {kind: [] for kind in kinds}
    for turn in range(runs):
        for kind in kinds[turn % len(kinds):] + kinds[:turn % len(kinds)]:  # each copy is once first, once second, once last
            starts[kind].append(start_once(work / kind, work / ('start-%s-%d' % (kind, turn))))
            print('%s start %d: %s' % (kind, turn + 1, starts[kind][-1]), flush=True)
    for kind, rows in starts.items():
        size = [path.stat().st_size for path in (work / kind).rglob('*') if path.is_file() and '.venv' not in path.parts and '__pycache__' not in path.parts]
        good = [row for row in rows if row['pass']]
        result[kind] = {'starts': rows, 'passed': len(good), 'product_files': len(size), 'product_bytes': sum(size)}
        for name in ('sign_in_seconds', 'memory_after_60s_private_mb', 'memory_after_60s_resident_mb'):
            result[kind][name] = statistics.median(row[name] for row in good) if good else None
    result['cases'] = {'child_processes_start_from_body': children(work / 'body', work / 'body/.venv/Scripts/python.exe'), **versions(work), **damaged_start(work)}
    for name, value in result['cases'].items():
        print('%s: %s' % (name, value if type(value) is int else 'pass' if value else 'FAIL'), flush=True)
    result['pass'] = result['same_bytes_twice'] and all(result['cases'].values()) and all(result[kind]['passed'] == runs for kind in starts)
    return result


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ['--start']:
        return start_child(Path(argv[1]), Path(argv[2]))
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--work', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--runs', type=int, default=STARTS)
    args = parser.parse_args(argv)
    args.work.mkdir(parents=True, exist_ok=True)
    if any(args.work.iterdir()):
        parser.error('--work must be empty')
    try:
        result = check(args.work.resolve(), args.runs)
    except Failed as reason:
        result = {'pass': False, 'reason': str(reason)}
    except Exception as error:  # noqa: BLE001 - the log is public: the kind of error and its line, no paths
        last = error.__traceback__
        while last.tb_next:
            last = last.tb_next
        result = {'pass': False, 'reason': '%s at line %d' % (type(error).__name__, last.tb_lineno)}
    args.out.write_text(json.dumps(result, indent=1) + '\n', encoding='utf-8')
    print(json.dumps({name: value for name, value in result.items() if name not in ('before', 'normal', 'body')}))
    print('PASS' if result['pass'] else 'FAIL')
    return 0 if result['pass'] else 1


if __name__ == '__main__':
    sys.exit(main())
