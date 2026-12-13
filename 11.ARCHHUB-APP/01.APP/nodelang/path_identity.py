"""One canonical path for the whole safety layer (e81cf): the target as Windows opens it, as one stable string.

canonical_path(p, cwd=None) folds every spelling of one target to the same text:
  - relative to cwd (the process folder when none), ``.`` and ``..`` folded;
  - ``\\\\?\\`` and ``\\\\.\\`` extended-length forms, ``\\\\?\\UNC\\`` and the admin shares of this machine
    (``\\\\localhost\\c$``, ``\\\\127.0.0.1\\c$``, ``\\\\.\\c$``) to the drive path;
  - an NTFS stream (``file::$DATA``, ``file:name``) and trailing dots or spaces on any name dropped, as Win32 does;
  - links, junctions and 8.3 short names resolved on the nearest existing folder (realpath), the rest appended;
  - case folded and no trailing separator (a drive root keeps its one).
A remote target (another machine's share, a mapped network drive) is folded by its text only: no probe reaches it.
Pure: no settings, no environment beyond cwd; the caller expands variables and ~ first.
"""
from __future__ import annotations

import os
import re

_EXTENDED = re.compile(r"^[\\/]{2}[?.][\\/](?:UNC[\\/])?", re.I)
_ADMIN_SHARE = re.compile(r"^[\\/]{2}(?:localhost|127\.0\.0\.1|\.)[\\/]([A-Za-z])\$(?:[\\/](.*))?$", re.I | re.S)
_STREAM = re.compile(r"(?<=[^\\/:]):(?:\$DATA|[^\\/:]*(?::\$DATA)?)$", re.I)


def _unc_body(text: str) -> str:
    """\\\\?\\UNC\\server\\share -> \\\\server\\share; \\\\?\\C:\\x and \\\\.\\C:\\x -> C:\\x."""
    match = _EXTENDED.match(text)
    if not match:
        return text
    rest = text[match.end():]
    return ("\\\\" + rest) if match.group(0).upper().rstrip("\\/").endswith("UNC") else rest


def _remote(text: str) -> bool:
    """Another machine's share, or a drive letter Windows reports as a network drive: never probed."""
    if re.match(r"^[\\/]{2}", text):
        return True
    if os.name == "nt" and re.match(r"^[A-Za-z]:", text):
        import ctypes
        try:
            return ctypes.windll.kernel32.GetDriveTypeW(text[:2] + "\\") == 4  # DRIVE_REMOTE
        except (OSError, AttributeError):
            return True
    return False


def canonical_path(p, cwd=None, *, realpath=os.path.realpath, exists=os.path.lexists) -> str:
    """The one stable string for the target p names (see the module text). realpath/exists may be memoised by a
    caller that resolves many paths in one decision; they default to the os functions."""
    text = os.fspath(p) if not isinstance(p, str) else p
    text = text.strip().strip("\"'")
    if not text:
        return ""
    text = _unc_body(text)
    share = _ADMIN_SHARE.match(text)
    if share:
        text = share.group(1) + ":\\" + (share.group(2) or "")
    if len(text) > 2:
        text = _STREAM.sub("", text)
    if not os.path.isabs(text):
        text = os.path.join(os.fspath(cwd) if cwd is not None else os.getcwd(), text)
    text = os.path.normpath(text)
    drive, tail = os.path.splitdrive(text)
    parts = [part.rstrip(". ") or part for part in re.split(r"[\\/]+", tail) if part]
    text = drive + os.sep + os.sep.join(parts) if drive or tail.startswith(("\\", "/")) else os.sep.join(parts)
    if not _remote(text):
        probe, rest = text, []
        while not exists(probe):
            parent = os.path.dirname(probe)
            if parent == probe:
                break
            rest.insert(0, os.path.basename(probe))
            probe = parent
        try:
            real = realpath(probe)
        except (OSError, ValueError):
            real = probe  # Windows could not resolve it: the folded text stands (still case-folded below)
        text = _unc_body(os.path.join(real, *rest))  # realpath may answer in the extended-length form
    text = os.path.normcase(os.path.normpath(text))
    drive, tail = os.path.splitdrive(text)
    return text.rstrip("\\/") if tail.strip("\\/") else (drive + os.sep if drive else text)


def same_target(left, right, cwd=None) -> bool:
    return canonical_path(left, cwd) == canonical_path(right, cwd)


def within(path, root, cwd=None) -> bool:
    """path is root or inside it, both canonical."""
    inner, outer = canonical_path(path, cwd), canonical_path(root, cwd)
    return bool(inner) and bool(outer) and (inner == outer or inner.startswith(outer.rstrip("\\/") + os.sep))
