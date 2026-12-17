"""Pack the connector's pure-Python runtime as two zips read by zipimport (as zipapp, PyInstaller
and Python's own embeddable distribution do with python3XY.zip).

Every connector start used to open and stat hundreds of files (the MCP SDK, pydantic, jsonschema,
httpx, anyio... and the standard library). On a machine where each file access costs milliseconds
that alone took 2.8-4.3 s; from two zips it takes about 1.1 s. Native extension modules (.pyd) stay
files on the normal path; package data files (JSON schemas, certificates) travel inside the zip.

    python pack_runtime.py --out <app>/packed --wheelhouse <release>/wheelhouse
writes site.zip, stdlib.zip and stamp.json (the interpreter they were built for). nodelang adds
them to sys.path only in a connector process and only when the stamp matches the interpreter.
"""
from __future__ import annotations

import argparse
import json
import os
import site
import subprocess
import sys
import sysconfig
import tempfile
import zipfile
from pathlib import Path

PACK_NODE = {'id': 'runtime.pack', 'params': {'stdlib_skip': ['site-packages', 'test', 'idlelib', 'tkinter',
                                                              'turtledemo', 'ensurepip', '__pycache__']}}

# These pure-Python packages open data relative to __file__, so zipimport cannot serve them.
# Setup installs them as plain files from the same wheelhouse, just like native packages.
FILESYSTEM_PACKAGES = frozenset({'pypdfium2'})


def _native(folder):
    # A package carrying a program (Playwright's driver/node.exe + cli.js) must stay files: no process runs from a zip.
    return any(any(folder.rglob(pattern)) for pattern in ('*.pyd', '*.so', '*.exe', '*.dll'))


def pack_site(site_packages, out):
    written = []
    with zipfile.PyZipFile(out, 'w') as archive:
        for entry in sorted(Path(site_packages).iterdir()):
            if entry.name.endswith(('.dist-info', '.egg-info')) or entry.name.startswith(('__pycache__', '_distutils')):
                continue
            if (entry.is_dir() and entry.name not in FILESYSTEM_PACKAGES and not _native(entry)
                    and any(entry.rglob('*.py'))):
                if (entry / '__init__.py').exists():
                    archive.writepy(str(entry))
                for data in entry.rglob('*'):
                    # writepy skips implicit namespace directories; zipimport needs their directory entries too.
                    relative = data.relative_to(site_packages)
                    if data.is_file() and data.suffix == '.py' and '__pycache__' not in data.parts:
                        if relative.as_posix() not in archive.NameToInfo and relative.with_suffix('.pyc').as_posix() not in archive.NameToInfo:
                            for parent in reversed(relative.parents):
                                directory = parent.as_posix() + '/'
                                if parent != Path('.') and directory not in archive.NameToInfo:
                                    archive.write(Path(site_packages) / parent, directory)
                            archive.write(data, relative.as_posix())
                    if data.is_file() and data.suffix not in ('.py', '.pyc') and '__pycache__' not in data.parts:
                        archive.write(data, data.relative_to(site_packages).as_posix())
                written.append(entry.name)
            elif entry.is_file() and entry.suffix == '.py':
                archive.writepy(str(entry))
                written.append(entry.name)
    return written


def versions(site_packages):
    # Keyed as pip names dist-info folders; nodelang requires each one in the interpreter before it trusts site.zip.
    return dict(entry.name[:-len('.dist-info')].lower().split('-', 1)
                for entry in sorted(Path(site_packages).glob('*-*.dist-info')))


def pack_wheelhouse(wheelhouse, out):
    wheels = sorted(str(wheel.resolve()) for wheel in Path(wheelhouse).glob('*.whl') if wheel.is_file())
    if not wheels:
        raise ValueError('No wheels to pack from the desktop wheelhouse.')
    with tempfile.TemporaryDirectory(prefix='archhub-pack-site-') as target:
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith('PIP_')}
        env['PIP_CONFIG_FILE'] = os.devnull
        command = [sys.executable, '-I', '-B', '-m', 'pip', 'install',
                   '--disable-pip-version-check', '--no-index', '--no-deps', '--no-compile',
                   '--ignore-installed', '--target', target]
        subprocess.run([*command, *wheels], env=env, check=True)
        return pack_site(Path(target), out), versions(target)


def pack_stdlib(out):
    library = Path(sysconfig.get_paths()['stdlib'])
    skip = set(PACK_NODE['params']['stdlib_skip'])
    with zipfile.PyZipFile(out, 'w') as archive:
        for entry in sorted(library.iterdir()):
            if entry.name in skip:
                continue
            if (entry.is_dir() and (entry / '__init__.py').exists()) or entry.suffix == '.py':
                archive.writepy(str(entry))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--out', required=True)
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--site-packages')
    source.add_argument('--wheelhouse', type=Path)
    args = parser.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if args.wheelhouse:
        packed, packed_versions = pack_wheelhouse(args.wheelhouse, out / 'site.zip')
    else:
        site_packages = args.site_packages or next(p for p in site.getsitepackages() if p.endswith('site-packages'))
        packed = pack_site(Path(site_packages), out / 'site.zip')
        packed_versions = versions(site_packages)
    pack_stdlib(out / 'stdlib.zip')
    (out / 'stamp.json').write_text(json.dumps({'python': sys.version, 'hexversion': sys.hexversion,
                                                'packages': packed, 'versions': packed_versions}, indent=1), encoding='utf-8')
    print('packed %d site entries and the standard library into %s' % (len(packed), out))
    return 0


if __name__ == '__main__':
    sys.exit(main())
