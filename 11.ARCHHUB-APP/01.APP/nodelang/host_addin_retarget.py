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


def manifest_rows(raw):
    lines = raw.decode("utf-8").splitlines()
    if lines[:2] != [HEADER, "path\tsha256"]:
        raise ValueError("unsupported installed source manifest")
    rows = {}
    for line in lines[2:]:
        relative, digest = line.split("\t")
        if not valid_row(relative, digest) or relative.casefold() in rows:
            raise ValueError("invalid installed source manifest row")
        rows[relative.casefold()] = digest
    # Validate the complete manifest and copied payload before deleting anything.
    if not {name.split("/")[0] for name in rows} >= {"nodelang", "app", "bridges"}:
        raise ValueError("incomplete installed source manifest")
    return rows


def valid_row(relative, digest):
    path = PurePosixPath(relative)
    return (bool(path.parts) and (path.parts[0] in ROOTS or relative.casefold() in ("license.md", HOOK_LAUNCHER))
            and not path.is_absolute()
            and not any(part in {".", ".."} or ":" in part or "\\" in part
                        or part.endswith((".", " ")) for part in path.parts)
            and path.as_posix() == relative and bool(re.fullmatch("[0-9a-f]{64}", digest)))


def legacy_program(relative, years):
    return (relative.suffix.casefold() in PROGRAM_TYPES
            or relative.suffix.casefold() == ".html" and "studio" in relative.parts[:-1]
            or relative.suffix.casefold() in {".dll", ".exe", ".addin"}
            and tuple(relative.parts[:3]) in years)


def save_receipt(root, raw, pending, years):
    state = {"manifest": raw.decode("utf-8"), "installed_at_ns": time.time_ns(),
             "pending_prune": pending, "bridge_years": sorted(years)}
    save_state(root, state)


def save_state(root, state):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=root, delete=False) as stream:
        temporary = Path(stream.name)
        json.dump(state, stream)
    try:
        os.replace(temporary, root / RECEIPT)
    finally:
        temporary.unlink(missing_ok=True)


def prepare(root, manifest, expected):
    """Record directory creation authority before Inno copies any host payload."""
    if root.absolute() != (Path(os.environ["LOCALAPPDATA"]) / "ArchHub").absolute() or not _plain(root):
        raise ValueError("PRUNE prepare refused: outside plain %LOCALAPPDATA%/ArchHub")
    raw = manifest.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("installed source manifest digest mismatch")
    rows = manifest_rows(raw)
    root.mkdir(parents=True, exist_ok=True)
    if not all(plain(root / name) for name in (RECEIPT, "source-manifest.tsv", "BUILD_ID")):
        raise ValueError("PRUNE prepare refused: redirected install metadata")
    if (root / RECEIPT).exists():
        state = json.loads((root / RECEIPT).read_text(encoding="utf-8"))
    else:
        old = root / "source-manifest.tsv"
        state = {"manifest": old.read_text(encoding="utf-8") if old.is_file() else None,
                 "installed_at_ns": (root / "BUILD_ID").stat().st_mtime_ns if (root / "BUILD_ID").is_file() else 0,
                 "pending_prune": {}, "bridge_years": []}
    if "license.md" in rows:
        license_path = root / "LICENSE.md"
        if os.path.lexists(license_path):
            if not plain_license(license_path):
                raise ValueError("Setup kept a redirected or non-regular LICENSE.md")
            current = hashlib.sha256(license_path.read_bytes()).hexdigest()
            if current != rows["license.md"]:
                prior = manifest_rows(state["manifest"].encode()) if state["manifest"] else {}
                if prior.get("license.md") != current:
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


def _prune_revit_builds(root, candidates, keep, pending, cutoff, deferred):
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
            if (stamp > cutoff or name in pending and stamp != pending[name]['mtime_ns']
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
    previous, pending, years = {}, {}, set()
    cutoff = (root / "BUILD_ID").stat().st_mtime_ns if (root / "BUILD_ID").is_file() else 0
    has_previous = (root / RECEIPT).exists()
    try:
        if has_previous:
            state = json.loads((root / RECEIPT).read_text(encoding="utf-8"))
            has_previous = state["manifest"] is not None
            if has_previous:
                previous = manifest_rows(state["manifest"].encode("utf-8"))
            cutoff = state["installed_at_ns"]
            if type(cutoff) is not int or cutoff < 0:
                raise ValueError("invalid previous install time")
            pending = state["pending_prune"]
            years = set(state["bridge_years"])
            if any(not re.fullmatch(r"bridges/(revit|autocad)/20[0-9]{2}", year) for year in years):
                raise ValueError("invalid installer-created bridge year")
            for name, row in pending.items():
                if (not valid_row(name, row["sha256"] or "0" * 64)
                        or type(row["mtime_ns"]) is not int):
                    raise ValueError("invalid deferred modification time")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError("PRUNE refused: invalid previous installed manifest/pending-prune list") from exc
    candidates = {name: digest for name, digest in previous.items() if name not in keep}
    candidates.update({name: row["sha256"] for name, row in pending.items() if name not in keep})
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
    removed = _prune_revit_builds(root, candidates, keep, pending, cutoff, deferred)
    for name, digest in sorted(candidates.items()):
        path = root / name
        if not _plain(path) or not path.is_file():
            continue
        stamp = path.stat().st_mtime_ns
        if stamp > cutoff or name in pending and stamp != pending[name]["mtime_ns"]:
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


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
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
