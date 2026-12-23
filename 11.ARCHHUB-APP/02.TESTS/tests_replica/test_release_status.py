"""Release status is one integration: one owner (quiet_update.release_status) answers what is published,
what this PC runs, the updater's phase and the next release train; the MCP tool, the canvas node, the
Studio's update read and the cloud host read all return that same answer.

Founder (R122, asked 35 times): he wants to see the app on his machine, the release on GitHub, and what
old installs get, without anyone assembling it by hand in chat.
"""
import asyncio
import io
import json
import time

import pytest

from nodelang import quiet_update as qu

SHA = "a" * 64


def _github(build_id, tag=None):
    tag = tag or "build-" + build_id
    body = "## Build\nBUILD_ID: %s\nBUILT_AT: 2026-12-06T10:00:00Z\nSHA256 %s: %s\n" % (build_id, qu.ASSET_NAME, SHA)
    data = {"tag_name": tag, "draft": False, "prerelease": False, "body": body,
            "assets": [{"name": qu.ASSET_NAME, "size": 1000,
                        "browser_download_url": "https://github.com/Fargaly/ArchHub/releases/download/%s/%s"
                        % (tag, qu.ASSET_NAME)}]}

    class Answer(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def opener(request, timeout=None):
        opener.timeouts.append(timeout)
        return Answer(json.dumps(data).encode())
    opener.timeouts = []
    return opener


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.delenv("ARCHHUB_UPDATE_FEED", raising=False)
    monkeypatch.setenv("GH_TOKEN", "test-not-a-token")
    qu._RELEASE_SEEN.clear()
    qu._RELEASE_READING.clear()
    yield
    qu._RELEASE_SEEN.clear()


def _app(tmp_path, build):
    app = tmp_path / "app"
    app.mkdir(exist_ok=True)
    (app / "BUILD_ID").write_text(build, encoding="utf-8")
    state = tmp_path / "state"
    (state / "updates").mkdir(parents=True, exist_ok=True)
    return state, app


TRAIN = [{"title": "Release", "status": "open", "updated_at": "2026-12-06T10:57:30"},
         {"title": "Release 20261206-1500-abc1234: staged, ETA ~16:30", "status": "open",
          "updated_at": "2026-12-06T10:56:10"},
         {"title": "Release 20261101-old: shipped", "status": "done", "updated_at": "2026-11-01T00:00:00"},
         # The Workshop reader shows done work in its own words; a finished train is never "next".
         {"title": "Release 20261205-shipped: installed", "status": "DONE", "updated_at": "2026-12-06T11:59:00"}]


def test_one_answer_installed_published_updater_and_train(tmp_path):
    state, app = _app(tmp_path, "20261205-1421-28687bb")
    answer = qu.release_status(state, app, _github("20261206-0900-1111111"), train_rows=TRAIN)
    assert answer["installed"] == "20261205-1421-28687bb"
    assert answer["published"]["build_id"] == "20261206-0900-1111111"
    assert answer["published"]["tag"] == "build-20261206-0900-1111111"
    assert answer["up_to_date"] is False
    assert answer["updater"]["phase"] == "none"
    assert answer["train"] == {"title": "Release 20261206-1500-abc1234: staged, ETA ~16:30", "eta": "16:30",
                               "status": "open"}
    assert answer["line"] == ("Installed build 20261205-1421-28687bb. Latest release is 20261206-0900-1111111."
                              " Next release: Release 20261206-1500-abc1234: staged, ETA ~16:30 (by ~16:30).")


def test_a_new_build_id_shows_on_the_next_read_with_no_restart(tmp_path):
    state, app = _app(tmp_path, "old-build")
    opener = _github("new-build")
    assert qu.release_status(state, app, opener, train_rows=[])["up_to_date"] is False
    (app / "BUILD_ID").write_text("new-build", encoding="utf-8")   # the updater installed it
    answer = qu.release_status(state, app, opener, train_rows=[])
    assert answer["installed"] == "new-build" and answer["up_to_date"] is True
    assert answer["line"] == "Installed build new-build is the latest release."
    assert len(opener.timeouts) == 1, "GitHub is read once per cache window, the local build every time"


def test_staged_update_is_named_and_the_installer_is_not_hashed(tmp_path, monkeypatch):
    state, app = _app(tmp_path, "old-build")
    (state / "updates" / "staged.json").write_text(json.dumps(
        {"build_id": "new-build", "sha256": SHA, "phase": "staged"}), encoding="utf-8")
    monkeypatch.setattr(qu, "_digest", lambda *a: pytest.fail("a status read must never hash the installer"))
    answer = qu.release_status(state, app, _github("new-build"), train_rows=[])
    assert answer["updater"] == {"phase": "staged", "build_id": "new-build", "automatic": True, "held": "", "waited": ""}
    assert answer["line"] == ("Installed build old-build. Latest release new-build is downloaded"
                              " and installs on the next restart, with agents connected.")
    monkeypatch.setattr(qu, "automatic_updates", lambda state_dir: False)  # Settings > Updates > Ask me first
    asked = qu.release_status(state, app, _github("new-build"), train_rows=[])
    assert asked["updater"]["automatic"] is False
    assert asked["line"] == ("Installed build old-build. Latest release new-build is downloaded; press Update to install it.")
    # The updater's bounded wait for busy agents is part of its phase; a hold by an ended process no longer holds.
    qu.append_update_log(state, "update: waited 10 s for agent connectors; going ahead, their supervisors "
                                "reconnect after Setup: pid 7: 1 call(s) in flight")
    data = json.loads((state / "updates" / "staged.json").read_text(encoding="utf-8"))
    import psutil
    ended = max(psutil.pids()) + 4096
    while psutil.pid_exists(ended):
        ended += 4
    (state / "updates" / "staged.json").write_text(json.dumps(
        {**data, "auto_held": "runtime process %d refused termination" % ended}), encoding="utf-8")
    updater = qu.release_status(state, app, _github("new-build"), train_rows=[])["updater"]
    assert updater["waited"].startswith("waited 10 s for agent connectors; going ahead") and updater["held"] == ""


def test_a_slow_github_never_holds_the_answer_past_the_budget(tmp_path, monkeypatch):
    monkeypatch.setitem(qu.RELEASE_STATUS_NODE["params"], "budget_seconds", 0.3)
    state, app = _app(tmp_path, "this-build")

    def slow(request, timeout=None):
        time.sleep(2)
        raise OSError("late")
    started = time.monotonic()
    answer = qu.release_status(state, app, slow, train_rows=[])
    assert time.monotonic() - started < 1.5
    assert answer["published"] is None and answer["up_to_date"] is None
    assert answer["installed"] == "this-build"
    assert answer["line"].startswith("Installed build this-build. The latest release could not be read (")


def test_the_mcp_tool_is_a_read_and_returns_the_owner_answer(monkeypatch):
    from nodelang import native_agent_mcp as native
    from nodelang.command_registry import describe_agent_tools
    monkeypatch.setattr(qu, "release_status", lambda *a, **k: {"ok": True, "line": "from the owner"})
    server = native.build_server(mailbox_call=lambda *args, **kwargs: {})
    tools = {tool.name: tool for tool in asyncio.run(server.list_tools())}
    assert tools["release.status"].annotations.readOnlyHint is True
    answer = asyncio.run(server.call_tool("release.status", {}))
    body = answer[1] if isinstance(answer, tuple) else json.loads(answer[0].text)
    assert body == {"ok": True, "line": "from the owner"}
    row = next(r for r in describe_agent_tools(server._tool_manager.list_tools()) if r["id"] == "agent.release.status")
    assert row["read_only"] is True and row["effect"] is False and row["approve"] is False


def test_the_canvas_node_and_library_card_read_the_same_owner(monkeypatch):
    from nodelang import canvas_documents
    monkeypatch.setattr(qu, "release_status", lambda *a, **k: {
        "installed": "b1", "published": {"build_id": "b2"}, "up_to_date": False,
        "updater": {"phase": "none"}, "train": None, "line": "Installed build b1. Latest release is b2."})
    spec = canvas_documents.THING_ENGINES["release.status"]
    assert spec["pure"] is True
    outputs, shown = canvas_documents.run_thing("release.status", {}, {})
    assert outputs == {"installed": "b1", "latest": "b2", "up_to_date": False, "phase": "none", "train": "",
                       "line": "Installed build b1. Latest release is b2."}
    assert shown == "Installed build b1. Latest release is b2."
    assert any(item["engine"] == "release.status" for item in canvas_documents.thing_items())


def test_the_studio_update_read_and_the_cloud_host_read_carry_it(monkeypatch):
    from types import SimpleNamespace
    from nodelang import application_update, cloud_relay
    seen = []
    monkeypatch.setattr(qu, "release_status", lambda *a, **k: seen.append(a) or {"line": "owner says"})
    update = SimpleNamespace(state_dir="S", app_dir="A", status=lambda: {"ok": True, "state": "idle"})
    answer = application_update.application_update_status(SimpleNamespace(application_update=update))
    assert answer == {"ok": True, "state": "idle", "release": {"line": "owner says"}} and seen[-1] == ("S", "A")
    assert "release.status" in cloud_relay.HOST_READ_TOOLS
    assert cloud_relay.host_read("release.status", {}) == {"line": "owner says"}


def test_the_integration_entry_follows_the_layer_contract():
    entry = qu.INTEGRATION
    assert entry["id"] == "release.status" and entry["account"] == "none" and entry["node"] == "release.status"
    assert [tool["name"] for tool in entry["tools"]] == ["release.status"]
    assert entry["tools"][0]["op"] == "read" and entry["tools"][0]["class"] == "read"
