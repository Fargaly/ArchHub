"""Swap changed code files into one installed ArchHub, in place: no Setup, no release.

    live_fix.py check             what would change; nothing is written
    live_fix.py apply [--screens] swap the files; --screens limits it to Studio files (live on reload)
    live_fix.py apply --when-closed   wait until ArchHub is closed by its user, then swap; it is never closed for them
    live_fix.py undo              put the files of the last swap back

It only runs on the machine that holds this checkout. Users get fixes through the signed channel in quiet_update.
A file inside archhub.body cannot be swapped: the body is what ArchHub reads, so the swap stops and says so.
A file that is neither the build's own nor one this tool wrote stops the whole swap: nothing unknown is overwritten.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import psutil

PRODUCT = Path(__file__).resolve().parents[2]
CODE = PRODUCT / "01.APP"
sys.path.insert(0, str(CODE))
from nodelang import body  # noqa: E402
from nodelang import quiet_update as updater  # noqa: E402  its lock and its connector drain, never a second one
PREFIX = "11.ARCHHUB-APP/01.APP/"
STUDIO = "nodelang/studio/"
# Read whole at start or fresh in every process, so a running ArchHub never mixes an old and a new copy of them.
POLL = 0.5  # seconds
MARKER = ".archhub-installing"  # Setup's own: no agent connector starts while it exists
LIVE = {"nodelang/" + n for n in ("launcher.py", "quiet_update.py", "application_update.py", "hook_decision.py",
                                  "agent_declarations.py")}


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
                       stdout=subprocess.DEVNULL,
                       env={**os.environ, "ARCHHUB_DESIGN_SOURCE": str(PRODUCT / "no-token-refresh")})
        compiled = CODE / STUDIO / "compiled"
        files.update({p.relative_to(CODE).as_posix(): p.read_bytes()
                      for p in compiled.rglob("*") if p.is_file()})
    return files


def replace(path, raw):
    if raw is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = path.with_name(path.name + ".live-new")
    try:
        fresh.write_bytes(raw)
        os.replace(fresh, path)
    finally:
        fresh.unlink(missing_ok=True)


class Mixed(OSError):
    """A file could not be put back: the saved copies stay under their name for undo."""


def swap(app, changes, tries=6):
    """All files or none: any failure puts every file already written back, whatever else is held open."""
    done = []
    try:
        for name, (before, after) in changes.items():
            replace(app / name, after)
            done.append((name, before))
        for name, (_, after) in changes.items():
            if digest(read(app / name)) != digest(after):
                raise OSError("not written as expected: " + name)
    except BaseException as error:
        left = done[::-1]
        for _ in range(tries):
            held = []
            for name, before in left:
                try:
                    replace(app / name, before)
                except OSError:
                    held.append((name, before))
            left = held
            if not left:
                break
            time.sleep(POLL)
        if left:
            raise Mixed("NOT PUT BACK, run undo: " + ", ".join(name for name, _ in left)) from error
        raise


def same(part, path):
    return os.path.normcase(os.path.normpath(str(part))) == os.path.normcase(os.path.normpath(str(path)))


def running(app, script):
    """Python processes started on this install's own script, by whole argument: mentioning the path is not running it."""
    found = []
    for process in psutil.process_iter(["pid", "cmdline"]):
        line = process.info["cmdline"] or []
        if line and Path(line[0]).name.lower().startswith("py") and any(same(p, app / "nodelang" / script) for p in line[1:]):
            found.append(process.info["pid"])
    return found


def connectors(app):
    return [p.info["pid"] for p in psutil.process_iter(["pid", "cmdline"])
            if any("native_agent_mcp" in part for part in p.info["cmdline"] or [])
            and any(same(part, app) for part in p.info["cmdline"])]


def mine(name):
    """live-fix-<pid>-<start>: this tool, and whether that run still lives."""
    try:
        pid, start = name.removeprefix("live-fix-").split("-")
        return name.startswith("live-fix-"), psutil.Process(int(pid)).create_time() == float(start)
    except (ValueError, psutil.Error):
        return name.startswith("live-fix-"), False


@contextlib.contextmanager
def connectors_paused(app):
    """Every agent connector finishes its call, stops, and starts on the new code afterwards."""
    marker, me = app / MARKER, "live-fix-%d-%r" % (os.getpid(), psutil.Process().create_time())
    held = read(marker)
    if held is not None:
        ours, alive = mine(held.decode("ascii", "replace"))
        if not ours or alive:
            raise SystemExit("STOPPED: an installation is running; nothing changed")
        marker.unlink()  # left by a run of this tool that was ended halfway
    try:
        updater.drain_connectors(app, me)  # no new call starts; a write in Revit or AutoCAD gets its own longer wait
        writing = [why for why in updater.connector_acknowledgements(app, me) if "host write" in why]
        if writing:
            raise SystemExit("STOPPED: an agent is still writing in a host program; nothing changed: " + "; ".join(writing))
        with marker.open("x", encoding="ascii") as stream:
            stream.write(me)
        until = time.monotonic() + updater.UPDATE_INSTALL_NODE["params"]["connector_wait_seconds"]
        while connectors(app) and time.monotonic() < until:
            time.sleep(POLL)
        yield me
        busy = len(connectors(app))
        if busy:
            print("%d agent connectors were still busy; they take the fix when they next start" % busy)
    finally:
        if (read(marker) or b"").decode("ascii", "replace") == me:  # never Setup's
            marker.unlink()
        updater.reopen_connectors(app, me)


def swaps(app, build):
    """This build's own swaps, oldest first: a newer build already holds or replaces what an older one was given."""
    found = []
    for folder in sorted((app / "updates").glob("live-fix-*"), key=lambda p: int(p.name.rsplit("-", 1)[1])):
        record = json.loads((folder / "swap.json").read_text(encoding="utf-8"))
        if record["build"] == build:
            found.append((folder, record))
    return found


def server_files(changes):
    return sorted(n for n in changes if n.endswith(".py") and n not in LIVE)


class Open(Exception):
    """ArchHub is open, or the updater is at work: nothing was changed and it can be tried again."""


def refuse_while_open(app, changes):
    late = server_files(changes)
    if late and running(app, "launcher.py"):
        raise Open("ArchHub is open and loads these while it runs: " + ", ".join(late))


def installed(app):
    return (app / "BUILD_ID").read_text(encoding="ascii").strip()


def guarded(app, build, changes, record=None):
    """Screens and start-up files go in at once; server files only with ArchHub closed and the connectors paused."""
    refuse_while_open(app, changes)
    first = {"nodelang/quiet_update.py": -1, "nodelang/launcher.py": 1, STUDIO + "compiled/manifest.json": 2}
    if record is None:  # taking a fix out again: what reads a name goes before what defines it
        first = {name: rank if rank == 2 else -rank for name, rank in first.items()}
    changes = {name: changes[name] for name in sorted(changes, key=lambda name: first.get(name, 0))}
    with connectors_paused(app) if server_files(changes) else contextlib.nullcontext() as marker:
        try:
            lock = updater._locked(app)
            lock.__enter__()
        except ValueError as error:
            raise Open(str(error)) from error
        try:
            if installed(app) != build or any(digest(read(app / n)) != digest(b) for n, (b, _) in changes.items()):
                raise SystemExit("STOPPED: ArchHub was changed by something else meanwhile; nothing changed")
            if marker and (read(app / MARKER) or b"").decode("ascii", "replace") != marker:
                raise SystemExit("STOPPED: an installation started; nothing changed")
            refuse_while_open(app, changes)  # opened again while the connectors finished
            folder = record(changes) if record else None
            try:
                swap(app, changes)
            except Mixed:
                raise
            except BaseException:
                if folder:
                    folder.rename(folder.with_name("failed-" + folder.name))
                raise
        finally:
            lock.__exit__(None, None, None)
    if server_files(changes) and running(app, "launcher.py"):
        print("ArchHub was opened during the swap: it must be closed and opened once more to run one version")
    if any(n.endswith(("/quiet_update.py", "/application_update.py")) for n in changes):
        for pid in running(app, "quiet_update.py"):
            print("the background updater (process %d) keeps the old code until it ends" % pid)
    return folder


def backup(folder, name, before):
    raw = read(folder / name) if before else None
    if digest(raw) != before:
        raise SystemExit("STOPPED: the saved copy is not what was saved: " + name)
    return raw


def refuse_packed(app, files):
    """A loose file beside the body changes nothing: ArchHub reads the one inside it. Gives the files that are not in it."""
    path = app / body.NAME
    if not path.is_file():
        return files
    try:
        whole = body.Body(path)
        with whole._file:
            inside = {name for name in files if name.lower() in whole.files}
            stale = sorted(n for n in inside if digest(whole.read(n.lower())) != digest(files[n]))
    except (ImportError, OSError, ValueError, KeyError) as error:
        raise SystemExit("STOPPED: archhub.body cannot be read (%s); nothing changed" % type(error).__name__) from error
    if stale:
        raise SystemExit("STOPPED: inside archhub.body, which only an update replaces; nothing changed: " + ", ".join(stale))
    return {name: raw for name, raw in files.items() if name not in inside}


def plan(app, base, screens):
    written, first = {}, {}
    for folder, record in swaps(app, installed(app)):
        written.update(record["after"])
        for name, before in record["before"].items():
            first.setdefault(name, backup(folder, name, before))
    files = wanted(base, screens)
    for name, original in first.items():  # a fix taken out of the code again leaves the app too
        if not screens or name.startswith(STUDIO):
            files.setdefault(name, original)
    files = refuse_packed(app, files)
    changes, unknown = {}, []
    for name, after in files.items():
        now = read(app / name)
        if digest(now) == digest(after):
            continue
        original = subprocess.run(["git", "-C", str(PRODUCT.parent), "show", base + ":" + PREFIX + name],
                                  capture_output=True)
        ours = name in written and written[name] == digest(now)
        built = name.startswith(STUDIO + "compiled/")  # Setup's own compiler output is not in git
        as_built = original.returncode == 0 and now is not None and now.replace(b"\r\n", b"\n") == original.stdout.replace(b"\r\n", b"\n")
        if not (ours or built or as_built or (now is None and original.returncode != 0)):
            unknown.append(name)
        changes[name] = (now, after)
    return changes, unknown


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("check", "apply", "undo"))
    parser.add_argument("--app", type=Path, default=Path(os.environ["LOCALAPPDATA"]) / "ArchHub")
    parser.add_argument("--screens", action="store_true")
    parser.add_argument("--when-closed", action="store_true", help="wait for the user to close ArchHub, then swap")
    parser.add_argument("--known", action="append", default=[], help="a changed file already looked at and accepted")
    parser.add_argument("--while-open", action="append", default=[],
                        help="a server file whose change was checked: old and new copies work together")
    args = parser.parse_args()
    LIVE.update(args.while_open)
    app = args.app.resolve()
    while True:
        if args.when_closed:
            while running(app, "launcher.py"):
                time.sleep(POLL)
        try:
            if args.action == "undo":
                undo(app)
            else:
                fix(app, args)
            return
        except Open as error:
            if not args.when_closed:
                raise SystemExit("STOPPED: %s; nothing changed" % error) from error
            time.sleep(POLL)


def undo(app):
    build = installed(app)
    last = swaps(app, build)
    if not last:
        raise SystemExit("nothing to undo on this build")
    folder, record = last[-1]
    changes = {}
    for name, after in record["after"].items():
        now, before = read(app / name), backup(folder, name, record["before"][name])
        if digest(now) == digest(before):
            continue  # already back
        if digest(now) != after:
            raise SystemExit("STOPPED: changed since the swap: " + name)
        changes[name] = (now, before)
    guarded(app, build, changes)
    folder.rename(folder.with_name("undone-" + folder.name))
    print("UNDONE %d files" % len(changes))


def fix(app, args):
    build = installed(app)
    base = git("rev-parse", "--verify", build.rsplit("-", 1)[1] + "^{commit}").decode().strip()
    if git("merge-base", base, "HEAD").decode().strip() != base:
        raise SystemExit("STOPPED: this checkout is older than the installed build or beside it; nothing changed")
    marker = read(app / "updates" / "staged.json")
    staged = json.loads(marker) if marker else {}
    if staged.get("build_id") == build and staged.get("phase") != "confirmed":
        raise SystemExit("STOPPED: open ArchHub once first, so its new build is confirmed; nothing changed")
    changes, unknown = plan(app, base, args.screens)
    unknown = [n for n in unknown if n not in args.known]
    for name in changes:
        print(("UNKNOWN " if name in unknown else "swap    ") + name)
    if unknown:
        raise SystemExit("STOPPED: files on this PC were changed by something else; nothing changed")
    if args.action == "check" or not changes:
        print("%d files to swap on build %s" % (len(changes), build))
        return

    def record(changes):
        folder = app / "updates" / ("live-fix-%d" % time.time_ns())
        for name, (before, _) in changes.items():
            if before is not None:
                replace(folder / name, before)
        replace(folder / "swap.json", json.dumps({
            "build": build, "revision": git("rev-parse", "HEAD").decode().strip(),
            "before": {n: digest(b) for n, (b, _) in changes.items()},
            "after": {n: digest(a) for n, (_, a) in changes.items()}}, indent=1).encode())
        return folder
    folder = guarded(app, build, changes, record)
    print("SWAPPED %d files; the old ones are in updates/%s" % (len(changes), folder.name))


if __name__ == "__main__":
    main()
