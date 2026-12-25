"""Connector archives are sourced from the release wheelhouse, never the build host's site."""
import importlib.metadata
import json
import os
from pathlib import Path
import re
import shutil
import site
import subprocess
import sys
import zipfile

import pytest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '03.TOOLS/packaging'))
import pack_runtime  # noqa: E402


def test_pack_site_imports_implicit_namespace_subpackages(tmp_path):
    package = tmp_path / 'site' / 'namespace_fixture'
    nested = package / 'namespace' / 'nested'
    regular = package / 'regular'
    nested.mkdir(parents=True)
    regular.mkdir()
    (package / '__init__.py').write_text('', encoding='utf-8')
    (regular / '__init__.py').write_text('', encoding='utf-8')
    (regular / 'module.py').write_text('VALUE = 7', encoding='utf-8')
    (nested / 'module.py').write_text('VALUE = 42', encoding='utf-8')
    (nested / 'data.json').write_text('{"value": 42}', encoding='utf-8')
    archive_path = tmp_path / 'site.zip'
    assert pack_runtime.pack_site(package.parent, archive_path) == ['namespace_fixture']
    probe = '''
import sys
sys.path[:] = [sys.argv[1]]
from namespace_fixture.namespace.nested.module import VALUE
from namespace_fixture.regular.module import VALUE as regular
assert (VALUE, regular) == (42, 7)
print('namespace import PASS')
'''
    run = subprocess.run([sys.executable, '-I', '-B', '-c', probe, str(archive_path)],
                         capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stdout + run.stderr
    with zipfile.ZipFile(archive_path) as archive:
        names = archive.namelist()
        assert len(names) == len(set(names))
        assert 'namespace_fixture/regular/module.pyc' in names
        assert 'namespace_fixture/regular/module.py' not in names
        assert archive.read('namespace_fixture/namespace/nested/data.json') == b'{"value": 42}'


def test_filesystem_data_package_stays_plain(tmp_path):
    package = tmp_path / 'site/pypdfium2'
    package.mkdir(parents=True)
    (package / '__init__.py').write_text(
        'from pathlib import Path\nVERSION = Path(__file__).with_name("version.json").read_text()\n',
        encoding='utf-8')
    (package / 'version.json').write_text('{"version": "fixture"}', encoding='utf-8')
    archive = tmp_path / 'site.zip'
    packed = pack_runtime.pack_site(package.parent, archive)
    with zipfile.ZipFile(archive) as contents:
        assert not any(name.startswith('pypdfium2/') for name in contents.namelist())
    assert 'pypdfium2' not in packed
    probe = 'import sys; sys.path[:0] = sys.argv[1:]; import pypdfium2; assert "fixture" in pypdfium2.VERSION'
    subprocess.run([sys.executable, '-I', '-B', '-c', probe, str(archive), str(package.parent)], check=True)


def test_top_level_namespace_packages_import_from_zip(tmp_path):
    site_dir = tmp_path / 'site'
    for name in ('jaraco/functools', 'opentelemetry/trace'):
        package = site_dir / name
        package.mkdir(parents=True)
        (package / '__init__.py').write_text('VALUE = "packed"\n', encoding='utf-8')
    (site_dir / 'opentelemetry/version.py').write_text('VALUE = "packed"\n', encoding='utf-8')
    archive = tmp_path / 'site.zip'
    packed = pack_runtime.pack_site(site_dir, archive)
    assert packed == ['jaraco', 'opentelemetry']
    with zipfile.ZipFile(archive) as contents:
        assert {'jaraco/', 'opentelemetry/', 'jaraco/functools/', 'opentelemetry/trace/'} <= set(contents.namelist())
    probe = '''
import sys
sys.path[:] = [sys.argv[1]]
import jaraco.functools, opentelemetry.trace, opentelemetry.version
assert jaraco.functools.VALUE == opentelemetry.trace.VALUE == opentelemetry.version.VALUE == 'packed'
assert all(str(module.__file__).startswith(sys.argv[1]) for module in
           (jaraco.functools, opentelemetry.trace, opentelemetry.version))
'''
    subprocess.run([sys.executable, '-I', '-B', '-c', probe, str(archive)], check=True)


def test_release_packs_with_the_python_version_setup_supplies():
    yaml = pytest.importorskip('yaml')
    installer = (ROOT / '../15.RELEASES/installer/ArchHub.iss').read_text(encoding='utf-8')
    version = re.search(r"PythonFile = 'python-([\d.]+)-amd64.exe'", installer)[1]
    # The release workflow lives at the repository root, beside 15.RELEASES (one level above ROOT).
    workflow = yaml.safe_load((ROOT / '../.github/workflows/release.yml').read_text(encoding='utf-8'))
    steps = {step.get('id'): step for step in workflow['jobs']['build']['steps']}
    assert steps['runtime_python']['with']['python-version'] == version
    assert steps['runtime_python']['with']['update-environment'] is False
    assert steps['runtime_python'].get('if') == steps['installer'].get('if')  # both run whenever the job does
    assert 'steps.runtime_python.outputs.python-path' in steps['installer']['env']['RUNTIME_PYTHON_PATH']
    assert '-RuntimePythonPath $env:RUNTIME_PYTHON_PATH' in steps['installer']['run']


def test_wheelhouse_packing_excludes_host_packages_and_preserves_connector_import(tmp_path, monkeypatch):
    pytest.importorskip('mcp')
    pytest.importorskip('pip')
    # The isolated connector probe sees the interpreter's site-packages, never the user site.
    distribution = next(iter(importlib.metadata.distributions(name='mcp', path=site.getsitepackages())), None)
    if distribution is None:
        pytest.skip('mcp is not installed in the interpreter site-packages')
    wheelhouse = tmp_path / 'wheelhouse'
    wheelhouse.mkdir()
    # Repackage the test environment's real MCP Python files as an offline wheel fixture.
    metadata = f'mcp-{distribution.version}.dist-info'
    with zipfile.ZipFile(wheelhouse / f'mcp-{distribution.version}-py3-none-any.whl', 'w') as wheel:
        for file in distribution.files:
            name = file.as_posix()
            if (name.startswith(('mcp/', metadata + '/')) and '__pycache__' not in file.parts
                    and file.name != 'RECORD' and distribution.locate_file(file).is_file()):
                wheel.write(distribution.locate_file(file), name)
        wheel.writestr(metadata + '/RECORD', '')

    host_site = tmp_path / 'host' / 'site-packages'
    host_site.mkdir(parents=True)
    (host_site / 'host_only_fixture.py').write_text('ORIGIN = "host"', encoding='utf-8')
    monkeypatch.setattr(site, 'getsitepackages', lambda: [str(host_site)])
    monkeypatch.setenv('PYTHONPATH', str(host_site))
    monkeypatch.setenv('PIP_TARGET', str(host_site))
    monkeypatch.setattr(pack_runtime, 'pack_stdlib', lambda output: zipfile.ZipFile(output, 'w').close())
    assert pack_runtime.main(['--out', str(tmp_path / 'legacy'), '--site-packages', str(host_site)]) == 0
    with zipfile.ZipFile(tmp_path / 'legacy/site.zip') as archive:
        assert 'host_only_fixture.pyc' in archive.namelist()

    app = tmp_path / 'app'
    package = app / 'nodelang'
    package.mkdir(parents=True)
    source = ROOT / '01.APP/nodelang'
    shutil.copyfile(source / '__init__.py', package / '__init__.py')
    packed = app / 'packed'
    assert pack_runtime.main(['--out', str(packed), '--wheelhouse', str(wheelhouse)]) == 0
    stamp = packed / 'stamp.json'
    metadata = json.loads(stamp.read_text(encoding='utf-8'))
    assert metadata['packages'] == ['mcp']
    assert metadata['hexversion'] == sys.hexversion
    # The packed MCP is the installed environment's MCP (Setup installs this same wheelhouse).
    assert metadata['versions']['mcp'] == distribution.version
    with zipfile.ZipFile(packed / 'site.zip') as archive:
        assert 'host_only_fixture.pyc' not in archive.namelist()
    assert not (host_site / 'mcp').exists()
    probe = '''
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
if len(sys.argv) > 4:
    import site
    real = site.getsitepackages
    site.getsitepackages = lambda: [sys.argv[4], *real()]
import nodelang
nodelang.__path__.append(sys.argv[2])
from nodelang.native_agent_mcp import FastMCP
from mcp.server import fastmcp
assert FastMCP is fastmcp.FastMCP
archive = Path(sys.argv[1], 'packed/site.zip')
assert (archive in Path(fastmcp.__file__).parents) == (sys.argv[3] == 'packed'), fastmcp.__file__
assert (str(archive) in sys.path) == (sys.argv[3] == 'packed')
'''
    command = [sys.executable, '-I', '-B', '-c', probe, str(app), str(source)]
    env = {**os.environ, 'ARCHHUB_COORDINATION_VENDOR': 'fixture'}
    subprocess.run([*command, 'packed'], check=True, env=env)
    # A stale second MCP dist-info in the environment is a mismatch too.
    stale = tmp_path / 'stale-site'
    (stale / 'mcp-0.0.1.dist-info').mkdir(parents=True)
    subprocess.run([*command, 'disk', str(stale)], check=True, env=env)
    # A site.zip whose MCP differs from the interpreter's installed MCP is never used.
    stamp.write_text(json.dumps({**metadata, 'versions': {'mcp': '0.0.0'}}), encoding='utf-8')
    subprocess.run([*command, 'disk'], check=True, env=env)
    stamp.write_text(json.dumps({key: value for key, value in metadata.items() if key != 'versions'}), encoding='utf-8')
    subprocess.run([*command, 'disk'], check=True, env=env)
    stamp.write_text(json.dumps({**metadata, 'hexversion': sys.hexversion ^ 0x100}), encoding='utf-8')
    subprocess.run([*command, 'disk'], check=True, env=env)


def test_setup_pins_the_environment_to_the_packed_versions(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / '01.APP'))
    import colleague_setup
    wheelhouse = tmp_path / 'wheelhouse'
    wheelhouse.mkdir()
    # An updated install keeps the previous build's wheels beside the new ones.
    for name in ('mcp-1.27.0-py3-none-any.whl', 'mcp-1.30.0-py3-none-any.whl',
                 'pydantic_core-2.46.3-cp314-cp314-win_amd64.whl', 'pydantic_core-2.46.5-cp314-cp314-win_amd64.whl'):
        (wheelhouse / name).write_bytes(b'')
    calls = []

    def run(command, env=None):
        constraints = command[command.index('-c') + 1] if '-c' in command else None
        calls.append((command, constraints and Path(constraints).read_text(encoding='utf-8')))
        return subprocess.CompletedProcess(command, 0)
    monkeypatch.setattr(colleague_setup.subprocess, 'run', run)
    requirements = tmp_path / 'requirements.txt'
    # No stamp (a build without the packed runtime): the plain offline install, unpinned.
    assert colleague_setup.install_requirements(tmp_path, requirements).returncode == 0
    assert '--no-index' in calls[-1][0] and calls[-1][1] is None
    (tmp_path / 'packed').mkdir()
    # A damaged stamp falls back to the plain offline install, never a crash.
    (tmp_path / 'packed/stamp.json').write_text(json.dumps({'versions': ['mcp']}), encoding='utf-8')
    assert colleague_setup.install_requirements(tmp_path, requirements).returncode == 0
    assert calls[-1][1] is None
    (tmp_path / 'packed/stamp.json').write_text(json.dumps(
        {'versions': {'pydantic_core': '2.46.5', 'mcp': '1.30.0'}}), encoding='utf-8')
    assert colleague_setup.install_requirements(tmp_path, requirements).returncode == 0
    assert '--no-index' in calls[-1][0]
    assert calls[-1][1] == 'mcp==1.30.0\npydantic_core==2.46.5\n'


BROWSE_PROBE = r'''
import functools, http.server, sys, threading
sys.path[0:0] = [sys.argv[1], sys.argv[2]]
from nodelang import agent_parity_tools
from nodelang.computer_tools import browse_page
handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=sys.argv[3])
server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
agent_parity_tools._public_address = lambda host: '127.0.0.1' if host == 'fixture.test' else ''
out, _ = browse_page({'url': 'http://fixture.test:%d/page.html' % server.server_address[1]})
assert out['out']['ok'] is True, out['out']
assert 'Door schedule' in out['text'], out
print('browsed')
'''


def test_a_connector_browses_a_local_page_with_the_packed_runtime(tmp_path):
    """Installed b0fad45: browse_read failed 'This installation of Playwright does not include Node.js', because
    site.zip carried playwright/driver/node.exe and cli.js, which no process can run from inside a zip."""
    playwright = pytest.importorskip('playwright')
    real = Path(playwright.__file__).parent
    if not (real / 'driver' / 'node.exe').is_file():
        pytest.skip('this interpreter has no Playwright driver')
    site_dir = tmp_path / 'site'
    shutil.copytree(real, site_dir / 'playwright', ignore=shutil.ignore_patterns('__pycache__', 'node.exe'))
    (site_dir / 'playwright' / 'driver' / 'node.exe').write_bytes(b'MZ')  # stands in for the 100 MB driver
    packed = tmp_path / 'site.zip'
    pack_runtime.pack_site(site_dir, packed)
    pages = tmp_path / 'pages'
    pages.mkdir()
    (pages / 'page.html').write_text('<!doctype html><title>Fixture</title><h1>Door schedule</h1>', encoding='utf-8')
    import tempfile
    # A short temp profile: Chromium's mkdtemp fails ENAMETOOLONG under the deep test-isolation folder.
    with tempfile.TemporaryDirectory(prefix='ahb-browse-', dir=os.path.join(os.environ['SystemRoot'], 'Temp'),
                                     ignore_cleanup_errors=True) as profile:
        env = {**os.environ, 'LOCALAPPDATA': profile, 'USERPROFILE': profile, 'TEMP': profile, 'TMP': profile}
        env.pop('PLAYWRIGHT_NODEJS_PATH', None)
        run = subprocess.run([sys.executable, '-I', '-B', '-c', BROWSE_PROBE, str(packed), str(ROOT / '01.APP'),
                              str(pages)], env=env, capture_output=True, text=True, timeout=180,
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    assert run.returncode == 0 and 'browsed' in run.stdout, run.stdout[-1500:] + run.stderr[-1500:]
