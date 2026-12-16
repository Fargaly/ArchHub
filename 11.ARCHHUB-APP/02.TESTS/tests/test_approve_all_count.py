"""Founder option C: compiled Studio confirms and approves frozen selections, including nonrecoverable requests."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import pytest
from pathlib import Path

APP = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(APP / "02.TESTS" / "tests"))


def _hold(identity, at, who, session, title, triage):
    return {"id": identity, "input_digest": identity.split(":")[-1], "status": "pending", "at": at, "title": title,
            "who": who, "summary": "held", "asker": {"session": session}, "triage": triage,
            "replay": {"kind": "permit", "tool": "draft_email", "arguments": {"body": "held"}},
            "payload": {"action": "write", "what": title + " " + identity.split(":")[-1], "run": "echo held", "undo": "Yes."}}


@pytest.mark.parametrize("control", ["home-header", "home-group", "dock-header", "dock-group"])
def test_option_c_approve_all_includes_nonrecoverable_cards(tmp_path, monkeypatch, control):
    import winreg
    from test_task_session_roundtrip import _isolate, _Studio
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.run(["node", "--max-old-space-size=512", "03.TOOLS/packaging/compile_studio.cjs"], cwd=APP, check=True,
                   capture_output=True, timeout=180, creationflags=flags)
    cache = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "") or subprocess.check_output(  # the account's, not the test home
        ["node", "-p", "require('node:path').join(require('node:os').userInfo().homedir,'AppData/Local/ms-playwright')"],
        text=True, creationflags=flags).strip()
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Volatile Environment") as key:
        short = Path(winreg.QueryValueEx(key, "LOCALAPPDATA")[0]) / "Temp"
    _isolate(monkeypatch, tmp_path / "desk")
    browser_temp = tempfile.mkdtemp(prefix="ah-ac-", dir=short)  # Chromium's profile paths need a short folder
    from nodelang import hook_decision
    from nodelang.nograph_server import NoGraphServer
    monkeypatch.setattr(NoGraphServer, "_probe_hosts", staticmethod(lambda: []))
    state = tmp_path / "desk" / "LOCALAPPDATA" / "ArchHub"
    state.mkdir()
    recoverable = {"class": "unsure", "priority": "P1", "kind": "permission", "reason": "tool-ask",
                   "pathClass": "workspace", "recoverable": True, "founderData": False}
    send = {"class": "real", "priority": "P1", "kind": "approval", "reason": "send", "pathClass": "unknown",
            "recoverable": False, "founderData": False}
    bulk = ["app:ask:fix%d" % number for number in range(3)]
    holds = {identity: _hold(identity, time.time() - 60 + number, "Claude", "session-a", "Edit", recoverable)
             for number, identity in enumerate(bulk)}
    holds["app:ask:mail"] = _hold("app:ask:mail", time.time(), "Codex", "session-b", "Send", send)
    holds["app:ask:mail"]["replay"]["tool"] = "send_email"
    unsure = "app:ask:unsure"
    holds[unsure] = _hold(unsure, time.time(), "Codex", "session-c", "Run", recoverable)
    holds[unsure]["replay"] = {"kind": "permit", "tool": "Bash", "arguments": {"command": "echo held"}}
    store = hook_decision._ask_path(os.environ)
    store.parent.mkdir(parents=True, exist_ok=True)
    hook_decision._write_holds(store, {"revision": 1, "holds": holds})
    [group] = hook_decision.ask_groups()
    assert group["bulkApprove"] is True and sorted(m["id"] for m in group["members"]) == bulk

    server = NoGraphServer(state).start()
    client = _Studio(server)
    try:
        task = client.workshop("createTask", "Door schedule release")["taskId"]  # the session whose Canvas has the dock
        client.workshop("openTaskGraph", task)
        done = subprocess.run(["node", "02.TESTS/tests_js/approve_all_count_live.cjs"], cwd=APP, capture_output=True,
                              text=True, encoding="utf-8", timeout=300, creationflags=flags,
                              input=json.dumps({"url": server.public_url, "cookie": server._cookie_token, "task": task,
                                                "browserCache": cache, "control": control, "bulk": bulk, "send": "app:ask:mail", "unsure": unsure,
                                                "shots": os.environ.get("ARCHHUB_APPROVE_COUNT_SHOT", "")}),
                              env={**os.environ, "TEMP": browser_temp, "TMP": browser_temp})
        assert done.returncode == 0 and "APPROVECOUNT OK" in done.stdout, done.stdout + done.stderr
        assert {card["id"]: card["status"] for card in hook_decision.ask_reviews()} == {
            **{identity: "approved" for identity in bulk}, "app:ask:mail": "pending" if control.endswith("group") else "approved", unsure: "pending" if control.endswith("group") else "approved"}
    finally:
        client.close()
        server.close()
        shutil.rmtree(browser_temp, ignore_errors=True)
