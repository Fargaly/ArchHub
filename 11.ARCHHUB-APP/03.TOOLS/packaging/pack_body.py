"""Pack ArchHub's own installed files into one body file (nodelang/body.py reads it; nothing is unpacked).

    python pack_body.py --manifest installed-source-manifest.tsv --source <staged source> --tracked <list> --build <BUILD_ID> --time <unix> --out <folder>

Input is the installer's own manifest, the staged tree it copies and the list of files that came from git: any other
file stops the build, except what the build itself generates. Each one goes to one place only: into archhub.body, or it
stays a real file because Windows, Node, PowerShell, a CAD program or the updater opens it itself.
Writes archhub.body, archhub.body.files.json (every file, where it lives, its SHA-256) and folder/ (the files that
stay real), and changes the manifest to what is then installed: the real files and archhub.body.
The same inputs give the same bytes. --verify reads the body back and compares every file.
"""
import argparse
import ast
import hashlib
import importlib.util
import json
import marshal
import re
import sys
from importlib.util import resolve_name
from pathlib import Path
from compression import zstd

PACK_BODY_NODE = {'id': 'body.pack', 'params': {
    'areas': ['nodelang/'], 'block_bytes': 256 * 1024, 'level': 19,
    # Read by Python only. Any other kind is opened by Windows, Qt, Node or PowerShell and stays a real file.
    'kinds': ['.py', '.js', '.jsx', '.css', '.html', '.json', '.txt', '.md', ''],
    # Started by path, or checked and replaced by Setup and the updater before the body is open.
    'real': ['nodelang/__init__.py', 'nodelang/body.py', 'nodelang/launcher.py', 'nodelang/hook_decision.py',
             'nodelang/native_stop_hook.py', 'nodelang/native_agent_mcp.py', 'nodelang/mcp_supervisor.py',
             'nodelang/quiet_update.py', 'nodelang/application_update.py', 'nodelang/host_addin_retarget.py',
             'nodelang/hotfix_security.py', 'nodelang/hotfix-trust.json', 'nodelang/legacy_cleanup_identities.json',
             # Listed data that Setup's cleanup never removes: one missing from the list stops the whole cleanup.
             'nodelang/data/baboom/persona.json',
             # The safety hook reads it while it loads.
             'nodelang/data/revit_read_members.txt',
             # BABOOM's approval card hands these to its web view as file: links (baboom_approval_html).
             'nodelang/studio/style.css', 'nodelang/studio/vendor/react.js', 'nodelang/studio/vendor/react-dom.js',
             'nodelang/studio/compiled/tokens.js', 'nodelang/studio/compiled/ds-index.js', 'nodelang/studio/compiled/api.js',
             'nodelang/studio/compiled/icons.js', 'nodelang/studio/compiled/ui.js'],
    # Baked by the release build (command_registry.bake_catalogue); the Studio compiler lists its own output.
    'generated': ['nodelang/agent-commands.json', 'nodelang/studio/compiled/manifest.json'],
    'real_folders': ['nodelang/studio/ds/', 'nodelang/studio/fonts/', 'nodelang/workshop/']}}


def started_by_path(sources):
    """Python files that other code names as a file ('meeting_voice.py', pdftoppm.__file__): run or loaded by path, so they stay real.
    Names with a folder ('nodelang/x.py') are the updater's and the gate's lists; the ones it opens are in 'real'."""
    named = set()
    for text in sources.values():
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.endswith('.py') and '/' not in node.value:
                named.add(node.value)
            elif isinstance(node, ast.Attribute) and node.attr == '__file__' and isinstance(node.value, ast.Name):
                named.add(node.value.id + '.py')
    return {name for name in sources if name.rpartition('/')[2] in named and not name.endswith('/__init__.py')}


def gate_files(sources):
    """The agents' safety hook must work with a damaged body: itself, all it imports, and what those need to load."""
    def imports(name, everywhere):
        found = set()

        def visit(node, at_load):
            for child in ast.iter_child_nodes(node):
                if at_load or everywhere:
                    if isinstance(child, ast.Import):
                        found.update(alias.name for alias in child.names)
                    elif isinstance(child, ast.ImportFrom):
                        base = resolve_name('.' * child.level + (child.module or ''), 'nodelang') if child.level else child.module or ''
                        found.update([base, *(base + '.' + alias.name for alias in child.names)])
                visit(child, at_load and not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)))
        visit(ast.parse(sources[name]), True)
        files = {module.replace('.', '/') + end for module in found for end in ('.py', '/__init__.py')}
        return files & sources.keys()
    kept, waiting = set(), []
    for entry in ('nodelang/hook_decision.py', 'nodelang/native_stop_hook.py'):
        waiting += [entry, *imports(entry, True)]
    while waiting:
        name = waiting.pop()
        if name not in kept:
            kept.add(name)
            waiting += imports(name, False)
    # Agent definitions are found by listing their folder, not by an import.
    return kept | {name for name in sources if name.startswith('nodelang/agent_runtime_defs/')}


def rows_of(manifest):
    lines = Path(manifest).read_text(encoding='utf-8').splitlines()
    if lines[:2] != ['ARCHHUB_INSTALLED_SOURCE_MANIFEST_V1', 'path\tsha256']:
        raise SystemExit('not an installed source manifest: ' + str(manifest))
    return dict(line.split('\t') for line in lines[2:])


def installed_files(rows, source):
    """The manifest leaves data files out (Setup never prunes them); the installer still places them: ArchHub.iss PayloadExcludes."""
    rows = dict(rows)
    for area in PACK_BODY_NODE['params']['areas']:
        for path in sorted((source / area).rglob('*')):
            name = path.relative_to(source).as_posix()
            if (path.is_file() and name not in rows and '__pycache__' not in path.parts
                    and not re.search(r'(?i)\.(pyc|pyo|sqlite3|db|key|pem)$|\.(sqlite3|db)-[^/]*$|/\.env(\.[^/]*)?$', name)):
                rows[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return rows


def refuse_untracked(rows, source, tracked):
    params = PACK_BODY_NODE['params']
    known = {*Path(tracked).read_text(encoding='utf-8-sig').splitlines(), *params['generated']}
    compiled = source / 'nodelang/studio/compiled/manifest.json'
    if compiled.is_file():
        listed = json.loads(compiled.read_text(encoding='utf-8'))
        known.update('nodelang/studio/compiled/' + row['output'] for row in listed['files'] + listed.get('vendor', []))
    stray = sorted(name for name in rows if name.startswith(tuple(params['areas'])) and name not in known)
    if stray:
        raise SystemExit('not in git and not made by the build: ' + ', '.join(stray))


def split(rows, source):
    params = PACK_BODY_NODE['params']
    mine = [name for name in rows if name.startswith(tuple(params['areas']))]
    data = {}
    for name in mine:
        data[name] = (source / name).read_bytes()
        if hashlib.sha256(data[name]).hexdigest() != rows[name]:
            raise SystemExit('changed after the manifest was written: ' + name)
    scripts = {name: value.decode('utf-8-sig') for name, value in data.items() if name.endswith('.py')}
    real = started_by_path(scripts) | gate_files(scripts) | set(params['real'])
    inside = {name: value for name, value in data.items() if name not in real
              and not name.startswith(tuple(params['real_folders'])) and Path(name).suffix.lower() in params['kinds']}
    return dict(sorted(inside.items())), sorted(set(mine) - inside.keys())


def bytecode(name, data):
    """Version 4+ marks shared objects by how often they are held at that moment; a reloaded copy is held the same way."""
    code = compile(data, name, 'exec', dont_inherit=True, optimize=0)
    for _ in range(2):
        code = marshal.loads(marshal.dumps(code))
    return marshal.dumps(code)


def pack(inside, build, time, out):
    size, level = PACK_BODY_NODE['params']['block_bytes'], PACK_BODY_NODE['params']['level']
    # Each block carries its own checksum: damage is an error, never other code.
    settings = {zstd.CompressionParameter.compression_level: level, zstd.CompressionParameter.checksum_flag: 1}
    blocks, files = [], {name: {'data': None} for name in inside}
    body = open(out, 'wb')
    body.write(bytes(24))

    def add_parts(parts):
        """parts: (file, field, bytes); each part lies whole in one block."""
        held, room = [], bytearray()

        def flush():
            if held:
                packed = zstd.compress(bytes(room), options=settings)
                for name, field, at, length in held:
                    files[name][field] = [len(blocks), at, length]
                blocks.append([body.tell(), len(packed)])
                body.write(packed)
                held.clear()
                room.clear()
        for name, field, value in parts:
            if room and len(room) + len(value) > size:
                flush()
            held.append((name, field, len(room), len(value)))
            room.extend(value)
        flush()
    compiled = ((name, 'code', bytecode(name, data)) for name, data in inside.items() if name.endswith('.py'))
    sources = ((name, 'data', data) for name, data in inside.items())
    add_parts(compiled)
    add_parts(sources)
    index = zstd.compress(json.dumps({'build': build, 'time': time, 'python': importlib.util.MAGIC_NUMBER.hex(),
                                      'blocks': blocks, 'files': files}, separators=(',', ':')).encode(), options=settings)
    at = body.tell()
    body.write(index)
    body.seek(0)
    body.write(b'ARCHBODY' + at.to_bytes(8, 'little') + len(index).to_bytes(8, 'little'))
    body.close()


def verify(path, inside, reader):
    spec = importlib.util.spec_from_file_location('archhub_body_reader', reader)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    body = module.Body(path)
    if {name.lower() for name in inside} != set(body.files):
        raise SystemExit('the body does not hold the files that were packed')
    for name, data in inside.items():
        if body.read(name.lower()) != data:
            raise SystemExit('the body gives back other bytes for ' + name)
        if name.endswith('.py'):
            body.code(name.lower(), name)
    return len(inside)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for name in ('manifest', 'source', 'tracked', 'build', 'time', 'out'):
        parser.add_argument('--' + name, required=True)
    args = parser.parse_args(argv)
    source, out = Path(args.source), Path(args.out)
    owned = rows_of(args.manifest)
    rows = installed_files(owned, source)
    refuse_untracked(rows, source, args.tracked)
    inside, real = split(rows, source)
    out.mkdir(parents=True, exist_ok=True)
    path = out / 'archhub.body'
    pack(inside, args.build, int(args.time), path)
    checked = verify(path, inside, source / 'nodelang/body.py')
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    listed = {'build': args.build, 'python': sys.version.split()[0], 'body_sha256': digest, 'body_bytes': path.stat().st_size,
              'files': [{'path': name, 'in': 'body' if name in inside else 'folder', 'sha256': rows[name]} for name in sorted(rows)]}
    (out / 'archhub.body.files.json').write_text(json.dumps(listed, indent=1) + '\n', encoding='utf-8', newline='\n')
    for name in real:
        target = out / 'folder' / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((source / name).read_bytes())
    installed = {name: value for name, value in owned.items() if name not in inside} | {'archhub.body': digest}
    Path(args.manifest).write_text('ARCHHUB_INSTALLED_SOURCE_MANIFEST_V1\npath\tsha256\n' + ''.join(
        '%s\t%s\n' % row for row in sorted(installed.items())), encoding='utf-8', newline='\n')
    print('archhub.body: %d files, %d bytes from %d, every file read back the same; %d stay real files; sha256 %s' % (
        checked, path.stat().st_size, sum(map(len, inside.values())), len(real), digest))
    return 0


if __name__ == '__main__':
    sys.exit(main())
