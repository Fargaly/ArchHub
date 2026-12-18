"""The existing court write guard, shared by release entrypoints and their Python children."""
from __future__ import annotations

import atexit
import importlib.util
import json
import os
import re
from pathlib import Path
import runpy
import subprocess
import sys
import threading

def _profile_path(path):
    target = os.path.normcase(os.path.realpath(os.fsdecode(path)))
    if target.startswith("\\\\?\\unc\\"):
        return "\\\\" + target[8:]
    return target.removeprefix("\\\\?\\")


def _real_profile_paths():
    if os.name == "nt":
        import winreg
        # Logon values are independent of the redirected process environment.
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Volatile Environment") as key:
            home = Path(winreg.QueryValueEx(key, "USERPROFILE")[0])
            local = Path(winreg.QueryValueEx(key, "LOCALAPPDATA")[0])
    else:
        import pwd
        home = Path(pwd.getpwuid(os.getuid()).pw_dir)
        local = home / ".local" / "share"
    return tuple(_profile_path(path) for path in (
        home / ".archhub", local / "ArchHub" / "governance"))


def _deny_profile_write(event, args, protected, attempts):
    if event == "open":
        path, mode, flags = args
        if not (set(mode or "") & set("wax+") or (flags or 0) & (
                os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)):
            return
        paths = (path,)
    elif event in ("os.rename", "os.link", "os.symlink"):
        paths = args[:2]
    elif event in ("os.remove", "os.rmdir", "os.mkdir", "os.chmod", "os.chown", "os.utime",
                   "os.truncate", "sqlite3.connect"):
        paths = args[:1]
    else:
        return
    for path in paths:
        if not isinstance(path, (str, bytes, os.PathLike)):
            continue
        target = _profile_path(path)
        if any(target == root or target.startswith(root + os.sep) for root in protected):
            attempts.append((event, target))
            raise AssertionError("court refused a write to the real profile: " + target)



_HARNESS_READS = []


class harness_reads:
    """The harness's own profile-leak scan (conftest testiso_run) lists the real profile to prove nothing was written;
    inside this block the read guard stands aside. Writes stay refused."""

    def __enter__(self):
        _HARNESS_READS.append(True)

    def __exit__(self, *exc):
        _HARNESS_READS.pop()


def _deny_profile_read(event, args, roots, allowed, attempts):
    """Courts never open, list or run anything of the installed app (its binaries, its data): the same audit hook
    as the write guard, for the roots in ARCHHUB_PROFILE_GUARD_READ_ROOTS minus ARCHHUB_PROFILE_GUARD_READ_ALLOW."""
    writing = False
    if event == "open":
        paths = args[:1]
        mode, flags = (args[1] if len(args) > 1 else "") or "", (args[2] if len(args) > 2 else 0) or 0
        writing = bool(set(str(mode)) & set("wax+") or flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC
                                                                 | os.O_APPEND))
    elif event in ("os.listdir", "os.scandir", "os.startfile"):
        paths = args[:1]
    elif event == "subprocess.Popen":
        executable, argv = args[0], args[1]
        words = list(argv) if isinstance(argv, (list, tuple)) else [argv]
        paths = [executable, *(words[:1] if not isinstance(argv, str) else [])]  # a command line: by its tokens
        # A shell child (cmd /c type <file>, pwsh -c Get-Content <file>, bash -c cat <file>) reaches files through
        # its arguments: any argument naming a path under a root is judged as that path (Codex review 4 #6).
        for word in [*words[1:], *(words[:1] if isinstance(argv, str) else [])]:
            text = os.path.normcase(os.fsdecode(word).replace("/", "\\")) if isinstance(
                word, (str, bytes, os.PathLike)) else ""
            for root in roots:
                at = text.find(root)
                while at >= 0:
                    paths.append(re.split(r"[\"'\s;&|<>]", text[at:], maxsplit=1)[0])
                    at = text.find(root, at + 1)
    else:
        return
    for path in paths:
        if not isinstance(path, (str, bytes, os.PathLike)):
            continue
        try:
            target = _profile_path(path)
        except (OSError, ValueError):
            target = os.path.normcase(os.fsdecode(path))  # not resolvable: judged as typed
        inside = any(target == root or target.startswith(root + os.sep) for root in roots)
        permitted = not writing and any(target == allow or target.startswith(allow + os.sep) for allow in allowed)
        if inside and not permitted:
            attempts.append((event, target))
            raise AssertionError("court refused to use the installed app's files: " + target)


def mark_test_processes():
    """Propagate attribution through the existing Python-child entrypoint, including grandchildren."""
    marker = os.environ.get('ARCHHUB_TEST_RUN_ID')
    if not marker or getattr(subprocess.Popen, '_archhub_test_marked', False):
        return
    registry = os.environ.get('ARCHHUB_TEST_PROCESS_DIR')

    def register(pid):
        if registry:
            directory = Path(registry)
            directory.mkdir(parents=True, exist_ok=True)
            (directory / (str(pid) + '.json')).write_text(json.dumps({
                'test_run_id': marker, 'writer_pid': pid,
                'writer_session': marker + ':' + str(pid)}), encoding='utf-8')

    register(os.getpid())

    class MarkedProcess(subprocess.Popen):
        _archhub_test_marked = True

        def __init__(self, args, *positional, **kwargs):
            env = dict(os.environ if kwargs.get('env') is None else kwargs['env'])
            env['ARCHHUB_TEST_RUN_ID'] = marker
            if registry:
                env['ARCHHUB_TEST_PROCESS_DIR'] = registry
            kwargs['env'] = env
            if isinstance(args, (list, tuple)) and not kwargs.get('shell'):
                args = command(args, mark_only=True)
            super().__init__(args, *positional, **kwargs)
            register(self.pid)

    subprocess.Popen = MarkedProcess


def comtypes_run_cache():
    """A court's typelib wrappers go to one cache beside its guard log, never into the interpreter's comtypes/gen
    (comtypes.client.gen_dir, https://comtypes.readthedocs.io/en/stable/client.html#gen-dir). Every guarded process
    runs this file first (install, or the --marker-only child entrypoint), so children and grandchildren share it."""
    log = os.environ.get("ARCHHUB_PROFILE_GUARD_LOG")
    if os.name != "nt" or not log or importlib.util.find_spec("comtypes") is None:
        return
    cache = Path(log).parent / "comtypes-gen"
    cache.mkdir(parents=True, exist_ok=True)
    from comtypes import client, gen
    client.gen_dir = str(cache)
    gen.__path__ = [str(cache)]  # wrappers already in the interpreter are generated again here


comtypes_run_cache()
_INSTALLED = False


def install(log=None, *, protected=()):
    global _INSTALLED
    mark_test_processes()
    comtypes_run_cache()
    if _INSTALLED:
        return
    roots = (*_real_profile_paths(), *(_profile_path(path) for path in protected),
             *(_profile_path(path) for path in
               json.loads(os.environ.get("ARCHHUB_PROFILE_GUARD_ROOTS", "[]"))))
    read_roots = tuple(_profile_path(path) for path in json.loads(os.environ.get("ARCHHUB_PROFILE_GUARD_READ_ROOTS", "[]")))
    read_allowed = tuple(_profile_path(path) for path in
                         json.loads(os.environ.get("ARCHHUB_PROFILE_GUARD_READ_ALLOW", "[]")))
    receipt = Path(os.environ.get("ARCHHUB_PROFILE_GUARD_LOG") or log)
    os.environ["ARCHHUB_PROFILE_GUARD_LOG"] = str(receipt)
    receipt.parent.mkdir(parents=True, exist_ok=True)
    attempts = []
    isolated_state = os.environ.get("ARCHHUB_TEST_STATE_DIR")
    outage = Path(isolated_state) / "account-outage.active" if isolated_state else None
    browser_switch = outage.parent / "account-browser-launch.observe" if outage else None
    def deny(event, args):
        if (event == "webbrowser.open" and browser_switch and browser_switch.is_file()
                and threading.current_thread().name == "archhub-cloud-signin-browser"):
            # One byte per attempt. The audit arguments contain the private URL.
            with browser_switch.with_suffix(".count").open("ab") as stream:
                stream.write(b"1")
        if event == "http.client.connect" and outage and outage.is_file():
            connection, host, _port = args
            # A proxy may carry TLS to the original account host.
            target = getattr(connection, "_tunnel_host", None) or host
            if target in ("api.archhub.io", "archhub-cloud.fly.dev"):
                (outage.parent / "account-outage.observed").touch()
                raise ConnectionRefusedError("Account connection disabled for this isolated QA run")
        try:
            _deny_profile_write(event, args, protected=roots, attempts=attempts)
            if read_roots and not _HARNESS_READS:
                _deny_profile_read(event, args, read_roots, read_allowed, attempts)
        except AssertionError:
            with receipt.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(attempts[-1]) + "\n")
            raise
    sys.addaudithook(deny)
    _INSTALLED = True
    def finish():
        if attempts or (receipt.exists() and receipt.stat().st_size):
            print("PROFILE-WRITE-GUARD: refused protected write", file=sys.stderr, flush=True)
            sys.stdout.flush()
            os._exit(3)
    atexit.register(finish)


def command(parts, *, mark_only=False):
    """Keep interpreter flags, including -I/-E, and install before any application import."""
    parts = [str(part) for part in parts]
    if Path(parts[0]).name.lower() not in ("python", "python.exe", "python3", "python3.exe"):
        return parts
    index = 1
    while index < len(parts) and parts[index] in ("-I", "-E", "-s", "-B", "-u"):
        index += 1
    if index == len(parts) or parts[index] in ('--version', '-V', '-VV', '--help', '-h', '-?'):
        return parts
    if index < len(parts) and parts[index] == str(Path(__file__).resolve()):
        return parts
    if index < len(parts) and parts[index] == "-c":
        installer = "mark_test_processes" if mark_only else "install"
        prefix = "import runpy; runpy.run_path(" + repr(str(Path(__file__).resolve())) + ")[" + repr(installer) + "]();\n"
        return [*parts[:index], "-c", prefix + parts[index + 1], *parts[index + 2:]]
    return [*parts[:index], str(Path(__file__).resolve()), *(["--marker-only"] if mark_only else []), *parts[index:]]


if __name__ == "__main__":
    arguments = sys.argv[1:]
    if arguments[:1] == ["--profile"]:
        profile = Path(arguments[1]).resolve()
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from real_app_check import isolated_env
        isolated = isolated_env(dict(os.environ), profile)
        os.environ.clear()
        os.environ.update(isolated)
        arguments = arguments[2:]
    if arguments[:1] == ["--marker-only"]:
        arguments = arguments[1:]
        mark_test_processes()
    else:
        install()
    target, *args = arguments
    if (warm_trace := os.environ.pop("ARCHHUB_F38_WARM_CLOSE_TRACE", None)) and Path(target).name == "launcher.py":
        from f38_warm_close import observe_worker
        observe_worker(warm_trace)
    sys.argv = [target, *args]
    if target in ("-c", "-m") and not sys.flags.safe_path:
        sys.path[0] = os.getcwd()
    if target == "-c":
        raise SystemExit(subprocess.call(command([sys.executable, "-c", *args])))
    elif target == "-m":
        sys.argv = [args[0], *args[1:]]
        runpy.run_module(args[0], run_name="__main__", alter_sys=True)
    else:
        sys.path.insert(0, str(Path(target).resolve().parent))
        runpy.run_path(target, run_name="__main__")
