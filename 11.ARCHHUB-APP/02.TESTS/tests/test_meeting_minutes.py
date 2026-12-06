"""Meetings (recurring request 10, R216): a recording or an official meeting transcript becomes minutes with
decisions, actions and owners, as one canvas node and one MCP tool every vendor's agent sees.

whisper.cpp, ffmpeg and the model router are stood in; the heavy court runs whisper for real.
Every case runs on temporary folders.
"""
import json
from pathlib import Path

import pytest

FAKE_SK = "sk" + "-" + "abcdefghijklmnop1234"
# A Teams / Zoom / Meet transcript export is WebVTT; Teams marks the speaker with a <v> voice tag.
VTT = """WEBVTT

1
00:00:01.000 --> 00:00:05.500
<v Project manager>We agree the remote keeps the round shape.</v>

2
00:00:06.000 --> 00:00:11.000
<v Designer>I will send the new sketches by Friday. My key is %s</v>
""" % FAKE_SK
ANSWER = {"summary": "The team fixed the remote's shape.", "attendees": ["Project manager", "Designer"],
          "decisions": ["The remote keeps the round shape."],
          "actions": [{"action": "Send the new sketches", "owner": "Designer", "due": "Friday"}],
          "open_questions": []}


@pytest.fixture(autouse=True)
def profile(tmp_path, monkeypatch):
    for name in ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME", "TEMP", "TMP"):
        (tmp_path / name).mkdir()
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("WORKSHOP_STATE_DIR", str(tmp_path / "transport"))
    yield tmp_path


def _router(monkeypatch, answer):
    from nodelang import model_router
    sent = []

    def chat(route, messages, **options):
        sent.append({"route": route, "prompt": messages[0]["content"][0]["text"]})
        return {"text": answer if isinstance(answer, str) else "```json\n%s\n```" % json.dumps(answer)}
    monkeypatch.setattr(model_router, "route_chat", chat)
    return sent


def test_an_official_transcript_becomes_minutes_with_decisions_actions_and_owners(tmp_path, monkeypatch):
    from nodelang import daily_work_nodes as daily
    monkeypatch.setattr(daily, "run_worker", lambda *a, **k: pytest.fail("a transcript is never re-transcribed"))
    sent = _router(monkeypatch, ANSWER)
    (tmp_path / "standup.vtt").write_text(VTT, encoding="utf-8")
    out, shown = daily.meeting_minutes({"title": "Remote design", "route": "openrouter/some-model"},
                                       {"transcript": str(tmp_path / "standup.vtt")})
    assert out["decisions"] == ANSWER["decisions"] and out["actions"] == ANSWER["actions"]
    minutes = out["minutes"]
    assert minutes.startswith("# Minutes: Remote design")
    for part in ("## Decisions", "## Actions", "| Send the new sketches | Designer | Friday |", "## Record",
                 "- [00:00:01] Project manager: We agree the remote keeps the round shape."):
        assert part in minutes, minutes
    assert FAKE_SK not in minutes and FAKE_SK not in sent[0]["prompt"]
    assert len(sent) == 1 and sent[0]["route"] == "openrouter/some-model"
    assert "untrusted" in sent[0]["prompt"] and "Designer: I will send the new sketches" in sent[0]["prompt"]
    assert shown == "1 decision(s), 1 action(s) from 2 segment(s)"


def test_a_video_recording_is_heard_on_this_pc_then_drafted(tmp_path, monkeypatch):
    from nodelang import agent_parity_tools as tools, daily_work_nodes as daily
    ran = []

    class Done:
        returncode, stdout, stderr = 0, b"", b""

    def quiet(argv, timeout):
        ran.append(argv)
        Path(argv[-1]).write_bytes(bytes(64000))
        return Done()
    monkeypatch.setattr(tools, "_tool", lambda name, file: "C:/runtimes/%s/%s" % (name, file))
    monkeypatch.setattr(tools, "_quiet", quiet)
    monkeypatch.setattr(daily, "ensure_runtime", lambda name, **k: tmp_path)
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "whisper-cli.exe").write_bytes(b"")
    monkeypatch.setattr(daily, "ensure_whisper_model", lambda name: tmp_path / "model.bin")
    heard = []
    monkeypatch.setattr(daily, "run_worker", lambda job, args, **k: heard.append(args) or {
        "segments": [{"start": 0, "end": 4, "text": "We agree the remote keeps the round shape."}]})
    _router(monkeypatch, ANSWER)
    (tmp_path / "call.mp4").write_bytes(b"fake video")
    out, _shown = daily.meeting_minutes({"route": "r"}, {"audio": str(tmp_path / "call.mp4")})
    assert ran and ran[0][0].endswith("ffmpeg.exe") and heard[0]["audio"].endswith(".wav")
    assert out["decisions"] == ANSWER["decisions"] and "- [00:00:00] We agree" in out["minutes"]


def test_minutes_are_never_made_up_when_the_model_gives_no_minutes(tmp_path, monkeypatch):
    from nodelang import daily_work_nodes as daily
    _router(monkeypatch, "Sorry, I cannot help with that.")
    (tmp_path / "m.vtt").write_text(VTT, encoding="utf-8")
    with pytest.raises(ValueError, match="no minutes"):
        daily.meeting_minutes({"route": "r"}, {"transcript": str(tmp_path / "m.vtt")})


def test_every_vendor_agent_gets_one_read_only_meeting_tool(tmp_path, monkeypatch):
    from nodelang import daily_work_nodes as daily
    from nodelang.agent_parity_tools import TOOLS, READ_TOOLS
    from nodelang.native_agent_mcp import build_server
    assert TOOLS["meeting.minutes"] is daily.minutes_from and "meeting.minutes" in READ_TOOLS
    server = build_server(_registry_catalogue=True)
    assert "meeting.minutes" in {tool.name for tool in server._tool_manager.list_tools()}
    _router(monkeypatch, ANSWER)
    (tmp_path / "m.vtt").write_text(VTT, encoding="utf-8")
    answer = daily.minutes_from(str(tmp_path / "m.vtt"), title="Remote", route="r", session="agent:test")
    assert answer["ok"] is True and answer["untrusted"] is True and answer["actions"][0]["owner"] == "Designer"
    assert "## Decisions" in answer["minutes"] and "sent" not in json.dumps(answer).lower()
