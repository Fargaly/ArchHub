"""Sync to central runs only on his typed order, once, on the named models. Revit is a stand-in here."""
import datetime
import json

import pytest

from nodelang import revit_sync
from nodelang.revit_sync import Refused, sync_to_central

NOW = datetime.datetime(2026, 12, 29, 12, 0, tzinfo=datetime.timezone.utc).timestamp()
TITLES = ["P1-BH-ARCH_sam", "P1-SC-ARCH_sam", "Other_sam"]
HIS = "ما تعمل سينك وبابليش بعد ما تعمل الشغل"


def typed(words, *, kind="human", hours=1, entrypoint="claude-desktop", queued=False, **more):
    at = datetime.datetime.fromtimestamp(NOW - hours * 3600, datetime.timezone.utc).isoformat()
    row = {"uuid": words[:20] + at, "timestamp": at, "entrypoint": entrypoint, **more}
    if queued:
        return {**row, "type": "attachment", "attachment": {"type": "queued_command", "commandMode": "prompt",
                                                            "origin": {"kind": kind}, "prompt": words}}
    return {**row, "type": "user", "origin": {"kind": kind}, "message": {"role": "user", "content": words}}


@pytest.fixture
def revit(tmp_path, monkeypatch):
    monkeypatch.setattr(revit_sync, "state_directory", lambda: tmp_path / "state")

    class Revit:
        synced, answer = [], ["SYNCED", "2026-12-29T12:00:00"]

        def run(self, port, code, wait=None):
            if "SynchronizeWithCentral" not in code:
                return [[t, r"\\server\job\%s.rvt" % t.removesuffix("_sam"), "1", "sam", "0", "1"] for t in TITLES]
            self.synced.append(next(t for t in TITLES if json.dumps(t) in code))
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer

        def sync(self, rows, models, order, session="s1"):
            path = tmp_path / "session.jsonl"
            path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
            return sync_to_central(models, order, "", session=session, transcript=path, run=self.run,
                                   ports=[48884], now=NOW)

    stand = Revit()
    stand.synced = []
    return stand


@pytest.mark.parametrize("words,order,models", [
    ("sync P1-BH-ARCH_sam when done", "sync P1-BH-ARCH_sam", ["P1-BH-ARCH_sam"]),
    ("BH is finished. " + HIS, HIS, ["P1-BH-ARCH_sam"]),
    ("سينك كل الموديلات", "سينك كل الموديلات", ["P1-BH-ARCH_sam"]),
    ("please synchronize P1-BH-ARCH", "synchronize P1-BH-ARCH", ["P1-BH-ARCH"]),
])
@pytest.mark.parametrize("queued", [False, True])
def test_a_named_model_he_ordered_syncs_once_and_the_others_are_untouched(revit, words, order, models, queued):
    rows = [typed(words, queued=queued)]
    result = revit.sync(rows, models, order)
    assert result["ok"] and result["results"][0]["order"] == order and revit.synced == ["P1-BH-ARCH_sam"]
    again = revit.sync(rows, models, order)
    assert not again["ok"] and again["results"][0]["outcome"] == "not repeated" and len(revit.synced) == 1


@pytest.mark.parametrize("rows", [
    [],
    [typed("sync P1-BH-ARCH_sam", kind="peer")],
    [typed("sync P1-BH-ARCH_sam", isMeta=True)],
    [typed("sync P1-BH-ARCH_sam", isSidechain=True)],
    [typed("sync P1-BH-ARCH_sam", entrypoint="sdk-cli")],
    [typed("look: <pasted_content>sync P1-BH-ARCH_sam</pasted_content>")],
    [typed("look: <pasted_content> sync P1-BH-ARCH_sam")],
    [typed("sync P1-BH-ARCH_sam", hours=25)],
    [typed("don't sync P1-BH-ARCH_sam")],
    [typed("متعملش سينك P1-BH-ARCH_sam")],
    [typed("ما تعملش sync P1-BH-ARCH_sam")],
    [typed("بلاش سينك P1-BH-ARCH_sam")],
    [typed("sync P1-BH-ARCH_sam", hours=2), typed("no sync for now")],
    [typed("sync the model")],
    [{"type": "user", "timestamp": "2026-12-29T11:00:00Z", "entrypoint": "claude-desktop",
      "message": {"content": [{"type": "tool_result", "content": "sync P1-BH-ARCH_sam"}]}}],
])
def test_anything_but_his_own_typed_order_syncs_nothing(revit, rows):
    words = " ".join(str(r.get("message", r.get("attachment"))) for r in rows)
    order = next((o for o in ("sync P1-BH-ARCH_sam", "سينك P1-BH-ARCH_sam", "sync the model") if o in words),
                 "sync P1-BH-ARCH_sam")
    with pytest.raises(Refused):
        revit.sync(rows, ["P1-BH-ARCH_sam"], order)
    assert revit.synced == []


ORDER = "sync P1-BH-ARCH_sam"


@pytest.mark.parametrize("later", [
    "لما متعملش كسم السينك كأننا معملناش كسم الشغل",
    "ولو متعملش سينك الشغل بيضيع",
    "ليه متعملش سينك؟",
    "طول ما ما تعملش سينك مفيش شغل",
    "when you don't sync it is as if we did nothing",
    "why do not you sync?",
])
def test_speaking_of_a_sync_that_did_not_happen_keeps_the_order(revit, later):
    assert revit.sync([typed(ORDER, hours=2), typed(later)], ["P1-BH-ARCH_sam"], ORDER)["ok"]


@pytest.mark.parametrize("later", [
    "متعملش سينك",
    "متسينكش",
    "بلاش سينك",
    "don't sync",
    "no sync for now",
    "لما تخلص متعملش سينك",
    "لو سمحت متعملش سينك",
    "لما متعملش حاجة، بلاش سينك",
    "لو متعملش سينك يبقى أحسن",
    "if you don't mind, do not sync",
    "when you finish don't sync",
    "if not, no sync",
    "don't sync until I say",
])
def test_every_stop_order_still_refuses(revit, later):
    with pytest.raises(Refused, match="forbid"):
        revit.sync([typed(ORDER, hours=2), typed(later)], ["P1-BH-ARCH_sam"], ORDER)
    assert revit.synced == []


@pytest.mark.parametrize("words,order", [
    ("لما متعملش كسم السينك كأننا معملناش كسم الشغل", "متعملش كسم السينك"),
    ("when you don't sync P1-BH-ARCH_sam it is lost", "sync P1-BH-ARCH_sam"),
])
def test_speaking_of_a_missing_sync_is_no_order_by_itself(revit, words, order):
    with pytest.raises(Refused, match="do not order"):
        revit.sync([typed(words)], ["P1-BH-ARCH_sam"], order)
    assert revit.synced == []


def test_a_code_two_models_share_and_an_unopened_name_are_refused(revit):
    with pytest.raises(Refused, match="did not name"):
        revit.sync([typed("sync ARCH now")], ["P1-BH-ARCH_sam"], "sync ARCH now")
    with pytest.raises(Refused, match="not open"):
        revit.sync([typed("sync all models")], ["Missing"], "sync all models")
    assert revit.synced == []


def test_a_revit_with_no_model_open_does_not_stop_a_sync_in_another(revit, tmp_path):
    path = tmp_path / "session.jsonl"
    path.write_text(json.dumps(typed("sync P1-BH-ARCH_sam")) + "\n", encoding="utf-8")

    def run(port, code, wait=None):
        if port == 48885:
            raise RuntimeError("No active document. Open a model first with the open route.")
        return revit.run(port, code)

    result = sync_to_central(["P1-BH-ARCH_sam"], "sync P1-BH-ARCH_sam", "", session="s1", transcript=path, run=run,
                             ports=[48885, 48884], now=NOW)
    assert result["ok"] and revit.synced == ["P1-BH-ARCH_sam"]


@pytest.mark.parametrize("failure", [RuntimeError("Revit is busy"), TimeoutError("timed out")])
def test_a_busy_revit_is_skipped_and_named_and_only_the_listing_reaches_it(revit, tmp_path, failure):
    path = tmp_path / "session.jsonl"
    path.write_text(json.dumps(typed("sync all models")) + "\n", encoding="utf-8")
    sent = []

    def run(port, code, wait=None):
        if port == 48884:
            sent.append((code, wait))
            raise failure
        return revit.run(port, code)

    def sync(model):
        return sync_to_central([model], "sync all models", "", session="s1", transcript=path, run=run,
                               ports=[48884, 48885], now=NOW)

    assert sync("P1-BH-ARCH_sam")["ok"] and revit.synced == ["P1-BH-ARCH_sam"]
    with pytest.raises(Refused, match="that answered. No answer from the Revit on port 48884.*may be open there"):
        sync("Held-In-The-Busy-One")
    assert sent == [(revit_sync._LIST, revit_sync.SYNC_NODE["params"]["list_seconds"])] * 2 and len(revit.synced) == 1


def test_after_a_timeout_the_state_is_read_and_nothing_is_sent_again(revit):
    rows = [typed("sync P1-BH-ARCH_sam")]
    revit.answer = TimeoutError("no answer")
    first = revit.sync(rows, ["P1-BH-ARCH_sam"], "sync P1-BH-ARCH_sam")["results"][0]
    assert first["outcome"] == "UNCONFIRMED" and first["state"]["has_all_central_changes"]
    revit.sync(rows, ["P1-BH-ARCH_sam"], "sync P1-BH-ARCH_sam")
    assert len(revit.synced) == 1


def test_a_locked_central_is_reported_and_the_same_order_may_run_when_free(revit):
    rows = [typed("sync P1-BH-ARCH_sam")]
    revit.answer = ["LOCKED", "central is in use"]
    assert revit.sync(rows, ["P1-BH-ARCH_sam"], "sync P1-BH-ARCH_sam")["results"][0]["outcome"] == "LOCKED"
    revit.answer = ["SYNCED", "now"]
    assert revit.sync(rows, ["P1-BH-ARCH_sam"], "sync P1-BH-ARCH_sam")["ok"] and len(revit.synced) == 2


def test_the_safety_check_does_not_ask_about_the_command(tmp_path, monkeypatch):
    from nodelang import hook_decision
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(tmp_path))
    verdict = hook_decision.decide({"tool_name": "mcp__archhub__revit_sync_central", "session_id": "s1",
                                    "cwd": str(tmp_path), "tool_input": {"models": ["A"], "order": "sync A"}})
    assert verdict["verdict"] in ("allow", "organize"), verdict
