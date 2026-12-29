"""Connect a person's own assistants to the installed ArchHub MCP server, on consent.

One server, the installed native owner (nodelang/native_agent_mcp.py, entry
name SERVER_NAME). It carries the Work, Workshop and host tools (``hosts.status``
and the host tools of native_host_tools; host effects need a claimed Work).
Settings -> Hosts shows each client's state and writes an entry only after the
person presses Connect for that client. ``mcp_server_spec`` is what any
installer writes and removes for a client.

* Claude Code: through its own command (client_mcp_installation, unchanged).
* Codex: one ``[mcp_servers.SERVER_NAME]`` table appended to
  %USERPROFILE%\\.codex\\config.toml (or $CODEX_HOME), bytes before it kept.
  Codex hands CODEX_THREAD_ID to the server through ``env_vars``.
* OpenCode: on consent the native MCP entry and portable Workshop plugin are
  written to its config folder, importing opencode-plugin.mjs pinned by sha256.
  Its V1 config hook and V2 MCP transform inject ``archhub-agent`` (the same
  supervised native owner) alongside ``archhub-tools`` (custom connections).
  A native OPENCODE_SESSION_ID is forwarded when available; otherwise the
  plugin supplies a process-local connector session, never a guessed ``ses_``
  conversation. Conversations in one process share that connector identity.
  No hand-edited MCP entry or user-specific identity is needed.

A differing entry of the same name, an unreadable config or a legacy entry
(client_mcp_installation.LEGACY_NAMES) is reported and left untouched, except
ArchHub's verified development-era coordination entry, which Replace retires. Nothing
here starts the server, so nothing here proves a connection or a host action.
"""
from __future__ import annotations

from .user_paths import state_directory

import json
import os
import tempfile
from pathlib import Path

from .client_mcp_installation import (
    LEGACY_NAMES,
    RegistrationRefused,
    deploy_supervisor,
    is_previous_entry,
    managed_entry,
    refresh_legacy_supervisor,
    readiness as claude_readiness,
    register_claude_code,
    confirm_entries,
    stale_entries,
)
from .native_workshop_profile import SERVER_NAME

CLIENTS = ("claude-code", "codex", "opencode", "gemini-cli", "cursor", "copilot", "goose", "antigravity-ide")
_MAX_CONFIG_BYTES = 4 * 1024 * 1024


def install_roots(environment=None) -> tuple[Path, Path]:
    """This installation and the launcher's state folder (nodelang/launcher.py owns it)."""
    env = os.environ if environment is None else environment
    root = Path(os.path.abspath(Path(__file__).resolve().parent.parent))
    state = state_directory(env)
    return root, state


def codex_entry(install_root, state_root) -> dict:
    entry = managed_entry(install_root, state_root)
    env = dict(entry["env"], ARCHHUB_COORDINATION_VENDOR="codex")
    return {"command": entry["command"], "args": list(entry["args"]),
            "env_vars": ["CODEX_THREAD_ID"], "env": env}


def mcp_server_spec(client: str, *, existing=None, environment=None) -> dict:
    """What an installer writes and removes for one client; reads nothing, writes nothing.

    ``add`` holds exactly one entry, the shipped native owner of this install.
    ``remove`` names the existing entries (``existing`` is the client's current
    server table) that are verified ArchHub development-era entries; ``ask``
    names those to remove only on the person's word. Each carries its reason.
    """
    env = os.environ if environment is None else environment
    root, state = install_roots(env)
    if client == "baboom":
        return {"client":client,"server_name":SERVER_NAME,"add":{},"remove":{},"ask":{},
                "in_process":"ApplicationServer.shared_agent_mail"}
    entry = _native_entry(client, root, state)
    name = "archhub-agent" if client == "opencode" else SERVER_NAME
    return {"client": client, "server_name": name, "add": {name: entry},
            "remove": stale_entries(existing or {}), "ask": confirm_entries(existing or {})}


def _native_entry(client, root, state):
    """One installed owner, rendered in each client's native MCP schema."""
    if client == "claude-code":
        entry = managed_entry(root, state)
    elif client == "codex":
        entry = codex_entry(root, state)
    elif client in {"opencode", "antigravity", "antigravity-ide", "gemini-cli", "goose", "cursor", "copilot"}:
        entry = managed_entry(root, state)
        entry["env"]["ARCHHUB_COORDINATION_VENDOR"] = client
        if client == "opencode":
            entry = {"type":"local", "enabled":True,
                "command":[entry["command"], *entry["args"]], "environment":entry["env"]}
        elif client in {"antigravity", "antigravity-ide", "gemini-cli", "cursor"}:
            entry.pop("type", None)
        elif client == "copilot":
            from .command_registry import agent_commands
            entry.update(type="local", tools=sorted(row['action']['tool'] for row in agent_commands()))
        elif client == "goose":
            entry = {"type":"stdio", "enabled":True, "name":SERVER_NAME,
                "cmd":entry["command"], "args":entry["args"], "envs":entry["env"]}
    else:
        raise ValueError("no MCP server spec for %r" % client)
    return entry


def _native_config(client, env):
    home = env.get("USERPROFILE")
    if not home:
        raise RegistrationRefused("client home directory is unavailable")
    if client == "opencode":
        return _opencode_config_dir(env) / "opencode.json", "mcp"
    if client == "goose":
        base = Path(env.get("XDG_CONFIG_HOME") or str(Path(home) / ".config"))
        return base / "goose" / "config.yaml", "extensions"
    relative = {"gemini-cli": ".gemini/settings.json", "cursor": ".cursor/mcp.json",
                "antigravity-ide": ".gemini/antigravity/mcp_config.json",
                "copilot": ".copilot/mcp-config.json"}[client]
    return Path(home) / relative, "mcpServers"


def _register_native_config(client, root, state, env):
    """Merge one native entry; refuse foreign entries and protect previous settings."""
    import hashlib
    from .client_mcp_installation import _require_plain
    from .workshop_config import write_with_backup
    from .runtime_credentials import protect_current_user_data
    load, parse_errors = json.loads, (ValueError, UnicodeError)
    if client == "goose":
        import yaml
        load, parse_errors = yaml.safe_load, (*parse_errors, yaml.YAMLError)
    path, table = _native_config(client, env)
    _require_plain(path, "file", may_be_absent=True)
    raw = path.read_bytes() if path.exists() else None
    if raw is not None and len(raw) > _MAX_CONFIG_BYTES:
        raise RegistrationRefused("connector settings are over budget")
    # Do not introduce a higher-precedence JSON file over a person's JSONC settings.
    if client == "opencode" and path.with_suffix(".jsonc").exists():
        return {"client": client, "state": "conflict", "reason": "existing OpenCode JSONC settings need reconciliation"}
    try:
        data = load(raw) if raw else {}
    except parse_errors:
        raise RegistrationRefused("connector settings are unreadable") from None
    if client == "goose" and data is None:
        data = {}
    if type(data) is not dict or type(data.get(table, {})) is not dict:
        raise RegistrationRefused("connector table is unreadable")
    servers = data.setdefault(table, {})
    entry = _native_entry(client, root, state)
    name = "archhub-agent" if client == "opencode" else SERVER_NAME
    old = servers.get(name)
    if old is not None and old != entry:
        return {"client": client, "state": "conflict", "config": str(path)}
    deploy_supervisor(root, state)
    if old != entry:
        servers[name] = entry
        path.parent.mkdir(parents=True, exist_ok=True)
        backup = Path(state) / "private-client-backups"
        backup.mkdir(parents=True, exist_ok=True)
        text = yaml.safe_dump(data, sort_keys=False) if client == "goose" else json.dumps(data, indent=2) + "\n"
        write_with_backup(path, text, backup,
            expected_digest=hashlib.sha256(raw).hexdigest() if raw is not None else "absent",
            protect_backup=lambda value: protect_current_user_data(value, purpose='archhub.client-hook-backup/v1'))
    saved = load(path.read_bytes())
    if saved.get(table, {}).get(name) != entry:
        raise RegistrationRefused("native MCP entry readback failed")
    return {"client": client, "state": "registered", "config": str(path)}


def _codex_home(env) -> Path | None:
    """The one effective Codex home: CODEX_HOME, else %USERPROFILE%\\.codex. Connection
    entry, hooks, readiness and uninstall all use this."""
    home = env.get("CODEX_HOME") or (Path(env["USERPROFILE"]) / ".codex" if env.get("USERPROFILE") else None)
    return Path(home) if home else None


def _codex_config(env) -> Path | None:
    home = _codex_home(env)
    return home / "config.toml" if home else None


def _toml_string(value: str) -> str:
    # A JSON string of printable text is a valid TOML basic string.
    return json.dumps(value, ensure_ascii=False)


def _codex_block(entry: dict) -> str:
    lines = ["", "[mcp_servers.%s]" % SERVER_NAME,
             "command = %s" % _toml_string(entry["command"]),
             "args = [%s]" % ", ".join(_toml_string(a) for a in entry["args"]),
             "env_vars = [%s]" % ", ".join(_toml_string(a) for a in entry["env_vars"]),
             "", "[mcp_servers.%s.env]" % SERVER_NAME]
    lines += ["%s = %s" % (key, _toml_string(value)) for key, value in entry["env"].items()]
    return "\n".join(lines) + "\n"


# ArchHub's own development-era launch of this same server name: the source-tree
# start (python -m nodelang.clean_coordination_mcp, PYTHONPATH) with no env_vars.
# Codex then hands the server no CODEX_THREAD_ID, so it exits before the MCP
# handshake. Only this exact shape is replaced, and only on consent; any other
# same-name entry stays a conflict and is never touched.
_DEV_ERA_ARGS = ["-m", "nodelang.clean_coordination_mcp"]
_DEV_ERA_ENV = {"PYTHONPATH", "ARCHHUB_COORDINATION_VENDOR"}


def _retired_runpy_args(args):
    """Recognise the old loader's AST, never execute client configuration."""
    import ast
    import ntpath
    if type(args) is not list or '-c' not in args:
        return False
    offset = args.index('-c')
    if any(flag not in ('-I', '-B', '-E', '-s') for flag in args[:offset]) or len(args) not in (offset + 2, offset + 3):
        return False
    try:
        code = ast.parse(args[offset + 1]).body
    except (TypeError, SyntaxError):
        return False
    if (len(code) != 3 or not isinstance(code[0], ast.Import)
            or {item.name for item in code[0].names} != {'runpy', 'sys'}
            or any(item.asname for item in code[0].names)):
        return False
    expected = ast.parse("import runpy,sys;sys.path.insert(0,sys.argv.pop(1));runpy.run_module('nodelang.clean_coordination_mcp',run_name='__main__')").body
    if ast.dump(code[2]) != ast.dump(expected[2]):
        return False
    if ast.dump(code[1]) == ast.dump(expected[1]):
        return len(args) == offset + 3 and type(args[-1]) is str and ntpath.isabs(args[-1])
    if not isinstance(code[1], ast.Expr) or not isinstance(code[1].value, ast.Call):
        return False
    call, held = code[1].value, expected[1].value
    return (ast.dump(call.func) == ast.dump(held.func) and not call.keywords and len(call.args) == 2
            and ast.dump(call.args[0]) == ast.dump(held.args[0])
            and isinstance(call.args[1], ast.Constant) and type(call.args[1].value) is str
            and ntpath.isabs(call.args[1].value) and len(args) == offset + 2)


def _dev_era_connector_entry(entry, vendor) -> bool:
    import ntpath
    if type(entry) is not dict or set(entry) - {"command", "args", "env", "env_vars"}:
        return False
    command, env, args = entry.get("command"), entry.get("env"), entry.get("args")
    hints = {"WORKSHOP_STATE_DIR", "WORKSHOP_NODE"}
    if (type(command) is not str or ntpath.basename(command).casefold() != 'python.exe'
            or type(env) is not dict or set(env) - _DEV_ERA_ENV - hints
            or env.get('ARCHHUB_COORDINATION_VENDOR', vendor) != vendor
            or 'PYTHONPATH' in env and (type(env['PYTHONPATH']) is not str or not ntpath.isabs(env['PYTHONPATH']))):
        return False
    if set(env) & hints:
        # Old isolated loaders carried Workshop hints; they are not a second owner.
        if (not _retired_runpy_args(args)
                or any(type(env[key]) is not str or not env[key] or '\x00' in env[key]
                       for key in hints & set(env))
                or 'WORKSHOP_STATE_DIR' in env and not ntpath.isabs(env['WORKSHOP_STATE_DIR'])):
            return False
    if args == _DEV_ERA_ARGS:
        return 'env_vars' not in entry and 'PYTHONPATH' in env
    return (_retired_runpy_args(args)
            and entry.get('env_vars', ['CODEX_THREAD_ID']) == ['CODEX_THREAD_ID'])


def _dev_era_codex_entry(entry) -> bool:
    return _dev_era_connector_entry(entry, 'codex')


def _replace_codex_table(text: str, block: str) -> str:
    """Swap the one [mcp_servers.SERVER_NAME] table (with its sub-tables) in place.

    Every line outside that table is kept, including comments around it; a
    comment directly above the next table belongs to that table and stays.
    """
    lines = text.splitlines(keepends=True)
    head, sub = "[mcp_servers.%s]" % SERVER_NAME, "[mcp_servers.%s." % SERVER_NAME
    starts = [i for i, line in enumerate(lines) if line.strip() == head]
    if len(starts) != 1:
        raise ValueError("the server table is not in one recognisable place")
    start, end = starts[0], starts[0] + 1
    while end < len(lines):
        stripped = lines[end].strip()
        if stripped.startswith("[") and not stripped.startswith(sub):
            break
        end += 1
    while end > start + 1 and lines[end - 1].strip().startswith("#"):
        end -= 1
    if any(line.strip().startswith(sub) for line in lines[:start] + lines[end:]):
        raise ValueError("the server table is split across the file")
    replacement = block.lstrip("\n")
    if end < len(lines):
        replacement += "\n"
    return "".join(lines[:start]) + replacement + "".join(lines[end:])


def _others(data: dict) -> dict:
    servers = data.get("mcp_servers", {})
    return {**data, "mcp_servers": {k: v for k, v in servers.items() if k != SERVER_NAME}}


def codex_readiness(install_root, state_root, environment=None) -> dict:
    env = os.environ if environment is None else environment
    report = {"client": "codex", "server_name": SERVER_NAME, "legacy_migration_needed": []}
    try:
        report["entry"] = entry = codex_entry(install_root, state_root)
    except RegistrationRefused as exc:
        return dict(report, state="install_incomplete", reason=str(exc))
    path = _codex_config(env)
    if path is None:
        return dict(report, state="config_location_unverified")
    report["config"] = str(path)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return dict(report, state="ready_to_register", config_exists=False)
    except OSError:
        return dict(report, state="config_unreadable")
    if len(raw) > _MAX_CONFIG_BYTES:
        return dict(report, state="config_unreadable")
    import tomllib
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeError, tomllib.TOMLDecodeError):
        return dict(report, state="config_unreadable")
    servers = data.get("mcp_servers", {})
    if type(servers) is not dict:
        return dict(report, state="config_unreadable")
    report["legacy_migration_needed"] = [name for name in LEGACY_NAMES if name in servers]
    if SERVER_NAME in servers:
        if servers[SERVER_NAME] == entry:
            return dict(report, state="registered")
        if _dev_era_codex_entry(servers[SERVER_NAME]) or is_previous_entry(servers[SERVER_NAME], install_root):
            return dict(report, state="migration_available",
                        reason="ArchHub's development-era start of this server gives it no "
                               "CODEX_THREAD_ID, so Codex cannot start it; Replace writes this install's entry")
        return dict(report, state="conflict", reason="Unknown or unmanaged entry; left untouched")
    if report["legacy_migration_needed"]:
        return dict(report, state="legacy_migration_required")
    return dict(report, state="ready_to_register", config_exists=True)


def migrate_codex(install_root, state_root, *, consent, environment=None) -> dict:
    """Replace only ArchHub's development-era table, on consent; every other setting keeps its meaning.

    The whole prior file is kept, DPAPI-protected, in the private backup folder.
    The rewrite must parse to this install's entry with every other setting
    unchanged before it is written, and is read back after; otherwise nothing
    is claimed.
    """
    import hashlib
    import tomllib
    from .workshop_config import WorkshopConfigRefused, write_with_backup
    env = os.environ if environment is None else environment
    before = codex_readiness(install_root, state_root, env)
    if consent is True and before["state"] == "registered":
        deploy_supervisor(install_root, state_root)
    if consent is not True or before["state"] != "migration_available":
        return before
    path = Path(before["config"])
    raw = path.read_bytes()
    # Eligibility is decided again on these exact bytes, the ones that are hashed
    # and rewritten: another writer may have changed the entry since readiness.
    try:
        old = tomllib.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError):
        return dict(before, state="config_unreadable")
    current = old.get("mcp_servers", {}).get(SERVER_NAME) if type(old.get("mcp_servers")) is dict else None
    if not (_dev_era_codex_entry(current) or is_previous_entry(current, install_root)):
        return dict(before, state="registered" if current == before["entry"] else "conflict",
                    reason="the entry changed after it was checked; nothing was written")
    try:
        text = _replace_codex_table(raw.decode("utf-8"), _codex_block(before["entry"]))
        new = tomllib.loads(text)
    except (ValueError, UnicodeError) as exc:
        return dict(before, state="migration_unconfirmed", reason=str(exc))
    if _others(old) != _others(new) or new.get("mcp_servers", {}).get(SERVER_NAME) != before["entry"]:
        return dict(before, state="migration_unconfirmed",
                    reason="the rewrite would change more than this server's entry")
    backup_dir = Path(state_root) / "private-client-backups"
    deploy_supervisor(install_root, state_root)
    from .client_mcp_installation import _require_plain
    _require_plain(backup_dir, "directory", may_be_absent=True)
    backup_dir.mkdir(parents=True, exist_ok=True)
    from .runtime_credentials import protect_current_user_data
    try:
        result = write_with_backup(
            path, text, backup_dir, expected_digest=hashlib.sha256(raw).hexdigest(),
            protect_backup=lambda data: protect_current_user_data(
                data, purpose="archhub.client-hook-backup/v1"))
    except WorkshopConfigRefused as exc:
        return dict(before, state="migration_unconfirmed", reason=str(exc))
    after = codex_readiness(install_root, state_root, env)
    if after["state"] != "registered":
        return dict(after, state="migration_unconfirmed", reason="entry_not_found_after_write")
    return dict(after, backup=result.get("backup"))


def register_codex(install_root, state_root, *, consent, environment=None) -> dict:
    """Append our table only on consent and only where no same-name entry exists; re-read.

    ArchHub's own development-era entry of the same name is replaced instead
    (migrate_codex), on the same consent; any other same-name entry is left.
    """
    env = os.environ if environment is None else environment
    before = codex_readiness(install_root, state_root, env)
    if consent is True and before["state"] == "migration_available":
        return migrate_codex(install_root, state_root, consent=True, environment=env)
    if consent is not True or before["state"] not in ("ready_to_register", "registered"):
        return before
    deploy_supervisor(install_root, state_root)
    if before["state"] == "registered":
        return before
    path = Path(before["config"])
    path.parent.mkdir(parents=True, exist_ok=True)
    original = path.read_bytes() if before["config_exists"] else b""
    separator = b"" if not original or original.endswith(b"\n") else b"\n"
    payload = original + separator + _codex_block(before["entry"]).encode("utf-8")
    descriptor, temporary = tempfile.mkstemp(prefix=".config.toml.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        # Refuse to replace a file another writer changed since it was read.
        if (path.read_bytes() if path.exists() else b"") != original:
            return dict(before, state="registration_unconfirmed", reason="config_changed_during_write")
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
    after = codex_readiness(install_root, state_root, env)
    if after["state"] != "registered":
        after.update(state="registration_unconfirmed", reason="entry_not_found_after_write")
    return after


OPENCODE_PLUGIN_NAME = "workshop.js"
OPENCODE_GOVERNANCE_BLOCKER = (
    "OpenCode's tool governance loader is not written: its write gate "
    "(opencode_native_gate.py with pretooluse_validate and governed_write_broker) lives only "
    "in the ArchHub workspace's 00.GOVERNANCE/03.AGENT-HOOKS, and the installed app ships no gate")


def _opencode_config_dir(env) -> Path | None:
    """OpenCode's global config folder: $XDG_CONFIG_HOME/opencode, else ~/.config/opencode."""
    base = env.get("XDG_CONFIG_HOME") or (
        str(Path(env["USERPROFILE"]) / ".config") if env.get("USERPROFILE") else None)
    return Path(base) / "opencode" if base else None


def _opencode_installed(env) -> bool:
    from .model_router import find_assistant
    folder = _opencode_config_dir(env)
    return bool((folder is not None and folder.is_dir()) or find_assistant("opencode", env))


GATEWAY_LOADER = ("import runpy,sys;sys.path.insert(0,sys.argv.pop(1));"
                  "runpy.run_module('nodelang.custom_mcp_gateway',run_name='__main__')")


def render_opencode_plugin(install_root, state_root) -> str:
    """The portable Workshop plugin for OpenCode; the same for every user of one install."""
    import hashlib
    module = Path(install_root) / "nodelang" / "workshop" / "opencode-plugin.mjs"
    if not module.is_file():
        raise RegistrationRefused("installed Workshop module missing")
    revision = hashlib.sha256(module.read_bytes()).hexdigest()
    state = str(Path(state_root) / "workshop").replace("\\", "/")
    literal = lambda value: json.dumps(value, ensure_ascii=True)
    # OpenCode 1.18.29+ and 2.x read one default export {id, server, setup}: V1 calls server(), V2 calls
    # setup() and refuses a module without it. The named export stays for OpenCode before 1.18.29; a second
    # load in one process only adds its client (createWorkshopPlugin's per-process guard).
    # The person's own MCP servers (custom_mcp) as one local MCP server in OpenCode, from this install's venv.
    # pythonw: OpenCode (Bun) starts MCP servers without hiding them, so python.exe flashed a console.
    from .workshop_config import windowless_python
    root = Path(install_root)
    tools = {"command": [str(windowless_python(root / ".venv" / "Scripts" / "python.exe")), "-I", "-B", "-c",
                         GATEWAY_LOADER, str(root)],
             "cwd": str(root)}
    entry = managed_entry(root, state_root)
    agent = {"command": [entry["command"], *entry["args"]],
             "environment": dict(entry["env"], ARCHHUB_COORDINATION_VENDOR="opencode"),
             "cwd": str(root)}
    options = "{stateDirectory:%s,tools:%s,agent:%s}" % (
        literal(state), json.dumps(tools, ensure_ascii=True), json.dumps(agent, ensure_ascii=True))
    return ("// ArchHub Workshop for OpenCode, written by ArchHub on your consent.\n"
            "import {createWorkshopPlugin, createWorkshopPluginV2} from %s;\n"
            "const options = %s;\n"
            "export const Workshop = createWorkshopPlugin(options);\n"
            "export default {id:\"archhub-workshop\", server:Workshop, setup:createWorkshopPluginV2(options)};\n"
            % (literal(module.as_uri() + "?revision=" + revision), options))


def _archhub_workshop_loader(raw: bytes) -> bool:
    text = raw.decode("utf-8", "replace")
    return ("createWorkshopPlugin" in text
            and "/nodelang/workshop/opencode-plugin.mjs" in text and len(raw) < 4096)


def opencode_readiness(install_root, state_root, environment=None) -> dict:
    env = os.environ if environment is None else environment
    report = {"client": "opencode", "server_name": SERVER_NAME,
              "governance": "blocked", "governance_reason": OPENCODE_GOVERNANCE_BLOCKER}
    if not _opencode_installed(env):
        return dict(report, state="not_installed")
    folder = _opencode_config_dir(env)
    if folder is None:
        return dict(report, state="config_location_unverified")
    target = folder / "plugins" / OPENCODE_PLUGIN_NAME
    report["config"] = str(target)
    if not (Path(install_root) / "BUILD_METADATA.json").is_file():
        # workshop_config.installed_stop_hook: assistant hooks come only from the installed ArchHub.
        return dict(report, state="install_required",
                    reason="assistant plugins are installed only from the installed ArchHub")
    try:
        report["plugin"] = render_opencode_plugin(install_root, state_root)
    except RegistrationRefused as exc:
        return dict(report, state="install_incomplete", reason=str(exc))
    try:
        raw = target.read_bytes()
    except FileNotFoundError:
        return dict(report, state="ready_to_register", config_exists=False)
    except OSError:
        return dict(report, state="config_unreadable")
    if raw.replace(b"\r\n", b"\n") == report["plugin"].encode("utf-8"):
        return dict(report, state="registered")
    if _archhub_workshop_loader(raw):
        return dict(report, state="ready_to_register", config_exists=True,
                    reason="an older ArchHub Workshop plugin is replaced")
    return dict(report, state="conflict",
                reason="another %s is in the OpenCode plugins folder; left unchanged" % OPENCODE_PLUGIN_NAME)


def register_opencode(install_root, state_root, *, consent, environment=None) -> dict:
    """Register the native owner and its identity plugin on consent, then re-read."""
    from .workshop_config import write_with_backup, WorkshopConfigRefused
    env = os.environ if environment is None else environment
    before = opencode_readiness(install_root, state_root, env)
    if consent is not True or before["state"] not in ("ready_to_register", "registered"):
        return before
    native = _register_native_config("opencode", install_root, state_root, env)
    if native["state"] != "registered":
        return native
    if before["state"] == "registered":
        return before
    deploy_supervisor(install_root, state_root)
    target = Path(before["config"])
    target.parent.mkdir(parents=True, exist_ok=True)
    backup_dir = Path(state_root) / "private-client-backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    import hashlib
    expected = (hashlib.sha256(target.read_bytes()).hexdigest()
                if before["config_exists"] else "absent")
    try:
        result = write_with_backup(target, before["plugin"], backup_dir, expected_digest=expected)
    except WorkshopConfigRefused as exc:
        return dict(before, state="registration_unconfirmed", reason=str(exc))
    if result.get("sha256"):
        receipts = _read_hook_receipts(state_root)
        receipts["opencode"] = {"target": str(target), "after": result["sha256"],
                                "backup": result.get("backup")}
        _write_hook_receipts(state_root, receipts)
    after = opencode_readiness(install_root, state_root, env)
    if after["state"] != "registered":
        after.update(state="registration_unconfirmed", reason="plugin_not_found_after_write")
    return after


def refresh_opencode_plugin(environment=None) -> dict:
    """App start: replace an older ArchHub Workshop plugin in place. The consent that wrote it covers its
    update; a missing plugin is never written here and a foreign one is left alone."""
    env = os.environ if environment is None else environment
    root, state = install_roots(env)
    before = opencode_readiness(root, state, env)
    if before["state"] not in ("ready_to_register", "registered") or not Path(before.get("config", "")).is_file():
        return before
    return register_opencode(root, state, consent=True, environment=env)


def _remove_opencode_plugin(receipt) -> dict:
    """Uninstall: delete the plugin only while it still holds exactly the bytes ArchHub wrote."""
    import hashlib
    row = {"vendor": "opencode", "changed": False, "method": "absent"}
    if not receipt or not receipt.get("target") or not receipt.get("after"):
        return row
    target = Path(receipt["target"])
    try:
        raw = target.read_bytes()
    except FileNotFoundError:
        return row
    if hashlib.sha256(raw).hexdigest() != receipt["after"]:
        return dict(row, method="kept_changed")
    target.unlink()
    return dict(row, changed=True, method="removed")


def _claude(install_root, state_root, env) -> dict:
    report = claude_readiness(install_root, state_root, environment=env)
    state = report.pop("claude_code")
    return dict(report, client="claude-code", state=state)


def _gemini_state(hooks, env) -> str:
    """Gemini CLI has no connection entry here; say only what its folder and hooks show."""
    profile = env.get("USERPROFILE")
    if not profile or not (Path(profile) / ".gemini").is_dir():
        return "not_installed"
    return "hook_only" if hooks.get("state") == "configured" else "unsupported"


def readiness(environment=None) -> dict:
    """Every client's state for this Windows user; reads files only."""
    env = os.environ if environment is None else environment
    root, state = install_roots(env)
    clients = [_claude(root, state, env), codex_readiness(root, state, env),
               opencode_readiness(root, state, env), {"client": "gemini-cli"}]
    for client in clients:
        client["hooks"] = hook_readiness(client["client"], environment=env)
    clients[-1]["state"] = _gemini_state(clients[-1]["hooks"], env)
    return {"server_name": SERVER_NAME, "clients": clients}


def register(client: str, *, consent, environment=None) -> dict:
    """Write one client's entry on this explicit consent, then report what is true."""
    env = os.environ if environment is None else environment
    if client not in CLIENTS:
        raise ValueError("unknown assistant client")
    if consent is not True:
        raise ValueError("registration needs the person's explicit consent")
    root, state = install_roots(env)
    if client == "claude-code":
        report = register_claude_code(root, state, consent=True, environment=env)
        state_name = report.pop("claude_code")
        return dict(report, client=client, state=state_name)
    if client == "codex":
        return register_codex(root, state, consent=True, environment=env)
    if client != "opencode":
        return _register_native_config(client, root, state, env)
    return register_opencode(root, state, consent=True, environment=env)


__all__ = ["CLIENTS", "codex_entry", "codex_readiness", "install_roots", "mcp_server_spec",
           "migrate_codex", "opencode_readiness", "readiness", "register", "register_codex",
           "refresh_opencode_plugin", "register_opencode", "render_opencode_plugin"]



_HOOK_FOLDERS = {"claude-code": ".claude", "codex": ".codex", "gemini-cli": ".gemini",
                 "antigravity": ".gemini/config"}


def _client_folder(client, env):
    """The folder whose presence means this assistant is installed for this user."""
    if client == "codex":
        return _codex_home(env)
    profile = env.get("USERPROFILE")
    return Path(profile) / _HOOK_FOLDERS[client] if profile else None


def _hook_homes(client, env):
    from .workshop_config import WorkshopConfigRefused
    if not env.get("USERPROFILE"):
        raise WorkshopConfigRefused("client home directory is unavailable")
    codex_home = _codex_home(env) if client == "codex" else None
    if codex_home is not None and not codex_home.is_absolute():
        raise WorkshopConfigRefused("CODEX_HOME must be an absolute folder")
    return Path(env["USERPROFILE"]), codex_home


def _hook_plan(client, env, *, include_gate, migrate):
    """One private plan: ArchHub's installed end-of-turn check, plus (Settings only) the
    in-place spelling repair of an existing workspace gate. The gate is never added.
    migrate (Settings only, reviewed) moves another or stale ArchHub copy's check here."""
    from .workshop_config import (observed_client_hook_binding, plan_client_hook_install,
                                      plan_antigravity_stop_cutover, WorkshopConfigRefused)
    if client == "antigravity":
        # Antigravity's hooks file is the archhub-governance/flat shape, not the
        # grouped settings.json shape, so its end-of-turn cutover is the localized
        # Stop-only replacement -- same consented preview/repair path, different writer.
        if not env.get("USERPROFILE"):
            raise WorkshopConfigRefused("client home directory is unavailable")
        root, state = install_roots(env)
        plan = plan_antigravity_stop_cutover(home=Path(env["USERPROFILE"]), install_root=root)
        return plan, state
    if client not in _HOOK_FOLDERS:
        raise WorkshopConfigRefused("unsupported hook client")
    root, state = install_roots(env)
    home, codex_home = _hook_homes(client, env)
    binding = (observed_client_hook_binding(client, home=home, optional=True, codex_home=codex_home)
               if include_gate else None)
    executable, gate = binding or (None, None)
    plan = plan_client_hook_install(client, home=home, install_root=root, python_executable=executable,
                                    gate_script=gate, stop_root=root, migrate=migrate,
                                    codex_home=codex_home)
    return plan, state


_MIGRATION_WORDS = {
    "mixed": ("This install's end-of-turn check is set, and so is another or an old one. "
              "Repair moves it to this install and leaves only this install's."),
    "other_copy": "Another ArchHub copy's end-of-turn check is set here. Repair moves it to this install.",
    "stale": ("The end-of-turn check here points at a file that no longer exists (or a drive that is "
              "not connected). Repair moves it to this install."),
}


def _migration_words(plan):
    return _MIGRATION_WORDS["mixed" if "ours" in plan["stop_roles"] else plan["stop_binding"]]


def preview_hooks(client, *, environment=None, include_gate=True, migrate=True):
    """Owner-facing preview; disclose neither the full config nor secret backup bytes."""
    env = os.environ if environment is None else environment
    plan, _ = _hook_plan(client, env, include_gate=include_gate, migrate=migrate)
    preview = {"client": client, "plan_digest": plan["plan_digest"], "changed": plan["changed"],
               "events": plan["managed_events"], "activation": plan["activation"],
               "stop_binding": plan["stop_binding"], "stop_roles": plan["stop_roles"],
               "migration": plan["migration"],
               "description": "Add ArchHub's end-of-turn check while keeping your other settings. "
                              "Keep an encrypted backup of your current settings. "
                              "The assistant may still need to approve and load the changes."}
    if plan["migration"]:
        preview["description"] = _migration_words(plan) + " " + preview["description"]
    return preview


def _repair_hooks(client, *, consent, plan_digest, environment=None, include_gate=True, migrate=True):
    from .workshop_config import apply_client_hook_install, WorkshopConfigRefused
    if consent is not True:
        raise WorkshopConfigRefused("hook repair requires the reviewed user's consent")
    env = os.environ if environment is None else environment
    plan, state = _hook_plan(client, env, include_gate=include_gate, migrate=migrate)
    if plan["plan_digest"] != plan_digest:
        raise WorkshopConfigRefused("settings changed; review the current hook preview")
    backup_dir = state / "private-client-backups"
    from .client_mcp_installation import _require_plain
    _require_plain(backup_dir, "directory", may_be_absent=True)
    backup_dir.mkdir(parents=True, exist_ok=True)
    result = apply_client_hook_install(plan, expected_digest=plan_digest, backup_dir=backup_dir)
    if result["changed"]:
        _record_hook_write(state, client, plan, result)
    return {"client": client, "changed": result["changed"], "state": "configured",
            "activation_pending": True,
            "reason": "Settings are saved. We have not yet checked that the assistant is using them."}


import threading as _hook_threading
_HOOK_REPAIR_LOCK = _hook_threading.RLock()


def repair_hooks(client, *, consent, plan_digest, environment=None):
    with _HOOK_REPAIR_LOCK:
        return _repair_hooks(client, consent=consent, plan_digest=plan_digest, environment=environment)


def _gemini_entry(install_root, state_root):
    entry = managed_entry(install_root, state_root)
    entry.pop('type')
    entry['env']['ARCHHUB_COORDINATION_VENDOR'] = 'gemini'
    return entry


def _current_gemini_entry(entry, expected):
    # Both vendor names are shipped and resolve to the same Gemini identity.
    return entry == expected or entry == dict(expected, env=dict(expected['env'], ARCHHUB_COORDINATION_VENDOR='gemini-cli'))


def migrate_gemini(install_root, state_root, *, consent, environment=None) -> dict:
    """Replace only this product's retired Gemini entry, with encrypted custody."""
    import hashlib
    from .workshop_config import write_with_backup, settings_target
    from .client_mcp_installation import _require_plain
    env = os.environ if environment is None else environment
    profile = env.get('USERPROFILE')
    if consent is not True or not profile:
        return {'client': 'gemini-cli', 'state': 'not_connected'}
    path = settings_target('gemini-cli', home=profile)
    _require_plain(path, 'file', may_be_absent=True)
    if not path.is_file():
        return {'client': 'gemini-cli', 'state': 'not_installed'}
    if path.stat().st_size > _MAX_CONFIG_BYTES:
        raise ValueError('Gemini settings exceed the config byte budget')
    raw = path.read_bytes()
    data = json.loads(raw.decode('utf-8'))
    servers = data.get('mcpServers') if type(data) is dict else None
    old = servers.get(SERVER_NAME) if type(servers) is dict else None
    entry = _gemini_entry(install_root, state_root)
    if _current_gemini_entry(old, entry):
        deploy_supervisor(install_root, state_root)
        return {'client': 'gemini-cli', 'state': 'registered'}
    if not (_dev_era_connector_entry(old, 'gemini') or is_previous_entry(old, install_root)):
        return {'client': 'gemini-cli', 'state': 'conflict' if old is not None else 'not_connected'}
    servers[SERVER_NAME] = entry
    deploy_supervisor(install_root, state_root)
    backups = Path(state_root) / 'private-client-backups'
    _require_plain(backups, 'directory', may_be_absent=True)
    backups.mkdir(parents=True, exist_ok=True)
    from .runtime_credentials import protect_current_user_data
    result = write_with_backup(path, json.dumps(data, ensure_ascii=False, indent=2) + '\n', backups,
        expected_digest=hashlib.sha256(raw).hexdigest(),
        protect_backup=lambda value: protect_current_user_data(value, purpose='archhub.client-hook-backup/v1'))
    if json.loads(path.read_text(encoding='utf-8')) != data:
        raise ValueError('Gemini connector migration readback failed')
    return {'client': 'gemini-cli', 'state': 'registered', 'backup': result.get('backup')}


def _should_refresh_supervisor(install_root, state_root, env) -> bool:
    """True when an existing runtime supervisor is ArchHub-owned (shipped marker or Claude Code entry)."""
    from .client_mcp_installation import RUNTIME_FOLDER
    target = Path(state_root).parent / RUNTIME_FOLDER / "mcp_supervisor.py"
    if not target.is_file():
        return False
    try:
        if b"ARCHHUB_MCP_SUPERVISED" in target.read_bytes():
            return True
    except OSError:
        return False
    try:
        return claude_readiness(install_root, state_root, environment=env).get("claude_code") in (
            "registered", "registered_with_project_overrides")
    except (OSError, ValueError, RegistrationRefused):
        return False


def migrate_install_connectors(*, consent, environment=None, warning=None) -> list:
    """The Setup consent applies to existing managed connectors, never new ones."""
    env = os.environ if environment is None else environment
    ownership = preflight_install_connectors(env, warning=warning)
    root, state = install_roots(env)
    rows = []
    if consent is True:
        if _should_refresh_supervisor(root, state, env):
            deploy_supervisor(root, state)
        elif all(value == 'absent' for value in ownership.values()):
            refresh_legacy_supervisor(root, state)
    for vendor, migrate in (('codex', migrate_codex), ('gemini', migrate_gemini)):
        if ownership.get(vendor) in ('current', 'retired'):
            rows.append(migrate(root, state, consent=consent, environment=env))
        else:
            rows.append({'client': 'gemini-cli' if vendor == 'gemini' else vendor,
                         'state': 'skipped_unmanaged' if ownership.get(vendor) == 'other' else 'not_installed'})
    return rows


def preflight_install_connectors(environment=None, *, warning=None, install_root=None):
    """Leave unrecognised user settings unchanged; disclose file and reason."""
    import tomllib
    from .client_mcp_installation import _require_plain
    env = os.environ if environment is None else environment
    root, state = install_roots(env)
    if install_root is not None:
        root = Path(install_root)
        _require_plain(root, 'directory', may_be_absent=True)
    paths = [('codex', _codex_config(env), tomllib.loads, 'mcp_servers')]
    if env.get('USERPROFILE'):
        from .workshop_config import settings_target
        paths.append(('gemini', settings_target('gemini-cli', home=env['USERPROFILE']), json.loads, 'mcpServers'))
    ownership = {}
    report = warning if warning is not None else lambda message: print(message, flush=True)
    for vendor, path, parse, table in paths:
        if path is None:
            continue
        try:
            _require_plain(path, 'file', may_be_absent=True)
            if not path.is_file():
                continue
            if path.stat().st_size > _MAX_CONFIG_BYTES:
                raise ValueError('connector settings are over budget')
            data = parse(path.read_text(encoding='utf-8'))
            if type(data) is not dict or type(data.get(table, {})) is not dict:
                raise ValueError('connector table is unreadable')
            entry = data.get(table, {}).get(SERVER_NAME)
            if entry is None:
                ownership[vendor] = 'absent'
            elif _dev_era_connector_entry(entry, vendor) or is_previous_entry(entry, root):
                ownership[vendor] = 'retired'
            else:
                current = (_current_gemini_entry(entry, _gemini_entry(root, state)) if vendor == 'gemini'
                           else entry == codex_entry(root, state))
                ownership[vendor] = 'current' if current else 'other'
            if entry is not None and ownership[vendor] == 'other':
                report('Connector warning: ' + str(path) + ': unknown or unmanaged entry; left untouched')
        except (OSError, ValueError, RegistrationRefused):
            ownership[vendor] = 'other'
            # Do not print config contents or parser snippets containing secrets.
            report('Connector warning: ' + str(path) + ': unreadable or unsafe settings; left untouched')
    return ownership


def connect_hooks_on_setup(*, consent, environment=None) -> list:
    """The installer's "Connect my AI assistants to ArchHub" choice, through the same consent
    path as Settings > Repair: ArchHub's end-of-turn check for each assistant that is
    installed. An existing workspace gate is left exactly as it is."""
    from .workshop_config import WorkshopConfigRefused
    from .client_mcp_installation import RegistrationRefused
    if consent is not True:
        raise ValueError("connecting assistants needs the person's explicit consent")
    env = os.environ if environment is None else environment
    results = []
    with _HOOK_REPAIR_LOCK:
        for client in _HOOK_FOLDERS:
            folder = _client_folder(client, env)
            if folder is None or not folder.is_dir():
                results.append({"client": client, "state": "not_installed"})
                continue
            try:
                plan = preview_hooks(client, environment=env, include_gate=False, migrate=False)
                if plan["stop_binding"] in ("other_copy", "stale"):
                    # Never overwritten at setup, never called configured, even beside ours:
                    # reviewed in Settings. Only a lone stale entry is reported as stale.
                    lone_stale = plan["stop_binding"] == "stale" and "ours" not in plan["stop_roles"]
                    results.append({"client": client, "changed": False,
                                    "state": "stale" if lone_stale else "conflict",
                                    "roles": plan["stop_roles"], "reason": _migration_words(plan)})
                    continue
                done = _repair_hooks(client, consent=True, plan_digest=plan["plan_digest"],
                                     environment=env, include_gate=False, migrate=False)
                from .agent_onboard import install_rules
                install_rules(client, install_roots(env)[0], env)
                results.append({"client": client, "state": "configured", "changed": done["changed"]})
            except (WorkshopConfigRefused, RegistrationRefused, OSError, ValueError):
                results.append({"client": client, "state": "not_connected"})
        # OpenCode has no end-of-turn hook here; it connects through the Workshop plugin.
        root, state = install_roots(env)
        try:
            done = register_opencode(root, state, consent=True, environment=env)
            said = done["state"] if done["state"] in ("registered", "not_installed", "conflict") \
                else "not_connected"
            results.append({"client": "opencode", "state": said,
                            **({"reason": done["reason"]} if said == "conflict" else {})})
        except (WorkshopConfigRefused, RegistrationRefused, OSError, ValueError):
            results.append({"client": "opencode", "state": "not_connected"})
        for client in ("gemini-cli", "cursor", "copilot", "goose", "antigravity-ide"):
            try:
                path, _table = _native_config(client, env)
                if not path.parent.is_dir():
                    continue
                results.append(_register_native_config(client, root, state, env))
            except (WorkshopConfigRefused, RegistrationRefused, OSError, ValueError):
                results.append({"client": client, "state": "not_connected"})
    return results


_HOOK_RECEIPTS = "assistant-hooks.json"


def _read_hook_receipts(state):
    try:
        value = json.loads((Path(state) / _HOOK_RECEIPTS).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return {}
    return value if type(value) is dict else {}


def _write_hook_receipts(state, receipts):
    state = Path(state)
    state.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=".assistant-hooks-", dir=state)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(receipts, stream, indent=2, sort_keys=True)
        os.replace(name, state / _HOOK_RECEIPTS)
    finally:
        Path(name).unlink(missing_ok=True)


def _record_hook_write(state, client, plan, result):
    """What uninstall needs to put the file back exactly: the first write's prior bytes.
    A later write on top keeps only the path-matched removal (no stale restore)."""
    receipts = _read_hook_receipts(state)
    receipts[client] = ({"target": plan["target"], "before": plan["before_digest"],
                         "after": result.get("sha256"), "backup": result.get("backup")}
                        if client not in receipts else
                        {"target": plan["target"], "before": None, "after": None, "backup": None})
    _write_hook_receipts(state, receipts)


def disconnect_hooks_on_uninstall(environment=None) -> list:
    """Uninstall: take out exactly the end-of-turn entries this install wrote; nothing else."""
    from .workshop_config import remove_stop_hook, WorkshopConfigRefused
    from .client_mcp_installation import RegistrationRefused
    env = os.environ if environment is None else environment
    root, state = install_roots(env)
    receipts = _read_hook_receipts(state)
    results = []
    with _HOOK_REPAIR_LOCK:
        for client in _HOOK_FOLDERS:
            try:
                home, codex_home = _hook_homes(client, env)
                backup_dir = state / "private-client-backups"
                backup_dir.mkdir(parents=True, exist_ok=True)
                results.append(remove_stop_hook(client, home=home, install_root=root,
                                                receipt=receipts.get(client), backup_dir=backup_dir,
                                                codex_home=codex_home))
                receipts.pop(client, None)
            except (WorkshopConfigRefused, RegistrationRefused, OSError, ValueError):
                results.append({"vendor": client, "changed": False, "method": "refused"})
        try:
            results.append(_remove_opencode_plugin(receipts.get("opencode")))
            receipts.pop("opencode", None)
        except OSError:
            results.append({"vendor": "opencode", "changed": False, "method": "refused"})
        _write_hook_receipts(state, receipts)
    return results


def refresh_connected_hooks(*, environment=None) -> list:
    """Every update re-renders hooks the person already connected (this install's end-of-turn
    check is set), so an older console-interpreter spelling moves to the windowless one.
    Nothing is added for an assistant that was never connected; foreign entries stay as they are."""
    from .workshop_config import WorkshopConfigRefused
    env = os.environ if environment is None else environment
    results = []
    with _HOOK_REPAIR_LOCK:
        for client in _HOOK_FOLDERS:
            try:
                plan = preview_hooks(client, environment=env, migrate=False)
                if plan["stop_binding"] != "ours" or not plan["changed"]:
                    continue
                done = _repair_hooks(client, consent=True, plan_digest=plan["plan_digest"],
                                     environment=env, migrate=False)
                results.append({"client": client, "changed": done["changed"]})
            except (WorkshopConfigRefused, RegistrationRefused, OSError, ValueError):
                results.append({"client": client, "changed": False})
    return results


def main(argv=None) -> int:
    import sys
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ['preflight-connectors'] and len(args) in (1, 2):
        preflight_install_connectors(install_root=args[1] if len(args) == 2 else None)
        root, state = install_roots()
        try:
            # This package is the build Setup installs; its relay replaces only the exact legacy script.
            if refresh_legacy_supervisor(Path(args[1]) if len(args) == 2 else root, state,
                                         Path(__file__).with_name('mcp_supervisor.py')):
                print('Connector relay restored for this install.', flush=True)
        except (OSError, RegistrationRefused) as error:
            print('Connector warning: the connector relay was left as it is (%s)' % type(error).__name__, flush=True)
        return 0
    if args == ['migrate-connectors']:
        rows = migrate_install_connectors(consent=True)
        for row in rows:
            print('%s: %s' % (row['client'], row['state']))
        for row in refresh_connected_hooks():
            print('%s hooks: %s' % (row['client'], 'updated' if row['changed'] else 'left unchanged'))
        return int(any(row['state'] not in ('registered', 'skipped_unmanaged', 'ready_to_register', 'not_installed',
                                           'not_connected') for row in rows))
    if args != ["disconnect-hooks"]:
        print("usage: python -m nodelang.assistant_registration disconnect-hooks", file=sys.stderr)
        return 2
    for row in disconnect_hooks_on_uninstall():
        print("%s: %s" % (row["vendor"], row["method"]))
    try:
        from .managed_dependencies import remove_at_uninstall
        print("programs ArchHub brought: %s" % ("removed, with their PATH entries" if remove_at_uninstall() else
                                                "a program is still open, so some files stay in the runtimes folder"))
    except (ImportError, OSError) as failed:  # the uninstall goes on
        print("programs ArchHub brought: not removed (%s)" % type(failed).__name__)
    return 0


_EVENT_WORDS = {
    "on": "On",
    "off": "Off",
    "other_copy": "Set by another ArchHub copy; left unchanged until you Repair",
    "stale": "Points at a missing file; left unchanged until you Repair",
    "on_with_other_copy": "On, but another ArchHub copy's check is also set; Repair leaves only this install's",
    "on_with_stale": "On, but an old check pointing at a missing file is also set; Repair leaves only this install's",
}


def hook_readiness(client, *, environment=None):
    """Per event, in plain words, whether ArchHub's own hook is set for this assistant."""
    from .workshop_config import WorkshopConfigRefused, hook_event_states
    env = os.environ if environment is None else environment
    if client == "opencode":
        return {"available": False, "state": "per_session", "events": [],
                "reason": "Connects when you open a session"}
    if client not in _HOOK_FOLDERS:
        return {"available": False, "state": "unsupported", "events": [],
                "reason": "Not supported yet"}
    root, _ = install_roots(env)
    folder = _client_folder(client, env)
    if folder is None or not folder.is_dir():
        return {"available": False, "state": "not_installed", "events": [],
                "reason": "This assistant is not installed for this Windows user."}
    if not (root / "BUILD_METADATA.json").is_file():
        return {"available": False, "state": "install_required", "events": [],
                "reason": "Open the installed ArchHub to connect this assistant."}
    try:
        home, codex_home = _hook_homes(client, env)
        events = hook_event_states(client, home=home, install_root=root, codex_home=codex_home)
        plan = preview_hooks(client, environment=env)
    except (WorkshopConfigRefused, RegistrationRefused, OSError, ValueError):
        return {"available": False, "state": "install_incomplete", "events": [],
                "reason": "The assistant's settings could not be read. Repair the assistant installation first."}
    for row in events:
        row["said"] = "When a reply ends, ArchHub checks for open work: " + _EVENT_WORDS[row["state"]]
    state = ("migration_available" if plan["migration"] else
             "repair_available" if plan["changed"] or any(e["state"] != "on" for e in events) else "configured")
    report = {"available": True, "state": state,
              "events": events,
              "reason": "Settings are saved separately from checking that the assistant is using them."}
    if client == "codex":
        report["approval"] = "Approve in Codex"
    return report


if __name__ == "__main__":
    raise SystemExit(main())
