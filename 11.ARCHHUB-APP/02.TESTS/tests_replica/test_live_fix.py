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
        return {p.name: p.read_bytes() for p in (app / "nodelang").iterdir()}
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


def test_failure_halfway_restores_every_file(place, monkeypatch):
    tool, call, state, app, _ = place
    real = tool.os.replace

    def fail(src, dst):
        if Path(dst) == app.resolve() / "nodelang/b.py" and Path(src).read_bytes() == b"B = 2\n":
            raise PermissionError("held open")
        return real(src, dst)
    monkeypatch.setattr(tool.os, "replace", fail)
    with pytest.raises(PermissionError):
        call("apply")
    assert {n: r for n, r in state().items() if n.endswith(".py")} == OLD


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
