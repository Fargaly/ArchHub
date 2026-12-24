"""Where the model the founder picked actually goes.

The picker offered four families -- the founder's ArchHub cloud, OpenRouter,
LM Studio and Ollama on this machine -- and every one of them posted to the
one hardcoded OpenRouter URL and came back answering as gpt-4o. Picking a
local model still spent OpenRouter credit; picking a cloud model never
reached the cloud. Nothing on screen said so.

This module is the router that was missing. One function takes the route
string the picker holds and the messages, and sends them to the endpoint that
route names, in that provider's payload shape, with that provider's key. A
provider that is not running, and a key that is nowhere on this machine, come
back as one short sentence the composer can show. Never a substitution.

The wire shape is the ordinary OpenAI chat-completions one for the cloud,
OpenRouter and LM Studio (LM Studio serves it verbatim); Ollama has its own
/api/chat body and answer field, so it gets its own reader.
"""
from __future__ import annotations

from .user_paths import state_directory

import json
import importlib.util
import base64
import hmac
import http.client
import logging
import os
import re
import stat
import subprocess
import sys
import tempfile
import threading
import sqlite3
import time
import urllib.error
import urllib.request
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Mapping, Optional, Sequence
from uuid import uuid4

from .model_execution_broker import (
    OPENCODE_DEFAULT_CLI_MODEL,
    opencode_free_cli_model,
    opencode_session_model,
)

_LOG = logging.getLogger(__name__)

OPENROUTER_CHAT = "https://openrouter.ai/api/v1/chat/completions"
# The local OpenAI-compatible route (lmstudio/): router.json local_base_url, LM Studio by default.
LM_STUDIO_BASE = "http://127.0.0.1:1234"
LM_STUDIO_CHAT = LM_STUDIO_BASE + "/v1/chat/completions"
LM_STUDIO_V0_MODELS = "http://127.0.0.1:1234/api/v0/models"
OLLAMA_CHAT = "http://127.0.0.1:11434/api/chat"
OLLAMA_PS = "http://127.0.0.1:11434/api/ps"
CLOUD_CHAT_PATH = "/v1/chat/completions"
# The vendors' own chat endpoints, in the same chat-completions shape.
OPENAI_CHAT = "https://api.openai.com/v1/chat/completions"
GOOGLE_CHAT = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
NVIDIA_CHAT = "https://integrate.api.nvidia.com/v1/chat/completions"
ANTHROPIC_MESSAGES = "https://api.anthropic.com/v1/messages"
from .openrouter_defaults import FREE_MODELS as _OPENROUTER_FREE_MODELS_DEFAULT

_OPENROUTER_FREE_TOOL_MODELS_DEFAULT = _OPENROUTER_FREE_MODELS_DEFAULT
_OPENROUTER_FREE_TOOL_CATALOGUE_CACHE_SECONDS = 300.0
_OPENROUTER_FREE_TOOL_CATALOGUE_LOCK = threading.Lock()
_OPENROUTER_FREE_TOOL_CATALOGUE_FETCHED = False
_OPENROUTER_FREE_TOOL_CATALOGUE_CACHE_AT = 0.0
_OPENROUTER_FREE_TOOL_CATALOGUE_CACHE_MODELS: tuple[str, ...] = ()
_USER_VISIBLE_SECRET_PATTERNS = (
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{16,}"), False),
    (re.compile(
        r"\b(?:sk-[A-Za-z0-9_-]{8,}|sk_live_[A-Za-z0-9_-]{8,}|rk-[A-Za-z0-9_-]{8,})"
    ), False),
    (re.compile(
        r"(?i)\b((?:api[_-]?key|key|token|access[_-]?token|secret|password)\s*[:=]\s*)"
        r"[^\s&'\";,)]{8,}"
    ), True),
    (re.compile(r"\bAIza[A-Za-z0-9_-]{16,}\b"), False),
    (re.compile(r"\b(?:ghp|gho)_[A-Za-z0-9_]{16,}\b"), False),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{16,}\b"), False),
    (re.compile(r"\bxox[bpas]-[A-Za-z0-9-]{10,}\b"), False),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"), False),
    (re.compile(
        r"(?<![A-Za-z0-9+/_-])"
        r"(?=[A-Za-z0-9+/_-]{32,}={0,2}(?![A-Za-z0-9+/_-]))"
        r"(?=[A-Za-z0-9+/_-]*[A-Za-z])"
        r"(?=[A-Za-z0-9+/_-]*\d)"
        r"[A-Za-z0-9+/_-]{32,}={0,2}(?![A-Za-z0-9+/_-])"
    ), False),
)
_OPENROUTER_FREE_UNAVAILABLE_MESSAGE = (
    "This free model is unavailable right now; trying another free model."
)
_OPENROUTER_FREE_EXHAUSTED_MESSAGE = (
    "No free model answered right now. Try again shortly."
)
_OPENROUTER_FREE_UNAVAILABLE_MARKERS = (
    "unavailable for free",
    "not free",
    "no endpoints found",
)
_OPENROUTER_PROVIDER_ERROR_MARKERS = (
    "provider returned error",
)
_ROTATION_BLOCKED_MODEL_MARKERS = (
    "safety",
    "guard",
    "moderation",
    "embed",
    "rerank",
    "whisper",
    "tts",
    "audio",
)
_OPENROUTER_NON_CHAT_FREE_MESSAGE = (
    "This model is a safety classifier, not a chat model; pick another free model."
)
_OPENROUTER_TOOL_CATALOGUE_MISS_MESSAGE = (
    "OpenRouter did not list this model among its free tool-capable models right now; try again or pick another brain."
)
_LOCAL_NON_CHAT_MODEL_MARKERS = (
    "embed",
    "embedding",
    "rerank",
    "whisper",
    "tts",
    "stt",
    "audio",
)
_LOCAL_CHAT_MODEL_MARKERS = (
    "chat",
    "instruct",
)
_LOCAL_CLI_UNCERTAIN_ERRORS = frozenset({
    "dispatch_timeout",
    "dispatch_transport_uncertain",
    "provider_timeout",
    "output_too_large",
})
_FREE_ROTATION_ATTEMPT_SECONDS = 15.0
_OPENROUTER_FREE_TOOL_ATTEMPT_LIMIT = 3
_LOCAL_FREE_FALLBACK_SECONDS = 30.0
_OPENCODE_FREE_FALLBACK_SECONDS = 15.0
_OPENROUTER_FREE_TOTAL_SECONDS = 20.0
_FREE_CHAT_TRACE_BYTES = 1024 * 1024
_TEMPORARY_UNAVAILABLE_SECONDS = 600.0
_PAID_UPGRADE_ADVICE_MARKERS = (
    "paid version",
    "use this slug",
    "use this slug instead",
)
_MODEL_SLUG_PATTERN = re.compile(
    r"(?<![A-Za-z0-9._:/-])"
    r"[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*(?::[A-Za-z0-9._-]+)?"
    r"(?![A-Za-z0-9._:/-])"
)
_UNAVAILABLE_UNTIL: dict[tuple[str, str], float] = {}
_OPENROUTER_FREE_ANSWERED_AT: dict[str, float] = {}
_SESSION_MODEL_LOCK = threading.Lock()
_PROFILE_LOCK = threading.Lock()


def request_profiles(record=None):
    """Metadata only; no prompt, reply, credential or provider error body."""
    from contextlib import closing
    from .agent_budget import connect
    with _PROFILE_LOCK, closing(connect()) as db, db:
        db.execute('DELETE FROM requests WHERE ts < ?', (time.time() - 20 * 86400,))
        if record is not None:
            db.execute('INSERT INTO requests VALUES (:id,:ts,:agent,:model,:provider,:tokens,:ms,:outcome)', record)
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute('SELECT * FROM requests ORDER BY ts DESC LIMIT 100')]


def resolve(agent, task_type=None, budget=None, *, model=None, settings=None):
    """The one answer to "which model does this agent use": an ordered route list, best first (D-093).
    Callers send list[0] with fallback_routes=list[1:], so an empty answer or an expired sign-in falls through in
    route_chat. model is an explicit choice for this one call. task_type and budget are accepted for the per-task
    ratings (Codeforces lane, 2026-12-21) and ignored until those land."""
    if settings is None:
        from .settings_owner import read_router_settings
        settings = read_router_settings()
    route = model or settings['agents'].get(agent, {}).get('model')
    if not route:
        if agent not in ('BABOOM', resolve_model_route(settings['default_model']).family):
            raise ModelRouteRefused('Choose a model for this agent in Settings before sending.')
        default_dest = resolve_model_route(settings['default_model'])
        route = (DEFAULT_FREE_ROUTE if settings['free_first'] and not _is_openrouter_free_route(default_dest)
                 else settings['default_model'])
    from .settings_owner import agent_setting
    # Settings › Agents: "Switch when a model hits its limit" off keeps the chosen model.
    return [route, *(settings.get('fallback_models') or [] if agent_setting('switchOnLimit') else [])]


def composer_chat(body, *, on_delta=None):
    """The Home/BABOOM text turn reads the one settings file on every send."""
    from .settings_owner import read_router_settings
    if type(body) is not dict or set(body) - {'prompt', 'model', 'agent', 'temperature', 'top_p', 'max_tokens', 'redaction'} or any(
            type(body[k]) not in (int, float) or not 0 <= body[k] <= 1e6 for k in ('temperature', 'top_p', 'max_tokens') if k in body):
        raise ModelRouteRefused('Composer fields are invalid.')
    prompt, agent = body.get('prompt'), body.get('agent', 'BABOOM')
    if type(prompt) is not str or not prompt.strip() or len(prompt.encode('utf-8')) > 32768:
        raise ModelRouteRefused('Write a message of at most 32768 bytes.')
    if type(agent) is not str or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', agent):
        raise ModelRouteRefused('Choose a named agent.')
    settings = read_router_settings()
    prefer_free = settings['free_first']
    profile = settings['agents'].get(agent, {})
    # Settings › Agents › Composer model: the Home composer (no agent named) writes the plan with it.
    route, *fallbacks = resolve(agent, model=body.get('model') or (
        'agent' not in body and settings['agents'].get('Composer', {}).get('model')), settings=settings)
    destination = resolve_model_route(route)
    if destination.family == 'openrouter' and not settings['providers']['openrouter']['enabled']:
        raise ModelRouteRefused('OpenRouter is disabled in Settings.')
    from .agent_budget import paused
    if paused(agent):
        raise ModelRouteRefused('This agent reached its token cap and is paused.', reason_code='agent_paused')
    free = _is_openrouter_free_route(destination)
    from .settings_owner import agent_setting
    # Settings › Agents › Effort goes to OpenRouter.
    effort = agent_setting('effort').lower() if destination.family == 'openrouter' else None
    free_only = prefer_free and free and all(_is_openrouter_free_route(resolve_model_route(item)) for item in fallbacks)
    started = time.monotonic()
    record = dict(id=str(uuid4()), ts=time.time(), agent=agent, model=destination.model,
                  provider=destination.provider, tokens=None, ms=0, outcome='refused')
    def credential(name):
        import keyring
        return keyring.get_password('ArchHub', name) or ''
    models = [resolve_model_route(item).model for item in fallbacks]
    env = {'OPENROUTER_FREE_MODELS': ','.join(models)}
    try:
        result = route_chat(route, [{'role': 'system', 'content': profile.get('prompt') or profile.get('purpose') or
            'You are BABOOM, the ArchHub assistant. Answer the message. Do not claim tools or changes ran.'},
            {'role': 'user', 'content': prompt.strip()}],
            free_only=free_only, environ=env, secrets_loader=credential,
            fallback_routes=fallbacks, reasoning_effort=effort,
            on_delta=on_delta if free else None, redaction=body.get('redaction'),
            # A canvas Model node may wire a typed generation value for this one call; router.json stays the default.
            response_byte_limit=_FREE_CHAT_TRACE_BYTES, **{**settings['generation'],
                                                           **{k: body[k] for k in ('temperature', 'top_p', 'max_tokens') if k in body}})
        record.update(model=result.get('actual_model') or result['model'],
                      provider=result['provider'], outcome='answered')
        tokens = (result.get('usage') or {}).get('total_tokens')
        record['tokens'] = tokens if type(tokens) is int and tokens >= 0 else None
        return {'ok': True, 'answer': result['text'], 'model': record['model'],
                'provider': record['provider'], 'request_id': record['id'], 'applied': []}
    except ModelRouteRefused as exc:
        record['outcome'] = exc.reason_code if exc.reason_code in {
            'provider_rate_limited', 'free_model_exhausted', 'provider_timeout', 'invalid_cost',
            'empty_answer', 'free_model_unavailable', 'provider_error'} else 'refused'
        raise
    finally:
        record['ms'] = int((time.monotonic() - started) * 1000)
        request_profiles(record)
        _LOG.info('router_request %s', json.dumps(record, separators=(',', ':')))

_FAMILY_PREFIXES = {
    "lmstudio/": "lmstudio",
    "ollama/": "ollama",
    "cloud/": "cloud",
    "openrouter/": "openrouter",
    # Direct vendor routes. Not "openai/": that spelling is an OpenRouter id.
    "openai-api/": "openai",
    "google-api/": "google",
    "nvidia-api/": "nvidia",
    "anthropic-api/": "anthropic",
    # A signed-in assistant on this machine answers one chat turn through the
    # model broker's host process: local-cli/<assistant>[/<model>].
    "local-cli/": "local-cli",
}
_PROVIDER_NAMES = {
    "lmstudio": "LM Studio",
    "ollama": "Ollama",
    "cloud": "the ArchHub cloud",
    "openrouter": "OpenRouter",
    "openai": "OpenAI",
    "google": "Google",
    "nvidia": "NVIDIA NIM",
    "anthropic": "Anthropic",
    "local-cli": "a local assistant",
}
LOCAL_CLI_ASSISTANTS = {
    "claude": "Claude Code",
    "codex": "Codex",
    "copilot": "GitHub Copilot",
    "gemini": "Gemini CLI",
    "opencode": "OpenCode (local)",
    "antigravity": "Antigravity",
    "cursor": "Cursor",
}
# Settings rows (SUBSCRIPTION_CLIS) by the local-cli/ name they route through.
_CLI_ROUTE_NAME = {"claude-code": "claude", "codex": "codex", "copilot": "copilot", "gemini-cli": "gemini",
                   "opencode": "opencode", "antigravity": "antigravity", "cursor": "cursor"}
# Where a chat through each assistant is sent: the picker says so.
_CLI_VENDOR = {"claude": "Anthropic", "codex": "OpenAI", "copilot": "GitHub", "gemini": "Google",
               "opencode": "OpenRouter", "antigravity": "Google", "cursor": "Cursor"}
# What the picker must say besides where the chat goes: only Claude Code can run
# with every tool off; the others, read-only, can still read files on this computer.
_CLI_CAUTION = {"claude": "", "codex": "", "copilot": "; chat only, tools disabled",
                "gemini": "; it can read files on this computer",
                "opencode": "; approved free OpenRouter model only",
                "antigravity": "; it can read files on this computer",
                "cursor": "; it can read files on this computer"}
# The assistant versions whose chat turn was proven live (no MCP server, no
# graph write, no command, no file read or write; 2026-09-29). A new version can
# turn on a tool feature the chat argv does not switch off, so any other
# installed version is "not verified" until the real courts pass on it. Gemini
# is refused by Google on the machine it was built on: unproven.
_CLI_VERIFIED_VERSIONS = {"claude": "2.1.169", "codex": "0.144.5", "opencode": "1.18.34"}
# Unverified local CLI versions are disclosed equally for every assistant. They
# do not become a per-agent refusal; hard refusal remains for real harm only.
_CLI_FAIL_CLOSED = frozenset()
_REVERIFY = "re-verify it with the local-cli real courts, then record the version"
_VERSION_CACHE: dict = {}
_VERSION_PENDING: set = set()
_VERSION_LOCK = threading.Lock()
# Returned while a version is still being read in the background.
CHECKING = "checking"


def _read_version(executable):
    import re
    import subprocess
    try:
        said = subprocess.run((str(executable), "--version"), capture_output=True, timeout=5,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        found = re.search(rb"\d+\.\d+\.\d+", said.stdout or b"")
        return found.group(0).decode("ascii") if found else None
    except (OSError, subprocess.SubprocessError):
        return None


def installed_cli_version(executable, *, wait=True):
    """The x.y.z an assistant reports, read once per (path, modified time).

    wait=False never blocks (the Settings rows read this): a version not yet
    read starts ONE background read and answers CHECKING until it lands."""
    try:
        key = (str(executable), Path(executable).stat().st_mtime)
    except (OSError, TypeError):
        return None
    if key in _VERSION_CACHE:
        return _VERSION_CACHE[key]
    if wait:
        _VERSION_CACHE[key] = _read_version(executable)
        return _VERSION_CACHE[key]
    with _VERSION_LOCK:  # check and claim as one step: exactly one read per key
        starting = key not in _VERSION_PENDING and key not in _VERSION_CACHE
        if starting:
            _VERSION_PENDING.add(key)
    if starting:

        def read():
            try:
                _VERSION_CACHE[key] = _read_version(executable)
            finally:
                _VERSION_PENDING.discard(key)
        threading.Thread(target=read, name="archhub-cli-version", daemon=True).start()
    return CHECKING


def _unverified_reason(route, version_probe):
    """'' when this machine's assistant is the version the courts passed on."""
    tested = _CLI_VERIFIED_VERSIONS.get(route)
    if tested is None:
        return "not verified on this machine"
    installed = version_probe(route)
    if installed == CHECKING:
        return "checking its version"
    if installed != tested:
        if route in _CLI_FAIL_CLOSED:
            return ("updated; ArchHub has not verified this version yet, so chat through it is "
                    "refused (tested on %s, installed %s; %s)" % (tested, installed or "unknown", _REVERIFY))
        return "not verified on this machine (tested on %s, installed %s)" % (tested, installed or "unknown")
    return ""


def _broker_version(route):
    broker = _LOCAL_CLI["broker"]
    executable = broker.local_cli_executable(route) if broker is not None else None
    return installed_cli_version(executable, wait=False) if executable else None
# Ordered key discovery, written out per family so the refusal can name the
# exact thing a person has to set. A colleague on a fresh install had none of
# these and the composer failed with nothing on screen at all.
_KEY_PLAN = {
    "openrouter": {
        "variable": "OPENROUTER_API_KEY",
        "secret": "openrouter",
        "from_cloud_session": False,
        "missing": (
            "No OpenRouter key on this machine: set OPENROUTER_API_KEY, or "
            "save an openrouter key in the ArchHub secrets store, then ask "
            "again."
        ),
    },
    "cloud": {
        "variable": "ARCHHUB_CLOUD_TOKEN",
        "secret": "archhub-cloud",
        "from_cloud_session": True,
        "missing": (
            "No ArchHub cloud session on this machine: sign in to the ArchHub "
            "cloud, or set ARCHHUB_CLOUD_TOKEN, then ask again."
        ),
    },
    "openai": {
        "variable": "OPENAI_API_KEY",
        "secret": "openai",
        "from_cloud_session": False,
        "missing": (
            "No OpenAI key on this machine: set OPENAI_API_KEY, or paste an "
            "OpenAI key in Settings, then ask again."
        ),
    },
    "google": {
        "variable": "GOOGLE_API_KEY",
        "secret": "google",
        "from_cloud_session": False,
        "missing": (
            "No Google key on this machine: set GOOGLE_API_KEY, or paste a "
            "Google key in Settings, then ask again."
        ),
    },
    "nvidia": {
        "variable": "NVIDIA_API_KEY",
        "secret": "nvidia",
        "from_cloud_session": False,
        "missing": (
            "No NVIDIA key on this machine: set NVIDIA_API_KEY, or paste a "
            "NVIDIA key in Settings, then ask again."
        ),
    },
    "anthropic": {
        "variable": "ANTHROPIC_API_KEY",
        "secret": "anthropic",
        "from_cloud_session": False,
        "missing": (
            "No Anthropic key on this machine: set ANTHROPIC_API_KEY, or paste "
            "an Anthropic key in Settings, then ask again."
        ),
    },
}
# Providers whose key can be pasted in Settings > Providers.
KEYED_IN_SETTINGS = ("openrouter", "openai", "google", "nvidia", "anthropic")
# A stored value shorter than this is a placeholder, not a provider key.
_PLAUSIBLE_KEY_LENGTH = 20
KEY_INVALID = "key invalid, paste a real key in Settings"
# Signed-in subscription CLIs: (row id, name, executable). Not routed here.
SUBSCRIPTION_CLIS = (
    ("claude-code", "Claude Code", "claude"),
    ("codex", "Codex", "codex"),
    ("copilot", "GitHub Copilot", "copilot"),
    ("gemini-cli", "Gemini CLI", "gemini"),
    ("opencode", "OpenCode", "opencode"),
    ("antigravity", "Antigravity", "antigravity"),
    ("cursor", "Cursor", "cursor"),
)
# Where an assistant installs outside PATH, relative to (environment variable, ...).
# The OpenCode desktop app runs its own server and puts no CLI on PATH; the
# OpenCode install script puts its CLI in %USERPROFILE%\.opencode\bin.
ASSISTANT_INSTALL_PATHS = {
    "antigravity": (("LOCALAPPDATA", "Programs", "Antigravity", "Antigravity.exe"),),
    "opencode": (("LOCALAPPDATA", "Programs", "@opencode-aidesktop", "OpenCode.exe"),
                 ("USERPROFILE", ".opencode", "bin", "opencode.exe")),
}
_DISCOVER = object()


_WHICH = {}  # (program, PATH) -> (monotonic time, which() answer)


def find_assistant(executable: str, environ=None) -> Optional[str]:
    """The assistant's program on PATH, else at its known install place; None when absent."""
    import shutil
    env = os.environ if environ is None else environ
    # shortcut: a PATH search per provider row per read; a found program is cached per (program, PATH) for 60 s,
    # so one removed under an unchanged PATH is noticed within a minute.
    key, now = (executable, env.get("PATH")), time.monotonic()
    held = _WHICH.get(key)
    if held and now - held[0] < 60:
        found = held[1]
    else:
        found = shutil.which(executable, path=env.get("PATH")) if "PATH" in env else shutil.which(executable)
        if found:  # an absent program is looked up again next time, so a fresh install shows at once
            _WHICH[key] = (now, found)
    if found:
        return found
    for variable, *parts in ASSISTANT_INSTALL_PATHS.get(executable, ()):
        base = env.get(variable)
        if base and Path(base, *parts).is_file():
            return str(Path(base, *parts))
    return None


class ModelRouteRefused(ValueError):
    """One short sentence about why no answer came, fit to show a person."""

    def __init__(self, message, *, reason_code="response_refused"):
        super().__init__(message)
        self.reason_code = reason_code


@dataclass(frozen=True)
class ModelRoute:
    """One resolved destination: which family, which endpoint, which model."""

    family: str
    model: str
    url: str
    provider: str
    needs_key: bool


def _redact_user_visible(text: object) -> str:
    """Provider text can be shown only after obvious credential shapes are gone."""
    value = str(text or "")
    for pattern, keep_prefix in _USER_VISIBLE_SECRET_PATTERNS:
        if keep_prefix:
            value = pattern.sub(lambda match: match.group(1) + "[redacted]", value)
        else:
            value = pattern.sub("[redacted]", value)
    lowered = value.casefold()
    if any(marker in lowered for marker in _PAID_UPGRADE_ADVICE_MARKERS):
        value = re.sub(r"(?i)\bthe\s+paid\s+version\b[^.]*\.?", "", value)
        value = re.sub(r"(?i)\bpaid\s+version\b[^.]*\.?", "", value)
        value = re.sub(r"(?i)\buse\s+this\s+slug(?:\s+instead)?\b[^.]*\.?", "", value)
        value = _MODEL_SLUG_PATTERN.sub(
            lambda match: match.group(0) if match.group(0).endswith(":free") else "[free model]",
            value,
        )
        value = " ".join(value.split()).strip(" :-")
    return value


def redact_user_visible(text: object) -> str:
    return _redact_user_visible(text)


def _bare_openrouter_route(route: object) -> bool:
    text = str(route or "").strip()
    parts = text.split("/")
    return (len(parts) == 2 and all(parts)
            and not any(char.isspace() for char in text)
            and not any(text.startswith(prefix) for prefix in _FAMILY_PREFIXES))


def _legacy_free_route(route: object) -> bool:
    return _bare_openrouter_route(route) and str(route or "").strip().endswith(":free")


def resolve_model_route(
    route: object, *, cloud_base_url: Optional[str] = None
) -> ModelRoute:
    """The chosen route as a destination, or a refusal naming what was wrong."""
    text = str(route or "").strip()
    if not text:
        raise ModelRouteRefused(
            "No model was chosen: pick one in the model picker, then ask again."
        )
    if text == "openrouter/free":
        return _destination("openrouter", text, cloud_base_url)
    for prefix, family in _FAMILY_PREFIXES.items():
        if text.startswith(prefix):
            model = text[len(prefix):].strip("/").strip()
            if not model:
                raise ModelRouteRefused(
                    "The route %r names %s but no model."
                    % (text, _PROVIDER_NAMES[family])
                )
            return _destination(family, model, cloud_base_url)
    # Existing BYO and sealed Workshop requests use vendor/model OpenRouter
    # spelling. Preserve their identity; route_chat enforces zero price in free mode.
    if _bare_openrouter_route(text):
        return _destination("openrouter", text, cloud_base_url)
    raise ModelRouteRefused(
        "The model route %r names no provider this app can reach: use "
        "cloud/, openrouter/, openai-api/, google-api/, nvidia-api/, lmstudio/, ollama/ "
        "or local-cli/." % text
    )


def _destination(
    family: str, model: str, cloud_base_url: Optional[str]
) -> ModelRoute:
    if family == "lmstudio":
        return ModelRoute(family, model, _local_openai_chat(), "LM Studio", False)
    if family == "ollama":
        return ModelRoute(family, model, OLLAMA_CHAT, "Ollama", False)
    if family == "openrouter":
        return ModelRoute(family, model, OPENROUTER_CHAT, "OpenRouter", True)
    if family == "openai":
        return ModelRoute(family, model, OPENAI_CHAT, "OpenAI", True)
    if family == "google":
        return ModelRoute(family, model, GOOGLE_CHAT, "Google", True)
    if family == "nvidia":
        return ModelRoute(family, model, NVIDIA_CHAT, "NVIDIA NIM", True)
    if family == "anthropic":
        return ModelRoute(family, model, ANTHROPIC_MESSAGES, "Anthropic", True)
    if family == "local-cli":
        assistant = model.split("/", 1)[0].strip()
        if assistant not in LOCAL_CLI_ASSISTANTS:
            raise ModelRouteRefused(
                "local-cli/ chats through claude, codex, gemini, opencode, antigravity or cursor, not %r." % assistant)
        if assistant == "opencode":
            try:
                # free or subscription only: OpenCode's free models, approved free OpenRouter ids, GitHub Copilot
                cli_model = opencode_session_model(model.split("/", 1)[1] if "/" in model else "")
            except ValueError as exc:
                raise ModelRouteRefused(
                    "OpenCode chat requires one of its free models, an approved free OpenRouter model or GitHub Copilot."
                ) from exc
            model = "opencode/" + cli_model
        return ModelRoute(family, model, "local-cli:" + assistant,
                          LOCAL_CLI_ASSISTANTS[assistant], False)
    from .cloud_relay import pinned_cloud_base  # noqa: PLC0415

    base = pinned_cloud_base(cloud_base_url or _default_cloud_base())
    return ModelRoute(
        family, model, base + CLOUD_CHAT_PATH, "the ArchHub cloud", True
    )


_LAN_NETWORKS = tuple(__import__("ipaddress").ip_network(n) for n in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"))


def checked_local_base_url(value: object) -> str:
    """The local route's base URL, only on this machine or the LAN: never an internet host.

    shortcut: hostnames other than localhost are refused (no DNS, so no rebinding);
    a LAN box is named by its IP. Upgrade to resolve-and-pin if .local names are asked for.
    """
    import ipaddress  # noqa: PLC0415
    from urllib.parse import urlsplit  # noqa: PLC0415
    text = value.strip().rstrip("/") if type(value) is str else ""
    if any(char in text for char in "?#%\\"):  # empty query/fragment, zone ids, backslashes
        text = ""
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        parts = port = None
    if (len(text) > 200 or parts is None or parts.scheme not in ("http", "https") or not parts.hostname
            or parts.username is not None or parts.path not in ("", "/v1") or parts.query or parts.fragment or port == 0):
        raise ValueError("The local model server must be an http address with no path but /v1, e.g. http://127.0.0.1:1234.")
    host = parts.hostname
    if host != "localhost":
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            ip = None
        if ip is None or not (ip.is_loopback or any(ip in net for net in _LAN_NETWORKS)):
            raise ValueError("The local model server must be on this machine or the local network (127.x, 10.x, 172.16-31.x, 192.168.x).")
    return text


# Set while router.json itself is being checked, so its routes resolve against the value being saved.
LOCAL_BASE_BEING_SAVED: ContextVar[Optional[str]] = ContextVar("LOCAL_BASE_BEING_SAVED", default=None)


def local_openai_base() -> str:
    """router.json's local_base_url, checked; read raw so validating router.json never recurses.

    Local servers print their address with /v1. It is kept as he wrote it; every caller here adds /v1 itself."""
    base = LOCAL_BASE_BEING_SAVED.get()
    if base is None:
        from .settings_owner import router_settings_path  # noqa: PLC0415
        try:
            held = json.loads(router_settings_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            held = {}  # no or unreadable router.json: the LM Studio default, as before
        base = held.get("local_base_url", LM_STUDIO_BASE) if type(held) is dict else LM_STUDIO_BASE
    try:
        return checked_local_base_url(base).removesuffix("/v1")
    except ValueError as exc:
        raise ModelRouteRefused(str(exc)) from None


def _local_openai_chat() -> str:
    return local_openai_base() + "/v1/chat/completions"


def _default_cloud_base() -> str:
    from .cloud_relay import DEFAULT_BASE  # noqa: PLC0415

    return DEFAULT_BASE


_CREDENTIAL_LOCK = threading.RLock()
_CREDENTIAL_FILE_LIMIT = 1024 * 1024
_CREDENTIAL_DPAPI_MARK = b"ARCHHUB-DPAPI-1:"
_CREDENTIAL_ERRORS = {
    "invalid_credential": "Enter a raw provider key of 1 to 8192 ASCII characters without whitespace. Credential aliases are not supported here.",
    "secure_store_unavailable": "The Windows-protected credential store is unavailable. No save was confirmed.",
    "secure_store_invalid": "The existing credential store is not readable Windows-protected data. It was not replaced.",
    "secure_store_changed": "The credential store changed during saving. Refresh its status before retrying.",
    "save_not_admitted": "Credential saving is no longer authorized. Sign in again before retrying.",
    "save_unconfirmed": "The credential save could not be confirmed. Check provider status before retrying.",
    "invalid_social_credential": "Enter a social- vault entry name, linkedin or meta, its operator-declared account id and a raw ASCII token. Credential aliases are not supported here.",
    "social_entry_collision": "That vault entry already holds a credential that is not a social account record. It was not replaced.",
    "social_account_changed": "That vault entry is declared for another provider account. Enroll the new account under a new name.",
    "invalid_social_revocation": "Name a social- vault entry, linkedin or meta, and its declared account id to remove it locally.",
    "removal_not_admitted": "Credential removal is no longer authorized. Sign in again before retrying.",
    "removal_unconfirmed": "The credential removal could not be confirmed. Check its status before retrying.",
    "secure_store_busy": "Another ArchHub process is changing the credential store. Nothing was changed; retry shortly.",
    "linkedin_app_missing": "Save the LinkedIn app Client ID and Client Secret before signing in.",
}


class ProviderCredentialError(ValueError):
    """A fixed public error; storage/provider exception text must never escape."""

    def __init__(self, reason_code):
        self.reason_code = reason_code
        super().__init__(_CREDENTIAL_ERRORS[reason_code])


def _application_secrets_store():
    """Load credential code belonging to this application source or installation."""
    module_path = Path(__file__).resolve().parents[1] / "app" / "secrets_store.py"
    if not module_path.is_file():
        raise ProviderCredentialError("secure_store_unavailable")
    # The desktop binds Settings to its graph on this module. Re-executing the
    # file would create an unbound settings reader for the same application.
    store = importlib.import_module("app.secrets_store")
    if Path(store.__file__).resolve() != module_path:
        raise ProviderCredentialError("secure_store_unavailable")
    return store


_CREDENTIAL_LOCK_MODULE = None


def _application_credential_lock():
    """This application's credential_lock.py beside its secrets_store.py, loaded once."""
    global _CREDENTIAL_LOCK_MODULE
    with _CREDENTIAL_LOCK:
        if _CREDENTIAL_LOCK_MODULE is None:
            module_path = Path(__file__).resolve().parents[1] / "app" / "credential_lock.py"
            spec = importlib.util.spec_from_file_location("_archhub_credential_lock", module_path)
            if spec is None or spec.loader is None:
                raise ProviderCredentialError("secure_store_unavailable")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            _CREDENTIAL_LOCK_MODULE = module
        return _CREDENTIAL_LOCK_MODULE


def _credential_file_bytes(path):
    """Bounded physical read; reject redirects before touching credential bytes."""
    for ancestor in (path, *path.parents):
        try:
            info = ancestor.lstat()
        except FileNotFoundError:
            # A fresh profile has no directory yet. Reads remain read-only;
            # still inspect every existing ancestor for redirected custody.
            continue
        if stat.S_ISLNK(info.st_mode) or (
            getattr(info, "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        ):
            raise ProviderCredentialError("secure_store_invalid")
    try:
        with path.open("rb") as stream:
            raw = stream.read(_CREDENTIAL_FILE_LIMIT + 1)
    except FileNotFoundError:
        return None
    if len(raw) > _CREDENTIAL_FILE_LIMIT:
        raise ProviderCredentialError("secure_store_invalid")
    return raw


def _credential_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ProviderCredentialError("secure_store_invalid")
        result[key] = value
    return result


def _protected_credential_entries(store, raw):
    if raw is None:
        return {}
    if not raw.startswith(_CREDENTIAL_DPAPI_MARK):
        raise ProviderCredentialError("secure_store_invalid")
    try:
        encrypted = base64.b64decode(raw[len(_CREDENTIAL_DPAPI_MARK):], validate=True)
        plain = store._dpapi(encrypted, protect=False)
        if len(plain) > _CREDENTIAL_FILE_LIMIT:
            raise ValueError
        entries = json.loads(plain.decode("utf-8"), object_pairs_hook=_credential_pairs)
        if type(entries) is not dict or any(type(key) is not str or type(value) is not str for key, value in entries.items()):
            raise ValueError
        return entries
    except Exception:
        raise ProviderCredentialError("secure_store_invalid") from None


def _mutate_protected_entries(mutate, *, before_replace=None, not_admitted="save_not_admitted",
                              unconfirmed="save_unconfirmed"):
    """The one protected secrets.dat mutation protocol; True when the file was replaced.

    mutate(entries) edits the decrypted entries in place and returns True to
    write them or False to leave the store untouched; it refuses by raising
    ProviderCredentialError. The protocol holds _CREDENTIAL_LOCK and the file's
    cross-process named mutex (app/credential_lock.py), uses this
    application's own secrets.dat and its existing DPAPI primitive, bounds the
    read and the payload to 1 MiB, stages an fsync'd task-owned temporary,
    refuses an observed outside change, runs the trusted owner's callback
    immediately before replacement, and confirms the replaced bytes. A failure
    after replacement began is reported unconfirmed; only the temporary is ever
    removed, never the destination or another writer's file.
    """
    if before_replace is not None and not callable(before_replace):
        raise TypeError("before_replace must be callable")
    if os.name != "nt":
        raise ProviderCredentialError("secure_store_unavailable")
    temporary = None
    replacement_attempted = False
    try:
        with _CREDENTIAL_LOCK, ExitStack() as exclusive:
            store = _application_secrets_store()
            path = Path(store.SECRETS_FILE)
            if not path.is_absolute() or path.name != "secrets.dat" or path.parent != Path(store.APP_DIR):
                raise ProviderCredentialError("secure_store_unavailable")
            exclusive.enter_context(_application_credential_lock().exclusive(
                path, wait_milliseconds=0,
                busy=lambda: ProviderCredentialError("secure_store_busy")))
            original = _credential_file_bytes(path)
            entries = _protected_credential_entries(store, original)
            if not mutate(entries):
                return False
            plain = json.dumps(entries, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
            if len(plain) > _CREDENTIAL_FILE_LIMIT:
                raise ProviderCredentialError("secure_store_invalid")
            encrypted = store._dpapi(plain, protect=True)
            payload = _CREDENTIAL_DPAPI_MARK + base64.b64encode(encrypted)
            if len(payload) > _CREDENTIAL_FILE_LIMIT:
                raise ProviderCredentialError("secure_store_invalid")
            # The app owner lock serializes admitted requests; this lock also
            # serializes direct calls in the process. Refuse observed outside
            # changes rather than overwriting a newer set of credentials.
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent,
                    prefix=".archhub-secrets-", suffix=".tmp", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            if _credential_file_bytes(path) != original:
                raise ProviderCredentialError("secure_store_changed")
            if before_replace is not None:
                try:
                    before_replace()
                except Exception:
                    raise ProviderCredentialError(not_admitted) from None
            replacement_attempted = True
            os.replace(temporary, path)
            temporary = None
            observed = _credential_file_bytes(path)
            if observed is None or not hmac.compare_digest(observed, payload):
                raise ProviderCredentialError(unconfirmed)
        return True
    except ProviderCredentialError:
        if replacement_attempted:
            raise ProviderCredentialError(unconfirmed) from None
        raise
    except Exception:
        raise ProviderCredentialError(
            unconfirmed if replacement_attempted else "secure_store_unavailable"
        ) from None
    finally:
        if temporary is not None:
            try:
                temporary.unlink()
            except OSError:
                # At worst an encrypted, task-owned temporary remains. Never
                # remove the destination or another writer's file on failure.
                pass


def _mutate_credential(name, mutate, *, before_replace=None, not_admitted="save_not_admitted",
                       unconfirmed="save_unconfirmed"):
    from app.secrets_store import os_store_refused
    errors = {} if (not_admitted, unconfirmed) == ("save_not_admitted", "save_unconfirmed") else {
        "not_admitted": not_admitted, "unconfirmed": unconfirmed}
    if os_store_refused():
        return _mutate_protected_entries(mutate, before_replace=before_replace, **errors)
    try:
        store = _application_secrets_store()
        if store.credential_backend() is None:
            return _mutate_protected_entries(mutate, before_replace=before_replace, **errors)
        def guard():
            if before_replace is not None:
                try:
                    before_replace()
                except Exception:
                    raise ProviderCredentialError(not_admitted) from None
        return store.mutate_credential(name, mutate, before_replace=guard, unconfirmed=unconfirmed)
    except ProviderCredentialError:
        raise
    except Exception:
        raise ProviderCredentialError(unconfirmed) from None


def save_provider_key(body, *, before_replace=None):
    """Physical save only; caller holds current browser/owner/policy admission.

    Use the app's Windows Credential Manager backend and names index, or its
    existing DPAPI fallback when that backend is absent. The trusted owner's
    callback rechecks admission immediately before mutation; it never comes
    from the request body. No provider call or worker is created.
    """
    if before_replace is not None and not callable(before_replace):
        raise TypeError("before_replace must be callable")
    if type(body) is not dict or set(body) != {"provider", "key"}:
        raise ProviderCredentialError("invalid_credential")
    key = body["key"]
    if type(body["provider"]) is not str or body["provider"] not in KEYED_IN_SETTINGS or type(key) is not str or not 1 <= len(key) <= 8192 or (
        not key.isascii() or any(not 33 <= ord(char) <= 126 for char in key)
        or "://" in key or key.lower().startswith("inline:")
    ):
        raise ProviderCredentialError("invalid_credential")
    provider = body["provider"]

    def put(entries):
        entries[provider] = key
        return True

    _mutate_credential(provider, put, before_replace=before_replace)
    return {"ok": True, "provider": provider, "state": "keyed", "source": "secrets store"}


def founder_secrets_key(name: str) -> str:
    """Read the selected runtime's protected entry before legacy key discovery."""
    if isinstance(name, str) and name.startswith("social-"):
        return ""
    try:
        with _CREDENTIAL_LOCK:
            store = _application_secrets_store()
            current = store.load_api_key(name)
            if current:
                return str(current)
            raw = _credential_file_bytes(Path(store.SECRETS_FILE))
            if raw is not None and raw.startswith(_CREDENTIAL_DPAPI_MARK):
                protected = _protected_credential_entries(store, raw).get(name)
                if protected:
                    return protected
            return str(store.load_api_key(name) or "")
    except Exception:
        return ""


def _secrets_listing_loader():
    """One read of the secrets store for a whole provider listing.

    A listing loaded the store module and decrypted its protected file once
    for every name it checked (2026-09-17). Here the store is loaded once and
    its protected entries decrypted once, under the credential lock; the
    returned loader answers each name from that read. Values never leave it
    except to the caller that asked for a name.
    """
    with _CREDENTIAL_LOCK:
        try:
            store = _application_secrets_store()
            raw = _credential_file_bytes(Path(store.SECRETS_FILE))
            protected = (
                _protected_credential_entries(store, raw)
                if raw is not None and raw.startswith(_CREDENTIAL_DPAPI_MARK)
                else {})
        except Exception:
            return lambda name: ""

    def load(name):
        if not isinstance(name, str) or name.startswith("social-"):
            return ""
        try:
            with _CREDENTIAL_LOCK:
                return str(store.load_api_key(name) or "") or protected.get(name, "")
        except Exception:
            return ""
    return load


def discover_key(
    family: str,
    *,
    environ: Optional[Mapping[str, str]] = None,
    secrets_loader: Optional[Callable[[str], str]] = None,
    cloud_session: Optional[Mapping[str, object]] = None,
) -> tuple:
    """Environment, then the founder's secrets store, then the cloud session.

    Returns the key and the name of the place it came from, so a person can
    be told which one answered.
    """
    plan = _KEY_PLAN.get(family)
    if plan is None:
        return "", "not required"
    values = os.environ if environ is None else environ
    loader = founder_secrets_key if secrets_loader is None else secrets_loader
    from_environment = str(values.get(plan["variable"], "") or "").strip()
    if from_environment:
        return from_environment, "environment"
    from_store = str(loader(plan["secret"]) or "").strip()
    if from_store:
        return from_store, "secrets store"
    if plan["from_cloud_session"] and cloud_session:
        from_session = str(cloud_session.get("token") or "").strip()
        if from_session:
            return from_session, "cloud session"
    raise ModelRouteRefused(plan["missing"])


def _plausible_key(value: str) -> bool:
    return len(value) >= _PLAUSIBLE_KEY_LENGTH and not any(c.isspace() for c in value)


def provider_catalogue() -> list:
    """The one provider registry the graph and the Providers tab both read.

    The routable families first, then the providers the graph registry admits
    (cell_model_providers.ADMITTED_PROVIDERS) that have no route here. The
    generic "local" admission is LM Studio and Ollama, already listed.
    """

    titles = {"cloud": "ArchHub cloud"}
    records = [{"id": family, "title": titles.get(family, _PROVIDER_NAMES[family]),
                "capabilities": ["text"], "local": family in ("lmstudio", "ollama")}
               for family in ("cloud", "openrouter", "openai", "google", "nvidia", "anthropic", "lmstudio", "ollama")]
    # "local" is LM Studio and Ollama above; "cli-subscription" is each CLI below.
    known = {record["id"] for record in records} | {"local", "cli-subscription"}
    records.extend({"id": name, "title": description, "capabilities": ["text"], "local": False}
                   for name, description in _PROVIDER_NAMES.items() if name not in known)
    records.extend({"id": row_id, "title": name, "capabilities": ["text"], "local": True}
                   for row_id, name, _executable in SUBSCRIPTION_CLIS)
    return records


def _npm_shim_target(executable: str) -> str:
    """The exe an npm .cmd shim runs, so the probe starts it directly: through the shim it was
    `cmd.exe /c opencode.CMD` every 30 s, a console process of its own."""
    shim = Path(executable)
    if shim.suffix.casefold() != ".cmd":
        return executable
    try:
        with shim.open("rb") as stream:
            text = stream.read(4096).decode("utf-8", "replace")
    except OSError:
        return executable
    found = re.search(r'"%dp0%\\([^"%]+\.exe)"', text, re.I)
    target = shim.parent / found.group(1) if found else None
    return str(target) if target is not None and target.is_file() else executable


def probe_opencode_status(executable: str) -> dict[str, object]:
    """Read OpenCode CLI readiness without claiming a chat route was tested."""
    status = {
        "installed": bool(executable),
        "credentials_present": False,
        "signed_in": False,
        "cli_support": False,
        "route_ok": False,
        "route_verified": False,
    }
    if not executable:
        return status
    executable = _npm_shim_target(executable)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        run_help = subprocess.run(
            (str(executable), "run", "--help"), capture_output=True, timeout=5,
            creationflags=flags)
        help_text = (run_help.stdout + run_help.stderr).decode("utf-8", errors="replace")
        status["cli_support"] = (
            run_help.returncode == 0
            and "--agent" in help_text
            and "--format" in help_text
            and "--model" in help_text
        )
    except (OSError, subprocess.SubprocessError):
        status["cli_support"] = False
    try:
        auth = subprocess.run(
            (str(executable), "auth", "list"), capture_output=True, timeout=5,
            creationflags=flags)
        auth_text = (auth.stdout + auth.stderr).decode("utf-8", errors="replace")
        status["credentials_present"] = auth.returncode == 0 and "OpenRouter" in auth_text
        status["signed_in"] = status["credentials_present"]
    except (OSError, subprocess.SubprocessError):
        status["credentials_present"] = False
        status["signed_in"] = False
    return status


# Each subscription is used through its own sign-in, never a key typed into ArchHub.
# The command that starts the provider's own sign-in (it opens the browser itself);
# None: the sign-in lives inside the app, so the app is opened.
CLI_SIGN_IN = {
    "claude-code": ("auth", "login"),
    "codex": ("login",),
    "copilot": ("login",),
    "gemini-cli": (),          # the first run asks how to sign in (Google account)
    "opencode": ("auth", "login"),
    "antigravity": None,
    "cursor": None,
}
# Where each CLI keeps its own sign-in. Only existence is checked; the file is never read.
_SIGN_IN_FILES = {
    "claude-code": ((".claude", ".credentials.json"),),
    "codex": ((".codex", "auth.json"),),
    "gemini-cli": ((".gemini", "oauth_creds.json"),),
    "opencode": ((".local", "share", "opencode", "auth.json"),),
}
# VS Code-based apps keep their sign-in in their own state database; only the key's presence is read.
_SIGN_IN_STATE_KEYS = {
    "antigravity": ("Antigravity", "antigravityUnifiedStateSync.oauthToken"),
    "cursor": ("Cursor", "cursorAuth/accessToken"),
}


def _app_state_signed_in(app, key, home, env):
    if sys.platform == "win32":
        base = Path(env.get("APPDATA") or Path(home, "AppData", "Roaming"))
    elif sys.platform == "darwin":
        base = Path(home, "Library", "Application Support")
    else:
        base = Path(home, ".config")
    db = base / app / "User" / "globalStorage" / "state.vscdb"
    if not db.is_file():
        return None
    try:  # mode=ro, not immutable: the app may be writing the file right now
        con = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)
        try:
            row = con.execute("SELECT 1 FROM ItemTable WHERE key = ? AND length(value) > 0 LIMIT 1", (key,)).fetchone()
        finally:
            con.close()
    except sqlite3.Error as exc:
        _LOG.info("%s sign-in state unreadable: %s", app, exc)
        return None
    return row is not None


def cli_signed_in(row_id, environ=None):
    """True when the CLI's own sign-in is on this PC, False when it is not, None when ArchHub cannot tell."""
    env = os.environ if environ is None else environ
    home = env.get("USERPROFILE") or env.get("HOME")
    if not home:
        return None
    if row_id == "codex" and env.get("CODEX_HOME"):
        return Path(env["CODEX_HOME"], "auth.json").is_file()
    if row_id == "copilot":
        try:  # the CLI's own settings file names who is signed in; the token is in the OS store
            data = json.loads(Path(home, ".copilot", "config.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return bool(isinstance(data, dict) and data.get("logged_in_users"))
    if row_id in _SIGN_IN_STATE_KEYS:
        return _app_state_signed_in(*_SIGN_IN_STATE_KEYS[row_id], home, env)
    files = _SIGN_IN_FILES.get(row_id)
    if files is None:
        return None
    return any(Path(home, *parts).is_file() for parts in files)


def sign_in_launch(row_id, *, environ=None, popen=None, startfile=None):
    """Open the provider's own sign-in on his click: its CLI login in a console, or its app."""
    import subprocess
    known = {row: executable for row, _name, executable in SUBSCRIPTION_CLIS}
    if row_id not in known:
        raise ModelRouteRefused("ArchHub has no sign-in for %s." % row_id)
    found = find_assistant(known[row_id], environ)
    if not found:
        name = next(name for row, name, _executable in SUBSCRIPTION_CLIS if row == row_id)
        raise ModelRouteRefused("%s is not on this PC yet. Press Get in Settings › This PC › Dependencies, then sign in." % name
                                if row_id in ("claude-code", "codex", "gemini-cli", "opencode") else
                                "%s is not on this PC, so there is nothing to sign in to." % name)
    command = CLI_SIGN_IN.get(row_id)
    if command is None:
        (startfile or os.startfile)(found)
        return {"ok": True, "opened": "app"}
    (popen or subprocess.Popen)(["cmd.exe", "/c", "start", "ArchHub sign-in", "cmd.exe", "/k", found, *command])
    return {"ok": True, "opened": "console"}


def provider_rows(*, environ=None, secrets_loader=None, cloud_session=None,
                  local_probe=None, cli_probe=None, version_probe=None,
                  opencode_status_probe=None) -> list:
    """What each provider really is on this machine: keyed or not, running or not.

    The studio's Providers tab showed invented keys and invented spend, typed
    into a fixture. Nothing here is invented. A cloud provider is 'keyed' with
    the place the key came from, 'no key', or 'key invalid' when the stored
    value is too short to be a key. A local runtime is 'running' or 'not
    running'. A subscription CLI is 'installed' or 'not installed', with the
    row source naming the exact route when ArchHub can chat through it. There is
    no spend figure because nothing here measures one.
    """
    rows = []
    labels = {"openrouter": "OpenRouter", "cloud": "ArchHub cloud",
              "anthropic": "Anthropic", "openai": "OpenAI", "google": "Google",
              "nvidia": "NVIDIA NIM"}
    loader = _secrets_listing_loader() if secrets_loader is None else secrets_loader
    for family, plan in _KEY_PLAN.items():
        try:
            key, source = discover_key(
                family, environ=environ, secrets_loader=loader,
                cloud_session=cloud_session)
            state = "keyed" if _plausible_key(str(key)) else "key invalid"
            rows.append({"id": family, "name": labels.get(family, family.title()),
                         "state": state, "source": source if state == "keyed" else KEY_INVALID,
                         "sets": plan["variable"]})
        except ModelRouteRefused:
            rows.append({"id": family, "name": labels.get(family, family.title()),
                         "state": "no key", "source": "", "sets": plan["variable"]})
    # Providers the graph registry admits (cell_model_providers) whose key
    # this machine holds but this build has no route for.
    through_openrouter = any(
        row["id"] == "openrouter" and row["state"] == "keyed" for row in rows)
    for name, description in _PROVIDER_NAMES.items():
        if name in _KEY_PLAN or name in ("local", "cli-subscription"):
            continue
        stored = str(loader(name) or "").strip()
        if not stored:
            rows.append({"id": name, "name": labels.get(name, description),
                         "state": "no key", "sets": "",
                         "source": "no key, paste a key in Settings"})
            continue
        if not _plausible_key(stored):
            rows.append({"id": name, "name": labels.get(name, description),
                         "state": "key invalid", "sets": "", "source": KEY_INVALID})
            continue
        rows.append({"id": name, "name": labels.get(name, description),
                     "state": "keyed, not routed", "sets": "",
                     "source": (
                         "key in the secrets store; no direct route in this build, "
                         "its models are reached through OpenRouter"
                         if through_openrouter else
                         "key in the secrets store; no direct route in this build; "
                         "add an OpenRouter key to reach these models")})
    probe = local_probe
    if probe is None:
        def probe(host, port):
            import socket
            s = socket.socket()
            s.settimeout(0.4)
            try:
                return s.connect_ex((host, int(port))) == 0
            except Exception:
                return False
            finally:
                s.close()
    for family, name, port in (("lmstudio", "LM Studio", 1234), ("ollama", "Ollama", 11434)):
        answered = probe("127.0.0.1", port)
        # None: the background probe has not answered yet (never a guess).
        rows.append({"id": family, "name": name,
                     "state": "checking" if answered is None else ("running" if answered else "not running"),
                     "source": "127.0.0.1:%d" % port, "sets": ""})
    if cli_probe is None:
        def cli_probe(executable):
            return find_assistant(executable, environ)
    for row_id, name, executable in SUBSCRIPTION_CLIS:
        found = cli_probe(executable)
        route = _CLI_ROUTE_NAME[row_id]
        if found and route == "opencode":
            status_probe = opencode_status_probe or (lambda _found: {
                "installed": True,
                "credentials_present": False,
                "route_verified": False,
            })
            status = status_probe(found)
            credentials_present = bool(isinstance(status, Mapping) and (
                status.get("credentials_present") or status.get("signed_in")))
            route_verified = bool(isinstance(status, Mapping) and status.get("route_verified"))
            state = "installed" if found else "not installed"
            source = (
                "installed on this machine; %s; %s; choose local-cli/opencode "
                "to chat through it: sent to OpenRouter through OpenCode with "
                "approved free OpenRouter model %s"
                % ("OpenRouter credentials present" if credentials_present else "OpenRouter sign-in not found",
                   "chat route verified" if route_verified else "chat route not verified",
                   OPENCODE_DEFAULT_CLI_MODEL)
            )
            rows.append({"id": row_id, "name": name, "state": state,
                         "signedIn": cli_signed_in(row_id, environ), "signIn": True,
                         "source": source, "sets": ""})
            continue
        unverified = _unverified_reason(route, version_probe or _broker_version) if found else ""
        rows.append({"id": row_id, "name": name,
                     "signedIn": cli_signed_in(row_id, environ) if found else None,
                     "signIn": bool(found),
                     "state": "installed" if found else "not installed",
                     "source": ("installed on this machine; %schoose local-cli/%s to chat "
                                "through it: sent to %s through your subscription%s"
                                % ("%s: %s; " % (name, unverified) if unverified else "",
                                   route, _CLI_VENDOR[route], _CLI_CAUTION[route]))
                               if found else
                               "not found on PATH or in its install folder",
                     "sets": ""})
    # Grok: no CLI route in this build; shown so the list names every subscription he has.
    rows.append({"id": "grok", "name": "Grok", "state": "not supported", "signedIn": None, "signIn": False,
                 "source": "no Grok route in this build yet", "sets": ""})
    return rows


def probe_local_runtimes() -> dict:
    """{1234: bool, 11434: bool}: both local runtime ports probed in parallel."""
    import socket

    answers = {}

    def one(port):
        s = socket.socket()
        s.settimeout(0.3)
        try:
            answers[port] = s.connect_ex(("127.0.0.1", port)) == 0
        except Exception:
            answers[port] = False
        finally:
            s.close()

    workers = [threading.Thread(target=one, args=(port,), daemon=True) for port in (1234, 11434)]
    for worker in workers:
        worker.start()
    deadline = time.monotonic() + 0.3
    for worker in workers:
        worker.join(max(0.0, deadline - time.monotonic()))
    return {port: bool(answers.get(port)) for port in (1234, 11434)}


# A first-run default is offered ONLY as the free route whose free billing the composer
# ENFORCES at dispatch -- "openrouter/free". It is never inferred from a ready credential,
# a cloud session, or an installed executable: none of those is a free-billing contract.
DEFAULT_FREE_ROUTE = "openrouter/free"
DEFAULT_FREE_ROUTE_ROW = {
    "name": "Free Models Router",
    "route": DEFAULT_FREE_ROUTE,
    "routed": DEFAULT_FREE_ROUTE,
    "vendor": "OpenRouter",
    "tag": "FREE",
    "ctx": "",
    "col": "#3a6acc",
    "latency": None,
}


def admissible_default_route(readiness) -> tuple:
    """The one route the founder can use for free, enforced at DISPATCH, or ("", "").

    Only "openrouter/free". The composer dispatches it with free_only=True
    (agent_composer.resolve_node_model_route and
    clean_agent_conversation.run_clean_agent_conversation), so route_chat refuses any
    non-free model BEFORE touching a credential or a charge: the free contract is
    enforced at the dispatch seam, never inferred here. It is offered only when
    readiness("openrouter/free") reports ready -- which means its credential is
    configured on this machine, NOT that free billing is proven (the dispatch proves
    that). Otherwise ("", ""), the honest "choose a model".

    NOT cloud: a ready cloud token is credential configuration, not a free-billing
    contract -- a hosted actor is metered (cloud_backend db.consume_credit_for_actor),
    and route_chat free_only refuses cloud anyway. NOT a local CLI: the product verifies
    only that the executable exists, never that the founder is signed in. NEVER a paid
    model. `readiness` is injected so a court can drive the real seam.
    """
    answer = readiness(DEFAULT_FREE_ROUTE)
    if isinstance(answer, Mapping) and answer.get("state") == "ready":
        return DEFAULT_FREE_ROUTE, "free · OpenRouter"
    return "", ""


def default_composer_route(*, settings_loader=None, readiness=None) -> tuple:
    """The default route the composer shows while nothing is picked, and its source.

    Founder 2026-09-23: Chat could not send with no saved pick. Coordination
    review: never pick an arbitrary model and NEVER fall back to a paid model on
    his behalf. The settings default_model wins when it names a concrete routable
    model he chose ("auto" does not). With none, a first-run default is offered
    ONLY as the free route the composer enforces free at dispatch
    (admissible_default_route -> openrouter/free). If it is not ready, ("", ""):
    the composer refuses and the Studio asks him to choose a model.
    """
    if settings_loader is None:
        def settings_loader(name):
            return _application_secrets_store().load_setting(name)
    configured = ""
    try:
        configured = str(settings_loader("default_model") or "").strip()
    except Exception:
        configured = ""
    if configured:
        try:
            resolve_model_route(configured)
            return configured, "settings default_model"
        except ModelRouteRefused:
            pass
    check = readiness if readiness is not None else (lambda route: composer_readiness(route))
    return admissible_default_route(check)


# What a person reads when no answer can come. Plain words and the next step;
# never an environment variable or a storage detail (review 2026-09-28).
READINESS_COPY = {
    "no_model": "No model yet. Sign in to ArchHub, or choose a model.",
    "invalid": "ArchHub cannot reach this model. Choose another model.",
    "no_key:openrouter": (
        "This model needs an OpenRouter key. Sign in to ArchHub, or add your own "
        "AI key in Settings \u2192 Providers."
    ),
    "no_key:cloud": "This model runs on the ArchHub cloud. Sign in to use it.",
    "no_key:nvidia": (
        "This model needs an NVIDIA key. Sign in to ArchHub, or add your own "
        "AI key in Settings \u2192 Providers."
    ),
    "no_key:anthropic": (
        "This model needs an Anthropic key. Sign in to ArchHub, or add your own "
        "AI key in Settings \u2192 Providers."
    ),
    "unavailable:lmstudio": (
        "LM Studio is not running on this machine. Start it, or choose another model."
    ),
    "unavailable:ollama": (
        "Ollama is not running on this machine. Start it, or choose another model."
    ),
}
_READINESS_ACTIONS = {
    "no_model": ["sign_in", "choose_model"],
    "invalid": ["choose_model"],
    "no_key:openrouter": ["choose_model", "sign_in"],
    "no_key:cloud": ["sign_in", "choose_model"],
    "no_key:nvidia": ["choose_model", "sign_in"],
    "no_key:anthropic": ["choose_model", "sign_in"],
    "unavailable:lmstudio": ["choose_model"],
    "unavailable:ollama": ["choose_model"],
}
_LOCAL_PORTS = {"lmstudio": 1234, "ollama": 11434}


def _family_readiness(family, *, environ, secrets_loader, session, local_states):
    state = "ready"
    if family in _KEY_PLAN:
        try:
            discover_key(family, environ=environ, secrets_loader=secrets_loader,
                         cloud_session=session)
        except ModelRouteRefused:
            state = "no_key"
    elif (isinstance(local_states, Mapping) and local_states.get(_LOCAL_PORTS[family]) is False
          and not (family == "lmstudio" and _local_base_is_elsewhere())):
        state = "unavailable"
    key = state + ":" + family
    return {"state": state, "message": READINESS_COPY.get(key, ""),
            "actions": list(_READINESS_ACTIONS.get(key, []))}


def _local_base_is_elsewhere() -> bool:
    """router.json points the local route away from LM Studio's port, so the :1234 probe says nothing about it."""
    try:
        return local_openai_base() != LM_STUDIO_BASE
    except ModelRouteRefused:
        return False


def composer_readiness(route: object, *, environ=None, secrets_loader=None,
                       cloud_session=_DISCOVER, local_states=None) -> dict:
    """Whether a Send on this route can reach a model, said so a person can act.

    A fresh machine had no pick, no OpenRouter key and no cloud session, and
    Chat and the Brain simply looked silent (audit 2026-09-28). Never chooses a
    model. The route answers one state: ``ready``; ``no_model`` (nothing
    picked); ``invalid`` (a route no provider here serves); ``no_key`` (its key
    is nowhere on this machine); ``unavailable`` (its local runtime answered as
    not running; an unprobed runtime is never guessed down). ``families`` holds
    the same answer per provider, so the Studio can judge the route it actually
    shows, a node's own pick included, without a second request.
    """
    session = default_cloud_session() if cloud_session is _DISCOVER else cloud_session
    families = {family: _family_readiness(
        family, environ=environ, secrets_loader=secrets_loader, session=session,
        local_states=local_states) for family in (
            "openrouter", "cloud", "openai", "google", "nvidia", "anthropic", "lmstudio", "ollama")}
    messages = {"no_model": READINESS_COPY["no_model"], "invalid": READINESS_COPY["invalid"]}

    def answer(state, text, message, actions):
        return {"state": state, "route": text, "message": message, "actions": list(actions),
                "families": families, "messages": messages}

    text = str(route or "").strip()
    if not text:
        return answer("no_model", "", READINESS_COPY["no_model"], _READINESS_ACTIONS["no_model"])
    try:
        destination = resolve_model_route(text)
    except (ModelRouteRefused, ValueError):
        return answer("invalid", text, READINESS_COPY["invalid"], _READINESS_ACTIONS["invalid"])
    if destination.family == "local-cli":
        assistant = destination.url.split(":", 1)[1]
        if _LOCAL_CLI["broker"] is not None and not _LOCAL_CLI["broker"].local_cli_executable(assistant):
            return answer("unavailable", text,
                          _assistant_absent(assistant, destination.provider), ["choose_model"])
        return answer("ready", text, "", [])
    held = families[destination.family]
    return answer(held["state"], text, held["message"], held["actions"])


def default_cloud_session() -> Optional[dict]:
    """The founder's recorded cloud session, or nothing on a machine without one."""
    try:
        from .cloud_relay import load_cloud_session  # noqa: PLC0415

        return load_cloud_session()
    except Exception:
        return None


def redaction_level() -> str:
    """router.json's level (the Model node's Redaction parameter); unreadable settings fail to the strongest."""
    from .agent_work import PERSONAL, REDACTION_LEVELS
    try:
        from .settings_owner import read_router_settings
        level = read_router_settings().get("redaction")
    except Exception:  # noqa: BLE001 - a broken settings file must never lower redaction
        return PERSONAL
    return level if level in REDACTION_LEVELS else PERSONAL


def _checked_messages(messages: object, level: Optional[str] = None) -> list:
    """Every model path (HTTP and local assistant) builds its rows here, so every text part leaves redacted.

    level None reads router.json; a Model node wiring its Redaction socket passes one of REDACTION_LEVELS."""
    from .agent_work import REDACTION_LEVELS, redact
    rows = list(messages or ())
    if not rows:
        raise ModelRouteRefused("There was nothing to send to the model.")
    if level is None:
        level = redaction_level()
    elif level not in REDACTION_LEVELS:
        raise ModelRouteRefused("Choose a redaction level: " + " or ".join(REDACTION_LEVELS) + ".")
    checked = []
    for row in rows:
        if not isinstance(row, Mapping):
            raise ModelRouteRefused(
                "A message for the model must carry a role and content."
            )
        content = row.get("content", "")
        if isinstance(content, (list, tuple)):
            # A message with parts: text and images, the OpenAI shape every
            # non-ollama family here speaks. Each part must say what it is.
            parts = []
            for part in content:
                if not isinstance(part, Mapping) or part.get("type") not in ("text", "image_url"):
                    raise ModelRouteRefused(
                        "A message part must be text or an image_url."
                    )
                part = dict(part)
                if part["type"] == "text":
                    part["text"] = redact(str(part.get("text") or ""), level)
                parts.append(part)
            if not parts:
                raise ModelRouteRefused("A message with parts must carry at least one.")
            content = parts
        else:
            content = redact(str(content), level)
        checked_row = {
            "role": str(row.get("role") or "user"),
            "content": content,
        }
        if isinstance(row.get("tool_calls"), (list, tuple)):
            checked_row["tool_calls"] = _checked_message_tool_calls(row["tool_calls"])
            for call in checked_row["tool_calls"]:  # replayed arguments leave masked too, still valid JSON
                fn = call["function"]
                try:
                    fn["arguments"] = json.dumps(redact(json.loads(fn["arguments"]), level), ensure_ascii=False,
                                                 sort_keys=True, separators=(",", ":"), default=str)
                except ValueError:
                    fn["arguments"] = redact(fn["arguments"], level)
        if isinstance(row.get("tool_call_id"), str):
            checked_row["tool_call_id"] = row["tool_call_id"]
        checked.append(checked_row)
    return checked


def _checked_message_tool_calls(tool_calls: object) -> list:
    checked = []
    for index, call in enumerate(tool_calls or ()):
        if not isinstance(call, Mapping):
            raise ModelRouteRefused("A model tool call is invalid.")
        if call.get("type") == "function" and isinstance(call.get("function"), Mapping):
            fn = dict(call["function"])
            name = fn.get("name")
            arguments = fn.get("arguments", "{}")
        else:
            name = call.get("name")
            arguments = call.get("arguments", {})
        if type(name) is not str or not name:
            raise ModelRouteRefused("A model tool call has an invalid name.")
        if not isinstance(arguments, str):
            arguments = json.dumps(arguments, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
        checked.append({
            "id": str(call.get("id") or "call_%d" % index),
            "type": "function",
            "function": {"name": name, "arguments": arguments},
        })
    return checked


def _checked_tools(tools: object) -> list:
    if tools is None:
        return []
    rows = list(tools or ())
    if len(rows) > 256:
        raise ModelRouteRefused("The tool list is too large.")
    checked = []
    for row in rows:
        if not isinstance(row, Mapping):
            raise ModelRouteRefused("A model tool declaration is invalid.")
        fn = row.get("function")
        if row.get("type") != "function" or not isinstance(fn, Mapping):
            raise ModelRouteRefused("A model tool must be an OpenAI function tool.")
        name = fn.get("name")
        if type(name) is not str or not name or len(name) > 100:
            raise ModelRouteRefused("A model tool has an invalid name.")
        checked.append(dict(row))
    return checked


def _carries_an_image(messages: Sequence) -> bool:
    for row in messages:
        content = row.get("content") if isinstance(row, Mapping) else None
        if isinstance(content, list) and any(
            isinstance(part, Mapping) and part.get("type") == "image_url" for part in content
        ):
            return True
    return False


# Every HTTP chat is sent by any-llm (Mozilla.ai, Apache-2.0): it owns the
# provider's request shape, auth headers and answer normalisation. LiteLLM is
# never used (malicious PyPI releases in 2026). The opener stays the wire, so
# urllib refusals (HTTP status, timeouts) still reach the readers below unchanged.
_ANY_LLM_PROVIDER = {"openrouter": "openrouter", "openai": "openai",
                     "anthropic": "anthropic", "ollama": "ollama"}
_ANY_LLM_NATIVE_SHAPE = frozenset({"anthropic", "ollama"})
_DROPPED_WIRE_HEADERS = frozenset({"host", "content-length", "accept-encoding", "connection"})


def _any_llm_request(destination, messages, max_tokens, temperature, top_p, tools=None):
    """(any-llm provider, api_base, completion kwargs) for this destination."""
    family = destination.family
    provider = _ANY_LLM_PROVIDER.get(family, "openai")
    if family == "ollama":
        if _carries_an_image(messages):
            raise ModelRouteRefused(
                "An ollama route cannot carry an image in this build; pick a "
                "vision model on openrouter or the cloud."
            )
        api_base = destination.url.rsplit("/api/chat", 1)[0]
    elif family == "anthropic":
        api_base = destination.url.rsplit("/v1/messages", 1)[0]
    else:
        api_base = destination.url.rsplit("/chat/completions", 1)[0]
    kwargs: dict = {"messages": list(messages)}
    extra: dict = {}
    if family == "openai":
        # any-llm sends max_completion_tokens; reasoning families take only their default temperature.
        kwargs["max_tokens"] = max_tokens
        if destination.model.startswith(("gpt-4", "gpt-3.5")):
            kwargs["temperature"] = temperature
    elif family in _ANY_LLM_NATIVE_SHAPE:
        kwargs.update(max_tokens=max_tokens, temperature=temperature)
        if family == "ollama":
            kwargs["top_p"] = top_p
    else:
        # The default request stays byte-identical to the one free routes answer:
        # max_tokens as sent before, top_p only when the owner changed it.
        extra["max_tokens"] = max_tokens
        kwargs["temperature"] = temperature
        if top_p is not None and top_p != 1.0:
            kwargs["top_p"] = top_p
    if tools and family != "anthropic":
        kwargs["tools"] = list(tools)
        if family not in _ANY_LLM_NATIVE_SHAPE and family != "openai":
            kwargs["tool_choice"] = "auto"
    if extra:
        kwargs["extra_body"] = extra
    return provider, api_base, kwargs


class _OpenerTransport:
    """httpx transport whose one request goes out through the urllib-style opener."""

    def __init__(self, send, timeout, byte_limit, stream_limit):
        self.send, self.timeout = send, timeout
        self.byte_limit, self.stream_limit = byte_limit, stream_limit
        self.failure = None
        self.payload = None

    async def handle_async_request(self, request):
        import asyncio  # noqa: PLC0415
        import httpx  # noqa: PLC0415

        body = await request.aread()
        dropped = _DROPPED_WIRE_HEADERS | ({"authorization"} if self.keyless else set())
        headers = {k: v for k, v in request.headers.items() if k.lower() not in dropped}
        wire = urllib.request.Request(str(request.url), data=body or None, method=request.method, headers=headers)
        try:
            streaming = bool(body) and json.loads(body).get("stream") is True
        except (ValueError, AttributeError):
            streaming = False
        stack = ExitStack()
        try:
            answer = stack.enter_context(await asyncio.to_thread(self.send, wire, timeout=self.timeout))
            if streaming:
                return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                      stream=self.lines(answer, stack, self.stream_limit, self))
            with stack:
                if self.byte_limit is None:
                    raw = await asyncio.to_thread(answer.read)
                else:
                    raw = await asyncio.to_thread(_read_bounded_response, answer, self.byte_limit)
                answer_headers = getattr(answer, "headers", None)
                kind = str(answer_headers.get("Content-Type", "") if answer_headers is not None else "")
                if "text/event-stream" in kind.casefold() or raw.lstrip().startswith(b"data:"):
                    # The founder's cloud always streams (proxy.py: Server-Sent Events).
                    payload = _payload_from_event_stream(raw, require_complete=self.byte_limit is not None)
                else:
                    payload = json.loads(raw.decode("utf-8"))
        except BaseException as failure:
            stack.close()
            self.failure = failure
            raise
        self.payload = payload
        return httpx.Response(200, json=_with_envelope(payload))

    async def aclose(self):
        return None


def _with_envelope(payload):
    """The envelope fields any-llm's readers require; small OpenAI-compatible servers omit some."""
    if not isinstance(payload, dict):
        return payload
    if "choices" in payload:
        choices = payload["choices"]
        if isinstance(choices, list):
            choices = [{"index": index, **row} if isinstance(row, dict) else row for index, row in enumerate(choices)]
        usage = payload.get("usage")
        if isinstance(usage, dict):
            usage = {"prompt_tokens": 0, "completion_tokens": 0, **usage}
            usage.setdefault("total_tokens", usage["prompt_tokens"] + usage["completion_tokens"])
            payload = {**payload, "usage": usage}
        return {"id": "archhub", "object": "chat.completion", "created": 0, "model": "", **payload, "choices": choices}
    if isinstance(payload.get("message"), dict):  # Ollama /api/chat
        payload = {"model": "", "created_at": "1970-01-01T00:00:00Z", "done": True, **payload,
                   "message": {"role": "assistant", **payload["message"]}}
        if payload["done"] is True and not payload.get("done_reason"):
            payload["done_reason"] = "stop"
        return payload
    if isinstance(payload.get("content"), list) and "stop_reason" in payload:  # Anthropic /v1/messages
        return {"id": "archhub", "type": "message", "role": "assistant", "model": "", **payload}
    return payload


class _OpenerLines:
    """The streamed answer, bounded line by line (64 KiB a line, the byte limit in total)."""

    def __init__(self, answer, stack, limit, owner):
        self.answer, self.stack, self.limit, self.owner = answer, stack, limit, owner

    async def __aiter__(self):
        import asyncio  # noqa: PLC0415

        size = 0
        try:
            while True:
                line = await asyncio.to_thread(self.answer.readline, min(self.limit - size + 1, 65537))
                if not line:
                    return
                size += len(line)
                if size > self.limit or len(line) > 65536:
                    raise ModelRouteRefused('Response stream exceeds its bound.', reason_code='response_incomplete')
                if line.startswith(b"data:") and line[5:].strip() not in (b"", b"[DONE]"):
                    line = b"data: " + json.dumps(_with_envelope(json.loads(line[5:]))).encode("utf-8") + b"\n"
                yield line
        except BaseException as failure:
            if not isinstance(failure, GeneratorExit):
                self.owner.failure = failure
            raise

    async def aclose(self):
        self.stack.close()


def _wire_transport(send, timeout, byte_limit, stream_limit, keyless):
    import httpx  # noqa: PLC0415

    class Transport(_OpenerTransport, httpx.AsyncBaseTransport):
        lines = type("Lines", (_OpenerLines, httpx.AsyncByteStream), {})

    transport = Transport(send, timeout, byte_limit, stream_limit)
    transport.keyless = keyless
    return transport


def _any_llm_chat(destination, rows, **options):
    """One provider call as one OpenTelemetry GenAI client span (C4: the one span stream).

    Only the OpenTelemetry API is used: no exporter is configured here, so the span is
    a no-op until the app's span stream installs a tracer provider. No prompt or answer
    text is recorded, only the metadata request_profiles already keeps.
    """
    from opentelemetry import trace  # noqa: PLC0415

    family = destination.family
    with trace.get_tracer("archhub.model_router").start_as_current_span(
            "chat %s" % destination.model, kind=trace.SpanKind.CLIENT, attributes={
                "gen_ai.operation.name": "chat", "gen_ai.provider.name": _ANY_LLM_PROVIDER.get(family, family),
                "gen_ai.request.model": destination.model, "gen_ai.request.max_tokens": options["max_tokens"],
                "server.address": _host_of(destination.url)}) as span:
        try:
            payload = _any_llm_call(destination, rows, **options)
        except BaseException as failure:
            span.set_attribute("error.type", getattr(failure, "reason_code", None) or type(failure).__name__)
            raise
        if isinstance(payload, Mapping):
            if isinstance(payload.get("model"), str) and payload["model"]:
                span.set_attribute("gen_ai.response.model", payload["model"])
            usage = payload.get("usage") if isinstance(payload.get("usage"), Mapping) else {}
            for name, key in (("prompt_tokens", "gen_ai.usage.input_tokens"), ("completion_tokens", "gen_ai.usage.output_tokens")):
                if type(usage.get(name)) is int:
                    span.set_attribute(key, usage[name])
        return payload


def _any_llm_call(destination, rows, *, send, timeout, api_key, max_tokens, temperature, top_p,
                  tools=None, free_only=False, reasoning_effort=None, byte_limit=None, on_delta=None):
    """One provider call through any-llm; the answer comes back in the chat-completions shape.

    Wire failures re-raise as the opener raised them (HTTPError, URLError, timeouts,
    bounded-read refusals), so the refusal readers keep one meaning per failure.
    """
    setup_started = time.monotonic()
    import httpx  # noqa: PLC0415
    from any_llm import AnyLLM  # noqa: PLC0415

    provider, api_base, kwargs = _any_llm_request(destination, rows, max_tokens, temperature, top_p, tools=tools)
    extra = kwargs.setdefault("extra_body", {})
    if reasoning_effort is not None and destination.url == GOOGLE_CHAT:
        extra["reasoning_effort"] = "high" if reasoning_effort == "xhigh" else reasoning_effort  # Gemini's OpenAI-compatible field
    elif reasoning_effort is not None:
        extra["reasoning"] = {"effort": reasoning_effort}
    if free_only:
        extra["provider"] = {
            "max_price": {"prompt": 0, "completion": 0, "request": 0, "image": 0},
            "allow_fallbacks": False,
        }
    if not extra or provider in ("anthropic", "ollama"):
        kwargs.pop("extra_body")
    streaming = on_delta is not None and provider not in ("anthropic", "ollama")
    if streaming:
        kwargs.update(stream=True, stream_options={"include_usage": True})
    transport = _wire_transport(send, timeout, byte_limit, byte_limit or 262144, keyless=not api_key)
    client_args = {"transport": transport} if provider == "ollama" else {
        "http_client": httpx.AsyncClient(transport=transport), "max_retries": 0}
    try:
        llm = AnyLLM.create(provider, api_key=api_key or "not-required", api_base=api_base,
                            unified_exceptions=False, **client_args)
        _PROVIDER_SETUP_SECONDS.set(_PROVIDER_SETUP_SECONDS.get() + time.monotonic() - setup_started)
        answer = llm.completion(model=destination.model, **kwargs)
        if streaming:
            pieces, metadata, finish = [], {}, None
            for chunk in answer:
                if getattr(chunk, "model", None):
                    metadata["model"] = chunk.model
                if getattr(chunk, "usage", None) is not None:
                    metadata["usage"] = chunk.usage.model_dump()
                for choice in chunk.choices or ():
                    text = choice.delta.content if choice.delta is not None else None
                    if type(text) is str and text:
                        on_delta(text)
                        pieces.append(text)
                    if choice.finish_reason:
                        finish = choice.finish_reason
            if type(finish) is not str or not finish:
                raise ModelRouteRefused("The response stream did not complete.", reason_code="response_incomplete")
            return {**metadata, "choices": [{"message": {"role": "assistant", "content": "".join(pieces)},
                                             "finish_reason": finish}]}
    except ModelRouteRefused:
        raise
    except Exception as refused:
        if transport.failure is not None:
            raise transport.failure from None
        if transport.payload is not None:
            # The provider answered, in a shape any-llm would not read: the
            # readers below name what was wrong (error body, empty answer).
            return transport.payload
        raise ModelRouteRefused(
            "%s did not answer with a readable response." % destination.provider,
            reason_code="provider_error",
        ) from refused
    if destination.family in _ANY_LLM_NATIVE_SHAPE:
        return answer.model_dump(exclude_none=True)
    # OpenAI-shaped providers pass through any-llm unchanged; keep their exact
    # fields (usage.cost, reasoning, actual model) for the free-only checks.
    return transport.payload


def _answer_text(destination: ModelRoute, payload: object) -> str:
    if isinstance(payload, Mapping):
        error = payload.get("error")
        if isinstance(error, Mapping):
            message = _redact_user_visible(error.get("message")).strip()
            if message:
                code = error.get("code")
                if _is_openrouter_free_unavailable(destination, code, message):
                    raise _openrouter_free_unavailable_refusal()
                reason = "provider_rate_limited" if code == 429 or "rate" in message.casefold() else "provider_error"
                raise ModelRouteRefused(
                    "%s: %s" % (destination.provider, message),
                    reason_code=reason,
                )
        choices = payload.get("choices")
        if isinstance(choices, (list, tuple)) and choices:
            first = choices[0]
            if isinstance(first, Mapping):
                message = first.get("message")
                if isinstance(message, Mapping) and isinstance(message.get("tool_calls"), (list, tuple)):
                    return str(message.get("content") or "")
                if (
                    isinstance(message, Mapping)
                    and message.get("content") is not None
                ):
                    return str(message["content"])
                if destination.family == "openrouter" and isinstance(message, Mapping):
                    for name in ("reasoning", "reasoning_content"):
                        if message.get(name):
                            raise ModelRouteRefused(
                                "OpenRouter returned reasoning without an answer.",
                                reason_code="empty_answer",
                            )
                if destination.family == "openrouter":
                    raise ModelRouteRefused(
                        "OpenRouter answered without message content.",
                        reason_code="empty_answer",
                    )
    raise ModelRouteRefused(
        "%s answered in a shape this app does not read." % destination.provider
    )


def _answer_tool_calls(_destination: ModelRoute, payload: object) -> list:
    if not isinstance(payload, Mapping):
        return []
    choices = payload.get("choices")
    first = choices[0] if isinstance(choices, (list, tuple)) and choices else None
    message = first.get("message") if isinstance(first, Mapping) else None
    calls =message.get("tool_calls") if isinstance(message, Mapping) else None
    if not isinstance(calls, (list, tuple)):
        return []
    result = []
    for index, call in enumerate(calls):
        if not isinstance(call, Mapping):
            continue
        fn = call.get("function")
        if not isinstance(fn, Mapping):
            continue
        name = fn.get("name")
        if type(name) is not str or not name:
            continue
        result.append({
            "id": str(call.get("id") or "call_%d" % index),
            "name": name,
            "arguments": fn.get("arguments") if isinstance(fn.get("arguments"), str) else (fn.get("arguments") or {}),
        })
    return result


def _retry_after_seconds(headers: object) -> Optional[float]:
    if headers is None:
        return None
    raw = headers.get("Retry-After") if hasattr(headers, "get") else None
    if raw is None:
        return None
    text = str(raw).strip()
    if not re.fullmatch(r"\d+(?:\.\d+)?", text):
        return None
    seconds = float(text)
    if not (seconds == seconds and seconds > 0):
        return None
    return max(5.0, min(600.0, seconds))


def _remember_unavailable(
    kind: str,
    model: object,
    trace: Optional["_FreeChatTrace"] = None,
    *,
    cooldown_seconds: Optional[float] = None,
) -> None:
    if type(model) is not str or not model or model == "openrouter/free":
        return
    wait = _TEMPORARY_UNAVAILABLE_SECONDS if cooldown_seconds is None else max(5.0, min(600.0, float(cooldown_seconds)))
    with _SESSION_MODEL_LOCK:
        _UNAVAILABLE_UNTIL[(kind, model)] = time.monotonic() + wait
    if trace is not None:
        trace.add("skipped unavailable " + model, "remembered", None)


def _temporarily_unavailable(kind: str, model: object) -> bool:
    if type(model) is not str or not model:
        return False
    key = (kind, model)
    with _SESSION_MODEL_LOCK:
        until = _UNAVAILABLE_UNTIL.get(key)
        if until is None:
            return False
        now = time.monotonic()
        if until <= now:
            _UNAVAILABLE_UNTIL.pop(key, None)
            return False
        return True


def _remember_openrouter_free_answered(model: object) -> None:
    if type(model) is str and model.endswith(":free"):
        with _SESSION_MODEL_LOCK:
            _OPENROUTER_FREE_ANSWERED_AT[model] = time.monotonic()


def _recent_first(models: Sequence[str]) -> tuple[str, ...]:
    with _SESSION_MODEL_LOCK:
        answered = dict(_OPENROUTER_FREE_ANSWERED_AT)
    return tuple(sorted(models, key=lambda model: (-answered.get(model, -1.0), models.index(model))))


def _openrouter_free_env_override(environ: Optional[Mapping[str, str]]) -> Optional[tuple[str, ...]]:
    raw = (environ or os.environ).get("OPENROUTER_FREE_MODELS", "").strip()
    if not raw:
        return None
    out: list[str] = []
    for model in raw.split(","):
        model = str(model or "").strip()
        parts = model.split("/")
        if (
            len(parts) == 2
            and all(parts)
            and not any(char.isspace() for char in model)
            and model.endswith(":free")
            and _rotation_candidate_allowed(model)
            and model not in out
        ):
            out.append(model)
    return tuple(out)


def _openrouter_free_defaults(environ: Optional[Mapping[str, str]]) -> tuple[str, ...]:
    override = _openrouter_free_env_override(environ)
    if override is not None:
        return override
    return tuple(model for model in _OPENROUTER_FREE_MODELS_DEFAULT if _rotation_candidate_allowed(model))


def _openrouter_free_catalogue_models(
    session: Optional[Mapping[str, object]], *, require_tools: bool = False
) -> tuple[str, ...]:
    from . import model_catalogue  # noqa: PLC0415

    try:
        held = model_catalogue.held_model_groups_read_only(session)
    except Exception:
        held = None
    if not isinstance(held, Mapping):
        return ()
    try:
        return model_catalogue.openrouter_free_chat_routes(held, require_tools=require_tools)
    except Exception:
        return ()


def _openrouter_free_tool_preference_order(models: Sequence[str]) -> tuple[str, ...]:
    available = {model for model in models if _rotation_candidate_allowed(model)}
    ordered: list[str] = []
    for model in _OPENROUTER_FREE_TOOL_MODELS_DEFAULT:
        if model in available and model not in ordered:
            ordered.append(model)
    for model in models:
        if model in available and model not in ordered:
            ordered.append(model)
    return tuple(ordered)


def _openrouter_free_fetch_tool_catalogue(
    opener: Callable, *, timeout: float
) -> Optional[tuple[str, ...]]:
    from . import model_catalogue  # noqa: PLC0415

    try:
        rows = model_catalogue.openrouter_models(
            opener=opener, timeout=min(max(float(timeout), 0.1), 6.0), prices={}
        )
        payload = {"groups": [{"name": model_catalogue.BYO_GROUP, "items": rows}]}
        return _openrouter_free_tool_preference_order(
            model_catalogue.openrouter_free_chat_routes(payload, require_tools=True)
        )
    except Exception:
        return None


def _openrouter_free_tool_catalogue_models(
    opener: Callable,
    *,
    timeout: float,
) -> tuple[tuple[str, ...], str]:
    global _OPENROUTER_FREE_TOOL_CATALOGUE_FETCHED
    global _OPENROUTER_FREE_TOOL_CATALOGUE_CACHE_AT
    global _OPENROUTER_FREE_TOOL_CATALOGUE_CACHE_MODELS

    now = time.monotonic()
    with _OPENROUTER_FREE_TOOL_CATALOGUE_LOCK:
        cached = _OPENROUTER_FREE_TOOL_CATALOGUE_CACHE_MODELS
        cache_at = _OPENROUTER_FREE_TOOL_CATALOGUE_CACHE_AT
    if cached and now - cache_at <= _OPENROUTER_FREE_TOOL_CATALOGUE_CACHE_SECONDS:
        return cached, "tool-cache"

    fetched = _openrouter_free_fetch_tool_catalogue(opener, timeout=timeout)
    if fetched is not None:
        with _OPENROUTER_FREE_TOOL_CATALOGUE_LOCK:
            _OPENROUTER_FREE_TOOL_CATALOGUE_FETCHED = True
            _OPENROUTER_FREE_TOOL_CATALOGUE_CACHE_AT = now
            _OPENROUTER_FREE_TOOL_CATALOGUE_CACHE_MODELS = fetched
        return fetched, "tool-catalogue"

    with _OPENROUTER_FREE_TOOL_CATALOGUE_LOCK:
        cached = _OPENROUTER_FREE_TOOL_CATALOGUE_CACHE_MODELS
        cache_at = _OPENROUTER_FREE_TOOL_CATALOGUE_CACHE_AT
    if cached and now - cache_at <= _OPENROUTER_FREE_TOOL_CATALOGUE_CACHE_SECONDS:
        return cached, "tool-cache"
    return (), "tool-catalogue-unavailable"


def _reset_openrouter_free_tool_catalogue_cache() -> None:
    global _OPENROUTER_FREE_TOOL_CATALOGUE_FETCHED
    global _OPENROUTER_FREE_TOOL_CATALOGUE_CACHE_AT
    global _OPENROUTER_FREE_TOOL_CATALOGUE_CACHE_MODELS

    with _OPENROUTER_FREE_TOOL_CATALOGUE_LOCK:
        _OPENROUTER_FREE_TOOL_CATALOGUE_FETCHED = False
        _OPENROUTER_FREE_TOOL_CATALOGUE_CACHE_AT = 0.0
        _OPENROUTER_FREE_TOOL_CATALOGUE_CACHE_MODELS = ()


def _openrouter_free_pick_allowed(
    model: str,
    session: Optional[Mapping[str, object]],
    *,
    opener: Optional[Callable] = None,
    timeout: float = 6.0,
    require_tools: bool = False,
) -> bool:
    if model == "openrouter/free":
        return True
    if not model or _openrouter_free_model_blocked(model):
        return False
    if require_tools:
        opener = urllib.request.urlopen if opener is None else opener
        models, _source = _openrouter_free_tool_catalogue_models(opener, timeout=timeout)
        if models:
            return model in models
        return False
    if model.endswith(":free"):
        return True
    if model in _openrouter_free_catalogue_models(session):
        return True
    if opener is None:
        return False
    from . import model_catalogue  # noqa: PLC0415

    try:
        rows = model_catalogue.openrouter_models(
            opener=opener, timeout=min(max(float(timeout), 0.1), 6.0), prices={}
        )
    except Exception:
        return False
    return any(isinstance(row, Mapping) and row.get("route") == model for row in rows)


def _openrouter_free_rotation_models(
    environ: Optional[Mapping[str, str]],
    *,
    send: Callable,
    session: Optional[Mapping[str, object]] = None,
    trace: Optional["_FreeChatTrace"] = None,
    require_tools: bool = False,
    timeout: float = 6.0,
) -> tuple[str, ...]:
    if require_tools:
        models, source = _openrouter_free_tool_catalogue_models(send, timeout=timeout)
    else:
        override = _openrouter_free_env_override(environ)
        if override is not None:
            source, models = "env", override
        else:
            catalogue = _openrouter_free_catalogue_models(session)
            if catalogue:
                source, models = "catalogue", catalogue
            else:
                source, models = "fallback", _openrouter_free_defaults(environ)
    candidates = [model for model in models if _rotation_candidate_allowed(model)]
    if not require_tools:
        candidates = list(_recent_first(candidates))
    kept: list[str] = []
    for model in candidates:
        if _temporarily_unavailable("openrouter", model):
            if trace is not None:
                trace.add("skipped unavailable " + model, "session", None)
            continue
        if model not in kept:
            kept.append(model)
    if trace is not None:
        trace.add("rotation source: " + source, str(len(kept)), None)
    return tuple(kept)


def _rotation_candidate_allowed(model: str, metadata: object = None) -> bool:
    text = str(model or "").casefold()
    if _openrouter_free_model_blocked(model):
        return False
    if isinstance(metadata, Mapping):
        values = []
        for key in ("output_modalities", "output_modality", "modalities", "output"):
            value = metadata.get(key)
            if isinstance(value, str):
                values.append(value.casefold())
            elif isinstance(value, (list, tuple, set)):
                values.extend(str(item).casefold() for item in value)
        if values and not any(value in {"text", "chat"} for value in values):
            return False
    return True


def _openrouter_free_model_blocked(model: str) -> bool:
    text = str(model or "").casefold()
    return any(marker in text for marker in _ROTATION_BLOCKED_MODEL_MARKERS)


def _openrouter_free_answerer_refusal(model: object) -> Optional[ModelRouteRefused]:
    if isinstance(model, str) and model and _openrouter_free_model_blocked(model):
        return ModelRouteRefused(
            "OpenRouter answered with a non-chat free model.",
            reason_code="empty_answer",
        )
    return None


def _application_state_dir(environ: Optional[Mapping[str, str]] = None) -> Optional[Path]:
    env = environ or {}
    def get_env(name: str) -> Optional[str]:
        return env.get(name) if name in env else os.environ.get(name)

    root = get_env("ARCHHUB_TEST_STATE_DIR") or get_env("ARCHHUB_STATE_DIR")
    if not root:
        # The app always names its state folder; never guess one (no file rather than a wrong file).
        return None
    try:
        state = state_directory({**os.environ, **env})
    except (TypeError, ValueError):
        return None
    return state if state.is_absolute() else None


def _append_free_chat_trace_line(environ: Optional[Mapping[str, str]], row: Mapping[str, object]) -> None:
    state = _application_state_dir(environ)
    if state is None:
        return
    path = state / "logs" / "free-chat-trace.jsonl"
    try:
        from contextlib import closing
        from .log_rotation import RotatingLog
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(RotatingLog(path, max_bytes=_FREE_CHAT_TRACE_BYTES)) as stream:
            stream.write(json.dumps(dict(row), ensure_ascii=True, separators=(",", ":")) + "\n")
    except OSError:
        return


class _FreeChatTrace:
    def __init__(self, enabled: bool, *, environ: Optional[Mapping[str, str]] = None):
        self.enabled = enabled
        self.steps: list[dict[str, object]] = []
        self._closed = False
        self._environ = environ
        self._send_id = uuid4().hex
        self._started = time.monotonic()

    def start(self) -> Optional[float]:
        return time.monotonic() if self.enabled else None

    def add(self, step: str, outcome: str, started: Optional[float]) -> None:
        if not self.enabled:
            return
        elapsed = 0
        if started is not None:
            elapsed = max(0, int(round((time.monotonic() - started) * 1000)))
        self.steps.append({
            "step": str(step)[:120],
            "outcome": str(outcome)[:120],
            "elapsed_ms": elapsed,
        })
        _append_free_chat_trace_line(self._environ, {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "send_id": self._send_id,
            "step": str(step)[:120],
            "outcome": str(outcome)[:120],
            "elapsed_ms": elapsed,
        })

    def close(self, outcome: str) -> None:
        if not self.enabled or self._closed:
            return
        self._closed = True
        _append_free_chat_trace_line(self._environ, {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "send_id": self._send_id,
            "step": "final",
            "outcome": str(outcome)[:120],
            "elapsed_ms": max(0, int(round((time.monotonic() - self._started) * 1000))),
        })
        _LOG.info(
            "free_chat_step_trace %s",
            json.dumps(
                {"outcome": str(outcome)[:80], "steps": self.steps},
                separators=(",", ":"),
            ),
        )


def _openrouter_free_attempts(
    destination: ModelRoute,
    free_only: bool,
    environ: Optional[Mapping[str, str]],
    *,
    send: Callable = urllib.request.urlopen,
    session: Optional[Mapping[str, object]] = None,
    trace: Optional["_FreeChatTrace"] = None,
    allowed_models: Sequence[str] = (),
    require_tools: bool = False,
    timeout: float = 6.0,
) -> tuple[ModelRoute, ...]:
    if not free_only or destination.family != "openrouter":
        return (destination,)
    rotation = _openrouter_free_rotation_models(
        environ, send=send, session=session, trace=trace, require_tools=require_tools,
        timeout=timeout)
    models = (
        list(rotation)
        if require_tools and destination.model == "openrouter/free"
        else [destination.model, *rotation]
    )
    out: list[ModelRoute] = []
    seen: set[str] = set()
    allowed = set(allowed_models)
    for model in models:
        if not (model == "openrouter/free" or model.endswith(":free") or model in allowed) or model in seen:
            continue
        seen.add(model)
        out.append(ModelRoute(destination.family, model, destination.url,
                              destination.provider, destination.needs_key))
    if require_tools:
        out = out[:_OPENROUTER_FREE_TOOL_ATTEMPT_LIMIT]
    if require_tools:
        return tuple(out)
    return tuple(out) if out else (destination,)


def _next_openrouter_free_allowed(exc: ModelRouteRefused) -> bool:
    return exc.reason_code in {
        "empty_answer",
        "free_model_unavailable",
        "provider_error",
        "provider_rate_limited",
    }


def _is_openrouter_free_route(destination: ModelRoute) -> bool:
    return (
        destination.family == "openrouter"
        and (destination.model == "openrouter/free" or destination.model.endswith(":free"))
    )


def _is_openrouter_free_unavailable(
    destination: ModelRoute,
    code: object,
    message: object,
) -> bool:
    if not _is_openrouter_free_route(destination):
        return False
    try:
        status = int(code)
    except (TypeError, ValueError):
        status = None
    text = str(message or "").casefold()
    return status in {400, 404} and any(
        marker in text for marker in _OPENROUTER_FREE_UNAVAILABLE_MARKERS
    )


def _is_openrouter_free_provider_error(
    destination: ModelRoute,
    status: object,
    message: object,
    error_code: object = None,
) -> bool:
    if not _is_openrouter_free_route(destination):
        return False
    try:
        status_code = int(status)
    except (TypeError, ValueError):
        status_code = None
    if status_code != 400:
        return False
    text = str(message or "").casefold()
    code = str(error_code or "").casefold()
    return code == "provider_error" or any(
        marker in text for marker in _OPENROUTER_PROVIDER_ERROR_MARKERS
    )


def _is_local_model_load_failure(
    destination: ModelRoute,
    status: object,
    message: object,
) -> bool:
    if destination.family not in {"lmstudio", "ollama"}:
        return False
    try:
        status_code = int(status)
    except (TypeError, ValueError):
        return False
    return status_code in {400, 500} and "failed to load model" in str(message or "").casefold()


def _openrouter_free_unavailable_refusal() -> ModelRouteRefused:
    return ModelRouteRefused(
        _OPENROUTER_FREE_UNAVAILABLE_MESSAGE,
        reason_code="free_model_unavailable",
    )


def _openrouter_free_exhausted_refusal() -> ModelRouteRefused:
    return ModelRouteRefused(
        _OPENROUTER_FREE_EXHAUSTED_MESSAGE,
        reason_code="free_model_exhausted",
    )


def _http_error_refusal(destination: ModelRoute, refused: urllib.error.HTTPError) -> ModelRouteRefused:
    if refused.code == 429:
        refused.close()
        return ModelRouteRefused(
            "%s refused this request: HTTP 429. Try again later or pick another model."
            % destination.provider,
            reason_code="provider_rate_limited",
        )
    raw = b""
    try:
        raw = refused.read(4097)
    except Exception:
        raw = b""
    finally:
        refused.close()
    if len(raw) > 4096:
        raw = raw[:4096]
    detail = ""
    error_code = None
    try:
        payload = json.loads(raw.decode("utf-8")) if raw else None
    except ValueError:
        payload = None
    if isinstance(payload, Mapping):
        error = payload.get("error")
        if isinstance(error, Mapping):
            error_code = error.get("code")
            detail = _redact_user_visible(error.get("message")).strip()
        elif isinstance(error, str):
            detail = _redact_user_visible(error).strip()
    if not detail and raw:
        detail = _redact_user_visible(raw.decode("utf-8", errors="replace")).strip()[:240]
    if refused.code == 429:
        reason = "provider_rate_limited"
    elif 500 <= refused.code <= 599:
        reason = "provider_error"
    else:
        reason = "response_refused"
    if _is_openrouter_free_unavailable(destination, refused.code, detail):
        return _openrouter_free_unavailable_refusal()
    if _is_openrouter_free_provider_error(destination, refused.code, detail, error_code):
        reason = "provider_error"
    if _is_local_model_load_failure(destination, refused.code, detail):
        reason = "local_model_load_failed"
    if detail:
        return ModelRouteRefused(
            "%s: %s (HTTP %s)" % (destination.provider, detail, refused.code),
            reason_code=reason,
        )
    return ModelRouteRefused(
        "%s refused this request: HTTP %s. Check the key or pick another model."
        % (destination.provider, refused.code),
        reason_code=reason,
    )


def _host_of(url: str) -> str:
    rest = url.split("//", 1)[-1]
    return rest.split("/", 1)[0]


def _read_bounded_response(answer, limit: int) -> bytes:
    """Bound retained body bytes; socket timeout remains an I/O timeout only."""
    raw = bytearray()
    headers = getattr(answer, "headers", None)
    declared = headers.get("Content-Length") if headers is not None else None
    expected = None
    if declared is not None:
        if type(declared) is not str or not declared.isascii() or not declared.isdigit() or len(declared) > 20:
            raise ModelRouteRefused("The response length was invalid.", reason_code="response_incomplete")
        expected = int(declared)
        if expected > limit:
            raise ModelRouteRefused("The response exceeded its byte limit.", reason_code="response_too_large")
    read = getattr(answer, "read1", None)
    if not callable(read):
        read = answer.read
    try:
        while True:
            remaining = limit - len(raw)
            size = min(16 * 1024, remaining + 1)
            chunk = read(size)
            if type(chunk) is not bytes:
                raise ModelRouteRefused("The response body was not readable.", reason_code="response_incomplete")
            if len(chunk) > remaining or len(chunk) > size:
                raise ModelRouteRefused("The response exceeded its byte limit.", reason_code="response_too_large")
            if not chunk:
                if expected is not None and len(raw) != expected:
                    raise ModelRouteRefused("The response body did not complete.", reason_code="response_incomplete")
                return bytes(raw)
            raw.extend(chunk)
    except ModelRouteRefused:
        raise
    except TimeoutError:
        failure = ("The response body timed out.", "response_timeout")
    except urllib.error.URLError as error:
        failure = (("The response body timed out.", "response_timeout")
                   if isinstance(error.reason, TimeoutError)
                   else ("The response body was interrupted.", "response_incomplete"))
    except (http.client.HTTPException, OSError):
        failure = ("The response body was interrupted.", "response_incomplete")
    # Raise outside the handler: IncompleteRead.partial and provider exception
    # text must not remain in the propagated exception's cause or context.
    raise ModelRouteRefused(failure[0], reason_code=failure[1])


def _payload_from_event_stream(raw: bytes, *, require_complete: bool = False) -> dict:
    """One OpenAI-shaped payload assembled from an SSE chat stream."""
    pieces: list[str] = []
    finish = None
    metadata = {}
    complete = False
    for line in raw.decode("utf-8", errors="strict" if require_complete else "replace").splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        body = line[5:].strip()
        if require_complete and complete:
            raise ModelRouteRefused("The response stream has trailing events.", reason_code="response_incomplete")
        if body == "[DONE]":
            complete = True
            continue
        if not body:
            continue
        try:
            event = json.loads(body)
        except ValueError:
            if require_complete:
                raise ModelRouteRefused("The response stream contains an incomplete event.", reason_code="response_incomplete")
            continue
        if isinstance(event, Mapping):
            for name in ("model", "usage"):
                if name in event:
                    metadata[name] = event[name]
        choices = event.get("choices") if isinstance(event, Mapping) else None
        if not isinstance(choices, (list, tuple)) or not choices:
            continue
        first = choices[0] if isinstance(choices[0], Mapping) else {}
        delta = first.get("delta") if isinstance(first.get("delta"), Mapping) else None
        message = first.get("message") if isinstance(first.get("message"), Mapping) else None
        text = (delta or message or {}).get("content")
        if isinstance(text, str):
            pieces.append(text)
        if first.get("finish_reason"):
            finish = first["finish_reason"]
    if require_complete and (not complete or type(finish) is not str or not finish):
        raise ModelRouteRefused("The response stream did not complete.", reason_code="response_incomplete")
    return {**metadata, "choices": [{"message": {"role": "assistant", "content": "".join(pieces)}, "finish_reason": finish}]}


_LOCAL_CLI: dict = {"broker": None}


def _assistant_absent(assistant, provider):
    """What to do about an assistant that isn't here: one press for the four ArchHub brings (managed_dependencies). No
    download starts from a route: a fallback may only be trying the next model."""
    if assistant in ("claude", "codex", "gemini", "opencode"):
        return "%s is not on this PC yet. Press Get in Settings › This PC › Dependencies, or choose another model." % provider
    return "%s is not on this PC. Choose another model." % provider


def bind_local_cli_broker(broker) -> None:
    """The application names the one broker local-cli/ chats run through, and
    the assistants' versions start being read in the background at once, so
    the Settings rows never wait on a launched program."""
    _LOCAL_CLI["broker"] = broker
    if broker is not None:
        for route in _CLI_VERIFIED_VERSIONS:
            executable = broker.local_cli_executable(route)
            if executable:
                installed_cli_version(executable, wait=False)


def _local_cli_chat(destination, messages, *, timeout, before_dispatch, session=None, redaction=None):
    broker = _LOCAL_CLI["broker"]
    if broker is None:
        raise ModelRouteRefused(
            "Local assistants are not available in this process. Choose another model.",
            reason_code="provider_unavailable")
    rows = _checked_messages(messages, redaction)
    if _carries_an_image(rows):
        raise ModelRouteRefused("A local assistant chat carries text only.")
    assistant, _, model = destination.model.partition("/")
    executable = broker.local_cli_executable(assistant)
    if not executable:
        raise ModelRouteRefused(_assistant_absent(assistant, destination.provider), reason_code="provider_unavailable")
    if assistant in _CLI_FAIL_CLOSED:
        installed = installed_cli_version(executable) if executable else None
        if installed != _CLI_VERIFIED_VERSIONS[assistant]:
            raise ModelRouteRefused(
                "%s was updated; ArchHub has not verified this version yet (tested on %s, "
                "installed %s). Choose another model until it is re-verified."
                % (destination.provider, _CLI_VERIFIED_VERSIONS[assistant], installed or "unknown"),
                reason_code="unverified_version")
    if before_dispatch is not None:
        before_dispatch()
    said = broker.chat(assistant, model.strip(), rows, timeout_seconds=timeout, **({"session": session} if session else {}))
    if not said.get("ok"):
        partial = str(said.get("text") or said.get("partial") or "").strip()
        error_code = str(said.get("error_code") or "no answer")
        if said.get("error_code") == "provider_unavailable":
            raise ModelRouteRefused(_assistant_absent(assistant, destination.provider), reason_code="provider_unavailable")
        raise ModelRouteRefused(
            "%s did not answer (%s). Try again, or choose another model."
            % (destination.provider, error_code),
            reason_code="dispatch_transport_uncertain" if partial else error_code)
    return {"ok": True, "text": said["text"], "family": destination.family,
            "model": destination.model, "actual_model": model.strip() or None,
            "url": destination.url, "provider": destination.provider,
            "key_source": "not required", "usage": None, "finish_reason": "stop"}


def _local_cli_refusal_uncertain(refused: ModelRouteRefused) -> bool:
    return refused.reason_code in _LOCAL_CLI_UNCERTAIN_ERRORS


_PROVIDER_SETUP_SECONDS = ContextVar("router_provider_setup_seconds", default=None)
# Settings › Agents › Model calls per run: [calls made, cap] for the workflow run on this thread (session_files.run_document).
RUN_CALLS = ContextVar("router_run_calls", default=None)


@contextmanager
def _dispatch_budget():
    token = _PROVIDER_SETUP_SECONDS.set(0.0)
    try:
        yield
    finally:
        _PROVIDER_SETUP_SECONDS.reset(token)


def _dispatch_clock():
    return time.monotonic() - (_PROVIDER_SETUP_SECONDS.get() or 0.0)


def prewarm_default_provider():
    """Called after Studio loads; import and construct one client without loading a model."""
    from any_llm import AnyLLM
    from .settings_owner import read_router_settings
    route = resolve_model_route(read_router_settings()["default_model"])
    provider, api_base, _kwargs = _any_llm_request(route, [], 1, 0.0, 1.0)
    AnyLLM.create(provider, api_key="not-required", api_base=api_base, unified_exceptions=False)


def _remaining_timeout(deadline: float, *, cap: Optional[float] = None) -> float:
    remaining = max(0.0, deadline - _dispatch_clock())
    if cap is not None:
        remaining = min(remaining, cap)
    return remaining


def _local_catalogue_routes(
    send: Callable,
    deadline: float,
    trace: Optional[_FreeChatTrace] = None,
) -> tuple[ModelRoute, ...]:
    from . import model_catalogue  # noqa: PLC0415

    if _remaining_timeout(deadline) < 0.3:
        return ()
    started = trace.start() if trace is not None else None
    states = probe_local_runtimes()
    routes: list[ModelRoute] = []

    def load(url: str) -> object:
        budget = _remaining_timeout(deadline, cap=0.3)
        if budget <= 0:
            raise TimeoutError("local model catalogue budget exhausted")
        request = urllib.request.Request(
            url, headers={"Accept": "application/json"}, method="GET"
        )
        with send(request, timeout=budget) as answer:
            return json.loads(answer.read().decode("utf-8"))

    def chat_model_ids(
        rows: object,
        field: str,
        family: str,
        *,
        require_loaded: bool = False,
    ) -> tuple[str, ...]:
        candidates: list[tuple[int, int, int, str]] = []
        for index, row in enumerate(rows if isinstance(rows, (list, tuple)) else []):
            if not isinstance(row, Mapping) or type(row.get(field)) is not str:
                continue
            model = row[field].strip()
            text = model.casefold()
            if not model or any(marker in text for marker in _LOCAL_NON_CHAT_MODEL_MARKERS):
                continue
            kind = str(row.get("type") or row.get("model_type") or "").casefold()
            if (kind or require_loaded) and kind != "llm":
                continue  # /api/v0/models rows must say type "llm"; vlm/embeddings never chat
            state = str(row.get("state") or "").casefold()
            if require_loaded and state != "loaded":
                continue
            if _temporarily_unavailable("local", family + "/" + model):
                if trace is not None:
                    trace.add("skipped unavailable " + family + "/" + model, "session", None)
                continue
            # Chat/instruct ids are preferred; any other non-excluded loaded model still answers.
            chat_rank = 0 if any(marker in text for marker in _LOCAL_CHAT_MODEL_MARKERS) else 1
            loaded_rank = 0 if state == "loaded" else 1
            candidates.append((loaded_rank, chat_rank, index, model))
        return tuple(item[3] for item in sorted(candidates))

    # LM Studio's own /api/v0 listing: only when the local route still points at LM Studio.
    if states.get(_LOCAL_PORTS["lmstudio"]) and not _local_base_is_elsewhere():
        try:
            data = load(LM_STUDIO_V0_MODELS)
            rows = (data.get("data") if isinstance(data, Mapping) else data) or []
            for model in chat_model_ids(rows, "id", "lmstudio", require_loaded=True):
                routes.append(resolve_model_route("lmstudio/" + model))
        except Exception:
            pass
    if states.get(_LOCAL_PORTS["ollama"]):
        try:
            data = load(OLLAMA_PS)
            rows = (data.get("models") if isinstance(data, Mapping) else []) or []
            for model in chat_model_ids(rows, "name", "ollama"):
                routes.append(resolve_model_route("ollama/" + model))
        except Exception:
            pass
    if trace is not None:
        if routes:
            outcome = "found " + ",".join(route.family for route in routes)
        else:
            outcome = "none"
        trace.add("local probe", outcome, started)
    return tuple(routes)


def _http_chat_once(
    destination: ModelRoute,
    rows: Sequence,
    *,
    send: Callable,
    timeout: float,
    max_tokens: int,
    temperature: float,
    top_p: float,
    api_key: Optional[str] = None,
    free_only: bool = False,
    reasoning_effort: Optional[str] = None,
    tools: Sequence | None = None,
) -> dict:
    try:
        payload = _any_llm_chat(
            destination, rows, send=send, timeout=timeout, api_key=api_key,
            max_tokens=max_tokens, temperature=temperature, top_p=top_p, tools=tools,
            free_only=free_only, reasoning_effort=reasoning_effort,
        )
    except urllib.error.HTTPError as refused:
        raise _http_error_refusal(destination, refused) from refused
    except (TimeoutError, urllib.error.URLError) as uncertain:
        raise ModelRouteRefused(
            _OPENROUTER_FREE_EXHAUSTED_MESSAGE,
            reason_code="dispatch_timeout",
        ) from uncertain
    except (OSError, ValueError) as refused:
        raise ModelRouteRefused(
            "%s did not answer with readable JSON." % destination.provider,
            reason_code="provider_error",
        ) from refused
    text = _answer_text(destination, payload)
    tool_calls = _answer_tool_calls(destination, payload)
    if not text.strip() and not tool_calls:
        raise ModelRouteRefused("The model returned an empty answer.", reason_code="empty_answer")
    usage = payload.get("usage") if isinstance(payload, Mapping) else None
    if not isinstance(usage, Mapping):
        usage = None
    actual_model = payload.get("model") if isinstance(payload, Mapping) else None
    if free_only and usage is not None and "cost" in usage:
        cost = usage["cost"]
        if type(cost) not in (int, float) or cost != 0:
            raise ModelRouteRefused("The free-only request reported an invalid or nonzero cost.",
                reason_code="invalid_cost")
    if free_only and isinstance(actual_model, str) and actual_model and not actual_model.endswith(":free"):
        raise ModelRouteRefused("The free-only request reported a non-free actual model.",
            reason_code="invalid_cost")
    answerer_refusal = _openrouter_free_answerer_refusal(actual_model if free_only else None)
    if answerer_refusal is not None:
        raise answerer_refusal
    return {
        "ok": True,
        "text": text,
        "family": destination.family,
        "model": destination.model,
        "actual_model": actual_model,
        "url": destination.url,
        "provider": destination.provider,
        "key_source": "not required",
        "usage": usage,
        "finish_reason": None,
        "tool_calls": tool_calls,
    }


def _free_only_after_first_openrouter_failure(
    rows: Sequence,
    *,
    remaining_openrouter: Sequence[ModelRoute],
    send: Callable,
    deadline: float,
    api_key: Optional[str],
    key_source: str,
    max_tokens: int,
    temperature: float,
    top_p: float,
    reasoning_effort: Optional[str],
    trace: Optional[_FreeChatTrace] = None,
    openrouter_deadline: Optional[float] = None,
    tools: Sequence | None = None,
) -> dict:
    # One OpenRouter budget for the whole free rotation (first request included);
    # local runtimes and OpenCode keep their own windows inside the overall deadline.
    if openrouter_deadline is None:
        openrouter_deadline = deadline
    try:
        if _remaining_timeout(deadline) <= 0:
            raise _openrouter_free_exhausted_refusal()
        for attempt in remaining_openrouter:
            budget = min(
                _remaining_timeout(deadline, cap=_FREE_ROTATION_ATTEMPT_SECONDS),
                _remaining_timeout(openrouter_deadline),
            )
            if budget <= 0:
                if _remaining_timeout(deadline) <= 0:
                    raise _openrouter_free_exhausted_refusal()
                break  # OpenRouter's share is spent; the remaining free steps still run.
            started = trace.start() if trace is not None else None
            try:
                result = _http_chat_once(
                    attempt,
                    rows,
                    send=send,
                    timeout=budget,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    top_p=top_p,
                    api_key=api_key,
                    free_only=True,
                    reasoning_effort=reasoning_effort,
                    tools=tools,
                )
                result["key_source"] = key_source
                _remember_openrouter_free_answered(result.get("actual_model") or attempt.model)
                if trace is not None:
                    trace.add(attempt.model, "answered", started)
                    trace.close("answered")
                return result
            except ModelRouteRefused as refused:
                if trace is not None:
                    trace.add(attempt.model, refused.reason_code or "refused", started)
                if refused.reason_code == "free_model_unavailable":
                    _remember_unavailable("openrouter", attempt.model, trace)
                if refused.reason_code == "dispatch_timeout":
                    raise _openrouter_free_exhausted_refusal() from refused
                if _next_openrouter_free_allowed(refused):
                    continue
                raise
        if tools:
            raise _openrouter_free_exhausted_refusal()
        for local in _local_catalogue_routes(send, deadline, trace):
            # Catalogue discovery is capped at 300 ms; the chat itself is not.
            # Only already-loaded local chat models are eligible here.
            budget = _remaining_timeout(deadline, cap=_LOCAL_FREE_FALLBACK_SECONDS)
            if budget <= 0:
                break
            started = trace.start() if trace is not None else None
            step = "%s/%s" % (local.family, local.model)
            try:
                result = _http_chat_once(
                    local,
                    rows,
                    send=send,
                    timeout=budget,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    top_p=top_p,
                )
                if trace is not None:
                    trace.add(step, "answered", started)
                    trace.close("answered")
                return result
            except ModelRouteRefused as refused:
                if trace is not None:
                    trace.add(step, refused.reason_code or "refused", started)
                if refused.reason_code == "local_model_load_failed":
                    _remember_unavailable("local", step, trace)
                if refused.reason_code == "dispatch_timeout":
                    raise _openrouter_free_exhausted_refusal() from refused
                continue
        budget = _remaining_timeout(deadline, cap=_OPENCODE_FREE_FALLBACK_SECONDS)
        if budget <= 0:
            raise _openrouter_free_exhausted_refusal()
        started = trace.start() if trace is not None else None
        try:
            result = _local_cli_chat(
                resolve_model_route("local-cli/opencode"),
                rows,
                timeout=budget,
                before_dispatch=None,
            )
            if trace is not None:
                trace.add("local-cli/opencode", "answered", started)
                trace.close("answered")
            return result
        except ModelRouteRefused as refused:
            if trace is not None:
                trace.add("local-cli/opencode", refused.reason_code or "refused", started)
            if refused.reason_code == "dispatch_transport_uncertain":
                raise
            raise _openrouter_free_exhausted_refusal() from refused
        raise _openrouter_free_exhausted_refusal()
    except ModelRouteRefused as refused:
        if trace is not None:
            trace.close(refused.reason_code or "refused")
        raise


@_dispatch_budget()
def route_chat(
    route: object,
    messages: object,
    *,
    max_tokens: int = 900,
    temperature: float = 0.0,
    top_p: float = 1.0,
    timeout: float = 60.0,
    opener: Optional[Callable] = None,
    environ: Optional[Mapping[str, str]] = None,
    secrets_loader: Optional[Callable[[str], str]] = None,
    cloud_session: object = _DISCOVER,
    free_only: bool = False,
    reasoning_effort: Optional[str] = None,
    response_byte_limit: Optional[int] = None,
    before_dispatch: Optional[Callable] = None,
    tools: object = None,
    local_cli_session: Optional[Mapping[str, str]] = None,
    fallback_routes: Optional[Sequence[str]] = None,
    on_delta: Optional[Callable] = None,
    redaction: Optional[str] = None,
) -> dict:
    """Send these messages to the provider this route names, and read its answer.

    redaction (None = router.json) is the level every message is masked at before it leaves.

    local_cli_session ({cwd, effort, access}) runs a local assistant as a stand-in for a
    Claude Code session (ArchHub Switch) instead of the tools-off chat turn.

    response_byte_limit opts into bounded body reads and complete-response
    checks. It does not turn timeout into an absolute elapsed-time deadline.
    """
    counted = RUN_CALLS.get()
    if counted is not None:
        if counted[0] >= counted[1]:
            raise ModelRouteRefused("This run reached its %d model calls (Settings › Agents › Model calls per run)." % counted[1])
        counted[0] += 1
    tool_rows = _checked_tools(tools)
    tool_turn = bool(tool_rows)
    if type(free_only) is not bool:
        raise ModelRouteRefused("free_only must be true or false.")
    if before_dispatch is not None and not callable(before_dispatch):
        raise ModelRouteRefused("The request dispatch guard is invalid.")
    if on_delta is not None and not callable(on_delta):
        raise ModelRouteRefused('The stream callback is invalid.')
    free_only = free_only or _legacy_free_route(route)
    verified_openrouter_free_picks: set[str] = set()
    if response_byte_limit is not None and (
        type(response_byte_limit) is not int or not 1 <= response_byte_limit <= 1024 * 1024
    ):
        raise ModelRouteRefused("The response byte limit is invalid.")
    if free_only:
        # Refuse an incompatible route before looking up any credentials.
        destination = resolve_model_route(route)
        parts = destination.model.split("/")
        explicit_free = (
            len(parts) == 2 and all(parts)
            and not any(char.isspace() for char in destination.model)
        )
        opencode_free = False
        if destination.family == "local-cli" and destination.model.startswith("opencode/"):
            try:
                opencode_free_cli_model(destination.model)
                opencode_free = True
            except ValueError:
                opencode_free = False
        if not opencode_free and (destination.family != "openrouter" or not (
            destination.model == "openrouter/free" or explicit_free
        )):
            raise ModelRouteRefused(
                "Free-only requests require openrouter/free or a zero-priced OpenRouter chat model."
            )
        session = (
            default_cloud_session() if cloud_session is _DISCOVER else cloud_session
        )
        allowed_openrouter_pick = (
            destination.family == "openrouter"
            and explicit_free
            and _openrouter_free_pick_allowed(
                destination.model,
                session if isinstance(session, Mapping) else None,
                opener=opener,
                timeout=timeout,
                require_tools=tool_turn,
            )
        )
        if destination.family == "openrouter" and explicit_free and not allowed_openrouter_pick:
            # A catalogue miss is not a classifier: say which it was (founder saw the classifier text on gemma).
            if tool_turn and not _openrouter_free_model_blocked(destination.model):
                raise ModelRouteRefused(
                    _OPENROUTER_TOOL_CATALOGUE_MISS_MESSAGE,
                    reason_code="tool_catalogue_unavailable",
                )
            raise ModelRouteRefused(
                _OPENROUTER_NON_CHAT_FREE_MESSAGE,
                reason_code="non_chat_model",
            )
        if allowed_openrouter_pick:
            verified_openrouter_free_picks.add(destination.model)
    else:
        session = (
            default_cloud_session() if cloud_session is _DISCOVER else cloud_session
        )
        base = None
        if isinstance(session, Mapping):
            base = str(session.get("base_url") or "") or None
        destination = resolve_model_route(route, cloud_base_url=base)
    if reasoning_effort is not None and (
        type(reasoning_effort) is not str
        or reasoning_effort not in {"none", "minimal", "low", "medium", "high", "xhigh"}
        or destination.family != "openrouter"
    ):
        raise ModelRouteRefused("This reasoning effort requires a supported OpenRouter route.")
    try:
        budget_seconds = max(0.0, float(timeout))
    except (TypeError, ValueError) as refused:
        raise ModelRouteRefused("Request timeout must be numeric.", reason_code="invalid_timeout") from refused
    dispatched = False

    def before_dispatch_once():
        nonlocal dispatched
        if not dispatched:
            dispatched = True
            if before_dispatch is not None:
                before_dispatch()

    if destination.family == "local-cli":
        if not (free_only and destination.model.startswith("opencode/")):
            # No HTTP: one turn through the model broker's host process.
            try:
                return _local_cli_chat(destination, messages, timeout=timeout,
                                       before_dispatch=before_dispatch_once, session=local_cli_session,
                                       redaction=redaction)
            except ModelRouteRefused:
                if not fallback_routes:
                    raise
                # An expired sign-in or an empty answer from a local assistant falls through to the next route
                # in the list, like any other route (D-093; measured 2026-12-21: Claude CLI sign-in expired).
                return route_chat(
                    fallback_routes[0], messages, max_tokens=max_tokens, temperature=temperature, top_p=top_p,
                    timeout=timeout, opener=opener, environ=environ, secrets_loader=secrets_loader,
                    cloud_session=cloud_session, free_only=free_only, reasoning_effort=reasoning_effort,
                    response_byte_limit=response_byte_limit, tools=tools, local_cli_session=local_cli_session,
                    fallback_routes=list(fallback_routes[1:]) or None, on_delta=on_delta, redaction=redaction)
        try:
            return _local_cli_chat(destination, messages, timeout=timeout,
                                   before_dispatch=before_dispatch_once, session=local_cli_session,
                                   redaction=redaction)
        except ModelRouteRefused:
            if dispatched:
                raise
            destination = resolve_model_route("openrouter/free")
    rows = _checked_messages(messages, redaction)
    if destination.url == GOOGLE_CHAT:
        # Gemini 3 refuses replayed tool calls without a thought signature; history from other hosts has none, so use Google's documented bypass value.
        for row in rows:
            for call in row.get("tool_calls") or ():
                call.setdefault("extra_content", {"google": {"thought_signature": "skip_thought_signature_validator"}})
    api_key = None
    key_source = "not required"
    family_keys: dict[str, tuple[Optional[str], str]] = {}

    def _key_for(target: ModelRoute) -> tuple[Optional[str], str]:
        if not target.needs_key:
            return None, "not required"
        cached = family_keys.get(target.family)
        if cached is not None:
            return cached
        resolved = discover_key(
            target.family,
            environ=environ,
            secrets_loader=secrets_loader,
            cloud_session=session if isinstance(session, Mapping) else None,
        )
        family_keys[target.family] = resolved
        return resolved

    if fallback_routes is None and destination.needs_key:
        api_key, key_source = _key_for(destination)
    trace = _FreeChatTrace(free_only and destination.family == "openrouter", environ=environ)
    send = urllib.request.urlopen if opener is None else opener
    attempts = _openrouter_free_attempts(
        destination, free_only, environ, send=send,
        session=session if isinstance(session, Mapping) else None,
        trace=trace,
        allowed_models=tuple(verified_openrouter_free_picks),
        require_tools=tool_turn,
        timeout=timeout,
    )
    if fallback_routes is not None:
        if type(fallback_routes) is not list or len(fallback_routes) > 8:
            raise ModelRouteRefused('Configured fallbacks must be a list of at most eight routes.')
        raw_attempts = tuple(resolve_model_route(item) for item in [route, *fallback_routes])
        if free_only and any(not _is_openrouter_free_route(item) for item in raw_attempts):
            raise ModelRouteRefused('Configured fallbacks must all be free models.')
        attempts = tuple(item for item in raw_attempts if not _temporarily_unavailable(item.family, item.model))
        if not attempts:
            raise ModelRouteRefused(
                'All configured routes are temporarily rate-limited.',
                reason_code='provider_rate_limited',
            )
    if free_only and destination.family == "openrouter" and tool_turn and not attempts:
        trace.close("free_model_exhausted")
        raise _openrouter_free_exhausted_refusal()
    before_dispatch_once()
    deadline = _dispatch_clock() + budget_seconds
    openrouter_deadline = min(deadline, _dispatch_clock() + _OPENROUTER_FREE_TOTAL_SECONDS)
    for index, attempt in enumerate(attempts):
        attempt_timeout = (
            _remaining_timeout(openrouter_deadline)
            if free_only and attempt.family == "openrouter"
            else _remaining_timeout(deadline)
        )
        if attempt_timeout <= 0 and free_only and attempt.family == "openrouter":
            trace.close("free_model_exhausted")
            raise _openrouter_free_exhausted_refusal()
        attempt_started = trace.start()
        try:
            api_key, key_source = _key_for(attempt)
            payload = _any_llm_chat(
                attempt, rows, send=send, timeout=attempt_timeout, api_key=api_key,
                max_tokens=max_tokens, temperature=temperature, top_p=top_p, tools=tool_rows,
                free_only=free_only, reasoning_effort=reasoning_effort,
                byte_limit=response_byte_limit, on_delta=on_delta,
            )
        except ModelRouteRefused as refused:
            trace.add(attempt.model, refused.reason_code or "refused", attempt_started)
            if refused.reason_code == "free_model_unavailable":
                _remember_unavailable("openrouter", attempt.model, trace)
            elif refused.reason_code == "provider_rate_limited":
                _remember_unavailable(attempt.family, attempt.model, trace)
            if fallback_routes is not None and index + 1 < len(attempts) and refused.reason_code in {
                "provider_rate_limited", "free_model_unavailable", "provider_timeout"
            }:
                continue
            raise
        except urllib.error.HTTPError as refused:
            refused_status = refused.code
            failure = _http_error_refusal(attempt, refused)
            trace.add(attempt.model, failure.reason_code or "refused", attempt_started)
            if failure.reason_code == "free_model_unavailable":
                _remember_unavailable("openrouter", attempt.model, trace)
            elif refused_status == 429 or failure.reason_code == "provider_rate_limited":
                retry_after = _retry_after_seconds(getattr(refused, "headers", None))
                _remember_unavailable(attempt.family, attempt.model, trace, cooldown_seconds=retry_after)
            if fallback_routes is None and free_only and attempt.family == "openrouter" and _next_openrouter_free_allowed(failure):
                try:
                    return _free_only_after_first_openrouter_failure(
                        rows,
                        remaining_openrouter=attempts[index + 1:],
                        send=send,
                        deadline=deadline,
                        openrouter_deadline=openrouter_deadline,
                        api_key=api_key,
                        key_source=key_source,
                        max_tokens=max_tokens,
                        temperature=temperature,
                        top_p=top_p,
                        reasoning_effort=reasoning_effort,
                        trace=trace,
                        tools=tool_rows,
                    )
                except ModelRouteRefused as fallback_refused:
                    raise fallback_refused from refused
            if (fallback_routes is not None and index + 1 < len(attempts) and
                    (refused_status in {400, 404, 429, 502, 503, 504} or
                     failure.reason_code in {"provider_rate_limited", "free_model_unavailable", "provider_timeout"})):
                continue
            if free_only and attempt.family == "openrouter" and _next_openrouter_free_allowed(failure):
                continue
            raise failure from refused
        except (urllib.error.URLError, OSError) as unreachable:
            timed_out = isinstance(unreachable, TimeoutError) or isinstance(
                getattr(unreachable, "reason", None), TimeoutError)
            trace.add(attempt.model, "dispatch_timeout" if timed_out else "dispatch_transport_uncertain", attempt_started)
            if fallback_routes is not None and index + 1 < len(attempts) and timed_out:
                continue
            if free_only and attempt.family == "openrouter" and timed_out:
                trace.close("free_model_exhausted")
                raise _openrouter_free_exhausted_refusal() from unreachable
            if response_byte_limit is not None:
                raise ModelRouteRefused("The provider request did not return a response.",
                    reason_code="dispatch_timeout" if timed_out else "dispatch_transport_uncertain") from unreachable
            raise ModelRouteRefused(
                "%s is not answering at %s. Start it, or pick another model."
                % (attempt.provider, _host_of(attempt.url))
            ) from unreachable
        except ValueError as unreadable:
            if response_byte_limit is not None:
                raise ModelRouteRefused("The response was not complete JSON.", reason_code="response_incomplete") from unreadable
            failure = ModelRouteRefused(
                "%s did not answer with JSON." % attempt.provider,
                reason_code="provider_error",
            )
            trace.add(attempt.model, failure.reason_code or "refused", attempt_started)
            if fallback_routes is None and free_only and attempt.family == "openrouter" and _next_openrouter_free_allowed(failure):
                try:
                    return _free_only_after_first_openrouter_failure(
                        rows,
                        remaining_openrouter=attempts[index + 1:],
                        send=send,
                        deadline=deadline,
                        openrouter_deadline=openrouter_deadline,
                        api_key=api_key,
                        key_source=key_source,
                        max_tokens=max_tokens,
                        temperature=temperature,
                        top_p=top_p,
                        reasoning_effort=reasoning_effort,
                        trace=trace,
                        tools=tool_rows,
                    )
                except ModelRouteRefused as fallback_refused:
                    raise fallback_refused from unreadable
            if index + 1 < len(attempts) and _next_openrouter_free_allowed(failure):
                continue
            raise failure from unreadable
        choices = payload.get("choices") if isinstance(payload, Mapping) else None
        first = choices[0] if isinstance(choices, (list, tuple)) and choices else None
        if response_byte_limit is not None and (
            not isinstance(first, Mapping) or type(first.get("finish_reason")) is not str or not first["finish_reason"]
        ):
            raise ModelRouteRefused("The response has no completion marker.", reason_code="response_incomplete")
        message = first.get("message") if isinstance(first, Mapping) else None
        if (isinstance(message, Mapping) and not message.get("content")
                and first.get("finish_reason") == "length"):
            raise ModelRouteRefused(
                "The model used its output budget before returning an answer.",
                reason_code="output_truncated")
        try:
            text = _answer_text(attempt, payload)
            tool_calls = _answer_tool_calls(attempt, payload)
            if not text.strip() and not tool_calls:
                raise ModelRouteRefused("The model returned an empty answer.", reason_code="empty_answer")
        except ModelRouteRefused as refused:
            trace.add(attempt.model, refused.reason_code or "refused", attempt_started)
            if refused.reason_code == "free_model_unavailable":
                _remember_unavailable("openrouter", attempt.model, trace)
            elif refused.reason_code == "provider_rate_limited":
                _remember_unavailable(attempt.family, attempt.model, trace)
            if fallback_routes is not None and index + 1 < len(attempts) and refused.reason_code in {
                "provider_rate_limited", "free_model_unavailable", "provider_timeout"
            }:
                continue
            if fallback_routes is None and free_only and attempt.family == "openrouter" and _next_openrouter_free_allowed(refused):
                try:
                    return _free_only_after_first_openrouter_failure(
                        rows,
                        remaining_openrouter=attempts[index + 1:],
                        send=send,
                        deadline=deadline,
                        openrouter_deadline=openrouter_deadline,
                        api_key=api_key,
                        key_source=key_source,
                        max_tokens=max_tokens,
                        temperature=temperature,
                        top_p=top_p,
                        reasoning_effort=reasoning_effort,
                        trace=trace,
                        tools=tool_rows,
                    )
                except ModelRouteRefused as fallback_refused:
                    raise fallback_refused from refused
            if index + 1 < len(attempts) and _next_openrouter_free_allowed(refused):
                continue
            raise
        usage = payload.get("usage") if isinstance(payload, Mapping) else None
        if not isinstance(usage, Mapping):
            usage = None
        if free_only and usage is not None and "cost" in usage:
            cost = usage["cost"]
            # Strict type plus equality rejects booleans, NaN and infinities too.
            if type(cost) not in (int, float) or cost != 0:
                raise ModelRouteRefused("The free-only request reported an invalid or nonzero cost.",
                    reason_code="invalid_cost")
        actual_model = payload.get("model") if isinstance(payload, Mapping) else None
        answerer_refusal = _openrouter_free_answerer_refusal(actual_model if free_only else None)
        if answerer_refusal is not None:
            trace.add(attempt.model, answerer_refusal.reason_code or "refused", attempt_started)
            if fallback_routes is None and attempt.family == "openrouter" and _next_openrouter_free_allowed(answerer_refusal):
                return _free_only_after_first_openrouter_failure(
                    rows,
                    remaining_openrouter=attempts[index + 1:],
                    send=send,
                    deadline=deadline,
                    openrouter_deadline=openrouter_deadline,
                    api_key=api_key,
                    key_source=key_source,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    top_p=top_p,
                    reasoning_effort=reasoning_effort,
                    trace=trace,
                    tools=tool_rows,
                )
            raise answerer_refusal
        if (
            free_only
            and isinstance(actual_model, str)
            and actual_model
            and actual_model not in verified_openrouter_free_picks
            and not _openrouter_free_pick_allowed(
                actual_model,
                session if isinstance(session, Mapping) else None,
                require_tools=tool_turn,
            )
            and not (
                actual_model == attempt.model
                and attempt.model in verified_openrouter_free_picks
            )
        ):
            raise ModelRouteRefused("The free-only request reported a non-free actual model.",
                reason_code="invalid_cost")
        if free_only and attempt.family == "openrouter":
            _remember_openrouter_free_answered(actual_model or attempt.model)
        trace.add(attempt.model, "answered", attempt_started)
        trace.close("answered")
        return {
            "ok": True,
            "text": text,
            "tool_calls": tool_calls,
            "family": attempt.family,
            "model": attempt.model,
            "actual_model": actual_model,
            "url": attempt.url,
            "provider": attempt.provider,
            "key_source": key_source,
            "usage": usage,
            "finish_reason": first.get("finish_reason") if isinstance(first, Mapping) else None,
        }
    raise ModelRouteRefused("%s did not return an answer." % destination.provider)


__all__ = [
    "resolve",
    "CLOUD_CHAT_PATH",
    "LM_STUDIO_CHAT",
    "ModelRoute",
    "ModelRouteRefused",
    "ProviderCredentialError",
    "OLLAMA_CHAT",
    "OLLAMA_PS",
    "OPENROUTER_CHAT",
    "ANTHROPIC_MESSAGES",
    "default_cloud_session",
    "composer_readiness",
    "default_composer_route",
    "discover_key",
    "founder_secrets_key",
    "list_social_credentials",
    "provider_catalogue",
    "provider_rows",
    "resolve_model_route",
    "route_chat",
    "save_provider_key",
]


def protected_credential_entry(name: str) -> str:
    """One named entry from the app OS store, then its protected legacy file.

    No environment, credential alias, obfuscated bytes or metadata breadcrumb.
    """
    if type(name) is not str or not name:
        raise ProviderCredentialError("secure_store_unavailable")
    with _CREDENTIAL_LOCK:
        store = _application_secrets_store()
        path = Path(store.SECRETS_FILE)
        if path.name != "secrets.dat" or path.parent != Path(store.APP_DIR):
            raise ProviderCredentialError("secure_store_invalid")
        try:
            value = store.load_credential(name)
        except Exception:
            raise ProviderCredentialError("secure_store_unavailable") from None
        if value is None:
            raw = _credential_file_bytes(path)
            value = _protected_credential_entries(store, raw).get(name)
    if type(value) is not str or not value:
        raise ProviderCredentialError("secure_store_unavailable")
    return value


_LINKEDIN_APP_ENTRY = "linkedin-app"
_LINKEDIN_APP_FORMAT = "archhub-linkedin-app-1"


def save_linkedin_app(body, *, before_replace=None):
    """The founder's LinkedIn developer app (client id and secret), typed in Settings.

    Same protected protocol as save_provider_key. The secret is never returned.
    """
    if before_replace is not None and not callable(before_replace):
        raise TypeError("before_replace must be callable")
    if type(body) is not dict or set(body) != {"client_id", "client_secret"}:
        raise ProviderCredentialError("invalid_credential")
    client_id, secret = body["client_id"], body["client_secret"]
    if (type(client_id) is not str or not 6 <= len(client_id) <= 64
            or not (client_id.isascii() and client_id.isalnum())
            or type(secret) is not str or not 8 <= len(secret) <= 256
            or any(not 33 <= ord(char) <= 126 for char in secret)):
        raise ProviderCredentialError("invalid_credential")
    value = json.dumps({"format": _LINKEDIN_APP_FORMAT, "client_id": client_id, "client_secret": secret},
                       separators=(",", ":"), sort_keys=True, ensure_ascii=True)

    def put(entries):
        held = entries.get(_LINKEDIN_APP_ENTRY)
        if held is not None and _linkedin_app_record(held) is None:
            raise ProviderCredentialError("social_entry_collision")
        entries[_LINKEDIN_APP_ENTRY] = value
        return True

    _mutate_credential(_LINKEDIN_APP_ENTRY, put, before_replace=before_replace)
    return {"ok": True, "state": "saved", "client_id": client_id, "source": "secrets store"}


def _linkedin_app_record(value):
    try:
        record = json.loads(value, object_pairs_hook=_credential_pairs)
    except Exception:
        return None
    if (type(record) is not dict or set(record) != {"format", "client_id", "client_secret"}
            or record["format"] != _LINKEDIN_APP_FORMAT or any(type(item) is not str for item in record.values())):
        return None
    return record


def linkedin_app():
    """(client_id, client_secret) of the saved LinkedIn app, or ProviderCredentialError."""
    try:
        record = _linkedin_app_record(protected_credential_entry(_LINKEDIN_APP_ENTRY))
    except ProviderCredentialError:
        record = None
    if record is None:
        raise ProviderCredentialError("linkedin_app_missing")
    return record["client_id"], record["client_secret"]


def linkedin_app_status():
    """Non-secret saved-app status for Settings."""
    try:
        record = _linkedin_app_record(protected_credential_entry(_LINKEDIN_APP_ENTRY))
    except ProviderCredentialError:
        record = None
    if record is None:
        return {"state": "missing"}
    return {"state": "saved", "client_id": record["client_id"], "source": "secrets store"}


_SOCIAL_CREDENTIAL_FORMAT = "archhub-social-credential-1"          # operator-declared account
_SOCIAL_VERIFIED_FORMAT = "archhub-social-credential-2"            # carries its account_binding
_SOCIAL_BINDINGS = ("provider-verified", "operator-declared")
_SOCIAL_ENTRY_PREFIX = "social-"


def _social_account_id_valid(provider, account_id):
    from .social_connectors import _GRAPH_ID, _LINKEDIN_PERSON, _META_USER
    return type(account_id) is str and bool(
        (provider == "linkedin" and _LINKEDIN_PERSON.fullmatch(account_id))
        or (provider == "meta" and (_GRAPH_ID.fullmatch(account_id) or _META_USER.fullmatch(account_id)))
        or (provider in ("whatsapp", "x") and re.fullmatch(r"[0-9]{1,32}", account_id))
        or (provider == "tiktok" and re.fullmatch(r"[A-Za-z0-9._-]{1,256}", account_id)))


def _social_display_name_valid(value):
    return type(value) is str and 1 <= len(value) <= 256 and not any(ord(c) < 32 for c in value)


def _social_record(value):
    """The social account record held in one protected value, or None if it is not one.

    Format 1 (provider, account_id, token) is an operator-declared account. Format 2
    adds account_binding, written when the provider itself named the account, so the
    binding travels with the token it describes. The result always has account_binding.
    """
    try:
        record = json.loads(value, object_pairs_hook=_credential_pairs)
    except Exception:
        return None
    if type(record) is not dict or any(type(item) is not str for item in record.values()):
        return None
    if record.get("format") == _SOCIAL_CREDENTIAL_FORMAT and set(record) == {"format", "provider", "account_id", "token"}:
        return {**record, "account_binding": "operator-declared"}
    if (record.get("format") == _SOCIAL_VERIFIED_FORMAT
            and set(record) in ({"format", "provider", "account_id", "token", "account_binding"},
                                {"format", "provider", "account_id", "token", "account_binding", "display_name"})
            and record["account_binding"] in _SOCIAL_BINDINGS
            and ("display_name" not in record or _social_display_name_valid(record["display_name"]))):
        return record
    return None


def save_social_credential(body, *, before_replace=None, verified=False, account=True):
    """Enroll one social account record in the protected store.

    The physical protocol is save_provider_key's: the app's Windows OS store
    with a names-only index, or the existing protected-file fallback, under the
    credential mutex. The owner's before_replace recheck precedes mutation and
    the saved value is confirmed afterwards. Nothing here asks the provider. With
    verified=False the account id is the operator's declaration and the record is
    format 1 (operator-declared). verified=True is passed only by the LinkedIn
    sign-in, whose account id LinkedIn itself returned (/v2/userinfo sub); that
    record is format 2 and stores account_binding "provider-verified" beside the
    token, so custody (social_custody.social_account_binding) and every later read
    report the same binding. A name already holding a non-social credential is
    refused, and an existing record is replaced only for the same provider account
    (token rotation); a declared rotation of a verified account is recorded as
    declared. Only the credential and its existing names index change.
    """
    from .social_connectors import _VAULT_ENTRY

    if before_replace is not None and not callable(before_replace):
        raise TypeError("before_replace must be callable")
    if (type(body) is not dict or set(body) not in (
            {"vault_entry", "provider", "account_id", "token"},
            {"vault_entry", "provider", "account_id", "token", "display_name"})
            or ("display_name" in body and (verified is not True
                or not _social_display_name_valid(body["display_name"])))):
        raise ProviderCredentialError("invalid_social_credential")
    name, provider, account_id, token = body["vault_entry"], body["provider"], body["account_id"], body["token"]
    account_ok = _social_account_id_valid(provider, account_id)
    if (type(name) is not str or not name.startswith(_SOCIAL_ENTRY_PREFIX) or not _VAULT_ENTRY.fullmatch(name)
            or type(provider) is not str or provider not in ("linkedin", "meta", "whatsapp", "x", "tiktok")
            or type(account_id) is not str
            or not account_ok
            or type(token) is not str or not 1 <= len(token) <= 16384
            or any(not 33 <= ord(char) <= 126 for char in token)
            or "://" in token or token.lower().startswith("inline:")):
        raise ProviderCredentialError("invalid_social_credential")
    binding = "provider-verified" if verified is True else "operator-declared"
    record = {"format": _SOCIAL_CREDENTIAL_FORMAT, "provider": provider, "account_id": account_id, "token": token}
    if verified is True:
        record = {**record, "format": _SOCIAL_VERIFIED_FORMAT, "account_binding": binding}
        if "display_name" in body:
            record["display_name"] = body["display_name"]
    value = json.dumps(record, separators=(",", ":"), sort_keys=True, ensure_ascii=True)
    def put(entries):
        if name in entries:
            existing = _social_record(entries[name])
            if existing is None:
                raise ProviderCredentialError("social_entry_collision")
            if (existing["provider"], existing["account_id"]) != (provider, account_id):
                raise ProviderCredentialError("social_account_changed")
        entries[name] = value
        return True

    _mutate_credential(name, put, before_replace=before_replace)
    if account:
        _follow_account("put", name, record)
    return {"ok": True, "vault_entry": name, "provider": provider, "account_id": account_id,
            # provider-verified only when the provider itself named this account
            # (social_linkedin_signin: /v2/userinfo sub); it is the stored record's binding.
            "account_binding": binding,
            "state": "enrolled", "source": "secrets store"}


def revoke_social_credential(body, *, before_replace=None, account=True):
    """Remove one operator-declared social account record from local protected custody.

    Local removal only: the provider token is not revoked at LinkedIn or Meta and
    nothing is sent anywhere, so the result always reports
    provider_token_revoked False. The request names the exact provider account;
    a stored record for another account, or a name holding a non-social value,
    is refused. A missing entry is an idempotent no-op: no rewrite and no owner
    callback. The same protected mutation protocol as saves preserves every
    other entry, and the owner's callback rechecks admission before replacement.
    """
    from .social_connectors import _VAULT_ENTRY

    if before_replace is not None and not callable(before_replace):
        raise TypeError("before_replace must be callable")
    if type(body) is not dict or set(body) != {"vault_entry", "provider", "account_id"}:
        raise ProviderCredentialError("invalid_social_revocation")
    name, provider, account_id = body["vault_entry"], body["provider"], body["account_id"]
    account_ok = _social_account_id_valid(provider, account_id)
    if (type(name) is not str or not name.startswith(_SOCIAL_ENTRY_PREFIX) or not _VAULT_ENTRY.fullmatch(name)
            or type(provider) is not str or provider not in ("linkedin", "meta", "whatsapp", "x", "tiktok")
            or type(account_id) is not str
            or not account_ok):
        raise ProviderCredentialError("invalid_social_revocation")

    def remove(entries):
        if name not in entries:
            return False
        existing = _social_record(entries[name])
        if existing is None:
            raise ProviderCredentialError("social_entry_collision")
        if (existing["provider"], existing["account_id"]) != (provider, account_id):
            raise ProviderCredentialError("social_account_changed")
        entries.pop(name)
        return True

    removed = _mutate_credential(name, remove, before_replace=before_replace,
                                        not_admitted="removal_not_admitted", unconfirmed="removal_unconfirmed")
    if account:
        _follow_account("delete", name)
    return {"ok": True, "vault_entry": name, "provider": provider, "account_id": account_id,
            "state": "removed" if removed else "absent", "provider_token_revoked": False,
            "source": "secrets store"}


def _follow_account(action, name, record=None):
    """D-051: a local connection change follows the ArchHub account (secrets.dat is its cache).

    Best effort: an unreached account is retried by account_sync.pull_and_restore at the next sign-in.
    account=False is passed only by that restore, which is itself applying the account.
    """
    try:
        from . import account_sync
        path = "connections/" + name + ".json"
        if action == "put":
            account_sync.put(path, account_sync.canonical(record))
        else:
            account_sync.delete(path)
    except Exception as missed:
        _LOG.warning("connection change not yet on the ArchHub account (%s); retried at sign-in", type(missed).__name__)


def list_social_credentials():
    """Project named OS accounts and legacy protected social identities; never tokens."""
    store = _application_secrets_store()
    issues = []
    entries = {}
    try:
        store.archive_legacy_credentials()
        raw = _credential_file_bytes(Path(store.SECRETS_FILE))
        entries = _protected_credential_entries(store, raw)
    except Exception:
        issues.append({"item": "secrets.dat", "message": "secrets.dat could not be read or archived; existing bytes preserved."})
    try:
        names = set(store.credential_names()) | set(entries)
    except Exception:
        names = set(entries)
        issues.append({"item": "known_providers", "message": "known_providers index could not be read."})
    items, stored_items = [], []
    for name in sorted(names):
        if (name.startswith("archhub-account-session:")
                or name in ("archhub-host-bridge", "linkedin-app", "meta-app")):
            continue
        try:
            value = store.load_credential(name)
            if value is None:
                value = entries.get(name)
            if not isinstance(value, str) or not value:
                raise ValueError
            if not name.startswith(_SOCIAL_ENTRY_PREFIX):
                stored_items.append({"vault_entry": name, "display_name": name,
                                     "provider": name, "account_id": name, "disconnectable": False})
                continue
            record = _social_record(value)
            if record is None:
                raise ValueError
        except Exception:
            issues.append({"item": name, "message": name + " could not be read. Refresh Connections."})
            continue
        items.append({
            "provider": record["provider"], "account_id": record["account_id"],
            "vault_entry": name, "account_binding": record["account_binding"],
            **({"display_name": record["display_name"]} if "display_name" in record else {}),
            # Existing graph references remain stable; Windows protects both backends.
            "vault_reference": "dpapi://ArchHub/" + name,
        })
    items.sort(key=lambda item: (item["provider"], item["vault_entry"], item["account_id"]))
    return {"ok": True, "items": items, "stored_items": stored_items,
            "issues": issues, "source": "secrets store"}
