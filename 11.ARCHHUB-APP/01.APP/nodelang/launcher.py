"""ArchHub desktop launcher, with persistent state for this Windows user.

This is the sole installed Qt entry. Normal state is selected beneath
%LOCALAPPDATA%/ArchHub. Historical stores are migration inputs only.
Explicit fixture runs select ARCHHUB_TEST_STATE_DIR and never publish the
machine's active pointer. Closing keeps it in the tray by default; Quit exits.
"""
import ctypes
import faulthandler
import os, sys, time, traceback
from pathlib import Path
_recovery_root = Path(__file__).resolve().parents[1]
_recovery_record = _recovery_root / '.setup-recovery/transaction.json'
_recovered, _recovery_refusal, _recovery_busy = False, None, False
# The copy beside the record is complete even when an update stopped halfway; the installed one stands in when
# that copy is missing or damaged, so a whole app still opens.
for _recovery_name in ('.setup-recovery/recover.py', 'nodelang/host_addin_retarget.py'):
    _recovery_reader = _recovery_root / _recovery_name
    if (not _recovery_reader.is_file()
            or any(_part.is_symlink() or _part.is_junction() for _part in (_recovery_reader, _recovery_reader.parent))
            or (_recovery_reader.name == 'recover.py' and _recovery_reader.stat().st_nlink > 1)):
        continue  # a copy that lies elsewhere, or is also a file elsewhere, is not ours to run
    import importlib.util
    _recovery_spec = importlib.util.spec_from_file_location('archhub_setup_recovery', _recovery_reader)
    _recovery = importlib.util.module_from_spec(_recovery_spec)
    try:
        _recovery_spec.loader.exec_module(_recovery)
        _recover_at_start = _recovery.recover_at_start
    except Exception as _recovery_damage:  # noqa: BLE001 - half a file can fail in any way; it is told below
        _recovery_refusal = _recovery_damage
        continue
    try:
        _recovered, _recovery_refusal = _recover_at_start(_recovery_root), None
    except (OSError, ValueError) as _recovery_error:
        _recovery_refusal, _recovery_busy = _recovery_error, isinstance(_recovery_error, _recovery.InstallBusy)
    break
if _recovery_busy or (not _recovered and _recovery_record.exists()):
    ctypes.windll.user32.MessageBoxW(
        None, "An ArchHub update is being installed.\n\nOpen ArchHub again in a few minutes. Your work is not affected."
        if _recovery_busy else
        "ArchHub cannot open because an update stopped before it was finished, and the previous version is not back yet.\n\n"
        "Restart Windows and open ArchHub again. If this message returns, run ArchHub Setup again. "
        "Your work is not affected.\n\n" + str(_recovery_refusal or ""), "ArchHub", 0x30)
    raise SystemExit(3 if _recovery_busy else 1)
if _recovered:
    from subprocess import list2cmdline  # Windows execv joins arguments unquoted: a folder with a space would split
    # The form _desktop_launch_is_admitted knows, so a later launch finds this window.
    os.execv(sys.executable, [list2cmdline([part]) for part in (
        sys.executable, '-E', '-s', str(Path(__file__).resolve()), *sys.argv[1:])])

# This machine's documented QtWebEngine failure: GPU compositing
# collapses the render process and takes the whole window down with no
# Python traceback. Software rendering is the fix that held.
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")
os.environ.setdefault("QT_OPENGL", "software")
# OpenCode is a Bun program: when it crashes, Bun uploads a report through a visible powershell
# (bun.report). DO_NOT_TRACK=1 turns that upload off for every agent this app starts.
os.environ.setdefault("DO_NOT_TRACK", "1")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nodelang.body import damage as _body_damage
if _damage := _body_damage(_recovery_root):
    ctypes.windll.user32.MessageBoxW(
        None, "ArchHub cannot open because its main file, archhub.body, is damaged.\n\n"
        "Run ArchHub Setup again to repair it. Your work is not affected.\n\n" + _damage, "ArchHub", 0x30)
    raise SystemExit(1)
# Windowless app: every child it starts (and Python's own `cmd /c ver`) gets no console window.
from nodelang.hidden_children import install as _hide_children
_hide_children()
from nodelang.user_paths import state_directory
from nodelang.quiet_update import install_hotfix_imports as _install_hotfix_imports
_hotfix_imports = _install_hotfix_imports(state_directory(), Path(__file__).resolve().parents[1],
                                           recover_unconfirmed=True)

# pythonw has no console: stdout/stderr vanish and a crash is invisible.
# Everything this launcher says goes to a file the founder can open.
_log_dir = state_directory()
_log_dir.mkdir(parents=True, exist_ok=True)
_log_dir = _log_dir / "logs"
_log_dir.mkdir(parents=True, exist_ok=True)
_log_path = _log_dir / "launcher.log"
_bootstrap_log = open(_log_path, "a", encoding="utf-8", buffering=1)
_log = _bootstrap_log
sys.stdout = _log
sys.stderr = _log
_boot_deadline = None


def _launcher_parameter(key):
    from nodelang.library_engines import LIBRARY_ITEM_ENGINES
    return LIBRARY_ITEM_ENGINES['tool_workshop']['params'][key]


def _launcher_seconds(key):
    return _launcher_parameter(key) / 1000


def _arm_boot_watchdog():
    if _boot_deadline is not None:
        faulthandler.dump_traceback_later(
            max(0.001, _boot_deadline - time.monotonic()), file=_log, exit=True)


def _start_boot_phase(label, *, timeout_seconds=90.0):
    global _boot_deadline
    print("  startup    : begin %s (deadline %.1fs)" % (label, timeout_seconds), flush=True)
    _boot_deadline = time.monotonic() + timeout_seconds
    _arm_boot_watchdog()


def _finish_boot_phase(label):
    global _boot_deadline
    faulthandler.cancel_dump_traceback_later()
    _boot_deadline = None
    print("  startup    : finished " + label, flush=True)


def _follow_boot_log_rotation(stream):
    faulthandler.enable(file=stream)
    # Rotation must never leave the current launcher.log empty, even if the
    # boot stops before the next ordinary print. Keep the original deadline.
    stream.write("  startup    : log continued after rotation\n")
    stream.flush()
    _arm_boot_watchdog()


# Imports and profile preflight used to run before the first logged line.
# A deadline leaves the stack in this same log; SQLite keeps its crash recovery.
_start_boot_phase("prepare desktop")
# Size-capped with three older copies (launcher.log.1..3); it grew forever.
try:
    from nodelang.log_rotation import LAUNCHER_LOG_BYTES, LOG_KEEP, RotatingLog, rotate as _rotate_log
    _log = RotatingLog(_log_path, on_rotate=_follow_boot_log_rotation)
    # brain.log has no writer in this release; an old one is capped, never grown.
    _rotate_log(_log_dir / "brain.log", LAUNCHER_LOG_BYTES, LOG_KEEP)
except Exception:
    # A half-applied update still leaves a log to read (the check below names it).
    _log = _bootstrap_log
sys.stdout = _log
sys.stderr = _log
if _log is not _bootstrap_log:
    faulthandler.cancel_dump_traceback_later()
    _bootstrap_log.close()
    _arm_boot_watchdog()
print("  startup    : prepare desktop logging ready", flush=True)


def _require_complete_local_update(app_dir):
    # The existing local updater writes this reservation before replacing the
    # launcher, then publishes the remaining files while launch/store fences
    # are held. Keep it on any interrupted update until rollback or completion.
    if (app_dir / 'local-update.pending.json').exists():
        print('ArchHub update is incomplete. Resume its recorded update or rollback before opening.', flush=True)
        raise SystemExit(2)


_require_complete_local_update(Path(__file__).resolve().parents[1])


# pythonw has no console and stdout is the log file above, so a boot that
# refuses -- Qt missing, WebEngine refusing the GPU, a port held -- was a
# window that never opened and a colleague with nothing to send. The log
# keeps the full traceback; the colleague gets its last line and where the
# log is, in a box he can read.
def _message_box(message, *, blocking=True, timeout_ms=45000, quit_event=None):
    """The only window a person without a console ever sees.

    Every refusal on the boot path goes through here. A launch that ends
    without one is a double-click that did nothing, and the colleague is left
    with nothing to read and nothing to send.
    """
    def _show():
        try:
            import ctypes
            user32 = ctypes.windll.user32
            timeout_box = getattr(user32, "MessageBoxTimeoutW", None)
            if timeout_box is not None:
                timeout_box(0, message, 'ArchHub', 0x10, 0, int(timeout_ms))
            else:
                user32.MessageBoxW(0, message, 'ArchHub', 0x10)
            return True
        except Exception:
            return False

    if not blocking:
        import threading
        done = threading.Event()

        def _run():
            try:
                _show()
            finally:
                done.set()

        threading.Thread(target=_run, name="archhub-refusal-message", daemon=True).start()
        return done
    try:
        return _show()
    except Exception:
        return False


def _boot_refusal_message(kind, value):
    import traceback as _traceback
    last = ''.join(_traceback.format_exception_only(kind, value)).strip().splitlines()[-1]
    message = 'ArchHub could not open.' + chr(10) + chr(10) + last[:300]
    message += chr(10) + chr(10) + 'The full log is at:' + chr(10) + str(_log_path)
    message += chr(10) + chr(10) + 'Share that log when requesting support.'
    return message


def _qt_event_loop_running():
    probe = globals().get("_qt_app_event_loop_active")
    if callable(probe):
        try:
            return bool(probe())
        except Exception:
            return False
    try:
        from PyQt6.QtCore import QAbstractEventDispatcher, QCoreApplication
        if QCoreApplication.instance() is None:
            return False
        return QAbstractEventDispatcher.instance() is not None
    except Exception:
        return False


def _tell_the_person(kind, value, tb):
    traceback.print_exception(kind, value, tb)
    try:
        delivered = _message_box(
            _boot_refusal_message(kind, value),
            blocking=not _qt_event_loop_running(),
        )
        if delivered is False:
            print("  startup    : boot refusal notice was not displayed; see %s" % _log_path, flush=True)
    except Exception as error:
        print("  startup    : could not display boot refusal: %s" % error, flush=True)
sys.excepthook = _tell_the_person
print("=== launch", time.strftime("%Y-%m-%d %H:%M:%S"), "===")
faulthandler.enable(file=_log)

def _windows_desktop_name():
    """Read this thread's desktop; do not switch or close its borrowed handle."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentThreadId.argtypes = []
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    user32.GetThreadDesktop.argtypes = [wintypes.DWORD]
    user32.GetThreadDesktop.restype = wintypes.HANDLE
    user32.GetUserObjectInformationW.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
        wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    user32.GetUserObjectInformationW.restype = wintypes.BOOL
    handle = user32.GetThreadDesktop(kernel32.GetCurrentThreadId())
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    name = ctypes.create_unicode_buffer(256)
    needed = wintypes.DWORD()
    if not user32.GetUserObjectInformationW(
            handle, 2, name, ctypes.sizeof(name), ctypes.byref(needed)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not name.value:
        raise RuntimeError("Windows desktop identity is unavailable")
    return name.value


def _require_desktop_state_custody(selected_state, normal_state):
    """Automation desktops may open isolated state, never normal user custody."""
    if os.name != "nt":
        return
    desktop = _windows_desktop_name()
    if desktop.casefold() == "default":
        return
    selected, normal = Path(selected_state).resolve(), Path(normal_state).resolve()
    if (selected == normal or selected.is_relative_to(normal)
            or normal.is_relative_to(selected)):
        raise RuntimeError(
            "ArchHub refused normal user state on an isolated Windows desktop. "
            "Open ArchHub from the Windows Start menu on your normal desktop. "
            "Automation requires a separate ARCHHUB_TEST_STATE_DIR outside user state.")


state_dir = state_directory()
try:
    _require_desktop_state_custody(
        state_dir, Path(os.environ["LOCALAPPDATA"]) / "ArchHub")
except Exception as refusal:
    print("  desktop    : launch refused: %s" % refusal, flush=True)
    raise SystemExit(4)
state_dir.mkdir(parents=True, exist_ok=True)

def idle_or_away() -> bool:
    """Use BABOOM's input-age reader; unknown presence never permits focus theft."""
    import math
    try:
        from nodelang.baboom_native_companion import desktop_input_idle_seconds
        age = desktop_input_idle_seconds()
        return math.isfinite(age) and age >= 2.0
    except (ImportError, OSError, AttributeError, TypeError, ValueError):
        return False


def _force_foreground(handle, *, explicit_activation=False) -> bool:
    """Reserve Windows' forced-focus workaround for an idle, requested restore."""
    if not explicit_activation:
        return False
    if idle_or_away():
        try:
            import ctypes as _ct
            user32 = _ct.windll.user32
            kernel32 = _ct.windll.kernel32
            handle = int(handle)
            if not handle:
                return False
            SW_RESTORE = 9
            if user32.IsIconic(handle):
                user32.ShowWindow(handle, SW_RESTORE)
            user32.ShowWindow(handle, SW_RESTORE)
            ours = kernel32.GetCurrentThreadId()
            front = user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), None)
            attached = bool(front and front != ours
                            and user32.AttachThreadInput(front, ours, True))
            try:
                user32.BringWindowToTop(handle)
                user32.SetForegroundWindow(handle)
                user32.SetActiveWindow(handle)
            finally:
                if attached:
                    user32.AttachThreadInput(front, ours, False)
            return bool(user32.IsWindowVisible(handle))
        except Exception:
            return False
    return False


def _front_running_archhub():
    """Bring an ArchHub window already on this desktop to the front.

    Launching ArchHub while it lives in the tray must SHOW it (Chrome,
    Claude Desktop): the founder double-clicked the icon and saw nothing
    (2026-09-04, the studio window sat hidden behind close-to-tray).
    True means a window of ours was found and raised.
    """
    try:
        import ctypes as _ct
        _u = _ct.windll.user32
        _shown = []

        def _each(handle, _lparam):
            length = _u.GetWindowTextLengthW(handle)
            title = _ct.create_unicode_buffer(length + 1)
            _u.GetWindowTextW(handle, title, length + 1)
            klass = _ct.create_unicode_buffer(256)
            _u.GetClassNameW(handle, klass, 256)
            if title.value == "ArchHub" and "QWindowIcon" in klass.value:
                # Same Windows foreground rule as the tray click: without the
                # input-queue attach the call is refused and the button blinks.
                # Just after a click it is skipped: a window still hidden in the tray was not brought to the front.
                if _force_foreground(handle, explicit_activation=True) or _u.IsWindowVisible(handle):
                    _shown.append(handle)
            return True

        _u.EnumWindows(_ct.WINFUNCTYPE(_ct.c_bool, _ct.c_void_p, _ct.c_void_p)(_each), 0)
        return bool(_shown)
    except Exception:
        return False


def _held_port_outcome(port, front_running_archhub, tell_the_person):
    """Answer a held lock port with words, never with a silent exit.

    A colleague double-clicked ArchHub on a machine where the port was
    already taken -- a copy left running under another account, a stale
    process, any program that happened to sit on it -- and got nothing at
    all: no window, no message, every single time. Two different situations
    hide behind one refusal to bind, and each needs its own answer.
    """
    if front_running_archhub():
        return "another ArchHub is already running; brought its window to the front"
    tell_the_person(
        ("ArchHub is already open, or port %d on this machine is being used by "
         "another program." % port if port else "ArchHub is already open.")
        + chr(10) + chr(10)
        + "Nothing was found to bring to the front, so ArchHub stopped here "
          "rather than fight the other copy for the same graph."
        + chr(10) + chr(10)
        + "Open the existing ArchHub from its tray icon. If its window and "
          "tray are missing, the background instance needs recovery before "
          "another launch. Do not change the lock port or start another copy "
          "against the same user data."
    )
    return ("port %d is held and no ArchHub window answered; the person was told "
            "to recover the existing instance without changing its lock port" % port)


def _launcher_profile(environment):
    from nodelang.profile_instance import profile_identity
    return profile_identity(environment)


from dataclasses import dataclass

@dataclass(frozen=True, slots=True)
class MachinePipePeer:
    """Owner-local OS observation; never a request field or graph permission."""
    pid: int
    created_at: float
    executable: str = ""
    argv: tuple[str, ...] = ()
    cwd: str = ""

def _observe_machine_process(pid):
    """OS observation only; never accept process metadata from the request."""
    try:
        import psutil
    except ImportError as error:
        print("startup: process observation unavailable (%s)" % type(error).__name__, file=sys.stderr)
        # Launch metadata is optional for the minimal OS pipe-peer identity.
        # Browser/desktop admission still requires a complete observation.
        return None
    try:
        process = psutil.Process(pid)
        created = process.create_time()
        argv = tuple(process.cmdline())
        if (not argv or len(argv) > 128 or any(type(arg) is not str for arg in argv)
                or sum(len(arg) for arg in argv) > 16384):
            return None
        peer = MachinePipePeer(pid, created, str(Path(process.exe()).resolve()),
                               argv, str(Path(process.cwd()).resolve()))
        if psutil.Process(pid).create_time() != created:
            return None
        return peer
    except (psutil.Error, OSError, ValueError) as error:
        print("startup: process observation failed (%s)" % type(error).__name__, file=sys.stderr)
        return None

def _desktop_launch_is_admitted(peer, *, product_root=None, python_executable=None):
    """Trusted launch shape, not a human-gesture or same-user isolation proof."""
    if (type(peer) is not MachinePipePeer or not peer.executable or not peer.argv or not peer.cwd
            or type(peer.argv) is not tuple or any(type(arg) is not str for arg in peer.argv)):
        return False
    root = Path(product_root) if product_root is not None else (
        Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parents[1])
    def canonical(path):
        return os.path.normcase(str(Path(path).resolve()))
    executable = canonical(peer.executable)
    args = peer.argv[1:]
    if executable == canonical(root / "ArchHub.exe"):
        return args == ("--desktop-worker",)
    python = python_executable if python_executable is not None else sys.executable
    trusted_python = {canonical(root / ".venv/Scripts/python.exe"),
                      canonical(root / ".venv/Scripts/pythonw.exe")}
    interpreter_paths = [Path(python)]
    if python_executable is None:
        interpreter_paths.append(Path(getattr(sys, "_base_executable", sys.executable)))
    for interpreter in interpreter_paths:
        if interpreter.name.casefold() in {"python.exe", "pythonw.exe"}:
            # Windows venv redirectors can report the base interpreter image
            # while argv[0] names the venv. Never trust argv[0] as image proof.
            trusted_python.update(canonical(interpreter.with_name(name))
                                  for name in ("python.exe", "pythonw.exe"))
        elif interpreter.name.casefold() in {"python", "python3"}:
            trusted_python.add(canonical(interpreter))
    if executable not in trusted_python:
        return False
    if len(args) == 1 and Path(args[0]).is_absolute():
        return canonical(args[0]) == canonical(root / "nodelang/launcher.py")
    if len(args) == 3 and args[:2] == ("-E", "-s") and Path(args[2]).is_absolute():
        # Exact installed VBS launch. Forwarded Qt/plugin or Python options are
        # not application arguments and do not gain Desktop mint authority.
        return canonical(args[2]) == canonical(root / "nodelang/launcher.py")
    if (len(args) == 4 and args[:2] == ("-E", "-s") and args[3] in ("--silent", "--tray", "--baboom")
            and Path(args[2]).is_absolute()):
        # The same installed VBS launch with one launch flag: --silent (Startup shortcut), --tray (the update
        # relaunch), --baboom (Ask BABOOM). A flag only picks the first view; it gains no other authority.
        return canonical(args[2]) == canonical(root / "nodelang/launcher.py")
    return args == ("-m", "nodelang.desktop") and canonical(peer.cwd) == canonical(root)

def _verified_launch_owner(port):
    """Refuse argv delivery unless the listener is this user's exact launcher."""
    import psutil
    try:
        current = psutil.Process()
        for connection in psutil.net_connections(kind='tcp'):
            if (connection.status != psutil.CONN_LISTEN or not connection.pid
                    or connection.laddr != ('127.0.0.1', port)):
                continue
            owner = psutil.Process(connection.pid)
            if (owner.username() != current.username() or
                    _launcher_profile(owner.environ()) != _launcher_profile(os.environ)):
                return None
            observed = _observe_machine_process(connection.pid)
            if observed is not None and _desktop_launch_is_admitted(observed,
                    product_root=Path(__file__).resolve().parents[1]):
                return owner
    except (psutil.Error, OSError, ValueError) as error:
        print("  startup    : could not inspect existing owner: %s" % error, flush=True)
        return None
    return None


def _lock_takeover_decision(owner_admitted, owner_running, answers, age_seconds, listener_present):
    """One launcher. A dead or silent holder is replaced; a live answering one stays.

    A foreign program on the lock port is left alone. A launcher that has not
    had time to open its server is left alone so a slow boot is not killed.
    """
    if owner_admitted and owner_running and answers:
        return "leave"
    if owner_admitted and owner_running and age_seconds < 45:
        return "leave"
    if owner_admitted and owner_running:
        return "stop"
    if not listener_present:
        return "bind"
    return "leave"


def _lock_listener_present(port):
    import psutil
    try:
        for connection in psutil.net_connections(kind="tcp"):
            if (connection.status == psutil.CONN_LISTEN
                    and connection.laddr == ("127.0.0.1", port)):
                return True
    except (psutil.Error, OSError):
        return True
    return False


def _holder_answers(port, state_dir):
    """True when this user's launcher is up and its loopback server answers."""
    owner = _verified_launch_owner(port)
    if owner is None:
        return False
    try:
        if not owner.is_running():
            return False
    except Exception:
        return False
    try:
        text = (Path(state_dir) / "nograph-http-port").read_text(encoding="ascii")
        http_port = int(text.strip())
    except (OSError, ValueError):
        return False
    if not 1 <= http_port <= 65535 or http_port == port:
        return False
    import urllib.request
    try:
        with urllib.request.urlopen(
                "http://127.0.0.1:%d/api/alive" % http_port,
                timeout=_launcher_seconds("account_http_ms")) as response:
            return response.status == 204
    except (OSError, ValueError):
        return False


def _launcher_family_pids(process):
    """This process, its parents, and its children.

    .venv\\Scripts\\pythonw.exe is a redirector. It stays as the parent, with the
    same command line as the interpreter that actually runs this file, and it
    puts that interpreter in a job that is destroyed when the redirector exits.
    Stopping the redirector as a second launcher stops the only launch.
    """
    import psutil
    protected = set()
    try:
        protected.add(process.pid)
    except (psutil.Error, OSError):
        return protected
    current = process
    while True:
        try:
            parent = current.parent()
        except (psutil.Error, OSError):
            break
        if parent is None or parent.pid in protected:
            break
        protected.add(parent.pid)
        current = parent
    try:
        for child in process.children(recursive=True):
            protected.add(child.pid)
    except (psutil.Error, OSError) as error:
        print("  lock       : could not list child processes: %s" % error, flush=True)
    return protected


def _release_unanswering_holder(port, state_dir):
    """Stop our own launcher when it holds the lock and is not answering.

    Returns True when this launch should bind the port and open the window.
    Revit, AutoCAD, and any other program are never stopped. This process
    chain is never stopped either: that is the launch which must open.
    """
    import psutil
    owner = _verified_launch_owner(port)
    admitted = owner is not None
    running = False
    age = 0.0
    if owner is not None:
        try:
            running = bool(owner.is_running())
            age = max(0.0, time.time() - owner.create_time())
        except (psutil.Error, OSError, ValueError):
            running = False
    decision = _lock_takeover_decision(
        admitted, running, _holder_answers(port, state_dir) if running else False,
        age, _lock_listener_present(port))
    if decision == "bind":
        print("  lock       : no live holder on port %d; opening" % port, flush=True)
        return True
    if decision != "stop" or owner is None:
        return False
    try:
        if owner.pid in _launcher_family_pids(psutil.Process()):
            return False
    except (psutil.Error, OSError):
        return False
    print("  lock       : holder on port %d is not answering; taking over" % port, flush=True)
    try:
        owner.terminate()
        owner.wait(timeout=_launcher_seconds("worker_join_ms"))
    except psutil.TimeoutExpired:
        try:
            owner.kill()
            owner.wait(timeout=_launcher_seconds("quit_watchdog_ms"))
        except (psutil.Error, OSError):
            return False
    except (psutil.Error, OSError):
        return False
    try:
        return not owner.is_running()
    except (psutil.Error, OSError):
        return True


def _exit_while_port_is_held():
    """The port is still held. Leave an answering launcher, and say so when it is not ours."""
    if _holder_answers(_lock_port, state_dir):
        _forward_launch_arguments(_lock_port, sys.argv[1:])
        print("  lock       : live launcher on port %d is answering; leaving it alone" % _lock_port, flush=True)
        raise SystemExit(0)
    _forward_launch_arguments(_lock_port, sys.argv[1:])
    print("  window     : %s"
          % _held_port_outcome(_lock_port, _front_running_archhub, _message_box),
          flush=True)
    raise SystemExit(0)


def _forward_launch_arguments(port, arguments):
    """Deliver a second launch to the existing process without opening a store."""
    import json
    import socket
    payload = json.dumps(list(arguments), ensure_ascii=False).encode('utf-8') + b'\n'
    if len(payload) > 8192:
        return False
    owner = _verified_launch_owner(port)
    if owner is None:
        return False
    try:
        with socket.create_connection(('127.0.0.1', port), 0.5) as connection:
            verified = _verified_launch_owner(port)
            if verified != owner or not owner.is_running():
                return False
            connection.sendall(payload)
        return True
    except OSError:
        return False  # An older launcher still has the same exclusive guard.


def _serve_launch_requests(listener, on_launch):
    """Blocking, bounded IPC; only the Qt thread may activate its window."""
    import json
    import time as ipc_time
    while True:
        try:
            connection, _ = listener.accept()
        except OSError:
            return
        try:
            with connection:
                deadline = ipc_time.monotonic() + 0.5
                payload = b''
                while not payload.endswith(b'\n') and len(payload) <= 8192:
                    remaining = deadline - ipc_time.monotonic()
                    if remaining <= 0:
                        raise ValueError('launch request expired')
                    connection.settimeout(remaining)
                    chunk = connection.recv(8193 - len(payload))
                    if not chunk:
                        break
                    payload += chunk
                arguments = json.loads(payload)
                if (len(payload) > 8192 or type(arguments) is not list or len(arguments) > 128
                        or any(type(value) is not str for value in arguments)):
                    raise ValueError('invalid launch request')
                on_launch(arguments)
        except (OSError, ValueError, UnicodeError):
            continue


# The profile mutex owns the app; an OS-assigned port carries subsequent launches.
import atexit
import socket as _socket
from nodelang.profile_instance import ProfileInstance
_profile_instance = ProfileInstance()
_launch_port_file = Path(state_dir) / "launcher-ipc-port"
def _install_in_progress(state):
    """Setup may be running under the holder; unknown counts as running, so it is never stopped."""
    try:
        from nodelang.quiet_update import _read_stage_marker
        return _read_stage_marker(Path(state) / "updates").get("phase") == "applying"
    except FileNotFoundError:
        return False
    except Exception:
        return True


def _hand_to_profile_holder(port, state, arguments):
    """"forwarded" when the live holder took this launch; "released" when a dead or stuck one is gone.

    A stuck holder still accepts into its socket backlog, so forwarding to it
    dropped every new start until the founder killed it (2026-12-01 14:22).
    """
    if not 1 <= port <= 65535:
        return ""
    if not _install_in_progress(state) and _release_unanswering_holder(port, state):
        return "released"
    return "forwarded" if _forward_launch_arguments(port, arguments) else ""


def _handoff_existing_profile(state, arguments):
    """Reconcile the existing IPC owner before starting another server, even with a fresh mutex."""
    try:
        port = int((Path(state) / 'launcher-ipc-port').read_text(encoding='ascii'))
    except (OSError, ValueError):
        return False
    if not 1 <= port <= 65535 or _verified_launch_owner(port) is None:
        return False
    outcome = _hand_to_profile_holder(port, state, arguments)
    if outcome == 'released':
        return False  # takeover confirmed the previous owner exited
    if outcome == 'forwarded':
        print('  window     : launch handed to the existing profile owner', flush=True)
    else:
        print('  window     : %s' % _held_port_outcome(port, _front_running_archhub, _message_box), flush=True)
    return True  # a failed send never authorises a second server beside a verified owner


if _profile_instance.handle is not None and _handoff_existing_profile(state_dir, sys.argv[1:]):
    _profile_instance.close()
    raise SystemExit(0)

if _profile_instance.handle is None:
    _lock_port = 0
    for _attempt in range(12):
        try:
            _lock_port = int(_launch_port_file.read_text(encoding="ascii"))
            if _hand_to_profile_holder(_lock_port, state_dir, sys.argv[1:]) == "forwarded":
                raise SystemExit(0)
        except (OSError, ValueError) as error:
            print("  lock       : existing profile IPC is not ready (%s)" % type(error).__name__, flush=True)
        time.sleep(_launcher_seconds('instance_retry_ms'))
        _profile_instance = ProfileInstance()
        if _profile_instance.handle is not None:
            break
    if _profile_instance.handle is None:
        print("  lock       : this profile already has a launcher; %s"
              % _held_port_outcome(_lock_port, _front_running_archhub, _message_box), flush=True)
        raise SystemExit(0)
atexit.register(_profile_instance.close)
_instance_lock = _socket.socket()
_instance_lock.bind(("127.0.0.1", 0))
_instance_lock.listen(8)
_lock_port = _instance_lock.getsockname()[1]
_launch_port_file.write_text(str(_lock_port), encoding="ascii")

import subprocess as _update_preboot_process
# Apply the verified installer after the previous desktop owner has closed.
# No synchronous network download belongs on the application startup path.
_staged = {}
try:
    from nodelang.quiet_update import apply_staged as _apply_staged, automatic_updates as _automatic_updates, begin_update_boot
    _staged = begin_update_boot(state_dir, Path(__file__).resolve().parents[1])
    if _staged.get("rolled_back"):
        print("  update     : %s" % _staged.get("reason"), flush=True)
        try:
            _instance_lock.close()
            _profile_instance.close()
            _update_preboot_process.Popen(["wscript.exe", str(Path(__file__).resolve().parents[1] / "ArchHub.vbs")],
                close_fds=True, creationflags=getattr(_update_preboot_process, "CREATE_NO_WINDOW", 0))
        except Exception as _rollback_relaunch_refusal:
            print("  update     : restored; relaunch failed (%s). Reopen ArchHub; recovery is retained." % type(_rollback_relaunch_refusal).__name__, flush=True)
            raise SystemExit(1) from None
        raise SystemExit(0)
    if _staged.get("status") == "applying":
        print("  update     : previous installation is unresolved; recovery and installer retained. Startup refused.", flush=True)
        raise SystemExit(1)
    if _staged.get("staged") and _staged.get("status") == "staged" and (
            _staged.get("requested") is True or _automatic_updates(state_dir)):
        _applied = _apply_staged(state_dir, Path(__file__).resolve().parents[1])  # cancels the boot watchdog for Setup
        _start_boot_phase("prepare desktop")  # Setup has returned; the rest of startup is bounded again
        if _applied.get("rolled_back"):
            print("  update     : install failed: %s" % _applied.get("reason"), flush=True)
            try:
                _instance_lock.close()
                _profile_instance.close()
                _update_preboot_process.Popen(["wscript.exe", str(Path(__file__).resolve().parents[1] / "ArchHub.vbs"), *[a for a in sys.argv[1:] if a in ("--tray", "--silent")]], close_fds=True, creationflags=getattr(_update_preboot_process, "CREATE_NO_WINDOW", 0))
            except Exception as _relaunch_refusal:
                print("  update     : install failed; relaunch failed (%s). Reopen ArchHub." % type(_relaunch_refusal).__name__, flush=True)
                raise SystemExit(1) from None
            raise SystemExit(0)
        if _applied.get("applied"):
            print("  update     : installed build %s; relaunching" % _applied.get("build_id"), flush=True)
            from nodelang.quiet_update import append_update_log
            append_update_log(state_dir, "update: installed %s" % _applied.get("build_id"))
            try:
                _instance_lock.close()
                _profile_instance.close()
                _update_preboot_process.Popen(["wscript.exe", str(Path(__file__).resolve().parents[1] / "ArchHub.vbs"), *[a for a in sys.argv[1:] if a in ("--tray", "--silent")]], close_fds=True, creationflags=getattr(_update_preboot_process, "CREATE_NO_WINDOW", 0))
            except Exception as _relaunch_refusal:
                print("  update     : installed; relaunch failed (%s). Reopen ArchHub; recovery is retained." % type(_relaunch_refusal).__name__, flush=True)
                raise SystemExit(1) from None
            raise SystemExit(0)
        print("  update     : %s" % _applied.get("reason"), flush=True)
        if _applied.get("status") == "applying":
            print("  update     : installation is unresolved; saved recovery retained. Startup refused.", flush=True)
            raise SystemExit(1)
except SystemExit:
    raise
except Exception as _update_refusal:
    print("  update     : not applied -- %s" % _update_refusal, flush=True)



_require_complete_local_update(Path(__file__).resolve().parents[1])

# NOGRAPH (founder 2026-10-28): the app is files + nodes. Only the file server starts;
# the graph journal stays on disk untouched and its server is never imported.
from nodelang.quiet_update import hotfix_boot, install_hotfix_imports
hotfix_boot(state_dir, Path(__file__).resolve().parents[1])
sys.meta_path.remove(_hotfix_imports)
install_hotfix_imports(state_dir, Path(__file__).resolve().parents[1])
from nodelang.nograph_launcher import run as _run_nograph
# Founder rule 33: the quiet window watchdog (no process, no window; logs + one Workshop line per new source).
try:
    from nodelang.window_watch import start_watchdog
    start_watchdog()
except Exception as _watch_refusal:  # the watchdog never holds the app
    print("  window-watch: not started -- %s" % _watch_refusal, flush=True)
_finish_boot_phase("prepare desktop")
raise SystemExit(_run_nograph(state_dir, _instance_lock, _serve_launch_requests))
