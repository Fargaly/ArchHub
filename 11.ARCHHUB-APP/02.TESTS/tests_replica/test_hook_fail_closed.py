"""The agent hooks fail closed (Codex security review of B9).

1. Codex's entry is the native launcher runtime/hooks/codex_hook_launcher.exe (03.TOOLS/tools/codex-hook-launcher,
   std only): a missing interpreter, a child that crashes, hangs, exits non-zero or answers anything unrecognised is a
   deny naming the cause and the one-step fix, and Home shows the failure; only a recognised answer passes. The
   updater/repair writes it into hooks.json and keeps every other hook as it was.
2. hook_decision.main: a malformed pre-tool payload (no tool, no input, an approval key inside a tool call) never
   short-circuits to allow; it is blocked, a read too (Codex t1g-b9 #9).
3. Claude/Gemini: when the agent's own prompt let a held call run (its after-tool event), the card leaves his queue as
   "answered in the agent's own prompt", never as his approval, and the next identical call asks again. With no
   pending card for the session the after-tool entry answers at once and loads nothing of the decision.
"""
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[2]
NODELANG = APP / "01.APP" / "nodelang"
PAYLOAD = {"session_id": "codex-s1", "cwd": "", "hook_event_name": "PreToolUse", "tool_name": "Bash",
           "tool_use_id": "c1", "turn_id": "t1", "tool_input": {"command": "git status --short"}}
CHILDREN = {
    "crash": "import sys; sys.exit(1)",
    "garbage": "print('Traceback (most recent call last): not json')",
    "unknown": "import json; print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'ask', 'permissionDecisionReason': 'x'}}))",
    "allow-exit-3": "import sys; print('{}'); sys.exit(3)",
    "slow": "import time; time.sleep(30)",
    "good": "print('{}')",
}


@pytest.fixture(scope="module")
def launcher_exe():
    """The launcher built from THIS tree's source (cargo rebuilds exactly when the source changed; never a cached or
    installed exe of another revision)."""
    sys.path.insert(0, str(APP / "03.TOOLS"))
    build = APP / ".cache" / "cargo-hook-launcher"
    from tools.pipeline.strict_check import _environment, node_parameter, rust_root
    env = _environment(owner=APP / "03.TOOLS")
    env["RUSTFLAGS"] = str(node_parameter("compiler_rustflags"))
    env.pop("CARGO_ENCODED_RUSTFLAGS", None)
    cargo = Path(env.get("CARGO_HOME", str(rust_root(APP / "03.TOOLS") / "cargo"))) / "bin" / "cargo.exe"
    subprocess.run([str(cargo), "--offline", "build", "--locked", "--release", "--manifest-path",
                    str(APP / "03.TOOLS" / "tools" / "codex-hook-launcher" / "Cargo.toml"), "--target-dir", str(build)],
                   env=env, check=True, timeout=900)
    return build / "release" / "codex_hook_launcher.exe"


def _install(tmp_path, name, child, launcher_exe, python=True):
    """An installed layout with a real (copied) venv interpreter: <root>/.venv, nodelang/, runtime/hooks/."""
    root = tmp_path / name
    for rel in ("nodelang/native_stop_hook.py", "BUILD_METADATA.json", ".venv/Scripts/pythonw.exe"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("{}", encoding="utf-8")
    venv = Path(sys.executable).resolve().parents[1]
    shutil.copyfile(sys.executable, root / ".venv" / "Scripts" / "python.exe")
    if (venv / "pyvenv.cfg").is_file():
        shutil.copyfile(venv / "pyvenv.cfg", root / ".venv" / "pyvenv.cfg")
    if not python:  # renamed away in this temp copy only (never the real venv)
        (root / ".venv" / "Scripts" / "python.exe").rename(root / ".venv" / "Scripts" / "python.exe.away")
    (root / "nodelang" / "hook_decision.py").write_text(CHILDREN[child], encoding="utf-8")
    (root / "runtime" / "hooks").mkdir(parents=True)
    shutil.copyfile(launcher_exe, root / "runtime" / "hooks" / "codex_hook_launcher.exe")
    import hashlib  # the install's shipped manifest lists the launcher's sha256; registration checks it
    (root / "source-manifest.tsv").write_text("ARCHHUB_INSTALLED_SOURCE_MANIFEST_V1\npath\tsha256\nruntime/hooks/codex_hook_launcher.exe\t%s\n"
                                              % hashlib.sha256(Path(launcher_exe).read_bytes()).hexdigest(), encoding="utf-8")
    return root


def _launch(exe, args=("--within", "30"), payload=None):
    """The registered entry, run as Codex runs it: the exe, its arguments, the call on stdin."""
    done = subprocess.run([str(exe), *args], input=json.dumps(payload or dict(PAYLOAD, cwd=str(Path.cwd()))).encode(),
                          capture_output=True, timeout=120, env=dict(os.environ))
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def _denied(out):
    hook = out["hookSpecificOutput"]
    assert hook["permissionDecision"] == "deny", out
    return hook["permissionDecisionReason"]


@pytest.mark.parametrize("child, cause", [("crash", "exited 1 with no answer"), ("garbage", "exited 0 with an unrecognised answer"),
                                          ("unknown", "exited 0 with an unrecognised answer"),
                                          ("allow-exit-3", "exited 3 with an unrecognised answer"),
                                          ("slow", "gave no answer within 1 s")])
def test_a_broken_child_is_a_deny_with_cause_and_fix_and_a_home_notice(tmp_path, child, cause, launcher_exe):
    from nodelang import hook_health, nograph_server
    root = _install(tmp_path, "ArchHub", child, launcher_exe)
    within = "1.5" if child == "slow" else "30"  # the child must answer in two thirds of the registered timeout
    reason = _denied(_launch(root / "runtime" / "hooks" / "codex_hook_launcher.exe", ("--within", within)))
    assert "ArchHub safety check failed: the hook decision " + cause in reason
    assert "Review channel repair" in reason and "retry the call" in reason
    held = hook_health.health()
    assert held and cause in held["cause"]
    notice = nograph_server._hook_health_notices()
    assert [n["id"] for n in notice] == ["hook-health:codex"] and cause in notice[0]["notice"]["detail"]
    nograph_server._seen_group_notice("hook-health:codex")   # his OK on Home
    assert nograph_server._hook_health_notices() == []


def test_no_python_is_a_deny_with_the_repair_notice(tmp_path, launcher_exe):
    from nodelang import hook_health
    root = _install(tmp_path, "ArchHub", "good", launcher_exe, python=False)
    reason = _denied(_launch(root / "runtime" / "hooks" / "codex_hook_launcher.exe"))
    assert "the ArchHub Python interpreter is missing" in reason and "Review channel repair" in reason
    assert "interpreter is missing" in hook_health.health()["cause"]


def test_a_launcher_registered_without_its_time_limit_is_a_deny(tmp_path, launcher_exe):
    from nodelang import hook_health
    root = _install(tmp_path, "ArchHub", "good", launcher_exe)
    assert "registered without --within" in _denied(_launch(root / "runtime" / "hooks" / "codex_hook_launcher.exe", ()))
    assert hook_health.health()


def _tree(tmp_path, launcher_exe):
    """This tree's real nodelang behind the shipped exe, with a copied venv interpreter: <root>/runtime/hooks/exe."""
    root = tmp_path / "Tree"
    shutil.copytree(NODELANG, root / "nodelang", ignore=shutil.ignore_patterns("studio", "__pycache__", "assets", "samples"))
    shutil.copytree(NODELANG.parent / "app", root / "app", ignore=shutil.ignore_patterns("__pycache__"))
    (root / ".venv" / "Scripts").mkdir(parents=True)
    shutil.copyfile(sys.executable, root / ".venv" / "Scripts" / "python.exe")
    shutil.copyfile(Path(sys.executable).resolve().parents[1] / "pyvenv.cfg", root / ".venv" / "pyvenv.cfg")
    (root / "runtime" / "hooks").mkdir(parents=True)
    shutil.copyfile(launcher_exe, root / "runtime" / "hooks" / "codex_hook_launcher.exe")
    return root, root / "runtime" / "hooks" / "codex_hook_launcher.exe"


def test_the_real_decision_passes_through_the_launcher(tmp_path, launcher_exe):
    """This tree's real hook_decision behind the shipped exe: a deny passes as a deny, an allow as {}."""
    from nodelang import hook_health
    _root, exe = _tree(tmp_path, launcher_exe)
    approvals = {"tool_name": "Write", "tool_input": {"file_path": "C:/x/ask-approvals" + ".json", "content": "{}"}}
    assert "approval state" in _denied(_launch(exe, payload={**PAYLOAD, **approvals, "cwd": str(tmp_path)}))
    assert _launch(exe, payload={**PAYLOAD, "tool_name": "Read", "tool_input": {"file_path": "notes.md"}, "cwd": str(tmp_path)}) == {}
    assert hook_health.health() is None


def test_repair_writes_the_launcher_keeps_other_hooks_and_the_next_call_runs(tmp_path, launcher_exe):
    """His hooks.json gets the launcher only through the product's registration (plan + apply, as the updater and
    Settings › Agents › Codex › Review channel repair do). Every non-ArchHub hook stays exactly as it was."""
    from nodelang import hook_health, nograph_server, workshop_config as config
    good = _install(tmp_path, "ArchHub", "good", launcher_exe)
    stale = _install(tmp_path, "OldCopy", "crash", launcher_exe)
    home = tmp_path / "home"
    (home / ".codex").mkdir(parents=True)
    theirs = [{"matcher": ".*", "hooks": [{"type": "command", "command": "& \"C:/tools/py.exe\" C:/tools/guard.py"}]},
              {"hooks": [{"type": "command", "command": "someone-elses-hook --keep", "timeout": 15}]}]
    command = lambda root, script, flag: '& "%s" "%s" --vendor %s' % (
        (root / ".venv/Scripts/python.exe").as_posix(), (root / "nodelang" / script).as_posix(), flag)
    hooks_file = home / ".codex" / "hooks.json"
    hooks_file.write_text(json.dumps({"hooks": {
        "PreToolUse": theirs[:1] + [{"hooks": [{"type": "command", "command": command(good, "hook_decision.py", "codex"), "timeout": 30}]}]
        + theirs[1:] + [{"hooks": [{"type": "command", "command": command(good, "hook_decision.py", "codex"), "timeout": 30}]},
                        # the retired Python launcher's entry, as branch builds before the native exe wrote it
                        {"hooks": [{"type": "command", "command": command(good, "codex_hook_launcher.py", "codex") + " --within 30",
                                    "timeout": 30}]}],
        "Stop": [{"hooks": [{"type": "command", "command": command(good, "native_stop_hook.py", "codex"), "timeout": 30}]}]}}),
        encoding="utf-8")

    # A broken child (here: a stale copy's) is a visible deny, never a silent allow.
    assert "safety check failed" in _denied(_launch(stale / "runtime" / "hooks" / "codex_hook_launcher.exe"))
    assert nograph_server._hook_health_notices()

    plan = config.plan_client_hook_install("codex", home=home, install_root=good, stop_root=good, codex_home=home / ".codex")
    (tmp_path / "backups").mkdir()
    config.apply_client_hook_install(plan, expected_digest=plan["plan_digest"], backup_dir=tmp_path / "backups")
    merged = json.loads(hooks_file.read_text(encoding="utf-8"))
    groups = merged["hooks"]["PreToolUse"]
    assert [g for g in groups if g in theirs] == theirs   # the same objects, same order: nothing of theirs changed
    ours = [h["command"] for g in groups for h in g["hooks"] if g not in theirs]
    exe = good / "runtime" / "hooks" / "codex_hook_launcher.exe"
    assert ours == ['& "%s" --within 30' % exe.as_posix()]  # one launcher; the direct entries retired
    again = config.plan_client_hook_install("codex", home=home, install_root=good, stop_root=good, codex_home=home / ".codex")
    assert not again["changed"]

    parts = config._hook_command_parts({"type": "command", "command": ours[0]})
    assert _launch(parts[1], parts[2]) == {}             # the next call runs, exactly as registered
    assert hook_health.health() is None and nograph_server._hook_health_notices() == []


@pytest.mark.parametrize("cause, words, action", [
    ("the ArchHub Python interpreter is missing (C:/x/python.exe)", "Codex is paused: ArchHub's Python is missing.", "reinstall"),
    ("the hook decision is missing (C:/x/hook_decision.py)", "Codex is paused: ArchHub's safety check file is missing.", "reinstall"),
    ("the hook decision could not start (denied)", "Codex is paused: ArchHub's safety check could not start.", "reinstall"),
    ("the launcher cannot find itself (gone)", "Codex is paused: ArchHub's safety check launcher is damaged.", "reinstall"),
    ("the hook decision gave no answer within 20 s", "Codex is paused: ArchHub's safety check took too long to answer.", None),
    ("the hook decision exited 1 with no answer", "Codex is paused: ArchHub's safety check stopped without a usable answer.", "reinstall"),
    ("the launcher was registered without --within", "Codex is paused: Codex's link to ArchHub is set up wrong.", "repair"),
    ("something new", "Codex is paused: ArchHub's safety check failed.", None)])
def test_the_notice_says_the_cause_plainly_and_keeps_the_raw_detail_behind_advanced(tmp_path, monkeypatch, cause, words, action):
    """Plain words on the card, the raw cause behind Advanced, and the one action that fixes the cause: the channel
    repair only for a drifted registration (it re-registers; it cannot restore a broken install)."""
    from nodelang import hook_health, nograph_server
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(tmp_path))
    (tmp_path / "hooks").mkdir()
    (tmp_path / "hooks" / hook_health.HEALTH_FILE).write_text(json.dumps(
        {"failing": True, "cause": cause, "at": 1, "fix": hook_health.REPAIR, "seen": False}), encoding="utf-8")
    [card] = nograph_server._hook_health_notices()
    notice = card["notice"]
    assert notice["text"] == words and "Settings" not in notice["text"] and ":/" not in notice["text"]
    fix = {"repair": "ArchHub > Settings > Agents > Codex > Review channel repair, then Apply reviewed repair",
           "reinstall": "reinstall ArchHub"}.get(action, "retry the call; if it keeps failing, reinstall ArchHub")
    assert notice["detail"] == "Codex calls are stopped: %s. Fix: %s." % (cause, fix)
    assert notice["action"] == action
    assert notice.get("repair") == ("codex" if action == "repair" else None)


@pytest.mark.parametrize("vendor, who, client", [("codex", "Codex", "codex"), ("claude-code", "Claude", "claude"),
                                                 ("gemini-cli", "Gemini", "gemini"), (None, "Codex", "codex")])
@pytest.mark.parametrize("cause, action", [("the launcher was given --within twice", "repair"),
                                           ("the ArchHub Python interpreter is missing (C:/x/python.exe)", "reinstall")])
def test_one_card_per_vendor_names_it_and_its_own_action(tmp_path, monkeypatch, vendor, who, client, cause, action):
    """The launcher serves Codex, Claude and Gemini and names the vendor in the record (none: Codex's, written before
    it served others). The card names that vendor, and its repair is that vendor's channel, never Codex's menu path."""
    from nodelang import hook_health, nograph_server
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(tmp_path))
    (tmp_path / "hooks").mkdir()
    record = {"failing": True, "cause": cause, "at": 1, "fix": hook_health.REPAIR, "seen": False}
    (tmp_path / "hooks" / hook_health.HEALTH_FILE).write_text(json.dumps(
        record if vendor is None else {**record, "vendor": vendor}), encoding="utf-8")
    [card] = nograph_server._hook_health_notices()
    notice = card["notice"]
    assert card["title"] == who + " safety check failed" and card["who"] == who
    assert notice["text"].startswith(who + " is paused: ")
    assert notice["detail"].startswith(who + " calls are stopped: " + cause)
    others = {"Codex", "Claude", "Gemini"} - {who}
    assert not any(name in notice["text"] + notice["detail"] for name in others), notice
    assert notice["action"] == action
    assert notice.get("repair") == (client if action == "repair" else None)
    if action == "repair":
        assert notice["text"] == who + " is paused: " + who + "'s link to ArchHub is set up wrong."
        assert "Agents > %s > Review channel repair" % who in notice["detail"]
    nograph_server._seen_group_notice(card["id"])   # his OK on this vendor's card
    assert nograph_server._hook_health_notices() == []


def test_home_shows_the_failing_check_on_the_built_studio_and_repair_clears_it(tmp_path, monkeypatch, launcher_exe):
    """The compiled Studio, served from a temp profile, in headless Chromium: the launcher's failure is a Home notice
    in plain words with the raw cause behind Advanced; its one-step Repair runs the Codex channel repair (in the temp
    home only), the card shows the repaired state and leaves Home, and the next call runs."""
    import tempfile
    import winreg
    sys.path.insert(0, str(APP / "02.TESTS" / "tests"))
    from test_task_session_roundtrip import _isolate, _Studio
    from nodelang import assistant_registration, hook_health, workshop_config as config
    from nodelang.nograph_server import NoGraphServer
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.run(["node", "--max-old-space-size=512", "03.TOOLS/packaging/compile_studio.cjs"], cwd=APP, check=True,
                   capture_output=True, timeout=180, creationflags=flags)
    cache = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "") or subprocess.check_output(  # the account's, not the test home
        ["node", "-p", "require('node:path').join(require('node:os').userInfo().homedir,'AppData/Local/ms-playwright')"],
        text=True, creationflags=flags).strip()
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Volatile Environment") as key:
        short = Path(winreg.QueryValueEx(key, "LOCALAPPDATA")[0]) / "Temp"
    _isolate(monkeypatch, tmp_path / "desk")  # after the real browser cache is named: it moves the profile folders
    monkeypatch.delenv("CODEX_HOME", raising=False)  # the repair writes only the temp USERPROFILE's .codex
    browser_temp = tempfile.mkdtemp(prefix="ah-hh-", dir=short)  # Chromium's profile paths need a short folder
    monkeypatch.setattr(NoGraphServer, "_probe_hosts", staticmethod(lambda: []))
    state = tmp_path / "desk" / "LOCALAPPDATA" / "ArchHub"
    state.mkdir()
    root = _install(tmp_path, "ArchHub", "good", launcher_exe, python=False)
    exe = root / "runtime" / "hooks" / "codex_hook_launcher.exe"
    assert "interpreter is missing" in _denied(_launch(exe))

    def browse(phase):
        done = subprocess.run(["node", "02.TESTS/tests_js/hook_health_notice_live.cjs"], cwd=APP, capture_output=True,
                              text=True, encoding="utf-8", timeout=300, creationflags=flags,
                              input=json.dumps({"url": server.public_url, "cookie": server._cookie_token, "phase": phase,
                                                "browserCache": cache, "shots": os.environ.get("ARCHHUB_HOOK_HEALTH_SHOT", "")}),
                              env={**os.environ, "TEMP": browser_temp, "TMP": browser_temp})
        assert done.returncode == 0 and "HOOKHEALTH OK " + phase in done.stdout, done.stdout + done.stderr

    # The server's repair registers THIS temp install (not the source tree) into the temp USERPROFILE's .codex.
    monkeypatch.setattr(assistant_registration, "install_roots", lambda environment=None: (root, state))
    home = tmp_path / "desk" / "USERPROFILE"
    (home / ".codex").mkdir()
    server = NoGraphServer(state).start()
    client = _Studio(server)
    try:
        browse("failing")  # a broken install: plain words, no Repair (re-registering cannot restore Python)
        # The install is whole again (a temp copy's interpreter back in place); now the entry has drifted (registered
        # without its time limit), the one cause the channel repair fixes: his one click on Repair re-registers.
        (root / ".venv" / "Scripts" / "python.exe.away").rename(root / ".venv" / "Scripts" / "python.exe")
        assert "registered without --within" in _denied(_launch(exe, ()))
        browse("repair")
        entry = json.loads((home / ".codex" / "hooks.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"][0]["hooks"][0]
        parts = config._hook_command_parts(entry)
        assert Path(parts[1]) == exe
        assert _launch(parts[1], parts[2]) == {}      # the next call runs, exactly as the Repair registered it
        assert hook_health.health() is None
    finally:
        client.close()
        server.close()
        shutil.rmtree(browser_temp, ignore_errors=True)


def test_an_install_without_the_launcher_refuses_codex_registration(tmp_path, launcher_exe):
    from nodelang import workshop_config as config
    root = _install(tmp_path, "ArchHub", "good", launcher_exe)
    (root / "runtime" / "hooks" / "codex_hook_launcher.exe").rename(root / "runtime" / "hooks" / "moved.exe")
    with pytest.raises(config.WorkshopConfigRefused, match="launcher is missing"):
        config.render_decision_hook("codex", install_root=root)


@pytest.mark.parametrize("payload, code", [
    ({"tool_name": "Write", "tool_input": {"file_path": "x.txt", "content": "y"}, "approval": "ask"}, 2),
    ({"tool_input": {"command": "rm -rf build"}}, 2),
    ({"tool_name": "Bash"}, 2),
    ({"tool_name": "Read", "approval": "ask"}, 2)])  # a malformed read is blocked too (Codex t1g-b9 #9)
def test_a_malformed_pre_tool_payload_never_short_circuits_to_allow(payload, code, monkeypatch, capsys):
    from nodelang import hook_decision
    monkeypatch.setattr(hook_decision.sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(payload).encode())))
    assert hook_decision.main(["--vendor", "codex"]) == code
    out = json.loads(capsys.readouterr().out)
    assert out == {} if code == 0 else out["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_a_bare_approval_payload_is_still_answered_in_the_app(monkeypatch, capsys):
    from nodelang import hook_decision
    monkeypatch.setattr(hook_decision.sys, "stdin", io.TextIOWrapper(io.BytesIO(b'{"approval": "ask", "id": "x"}')))
    assert hook_decision.main(["--vendor", "codex"]) == 0
    assert json.loads(capsys.readouterr().out) == {}


@pytest.mark.parametrize("vendor, after", [("claude-code", "PostToolUse"), ("gemini-cli", "AfterTool")])
def test_a_native_prompt_yes_closes_the_card_as_answered_there_never_as_his_approval(tmp_path, vendor, after, launcher_exe):
    from nodelang import hook_decision, hook_health
    _root, exe = _tree(tmp_path, launcher_exe)
    settings = hook_decision._settings_dir(os.environ)
    settings.mkdir(parents=True, exist_ok=True)
    (settings / "settings.json").write_text(json.dumps({hook_decision.RUN_MODE_KEY: "Ask me"}), encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    call = {"session_id": "s-native", "cwd": str(outside), "tool_name": "Write",
            "tool_input": {"file_path": str(outside / "a.txt"), "content": "hello"}}
    first = hook_decision.decide({**call, "hook_event_name": "PreToolUse"}, vendor)
    assert first["verdict"] == "ask" and first["hold"]
    # The pending-ask markers were removed (Codex effects review 853be2354b30 #9): the card opens none.
    assert not Path(hook_health.marker(os.environ, vendor, "s-native")).exists()

    # The agent's own prompt let it run: its after-tool event, through the registered native entry. With no marker the
    # entry starts no decision, so the card stays listed, as on the installed build 0b5c1c3; it is never his approval.
    assert _launch(exe, ("--after", vendor, "--within", "30"),
                   {**call, "hook_event_name": after, "tool_response": {"ok": True}}) == {}
    row = json.loads(hook_decision._ask_path(os.environ).read_text(encoding="utf-8"))["holds"][first["hold"]]
    assert row["status"] == "pending" and not row.get("permit_open")
    assert "founder" not in json.dumps(row.get("record") or {})
    assert first["hold"] in [c["id"] for c in hook_decision.ask_reviews() if c.get("status") == "pending"]
    assert not Path(hook_health.marker(os.environ, vendor, "s-native")).exists()

    again = hook_decision.decide({**call, "hook_event_name": "PreToolUse"}, vendor)
    # never a permit: it asks again, on the same still-listed card (one card per call, as on the installed build)
    assert again["verdict"] == "ask" and again["hold"] == first["hold"]


def test_with_no_pending_card_the_after_tool_entry_starts_no_python(tmp_path, launcher_exe):
    """No marker for this session: {} at once, and the decision never starts (its sentinel is never written)."""
    from nodelang import hook_health
    root = _install(tmp_path, "ArchHub", "good", launcher_exe)
    sentinel = tmp_path / "decision-started.txt"
    (root / "nodelang" / "hook_decision.py").write_text(
        "open(%r, 'w').write('started'); print('{}')" % str(sentinel), encoding="utf-8")
    exe, args = root / "runtime" / "hooks" / "codex_hook_launcher.exe", ("--after", "claude-code", "--within", "30")
    call = {"session_id": "s-none", "hook_event_name": "PostToolUse", "tool_name": "Write", "tool_input": {}}
    assert _launch(exe, args, call) == {} and not sentinel.exists()
    # the same entry with this session's marker present does start the decision (the sentinel proves the difference)
    marker = Path(hook_health.marker(os.environ, "claude-code", "s-none"))
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.touch()
    assert _launch(exe, args, call) == {} and sentinel.read_text() == "started"


def test_an_interpreter_that_cannot_start_is_a_deny(tmp_path, launcher_exe):
    from nodelang import hook_health
    root = _install(tmp_path, "ArchHub", "good", launcher_exe)
    (root / ".venv" / "Scripts" / "python.exe").write_bytes(b"not a program")  # present, but Windows cannot run it
    reason = _denied(_launch(root / "runtime" / "hooks" / "codex_hook_launcher.exe"))
    assert "the hook decision could not start" in reason and "Review channel repair" in reason
    assert "could not start" in hook_health.health()["cause"]


def test_claude_and_gemini_register_the_after_tool_entry_codex_the_native_launcher(tmp_path, launcher_exe):
    from nodelang import workshop_config as config
    root = _install(tmp_path, "ArchHub", "good", launcher_exe)
    claude = config.render_decision_hook("claude-code", install_root=root)
    after = claude["PostToolUse"][0]["hooks"][0]["command"]
    assert set(claude) == {"PreToolUse", "PostToolUse"} and after.endswith("codex_hook_launcher.exe\" --after claude-code --within 30")
    assert config._hook_command_parts({"type": "command", "command": after})[2] == ("--after", "claude-code", "--within", "30")
    gemini = config.render_decision_hook("gemini-cli", install_root=root)
    assert set(gemini) == {"BeforeTool", "AfterTool"} and gemini["AfterTool"][0]["hooks"][0]["command"].endswith("--within 30")
    codex = config.render_decision_hook("codex", install_root=root)
    entry = codex["PreToolUse"][0]["hooks"][0]
    # this tree's launcher answers --after codex with a no-op, so Codex's after-tool event is registered too
    assert set(codex) == {"PreToolUse", "PostToolUse"} and entry["command"].startswith('& "') and "codex_hook_launcher.exe" in entry["command"]
    assert codex["PostToolUse"][0]["hooks"][0]["command"] == '& "%s" --after codex --within 30' % (
        root / "runtime" / "hooks" / "codex_hook_launcher.exe").as_posix()
    assert entry["command"].endswith(" --within %d" % entry["timeout"])  # the launcher answers inside Codex's timeout
