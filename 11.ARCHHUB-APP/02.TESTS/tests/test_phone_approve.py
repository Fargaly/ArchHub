"""Approve on phone (res-094 brief A): the phone answers the SAME Ask cards through the same ask_apply call.

Courts ported from PhoneBox's approval cases: answered on the computer (the phone withdraws it), no answer in time
(fall back to the PC, or deny), and the phone's own Approve / Deny. Plus: private folders never reach the phone,
the relay answers only its own account, and the Approve on phone node reads the phone's decision."""
import json
import os
import time

import pytest

from nodelang import hook_decision

ON = {"Ask on the phone": True, "Only when I am away": True, "Away after (minutes)": 5, "Seconds to answer": 120,
      "When the phone does not answer": "Ask on the PC"}


def _hold(hold_id="ask-1", age=10, summary="Send the tender email to the client", digest=None):
    """One pending Ask card in the one approvals file, held `age` seconds ago (a permit: Approve runs nothing here)."""
    path = hook_decision._ask_path(os.environ)
    path.parent.mkdir(parents=True, exist_ok=True)
    held = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"revision": 0, "holds": {}}
    held["holds"][hold_id] = {"id": hold_id, "input_digest": digest or "digest-" + hold_id, "status": "pending",
                              "at": time.time() - age, "title": "Send", "who": "Claude Code", "summary": summary,
                              "replay": {"kind": "permit", "tool": "send_email", "arguments": {}}}
    path.write_text(json.dumps(held), encoding="utf-8")
    return hold_id


def _status(hold_id):
    return hook_decision.approval_status(os.environ, hold_id)


def test_off_by_default_the_phone_sees_nothing():
    _hold()
    assert hook_decision.phone_cards(settings={**ON, "Ask on the phone": False}, idle_seconds=9999) == \
        {"armed": False, "away": None, "cards": []}
    with pytest.raises(PermissionError):
        hook_decision.phone_decide(settings={**ON, "Ask on the phone": False}, hold_id="ask-1",
                                   digest="digest-ask-1", decision="approve")


def test_away_lists_the_pending_card_and_at_the_pc_it_waits_there():
    _hold()
    away = hook_decision.phone_cards(settings=ON, idle_seconds=600)
    assert away["away"] is True and [c["id"] for c in away["cards"]] == ["ask-1"]
    card = away["cards"][0]
    assert card["digest"] == "digest-ask-1" and card["who"] == "Claude Code" and 100 <= card["secondsLeft"] <= 110
    assert hook_decision.phone_cards(settings=ON, idle_seconds=5)["cards"] == []
    assert len(hook_decision.phone_cards(settings={**ON, "Away after (minutes)": 1}, idle_seconds=61)["cards"]) == 1
    assert len(hook_decision.phone_cards(settings={**ON, "Only when I am away": False}, idle_seconds=5)["cards"]) == 1


def test_approve_on_the_phone_is_the_same_decision_and_the_pc_card_closes():
    _hold()
    assert hook_decision.phone_decide(settings=ON, hold_id="ask-1", digest="digest-ask-1", decision="approve") == \
        {"id": "ask-1", "status": "approved"}
    assert hook_decision.approval_record(os.environ, "ask-1")["decided"]["who"] == hook_decision.PHONE_WHO
    assert [c["status"] for c in hook_decision.ask_reviews() if c["id"] == "ask-1"] == ["approved"]
    assert hook_decision.phone_cards(settings=ON, idle_seconds=600)["cards"] == []
    with pytest.raises(ValueError):  # a wrong digest is never decided
        _hold("ask-2")
        hook_decision.phone_decide(settings=ON, hold_id="ask-2", digest="other", decision="deny")


def test_answered_on_the_computer_withdraws_it_from_the_phone():
    _hold()
    hook_decision.ask_apply("ask-1", "digest-ask-1", "deny", os.environ, decided_by="founder")
    assert hook_decision.phone_cards(settings=ON, idle_seconds=600)["cards"] == []
    with pytest.raises(ValueError):
        hook_decision.phone_decide(settings=ON, hold_id="ask-1", digest="digest-ask-1", decision="approve")


def test_no_answer_in_time_falls_back_to_the_pc_or_denies():
    _hold("late-pc", age=500)
    _hold("late-deny", age=500)
    late = hook_decision.phone_cards(settings={**ON, "Seconds to answer": 60}, idle_seconds=600)
    assert late["cards"] == [] and {row["outcome"] for row in late["left"]} == {"stays on the PC"}
    assert _status("late-pc") == "pending" and _status("late-deny") == "pending"
    hook_decision.phone_cards(settings={**ON, "Seconds to answer": 60, "When the phone does not answer": "Deny"},
                              idle_seconds=600)
    assert _status("late-deny") == "declined"
    assert hook_decision.approval_record(os.environ, "late-deny")["decided"]["who"].startswith(hook_decision.PHONE_WHO)


def test_a_client_folder_never_reaches_the_phone():
    _hold(summary="Write C:/Work/20.CLIENTS/Acme/brief.docx")
    card = hook_decision.phone_cards(settings=ON, idle_seconds=600)["cards"][0]
    assert "CLIENTS" not in json.dumps(card) and "private folder" in card["summary"]


def test_the_relay_answers_its_own_account_through_the_approvals_owner(monkeypatch):
    from nodelang import cloud_relay
    posted, asked = [], []
    relay = cloud_relay.CloudRelay(base_url="https://api.archhub.io", token="t", respond=dict, execute=dict,
                                   approval_caller=lambda method, params: asked.append((method, params)) or {"ok": 1})
    monkeypatch.setattr(relay, "_call", lambda path, body: posted.append((path, body)) or {})
    task = {"id": "task_1", "kind": cloud_relay.APPROVAL_CALL,
            "directive": json.dumps({"account": "me@example.test", "method": "list", "params": {}})}
    assert relay._answer_approval_call(task)["ok"] is True
    assert asked == [("list", {})] and posted[0][0] == cloud_relay.RESULT_PATH % "task_1"
    monkeypatch.setattr(relay, "_call", lambda path, body: {"task": task} if path == cloud_relay.CLAIM_PATH else posted.append(body))
    relay.poll_once()
    assert asked[-1] == ("list", {})


def test_phone_call_reads_the_settings_rows_and_the_node_reads_the_phones_decision(monkeypatch):
    from nodelang import settings_owner
    from nodelang.canvas_documents import WRITE_THROUGH, run_thing
    values = dict(ON)
    monkeypatch.setattr(settings_owner, "declared_setting", lambda identity: values[identity.split(".", 1)[1]])
    _hold()
    assert run_thing("thing.phone", {}, {"request": "ask-1"})[0] == {"decision": None, "answered": None}
    listed = hook_decision.phone_call("list", {})
    assert listed["armed"] is True
    hook_decision.phone_call("decide", {"id": "ask-1", "digest": "digest-ask-1", "decision": "deny"})
    out, label = run_thing("thing.phone", {}, {"request": "ask-1"})
    assert out["decision"] == "deny" and label == "deny" and out["answered"]["who"] == hook_decision.PHONE_WHO
    assert set(key for owner, key in WRITE_THROUGH if owner == "thing.phone") == \
        {"armed", "only_when_away", "away_after_minutes", "answer_window", "then"}
    with pytest.raises(ValueError):
        hook_decision.phone_call("run", {})


def test_without_cloud_publish_the_phone_switch_starts_a_relay_that_claims_only_phone_approvals(monkeypatch, tmp_path):
    from nodelang import cloud_publish_consent, cloud_relay, cloud_session, settings_owner
    armed = {"on": False}
    monkeypatch.setattr(cloud_publish_consent, "cloud_publish_allowed", lambda state, account=None: False)
    monkeypatch.setattr(cloud_session, "signed_in_cloud_account", lambda path=None, pending=None: "me@example.test")
    monkeypatch.setattr(cloud_relay, "load_cloud_session", lambda appdata=None: {"token": "t", "base_url": cloud_relay.DEFAULT_BASE})
    monkeypatch.setattr(settings_owner, "declared_setting", lambda identity: armed["on"])
    monkeypatch.setattr(cloud_relay.CloudRelay, "start", lambda self: self)
    start = lambda: cloud_relay.start_cloud_relay(state_dir=tmp_path, respond=dict, execute=dict, workshop_caller=print,
                                                  approval_caller=hook_decision.phone_call)
    assert start() is None  # no consent and the phone switch off: nothing reaches this PC
    armed["on"] = True
    relay = start()
    claimed = []
    monkeypatch.setattr(relay, "_call", lambda path, body: claimed.append(body) or {})
    relay.poll_once()
    assert claimed == [{"claimed_by": "archhub-app", "kinds": [cloud_relay.APPROVAL_CALL]}]
    assert relay.watch_pusher is None and relay.map_script is None
    armed["on"] = False
    assert relay.consent() is False
