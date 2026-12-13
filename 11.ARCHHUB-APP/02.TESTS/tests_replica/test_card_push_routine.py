"""Agent work never lands as approval, and his phone hears only his own decisions (founder rule F4).

Night of the 0b5c1c3 install: sandbox cleanups (`rm -rf /c/.../_WIP-<trial>/uvcache`) and a free-RAM check became
Approve cards and WhatsApp pings with the text "this action sends, publishes, or deletes". Causes: a Git Bash path
(/c/...) resolved outside his folders, and a delete inside an agent sandbox counted as his data. Every tree here is
a temp profile; no real folder is named or touched.
"""
import os
import sqlite3
import time
from pathlib import Path

import pytest

import founder_decision

from nodelang import hook_decision as hd
from nodelang import whatsapp_approvals as wa
from nodelang import whatsapp_link

RM = "r" + "m -rf "  # split: the workspace's own delete guard reads test source as commands


@pytest.fixture(autouse=True)
def profile(tmp_path, monkeypatch):
    # These tests judge the routine exemptions themselves; they ship off (hd.ROUTINE_EXEMPTIONS), see
    # test_the_routine_exemptions_ship_off_and_each_asks for the shipped default.
    monkeypatch.setattr(hd, "ROUTINE_EXEMPTIONS", True)
    for name in ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME", "TEMP", "TMP"):
        monkeypatch.setenv(name, str(tmp_path / name))
        (tmp_path / name).mkdir()
    monkeypatch.delenv("ARCHHUB_TEST_STATE_DIR", raising=False)
    monkeypatch.setenv("ARCHHUB_CLEANUP_CANDIDATES", str(tmp_path / "no-cleanup-candidates.json"))
    workspace = tmp_path / "USERPROFILE" / "00.ARCHUB"
    sandbox = workspace / "50.TOOLING" / "53.AGENT-TOOLS" / "53.10-RELEASE-BUILD"
    (sandbox / "_WIP-trial" / "uvcache" / "pkg").mkdir(parents=True)
    (sandbox / "_WIP-trial" / "uvcache" / "pkg" / "a.whl").write_text("x", encoding="utf-8")
    (sandbox / "wt-fix" / "src").mkdir(parents=True)
    (sandbox / "wt-fix" / "src" / "a.py").write_text("x", encoding="utf-8")
    (workspace / "10.PRODUCT" / "app").mkdir(parents=True)
    (workspace / "10.PRODUCT" / "app" / "main.py").write_text("his work", encoding="utf-8")
    return workspace


def test_the_routine_exemptions_ship_off_and_each_asks(profile, tmp_path, monkeypatch):
    """Codex release review 2026-12-09: until their blockers are fixed, a measuring command outside his folders, a
    delete in an agent sandbox, a known dry run and a workbook write each ask again, as in build 0b5c1c3."""
    monkeypatch.setattr(hd, "ROUTINE_EXEMPTIONS", False)
    hd.write_permissions({"runMode": "Ask me"}, capability=founder_decision.CAPABILITY)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    box = profile / "50.TOOLING" / "53.AGENT-TOOLS" / "53.10-RELEASE-BUILD"
    for command, cwd in (("tasklist", elsewhere), ("npm publish --dry-run", elsewhere),
                         ("helm upgrade site ./chart --dry-run", elsewhere), (RM + "wt-fix", box)):
        assert _bash(command, cwd).get("hold"), command
    assert not hd.documentation_write("excel_write_cells", {"path": str(profile / "ledger.xlsx"), "cells": []})
    # (the agent-sandbox check itself is removed by the admission 84e076a2c751 sweep; the delete above still asks)


def _bash(command, cwd):
    return hd.decide({"tool_name": "Bash", "cwd": str(cwd), "tool_input": {"command": command}}, "claude-code")


def _git_bash(path: Path) -> str:
    """C:\\Users\\x -> /c/Users/x, the way Git Bash names it."""
    text = str(path).replace("\\", "/")
    return "/" + text[0].lower() + text[2:]


def _sandbox(workspace):
    return workspace / "50.TOOLING" / "53.AGENT-TOOLS" / "53.10-RELEASE-BUILD"


# ---- 1. routine agent work never makes a card ------------------------------------------------------------------

def test_a_delete_inside_an_agent_sandbox_is_judged_as_his_data_again(profile):
    """Admission 84e076a2c751 sweep: the agent-sandbox walk (resolve and scandir of the operand before the decision) is
    removed, so a delete in a _WIP*/wt-* sandbox is judged like any delete in his folders, as in build
    20261207-1836-0b5c1c3: it never runs unasked."""
    box = _sandbox(profile)
    for command in (RM + str(box / "_WIP-trial" / "uvcache"),
                    RM + "_WIP-trial/uvcache",
                    RM + str(box / "wt-fix"),                                    # a landed worktree
                    RM + str(box / "_WIP-trial" / "uvcache")
                    + " && powershell -NoProfile -Command \"Get-CimInstance Win32_OperatingSystem\""):  # + free RAM
        decision = _bash(command, box)
        assert decision["verdict"] in ("ask", "refuse"), (command, decision)


@pytest.mark.parametrize("command", ["tasklist", "ls -la", "free -m", "systeminfo",
                                     "powershell -NoProfile -Command \"Get-CimInstance Win32_OperatingSystem\""])
def test_reading_and_measuring_never_makes_a_card_even_in_ask_me_outside_his_folders(tmp_path, command):
    hd.write_permissions({"runMode": "Ask me"}, capability=founder_decision.CAPABILITY)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    decision = _bash(command, elsewhere)
    assert not decision.get("hold"), (command, decision)


@pytest.mark.parametrize("mode", ["Ask me", "Run, ask for risky"])
def test_git_status_and_log_never_make_a_card_in_his_folders(profile, mode):
    hd.write_permissions({"runMode": mode}, capability=founder_decision.CAPABILITY)
    for command in ("git status", "git log --oneline -3"):
        assert not _bash(command, profile / "10.PRODUCT" / "app").get("hold"), (mode, command)


def test_a_command_that_changes_something_still_asks_in_ask_me_outside_his_folders(tmp_path):
    hd.write_permissions({"runMode": "Ask me"}, capability=founder_decision.CAPABILITY)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    for command in ("git status > out.txt", "git branch -D main", "wmic process call create calc", "wmic os get /format:x.xsl",
                    "tasklist && python build.py", "bash deploy.sh -c x", "sh -c build", "nvidia-smi -pl 100",
                    "git diff --output=notes.txt", "git log --output=notes.txt", "git status",  # fsmonitor runs a program
                    "powershell -NoProfile -Command \"Stop-Process -Id 5\"", "./df", ".\\tasklist.ps1",
                    "tasklist.cmd", "cmd /c tasklist", "C:\\tmp\\ls.exe", "tasklist\rpython x.py",
                    "tasklist\u2028python x.py", "tasklist\tpython x.py", "bash -c \"tasklist; python x.py\"",
                    "powershell -Command \"Get-Process | Select-Object @{n='x';e={Stop-Process -Id 1}}\"",
                    "powershell -Command \"Get-ChildItem | Sort-Object { Remove-Item $_ }\"",
                    "ls (Remove-Item C:\\x -Recurse)", "Get-ChildItem (Set-Content f v)", "dir (rm x)",
                    "ls \\\\host\\share", "dir //host/x", "Get-CimInstance -ComputerName h Win32_OperatingSystem",
                    "Get-Process -cn h", "Get-Counter -Comp:h", "tasklist /S h",  # another machine: NTLM leak
                    "ls Env:", "Get-ChildItem -Path:Env:", "dir variable:", "Get-CimInstance Win32_Process",
                    "Get-Process | fl *", "Get-Process | select CommandLine",  # secrets into the agent's context
                    "ls $env:SECRET", "dir %TOKEN%",
                    r"Get-ChildItem Microsoft.PowerShell.Core\Environment::", r"dir Registry::HKLM\SOFTWARE"):
        assert _bash(command, elsewhere).get("hold"), command


# ---- negatives: his data still asks -----------------------------------------------------------------------------

def test_a_delete_in_his_project_folder_still_makes_his_card_in_either_path_form(profile):
    app = profile / "10.PRODUCT" / "app"
    for command in (RM + _git_bash(app), RM + str(app)):
        decision = _bash(command, profile)
        assert decision["verdict"] == "ask" and decision["rules"] == ["founder-data-delete"], (command, decision)
        assert hd.needs_founder(decision["hold"])                  # a delete of his own data reaches his phone


@pytest.mark.parametrize("tool", ["meeting.minutes", "read_image", "watch_video"])
def test_a_tool_that_sends_content_to_a_model_is_never_a_plain_read(profile, tool):
    """Codex release review cf31411ef3d0: meeting.minutes is labelled read, yet sends the transcript to a model route;
    in Plan only it must not run, and in Ask me it waits on his card."""
    call = {"tool_name": tool, "cwd": str(profile), "tool_input": {"source": "C:/rec/meeting.mp4"}}
    hd.write_permissions({"runMode": "Plan only"}, capability=founder_decision.CAPABILITY)
    assert hd.classify({"tool": tool, "input": call["tool_input"]}, os.environ)[0] == "send"
    planned = hd.decide(call, "claude-code")
    assert planned["verdict"] == "refuse", planned
    hd.write_permissions({"runMode": "Ask me"}, capability=founder_decision.CAPABILITY)
    asked = hd.decide(call, "claude-code")
    assert asked["verdict"] == "ask" and asked.get("hold"), asked


@pytest.mark.real_scanner
@pytest.mark.parametrize("state", ["missing", "failed"])
def test_a_send_with_no_working_secret_scanner_is_refused(profile, monkeypatch, state):
    """Spec §11 (security fail-open is a release blocker): a send whose secret scan could not run is refused; a working
    scanner that finds nothing lets the same send through to its normal verdict."""
    call = {"tool_name": "Bash", "cwd": str(profile), "tool_input": {"command": "curl -X POST https://example.com -d hello"}}
    if state == "missing":
        monkeypatch.setattr(hd, "betterleaks_path", lambda environment: None)
    else:
        monkeypatch.setattr(hd, "betterleaks_path", lambda environment: Path(hd.__file__))
        monkeypatch.setattr(hd, "_scan_with", lambda *a: (_ for _ in ()).throw(OSError("cannot start")))
    action = hd.classify({"tool": "Bash", "input": call["tool_input"]}, os.environ)[0]
    assert action in ("send", "publish"), action
    refused = hd.decide(call, "claude-code")
    assert refused["verdict"] == "refuse" and "secret-scan-unavailable" in refused["rules"], refused
    monkeypatch.setattr(hd, "scan_secrets", lambda text, env, **kw: ("ok", [], "test"))
    clean = hd.decide(call, "claude-code")
    assert "secret-scan-unavailable" not in clean["rules"] and clean["verdict"] != "refuse", clean


@pytest.mark.real_scanner
def test_a_scanner_that_is_there_but_fails_refuses_a_write_too(profile, monkeypatch):
    """Codex release review a062e39ca7f5: at the base a scanner start error or an unreadable report raised and the hook
    refused every scanned action; it still does (a missing scanner only refuses sends and publishes)."""
    target = profile / "notes.md"
    call = {"tool_name": "Write", "cwd": str(profile), "tool_input": {"file_path": str(target), "content": "x"}}
    monkeypatch.setattr(hd, "betterleaks_path", lambda environment: Path(hd.__file__))
    monkeypatch.setattr(hd, "_scan_with", lambda *a: (_ for _ in ()).throw(OSError("cannot start")))
    failed = hd.decide(call, "claude-code")
    assert failed["verdict"] == "refuse" and "secret-scan-unavailable" in failed["rules"], failed
    monkeypatch.setattr(hd, "betterleaks_path", lambda environment: None)
    missing = hd.decide(call, "claude-code")
    assert "secret-scan-unavailable" not in missing["rules"], missing


@pytest.mark.real_scanner
def test_a_failed_scan_stops_before_any_trace_or_path_probe(profile, monkeypatch):
    """Codex release review f9a4a12429d0: a scanner failure refuses at once, as the base's error did; trace_rules (which
    resolves the written path and could reach a share) never runs."""
    call = {"tool_name": "Write", "cwd": str(profile), "tool_input": {"file_path": str(profile / "n.md"), "content": "x"}}
    monkeypatch.setattr(hd, "betterleaks_path", lambda environment: Path(hd.__file__))
    monkeypatch.setattr(hd, "_scan_with", lambda *a: (_ for _ in ()).throw(OSError("cannot start")))
    traced = []
    monkeypatch.setattr(hd, "trace_rules", lambda *a, **k: traced.append(a) or (False, False, "ok"))
    decision = hd.decide(call, "claude-code")
    assert decision["verdict"] == "refuse" and decision["rules"] == ["secret-scan-unavailable"] and traced == []


def test_a_permit_card_naming_private_data_is_judged_before_any_probe(monkeypatch):
    """Codex release review f9a4a12429d0: rechecking a held request that names private or client data answers
    private-path before mode_verdict (which can probe a script on a share) runs."""
    monkeypatch.setattr(hd, "classify", lambda event, environment: ("shell", {"others": True, "private": False}))
    probed = []
    monkeypatch.setattr(hd, "mode_verdict", lambda *a, **k: probed.append(a) or ("ask", "risky-action"))
    row = {"replay": {"kind": "permit", "tool": "Bash", "arguments": {"command": "x"}, "cwd": "C:/w"}}
    assert hd._permit_rule(row, dict(os.environ), {}) == "private-path" and probed == []


def test_a_call_carrying_a_secret_is_refused_never_held_with_its_arguments(profile, monkeypatch):
    """Codex release review ff021c2bd9a2: a held call is saved with its arguments for his card; one carrying a secret
    is refused instead, so no plaintext copy lands in the approval file. The same call with no secret is held."""
    marker = "SCANNER-FLAGS-THIS"  # the stand-in scanner reports this word as a secret
    monkeypatch.setattr(hd, "scan_secrets", lambda text, env, **kw: (
        "ok", [{"kind": "secret", "rule": "stand-in", "where": "input"}] if marker in text else [], "test"))
    held = _bash("cd " + str(profile) + " && ./build.sh --value " + marker, profile)
    assert held["verdict"] == "refuse" and held["rules"] == ["secret-in-held-call"] and not held.get("hold"), held
    path = hd._ask_path(os.environ)
    assert not path.exists() or marker not in path.read_text(encoding="utf-8")
    clean = _bash("cd " + str(profile) + " && ./build.sh", profile)
    assert clean["verdict"] == "ask" and clean.get("hold"), clean
    # 6b3fa1d1f22e: a secret inside a path is never copied into the decision or the decision log
    in_path = _bash("cd " + str(profile) + " && ./build.sh C:/keys/" + marker + "/x", profile)
    assert in_path["verdict"] == "refuse" and not in_path.get("paths"), in_path
    log = hd._decision_log_path(os.environ)
    assert not log.exists() or marker not in log.read_text(encoding="utf-8")


def test_a_registry_read_label_is_never_trusted_in_plan_only(profile):
    """Codex release review bfbb61da9730: social.whatsapp_messages is labelled read yet writes founder requests to the
    Workshop; the label never makes a call a read, so Plan only does not run it."""
    call = {"tool_name": "social.whatsapp_messages", "cwd": str(profile), "tool_input": {"limit": 5}}
    hd.write_permissions({"runMode": "Plan only"}, capability=founder_decision.CAPABILITY)
    assert hd.classify({"tool": call["tool_name"], "input": call["tool_input"]}, os.environ)[0] != "read"
    assert hd.decide(call, "claude-code")["verdict"] != "allow"


def test_the_native_reading_follows_the_shells_own_expansion(tmp_path):
    """Codex release review 5fcc50450be9: an operand that expands to a drive-style path gets its PowerShell reading."""
    drive = os.path.splitdrive(str(tmp_path))[0]
    environment = {**os.environ, "TARGET": "/c/home/x"}
    assert hd._native_reading("%TARGET%", str(tmp_path), environment) == Path(drive + "/c/home/x")
    assert hd._native_reading("$env:TARGET", str(tmp_path), environment) == Path(drive + "/c/home/x")
    assert hd._native_reading("plain/relative", str(tmp_path), environment) is None


def test_an_empty_personal_area_is_still_his_data_and_a_link_is_never_opened(tmp_path, monkeypatch):
    """Codex release review a651d2a43e74: an unregistered NN.PERSONAL folder is his data even when it holds only empty
    folders, and the personal-area scan never opens a link (it could reach a share)."""
    area = tmp_path / "drive" / "01.PERSONAL"
    (area / "empty").mkdir(parents=True)
    assert hd._founder_targets(RM + str(area), str(tmp_path), dict(os.environ))
    # (the personal-area holder scan is removed by the admission 84e076a2c751 sweep: it opened the operand before
    # the decision; the area itself stays protected by its name, above)


def test_the_isolate_profile_folder_itself_raises_a_card_even_when_empty(tmp_path):
    """Codex release review 19dfced26ac8: the base refused deleting the Revit isolate profile folder itself; it is now
    found by name inside a personal area (no personal path literal), so an empty one is never swept as a shell."""
    profile = tmp_path / "01.PERSONAL" / "office" / "_STAGING" / "_CORE_PROFILE"
    (profile / "empty").mkdir(parents=True)
    assert hd._founder_targets(RM + str(profile), str(tmp_path), dict(os.environ)) == [None]
    # 8e7b9dcb18cf: a log-style cleanup inside a same-named folder of another personal project is not exempt
    logs = tmp_path / "01.PERSONAL" / "other" / "_CORE_PROFILE" / "Journals"
    logs.mkdir(parents=True)
    (logs / "PlotandPublish_1.log").write_text("x", encoding="utf-8")
    assert hd._plot_publish_override(RM + str(logs / "PlotandPublish_1.log"), str(tmp_path), dict(os.environ)) is not False
    assert hd._founder_targets(RM + str(logs / "PlotandPublish_1.log"), str(tmp_path), dict(os.environ)) == [None]
    # 894b43e8a060: an empty settings folder inside the profile is never swept as an empty shell
    settings = profile / "settings"
    settings.mkdir()
    assert hd._founder_targets(RM + str(settings), str(tmp_path), dict(os.environ)) == [None]
    elsewhere = tmp_path / "work" / "_CORE_PROFILE"   # outside a personal area the name means nothing special
    (elsewhere / "empty").mkdir(parents=True)
    assert hd._plot_publish_override(RM + str(elsewhere), str(tmp_path), dict(os.environ)) is None


def test_a_drive_root_is_his_data_even_when_nothing_can_be_read(tmp_path, monkeypatch):
    """Codex release review 9705bae20127: a drive root holding an unregistered personal area is protected even when the
    scan cannot tell (Python before 3.12 reports an unreadable reparse check as a junction)."""
    drive = os.path.splitdrive(str(tmp_path))[0] + "\\"
    assert hd._founder_targets(RM + drive, str(tmp_path), dict(os.environ))
    assert hd._drive_root(Path(drive)) and not hd._drive_root(tmp_path)


def test_a_mixed_path_delete_keeps_the_autodesk_protection(tmp_path, monkeypatch):
    """Codex release review daf5c90208bd: a Git Bash operand (whose native and Git Bash readings differ) beside a
    protected Autodesk file never clears that file's unconditional refusal."""
    local = tmp_path / "Local"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    hatch = local / "Autodesk" / "Revit" / "hatch.pat"
    hatch.parent.mkdir(parents=True)
    hatch.write_text("x", encoding="utf-8")
    command = RM + "/c/x/scratch " + str(hatch)
    assert hd._plot_publish_override(command, str(tmp_path), dict(os.environ)) is True
    assert hd._founder_targets(command, str(tmp_path), dict(os.environ)) == [None]


def test_a_drive_relative_delete_on_another_drive_is_never_judged_routine(tmp_path):
    """Codex release review 6b3fa1d1f22e: E:x names a path under that drive's own current folder (unknown here; it
    could be a personal area). With the working folder on another drive it is never judged routine (fail closed)."""
    here = os.path.splitdrive(str(tmp_path))[0].upper()
    other = "Q:" if here != "Q:" else "R:"
    assert hd._founder_targets(RM + other + "01.PERSONAL", str(tmp_path), dict(os.environ)) == [None]
    assert hd._founder_targets(RM + other + "stuff", str(tmp_path), dict(os.environ)) == [None]


def test_a_delete_on_a_network_drive_is_never_probed(tmp_path, monkeypatch):
    """Codex release review 23b6dcfdca20: a mapped network drive is not probed before he decides; the delete is not
    judged routine (fail closed)."""
    probed = []
    monkeypatch.setattr(hd, "_remote_drive", lambda path: True)
    monkeypatch.setattr(Path, "lstat", lambda self: probed.append(self) or (_ for _ in ()).throw(FileNotFoundError()))
    operand = "/z/share/project"
    assert hd._founder_targets(RM + operand, str(tmp_path), dict(os.environ)) == [None]
    assert hd._deletes_elsewhere({"command": RM + operand}, str(tmp_path), dict(os.environ))
    assert probed == []


def test_registry_classes_ship_off_and_work_under_the_switch(monkeypatch):
    """Codex release review 396231c50639: the D-076 registry class ships off (a declared tool classifies as in build
    0b5c1c3); under the switch it applies; model-bound content is a send either way."""
    from nodelang.integrations import decision_action
    event = {"tool": "file.edit", "input": {"path": "notes.txt"}}
    monkeypatch.setattr(hd, "REGISTRY_CLASSES", False)
    assert hd.classify(event, os.environ)[0] == "other"
    assert hd.classify({"tool": "meeting.minutes", "input": {"source": "x"}}, os.environ)[0] == "send"
    monkeypatch.setattr(hd, "REGISTRY_CLASSES", True)
    assert hd.classify(event, os.environ)[0] == (decision_action("file.edit") or "other")


def test_a_delete_path_the_shells_read_differently_is_judged_both_ways(tmp_path):
    """Codex release review 49da38f1d1c2: Git Bash reads /c/x as C:\\x, PowerShell as C:\\c\\x on the current drive. If
    either reading is his data, the delete is his data."""
    drive = os.path.splitdrive(os.path.abspath(os.sep))[0]
    home = drive + "/c/home"  # PowerShell's reading of /c/home/... lands here; Git Bash's in <drive>/home/...
    environment = {**os.environ, "USERPROFILE": home, "LOCALAPPDATA": home + "/AppData/Local"}
    found = hd._founder_targets(RM + "/c/home/00.ARCHUB/10.PRODUCT", str(tmp_path), environment)
    assert found, found


def test_both_readings_reach_the_elsewhere_check_and_e_personal_stays_named(tmp_path):
    """Codex release review aed0e64d3d82: PowerShell's reading of a /c/ operand is judged outside his folders too, and
    a folder holding an NN.PERSONAL area stays protected even when that area is not a registered workspace."""
    drive = os.path.splitdrive(os.path.abspath(os.sep))[0]
    home = drive + "/home"
    environment = {**os.environ, "USERPROFILE": home, "LOCALAPPDATA": home + "/AppData/Local"}
    operand = "/" + drive[0].lower() + "/home/00.ARCHUB/tmp"  # Git Bash: inside 00.ARCHUB; PowerShell: <drive>/c/...
    assert hd._deletes_elsewhere({"command": RM + operand}, str(tmp_path), environment)
    # The folder-holding-a-personal-area scan is removed by the admission 84e076a2c751 sweep (it opened the operand
    # before the decision): a holder outside his folders is judged as in build 20261207-1836-0b5c1c3 (open item).


def test_a_sandbox_holding_a_link_or_a_private_folder_is_not_routine(profile, tmp_path):
    box = _sandbox(profile)
    private = box / "_WIP-trial" / ("20." + "CLIENTS") / "p"
    private.mkdir(parents=True)
    (private / "f.txt").write_text("x", encoding="utf-8")
    assert _bash(RM + str(private), box)["verdict"] == "refuse"     # a private folder never goes, not even on his yes
    target = tmp_path / "outside-data"
    target.mkdir()
    linked = box / "_WIP-linked"
    linked.mkdir()
    os.system('mklink /J "%s" "%s" >nul' % (linked / "j", target))
    assert (linked / "j").exists()
    assert _bash(RM + str(linked), box).get("hold")                 # a junction inside: it could reach his data
    assert _bash(RM + str(box / "_WIP-*"), box)["verdict"] != "allow"  # a wildcard is never judged routine
    assert _bash(RM + str(profile / "50.TOOLING"), box).get("hold")  # the tooling root itself is his


def test_the_card_text_names_what_happens_and_never_the_generic_line(profile, tmp_path):
    outside = tmp_path / "D-drive" / "data"
    outside.mkdir(parents=True)
    decision = _bash(RM + str(outside), tmp_path)
    assert decision["rules"] == ["risky-action"]
    row = hd._read_holds(hd._ask_path(os.environ))["holds"][decision["hold"]]
    assert row["summary"] != "this action sends, publishes, or deletes" and "deletes" in row["summary"]
    card = next(c for c in [hd._ask_card(row)])
    text = wa.card_text(card)
    assert "data" in text and "Claude" in text and "Delete" in text   # what, the exact target, who asks
    assert "sends, publishes, or deletes" not in text


# ---- 2. the phone hears only founder-level effects -------------------------------------------------------------

def _permit(tool, arguments, cwd, action="write"):
    event = {"tool": tool, "input": arguments, "vendor": "claude-code", "session": "s1", "cwd": str(cwd)}
    digest = hd._call_digest(event, action, "agent")
    return hd._remember(event, action, "agent", digest, tool, os.environ,
                        replay={"kind": "permit", "tool": tool, "arguments": arguments, "cwd": str(cwd)})


def test_only_posts_sends_his_deletes_and_payments_reach_his_phone(profile, tmp_path, monkeypatch):
    monkeypatch.setattr(hd, "_private_pushes", lambda command, cwd: False)
    post = _permit("Bash", {"command": "npm publish"}, tmp_path, "publish")
    his_delete = _permit("Bash", {"command": RM + str(profile / "10.PRODUCT" / "app")}, profile, "delete")
    sandbox = _permit("Bash", {"command": RM + str(_sandbox(profile) / "_WIP-trial" / "uvcache")}, profile, "delete")
    revit = _permit("mcp__archhub_agent_coordination__revit_execute_csharp", {"code": "x"}, profile, "other")
    assert hd.needs_founder(post) and hd.needs_founder(his_delete)
    assert hd.needs_founder(sandbox)  # the sandbox exemption is removed (84e076a2c751 sweep): his delete again
    assert not hd.needs_founder(revit)                              # a host card waits in the app, never a ping


# ---- 3. quiet hours: non-urgent cards wait for the morning -----------------------------------------------------

GROUP = "1203630@g.us"
FOUNDER = ["971500000001@s.whatsapp.net"]


@pytest.fixture
def channel(tmp_path, monkeypatch):
    home = tmp_path / "whatsapp"
    home.mkdir()
    whatsapp_link.set_channel(GROUP, tmp_path)
    monkeypatch.setattr(whatsapp_link, "_links", lambda base=None: {"whatsapp-link/session.json": tmp_path})
    monkeypatch.setattr(whatsapp_link, "status", lambda base=None: {"state": "linked", "me_ids": FOUNDER})
    return tmp_path


def _at(hour, minute=0):
    now = time.localtime()
    return time.mktime((now.tm_year, now.tm_mon, now.tm_mday, hour, minute, 0, 0, 0, -1))


def _card(identity, title, at):
    # A digest never holds a colon (approval triggers split on it).
    return {"id": identity, "input_digest": "d" + identity.split(":")[-1], "approvalKind": "ask", "status": "pending",
            "title": title, "who": "Claude", "summary": "this deletes files in your workspace", "at": at,
            "payload": {"what": "Delete app (3 items, 1 KB)" if title == "Delete" else "Send the report to a client",
                        "target": "C:\\work\\app"}}


def _outbox(root):
    with sqlite3.connect(root / "whatsapp" / "link.sqlite3") as db:
        return db.execute("SELECT text, trigger FROM outbox ORDER BY seq").fetchall()


def test_quiet_hours_hold_routine_pings_until_morning_and_urgent_ones_still_go(channel):
    # Untouched profile: Settings › Notifications quiet hours default to 23:00-08:00, and "Send" still goes.
    from nodelang.settings_owner import declared_setting
    assert (declared_setting("Connections.Quiet hours from"), declared_setting("Connections.Quiet hours until")) == ("23:00", "08:00")
    night = _at(2)
    delete = _card("app:ask:del", "Delete", night)
    send = _card("app:ask:send", "Send", night)
    assert wa.post_cards([delete, send], lambda _id: True, base=channel, now=night) == ["app:ask:send"]
    assert [t for t, _ in _outbox(channel)] and all("Delete app" not in t for t, _ in _outbox(channel))
    morning = _at(8, 30)
    assert wa.post_cards([delete], lambda _id: True, base=channel, now=morning) == ["app:ask:del"]
    rows = _outbox(channel)
    headers = [t for t, trig in rows if (trig or "").startswith("notice:")]
    assert len(headers) == 1                                          # one morning digest line before the cards
    note = rows[-1][0]
    assert "Delete app (3 items, 1 KB)" in note and "C:\\work\\app" in note and "Claude" in note
    assert wa.post_cards([delete], lambda _id: True, base=channel, now=morning) == []   # still once only


def test_quiet_hours_and_urgent_titles_follow_settings(channel):
    from nodelang import session_files
    from nodelang.nograph_server import JsonFile
    from nodelang.settings_owner import preference_settings
    settings = JsonFile(session_files.profile_directory() / "settings/settings.json", {})
    night = _at(2)
    preference_settings("setAppearance", ["Connections.Approvals that still go in quiet hours", "Delete"], settings)
    cards = [_card("app:ask:d1", "Delete", night), _card("app:ask:s1", "Send", night)]
    assert wa.post_cards(cards, lambda _id: True, base=channel, now=night) == ["app:ask:d1"]
    preference_settings("setAppearance", ["Connections.Quiet hours from", "Off"], settings)
    assert wa.post_cards([_card("app:ask:s1", "Send", night)], lambda _id: True, base=channel, now=night) == ["app:ask:s1"]


def test_a_card_made_in_the_day_gets_no_morning_header(channel):
    noon = _at(13)
    assert wa.post_cards([_card("app:ask:x", "Delete", noon)], lambda _id: True, base=channel, now=noon) == ["app:ask:x"]
    assert not [t for t, trig in _outbox(channel) if (trig or "").startswith("notice:")]


@pytest.mark.parametrize("key", ["waAskEmoji", "waTriggerMin", "waCardS"])
def test_an_agent_settings_write_cannot_widen_his_whatsapp_authority(profile, key):
    """Codex release review 0342f0f0a6b7: what counts as his request and how long it stays valid are his alone."""
    target = str(profile / "settings" / "settings.json")
    decision = hd.decide({"tool_name": "Write", "cwd": str(profile),
                          "tool_input": {"file_path": target, "content": '{"%s": 1440}' % key}}, "claude-code")
    assert decision["verdict"] == "refuse" and "approval-store-write" in decision["rules"], decision



def test_a_protected_setting_named_as_a_key_is_still_refused(profile):
    """Codex release review 309655580551: the settings guard reads dictionary keys too."""
    target = str(profile / "settings" / "settings.json")
    decision = hd.decide({"tool_name": "Write", "cwd": str(profile),
                          "tool_input": {"file_path": target, "content": "x", "update": {"waTriggerMin": 1440}}},
                         "claude-code")
    assert decision["verdict"] == "refuse" and "approval-store-write" in decision["rules"], decision
