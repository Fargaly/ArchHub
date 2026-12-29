"""One definition per CLI; one registry entry adds a runtime (OpenDesign shape)."""
import logging
import os
from pathlib import Path
import time
from nodelang.agent_runtime_defs.claude import DEFINITION as CLAUDE
from nodelang.agent_runtime_defs.codex import DEFINITION as CODEX
from nodelang.agent_runtime_defs.gemini import DEFINITION as GEMINI
from nodelang.agent_runtime_defs.opencode import DEFINITION as OPENCODE

RUNTIMES = {definition["id"]: definition for definition in (CLAUDE, CODEX, GEMINI, OPENCODE)}
# Settings › Agents (Book Ch.9 / F32): one named row per agent app with live state.
# Labels match the Book; Antigravity is the F32 addition beside the Book five.
AGENT_APPS = (
    ('claude', 'Claude Code'),
    ('codex', 'Codex'),
    ('opencode', 'OpenCode'),
    ('gemini', 'Gemini CLI'),
    ('goose', 'BABOOM'),
    ('antigravity', 'Antigravity'),
)
_runtime_process_cache = {}
# Desktop hosts and services supply presence through declarations, not helpers.
_PROCESS_ROLES = {
    'claude': (('/windowsapps/', '/anthropicclaude/', '/claude/app/', '/claude.app/'), ()),
    'codex': (('/codex.app/', '/chatgpt.app/', '/windowsapps/openai.codex'), ('app-server', 'exec-server', 'mcp-server')),
    'gemini': ((), ('--acp', '--experimental-acp')),
    'opencode': (('/@opencode-aidesktop/', '/opencode.app/', '/opencode-desktop/',
                  '/opencode desktop/', '/programs/opencode/'), ('serve', 'web', 'acp')),
    'goose': (('/goose.app/', '/programs/goose/'), ('mcp', 'acp')),
    'antigravity': (('/antigravity/', '/antigravity.app/', '/antigravity ide/'), ()),
}
_COMMAND_VALUE_OPTIONS = {'-c', '--config', '-p', '--profile', '-C', '--cd',
                          '-m', '--model', '--enable', '--disable', '--local-provider',
                          '-s', '--sandbox', '-a', '--ask-for-approval', '--add-dir', '-i', '--image'}


def _open_app(process):
    """The agent whose own desktop app this process belongs to, else None."""
    stem, argv = Path(process.name()).stem.casefold(), process.cmdline()
    runtime = {'chatgpt': 'codex', 'opencode-desktop': 'opencode'}.get(stem, stem)
    executable = (argv[0] if argv else '').replace('\\', '/').casefold()
    return runtime if any(part in executable for part in _PROCESS_ROLES.get(runtime, ((), ()))[0]) else None


def _process_runtime(process, *, include_services=False):
    names = {Path(process.name()).stem.casefold()}
    argv = process.cmdline()
    executable = (argv[0] if argv else '').replace('\\', '/').casefold()
    arguments = argv[1:]
    if 'node' in names:
        for arg in argv[1:2]:
            parts = [part.casefold() for part in Path(arg).parts]
            if 'node_modules' in parts:
                package = parts[parts.index('node_modules') + 1:]
                for prefix, runtime in ((['@anthropic-ai','claude-code'],'claude'),
                                        (['@google','gemini-cli'],'gemini'), (['@openai','codex'],'codex'),
                                        (['opencode-ai'],'opencode')):
                    if package[:len(prefix)] == prefix:
                        names.add(runtime)
                        arguments = argv[2:]
    runtime = next((key for key, definition in RUNTIMES.items()
                 if names.intersection(definition['executables'])),
                next((key for key in ('goose','antigravity') if key in names), None))
    desktop_paths, services = _PROCESS_ROLES.get(runtime, ((), ()))
    if any(part in executable for part in desktop_paths):
        return None
    skip_value = False
    for argument in arguments:
        if skip_value:
            skip_value = False
            continue
        if argument == '--':
            break
        if (argument in services and not include_services) or argument == '--type' or argument.startswith('--type='):
            return None
        if not argument.startswith('-'):
            if argument in ('login', 'auth') and not include_services:
                return None  # the CLI's own sign-in window, not an agent that can work
            break  # Later positional words belong to the session/task.
        skip_value = argument in _COMMAND_VALUE_OPTIONS
    return runtime


def parent_map():
    """One snapshot of every process's parent pid. psutil rebuilds this whole table on every
    Process.parent() call on Windows (~30-100 ms each), so a lineage walk reads it once."""
    import psutil
    try:
        return psutil._psplatform.ppid_map()
    except (AttributeError, OSError) as exc:
        logging.getLogger(__name__).debug('Parent-pid snapshot unavailable; walking parents one by one: %s', exc)
        return None


def parent_of(process, parents):
    """process.parent() from one parent-pid snapshot, with psutil's own pid-reuse check."""
    import psutil
    if parents is None:
        return process.parent()
    ppid = parents.get(process.pid)
    if not ppid:
        return None
    try:
        parent = psutil.Process(ppid)
        return parent if parent.create_time() <= process.create_time() else None
    except psutil.Error as exc:
        logging.getLogger(__name__).debug('Parent %s of %s is gone: %s', ppid, process.pid, exc)
        return None


# Agent apps whose own processes run their agents' tools on this PC (desktop hosts included). A process below one of
# them acts for that agent; anything else is a plain local process. Agent-agnostic: one row adds an app.
AGENT_HOSTS = frozenset({'claude', 'codex', 'chatgpt', 'cursor', 'cursor-agent', 'opencode', 'antigravity',
                         'language_server', 'goose', 'gemini', 'qwen', 'copilot', 'code', 'windsurf', 'kiro',
                         'grok', 'grok bot'})


HOST_RUNTIMES = {'grok bot': 'grok', 'chatgpt': 'codex', 'language_server': 'antigravity', 'cursor-agent': 'cursor'}


def agent_host_process(peer, *, depth=12):
    """The nearest agent app above this process: {'host', 'runtime', 'pid', 'created_at'}, or None.

    One parent snapshot; pid reuse checked. A declaration keeps it as its native process, so a session whose
    tool calls are one-shot processes (Grok Bot's local runner) stays joined while its app runs."""
    import psutil
    try:
        process = psutil.Process(peer.pid)
        if abs(process.create_time() - peer.created_at) > 0.00001:
            return None
        parents = parent_map()
        for _ in range(depth):
            name = Path(process.name()).stem.casefold()
            if name in AGENT_HOSTS:
                return {'host': name, 'runtime': HOST_RUNTIMES.get(name, name), 'pid': process.pid,
                        'created_at': process.create_time()}
            process = parent_of(process, parents)
            if process is None:
                return None
    except (psutil.Error, OSError) as exc:
        logging.getLogger(__name__).debug('Agent host lineage unavailable: %s', exc)
    return None


def agent_host_ancestor(peer, *, depth=12):
    """The nearest agent app's name above this process, or None."""
    host = agent_host_process(peer, depth=depth)
    return host['host'] if host else None


def observed_runtime_process(peer, *, strict=False, parents=None):
    """Actual runtime ancestor and its generation, never a cached display claim."""
    try:
        import psutil
    except ImportError as exc:
        if strict:
            raise
        logging.getLogger(__name__).debug('Optional runtime label observer unavailable: %s', exc)
        return None
    try:
        process = psutil.Process(peer.pid)
        if abs(process.create_time() - peer.created_at) > 0.00001:
            return None
        parents = parent_map() if parents is None else parents
        for _ in range(8):
            # Declarations bind their nearest runtime, including an attached agent server.
            runtime = _process_runtime(process, include_services=True)
            if runtime:
                # npm's native CLI child and its Node launcher are one runtime.
                try:
                    parent = parent_of(process, parents)
                    if parent is not None and Path(parent.name()).stem.casefold() == 'node' and _process_runtime(parent, include_services=True) == runtime:
                        process = parent
                except (psutil.Error, OSError) as exc:
                    logging.getLogger(__name__).debug('Optional runtime launcher metadata unavailable: %s', exc)
                return {'runtime':runtime, 'pid':process.pid, 'created_at':process.create_time()}
            process = parent_of(process, parents)
            if process is None:
                return None
    except (psutil.Error, OSError, ValueError) as exc:
        if strict and not isinstance(exc, psutil.NoSuchProcess):
            raise
        logging.getLogger(__name__).debug('Runtime label observation unavailable for peer %s: %s', peer.pid, exc)
    return None


def _runtime_process_table():
    import psutil
    if os.name == 'nt':
        from .host_brokers import _windows_process_table
        return _windows_process_table()
    return {process.pid:process.info for process in psutil.process_iter(['name','ppid'])}


# Windows gives a used id to another program at times: all names are read again after this many seconds.
PROCESS_NODE = {'id': 'agents.processes', 'params': {'full_list_seconds': 60.0}}
_AGENT_EXECUTABLES = {name for definition in RUNTIMES.values() for name in definition['executables']} | {
    'node', 'goose', 'antigravity', 'chatgpt', 'opencode-desktop'}
_kept_processes = (float('-inf'), {})   # (when all were read, {pid: {name, ppid}})


def _processes():
    """Every running process, read whole only when an agent's program may have started.

    The whole list costs 85 ms with the 1,000 programs on the founder's PC, every 5 seconds; the ids alone cost 2 ms.
    A program that is no agent's is kept with its name only: nothing asks for its parent.
    """
    import psutil
    global _kept_processes
    read_at, kept = _kept_processes
    if time.monotonic() - read_at < PROCESS_NODE['params']['full_list_seconds']:
        running = set(psutil.pids())
        table = {pid: row for pid, row in kept.items() if pid in running}
        for pid in running - kept.keys():
            try:
                name = psutil.Process(pid).name().casefold()
            except psutil.NoSuchProcess:
                continue   # it ended meanwhile
            except (psutil.Error, OSError):
                break      # its name is refused: the whole list knows it
            if Path(name).stem in _AGENT_EXECUTABLES:
                break
            table[pid] = {'name': name, 'ppid': None}
        else:
            _kept_processes = (read_at, table)
            return table
    table = _runtime_process_table()
    _kept_processes = (time.monotonic(), table)
    return table


def discover_runtime_processes():
    """One snapshot; fresh generations guard cached metadata, never PID alone."""
    if 'ARCHHUB_TEST_STATE_DIR' in os.environ:
        return {'processes': [], 'complete': True}
    import psutil
    global _runtime_process_cache
    deadline = time.monotonic() + .3
    table = _processes()
    processes = {}
    cache = {}
    candidates = {}
    apps = set()  # agents whose desktop app is open: running, with no terminal session of its own
    complete = True
    username = psutil.Process().username()
    for index, (pid, info) in enumerate(table.items()):
        if index >= 8192 or time.monotonic() >= deadline:
            complete = False
            break
        if Path(info.get('name') or '').stem.casefold() not in _AGENT_EXECUTABLES:
            continue
        try:
            process = psutil.Process(pid)
            created = process.create_time()
            key = (pid, created, info['name'], info['ppid'])
            if key in _runtime_process_cache:
                runtime, app = _runtime_process_cache[key]
            else:
                own = process.username() == username
                runtime = _process_runtime(process) if own else None
                app = _open_app(process) if own else None
                if psutil.Process(pid).create_time() != created:
                    complete = False
                    continue
            cache[key] = runtime, app
            if app:
                apps.add(app)
            if runtime:
                candidates[pid] = {'runtime':runtime, 'pid':pid, 'created_at':created}
        except psutil.NoSuchProcess:
            continue  # Normal process exit during an observation.
        except (psutil.Error, OSError, ValueError):
            complete = False
    # Resolve parents only from this snapshot and the memoized classifications.
    for pid, observed in candidates.items():
        parent = candidates.get(table[pid]['ppid'])
        if (parent and parent['runtime'] == observed['runtime']
                and Path(table[parent['pid']]['name']).stem.casefold() == 'node'
                and parent['created_at'] <= observed['created_at']):
            observed = parent
        processes[(observed['runtime'], observed['pid'], observed['created_at'])] = observed
    _runtime_process_cache = cache
    return {'processes':list(processes.values()), **({'apps':sorted(apps)} if apps else {}), 'complete':complete, 'observed_at':time.time()}


def _observed_runtime(peer):
    observed = observed_runtime_process(peer)
    return observed["runtime"] if observed else None


def mailbox_label(peer, context):
    """Display only: registry host plus observed project/session, never authority."""
    from hashlib import sha256
    from .agent_declarations import SESSION_KEYS
    runtime = SESSION_KEYS.get(
        next(iter(context), "")) or _observed_runtime(peer)
    connector = str(context.get("archhub/sessionID") or "").split(":", 2)
    if len(connector) == 3 and connector[0] == "mcp":
        runtime = connector[1]
    host = RUNTIMES.get(runtime, {}).get("label", {"goose":"Goose", "antigravity":"Antigravity",
        "antigravity-ide":"Antigravity", "cursor":"Cursor", "copilot":"VS Code Copilot",
        "vscode-copilot":"VS Code Copilot", "grok":"Grok Bot", "grok-bot":"Grok Bot"}.get(runtime, "Agent"))
    if isinstance(runtime, str) and runtime.startswith("mcp-"):
        host = runtime
    project = (Path(peer.cwd).name if peer.cwd else "Session")
    project = project.replace("\n", " ").replace("\r", " ").replace("[", "(").replace("]", ")")
    project = project.encode("utf-8")[:48].decode("utf-8", errors="ignore")
    # No protocol supplies a conversation title. This is a generated session
    # label; absent host metadata, project addressing can be ambiguous.
    title = ("session-" + sha256(next(iter(context.values())).encode("utf-8")).hexdigest()[:12]
        if context else "project")
    return "%s / %s / %s" % (host, project, title), runtime or "mcp"
