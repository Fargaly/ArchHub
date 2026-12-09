"""Founder 2026-11-25: nothing forced agents to keep governed roots clean, and rules must be Settings he edits and
controls, with their configuration. ArchHub's one hook (every vendor) applies STD FOLDERS-02 as configured."""
import json
from pathlib import Path

import pytest

from nodelang import hook_decision as hd


def _governed(tmp_path):
    root = tmp_path / "12.WEBSITE"
    root.mkdir()
    (root / "README.md").write_text("x", encoding="utf-8")
    (root / "REGISTER.md").write_text("x", encoding="utf-8")
    return root


def _env(tmp_path):
    return {"ARCHHUB_STATE_DIR": str(tmp_path / "state"), "ARCHHUB_TEST_STATE_DIR": str(tmp_path / "state"),
            "APPDATA": str(tmp_path), "TMP": str(tmp_path)}


def _write(path, vendor="codex", env=None):
    return hd.decide({"session_id": "s-loose", "tool_name": "Write",
                      "tool_input": {"file_path": str(path), "content": "scratch"}}, vendor, environment=env)


def _set(env, rules):
    path = hd._settings_dir(env) / "permissions.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    return hd.write_permissions({"rules": rules}, env, path)


def test_a_new_loose_file_at_a_governed_root_is_refused_for_every_vendor(tmp_path):
    root, env = _governed(tmp_path), _env(tmp_path)
    for vendor in ("claude-code", "codex", "cursor", "gemini"):
        decision = _write(root / "_check_line842.py", vendor, env)
        assert decision["verdict"] == "refuse" and "loose-root-file" in decision["rules"], vendor
        assert any("STD FOLDERS-02" in note and str(root / "_WIP") in note for note in decision["notes"])


def test_wip_results_and_existing_files_are_allowed(tmp_path):
    root, env = _governed(tmp_path), _env(tmp_path)
    (root / "_WIP").mkdir()
    assert "loose-root-file" not in _write(root / "_WIP" / "draft.py", env=env)["rules"]
    assert "loose-root-file" not in _write(root / "archhub-ahf-rep-web-001-2026-11-25.pdf", env=env)["rules"]
    assert "loose-root-file" not in _write(root / "README.md", env=env)["rules"]


def test_the_rule_is_configured_in_settings_switch_violation_agents_and_parameters(tmp_path):
    root, env = _governed(tmp_path), _env(tmp_path)
    default = hd.checked_permissions({})["rules"]["loose-root-file"]
    assert default["state"] == "On" and default["onViolation"] == "Refuse" and default["appliesTo"] == "All agents"
    # an extra allowed root file is a parameter he edits
    _set(env, {"loose-root-file": {"params": {"rootFiles": "README.md, REGISTER.md, NOTICE.md"}}})
    assert "loose-root-file" not in _write(root / "NOTICE.md", env=env)["rules"]
    # Note instead of Refuse: the call runs, the note still names the rule
    _set(env, {"loose-root-file": {"onViolation": "Note"}})
    noted = _write(root / "notes.txt", env=env)
    assert "loose-root-file" not in noted["rules"] and any("STD FOLDERS-02" in n for n in noted["notes"])
    held = hd.read_permissions(env)["rules"]["loose-root-file"]
    assert held["params"]["rootFiles"].endswith("NOTICE.md"), "a partial edit keeps the earlier parameter"
    # only some agents
    _set(env, {"loose-root-file": {"onViolation": "Refuse", "appliesTo": "codex"}})
    assert "loose-root-file" in _write(root / "notes.txt", "codex", env)["rules"]
    assert "loose-root-file" not in _write(root / "notes.txt", "cursor", env)["rules"]
    # Off
    _set(env, {"loose-root-file": "Off"})
    assert "loose-root-file" not in _write(root / "notes.txt", "codex", env)["rules"]
    stored = json.loads((hd._settings_dir(env) / "permissions.json").read_text(encoding="utf-8"))
    assert stored["rules"]["loose-root-file"]["state"] == "Off"


def test_a_bad_rule_setting_is_refused_with_a_reason(tmp_path):
    env = _env(tmp_path)
    for bad in ({"nope": "On"}, {"loose-root-file": {"state": "Maybe"}}, {"loose-root-file": {"onViolation": "Explode"}},
                {"loose-root-file": {"params": {"unknown": "x"}}}):
        try:
            _set(env, bad)
        except ValueError as refused:
            assert str(refused)
        else:
            raise AssertionError(bad)


# ---- 2026-12-09 regression: FOLDERS-02 at the C:\ drive root and the home folder itself -------------------------
# Every C:\ name below does not exist and is never created; the home folder is a temp profile.

PROBE = r"C:\loose-gate-probe-7f3e9c"


def _home_env(tmp_path):
    home = tmp_path / "home"
    (home / "sub").mkdir(parents=True)
    (home / "sub" / "a.txt").write_text("a", encoding="utf-8")
    (home / "existing.txt").write_text("x", encoding="utf-8")
    (tmp_path / "scratchpad").mkdir()
    assert not Path(PROBE).exists()
    return home, {**_env(tmp_path), "USERPROFILE": str(home), "HOME": str(home)}


def _call(tool, tool_input, cwd, env, vendor="claude-code"):
    return hd.decide({"session_id": "s-croot", "tool_name": tool, "cwd": str(cwd), "tool_input": tool_input},
                     vendor, environment=env)


def _refused(decision):
    return "loose-root-file" in decision["rules"] and any(
        "scratchpad" in n and "_WIP" in n and "NO WORKING RESIDUE" in n for n in decision["notes"])


@pytest.mark.parametrize("vendor", ("claude-code", "codex", "gemini"))
def test_a_new_write_at_the_c_root_or_the_home_root_is_refused(tmp_path, vendor):
    home, env = _home_env(tmp_path)
    for target in (PROBE + ".txt", PROBE + r"\deep\f.txt", str(home / "ol_triage99.py")):
        assert _refused(_call("Write", {"file_path": target, "content": "x"}, home, env, vendor)), target
    patch = "*** Begin Patch\n*** Add File: stray.py\n+x\n*** End Patch\n"
    assert _refused(_call("apply_patch", {"command": patch}, home, env, vendor))
    assert _refused(_call("apply_patch", patch, home, env, vendor))      # Codex's raw patch text


@pytest.mark.parametrize("command", (
    f"mkdir -p {PROBE}/x", f"echo hi > {PROBE}.txt", "python x.py > out.log 2>&1", "echo x>report.txt",
    f"New-Item -ItemType Directory -Path '{PROBE}'", r"New-Item -Path C:\ -Name loose-gate-probe-7f3e9c -ItemType File",
    f"Get-Date | Out-File -FilePath {PROBE}.txt", f"Set-Content -Path {PROBE}.txt -Value x", "python x.py | tee run.log",
    f"cp sub/a.txt {PROBE}.txt", "cp sub/a.txt .", "Copy-Item -Path sub/a.txt -Destination .",
    "Copy-Item -Path sub/a.txt .", f"robocopy sub {PROBE} /E", "cd sub && cd .. && mkdir loose-build",
    "mkdir $HOME/loose-x", "New-Item -ItemType Directory -Path $env:USERPROFILE\\loose-y", "robocopy sub $HOME /E",
))
def test_a_shell_creation_at_the_c_root_or_the_home_root_is_refused(tmp_path, command):
    home, env = _home_env(tmp_path)
    for tool, vendor in (("Bash", "claude-code"), ("exec_command", "codex"), ("run_shell_command", "gemini")):
        assert _refused(_call(tool, {"command": command}, home, env, vendor)), (command, vendor)


@pytest.mark.parametrize("command", (
    "mkdir -p sub/new && echo x > sub/new/f.txt", "echo x > /dev/null 2>&1", "echo x >> existing.txt",
    "mkdir -p sub", "touch .newtoolrc", "echo '>' report.txt", "cd sub && mkdir build",
    f'echo "{{\\"command\\":\\"echo x > {PROBE}.txt\\"}}" | python hook.py',   # quoted JSON, not a redirect
    f"New-Item -ItemType Directory -Path {PROBE} -WhatIf", f"robocopy sub {PROBE} /L",
    f"mv {PROBE} {{scratch}}", f"Move-Item -Path {PROBE} -Destination {{scratch}}", "mv existing.txt {scratch}/",
))
def test_routine_work_and_moving_a_stray_out_pass(tmp_path, command):
    home, env = _home_env(tmp_path)
    command = command.replace("{scratch}", str(tmp_path / "scratchpad"))
    assert "loose-root-file" not in _call("Bash", {"command": command}, home, env)["rules"], command


def test_subfolders_existing_files_codex_workdir_and_the_switch(tmp_path):
    home, env = _home_env(tmp_path)
    for target in (home / "sub" / "new.txt", home / "existing.txt"):
        assert "loose-root-file" not in _call("Write", {"file_path": str(target), "content": "x"}, home, env)["rules"]
    assert "loose-root-file" not in _call("exec_command", {"command": "mkdir build", "workdir": "sub"},
                                          home, env, "codex")["rules"]
    assert _refused(_call("exec_command", {"command": "mkdir build", "workdir": str(home)}, home / "sub", env, "codex"))
    _set(env, {"loose-root-file": "Off"})
    assert "loose-root-file" not in _call("Write", {"file_path": PROBE + ".txt", "content": "x"}, home, env)["rules"]
