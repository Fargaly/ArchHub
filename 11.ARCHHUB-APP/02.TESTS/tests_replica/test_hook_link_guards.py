"""An agent can write inside ArchHub's state folder, so the hook never deletes, renames or writes through a link there
(Codex security review t1g-b9 #6): a junction at the hook trace folder or the settings folder is refused, and the
pending-ask markers are gone (Codex effects review 853be2354b30 #9). Also #9 (a malformed Read is blocked, not allowed)
and the Gemini ask (Gemini has no "ask": it is a deny naming the card).

Every folder and junction is made under the test's own temp state directory, never his.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[2] / "01.APP" / "nodelang" / "hook_decision.py"
KEPT = "permissions" + ".json"  # a file the settings owner holds; the name is split so this test file is not one

pytestmark = pytest.mark.skipif(os.name != "nt", reason="junctions are a Windows feature")


def _junction(link: Path, target: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, timeout=30)
    assert done.returncode == 0, done.stdout + done.stderr


def _victim(tmp_path) -> Path:
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / KEPT).write_text('{"kept": true}', encoding="utf-8")
    return victim


def _pending(session="s1"):
    return {"holds": {"app:ask:1": {"status": "pending", "asker": {"vendor": "claude-code", "session": session}}}}


def test_an_approvals_write_never_touches_a_pending_marker_even_a_linked_one(tmp_path):
    """Codex effects review 853be2354b30 #9: a marker name an agent links to another file (a hard link passes every
    link check) was written through. The pending-ask markers are removed (fail closed): an approvals write touches
    nothing under hooks, linked or not, and never removes a stale marker name or anything else there."""
    from nodelang import hook_decision
    from nodelang.hook_health import marker_name
    state = hook_decision.state_directory(os.environ)
    victim = _victim(tmp_path)
    folder = state / "hooks" / "pending-asks"
    folder.mkdir(parents=True)
    os.link(victim / KEPT, folder / marker_name("claude-code", "s1"))   # the pending asker's own marker name
    stale = folder / marker_name("claude-code", "old")
    stale.touch()
    before = os.stat(victim / KEPT).st_mtime_ns
    os.utime(victim / KEPT, ns=(before - 10 ** 9, before - 10 ** 9))
    before = os.stat(victim / KEPT).st_mtime_ns

    hook_decision._write_holds(hook_decision._ask_path(os.environ), _pending())

    # base 5f5cc4de6: the write touched the linked marker (its target's time moved) and removed the stale one (red)
    assert os.stat(victim / KEPT).st_mtime_ns == before
    assert (victim / KEPT).read_text(encoding="utf-8") == '{"kept": true}'
    assert sorted(p.name for p in folder.iterdir()) == sorted([marker_name("claude-code", "s1"), stale.name])


def test_an_approvals_write_never_deletes_or_writes_through_a_junctioned_marker_folder(tmp_path):
    from nodelang import hook_decision
    state = hook_decision.state_directory(os.environ)
    victim = _victim(tmp_path)
    _junction(state / "hooks" / "pending-asks", victim)

    hook_decision._write_holds(hook_decision._ask_path(os.environ), {"holds": {}})
    hook_decision._write_holds(hook_decision._ask_path(os.environ), _pending())

    # base b0c0a815: the sync followed the junction and unlinked the kept file (red), then wrote a marker into it
    assert sorted(p.name for p in victim.iterdir()) == [KEPT]
    assert (victim / KEPT).read_text(encoding="utf-8") == '{"kept": true}'


def test_an_approvals_write_never_touches_a_junctioned_hooks_folder(tmp_path):
    from nodelang import hook_decision
    state = hook_decision.state_directory(os.environ)
    victim = _victim(tmp_path)
    (victim / "pending-asks").mkdir()
    (victim / "pending-asks" / "settings.json").write_text("{}", encoding="utf-8")
    _junction(state / "hooks", victim)

    hook_decision._write_holds(hook_decision._ask_path(os.environ), {"holds": {}})

    assert (victim / "pending-asks" / "settings.json").is_file()
    assert sorted(p.name for p in (victim / "pending-asks").iterdir()) == ["settings.json"]


def test_an_approvals_write_removes_nothing_from_the_marker_folder(tmp_path):
    from nodelang import hook_decision
    from nodelang.hook_health import marker_name
    state = hook_decision.state_directory(os.environ)
    folder = state / "hooks" / "pending-asks"
    folder.mkdir(parents=True)
    stale = folder / marker_name("claude-code", "old")
    stale.touch()
    (folder / "notes.txt").write_text("not a marker", encoding="utf-8")

    hook_decision._write_holds(hook_decision._ask_path(os.environ), _pending())

    assert stale.exists()   # nothing under hooks is removed any more
    assert not (folder / marker_name("claude-code", "s1")).exists()   # and no marker is written (Codex 853be2354b30 #9)
    assert (folder / "notes.txt").is_file()  # base b0c0a815: unlinked (red)


def test_trace_never_writes_through_a_junctioned_trace_folder(tmp_path):
    from nodelang import hook_decision
    environment = {k: v for k, v in os.environ.items() if k != "ARCHHUB_HOOK_STATE"}
    victim = _victim(tmp_path)
    path = hook_decision._trace_path("session-1", environment)
    _junction(path.parent, victim)
    event = {"session": "session-1", "tool": "Read", "input": {"file_path": "x"}, "cwd": str(tmp_path)}

    _trifecta, _looping, status = hook_decision.trace_rules(event, "read", {"private": False, "untrusted": False},
                                                            environment)

    # still refused: a link at the trace folder fails closed as "linked" (effects r3 #7), nothing is written through it
    assert status.startswith("linked")
    assert sorted(p.name for p in victim.iterdir()) == [KEPT]  # base: the trace landed in victim (red)


def test_trace_still_written_with_a_link_planted_at_the_old_temp_name(tmp_path):
    from nodelang import hook_decision
    environment = {k: v for k, v in os.environ.items() if k != "ARCHHUB_HOOK_STATE"}
    victim = _victim(tmp_path)
    path = hook_decision._trace_path("session-2", environment)
    planted = path.with_suffix(".tmp")
    _junction(planted, victim)
    event = {"session": "session-2", "tool": "Read", "input": {"file_path": "x"}, "cwd": str(tmp_path)}

    _trifecta, _looping, status = hook_decision.trace_rules(event, "read", {"private": False, "untrusted": False},
                                                            environment)

    assert status == "ok" and path.is_file()  # base: the fixed temp name hit the planted link (red)
    assert planted.is_junction()  # never removed: it is not ArchHub's file
    assert sorted(p.name for p in victim.iterdir()) == [KEPT]


def test_settings_file_never_written_through_a_junctioned_settings_folder(tmp_path):
    from nodelang import hook_decision
    victim = _victim(tmp_path)
    _junction(hook_decision._settings_dir(os.environ), victim)

    with pytest.raises(OSError):
        hook_decision.write_permissions({}, os.environ)

    # base b0c0a815: the kept file in victim was replaced (red)
    assert (victim / KEPT).read_text(encoding="utf-8") == '{"kept": true}'
    assert sorted(p.name for p in victim.iterdir()) == [KEPT]


def test_gemini_ask_is_a_deny_naming_the_card():
    from nodelang import hook_decision
    decision = {"verdict": "ask", "rules": [], "notes": ["Edit outside the folder; confirm to run it."],
                "action": "write", "hold": "app:ask:abc123"}
    for vendor in ("gemini-cli", "antigravity"):
        out = hook_decision.render(decision, vendor)
        assert out["decision"] == "deny", out  # base b0c0a815: "ask", which Gemini does not hold (red)
        assert "app:ask:abc123" in out["reason"]
    refused = hook_decision.render({"verdict": "refuse", "rules": ["x"], "notes": []}, "gemini-cli")
    assert refused["decision"] == "deny" and "app:ask" not in refused["reason"]


ANSWER = "appro" + "val"  # the key of an Approve click, split so this file is not read as one


@pytest.mark.parametrize("payload", [
    {"tool_name": "Read", "tool_input": {"file_path": "notes.txt"}, ANSWER: "approve"},
    {"tool_name": "Read"},
])
def test_a_malformed_read_payload_is_blocked(tmp_path, payload):
    payload = {"session_id": "s", "cwd": str(tmp_path), "hook_event_name": "PreToolUse", **payload}
    done = subprocess.run([sys.executable, "-B", str(HOOK), "--vendor", "claude-code"],
                          input=json.dumps(payload).encode(), capture_output=True, timeout=120, env=dict(os.environ))
    # base b0c0a815: exit 0 with {} (the read continued) (red)
    assert done.returncode == 2, (done.returncode, done.stdout, done.stderr)
    out = json.loads(done.stdout)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
