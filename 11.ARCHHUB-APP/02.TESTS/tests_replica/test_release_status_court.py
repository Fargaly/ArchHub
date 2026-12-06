"""Release status coherence court on a built app folder (brief rule 31).

The court lays out an app folder the way the installer does (BUILD_ID beside nodelang with the compiled
Studio), serves a loopback release feed (ARCHHUB_UPDATE_FEED, the updater's own test feed), and starts the
app's server from that folder in an isolated profile. Then it changes the status at its owner, the BUILD_ID
file the updater writes, and requires every surface to show the new answer with no restart of any reader:
the Studio Home news block and its update route (one open page, never reloaded), the release.status MCP
tool, the release.status canvas node, and the Cockpit's host read (cloud_relay).
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading

import pytest

APP = Path(__file__).resolve().parents[2]
NOWINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SHA = "b" * 64
SERVER = r"""
import sys, time
from pathlib import Path
from nodelang.nograph_server import NoGraphServer
NoGraphServer._probe_hosts = staticmethod(lambda: [])
server = NoGraphServer(Path(sys.argv[1])).start()
print(server.public_url, server._cookie_token, flush=True)
sys.stdin.read()
server.close()
"""
READERS = r"""
import asyncio, json
from nodelang import native_agent_mcp, canvas_documents, cloud_relay
def mcp():
    answer = asyncio.run(native_agent_mcp.build_server(mailbox_call=lambda *a, **k: {}).call_tool("release.status", {}))
    return (answer[1] if isinstance(answer, tuple) else json.loads(answer[0].text))["line"]
seen = {}
for name, read in (("mcp", mcp), ("node", lambda: canvas_documents.run_thing("release.status", {}, {})[0]["line"]),
                   ("cockpit", lambda: cloud_relay.host_read("release.status", {})["line"])):
    try:
        seen[name] = read()
    except Exception as missing:
        seen[name] = "MISSING %s: %s" % (type(missing).__name__, str(missing)[:120])
print(json.dumps(seen))
"""


def _feed(build_id):
    class Feed(BaseHTTPRequestHandler):
        def do_GET(self):
            port = self.server.server_address[1]
            body = "## Build\nBUILD_ID: %s\nBUILT_AT: 2026-12-06T12:00:00Z\nSHA256 ArchHub-Setup-0.exe: %s\n" % (build_id, SHA)
            data = json.dumps({"tag_name": "build-" + build_id, "draft": False, "prerelease": False, "body": body,
                               "assets": [{"name": "ArchHub-Setup-0.exe", "size": 10, "browser_download_url":
                                           "http://127.0.0.1:%d/download/ArchHub-Setup-0.exe" % port}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            return
    server = ThreadingHTTPServer(("127.0.0.1", 0), Feed)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_changing_the_build_at_its_owner_reaches_every_surface_live(tmp_path):
    if not (APP / "01.APP" / "nodelang" / "studio" / "compiled" / "manifest.json").is_file():
        pytest.fail("compile the Studio first (npm run build:studio): the court runs on the built Studio")
    root = tmp_path / "ArchHub"
    for folder in ("nodelang", "app"):   # the installed layout: %LOCALAPPDATA%\ArchHub\{BUILD_ID, nodelang, app}
        shutil.copytree(APP / "01.APP" / folder, root / folder, ignore=shutil.ignore_patterns("__pycache__"))
    (root / "BUILD_ID").write_text("court-build-1", encoding="utf-8")
    feed = _feed("court-build-2")
    env = dict(os.environ)
    for name in ("USERPROFILE", "HOME", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP"):
        (tmp_path / "profile" / name).mkdir(parents=True, exist_ok=True)
        env[name] = str(tmp_path / "profile" / name)
    state = tmp_path / "profile" / "LOCALAPPDATA" / "ArchHub"
    state.mkdir(exist_ok=True)
    env.update({"ARCHHUB_TEST_STATE_DIR": str(state), "ARCHHUB_TEST_NO_OPEN": "1",
                "WORKSHOP_STATE_DIR": str(state / "workshop"), "PYTHONPATH": str(root),
                "ARCHHUB_UPDATE_FEED": "http://127.0.0.1:%d/latest" % feed.server_address[1],
                "GH_TOKEN": "court-not-a-token", "PYTHONUSERBASE": os.environ.get("PYTHONUSERBASE", "")})
    home = subprocess.check_output(["node", "-p", "require('node:os').userInfo().homedir"], text=True,
                                   creationflags=NOWINDOW).strip()
    browser_cache = os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or str(Path(home) / "AppData" / "Local" / "ms-playwright")
    # Chromium's profile folder overflows MAX_PATH under the deep test folder: a short disposable one, removed below.
    browser_temp = tempfile.mkdtemp(prefix="ahrs", dir=str(Path(home) / "AppData" / "Local" / "Temp"))
    shots = Path(os.environ.get("ARCHHUB_COURT_SHOTS", str(tmp_path)))
    server = subprocess.Popen([sys.executable, "-c", SERVER, str(state)], cwd=root, env=env, text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, creationflags=NOWINDOW)
    studio = None
    rows = []
    try:
        url, cookie = server.stdout.readline().split()
        studio = subprocess.Popen(["node", str(APP / "02.TESTS" / "tests_js" / "release_status_court.cjs")],
                                  cwd=APP, env={**env, "NODE_PATH": str(APP / "node_modules"), "TEMP": browser_temp,
                                                "TMP": browser_temp}, text=True,
                                  encoding="utf-8", stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  creationflags=NOWINDOW)
        studio.stdin.write(json.dumps({"url": url, "cookie": cookie, "browserCache": browser_cache}) + "\n")
        studio.stdin.flush()

        def surfaces(name, line):
            studio.stdin.write(json.dumps({"name": name, "line": line, "timeoutMs": 30000,
                                           "shot": str(shots / ("release-court-%s.png" % name))}) + "\n")
            studio.stdin.flush()
            seen = json.loads(studio.stdout.readline() or '{"fatal": "the Studio court ended"}')
            if "fatal" in seen:
                pytest.fail("Studio court: " + seen["fatal"][:1500])
            readers = json.loads(subprocess.run([sys.executable, "-c", READERS], cwd=root, env=env, text=True,
                                                capture_output=True, timeout=120, creationflags=NOWINDOW,
                                                check=True).stdout.strip().splitlines()[-1])
            row = {"step": name, "expected": line, "studio_home": line in seen["home"], "studio_route": seen["route"] == line,
                   **{key: value == line for key, value in readers.items()}, "page_reloads": seen["reloads"],
                   "page_errors": seen["errors"], "ms": seen["ms"], "route_said": seen["route"], "readers_said": readers}
            rows.append(row)
            print("COURT " + json.dumps(row))
            return row

        before = surfaces("before", "Installed build court-build-1. Latest release is court-build-2.")
        (root / "BUILD_ID").write_text("court-build-2", encoding="utf-8")   # what the updater's install writes
        after = surfaces("after", "Installed build court-build-2 is the latest release.")
        for row in (before, after):
            lagging = [key for key in ("studio_home", "studio_route", "mcp", "node", "cockpit") if row[key] is not True]
            assert not lagging, "lags: %s (%s)" % (", ".join(lagging), row["step"])
            assert row["page_reloads"] == 0 and row["page_errors"] == [], row
        assert server.poll() is None, "the server was never restarted"
    finally:
        if studio is not None:
            if studio.poll() is None:
                studio.stdin.write(json.dumps({"done": True}) + "\n")
                studio.stdin.close()
            try:
                studio.wait(timeout=60)
            except subprocess.TimeoutExpired:
                studio.kill()
        server.stdin.close()
        try:
            server.wait(timeout=60)
        except subprocess.TimeoutExpired:
            server.kill()
        feed.shutdown()
        shutil.rmtree(browser_temp, ignore_errors=True)
