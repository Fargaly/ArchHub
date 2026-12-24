"""Reinstall ArchHub: the build installed NOW, re-run through the existing Setup path, verified before anything runs.

Temp folders only: a stand-in Setup (a recording runner), a stand-in network (an opener serving one release.json and
one asset), never the real installer, never the real %LOCALAPPDATA%\\ArchHub. Three entries share one rule set:
quiet_update.stage_repair + apply_staged (Home's card through the desktop restart), and nodelang/repair_install.ps1
(the Start-menu Repair ArchHub, which runs with no Python at all).
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.error
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(APP / "01.APP"))
from nodelang import quiet_update as qu  # noqa: E402

CURRENT, NEWER = "20261207-1836-0b5c1c3", "20261210-0900-1234567"
BUILT = {CURRENT: "2026-12-07T18:36:00Z", NEWER: "2026-12-10T09:00:00Z"}
SETUP = {CURRENT: b"MZ setup of the installed build", NEWER: b"MZ setup of a newer build"}
LAUNCHER = b"MZ hook launcher of the installed build"
BASE = "https://github.com/Fargaly/ArchHub/releases/download/build-%s/"
QUIET = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/NOCLOSEAPPLICATIONS", "/NORESTARTAPPLICATIONS", "/SP-"]
PWSH = shutil.which("powershell") or shutil.which("pwsh")
SCRIPT = APP / "01.APP" / "nodelang" / "repair_install.ps1"


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _record(build, asset=None, **extra):
    asset = SETUP[build] if asset is None else asset
    return {"build_id": build, "built_at": BUILT[build], "asset_name": qu.ASSET_NAME, "asset_sha256": _sha(asset),
            "asset_bytes": len(asset), "hook_launcher_sha256": _sha(LAUNCHER), **extra}


def _install(root, build=CURRENT):
    root.mkdir(parents=True)
    (root / "BUILD_ID").write_text(build + "\n", encoding="utf-8")
    (root / "BUILD_METADATA.json").write_text(json.dumps({"format": 1, "build_id": build, "built_at": BUILT[build]}),
                                              encoding="utf-8")
    return root


class _Net:
    """Stand-in network: URL -> bytes; anything else is a 404. Records every URL asked for."""

    def __init__(self, routes):
        self.routes, self.asked = routes, []

    def __call__(self, request, timeout=None):
        url = request.full_url
        self.asked.append(url)
        if url not in self.routes:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO())
        body = self.routes[url]
        return io.BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())


def _routes(build=CURRENT, record=None, asset=None):
    return {BASE % build + "release.json": _record(build) if record is None else record,
            **({} if asset is False else {BASE % build + qu.ASSET_NAME: SETUP[build] if asset is None else asset})}


class _Setup:
    """Stand-in Setup: records each call; like ArchHub.iss it rewrites the same build's files into the app folder."""

    def __init__(self, app, launcher=LAUNCHER):
        self.app, self.launcher, self.calls = app, launcher, []

    def __call__(self, argv, **_options):
        self.calls.append((list(argv), Path(argv[0]).read_bytes()))
        hooks = self.app / "runtime" / "hooks"
        hooks.mkdir(parents=True, exist_ok=True)
        (hooks / "codex_hook_launcher.exe").write_bytes(self.launcher)
        return subprocess.CompletedProcess(argv, 0)


def _reinstall(state, app, net, setup):
    staged = qu.stage_repair(state, app, opener=net)
    applied = qu.apply_staged(state, app, runner=setup, stop_runtime=None, drain=lambda *_a: "")
    return staged, applied


def _calls(setup):
    """What Setup was started with; the updater also always names its attempt, last."""
    for argv, _package in setup.calls:
        assert re.fullmatch(r"/ARCHHUBDRAIN=%s-\d+-\d+" % re.escape(CURRENT), argv[-1]), argv
    return [(argv[:-1], package) for argv, package in setup.calls]


def _quiet_argv(state, app):
    return [str(state / "updates" / qu.ASSET_NAME), *QUIET, "/LOG=" + str(state / "updates" / "setup.log"),
            "/DIR=" + str(app)]


def test_a_verified_cached_installer_of_the_installed_build_is_rerun_once_with_the_updaters_quiet_flags(tmp_path):
    app, state = _install(tmp_path / "ArchHub"), tmp_path / "state"
    (state / "updates").mkdir(parents=True)
    (state / "updates" / qu.ASSET_NAME).write_bytes(SETUP[CURRENT])  # the retained package of this build
    net, setup = _Net(_routes(asset=False)), _Setup(app)               # no asset online: the cache must serve
    staged, applied = _reinstall(state, app, net, setup)
    assert staged["staged"] and staged["status"] == "staged" and staged["cached"] is True, staged
    assert applied["applied"] is True and applied["build_id"] == CURRENT, applied
    assert _calls(setup) == [(_quiet_argv(state, app), SETUP[CURRENT])]
    assert net.asked == [BASE % CURRENT + "release.json"]
    # The restart's boot confirms it the same way as an update.
    assert qu.staged_update(state, app)["status"] == "awaiting_boot"


def test_a_missing_cache_downloads_that_builds_asset_and_verifies_it_first(tmp_path):
    app, state = _install(tmp_path / "ArchHub"), tmp_path / "state"
    net, setup = _Net(_routes()), _Setup(app)
    staged, applied = _reinstall(state, app, net, setup)
    assert staged["staged"] and staged["cached"] is False and applied["applied"] is True, (staged, applied)
    assert _calls(setup) == [(_quiet_argv(state, app), SETUP[CURRENT])]
    assert net.asked == [BASE % CURRENT + "release.json", BASE % CURRENT + qu.ASSET_NAME]


@pytest.mark.parametrize("case", ["cache-and-download-wrong", "asset-missing", "record-missing", "record-other-build"])
def test_a_wrong_hash_or_missing_asset_refuses_in_plain_words_and_runs_nothing(tmp_path, case):
    app, state = _install(tmp_path / "ArchHub"), tmp_path / "state"
    (state / "updates").mkdir(parents=True)
    (state / "updates" / qu.ASSET_NAME).write_bytes(b"MZ tampered bytes")  # same name, other bytes: never trusted
    routes = {"cache-and-download-wrong": _routes(asset=b"MZ tampered download"),
              "asset-missing": _routes(asset=False),
              "record-missing": {},
              "record-other-build": _routes(record=_record(NEWER, SETUP[CURRENT]))}[case]
    setup = _Setup(app)
    staged, applied = _reinstall(state, app, _Net(routes), setup)
    assert staged["staged"] is False and staged["reason"].startswith("Reinstall refused: "), staged
    cause = {"cache-and-download-wrong": "did not match published SHA-256", "asset-missing": "HTTP 404",
             "record-missing": "could not be read", "record-other-build": "is incomplete"}[case]
    assert cause in staged["reason"], staged
    assert applied.get("applied") is False and setup.calls == []
    assert not list((state / "updates").glob(".download-*")), "no partial download is left behind"


def test_a_newer_release_never_replaces_the_build_being_repaired(tmp_path, monkeypatch):
    monkeypatch.setattr(qu, "_github_token", lambda: "")  # no gh CLI call from a test
    app, state = _install(tmp_path / "ArchHub"), tmp_path / "state"
    newer = {**_routes(NEWER), **_routes()}
    # A newer build is already staged and offered; Reinstall still re-runs the installed one.
    assert qu.stage_if_newer(state, app, opener=_Net({qu.release_feed_url(): {
        "tag_name": "build-" + NEWER, "draft": False, "prerelease": False,
        "body": "BUILD_ID: %s\nBUILT_AT: %s\nSHA256 %s: %s\n" % (NEWER, BUILT[NEWER], qu.ASSET_NAME, _sha(SETUP[NEWER])),
        "assets": [{"name": qu.ASSET_NAME, "size": len(SETUP[NEWER]),
                    "browser_download_url": BASE % NEWER + qu.ASSET_NAME}]}, **newer}))["build_id"] == NEWER
    net, setup = _Net(newer), _Setup(app)
    staged, applied = _reinstall(state, app, net, setup)
    assert staged["build_id"] == CURRENT and applied["applied"] is True and applied["build_id"] == CURRENT
    assert [bytes_ for _argv, bytes_ in setup.calls] == [SETUP[CURRENT]]
    assert not any(NEWER in url for url in net.asked), net.asked


def test_a_reinstall_that_leaves_a_different_hook_launcher_is_a_failure_not_a_success(tmp_path):
    app, state = _install(tmp_path / "ArchHub"), tmp_path / "state"
    staged, applied = _reinstall(state, app, _Net(_routes()), _Setup(app, launcher=b"MZ some other launcher"))
    assert staged["staged"] and applied["applied"] is False and applied["status"] == "failed"
    assert "hook launcher does not match" in applied["reason"]
    # A failed Reinstall changed no build: the next start opens the installed build, not a reconciliation refusal.
    boot = qu.begin_update_boot(state, app)
    assert boot["status"] == "rolled_back" and boot["reason"].startswith("Reinstall failed: "), boot


def test_homes_reinstall_action_stages_the_installed_build_then_takes_the_update_restart(tmp_path, monkeypatch):
    from nodelang import application_update
    app, state = _install(tmp_path / "ArchHub"), tmp_path / "state"
    monkeypatch.setattr(qu, "stage_repair", lambda s, a, cancellation_event=None, _real=qu.stage_repair:
                        _real(s, a, opener=_Net(_routes()), cancellation_event=cancellation_event))
    restarted = threading.Event()
    owner = type("Owner", (), {})()
    owner.application_update = application_update.ApplicationUpdate(state, app, request_restart=restarted.set)
    application_update.application_update_action(owner, {"action": "repair"})
    assert restarted.wait(30), owner.application_update.status()
    assert owner.application_update.confirmed_build == CURRENT
    assert owner.application_update.status()["state"] == "restarting"


def _pwsh7_module_path():
    """The PSModulePath a pwsh 7 parent hands its children (pwsh 7's own module folders first)."""
    pwsh7 = shutil.which("pwsh")
    assert pwsh7, "this court needs PowerShell 7 (pwsh) to reproduce a pwsh 7 parent"
    return subprocess.run([pwsh7, "-NoProfile", "-NonInteractive", "-Command", "$env:PSModulePath"],
                          capture_output=True, text=True, timeout=60, check=True).stdout.strip()


@pytest.fixture(params=["start-menu", "pwsh7-parent"])
def ps_install(tmp_path, request):
    """The worst case: an install whose Python environment is gone entirely (no .venv), its build id still there.
    Started from the Start menu (Windows PowerShell computes its own module path) or from under a pwsh 7 parent
    (ArchHub, or an agent's shell, started from pwsh 7: its module folders are inherited)."""
    app = _install(tmp_path / "ArchHub")
    assert not (app / ".venv").exists()
    net = tmp_path / "net"
    net.mkdir()
    env = {key: value for key, value in os.environ.items() if key.upper() != "PSMODULEPATH"}
    if request.param == "pwsh7-parent":
        env["PSModulePath"] = _pwsh7_module_path()
    # PowerShell's own module cache goes to this temp folder, never the checkout.
    env["LOCALAPPDATA"] = str(net)
    return app, tmp_path / "state", net, tmp_path / "setup-calls.json", env


def _run_ps(app, state, net, calls, env, record):
    """Dot-source the shipped script and replace only its two edges (network, Setup) and the running-app check."""
    (net / "release.json").write_text(json.dumps(record), encoding="utf-8")
    driver = r"""
$ErrorActionPreference = 'Stop'
. '%(script)s'
function Get-RepairUrl([string]$Url, [string]$OutFile = '') {
    $name = Split-Path -Leaf $Url
    $file = Join-Path '%(net)s' $name
    Add-Content -LiteralPath '%(net)s\asked.txt' -Value $Url
    if (-not (Test-Path -LiteralPath $file)) { throw "HTTP 404 $Url" }
    if ($OutFile) { Copy-Item -LiteralPath $file -Destination $OutFile; return }
    Get-Content -LiteralPath $file -Raw
}
function Invoke-RepairSetup([string]$Installer, [string[]]$Arguments) {
    $seen = @{installer = $Installer; arguments = $Arguments; sha = (Get-FileHash -LiteralPath $Installer -Algorithm SHA256).Hash.ToLowerInvariant()}
    Add-Content -LiteralPath '%(calls)s' -Value ($seen | ConvertTo-Json -Compress)
    New-Item -ItemType Directory -Force -Path '%(app)s\runtime\hooks' | Out-Null
    [IO.File]::WriteAllBytes('%(app)s\runtime\hooks\codex_hook_launcher.exe', [Text.Encoding]::ASCII.GetBytes('%(launcher)s'))
    0
}
function Get-RepairBlockers([string]$AppDir) { @() }
try { 'REPAIRED ' + (Repair-ArchHub '%(app)s' '%(state)s') } catch { 'REFUSED ' + $_.Exception.Message; exit 1 }
""" % {"script": SCRIPT, "net": net, "calls": calls, "app": app, "state": state, "launcher": LAUNCHER.decode()}
    done = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", driver],
                          capture_output=True, text=True, timeout=120, env=env)
    seen = [json.loads(line) for line in calls.read_text(encoding="utf-8-sig").splitlines()] if calls.exists() else []
    asked = (net / "asked.txt").read_text(encoding="utf-8-sig").split() if (net / "asked.txt").exists() else []
    return done, seen, asked


@pytest.mark.skipif(PWSH is None, reason="Windows PowerShell is part of every Windows install")
@pytest.mark.parametrize("source", ["cached", "downloaded"])
def test_the_start_menu_repair_runs_with_no_python_and_calls_setup_once_with_the_verified_asset(ps_install, source):
    app, state, net, calls, env = ps_install
    if source == "cached":
        (state / "updates").mkdir(parents=True)
        (state / "updates" / qu.ASSET_NAME).write_bytes(SETUP[CURRENT])
        installer = state / "updates" / qu.ASSET_NAME
    else:
        (net / qu.ASSET_NAME).write_bytes(SETUP[CURRENT])
        installer = state / "updates" / "repair" / qu.ASSET_NAME
    done, seen, asked = _run_ps(app, state, net, calls, env, _record(CURRENT))
    assert done.returncode == 0 and "REPAIRED " + CURRENT in done.stdout, done.stdout + done.stderr
    assert len(seen) == 1 and Path(seen[0]["installer"]) == installer and seen[0]["sha"] == _sha(SETUP[CURRENT])
    assert seen[0]["arguments"] == [*QUIET, '/LOG="%s"' % (state / "updates" / "setup.log"), '/DIR="%s"' % app]
    assert asked == [BASE % CURRENT + "release.json"] + ([] if source == "cached" else [BASE % CURRENT + qu.ASSET_NAME])


@pytest.mark.skipif(PWSH is None, reason="Windows PowerShell is part of every Windows install")
@pytest.mark.parametrize("case", ["wrong-hash", "asset-missing", "other-build"])
def test_the_start_menu_repair_refuses_a_wrong_or_missing_asset_and_never_calls_setup(ps_install, case):
    app, state, net, calls, env = ps_install
    (state / "updates").mkdir(parents=True)
    (state / "updates" / qu.ASSET_NAME).write_bytes(b"MZ tampered bytes")
    if case == "wrong-hash":
        (net / qu.ASSET_NAME).write_bytes(b"MZ tampered download")
    record = _record(NEWER, SETUP[CURRENT]) if case == "other-build" else _record(CURRENT)
    done, seen, _asked = _run_ps(app, state, net, calls, env, record)
    assert done.returncode != 0 and seen == [], done.stdout + done.stderr
    cause = {"wrong-hash": "does not match its release SHA-256", "asset-missing": "404",
             "other-build": "is incomplete"}[case]
    assert "REFUSED Reinstall refused: " in done.stdout and cause in done.stdout, done.stdout
    assert not (state / "updates" / "repair" / (qu.ASSET_NAME + ".part")).exists()


class _UpdateOwner:
    """The desktop's ApplicationUpdate as the route sees it; records each Reinstall the route asks for."""

    def __init__(self):
        self.repairs, self.state = 0, "idle"

    def status(self):
        return {"ok": True, "current_build": CURRENT, "state": self.state, "available_build": None,
                "detail": "Verifying this build's installer to reinstall ArchHub." if self.repairs else "Up to date.",
                "restart_supported": True, "updated_from": None, "updated_to": None}

    def repair(self):
        self.repairs += 1
        self.state = "checking"
        return self.status()


def test_homes_reinstall_button_on_the_built_studio_calls_the_repair_and_an_agent_call_is_refused(tmp_path, monkeypatch):
    """The compiled Studio in headless Chromium on a temp profile (B9d's rig): the broken-install card offers
    Reinstall ArchHub and his click reaches the repair entry once. The same route without the browser session and
    CSRF pair (any agent's direct call) is refused and repairs nothing."""
    import tempfile
    import winreg
    sys.path.insert(0, str(APP / "02.TESTS" / "tests"))
    from test_task_session_roundtrip import _isolate, _post, _Studio
    from nodelang import hook_health
    from nodelang.nograph_server import NoGraphServer
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.run(["node", "--max-old-space-size=512", "03.TOOLS/packaging/compile_studio.cjs"], cwd=APP, check=True,
                   capture_output=True, timeout=180, creationflags=flags)
    cache = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "") or subprocess.check_output(
        ["node", "-p", "require('node:path').join(require('node:os').userInfo().homedir,'AppData/Local/ms-playwright')"],
        text=True, creationflags=flags).strip()
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Volatile Environment") as key:
        short = Path(winreg.QueryValueEx(key, "LOCALAPPDATA")[0]) / "Temp"
    _isolate(monkeypatch, tmp_path / "desk")
    browser_temp = tempfile.mkdtemp(prefix="ah-ri-", dir=short)
    monkeypatch.setattr(NoGraphServer, "_probe_hosts", staticmethod(lambda: []))
    state = tmp_path / "desk" / "LOCALAPPDATA" / "ArchHub"
    (state / "hooks").mkdir(parents=True)
    (state / "hooks" / hook_health.HEALTH_FILE).write_text(json.dumps(
        {"failing": True, "cause": "the hook decision is missing (C:/x/hook_decision.py)", "at": 1,
         "fix": hook_health.REPAIR, "seen": False, "vendor": "codex"}), encoding="utf-8")
    server = NoGraphServer(state).start()
    server.application_update = owner = _UpdateOwner()
    client = _Studio(server)
    try:
        # An agent's call: no browser session, no CSRF token.
        status, body = _post(client.connection, "/api/universal/application-update", {"action": "repair"},
                             {"Content-Type": "application/json"})
        assert status == 403 and body["ok"] is False and owner.repairs == 0, body
        done = subprocess.run(["node", "02.TESTS/tests_js/reinstall_notice_live.cjs"], cwd=APP, capture_output=True,
                              text=True, encoding="utf-8", timeout=300, creationflags=flags,
                              input=json.dumps({"url": server.public_url, "cookie": server._cookie_token,
                                                "browserCache": cache,
                                                "shots": os.environ.get("ARCHHUB_REINSTALL_SHOT", "")}),
                              env={**os.environ, "TEMP": browser_temp, "TMP": browser_temp})
        assert done.returncode == 0 and "REINSTALL OK" in done.stdout, done.stdout + done.stderr
        assert owner.repairs == 1
    finally:
        client.close()
        server.close()
        shutil.rmtree(browser_temp, ignore_errors=True)
