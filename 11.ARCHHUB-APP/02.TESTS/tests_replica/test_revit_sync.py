"""Sync to central runs only on his typed order, once, on the named models. Revit is a stand-in here."""
import datetime
import json
import re

import pytest

from nodelang import revit_sync
from nodelang.revit_sync import Refused, Unanswered, sync_to_central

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
            if "GetData" in code:
                return None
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
    assert again["results"][0]["outcome"] == "SYNCED" and again["results"][0]["sent_now"] is False
    assert len(revit.synced) == 1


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
                               ports=[48884, 48885], now=NOW, **Clock().args)

    assert sync("P1-BH-ARCH_sam")["ok"] and revit.synced == ["P1-BH-ARCH_sam"]
    with pytest.raises(Refused, match="that answered. No answer from the Revit on port 48884.*may be open there"):
        sync("Held-In-The-Busy-One")
    assert set(sent) == {(revit_sync._LIST, revit_sync.SYNC_NODE["params"]["list_seconds"])} and len(revit.synced) == 1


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


class Clock:
    """Time that passes only when the command sleeps or a read stalls."""

    def __init__(self):
        self.now = 0.0

    def sleep(self, seconds):
        self.now += seconds

    @property
    def args(self):
        return {"clock": lambda: self.now, "sleep": self.sleep}


class Long:
    """A Revit whose sync outlives the bridge's 30 s: the send answers "running", then reads stall until it ends."""

    def __init__(self, revit, ends=("SYNCED", "t"), after=300.0, state="running"):
        self.revit, self.ends, self.after, self.state = revit, list(ends), after, state
        self.clock, self.sends, self.until = Clock(), 0, None

    def run(self, port, code, wait=None):
        busy = self.until is not None and self.clock.now < self.until
        if "SynchronizeWithCentral" in code:
            assert "SetData" in code and not busy
            self.sends += 1
            if self.state == "running":
                self.until = self.clock.now + self.after
            raise Unanswered("Revit is not reaching its ExternalEvent Idling cycle", self.state)
        if busy:
            self.clock.now += 30
            raise Unanswered("Revit is not reaching its ExternalEvent Idling cycle", "not_started")
        if "GetData" in code:
            return self.ends if self.until is not None else None
        return self.revit.run(port, code)

    def sync(self, tmp_path):
        path = tmp_path / "session.jsonl"
        path.write_text(json.dumps(typed(ORDER)) + "\n", encoding="utf-8")
        return sync_to_central(["P1-BH-ARCH_sam"], ORDER, "", session="s1", transcript=path, run=self.run,
                               ports=[48884], now=NOW, **self.clock.args)["results"][0]


@pytest.mark.parametrize("ends", [("SYNCED", "t"), ("FAILED", "sync: no"), ("LOCKED", "central is in use")])
def test_a_sync_longer_than_the_bridge_waits_reports_what_the_script_said(revit, tmp_path, ends):
    long = Long(revit, ends)
    result = long.sync(tmp_path)
    assert (result["outcome"], result["detail"], result["ok"], long.sends) == (*ends, ends[0] == "SYNCED", 1)
    long.sync(tmp_path)
    assert long.sends == (2 if ends[0] == "LOCKED" else 1)  # only a lock frees the order to run again


def test_a_sync_still_running_is_neither_done_nor_failed_and_a_second_call_reads_it(revit, tmp_path):
    long = Long(revit, after=900)
    first = long.sync(tmp_path)
    assert first["outcome"] == "RUNNING" and not first["ok"] and long.sends == 1
    assert long.clock.now <= revit_sync.SYNC_NODE["params"]["call_seconds"] + 40
    second = long.sync(tmp_path)  # the Revit is still busy at first: nothing is listed or sent
    assert second["outcome"] == "SYNCED" and second["sent_now"] is False and long.sends == 1


def test_a_sync_revit_never_started_is_free_to_run_again(revit, tmp_path):
    long = Long(revit, state="not_started")
    assert long.sync(tmp_path)["outcome"] == "NOT_STARTED"
    assert long.sync(tmp_path)["outcome"] == "NOT_STARTED" and long.sends == 2


def test_a_synced_answer_the_model_does_not_show_is_reported_with_both(revit, tmp_path, monkeypatch):
    monkeypatch.setattr(revit_sync, "_state", lambda run, port, title: {"has_all_central_changes": False})
    result = Long(revit).sync(tmp_path)
    assert result["outcome"] == "SYNCED" and result["warning"] and result["state"] == {"has_all_central_changes": False}


def test_a_sync_gives_back_what_it_borrowed_and_leaves_him_the_worksets_he_opened(revit, monkeypatch):
    """After a real sync five new views stayed his, so nobody else could edit them."""
    sent, plain = [], revit.run
    monkeypatch.setattr(revit, "run", lambda port, code, wait=None: (sent.append(code), plain(port, code, wait))[1])
    assert revit.sync([typed("sync P1-BH-ARCH_sam")], ["P1-BH-ARCH_sam"], "sync P1-BH-ARCH_sam")["ok"]
    [script] = [code for code in sent if "SynchronizeWithCentral(" in code]
    given = {name: value == "true"
             for left, value in re.findall(r"((?:back\.\w+ = )+)(true|false);", script) for name in re.findall(r"back\.(\w+)", left)}
    assert "new RelinquishOptions(false)" in script and script.index("SetRelinquishOptions(back)") < script.index("doc.SynchronizeWithCentral(")
    assert {name for name, back in given.items() if back} == {
        "CheckedOutElements", "ViewWorksets", "FamilyWorksets", "StandardWorksets"}
    assert not given.get("UserWorksets")


def test_a_slow_listing_that_answers_on_the_third_try_is_asked_again(revit, tmp_path):
    long, tries = Long(revit), []
    real = long.run

    def slow(port, code, wait=None):
        if code == revit_sync._LIST and len(tries) < 2:
            tries.append(wait)
            long.clock.now += wait
            raise TimeoutError("timed out")
        return real(port, code, wait)

    long.run = slow
    assert long.sync(tmp_path)["outcome"] == "SYNCED" and len(tries) == 2 and long.sends == 1
