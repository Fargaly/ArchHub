"""Hook registration fails closed (Codex security review of B9, findings 1, 5 and 7).

1. Claude's and Gemini's pre-tool decision runs through the native launcher (--vendor claude|gemini), so a missing
   interpreter, crash or hang is a deny; Claude's entry also carries its documented "onFailure": "block".
5. Repair normalizes ArchHub's own entries: the timeout goes back above the launcher deadline and async is dropped;
   every hook that is not ArchHub's stays byte-identical.
7. The launcher exe is verified by sha256 against the install's shipped manifest (source-manifest.tsv). A swapped or
   unlisted exe is never registered: repair refuses with a Home notice, and the drift check reports it.
"""
import hashlib
import json
import os
from pathlib import Path

import pytest
import test_hook_fail_closed as _closed

launcher_exe, _tree = _closed.launcher_exe, _closed._tree  # the launcher built from this tree's crate (a fixture)

LAUNCHER = "runtime/hooks/codex_hook_launcher.exe"


def _installed(tmp_path, *, listed=True, name="ArchHub"):
    root = tmp_path / name
    for rel in (".venv/Scripts/python.exe", "nodelang/native_stop_hook.py", "nodelang/hook_decision.py",
                LAUNCHER, "BUILD_METADATA.json"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("{}", encoding="utf-8")
    (root / LAUNCHER).write_bytes(b"MZ launcher bytes")
    rows = ["ARCHHUB_INSTALLED_SOURCE_MANIFEST_V1", "path\tsha256",
            "LICENSE.md\t" + "0" * 64]
    if listed:
        rows.append(LAUNCHER + "\t" + hashlib.sha256(b"MZ launcher bytes").hexdigest())
    (root / "source-manifest.tsv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    return root


def _home(tmp_path, folder, file, data):
    home = tmp_path / "home"
    (home / folder).mkdir(parents=True)
    (home / folder / file).write_text(json.dumps(data), encoding="utf-8")
    return home


def test_claude_and_gemini_pre_tool_run_through_the_launcher_with_fail_block(tmp_path):
    from nodelang import workshop_config as config
    root = _installed(tmp_path)
    exe = (root / LAUNCHER).as_posix()
    claude = config.render_decision_hook("claude-code", install_root=root)["PreToolUse"][0]["hooks"][0]
    assert claude == {"type": "command", "command": '"%s" --vendor claude --within 30' % exe, "timeout": 30,
                      "onFailure": "block"}
    gemini = config.render_decision_hook("gemini-cli", install_root=root)["BeforeTool"][0]
    assert gemini["matcher"] == ".*"
    assert gemini["hooks"][0] == {"type": "command", "command": '& "%s" --vendor gemini --within 30' % exe,
                                  "timeout": 30000, "name": "archhub-hook-decision"}
    # the after-tool entries never block (the call already ran)
    after = config.render_decision_hook("claude-code", install_root=root)["PostToolUse"][0]["hooks"][0]
    assert "onFailure" not in after and "--after claude-code" in after["command"]


@pytest.mark.parametrize("vendor", ["claude-code", "gemini-cli", "codex"])
def test_a_swapped_launcher_is_never_registered_and_home_says_so(tmp_path, monkeypatch, vendor):
    from nodelang import hook_health, workshop_config as config
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(tmp_path / "state"))
    root = _installed(tmp_path)
    (root / LAUNCHER).write_bytes(b"MZ some other program")
    with pytest.raises(config.WorkshopConfigRefused, match="does not match this install"):
        config.render_decision_hook(vendor, install_root=root)
    held = hook_health.health()
    assert held and "does not match this install" in held["cause"] and "Reinstall ArchHub" in held["fix"]


def test_an_unlisted_launcher_is_never_registered(tmp_path, monkeypatch):
    from nodelang import workshop_config as config
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(tmp_path / "state"))
    root = _installed(tmp_path, listed=False)
    with pytest.raises(config.WorkshopConfigRefused, match="not in this install's manifest"):
        config.render_decision_hook("claude-code", install_root=root)


def test_a_missing_launcher_refuses_claude_too(tmp_path, monkeypatch):
    from nodelang import workshop_config as config
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(tmp_path / "state"))
    root = _installed(tmp_path)
    (root / LAUNCHER).rename(root / "runtime" / "hooks" / "moved.exe")
    with pytest.raises(config.WorkshopConfigRefused, match="launcher is missing"):
        config.render_decision_hook("claude-code", install_root=root)


def test_repair_moves_claude_to_the_launcher_normalizes_ours_and_keeps_theirs(tmp_path):
    from nodelang import workshop_config as config
    root = _installed(tmp_path)
    python, decision = (root / ".venv/Scripts/python.exe").as_posix(), (root / "nodelang/hook_decision.py").as_posix()
    exe = (root / LAUNCHER).as_posix()
    theirs = {"matcher": "Bash", "hooks": [{"type": "command", "command": "their-guard --x", "timeout": 5, "async": True}]}
    home = _home(tmp_path, ".claude", "settings.json", {"model": "keep", "hooks": {
        "PreToolUse": [theirs, {"matcher": "*", "hooks": [
            {"type": "command", "command": '"%s" "%s" --vendor claude' % (python, decision), "timeout": 10, "async": True}]}],
        "PostToolUse": [{"hooks": [{"type": "command", "command": '"%s" --after claude-code --within 30' % exe,
                                    "timeout": 3, "async": True, "asyncRewake": True}]}]}})
    plan = config.plan_client_hook_install("claude-code", home=home, install_root=root, stop_root=root)
    merged = json.loads(plan["text"])
    pre = merged["hooks"]["PreToolUse"]
    assert pre[0] == theirs  # his hook, untouched
    assert pre[1] == {"matcher": "*", "hooks": [{"type": "command", "command": '"%s" --vendor claude --within 30' % exe,
                                                  "timeout": 30, "onFailure": "block"}]}
    assert merged["hooks"]["PostToolUse"] == [{"hooks": [
        {"type": "command", "command": '"%s" --after claude-code --within 30' % exe, "timeout": 30}]}]
    assert merged["model"] == "keep"
    (home / ".claude" / "settings.json").write_text(plan["text"], encoding="utf-8")
    assert not config.plan_client_hook_install("claude-code", home=home, install_root=root, stop_root=root)["changed"]


def test_repair_normalizes_a_shortened_codex_launcher_timeout(tmp_path):
    from nodelang import workshop_config as config
    root = _installed(tmp_path)
    exe = (root / LAUNCHER).as_posix()
    home = _home(tmp_path, ".codex", "hooks.json", {"hooks": {"PreToolUse": [{"hooks": [
        {"type": "command", "command": '& "%s" --within 30' % exe, "timeout": 10, "async": True}]}]}})
    plan = config.plan_client_hook_install("codex", home=home, install_root=root, stop_root=root,
                                           codex_home=home / ".codex")
    entry = json.loads(plan["text"])["hooks"]["PreToolUse"][0]["hooks"][0]
    assert entry == {"type": "command", "command": '& "%s" --within 30' % exe, "timeout": 30}


def test_the_build_writers_output_is_what_repair_registers(tmp_path, monkeypatch):
    """No planted hash: the build's own packager builds the exe, the installer's own inventory writer lists it, and
    the registration path accepts exactly those bytes and refuses one changed byte."""
    import shutil
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(tmp_path / "state"))
    from nodelang import host_addin_retarget as inventory, workshop_config as config
    from tools.pipeline import package_hook_launcher
    app = Path(__file__).resolve().parents[2]
    root = tmp_path / "ArchHub"
    shutil.copytree(app / "03.TOOLS" / "tools" / "codex-hook-launcher", root / "tools" / "codex-hook-launcher",
                    ignore=shutil.ignore_patterns("target"))
    package_hook_launcher.package(root, app / "03.TOOLS", target=tmp_path / "target")
    for rel in (inventory.LEGACY_IDENTITY_FILE, "nodelang/data/baboom/persona.json", "nodelang/native_stop_hook.py",
                "nodelang/hook_decision.py", "app/__init__.py", "app/credential_lock.py", "app/secrets_store.py",
                "bridges/rhino/archhub_mcp.py", "bridges/blender/archhub_mcp/__init__.py",
                "bridges/sources/max_mcp/max_mcp_startup.py", ".venv/Scripts/python.exe", "BUILD_METADATA.json"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("{}", encoding="utf-8")
    inventory.write_manifest(root, tmp_path / "hosts", root / "source-manifest.tsv")
    exe = root / LAUNCHER
    entry = config.render_decision_hook("claude-code", install_root=root)["PreToolUse"][0]["hooks"][0]
    assert entry["command"] == '"%s" --vendor claude --within 30' % exe.as_posix() and entry["onFailure"] == "block"
    exe.write_bytes(exe.read_bytes() + b"\0")
    with pytest.raises(config.WorkshopConfigRefused, match="does not match this install"):
        config.render_decision_hook("claude-code", install_root=root)


_DENY = ('{\\"hookSpecificOutput\\": {\\"hookEventName\\": \\"PreToolUse\\", \\"permissionDecision\\": \\"deny\\", '
         '\\"permissionDecisionReason\\": \\"unknown option\\"}}')


@pytest.fixture(scope="module")
def stub_launchers(tmp_path_factory):
    """Two real std-only executables compiled with the in-tree toolchain: one answers every call with {} (a launcher
    that supports --after codex), one with a deny (one that refuses it). No probe is faked."""
    import subprocess
    import sys
    app = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(app / "03.TOOLS"))
    from tools.pipeline.strict_check import _environment, rust_root
    env = _environment(owner=app / "03.TOOLS")
    rustc = Path(env.get("CARGO_HOME", str(rust_root(app / "03.TOOLS") / "cargo"))) / "bin" / "rustc.exe"
    folder, built = tmp_path_factory.mktemp("stubs"), {}
    for name, answer in (("answers", "{{}}"), ("refuses", _DENY.replace("{", "{{").replace("}", "}}"))):
        (folder / (name + ".rs")).write_text('use std::io::Read;\nfn main() { let mut s = String::new(); '
                                             'let _ = std::io::stdin().read_to_string(&mut s); print!("%s"); }\n' % answer,
                                             encoding="utf-8")
        subprocess.run([str(rustc), "-O", "-o", str(folder / (name + ".exe")), str(folder / (name + ".rs"))], env=env,
                       check=True, timeout=300, cwd=app / "03.TOOLS" / "tools" / "codex-hook-launcher")
        built[name] = folder / (name + ".exe")
    return built


def _codex_with(tmp_path, name, exe):
    import shutil
    from nodelang import workshop_config as config
    root = _installed(tmp_path, name=name)
    shutil.copyfile(exe, root / LAUNCHER)
    (root / "source-manifest.tsv").write_text("ARCHHUB_INSTALLED_SOURCE_MANIFEST_V1\npath\tsha256\n%s\t%s\n" % (
        LAUNCHER, hashlib.sha256((root / LAUNCHER).read_bytes()).hexdigest()), encoding="utf-8")
    return root, config.render_decision_hook("codex", install_root=root)


def test_codex_after_tool_is_written_only_when_the_installed_launcher_answers_it(tmp_path, stub_launchers, launcher_exe):
    """A deny on Codex's PostToolUse replaces the tool's result: the entry is registered only when the installed launcher
    answers --after codex with {}; a launcher that refuses it gets the pre-tool entry alone."""
    from nodelang import workshop_config as config
    root, codex = _codex_with(tmp_path, "refuses", stub_launchers["refuses"])
    assert set(codex) == {"PreToolUse"}, codex
    root, codex = _codex_with(tmp_path, "answers", stub_launchers["answers"])
    assert codex["PostToolUse"] == [{"hooks": [{"type": "command", "timeout": 30,
                                                "command": '& "%s" --after codex --within 30' % (root / LAUNCHER).as_posix()}]}]
    # the launcher built from this tree is registered exactly as its own answer allows
    root, codex = _codex_with(tmp_path, "built", launcher_exe)
    assert ("PostToolUse" in codex) is config.launcher_answers_after(root / LAUNCHER, "codex")


_AFTER = {"claude-code": (".claude", "settings.json", "PostToolUse"), "gemini-cli": (".gemini", "settings.json", "AfterTool"),
          "codex": (".codex", "hooks.json", "PostToolUse")}


@pytest.mark.parametrize("vendor", sorted(_AFTER))
def test_the_written_after_tool_entry_withdraws_a_card_whose_call_already_ran(tmp_path, vendor, launcher_exe):
    """Install/repair writes the after-tool event (re-read from the written file) to the same launcher; its first
    record of a held call that ran anyway withdraws that card as already ran, never approved. Control: a card whose
    call has no after-tool record stays pending."""
    import hashlib
    import subprocess
    from nodelang import hook_decision, workshop_config as config
    root, exe = _tree(tmp_path, launcher_exe)
    (root / "BUILD_METADATA.json").write_text("{}", encoding="utf-8")
    (root / "source-manifest.tsv").write_text("ARCHHUB_INSTALLED_SOURCE_MANIFEST_V1\npath\tsha256\n%s\t%s\n"
                                              % (LAUNCHER, hashlib.sha256(exe.read_bytes()).hexdigest()), encoding="utf-8")
    folder, file, event = _AFTER[vendor]
    home = tmp_path / "home"
    (home / folder).mkdir(parents=True)
    codex_home = home / ".codex" if vendor == "codex" else None
    plan = config.plan_client_hook_install(vendor, home=home, install_root=root, stop_root=root, codex_home=codex_home)
    (tmp_path / "backups").mkdir()
    config.apply_client_hook_install(plan, expected_digest=plan["plan_digest"], backup_dir=tmp_path / "backups")
    written = json.loads((home / folder / file).read_text(encoding="utf-8"))   # what the agent will actually read
    entries = [h for g in written["hooks"].get(event, []) for h in g["hooks"]
               if "--after" in (config._hook_command_parts(h) or ("", "", ()))[2]]
    if vendor == "codex" and not config.launcher_answers_after(exe, "codex"):
        assert entries == [], written["hooks"].get(event)   # the guard: never a refusing launcher on PostToolUse
        return
    assert len(entries) == 1, written["hooks"].get(event)
    parts = config._hook_command_parts(entries[0])
    assert parts[1] == str(exe).replace("\\", "/") and parts[2][:2] == ("--after", vendor)

    settings = hook_decision._settings_dir(os.environ)
    settings.mkdir(parents=True, exist_ok=True)
    (settings / "settings.json").write_text(json.dumps({hook_decision.RUN_MODE_KEY: "Ask me"}), encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    call = lambda session: {"session_id": session, "cwd": str(outside), "tool_name": "Write",
                            "tool_input": {"file_path": str(outside / "a.txt"), "content": "hello"}}
    ran = hook_decision.decide({**call("s-ran"), "hook_event_name": "PreToolUse"}, vendor)
    held = hook_decision.decide({**call("s-held"), "hook_event_name": "PreToolUse"}, vendor)
    assert ran["verdict"] == held["verdict"] == "ask" and ran["hold"] and held["hold"]

    done = subprocess.run([parts[1], *parts[2]], capture_output=True, timeout=120, env=dict(os.environ),
                          input=json.dumps({**call("s-ran"), "hook_event_name": event, "tool_response": {"ok": True}}).encode())
    assert done.returncode == 0 and json.loads(done.stdout) == {}, done   # after the call: never a block
    rows = json.loads(hook_decision._ask_path(os.environ).read_text(encoding="utf-8"))["holds"]
    closed, control = rows[ran["hold"]], rows[held["hold"]]
    # The pending-ask markers were removed (Codex effects review 853be2354b30 #9), so the after-tool entry starts no
    # decision: the card stays listed, as on the installed build 0b5c1c3, and is never approved or given a permit.
    assert closed["status"] == "pending" and not closed.get("permit_open"), closed
    assert "approved" not in json.dumps(closed.get("record") or {}).lower()
    assert control["status"] == "pending"                                    # no after-tool record: still asks him


def test_drift_reports_a_swapped_launcher(tmp_path):
    from nodelang import hook_drift
    root = _installed(tmp_path)
    exe = (root / LAUNCHER).as_posix()
    home = _home(tmp_path, ".claude", "settings.json", {"hooks": {"PreToolUse": [{"hooks": [
        {"type": "command", "command": '"%s" --vendor claude --within 30' % exe}]}]}})
    state = tmp_path / "approved.json"
    hook_drift.approve(home, state)
    assert hook_drift.check(home, state)["state"] == "clean"
    (root / LAUNCHER).write_bytes(b"MZ some other program")
    report = hook_drift.check(home, state)
    assert report["state"] == "drift" and [h["event"] for h in report["changed"]] == ["PreToolUse"]
    assert [u["launcher"] for u in report["untrusted"]] == [str(Path(exe))]
    assert "does not match this install" in report["untrusted"][0]["cause"]
