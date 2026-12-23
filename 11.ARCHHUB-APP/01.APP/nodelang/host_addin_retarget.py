"""Point this install's Revit add-in and AutoCAD bundle at the newest bridge.

The installer runs this after the new DLLs are in
bridges/<host>/<year>/<build-id>/. It never starts Revit or AutoCAD. An
refused replacement preserves the existing registration and closure; changes
take effect at the next host start. Registration failures are reported to setup.
"""
from __future__ import annotations

import sys
import hashlib
import json
import os
import re
import stat
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath


ROOTS = {"nodelang", "studio", "app", "bridges"}
STATE_DIRS = {"settings", "workshop", "logs", "sessions", "recent", "checkpoints", ".venv"}
HEADER = "ARCHHUB_INSTALLED_SOURCE_MANIFEST_V1"
RECEIPT = "installed-source-state.json"
DATA_TYPES = {".archhub", ".db", ".sqlite", ".sqlite3", ".json", ".yaml", ".yml", ".toml", ".log"}
PROGRAM_TYPES = {".py", ".pyc", ".pyd", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".css", ".map"}
LEGACY_DIRS = ('_config_backup_2026-06-01', '_deploy_backup_20260623-002259',
               '_syncrung_backup_20260623-005335', '.retired-v1-docs')
LEGACY_IDENTITY_FILE = 'nodelang/legacy_cleanup_identities.json'
# The one runtime file in the inventory: the agents' hook launcher, so its installed bytes are verified like product code.
HOOK_LAUNCHER = 'runtime/hooks/codex_hook_launcher.exe'
# bridges/<name> folders installed whole ([Files] "..\bridges\<name>\*" in ArchHub.iss).
RUNTIME_BRIDGES = ("whatsapp", "telegram")
# Compiled per host year from bridges/sources; check_host_payloads covers them.
COMPILED_BRIDGES = {"revit", "autocad"}


def cleanup_legacy(root, expected=None):
    """Remove only the recorded installed remnants; changed contents are user-owned."""
    try:
        if expected is None:
            raise ValueError('identity inventory is not in the verified manifest')
        path = root / LEGACY_IDENTITY_FILE
        if not _plain(path):
            raise ValueError('redirected identity inventory')
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError('identity inventory digest mismatch')
        identities = json.loads(raw)
    except (OSError, ValueError) as exc:
        print('PRUNE legacy kept: identity inventory unavailable: ' + str(exc), flush=True)
        return
    for name in LEGACY_DIRS:
        folder = root / name
        if not folder.exists():
            continue
        entries = []
        directories = []
        reasons = []
        expected = identities['directories'].get(name)
        if expected is None:
            reasons.append('no recorded identity')
        if not _plain(folder) or not folder.is_dir():
            reasons.append('redirected or non-directory target')
        else:
            # Do not traverse links, even to produce the required inventory.
            for directory, dirs, names in os.walk(folder, followlinks=False, onerror=lambda error:
                    reasons.append('unreadable directory ' + str(error.filename))):
                for child in list(dirs):
                    path = Path(directory) / child
                    directories.append(path.relative_to(folder).as_posix())
                    if not plain(path):
                        reasons.append('redirected directory ' + path.relative_to(root).as_posix())
                        dirs.remove(child)
                for child in names:
                    path = Path(directory) / child
                    relative = path.relative_to(root).as_posix()
                    entries.append(path)
                    if not plain(path) or not path.is_file():
                        reasons.append('redirected/non-file ' + relative)
                    else:
                        recorded = expected['files'].get(path.relative_to(folder).as_posix()) if expected else None
                        try:
                            if (recorded is None or path.stat().st_size != recorded['size']
                                    or hashlib.sha256(path.read_bytes()).hexdigest() != recorded['sha256']):
                                reasons.append('unknown/changed file ' + relative)
                        except OSError:
                            reasons.append('unreadable file ' + relative)
            if expected and (set(directories) != set(expected['directories'])
                    or {path.relative_to(folder).as_posix() for path in entries} != set(expected['files'])):
                reasons.append('contents differ from recorded identity')
        print('PRUNE LEGACY INVENTORY ' + name + ' ' + json.dumps(
            [path.relative_to(root).as_posix() for path in entries]), flush=True)
        if reasons:
            print('PRUNE legacy kept: ' + name + ' ' + '; '.join(reasons), flush=True)
            continue
        try:
            for path in entries:
                path.unlink()
            for directory, _, _ in os.walk(folder, topdown=False):
                Path(directory).rmdir()
        except OSError:
            print('PRUNE ' + name + ' deferred: in use by a running program', flush=True)
        else:
            print('PRUNE legacy removed ' + name, flush=True)
    for year in ('2020', '2023', '2024', '2025'):
        path = root / 'Revit' / year / 'RevitMCP.dll'
        if not _plain(path) or not path.is_file():
            continue
        try:
            recorded = identities['revit'].get(year)
            if (recorded is None or path.stat().st_size != recorded['size']
                    or datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).date().isoformat()
                    != recorded['mtime_utc_date']
                    or recorded['mtime_utc_date'] != '2026-06-10'
                    or hashlib.sha256(path.read_bytes()).hexdigest() != recorded['sha256']):
                print('PRUNE kept: unrecognized Revit/' + year + '/RevitMCP.dll', flush=True)
                continue
            path.unlink()
        except OSError:
            print('PRUNE Revit/' + year + '/RevitMCP.dll deferred: in use by a running program', flush=True)
            continue
        print('PRUNE Revit/' + year + '/RevitMCP.dll', flush=True)
        if not any(path.parent.iterdir()):
            path.parent.rmdir()
    # Also works when invoked as the installer's standalone script.
    if any(root.glob('*.log')) or (root / 'logs' / 'root').exists():
        from importlib import import_module
        rotation = import_module('nodelang.log_rotation' if __package__ else 'log_rotation')
        rotation.collect_root_logs(root)


def protected(relative):
    name = relative.name.casefold()
    base = re.sub(r"-(wal|shm)$", "", name)
    return (relative.parts[0].casefold() == 'workshop'
            or any(part.casefold() in STATE_DIRS - {'workshop'} for part in relative.parts)
            or PurePosixPath(base).suffix in DATA_TYPES)


def plain(path):
    return not path.is_symlink() and not path.is_junction()


def files(directory, root=None):
    if root is None:
        root = directory.parent
    if not plain(directory):
        return
    for entry in sorted(directory.iterdir()) if directory.exists() else []:
        relative = entry.relative_to(root)
        if not plain(entry) or protected(relative):
            continue
        if entry.is_dir():
            yield from files(entry, root)
        elif entry.is_file():
            yield entry


def write_manifest(source, hosts, destination):
    """Mirror the installer's four product-root [Files] selections, including generated bytes."""
    rows = {name: source / name for name in (LEGACY_IDENTITY_FILE, 'nodelang/data/baboom/persona.json')}
    if (source / "LICENSE.md").is_file():
        rows["LICENSE.md"] = source / "LICENSE.md"
    for path in files(source / "nodelang"):
        if ("__pycache__" in path.parts or path.suffix in {".pyc", ".pyo", ".key", ".pem"}
                or path.name == ".env" or path.name.startswith(".env.")
                or path.suffix in {".sqlite3", ".db"}
                or ".sqlite3-" in path.name or ".db-" in path.name):
            continue
        rows[path.relative_to(source).as_posix()] = path
    for name in ("__init__.py", "credential_lock.py", "secrets_store.py"):
        rows["app/" + name] = source / "app" / name
    for installed, original in (
        ("bridges/rhino/archhub_mcp.py", "bridges/rhino/archhub_mcp.py"),
        ("bridges/blender/archhub_mcp/__init__.py", "bridges/blender/archhub_mcp/__init__.py"),
        ("bridges/max/max_mcp_startup.py", "bridges/sources/max_mcp/max_mcp_startup.py"),
    ):
        rows[installed] = source / original
    for name in RUNTIME_BRIDGES:
        folder = source / "bridges" / name
        for path in sorted(folder.iterdir()) if folder.is_dir() else []:
            if path.is_file():
                rows["bridges/%s/%s" % (name, path.name)] = path
    for host in ("revit", "autocad"):
        for path in files(hosts / "bridges" / host):
            rows[path.relative_to(hosts).as_posix()] = path
    launcher = source / HOOK_LAUNCHER
    if launcher.is_file():  # the release's packaged runtime/hooks; build_release.ps1 refuses a manifest without it
        rows[HOOK_LAUNCHER] = launcher
    lines = [HEADER, "path\tsha256"]
    for relative, path in sorted(rows.items()):
        lines.append(relative + "\t" + hashlib.sha256(path.read_bytes()).hexdigest())
    destination.write_text("\n".join(lines) + "\n", encoding="utf-8")


def referenced_bridges(nodelang):
    """bridges/<name> folders the app opens at runtime: ... / "bridges" / "<name>" in its Python."""
    names = set()
    for path in nodelang.rglob("*.py"):
        names.update(re.findall(r"""["']bridges["']\s*/\s*["']([A-Za-z0-9_-]+)["']""",
                                path.read_text(encoding="utf-8", errors="replace")))
    return names - COMPILED_BRIDGES


def check_bridges(source, manifest):
    """Refuse a payload that misses any file of a bridges folder the app opens at runtime."""
    rows = manifest_rows(manifest.read_bytes())
    missing = []
    for name in sorted(referenced_bridges(source / "nodelang")):
        folder = source / "bridges" / name
        paths = sorted(folder.iterdir()) if folder.is_dir() else []
        names = ["bridges/%s/%s" % (name, path.name) for path in paths if path.is_file()]
        missing += [name + "/ (empty or absent)"] if not names else [n for n in names if n.casefold() not in rows]
    if missing:
        raise ValueError("bridges missing from the installed payload: " + ", ".join(missing))


def manifest_rows(raw, *, previous=False):
    lines = raw.decode("utf-8").splitlines()
    if lines[:2] != [HEADER, "path\tsha256"]:
        raise ValueError("unsupported installed source manifest")
    rows = {}
    for line in lines[2:]:
        relative, digest = line.split("\t")
        safe = (bool(PurePosixPath(relative).parts) and not PurePosixPath(relative).is_absolute() and PurePosixPath(relative).as_posix() == relative
                and not any(p in {'.', '..'} or ':' in p or '\\' in p or p.endswith(('.', ' ')) for p in PurePosixPath(relative).parts)
                and bool(re.fullmatch('[0-9a-f]{64}', digest)))
        if not (safe if previous else valid_row(relative, digest)) or relative.casefold() in rows:
            raise ValueError("invalid installed source manifest row")
        rows[relative.casefold()] = digest
    # Validate the complete manifest and copied payload before deleting anything.
    if not {name.split("/")[0] for name in rows} >= {"nodelang", "app", "bridges"}:
        raise ValueError("incomplete installed source manifest")
    return rows


def valid_row(relative, digest, *, previous=False):
    path = PurePosixPath(relative)
    return (bool(path.parts) and (previous or path.parts[0] in ROOTS or relative.casefold() in ("license.md", HOOK_LAUNCHER))
            and not path.is_absolute()
            and not any(part in {".", ".."} or ":" in part or "\\" in part
                        or part.endswith((".", " ")) for part in path.parts)
            and path.as_posix() == relative and bool(re.fullmatch("[0-9a-f]{64}", digest)))


def legacy_program(relative, years):
    return (relative.suffix.casefold() in PROGRAM_TYPES
            or relative.suffix.casefold() == ".html" and "studio" in relative.parts[:-1]
            or relative.suffix.casefold() in {".dll", ".exe", ".addin"}
            and tuple(relative.parts[:3]) in years)


def published_manifest(text):
    """The manifest without the rows 0b5c1c3's Setup refuses (runtime/hooks); every other byte stays as shipped.

    A user can go back by running that Setup over this build. One unknown row in the receipt stops it halfway,
    after its files are copied. owned_manifest keeps the full copy.
    """
    lines = text.splitlines(keepends=True)
    return ''.join(lines[:2] + [line for line in lines[2:]
                                if line.split('/')[0] in ROOTS or line.split('\t')[0].casefold() == 'license.md'])


def save_receipt(root, raw, pending, years):
    rows = manifest_rows(raw)
    state = {"manifest": published_manifest(raw.decode('utf-8')), "owned_manifest": raw.decode('utf-8'), "installed_at_ns": time.time_ns(),
             "pending_prune": {name: row for name, row in pending.items() if name.split('/')[0] in ROOTS},
             "bridge_years": sorted(years),
             "installed_files": {name: hashlib.sha256((root / name).read_bytes()).hexdigest()
                                 for name in rows.keys() | pending.keys() if _plain(root / name) and (root / name).is_file()}}
    save_state(root, state)


def save_state(root, state):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=root, delete=False) as stream:
        temporary = Path(stream.name)
        json.dump(state, stream)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        os.replace(temporary, root / RECEIPT)
    finally:
        temporary.unlink(missing_ok=True)


def copied_rows(state):
    text = state.get("copied_manifest")
    try:
        return manifest_rows(text.encode("utf-8"), previous=True) if text else {}
    except ValueError as exc:
        print("PRUNE kept: files of a stopped Setup, its manifest is unreadable: " + str(exc), flush=True)
        return {}


def installed_state(state):
    """(previous rows, deferred files, install time, bridge years) of a receipt; ValueError when any of it is damaged."""
    try:
        previous = {}
        if state["manifest"] is not None:
            previous = manifest_rows(state.get('owned_manifest', state['manifest']).encode("utf-8"), previous=True)
            manifest_rows(state["manifest"].encode("utf-8"), previous=True)
        cutoff = state["installed_at_ns"]
        if type(cutoff) is not int or cutoff < 0:
            raise ValueError("invalid previous install time")
        pending = state["pending_prune"]
        years = set(state["bridge_years"])
        if any(not re.fullmatch(r"bridges/(revit|autocad)/20[0-9]{2}", year) for year in years):
            raise ValueError("invalid installer-created bridge year")
        for name, row in pending.items():
            if (not valid_row(name, row["sha256"] or "0" * 64, previous=True)
                    or type(row["mtime_ns"]) is not int):
                raise ValueError("invalid deferred modification time")
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("incomplete install receipt") from exc
    return previous, pending, cutoff, years


def previous_state(root):
    """What the last Setup left, and whether part of it was unreadable. Damage never widens what is removed."""
    nothing = {"manifest": None, "installed_at_ns": 0, "pending_prune": {}, "bridge_years": []}
    text, damaged = None, False
    if (root / "source-manifest.tsv").is_file():
        try:
            text = (root / "source-manifest.tsv").read_bytes().decode("utf-8")
            manifest_rows(text.encode("utf-8"), previous=True)
        except ValueError as exc:
            text, damaged = None, True
            print("PRUNE kept: files of the manifest on disk, it is unreadable: " + str(exc), flush=True)
    if (root / RECEIPT).exists():
        try:
            # A field an older version did not write counts as nothing known, never as damage.
            state = {**nothing, **json.loads((root / RECEIPT).read_bytes())}
            installed_state(state)
        except (ValueError, TypeError) as exc:
            state, damaged = nothing, True
            print("PRUNE receipt is unreadable, treated as missing: " + str(exc), flush=True)
        # A Setup that stopped after copying left its own files and manifest beside an earlier receipt.
        state.pop("copied_manifest", None)
        if text is not None:
            state["copied_manifest"] = text
    elif damaged:
        state = nothing
    else:
        state = {**nothing, "manifest": text,
                 "installed_at_ns": (root / "BUILD_ID").stat().st_mtime_ns if (root / "BUILD_ID").is_file() else 0}
    return state, damaged


def prepare(root, manifest, expected):
    """Record directory creation authority before Inno copies any host payload."""
    if root.absolute() != (Path(os.environ["LOCALAPPDATA"]) / "ArchHub").absolute() or not _plain(root):
        raise ValueError("PRUNE prepare refused: outside plain %LOCALAPPDATA%/ArchHub")
    raw = manifest.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("installed source manifest digest mismatch")
    rows = manifest_rows(raw)
    root.mkdir(parents=True, exist_ok=True)
    begin_install_transaction(root, rows)
    if not all(plain(root / name) for name in (RECEIPT, "source-manifest.tsv", "BUILD_ID")):
        raise ValueError("PRUNE prepare refused: redirected install metadata")
    state, damaged = previous_state(root)
    if "license.md" in rows:
        license_path = root / "LICENSE.md"
        if os.path.lexists(license_path):
            if not plain_license(license_path):
                raise ValueError("Setup kept a redirected or non-regular LICENSE.md")
            current = hashlib.sha256(license_path.read_bytes()).hexdigest()
            # With a damaged list nobody can tell an older licence from a modified one: Setup goes on.
            if not damaged and current not in (rows["license.md"], installed_state(state)[0].get("license.md"),
                                               copied_rows(state).get("license.md")):
                raise ValueError("Setup kept a modified LICENSE.md")
    years = set(state["bridge_years"])
    for name in rows:
        if re.match(r"^bridges/(revit|autocad)/20[0-9]{2}/", name):
            year = "/".join(PurePosixPath(name).parts[:3])
            if not (root / year).exists():
                years.add(year)
    state["bridge_years"] = sorted(years)
    save_state(root, state)


def plain_license(path):
    info = path.lstat()
    return (_plain(path) and stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


@contextmanager
def _reserve_bridge_files(paths):
    """Deny new readers/writers until deletion; a loaded DLL refuses this open.

    Reserve every sibling before unlinking any of them. FILE_SHARE_DELETE lets
    our unlink work while the handles prevent a host loading the build mid-prune.
    """
    handles = []
    if sys.platform != 'win32':
        raise OSError('Revit build pruning requires Windows file reservations')
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                       ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    create.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    try:
        for path in paths:
            # READ | WRITE | DELETE, share DELETE only, OPEN_EXISTING.
            handle = create(str(path), 0xC0010000, 4, None, 3, 0, None)
            if handle == wintypes.HANDLE(-1).value:
                raise ctypes.WinError(ctypes.get_last_error())
            handles.append(handle)
        yield
    finally:
        for handle in reversed(handles):
            kernel.CloseHandle(handle)


def _prune_revit_builds(root, candidates, keep, pending, cutoff, deferred, copied):
    """Versioned builds are indivisible; unknown contents retain the whole build."""
    builds = {PurePosixPath(*PurePosixPath(name).parts[:4]) for name in candidates
              if re.match(r'^bridges/revit/20[0-9]{2}/[^/]+/', name)}
    removed = []
    for relative in sorted(builds):
        prefix = relative.as_posix() + '/'
        names = {name: candidates.pop(name) for name in list(candidates) if name.startswith(prefix)}
        folder = root / relative
        if not _plain(folder) or not folder.is_dir():
            continue
        paths = list(folder.rglob('*'))
        rows = {}
        eligible = not any(name.startswith(prefix) for name in keep)
        for path in paths:
            name = path.relative_to(root).as_posix().casefold()
            if not _plain(path) or not path.is_file() or name not in names:
                eligible = False
                continue
            info = path.stat()
            stamp = info.st_mtime_ns
            if (stamp > cutoff and name not in copied or name in pending and stamp != pending[name]['mtime_ns']
                    or names[name] is not None and hashlib.sha256(path.read_bytes()).hexdigest() != names[name]):
                eligible = False
                continue
            rows[name] = pending.get(name, {'sha256': names[name], 'mtime_ns': stamp})
            if getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_READONLY:
                eligible = False
        try:
            if not eligible:
                raise OSError('build contains current, changed, redirected or unowned files')
            with _reserve_bridge_files(paths):
                for path in paths:
                    path.unlink()
            folder.rmdir()
        except OSError as exc:
            deferred.update(rows)
            reason = 'deferred: in use by a running program' if eligible else 'build kept whole'
            print('PRUNE ' + str(relative) + ' ' + reason + ': ' + str(exc), flush=True)
        else:
            removed.extend(rows)
            print('PRUNE build removed: ' + str(relative), flush=True)
    return removed


def prune(root, expected):
    # Never let an installer directory override broaden the deletion boundary.
    allowed = Path(os.environ["LOCALAPPDATA"]) / "ArchHub"
    if root.absolute() != allowed.absolute() or not _plain(root):
        raise ValueError("PRUNE refused: outside plain %LOCALAPPDATA%/ArchHub")
    for name in ("source-manifest.tsv", RECEIPT, "BUILD_ID"):
        if not plain(root / name):
            raise ValueError("PRUNE refused: redirected install metadata")
    raw = (root / "source-manifest.tsv").read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("installed source manifest digest mismatch")
    keep = manifest_rows(raw)
    for relative, digest in keep.items():
        path = root / ("LICENSE.md" if relative == "license.md" else relative)
        if relative == "license.md" and not plain_license(path):
            raise ValueError("Redirected installed LICENSE.md")
        if relative == LEGACY_IDENTITY_FILE:
            try:
                if not _plain(path) or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                    raise ValueError('redirected or changed identity inventory')
            except (OSError, ValueError) as exc:
                print('PRUNE legacy kept: identity inventory unavailable; prune skipped: ' + str(exc), flush=True)
                return []
        if any(not plain(parent) for parent in (path, *path.parents) if parent != root.parent):
            raise ValueError("redirected installed payload")
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("installed payload differs from source manifest: " + relative)
    if "license.md" in keep:
        # The installed replacement has been verified above. Preserve all other legacy bytes.
        old_license = root / "LICENSE"
        try:
            if os.path.lexists(old_license) and plain_license(old_license) and old_license.stat().st_size in (1077, 1098):
                digest = hashlib.sha256(old_license.read_bytes()).hexdigest()
                if digest in ("e00744576d13ac0094348ccc1201f2689e1a627d02acf3029118af5dd4b0d777",
                              "6daed08a9a631fdc39a50d197cdff60a72a997df7e73b23c655d40b2a7e3a7d0"):
                    old_license.unlink()
                    print("PRUNE replaced historical product LICENSE", flush=True)
        except OSError as exc:
            print("PRUNE kept historical LICENSE for next Setup: " + str(exc), flush=True)
    previous, pending, years, copied = {}, {}, set(), set()
    cutoff = (root / "BUILD_ID").stat().st_mtime_ns if (root / "BUILD_ID").is_file() else 0
    has_previous = (root / RECEIPT).exists()
    try:
        if has_previous:
            state = json.loads((root / RECEIPT).read_text(encoding="utf-8"))
            previous, pending, cutoff, years = installed_state(state)
            has_previous = state["manifest"] is not None
            for name, digest in copied_rows(state).items():
                path = root / name
                if name in keep or not _plain(path) or not path.is_file():
                    continue
                if os.path.realpath(path).casefold() != os.path.join(os.path.realpath(root), *name.split("/")).casefold():
                    continue  # a short (8.3) name of another file, which may belong to the new build
                if protected(PurePosixPath(name)):
                    print("PRUNE kept: never-delete file of a stopped Setup " + name, flush=True)
                elif hashlib.sha256(path.read_bytes()).hexdigest() == digest:
                    previous[name] = digest  # exactly the bytes that Setup copied, so they are ours to remove
                    copied.add(name)  # also when they are newer than the last finished Setup
    except (OSError, ValueError) as exc:
        raise ValueError("PRUNE refused: invalid previous installed manifest/pending-prune list") from exc
    candidates = {name: digest for name, digest in previous.items() if name not in keep}
    candidates.update({name: row["sha256"] for name, row in pending.items() if name not in keep})
    candidates = {name: digest for name, digest in candidates.items() if valid_row(name, digest or '0' * 64)}
    if not has_previous and cutoff:
        for name in sorted(ROOTS):
            for path in files(root / name):
                relative = path.relative_to(root)
                key = relative.as_posix().casefold()
                if key not in keep and legacy_program(relative, {tuple(year.split("/")) for year in years}):
                    candidates[key] = None
    print("PRUNE DRY RUN " + json.dumps(sorted(candidates)), flush=True)
    forbidden = [name for name in candidates if protected(PurePosixPath(name))]
    if forbidden:
        print("PRUNE skipped: never-delete candidate " + json.dumps(forbidden), flush=True)
        deferred = {}
        for name, digest in candidates.items():
            path = root / name
            if not protected(PurePosixPath(name)) and _plain(path) and path.is_file():
                stamp = path.stat().st_mtime_ns
                if stamp <= cutoff:
                    deferred[name] = pending.get(name, {"sha256": digest, "mtime_ns": stamp})
        save_receipt(root, raw, deferred, years)
        return []
    deferred = {}
    # Setup prunes before registration admission. An unloaded but registered
    # old DLL is just as live as a mapped one: preserve its whole dependency
    # folder, retaining receipts so a later install can reclaim it after retarget.
    registered = registered_revit_folders(root)
    for name in list(candidates):
        if any(name.startswith(prefix) for prefix in registered):
            path = root / name
            if _plain(path) and path.is_file():
                deferred[name] = pending.get(name, {"sha256": candidates[name],
                                                    "mtime_ns": path.stat().st_mtime_ns})
            candidates.pop(name)
            print("PRUNE kept: existing Revit registration references " + name, flush=True)
    removed = _prune_revit_builds(root, candidates, keep, pending, cutoff, deferred, copied)
    for name, digest in sorted(candidates.items()):
        path = root / name
        if not _plain(path) or not path.is_file():
            continue
        stamp = path.stat().st_mtime_ns
        if stamp > cutoff and name not in copied or name in pending and stamp != pending[name]["mtime_ns"]:
            print("PRUNE kept: newer/changed file " + name, flush=True)
            continue
        try:
            actual = hashlib.sha256(path.read_bytes()).hexdigest()
            if digest is not None and actual != digest:
                print("PRUNE kept: modified installed file " + name, flush=True)
                continue
            path.unlink()
        except PermissionError:
            deferred[name] = {"sha256": digest, "mtime_ns": stamp}
            print("PRUNE " + name + " deferred: in use by a running program", flush=True)
        else:
            removed.append(name)
            print("PRUNE " + name, flush=True)
    save_receipt(root, raw, deferred, years)
    cleanup_legacy(root, keep.get(LEGACY_IDENTITY_FILE))
    return removed


def _owned_manifest(path):
    from nodelang.host_broker_installation import (
        _read_registration, _parse_registration, _same_id, CLASS_NAME, VENDOR_ID,
        RegistrationRefused)
    try:
        _, text = _read_registration(path)
        entries = list(_parse_registration(path, text).iter("AddIn"))
        return bool(entries) and all(
            (_same_id(entry.findtext("AddInId", "")) or _same_id(entry.findtext("ClientId", "")))
            and entry.findtext("FullClassName", "").strip() == CLASS_NAME
            and entry.findtext("VendorId", "").strip() == VENDOR_ID for entry in entries)
    except RegistrationRefused:
        return False


def _plain(path):
    return all(not item.is_symlink() and not item.is_junction() for item in (path, *path.parents))


def addins_roots(environment):
    return [Path(environment[key]) / "Autodesk/Revit/Addins" for key in ("APPDATA", "ProgramData")]


def registered_revit_folders(root):
    folders = set()
    for key in ("APPDATA", "ProgramData"):
        if key not in os.environ:
            continue
        base = Path(os.environ[key]) / "Autodesk/Revit/Addins"
        if not _plain(base) or not base.is_dir():
            continue
        for year in base.iterdir():
            if not re.fullmatch(r"20[0-9]{2}", year.name) or not _plain(year) or not year.is_dir():
                continue
            for path in year.glob("*.addin"):
                from nodelang.host_broker_installation import (
                    _read_registration, _parse_registration, _under_our_year, RegistrationRefused)
                try:
                    _, text = _read_registration(path)
                    for entry in _parse_registration(path, text).iter("AddIn"):
                        assembly = entry.findtext("Assembly", "").strip()
                        if _under_our_year(assembly, root, year.name):
                            folders.add(Path(assembly).parent.relative_to(root).as_posix().casefold() + "/")
                except (RegistrationRefused, OSError, ValueError):
                    # An unreadable registration may still name our bridge.
                    folders.add("bridges/revit/" + year.name + "/")
    return folders


def foreign_manifests(roots):
    result = {}
    for root in roots:
        if not _plain(root) or not root.exists():
            continue
        for year in sorted(root.iterdir()):
            if not re.fullmatch(r"20[0-9]{2}", year.name) or not year.is_dir() or not _plain(year):
                continue
            for path in sorted(year.iterdir()):
                if (path.name.casefold().endswith((".addin", ".addin.retired"))
                        and _plain(path) and path.is_file() and not _owned_manifest(path)):
                    result[path] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def cleanup_revit(root, roots, outcomes):
    for base in roots:
        if not _plain(base) or not base.exists():
            continue
        for year in sorted(base.iterdir()):
            if not re.fullmatch(r"20[0-9]{2}", year.name) or not year.is_dir() or not _plain(year):
                continue
            for path in sorted(year.iterdir()):
                if not _plain(path) or not path.is_file():
                    continue
                name = path.name.casefold()
                if name.endswith(".addin.retired") and _owned_manifest(path):
                    path.unlink()
                    print("REVIT CLEAN " + str(path), flush=True)


def retarget(root, setup, environment):
    roots = addins_roots(environment)
    before = foreign_manifests(roots)
    try:
        revit = setup.register_revit_add_ins(root)
        setup.register_autocad_add_ins(root)
        cleanup_revit(root, roots, revit)
        return 1 if any(row["status"] in ("failed", "partial_failure") for row in revit) else 0
    finally:
        changed = []
        for path, digest in before.items():
            after = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "missing"
            print("REVIT FOREIGN RECEIPT " + json.dumps({"path": str(path), "before_sha256": digest,
                  "after_sha256": after, "unchanged": digest == after}), flush=True)
            if digest != after:
                changed.append(str(path))
        if changed:
            raise RuntimeError("third-party Revit manifests changed: " + ", ".join(changed))


def _flush(path):
    with path.open('r+b') as stream:
        os.fsync(stream.fileno())


def _write_record(recovery, record):
    with (recovery / 'transaction.tmp').open('w', encoding='utf-8') as stream:
        json.dump(record, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(recovery / 'transaction.tmp', recovery / 'transaction.json')


def _open_record(recovery):
    """(record, whether its package can put the previous files back)."""
    try:
        record = json.loads((recovery / 'transaction.json').read_bytes())
        if type(record['files']) is not dict or type(record['sha256']) is not str:
            raise ValueError('invalid recovery record')
    except (ValueError, KeyError, TypeError) as exc:
        print('RECOVERY record is unreadable: ' + str(exc), flush=True)
        return {}, False
    package = recovery / 'previous.zip'
    if not _plain(package):
        raise ValueError('redirected Setup recovery package')
    if not package.is_file():
        return record, False
    with package.open('rb') as stream:
        return record, hashlib.file_digest(stream, 'sha256').hexdigest() == record['sha256']


def installed_whole(root):
    """The files on disk are exactly the build that the last finished Setup recorded."""
    try:
        raw = (root / 'source-manifest.tsv').read_bytes()
        state = json.loads((root / RECEIPT).read_bytes())
        return (state.get('owned_manifest', state['manifest']).encode('utf-8') == raw
                and 0 < state['installed_at_ns'] <= (root / 'BUILD_ID').stat().st_mtime_ns
                and all(hashlib.sha256((root / name).read_bytes()).hexdigest() == digest
                        for name, digest in manifest_rows(raw, previous=True).items()))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print('RECOVERY installed files are not whole: ' + str(exc), flush=True)
        return False


def begin_install_transaction(root, incoming, *, external=False):
    """A verified, bounded-to-owned-files preimage, independent of Inno's undo list."""
    import shutil
    import zipfile
    root = Path(root)
    recovery = root / '.setup-recovery'
    if (recovery / 'transaction.json').exists():
        record, usable = _open_record(recovery)
        if usable and not record.get('finished'):
            # Manifest names are lower case, names read from the disk keep their own spelling.
            known = {name.casefold() for name in record['files']}
            for name in incoming:
                if name.casefold() not in known:
                    if (root / name).exists():
                        raise ValueError('unrecorded existing Setup destination')
                    record['files'][name] = None
            _write_record(recovery, record)
            return
        # That Setup finished, or nothing can be put back from it: what is installed now is the state to keep.
        external = external or record.get('external') is True
        finish_install_transaction(root)
    names = set(incoming)
    # Include files prune can remove, and the non-manifest bootstrap files Setup replaces.
    for area in ROOTS | {'packed', 'tools', 'licenses', 'docs', 'runtime'}:
        base = root / area
        if base.exists():
            for path in base.rglob('*'):
                if (_plain(path) and path.is_file() and '__pycache__' not in path.parts
                        and path.name not in {'cloud.json', '.env'} and path.suffix not in {'.pem', '.key'}):
                    names.add(path.relative_to(root).as_posix())
    names.update({'BUILD_ID', 'BUILD_METADATA.json', 'source-manifest.tsv', RECEIPT,
                  'ArchHub.vbs', 'ArchHub.bat', 'colleague_setup.py', 'requirements.txt',
                  'LICENSE.md', 'NOTICE', '.archhub-ready', '.assistant-hooks-consent'})
    # One row per file; the disk's spelling (capitals sort first) wins over the manifest's lower case.
    spelled = {}
    for name in sorted(names):
        spelled.setdefault(name.casefold(), name)
    names = {name for name in spelled.values() if name.split('/')[0] not in STATE_DIRS}
    if any(not _plain(root / name) for name in names):
        raise ValueError('redirected Setup transaction path')
    needed = sum((root / name).stat().st_size for name in names if (root / name).is_file())
    if shutil.disk_usage(root).free < needed:
        raise ValueError('insufficient space for previous installed files; nothing replaced')
    recovery.mkdir(exist_ok=True)
    shutil.copyfile(__file__, recovery / 'recover.py')
    rows = {}
    with zipfile.ZipFile(recovery / 'previous.zip', 'w', compression=zipfile.ZIP_DEFLATED, strict_timestamps=False) as archive:
        for name in sorted(names):
            path = root / name
            rows[name] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
            if rows[name] is not None:
                archive.write(path, name)
    with (recovery / 'previous.zip').open('rb') as stream:
        package_digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    _flush(recovery / 'recover.py')
    _flush(recovery / 'previous.zip')
    _write_record(recovery, {
        'files': rows, 'sha256': package_digest, 'external': external,
        'mtime_ns': {name: (root / name).stat().st_mtime_ns for name, digest in rows.items() if digest is not None}})


def restore_install_transaction(root, *, selected=None, finished=False):
    """Put the previous files back. A finished Setup stays, unless the updater that started it asks (finished=True)."""
    import zipfile
    root = Path(root)
    recovery = root / '.setup-recovery'
    marker = recovery / 'transaction.json'
    if not marker.exists():
        return False
    record, usable = _open_record(recovery)
    at_start = selected is None and not finished
    if at_start and record.get('finished'):
        return False
    if not usable:
        if at_start and installed_whole(root):
            return False
        raise ValueError('the previous files cannot be put back and the installed ones are not whole; run ArchHub Setup again')
    if record.pop('finished', None):
        _write_record(recovery, record)  # stopped from here on, the next start must complete this restore
    with zipfile.ZipFile(recovery / 'previous.zip') as archive:
        for name, digest in record['files'].items():
            if selected is not None and name not in selected:
                continue
            path = root / name
            parts = PurePosixPath(name).parts
            if not parts or PurePosixPath(name).is_absolute() or any(p in {'.', '..'} or ':' in p or '\\' in p for p in parts) or not _plain(path):
                raise ValueError('unsafe Setup recovery path')
            if digest is None:
                path.unlink(missing_ok=True)
                continue
            raw = archive.read(name)
            if hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError('Setup recovery file digest mismatch')
            if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == digest:
                continue  # In particular, never write the old bridge a host still holds.
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, temporary = tempfile.mkstemp(dir=path.parent)
            try:
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, path)
                if name in record.get('mtime_ns', {}):
                    os.utime(path, ns=(path.stat().st_atime_ns, record['mtime_ns'][name]))
            finally:
                Path(temporary).unlink(missing_ok=True)
    return True


def retain_updater_for_rollback(root):
    """Roll back the application, keeping its one update owner and bootstrap current."""
    root = Path(root)
    selected = {'nodelang/quiet_update.py', 'nodelang/application_update.py',
                'nodelang/host_addin_retarget.py', 'nodelang/hotfix_security.py', 'nodelang/hotfix-trust.json', 'ArchHub.vbs'}
    record = json.loads((root / '.setup-recovery/transaction.json').read_text(encoding='utf-8'))
    recorded = {name.casefold(): name for name, digest in record['files'].items() if digest is not None}
    if any(name.casefold() not in recorded for name in selected):
        raise ValueError('current updater recovery inventory is incomplete')
    restore_install_transaction(root, selected={recorded[name.casefold()] for name in selected})
    rows = manifest_rows((root / 'source-manifest.tsv').read_bytes())
    hashes = {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in selected}
    rows.update({name: sha for name, sha in hashes.items() if name.startswith('nodelang/')})
    raw = (HEADER + '\npath\tsha256\n' + ''.join(name + '\t' + sha + '\n' for name, sha in sorted(rows.items()))).encode()
    fd, temporary = tempfile.mkstemp(dir=root)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, root / 'source-manifest.tsv')
    finally:
        Path(temporary).unlink(missing_ok=True)
    prior = json.loads((root / RECEIPT).read_text(encoding='utf-8')) if (root / RECEIPT).exists() else {}
    save_receipt(root, raw, prior.get('pending_prune', {}), prior.get('bridge_years', []))
    receipt = json.loads((root / RECEIPT).read_text(encoding='utf-8'))
    save_state(root, {**receipt, 'updater_files': hashes})
    # BUILD_ID remains the chosen app's identity; publish its timestamp after the receipt.
    identity = root / 'BUILD_ID'
    if identity.exists():
        data = identity.read_bytes()
        with identity.open('wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())


def project_legacy_receipt(root):
    path = Path(root) / RECEIPT
    if not path.exists():
        return
    state, _ = previous_state(Path(root))
    state.pop('copied_manifest', None)
    if state['manifest']:
        state['manifest'] = published_manifest(state['manifest'])
    state['pending_prune'] = {name: row for name, row in state.get('pending_prune', {}).items() if name.split('/')[0] in ROOTS}
    save_state(Path(root), state)


def finish_install_transaction(root):
    import shutil
    recovery = Path(root) / '.setup-recovery'
    if recovery.exists() and _plain(recovery):
        # The record goes first: a power loss after it leaves files nobody reads, never a restore without a package.
        (recovery / 'transaction.json').unlink(missing_ok=True)
        shutil.rmtree(recovery, ignore_errors=True)


def finish_setup(root):
    """A finished Setup closes its record. The updater that started it may still refuse the result, so its package stays."""
    recovery = Path(root) / '.setup-recovery'
    record, _ = _open_record(recovery)
    if record.get('external'):
        _write_record(recovery, {**record, 'finished': True})
    else:
        finish_install_transaction(root)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) == 2 and argv[0] in ('--restore-transaction', '--finish-transaction', '--finish-setup'):
        root = Path(argv[1])
        if argv[0] == '--restore-transaction':
            restore_install_transaction(root)
        elif argv[0] == '--finish-transaction':
            finish_install_transaction(root)
        else:
            finish_setup(root)
        return 0
    if len(argv) == 4 and argv[0] == "--manifest":
        write_manifest(Path(argv[1]), Path(argv[2]), Path(argv[3]))
        return 0
    if len(argv) == 3 and argv[0] == "--check-bridges":
        check_bridges(Path(argv[1]), Path(argv[2]))
        return 0
    if len(argv) == 4 and argv[0] == "--prepare":
        prepare(Path(argv[1]), Path(argv[2]), argv[3])
        return 0
    if len(argv) == 3 and argv[0] == "--prune":
        # Inno runs this file by path with isolated Python flags; the installed
        # package root is not otherwise on sys.path.
        sys.path.insert(0, str(Path(argv[1])))
        prune(Path(argv[1]), argv[2])
        return 0
    if len(argv) != 1:
        print("  host add-in: install directory required")
        return 1
    root = Path(argv[0])
    if not root.is_dir():
        print("  host add-in: install directory is missing")
        return 1
    sys.path.insert(0, str(root))
    import colleague_setup
    try:
        return retarget(root, colleague_setup, os.environ)
    except Exception as exc:  # noqa: BLE001 - the new DLLs are already installed
        print("  host add-in: not retargeted (%s)" % type(exc).__name__)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
