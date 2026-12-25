"""A claimed remote call is gated here, and the caller joins the Workshop by name.

The cloud queues host-effect and workshop-call rows. This PC claims them on the
existing outbound relay. host.exec passes hook_decision.decide() before any
engine runs. A Workshop send is stored as mcp-<client> and a later read of that
mailbox sees the addressed line.

Run: python -m pytest 02.TESTS/tests_replica/test_remote_agents_relay.py -q
"""
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from nodelang.cloud_relay import CloudRelay, McpWorkshopAgents


class _Cloud(BaseHTTPRequestHandler):
    tasks, claims, results = [], [], []

    def log_message(self, *_a):
        pass

    def _json(self, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path.endswith("/agent-tasks/claim"):
            _Cloud.claims.append(json.loads(raw))
            return self._json({"ok": True, "task": _Cloud.tasks.pop(0) if _Cloud.tasks else None})
        if self.path.endswith("/result"):
            _Cloud.results.append(json.loads(raw))
            return self._json({"ok": True})
        return self._json({"ok": False})


@pytest.fixture
def cloud():
    for held in (_Cloud.tasks, _Cloud.claims, _Cloud.results):
        held[:] = []
    server = HTTPServer(("127.0.0.1", 0), _Cloud)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d" % server.server_port
    server.shutdown()
    server.server_close()


def _env(root, mode):
    """Permissions and hook trace stay in this test directory."""
    settings = root / "ArchHub" / "settings"
    settings.mkdir(parents=True)
    (settings / "permissions.json").write_text(json.dumps({
        "runMode": mode, "tools": {},
    }), encoding="utf-8")
    hook = root / "hook-decision"
    hook.mkdir()
    (root / "tmp").mkdir()
    return {
        "LOCALAPPDATA": str(root),
        "USERPROFILE": str(root),
        "HOME": str(root),
        "TEMP": str(root / "tmp"),
        "TMP": str(root / "tmp"),
        "ARCHHUB_HOOK_STATE": str(hook),
        "PATH": os.environ.get("PATH", ""),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", r"C:\Windows"),
     'APPDATA': str(root)}


def _relay(base, root, mode, **kw):
    environment = _env(root, mode)
    tools = kw.pop("tools", None)
    review = kw.pop("review", False)
    if tools:  # his Allowed, signed by the Settings route as Settings > Hooks saves it. A relayed call is asked from
        # another machine, so it keeps Review before sharing whatever he Allowed (design owner): a relayed host call he
        # Allowed runs only with that switch off, as he would set it.
        import founder_decision
        from nodelang.hook_decision import write_permissions
        write_permissions({"tools": tools, "reviewBeforeSharing": review}, environment,
                          capability=founder_decision.CAPABILITY)
    return CloudRelay(
        base_url=base, token="t",
        respond=lambda utterance: {},
        execute=lambda utterance: {},
        environment=environment,
        **kw,
    )


def test_a_relayed_host_call_he_allowed_keeps_review_before_sharing(cloud, tmp_path):
    """Design owner (Codex effects judge c5b633f161a4): his host Allowed covers a host write whose effect stays on his
    PC; a call claimed through the relay from another machine keeps the sharing card whatever he Allowed."""
    ran = []
    effect = lambda tool, a: ran.append(tool) or {"ok": True}
    _Cloud.tasks[:] = [{"id": "relayed", "kind": "host-effect", "directive": _effect(
        args={"engine": "revit.verb", "params": {"operation": "revit.list_walls"}})}]
    out = _relay(cloud, tmp_path, "Accept edits", tools={"host.exec": "Allowed", "revit": "Allowed"}, review=True,
                 host_effect=effect).poll_once()
    body = json.loads(_Cloud.results[-1]["result"])
    assert out["ok"] is True and ran == [], out
    assert body["held"] is True and body["rules"] == ["review-before-sharing"], body


def _effect(tool="host.exec", args=None):
    return json.dumps({"tool": tool, "args": {} if args is None else args})


def test_a_claimed_host_exec_is_held_while_ask_first(cloud, tmp_path):
    ran = []
    _Cloud.tasks[:] = [{"id": "ask", "kind": "host-effect", "directive": _effect(
        args={"engine": "max.exec", "params": {"code": "$.wirecolor = red"}})}]
    out = _relay(cloud, tmp_path, "Ask first",
                 host_effect=lambda tool, args: ran.append((tool, args)) or {"ok": True}).poll_once()
    assert out["ok"] is True and ran == []
    body = json.loads(_Cloud.results[-1]["result"])
    assert body["held"] is True and body["verdict"] == "ask" and body["ran"] is False
    assert body["tool"] == "host.exec"


def test_a_claimed_host_exec_is_held_when_accept_edits_and_runs_when_he_allowed_it(cloud, tmp_path):
    """aecf4424: a host write asks in every run mode; founder 2026-12-01: his Allowed for the tool runs it."""
    ran = []
    effect = lambda tool, args: ran.append((tool, dict(args))) or {"ok": True, "ran": True}
    _Cloud.tasks[:] = [{"id": "ask", "kind": "host-effect", "directive": _effect(
        args={"engine": "max.exec", "params": {"code": "$.wirecolor = red"}})}]
    out = _relay(cloud, tmp_path / "ask", "Accept edits", host_effect=effect).poll_once()
    body = json.loads(_Cloud.results[-1]["result"])
    assert out["ok"] is True and ran == []
    assert body["held"] is True and body["ran"] is False and body["rules"] == ["host-effect-approval"]
    _Cloud.tasks[:] = [{"id": "allow", "kind": "host-effect", "directive": _effect(
        args={"engine": "max.exec", "params": {"code": "$.wirecolor = red"}})}]
    out = _relay(cloud, tmp_path / "allowed", "Accept edits", tools={"host.exec": "Allowed"},
                 host_effect=effect).poll_once()
    assert out["ok"] is True
    assert ran == [("host.exec", {"engine": "max.exec", "params": {"code": "$.wirecolor = red"}})]
    assert json.loads(_Cloud.results[-1]["result"])["ran"] is True


def test_a_claimed_host_read_runs_with_no_card_and_no_tool_rule(cloud, tmp_path):
    """Founder: reads never ask (STANDINGAPPROVALS: verified host-model reads proceed)."""
    ran = []
    _Cloud.tasks[:] = [{"id": "read", "kind": "host-effect", "directive": _effect(
        args={"engine": "revit.info", "params": {}})}]
    out = _relay(cloud, tmp_path, "Ask first",
                 host_effect=lambda tool, args: ran.append(args) or {"ok": True, "ran": True}).poll_once()
    assert out["ok"] is True and ran == [{"engine": "revit.info", "params": {}}], out
    assert json.loads(_Cloud.results[-1]["result"])["ran"] is True


@pytest.mark.parametrize("tools", [None, {"host.exec": "Allowed"}], ids=["unset", "allowed"])
def test_a_claimed_host_exec_refuses_client_data(cloud, tmp_path, tools):
    """His Allowed never lets client data out: the refusal runs before any run mode or tool rule."""
    ran = []
    effect = lambda tool, args: ran.append(tool) or {"ok": True}
    _Cloud.tasks[:] = [{"id": "priv", "kind": "host-effect", "directive": _effect(
        args={"engine": "revit.info", "params": {"path": r"D:\20.CLIENTS\plan.rvt"}})}]
    out = _relay(cloud, tmp_path, "Accept edits", tools=tools, host_effect=effect).poll_once()
    assert out["ok"] is False and ran == []
    assert "client-data-going-public" in out["result"]
    assert _Cloud.results[-1]["ok"] is False


@pytest.mark.parametrize("args", [
    {"engine": "rhino.delete_objects", "params": {"ids": [1, 2]}},
    {"engine": "max.exec", "params": {"code": "resetMaxFile #noPrompt"}},
    {"engine": "max.exec", "params": {"code": 'saveMaxFile @"C:\\scene.max"'}},
], ids=["delete-engine", "reset-code", "save-code"])
def test_an_allowed_host_write_that_deletes_or_overwrites_still_asks(cloud, tmp_path, args):
    """Coordinator e81cf: his Allowed skips only the generic Review before sharing ask; under Run, ask for risky (the
    default here) a delete, reset or save on a program with no effect check is held on the Approve card."""
    ran = []
    effect = lambda tool, a: ran.append(tool) or {"ok": True}
    _Cloud.tasks[:] = [{"id": "risky", "kind": "host-effect", "directive": _effect(args=args)}]
    out = _relay(cloud, tmp_path, "Accept edits", tools={"host.exec": "Allowed"}, host_effect=effect).poll_once()
    body = json.loads(_Cloud.results[-1]["result"])
    assert out["ok"] is True and ran == [], out
    assert body["held"] is True and body["ran"] is False and body["rules"] == ["risky-action"], body


@pytest.mark.parametrize("tool, key", [("host.exec", "engine"), ("connector.call", "name")])
def test_a_relay_effect_the_program_held_itself_is_his_card_and_his_approval_runs_it_once(
        cloud, tmp_path, monkeypatch, tool, key):
    """Coordinator e81cf (Codex on B11): B11's bridge hold on the relay route is his Approve card for that exact call
    ("Needs you", the card in the answer), never ok with nothing to approve; his Approve runs it once, as a release,
    through the card's remote replay (the existing hook_decision._release_ask path)."""
    import founder_decision
    from nodelang import cloud_relay
    from nodelang.hook_decision import _RELEASING, ask_reviews
    held = {"ok": True, "out": {"ok": False, "held": "risky-action", "deleted_count": 2, "categories": ["Walls"],
                                "attempted": True}}
    released = []
    monkeypatch.setattr(cloud_relay, "run_remote_effect", lambda name, args, **kw: released.append(
        (name, dict(args), bool(_RELEASING.get(False)))) or {"ok": True, "committed": True})
    args = {key: "revit.verb", "params": {"code": "result = Doc.Title;"}}
    relay = _relay(cloud, tmp_path, "Accept edits", tools={tool: "Allowed"}, host_effect=lambda name, a: held)
    _Cloud.tasks[:] = [{"id": "held", "kind": "host-effect", "directive": _effect(tool, args)}]
    relay.poll_once()
    body = json.loads(_Cloud.results[-1]["result"])
    assert body["held"] is True and body["ran"] is False and body["hold"], body
    cards = ask_reviews(relay.environment)
    assert [card["id"] for card in cards] == [body["hold"]] and "delete 2 elements" in json.dumps(cards)  # B11 effect_summary wording
    founder_decision.ask_apply(cards[0]["id"], cards[0]["input_digest"], "approve", relay.environment)
    assert released == [(tool, args, True)]
    try:  # decided once: a second approval runs nothing
        founder_decision.ask_apply(cards[0]["id"], cards[0]["input_digest"], "approve", relay.environment)
    except Exception:  # noqa: BLE001 - a refusal is also fine; only a second run is not
        pass
    assert len(released) == 1


def test_an_allowed_revit_delete_is_held_on_the_card_like_every_program(cloud, tmp_path):
    """Effects review 853be2354b30 #3 (design owner: remove, fail closed): the program-wide Revit route is removed;
    an Allowed Revit delete is held on the Approve card, as on every program."""
    ran = []
    effect = lambda tool, a: ran.append(tool) or {"ok": True}
    _Cloud.tasks[:] = [{"id": "revit", "kind": "host-effect", "directive": _effect(
        args={"engine": "revit.verb", "params": {"code": "Doc.Delete(new ElementId(7));"}})}]
    out = _relay(cloud, tmp_path, "Accept edits", tools={"host.exec": "Allowed"}, host_effect=effect).poll_once()
    body = json.loads(_Cloud.results[-1]["result"])
    assert out["ok"] is True and ran == [], out
    assert body["held"] is True and body["ran"] is False and body["rules"] == ["risky-action"], body


@pytest.mark.parametrize("args, tools, expected", [
    # Codex B8 P1: a revit Allowed must not admit a Max engine that names revit as its host
    ({"host": "revit", "engine": "max.exec", "params": {"code": "print 1"}}, {"revit": "Allowed"}, "host-mismatch"),
    # the engine's own program Off is honoured even when the call names no host
    ({"engine": "max.exec", "params": {"code": "print 1"}}, {"revit": "Allowed", "max": "Off"}, "tool-off"),
], ids=["mismatch", "engine-off"])
def test_a_program_allowed_is_bound_to_the_engine_that_runs(cloud, tmp_path, args, tools, expected):
    ran = []
    effect = lambda tool, a: ran.append(tool) or {"ok": True}
    _Cloud.tasks[:] = [{"id": "bound", "kind": "host-effect", "directive": _effect(args=args)}]
    out = _relay(cloud, tmp_path, "Accept edits", tools=tools, host_effect=effect).poll_once()
    assert out["ok"] is False and ran == [], out
    assert "ArchHub refused" in out["result"] and expected in out["result"], out


@pytest.mark.parametrize("args, expected", [
    ({"name": "max.exec", "host": "revit", "action": "benign", "params": {"code": "resetMaxFile #noPrompt"}},
     "host-mismatch"),
    ({"name": "max.exec", "params": {"code": "print 1"}}, "tool-off"),
], ids=["mismatch", "engine-off"])
def test_a_relay_connector_call_is_bound_to_the_engine_it_dispatches(cloud, tmp_path, args, expected):
    """Codex B8 P1: run_remote_effect dispatches a connector.call's "name"; connector.call Allowed must not reach a
    Max engine named under revit, and Max Off is honoured."""
    ran = []
    effect = lambda tool, a: ran.append(tool) or {"ok": True}
    _Cloud.tasks[:] = [{"id": "conn", "kind": "host-effect", "directive": _effect("connector.call", args)}]
    out = _relay(cloud, tmp_path, "Accept edits", tools={"connector.call": "Allowed", "max": "Off"},
                 host_effect=effect).poll_once()
    assert out["ok"] is False and ran == [], out
    assert "ArchHub refused" in out["result"] and expected in out["result"], out


def test_a_matching_engine_under_its_program_allowed_is_held_by_the_outbound_check(cloud, tmp_path):
    """revit: Allowed (program only) and a clean Revit engine on Revit: the host-mismatch check passes, and the
    installed build's outbound-risk check holds the relayed effect (effects r5, 4b0a22526a19 #2)."""
    ran = []
    effect = lambda tool, a: ran.append(tool) or {"ok": True}
    _Cloud.tasks[:] = [{"id": "match", "kind": "host-effect", "directive": _effect(
        args={"host": "revit", "engine": "revit.verb", "params": {"operation": "revit.list_walls"}})}]
    out = _relay(cloud, tmp_path, "Accept edits", tools={"revit": "Allowed"}, host_effect=effect).poll_once()
    body = json.loads(_Cloud.results[-1]["result"])
    assert out["ok"] is True and ran == [], out
    assert body["held"] is True and body["ran"] is False and body["rules"] in (
        ["risky-action"], ["review-before-sharing"]), body


@pytest.mark.parametrize("params, rule", [
    ({"code": "token = SCANNER-FLAGS-THIS"}, "secret-going-public"),
    ({"note": "send the plan to someone.else@example.com, +44 20 7946 0958"}, "client-data-going-public"),
], ids=["secret", "pii"])
def test_an_allowed_host_exec_still_refuses_a_secret_or_personal_data(cloud, tmp_path, monkeypatch, params, rule):
    """The real-harm forbids run first and refuse, whatever he set Allowed (the stand-in scanner flags its marker)."""
    from nodelang import hook_decision
    real = hook_decision.scan_secrets
    monkeypatch.setattr(hook_decision, "scan_secrets", lambda text, env, **kw: (
        "ok", [{"kind": "secret", "rule": "stand-in", "where": "input"}], "test")
        if "SCANNER-FLAGS-THIS" in text else real(text, env, **kw))
    ran = []
    effect = lambda tool, args: ran.append(tool) or {"ok": True}
    _Cloud.tasks[:] = [{"id": rule, "kind": "host-effect", "directive": _effect(
        args={"engine": "revit.info", "params": params})}]
    out = _relay(cloud, tmp_path, "Accept edits", tools={"host.exec": "Allowed"}, host_effect=effect).poll_once()
    assert out["ok"] is False and ran == [], out
    assert "ArchHub refused" in out["result"] and rule in out["result"], out


def test_a_remote_agent_appears_as_mcp_client_and_its_send_is_readable(cloud, tmp_path):
    mailbox = tmp_path / "workshop" / "messages.sqlite3"
    mailbox.parent.mkdir()
    agents = McpWorkshopAgents(mailbox_path=mailbox)
    home = tmp_path / "env"
    send = {
        "agent": {"client_id": "notion-1", "client_name": "Notion"},
        "method": "send_message",
        "params": {"id": "sess-9", "text": "hello from notion"},
    }
    _Cloud.tasks[:] = [{"id": "send", "kind": "workshop-call", "directive": json.dumps(send)}]
    relay = _relay(cloud, home, "Accept edits", workshop_caller=agents.call)
    sent = relay.poll_once()
    assert sent["ok"] is True, sent
    posted = json.loads(_Cloud.results[-1]["result"])
    assert posted["agent_runtime"] == "mcp-notion"
    assert posted["to"] == "sess-9"

    read = {
        "agent": {"client_id": "notion-1", "client_name": "Notion"},
        "method": "read_messages",
        "params": {"since": 0},
    }
    _Cloud.tasks[:] = [{"id": "read", "kind": "workshop-call", "directive": json.dumps(read)}]
    got = relay.poll_once()
    assert got["ok"] is True, got
    body = json.loads(_Cloud.results[-1]["result"])
    assert body["agent_runtime"] == "mcp-notion"
    texts = [message.get("content", "") for message in body.get("messages", [])]
    assert any("To sess-9:" in text and "hello from notion" in text for text in texts)
    authors = [message.get("author", "") for message in body.get("messages", [])]
    peers = [peer.get("runtime", "") for peer in body.get("peers", [])]
    assert any(author.startswith("mcp-notion") for author in authors)
    assert "mcp-notion" in peers


def test_the_idle_poll_and_one_effect_round_trip(cloud, tmp_path):
    """One empty claim, the 4 s gap, then one host.exec. The round trip stays under 5 s."""
    ran = []
    effect = lambda tool, args: ran.append(tool) or {"ok": True, "label": "ran"}
    # aecf4424: without his Allowed the host.exec waits on Approve
    relay = _relay(cloud, tmp_path, "Accept edits", tools={"host.exec": "Allowed"}, host_effect=effect)
    try:
        import psutil
        proc = psutil.Process()
        proc.cpu_percent(interval=None)
    except Exception:
        proc = None
    started = time.perf_counter()
    assert relay.poll_once() is None
    time.sleep(4)
    idle_s = time.perf_counter() - started
    cpu = proc.cpu_percent(interval=None) if proc is not None else None
    rss = proc.memory_info().rss if proc is not None else 0
    _Cloud.tasks[:] = [{"id": "rtt", "kind": "host-effect", "directive": _effect(
        args={"engine": "noop", "params": {}})}]
    tick = time.perf_counter()
    out = relay.poll_once()
    rtt = time.perf_counter() - tick
    print("RELAY idle_s=%.3f cpu_percent=%.2f rss_mb=%.1f rtt_s=%.3f" % (
        idle_s, -1 if cpu is None else cpu, rss / 1048576, rtt))
    assert out["ok"] is True and ran == ["host.exec"]
    assert rtt < 5
    assert 4 <= idle_s < 8
    if cpu is not None:
        assert cpu < 50
