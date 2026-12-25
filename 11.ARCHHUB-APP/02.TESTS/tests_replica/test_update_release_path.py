"""Publish -> update, end to end, against a LOCAL release in a temp folder.

The release is written exactly as installer/build_release.ps1 writes one; the
GitHub release it would become is produced by packaging/windows/
check_update_offer.py (the one publish path); the installed updater
(nodelang.quiet_update) then reads, downloads, verifies, applies and confirms
it. Nothing reaches the network, the real installer or the founder's graph:
the graph is a throwaway sqlite fixture and the "installer" is a stand-in that
writes only into the application directory, as ArchHub.iss does.
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from textwrap import dedent
import time
from types import SimpleNamespace
import venv

import pytest

from nodelang import quiet_update as qu

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "check_update_offer", ROOT / "../15.RELEASES/windows/check_update_offer.py")
offer_check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(offer_check)

REVISION = "72bcaaecc5c3c69d83a3155c9b691c9b8cf5d8d1"
# Match the existing snapshot courts: inbox PowerShell runs inside release jobs.
PWSH = shutil.which("powershell") or shutil.which("pwsh")


@pytest.mark.skipif(os.name != "nt", reason="Uses the Windows venv redirector")
@pytest.mark.parametrize("safe", [True, False])
def test_update_checks_windows_venv_redirector_before_setup(tmp_path, safe):
    import psutil

    release = _build_output(tmp_path / "release", "20261117-2144-ac0151d", "2026-11-17T17:44:00Z")
    app = _installed_app(tmp_path / "ArchHub", "20261117-2008-e924eb9", "2026-11-17T16:08:00Z")
    state = _fixture_state(tmp_path / "updater-state")
    assert qu.stage_if_newer(state, app, opener=_local_github(release))["staged"]
    environment = app / (".venv" if safe else "other-launcher")
    venv.EnvBuilder(with_pip=False).create(environment)
    python = environment / "Scripts/python.exe"
    evidence = tmp_path / "invoked-setup.txt"
    worker = dedent("""
        import os, subprocess, sys
        from pathlib import Path

        sys.path[:0] = sys.argv[1:3]
        from nodelang import quiet_update as qu
        import psutil

        app, state, evidence = map(Path, sys.argv[3:6])
        safe = sys.argv[6] == "safe"
        redirector = psutil.Process(os.getppid())
        assert Path(redirector.exe()).resolve() == Path(sys.executable).resolve()
        redirector.info = {"pid": redirector.pid, "exe": redirector.exe()}

        def cleanup(directory):
            # The only termination candidate is this disposable process's own redirector.
            assert qu.stop_runtime_processes(directory, process_iter=lambda _attrs: [redirector]) == []

        def setup(argv, **kwargs):
            assert Path(argv[0]) == state / "updates" / qu.ASSET_NAME
            assert "/DIR=" + str(app) in argv and "/NOCLOSEAPPLICATIONS" in argv
            with evidence.open("x", encoding="utf-8") as proof:
                proof.write("Setup reached once")
            return subprocess.CompletedProcess(argv, 17)

        result = qu.apply_staged(state, app, runner=setup, stop_runtime=cleanup)
        if safe:
            assert result["status"] == "failed" and "exit 17" in result["reason"], result
        else:
            assert result["status"] == "failed" and "in-folder launcher" in result["reason"], result
    """)
    result = subprocess.run([str(python), "-I", "-B", "-c", worker,
                             str(Path(qu.__file__).resolve().parents[1]),
                             str(Path(psutil.__file__).resolve().parents[1]),
                             str(app), str(state), str(evidence), "safe" if safe else "refuse"],
                            cwd=tmp_path, capture_output=True, text=True, timeout=25,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    assert result.returncode == 0, (result.returncode, result.stdout, result.stderr, qu.staged_update(state, app))
    if safe:
        assert evidence.read_text(encoding="utf-8") == "Setup reached once"
    else:
        assert not evidence.exists()
    # A Setup that ran and failed is recorded (never rerun at every start); a refusal before Setup stays staged.
    assert qu.staged_update(state, app)["status"] == ("rolled_back" if safe else "staged")


@pytest.mark.parametrize("denied", [True, False])
def test_setup_refuses_an_unreleased_process(tmp_path, monkeypatch, denied):
    import psutil
    from unittest.mock import Mock

    release = _build_output(tmp_path / "release", "next", "2026-11-17T17:44:00Z")
    app = _installed_app(tmp_path / "ArchHub", "old", "2026-11-17T16:08:00Z")
    state = tmp_path / "updater-state"
    assert qu.stage_if_newer(state, app, opener=_local_github(release))["staged"]
    process = Mock(pid=2000000000)
    process.info = {"pid": process.pid, "exe": str(app / "worker.exe")}
    if denied:
        process.terminate.side_effect = psutil.AccessDenied(process.pid)
    monkeypatch.setattr(psutil, "process_iter", lambda _attrs: [process])
    monkeypatch.setattr(qu, "_session_zero", lambda _pid: False)  # the stand-in runs in the user's session
    wait = Mock(return_value=([], [process]))
    monkeypatch.setattr(psutil, "wait_procs", wait)
    setup = Mock()
    result = qu.apply_staged(state, app, runner=setup)
    assert result["status"] == "failed" and not result["applied"] and result["staged"]
    assert str(process.pid) in result["reason"]
    assert wait.call_count == (0 if denied else 2)
    setup.assert_not_called()
    assert qu.staged_update(state, app)["status"] == "staged"


def _fake_process(pid, exe):
    from unittest.mock import Mock
    process = Mock(pid=pid)
    process.info = {"pid": pid, "exe": exe}
    return process


@pytest.mark.parametrize("system_session", [True, False])
def test_registry_bare_name_with_install_cwd_is_never_a_termination_candidate(tmp_path, monkeypatch, system_session):
    """Build 18 field defect: psutil names PID 420 "Registry" by bare name; with cwd = the install folder
    (ArchHub.vbs sets it) the name resolved under the install and the update refused at every launch."""
    import psutil

    app = tmp_path / "ArchHub"
    app.mkdir()
    monkeypatch.chdir(app)  # exactly what ArchHub.vbs does
    assert Path("Registry").resolve().is_relative_to(app.resolve())  # the trap the old selection fell into
    registry = _fake_process(420, "Registry")
    system = _fake_process(4, "System")
    compression = _fake_process(2000000003, "Memory Compression")
    owned = _fake_process(2000000001, str(app / "nodelang" / "worker.exe"))
    external = _fake_process(2000000002, r"C:\Windows\System32\cmd.exe")
    sessions = []

    def session_zero(pid):
        sessions.append(pid)
        return system_session and pid in (4, 420, 2000000003)

    monkeypatch.setattr(psutil, "wait_procs", lambda procs, timeout=None: (list(procs), []))
    stopped = qu.stop_runtime_processes(app, session_zero=session_zero,
                                        process_iter=lambda _attrs: [registry, system, compression, owned, external])
    assert stopped == [2000000001]
    owned.terminate.assert_called_once()
    for skipped in (registry, system, compression, external):
        skipped.terminate.assert_not_called()
        skipped.kill.assert_not_called()
    # The bare names and the external program are refused on their path alone, before any session read.
    assert sessions == [2000000001]


def test_an_owned_program_in_session_zero_is_left_alone(tmp_path, monkeypatch):
    import psutil

    app = tmp_path / "ArchHub"
    service = _fake_process(2000000004, str(app / "bridges" / "service.exe"))
    monkeypatch.setattr(psutil, "wait_procs", lambda procs, timeout=None: pytest.fail("nothing to wait for"))
    assert qu.stop_runtime_processes(app, session_zero=lambda _pid: True,
                                     process_iter=lambda _attrs: [service]) == []
    service.terminate.assert_not_called()


_SUPERVISOR = r"C:\Users\x\AppData\Local\Python\pythoncore-3.14-64\python.exe"
# A refusal by a process that is alive for the whole test (a refusal by a process that is gone no longer holds).
_LIVE_REFUSAL = "runtime process %d refused termination" % os.getpid()
_HOSTS = {"cursor": r"C:\Users\x\AppData\Local\Programs\cursor\Cursor.exe",
          "claude": r"C:\Users\x\.local\bin\claude.exe",
          "codex": r"C:\Users\x\AppData\Roaming\npm\node_modules\codex\codex.exe",
          "opencode": r"C:\Users\x\AppData\Local\Programs\OpenCode\OpenCode.exe"}


def _transport_chain(app, host, supervised=True):
    """The real shape seen live: agent -> supervisor (ArchHub-Runtime, base Python) -> install venv python."""
    connector = (str(app / ".venv" / "Scripts" / "python.exe"),
                 "python.exe -I -B -c import runpy,sys;runpy.run_module('nodelang.native_agent_mcp') " + str(app))
    if not supervised:  # the entry before ArchHub-Runtime: the agent started the install's python itself
        return [(connector[0], "python.exe -m nodelang.native_agent_mcp"), (_HOSTS[host], host)]
    supervisor = (_SUPERVISOR, "python.exe -I -B ArchHub-Runtime\\mcp_supervisor.py " + str(app))
    return [connector, supervisor, (_HOSTS[host], host)]


def test_agent_hosted_connectors_are_never_stopped_but_archhub_leftovers_are(tmp_path, monkeypatch):
    """Codex e988: 10 live native_agent_mcp transports run the install's python under Cursor, Claude, Codex
    and OpenCode. Their supervisor pauses them for Setup; the updater must never stop them itself."""
    import psutil

    app = tmp_path / "ArchHub"
    venv_python = str(app / ".venv" / "Scripts" / "python.exe")
    chains, processes = {}, []
    for number, host in enumerate(_HOSTS, start=2000000100):
        processes.append(_fake_process(number, venv_python))
        chains[number] = _transport_chain(app, host)
    leftover = _fake_process(2000000200, str(app / "nodelang" / "worker.exe"))
    chains[2000000200] = [(str(app / "nodelang" / "worker.exe"), "worker.exe"), (r"C:\Windows\explorer.exe", "")]
    worker_child = _fake_process(2000000201, venv_python)  # An install-owned worker remains eligible for shutdown.
    chains[2000000201] = [(venv_python, "python.exe tool.py"), (str(app / "nodelang" / "worker.exe"), "worker.exe tool")]
    monkeypatch.setattr(psutil, "wait_procs", lambda procs, timeout=None: (list(procs), []))
    stopped = qu.stop_runtime_processes(app, process_iter=lambda _attrs: [*processes, leftover, worker_child],
                                        session_zero=lambda _pid: False, chain_of=lambda p: chains[p.pid])
    assert stopped == [2000000200, 2000000201]
    for transport in processes:
        transport.terminate.assert_not_called()
        transport.kill.assert_not_called()


@pytest.mark.parametrize("host", list(_HOSTS))
def test_an_unsupervised_agent_connector_never_holds_the_install_and_is_never_stopped(tmp_path, monkeypatch, host):
    """2026-12-06: no update installed for days while agents held connectors. Setup replaces no file a connector
    holds (.venv is not in [Files]), so an unsupervised one keeps the old build until its agent reconnects."""
    import psutil

    release = _build_output(tmp_path / "release", "next", "2026-11-17T17:44:00Z")
    app = _installed_app(tmp_path / "ArchHub", "old", "2026-11-17T16:08:00Z")
    state = tmp_path / "updater-state"
    assert qu.stage_if_newer(state, app, opener=_local_github(release))["staged"]
    leftover = _fake_process(2000000300, str(app / "nodelang" / "worker.exe"))
    transport = _fake_process(2000000301, str(app / ".venv" / "Scripts" / "python.exe"))
    chains = {2000000300: [(str(app / "nodelang" / "worker.exe"), "")],
              2000000301: _transport_chain(app, host, supervised=False)}
    monkeypatch.setattr(psutil, "wait_procs", lambda procs, timeout=None: (list(procs), []))
    ran = []

    def stop(directory):
        return qu.stop_runtime_processes(directory, process_iter=lambda _attrs: [leftover, transport],
                                         session_zero=lambda _pid: False, chain_of=lambda p: chains[p.pid])

    qu.apply_staged(state, app, runner=lambda argv, **k: ran.append(argv) or SimpleNamespace(returncode=1),
                    stop_runtime=stop, drain=lambda *_a: "")
    assert ran                                    # Setup ran
    leftover.terminate.assert_called_once()       # ArchHub's own leftover is stopped
    transport.terminate.assert_not_called()       # the agent's connector is not
    transport.kill.assert_not_called()


def _supervisor_fixture(tmp_path, reports):
    """Real disposable report files beside a fake process list: one live supervisor per report key."""
    app = tmp_path / "LOCAL" / "ArchHub"
    runtime = tmp_path / "LOCAL" / "ArchHub-Runtime"
    (runtime / "connectors").mkdir(parents=True)
    script = str(runtime / "mcp_supervisor.py")
    processes = [SimpleNamespace(info={"pid": 99, "cmdline": ["python.exe", "other_supervisor.py"]})]
    for pid, body in reports.items():
        processes.append(SimpleNamespace(info={"pid": pid, "cmdline": ["python.exe", "-I", "-B", script, str(app)]}))
        if body is not None:
            (runtime / "connectors" / ("%d.json" % pid)).write_text(body, encoding="utf-8")
    return app, runtime / "connectors", (lambda _attrs: processes)


@pytest.mark.parametrize("body, held", [
    ('{"pending": 0, "admission": "closed", "attempt": "A"}', None),                    # the only all-clear
    ('{"pending": 0, "admission": "open", "attempt": "A"}', "admission still open"),
    ('{"pending": 0, "admission": "closed", "attempt": "older"}', "has not acknowledged this attempt"),
    ('{"pending": 0, "admission": "closed"}', "has not acknowledged this attempt"),
    ('{"pending": 1, "admission": "closed", "attempt": "A"}', "1 call(s) in flight"),
    ('{"admission": "closed", "attempt": "A"}', "no call count"),
    ('{"pending": "0", "admission": "closed", "attempt": "A"}', "no call count"),
    ('{"pending": false, "admission": "closed", "attempt": "A"}', "no call count"),
    ('[0]', "no call count"),
    ('{"pending": 0, "admission": ', "report unreadable"),                              # invalid JSON
    (None, "no report (older supervisor)"),
])
def test_only_a_valid_closed_idle_acknowledgement_of_this_attempt_lets_the_install_go_on(tmp_path, body, held):
    app, _folder, processes = _supervisor_fixture(tmp_path, {11: body})
    reasons = qu.connector_acknowledgements(app, "A", process_iter=processes)
    assert reasons == [] if held is None else (len(reasons) == 1 and held in reasons[0])


def test_drain_closes_admission_first_then_waits_for_every_acknowledgement(tmp_path):
    app, folder, processes = _supervisor_fixture(tmp_path, {11: '{"pending": 1, "admission": "closed", "attempt": "A"}',
                                                            12: '{"pending": 0, "admission": "open"}'})
    seen = []

    def acknowledgements(directory, attempt):
        seen.append((folder / qu.DRAIN_REQUEST).read_text(encoding="utf-8"))  # admission already closed
        if len(seen) == 3:  # both supervisors catch up: the call finished, the request was seen
            (folder / "11.json").write_text('{"pending": 0, "admission": "closed", "attempt": "A"}', encoding="utf-8")
            (folder / "12.json").write_text('{"pending": 0, "admission": "closed", "attempt": "A"}', encoding="utf-8")
        return qu.connector_acknowledgements(directory, attempt, process_iter=processes)

    qu.drain_connectors(app, "A", acknowledgements=acknowledgements, sleep=lambda _s: None, bound=60)
    assert seen[0] == '{"attempt": "A"}' and len(seen) == 3   # held twice, cleared on the third check
    assert (folder / qu.DRAIN_REQUEST).exists()   # still closed while the install goes on


@pytest.mark.parametrize("body", [None, '{"pending": 0, "admission": "open", "attempt": "A"}', "{bad json",
                                  '{"pending": 2, "admission": "closed", "attempt": "A"}'])
def test_a_busy_agent_connection_is_closed_and_the_update_goes_ahead(tmp_path, body):
    """Founder 2026-11-25 "بيقفل كل حاجة ويعمل ريستارت عادي": Update closes everything and restarts. A connector
    that does not confirm idle within the short bound no longer defers it; admission stays closed for Setup."""
    release = _build_output(tmp_path / "release", "next", "2026-11-17T17:44:00Z")
    app = _installed_app(tmp_path / "LOCAL" / "ArchHub", "old", "2026-11-17T16:08:00Z")
    state = tmp_path / "updater-state"
    assert qu.stage_if_newer(state, app, opener=_local_github(release))["staged"]
    _app, folder, processes = _supervisor_fixture(tmp_path, {11: body})

    def drain(directory, attempt):
        return qu.drain_connectors(directory, attempt, sleep=lambda _s: None, bound=3,
                                   acknowledgements=lambda d, a: qu.connector_acknowledgements(d, a, process_iter=processes))

    ran = []

    def setup(argv, **_options):
        assert (folder / qu.DRAIN_REQUEST).exists()   # no new agent call starts while Setup copies
        ran.append(argv[0])
        return type('Result', (), {'returncode': 1})()

    qu.apply_staged(state, app, runner=setup, stop_runtime=lambda _d: [], drain=drain)
    assert len(ran) == 1


def test_a_refusal_after_the_drain_reopens_admission(tmp_path):
    release = _build_output(tmp_path / "release", "next", "2026-11-17T17:44:00Z")
    app = _installed_app(tmp_path / "LOCAL" / "ArchHub", "old", "2026-11-17T16:08:00Z")
    state = tmp_path / "updater-state"
    assert qu.stage_if_newer(state, app, opener=_local_github(release))["staged"]
    _app, folder, processes = _supervisor_fixture(tmp_path, {})

    def refused(_directory):
        assert (folder / qu.DRAIN_REQUEST).exists()  # admission was closed for this attempt
        raise OSError("runtime process 7 refused termination")

    drain = lambda d, a: qu.drain_connectors(d, a, sleep=lambda _s: None, bound=3,
                                            acknowledgements=lambda dd, aa: qu.connector_acknowledgements(dd, aa, process_iter=processes))
    result = qu.apply_staged(state, app, runner=lambda *a, **k: pytest.fail("Setup ran"), stop_runtime=refused, drain=drain)
    assert result["applied"] is False and not (folder / qu.DRAIN_REQUEST).exists()


def test_setup_that_fails_to_launch_still_reopens_admission(tmp_path):
    """The installer not launching at all must not leave drain-request.json: every connector would refuse forever."""
    release = _build_output(tmp_path / "release", "next", "2026-11-17T17:44:00Z")
    app = _installed_app(tmp_path / "LOCAL" / "ArchHub", "old", "2026-11-17T16:08:00Z")
    state = tmp_path / "updater-state"
    assert qu.stage_if_newer(state, app, opener=_local_github(release))["staged"]
    _app, folder, processes = _supervisor_fixture(tmp_path, {})
    drain = lambda d, a: qu.drain_connectors(d, a, sleep=lambda _s: None, bound=3,
                                            acknowledgements=lambda dd, aa: qu.connector_acknowledgements(dd, aa, process_iter=processes))

    def unlaunchable(argv, **_options):
        assert (folder / qu.DRAIN_REQUEST).exists()
        raise OSError("[WinError 2] The system cannot find the file specified")

    result = qu.apply_staged(state, app, runner=unlaunchable, stop_runtime=lambda _d: [], drain=drain)
    assert result["applied"] is False
    assert not (folder / qu.DRAIN_REQUEST).exists()


def test_a_crash_between_staging_replace_and_marker_is_treated_as_nothing_staged(tmp_path):
    """os.replace(partial, target) then a crash before _marker: the old marker no longer matches the bytes."""
    release = _build_output(tmp_path / "release", "next", "2026-11-17T17:44:00Z")
    app = _installed_app(tmp_path / "LOCAL" / "ArchHub", "old", "2026-11-17T16:08:00Z")
    state = tmp_path / "updater-state"
    assert qu.stage_if_newer(state, app, opener=_local_github(release))["staged"]
    updates = state / "updates"
    (updates / qu.ASSET_NAME).write_bytes(b"newer bytes replaced before the marker was written")

    with qu._locked(state) as held:
        seen = qu._status(held, app)
    assert seen["staged"] is False and seen["status"] == "none"
    assert not (updates / qu.ASSET_NAME).exists() and not (updates / "staged.json").exists()
    assert (updates / (qu.ASSET_NAME + ".stale")).exists()
    # The next check stages afresh instead of raising "staged installer no longer matches" forever.
    assert qu.stage_if_newer(state, app, opener=_local_github(release))["staged"]


@pytest.mark.parametrize("exe, owned", [
    ("Registry", False), ("System", False), ("", False), (None, False),
    ("nodelang\\worker.exe", False),            # relative: never joined to the current folder
    ("C:worker.exe", False),                   # drive-relative is not absolute
    ("ABSOLUTE_OWNED", True), (r"C:\Windows\System32\cmd.exe", False),
])
def test_only_an_absolute_path_inside_the_install_is_owned(tmp_path, monkeypatch, exe, owned):
    app = (tmp_path / "ArchHub").resolve()
    app.mkdir()
    monkeypatch.chdir(app)
    if exe == "ABSOLUTE_OWNED":
        exe = str(app / "nodelang" / "worker.exe")
    assert (qu._owned_executable(exe, app) is not None) is owned


@pytest.mark.parametrize("phase", ["rolled_back", "applying", "awaiting_boot", "staged"])
@pytest.mark.parametrize("damage", [None, "missing", "changed"])
def test_boot_reconciles_a_matching_build_installed_by_direct_setup(tmp_path, phase, damage):
    release = _build_output(tmp_path / "release", "20261117-2144-ac0151d", "2026-11-17T17:44:00Z")
    app = _installed_app(tmp_path / "ArchHub", "20261117-2008-e924eb9", "2026-11-17T16:08:00Z")
    state = _fixture_state(tmp_path / "updater-state")
    opener = _local_github(release)
    staged = qu.stage_if_newer(state, app, opener=opener)
    qu._marker(state / "updates", {**staged, "phase": phase, "rollback_reason": "Previous attempt failed"})

    calls = []
    _fake_installer(calls)([staged["installer"], "/DIR=" + str(app)])
    if damage:
        member = app / "nodelang" / "__release_marker__.py"
        if damage == "missing":
            member.unlink()
        else:
            member.write_text("not the installed manifest member")
        assert qu.begin_update_boot(state, app)["status"] == "applying"
        assert qu.confirm_applied(state, app).get("confirmed") is False
        assert qu._read_stage_marker(state / "updates")["phase"] == phase
        return
    assert qu.begin_update_boot(state, app)["status"] == "awaiting_boot"
    assert qu.staged_update(state, app)["status"] == "awaiting_boot"
    assert qu.confirm_applied(state, app)["status"] == "confirmed"
    assert qu.staged_update(state, app)["status"] == "confirmed"
    assert qu.stage_if_newer(state, app, opener=opener)["reason"] == "up to date"
    assert len(calls) == 1


@pytest.mark.parametrize("confirms", [True, False])
def test_maintainer_recovers_a_failed_launcher_and_requires_boot_ack(tmp_path, monkeypatch, confirms):
    from nodelang.canvas_triggers import TRIGGER_NODE

    monkeypatch.setitem(TRIGGER_NODE["params"], "file_poll_floor_seconds", 7)
    state = tmp_path / "state"
    updates = state / "updates"
    updates.mkdir(parents=True)
    app = tmp_path / "ArchHub"
    build_id = "20261117-2144-ac0151d"
    marker = {"build_id": build_id, "sha256": "0" * 64, "phase": "awaiting_boot"}
    qu._marker(updates, marker)
    calls = []

    def relaunch(directory, tray=False):
        calls.append((directory, tray))
        if len(calls) == 1:
            raise OSError("test spawn failure")
        return SimpleNamespace(poll=lambda: None)

    delays = []

    def boot(seconds):
        delays.append(seconds)
        if confirms:
            qu._marker(updates, {**marker, "phase": "confirmed"})

    monkeypatch.setattr(qu, "_claim_maintainer", lambda _app: True)
    monkeypatch.setattr(qu, "_desktop_running", lambda: False)
    monkeypatch.setattr(qu, "state_directory", lambda: state)
    monkeypatch.setattr(qu, "check_for_update", lambda *_args: {"staged": True, "status": "staged"})
    monkeypatch.setattr(qu, "apply_staged", lambda *_args, **_kwargs: {"applied": True, "build_id": build_id})
    monkeypatch.setattr(qu, "_relaunch", relaunch)
    assert qu.maintain(app, sleep=boot) == (0 if confirms else 1)
    assert calls == [(app, True), (app, True)]  # the closed desktop comes back in the tray, never a window
    assert delays == [7] * (1 if confirms else 150)


def test_a_startup_watchdog_cannot_end_setup_and_strand_the_drain_request(tmp_path):
    """2026-12-01: launcher.py's 90 s boot watchdog (faulthandler exit=True) ended apply_staged while Setup ran.
    No finally ran: drain-request.json stayed and every agent's connector said "restarting" for 25 minutes."""
    release = _build_output(tmp_path / "release", "next", "2026-11-17T17:44:00Z")
    app = _installed_app(tmp_path / "LOCAL" / "ArchHub", "old", "2026-11-17T16:08:00Z")
    state = tmp_path / "updater-state"
    assert qu.stage_if_newer(state, app, opener=_local_github(release))["staged"]
    request = qu._runtime_connectors(app) / qu.DRAIN_REQUEST
    script = dedent("""
        import faulthandler, json, sys, time
        from pathlib import Path
        from types import SimpleNamespace
        sys.path.insert(0, sys.argv[1])
        from nodelang import quiet_update as qu
        state, app = Path(sys.argv[2]), Path(sys.argv[3])

        def drain(directory, attempt):
            folder = qu._runtime_connectors(directory)
            folder.mkdir(parents=True, exist_ok=True)
            (folder / qu.DRAIN_REQUEST).write_text(json.dumps({"attempt": attempt}), encoding="utf-8")
            time.sleep(3)  # connectors finishing their calls outlast it too

        # The launcher's boot deadline, still armed when the update is about to begin.
        boot_deadline = lambda: faulthandler.dump_traceback_later(2.0, exit=True)
        setup = lambda argv, **options: (time.sleep(3), SimpleNamespace(returncode=1))[1]  # Setup outlasts it
        qu.apply_staged(state, app, runner=setup, before_apply=boot_deadline, stop_runtime=None, drain=drain)
        print("apply_staged returned")
    """)
    done = subprocess.run([sys.executable, "-I", "-c", script, str(ROOT / "01.APP"), str(state), str(app)],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0 and "apply_staged returned" in done.stdout, done.stderr[-2000:]
    assert not request.exists()


@pytest.mark.parametrize("fault", ["refused", "empty_tag", "empty_revision", "wrong_tag", "wrong_revision",
                                  "wrong_build", "empty_asset", "wrong_asset", "string_ok", "malformed",
                                  "missing_build_heading", "missing_build_id", "missing_sha256",
                                  "native_checker", "auth", "create", "edit", "valid"])
def test_publisher_fails_closed_before_github_mutations(tmp_path, monkeypatch, fault):
    if not PWSH:
        pytest.skip("PowerShell required")
    monkeypatch.delenv("PSModulePath", raising=False)
    release = _build_output(tmp_path / "release", "20261108-test", "2026-11-08T01:00:00Z")
    report = offer_check.check(release)
    if fault == "refused":
        report = {"ok": False, "refused": "HTTP 422", "offer": {"tag": "", "source_revision": ""}}
    elif fault in ("empty_tag", "empty_revision", "wrong_tag", "wrong_revision", "wrong_build"):
        field = {"tag": "tag", "revision": "source_revision", "build": "build_id"}[fault.split("_")[1]]
        report["offer"][field] = "" if fault.startswith("empty") else "wrong"
    elif fault in ("empty_asset", "wrong_asset"):
        manifest = json.loads((release / "release.json").read_text())
        manifest["asset_name"] = "" if fault == "empty_asset" else "other.exe"
        (release / "release.json").write_text(json.dumps(manifest))
    elif fault == "string_ok":
        report["ok"] = "true"
    elif fault == "missing_build_heading":
        notes = (release / "release-notes.md").read_text(encoding="utf-8").replace("## Build\n", "")
        (release / "release-notes.md").write_bytes(notes.encode("utf-8"))
    elif fault == "missing_build_id":
        notes = re.sub(r"(?m)^BUILD_ID:.*\n", "", (release / "release-notes.md").read_text(encoding="utf-8"))
        (release / "release-notes.md").write_bytes(notes.encode("utf-8"))
    elif fault == "missing_sha256":
        notes = re.sub(r"(?m)^SHA256 .*\n", "", (release / "release-notes.md").read_text(encoding="utf-8"))
        (release / "release-notes.md").write_bytes(notes.encode("utf-8"))
    report_path = tmp_path / "report.json"
    report_path.write_text("not JSON" if fault == "malformed" else json.dumps(report))
    # Native stand-ins on PATH: no real checker, network, or GitHub writes.
    (tmp_path / "checker.cmd").write_text(
        '@echo off\r\ntype "%REPORT_PATH%"\r\nexit /b ' + ("7" if fault == "native_checker" else "0") + '\r\n')
    (tmp_path / "gh.cmd").write_text(
        '@echo off\r\necho %*>>"%GH_CALLS%"\r\n'
        'if "%1"=="auth" if "%GH_FAIL%"=="auth" exit /b 9\r\n'
        'if "%2"=="create" if "%GH_FAIL%"=="create" exit /b 9\r\n'
        'if "%2"=="edit" if "%GH_FAIL%"=="edit" exit /b 9\r\nexit /b 0\r\n')
    calls = tmp_path / "gh-calls.txt"
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("REPORT_PATH", str(report_path))
    monkeypatch.setenv("GH_CALLS", str(calls))
    monkeypatch.setenv("GH_FAIL", fault)
    launcher = tmp_path / "publish-parent.ps1"
    launcher.write_text('''param($Publisher, $ReleaseDirectory, $PythonPath, $ExpectedSourceRevision, [switch]$DryRun)
# Reproduce the build caller's stale native exit status in the parent scope.
$ErrorActionPreference = 'Stop'
$LASTEXITCODE = 0
& $Publisher -ReleaseDirectory $ReleaseDirectory -PythonPath $PythonPath -ExpectedSourceRevision $ExpectedSourceRevision -DryRun:$DryRun
''')
    command = [PWSH, "-NoProfile", "-NonInteractive", "-File",
               str(launcher), "-Publisher",
               str(ROOT / "../15.RELEASES/windows/publish_release.ps1"),
               "-ReleaseDirectory", str(release), "-PythonPath", str(tmp_path / "checker.cmd"),
               "-ExpectedSourceRevision", REVISION]
    if fault == "valid":
        command.append("-DryRun")
    result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    recorded = calls.read_text().splitlines() if calls.exists() else []
    assert result.returncode == (0 if fault == "valid" else 1), result.stdout + result.stderr
    assert len(recorded) == {"auth": 1, "create": 2, "edit": 3}.get(fault, 0), recorded
    if fault == "valid":
        assert "PLAN 1: gh release create build-20261108-test" in result.stdout
    elif fault not in ("auth", "create", "edit"):
        assert "PLAN 1" not in result.stdout


@pytest.mark.parametrize("mode", ["build-only", "local", "local-refused"])
def test_local_stable_build_publication_handoff(tmp_path, monkeypatch, mode):
    if not PWSH:
        pytest.skip("PowerShell required")
    monkeypatch.delenv("PSModulePath", raising=False)
    publisher = tmp_path / "packaging/windows/publish_release.ps1"
    publisher.parent.mkdir(parents=True)
    publisher.write_text('param($ReleaseDirectory, $ExpectedSourceRevision, $PythonPath, [switch]$DryRun)\n'
                         'Add-Content -LiteralPath $env:GH_CALLS -Value "dryrun=$DryRun"\n'
                         "if ($DryRun -and $env:REFUSE_PUBLICATION) { throw 'HTTP 422: refused' }\n")
    calls = tmp_path / "calls.txt"
    monkeypatch.setenv("GH_CALLS", str(calls))
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    if mode == "local-refused":
        monkeypatch.setenv("REFUSE_PUBLICATION", "1")
    else:
        monkeypatch.delenv("REFUSE_PUBLICATION", raising=False)
    harness = tmp_path / "build-tail.ps1"
    harness.write_text('''param($Build, $Root, [switch]$BuildOnly)
$ErrorActionPreference = 'Stop'
$tokens = $null; $errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($Build, [ref]$tokens, [ref]$errors)
if ($errors.Count) { throw 'build script does not parse' }
$tail = $ast.Find({ param($node)
    $node -is [System.Management.Automation.Language.IfStatementAst] -and
    $node.Clauses[0].Item1.Extent.Text -eq '$env:GITHUB_ACTIONS'
}, $true)
if (-not $tail) { throw 'missing automatic publication branch' }
if ($BuildOnly -and $ast.ParamBlock.Parameters.Name.VariablePath.UserPath -notcontains 'BuildOnly') {
    throw 'build script does not expose -BuildOnly'
}
$selectedRoot = $Root; $output = $Root; $sourceRevision = 'fixture'; $PythonPath = 'fixture'
$assetName = 'ArchHub-Setup-0.exe'; $BuildId = 'fixture'
$statusName = 'status.txt'; $utf8 = [Text.UTF8Encoding]::new($false)
& ([scriptblock]::Create($tail.Extent.Text))
''')
    command = [PWSH, "-NoProfile", "-NonInteractive", "-File", str(harness),
               "-Build", str(ROOT / "../15.RELEASES/installer/build_release.ps1"), "-Root", str(tmp_path)]
    if mode == "build-only":
        command.append("-BuildOnly")
    result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    assert result.returncode == int(mode == "local-refused"), result.stdout + result.stderr
    recorded = calls.read_text().splitlines() if calls.exists() else []
    if mode == "build-only":
        assert recorded == []
        assert "Built stable artifact ArchHub-Setup-0.exe" in result.stdout
        assert not (tmp_path / "status.txt").exists()
    elif mode == "local":
        assert recorded == ["dryrun=True", "dryrun=False"]
        assert (tmp_path / "status.txt").read_text().startswith("PUBLISHED:")
    else:
        assert "HTTP 422: refused" in result.stderr
        assert recorded == ["dryrun=True"]
        assert not (tmp_path / "status.txt").exists()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _installer_bytes(build_id: str, built_at: str) -> bytes:
    """Stand-in installer: the files it lays into {app}, nothing else."""
    metadata = json.dumps({"format": 1, "build_id": build_id, "built_at": built_at},
                          separators=(",", ":")) + "\n"
    return json.dumps({"BUILD_ID": build_id, "BUILD_METADATA.json": metadata,
                       "app/__init__.py": "", "bridges/fixture.dll": "stub",
                       "nodelang/__release_marker__.py": "BUILD = %r\n" % build_id}).encode("utf-8")


def _write_installed_inventory(destination: Path, build_id: str, *, omit: tuple[str, ...] = ()) -> bytes:
    from nodelang.host_addin_retarget import LEGACY_IDENTITY_FILE, write_manifest

    source_files = (LEGACY_IDENTITY_FILE, "nodelang/data/baboom/persona.json", "app/__init__.py",
                    "app/credential_lock.py", "app/secrets_store.py", "bridges/rhino/archhub_mcp.py",
                    "bridges/blender/archhub_mcp/__init__.py", "bridges/sources/max_mcp/max_mcp_startup.py")
    host_files = [f"bridges/autocad/2026/{build_id}/AcadMCP.dll"]
    for year in (2020, 2023, 2024, 2025, 2027):
        base = f"bridges/revit/{year}"
        host_files.extend([f"{base}/host-artifacts.json", f"{base}/{build_id}/RevitMCP.dll",
                           f"{base}/{build_id}/RevitMCPCore.dll"])
    with TemporaryDirectory(dir=destination.parent) as fixture:
        source, hosts = Path(fixture) / "source", Path(fixture) / "hosts"
        for name in source_files:
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fixture source")
        for name in host_files:
            if name.startswith(omit):
                continue
            path = hosts / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fixture host file")
        write_manifest(source, hosts, destination)
    return destination.read_bytes()


def _build_output(folder: Path, build_id: str, built_at: str) -> Path:
    """The files the stable publisher checks, with stand-in payload bytes."""
    folder.mkdir(parents=True)
    asset = _installer_bytes(build_id, built_at)
    (folder / qu.ASSET_NAME).write_bytes(asset)
    metadata = json.dumps({"format": 1, "build_id": build_id, "built_at": built_at},
                          separators=(",", ":")) + "\n"
    (folder / "BUILD_METADATA.json").write_bytes(metadata.encode("utf-8"))
    (folder / "source-manifest.tsv").write_bytes(b"ARCHHUB_RELEASE_SOURCE_MANIFEST_V2\n")
    (folder / "studio-build.json").write_bytes(b'{"format":1}\n')
    installed = _write_installed_inventory(folder / "installed-source-manifest.tsv", build_id)
    manifest = {
        "format": 1, "build_id": build_id, "built_at": built_at,
        "build_metadata_sha256": _sha(metadata.encode("utf-8")),
        "source_revision": REVISION,
        "payload_manifest": "source-manifest.tsv",
        "payload_manifest_sha256": _sha((folder / "source-manifest.tsv").read_bytes()),
        "installed_source_manifest_sha256": _sha(installed),
        "studio_manifest": "studio-build.json",
        "studio_manifest_sha256": _sha((folder / "studio-build.json").read_bytes()),
        "studio_files": offer_check.STUDIO_FILES,
        "asset_name": qu.ASSET_NAME, "asset_sha256": _sha(asset), "asset_bytes": len(asset),
    }
    (folder / "release.json").write_text(json.dumps(manifest, indent=4) + "\n", encoding="utf-8")
    notes = "## Build\nBUILD_ID: %s\nBUILT_AT: %s\nSHA256 %s: %s\nSOURCE_REVISION: %s\n" % (
        build_id, built_at, qu.ASSET_NAME, _sha(asset), REVISION)
    (folder / "release-notes.md").write_bytes(notes.encode("utf-8"))
    return folder


def test_stable_publish_refuses_inventory_that_would_retire_working_hosts(tmp_path):
    import colleague_setup
    from nodelang.host_broker_installation import _registration

    released = _build_output(tmp_path / "release", "next", "2026-11-21T10:00:00Z")
    assert offer_check.reconcile(released)["build_id"] == "next"
    proposed = released / "installed-source-manifest.tsv"
    assert b"host-artifacts.json" not in proposed.read_bytes()
    empty = _write_installed_inventory(proposed, "next", omit=("bridges/revit/", "bridges/autocad/"))
    release_json = released / "release.json"
    metadata = json.loads(release_json.read_bytes())
    metadata["installed_source_manifest_sha256"] = _sha(empty)
    release_json.write_text(json.dumps(metadata), encoding="utf-8")
    with pytest.raises(offer_check.Refused, match="drop supported native host payloads: revit 2020.*autocad 2026"):
        offer_check.reconcile(released)

    root = tmp_path / "ArchHub"
    root.mkdir()
    (root / "HOST_ARTIFACTS.json").write_text('{"revit":{},"autocad":{}}', encoding="utf-8")
    env = {key: str(tmp_path / key) for key in ("APPDATA", "ProgramData")}
    year = "2025"
    assembly = root / f"bridges/revit/{year}/previous/RevitMCP.dll"
    assembly.parent.mkdir(parents=True)
    assembly.write_bytes(b"previous broker")
    registration = Path(env["APPDATA"]) / f"Autodesk/Revit/Addins/{year}/RevitMCP.addin"
    registration.parent.mkdir(parents=True)
    original = _registration(assembly)
    registration.write_bytes(original)
    outcome = colleague_setup.register_revit_add_ins(root, environment=env, detected_years=[year])
    assert outcome[0]["status"] == "refused"
    assert registration.read_bytes() == original
    assert not registration.with_suffix(".addin.retired").exists()


@pytest.mark.parametrize(("omit", "missing"), [
    ("bridges/revit/2024/next/RevitMCPCore.dll", "revit 2024"),
    ("bridges/autocad/2026/", "autocad 2026"),
])
def test_stable_coverage_refuses_one_missing_dll_or_year(tmp_path, omit, missing):
    manifest = tmp_path / "installed-source-manifest.tsv"
    _write_installed_inventory(manifest, "next", omit=(omit,))
    with pytest.raises(offer_check.Refused) as error:
        offer_check.check_host_payloads(manifest, "next")
    assert str(error.value) == f"stable release would drop supported native host payloads: {missing}"


def test_missing_host_pins_names_each_uncovered_year_before_any_compile(tmp_path):
    pin = {"size": 3, "sha256": "a" * 64}
    pins = {"schema": offer_check.HOST_PINS_SCHEMA}
    for host, years in offer_check.STABLE_HOST_YEARS.items():
        pins[host] = {str(year): {name: dict(pin) for name in offer_check.HOST_SDK_FILES[host][1]}
                      for year in years}
    path = tmp_path / "host-api-pins.json"
    path.write_text(json.dumps(pins))
    assert offer_check.missing_host_pins(path) == []
    assert offer_check.main(["--missing-host-pins", str(path)]) == 0
    del pins["revit"]["2027"]["RevitAPIUI.dll"]
    pins["autocad"]["2026"]["acmgd.dll"]["sha256"] = "not a digest"
    path.write_text(json.dumps(pins))
    assert offer_check.missing_host_pins(path) == ["revit 2027 (RevitAPIUI.dll)", "autocad 2026 (acmgd.dll)"]
    assert offer_check.main(["--missing-host-pins", str(path)]) == 1
    assert len(offer_check.missing_host_pins(tmp_path / "absent.json")) == 6


def test_the_committed_host_api_pins_cover_every_stable_year():
    assert offer_check.missing_host_pins(ROOT / "../15.RELEASES/windows/host-api-pins.json") == []


class _Body(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def _local_github(release_dir: Path, served_asset: bytes | None = None, downloads=None):
    """Serve the release exactly as GitHub would once publish_release.ps1 ran."""
    offer = offer_check.reconcile(release_dir)
    download_url = offer["github_release"]["assets"][0]["browser_download_url"]

    def opener(request, timeout=0):
        url = getattr(request, "full_url", request)
        if url == qu.RELEASE_API:
            return _Body(json.dumps(offer["github_release"]).encode("utf-8"))
        if url == download_url:
            if downloads is not None:
                downloads.append(url)
            data = served_asset if served_asset is not None else (release_dir / qu.ASSET_NAME).read_bytes()
            return _Body(data)
        raise AssertionError("unexpected network request: %s" % url)
    return opener


def _installed_app(folder: Path, build_id: str, built_at: str) -> Path:
    folder.mkdir(parents=True)
    (folder / "BUILD_ID").write_text(build_id, encoding="utf-8")
    (folder / "BUILD_METADATA.json").write_text(json.dumps(
        {"format": 1, "build_id": build_id, "built_at": built_at}) + "\n", encoding="utf-8")
    return folder


def test_recorded_local_light_origin_recovers_only_to_newer_verified_setup(tmp_path):
    app = tmp_path / "app"
    app.mkdir()
    origin = "20261119-0904-665c785+light-f10-b598855b"
    record = (b'{"format":1,"build_id":"20261119-0904-665c785+light-f10-b598855b",'
              b'"base_build":"20261119-0904-665c785","built_at":"2026-11-20T12:32:32Z",'
              b'"source_revision":"b598855b","stage":"light-f10-studio",'
              b'"note":"tip context-menus.jsx+api.js + compile_studio; not a new MSIX/Setup; '
              b'Goose receipt still required for full release"}\r\n')
    (app / "BUILD_ID").write_text(origin, encoding="utf-8")
    metadata = app / "BUILD_METADATA.json"
    metadata.write_bytes(record)
    assert qu.installed_build_id(app) == origin
    assert qu._ordering_refusal(app, {"build_id":"old","built_at":"2026-11-20T12:32:32Z"}, origin)
    assert not qu._BUILD_RE.fullmatch("BUILD_ID: " + origin)
    metadata.write_bytes(record.replace(b"12:32:32Z", b"12:32:31Z"))
    assert qu.installed_build_id(app) == ""
    metadata.write_bytes(record)
    (app / "BUILD_ID").write_text(origin + "x", encoding="utf-8")
    assert qu.installed_build_id(app) == ""
    (app / "BUILD_ID").write_text(origin, encoding="utf-8")

    target = "20261121-062548-44875457384-1-f662a21c576a"
    state = _fixture_state(tmp_path / "updater-state")
    before = _state_fingerprint(state)
    release = _build_output(tmp_path / "release", target, "2026-11-21T06:25:48Z")
    staged = qu.stage_if_newer(state, app, opener=_local_github(release))
    assert staged["staged"] and staged["bytes_verified"]
    calls = []
    applied = qu.apply_staged(state, app, runner=_fake_installer(calls), expect=(target, staged["sha256"]))
    assert applied["applied"] and len(calls) == 1
    assert qu.confirm_applied(state, app)["confirmed"]
    assert qu.installed_build_id(app) == target
    assert _state_fingerprint(state) == before


def _fixture_state(folder: Path) -> Path:
    """A throwaway graph (the persisted Cell shape, in WAL) plus user config."""
    folder.mkdir(parents=True)
    connection = sqlite3.connect(folder / "archhub-test.universal.sqlite3")
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("CREATE TABLE cells (id TEXT PRIMARY KEY, link0 TEXT, link1 TEXT, atom BLOB)")
    connection.executemany("INSERT INTO cells VALUES (?, ?, ?, ?)",
                           [("c%03d" % i, "c%03d" % (i - 1), "", ("atom-%d" % i).encode()) for i in range(200)])
    connection.commit()
    connection.close()
    (folder / "settings.json").write_text(json.dumps({"default_model": "fixture", "theme": "dark"}), encoding="utf-8")
    (folder / "window-layout.json").write_text('{"panels":["Properties"]}', encoding="utf-8")
    return folder


def _state_fingerprint(state: Path) -> dict:
    return {str(p.relative_to(state)): _sha(p.read_bytes())
            for p in sorted(state.rglob("*")) if p.is_file() and "updates" not in p.relative_to(state).parts}


def _fake_installer(calls):
    """Inno stand-in: lays its files into /DIR= only, as ArchHub.iss does."""
    class _Done:
        returncode = 0

    def runner(argv, **_options):
        from nodelang.host_addin_retarget import HEADER, save_receipt

        calls.append(argv)
        target = Path(next(a for a in argv if a.startswith("/DIR="))[len("/DIR="):])
        payload = json.loads(Path(argv[0]).read_bytes())
        build_id = payload.pop("BUILD_ID")
        manifest = [HEADER, "path\tsha256"]
        for relative, text in payload.items():
            destination = target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            content = text.encode("utf-8")
            destination.write_bytes(content)
            if "/" in relative:
                manifest.append(relative + "\t" + _sha(content))
        raw = ("\n".join(manifest) + "\n").encode("utf-8")
        (target / "source-manifest.tsv").write_bytes(raw)
        save_receipt(target, raw, {}, ())
        marker = target / "BUILD_ID"
        marker.write_text(build_id, encoding="utf-8")
        # Some Windows filesystems cache a recent wall-clock tick for writes.
        os.utime(marker, ns=(time.time_ns(), time.time_ns()))
        return _Done()
    return runner


def test_newer_local_release_is_verified_applied_confirmed_and_keeps_graph_and_config(tmp_path):
    release = _build_output(tmp_path / "release", "20260924-0900-abc1234", "2026-09-24T05:00:00Z")
    app = _installed_app(tmp_path / "ArchHub", "20260923-1945-72bcaae", "2026-09-23T15:57:49Z")
    state = _fixture_state(tmp_path / "ArchHub-Test")
    before = _state_fingerprint(state)
    downloads = []

    staged = qu.stage_if_newer(state, app, opener=_local_github(release, downloads=downloads))
    assert staged["staged"] is True and staged["status"] == "staged", staged
    assert staged["build_id"] == "20260924-0900-abc1234" and staged["bytes_verified"] is True
    assert staged["sha256"] == _sha((release / qu.ASSET_NAME).read_bytes())
    assert _sha((state / "updates" / qu.ASSET_NAME).read_bytes()) == staged["sha256"]
    assert len(downloads) == 1
    assert qu.installed_build_id(app) == "20260923-1945-72bcaae", "staging never installs"

    calls = []
    applied = qu.apply_staged(state, app, runner=_fake_installer(calls))
    assert applied["applied"] is True and applied["status"] == "awaiting_boot", applied
    assert calls and "/VERYSILENT" in calls[0] and "/DIR=" + str(app) in calls[0]
    confirmed = qu.confirm_applied(state, app)
    assert confirmed["confirmed"] is True and confirmed["status"] == "confirmed", confirmed
    assert qu.installed_build_id(app) == "20260924-0900-abc1234"

    assert _state_fingerprint(state) == before, "update changed the graph or user config"
    connection = sqlite3.connect("file:%s?mode=ro" % (state / "archhub-test.universal.sqlite3").as_posix(), uri=True)
    try:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute("SELECT COUNT(*) FROM cells").fetchone()[0] == 200
    finally:
        connection.close()

    again = qu.stage_if_newer(state, app, opener=_local_github(release, downloads=downloads))
    assert again == {"staged": False, "reason": "up to date", "build_id": "20260924-0900-abc1234", "source": "api.github.com"}
    assert len(downloads) == 1, "an installed build is never downloaded again"


@pytest.mark.parametrize("offered_id,offered_at,reason", [
    ("20260923-1945-72bcaae", "2026-09-23T15:57:49Z", "up to date"),
    ("20260923-1946-rebuilt", "2026-09-23T15:57:49Z", "not newer"),
    ("20260918-1700-b63fdf3", "2026-09-18T12:43:29Z", "not newer"),
])
def test_equal_or_older_release_is_refused_without_download(tmp_path, offered_id, offered_at, reason):
    release = _build_output(tmp_path / "release", offered_id, offered_at)
    app = _installed_app(tmp_path / "ArchHub", "20260923-1945-72bcaae", "2026-09-23T15:57:49Z")
    state = _fixture_state(tmp_path / "ArchHub-Test")
    downloads = []
    out = qu.stage_if_newer(state, app, opener=_local_github(release, downloads=downloads))
    assert out["staged"] is False and reason in out["reason"], out
    assert downloads == []
    assert not (state / "updates" / qu.ASSET_NAME).exists()
    assert qu.installed_build_id(app) == "20260923-1945-72bcaae"


def test_corrupt_download_is_refused_and_nothing_is_staged_or_installed(tmp_path):
    release = _build_output(tmp_path / "release", "20260924-0900-abc1234", "2026-09-24T05:00:00Z")
    app = _installed_app(tmp_path / "ArchHub", "20260923-1945-72bcaae", "2026-09-23T15:57:49Z")
    state = _fixture_state(tmp_path / "ArchHub-Test")
    good = (release / qu.ASSET_NAME).read_bytes()
    corrupt = good[:-1] + bytes([good[-1] ^ 0xFF])
    out = qu.stage_if_newer(state, app, opener=_local_github(release, served_asset=corrupt))
    assert out["staged"] is False and "did not match published SHA-256" in out["reason"], out
    assert not (state / "updates" / qu.ASSET_NAME).exists()
    assert not (state / "updates" / "staged.json").exists()
    assert not list((state / "updates").glob(".download-*")), "partial download retained"
    refused = qu.apply_staged(state, app, runner=_fake_installer([]))
    assert refused["applied"] is False
    assert qu.installed_build_id(app) == "20260923-1945-72bcaae"


def test_staged_installer_altered_on_disk_is_never_run(tmp_path):
    release = _build_output(tmp_path / "release", "20260924-0900-abc1234", "2026-09-24T05:00:00Z")
    app = _installed_app(tmp_path / "ArchHub", "20260923-1945-72bcaae", "2026-09-23T15:57:49Z")
    state = _fixture_state(tmp_path / "ArchHub-Test")
    assert qu.stage_if_newer(state, app, opener=_local_github(release))["staged"] is True
    (state / "updates" / qu.ASSET_NAME).write_bytes(b"swapped after verification")
    calls = []
    out = qu.apply_staged(state, app, runner=_fake_installer(calls))
    assert out["applied"] is False and "SHA-256" in out["reason"], out
    assert calls == [] and qu.installed_build_id(app) == "20260923-1945-72bcaae"


@pytest.mark.skipif(not PWSH, reason="Windows publisher requires PowerShell")
def test_preview_prose_edit_keeps_machine_block_assets_and_stable(tmp_path):
    from copy import deepcopy
    setup_sha = hashlib.sha256(b"setup").hexdigest()
    manifest = {"build_id": "20261122-preview", "built_at": "2026-11-22T01:00:00Z",
                "asset_sha256": setup_sha, "asset_bytes": 5, "source_revision": REVISION,
                "requirements_sha256": "a" * 64}
    path = tmp_path / "release.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    block = ("## Build\nBUILD_ID: 20261122-preview\nBUILT_AT: 2026-11-22T01:00:00Z\n"
             f"SHA256 {qu.ASSET_NAME}: {setup_sha}\nSOURCE_REVISION: {REVISION}\nREQUIREMENTS_SHA256: " + "a" * 64 + "\n")
    (tmp_path / "release-notes.md").write_text(block, encoding="utf-8")
    prose = tmp_path / "human.md"
    prose.write_text("Updated preview instructions.", encoding="utf-8")
    tag = "build-" + manifest["build_id"]
    url = f"https://github.com/Fargaly/ArchHub/releases/download/{tag}/"
    assets = [{"id": i, "name": name, "size": size, "digest": "sha256:" + digest,
               "browser_download_url": url + name} for i, (name, size, digest) in enumerate([
                   (qu.ASSET_NAME, 5, setup_sha), ("release.json", path.stat().st_size, hashlib.sha256(path.read_bytes()).hexdigest())], 1)]
    preview = {"id": 42, "tag_name": tag, "draft": False, "prerelease": True, "assets": assets, "body": "Old notes\n\n" + block}
    stable = {**deepcopy(preview), "id": 10, "prerelease": False, "tag_name": "stable"}
    original = deepcopy(stable), deepcopy(assets)
    def snap(name, value):
        (tmp_path / (name + '.json')).write_text(json.dumps(value), encoding='utf-8')
    (tmp_path / "revision").write_text(REVISION)
    snap('stable', stable)
    snap('preview', preview)
    harness = tmp_path / 'outer.ps1'
    harness.write_text(r"""param($publisher,$root,$tag,$whichPython,$faultPhase,$faultJson,[switch]$PlanOnly)
$ErrorActionPreference='Stop'
function gh {
    $global:LASTEXITCODE=0
    if ($args[0] -ne 'api') { throw 'unexpected GitHub action' }
    if ($args[1] -ceq 'repos/Fargaly/ArchHub/releases/latest') { Get-Content -Raw -Encoding UTF8 "$root/stable.json"; return }
    if ($args[1] -ceq "repos/Fargaly/ArchHub/releases/tags/$tag") { Get-Content -Raw -Encoding UTF8 "$root/preview.json"; return }
    if ($args[1] -ceq "repos/Fargaly/ArchHub/commits/tags/$tag") { Get-Content "$root/revision"; return }
    Add-Content "$root/attempts" ($args[1])
    if (($args -join ' ') -notmatch '^api repos/Fargaly/ArchHub/releases/42 --method PATCH --field body=@.+ --silent$') { throw 'unexpected write' }
    $release = Get-Content -Raw -Encoding UTF8 "$root/preview.json" | ConvertFrom-Json
    $release.body = [IO.File]::ReadAllText($args[5].Substring(6))
    [IO.File]::WriteAllText("$root/preview.json", ($release | ConvertTo-Json -Depth 10))
    Add-Content "$root/writes" 'body'
}
function FixtureChecker {
    if ($args[-1] -eq $faultPhase) { $global:LASTEXITCODE=0; Get-Content -LiteralPath $faultJson -Raw -Encoding UTF8; return }
    & $whichPython @args
}
$checker = if ($faultPhase) { 'FixtureChecker' } else { $whichPython }
& $publisher -ReleaseDirectory $root -PreviewTag $tag -PreviewNotesFile "$root/human.md" -PythonPath $checker -DryRun:$PlanOnly
""", encoding='utf-8')
    def run(selected_tag=tag, *extra):
        return subprocess.run([PWSH, '-NoProfile', '-NonInteractive', '-File', str(harness),
                               str(ROOT / '../15.RELEASES/windows/publish_release.ps1'), str(tmp_path),
                               selected_tag, sys.executable, *extra], capture_output=True, timeout=90)
    good = {"ok":True, "changed":False, "id":42, "stable_tag":"stable"}
    for verdict in ({**good, "ok":False}, {**good, "ok":"true"}, {**good, "changed":"false"},
                    {**good, "id":10, "changed":True}, {"ok":True}, [good]):
        snap('fault', verdict)
        for switches in ((), ('-PlanOnly',)):
            bad = run(tag, 'before', str(tmp_path / 'fault.json'), *switches)
            assert bad.returncode != 0 and b'verified' not in bad.stdout.lower(), bad.stdout
            assert b'verdict' in bad.stderr.lower(), bad.stderr
            assert not (tmp_path / 'attempts').exists()
    for changes in ({"ok":False}, {"changed":True}, {"id":10}):
        snap('preview', dict(preview, body='Updated preview instructions.\n\n' + block))
        snap('fault', {**good, **changes})
        bad = run(tag, 'after', str(tmp_path / 'fault.json'))
        assert bad.returncode != 0 and b'verified published' not in bad.stdout.lower()
        assert b'verdict' in bad.stderr.lower(), bad.stderr
        assert not (tmp_path / 'attempts').exists()
    minimal = "\n".join(block.splitlines()[:4]) + "\n"
    snap('preview', dict(preview, body='Existing intro\n\n' + minimal))
    result = run()
    assert result.returncode == 0, result.stdout + result.stderr
    edited = json.loads((tmp_path / 'preview.json').read_text(encoding='utf-8'))
    assert edited['body'] == 'Updated preview instructions.\n\n' + block
    assert (json.loads((tmp_path / 'stable.json').read_text()), edited['assets']) == original
    assert offer_check.updater_reads(edited, channel='preview')['tag'] == tag
    assert offer_check.updater_reads(edited) is None
    edited['body'] = edited['body'].replace('\n', '\r\n')
    snap('preview', edited)
    assert run().returncode == 0
    alias = dict(edited, tag_name='build-wrong')
    snap('preview', alias)
    assert run('build-wrong').returncode != 0
    for conflict in (block + 'BUILT_AT: bad\n', block.replace(REVISION, 'b' * 40),
                     minimal + 'SOURCE_REVISION: wrong\n', minimal + minimal, minimal.replace('BUILT_AT:', 'TIME:')):
        snap('preview', dict(edited, body=conflict))
        assert run().returncode != 0
    snap('preview', edited)
    prose.write_text('BUILD_ID: another-build', encoding='utf-8')
    assert run().returncode != 0
    assert (tmp_path / 'writes').read_text().splitlines() == ['body']
    prose.write_text('Updated preview instructions.', encoding='utf-8')
    (tmp_path / "after-revision").write_text(REVISION)
    for label, release in (('stable', stable), ('preview', edited)):
        snap('before-' + label, release)
        snap('after-' + label, release)
    for label, release in (('stable', stable), ('preview', edited)):
        different = deepcopy(release)
        if label == 'stable':
            different['id'] += 1
        else:
            different['assets'][0]['id'] += 1
        snap('after-' + label, different)
        with pytest.raises(offer_check.Refused, match='readback'):
            offer_check.preview_notes(tmp_path, tag, prose, REVISION, tmp_path, 'after')
        snap('after-' + label, release)


def test_publish_check_refuses_build_output_whose_bytes_do_not_reconcile(tmp_path):
    release = _build_output(tmp_path / "release", "20260924-0900-abc1234", "2026-09-24T05:00:00Z")
    with (release / qu.ASSET_NAME).open("ab") as stream:
        stream.write(b"!")
    with pytest.raises(offer_check.Refused, match="asset_bytes.*asset_sha256|asset_sha256"):
        offer_check.reconcile(release)
    release2 = _build_output(tmp_path / "release2", "20260924-0900-abc1234", "2026-09-24T05:00:00Z")
    with pytest.raises(offer_check.Refused, match="source_revision"):
        offer_check.reconcile(release2, expected_revision="0" * 40)


def test_a_prose_release_body_is_unreadable_to_installed_users(tmp_path):
    """build-20260918-1700-b63fdf3 was uploaded by hand with a prose body:
    every installed updater reads it as 'no release information'."""
    release = _build_output(tmp_path / "release", "20260924-0900-abc1234", "2026-09-24T05:00:00Z")
    offer = offer_check.reconcile(release)
    assert offer_check.updater_reads(offer["github_release"])["build_id"] == "20260924-0900-abc1234"
    prose = dict(offer["github_release"], body="Studio built from the founder's design.")
    assert offer_check.updater_reads(prose) is None
    (release / "release-notes.md").write_bytes(b"Studio built from the founder's design.\n")
    with pytest.raises(offer_check.Refused, match="notes"):
        offer_check.reconcile(release)


def test_release_notes_must_keep_build_block_and_parse_with_quiet_update(tmp_path):
    """F343: prose release notes are admitted only when they keep the ## Build
    block (exactly one BUILD_ID and one SHA256 ArchHub-Setup-0.exe line)."""
    build_id = "20261113-0022-60dc0f8"
    built_at = "2026-11-12T20:22:42Z"
    release = _build_output(tmp_path / "release", build_id, built_at)
    asset_sha = _sha((release / qu.ASSET_NAME).read_bytes())
    valid_with_prose = (
        "## What changed\n\n- Settings follows the approved board.\n\n"
        "## Build\n```\n"
        f"BUILD_ID: {build_id}\n"
        f"BUILT_AT: {built_at}\n"
        f"SHA256 {qu.ASSET_NAME}: {asset_sha}\n"
        f"SOURCE_REVISION: {REVISION}\n"
        "```\n"
    )
    (release / "release-notes.md").write_bytes(valid_with_prose.encode("utf-8"))
    offer = offer_check.reconcile(release)
    parsed = offer_check.updater_reads(offer["github_release"])
    assert parsed is not None
    assert parsed["build_id"] == build_id
    assert parsed["sha256"] == asset_sha

    for bad_notes in (
        valid_with_prose.replace("## Build\n", ""),
        re.sub(r"(?m)^BUILD_ID:.*\n", "", valid_with_prose),
        re.sub(r"(?m)^SHA256 .*\n", "", valid_with_prose),
        valid_with_prose + f"BUILD_ID: {build_id}\n",
        valid_with_prose + f"SHA256 {qu.ASSET_NAME}: {asset_sha}\n",
        f"BUILD_ID: {build_id}\nBUILT_AT: {built_at}\nSHA256 {qu.ASSET_NAME}: {asset_sha}\n## Build\n",
    ):
        (release / "release-notes.md").write_bytes(bad_notes.encode("utf-8"))
        with pytest.raises(offer_check.Refused, match="notes"):
            offer_check.reconcile(release)


OLDER_LIVE = lambda *_repository: {"build_id": "20260918-1700-b63fdf3", "built_at": "2026-09-18T12:43:29Z"}
FREE_AND_PUSHED = lambda url: 404 if "/git/ref/tags/" in url else 200


def test_publish_check_orders_against_live_latest_even_when_its_body_is_unreadable(tmp_path):
    release = _build_output(tmp_path / "release", "20260924-0900-abc1234", "2026-09-24T05:00:00Z")
    ok = offer_check.check(release, live=True, latest_reader=lambda: None, status=FREE_AND_PUSHED,
                           live_manifest=OLDER_LIVE)
    assert ok["ok"] and ok["remote"] == {"tag_free": True, "source_revision_pushed": True}
    with pytest.raises(offer_check.Refused, match="not newer than the live latest"):
        offer_check.check(release, live=True, latest_reader=lambda: None, status=FREE_AND_PUSHED,
                          live_manifest=lambda *_r: {"build_id": "later", "built_at": "2026-09-25T00:00:00Z"})
    with pytest.raises(offer_check.Refused, match="cannot verify the live latest"):
        offer_check.check(release, live=True, latest_reader=lambda: None, status=FREE_AND_PUSHED,
                          live_manifest=lambda *_r: None)
    with pytest.raises(offer_check.Refused, match="already exists"):
        offer_check.check(release, live=True, latest_reader=lambda: None, status=lambda url: 200,
                          live_manifest=OLDER_LIVE)
    with pytest.raises(offer_check.Refused, match="push it first"):
        offer_check.check(release, live=True, latest_reader=lambda: None, live_manifest=OLDER_LIVE,
                          status=lambda url: 404)


def test_studio_file_count_must_match_the_reviewed_build(tmp_path):
    release = _build_output(tmp_path / "release", "20260924-0900-abc1234", "2026-09-24T05:00:00Z")
    assert offer_check.reconcile(release)["build_id"] == "20260924-0900-abc1234"
    manifest = json.loads((release / "release.json").read_text(encoding="utf-8"))
    for wrong in (13, 9, "10", None):
        manifest["studio_files"] = wrong
        (release / "release.json").write_text(json.dumps(manifest), encoding="utf-8")
        with pytest.raises(offer_check.Refused, match="studio_files"):
            offer_check.reconcile(release)


def test_repository_is_passed_through_and_only_the_updaters_repository_is_readable(tmp_path):
    release = _build_output(tmp_path / "release", "20260924-0900-abc1234", "2026-09-24T05:00:00Z")
    offer = offer_check.reconcile(release, repository="someone/fork")
    assert offer["github_release"]["assets"][0]["browser_download_url"].startswith(
        "https://github.com/someone/fork/releases/download/")
    seen, manifests = [], []
    def status(url):
        seen.append(url)
        return FREE_AND_PUSHED(url)
    with pytest.raises(offer_check.Refused, match="would not read"):
        offer_check.check(release, repository="someone/fork", live=True, status=status,
                          latest_reader=lambda: None, live_manifest=lambda r: manifests.append(r))
    assert seen == [], "a release the updater cannot read is refused before any live read"
    offer_check.check(release, repository="Fargaly/ArchHub", live=True, status=status,
                      latest_reader=lambda: None, live_manifest=lambda r: manifests.append(r) or OLDER_LIVE())
    assert manifests == ["Fargaly/ArchHub"]
    assert seen and all(u.startswith("https://api.github.com/repos/Fargaly/ArchHub/") for u in seen)
    publish = (ROOT / "../15.RELEASES/windows/publish_release.ps1").read_text(encoding="utf-8")
    assert "'--repository', $Repository" in publish
    workflow = (ROOT / "../.github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "-Repository $env:GH_REPO" in workflow


@pytest.mark.parametrize("code", [403, 429, 500])
def test_rate_limited_or_forbidden_github_reads_refuse_and_never_read_as_tag_exists(tmp_path, code):
    release = _build_output(tmp_path / "release", "20260924-0900-abc1234", "2026-09-24T05:00:00Z")
    with pytest.raises(offer_check.Refused) as refused:
        offer_check.check(release, live=True, latest_reader=lambda: None, live_manifest=OLDER_LIVE,
                          status=lambda url: code if "/git/ref/tags/" in url else 200)
    assert "cannot verify the tag" in str(refused.value) and "already exists" not in str(refused.value)
    with pytest.raises(offer_check.Refused, match="cannot verify the source revision"):
        offer_check.check(release, live=True, latest_reader=lambda: None, live_manifest=OLDER_LIVE,
                          status=lambda url: 404 if "/git/ref/tags/" in url else code)


def test_live_reads_use_gh_token_when_present_and_are_anonymous_otherwise(monkeypatch):
    sent = []
    class _Answer:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *_exc): return False
    def urlopen(request, timeout=0):
        sent.append(request.get_header("Authorization"))
        return _Answer()
    monkeypatch.setattr(offer_check.urllib.request, "urlopen", urlopen)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    import shutil
    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert offer_check._status("https://api.github.com/repos/Fargaly/ArchHub/commits/x") == 200
    # A publisher signed in to gh reads with that account, never the shared anonymous quota.
    monkeypatch.setattr(shutil, "which", lambda name: "gh.exe" if name == "gh" else None)
    monkeypatch.setattr(qu.subprocess, "run", lambda argv, **o: SimpleNamespace(
        returncode=0, stdout="fixture-gh-credential\n") if argv[1:] == ["auth", "token"] else pytest.fail(argv))
    assert offer_check._status("https://api.github.com/repos/Fargaly/ArchHub/commits/x") == 200
    monkeypatch.setenv("GH_TOKEN", "fixture-credential-not-real")
    assert offer_check._status("https://api.github.com/repos/Fargaly/ArchHub/commits/x") == 200
    assert sent == [None, "Bearer fixture-gh-credential", "Bearer fixture-credential-not-real"]


def test_publication_feed_check_reads_latest_with_the_signed_in_gh_account(monkeypatch):
    """check_update_offer's after-check calls qu.read_latest_release; it must not use the anonymous quota."""
    import shutil
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(shutil, "which", lambda name: "gh.exe" if name == "gh" else None)
    monkeypatch.setattr(qu.subprocess, "run", lambda argv, **o: SimpleNamespace(returncode=0, stdout="fixture-gh-credential\n"))
    sent = []
    def opener(request, timeout=0):
        sent.append((request.full_url, request.unredirected_hdrs.get("Authorization")))
        raise OSError("offline")
    for channel in ("stable", "preview"):
        assert qu.read_latest_release(opener, channel=channel) is None
    assert sent == [(qu.RELEASE_API, "Bearer fixture-gh-credential"),
                    (qu.RELEASE_API.rsplit("/", 1)[0] + "?per_page=20", "Bearer fixture-gh-credential")]


def test_real_installer_deletes_only_named_application_files_never_user_state():
    iss = (ROOT / "../15.RELEASES/installer" / "ArchHub.iss").read_text(encoding="utf-8")
    assert re.search(r"(?m)^DefaultDirName=\{localappdata\}\\ArchHub\s*$", iss)
    uninstall = iss.split('[UninstallDelete]', 1)[1].split('\n[', 1)[0]
    removed = re.findall(r'(?m)^Type:\s*(\w+);\s*Name:\s*"([^"]+)"', uninstall)
    assert removed == [('files', '{app}\\.setup-recovery.lock')], removed  # two bytes Setup makes, no user data
    section = iss.split("[InstallDelete]", 1)[1].split("\n[", 1)[0]
    entries = re.findall(r'(?m)^Type:\s*(\w+);\s*Name:\s*"([^"]+)"', section)
    assert entries == [], entries
    from nodelang.user_paths import state_directory
    assert state_directory() == Path(os.environ["ARCHHUB_TEST_STATE_DIR"])
    assert not {'state', 'updates', 'web-profile'} & set(qu._PAYLOAD_DIRS), "rollback must not own user data"

@pytest.mark.parametrize("exit_code", [0, 10])
def test_postinstall_failure_is_reported_and_stale_identity_never_applied(tmp_path, exit_code):
    release = _build_output(tmp_path / "release", "20260924-0900-abc1234", "2026-09-24T05:00:00Z")
    app = _installed_app(tmp_path / "ArchHub", "20260923-1945-72bcaae", "2026-09-23T15:57:49Z")
    state = _fixture_state(tmp_path / "ArchHub-Test")
    before = _state_fingerprint(state)
    qu.stage_if_newer(state, app, opener=_local_github(release))

    def failed_installer(argv, **options):
        assert '/DIR=' + str(app) in argv
        log = Path(next(arg[len('/LOG='):] for arg in argv if arg.startswith('/LOG=')))
        log.write_text('ArchHub Setup refused: Post-install failed: Product prune failed.\n')
        return type('Result', (), {'returncode': exit_code})()

    result = qu.apply_staged(state, app, runner=failed_installer, stop_runtime=None)
    assert result['applied'] is False and result['status'] == 'failed'
    assert result['reason'] == 'installer failed: Post-install failed: Product prune failed.'
    assert (app / 'BUILD_ID').read_text() == '20260923-1945-72bcaae'
    assert _state_fingerprint(state) == before


def test_setup_finding_an_agent_busy_keeps_the_same_build_staged_for_a_retry(tmp_path):
    """UPDATERWORKS: Setup's own connector check refused (an agent was busy). That was recorded as a failed
    update, so the founder's updater waited for a newer release and never retried 7a222b2."""
    release = _build_output(tmp_path / "release", "20260924-0900-abc1234", "2026-09-24T05:00:00Z")
    app = _installed_app(tmp_path / "ArchHub", "20260923-1945-72bcaae", "2026-09-23T15:57:49Z")
    state = _fixture_state(tmp_path / "ArchHub-Test")
    qu.stage_if_newer(state, app, opener=_local_github(release))

    def busy_installer(argv, **options):
        log = Path(next(arg[len('/LOG='):] for arg in argv if arg.startswith('/LOG=')))
        log.write_text('ArchHub Setup refused: An agent is still using ArchHub (deferred: pid 46352: 1 call(s) '
                       'in flight; nothing touched). Your installed files were kept.\n')
        return type('Result', (), {'returncode': 1})()

    result = qu.apply_staged(state, app, runner=busy_installer, stop_runtime=None)
    assert result['status'] == 'waiting' and result['applied'] is False
    assert 'pid' not in result['reason'] and 'deferred' not in result['reason']
    assert (app / 'BUILD_ID').read_text() == '20260923-1945-72bcaae'
    again = qu.staged_update(state, app)
    assert again['staged'] is True and again['status'] == 'staged'
    assert again['build_id'] == '20260924-0900-abc1234'


@pytest.mark.parametrize("outcome", ["installed", "failed"])
def test_hand_off_waits_for_the_closing_desktop_then_installs_or_reopens_the_old_build(tmp_path, monkeypatch, outcome):
    """UPDATERWORKS: Restart used to relaunch while the old desktop still held its profile; the
    new launch gave up and ArchHub stayed closed. The helper waits for the desktop and its
    in-folder launcher, installs once, and always leaves ArchHub open after a Restart."""
    state, app = tmp_path / "state", tmp_path / "ArchHub"
    desktop = iter([True, True, False, False, False])
    attempts, relaunched, reopened = [], [], []

    def apply(*_args, **_kwargs):
        attempts.append(1)
        if len(attempts) == 1:  # the old launcher is still exiting
            return {"applied": False, "status": "failed", "reason": qu._LAUNCHER_HOLDS_INSTALL}
        if outcome == "installed":
            return {"applied": True, "build_id": "20261120-0100-aaaaaaa"}
        return {"applied": False, "status": "failed", "reason": "installer failed (exit 5)"}

    monkeypatch.setattr(qu, "state_directory", lambda: state)
    monkeypatch.setattr(qu, "_desktop_running", lambda: next(desktop))
    monkeypatch.setattr(qu, "apply_staged", apply)
    monkeypatch.setattr(qu, "_relaunch", lambda directory: relaunched.append(directory))
    monkeypatch.setattr(qu, "_reopen_after_update",
                        lambda _state, directory, build, sleep, tray=False: reopened.append(build) or True)
    code = qu.hand_off(app, relaunch=True, sleep=lambda _seconds: None)
    log = (state / "logs" / "updates.log").read_text(encoding="utf-8")
    assert len(attempts) == 2
    if outcome == "installed":
        assert (code, reopened, relaunched) == (0, ["20261120-0100-aaaaaaa"], [])
        assert "update: installed 20261120-0100-aaaaaaa" in log and "update: confirmed" in log
    else:
        assert (code, reopened, relaunched) == (1, [], [app])
        assert "update: error installer failed (exit 5)" in log


def test_hand_off_never_installs_over_a_desktop_that_stays_open(tmp_path, monkeypatch):
    state = tmp_path / "state"
    monkeypatch.setattr(qu, "state_directory", lambda: state)
    monkeypatch.setattr(qu, "_desktop_running", lambda: True)
    monkeypatch.setattr(qu, "apply_staged", lambda *_a, **_k: pytest.fail("installed over an open desktop"))
    monkeypatch.setattr(qu, "_relaunch", lambda _d: pytest.fail("second desktop started"))
    assert qu.hand_off(tmp_path / "ArchHub", relaunch=True, sleep=lambda _s: None, wait_seconds=2) == 0
    assert "install waits for the next start" in (state / "logs" / "updates.log").read_text(encoding="utf-8")


def test_restart_and_quit_hand_the_install_to_one_hidden_helper(tmp_path, monkeypatch):
    from nodelang import nograph_launcher

    started = []
    monkeypatch.setattr(subprocess, "Popen", lambda argv, **options: started.append((argv, options)))
    for relaunch in (True, False):
        update = SimpleNamespace(apply_on_quit=lambda: True, close=lambda: None)
        lock = SimpleNamespace(close=lambda: None)
        nograph_launcher._arm_staged_update(update, tmp_path, tmp_path / "ArchHub", lock, relaunch=relaunch)
    hidden = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    assert len(started) == 2
    for (argv, options), relaunch in zip(started, (True, False)):
        assert argv[4:6] == ["--apply-staged", str(tmp_path / "ArchHub")]
        assert ("--relaunch" in argv) is relaunch
        assert "wscript" not in " ".join(argv).lower()
        assert options["creationflags"] & hidden == hidden


def test_feed_read_retries_quietly_and_logs_why_it_failed(tmp_path):
    import urllib.error

    calls, waits = [], []

    def limited(request, timeout=0):
        calls.append(request.full_url)
        raise urllib.error.HTTPError(request.full_url, 403, "rate limit", {"X-RateLimit-Remaining": "0"}, None)

    assert qu.read_latest_release_retrying(limited, (2, 8), waits.append) is None
    assert (len(calls), waits, qu.read_latest_release.cause) == (3, [2, 8], "HTTP 403 rate limited")

    def gone(request, timeout=0):
        calls.append(request.full_url)
        raise urllib.error.HTTPError(request.full_url, 404, "missing", {}, None)

    calls.clear()
    assert qu.read_latest_release_retrying(gone, (2, 8), waits.append) is None
    assert (len(calls), qu.read_latest_release.cause) == (1, "HTTP 404")
    state, app = tmp_path / "state", tmp_path / "app"
    app.mkdir()
    qu.note_check(state, app, {"staged": False, "build_id": "", "reason": "no release information",
                               "cause": "HTTP 403 rate limited"})
    assert ("update: error no release information (HTTP 403 rate limited)"
            in (state / "logs" / "updates.log").read_text(encoding="utf-8"))


def _api_refused_then_website(release_dir, code, offer_edit=None, calls=None):
    """GitHub API answers ``code``; archhub.io/download.json and the release's own release.json still serve."""
    import urllib.error
    record = json.loads((release_dir / "release.json").read_text(encoding="utf-8-sig"))
    offer = {**record, **(offer_edit or {})}
    github = _local_github(release_dir)

    def opener(request, timeout=0):
        url = getattr(request, "full_url", request)
        if calls is not None:
            calls.append(url)
        if url == qu.RELEASE_API:
            if code == 200:
                return github(request, timeout)
            headers = {"X-RateLimit-Remaining": "0"} if code in (403, 429) else {}
            raise urllib.error.HTTPError(url, code, "refused", headers, None)
        if url == qu.OFFER_URL:
            return _Body(json.dumps(offer).encode("utf-8"))
        if url == qu.RELEASE_RECORD % ("build-" + record["build_id"]):
            return _Body(json.dumps(record).encode("utf-8"))
        if url.endswith("/release.json"):
            raise urllib.error.HTTPError(url, 404, "missing", {}, None)
        return github(request, timeout)
    return opener


@pytest.mark.parametrize("code", [403, 429])
def test_rate_limited_api_falls_back_to_the_verified_website_offer(tmp_path, monkeypatch, code):
    monkeypatch.setattr(qu, "_RELEASE_RETRY_WAITS", ())
    release = _build_output(tmp_path / "release", "20260924-0900-abc1234", "2026-09-24T05:00:00Z")
    app = _installed_app(tmp_path / "ArchHub", "20260923-1945-72bcaae", "2026-09-23T15:57:49Z")
    state = tmp_path / "state"
    sha = json.loads((release / "release.json").read_text(encoding="utf-8-sig"))["asset_sha256"]
    result = qu.note_check(state, app, qu.stage_if_newer(state, app, opener=_api_refused_then_website(release, code)))
    assert result["staged"] is True and result["build_id"] == "20260924-0900-abc1234" and result["sha256"] == sha
    log = (state / "logs" / "updates.log").read_text(encoding="utf-8")
    assert "update: source https://archhub.io/download.json (verified against GitHub release build-20260924-0900-abc1234)" in log
    assert "update: staged 20260924-0900-abc1234" in log


@pytest.mark.parametrize("edit", [{"asset_sha256": "0" * 64}, {"build_id": "20260930-0900-fff9999"}])
def test_website_offer_that_differs_from_the_github_release_is_never_staged(tmp_path, monkeypatch, edit):
    monkeypatch.setattr(qu, "_RELEASE_RETRY_WAITS", ())
    release = _build_output(tmp_path / "release", "20260924-0900-abc1234", "2026-09-24T05:00:00Z")
    app = _installed_app(tmp_path / "ArchHub", "20260923-1945-72bcaae", "2026-09-23T15:57:49Z")
    state, calls = tmp_path / "state", []
    result = qu.note_check(state, app, qu.stage_if_newer(state, app, opener=_api_refused_then_website(release, 403, edit, calls)))
    assert result["staged"] is False and result["reason"] == "no release information" and "source" not in result
    assert not any(url.endswith(qu.ASSET_NAME) for url in calls)
    assert not (state / "updates" / qu.ASSET_NAME).exists()
    log = (state / "logs" / "updates.log").read_text(encoding="utf-8")
    assert "update: https://archhub.io/download.json not used (" in log
    assert "update: error no release information (HTTP 403 rate limited)" in log


def test_api_answer_keeps_the_api_path_and_never_asks_the_website(tmp_path, monkeypatch):
    monkeypatch.setattr(qu, "_RELEASE_RETRY_WAITS", ())
    release = _build_output(tmp_path / "release", "20260924-0900-abc1234", "2026-09-24T05:00:00Z")
    app = _installed_app(tmp_path / "ArchHub", "20260923-1945-72bcaae", "2026-09-23T15:57:49Z")
    state, calls = tmp_path / "state", []
    result = qu.note_check(state, app, qu.stage_if_newer(state, app, opener=_api_refused_then_website(release, 200, calls=calls)))
    assert result["staged"] is True and result["source"] == "api.github.com"
    assert qu.OFFER_URL not in calls and not any(url.endswith("/release.json") for url in calls)
    assert "update: source api.github.com" in (state / "logs" / "updates.log").read_text(encoding="utf-8")


def test_api_read_sends_a_token_only_when_one_is_present(monkeypatch):
    sent = []
    def opener(request, timeout=0):
        sent.append((request.get_header("Authorization"), request.unredirected_hdrs.get("Authorization")))
        raise OSError("offline")
    monkeypatch.setattr(qu, "_github_token", lambda: "")
    qu.read_latest_release(opener)
    monkeypatch.setattr(qu, "_github_token", lambda: "fixture-credential-not-real")
    qu.read_latest_release(opener)
    assert sent == [(None, None), ("Bearer fixture-credential-not-real", "Bearer fixture-credential-not-real")]


def test_review1_busy_desktop_refuses_every_restart_path(monkeypatch, tmp_path):
    """Only the desktop's own live work holds the update: chat turns, canvas runs, running automations.
    Workshop agents work around the clock; counting them would mean the update never installs."""
    import threading
    from nodelang import nograph_server
    from nodelang.application_update import ApplicationUpdate, UpdateRestartRefused
    from nodelang.nograph_launcher import _update_refusal

    monkeypatch.setattr(nograph_server, "_declarations",
                        lambda: [{"current": True, "status": "working"}] * 5)  # agents busy all day
    server = SimpleNamespace(_canvas_jobs=0, triggers=SimpleNamespace(running=set()), _chat_turns=set())
    server.busy_reason = lambda: nograph_server.NoGraphServer.busy_reason(server)
    assert _update_refusal(server) is None
    for change, words in ((lambda: setattr(server, "_canvas_jobs", 1), "canvas run"),
                          (lambda: server.triggers.running.add("job"), "automation"),
                          (lambda: server._chat_turns.add(7), "chat answer")):
        server._canvas_jobs, server.triggers.running, server._chat_turns = 0, set(), set()
        change()
        assert words in _update_refusal(server)
    update = ApplicationUpdate.__new__(ApplicationUpdate)
    update._closed, update._state, update._worker, update._lock = False, "ready", None, threading.RLock()
    update._prerelease = False
    update.state_dir = update.app_dir = tmp_path
    update._policy = lambda: {"auto_apply_on_quit": True}
    update._request_restart = lambda: pytest.fail("restarted over live work")
    update._restart_refusal = lambda: _update_refusal(server)
    assert update.apply_on_quit() is False  # Quit and idle/tray auto-install wait too
    monkeypatch.setattr(qu, "staged_update", lambda _s, _a: {"staged": True, "status": "staged", "build_id": "B"})
    with pytest.raises(UpdateRestartRefused, match="chat answer"):
        update.reload()


@pytest.mark.parametrize("staged, busy, expected", [
    ({"staged": False, "reason": "No verified update is ready."}, "2 calls in flight", "refused: No verified"),
    ({"staged": True, "status": "confirmed", "build_id": "A"}, "2 calls in flight", "up to date"),
    ({"staged": True, "status": "staged", "build_id": "B"}, "2 calls in flight", "refused: 2 calls"),
    ({"staged": True, "status": "staged", "build_id": "B"}, None, "restarted"),
])
def test_reload_reads_the_package_before_the_busy_guard(monkeypatch, staged, busy, expected, tmp_path):
    """e988 cc0f3cd1: an up-to-date or empty package showed the busy-agents refusal; the live guard runs last."""
    import threading
    from nodelang.application_update import ApplicationUpdate, UpdateRestartRefused
    update = ApplicationUpdate.__new__(ApplicationUpdate)
    update._closed, update._state, update._worker, update._lock = False, "ready", None, threading.RLock()
    update.state_dir = update.app_dir = tmp_path
    update._available, update._detail, update._restart_reason = "B", "Restart to update", "busy before"
    update.status = lambda: {"state": update._state, "detail": update._detail, "available_build": update._available}
    restarts = []
    update._request_restart = lambda: restarts.append(1)
    update._restart_refusal = lambda: busy
    monkeypatch.setattr(qu, "staged_update", lambda _s, _a: staged)
    try:
        result = update.reload()
        outcome = "up to date" if "up to date" in result["detail"] else "restarted"
    except UpdateRestartRefused as error:
        outcome = "refused: " + str(error)
    assert outcome.startswith(expected), outcome
    assert restarts == ([1] if expected == "restarted" else [])
    if expected == "up to date":   # e988 0c3795b6: the next normal status read no longer offers the old build
        assert update.status() == {"state": "idle", "detail": "ArchHub is up to date.", "available_build": ""}
        assert update._restart_reason == ""


def test_review2_helper_and_relaunch_break_away_from_the_job_with_a_fallback(monkeypatch):
    hidden = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    breakaway = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0)
    seen = []

    def refusing_job(argv, **options):
        seen.append(options["creationflags"])
        if breakaway and options["creationflags"] & breakaway:
            raise PermissionError("job forbids breakaway")
        return SimpleNamespace(argv=argv)

    monkeypatch.setattr(subprocess, "Popen", refusing_job)
    assert qu.spawn_detached(["x.exe"]).argv == ["x.exe"]
    assert seen == ([hidden | breakaway, hidden] if breakaway else [hidden])
    started = []
    monkeypatch.setattr(subprocess, "Popen", lambda argv, **options: started.append((argv, options["creationflags"])))
    qu._relaunch(Path("C:/ArchHub"), True)
    assert started[0][0][-2:] == [str(Path("C:/ArchHub") / "ArchHub.vbs"), "--tray"]
    assert started[0][1] == hidden | breakaway


@pytest.mark.parametrize("phase", ["confirmed", "staged", "awaiting_boot", None])
def test_a_busy_update_lock_never_refuses_a_confirmed_boot(tmp_path, phase):
    """2026-12-01 14:22, build 20261130-2217: staged.json said "confirmed", the update lock was held by
    an update check, and startup was refused as "previous installation is unresolved"."""
    state = tmp_path / "state"
    (state / "updates").mkdir(parents=True)
    if phase:
        qu._marker(state / "updates", {"build_id": "20261130-2217-427baf0", "sha256": "0" * 64, "phase": phase})
    waits = []
    with qu._locked(state):   # the maintainer's update check holds the lock
        boot = qu.begin_update_boot(state, tmp_path / "ArchHub", attempts=3, sleep=waits.append)
    assert "update operation busy" in boot["reason"]
    if phase == "awaiting_boot":
        # A pending install still never boots past an unreconciled payload; the lock is waited out first.
        assert boot["status"] == "applying" and len(waits) == 3
    else:
        assert boot["status"] != "applying" and waits == []


def test_review3_failed_setup_is_recorded_and_never_rerun_by_the_next_start(tmp_path):
    release = _build_output(tmp_path / "release", "20260924-0900-abc1234", "2026-09-24T05:00:00Z")
    app = _installed_app(tmp_path / "ArchHub", "20260923-1945-72bcaae", "2026-09-23T15:57:49Z")
    state = tmp_path / "state"
    downloads = []
    opener = _local_github(release, downloads=downloads)
    assert qu.stage_if_newer(state, app, opener=opener)["staged"] is True
    failed = qu.apply_staged(state, app, runner=lambda argv, **o: SimpleNamespace(returncode=1), stop_runtime=None)
    assert failed["applied"] is False and failed["status"] == "failed"
    marker = json.loads((state / "updates" / "staged.json").read_text(encoding="utf-8"))
    assert marker["phase"] == "rolled_back" and "installer failed (exit 1)" in marker["rollback_reason"]
    # launcher.py runs apply_staged at start only for {"staged": True, "status": "staged"}.
    boot = qu.begin_update_boot(state, app)
    assert not (boot.get("staged") and boot.get("status") == "staged")
    assert qu.apply_staged(state, app, runner=lambda *a, **o: pytest.fail("Setup ran again"))["applied"] is False
    # The failed build id is skipped on every later check: no re-download, nothing staged.
    for _check in range(3):
        assert qu.stage_if_newer(state, app, opener=opener)["staged"] is False
    assert len(downloads) == 1
    # A strictly newer release replaces it and is staged normally.
    newer = _build_output(tmp_path / "release2", "20260925-0900-def5678", "2026-09-25T05:00:00Z")
    fresh = qu.stage_if_newer(state, app, opener=_local_github(newer, downloads=downloads))
    assert fresh["staged"] is True and fresh["build_id"] == "20260925-0900-def5678" and len(downloads) == 2


def test_review4_closing_desktop_stops_feed_retries_at_once():
    import threading
    import urllib.error

    calls = []

    def offline(request, timeout=0):
        calls.append(1)
        raise urllib.error.URLError(OSError("offline"))

    closing = threading.Event()
    closing.set()
    assert qu.read_latest_release_retrying(offline, (2, 8), closing.wait) is None
    assert len(calls) == 1


def test_review5_an_update_from_the_tray_reopens_in_the_tray(tmp_path, monkeypatch):
    from nodelang import nograph_launcher

    shown = []
    assert nograph_launcher._open_launch(["--tray"], {}, lambda: shown.append(1), lambda _d: shown.append(2)) is None
    assert shown == []
    started = []
    monkeypatch.setattr(subprocess, "Popen", lambda argv, **options: started.append(argv))
    update = SimpleNamespace(apply_on_quit=lambda: True, close=lambda: None)
    nograph_launcher._arm_staged_update(update, tmp_path, tmp_path / "ArchHub", SimpleNamespace(close=lambda: None),
                                        relaunch=True, tray=True)
    assert started[0][-2:] == ["--relaunch", "--tray"]
    reopened = []
    monkeypatch.setattr(qu, "state_directory", lambda: tmp_path / "state")
    monkeypatch.setattr(qu, "_desktop_running", lambda: False)
    monkeypatch.setattr(qu, "apply_staged", lambda *a, **k: {"applied": True, "build_id": "b"})
    monkeypatch.setattr(qu, "_reopen_after_update", lambda *a, sleep, tray: reopened.append(tray) or True)
    assert qu.hand_off(tmp_path / "ArchHub", relaunch=True, tray=True, sleep=lambda _s: None) == 0
    assert reopened == [True]


@pytest.mark.parametrize("arguments, tray_available, shown", [
    (["--tray"], True, False),             # update relaunch from the tray: never takes his screen
    (["--tray", "--baboom"], True, False),
    (["--tray"], False, True),             # no tray to live in: the window is the only way back
    ([], True, True),                      # a normal start opens the Studio
])
def test_a_tray_start_never_shows_the_window(arguments, tray_available, shown):
    """Both the cold-start loading card and the Studio open go through this one decision."""
    from nodelang.nograph_launcher import _show_unless_tray

    calls = []
    activation = []
    window = SimpleNamespace(show=lambda: calls.append("show"), isMinimized=lambda: False, winId=lambda: 0,
                             raise_=lambda: activation.append("raise"), activateWindow=lambda: activation.append("activate"))
    assert _show_unless_tray(window, arguments, tray_available) is (not shown)
    assert calls == (["show"] if shown else [])
    assert activation == (["raise", "activate"] if shown else [])


_STUB_NETWORK = """import io, urllib.request
from pathlib import Path
# Court stand-in for GitHub: releases/latest answers with the published release, nothing else is reachable.
_RELEASE = Path(__file__).with_name("published-release.json").read_bytes()
class _Body(io.BytesIO):
    def __enter__(self):
        return self
    def __exit__(self, *_exc):
        return False
def _github(request, timeout=0):
    if getattr(request, "full_url", request) != "https://api.github.com/repos/Fargaly/ArchHub/releases/latest":
        raise OSError("court: only the stubbed releases/latest is reachable")
    return _Body(_RELEASE)
urllib.request.urlopen = _github
"""


@pytest.mark.parametrize("layout", ["numbered", "flattened", "no_parser"])
def test_publish_reads_back_latest_through_the_real_parser_in_both_layouts(tmp_path, monkeypatch, layout):
    """After promotion, publish_release.ps1 reads releases/latest back with the installed updater's own parser
    (nodelang.quiet_update). Numbered repository: nodelang is in 01.APP beside 03.TOOLS; flattened release snapshot:
    nodelang beside packaging/. The real publisher, profile guard and parser run from a neutral folder; gh, the
    pre-upload checker and the network are stand-ins, so nothing is uploaded."""
    if not PWSH:
        pytest.skip("PowerShell required")
    monkeypatch.delenv("PSModulePath", raising=False)
    release = _build_output(tmp_path / "release", "20261108-test", "2026-11-08T01:00:00Z")
    published = offer_check.reconcile(release)["github_release"]
    root = tmp_path / "layout"
    tools, app = (root / "03.TOOLS", root / "01.APP") if layout == "numbered" else (root, root)
    windows = tools / "packaging" / "windows"
    windows.mkdir(parents=True)
    shutil.copyfile(ROOT / "../15.RELEASES/windows/publish_release.ps1", windows / "publish_release.ps1")
    (windows / "report.json").write_text(json.dumps(offer_check.check(release)), encoding="utf-8")
    (windows / "check_update_offer.py").write_text(   # the pre-upload check is its own court; here it approves
        "from pathlib import Path\nprint(Path(__file__).with_name('report.json').read_text(encoding='utf-8'))\n",
        encoding="utf-8")
    guard = tools / "tools" / "real_app_check"
    guard.mkdir(parents=True)
    for name in ("profile_guard.py", "real_app_check.py"):
        shutil.copyfile(ROOT / "03.TOOLS/tools/real_app_check" / name, guard / name)
    if layout != "no_parser":
        (app / "nodelang").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / "01.APP/nodelang/quiet_update.py", app / "nodelang" / "quiet_update.py")
        for name in ("hotfix_security.py", "hotfix-trust.json"):   # the publisher checks the trust root first
            shutil.copyfile(ROOT / "01.APP/nodelang" / name, app / "nodelang" / name)
        (app / "nodelang" / "__init__.py").write_text(_STUB_NETWORK, encoding="utf-8")
        (app / "nodelang" / "published-release.json").write_text(json.dumps(published), encoding="utf-8")
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "gh.cmd").write_text('@echo off\r\necho %*>>"%GH_CALLS%"\r\nexit /b 0\r\n')
    calls = tmp_path / "gh-calls.txt"
    monkeypatch.setenv("PATH", str(tmp_path / "bin") + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("GH_CALLS", str(calls))
    neutral = tmp_path / "neutral"
    neutral.mkdir()
    result = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", str(windows / "publish_release.ps1"),
                             "-ReleaseDirectory", str(release), "-PythonPath", sys.executable,
                             "-ExpectedSourceRevision", REVISION],
                            cwd=neutral, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
    recorded = calls.read_text().splitlines() if calls.exists() else []
    if layout == "no_parser":
        assert result.returncode == 1 and "nothing was published" in result.stdout + result.stderr
        assert recorded == []                                  # refused before any GitHub call
        return
    assert result.returncode == 0, result.stdout + result.stderr
    # The read-back asks gh for its token: the anonymous API quota is shared per IP.
    assert [line.split()[:2] for line in recorded] == [["auth", "status"], ["release", "create"], ["release", "edit"], ["auth", "token"]]
    assert '"build_id": "20261108-test"' in result.stdout     # read back by quiet_update.read_latest_release
    assert "PUBLISHED build-20261108-test as latest" in result.stdout


def _held_fixture(tmp_path):
    release = _build_output(tmp_path / "release", "20261120-0100-aaaaaaa", "2026-11-19T21:00:00Z")
    app = _installed_app(tmp_path / "ArchHub", "20261119-0904-665c785", "2026-11-19T05:04:00Z")
    state = tmp_path / "state"
    assert qu.stage_if_newer(state, app, opener=_local_github(release))["staged"] is True
    return app, state


def _ticking_desktop(state, app, preflight, restarts):
    """The desktop's update pulse, as nograph_launcher.consider_update runs it once a minute."""
    import threading
    from nodelang.application_update import ApplicationUpdate
    from nodelang.nograph_launcher import _auto_install_held, _update_refusal

    server = SimpleNamespace(busy_reason=lambda: None)
    update = ApplicationUpdate.__new__(ApplicationUpdate)
    update.state_dir, update.app_dir, update._hotfix_available = state, app, False
    update._closed, update._state, update._worker, update._lock = False, "ready", None, threading.RLock()
    update._prerelease, update._available, update._restart_reason = False, "20261120-0100-aaaaaaa", ""
    update._updated = None
    update._policy = lambda: {"auto_apply_on_quit": True, "idle_minutes": 15}
    update._request_restart = lambda: restarts.append("closed the Studio")
    update._restart_refusal = lambda: _update_refusal(server, state, app, preflight=preflight, desktop_pids=set())

    def tick():
        if not _auto_install_held(state):
            update.install_if_safe(closing=True, canvas_running=False)
    return tick


def test_the_minute_by_minute_close_reopen_loop_cannot_happen(tmp_path):
    """Field defect (installed 0904, launcher.log 19:57-20:11): the install was refused before Setup, the
    marker stayed "staged", the Studio read "ready" again and closed itself every minute.
    Now the refusal is seen before the close and recorded: zero closes over ten ticks."""
    app, state = _held_fixture(tmp_path)
    restarts, scans = [], []

    def refusing_preflight(_app, *, desktop_pids):
        scans.append(1)
        return _LIVE_REFUSAL

    tick = _ticking_desktop(state, app, refusing_preflight, restarts)
    for _minute in range(10):
        tick()
    assert restarts == []                               # the Studio was never closed
    assert len(scans) == 1                              # refused once, then left alone without rescanning
    assert qu.auto_install_held(state) == _LIVE_REFUSAL
    assert qu.staged_update(state, app)["status"] == "staged"   # the verified package is kept for Retry


@pytest.mark.parametrize("report", [None, '{"pending": 1, "admission": "open", "attempt": null}',
                                    '{"admission": "open", "attempt": null}'])
def test_busy_agent_connections_never_keep_the_studio_open_for_an_update(tmp_path, report):
    """Founder 2026-11-25: Update closes everything. Agent calls in flight, or a connector that cannot report,
    are no reason to refuse; Setup's install marker closes those connectors."""
    app, _state = _held_fixture(tmp_path)
    folder = qu._runtime_connectors(app)
    folder.mkdir(parents=True)
    pid = 2000000311
    supervisor = SimpleNamespace(info={"pid": pid, "cmdline": ["python.exe", str(folder.parent / "mcp_supervisor.py"), str(app)]})
    if report is not None:
        (folder / ("%d.json" % pid)).write_text(report, encoding="utf-8")
    assert qu.preflight_refusal(app, desktop_pids=set(), process_iter=lambda _a: [supervisor],
                                can_terminate=lambda _pid: True, chain_of=lambda _p: []) == ""


def test_an_unsupervised_agent_transport_no_longer_keeps_the_studio_open(tmp_path):
    app, state = _held_fixture(tmp_path)
    folder = qu._runtime_connectors(app)
    folder.mkdir(parents=True)
    transport = _fake_process(2000000311, str(app / ".venv" / "Scripts" / "python.exe"))
    processes = [transport]
    restarts = []

    def preflight(directory, *, desktop_pids):
        return qu.preflight_refusal(directory, desktop_pids=desktop_pids, process_iter=lambda _a: processes,
                                    can_terminate=lambda _pid: pytest.fail("queried termination rights"),
                                    chain_of=lambda _p: _transport_chain(app, "codex", supervised=False))

    assert preflight(app, desktop_pids=set()) == ""
    tick = _ticking_desktop(state, app, preflight, restarts)
    tick()
    assert restarts == ["closed the Studio"]       # the update goes ahead with the agent still connected
    assert qu.auto_install_held(state) == ""
    transport.terminate.assert_not_called()


_BASH = r"C:\Program Files\Git\usr\bin\bash.exe"


def _agent_run_chain(app, script):
    """Live shape 2026-12-03: the install's python running a script, started by bash, started by claude.exe."""
    python = str(app / ".venv" / "Scripts" / "python.exe")
    return [(python, '"%s" %s --vendor claude' % (python, script)), (_BASH, "bash -c ..."), (_HOSTS["claude"], "claude")]


def test_a_pre_tool_hook_run_never_defers_the_update(tmp_path, monkeypatch):
    """Build 20261203-1323 stayed staged from 14:29: every agent tool call runs hook_decision.py on the
    install's python, so with several agents one was always alive and read as an unsupervised connector."""
    import psutil

    app, _state = _held_fixture(tmp_path)
    hook = _fake_process(2000000401, str(app / ".venv" / "Scripts" / "python.exe"))
    hook.create_time.return_value = time.time()
    chain = _agent_run_chain(app, (app / "nodelang" / "hook_decision.py").as_posix())
    assert qu.preflight_refusal(app, desktop_pids=set(), process_iter=lambda _a: [hook],
                                can_terminate=lambda _pid: pytest.fail("queried termination rights"),
                                chain_of=lambda _p: chain) == ""
    waits = []
    monkeypatch.setattr(psutil, "wait_procs", lambda procs, timeout=None: waits.append(timeout) or (list(procs), []))
    assert qu.stop_runtime_processes(app, process_iter=lambda _a: [hook], session_zero=lambda _pid: False,
                                     chain_of=lambda _p: chain) == []
    assert waits and 0 < waits[0] <= qu.AGENT_RUN_WAIT_SECONDS   # it was let finish, not cut
    hook.terminate.assert_not_called()


@pytest.mark.parametrize("age", [0.0, 3600.0])
def test_an_agents_own_script_on_the_install_python_defers_at_most_the_bounded_wait(tmp_path, monkeypatch, age):
    """An agent's watcher (wa_watch.py) on the install's python held the update the same way. It gets at most
    AGENT_RUN_WAIT_SECONDS from its own start, then is stopped; Setup goes ahead."""
    import psutil

    app = tmp_path / "ArchHub"
    script = _fake_process(2000000402, str(app / ".venv" / "Scripts" / "python.exe"))
    script.create_time.return_value = time.time() - age
    chain = _agent_run_chain(app, "C:/Users/x/scratch/wa_watch.py")
    assert qu.preflight_refusal(app, desktop_pids=set(), process_iter=lambda _a: [script],
                                can_terminate=lambda _pid: True, chain_of=lambda _p: chain) == ""
    waits = []

    def still_running(procs, timeout=None):
        waits.append(timeout)
        return ([], list(procs)) if len(waits) == 1 else (list(procs), [])
    monkeypatch.setattr(psutil, "wait_procs", still_running)
    assert qu.stop_runtime_processes(app, process_iter=lambda _a: [script], session_zero=lambda _pid: False,
                                     chain_of=lambda _p: chain) == [2000000402]
    assert 0 <= waits[0] <= qu.AGENT_RUN_WAIT_SECONDS
    assert (waits[0] == 0) == (age > qu.AGENT_RUN_WAIT_SECONDS)   # a long-running watcher is not waited on again
    script.terminate.assert_called_once()


def test_a_supervised_connector_still_pauses_and_reconnects_around_setup(tmp_path, monkeypatch):
    import psutil

    app, state = _held_fixture(tmp_path)
    connector = _fake_process(2000000403, str(app / ".venv" / "Scripts" / "python.exe"))
    chain = _transport_chain(app, "claude")
    assert qu.preflight_refusal(app, desktop_pids=set(), process_iter=lambda _a: [connector],
                                can_terminate=lambda _pid: pytest.fail("queried termination rights"),
                                chain_of=lambda _p: chain) == ""
    monkeypatch.setattr(psutil, "wait_procs", lambda *a, **k: pytest.fail("waited on the connector"))
    drained, seen = [], []

    def drain(directory, attempt):
        drained.append(attempt)
        qu.drain_connectors(directory, attempt, acknowledgements=lambda *_a: [])

    def setup(argv, **_options):
        seen.append((qu._runtime_connectors(app) / qu.DRAIN_REQUEST).is_file())   # paused while Setup runs
        return SimpleNamespace(returncode=1)

    qu.apply_staged(state, app, runner=setup, drain=drain,
                    stop_runtime=lambda d: qu.stop_runtime_processes(d, process_iter=lambda _a: [connector],
                                                                     session_zero=lambda _pid: False,
                                                                     chain_of=lambda _p: chain))
    assert drained and seen == [True]
    assert not (qu._runtime_connectors(app) / qu.DRAIN_REQUEST).exists()       # reconnected after Setup
    connector.terminate.assert_not_called()
    connector.kill.assert_not_called()


def test_a_deferred_install_is_retried_within_a_minute_and_logged(tmp_path, monkeypatch):
    sleeps, lines = [], []
    monkeypatch.setattr(qu, "_claim_maintainer", lambda _app: True)
    monkeypatch.setattr(qu, "state_directory", lambda: tmp_path)
    monkeypatch.setattr(qu, "_desktop_running", lambda: False)
    monkeypatch.setattr(qu, "check_for_update", lambda *a, **k: {"staged": True, "status": "staged"})
    monkeypatch.setattr(qu, "apply_staged", lambda *a, **k: {"applied": False, "status": "failed",
                                                             "reason": qu._CONNECTOR_DEFERRED + "a drain request from another install attempt"})
    monkeypatch.setattr(qu, "append_update_log", lambda _state, line: lines.append(line))

    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 2:
            raise SystemExit
    with pytest.raises(SystemExit):
        qu.maintain(tmp_path / "ArchHub", sleep=sleep)
    assert sleeps == [qu.DEFERRED_RETRY_SECONDS] * 2 and qu.DEFERRED_RETRY_SECONDS <= 120
    assert lines[0].startswith("update: deferred: ") and lines[0].endswith("retry in %ds" % qu.DEFERRED_RETRY_SECONDS)


def test_a_refusal_inside_the_installer_step_also_holds_the_build(tmp_path):
    app, state = _held_fixture(tmp_path)

    def refused(_directory):
        raise OSError(_LIVE_REFUSAL)

    result = qu.apply_staged(state, app, runner=lambda *a, **k: pytest.fail("Setup ran"), stop_runtime=refused)
    assert result["applied"] is False and qu.auto_install_held(state) == _LIVE_REFUSAL
    # The in-folder launcher that is still exiting clears by itself: never a hold.
    app2, state2 = _held_fixture(tmp_path / "second")

    def still_exiting(_directory):
        raise ValueError(qu._LAUNCHER_HOLDS_INSTALL)

    qu.apply_staged(state2, app2, runner=lambda *a, **k: pytest.fail("Setup ran"), stop_runtime=still_exiting)
    assert qu.auto_install_held(state2) == ""


def test_only_a_newer_build_or_the_users_retry_re_arms_a_held_build(tmp_path):
    app, state = _held_fixture(tmp_path)
    assert qu.hold_auto_install(state, _LIVE_REFUSAL) is True
    # Retry (the user's own Update / Restart to update) is not blocked by the hold and clears it once it gets past.
    calls = []
    retried = qu.apply_staged(state, app, runner=lambda argv, **k: calls.append(argv) or SimpleNamespace(returncode=1),
                              stop_runtime=lambda _d: None)
    assert calls and "auto_held" not in json.loads((state / "updates" / "staged.json").read_text(encoding="utf-8"))
    assert retried["applied"] is False  # this fixture's Setup fails: recorded as failed, still not auto-retried
    # A newer build replaces the held one and is offered normally.
    app3, state3 = _held_fixture(tmp_path / "third")
    qu.hold_auto_install(state3, "deferred")
    newer = _build_output(tmp_path / "third" / "release2", "20261121-0100-bbbbbbb", "2026-11-20T21:00:00Z")
    assert qu.stage_if_newer(state3, app3, opener=_local_github(newer))["staged"] is True
    assert qu.auto_install_held(state3) == ""


def test_preflight_predicts_a_refusal_without_touching_any_process(tmp_path, monkeypatch):
    app = (tmp_path / "ArchHub").resolve()
    app.mkdir()
    monkeypatch.chdir(app)  # ArchHub.vbs sets this; a bare name must still never resolve into the install
    processes = [SimpleNamespace(info={"pid": 420, "exe": "Registry"}),
                 SimpleNamespace(info={"pid": 7001, "exe": str(app / "tools" / "held.exe")}),
                 SimpleNamespace(info={"pid": 9001, "exe": str(app / ".venv" / "Scripts" / "pythonw.exe")})]
    asked = []

    def can_terminate(pid):
        asked.append(pid)
        return pid != 7001

    assert qu.preflight_refusal(app, desktop_pids={9001}, process_iter=lambda _a: processes,
                                can_terminate=can_terminate) == "runtime process 7001 refused termination"
    assert asked == [7001]  # "Registry" (PID 420) is not ArchHub's; the desktop's own process is never asked
    assert qu.preflight_refusal(app, desktop_pids={9001}, process_iter=lambda _a: [processes[0], processes[2]],
                                can_terminate=lambda _pid: pytest.fail("asked")) == ""


def test_an_unresolved_save_conflict_holds_the_automatic_restart_until_keep_or_discard(tmp_path):
    """Codex fixture, installed 0904: two edits on one socket, the remote one saved, the local wire held
    behind Keep/Discard; canvas_job_running read False and the idle restart dropped the local wire."""
    import threading
    from nodelang.application_update import ApplicationUpdate, UpdateRestartRefused, canvas_job_running
    from nodelang.nograph_launcher import _update_refusal
    from nodelang.nograph_server import NoGraphServer, r_session_files

    app, state = _held_fixture(tmp_path)
    server = SimpleNamespace(_canvas_jobs=0, triggers=SimpleNamespace(running=set()), _chat_turns=set())
    server.busy_reason = lambda: NoGraphServer.busy_reason(server)
    restarts = []
    update = ApplicationUpdate.__new__(ApplicationUpdate)
    update.state_dir, update.app_dir, update._hotfix_available = state, app, False
    update._closed, update._state, update._worker, update._lock = False, "ready", None, threading.RLock()
    update._prerelease, update._available, update._restart_reason = False, "20261120-0100-aaaaaaa", ""
    update._updated, update._detail, update.confirmed_build = None, "", None
    update._policy = lambda: {"auto_apply_on_quit": True, "idle_minutes": 15}
    update._request_restart = lambda: restarts.append("closed the Studio")
    update._restart_refusal = lambda: _update_refusal(server, state, app, preflight=lambda _a, desktop_pids: "",
                                                      desktop_pids=set())

    def report(view, seq, unsaved, path="C:/work/flow.archhub"):
        return r_session_files(server, SimpleNamespace(body={"action": "edit_state", "view": view, "file": path,
                                                              "seq": seq, "unsaved": unsaved}))

    report("view-1", 1, True)                # local wire unsaved, Keep/Discard alert open
    assert canvas_job_running(server) is True
    assert update.install_if_safe(closing=False, canvas_running=canvas_job_running(server), user_idle=True) is False
    assert update.install_if_safe(closing=True, canvas_running=False, user_idle=True) is False  # refusal also holds it
    assert restarts == []
    with pytest.raises(UpdateRestartRefused, match="unsaved changes"):
        update.reload()                      # a manual Restart says why instead of dropping the edit
    # Codex v2 (a): a second, clean view must not clear the first view's draft.
    report("view-2", 1, False)
    assert canvas_job_running(server) is True and restarts == []
    # A late, older report from the first view cannot undo its newer dirty one.
    assert report("view-1", 1, False)["accepted"] is False
    assert canvas_job_running(server) is True
    report("view-1", 2, False)               # Keep (copy saved) or Discard chosen in view 1 releases view 1 only
    assert canvas_job_running(server) is False
    assert update.install_if_safe(closing=False, canvas_running=False, user_idle=True) is True
    assert restarts == ["closed the Studio"]


def test_keep_or_discard_in_one_view_releases_only_its_own_draft():
    from nodelang.nograph_server import NoGraphServer, record_edit_state

    server = SimpleNamespace(_canvas_jobs=0, triggers=SimpleNamespace(running=set()), _chat_turns=set())
    record_edit_state(server, {"view": "a", "file": "x.archhub", "seq": 1, "unsaved": True})
    record_edit_state(server, {"view": "b", "file": "y.archhub", "seq": 1, "unsaved": True})
    record_edit_state(server, {"view": "a", "file": "x.archhub", "seq": 2, "unsaved": False})  # Keep in view a
    assert "unsaved changes" in NoGraphServer.busy_reason(server)                          # view b still dirty
    record_edit_state(server, {"view": "b", "file": "y.archhub", "seq": 2, "unsaved": False})
    assert NoGraphServer.busy_reason(server) is None
    for bad in ({"view": "", "file": "", "seq": 1}, {"view": "a", "file": "x", "seq": "1"},
                {"view": "a", "file": "x", "seq": True}):
        with pytest.raises(Exception, match="view, file and sequence"):
            record_edit_state(server, bad)


def test_keep_my_changes_as_a_copy_then_a_reload_lets_the_update_go_on(tmp_path):
    """Codex compiled-browser case: Keep as a copy, view reload, both files intact, yet the old page's
    seq-3 dirty entry for private.archhub held the update forever."""
    from nodelang.nograph_server import NoGraphServer, record_edit_state

    server = SimpleNamespace(_canvas_jobs=0, triggers=SimpleNamespace(running=set()), _chat_turns=set())
    busy = lambda: NoGraphServer.busy_reason(server)
    report = lambda body: record_edit_state(server, body)
    for seq in (1, 2, 3):  # the old page: edit, failed save, unresolved Keep/Discard
        report({"view": "old-page", "file": "private.archhub", "seq": seq, "unsaved": True})
    assert "unsaved changes" in busy()
    # Keep my changes as a copy: the resolution clears this page's own entry, server-side, before any reload.
    assert report({"view": "old-page", "file": "private.archhub", "seq": 4, "unsaved": False, "resolved": "keep"})["accepted"]
    assert busy() is None
    # The reload: the same tab's new page retires the old one; a late old-page report cannot re-add it.
    report({"view": "new-page", "file": "private.archhub", "seq": 1, "unsaved": False, "retire": "old-page"})
    assert report({"view": "old-page", "file": "private.archhub", "seq": 5, "unsaved": True})["accepted"] is False
    assert busy() is None
    # Genuine unresolved edits still hold: a fresh edit on the new page holds again.
    report({"view": "new-page", "file": "private.archhub", "seq": 2, "unsaved": True})
    assert "unsaved changes" in busy()


def test_a_reload_before_the_resolution_arrived_also_releases_the_old_page_but_other_tabs_never(tmp_path):
    from nodelang.nograph_server import NoGraphServer, record_edit_state

    server = SimpleNamespace(_canvas_jobs=0, triggers=SimpleNamespace(running=set()), _chat_turns=set())
    record_edit_state(server, {"view": "tab-a", "file": "x.archhub", "seq": 3, "unsaved": True})
    record_edit_state(server, {"view": "tab-b", "file": "y.archhub", "seq": 1, "unsaved": True})
    # Tab A reloads (its draft was saved or recovered by the new page, which reports for itself).
    record_edit_state(server, {"view": "tab-a2", "file": "x.archhub", "seq": 1, "unsaved": False, "retire": "tab-a"})
    # Tab B is another tab: a clean report elsewhere never clears it, and a closed tab B keeps holding.
    record_edit_state(server, {"view": "tab-c", "file": "y.archhub", "seq": 1, "unsaved": False})
    assert server._unsaved_views == {("tab-b", "y.archhub")}
    assert "unsaved changes" in NoGraphServer.busy_reason(server)


@pytest.mark.parametrize("release", ["keep", "discard"])
def test_a_closed_tabs_draft_holds_until_that_exact_draft_is_kept_or_discarded(release):
    """Decision (builder lead + Codex): a clean save or reopen of the same file in another view never settles
    a closed tab's draft (those can be different wires). Only recovering that exact draft and keeping it,
    or explicitly discarding it, releases the hold."""
    from nodelang.nograph_server import NoGraphServer, record_edit_state

    server = SimpleNamespace(_canvas_jobs=0, triggers=SimpleNamespace(running=set()), _chat_turns=set())
    busy = lambda: NoGraphServer.busy_reason(server)
    record_edit_state(server, {"view": "closed-tab", "file": "private.archhub", "seq": 3, "unsaved": True})
    # The tab closes. Another view opens the same file clean, edits and saves it cleanly: still held.
    record_edit_state(server, {"view": "other", "file": "private.archhub", "seq": 1, "unsaved": False, "opened": True})
    record_edit_state(server, {"view": "other", "file": "private.archhub", "seq": 2, "unsaved": True})
    record_edit_state(server, {"view": "other", "file": "private.archhub", "seq": 3, "unsaved": False})
    assert "unsaved changes" in busy()
    # A resolution that names another page's draft, or a plain clean report, does not release it either.
    record_edit_state(server, {"view": "other", "file": "private.archhub", "seq": 4, "unsaved": False,
                               "resolves": "some-other-page", "resolved": release})
    record_edit_state(server, {"view": "other", "file": "private.archhub", "seq": 5, "unsaved": False,
                               "resolves": "closed-tab"})                       # no keep/discard: not a resolution
    assert "unsaved changes" in busy()
    # Recovering that exact draft and keeping it as a copy (or discarding it) releases it.
    record_edit_state(server, {"view": "other", "file": "private.archhub", "seq": 6, "unsaved": False,
                               "resolves": "closed-tab", "resolved": release})
    assert busy() is None


def test_closed_tab_then_recover_then_keep_releases_the_hold_through_the_real_route(tmp_path):
    """Studio gap closed: the recovery banner's Keep sends exactly this body (api.resolveOrphanDraft) through
    the real session-files route, naming the closed window's view; a desktop restart is no longer needed."""
    from nodelang.nograph_server import NoGraphServer, r_session_files

    server = SimpleNamespace(_canvas_jobs=0, triggers=SimpleNamespace(running=set()), _chat_turns=set())
    route = lambda body: r_session_files(server, SimpleNamespace(body={"action": "edit_state", **body}))
    route({"view": "closed-window", "file": "C:/work/private.archhub", "seq": 3, "unsaved": True})
    # The window closes; a new window opens with its own clean canvas and shows the recovery banner.
    route({"view": "new-window", "file": "C:/work/other.archhub", "seq": 1, "unsaved": False, "opened": True})
    assert "unsaved changes" in NoGraphServer.busy_reason(server)
    # Keep those changes as a copy (the copy is saved first, then this report).
    route({"view": "new-window", "file": "C:/work/private.archhub", "seq": 2, "unsaved": False,
           "resolves": "closed-window", "resolved": "keep"})
    assert NoGraphServer.busy_reason(server) is None
    # The new window's own later edit of that file still holds as usual.
    route({"view": "new-window", "file": "C:/work/private.archhub", "seq": 3, "unsaved": True})
    assert "unsaved changes" in NoGraphServer.busy_reason(server)


@pytest.mark.parametrize("live, proceeds", [
    ({"unsaved": False, "file": "x"}, True),   # the live page answered: nothing unsaved
    ({"unsaved": True, "file": "x"}, False),   # it has a draft the reports have not shown yet (first edit)
    (None, False),                              # no answer, an old page or a broken one: never closes
    ({}, False), ("clean", False),
])
def test_the_desktop_closes_only_after_the_live_page_answers_clean(live, proceeds):
    from nodelang.nograph_launcher import _live_page_clean

    assert _live_page_clean(live) is proceeds


def _settings_server(state):
    from nodelang.nograph_server import JsonFile
    return SimpleNamespace(state_dir=state, files={
        "settings": JsonFile(state / "settings" / "settings.json", {"settingsScope": "User"}),
        "companion": JsonFile(state / "settings" / "companion.json", {})})


def _edit_setting(server, key, value):
    """What the Settings row and an explicit Workshop-node parameter edit both send (api.setApplicationSetting)."""
    from nodelang.nograph_server import r_settings_action
    return r_settings_action(server, SimpleNamespace(body={"function": "setApplicationSetting", "args": [key, value]}))


def test_turning_auto_update_off_and_on_reaches_the_node_the_row_and_the_policy(monkeypatch, tmp_path):
    """One value in one owner file: an explicit edit writes it; the node, the row and the policy all read it."""
    import threading
    from nodelang.application_update import ApplicationUpdate, default_update_policy, saved_application_settings
    from nodelang.pipeline_engines import tool_settings

    state = tmp_path / "state"
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(state))
    server = _settings_server(state)
    assert default_update_policy()["auto_apply_on_quit"] is True
    _edit_setting(server, "update_auto_apply_on_quit", False)                          # OFF
    assert saved_application_settings() == {"update_auto_apply_on_quit": False}
    assert default_update_policy()["auto_apply_on_quit"] is False
    assert tool_settings({"tool": "workshop"}, {})[0]["out"]["update_auto_apply_on_quit"] is False
    update = ApplicationUpdate.__new__(ApplicationUpdate)
    update.state_dir, update._state, update._prerelease, update._lock = state, "ready", False, threading.RLock()
    update._policy, update._restart_refusal = (lambda: default_update_policy(state)), None
    update._request_restart = lambda: pytest.fail("restarted with auto-update off")
    assert update.install_if_safe(closing=True, canvas_running=False, user_idle=True) is False
    assert update.apply_on_quit() is False
    _edit_setting(server, "update_auto_apply_on_quit", True)                           # ON again
    assert default_update_policy()["auto_apply_on_quit"] is True and update.apply_on_quit() is True
    assert tool_settings({"tool": "workshop"}, {})[0]["out"]["update_auto_apply_on_quit"] is True
    with pytest.raises(Exception, match="within its Settings bounds"):
        _edit_setting(server, "update_idle_minutes", 0)                                # refused: nothing stored
    assert "update_idle_minutes" not in saved_application_settings()


def test_the_canvas_reads_the_effective_update_settings_it_displays(monkeypatch, tmp_path):
    """The Workshop card/Properties render from this (api.refreshLiveUpdatePolicy), never the file's stored copy."""
    from nodelang.nograph_server import r_settings_action

    state = tmp_path / "state"
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(state))
    server = _settings_server(state)
    read = lambda: r_settings_action(server, SimpleNamespace(body={"function": "readUpdatePolicySettings"}))["result"]
    assert read()["update_auto_apply_on_quit"] is True and read()["update_idle_minutes"] == 15   # defaults
    _edit_setting(server, "update_auto_apply_on_quit", False)
    assert read()["update_auto_apply_on_quit"] is False                                      # what the card shows


def test_an_older_saved_workflow_reopened_and_run_emits_the_live_setting(monkeypatch, tmp_path):
    """Codex: a workflow saved while the default was On, Settings then set Off, reopen + Run emitted On."""
    from nodelang.application_update import default_update_policy, saved_application_settings
    from nodelang.pipeline_engines import tool_settings

    state = tmp_path / "state"
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(state))
    saved_in_file = {"tool": "workshop", "update_auto_apply_on_quit": True, "update_idle_minutes": 15}
    _edit_setting(_settings_server(state), "update_auto_apply_on_quit", False)
    out = tool_settings(saved_in_file, {})[0]["out"]                                     # Run on the reopened file
    assert out["update_auto_apply_on_quit"] is False                                   # the node emits Off
    assert saved_application_settings() == {"update_auto_apply_on_quit": False}        # running never wrote On
    assert default_update_policy()["auto_apply_on_quit"] is False


def test_the_update_policy_reads_the_saved_settings_value(tmp_path):
    from nodelang.application_update import default_update_policy
    from nodelang.nograph_server import JsonFile, r_settings_action

    state = tmp_path / "state"
    assert default_update_policy(state)["auto_apply_on_quit"] is True     # nothing saved: catalogue default
    server = SimpleNamespace(state_dir=state, files={
        "settings": JsonFile(state / "settings" / "settings.json", {"settingsScope": "User"}),
        "companion": JsonFile(state / "settings" / "companion.json", {})})
    saved = r_settings_action(server, SimpleNamespace(body={"function": "setApplicationSetting",
                                                             "args": ["update_auto_apply_on_quit", False]}))
    assert saved["result"]["update_auto_apply_on_quit"] is False
    assert default_update_policy(state)["auto_apply_on_quit"] is False
    with pytest.raises(Exception, match="within its Settings bounds"):
        r_settings_action(server, SimpleNamespace(body={"function": "setApplicationSetting",
                                                         "args": ["update_idle_minutes", 99999]}))
    assert default_update_policy(state)["idle_minutes"] == 15                 # the refused value was never stored


def test_a_package_swapped_at_the_handoff_is_never_installed(tmp_path):
    """Codex: the caller selected build X; the staged file was replaced by another valid build before the drain."""
    release = _build_output(tmp_path / "release", "20261120-1200-abc4321", "2026-11-20T08:00:00Z")
    app = _installed_app(tmp_path / "ArchHub", "20261119-0904-665c785", "2026-11-19T05:04:00Z")
    state = tmp_path / "state"
    assert qu.stage_if_newer(state, app, opener=_local_github(release))["staged"]
    marker = json.loads((state / "updates" / "staged.json").read_text(encoding="utf-8"))
    selected = ("20261118-0000-0000000", marker["sha256"])          # what the caller selected earlier
    before = (state / "updates" / "staged.json").read_bytes()
    result = qu.apply_staged(state, app, expect=selected, runner=lambda *a, **k: pytest.fail("Setup ran"),
                             stop_runtime=lambda _d: pytest.fail("stopped a process"),
                             drain=lambda *_a: pytest.fail("drained connectors"))
    assert result["applied"] is False and result["reason"].startswith("staged build changed since it was selected")
    assert (state / "updates" / "staged.json").read_bytes() == before   # the replacement is left exactly as it is
    wrong_sha = (marker["build_id"], "0" * 64)
    assert qu.apply_staged(state, app, expect=wrong_sha, runner=lambda *a, **k: pytest.fail("Setup ran"),
                           stop_runtime=lambda _d: pytest.fail("stopped"), drain=lambda *_a: pytest.fail("drained"))["applied"] is False
    calls = []
    matching = (marker["build_id"], marker["sha256"].upper())          # the selected one: case does not matter
    qu.apply_staged(state, app, expect=matching, runner=lambda argv, **k: calls.append(argv) or SimpleNamespace(returncode=1),
                    stop_runtime=lambda _d: None, drain=lambda *_a: None)
    assert len(calls) == 1


@pytest.mark.skipif(not PWSH, reason="Windows publisher requires PowerShell")
def test_preview_creation_and_same_release_promotion(tmp_path, monkeypatch):
    monkeypatch.delenv("PSModulePath", raising=False)
    release = _build_output(tmp_path / "release", "next", "2026-11-22T20:31:10Z")
    manifest = json.loads((release / "release.json").read_bytes())
    manifest["requirements_sha256"] = "a" * 64
    (release / "release.json").write_text(json.dumps(manifest), encoding="utf-8")
    with (release / "release-notes.md").open("ab") as stream:
        stream.write(("REQUIREMENTS_SHA256: " + "a" * 64 + "\n").encode())
    candidate = offer_check.reconcile(release)["github_release"]
    candidate.update(id=42, draft=True, prerelease=True, target_commitish=REVISION)
    url = candidate["assets"][0]["browser_download_url"].rsplit("/", 1)[0]
    names = set(offer_check.FILES) - {"release-notes.md", offer_check.INSTALLED_MANIFEST}
    candidate["assets"] = [
        dict(id=n, name=name, size=(release / name).stat().st_size,
             digest="sha256:" + _sha((release / name).read_bytes()), browser_download_url=url + "/" + name)
        for n, name in enumerate(sorted(names), 1)]
    stable = dict(candidate, id=10, tag_name="old", prerelease=False, draft=False,
                  body=candidate["body"].replace("2026-11-22", "2026-11-21"),
                  assets=[dict(a, browser_download_url=a["browser_download_url"].replace("build-next", "old"))
                          for a in candidate["assets"]])
    def save(name, record):
        (tmp_path / name).write_text(json.dumps(record), encoding="utf-8")
    save("stable.json", stable)
    save("former.json", stable)
    save("template.json", candidate)
    # Only the HTTP transport changes: run both the release checker and the updater parser.
    (tmp_path / "transport.py").write_text(dedent("""
        import io, json, runpy, sys, urllib.request, urllib.error
        from pathlib import Path
        root = Path(__file__).parent
        def read(name):
            return json.loads((root / name).read_text(encoding="utf-8-sig"))
        class Response(io.BytesIO):
            status = 200
        def open_fixture(request, timeout=0):
            key = request.full_url.split('/repos/Fargaly/ArchHub/')[-1]
            if key == "releases/latest": data = read("stable.json")
            elif key == "releases/10": data = read("former.json")
            elif key == "releases/42": data = read("preview.json")
            elif key == "releases?per_page=20": data = [read("preview.json"), read("stable.json")]
            elif key == "git/ref/tags/build-next" and not (root / "ref").exists():
                raise urllib.error.HTTPError(request.full_url, 404, "absent", {}, None)
            elif key in ("commits/tags/build-next", "git/ref/tags/build-next"):
                data = {"sha": (root / "ref").read_text().strip()}
            elif key.startswith("commits/") and key[8:] == read("template.json")["target_commitish"]:
                data = {"sha": key[8:]}
            else: raise AssertionError(key)
            if (root / "fault").exists() and "ready" in sys.argv:
                fault = (root / "fault").read_text()
                if key == "releases/latest" and fault == "stable": data["body"] += " "
                if key == "releases/42" and fault == "preview": data["assets"][0]["id"] += 100
                if key == "releases?per_page=20" and fault == "feed": data = [read("stable.json")]
            return Response(json.dumps(data).encode())
        urllib.request.urlopen = open_fixture
        sys.argv = sys.argv[1:]
        runpy.run_path(sys.argv[0], run_name="__main__")
    """), encoding="utf-8")
    harness = tmp_path / "cmd.ps1"
    harness.write_text(r"""param($root,$publisher,$py,$mode,[switch]$Plan)
$ErrorActionPreference='Stop'
function Checker {
    $args2 = @($args[0..2]) + @("$root/transport.py") + @($args[3..($args.Count-1)])
    & $py @args2
}
function gh {
    $global:LASTEXITCODE=0
    $command = $args -join ' '
    if ($command -like 'release create *') {
        if ($command -notlike '*--draft *' -or $command -notlike '*--prerelease*') { throw $command }
        $index = [array]::IndexOf($args,'--notes-file')
        $r = Get-Content "$root/template.json" -Raw | ConvertFrom-Json
        $r.body = [IO.File]::ReadAllText($args[$index+1])
    } elseif ($command -like 'release view *') { 42; return }
    elseif ($command -eq 'api repos/Fargaly/ArchHub/releases/42') { Get-Content "$root/preview.json" -Raw; return }
    elseif ($command -like 'api repos/Fargaly/ArchHub/git/refs --method POST *') {
        if (Test-Path "$root/ref") { throw 'ref collision' }
        [IO.File]::WriteAllText("$root/ref", ($args | Where-Object { $_ -like 'sha=*' }).Substring(4)); return
    } elseif ($command -like 'api repos/Fargaly/ArchHub/releases/42 --method PATCH *') {
        $r = Get-Content "$root/preview.json" -Raw | ConvertFrom-Json
        if ($args -contains 'make_latest=true' -and $args -contains 'prerelease=false') {
            $r.prerelease=$false
            [IO.File]::WriteAllText("$root/stable.json", ($r | ConvertTo-Json -Depth 8))
        } elseif ($args -contains 'make_latest=false' -and $args -contains 'draft=false' -and $args -contains 'prerelease=true') {
            $r.draft=$false
        } else { throw $command }
    } else { throw $command }
    [IO.File]::WriteAllText("$root/preview.json", ($r | ConvertTo-Json -Depth 8))
    Add-Content "$root/mutations" $command
}
$options = @{StableReleaseId=10;ExpectedSourceRevision=(Get-Content "$root/template.json" -Raw | ConvertFrom-Json).target_commitish}
if ($mode -eq 'create') { $options.CreatePreview=$true } else { $options.PromotePreview=$true; $options.PreviewReleaseId=42 }
& $publisher -ReleaseDirectory "$root/release" -PythonPath Checker @options -DryRun:$Plan
""", encoding="utf-8")
    def run(mode, dry=False, refused=False):
        r = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", str(harness), str(tmp_path),
                            str(ROOT / "../15.RELEASES/windows/publish_release.ps1"),
                            sys.executable, mode] + (["-Plan"] if dry else []),
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
        assert (r.returncode != 0) == refused, r.stderr.decode(errors="replace")
    run("create", dry=True)
    assert not (tmp_path / "mutations").exists()
    run("create")
    preview = json.loads((tmp_path / "preview.json").read_bytes())
    assert preview == dict(candidate, draft=False)
    assert json.loads((tmp_path / "stable.json").read_bytes()) == stable
    run("create", refused=True)
    run("promote", dry=True)
    for fault in ("stable", "preview", "feed"):
        (tmp_path / "fault").write_text(fault)
        run("promote", refused=True)
    (tmp_path / "fault").unlink()
    for corrupted in (dict(preview, id=43), dict(preview, assets=preview["assets"][:-1]),
                      dict(preview, assets=[dict(a, digest="sha256:" + "0" * 64) for a in preview["assets"]])):
        save("preview.json", corrupted)
        run("promote", refused=True)
    save("preview.json", preview)
    (tmp_path / "ref").write_text("f" * 40)
    run("promote", refused=True)
    (tmp_path / "ref").write_text(REVISION)
    save("stable.json", dict(stable, body=stable["body"].replace("2026-11-21", "2026-11-23")))
    run("promote", refused=True)
    save("stable.json", stable)
    assert len((tmp_path / "mutations").read_text().splitlines()) == 2
    run("promote")
    assert json.loads((tmp_path / "stable.json").read_bytes()) == dict(preview, prerelease=False)
    assert len((tmp_path / "mutations").read_text().splitlines()) == 3


def test_verify_published_budget_has_a_default():
    """An omitted verify_minutes made fromJSON('') fail before the Windows job started."""
    workflow = (ROOT / "../.github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    block = workflow[workflow.index("      verify_minutes:"):workflow.index("\npermissions:")]
    assert "options: ['15', '20', '25', '30']" in block
    # An omitted budget falls back to the first allowed one in both the job limit and the step check.
    assert "timeout-minutes: ${{ fromJSON(inputs.verify_minutes || '15') }}" in workflow
    assert "VERIFY_MINUTES: ${{ inputs.verify_minutes || '15' }}" in workflow


def test_clean_windows_verify_checks_the_installed_update_controller():
    """e988 eb8390bd: the published-installer run clicks and re-reads the shipped update controller."""
    workflow = (ROOT / "../.github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "real_app_check/update_controller_check.py" in workflow
    assert "archhub-verify-published/update-controller.json" in workflow   # uploaded beside install.json
    assert (ROOT / "03.TOOLS/tools/real_app_check/update_controller_check.py").is_file()


@pytest.fixture
def release_workflow():
    yaml = pytest.importorskip("yaml")
    return yaml.safe_load((ROOT / "../.github/workflows/release.yml").read_text(encoding="utf-8"))


def _evaluate(expression, context, status):
    """The subset of GitHub expressions used here, including the implicit success guard."""
    if expression is None:
        return status == "success"
    text = str(expression).strip()
    if text.startswith("${{") and text.endswith("}}"):
        text = text[3:-2]
    checks = {"success": status == "success", "failure": status == "failure", "cancelled": status == "cancelled", "always": True}
    if not any(f"{name}()" in text for name in checks) and status != "success":
        return False
    for name, value in checks.items():
        text = text.replace(f"{name}()", repr(value))

    def reference(match):
        name = match[0]
        step, output, _key = name.partition(".outputs.")
        if output and f"{step}.outcome" in context:
            return repr(context.get(name, ""))
        return repr(context[name])

    text = re.sub(r"\b(?:github|inputs|steps)(?:\.[a-zA-Z_][a-zA-Z0-9_-]*)+", reference, text)
    text = re.sub(r"!(?!=)", " not ", text).replace("&&", " and ").replace("||", " or ")
    return bool(eval(text.strip(), {"__builtins__": {}}, {}))


def _ran(workflow, event, mode, results=None, ref="refs/heads/main"):
    """Run step guards in source order, exposing only already-completed step outputs."""
    results = results or {}
    ran, statuses = {}, {}
    triggers = workflow.get("on", workflow.get(True))
    defaults = {f"inputs.{name}": spec.get("default", False if spec["type"] == "boolean" else "")
                for name, spec in triggers["workflow_dispatch"]["inputs"].items()}
    for name, job in workflow["jobs"].items():
        needs = job.get("needs", [])
        needs = [needs] if isinstance(needs, str) else needs
        context = {**defaults, "github.event_name": event, "github.ref": ref, "inputs.mode": mode}
        if not all(statuses.get(need) == "success" for need in needs) or not _evaluate(job.get("if"), context, "success"):
            continue
        ran[name], status = [], "success"
        for step in job["steps"]:
            step_id = step.get("id")
            outcome, outputs = "skipped", {}
            if _evaluate(step.get("if"), context, status):
                ran[name].append(step.get("name", step.get("uses", "")))
                outcome, outputs = results.get(step_id, ("success", {}))
                if outcome in ("failure", "cancelled"):
                    status = outcome
            if step_id:
                context[f"steps.{step_id}.outcome"] = outcome
                context.update({f"steps.{step_id}.outputs.{key}": value for key, value in outputs.items()})
        statuses[name] = status
    return ran


def _uploads(workflow, ran):
    return [step for step in workflow["jobs"]["build"]["steps"]
            if step.get("name") in ran and step.get("uses", "").startswith("actions/upload-artifact@")]


RELEASE_DISPATCHES = [("workflow_dispatch", "release"), ("repository_dispatch", None)]


@pytest.mark.parametrize("mode", ["check", "goose", "unexpected", ""])
def test_a_retired_or_unexpected_mode_runs_no_job(release_workflow, mode):
    triggers = release_workflow.get("on", release_workflow.get(True))
    offered = triggers["workflow_dispatch"]["inputs"]["mode"]
    assert offered["options"] == ["release", "build", "verify-published", "hotfix"] and offered["default"] == "release"
    assert _ran(release_workflow, "workflow_dispatch", mode) == {}
    assert set(_ran(release_workflow, "workflow_dispatch", "verify-published")) == {"verify-published"}
    # A signed fix is made by its own job only, on main only, and only when somebody starts it.
    assert set(_ran(release_workflow, "workflow_dispatch", "hotfix")) == {"hotfix"}
    assert _ran(release_workflow, "workflow_dispatch", "hotfix", ref="refs/heads/other") == {}
    assert "hotfix" not in _ran(release_workflow, "repository_dispatch", "hotfix")


def test_build_dispatch_reuses_packaging_with_read_only_permissions_and_no_publish(release_workflow):
    ran = _ran(release_workflow, "workflow_dispatch", "build")
    assert set(ran) == {"build"}
    assert release_workflow["permissions"] == {"contents": "read"}
    job = release_workflow["jobs"]["build"]
    assert job["permissions"] == {"contents": "read"}
    steps = [step for step in job["steps"] if step.get("name") in ran["build"]]
    body = pytest.importorskip("yaml").safe_dump(steps)
    assert "build_release.ps1" in body
    for forbidden in ("publish_release", "gh release", "GH_TOKEN", "github.token", "persist-credentials: true"):
        assert forbidden not in body
    [upload] = _uploads(release_workflow, ran["build"])
    assert {"release-output/ArchHub-Setup-0.exe", "release-output/ArchHub-Setup-0.exe.sha256"} <= set(
        upload["with"]["path"].splitlines())
    publish = release_workflow["jobs"]["publish"]
    publish_step = next(step for step in publish["steps"] if "publish_release.ps1" in step.get("run", ""))
    release_only = "${{ github.event_name == 'repository_dispatch' || (github.event_name == 'workflow_dispatch' && inputs.mode == 'release') }}"
    assert publish["if"] == publish_step["if"] == release_only


@pytest.mark.parametrize("event,mode", RELEASE_DISPATCHES)
def test_release_dispatches_run_the_whole_build_and_publish_path(release_workflow, event, mode):
    other_paths = {"Prepare build-only artifact checksums", "Retain build-only installer and release evidence",
                   "Retain failed snapshot and partial build for inspection"}
    every = {name: [step.get("name", step.get("uses", "")) for step in release_workflow["jobs"][name]["steps"]
                    if step.get("name") not in other_paths]
             for name in ("build", "publish")}
    assert _ran(release_workflow, event, mode) == every
    assert "build" in release_workflow["jobs"]["publish"]["needs"]


@pytest.mark.parametrize("event,mode", [("workflow_dispatch", "build"), *RELEASE_DISPATCHES])
def test_installer_dispatch_installs_locked_studio_dependencies_before_compiling(release_workflow, event, mode):
    steps = release_workflow["jobs"]["build"]["steps"]
    checkout = next(step for step in steps if step["name"] == "Check out selected runtime and installer")
    install = next(step for step in steps if step.get("run") == "npm ci --no-audit --no-fund")
    ran = _ran(release_workflow, event, mode)["build"]
    assert install["working-directory"] == checkout["with"]["path"] + "/11.ARCHHUB-APP"
    assert (ROOT / "package-lock.json").is_file()
    assert (ran.index("Use the reviewed Studio build runtime") < ran.index(install["name"])
            < ran.index("Compile Studio and installer from verified source snapshots"))


@pytest.mark.parametrize("mode", ["build", "release"])
def test_packaging_step_supplies_the_existing_x64_environment_loader(release_workflow, mode):
    step = next(step for step in release_workflow["jobs"]["build"]["steps"] if "build_release.ps1" in step.get("run", "")
                and step.get("id") == "installer")
    assert step["name"] in _ran(release_workflow, "workflow_dispatch", mode)["build"]
    run = step["run"]
    assert "Microsoft.VisualStudio.Component.VC.Tools.x86.x64" in run
    assert "VC/Auxiliary/Build/vcvars64.bat" in run
    assert "selected/11.ARCHHUB-APP/03.TOOLS/tools/archhub-compiler/target/msvc" in run
    assert run.index("Set-Content -LiteralPath (Join-Path $msvc 'setup_x64.bat')") < run.index("build_release.ps1")


@pytest.mark.parametrize("event,mode", [("workflow_dispatch", "build"), *RELEASE_DISPATCHES])
@pytest.mark.parametrize("outcome", ["failure", "cancelled"])
def test_a_failed_or_cancelled_installer_step_never_publishes(release_workflow, event, mode, outcome):
    installer = next(step for step in release_workflow["jobs"]["build"]["steps"] if step.get("id") == "installer")
    assert not installer.get("continue-on-error", False)
    ran = _ran(release_workflow, event, mode, {"installer": (outcome, {"missing_host_payloads": "true"})})
    assert "publish" not in ran
    kept = [step["name"] for step in _uploads(release_workflow, ran["build"])]
    inspected = outcome == "failure" and mode != "build"
    assert kept == (["Retain failed snapshot and partial build for inspection"] if inspected else [])


def test_the_installer_step_fails_whenever_the_build_script_refuses(release_workflow, tmp_path, monkeypatch):
    pwsh = shutil.which("pwsh")
    if not pwsh:
        pytest.skip("PowerShell runs the isolated installer step fixture")
    installer = next(step for step in release_workflow["jobs"]["build"]["steps"] if step.get("id") == "installer")
    script = (ROOT / "../15.RELEASES/installer/build_release.ps1").read_text(encoding="utf-8")
    coverage_error = re.search(r"throw '(Stable release native host coverage failed;[^']+)'", script)[1]
    stub = tmp_path / "selected/15.RELEASES/installer/build_release.ps1"
    stub.parent.mkdir(parents=True)
    stub.write_text("param($BuildId,$RuntimePythonPath,$BrokerReviewPath,$OutputDirectory)\n"
                    "if ($env:FIXTURE_INSTALLER_ERROR) { throw $env:FIXTURE_INSTALLER_ERROR }\n", encoding="utf-8")
    call = tmp_path / "installer-call.ps1"
    call.write_text("$ErrorActionPreference = 'Stop'\ntry {\n"
                    + installer["run"].split("\ntry {\n", 1)[1], encoding="utf-8")
    for name, value in (("GITHUB_OUTPUT", tmp_path / "github-output"), ("GITHUB_WORKSPACE", tmp_path),
                        ("BUILD_ID", "fixture"), ("RUNTIME_PYTHON_PATH", "fixture"), ("BROKER_REVIEW_PATH", "fixture")):
        monkeypatch.setenv(name, str(value))
    for error in ("", "Independent review invalid.", coverage_error):
        monkeypatch.setenv("FIXTURE_INSTALLER_ERROR", error)
        result = subprocess.run([pwsh, "-NoProfile", "-File", str(call)], cwd=tmp_path, capture_output=True, text=True,
                                timeout=60)
        assert (result.returncode != 0) == bool(error), result.stderr
        assert error in result.stderr


def test_preview_channel_picks_the_newest_validated_build_whatever_the_list_order():
    """e988 d50e5d09: GitHub listed stable 0ea5038, then 50d908c, then the new 9864 pre-release; the first
    non-draft was taken, so the preview channel offered the old stable. The newest validated build wins."""
    import io

    def release(build_id, built_at, prerelease, *, draft=False, body_extra=""):
        tag = "build-" + build_id
        digest = hashlib.sha256(build_id.encode()).hexdigest()
        body = ("## Build\nBUILD_ID: %s\n" % build_id + ("BUILT_AT: %s\n" % built_at if built_at else "")
                + "SHA256 %s: %s\n" % (qu.ASSET_NAME, digest) + body_extra)
        return {"tag_name": tag, "draft": draft, "prerelease": prerelease, "body": body, "assets": [
            {"name": qu.ASSET_NAME, "size": 5,
             "browser_download_url": "https://github.com/Fargaly/ArchHub/releases/download/%s/%s" % (tag, qu.ASSET_NAME)}]}

    def read(items):
        payload = json.dumps(items).encode()
        return qu.read_latest_release(lambda _request, timeout: io.BytesIO(payload), channel="preview")

    stable_old = release("20261123-2137-0ea5038", "2026-11-23T17:37:19Z", False)
    stable_older = release("20261123-1723-50d908c", "2026-11-23T13:23:00Z", False)
    newest = release("20261124-0112-9864b61", "2026-11-23T21:12:00Z", True)
    found = read([stable_old, stable_older, newest])
    assert found["build_id"] == "20261124-0112-9864b61" and qu.read_latest_release.saw_prerelease is True
    assert read([newest, stable_old])["build_id"] == "20261124-0112-9864b61"
    # Once the stable is newer than every pre-release, the preview channel follows it.
    later_stable = release("20261125-0900-aaaaaaa", "2026-11-25T09:00:00Z", False)
    assert read([newest, later_stable])["build_id"] == "20261125-0900-aaaaaaa"
    assert qu.read_latest_release.saw_prerelease is False
    # Drafts and releases with an invalid identity never win, even when their date is newest.
    draft = release("20261130-0000-bbbbbbb", "2026-11-30T00:00:00Z", True, draft=True)
    broken = release("20261129-0000-ccccccc", "2026-11-29T00:00:00Z", True, body_extra="BUILT_AT: twice\n")
    assert read([draft, broken, stable_old])["build_id"] == "20261123-2137-0ea5038"
    assert read([draft, broken]) is None
    # The stable channel is unchanged: the latest-release object, never a pre-release.
    payload = json.dumps(stable_old).encode()
    assert qu.read_latest_release(lambda _r, timeout: io.BytesIO(payload))["build_id"] == "20261123-2137-0ea5038"
    payload = json.dumps(newest).encode()
    assert qu.read_latest_release(lambda _r, timeout: io.BytesIO(payload)) is None


def test_publisher_resumes_a_timed_out_preview_draft_instead_of_creating_another(tmp_path):
    """e988 2e8a46bb: GitHub timed out returning the create response, leaving draft 456140451 with no assets."""
    script = ROOT / "../15.RELEASES/windows/publish_release.ps1"
    source = script.read_text(encoding="utf-8")
    body = source[source.index("if ($CreatePreview -and $ResumeDraftId) {"):source.index("} elseif ($CreatePreview) {")]
    assert '"repos/$Repository/releases/$ResumeDraftId"' in body
    assert "$existing.draft -ne $true" in body and "$existing.tag_name -cne $tag" in body
    assert "$existing.target_commitish -cne $offer.source_revision" in body
    assert "gh release upload $tag @missing" in body and "--clobber" not in body   # never overwrite present bytes
    assert "release create" not in body                                          # never a second draft
    # The resumed draft goes through the same ready/after checks as a fresh one.
    after = source[source.index("} elseif ($CreatePreview) {"):]
    assert after.index("Read-PublicationState 'ready'") < after.index("Read-PublicationState 'after'")
    # Resume belongs to -CreatePreview only.
    for extra in (["-PromotePreview", "-PreviewReleaseId", "7"], []):
        done = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", str(script), "-ReleaseDirectory", str(tmp_path),
                               "-ExpectedSourceRevision", "a" * 40, "-StableReleaseId", "5", "-ResumeDraftId", "9",
                               "-PythonPath", sys.executable, *extra], capture_output=True, text=True, timeout=60)
        assert done.returncode != 0 and "Choose one release operation" in (done.stdout + done.stderr)


def test_an_uncertain_publish_patch_is_settled_by_the_read_only_after_check(tmp_path):
    """e988 be0aad49: the publish PATCH on 456140451 timed out but had succeeded; the after check alone decides.
    e988 9e38ad7d: with native errors escalated, a non-zero PATCH threw before reaching that check."""
    source = (ROOT / "../15.RELEASES/windows/publish_release.ps1").read_text(encoding="utf-8")
    start = source.index("if ($patchExit -ne 0) {")
    body = source[start:source.index('Write-Output "Verified $mode of release', start)]
    assert body.count("Read-AfterSettled") == 2                             # once on the uncertain path, once normally
    assert "gh api" not in body                                              # the mutation is never replayed
    assert "Publication response uncertain and not verified" in body         # unverifiable stays unknown, never success
    # Run the publisher's exact PATCH lines against a real native gh that exits 17, under the publisher's preferences.
    # Anchor at the PATCH invocation itself: the checker call above it suspends escalation the same way.
    patch_call = source.index("    try { & gh api $endpoint --method PATCH")
    invoke = source[source.rindex("    $PSNativeCommandUseErrorActionPreference = $false", 0, patch_call):start]
    assert "--method PATCH" in invoke and "$profileGuard" not in invoke
    (tmp_path / "gh.cmd").write_text("@exit /b 17\r\n", encoding="ascii")
    probe = tmp_path / "probe.ps1"
    probe.write_text("$ErrorActionPreference = 'Stop'\n$PSNativeCommandUseErrorActionPreference = $true\n"
                     "$env:PATH = '" + str(tmp_path) + ";' + $env:PATH\n$endpoint = 'x'\n$patch = @()\n"
                     + invoke + "\"after_reached=$patchExit escalation=$PSNativeCommandUseErrorActionPreference\"\n",
                     encoding="utf-8")
    pwsh7 = shutil.which("pwsh") or PWSH
    try:
        done = subprocess.run([pwsh7, "-NoProfile", "-NonInteractive", "-File", str(probe)],
                              capture_output=True, text=True, timeout=60)
    except PermissionError:   # the Store pwsh alias cannot start inside a no-breakaway job here; CI has pwsh 7
        pytest.skip("PowerShell 7 cannot be started from this sandbox")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "after_reached=17 escalation=True" in done.stdout                  # reached, and the preference restored


def test_busy_agents_read_as_a_plain_wait_with_process_ids_only_in_diagnostics(tmp_path, caplog):
    """e988 ee757fd3: the founder's toast showed 'deferred: pid 7888: 2 call(s) in flight; pid 45828: ...'."""
    import logging
    from nodelang.nograph_launcher import _update_refusal
    server = SimpleNamespace(busy_reason=lambda: None)
    deferred = "deferred: pid 7888: 2 call(s) in flight; pid 45828: 1 call(s) in flight"
    with caplog.at_level(logging.INFO, logger="nodelang.nograph_launcher"):
        notice = _update_refusal(server, tmp_path, tmp_path, preflight=lambda _a, desktop_pids: deferred, desktop_pids=set())
    assert notice == "3 requests are in progress. Try Update again when they finish."
    assert "pid" not in notice and "7888" in caplog.text            # the guard holds; the ids stay in the log
    # e988 65716c34: a connector-only wait tells the update pulse to recheck soon; anything else does not.
    assert server._connector_deferred is True
    _update_refusal(server, tmp_path, tmp_path, preflight=lambda _a, desktop_pids: "", desktop_pids=set())
    assert server._connector_deferred is False
    source = (ROOT / "01.APP/nodelang/nograph_launcher.py").read_text(encoding="utf-8")
    pulse = source[source.index("server._connector_deferred = False"):source.index("update_pulse.setInterval(interval)")]
    assert "2_000 if getattr(server, '_connector_deferred', False) else 60_000" in pulse
    assert pulse.index("install_if_safe") < pulse.index("interval = 2_000")
    # e988 3453226c / e2e727c5: the long cadence is restored before the held check and the page probe.
    callback = source[source.index("def consider_update():"):source.index("update_pulse = QTimer(app)")]
    # 542e bb5df86a: a window reopened from the tray before the page answers is no longer 'closing'.
    answered = callback[callback.index("def answered(live):"):callback.index("view.page().runJavaScript")]
    assert answered.index("visible = window.isVisible()") < answered.index("_still_closing(") < \
        answered.index("update.install_if_safe(closing=still_closing")
    from nodelang.nograph_launcher import _still_closing
    import threading
    from nodelang.application_update import ApplicationUpdate
    update = ApplicationUpdate.__new__(ApplicationUpdate)
    update.state_dir = tmp_path
    update._lock, update._state, update._prerelease = threading.RLock(), "ready", False
    update._policy = lambda: {"auto_apply_on_quit": True, "idle_minutes": 15}
    update._restart_refusal, restarts = (lambda: None), []
    update.reload = lambda: restarts.append(1)
    # Hidden to the tray when asked, reopened and active when the page answers: no install.
    assert update.install_if_safe(closing=_still_closing(True, True, True), user_idle=False) is False and restarts == []
    # Still hidden when the page answers: the tray close installs as before.
    assert update.install_if_safe(closing=_still_closing(True, True, False), user_idle=False) is True and restarts == [1]
    reset = callback.index("update_pulse.setInterval(60_000)")
    assert reset < callback.index("_auto_install_held(state_dir)") and reset < callback.index("runJavaScript")
    # e988 591a8075: an unsupervised connector has no call count; promise nothing that will not happen.
    from nodelang import quiet_update
    unsupervised = quiet_update._CONNECTOR_DEFERRED + "an agent connector is not supervised yet"
    waiting = _update_refusal(server, tmp_path, tmp_path, preflight=lambda _a, desktop_pids: unsupervised,
                              desktop_pids=set())
    assert waiting == "ArchHub is waiting for an agent connection to be ready. Try Update again later."
    single = _update_refusal(server, tmp_path, tmp_path, desktop_pids=set(),
                             preflight=lambda _a, desktop_pids: "deferred: pid 1: 1 call(s) in flight")
    assert single == "1 request is in progress. Try Update again when they finish."
    # e988 39e6fc31: sixteen one-call supervisors are clipped at 400 characters; never show a partial count.
    many = quiet_update._CONNECTOR_DEFERRED + "; ".join("pid %d: 1 call(s) in flight" % (50000 + i)
                                                        for i in range(16))[:400]
    clipped = _update_refusal(server, tmp_path, tmp_path, desktop_pids=set(), preflight=lambda _a, desktop_pids: many)
    assert clipped == "Requests are in progress. Try Update again when they finish."
    hard = _update_refusal(server, tmp_path, tmp_path, preflight=lambda _a, desktop_pids: "installer bytes changed",
                           desktop_pids=set())
    assert hard == "The update would be refused (installer bytes changed); ArchHub stays open."


def test_the_after_check_outlasts_the_releases_cache_without_replaying_the_patch():
    """e988 52788475: right after promotion releases/latest still served the previous ID (max-age=60)."""
    source = (ROOT / "../15.RELEASES/windows/publish_release.ps1").read_text(encoding="utf-8")
    body = source[source.index("function Read-AfterSettled {"):source.index("if ($patchExit -ne 0) {")]
    assert "foreach ($wait in 0, 35, 35)" in body and "Read-PublicationState 'after'" in body
    assert "gh api" not in body and "PATCH" not in body.replace("committed PATCH", "")   # read-only retries


def test_a_refusing_publication_check_keeps_its_diagnostic(tmp_path):
    """e988 2cf52b55: a checker exit 1 threw NativeCommandExitException before its refusal text was kept."""
    source = (ROOT / "../15.RELEASES/windows/publish_release.ps1").read_text(encoding="utf-8")
    start = source.index("            $PSNativeCommandUseErrorActionPreference = $false\n            try { $raw")
    lines = source[start:source.index("            $result = $raw | ConvertFrom-Json", start)]
    checker = tmp_path / "checker.cmd"
    checker.write_text("@echo binding mismatch for release 9\r\n@exit /b 1\r\n", encoding="ascii")
    probe = tmp_path / "probe.ps1"
    probe.write_text("$ErrorActionPreference = 'Stop'\n$PSNativeCommandUseErrorActionPreference = $true\n"
                     "$PythonPath = '" + str(checker) + "'\n$profileGuard = 'g'\n$checkProfile = 'p'\n$check = @()\n"
                     "$phase = 'after'\ntry {\n" + lines + "} catch { \"caught=$($_.Exception.Message) "
                     "escalation=$PSNativeCommandUseErrorActionPreference\" }\n", encoding="utf-8")
    try:
        done = subprocess.run([shutil.which("pwsh") or PWSH, "-NoProfile", "-NonInteractive", "-File", str(probe)],
                              capture_output=True, text=True, timeout=60)
    except PermissionError:   # the Store pwsh alias cannot start inside a no-breakaway job here; CI has pwsh 7
        pytest.skip("PowerShell 7 cannot be started from this sandbox")
    assert "caught=Publication after refused: binding mismatch for release 9 escalation=True" in done.stdout, \
        done.stdout + done.stderr


def test_an_active_desktop_never_runs_the_connector_scan(monkeypatch, tmp_path):
    """e988 d95414e2: with the founder working, _auto_allowed's guard ran before the idle check, its connector-only
    answer shortened the pulse to 2 s and the process scan repeated while he worked."""
    import threading
    from nodelang.application_update import ApplicationUpdate
    update = ApplicationUpdate.__new__(ApplicationUpdate)
    update.state_dir = tmp_path
    update._lock, update._state, update._prerelease, update._worker = threading.RLock(), "ready", False, None
    update._policy = lambda: {"auto_apply_on_quit": True, "idle_minutes": 15}
    scans, reloads = [], []
    update._restart_refusal = lambda: scans.append(1) or "2 requests are in progress. Try Update again when they finish."
    update.reload = lambda: reloads.append(1)
    assert update.install_if_safe(user_idle=False) is False and scans == [] and reloads == []   # working: no scan
    assert update.install_if_safe(user_idle=True) is False and scans == [1]                      # idle: guard asked
    assert update.install_if_safe(closing=True, user_idle=False) is False and scans == [1, 1]    # closing still asks
    assert update.install_if_safe(canvas_running=True, user_idle=True) is False and scans == [1, 1]
    update._restart_refusal = lambda: None
    assert update.install_if_safe(user_idle=True) is True and reloads == [1]


def _hold_update_lock_elsewhere(state):
    """Another process's handle on operation.lock (a closing desktop's update check), not this thread's lock."""
    updates = state / "updates"
    updates.mkdir(parents=True, exist_ok=True)
    stream = (updates / "operation.lock").open("a+b")
    stream.write(b"0")
    stream.flush()
    stream.seek(0)
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    return stream


@pytest.mark.parametrize("phase", ["confirmed", "staged", None, "awaiting_boot"])
def test_a_lock_held_by_another_process_refuses_only_a_pending_install(tmp_path, phase):
    """2026-12-04 17:20, build 20261203-1323: staged.json said "confirmed", the closing desktop still held
    operation.lock, Windows answered PermissionError, and startup was refused as "previous installation is unresolved"."""
    state = tmp_path / "state"
    (state / "updates").mkdir(parents=True)
    if phase:
        qu._marker(state / "updates", {"build_id": "20261203-1323-81342e1", "sha256": "0" * 64, "phase": phase})
    waits = []
    held = _hold_update_lock_elsewhere(state)
    try:
        boot = qu.begin_update_boot(state, tmp_path / "ArchHub", attempts=3, sleep=waits.append)
    finally:
        held.close()
    if phase == "awaiting_boot":
        assert boot["status"] == "applying" and len(waits) == 3   # a real pending install still refuses, after waiting
    else:
        assert boot["status"] != "applying"                         # startup proceeds


def test_a_drain_request_held_open_never_turns_a_finished_setup_into_unresolved(tmp_path, monkeypatch):
    """2026-11-25: Setup finished, a supervisor held drain-request.json past the retries (WinError 32), and the
    launcher refused startup as "installation is unresolved"."""
    release = _build_output(tmp_path / "release", "20261204-1700-abc1234", "2026-12-04T14:00:00Z")
    app = _installed_app(tmp_path / "LOCAL" / "ArchHub", "20261203-1323-81342e1", "2026-12-03T09:23:09Z")
    state = tmp_path / "updater-state"
    assert qu.stage_if_newer(state, app, opener=_local_github(release))["staged"]

    def held(_app, _attempt, **_kw):
        raise OSError("connector drain request could not be removed: [WinError 32] in use")
    monkeypatch.setattr(qu, "reopen_connectors", held)
    result = qu.apply_staged(state, app, runner=_fake_installer([]), stop_runtime=None, drain=lambda _d, _a: None)
    assert result["status"] == "awaiting_boot" and result["applied"] is True
    assert qu.begin_update_boot(state, app)["status"] == "awaiting_boot"   # the next start boots the new build


# --- 2026-12-06: updates install while agents are connected (no update installed since 12-05) ---------------------


@pytest.mark.parametrize("interpreter", ["python.exe", "pythonw.exe", "py.exe -3", "py"])
def test_a_supervisor_under_any_python_is_recognised_and_never_stopped(tmp_path, monkeypatch, interpreter):
    """OpenCode's supervisor ran under pythonw.exe for a while. The supervisor and its connector are supervised
    whatever Python runs the supervisor, even the install's own pythonw, and neither is ever stopped or waited on."""
    import psutil

    app = tmp_path / "ArchHub"
    quiet = str(app / ".venv" / "Scripts" / "pythonw.exe")
    runtime = str(tmp_path / "ArchHub-Runtime" / "mcp_supervisor.py")
    supervisor = _fake_process(2000000501, quiet)  # the supervisor itself on the install's pythonw
    connector = _fake_process(2000000502, str(app / ".venv" / "Scripts" / "python.exe"))
    in_process = _fake_process(2000000503, str(app / ".venv" / "Scripts" / "python.exe"))  # native_agent_mcp supervise()
    host = (_HOSTS["opencode"], "opencode")
    chains = {2000000501: [(quiet, '%s -I -B "%s" %s' % (interpreter, runtime, app)), host],
              2000000502: [(connector.info["exe"], "python.exe -I -B -c runpy nodelang.native_agent_mcp"),
                           (quiet, "%s -I -B %s %s" % (interpreter, runtime, app)), host],
              2000000503: [(in_process.info["exe"], "python.exe -m nodelang.native_agent_mcp"),
                           (in_process.info["exe"], "python.exe -m nodelang.native_agent_mcp"), host]}
    for pid, chain in chains.items():
        assert qu._agent_transport(chain, app.resolve()) == "supervised", pid
    monkeypatch.setattr(psutil, "wait_procs", lambda *a, **k: pytest.fail("waited on a connector"))
    assert qu.stop_runtime_processes(app, process_iter=lambda _a: [supervisor, connector, in_process],
                                     session_zero=lambda _pid: False, chain_of=lambda p: chains[p.pid]) == []
    for process in (supervisor, connector, in_process):
        process.terminate.assert_not_called()
    # A test file named after the supervisor is not a supervisor.
    assert qu._agent_transport([(quiet, "python -m pytest x/test_mcp_supervisor.py")], app.resolve()) is None


def test_the_supervisor_is_found_whatever_python_and_path_spelling_starts_it(tmp_path):
    app, folder, _processes = _supervisor_fixture(tmp_path, {})
    script = folder.parent / "mcp_supervisor.py"
    (folder / "11.json").write_text('{"pending": 1, "admission": "closed", "attempt": "A"}', encoding="utf-8")
    spelled = [SimpleNamespace(info={"pid": 11, "cmdline": ["pythonw.exe", "-I", "-B",
                                                            str(script).replace("\\", "/").upper(), str(app)]})]
    assert qu.connector_acknowledgements(app, "A", process_iter=lambda _a: spelled) == ["pid 11: 1 call(s) in flight"]


def _connected_agents(tmp_path, count, tools=None, finish_after=None):
    """`count` live supervisors with one call in flight each: real report files, re-read on every poll. The
    first report carries `tools`; with finish_after, every call is answered after that many polls."""
    fixture_app, folder, _ = _supervisor_fixture(tmp_path, {})
    script = str(folder.parent / "mcp_supervisor.py")
    processes = [SimpleNamespace(info={"pid": pid, "cmdline": ["python.exe", "-I", "-B", script, str(fixture_app)]})
                 for pid in range(3001, 3001 + count)]
    polls = []

    def acknowledgements(directory, attempt):
        polls.append(attempt)
        busy = finish_after is None or len(polls) <= finish_after
        for number, process in enumerate(processes):
            report = {"pending": int(busy), "admission": "closed", "attempt": attempt,
                      "tools": (tools or []) if number == 0 and busy else []}
            (folder / ("%d.json" % process.info["pid"])).write_text(json.dumps(report), encoding="utf-8")
        return qu.connector_acknowledgements(fixture_app, attempt, process_iter=lambda _a: processes)
    return folder, acknowledgements


def test_eight_supervised_connectors_with_calls_in_flight_install_after_a_bounded_wait(tmp_path):
    """The founder's PC: 8+ agents always hold a call. The install waits connector_wait_seconds, then Setup runs;
    the log line names what it waited for."""
    app, state = _held_fixture(tmp_path / "pc")
    _folder, acknowledgements = _connected_agents(tmp_path / "agents", 8)
    slept, ran = [], []
    drain = lambda d, a: qu.drain_connectors(d, a, sleep=slept.append, acknowledgements=acknowledgements)
    qu.apply_staged(state, app, runner=lambda argv, **k: ran.append(argv) or SimpleNamespace(returncode=1),
                    stop_runtime=lambda _d: None, drain=drain)
    assert ran, "Setup ran with 8 agents connected"
    assert any(part.startswith("/ARCHHUBDRAIN=") for part in ran[0])
    assert sum(slept) == pytest.approx(qu.UPDATE_INSTALL_NODE["params"]["connector_wait_seconds"], abs=1)
    log = (state / "logs" / "updates.log").read_text(encoding="utf-8")
    line = [entry for entry in log.splitlines() if "waited" in entry][-1]
    assert "going ahead" in line and line.count("call(s) in flight") == 8, line


def test_a_host_write_in_flight_is_let_finish_then_the_install_completes(tmp_path):
    _folder, acknowledgements = _connected_agents(tmp_path, 8, tools=["revit_execute_csharp"], finish_after=40)
    slept = []
    waited = qu.drain_connectors(tmp_path / "LOCAL" / "ArchHub", "A", sleep=slept.append,
                                 acknowledgements=acknowledgements)
    bound = qu.UPDATE_INSTALL_NODE["params"]
    assert bound["connector_wait_seconds"] < sum(slept) < bound["host_write_wait_seconds"] <= 120
    assert waited.startswith("waited ") and "all idle" in waited and "host write: revit_execute_csharp" in waited


def test_a_host_write_that_never_finishes_holds_the_install_at_most_two_minutes(tmp_path):
    _folder, acknowledgements = _connected_agents(tmp_path, 1, tools=["acad_execute_csharp", "revit_ping"])
    slept = []
    waited = qu.drain_connectors(tmp_path / "LOCAL" / "ArchHub", "A", sleep=slept.append,
                                 acknowledgements=acknowledgements)
    assert sum(slept) == pytest.approx(qu.UPDATE_INSTALL_NODE["params"]["host_write_wait_seconds"], abs=1)
    assert "going ahead" in waited and "(host write: acad_execute_csharp)" in waited


def test_a_host_read_in_flight_gets_only_the_ordinary_wait(tmp_path):
    _folder, acknowledgements = _connected_agents(tmp_path, 1, tools=["revit_ping", "revit_info"])
    slept = []
    qu.drain_connectors(tmp_path / "LOCAL" / "ArchHub", "A", sleep=slept.append, acknowledgements=acknowledgements)
    assert sum(slept) == pytest.approx(qu.UPDATE_INSTALL_NODE["params"]["connector_wait_seconds"], abs=1)


def test_the_supervisor_reports_which_tools_its_calls_in_flight_are(tmp_path):
    from nodelang.mcp_supervisor import Supervisor

    report = tmp_path / "connectors" / "1.json"
    supervisor = Supervisor([], {}, None, None, report=report)
    supervisor.child = SimpleNamespace(stdin=SimpleNamespace(close=lambda: None), wait=lambda _t=None: 0)
    supervisor._send = lambda _child, _line: None
    lines = [{"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "revit_execute_csharp"}},
             {"jsonrpc": "2.0", "id": 8, "method": "tools/list"}]
    supervisor.client_in = io.BytesIO(b"".join(json.dumps(m).encode("utf-8") + b"\n" for m in lines))
    supervisor.start_child = lambda: True
    supervisor.closed = True  # run() relays the two requests and ends; the report thread is not started
    supervisor.report = None
    supervisor.run()
    supervisor.report, supervisor.closed = report, False
    supervisor._publish()
    assert json.loads(report.read_text(encoding="utf-8"))["tools"] == ["revit_execute_csharp"]
    assert qu.host_writes(["revit_execute_csharp", "revit_ping", "outlook_inbox"]) == ["revit_execute_csharp"]


def test_a_refusal_by_a_process_that_already_ended_never_holds_the_build(tmp_path):
    """Build 28687bb stayed held from 2026-12-05 on 'runtime process 2628 refused termination' after it ended."""
    app = (tmp_path / "ArchHub").resolve()
    gone = _fake_process(2000000601, str(app / "nodelang" / "gone.exe"))
    gone.is_running.return_value = False
    assert qu.preflight_refusal(app, desktop_pids=set(), process_iter=lambda _a: [gone],
                                can_terminate=lambda _pid: False, chain_of=lambda _p: []) == ""
    _app2, state = _held_fixture(tmp_path / "held")
    import psutil
    ended = max(psutil.pids()) + 4096
    while psutil.pid_exists(ended):
        ended += 4
    assert qu.hold_auto_install(state, "runtime process %d refused termination" % ended)
    assert qu.auto_install_held(state) == ""        # the next start installs
    assert qu.hold_auto_install(state, _LIVE_REFUSAL)
    assert qu.auto_install_held(state) == _LIVE_REFUSAL


# --- 2026-12-07: a pending boot confirmation never hides newer releases forever --------------------------------------


def _awaiting_boot(tmp_path):
    """The founder's state on b0fad45: Setup installed it, it booted (boot_started), it never confirmed."""
    first = _build_output(tmp_path / "r1", "20261206-2232-b0fad45", "2026-12-06T18:32:18Z")
    app = _installed_app(tmp_path / "LOCAL" / "ArchHub", "20261205-1421-28687bb", "2026-12-05T10:21:53Z")
    state = tmp_path / "state"
    assert qu.stage_if_newer(state, app, opener=_local_github(first))["staged"]
    applied = qu.apply_staged(state, app, runner=_fake_installer([]), stop_runtime=None, drain=lambda _d, _a: None)
    assert applied["status"] == "awaiting_boot", applied
    return app, state


@pytest.mark.parametrize("age_minutes, booted, sees_newer", [(5, True, False), (31, True, True), (31, False, False)])
def test_an_unconfirmed_boot_stops_hiding_newer_releases_after_the_timeout(tmp_path, age_minutes, booted, sees_newer):
    """b0fad45 sat in awaiting_boot after one failed health check; every check answered "nothing offered" and the
    published 0b5c1c3 was never seen. A booted, unconfirmed build stops hiding newer releases after the timeout."""
    app, state = _awaiting_boot(tmp_path)
    if booted:
        assert qu.begin_update_boot(state, app)["boot_started"] is True
    marker = state / "updates" / "staged.json"
    old = time.time() - age_minutes * 60
    os.utime(marker, (old, old))
    newer = _build_output(tmp_path / "r2", "20261207-1836-0b5c1c3", "2026-12-07T14:36:00Z")
    result = qu.stage_if_newer(state, app, opener=_local_github(newer))
    if sees_newer:
        assert result["staged"] and result["status"] == "staged" and result["build_id"] == "20261207-1836-0b5c1c3"
    else:
        assert result["status"] == "awaiting_boot" and result["build_id"] == "20261206-2232-b0fad45"
    assert qu.UPDATE_INSTALL_NODE["params"]["boot_confirm_timeout_minutes"] == 30


def test_a_failed_boot_health_check_is_asked_again_by_the_update_pulse(tmp_path, monkeypatch):
    """The running app confirms its own boot as soon as it is healthy: a health check that met a settings file
    mid-write no longer ends confirmation for the life of the process."""
    import threading
    from nodelang import nograph_launcher as launcher

    app, state = _awaiting_boot(tmp_path)
    assert qu.begin_update_boot(state, app)["status"] == "awaiting_boot"
    answers = [ValueError("Expecting value: line 1 column 1 (char 0)"), True]

    def health_check():
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(qu, "finish_app_folder", lambda *_a, **_k: None)
    server = SimpleNamespace(health_check=health_check)
    boot_check = {"done": False, "running": threading.Lock()}
    launcher._confirm_boot_once(server, state, app, boot_check)          # at loadFinished: not healthy yet
    assert boot_check["done"] is False and qu.staged_update(state, app)["status"] == "awaiting_boot"
    launcher._confirm_boot_once(server, state, app, boot_check)          # the next update pulse
    assert boot_check["done"] is True and qu.staged_update(state, app)["status"] == "confirmed"
    launcher._confirm_boot_once(server, state, app, boot_check)          # answered: no further health checks
    assert answers == []


def test_a_running_app_stuck_on_an_unconfirmed_boot_installs_the_newer_release_when_idle(tmp_path, monkeypatch):
    """The founder's case end to end with no user step: the running desktop's pulse finds the newer release once the
    pending boot times out, installs it at an idle moment, and BUILD_ID flips."""
    from nodelang.application_update import ApplicationUpdate

    app, state = _awaiting_boot(tmp_path)
    assert qu.begin_update_boot(state, app)["boot_started"] is True
    old = time.time() - 31 * 60
    os.utime(state / "updates" / "staged.json", (old, old))
    newer = _build_output(tmp_path / "r2", "20261207-1836-0b5c1c3", "2026-12-07T14:36:00Z")
    monkeypatch.setattr(qu, "stage_if_newer", lambda s, a, opener=None, **k: qu._stage_if_newer(
        s, a, _local_github(newer), None, "stable", {}))
    installed = []

    def restart():   # the desktop closes; the hidden helper installs (nograph_launcher._apply_staged_after_quit)
        installed.append(qu.apply_staged(state, app, runner=_fake_installer([]), stop_runtime=None,
                                         drain=lambda _d, _a: None))
    update = ApplicationUpdate(state, app, request_restart=restart, restart_refusal=lambda: None,
                               policy=lambda: {"check_interval_minutes": 30, "idle_minutes": 15, "channel": "stable",
                                               "auto_apply_on_quit": True, "install_when_idle": True})
    update.check()
    update._worker.join(30)
    assert update.status()["state"] == "ready" and update.status()["available_build"] == "20261207-1836-0b5c1c3"
    assert update.install_if_safe(closing=False, canvas_running=False, user_idle=True) is True
    assert installed and installed[0]["applied"] is True
    assert qu.installed_build_id(app) == "20261207-1836-0b5c1c3"


def _save_update_choice(state, value):
    folder = state / "settings"
    folder.mkdir(parents=True, exist_ok=True)
    text = value if isinstance(value, str) else json.dumps({"applicationSettings": {"update_auto_apply_on_quit": value}})
    (folder / "settings.json").write_text(text, encoding="utf-8")


@pytest.mark.parametrize("saved, automatic", [(None, True), (True, True), (False, False), ("{half", False)])
def test_ask_me_first_stops_every_unasked_install(tmp_path, monkeypatch, saved, automatic):
    """Founder 2026-12-23: "Ask me first" was saved, yet a build was downloaded and Setup ran at the next start."""
    import ast
    from nodelang.application_update import APPLICATION_SETTINGS
    assert APPLICATION_SETTINGS == "applicationSettings"
    if saved is not None:
        _save_update_choice(tmp_path, saved)
    assert qu.automatic_updates(tmp_path) is automatic

    class Checked(Exception):
        pass

    def stop(_seconds):
        raise Checked
    checks = []
    monkeypatch.setattr(qu, "_claim_maintainer", lambda _app: True)
    monkeypatch.setattr(qu, "state_directory", lambda: tmp_path)
    monkeypatch.setattr(qu, "check_for_update", lambda *a: checks.append(1) or {})
    with pytest.raises(Checked):  # it waits and looks at the choice again, so switching back needs no restart
        qu.maintain(tmp_path, sleep=stop)
    assert checks == [1] * automatic

    # The launcher's own start-up block runs, with Setup replaced.
    path = ROOT / "01.APP/nodelang/launcher.py"
    block = next(n for n in ast.parse(path.read_text(encoding="utf-8")).body if isinstance(n, ast.Try)
                 and any(isinstance(m, ast.alias) and m.name == "begin_update_boot" for m in ast.walk(n)))
    for pressed in (False, True):  # his own press, kept on the staged build, always installs
        installs = []
        monkeypatch.setattr(qu, "begin_update_boot", lambda *a: {"staged": True, "status": "staged", "requested": pressed})
        monkeypatch.setattr(qu, "apply_staged", lambda *a, **k: installs.append(1) or {"applied": False, "status": "failed"})
        exec(compile(ast.Module([block], []), str(path), "exec"),
             {"state_dir": tmp_path, "Path": Path, "__file__": str(path), "_start_boot_phase": lambda _name: None})
        assert installs == [1] * (automatic or pressed)


def test_a_press_survives_a_desktop_that_closes_too_slowly(tmp_path, monkeypatch):
    _save_update_choice(tmp_path, False)
    updates = tmp_path / "updates"
    updates.mkdir()
    (updates / "staged.json").write_text(json.dumps({"build_id": "20261224-0900-abcdef0", "sha256": "a" * 64}))
    monkeypatch.setattr(qu, "state_directory", lambda: tmp_path)
    monkeypatch.setattr(qu, "_desktop_running", lambda: True)
    assert qu._release_line("20261207-1836-0b5c1c3", {"build_id": "20261224-0900-abcdef0"}, "", qu._updater_phase(tmp_path),
                            None).endswith("press Update to install it.")
    qu.hand_off(tmp_path / "ArchHub", relaunch=True, sleep=lambda _s: None, wait_seconds=2)
    assert json.loads((updates / "staged.json").read_text())["requested"] is True


def test_changing_his_mind_or_the_code_during_a_check_stops_the_background_installer(tmp_path, monkeypatch):
    _save_update_choice(tmp_path, True)
    code = tmp_path / "quiet_update.py"
    code.write_text("one")
    monkeypatch.setattr(qu, "__file__", str(code))
    monkeypatch.setattr(qu, "_claim_maintainer", lambda _app: True)
    monkeypatch.setattr(qu, "state_directory", lambda: tmp_path)
    monkeypatch.setattr(qu, "_desktop_running", lambda: False)
    monkeypatch.setattr(qu, "apply_staged", lambda *a, **k: pytest.fail("installed after he chose Ask me first"))

    def check(*_args):
        _save_update_choice(tmp_path, False)
        return {"staged": True, "status": "staged"}
    monkeypatch.setattr(qu, "check_for_update", check)
    assert qu.maintain(tmp_path, sleep=lambda _seconds: code.write_text("two")) == 0


@pytest.mark.parametrize("saved, automatic", [(True, True), (False, False), ("{half", False)])
def test_the_background_timer_checks_only_when_updates_are_automatic(tmp_path, saved, automatic):
    import threading
    from nodelang.application_update import ApplicationUpdate, default_update_policy
    _save_update_choice(tmp_path, saved)
    update = ApplicationUpdate.__new__(ApplicationUpdate)
    update._lock, update._closed, update._state, update._next_check = threading.RLock(), False, "idle", 0
    update._policy, checks = (lambda: default_update_policy(tmp_path)), []
    update.check, update.status = (lambda: checks.append(1)), (lambda: "waiting")
    update.check_if_due()
    assert checks == [1] * automatic
