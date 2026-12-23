"""Swap changed code files into one installed ArchHub, in place: no Setup, no release.

    live_fix.py check             what would change; nothing is written
    live_fix.py apply [--screens] swap the files; --screens limits it to Studio files (live on reload)
    live_fix.py undo              put the files of the last swap back

It only runs on the machine that holds this checkout. Users get fixes through the signed channel in quiet_update.
A file that is neither the build's own nor one this tool wrote stops the whole swap: nothing unknown is overwritten.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import time
from pathlib import Path

PRODUCT = Path(__file__).resolve().parents[2]
CODE = PRODUCT / "01.APP"
PREFIX = "11.ARCHHUB-APP/01.APP/"
STUDIO = "nodelang/studio/"


def git(*args):
    return subprocess.run(["git", "-C", str(PRODUCT.parent), *args], check=True, capture_output=True).stdout


def digest(raw):
    return None if raw is None else hashlib.sha256(raw).hexdigest()


def read(path):
    return path.read_bytes() if path.exists() else None


def wanted(base, screens):
    """Committed files changed since the installed build, with the compiled Studio when a screen changed."""
    if git("status", "--porcelain", "--untracked-files=no").strip():
        raise SystemExit("STOPPED: commit the fix first; nothing changed")
    names = [n for n in git("diff", "--name-only", "--no-renames", "-z", base, "HEAD", "--", PREFIX + "nodelang")
             .decode().split("\0") if n]
    files = {}
    for name in names:
        relative = name[len(PREFIX):]
        if screens and not relative.startswith(STUDIO):
            continue
        exists = subprocess.run(["git", "-C", str(PRODUCT.parent), "cat-file", "-e", "HEAD:" + name],
                                capture_output=True).returncode == 0
        files[relative] = git("show", "HEAD:" + name) if exists else None
        if exists and relative.endswith(".py"):
            compile(files[relative], relative, "exec")
    if any(n.startswith(STUDIO) for n in files):
        subprocess.run(["node", str(PRODUCT / "03.TOOLS/packaging/compile_studio.cjs")], check=True,
                       stdout=subprocess.DEVNULL)
        compiled = CODE / STUDIO / "compiled"
        files.update({p.relative_to(CODE).as_posix(): p.read_bytes() for p in compiled.rglob("*") if p.is_file()})
    return files


def replace(path, raw):
    if raw is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = path.with_name(path.name + ".live-new")
    fresh.write_bytes(raw)
    os.replace(fresh, path)


def swap(app, changes):
    """All files or none: any failure puts every file already written back."""
    done = []
    try:
        for name, (before, after) in changes.items():
            done.append((name, before))
            replace(app / name, after)
        for name, (_, after) in changes.items():
            if digest(read(app / name)) != digest(after):
                raise OSError("not written as expected: " + name)
    except BaseException:
        for name, before in reversed(done):
            replace(app / name, before)
        raise


def swaps(app):
    return sorted((app / "updates").glob("live-fix-*"), key=lambda p: int(p.name.rsplit("-", 1)[1]))


def plan(app, base, screens):
    written = {}
    for folder in swaps(app):
        written.update(json.loads((folder / "swap.json").read_text(encoding="utf-8"))["after"])
    changes, unknown = {}, []
    for name, after in wanted(base, screens).items():
        now = read(app / name)
        if digest(now) == digest(after):
            continue
        original = subprocess.run(["git", "-C", str(PRODUCT.parent), "show", base + ":" + PREFIX + name],
                                  capture_output=True)
        ours = name in written and written[name] == digest(now)
        built = name.startswith(STUDIO + "compiled/")  # Setup's own compiler output is not in git
        same = original.returncode == 0 and now is not None and now.replace(b"\r\n", b"\n") == original.stdout.replace(b"\r\n", b"\n")
        if not (ours or built or same or (now is None and original.returncode != 0)):
            unknown.append(name)
        changes[name] = (now, after)
    return changes, unknown


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("check", "apply", "undo"))
    parser.add_argument("--app", type=Path, default=Path(os.environ["LOCALAPPDATA"]) / "ArchHub")
    parser.add_argument("--screens", action="store_true")
    parser.add_argument("--known", action="append", default=[], help="a changed file already looked at and accepted")
    args = parser.parse_args()
    app = args.app.resolve()
    if args.action == "undo":
        last = swaps(app)
        if not last:
            raise SystemExit("nothing to undo")
        folder = last[-1]
        record = json.loads((folder / "swap.json").read_text(encoding="utf-8"))
        changes = {}
        for name, after in record["after"].items():
            now = read(app / name)
            if digest(now) != after:
                raise SystemExit("STOPPED: changed since the swap: " + name)
            changes[name] = (now, read(folder / name) if record["before"][name] else None)
        swap(app, changes)
        folder.rename(folder.with_name("undone-" + folder.name))
        print("UNDONE %d files" % len(changes))
        return
    build = (app / "BUILD_ID").read_text(encoding="ascii").strip()
    base = git("rev-parse", "--verify", build.rsplit("-", 1)[1] + "^{commit}").decode().strip()
    changes, unknown = plan(app, base, args.screens)
    unknown = [n for n in unknown if n not in args.known]
    for name in changes:
        print(("UNKNOWN " if name in unknown else "swap    ") + name)
    if unknown:
        raise SystemExit("STOPPED: files on this PC were changed by something else; nothing changed")
    if args.action == "check" or not changes:
        print("%d files to swap on build %s" % (len(changes), build))
        return
    folder = app / "updates" / ("live-fix-%d" % time.time_ns())
    for name, (before, _) in changes.items():
        if before is not None:
            replace(folder / name, before)
    replace(folder / "swap.json", json.dumps({
        "build": build, "revision": git("rev-parse", "HEAD").decode().strip(),
        "before": {n: digest(b) for n, (b, _) in changes.items()},
        "after": {n: digest(a) for n, (_, a) in changes.items()}}, indent=1).encode())
    try:
        swap(app, changes)
    except BaseException:
        folder.rename(folder.with_name("failed-" + folder.name))
        raise
    print("SWAPPED %d files; the old ones are in updates/%s" % (len(changes), folder.name))


if __name__ == "__main__":
    main()
