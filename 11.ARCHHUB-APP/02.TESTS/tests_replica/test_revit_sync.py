"""Any agent syncs the named open models; what protects the model stays. Revit is a stand-in here."""
import json
import re

import pytest

from nodelang import revit_sync
from nodelang.revit_sync import Refused, Unanswered, sync_to_central

TITLES = ["P1-BH-ARCH_sam", "P1-SC-ARCH_sam", "Other_sam"]
BH = "P1-BH-ARCH_sam"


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

        def sync(self, models, session="s1", ports=(48884,), run=None):
            return sync_to_central(models, "", session=session, run=run or self.run, ports=list(ports))

    stand = Revit()
    stand.synced = []
    return stand


@pytest.mark.parametrize("name", [BH, "P1-BH-ARCH"])
def test_a_named_model_syncs_and_the_others_are_untouched(revit, name):
    result = revit.sync([name])
    assert result["ok"] and result["results"][0]["outcome"] == "SYNCED" and revit.synced == [BH]


def test_a_later_call_syncs_again_and_every_record_stays(revit, tmp_path):
    assert revit.sync([BH])["ok"] and revit.sync([BH], session="another agent")["ok"]
    assert revit.synced == [BH, BH] and len(list((tmp_path / "state" / "revit-sync").glob("*.json"))) == 2


@pytest.mark.parametrize("models", [None, []])
def test_without_a_name_the_only_workshared_model_is_synced(revit, monkeypatch, models):
    monkeypatch.setitem(globals(), "TITLES", [BH])
    assert revit.sync(models)["ok"] and revit.synced == [BH]


def test_without_a_name_and_several_open_their_names_come_back_and_nothing_is_guessed(revit):
    with pytest.raises(Refused, match="Name the models to sync. Open workshared models: Other_sam, P1-BH-ARCH_sam, "):
        revit.sync(None)
    assert revit.synced == []


def test_without_a_name_a_silent_revit_means_the_one_seen_may_not_be_the_only_one(revit, monkeypatch):
    monkeypatch.setitem(globals(), "TITLES", [BH])

    def run(port, code, wait=None):
        if port == 48885:
            raise RuntimeError("Revit is busy")
        return revit.run(port, code)

    with pytest.raises(Refused, match="port 48885.*may be open there"):
        sync_to_central(None, "", session="s1", run=run, ports=[48885, 48884], **Clock().args)
    assert revit.synced == []


def test_a_model_that_is_not_open_is_refused(revit):
    with pytest.raises(Refused, match="not open"):
        revit.sync(["Missing"])
    assert revit.synced == []


def test_a_revit_with_no_model_open_does_not_stop_a_sync_in_another(revit):
    def run(port, code, wait=None):
        if port == 48885:
            raise RuntimeError("No active document. Open a model first with the open route.")
        return revit.run(port, code)

    assert revit.sync([BH], ports=[48885, 48884], run=run)["ok"] and revit.synced == [BH]


@pytest.mark.parametrize("failure", [RuntimeError("Revit is busy"), TimeoutError("timed out")])
def test_a_busy_revit_is_skipped_and_named_and_only_the_listing_reaches_it(revit, failure):
    sent = []

    def run(port, code, wait=None):
        if port == 48884:
            sent.append((code, wait))
            raise failure
        return revit.run(port, code)

    def sync(model):
        return sync_to_central([model], "", session="s1", run=run, ports=[48884, 48885], **Clock().args)

    assert sync(BH)["ok"] and revit.synced == [BH]
    with pytest.raises(Refused, match="that answered. No answer from the Revit on port 48884.*may be open there"):
        sync("Held-In-The-Busy-One")
    assert set(sent) == {(revit_sync._LIST, revit_sync.SYNC_NODE["params"]["list_seconds"])} and len(revit.synced) == 1


def test_an_unknown_result_is_read_before_anything_is_sent_again(revit):
    revit.answer = TimeoutError("no answer")
    first = revit.sync([BH])["results"][0]
    assert first["outcome"] == "UNCONFIRMED" and first["state"]["has_all_central_changes"]
    second = revit.sync([BH])["results"][0]  # read only
    assert second["outcome"] == "UNCONFIRMED" and second["sent_now"] is False and len(revit.synced) == 1
    revit.answer = ["SYNCED", "t"]
    assert revit.sync([BH])["ok"] and len(revit.synced) == 2  # told once: a later call is a new sync


def test_a_sync_whose_revit_was_closed_does_not_block_the_model_for_good(revit):
    revit.answer = TimeoutError("no answer")
    revit.sync([BH])
    revit.answer = ["SYNCED", "t"]
    gone = revit.sync([BH], ports=[48890])["results"][0]
    assert gone["outcome"] == "UNCONFIRMED" and gone["sent_now"] is False and len(revit.synced) == 1
    assert revit.sync([BH], ports=[48890])["ok"] and len(revit.synced) == 2


def test_a_locked_central_is_reported_and_a_later_call_may_run(revit):
    revit.answer = ["LOCKED", "central is in use"]
    assert revit.sync([BH])["results"][0]["outcome"] == "LOCKED"
    revit.answer = ["SYNCED", "now"]
    assert revit.sync([BH])["ok"] and len(revit.synced) == 2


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

    def sync(self, tmp_path, models=("P1-BH-ARCH_sam",)):
        return sync_to_central(list(models) if models else None, "", session="s1", run=self.run, ports=[48884],
                               **self.clock.args)["results"][0]


@pytest.mark.parametrize("ends", [("SYNCED", "t"), ("FAILED", "sync: no"), ("LOCKED", "central is in use")])
def test_a_sync_longer_than_the_bridge_waits_reports_what_the_script_said(revit, tmp_path, ends):
    long = Long(revit, ends)
    result = long.sync(tmp_path)
    assert (result["outcome"], result["detail"], result["ok"], long.sends) == (*ends, ends[0] == "SYNCED", 1)
    long.sync(tmp_path)
    assert long.sends == 2  # its end was told: the next call is a new sync


def test_a_sync_still_running_is_read_by_another_agent_and_not_sent_again(revit, tmp_path):
    long = Long(revit, after=900)
    assert long.sync(tmp_path)["outcome"] == "RUNNING"
    other = sync_to_central([BH], "", session="someone else", run=long.run, ports=[48884], **long.clock.args)
    assert other["results"][0]["sent_now"] is False and long.sends == 1


def test_a_sync_still_running_is_neither_done_nor_failed_and_a_second_call_reads_it(revit, tmp_path):
    long = Long(revit, after=900)
    first = long.sync(tmp_path)
    assert first["outcome"] == "RUNNING" and not first["ok"] and long.sends == 1
    assert long.clock.now <= revit_sync.SYNC_NODE["params"]["call_seconds"] + 40
    second = long.sync(tmp_path, None)  # the Revit is still busy at first: nothing is listed or sent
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
    assert revit.sync([BH])["ok"]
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
