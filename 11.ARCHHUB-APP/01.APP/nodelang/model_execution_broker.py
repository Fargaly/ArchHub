"""Physical, non-authoritative host bridge for released BABOOM model adapters.

The broker deliberately has no CellStore, Work queue, session ledger, or policy
state.  The Universal Cell graph owns request, approval, grant, proposal, and
receipt.  This module receives one already-authorized, bounded invocation and
returns transient provider output for the caller to reconcile through that
existing graph path.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import os
import shutil
import subprocess
import tempfile
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Protocol, Sequence


_MAX_TASK_BYTES = 64 * 1024
_MAX_OUTPUT_BYTES = 64 * 1024
_PROCESS_READ_CHUNK_BYTES = 4 * 1024
_MAX_MODEL_BYTES = 160
_MAX_READY_MODELS = 32
_ALLOWED_DATA_CLASSES = frozenset({
    "public-text", "internal-text", "confidential-text",
})
_LOCAL_ONLY_DATA_CLASS = "confidential-text"


def data_class_allows(data_class: str, location: str) -> bool:
    """The one data-class rule, for the broker and every direct router caller (Darwish): a known class only, and
    confidential text only ever reaches the local Ollama runtime."""
    return data_class in _ALLOWED_DATA_CLASSES and (data_class != _LOCAL_ONLY_DATA_CLASS or location == "local-http:ollama")
_REVIEW_FIELDS = frozenset({"summary", "next_actions", "risks", "uncertainty"})
OPENCODE_FREE_MODEL_IDS = (
    "qwen/qwen3.8-27b:free",
    "nex-agi/nex-n2.5-pro:free",
    "thinkingmachines/inkling:free",
    "poolside/laguna-s-2.1:free",
)
OPENCODE_DEFAULT_FREE_MODEL_ID = "thinkingmachines/inkling:free"
OPENCODE_DEFAULT_CLI_MODEL = "openrouter/" + OPENCODE_DEFAULT_FREE_MODEL_ID


def opencode_free_cli_model(model: object = "") -> str:
    """OpenCode receives only exact approved zero-price OpenRouter model ids."""
    text = str(model or "").strip()
    if text.startswith("opencode/"):
        text = text[len("opencode/"):]
    if not text:
        text = OPENCODE_DEFAULT_CLI_MODEL
    if any(ch.isspace() for ch in text) or not text.startswith("openrouter/"):
        raise ValueError("OpenCode requires an approved free OpenRouter model.")
    model_id = text[len("openrouter/"):]
    if model_id not in OPENCODE_FREE_MODEL_IDS:
        raise ValueError("OpenCode requires an approved free OpenRouter model.")
    return "openrouter/" + model_id


@dataclass(frozen=True, slots=True)
class HostProcessResult:
    """Transient result from one child process or HTTP operation."""

    ok: bool
    stdout: bytes = b""
    error_code: str = ""


@dataclass(frozen=True, slots=True)
class ModelExecutionResult:
    """Transient, bounded result to settle through the graph receipt path."""

    outcome: str
    output_digest: str
    output_bytes: int
    error_code: str
    proposal_payload: dict[str, object] | None = None


class ModelExecutionHost(Protocol):
    """Physical host operations; implementations must not persist semantic state."""

    def run_process(
        self,
        command: Sequence[str],
        *,
        prompt: bytes,
        cwd: Path,
        timeout_seconds: float,
    ) -> HostProcessResult:
        ...

    def post_json(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        payload: Mapping[str, object],
        timeout_seconds: float,
    ) -> HostProcessResult:
        ...

    def get_json(
        self,
        url: str,
        *,
        timeout_seconds: float,
    ) -> HostProcessResult:
        ...


class OpenRouterCredentialResolver(Protocol):
    """Resolve a live key outside the graph and never serialize it."""

    def openrouter_api_key(self) -> str | None:
        ...


class EnvironmentOpenRouterCredentialResolver:
    """Read the caller-provisioned key only at the physical boundary."""

    def openrouter_api_key(self) -> str | None:
        value = os.environ.get("OPENROUTER_API_KEY")
        return value if value else None


class ApplicationOpenRouterCredentialResolver:
    """Explicit opt-in to this OS user's existing application credential store.

    The owning entry point must select this resolver; a generic broker does not
    gain access to application credentials merely by being constructed.
    """

    def openrouter_api_key(self) -> str | None:
        from .model_router import ModelRouteRefused, discover_key

        try:
            key, _source = discover_key("openrouter")
        except ModelRouteRefused:
            return None
        return key or None


def _opencode_environment(environ):
    from .agent_runtime_defs.opencode import server_password_environment
    return server_password_environment(environ)


def _without_git_bash(environ):
    """cursor-agent wraps every hook in PowerShell but runs it in Git Bash when it sees Git Bash's markers,
    so every hook fails with exit 2 and blocks every tool. Without the markers it runs them in PowerShell."""
    return {key: value for key, value in environ.items() if key.upper() not in ("MSYSTEM", "EXEPATH", "SHELL")}


# Per agent CLI (program name prefix): the environment its child needs; every other program inherits.
_LAUNCH_ENVIRONMENTS = {"opencode": _opencode_environment, "cursor-agent": _without_git_bash}


def launch_environment(command):
    """The child's environment, or None to inherit: OpenCode gets its own random server password;
    cursor-agent loses the Git Bash markers that break its hooks."""
    name = Path(str(command[0])).stem.casefold() if command else ""
    for prefix, build in _LAUNCH_ENVIRONMENTS.items():
        if name.startswith(prefix):
            env = build(os.environ)
            if prefix == "opencode" and "--dir" not in command and not env.get("OPENCODE_CONFIG_CONTENT"):
                # A one-turn chat (no --dir) never needs compaction; on small-context models OpenCode's automatic
                # compaction re-prompts itself in a loop and fills the 64 KB output cap (measured 2026-12-07).
                env["OPENCODE_CONFIG_CONTENT"] = '{"compaction":{"auto":false}}'
            return env
    return None

class LocalModelExecutionHost:
    """Default subprocess and HTTP implementation for one broker invocation."""

    @staticmethod
    def _close_stream(stream: object) -> None:
        try:
            close = getattr(stream, "close")
            close()
        except (AttributeError, OSError, ValueError):
            pass

    @classmethod
    def _stop_process(cls, process: subprocess.Popen[bytes]) -> None:
        """Stop only the child started for this exact broker invocation."""
        try:
            process.terminate()
        except OSError:
            pass
        try:
            process.wait(timeout=1.0)
        except (subprocess.TimeoutExpired, OSError):
            try:
                process.kill()
            except OSError:
                pass
        cls._close_stream(process.stdin)
        cls._close_stream(process.stdout)

    def run_process(
        self,
        command: Sequence[str],
        *,
        prompt: bytes,
        cwd: Path,
        timeout_seconds: float,
    ) -> HostProcessResult:
        try:
            process = subprocess.Popen(
                tuple(command),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                cwd=str(cwd),
                env=launch_environment(command),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError:
            return HostProcessResult(False, error_code="provider_unavailable")
        stdout = bytearray()
        output_too_large = threading.Event()
        stream_error = threading.Event()

        def write_prompt() -> None:
            stream = process.stdin
            if stream is None:
                stream_error.set()
                return
            try:
                stream.write(prompt)
                stream.close()
            except (BrokenPipeError, OSError, ValueError):
                # A provider may finish before consuming all stdin. Its return
                # code decides the outcome; the task never leaves this process.
                pass

        def read_stdout() -> None:
            stream = process.stdout
            if stream is None:
                stream_error.set()
                return
            try:
                while True:
                    chunk = stream.read(_PROCESS_READ_CHUNK_BYTES)
                    if not chunk:
                        return
                    remaining = _MAX_OUTPUT_BYTES - len(stdout)
                    if remaining > 0:
                        stdout.extend(chunk[:remaining])
                    if len(chunk) > remaining:
                        output_too_large.set()
                        self._stop_process(process)
                        return
            except (OSError, ValueError):
                stream_error.set()

        writer = threading.Thread(target=write_prompt, daemon=True)
        reader = threading.Thread(target=read_stdout, daemon=True)
        writer.start()
        reader.start()
        try:
            process.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            self._stop_process(process)
            writer.join(timeout=1.0)
            reader.join(timeout=1.0)
            return HostProcessResult(False, bytes(stdout), "provider_timeout")
        writer.join(timeout=1.0)
        reader.join(timeout=1.0)
        if output_too_large.is_set():
            return HostProcessResult(False, bytes(stdout), "output_too_large")
        if stream_error.is_set():
            return HostProcessResult(False, bytes(stdout), "provider_failed")
        if process.returncode != 0:
            return HostProcessResult(False, bytes(stdout), "provider_failed")
        return HostProcessResult(True, bytes(stdout))

    def post_json(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        payload: Mapping[str, object],
        timeout_seconds: float,
    ) -> HostProcessResult:
        encoded = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=encoded,
            method="POST",
            headers=dict(headers),
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
                body = response.read(_MAX_OUTPUT_BYTES + 1)
        except urllib.error.HTTPError as exc:
            # Never retain provider error bodies or headers: they may echo input
            # or credentials. The status alone distinguishes actionable failures.
            code = {
                401: "provider_authentication_failed",
                402: "provider_credits_required",
                403: "provider_access_denied",
                429: "provider_rate_limited",
            }.get(exc.code, "provider_http_error")
            try:
                exc.close()
            except Exception:
                pass  # Cleanup failure must not replace the sanitized status.
            return HostProcessResult(False, error_code=code)
        except TimeoutError:
            return HostProcessResult(False, error_code="provider_timeout")
        except urllib.error.URLError as exc:
            return HostProcessResult(False, error_code=(
                "provider_timeout" if isinstance(exc.reason, TimeoutError)
                else "provider_unavailable"))
        except Exception:
            return HostProcessResult(False, error_code="provider_unavailable")
        if len(body) > _MAX_OUTPUT_BYTES:
            return HostProcessResult(False, body[:_MAX_OUTPUT_BYTES], "output_too_large")
        return HostProcessResult(True, body)

    def get_json(
        self,
        url: str,
        *,
        timeout_seconds: float,
    ) -> HostProcessResult:
        request = urllib.request.Request(url, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
                body = response.read(_MAX_OUTPUT_BYTES + 1)
        except Exception:
            return HostProcessResult(False, error_code="provider_unavailable")
        if len(body) > _MAX_OUTPUT_BYTES:
            return HostProcessResult(False, body[:_MAX_OUTPUT_BYTES], "output_too_large")
        return HostProcessResult(True, body)


def _bounded_text(value: object, label: str, limit: int) -> str:
    if type(value) is not str:
        raise ValueError("%s is invalid" % label)
    normalized = value.strip()
    if not normalized or len(normalized.encode("utf-8")) > limit:
        raise ValueError("%s exceeds its bound" % label)
    return normalized


def _failed(raw: bytes, error_code: str) -> ModelExecutionResult:
    return ModelExecutionResult(
        "failed",
        hashlib.sha256(raw).hexdigest(),
        len(raw),
        error_code,
    )


def _extract_provider_text(provider: str, raw: bytes) -> str | None:
    if len(raw) > _MAX_OUTPUT_BYTES:
        return None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    text = text.strip()
    if not text:
        return None
    if provider == "opencode":
        return _extract_opencode_text(text)
    if provider not in {"claude", "gemini", "openrouter", "local"}:
        return text
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return text
    if not isinstance(payload, Mapping):
        return text
    if provider == "openrouter":
        choices = payload.get("choices")
        if isinstance(choices, list) and choices:
            message = choices[0].get("message") if isinstance(choices[0], Mapping) else None
            content = message.get("content") if isinstance(message, Mapping) else None
            if type(content) is str:
                return content.strip() or None
    if provider == "local":
        response = payload.get("response")
        if type(response) is str:
            return response.strip() or None
    for key in ("result", "text", "response"):
        value = payload.get(key)
        if type(value) is str:
            return value.strip() or None
    return text


def _text_from_opencode_value(value: object, *, assistant_only: bool = False) -> list[str]:
    if isinstance(value, str):
        return [value] if not assistant_only else []
    if isinstance(value, list):
        pieces: list[str] = []
        for item in value:
            pieces.extend(_text_from_opencode_value(item, assistant_only=assistant_only))
        return pieces
    if not isinstance(value, Mapping):
        return []
    role = str(value.get("role") or value.get("author") or "").casefold()
    kind = str(value.get("type") or "").casefold()
    if role in {"tool", "user"} or kind in {
        "error", "reasoning", "reasoning_delta", "reasoning-part",
        "tool", "tool_use", "tool-call", "tool-result",
    }:
        return []
    nested_assistant = assistant_only or role == "assistant" or kind in {
        "assistant", "message", "message.output", "assistant.message", "text",
    }
    pieces: list[str] = []
    for key in ("text", "content", "result", "response"):
        item = value.get(key)
        if isinstance(item, str) and (
            nested_assistant or role == "assistant" or kind == "text"
        ):
            pieces.append(item)
        elif isinstance(item, (list, tuple, dict)):
            pieces.extend(_text_from_opencode_value(item, assistant_only=nested_assistant))
    for key in ("message", "part", "parts", "delta"):
        if key in value:
            pieces.extend(_text_from_opencode_value(value[key], assistant_only=nested_assistant))
    return pieces


def _extract_opencode_text(text: str) -> str | None:
    payloads: list[object] = []
    try:
        payloads.append(json.loads(text))
    except json.JSONDecodeError:
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                payloads.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    pieces: list[str] = []
    for payload in payloads:
        pieces.extend(_text_from_opencode_value(payload, assistant_only=False))
    answer = "".join(pieces).strip()
    return answer or None


def _parse_review_payload(
    provider: str, raw: bytes, *, decoded_text: str | None = None,
) -> dict[str, object] | None:
    text = decoded_text if decoded_text is not None else _extract_provider_text(provider, raw)
    if text is None:
        return None
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict) or set(payload) != _REVIEW_FIELDS:
        return None
    summary = payload.get("summary")
    actions = payload.get("next_actions")
    risks = payload.get("risks")
    uncertainty = payload.get("uncertainty")
    if (
        type(summary) is not str
        or not summary.strip()
        or len(summary.strip().encode("utf-8")) > 1_200
        or not isinstance(actions, list)
        or not 1 <= len(actions) <= 8
        or not isinstance(risks, list)
        or len(risks) > 4
        or type(uncertainty) not in (int, float)
        or not math.isfinite(float(uncertainty))
        or not 0.0 <= float(uncertainty) <= 1.0
    ):
        return None
    normalized_actions: list[str] = []
    normalized_risks: list[str] = []
    for values, output in ((actions, normalized_actions), (risks, normalized_risks)):
        for value in values:
            if type(value) is not str or not value.strip():
                return None
            text_value = value.strip()
            if len(text_value.encode("utf-8")) > 280:
                return None
            output.append(text_value)
    return {
        "summary": summary.strip(),
        "next_actions": normalized_actions,
        "risks": normalized_risks,
        "uncertainty": float(uncertainty),
    }


# Codex features a chat turn never needs (codex features list, 2026-09-29):
# its shell, browser and computer control, plugins, apps, memories, agents.
_CODEX_CHAT_FEATURES_OFF = (
    "shell_tool", "unified_exec", "hooks", "plugins", "memories", "apps", "browser_use",
    "browser_use_external", "in_app_browser", "computer_use", "multi_agent", "image_generation",
    "skill_mcp_dependency_install", "tool_suggest", "goals", "code_mode_host", "remote_plugin",
    "plugin_sharing", "workspace_dependencies",
)


def opencode_session_model(model: object = "") -> str:
    """A session stand-in uses only the exact approved free model ids (OPENCODE_FREE_MODEL_IDS): no prefix or name
    pattern widens it (Codex release review 9422fb5c98ed: a pattern let a transcript reach other routes or quota)."""
    text = str(model or "").strip()
    if any(ch.isspace() for ch in text):
        raise ValueError("invalid OpenCode model")
    return opencode_free_cli_model(text)


_SESSION_EFFORT = {"low": "low", "medium": "medium", "high": "high", "xhigh": "xhigh", "max": "xhigh"}


# Project files an assistant loads from its folder or any parent (hooks, MCP servers, extensions, env)
# that no launch switch turns off; a session stand-in refuses a folder holding one (res-117 §2).
_PROJECT_CONFIG = {
    "gemini": (".gemini/settings.json", ".gemini/extensions", ".gemini/.env", ".env"),
    "opencode": ("opencode.json", "opencode.jsonc", ".opencode"),
    "codex": (".codex/config.toml", ".codex/hooks.json"),
    "copilot": (".github/hooks", ".github/mcp.json", ".copilot"),
    # Claude also launches with --setting-sources "" --strict-mcp-config; refusing first means no launch switch is
    # the only guard (Codex review of c45954f9c).
    "claude": (".claude/settings.json", ".claude/settings.local.json", ".mcp.json"),
}


def _user_profiles() -> set:
    """The real user profile folders, from the OS profile list on Windows (never from a file a folder could carry,
    nor from USERPROFILE/HOME, which the environment sets); elsewhere the home folder."""
    if os.name != "nt":
        return {Path.home().resolve()}
    import winreg
    found = set()
    try:
        key = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as profiles:
            for index in range(winreg.QueryInfoKey(profiles)[0]):
                with winreg.OpenKey(profiles, winreg.EnumKey(profiles, index)) as one:
                    path = str(winreg.QueryValueEx(one, "ProfileImagePath")[0])
                if "%" not in path:  # service profiles name %systemroot%; a variable is the environment again
                    found.add(Path(path).resolve())
    except OSError as unread:  # no profile is exempt: more is refused, never less
        import logging
        logging.getLogger(__name__).warning("User profile list unreadable: %s", unread)
    return found


def _his_workspaces() -> tuple:
    """His registered workspaces (SPEC §9.6: open to his own agents): their own agent config is his, not a project's."""
    try:
        from .workspace_roots_catalogue import read_registered_roots
        return tuple(Path(row["path"]).resolve() for row in read_registered_roots()[0].values())
    except Exception:  # noqa: BLE001 - unreadable catalogue: nothing is trusted, so more is refused, never less
        return ()
# The empty run folder's parents must carry no agent configuration or instructions at all.
_ANY_PROJECT_CONFIG = tuple(name for names in _PROJECT_CONFIG.values() for name in names) + (
    ".claude", "CLAUDE.md", "AGENTS.md", "GEMINI.md", ".gemini")
# Gemini CLI's findEnvFile walks every parent to the drive root (past .git and home) for these and loads the
# first one into its environment, hooks included (0.68.0, measured: an .env above the repo reached a hook).
_TO_DRIVE_ROOT = (".gemini/.env", ".env")


def _check_session_directory(assistant: str, cwd: str, names: tuple = ()) -> Path:
    """The resolved session folder, or ValueError when it or a parent up to its project root
    (.git) holds project configuration the assistant would load; env files up to the drive root.
    A real user profile folder (the OS profile list) and his registered workspaces hold his own config."""
    if not cwd:
        raise ValueError("missing session directory")
    names = names or _PROJECT_CONFIG.get(assistant, ())
    try:
        root = Path(cwd).resolve(strict=True)
        if not root.is_dir():
            raise ValueError("invalid session directory")
        profiles, workspaces = _user_profiles(), _his_workspaces()
        in_project = True
        for folder in (root, *root.parents):
            if folder != root and folder in profiles:
                in_project = False
                continue
            if folder in workspaces:
                continue  # his registered workspace's own root config; a project cloned below it is still checked
            for name in names if in_project else [n for n in names if n in _TO_DRIVE_ROOT]:
                try:
                    (folder / name).lstat()
                except FileNotFoundError:
                    continue
                raise ValueError("workspace configuration is not isolated")
            if (folder / ".git").exists():  # other project config is read up to the project root only
                in_project = False
    except (OSError, RuntimeError) as exc:
        raise ValueError("cannot verify session directory") from exc
    return root


def local_cli_session_command(assistant: str, executable: str, model: str, effort: str, access: str, cwd: str = "") -> tuple:
    """The argv when a local assistant stands in for a Claude Code session (ArchHub Switch):
    the session's effort and permission level translated to the assistant's own switches.
    access: read (plan mode), write (default/acceptEdits/auto), full (bypassPermissions)."""
    cwd = str(_check_session_directory(assistant, cwd))
    effort = _SESSION_EFFORT.get(effort, "medium")
    three = "high" if effort == "xhigh" else effort  # assistants without xhigh
    if access not in ("read", "write", "full"):
        raise ValueError("unknown access level")
    with_model = ("--model", model) if model else ()
    if assistant == "codex":
        # Codex runs its tools through helper programs beside its own exe; only the desktop install ships them.
        installs = sorted(Path(os.environ.get("LOCALAPPDATA", "")).glob("OpenAI/Codex/bin/*/codex.exe"),
                          key=lambda p: p.stat().st_mtime, reverse=True)
        executable = next((str(p) for p in installs if (p.parent / "codex-code-mode-host.exe").is_file()), executable)
        # shortcut: Codex's Windows sandbox only starts commands when Codex inherits a visible console, which a
        # background stand-in never has ("Access is denied"); so it runs unsandboxed like ArchHub's Codex lanes,
        # read access is enforced by the session instruction. Revisit when Codex's sandbox works headless.
        # MCP servers are switched off so a turn enrols no Workshop session.
        sandbox = "danger-full-access"
        return (executable, "exec", "--ephemeral", "--skip-git-repo-check", "--disable", "hooks", "-c", "mcp_servers={}",
                "--sandbox", sandbox, "--color", "never", "-c", 'model_reasoning_effort="%s"' % effort)             + (("-m", model) if model else ()) + ("-",)
    if assistant == "copilot":
        tools = ("--available-tools", "") if access == "read" else ("--allow-all-tools",)
        return (executable, "--prompt", "", "--silent", "--no-ask-user", "--reasoning-effort", three) + tools + with_model
    if assistant == "opencode":
        # OpenCode resolves files from --dir (not the process folder); a background build agent must auto-approve.
        return (executable, "run", "--pure", "--agent", "plan" if access == "read" else "build", "--format", "json",
                "--model", opencode_session_model(model)) + (("--dir", cwd) if cwd else ()) + (() if access == "read" else ("--auto",))
    if assistant == "gemini":  # Gemini CLI has no effort switch; permissions map to its approval modes
        mode = {"read": "plan", "write": "auto_edit", "full": "yolo"}[access]
        return (executable, "--prompt", "", "--output-format", "json", "--approval-mode", mode,
                "--allowed-mcp-server-names", "none", "--extensions", "none") + with_model
    if assistant == "claude":
        mode = {"read": "plan", "write": "acceptEdits", "full": "bypassPermissions"}[access]
        return (executable, "-p", "--output-format", "json", "--no-session-persistence", "--permission-mode", mode,
                "--setting-sources", "", "--strict-mcp-config") + with_model
    raise ValueError("unknown assistant")


def local_cli_chat_command(assistant: str, executable: str, model: str = "") -> tuple:
    """The one argv a local-cli chat turn runs: tools off where the assistant can,
    no session, and none of the person's own configuration -- no MCP servers
    (ArchHub's own coordination server enrols a session on start), no hooks, no
    plugins or skills -- so a chat turn runs no command, reads and writes no file,
    and writes nothing to the graph. Where the machine's managed requirements
    force Codex hooks on, ArchHub's deny-only scope gate and its read-only Stop
    hook still run; the Stop hook may keep a small per-session guard file on disk."""
    if assistant == "copilot":
        return (executable, "--prompt", "", "--silent", "--no-ask-user",
                "--available-tools", "", "--reasoning-effort", "medium") + (("--model", model) if model else ())
    if assistant == "opencode":
        # The same free/subscription rule as a session stand-in (OpenCode Zen free models answer with no key).
        return (executable, "run", "--pure", "--agent", "plan", "--format", "json",
                "--model", opencode_session_model(model))
    with_model = ("--model", model) if model else ()
    return {
        "claude": (executable, "-p", "--output-format", "json", "--tools", "",
                   "--no-session-persistence", "--permission-mode", "plan",
                   "--strict-mcp-config", "--setting-sources", "", "--disable-slash-commands")
                  + with_model,
        # --ignore-user-config drops config.toml (its MCP servers); every tool
        # feature is switched off, so a chat turn runs no command and reads no
        # file. Hooks stay on where the machine's managed requirements force
        # them: ArchHub's own deny-only scope gate and the read-only Stop hook.
        # The empty chat folder is no git repository.
        "codex": (executable, "exec", "--ephemeral", "--ignore-user-config", "--skip-git-repo-check",
                  "--sandbox", "read-only", "--color", "never", "-c", 'model_reasoning_effort="medium"')
                 + tuple(arg for feature in _CODEX_CHAT_FEATURES_OFF for arg in ("--disable", feature))
                 + (("-m", model) if model else ()) + ("-",),
        "gemini": (executable, "--prompt", "", "--output-format", "json", "--approval-mode", "plan",
                   "--allowed-mcp-server-names", "none", "--extensions", "none") + with_model,
    }[assistant]


# How each local assistant's chat answer is unwrapped (_extract_provider_text):
# claude and gemini print one JSON object; codex prints text; opencode emits
# JSON events from `opencode run --format json`.
_CHAT_EXTRACT = {"copilot": "copilot", "claude": "claude", "gemini": "gemini", "codex": "gpt", "opencode": "opencode"}


class ModelExecutionBroker:
    """Translate a graph-released adapter location into one bounded host call."""

    def __init__(
        self,
        *,
        workspace_root: Path,
        host: ModelExecutionHost | None = None,
        credential_resolver: OpenRouterCredentialResolver | None = None,
        executables: Mapping[str, str] | None = None,
        timeout_seconds: float = 300.0,
        max_output_tokens: int = 1200,
    ) -> None:
        root = Path(workspace_root).resolve()
        if not root.is_dir():
            raise ValueError("model broker workspace root is unavailable")
        if type(timeout_seconds) not in (int, float) or not 1.0 <= float(timeout_seconds) <= 900.0:
            raise ValueError("model broker timeout is invalid")
        if type(max_output_tokens) is not int or not 1 <= max_output_tokens <= 4096:
            raise ValueError("model broker output token budget is invalid")
        self._workspace_root = root
        self._host = host or LocalModelExecutionHost()
        self._credential_resolver = (
            credential_resolver or EnvironmentOpenRouterCredentialResolver()
        )
        self._executables = dict(executables or {})
        self._timeout_seconds = float(timeout_seconds)
        self._max_output_tokens = max_output_tokens

    def _executable(self, location: str) -> str | None:
        from .agent_runtime_registry import RUNTIMES
        configured = self._executables.get(location)
        if configured:
            return configured
        candidates = {
            "local-cli:copilot": (str(Path(os.environ.get("APPDATA", "")) / "npm" / "copilot.cmd"), "copilot.exe", "copilot.cmd", "copilot"),
            "local-cli:codex": (str(Path.home() / ".codex" / ".sandbox-bin" / "codex.exe"), "codex.exe", "codex"),
            "local-cli:claude": (str(Path.home() / ".local" / "bin" / "claude.exe"), "claude.exe", "claude"),
            "local-cli:gemini": (str(Path(os.environ.get("APPDATA", "")) / "npm" / "gemini.cmd"), "gemini.exe", "gemini.cmd", "gemini"),
            "local-cli:opencode": (str(Path(os.environ.get("APPDATA", "")) / "npm" / "opencode.cmd"),
                                   *(name + '.exe' for name in RUNTIMES['opencode']['executables']), "opencode.cmd", "opencode"),
        }.get(location, ())
        for candidate in candidates:
            path = Path(candidate)
            if path.is_file():
                return str(path)
            resolved = shutil.which(candidate)
            if resolved:
                return resolved
        return None

    def local_cli_executable(self, assistant: str) -> str | None:
        """The program a local-cli/<assistant> chat would run, or None."""
        return self._executable("local-cli:" + str(assistant))

    def _run_isolated(self, command, *, prompt: bytes, timeout_seconds: float) -> HostProcessResult:
        """Run a CLI in a fresh EMPTY folder, so no project hooks, MCP servers or settings load.
        A CLI (or a helper it started) can still hold the folder when the turn ends; the
        answer stands and the folder is left for the OS temp sweep."""
        # TEMP read now: tempfile caches its first folder for the life of the process.
        with tempfile.TemporaryDirectory(prefix="archhub-chat-", dir=os.environ.get("TEMP") or None,
                                         ignore_cleanup_errors=True) as empty:
            try:
                _check_session_directory("", empty, _ANY_PROJECT_CONFIG)
            except ValueError:
                return HostProcessResult(False, b"", "provider_binding_denied")
            return self._host.run_process(command, prompt=prompt, cwd=Path(empty), timeout_seconds=timeout_seconds)

    def chat(self, assistant: str, model: str, messages, *,
             timeout_seconds: float | None = None, session: Mapping | None = None) -> dict[str, object]:
        """ONE free-text chat turn through a signed-in local assistant.

        Chat mode, not the review format: the messages become one transcript
        prompt with no JSON contract, and the answer's text comes back as-is.
        The assistant runs with its tools off where it has that switch, keeps no
        session, and starts in a fresh EMPTY folder -- never the workspace --
        so it does not begin inside project or client files. Nothing is stored.
        """
        if assistant not in _CHAT_EXTRACT:
            return {"ok": False, "error_code": "provider_binding_denied"}
        if model and (len(model.encode("utf-8")) > _MAX_MODEL_BYTES or any(ch.isspace() for ch in model)):
            return {"ok": False, "error_code": "invalid_invocation"}
        lines = []
        for row in messages:
            content = row.get("content") if isinstance(row, Mapping) else None
            if type(content) is not str or not content.strip():
                return {"ok": False, "error_code": "invalid_invocation"}
            role = str(row.get("role") or "user")
            lines.append(content.strip() if role == "system" else "%s: %s" % (role.upper(), content.strip()))
        prompt = ("\n\n".join(lines) + "\n\nASSISTANT:").encode("utf-8")
        if len(prompt) > _MAX_TASK_BYTES * 4:
            return {"ok": False, "error_code": "invalid_invocation"}
        executable = self._executable("local-cli:" + assistant)
        if not executable:
            return {"ok": False, "error_code": "provider_unavailable"}
        # A session stand-in (ArchHub Switch) works in the session's own folder with its effort and access.
        workdir = None
        try:
            if session is not None:
                if not session.get("cwd") or not Path(str(session["cwd"])).is_dir():
                    return {"ok": False, "error_code": "invalid_invocation"}
                workdir = _check_session_directory(assistant, str(session["cwd"]))
                command = local_cli_session_command(assistant, executable, model,
                                                    str(session.get("effort") or "medium"), str(session.get("access") or "read"), str(workdir))
            else:
                command = local_cli_chat_command(assistant, executable, model)
        except ValueError:
            return {"ok": False, "error_code": "provider_binding_denied"}
        timeout = self._timeout_seconds if timeout_seconds is None else min(
            self._timeout_seconds, max(1.0, float(timeout_seconds)))
        if workdir:
            result = self._host.run_process(command, prompt=prompt, cwd=workdir, timeout_seconds=timeout)
        else:
            result = self._run_isolated(command, prompt=prompt, timeout_seconds=timeout)
        raw = result.stdout[:_MAX_OUTPUT_BYTES]
        if not result.ok:
            return {"ok": False, "error_code": result.error_code or "provider_failed"}
        text = _extract_provider_text(_CHAT_EXTRACT[assistant], raw)
        if not text:
            return {"ok": False, "error_code": "invalid_model_output"}
        return {"ok": True, "text": text}

    def local_cli_readiness(self) -> dict[str, dict[str, object]]:
        """Discover installed clients without credentials, HTTP, or process launch."""
        readiness: dict[str, dict[str, object]] = {}
        for provider, location in (
            ("codex", "local-cli:codex"),
            ("copilot", "local-cli:copilot"),
            ("claude", "local-cli:claude"),
            ("gemini", "local-cli:gemini"),
            ("opencode", "local-cli:opencode"),
        ):
            executable = self._executable(location)
            readiness[provider] = {
                "location": location,
                "state": "executable-discovered" if executable else "provider-unavailable",
                "evidence": "local executable discovery only",
                "execution_authority": "requires graph request, approval, and one-use grant",
            }
        return readiness

    def model_provider_readiness(self) -> dict[str, dict[str, object]]:
        """Return transient host readiness without invoking a model or persisting state."""
        readiness = self.local_cli_readiness()
        readiness["gpt"] = readiness.pop("codex")

        readiness["openrouter"] = {
            "location": "network:openrouter",
            "state": (
                "credential-configured"
                if self._credential_resolver.openrouter_api_key()
                else "provider-unavailable"
            ),
            "evidence": "credential presence only; no credential material or network request exposed",
            "execution_authority": "requires graph request, approval, and one-use grant",
        }

        local = self._host.get_json(
            "http://127.0.0.1:11434/api/tags",
            timeout_seconds=min(self._timeout_seconds, 3.0),
        )
        local_entry: dict[str, object] = {
            "location": "local-http:ollama",
            "state": "provider-unavailable",
            "evidence": "local model endpoint did not return a bounded catalog",
            "execution_authority": "requires graph request, approval, and one-use grant",
        }
        if local.ok:
            try:
                payload = json.loads(local.stdout.decode("utf-8"))
                models = payload.get("models") if isinstance(payload, Mapping) else None
                names = [
                    item["name"].strip()
                    for item in models if isinstance(item, Mapping)
                    and type(item.get("name")) is str and item["name"].strip()
                ] if isinstance(models, list) else []
            except (UnicodeDecodeError, json.JSONDecodeError):
                names = []
            if len(names) <= _MAX_READY_MODELS:
                local_entry.update({
                    "state": "endpoint-available",
                    "evidence": "bounded local Ollama model catalog",
                    "models": names,
                })
        readiness["local"] = local_entry
        return readiness

    def execute(
        self,
        *,
        provider: str,
        location: str,
        model: str,
        data_class: str,
        task: str,
        free_only: bool = False,
        reasoning_effort: str | None = None,
        max_output_tokens: int | None = None,
    ) -> ModelExecutionResult:
        """Run one graph-authorized provider attempt without storing its output."""
        if type(free_only) is not bool:
            return _failed(b"", "invalid_invocation")
        if max_output_tokens is not None and (type(max_output_tokens) is not int or not 1 <= max_output_tokens <= 4096):
            return _failed(b"", "invalid_invocation")
        try:
            provider = _bounded_text(provider, "provider", 80)
            location = _bounded_text(location, "provider location", 160)
            model = _bounded_text(model, "model", _MAX_MODEL_BYTES)
            task = _bounded_text(task, "model task", _MAX_TASK_BYTES)
        except ValueError:
            return _failed(b"", "invalid_invocation")
        if not data_class_allows(data_class, location):
            return _failed(b"", "data_class_denied")
        if reasoning_effort is not None and (provider, location) != ("openrouter", "network:openrouter"):
            return _failed(b"", "provider_binding_denied")
        if free_only and (provider, location) not in {
            ("openrouter", "network:openrouter"),
            ("opencode", "local-cli:opencode"),
        }:
            return _failed(b"", "provider_binding_denied")
        from .agent_work import redact
        from .model_router import redaction_level
        prompt = (
            # The review prompt goes to a CLI or Ollama without route_chat, so it is masked here at the router level.
            redact(task, redaction_level())
            + '\n\nReturn ONLY one JSON object with exactly these fields: '
            '"summary": a nonempty string of at most 1200 UTF-8 bytes; '
            '"next_actions": an array of 1 to 8 nonempty strings, each at most 280 UTF-8 bytes; '
            '"risks": an array of 0 to 4 nonempty strings, each at most 280 UTF-8 bytes '
            '(use [] when there are no risks); '
            '"uncertainty": a finite JSON number between 0 and 1. '
            'No Markdown fences, other fields, or text outside the JSON object.'
        ).encode("utf-8")
        result: HostProcessResult
        decoded_text = None
        if location == "local-cli:codex" and provider == "gpt":
            executable = self._executable(location)
            if not executable:
                return _failed(b"", "provider_unavailable")
            result = self._run_isolated(
                (
                    executable, "exec", "--ephemeral", "--ignore-user-config",
                    "--skip-git-repo-check", "--disable", "hooks",
                    "--sandbox", "read-only", "--color", "never", "-m", model, "-",
                ),
                prompt=prompt,
                timeout_seconds=self._timeout_seconds,
            )
        elif location == "local-cli:claude" and provider == "claude":
            executable = self._executable(location)
            if not executable:
                return _failed(b"", "provider_unavailable")
            result = self._run_isolated(
                (
                    executable, "--bare", "-p", "--output-format", "json",
                    "--permission-mode", "plan", "--allowed-tools", "Read,Grep,Glob",
                    "--no-session-persistence", "--model", model,
                ),
                prompt=prompt,
                timeout_seconds=self._timeout_seconds,
            )
        elif location == "local-cli:gemini" and provider == "gemini":
            executable = self._executable(location)
            if not executable:
                return _failed(b"", "provider_unavailable")
            result = self._run_isolated(
                (
                    executable, "--prompt", "", "--output-format", "json",
                    "--approval-mode", "plan", "--model", model,
                ),
                prompt=prompt,
                timeout_seconds=self._timeout_seconds,
            )
        elif location == "local-cli:opencode" and provider == "opencode":
            executable = self._executable(location)
            if not executable:
                return _failed(b"", "provider_unavailable")
            try:
                cli_model = opencode_free_cli_model(model)
            except ValueError:
                return _failed(b"", "provider_binding_denied")
            result = self._run_isolated(
                local_cli_chat_command("opencode", executable, cli_model),
                prompt=prompt,
                timeout_seconds=self._timeout_seconds,
            )
        elif location == "network:openrouter" and provider == "openrouter":
            from .model_router import OPENROUTER_CHAT, ModelRouteRefused, resolve_model_route, route_chat

            try:
                destination = resolve_model_route(model)
            except ModelRouteRefused:
                return _failed(b"", "provider_binding_denied")
            if destination.family != "openrouter" or destination.url != OPENROUTER_CHAT:
                return _failed(b"", "provider_binding_denied")
            captured: list[HostProcessResult] = []
            credential_requested = False

            def credential(_name):
                nonlocal credential_requested
                credential_requested = True
                return self._credential_resolver.openrouter_api_key() or ""

            def send(request, timeout):
                if request.full_url != OPENROUTER_CHAT:
                    raise ModelRouteRefused("Provider binding changed.")
                payload = json.loads(request.data)
                payload["response_format"] = {"type":"json_schema", "json_schema":{
                    "name":"workshop_review", "strict":True, "schema":{
                        "type":"object", "additionalProperties":False,
                        "required":sorted(_REVIEW_FIELDS), "properties":{
                            "summary":{"type":"string", "minLength":1, "maxLength":1200},
                            "next_actions":{"type":"array", "minItems":1, "maxItems":8,
                                "items":{"type":"string", "minLength":1, "maxLength":280}},
                            "risks":{"type":"array", "maxItems":4,
                                "items":{"type":"string", "minLength":1, "maxLength":280}},
                            "uncertainty":{"type":"number", "minimum":0, "maximum":1},
                        }}}}
                payload.setdefault("provider", {})["require_parameters"] = True
                answer = self._host.post_json(
                    request.full_url, headers=dict(request.header_items()),
                    payload=payload, timeout_seconds=timeout,
                )
                if len(answer.stdout) > _MAX_OUTPUT_BYTES:
                    answer = HostProcessResult(False, answer.stdout[:_MAX_OUTPUT_BYTES],
                                               answer.error_code or "output_too_large")
                captured.append(answer)
                if not answer.ok:
                    raise urllib.error.URLError("Provider request failed.")
                return io.BytesIO(answer.stdout)

            try:
                routed = route_chat(
                    model, [{"role": "user", "content": prompt.decode("utf-8")}],
                    free_only=free_only or destination.model == "openrouter/free"
                    or destination.model.endswith(":free"),
                    max_tokens=self._max_output_tokens if max_output_tokens is None else max_output_tokens,
                    temperature=0.0, timeout=self._timeout_seconds,
                    reasoning_effort=reasoning_effort,
                    opener=send, environ={}, secrets_loader=credential, cloud_session=None,
                )
            except ModelRouteRefused:
                if captured:
                    failed = captured[-1]
                    return _failed(failed.stdout, failed.error_code or "invalid_model_output")
                return _failed(b"", "provider_unavailable" if credential_requested else "provider_binding_denied")
            result = captured[-1]
            if routed.get("finish_reason") == "length":
                return _failed(result.stdout, "incomplete_model_output")
            decoded_text = routed["text"]
        elif location == "local-http:ollama" and provider == "local":
            result = self._host.post_json(
                "http://127.0.0.1:11434/api/generate",
                headers={"Content-Type": "application/json"},
                payload={
                    "model": model,
                    "prompt": prompt.decode("utf-8"),
                    "stream": False,
                    "options": {"temperature": 0.0, "num_predict": 1200},
                },
                timeout_seconds=self._timeout_seconds,
            )
        else:
            return _failed(b"", "provider_binding_denied")
        raw = result.stdout[:_MAX_OUTPUT_BYTES]
        if not result.ok:
            return _failed(raw, result.error_code or "provider_failed")
        proposal = _parse_review_payload(provider, raw, decoded_text=decoded_text)
        if proposal is None:
            return _failed(raw, "invalid_model_output")
        return ModelExecutionResult(
            "succeeded",
            hashlib.sha256(raw).hexdigest(),
            len(raw),
            "",
            proposal,
        )


__all__ = [
    "ApplicationOpenRouterCredentialResolver",
    "EnvironmentOpenRouterCredentialResolver",
    "HostProcessResult",
    "LocalModelExecutionHost",
    "ModelExecutionBroker",
    "ModelExecutionHost",
    "ModelExecutionResult",
    "OpenRouterCredentialResolver",
]
