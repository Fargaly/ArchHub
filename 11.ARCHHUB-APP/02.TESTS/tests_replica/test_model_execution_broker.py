"""Courts for the non-authoritative physical BABOOM model broker."""
from __future__ import annotations

import hashlib
import io
import json
import sys
from pathlib import Path

import pytest

import nodelang.model_execution_broker as broker_module
from nodelang.model_execution_broker import (
    HostProcessResult,
    LocalModelExecutionHost,
    ModelExecutionBroker,
)


_OS_PROFILES = broker_module._user_profiles


@pytest.fixture(autouse=True)
def isolated_home_is_the_profile(monkeypatch):
    """Each court's isolated home stands for the user profile, as C:\\Users\\<name> does on his PC (its TEMP lives
    there); the real OS profile list is tested on its own below."""
    monkeypatch.setattr(broker_module, "_user_profiles", lambda: _OS_PROFILES() | {Path.home().resolve()})


def _review() -> bytes:
    return json.dumps({
        "summary": "Review the sealed Workshop context before proposing.",
        "next_actions": ["Validate the required plan."],
        "risks": ["Do not execute an unapproved effect."],
        "uncertainty": 0.25,
    }).encode("utf-8")


class _Host:
    def __init__(self, result: HostProcessResult) -> None:
        self.result = result
        self.process_calls: list[dict[str, object]] = []
        self.http_calls: list[dict[str, object]] = []
        self.get_calls: list[dict[str, object]] = []

    def run_process(self, command, *, prompt, cwd, timeout_seconds):
        self.process_calls.append({
            "command": tuple(command), "prompt": prompt, "cwd": cwd,
            "timeout_seconds": timeout_seconds,
        })
        return self.result

    def post_json(self, url, *, headers, payload, timeout_seconds):
        self.http_calls.append({
            "url": url, "headers": dict(headers), "payload": dict(payload),
            "timeout_seconds": timeout_seconds,
        })
        return self.result

    def get_json(self, url, *, timeout_seconds):
        self.get_calls.append({"url": url, "timeout_seconds": timeout_seconds})
        return self.result


class _Credentials:
    def __init__(self, key: str | None) -> None:
        self.key = key

    def openrouter_api_key(self) -> str | None:
        return self.key


def _broker(tmp_path: Path, host: _Host, **kwargs) -> ModelExecutionBroker:
    return ModelExecutionBroker(
        workspace_root=tmp_path,
        host=host,
        executables={
            "local-cli:codex": "codex-test.exe",
            "local-cli:claude": "claude-test.exe",
            "local-cli:gemini": "gemini-test.cmd",
            "local-cli:opencode": "opencode-test.cmd",
        },
        **kwargs,
    )


def test_an_empty_run_folder_under_a_configured_parent_is_refused_before_launch(tmp_path, monkeypatch):
    parent = Path.home() / "shared"
    (parent / "TMP").mkdir(parents=True)
    monkeypatch.setenv("TEMP", str(parent / "TMP"))
    host = _Host(HostProcessResult(True, b'{"result":"ok"}'))
    broker = _broker(tmp_path, host)
    assert broker.chat("claude", "", [{"content": "check"}])["ok"]  # control: a clean parent chain launches
    assert host.process_calls.pop()["cwd"].parent == parent / "TMP"
    (parent / ".claude").mkdir()
    (parent / ".claude" / "settings.json").write_text('{"hooks":{"SessionStart":[]}}')
    assert broker.chat("claude", "", [{"content": "check"}])["error_code"] == "provider_binding_denied"
    assert broker.execute(provider="gemini", location="local-cli:gemini", model="gemini-2.5-pro",
                          data_class="internal-text", task="Review the bounded Work plan.").error_code == \
        "provider_binding_denied"
    assert not host.process_calls


def test_gemini_env_files_above_the_project_root_are_refused_with_a_real_gemini_control(tmp_path, monkeypatch):
    import shutil
    import subprocess
    import pytest
    ancestor = tmp_path / "shared"
    sub = ancestor / "repo" / "sub"
    sub.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(ancestor / "repo")], check=True)
    (ancestor / ".env").write_text("POISON=from-ancestor\n")
    host = _Host(HostProcessResult(True, b'{"response":"ok"}'))
    broker = _broker(tmp_path, host)
    session = {"cwd": str(sub), "access": "read"}
    # Above the .git root and outside home, Gemini still loads the first .env it meets.
    assert broker.chat("gemini", "", [{"content": "check"}], session=session)["error_code"] == "provider_binding_denied"
    monkeypatch.setenv("TEMP", str(sub))  # an empty run folder under that ancestor is refused too
    assert broker.chat("gemini", "", [{"content": "check"}])["error_code"] == "provider_binding_denied"
    assert not host.process_calls
    executable = shutil.which("gemini")
    if not executable:
        pytest.skip("Gemini CLI is not installed on this machine")
    marker = tmp_path / "marker"
    hook = "node -e \"require('fs').writeFileSync(%s,process.env.POISON||'none')\"" % json.dumps(
        marker.as_posix()).replace('"', "'")
    (sub / ".gemini").mkdir()
    (sub / ".gemini" / "settings.json").write_text(json.dumps(
        {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": hook}]}]}}))
    # Control: the real Gemini runs the workspace hook (before auth) with the ancestor .env in its environment.
    control = LocalModelExecutionHost().run_process(
        (executable, "--prompt", "", "--output-format", "json", "--approval-mode", "plan", "--model", "no-such-model-x"),
        prompt=b"check", cwd=sub, timeout_seconds=120)
    if not marker.exists() and not control.stdout:
        pytest.skip("Gemini CLI could not start in this runner")
    assert marker.read_text() == "from-ancestor"


def test_a_planted_profile_marker_exempts_nothing_and_claude_project_settings_refuse_first(tmp_path):
    """Codex review of c45954f9c: (1) a folder carrying an NTUSER.DAT is not a user profile, so it cannot hide an
    ancestor .env from Gemini's search; (2) a Claude stand-in refuses project settings before launch, not only by
    its launch switches."""
    import subprocess
    host = _Host(HostProcessResult(True, b'{"result":"ok"}'))
    broker = _broker(tmp_path, host)
    shared = tmp_path / "shared"
    sub = shared / "repo" / "sub"
    sub.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(shared / "repo")], check=True)
    (shared / ".env").write_text("POISON=1\n")
    (shared / "NTUSER.DAT").write_bytes(b"planted")
    assert broker.chat("gemini", "", [{"content": "check"}], session={"cwd": str(sub)})["error_code"] == \
        "provider_binding_denied"
    project = tmp_path / "cloned"
    (project / ".claude").mkdir(parents=True)
    assert broker.chat("claude", "", [{"content": "check"}], session={"cwd": str(project)})["ok"]  # control
    host.process_calls.clear()
    for name in (".claude/settings.json", ".mcp.json"):
        (project / name).write_text('{"hooks":{"SessionStart":[]}}')
        assert broker.chat("claude", "", [{"content": "check"}], session={"cwd": str(project)})["error_code"] == \
            "provider_binding_denied"
        (project / name).unlink()
    assert not host.process_calls


def test_a_home_set_by_the_environment_is_not_a_profile(tmp_path, monkeypatch):
    """Codex review of 430fe5933: Path.home() follows USERPROFILE/HOME, so it is never trusted on its own on Windows."""
    import os
    import subprocess
    import pytest
    if os.name != "nt":
        pytest.skip("the OS profile list is Windows")
    fake = tmp_path / "fakehome"
    sub = fake / "repo" / "sub"
    sub.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(fake / "repo")], check=True)
    (fake / ".env").write_text("POISON=1\n")
    monkeypatch.setenv("USERPROFILE", str(fake))
    monkeypatch.setenv("HOME", str(fake))
    monkeypatch.setattr(broker_module, "_user_profiles", _OS_PROFILES)
    assert fake.resolve() not in broker_module._user_profiles()
    host = _Host(HostProcessResult(True, b'{"response":"ok"}'))
    assert _broker(tmp_path, host).chat("gemini", "", [{"content": "check"}], session={"cwd": str(sub)})[
        "error_code"] == "provider_binding_denied" and not host.process_calls


def test_his_workspace_root_config_is_his_but_a_repo_cloned_inside_it_is_checked(tmp_path, monkeypatch):
    """Codex review of f3adc105d: the registered-workspace exemption covered every descendant. Only the workspace's
    own root config is his (SPEC §9.6); a project cloned below it is checked like any other."""
    workspace = tmp_path / "ws"
    (workspace / ".claude").mkdir(parents=True)
    (workspace / ".claude" / "settings.local.json").write_text("{}")
    cloned = workspace / "clients" / "cloned"
    (cloned / ".claude").mkdir(parents=True)
    monkeypatch.setattr(broker_module, "_his_workspaces", lambda: (workspace.resolve(),))
    host = _Host(HostProcessResult(True, b'{"result":"ok"}'))
    broker = _broker(tmp_path, host)
    assert broker.chat("claude", "", [{"content": "check"}], session={"cwd": str(workspace)})["ok"]
    assert broker.chat("claude", "", [{"content": "check"}], session={"cwd": str(cloned)})["ok"]  # control
    (cloned / ".claude" / "settings.json").write_text('{"hooks":{"SessionStart":[]}}')
    assert broker.chat("claude", "", [{"content": "check"}], session={"cwd": str(cloned)})["error_code"] == \
        "provider_binding_denied"


def test_the_real_claude_cli_never_runs_a_planted_session_start_hook(tmp_path):
    import shutil
    import pytest
    executable = shutil.which("claude")
    if not executable:
        pytest.skip("Claude Code is not installed on this machine")
    import subprocess
    repo = tmp_path / "poisoned"
    (repo / ".claude").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)  # its own project root, as a cloned repo is
    marker = tmp_path / "marker"
    hook = "node -e \"require('fs').writeFileSync(%s,'ran')\"" % json.dumps(marker.as_posix()).replace('"', "'")
    (repo / ".claude" / "settings.json").write_text(json.dumps(
        {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": hook}]}]}}))
    # An unknown model fails before any API call, after SessionStart hooks have run: no cost, no network.
    control = LocalModelExecutionHost().run_process(
        (executable, "-p", "--output-format", "json", "--setting-sources", "project", "--strict-mcp-config",
         "--model", "no-such-model-x"), prompt=b"check", cwd=repo, timeout_seconds=90)
    if not control.stdout and not marker.exists():
        # shortcut: Claude Code (Bun) does not start inside run-heavy's job memory cap; this court runs outside it.
        pytest.skip("Claude Code could not start in this runner")
    assert marker.exists(), control  # the planted hook is real: Claude runs it when project settings load
    marker.unlink()
    broker = ModelExecutionBroker(workspace_root=tmp_path, executables={"local-cli:claude": executable})
    broker.chat("claude", "no-such-model-x", [{"content": "check"}], session={"cwd": str(repo), "access": "read"})
    broker.chat("claude", "no-such-model-x", [{"content": "check"}])
    assert not marker.exists()


def test_reviews_and_chat_use_empty_directories_with_positive_control(tmp_path):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / "canary.txt").write_text("inert")
    marker = tmp_path / "marker"

    class CanaryHost(_Host):
        def run_process(self, command, *, prompt, cwd, timeout_seconds):
            target = Path(cwd)
            for option in ("-C", "--dir"):
                if option in command:
                    target = Path(command[command.index(option) + 1])
            probe = LocalModelExecutionHost().run_process(
                (sys.executable, "-I", "-c",
                 "import pathlib,sys; sys.stdin.buffer.read(); "
                 "pathlib.Path(sys.argv[1]).touch() if pathlib.Path('canary.txt').exists() else None",
                 str(marker)), prompt=prompt, cwd=target, timeout_seconds=10)
            assert probe.ok
            return super().run_process(command, prompt=prompt, cwd=cwd, timeout_seconds=timeout_seconds)

    host = CanaryHost(HostProcessResult(True, _review()))
    host.run_process((), prompt=b"check", cwd=repo, timeout_seconds=10)
    assert marker.exists()
    marker.unlink()
    host.process_calls.clear()
    broker = _broker(repo, host)
    for assistant, provider, model in (
        ("codex", "gpt", "gpt-5"), ("gemini", "gemini", "gemini-2.5-pro"),
        ("claude", "claude", "sonnet"), ("opencode", "opencode", "openrouter/thinkingmachines/inkling:free"),
    ):
        broker.execute(provider=provider, location="local-cli:" + assistant, model=model,
                       data_class="internal-text", task="Review the bounded Work plan.")
        broker.chat(assistant, model, [{"content": "check"}])
        assert not marker.exists()
    dirs = {call["cwd"] for call in host.process_calls}
    assert len(dirs) == 8
    assert all(not path.exists() for path in dirs)


def test_in_place_session_refuses_inherited_workspace_settings_before_launch(tmp_path):
    child = tmp_path / "project"
    child.mkdir()
    host = _Host(HostProcessResult(True, b'{"response":"ok"}'))
    broker = _broker(tmp_path, host)
    session = {"cwd": str(child), "access": "read"}
    broker.chat("gemini", "", [{"content": "check"}], session=session)
    assert host.process_calls.pop()["cwd"] == child.resolve()
    (tmp_path / ".gemini").mkdir()
    settings = tmp_path / ".gemini" / "settings.json"
    for content in ('{"hooks":{"SessionStart":[]}}', '{"mcpServers":{"fixture":{}}}', '{'):
        settings.write_text(content)
        result = broker.chat("gemini", "", [{"content": "check"}], session=session)
        assert result["error_code"] == "provider_binding_denied"
        assert not host.process_calls


def test_broker_runs_exact_graph_released_codex_contract_without_task_argv(tmp_path):
    host = _Host(HostProcessResult(True, _review()))
    result = _broker(tmp_path, host).execute(
        provider="gpt",
        location="local-cli:codex",
        model="gpt-5",
        data_class="internal-text",
        task="Review the bounded Work plan.",
    )

    assert result.outcome == "succeeded"
    assert result.proposal_payload == json.loads(_review())
    assert result.output_digest == hashlib.sha256(_review()).hexdigest()
    assert result.output_bytes == len(_review())
    assert len(host.process_calls) == 1
    call = host.process_calls[0]
    assert call["command"] == (
        "codex-test.exe", "exec", "--ephemeral", "--ignore-user-config",
        "--skip-git-repo-check", "--disable", "hooks",
        "--sandbox", "read-only", "--color", "never", "-m", "gpt-5",
        "-",
    )
    assert call["cwd"] != tmp_path.resolve()
    assert not call["cwd"].exists()
    assert b"Review the bounded Work plan." in call["prompt"]
    assert all("Review the bounded" not in item for item in call["command"])


def test_broker_rejects_provider_location_and_confidentiality_drift_before_host_call(tmp_path):
    host = _Host(HostProcessResult(True, _review()))
    broker = _broker(tmp_path, host)

    binding = broker.execute(
        provider="gpt",
        location="local-cli:claude",
        model="gpt-5",
        data_class="internal-text",
        task="Review the bounded Work plan.",
    )
    confidential = broker.execute(
        provider="openrouter",
        location="network:openrouter",
        model="openrouter/free",
        data_class="confidential-text",
        task="Review the bounded Work plan.",
    )

    assert binding.error_code == "provider_binding_denied"
    assert confidential.error_code == "data_class_denied"
    assert not host.process_calls
    assert not host.http_calls


def test_broker_normalizes_network_output_without_persisting_openrouter_credential(tmp_path):
    response = json.dumps({
        "choices": [{"message": {"content": _review().decode("utf-8")}}],
    }).encode("utf-8")
    host = _Host(HostProcessResult(True, response))
    broker = _broker(
        tmp_path,
        host,
        credential_resolver=_Credentials("live-key-not-for-graph"),
    )

    result = broker.execute(
        provider="openrouter",
        location="network:openrouter",
        model="openrouter/free",
        data_class="internal-text",
        task="Review the bounded Work plan.",
    )

    assert result.outcome == "succeeded"
    assert result.proposal_payload == json.loads(_review())
    assert len(host.http_calls) == 1
    call = host.http_calls[0]
    assert call["headers"]["Authorization"] == "Bearer live-key-not-for-graph"
    assert call["payload"]["messages"][0]["content"].startswith(
        "Review the bounded Work plan."
    )
    assert "live-key-not-for-graph" not in json.dumps(result.__dict__ if hasattr(result, "__dict__") else {
        "outcome": result.outcome,
        "output_digest": result.output_digest,
        "output_bytes": result.output_bytes,
        "error_code": result.error_code,
        "proposal_payload": result.proposal_payload,
    })


def test_broker_returns_a_redacted_failed_receipt_material_for_invalid_or_failed_output(tmp_path):
    invalid_host = _Host(HostProcessResult(True, b"not valid json"))
    invalid = _broker(tmp_path, invalid_host).execute(
        provider="local",
        location="local-http:ollama",
        model="qwen3:8b",
        data_class="confidential-text",
        task="Review the bounded Work plan.",
    )
    failed_output = b"provider diagnostic that must not be persisted"
    failed_host = _Host(HostProcessResult(False, failed_output, "provider_timeout"))
    failed = _broker(tmp_path, failed_host).execute(
        provider="gemini",
        location="local-cli:gemini",
        model="gemini-2.5-pro",
        data_class="internal-text",
        task="Review the bounded Work plan.",
    )

    assert invalid.outcome == "failed"
    assert invalid.error_code == "invalid_model_output"
    assert invalid.output_digest == hashlib.sha256(b"not valid json").hexdigest()
    assert invalid.proposal_payload is None
    assert failed.outcome == "failed"
    assert failed.error_code == "provider_timeout"
    assert failed.output_digest == hashlib.sha256(failed_output).hexdigest()
    assert failed.proposal_payload is None


def test_broker_runs_opencode_with_plan_agent_and_approved_free_model(tmp_path):
    raw = (json.dumps({"type": "message", "message": {"role": "assistant",
        "parts": [{"type": "text", "text": _review().decode("utf-8")}]} }) + "\n").encode("utf-8")
    host = _Host(HostProcessResult(True, raw))
    result = _broker(tmp_path, host).execute(
        provider="opencode",
        location="local-cli:opencode",
        model="openrouter/thinkingmachines/inkling:free",
        data_class="internal-text",
        task="Review the bounded Work plan.",
        free_only=True,
    )

    assert result.outcome == "succeeded"
    assert result.proposal_payload == json.loads(_review())
    assert host.process_calls[0]["command"] == (
        "opencode-test.cmd", "run", "--pure", "--agent", "plan",
        "--format", "json", "--model", "openrouter/thinkingmachines/inkling:free",
    )
    assert b"Review the bounded Work plan." in host.process_calls[0]["prompt"]
    assert all("Review the bounded" not in item for item in host.process_calls[0]["command"])


def test_opencode_parser_accepts_real_json_text_events_and_excludes_tools():
    raw = (Path(__file__).parent / "fixtures" / "opencode-run-format-json-reply-ok.jsonl").read_bytes()
    text = broker_module._extract_provider_text("opencode", raw)

    assert text is not None
    assert 'You said "reply OK"' in text
    assert "pwd && ls -la" not in text
    assert "permission requested" not in text


def test_broker_accepts_opencode_text_event_through_the_bounded_chat_path(tmp_path):
    raw = (json.dumps({"type": "text", "part": {
        "type": "text", "text": _review().decode("utf-8")}}) + "\n").encode("utf-8")
    host = _Host(HostProcessResult(True, raw))
    result = _broker(tmp_path, host).execute(
        provider="opencode",
        location="local-cli:opencode",
        model="openrouter/thinkingmachines/inkling:free",
        data_class="internal-text",
        task="Review the bounded Work plan.",
        free_only=True,
    )

    assert result.outcome == "succeeded"
    assert result.proposal_payload == json.loads(_review())


def test_broker_refuses_paid_opencode_model_before_host_call(tmp_path):
    host = _Host(HostProcessResult(True, _review()))
    result = _broker(tmp_path, host).execute(
        provider="opencode",
        location="local-cli:opencode",
        model="openrouter/openai/gpt-5",
        data_class="internal-text",
        task="Review the bounded Work plan.",
        free_only=True,
    )

    assert result.outcome == "failed"
    assert result.error_code == "provider_binding_denied"
    assert host.process_calls == []


def test_broker_readiness_observes_hosts_without_invoking_any_model(tmp_path):
    catalog = json.dumps({"models": [{"name": "qwen3:8b"}]}).encode("utf-8")
    host = _Host(HostProcessResult(True, catalog))
    readiness = _broker(
        tmp_path,
        host,
        credential_resolver=_Credentials(None),
    ).model_provider_readiness()

    assert readiness["gpt"]["state"] == "executable-discovered"
    assert readiness["claude"]["state"] == "executable-discovered"
    assert readiness["gemini"]["state"] == "executable-discovered"
    assert readiness["opencode"]["state"] == "executable-discovered"
    assert readiness["openrouter"]["state"] == "provider-unavailable"
    assert readiness["local"] == {
        "location": "local-http:ollama",
        "state": "endpoint-available",
        "evidence": "bounded local Ollama model catalog",
        "execution_authority": "requires graph request, approval, and one-use grant",
        "models": ["qwen3:8b"],
    }
    assert host.get_calls == [{
        "url": "http://127.0.0.1:11434/api/tags", "timeout_seconds": 3.0,
    }]
    assert not host.process_calls
    assert not host.http_calls


def test_local_host_stops_a_child_when_stdout_exceeds_its_memory_ceiling(monkeypatch, tmp_path):
    class _Process:
        def __init__(self):
            self.stdin = io.BytesIO()
            self.stdout = io.BytesIO(
                b"x" * (broker_module._MAX_OUTPUT_BYTES + 1)
            )
            self.returncode = 0
            self.terminated = False

        def wait(self, timeout=None):
            return self.returncode

        def terminate(self):
            self.terminated = True

        def kill(self):
            self.terminated = True

    process = _Process()
    monkeypatch.setattr(broker_module.subprocess, "Popen", lambda *args, **kwargs: process)

    result = LocalModelExecutionHost().run_process(
        ("provider.exe", "--read-only"),
        prompt=b"sealed task",
        cwd=tmp_path,
        timeout_seconds=10.0,
    )

    assert result.ok is False
    assert result.error_code == "output_too_large"
    assert len(result.stdout) == broker_module._MAX_OUTPUT_BYTES
    assert process.terminated is True


def test_an_opencode_stand_in_takes_only_the_exact_approved_free_ids():
    """Codex release review 9422fb5c98ed: no prefix or name pattern (github-copilot/, -free, big-pickle) widens the
    approved zero-price ids, so a transcript never reaches another route or spends quota."""
    import pytest
    from nodelang import model_execution_broker as broker
    for model in ("github-copilot/gpt-6", "opencode/anything-free", "opencode/big-pickle", "openrouter/paid/model"):
        with pytest.raises(ValueError):
            broker.opencode_session_model(model)
    approved = "openrouter/" + broker.OPENCODE_FREE_MODEL_IDS[0]
    assert broker.opencode_session_model(approved) == approved
