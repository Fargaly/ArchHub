"""One command catalogue; adapters keep execution and parameters with their owners."""
from __future__ import annotations

import json
import logging
import re
from functools import lru_cache

_LOG = logging.getLogger(__name__)


CONTEXTS = ('node', 'embed', 'wire', 'group', 'session', 'project', 'run', 'step', 'library-card',
            'library-category', 'agent', 'settings-row', 'rail-item', 'header', 'docs-article',
            'automation', 'canvas', 'socket', 'selection', 'message', 'tray',
            'navigation', 'palette', 'host', 'workshop', 'home', 'library', 'settings', 'docs')

# Missing classifications fail closed: an unclassified tool is never read-only.
READ_TOOLS = frozenset(('read', 'task.list', 'hosts.status', 'hosts_state', 'release.status',
    'canvas.list_open', 'canvas.open', 'canvas.read', 'library.search', 'native.hook_stop',
    'revit_ping', 'revit_info', 'acad_ping', 'acad_info', 'max_ping', 'max_info',
    'blender_ping', 'rhino_ping', 'office_read', 'outlook_inbox', 'notion_search', 'dropbox_list',
    'revit_search', 'autocad_search', 'mcp_tools',
    'file.read', 'web.search', 'web.fetch', 'memory.search', 'memory.list', 'read_image', 'watch_video',
    'meeting.minutes', 'browse_read', 'desktop_read', 'skill_teach'))


def describe_agent_tools(tools):
    """The registered callables are bindings, not a second hand-maintained tool catalogue."""
    from .host_brokers import BROKER_ACTIONS
    from .native_host_tools import HOST_TOOLS, FOLDED_PROGRAMS
    specs = {row['id']: row for row in BROKER_ACTIONS}
    hosts = {row['id']: row for row in HOST_TOOLS}
    folded_runs = {p + '_run' for p in FOLDED_PROGRAMS}
    rows = []
    for index, tool in enumerate(tools):
        spec = specs.get(tool.name, {})
        is_folded_run = tool.name in folded_runs
        read_only = False if is_folded_run else (tool.name in READ_TOOLS or spec.get('kind') == 'read')
        context = ('host' if is_folded_run
                   else 'node' if tool.name.startswith('canvas.') else 'library-card' if tool.name == 'library.search'
                   else 'session' if tool.name.startswith('task.') else 'host' if tool.name in hosts or tool.name == 'hosts.status'
                   else 'agent' if tool.name.startswith('native.') else 'project' if tool.name.startswith('social.') else 'workshop')
        effect = True if is_folded_run else (not read_only and (context == 'host' or tool.name in ('canvas.run', 'social.work_execute')))
        approve = True if is_folded_run else effect
        operation = 'search' if tool.name in ('library.search', 'notion_search') else 'read' if read_only else 'delete' if tool.name in ('canvas.remove', 'task.archive') else 'write'
        rows.append({'id': 'agent.' + tool.name, 'label': (tool.description or tool.name).split('\n')[0],
            'group': 'host' if context == 'host' else 'ai' if context == 'agent' else 'office',
            'contexts': [context, *(['run', 'step', 'automation'] if tool.name == 'canvas.run' else [])],
            'action': {'tool': tool.name, **({'node': hosts[tool.name]['id'], 'engine': hosts[tool.name]['engine']} if tool.name in hosts else {})},
            'agent_callable': True,
            'read_only': read_only, 'effect': effect, 'approve': approve, 'operation': operation,
            'enabled_when': {}, 'order': index})
    return rows


def _catalogue_key():
    """The bytes of these sources decide the catalogue; any change rebuilds it. Content, not mtimes: an update
    rewrites every file's time but an identical file keeps its key. The rows come only from tool names, our
    docstrings and our tables (describe_agent_tools), so the MCP version is not an input: the build Python saw
    mcp 1.27.0 while the installed .venv has 1.30.0, and keying on it made the baked copy unusable (build 7)."""
    from hashlib import sha256
    from pathlib import Path
    digest = sha256()
    for path in sorted(Path(__file__).parent.glob('*.py')):
        digest.update(path.name.encode() + b'|' + path.read_bytes())
    return digest.hexdigest()


# The release build bakes the catalogue next to this module (bake_catalogue), so even the first start after an
# update reads it; the per-profile copy in <state>/cache covers source checkouts. Both are disposable acceleration.
PACKAGED_CATALOGUE = 'agent-commands.json'


def _build_rows():
    from .native_agent_mcp import build_server
    server = build_server(_registry_catalogue=True)
    return describe_agent_tools(server._tool_manager.list_tools())


def _write(path, key, rows):
    """Atomic: a unique temporary beside the target, renamed over it; a failed write leaves no temporary behind."""
    import os
    import tempfile
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix='.agent-commands-', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(handle, 'w', encoding='utf-8') as stream:
            json.dump({'key': key, 'rows': rows}, stream)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def bake_catalogue():
    """Release build step: write the catalogue beside this module for the installed app."""
    from pathlib import Path
    _write(Path(__file__).parent / PACKAGED_CATALOGUE, _catalogue_key(), _build_rows())


@lru_cache(maxsize=1)
def agent_commands():
    """Building the catalogue imports the MCP package (3-7 s cold), so a held copy with the current key is read instead."""
    from pathlib import Path
    from .user_paths import state_directory
    key, profile = _catalogue_key(), state_directory() / 'cache' / PACKAGED_CATALOGUE
    for cache in (Path(__file__).parent / PACKAGED_CATALOGUE, profile):
        try:
            held = json.loads(cache.read_text(encoding='utf-8'))
            if held['key'] == key:
                return held['rows']
        except (OSError, ValueError, KeyError, TypeError) as unusable:
            _LOG.debug('Agent command catalogue %s not used: %s', cache, unusable)
    rows = _build_rows()
    try:
        _write(profile, key, rows)
    except OSError as unwritten:  # acceleration only: the next start builds it again
        _LOG.info('Agent command catalogue cache not written: %s', unwritten)
    return rows


def commands_for_context(context, selection=None):
    selection = selection or {}
    if context not in CONTEXTS:
        raise ValueError('Unknown command context: ' + str(context))
    rows = []
    for command in (*STUDIO_COMMANDS, *agent_commands()):
        if context not in command['contexts'] or selection.get('readOnly') and not command['read_only']:
            continue
        rule = command['enabled_when']
        disabled = rule.get('fact') and selection.get(rule['fact']) is False
        rows.append({**command, 'enabled': not disabled,
                     'disabled_reason': rule.get('reason', '') if disabled else ''})
    return sorted(rows, key=lambda row: row['order'])


def studio_payload():
    """What the window's menus and Ctrl K show: they list only commands a screen acts on, and no screen acts on an
    agent tool. The agents' rows import the MCP package (25 s on his PC after an update), so opening never waits for them."""
    from .library_engines import LIBRARY_PRESENTATION
    return {'ok': True, 'contexts': list(CONTEXTS),
            'palette_order': ['Agents', 'Workflows', 'Hosts', 'Settings', 'Chats', 'Pages', 'Add node'],
            'groups': list(dict.fromkeys(category for category, _rows in LIBRARY_PRESENTATION)),
            'commands': list(STUDIO_COMMANDS)}


def payload():
    held = studio_payload()
    return {**held, 'commands': [*held['commands'], *agent_commands()]}


def apply_agent_registry(server, *, read_only=False):
    """Offer and dispatch only admitted bindings, ordered search/read/write/delete."""
    from mcp.types import ToolAnnotations
    tools = server._tool_manager._tools
    rows = describe_agent_tools(list(tools.values()))
    order = {'search': 0, 'read': 1, 'write': 2, 'delete': 3}
    selected = sorted((row for row in rows if not read_only or row['read_only']),
                      key=lambda row: (order[row['operation']], row['order']))
    kept = {}
    for row in selected:
        tool = tools[row['action']['tool']]
        tool.annotations = ToolAnnotations(title=row['label'], readOnlyHint=row['read_only'],
            destructiveHint=not row['read_only'])
        kept[tool.name] = tool
    server._tool_manager._tools = kept
    _guard_agent_effects(server, {row['action']['tool']: row for row in selected})


# Work inside the open Revit model needs no approval (founder 2026-12-22 and 2026-12-23). A script stays inside the
# model unless it names one of these: files, other programs, the network, reflection, saving, exporting, printing,
# opening or closing models, the central model, the shared parameter file, or a dialog that waits for him.
# Bringing a file into the open model (a family, an image, a link) changes only that model: it is model work.
_REVIT_OUTSIDE = re.compile(
    r"\b(?:File|Directory|FileInfo|DirectoryInfo|DriveInfo|FileStream|Stream(?:Reader|Writer)|Process|ProcessStartInfo|"
    r"Http\w*|Web(?:Client|Request|Socket)|\w*Socket|TcpClient|UdpClient|SmtpClient|Registry\w*|Environment|Marshal|"
    r"Activator|AppDomain|Assembly|Reflection|(?:Method|Property|Field)Info|GetMethods?|GetConstructors?|GetMembers?|"
    r"InvokeMember|dynamic|unsafe|extern|DllImport|Thread|ThreadPool|Task|Timer|"
    r"PostCommand|PostRequestFor\w*|\w*Export\w*|Print\w*|SubmitPrint|\w*Central\w*|\w*Relinquish\w*|\w*Transmission\w*|"
    r"Enable\w*Worksharing|ReloadLatest|CreateNewLocal|Open(?:DocumentFile|AndActivateDocument)|New\w*Document|LoadAddIns?|"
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
# Programs whose approved call may run again when the agent repeats it. Anything else is answered, never repeated.
_MAY_REPEAT = frozenset(('revit', 'acad', 'max', 'rhino', 'blender', 'excel', 'pdf'))
# Refused before the first act, so the approved call may still run. Any other failure may have done part of the work.
_NOT_STARTED = re.compile(r'You are using this PC; Desktop acts only after')
_LEAVES_PC = re.compile(r'Http|Web(?:Client|Request|Socket)|Socket|Tcp|Smtp|Mail|Outlook|Process|urllib|requests', re.I)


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


# A Revit script that takes elements away names one of these; a list's or a text's Remove is none of them.
# Disassemble drops an assembly; resolving a failure may delete elements as its default fix.
# The last lines: calls that drop stored data, a parameter, elements or a revision under another word.
_REVIT_ERASES = re.compile(r'\b(?:Delete|Purge|Ungroup)\w*|\w+Purge\w*|\bDisassemble\b|\bResolveFailures?\b'
                           r'|\bDemolish\w*|\bPHASE_DEMOLISHED\b'
                           r'|\bEraseSchemaAndAllEntities\b|\bRemoveParameter\b|\bCombineWith(?:Next|Previous)\b'
                           r'|\bRemove(?:Area|Path)ReinforcementSystem\b')
# Common names: they count only in a script that names the rebar container.
_REVIT_REBAR_ERASES = re.compile(r'\b(?:RemoveItem|ClearItems)\b')
_REVIT_DEMOLISH_BY_NAME = re.compile(r'LookupParameter\s*\(\s*@?\$?"[^"]*demolish', re.I)
# A parameter read from a text is not seen here; a category or another enum read from a text is no concern.
_REVIT_PARSED_PARAMETER = re.compile(r'\bEnum\s*\.\s*(?:Try)?Parse\s*(?:<\s*BuiltInParameter\b'
                                     r'|\(\s*typeof\s*\(\s*BuiltInParameter\b)|\bout\s+BuiltInParameter\b')
# The project parameters' map, held in a variable: taking from it removes their values from every element.
_REVIT_BINDING_MAP = re.compile(r'\b(\w+)\s*=\s*(?:\w+\s*\.\s*)*ParameterBindings\b|\bBindingMap\s+(\w+)')


def _script_read(code) -> str:
    """The words of a Revit script that can run: comments and plain texts left out, @Name read as Name."""
    from .clean_revit_adapter import _CS_NESTED_TEXT, _CS_TOKEN
    code = re.sub('\r\n?|[\x85\u2028\u2029]', '\n', str(code or ''))
    if not _CS_NESTED_TEXT.search(code) and not any(map(_ends_inside, _CS_TOKEN.finditer(code))):
        code = _CS_TOKEN.sub(_only_what_runs, code)  # else where a text ends is unclear, so every word counts
    return re.sub(r'@(?=\w)', '', code)


# A real \uXXXX or \UXXXXXXXX escape, which can spell a name. A doubled backslash is only a backslash.
_REVIT_ESCAPE = re.compile(r'(?<!\\)(?:\\\\)*\\(?:u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8})')


def _escapes_a_letter(code) -> bool:
    """An escape anywhere but inside a verbatim @"" text, where it is only the characters as typed."""
    from .clean_revit_adapter import _CS_TOKEN
    return bool(_REVIT_ESCAPE.search(_CS_TOKEN.sub(lambda token: ' ' if token[0].startswith('@"') else token[0], code)))


def may_erase_in_revit(code) -> bool:
    """This Revit script can delete from the model, or how it reads is not clear."""
    raw, read = str(code or ''), _script_read(code)
    if (_escapes_a_letter(raw) or _REVIT_ERASES.search(read) or _REVIT_PARSED_PARAMETER.search(read)
            or _REVIT_DEMOLISH_BY_NAME.search(raw)
            or re.search(r'\bRebarContainer\b', read) and _REVIT_REBAR_ERASES.search(read)):
        return True
    declared = re.findall(r'\bBuiltInParameter\s+(\w+)\s*[;=]', read)
    if declared and re.search(r'\bEnum\s*\.\s*TryParse\b[^;]*\bout\s+(?:%s)\b' % '|'.join(declared), read):
        return True
    maps = ['ParameterBindings', *(name for found in _REVIT_BINDING_MAP.findall(read) for name in found if name)]
    return any(re.search(r'\b%s\s*\.\s*(?:Remove|Erase|Clear)\b' % name, read) for name in maps)


# Loading or linking a file from a server sends his Windows sign-in there.
_REVIT_LOADS = re.compile(r'(?:\bLoadFamily\w*|\bLoadFrom|\.\s*(?:Import|Link)|\bRevitLinkType\s*\.\s*Create\w*'
                          r'|\bImageType\s*\.\s*Create|\bOpenDocumentFile|\bReloadFrom|\bBasicFileInfo\s*\.\s*Extract'
                          r'|\bPointCloudType\s*\.\s*Create)\s*\(')
_SERVER_IN_PLAIN = re.compile(r'\$?"(?:\\\\\\\\(?!\.|\?\\\\[A-Za-z]:)[^"\\]|//[\w{]|(?i:file:)//[^/"])')
_SERVER_IN_VERBATIM = re.compile(r'(?:@\$?|\$@|\$*"")"(?:\\\\(?!\.|\?\\[A-Za-z]:)[^"\\]|//[\w{]|(?i:file:)//[^/"])')


def loads_from_a_server(code) -> bool:
    """This Revit script loads or links a file from a server address it types. A path put together from pieces that
    do not show the address is not seen, and a server address that is only a value or a note does not count."""
    from .clean_revit_adapter import _CS_TOKEN
    served = set()

    def skeleton(token):
        if token['note']:
            return ' '
        if not (_SERVER_IN_PLAIN.match(token[0]) or _SERVER_IN_VERBATIM.match(token[0])):
            return '""'
        served.add('SERVER%d_' % len(served))
        return 'SERVER%d_' % (len(served) - 1)

    read = _CS_TOKEN.sub(skeleton, str(code or ''))
    if not served:
        return False
    given, used = [], {}  # for each statement that names something: the names it gives, and which statements use a name
    for statement in read.split(';'):
        names = set(re.findall(r'(\w+)\s*=(?![=>])', statement))
        names.update(re.findall(r'\bforeach\s*\(\s*[\w<>\[\]]+\s+(\w+)\s+in\b', statement))
        names.update(re.findall(r'(\w+)\s*\.\s*Add\w*\s*\(', statement))
        if names:
            for word in set(re.findall(r'\w+', statement)):
                used.setdefault(word, []).append(len(given))
            given.append(names)
    carries, follow, read_once = set(served), list(served), set()  # the addresses, and every name that was given one
    while follow:
        for statement in used.pop(follow.pop(), ()):
            if statement not in read_once:
                read_once.add(statement)
                follow.extend(given[statement] - carries)
                carries |= given[statement]

    def holds(text):
        return not carries.isdisjoint(re.findall(r'\w+', text))

    for load in _REVIT_LOADS.finditer(read):
        depth, end = 1, load.end()
        while end < len(read) and depth:
            depth += {'(': 1, ')': -1}.get(read[end], 0)
            end += 1
        if holds(read[load.end():end]):
            return True
    return False


def stays_in_revit_model(code) -> bool:
    """This Revit script reads or changes only the open model: nothing outside it is named."""
    import unicodedata
    code = str(code or '')
    if not code.strip() or any(unicodedata.category(c) == 'Cf' for c in code):
        return False
    code = _REVIT_HARMLESS.sub('Harmless', _script_read(code))
    if _REVIT_OUTSIDE.search(code):
        return False
    if (re.search(r'\b(?:GetType|typeof)\s*\(', code)
            and re.search(r'\bGet(?:Propert(?:y|ies)|Events?|Runtime\w*)\s*\(', code)
            or re.search(r'\bGetType\s*\(', code) and re.search(r'\bGetFields?\s*\(', code)):
        return False  # reflection: what runs is not seen
    names = re.findall(r'\busing\s+(?:static\s+)?(?:\w+\s*=\s*)?([A-Za-z_][\w.\s]*?)\s*;', code)
    names += re.findall(r'(?<![\w.])((?:System|Microsoft|Windows|Autodesk|RevitMCPCore|Newtonsoft)(?:\s*\.\s*\w+)+)', code)
    names += re.findall(r'\bnew\s+([A-Za-z_]\w*(?:\s*\.\s*\w+)+)\s*[({\[<]', code)  # another add-in's class by its full name
    return all(_REVIT_INSIDE_NAMES.fullmatch(re.sub(r'\s+', '', found)) for found in names)


def _result_file(identity):
    from .user_paths import state_directory
    return state_directory() / 'cache' / 'approved-results' / (re.sub(r'\W', '-', identity) + '.json')


def _keep_result(answer):
    """The full answer of the call he just approved, for every agent that asked for it."""
    from .hook_decision import _CLAIMED_ASK
    claimed = _CLAIMED_ASK.get()
    if claimed:
        _write(_result_file(claimed['row']['id']), claimed['row']['id'], {'answer': answer, 'given': []})


@lru_cache(maxsize=1)
def _this_caller():
    """This agent's own connector process: each agent gets the approved answer once."""
    from uuid import uuid4
    return uuid4().hex


def _answered(digest, may_run, repeats):
    """What he decided about exactly this call: (answer, None) is the approved run's own answer, (None, file) means
    run it again, (None, None) means ask him. Each agent gets the answer once before anything runs again."""
    import os
    import time
    from .hook_decision import APPROVAL_NODE, _ask_path, _read_holds
    ask = None, None
    rows = [row for row in _read_holds(_ask_path(os.environ))['holds'].values() if row.get('input_digest') == digest]
    if not rows:
        return ask
    row = max(rows, key=lambda one: one.get('at') or 0)
    status, identity = row.get('status'), row['id']
    decided = row.get('releasing_at') or row.get('at') or 0
    now, day = time.time(), APPROVAL_NODE['params']['expire_seconds']
    if status not in ('releasing', 'approved', 'failed'):
        return ask
    path = _result_file(identity)
    try:
        held = json.loads(path.read_text(encoding='utf-8'))['rows']
        given, answer, fetched = held['given'], held['answer'], held.get('fetched')
    except (OSError, ValueError, KeyError, TypeError):  # not kept: only the short answer in his list is left
        given, fetched = [], None
        if status == 'approved':
            answer = {'ok': True, 'result': row.get('result')}
        elif status == 'failed':
            answer = {'ok': False, 'error': row.get('error') or 'The run stopped with no message.'}
        elif now - decided < 660:  # the longest a program may take to start
            return {'ok': True, 'status': 'Running', 'approvalId': identity,
                    'message': 'He approved it and it is running now. Call it again for its result.'}, None
        else:
            answer = {'ok': False, 'status': 'Unconfirmed', 'unconfirmed': True, 'approvalId': identity,
                      'error': 'He approved it, but ArchHub closed before the run ended.'}
    if now - (fetched or decided) > (day if fetched else 7 * day):  # a day from its first reading; unread, a week
        return ask
    answer = answer if isinstance(answer, dict) else {'ok': True, 'result': answer}
    failed = answer.get('ok') is False or answer.get('status') in ('error', 'Unconfirmed') or bool(answer.get('unconfirmed'))
    if (may_run and failed and not answer.get('unconfirmed')  # approved, but a busy program never began it: it runs now
            and (answer.get('execution_state') == 'not_started' or _NOT_STARTED.search(str(answer.get('error'))))):
        return None, path
    again = may_run and repeats
    if _this_caller() in given:
        if again:
            return None, path
        if failed:
            return ask
    else:
        _write(path, identity, {'answer': answer, 'given': [*given, _this_caller()], 'fetched': fetched or now})
    note = ('Part of it may be done, or it may still be running: read the real state first. ' if failed else '') + (
        'Call it again to run it again.' if again else
        'Calling it again asks him again.' if failed else 'It was done once and is not repeated.')
    return {**answer, 'approvedRunAt': time.strftime('%Y-%m-%d %H:%M', time.localtime(decided)),
            'approvedRunNote': 'This is the answer of the run he approved at that time. ' + note}, None


def _run_mode_scope(name, params, context):
    """(event, scope) of this agent's call: the run mode of its session, else its project, else Everywhere, read by
    the one resolver the hook uses. None when it cannot be read: the call then asks as before."""
    import os
    import sqlite3
    from .hook_decision import _call_path, approval_scope, normalize, session_document
    from .native_agent_mcp import _caller_context, _default_context
    try:
        caller = _default_context() if context is None else _caller_context(context)
        event = normalize({'tool_name': name, 'tool_input': params,
                           'session_id': next(iter(caller.values()), '')}, 'archhub')
        return event, approval_scope(session_document(event)[0], os.environ, _call_path(event))
    except (OSError, ValueError, sqlite3.Error) as unreadable:
        _LOG.warning('Run mode not read for %s: %s', name, unreadable)
        return None


def _guard_agent_effects(server, commands):
    """Hold exact arguments in the existing Approve owner before calling the original tool."""
    from .native_host_tools import HOST_TOOLS, _allow_effect, _valid_argument_type
    from mcp.server.fastmcp.exceptions import ToolError
    specs = {row['id']: row for row in HOST_TOOLS}
    manager = server._tool_manager
    original = manager.call_tool

    async def call_tool(name, arguments, context=None, convert_result=False):
        command = commands.get(name)
        spec = specs.get(name)
        # R192: a write verb reached through <program>_run is held exactly as its own tool was.
        folded = (specs.get(arguments.get('tool')) if name in commands and name.endswith('_run')
                  and isinstance(arguments, dict) and isinstance(arguments.get('tool'), str) else None)
        if folded is not None and folded.get('kind') == 'read':
            folded = None
        if folded is None and (name not in manager._tools or not command or not command['effect'] or not spec):
            return await original(name, arguments, context=context, convert_result=convert_result)
        try:
            tool = manager.get_tool(name)
            if folded is not None:
                given = arguments.get('arguments') or {}
                if (not isinstance(given, dict) or set(given) - set(folded['types'])
                        or any(not _valid_argument_type(given[k], folded['types'][k]) for k in given if k in folded['types'])):
                    return await original(name, arguments, context=context, convert_result=convert_result)
                name, spec, params = folded['id'], folded, {**folded['params'], **given}
            else:
                params = tool.fn_metadata.arg_model.model_validate(arguments).model_dump()
            from .hook_decision import decide, draft_only
            if draft_only(name):
                # A draft in his own mailbox never asks (founder); the one decision still applies Plan only and any
                # per-tool Off/Ask he set, and a draft that sends or targets anything public still waits.
                verdict = decide({'tool_name': name, 'tool_input': {'connector': 'archhub.commands', 'arguments': params}})
                if verdict['verdict'] in ('allow', 'organize'):
                    return await original(name, arguments, context=context, convert_result=convert_result)
                if verdict['verdict'] == 'refuse':
                    raise ToolError('Refused: ' + '; '.join(verdict['notes'] or verdict['rules']))
                if verdict.get('hold'):  # the decision already holds it on one Approve card: no second card
                    answer = {'ok': True, 'status': 'Waiting for approval', 'approvalId': verdict['hold']}
                    return tool.fn_metadata.convert_result(answer) if convert_result else answer
                if verdict['verdict'] == 'ask':  # it asks but made no card (an agent ArchHub started for chat): not run
                    raise ToolError('Refused: ' + '; '.join(verdict['notes'] or verdict['rules']))
            host = spec.get('effect_host') or spec['engine'].split('.')[0]
            if spec.get('op') == 'host.launch':  # a launch is admitted under the host it opens
                from .host_brokers import launch_effect_host
                host = launch_effect_host(params.get('app'))
                if not host:  # fail closed: an unmapped launch target is never admitted
                    raise ToolError('Refused: no host_effects key admits launching %r' % params.get('app'))
            from .host_brokers import HOST_EFFECT_PROGRAMS
            from .hook_decision import host_switch, read_permissions, tool_allowed
            if host in HOST_EFFECT_PROGRAMS and host_switch(host) is False:  # Off beats every Allowed rule: no card, no run
                raise ToolError('Refused: Local host effect permission is disabled for %s (switched off in Settings > Agents > Programs).' % host)
            permissions = read_permissions()
            from hashlib import sha256
            import os
            import time
            event = {'tool': name, 'input': {'connector': 'archhub.commands', 'arguments': params},
                     'vendor': 'archhub', 'session': 'commands'}
            digest = sha256(json.dumps(event, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            def run_now(kept=None, allowed=False):
                """kept: this approved call's saved answer; the new run's answer takes its place."""
                from .hook_decision import _RELEASING
                from .native_host_tools import SETTING_ALLOWS

                def keep(answer):
                    if kept:
                        _write(kept, kept.stem, {'answer': answer, 'given': [_this_caller()], 'fetched': time.time()})
                keep({'ok': False, 'unconfirmed': True, 'error': 'It was started again and has not answered.'})
                tokens = _RELEASING.set(True), SETTING_ALLOWS.set(allowed)
                try:
                    answer = invoke_approved(name, params)
                except Exception as error:
                    keep({'ok': False, 'error': str(error)})
                    raise
                finally:
                    SETTING_ALLOWS.reset(tokens[1])
                    _RELEASING.reset(tokens[0])
                try:
                    keep(answer)
                except (OSError, TypeError, ValueError) as unwritten:  # the call has run
                    _LOG.warning('Approved answer not kept: %s', unwritten)
                return tool.fn_metadata.convert_result(answer) if convert_result else answer

            if permissions['runMode'] != 'Plan only' and tool_allowed((name, name.split('__')[-1], host, HOST_EFFECT_PROGRAMS.get(host, '')), permissions):
                # Founder 2026-12-01: he set this command or its program to Allowed in Settings > Hooks; that is his
                # decision, so it runs now with no card (host writes included).
                # The same release an Approve runs (invoke_approved), in this thread, so the host switch sees his choice.
                answer, again = _answered(digest, True, True)
                if answer is None:  # else he approved this call before he allowed the tool: its answer comes first
                    return run_now(again, allowed=True)
                return tool.fn_metadata.convert_result(answer) if convert_result else answer
            if host in HOST_EFFECT_PROGRAMS:  # every program's effects and launches pass its own host_effects switch
                _allow_effect(host)
            from .hook_decision import _remember, _strictest
            if name == 'revit_execute_csharp':  # refused before a card: an Approve could never run it
                from .clean_revit_adapter import CentralSyncRefused, syncs_central
                if syncs_central(params.get('code')):
                    raise CentralSyncRefused('A script may not sync to central. Remove the sync; to sync, use '
                                             'revit_sync_central.')
            if folded is not None and not params.get('grant'):  # refused before a card: its approved run gets no grant
                raise ToolError('%s cannot run here yet. Make this change as a script with %s.' % (
                    name, 'revit_execute_csharp' if host == 'revit' else 'acad_execute_csharp'))
            chosen = _strictest(permissions, {name.casefold(), host, HOST_EFFECT_PROGRAMS.get(host, '').casefold()})
            may_run = permissions['runMode'] != 'Plan only' and chosen not in ('Off', 'Ask')
            # Founder 2026-12-24: "stop the approvals and make Run without asking work": these commands follow the
            # effective run mode too. Only what mode_verdict still asks there makes a card below.
            resolved = _run_mode_scope(name, params, context)
            if resolved and resolved[1]['mode'] == 'Run without asking':
                from .hook_decision import mode_verdict
                verdict = mode_verdict(resolved[0], 'write', permissions, os.environ, resolved[1])
                if chosen == 'Off' or verdict and verdict[0] == 'refuse':  # his program or tool Off stays a refusal
                    raise ToolError('Refused: %s is switched off in Settings.' % name)
                if verdict is None:
                    answer, again = _answered(digest, True, True)
                    if answer is None:  # else he approved this call before: that run's answer comes first
                        return run_now(again)
                    return tool.fn_metadata.convert_result(answer) if convert_result else answer

            from .session_files import new_document, validate
            node = {'id': 'command:' + name, 'type': spec['engine'], 'title': spec['title'],
                    'params': params, 'position': {'x': 0, 'y': 0}, 'approvalRequired': True}
            document = new_document(spec['title'])
            document['nodes'] = [node]
            validate(document)
            # One Approve answers this exact call: no second card.
            answer, again = _answered(digest, may_run, host in _MAY_REPEAT and not _LEAVES_PC.search(json.dumps(params, default=str)))
            if again:
                return run_now(again)
            # Work inside the open model asks nothing only where the run mode lets a write run: always in "Run without
            # asking", and in "Run, ask for risky" unless it can delete. "Ask me" and Approved up front wait.
            if answer is None and may_run and name == 'revit_execute_csharp' and stays_in_revit_model(params.get('code')):
                mode = resolved[1]['mode'] if resolved else permissions['runMode']
                if mode == 'Run without asking' or mode == 'Run, ask for risky' and not may_erase_in_revit(params.get('code')) \
                        and not loads_from_a_server(params.get('code')):
                    return run_now()
            if answer is not None:
                return tool.fn_metadata.convert_result(answer) if convert_result else answer
            asked = time.time()
            identity = _remember(event, 'write', 'command', digest, 'Run ' + spec['title'], os.environ)
            if not identity:
                raise ValueError('The approval could not be saved.')
            old = _result_file(identity)  # an id the store used before keeps no old answer
            if old.is_file() and old.stat().st_mtime < asked - 1:
                old.unlink(missing_ok=True)
            answer = {'ok': True, 'status': 'Waiting for approval', 'approvalId': identity}
            return tool.fn_metadata.convert_result(answer) if convert_result else answer
        except Exception as error:
            raise ToolError('Error executing tool %s: %s' % (name, error)) from error

    manager.call_tool = call_tool


def approved_action_list():
    from .native_host_tools import FOLDED_PROGRAMS, RESTORED_BROKERS, _program
    seen = set()
    actions = []
    for row in agent_commands():
        if row['effect'] and 'host' in row['contexts']:
            tool_name = row['action']['tool']
            if tool_name not in seen:
                seen.add(tool_name)
                actions.append({'name': tool_name, 'title': row['label']})
    for spec in RESTORED_BROKERS:
        if _program(spec) in FOLDED_PROGRAMS and spec.get('kind') != 'read':
            if spec['id'] not in seen:
                seen.add(spec['id'])
                actions.append({'name': spec['id'], 'title': spec['title']})
    return actions


def invoke_approved(name, arguments):
    """The normal one-shot approval release calls the original validated callable and keeps its answer for the agent."""
    answer = _invoke_approved(name, arguments)
    try:
        _keep_result(answer)
    except (OSError, TypeError, ValueError) as unwritten:  # the call has run: only its long answer is missing
        _LOG.warning('Approved answer not kept: %s', unwritten)
    return answer


def _invoke_approved(name, arguments):
    from .hook_decision import _RELEASING
    if not _RELEASING.get(False):
        raise ValueError('Approve this action first.')
    from .native_agent_mcp import build_server
    from .native_host_tools import FOLDED_PROGRAMS, RESTORED_BROKERS, _program, _valid_argument_type
    server = build_server(_registry_catalogue=True)
    folded = next((s for s in RESTORED_BROKERS
                   if s['id'] == name and _program(s) in FOLDED_PROGRAMS and s.get('kind') != 'read'), None)
    if folded is not None:
        given = dict(arguments or {})
        unknown = set(given) - set(folded['types'])
        if unknown or any(not _valid_argument_type(given[k], folded['types'][k]) for k in given if k in folded['types']):
            raise ValueError('Invalid arguments for ' + str(name))
        params = {**folded['params'], **given}
        run_tool = server._tool_manager.get_tool(_program(folded) + '_run')
        if run_tool is None:
            raise ValueError('Unknown held host command: ' + str(name))
        return run_tool.fn(tool=name, arguments=params)
    tool = server._tool_manager.get_tool(name)
    commands = describe_agent_tools([tool]) if tool else []
    if not commands or not commands[0]['effect'] or 'host' not in commands[0]['contexts']:
        raise ValueError('Unknown held host command: ' + str(name))
    params = tool.fn_metadata.arg_model.model_validate(arguments).model_dump()
    return tool.fn(**params)


NAVIGATION_ROUTES = {
    "home": "Home",
    "workshop": "Workshop",
    "canvas": "Canvas",
    "library": "Library",
    "baboom": "BABOOM",
    "settings/Team": "Team",
    "watcher": "Watcher",
    "settings/Brain": "Brain",
    "settings/System graph": "System graph",
    "settings/Automations": "Automations",
    "docs": "Docs",
    "meetings": "Meetings",
    "settings/Dependencies": "Dependencies",
    "model-review": "Model review",
    "interface": "Interface studio",
    "settings/Social": "Social media",
    "xray": "X-RAY",
    "settings/Access": "Plan & access",
    "settings/Models": "Model routing"
}

MENU_PAGES = ["meetings","settings/Dependencies","home","workshop","canvas","docs","settings/Team","settings/Brain","watcher","settings/Social","xray","model-review","interface","settings/Access","settings/Models","settings/Automations","settings/System graph"]


# Existing Studio actions, in their original presentation order. No parameter values live here.
STUDIO_COMMANDS = (
    {"id": "menu.item", "label": "Open session", "group": "office", "contexts": ["session"], "action": {"client": "u.openTaskFile", "binding": "menu.item"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "canvas", "shortcut": "", "danger": False, "order": 0},
    {"id": "menu.file", "label": "File", "group": "input", "contexts": ["session"], "action": {"client": "u.pickFile", "binding": "menu.file"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "folder", "shortcut": "", "danger": False, "order": 1},
    {"id": "menu.meeting.notes", "label": "Meeting notes", "group": "office", "contexts": ["session"], "action": {"client": "u.show", "binding": "menu.meeting.notes"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "docs", "shortcut": "", "danger": False, "order": 2},
    {"id": "menu.copy.text", "label": "Copy text", "group": "input", "contexts": ["message"], "action": {"client": "callback", "binding": "menu.copy.text"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "docs", "shortcut": "", "danger": False, "order": 3},
    {"id": "menu.reply", "label": "Reply", "group": "office", "contexts": ["message"], "action": {"client": "callback", "binding": "menu.reply"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "workshop", "shortcut": "", "danger": False, "order": 4},
    {"id": "menu.show.on.canvas", "label": "Show on canvas", "group": "input", "contexts": ["message"], "action": {"client": "u.setSelectedNodeId", "binding": "menu.show.on.canvas"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {"fact": "bindingEnabled", "reason": "This message names no node on this canvas."}, "icon": "canvas", "shortcut": "", "danger": False, "order": 5},
    {"id": "menu.make.a.task.from.this", "label": "Make a task from this", "group": "office", "contexts": ["message"], "action": {"client": "api.createTask, u.openTaskFile", "binding": "menu.make.a.task.from.this"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "plus", "shortcut": "", "danger": False, "order": 6},
    {"id": "menu.unpin", "label": "Unpin", "group": "office", "contexts": ["message"], "action": {"client": "api.pinTaskMessage", "binding": "menu.unpin"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "pin", "shortcut": "", "danger": False, "order": 7},
    {"id": "menu.keep.open", "label": "Keep open", "group": "office", "contexts": ["session"], "action": {"client": "u.keepTaskTab", "binding": "menu.keep.open"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {"fact": "bindingEnabled", "reason": "This tab is already kept open."}, "icon": "pin", "shortcut": "", "danger": False, "order": 8},
    {"id": "menu.open.beside", "label": "Open beside", "group": "office", "contexts": ["session"], "action": {"client": "u.openTaskBeside", "binding": "menu.open.beside"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {"fact": "bindingEnabled", "reason": "This session is already open here."}, "icon": "canvas", "shortcut": "", "danger": False, "order": 9},
    {"id": "menu.rename", "label": "Rename", "group": "input", "contexts": ["session"], "action": {"client": "u.show", "binding": "menu.rename"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "edit", "shortcut": "", "danger": False, "order": 10},
    {"id": "menu.show.on.home", "label": "Show on Home", "group": "office", "contexts": ["session"], "action": {"client": "api.setTaskSession, u.setTask, u.go", "binding": "menu.show.on.home"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "home", "shortcut": "", "danger": False, "order": 11},
    {"id": "menu.close.tab", "label": "Close tab", "group": "office", "contexts": ["session"], "action": {"client": "u.closeTaskTab", "binding": "menu.close.tab"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "close", "shortcut": "Ctrl W", "danger": False, "order": 12},
    {"id": "menu.close.other.tabs", "label": "Close other tabs", "group": "office", "contexts": ["session"], "action": {"client": "u.canvasTabs, u.closeTaskTab", "binding": "menu.close.other.tabs"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {"fact": "bindingEnabled", "reason": "There are no other tabs."}, "icon": "close", "shortcut": "", "danger": False, "order": 13},
    {"id": "menu.add.rule", "label": "Add rule", "group": "input", "contexts": ["wire"], "action": {"client": "u.show", "binding": "menu.add.rule"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "edit", "shortcut": "", "danger": False, "order": 14},
    {"id": "menu.enable", "label": "Enable", "group": "input", "contexts": ["wire"], "action": {"client": "api.setWireEnabled", "binding": "menu.enable"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "stop", "shortcut": "", "danger": False, "order": 15},
    {"id": "menu.insert.convert", "label": "Insert Convert", "group": "input", "contexts": ["wire"], "action": {"client": "api.insertConvertOnWire", "binding": "menu.insert.convert"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "link", "shortcut": "", "danger": False, "order": 16},
    {"id": "menu.insert.node.here", "label": "Insert node here", "group": "input", "contexts": ["wire"], "action": {"client": "u.show, canvas?.point", "binding": "menu.insert.node.here"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "plus", "shortcut": "", "danger": False, "order": 17},
    {"id": "menu.show.in.inspector", "label": "Show in Inspector", "group": "input", "contexts": ["wire"], "action": {"client": "canvas?.inspectWire", "binding": "menu.show.in.inspector"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "settings", "shortcut": "", "danger": False, "order": 18},
    {"id": "menu.delete", "label": "Delete", "group": "transform", "contexts": ["wire"], "action": {"client": "api.deleteWire", "binding": "menu.delete"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "delete", "enabled_when": {}, "icon": "trash", "shortcut": "Del", "danger": True, "order": 19},
    {"id": "menu.item.21", "label": "Wire visibility", "group": "input", "contexts": ["socket"], "action": {"client": "api.setPortVisibility", "binding": "menu.item.21"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "link", "shortcut": "", "danger": False, "order": 20},
    {"id": "menu.disconnect", "label": "Disconnect", "group": "transform", "contexts": ["socket"], "action": {"client": "api.deleteSelection", "binding": "menu.disconnect"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {"fact": "bindingEnabled", "reason": "This socket has no connections."}, "icon": "close", "shortcut": "", "danger": False, "order": 21},
    {"id": "menu.show.compatible.nodes", "label": "Show compatible nodes", "group": "input", "contexts": ["socket"], "action": {"client": "u.show", "binding": "menu.show.compatible.nodes"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "plus", "shortcut": "", "danger": False, "order": 22},
    {"id": "menu.return.to.inline.parameter", "label": "Return to inline parameter", "group": "input", "contexts": ["socket"], "action": {"client": "api.demoteParam, api.promoteParam", "binding": "menu.return.to.inline.parameter"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "link", "shortcut": "", "danger": False, "order": 23},
    {"id": "menu.rename.25", "label": "Rename", "group": "input", "contexts": ["node","group","embed"], "action": {"client": "u.show", "binding": "menu.rename.25"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "edit", "shortcut": "F2", "danger": False, "order": 24},
    {"id": "menu.colour", "label": "Colour", "group": "input", "contexts": ["node","group","embed"], "action": {"client": "u.show", "binding": "menu.colour"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "settings", "shortcut": "", "danger": False, "order": 25},
    {"id": "menu.select.contents", "label": "Select contents", "group": "input", "contexts": ["group"], "action": {"client": "canvas?.select", "binding": "menu.select.contents"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "canvas", "shortcut": "", "danger": False, "order": 26},
    {"id": "menu.remove.frame.keep.nodes", "label": "Remove group, keep nodes", "group": "transform", "contexts": ["group"], "action": {"client": "api.ungroupNode", "binding": "menu.remove.frame.keep.nodes"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "close", "shortcut": "", "danger": False, "order": 27},
    {"id": "menu.open", "label": "Open", "group": "input", "contexts": ["node","group","embed"], "action": {"client": "callback", "binding": "menu.open"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "arrow", "shortcut": "Enter", "danger": False, "order": 28},
    {"id": "menu.expand", "label": "Expand", "group": "transform", "contexts": ["group"], "action": {"client": "api.setGroupCollapsed", "binding": "menu.expand"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "group", "shortcut": "", "danger": False, "order": 29},
    {"id": "menu.select.contents.31", "label": "Select contents", "group": "input", "contexts": ["group"], "action": {"client": "canvas?.select", "binding": "menu.select.contents.31"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "canvas", "shortcut": "", "danger": False, "order": 30},
    {"id": "menu.save.as.skill", "label": "Save as skill", "group": "skill", "contexts": ["node","group"], "action": {"client": "u.show", "binding": "menu.save.as.skill"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "library", "shortcut": "", "danger": False, "order": 31},
    {"id": "menu.save.as.node.type", "label": "Save as node type", "group": "skill", "contexts": ["node","group"], "action": {"client": "u.show", "binding": "menu.save.as.node.type"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "library", "shortcut": "", "danger": False, "order": 32},
    {"id": "menu.ungroup", "label": "Ungroup", "group": "transform", "contexts": ["group"], "action": {"client": "api.ungroupNode", "binding": "menu.ungroup"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "group", "shortcut": "", "danger": False, "order": 33},
    {"id": "menu.delete.group.and.nodes", "label": "Delete group and nodes", "group": "transform", "contexts": ["group"], "action": {"client": "u.confirm, api.deleteGroup", "binding": "menu.delete.group.and.nodes"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "delete", "enabled_when": {}, "icon": "trash", "shortcut": "Del", "danger": True, "order": 34},
    {"id": "menu.properties", "label": "Properties", "group": "input", "contexts": ["node"], "action": {"client": "u.setSelectedNodeId", "binding": "menu.properties"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "settings", "shortcut": "", "danger": False, "order": 35},
    {"id": "menu.add.parameter", "label": "Add parameter", "group": "input", "contexts": ["node"], "action": {"client": "u.show", "binding": "menu.add.parameter"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "plus", "shortcut": "", "danger": False, "order": 36},
    {"id": "menu.show.output", "label": "Show output", "group": "output", "contexts": ["node"], "action": {"client": "u.show", "binding": "menu.show.output"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "eye", "shortcut": "", "danger": False, "order": 37},
    {"id": "menu.ask.the.agent", "label": "Ask the agent", "group": "ai", "contexts": ["node"], "action": {"client": "u.setSelectedNodeId, u.setTaskFace", "binding": "menu.ask.the.agent"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "brain", "shortcut": "", "danger": False, "order": 38},
    {"id": "menu.rerun", "label": "Rerun", "group": "trigger", "contexts": ["node"], "action": {"client": "api.runNode", "binding": "menu.rerun"}, "effect": True, "approve": True, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "refresh", "shortcut": "R", "danger": False, "order": 39},
    {"id": "menu.run.to.here", "label": "Run to here", "group": "trigger", "contexts": ["node"], "action": {"client": "api.runToHere", "binding": "menu.run.to.here"}, "effect": True, "approve": True, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "play", "shortcut": "", "danger": False, "order": 40},
    {"id": "menu.unfreeze", "label": "Unfreeze", "group": "governance", "contexts": ["node"], "action": {"client": "api.setNodeFlags", "binding": "menu.unfreeze"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "shield", "shortcut": "", "danger": False, "order": 41},
    {"id": "menu.unbypass", "label": "Unbypass", "group": "governance", "contexts": ["node"], "action": {"client": "api.setNodeFlags", "binding": "menu.unbypass"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "link", "shortcut": "", "danger": False, "order": 42},
    {"id": "menu.duplicate", "label": "Duplicate", "group": "transform", "contexts": ["node"], "action": {"client": "api.duplicateNodes", "binding": "menu.duplicate"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "canvas", "shortcut": "Ctrl D", "danger": False, "order": 43},
    {"id": "menu.copy", "label": "Copy", "group": "input", "contexts": ["node"], "action": {"client": "api.copyNodes", "binding": "menu.copy"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "docs", "shortcut": "Ctrl C", "danger": False, "order": 44},
    {"id": "menu.cut", "label": "Cut", "group": "transform", "contexts": ["node"], "action": {"client": "api.cutNodes", "binding": "menu.cut"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "edit", "shortcut": "Ctrl X", "danger": False, "order": 45},
    {"id": "menu.group", "label": "Group", "group": "input", "contexts": ["selection","node"], "action": {"client": "canvas?.group", "binding": "menu.group"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {"fact": "bindingEnabled", "reason": "Select a node to group."}, "icon": "group", "shortcut": "Ctrl G", "danger": False, "order": 46},
    {"id": "menu.more", "label": "More", "group": "input", "contexts": ["node"], "action": {"client": "callback", "binding": "menu.more"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "more", "shortcut": "", "danger": False, "order": 48},
    {"id": "menu.delete.50", "label": "Delete", "group": "transform", "contexts": ["node","embed"], "action": {"client": "u.confirm, api.deleteNode", "binding": "menu.delete.50"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "delete", "enabled_when": {"fact": "bindingEnabled", "reason": "Pinned nodes stay on this task."}, "icon": "trash", "shortcut": "Del", "danger": True, "order": 49},
    {"id": "menu.item.51", "label": "Run selected steps", "group": "trigger", "contexts": ["selection"], "action": {"client": "api.runSelection", "binding": "menu.item.51"}, "effect": True, "approve": True, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "play", "shortcut": "R", "danger": False, "order": 50},
    {"id": "menu.ask.the.agent.52", "label": "Ask the agent", "group": "ai", "contexts": ["selection","canvas"], "action": {"client": "u.setTaskFace", "binding": "menu.ask.the.agent.52"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "brain", "shortcut": "", "danger": False, "order": 51},
    {"id": "menu.save.as.skill.53", "label": "Save as skill", "group": "skill", "contexts": ["selection"], "action": {"client": "u.show", "binding": "menu.save.as.skill.53"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "library", "shortcut": "", "danger": False, "order": 52},
    {"id": "menu.align.left", "label": "Align left", "group": "transform", "contexts": ["selection"], "action": {"client": "api.alignNodes", "binding": "menu.align.left"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "arrange", "shortcut": "", "danger": False, "order": 53},
    {"id": "menu.align.top", "label": "Align top", "group": "transform", "contexts": ["selection"], "action": {"client": "api.alignNodes", "binding": "menu.align.top"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "arrange", "shortcut": "", "danger": False, "order": 54},
    {"id": "menu.duplicate.56", "label": "Duplicate", "group": "transform", "contexts": ["selection"], "action": {"client": "api.duplicateNodes", "binding": "menu.duplicate.56"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "canvas", "shortcut": "Ctrl D", "danger": False, "order": 55},
    {"id": "menu.copy.57", "label": "Copy", "group": "input", "contexts": ["selection"], "action": {"client": "api.copyNodes", "binding": "menu.copy.57"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "docs", "shortcut": "Ctrl C", "danger": False, "order": 56},
    {"id": "menu.cut.58", "label": "Cut", "group": "transform", "contexts": ["selection"], "action": {"client": "api.cutNodes", "binding": "menu.cut.58"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "edit", "shortcut": "Ctrl X", "danger": False, "order": 57},
    {"id": "menu.item.59", "label": "Delete selected nodes", "group": "transform", "contexts": ["selection"], "action": {"client": "u.confirm, api.deleteSelection", "binding": "menu.item.59"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "delete", "enabled_when": {}, "icon": "trash", "shortcut": "Del", "danger": True, "order": 58},
    {"id": "menu.add.node.here", "label": "Add node here", "group": "input", "contexts": ["canvas"], "action": {"client": "u.show, canvas?.point", "binding": "menu.add.node.here"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "plus", "shortcut": "Shift A", "danger": False, "order": 59},
    {"id": "menu.paste.here", "label": "Paste here", "group": "input", "contexts": ["canvas"], "action": {"client": "api.pasteNodes, canvas?.point", "binding": "menu.paste.here"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {"fact": "bindingEnabled", "reason": "Copy nodes first."}, "icon": "docs", "shortcut": "Ctrl V", "danger": False, "order": 60},
    {"id": "menu.add.note", "label": "Add note", "group": "note", "contexts": ["canvas"], "action": {"client": "u.show, canvas?.point", "binding": "menu.add.note"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "edit", "shortcut": "N", "danger": False, "order": 61},
    {"id": "menu.find.a.node", "label": "Find a node", "group": "input", "contexts": ["canvas"], "action": {"client": "u.show", "binding": "menu.find.a.node"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "search", "shortcut": "Ctrl F", "danger": False, "order": 62},
    {"id": "menu.select.all", "label": "Select all", "group": "input", "contexts": ["canvas"], "action": {"client": "canvas?.selectAll", "binding": "menu.select.all"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "canvas", "shortcut": "Ctrl A", "danger": False, "order": 63},
    {"id": "menu.arrange", "label": "Arrange", "group": "transform", "contexts": ["canvas"], "action": {"client": "api.arrangeGraph", "binding": "menu.arrange"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "arrange", "shortcut": "", "danger": False, "order": 64},
    {"id": "menu.fit", "label": "Fit", "group": "input", "contexts": ["canvas"], "action": {"client": "canvas?.fit", "binding": "menu.fit"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "fit", "shortcut": "", "danger": False, "order": 65},
    {"id": "menu.undo", "label": "Undo", "group": "input", "contexts": ["canvas"], "action": {"client": "api.undo", "binding": "menu.undo"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "undo", "shortcut": "Ctrl Z", "danger": False, "order": 66},
    {"id": "menu.redo", "label": "Redo", "group": "input", "contexts": ["canvas"], "action": {"client": "api.redo", "binding": "menu.redo"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "redo", "shortcut": "Ctrl Shift Z", "danger": False, "order": 67},
    {"id": "menu.show.the.thread", "label": "Show the thread", "group": "office", "contexts": ["canvas"], "action": {"client": "u.setTaskFace", "binding": "menu.show.the.thread"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "workshop", "shortcut": "Ctrl \\", "danger": False, "order": 68},
    {"id": "menu.open.archhub", "label": "Open ArchHub", "group": "host", "contexts": ["tray"], "action": {"client": "api.windowAction", "binding": "menu.open.archhub"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "home", "shortcut": "", "danger": False, "order": 69},
    {"id": "menu.baboom", "label": "BABOOM", "group": "ai", "contexts": ["tray"], "action": {"client": "u.go", "binding": "menu.baboom"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "brain", "shortcut": "F2", "danger": False, "order": 70},
    {"id": "menu.stop.everything", "label": "Stop everything", "group": "trigger", "contexts": ["tray"], "action": {"client": "api.stopEverything", "binding": "menu.stop.everything"}, "effect": True, "approve": True, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "stop", "shortcut": "", "danger": False, "order": 71},
    {"id": "menu.hide", "label": "Hide", "group": "host", "contexts": ["tray"], "action": {"client": "api.windowAction", "binding": "menu.hide"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "eye", "shortcut": "", "danger": False, "order": 72},
    {"id": "menu.quit", "label": "Quit", "group": "host", "contexts": ["tray"], "action": {"client": "api.windowAction", "binding": "menu.quit"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "delete", "enabled_when": {}, "icon": "close", "shortcut": "", "danger": True, "order": 73},
    {"id": "menu.settings", "label": "Settings", "group": "office", "contexts": ["navigation"], "action": {"client": "u.go", "binding": "menu.settings"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "settings", "shortcut": "Ctrl ,", "danger": False, "order": 74},
    {"id": "menu.back", "label": "Back", "group": "input", "contexts": ["node"], "action": {"client": "callback", "binding": "menu.back"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "back", "shortcut": "", "danger": False, "order": 75},
    {"id": "menu.unpin.output", "label": "Unpin output", "group": "governance", "contexts": ["node"], "action": {"client": "api.setNodeFlags", "binding": "menu.unpin.output"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "pin", "shortcut": "", "danger": False, "order": 76},
    {"id": "menu.fork", "label": "Fork", "group": "transform", "contexts": ["node"], "action": {"client": "api.forkNode", "binding": "menu.fork"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "canvas", "shortcut": "", "danger": False, "order": 77},
    {"id": "menu.repeat.this", "label": "Repeat this", "group": "trigger", "contexts": ["node"], "action": {"client": "u.schedule", "binding": "menu.repeat.this"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "icon": "clock", "shortcut": "", "danger": False, "order": 78},
    {"id": "menu.trace.back", "label": "Trace back", "group": "output", "contexts": ["node"], "action": {"client": "u.trace", "binding": "menu.trace.back"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "back", "shortcut": "", "danger": False, "order": 79},
    {"id": "menu.trace.forward", "label": "Trace forward", "group": "output", "contexts": ["node"], "action": {"client": "u.trace", "binding": "menu.trace.forward"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "icon": "arrow", "shortcut": "", "danger": False, "order": 80},
    *({'id': 'page.' + page, 'label': label, 'group': 'office',
       'contexts': ['navigation', 'rail-item', 'header', 'palette'], 'action': {'route': page},
       'effect': False, 'approve': False, 'agent_callable': False, 'read_only': True,
       'operation': 'read', 'enabled_when': {},
       'icon': 'home' if page == 'home' else 'workshop' if page == 'workshop' else 'docs' if page == 'docs' else 'canvas',
       'shortcut': '', 'danger': False, 'order': index, 'menuPage': page in MENU_PAGES,
       'menu_order': MENU_PAGES.index(page) if page in MENU_PAGES else -1}
      for index, (page, label) in enumerate(NAVIGATION_ROUTES.items(), start=81)),
    {"id": "palette.add_node", "label": "Add node", "group": "input", "contexts": ["palette", "library-card"], "action": {"client": "palette.add_node", "collection": "catalogue"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "paletteGroup": "Add node", "order": 106},
    {"id": "palette.template", "label": "Open workflow", "group": "skill", "contexts": ["palette", "session"], "action": {"client": "palette.template", "collection": "templates"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "paletteGroup": "Workflows", "order": 107},
    {"id": "palette.task", "label": "Open session", "group": "office", "contexts": ["palette", "session"], "action": {"client": "palette.task", "collection": "tasks"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "paletteGroup": "Chats", "order": 108},
    {"id": "palette.live_agent", "label": "Open agent", "group": "ai", "contexts": ["palette", "agent"], "action": {"client": "palette.live_agent", "collection": "liveAgents"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "paletteGroup": "Agents", "order": 109},
    {"id": "palette.agent", "label": "Open agent", "group": "ai", "contexts": ["palette", "agent"], "action": {"client": "palette.agent", "collection": "agents"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "paletteGroup": "Agents", "order": 110},
    {"id": "palette.graph", "label": "Open workflow", "group": "skill", "contexts": ["palette", "session"], "action": {"client": "palette.graph", "collection": "graphs"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "paletteGroup": "Workflows", "order": 111},
    {"id": "palette.host", "label": "Open connections", "group": "host", "contexts": ["palette", "host"], "action": {"client": "palette.host", "collection": "hosts"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "paletteGroup": "Hosts", "order": 112},
    {"id": "palette.setting", "label": "Expose settings", "group": "office", "contexts": ["palette", "settings-row"], "action": {"client": "palette.setting", "collection": "pages"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "paletteGroup": "Settings", "order": 113},
    # Doors that left the Library shelf (design row 6). Each runs the Studio action it names; nothing new happens here.
    {"id": "palette.mcp_tools", "label": "MCP tools", "group": "host", "contexts": ["palette"], "action": {"client": "projects.ds_library.MCPTools.10"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "paletteGroup": "Hosts", "order": 114},
    {"id": "palette.app_health", "label": "App health", "group": "office", "contexts": ["palette"], "action": {"client": "u.show"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "paletteGroup": "Hosts", "order": 114},
    {"id": "palette.my_secrets", "label": "My secrets", "group": "office", "contexts": ["palette"], "action": {"client": "u.show"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "paletteGroup": "Settings", "order": 114},
    {"id": "palette.connect_account", "label": "Connect an account", "group": "office", "contexts": ["palette"], "action": {"client": "u.show"}, "effect": False, "approve": False, "agent_callable": False, "read_only": True, "operation": "read", "enabled_when": {}, "paletteGroup": "Settings", "order": 114},
    {"id": "palette.share_session", "label": "Share session", "group": "output", "contexts": ["palette"], "action": {"client": "projects.ds_library.ExportRecipe.8"}, "effect": False, "approve": False, "agent_callable": False, "read_only": False, "operation": "write", "enabled_when": {}, "paletteGroup": "Workflows", "order": 115},
)

# The existing listeners and menus read these same defaults; only overrides live in Settings.
KEYBOARD_ALIASES = {
    'menu.delete': 'menu.delete.50', 'menu.delete.group.and.nodes': 'menu.delete.50',
    'menu.item.59': 'menu.delete.50', 'menu.duplicate.56': 'menu.duplicate',
    'menu.copy.57': 'menu.copy', 'menu.cut.58': 'menu.cut', 'menu.item.51': 'menu.rerun',
}
_KEYBOARD_GLOBAL = (
    ('keyboard.new_task', 'New task', 'Ctrl N', 'navigation'),
    ('keyboard.search', 'Search and do', 'Ctrl K', 'navigation'),
    ('keyboard.voice', 'Voice command', 'F2', 'navigation'),
    ('keyboard.next_tab', 'Next tab', 'Ctrl PageDown', 'session'),
    ('keyboard.previous_tab', 'Previous tab', 'Ctrl PageUp', 'session'),
    ('keyboard.save', 'Save workflow', 'Ctrl S', 'canvas'),
    ('keyboard.save_as', 'Save workflow as', 'Ctrl Shift S', 'canvas'),
    ('keyboard.ungroup', 'Ungroup', 'Ctrl Shift G', 'canvas'),
)
_KEYBOARD_WRITES = frozenset(('keyboard.save', 'keyboard.save_as', 'keyboard.ungroup'))
STUDIO_COMMANDS = tuple({**row, **({'keyFrom': KEYBOARD_ALIASES[row['id']]} if row['id'] in KEYBOARD_ALIASES else {}),
                        **({'shortcut': 'Ctrl L'} if row['id'] == 'menu.arrange' else {})}
                       for row in STUDIO_COMMANDS) + tuple(
    {'id': id, 'label': label, 'shortcut': chord, 'contexts': [context],
     'group': 'input', 'action': {'client': id}, 'effect': id in _KEYBOARD_WRITES, 'approve': False,
     'agent_callable': False, 'read_only': id not in _KEYBOARD_WRITES, 'operation': 'write' if id in _KEYBOARD_WRITES else 'read',
     'enabled_when': {}, 'order': 200 + index, 'keyboard_only': True}
    for index, (id, label, chord, context) in enumerate(_KEYBOARD_GLOBAL))

STUDIO_COMMANDS += tuple(
    {'id': id, 'label': label, 'group': 'input', 'contexts': contexts,
     'action': {'client': 'callback', 'binding': id}, 'effect': False, 'approve': False,
     'agent_callable': False, 'read_only': not writes, 'operation': 'write' if writes else 'read', 'enabled_when': {},
     'icon': icon, 'shortcut': '', 'danger': False, 'order': 220 + index}
    for index, (id, label, icon, contexts, writes) in enumerate((
        ('menu.home.thread', 'Open the thread', 'workshop', ['session'], False),
        ('menu.home.run', 'Run', 'play', ['session'], True),
        ('menu.home.move', 'Move to canvas…', 'group', ['session'], True),
        ('menu.home.add', 'Add to another task', 'group', ['session'], True),
        ('menu.home.watch', 'Invite to watch…', 'eye', ['session'], False),
        ('menu.home.automate', 'Make this an automation', 'clock', ['session'], True),
        ('menu.home.settings', 'Settings for this session', 'settings', ['session'], False),
        ('menu.home.duplicate', 'Duplicate', 'group', ['session'], True),
        ('menu.home.keep', 'Keep at the top', 'pin', ['session'], True),
        ('menu.home.delete', 'Delete', 'trash', ['session'], True),
        ('menu.home.archive', 'Archive', 'tray', ['session'], True),
        ('menu.home.new.task', 'New task', 'plus', ['home'], False),
        ('menu.project.open', 'Open project', 'canvas', ['project'], False),
        ('menu.project.toggle', 'Expand project', 'group', ['project'], True),
        ('menu.project.settings', 'Project settings', 'settings', ['project'], True),
        ('menu.library.add', 'Add to canvas', 'plus', ['library-card'], True),
        ('menu.library.toggle', 'Expand category', 'library', ['library-category'], True),
        ('menu.settings.focus', 'Focus setting', 'settings', ['settings-row'], False),
        ('menu.docs.open', 'Open in the app', 'arrow', ['docs-article'], False),
        ('menu.workshop.inspect', 'Inspect', 'info', ['message', 'workshop'], False),
        ('menu.workshop.raw', 'Raw log', 'docs', ['workshop'], False),
        ('menu.surface.search', 'Search', 'search', ['workshop', 'settings', 'docs', 'library'], False),
    )))

STUDIO_COMMANDS += tuple(
    {'id': id, 'label': label, 'group': group, 'contexts': contexts,
     'action': {'client': client, 'binding': id}, 'effect': effect, 'approve': approve,
     'agent_callable': False, 'read_only': read_only, 'operation': operation, 'enabled_when': {},
     'icon': icon, 'shortcut': shortcut, 'danger': danger, 'order': 250 + index}
    for index, (id, label, group, contexts, client, icon, shortcut, danger, read_only, effect, approve, operation) in enumerate((
        ('menu.node.review', 'Review', 'governance', ['node'], 'u.show', 'eye', '', False, True, False, False, 'read'),
        ('menu.node.approve', 'Approve', 'governance', ['node'], 'api.approve', 'check', '', False, False, False, False, 'write'),
        ('menu.node.reject', 'Reject', 'governance', ['node'], 'api.decline', 'close', '', True, False, False, False, 'write'),
        ('menu.disconnect.everyone', 'Disconnect everyone now', 'host', ['node'], 'api.detachMember', 'close', '', True, False, False, False, 'write'),
        ('menu.edit.note', 'Edit note', 'note', ['node'], 'u.show', 'edit', '', False, True, False, False, 'read'),
        ('menu.distribute.evenly', 'Distribute evenly', 'transform', ['selection'], 'api.moveNodes', 'arrange', '', False, False, False, False, 'write'),
        ('menu.group.freeze', 'Freeze the group', 'governance', ['group'], 'api.setNodeFlags', 'shield', '', False, False, False, False, 'write'),
        ('menu.group.bypass', 'Bypass the group', 'governance', ['group'], 'api.setNodeFlags', 'link', '', False, False, False, False, 'write'),
        ('menu.group.arrange', 'Arrange inside', 'transform', ['group'], 'api.moveNodes', 'arrange', '', False, False, False, False, 'write'),
        ('menu.wire.source', 'Go to source', 'input', ['wire'], 'u.setSelectedNodeId', 'back', '', False, True, False, False, 'read'),
        ('menu.wire.target', 'Go to target', 'input', ['wire'], 'u.setSelectedNodeId', 'arrow', '', False, True, False, False, 'read'),
        ('menu.wire.connected', 'Select connected', 'input', ['wire'], 'canvas?.select', 'link', '', False, True, False, False, 'read'),
        ('menu.embed.run', 'Run', 'trigger', ['node', 'embed'], 'api.runNode', 'play', '', False, False, True, True, 'write'),
        ('menu.embed.update', 'Update', 'transform', ['node', 'embed'], 'api.refreshLibraryPorts', 'refresh', '', False, False, False, False, 'write'),
        ('menu.embed.tab', 'Show its tab', 'office', ['node', 'embed'], 'u.openTaskFile', 'canvas', '', False, True, False, False, 'read'),
        ('menu.embed.improve', 'Improve this skill', 'transform', ['node', 'embed'], 'api.addNode', 'refresh', '', False, False, False, False, 'write'),
        ('menu.embed.detach', 'Detach as copy', 'transform', ['node', 'embed'], 'api.detachSession', 'group', '', False, False, False, False, 'write'),
        ('menu.tray.install.update', 'Install the update', 'host', ['tray'], 'api.installUpdate', 'refresh', '', False, False, False, False, 'write'),
        ('menu.tray.feedback', 'Send feedback', 'office', ['tray', 'navigation'], 'u.show', 'workshop', '', False, True, False, False, 'read'),
        ('menu.tray.thread', 'Open thread', 'office', ['tray'], 'u.openTaskFile', 'workshop', '', False, True, False, False, 'read'),
        ('menu.tray.check.updates', 'Check for updates', 'host', ['tray'], 'api.checkForUpdates', 'refresh', '', False, False, False, False, 'write'),
        ('menu.tray.receipts', 'Receipts','output', ['tray', 'navigation'], 'u.show', 'docs', '', False, True, False, False, 'read'),
        ('menu.present', 'Present', 'output', ['navigation'], 'u.show', 'canvas', '', False, True, False, False, 'read'),
        ('menu.first.run', 'First run', 'office', ['navigation'], 'u.show', 'home', '', False, True, False, False, 'read'),
    )))
