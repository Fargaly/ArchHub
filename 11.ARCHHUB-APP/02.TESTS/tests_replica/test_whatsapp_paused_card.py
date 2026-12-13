"""WhatsApp approvals paused: his one-click recovery on Home (B13's whatsapp_link recovery, wired by B9d).

The compiled Studio from a temp profile in headless Chromium, with B13's three functions stubbed (approvals_paused_notice,
founder_candidates, confirm_founders; the stub keeps confirm_founders' own rule: only the running app's capability).
Paused -> a Home card with the ids as phone numbers (raw ids under Advanced), "These numbers are mine" -> the card
resolves. An agent POST to the same route without his Studio session is refused and records nothing.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from http.client import HTTPConnection
from pathlib import Path

APP = Path(__file__).resolve().parents[2]
IDS = ["201001234567:12@s.whatsapp.net", "98765432101234@lid"]


def _stub(monkeypatch):
    """B13's recovery, as its contract says: paused while no confirmed founder; confirm needs the app's capability."""
    from nodelang import hook_decision, whatsapp_link
    confirmed = []

    def confirm(capability, base=None):
        if not hook_decision._holds_capability(capability):
            raise ValueError("Only your click in ArchHub confirms your WhatsApp numbers.")
        confirmed.extend(IDS)
        return {"recorded": sorted(IDS)}
    monkeypatch.setattr(whatsapp_link, "approvals_paused_notice",
                        lambda base=None: "" if confirmed else "WhatsApp approvals paused: confirm your numbers in Studio",
                        raising=False)
    monkeypatch.setattr(whatsapp_link, "founder_candidates", lambda base=None: list(IDS), raising=False)
    monkeypatch.setattr(whatsapp_link, "confirm_founders", confirm, raising=False)
    return confirmed


def test_the_card_shows_numbers_and_refuses_a_confirm_without_the_apps_capability(monkeypatch):
    from nodelang import nograph_server, whatsapp_link
    confirmed = _stub(monkeypatch)
    [card] = nograph_server._whatsapp_paused()
    assert card["title"] == "WhatsApp approvals paused" and card["notice"]["action"] == "confirm-numbers"
    assert card["notice"]["numbers"] == ["+201001234567", "A linked number (private id)"]
    assert card["notice"]["detail"] == "Linked ids: " + ", ".join(IDS)
    import pytest
    with pytest.raises(ValueError, match="Only your click"):
        whatsapp_link.confirm_founders(None)        # an agent holds no capability
    assert confirmed == []


def test_paused_card_click_resolves_on_the_built_studio_and_an_agent_post_is_refused(tmp_path, monkeypatch):
    import winreg
    sys.path.insert(0, str(APP / "02.TESTS" / "tests"))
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
    browser_temp = tempfile.mkdtemp(prefix="ah-wa-", dir=short)  # Chromium's profile paths need a short folder
    from nodelang.nograph_server import NoGraphServer
    monkeypatch.setattr(NoGraphServer, "_probe_hosts", staticmethod(lambda: []))
    confirmed = _stub(monkeypatch)
    state = tmp_path / "desk" / "LOCALAPPDATA" / "ArchHub"
    state.mkdir()
    server = NoGraphServer(state).start()
    client = _Studio(server)
    try:
        # An agent on this PC POSTs the same route without his Studio session: refused, nothing recorded.
        agent = HTTPConnection("127.0.0.1", server.port)
        agent.request("POST", "/api/universal/workshop", json.dumps(
            {"action": "data-api", "function": "confirmWhatsAppNumbers", "args": []}).encode("utf-8"),
            {"Content-Type": "application/json"})
        answer = agent.getresponse()
        answer.read()
        agent.close()
        assert answer.status == 403 and confirmed == []
        done = subprocess.run(["node", "02.TESTS/tests_js/whatsapp_paused_live.cjs"], cwd=APP, capture_output=True,
                              text=True, encoding="utf-8", timeout=300, creationflags=flags,
                              input=json.dumps({"url": server.public_url, "cookie": server._cookie_token, "browserCache": cache,
                                                "ids": IDS, "numbers": ["+201001234567", "A linked number (private id)"],
                                                "shots": os.environ.get("ARCHHUB_WA_PAUSED_SHOT", "")}),
                              env={**os.environ, "TEMP": browser_temp, "TMP": browser_temp})
        assert done.returncode == 0 and "WAPAUSED OK" in done.stdout, done.stdout + done.stderr
        assert confirmed == IDS                     # his click, through the app's capability, recorded exactly these
    finally:
        client.close()
        server.close()
        shutil.rmtree(browser_temp, ignore_errors=True)
