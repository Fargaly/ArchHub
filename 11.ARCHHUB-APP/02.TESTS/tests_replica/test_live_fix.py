"""Real files in a temporary installed folder and a temporary repository: swap, refuse, fail halfway, undo."""
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[2] / "03.TOOLS/tools/live_fix.py"


@pytest.fixture
def place(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("live_fix", TOOL)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    product = tmp_path / "repo/11.ARCHHUB-APP"
    code = product / "01.APP/nodelang"
    code.mkdir(parents=True)
    run = lambda *a: subprocess.run(["git", "-C", str(product.parent), "-c", "user.name=t", "-c", "user.email=t@t.test",
                                     "-c", "core.autocrlf=false", *a], check=True, capture_output=True, text=True).stdout.strip()
    run("init", "-q")
    (code / "a.py").write_bytes(b"A = 1\n")
    (code / "b.py").write_bytes(b"B = 1\n")
    run("add", "-A"); run("commit", "-qm", "build")
    app = tmp_path / "installed"
    (app / "nodelang").mkdir(parents=True)
    (app / "updates").mkdir()
    (app / "BUILD_ID").write_text("20261207-1836-" + run("rev-parse", "--short=7", "HEAD"))
    (app / "nodelang/a.py").write_bytes(b"A = 1\n")
    (app / "nodelang/b.py").write_bytes(b"B = 1\n")
    (code / "a.py").write_bytes(b"A = 2\n")
    (code / "b.py").write_bytes(b"B = 2\n")
    (code / "c.py").write_bytes(b"C = 1\n")
    run("add", "-A"); run("commit", "-qm", "fix")
    monkeypatch.setattr(tool, "PRODUCT", product)
    monkeypatch.setattr(tool, "CODE", product / "01.APP")

    def call(*args):
        monkeypatch.setattr(sys, "argv", ["live_fix", args[0], "--app", str(app), *args[1:]])
        tool.main()

    def state():
        return {p.name: p.read_bytes() for p in (app / "nodelang").iterdir() if p.name not in ("launcher.py", "native_agent_mcp.py")}
    monkeypatch.setitem(tool.updater.UPDATE_INSTALL_NODE["params"], "connector_wait_seconds", 5)
    return tool, call, state, app, code


OLD = {"a.py": b"A = 1\n", "b.py": b"B = 1\n"}
NEW = {"a.py": b"A = 2\n", "b.py": b"B = 2\n", "c.py": b"C = 1\n"}


def test_check_writes_nothing_then_apply_and_undo(place):
    _, call, state, _, _ = place
    call("check"); assert state() == OLD
    call("apply"); assert state() == NEW
    call("undo"); assert state() == OLD


def test_unknown_file_stops_everything(place):
    _, call, state, app, _ = place
    (app / "nodelang/b.py").write_bytes(b"B = 'someone else'\n")
    with pytest.raises(SystemExit, match="changed by something else"):
        call("apply")
    assert state() == {"a.py": b"A = 1\n", "b.py": b"B = 'someone else'\n"}


def test_a_file_really_held_open_leaves_every_file_as_it_was(place):
    _, call, state, app, _ = place
    with (app / "nodelang/b.py").open("rb"):
        with pytest.raises(PermissionError):
            call("apply")
        assert state() == OLD  # no half swap, no leftover copy
    call("apply")
    assert state() == NEW


def test_a_file_that_cannot_be_put_back_is_named_and_undo_finishes_it(place, monkeypatch):
    tool, call, state, app, _ = place
    real, writes = tool.os.replace, []

    def held(src, dst):
        writes.append(Path(dst).name)
        if Path(dst).name == "b.py" and Path(dst).parent.parent == app.resolve() or writes.count("a.py") > 2:
            raise PermissionError("held open")
        return real(src, dst)
    monkeypatch.setattr(tool, "POLL", 0)
    monkeypatch.setattr(tool.os, "replace", held)
    with pytest.raises(OSError, match="run undo: nodelang/a.py"):
        call("apply")
    monkeypatch.setattr(tool.os, "replace", real)
    assert state() == {**OLD, "a.py": b"A = 2\n"}
    call("undo")
    assert state() == OLD


def test_undo_and_apply_never_put_an_older_build_back(place):
    _, call, state, app, code = place
    call("apply")
    run = lambda *a: subprocess.run(["git", "-C", str(code), *a], check=True, capture_output=True, text=True).stdout.strip()
    old = (app / "BUILD_ID").read_text()
    (app / "BUILD_ID").write_text("20261224-0900-" + run("rev-parse", "--short=7", "HEAD"))
    with pytest.raises(SystemExit, match="nothing to undo on this build"):
        call("undo")
    run("checkout", "-q", "HEAD~1")
    with pytest.raises(SystemExit, match="older than the installed build"):
        call("apply")
    assert state() == NEW and old != (app / "BUILD_ID").read_text()


def test_a_fix_taken_out_of_the_code_leaves_the_app(place):
    _, call, state, _, code = place
    call("apply")
    (code / "b.py").write_bytes(b"B = 1\n")
    (code / "c.py").unlink()
    subprocess.run(["git", "-C", str(code), "-c", "user.name=t", "-c", "user.email=t@t.test", "commit", "-qam", "out"], check=True)
    call("apply")
    assert state() == {"a.py": b"A = 2\n", "b.py": b"B = 1\n"}


def test_an_unconfirmed_new_build_is_left_alone(place):
    _, call, state, app, _ = place
    (app / "updates/staged.json").write_text('{"build_id": "%s", "phase": "awaiting_boot"}' % (app / "BUILD_ID").read_text())
    with pytest.raises(SystemExit, match="open ArchHub once first"):
        call("apply")
    assert state() == OLD


def test_uncommitted_and_broken_code_never_goes_in(place):
    _, call, state, _, code = place
    (code / "a.py").write_bytes(b"A = 3\n")
    with pytest.raises(SystemExit, match="commit the fix first"):
        call("apply")
    subprocess.run(["git", "-C", str(code), "checkout", "-q", "--", "a.py"], check=True)
    (code / "a.py").write_bytes(b"A = (\n")
    subprocess.run(["git", "-C", str(code), "-c", "user.name=t", "-c", "user.email=t@t.test", "commit", "-qam", "bad"], check=True)
    with pytest.raises(SyntaxError):
        call("apply")
    assert state() == OLD


@pytest.fixture
def program(place, tmp_path):
    """A real process that looks like this install's launcher or connector."""
    app, started = place[3], []

    def start(name):
        script = app / "nodelang" / name
        script.write_text("import sys\nprint('up', flush=True)\nsys.stdin.read()\n")
        child = subprocess.Popen([sys.executable, str(script.resolve()), str(app.resolve())], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        assert child.stdout.readline().strip() == b"up"
        started.append(child)
        return child
    yield start
    for child in started:
        child.stdin.close()
        child.wait()
        child.stdout.close()


def test_server_files_never_go_in_under_an_open_archhub(place, program):
    _, call, state, app, _ = place
    program("launcher.py")
    with pytest.raises(SystemExit, match="ArchHub is open"):
        call("apply")
    assert state() == OLD and not (app / ".archhub-installing").exists() and not list((app / "updates").glob("*live-fix*"))


def test_a_checked_server_file_goes_in_while_it_is_open_and_no_other(place, program):
    _, call, state, _, _ = place
    archhub = program("launcher.py")
    with pytest.raises(SystemExit, match="while it runs: nodelang/b.py, nodelang/c.py;"):
        call("apply", "--while-open", "nodelang/a.py")
    assert state() == OLD
    call("apply", *(part for name in "abc" for part in ("--while-open", "nodelang/%s.py" % name)))
    assert state() == NEW and archhub.poll() is None


def test_open_connectors_are_paused_for_a_file_that_goes_in_under_an_open_archhub(place, program, monkeypatch):
    tool, call, state, app, _ = place
    archhub = program("launcher.py")
    real, seen = tool.swap, []
    monkeypatch.setattr(tool, "swap", lambda app_, changes: (seen.append((app_ / ".archhub-installing").exists()),
                                                             real(app_, changes)))
    accepted = [part for name in "abc" for part in ("--while-open", "nodelang/%s.py" % name)]
    call("apply", *accepted)
    call("undo", *accepted)
    assert seen == [True, True] and state() == OLD and archhub.poll() is None
    assert not (app / ".archhub-installing").exists() and not (app / ".archhub-ready").exists()


def test_a_start_up_file_alone_pauses_nothing(place, monkeypatch):
    tool, _, _, app, _ = place
    seen = []
    monkeypatch.setattr(tool, "swap", lambda app_, changes: seen.append((app_ / ".archhub-installing").exists()))
    tool.guarded(app, tool.installed(app), {"nodelang/hook_decision.py": (None, b"H = 1\n")})
    assert seen == [False]


def test_naming_the_path_is_not_running_it(place):
    tool, _, _, app, _ = place
    path = str((app / "nodelang/launcher.py").resolve())
    child = subprocess.Popen([sys.executable, "-c", "input()", "sha256sum " + path, path + "-test"], stdin=subprocess.PIPE)
    try:
        assert tool.running(app.resolve(), "launcher.py") == []
    finally:
        child.communicate(b"\n")


def test_waits_for_the_user_to_close_it_and_closes_nothing(place, program):
    import threading
    _, call, state, app, _ = place
    archhub = program("launcher.py")
    done = threading.Thread(target=call, args=("apply", "--when-closed"))
    done.start()
    done.join(3)
    assert done.is_alive() and archhub.poll() is None and state() == OLD
    archhub.stdin.close()
    done.join(60)
    assert not done.is_alive() and state() == NEW and not (app / ".archhub-installing").exists()


def test_a_failed_swap_lets_the_connectors_run_again(place, monkeypatch):
    tool, call, state, app, _ = place
    seen = []

    def fail(app_, changes):
        seen.append((app_ / ".archhub-installing").exists())
        raise PermissionError("held open")
    monkeypatch.setattr(tool, "swap", fail)
    with pytest.raises(PermissionError):
        call("apply")
    assert seen == [True] and state() == OLD and not (app / ".archhub-installing").exists()


def test_a_running_setup_is_never_disturbed_and_a_dead_run_is_cleared(place):
    _, call, state, app, _ = place
    (app / ".archhub-installing").write_text("setup")
    with pytest.raises(SystemExit, match="an installation is running"):
        call("apply")
    assert state() == OLD and (app / ".archhub-installing").read_text() == "setup"
    (app / ".archhub-installing").write_text("live-fix-999999-1.0")  # this tool, ended halfway
    call("apply")
    assert state() == NEW and not (app / ".archhub-installing").exists()


def test_a_running_update_is_never_crossed(place):
    tool, call, state, app, _ = place
    with tool.updater._locked(app):
        with pytest.raises(SystemExit, match="update operation busy"):
            call("apply")
    assert state() == OLD


def test_a_host_write_in_flight_stops_the_swap(place, monkeypatch):
    tool, call, state, app, _ = place
    monkeypatch.setattr(tool.updater, "drain_connectors", lambda *a: "")
    monkeypatch.setattr(tool.updater, "connector_acknowledgements", lambda *a: ["pid 7: 1 call(s) in flight (host write: revit_run)"])
    with pytest.raises(SystemExit, match="still writing in a host program"):
        call("apply")
    assert state() == OLD and not (app / ".archhub-installing").exists()


@pytest.mark.parametrize("waits", [False, True])
def test_reopened_while_connectors_finish_never_swaps_under_it(place, program, waits):
    import threading
    tool, call, state, app, _ = place
    program("native_agent_mcp.py")
    stopped = []

    def run():
        try:
            call("apply", *["--when-closed"] * waits)
        except SystemExit as error:
            stopped.append(str(error))
    done = threading.Thread(target=run)
    done.start()
    for _ in range(600):
        if (app / ".archhub-installing").exists():
            break
        tool.time.sleep(0.05)
    archhub = program("launcher.py")
    done.join(12)
    assert state() == OLD
    if waits:  # it goes back to waiting, and goes in when he closes it again
        assert done.is_alive() and not stopped
        archhub.stdin.close()
        done.join(60)
        assert state() == NEW
    else:
        assert "ArchHub is open" in stopped[0]
    assert not done.is_alive() and not (app / ".archhub-installing").exists()
