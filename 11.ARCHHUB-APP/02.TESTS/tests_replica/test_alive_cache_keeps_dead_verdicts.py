"""Founder 2026-11-25: agents were very slow. 6016 declaration rows overflowed the 4096 liveness cache, which then
cleared on every pass and re-asked Windows about every dead PID (830 ms per pass, ~1 core per process)."""
import time

from nodelang import agent_declarations as ad


def test_dead_verdicts_survive_overflow_so_dead_rows_are_never_asked_again(monkeypatch):
    import psutil
    calls = []
    # Every id is running again under another program, so each row has to be asked once.
    monkeypatch.setattr(psutil, "pids", lambda: [100000 + i for i in range(6016)])
    monkeypatch.setattr(ad, "_RUNNING", (None, 0, frozenset()))

    class Gone:
        def __init__(self, pid):
            calls.append(pid)
            raise psutil.NoSuchProcess(pid)

    monkeypatch.setattr(psutil, "Process", Gone)
    monkeypatch.setattr(ad, "_VERDICTS", {})
    born = time.time() - 60   # after this Windows start: an older row is dead without a question
    rows = [{"pid": 100000 + i, "created_at": born} for i in range(6016)]
    for row in rows:
        assert ad._alive(row) is False
    first = len(calls)
    assert first == 6016
    for row in rows:
        assert ad._alive(row) is False
    assert len(calls) == first, "a second pass must not ask the OS about any dead row"


def test_27187_rows_of_ended_programs_take_one_process_list_and_no_question_each(monkeypatch):
    """Founder's PC 2026-12-23: 27,187 rows, each asked on its own, 27 s for one agent check."""
    import os
    import psutil
    lists, asked, real = [], [], psutil.Process
    me = real(os.getpid())
    monkeypatch.setattr(psutil, "pids", lambda: lists.append(1) or [me.pid])
    monkeypatch.setattr(psutil, "Process", lambda pid: asked.append(pid) or real(pid))
    monkeypatch.setattr(ad, "_VERDICTS", {})
    monkeypatch.setattr(ad, "_RUNNING", (None, 0, frozenset()))
    live = {"pid": me.pid, "created_at": me.create_time()}
    assert ad._alive(live) is True
    assert not any([ad._alive({"pid": 10_000_000 + i, "created_at": 1.0}) for i in range(27187)])
    assert ad._alive({**live, "created_at": 1.0}) is False   # the id was reused by another program
    assert set(asked) == {me.pid} and len(lists) <= 3


def test_a_program_started_after_the_list_is_asked_on_its_own(monkeypatch):
    import subprocess
    import sys
    import psutil
    monkeypatch.setattr(ad, "_VERDICTS", {})
    monkeypatch.setattr(ad, "_RUNNING", (None, 0, frozenset()))
    ad._alive({"pid": 10_000_000, "created_at": 1.0})
    child = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    try:
        assert ad._alive({"pid": child.pid, "created_at": psutil.Process(child.pid).create_time()}) is True
    finally:
        child.communicate(b"\n")
