"""Courts for the machine that has never run ArchHub: a colleague first open.

Three ways the hand-off died on a machine that was not the founder desk.

The setup installed from requirements.txt, requirements.txt did not name
PyQt6, PyQt6-WebEngine or uvicorn, and the launcher imports all three on the
boot path: the setup finished, the app died on an import, and the person had
no window and no message.

The lock port was already held -- a stale copy, another account app on a
shared machine -- and the launcher exited without a word. The person
double-clicked and nothing happened, forever.

The brain check was a bare TCP connect to 8473, so any listener at all
counted as the brain and ArchHub then handed its memory to a stranger
service.
"""
from __future__ import annotations

import os
import re
import ast
import importlib.metadata as metadata
import importlib.util
import socket
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = ROOT / "01.APP/nodelang/launcher.py"
SHELL = ROOT / "01.APP/nodelang/nograph_launcher.py"  # launcher.py hands over to its run()
REQUIREMENTS = ROOT / "requirements.txt"


# --- what the launch path actually imports, measured from the source --------

def _module_file(dotted: str):
    """The file inside this tree that a dotted name resolves to, or None."""
    plain = ROOT / "01.APP" / (dotted.replace(".", "/") + ".py")
    if plain.is_file():
        return plain
    package = ROOT / "01.APP" / dotted.replace(".", "/") / "__init__.py"
    if package.is_file():
        return package
    return None


def launch_path_third_party():
    """Every third-party module the launch path imports without a guard.

    Computed by following the import statements of the launcher through this
    tree, so a dependency added to the app cannot hide from this court.
    Imports inside a try block are skipped: those are the optional engines,
    and the app reports them as absent instead of dying.
    Returns dotted names, because PyQt6.QtWebEngineWidgets and
    PyQt6.QtWidgets come from two different distributions.
    """
    stdlib = set(sys.stdlib_module_names) | {"__future__"}
    reached = set()
    walked = set()

    def resolve(node, package: str) -> str:
        if not node.level:
            return node.module or ""
        parts = [p for p in package.split(".") if p]
        if node.level > 1:
            parts = parts[: len(parts) - (node.level - 1)]
        if node.module:
            parts = parts + node.module.split(".")
        return ".".join(parts)

    def take(target: str, guarded: bool) -> None:
        if not target or target.split(".")[0] in stdlib:
            return
        if _module_file(target) is not None:
            walk(target)
            return
        if _module_file(target.split(".")[0]) is not None:
            return
        if not guarded:
            reached.add(target)

    def statements(body, guarded: bool, package: str) -> None:
        for node in body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    take(alias.name, guarded)
            elif isinstance(node, ast.ImportFrom):
                take(resolve(node, package), guarded)
            elif isinstance(node, ast.Try):
                statements(node.body, True, package)
                for handler in node.handlers:
                    statements(handler.body, True, package)
                statements(node.orelse, True, package)
                statements(node.finalbody, True, package)
            elif (isinstance(node, ast.If) and isinstance(node.test, ast.Name)
                  and node.test.id == "TYPE_CHECKING"):
                continue  # read by type checkers only; never imported at run time
            elif isinstance(node, (ast.If, ast.With)):
                statements(node.body, guarded, package)
                statements(getattr(node, "orelse", []), guarded, package)

    def walk(dotted: str) -> None:
        if dotted in walked:
            return
        walked.add(dotted)
        path = _module_file(dotted)
        if path is None:
            return
        package = dotted if path.name == "__init__.py" else dotted.rpartition(".")[0]
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"), str(path))
        statements(tree.body, False, package)

    tree = ast.parse(LAUNCHER.read_text(encoding="utf-8"), str(LAUNCHER))
    statements(tree.body, False, "")
    # The window, its web engine and the server are imported inside run(), and in the functions it starts there.
    shell = ast.parse(SHELL.read_text(encoding="utf-8"), str(SHELL))
    run = next(node for node in shell.body if isinstance(node, ast.FunctionDef) and node.name == "run")
    for node in ast.walk(run):
        if isinstance(node, ast.FunctionDef):
            statements(node.body, False, "nodelang")
    return reached, walked


def _canonical(name: str) -> str:
    return name.strip().lower().replace("_", "-").replace(".", "-")


def requirement_names():
    listed = set()
    for line in REQUIREMENTS.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        name = line
        for cut in "<>=!~[; ":
            name = name.split(cut, 1)[0]
        if name:
            listed.add(_canonical(name))
    return listed


_OWNER_INDEX = {}


def _owner_index():
    """Installed file path -> the distribution that ships it, built once.

    Scanning every distribution once per ambiguous module took a minute and
    a half, which is slow enough that nobody runs the court.
    """
    if not _OWNER_INDEX:
        for dist in metadata.distributions():
            name = dist.metadata["Name"]
            for held in dist.files or ():
                try:
                    _OWNER_INDEX.setdefault(
                        str(dist.locate_file(held)).lower(), name)
                except OSError:
                    continue
    return _OWNER_INDEX


def distributions_for(dotted: str):
    """Which installed distribution ships this module.

    Several distributions can share one top-level package: PyQt6 and
    PyQt6-WebEngine both live under PyQt6/, and listing only the first left
    the WebEngine import to fail on a clean machine. When the top level is
    ambiguous, ask which distribution owns this exact module file.
    """
    top = dotted.split(".")[0]
    candidates = set(metadata.packages_distributions().get(top) or ())
    if len(candidates) <= 1:
        return candidates or {top}
    try:
        spec = importlib.util.find_spec(dotted)
        origin = Path(spec.origin).resolve()
    except Exception:
        return candidates
    owner = _owner_index().get(str(origin).lower())
    return {owner} if owner else candidates


def test_requirements_names_every_package_the_launch_path_imports():
    reached, walked = launch_path_third_party()
    assert len(walked) > 20, (
        "the import walk did not descend into the application; it walked only %s"
        % sorted(walked)
    )
    assert reached, "the import walk found no third-party imports at all"
    listed = requirement_names()
    missing = sorted(
        module for module in reached
        if not {_canonical(d) for d in distributions_for(module)} & listed
    )
    assert not missing, (
        "the launch path imports %s, and requirements.txt names no distribution "
        "that provides them; a clean machine would finish setup and then die on "
        "the import with no window" % missing
    )


# --- the shipped functions themselves, without booting the application ------

def launcher_function(name: str):
    """Run the function the launcher actually ships.

    Importing launch_archhub_test would boot the whole application, so the
    definition is lifted out of the source and executed on its own.
    """
    tree = ast.parse(LAUNCHER.read_text(encoding="utf-8"), str(LAUNCHER))
    # Every top-level def, not just the one asked for: these functions call
    # each other (_brain_answers asks _port_held whether anything still holds
    # the port), and lifting one alone gave a NameError at call time rather
    # than a failure anyone could read.
    defs = [node for node in tree.body if isinstance(node, ast.FunctionDef)]
    if not any(node.name == name for node in defs):
        raise AssertionError("%s is no longer defined in %s" % (name, LAUNCHER.name))
    namespace = {}
    exec(compile(ast.Module(body=defs, type_ignores=[]),
                 str(LAUNCHER), "exec"), namespace)
    return namespace[name]


def test_a_held_port_says_so_instead_of_exiting_in_silence():
    outcome = launcher_function("_held_port_outcome")
    said = []
    answer = outcome(48611, lambda: False, said.append)
    assert len(said) == 1, "a held port must put a message on the screen"
    message = said[0]
    assert "48611" in message, "the person is never told which port is held"
    # 2026-09-23 (7554226): one ArchHub per user state. Moving the lock port
    # would start a second copy against the same graph, so the person is told
    # to recover the existing instance instead of how to move the port.
    assert "tray icon" in message, "the person is never told where the open copy is"
    assert "Do not change the lock port" in message
    assert "background instance needs recovery" in message
    assert "ARCHHUB_TEST_LOCK_PORT" not in message, (
        "moving the port starts a second copy against the same user data"
    )
    assert answer and "48611" in answer, "the log line must name the port too"


def test_our_own_app_is_fronted_rather_than_explained():
    outcome = launcher_function("_held_port_outcome")
    said = []
    answer = outcome(48611, lambda: True, said.append)
    assert said == [], (
        "when the running ArchHub was brought to the front there is nothing to "
        "explain away"
    )
    assert "front" in answer


def _run_the_held_profile_branch(tmp_path, port_file_text):
    """Run the launcher's own branch for a profile that another launcher holds and nobody answers for."""
    tree = ast.parse(LAUNCHER.read_text(encoding="utf-8"), str(LAUNCHER))
    held = [node for node in tree.body if isinstance(node, ast.If)
            and ast.unparse(node.test) == "_profile_instance.handle is None"]
    assert len(held) == 1
    port_file = tmp_path / "launcher-ipc-port"
    if port_file_text is not None:
        port_file.write_text(port_file_text, encoding="ascii")
    said = []
    scope = launcher_function("_held_port_outcome").__globals__
    scope.update({
        "sys": sys, "time": SimpleNamespace(sleep=lambda seconds: None), "_launcher_seconds": lambda key: 0,
        "ProfileInstance": lambda: SimpleNamespace(handle=None), "_profile_instance": SimpleNamespace(handle=None),
        "_launch_port_file": port_file, "state_dir": str(tmp_path),
        "_hand_to_profile_holder": lambda port, state, arguments: "",
        "_front_running_archhub": lambda: False, "_message_box": said.append,
    })
    with pytest.raises(SystemExit):
        exec(compile(ast.Module(body=held, type_ignores=[]), str(LAUNCHER), "exec"), scope)
    return said


@pytest.mark.parametrize("port_file_text", [None, "48611"])
def test_the_launcher_never_exits_the_lock_path_without_speaking(tmp_path, port_file_text):
    said = _run_the_held_profile_branch(tmp_path, port_file_text)
    assert len(said) == 1, "the held-profile branch must say what happened before it exits"
    assert "ArchHub is already open" in said[0] and "port 0" not in said[0]


@pytest.mark.parametrize("visible", [False, True])
def test_a_window_still_hidden_is_not_called_brought_to_front(monkeypatch, visible):
    """Windows' forced focus is skipped just after a click, so a window hidden in the tray can stay hidden."""
    import ctypes

    def title(handle, buffer, size):
        buffer.value = "ArchHub"

    def window_class(handle, buffer, size):
        buffer.value = "Qt6QWindowIcon"
    user32 = SimpleNamespace(GetWindowTextLengthW=lambda handle: 7, GetWindowTextW=title, GetClassNameW=window_class,
                             IsWindowVisible=lambda handle: visible, EnumWindows=lambda each, value: each(5, 0))
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32))
    raiser = launcher_function("_front_running_archhub")
    raiser.__globals__["_force_foreground"] = lambda handle, explicit_activation=False: False
    assert raiser() is visible


# --- the brain probe --------------------------------------------------------

class _OneAnswerListener:
    """A listener that answers one HTTP request with a fixed body, then stops.

    It stands in for whatever else might be sitting on the brain port.
    """

    def __init__(self, body: bytes, status: bytes = b"200 OK"):
        self._socket = socket.socket()
        self._socket.bind(("127.0.0.1", 0))
        self._socket.listen(1)
        self.port = self._socket.getsockname()[1]
        self._body = body
        self._status = status
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        try:
            client, _ = self._socket.accept()
        except OSError:
            return
        try:
            client.settimeout(2.0)
            seen = b""
            while b"\r\n\r\n" not in seen:
                chunk = client.recv(65536)
                if not chunk:
                    break
                seen += chunk
            # Read exactly the body the request announced, no more.
            # Closing while the client was still sending reached it as a
            # reset and the probe read a good answer as a refusal; an
            # unbounded read instead blocked past the timeout of the probe.
            head, _, rest = seen.partition(b"\r\n\r\n")
            announced = 0
            for header in head.split(b"\r\n"):
                if header.lower().startswith(b"content-length:"):
                    announced = int(header.split(b":", 1)[1].strip())
            while len(rest) < announced:
                chunk = client.recv(65536)
                if not chunk:
                    break
                rest += chunk
            client.sendall(
                b"HTTP/1.1 " + self._status + b"\r\n"
                b"Content-Type: application/json\r\n"
                b"Content-Length: " + str(len(self._body)).encode() + b"\r\n"
                b"Connection: close\r\n\r\n" + self._body
            )
        except OSError:
            pass
        finally:
            # Say goodbye before hanging up: a bare close can reach the
            # client as a reset and lose the answer already written.
            try:
                client.shutdown(socket.SHUT_WR)
            except OSError:
                pass
            client.close()

    def close(self) -> None:
        self._socket.close()


def _free_port() -> int:
    holder = socket.socket()
    holder.bind(("127.0.0.1", 0))
    port = holder.getsockname()[1]
    holder.close()
    return port


# The personal Brain is retired (founder 2026-09-15/16; WORKSPACE-STANDARD :490):
# the launcher starts no Brain and nodelang.brain_supervisor_start is gone, so the
# brain_answers probe courts have no subject (tests_replica/
# test_the_launcher_starts_no_brain.py pins the launcher side).

def test_the_launcher_neither_watches_nor_starts_a_brain():
    """No launcher watchdog stops or replaces a Brain, and none starts one."""
    source = LAUNCHER.read_text(encoding="utf-8")
    tree = ast.parse(source, str(LAUNCHER))
    names = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    assert not names & {"_brain_answers", "_port_held", "_watch_brain",
                        "_replace_a_wedged_brain", "_ensure_brain"}, sorted(names)
    assert "brain_supervisor_start" not in source


def test_the_tray_click_uses_the_windows_foreground_dance():
    """Clicking the tray icon did nothing: Qt alone cannot take the foreground.

    A process that does not own the foreground has SetForegroundWindow refused
    and the taskbar button flashes instead. The documented way round it is to
    attach our input queue to the foreground thread for the moment of the call.
    """
    import ast as _ast

    source = LAUNCHER.read_text(encoding="utf-8")
    tree = _ast.parse(source, str(LAUNCHER))
    names = [n.name for n in tree.body if isinstance(n, _ast.FunctionDef)]
    assert names.index("_force_foreground") < names.index("_front_running_archhub"), (
        "the helper must exist before the single-instance check calls it")

    force = _ast.get_source_segment(source, next(
        n for n in tree.body
        if isinstance(n, _ast.FunctionDef) and n.name == "_force_foreground"))
    assert "AttachThreadInput" in force and "SetForegroundWindow" in force
    assert force.count("AttachThreadInput") >= 2, "the attach must be undone"
    assert "SW_RESTORE" in force

    # The click itself opens the window through run()'s show_home: restored, raised, then activated.
    shell = _ast.parse(SHELL.read_text(encoding="utf-8"), str(SHELL))
    opener = next(n for n in _ast.walk(shell) if isinstance(n, _ast.FunctionDef) and n.name == "show_home")
    done = []
    scope = {"show_again": lambda window: done.append("restored"),
             "window": SimpleNamespace(raise_=lambda: done.append("raised"), activateWindow=lambda: done.append("activated")),
             "view": SimpleNamespace(page=lambda: SimpleNamespace(runJavaScript=lambda script: None))}
    exec(compile(_ast.Module(body=[opener], type_ignores=[]), str(SHELL), "exec"), scope)
    scope["show_home"]()
    assert done == ["restored", "raised", "activated"]

    raiser = _ast.get_source_segment(source, next(
        n for n in tree.body
        if isinstance(n, _ast.FunctionDef) and n.name == "_front_running_archhub"))
    assert "_force_foreground(handle, explicit_activation=True)" in raiser



def test_a_machine_without_python_is_given_python_not_a_lecture():
    """The installer used to refuse a colleague with no Python and tell them to
    go to python.org themselves. Now it fetches the python.org installer over
    HTTPS, pinned by SHA-256, runs it quietly for this user only (no PATH
    change, no py launcher), and only then copies ArchHub. The old refusal
    stays as the honest fallback when the fetch itself fails."""
    iss = (ROOT / "../15.RELEASES/installer" / "ArchHub.iss").read_text(encoding="utf-8")
    assert "https://www.python.org/ftp/python/3.14.7/python-3.14.7-amd64.exe" in iss
    assert re.search(r"PythonSha256 = '[0-9a-f]{64}'", iss), "the download is pinned"
    assert "CreateDownloadPage(" in iss and "PythonPage.Download" in iss
    # /norestart keeps the CPython bootstrapper from rebooting mid-setup; the
    # outer Inno restart controls do not reach it (installer/ArchHub.iss).
    assert "/quiet /norestart InstallAllUsers=0 PrependPath=0 Include_launcher=0" in iss
    assert "PythonWanted := not PythonPresent()" in iss
    # The fetch runs from PrepareToInstall, which a silent update reaches too
    # (test_python_pin_matches_wheelhouse); NextButtonClick never ran there.
    prepare = iss[iss.index("function PrepareToInstall("):]
    assert "InstallPython()" in prepare[:prepare.index("\nend;")]
    assert "tick \"Add python.exe to PATH\"" not in iss, "no lecture as the only path"
    assert "then run this setup again" in iss, "the fetch failing is still said plainly"


def test_the_installer_script_actually_compiles():
    """The court for the Python fetch was a substring grep: it stayed green
    through a Pascal syntax error, a double-quoted string, and a comment
    whose brace closed early (all three happened on 2026-09-06/07). When
    Inno Setup is on this machine, the script is compiled for real."""
    import shutil
    import subprocess
    import tempfile

    compiler = shutil.which("ISCC") or "C:/Program Files (x86)/Inno Setup 6/ISCC.exe"
    if not os.path.isfile(compiler):
        pytest.skip("Inno Setup is not installed on this machine")
    node = shutil.which("node")
    if not node:
        pytest.skip("node.exe is needed as the bundled runtime input")
    with tempfile.TemporaryDirectory() as out:
        # Every define build_release.ps1 passes; placeholder metadata and one
        # empty wheel stand in for the build's generated inputs.
        meta = Path(out) / "BUILD_METADATA.json"
        meta.write_text('{"format":1,"build_id":"court"}', encoding="ascii")
        wheels = Path(out) / "wheelhouse"
        wheels.mkdir()
        (wheels / "court-0-py3-none-any.whl").write_bytes(b"")
        # build_host_bridges.ps1's output on a machine with no Revit: an index, no years.
        host_payload = Path(out) / "hostpayload"
        host_payload.mkdir()
        (host_payload / "HOST_ARTIFACTS.json").write_text('{"revit":{}}', encoding="ascii")
        done = subprocess.run(
            [compiler, "/DBuildId=court", "/DRequirementsSha256=" + "0" * 64,
             "/DBuildMetadataPath=" + str(meta), "/DNodeRuntimePath=" + node,
             "/DNodeLicensePath=" + str(ROOT / "03.TOOLS/packaging" / "windows" / "licenses" / "Node-v24.13.0-LICENSE.txt"),
             "/DWheelhousePath=" + str(wheels), "/DHostPayloadPath=" + str(host_payload),
             "/O" + out, "/Q", str(ROOT / "../15.RELEASES/installer" / "ArchHub.iss")],
            capture_output=True, text=True, timeout=900,
        )
    assert done.returncode == 0, (done.stdout or "") + (done.stderr or "")


def test_a_cancelled_download_is_not_reported_as_a_failure():
    """Pressing Abort on the download page told the person python.org could
    not be reached and to install Python by hand (audit 2026-09-07)."""
    iss = (ROOT / "../15.RELEASES/installer" / "ArchHub.iss").read_text(encoding="utf-8")
    start = iss.index("PythonPage.Download;")
    handler = iss[start:iss.index("finally", start)]
    assert "PythonPage.AbortedByUser" in handler
    assert "You stopped the Python download" in handler
    assert handler.index("AbortedByUser") < handler.index("could not be fetched")
