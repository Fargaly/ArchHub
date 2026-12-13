"""B11: the real MaxMCP bridge file with pymxs/Qt doubles, never a live 3ds Max.

Every agent run is judged by what it DID (on by default): deleted nodes come back and a
stopped save or reset becomes one held result; his own save outside the window is never
touched. A save Max cannot stop is reported as done, never as cancelled.
"""
import hashlib
import importlib.util
import queue
import sys
import types
from pathlib import Path

import pytest

BRIDGE = Path(__file__).resolve().parents[2] / "01.APP/bridges/sources/max_mcp/max_mcp_startup.py"


class Node:
    def __init__(self, name, sclass="GeometryClass"):
        self.name, self.sclass = name, sclass


class FakeHold:
    """theHold with Max's real super-hold semantics: SuperCancel restores the scene as it was at SuperBegin."""

    def __init__(self, rt):
        self.rt, self.begins, self.accepts, self.cancels, self.saved = rt, 0, 0, 0, None

    def SuperBegin(self):
        self.begins += 1
        self.saved = dict(self.rt.nodes)

    def SuperAccept(self, label=""):
        self.accepts += 1
        self.saved = None

    def SuperCancel(self):
        self.cancels += 1
        if self.saved is not None:
            self.rt.nodes.clear()
            self.rt.nodes.update(self.saved)
        self.saved = None


class FakeRuntime:
    """The parts of pymxs.runtime the bridge's held run touches, with Max's notify-only callbacks."""

    def __init__(self):
        self.scripts = []  # (event, fn, id)
        self.param = None
        self.nodes = {"Box001": Node("Box001"), "Box002": Node("Box002"), "Omni001": Node("Omni001", "light")}
        self.saves = self.resets = 0
        self.theHold = FakeHold(self)
        rt = self
        self.callbacks = types.SimpleNamespace(
            addScript=lambda event, fn, id=None: rt.scripts.append((event, fn, id)),
            removeScripts=lambda id=None: rt.scripts.__setitem__(slice(None), [s for s in rt.scripts if s[2] != id]),
            notificationParam=lambda: rt.param)
        self.objects = types.SimpleNamespace(count=len(self.nodes))

    def Name(self, text):
        return "#" + text

    def UndoOn(self):
        import contextlib
        return contextlib.nullcontext()

    def superClassOf(self, node):
        return node.sclass

    def _notify(self, event, param=None):
        self.param = param
        for name, fn, _id in list(self.scripts):
            if name == "#" + event:
                fn()  # notify only: a callback cannot cancel the operation

    def delete(self, node):
        self._notify("nodePreDelete", node)
        self.nodes.pop(node.name, None)

    def saveMaxFile(self, path):
        self._notify("filePreSave", path)
        self.saves += 1
        return True

    def resetMaxFile(self, *_args):
        self._notify("systemPreReset")
        self.resets += 1
        return True

    def execute(self, script):  # a tiny MAXScript: the guard never sees what runs in here
        if script.startswith("delete $"):
            self.delete(self.nodes[script[len("delete $"):]])
        elif script.startswith("saveMaxFile"):
            self.saveMaxFile(script.split(" ", 1)[1])
        return "OK"


@pytest.fixture()
def bridge(monkeypatch):
    runtime = FakeRuntime()
    pymxs = types.ModuleType("pymxs")
    pymxs.runtime = runtime
    qt = types.ModuleType("PySide2")
    qt.QtCore = types.SimpleNamespace(QTimer=object)
    widgets = types.ModuleType("PySide2.QtWidgets")
    widgets.QApplication = types.SimpleNamespace(instance=lambda: None)
    monkeypatch.setitem(sys.modules, "pymxs", pymxs)
    monkeypatch.setitem(sys.modules, "PySide2", qt)
    monkeypatch.setitem(sys.modules, "PySide2.QtWidgets", widgets)
    monkeypatch.setenv("ARCHHUB_MAXMCP_AUTOSTART", "0")
    spec = importlib.util.spec_from_file_location("max_mcp_startup_under_test", BRIDGE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "bridge_secret", lambda *args: _KEY)  # ArchHub's bridge secret, a test value
    return module, runtime


def drain(module, kind, payload):
    reply = queue.Queue(maxsize=1)
    module._work_queue.put((kind, payload, reply))
    module._drain_queue()
    return reply.get_nowait()


# Design owner ruling: in 3ds Max an Approve could only loop (no approval carries over), so a delete, save or reset is
# refused with this reason and never becomes a card; the run is rolled back.
REFUSED = "3ds Max can't undo this safely through ArchHub yet; do it in Max yourself or split the script"

DELETE_ALL = ("rt.delete(rt.nodes['Box001']); rt.delete(rt.nodes['Box002']); rt.delete(rt.nodes['Omni001'])")


@pytest.mark.parametrize("flag", [None, False, 0, ""])  # absent, or a caller trying to switch protection off
def test_a_python_run_that_deletes_is_rolled_back_and_the_nodes_come_back(bridge, flag):
    module, rt = bridge
    payload = {"code": DELETE_ALL, **({} if flag is None else {"hold_effects": flag})}
    answer = drain(module, "exec_python", payload)
    assert answer["status"] == "error" and answer["error"] == REFUSED and "held" not in answer, answer
    assert answer["deleted_count"] == 3 and answer["rolled_back"] is True
    assert answer["categories"] == [{"name": "GeometryClass", "count": 2}, {"name": "light", "count": 1}]
    assert answer["code_sha256"] == hashlib.sha256(DELETE_ALL.encode()).hexdigest()
    assert sorted(rt.nodes) == ["Box001", "Box002", "Omni001"]  # really back, not just a SuperCancel count
    assert rt.scripts == [] and module._effect_run is None  # the window closed


def test_a_plain_python_edit_is_kept_with_no_hold(bridge):
    module, rt = bridge
    answer = drain(module, "exec_python", {"code": "result = rt.objects.count"})
    assert answer == {"status": "ok", "result": 3}
    assert rt.theHold.accepts == 1 and rt.theHold.cancels == 0 and rt.scripts == []


@pytest.mark.parametrize("call,word", [("rt.saveMaxFile('C:/fixture/a.max')", "saveMaxFile"),
                                       ("rt.resetMaxFile(rt.Name('noPrompt'))", "resetMaxFile"),
                                       ("rt.SAVEMAXFILE('C:/fixture/a.max')", "SAVEMAXFILE")])
def test_save_or_reset_inside_the_agent_window_is_stopped_his_own_after_goes_through(bridge, call, word):
    module, rt = bridge
    answer = drain(module, "exec_python", {"code": call})
    assert answer["status"] == "error" and answer["error"] == REFUSED and answer["attempted"] == [word]
    assert answer["not_stopped"] == [] and "held" not in answer
    assert rt.saves == rt.resets == 0 and rt.theHold.cancels == 1
    rt.saveMaxFile("C:/fixture/his.max")  # his own Ctrl+S, outside every window
    rt.resetMaxFile()
    assert rt.saves == rt.resets == 1 and rt.scripts == []


def test_a_maxscript_save_cannot_be_stopped_and_is_reported_as_done(bridge):
    """Max's #filePreSave is notify-only: the bridge never claims a cancel it cannot do."""
    module, rt = bridge
    answer = drain(module, "exec_maxscript", {"script": "saveMaxFile C:/fixture/a.max"})
    assert answer["status"] == "held" and answer["not_stopped"] == ["save"] and answer["attempted"] == []
    assert rt.saves == 1  # it happened; the result says so


def test_a_maxscript_delete_is_rolled_back_and_the_node_comes_back(bridge):
    module, rt = bridge
    answer = drain(module, "exec_maxscript", {"script": "delete $Box001"})
    assert answer["status"] == "error" and answer["error"] == REFUSED and answer["deleted_count"] == 1
    assert "Box001" in rt.nodes and "held" not in answer


@pytest.mark.parametrize("kind,code", [
    ("exec_python", "import pymxs\nwith pymxs.undo(False):\n    rt.delete(rt.nodes['Box001'])"),
    ("exec_python", "rt.theHold.SuperAccept('x')"),
    ("exec_maxscript", "with undo off delete $Box001"),
])
def test_code_that_switches_undo_off_or_touches_theHold_is_held_before_it_runs(bridge, kind, code):
    module, rt = bridge
    answer = drain(module, kind, {"code": code, "script": code})
    assert answer["status"] == "error" and answer["error"] == REFUSED and answer["attempted"] == ["undo off"]
    assert answer["rolled_back"] is False and "held" not in answer
    assert "Box001" in rt.nodes and rt.theHold.begins == 0


def test_a_second_run_while_one_is_active_is_refused_and_ids_are_per_run(bridge):
    module, rt = bridge
    module._effect_run = "another-run"
    answer = drain(module, "exec_python", {"code": DELETE_ALL})
    assert answer["status"] == "error" and "still active" in answer["error"] and "Box001" in rt.nodes
    module._effect_run = None
    seen = []
    rt.callbacks.addScript = lambda event, fn, id=None: seen.append(id) or rt.scripts.append((event, fn, id))
    drain(module, "exec_python", {"code": "result = 1"})
    drain(module, "exec_python", {"code": "result = 2"})
    assert len(set(seen)) == 2 and all(str(i).startswith("#archhubEffect_") for i in seen)


_KEY = "max-effect-fixture-only-not-a-credential-0123"


def _signed(receipt, key=_KEY):
    """Body fields of a receipt ArchHub issued (host_brokers.signed_receipt with this key)."""
    from nodelang.host_brokers import signed_receipt
    return signed_receipt(receipt, secret=key)


def _archhub_receipt(first):
    """The receipt ArchHub would send for this held run's card: every fact the held answer gave (whatever shape the
    bridge used), with a fresh approval id."""
    import uuid
    return {"code_sha256": first["code_sha256"], "deleted_count": first["deleted_count"], "attempted": first["attempted"],
            "approval_id": "card-" + uuid.uuid4().hex, **({"bound": first["bound"]} if "bound" in first else {})}


# Codex 853be2354b30, fail closed: no approval carries over in 3ds Max. Max names no scene version or stable object an
# approval could bind to, so even ArchHub's own signed receipt for exactly this run lifts nothing: held, asked again.
@pytest.mark.parametrize("code", [
    "rt.delete(rt.nodes['Box001'])",
    "rt.saveMaxFile('C:/fixture/a.max')",
    "rt.delete(rt.nodes['Box001']); rt.saveMaxFile('C:/fixture/a.max')",
], ids=["delete", "save", "delete-and-save"])
@pytest.mark.parametrize("how", ["signed", "object", "wrong_key"])
def test_no_receipt_carries_an_approval_over_in_max_the_run_is_held_and_asked_again(bridge, code, how):
    module, rt = bridge
    first = drain(module, "exec_python", {"code": code})
    assert first["status"] == "error" and first["error"] == REFUSED, first
    receipt = _archhub_receipt(first)
    fields = (_signed(receipt) if how == "signed" else {"effects_receipt": receipt} if how == "object"
              else _signed(receipt, key="a-key-archhub-never-issued-0123456789"))
    again = drain(module, "exec_python", {"code": code, **fields})
    assert again["status"] == "error" and again["error"] == REFUSED and again["rolled_back"] is True, again
    assert sorted(rt.nodes) == ["Box001", "Box002", "Omni001"] and rt.saves == 0  # nothing deleted, nothing saved
    assert "approved_done" not in again


# The ruling end to end: the agent's max_execute_python through the real tool manager and broker to this real bridge.
# A delete (spelled so no word rule cards it up front) is refused with the plain reason, and no card or ask is made.
@pytest.mark.parametrize("tool,argument", [("max_execute_python", "code"), ("max_execute_maxscript", "script")])
def test_a_max_delete_is_refused_with_its_reason_and_makes_no_card(bridge, monkeypatch, tool, argument):
    import asyncio
    import json
    from nodelang import host_brokers
    from nodelang.hook_decision import ask_reviews, write_permissions
    from nodelang.native_agent_mcp import build_server
    from founder_decision import CAPABILITY
    module, rt = bridge
    monkeypatch.setattr(host_brokers, "_max_endpoint", lambda timeout=1.5: "http://max.fixture")
    monkeypatch.setattr(host_brokers, "_bridge_call", lambda url, body=None, timeout=20.0: drain(
        module, "exec_python" if url.endswith("/exec") else "exec_maxscript", dict(body or {})))
    write_permissions({"tools": {"max": "Allowed"}}, capability=CAPABILITY)
    # Neutral MAXScript (an "execute" there is carded up front by B8's word rule, before the bridge judges anything):
    # the fake MAXScript engine deletes Box001 when it runs this helper call.
    code = "rt.execute('del' + 'ete $Box001')" if argument == "code" else "helper()"
    if argument == "script":
        rt.execute = lambda script: rt.delete(rt.nodes["Box001"]) or "OK"
    answer = asyncio.run(build_server(mailbox_call=lambda *args, **kwargs: {}).call_tool(tool, {argument: code}))
    value = answer[1] if isinstance(answer, tuple) else json.loads(answer[0].text)
    assert not value.get("approvalId") and REFUSED in json.dumps(value), value
    assert ask_reviews() == []                                   # no card, no ask
    assert "Box001" in rt.nodes and rt.theHold.cancels == 1      # rolled back


def test_info_and_ping_are_not_judged(bridge):
    module, rt = bridge
    assert drain(module, "ping", {})["status"] == "ok" and rt.theHold.begins == 0
