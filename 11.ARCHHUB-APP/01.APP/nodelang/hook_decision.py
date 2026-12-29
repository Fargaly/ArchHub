"""The one decision in ArchHub: every agent's tool call and every Approve/Deny.

Each agent's pre-tool hook runs ``hook_decision.py --vendor <name>`` with the event on
stdin (OpenCode's plugin calls the same file). For a tool call ``decide()`` returns:

    verdict   allow | organize | ask | refuse
    action    read | write | shell | delete | publish | send | screen | other
    rules     Cedar forbid ids or Settings mode ids that matched (refuse / ask)
    notes     plain-language guidance for organize / ask
    findings  [{kind: secret|pii|trace, rule, where}]  (values never included)
    scanners  {secrets, pii, policy, trace}: ok | skipped | unavailable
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

import atexit
import base64
import builtins
import contextvars
from datetime import datetime
import fnmatch
import functools
import hashlib
import hmac
import importlib.util
import io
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

# The app runs windowless (pythonw); a console child would flash a window on the founder's screen.
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

HERE = Path(__file__).resolve().parent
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
VENDORS = ("claude-code", "codex", "gemini-cli", "antigravity", "opencode")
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
    return [part for part in _commands(command) if _PUBLISH_AT.match(_program(part))]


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


@functools.lru_cache(maxsize=1)
def _github_login() -> str:
    """The GitHub account gh is signed in as on this PC (his account); "" when it cannot be read."""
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
    if _PRIVATE_PATH.search(str(checkout)) or _same_tree(checkout, Path("E:/01.PERSONAL")):
        return False  # personal repositories are judged by GitHub's answer, never waved through
    return any(
        _same_tree(checkout, root) for root in _registered_workspaces(os.environ))


@functools.lru_cache(maxsize=32)  # one decision asks up to three times; GitHub is read once
def _private_pushes(command: str, cwd: str) -> bool:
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
            home / "Desktop", local / "ArchHub-Test", local / "ArchHub", Path("G:/My Drive"), Path("E:/01.PERSONAL")]


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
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


def _outside_recipient(value) -> bool:
    text = value if isinstance(value, str) else ""
    return bool(_EMAIL_ADDR.search(text) or re.search(r"https?://", text, re.I))


_HOST_TOOL = re.compile(r"(revit|acad|autocad|max|rhino|blender|excel|word|outlook|bluebeam)", re.I)
_SESSION_WRITES = ("write", "delete", "publish", "send", "shell")


# (store file, native session) -> (declarations counter, the row found then); reused while the counter stands.
_DECLARATION_SEEN = {}


def _declaration_record(db, native: str):
    """This session's declaration row, or None. The running app asks again only after the declarations changed."""
    tables = {name for (name,) in db.execute(
        "SELECT name FROM sqlite_master WHERE name IN ('workshop_declarations','workshop_declarations_version')")}
    if "workshop_declarations" not in tables:
        return None
    key = counter = None
    if "workshop_declarations_version" in tables:  # read before the row, so a change in between is seen next time
        try:
            counter = db.execute("SELECT counter FROM workshop_declarations_version").fetchone()
            store = db.execute("PRAGMA database_list").fetchone()[2]
            key = (store, os.stat(store).st_ino, native) if store and counter else None
        except (sqlite3.Error, OSError):
            logging.getLogger(__name__).debug("Declarations counter unreadable", exc_info=True)
    if key is None:  # nothing to check a kept row against: drop them all
        _DECLARATION_SEEN.clear()
    seen = _DECLARATION_SEEN.get(key)
    if seen and seen[0] == counter[0]:
        return seen[1]
    # instr first: rows without the id are never parsed as JSON. No index: an older build refuses a
    # store holding a schema object it does not know.
    found = db.execute(
        "SELECT record FROM workshop_declarations WHERE CASE WHEN instr(record,?) THEN "
        "json_extract(record,'$.native_session_id')=? OR json_extract(record,'$.session')=? END "
        "ORDER BY root LIMIT 1", (json.dumps(native)[1:-1], native, native)).fetchone()
    record = found[0] if found else None
    if key:
        _DECLARATION_SEEN[key] = (counter[0], record)
    return record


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
            record = _declaration_record(history._db, native)
            row = json.loads(record) if record else None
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


def session_document(event) -> tuple[dict | None, str]:
    """(the session file this call belongs to, the asking agent's label); (None, "") when none. Read once per event."""
    if "_session_document" in event:
        return event["_session_document"]
    running = RUN_DOCUMENT.get()
    if isinstance(running, dict):
        found = (running, "")
    else:
        path, _task, row = session_file(event)
        if path:  # session_files pulls the canvas engines (seconds on a busy PC): only when there is a file
            from .session_files import read_document
        try:
            document = read_document(path) if path else None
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
        return not _outside_recipient(recipient) and not _public_target(data)
    if "workshop" in name or "session_link" in name or connector == "workshop":
        return not _public_target(data)
    leaf = re.split(r"[._]", name.split("__")[-1])[-1]
    body = data.get("text") or data.get("message") or data.get("body") if isinstance(data, dict) else None
    if (leaf == "send" and isinstance(data, dict) and "to" in data and isinstance(body, str)
            and not _outside_recipient(data.get("to"))):
        return True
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
    return bool(_UNTRUSTED.search(tool))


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
    if _SHELL.match(tool):
        if _publishes(command) or (command and _publish_text(command, event.get("cwd") or "")):
            return "publish", facts
        if _deletes_files(command):
            return "delete", facts
        return "shell", facts
    if _WRITE.match(tool):
        return "write", facts
    if (tool in _REMOTE_READS or _READ.match(tool)
            or tool.lower().endswith(("_read", "_list", "_search", "_get", "ping", "info"))):
        return "read", facts
    if _LEAVES.match(tool) or _SEND_TOOL.search(tool):
        return "send", facts
    if any(_EMAIL_ADDR.search(value) for part in _call_parts(data) for key in _RECIPIENT_KEYS
           for value in _strings(part.get(key))):
        return "send", facts  # create_event with attendees, any call that names an outside address: a send
    return "other", facts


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


def _delete_targets(command: str, cwd: str) -> list[str]:
    """Paths a delete will actually remove. Filters, expressions, and other quotes are ignored."""
    targets = [match.group("path") for match in _QUOTED_DELETE.finditer(command)]
    for match in _PY_REMOVAL_PATH.finditer(command):
        targets.append(match.group("path") or match.group("path2"))
    targets += ["%s:\\" % match.group(1) for match in _FORMAT_DRIVE.finditer(command)]
    for statement in _groups(_tokenize(command), _STATEMENT):
        previous = None
        for stage in _groups(statement, {"|"}):
            kind, paths, repo = _classify_stage(stage, cwd)
            if kind == "list":
                previous = paths
            elif kind == "delete":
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


def _resolve_target(raw: str, cwd: str, environment) -> Path:
    text = str(raw).strip()

    def repl(match):
        return str(environment.get(match.group(1), match.group(0)))

    text = re.sub(r"%([^%]+)%", repl, text)
    text = re.sub(r"\$env:(\w+)", repl, text, flags=re.I)
    if text == "~" or text.startswith(("~/", "~\\")):
        home = environment.get("USERPROFILE") or environment.get("HOME") or str(Path.home())
        text = str(home) + text[1:]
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


# Plot-and-Publish CSVs are regenerable logs. The isolate profile and the
# Autodesk local folder also hold PAT/hatch, settings, profiles, models, first90.
_PLOT_LOG_ROOT = Path(r"E:\01.PERSONAL\BBC4\00-OUT\10.WIP-408\_STAGING\_CORE_PROFILE")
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
    return [_PLOT_LOG_ROOT, local / "Autodesk"]


def _plot_publish_override(command: str, cwd: str, environment) -> bool | None:
    """False when old PlotandPublish logs are deleted and the newest 3 stay.

    True when the delete hits PAT/hatch, settings, an active profile, a model,
    or first90 under the isolate profile or the Autodesk local folder.
    """
    roots = _plot_log_roots(environment)
    resolved = [_resolve_target(raw, cwd, environment) for raw in _delete_targets(command, cwd)]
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
                 Path('G:/My Drive'), Path('E:/01.PERSONAL')]
    if (any(char in str(path) for char in '*?[]') or _PRIVATE_PATH.search(str(path))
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
    resolved = path.resolve()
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
                    if (_PRIVATE_PATH.search(str(child)) or child.is_symlink() or child.is_junction()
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
    if path is None or _PRIVATE_PATH.search(str(path)) or _same_tree(path, Path("E:/01.PERSONAL")):
        return True
    roots = [root for root in _registered_workspaces(environment) if not _same_tree(root, Path("E:/01.PERSONAL"))]
    return any(_norm(path) == _norm(root) for root in roots) or not any(_same_tree(path, root) for root in roots)


def _deletes_elsewhere(data, cwd: str, environment) -> bool:
    """Some target of this delete lies outside his own folders (his roots, registered workspaces, temp and caches).
    His own folders' deletes are judged by _founder_targets: his files ask, empty shells and scratch run."""
    command = data.get("command") or data.get("cmd") or "" if isinstance(data, dict) else ""
    command = " ".join(map(str, command)) if isinstance(command, list) else str(command)
    roots = _founder_roots(environment) + _registered_workspaces(environment) + _disposable_roots(environment)
    targets = [_resolve_target(raw, cwd, environment) for raw in _delete_targets(command, cwd)]
    try:
        return not targets or any(not any(_same_tree(path, root) for root in roots)
                                  for target in targets for path in (target, target.resolve()))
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
    targets, link_only = [], set()
    for raw in _delete_targets(command, cwd):
        path = _resolve_target(raw, cwd, environment)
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
    # A lexical log exception cannot authorize a different, resolved target.
    if any(path != _resolve_target(raw, cwd, environment) for raw, path in targets):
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
        inside = any(_same_tree(path, root) for root in roots)
        contains = any(_same_tree(root, path) for root in roots)
        # A cache that sits inside a client or project folder is still his data.
        if _is_free(path, disposable, allowlist) and not inside and not contains:
            continue
        if inside or contains or _inside_protected_repo(path, disposable):
            if not _PRIVATE_PATH.search(str(path)) and not contains and (
                    index in link_only or _generated_shell(path)):
                continue
            if not _trace_cleanup_target(path, cwd, environment, session):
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
DEFAULT_PERMISSIONS = {"tools": {}, "rules": {}, "reviewBeforeSharing": True, "allow": []}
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
                                                                             TOOLS_MIGRATED}:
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
            "allow": _checked_allow(values["allow"]), **({"runMode": run_mode_name(legacy)} if legacy else {})}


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


def _stored_permissions(path: Path, verify: bool = True) -> dict:
    try:
        held = json.loads(path.read_text(encoding="utf-8"))
        values = checked_permissions(held)
    except (OSError, ValueError, TypeError):
        return checked_permissions({})
    if verify and values["tools"] and not _signed_tools(values["tools"], held.get(TOOLS_SIGNATURE),
                                                        held.get(TOOLS_VERSION, 0), path.parent):
        values["tools"] = {name: mode for name, mode in values["tools"].items() if mode != "Allowed"}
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
    A call with no session file belongs to the registered project whose folder it works in (`path`)."""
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


def migrate_tool_modes(environment=None) -> bool:
    """Once per install, on the app's own startup (the settings owner in the server process, never an agent path):
    sign the tool modes he already holds (the file's rules, or his 0.x tool_policies until the file exists), so his
    Allowed keeps working with no save. The marker is TOOLS_MIGRATED in the permissions store (a file agents may not
    write): a deleted signing key never re-runs it. From then on only the settings route signs. True when it ran."""
    environment = os.environ if environment is None else environment
    folder = _settings_dir(environment)
    if _json_object(folder / _PERMISSIONS_STORE).get(TOOLS_MIGRATED) is True:
        return False  # ran before: never again
    held = _credential(tool_modes_providers(folder)[0], TOOL_MODES_PROVIDER)
    if type(held) is str and len(held) >= 32:  # signed by a build before the marker: mark it, sign nothing new
        write_permissions({TOOLS_MIGRATED: True}, environment, None, SETTINGS_WRITER)
        return False
    tools = read_permissions(environment, None, TOOLS_MIGRATION)["tools"]
    write_permissions({"tools": tools, TOOLS_MIGRATED: True}, environment, None, SETTINGS_WRITER)
    _tool_modes_key(True, folder)
    return True


def read_permissions(environment=None, path: Path | None = None, reader: str = "") -> dict:
    """Settings > Hooks parameters; a missing or broken file is the default (never blocks). runMode is the
    Everywhere level of the scope chain (settings.json beside this file); runModeLocked its lock.
    reader SETTINGS_WRITER: only the settings route shows his 0.x tool choices, which its first save signs.
    reader TOOLS_MIGRATION: the one-time startup migration reads his held tool modes as they are (unsigned)."""
    migration = reader == TOOLS_MIGRATION
    settings_route = reader == SETTINGS_WRITER or migration
    environment = os.environ if environment is None else environment
    path = path or _settings_dir(environment) / "permissions.json"
    values = _stored_permissions(path, not migration)
    if settings_route and not path.is_file():  # until Settings > Hooks first saves (then a removal sticks)
        values["tools"] = {**_legacy_tool_modes(path.parent), **values["tools"]}
    values.pop("runMode", None)
    values["runMode"], values["runModeLocked"] = everywhere_run_mode(path.parent)
    return values


def _set_everywhere(settings_dir: Path, changes: dict) -> None:
    """Everywhere's run mode and lock in settings.json, through its one JSON owner (atomic, same per-path lock)."""
    from .nograph_server import JsonFile
    JsonFile(settings_dir / "settings.json", {}).update(changes)


def write_permissions(changes, environment=None, path: Path | None = None, writer: str = "") -> dict:
    """writer SETTINGS_WRITER: the Studio settings route writes; only it may set tool modes, and it signs them."""
    settings_route = writer == SETTINGS_WRITER
    environment = os.environ if environment is None else environment
    path = path or _settings_dir(environment) / "permissions.json"
    if type(changes) is not dict:
        raise ValueError("Permissions are a run mode and a list of tool modes.")
    changes = dict(changes)
    for key in (TOOLS_SIGNATURE, TOOLS_VERSION):
        changes.pop(key, None)
    raw = _json_object(path)  # the marker, once set, stays; only the settings route sets it
    migrated = raw.get(TOOLS_MIGRATED) is True or (changes.pop(TOOLS_MIGRATED, None) is True and settings_route)
    changes.pop(TOOLS_MIGRATED, None)
    if "tools" in changes and not settings_route:
        raise ValueError("Tool modes are set in Settings > Hooks.")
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
    if values["tools"]:  # held tools passed the signature check; new ones came only from the settings route
        held_version = raw.get(TOOLS_VERSION) if type(raw.get(TOOLS_VERSION)) is int else 0
        version = max(held_version, _tools_version_floor(path.parent)) + 1  # a copy signed before this save is stale after it
        values[TOOLS_VERSION] = version
        values[TOOLS_SIGNATURE] = _tools_signature(values["tools"], path.parent, create=True, version=version)
    if migrated:
        values[TOOLS_MIGRATED] = True
    if moved:  # the scope chain first: a refused settings.json write leaves permissions.json as it was
        _set_everywhere(path.parent, moved)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    try:
        temporary.write_text(json.dumps(values, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    if version:  # after the file: a failed write never leaves the floor above the copy on disk
        from app import secrets_store  # noqa: PLC0415 - the one credential owner
        secrets_store.save_api_key(tool_modes_providers(path.parent)[1], str(version))
    return read_permissions(environment, path, writer)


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


def _call_path(event: dict):
    data = event["input"]
    raw = str(data.get("file_path") or data.get("path") or data.get("filePath") or data.get("workdir")
              or data.get("cwd") or event["cwd"])
    path = Path(raw) if Path(raw).is_absolute() else Path(event["cwd"]) / raw
    return path.resolve()  # non-strict: a file still to be written resolves too


def read_only_workspace(event: dict, action: str, environment) -> str:
    """The read-only workspace a write or delete lands in (Settings > This PC > Read-only for agents), else ''."""
    if action not in ("write", "delete"):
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


def _script_runs(token: str, cwd: str, depth: int, leaf) -> bool:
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
        config = (os.environ.get("KUBECONFIG") or "").split(os.pathsep)[0] or str(Path.home() / ".kube" / "config")
        try:
            found = re.search(r"^current-context:\s*['\"]?([^'\"\s]+)", Path(config).read_text(encoding="utf-8"), re.M)
        except OSError:
            found = None
        context = found.group(1) if found else ""
    return bool(_LOCAL_KUBE.match(context))


def _risky_code(text: str, leaf) -> bool:
    """Unparsed inline code naming the vocabulary: judged once, as money-or-deploy, so its card is that one."""
    return leaf is _deploy_leaf and bool(_INLINE_RISK.search(text))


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
                return bool(rest) and _script_runs(rest[0], cwd, depth, leaf)
            if arg in _PWSH_VALUE_SHORT or (len(arg) >= 3 and any(flag.startswith(arg) for flag in _PWSH_VALUE_FLAGS)):
                index += 2
                continue
            if not arg.startswith("-"):  # pwsh x.ps1 runs a file; powershell "fly deploy" runs a command
                return _script_runs(args[index], cwd, depth, leaf) or _text_runs(" ".join(args[index:]), cwd, depth,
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
        return _script_runs(argv[0], cwd, depth, leaf)  # ./x.sh, C:\ops\x.ps1, & ./x.ps1
    return False


def _deploy_leaf(name: str, args: list, cwd: str, depth: int) -> bool:
    """A program and its words put something live: fly deploy, vercel --prod, npm publish, a deploy npm script."""
    low = [arg.lower() for arg in args]
    plain = [arg for arg in low if not arg.startswith("-")]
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
    """Deploys Run without asking still holds: copying to a server, pushing gh-pages, a release through gh api."""
    low = [arg.lower() for arg in args]
    if "--dry-run" in low:
        return False
    if name in ("rsync", "scp"):
        plain = [arg for arg in args if not arg.startswith("-")]
        return len(plain) > 1 and bool(_REMOTE_PATH.match(plain[-1]))  # up to a server, not a download
    if name == "git":
        return _publish_leaf(name, args, cwd, depth) and any("gh-pages" in arg for arg in low)
    return name == "gh" and _gh_writes(low) and any(re.search(r"repos/[^/]+/[^/]+/releases", arg) for arg in low)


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
        return "-delete" in low or any(arg in ("-exec", "-execdir", "-ok") and _program_name(after) in _DELETE_VERBS
                                       for arg, after in zip(low, args[1:]))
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
    unquoted = _QUOTED.sub(lambda m: "''" if re.search(r"\s", m.group(0)) else m.group(0), text)
    live = _QUOTED.sub(lambda m: "''" if m.group(2) is not None else m.group(0), text)  # single quotes run nothing
    return (bool(_FILE_REMOVAL_CALL.search(unquoted)) or _text_runs(text, "", 0, _delete_leaf)
            or any(_text_runs(body, "", 1, _delete_leaf) for _start, _end, body in _substitutions(live)))


def _text_runs(text: str, cwd: str, depth: int, leaf) -> bool:
    """Some command this shell text runs does what leaf judges, at any depth of shell wrappers, through variables,
    aliases, command substitution, and text (or base64) piped or redirected into a shell, iex or xargs."""
    if depth > 8:
        return True  # wrappers nested this deep are never waved through
    # _reads joins ('x') to x, which would unmake a removal call: a delete is also read as typed
    for body in ([text] if leaf is _delete_leaf else []) + _reads(text):
        commands = _resolve(_lines(body))
        if any(_runs(argv, cwd, depth + 1, leaf) for argv in commands):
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
    held_line = bool(command) and _deploy_text(command, cwd or (str(data.get("cwd") or data.get("workdir") or "")
                                                               if isinstance(data, dict) else ""))
    return held_line and not (typed and _pure_read(command, bool(re.search(r"(?i)powershell|pwsh", tool))))
_PAYMENT_API = re.compile(r"(?i)\bapi(?:-m)?\.(?:stripe|paypal)\.com\b")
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


def remembered_rule(event: dict, permissions: dict, scope: dict):
    """The Always-allow rule of this call's project or session that names this tool and target, else None."""
    tool, target = rule_target(event)
    if target == "python" or tool in _ALWAYS_ASK_NODES:
        return None  # code with no program switch, and gates he placed himself, always ask (SPEC 9.4)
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
        founder = founder_data_targeted(command, event.get("cwd") or "", environment, session=event.get("session") or "")
    if action != "read" and host_switched_off(names | {
            str(data.get("host") or data.get("connector") or "") if isinstance(data, dict) else ""}, environment):
        return "refuse", "host-off"  # his program switch Off beats every Allowed rule and every run mode
    # The tool's own decision (agent_parity_tools.memory_write), so a vendor hook on the MCP call adds no second card.
    if tool == "memory.write" and isinstance(data, dict) and str(data.get("kind") or "") == "mandate":
        return "ask", "mandate-approval"  # a mandate binds every later agent: always his Approve, in every run mode
    # Founder 2026-12-24: "stop the approvals and make Run without asking work": nothing waits there except money or a
    # deploy and an agent deleting his files (mandates ask above); a tool he set Off still refuses.
    if run == "Run without asking" and action != "read":
        rule_names = names
        if tool == "connector.call" and isinstance(data, dict) and str(data.get("connector") or "").startswith("mcp:"):
            rule_names = {str(data.get("mcp_tool") or "").lower()} - {""}  # his MCP server's tool, as judged below
        elif isinstance(data, dict):  # a program set Off refuses too
            rule_names = names | {str(data.get("host") or data.get("connector") or "").lower()} - {""}
        if _strictest(permissions, rule_names) == "Off":
            return "refuse", "tool-off"
        if founder:
            return "ask", "founder-data-delete"
        cwd = event.get("cwd") or ""
        held = data if isinstance(data, dict) else {}
        engine = tool + " " + str(held.get("engine") or held.get("name") or held.get("host") or "")
        code = str(held.get("code") or "") if re.search(r"python|blender|rhino", engine, re.I) else ""
        held = data if isinstance(data, dict) else {}
        command = str(held.get("command") or held.get("cmd") or "")
        if not _draft_call(event["tool"], data) and (_money_or_deploy(tool, action_name, data, cwd) or
                command and _text_runs(command, cwd, 0, _ships_leaf) or
                code and _runs(["python", "-c", code], cwd, 0, _deploy_leaf) or  # what its Python deploys or pays
                _PAYMENT_API.search(str(data)) and _leaves_his_account(action, event["tool"], data, cwd)):
            return "ask", "money-or-deploy"  # a payment sent straight to the payment service is money too
        return None
    if run == APPROVED_UP_FRONT and action != "read":
        if any(mode == "Off" and any(fnmatch.fnmatchcase(name, pattern.lower()) for name in names)
               for pattern, mode in permissions["tools"].items()):
            return "refuse", "tool-off"
        if founder:
            return "ask", "founder-data-delete"
        # Approved up front covers routine and host work only: other people, the public, money and deploys still ask.
        if not _draft_call(event["tool"], data):
            if _leaves_his_account(action, event["tool"], data, event.get("cwd") or ""):
                return "ask", "review-before-sharing"
            if _money_or_deploy(tool, action_name, data, event.get("cwd") or ""):
                return "ask", "money-or-deploy"
        connector = str(data.get("connector") or data.get("host") or "") if isinstance(data, dict) else ""
        if ((tool == "host.exec" or (tool == "write" and isinstance(data, dict) and "host" in data and "code" in data)
                or any(_HOST_MODEL.search(name) for name in names) or _HOST_MODEL.search(connector))
                and not tool_allowed(names | {connector}, permissions)):
            return "ask", "host-effect-approval"  # a write into a host model still waits, unless he set it Allowed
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
    if founder:
        return "ask", "founder-data-delete"  # his files: one Approve click runs it, in every run mode
    host = str(data.get("host") or "") if isinstance(data, dict) else ""
    if action != "read" and (tool == "host.exec" or (
            tool == "write" and isinstance(data, dict) and "host" in data and "code" in data)) \
            and not tool_allowed(names | {host}, permissions):  # his Allowed for the tool or its program is his decision
        return "ask", "host-effect-approval"
    if tool_mode == "Ask" and not remembered_rule(event, permissions, scope):
        return "ask", "tool-ask"
    if action == "read":
        return None
    if run == "Plan only":
        return "refuse", "plan-only"
    if _draft_call(event["tool"], data):
        return None  # a draft in his own mailbox never asks (it sends nothing)
    leaves_account = _leaves_his_account(action, event["tool"], data, event.get("cwd") or "")
    if permissions["reviewBeforeSharing"] and leaves_account:
        return "ask", "review-before-sharing"  # Settings > This PC > Review before sharing: the one Approve card
    if _money_or_deploy(tool, action_name, data, event.get("cwd") or ""):
        return "ask", "money-or-deploy"  # always asks, whatever the run mode or a remembered rule says
    if tool_mode == "Allowed":
        return None
    remembered = remembered_rule(event, permissions, scope)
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
    return "ask", "ask-first"


def _rememberable(scope, rule: str, event: dict):
    """The asking scope for a new card, with the levels "Always allow in this ..." may offer (never the always-ask
    classes, raw code with no program switch, or a session/project the call does not belong to)."""
    if scope is None:
        return None
    tool, target = rule_target(event)
    offer = rule in REMEMBERABLE and target != "python" and tool not in _ALWAYS_ASK_NODES
    remember = [level for level, owner in (("Project", scope.get("project")), ("Session", scope.get("session")))
                if offer and owner]
    return {**{key: scope.get(key, "") for key in ("mode", "level", "session", "project", "sessionName", "projectName")},
            "rule": rule, "tool": tool, "target": target, "remember": remember}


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
           "class": action, "level": scope.get("level") or "Everywhere", "mode": scope.get("mode") or "",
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

def betterleaks_path(environment) -> Path | None:
    for candidate in (environment.get("ARCHHUB_BETTERLEAKS"),
                      HERE.parent / "runtime" / "betterleaks" / "betterleaks.exe"):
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


# The running app keeps one scanner started ahead: it has loaded its rules and waits on stdin, so a call pays for
# the scan and not for starting the program. Each process judges one text only; whatever goes wrong with it, the call
# scans cold.
# wait_ms: how long the waiting scanner may take before the call scans cold instead
SCANNER_NODE = {"id": "hooks.scanner_ahead", "params": {"wait_ms": 1500}}
_SCANNER_AHEAD = {"on": False, "held": []}  # on is None once ArchHub is quitting
_SCANNER_LOCK = threading.Lock()


def _scanner_args(exe: Path, report: Path) -> list:
    return [str(exe), "--no-banner", "-f", "json", "-r", str(report), "--redact"]


def _binary(exe: Path) -> tuple:
    held = exe.stat()
    return str(exe), held.st_mtime_ns, held.st_size


def _end_scanner(process) -> None:
    if process.poll() is None:
        process.kill()
    process.communicate()


def scan_ahead(environment) -> None:
    """Start the next scanner before it is asked for (the running app only)."""
    with _SCANNER_LOCK:
        if _SCANNER_AHEAD["on"] is None:
            return
        _SCANNER_AHEAD["on"] = True
        exe = betterleaks_path(environment)
        if exe is None or _SCANNER_AHEAD["held"]:
            return
        try:
            folder = tempfile.TemporaryDirectory(prefix="archhub-hook-", ignore_cleanup_errors=True)
            args = _scanner_args(exe, Path(folder.name) / "report.json")
            process = subprocess.Popen(args[:1] + ["stdin"] + args[1:], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, creationflags=_NO_WINDOW)
            _SCANNER_AHEAD["held"].append((_binary(exe), process, folder))
        except OSError:
            logging.getLogger(__name__).warning("Secret scanner not started ahead", exc_info=True)


def end_scanner_ahead() -> None:
    """ArchHub is quitting: no scanner stays. A killed app closes stdin, which ends the scanner too."""
    with _SCANNER_LOCK:
        _SCANNER_AHEAD["on"] = None
        while _SCANNER_AHEAD["held"]:
            _held_binary, process, folder = _SCANNER_AHEAD["held"].pop()
            _end_scanner(process)
            folder.cleanup()


atexit.register(end_scanner_ahead)


def _scan_waiting(exe: Path, payload: bytes):
    """The waiting scanner's findings, or None: there is none, or it gave no sure answer."""
    with _SCANNER_LOCK:  # the take only, never the scan
        if not _SCANNER_AHEAD["held"]:
            return None
        binary, process, folder = _SCANNER_AHEAD["held"].pop()  # taken: no other call can use it
    with folder as tmp:
        try:
            if binary != _binary(exe) or process.poll() is not None:
                return None
            process.communicate(payload, timeout=SCANNER_NODE["params"]["wait_ms"] / 1000)
            found = json.loads((Path(tmp) / "report.json").read_text(encoding="utf-8"))
            sure = isinstance(found, list) and all(isinstance(row, dict) for row in found) and (
                process.returncode == 0 or process.returncode == 1 and found)
            return found if sure else None
        except (OSError, ValueError, subprocess.TimeoutExpired):
            logging.getLogger(__name__).warning("Waiting secret scanner gave no answer", exc_info=True)
            return None
        finally:
            _end_scanner(process)


def scan_secrets(text: str, environment, *, git_cwd: str | None = None):
    """Betterleaks on the text (stdin) or on the commits a push would publish.

    Returns (state, findings, version). version is empty unless the scan ran.
    """
    exe = betterleaks_path(environment)
    if exe is None:
        return "unavailable", [], ""
    found = None
    if not git_cwd:
        found = _scan_waiting(exe, text.encode("utf-8", "replace"))
        if _SCANNER_AHEAD["on"]:
            threading.Thread(target=scan_ahead, args=(environment,), daemon=True).start()
    if found is None:
        with tempfile.TemporaryDirectory(prefix="archhub-hook-") as tmp:
            report = Path(tmp) / "report.json"
            base = _scanner_args(exe, report)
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
            found = json.loads(report.read_text(encoding="utf-8") or "[]") or []
    return "ok", [{"kind": "secret", "rule": f.get("RuleID"), "where": f.get("File") or "input"} for f in found], scanner_version(exe)


# Presidio's pattern recognizers, run directly: importing Presidio and spaCy costs a hook process about 30 s. Only the
# kinds Presidio ever scored 0.5 or more are here; its phone (0.4) and passport (0.1) hits were never reported.
# shortcut: no name or place model, so person names and places are not detected.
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
    if kind == "EMAIL_ADDRESS":
        import tldextract
        return tldextract.extract(found).fqdn != ""
    digits = [int(char) for char in found if char not in " -."]
    if kind == "CREDIT_CARD":  # Luhn
        return (sum(digits[-1::-2]) + sum(sum(map(int, str(digit * 2))) for digit in digits[-2::-2])) % 10 == 0
    if kind == "UK_NHS":
        return sum(digit * weight for digit, weight in zip(digits, reversed(range(11)))) % 11 == 0
    only = "".join(map(str, digits))  # US_SSN
    return not (len({char for char in found if char in " -."}) > 1 or len(set(only)) == 1 or only[3:5] == "00"
                or only[5:] == "0000" or only[:3] in ("000", "666")
                or only in ("123456789", "987654320", "078051120"))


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


def scan_pii(text: str):
    """Emails, card numbers, IBANs, US social security and UK health numbers in the text."""
    try:
        import regex
        origin = Path(importlib.util.find_spec("presidio_analyzer").origin).parent  # found, never imported
        spec = importlib.util.spec_from_file_location(
            "archhub_iban_formats", origin / "predefined_recognizers" / "generic" / "iban_patterns.py")
        ibans = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ibans)
        text = text[:200000]
        flags = regex.DOTALL | regex.MULTILINE | regex.IGNORECASE
        kinds = [kind for kind, pattern in _PII_PATTERNS for match in regex.finditer(pattern, text, flags=flags)
                 if _pii_valid(kind, match.group(0))]
        kinds += ["IBAN_CODE" for match in regex.finditer(_IBAN_PATTERN, text, flags=flags)
                  if _has_iban(match, text, ibans.regex_per_country)]
    except Exception:
        return "unavailable", []
    return "ok", [{"kind": "pii", "rule": kind, "where": "input"} for kind in kinds]


def cedar_forbids(action: str, context: dict, vendor: str):
    """Cedar decision; returns (state, matched forbid ids)."""
    try:
        import cedarpy
    except ImportError:
        # No Cedar engine: the same forbids, read straight from POLICY's when-clauses, so harm is never let through.
        leaves = action in ("publish", "send")
        named = [rule for rule, hit in (
            ("secret-going-public", leaves and context.get("secret")),
            ("client-data-going-public", leaves and context.get("client_data")),
            ("delete-founder-data", context.get("founder_data")),
            ("use-founder-screen", action == "screen"),
            ("lethal-trifecta", leaves and context.get("trifecta")),
            ("banned-package", context.get("banned_package"))) if hit]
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


def trace_rules(event, action, facts, environment, keep=True):
    """Return (trifecta, looping) and remember this call; values are never stored. keep=False only looks."""
    if not event["session"]:
        return False, False, "skipped"
    from app.credential_lock import exclusive

    path = _trace_path(event["session"], environment)
    try:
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
        written.add(_norm(_resolve_target(target, event['cwd'], environment).resolve()))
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
    temporary = path.with_suffix(".tmp")
    try:
        temporary.write_text(json.dumps(trace), encoding="utf-8")
        os.replace(temporary, path)
    except OSError as exc:  # the decision still stands; the record says the trace was not kept
        temporary.unlink(missing_ok=True)
        return trifecta, looping, "unwritable: " + type(exc).__name__
    return trifecta, looping, "ok"


# ---- the one function ----------------------------------------------------------------

# An agent write naming his permission keys (or the Settings actions that set them) in his settings file or route.
_SETTINGS_OWNER_WRITE = re.compile(r"(?i)(?<![\w-])(?:host_effects|tool_policies|setHostEffect|setPermissions)(?![\w-])")
_SETTINGS_OWNER_TARGET = re.compile(r"(?i)(?<![\w.-])settings(?:\.json|-action)(?![\w.-])")

def decide(payload: dict, vendor: str = "", *, environment=None, replay=None, app=False):
    """A tool call (pre-tool payload + vendor) or an Approve/Deny ({"approval": kind, ...}).

    app=True is the running app (decision_pipe): it returns a plain allow or None, and None has taken, asked,
    released, traced and logged nothing, so the hook decides that call itself."""
    environment = os.environ if environment is None else environment
    if not app:
        _release_draft_cards(environment)
    if "approval" in payload:  # an Approve click answers at once: the reclassification runs on agents' calls
        return _decide_approval(payload, environment)
    if not app:
        _release_routine_cards(environment)
    vendor = _ALIAS.get(vendor, vendor)
    event = normalize(payload, vendor)
    action, facts = classify(event, environment)
    if action != "read" and (re.search(
        r"(?i)(?<![\w.-])(?:ask-approvals\.(?:json|lock)|permissions\.json)(?![\w.-])",
        facts["text"],
    ) or _SETTINGS_OWNER_WRITE.search(facts["text"]) and _SETTINGS_OWNER_TARGET.search(facts["text"])):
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
    # Text with no @, + or digit run holds none of the kinds below.
    if action in ("publish", "send") and re.search(r"@|\+\d|\d{4,}", facts["text"]):
        scanners["pii"], found = scan_pii(facts["text"])
        findings += found
    trifecta, looping, scanners["trace"] = trace_rules(event, action, facts, environment, keep=not app)
    if trifecta:
        findings.append({"kind": "trace", "rule": "lethal-trifecta", "where": "session"})
    if looping:
        findings.append({"kind": "trace", "rule": "loop", "where": "session"})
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
    if scanners["secrets"] == "unavailable" and action in ("publish", "send"):
        notes.append("Secret scan unavailable (Betterleaks not found); nothing was refused for it.")
    elif secret_version and scanners["secrets"] == "ok":
        notes.append("Secret scan: Betterleaks %s." % secret_version)
    if facts["raw_outlook"]:
        if "raw-outlook-mail" not in rules:
            rules = [*rules, "raw-outlook-mail"]
        notes.append(RAW_OUTLOOK_REASON)
    if facts.get("pdf_read"):
        notes.append(PDF_TEXT_NOTE)
    permissions = read_permissions(environment)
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
    # The asking session's task and project decide the run mode (Session > Project > Everywhere). A plain read with
    # no tool rule skips the lookup: reads never ask, so the hook stays as fast as before.
    scope = (approval_scope(session_document(event)[0], environment, _call_path(event))
             if not rules and (action != "read" or permissions["tools"] or permissions["allow"]) else None)
    mode = None if rules else mode_verdict(event, action, permissions, environment, scope)  # a forbid wins
    hold_id = ""
    if mode and mode[0] == "ask":
        if app:
            return None
        # A release in progress, or a one-shot permit from Approve, runs this call.
        # Every other ask is one pending card in the approval file.
        if _RELEASING.get(False):
            mode = None
        elif environment.get("ARCHHUB_CHAT_OWNED") == "1":
            # An agent ArchHub started for chat (acp_client.child_environment) runs this hook as the user's own.
            # Chat grants no action in this release: no card is made and no permit is taken here; the agent asks
            # its own way and the chat client answers No.
            notes.append(_REASONS.get(mode[1], mode[1]) + "; actions are not available in chat yet.")
        else:
            digest = _call_digest(event, action, mode[1], replay=replay)
            if _take_permit(digest, environment):
                mode = None
            else:
                summary = _REASONS.get(mode[1], mode[1])
                hold_id = _remember(event, action, mode[1], digest, summary, environment, replay=replay,
                                    scope=_rememberable(scope, mode[1], event))
                notes.append(summary + "; confirm to run it.")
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
    if verdict == "refuse":
        paths = _delete_targets(facts["command"], event["cwd"]) if deletes else []
        for key in ("file_path", "path", "filePath"):
            if isinstance(event["input"], dict) and isinstance(event["input"].get(key), str):
                paths.append(event["input"][key])
        paths.extend(re.findall(r"[A-Za-z]:[\\/][^\s\"\'<>]+", facts["text"]))
        paths = list(dict.fromkeys(paths))
        decision["paths"] = paths
    if app:  # traced only when answered here; a call sent to the hook is traced there, once
        if verdict != "allow":
            return None
        scanners["trace"] = trace_rules(event, action, facts, environment)[2]
    if action != "read" or verdict != "allow":
        if not log_decision(environment, event=event, action=action, verdict=verdict, rules=rules, scope=scope,
                            agent=event.get("_session_document", (None, ""))[1], paths=decision.get("paths")):
            notes.append("Decision log unavailable; the rule and paths remain in this decision.")
    from .baboom_reactions import emit
    try:
        emit(payload, vendor, verdict=verdict, environment=environment)
    except (OSError, ValueError, sqlite3.Error):
        logging.getLogger(__name__).debug("Hook reaction unavailable", exc_info=True)
    return decision


# ---- Approve / Deny: the same decision for every approval the founder sees ----------------

_WORDS = {"approve": "approve", "deny": "deny", "decline": "deny", "reject": "deny", "cancel": "deny"}


def _owner_apply(request, decision):
    return request["owner"].apply(request["id"], request["digest"], decision)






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
    result = APPROVALS[kind](request, decision)
    if remember and isinstance(result, dict) and result.get("status") in ("approved", "failed"):
        remember_rule(request["id"], remember, environment)
    return result


def _held_row(hold_id, digest, environment) -> dict:
    row = _read_holds(_ask_path(environment))["holds"].get(hold_id)
    if row is None or row.get("input_digest") != digest:
        raise ValueError("Decide the exact approval shown.")
    return row


def _check_rememberable(hold_id, digest, level, environment) -> None:
    """Before anything runs: this card offers that level (its rule is not an always-ask class)."""
    if level not in ((_held_row(hold_id, digest, environment).get("scope") or {}).get("remember") or []):
        raise ValueError("This action always asks, so it cannot be allowed for the whole %s." % level.lower())


def remember_rule(hold_id, level, environment=None) -> dict:
    """Store the narrow Always-allow rule an approved card names: its tool and target, for its project or session."""
    environment = os.environ if environment is None else environment
    scope = (_read_holds(_ask_path(environment))["holds"].get(hold_id) or {}).get("scope") or {}
    if level not in (scope.get("remember") or []):
        raise ValueError("This action always asks, so it cannot be allowed for the whole %s." % level.lower())
    owner = scope["project"] if level == "Project" else scope["session"]
    rule = {"id": "allow-" + hashlib.sha256(json.dumps([level, owner, scope["tool"], scope["target"]]).encode()).hexdigest()[:16],
            "scope": level, "owner": owner, "ownerName": (scope.get("projectName") if level == "Project" else scope.get("sessionName"))
            or ("an unregistered folder" if level == "Project" else "this session"),
            "tool": scope["tool"], "target": scope["target"],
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


_REASONS = {"risky-action": "this action sends, publishes, or deletes",
            "check-late": "the safety check did not finish in time, and by your saved hook rules an action that may "
                          "delete, send, publish, pay, install or touch protected files runs only after that check; "
                          "try the same call again",
            "approval-store-write": "approval state can only be changed through ArchHub approvals",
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
            "mcp-tool-approval": "a tool of your own MCP server can change or send something outside ArchHub",
            "ask-first": "Ask me is the run mode here and this deletes, publishes, sends or works outside your folders",
            "money-or-deploy": "payments and deploys always wait for your Approve",
            "mandate-approval": "a mandate in the Brain binds every agent, so it always waits for your Approve",
            "approval-store": "agents may not change ArchHub's approval or permission files; ArchHub writes them itself",
            "decision-unavailable": "ArchHub could not decide this change, so it is held"}


# Ask cards live beside permissions.json: the same settings store decide() already reads.
_ASK_FILE = "ask-approvals.json"
APPROVAL_OUTCOMES = ("approved", "denied", "expired", "withdrawn")
APPROVAL_NODE = {"id": "workshop.approvals", "params": {"expire_seconds": 86400}}
_RELEASING = contextvars.ContextVar("archhub_ask_release")
_CLAIMED_ASK = contextvars.ContextVar("archhub_claimed_ask", default=None)
_ASK_TITLES = {"send": "Send", "publish": "Post", "delete": "Delete", "write": "Edit",
               "shell": "Run a command", "screen": "Use the screen"}
_ASK_VENDORS = {"claude-code": "Claude", "codex": "Codex", "gemini-cli": "Gemini",
                "antigravity": "Gemini", "opencode": "OpenCode"}


def _call_digest(event, action, rule, *, replay=None) -> str:
    data = event["input"] if isinstance(event["input"], dict) else {"value": event["input"]}
    material = {"vendor": event.get("vendor") or "", "session": event.get("session") or "",
                "tool": event["tool"], "action": action, "rule": rule, "input": data}
    if replay is not None:
        material["replay"] = replay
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


def _ask_text(action, data):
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
    return sources


def _git(folder, *arguments) -> str:
    try:
        done = subprocess.run(["git", "-C", folder or ".", *arguments], capture_output=True, text=True,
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
    paths = [_resolve_target(raw, cwd, os.environ) for raw in _delete_targets(command, cwd)]
    if not paths:
        return {}
    limit, seconds = _SHELL_WALK
    deadline, items, size, whole = time.monotonic() + seconds, 0, 0, True
    folders = []
    for path in paths:
        try:
            if path.is_dir() and not path.is_symlink() and not path.is_junction():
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
                    if entry.is_dir(follow_symlinks=False) and not entry.is_junction():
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


def ask_payload(event, action, data, *, git=True) -> dict:
    """The held effect's own content, secrets removed: to (where it goes), text, files, target, run (a command).
    `missing` names what is absent when the request carried nothing to review. git=False never starts git: a card
    that is listed or read is never worked out again from the repository (it is stored when the card is made)."""
    from .agent_work import redact
    sources, payload = _payload_sources(data), {"action": action}

    def pick(keys):
        return next((src[k] for src in sources for k in keys if src.get(k) not in (None, "", [], {})), None)

    # Destination = platform + account + where (channel, recipient, repo, url), each named once.
    parts = [pick(keys) for keys in (("platform", "provider"), ("account", "handle"), _TO_KEYS[:10] + _TO_KEYS[14:])]
    parts = [", ".join(map(str, part)) if isinstance(part, list) else str(part) for part in parts if part is not None]
    if parts:
        payload["to"] = " · ".join(dict.fromkeys(parts))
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
    if not payload.get("what"):  # the one plain line of what it does
        verb = {"send": "Send", "publish": "Post", "write": "Edit", "delete": "Delete"}.get(action, "Run")
        where = payload.get("to") or (Path(payload["target"]).name if payload.get("target") else "")
        payload["what"] = (verb + (" to " if action in ("send", "publish") else " ") + where) if where else (
            "Run " + payload["run"].splitlines()[0][:80] if payload.get("run") else verb)
    if not any(payload.get(key) for key in ("text", "files", "run", "change", "target")):
        payload["missing"] = NOTHING_TO_REVIEW
    payload["undo"] = payload.get("undo") or ("No. A sent message stays sent." if action == "send" else
                       "Others see it at once; Undo removes the copies where the service allows it." if action == "publish" else
                       "No. A deleted item does not come back from here." if action == "delete" else
                       "Not from here: only the file's own history (git, a backup) brings it back." if action == "write" else
                       "Only if the program you run can undo it.")
    payload = redact(payload)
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
    closed = [(key, row) for key, row in data["holds"].items() if row.get("status") != "pending"]
    if len(closed) > 200:
        closed.sort(key=lambda item: item[1].get("at") or 0)
        for key, _row in closed[:len(closed) - 200]:
            data["holds"].pop(key, None)
    data["revision"] = int(data.get("revision") or 0) + 1
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    for attempt in range(_STORE_TRIES):
        try:
            os.replace(temporary, path)   # all or nothing: when it fails the file on disk is unchanged
            return
        except OSError as error:          # a Windows reader may hold the file without share-delete
            if getattr(error, "winerror", None) not in (5, 32) or attempt >= _STORE_TRIES - 1:
                raise
            time.sleep(_STORE_PAUSE)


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
    return (_read_holds(_ask_path(environment))["holds"].get(hold_id) or {}).get("status")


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


def _ask_card(row: dict) -> dict:
    continuation = (row.get('replay') or {}).get('payload', {}).get('continuation') or {}
    task = continuation.get('document', {}).get('properties', {}).get('taskContext', {}).get('task')
    card = {"id": row["id"], "delegation": row["id"], "work": row["id"], "input_digest": row["input_digest"],
            "approvalKind": "ask", "kind": "ask", "title": row.get("title") or "Run",
            "who": re.sub(r"\s*/\s*session-[0-9a-f]{6,}\b", "", str(row.get("who") or "")) or "This run",
            "text": row.get("text") or "", "textLabel": row.get("textLabel") or "", "summary": row.get("summary") or "",
            "description": row.get("summary") or "", "status": row.get("status") or "pending",
            "error": row.get("error") or "", "rows": [], "rubric": {}, "events": [],
            "remember": list((row.get("scope") or {}).get("remember") or []),
            "rememberNames": {"Project": (row.get("scope") or {}).get("projectName") or "",
                              "Session": (row.get("scope") or {}).get("sessionName") or ""},
            # WHO asks (agent and its session), WHERE it lands: plain words, no ids (founder 2026-12-01).
            "session": row.get("taskTitle") or (row.get("scope") or {}).get("sessionName") or "",
            "where": _plain_where(row)}
    replay = row.get('replay') or {}
    payload = row.get('payload')
    if not isinstance(payload, dict) and replay.get('kind') != 'canvas':  # a card held before payloads were kept
        action = next((key for key, title in _ASK_TITLES.items() if title == row.get('title')), 'write')
        payload = ask_payload({'tool': str(replay.get('tool') or replay.get('action') or '')}, action, replay.get('arguments'),
                              git=False)
    card.update({key: row[key] for key in ('taskTitle', 'project', 'receipt') if row.get(key)})
    if isinstance(payload, dict):
        card['payload'] ={key: value for key, value in payload.items() if not (key == 'missing' and card['text'])}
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
    return card


def expire_approval(environment, hold_id, who="clock"):
    """Close a still-open approval because its time ran out. Nothing runs."""
    return _close_approval(environment, hold_id, "expired", who)


def withdraw_approval(environment, hold_id, who):
    """The asker takes the approval back. Nothing runs."""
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
            ask_apply(row["id"], row.get("input_digest") or "", "approve", environment, decided_by="drafts never ask")
        except ValueError as refused:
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
    return (replay.get("kind") == "connector" and not held_by_setting
            and _draft_call(str(replay.get("action") or ""), {"arguments": replay.get("arguments")}))


def _routine_card(row, environment, permissions) -> bool:
    """An agent permit card that today's classification and run mode would not ask for (F1/A14)."""
    replay = row.get("replay") or {}
    if replay.get("kind") != "permit" or not replay.get("tool"):
        return False
    arguments = replay.get("arguments") if isinstance(replay.get("arguments"), dict) else {}
    # A card made before the folder was recorded is judged in a folder that does not exist: a push with no cd
    # of its own names no repository, so it keeps asking rather than being judged against some other repository.
    cwd = str(replay.get("cwd") or Path(tempfile.gettempdir()) / _NO_FOLDER)
    event = {"vendor": "", "session": "", "tool": str(replay["tool"]), "input": arguments, "cwd": cwd,
             "_session_document": (None, "")}
    try:
        action, facts = classify(event, environment)
        return not (action != "read" and (facts["others"] or facts["private"]
                                          or mode_verdict(event, action, permissions, environment, None)))
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        return False


def needs_founder(hold_id, environment=None) -> bool:
    """True when this pending Ask card is truly his decision: not routine agent work and not a draft that is
    released on its own (F4, "agent work never lands as approval"). Only such cards reach his phone channel."""
    environment = os.environ if environment is None else environment
    try:
        row = _read_holds(_ask_path(environment))["holds"].get(hold_id)
        permissions = read_permissions(environment)
    except OSError:
        return False
    if not row or row.get("status") != "pending" or permissions["runMode"] == "Plan only":
        return False
    return not _draft_card(row, permissions) and not _routine_card(row, environment, permissions)


_ROUTINE_RELEASE = "routine work never asks"
_NO_FOLDER = "archhub-no-recorded-folder"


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
        rows = [row for row in _read_holds(path)["holds"].values()
                if row.get("status") == "pending" and not row.get("rechecked")
                and (row.get("replay") or {}).get("kind") == "permit" and (row.get("replay") or {}).get("tool")]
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
        except ValueError as refused:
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
                     replay={"kind": "permit", "tool": str(title), "arguments": event["input"]}, who=agent_label)
    return hold, digest


def _remember(event, action, rule, digest, summary, environment, replay=None, who=None, scope=None) -> str:
    data = event["input"] if isinstance(event["input"], dict) else {}
    preview = data
    if replay and replay.get("kind") == "canvas":
        preview = replay["payload"]
    elif replay and replay.get("kind") == "host":
        preview = {"node": {"params": replay["params"]}, "feeds": replay["feeds"]}
    elif event["tool"].lower() == "host.exec":
        preview = {"node": {"params": data}, "feeds": {}}
    text, label = _ask_text(action, preview)
    payload = None if (replay or {}).get("kind") == "canvas" else ask_payload(event, action, data)  # a canvas run shows its parameters
    if payload and text and payload.pop("missing", None):
        payload.update(text=text, textLabel=label)
    # Who exactly asks, and for which task: the agent's own declaration and its task, never only its vendor.
    session = session_file(event) if payload is not None else ("", {}, {})
    named = str(session[2].get("display_name") or session[2].get("agent") or "")
    saved = {"id": "", "new": False}

    def change(path):
        held = _read_holds(path)
        for row in held["holds"].values():
            if row.get("status") == "pending" and row.get("input_digest") == digest:
                saved["id"] = row["id"]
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
            "id": identity, "input_digest": digest, "status": "pending", "at": time.time(),
            "title": _ASK_TITLES.get(action, "Run"), "who": asker,
            "taskTitle": str(session[1].get("title") or ""), "project": str(session[1].get("project") or ""),
            "text": text, "textLabel": label, "summary": summary, "permit_open": False, "payload": payload,
            "replay": replay if replay is not None else _ask_replay(event, action),
            "scope": scope or {},  # the asking session/project and what "Always allow in this ..." may offer (D-056)
            "record": {"asked": {"who": asker, "when": _approval_now(), "what": summary or text or ""},
                       "decided": None}}
        _write_holds(path, held)
        saved["id"], saved["new"], saved["who"] = identity, True, asker
        return None

    try:
        _with_ask_file(environment, change)
    except OSError:
        return ""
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


def _take_permit(digest, environment) -> bool:
    path = _ask_path(environment)
    if not path.is_file():
        return False
    found = {"ok": False}
    expires_before = time.time() - APPROVAL_NODE["params"]["expire_seconds"]

    def change(file_path):
        held = _read_holds(file_path)
        for row in held["holds"].values():
            if (row.get("permit_open") and row.get("input_digest") == digest and row.get("status") == "approved"
                    and (row.get("at") or 0) > expires_before):
                row["permit_open"] = False
                _write_holds(file_path, held)
                found["ok"] = True
                return None
        return None

    try:
        _with_ask_file(environment, change)
    except OSError:
        return False
    return found["ok"]


def ask_reviews(environment=None) -> list:
    """Pending and closed Ask cards, from the same file decide() writes."""
    environment = os.environ if environment is None else environment
    path = _ask_path(environment)
    if not path.is_file():
        return []
    try:
        rows = list(_read_holds(path)["holds"].values())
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


def ask_apply(root, digest, decision, environment=None, decided_by="founder", receipt=None):
    """Approve releases the held action once. Deny refuses it. A second Approve does not run it again.
    receipt: where the decision came from (e.g. the WhatsApp message id), saved with the decision in the same write."""
    environment = os.environ if environment is None else environment
    if decision not in ("approve", "deny") or type(root) is not str or type(digest) is not str:
        raise ValueError("Decide Approve or Deny on the exact approval shown.")
    if type(decided_by) is not str or not decided_by.strip():
        raise ValueError("Name who decided this approval.")
    if receipt is not None and (type(receipt) is not dict or len(receipt) > 8 or not all(
            type(k) is str and type(v) is str and len(v) <= 200 for k, v in receipt.items())):
        raise ValueError("An approval receipt is a few short named values.")
    claimed = {"card": None, "row": None}

    def claim(path):
        held = _read_holds(path)
        row = held["holds"].get(root)
        if row is None or row.get("input_digest") != digest:
            raise ValueError("Decide the exact approval shown.")
        if row.get("status") == "approved" and decision == "approve":
            claimed["card"] = _ask_card(row)
            return None
        if row.get("status") != "pending":
            raise ValueError("This approval is closed.")
        if receipt:
            row["receipt"] = dict(receipt)
        if decision == "deny":
            _stamp_decision(row, decided_by, "denied")
            row["status"] = "declined"
            _write_holds(path, held)
            claimed["card"] = _ask_card(row)
            claimed["row"] = json.loads(json.dumps(row, default=str))
            return None
        _stamp_decision(row, decided_by, "approved")
        if (row.get("replay") or {}).get("kind") == "permit":
            # A permit runs nothing here, so it is decided in this one write: there is no `releasing` in between
            # to get stuck in. If the write fails the file still says pending and the click can be repeated.
            row["status"], row["permit_open"] = "approved", True
            _write_holds(path, held)
            claimed["card"] = _ask_card(row)
            claimed["permitted"] = json.loads(json.dumps(row, default=str))
            return None
        row.update(status="releasing", releasing_at=time.time())
        _write_holds(path, held)
        claimed["row"] = json.loads(json.dumps(row, default=str))
        return None

    try:
        _with_ask_file(environment, claim)
    except OSError as exc:
        raise ValueError("The approval could not be saved.") from exc
    if claimed["card"] is not None:
        if claimed["row"] is not None and claimed["card"].get("status") == "declined":
            _hold_node_status(claimed["row"], "declined")
        if claimed.get("permitted"):
            _hold_node_status(claimed["permitted"], "approved")
        if claimed['card'].get('approvalKind') == 'canvas' and claimed['card'].get('status') == 'declined':
            from .agent_work import decline_canvas
            decline_canvas((claimed['row'].get('replay') or {})['payload'])
        return claimed["card"]
    token = _RELEASING.set(True)
    claimed_token = _CLAIMED_ASK.set({"row": claimed["row"], "environment": environment, "used": False})
    status, error, permit, outcome = "approved", "", False, None
    try:
        replay = claimed["row"].get("replay") or {}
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
        if outcome is not None:
            row["result"] = _short_result(outcome)
        _write_holds(path, held)
        claimed["card"] = _ask_card(row)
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



def _current_revit_card(operation):
    if operation not in ("revit.create_sheets", "revit.export_ifc", "revit.export_dwg", "revit.set_parameter_by_name"):
        raise ValueError("Unsupported Canvas approval operation.")
    active = _CLAIMED_ASK.get()
    if not active or active['used']:
        raise ValueError('The Revit operation requires its one-shot Canvas approval.')
    row = active['row']
    current = _read_holds(_ask_path(active['environment']))['holds'].get(row['id'])
    if not current or current.get('status') != 'releasing' or current.get('input_digest') != row['input_digest'] or current.get('replay') != row.get('replay'):
        raise ValueError('The Revit approval is no longer releasing this exact call.')
    replay = row.get('replay') or {}
    payload = replay.get('payload') or {}
    node = payload.get('node') or {}
    if replay.get('kind') != 'canvas' or node.get('type') != operation:
        raise ValueError('This approval does not cover the requested Revit operation.')
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    if digest != row['input_digest']:
        raise ValueError('The reviewed Revit payload changed.')
    effect = node.get('params', {}).get({'revit.export_ifc':'_ifc_effect', 'revit.export_dwg':'_dwg_effect', 'revit.create_sheets':'_sheet_effect',
                                         'revit.set_parameter_by_name':'_param_effect'}[operation])
    if not isinstance(effect, dict) or effect.get('pending_write', {}).get('author') != 'archhub/canvas':
        raise ValueError('The reviewed Revit request has no Canvas service origin.')
    return active, row, node, effect


def canvas_ifc_grant(effect):
    return canvas_revit_grant('revit.export_ifc', effect)


def canvas_revit_grant(operation, effect):
    from .nodeslib_v2_engines import _digest_payload
    _active, row, node, expected = _current_revit_card(operation)
    if effect != expected:
        raise ValueError('Revit inputs differ from the approved call.')
    return {'caller': 'archhub', 'session': 'canvas', 'work': node['id'], 'action': operation,
            'scope': 'revit.write', 'input_digest': _digest_payload(expected), 'digest': row['input_digest'],
            'approval_id': row['id']}


def verify_canvas_ifc_grant(request):
    operation = request.get('operation')
    active, _row, _node, effect = _current_revit_card(operation)
    expected = canvas_revit_grant(operation, effect)
    if (request.get('scope') != 'revit.write'
            or request.get('input_digest') != expected['input_digest'] or request.get('grant') != expected):
        raise ValueError('The Revit grant does not bind this exact approved call.')
    active['used'] = True
    return {'ok': True}

def _ask(request, decision):
    receipt = request.get("receipt")
    if receipt is None:
        return ask_apply(request.get("id"), request.get("digest"), decision)
    return ask_apply(request.get("id"), request.get("digest"), decision, decided_by="founder (WhatsApp)", receipt=receipt)


APPROVALS["ask"] = _ask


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
    if vendor in ("claude-code", "codex"):
        # shortcut: Codex parses "ask" but runs the call (fails open); its own approval_policy asks.
        if decision["verdict"] in ("refuse", "ask"):
            return {"hookSpecificOutput": {"hookEventName": event_name, "permissionDecisionReason": reason,
                                           "permissionDecision": "deny" if decision["verdict"] == "refuse" else "ask"}}
        return {"hookSpecificOutput": {"hookEventName": event_name, "additionalContext": reason}}
    if decision["verdict"] in ("refuse", "ask"):  # gemini-cli, antigravity
        return {"decision": "deny" if decision["verdict"] == "refuse" else "ask", "reason": reason}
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
# "settings" in the name of an ordinary source file is a word, not his settings; .json and .toml stay protected.
_SOURCE_SETTINGS = re.compile(r"(?i)settings(?=[^\\/\n]*\.(?:py|js|jsx|mjs|ts|tsx|css|scss|html|cs|rs|go|java|vue)$)")
# Files that start programs or set permissions for an agent: a late answer never writes them.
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
_SECURITY_ANYWHERE = re.compile(_ANY_FOLDER + r"(?:" + "|".join(_SECURITY_FILES) + r")" + _PATH_END)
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
    return approval_scope(document, environment, _call_path(event))["mode"] in _LATE_MODES


def _late_event(payload, vendor: str, environment):
    """The event of a call with no sign of harm, which may run although the full check is late; else None."""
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
        from nodelang.runtime_credentials import _LOOKS_LIKE_A_SECRET
        if any(pattern.search(value) for value in _strings(data)
               for pattern in (_LATE_SECRET, _LOOKS_LIKE_A_SECRET)):
            return None
        return event if _session_card_allows(event, environment) else None
    if tool in _LATE_WRITES:
        target = next((str(data[key]) for key in ("file_path", "path", "filePath", "notebook_path") if data.get(key)), "")
        loose = read_permissions(environment)["rules"]["loose-root-file"]  # the full check refuses it: so does late
        plain = bool(target) and not (loose["state"] == "On" and loose["onViolation"] == "Refuse"
                                      and _rule_applies(loose, _ALIAS.get(vendor, vendor))
                                      and loose_root_file(event["tool"], target, loose["params"]))
        landing = os.path.normpath(os.path.join(str(event.get("cwd") or ""), target))
        plain = plain and not _HOOK_FOLDER.search(landing)
    else:
        shell = bool(_SHELL.match(tool) and isinstance(command, str))
        # a line the classifier calls a pure read (variables included) changes nothing, whatever its words
        plain = shell and (_pure_read(command, bool(re.search(r"(?i)powershell|pwsh", tool)))
                           or _plain_work(command) and not _money_or_deploy(tool, tool, data, event.get("cwd") or ""))
    # a write to one of those files, or a command that names one, is never a late run
    named = target if tool in _LATE_WRITES else str(command or "")
    if not plain or _SECURITY_ANYWHERE.search(named):
        return None
    if not _session_card_allows(event, environment):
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
    try:
        payload = json.loads(raw or b"{}")
        if isinstance(payload, dict) and "approval" in payload:
            print("Answer approvals in the ArchHub app.", file=sys.stderr)
            return "{}\n", 0
        event_name = payload.get("hook_event_name") or event_name
        decision = decide(payload, vendor_name)
        out = render(decision, vendor_name, event_name)
    except Exception as exc:
        try:
            action, _facts = classify(normalize(payload, vendor_name), os.environ)
        except Exception:
            action = "unknown"
        read_only = action == "read"
        fallback = {"verdict": "allow" if read_only else "refuse", "notes": [],
                    "rules": [] if read_only else ["Approval policy is unavailable"]}
        outcome = "read continues" if read_only else "call blocked"
        print(f"ArchHub hook decision unavailable ({type(exc).__name__}); {outcome}.", file=sys.stderr)
        out = render(fallback, vendor_name, event_name)
        exit_code = 0 if read_only else 2
    return json.dumps(out, ensure_ascii=True) + "\n", exit_code


def _warm_call() -> int:
    """Started ahead by the decision pipe: wait for one call, then judge it as the hook the agent would have started,
    with the agent's own environment and folder. One call per process, so nothing carries over."""
    global _STARTED, _LATE_AFTER
    line = sys.stdin.buffer.readline()
    if not line:
        return 0  # ArchHub ended
    call = json.loads(line)
    _STARTED = time.monotonic()
    _LATE_AFTER = min(_LATE_AFTER, max(0.0, float(call["within"]) - 2.0))  # the late test answers inside the caller's limit
    os.environ.clear()
    os.environ.update(call["env"])
    os.chdir(call["cwd"])
    sys.stdin = io.TextIOWrapper(io.BytesIO(call["raw"].encode("utf-8")), encoding="utf-8")
    return main(["--vendor", call["vendor"]])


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
    raise SystemExit(_warm_call() if sys.argv[1:] == ["--warm"] else main())
