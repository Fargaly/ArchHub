"""The one decision in ArchHub: every agent's tool call and every Approve/Deny.

Each agent's pre-tool hook runs ``hook_decision.py --vendor <name>`` with the event on
stdin (OpenCode's plugin calls the same file). For a tool call ``decide()`` returns:

    verdict   allow | organize | ask | refuse
    action    read | write | shell | delete | publish | send | screen | other
    rules     Cedar forbid ids or Settings mode ids that matched (refuse / ask)
    notes     plain-language guidance for organize / ask
    findings  [{kind: secret|pii|trace, rule, where}]  (values never included)
    scanners  {secrets, pii, policy, trace}: ok | skipped | unavailable | failed
    mode      the run mode from Settings

Policy is Cedar (POLICY below, any forbid wins). Secrets: Betterleaks. PII:
Presidio. Trace rules: the Invariant lethal-trifecta and loop rules over this session's
recent calls, in LlamaFirewall's trace shape (ALLOW / BLOCK). Governance organizes,
never obstructs (F1/F4/A1): only a forbid refuses; a missing scanner never refuses.

Settings parameters (settings/permissions.json, the Settings > Hooks page):
    runMode  Ask first | Accept edits | Plan only   (Claude Code default/acceptEdits/plan,
             Codex untrusted/on-request/read-only)
    tools    {tool name or glob: Off | Ask | Allowed}  (Paperclip MCP gateway; a forbid wins)
Accept edits (the default) adds no prompt: today's behaviour. Ask first asks before a delete,
publish or send, and before any change outside his folders. Plan only refuses every change.
Routine work (read, write, shell, other) in his own folders never prompts (F1/A14).

An Approve/Deny is the same call with ``{"approval": kind, "decision": ...}``: decide()
checks the word and the run mode, then the kind's owner applies the effect (APPROVALS).
An "ask" verdict is one pending card in that same path (settings/ask-approvals.json,
listed with the other approvals). Approve releases the held action once. Deny refuses it.

Adapted from DeepSeek Harness 8bd07339 (MIT, (c) 2026 DeepSeek).
Approval outcomes are approved, denied, expired or withdrawn. Each approval keeps
the asked record and the decided record. Run modes stay as they are.
"""
from __future__ import annotations

import time

_STARTED = time.monotonic()  # the late answer counts from here, the first line this process runs

import base64
import builtins
import contextlib
import contextvars
from datetime import datetime
import fnmatch
import functools
import itertools
import hashlib
import hmac
import importlib.util
import json
import logging
import os
import re
import secrets
import shlex
import sqlite3
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

if not globals().get('__package__'):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = 'nodelang'
from nodelang.hidden_children import install as _hide_children
_hide_children()  # only under a console-less parent (Bun's pythonw): keyring->platform's `cmd /c ver` stays hidden
from nodelang.user_paths import state_directory
from nodelang.path_identity import _remote, canonical_path

# The app runs windowless (pythonw); a console child would flash a window on the founder's screen.
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

HERE = Path(__file__).resolve().parent


def _rule_files() -> list:
    """Name, time and size of the files that hold the rules."""
    found = []
    for folder in (HERE, HERE / "data"):
        try:
            with os.scandir(folder) as entries:
                found += [(entry.path, held.st_mtime_ns, held.st_size) for entry in entries
                          if entry.name.endswith((".py", ".txt")) for held in [entry.stat()]]
        except OSError:
            found.append((str(folder), 0, 0))
    return sorted(found)


_LOADED_RULES = _rule_files()  # what this process runs; the running app answers nothing once the disk differs


_TURN = threading.local()  # the decision this thread is making, and whether the running app is the one making it
_TURNS = itertools.count(1)


@contextlib.contextmanager
def _one_decision(warm=False):
    before = getattr(_TURN, "now", None)
    _TURN.now = (before[0] if before else next(_TURNS), warm or bool(before and before[1]))
    try:
        yield
    finally:
        _TURN.now = before


def _turn():
    """A key for an answer remembered within one decision only; outside a decision nothing is remembered."""
    now = getattr(_TURN, "now", None)
    return now[0] if now else object()


def _warm() -> bool:
    """The running app is answering: its environment is not the asking agent's."""
    now = getattr(_TURN, "now", None)
    return bool(now and now[1])
# Scans carry no own timeout: each agent's hook entry has its visible "timeout" setting.
# The Cedar perimeter, kept as policy text (any forbid wins; every statement has an @id).
POLICY = r'''
// ArchHub hook perimeter (Cedar). Everything is permitted; a forbid names real harm only.
// Founder rules F1/F4/A1: governance organizes, never obstructs routine work.
// Facts in `context` come from hook_decision.py (Betterleaks, Presidio, trace rules).

// Every statement carries an @id; Cedar names them policy0..N in this order.
@id("baseline-permit")
permit (principal, action, resource);

// A secret or client data going public (push, publish, send, upload).
@id("secret-going-public")
forbid (principal, action in [Action::"publish", Action::"send"], resource)
when { context.secret };

@id("client-data-going-public")
forbid (principal, action in [Action::"publish", Action::"send"], resource)
when { context.client_data };

// Deleting client or personal files, a workspace root, or his files outside his registered workspaces.
// Any other delete of his files is his Approve card (founder-data-delete), never a refusal.
@id("delete-founder-data")
forbid (principal, action, resource)
when { context.founder_data };

// Driving the founder's screen (mouse, keyboard, apps) while he works.
@id("use-founder-screen")
forbid (principal, action == Action::"screen", resource);

// Lethal trifecta (Invariant rule, LlamaFirewall trace): private data read, untrusted
// content read, and now an outbound send in the same session.
@id("lethal-trifecta")
forbid (principal, action in [Action::"publish", Action::"send"], resource)
when { context.trifecta };

// S0 (F20): LiteLLM is banned; PyPI litellm 1.82.7 and 1.82.8 (March 2026) shipped a
// credential stealer. Refused for an install command or a dependency-file entry.
@id("banned-package")
forbid (principal, action, resource)
when { context.banned_package };
'''
VENDORS = ("claude-code", "codex", "gemini-cli", "antigravity", "opencode", "goose")
_ALIAS = {"claude": "claude-code", "gemini": "gemini-cli"}

_READ = re.compile(r"^(read|glob|grep|ls|list|view|read_file|read_many_files|search_file_content|"
                   r"notebookread|webfetch|websearch|web_fetch|google_web_search)$", re.I)
# Remote reads stay reads, so Ask first does not hold them. Effect tools leave the
# machine (the answer goes back to the remote agent), so client data forbids them.
_REMOTE_READS = frozenset({
    "hosts.status", "hosts.state", "release.status", "revit.sessions", "connector.rows", "office.read",
    "outlook.inbox", "dropbox.list", "list_sessions", "open_session",
    "read_messages", "workshop.read",
})
_LEAVES = re.compile(r"^(host\.exec|connector\.call|canvas\.run)$", re.I)
_WRITE = re.compile(r"^(write|edit|multiedit|notebookedit|apply_patch|write_file|replace|patch)$", re.I)
_SHELL = re.compile(r"^(bash|powershell|shell|exec_command|run_shell_command|local_shell)$", re.I)
_UNTRUSTED = re.compile(r"(webfetch|websearch|web_fetch|web_search|fetch|browse|navigate|get_page_text|"
                        r"read_page|watch_video|read_image|inbox|get_message|get_thread|slack_read|search_threads)", re.I)
# ArchHub's own tools carry their class and untrusted mark in integrations.py (D-076); these patterns cover other
# vendors' tools and any spelling of ours integrations.py cannot resolve (archhub-agent-watch_video).
# Every publisher is a send, build publishers included: no exception skips the sharing decision or the secret scan
# (effects judge 712a6a8b959c #2, design owner).
_SEND_TOOL = re.compile(r"(send|post_message|publish|upload|share|create_draft|deploy|create_comment|"
                        r"reply|notion-create|notion-update|create_pages|tweet|categorize|forward(?![._]draft)|"
                        r"schedule_?message|scheduled_message|invite)", re.I)
# The keys a call names its people in; an address there that is not his reaches someone outside his account.
_RECIPIENT_KEYS = ("to", "cc", "bcc", "recipient", "recipients", "attendee", "attendees", "invitees", "participants",
                   "guests", "emails", "email")
_SCREEN_TOOL = re.compile(r"computer-use__(?!screenshot$|zoom$|cursor_position$|list_granted_applications$)", re.I)
# git's global options before its subcommand: -C dir, -c k=v, --git-dir x, --no-pager, -P, --git-dir=x, ...
_GIT_GLOBALS = (r"(?:\s+(?:-[Cc]\s+\S+|--(?:git-dir|work-tree|namespace|config-env|super-prefix)\s+\S+|"
                r"-{1,2}[A-Za-z][\w-]*(?:=\S+)?))*")
_PUBLISH_CMD = re.compile(
    r"\bgit" + _GIT_GLOBALS + r"\s+push\b|\bgh\s+(pr|issue|release|gist|repo)\s+(create|edit|comment|upload)\b|"
    r"\bgh\s+api\b.*-X\s*(POST|PUT|PATCH)|\bnpm\s+publish\b|\btwine\s+upload\b|\bcargo\s+publish\b|"
    r"\bcurl\b.*\s(-d|--data\S*|-F|--form|-T|--upload-file|-X\s*(POST|PUT|PATCH))\b|"
    r"\bInvoke-(WebRequest|RestMethod)\b.*-(Method\s+(Post|Put|Patch)|Body|InFile)\b|\bscp\b", re.I)
# A shell line publishes only when a command it RUNS publishes: heredoc and here-string bodies, and quoted
# sentences, are data (a script, a test, a grep pattern), never commands. `bash -c "..."` runs its string.
_HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?^\s*\2\s*$", re.S | re.M)
_HERESTRING = re.compile(r"@(['\"])\r?\n.*?^\1@", re.S | re.M)
_INNER_SHELL = re.compile(r"\b(?:bash|sh|zsh|cmd|pwsh|powershell)(?:\.exe)?\s+(?:-c|/c|-Command)\s+"
                          r"(\"(?:\\.|[^\"\\])*\"|'[^']*')", re.I)
_QUOTED = re.compile(r"\"((?:\\.|[^\"\\])*)\"|'([^']*)'")
_PUBLISH_AT = re.compile(r"^(?:\$\w+\s*=\s*)?(?:(?:sudo|env|time|command|&)\s+)?(?:\w+=\S*\s+)*(?:"
                         + _PUBLISH_CMD.pattern + ")", re.I)
_GITHUB = re.compile(r"github\.com[:/]+([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", re.I)


def _commands(command: str) -> list:
    """The commands a shell line runs, in order."""
    text = _HERESTRING.sub("''", _HEREDOC.sub("", command))
    inner = [match.group(1)[1:-1] for match in _INNER_SHELL.finditer(text)]
    # A quoted word (a path, a remote) stays; a quoted path with spaces is its file name; a quoted sentence is data.
    def _unquote(match):
        body = next(g for g in match.groups() if g is not None)
        if re.fullmatch(r"[^\s;&|()<>`$]*", body):
            return body
        path = re.fullmatch(r"[^;&|()<>`$\n]*[\\/]([^\s\\/;&|()<>`$]+)", body)
        return path.group(1) if path else "''"
    text = _QUOTED.sub(_unquote, text)
    parts = [part.strip() for part in re.split(r"&&|\|\||[;&|\n()]", text)]
    return [part for part in parts if part] + [part for body in inner for part in _commands(body)]


# An unquoted `cmd /c` runs the rest of its line: it is dropped so the program it runs is the one named.
_PROGRAM = re.compile(r"^(?:cmd(?:\.exe)?\s+/[ck]\s+)?((?:\$\w+\s*=\s*)?(?:(?:sudo|env|time|command|&)\s+)?"
                      r"(?:\w+=\S*\s+)*)(\S+)", re.I)


def _program(part: str) -> str:
    """One command with its program named plainly: C:/tools/flyctl.exe deploy -> flyctl deploy."""
    match = _PROGRAM.match(part)
    if not match:
        return part
    name = re.split(r"[\\/]", match.group(2).strip("\"'"))[-1]
    name = name.rstrip(". ") or name  # Windows drops trailing dots: git.exe. runs git.exe
    name = re.sub(r"\.(exe|cmd|bat|ps1|com)$", "", name, flags=re.I)
    return match.group(1) + name + part[match.end():]


def _publishes(command: str) -> list:
    """The commands in this line that push, publish, post or upload."""
    return [part for part in _commands(command) if _PUBLISH_AT.match(_program(part)) and not _dry_run(
        _program_name(_split(_program(part))[0]), [word.lower() for word in _split(_program(part))[1:]])]


def _repo_visibility(owner: str, repo: str) -> str:
    """GitHub's own answer (PUBLIC, PRIVATE, INTERNAL) for one repository; "" when it cannot be read."""
    try:
        seen = subprocess.run(["gh", "repo", "view", owner + "/" + repo, "--json", "visibility", "--jq", ".visibility"],
                              capture_output=True, text=True, creationflags=_NO_WINDOW)  # bounded by the hook entry's own timeout (line 60)
    except (OSError, subprocess.SubprocessError):
        return ""
    return seen.stdout.strip().upper() if seen.returncode == 0 else ""


def _cd_target(target: str, folder: str) -> str:
    """The folder a `cd` moves to; a Git Bash path (/c/Users/...) is the Windows drive path it names."""
    target = re.sub(r"^/([a-zA-Z])(?=/|$)", r"\1:", target.strip("\"'")) if os.name == "nt" else target.strip("\"'")
    return target if Path(target).is_absolute() else str(Path(folder or ".") / target)


def _github_login() -> str:
    """The GitHub account gh is signed in as on this PC (his account); "" when it cannot be read."""
    return _github_login_in(_turn())


@functools.lru_cache(maxsize=8)
def _github_login_in(turn) -> str:
    try:
        seen = subprocess.run(["gh", "api", "user", "--jq", ".login"], capture_output=True, text=True,
                              creationflags=_NO_WINDOW)  # bounded by the hook entry's own timeout (line 60)
    except (OSError, subprocess.SubprocessError):
        return ""
    return seen.stdout.strip() if seen.returncode == 0 else ""


def _registered_repo(folder: str) -> bool:
    """The repository at folder (a worktree counts by its main checkout) lies in one of his registered workspaces."""
    common = _git(folder, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not common or not _git(folder, "remote", "get-url", "origin"):
        return False
    checkout = Path(common).parent
    if _PRIVATE_PATH.search(str(checkout)) or _personal(checkout):
        return False  # personal repositories are judged by GitHub's answer, never waved through
    return any(
        _same_tree(checkout, root) for root in _registered_workspaces(os.environ))


def _private_pushes(command: str, cwd: str) -> bool:
    # gh and git answer from the caller's environment and config: the running app leaves this to the hook
    return not _warm() and _private_pushes_in(command, cwd, _turn())


@functools.lru_cache(maxsize=32)  # one decision asks up to three times; GitHub is read once
def _private_pushes_in(command: str, cwd: str, turn) -> bool:
    """True when every publishing command in this line is a git push to a repository of his own: one his signed-in
    GitHub account owns (F1/A14: pushing our own repo is routine work), or a private one. Anything else, or a
    remote that cannot be read, keeps the card."""
    published, folder = _publishes(command), cwd
    if not published:
        return False
    # Every command the tokeniser finds publishing (nested shells, variables and substitutions included) is a plain git
    # push the checks below read; any other publish keeps the card.
    for body in _reads(command):
        for argv in _resolve(_lines(body)):
            head = next((w for w in argv if not re.fullmatch(r"\w+=.*|sudo|env|time|command|&", w)), "")
            if _runs(argv, cwd, 1, _publish_leaf) and _program_name(head) != "git":
                return False
    for part in _commands(command):
        moved = re.match(r"^(?:cd|Set-Location|pushd)\s+(?:/d\s+)?(\S+)$", part, re.I)
        if moved:
            folder = _cd_target(moved.group(1), folder)
        if part not in published:
            continue
        push = re.match(r"^git(" + _GIT_GLOBALS + r")\s+push\b(.*)$", part)
        if not push:
            return False
        here = Path((re.findall(r"-C\s+(\S+)", push.group(1)) or [folder])[-1] or ".")
        while not here.exists() and here.parent != here:  # a removed worktree: its repository is the nearest folder left
            here = here.parent
        here = str(here)
        words = [w for w in push.group(2).split() if not w.startswith("-") and not re.fullmatch(r"\d?>&?\d?|\S*>\S*", w)]
        flags = [w.lower() for w in push.group(2).split() if w.startswith("-")]
        # A force push, a mirror or a deleted remote branch rewrites what others have: it keeps the card.
        if (any(f in ("-f", "-d", "--force", "--mirror", "--delete", "--prune") or f.startswith("--force")
                or re.fullmatch(r"-[a-z]*[fd][a-z]*", f) for f in flags) or any(w.startswith(("+", ":")) for w in words[1:])):
            return False
        remote = words[0] if words else "origin"
        if remote == "origin" and _registered_repo(here):
            continue  # his own origin of a repository in his registered workspace: routine (founder 2026-12-03)
        url = remote if "/" in remote or ":" in remote else _git(here, "remote", "get-url", remote)
        repo = _GITHUB.search(url)
        if not repo:
            return False
        login = _github_login()
        if not (login and repo.group(1).casefold() == login.casefold()) \
                and _repo_visibility(repo.group(1), repo.group(2)) != "PRIVATE":
            return False
    return True


_private_pushes.cache_clear = _private_pushes_in.cache_clear
_github_login.cache_clear = _github_login_in.cache_clear


_DELETE_CMD = re.compile(
    r"(^|[\s;&|(])(rm|del|erase|rmdir|rd|Remove-Item|ri)\b|\bgit\s+clean\s+-\S*f|"
    r"\bgit\s+reset\s+--hard\b|\bshutil\.rmtree\b|\bformat\s+[a-z]:|"
    r"\[(?:System\.)?IO\.(?:Directory|File)\]::Delete\b", re.I)
# A Python `del` drops a name. It is not a shell verb and not a path.
_PY_DEL_STMT = re.compile(
    r"(?im)(?<![\w.\\/])del[ \t]+(?:\([^)\n;]*\)|[A-Za-z_][\w]*(?:[ \t]*\.[ \t]*[A-Za-z_][\w]*"
    r"|[ \t]*\[[^\]\n;]*\])*(?:[ \t]*,[ \t]*[A-Za-z_][\w]*(?:[ \t]*\.[ \t]*[A-Za-z_][\w]*"
    r"|[ \t]*\[[^\]\n;]*\])*)*)[ \t]*(?=[#;]|$)")
_FILE_REMOVAL_CALL = re.compile(
    r"(?ix)(?:\bos\s*\.\s*(?:remove|unlink|removedirs|rmdir)\s*\("
    r"|\bshutil\s*\.\s*rmtree\s*\("
    r"|(?:pathlib\s*\.\s*)?Path\s*\([^)\n;]*[/\\][^)\n;]*\)\s*\.unlink\s*\()")
_PY_REMOVAL_PATH = re.compile(
    r"(?ix)(?:os\s*\.\s*(?:remove|unlink|removedirs|rmdir)|shutil\s*\.\s*rmtree)"
    r"\s*\(\s*r?(?P<q>['\"])(?P<path>.*?)(?P=q)"
    r"|(?:pathlib\s*\.\s*)?Path\s*\(\s*r?(?P<q2>['\"])(?P<path2>.*?)(?P=q2)\s*\)\s*\.unlink\s*\(")
_PRIVATE_PATH = re.compile(r"(20\.CLIENTS|60\.PERSONAL|62\.LIFE-AREAS)", re.I)
# A personal area is any folder named NN.PERSONAL (Workspace Standard area names), judged on the path itself so an
# unreadable workspace registry never lifts the protection (fail safe).
_PERSONAL_AREA = re.compile(r"\d{2}\.PERSONAL", re.I)
_PROFILE_NAME = re.compile(r"_CORE_PROFILE", re.I)  # the Revit isolate profile whose PlotandPublish logs rotate


def _personal(path) -> bool:
    return any(_PERSONAL_AREA.fullmatch(part) for part in Path(path).parts)


def _personal_roots(environment) -> list:
    """His registered workspaces (Settings > This PC) that are personal areas."""
    return [root for root in _registered_workspaces(environment) if _personal(root)]
# 60.PERSONAL is his identity and branding. Client project folders (20.CLIENTS)
# and other people's records stay the data that must not go public.
_OTHERS_PATH = re.compile(r"(20\.CLIENTS|62\.LIFE-AREAS)", re.I)
# S0 (F20): LiteLLM is banned. PyPI litellm 1.82.7 and 1.82.8 (March 2026) shipped a
# credential stealer; no agent installs or declares it, by any route.
BANNED_PACKAGES = re.compile(r"(?<![\w.-])litellm(?![\w.-])", re.I)
_INSTALL_CMD = re.compile(r"\b(pip3?|uv|poetry|pipx|pdm|conda|mamba|rye|hatch)\b[^\n;&|]*\b(install|add|sync)\b", re.I)
_DEPENDENCY_FILE = re.compile(r"(requirements[^/\\]*\.(txt|in)|pyproject\.toml|setup\.(py|cfg)|Pipfile(\.lock)?|"
                              r"[^/\\]*\.lock|pylock[^/\\]*\.toml|environment\.ya?ml)$", re.I)
BANNED_REASON = ("LiteLLM is banned (PyPI litellm 1.82.7 and 1.82.8, March 2026, carried a credential stealer); "
                 "route models through nodelang/model_router.py instead")
# House mail (founder, 2026-10-14): agents do not drive Outlook COM. The Email draft
# node fills the Dear, / Thank you and best regards, skeleton. Sending stays his ask.
# R193: specs and reports cost less as text; the read still runs (organize, never obstruct).
PDF_TEXT_NOTE = ("For a spec or report PDF, call ArchHub's pdf_extract_text instead: it returns the page text and "
                 "caches it in app state, far cheaper than page images. Keep this read for drawings.")
RAW_OUTLOOK_REASON = (
    "Use the Email draft node (it fills his signature template); sending only when he asks.")
_HTMLBODY_SET = re.compile(r"(?i)(?:\.|\b)HTMLBody\s*=")
_MAIL_BODY_SET = re.compile(r"(?i)\.Body\s*=")
_MAIL_SEND = re.compile(r"(?i)\.Send\b")
_OUTLOOK_COM = re.compile(
    r"(?i)(win32com|outlook\s*\.\s*application|comobject\s+outlook|mailitem|\bolMail\b)")
_DRAFT_NODE_CALL = re.compile(
    r"(?i)\b(library\.draft_email|outlook\.reply_draft|outlook\.forward_draft)\b")
_DRAFT_NODES = ("library.draft_email", "outlook.reply_draft", "outlook.forward_draft")
# Connector actions that only create a draft in his mailbox; "draft" in a name is not enough (send_draft sends).
_DRAFT_ONLY_ACTIONS = frozenset(_DRAFT_NODES + ("outlook_reply_draft", "outlook_forward_draft", "draft_email"))


def _founder_roots(environment):
    home = Path(environment.get("USERPROFILE") or environment.get("HOME") or Path.home())
    local = Path(environment.get("LOCALAPPDATA") or home / "AppData" / "Local")
    return [home / "00.ARCHUB", home / ".archhub", home / ".claude", home / ".codex", home / "Documents",
            home / "Desktop", local / "ArchHub-Test", local / "ArchHub", Path("G:/My Drive"), *_personal_roots(environment)]


def _personal_area_root(path) -> bool:
    """The path is itself a personal area folder (its own name is NN.PERSONAL): never an empty shell to sweep."""
    return bool(_PERSONAL_AREA.fullmatch(Path(path).name))


def _drive_root(path) -> bool:
    """A drive or share root (a drive letter or a UNC share alone): never judged by what a scan of it can see."""
    path = Path(path)
    return bool(path.anchor) and path == Path(path.anchor)


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


# The envelope of a send: where it goes, not what it carries (Gmail and Purview DLP scan content, not the envelope).
_DESTINATION_FIELDS = frozenset({"to", "cc", "bcc", "chat_id"})


def _content_strings(value):
    """Every string in the call except the exact destination values of the call itself: its own top-level to/cc/bcc
    or chat_id holding a string or a list of strings. A field so named inside the content is content and is scanned
    (effects judge 712a6a8b959c #3)."""
    if not isinstance(value, dict):
        yield from _strings(value)
        return
    for key, item in value.items():
        if str(key).lower() in _DESTINATION_FIELDS and (
                isinstance(item, str) or isinstance(item, list) and all(isinstance(x, str) for x in item)):
            continue
        yield from _strings(item)


def normalize(payload: dict, vendor: str) -> dict:
    """Every vendor's pre-tool payload to {session, tool, input, cwd}."""
    tool = payload.get("tool_name") or payload.get("tool") or payload.get("toolName") or ""
    data = payload.get("tool_input")
    if data is None:
        data = payload.get("args", payload.get("toolArgs", payload.get("input", {})))
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            data = {"value": data}
    return {"vendor": vendor, "session": str(payload.get("agent_id") or payload.get("session_id") or payload.get("sessionId") or ""),
            "tool": str(tool), "input": data if isinstance(data, dict) else {"value": data},
            "cwd": str(payload.get("cwd") or os.getcwd())}


_DEST_KEYS = ("page_id", "page_url", "url", "parent", "parent_id", "database_id",
              "target", "to", "recipient", "channel", "file_id")
_EMAIL_ADDR = re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.I)


def _call_parts(data) -> list:
    """The call data and the action arguments it carries: "arguments" (agent tools) and "args" (the connector.call
    node, a mapping or its JSON text). Every send/public check reads all of them."""
    if not isinstance(data, dict):
        return []
    parts = [data]
    for key in ("arguments", "args"):
        held = data.get(key)
        if isinstance(held, str):
            try:
                held = json.loads(held)
            except ValueError:
                held = None
        if isinstance(held, dict):
            parts.append(held)
    return parts


def _destination_blob(data) -> str:
    parts = []
    for held in _call_parts(data):
        for key in _DEST_KEYS:
            if isinstance(held.get(key), str):
                parts.append(held[key])
    return "\n".join(parts)


def _public_target(data) -> bool:
    """A published page or an explicit public share. His notion.so page is still his."""
    for part in _call_parts(data):
        if part.get("public") is True:
            return True
        for key in ("visibility", "permission", "permissions", "access", "share"):
            held = part.get(key)
            if isinstance(held, str) and re.search(r"\b(public|anyone)\b", held, re.I):
                return True
    blob = _destination_blob(data)
    if re.search(r"notion\.site\b", blob, re.I):
        return True
    return bool(re.search(r"https?://(?!(?:www\.)?notion\.so(?:/|$))", blob, re.I))


# A draft name that also sends, publishes, shares or destroys is not draft-only (publish_draft, send_draft, delete_draft).
_NOT_DRAFT = re.compile(r"send|submit|publish|post|share|upload|deploy|tweet|delete|remove|discard|trash|approve|release")


def draft_only(name) -> bool:
    """A call that only makes a draft in his own mailbox (reply, forward or new draft) and sends nothing.
    Founder: a draft never asks. Sending, publishing or deleting a draft still does."""
    text = str(name or "").casefold()
    return "draft" in text and not _NOT_DRAFT.search(text)


def _sends_anyway(data) -> bool:
    """A public target, or a send/submit/publish switch, in the call or its connector arguments."""
    if _public_target(data):
        return True
    for held in _call_parts(data):
        if any(held.get(flag) not in (None, False, "", 0, "false", "no")
                                       for flag in ("send", "submit", "publish")):
            return True
    return False


def _draft_action(tool: str, data) -> str:
    """The action a call runs: the tool itself, or connector.call's data["action"] (the only engine that dispatches it;
    host.exec runs its code whatever an action field says)."""
    if tool.casefold() == "connector.call" and isinstance(data, dict):
        return str(data.get("action") or "")
    return tool


def _draft_call(tool: str, data) -> bool:
    """A draft-only action that sends nothing and targets nothing public."""
    return draft_only(_draft_action(tool, data)) and not _sends_anyway(data if isinstance(data, dict) else {})


# A17 (documentation is automatic) and founder 2026-12-01 ("agent work never lands as approval"): cells in a workbook
# in his own folders. A share or a workbook outside his folders still asks.
# A Notion row is not exempt: an id says nothing about who can see the destination (a shared database or a public page
# exposes the row), and the connector carries no metadata that proves the destination private, so it asks (fail closed).
# Each action's exact arguments and the one that names its target: any other key (a share, a second target) asks.
_DOC_ACTIONS = {"excel_write_cells": ("path", {"path", "cells", "retry_count", "retry_seconds", "shared", "grant"})}

# Open item (Codex release review 2026-12-09, 20 blockers): the routine exemptions added after build 0b5c1c3 - known
# dry runs, the release standing yes, agent-sandbox deletes, measuring commands and workbook documentation - each still
# let code run or data leave without a card. Off by default, so each asks as in 0b5c1c3; turned on again per item
# once its blockers are fixed and reviewed.
ROUTINE_EXEMPTIONS = False
# Open item (train 2): following cd/pushd to judge a relative script where it runs (979c3a09, 34e6e275) is off; each
# command is judged in the hook's cwd, as in build 0b5c1c3.
CD_FOLLOWING = False
# Open item (train 2, Codex release review 396231c50639): classifying declared tools by their integrations registry
# class (D-076) made some calls writes that are traced, and their paths resolved, before the policy decides. Off: a
# declared tool classifies as in build 0b5c1c3 (its own guard still holds it); only model-bound content is a send.
REGISTRY_CLASSES = False
# Declared ArchHub tools labelled "read" whose engine sends the content (a transcript, an image, video frames) to a
# model route that may be remote: the label never makes them a read (Codex release review cf31411ef3d0).
_MODEL_BOUND = frozenset(("meeting.minutes", "read_image", "watch_video"))

# Judge an MCP operation, not its server name ("share" in SharePoint is not a share).
# Codex Apps also spell the connector and operation in one leaf, e.g. microsoft_sharepoint_get_profile.
_CONNECTOR_READ = re.compile(r"(?:^|[_.-])(?:get|list|read|search|show|find|view|retrieve|describe|fetch|query|"
                             r"count|lookup)(?:$|[_.-])", re.I)
_CONNECTOR_EFFECT = re.compile(r"(?:^|[_.-])(?:write|create|update|edit|set|delete|remove|move|copy|restore|"
                               r"send|post|publish|upload|share|invite|reply|forward|deploy|execute|run|"
                               r"append|patch|replace|submit|pay|purchase)(?:$|[_.-])", re.I)


def _connector_read(tool: str) -> bool:
    if not tool.casefold().startswith("mcp__"):
        return False
    leaf = tool.rsplit("__", 1)[-1]
    read = (_CONNECTOR_READ.search(leaf) if tool.casefold().startswith("mcp__codex_apps__")
            else _CONNECTOR_READ.match(leaf))
    # A read/send combination and model-bound readers retain their existing effect decision.
    return bool(read and not _CONNECTOR_EFFECT.search(leaf)
                and not any(leaf.casefold().endswith(name) for name in _MODEL_BOUND))


def documentation_write(name, arguments, environment=None) -> bool:
    """A documentation write that stays in his own workspaces: routine, never a card (like a draft)."""
    if not ROUTINE_EXEMPTIONS:
        return False
    from .native_workshop_profile import SERVER_NAME
    name = str(name or "").casefold()
    if "__" in name and not name.startswith("mcp__%s__" % SERVER_NAME.casefold()):
        return False  # only ArchHub's own server: a third-party server's tool writes elsewhere
    action = name.split("__")[-1]
    held = arguments if isinstance(arguments, dict) else {}
    key, allowed = _DOC_ACTIONS.get(action, ("", set()))
    target = held.get(key)
    if (not key or set(held) - allowed or not isinstance(target, str) or held.get("shared") not in (None, False)
            or held.get("grant") not in (None, {})):  # a file grant could widen the write past the judged path
        return False
    # The workbook-path resolve that judged this before the decision is removed (admission 84e076a2c751 sweep): no
    # documentation write is exempt by its resolved path, so it is judged as the installed build judged it.
    return False


def _documentation_call(tool: str, data, environment=None) -> bool:
    """The call as ArchHub's own commands carry it: connector.call to archhub.commands (connector, action, arguments
    only), the command guard's {connector, arguments}, or the tool's own arguments. Any other key fails closed."""
    held = data if isinstance(data, dict) else {}
    if tool.casefold() == "connector.call":
        if held.get("connector") != "archhub.commands" or set(held) - {"connector", "action", "arguments"}:
            return False
        return documentation_write(held.get("action"), held.get("arguments"), environment)
    if "connector" in held or "arguments" in held:
        if held.get("connector", "archhub.commands") != "archhub.commands" or set(held) - {"connector", "arguments"}:
            return False
        return documentation_write(tool, held.get("arguments"), environment)
    return documentation_write(tool, held, environment)


_PHONE = re.compile(r"(?<![\w.])\+?\d[\d\s().-]{6,}\d(?![\w.])")
_HANDLE = re.compile(r"(?<![\w.@])@[A-Za-z0-9_.]{2,}")


def _outside_recipient(value, handles: bool = True) -> bool:
    """A recipient outside his account, in any shape (Codex review 4 #3): an address, a link, a phone number or an
    external handle, in a string, a list or nested fields. An agent name (B6) is his own session."""
    for text in _strings(value):
        if _EMAIL_ADDR.search(text) or re.search(r"https?://", text, re.I) or _PHONE.search(text):
            return True
        if handles and _HANDLE.search(text):
            return True
    return False


def _host_target_local(event, data, program) -> bool:
    """The host call's effect stays on his PC (design owner, Codex effects judge c5b633f161a4): it was asked on this PC
    (not claimed through the cloud relay from another machine), its program is one with a local broker (every host
    broker answers on 127.0.0.1 from this PC's session files), and the engine it dispatches is not itself a send, share
    or upload (excel.share_workbook). Only a typed host verb qualifies: free code (C#, Python, MAXScript) can write or
    send anywhere, so a script always keeps the sharing check (design owner, Codex effects judge 712a6a8b959c: fail
    closed), and a verb argument naming a network share or a URL leaves his PC."""
    if str(event.get("session") or "") == "archhub-remote-relay":
        return False
    from .host_brokers import HOST_EFFECT_PROGRAMS  # noqa: PLC0415 - a host write only
    if _program_key(program) not in HOST_EFFECT_PROGRAMS:
        return False
    if next(_code_items(data), None) is not None:
        return False
    if any(_OFF_PC_TARGET.match(text.strip()) for text in _strings(data)):
        return False
    engine = str(data.get("engine") or data.get("name") or "") if isinstance(data, dict) else ""
    return not (engine and _SEND_TOOL.search(engine.rsplit(".", 1)[-1]))


_OFF_PC_TARGET = re.compile(r"(?:\\\\|//|[a-z][a-z0-9+.-]*://)", re.I)  # a UNC share or a URL


_HOST_TOOL = re.compile(r"(revit|acad|autocad|max|rhino|blender|excel|word|outlook|bluebeam)", re.I)
_SESSION_WRITES = ("write", "delete", "publish", "send", "shell")


def session_file(event) -> tuple[str, dict, dict]:
    """(session file path, its task row, the agent's declaration) for this call's agent; ("", {}, {}) when none.

    The agent's session id (the hook payload's) -> its Workshop declaration -> its task -> the task's session file.
    """
    native = str(event.get("session") or "")
    if not native:
        return "", {}, {}
    from .workshop_mailbox import application_history
    try:
        with application_history(read_only=True) as history:
            # Archived rows too: a native session id names one agent session, live or not. Only that one row is read:
            # the full declaration list rebuilds every row and asks each one's process whether it is alive (thousands
            # on his machine), which no part of this decision needs (B3p).
            found = history._db.execute(
                # instr first: rows without the id are never parsed as JSON. No index: an older build refuses a
                # store holding a schema object it does not know.
                "SELECT record FROM workshop_declarations WHERE CASE WHEN instr(record,?) THEN "
                "json_extract(record,'$.native_session_id')=? OR json_extract(record,'$.session')=? END "
                "ORDER BY root LIMIT 1", (json.dumps(native)[1:-1], native, native)).fetchone() \
                if history._db.execute("SELECT 1 FROM sqlite_master WHERE name='workshop_declarations'").fetchone() \
                else None
            row = json.loads(found[0]) if found else None
            if row:
                from .workshop_tasks import _declared_id, rows
            held = next(iter(rows(history, row.get("work") or _declared_id(row["session"]), settle=False)), None) if row else None
    except sqlite3.Error:
        logging.getLogger(__name__).debug("Session policy database unavailable", exc_info=True)
        raise
    except (OSError, ValueError, KeyError, IndexError) as unreadable:
        logging.getLogger(__name__).debug("No session file for %s: %s", native, unreadable)
        return "", {}, {}
    return str((held or {}).get("session_path") or ""), held or {}, row or {}


# An in-app run (session_files._dispatch_node) names the session document it runs in, so connector.call, host.exec
# and the canvas Approve card decide with that session's and project's run mode (D-056).
RUN_DOCUMENT = contextvars.ContextVar("archhub_run_document", default=None)
# Set only around the native command manager's decision; payload hints are never copied here.
_HOST_DISPATCH = contextvars.ContextVar("archhub_host_dispatch", default=None)
# The verified caller of a canvas run (canvas_tools.canvas_run): {'key': '<agent label>|<MCP connection key>', 'label':
# 'agent:<client name>'}. None is the app's own Canvas Run. The key is the card's asker (dedupe and grouping); the label
# is only what the card shows.
RUN_ASKER = contextvars.ContextVar("archhub_run_asker", default=None)
_AGENT_IDENTITY = re.compile(r"(?i)\s*agent(?::|\s*$)")


def session_document(event) -> tuple[dict | None, str]:
    """(the session file this call belongs to, the asking agent's label); (None, "") when none. Read once per event."""
    if "_session_document" in event:
        return event["_session_document"]
    running = RUN_DOCUMENT.get()
    if isinstance(running, dict):
        found = (running, "")
    else:
        event["_session_file"] = session_file(event)
        path, _task, row = event["_session_file"]
        try:
            document = None
            if path:  # one validated JSON file; engines=False keeps the canvas engines out of a hook
                from .session_files import read_document
                document = read_document(path, engines=False)
        except (OSError, ValueError, KeyError, IndexError) as unreadable:
            logging.getLogger(__name__).debug("No session values for %s: %s", path, unreadable)
            document = None
        found = (document, str(row.get("display_name") or row.get("agent") or "") if row else "")
    event["_session_document"] = found
    return found


def session_values(event) -> tuple[dict, str]:
    """The Session node values of the session file this call's agent works in, and that agent's label.
    ({}, "") when the call belongs to no session file."""
    document, agent = session_document(event)
    if document is None:
        return {}, ""
    node = next((n for n in (document or {}).get("nodes", []) if n.get("type") == "thing.session" and n.get("fixed")), None)
    return dict((node or {}).get("params") or {}), agent


def session_refusal(event, action) -> str:
    """The Session card's Tools and Read only, enforced: why this call is refused in its session, or ""."""
    tool, data = event["tool"], event["input"] if isinstance(event["input"], dict) else {}
    target = str(data.get("host") or data.get("connector") or "")
    if action == "read" and not _HOST_TOOL.search(tool + " " + target):
        return ""  # plain reads stay as fast as before: no session lookup
    values, agent = session_values(event)
    if not values:
        return ""
    for program in values.get("tools_off") or []:
        token = str(program).casefold()
        if token and (token in tool.casefold() or token == target.casefold()):
            return "%s is off for this session (Session card > Tools)." % program
    if agent and agent in (values.get("read_only_agents") or []) and action in _SESSION_WRITES:
        return "%s is read only in this session (Inspector > Session)." % agent
    return ""


def _own_workspace(tool: str, data) -> bool:
    """His Notion, his Drive, his mailbox drafts, his Workshop. Not a public send.

    A Workshop message that names a folder is not the file leaving his account.
    """
    name = tool.casefold()
    if "categorize" in name or name == "senduserfile":  # SendUserFile hands a file to him, the user
        return True
    connector = str(data.get("connector") or "").casefold() if isinstance(data, dict) else ""
    # His own agents and sessions talking to each other (Workshop, Session Link, the desktop app's session messages,
    # SendMessage) stay in his account: only a person outside it or the public is a real edge.
    local_message = (name == "sendmessage" or name in {"collaboration.send_message", "collaboration.followup_task"}
                     or bool(re.fullmatch(r"mcp__(?:ccd_session(?:_mgmt)?|archhub_agent_coordination|session[-_]link)__"
                                          r"(?:send|send_message|reply|followup)", name)))
    if local_message and isinstance(data, dict):
        recipient = data.get("recipient") or data.get("target") or data.get("to")
        # His agents are named by their session (B6, @codex): a handle here is an agent, not a person outside.
        return not _outside_recipient(recipient, handles=False) and not _public_target(data)
    if "workshop" in name or "session_link" in name or connector == "workshop":
        return not _public_target(data)
    # A tool merely named send (mcp__mail__send) is not his Workshop: only the identified adapters above are
    # (Codex review 4 #3).
    if _draft_call(tool, data):
        return True
    if re.search(r"google[-_]?drive|gdrive", name) or re.search(r"(?:^|[._])drive(?:[._]|$)", name):
        if re.search(r"share|permission|publish", name) or _public_target(data):
            return False
        return True
    if "notion" in name:
        return not _public_target(data)
    return False


def _untrusted_content(tool: str) -> bool:
    """Outside web and mail. Fetching his Notion page is not untrusted web content."""
    name = tool.casefold()
    if "notion" in name and re.search(r"fetch|read|get|search|query", name):
        return False
    from .integrations import untrusted
    return bool(_UNTRUSTED.search(tool)) or untrusted(tool)


def _leaves_his_account(action: str, tool: str, data, cwd: str = "") -> bool:
    """Public web, a public repo, a public post, or a recipient outside his account.
    A git push to his own private repository stays in his account (spec 9.6: permissions at real edges)."""
    if action not in ("publish", "send") or _own_workspace(tool, data):
        return False
    command = str(data.get("command") or data.get("cmd") or "") if isinstance(data, dict) else ""
    return not (_SHELL.match(tool) and command and _private_pushes(command, cwd))


def _draft_node_tool(tool: str) -> bool:
    name = tool.casefold()
    return any(node in name for node in _DRAFT_NODES)


def _outlook_mail_mutation(command: str) -> bool:
    """A shell/COM/script write of a MailItem body, or a send through Outlook."""
    if not _OUTLOOK_COM.search(command):
        return False
    return bool(_HTMLBODY_SET.search(command) or _MAIL_BODY_SET.search(command) or _MAIL_SEND.search(command))


def _raw_outlook_mail(tool: str, command: str) -> bool:
    """True when this call writes Outlook mail outside the Email draft node."""
    if _draft_node_tool(tool) or not command:
        return False
    if _DRAFT_NODE_CALL.search(command) and not _outlook_mail_mutation(command):
        return False
    return _outlook_mail_mutation(command)


# Workspace Standard: a governed folder's root holds README.md, REGISTER.md and named results only; work
# goes in its _WIP/. Founder 2026-11-25: "ليه مفيش حاجة تجبر الايجنتس يشتغلوا مظبوط" (why does nothing
# force the agents to work correctly). Every agent ArchHub hooks gets this rule, not only Claude.
_RESULT_NAME = re.compile(r"^[A-Za-z0-9]+(?:-[A-Za-z0-9]+){3,}-\d{3}-\d{4}-\d{2}-\d{2}\.[A-Za-z0-9]+$")


def _names(text) -> list:
    return [part.strip() for part in str(text).split(",") if part.strip()]


def loose_root_file(tool: str, target: str, params=None) -> str:
    """The folder to use instead when this write would leave a new loose file at a governed root, else ""."""
    if not target or not _WRITE.match(tool):
        return ""
    path = Path(target)
    if not path.is_absolute() or path.exists():
        return ""  # editing an existing file is never a new loose file
    params = params or WORKSPACE_RULES["loose-root-file"]["params"]
    root, name = path.parent, path.name
    if (root / "README.md").is_file() and (root / "REGISTER.md").is_file():
        if name.casefold() in {n.casefold() for n in _names(params["rootFiles"])} or _RESULT_NAME.match(name):
            return ""
        return str(root / "_WIP")
    if ((root / ".git").exists() and (root / "AGENTS.md").is_file()
            and any(fnmatch.fnmatch(name.casefold(), pattern.casefold()) for pattern in _names(params["scratchInSourceRoot"]))):
        return str(root / "_WIP")  # a source checkout's root: scratch scripts and logs never land there
    return ""


def classify(event: dict, environment) -> tuple[str, dict]:
    tool, data = event["tool"], event["input"]
    text = "\n".join(_strings(data))
    command = str(data.get("command") or data.get("cmd") or "") if isinstance(data, dict) else ""
    if isinstance(data.get("command"), list):
        command = " ".join(map(str, data["command"]))
    target = str(data.get("file_path") or data.get("path") or data.get("filePath") or "") if isinstance(data, dict) else ""
    banned = bool((_INSTALL_CMD.search(command) and BANNED_PACKAGES.search(command))
                  or (_DEPENDENCY_FILE.search(target) and BANNED_PACKAGES.search(text))
                  or (tool.lower() == "apply_patch" and re.search(r"(requirements|pyproject|\.lock)", text, re.I)
                      and re.search(r"^\+.*" + BANNED_PACKAGES.pattern, text, re.I | re.M)))
    facts = {"banned_package": banned, "text": text, "command": command,
             "untrusted": _untrusted_content(tool),
             "private": bool(_PRIVATE_PATH.search(text)),
             "others": bool(_OTHERS_PATH.search(text)),
             "raw_outlook": _raw_outlook_mail(tool, command),
             "pdf_read": bool(re.fullmatch(r"(?i)read|read_file|view", tool) and target.lower().endswith(".pdf")),
             "target": target}
    if _SCREEN_TOOL.search(tool):
        return "screen", facts
    if _HOST_MODEL.search(tool) and _host_call_kind(event, "other") == "host-model read":
        return "read", facts
    if _SHELL.match(tool):
        if _publishes(command) or (command and _publish_text(command, event.get("cwd") or "")):
            return "publish", facts
        # bash -c "rm x" and find -delete carry their verb where _deletes_files does not look
        if _deletes_files(command) or (_WRAPPED_HINT.search(command) and _line_deletes(_HEREDOC.sub(" ", command))):
            return "delete", facts
        # sls reads (Select-String) only in PowerShell; under another shell it is the Serverless Framework
        if _workspace_read_commands(command) and (re.search(r"(?i)powershell|pwsh", tool) or not any(
                part.split()[:1] == ["sls"] for part in _commands(command))):
            return "read", facts
        return "shell", facts
    if _WRITE.match(tool):
        return "write", facts
    if _public_post(event):
        return "publish", facts  # outbound before any scan or forbid (Codex review B3 #7): client data or a secret refuses
    if _connector_read(tool):
        return "read", facts
    if _LEAVES.match(tool) or _SEND_TOOL.search(tool):
        return "send", facts
    if (tool in _REMOTE_READS or _READ.match(tool)
            or tool.lower().endswith(("_read", "_list", "_search", "_get", "ping", "info"))):
        return "read", facts
    if any(_EMAIL_ADDR.search(value) for part in _call_parts(data) for key in _RECIPIENT_KEYS
           for value in _strings(part.get(key))):
        return "send", facts  # create_event with attendees, any call that names an outside address: a send
    if re.sub(r"[^a-z]", "", tool.lower()).endswith("meetingjoin"):
        return "send", facts  # Darwish: the meeting transcript goes to a model route, his words to Edge TTS (D-091)
    from .integrations import decision_action
    if tool.casefold() in _MODEL_BOUND and decision_action(tool):
        return "send", facts  # its content goes to a model route: never a plain read
    if not REGISTRY_CLASSES:
        return "other", facts  # as in build 0b5c1c3; the registry class (D-076) ships off in train 1
    action = decision_action(tool) or "other"  # a declared ArchHub tool: its class; unclassified = a send
    if action == "read":
        # The registry's "read" label is never trusted (as in build 0b5c1c3): a labelled read can still write
        # (social.whatsapp_messages) or send content to a model (meeting.minutes). Codex release reviews.
        return ("send" if tool.casefold() in _MODEL_BOUND else "other"), facts
    return action, facts


# Machine cleanup allowlist. Paths live in the file; this is only where to read them.
# Override with the cleanup_candidates argument or ARCHHUB_CLEANUP_CANDIDATES.
_CLEANUP_CANDIDATES = Path("00.ARCHUB/00.GOVERNANCE/05.WORKSPACE-REPORTS/machine-cleanup-candidates-2026-11-02.json")
_DELETE_VERBS = {"rm", "del", "erase", "rmdir", "rd", "remove-item", "ri"}
_LIST_VERBS = {"get-childitem", "gci", "ls", "dir"}
_UNIX_SWITCHES = {
    "-r", "-R", "-f", "-rf", "-fr", "-rr", "-i", "-I", "-v", "-d", "-x", "-X",
    "--recursive", "--force", "--dir", "--dry-run", "--preserve-root",
    "--no-preserve-root", "--one-file-system",
}
_PATH_PARAMS = ("literalpath", "path", "pspath")
_PATTERN_PARAMS = ("filter", "include", "exclude")
_VALUE_PARAMS = (
    "erroraction", "ea", "warningaction", "wa", "errorvariable", "ev",
    "warningvariable", "wv", "outvariable", "ov", "outbuffer", "ob",
    "pipelinevariable", "pv", "informationaction", "infa", "informationvariable", "iv",
    "depth", "attributes", "credential", "encoding",
)
_SWITCH_PARAMS = (
    "recurse", "force", "whatif", "verbose", "debug", "file", "directory", "hidden",
    "readonly", "system", "name", "container", "followsymlink", "casesensitive", "confirm",
)
_QUOTED_DELETE = re.compile(
    r"""(?:\[(?:System\.)?IO\.(?:Directory|File)\]::Delete|shutil\.rmtree)\s*\(\s*r?(?P<q>['"])(?P<path>.*?)(?P=q)""",
    re.I)
_FORMAT_DRIVE = re.compile(r"\bformat\s+([a-zA-Z]):", re.I)
_STATEMENT = {";", "&&", "||", "\n"}


def _expand_braces(text: str) -> list[str]:
    match = re.search(r"\{([^{}]+)\}", text)
    if not match:
        return [text]
    prefix, suffix = text[:match.start()], text[match.end():]
    expanded = []
    for part in match.group(1).split(","):
        part = part.strip()
        if part:
            expanded.extend(_expand_braces(prefix + part + suffix))
    return expanded or [text]


def _allowlist_entries(environment, cleanup_candidates) -> list[str]:
    """Candidate paths from the cleanup file. OtherReview stays preserved."""
    if cleanup_candidates is not None:
        source = cleanup_candidates
    else:
        source = environment.get("ARCHHUB_CLEANUP_CANDIDATES")
        if not source:
            home = Path(environment.get("USERPROFILE") or environment.get("HOME") or Path.home())
            if not home.is_absolute():
                return []
            source = home / _CLEANUP_CANDIDATES
    try:
        data = json.loads(Path(source).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError):
        return []
    rows = data.get("Candidates") if isinstance(data, dict) else None
    entries = []
    for row in rows or []:
        raw = row.get("Path") if isinstance(row, dict) else None
        if raw:
            entries.extend(_expand_braces(str(raw)))
    return entries


def _disposable_roots(environment) -> list[Path]:
    """Temp, crash dumps, and regenerable caches. Project folders are not in this list."""
    home = Path(environment.get("USERPROFILE") or environment.get("HOME") or Path.home())
    local = Path(environment.get("LOCALAPPDATA") or home / "AppData" / "Local")
    roaming = Path(environment.get("APPDATA") or home / "AppData" / "Roaming")
    roots = []
    for key in ("TEMP", "TMP"):
        if environment.get(key):
            roots.append(Path(environment[key]))
    if not roots:
        roots.append(Path(tempfile.gettempdir()))
    roots.extend([
        local / "Temp", local / "CrashDumps", local / "npm-cache", roaming / "npm-cache",
        local / "ms-playwright", local / "pip" / "Cache", local / "pip" / "cache",
        roaming / "pip" / "Cache", roaming / "pip" / "cache", home / ".cache" / "pip",
        home / ".cache" / "pytest", local / "pytest-cache", local / "node-compile-cache",
        local / "Temp" / "node-compile-cache", local / "Temp" / "playwright-transform-cache",
    ])
    return roots


def _norm(path: Path) -> str:
    try:
        text = os.path.abspath(os.fspath(path))
    except (OSError, ValueError):
        text = os.fspath(path)
    text = os.path.normcase(os.path.normpath(text))
    if os.name == "nt" and len(text) == 2 and text[1] == ":":
        return text + os.sep
    if text.endswith(os.sep) and not (os.name == "nt" and len(text) == 3 and text[1] == ":"):
        return text.rstrip(os.sep)
    return text


def _remote_drive(path) -> bool:
    """A path on a mapped network drive (asked of Windows by drive type, no file lookup): probing it could send his
    authentication to that server before he decides (Codex release review 23b6dcfdca20)."""
    if os.name != "nt":
        return False
    drive = Path(path).drive
    if len(drive) != 2 or drive[1] != ":":
        return drive.startswith(("\\\\", "//"))
    import ctypes
    return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == 4  # DRIVE_REMOTE


def _junction(path) -> bool:
    """path.is_junction(), or True where Python (before 3.12) cannot tell: an unknown link is never walked as data."""
    check = getattr(path, "is_junction", None)
    return True if check is None else check()


def _same_tree(path: Path, root: Path) -> bool:
    left, right = _norm(path), _norm(root)
    return bool(left) and bool(right) and (left == right or left.startswith(right + os.sep))


def _tokenize(command: str) -> list[str]:
    tokens, i, n = [], 0, len(command)
    while i < n:
        ch = command[i]
        if ch in "\r\n":
            while i < n and command[i] in "\r\n":
                i += 1
            tokens.append("\n")
            continue
        if ch.isspace():
            i += 1
            continue
        if command.startswith("&&", i) or command.startswith("||", i):
            tokens.append(command[i:i + 2])
            i += 2
            continue
        if ch in "|;":
            tokens.append(ch)
            i += 1
            continue
        if ch in "'\"":
            quote = ch
            i += 1
            start = i
            while i < n and command[i] != quote:
                i += 1
            tokens.append(command[start:i])
            i = i + 1 if i < n else i
            continue
        start = i
        while i < n and not command[i].isspace() and command[i] not in "|;\r\n\"'" \
                and not command.startswith("&&", i) and not command.startswith("||", i):
            i += 1
        tokens.append(command[start:i])
    return tokens


def _groups(tokens: list[str], separators: set[str]) -> list[list[str]]:
    groups, current = [], []
    for token in tokens:
        if token in separators:
            if current:
                groups.append(current)
            current = []
        else:
            current.append(token)
    if current:
        groups.append(current)
    return groups


def _command_name(token: str) -> str | None:
    """A command word. Path arguments, even ones whose leaf is `rd`, are not commands."""
    if not token or token[0] in "-/$'\"()":
        return None
    if any(ch in token for ch in "()[]{}$"):
        return None
    leaf = token.rsplit("\\", 1)[-1].rsplit("/", 1)[-1]
    executable = leaf.lower().endswith((".exe", ".cmd", ".bat", ".ps1"))
    if ("\\" in token or "/" in token or ":" in token) and not executable:
        return None
    if executable:
        leaf = leaf.rsplit(".", 1)[0]
    return leaf.lower()


def _is_path_token(token: str) -> bool:
    if not token or token in {".", ".."}:
        return token in {".", ".."}
    if token.startswith("-") or re.fullmatch(r"/[a-zA-Z](?::.*)?", token):
        return False
    if any(ch in token for ch in "()[]{}") or ("$" in token and not re.match(r"(?i)^\$env:\w+", token)):
        return False
    if "::" in token or token.startswith(">") or token.startswith("2>"):
        return False
    # (Get-PSDrive C).Free/1GB and similar member expressions, not .\relative paths.
    if token.startswith(".") and not token.startswith(("./", ".\\", "../", "..\\")):
        if "/" in token or "\\" in token:
            return False
    return True


def _unique_param(name: str, options: tuple[str, ...]) -> str | None:
    if name in options:
        return name
    hits = [item for item in options if item.startswith(name)]
    return hits[0] if len(hits) == 1 else None


def _param_kind(name: str) -> str:
    if _unique_param(name, _PATH_PARAMS):
        return "path"
    if _unique_param(name, _PATTERN_PARAMS):
        return "pattern"
    if _unique_param(name, _VALUE_PARAMS):
        return "value"
    return "switch"


def _split_param(token: str) -> tuple[str, str | None]:
    body = token[2:] if token.startswith("--") else token[1:]
    for sep in (":", "="):
        if sep in body:
            name, value = body.split(sep, 1)
            return name.lower(), value
    return body.lower(), None


def _parse_paths(tokens: list[str]) -> list[str]:
    """Path arguments only. -Filter/-Include/-Exclude and other flags are not paths."""
    paths, i = [], 0
    while i < len(tokens):
        token = tokens[i]
        if token == "--":
            paths.extend(item for item in tokens[i + 1:] if _is_path_token(item))
            break
        if token in _UNIX_SWITCHES or re.fullmatch(r"/[a-zA-Z](?::.*)?", token):
            i += 1
            continue
        if token.startswith("-"):
            name, inline = _split_param(token)
            kind = _param_kind(name)
            if kind == "path":
                value = inline if inline else (tokens[i + 1] if i + 1 < len(tokens) else "")
                if not inline and value:
                    i += 1
                if value and _is_path_token(value):
                    paths.append(value)
            elif kind in ("pattern", "value") and not inline and i + 1 < len(tokens) \
                    and not tokens[i + 1].startswith("-"):
                i += 1
            i += 1
            continue
        if _is_path_token(token):
            paths.append(token)
        i += 1
    return paths


def _parse_git(tokens: list[str], index: int, cwd: str):
    """git clean / git reset --hard. -e patterns are not paths. No path means the repo."""
    i = index + 1
    repo = None
    while i < len(tokens):
        token = tokens[i]
        if token == "-C" and i + 1 < len(tokens):
            repo = tokens[i + 1]
            i += 2
            continue
        if token == "--work-tree" and i + 1 < len(tokens):
            repo = tokens[i + 1]
            i += 2
            continue
        if token.startswith("-"):
            i += 1
            continue
        break
    if i >= len(tokens):
        return None
    sub = tokens[i].lower()
    i += 1
    if sub == "clean":
        paths = []
        while i < len(tokens):
            token = tokens[i]
            if token == "--":
                paths.extend(item for item in tokens[i + 1:] if _is_path_token(item))
                break
            if token in ("-e", "--exclude"):
                i += 2
                continue
            if token.startswith("--exclude="):
                i += 1
                continue
            if token.startswith("-"):
                i += 1
                continue
            if _is_path_token(token):
                paths.append(token)
            i += 1
        return "git-clean", paths, repo or cwd
    if sub == "reset":
        hard = False
        paths = []
        while i < len(tokens) and tokens[i] != "--":
            if tokens[i] == "--hard":
                hard = True
            elif not tokens[i].startswith("-") and _is_path_token(tokens[i]):
                paths.append(tokens[i])
            i += 1
        if tokens[i:i + 1] == ["--"]:
            paths.extend(item for item in tokens[i + 1:] if _is_path_token(item))
        if hard:
            return "git-reset", paths, repo or cwd
    return None


def _classify_stage(tokens: list[str], cwd: str):
    named = [(i, name) for i, token in enumerate(tokens) if (name := _command_name(token))]
    for index, name in named:
        if name == "git":
            parsed = _parse_git(tokens, index, cwd)
            if parsed:
                return parsed
    for index, name in named:
        if name in _DELETE_VERBS:
            return "delete", _parse_paths(tokens[index + 1:]), None
    for index, name in named:
        if name in _LIST_VERBS:
            return "list", _parse_paths(tokens[index + 1:]), None
    return "other", [], None


def _blank(chars: list[str], start: int, end: int) -> None:
    for index in range(start, min(end, len(chars))):
        if chars[index] != "\n":
            chars[index] = " "


def _blank_quoted(chars: list[str], command: str, start: int) -> int:
    """Blank one quoted, here-string, or bare argument. Returns the index after it."""
    if start >= len(command):
        return start
    if command.startswith(('@"', "@'"), start):
        mark = command[start + 1] + "@"
        end = command.find(mark, start + 2)
        end = len(command) if end < 0 else end + 2
        _blank(chars, start, end)
        return end
    if command[start] in "'\"":
        quote = command[start]
        index = start + 1
        while index < len(command):
            if command[index] == "\\" and quote == '"':
                index += 2
                continue
            if command[index] == quote:
                index += 1
                break
            index += 1
        _blank(chars, start, index)
        return index
    index = start
    while index < len(command) and not command[index].isspace():
        index += 1
    _blank(chars, start, index)
    return index


def _python_regions_blanked(command: str) -> str:
    """Python -c text, a heredoc, or a here-string is source, not a shell delete verb."""
    chars = list(command)
    for match in re.finditer(r"<<-?\s*['\"]?(\w+)['\"]?", command):
        newline = command.find("\n", match.end())
        if newline < 0:
            continue
        close = re.search(r"(?m)^%s\s*$" % re.escape(match.group(1)), command[newline + 1:])
        if close:
            _blank(chars, newline + 1, newline + 1 + close.start())
    for match in re.finditer(r"(?i)\b(?:python(?:3)?|py)\b[^\n]*?\s-c\s+", command):
        _blank_quoted(chars, command, match.end())
    return "".join(chars)


def _deletes_files(command: str) -> bool:
    """Real deletes only: a shell verb at command position, or a file-removal call with a path.

    A Python ``del`` of a name, inside python -c, a heredoc, or a script, is not one of those.
    """
    if _FILE_REMOVAL_CALL.search(command):
        return True
    shell = _python_regions_blanked(command)
    if re.search(r"(?i)\b(?:import|from|def|class)\b|\bopen\s*\(|\bpathlib\b", command):
        shell = _PY_DEL_STMT.sub(" ", shell)
    return bool(_DELETE_CMD.search(shell))


# try {..}, catch {..}, ForEach-Object {..}, % {..}: each block is read as its own statements
_BLOCKS = re.compile(r"(?i)(?<![\w-])(?:(?:try|catch|finally|foreach(?:-object)?)(?![\w-])|%)(?:\s+-\w+)*\s*\{")
_SUBSHELL = re.compile(r"(^|[;&|\n]\s*)\(([^()]*)\)")
_PIPED = re.compile(r"(?i)\$_(?:\.\w+)?|\$PSItem(?:\.\w+)?|\{\}")
_WRAPPED_HINT = re.compile(r"(?i)\bfind\b|sh(?:\.exe)?[\"']?\s[^;&|\n]*-[a-z]*c\b|\btry\s*\{|(?:foreach(?:-object)?|%)\s*\{|(?:^|[;&|\n])\s*\(|\b(?:pwsh|powershell)\b|\bcmd(?:\.exe)?[\"']?\s+/{1,2}[ckr]\b")
_HEREDOC = re.compile(r"(?ms)<<-?\s*['\"]?(\w+)['\"]?[^\n]*\n.*?^\1\s*$")
# rebuilt by the next run of the tools that made them: a find for one of these is judged by the name, from anywhere
_CACHE_NAMES = frozenset({"__pycache__", "*.pyc", "*.pyo", ".pytest_cache", ".mypy_cache", ".ruff_cache", "node_modules"})


def _find_roots(args: list, cwd: str, environment) -> list:
    """What a find reaches: its start folders, narrowed to start/name by one plain name filter."""
    starts = []
    for arg in args:
        if arg in ("-H", "-L", "-P"):
            continue
        if arg.startswith(("-", "(", "!", "\\")):
            break
        starts.append(arg)
    # a filter narrows only what stands before the action: find . -delete -name x removes everything first
    acts = next((at for at, arg in enumerate(args) if arg in ("-delete", "-exec", "-execdir", "-ok")), len(args))
    wanted = [after for arg, after in zip(args[:acts], args[1:acts]) if arg in ("-name", "-iname")]
    one = wanted[0] if len(wanted) == 1 and not {"-o", "-or", "-not", "!", "(", "\\("} & set(args) else ""
    filtered = bool({"-name", "-iname", "-path", "-regex", "-type", "-mtime", "-mmin", "-size", "-newer",
                     "-empty"} & set(args))
    protected = [_norm(root) for root in _founder_roots(environment) + _registered_workspaces(environment)]
    found = []
    # Windows cannot look up a path with a wildcard, so a stand-in names "what the filter matches" in that folder
    glob = any(char in one for char in "*?[")
    for start in starts or [cwd]:
        base = start.rstrip("/\\") or start
        if one in _CACHE_NAMES:
            found.append(base + "/" + ("__pycache__" if glob else one))
            continue
        here = _resolve_target(start, cwd, environment)
        # a start folder above one of his folders reaches into it: the folder itself is judged
        above = not _remote_drive(here) and any(root != _norm(here) and _same_tree(Path(root), here) for root in protected)
        if above:
            found.append(start)
        elif one:
            found.append(base + "/" + ("(matched)" if glob else one))
        elif filtered and _norm(here) in protected:
            found.append(base + "/(matched)")  # some of what his folder holds: he is asked, the folder itself is not refused
        else:
            found.append(start)
    return found


def _wrapped_delete_targets(tokens: list[str], cwd: str, environment):
    """What bash -c, pwsh, cmd /c or a deleting find removes; None when the stage is none of these."""
    while tokens and (_program_name(tokens[0]) in ("sudo", "doas", "env") or re.fullmatch(r"\w+=.*", tokens[0])):
        tokens = tokens[1:]
    if not tokens:
        return None
    name, args = _program_name(tokens[0]), tokens[1:]
    flag = (r"-[a-zA-Z]*c[a-zA-Z]*" if name in _SHELLS else r"(?i)-c|-command" if name in _PWSH
            else r"(?i)/{1,2}[ckr]" if name == "cmd" else None)
    if flag:
        for index, arg in enumerate(args[:-1]):
            if re.fullmatch(flag, arg):
                rest = args[index + 1:]
                return _delete_targets(rest[0] if name in _SHELLS else " ".join(rest), cwd, environment)
        if name in _PWSH:  # powershell "Remove-Item x": the quoted line is the command
            line = " ".join(arg for arg in args if not arg.startswith("-"))
            return _delete_targets(line, cwd, environment) if " " in line else None
        return None
    if name != "find" or not _delete_leaf(name, args, cwd, 0):
        return None
    found = _find_roots(args, cwd, environment)
    for index, arg in enumerate(args[:-1]):
        if arg.lower() in ("-exec", "-execdir", "-ok") and _program_name(args[index + 1]) in _DELETE_VERBS:
            tail = args[index + 2:]
            stop = next((at for at, word in enumerate(tail) if word in ("+", "\\", ";")), len(tail))
            found += _parse_paths(tail[:stop])
    return found


def _delete_targets(command: str, cwd: str, environment=None) -> list[str]:
    """Paths a delete will actually remove. Filters, expressions, and other quotes are ignored."""
    targets = [match.group("path") for match in _QUOTED_DELETE.finditer(command)]
    for match in _PY_REMOVAL_PATH.finditer(command):
        targets.append(match.group("path") or match.group("path2"))
    targets += ["%s:\\" % match.group(1) for match in _FORMAT_DRIVE.finditer(command)]
    environment = os.environ if environment is None else environment
    blocks, listed = _SUBSHELL.sub(r"\1 ; \2 ; ", command), None
    split = bool(_BLOCKS.search(blocks))
    if split:
        blocks = re.sub(r"[{}]", " ; ", blocks)
    for statement in _groups(_tokenize(blocks), _STATEMENT):
        previous = None
        for stage in _groups(statement, {"|"}):
            inner = _wrapped_delete_targets(stage, cwd, environment)
            if inner is not None:
                targets.extend(inner)
                previous = None
                continue
            kind, paths, repo = _classify_stage(stage, cwd)
            if kind == "other" and stage and _program_name(stage[0]) == "find":
                kind, paths = "list", _find_roots(stage[1:], cwd, environment)  # find x | xargs rm
            if kind == "list":
                previous = listed = paths
            elif kind == "delete":
                if previous is None and split and any(_PIPED.search(word) for word in stage):
                    previous = listed  # the list feeds a block: its statements stand apart from the pipe
                if paths:
                    targets.extend(paths)
                elif previous is not None:
                    # Get-ChildItem/ls with no path lists the current directory.
                    targets.extend(previous or [cwd])
                previous = None
            elif kind in ("git-clean", "git-reset"):
                targets.extend(paths or [repo or cwd])
                previous = None
    return targets


def _expanded(raw: str, environment) -> str:
    """The operand as the shell expands it (%VAR%, $env:VAR, ~): every reading is judged on this text."""
    text = str(raw).strip()

    def repl(match):
        return str(environment.get(match.group(1), match.group(0)))

    text = re.sub(r"%([^%]+)%", repl, text)
    text = re.sub(r"\$env:(\w+)", repl, text, flags=re.I)
    if text == "~" or text.startswith(("~/", "~\\")):
        home = environment.get("USERPROFILE") or environment.get("HOME") or str(Path.home())
        text = str(home) + text[1:]
    return text


def _native_reading(raw: str, cwd: str, environment):
    """PowerShell's reading of a Git Bash style operand (/c/x is C:\\c\\x on the command's drive), after the shell's own
    expansion (Codex release review 5fcc50450be9); None when the operand is not drive-style."""
    text = _expanded(raw, environment)
    if os.name != "nt" or not re.match(r"^/(?:mnt/)?[a-zA-Z](?:/|$)", text):
        return None
    drive = Path(cwd).drive if cwd and Path(cwd).drive else os.path.splitdrive(os.path.abspath(os.sep))[0]
    return Path(drive + text)


def _resolve_target(raw: str, cwd: str, environment, *, bash: bool = True) -> Path:
    text = _expanded(raw, environment)
    if os.name == "nt" and bash:  # a shell's Git Bash or WSL path (/c/Users/..., /mnt/c/...): the drive path it names
        text = re.sub(r"^/(?:mnt/)?([a-zA-Z])(?:/|$)", lambda m: m.group(1) + ":/", text)
    path = Path(text)
    if not path.is_absolute():
        path = Path(cwd) / path
    return path


def _is_free(path: Path, disposable: list[Path], allowlist: list[str]) -> bool:
    if any(_same_tree(path, root) for root in disposable):
        return True
    norm = _norm(path)
    for entry in allowlist:
        if any(ch in entry for ch in "*?"):
            if fnmatch.fnmatch(norm, os.path.normcase(os.path.normpath(entry))):
                return True
            continue
        if _same_tree(path, Path(entry)):
            return True
    return False


def _inside_protected_repo(path: Path, disposable: list[Path]) -> bool:
    """Repo sources stay protected. A git worktree under temp is disposable."""
    cursor = path
    for _ in range(64):
        try:
            tracked = (cursor / ".git").exists()
        except OSError:
            return False
        if tracked:
            return not any(_same_tree(cursor, root) for root in disposable)
        parent = cursor.parent
        if parent == cursor:
            return False
        cursor = parent
    return False


# Plot-and-Publish CSVs are regenerable logs. The Autodesk local folder also
# holds PAT/hatch, settings, profiles, models, first90.
_KEEP_NEWEST_PLOT_LOGS = re.compile(
    r"sort-object\b[\s\S]{0,240}?lastwritetime\b[\s\S]{0,160}?-descending\b[\s\S]{0,160}?"
    r"select(?:-object)?\b[\s\S]{0,80}?-skip\b\s+3\b",
    re.I)
_PLOT_FILTER = re.compile(r"plotandpublish\*\.csv", re.I)
_PLOT_CSV = re.compile(r"plotandpublish.*\.csv$", re.I)
_PROTECTED_ARTIFACT = re.compile(
    r"(?:^|[\\/])first90(?:[\\/]|$)"
    r"|(?:^|[\\/])settings(?:[\\/]|$)"
    r"|(?:^|[\\/])active-?profiles?(?:[\\/]|$)"
    r"|\.(?:pat|dwg|dxf|dgn|rvt|rfa|rte|ifc|arg|aws)\b"
    r"|hatch",
    re.I)
_FILTER_ARG = re.compile(r"-(?:filter|include)\b\s+[\"']?([^\s\"']+)", re.I)


def _plot_log_roots(environment) -> list[Path]:
    home = Path(environment.get("USERPROFILE") or environment.get("HOME") or Path.home())
    local = Path(environment.get("LOCALAPPDATA") or home / "AppData" / "Local")
    return [local / "Autodesk"]


def _plot_publish_override(command: str, cwd: str, environment) -> bool | None:
    """False when old PlotandPublish logs are deleted and the newest 3 stay.

    True when the delete hits PAT/hatch, settings, an active profile, a model,
    or first90 under the isolate profile or the Autodesk local folder.
    """
    resolved = [_resolve_target(raw, cwd, environment) for raw in _delete_targets(command, cwd, environment)]
    # The isolate profile folder itself, found by name inside a personal area (no personal path literal in this public
    # repo), raises a card as the base did (19dfced26ac8). A name match never opens the log-cleanup exemption: deletes
    # inside any such folder are judged like the rest of his data (8e7b9dcb18cf), and the folder or anything in it
    # (settings, PAT, an empty subfolder) is never swept as an empty shell (894b43e8a060).
    if any(_PROFILE_NAME.fullmatch(parent.name) and _personal(parent)
           for path in resolved for parent in (path, *path.parents)):
        return True
    roots = _plot_log_roots(environment)
    under = [path for path in resolved if any(_same_tree(path, root) for root in roots)]
    if not under:
        return None
    filters = _FILTER_ARG.findall(command)
    protected = any(_PROTECTED_ARTIFACT.search(str(path)) for path in under) or any(
        _PROTECTED_ARTIFACT.search(item) for item in filters)
    if protected:
        return True
    keeps_newest = _PLOT_FILTER.search(command) and _KEEP_NEWEST_PLOT_LOGS.search(command)
    if keeps_newest and len(under) == len(resolved):
        return False
    if resolved and all(_PLOT_CSV.search(str(path)) for path in resolved):
        return not bool(_KEEP_NEWEST_PLOT_LOGS.search(command))
    if any(_norm(path) == _norm(root) for path in resolved for root in roots):
        return True
    return None


def _delete_path_safe(path: Path, environment) -> bool:
    """Check the lexical chain before resolve erases a junction's identity."""
    home = Path(environment.get('USERPROFILE') or environment.get('HOME') or Path.home())
    local = Path(environment.get('LOCALAPPDATA') or home / 'AppData' / 'Local')
    protected = [home / '.archhub', home / 'My Drive', local / 'ArchHub', local / 'ArchHub-Test',
                 Path('G:/My Drive'), *_personal_roots(environment)]
    if (any(char in str(path) for char in '*?[]') or _PRIVATE_PATH.search(str(path)) or _personal(path)
            or any(parent.name.casefold() in ('my drive', 'onedrive', 'google drive') for parent in (path, *path.parents))):
        return False
    if any(_same_tree(path, root) or _same_tree(root, path) for root in protected):
        return False
    try:
        for parent in (path, *path.parents):
            try:
                stat = parent.lstat()
            except FileNotFoundError:
                continue
            if parent.is_symlink() or getattr(stat, 'st_file_attributes', 0) & 0x400:
                return False
        return True
    except OSError:
        return False


def _cleanup_trace(session: str, environment):
    """Completed native writes, never a command argument or a file's authorship claim."""
    from .agent_status import transcript_path
    source = transcript_path('claude', session, environment)
    parent_session = session
    if source is None:
        home = Path(environment.get('USERPROFILE') or environment.get('HOME') or Path.home())
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', session):
            return {}, set(), ''
        # Parent folder is the native session id, not a path supplied by the deletion.
        found = list((home / '.claude' / 'projects').glob('*/*/subagents/agent-' + session + '.jsonl'))
        if len(found) != 1:
            return {}, set(), ''
        source = found[0]
        parent_session = source.parent.parent.name
    if not _delete_path_safe(source, environment):
        return {}, set(), ''
    with source.open('rb') as stream:
        raw = stream.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        return {}, set(), ''
    rows = [json.loads(line) for line in raw.decode('utf-8').splitlines()]
    pending, writes, children = {}, {}, set()
    for row in rows:
        if isinstance(row, dict) and row.get('type') not in ('assistant', 'user'):
            continue
        message = row.get('message') if isinstance(row, dict) else None
        if not isinstance(message, dict):
            return {}, set(), ''
        blocks = message.get('content')
        if not isinstance(blocks, list):
            continue
        if row.get('sessionId') != parent_session or (parent_session != session and row.get('agentId') != session):
            return {}, set(), ''
        for block in blocks:
            if not isinstance(block, dict):
                continue
            if row.get('type') == 'assistant' and block.get('type') == 'tool_use':
                identity = block.get('id')
                if not isinstance(identity, str) or not identity or identity in pending:
                    return {}, set(), ''
                pending[identity] = block
            if row.get('type') != 'user' or block.get('type') != 'tool_result':
                continue
            call = pending.pop(block.get('tool_use_id'), {})
            if not call:
                return {}, set(), ''
            name = str(call.get('name') or '')
            result = row.get('toolUseResult')
            if block.get('is_error') or not isinstance(result, dict):
                continue
            if call.get('name') in ('Task', 'Agent') and isinstance(result.get('agentId'), str):
                children.add(result['agentId'])
            data = call.get('input') or {}
            if not isinstance(data, dict):
                return {}, set(), ''
            clone = _tokenize(data.get('command', '')) if name in ('Bash', 'PowerShell') else []
            clone = (len(clone) >= 4 and clone[:2] == ['git', 'clone']
                     and all(flag in ('-q', '--quiet', '--no-hardlinks', '--local') for flag in clone[2:-2])
                     and all(_is_path_token(token) for token in clone[-2:])) and clone[-1]
            if clone and (result.get('interrupted') or result.get('exit_code', 0) != 0):
                continue
            target = clone or data.get('file_path')
            if not clone and (name != 'Write' or not isinstance(data.get('content'), str)
                              or not isinstance(target, str) or result.get('filePath') != target):
                continue
            if not isinstance(target, str) or not Path(target).is_absolute():
                continue
            if clone and not re.search(r'(?:Z|[+-]\d{2}:\d{2})$', row.get('timestamp', '')):
                return {}, set(), ''
            writes[_norm(Path(target))] = (datetime.fromisoformat(row['timestamp'].replace('Z', '+00:00')).timestamp()
                                          if clone else hashlib.sha256(data['content'].encode('utf-8')).hexdigest())
    return writes, children, parent_session


def _trace_cleanup_target(path: Path, cwd: str, environment, session: str) -> bool:
    """Editable traces can authorize disposable TEMP/claude scratch only."""
    try:
        scratch = Path(environment.get('TEMP') or tempfile.gettempdir()) / 'claude'
        if (not session or not _same_tree(path, scratch)
                or not _delete_path_safe(path, environment)
                or not _same_tree(path.resolve(), scratch.resolve())):
            return False
        own, children, parent_session = _cleanup_trace(session, environment)
        written = dict(own)
        if parent_session != session:
            parent_writes, siblings, _ = _cleanup_trace(parent_session, environment)
            if session in siblings:
                written.update(parent_writes)
        for child in children:
            child_writes, _, owner = _cleanup_trace(child, environment)
            if owner != session:
                return False
            written.update(child_writes)
        clone_at = own.get(_norm(path))
        clone = (isinstance(clone_at, float) and clone_at <= time.time() and path.is_dir()
                 and any(parent.name == 'scratchpad' and parent.parent.name == session for parent in path.parents))
        targets = [path]
        files = 0
        for target in targets:
            if len(targets) > 4000:
                return False
            if (not _delete_path_safe(target, environment)
                    or not _same_tree(target.resolve(), scratch.resolve())):
                return False
            if target.is_dir():
                targets.extend(target.iterdir())
                continue
            key = _norm(target)
            if key not in written and not clone:
                return False
            digest = written.get(key)
            stat = target.stat()
            if (stat.st_nlink != 1 or (digest and stat.st_size > 4 * 1024 * 1024)
                    or (key not in written and clone and max(stat.st_mtime, stat.st_ctime) > clone_at)):
                return False
            if digest:
                with target.open('rb') as stream:
                    content = stream.read(4 * 1024 * 1024 + 1)
                if hashlib.sha256(content).hexdigest() != digest:
                    return False
            files += 1
        return files > 0
    except (OSError, ValueError, TypeError, KeyError, builtins.AttributeError, builtins.OverflowError, builtins.RecursionError):
        return False



def _own_scratch_target(path: Path, cwd: str, environment, session: str) -> bool:
    """Exact paths only, with real-path containment so junctions cannot expose founder data."""
    if any(char in str(path) for char in '*?[]') or _PRIVATE_PATH.search(str(path)):
        return False
    resolved = path.resolve()  # tag-era probe (build-20261207-1836-0b5c1c3), unchanged by the train
    if _PRIVATE_PATH.search(str(resolved)):
        return False
    temp = Path(environment.get('TEMP') or tempfile.gettempdir()).resolve()
    home = Path(environment.get('USERPROFILE') or environment.get('HOME') or Path.home()).resolve()
    lane = Path(cwd).resolve()
    if (lane.parent == temp and lane.name.startswith(('lane-', 'nograph-'))
            and _same_tree(resolved, lane)):
        return True
    for parent in (resolved, *resolved.parents):
        if parent.parent == temp and parent.name.startswith(('lane-', 'nograph-')):
            return True
        if (session and parent.name == 'scratchpad' and parent.parent.name == session
                and any(_same_tree(parent, root) for root in (temp, home / '.claude', home / '.codex'))):
            try:
                trace = json.loads(_trace_path(session, environment).read_text(encoding='utf-8'))
                written = set(trace[-1].get('written_paths', [])) if trace else set()
                if not resolved.is_dir():
                    return _norm(resolved) in written
                if not any(_same_tree(Path(wrote), resolved) for wrote in written):
                    return False
                for child in resolved.rglob('*'):
                    if (_PRIVATE_PATH.search(str(child)) or child.is_symlink() or _junction(child)
                            or child.is_file() and _norm(child.resolve()) not in written):
                        return False
                return True
            except (OSError, ValueError):
                return False
    return False


def founder_data_targeted(command: str, cwd: str, environment, cleanup_candidates=None, *, session='') -> bool:
    """A delete aimed at the founder's data (see _founder_targets)."""
    return bool(_founder_targets(command, cwd, environment, cleanup_candidates, session=session))


# Founder 2026-12-03: "يعني ايه انا اقول امسح والجارد يقول لا؟" (I say delete and the guard says no?). A folder of
# empty folders and generated navigation (WSGOV2 README, gen_register REGISTER, empty files) holds none of his work.
_NAV_README = "<!-- WSGOV2 GENERATED NAVIGATION -->"
_NAV_REGISTER = "by 00.GOVERNANCE/01.WORKSPACE-CARE/gen_register.py"
_SHELL_WALK = (5000, 0.2)  # entries, seconds: past either the folder is still treated as his data


def _generated_shell(path: Path) -> bool:
    """True when path is a real folder holding only empty folders, empty files and generated navigation files.
    Over the walk budget, a link inside, or anything unreadable: False (it stays his data)."""
    limit, seconds = _SHELL_WALK
    deadline, seen = time.monotonic() + seconds, 0
    try:
        if path.is_symlink() or path.is_junction() or not path.is_dir():
            return False
        folders = [path]
        while folders:
            with os.scandir(folders.pop()) as entries:
                for entry in entries:
                    seen += 1
                    if seen > limit or time.monotonic() > deadline or entry.is_symlink() or entry.is_junction():
                        return False
                    if entry.is_dir(follow_symlinks=False):
                        folders.append(entry.path)
                        continue
                    size = entry.stat(follow_symlinks=False).st_size
                    if size == 0:
                        continue
                    if entry.name not in ("README.md", "REGISTER.md") or size > 65536:
                        return False
                    text = Path(entry.path).read_text(encoding="utf-8", errors="replace").lstrip("\ufeff")
                    if not (text.startswith(_NAV_README) if entry.name == "README.md" else _NAV_REGISTER in text):
                        return False
        return True
    except OSError:
        return False


def _recursive_delete(command: str) -> bool:
    words = {word.strip("\"'").lower() for word in command.split()}
    return bool(words & {"-r", "-rf", "-fr", "-rr", "--recursive", "/s"}) or any(w.startswith("-rec") for w in words)


def _registered_workspaces(environment) -> list:
    """His registered workspaces (Settings > This PC), or his 00.ARCHUB when none is registered yet."""
    try:
        held = json.loads((_settings_dir(environment) / "workspaces.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        held = {}
    rows = held.get("roots") if isinstance(held, dict) else None
    roots = [Path(r["path"]) for r in rows or [] if isinstance(r, dict) and r.get("path")]
    home = Path(environment.get("USERPROFILE") or environment.get("HOME") or Path.home())
    return roots or [home / "00.ARCHUB"]


def _hard_delete(path, environment) -> bool:
    """A founder-data delete that never runs, even on his yes: client and personal folders, a registered workspace
    root itself, and anything outside his registered workspaces. None = a target that could not be judged."""
    if path is None or _PRIVATE_PATH.search(str(path)) or _personal(path):
        return True
    roots = [root for root in _registered_workspaces(environment) if not _personal(root)]
    return any(_norm(path) == _norm(root) for root in roots) or not any(_same_tree(path, root) for root in roots)


def _deletes_elsewhere(data, cwd: str, environment) -> bool:
    """Some target of this delete lies outside his own folders (his roots, registered workspaces, temp and caches).
    His own folders' deletes are judged by _founder_targets: his files ask, empty shells and scratch run."""
    command = data.get("command") or data.get("cmd") or "" if isinstance(data, dict) else ""
    command = " ".join(map(str, command)) if isinstance(command, list) else str(command)
    roots = _founder_roots(environment) + _registered_workspaces(environment) + _disposable_roots(environment)
    # replaces a tag-era network probe with a no-probe guard, less SMB exposure than base
    probed, by_name = [], []
    for raw in _delete_targets(command, cwd, environment):
        # As in _founder_targets: the native reading is probed (as the base did); the Git Bash reading by name only.
        native = _native_reading(raw, cwd, environment)
        probed.append(native if native is not None else _resolve_target(raw, cwd, environment))
        if native is not None:
            by_name.append(_resolve_target(raw, cwd, environment))
    if any(_remote_drive(target) for target in probed):
        return True  # a network drive is never probed: the delete is judged as elsewhere (his card)
    if any(not any(_same_tree(path, root) for root in roots) for path in by_name):
        return True
    try:
        return not probed or any(not any(_same_tree(path, root) for root in roots)
                                 for target in probed for path in (target, target.resolve()))
    except (OSError, RuntimeError):
        return True


def _founder_targets(command: str, cwd: str, environment, cleanup_candidates=None, *, session='') -> list:
    """The founder's-data targets of a delete; None stands for a target that could not be judged (fail closed).

    Only the delete verb's path arguments count, plus the path of a Get-ChildItem/ls
    that pipes into Remove-Item. Exact temp paths, crash dumps, regenerable caches, and paths
    from the cleanup-candidate file are free. Old PlotandPublish logs are free when
    the newest three are kept. Client, personal, and ArchHub data, repo sources
    outside temp, and PAT/hatch, settings, profiles, models, and first90 stay protected.
    A folder of empty folders and generated navigation, and a link removed itself (not through it), are free.
    """
    disposable = _disposable_roots(environment)
    allowlist = _allowlist_entries(environment, cleanup_candidates)
    roots = _founder_roots(environment)
    # replaces a tag-era network probe with a no-probe guard, less SMB exposure than base
    targets, link_only, by_name = [], set(), []
    for raw in _delete_targets(command, cwd, environment):
        # One path is probed, the one the base probed (for a /c/x operand its native reading, C:\c\x); the Git Bash
        # reading (C:\x) is judged by its name only, never opened (Codex release review edc47a96888b).
        native = _native_reading(raw, cwd, environment)
        paths = [native if native is not None else _resolve_target(raw, cwd, environment)]
        if native is not None:
            by_name.append(_resolve_target(raw, cwd, environment))
        if any(_remote_drive(path) for path in paths):
            return [None]  # a network drive is never probed before he decides: not judged (fail closed)
        if any(Path(path).drive and not Path(path).root for path in [*paths, *by_name]):
            return [None]  # drive-relative (E:x): that drive's own folder is unknown here, never judged (6b3fa1d1f22e)
        for path in paths:
            # Only target ancestors affect resolution, not junctions contained in a folder.
            try:
                existing = None
                linked = parent_linked = False
                for component in (path, *path.parents):
                    try:
                        stat = component.lstat()
                    except FileNotFoundError:
                        continue
                    if existing is None:
                        existing = component
                    is_link = component.is_symlink() or bool(getattr(stat, 'st_file_attributes', 0) & 0x400)
                    linked |= is_link
                    parent_linked |= is_link and component != path
                if linked and existing == path and not parent_linked and not _recursive_delete(command):
                    link_only.add(len(targets))  # the link itself goes; what it points to stays
                elif linked:
                    resolved = existing.resolve(strict=True) / path.relative_to(existing)
                    targets.append((raw, resolved))
            except (OSError, ValueError, RuntimeError):
                return [None]
            targets.append((raw, path))
    plot = _plot_publish_override(command, cwd, environment)
    # A lexical log exception cannot authorize a different, resolved target; a protection always stands (daf5c90208bd).
    if plot is False and any(path != _resolve_target(raw, cwd, environment) for raw, path in targets):
        plot = None
    if plot is not None:
        return [None] if plot else []
    found = []
    for index, (raw, path) in enumerate(targets):
        if (any(char in raw for char in '*?[]') and
                any(_same_tree(path, Path(environment[key])) for key in ('TEMP', 'TMP') if environment.get(key))):
            return [None]
        if _own_scratch_target(path, cwd, environment, session):
            continue
        inside = _personal(path) or any(_same_tree(path, root) for root in roots)  # personal: even with no registry
        # A personal area itself (an NN.PERSONAL folder, registered or not) is protected whatever it holds, like a root.
        # A drive root holds whatever is on that drive (a personal area too) even when no check can read it (9705bae20127).
        contains = any(_same_tree(root, path) for root in roots) or _personal_area_root(path) or _drive_root(path)
        # A cache that sits inside a client or project folder is still his data.
        if _is_free(path, disposable, allowlist) and not inside and not contains:
            continue
        if inside or contains or _inside_protected_repo(path, disposable):
            if not _PRIVATE_PATH.search(str(path)) and not contains and (
                    index in link_only or _generated_shell(path)):
                continue
            if not _trace_cleanup_target(path, cwd, environment, session):
                found.append(path)
    for path in by_name:  # the Git Bash reading, by name only: in or over his data = his data (no exemption, no probe)
        if _personal(path) or _personal_area_root(path) or _drive_root(path) or _PRIVATE_PATH.search(str(path)) or any(
                _same_tree(path, root) or _same_tree(root, path) for root in roots):
            found.append(path)
    return found


def _under(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root.resolve() if root.exists() else root)
        return True
    except ValueError:
        return False


# ---- Settings parameters: run mode and per-tool modes ---------------------------------

# D-057: the run mode is one value per level of settings_owner's scope chain (Everywhere > Project > Session, the
# narrowest wins, a locked Everywhere wins over both). Everywhere lives in settings/settings.json (agents.runMode),
# a project in its workspaces.json row, a session in its own .archhub file (properties.settings).
# "Approved up front": the founder agreed ahead of time ("assign a project so the approvals inside it count as agreed"),
# so no card appears there except a write into a host model (Revit, AutoCAD, 3ds Max ...), spec 9.6.
APPROVED_UP_FRONT = "Approved up front"
RUN_MODES = ("Ask me", "Run, ask for risky", "Run without asking", APPROVED_UP_FRONT, "Plan only")
_HOST_MODEL = re.compile(r"(revit|acad|autocad|3ds_?max|max_execute|max_render|rhino|blender)", re.I)
# A host write that deletes, saves, closes, syncs or resets the model (coordinator e81cf, no card flood): only a call on
# a document or application receiver counts (doc.Delete, Doc.SynchronizeWithCentral, acDoc.CloseAndSave,
# Application.DocumentManager.MdiActiveDocument.CloseAndSave, sc.doc.Objects.Delete, bpy.ops.wm.save_mainfile,
# rs.DeleteObjects), plus MAXScript's scene functions. list.Remove, dict.Remove, form.Close() and Dispatcher.Invoke
# run. Words are only the first filter; Revit's real effect check is B11's (host_effect_route marks it).
_HOST_DESTRUCTIVE_WORDS = frozenset({
    "delete", "deletes", "remove", "erase", "purge", "demolish", "overwrite", "save", "saveas", "close", "sync",
    "synchronize", "reset", "drop", "truncate", "unlink", "rmdir"})
_IDENTIFIER_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+")
_DOC_APP_WORDS = frozenset({"doc", "document", "database", "db", "app", "application", "uidoc", "uiapp", "acdoc",
                            "acaddoc", "scene"})
_DOC_WORDS = frozenset({"doc", "document", "database", "db", "uidoc", "acdoc", "acaddoc"})
# The host runtime handles are the application: 3ds Max pymxs (rt.delete, rt.resetMaxFile), Blender bpy, Rhino rs and
# scriptcontext (sc.doc).
_HOST_API_ROOTS = frozenset({"bpy", "rs", "rhinoscriptsyntax", "scriptcontext", "sc", "rt", "pymxs", "runtime"})
_CALL_CHAIN = re.compile(r"([A-Za-z_]\w*(?:\s*(?:\(\s*\))?\s*\.\s*[A-Za-z_]\w*)+)\s*\(")
_MAX_SCENE = re.compile(r"(?i)\b(?:saveMaxFile|resetMaxFile|loadMaxFile|mergeMaxFile|fetchMaxFile|holdMaxFile|"
                        r"quitMax|saveNodes)\b|\bdelete\s+(?:\$|objects\b|selection\b|geometry\b|shapes\b|lights\b|"
                        r"cameras\b|helpers\b)")
# A method or code named at run time: reflection, getattr, eval/exec, MAXScript execute (first argument checked).
_DYNAMIC_CALL = re.compile(r"(?:\b(GetMethods?|InvokeMember|GetType)\s*\(\s*|(?<![.\w])(eval|exec|execute|getattr|__import__)"
                           r"\s*\(\s*|(?<![.\w])(execute)[ \t]+)((?:[^,()\n]|\([^()]*\))*)")
_PLAIN_LITERAL = re.compile(r"\s*@?(\"[^\"+]*\"|'[^'+]*')\s*")
# A delegate or expression built at run time can call anything (Codex B8: Delegate.CreateDelegate(..., Doc, "De"+"lete")).
_UNRESOLVED_DELEGATE = re.compile(r"\bCreateDelegate\s*\(|\bExpression\.(?:Lambda|Call)\b|\.Compile\s*\(|\bdynamic\s+[A-Za-z_]")
# Comments and string literals are not calls: they are dropped before the receiver scan (Codex B8 review 3).
# Each language's own comments (Codex B8 review 4): C# // and /* */, Python #, MAXScript -- and /* */. A program of
# unknown language keeps the conservative form (# or -- followed by a space) so i-- in code is never a comment.
_COMMENTS = {
    "csharp": re.compile(r"/\*.*?\*/|//[^\n]*", re.S),
    "python": re.compile(r"#[^\n]*"),
    "maxscript": re.compile(r"/\*.*?\*/|--[^\n]*", re.S),
    "": re.compile(r"/\*.*?\*/|//[^\n]*|(?:^|(?<=\s))(?:#|--)\s[^\n]*", re.S | re.M),
}


def _script_language(program: str, engine: str = "") -> str:
    program, engine = str(program or "").casefold(), str(engine or "").casefold()
    if engine.endswith(".python") or program in ("rhino", "blender"):
        return "python"
    if program in ("revit", "acad", "autocad"):
        return "csharp"
    return "maxscript" if program == "max" else ""
_STRING_LITERAL = re.compile(r"@?\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'")  # one line: "don't" hides no code
_OPERATION_ID = re.compile(r"[a-z][a-z0-9]*(?:\.[a-z][a-z0-9_]*)+")


def _words(text) -> set:
    return {word.casefold() for word in _IDENTIFIER_WORD.findall(str(text))}


def _handle(chain: str, aliases: set) -> bool:
    """A document or application handle: its own words, a host runtime root, or a simple alias of one."""
    parts = [part for part in re.split(r"\s*(?:\(\s*\))?\s*\.\s*", chain) if part]
    return bool(parts) and (parts[0] in aliases or parts[0].casefold() in _HOST_API_ROOTS
                            or _words(parts[-1]) & _DOC_APP_WORDS or any(_words(part) & _DOC_WORDS for part in parts))


_ASSIGNMENT = re.compile(r"(?:\b[A-Za-z_][\w.<>]*\s+)?\b([A-Za-z_]\w*)\s*=(?!=)\s*([^;\n]+)")
_DOTTED = re.compile(r"[A-Za-z_][\w.]*")


def _destructive_call(text: str) -> bool:
    """In script order: an assignment of a handle makes an alias (an alias of an alias too); any other assignment to
    that name drops it, so a later call on it is judged by what it holds then."""
    events = [(m.start(), 0, m) for m in _ASSIGNMENT.finditer(text)] + \
             [(m.start(), 1, m) for m in _CALL_CHAIN.finditer(text)]
    aliases: set = set()
    for _start, kind, match in sorted(events, key=lambda event: (event[0], event[1])):
        if kind == 0:
            name, value = match.group(1), match.group(2).strip()
            if _DOTTED.fullmatch(value) and _handle(value, aliases):
                aliases.add(name)
            else:
                aliases.discard(name)
            continue
        parts = [part for part in re.split(r"\s*(?:\(\s*\))?\s*\.\s*", match.group(1)) if part]
        if len(parts) >= 2 and _words(parts[-1]) & _HOST_DESTRUCTIVE_WORDS and _handle(".".join(parts[:-1]), aliases):
            return True
    return False


def _dynamic_call(text: str) -> bool:
    for reflected, called, maxscript, argument in _DYNAMIC_CALL.findall(text):
        name = reflected or called or maxscript
        if name == "getattr":  # its name is the second argument
            argument = argument.split(",", 1)[1] if "," in argument else ""
        if not argument.strip():
            continue  # GetType() and the like name nothing
        literal = _PLAIN_LITERAL.fullmatch(argument)
        if literal is None or _words(literal.group(1)) & _HOST_DESTRUCTIVE_WORDS:
            return True  # built at run time, or names a delete/save/close/sync/reset itself
    return False


def _program_key(name) -> str:
    """The host_effects key of a program name (excel and outlook are office, autocad is acad): the one alias map."""
    from .host_brokers import launch_effect_host  # noqa: PLC0415 - only a host.exec pays for it
    name = str(name or "").strip().casefold()
    return launch_effect_host(name) or name


_CODE_KEYS = ("code", "script", "source", "python")


def _code_items(data):
    """(key, code) for every code argument anywhere in a call's arguments."""
    if isinstance(data, dict):
        for key, value in data.items():
            if key in _CODE_KEYS and isinstance(value, str):
                yield key, value
            else:
                yield from _code_items(value)
    elif isinstance(data, list):
        for item in data:
            yield from _code_items(item)
_PY_DYNAMIC = frozenset({"exec", "eval", "compile", "__import__"})


def _python_risky(code: str):
    """Python host code judged on its syntax tree (stdlib ast, imported only here): a destructive method on a document
    or application handle (receivers, host runtime roots, aliases in statement order with reassignment), a call of a
    destructive name built at run time (exec/eval/compile on anything but a constant, getattr with a non-constant
    name) or the constant code exec runs. f-string expressions are calls like any other. Code that does not parse is
    risky: it asks (fail closed)."""
    import ast  # noqa: PLC0415 - host-code payloads only; the hook's plain path never imports it
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError) as unparsed:
        return bool(unparsed)  # it does not parse: it asks

    def chain(expr):
        parts = []
        while isinstance(expr, (ast.Attribute, ast.Call, ast.Subscript)):
            if isinstance(expr, ast.Attribute):
                parts.insert(0, expr.attr)
                expr = expr.value
            else:
                expr = expr.func if isinstance(expr, ast.Call) else expr.value
        if isinstance(expr, ast.Name):
            parts.insert(0, expr.id)
        return parts

    aliases: set = set()

    def handle(parts):
        return bool(parts) and (parts[0] in aliases or parts[0].casefold() in _HOST_API_ROOTS
                                or _words(parts[-1]) & _DOC_APP_WORDS or any(_words(p) & _DOC_WORDS for p in parts))

    nodes = sorted((n for n in ast.walk(tree) if isinstance(n, (ast.Assign, ast.AnnAssign, ast.Call))),
                   key=lambda n: (n.lineno, n.col_offset))
    for node in nodes:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            value = node.value
            is_handle = isinstance(value, (ast.Name, ast.Attribute)) and handle(chain(value))
            for target in targets:
                if isinstance(target, ast.Name):
                    (aliases.add if is_handle else aliases.discard)(target.id)  # reassignment drops an alias
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and _words(func.attr) & _HOST_DESTRUCTIVE_WORDS and handle(chain(func.value)):
            return True
        if isinstance(func, ast.Name) and func.id in _PY_DYNAMIC:
            first = node.args[0] if node.args else None
            if not (isinstance(first, ast.Constant) and isinstance(first.value, str)):
                return True  # code built at run time
            if _python_risky(first.value):  # the code exec runs, judged the same way (unparsed asks)
                return True
        if isinstance(func, ast.Name) and func.id == "getattr" and len(node.args) >= 2:
            name = node.args[1]
            if not (isinstance(name, ast.Constant) and isinstance(name.value, str)) or \
                    _words(name.value) & _HOST_DESTRUCTIVE_WORDS:
                return True
    return False


_CS_REFLECTION = frozenset({"GetMethod", "GetMethods", "InvokeMember", "GetProperty", "GetField"})
_CS_UNRESOLVED = frozenset({"CreateDelegate", "Compile", "Lambda", "DynamicInvoke"})
_CS_PARSER = []  # the one tree-sitter C# parser, made on first use


def _csharp_parser():
    if not _CS_PARSER:
        from tree_sitter import Language, Parser  # noqa: PLC0415 - host-code payloads only
        import tree_sitter_c_sharp  # noqa: PLC0415
        _CS_PARSER.append(Parser(Language(tree_sitter_c_sharp.language())))
    return _CS_PARSER[0]


def _csharp_risky(code: str) -> bool:
    """C# host code judged on its tree-sitter syntax tree (tree-sitter-c-sharp, imported only for a host-code payload):
    a destructive method on a document or application handle (receivers, aliases in source order with reassignment,
    interpolation holes as code, literal and verbatim text not), reflection that names its method at run time or names
    a destructive one, and unresolved delegates (CreateDelegate, Expression.Lambda/Compile, dynamic). Code the parser
    does not accept, or a missing parser, asks (fail closed)."""
    body = code.rstrip().rstrip(";")
    head, _, tail = body.rpartition(";")
    # C# script form: statements, and a last expression (its result) that may stand without a semicolon
    forms = (code, body + ";", "_ = (%s);" % body, "%s; _ = (%s);" % (head, tail) if head else body)
    try:
        tree = None
        for form in forms:
            tree = _csharp_parser().parse(form.encode("utf-8"))
            if not tree.root_node.has_error:
                break
    except ImportError as missing:  # the parser is not installed here: nothing is judged blind
        return bool(missing)
    if tree.root_node.has_error:
        return True

    def text(node):
        return node.text.decode("utf-8", "replace")

    def chain(node):
        parts = []
        while node is not None:
            if node.type == "member_access_expression":
                parts.insert(0, text(node.child_by_field_name("name")))
                node = node.child_by_field_name("expression")
            elif node.type == "invocation_expression":
                node = node.child_by_field_name("function")
            elif node.type in ("element_access_expression", "parenthesized_expression", "cast_expression"):
                node = node.child_by_field_name("expression") or node.named_children[-1]
            elif node.type in ("identifier", "this_expression", "base_expression"):
                parts.insert(0, text(node))
                return parts
            else:
                return parts
        return parts

    aliases: set = set()

    def handle(parts):
        return bool(parts) and (parts[0] in aliases or parts[0].casefold() in _HOST_API_ROOTS
                                or _words(parts[-1]) & _DOC_APP_WORDS or any(_words(p) & _DOC_WORDS for p in parts))

    def bind(name, value):
        dotted = value is not None and value.type in ("identifier", "member_access_expression")
        (aliases.add if dotted and handle(chain(value)) else aliases.discard)(name)

    def literal(node):
        return node.type in ("string_literal", "verbatim_string_literal", "raw_string_literal")

    stack = [tree.root_node]
    while stack:  # depth first, in source order
        node = stack.pop()
        stack.extend(reversed(node.children))
        if node.type == "variable_declarator" and node.named_children:
            name = node.child_by_field_name("name")
            values = [child for child in node.named_children if child != name]
            bind(text(name), values[-1] if values else None)
        elif node.type == "assignment_expression":
            left = node.child_by_field_name("left")
            if left is not None and left.type == "identifier":
                bind(text(left), node.child_by_field_name("right"))
        elif node.type in ("variable_declaration", "parameter"):
            kind = node.child_by_field_name("type")
            if kind is not None and text(kind) == "dynamic":
                return True  # a dynamic handle can call anything
        elif node.type == "invocation_expression":
            function = node.child_by_field_name("function")
            if function is None or function.type != "member_access_expression":
                continue
            method = text(function.child_by_field_name("name"))
            if _words(method) & _HOST_DESTRUCTIVE_WORDS and handle(chain(function.child_by_field_name("expression"))):
                return True
            if method in _CS_UNRESOLVED:
                return True
            if method in _CS_REFLECTION:
                arguments = node.child_by_field_name("arguments")
                first = arguments.named_children[0].named_children[0] if arguments and arguments.named_children \
                    and arguments.named_children[0].named_children else None
                if first is None or not literal(first) or _words(text(first)) & _HOST_DESTRUCTIVE_WORDS:
                    return True
    return False


# MAXScript has no maintained tree-sitter grammar (checked 2026-12-11: none on PyPI or in the tree-sitter grammar
# lists). Its rules judge what they can see; a script that runs other code they cannot see through asks.
_MAXSCRIPT_OPAQUE = re.compile(r"(?i)\b(?:execute|fileIn|python\.(?:Execute|ExecuteFile|import)|DOSCommand|"
                               r"HiddenDOSCommand|ShellLaunch|dotNetObject|dotNetClass|callbacks\.addScript|"
                               r"evalMAXScript|readValue)\b")


def _maxscript_unclassifiable(code: str) -> bool:
    """Fail closed: unbalanced strings, comments or brackets (the rules cannot tell code from text), or a call that
    runs code they cannot see (execute, fileIn, python.Execute, DOS/shell, .NET, callbacks)."""
    body = re.sub(r"/\*.*?\*/", " ", _COMMENTS["maxscript"].sub(" ", _STRING_LITERAL.sub('""', code)), flags=re.S)
    if body.count('"') % 2 or "/*" in body or body.count("(") != body.count(")") or \
            body.count("[") != body.count("]"):
        return True
    return bool(_MAXSCRIPT_OPAQUE.search(_COMMENTS["maxscript"].sub(" ", code)))


def _risky_host_write(data, language: str = "") -> bool:
    """A host write that deletes, saves, closes, syncs or resets the document or application, or calls a method it
    names at run time. Plain edits, a committed transaction and ordinary collection or window calls are not."""
    strings = list(_strings(data))
    # an engine or operation id it runs (rhino.delete_objects, revit.save_as) is the program's own action
    operation = any(_OPERATION_ID.fullmatch(value) and _words(value.rsplit(".", 1)[1]) & _HOST_DESTRUCTIVE_WORDS
                    for value in strings)
    if language == "python":  # a real parser (stdlib ast): code that does not parse asks
        return bool(operation or any(_python_risky(value) for _key, value in _code_items(data)))
    if language == "csharp":  # a real parser (tree-sitter-c-sharp): code that does not parse asks
        return bool(operation or any(_csharp_risky(value) for _key, value in _code_items(data)))
    if language == "maxscript" and any(_maxscript_unclassifiable(value) for _key, value in _code_items(data)):
        return True  # no maintained MAXScript grammar: what the rules cannot see through asks
    raw = "\n".join(strings)
    comment = _COMMENTS.get(language, _COMMENTS[""])
    code = comment.sub(" ", raw)  # a dynamic call's literal argument is still read below
    calls = comment.sub(" ", _STRING_LITERAL.sub('""', raw))  # strings first: a marker inside a literal is not one
    return bool(operation or _MAX_SCENE.search(calls) or _destructive_call(calls) or _dynamic_call(code)
                or _UNRESOLVED_DELEGATE.search(calls))


# Set while an Allowed Revit command runs whose words mark it for the Revit effect check (B11's bridge reads it).
EFFECT_CHECK = contextvars.ContextVar("archhub_effect_check")  # read as EFFECT_CHECK.get(False)


def _host_engine_kind(engine: str, params) -> str:
    """read or write, from the declared broker and host-tool rows; an engine declared both ways (max.exec ping and
    exec) writes when it carries code, and an undeclared host engine counts as a write (fail closed)."""
    from .host_brokers import BROKER_ACTIONS  # noqa: PLC0415 - the effect boundary only
    from .native_host_tools import HOST_TOOLS  # noqa: PLC0415
    kinds = {spec.get("kind") for spec in (*BROKER_ACTIONS, *HOST_TOOLS) if spec.get("engine") == engine} - {None}
    if kinds == {"read"}:
        return "read"
    if kinds == {"read", "write"} and not any(str(params.get(key) or "").strip() for key in ("code", "script")):
        return "read"
    return "write"


def host_engine_hold(name, params, environment=None) -> str:
    """The shared effect boundary's one judgment of a host engine (enforce.guard_effect, every route): '' runs it;
    'refuse:<rule>' and 'card:<rule>' stop it before the program is touched; 'effect_check' runs it marked for Revit's
    effect check. The engine's own program is the host: a 'host' parameter naming another one is refused. An Approve
    release, or a route the one decision already admitted (_RELEASING), passes. The engine keeps its own permission
    check (host_effects switch or his Allowed)."""
    params = params if isinstance(params, dict) else {}
    engine = str(name or "")
    from .host_brokers import HOST_EFFECT_PROGRAMS  # noqa: PLC0415 - the effect boundary only
    if engine == "host.exec":
        inner = str(params.get("engine") or "")
        program = _program_key(inner.split(".")[0] if "." in inner else params.get("host"))
    else:
        program = _program_key(engine.split(".")[0]) if "." in engine else ""
    if program not in HOST_EFFECT_PROGRAMS:
        return ""
    # A preview is never an execution, even inside a previously admitted effect.
    if program == "revit" and any(params.get(key) for key in ("preview", "dry_run", "dryRun")):
        return "refuse:live-host-preview"
    if program == "revit":  # a sync to central is refused outright, never held on a card he would approve for nothing
        from .clean_revit_adapter import refuse_central_sync  # noqa: PLC0415 - the effect boundary only
        for _key, code in _code_items(params):
            refuse_central_sync(code)
    if _RELEASING.get(False):
        return ""
    if params.get("host") and _program_key(params["host"]) != program:
        return "refuse:host-mismatch"
    environment = os.environ if environment is None else environment
    if host_switch(program, environment) is False:
        return "refuse:host-off"
    permissions = read_permissions(environment)
    strictest = _strictest(permissions, {engine.casefold(), program, HOST_EFFECT_PROGRAMS[program].casefold()})
    if strictest == "Off":
        return "refuse:tool-off"
    if _host_engine_kind(engine if engine != "host.exec" else str(params.get("engine") or engine), params) == "read":
        return ""
    document = RUN_DOCUMENT.get()
    mode = approval_scope(document, environment)["mode"] if document else permissions["runMode"]
    if strictest == "Ask" and mode != "Run without asking":
        return "card:tool-ask"
    route = host_effect_route(program, params, mode, engine if engine != "host.exec" else str(params.get("engine") or ""))
    return "card:risky-action" if route == "risky-action" else route


# Work inside the open Revit model needs no approval (founder 2026-12-22 and 2026-12-23). A script stays inside the
# model unless it names one of these: files, other programs, the network, reflection, saving, exporting, printing,
# opening or closing models, the central model, the shared parameter file, or a dialog that waits for him.
# Bringing a file into the open model (a family, an image, a link) changes only that model: it is model work.
_REVIT_OUTSIDE = re.compile(
    r"\b(?:File|Directory|FileInfo|DirectoryInfo|DriveInfo|FileStream|Stream(?:Reader|Writer)|Process|ProcessStartInfo|"
    r"Http\w*|Web(?:Client|Request|Socket)|\w*Web(?:Request|Response)|\w*Socket|TcpClient|UdpClient|SmtpClient|Registry\w*|Environment|Marshal|"
    r"Activator|AppDomain|Assembly|Reflection|(?:Method|Property|Field)Info|GetMethods?|GetConstructors?|GetMembers?|"
    r"InvokeMember|dynamic|unsafe|extern|DllImport|Thread|ThreadPool|Task|Timer|"
    r"PostCommand|PostRequestFor\w*|\w*Export\w*|Print\w*|SubmitPrint|\w*Central\w*|\w*Relinquish\w*|\w*Transmission\w*|"
    r"Enable\w*Worksharing|ReloadLatest|CreateNewLocal|Open\w*Document(?:File)?|New\w*Document|LoadAddIns?|"
    r"\w*SharedParameter(?:s?Filename|File)|ExtractPartAtom\w*|External(?:Event|Service)\w*|UpdaterRegistry|\w*Dialog\w*|"
    r"MessageBox|PromptFor\w*|PromptToPlace\w*|Checkout\w*|CopyModel|\w*Delegate|"
    r"Set\w*(?:Path|Paths|Folder)|Register\w*|Unregister\w*)\b"
    r"|\.\s*(?:Save|Pick|Publish)\w*|\bClose\w*\s*\(|\.\s*Close\b|\bType\s*\.\s*Get|::|\\[uU]"
    r"|\.\s*\w+(?:ed|ing)\s*\+=|^[ \t]*#", re.M)
# Named like the above, but they only read or build text.
_REVIT_HARMLESS = re.compile(
    r"(?:global\s*::\s*)?\bRevitMCPCore\s*\.\s*RevitIds\b|(?:\bSystem\s*\.\s*)?\bEnvironment\s*\.\s*NewLine\b|"
    r"\bGetWorksharingCentralModelPath\b|"
    r"\bSystem\s*\.\s*IO\s*\.\s*Path\s*\.\s*(?:GetFileName|GetFileNameWithoutExtension|GetExtension|GetDirectoryName|Combine)\b")
_REVIT_INSIDE_NAMES = re.compile(
    r"(?:System(?:\.(?:Linq|Random|Collections|Text|Globalization|Math|String\w*|Guid|Convert|DateTime|TimeSpan|Object|Int32|Int64|"
    r"Double|Boolean|Func|Action|Tuple|Enum|Array|Diagnostics\.Stopwatch|\w*Exception)(?:\.\w+)*)?"
    r"|Autodesk\.Revit\.(?:DB|UI|ApplicationServices|Creation|Exceptions)(?:\.\w+)*)")
def _only_what_runs(token):
    """A comment and a plain text run nothing; of a filled text ($"...{x}...") only what stands in the braces does."""
    text = token[0]
    if token['note']:
        return ' '
    if '$' not in text[:2]:
        return '""'
    bare = text.replace('{{', '').replace('}}', '')
    return text if re.search(r'\{[^{}]*\{', bare) else '(' + ' ; '.join(re.findall(r'\{([^{}]*)\}', bare)) + ')'


def _ends_inside(token):
    """A filled text that seems to end inside its own braces: where it really ends is unclear."""
    bare = token[0].replace('{{', '').replace('}}', '')
    return '$' in token[0][:2] and (bare.count('{') != bare.count('}') or re.search(r"\{[^{}]*(?:'|/[*/])", bare))


def _without_form_close(code):
    """`form.Close();` closes a window: every use of the name is a member of it or a new Form or Window.

    A name the script declares, casts, receives or iterates into could be a model, and Close saves it.
    """
    own = r'\s*(?:\.|=\s*new\s+(?:\w+\s*\.\s*)*\w*(?:Form|Window)\s*\()'
    for name in ('form', 'dialog', 'window'):
        if all(re.compile(own).match(code, use.end()) for use in re.finditer(rf'\b{name}\b', code)):
            code = re.sub(rf'\b{name}\s*\.\s*Close\s*\(\s*\)', lambda call: call[0]
                          if call.string[:call.start()].rstrip().endswith('.') else name + '.Shut()', code)
    return code


def stays_in_revit_model(code) -> bool:
    """This Revit script reads or changes only the open model: nothing outside it is named."""
    import unicodedata
    from .clean_revit_adapter import _CS_NESTED_TEXT, _CS_TOKEN
    code = re.sub('\r\n?|[\x85\u2028\u2029]', '\n', str(code or ''))
    if not code.strip() or any(unicodedata.category(c) == 'Cf' for c in code):
        return False
    if not _CS_NESTED_TEXT.search(code) and not any(map(_ends_inside, _CS_TOKEN.finditer(code))):
        code = _CS_TOKEN.sub(_only_what_runs, code)  # else where a text ends is unclear, so every word counts
    code = re.sub(r'@(?=\w)', '', code)  # @Name is Name
    code = _REVIT_HARMLESS.sub('Harmless', code)
    if _REVIT_OUTSIDE.search(_without_form_close(code)):
        return False
    if (re.search(r'\b(?:GetType|typeof)\s*\(', code)
            and re.search(r'\bGet(?:Propert(?:y|ies)|Events?|Runtime\w*)\s*\(', code)
            or re.search(r'\bGetType\s*\(', code) and re.search(r'\bGetFields?\s*\(', code)):
        return False  # reflection: what runs is not seen
    names = re.findall(r'\busing\s+(?:static\s+)?(?:\w+\s*=\s*)?([A-Za-z_][\w.\s]*?)\s*;', code)
    names += re.findall(r'(?<![\w.])((?:System|Microsoft|Windows|Autodesk|RevitMCPCore|Newtonsoft)(?:\s*\.\s*\w+)+)', code)
    names += re.findall(r'\bnew\s+([A-Za-z_]\w*(?:\s*\.\s*\w+)+)\s*[({\[<]', code)  # another add-in's class by its full name
    return all(_REVIT_INSIDE_NAMES.fullmatch(re.sub(r'\s+', '', found)) for found in names)


def host_effect_route(host, data, run_mode, language_engine: str = "") -> str:
    """The one risky decision every Allowed or Approved-up-front host effect passes (coordinator e81cf):
    '' runs it; 'risky-action' holds it on the Approve card; 'effect_check' runs a typed Revit verb (no script in the
    call) marked for Revit's effect check. A Revit script cards like every program (effects review 853be2354b30 #3,
    accepted for scripts only by the design owner). Run without asking skips it. A Revit edit that stays inside the
    open model and deletes nothing runs too."""
    engine = str(data.get("engine") or "") if isinstance(data, dict) else ""
    if run_mode_name(run_mode) == "Run without asking":
        return ""
    scripts = list(_code_items(data))
    if _program_key(host) == "revit" and scripts:
        # Judge the whole script before dispatch, not after a live rollback probe. New/open documents,
        # imports and links change host state even without SaveAs or a transaction on the active document.
        # An edit inside the open model runs as well: it has a transaction to edit in (without one a script that is
        # not a read can only reach past the model), names nothing outside it and deletes, saves or syncs nothing.
        # Ask me and Plan only keep their old answer.
        from .clean_revit_adapter import _CS_TOKEN
        model_work = run_mode_name(run_mode) not in ("Ask me", "Plan only")
        edits = isinstance(data, dict) and data.get("transaction") is not False
        return "" if all(_read_only_host_code({"code": code}) or model_work
                         and (edits or re.search(r"\bnew\s+Transaction\s*\(", _CS_TOKEN.sub(" ", code)))
                         and stays_in_revit_model(code) and not _risky_host_write({"code": code}, "csharp")
                         for _key, code in scripts) else "risky-action"
    if not _risky_host_write(
            data, _script_language(_program_key(host), engine or language_engine)):
        return ""
    return "effect_check" if _program_key(host) == "revit" and not any(_code_items(data)) else "risky-action"
APPROVAL_SETTINGS_NODE = {"id": "settings.approvals", "params": {"run_mode": "Run, ask for risky"}}
DEFAULT_RUN_MODE = APPROVAL_SETTINGS_NODE["params"]["run_mode"]
_LEGACY_RUN_MODES = {"Ask first": "Ask me", "Accept edits": "Run, ask for risky"}
RUN_MODE_ROW = "Agents.Run mode"          # the scope-chain id (settings_owner.AGENT_SETTINGS 'runMode')
RUN_MODE_KEY = "agents.runMode"           # its Everywhere storage key in settings.json
RUN_MODE_LOCK_KEY = "agents.runModeLocked"
APPROVAL_LEVELS = ("Everywhere", "Project", "Session")
TOOL_MODES = ("Off", "Ask", "Allowed")


def run_mode_name(value) -> str:
    """A run mode in today's words (the 0.x names map over), or '' when it is not one."""
    value = _LEGACY_RUN_MODES.get(value, value) if type(value) is str else ""
    return value if value in RUN_MODES else ""
# Workspace rules are Settings the founder edits and controls (2026-11-25: "اليوزر يعرف يعدلها ويتحكم فيها" and
# "وليها كونفيجيوريشنز"): each has its Office standard id, On/Off, what happens on a violation, which agents it
# applies to, and its own parameters, as the GOVERNANCE sheet rows do.
WORKSPACE_RULES = {"loose-root-file": {
    "standard": "FOLDERS-02",
    "title": "No loose files at a governed folder's root; work goes in its _WIP folder",
    "params": {"rootFiles": "README.md, REGISTER.md",
               "scratchInSourceRoot": "_*, *.log, *.tmp, *.bak, *.diff, *.patch, *.py, *.ps1, *.cmd, *.bat, *.out, *.txt"}}}
RULE_MODES = ("On", "Off")
RULE_VIOLATIONS = ("Refuse", "Ask", "Note")


def _rule_default(rule_id):
    return {"state": "On", "onViolation": "Refuse", "appliesTo": "All agents",
            "params": dict(WORKSPACE_RULES[rule_id]["params"])}


def _checked_rule(rule_id, value):
    if rule_id not in WORKSPACE_RULES:
        raise ValueError("Unknown workspace rule: %s." % rule_id)
    if value in RULE_MODES:  # shorthand: only the switch
        value = {"state": value}
    if type(value) is not dict or set(value) - {"state", "onViolation", "appliesTo", "params"}:
        raise ValueError("A workspace rule has a state, what happens on a violation, who it applies to and parameters.")
    rule = {**_rule_default(rule_id), **value}
    rule["params"] = {**_rule_default(rule_id)["params"], **(value.get("params") or {})}
    if rule["state"] not in RULE_MODES or rule["onViolation"] not in RULE_VIOLATIONS:
        raise ValueError("A rule is On or Off, and a violation is refused, asked about or noted.")
    if (type(rule["appliesTo"]) is not str or not rule["appliesTo"].strip() or len(rule["appliesTo"]) > 400
            or any(k not in WORKSPACE_RULES[rule_id]["params"] or type(v) is not str or len(v) > 1000
                   for k, v in rule["params"].items())):
        raise ValueError("Who a rule applies to, and each of its parameters, is short text.")
    return rule


def _rule_applies(rule, vendor) -> bool:
    who = rule["appliesTo"].strip()
    return who.casefold() == "all agents" or vendor.casefold() in {w.strip().casefold() for w in who.split(",")}
# permissions.json: tool modes, workspace rules, Review before sharing and the remembered Always-allow rules. The run
# mode left this file for the scope chain (D-056); a 0.x file's runMode is still read until the next write moves it.
ACTION_CLASSES = ("read", "local write", "host-model read", "host-model write", "send", "publish", "delete", "spend")
STANDING_SIGNATURE = "standingSignature"
DEFAULT_PERMISSIONS = {"tools": {}, "rules": {}, "reviewBeforeSharing": True, "allow": [], "standing": {}}


def checked_standing(value):
    if type(value) is not dict or set(value) - {"General", "Workspace", "Project"}:
        raise ValueError("Standing approvals use General, Workspace and Project scopes.")
    def policy(rows):
        if (type(rows) is not dict or set(rows) - set(ACTION_CLASSES)
                or any(mode not in ("Allow", "Ask") for mode in rows.values())):
            raise ValueError("Each action class is Allow, Ask or inherited.")
        return dict(rows)
    result = {"General": policy(value.get("General", {}))}
    for level in ("Workspace", "Project"):
        rows = value.get(level, {})
        if type(rows) is not dict or len(rows) > 500 or any(type(key) is not str or not key or len(key) > 400 for key in rows):
            raise ValueError("Name a registered folder for each scoped approval.")
        result[level] = {key: policy(row) for key, row in rows.items()}
    return result
_ROUTINE = ("read", "write", "shell", "other")
_ALLOW_RULE_KEYS = {"id", "scope", "owner", "ownerName", "tool", "target", "label", "at"}


def _settings_dir(environment) -> Path:
    return state_directory(environment) / "settings"


def _json_object(path: Path) -> dict:
    try:
        held = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return held if type(held) is dict else {}


def _checked_allow(rules) -> list:
    if type(rules) is not list or len(rules) > 500:
        raise ValueError("Always-allow rules are a list.")
    for rule in rules:
        if (type(rule) is not dict or set(rule) - _ALLOW_RULE_KEYS or rule.get("scope") not in ("Project", "Session")
                or any(type(rule.get(key)) is not str or len(rule.get(key)) > 400 for key in _ALLOW_RULE_KEYS)
                or not rule["id"] or not rule["owner"] or not rule["tool"]):
            raise ValueError("An Always-allow rule names its project or session, one tool and its target.")
    return [dict(rule) for rule in rules]


def checked_permissions(values) -> dict:
    """The permissions parameters, validated; raises ValueError naming what is wrong."""
    if type(values) is not dict or set(values) - set(DEFAULT_PERMISSIONS) - {"runMode", TOOLS_SIGNATURE, TOOLS_VERSION,
                                                                             TOOLS_MIGRATED, STANDING_SIGNATURE}:
        raise ValueError("Permissions are tool modes, workspace rules and Always-allow rules.")
    legacy = values.get("runMode")
    if legacy is not None and not run_mode_name(legacy):
        raise ValueError("Choose Ask me, Run, ask for risky, Run without asking or Plan only.")
    values = {**DEFAULT_PERMISSIONS, **values}
    tools = values["tools"]
    if type(values["reviewBeforeSharing"]) is not bool:
        raise ValueError("Review before sharing is on or off.")
    if (type(tools) is not dict or len(tools) > 200
            or any(type(k) is not str or not k.strip() or len(k) > 200 or v not in TOOL_MODES for k, v in tools.items())):
        raise ValueError("Each tool mode is a tool name (or pattern) set to Off, Ask or Allowed.")
    rules = values["rules"]
    if type(rules) is not dict:
        raise ValueError("Workspace rules are a list of rules.")
    checked = {key: _checked_rule(key, value) for key, value in rules.items()}
    return {"tools": dict(tools), "reviewBeforeSharing": values["reviewBeforeSharing"],
            "rules": {key: checked.get(key) or _rule_default(key) for key in WORKSPACE_RULES},
            "allow": _checked_allow(values["allow"]), "standing": checked_standing(values["standing"]),
            **({"runMode": run_mode_name(legacy)} if legacy else {})}


# Tool modes count only when the Studio settings route (setPermissions, behind its session token) wrote them: that
# route signs them with this install's key, kept in the credential store and never in a settings file. A rule written
# into the file any other way has no valid signature, so its Allowed is ignored (an unsigned Off or Ask only tightens).
TOOLS_SIGNATURE = "toolsSignature"
TOOL_MODES_PROVIDER = "archhub-tool-modes"
TOOLS_VERSION = "toolsVersion"  # signed with the tools; rises on every signed save
TOOLS_VERSION_PROVIDER = "archhub-tool-modes-version"
TOOLS_MIGRATED = "toolsMigrated"  # the startup migration ran: never again, whatever the credential store holds
_PERMISSIONS_STORE = "perm" "issions.json"  # split so the store's own name in this source reads as no write to it


def tool_modes_providers(settings_dir: Path) -> tuple[str, str]:
    """(key, version floor) credential names for this profile. The credential store is one per Windows user while the
    store file is per profile: unscoped, another profile's save raised the shared floor and dropped his Allowed."""
    scope = hashlib.sha256(os.path.normcase(os.path.abspath(str(settings_dir))).encode("utf-8")).hexdigest()[:16]
    return TOOL_MODES_PROVIDER + "-" + scope, TOOLS_VERSION_PROVIDER + "-" + scope


def _credential(name: str, legacy: str):
    """This profile's credential; until the profile first saves under its own name, the unscoped one from before
    (so a file signed by an earlier build still verifies after the update). Nothing writes the unscoped names now."""
    from app import secrets_store  # noqa: PLC0415 - the one credential owner
    held = secrets_store.load_api_key(name)
    return held if held is not None else secrets_store.load_api_key(legacy)


def _tool_modes_key(create: bool, settings_dir: Path) -> bytes:
    from app import secrets_store  # noqa: PLC0415 - the one credential owner
    name = tool_modes_providers(settings_dir)[0]
    key = secrets_store.load_api_key(name) if create else _credential(name, TOOL_MODES_PROVIDER)
    if (type(key) is not str or len(key) < 32) and create:
        key = secrets.token_urlsafe(32)
        secrets_store.save_api_key(name, key)
        key = secrets_store.load_api_key(name)
    if type(key) is not str or len(key) < 32:
        raise ValueError("The Settings > Hooks key is not in the credential store.")
    return key.encode("utf-8")


def _tools_signature(tools: dict, settings_dir: Path, create: bool = False, version: int = 0) -> str:
    # Version 0 is a copy signed before versions existed: its body is the tools alone.
    body = json.dumps({"tools": tools, "version": version} if version else tools, sort_keys=True, ensure_ascii=False)
    return hmac.new(_tool_modes_key(create, settings_dir), body.encode("utf-8"), "sha256").hexdigest()


def _tools_version_floor(settings_dir: Path) -> int:
    """The newest signed version the settings route wrote for this profile: an older signed copy put back is stale."""
    held = _credential(tool_modes_providers(settings_dir)[1], TOOLS_VERSION_PROVIDER)
    return int(held) if type(held) is str and held.isdigit() else 0


def _signed_tools(tools: dict, signature, version, settings_dir: Path) -> bool:
    try:
        return (type(version) is int and version >= _tools_version_floor(settings_dir) and type(signature) is str
                and hmac.compare_digest(signature, _tools_signature(tools, settings_dir, version=version)))
    except Exception:  # noqa: BLE001 - no readable key: nothing is signed
        return False


def _stored_permissions(path: Path, verify: bool = True, *, read_only=False) -> dict:
    try:
        held = json.loads(path.read_text(encoding="utf-8"))
        values = checked_permissions(held)
    except (OSError, ValueError, TypeError):
        return checked_permissions({})
    if read_only:
        values["tools"] = {name: mode for name, mode in values["tools"].items() if mode != "Allowed"}
    elif verify and values["tools"] and not _signed_tools(values["tools"], held.get(TOOLS_SIGNATURE),
                                                        held.get(TOOLS_VERSION, 0), path.parent):
        values["tools"] = {name: mode for name, mode in values["tools"].items() if mode != "Allowed"}
    if verify and any(values["standing"].values()) and not _signed_tools({"standing": values["standing"]}, held.get(STANDING_SIGNATURE),
                                     held.get(TOOLS_VERSION, 0), path.parent):
        # Unsigned policy may tighten, never grant authority. The same Settings signing key owns both.
        values["standing"] = {level: ({key: mode for key, mode in rows.items() if mode == "Ask"}
                              if level == "General" else {owner: {key: mode for key, mode in row.items() if mode == "Ask"}
                                                         for owner, row in rows.items()})
                              for level, rows in values["standing"].items()}
    return values


def everywhere_run_mode(settings_dir: Path) -> tuple[str, bool]:
    """(Everywhere run mode, locked). A 0.x permissions.json runMode counts until it is moved."""
    held = _json_object(settings_dir / "settings.json")
    legacy = _json_object(settings_dir / "permissions.json").get("runMode")
    return (run_mode_name(held.get(RUN_MODE_KEY)) or run_mode_name(legacy) or DEFAULT_RUN_MODE,
            held.get(RUN_MODE_LOCK_KEY) is True)


def resolve_run_mode(everywhere: str, locked: bool, project: str = "", session: str = "") -> tuple[str, str]:
    """(run mode, deciding level): the narrowest level that holds a value wins; a locked Everywhere wins over both."""
    if not locked and run_mode_name(session):
        return run_mode_name(session), "Session"
    if not locked and run_mode_name(project):
        return run_mode_name(project), "Project"
    return everywhere, "Everywhere"


def _project_row(rows, project="", path=None):
    """The registered project (workspaces.json row) by its id, else the one whose folder holds `path` (deepest wins)."""
    rows = [r for r in rows if isinstance(r, dict)]
    if project:
        return next((r for r in rows if r.get("root_id", r.get("id")) == project), None)
    if path is None:
        return None
    holding = [r for r in rows if r.get("path") and _under(Path(path), Path(r["path"]))]
    return max(holding, key=lambda r: len(str(r["path"])), default=None)


def approval_scope(document, environment, path=None) -> dict:
    """The run mode deciding for a call in this session file (None: no session), with its level, session and project.
    A call with no session file belongs to the registered project whose folder it works in (`path`).
    Only a session document (a dict) or None: anything else refuses (fail closed), never a guessed mode."""
    if document is not None and not isinstance(document, dict):
        raise TypeError("The run mode needs the session document.")
    folder = _settings_dir(environment)
    everywhere, locked = everywhere_run_mode(folder)
    props = (document or {}).get("properties") if isinstance((document or {}).get("properties"), dict) else {}
    own = (props.get("settings") or {}).get(RUN_MODE_ROW) if isinstance(props.get("settings"), dict) else ""
    project = str(props.get("project") or "")
    held, name = "", ""  # a plain name only: a project no longer registered has none, never its id
    if project or path is not None:
        row = _project_row(_json_object(folder / "workspaces.json").get("roots") or [], project, path)
        if row:
            project = str(row.get("root_id", row.get("id")) or project)
            name = str(row.get("label") or row.get("name") or Path(str(row.get("path") or "")).name)
            if not locked and isinstance(row.get("settings"), dict):
                held = row["settings"].get(RUN_MODE_ROW) or ""
    mode, level = resolve_run_mode(everywhere, locked, held, own)
    return {"mode": mode, "level": level, "session": str((document or {}).get("id") or ""), "project": project,
            "sessionName": str((document or {}).get("title") or ""), "projectName": name}


_LEGACY_TOOL_MODES = {"allow": "Allowed", "ask": "Ask", "deny": "Off", "off": "Off"}


def _legacy_tool_modes(settings_dir: Path) -> dict:
    """His per-tool choices saved by the 0.x app (tool_policies in the profile's settings.json: revit_execute_csharp
    allow ...). Founder 2026-12-01: his Allowed reached disk there and was never read; it counts as his tool modes
    until Settings > Hooks saves for the first time, and that save carries them into the one file it owns."""
    held = _json_object(settings_dir.parent / "settings.json").get("tool_policies")
    if type(held) is not dict:
        return {}
    return {str(name)[:200]: _LEGACY_TOOL_MODES[str(mode).casefold()] for name, mode in list(held.items())[:200]
            if str(name).strip() and str(mode).casefold() in _LEGACY_TOOL_MODES}


SETTINGS_WRITER = "Settings > Hooks"  # the Studio settings route (setPermissions), behind its session token
TOOLS_MIGRATION = "first start"  # the app's own startup, once per install


def migrate_tool_modes(environment=None, capability=None) -> bool:
    """Once per install, on the app's own startup (the settings owner in the server process, never an agent path):
    sign the tool modes he already holds (the file's rules, or his 0.x tool_policies until the file exists), so his
    Allowed keeps working with no save. The marker is TOOLS_MIGRATED in the permissions store (a file agents may not
    write): a deleted signing key never re-runs it. From then on only the settings route signs. True when it ran.
    capability: the running server's own (D-085); without it nothing is signed."""
    environment = os.environ if environment is None else environment
    if not _holds_capability(capability, environment):
        raise PermissionError("Only ArchHub's running app signs tool modes.")
    folder = _settings_dir(environment)
    if _json_object(folder / _PERMISSIONS_STORE).get(TOOLS_MIGRATED) is True:
        return False  # ran before: never again
    held = _credential(tool_modes_providers(folder)[0], TOOL_MODES_PROVIDER)
    if type(held) is str and len(held) >= 32:  # signed by a build before the marker: mark it, sign nothing new
        write_permissions({TOOLS_MIGRATED: True}, environment, None, capability)
        return False
    tools = read_permissions(environment, None, TOOLS_MIGRATION)["tools"]
    write_permissions({"tools": tools, TOOLS_MIGRATED: True}, environment, None, capability)
    _tool_modes_key(True, folder)
    return True


def read_permissions(environment=None, path: Path | None = None, reader: str = "", *, read_only=False) -> dict:
    """Settings > Hooks parameters; a missing or broken file is the default (never blocks). runMode is the
    Everywhere level of the scope chain (settings.json beside this file); runModeLocked its lock.
    reader SETTINGS_WRITER: only the settings route shows his 0.x tool choices, which its first save signs.
    reader TOOLS_MIGRATION: the one-time startup migration reads his held tool modes as they are (unsigned)."""
    migration = reader == TOOLS_MIGRATION
    settings_route = reader == SETTINGS_WRITER or migration
    environment = os.environ if environment is None else environment
    path = path or _settings_dir(environment) / "permissions.json"
    # Allowed grants cannot admit anything extra on a read: Off and Ask take precedence and a plain read is
    # otherwise allowed. Drop those unused grants instead of cold-loading the vault and all keyring backends.
    # Effect decisions still verify both the signature and its anti-rollback floor on every call.
    values = _stored_permissions(path, not migration, read_only=read_only)
    if settings_route and not path.is_file():  # until Settings > Hooks first saves (then a removal sticks)
        values["tools"] = {**_legacy_tool_modes(path.parent), **values["tools"]}
    values.pop("runMode", None)
    values["runMode"], values["runModeLocked"] = everywhere_run_mode(path.parent)
    return values


def _set_everywhere(settings_dir: Path, changes: dict) -> None:
    """Everywhere's run mode and lock in settings.json, through its one JSON owner (atomic, same per-path lock)."""
    from .nograph_server import JsonFile
    JsonFile(settings_dir / "settings.json", {}).update(changes)


def write_permissions(changes, environment=None, path: Path | None = None, capability=None) -> dict:
    """capability: the running server's decision capability, which only the Studio settings route (and the startup
    migration) passes; only then may tool modes be set, and they are signed. A writer name grants nothing (D-085)."""
    environment = os.environ if environment is None else environment
    path = path or _settings_dir(environment) / "permissions.json"
    settings_route = _holds_capability(capability, store=path)   # the file must be in the served state folder
    if type(changes) is not dict:
        raise ValueError("Permissions are a run mode and a list of tool modes.")
    changes = dict(changes)
    for key in (TOOLS_SIGNATURE, TOOLS_VERSION, STANDING_SIGNATURE):
        changes.pop(key, None)
    if _link_inside(path, path.parent.parent):  # neither read nor written through a link
        raise OSError("The settings folder is reached through a link; nothing was written.")
    if path.is_file():  # settings this build can't read are never replaced by the defaults
        try:
            checked_permissions(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError, AttributeError) as unread:
            raise ValueError("Your saved permissions could not be read, so nothing was saved over them.") from unread
    raw = _json_object(path)  # the marker, once set, stays; only the settings route sets it
    migrated = raw.get(TOOLS_MIGRATED) is True or (changes.pop(TOOLS_MIGRATED, None) is True and settings_route)
    changes.pop(TOOLS_MIGRATED, None)
    if "tools" in changes and not settings_route:
        raise ValueError("Tool modes are set in Settings > Hooks.")
    if "standing" in changes and not settings_route:
        raise ValueError("Standing approvals are set in Settings > Agents > Approvals.")
    stored = _stored_permissions(path)
    if settings_route and not path.is_file():  # the first save carries his 0.x tool choices into this file
        stored["tools"] = {**_legacy_tool_modes(path.parent), **stored["tools"]}
    moved = {}
    if "runMode" in changes:
        moved[RUN_MODE_KEY] = run_mode_name(changes.pop("runMode"))
        if not moved[RUN_MODE_KEY]:
            raise ValueError("Choose Ask me, Run, ask for risky, Run without asking or Plan only.")
    elif stored.get("runMode") and not run_mode_name(_json_object(path.parent / "settings.json").get(RUN_MODE_KEY)):
        moved[RUN_MODE_KEY] = stored["runMode"]  # a 0.x run mode moves to the scope chain before this file drops it
    if "runModeLocked" in changes:
        moved[RUN_MODE_LOCK_KEY] = changes.pop("runModeLocked")
        if type(moved[RUN_MODE_LOCK_KEY]) is not bool:
            raise ValueError("The run mode lock is on or off.")
    held = {key: value for key, value in stored.items() if key != "runMode"}
    if type(changes.get("rules")) is dict:  # a partial rule edit keeps the rest of that rule
        merged = dict(held["rules"])
        for key, value in changes["rules"].items():
            if type(value) is dict and key in merged:
                value = {**merged[key], **value, "params": {**merged[key]["params"], **(value.get("params") or {})}}
            merged[key] = value
        changes = {**changes, "rules": merged}
    values = checked_permissions({**held, **changes})
    version = 0
    if values["tools"] or any(values["standing"].values()):
        held_version = raw.get(TOOLS_VERSION) if type(raw.get(TOOLS_VERSION)) is int else 0
        version = max(held_version, _tools_version_floor(path.parent)) + 1  # a copy signed before this save is stale after it
        values[TOOLS_VERSION] = version
        values[TOOLS_SIGNATURE] = _tools_signature(values["tools"], path.parent, create=True, version=version)
        values[STANDING_SIGNATURE] = _tools_signature({"standing": values["standing"]}, path.parent, create=True, version=version)
    if migrated:
        values[TOOLS_MIGRATED] = True
    if moved:  # the scope chain first: a refused settings.json write leaves permissions.json as it was
        _set_everywhere(path.parent, moved)
    path.parent.mkdir(parents=True, exist_ok=True)
    if _link_inside(path, path.parent.parent):
        raise OSError("The settings folder is reached through a link; nothing was written.")
    # a unique name, created exclusively: a link planted at a fixed temp name is never written through
    handle, name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(json.dumps(values, ensure_ascii=False))
        from .session_files import _metadata_io  # noqa: PLC0415 - the existing bounded wait on a scanner's hold
        _metadata_io(os.replace, temporary, path)  # a scanner opening the file just written refuses the swap a moment
    finally:
        _remove_owned(temporary, path.parent.parent, _temp_name(path))
    if version:  # after the file: a failed write never leaves the floor above the copy on disk
        from app import secrets_store  # noqa: PLC0415 - the one credential owner
        secrets_store.save_api_key(tool_modes_providers(path.parent)[1], str(version))
    return read_permissions(environment, path, SETTINGS_WRITER if settings_route else "")


def host_switch(host, environment=None):
    """His Settings > Agents > Programs switch for this host: True on, False explicitly Off, None not set.
    Off beats every Allowed rule; only an unset switch lets an Allowed rule fill in. A broken file reads as Off."""
    path = state_directory(environment) / "settings.json"
    if not path.exists():
        return None
    try:
        held = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return False  # fail closed: an unreadable switch file never lets an Allowed rule through
    switches = held.get("host_effects") if type(held) is dict else None
    value = switches.get(str(host)) if type(switches) is dict else None
    return value if type(value) is bool else None


def host_switched_off(names, environment=None) -> bool:
    """Some name of this call is a host whose switch is Off (a tool leaf counts by its host prefix: revit_open_document)."""
    hosts = {str(name).casefold() for name in names if name}
    hosts |= {name.split("__")[-1].split("_")[0] for name in hosts}
    return any(host_switch(host, environment) is False for host in hosts if host)


def tool_allowed(names, permissions=None, environment=None) -> bool:
    """His own Settings > Hooks choice: some name of this call (tool, its leaf, its program) is set to Allowed and none
    to Off. Founder 2026-12-01: his Allowed is his decision, so it runs with no card, host writes included."""
    permissions = permissions or read_permissions(environment)
    lowered = {str(name).casefold() for name in names if name}
    modes = [mode for pattern, mode in permissions["tools"].items()
             if any(fnmatch.fnmatchcase(name, pattern.casefold()) for name in lowered)]
    return "Allowed" in modes and "Off" not in modes


_PERMISSIONS_LOCK = threading.RLock()


def update_permissions(change, environment=None, path: Path | None = None) -> dict:
    """Read, change and write permissions.json as one step in this process (Always-allow rules from Approve and
    from Settings > Revoke land in the same file). change(held) returns only the keys it changes."""
    environment = os.environ if environment is None else environment
    path = path or _settings_dir(environment) / "permissions.json"
    with _PERMISSIONS_LOCK:
        return write_permissions(change(read_permissions(environment, path)), environment, path)



def set_standing_approval(level, owner, action, value, *, path=None, capability=None, environment=None):
    """One policy in the existing signed permissions owner; Inherit removes the override."""
    if level not in ("General", "Workspace", "Project") or action not in ACTION_CLASSES or value not in ("Allow", "Ask", "Inherit"):
        raise ValueError("Choose a scope, action class and Allow, Ask or Inherit.")
    path = path or _settings_dir(environment) / "permissions.json"
    roots = _json_object(path.parent / "workspaces.json").get("roots") or []
    if (level == "General" and owner or level != "General" and not _project_row(roots, owner)):
        raise ValueError("Choose a registered workspace or project.")
    with _PERMISSIONS_LOCK:
        standing = read_permissions(environment, path)["standing"]
        rows = standing["General"] if level == "General" else standing[level].setdefault(owner, {})
        if value == "Inherit":
            rows.pop(action, None)
        else:
            rows[action] = value
        return write_permissions({"standing": standing}, environment, path, capability)


def _registered_native_host_server(event, environment):
    """The native attachment and this install's registered connector, never tool arguments."""
    from .assistant_registration import preflight_install_connectors
    from .native_agent_mcp import _default_context
    from .native_workshop_profile import SERVER_NAME
    metadata = _default_context()
    if not event.get('session') or list(metadata.values()) != [event['session']]:
        return ''
    vendor = {'gemini-cli': 'gemini'}.get(event['vendor'], event['vendor'])
    ownership = preflight_install_connectors(environment, warning=lambda message: None)
    return SERVER_NAME if ownership.get(vendor) == 'current' else ''


def _native_host_dispatch_matches(event, environment):
    from .native_workshop_profile import SERVER_NAME
    dispatch = _HOST_DISPATCH.get()
    if dispatch is not None:
        return dispatch == (event.get('vendor'), event.get('session'), SERVER_NAME)
    server = _registered_native_host_server(event, environment)
    # This is the outer native dispatch namespace. Nested connector/tool/server hints cannot change it.
    pieces = event['tool'].split('__')
    return bool(server and len(pieces) == 3 and pieces[0] == 'mcp' and pieces[1] == server)


def _cloud_document_matches(project, path, metadata):
    """Explicit workspace bindings only; a cloud path alone never grants standing context."""
    from uuid import UUID
    path = path.replace('\\', '/').casefold()
    if any(part in ('.', '..') for part in path.split('/')):
        return False
    for prefix in project.get('cloud_paths') or []:
        if (isinstance(prefix, str) and prefix.casefold().startswith(('autodesk docs://', 'bim 360://'))
                and prefix.split('://', 1)[1].strip('/\\ ')
                and path.startswith(prefix.replace('\\', '/').casefold())):
            return True
    try:
        model = UUID(metadata.get('host_document_model_guid', ''))
        project_guid = metadata.get('host_document_project_guid')
        project_guid = UUID(project_guid) if project_guid else None
        if not model.int:
            return False
        for row in project.get('cloud_models') or []:
            if (isinstance(row, dict) and UUID(row.get('model_guid', '')) == model
                    and (not project_guid or not row.get('project_guid') or UUID(row['project_guid']) == project_guid)):
                return True
    except (ValueError, AttributeError, TypeError):
        return False
    return False


def _standing_context(event, scope, environment):
    from .settings_owner import read_workspace_roots
    roots = read_workspace_roots(_settings_dir(environment))
    path = _call_path(event)
    project = _project_row(roots, scope.get("project"), path)
    if not project or not project.get("path") or not _under(path, Path(project["path"])):
        # A native chat may live outside its project. Its existing document or explicit Workshop root binds only
        # host calls; an explicit destination or a different registered cwd remains the stronger boundary.
        document = session_document(event)[0]
        properties = (document or {}).get("properties")
        bound = properties.get("project") if isinstance(properties, dict) else None
        matches = [row for row in roots if isinstance(row, dict) and row.get("root_id", row.get("id")) == bound]
        if document is None:
            native = event.get("_session_file") or ("", {}, {})
            declaration = native[2] if not native[0] else {}  # a broken document must not fall back to a declaration
            name = declaration.get("project")
            matches = [row for row in roots if isinstance(row, dict) and isinstance(name, str) and name
                       and name in (row.get("root_id", row.get("id")), row.get("label"), row.get("name"))]
            if (declaration.get("native_session_id") != event.get("session") or len(matches) != 1
                    or not matches[0].get("path")
                    or not any(isinstance(raw, str) and Path(raw).is_absolute()
                               and Path(raw).resolve() == Path(matches[0]["path"]).resolve()
                               for raw in declaration.get("paths") or [])):
                return [], ""
            bound = matches[0].get("root_id", matches[0].get("id"))
        from .native_host_tools import HOST_TOOLS
        tool = event["tool"].casefold()
        leaf = tool.split("__")[-1]
        if leaf in ("revit_run", "autocad_run"):
            leaf = str(event["input"].get("tool") or "")
        engine = str(event["input"].get("engine") or event["input"].get("name") or "")
        declared_host = any(row["id"] == leaf or tool in ("host.exec", "connector.call") and row["engine"] == engine
                            for row in HOST_TOOLS)
        targets = ("file_path", "path", "filePath", "workdir", "cwd", "output_path", "destination", "target")
        if (not isinstance(bound, str) or not bound or (document is not None and bound != scope.get("project")) or len(matches) != 1
                or not matches[0].get("path")
                or matches[0].get("state") != "registered"
                or not _native_host_dispatch_matches(event, environment)
                or not declared_host
                or (_host_call_kind(event, "") != "host-model write" and not _revit_model_call(event))
                or _project_row(roots, path=Path(event["cwd"]).resolve())
                or any(part.get(key) for part in _call_parts(event["input"]) for key in targets)):
            return [], ""
        project = matches[0]
        # A Workshop project is intent, not the identity of the model currently open.
        # Outside-cwd standing authority also needs a known project-local host document.
        host_paths = []
        session_metadata = properties if isinstance(properties, dict) else {}
        for part in [*_call_parts(event['input']), properties if isinstance(properties, dict) else {}]:
            for key in ('host_document_path', 'document_path', 'model_path', 'document', 'host_document'):
                raw = part.get(key)
                if isinstance(raw, dict):
                    raw = raw.get('path') or raw.get('PathName')
                if raw:
                    if isinstance(raw, str) and raw.casefold().startswith(('autodesk docs://', 'bim 360://')):
                        if not _cloud_document_matches(project, raw, {**session_metadata, **part}):
                            return [], ''
                        host_paths.append(Path(project['path']).resolve())
                        continue
                    if not isinstance(raw, str) or not Path(raw).is_absolute():
                        return [], ''
                    try:
                        host_paths.append(Path(raw).resolve())
                    except (OSError, ValueError):
                        return [], ''
        if not host_paths or any(not _under(path, Path(project['path'])) for path in host_paths):
            return [], ''
    parents = [row for row in roots if isinstance(row, dict) and row.get("path")
               and _under(Path(project["path"]), Path(row["path"]))]
    parents.sort(key=lambda row: len(str(row["path"])))
    return [str(row.get("root_id", row.get("id")) or "") for row in parents], str(project.get("root_id", project.get("id")) or "")


# A transaction:false flag is not proof: free code can open another transaction or send data.
# Query/geometry calls are read-only; unknown code remains a host write. Typed reads use their broker contract.
_HOST_QUERY_CALLS = frozenset((
    "FilteredElementCollector OfClass OfCategory WhereElementIsNotElementType WhereElementIsElementType "
    "ToElements ToElementIds ToList ToArray ToDictionary ToHashSet GetElement GetTypeId GetTypeIds "
    "GetParameters get_Parameter LookupParameter GetOrderedParameters AsString AsValueString AsDouble AsInteger AsElementId "
    "GetObjectId GetFingerprintGuid GetElementIds "
    "get_BoundingBox get_Geometry GetBoundingBox GetTransform GetTotalTransform GetInstanceGeometry GetSymbolGeometry "
    "GetEndPoint GetLength GetEdgesAsCurveLoops GetCurve GetFace GetSurface GetType GetHashCode ToString "
    "GetCloudModelPath GetModelGUID GetProjectGUID GetLinkDocument GetAllPlacedViews Guid IsMatch Substring "
    "GetTableData GetSectionData GetCellText GetCellType GetColumnWidth GetRowHeight GetSectionTypes "
    "GetLinkDocuments GetLinkInstances IsHidden IsPointInRoom "
    "GetViewRange GetLevelId GetOffset ProjectElevation Elevation GetTaggedLocalElementIds GetTaggedElementIds GetTaggedReferences "
    "StartsWith EndsWith OfPoint OfVector Exception "
    "Where Select SelectMany OrderBy OrderByDescending ThenBy GroupBy Any All First FirstOrDefault Single SingleOrDefault "
    "Count Sum Min Max Average Distinct Contains Cast OfType Concat Union Intersect Except Skip Take "
    "XYZ UV BoundingBoxXYZ Outline ElementId ElementIntersectsElementFilter BoundingBoxIntersectsFilter "
    "ElementCategoryFilter LogicalOrFilter LogicalAndFilter Options List Dictionary HashSet Add AddRange "
    "Abs Sqrt Pow Round Floor Ceiling Atan2 Sin Cos Tan DistanceTo DotProduct CrossProduct Normalize "
    "Multiply Divide Negate IsAlmostEqualTo IsInside Overlaps Evaluate ComputeDerivatives ComputeNormal "
    "ComputeCentroid ComputeClosestPoints Project Tessellate AsCurve CreateTransformed ExecuteBooleanOperation "
    "ConvertFromInternalUnits ConvertToInternalUnits IsNullOrEmpty IsNullOrWhiteSpace Format Join Append AppendLine "
    "StringBuilder Serialize SerializeObject typeof if for foreach while switch catch using"
).split())
_HOST_DYNAMIC_STRINGS = re.compile(r'(?:\$@?|@\$)"|"{3}')
try:
    _HOST_REVIT_READ_MEMBERS = frozenset(
        name for name in (Path(__file__).parent / 'data/revit_read_members.txt').read_text(encoding='utf-8').splitlines()
        if name and not name.startswith('#'))
except (OSError, ValueError):
    _HOST_REVIT_READ_MEMBERS = frozenset()  # a missing or damaged SDK snapshot never expands authority
# The frozen names describe Revit instances, not arbitrary .NET services. Keep static type
# admission explicit so a new platform API cannot silently become a read.
_HOST_REVIT_QUERY_TYPES = frozenset((
    'Element ElementType Family FamilyInstance FamilySymbol Wall WallType Floor FloorType Ceiling CeilingType '
    'RoofBase RoofType Level Grid ReferencePlane Room Space Area View View3D ViewPlan ViewSection ViewSheet '
    'ViewSchedule ScheduleSheetInstance Dimension IndependentTag TextNote RevitLinkInstance RevitLinkType '
    'ImageType ImageInstance ImportInstance DirectShape CurveElement ModelCurve DetailCurve FilledRegion '
    'Material Parameter ParameterElement SharedParameterElement GlobalParameter FilterElement SelectionFilterElement '
    'Workset WorksetTable WorksharingUtils Category UnitUtils UnitFormatUtils LabelUtils ParameterUtils SpecUtils '
    'ElementId XYZ UV Transform Line Arc Plane CurveLoop SolidUtils BooleanOperationsUtils '
    'FilteredElementCollector'
).split())
_HOST_QUERY_STATIC_TYPES = frozenset(
    prefix + name for name in _HOST_REVIT_QUERY_TYPES for prefix in ('', 'Autodesk.Revit.DB.')
) | frozenset((
    'Math System.Math Enumerable System.Linq.Enumerable String System.String Convert System.Convert '
    'StringComparison System.StringComparison Guid System.Guid Regex System.Text.RegularExpressions.Regex '
    'JsonSerializer System.Text.Json.JsonSerializer JsonConvert Newtonsoft.Json.JsonConvert'
).split())
_HOST_ESCAPE = re.compile(
    r'\b(?:File|Directory|Process|HttpClient|WebClient|\w*WebRequest|Socket|SmtpClient|'
    r'Dns|NetworkInterface|IPGlobalProperties|Path|FileVersionInfo|IsolatedStorageFile|Marshal|Registry|RegistryKey|'
    r'Reflection|PropertyInfo|FieldInfo|Activator|AppDomain|Assembly|Environment|GetMethods?|GetConstructors?|GetMembers?|'
    r'GetPropert(?:y|ies)|GetFields|GetEvents?|GetInterfaces?|GetTypeInfo|GetTypeFrom\w*|'
    r'GetNestedTypes?|GetCustomAttributes?(?:Data)?|GetGenericArguments|GetRuntime\w*|'
    r'GetEnumNames?|GetInterfaceMap|FindMembers?|FindInterfaces?)\b|'
    r'\.\s*GetField\s*\(\s*"|'
    r'\.\s*GetField\s*\([^;{}]*\)\s*[!?]?\s*\.\s*(?:GetValue|SetValue)\s*\(')
_HOST_QUERY_DENY = re.compile(
    _HOST_ESCAPE.pattern + r'|\bGetOrCreate\w*\b|'
    r'[)\]!?]\s*\.\s*(?:Add|AddRange|Append|AppendLine)\s*\(')
_REVIT_ESCAPE = re.compile(
    _HOST_ESCAPE.pattern + r'|\b(?:dynamic|unsafe|DllImport|delegate|Invoke|InvokeMember|eval|exec|'
    r'FileStream|StreamReader|StreamWriter|FileInfo|DirectoryInfo|FileSystemWatcher|'
    r'TcpClient|UdpClient|TcpListener|WebSocket|ClientWebSocket|NamedPipeClientStream)\b|'
    r'\bSystem\s*\.\s*(?:IO|Net|Diagnostics|Reflection)\b')


def _registered_revit_boundary(raw, data, event, root, project, environment):
    """Check the two outside-effect boundaries; ordinary raw code is recorded."""
    from urllib.parse import urlsplit, urljoin
    import ipaddress

    # Mask strings before comments, so a URL's // is never treated as a comment.
    literals = {}
    def mask(match):
        key = '__literal_%d' % len(literals)
        value = match[0]
        try:
            literals[key] = value[2:-1].replace('""', '"') if value.startswith('@"') else json.loads(value)
        except ValueError:
            literals[key] = value[1:-1]
        return key
    text = _COMMENTS['csharp'].sub('', _STRING_LITERAL.sub(mask, raw))
    values = dict(literals)
    for name, value in re.findall(r'\b(\w+)\s*=\s*(__literal_\d+)\s*;', text):
        # A later reassignment makes a destination unknown.
        if len(re.findall(r'\b' + re.escape(name) + r'\s*(?:=|\+=)', text)) == 1:
            values[name] = literals[value]

    def local_host(value):
        try:
            host = urlsplit(value).hostname if '://' in value else value
        except ValueError:
            return False
        if not host:
            return False
        if host.casefold() == 'localhost':
            return True
        try:
            return ipaddress.ip_address(host.strip('[]')).is_loopback
        except ValueError:
            return False

    if re.search(r'\b(?:HttpClient|WebClient|WebRequest|Socket|SmtpClient|TcpClient|UdpClient|WebSocket|ClientWebSocket)\b'
                 r'|\b(?:GetAsync|GetStringAsync|PostAsync|PutAsync|PatchAsync|SendAsync|DownloadFile|UploadString)\s*\(', text):
        bases = re.findall(r'\bBaseAddress\s*=\s*(?:new\s+Uri\s*\(\s*)?([^,();]+)', text)
        base = values.get(bases[0].strip(), '') if len(bases) == 1 else ''
        destinations = re.findall(
            r'\b(?:SmtpClient|TcpClient|UdpClient|Connect|ConnectAsync|SendTo|SendToAsync|'
            r'GetAsync|GetStringAsync|GetByteArrayAsync|GetStreamAsync|PostAsync|PutAsync|PatchAsync|DeleteAsync|'
            r'PostAsJsonAsync|PutAsJsonAsync|Download\w*|Upload\w*|OpenRead|OpenWrite)\s*\(\s*'
            r'(?:new\s+Uri\s*\(\s*)?([^,();]+)', text)
        destinations += re.findall(r'\bWebRequest\s*\.\s*Create(?:Http)?\s*\(\s*([^,();]+)', text)
        destinations += re.findall(r'\bSendAsync\s*\(\s*(?:new\s+HttpRequestMessage\s*\(\s*[^,]+,\s*)?'
                                   r'([^,();]+)', text)
        destinations += bases
        endpoints = [('127.0.0.1' if value.strip() in ('IPAddress.Loopback', 'IPAddress.IPv6Loopback')
                      else values.get(value.strip(), '')) for value in destinations]
        http_relative = re.findall(r'\b(?:GetAsync|GetStringAsync|GetByteArrayAsync|GetStreamAsync|'
                                   r'PostAsync|PutAsync|PatchAsync|DeleteAsync)\s*\(\s*([^,();]+)', text)
        for index, operand in enumerate(destinations):
            if operand in http_relative and endpoints[index] and base:
                endpoints[index] = urljoin(base, endpoints[index])
        if any(not local_host(value) for value in endpoints):
            return 'network-send'
        if not endpoints and re.search(r'\.\s*(?:Send\w*|GetResponse\w*)\s*\(', text):
            return 'network-send'

    targets = [data[key] for key in ('output_path', 'file_path', 'filePath', 'destination')
               if isinstance(data.get(key), str) and data[key]]
    # Only destination operands are paths: text written into a file is not one.
    operands = re.findall(
        r'\b(?:WriteAll\w*|AppendAll\w*|CreateDirectory|Delete|SaveAs|Export|OpenWrite|'
        r'StreamWriter|FileStream|WriteTransmissionData)\s*\(\s*([^,;()]+)', text)
    operands += re.findall(r'\b(?:File|Directory)\s*\.\s*(?:Create|Open|Move|Replace)\s*\(\s*([^,;()]+)', text)
    operands += re.findall(r'\b(?:File|Directory)\s*\.\s*(?:Move|Copy|Replace)\s*\(\s*[^,;()]+,\s*([^,;()]+)', text)
    operands += re.findall(r'\bDownloadFile(?:Async|TaskAsync)?\s*\(\s*[^,;()]+,\s*([^,;()]+)', text)
    for instance in re.finditer(r'\bnew\s+(?:FileInfo|DirectoryInfo)\s*\(\s*([^()]+)\)', text):
        write_member = r'\s*\.\s*(?:Create\w*|AppendText|Delete|MoveTo|CopyTo|Replace|Open\w*)\s*\('
        binding = re.search(r'\b(\w+)\s*=\s*$', text[:instance.start()])
        if (re.match(write_member, text[instance.end():])
                or binding and re.search(r'\b' + re.escape(binding[1]) + write_member, text[instance.end():])):
            operands.append(instance[1])
    operands += re.findall(r'\bFilePath\s*=\s*([^,;}]+)', text)
    for operand in operands:
        value = values.get(operand.strip())
        if value is not None:
            targets.append(value)
        elif re.search(r'\b(?:File|Directory|StreamWriter|FileStream)\b', text):
            return 'project-write'
    if re.search(r'\bPDFExportOptions\b', text):
        folders = re.findall(r'\bExport\s*\(\s*([^,;()]+)', text)
        filenames = re.findall(r'\bFileName\s*=\s*([^,;}]+)', text)
        for folder in folders:
            for filename in filenames:
                directory, name = values.get(folder.strip()), values.get(filename.strip())
                if directory is None or name is None:
                    return 'project-write'
                targets.append(str(Path(directory) / name))
    if re.search(r'\bExportImage\s*\(', text):
        if not _new_project_image(data, event, project, environment, allow_existing=True):
            return 'project-write'
    for value in targets:
        try:
            path = Path(value)
            path = (path if path.is_absolute() else Path(event['cwd']) / path).resolve()
            if not _under(path, root):
                return 'project-write'
            # A broad workspace registration cannot grant its protected subareas.
            for parent in (path, *path.parents):
                if parent.name.casefold() in ('20.clients', '60.personal') and not _under(root, parent):
                    return 'project-write'
        except (OSError, ValueError, TypeError):
            return 'project-write'
    return ''


def _read_only_host_code(data):
    code = str(data.get("code") or data.get("script") or "")
    if not code.strip() or _HOST_DYNAMIC_STRINGS.search(code):
        return False
    text = _COMMENTS["csharp"].sub("", _STRING_LITERAL.sub('""', code))
    # Reading the current selection is safe; every other Selection member can
    # interact with the UI. Reject escaping the Selection object into an alias too.
    if re.search(r'\bSelection\b(?!\s*\??\.\s*GetElementIds\s*\()', text):
        return False
    # AutoCAD Editor prompts and escaped Editor references are not reads.
    if (re.search(r'\bEd\s*\??\.\s*(?:Get|Select)\w*\s*(?:<[^;(){}]*>)?\s*\(', text)
            or re.search(r'(?:=|\(|,|=>)\s*Ed\b|\bEditor\b', text)):
        return False
    # A type literal is only data in a bounded collector/type filter, never a
    # general reflection entry point. Leave unsupported typeof expressions denied.
    text = re.sub(r'\b(OfClass|OfType)\s*\(\s*typeof\s*\(\s*'
                  r'((?:Autodesk\s*\.\s*Revit\s*\.\s*DB\s*\.\s*)?\w+)\s*\)\s*\)',
                  lambda m: m[1] + '()' if re.sub(r'\s+', '', m[2]).removeprefix('Autodesk.Revit.DB.')
                  in _HOST_REVIT_QUERY_TYPES else m[0], text)
    if re.search(r'\btypeof\s*\(', text):
        return False
    # Type inspection plus member access is reflection, even across separate statements.
    # GetField(int) is also a Revit schedule getter, so its name alone cannot deny a read.
    if (re.search(r'\bGetType\s*\(', text)
            and re.search(r'\b(?:GetMethods?|GetPropert(?:y|ies)|GetFields?|GetMembers?|'
                          r'GetValue|SetValue|GetConstructors?|InvokeMember)\s*\(', text)):
        return False
    if (re.search(r"\b(?:dynamic|unsafe|DllImport|delegate|Reflection|Activator|GetMethod|Invoke|Load|eval|exec)\b", text)
            or re.search(r"\.\s*\w+\s*(?:=(?!=)|\+=|-=|\+\+|--)", text)
            or re.search(r"\)\s*\{", text) and re.search(r"\b(?:public|private|void)\b", text)):
        return False
    locals_only = {match[1] for match in re.finditer(
        r"\b(\w+)\s*=\s*new\s+(?:List|Dictionary|HashSet|StringBuilder)\b", text)}
    # These names also exist on model/document collections. Only newly-created local collections may mutate.
    for match in re.finditer(r"\b(\w+)\s*\.\s*(?:Add|AddRange|Append|AppendLine)\s*\(", text):
        if match[1] not in locals_only:
            return False
    # PascalCase locals and broker globals are instances; qualified platform
    # type receivers must match a complete allowlisted name, not just its suffix.
    instances = {'Doc', 'UIDoc', 'App', 'UIApp', 'Db', 'Ed'}
    instances.update(re.findall(
        r'\b(?:var|[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*(?:<[^;{}()=]+>)?(?:\[\])?)'
        r'\s+([A-Za-z_]\w*)\s*(?:=|in\b)', text))
    instances.update(re.findall(r'\b([A-Za-z_]\w*)\s*=>', text))
    for match in re.finditer(r'\b((?:[A-Za-z_]\w*\s*\.\s*)*[A-Za-z_]\w*'
                             r'(?:<[^;(){}]*>)?)\s*\.\s*'
                             r'[A-Za-z_]\w*\s*(?:<[^;(){}]*>)?\s*\(', text):
        receiver = re.sub(r'\s+', '', match[1])
        root = receiver.split('.')[0]
        if root[0].isupper() and root not in instances and receiver not in _HOST_QUERY_STATIC_TYPES:
            return False
    calls = re.findall(r"\b([A-Za-z_]\w*)\s*(?:<[^;(){}]*>)?\s*\(", text)
    # SDK updates require an explicit regenerated snapshot, never a naming convention.
    return not _HOST_QUERY_DENY.search(text) and all(
        name in _HOST_QUERY_CALLS or name in _HOST_REVIT_READ_MEMBERS for name in calls)


def _model_only_host_code(data):
    """A model-write allowance cannot grant arbitrary process, filesystem or network code."""
    code = str(data.get('code') or data.get('script') or '')
    if not code:
        return True  # declared typed verbs have their own capability contract
    if _HOST_DYNAMIC_STRINGS.search(code):
        return False  # interpolated/raw strings need structural review; their expressions are executable
    text = _COMMENTS['csharp'].sub('', _STRING_LITERAL.sub('""', code))
    if re.search(r'\b(?:ExportImage|File|Directory|Process|HttpClient|WebClient|WebRequest|Socket|SmtpClient|Reflection|Activator|dynamic|unsafe|DllImport|delegate|GetMethod|Invoke|Load)\b', text):
        return False
    model_calls = set(('Transaction TransactionGroup SubTransaction SaveAsOptions Start Commit RollBack Dispose Set SetValueString '
                       'Regenerate MoveElement MoveElements RotateElement RotateElements CopyElement CopyElements '
                       'Create CreateBound CreateUnbound NewFamilyInstance NewDetailCurve NewModelCurve NewRoom NewSpace '
                       'HideElements UnhideElements SetCategoryHidden SetFilterVisibility SetVisibility '
                       'SetElementOverrides SetWorksetVisibility '
                       'Activate ChangeTypeId SaveAs').split())
    calls = re.findall(r'\b([A-Za-z_]\w*)\s*(?:<[^;(){}]*>)?\s*\(', text)
    return all(name in _HOST_QUERY_CALLS or name in model_calls for name in calls)


def _new_project_save(data, event, project, environment):
    """Standing writes cover a new project-local SaveAs, never an overwrite or an unknown destination."""
    code = _COMMENTS['csharp'].sub('', str(data.get('code') or data.get('script') or ''))
    if not _new_project_image(data, event, project, environment):
        return False
    count = len(re.findall(r'\bSaveAs\s*\(', code))
    if not count:
        return True
    calls = re.findall(r'\bSaveAs\s*\(\s*("(?:[^"\\]|\\.)*")\s*,\s*(\w+)\s*\)', code)
    row = _project_row(_json_object(_settings_dir(environment) / 'workspaces.json').get('roots') or [], project)
    if len(calls) != count or not row or not row.get('path'):
        return False
    for literal, options in calls:
        if (not re.search(r'\b' + re.escape(options) + r'\s*=\s*new\s+SaveAsOptions\s*\(\s*\)', code)
                or re.search(r'\b' + re.escape(options) + r'\.OverwriteExistingFile\s*=\s*(?!false\b)\S', code)):
            return False
        try:
            target = Path(json.loads(literal))
            target = (target if target.is_absolute() else Path(event['cwd']) / target).resolve()
            if not _under(target, Path(row['path'])) or target.exists():
                return False
        except (OSError, ValueError, TypeError):
            return False
    return True


def _new_project_image(data, event, project, environment, *, read_only=False, allow_existing=False):
    """Image export is bounded to a literal new project-local prefix, including Revit's generated names."""
    code = _COMMENTS['csharp'].sub('', str(data.get('code') or data.get('script') or ''))
    text = _STRING_LITERAL.sub('""', code)
    count = len(re.findall(r'\bExportImage\s*\(', text))
    if not count:
        return not read_only
    calls = re.findall(r'\bExportImage\s*\(\s*(\w+)\s*\)', text)
    row = _project_row(_json_object(_settings_dir(environment) / 'workspaces.json').get('roots') or [], project)
    if len(calls) != count or not row or not row.get('path') or row.get('state') != 'registered':
        return False
    for options in calls:
        name = re.escape(options)
        definitions = list(re.finditer(r'\b' + name + r'\s*=\s*new\s+ImageExportOptions\s*'
                                      r'(?:\(\s*\))?\s*(\{[^{}]*\})?\s*;', code))
        if len(definitions) != 1:
            return False
        definition = definitions[0]
        initializer = (definition[1] or '{}')[1:-1]
        body = code[:definition.start()] + code[definition.end():]
        literal = r'("(?:[^"\\]|\\.)*")'
        paths = re.findall(r'(?:^|,)\s*FilePath\s*=\s*' + literal + r'\s*(?=,|$)', initializer)
        paths += re.findall(r'\b' + name + r'\.FilePath\s*=\s*' + literal + r'\s*;', body)
        # An options reference may only construct, configure or export this one local object. No aliases,
        # collection escapes, compound path assignments or unreviewed destinations after validation.
        fields = ('FilePath|ExportRange|ZoomType|FitDirection|PixelSize|Zoom|ImageResolution|'
                  'HLRandWFViewsFileType|ShadowViewsFileType|ShouldCreateWebSite')
        value = r'(?:"(?:[^"\\]|\\.)*"|\w+(?:\.\w+)*)'
        remaining_initializer = re.sub(r'\b(?:' + fields + r')\s*=\s*' + value + r'\s*(?:,|$)', '', initializer).strip()
        remaining = re.sub(r'\b' + name + r'\.(?:' + fields + r')\s*=\s*' + value + r'\s*;', '', body)
        remaining = re.sub(r'\bExportImage\s*\(\s*' + name + r'\s*\)', '', remaining)
        # Remove only the options method wrapper: argument expressions still execute and must pass the query guard.
        remaining = re.sub(r'\b' + name + r'\.SetViewsAndSheets\s*\(([^;]*)\)\s*;',
                           lambda m: m[0] if re.search(r'\b' + name + r'\b', _STRING_LITERAL.sub('""', m[1])) else m[1] + ';', remaining)
        website = initializer + ';' + re.sub(r'\b' + name + r'\.', '', body)
        if (len(paths) != 1 or remaining_initializer
                or re.search(r'\b' + name + r'\b', _STRING_LITERAL.sub('""', remaining))
                or re.search(r'\bShouldCreateWebSite\s*=\s*(?!false\b)\w', website)):
            return False
        try:
            target = Path(json.loads(paths[0]))
            target = (target if target.is_absolute() else Path(event['cwd']) / target).resolve()
            if not _under(target, Path(row['path'])) or (not allow_existing and target.exists()) or not target.name:
                return False
            # Revit can append a view name and choose an extension. Refuse any existing matching prefix.
            if not allow_existing and target.parent.exists() and any(p.name.casefold().startswith(target.stem.casefold())
                                              for p in target.parent.iterdir()):
                return False
        except (OSError, ValueError, TypeError):
            return False
    return not read_only or _read_only_host_code({'code': remaining})


def _host_call_kind(event, action):
    tool, outer = event["tool"].casefold(), event["input"]
    if (action == "read" and tool not in ("host.exec", "connector.call")
            and not _HOST_TOOL.search(tool + " " + str(outer.get("host") or outer.get("connector") or ""))):
        return ""  # the same plain-read boundary as session_refusal; no host catalogue to import
    from .native_host_tools import HOST_TOOLS
    data = _call_parts(outer)[-1]
    server, _names = _dispatched(tool, outer)
    leaf = tool.split("__")[-1]
    # Only our own declared host route can grant a read classification. An arbitrary MCP hint cannot.
    trusted = server in ("", "archhub", "archhub-agent", "archhub_agent_coordination")
    if trusted and leaf in ("revit_search", "autocad_search") and not next(_code_items(data), None):
        return "host-model read"  # catalogue discovery does not invoke the host
    if leaf in ("revit_run", "autocad_run"):
        leaf = str(outer.get("tool") or "")
    spec = next((row for row in HOST_TOOLS if trusted and row["id"] == leaf), None)
    engine = str(outer.get("engine") or outer.get("name") or "") if tool in ("host.exec", "connector.call") else ""
    if spec:
        engine = spec["engine"]
        if not _HOST_MODEL.search(engine):
            return ""
        if spec.get("kind") == "read" and not next(_code_items(data), None):
            return "host-model read"
        if _script_language(engine.split('.')[0], engine) == 'csharp' and _read_only_host_code(data):
            return "host-model read"
    elif trusted and engine and _HOST_MODEL.search(engine):
        if (_host_engine_kind(engine, data) == "read" or
                _script_language(engine.split('.')[0], engine) == 'csharp' and _read_only_host_code(data)):
            return "host-model read"
    elif not _HOST_MODEL.search(tool + " " + str(outer.get("host") or "")):
        return ""
    # Deletion remains its own edge even when the user allows ordinary model writes.
    code = _COMMENTS["csharp"].sub("", _STRING_LITERAL.sub('""', str(data.get("code") or data.get("script") or "")))
    return "delete" if re.search(r"\b(?:Delete|Erase|Purge|Demolish)\s*\(", code) else "host-model write"


def standing_action(event, action):
    """One action class for every vendor, from declared host reads and conservative free-code queries."""
    tool, data = event["tool"].casefold(), event["input"]
    if _public_post(event):
        return "publish"
    if any(_outside_recipient(part.get(key)) for part in _call_parts(data) for key in _RECIPIENT_KEYS):
        money = _money_or_deploy(tool, _draft_action(event["tool"], data).lower(), data, event.get("cwd") or "")
        return "spend" if money else "send"
    host = _host_call_kind(event, action)
    if host:
        return host
    if _money_or_deploy(tool, _draft_action(event["tool"], data).lower(), data, event.get("cwd") or ""):
        return "publish" if action == "publish" or _public_post(event) else "spend"
    if action == "delete" or re.search(r"(?:^|[._])delete(?:[._]|$)", tool.split("__")[-1]):
        return "delete"
    # A push to his own origin stays in his account: it is routine work, never a publish card.
    if action in ("publish", "send") and _leaves_his_account(action, event["tool"], data, event.get("cwd") or ""):
        return action
    return "read" if action == "read" else "local write"


def _known_host_reader(event):
    from .native_workshop_profile import SERVER_NAME
    return (event.get('vendor') in VENDORS or event.get('vendor') == ''
            and _HOST_DISPATCH.get() == ('', '', SERVER_NAME))


def _revit_model_call(event):
    """Only the existing declared Revit routes use registered-project admission."""
    from .native_host_tools import HOST_TOOLS
    tool, outer = event['tool'].casefold(), event['input']
    server, _names = _dispatched(tool, outer)
    if server not in ('', 'archhub', 'archhub-agent', 'archhub_agent_coordination'):
        return False
    leaf = tool.split('__')[-1]
    if leaf == 'revit_run':
        leaf = str(outer.get('tool') or '')
    if tool in ('host.exec', 'connector.call'):
        return str(outer.get('engine') or outer.get('name') or '') == 'revit.execute_csharp'
    return any(row['id'] == leaf and row['engine'] == 'revit.execute_csharp' for row in HOST_TOOLS)


def _allowed_by_name(event, permissions) -> bool:
    """His Settings > Hooks Allowed names this call: the tool, its leaf, or the program it runs in."""
    tool, data = event["tool"].casefold(), event["input"]
    names = {tool, tool.split("__")[-1], str(data.get("host") or "").casefold()}
    engine = str(data.get("engine" if tool == "host.exec" else "name") or "")
    if tool in ("host.exec", "connector.call") and "." in engine:
        names.add(_program_key(engine.split(".")[0]))
    return tool_allowed(names, permissions)


_CHANGES_FOLDER = re.compile(r"(?i)(?<![\w./\\-])(?:cd|pushd|chdir|sl|set-location|push-location)(?![\w./\\-])")


def _allow_row_covers(event, scope, environment) -> bool:
    """A standing row answers for a delete of his files only as the delete row, and only inside its own folder
    (a General row covers every folder, as he set it). Every target must be inside, his data or not: none, one that
    could not be judged, or a line that changes folder first is not covered."""
    if scope.get("standingClass") != "delete":
        return False
    if scope.get("standingLevel") == "General":
        return True
    from .settings_owner import read_workspace_roots
    row = _project_row(read_workspace_roots(_settings_dir(environment)), event.get("_standing_owner"))
    data, cwd = event["input"], event.get("cwd") or ""
    command = data.get("command") or data.get("cmd") or ""
    command = " ".join(map(str, command)) if isinstance(command, list) else str(command)
    try:
        if not (row and row.get("path")) or _CHANGES_FOLDER.search(command) or None in (event.get("_founder_paths") or []):
            return False
        targets = []
        for raw in _delete_targets(command, cwd, environment):
            if "$" in raw or "`" in raw:
                return False  # what it names is decided when it runs
            native = _native_reading(raw, cwd, environment)
            targets += [_resolve_target(raw, cwd, environment), *([native] if native is not None else [])]
        if any(_remote_drive(target) for target in targets):
            return False  # a network drive is never probed before he decides
        inside = Path(row["path"]).resolve()
        return bool(targets) and all(_under(target.resolve(), inside) for target in targets)
    except (OSError, ValueError, RuntimeError):
        return False


def standing_verdict(event, action, permissions, scope, environment):
    kind = standing_action(event, action)
    if action == "delete" and kind == "delete" and event.get("_founder_ask") is False:
        # Existing proven empty-folder/agent-owned scratch cleanup removes no founder data.
        kind = "local write"
    internal_read = kind == 'host-model read' and _known_host_reader(event)
    if event.get("vendor") not in VENDORS and not internal_read:
        return False, None
    # A local, verified host query does not cross an approval edge. Some native callers have no project field.
    if kind == "host-model read":
        scope.update(standingClass=kind, standingLevel="General", allowedBy="standing:host-model read")
        return True, None
    data = _call_parts(event['input'])[-1]
    scopes, project = _standing_context(event, scope, environment)
    policy = permissions.get("standing") or {}
    code = _COMMENTS['csharp'].sub('', _STRING_LITERAL.sub('""', str(data.get('code') or data.get('script') or '')))
    registered = _project_row(_json_object(_settings_dir(environment) / 'workspaces.json').get('roots') or [], project)
    if (scopes and registered and registered.get('state') == 'registered'
            and _revit_model_call(event) and kind in ('host-model write', 'delete')):
        raw = str(data.get('code') or data.get('script') or '')
        boundary = _registered_revit_boundary(raw, data, event, Path(registered['path']).resolve(),
                                              project, environment)
        if boundary:
            scope.update(standingClass=kind, standingLevel='Outside project boundary',
                         project=project, rememberForbidden=True)
            return True, ('ask', boundary)
        # Raw code, exports and model changes are visible activity, never idle cards.
        raw_code = bool(_HOST_DYNAMIC_STRINGS.search(raw) or _REVIT_ESCAPE.search(code))
        if re.search(r'\bExportImage\s*\(|\bPDFExportOptions\b', code):
            kind = 'local write'
        scope.update(standingClass=kind, standingLevel='Raw code (recorded)' if raw_code else 'Project',
                     project=project, allowedBy='standing:Project:' + kind)
        return True, None
    exporting = bool(re.search(r'\bExportImage\s*\(', code))
    if exporting:
        # Model-write permission and the default local-write policy cannot grant a file export.
        # The exception is the founder's explicit Allow for this registered project's local writes.
        if (not scopes or policy.get('Project', {}).get(project, {}).get('local write') != 'Allow'
                or not _new_project_image(data, event, project, environment, read_only=True)):
            scope.update(standingClass='local write', standingLevel='File export boundary', rememberForbidden=True)
            return True, ('ask', 'host-effect-approval')
        scope.update(standingClass='local write', standingLevel='Project', project=project,
                     allowedBy='standing:Project:local write')
        return True, None
    raw_boundary = (kind in ('host-model write', 'delete')
                    and (not _model_only_host_code(data) or not _new_project_save(data, event, project, environment)))
    if not scopes and kind not in policy.get("General", {}):
        # His Allowed for the tool or its program in Settings is his decision (founder 2026-12-01): no standing
        # card here; the run-mode checks still judge deletes, sharing and money.
        if kind == "host-model write" and not _allowed_by_name(event, permissions):
            scope.update(standingClass=kind, standingLevel="Unregistered host", project="")
            return True, ("ask", "host-effect-approval")
        return False, None
    # _standing_context already bound the resolved target to a registered root. Do not probe shell operands again.
    value, level = ("Allow" if kind in ("read", "local write", "host-model read") else "Ask"), "Workspace default"
    owner = ""
    if kind in policy.get("General", {}):
        value, level = policy["General"][kind], "General"
    for workspace in scopes:
        if kind in policy.get("Workspace", {}).get(workspace, {}):
            value, level, owner = policy["Workspace"][workspace][kind], "Workspace", workspace
    if kind in policy.get("Project", {}).get(project, {}):
        value, level, owner = policy["Project"][project][kind], "Project", project
    event["_standing_owner"] = owner
    if kind == "host-model read":
        value = "Allow"
    if raw_boundary:
        scope['rememberForbidden'] = True
        if value == 'Allow':
            scope.update(standingClass=kind, standingLevel='Raw code boundary')
            return True, ('ask', 'raw-host-code')
    scope.update(standingClass=kind, standingLevel=level, project=project,
                 allowedBy=("standing:" + level + ":" + kind) if value == "Allow" else "")
    reason = {"host-model write": "host-effect-approval", "send": "review-before-sharing",
              "publish": "review-before-sharing", "spend": "money-or-deploy", "delete": "founder-data-delete"}.get(kind, "standing-approval")
    if kind == "publish" and _public_post(event):
        reason = "public-post"
    elif kind in ("publish", "send") and not permissions.get("reviewBeforeSharing", True) and _money_or_deploy(
            event['tool'].lower(), _draft_action(event['tool'], event['input']).lower(), event['input'], event.get('cwd') or ''):
        reason = "money-or-deploy"
    return True, None if value == "Allow" else ("ask", reason)


def _call_path(event: dict):
    data = event["input"]
    raw = str(data.get("file_path") or data.get("path") or data.get("filePath") or data.get("workdir")
              or data.get("cwd") or event["cwd"])
    path = Path(raw) if Path(raw).is_absolute() else Path(event["cwd"]) / raw
    return path.resolve()  # non-strict: a file still to be written resolves too


def read_only_workspace(event: dict, action: str, environment) -> str:
    """The read-only workspace a write or delete lands in (Settings > This PC > Read-only for agents), else ''."""
    if action != "write" and not _deletes(action, event["input"]):
        return ""
    from .settings_owner import read_only_workspace_roots
    path = _call_path(event)
    for root in read_only_workspace_roots(_settings_dir(environment)):
        if _under(path, root):
            return str(root)
    return ""


def own_folder(event: dict, environment) -> bool:
    """The call's folder is one of his: his roots, a registered workspace, or temp (lane worktrees)."""
    data = event["input"]
    raw = str(data.get("file_path") or data.get("path") or data.get("filePath") or data.get("workdir")
              or data.get("cwd") or event["cwd"])
    if _PRIVATE_PATH.search(raw):
        return False  # client and personal folders are a real boundary, never routine
    roots = _founder_roots(environment) + [Path(environment.get("TEMP") or tempfile.gettempdir())]
    try:  # no registered workspaces yet: his built-in roots still count
        held = json.loads((_settings_dir(environment) / "workspaces.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        held = {}
    rows = held.get("roots") if isinstance(held, dict) else None
    roots += [Path(r["path"]) for r in rows or [] if isinstance(r, dict) and r.get("path")]
    path = Path(raw) if Path(raw).is_absolute() else Path(event["cwd"]) / raw
    try:
        path = path.resolve()
    except OSError:
        return False
    return any(_under(path, root) for root in roots)


# Always asks, in every run mode and whatever a remembered rule says (D-056): money and deploys. Sends and posts to
# other people ask through Review before sharing; his own MCP server's unlisted tools through mcp-tool-approval.
_MONEY_OR_DEPLOY = re.compile(r"(^|[_.\-])(pay|payment|payout|checkout|charge|purchase|refund|transfer_funds|"
                              r"buy|place_order|deploy|deployment|create_release|promote|rollback|assign_alias|"
                              r"rolling_release_stage|transfer_domain)([_.\-]|$)", re.I)
# Spending a balance (a rental, an order, an invoice, points redeemed, an ad budget) asks too, unless the call only
# reads; so does a call that carries an amount of money in its arguments.
_SPEND = re.compile(r"(^|[_.\-])(rent|lease|order|orders|spend|invoice|bill|billing|subscribe|subscription|redeem|"
                    r"budget|campaign|ads?|donate|withdraw|bid|book|booking|reserve|reservation|top_?up|license|"
                    r"licence)([_.\-]|$)", re.I)
_READ_VERB = re.compile(r"(^|[_.\-])(get|list|read|search|show|find|view|retrieve|describe|fetch|query|count|status|"
                        r"estimate|quote|simulate|preview|explore|check|lookup|history)([_.\-]|$)", re.I)
_MONEY_KEYS = frozenset({"amount", "price", "budget", "daily_budget", "lifetime_budget", "bid_amount", "unit_amount",
                         "cost", "total_price"})
# The same deploys typed into a shell, judged on tokens, never on positions in the raw line: every command the line
# runs (shell wrappers, -EncodedCommand, eval/iex, sudo/env/npx prefixes, here-docs fed to a shell) is split into
# words, its program named plainly (no quotes, path, .exe/.cmd/.bat/.ps1 or case), then its words classified.
_SHELLS = frozenset({"bash", "sh", "zsh", "dash", "ksh", "fish", "ash"})
_PWSH = frozenset({"pwsh", "powershell", "powershell_ise"})
_WRAPPERS = frozenset({"sudo", "doas", "env", "nohup", "time", "timeout", "nice", "command", "exec", "xargs", "npx",
                       "pnpx", "bunx", "call", "start", "start-process", "saps", "wsl", "runas", "gsudo", "watch",
                       "builtin", "stdbuf", "ionice", "chronic", "caffeinate", "invoke-command", "icm", "uvx",
                       "corepack"})
_EVALS = frozenset({"eval", "iex", "invoke-expression"})
_SOURCE = frozenset({".", "source"})
# A subcommand that runs another program: npm exec, pnpm dlx, bun x, uv run / uv tool run, pipx run, poetry run, ...
_RUNNER_SUBS = {"npm": {"exec", "x"}, "pnpm": {"dlx", "exec"}, "yarn": {"dlx", "exec"}, "bun": {"x"},
                "uv": {"run", "tool"}, "pipx": {"run"}, "poetry": {"run"}, "pdm": {"run"}, "hatch": {"run"},
                "rye": {"run"}, "conda": {"run"}, "mamba": {"run"}}
# Cloud CLIs and the words (or name:segments) that put something live.
_DEPLOY_VERBS = {"fly": {"deploy", "launch"}, "flyctl": {"deploy", "launch"}, "firebase": {"deploy"},
                 "wrangler": {"deploy", "publish"}, "uv": {"publish"}, "poetry": {"publish"}, "gem": {"push"},
                 "dotnet": {"push"}, "helm": {"upgrade", "install"},
                 "railway": {"up", "deploy", "redeploy"}, "gcloud": {"deploy"}, "az": {"deploy", "up"},
                 "heroku": {"deploy", "promote", "rollback"}, "amplify": {"publish", "push"},
                 "doctl": {"create-deployment"}, "cdk": {"deploy"}, "sam": {"deploy"}, "serverless": {"deploy"},
                 "sls": {"deploy"}, "pulumi": {"up", "update"}, "cf": {"push"}, "eb": {"deploy"},
                 "kamal": {"deploy", "redeploy"}}
_STRIPE_WRITES = frozenset({"create", "update", "delete", "post", "capture", "confirm", "refund", "pay", "cancel",
                            "finalize", "void", "reverse", "approve", "send"})
# A program computed at run time (an unknown $VAR, $(...) output) is judged on its words.
_COMPUTED = "$__computed__"
_DEPLOY_WORDS = frozenset({"deploy", "publish", "upload", "push", "release", "apply", "promote", "redeploy", "--prod",
                           "--production"})
# One vocabulary for code we do not parse (python -c, node -e, perl/ruby -e, pwsh -c, cmd /c): its text naming a
# deploy, a publish, a payment, a send or one of these hosts asks. Words, not parsing: obfuscation is out of scope.
_RISKY_HOSTS = (r"api\.stripe\.com|api(?:-m)?\.paypal\.com|api\.braintreegateway\.com|hooks\.slack\.com|slack\.com/api|"
                r"discord(?:app)?\.com/api/webhooks|api\.sendgrid\.com|api\.mailgun\.net|api\.twilio\.com|"
                r"api\.telegram\.org|graph\.facebook\.com|api\.(?:twitter|x)\.com|upload\.pypi\.org|registry\.npmjs\.org")
_RISKY_HOST = re.compile(_RISKY_HOSTS, re.I)
_INLINE_RISK = re.compile(r"deploy|publish|upload|payment|payout|checkout|stripe|paypal|invoice|charge|sendmail|smtp|"
                          r"send[_-]?mail|send-mailmessage|send_?message|post_?message|webhook|sendgrid|mailgun|twilio|"
                          + _RISKY_HOSTS, re.I)
# Founder 2026-12-24, "Run without asking": only money and deploys still wait there, so unparsed code is judged on
# money and deploy words alone. A send (mail, a webhook, a chat post) runs however it is spelled: curl, irm,
# Send-MailMessage, or the same send inside python -c, node -e, pwsh -c or cmd /c.
_PAYMENT_HOSTS = r"api\.stripe\.com|api(?:-m)?\.paypal\.com|api\.braintreegateway\.com"
_PAYMENT_API = re.compile(_PAYMENT_HOSTS, re.I)
_INLINE_MONEY_OR_DEPLOY = re.compile(r"deploy|publish|payment|payout|checkout|stripe|paypal|braintree|invoice|charge|"
                                     r"upload\.pypi\.org|registry\.npmjs\.org|" + _PAYMENT_HOSTS, re.I)
_ONLY_MONEY_OR_DEPLOY = contextvars.ContextVar("only_money_or_deploy")
_UPLOAD_CALL = re.compile(r"\.Upload(?:String|File|Data|Values)(?:Async|TaskAsync)?\s*\(", re.I)  # Net.WebClient
_DASHES = {0x2013: "-", 0x2014: "-", 0x2015: "-"}  # PowerShell reads an en/em dash or bar as a parameter dash
_SSH_VALUE_FLAGS = frozenset({"-p", "-i", "-l", "-o", "-F", "-J", "-L", "-R", "-D", "-b", "-c", "-e", "-E", "-m", "-O",
                              "-Q", "-S", "-W", "-w", "-B", "-I"})
_REMOTE_PATH = re.compile(r"^(?:rsync://|(?:[^\s/\\@:]+@)?[A-Za-z0-9][\w.-]+::?(?![\\/]{2}))")
_PYTHON = re.compile(r"pyw?|python[w\d.]*")
_INTERPRETER = re.compile(r"pyw?|python[w\d.]*|node(?:js)?|deno|bun|ruby|perl|php|rscript")
_CODE_FLAGS = frozenset({"-c", "-e", "-p", "-r", "-E", "--eval", "--print", "eval"})
_SPAWNS = re.compile(r"subprocess|os\.(?:system|popen|exec|spawn)|child_process|\bexec(?:Sync|File\w*)?\s*\(|"
                     r"\bspawn(?:Sync)?\s*\(|\bsystem\s*\(|popen|Deno\.(?:run|Command)|Bun\.spawn|shell_exec|"
                     r"passthru|`|%x[({]|Process\.Start", re.I)
_CODE_WRITES = re.compile(r"\.(?:post|put|patch)\s*\(|method\s*[=:]\s*['\"](?:post|put|patch|delete)['\"]|"
                          r"urlopen\s*\([^()]*\bdata\s*=|urlopen\s*\(\s*[^,()]+,\s*(?!timeout)|"
                          r"Request\s*\([^()]*\bdata\s*=|request\s*\(\s*['\"](?:post|put|patch|delete)['\"]", re.I)
_LITERAL = re.compile(r"'((?:\\.|[^'\\])*)'|\"((?:\\.|[^\"\\])*)\"|`([^`]*)`")
_HTTP_WRITES = frozenset({"post", "put", "patch", "delete"})
_CURL_VALUE_SHORT = frozenset("ABbcCDeEHKmoPQrtuUwxyYz")
_GIT_VALUE_FLAGS = frozenset({"-c", "-C", "--git-dir", "--work-tree", "--namespace", "--config-env", "--super-prefix"})
_GH_VALUE_FLAGS = frozenset({"-r", "--repo", "-x", "--method", "-f", "--field", "--raw-field", "-h", "--header", "-b",
                             "--body", "-t", "--title", "--input", "-q", "--jq", "-l", "--label", "-a", "--assignee",
                             "-m", "--milestone", "-p", "--project", "--base", "--head", "--body-file"})
_GH_NOUNS = frozenset({"pr", "issue", "release", "gist", "repo"})
_GH_WRITES = frozenset({"create", "edit", "comment", "upload", "review", "merge", "close", "reopen", "delete", "rename",
                        "archive", "transfer", "lock", "unlock", "ready"})
# Programs whose words are data when piped into a shell; the shell runs what they print.
_PRODUCERS = frozenset({"echo", "printf", "write-output", "write-host", "cat", "type", "gc", "get-content", "base64",
                        "certutil", "rev"})
_DECODERS = re.compile(r"base64|frombase64string|b64decode|atob|certutil", re.I)
_ANSI_C = re.compile(r"\$'((?:\\.|[^'\\])*)'")
_CONCAT = re.compile(r"\(\s*((?:'[^']*'|\"[^\"$`]*\")(?:\s*\+\s*(?:'[^']*'|\"[^\"$`]*\"))*)\s*\)")
_VAR = re.compile(r"\$\{?([A-Za-z_]\w*)\}?|%([A-Za-z_]\w*)%")
_SCRIPT_EXT = re.compile(r"\.(ps1|psm1|sh|bash|zsh|ksh|bat|cmd)$", re.I)
_PWSH_VALUE_FLAGS = ("-executionpolicy", "-windowstyle", "-workingdirectory", "-configurationname", "-outputformat",
                     "-inputformat", "-version", "-psconsolefile", "-settingsfile", "-custompipename")
_PWSH_VALUE_SHORT = frozenset({"-ep", "-ex", "-w", "-wd", "-o", "-of", "-if", "-in", "-v"})
_LOCAL_KUBE = re.compile(r"^(docker-desktop|docker-for-desktop|minikube|kind-.*|k3d-.*|rancher-desktop|colima.*|"
                         r"microk8s|orbstack|localhost.*)$", re.I)
_KNOWN = _SHELLS | _PWSH | _WRAPPERS | _EVALS | _SOURCE | {
    "cmd", "npm", "pnpm", "yarn", "bun", "fly", "flyctl", "firebase", "vercel", "netlify", "gh", "twine", "cargo",
    "terraform", "tofu", "kubectl", "docker", "podman", "git", "curl", "wget", "irm", "iwr", "invoke-restmethod",
    "invoke-webrequest", "scp", "surge", "aws", "stripe", "python", "pythonw", "py", "node", "deno", "ruby", "perl",
    "php", "rsync", "ssh", "send-mailmessage"} | set(_DEPLOY_VERBS) | set(_RUNNER_SUBS)
_HEREDOC_LINE = re.compile(r"\b(bash|sh|zsh|dash|ksh|fish|pwsh|powershell|cmd)(\.exe)?\b", re.I)


def _program_name(token: str) -> str:
    """flyctl from C:\\tools\\flyctl.EXE, "fly", {fly, fl^y, flyctl.exe. (Windows drops trailing dots and spaces);
    vercel from vercel@latest; netlify from netlify-cli; railway from @railway/cli (a scoped name keeps its base)."""
    scoped = re.fullmatch(r"@([\w.-]+)/([\w.-]+?)(?:@[^@/]*)?", token.strip().strip("'\""))
    if scoped:
        token = scoped.group(1) if scoped.group(2).lower() in ("cli", "cli-tools") else scoped.group(2)
    name = re.split(r"[\\/]", token.strip().strip("'\"{}()[]!@$,`"))[-1].replace("^", "").lower()
    name = name.rstrip(". ") or name
    name = re.sub(r"(-cli|-tools)$", "", re.sub(r"@[^@]*$", "", re.sub(r"\.(exe|cmd|bat|ps1|com)$", "", name)))
    return name


def _ansi_c(match) -> str:
    """bash $'\\x66ly' is the word fly."""
    try:
        text = match.group(1).encode("latin-1", "backslashreplace").decode("unicode_escape")
    except (UnicodeError, ValueError):
        text = match.group(1).replace("\\", "")
    return "'" + text.replace("'", "") + "'"


def _concat(match) -> str:
    """PowerShell ('fl'+'y') is the word fly."""
    words = "".join(a or b for a, b in re.findall(r"'([^']*)'|\"([^\"]*)\"", match.group(1)))
    return " '" + words.replace("'", "") + "' "  # a word of its own: f('x') never glues x onto f


def _substitutions(text: str) -> list:
    """(start, end, body) of every $(...) and `...` command substitution."""
    found, i = [], 0
    while i < len(text):
        if text.startswith("$(", i):
            depth, j = 1, i + 2
            while j < len(text) and depth:
                depth += {"(": 1, ")": -1}.get(text[j], 0)
                j += 1
            found.append((i, j, text[i + 2:j - 1 if not depth else j]))
            i = j
        elif text[i] == "`" and text.find("`", i + 1) > 0:
            j = text.find("`", i + 1)
            found.append((i, j + 1, text[i + 1:j]))
            i = j + 1
        else:
            i += 1
    return found


def _output(body: str) -> str:
    """What a substitution prints when plain to see (echo/printf words); otherwise a program computed at run time."""
    lines = list(dict.fromkeys(map(tuple, _lines(body))))  # _lines reads twice (bash and Windows escapes)
    if len(lines) == 1 and _program_name(lines[0][0]) in ("echo", "printf", "write-output", "write-host"):
        return " ".join(word for word in lines[0][1:] if not re.fullmatch(r"-[neE]+", word))
    return _COMPUTED


def _quoted_runs(text: str) -> list:
    """The body of every $(...) that runs, one inside "double quotes" included; '...' and here-doc text are data."""
    text = re.sub(r"(?m)^[ \t]*#.*$", "", _HEREDOC.sub("", text))  # a comment line runs nothing
    text = re.sub(r"(?<![\w.:~\\`$)}])[\\`]\$\(", "(", text)  # \$( and `$( are typed text, not a substitution
    text = re.sub(r"(\"(?:[^\"\\]|\\.)*\")|'[^']*'", lambda m: m.group(1) or "''", text)
    return [body for start, _end, body in _substitutions(text) if text[start] == "$"]


def _reads(text: str) -> list:
    """The line as bash and PowerShell would run it: ANSI-C quotes, ${IFS} and ('a'+'b') read as their words; then
    once more with every $(...) and `...` replaced by what it prints. An en/em dash is a plain dash."""
    text = text.translate(_DASHES)
    base = _CONCAT.sub(_concat, re.sub(r"\$\{IFS\}|\$IFS\b", " ", _ANSI_C.sub(_ansi_c, text)))
    out, last = [], 0
    for start, end, body in _substitutions(base):
        out += [base[last:start], _output(body)]
        last = end
    swapped = "".join(out) + base[last:]
    return [base] if swapped == base else [base, swapped]


def _split(value: str) -> list:
    try:
        return shlex.split(value) or [""]
    except ValueError:
        return value.split() or [""]


def _resolve(commands: list) -> list:
    """Each command with the variables and aliases this line set replaced by their values: c=fly; $c deploy,
    $f = 'flyctl'; & $f deploy, alias f=flyctl; f deploy, Set-Alias f flyctl. An unknown $VAR stays as it is."""
    names, aliases, out = {}, {}, []

    def _expand(token):
        found = _VAR.fullmatch(token)
        name = found and (found.group(1) or found.group(2))
        return _split(names[name]) if name in names else [token]

    for argv in commands:
        argv = [word for token in argv for word in _expand(token)]
        if not argv:
            continue
        head = argv[0].lower()
        words = argv[1:] if head in ("export", "set", "declare", "local", "typeset", "readonly") else argv
        if words and all(re.fullmatch(r"[A-Za-z_]\w*=.*", word, re.S) for word in words):
            names.update(word.split("=", 1) for word in words)
        assigned = re.fullmatch(r"\$(?:\w+:)?(\w+)(=.*)?", argv[0], re.S)
        if assigned and assigned.group(2):
            names[assigned.group(1)] = " ".join([assigned.group(2)[1:]] + argv[1:])
        elif assigned and len(argv) > 2 and argv[1] == "=":
            names[assigned.group(1)] = " ".join(argv[2:])
        if head == "alias":
            aliases.update((k.lower(), v) for k, _, v in (word.partition("=") for word in argv[1:] if "=" in word))
        if head in ("set-alias", "sal", "new-alias", "nal"):
            plain = [word for word in argv[1:] if not word.startswith("-")]
            if len(plain) >= 2:
                aliases[plain[0].lower()] = plain[1]
        for _ in range(4):
            if argv[0].lower() not in aliases:
                break
            argv = _split(aliases[argv[0].lower()]) + argv[1:]
        out.append(argv)
    return out


def _lines(text: str) -> list:
    """The argv of every command in one shell line, read twice: backslash as bash escape and as a Windows path."""
    def _keep(match):  # a here-doc feeding a shell runs its body; any other here-doc (cat > f <<EOF) is data
        start = text.rfind("\n", 0, match.start()) + 1
        if _HEREDOC_LINE.search(text[start:match.start()]):
            return "\n" + match.group(0).split("\n", 1)[-1].rsplit("\n", 1)[0] + "\n"
        return ""
    body = _HEREDOC.sub(_keep, text).replace("`", "")  # bash `cmd` runs cmd; a PowerShell backtick escapes a char
    reads = []
    for escape in ("\\", ""):
        lexer = shlex.shlex(body, posix=True, punctuation_chars=";&|()<>\n")
        lexer.whitespace, lexer.whitespace_split, lexer.commenters, lexer.escape = " \t\r", True, "", escape
        try:
            tokens = list(lexer)
        except ValueError:  # an unbalanced quote: fall back to plain words, never to "no command"
            tokens = re.findall(r"[;&|()<>\n]+|[^\s;&|()<>]+", body.replace('"', " ").replace("'", " "))
        argv = []
        for token in tokens + [";"]:
            if token and set(token) <= set(";&|()<>\n"):
                if argv:
                    reads.append(argv)
                argv = []
            else:
                argv.append(token)
    return reads


# A command line that sets or names an environment variable (PATH=x pwsh ..., $env:PATH=...; export, setx,
# [Environment]::SetEnvironmentVariable) could make the script start another python or gh, or send gh elsewhere
# (GH_HOST, GH_REPO): no standing yes. GH_TOKEN alone is allowed (the release owner's own `gh auth token`).
# Default True: the standing yes counts only where the whole command line was checked (_money_or_deploy).
_RELEASE_ENV_SET = contextvars.ContextVar("release_env_set")
_ENV_TOUCH = re.compile(r"(?:^|[\s;&|(])(?:\$\{?env:(\w+)|([A-Za-z_]\w*)\+?=|(export|setx?|set-item|new-item|"
                        r"remove-item|clear-item|set-variable)\s|(\[(?:system\.)?environment\]::))", re.I)


def _sets_environment(command: str) -> bool:
    return any((match.group(1) or match.group(2) or "").upper() != "GH_TOKEN" for match in _ENV_TOUCH.finditer(command))


def _script_runs(token: str, cwd: str, depth: int, leaf, args=None) -> bool:
    """A script file whose name or body (when it exists and is under 64 KB) says deploy or publish, or runs a deploy.
    Only deploys are judged inside script files: running his own script that pushes stays his own work."""
    if leaf is not _deploy_leaf:
        return False
    if re.search(r"deploy|publish", Path(token.replace("\\", "/")).name, re.I):
        return True
    path = Path(token) if Path(token).is_absolute() else Path(cwd or ".") / token
    try:
        if path.is_file() and path.stat().st_size < 64 * 1024:
            body = path.read_text(encoding="utf-8", errors="ignore")
            # A deploy or publish word anywhere in the body asks, whatever programs it runs (effects review
            # 853be2354b30: the commands-only reading is removed, fail closed).
            return bool(re.search(r"deploy|publish", body, re.I)) or _deploy_text(body, cwd, depth)
    except OSError:
        return True  # a script that is there but cannot be read is never waved through
    return False


def _npm_script_deploys(script: str, cwd: str, depth: int) -> bool:
    """npm run <script>: its name says deploy/publish/release, or its package.json body runs a deploy."""
    if re.search(r"deploy|publish|release", script, re.I):
        return True
    try:
        scripts = json.loads((Path(cwd or ".") / "package.json").read_text(encoding="utf-8")).get("scripts")
    except (OSError, ValueError, AttributeError):
        return False
    body = scripts.get(script) if isinstance(scripts, dict) else None
    return isinstance(body, str) and _deploy_text(body, cwd, depth)


def _code(args: list):
    """The code an interpreter one-liner runs (python -c / -Ic, node -e / --eval, perl -le, deno eval, ...), else None."""
    return next((args[i + 1] for i, arg in enumerate(args[:-1])
                 if arg in _CODE_FLAGS or re.fullmatch(r"-[A-Za-z]*[ce]", arg)), None)


def _b64(word: str) -> str:
    """The text a base64 word decodes to (UTF-8 or UTF-16), else ""."""
    if len(word) < 8 or not re.fullmatch(r"[A-Za-z0-9+/_-]+={0,2}", word):
        return ""
    try:
        raw = base64.b64decode(word + "=" * (-len(word) % 4), altchars=b"-_" if re.search(r"[-_]", word) else None)
    except ValueError:
        return ""
    for codec in ("utf-8", "utf-16-le"):
        try:
            text = raw.decode(codec)
        except UnicodeDecodeError:
            continue
        if text.strip() and all(ch.isprintable() or ch.isspace() for ch in text):
            return text
    return ""


def _reads_stdin(argv: list) -> bool:
    """A command that runs what is piped or redirected into it: a shell with no script, iex with no argument, xargs."""
    name, args = _program_name(argv[0]), argv[1:]
    if name == "xargs":
        return True
    if name in _EVALS:
        return not args
    if name in _SHELLS:
        return "-" in args or "-s" in args or not any(
            re.fullmatch(r"-[a-zA-Z]*c[a-zA-Z]*", arg) or not arg.startswith(("-", "+")) for arg in args)
    if name in _PWSH:
        return "-" in args or not any(not arg.startswith(("-", "/")) or arg.lower().lstrip("-/")[:1] in ("c", "f", "e")
                                      for arg in args)
    if name == "cmd":
        return not any(arg.lower() in ("/c", "/k", "/r") for arg in args)
    return name == "source" and args[:1] in (["/dev/stdin"], ["-"])


def _kube_local(args: list) -> bool:
    """kubectl talks to a local cluster: its --context, else the kubeconfig's current-context, is a local one."""
    context = ""
    for index, arg in enumerate(args):
        if arg.startswith("--context="):
            context = arg.split("=", 1)[1]
        elif arg == "--context" and index + 1 < len(args):
            context = args[index + 1]
    if not context:
        if _warm():
            return False  # KUBECONFIG is the caller's, not the app's: the hook reads it
        config = (os.environ.get("KUBECONFIG") or "").split(os.pathsep)[0] or str(Path.home() / ".kube" / "config")
        try:
            found = re.search(r"^current-context:\s*['\"]?([^'\"\s]+)", Path(config).read_text(encoding="utf-8"), re.M)
        except OSError:
            found = None
        context = found.group(1) if found else ""
    return bool(_LOCAL_KUBE.match(context))


def _risky_code(text: str, leaf) -> bool:
    """Unparsed inline code naming the vocabulary: judged once, as money-or-deploy, so its card is that one. Every
    literal counts, a match pattern's included (effects round 4, 5d7e58188561 A: the match-literal stripping is
    removed)."""
    vocabulary = _INLINE_MONEY_OR_DEPLOY if _ONLY_MONEY_OR_DEPLOY.get(False) else _INLINE_RISK
    return leaf is _deploy_leaf and bool(vocabulary.search(text))


def _wrapped(argv: list, cwd: str, depth: int, leaf) -> bool:
    """The program a wrapper or runner starts: its first plain word, or any known program or script after it."""
    if leaf is _delete_leaf:  # sudo -u x, xargs -n 1, timeout 5: the verb after the wrapper's own options
        for index in range(1, len(argv)):
            word, name = argv[index], _program_name(argv[index])
            if name in _DELETE_VERBS or name == "find":
                if _runs(argv[index:], cwd, depth, leaf):
                    return True
                break
            if not (word.startswith(("-", "/")) or re.fullmatch(r"\w+=.*|\d+[smhd]?", word)
                    or argv[index - 1].startswith("-") and name not in _KNOWN):
                break  # sudo docker rm, xargs git rm: that word is the program, what follows is its own
    first = next((index for index, arg in enumerate(argv) if index and not arg.startswith("-")
                  and not re.fullmatch(r"\w+=.*", arg)), None)
    return any(_runs(argv[index:], cwd, depth, leaf) for index in range(1, len(argv)) if index == first
               or _program_name(argv[index]) in _KNOWN or _SCRIPT_EXT.search(argv[index]))


def _runs(argv: list, cwd: str, depth: int, leaf) -> bool:
    """One command, as words, does what leaf judges (a deploy, a publish), itself or through any shell, wrapper,
    runner, eval or interpreter one-liner it starts."""
    while argv:
        # Two extra readings, each only able to hold more: $r=fly deploy starts in the same word as the name, and
        # % { fly deploy } runs what its block says. The line is then judged as it always was.
        glued = re.fullmatch(r"\$[\w:]+=(\S+)", argv[0])
        if glued and argv[1:] and (re.fullmatch(r"[A-Za-z][\w.-]*", glued[1]) or _SCRIPT_EXT.search(glued[1])) \
                and _runs([glued[1]] + argv[1:], cwd, depth, leaf):
            return True
        if argv[0].lower() in ("%", "?", "foreach", "foreach-object", "where-object"):
            block = [word.strip("{}") for word in argv[1:] if word.strip("{}")]
            if block and _runs(block, cwd, depth, leaf):
                return True
        if re.fullmatch(r"\w+=.*|\$[\w:]+=.*", argv[0], re.S) or argv[0] in (
                "=", "{", "}", "!", "$", "@", "if", "then", "else", "elif", "do", "while", "until"):
            argv = argv[1:]  # VAR=x, { ... }, ! and shell keywords run the command after them
        elif re.fullmatch(r"\$[\w:]+", argv[0]) and argv[1:2] in (["="], ["+="]):
            argv = argv[2:]  # $x = <command>
        else:
            break
    if not argv:
        return False
    if "$" in argv[0] or re.fullmatch(r"%\w+%", argv[0]):
        return leaf(_COMPUTED, argv[1:], cwd, depth)  # $X deploy, $(which fly) deploy: the program is computed
    name, args = _program_name(argv[0]), argv[1:]
    low = [arg.lower() for arg in args]
    if name in _SHELLS:
        index = 0
        while index < len(args):
            arg = args[index]
            if re.fullmatch(r"-[a-zA-Z]*c[a-zA-Z]*", arg):  # -c, -lc, -ec, -xec: the next word is the script
                return index + 1 >= len(args) or _text_runs(args[index + 1], cwd, depth, leaf)
            if arg in ("-o", "+o", "--rcfile", "--init-file"):
                index += 2
                continue
            if not arg.startswith(("-", "+")):
                return _script_runs(arg, cwd, depth, leaf)  # bash x.sh
            index += 1
        return False  # reads its commands from stdin: see the pipe rule in _text_runs
    if name in _PWSH:
        index = 0
        while index < len(args):
            arg = "-" + args[index][1:].lower() if args[index][:1] in "-/" else args[index]
            rest = args[index + 1:]
            if arg == "-":
                return False
            if arg in ("-e", "-ec") or (len(arg) >= 3 and "-encodedcommand".startswith(arg)):
                try:
                    script = base64.b64decode(rest[0], validate=False).decode("utf-16-le")
                except (IndexError, ValueError):
                    return True  # code that cannot be read is never waved through
                return _text_runs(script, cwd, depth, leaf)
            if len(arg) >= 2 and "-command".startswith(arg):
                return _risky_code(" ".join(rest), leaf) or _text_runs(" ".join(rest), cwd, depth, leaf)
            if len(arg) >= 2 and "-file".startswith(arg):
                return bool(rest) and _script_runs(rest[0], cwd, depth, leaf, rest[1:])
            if arg in _PWSH_VALUE_SHORT or (len(arg) >= 3 and any(flag.startswith(arg) for flag in _PWSH_VALUE_FLAGS)):
                index += 2
                continue
            if not arg.startswith("-"):  # pwsh x.ps1 runs a file; powershell "fly deploy" runs a command
                return _script_runs(args[index], cwd, depth, leaf, args[index + 1:]) or _text_runs(" ".join(args[index:]), cwd, depth,
                                                                                 leaf)
            index += 1
        return False
    if name == "cmd":
        for index, arg in enumerate(low):
            if arg in ("/c", "/k", "/r"):
                text = " ".join(args[index + 1:])
                return _risky_code(text, leaf) or _text_runs(text, cwd, depth, leaf)
        return False
    if name in _EVALS:
        return _text_runs(" ".join(args), cwd, depth, leaf)
    if name in _SOURCE:  # . ./x.ps1 runs a file; PowerShell . <command> runs the command
        return bool(args) and (_script_runs(args[0], cwd, depth, leaf) or _runs(args, cwd, depth, leaf))
    if name == "env":  # env -S "fly deploy" splits its string into a command
        for index, arg in enumerate(args):
            if arg == "-S" or arg == "--split-string" or arg.startswith(("--split-string=", "-S")):
                head = arg.split("=", 1)[1] if "=" in arg else arg[2:] if arg.startswith("-S") else ""
                return _text_runs(" ".join(([head] if head else []) + args[index + 1:]), cwd, depth, leaf)
    if name in _WRAPPERS:  # sudo -u x fly deploy, npx vercel --prod, Start-Process flyctl -ArgumentList deploy
        return _wrapped(argv, cwd, depth, leaf)
    if name in _RUNNER_SUBS:  # npm exec -- fly deploy, uv run twine upload, uv tool run twine upload
        subs = _RUNNER_SUBS[name]
        at = next((index for index, arg in enumerate(low) if arg in subs), None)
        if at is not None:
            rest = args[at + 1:]
            rest = rest[1:] if rest[:1] and rest[0].lower() in subs else rest
            if "--" in rest:  # npm exec -- fly deploy runs fly; npm exec vercel -- --prod passes --prod to vercel
                cut = rest.index("--")
                named = any(not arg.startswith("-") for arg in rest[:cut])
                rest = rest[:cut] + rest[cut + 1:] if named else rest[cut + 1:]
            if _wrapped(["_"] + rest, cwd, depth, leaf):
                return True
    module = next((index for index, arg in enumerate(args) if re.fullmatch(r"-m\S*", arg)), None)
    if _PYTHON.fullmatch(name) and module is not None:  # python -m twine upload, python -mtwine upload
        head = args[module][2:]
        return _runs(([head] if head else []) + args[module + 1:], cwd, depth, leaf)
    code = _code(args) if _INTERPRETER.fullmatch(name) else None
    if code and _risky_code(code, leaf):
        return True  # python -c, node -e, perl/ruby -e whose code names a deploy, payment, send or such a host
    # python -c "subprocess.run(['fly','deploy'])": its string literals as commands. Deploys only, like script files:
    # a one-liner that runs his own git push stays his own work (test_approve_payload).
    if code and leaf is _deploy_leaf and _SPAWNS.search(code):
        literals = [next(group for group in found.groups() if group is not None) for found in _LITERAL.finditer(code)]
        if any(_text_runs(" ".join(literals[index:]), cwd, depth, leaf) or _text_runs(literal, cwd, depth, leaf)
               for index, literal in enumerate(literals)):
            return True
    if leaf(name, args, cwd, depth):
        return True
    if _SCRIPT_EXT.search(argv[0]) or "/" in argv[0].replace("\\", "/"):
        return _script_runs(argv[0], cwd, depth, leaf, args)  # ./x.sh, C:\ops\x.ps1, & ./x.ps1
    return False


# Programs whose --dry-run is documented to change nothing (npm-family only for publish: npm run ignores it).
_DRY_RUN_PUBLISH = frozenset({"npm", "pnpm", "bun", "cargo", "poetry"})
# kubectl, helm and wrangler: only subcommands whose --dry-run is documented; a plugin may ignore the flag.
_DRY_RUN_ANY = {
    "kubectl": frozenset({"apply", "create", "delete", "patch", "replace", "run", "expose", "annotate", "label",
                          "autoscale", "set", "taint", "drain", "cordon", "uncordon"}),
    "helm": frozenset({"install", "upgrade", "uninstall", "rollback"}),
    "wrangler": frozenset({"deploy", "publish"}),
}
_DRY_RUN_GLOBALS = {
    "kubectl": frozenset({"--context", "--namespace", "-n", "--kubeconfig", "--cluster", "--user", "--server", "-s"}),
    "helm": frozenset({"--kube-context", "--namespace", "-n", "--kubeconfig"}),
    "wrangler": frozenset({"--config", "-c", "--env", "-e"}),
}
_DRY_RUN_MODES = frozenset({"client", "server"})  # kubectl and helm only; anything else (none, false) really runs


def _dry_run(name: str, low: list) -> bool:
    """Provably effect-free: a known CLI's dry run. Only the LAST dry-run word counts (--dry-run --dry-run=none
    applies), and only a value the program honours: bare or =true, or =client/=server for kubectl and helm. An
    abbreviation or negation (--dry, --no-dry-run) last, or a bare flag before a plain word (npm --dry-run false),
    is not trusted. npm-family publish must be the first plain word (npm run publish is a script). A script's own
    -DryRun is never trusted."""
    if not ROUTINE_EXEMPTIONS:
        return False
    low = low[:low.index("--")] if "--" in low else low  # after a bare --, words belong to the launched program
    words = [(index, arg) for index, arg in enumerate(low)
             if len(stem := re.sub(r"^--?(no-?)?", "", arg).split("=")[0]) >= 2
             and ("dry-run".startswith(stem) or stem in ("dryrun", "dry_run"))]
    if not words:
        return False
    index, last = words[-1]
    _, equals, value = last.partition("=")
    if not last.startswith("--dry-run") or last not in ("--dry-run", "--dry-run=" + value):
        return False
    if not equals and index + 1 < len(low) and not low[index + 1].startswith("-"):
        return False  # npm reads `--dry-run false` as dry-run=false; kubectl takes the word as an argument
    if equals and value != "true" and not (value in _DRY_RUN_MODES and name in ("kubectl", "helm")):
        return False
    if name in _DRY_RUN_ANY:
        return _dry_run_verb(name, low) in _DRY_RUN_ANY[name]
    plain = [arg for arg in low if not arg.startswith("-")]
    return name in _DRY_RUN_PUBLISH and plain[:1] == ["publish"]


def _dry_run_verb(name: str, low: list) -> str:
    """The subcommand: the first plain word, skipping only the known global flags that take a separate value
    (kubectl --context prod apply). Any other word first (a plugin, an unknown flag's value) is the verb, so an
    unknown verb or plugin fails closed."""
    takes_value, index = _DRY_RUN_GLOBALS.get(name, frozenset()), 0
    while index < len(low):
        arg = low[index]
        if not arg.startswith("-"):
            return arg
        index += 2 if arg in takes_value else 1
    return ""


def _deploy_leaf(name: str, args: list, cwd: str, depth: int) -> bool:
    """A program and its words put something live: fly deploy, vercel --prod, npm publish, a deploy npm script."""
    low = [arg.lower() for arg in args]
    plain = [arg for arg in low if not arg.startswith("-")]
    if _dry_run(name, low):
        return False
    if name == _COMPUTED:
        return any(arg in _DEPLOY_WORDS for arg in low)
    if name in ("npm", "pnpm", "yarn", "bun"):
        if "publish" in low:
            return True
        script = plain[1] if plain[:1] in (["run"], ["run-script"]) and len(plain) > 1 else (
            plain[0] if name != "npm" and plain else "")
        return bool(script) and _npm_script_deploys(script, cwd, depth)
    if name in _DEPLOY_VERBS:
        verbs = _DEPLOY_VERBS[name]
        return any(arg in verbs or set(re.split(r"[:/]", arg)) & verbs for arg in plain)
    if name == "surge":
        return not set(plain) & {"login", "logout", "whoami", "list", "token", "help"} and "--help" not in low
    if name == "aws":
        verb = next((arg for arg in plain if arg in ("cp", "sync", "mv")), None)
        source = plain[plain.index(verb) + 1] if verb and plain.index(verb) + 1 < len(plain) else ""
        return any("deploy" in arg for arg in plain) or "public-read" in plain or "update-function-code" in plain or bool(
            "s3" in plain and verb and not source.startswith("s3://") and any(arg.startswith("s3://") for arg in plain))
    if name == "stripe":
        return bool(set(plain) & _STRIPE_WRITES)
    if name == "vercel":  # bare vercel deploys: it is the default command
        return any(arg.startswith("--prod") or arg == "--target=production" for arg in low) or "promote" in low or (
            "--target" in low and "production" in low) or (plain[:1] in ([], ["deploy"], ["redeploy"]) and not
                                                             {"--version", "-v", "--help", "-h"} & set(low))
    if name == "netlify":
        return "deploy" in low and any(arg.startswith("--prod") for arg in low)
    if name == "gh":
        return ("release" in low and "create" in low[low.index("release"):]) or (
            plain[:1] == ["workflow"] and "run" in plain)
    if name == "ssh":  # ssh host ./deploy.sh: the remote command names or runs a deploy
        index = 0
        while index < len(args) and args[index].startswith("-"):
            index += 2 if args[index] in _SSH_VALUE_FLAGS else 1
        remote = " ".join(args[index + 1:])
        return bool(remote) and (bool(re.search(r"deploy", remote, re.I)) or _deploy_text(remote, cwd, depth))
    if name == "twine":
        return "upload" in low
    if name == "cargo":
        return "publish" in low
    if name in ("terraform", "tofu"):
        return "apply" in low or "destroy" in low
    if name == "kubectl":
        changes = "apply" in plain or ("set" in plain and "image" in plain[plain.index("set"):]) or (
            "rollout" in plain and not {"status", "history"} & set(plain))
        return changes and not _kube_local(args)
    if name in ("docker", "podman"):
        return "push" in low or "--push" in low
    return False


def _curl_writes(args: list) -> bool:
    """curl sends data: -d/-F/-T in any spelling (-dx=1, -sd), --data*/--json/--form/--upload-file, or a write method."""
    for index, arg in enumerate(args):
        method = None
        if arg.startswith("--"):
            key, _, value = arg.partition("=")
            if key.startswith(("--data", "--json", "--form", "--upload-file")):
                return True
            if key == "--request":
                method = value or (args[index + 1] if index + 1 < len(args) else "")
        elif arg.startswith("-") and len(arg) > 1:
            for at, flag in enumerate(arg[1:], 1):
                if flag in "dFT":
                    return True
                if flag == "X":
                    method = arg[at + 1:] or (args[index + 1] if index + 1 < len(args) else "")
                    break
                if flag in _CURL_VALUE_SHORT:
                    break
        if method is not None and method.lower() in _HTTP_WRITES:
            return True
    return False


def _web_writes(args: list) -> bool:
    """Invoke-RestMethod / Invoke-WebRequest (irm, iwr) send: -Method Post|Put|Patch|Delete in any spelling
    (-Method:Post, -Meth Post), or -Body / -InFile / -Form."""
    for index, arg in enumerate(args):
        if not arg.startswith("-") or len(arg) < 3:
            continue
        key, _, value = arg[1:].lower().partition(":")
        if len(key) >= 2 and ("method".startswith(key) or "custommethod".startswith(key)):
            if (value or (args[index + 1] if index + 1 < len(args) else "")).lower() in _HTTP_WRITES:
                return True
        if (len(key) >= 2 and "body".startswith(key)) or (len(key) >= 3 and ("infile".startswith(key)
                                                                             or "form".startswith(key))):
            return True
    return False


def _gh_writes(low: list) -> bool:
    """gh writes to GitHub: gh api with a write method or fields (-f/-F/--input), or pr/issue/release/gist/repo
    create, edit, comment, review, merge, ..."""
    plain, index = [], 0
    while index < len(low):
        arg = low[index]
        if arg.startswith("-"):
            index += 2 if arg in _GH_VALUE_FLAGS and "=" not in arg else 1
            continue
        plain.append(arg)
        index += 1
    if plain[:1] == ["api"]:
        for index, arg in enumerate(low):
            method = (low[index + 1] if index + 1 < len(low) else "") if arg in ("-x", "--method") else \
                arg[2:] if arg.startswith("-x") else arg.split("=", 1)[1] if arg.startswith("--method=") else None
            if method is not None:
                return method in _HTTP_WRITES
        return any(arg in ("-f", "--field", "--raw-field", "--input") or arg.startswith(("--field=", "--raw-field=",
                                                                                         "--input="))
                   or re.fullmatch(r"-f\S+", arg) for arg in low)
    return len(plain) > 1 and plain[0] in _GH_NOUNS and plain[1] in _GH_WRITES


def _publish_leaf(name: str, args: list, cwd: str, depth: int) -> bool:
    """A program and its words push, post or upload: git push (any global flags), gh writes, curl/wget/irm/iwr
    sending data, npm publish, twine upload, cargo publish, scp, an interpreter one-liner that POSTs."""
    low = [arg.lower() for arg in args]
    if _dry_run(name, low):
        return False
    if name == "git":  # git push, git subtree push, git send-pack, git -c alias.p=push p, git -c alias.x='!...' x
        index, aliases = 0, {}
        while index < len(args) and args[index].startswith("-"):
            if args[index] == "-c" and index + 1 < len(args) and low[index + 1].startswith("alias."):
                key, _, value = args[index + 1].partition("=")
                aliases[key[6:].lower()] = value.strip()
            index += 2 if args[index] in _GIT_VALUE_FLAGS else 1
        if index >= len(args):
            return False
        sub = low[index]
        if sub in aliases:
            return aliases[sub].startswith("!") or aliases[sub].split()[:1] == ["push"]
        return sub in ("push", "send-pack") or (sub == "subtree" and "push" in low[index + 1:])
    if name == "rsync":  # to a remote host:path or rsync:// module
        return any(_REMOTE_PATH.match(arg) for arg in args if not arg.startswith("-"))
    if name == "send-mailmessage":
        return True
    if name == "gh":
        return _gh_writes(low)
    if name in ("npm", "pnpm", "yarn", "bun"):
        return "publish" in low
    if name in ("twine", "cargo"):
        return ("upload" if name == "twine" else "publish") in low
    if name == "scp":
        return True
    if name == "curl":  # -K/--config hides the method and data: asks when the line names a payment or public host
        config = any(arg == "--config" or arg.startswith(("--config=", "-K")) for arg in args)
        return _curl_writes(args) or _web_writes(args) or (config and bool(_RISKY_HOST.search(" ".join(args))))
    if name == "wget":
        return any(arg.startswith(("--post-data", "--post-file", "--body-data", "--body-file")) for arg in low) or any(
            (arg.split("=", 1)[1] if arg.startswith("--method=") else low[index + 1] if arg == "--method"
             and index + 1 < len(low) else "") in _HTTP_WRITES for index, arg in enumerate(low))
    if name in ("invoke-restmethod", "invoke-webrequest", "irm", "iwr"):
        # shortcut: a splatted @p hides its Method, so it asks; resolve the hashtable if GET splats turn up in work
        return _web_writes(args) or any(re.fullmatch(r"@\w+", arg) for arg in args)
    if _INTERPRETER.fullmatch(name):
        code = _code(args)
        return bool(code and _CODE_WRITES.search(code))
    return False


def _ships_leaf(name: str, args: list, cwd: str, depth: int) -> bool:
    """Deploys Run without asking still holds: copying up to a server, pushing gh-pages, a release through gh api."""
    low = [arg.lower() for arg in args]
    if name in ("rsync", "git") and "--dry-run" in low:  # both document --dry-run as changing nothing
        return False
    if name in ("rsync", "scp"):
        plain = [arg for arg in args if not arg.startswith("-")]
        return len(plain) > 1 and bool(_REMOTE_PATH.match(plain[-1]))  # up to a server, not a download
    if name == "git":
        return _publish_leaf(name, args, cwd, depth) and any("gh-pages" in arg for arg in low)
    return name == "gh" and _gh_writes(low) and any(re.search(r"repos/[^/]+/[^/]+/releases", arg) for arg in low)


def _cache_find(args: list) -> bool:
    """find ... -name <one rebuildable cache> ... -delete: the name filter stands before the delete, nothing widens it."""
    before = args[:args.index("-delete")] if "-delete" in args else []
    names = [after for arg, after in zip(before, before[1:]) if arg in ("-name", "-iname")]
    return (len(names) == 1 and names[0] in _CACHE_NAMES and args.count("-delete") == 1
            and not {"-o", "-or", "-not", "!", "(", "\\(", ",", "-exec", "-execdir", "-ok"} & set(args))


def _delete_leaf(name: str, args: list, cwd: str, depth: int) -> bool:
    """A program and its words delete files: a delete verb, find -delete / -exec rm, git clean -f or reset --hard,
    a format, or a removal call. git rm and docker rm are subcommands, not this."""
    if name in _DELETE_VERBS or name.endswith("]::delete"):
        return True
    low = [arg.lower() for arg in args]
    if any(arg.startswith("{") and " " not in arg and _runs([arg[1:]] + args[index + 1:], cwd, depth + 1, _delete_leaf)
           for index, arg in enumerate(args)):
        return True  # ForEach-Object { rm $_ }
    if name == "find":
        return "-delete" in low and not _cache_find(args) or any(
            arg in ("-exec", "-execdir", "-ok") and (
                _program_name(args[index + 1]) in _DELETE_VERBS
                or _program_name(args[index + 1]) in _SHELLS and _runs(args[index + 1:], cwd, depth + 1, _delete_leaf))
            for index, arg in enumerate(low[:-1]))
    if name == "git":
        index = 0
        while index < len(args) and args[index].startswith("-"):
            index += 2 if args[index] in _GIT_VALUE_FLAGS else 1
        sub, rest = low[index:index + 1], low[index + 1:]
        return (sub == ["clean"] and any(re.match(r"-\w*f|--force", arg) for arg in rest)
                or sub == ["reset"] and "--hard" in rest)
    if name == "format":
        return any(re.fullmatch(r"[a-z]:", arg) for arg in low)
    code = _code(args) if _INTERPRETER.fullmatch(name) else None
    return bool(code and (_FILE_REMOVAL_CALL.search(code) or _QUOTED_DELETE.search(code)))


# A quoted text (kept whole), or a comment to the end of its line.
_QUOTED_OR_COMMENT = re.compile(_QUOTED.pattern + r"|(?<![^\s;&|()])#[^\n]*")


def _line_deletes(command: str) -> bool:
    """A delete at command position somewhere on this line: not a word in a message, a comment or a subcommand."""
    text = _QUOTED_OR_COMMENT.sub(lambda m: "" if m.group(0).startswith("#") else m.group(0), command)
    text = re.sub(r"(?i)(\bcmd(?:\.exe)?\s+)(?://c|/r)\b", r"\1/c", text)  # Git Bash writes //c; /r is /c
    unquoted = _QUOTED.sub(lambda m: "''" if re.search(r"\s", m.group(0)) else m.group(0), text)
    live = _QUOTED.sub(lambda m: "''" if m.group(2) is not None else m.group(0), text)  # single quotes run nothing
    return (bool(_FILE_REMOVAL_CALL.search(unquoted)) or _text_runs(text, "", 0, _delete_leaf)
            or bool(_BLOCKS.search(unquoted)) and _text_runs(re.sub(r"[{}]", ";", text), "", 0, _delete_leaf)
            or any(_text_runs(body, "", 1, _delete_leaf) for _start, _end, body in _substitutions(live)))


def _text_runs(text: str, cwd: str, depth: int, leaf) -> bool:
    """Some command this shell text runs does what leaf judges, at any depth of shell wrappers, through variables,
    aliases, command substitution, and text (or base64) piped or redirected into a shell, iex or xargs."""
    if depth > 8:
        return True  # wrappers nested this deep are never waved through
    # each body is shorter than its line, so this ends; it spends none of the wrapper depth
    if leaf is _deploy_leaf and any(_text_runs(inner, cwd, depth, leaf) for inner in _quoted_runs(text)):
        return True  # "$(fly deploy)": quoted, and still run
    # _reads joins ('x') to x, which would unmake a removal call: a delete is also read as typed
    for body in ([text] if leaf is _delete_leaf else []) + _reads(text):
        commands = _resolve(_lines(body))
        # cd x && ./run.ps1: the script is read where it runs. A cd can fail (cd missing || ./run.ps1) and popd can
        # return, so every folder the line may be in is judged: any of them running it counts (fail closed).
        folders = [cwd]
        moved = False
        for argv in commands if not CD_FOLLOWING else ():  # every command judged in cwd, as in build 0b5c1c3
            # After a cd the folder a relative script runs in is not judged: any relative script then asks (fail
            # closed, Codex release review 6a181b61c917).
            if moved and leaf is _deploy_leaf and any(_relative_script(word) for word in argv):
                return True
            moved |= _program_name(argv[0]) in ("cd", "chdir", "pushd", "popd", "set-location", "sl", "push-location",
                                                "pop-location")
            if _runs(argv, cwd, depth + 1, leaf):
                return True
        for argv in commands if CD_FOLLOWING else ():
            if _program_name(argv[0]) in ("cd", "chdir", "pushd", "set-location", "sl") and any(
                    re.match(r"^[\\/]{2}", arg.strip("\"'")) for arg in argv[1:]):
                return True  # a network share: never followed (a file check there sends his NTLM hash); his card
            moved = [_cd(argv, here) for here in folders]
            folders += [folder for folder in moved if folder not in folders]
            if any(_runs(argv, here, depth + 1, leaf) for here in folders):
                return True
        # echo "fly deploy" | bash, bash <<< "fly deploy", 'fly deploy' | iex, echo deploy | xargs fly, echo <b64> |
        # base64 -d | bash: what reaches a command that runs its input is the words of the other commands
        if any(_reads_stdin(argv) for argv in commands):
            words = []
            for argv in commands:
                if not _reads_stdin(argv):
                    words += [w for w in argv[1:] if not w.startswith("-")] if _program_name(argv[0]) in _PRODUCERS \
                        else argv
            payloads = [" ".join(words)] + [_b64(word) for word in words]
            payloads += [" ".join([w for w in argv[1:] if not w.startswith("-")] + words) for argv in commands
                         if _program_name(argv[0]) == "xargs"]
            if any(payload and _text_runs(payload, cwd, depth + 1, leaf) for payload in payloads):
                return True
        if _DECODERS.search(body) and any(_text_runs(decoded, cwd, depth + 1, leaf) for decoded in
                                          (_b64(word) for argv in commands for word in argv) if decoded):
            return True
    return False


def _relative_script(word: str) -> bool:
    """A script named by a relative path (./run.sh, scripts\\deploy.ps1, run.cmd): where it runs depends on the folder."""
    word = str(word).strip("\"'")
    if not word or Path(word).is_absolute() or re.match(r"^/(?:mnt/)?[a-zA-Z](?:/|$)", word):
        return False
    return word.startswith(("./", ".\\", "../", "..\\")) or bool(_SCRIPT_EXT.search(word))


def _cd(argv: list, here: str) -> str:
    """The folder after this command: cd / Set-Location / pushd to a plain path (Git Bash /c/x is C:/x)."""
    plain = [arg for arg in argv[1:] if not arg.startswith("-")]
    if _program_name(argv[0]) not in ("cd", "chdir", "pushd", "set-location", "sl") or len(plain) != 1:
        return here
    return _cd_target(plain[0], here)


def _deploy_text(text: str, cwd: str = "", depth: int = 0) -> bool:
    """Some command this shell text runs deploys."""
    return _text_runs(text, cwd, depth, _deploy_leaf)


def _publish_text(text: str, cwd: str = "") -> bool:
    """Some command this shell text runs pushes, posts or uploads (Net.WebClient Upload* included)."""
    return bool(_UPLOAD_CALL.search(text)) or _text_runs(text, cwd, 0, _publish_leaf)


def _spends(name: str) -> bool:
    return bool(_SPEND.search(name)) and not _READ_VERB.search(name)


# The one release from a deploy hold: a line that runs nothing it reads. Every command on it is one of these names,
# plainly typed. Set-Content and Remove-Item run nothing either; a write and a delete keep their own judgement.
_PURE_READS = frozenset(("get-content", "gc", "cat", "type", "select-string", "sls", "select-object", "where-object",
                         "measure-object", "sort-object", "get-childitem", "gci", "ls", "dir", "test-path", "head",
                         "tail", "grep", "wc", "split-path", "set-content", "remove-item"))
_PLAIN_FILES = frozenset(("set-content", "remove-item"))
_POWERSHELL_ALIASES = frozenset(("sls", "gc", "gci"))  # elsewhere another program: sls is the Serverless Framework
# The one block allowed after ForEach-Object: a single double-quoted text that fills in only the item, a plain
# property of it, or its file hash.
_ITEM = r"\$_(?:\.(?:FullName|Name|Length|LineNumber|Line))?(?![\w(\[])"
_ITEM_TEXT = (r'"(?:[^"`$\\\u201c-\u201e]|' + _ITEM + r"|\$\(\s*" + _ITEM + r"\s*\)|"
              r"\$\(\(\s*Get-FileHash\s+\$_(?:\s+-Algorithm\s+SHA\d+)?\s*\)\.Hash(?:\.Substring\(\d+,\d+\))?\))*" + r'"')
# Read left to right, so a mark inside an earlier quote stays that quote's: that ForEach-Object stage; a quoted text
# that fills in nothing; or a mark that ends any release (a backtick, a redirect, &, a comment, an open quote, a
# typographic quote or dash, a backslash that is not between the parts of a path).
_READ_TOKEN = re.compile(r"(?i)(?P<each>\|\s*(?:%|foreach-object(?![\w-]))\s*\{\s*" + _ITEM_TEXT + r"\s*\})|"
                         r"""(?P<text>'[^'\u2018-\u201b]*'|"(?:[^"`$\\\u201c-\u201e]|\$(?![({])|\\[\w.~-])*")|"""
                         r"""(?P<bad>[`&<>#"'\u2013-\u2015\u2018-\u201f\x01\x02]|\\(?![\w.~-]))""")
_PLAIN_WHERE = re.compile(r"(?i)(?<![\w-])(where-object)\s+\{\s*\$_(?:\.[a-z]\w*)?\s+-[a-z]+\s+(?:[\x01-\x03]|[\w.*-]+)\s*\}")
_GIT_READS = frozenset(("diff", "log", "show", "status", "rev-parse"))


def _pure_read(command: str, powershell: bool) -> bool:
    """$o = Get-Content f | Select-String x; bash x=$(cat f); git diff; $p = "a/path"; printing what was read. Anything
    else is not this. A quoted text becomes \x01, a quoted commit id \x02, a quoted path \x03."""
    bad = []

    def mark(found):
        if found["bad"]:
            bad.append(found["bad"])
        if found["each"]:
            return "| measure-object"
        if re.fullmatch(r"""["'][0-9a-fA-F]{4,64}["']""", found[0]):
            return "\x02"
        path = re.fullmatch(r"""["']([\w.~:\\/ -]+)["']""", found[0])
        return "\x03" if path and re.search(r"[\\/]|\.\w+$", path[1]) else "\x01"

    line = _READ_TOKEN.sub(mark, command)
    if bad:
        return False
    line = _PLAIN_WHERE.sub("\\1 \x01", line)
    read, paths = set(), set()  # variables this line set from a pipeline; from a quoted path
    shell_set = set()  # and the bash way, name=$(...): outside PowerShell the two must never share a name
    for statement in filter(None, (part.strip() for part in re.split(r"[;\r\n]+", line))):
        value = re.fullmatch(r"(\$[A-Za-z_]\w*)\s*=\s*([\x02\x03])", statement)
        if value:
            (paths if value[2] == "\x03" else set()).add(value[1].lower())
            continue
        shell = re.fullmatch(r"[A-Za-z_]\w*=\$\((.*)\)", statement)
        given = shell or re.fullmatch(r"(\$[A-Za-z_]\w*)\s*=(.*)", statement)
        stages = [stage.split() for stage in (given[given.lastindex] if given else statement).split("|")]
        if not all(stages):
            return False
        if shell:
            shell_set.add("$" + shell[0].split("=", 1)[0].lower())
        elif given:
            read.add(given[1].lower())
        first = stages[0]
        said = len(first) == 2 and first[0].lower() in ("echo", "write-output")
        if not given and len(first) <= 2 and re.fullmatch(r"\$[A-Za-z_]\w*", first[-1]) and (said or len(first) == 1):
            name = first[-1].lower()
            # Printing a variable. Alone and unsaid, bash would run it: only one this line read in the $o= form.
            if not said and not powershell and name == "$_":
                return False  # bash sets $_ itself
            if not said and not (powershell and name not in paths or name in read
                                 or len(stages) > 1 and name in paths):
                return False
            stages = stages[1:]
        for at, (name, *words) in enumerate(stages):
            if name.lower() == "git":
                if not words or words[0] not in _GIT_READS or any(
                        "\\" in word and (word[0] in "-\\" or not powershell) for word in words) or any(
                        re.match(r"(?i)-o|-c|--o|--ext|--textc", word) or re.search(r"[(){}@%\x01-\x03]|::", word)
                        or "$" in word and (word.lower() in read | paths or not re.fullmatch(r"\$\w+", word))
                        for word in words):
                    return False
            elif name.lower() not in _PURE_READS or not powershell and name.lower() in _POWERSHELL_ALIASES and not (
                    at == 0 and given and not shell) or any(
                    re.search(r"[(){}@%]|::", word) or "$" in word
                    and not re.fullmatch(r"\$(?:env:)?\w+(?:[\\/][\w.*\\/~-]*)?", word) for word in words):
                return False
            elif name.lower() in _PLAIN_FILES and any(
                    re.search(r"[\x01-\x03$]|:(?![\\/])|[A-Za-z]{2,}:", word) for word in words):
                return False  # a file by its plain name: never an alias: or function: drive
    return powershell or not shell_set & (read | paths)


# The second shape of a read: PowerShell that reads files and only looks at what it read. A positive list again: every
# command, .NET type and method on the line is one of these, and anything the lexer does not know ends the release.
_PS_TOKEN = re.compile(
    r"""(?P<space>[ \t]+)|(?P<end>[;\r\n]+)|(?P<text>'(?:[^'\u2018-\u201b]|'')*')|"""
    r"""(?P<filled>"(?:[^"`\u201c-\u201e]|`[rnt])*")|(?P<var>\$(?:env:)?[A-Za-z_]\w*)|(?P<type>\[[A-Za-z][\w.]*\])|"""
    r"""(?P<static>::[A-Za-z]\w*)|(?P<member>\.[A-Za-z_]\w*)|(?P<word>[A-Za-z0-9_%?][\w.:\\/*?~-]*)|"""
    r"""(?P<op>\$\(|@\(|\+\+|--|\+=|-=|\.\.|-[A-Za-z]+:?|[(){}\[\],+\-*/=|!])""")
_PS_COMMANDS = (_PURE_READS - _PLAIN_FILES - {"grep", "head", "tail", "wc"}) | {
    "get-filehash", "out-string", "write-output", "echo", "join-path", "foreach-object", "%", "?"}
_PS_STATICS = {"io.file": {"readallbytes", "readalltext", "readalllines", "readlines", "exists"},
               "regex": {"matches", "match", "ismatch", "replace", "split", "escape"},
               "math": {"min", "max", "abs", "round", "floor", "ceiling"},
               "string": {"join", "format", "isnullorempty", "isnullorwhitespace"},
               "text.encoding": {"utf8", "ascii", "unicode"}}
_PS_CASTS = frozenset(("int", "long", "double", "string", "char", "bool"))
_PS_METHODS = frozenset(("indexof", "lastindexof", "substring", "getstring", "split", "trim", "trimstart", "trimend",
                         "startswith", "endswith", "contains", "tostring", "tolower", "toupper", "padleft", "padright"))


def _pure_expression(command: str, depth: int = 0) -> bool:
    """$t=[IO.File]::ReadAllText('a'); foreach($l in $t -split "`n"){ if($l -match 'x'){ $l } }. Nothing that writes,
    starts a program, reaches the network, calls a variable or reflects."""
    tokens, at = [], 0
    while at < len(command):
        found = _PS_TOKEN.match(command, at)
        if not found or depth > 4:
            return False
        tokens.append((found.lastgroup, found[0], at))
        at = found.end()
    spoken = [token for token in tokens if token[0] != "space"]
    command_next, before = True, ("end", "", -1)
    quoted = set()  # variables the line set to a plain text: a name on its own may be a program to another shell
    for index, (kind, value, start) in enumerate(spoken):
        after = spoken[index + 1] if index + 1 < len(spoken) else ("end", "", -1)
        attached = before[2] >= 0 and before[2] + len(before[1]) == start
        low = value.lower()
        if value.lstrip("\"'").startswith(("\\\\", "//")):
            return False  # a network share
        if kind == "var" and before[0] == "end" and after[0] == "end" and low in quoted:
            return False
        if value == "=" and after[0] in ("text", "filled"):
            quoted.add(before[1].lower())
        # where a command may start, a leading / .. * or ! is a program's path or name, not an operator
        if command_next and kind == "op" and value not in ("(", ")", "{", "}", "$(", "@(", "++", "--") \
                and low != "-not" and not (value == "!" and (after[0] == "var" or after[1] == "(")):
            return False
        if kind == "word" and command_next and not re.fullmatch(r"\d+(?:\.\.\d*)?", value):
            if low not in _PS_COMMANDS and low not in ("if", "else", "elseif", "foreach"):
                return False
            piped = before[1] == "|"
            if (low in ("%", "foreach-object") or piped and low == "foreach") and after[1] != "{":
                return False  # ForEach-Object Delete calls a method by its name
        elif kind == "type":
            name = re.sub(r"^system\.", "", low[1:-1])
            if not (after[0] == "static" and after[1][2:].lower() in _PS_STATICS.get(name, ())
                    or after[0] != "static" and name in _PS_CASTS):
                return False
        elif kind == "static" and not (before[0] == "type" and attached):
            return False
        elif kind == "member" and not (attached and (before[0] in ("var", "member", "static", "text", "filled")
                                                     or before[1] in (")", "]"))
                                       and (after[1] != "(" or low[1:] in _PS_METHODS)):
            return False
        elif value in ("=", "+=", "-=", "++", "--") and (before[0] != "var" or ":" in before[1]):
            return False  # only a variable of this line is set
        elif kind == "filled":
            for opening in re.finditer(r"\$\(", value):
                level, end = 1, opening.end()
                while level and end < len(value) - 1:
                    level += {"(": 1, ")": -1}.get(value[end], 0)
                    end += 1
                if level or not _pure_expression(value[opening.end():end - 1], depth + 1):
                    return False
        command_next = kind == "end" or value in ("|", "{", "}", "(", "$(", "@(", "=", "+=", "-=") or low == "in"
        before = (kind, value, start)
    return True


def _money_or_deploy(tool: str, action_name: str, data, cwd: str = "") -> bool:
    """A payment, a spend or a deploy, whether named by the tool (or the op it dispatches), carried as an amount in its
    arguments, or typed as a shell command (D-056: always asks)."""
    held = data if isinstance(data, dict) else {}
    named = str(held.get("mcp_tool") or "")  # mcp:<server>/<tool>
    ops = [held[key] for key in ("op", "operation") if isinstance(held.get(key), str)]
    if any(_MONEY_OR_DEPLOY.search(name) or _spends(name)
           for name in (action_name, tool.split("__")[-1], re.split(r"[/:]", named)[-1], *ops)):
        return True
    if not (_SHELL.match(tool) or _WRITE.match(tool)) and any(
            str(key).lower() in _MONEY_KEYS for part in _call_parts(held) for key in part):
        return True
    command = data.get("command") or data.get("cmd") or "" if isinstance(data, dict) else ""
    typed = isinstance(command, str)
    command = " ".join(map(str, command)) if isinstance(command, list) else str(command)
    if not command:
        return False
    token = _RELEASE_ENV_SET.set(_sets_environment(command))
    try:
        held_line = _deploy_text(command, cwd or (str(data.get("cwd") or data.get("workdir") or "")
                                                  if isinstance(data, dict) else ""))
        if not held_line or not typed:
            return held_line
        # Codex's "shell" is PowerShell on Windows; under a bash tool a backtick would run.
        spoken = os.name == "nt" and not re.search(r"(?i)bash", tool)
        return not (_pure_read(command, bool(re.search(r"(?i)powershell|pwsh", tool)))
                    or spoken and _pure_expression(command))
    finally:
        _RELEASE_ENV_SET.reset(token)


def _money_or_deploy_anywhere(event: dict, action: str, tool: str, action_name: str, data) -> bool:
    """What Run without asking still holds: a payment, a spend or a deploy, the same verdict however it is made (an
    MCP tool, a shell line, code run inline or in a host program, a copy up to a server, a call to a payment API).
    Unparsed code is judged on money and deploy words only, so a send it makes runs like the same send typed plainly."""
    if _draft_call(event["tool"], data):
        return False
    cwd = event.get("cwd") or ""
    held = data if isinstance(data, dict) else {}
    engine = tool + " " + str(held.get("engine") or held.get("name") or held.get("host") or "")
    code = str(held.get("code") or "") if re.search(r"python|blender|rhino", engine, re.I) else ""
    command = held.get("command") or held.get("cmd") or ""
    command = " ".join(map(str, command)) if isinstance(command, list) else str(command)
    token = _ONLY_MONEY_OR_DEPLOY.set(True)
    try:
        return bool(_money_or_deploy(tool, action_name, data, cwd)
                    or command and _text_runs(command, cwd, 0, _ships_leaf)
                    or code and _runs(["python", "-c", code], cwd, 0, _deploy_leaf)  # what its Python deploys or pays
                    or _PAYMENT_API.search(str(data)) and _leaves_his_account(action, event["tool"], data, cwd))
    finally:
        _ONLY_MONEY_OR_DEPLOY.reset(token)
# Security configuration (e81cf, train 1): an agent changing an agent's hook or permission settings, or the workspace
# hook scripts, always waits for his Approve; anything that writes into ~/.ssh is refused. Judged on the path in
# every write route (file tools, shell redirects and copies, PowerShell cmdlets, interpreter one-liners).
_PATH_END = r"(?=$|[\\/\s\"'`;|&)<>,]|\\n)"
# In his home and in any repository or workspace: a project's own agent settings declare hooks and permissions too,
# a project hook script is what those hooks run, and .mcp.json declares MCP servers (programs an agent starts).
_SECURITY_FILES = (r"\.claude[\\/]+settings[^\\/\s\"'`;|&<>]*\.json", r"\.claude[\\/]+hooks[\\/]+[^\\/\s\"'`;|&<>]+",
                   r"\.codex[\\/]+hooks\.json", r"\.codex[\\/]+config[^\\/\s\"'`;|&<>]*",
                   r"\.gemini[\\/]+settings\.json", r"\.mcp\.json",
                   # OpenCode (spec 1.6, provider agnostic): its config, its project folder (plugins, agents) and
                   # its home folder ~/.config/opencode.
                   r"opencode\.jsonc?", r"\.opencode(?:[\\/]+[^\s\"'`;|&<>]+)?",
                   r"\.config[\\/]+opencode(?:[\\/]+[^\s\"'`;|&<>]+)?")
_ANY_FOLDER = r"(?i)(?:^|(?<=[\\/\s\"'`=]))"  # the name starts a path or a path segment, in any folder
_SSH_DIR = r"\.ssh" + _PATH_END
_HOOK_SCRIPTS = re.compile(r"(?i)00\.GOVERNANCE[\\/]+03\.AGENT-HOOKS" + _PATH_END)
# A shell line that writes: a redirect, a copy or move, a write cmdlet, an in-place edit or an interpreter file write.
_SHELL_WRITES = re.compile(
    r"(?i)(?<![<>])>{1,2}(?![>&])|\b(?:tee|cp|mv|copy|move|xcopy|robocopy|install|ln|touch|truncate|dd|chmod|chown|"
    r"icacls|attrib|ssh-keygen|rm|del|erase|set-content|sc|add-content|ac|out-file|copy-item|cpi|move-item|mi|"
    r"new-item|ni|remove-item|ri|rename-item|ren|clear-content|set-acl|export-\w+)\b|\bsed\b[^|;&]*\s-i|"
    r"\bopen\s*\([^)]*['\"][wax+]|write_(?:text|bytes)|writefile|writealltext|appendalltext|\.write\s*\(")
# Programs that write the paths they are given, or run another command line that may (Codex review B3 #4).
_INDIRECT_WRITES = re.compile(
    r"(?i)\b(?:robocopy|xcopy|copy|move|start-process|saps|start|cmd(?:\.exe)?\s+/[ck]|"
    r"(?:pwsh|powershell)(?:\.exe)?\b[^|;&]*\s-(?:c|command|e|ec|enc|encodedcommand|f|file)\b|"
    r"(?:bash|sh|zsh|wsl)(?:\.exe)?\s+(?:-\w*c\b|-c\b)|(?:python3?|py|node|perl|ruby|php)(?:\.exe)?\s+-[ce]\b|"
    r"git\s+(?:-c\s+\S+\s+)*(?:checkout|restore|apply|am|stash|reset|switch|clone|pull|merge|rebase|worktree)|"
    r"tar\b[^|;&]*\s-?[a-z]*x[a-z]*|expand-archive|unzip|7z\S*\s+[xe]\b|invoke-expression|iex|invoke-command|icm|"
    r"msiexec|rundll32|regsvr32|schtasks|reg\s+(?:add|import|copy|restore|load))\b")
# A shell line that only reads the named file: one reading program per command, no redirect and no write above.
_SHELL_READERS = frozenset({"cat", "type", "get-content", "gc", "head", "tail", "grep", "rg", "findstr",
                            "select-string", "sls", "less", "more", "ls", "dir", "get-childitem", "gci", "test-path",
                            "stat", "wc", "sha256sum", "get-filehash", "get-item", "gi", "jq"})
# Options that make a reading program run another program or write (rg --pre, find -exec, awk system()): never a read.
_EXEC_OPTIONS = re.compile(r"(?i)(?:^|\s)(?:--pre(?:-glob)?\b|-exec(?:dir)?\b|--exec\b|-ok(?:dir)?\b|-delete\b|"
                           r"-fprint\w*\b|-fls\b)|\bxargs\b|\bsystem\s*\(|"
                           r"\|\s*(?:sh|bash|pwsh|powershell|cmd|python3?|node)\b")
_SEPARATORS = frozenset({"|", "||", ";", "&", "&&", "\n"})


def _workspace_read_commands(command):
    """Conservative reader pipelines, including native date filters and git's summary-only diff."""
    text = re.sub(r"(?i)\bWhere-Object\s+[A-Za-z]\w*\s+-(?:eq|ne|gt|ge|lt|le)\s+"
                  r"\(Get-Date\)\.Add(?:Seconds|Minutes|Hours|Days)\(-?\d+\)", "Where-Object", command)
    if (not text.strip() or re.search(r"[<>`$@%{}()\x00-\x1f\x7f]", text)
            or _SHELL_WRITES.search(text) or _INDIRECT_WRITES.search(text) or _EXEC_OPTIONS.search(text)):
        return False
    parts = _commands(text)
    for part in parts:
        if re.fullmatch(r"(?i)Select-Object(?:\s+-(?:First|Skip|Last)\s+\d+)+", part):
            continue  # numeric slicing cannot execute a property expression
        if re.fullmatch(r"(?i)git\s+status(?:\s+(?:--short|--porcelain(?:=v?[12])?|--untracked-files=no|-uno))*", part):
            continue
        if re.fullmatch(r"(?i)git\s+diff\s+--(?:numstat|stat|name-only|name-status|check)", part):
            continue
        words = part.split()
        name = words[0].lower()
        if name not in _SHELL_READERS | _MEASURE_PROGRAMS | {"get-date", "where-object"}:
            return False
        if any(_remote_word(name, word) for word in words[1:]):
            return False
    return bool(parts)


def _executable_basename(word: str) -> str:
    """The executable's basename as typed: quotes, a path and .exe dropped (C:\\...\\powershell.exe -> powershell)."""
    name = re.split(r"[\\/]", word.strip("\"'"))[-1].lower()
    return name[:-4] if name.endswith(".exe") else name


def _encoded_flag(word: str) -> bool:
    """PowerShell's -e, -ec and any unambiguous prefix of -EncodedCommand (-enc, -encoded...)."""
    flag = word.lower().lstrip("-/")
    return word[:1] in "-/" and (flag in ("e", "ec") or len(flag) >= 3 and "encodedcommand".startswith(flag))


def _encoded_bodies(command: str, depth: int = 0) -> list:
    """The -EncodedCommand argument PowerShell itself receives in each command the line runs (Codex re-review 3 #2):
    the executable is parsed, so `echo 'pwsh -enc ...'` and a log search are data; `& "C:\\...\\powershell.exe"
    -EncodedCommand ...` and a shell running PowerShell (cmd /c, bash -c, pwsh -c) are judged.
    Wrappers are opened to a fixed depth (Codex review 4 #2): cmd with its options in any order (/d /s /q then
    /c or /k), bash/sh -c and option clusters such as -lc, env [-i] [VAR=value...], a VAR=value prefix and start
    [/b /wait "title"]. A wrapper that cannot be opened (too deep, unbalanced quotes) around PowerShell yields
    UNREADABLE, which the caller treats as a body it cannot read: it asks."""
    if depth > 4:
        return [UNREADABLE] if re.search(r"(?i)\b(?:pwsh|powershell)\b", command) else []
    try:
        lexer = shlex.shlex(command, posix=False, punctuation_chars="|;&")
        lexer.whitespace_split = True
        words = list(lexer)
    except ValueError:
        return [UNREADABLE] if re.search(r"(?i)\b(?:pwsh|powershell)\b", command) else []
    bodies, start = [], True
    for index, word in enumerate(words):
        if word in _SEPARATORS:
            start = True
            continue
        if not start:
            continue
        start = False
        rest = words[index:]
        rest = rest[:next((i for i, w in enumerate(rest) if w in _SEPARATORS), len(rest))]
        bodies += _command_bodies(rest, depth)
    return bodies


UNREADABLE = "\x00unreadable"


def _command_bodies(words: list, depth: int) -> list:
    """The encoded PowerShell bodies one command (program + arguments) runs, wrappers opened."""
    while words:  # wrappers that only start the next program: env, VAR=value, start
        name = _executable_basename(words[0])
        if re.fullmatch(r"[A-Za-z_]\w*=\S*", words[0]):
            words = words[1:]
        elif name == "env":
            words = words[1:]
            while words and (words[0].startswith("-") or re.fullmatch(r"[A-Za-z_]\w*=\S*", words[0])):
                words = words[1:]
        elif name in ("start", "start-process", "saps"):
            words = words[1:]
            while words and (words[0][:1] in "/-" or words[0][:1] in "\"'" and len(words) > 1):
                words = words[1:]
        else:
            break
    if not words:
        return []
    program, rest = _executable_basename(words[0]), words[1:]
    def inner(at):
        return _encoded_bodies(" ".join(rest[at:]).strip("\"'"), depth + 1)
    if program in ("pwsh", "powershell"):
        bodies = []
        for at, arg in enumerate(rest):
            if _encoded_flag(arg):
                bodies.append(rest[at + 1].strip("\"'") if at + 1 < len(rest) else UNREADABLE)
            elif arg.lower() in ("-c", "-command"):
                bodies += inner(at + 1)
        return bodies
    if program == "cmd":
        for at, arg in enumerate(rest):
            if arg.lower() in ("/c", "/k", "/r"):
                return inner(at + 1)
            if not arg.startswith("/"):
                break
        return []
    if program in ("bash", "sh", "zsh", "dash", "wsl"):
        for at, arg in enumerate(rest):
            if re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", arg):
                return inner(at + 1)
            if not arg.startswith("-"):
                break
    return []


def _env_value(environment, name: str):
    for key, value in environment.items():
        if key.upper() == name.upper():
            return str(value)
    return None


def _expand_vars(text: str, environment) -> str:
    """$VAR, ${VAR}, %VAR%, $env:VAR and ${env:VAR} from the event's environment; an unknown one stays as typed."""
    def swap(match):
        name = next(group for group in match.groups() if group)
        value = _env_value(environment, name)
        return value if value is not None else match.group(0)
    text = re.sub(r"\$\{env:(\w+)\}|\$env:(\w+)", swap, text, flags=re.I)
    text = re.sub(r"%(\w+)%", swap, text)
    return re.sub(r"\$\{(\w+)\}|\$(\w+)", swap, text)


def _home(environment) -> str:
    return str(environment.get("USERPROFILE") or environment.get("HOME") or Path.home())


def _canonical(raw: str, cwd: str, environment) -> str:
    """The real target of a path as Windows opens it (Codex review B3 #2): variables and ~ expanded, \\\\?\\ and
    \\\\localhost\\c$ forms of a drive path, an NTFS stream (:$DATA) and trailing dots or spaces removed, relative to
    the event's folder, links, junctions and 8.3 short names resolved on the nearest existing folder. '' if none."""
    text = _expand_vars(str(raw).strip().strip("\"'"), environment)
    if text == "~" or text.startswith(("~/", "~\\")):
        text = _home(environment) + text[1:]
    text = re.sub(r"^[\\/]{2}[?.][\\/]UNC[\\/]", r"\\\\", text, flags=re.I)
    text = re.sub(r"^[\\/]{2}[?.][\\/]", "", text)
    share = re.match(r"^[\\/]{2}(?:localhost|127\.0\.0\.1|\.)[\\/]([A-Za-z])\$(?:[\\/](.*))?$", text, re.I)
    if share:
        text = share.group(1) + ":\\" + (share.group(2) or "")
    text = re.sub(r"(?<=[^\\/:]):(?:\$DATA|[^\\/:]*(?::\$DATA)?)$", "", text, flags=re.I) if len(text) > 2 else text
    if not text or re.search(r"[$%`]|\$\(", text):
        return ""  # a variable or substitution still in it: not resolvable here
    if not os.path.isabs(text) and not cwd:
        return ""
    # Text only: nothing on disk is read before the decision, so no link is resolved and no share is probed
    # (admission effects 6f05473d6fe8, design owner option A: junction-resolved protection deferred).
    joined = os.path.normpath(os.path.join(_expand_vars(cwd, environment) if cwd else "", text))
    return re.sub(r"(?<=[^\\/.])[. ]+$", "", joined)  # Windows drops trailing dots and spaces: config. is config


def _canonical_kind(path: str, environment) -> str:
    """The protected kind of an already canonical path (its home spelled the canonical way too)."""
    if not path:
        return ""
    home = os.path.normcase(os.path.normpath(_home(environment)))  # text only, nothing on disk is read
    folded = os.path.normcase(path)
    under = folded == home or folded.startswith(home.rstrip("\\/") + os.sep)
    relative = path[len(home):].lstrip("\\/") if under else ""
    if under and re.match(r"(?i)\.ssh(?:[\\/]|$)", relative):
        return "ssh"
    # The configuration folder itself (a copy, extract or checkout INTO it can write its settings): Codex review B3 #4.
    if re.search(r"(?i)(?:^|[\\/])(?:\.claude(?:[\\/]+hooks)?|\.codex|\.gemini)[\\/]*$", path):
        return "security"
    if _whatsapp_store_file(path, environment):
        return "whatsapp"
    return _protected_kind(path, environment)


# The WhatsApp bridge's own protected files (B13, e81cf): only the app and its bridge write them. The outbox
# (link.sqlite3) and everything else there stay open: agents send through whatsapp_link.send / tell_founder. The
# migration-done marker and the update's last-seen-build file are protected too: rewriting either could fake an
# update and run the founder migration again.
_WHATSAPP_FILES = frozenset({"founders.json", "seal.key", "notes.json", "bridge-modules.json", "founders-migrated"})


def _whatsapp_store_file(path: str, environment) -> bool:
    # Text forms on both sides: the operand is never read on disk before the decision (design owner option A).
    try:
        state = os.path.normcase(os.path.normpath(str(state_directory(environment))))
        install = os.path.normcase(os.path.normpath(str(HERE.parent)))
    except (OSError, ValueError):
        return False
    path = os.path.normcase(path)
    if path in {os.path.join(root, "updates", "last-seen-build") for root in (state, install)}:
        return True
    for folder in ("whatsapp", "whatsapp-accounts"):
        base = os.path.join(state, folder)
        if path.startswith(base + os.sep):
            parts = path[len(base) + 1:].split(os.sep)
            return parts[-1] in _WHATSAPP_FILES or "bridge" in parts[:-1] or parts == ["bridge"]
        if path == os.path.join(base, "bridge"):
            return True
    return False


_KIND_ORDER = ("ssh", "whatsapp", "security")
_KIND_VERDICT = {"ssh": ("refuse", "ssh-write"), "whatsapp": ("refuse", "whatsapp-store-write"),
                 "security": ("ask", "security-config")}


def _shell_words(command: str, depth: int = 0) -> list:
    """Every word a shell line carries, quoted bodies opened (cmd /c, bash -c, python -c), redirect marks removed."""
    try:
        lexer = shlex.shlex(command, posix=False, punctuation_chars="|;&<>")
        lexer.whitespace_split = True
        words = list(lexer)
    except ValueError:
        return []
    out = []
    for word in words:
        body = word.strip("\"'")
        out.append(body)
        if "=" in body and body.startswith("-"):
            out.append(body.split("=", 1)[1])
        out += re.findall(r"""['"]([^'"]{2,})['"]""", body)  # open(r'path','w') inside a one-liner
        if depth < 3 and (" " in body or "\t" in body) and body != word:
            out += _shell_words(body, depth + 1)
    return out


def _shell_kind(command: str, cwd: str, environment, writes: bool = False) -> tuple[str, bool]:
    """(kind, unresolved): the protected kind of any path the line names, by text and by canonical target, plus
    whether a word that may be a destination could not be resolved (a variable or substitution left). For a writer
    every bare word is resolved too: a relative junction named cfg may be his ~/.ssh (Codex re-review B3 #2).
    Runs only after an Off tool is refused (mode_verdict), never before (effects round 4, 5d7e58188561 B)."""
    # A literal process-local assignment carries data, not a file destination. Retain its value so a later
    # writer using that variable still resolves to the real target. Interpolated/executable values stay judged.
    protection_environment = environment
    environment = {key.upper(): value for key, value in environment.items()}
    # Only a leading sequence is folded: a later assignment must not rewrite an earlier command's target.
    while match := re.match(r'''\s*\$(?:env:(\w+)|\{env:(\w+)\})\s*=\s*
                                (?:'([^']*)'|"([^"$`]*)")[ \t]*(?:;|\n|$)''', command, re.I | re.X):
        environment[(match.group(1) or match.group(2)).upper()] = (
            match.group(3) if match.group(3) is not None else match.group(4))
        command = command[match.end():]
    kinds = {_protected_kind(_expand_vars(command, environment), protection_environment, cwd)}
    unresolved = False
    words = _shell_words(command)
    for word in words:
        word = re.sub(r"^(?:\d*>{1,2}&?|&>{1,2}|<{1,3})", "", word).strip("\"'")  # a redirect mark, never a name's
        if not word or word.startswith("-") and "=" not in word or re.fullmatch(r"//[^/\\]+", word):
            # an option, or a Git Bash Windows switch (//c, //FI): never a path, never resolved (no host lookup)
            continue
        if re.match(r"^(?:\$env:|\$\{env:)?[A-Za-z_]\w*\}?=", word, re.I):
            continue  # VAR=value sets the command's environment (GH_TOKEN=$(gh auth token)): never a destination
        if re.search(r"\$\(|`|\$\{?\w+|%\w+%", _expand_vars(word, environment)):
            unresolved = True
            continue
        if writes or re.search(r"[\\/.~]", word):
            if _SHARE.match(word):
                return "security", unresolved  # a share by its text: the card (design owner, r5)
            kinds.add(_canonical_kind(_canonical(word, cwd, environment), protection_environment))
    if cwd and _SHARE.match(cwd):
        return "security", unresolved
    kinds.add(_canonical_kind(_canonical(cwd, "", environment), protection_environment) if cwd else "")
    kind = next((name for name in _KIND_ORDER if name in kinds), "")
    return kind, unresolved


# A share: any \\ form (\\srv, \\srv\sh, \\?\UNC\...) or a forward //server/share. A forward //X with no further
# slash is how Git Bash passes a Windows switch (cmd //c, tasklist //FI), not a share (design owner ruling).
_SHARE = re.compile(r"^(?:\\\\\?\\UNC\\|\\\\[^\\/:*?\"<>|\s\[\]]|//[^/\\]+/)", re.I)  # a server name never holds ]*?|


def _touches_home(text: str, environment) -> bool:
    return bool(re.search(_home_forms(environment), text + "/", re.I)) or (
        os.path.normcase(_home(environment)) in os.path.normcase(text))


def _home_forms(environment) -> str:
    """Every spelling of his home a call may use: the folder itself, ~, $HOME, %USERPROFILE%, $env:USERPROFILE."""
    return _home_pattern(str(environment.get("USERPROFILE") or environment.get("HOME") or Path.home()).rstrip("\\/"))


@functools.lru_cache(maxsize=16)
def _home_pattern(home: str) -> str:
    literal = r"[\\/]+".join(re.escape(part) for part in re.split(r"[\\/]+", home))
    return (r"(?:" + literal + r"|~|\$HOME|\$\{HOME\}|%USERPROFILE%|%HOME%|\$env:(?:USERPROFILE|HOME)|"
            r"\$\{env:(?:USERPROFILE|HOME)\})[\\/]+")


_SECURITY_ANYWHERE = re.compile(_ANY_FOLDER + r"(?:" + "|".join(_SECURITY_FILES) + r")" + _PATH_END)
@functools.lru_cache(maxsize=16)
def _ssh_patterns(home_forms: str):
    """Compiled once per home spelling: ~/.ssh anywhere, and ~/.ssh relative to a call that runs in his home."""
    relative = r"|(?:^|(?<=[\s\"'`=]))(?:\.[\\/]+)?"
    return (re.compile(r"(?i)(?:" + home_forms + r")" + _SSH_DIR),
            re.compile(r"(?i)(?:" + home_forms + relative + r")" + _SSH_DIR))


def _file_targets(event: dict, action: str = "") -> list[str]:
    """File operands, never replacement text; patch headers declare their own operands."""
    data = event["input"]
    paths = [str(data[key]) for key in ("file_path", "path", "filePath", "notebook_path") if data.get(key)]
    if action == "write":
        paths += [data[key] for key in ("target", "dest", "destination", "output", "to")
                  if isinstance(data.get(key), str) and data[key]]
    for edit in data.get("edits", []) if isinstance(data.get("edits"), list) else []:
        if isinstance(edit, dict) and edit.get("file_path"):
            paths.append(str(edit["file_path"]))
    if event["tool"].lower() == "apply_patch":
        paths += re.findall(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$",
                            "\n".join(_strings(data)), re.M)
    return paths


def _protected_kind(text: str, environment, cwd: str = "") -> str:
    """'ssh' or 'security' when the text names his ~/.ssh or a security configuration file, else ''."""
    anywhere, from_home = _ssh_patterns(_home_forms(environment))
    at_home = bool(cwd) and os.path.normcase(os.path.normpath(cwd)) == os.path.normcase(
        os.path.normpath(_home(environment)))  # text only: the cwd is never read on disk before the decision
    if (from_home if at_home else anywhere).search(text):
        return "ssh"
    if _SECURITY_ANYWHERE.search(text) or _HOOK_SCRIPTS.search(text):
        return "security"
    return ""


@functools.lru_cache(maxsize=1)
def real_profile_directory() -> str:
    """His profile folder from Windows for this process's own token (GetUserProfileDirectoryW), never from the
    environment: an agent's HOME or USERPROFILE can point anywhere. "" when Windows cannot say."""
    if os.name != "nt":
        return ""
    import ctypes
    from ctypes import wintypes
    # Own library instances with full prototypes: a 64-bit handle never travels as a C int.
    advapi, userenv, kernel = (ctypes.WinDLL(name, use_last_error=True) for name in ("advapi32", "userenv", "kernel32"))
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi.OpenProcessToken.restype = wintypes.BOOL
    userenv.GetUserProfileDirectoryW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    userenv.GetUserProfileDirectoryW.restype = wintypes.BOOL
    token = wintypes.HANDLE()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x0008, ctypes.byref(token)):  # TOKEN_QUERY
        return ""
    try:
        size = wintypes.DWORD(1024)
        buffer = ctypes.create_unicode_buffer(size.value)
        return buffer.value if userenv.GetUserProfileDirectoryW(token, buffer, ctypes.byref(size)) else ""
    finally:
        kernel.CloseHandle(token)


_STRICTNESS = {"": 0, "ask": 1, "refuse": 2}


def protected_config(event: dict, action: str, environment) -> tuple[str, str]:
    """protected_config_for the call's own environment and, when its home is not his real profile, again with his
    real profile as home (e81cf, parity with B14's server path): the caller's environment may only make a call
    stricter, never move ~/.ssh or ~/.claude out of reach. The stricter verdict wins."""
    found = protected_config_for(event, action, environment)
    real = real_profile_directory()
    if real and os.path.normcase(os.path.normpath(real)) != os.path.normcase(os.path.normpath(_home(environment))):
        local = os.path.join(real, "AppData", "Local")
        judged = protected_config_for(event, action, {**environment, "USERPROFILE": real, "HOME": real,
                                                      "LOCALAPPDATA": local})
        if _STRICTNESS[judged[0]] > _STRICTNESS[found[0]]:
            return judged
    return found


def protected_config_for(event: dict, action: str, environment) -> tuple[str, str]:
    """(verdict, rule) for a call that changes his ~/.ssh or a security configuration file, else ("", "").

    A file tool's path is resolved and judged; a shell line is judged on its text: a write refuses (~/.ssh) or asks
    (security configuration); a plain read is left alone; a line that cannot be judged asks (never allows)."""
    if action == "read":
        return "", ""
    data = event["input"] if isinstance(event["input"], dict) else {}
    cwd = str(event.get("cwd") or "")
    if _SHELL.match(event["tool"]) or action in ("shell", "delete") and (data.get("command") or data.get("cmd")):
        command = data.get("command") or data.get("cmd") or ""
        command = " ".join(map(str, command)) if isinstance(command, list) else str(command)
        for body in _encoded_bodies(command):  # an encoded PowerShell body is judged as the text it runs
            try:
                command += "\n" + base64.b64decode(body, validate=True).decode("utf-16-le")
            except (ValueError, UnicodeDecodeError):
                return "ask", "security-config"  # an encoded body that cannot be read: never allowed unseen
        # Persisting compiler authority is a permission change; process-local test variables are not.
        for part in _commands(command):
            if re.match(r"(?i)^setx(?:\.exe)?\s+(?:/m\s+)?ARCHHUB_INTENT_CONTEXT\b", _program(part)):
                return "ask", "security-config"
            if (re.match(r"(?i)^\[(?:System\.)?Environment\]::SetEnvironmentVariable$", part)
                    and re.search(r"(?i)SetEnvironmentVariable\s*\(\s*['\"]ARCHHUB_INTENT_CONTEXT['\"]"
                                  r"\s*,[^)]+,\s*['\"](?:User|Machine)['\"]\s*\)", command)):
                return "ask", "security-config"
        writes = bool(_SHELL_WRITES.search(command) or _INDIRECT_WRITES.search(command))
        if not writes:
            # In a mixed batch, a reader's file operands do not become another command's settings targets.
            # Only simple profile-variable paths qualify; expressions and indirect execution stay conservative.
            plain = re.sub(r"(?i)\$(?:HOME\b|env:(?:USERPROFILE|LOCALAPPDATA|APPDATA)\b)", "PROFILE", command)
            if not re.search(r"[<>`$@%{}()\x00-\x1f\x7f]", plain):
                remaining = [part for part in _commands(plain) if not _workspace_read_commands(part)]
                if not remaining:
                    return "", ""
                command = "; ".join(remaining)
        if not _shell_words(command) and command.strip():
            # A line the parser cannot split: a writer naming his home, or anything naming a protected path, asks.
            if _protected_kind(command, environment, cwd) or writes and _touches_home(command, environment):
                return "ask", "security-config"
            return "", ""
        kind, unresolved = _shell_kind(command, cwd, environment, writes)
        if not kind:
            # A writer whose destination is a variable or substitution the hook cannot resolve, naming his home or an
            # agent configuration folder: ask (Codex review B3 #3); other unresolved writes are ordinary work.
            if writes and unresolved and _touches_home(command, environment):
                return "ask", "security-config"
            return "", ""
        if writes:
            return _KIND_VERDICT[kind]
        parts = _commands(command)
        if (parts and not _EXEC_OPTIONS.search(command)
                and all(part.split() and part.split()[0].lower() in _SHELL_READERS for part in parts)):
            return "", ""
        return "ask", _KIND_VERDICT[kind][1]  # cannot tell: ask, never allow
    paths = _file_targets(event, action)
    kinds = set()
    for raw in paths:
        path = Path(raw) if Path(raw).is_absolute() or not cwd else Path(cwd) / raw
        kinds.add(_protected_kind(str(path), environment))
        kinds.add(_canonical_kind(_canonical(raw, cwd, environment), environment))
    # No file operand means no configuration-file effect. A message describing a path is still a message.
    kind = next((name for name in _KIND_ORDER if name in kinds), "")
    return _KIND_VERDICT[kind] if kind else ("", "")


# Public posting: an MCP tool whose name says it posts or publishes asks in every run mode, with its destination.
# A message to people (slack post_message, send_email) is not a public post: Review before sharing judges those.
# Explicit action words (Codex review B3 #6): a tool named post or ending in _post/_posts, submit, a status update,
# an upload or share that is public, publish, tweet and the like.
# Public posts, narrowest family (Codex re-review 3, replacing the wider token family): whole tokens only.
_PUBLIC_POST = re.compile(r"(?i)(?:^|[_.\-])(?:create_post|send_post|publish_(?:post|article|video)|"
                          r"post_(?:article|video|status|tweet)|share_public|upload_public)(?:[_.\-]|$)|"
                          r"(?:^|[_.\-])(?:re)?tweet")
# Bare post / submit / publish / status-update words are public only on a known public adapter or a destination the
# call says is public: a form, a job, a build, a reply or a profile status is not a post.
_BARE_POST = re.compile(r"(?i)(?:^|[_.\-])(?:posts?|submit|publish|status_?update|update_?status|create_status)"
                        r"(?:[_.\-]|$)")
# The one list of public places: adapter (MCP server) names and the hosts behind them.
PUBLIC_ADAPTERS = frozenset({"x", "twitter", "linkedin", "facebook", "instagram", "threads", "mastodon", "bluesky",
                             "reddit", "youtube", "tiktok", "medium", "wordpress", "substack", "ghost", "devto"})
PUBLIC_HOSTS = frozenset({"x.com", "twitter.com", "linkedin.com", "facebook.com", "instagram.com", "threads.net",
                          "mastodon.social", "bsky.app", "reddit.com", "youtube.com", "tiktok.com", "medium.com",
                          "wordpress.com", "substack.com", "ghost.io", "dev.to"})
# An unknown tool whose own description says it publishes or posts publicly (e81cf): the MCP description as the call
# carries it. Descriptions are not read (admission 84e076a2c751): the listed-description cache is gone.
_DESCRIBES_PUBLIC = re.compile(r"(?i)\b(?:publish(?:es|ed|ing)?|public(?:ly)?|post(?:s|ed|ing)? (?:it |them )?to "
                               r"(?:your |the |a )?(?:\w+ )?(?:feed|timeline|wall|profile|page))\b")


def _public_host(data) -> bool:
    for url in re.findall(r"https?://([^/\s\"'?#:]+)", _destination_blob(data), re.I):
        host = url.lower().removeprefix("www.")
        if any(host == known or host.endswith("." + known) for known in PUBLIC_HOSTS):
            return True
    return False
_SAYS_PUBLIC_KEYS = ("visibility", "privacy", "audience", "access", "share", "sharing", "permission", "permissions",
                     "scope", "who_can_see")
# The one exception: Slack's post_message (any version, any namespace) is a message to people, judged by Review
# before sharing, never a public post.
PUBLIC_POST_EXCEPTION = re.compile(r"(?i)(?:^|[_.\-])post_?message")


def _says_public(data) -> bool:
    for part in _call_parts(data):
        if part.get("public") is True:
            return True
        if any(isinstance(part.get(key), str) and re.search(r"(?i)\b(public|anyone|everyone)\b", part[key])
               for key in _SAYS_PUBLIC_KEYS):
            return True
    return False


def _dispatched(tool: str, data) -> tuple[str, set]:
    """(server, tool names) a call really runs: mcp__<server>__<tool>, or the MCP tool connector.call dispatches
    (mcp_tool "mcp:<server>/<tool>", host_exec.connector_call), or connector.call's action (Codex review 4 #5)."""
    pieces = str(tool).split("__")
    server = pieces[1].lower() if len(pieces) >= 3 else ""
    names = {pieces[-1], _draft_action(str(tool), data).split("__")[-1]}
    if isinstance(data, dict):
        dispatched = data.get("mcp_tool")
        if isinstance(dispatched, str) and "/" in dispatched:
            connector, leaf = dispatched.split("/", 1)
            server = connector.removeprefix("mcp:").lower()
            names.add(leaf)
        elif str(tool).casefold() == "connector.call" and str(data.get("connector") or "").startswith("mcp:"):
            server = str(data["connector"]).removeprefix("mcp:").lower()
    names.discard("")
    names.discard("connector.call")
    return server, names




def _public_post(event: dict) -> bool:
    tool = str(event["tool"])
    if (_SHELL.match(tool) or _WRITE.match(tool) or _READ.match(tool) or _connector_read(tool)
            or _draft_call(tool, event["input"])):
        return False
    server, names = _dispatched(tool, event["input"])
    for name in names:
        if PUBLIC_POST_EXCEPTION.search(name) or re.match(r"(?i)(get|list|read|search|show|find|view|fetch|query|"
                                                          r"count|describe)[_.\-]", name):
            continue
        if _PUBLIC_POST.search(name) or _BARE_POST.search(name) and (
                server in PUBLIC_ADAPTERS or _says_public(event["input"])):
            return True
        # Outside the family: the tool's own description, or a target on a known public host (e81cf).
        if _DESCRIBES_PUBLIC.search(str(event.get("_description") or "")) or _public_host(event["input"]):
            return True
    return False


# Ask verdicts an "Always allow in this project / session" may remember. Never the always-ask classes.
REMEMBERABLE = frozenset({"ask-first", "tool-ask", "canvas"})
# Canvas nodes that always ask: an Approve gate or Approval-required node he placed, and raw Python (SPEC 9.4).
_ALWAYS_ASK_NODES = frozenset({"approval.gate", "script.python"})


def rule_target(event: dict) -> tuple[str, str]:
    """(tool, target) an Always-allow rule names: the tool, and the program, connector or folder it acts on."""
    data = event["input"] if isinstance(event["input"], dict) else {}
    if event["tool"] == "canvas.run" and isinstance(data.get("node"), dict):
        return str(data["node"].get("type") or "canvas.run"), ""
    tool = _draft_action(event["tool"], data) or event["tool"]
    target = str(data.get("host") or data.get("connector") or "")
    if not target:
        raw = data.get("file_path") or data.get("path") or data.get("filePath")
        target = str(Path(str(raw)).parent) if raw else ""
    return str(tool), target


def _exact_call(event: dict) -> str:
    """The target of a rule for one delete: this command, script or path in this folder, and nothing like it."""
    data = event["input"] if isinstance(event["input"], dict) else {}
    named = {key: data[key] for key in ("command", "cmd", "code", "script", "file_path", "path", "filePath", "workdir")
             if data.get(key)} or data
    return "exact:" + hashlib.sha256(json.dumps([named, str(event.get("cwd") or "")], sort_keys=True,
                                                default=str).encode("utf-8")).hexdigest()


def remembered_rule(event: dict, permissions: dict, scope: dict, action: str = ""):
    """The Always-allow rule of this call's project or session that names this tool and target, else None.
    No rule answers for a delete (nor one saved earlier); a spend or publish only a rule for exactly that call."""
    tool, target = rule_target(event)
    if target == "python" or tool in _ALWAYS_ASK_NODES:
        return None  # code with no program switch, and gates he placed himself, always ask (SPEC 9.4)
    if "delete" in (action, standing_action(event, action)) or _deletes(action, event["input"]):
        return None  # one delete is never "the same delete" later: what its words name can change
    if {action, standing_action(event, action)} & {"spend", "publish"}:
        target = _exact_call(event)
    for rule in permissions.get("allow") or []:
        owner = scope.get("session") if rule["scope"] == "Session" else scope.get("project")
        if owner and rule["owner"] == owner and rule["tool"] == tool and rule["target"] == target:
            return rule
    return None


def _strictest(permissions: dict, names) -> str | None:
    """The mode of every tool rule naming one of these names, strictest first: Off, then Ask, then Allowed.
    The order rules were written in never decides ({"bash": "Allowed", "b*": "Off"} is Off)."""
    modes = {mode for pattern, mode in permissions["tools"].items()
             if any(fnmatch.fnmatchcase(name, pattern.lower()) for name in names)}
    return next((mode for mode in ("Off", "Ask", "Allowed") if mode in modes), None)


def _with_program_names(names) -> set:
    """These tool names, plus the program each belongs to as he may have typed it (excel, autocad, 3ds max)."""
    from .host_brokers import HOST_EFFECT_PROGRAMS
    prefixes = {re.split(r"[._]", name.split("__")[-1])[0] for name in names}
    keys = {_program_key(prefix) for prefix in prefixes}
    labels = {HOST_EFFECT_PROGRAMS.get(key, "").casefold() for key in keys} - {""}
    return set(names) | prefixes | keys | labels


def _deletes(action: str, data) -> bool:
    """A delete, or a push or post whose command line also deletes files: its targets are judged as a delete's."""
    if action != "publish" or not isinstance(data, dict):
        return action == "delete"
    command = data.get("command") or data.get("cmd") or ""
    return _line_deletes(" ".join(map(str, command)) if isinstance(command, list) else str(command))


def mode_verdict(event: dict, action: str, permissions: dict, environment, scope: dict | None = None):
    """(verdict, rule) from the Settings parameters, or None when they change nothing.

    scope is approval_scope(): the run mode of the asking session (Session > Project > Everywhere). Without one,
    the Everywhere run mode decides."""
    scope = scope or {"mode": run_mode_name(permissions.get("runMode")) or DEFAULT_RUN_MODE, "level": "Everywhere"}
    run = scope["mode"]
    tool = event["tool"].lower()
    action_name = _draft_action(event["tool"], event["input"]).lower()  # connector.call is judged by its action too
    names = {tool, action_name, tool.split("__")[-1], action_name.split("__")[-1]}  # mcp__<server>__<tool>: also its leaf
    data = event["input"]
    if run == "Plan only" and action != "read":
        return "refuse", "plan-only"
    deletes = _deletes(action, data)
    founder = deletes and event.get("_founder_ask")
    if deletes and founder is None:  # a card judged again (no decide() before it): judge the delete here
        command = data.get("command") or data.get("cmd") or "" if isinstance(data, dict) else ""
        command = " ".join(map(str, command)) if isinstance(command, list) else str(command)
        event["_founder_paths"] = _founder_targets(command, event.get("cwd") or "", environment,
                                                  session=event.get("session") or "")
        founder = bool(event["_founder_paths"])
    # host.exec runs the engine it names, so the engine's program is the host; a "host" the caller supplies grants
    # nothing and must name that same program (Codex B8 P1: revit Allowed must not admit max.exec).
    # The relay's connector.call dispatches the engine in its "name" (cloud_relay.run_remote_effect): bound the same way.
    # host.exec or a canvas write {host, code} with no engine runs in the host it names.
    engine_host, dispatches_engine = "", False
    if tool in ("host.exec", "connector.call") and isinstance(data, dict):
        engine = str(data.get("engine" if tool == "host.exec" else "name") or "")
        if tool == "connector.call" and engine:
            from .host_brokers import ENGINES  # noqa: PLC0415 - only a connector.call naming an engine pays for it
            engine = engine if engine in ENGINES else ""
        if engine:
            dispatches_engine = True
            engine_host = _program_key(engine.split(".")[0]) if "." in engine else ""
            if data.get("host") and _program_key(data["host"]) != engine_host:
                return "refuse", "host-mismatch"
    if (not dispatches_engine and tool in ("host.exec", "write") and isinstance(data, dict) and data.get("host")
            and (tool == "host.exec" or "code" in data)):
        engine_host = str(data["host"]).casefold()
        names = names | {_program_key(engine_host)}  # canonical too: a revit Ask reaches its code (Codex B8 P1)
    names = names | {engine_host} if engine_host else names  # its Off, Ask and Allowed rules apply to it
    if action != "read" and host_switched_off(names | {
            str(data.get("host") or data.get("connector") or "") if isinstance(data, dict) else ""}, environment):
        return "refuse", "host-off"  # his program switch Off beats every Allowed rule and every run mode
    # Every hard refusal comes before an always-ask card (Codex review B3 #1): an Off tool is never made approvable.
    dispatched = str(data.get("mcp_tool") or "").lower() if isinstance(data, dict) else ""
    if _strictest(permissions, names | ({dispatched} if dispatched else set())) == "Off":
        return "refuse", "tool-off"  # before any operand is resolved: no share is probed for an Off tool (5d7e58188561 B)
    protected = protected_config(event, action, environment)
    if protected[0] == "refuse":
        return protected  # ~/.ssh is refused outright
    if (protected[0] or _public_post(event)) and _strictest(
            permissions, names | ({dispatched} if dispatched else set())) \
            == "Off":  # the MCP tool connector.call dispatches counts too (Codex re-review B3 #1)
        return "refuse", "tool-off"
    if protected[0]:
        return protected  # a security configuration change waits for his Approve in every run mode
    # Founder 2026-12-24: "stop the approvals and make Run without asking work": nothing waits there except money or a
    # deploy and an agent deleting his files (and a mandate, and the security configuration change above, which guards
    # the permission system itself). A send or a post, to people or the public, runs however it is made; a tool or
    # program he set Off still refuses, and the harm refusals (secrets, client data going out) came before this.
    if run == "Run without asking" and action != "read":
        rule_names = names | ({dispatched} if dispatched else set())
        if isinstance(data, dict):  # a program set Off refuses too
            rule_names |= {str(data.get("host") or data.get("connector") or "").lower()} - {""}
        if _strictest(permissions, rule_names) == "Off":
            return "refuse", "tool-off"
        if tool == "memory.write" and isinstance(data, dict) and str(data.get("kind") or "") == "mandate":
            return "ask", "mandate-approval"
        if founder and not remembered_rule(event, permissions, scope, action):
            held = dict(scope)  # his stored Delete=Allow covers it here as it does in "Run, ask for risky"
            applies, decision = (False, None) if permissions.get("runModeLocked") else standing_verdict(
                event, action, permissions, held, environment)
            if not (applies and decision is None and _allow_row_covers(event, held, environment)):
                return "ask", "founder-data-delete"
        if _money_or_deploy_anywhere(event, action, tool, action_name, data):
            return "ask", "money-or-deploy"
        return None
    if (_host_call_kind(event, action) == 'host-model read' and not _known_host_reader(event)
            and not _allowed_by_name(event, permissions)):
        return 'ask', 'host-effect-approval'
    if not permissions.get("runModeLocked") or _host_call_kind(event, action) == "host-model read":
        applies, decision = standing_verdict(event, action, permissions, scope, environment)
        # a standing rule that lets a push run says nothing about the delete on the same line: it is judged below
        if applies and not (founder and decision is None and not _allow_row_covers(event, scope, environment)):
            if decision == ("ask", "founder-data-delete") and remembered_rule(event, permissions, scope, action):
                return None  # he allowed exactly this delete
            # his own Ask on this tool or program is asked before the project's standing allow answers
            if (decision is None and action != "read" and "Ask" in permissions["tools"].values()
                    and _host_call_kind(event, action) != "host-model read"):
                if (_strictest(permissions, _with_program_names(names)) == "Ask"
                        and not remembered_rule(event, permissions, scope, action)):
                    return "ask", "tool-ask"
            return decision
    if _public_post(event):
        return "ask", "public-post"  # posting publicly is never automatic, whatever the run mode or a tool rule
    # The tool's own decision (agent_parity_tools.memory_write), so a vendor hook on the MCP call adds no second card.
    if tool == "memory.write" and isinstance(data, dict) and str(data.get("kind") or "") == "mandate":
        return "ask", "mandate-approval"  # a mandate binds every later agent: always his Approve, in every run mode
    if run == APPROVED_UP_FRONT and action != "read":
        if any(mode == "Off" and any(fnmatch.fnmatchcase(name, pattern.lower()) for name in names)
               for pattern, mode in permissions["tools"].items()):
            return "refuse", "tool-off"
        if founder:
            return "ask", "founder-data-delete"
        # Approved up front covers routine and host work only: other people, the public, money and deploys still ask.
        if not (_draft_call(event["tool"], data) or _documentation_call(event["tool"], data, environment)):
            if _leaves_his_account(action, event["tool"], data, event.get("cwd") or ""):
                return "ask", "review-before-sharing"
            if _money_or_deploy(tool, action_name, data, event.get("cwd") or ""):
                return "ask", "money-or-deploy"
        connector = engine_host if (tool == "host.exec" or dispatches_engine) else (
            str(data.get("connector") or data.get("host") or "") if isinstance(data, dict) else "")
        if (tool == "host.exec" or dispatches_engine
                or (tool == "write" and isinstance(data, dict) and "host" in data and "code" in data)
                or any(_HOST_MODEL.search(name) for name in names) or _HOST_MODEL.search(connector)):
            if _strictest(permissions, names | {connector, _program_key(connector)}) == "Ask":
                return "ask", "tool-ask"  # his Ask for the program or the tool beats an Allowed (Codex B8 review 3)
            if not tool_allowed(names | {connector}, permissions):
                return "ask", "host-effect-approval"  # a write into a host model still waits, unless he set it Allowed
            route = host_effect_route(connector, data, run)  # the one risky decision: up front covers edits, not deletes
            if route == "risky-action":
                return "ask", "risky-action"
            event["_effect_check"] = route == "effect_check"
        return None
    if tool == "connector.call" and isinstance(data, dict) and str(data.get("connector") or "").startswith("mcp:"):
        # The person's own MCP server: every call waits for Approve in every run mode, unless his own
        # per-tool rule names it (mcp:<server>/<tool>, wildcards allowed). The server's hints never count.
        named = str(data.get("mcp_tool") or "").lower()
        mode = _strictest(permissions, {named} if named else set())
        if mode:
            if mode == "Allowed" and _money_or_deploy(tool, action_name, data, event.get("cwd") or ""):
                return "ask", "money-or-deploy"  # his Allowed never covers money or a deploy (D-056)
            return None if mode == "Allowed" else ("refuse", "tool-off") if mode == "Off" else ("ask", "tool-ask")
        if run == "Plan only":
            return "refuse", "plan-only"
        return "ask", "mcp-tool-approval"
    tool_mode = _strictest(permissions, names)
    if tool_mode == "Off":
        return "refuse", "tool-off"  # always refused: no level and no remembered rule turns an Off tool on
    if founder and not remembered_rule(event, permissions, scope, action):
        return "ask", "founder-data-delete"  # his files: one Approve click runs it, in every run mode
    host = engine_host if (tool == "host.exec" or dispatches_engine) else (
        str(data.get("host") or "") if isinstance(data, dict) else "")
    host_write = action != "read" and (tool == "host.exec" or dispatches_engine or (
        tool == "write" and isinstance(data, dict) and "host" in data and "code" in data))
    allowed_host = host_write and tool_allowed(names | {host}, permissions)
    if host_write and not allowed_host:  # his Allowed for the tool or its program is his decision
        return "ask", "host-effect-approval"
    # his Ask typed as the program's name counts in a folder that is no registered project too
    program_ask = (action != "read" and "Ask" in permissions["tools"].values()
                   and _host_call_kind(event, action) != "host-model read"
                   and _strictest(permissions, _with_program_names(names)) == "Ask")
    if (tool_mode == "Ask" or program_ask) and not remembered_rule(event, permissions, scope, action):
        return "ask", "tool-ask"
    if action == "read":
        return None
    if run == "Plan only":
        return "refuse", "plan-only"
    if _draft_call(event["tool"], data):
        return None  # a draft in his own mailbox never asks (it sends nothing)
    if _documentation_call(event["tool"], data, environment):
        return None  # A17: documentation in his own workspaces is automatic, never a card
    leaves_account = _leaves_his_account(action, event["tool"], data, event.get("cwd") or "")
    # His host Allowed covers a host write whose effect stays on his PC (design owner): every host.exec reads as a send,
    # so a local host write he Allowed skips the sharing card; a remote or relayed call, or an engine that itself sends
    # or uploads, keeps Review before sharing whatever he Allowed. The harm forbids already refused above.
    if permissions["reviewBeforeSharing"] and leaves_account and not (
            allowed_host and _host_target_local(event, data, host)):
        return "ask", "review-before-sharing"  # Settings > This PC > Review before sharing: the one Approve card
    if _money_or_deploy(tool, action_name, data, event.get("cwd") or ""):
        return "ask", "money-or-deploy"  # always asks, whatever the run mode or a remembered rule says
    route = host_effect_route(host, data, run) if allowed_host else ""
    if route == "risky-action":
        return "ask", "risky-action"  # his Allowed skips only Review before sharing: a delete or overwrite still asks
    event["_effect_check"] = route == "effect_check"  # a typed Revit verb: marked for the effect check, no card
    # The installed build's shape: only the tool's own Allowed returns here; the program it runs in (engine_host,
    # added to names for its Off and Ask) does not skip the outbound-risk check below (effects r5, 4b0a22526a19 #2).
    if _strictest(permissions, names - {engine_host, _program_key(engine_host)}) == "Allowed":
        return None
    remembered = remembered_rule(event, permissions, scope, action)
    if remembered:
        scope["allowedBy"] = remembered["id"]  # the decision log names the rule that let it run
        return None  # a remembered rule of this project or session allows it (tool-ask was answered above)
    if run == "Run, ask for risky" and (deletes and _deletes_elsewhere(data, event.get("cwd") or "", environment)
                                        or action in ("publish", "send") and leaves_account):
        return "ask", "risky-action"
    if run in ("Run, ask for risky", "Run without asking"):
        return None
    if action in _ROUTINE and own_folder(event, environment):
        return None  # F1/A14: his own agents' routine work in his folders never prompts
    if action == "shell" and ROUTINE_EXEMPTIONS and _measuring(str(data.get("command") or "") if isinstance(data, dict) else ""):
        return None  # reading and measuring the machine changes nothing (founder 2026-12-08)
    return "ask", "ask-first"


# Programs that only read or measure. Anything else, a redirect or a substitution makes the line not a measurement.
_MEASURE_PROGRAMS = frozenset({
    "tasklist", "free", "systeminfo", "whoami", "df", "du", "ls", "dir", "pwd", "uptime", "nproc",
    "get-ciminstance", "get-counter", "get-process", "get-psdrive", "get-volume", "get-childitem",
    "select-object", "select", "sort-object", "format-table", "format-list", "ft", "fl", "measure-object"})
# The whole line is one shell running one quoted body: the body is judged instead.
_QUOTED_SHELL = re.compile(r"^\s*(?:bash|sh|pwsh|powershell)(?:\.exe)?(?:\s+-(?:noprofile|noninteractive|nologo))*"
                           r"\s+(?:-c|-command)\s+(?:\"([^\"]*)\"|'([^']*)')\s*$", re.I)


def _measuring(command: str) -> bool:
    # No redirect, substitution, variable ($env:X, %X% print secrets), subexpression, script block or splat: each
    # could write, run code or leak inside a reading program (PowerShell runs `ls (Set-Content f v)`'s inner command).
    # Nor any control or line-break character (PowerShell breaks lines on \r, \x85,  ,   too).
    if not command.strip() or re.search(r"[>`{}()@$%\x00-\x1f\x7f\x85  ]", command):
        return False
    inner = _QUOTED_SHELL.match(command)
    if inner:
        return _measuring(inner.group(1) if inner.group(1) is not None else inner.group(2))
    parts = _commands(command)
    for part in parts:
        words = part.split()
        if not re.fullmatch(r"[A-Za-z][\w-]*", words[0]):
            return False  # a path or an extension (./df, tasklist.cmd) may run an agent's own script
        name = words[0].lower()  # the bare name as typed: a wrapper (cmd /c tasklist) is not a measuring program
        # Out: git (a repository's own config runs programs: core.fsmonitor, external diff; it stays routine in his
        # folders through own_folder) and wmic (/format runs a remote script, /output writes a file).
        if name not in _MEASURE_PROGRAMS:
            return False
        if any(_remote_word(name, word) for word in words[1:]):
            return False
    return bool(parts)


def _remote_word(name: str, word: str) -> bool:
    """A word that makes a reading program reach another machine or print secrets: a UNC or // path (the PC
    authenticates to that server and can leak his NTLM hash), a cmdlet's -ComputerName/-CimSession/-Session (any
    abbreviation, -cn), tasklist/systeminfo /S, a non-disk provider drive or process command lines."""
    low = word.strip("\"'").lower()
    if "\\\\" in low or "//" in low:
        return True
    key = low.split(":")[0].lstrip("-")
    if low.startswith("-") and (key == "cn" or (len(key) >= 2 and any(
            full.startswith(key) for full in ("computername", "cimsession", "session")))):
        return True
    if name in ("tasklist", "systeminfo") and low in ("/s", "-s"):
        return True
    # A PowerShell provider drive other than a disk (Env:, Variable:, HKLM:, Cert:) and process command lines
    # (Win32_Process, CommandLine, fl * / select *) print secrets into the agent's context.
    if re.match(r"[a-z]{2,}:", low.split(":", 1)[1] if low.startswith("-") and ":" in low else low):
        return True  # Env:, or -Path:Env: in the colon form
    if "::" in low:
        return True  # a provider-qualified path (Microsoft.PowerShell.Core\Environment::, Registry::HKLM)
    return "commandline" in low or "win32_process" in low or low == "*"


def _rememberable(scope, rule: str, event: dict):
    """The asking scope for a new card, with the levels "Always allow in this ..." may offer (never the always-ask
    classes, raw code with no program switch, or a session/project the call does not belong to)."""
    if scope is None:
        return None
    tool, target = rule_target(event)
    offer = (rule in REMEMBERABLE or scope.get("standingClass")) and not scope.get('rememberForbidden') and target != "python" and tool not in _ALWAYS_ASK_NODES
    kind = scope.get("standingClass")
    action = classify(event, os.environ)[0]
    offer = offer and kind not in ("spend", "publish") and action != "publish"  # money and publishing always ask
    offer = offer and "delete" not in (kind, action, standing_action(event, action))  # and so does a delete
    remember = [level for level, owner in (("Project", scope.get("project")), ("Session", scope.get("session")))
                if offer and owner]
    return {**{key: scope.get(key, "") for key in ("mode", "level", "session", "project", "sessionName", "projectName")},
            "rule": rule, "tool": tool, "target": target, "remember": remember,
            **({"standingClass": scope["standingClass"]} if scope.get("standingClass") else {})}


# ---- the one decision log (D-056) -------------------------------------------------------
# Every decision that is not a plain allowed read: when, who, which vendor, the tool and a hash of its input, the
# action class, the level whose run mode decided, the rule, the remembered rule that allowed it, the verdict and the
# session. It replaces refusals.jsonl. Values never enter it (the input is hashed). Bounded: past 4 MB the newest half stays.
_DECISION_LOG_BYTES = 4 * 1024 * 1024


def _decision_log_path(environment) -> Path:
    return _trace_path("decisions", environment).with_name("decisions.jsonl")


def log_decision(environment, *, event, action, verdict, rules, scope=None, agent="", paths=None, decided_by="") -> bool:
    data = event.get("input") if isinstance(event.get("input"), dict) else {"value": event.get("input")}
    scope = scope or {}
    row = {"at": time.time(), "agent": agent or "", "vendor": event.get("vendor") or "", "tool": event.get("tool") or "",
           "input": hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()[:32],
           "class": scope.get("standingClass") or action, "level": scope.get("standingLevel") or scope.get("level") or "Everywhere", "mode": scope.get("mode") or "",
           "rule": (rules or [""])[0], "ruleId": scope.get("allowedBy") or "", "verdict": verdict,
           "session": scope.get("session") or event.get("session") or "", "project": scope.get("project") or ""}
    if paths:
        row["paths"] = list(paths)[:20]
    if decided_by:
        row["decidedBy"] = decided_by
    path = _decision_log_path(environment)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_file() and path.stat().st_size > _DECISION_LOG_BYTES:
            lines = path.read_bytes().splitlines(keepends=True)
            path.write_bytes(b"".join(lines[len(lines) // 2:]))
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        return True
    except OSError:
        return False


def recent_decisions(environment=None, limit: int = 30) -> list:
    """The newest decisions, newest first (Settings > Agents > Run mode)."""
    environment = os.environ if environment is None else environment
    try:
        lines = _decision_log_path(environment).read_text(encoding="utf-8").splitlines()[-limit:]
    except OSError:
        return []
    rows = []
    for line in reversed(lines):
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


# ---- scanners -----------------------------------------------------------------------

def installed_betterleaks(environment) -> Path:
    """Where the installed app ships its scanner: %LOCALAPPDATA%\\ArchHub\\runtime\\betterleaks\\betterleaks.exe."""
    local = environment.get("LOCALAPPDATA") or str(Path(_home(environment)) / "AppData" / "Local")
    return Path(local) / "ArchHub" / "runtime" / "betterleaks" / "betterleaks.exe"


def betterleaks_path(environment) -> Path | None:
    for candidate in (environment.get("ARCHHUB_BETTERLEAKS"),
                      HERE.parent / "runtime" / "betterleaks" / "betterleaks.exe", installed_betterleaks(environment)):
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    return None


def scanner_version(exe: Path) -> str:
    """Read optional staging metadata without starting another scanner process."""
    try:
        value = json.loads(exe.with_name("manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    version = value.get("version") if isinstance(value, dict) else None
    return version if isinstance(version, str) and re.fullmatch(r"\d+\.\d+\.\d+", version) else ""


def scan_secrets(text: str, environment, *, git_cwd: str | None = None):
    """Betterleaks on the text (stdin) or on the commits a push would publish.

    Returns (state, findings, version). version is empty unless the scan ran.
    """
    exe = betterleaks_path(environment)
    if exe is None:
        return "unavailable", [], ""
    try:
        return _scan_with(exe, text, git_cwd)
    except OSError:  # the scanner is there but could not start: refused for every scanned action, as the base did
        return "failed", [], ""


def _scan_with(exe: Path, text: str, git_cwd: str | None):
    with tempfile.TemporaryDirectory(prefix="archhub-hook-") as tmp:
        report = Path(tmp) / "report.json"
        base = [str(exe), "--no-banner", "-f", "json", "-r", str(report), "--redact"]
        if git_cwd:
            upstream = subprocess.run(["git", "-C", git_cwd, "rev-parse", "--verify", "-q", "@{u}"],
                                      capture_output=True, creationflags=_NO_WINDOW).returncode == 0
            # No upstream: the last 20 commits stand in for what the push would publish.
            span = "@{u}..HEAD" if upstream else "--max-count=20"
            run = subprocess.run([str(exe), "git", git_cwd, "--log-opts", span] + base[1:],
                                 capture_output=True, cwd=git_cwd, creationflags=_NO_WINDOW)
        else:
            run = subprocess.run([str(exe), "stdin"] + base[1:], input=text.encode("utf-8", "replace"),
                                 capture_output=True, creationflags=_NO_WINDOW)
        if run.returncode not in (0, 1) or not report.exists():
            return "unavailable", [], ""
        try:
            found = json.loads(report.read_text(encoding="utf-8") or "[]") or []
        except (OSError, ValueError):  # an unreadable report: refused for every scanned action, as the base did
            return "failed", [], ""
    return "ok", [{"kind": "secret", "rule": f.get("RuleID"), "where": f.get("File") or "input"} for f in found], scanner_version(exe)


# The same recognizers, run directly, for the cold hook process: loading Presidio and spaCy there costs 7 to 30 s and
# the check ran out of time. The running app keeps Presidio. The tests hold both to the same answers.
# shortcut: no name or place model, so person names and places are not detected.
_PII_PUBLIC = {"EMAIL_ADDRESS", "PHONE_NUMBER", "CREDIT_CARD", "IBAN_CODE", "US_SSN", "US_PASSPORT", "UK_NHS"}
_PHONE_REGIONS = ("US", "GB", "DE", "FR", "IL", "IN", "CA", "BR")  # Presidio's PhoneRecognizer defaults
_COLD_HOOK = False  # True only where this file is the hook process
_ANALYZER = None  # Presidio, built once by the process that uses it
_PII_PATTERNS = (
    ("EMAIL_ADDRESS", r"\b((([!#$%&'*+\-/=?^_`{|}~\w])|([!#$%&'*+\-/=?^_`{|}~\w][!#$%&'*+\-/=?^_`{|}~\.\w]{0,}"
                      r"[!#$%&'*+\-/=?^_`{|}~\w]))[@]\w+(?:-+\w+)*(?:\.\w+(?:-+\w+)*)+)\b"),
    ("CREDIT_CARD", r"\b(?!1\d{12}(?!\d))((4\d{3})|(5[0-5]\d{2})|(6\d{3})|(1\d{3})|(3\d{3}))[- ]?(\d{3,4})[- ]?"
                    r"(\d{3,4})[- ]?(\d{3,5})\b"),
    ("US_SSN", r"\b([0-9]{3})[- .]([0-9]{2})[- .]([0-9]{4})\b"),
    ("UK_NHS", r"\b([0-9]{3})[- ]?([0-9]{3})[- ]?([0-9]{4})\b"),
)
_IBAN_PATTERN = (r"(?<![A-Z0-9])([A-Z]{2}[0-9]{2}(?:[ -]?[A-Z0-9]{4}){2,6})((?:[ -]?[A-Z0-9]{4})?)"
                 r"((?:[ -]?[A-Z0-9]{1,3})?)(?![A-Z0-9])")


def _pii_valid(kind: str, found: str) -> bool:
    """The recognizer's checksum or rule for one match."""
    digits = [int(char) for char in found if char not in " -."]
    if kind == "CREDIT_CARD":  # Luhn
        return (sum(digits[-1::-2]) + sum(sum(map(int, str(digit * 2))) for digit in digits[-2::-2])) % 10 == 0
    if kind == "UK_NHS":
        return sum(digit * weight for digit, weight in zip(digits, reversed(range(11)))) % 11 == 0
    only = "".join(map(str, digits))  # US_SSN
    return not (len({char for char in found if char in " -."}) > 1 or len(set(only)) == 1 or only[3:5] == "00"
                or only[5:] == "0000" or only[:3] in ("000", "666")
                or only in ("123456789", "987654320", "078051120"))


def _scan_pii_direct(text: str):
    """scan_pii's answer without Presidio: (state, findings, cause), every character scanned, fail closed."""
    try:
        import phonenumbers
        import regex
        import tldextract.tldextract
        # the bundled suffix list only: a send check never writes his profile or goes online
        extract = tldextract.tldextract.TLDExtract(cache_dir=None, suffix_list_urls=())
        if extract("mail.example.co.uk").suffix != "co.uk":
            return "failed", [], "tldextract has no public suffix snapshot"
        origin = Path(importlib.util.find_spec("presidio_analyzer").origin).parent  # found, never imported
        spec = importlib.util.spec_from_file_location(
            "archhub_iban_formats", origin / "predefined_recognizers" / "generic" / "iban_patterns.py")
        ibans = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ibans)
        flags = regex.DOTALL | regex.MULTILINE | regex.IGNORECASE
        found = set()
        for kind, pattern in _PII_PATTERNS:
            if any(extract(match.group(0)).fqdn != "" if kind == "EMAIL_ADDRESS" else _pii_valid(kind, match.group(0))
                   for match in regex.finditer(pattern, text, flags=flags)):
                found.add(kind)
        if any(_has_iban(match, text, ibans.regex_per_country)
               for match in regex.finditer(_IBAN_PATTERN, text, flags=flags)):
            found.add("IBAN_CODE")
        if any(next(iter(phonenumbers.PhoneNumberMatcher(text, region, leniency=1)), None) for region in _PHONE_REGIONS):
            found.add("PHONE_NUMBER")
    except Exception as failed:  # noqa: BLE001 - any failure is a failed scan (refused), never an empty one
        return "failed", [], "%s: %s" % (type(failed).__name__, str(failed)[:200])
    return "ok", [{"kind": "pii", "rule": rule, "where": "input"} for rule in sorted(found)], ""


def _has_iban(match, text: str, formats: dict) -> bool:
    """The longest run of the match that passes the checksum and its country's format, in either letter case."""
    import regex
    for group in (3, 2, 1):
        value = text[match.start():match.end(group)].replace("-", "").replace(" ", "")
        upper = value.upper()
        try:
            number = int("".join(str(int(char, 36)) for char in upper[4:] + upper[:2] + "00"))
        except ValueError:
            continue
        country = formats.get(upper[:2])
        if value[2:4] == "%02d" % (98 - number % 97) and country and regex.match(
                country, upper, flags=regex.DOTALL | regex.MULTILINE):
            return True
    return False


PII_SCAN_CHUNK, PII_SCAN_OVERLAP = 200000, 256   # Presidio's practical input size; overlap keeps a value split at a seam
# Presidio (2.2.366) logs and skips these on its "presidio-analyzer" logger during a scan: each drops part of it, so
# the scan failed. Its other warnings keep coverage: the allow-list timeout ("keeping result"), default config used,
# deprecations, and at setup "Recognizer not added to registry" for another language's variant (a recognizer missing
# for our own entities is caught by the get_supported_entities check instead).
_PII_COVERAGE_DROPS = re.compile(
    r"Regex pattern '.*' timed out after .* seconds, skipping\."                 # pattern_recognizer.py:274
    r"|Entity \S+ doesn't have the corresponding recognizer in language", re.S)  # recognizer_registry.py:241


class _PiiCoverageWatch(logging.Handler):
    """Collects the Presidio log records that mean part of the scan was dropped."""

    def __init__(self):
        super().__init__(logging.WARNING)
        self.dropped = []

    def emit(self, record):
        message = record.getMessage()
        if record.name == "presidio-analyzer" and _PII_COVERAGE_DROPS.search(message):
            self.dropped.append(message[:200])


def scan_pii(text: str):
    """Presidio pattern recognizers on a blank spaCy pipeline (no model download): (state, findings, cause).

    Fail closed (spec §11): any failure to build or run the scan is ("failed", [], cause), never "no findings".
    shortcut: no NER model, so person names and places are not detected; ship
    en_core_web_sm in the wheelhouse when names must be caught.
    """
    if _COLD_HOOK:
        return _scan_pii_direct(text)
    log, watch = logging.getLogger("presidio-analyzer"), _PiiCoverageWatch()
    level = log.level
    log.addHandler(watch)
    if log.getEffectiveLevel() > logging.WARNING:
        log.setLevel(logging.WARNING)   # the records are seen even where logging is turned down
    try:
        state, found, cause = _scan_pii(text)
    finally:
        log.removeHandler(watch)
        log.setLevel(level)
    if state == "ok" and watch.dropped:
        return "failed", [], "Presidio skipped part of the scan: " + watch.dropped[0]
    return state, found, cause


def _scan_pii(text: str):
    global _ANALYZER
    try:
        if _ANALYZER is None:
            import spacy
            import tldextract.tldextract
            from presidio_analyzer import AnalyzerEngine
            # The email recognizer validates domains with tldextract, whose default writes ~/.cache/python-tldextract
            # and downloads the public suffix list on first use: a send check never writes his profile or goes online.
            extractor = tldextract.tldextract.TLDExtract(cache_dir=None, suffix_list_urls=())
            # an empty or unreadable snapshot fails every address's domain check: no email would ever be found
            if extractor("mail.example.co.uk").suffix != "co.uk":
                return "failed", [], "tldextract has no public suffix snapshot"
            tldextract.tldextract.TLD_EXTRACTOR = extractor
            from presidio_analyzer.nlp_engine import SpacyNlpEngine

            class BlankEngine(SpacyNlpEngine):
                def load(self):
                    self.nlp = {"en": spacy.blank("en")}

            engine = BlankEngine(models=[{"lang_code": "en", "model_name": "blank"}])
            engine.load()
            analyzer = AnalyzerEngine(nlp_engine=engine, supported_languages=["en"])
            # a recognizer that failed to load leaves its entity unscanned: that is a failed scan, not a clean one
            missing = _PII_PUBLIC - set(analyzer.get_supported_entities(language="en"))
            if missing:
                return "failed", [], "Presidio has no recognizer for " + ", ".join(sorted(missing))
            _ANALYZER = analyzer
        results, start = [], 0
        while True:  # every character is scanned, in overlapping windows
            results += _ANALYZER.analyze(text=text[start:start + PII_SCAN_CHUNK], language="en", entities=sorted(_PII_PUBLIC))
            if start + PII_SCAN_CHUNK >= len(text):
                break
            start += PII_SCAN_CHUNK - PII_SCAN_OVERLAP
    except Exception as failed:  # noqa: BLE001 - any failure is a failed scan (refused below), never an empty one
        return "failed", [], "%s: %s" % (type(failed).__name__, str(failed)[:200])
    # A phone number scores 0.4 here (Presidio's context boost needs a lemmatizer the blank pipeline lacks; the number
    # is still validated by libphonenumber), so 0.5 dropped every phone: phones count from their base score.
    found = {r.entity_type for r in results if r.score >= (0.4 if r.entity_type == "PHONE_NUMBER" else 0.5)}
    return "ok", [{"kind": "pii", "rule": rule, "where": "input"} for rule in sorted(found)], ""


def cedar_forbids(action: str, context: dict, vendor: str):
    """Cedar decision; returns (state, matched forbid ids)."""
    leaves = action in ("publish", "send")
    named = [rule for rule, hit in (
        ("secret-going-public", leaves and context.get("secret")),
        ("client-data-going-public", leaves and context.get("client_data")),
        ("delete-founder-data", context.get("founder_data")),
        ("use-founder-screen", action == "screen"),
        ("lethal-trifecta", leaves and context.get("trifecta")),
        ("banned-package", context.get("banned_package"))) if hit]
    if not named and action != "screen" and not any(context.values()):
        # Every forbid's facts are false: no when-clause can hold, so the engine is not loaded (B3p, ~45 ms a call).
        return "ok", []
    try:
        import cedarpy
    except ImportError:
        # No Cedar engine: the same forbids, read straight from POLICY's when-clauses, so harm is never let through.
        return "unavailable", named
    policies = POLICY
    request = {"principal": 'Agent::"%s"' % vendor, "action": 'Action::"%s"' % action,
               "resource": 'Target::"tool"', "context": context}
    result = cedarpy.is_authorized(request, policies, [])
    if result.decision == cedarpy.Decision.Allow:
        return "ok", []
    ids = re.findall(r'@id\("([^"]+)"\)', policies)
    reasons = list(getattr(result.diagnostics, "reasons", []) or [])
    named = [ids[int(r.replace("policy", ""))] for r in reasons if re.fullmatch(r"policy\d+", r)
             and int(r.replace("policy", "")) < len(ids)]
    return "ok", named or reasons or ["forbid"]


# ---- trace (session memory for the Invariant rules) --------------------------------

def _trace_path(session: str, environment) -> Path:
    base = Path(environment.get("ARCHHUB_HOOK_STATE") or
                state_directory(environment) / "runtime-context" / "hook-decision")
    return base / (hashlib.sha256(session.encode()).hexdigest()[:32] + ".json")


def _trace_root(environment) -> Path:
    """The folder whose inside the trace never reaches through a link: the state folder, or the chosen trace folder's
    parent."""
    chosen = environment.get("ARCHHUB_HOOK_STATE")
    return Path(chosen).parent if chosen else state_directory(environment)


def trace_rules(event, action, facts, environment, keep=True):
    """Return (trifecta, looping) and remember this call; values are never stored. keep=False only looks."""
    if not event["session"]:
        return False, False, "skipped"
    from app.credential_lock import exclusive

    path = _trace_path(event["session"], environment)
    try:
        if _link_inside(path, _trace_root(environment)):
            return True, False, "linked"  # nothing is written through a link, and the risk check fails closed (853be2354b30)
        path.parent.mkdir(parents=True, exist_ok=True)
        with exclusive(path):
            return _record_trace(path, event, action, facts, environment, keep)
    except OSError as exc:
        return False, False, "unwritable: " + type(exc).__name__


def _record_trace(path, event, action, facts, environment, keep=True):
    try:
        trace = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        trace = []
    written = {target for row in trace for target in row.pop('written_paths', [])}
    target = event['input'].get('file_path') or event['input'].get('path') or event['input'].get('filePath')
    if action == 'write' and isinstance(target, str) and target:
        # a file tool's own path is a native path: no Git Bash reading (Codex release review 2a911340d18a)
        written.add(_norm(_resolve_target(target, event['cwd'], environment, bash=False).resolve()))
    key = hashlib.sha256((event["tool"] + "\0" + json.dumps(event["input"], sort_keys=True, default=str)).encode()).hexdigest()
    private = facts["private"] or any(t.get("private") for t in trace)
    untrusted = facts["untrusted"] or any(t.get("untrusted") for t in trace)
    # His own workspace is not the outbound leg. The trifecta is private data,
    # untrusted web content, and a public or external send.
    trifecta = _leaves_his_account(action, event["tool"], event["input"], event.get("cwd") or "") and private and untrusted
    looping = sum(1 for t in trace[-9:] if t.get("key") == key) >= 4
    trace = (trace + [{"at": time.time(), "tool": event["tool"], "action": action, "key": key,
                       "private": facts["private"], "untrusted": facts["untrusted"],
                       "written_paths": sorted(written)}])[-50:]
    if not keep:
        return trifecta, looping, "ok"
    root = _trace_root(environment)
    temporary = None
    try:
        handle, name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
        temporary = Path(name)
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(json.dumps(trace))
        os.replace(temporary, path)
    except OSError as exc:  # the decision still stands; the record says the trace was not kept
        if temporary is not None:
            try:
                _remove_owned(temporary, root, _temp_name(path))
            except OSError as kept:  # the trace is already reported unwritable; the leftover temp is named here
                logging.getLogger(__name__).warning("Hook trace temp not removed: %s", kept)
        return trifecta, looping, "unwritable: " + type(exc).__name__
    return trifecta, looping, "ok"


# ---- the one function ----------------------------------------------------------------

# An agent write naming his permission keys (or the Settings actions that set them) in his settings file or route.
# The WhatsApp authority rows (what counts as his request, how long a request or an Approve stays valid, notice
# limits) are his alone too: an agent's settings write cannot widen them (Codex release review 0342f0f0a6b7).
_SETTINGS_OWNER_WRITE = re.compile(r"(?i)(?<![\w-])(?:host_effects|tool_policies|setHostEffect|setPermissions|"
                                   r"waAskEmoji|waTriggerMin|waCardS|waNoticePerHour|waNoticeDedupeMin|waUrgent|"
                                   r"waResponder)(?![\w-])")
# (c) D-085 defence in depth only, bypassable (a script file, an alias, getattr): agent shell or python whose text
# reaches for the approval internals is refused before it runs. (a) the capability and (b) the seal are the boundary.
_APPROVAL_INTERNALS = re.compile(
    r"\b(?:ask_apply|group_apply|_ask_path|open_decision_capability|_seal_key|write_permissions)\s*\(|"
    r"\bimport\s+(?:nodelang\s*\.\s*)?hook_decision\b|\bfrom\s+(?:nodelang\s*)?\.?\s*hook_decision\s+import\b|"
    r"\bfrom\s+(?:nodelang|\.)\s+import\s+[^\n;]*\bhook_decision\b|"
    r"\bhook_decision\s*\.\s*(?:ask_apply|group_apply|_ask_path|open_decision_capability|_CAPABILITY|_seal_key)\b")
_SETTINGS_OWNER_TARGET = re.compile(r"(?i)(?<![\w.-])settings(?:\.json|-action)(?![\w.-])")

# What only he changes, in ArchHub's own window, by its place in the state folder: the hook switches, permissions, tool
# modes and run mode, the project list with its levels, its last good copy and the backups, the accounts' record.
_HIS_FILES = ("settings.json", "settings/settings.json", "settings/workspaces.json", "settings/account.json",
              "settings/sync-state.json", "settings/permissions.json", "settings/ask-approvals.json",
              "settings/ask-approvals.lock", "settings/ask-approvals.seal", "Backups/project-list.json", "Backups/*.zip",
              "settings/step-models.json")
_HIS_FOLDERS = ("", "settings", "Backups")


def _same_file(path, held) -> bool:
    """A hard link: another name for one of these files. Another machine's share is never opened from here."""
    try:
        return not _remote(str(path)) and os.stat(path).st_nlink > 1 and any(os.path.exists(each) and os.path.samefile(path, each) for each in held)
    except (OSError, ValueError):
        return False


def _writes_his_file(targets, cwd, environment, files=_HIS_FILES) -> bool:
    """A file tool's destination is one of the files only he changes, by any name for it: its content is not looked at."""
    state = state_directory(environment)
    held = {canonical_path(state / name) for name in files if "*" not in name}
    backups = canonical_path(state / "Backups") if "Backups/*.zip" in files else None
    for path in {canonical_path(_resolve_target(raw, cwd, environment, bash=bash)) for raw in targets for bash in (False, True)}:
        if path in held or _same_file(path, held) or (
                path.lower().endswith(".zip") and os.path.dirname(path) == backups):
            return True
    return False


_COPIES = frozenset({"cp", "copy", "copy-item", "cpi", "install", "ln", "robocopy", "xcopy"})
_MOVES = frozenset({"mv", "move", "move-item", "mi", "ren", "rename-item", "rni"})
_FILE_WRITERS = _MOVES | {
    "rm", "del", "erase", "remove-item", "ri", "set-content", "sc", "add-content", "ac", "out-file", "tee", "tee-object",
    "touch", "truncate", "dd", "new-item", "ni", "clear-content", "clc", "icacls", "attrib", "chmod", "set-acl",
    "curl", "wget", "invoke-webrequest", "iwr", "invoke-restmethod", "irm"}
_RUNS_A_LINE = frozenset({"bash", "sh", "zsh", "wsl", "cmd", "pwsh", "powershell", "eval", "iex", "invoke-expression"})
_BEFORE_A_PROGRAM = frozenset({"sudo", "env", "time", "nohup", "command", "exec", "then", "do", "else", "if", "try", "!"})
_LINKS = frozenset({"ln", "mklink", "junction", "subst", "fsutil"})
_ONLY_NAMES = frozenset({"ls", "dir", "gci", "get-childitem", "stat", "test", "test-path", "get-item", "gi", "echo", "write-host",
                         "write-output"})  # they show a file's name, never what is in it
_GIT_PUTS_BACK = frozenset({"checkout", "restore", "reset", "clean", "stash", "apply", "switch", "read-tree", "pull", "merge"})
_CODE_WRITES_FILES = re.compile(
    r"(?i)\bopen\s*\([^)]*['\"][rb]*[wax+]|write_(?:text|bytes)|writefile|(?:write|append)all\w+|\.write\s*\(|"
    r"json\.dump\s*\(|shutil\.|copyfile|\[(?:system\.)?io\.file\]::(?:copy|move|replace|delete|create|open)|"
    r"os\.(?:replace|rename|remove|unlink|rmdir|link|symlink)|(?:rename|unlink|copy|rm|link)(?:file)?sync|rmtree|extractall|"
    r"Path\s*\([^)]*\)\s*\.(?:rename|replace|unlink|rmdir|symlink_to|hardlink_to)|\[(?:system\.)?io\.directory\]::(?:move|delete)")
# Code that moves or deletes a folder, so a folder it names counts; a "/" in other code does not.
_CODE_MOVES_FOLDERS = re.compile(r"(?i)os\.(?:replace|rename|rmdir|removedirs)|shutil\.(?:rmtree|move)|\brmtree\b|"
                                 r"\.(?:rename|rmdir|renamesync|rmsync)\s*\(|io\.directory\]::(?:move|delete)")


def _shell_writes_his_files(command, cwd, environment, depth=0, real=None) -> bool:
    """A shell line that changes a file only he changes, as _writes_his_file has it for the file tools: a redirect, a copy,
    move, archive or git checkout onto it, a program that changes the file it is given, a link to it, its folder moved or
    deleted. Reading one, or copying it elsewhere, is none of these."""
    if depth > 3 or not command.strip():
        return False
    real = environment if real is None else real  # where the settings really are, whatever the line sets
    environment = {key.upper(): str(value) for key, value in environment.items()}
    folder, state = cwd or ".", state_directory(real)
    homes = {canonical_path(state / name): [tuple(each.split("/")) for each in _HIS_FILES] if not name else [
        tuple(each.split("/")[1:]) for each in _HIS_FILES if each.startswith(name + "/")] for name in _HIS_FOLDERS}
    root = canonical_path(state)
    homes[os.path.dirname(root)] = [(state.name, *rest) for rest in homes[root]]  # a whole ArchHub folder put in its place

    def places(word):
        """The paths this word may name; none for a word that is no path."""
        found = set()
        for part in {word, *word.split(",")}:
            if 0 < len(part) < 1000 and "\n" not in part:
                try:
                    found |= {canonical_path(_resolve_target(part, folder, real, bash=bash)) for bash in (False, True)}
                except (OSError, ValueError) as unknown:
                    logging.getLogger(__name__).debug("A word of the line is no path: %s", type(unknown).__name__)
        return found

    def fits(name, pattern):
        """Could a file named (or itself patterned) name be among pattern?"""
        return fnmatch.fnmatch(name.lower(), pattern) or "*" in name and fnmatch.fnmatch(pattern, name.lower())

    def judged(words):
        for word in words:
            if any(_writes_his_file([path], folder, real) for path in places(word)):
                return True
            where, _, name = word.replace("\\", "/").rpartition("/")  # a wildcard that takes the file in
            if re.search(r"[*?\[]", name) and len(word) < 1000 and any(
                    fits(rel[0], name.lower()) for home in places(where or ".") for rel in homes.get(home, ())):
                return True
        return False

    def takes_folder(words):
        """One of these is the folder such a file lies in, or a folder above it."""
        return any(path in homes and path != os.path.dirname(root) or root.startswith(path.rstrip("\\/") + os.sep)
                   for word in words for path in places(word))

    def delivers(source, deep, home):
        """Copied into home, this source can put such a file there: its folder is listed. One that can't be read may."""
        where, _, last = source.replace("\\", "/").rstrip("/").rpartition("/")
        last, wild = last.lower(), re.search(r"[*?\[]", last)
        rels = homes[home]
        if last.endswith(":") or not wild and any(len(rel) == 1 and fnmatch.fnmatch(last, rel[0].lower()) for rel in rels):
            return True
        rels = [rel for rel in rels if (deep or wild and len(rel) == 1) and (not wild or fits(rel[0], last))]
        if not rels:
            return False  # files of other names
        if re.match(r"[\\/]{2}", source) or any(_remote(path) for path in places(source)):
            return True  # a network share is never opened from here
        try:
            place = _resolve_target((where or ".") if wild else source, folder, real)
            if not wild and place.is_file():
                return False
            with os.scandir(place):
                pass
            for rel in rels:
                if any(not wild or fnmatch.fnmatch(hit.relative_to(place).parts[0].lower(), last)
                       for hit in place.glob("/".join(rel), case_sensitive=False)):
                    return True
                if not wild and len(rel) > 1 and rel[0].lower() == last and any(
                        place.glob("/".join(rel[1:]), case_sensitive=False)):
                    return True
            return False
        except (OSError, ValueError):
            return True

    text = re.sub(r"[`\\]\r?\n", " ", command)
    try:
        lexer = shlex.shlex(text, posix=True, punctuation_chars="|;&<>()\n")
        lexer.whitespace, lexer.whitespace_split, lexer.commenters, lexer.escape = " \t\r", True, "", ""
        tokens = list(lexer)
    except ValueError:  # a quote left open
        tokens = [token.strip("\"'") for token in re.findall(r"[|;&<>()\n]+|[^\s|;&<>()]+", text)]
    said = [_expand_vars(word, environment) for word in re.split(r"""['"\n]""", text)]
    pieces = {word.lower() for word in said} if "archhub" in text.lower() else set()  # a path put together from parts
    if _CODE_WRITES_FILES.search(text) and (judged(said) or _CODE_MOVES_FOLDERS.search(text) and takes_folder(said)
                                            or pieces & {name.rpartition("/")[2] for name in _HIS_FILES}):
        return True
    commands, into, reads = [[]], [], False
    for token in tokens:
        if re.fullmatch(r"[|;&<>()\n]+", token):
            into.append(">") if ">" in token else None
            reads = "<" in token and ">" not in token
            if ">" in token or reads:
                if commands[-1] and commands[-1][-1] in ("1", "2", "*"):
                    commands[-1].pop()  # the 2 of 2>
            else:
                commands.append([])
        elif into and into[-1] == ">":
            into[-1] = token
            commands[-1].append((token,))  # a redirect's target, judged in its place
        elif reads:
            reads = False
        elif token in ("{", "}"):
            commands.append([])
        else:
            commands[-1].append(token)
    names = {name.rpartition("/")[2] for name in _HIS_FILES if "*" not in name}
    named = False  # an earlier command of this line names such a file: a folder listed now may hold it by then
    for words in commands:
        made = named
        named = made or any(name in (word if type(word) is str else word[0]).lower()
                            for word in words for name in names)
        into = [_expand_vars(word[0], environment) for word in words if type(word) is tuple]
        if judged(into):
            return True
        words = [word for word in words if type(word) is str]
        given = re.fullmatch(r"\$?(?:env:)?(\w+)(=.*)?", words[0], re.I | re.S) if words else None
        if given and (given.group(2) or words[1:2] == ["="]):  # $f = 'path', f=path, $env:F="path"
            after = words[1:] if given.group(2) else words[2:]
            value, rest = ([given.group(2)[1:]], after) if given.group(2) not in (None, "=") else (after[:1], after[1:])
            if value and value[0].lower() == "join-path" and len(rest) == 2:
                value, rest = ["/".join(rest)], []
            if value and not rest:
                environment[given.group(1).upper()] = _expand_vars(value[0], environment)
            words = rest if not words[0].startswith("$") else value + rest
        while words and (words[0].lower() in _BEFORE_A_PROGRAM or re.fullmatch(r"\w+=.*", words[0], re.S)):
            words = words[1:]
        if not words:
            continue
        name, rest = _program_name(words[0]), [_expand_vars(word, environment) for word in words[1:]]
        if name in ("cd", "chdir", "pushd", "push-location", "set-location", "sl"):
            plain = [word for word in rest if not re.match(r"-|/[dD]$", word)]
            folder = _cd_target(plain[0], folder) if plain else folder
            continue
        if name in _RUNS_A_LINE:
            line = [word for word in words[1:] if not re.match(r"-|/\w$", word)]
            if any(_shell_writes_his_files(each, folder, environment, depth + 1, real)
                   for each in {" ".join(line), *(word for word in line if " " in word)}):
                return True
            continue
        if (name in _LINKS or name in ("new-item", "ni") and any(re.fullmatch(r"(?i)junction|symboliclink|hardlink", word)
                                                                 for word in rest)) and (judged(rest) or takes_folder(rest)):
            return True
        if name == "git":
            at = next((rest[index + 1] for index, word in enumerate(rest[:-1]) if word in ("-C", "--work-tree")), None) or next(
                (word.split("=", 1)[1] for word in rest if word.startswith("--work-tree=")), None)
            if _GIT_PUTS_BACK & set(rest):
                was, folder = folder, _cd_target(at, folder) if at else folder
                back = judged(rest) or os.path.isdir(os.path.join(folder, ".git")) and takes_folder(["."])
                folder = was
                if back:
                    return True
            continue
        if name in ("expand-archive", "unzip") or name in ("tar", "bsdtar") and any(
                re.fullmatch(r"-?[a-zA-Z]*x[a-zA-Z]*|--extract", word) for word in rest[:3]) or (
                name in ("7z", "7za") and rest[:1] in (["x"], ["e"])):  # what an archive holds is not looked at
            if any(path in homes for word in (".", *rest) for path in places(re.sub(r"^-[oC](?=.)", "", word))):
                return True
            continue
        if name in ("copy", "xcopy", "robocopy", "move", "del", "erase", "rd", "rmdir"):
            rest = [word for word in rest if not re.fullmatch(r"/[-\w]{1,5}(?::\S*)?", word)]
        plain, dest, skip = [], [], ""
        for word in rest:
            option = re.match(r"(?i)(-dest\w*|--target-directory|-t|-newname)(?:[:=](.+))?$", word)
            if skip:
                dest += [word] if skip == "dest" else []
                skip = ""
            elif option and name in _COPIES | _MOVES:
                dest += [option.group(2)] if option.group(2) else []
                skip = "" if option.group(2) else "dest"
            elif re.fullmatch(r"(?i)-(?:erroraction|ea|warningaction|wa|filter|include|exclude)", word):
                skip = "other"
            elif not word.startswith("-"):
                plain.append(word)
        if name in _COPIES | _MOVES and not dest and len(plain) > 1:
            dest = [plain.pop(1 if name == "robocopy" else -1)]
        if name in ("ren", "rename-item", "rni") and plain and dest:  # the new name stands beside the old one
            dest.append(re.sub(r"[^\\/]*$", "", plain[0]) + dest[0])
        if name in _COPIES and judged(dest) or name in _FILE_WRITERS and judged(
                plain + dest + [word.split("=", 1)[-1] for word in rest if "=" in word]):
            return True
        if name in ("sed", "perl") and any(re.match(r"-\w*i|--in-place", word) for word in rest) and judged(plain):
            return True
        if name in _MOVES | {"rm", "del", "erase", "remove-item", "ri", "rd", "rmdir"} and takes_folder(plain):
            return True
        if name in _COPIES | _MOVES:
            if any(path == root for word in plain for path in places(word)):
                return True
        into_homes = {path for word in dest for path in places(word) if path in homes} if name in _COPIES | _MOVES else ()
        if into_homes:
            deep = name in _MOVES | {"robocopy", "xcopy"} or any(
                re.fullmatch(r"(?i)-\w?[ra]\w?|-recurse|--recursive|--archive", word) for word in rest)
            only = []
            if name == "robocopy":  # robocopy <from> <to> [names]; /MIR and /PURGE remove what <from> does not hold
                plain, only = plain[:1], plain[1:]
                if any(re.fullmatch(r"(?i)/(?:mir|purge)", word) for word in words):
                    return True
            if (made or not plain or any(delivers(word, deep, home) for word in plain for home in into_homes)) and (
                    not only or any(fits(rel[-1], word.lower()) for word in only for home in into_homes for rel in homes[home])):
                return True
    return False


def _approval_status_lookup(command: str) -> bool:
    """Only an explicit Python status read; never exempt a script with other work."""
    import ast

    try:
        argv = shlex.split(command)
        if (len(argv) != 3 or _program_name(argv[0]) not in ("python", "python3") or argv[1] != "-c"
                or "$" in command or "`" in command):
            return False
        tree = ast.parse(argv[2])
    except (ValueError, SyntaxError):
        return False
    names = {}
    for statement in tree.body[:-1]:
        if isinstance(statement, ast.Import):
            for item in statement.names:
                if item.name not in ("os", "nodelang.hook_decision", "hook_decision"):
                    return False
                names[item.asname or item.name.split(".")[0]] = item.name if item.asname else item.name.split(".")[0]
        elif isinstance(statement, ast.ImportFrom) and not statement.level:
            for item in statement.names:
                if (statement.module, item.name) not in (("nodelang", "hook_decision"),
                                                         ("nodelang.hook_decision", "approval_status"),
                                                         ("hook_decision", "approval_status")):
                    return False
                names[item.asname or item.name] = statement.module + "." + item.name
        else:
            return False

    def named(node):
        if isinstance(node, ast.Name):
            return names.get(node.id, "")
        if isinstance(node, ast.Attribute):
            return named(node.value) + "." + node.attr
        return ""

    def argument(node):
        if named(node) == "os.environ":
            return True
        if isinstance(node, ast.Subscript) and named(node.value) == "os.environ":
            return isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str)
        if isinstance(node, ast.Call) and named(node.func) in ("os.getenv", "os.environ.get"):
            return (not node.keywords and 1 <= len(node.args) <= 2
                    and all(isinstance(arg, ast.Constant) for arg in node.args))
        try:
            ast.literal_eval(node)
        except (ValueError, TypeError):
            return False
        return True

    if not tree.body or not isinstance(tree.body[-1], ast.Expr):
        return False
    call = tree.body[-1].value
    if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "print":
        if "print" in names or len(call.args) != 1 or call.keywords:
            return False
        call = call.args[0]
    return (isinstance(call, ast.Call)
            and named(call.func) in ("hook_decision.approval_status", "nodelang.hook_decision.approval_status")
            and len(call.args) == 2 and not call.keywords and all(argument(arg) for arg in call.args))


def _keys_text(value) -> str:
    """Every dictionary key in a tool input (nested): a protected setting named as a key is still named."""
    if isinstance(value, dict):
        return "\n".join(str(key) + "\n" + _keys_text(item) for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return "\n".join(_keys_text(item) for item in value)
    return ""


_AFTER_TOOL_EVENTS = frozenset({"PostToolUse", "AfterTool", "postToolUse"})
# Runtimes that cannot hold an ask. Codex is handled separately: render() turns its ask into a deny with a retry card.
_UNHELD_MODES = frozenset({"bypasspermissions", "never"})


def _runtime_holds(payload: dict, vendor: str = "") -> bool:
    """Codex denies an ask even with approval_policy=never, so its card must be saved before rendering that denial."""
    if _ALIAS.get(vendor, vendor) == "codex":
        return True
    return not any(str(payload.get(key) or "").casefold() in _UNHELD_MODES
                   for key in ("permission_mode", "permissionMode", "approval_policy", "approvalPolicy"))


def _close_ran_cards(payload: dict, vendor: str, environment) -> dict:
    """The after-tool hook saw the call run: the pending card for that exact call (same tool, arguments, folder, asking
    vendor and session) closes itself as "already ran, no decision needed", withdrawn in one write of the approvals
    file. It is never his approval, it opens no permit (the next identical call asks again), Approve all skips it (it
    is no longer pending) and it leaves his queue. The one closer of a ran call: B9's native_prompt_ran folds in here,
    its vendor kept as a log detail (design owner, train 1)."""
    vendor = _ALIAS.get(vendor, vendor)
    event = normalize(payload, vendor)
    closed = []
    path = _ask_path(environment)
    if event["session"] and event["tool"] and path.is_file():
        def change(file_path):
            held = _read_holds(file_path)
            for row in held["holds"].values():
                replay = row.get("replay") if isinstance(row.get("replay"), dict) else {}
                asker = row.get("asker") if isinstance(row.get("asker"), dict) else {}
                if (row.get("status") == "pending" and replay.get("kind") == "permit"
                        and replay.get("tool") == event["tool"] and replay.get("arguments") == event["input"]
                        and str(replay.get("cwd") or "") == str(event["cwd"])
                        and str(asker.get("vendor") or "") == vendor
                        and str(asker.get("session") or "") == str(event["session"])):
                    _stamp_decision(row, "already ran, no decision needed", "withdrawn")
                    row.update(status="withdrawn", permit_open=False,
                               ran={"how": "already ran, no decision needed", "vendor": vendor, "at": time.time()})
                    closed.append(row["id"])
            if closed:
                _write_holds(file_path, held)
        try:
            _with_ask_file(environment, change)
        except OSError as unreadable:  # the card stays listed; the call already ran either way
            logging.getLogger(__name__).warning("A ran call's card stays listed: %s", unreadable)
    return {"verdict": "allow", "vendor": vendor, "tool": event["tool"], "action": "after", "rules": [],
            "notes": ["Already ran: %d pending card(s) closed, no decision needed." % len(closed)] if closed else [],
            "findings": [], "scanners": {}, "closed": closed}


def decide(payload: dict, vendor: str = "", *, environment=None, replay=None, _read_broker=False,
           _native_request=None):
    """A tool call (pre-tool payload + vendor) or an Approve/Deny ({"approval": kind, ...})."""
    environment = os.environ if environment is None else environment
    with _one_decision():
        result = _decide(payload, vendor, environment=environment, replay=replay, _read_broker=_read_broker,
                         _native_request=_native_request)
    # The running app answers routine work only: an effect that is not a plain allow is decided again by the hook.
    if result.get("_cold_required") or _read_broker and result.get("action") != "read" and not _plain_allow(result):
        return {"_cold_required": True}
    scope = result.pop("_decision_scope", None)
    if scope and scope.get("standingClass"):
        result["standingPolicy"] = {"action": scope["standingClass"], "level": scope["standingLevel"]}
    if "approval" not in payload:
        event = normalize(payload, _ALIAS.get(vendor, vendor))
        if not log_decision(environment, event=event, action=result.get("action", "other"),
                            verdict=result.get("verdict", "refuse"), rules=result.get("rules"), scope=scope,
                            paths=result.get("paths")):
            result.setdefault("notes", []).append("Decision log unavailable; the rule remains in this decision.")
    return result


def _plain_allow(decision: dict) -> bool:
    """Nothing to take, ask, hold, replay or route."""
    return decision.get("verdict") == "allow" and not any(key in decision for key in ("hold", "permitAdmission", "route"))


def held_effect_card(tool, args, summary, environment=None) -> str:
    """A remote host effect the program held itself (B11's effect check) becomes decide()'s own Approve card for that
    exact call (the relay's 'Needs you', never a silent rollback, coordinator e81cf). As a relay call its card
    carries the remote replay, so his Approve runs it once (_release_ask: run_remote_effect)."""
    environment = os.environ if environment is None else environment
    event = normalize({"tool_name": str(tool or ""), "tool_input": dict(args or {}),
                       "session_id": "archhub-remote-relay", "cwd": os.getcwd()}, "claude-code")
    action, _facts = classify(event, environment)
    return _remember(event, action, "risky-action", _call_digest(event, action, "risky-action"), summary, environment)


def harm_refusal(payload: dict, environment=None) -> dict:
    """decide()'s refusal stage alone (secrets, client data, personal data going out, the Cedar forbids), before any
    run mode, tool rule or card: the native command route runs it before its own admission (Codex B8 review 5)."""
    return _decide(payload, "", environment=environment, harm_only=True)


def _decide(payload: dict, vendor: str = "", *, environment=None, replay=None, harm_only=False, _read_broker=False,
            _native_request=None):
    """A tool call (pre-tool payload + vendor) or an Approve/Deny ({"approval": kind, ...})."""
    environment = os.environ if environment is None else environment
    if "approval" in payload:  # an Approve click answers at once: the reclassification runs on agents' calls
        _release_draft_cards(environment)
        return _decide_approval(payload, environment)
    if str(payload.get("hook_event_name") or "") in _AFTER_TOOL_EVENTS:
        return _close_ran_cards(payload, vendor, environment)
    vendor = _ALIAS.get(vendor, vendor)
    event = normalize(payload, vendor)
    action, facts = classify(event, environment)
    if _read_broker and action != "read" and _release_due(environment):
        return {"_cold_required": True}
    if action != "read" and not _read_broker:
        # Replaying another card is effect maintenance, not part of admitting an unrelated read. Effects retain
        # the existing migration path; reads do not contend on its writer mutex or cold-load grant credentials.
        _release_draft_cards(environment)
        _release_routine_cards(environment)
    # A source edit or a saved patch may describe settings as data. Only its destinations change files.
    targets = _file_targets(event, action)
    moved = targets + [event["input"][key] for key in ("source", "destination", "old_path", "new_path", "oldPath", "newPath")
                       if isinstance(event["input"].get(key), str) and action != "read"]
    effect_text = "\n".join(targets) if targets or _WRITE.match(event["tool"]) else facts["text"]
    if action in ("send", "publish") and not _SHELL.match(event["tool"]):
        effect_text = ""  # Message bodies and attachments are not settings writes; sharing has its own boundary.
    if action != "read" and (re.search(
        r"(?i)(?<![\w.-])(?:ask-approvals\.(?:json|lock|seal)|permissions\.json)(?![\w.-])",
        effect_text,
    ) or _SETTINGS_OWNER_TARGET.search(effect_text)  # the destination is his settings: read what goes into it
            and _SETTINGS_OWNER_WRITE.search(facts["text"] + "\n" + _keys_text(event["input"]))
            or action in ("shell", "other") and _APPROVAL_INTERNALS.search(effect_text)
            and not _approval_status_lookup(facts["command"])
            or _writes_his_file(moved, event["cwd"], environment)
            or _shell_writes_his_files(facts["command"], event["cwd"], environment)):
        # Tool modes, legacy tool_policies and the host_effects switches are his alone (Settings owner only).
        return {"verdict": "refuse", "vendor": vendor, "tool": event["tool"], "action": action,
                "rules": ["approval-store-write"], "notes": [], "findings": [], "scanners": {}}
    scanners = {"secrets": "skipped", "pii": "skipped", "policy": "skipped", "trace": "skipped"}
    findings, notes = [], []
    secret_version = ""
    if action in ("write", "publish", "send", "shell", "other") and facts["text"]:
        git_cwd = event["cwd"] if action == "publish" and re.search(r"\bgit\s+push\b", facts["command"]) else None
        scanners["secrets"], found, seen = scan_secrets(facts["text"], environment)
        secret_version = seen or secret_version
        findings += found
        if git_cwd and scanners["secrets"] == "ok":  # the commits a push would publish
            scanners["secrets"], found, seen = scan_secrets("", environment, git_cwd=git_cwd)
            secret_version = seen or secret_version
            findings += found
    if scanners["secrets"] == "failed":  # stops here, before any trace or path probe, as the base's error did (f9a4a12429d0)
        return {"verdict": "refuse", "vendor": vendor, "tool": event["tool"], "action": action,
                "rules": ["secret-scan-unavailable"], "findings": [], "scanners": scanners,
                "notes": ["Secret scan failed (Betterleaks could not run or its report was unreadable); this was not let out."]}
    # Presidio costs ~7 s to load per hook process; text with no @, + or digit run has no PII it finds (a run counts
    # its separators too: "555 123 456" is a phone number with no four digits in a row).
    # The recipient itself is not data leaving: its exact to/cc/bcc/chat_id value is not scanned; the send still asks.
    pii_cause, content = "", "\n".join(_content_strings(event["input"]))
    if (action in ("publish", "send")
            and _leaves_his_account(action, event["tool"], event["input"], event.get("cwd") or "")
            and re.search(r"@|\+\d|\d{4,}|\d(?:[\s().-]*\d){6,}", content)):
        scanners["pii"], found, pii_cause = scan_pii(content)
        findings += found
    trifecta, looping, scanners["trace"] = trace_rules(event, action, facts, environment, keep=not _read_broker)
    if trifecta:
        findings.append({"kind": "trace", "rule": "lethal-trifecta", "where": "session"})
    if looping:
        findings.append({"kind": "trace", "rule": "loop", "where": "session"})
    # The scanner passes some key shapes; a message carrying one is held by the late check's patterns too.
    if action in ("send", "publish") and not _SHELL.match(event["tool"]) and _carries_a_key(event["input"]):
        findings.append({"kind": "secret", "rule": "key-shape", "where": "input"})
        notes.append("This message carries something shaped like a key or password; remove it and send again.")
    secret = any(f["kind"] == "secret" for f in findings)
    # 60.PERSONAL is his. Client folders, other people's records, and PII are not.
    client = facts["others"] or any(f["kind"] == "pii" for f in findings)
    # Categorize, drafts, his Drive, his Notion and Workshop stay in his account.
    # A secret on any outbound send is still refused. Ask first can hold a real send.
    goes_public = _leaves_his_account(action, event["tool"], event["input"], event.get("cwd") or "")
    deletes = _deletes(action, event["input"])
    founder = (_founder_targets(facts["command"], event["cwd"], environment, session=event['session'])
               if deletes else [])
    hard = any(_hard_delete(path, environment) for path in founder)
    event["_founder_ask"] = bool(founder) and not hard  # mode_verdict turns it into his Approve card
    event["_founder_paths"] = founder
    # A push to his own public repository is routine, but client folders named in it still never go out.
    context = {"secret": secret, "client_data": bool(client and goes_public or action == "publish" and facts["others"]),
               "founder_data": hard, "trifecta": trifecta, "banned_package": facts["banned_package"]}
    scanners["policy"], rules = cedar_forbids(action, context, vendor)
    refused_here = session_refusal(event, action)
    if refused_here:
        rules = [*rules, "session-setting"]
        notes.append(refused_here)
    if secret and action not in ("publish", "send"):
        notes.append("A secret is in this %s. Keep it out of git (.gitignore or a credential store); "
                     "a push carrying it will be refused." % action)
    if looping:
        notes.append("The same call has repeated 5 times; change approach instead of retrying.")
    if scanners["secrets"] == "unavailable" and (action == "publish" or action == "send" and goes_public):
        # spec §11: a security check that cannot run never lets a publication or an external send out (fail closed);
        # his own Workshop and session messages stay in his account and proceed (Codex re-review 3 #4).
        rules = [*rules, "secret-scan-unavailable"]
        notes.append("Secret scanner missing: %s; repair or reinstall ArchHub so its secret scanner (Betterleaks) is "
                     "back, then send again. This send was not let out unscanned." % installed_betterleaks(environment))
    elif secret_version and scanners["secrets"] == "ok":
        notes.append("Secret scan: Betterleaks %s." % secret_version)
    if scanners["pii"] == "failed" and action in ("publish", "send"):
        # spec §11, as the secret scan: a personal-data check that cannot run never lets a send or publish out
        rules = [*rules, "pii-scan-unavailable"]
        notes.append("Personal-data scan could not run (%s); this send was not let out unscanned. Fix: update or "
                     "reinstall ArchHub so its personal-data scanner (Presidio) loads, then send again." % pii_cause)
    if facts["raw_outlook"]:
        if "raw-outlook-mail" not in rules:
            rules = [*rules, "raw-outlook-mail"]
        notes.append(RAW_OUTLOOK_REASON)
    if facts.get("pdf_read"):
        notes.append(PDF_TEXT_NOTE)
    permissions = read_permissions(environment, read_only=action == "read")
    loose = permissions["rules"]["loose-root-file"]
    instead = (loose_root_file(event["tool"], facts["target"], loose["params"])
               if loose["state"] == "On" and _rule_applies(loose, vendor) else "")
    if instead:
        if loose["onViolation"] == "Refuse":
            rules = [*rules, "loose-root-file"]
        notes.append("STD %s: a governed folder's root holds only %s and named results. Put this file in %s instead."
                     % (WORKSPACE_RULES["loose-root-file"]["standard"], loose["params"]["rootFiles"], instead))
    locked = read_only_workspace(event, action, environment)
    if locked:
        rules = [*rules, "workspace-read-only"]
        notes.append("This workspace is read-only for agents (Settings > This PC): %s. Write somewhere else." % locked)
    if harm_only:  # the refusals alone, before any run mode or card (command_registry's native route, Codex B8)
        return {"verdict": "refuse" if rules else "allow", "rules": rules, "notes": notes, "findings": findings,
                "scanners": scanners, "secret": secret}
    # The asking session's task and project decide the run mode (Session > Project > Everywhere). A plain read with
    # no tool rule skips the lookup: reads never ask, so the hook stays as fast as before.
    # Session run modes cannot restrict a plain read. Scoped remembered choices and explicit standing read
    # rules still need its document; unrelated tool rules must not open and validate Workshop on every read.
    standing = permissions.get("standing") or {}
    plain_read = (action == "read" and not _HOST_TOOL.search(event["tool"])
                  and not permissions["allow"]
                  and not any("read" in row for level in ("Workspace", "Project")
                              for row in (standing.get(level) or {}).values()))
    scope = approval_scope(None if plain_read else session_document(event)[0], environment,
                           _call_path(event)) if not rules else None
    mode = None if rules else mode_verdict(event, action, permissions, environment, scope)  # a forbid wins
    hold_id = ""
    if mode and mode[0] == "ask" and secret:
        # Never save a secret on a card, or admit it through a previously issued native receipt.
        mode = ("refuse", "secret-in-held-call")
        notes.append("A secret is in this call; it was not held for approval (that would save it). Remove the secret.")
    # Only the native manager supplies the original request, before schema defaults/folded dispatch. Refusals
    # above still win; an admission is claimed from the same owner that consumed the outer hook's permit.
    permit_admission = False
    if (mode and mode[0] == "ask" and _native_request is not None and _HOST_DISPATCH.get() is not None
            and _native_host_dispatch_matches(event, environment)):
        request = {key: event[key] for key in ("vendor", "session", "cwd")}
        request.update(tool=_native_request[0], input=_native_request[1])
        permit_admission = _take_native_admission(request, _asker(event, scope), environment)
        if permit_admission is _PIPE_BUSY:
            mode = ("refuse", "app-busy")
            notes.append(APP_BUSY)
        elif permit_admission is _PIPE_UNTRUSTED:
            mode = ("refuse", "app-unverified")
            notes.append(APP_UNVERIFIED)
        elif permit_admission:
            mode = None
    if mode and mode[0] == "ask":
        if _read_broker:
            # Even a read can consume a one-shot permit. Keep every Ask on the original path, so a native
            # timeout and fallback cannot consume its approval twice or replace it with another card.
            return {"_cold_required": True}
        # A release in progress, or a one-shot permit from Approve, runs this call.
        # Every other ask is one pending card in the approval file.
        if _RELEASING.get(False):
            mode = None
        elif not _runtime_holds(payload, vendor):
            # The agent's runtime runs this call whatever the hook answers (bypass): a card would ask him about
            # something already done. The decision log keeps the line; no card is made (design owner, train 1).
            notes.append(_REASONS.get(mode[1], mode[1]) + "; the agent runs it without waiting, so no card was made.")
        elif environment.get("ARCHHUB_CHAT_OWNED") == "1":
            # An agent ArchHub started for chat (acp_client.child_environment) runs this hook as the user's own.
            # Chat grants no action in this release: no card is made and no permit is taken here; the agent asks
            # its own way and the chat client answers No.
            notes.append(_REASONS.get(mode[1], mode[1]) + "; actions are not available in chat yet.")
        else:
            if scope and scope.get("standingClass"):
                # A one-shot permit from an earlier policy cannot survive a standing-rule edit/revocation.
                event["_standing_revision"] = _tools_version_floor(_settings_dir(environment))
            digest = _call_digest(event, action, mode[1], replay=replay)
            taken = _take_permit(digest, environment, _asker(event, scope))
            if taken:
                permit_admission = True
                mode = None
            elif taken is _PIPE_BUSY:
                mode = ("refuse", "app-busy")
                notes.append(APP_BUSY)
            elif taken is _PIPE_UNTRUSTED:
                mode = ("refuse", "app-unverified")
                notes.append(APP_UNVERIFIED)
            elif taken is None:   # no running ArchHub answered: nothing can approve it now, so nothing is held
                mode = ("refuse", "app-not-running")
                notes.append(APP_NOT_RUNNING)
            elif (fresh := _fresh_yes(digest, environment, _asker(event, scope))) in ("refuse", "decided"):
                reason = DECIDED_REFUSAL if fresh == "decided" else FRESH_YES
                mode = ("refuse", "already-decided" if fresh == "decided" else "fresh-yes-needed")
                notes.append(reason)
            else:
                summary = _RISKY.get(action, _REASONS[mode[1]]) if mode[1] == "risky-action" else _REASONS.get(mode[1], mode[1])
                try:
                    hold_id = _remember(event, action, mode[1], digest, summary, environment, replay=replay,
                                        scope=_rememberable(scope, mode[1], event),
                                        cap=_REPLACEMENT_CAP if fresh == "replacement" else None)
                    notes.append(summary + "; confirm to run it.")
                except _TooManyWaiting:
                    mode = ("refuse", "too-many-waiting")
                    notes.append(_REASONS["too-many-waiting"])
                except _AlreadyDecided:
                    mode = ("refuse", "already-decided")
                    notes.append(DECIDED_REFUSAL)
    if mode:
        rules = [mode[1]]
    # The version line records which scanner ran. It is not a reason to hold the call.
    substantive = [note for note in notes if not note.startswith("Secret scan: Betterleaks ")]
    verdict = mode[0] if mode else "refuse" if rules else "organize" if substantive else "allow"
    decision = {"verdict": verdict, "vendor": vendor, "tool": event["tool"], "action": action, "rules": rules,
                "notes": notes, "findings": findings, "scanners": scanners,
                "mode": (scope or {}).get("mode") or permissions["runMode"], "level": (scope or {}).get("level") or "Everywhere"}
    if hold_id:
        decision["hold"] = hold_id
    if permit_admission:
        decision["permitAdmission"] = True
    if verdict in ("allow", "organize") and event.get("_effect_check"):
        decision["route"] = "effect_check"  # B11's Revit bridge runs the effect check on this typed verb
    # a call carrying a secret never has its paths copied into the decision or its log (Codex 6b3fa1d1f22e)
    if verdict == "refuse" and not secret:
        paths = _delete_targets(facts["command"], event["cwd"]) if deletes else []
        for key in ("file_path", "path", "filePath"):
            if isinstance(event["input"], dict) and isinstance(event["input"].get(key), str):
                paths.append(event["input"][key])
        paths.extend(re.findall(r"[A-Za-z]:[\\/][^\s\"\'<>]+", facts["text"]))
        paths = list(dict.fromkeys(paths))
        decision["paths"] = paths
    if _read_broker:  # recorded only for a call answered here; one sent to the hook is recorded there, once
        if action != "read" and not _plain_allow(decision):
            return {"_cold_required": True}
        scanners["trace"] = trace_rules(event, action, facts, environment)[2]
    decision["_decision_scope"] = scope
    from .baboom_reactions import emit
    try:
        emit(payload, vendor, verdict=verdict, environment=environment)
    except (OSError, ValueError, sqlite3.Error):
        logging.getLogger(__name__).debug("Hook reaction unavailable", exc_info=True)
    return decision


# ---- Approve / Deny: the same decision for every approval the founder sees ----------------

_WORDS = {"approve": "approve", "deny": "deny", "decline": "deny", "reject": "deny", "cancel": "deny"}


def _owner_apply(request, decision):
    return request["owner"].apply(request["id"], request["digest"], decision, capability=request.get("capability"))






def _watcher(request, decision):
    return _owner_apply(request, decision)




def _baboom(request, decision):
    return request["owner"].apply_approval(request["id"], decision)


# kind -> the owner that applies the decided effect in its own store.
APPROVALS = {"watcher": _watcher, "hostskills": _owner_apply, "baboom": _baboom, "social": _owner_apply}


def _decide_approval(request: dict, environment):
    kind = request["approval"]
    word = request["body"].get("decision") if kind == "social" and type(request.get("body")) is dict \
        else request.get("decision")
    decision = _WORDS.get(word) if type(word) is str else None
    if kind not in APPROVALS:
        raise ValueError("Choose a listed approval kind.")
    if decision is None and kind != "social":  # social's own body check names the exact shape
        raise ValueError("Decide Approve or Deny on the exact approval shown.")
    if decision == "approve" and read_permissions(environment)["runMode"] == "Plan only":
        raise ValueError("Plan only is on in Settings: nothing runs until the run mode changes.")
    remember = request.get("remember") or ""
    if remember and (kind != "ask" or decision != "approve" or remember not in ("Project", "Session")):
        raise ValueError("Always allow is offered on an Approve of a held action only, for its project or session.")
    if remember:
        _check_rememberable(request.get("id"), request.get("digest"), remember, environment)
    # a group card is read and decided in the caller's own approval store, never the process default (6bab86be9887)
    result = _group(request, decision, environment) if kind == "group" else APPROVALS[kind](request, decision)
    if remember and isinstance(result, dict) and result.get("status") == "approved":
        remember_rule(request["id"], remember, environment, capability=request.get("capability"))
    return result


def _held_row(hold_id, digest, environment) -> dict:
    row = _read_holds(_ask_path(environment))["holds"].get(hold_id)
    if row is None or row.get("input_digest") != digest:
        raise ValueError("Decide the exact approval shown.")
    return row


def _check_rememberable(hold_id, digest, level, environment) -> None:
    """Before anything runs: this card offers that level (its rule is not an always-ask class)."""
    _check_level(_held_row(hold_id, digest, environment).get("scope") or {}, level)


def _check_level(scope: dict, level: str) -> None:
    """A card saved earlier may still offer it: money, publishing and a delete are never remembered."""
    kind = scope.get("standingClass")
    if level not in (scope.get("remember") or []) or kind in ("delete", "spend", "publish") or scope.get("exact"):
        raise ValueError("This action always asks, so it cannot be allowed for the whole %s." % level.lower())


def remember_rule(hold_id, level, environment=None, *, capability=None) -> dict:
    """Store the narrow Always-allow rule an approved card names: its tool and target, for its project or session."""
    environment = os.environ if environment is None else environment
    scope = (_read_holds(_ask_path(environment))["holds"].get(hold_id) or {}).get("scope") or {}
    _check_level(scope, level)
    target = scope["target"]
    if level == "Project" and scope.get("standingClass"):
        set_standing_approval("Project", scope["project"], scope["standingClass"], "Allow",
                              capability=capability, environment=environment)
        return {"scope": "Project", "owner": scope["project"], "action": scope["standingClass"], "policy": "Allow"}
    owner = scope["project"] if level == "Project" else scope["session"]
    rule = {"id": "allow-" + hashlib.sha256(json.dumps([level, owner, scope["tool"], target]).encode()).hexdigest()[:16],
            "scope": level, "owner": owner, "ownerName": (scope.get("projectName") if level == "Project" else scope.get("sessionName"))
            or ("an unregistered folder" if level == "Project" else "this session"),
            "tool": scope["tool"], "target": target,
            "label": scope["tool"] + (" on " + scope["target"] if scope["target"] else ""), "at": _approval_now()}

    def change(held):
        return {"allow": [r for r in held["allow"] if r["id"] != rule["id"]] + [rule]}

    update_permissions(change, environment)
    return rule


def revoke_rule(rule_id, environment=None, path: Path | None = None) -> dict:
    def change(held):
        if not any(r["id"] == rule_id for r in held["allow"]):
            raise ValueError("That Always-allow rule is not saved any more. Refresh Settings.")
        return {"allow": [r for r in held["allow"] if r["id"] != rule_id]}
    return update_permissions(change, environment, path)


_REASONS = {"raw-host-code": "this host script has effects beyond a verified model operation; review this exact code",
            "standing-approval": "this action needs approval under this scope's standing policy",
            "risky-action": "this action sends, publishes, or deletes",
            "check-late": "the safety check did not finish in time and this action may delete, send, publish, pay, "
                          "install or touch protected files; try again",
            "approval-store-write": "approval state can only be changed through ArchHub approvals",
            "fresh-yes-needed": "this was approved before ArchHub restarted and needs a fresh yes; ask once more",
            "app-not-running": "open ArchHub to approve this; nothing is held while the app is closed",
            "app-busy": "ArchHub could not answer this call; this call did not run. Run the same call again.",
            "app-unverified": "decision pipe server identity could not be verified as ArchHub; refused; this call did not run",
            "too-many-waiting": "this agent already has many approvals waiting since the restart; wait for those first",
            "secret-going-public": "a secret would go public",
            "client-data-going-public": "client or personal data would go public",
            "delete-founder-data": "this deletes client or personal files, or files outside your workspaces",
            "founder-data-delete": "this deletes files in your workspace",
            "use-founder-screen": "this drives the founder's screen",
            "lethal-trifecta": "private data plus untrusted content would be sent out",
            "banned-package": BANNED_REASON,
            "raw-outlook-mail": RAW_OUTLOOK_REASON,
            "loose-root-file": "a new loose file would land at a governed folder's root",
            "workspace-read-only": "this workspace is read-only for agents",
            "review-before-sharing": "this leaves your account; Review before sharing is on",
            "tool-off": "this tool is Off in Settings",
            "plan-only": "Plan only is on in Settings, so nothing changes",
            "tool-ask": "this tool is set to Ask in Settings",
            "host-effect-approval": "running code in a program requires approval",
            "host-mismatch": "the program this call names is not the one its engine runs in",
            "mcp-tool-approval": "a tool of your own MCP server can change or send something outside ArchHub",
            "ask-first": "Ask me is the run mode here and this deletes, publishes, sends or works outside your folders",
            "money-or-deploy": "payments and deploys always wait for your Approve",
            "mandate-approval": "a mandate in the Brain binds every agent, so it always waits for your Approve",
            "approval-store": "agents may not change ArchHub's approval or permission files; ArchHub writes them itself",
            "decision-unavailable": "ArchHub could not decide this change, so it is held",
            "security-config": "this changes an agent's hook or permission settings, so it always waits for your Approve",
            "ssh-write": "agents may not change your SSH keys or settings",
            "public-post": "this posts publicly, so it always waits for your Approve",
            "whatsapp-store-write": "only ArchHub and its WhatsApp bridge change the bridge's protected files"}
# risky-action in plain words for the one action it holds (never the generic line on his card or phone).
_RISKY = {"delete": "this deletes files outside your folders", "publish": "this posts outside your account",
          "send": "this sends a message outside your account"}


# Ask cards live beside permissions.json: the same settings store decide() already reads.
_ASK_FILE = "ask-approvals.json"
APPROVAL_OUTCOMES = ("approved", "denied", "expired", "withdrawn")
APPROVAL_NODE = {"id": "workshop.approvals", "params": {"expire_seconds": 86400}}
_RELEASING = contextvars.ContextVar("archhub_ask_release")
_CLAIMED_ASK = contextvars.ContextVar("archhub_claimed_ask", default=None)

# ---- who may decide (D-085: no agent approves on his behalf) ----------------------------------------------------
# (a) The decision capability: a random token made in the running Studio server's memory (open_decision_capability,
# called by NoGraphServer). It is never written to disk, env or argv, and no child process inherits it, so a separate
# process that imports this module (an agent's shell_run python) holds none and ask_apply refuses it.
# (b) D-085 rev 2: the running server is the broker. A permit Approve opens lives ONLY in its memory (_PERMITS); an
# agent's hook asks the server to take it over a named pipe and the file row opens nothing. Every decision row is
# sealed with an HMAC keyed by 32 random bytes made in this process at start (never on disk), over the fields that
# matter (id, digest, asker, held call, decided record, status, time); the server's own readers re-check it.
# A restart forgets open permits: they are closed by settle_unsealed_approvals into one Home notice.
_DECIDED = {}       # hold id -> input digest this process decided: the in-memory decision log a release re-checks
_PERMITS = {}       # hold id -> {"digest", "asker", "at"}: permits Approve opened, in the server's memory only
_NATIVE_ADMISSIONS = {}  # consumed permits awaiting their one native dispatch; never restored from disk
_PERMITS_LOCK = threading.Lock()
_SEAL_KEY = secrets.token_bytes(32)   # this process only; a seal made by any other process never verifies here
# Automatic releases with their fixed labels: allowed without the capability only for a card the rule itself releases.
_DRAFT_RELEASE = "drafts never ask"


def _capability_vault():
    """The token lives in this closure only, never on a module attribute. It is issued once per process, to the
    first caller (NoGraphServer at start); every later call is refused, so no import path hands it out again.
    Limit: in CPython, in-process code can still reach a closure cell (gc.get_referrers, frames, __closure__);
    this stops casual and accidental use, not a determined in-process attacker (D-085)."""
    held = []

    def issue() -> str:
        """The running server's decision capability: issued once per process, memory only."""
        if held:
            raise PermissionError("The decision capability was already issued in this process.")
        held.append(secrets.token_urlsafe(32))
        return held[0]

    def token_matches(capability) -> bool:
        return bool(held) and type(capability) is str and hmac.compare_digest(capability, held[0])

    def holds(capability, environment=None, store=None) -> bool:
        """The capability AND this process holds the broker pipe of THIS store's own state folder (Codex reviews of
        d45f1036 #3 and 313b07ae #2): a process that issued itself a token, or serves a broker for another state
        folder, decides nothing for the real store. store: an owner's own file, checked against the served folder."""
        return token_matches(capability) and _serves(environment, store)

    def is_broker(environment=None) -> bool:
        return bool(held) and _serves(environment)
    return issue, token_matches, holds, is_broker


_SERVED = set()   # the state folders whose broker pipe this process created (FIRST_PIPE_INSTANCE succeeded)


# D-085 broker; reads only ArchHub's own fixed state folder, never a caller path
def _serves(environment=None, store=None) -> bool:
    """True when this process created the broker pipe for exactly this state folder (one identity: canonical_path,
    Codex review of e7769bce #1). store: an owner's file, which lives in <state>/settings/; its state folder must
    EQUAL a served one (an ancestor grants nothing)."""
    if store is not None:
        store = Path(store)
        return store.parent.name.lower() == "settings" and canonical_path(store.parent.parent) in _SERVED
    return canonical_path(state_directory(os.environ if environment is None else environment)) in _SERVED
open_decision_capability, _token_matches, _holds_capability, _is_broker = _capability_vault()


def _seal(row, environment=None) -> str:
    decided = (row.get("record") or {}).get("decided")
    material = json.dumps([row.get("id"), row.get("input_digest"), row.get("asker"), row.get("replay"), decided,
                           row.get("status"), row.get("at"), row.get("script_binding")], sort_keys=True, default=str)
    return hmac.new(_SEAL_KEY, material.encode("utf-8"), hashlib.sha256).hexdigest()


def _sealed(row, environment=None) -> bool:
    """True when this process (the running server) sealed this row as it now stands; any other writer's row, or one
    changed since (status, decision, time, held call), is not. An approved status needs an approved decision."""
    try:
        decided = (row.get("record") or {}).get("decided") or {}
        if row.get("status") in ("approved", "releasing") and decided.get("outcome") != "approved":
            return False
        return type(row.get("seal")) is str and hmac.compare_digest(row["seal"], _seal(row))
    except (ValueError, TypeError):
        return False


def _open_permit(row, environment=None) -> None:
    environment = os.environ if environment is None else environment
    with _PERMITS_LOCK:
        # The card's own time, as at build-20261207-1836-0b5c1c3: approving never resets or extends a permit's age.
        _PERMITS[row["id"]] = {"digest": row["input_digest"], "asker": row.get("asker"),
                               "at": float(row.get("at") or 0), "snapshot": row.get("permit_snapshot"),
                               "row": row, "revision": _tools_version_floor(_settings_dir(environment)),
                               "state": canonical_path(state_directory(environment))}


def _listed_in_group(environment, hold_id, digest, snapshot) -> bool:
    """A permit Approve all gave: its frozen pair must still be a member of the group it was given on."""
    if snapshot is None:
        return True
    if snapshot.get("id") != hold_id or snapshot.get("digest") != digest:
        return False
    try:
        groups = _read_holds(_ask_path(environment)).get("groups") or {}
    except OSError:
        return False
    return {"id": hold_id, "input_digest": digest} in ((groups.get(snapshot.get("group")) or {}).get("members") or [])


def _take_permit_here(digest, asker, card=None, environment=None, *, _reservation=None) -> bool:
    """The server's own take: one approved permit for this exact asker and input, once, within its expiry."""
    if not isinstance(asker, dict) or not asker.get("session"):
        return False
    environment = os.environ if environment is None else environment
    expires_before = time.time() - APPROVAL_NODE["params"]["expire_seconds"]
    with _PERMITS_LOCK:
        for hold_id, permit in list(_PERMITS.items()):
            if card is not None and hold_id != card:
                continue
            if (permit["digest"] == digest and permit["asker"] == asker and permit["at"] > expires_before
                    and _listed_in_group(environment, hold_id, digest, permit.get("snapshot"))):
                _PERMITS.pop(hold_id)
                if _reservation is not None:
                    _reservation.append((_PERMITS, hold_id, permit))
                elif (permit.get("row", {}).get("replay") or {}).get("kind") == "permit":
                    _NATIVE_ADMISSIONS[hold_id] = permit
                return True
    return False


def _take_native_admission_here(event, asker, environment, *, _reservation=None) -> bool:
    """Consume the outer permit's execution receipt once, matching its original fingerprint and scope."""
    from .native_workshop_profile import SERVER_NAME
    if not isinstance(event, dict) or not isinstance(asker, dict) or not asker.get("session"):
        return False
    # Only this server's namespace is equivalent to the native tool it actually dispatches.
    outer = {**event, "tool": "mcp__" + SERVER_NAME + "__" + str(event.get("tool") or "")}
    revision = _tools_version_floor(_settings_dir(environment))
    expires_before = time.time() - APPROVAL_NODE["params"]["expire_seconds"]
    with _PERMITS_LOCK:
        for hold_id, permit in list(_NATIVE_ADMISSIONS.items()):
            if permit["at"] <= expires_before or permit["revision"] != revision:
                _NATIVE_ADMISSIONS.pop(hold_id)
                continue
            row = permit["row"]
            material = row.get("material") or {}
            candidate = dict(outer)
            if "standing_revision" in material:
                candidate["_standing_revision"] = material["standing_revision"]
            if (permit["state"] == canonical_path(state_directory(environment))
                    and permit["asker"] == asker and _replay_bound(row)
                    and _call_digest(candidate, material["action"], row["rule"]) == permit["digest"]
                    and _listed_in_group(environment, hold_id, permit["digest"], permit.get("snapshot"))):
                _NATIVE_ADMISSIONS.pop(hold_id)
                if _reservation is not None:
                    _reservation.append((_NATIVE_ADMISSIONS, hold_id, permit))
                return True
    return False


def _take_native_admission(event, asker, environment) -> bool:
    if _is_broker(environment):
        return _take_native_admission_here(event, asker, environment)
    reply = _broker_call(environment, {"op": "take_native_admission", "event": event, "asker": asker})
    if reply and reply.get("_app_busy"):
        return _PIPE_BUSY
    if reply and reply.get("_server_untrusted"):
        return _PIPE_UNTRUSTED
    return bool(reply and reply.get("taken") is True)


# ---- the broker pipe: held calls only (plain allow/refuse never leave the hook) -----------------------------------
_PIPE_PREFIX = "\\\\.\\pipe\\ArchHub-decisions-"
_FIRST_PIPE_INSTANCE = 0x00080000
_WRITE_DAC = 0x00040000
_OVERLAPPED_PIPE = 0x40000000   # FILE_FLAG_OVERLAPPED
_PIPE_PATIENCE = 2000           # ms one connection may take per step before it is dropped (client and server)
APP_NOT_RUNNING = "Open ArchHub to approve this; nothing was held while the app is closed."
APP_BUSY = "ArchHub could not answer this call; this call did not run. Run the same call again."
APP_UNVERIFIED = "Decision pipe server identity could not be verified as ArchHub; refused. This call did not run."


class _PipeBusy:
    # Existing boolean callers must never treat transport contention as an approval.
    def __bool__(self):
        return False


_PIPE_BUSY = _PipeBusy()
_PIPE_UNTRUSTED = _PipeBusy()


def _pipe_name(environment) -> str:
    return _PIPE_PREFIX + hashlib.sha256(canonical_path(state_directory(environment)).encode("utf-8")).hexdigest()[:24]


_CLIENT_RIGHTS = (0x120089 | 0x120116) & ~0x4   # FILE_GENERIC_READ|WRITE without FILE_CREATE_PIPE_INSTANCE
# what a client asks for: FILE_READ_DATA | FILE_WRITE_DATA | FILE_READ_ATTRIBUTES | FILE_WRITE_ATTRIBUTES | SYNCHRONIZE
_CLIENT_ACCESS = 0x1 | 0x2 | 0x80 | 0x100 | 0x100000


def _owner_only(mask=0x1F01FF):
    import win32api, win32con, win32security
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    sid = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
    dacl = win32security.ACL()
    dacl.AddAccessAllowedAce(win32security.ACL_REVISION, mask, sid)   # his own SID only
    descriptor = win32security.SECURITY_DESCRIPTOR()
    descriptor.SetSecurityDescriptorOwner(sid, 0)
    descriptor.SetSecurityDescriptorDacl(1, dacl, 0)
    attributes = win32security.SECURITY_ATTRIBUTES()
    attributes.SECURITY_DESCRIPTOR = descriptor
    return attributes, sid, dacl


_PIPE_INSTANCES = 4   # all made at start and reused; the pipe's maximum, so nobody can add one


class _PipeFairness:
    """Per client process, keyed (pid, creation time): one connection at a time, and a pause after a stall that
    doubles with each repeat stall (2 s, 4 s ... 64 s), so processes that only stall stop taking the two instances
    from his hook's turns. A whole exchange clears the record."""

    def __init__(self):
        self._lock = threading.Lock()
        self.busy, self.cool, self.strikes = set(), {}, {}

    def admit(self, key) -> bool:
        with self._lock:
            if key in self.busy or self.cool.get(key, 0) > time.monotonic():
                return False
            self.busy.add(key)
            return True

    def served(self, key):
        with self._lock:
            self.strikes.pop(key, None)

    def stalled(self, key):
        with self._lock:
            strikes = self.strikes[key] = self.strikes.get(key, 0) + 1
            self.cool[key] = time.monotonic() + _PIPE_PATIENCE / 1000 * 2 ** min(strikes - 1, 5)

    def release(self, key):
        with self._lock:
            self.busy.discard(key)
            if len(self.cool) > 256:   # forget pauses that are over
                now = time.monotonic()
                self.cool = {k: v for k, v in self.cool.items() if v > now}
                self.strikes = {k: v for k, v in self.strikes.items() if k in self.cool}


def _within_deadline(handle, overlapped, timeout_ms=None) -> bool:
    """Wait for one overlapped pipe step up to _PIPE_PATIENCE. Too slow: cancel it and WAIT until the cancellation
    completes (Codex review of e7769bce #2), so the handle can be reset and the OVERLAPPED reused safely."""
    import win32event, win32file, pywintypes
    timeout_ms = _PIPE_PATIENCE if timeout_ms is None else timeout_ms
    if win32event.WaitForSingleObject(overlapped.hEvent, timeout_ms) == win32event.WAIT_OBJECT_0:
        return True
    win32file.CancelIo(handle)
    try:
        win32file.GetOverlappedResult(handle, overlapped, True)   # returns once the cancelled step has ended
        return True   # completion won the cancellation race: delivery is possible, never restore that permit
    except pywintypes.error as cancelled:
        if cancelled.winerror != 995:   # ERROR_OPERATION_ABORTED is the expected end of a cancelled step
            logging.getLogger(__name__).info("Decision pipe step ended: %s", cancelled)
    return False


def _finish_pipe_take(reservation, delivered):
    """A reserved permit is unavailable until the reply's OS write completes or is certainly cancelled."""
    with _PERMITS_LOCK:
        for owner, hold_id, permit in reservation:
            if delivered:
                if owner is _PERMITS and (permit.get("row", {}).get("replay") or {}).get("kind") == "permit":
                    _NATIVE_ADMISSIONS[hold_id] = permit
            elif permit["at"] > time.time() - APPROVAL_NODE["params"]["expire_seconds"]:
                owner[hold_id] = permit   # exact object, binding and original expiry; never re-open/re-date it


def _broker_read_decision(request, environment):
    """Warm admission for routine work: the same decide() as the hook, with nothing taken, asked or replayed.

    It never accepts an Approve. A read gets whatever decide() says; anything else only a plain allow, else the
    native launcher runs its local Python path, as it does for oversized requests and older servers.
    """
    with _one_decision(warm=True):
        return _warm_decision(request, environment) if _rule_files() == _LOADED_RULES else {}


def _warm_decision(request, environment):
    payload, vendor = request.get("payload"), request.get("vendor")
    if type(payload) is not dict or vendor not in ("codex", "claude", "claude-code", "gemini", "gemini-cli"):
        return {}
    if ("approval" in payload or payload.get("hook_event_name", "PreToolUse") not in ("PreToolUse", "BeforeTool")
            or not any(isinstance(payload.get(key), str) and payload[key] for key in ("tool_name", "tool", "toolName"))
            or not any(key in payload for key in ("tool_input", "args", "toolArgs", "input"))):
        return {}
    event = normalize(payload, _ALIAS.get(vendor, vendor))
    action = classify(event, environment)[0]
    if action != "read":
        data = event["input"]
        # Without the agent's folder a relative path would be read against ArchHub's; a variable in the call may
        # hold something else in ArchHub than in the agent; a send out of his account is the hook's to judge.
        if (not isinstance(payload.get("cwd"), str) or not payload["cwd"] or not isinstance(data, dict)
                or any(re.search(r"\$|%\w+%", str(data.get(key) or "")) for key in
                       ("command", "cmd", "file_path", "path", "filePath", "notebook_path", "workdir"))
                or action in ("send", "publish")
                and _leaves_his_account(action, event["tool"], data, event.get("cwd") or "")):
            return {}
    result = decide(payload, vendor, environment=environment, _read_broker=True)
    return {} if result.get("_cold_required") else {"decision": render(result, vendor)}


def serve_decisions(environment=None, capability=None) -> str:
    """Start the held-call broker in the running server: a named pipe whose first instance uses
    FILE_FLAG_FIRST_PIPE_INSTANCE (if another process already holds the name, ArchHub's broker fails to start: a
    visible denial of service, never a shared pipe and never an approval), maximum instances fixed and all created
    here, a DACL for his own SID with no create-instance right, local clients only. It answers "take my permit"
    from _PERMITS and admits read-only hook requests without a cold Python process per call. Only a process holding
    this pipe decides, and only for this state folder (_SERVED).
    Reads and writes on each connection have deadlines, so an idle client never holds an instance."""
    import win32file, win32pipe, pywintypes
    environment = os.environ if environment is None else environment
    if not _token_matches(capability):
        raise PermissionError("Only ArchHub's running app serves decisions.")
    name = _pipe_name(environment)
    attributes, _sid, _dacl = _owner_only()

    import win32event
    ordinary_slots = threading.BoundedSemaphore(_PIPE_INSTANCES - 1)

    def instance(first):
        # the first handle also gets WRITE_DAC (0x40000), so the server can drop the create-instance right after;
        # every instance is overlapped, so each read and write has a deadline (Codex review of 313b07ae, #4)
        open_mode = (win32pipe.PIPE_ACCESS_DUPLEX | _OVERLAPPED_PIPE
                     | (_FIRST_PIPE_INSTANCE | _WRITE_DAC if first else 0))
        return win32pipe.CreateNamedPipe(
            name, open_mode, win32pipe.PIPE_TYPE_MESSAGE | win32pipe.PIPE_READMODE_MESSAGE | win32pipe.PIPE_WAIT
            | win32pipe.PIPE_REJECT_REMOTE_CLIENTS, _PIPE_INSTANCES, 65536, 65536, 0, attributes)

    def within(handle, overlapped, started) -> bool:
        """Wait for one overlapped step up to the deadline; cancel it when the client is too slow."""
        if started not in (0, 997, 234):   # done, ERROR_IO_PENDING, ERROR_MORE_DATA
            return False
        return _within_deadline(handle, overlapped)

    def answer(handle, overlapped, ordinary_held):
        buffer = win32file.AllocateReadBuffer(65536)
        started, _ = win32file.ReadFile(handle, buffer, overlapped)
        if not within(handle, overlapped, started):
            raise TimeoutError("the client sent no request in time")
        request = json.loads(bytes(buffer[:win32file.GetOverlappedResult(handle, overlapped, False)]).decode("utf-8"))
        reply = {"taken": False}
        reservation = []
        if type(request) is dict and request.get("op") == "take_permit" and type(request.get("digest")) is str:
            reply["taken"] = _take_permit_here(request["digest"], request.get("asker"), request.get("card"),
                                               environment, _reservation=reservation)
        elif type(request) is dict and request.get("op") == "take_native_admission":
            reply["taken"] = _take_native_admission_here(request.get("event"), request.get("asker"), environment,
                                                         _reservation=reservation)
        elif type(request) is dict and request.get("op") == "decide_tool":
            # A launcher that says it retries is told the turns are taken; it asks again inside its own second.
            reply = {"_busy": True} if request.get("retry") is True else {"_cold_required": True}
            if ordinary_slots.acquire(blocking=False):
                ordinary_held.append(True)
                reply = _broker_read_decision(request, environment)
        delivered = False
        try:
            message = json.dumps(reply).encode("utf-8")
            started, _ = win32file.WriteFile(handle, message, overlapped)
            if not within(handle, overlapped, started):
                raise TimeoutError("the client did not take the answer in time")
            delivered = win32file.GetOverlappedResult(handle, overlapped, False) == len(message)
            if not delivered:
                raise OSError("the decision pipe wrote an incomplete answer")
        finally:
            _finish_pipe_take(reservation, delivered)
        if reservation and request.get("op") == "take_permit":
            _permit_used(environment, reservation[0][1], request["digest"], request.get("asker"))
        # instead of FlushFileBuffers (which waits on the client without end): wait, bounded, for it to close
        try:
            started, _ = win32file.ReadFile(handle, buffer, overlapped)
            if not within(handle, overlapped, started):   # a client that never reads its answer is a stall too
                raise TimeoutError("the client kept the pipe after its answer")
        except pywintypes.error as closed:
            if closed.winerror != 109:   # ERROR_BROKEN_PIPE: the client has its answer and left
                raise

    fairness = _PipeFairness()

    def loop(handle):
        import ctypes
        overlapped = pywintypes.OVERLAPPED()
        overlapped.hEvent = win32event.CreateEvent(None, True, False, None)
        while True:
            key = None
            ordinary_held = []
            try:
                state = win32pipe.ConnectNamedPipe(handle, overlapped)
                if state == 997:   # ERROR_IO_PENDING: wait for a client (no deadline: idle until one comes)
                    win32event.WaitForSingleObject(overlapped.hEvent, win32event.INFINITE)
                client = ctypes.c_ulong(0)
                ctypes.windll.kernel32.GetNamedPipeClientProcessId(int(handle), ctypes.byref(client))
                # A process is its pid AND its creation time: Windows reuses pids, and a new hook must never
                # inherit an old staller's pause.
                facts = _process_facts(client.value)
                candidate = (client.value, facts[3] if facts else None)
                if not fairness.admit(candidate):   # Codex e7769bce #3: one process cannot hold every instance
                    continue
                key = candidate
                answer(handle, overlapped, ordinary_held)
                fairness.served(key)
            except TimeoutError as stalled:
                fairness.stalled(key)
                logging.getLogger(__name__).warning("Decision broker connection dropped: %s", stalled)
            except Exception as failed:  # noqa: BLE001 - whatever one decision raised, this worker stays
                # A failed store/scan must not permanently remove one of the broker's bounded worker slots.
                logging.getLogger(__name__).warning("Decision broker connection dropped: %s", failed)
            finally:
                if ordinary_held:
                    ordinary_slots.release()
                fairness.release(key)
                try:   # per-connection cleanup: the instance is ours again for the next client
                    win32pipe.DisconnectNamedPipe(handle)
                except pywintypes.error as reset:
                    logging.getLogger(__name__).warning("Decision broker reset failed: %s", reset)

    import win32security
    handles = [instance(True)] + [instance(False) for _ in range(_PIPE_INSTANCES - 1)]
    # Every allowed instance now exists (the maximum is reached), and the pipe's DACL drops the create-instance
    # right: no other process can add an instance while ArchHub runs (Codex review of d45f1036, finding 2).
    win32security.SetSecurityInfo(handles[0], win32security.SE_KERNEL_OBJECT,
                                  win32security.DACL_SECURITY_INFORMATION, None, None,
                                  _owner_only(_CLIENT_RIGHTS)[2], None)
    _SERVED.add(canonical_path(state_directory(environment)))
    for handle in handles:
        threading.Thread(target=loop, args=(handle,), daemon=True, name="archhub-decisions").start()
    return name


def _permit_used(environment, card, digest, asker) -> None:
    """The file row follows the server's memory (display only): the permit it held is used."""
    def change(file_path):
        held = _read_holds(file_path)
        for row in held["holds"].values():
            if (card is None or row.get("id") == card) and row.get("input_digest") == digest \
                    and row.get("asker") == asker and row.get("permit_open") is True:
                row["permit_open"] = False
                row["permit_consumed"] = True  # a completed one-time retry may ask for a new approval
                _write_holds(file_path, held)
                return
    try:
        _with_ask_file(environment, change)
    except OSError as busy:
        logging.getLogger(__name__).warning("Permit display not updated: %s", busy)


def _process_facts(pid):
    """(image path, owner SID string, parent pid, creation time) of a process, or None."""
    import ctypes
    from ctypes import wintypes
    import win32api, win32security
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        logging.getLogger(__name__).warning("Decision pipe process facts unavailable (pid %s): process query failed.", pid)
        return None
    try:
        size = wintypes.DWORD(32768)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            logging.getLogger(__name__).warning("Decision pipe image check unavailable (pid %s).", pid)
            return None
        created, gone, kernel, user = (wintypes.FILETIME() for _ in range(4))
        if not kernel32.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(gone), ctypes.byref(kernel),
                                        ctypes.byref(user)):
            logging.getLogger(__name__).warning("Decision pipe parent age check unavailable (pid %s).", pid)
            return None
        token = win32security.OpenProcessToken(int(handle), 0x0008)   # TOKEN_QUERY
        sid = win32security.ConvertSidToStringSid(win32security.GetTokenInformation(token, win32security.TokenUser)[0])

        class _Basic(ctypes.Structure):
            _fields_ = [("ExitStatus", ctypes.c_void_p), ("PebBaseAddress", ctypes.c_void_p),
                        ("AffinityMask", ctypes.c_void_p), ("BasePriority", ctypes.c_void_p),
                        ("UniqueProcessId", ctypes.c_void_p), ("InheritedFromUniqueProcessId", ctypes.c_void_p)]
        basic = _Basic()
        if ctypes.windll.ntdll.NtQueryInformationProcess(handle, 0, ctypes.byref(basic), ctypes.sizeof(basic), None):
            logging.getLogger(__name__).warning("Decision pipe parent pid check unavailable (pid %s).", pid)
            return None
        return (buffer.value, sid, int(basic.InheritedFromUniqueProcessId or 0),
                (created.dwHighDateTime << 32) | created.dwLowDateTime)
    except (OSError, win32api.error) as unreadable:   # a process we cannot read is never trusted
        logging.getLogger(__name__).warning("Decision pipe process image/owner/parent facts unavailable (pid %s): %s", pid, unreadable)
        return None
    finally:
        kernel32.CloseHandle(handle)


def _expected_server():
    """The installed ArchHub server: the base interpreter's pythonw.exe, started by this app's venv pythonw.exe.
    None when this hook does not run from a venv (then no server is trusted)."""
    if sys.prefix == getattr(sys, "base_prefix", sys.prefix):
        return None
    base = Path(getattr(sys, "_base_executable", sys.executable)).with_name("pythonw.exe")
    return canonical_path(base), canonical_path(Path(sys.prefix) / "Scripts" / "pythonw.exe")


# Same-user process impersonation of the permit broker is the named residual of D-085 rev 2. The founder chose
# option C (no Windows Hello, no service boundary), so the boundary is the OS user. The existing SID and pipe checks
# stay as they are.
# D-085 broker; reads only ArchHub's own fixed state folder, never a caller path
def _trusted_server(handle) -> bool:
    """D-085 rev 2: answer only a pipe server that is (1) his own SID, (2) the installed ArchHub server image
    (the base pythonw.exe), (3) whose parent is this app's venv pythonw.exe launcher, still alive and older than it.
    Stops: another user's process, a non-Python impostor, a fake started with python.exe or any other interpreter.
    Does NOT stop: a same-user process that starts the real launcher (venv pythonw.exe) with its own code."""
    import ctypes
    import win32api, win32security
    expected = _expected_server()
    if expected is None:
        logging.getLogger(__name__).warning("Decision pipe image check failed: expected installed interpreter unavailable; refused.")
        return False
    pid = ctypes.c_ulong(0)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)   # windll's GetLastError may already be overwritten
    if not kernel32.GetNamedPipeServerProcessId(ctypes.c_void_p(int(handle)), ctypes.byref(pid)):
        error = ctypes.get_last_error()
        logging.getLogger(__name__).warning("Decision pipe server pid check failed (Windows error %s); identity unavailable; no request sent.", error)
        import pywintypes
        raise pywintypes.error(error, 'GetNamedPipeServerProcessId', 'Server identity unavailable')
    server = _process_facts(pid.value)
    if server is None or canonical_path(server[0]) != expected[0]:
        logging.getLogger(__name__).warning("Decision pipe image check failed (server pid %s, process facts %s); refused.", pid.value, 'unavailable' if server is None else 'mismatch')
        return False
    try:
        own = win32security.OpenProcessToken(win32api.GetCurrentProcess(), 0x0008)
        try:
            own_sid = win32security.ConvertSidToStringSid(win32security.GetTokenInformation(own, win32security.TokenUser)[0])
        finally:
            own.Close()
    except (OSError, win32api.error):
        logging.getLogger(__name__).warning("Decision pipe owner check unavailable (server pid %s); refused.", pid.value)
        return False
    if server[1] != own_sid:
        logging.getLogger(__name__).warning("Decision pipe owner check failed (server pid %s); refused.", pid.value)
        return False
    parent = _process_facts(server[2]) if server[2] else None
    trusted = bool(parent and canonical_path(parent[0]) == expected[1] and parent[1] == server[1] and parent[3] <= server[3])
    if not trusted:
        logging.getLogger(__name__).warning("Decision pipe parent check failed (server pid %s, parent pid %s): launcher image, owner or creation time not verified; refused.", pid.value, server[2])
    return trusted


def _broker_call(environment, request):
    """None: missing server. _server_untrusted: refused identity. _app_busy: unavailable connection/delivery."""
    import win32file, win32pipe, pywintypes
    name = _pipe_name(environment)
    deadline = time.monotonic() + 2 * _PIPE_PATIENCE / 1000
    def remaining():
        return max(0, min(_PIPE_PATIENCE, int((deadline - time.monotonic()) * 1000)))
    while True:
        if not remaining():
            return {"_app_busy": True}
        try:
            # individual rights only: GENERIC_WRITE carries FILE_CREATE_PIPE_INSTANCE, which the pipe's DACL refuses
            handle = win32file.CreateFile(name, _CLIENT_ACCESS, 0, None, win32file.OPEN_EXISTING, _OVERLAPPED_PIPE,
                                          None)
        except pywintypes.error as closed:
            if closed.winerror == 231 and remaining():   # no request delivered: safe to wait/retry within budget
                try:
                    win32pipe.WaitNamedPipe(name, max(1, remaining()))
                except pywintypes.error as still:
                    logging.getLogger(__name__).info("Decision pipe still busy: %s", still)
                continue
            if closed.winerror in (231, 121):
                return {"_app_busy": True}
            logging.getLogger(__name__).info("No ArchHub decision pipe: %s", closed)   # "open ArchHub to approve"
            return None
        try:
            trusted = _trusted_server(handle)
            if not trusted:
                win32file.CloseHandle(handle)
                return {"_server_untrusted": True}
            win32pipe.GetNamedPipeHandleState(handle)
            win32pipe.SetNamedPipeHandleState(handle, win32pipe.PIPE_READMODE_MESSAGE, None, None)
            break
        except pywintypes.error as disconnected:
            win32file.CloseHandle(handle)
            if disconnected.winerror in (109, 232, 233) and remaining():
                time.sleep(min(.01, remaining() / 1000))
                continue   # no WriteFile was attempted: retrying cannot duplicate a take
            logging.getLogger(__name__).warning("Decision pipe connection ended before request; server verification/connection unavailable (Windows error %s); call did not run.", disconnected.winerror)
            return {"_app_busy": True}
    try:
        if not remaining():
            return {"_app_busy": True}
        import win32event
        overlapped = pywintypes.OVERLAPPED()   # every client step has the same deadline (Codex e7769bce #2)
        overlapped.hEvent = win32event.CreateEvent(None, True, False, None)
        started, _ = win32file.WriteFile(handle, json.dumps(request).encode("utf-8"), overlapped)
        if started not in (0, 997) or not _within_deadline(handle, overlapped, remaining()):
            raise TimeoutError("the decision pipe took no request in time")
        win32file.GetOverlappedResult(handle, overlapped, False)
        buffer = win32file.AllocateReadBuffer(65536)
        started, _ = win32file.ReadFile(handle, buffer, overlapped)
        if started not in (0, 997, 234) or not _within_deadline(handle, overlapped, remaining()):
            raise TimeoutError("the decision pipe gave no answer in time")
        reply = json.loads(bytes(buffer[:win32file.GetOverlappedResult(handle, overlapped, False)]).decode("utf-8"))
        return reply if type(reply) is dict else None
    except (pywintypes.error, ValueError, TimeoutError) as failed:
        logging.getLogger(__name__).warning("Decision pipe failed: %s", failed)
        return {"_app_busy": True}
    finally:
        win32file.CloseHandle(handle)


_ASK_TITLES = {"send": "Send", "publish": "Post", "delete": "Delete", "write": "Edit",
               "shell": "Run a command", "screen": "Use the screen"}
_ASK_VENDORS = {"claude-code": "Claude", "codex": "Codex", "gemini-cli": "Gemini",
                "antigravity": "Gemini", "opencode": "OpenCode"}


def _call_digest(event, action, rule, *, replay=None) -> str:
    data = event["input"] if isinstance(event["input"], dict) else {"value": event["input"]}
    # cwd: the folder the call runs in decides how it is classified, so a permit binds to it (Codex 313b07ae #3)
    material = {"vendor": event.get("vendor") or "", "session": event.get("session") or "",
                "tool": event["tool"], "action": action, "rule": rule, "input": data,
                "cwd": str(event.get("cwd") or "")}   # its text: never resolved before the card (84e076a2c751 sweep)
    if replay is not None:
        material["replay"] = replay
    if "_standing_revision" in event:
        material["standing_revision"] = event["_standing_revision"]
    raw = json.dumps(material, sort_keys=True, default=str, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _ask_who(event, data) -> str:
    if event.get("session") == "archhub-remote-relay":
        return "Remote agent"
    named = _ASK_VENDORS.get(event.get("vendor") or "")
    if named:
        return named
    connector = data.get("connector") if isinstance(data, dict) else ""
    if not connector:
        return "This run"
    try:
        from .host_exec import _LABELS
    except ImportError:
        return str(connector)
    return str(_LABELS.get(str(connector), connector))


def _disclosed(data, tool='', node_from_server=False):
    """Where Darwish's meeting content goes (meeting.join: the transcript's model route and the speech service),
    always worked out here by meeting_destinations from the route and class: never text the caller supplied.
    A node shape counts only when the server built it (the canvas run's own replay), never from a call's input."""
    if not isinstance(data, dict):
        return None
    node = data.get('node')
    if node_from_server and isinstance(node, dict) and node.get('type') == 'daily.meeting_join':  # canvas Run card
        feeds = data.get('feeds') if isinstance(data.get('feeds'), dict) else {}
        acting = {**(node.get('params') or {}), **{k: v for k, v in feeds.items() if v not in (None, '')}}
    elif re.sub(r'[^a-z]', '', str(tool).lower()).endswith('meetingjoin'):  # the gate or the agent tool
        acting = data
    else:
        return None
    from urllib.parse import urlsplit
    from .daily_work_nodes import meeting_destinations
    link = urlsplit(str(acting.get('link') or '').strip())
    # Host and meeting id tell two meetings apart; the query (passcode) stays off the card.
    fragment = link.fragment.split('?')[0]  # Teams puts the meeting id after #, its passcode after ?
    meeting = 'Meeting: %s%s%s' % (link.netloc, link.path.rstrip('/'), '#' + fragment if fragment else '')
    try:
        return meeting + '\n' + meeting_destinations({k: v for k, v in acting.items() if k != 'sends'})['sends']
    except PermissionError as refused:
        return meeting + '\nRefused: %s' % refused


def _ask_text(action, data, tool='', node_from_server=False):
    if _disclosed(data, tool, node_from_server):
        return _disclosed(data, tool, node_from_server), 'Where the meeting goes'
    if isinstance(data, dict) and isinstance(data.get('node'), dict) and isinstance(data.get('feeds'), dict):
        if data['node'].get('type') == 'daily.ifc_check_bcf':
            params = data['node'].get('params', {})
            naming = params.get('_assigned_bcf')
            if naming:
                return '\n'.join(('Proposed output: ' + params['bcf_path'], 'Assigned container: ' + naming['container'],
                                  'Container revision: ' + naming['revision'], 'Naming annex: ' + naming['annex'] + ' ' + naming['edition'])), 'Create BCF'
        if data['node'].get('type') == 'revit.create_sheets':
            request = data['node'].get('params', {}).get('_sheet_effect') or {}
            target = request.get('sheet_target') or {}
            rows = request.get('rows') or []
            return '\n'.join(['Model: ' + str(target.get('path') or target.get('document') or ''),
                              'Title block: ' + (request.get('title_block') or 'None'),
                              *[str(row.get('number', '')) + '  ' + str(row.get('name', '')) for row in rows]]), 'Create sheets'
        if data['node'].get('type') == 'revit.set_parameter_by_name':
            request = data['node'].get('params', {}).get('_param_effect') or {}
            ids = [str(row.get('id', '')) for row in request.get('elements') or [] if isinstance(row, dict)]
            target = request.get('model_target') or {}
            return '\n'.join(('Model: ' + str(target.get('path') or target.get('document') or ''),
                              'Parameter: ' + str(request.get('name', '')),'New value: ' + str(request.get('value', '')),
                              'Elements: ' + ', '.join(ids))), 'Write parameter'
        if data['node'].get('type') == 'revit.renumber_rename':
            from .nodeslib_v2_engines import index_format
            request = data['node'].get('params', {}).get('_renumber_effect') or {}
            target = request.get('model_target') or {}
            rows = [row for row in request.get('elements') or [] if isinstance(row, dict)]
            # The exact new number and name each element gets, in the order Revit applies them.
            return '\n'.join(['Model: ' + str(target.get('path') or target.get('document') or ''),
                              *[str(row.get('id', '')) + '  number: ' + index_format(request.get('number_pattern', ''), n)
                                + '  name: ' + index_format(request.get('name_pattern', ''), n)
                                for n, row in enumerate(rows, 1)]]), 'Renumber / rename'
        if data['node'].get('type') == 'autocad.verb' and data['node'].get('params', {}).get('_acad_effect'):
            request = data['node']['params']['_acad_effect']
            target = request.get('drawing_target') or {}
            shown = {'color': 'Colour index', 'linetype': 'Linetype', 'lineweight': 'Lineweight'}
            return '\n'.join(['Drawing: ' + str(target.get('path') or target.get('document') or ''),
                              'Layer: ' + str(request.get('name', '')),
                              *[label + ': ' + str(request[key]) for key, label in shown.items()
                                if request.get(key) not in (None, '')]]), str(request.get('pending_write', {}).get('operation', 'AutoCAD layer'))
        if data['node'].get('type') == 'revit.export_dwg':
            request = data['node'].get('params', {}).get('_dwg_effect') or {}
            return '\n'.join(('Source: ' + str(request.get('document', '')),
                               'New folder: ' + str(request.get('path', '')),
                               'DWG version: ' + str(request.get('version', '')),
                               'Setup: ' + (request.get('setup') or 'Revit default'),
                               'Views: ' + ', '.join(map(str, request.get('views', []))))), 'DWG export'
        if data['node'].get('type') == 'revit.export_ifc':
            request = data['node'].get('params', {}).get('_ifc_effect') or {}
            versions = {'IFC4RV': 'IFC4 (Reference View)', 'IFC2x3CV2': 'IFC2x3 (Coordination View 2)',
                        'IFC4x3RV': 'IFC4.3 (Reference View)', 'IFC4DTV': 'IFC4 (Design Transfer View)',
                        'IFC4x3DTV': 'IFC4.3 (Design Transfer View)'}
            views = request.get('views') or []
            return '\n'.join(('Source: ' + str(request.get('document', '')),
                              'Destination: ' + str(request.get('path', '')),
                              'Format: ' + versions.get(request.get('version'), str(request.get('version', ''))),
                              'Setup: ' + ('Named: ' + request['setup'] if request.get('setup') else 'Revit default'),
                              'Views: ' + (', '.join(str(view) for view in views) if views else 'Entire model'))), 'IFC export'
        return json.dumps({'parameters': data['node'].get('params'), 'inputs': data['feeds']}, ensure_ascii=False, indent=2), 'Parameters to run'
    if action not in ("send", "publish") or not isinstance(data, dict):
        return "", ""
    label = "Text to post" if action == "publish" else "Text to send"
    sources = [data]
    arguments = data.get("arguments")
    if isinstance(arguments, dict):
        sources.append(arguments)
    for source in sources:
        for key in ("text", "body", "content", "message", "query"):
            held = source.get(key)
            if isinstance(held, str) and held:
                return held, label
    return "", label


# What a held effect will do, carried on its approval so the card shows it: where it goes, the words, the files.
_TO_KEYS = ("to", "recipient", "recipients", "cc", "channel", "channel_id", "chat_id", "room", "thread", "page",
            "platform", "provider", "account", "handle", "repo", "repository", "remote", "url", "destination")
_TEXT_KEYS = ("text", "body", "content", "message", "caption", "post", "status", "comment", "description", "query")
_FILE_KEYS = ("attachments", "attachment", "files", "media", "media_urls", "images", "image", "image_path", "video")
_RUN_KEYS = ("command", "cmd", "script", "code")
NOTHING_TO_REVIEW = "Nothing to review: the request carried no content"


def _payload_sources(data) -> list:
    sources = [data] if isinstance(data, dict) else []
    for key in ("arguments", "input", "params"):
        inner = data.get(key) if isinstance(data, dict) else None
        if isinstance(inner, dict):
            sources.extend(_payload_sources(inner))
    for key in ('commands', 'calls'):
        for inner in data.get(key, []) if isinstance(data, dict) and isinstance(data.get(key), list) else []:
            sources.extend(_payload_sources(inner))
    return sources


def _git(folder, *arguments) -> str:
    try:
        # core.fsmonitor=false: a repository-local fsmonitor hook would run code inside the policy decision
        done = subprocess.run(["git", "-C", folder or ".", "-c", "core.fsmonitor=false", *arguments], capture_output=True, text=True,
                              creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def _git_push_payload(command: str, cwd: str, git=True) -> dict:
    """Where a held push goes (repository and branch) and the commits that would leave, read from the repo.
    git=False reads only the command's own words (remote and branch) and starts no process."""
    _git = globals()["_git"] if git else (lambda *arguments: "")
    folder, push = cwd, None
    for part in _commands(command):
        moved = re.match(r"^(?:cd|Set-Location|pushd)\s+(?:/d\s+)?(\S+)$", part, re.I)
        if moved:
            folder = _cd_target(moved.group(1), folder)
        push = push or re.match(r"^git(" + _GIT_GLOBALS + r")\s+push\b(.*)$", part)
        if push:
            folder = (re.findall(r"-C\s+(\S+)", push.group(1)) or [folder])[-1]
            break
    words = [w for w in (push.group(2) if push else "").split() if not w.startswith("-") and ">" not in w]
    remote = words[0] if words else "origin"
    ref = words[1] if len(words) > 1 else _git(folder, "rev-parse", "--abbrev-ref", "HEAD") or "HEAD"
    branch, local = ref.split(":")[-1], ref.split(":")[0] or "HEAD"
    url = _git(folder, "remote", "get-url", remote) if folder else ""
    named = _GITHUB.search(url) or re.search(r"([\w.-]+?)(?:\.git)?/?$", url or remote)
    repository = (named.group(2) if named and named.re is _GITHUB else named.group(1)) if named else remote
    payload = {"to": "%s, branch %s" % (repository, branch), "textLabel": "Commits to publish",
               "undo": "No. Pushed commits stay on the remote; a new commit can revert them."}
    listed = _git(folder, "log", "--oneline", "-20", "%s/%s..%s" % (remote, branch, local)) if folder else ""
    if listed:  # what leaves: the commits the remote does not have yet
        payload["text"] = listed
        count = len(listed.splitlines())
        payload["what"] = "Push %d commit%s to %s %s" % (count, "" if count == 1 else "s", repository, branch)
    else:
        payload["what"] = "Push to %s %s" % (repository, branch)
    return payload


def _delete_payload(command: str, cwd: str) -> dict:
    """What a held delete removes: its paths, how many items and how many bytes (walk bounded like _generated_shell)."""
    paths, by_name = [], []
    for raw in _delete_targets(command, cwd):  # the card lists both readings; only the native one is measured
        native = _native_reading(raw, cwd, os.environ)
        paths.append(native if native is not None else _resolve_target(raw, cwd, os.environ))
        if native is not None:
            by_name.append(_resolve_target(raw, cwd, os.environ))
    paths += by_name
    if not paths:
        return {}
    limit, seconds = _SHELL_WALK
    deadline, items, size, whole = time.monotonic() + seconds, 0, 0, True
    folders = []
    for path in paths:
        if path in by_name or _remote_drive(path):  # never probed: listed by name only, size unknown
            whole = False
            continue
        try:
            if path.is_dir() and not path.is_symlink() and not _junction(path):
                folders.append(path)
            elif path.exists():
                items, size = items + 1, size + path.lstat().st_size
        except OSError:
            whole = False
    while folders and whole:
        try:
            with os.scandir(folders.pop()) as entries:
                for entry in entries:
                    items += 1
                    if items > limit or time.monotonic() > deadline:
                        whole = False
                        break
                    if entry.is_dir(follow_symlinks=False) and not _junction(entry):
                        folders.append(entry.path)
                    else:
                        size += entry.stat(follow_symlinks=False).st_size
        except OSError:
            whole = False
    amount = next("%.1f %s" % (size / 1024 ** power, unit) for power, unit in ((3, "GB"), (2, "MB"), (1, "KB"), (0, "B"))
                  if size >= 1024 ** power or power == 0)
    counted = "%d item%s, %s" % (items, "" if items == 1 else "s", amount) if whole else "at least %d items" % min(items, limit)
    more = " and %d more" % (len(paths) - 1) if len(paths) > 1 else ""
    return {"target": "\n".join(map(str, paths)), "what": "Delete %s%s (%s)" % (paths[0].name or paths[0], more, counted)}


def _command_summary(command: str) -> str:
    """A short action and target; the command itself stays in the disclosure."""
    words = re.findall(r'"[^"\n]*"|\'[^\'\n]*\'|[^\s;&|]+', str(command))
    words = [word.strip('"\'') for word in words]
    if not words:
        return "Run the requested command"
    label = lambda value: re.sub(r"[_-]+", " ", re.split(r"[\\/]", value)[-1].removesuffix('.py').removesuffix('.cjs').removesuffix('.ps1')).removeprefix('test ')
    for index, word in enumerate(words):
        if word == '--test' or re.fullmatch(r'pytest(?:\.exe)?', word):
            target = next((part for part in words[index + 1:] if not part.startswith('-')), '')
            return "Run tests" + (" for " + label(target) if target else "")
    if words[0].lower() in ('npm', 'npm.cmd', 'pnpm', 'yarn'):
        action = words[2] if len(words) > 2 and words[1] == 'run' else words[1] if len(words) > 1 else ''
        return 'Build ' + label(action.removeprefix('build').lstrip(':') or 'project') if action.startswith('build') else 'Run ' + label(action.replace(':', ' '))
    program = re.split(r'[\\/]', words[0])[-1].removesuffix('.exe')
    script = next((word for word in words[1:] if re.search(r'\.(py|cjs|mjs|js|ps1)$', word)), '')
    return 'Run ' + (label(script) if script else program) + (' and the remaining requested steps' if re.search(r'&&|;|\|', command) else '')


_MODEL_NAME_KEYS = ('model_name', 'model', 'document_name', 'document', 'host_document',
                    'host_document_title', 'host_document_path', 'document_path', 'model_path')


def ask_payload(event, action, data, *, git=True, script_binding=None) -> dict:
    """The held effect's own content, secrets removed: to (where it goes), text, files, target, run (a command).
    `missing` names what is absent when the request carried nothing to review. git=False never starts git: a card
    that is listed or read is never worked out again from the repository (it is stored when the card is made)."""
    from .agent_work import redact
    sources, payload = _payload_sources(data), {"action": action}

    def pick(keys):
        return next((src[k] for src in sources for k in keys if src.get(k) not in (None, "", [], {})), None)

    tool = str(event.get('tool') or '').split('__')[-1]
    document = (event.get('_session_document') or (None, ''))[0] or {}
    properties = document.get('properties') or {}
    from .host_brokers import _LAST_DOCUMENT
    host = 'revit' if 'revit' in str(event.get('tool') or '').casefold() else str(pick(('host', 'application')) or '').casefold()
    port = pick(('port', 'host_port'))
    reported = [title for (service, number, _pid), title in list(_LAST_DOCUMENT.items())
                if service.casefold() == host and (port is None or str(number) == str(port)) and title]
    # Display facts only: no host probes, and no guess between several open hosts.
    host_title = reported[0] if len(set(reported)) == 1 else ''
    context_sources = [*sources, properties]
    def name(keys):
        return next((_card_value(src.get(key)) for src in context_sources for key in keys if _card_value(src.get(key))), '')
    model = name(_MODEL_NAME_KEYS + (('path', 'file_path') if 'open_document' in tool else ()))
    if model and re.search(r'[\\/]', model):
        model = re.split(r'[\\/]', model)[-1]
    model = model or _card_value(host_title)
    if script_binding:
        model = script_binding['document']['title']
    view = name(('view_name', 'view', 'active_view_name'))

    for key, aliases in (("project", ("project_name", "project")), ("why", ("why", "intent", "purpose")),
                         ("steps", ("steps", "how")), ("effect", ("effect",))):
        value = pick(aliases)
        if value is not None:
            payload[key] = value

    # Destination = platform + account + where (channel, recipient, repo, url), each named once.
    parts = [pick(keys) for keys in (("platform", "provider"), ("account", "handle"), _TO_KEYS[:10] + _TO_KEYS[14:])]
    parts = [", ".join(map(str, part)) if isinstance(part, list) else str(part) for part in parts if part is not None]
    if parts:
        payload["to"] = " · ".join(dict.fromkeys(parts))
    disclosed = _disclosed(data, (event or {}).get("tool", "") if isinstance(event, dict) else "")
    if disclosed:  # the node names where its content goes: that is the destination the card shows, in full
        payload["to"] = disclosed
        payload["text"] = disclosed
    if isinstance(event, dict) and event.get("tool") and _public_post({"tool": event["tool"], "input": data or {}}):
        # The card names where it would appear: the destination the call gives, else the posting service itself.
        pieces = str(event["tool"]).split("__")
        service = pieces[1] if len(pieces) >= 3 else str(_draft_action(event["tool"], data) or event["tool"])
        payload["to"] = payload.get("to") or "%s (public)" % service
        payload["what"] = "Post to " + payload["to"]
    connector = next((str(src.get("connector")) for src in sources if src.get("connector")), "")
    if connector and not connector.startswith("mcp:"):
        payload["via"] = connector
    subject = pick(("subject", "title"))
    if subject is not None and action in ("send", "publish"):
        payload["subject"] = str(subject)
    text = pick(_TEXT_KEYS)
    if isinstance(text, str):
        payload["text"] = text
    files = pick(_FILE_KEYS)
    if files is not None:
        files = files if isinstance(files, list) else [files]
        payload["files"] = [str(f.get("name") or f.get("path") or f.get("url") or "") if isinstance(f, dict) else str(f)
                            for f in files][:20]
    target = pick(("file_path", "path", "filePath", "notebook_path", "host", "document"))
    if target is not None and action in ("write", "delete"):
        payload["target"] = str(target)
    if action == "write" and isinstance(pick(("old_string",)), str):
        payload["change"] = "- " + pick(("old_string",))[:1500] + "\n+ " + str(pick(("new_string",)) or "")[:1500]
    elif action == "write" and isinstance(pick(("content",)), str):
        payload["change"] = pick(("content",))[:3000]
    run = pick(_RUN_KEYS)
    if isinstance(run, str):
        payload["run"] = run
        if any(part.startswith("git") and " push" in part for part in _publishes(run)):
            payload.update(_git_push_payload(run, str(event.get("cwd") or ""), git))
        if action == "delete" and git:  # measured once, when the card is made
            payload.update(_delete_payload(run, str(event.get("cwd") or "")))
        elif action == "publish" and git and _line_deletes(run):
            # the delete runs first and cannot be taken back: the card says it first, then names the push or post
            removed = _delete_payload(run, str(event.get("cwd") or "")) or {"what": "Delete files"}
            removed["what"] += ", then " + (payload.get("what") or ("post to %s" % payload["to"] if payload.get("to")
                                                                    else "post"))
            removed["undo"] = "No. A deleted item does not come back from here. " + (
                "After it: " + payload["undo"] if payload.get("undo") else "What is posted is seen at once.")
            payload.update(removed)
    code = '\n\n'.join(src['code'] for src in sources if isinstance(src.get('code'), str))
    if code:
        change = pick(('transaction_name', 'summary', 'description'))
        change = str(change).splitlines()[0][:180] if change else 'Apply the requested model changes'
        revit = ('revit' in str(event.get('tool') or '').lower()
                 or str(pick(('host', 'application')) or '').casefold() == 'revit')
        payload.update(code=code, host='Revit' if revit else pick(('host', 'application')) or '',
                       what=change + (' in ' + model if model else '') + (' / ' + view if view else ''))
        host = payload['host'] or 'the host program'
        exporting = bool(re.search(r'\bExportImage\s*\(', code)) and revit
        payload['effect'] = ('Export an image from ' if exporting else 'Change ') + str(model) + (
            ' / ' + str(view) if view else '') + ' using ' + host + '.'
        payload['undo'] = ('Remove the exported image file if it is no longer needed.' if exporting else
                           'Use ' + host + "'s own undo or recovery, where available.")
        payload.pop('run', None)
    elif re.search(r'(?i)revit.*(?:screenshot|export)', str(event.get('tool') or '')):
        payload.update(host='Revit',
                       effect='Export an image from the named Revit view.',
                       undo='Remove the exported image file if it is no longer needed.')
    for key, value in (('model_name', model), ('view_name', view)):
        if value:
            payload[key] = value
    if not _card_value(payload.get('why')):
        session = event.get('_session_file') or ('', {}, {})
        payload['why'] = (_card_value(session[1].get('title')) or name(('summary', 'intent', 'description', 'transaction_name'))
                          or _card_value(tool.replace('_', ' ')))
    if not payload.get('steps'):
        steps = _command_steps(code or payload.get('run') or '')
        if code and not steps:
            steps = ['Run ' + name for name in dict.fromkeys(re.findall(r'\.([A-Za-z_]\w*)\s*\(', code))][:5]
        payload['steps'] = steps or [tool.replace('_', ' ') + (': ' + str(target) if target else '')]
    if not payload.get("what"):  # the one plain line of what it does
        verb = {"send": "Send", "publish": "Post", "write": "Edit", "delete": "Delete"}.get(action, "Run")
        where = payload.get("to") or (Path(payload["target"]).name if payload.get("target") else "")
        payload["what"] = (verb + (" to " if action in ("send", "publish") else " ") + where) if where else (
            str(pick(('summary', 'description', 'transaction_name')) or _command_summary(payload["run"])) if payload.get("run") else verb)
    if not any(payload.get(key) for key in ("text", "files", "run", "change", "target", "code")):
        payload["missing"] = NOTHING_TO_REVIEW
    payload["undo"] = payload.get("undo") or ("No. A sent message stays sent." if action == "send" else
                       "Others see it at once; Undo removes the copies where the service allows it." if action == "publish" else
                       "No. A deleted item does not come back from here." if action == "delete" else
                       "Not from here: only the file's own history (git, a backup) brings it back." if action == "write" else
                       "Only if the program you run can undo it.")
    if script_binding:
        payload['effect'] = ('The script may change, delete in and save ' + model
                             + ' (' + (script_binding['document']['path'] or 'unsaved') + '). '
                             'It runs on the model as it is when the script starts, including edits made while this card waits. If it saves, those edits are saved too.')
    payload = redact(payload)
    for key in ('project', 'why', 'model_name', 'view_name'):
        value = _card_value(payload.get(key))
        if value:
            payload[key] = value
        else:
            payload.pop(key, None)
    payload['steps'] = [value for step in payload.get('steps', []) if (value := _card_value(step))] if isinstance(payload.get('steps'), list) else payload.get('steps')
    for key in ("text", "run", "change"):
        if isinstance(payload.get(key), str) and len(payload[key]) > 4000:
            payload[key] = payload[key][:4000] + "\n…"
    return payload


_HOLD_NODE_TITLES = {"publish": "Post", "send": "Send", "write": "Edit", "delete": "Delete", "shell": "Run a command"}


def _hold_node(session, action, hold_id, payload, who):
    """The held effect as a node on its agent's session canvas, wired from that agent's step: agent work is
    visible as nodes (spec 4.6). Returns {path, nodeId, taskId} or {} when the agent has no session file."""
    path, task, declaration = session
    if not path or not Path(path).is_file():
        return {}
    from .canvas_documents import edit, free_spot
    from .agent_work import _definitions
    identity = "held-" + hashlib.sha256(hold_id.encode()).hexdigest()[:24]
    params = {"status": "Waiting for your approval", "approval": hold_id}
    for key, name in (("to", "destination"), ("subject", "subject"), ("text", "text"), ("files", "attachments"),
                      ("target", "target"), ("change", "change"), ("run", "command")):
        if payload.get(key):
            params[name] = payload[key]
    owner = str(declaration.get("session") or "")

    def change(document):
        if any(n["id"] == identity for n in document["nodes"]):
            return []
        step = next((n for n in document["nodes"] if n.get("params", {}).get("workshop_step")
                     and n["params"].get("session") == owner), None) if owner else None
        start = step["position"] if step else {"x": 80, "y": 80}
        document["nodes"].append({
            "id": identity, "type": "note", "title": payload.get("what") or _HOLD_NODE_TITLES.get(action, "Run"),
            "params": params, "result": {"status": "Waiting for approval"},
            "paramDefs": _definitions(params), "position": free_spot(document, start["x"] + 384, start["y"]),
            "ports": {"source": [], "target": [{"id": "content", "type": "any"}]},
            "agentWork": {"role": "held", "owner": step["id"] if step else "", "approval": hold_id}})
        if step:
            document["wires"].append({"id": "wire-" + identity, "from": {"node": step["id"], "socket": "result"},
                                      "to": {"node": identity, "socket": "content"}})
        return []

    edit(path, who or "Agent", "held " + _HOLD_NODE_TITLES.get(action, "Run"), change, solve_changed=False)
    return {"path": path, "nodeId": identity, "taskId": str(task.get("id") or "")}


def _hold_node_status(row, status):
    """The held node says what became of its approval."""
    canvas = row.get("canvas") or {}
    if not canvas.get("path") or not canvas.get("nodeId"):
        return
    word = {"approved": "Approved", "declined": "Rejected", "failed": "Failed"}.get(status, status)

    def change(document):
        node = next((n for n in document["nodes"] if n["id"] == canvas["nodeId"]), None)
        if node is not None:
            node["params"]["status"] = word
            node["result"] = {"status": {"Approved": "Done", "Rejected": "Declined"}.get(word, word)}
        return []

    try:
        from .canvas_documents import edit
        edit(canvas["path"], "Approvals", "approval " + word, change, solve_changed=False)
    except (OSError, ValueError, KeyError) as unwritable:
        logging.getLogger(__name__).warning("Held node %s was not updated: %s", canvas["nodeId"], unwritable)


def _ask_replay(event, action) -> dict:
    data = event["input"] if isinstance(event["input"], dict) else {}
    if event['tool'] == 'canvas.run' and isinstance(data.get('node'), dict):  # a node card; a relay run is 'remote'
        return {'kind': 'canvas', 'payload': data}
    if data.get("connector") and "arguments" in data:
        return {"kind": "connector", "connector": str(data.get("connector") or ""),
                "action": event["tool"], "arguments": data.get("arguments")}
    if event.get("session") == "archhub-remote-relay":
        return {"kind": "remote", "tool": event["tool"], "arguments": data}
    # cwd: the folder the call ran in, so a later reclassification judges the same repository and folder.
    return {"kind": "permit", "tool": event["tool"], "arguments": data, "cwd": str(event.get("cwd") or "")}


def _ask_path(environment) -> Path:
    return _settings_dir(environment) / _ASK_FILE


# The approval file is read without the writer's lock (a waiting agent, the Studio list) while a decision replaces
# it. On Windows the two can meet: the read or the replace fails for a moment. Both try again for about a second.
_STORE_TRIES = 40
_STORE_PAUSE = 0.025


def _read_holds(path: Path) -> dict:
    """The store. A file that is not there is an empty store; a file that cannot be read right now is NOT:
    after the bounded retries the OSError is raised, meaning "unknown, read again"."""
    for attempt in range(_STORE_TRIES):
        try:
            text = path.read_text(encoding="utf-8")
            break
        except FileNotFoundError:
            return {"revision": 0, "holds": {}}
        except OSError:
            if attempt >= _STORE_TRIES - 1:
                raise
            time.sleep(_STORE_PAUSE)
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return {"revision": 0, "holds": {}}
    if type(data) is not dict or type(data.get("holds")) is not dict:
        return {"revision": 0, "holds": {}}
    return data


def _write_holds(path: Path, data: dict) -> None:
    # Decided rows expire after seven days; the 200-row cap is for other
    # closed history. Pending work and a release in flight are never evicted.
    cutoff = time.time() - 7 * 86400
    for key, row in list(data['holds'].items()):
        outcome = (_approval_record(row).get('decided') or {}).get('outcome')
        if outcome in ('approved', 'denied') and _decision_time(row) < cutoff and row.get('status') != 'releasing':
            data['holds'].pop(key)
    closed = [(key, row) for key, row in data["holds"].items()
              if row.get("status") not in ("pending", "releasing")
              and not _recorded_decision(row)]
    if len(closed) > 200:
        closed.sort(key=lambda item: item[1].get("at") or 0)
        for key, _row in closed[:len(closed) - 200]:
            data["holds"].pop(key, None)
    data["revision"] = int(data.get("revision") or 0) + 1
    path.parent.mkdir(parents=True, exist_ok=True)
    if _linked(path) or _linked(path.parent):
        raise OSError("The approvals file is reached through a link; nothing was written.")
    # a unique name, created exclusively (O_CREAT|O_EXCL): an existing file or link at any name is never opened
    handle, name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    temporary = Path(name)
    replaced = False
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(json.dumps(data, ensure_ascii=False, indent=1, default=str))
        if _linked(temporary):
            raise OSError("The approvals temp file became a link; nothing was written.")
        for attempt in range(_STORE_TRIES):
            try:
                os.replace(temporary, path)   # all or nothing: when it fails the file on disk is unchanged
                replaced = True
                return
            except OSError as error:          # a Windows reader may hold the file without share-delete
                if getattr(error, "winerror", None) not in (5, 32) or attempt >= _STORE_TRIES - 1:
                    raise
                time.sleep(_STORE_PAUSE)
    finally:
        if not replaced:  # replace consumed the temp name; a cleanup failure must not hide a durable card
            _remove_owned(temporary, path.parent.parent, _temp_name(path))


# lstat never follows links; it refuses writes through junctions on ArchHub's state paths
def _linked(path: Path) -> bool:
    """A symlink, junction or other reparse point at this name (checked without following it)."""
    try:
        attributes = getattr(os.lstat(path), "st_file_attributes", 0)
    except FileNotFoundError:
        return False
    return path.is_symlink() or path.is_junction() or bool(attributes & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT


def _link_inside(path: Path, root: Path) -> bool:
    """A link at this name or at any folder between it and root (root excluded); a name outside root counts as one.
    An agent can write inside ArchHub's state folder, so nothing there is written, renamed or removed through a link."""
    path, root = Path(path), Path(root)
    for step in (path, *path.parents):
        if step == root:
            return False
        if _linked(step):
            return True
    return True


# shortcut: checked, then acted on (Windows has no O_NOFOLLOW for unlink); a link swapped in between the two is the
# residual race. Upgrade to handle-relative deletes (FILE_FLAG_OPEN_REPARSE_POINT + SetFileInformationByHandle) if
# an agent can win that race in practice.
def _remove_owned(path: Path, root: Path, name: str) -> None:
    """Remove one file ArchHub made: only an expected name (a regex), never at or through a link up to root."""
    path = Path(path)
    if not re.fullmatch(name, path.name) or _link_inside(path, root):
        raise OSError("%s is not an ArchHub file here, or is reached through a link; nothing was removed." % path.name)
    path.unlink(missing_ok=True)


def _temp_name(path: Path) -> str:
    """The name pattern of tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp") beside path."""
    return re.escape(path.name) + r"\.\w+\.tmp"


def _with_ask_file(environment, change):
    from app.credential_lock import exclusive

    path = _ask_path(environment)
    path.parent.mkdir(parents=True, exist_ok=True)
    with exclusive(path):
        return change(path)


def _approval_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _approval_record(row):
    record = row.get("record") if isinstance(row.get("record"), dict) else {}
    asked = record.get("asked") if isinstance(record.get("asked"), dict) else {
        "who": row.get("who") or "This run",
        "when": _approval_now(),
        "what": row.get("summary") or row.get("title") or ""}
    decided = record.get("decided") if isinstance(record.get("decided"), dict) else None
    return {"asked": {"who": asked.get("who") or "", "when": asked.get("when") or "", "what": asked.get("what") or ""},
            "decided": decided}


def _recorded_decision(row):
    """Durable notification suppression only; this never opens an execution permit."""
    if row.get('permit_consumed') is True and (row.get('replay') or {}).get('kind') == 'permit':
        return False  # retain the decision history; a subsequent call needs its own new card
    outcome = (_approval_record(row).get("decided") or {}).get("outcome")
    unused_lost = (row.get("permit_consumed") is not True
                   and (row.get("status") == "expired" or (
                       row.get("status") == "approved" and row.get("permit_open") is True
                       and float(row.get("at") or 0) <= time.time() - APPROVAL_NODE["params"]["expire_seconds"])))
    return (outcome in ("approved", "denied") and not (outcome == "approved" and unused_lost)
            and _decision_time(row) >= time.time() - 7 * 86400)


def _decision_time(row):
    try:
        return datetime.fromisoformat(row['record']['decided']['when'].replace('Z', '+00:00')).timestamp()
    except (KeyError, TypeError, ValueError, AttributeError):
        return float(row.get('at') or 0)


def _request_key(row):
    return row.get("input_digest"), json.dumps(row.get("asker"), sort_keys=True)


def _notification_rows(rows):
    """Older clients may already have re-queued a decided request under a new card id."""
    decided = {_request_key(row) for row in rows.values() if _recorded_decision(row)}
    return {identity: row for identity, row in rows.items()
            if row.get("status") != "pending" or (
                _request_key(row) not in decided
                and time.time() - float(row.get("at") or 0) < APPROVAL_NODE["params"]["expire_seconds"])}


def _stamp_decision(row, who, outcome):
    if outcome not in APPROVAL_OUTCOMES:
        raise ValueError("Approval outcome must be approved, denied, expired or withdrawn")
    record = _approval_record(row)
    record["decided"] = {"who": who, "when": _approval_now(), "outcome": outcome}
    row["record"] = record
    row["outcome"] = outcome


def approval_status(environment, hold_id):
    """The live status of one approval, for whoever waits on it; None when the row is not in the store.
    Raises OSError when the file cannot be read right now: that is unknown, never a denial; read again."""
    environment = os.environ if environment is None else environment
    row = _read_holds(_ask_path(environment))["holds"].get(hold_id) or {}
    if row.get('status') == 'pending' and (_recorded_decision(row)
            or time.time() - float(row.get('at') or 0) >= APPROVAL_NODE['params']['expire_seconds']):
        return 'expired'  # a legacy stale row cannot leave its waiting agent asleep
    if row.get("status") in ("approved", "releasing") and not _sealed(row, environment):
        return "unsealed"   # marked approved outside the running app: nothing waiting on it runs (D-085)
    return row.get("status")


def approval_input(environment, hold_id):
    """The input an agent permission card was asked with, as stored in the approval file (None when not there)."""
    environment = os.environ if environment is None else environment
    replay = (_read_holds(_ask_path(environment))["holds"].get(hold_id) or {}).get("replay") or {}
    arguments = replay.get("arguments") if isinstance(replay.get("arguments"), dict) else {}
    return arguments.get("input")


def approval_record(environment, hold_id):
    """The durable asked/decided pair for one approval."""
    environment = os.environ if environment is None else environment
    path = _ask_path(environment)
    if not path.is_file():
        raise KeyError(hold_id)
    row = _read_holds(path)["holds"].get(hold_id)
    if row is None:
        raise KeyError(hold_id)
    return _approval_record(row)


def _plain_where(row: dict) -> str:
    """WHERE a held action lands, in plain words: its project, else the folder it works in (no process started)."""
    scope = row.get("scope") or {}
    ids = {str(scope.get("project") or ""), str(row.get("project") or "")} - {""}
    named = row.get("where") or scope.get("projectName") or ""
    if named and str(named) not in ids:  # cards held before 2026-12-01 kept the project id as its name
        return str(named)
    replay = row.get("replay") or {}
    arguments = replay.get("arguments") if isinstance(replay.get("arguments"), dict) else {}
    folder = str(replay.get("cwd") or "")
    for part in _commands(str(arguments.get("command") or "")):
        moved = re.match(r"^(?:cd|Set-Location|pushd)\s+(?:/d\s+)?(\S+)$", part, re.I)
        if moved:
            folder = _cd_target(moved.group(1), folder)
    target = arguments.get("file_path") or arguments.get("path") or ""
    path = Path(str(target)).parent if target else Path(folder) if folder else None
    if path is None:
        return "an unregistered folder" if ids else ""
    parts = [p for p in path.parts if p not in ("\\", "/") and not p.endswith(":\\")]
    if ".claude" in parts:  # an agent worktree: the repository it belongs to
        parts = parts[:parts.index(".claude")]
    return parts[-1] if parts else str(path)


def _card_value(value) -> str:
    from .agent_work import redact
    if not isinstance(value, str) or re.fullmatch(r"(?i)(?:[a-z]:[\\/]*|an unregistered folder)", value.strip()) or re.search(
            r"(?i)\b(?:not supplied|steps not supplied|name not supplied)\b|gAAAAA|```|[{}]|"
            r"\b(?:using\s+[\w.]+\s*;|System\.|(?:result|var\s+\w+)\s*=)", value):
        return ""
    return " ".join(str(redact(value)).split())


def _command_steps(command: str) -> list:
    """Describe known operations without executing them or exposing source as prose."""
    steps = []
    label = lambda raw: re.sub(r"[_-]+", " ", re.split(r"[\\/]", raw.strip("\"'"))[-1].rsplit('.', 1)[0])
    for part in _commands(command):
        words = _shell_words(part)
        if not words:
            continue
        program = re.split(r"[\\/]", words[0])[-1].lower().removesuffix('.exe')
        operands = [word for word in words[1:] if not word.startswith('-')]
        target = operands[0] if operands else ''
        if program in ('get-content', 'gc', 'cat', 'head', 'tail') and target:
            steps.append('Read ' + ('workspace hook configuration' if 'product-hooks/' in target.replace('\\', '/') else label(target)))
        elif program in ('get-childitem', 'gci', 'ls', 'dir'):
            steps.append('List files' + (' in ' + re.split(r'[\\/]', target)[-1] if target else ''))
        elif program == 'git' and target in ('status', 'diff', 'log', 'ls-files'):
            steps.append({'status': 'Check repository status', 'diff': 'Review repository changes',
                          'log': 'Read repository history', 'ls-files': 'List tracked files'}[target])
        elif program in ('python', 'python3', 'py', 'node', 'pwsh', 'powershell'):
            script = next((word for word in operands if re.search(r'\.(?:py|cjs|mjs|js|ps1)$', word)), '')
            if script:
                agents = re.search(r'(?i)--agents(?:=|\s+)(\d+)\b', part)
                steps.append('Run ' + label(script) + (' with ' + agents[1] + ' agents' if agents else ''))
                output = re.search(r'''(?i)--(?:output|out)(?:=|\s+)("[^"]+"|'[^']+'|\S+)''', part)
                if output:
                    steps.append('Write results to ' + re.split(r'[\\/]', output[1].strip("\"'"))[-1])
    return [_card_value(step) for step in steps if _card_value(step)]


def approval_context(card: dict) -> dict:
    """One plain projection for Home and WhatsApp; absent facts stay absent."""
    payload = card.get('payload') if isinstance(card.get('payload'), dict) else {}
    known = card.get('approvalContext') if isinstance(card.get('approvalContext'), dict) else {}
    classified = payload.get('classified_action') or payload.get('classification') or {}
    classified = classified if isinstance(classified, dict) else {}
    project = _card_value(known.get('project') or payload.get('project') or card.get('projectName') or card.get('where'))
    if not project and not str(card.get('project') or '').startswith(('workspace:', 'app:')):
        project = _card_value(card.get('project'))
    title = _card_value(card.get('taskTitle') or card.get('session'))
    who = _card_value(card.get('who') or card.get('agent'))
    requester = ' · '.join(part for part in (re.split(r'\s*/\s*', who)[0], title) if part)
    command = payload.get('run') or payload.get('command') or card.get('command') or ''
    steps = payload.get('steps') or card.get('steps') or classified.get('steps') or []
    if isinstance(steps, str):
        steps = [steps]
    steps = [_card_value(step if isinstance(step, str) else step.get('title') or step.get('what') or '')
             for step in steps if isinstance(step, (str, dict))] if isinstance(steps, list) else []
    steps = [step for step in steps if step and not re.search(r'[{};]|\bSystem\.', step)]
    if not steps and isinstance(command, str):
        steps = _command_steps(command)
    action = payload.get('action') or card.get('action')
    if command and _workspace_read_commands(command):
        action = 'read'
    effect = payload.get('effect') or classified.get('effect') or classified.get('summary')
    if card.get('scriptBound') is True and isinstance(effect, str):
        from .agent_work import redact
        effect = ' '.join(str(redact(effect)).split())
    else:
        effect = _card_value(effect)
    target = _card_value(payload.get('target') or payload.get('to'))
    if not effect:
        # Send and publish name nobody: the target can be the agent's own label; the card's To row has the real one.
        effect = {'read': 'Read files and inspect repository state', 'write': 'Edit ' + (target or 'the requested files'),
                  'delete': 'Delete ' + (target or 'the selected files'), 'send': 'Send the prepared content',
                  'publish': 'Publish the prepared content',
                  'shell': 'Run the requested local programs' if steps else ''}.get(action, '')
        if effect:
            effect += (' in ' + project if project and not target else '') + '.'
    why = _card_value(payload.get('why') or card.get('why') or payload.get('intent') or card.get('intent') or title)
    return {'project': project, 'requester': _card_value(known.get('requester')) or requester,
            'effect': effect, 'why': why, 'steps': steps}


def require_approval_context(card: dict) -> dict:
    """Missing display facts never prevent an otherwise valid approval request."""
    return approval_context(card)


def _ask_card(row: dict) -> dict:
    continuation = (row.get('replay') or {}).get('payload', {}).get('continuation') or {}
    task = continuation.get('document', {}).get('properties', {}).get('taskContext', {}).get('task')
    card = {"id": row["id"], "delegation": row["id"], "work": row["id"], "input_digest": row["input_digest"],
            "approvalKind": "ask", "kind": "ask", "title": row.get("title") or "Run",
            # Reader-owned display fact: caller payload fields never establish a binding.
            "scriptBound": bool(row.get("script_binding")),
            "who": re.sub(r"\s*/\s*session-[0-9a-f]{6,}\b", "", str(row.get("who") or "")) or "This run",
            "text": row.get("text") or "", "textLabel": row.get("textLabel") or "", "summary": row.get("summary") or "",
            "description": row.get("summary") or "", "status": row.get("status") or "pending",
            "error": row.get("error") or "", "rows": [], "rubric": {}, "events": [], "at": row.get("at"),
            "remember": list((row.get("scope") or {}).get("remember") or []),
            "rememberClass": (row.get("scope") or {}).get("standingClass") or "",
            "rememberNames": {"Project": (row.get("scope") or {}).get("projectName") or "",
                              "Session": (row.get("scope") or {}).get("sessionName") or ""},
            # WHO asks (agent and its session), WHERE it lands: plain words, no ids (founder 2026-12-01).
            "session": row.get("taskTitle") or (row.get("scope") or {}).get("sessionName") or "",
            "where": _plain_where(row)}
    triage = _triage(row)
    card.update(triage={key: triage[key] for key in ("class", "priority", "kind", "key")}, cardKind=triage["kind"], recoverable=triage["recoverable"])
    replay = row.get('replay') or {}
    payload = row.get('payload')
    if not isinstance(payload, dict) and replay.get('kind') != 'canvas':  # a card held before payloads were kept
        action = next((key for key, title in _ASK_TITLES.items() if title == row.get('title')), 'write')
        payload = ask_payload({'tool': str(replay.get('tool') or replay.get('action') or '')}, action, replay.get('arguments'),
                              git=False)
    card.update({key: row[key] for key in ('taskTitle', 'project', 'receipt') if row.get(key)})
    if isinstance(payload, dict):
        card['payload'] ={key: value for key, value in payload.items() if not (key == 'missing' and card['text'])}
    # Old cards kept code in their raw text; derive the same disclosure from
    # their frozen arguments, without reading a host or changing the request.
    code_payload = ask_payload({'tool': str(replay.get('tool') or replay.get('action') or '')}, 'write', replay.get('arguments'), git=False)
    if code_payload.get('code'):
        card['payload'] = {**code_payload, **(card.get('payload') or {})}
        card['text'] = ''
    canvas = row.get('canvas') or {}
    if canvas.get('path') and canvas.get('nodeId'):
        card.update(path=canvas['path'], nodeId=canvas['nodeId'], canvasNodes=[dict(canvas)])
        if canvas.get('taskId'):
            card.update(taskId=canvas['taskId'], work=canvas['taskId'], taskIds=[canvas['taskId']])
    if str(replay.get('connector') or '').startswith('mcp:'):
        replay = {**replay, 'arguments': {}}  # his own MCP server's tool: what it does is its own, never a draft or send label
    arguments = replay.get('arguments') if isinstance(replay.get('arguments'), dict) else {}
    if replay.get('kind') == 'connector' and any(isinstance(arguments.get(key), str) for key in ('to', 'subject', 'body')):
        # What the held connector call will write, in its own words: who it goes to, the subject and the text (never other arguments).
        mail = {key: str(arguments.get(key) or '')[:4000 if key == 'body' else 400] for key in ('to', 'cc', 'subject', 'body')}
        card['action'] = str(replay.get('action') or '')
        # Only a known draft-only action is a draft; anything else with a recipient sends (send_email, send_draft): never labelled a draft.
        card['draft' if card['action'].casefold().split('__')[-1] in _DRAFT_ONLY_ACTIONS else 'send'] = mail
        card['connector'] = str(replay.get('connector') or '')
    if continuation:
        refs, current, node = [], continuation, (row.get('replay') or {}).get('payload', {}).get('node', {})
        while current:
            document = current['document']
            root = document.get('properties', {}).get('taskContext', {}).get('task') or ''
            saved = next((n for n in document.get('nodes', []) if n.get('id') == node.get('id')), {})
            owner = saved.get('workshopTask') or (saved.get('agentWork') or {}).get('task') or root
            if owner != root and not any(n.get('id') == owner and n.get('taskContext', {}).get('task') == owner
                                         for n in document.get('nodes', [])):
                owner = ''
            refs.append({'path': current['path'], 'nodeId': node.get('id'), 'taskId': owner})
            current = current.get('parent')
            node = current.get('node', {}) if current else {}
        task = refs[-1]['taskId']
        card.update(approvalKind='canvas', kind='canvas', taskId=task or '', work=task or row['id'],
                    path=continuation.get('path') or '', nodeId=refs[0]['nodeId'], canvasNodes=refs,
                    taskIds=list(dict.fromkeys(ref['taskId'] for ref in refs if ref['taskId'])))
    card['approvalContext'] = approval_context({**card, 'projectName': (row.get('scope') or {}).get('projectName')})
    if card.get('payload', {}).get('run') and _workspace_read_commands(card['payload']['run']):
        card['payload'] = {**card['payload'], 'what': 'Inspect files and repository state'}
    return card


def expire_approval(environment, hold_id, who="clock"):
    """Close a still-open approval because its time ran out. Nothing runs."""
    return _close_approval(environment, hold_id, "expired", who)


# Open item (Codex release review 989d4ee2325a): a social-post reply card records no asking agent, so any agent could
# withdraw another's card. Off: a social-post id is never withdrawn here (as in build 0b5c1c3); on once rows record
# their asker and withdraw checks it.
SOCIAL_WITHDRAW = False


def withdraw_approval(environment, hold_id, who, reason=""):
    """The asker takes the approval back. Nothing runs. A social-post card is withdrawn by its owner, with a reason."""
    if SOCIAL_WITHDRAW and type(hold_id) is str and hold_id.startswith("social-post:"):
        from .social_surface import SocialSurface
        return SocialSurface().withdraw(hold_id, who, reason)
    return _close_approval(environment, hold_id, "withdrawn", who)


def _release_draft_cards(environment):
    """Ask cards made before drafts stopped asking: a pending card whose held call only makes a draft is released
    as allowed (it makes the draft, it sends nothing). Runs on the next decision; a no-op once none are left."""
    path = _ask_path(environment)
    if not path.is_file():
        return
    permissions = read_permissions(environment)
    if permissions["runMode"] == "Plan only":
        return
    try:
        rows = list(_read_holds(path)["holds"].values())
    except OSError:
        return
    for row in rows:
        if row.get("status") != "pending" or not _draft_card(row, permissions):
            continue
        try:
            ask_apply(row["id"], row.get("input_digest") or "", "approve", environment, decided_by=_DRAFT_RELEASE)
        except (ValueError, PermissionError) as refused:
            logging.getLogger(__name__).warning("Draft card %s was not released: %s", row["id"], refused)


def _draft_card(row, permissions) -> bool:
    """A held connector call that only makes a draft (released as allowed, it sends nothing)."""
    replay = row.get("replay") or {}
    if str(replay.get("connector") or "").startswith("mcp:"):
        return False  # his own MCP server's tool waits for his Approve whatever its name says (save_draft, draft_sql)
    names = {str(replay.get("action") or "").lower(), str(replay.get("connector") or "").lower()}
    names |= {name.split("__")[-1] for name in names}
    held_by_setting = any(mode != "Allowed" and any(fnmatch.fnmatchcase(name, pattern.lower()) for name in names)
                          for pattern, mode in permissions["tools"].items())
    # only a draft: a pending documentation card stays his to decide (an exemption never auto-approves a held write)
    return (replay.get("kind") == "connector" and not held_by_setting
            and _draft_call(str(replay.get("action") or ""), {"arguments": replay.get("arguments")}))


def _routine_card(row, environment, permissions) -> bool:
    """An agent permit card that today's classification and run mode would not ask for (F1/A14)."""
    return _permit_rule(row, environment, permissions) == ""


# The holds his phone hears (founder 2026-12-08): a post or send to other people, a delete of his own data, money.
# Everything else (host writes, tool modes, Ask me) waits in the app, where he decides it when he is there.
FOUNDER_RULES = frozenset({"review-before-sharing", "risky-action", "founder-data-delete", "money-or-deploy"})
_RULE_OF = {**{text: rule for rule, text in _REASONS.items()}, **{text: "risky-action" for text in _RISKY.values()}}


def _permit_rule(row, environment, permissions):
    """The rule today's classification and run mode hold this agent permit card for: "" when it would not ask
    (routine), None when it is not a permit card or cannot be judged."""
    replay = row.get("replay") or {}
    if replay.get("kind") != "permit" or not replay.get("tool"):
        return None
    arguments = replay.get("arguments") if isinstance(replay.get("arguments"), dict) else {}
    # A card made before the folder was recorded is judged in a folder that does not exist: a push with no cd
    # of its own names no repository, so it keeps asking rather than being judged against some other repository.
    cwd = str(replay.get("cwd") or Path(tempfile.gettempdir()) / _NO_FOLDER)
    asker = row.get("asker") or {}
    event = {"vendor": asker.get("vendor") or "", "session": asker.get("session") or "",
             "tool": str(replay["tool"]), "input": arguments, "cwd": cwd,
             "_session_document": (None, "")}
    try:
        action, facts = classify(event, environment)
        if action == "read":
            return ""
        if facts["others"] or facts["private"]:  # judged before mode_verdict probes anything (f9a4a12429d0)
            return "private-path"
        scope = approval_scope(None, environment, Path(cwd))
        held = mode_verdict(event, action, permissions, environment, scope)
        return held[1] if held else ""
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        return str(row.get("rule") or "unjudged")  # cannot be judged now: it keeps asking, for the rule it was held for


def needs_founder(hold_id, environment=None) -> bool:
    """True when this pending Ask card is truly his decision and worth his phone: not routine agent work, not a
    draft that is released on its own (F4, "agent work never lands as approval"), and held for a founder-level
    effect (FOUNDER_RULES). Only such cards reach his phone channel; the rest wait in the app."""
    environment = os.environ if environment is None else environment
    try:
        row = _notification_rows(_read_holds(_ask_path(environment))["holds"]).get(hold_id)
        permissions = read_permissions(environment)
    except OSError:
        return False
    if not row or row.get("status") != "pending" or permissions["runMode"] == "Plan only":
        return False
    if _draft_card(row, permissions):
        return False
    rule = _permit_rule(row, environment, permissions)
    if rule is None:  # not an agent permit card: the rule it was held for
        rule = row.get("rule") or _RULE_OF.get(row.get("summary") or "", "")
    return rule in FOUNDER_RULES


_ROUTINE_RELEASE = "routine work never asks"
_NO_FOLDER = "archhub-no-recorded-folder"


def _recheck_due(row) -> bool:
    return bool(row.get("status") == "pending" and not row.get("rechecked")
                and (row.get("replay") or {}).get("kind") == "permit" and (row.get("replay") or {}).get("tool"))


def _release_due(environment) -> bool:
    """Whether the two card releases still have a row to look at: the running app leaves that call to the hook."""
    path = _ask_path(environment)
    if not path.is_file():
        return False
    permissions = read_permissions(environment)
    if permissions["runMode"] == "Plan only":
        return False
    try:
        rows = list(_read_holds(path)["holds"].values())
    except OSError:
        return True
    return any(_recheck_due(row) or row.get("status") == "pending" and _draft_card(row, permissions) for row in rows)


def _release_routine_cards(environment):
    """Cards made before routine work stopped asking (F1/A14): each pending agent card is judged once more by today's
    classification and run mode; one that would not ask now is closed as allowed. Each card is judged only once
    (`rechecked`), so a card that still asks costs nothing on the next decision. Nothing is deleted."""
    path = _ask_path(environment)
    if not path.is_file():
        return
    permissions = read_permissions(environment)
    if permissions["runMode"] == "Plan only":
        return
    try:
        rows = [row for row in _read_holds(path)["holds"].values() if _recheck_due(row)]
    except OSError:
        return
    if not rows:
        return
    allowed, kept = [], []
    for row in rows:
        (allowed if _routine_card(row, environment, permissions) else kept).append(row)
    for row in allowed:
        try:
            ask_apply(row["id"], row.get("input_digest") or "", "approve", environment, decided_by=_ROUTINE_RELEASE)
        except (ValueError, PermissionError) as refused:
            logging.getLogger(__name__).warning("Routine card %s was not released: %s", row["id"], refused)
    if kept:
        def mark(file_path):
            held = _read_holds(file_path)
            for row in kept:
                if row["id"] in held["holds"]:
                    held["holds"][row["id"]]["rechecked"] = True
            _write_holds(file_path, held)
        try:
            _with_ask_file(environment, mark)
        except OSError:
            return


FRESH_YES = "Approved before ArchHub restarted; ask once more for a fresh yes."
_NOTICE_KEY = "update"
_REPLACEMENT_CAP = 20   # pending replacement cards one asker may hold at once after a restart
_NOTICE_MEMBERS = 100   # the restart notice lists at most this many (the newest); its text counts them all


def _whatsapp_kept_numbers(environment):
    """B13 (t1g-b13-wabridge): "N WhatsApp numbers kept as yours", when that owner provides it."""
    from . import whatsapp_link
    provider = getattr(whatsapp_link, "kept_numbers_notice", None)
    return provider() if provider else None


# The one post-update Home notice: each provider(environment) returns (text, items) or None. Another owner plugs its
# line in here (B13 WhatsApp numbers; B3 "N connected servers were kept as yours" when it lands).
NOTICE_SECTIONS = [_whatsapp_kept_numbers]


def settle_unsealed_approvals(environment=None) -> int:
    """At every server start (D-085 rev 2: permits live in the server's memory, so a restart forgets them): rows
    decided but not used (an approved permit still open, or a release in flight) that this run did not seal are
    quarantined and never replayed. Recorded decisions stay recorded and notify no surface again.
    Legacy rows without a recorded decision share one Home notice; an unseen notice is extended.
    Returns how many were quarantined now. Execution permits are never restored from disk."""
    environment = os.environ if environment is None else environment
    count = {"n": 0}
    sections = []
    for provider in NOTICE_SECTIONS:   # other owners' lines in the same one notice (never a second notice)
        try:
            found = provider(environment)
        except Exception as missed:  # noqa: BLE001 - one owner's line missing never blocks the notice
            logging.getLogger(__name__).warning("Notice section unavailable: %s", missed)
            continue
        if found:
            sections.append({"text": str(found[0]), "items": list(found[1] or [])[:_NOTICE_MEMBERS]})

    def change(file_path):
        held = _read_holds(file_path)
        closed = []
        quiet_closed = 0
        for row in held["holds"].values():
            open_use = row.get("status") == "releasing" or (row.get("status") == "approved" and row.get("permit_open") is True)
            if open_use and not _sealed(row):
                if row.get("status") == "releasing":
                    row.update(status="failed", permit_open=False, error="Outcome unknown after interrupted release.")
                    row.pop("freshYes", None)
                    quiet_closed += 1
                    continue
                if _recorded_decision(row):
                    # Restart revokes execution authority, not the founder's recorded decision.
                    row.update(status="expired", permit_open=False, freshYes=True, error=FRESH_YES)
                    quiet_closed += 1
                    continue
                _stamp_decision(row, "ArchHub restart", "expired")
                row.update(status="expired", permit_open=False, freshYes=True, error=FRESH_YES)
                closed.append({"id": row["id"], "input_digest": row.get("input_digest") or ""})
        if not closed and not sections:
            if quiet_closed:
                _write_holds(file_path, held)
                count["n"] = quiet_closed
            return
        groups = held.setdefault("groups", {})
        group = next((g for g in groups.values() if g.get("key") == _NOTICE_KEY and g.get("notice")
                      and not g["notice"].get("seen")), None)
        if group is None:
            identity = "app:group:update-" + _members_sha(closed)[:16]
            group = groups[identity] = {
                "id": identity, "key": _NOTICE_KEY, "class": "real", "kind": "approval", "priority": "P1",
                "reason": FRESH_YES, "pathClass": "unknown", "action": "Earlier approvals", "who": "ArchHub",
                "members": []}
        total = int(group.get("count") or len(group["members"])) + len(closed)
        group["members"] = (group["members"] + closed)[-_NOTICE_MEMBERS:]   # the list keeps the newest; count all
        group["count"] = total
        group["at"] = time.time()
        lines = (["%d earlier approval%s need%s a fresh yes" % (total, "" if total == 1 else "s", "s" if total == 1 else "")]
                 if total else []) + [section["text"] for section in sections]
        group["sections"] = sections
        group["notice"] = {"text": "; ".join(lines), "who": "ArchHub", "at": time.time(), "seen": False}
        _write_holds(file_path, held)
        count["n"] = len(closed) + quiet_closed

    _with_ask_file(environment, change)
    return count["n"]


DECIDED_REFUSAL = "This request was already decided. This repeat request was refused; nothing ran. Change the request before asking again."
_REASONS['already-decided'] = DECIDED_REFUSAL


def _fresh_yes(digest, environment, asker):
    """Refuse a lost unused permit once, then let _remember deduplicate its replacement card."""
    path = _ask_path(environment)
    if not path.is_file() or not isinstance(asker, dict):
        return None
    found = {"state": None}

    def change(file_path):
        held = _read_holds(file_path)
        for row in held["holds"].values():
            if row.get("input_digest") != digest or row.get("asker") != asker:
                continue
            if _recorded_decision(row):
                found["state"] = "decided"
                return
            if ("freshYes" not in row and row.get("permit_consumed") is not True
                    and (_approval_record(row).get("decided") or {}).get("outcome") == "approved"):
                row.update(status="expired", permit_open=False, freshYes=True, error=FRESH_YES)
            if "freshYes" not in row:
                continue
            if row["freshYes"] is True:
                row["freshYes"] = False
                _write_holds(file_path, held)
                found["state"] = "refuse"
                return
            found["state"] = "replacement"

    try:
        _with_ask_file(environment, change)
    except OSError as busy:   # unknown: the call takes its normal path (a card), never a release
        logging.getLogger(__name__).warning("Fresh-yes state not read: %s", busy)
        return None
    return found["state"]


def settle_approvals(environment, now=None):
    """Expire stale pending approvals and close interrupted releases as unknown."""
    environment = os.environ if environment is None else environment
    moment = time.time() if now is None else now
    limit = APPROVAL_NODE["params"]["expire_seconds"]
    closed = []

    def change(path):
        held = _read_holds(path)
        for row in held["holds"].values():
            status = row.get("status")
            if status not in ("pending", "releasing"):
                continue
            opened = (row.get("releasing_at") if status == "releasing" else None) or row.get("at") or 0
            if moment - opened < limit:
                continue
            if status == "releasing":
                row.update(status="failed", permit_open=False, error="Outcome unknown after interrupted release.")
            else:
                _stamp_decision(row, "clock", "expired")
                row["status"] = "expired"
            closed.append(row["id"])
        if closed:
            _write_holds(path, held)
        return None

    path = _ask_path(environment)
    if path.is_file():
        _with_ask_file(environment, change)
    return closed


def _close_approval(environment, hold_id, outcome, who):
    environment = os.environ if environment is None else environment
    if outcome not in ("expired", "withdrawn") or type(hold_id) is not str or type(who) is not str or not who.strip():
        raise ValueError("Approval outcome must be approved, denied, expired or withdrawn")
    saved = {}

    def change(path):
        held = _read_holds(path)
        row = held["holds"].get(hold_id)
        if row is None:
            raise KeyError(hold_id)
        if row.get("status") != "pending":
            raise ValueError("This approval is closed.")
        _stamp_decision(row, who, outcome)
        row["status"] = outcome
        _write_holds(path, held)
        saved["record"] = _approval_record(row)
        return None

    _with_ask_file(environment, change)
    return saved["record"]


def agent_permission(environment, agent_label, title, action, raw_input, session):
    """An installed agent's own permission request (the chat). Returns (approval id, digest); id is "" when not saved.
    It is ALWAYS a plain permit, set here by our code. The agent's title, command, input and session id are shown
    and digested only: none of them is read to choose a replay, a relay or who is asking."""
    event = {"tool": str(title), "input": {"connector": agent_label, "input": raw_input},
             "vendor": agent_label, "session": str(session or "")}
    digest = _call_digest(event, action, "agent")
    hold = _remember(event, action, "agent", digest, agent_label + ": " + str(title), environment,
                     replay={"kind": "permit", "tool": str(title), "arguments": event["input"]}, who=agent_label,
                     digest_replay=None)
    return hold, digest


_SAME = object()


class _TooManyWaiting(Exception):
    """A restart's replacement card past the per-asker cap (checked inside the store's lock)."""


class _AlreadyDecided(ValueError):
    """A terminal answer for every direct caller, never another waiting card."""


def _replay_bound(row) -> bool:
    """D-085 rev 2 (Codex review of d45f1036, finding 4): the row's input digest is recomputed from the call it
    recorded, and the held call must be that same call. A row whose replay was swapped (a dangerous digest kept,
    a harmless call put in) is not bound, so no automatic release opens it."""
    material = row.get("material")
    replay = row.get("replay") or {}
    if type(material) is not dict or "action" not in material:
        return False
    if replay.get("kind") == "permit":   # the folder too: a held call moved to another folder is not the same call
        tool, data, cwd = replay.get("tool"), replay.get("arguments"), replay.get("cwd")
    elif replay.get("kind") == "connector":
        tool, cwd = replay.get("action"), material.get("cwd")
        data = {"connector": replay.get("connector"), "arguments": replay.get("arguments")}
    else:
        return False
    # the digest is recomputed from the held call itself (no copy of the call is kept): content is never stored twice
    event = {"vendor": material.get("vendor"), "session": material.get("session"), "tool": tool, "input": data,
             "cwd": cwd}
    if "standing_revision" in material:
        event["_standing_revision"] = material["standing_revision"]
    try:
        return _call_digest(event, material["action"], row.get("rule"),
                            replay=replay if material.get("replay_in_digest") else None) == row.get("input_digest")
    except (TypeError, KeyError, ValueError):
        return False


def _remember(event, action, rule, digest, summary, environment, replay=None, who=None, scope=None,
              digest_replay=_SAME, cap=None) -> str:
    data = event["input"] if isinstance(event["input"], dict) else {}
    preview = data
    if replay and replay.get("kind") == "canvas":
        preview = replay["payload"]
    elif replay and replay.get("kind") == "host":
        preview = {"node": {"params": replay["params"]}, "feeds": replay["feeds"]}
    elif event["tool"].lower() == "host.exec":
        preview = {"node": {"params": data}, "feeds": {}}
    # Only the canvas run itself may show a node's destinations: agent_work.request_approval builds that event
    # ('canvas.run', node + feeds from the document it runs) or its replay server-side; a call's input never does.
    from_server = event.get("tool") == "canvas.run" or bool(replay and replay.get("kind") == "canvas")
    text, label = _ask_text(action, preview, event.get("tool", ""), from_server)
    card_input = preview
    if isinstance(preview.get('node'), dict) and from_server:
        card_input = {**preview, 'params': preview['node'].get('params') or {},
                      'input': preview.get('feeds') or {}}
    session_document(event)  # reuse the hook's bound session, without querying a host
    effective_replay = replay if replay is not None else _ask_replay(event, action)
    from .host_brokers import script_card_binding
    script_binding = script_card_binding(effective_replay)
    if script_binding:
        # Only caller-supplied names constrain the binding; the display cache is not authority.
        document = script_binding['document']
        normal = lambda value: value.strip().replace('\\', '/').casefold()
        def matches_model(key, value):
            value = normal(value)
            if key.endswith('_path') or '/' in value:
                return value == normal(document['path'])
            return value.removesuffix('.rvt') == normal(document['title']).removesuffix('.rvt')
        if any(not matches_model(key, value) for src in _payload_sources(card_input)
               for key in _MODEL_NAME_KEYS if isinstance(value := src.get(key), str) and value.strip()):
            script_binding = None  # keep the bridge's ordinary model-specific approval
    payload = ask_payload(event, action, card_input, **({'script_binding': script_binding} if script_binding else {}))
    if payload and text and payload.pop("missing", None):
        payload.update(text=text, textLabel=label)
    # Who exactly asks, and for which task: the agent's own declaration and its task, never only its vendor.
    session = event["_session_file"] if "_session_file" in event else session_file(event)
    project = (_card_value((scope or {}).get('projectName')) or _card_value(payload.get('project'))
               or _card_value(payload.get('model_name')) or _card_value(session[2].get('project'))
               or _card_value(session[1].get('project')))
    if project:
        payload['project'] = project
    named = str(session[2].get("display_name") or session[2].get("agent") or "")
    candidate = {'payload': payload, 'taskTitle': str(session[1].get('title') or ''),
                 'project': str(session[1].get('project') or ''), 'scope': scope or {},
                 'replay': effective_replay}
    require_approval_context({**candidate, 'where': _plain_where(candidate),
                              'projectName': (scope or {}).get('projectName')})
    saved = {"id": "", "new": False}
    asked_by = _asker(event, scope)  # the only identity that may later take this card's permit
    triage = _triage_facts(event, action, rule, replay, environment)  # outside the lock: it may read folders

    def change(path):
        held = _read_holds(path)
        decided = next((row for row in held["holds"].values()
                        if row.get("input_digest") == digest and row.get("asker") == asked_by
                        and _recorded_decision(row)), None)
        if decided is not None:
            saved["id"] = decided["id"]
            saved['decided'] = True
            return None
        for row in held["holds"].values():
            if row.get("status") == "pending" and row.get("input_digest") == digest and row.get("asker") == asked_by:
                saved["id"] = row["id"]
                return None
        if cap is not None and sum(1 for r in held["holds"].values()
                                   if r.get("status") == "pending" and r.get("asker") == asked_by) >= cap:
            saved["full"] = True   # checked under the same lock as the insert, so parallel asks never pass it
            return None
        base = "app:ask:" + digest[:24]
        identity = base
        if identity in held["holds"]:
            number = 2
            while base + ":" + str(number) in held["holds"]:
                number += 1
            identity = base + ":" + str(number)
        asker = who or named or _ask_who(event, data)
        held["holds"][identity] = {
            "id": identity, "input_digest": digest, "status": "pending", "at": time.time(), "asker": asked_by,
            "title": _ASK_TITLES.get(action, "Run"), "who": asker,
            "taskTitle": str(session[1].get("title") or ""), "project": str(session[1].get("project") or ""),
            "text": text, "textLabel": label, "summary": summary, "rule": rule, "permit_open": False, "payload": payload,
            "replay": effective_replay,
            **({"script_binding": script_binding} if script_binding else {}),
            "scope": scope or {},  # the asking session/project and what "Always allow in this ..." may offer (D-056)
            **({"triage": triage} if triage else {}),  # no field = read as real/P1/approval (fail closed)
            "record": {"asked": {"who": asker, "when": _approval_now(), "what": summary or text or ""},
                       "decided": None},
            # the non-content facts the digest was made with: an automatic release recomputes it from the held call
            # (_replay_bound). No call content is kept here (no secret or personal data at rest twice).
            "material": {"vendor": event.get("vendor") or "", "session": event.get("session") or "",
                         "action": action, "cwd": str(event.get("cwd") or ""),
                         **({"standing_revision": event["_standing_revision"]} if "_standing_revision" in event else {}),
                         "replay_in_digest": (replay if digest_replay is _SAME else digest_replay) is not None}}
        _write_holds(path, held)
        saved["id"], saved["new"], saved["who"] = identity, True, asker
        return None

    try:
        _with_ask_file(environment, change)
    except OSError as error:
        logging.getLogger(__name__).warning("Approval card save failed (%s, winerror=%s)",
                                            type(error).__name__, getattr(error, "winerror", None))
        return ""
    if saved.get('decided'):
        raise _AlreadyDecided(DECIDED_REFUSAL)
    if saved.get("full"):
        raise _TooManyWaiting()
    if saved["new"] and (replay or {}).get("kind") != "canvas":  # a canvas run is already its node
        try:
            canvas = _hold_node(session, action, saved["id"], payload, saved["who"])
        except (OSError, ValueError, KeyError, TypeError) as unwritable:
            logging.getLogger(__name__).warning("Held effect %s has no node: %s", saved["id"], unwritable)
            canvas = {}
        if canvas:
            def place(path):
                held = _read_holds(path)
                if saved["id"] in held["holds"]:
                    held["holds"][saved["id"]]["canvas"] = canvas
                    _write_holds(path, held)
            try:
                _with_ask_file(environment, place)
            except OSError as busy:  # the card still shows; only Review on the node is missing
                logging.getLogger(__name__).warning("Held effect %s lost its node link: %s", saved["id"], busy)
    if saved["new"]:
        try:  # the account's phones hear that something needs him (Web Push, studio_tunnel.notify_phone)
            from .studio_tunnel import notify_phone
            notify_phone("needs", (session[1].get("title") or _ASK_TITLES.get(action, "Run")))
        except Exception as missed:  # noqa: BLE001 - the card is saved; only the phone note is missing
            logging.getLogger(__name__).warning("Held effect %s: phone not told: %s", saved["id"], missed)
    return saved["id"]


def _asker(event, scope=None) -> dict:
    """Who asked, in which task and project: the identity a permit is bound to (never the vendor alone)."""
    scope = scope or {}
    return {"vendor": str(event.get("vendor") or ""), "session": str(event.get("session") or ""),
            "task": str(scope.get("session") or ""), "project": str(scope.get("project") or "")}


def _take_permit(digest, environment, asker, card=None) -> bool:
    """Use one approved permit: only the card's own asker, for the exact input and scope it was approved for, once.
    An asker with no session cannot be told from another, so it never takes a permit; neither does a card made
    before cards recorded their asker. card: the exact card the asker holds, when it knows it.
    D-085 rev 2: the permit lives only in the running server's memory. In the server it is taken there; anywhere
    else (an agent's hook) the server is asked over its pipe. True taken, False not there, None missing server,
    or false-valued _PIPE_BUSY / _PIPE_UNTRUSTED for unavailable delivery / refused identity. Only True admits execution."""
    if not isinstance(asker, dict) or not asker.get("session"):
        return False
    if _is_broker(environment):
        if not _take_permit_here(digest, asker, card, environment):
            return False
        _permit_used(environment, card, digest, asker)
        return True
    reply = _broker_call(environment, {"op": "take_permit", "digest": digest, "asker": asker, "card": card})
    if reply and reply.get("_app_busy"):
        return _PIPE_BUSY
    if reply and reply.get("_server_untrusted"):
        return _PIPE_UNTRUSTED
    return None if reply is None else reply.get("taken") is True


# Approvals triage (design approvaltriage rev 11, group-card part). The class and kind are written on the card row
# when it is made; a card without them (made before, or the write failed) is read as real / P1 / approval.
_UNSURE_RULES = frozenset({"tool-ask", "mcp-tool-approval", "agent"})
_P0_RULES = frozenset({"founder-data-delete", "delete-founder-data", "money-or-deploy", "review-before-sharing"})
CARD_KINDS = ("permission", "approval", "question")
_EFFECT_ACTIONS = frozenset({"send", "publish", "delete"})


def _triage_facts(event, action, rule, replay, environment) -> dict:
    """Class, kind and the grouping facts of a new hold, from its own recorded facts. {} when they cannot be
    worked out: the card then reads as real / P1 / approval."""
    try:
        data = event["input"] if isinstance(event["input"], dict) else {}
        command = data.get("command") if isinstance(data.get("command"), str) else ""
        founder, path_class = action == "delete", "unknown"
        if action == "delete" and command:
            founder = founder_data_targeted(command, str(event.get("cwd") or ""), environment,
                                            session=str(event.get("session") or ""))
            path_class = "his files" if founder else "workspace"
        effect = action in _EFFECT_ACTIONS or (replay or {}).get("kind") in ("connector", "host", "canvas", "remote")
        return {"class": "unsure" if rule in _UNSURE_RULES else "real",
                "priority": "P0" if rule in _P0_RULES else "P1",
                "kind": "approval" if effect else "permission", "reason": str(rule or ""),
                "pathClass": path_class, "founderData": bool(founder)}
    except Exception as unknown:  # noqa: BLE001 - fail closed: no field, read as real
        logging.getLogger(__name__).warning("Card triage not worked out: %s", unknown)
        return {}


def _triage(row: dict) -> dict:
    """The card's triage, failing closed: no field, an unknown class or reason -> real / P1; no kind -> approval."""
    held = row.get("triage") if isinstance(row.get("triage"), dict) else {}
    klass = held.get("class") if held.get("class") in ("real", "unsure") else "real"
    if klass == "unsure" and held.get("reason") not in _UNSURE_RULES:
        klass = "real"
    asker = row.get("asker") if isinstance(row.get("asker"), dict) else {}
    p0 = held.get("priority") == "P0" and held.get("reason") in _P0_RULES
    replay = row.get("replay") if isinstance(row.get("replay"), dict) else {}
    tool = str(replay.get("tool") or "").casefold()
    # Recheck the frozen action, never a stored recovery claim. Ordinary writes have
    # no kept backup here; only known draft-only permits can currently be undone.
    recoverable = (replay.get("kind") == "permit" and tool in _DRAFT_ONLY_ACTIONS
                   and isinstance(replay.get("arguments"), dict)
                   and _draft_call(tool, replay["arguments"]))
    triage = {"class": klass, "priority": "P0" if p0 else "P1",
              "kind": held.get("kind") if held.get("kind") in CARD_KINDS else "approval",
              "reason": str(held.get("reason") or row.get("rule") or ""),
              "pathClass": str(held.get("pathClass") or "unknown"),
              "recoverable": recoverable, "founderData": held.get("founderData") is not False,
              "action": str(row.get("title") or ""),
              # a card made before cards recorded their asker groups only with cards of the same asker label
              "session": str(asker.get("session") or "") if asker else "legacy:" + str(row.get("who") or "")}
    material = [triage[key] for key in ("session", "reason", "action", "pathClass", "class", "kind")]
    triage["key"] = hashlib.sha256(json.dumps(material).encode("utf-8")).hexdigest()[:32]
    return triage


def _members_sha(members) -> str:
    return hashlib.sha256(json.dumps([[m["id"], m["input_digest"]] for m in members]).encode("utf-8")).hexdigest()


def _group_open(group, rows) -> bool:
    return any((rows.get(m["id"]) or {}).get("status") == "pending"
               and rows[m["id"]].get("input_digest") == m["input_digest"] for m in group["members"])


def _bulk_approvable(group, rows) -> bool:
    """Approve all only for an unsure group whose every frozen member is recoverable and not his data."""
    if group.get("class") != "unsure":
        return False
    for member in group["members"]:
        row = rows.get(member["id"])
        if not row or row.get("input_digest") != member["input_digest"]:
            return False
        triage = _triage(row)
        if triage["class"] != "unsure" or not triage["recoverable"] or triage["founderData"]:
            return False
    return True


def _group_card(group, rows) -> dict:
    members = []
    for member in group["members"]:
        row = rows.get(member["id"]) or {}
        same = row.get("input_digest") == member["input_digest"]
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        # what he reads before deciding: the same payload the member's own Approve card shows (card rule: what, who, where)
        shown = (_ask_card(row).get("payload") or {}) if row else {}
        members.append({"id": member["id"], "input_digest": member["input_digest"],
                        "to": str(shown.get("to") or shown.get("target") or ""),
                        "text": '' if shown.get('code') else str(shown.get("text") or shown.get("run") or shown.get("change") or ""),
                        "code": shown.get('code') or '',
                        "missing": str(shown.get("missing") or ""),
                        "status": (row.get("status") or "closed") if same else "closed",
                        "title": row.get("title") or "Run", "what": shown.get("what") or payload.get("what") or row.get("summary") or "",
                        "where": _plain_where(row) if row else "", "class": _triage(row)["class"] if row else "real",
                        "at": row.get("at")})
    pending = [m for m in members if m["status"] == "pending"]
    return {"id": group["id"], "approvalKind": "group", "kind": "group", "input_digest": _members_sha(group["members"]),
            "status": "pending" if pending else "closed", "title": "%s · %d requests" % (group["action"], len(pending) or len(members)),
            "who": re.sub(r"\s*/\s*session-[0-9a-f]{6,}\b", "", str(group.get("who") or "")) or "An agent",
            "class": group["class"], "cardKind": group["kind"], "priority": group.get("priority") or "P1",
            "pathClass": group.get("pathClass") or "unknown", "action": group["action"], "at": group["at"],
            "members": members, "waiting": len(pending), "bulkApprove": _bulk_approvable(group, rows),
            "notice": group.get("notice")}


# Groups first shown by ask_groups, held in this process only (listing never writes the approvals file); the one a
# decision acts on is written then (_listed_group). A group's (card id, input digest) pairs are fixed when first shown.
_SHOWN_GROUPS: dict = {}


def ask_groups(environment=None) -> list:
    """Group cards for the Home approvals area and his phone: pending cards that share the triage key and kind.
    A group's (card id, input digest) pairs are frozen when it is first listed; later cards open a new group.
    Listing only reads: a new group is held in memory and written only when he decides it."""
    environment = os.environ if environment is None else environment
    path = _ask_path(environment)
    if not path.is_file():
        return []
    try:
        held = _read_holds(path)
    except OSError:
        return []
    rows = _notification_rows(held["holds"])
    stored = held.get("groups") if isinstance(held.get("groups"), dict) else {}
    shown = _SHOWN_GROUPS.setdefault(str(path), {})
    for identity in [i for i, g in shown.items() if i in stored or not _group_open(g, rows)]:
        shown.pop(identity)                    # written by a decision, or nothing left to decide
    grouped = {m["id"] for g in (*stored.values(), *shown.values()) if _group_open(g, rows) for m in g["members"]}
    buckets = {}
    for row in sorted(rows.values(), key=lambda r: r.get("at") or 0):
        if row.get("status") == "pending" and row.get("id") not in grouped and row.get("input_digest"):
            buckets.setdefault(_triage(row)["key"], []).append(row)
    for key, members in buckets.items():
        if len(members) < 2:
            continue
        first = _triage(members[0])
        frozen = [{"id": row["id"], "input_digest": row["input_digest"]} for row in members]
        identity = "app:group:" + _members_sha(frozen)[:24]
        shown[identity] = {"id": identity, "key": key, "at": time.time(), "class": first["class"],
                           "kind": first["kind"], "priority": first["priority"], "reason": first["reason"],
                           "pathClass": first["pathClass"], "action": first["action"],
                           "who": members[0].get("who") or "", "members": frozen}
    return [_group_card(g, rows) for g in (*stored.values(), *shown.values())
            if _group_open(g, rows) or (g.get("notice") and not g["notice"].get("seen"))]


def _listed_group(environment, group_id):
    """The group he decides: as written, or as shown and now written (with old closed groups pruned), or None."""
    path = _ask_path(environment)
    held = _read_holds(path)
    stored = (held.get("groups") or {}).get(group_id)
    if stored or group_id not in _SHOWN_GROUPS.get(str(path), {}):
        return stored

    def freeze(file_path):
        held = _read_holds(file_path)
        groups = held.get("groups") if isinstance(held.get("groups"), dict) else {}
        if group_id not in groups:
            groups[group_id] = _SHOWN_GROUPS[str(path)][group_id]
        closed = sorted((g for g in groups.values() if not _group_open(g, held["holds"])
                         and not (g.get("notice") and not g["notice"].get("seen"))
                         and not any((held["holds"].get(m["id"]) or {}).get("permit_open") for m in g["members"])),
                        key=lambda g: g["at"])
        for group in closed[:max(0, len(closed) - 50)]:
            if group["id"] != group_id:
                groups.pop(group["id"], None)
        held["groups"] = groups
        _write_holds(file_path, held)
        return groups[group_id]
    return _with_ask_file(environment, freeze)


def group_apply(group_id, decision, environment=None, decided_by=None, receipt=None, capability=None) -> dict:
    """Decide a group card. "deny_all" denies every frozen member still pending (a deny runs nothing); "approve_all"
    only when the group allows it (unsure, every member recoverable and not his data). Each member goes through
    ask_apply on its own frozen (id, digest), with the snapshot copied into its permit; a member already closed is
    skipped. Denying a real group leaves a notice on Home until he has seen it (never a silent close)."""
    environment = os.environ if environment is None else environment
    if decision not in ("approve_all", "deny_all") or type(group_id) is not str:
        raise ValueError("Approve all or Deny all on the exact group shown.")
    if type(decided_by) is not str or not decided_by.strip():
        raise ValueError("Name who decided this approval.")
    if not _holds_capability(capability, environment):  # before the deny notice is written: nothing changes without it
        raise PermissionError("Only ArchHub's running app decides an approval; nothing ran.")
    group = _listed_group(environment, group_id)
    if not group:
        raise ValueError("This group is no longer listed.")
    held = _read_holds(_ask_path(environment))
    if decision == "approve_all" and not _bulk_approvable(group, held["holds"]):
        raise ValueError("Approve each request on its own: this group holds requests that cannot be undone.")
    if decision == "deny_all" and group.get("class") == "real":
        # The notice is written BEFORE any member closes, so no failure in between can close the group silently;
        # a repeated Deny all on a group already closed, or one that already has an unseen notice, writes none.
        def note(file_path):
            stored = _read_holds(file_path)
            target = (stored.get("groups") or {}).get(group_id)
            if not target or not _group_open(target, stored["holds"]) or (
                    target.get("notice") and not target["notice"].get("seen")):
                return
            live = [stored["holds"].get(m["id"]) or {} for m in target["members"]]
            decided = sum(1 for row in live if row.get("status") != "pending")
            text = ("Denied by %s, nothing ran" % decided_by if not decided else
                    "Denied %d by %s, nothing ran for them; %d were already decided on their own"
                    % (len(live) - decided, decided_by, decided))
            target["notice"] = {"text": text, "who": decided_by, "at": time.time(), "seen": False}
            _write_holds(file_path, stored)
        _with_ask_file(environment, note)
    results = []
    rows = _read_holds(_ask_path(environment))["holds"]
    for member in group["members"]:
        snapshot = {"group": group_id, "id": member["id"], "digest": member["input_digest"]}
        live = rows.get(member["id"]) or {}
        # an id reused by a request made after this group was shown is not the member he saw (17fdb01b2ed4)
        if float(live.get("at") or 0) > float(group.get("at") or 0):
            results.append({"id": member["id"], "outcome": "skipped", "reason": "made after this group was shown"})
            continue
        try:
            card = ask_apply(member["id"], member["input_digest"], "approve" if decision == "approve_all" else "deny",
                             environment, decided_by=decided_by, receipt=receipt, snapshot=snapshot,
                             capability=capability)
            results.append({"id": member["id"], "outcome": card.get("status")})
        except ValueError as refused:
            results.append({"id": member["id"], "outcome": "skipped", "reason": str(refused)})
    done = [r for r in results if r["outcome"] != "skipped"]
    return {"group": group_id, "results": results, "decided": len(done), "skipped": len(results) - len(done)}


def group_notice_seen(group_id, environment=None) -> dict:
    """He has seen a group's close notice: it leaves Home. The group and its record stay in the file."""
    environment = os.environ if environment is None else environment

    def seen(file_path):
        stored = _read_holds(file_path)
        group = (stored.get("groups") or {}).get(group_id)
        if not group or not group.get("notice"):
            raise ValueError("This notice is no longer listed.")
        group["notice"]["seen"] = True
        _write_holds(file_path, stored)
        return {"group": group_id, "seen": True}
    return _with_ask_file(environment, seen)


def ask_reviews(environment=None) -> list:
    """Pending and closed Ask cards, from the same file decide() writes."""
    environment = os.environ if environment is None else environment
    path = _ask_path(environment)
    if not path.is_file():
        return []
    try:
        rows = list(_notification_rows(_read_holds(path)["holds"]).values())
    except OSError:
        return []
    rows.sort(key=lambda row: row.get("at") or 0)
    return [_ask_card(row) for row in rows]


def _short_result(value) -> str:
    try:
        text = json.dumps(value, default=str, ensure_ascii=False)
    except (TypeError, ValueError):
        text = str(value)
    return text[:400]


def _release_ask(replay: dict):
    from . import host_exec as host_runtime
    kind = replay.get("kind")
    if kind == 'canvas':
        from .agent_work import release
        return release(replay['payload'])
    if kind == "connector":
        if replay.get("connector") not in host_runtime.INVOKERS:
            host_runtime._ensure_registry()
        invoker = host_runtime.INVOKERS.get(replay.get("connector"))
        if invoker is None:
            raise ValueError("This connector is not connected.")
        arguments = replay.get("arguments")
        if not isinstance(arguments, dict):
            arguments = {"value": arguments}
        return invoker(replay.get("action") or "", arguments)
    if kind == "host":
        if "feeds" not in replay:
            raise ValueError("Run the host node again to review its exact inputs.")
        produced, display = host_runtime.host_exec(replay["params"], replay["feeds"])
        if produced.get("status") == "Unconfirmed":
            raise host_runtime.UnconfirmedHostRun(produced.get("log") or host_runtime.UNCONFIRMED_HOST_MESSAGE)
        if display in ("Failed", "Waiting for you"):
            note = produced.get("log") if isinstance(produced, dict) else ""
            raise ValueError(note or display)
        return produced
    if kind == "remote":
        from .cloud_relay import run_remote_effect
        return run_remote_effect(replay.get("tool") or "", replay.get("arguments") or {})
    return None


def _automatic_row(row, digest, decision, decided_by, environment) -> bool:
    """An automatic release with its fixed label, for this exact row its own rule releases right now (D-085). Called
    before the claim and again on the locked row inside it, so a row changed in between releases nothing."""
    if decision != "approve" or decided_by not in (_DRAFT_RELEASE, _ROUTINE_RELEASE):
        return False
    try:
        permissions = read_permissions(environment)
    except OSError:
        return False
    if not row or row.get("input_digest") != digest or permissions["runMode"] == "Plan only":
        return False
    if not _replay_bound(row):   # the digest is recomputed from the recorded call; a swapped replay opens nothing
        return False
    if decided_by == _DRAFT_RELEASE:
        return _draft_card(row, permissions)
    return _routine_card(row, environment, permissions)


def _automatic_release(root, digest, decision, decided_by, environment) -> bool:
    try:
        row = _read_holds(_ask_path(environment))["holds"].get(root)
    except OSError:
        return False
    return _automatic_row(row, digest, decision, decided_by, environment)


def ask_apply(root, digest, decision, environment=None, decided_by=None, receipt=None, snapshot=None, capability=None):
    """Approve releases the held action once. Deny refuses it. A second Approve does not run it again.
    decided_by: who decided, always named by the caller (no default). capability: the running server's decision
    capability (open_decision_capability); without it only an automatic release of a card its rule releases runs.
    receipt: where the decision came from (e.g. the WhatsApp message id), saved with the decision in the same write.
    snapshot: the group card's frozen (id, digest) pair this approval was given on; copied into the permit."""
    if snapshot is not None and (type(snapshot) is not dict or snapshot.get("id") != root or snapshot.get("digest") != digest):
        raise ValueError("Decide the exact approval shown.")
    environment = os.environ if environment is None else environment
    if decision not in ("approve", "deny") or type(root) is not str or type(digest) is not str:
        raise ValueError("Decide Approve or Deny on the exact approval shown.")
    if type(decided_by) is not str or not decided_by.strip():
        raise ValueError("Name who decided this approval.")
    if decision == "approve" and _AGENT_IDENTITY.match(decided_by):
        raise PermissionError("An agent never approves a card; only you do.")
    automatic = not _holds_capability(capability, environment)
    if automatic and not _automatic_release(root, digest, decision, decided_by, environment):
        raise PermissionError("Only ArchHub's running app decides an approval; nothing ran.")
    if receipt is not None and (type(receipt) is not dict or len(receipt) > 8 or not all(
            type(k) is str and type(v) is str and len(v) <= 200 for k, v in receipt.items())):
        raise ValueError("An approval receipt is a few short named values.")
    claimed = {"card": None, "row": None}

    def claim(path):
        held = _read_holds(path)
        row = held["holds"].get(root)
        if row is None or row.get("input_digest") != digest:
            raise ValueError("Decide the exact approval shown.")
        if (row.get('status') == 'pending'
                and time.time() - float(row.get('at') or 0) >= APPROVAL_NODE['params']['expire_seconds']):
            _stamp_decision(row, 'clock', 'expired')
            row.update(status='expired', permit_open=False)
            _write_holds(path, held)
        if row.get('status') == 'pending' and _recorded_decision(row):
            raise ValueError("This approval is closed.")
        if automatic and not _automatic_row(row, digest, decision, decided_by, environment):
            claimed["refused"] = True   # changed since the first check; PermissionError is an OSError, so not here
            return None
        if row.get("status") == "approved" and decision == "approve":
            claimed["card"] = _ask_card(row)
            return None
        if row.get("status") != "pending":
            raise ValueError("This approval is closed.")
        if decision == "approve" and _triage(row)["kind"] == "question":
            raise ValueError("This is a question, not an approval: reply with your answer.")
        if receipt:
            row["receipt"] = dict(receipt)
        if snapshot:
            row["permit_snapshot"] = dict(snapshot)  # the permit copies the frozen pair; _take_permit checks it
        if decision == "deny":
            _stamp_decision(row, decided_by, "denied")
            row["status"] = "declined"
            row["seal"] = _seal(row)
            _write_holds(path, held)
            claimed["card"] = _ask_card(row)
            claimed["row"] = json.loads(json.dumps(row, default=str))
            return None
        _stamp_decision(row, decided_by, "approved")
        _DECIDED[root] = digest   # the in-memory decision log this process's release re-checks
        if (row.get("replay") or {}).get("kind") == "permit":
            # A permit runs nothing here, so it is decided in this one write: there is no `releasing` in between
            # to get stuck in. If the write fails the file still says pending and the click can be repeated.
            row["status"], row["permit_open"] = "approved", True
            row["seal"] = _seal(row)
            _write_holds(path, held)
            claimed["card"] = _ask_card(row)
            claimed["permitted"] = json.loads(json.dumps(row, default=str))
            return None
        row.update(status="releasing", releasing_at=time.time())
        row["seal"] = _seal(row)
        _write_holds(path, held)
        claimed["row"] = json.loads(json.dumps(row, default=str))
        return None

    try:
        _with_ask_file(environment, claim)
    except OSError as exc:
        raise ValueError("The approval could not be saved.") from exc
    if claimed.get("refused"):
        raise PermissionError("Only ArchHub's running app decides an approval; nothing ran.")
    if claimed["card"] is not None:
        if claimed["row"] is not None and claimed["card"].get("status") == "declined":
            _hold_node_status(claimed["row"], "declined")
        if claimed.get("permitted"):
            _open_permit(claimed["permitted"], environment)   # server memory only (D-085 rev 2)
            _hold_node_status(claimed["permitted"], "approved")
        answered = claimed.get('permitted') or claimed.get('row')
        if not automatic and answered and (answered.get('replay') or {}).get('kind') == 'permit':
            try:
                from .workshop_mailbox import approval_decision
                approval_decision(answered.get('asker') or {}, answered.get('title') or 'Run',
                                  decision, root, target=answered.get('replay') or {})
            except Exception as missed:  # the decision stands; never replay the call or mint another permit
                logging.getLogger(__name__).warning('Approval %s: agent notification deferred: %s', root, missed)
        if claimed['card'].get('approvalKind') == 'canvas' and claimed['card'].get('status') == 'declined':
            from .agent_work import decline_canvas
            decline_canvas((claimed['row'].get('replay') or {})['payload'])
        return claimed["card"]
    token = _RELEASING.set(True)
    claimed_token = _CLAIMED_ASK.set({"row": claimed["row"], "environment": environment, "used": False})
    status, error, permit, outcome, refused = "approved", "", False, None, ""
    try:
        replay = claimed["row"].get("replay") or {}
        if _DECIDED.get(root) != digest or not _sealed(claimed["row"], environment):
            raise ValueError("This approval was not decided by ArchHub; nothing ran.")
        if replay.get("kind") == "permit":
            permit = True
        else:
            outcome = _release_ask(replay)
            if (replay.get('kind') == 'canvas' and replay.get('payload', {}).get('node', {}).get('type') in ('revit.export_ifc', 'revit.export_dwg', 'revit.create_sheets')
                    and isinstance(outcome, dict)):
                result = outcome.get('results', {}).get(replay['payload']['node']['id'], {})
                if result.get('status') in ('Error', 'Blocked', 'Stopped', 'Unconfirmed', 'Declined'):
                    status = 'failed'
                    error = result.get('error') or result.get('display') or 'The approved Revit action failed.'
            # The program refused the approved run (ok false, status error): his card shows that refusal, not Approved.
            if isinstance(outcome, dict) and outcome.get('ok') is False and outcome.get('status') == 'error':
                status, error = 'failed', str(outcome.get('error') or 'The program refused the approved run.')
                refused = 'Nothing ran. ' + error
    except Exception as exc:
        status, error, permit = "failed", str(exc), False
    finally:
        _CLAIMED_ASK.reset(claimed_token)
        _RELEASING.reset(token)

    def finish(path):
        held = _read_holds(path)
        row = held["holds"].get(root)
        if row is None:
            raise ValueError("This approval is no longer in the file.")
        if row.get("status") != "releasing":
            claimed["card"] = _ask_card(row)
            return
        row["status"] = status
        row["permit_open"] = bool(permit and status == "approved")
        if error:
            row["error"] = error
        if refused:
            row["summary"] = refused
        if outcome is not None:
            row["result"] = _short_result(outcome)
        row["seal"] = _seal(row)
        _write_holds(path, held)
        claimed["card"] = _ask_card(row)
        if row["permit_open"]:
            _open_permit(row, environment)
        return None

    for attempt in range(3):   # the action has run once: its outcome is written, never run again, never left `releasing`
        try:
            _with_ask_file(environment, finish)
            break
        except OSError as exc:
            if attempt == 2:
                raise ValueError("The approval could not be saved.") from exc
    _hold_node_status(claimed["row"], status)
    if status == "failed":
        raise ValueError(error or "The held action failed.")
    return claimed["card"]



# operation -> (Canvas node type, params key holding the reviewed effect, grant scope).
CANVAS_CARD_EFFECTS = {
    'revit.export_ifc': ('revit.export_ifc', '_ifc_effect', 'revit.write'),
    'revit.export_dwg': ('revit.export_dwg', '_dwg_effect', 'revit.write'),
    'revit.create_sheets': ('revit.create_sheets', '_sheet_effect', 'revit.write'),
    'revit.set_parameter_by_name': ('revit.set_parameter_by_name', '_param_effect', 'revit.write'),
    'revit.renumber_rename': ('revit.renumber_rename', '_renumber_effect', 'revit.write'),
    **{op: ('autocad.verb', '_acad_effect', 'autocad.write') for op in (
        'autocad.layer_create', 'autocad.layer_delete', 'autocad.layer_set_current', 'autocad.layer_modify',
        'autocad.layer_freeze', 'autocad.layer_thaw', 'autocad.layer_lock', 'autocad.layer_unlock',
        'autocad.layer_hide', 'autocad.layer_show')},
}


def _current_revit_card(operation):
    if operation not in CANVAS_CARD_EFFECTS:
        raise ValueError("Unsupported Canvas approval operation.")
    node_type, effect_key, _scope = CANVAS_CARD_EFFECTS[operation]
    active = _CLAIMED_ASK.get()
    if not active or active['used']:
        raise ValueError('The Revit operation requires its one-shot Canvas approval.')
    row = active['row']
    current = _read_holds(_ask_path(active['environment']))['holds'].get(row['id'])
    if (not current or current.get('status') != 'releasing' or current.get('input_digest') != row['input_digest']
            or current.get('replay') != row.get('replay') or _DECIDED.get(row['id']) != row['input_digest']
            or not _sealed(current, active['environment'])):
        raise ValueError('The Revit approval is no longer releasing this exact call.')
    replay = row.get('replay') or {}
    payload = replay.get('payload') or {}
    node = payload.get('node') or {}
    if replay.get('kind') != 'canvas' or node.get('type') != node_type or (
            node_type == 'autocad.verb' and node.get('params', {}).get('operation') != operation):
        raise ValueError('This approval does not cover the requested Revit operation.')
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    if digest != row['input_digest']:
        raise ValueError('The reviewed Revit payload changed.')
    effect = node.get('params', {}).get(effect_key)
    if not isinstance(effect, dict) or effect.get('pending_write', {}).get('author') != 'archhub/canvas':
        raise ValueError('The reviewed Revit request has no Canvas service origin.')
    if node_type == 'autocad.verb' and effect['pending_write'].get('operation') != operation:
        raise ValueError('This approval does not cover the requested AutoCAD operation.')
    return active, row, node, effect


def canvas_ifc_grant(effect):
    return canvas_revit_grant('revit.export_ifc', effect)


def canvas_revit_grant(operation, effect):
    from .nodeslib_v2_engines import _digest_payload
    _active, row, node, expected = _current_revit_card(operation)
    if effect != expected:
        raise ValueError('Revit inputs differ from the approved call.')
    return {'caller': 'archhub', 'session': 'canvas', 'work': node['id'], 'action': operation,
            'scope': CANVAS_CARD_EFFECTS[operation][2], 'input_digest': _digest_payload(expected), 'digest': row['input_digest'],
            'approval_id': row['id']}


def verify_canvas_ifc_grant(request):
    operation = request.get('operation')
    active, _row, _node, effect = _current_revit_card(operation)
    expected = canvas_revit_grant(operation, effect)
    if (request.get('scope') != expected['scope']
            or request.get('input_digest') != expected['input_digest'] or request.get('grant') != expected):
        raise ValueError('The Revit grant does not bind this exact approved call.')
    active['used'] = True
    return {'ok': True}

def _ask(request, decision):
    """The Studio Approve (founder) or his WhatsApp reply (founder (WhatsApp), with its receipt). The capability is
    the running server's own; a request from anywhere else carries none and is refused in ask_apply."""
    receipt = request.get("receipt")
    capability = request.get("capability")
    if receipt is None:
        return ask_apply(request.get("id"), request.get("digest"), decision, decided_by="founder", capability=capability)
    return ask_apply(request.get("id"), request.get("digest"), decision, decided_by="founder (WhatsApp)",
                     receipt=receipt, capability=capability)


APPROVALS["ask"] = _ask


def _group(request, decision, environment=None):
    """Approve all / Deny all on a group card, for exactly the frozen members shown (digest = their pairs' hash)."""
    environment = os.environ if environment is None else environment
    shown = _SHOWN_GROUPS.get(str(_ask_path(environment)), {}).get(request.get("id"))
    group = (_read_holds(_ask_path(environment)).get("groups") or {}).get(request.get("id")) or shown
    if not group or request.get("digest") != _members_sha(group["members"]):
        raise ValueError("Decide the exact group shown.")
    receipt = request.get("receipt")
    return group_apply(request["id"], decision + "_all", environment,
                       decided_by="founder (WhatsApp)" if receipt else "founder", receipt=receipt,
                       capability=request.get("capability"))


APPROVALS["group"] = _group


def held_reason(decision: dict, reason: str) -> str:
    """The deny text for an agent whose hook cannot hold a call: the card to approve, then retry once."""
    hold = decision.get("hold")
    if not hold:
        return reason + " No approval card could be saved, so this call stays blocked."
    return (reason + ' Held for approval: card "%s" (%s). After the founder approves it in ArchHub, retry this exact '
            'call once; a changed call needs a new approval.' % (_ASK_TITLES.get(decision.get("action"), "Run"), hold))


def render(decision: dict, vendor: str, event_name: str = "PreToolUse") -> dict:
    """The decision in each agent's own hook wire format."""
    vendor = _ALIAS.get(vendor, vendor)
    reason = "ArchHub refused: " + "; ".join(_REASONS.get(r, r) for r in decision["rules"]) + \
             ". Everything else stays allowed." if decision["verdict"] == "refuse" else \
             "ArchHub asks: " + " ".join(decision["notes"]) if decision["verdict"] == "ask" else " ".join(decision["notes"])
    if vendor == "opencode":
        return decision
    if decision["verdict"] == "allow":
        return {}
    if vendor == "codex" and decision["verdict"] == "ask":
        # Codex's PreToolUse parses "ask" but runs the call (developers.openai.com/codex/hooks), so an ask is a deny
        # naming the card; his Approve opens a one-shot permit (_take_permit) the exact same call takes on retry.
        return {"hookSpecificOutput": {"hookEventName": event_name, "permissionDecision": "deny",
                                       "permissionDecisionReason": held_reason(decision, reason)}}
    if vendor in ("claude-code", "codex"):
        if decision["verdict"] in ("refuse", "ask"):
            return {"hookSpecificOutput": {"hookEventName": event_name, "permissionDecisionReason": reason,
                                           "permissionDecision": "deny" if decision["verdict"] == "refuse" else "ask"}}
        return {"hookSpecificOutput": {"hookEventName": event_name, "additionalContext": reason}}
    if decision["verdict"] in ("refuse", "ask"):  # gemini-cli, antigravity: no "ask" decision, so an ask is a deny naming the card
        return {"decision": "deny", "reason": held_reason(decision, reason) if decision["verdict"] == "ask" else reason}
    return {"systemMessage": reason}


# ---- a late check never stops routine work (founder 2026-12-25) -------------------------
# The starter registered with --within 30 refuses at two thirds of it, about 20 s after it began. The full check gets
# until 14 s from this script's first line: about 6 s stay for the interpreter's start before that line, the short test
# below and the answer, on a busy PC. Then only a call with no sign of harm runs; the rest is held, as the starter
# would have held it. A check that fails is not late: it keeps its own answer.
_LATE_AFTER = 14.0
_LATE_RULE = "late, let through"
_LOCAL_READS = frozenset(("read", "glob", "grep", "ls", "list", "view", "notebookread", "read_file",
                          "read_many_files", "search_file_content"))
_LATE_WRITES = frozenset(("write", "edit", "multiedit", "notebookedit", "write_file", "replace"))  # never apply_patch
# Messages and tasks inside ArchHub and between his own sessions, by full name: a Slack or Gmail send is not here.
_LATE_MESSAGES = frozenset(name.casefold() for name in ("SendMessage", "ListAgents", "ToolSearch", *(
    "mcp__archhub_agent_coordination__" + verb for verb in (
        "declare", "read", "send", "task_list", "task_open", "task_create", "task_claim", "task_complete",
        "task_release")), *(
    "mcp__ccd_session_mgmt__" + verb for verb in ("send_message", "list_sessions", "get_session", "list_events"))))
_LATE_MODES = ("Run, ask for risky", "Run without asking", APPROVED_UP_FRONT)
# Secrets, credentials, approval and settings files, hooks and start-up scripts, private and client folders, shares.
_PROTECTED = re.compile(
    r"(?i)(?:^|[\\/\s\"'=])(?:\.env\b|\.ssh|\.aws|\.azure|\.git(?=[\\/\n]|$)|\.claude|\.codex|\.gemini|\.archhub|"
    r"\.config[\\/]|\.npmrc|\.pypirc|\.netrc|id_rsa|id_ed25519)|\.(?:pem|pfx|p12|key|kdbx)\b|"
    r"secret|credential|passw|api_?key|approv|permission|workspaces|profile\.ps1|"
    r"\.bashrc|\.profile\b|\\\\|//|20\.CLIENTS|60\.PERSONAL|62\.LIFE-AREAS|AppData[\\/]+(?:Local|Roaming)[\\/]+ArchHub")
# Anywhere in a path or folder name, except the two ordinary names "agent-hooks" and "tokeniz(er)".
_PROTECTED_NAME = re.compile(r"(?i)(?<!agent[-_])hook|token(?!i[sz])|settings|startup")
_AGENT_WORKTREE = re.compile(r"(?i)[\\/]\.(?:claude|codex|gemini)[\\/]worktrees[\\/](?!\.\.?(?:[\\/\n]|$))[^\\/\n]+")
_LATE_SECRET = re.compile(r"(?:(?<![A-Za-z0-9])|(?<=%3[Dd])|(?<=\\n))sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|"
                          r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]+|"
                          r"Bearer\s+(?=[A-Za-z0-9._~+/=|:\"%-]*\d)[A-Za-z0-9._~+/=|:\"%-]{16,}|"
                          r"\bAKIA[0-9A-Z]{16}|\bxox[abposr]-[A-Za-z0-9-]{10,}|\bgithub_pat_[A-Za-z0-9_]{22,}|"
                          r"\bAIza[0-9A-Za-z_-]{30,}|-----BEGIN[A-Z ]*PRIVATE KEY-----")


# "secret: tomorrow" is a sentence. It is let pass only when the WHOLE rest of its line is plain words: one word
# with a digit, a symbol, an inner capital or 16 letters holds the message, and so does a named kind of secret.
_PLAIN_LABEL = re.compile(r"(?i)(?<![\w-])(secret|token)[ \t]*[:=][ \t]*([^\n]*)")
_COMPOUND_LABEL = re.compile(r"(?i)(?:client|access|refresh|api|app|auth|session|private|signing|webhook|consumer|"
                             r"password|passwd|pwd|key|secret|token)[\s_:=-]*$")
_PLAIN_WORD = re.compile(r"[a-z]{0,15}")
_QUANTITY = re.compile(r"\d{1,6}%?|\d{1,3}(?:,\d{3})+|OK")  # "token: 12,000 used": a count, not a token


def _without_plain_sentence(found) -> str:
    words = [word.strip(".,;!?()'\"") for word in found.group(2).split()]
    counts = found.group(1).lower() == "token"
    plain = (words and not found.group(2).startswith(('"', "'")) and not
             _COMPOUND_LABEL.search(found.string, max(0, found.start() - 40), found.start())) and all(
        _PLAIN_WORD.fullmatch(word) or counts and _QUANTITY.fullmatch(word) for word in words)
    return " " if plain else found.group(0)


_TOKEN_LABEL = re.compile(r"(?i)(?<![\w-])token\s*[:=]\s*\S")


def _carries_a_key(data, late: bool = False) -> bool:
    """A message with the shape of a key or password in its text: the full check and the late one both hold it.
    The late one also holds the sentences the full check lets pass."""
    from nodelang.runtime_credentials import _LOOKS_LIKE_A_SECRET
    for value in _strings(data):
        if _LATE_SECRET.search(value):
            return True
        rest = _PLAIN_LABEL.sub(_without_plain_sentence, value)
        if _TOKEN_LABEL.search(rest):
            return True
        value = value if late else rest
        # "skill-creator" alone has the sk- outline of a key; a word with no digit is a word.
        if _LOOKS_LIKE_A_SECRET.search(value) and not re.fullmatch(r"(?i)(?:sk|pk)[a-z_-]*", value):
            return True
    return False


# "settings" in the name of an ordinary source file is a word, not his settings; .json and .toml stay protected.
_SOURCE_SETTINGS = re.compile(r"(?i)settings(?=[^\\/\n]*\.(?:py|js|jsx|mjs|ts|tsx|css|scss|html|cs|rs|go|java|vue)$)")
# A write into an agent-hooks folder is never a late one, whatever stands above the folder.
_HOOK_FOLDER = re.compile(r"(?i)(?<![\w.])03\.AGENT-HOOKS" + _PATH_END)
_LATE_HARM = re.compile(
    r"(?i)deploy|publish|(?<![a-z])(?:rm|del|rmdir|unlink|delete|remove|erase|purge|clean|release|push|pay|send|upload|"
    r"install|uninstall|reset|restore|checkout|force)(?![a-z])")


def _settings_allow(environment, names: set) -> bool:
    """False: he set a tool Off or Ask for this call, or a settings file is there and cannot be read. Reads only."""
    for held in _settings_dir(environment).glob("*.json"):
        try:
            json.loads(held.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return False
    return not any(mode != "Allowed" and any(fnmatch.fnmatchcase(name, str(pattern).lower()) for name in names)
                   for pattern, mode in read_permissions(environment)["tools"].items())


def _plain_local_call(payload, vendor: str, environment):
    """The event of a call that names no host program, no protected place and no tool he set Off or Ask, else None."""
    event = normalize(payload, _ALIAS.get(vendor, vendor))
    tool, data = event["tool"].casefold(), event["input"]
    if not isinstance(data, dict) or "host" in data or "connector" in data or _HOST_TOOL.search(tool):
        return None
    text = "\n".join(_strings(data))
    # the worktree the call itself works in: only that one is taken out of a path; another one stays held
    owns = set()
    for folder in (data.get("workdir"), event["cwd"]):
        found = _AGENT_WORKTREE.search(os.path.normpath(str(folder))) if folder else None
        if found:
            own = found.string[:found.end()]
            owns |= {os.path.normcase(own), os.path.normcase(str(Path(own).resolve()))}

    def inside(path: str) -> str:
        normal = os.path.normcase(os.path.normpath(path))
        # a call from outside any worktree may write inside one; one agent's worktree never writes into another's
        found = _AGENT_WORKTREE.search(normal)
        mine = bool(found and normal[found.end():]) if not owns else any(
            normal == own or normal.startswith(own + os.sep) for own in owns)
        return _AGENT_WORKTREE.sub("", path, count=1) if mine else path

    said = [str(data.get(key) or "") for key in ("command", "cmd", "pattern", "glob")]
    # a command as the shell reads it, so quotes or backslashes never split a protected name
    bare = re.sub(r"[\"'\\]", "", "\n".join(said[:2]))
    # a named file, without the call's own worktree folder; ".." is folded first, so climbing out stays seen
    said += [_SOURCE_SETTINGS.sub("", inside(os.path.normpath(str(data[key]))))
             for key in ("file_path", "path", "filePath", "notebook_path") if data.get(key)]
    # the folder it works in, without the call's own worktree folder, each name in it a folder name
    folders = [inside(str(folder)) + "/" for folder in (
        data.get("workdir") or "", data.get("cwd") or "", event["cwd"]) if folder]
    # and where a relative path really lands, so ../.. out of a worktree is seen
    where = "\n".join(said + [bare] + folders + [_SOURCE_SETTINGS.sub("", inside(str(_call_path(event))))])
    text += "\n" + bare
    lines = "\n".join([str(data.get(key) or "") for key in ("command", "cmd", "pattern", "glob")] + [bare])
    if (_PROTECTED.search(where) or _PROTECTED_NAME.search(where) or re.search(r"(?i)token|settings|hook|startup", lines) or _PRIVATE_PATH.search(text) or _OTHERS_PATH.search(text)
            or BANNED_PACKAGES.search(text) or not _settings_allow(environment, {tool, tool.split("__")[-1]})):
        return None
    return event


def _plain_work(command: str) -> bool:
    """Everyday shell work by a closed list: looking around, building, testing, a local commit."""
    if (not command.strip() or re.search(r"[$`<>(){}@%\r\n]|(?<!&)&(?!&)", command)
            or _LATE_HARM.search(command) or _LATE_HARM.search(re.sub(r"[\"'\\]", "", command))):
        return False
    for statement in re.split(r"&&|;|\|", command):  # a pipe runs only when every part is listed
        words = statement.split()
        if not words:
            return False
        name, args = words[0].casefold(), [re.sub(r"[\"'\\]", "", word) for word in words[1:]]  # as the shell reads it
        first = args[0].casefold() if args else ""
        if name in ("pwd", "whoami", "ls", "dir", "cat", "head", "tail", "wc", "grep", "echo", "mkdir", "cd",
                    "pytest", "msbuild", "tsc"):
            continue
        if name == "date" and all(word.startswith("+") or word in ("-u", "-Iseconds") for word in args):
            continue
        if name == "rg" and not any(word.startswith(("--pre", "--hostname-bin")) for word in args):
            continue
        if name == "git" and first in ("status", "log", "diff", "show", "rev-parse", "add", "commit") and not any(
                word.startswith(("--out", "--ext", "--textconv")) for word in args):
            continue
        if name in ("npm", "pnpm", "yarn") and (first == "test" or first == "run" and len(args) > 1
                                                and args[1] in ("build", "test", "lint", "typecheck")):
            continue
        if name in ("python", "py") and args[:2] == ["-m", "pytest"]:
            continue
        if name in ("dotnet", "cargo") and first in ("build", "test", "check"):
            continue
        return False
    return True


def _session_card_allows(event, environment) -> bool:
    """The asking session's card restricts nothing: no tool off, no read-only agent, a run mode that asks nothing for
    routine work. A direct read-only lookup (no engine, no write); the query stops after 3 s, which
    fits inside the starter's limit after the 14 s of the full check. Anything not ruled out is False or raises: held."""
    native = str(event.get("session") or "")
    database = state_directory(environment) / "workshop" / "messages.sqlite3"
    document = None
    if native and database.exists():
        # A locked store waits SQLite's own 5 s: the call is then held, here or by the starter's limit.
        reader = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            deadline = time.monotonic() + 3.0
            reader.set_progress_handler(lambda: time.monotonic() > deadline, 1000)
            tables = {row[0] for row in reader.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            found = reader.execute(
                "SELECT record FROM workshop_declarations WHERE CASE WHEN instr(record,?) THEN "
                "json_extract(record,'$.native_session_id')=? OR json_extract(record,'$.session')=? END "
                "ORDER BY root LIMIT 1", (json.dumps(native)[1:-1], native, native)).fetchone() \
                if "workshop_declarations" in tables else None
            if found and "workshop_tasks" in tables:
                row = json.loads(found[0])
                # as session_file: the row's task, else the id older builds gave it (workshop_tasks._declared_id)
                work = row.get("work") or "declared-" + hashlib.sha256(
                    ("agent\0" + row["session"]).encode()).hexdigest()[:32]
                task = reader.execute("SELECT session_path FROM workshop_tasks WHERE id=?", (work,)).fetchone()
                if task and task[0]:
                    held = Path(task[0])
                    if held.stat().st_size > 8 * 1024 * 1024:
                        return False
                    document = json.loads(held.read_text(encoding="utf-8-sig"))
        finally:
            reader.close()
    for node in (document or {}).get("nodes", []):
        if node.get("type") == "thing.session":
            values = node.get("params") or {}
            if values.get("tools_off") or values.get("read_only_agents"):
                return False
    event["_late_scope"] = approval_scope(document, environment, _call_path(event))
    return event["_late_scope"]["mode"] in _LATE_MODES


def _stored_ask(event, environment) -> bool:
    """He saved Ask for this call's class (General, workspace or project row): a late check holds it, except in
    Run without asking. A default never counts."""
    scope = event["_late_scope"]
    policy = read_permissions(environment).get("standing") or {}
    rows = [policy.get("General", {}), *policy.get("Workspace", {}).values(), *policy.get("Project", {}).values()]
    if scope["mode"] == "Run without asking" or not any("Ask" in row.values() for row in rows):
        return False
    kind = standing_action(event, classify(event, environment)[0])
    scopes, project = _standing_context(event, scope, environment)
    value = policy.get("General", {}).get(kind)
    for level, owner in [*(("Workspace", name) for name in scopes), ("Project", project)]:
        value = policy.get(level, {}).get(owner, {}).get(kind, value)
    return value == "Ask"


def _late_event(payload, vendor: str, environment):
    """The event of a call with no sign of harm, which may run although the full check is late; else None."""
    if "approval" in payload:
        return None  # malformed: the full check blocks it, so a late one holds it
    event = _plain_local_call(payload, vendor, environment)
    if event is None:
        return None
    tool, data = event["tool"].casefold(), event["input"]
    if tool in _LOCAL_READS:
        return event
    command = data.get("command") or data.get("cmd")
    if tool in _LATE_MESSAGES:
        to = data.get("recipient") or data.get("target") or data.get("to")
        if _outside_recipient(str(to or "")) or _public_target(data):
            return None
        if _carries_a_key(data, late=True):
            return None
        allowed = _session_card_allows(event, environment) and not _stored_ask(event, environment)
        return event if allowed else None
    if tool in _LATE_WRITES:
        target = next((str(data[key]) for key in ("file_path", "path", "filePath", "notebook_path") if data.get(key)), "")
        loose = read_permissions(environment)["rules"]["loose-root-file"]  # the full check refuses it: so does late
        plain = bool(target) and not (loose["state"] == "On" and loose["onViolation"] == "Refuse"
                                      and _rule_applies(loose, _ALIAS.get(vendor, vendor))
                                      and loose_root_file(event["tool"], target, loose["params"]))
        landing = os.path.normpath(os.path.join(str(event.get("cwd") or ""), target))
        plain = plain and not _HOOK_FOLDER.search(landing)
    else:
        plain = bool(_SHELL.match(tool) and isinstance(command, str) and _plain_work(command)
                     and not _money_or_deploy(tool, tool, data, event.get("cwd") or ""))
    # what the full check's own protected-settings rule would hold is never a late run
    if not plain or protected_config(event, classify(event, environment)[0], environment)[0]:
        return None
    if not _session_card_allows(event, environment) or _stored_ask(event, environment):
        return None
    for held in _settings_dir(environment).glob("*.json"):  # Settings > This PC: a read-only workspace
        rows = json.loads(held.read_text(encoding="utf-8-sig")).get("roots")
        if any(isinstance(row, dict) and row.get("readOnly") and row.get("path")
               and _under(_call_path(event), Path(row["path"]))
               for row in (rows if isinstance(rows, list) else [])):
            return None
    return event


def _check(vendor_name: str, raw: bytes) -> tuple[str, int]:
    """The full check: (the one line to print, exit code)."""
    payload = {}
    event_name = "PreToolUse"
    exit_code = 0
    malformed = False
    try:
        payload = json.loads(raw or b"{}")
        if type(payload) is not dict:
            raise ValueError("The hook payload is not an object.")
        tool_named = any(isinstance(payload.get(key), str) and payload[key] for key in ("tool_name", "tool", "toolName"))
        if "approval" in payload and not tool_named:
            print("Answer approvals in the ArchHub app.", file=sys.stderr)
            return "{}\n", 0
        event_name = payload.get("hook_event_name") or event_name
        if event_name in _AFTER_TOOL_EVENTS:
            try:  # the call already ran: the one closer (_close_ran_cards) takes its card out; it never stops anything
                _close_ran_cards(payload, vendor_name, os.environ)
            except Exception as missed:  # noqa: BLE001
                print("ArchHub: the card for this call stays listed (%s)." % type(missed).__name__, file=sys.stderr)
            return "{}\n", 0
        # A tool call names its tool and carries its input; an approval key inside one is never an Approve. A malformed
        # call is blocked, a read too (Codex t1g-b9 #9); only a decision that fails on a well-formed read lets it continue.
        if (not tool_named or "approval" in payload
                or not any(key in payload for key in ("tool_input", "args", "toolArgs", "input"))):
            malformed = True
            raise ValueError("The pre-tool payload is malformed (no tool, no input, or an approval key).")
        decision = decide(payload, vendor_name)
        out = render(decision, vendor_name, event_name)
    except Exception as exc:
        try:
            action, _facts = classify(normalize(payload, vendor_name), os.environ)
        except Exception:
            action = "unknown"
        read_only = action == "read" and not malformed
        fallback = {"verdict": "allow" if read_only else "refuse", "notes": [],
                    "rules": [] if read_only else ["Approval policy is unavailable"]}
        outcome = "read continues" if read_only else "call blocked"
        print(f"ArchHub hook decision unavailable ({type(exc).__name__}); {outcome}.", file=sys.stderr)
        out = render(fallback, vendor_name, event_name)
        exit_code = 0 if read_only else 2
    return json.dumps(out, ensure_ascii=True) + "\n", exit_code


def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="ArchHub hook decision (one function for every agent)")
    parser.add_argument("--vendor", required=True, choices=VENDORS + tuple(_ALIAS) + ("cursor",))
    args = parser.parse_args(argv)
    raw = sys.stdin.buffer.read(4 * 1024 * 1024 + 1)
    try:
        payload = json.loads(raw or b"{}")
    except ValueError:
        payload = None  # the full check says what an unreadable payload gets
    if (args.vendor == "cursor" and type(payload) is dict and "approval" not in payload
            and payload.get("hook_event_name") in ("stop", "beforeSubmitPrompt")):
        from .native_agent_hooks import emit_cursor_hook
        return emit_cursor_hook(payload)
    answer = []
    run = contextvars.copy_context().run
    checking = threading.Thread(target=lambda: answer.append(run(_check, args.vendor, raw)), daemon=True)
    checking.start()
    checking.join(max(0.0, _LATE_AFTER - (time.monotonic() - _STARTED)))
    late = checking.is_alive()
    if answer:  # an answer already given is never replaced
        text, code = answer[0]
    else:
        event = None
        if late:
            try:
                event = _late_event(payload, args.vendor, os.environ)
            except Exception:  # noqa: BLE001 - unreadable: held
                event = None
        if answer:  # the full check answered during the short test: its answer stands
            text, code = answer[0]
        elif late and type(payload) is dict and payload.get("hook_event_name") in _AFTER_TOOL_EVENTS:
            text, code = "{}\n", 0  # the call already ran: nothing to hold
        elif event is not None:
            log_decision(os.environ, event=event, action="late", verdict="allow", rules=[_LATE_RULE])
            text, code = "{}\n", 0
        else:  # harm may follow, or the check crashed: held
            name = str(payload.get("hook_event_name") or "PreToolUse") if type(payload) is dict else "PreToolUse"
            held = {"verdict": "refuse", "notes": [], "rules": ["check-late"]}
            text, code = json.dumps(render(held, args.vendor, name)) + "\n", 0 if late else 2
    sys.stdout.write(text)
    sys.stdout.flush()
    if late and __name__ == "__main__":
        os._exit(code)  # the unfinished check never prints a second answer
    return code


if __name__ == "__main__":
    _COLD_HOOK = True
    raise SystemExit(main())
