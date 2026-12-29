"""REQ-d93822ef04 on a clean Windows PC: install ArchHub where Git, Node, uv, GitHub, PowerShell 7 and Microsoft's Visual C++
files are missing, press nothing, and an agent picked at once starts with a working shell.

Runs only on a GitHub machine (.github/workflows/clean-pc.yml): it renames installed programs out of the way and installs
into the account's real folders, because ArchHub fetches nothing in a test profile. Public output is step results only.

`places` needs no Setup: Claude Code, with the programs ArchHub brings inside the user's folder, is started in that folder and
under a user name that is not in Latin letters. Reports say it then overlooks programs (anthropics/claude-code 75421, 103447).
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import winreg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.fresh_machine_check import require_disposable_account
from tools.real_app_check.real_app_check import HiddenDesktop, RunJob

CHECK_NODE = {'id': 'tool.clean_pc_check', 'params': {
    'install_timeout_seconds': 900, 'boot_timeout_seconds': 900, 'programs_timeout_seconds': 2400,
    'agent_timeout_seconds': 1500, 'uninstall_timeout_seconds': 300, 'offline_seconds': 60, 'poll_seconds': 2,
    'claude_timeout_seconds': 300, 'start_timeout_seconds': 120, 'firewall_timeout_seconds': 60, 'answer_timeout_seconds': 10}}
BASE = {'git': 'git', 'node': 'node', 'uv': 'uv', 'gh': 'gh', 'pwsh': 'pwsh'}  # runtimes folder -> command
TOOLS = ('git', 'node', 'npm', 'npx', 'python', 'python3', 'py', 'pwsh', 'uv', 'uvx', 'gh', 'claude')
FOLDERS = (r'C:\Program Files\Git', r'C:\Program Files (x86)\Git', r'C:\Program Files\nodejs', r'C:\Program Files\PowerShell',
           r'C:\Program Files\GitHub CLI', r'C:\hostedtoolcache\windows\Python', r'C:\hostedtoolcache\windows\node')
PYTHON_KEYS = ((winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE'), (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node'),
               (winreg.HKEY_CURRENT_USER, r'Software'))
VISUAL_C = ('msvcp140*.dll', 'vcruntime140*.dll', 'vcomp140*.dll', 'concrt140*.dll')  # what a new PC may not have
HIDDEN = '.away-for-the-check'
RULE = 'ArchHub clean PC check'
_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

# Two pages, each with a black square; without a table of contents, which readers rebuild by themselves.
TWO_PAGES = (b'%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/MediaBox[0 0 300 200]/Count 2/Kids[4 0 R 5 0 R]>>'
             b'endobj\n3 0 obj<</Length 22>>stream\n0 g 50 50 100 100 re f\nendstream endobj\n'
             b'4 0 obj<</Type/Page/Parent 2 0 R/Contents 3 0 R/Resources<<>>>>endobj\n'
             b'5 0 obj<</Type/Page/Parent 2 0 R/Contents 3 0 R/Resources<<>>>>endobj\ntrailer<</Size 6/Root 1 0 R>>\n%%EOF\n')

# Run by the installed app's own Python. The first is AgentSession.start as a message in chat calls it; only the last step,
# opening Claude Code's own protocol, is left to agent_runs_a_shell_command.
PICK = '''
import os, sys
from nodelang import acp_client, managed_dependencies as programs
print("EARLY" if not programs._here("git") else "LATE", flush=True)
opened = []
acp_client.AgentSession._open = lambda self, argv, stopped: opened.append(
    programs._here("git") and bool(os.environ.get("CLAUDE_CODE_GIT_BASH_PATH")))
acp_client.AgentSession("claude", sys.argv[1]).start()
sys.exit(0 if opened == [True] else 4)
'''
SPEECH = '''
import sys, wave
from pathlib import Path
from nodelang import daily_work_nodes as nodes, managed_dependencies as programs
lacks = nodes.speech_lacks()
if lacks:
    try:
        programs.need("whisper", "The check")
    except programs.NotReady as said:
        print("SAID" if str(said) == lacks and not programs._here("whisper") else "WRONG")
    sys.exit(0)
programs.need("whisper", "The check")
sound = Path(sys.argv[1], "quiet.wav")
with wave.open(str(sound), "wb") as out:
    out.setnchannels(1); out.setsampwidth(2); out.setframerate(16000); out.writeframes(bytes(64000))
nodes._hear(sound, {"language": "en"}, 600)
print("WORKS")
'''
# What ArchHub brings, in the folder of the user this runs as, and the PATH agents get. The machine's own user keeps his PATH.
BRING = '''
import json, os, sys
sys.path.insert(0, sys.argv[1])
from nodelang import daily_work_nodes as nodes, managed_dependencies as programs
programs._may_write_user_path = lambda: False
for name in ("git", "node", "claude"):
    nodes.ensure_runtime(name)
if not programs._set_up_pdf_command():
    sys.exit(5)
programs.use_brought_programs()
print(json.dumps({"path": os.environ["PATH"], "bash": os.environ.get("CLAUDE_CODE_GIT_BASH_PATH", "")}))
'''
# A tool server in Node with one tool that says hello.
HELLO = '''
require("readline").createInterface({input: process.stdin}).on("line", line => {
  const asked = JSON.parse(line);
  if (asked.id === undefined) return;
  const result = asked.method === "initialize" ? {protocolVersion: asked.params.protocolVersion, capabilities: {tools: {}},
      serverInfo: {name: "check", version: "1"}}
    : asked.method === "tools/list" ? {tools: [{name: "hello", description: "Says hello", inputSchema: {type: "object", properties: {}}}]}
    : {content: [{type: "text", text: "hello from node"}]};
  process.stdout.write(JSON.stringify({jsonrpc: "2.0", id: asked.id, result}) + "\\n");
});
'''


class Failed(Exception):
    """One step that did not hold; the text is safe to publish."""


def only_on_github():
    if os.environ.get('GITHUB_ACTIONS') != 'true' or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted':
        raise SystemExit('REFUSED: this check renames installed programs; it runs on a GitHub machine only.')


# ------------------------------------------------------------------ make the PC clean, and back --
def hide(journal: Path):
    moved = json.loads(journal.read_text(encoding='utf-8')) if journal.is_file() else []

    def away(path):
        os.rename(path, path + HIDDEN)
        moved.append(path)
        journal.write_text(json.dumps(moved), encoding='utf-8')

    for folder in FOLDERS:
        if os.path.isdir(folder):
            away(folder)
    for tool in TOOLS:  # whatever still answers on PATH, wherever this image keeps it
        while found := shutil.which(tool):
            away(found)
    for file in visual_c_files():
        away(file)
    for hive, base in PYTHON_KEYS:
        _rename_key(hive, base, 'Python', 'Python' + HIDDEN)


def visual_c_files():
    """Every copy a program could load: in System32 and in the folders on PATH. The _clr0400 ones are .NET's, part of every
    Windows, and stay."""
    folders = [os.path.join(os.environ['SystemRoot'], 'System32'), *os.environ['PATH'].split(os.pathsep)]
    return sorted({os.path.normcase(file) for folder in folders if folder for name in VISUAL_C for file in Path(folder).glob(name)
                   if '_clr0400' not in file.name.lower()})


def restore(journal: Path):
    failed = []
    for path in reversed(json.loads(journal.read_text(encoding='utf-8')) if journal.is_file() else []):
        try:
            if not os.path.exists(path):
                os.rename(path + HIDDEN, path)
        except OSError as error:
            failed.append(type(error).__name__)
    for hive, base in PYTHON_KEYS:
        _rename_key(hive, base, 'Python' + HIDDEN, 'Python')
    _allow_network()
    print('RESTORED' if not failed else 'RESTORED, except %d' % len(failed), flush=True)


def _rename_key(hive, base, old, new):
    import ctypes
    from ctypes import wintypes
    rename = ctypes.WinDLL('advapi32').RegRenameKey
    rename.argtypes, rename.restype = [wintypes.HKEY, wintypes.LPCWSTR, wintypes.LPCWSTR], wintypes.LONG
    with winreg.OpenKey(hive, base) as key:
        there = {winreg.EnumKey(key, at).lower() for at in range(winreg.QueryInfoKey(key)[0])}
    if old.lower() in there:  # a key that isn't there stays absent
        with winreg.OpenKey(hive, base, 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
            rename(int(key), old, new)


# ------------------------------------------------------------------ what a new process would see --
def user_path():
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment') as key:
        held = [winreg.EnumValue(key, at) for at in range(winreg.QueryInfoKey(key)[1])]
    return next(((value, kind) for name, value, kind in held if name.lower() == 'path'), None)


def new_process_environment():
    """The environment of a program opened outside ArchHub now: the machine's PATH, then the user's, both from the registry."""
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'SYSTEM\CurrentControlSet\Control\Session Manager\Environment') as key:
        machine = winreg.QueryValueEx(key, 'Path')[0]
    env = {name: value for name, value in os.environ.items() if not name.upper().startswith(('ARCHHUB', 'NPM_CONFIG_'))
           and name.upper() != 'CLAUDE_CODE_GIT_BASH_PATH'}  # GitHub's image sends npm to a folder of its own
    env['PATH'] = os.path.expandvars(';'.join([machine, (user_path() or ('',))[0]]))
    return env


def starts(command, env):
    found = shutil.which(command, path=env['PATH'])
    if not found:
        raise Failed('%s is not found by a program opened outside ArchHub' % command)
    done = subprocess.run([found, '--version'], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          encoding='utf-8', errors='replace', timeout=CHECK_NODE['params']['start_timeout_seconds'], creationflags=_NO_WINDOW)
    version = re.search(r'\d+\.\d+\.\d+', done.stdout)
    if done.returncode or not version:
        raise Failed('%s does not start' % command)
    return version[0]


def run_outside(words, env, seconds=600):
    """One command as a program opened outside ArchHub runs it; what it printed."""
    found = shutil.which(words[0], path=env['PATH'])
    if not found:
        raise Failed('%s is not found by a program opened outside ArchHub' % words[0])
    done = subprocess.run([found, *words[1:]], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          encoding='utf-8', errors='replace', timeout=seconds, creationflags=_NO_WINDOW)
    if done.returncode:
        raise Failed('"%s" failed (exit %d)' % (' '.join(words), done.returncode))
    return done.stdout.strip()


def path_after_uninstall(before, npm):
    """His PATH as it was, and after it the folder npm puts his own programs in."""
    text, kind = before or ('', winreg.REG_EXPAND_SZ)
    there = {os.path.normcase(os.path.expandvars(part)).rstrip('\\') for part in text.split(';')}
    return before if os.path.normcase(npm) in there else (';'.join(filter(None, (text, npm))), kind)


def _until(true, seconds, said):
    end = time.monotonic() + seconds
    while not true():
        if time.monotonic() > end:
            raise Failed(said() if callable(said) else said)
        time.sleep(CHECK_NODE['params']['poll_seconds'])


# ------------------------------------------------------------------ the network, for ArchHub's Python only --
def _netsh(*words):
    return subprocess.run([os.path.join(os.environ['SystemRoot'], 'System32', 'netsh.exe'), 'advfirewall', 'firewall', *words],
                          stdin=subprocess.DEVNULL, capture_output=True, timeout=CHECK_NODE['params']['firewall_timeout_seconds'],
                          creationflags=_NO_WINDOW).returncode


def _block_network():
    """The base interpreter: the app's own python.exe only hands over to it. Loopback is never filtered by this."""
    root = Path(os.environ['LOCALAPPDATA'], 'Programs', 'Python')
    found = [file for name in ('python.exe', 'pythonw.exe') for file in root.glob('Python314/' + name)]
    if len(found) != 2 or any(_netsh('add', 'rule', 'name=' + RULE, 'dir=out', 'action=block', 'program=' + str(file))
                              for file in found):
        raise Failed('the network of ArchHub could not be blocked')


def _allow_network():
    _netsh('delete', 'rule', 'name=' + RULE)


# ------------------------------------------------------------------ an agent, with a stand-in model --
class _Model(BaseHTTPRequestHandler):
    """Asks the real Claude Code for one call of one of its tools and keeps what came back. No account, no real model."""
    protocol_version = 'HTTP/1.1'

    def _send(self, body, kind='application/json'):
        self.send_response(200)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send(b'{}')

    def do_HEAD(self):
        self.send_response(200)
        self.send_header('Content-Length', '0')
        self.end_headers()

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        if not self.path.split('?')[0].endswith('/v1/messages'):
            self._send(b'{"input_tokens": 1}')
            return
        asked = json.loads(raw)
        results = [part for message in asked.get('messages', []) if isinstance(message.get('content'), list)
                   for part in message['content'] if part.get('type') == 'tool_result']
        self.server.results += [json.dumps(part.get('content')) for part in results]
        self.server.pictures |= b'image/jpeg' in raw  # Claude Code sends a drawn page beside the tool's answer
        name, given = self.server.call
        if any(tool.get('name') == name for tool in asked.get('tools') or []) and not results:
            self.server.offered = True
            block, reason = {'type': 'tool_use', 'id': 'toolu_check', 'name': name, 'input': given}, 'tool_use'
        else:
            block, reason = {'type': 'text', 'text': 'Done'}, 'end_turn'
        message = {'id': 'msg_check', 'type': 'message', 'role': 'assistant', 'model': asked.get('model', ''), 'content': [],
                   'stop_reason': None, 'stop_sequence': None, 'usage': {'input_tokens': 1, 'output_tokens': 1}}
        if not asked.get('stream'):
            self._send(json.dumps({**message, 'content': [block], 'stop_reason': reason}).encode())
            return
        if reason == 'tool_use':
            start, delta = {**block, 'input': {}}, {'type': 'input_json_delta', 'partial_json': json.dumps(block['input'])}
        else:
            start, delta = {**block, 'text': ''}, {'type': 'text_delta', 'text': block['text']}
        events = [{'type': 'message_start', 'message': message}, {'type': 'content_block_start', 'index': 0, 'content_block': start},
                  {'type': 'content_block_delta', 'index': 0, 'delta': delta}, {'type': 'content_block_stop', 'index': 0},
                  {'type': 'message_delta', 'delta': {'stop_reason': reason, 'stop_sequence': None}, 'usage': {'output_tokens': 1}},
                  {'type': 'message_stop'}]
        self._send(''.join('event: %s\ndata: %s\n\n' % (row['type'], json.dumps(row)) for row in events).encode(),
                   'text/event-stream')

    def log_message(self, *_args):
        pass


def agent_runs_a_shell_command(env, folder: Path):
    offered, results, _pictures = _claude_calls(env, folder, 'Bash', {'command': 'git --version', 'description': 'Show the Git version'},
                                                'Bash(git --version)')
    if not offered:
        raise Failed('Claude Code started without a shell')
    if not any('git version 2.56.1' in result for result in results):
        raise Failed('the shell of Claude Code did not answer with the Git that ArchHub brought')


def agent_uses_a_tool_server(env, folder: Path):
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / 'hello.js'
    script.write_text(HELLO, encoding='utf-8')
    servers = json.dumps({'mcpServers': {'check': {'command': 'node', 'args': [str(script)]}}})
    offered, results, _pictures = _claude_calls(env, folder, 'mcp__check__hello', {}, 'mcp__check__hello',
                                                '--strict-mcp-config', '--mcp-config', servers)
    if not offered or not any('hello from node' in result for result in results):
        raise Failed('Claude Code did not start a tool server with node')


def agent_reads_one_page(env, folder: Path):
    folder.mkdir(parents=True, exist_ok=True)
    source = folder / 'two pages.pdf'
    source.write_bytes(TWO_PAGES)
    _offered, _results, pictures = _claude_calls(env, folder, 'Read', {'file_path': str(source), 'pages': '2'}, 'Read')
    if not pictures:
        raise Failed('Claude Code did not read a single page of a PDF')


def _claude_calls(env, folder: Path, tool, given, allowed, *more):
    """Claude Code with a model that asks for this one call: (it has the tool, what it answered, a picture came with it)."""
    model = ThreadingHTTPServer(('127.0.0.1', 0), _Model)
    model.daemon_threads, model.results, model.offered, model.pictures, model.call = True, [], False, False, (tool, given)
    threading.Thread(target=model.serve_forever, daemon=True).start()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        claude = shutil.which('claude', path=env['PATH'])
        if not claude:
            raise Failed('claude is not found by a program opened outside ArchHub')
        subprocess.run([claude, '-p', 'Do the check', '--output-format', 'json', '--allowedTools', allowed, *more],
                       env={**env, 'ANTHROPIC_BASE_URL': 'http://127.0.0.1:%d' % model.server_address[1],
                            'ANTHROPIC_API_KEY': 'stand-in', 'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC': '1',
                            'ENABLE_TOOL_SEARCH': 'false'},
                       cwd=folder, stdin=subprocess.DEVNULL, capture_output=True,
                       timeout=CHECK_NODE['params']['claude_timeout_seconds'], creationflags=_NO_WINDOW)
        return model.offered, model.results, model.pictures
    finally:
        model.shutdown()
        model.server_close()


# ------------------------------------------------------------------ where he starts it, and what his name is --
def places(scratch: Path):
    """Every combination is tried and printed, so one run shows what each place needs: a program ArchHub starts gets the setting
    CLAUDE_CODE_GIT_BASH_PATH, one he opens in a terminal has only PATH."""
    windows = os.environ['SystemRoot']
    plain = {name: value for name, value in os.environ.items()
             if not name.upper().startswith(('ARCHHUB', 'NPM_CONFIG_', 'CLAUDE', 'ANTHROPIC'))}
    wrong = []
    for name, said in (('Anna Example', 'Latin name'), ('\u0418\u043c\u044f \uc624\uc2b9\ub85d', 'name in other letters')):
        home = scratch / 'users' / name
        his = {**plain, 'USERPROFILE': str(home), 'HOME': str(home), 'HOMEDRIVE': home.drive, 'HOMEPATH': str(home)[len(home.drive):],
               'PATH': os.pathsep.join([os.path.join(windows, 'System32'), windows,
                                        os.path.join(windows, r'System32\WindowsPowerShell\v1.0')])}
        for variable, folder in (('LOCALAPPDATA', 'AppData/Local'), ('APPDATA', 'AppData/Roaming'), ('TEMP', 'AppData/Local/Temp'),
                                 ('TMP', 'AppData/Local/Temp')):
            (home / folder).mkdir(parents=True, exist_ok=True)
            his[variable] = str(home / folder)
        brought = subprocess.run([sys.executable, '-E', '-s', '-B', '-c', BRING, str(Path(__file__).resolve().parents[2] / '01.APP')],
                                 env=his, cwd=home, stdin=subprocess.DEVNULL, capture_output=True,
                                 timeout=CHECK_NODE['params']['programs_timeout_seconds'], creationflags=_NO_WINDOW)
        if brought.returncode:
            raise Failed('%s: %s' % (said, 'pdftoppm does not start' if brought.returncode == 5 else 'the programs did not arrive'))
        got = json.loads(brought.stdout.splitlines()[-1])
        if not got['bash']:
            raise Failed('%s: ArchHub did not name the bash it brought' % said)
        for way, env in (('opened by himself', {**his, 'PATH': got['path']}),
                         ('started by ArchHub', {**his, 'PATH': got['path'], 'CLAUDE_CODE_GIT_BASH_PATH': got['bash']})):
            for folder, where in (home, 'in his user folder'), (scratch / 'elsewhere', 'in another folder'):
                for what, does in (('a shell command', agent_runs_a_shell_command), ('a PDF page', agent_reads_one_page),
                                   ('a tool server', agent_uses_a_tool_server)):
                    try:
                        does(env, folder)
                        answer = 'WORKS'
                    except (Failed, subprocess.TimeoutExpired) as failed:
                        answer = 'FAILS: %s' % (failed if isinstance(failed, Failed) else 'no answer in time')
                        wrong.append(answer)
                    print('%s, %s, %s, %s: %s' % (said, way, where, what, answer), flush=True)
    if wrong:
        raise Failed('%d of 24 starts lack a program' % len(wrong))
    print('PLACES: PASS', flush=True)


# ------------------------------------------------------------------ the check --
def check(installer: Path, sha256: str, scratch: Path, offline: bool):
    params = CHECK_NODE['params']

    def passed(number, text):
        print('STEP %d PASS: %s' % (number, text), flush=True)

    require_disposable_account()
    with installer.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != sha256.lower():
            raise Failed('the Setup is not the one that was named')
    left = [tool for tool in TOOLS if shutil.which(tool)] + [folder for folder in FOLDERS if os.path.isdir(folder)] \
        + [os.path.basename(file) for file in visual_c_files()]
    if left:
        raise Failed('this PC is not clean: ' + ', '.join(left))
    passed(1, "clean PC: none of %s, and none of Microsoft's Visual C++ files" % ', '.join(TOOLS))

    env = {name: value for name, value in os.environ.items() if not name.upper().startswith(('ARCHHUB', 'NPM_CONFIG_'))}
    env['QT_QPA_PLATFORM'] = 'offscreen'
    before, npm = user_path(), os.path.join(os.environ['APPDATA'], 'npm')
    app = state = Path(os.environ['LOCALAPPDATA'], 'ArchHub')
    runtimes = state / 'runtimes'
    subprocess.run([str(installer), '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/NOICONS', '/TASKS=connectassistants',
                    '/LOG=' + str(scratch / 'installer.log')], env=env, cwd=scratch, check=True, timeout=params['install_timeout_seconds'])
    passed(2, 'Setup finished')

    def ready():
        return {name for name in BASE if any(runtimes.glob(name + '-*/ready.json'))}

    if offline:
        _block_network()
    with ExitStack() as cleanup:
        job = RunJob()
        cleanup.callback(job.close)
        desktop = HiddenDesktop(job)
        cleanup.callback(desktop.close)
        shown = desktop.spawn(subprocess.list2cmdline([os.path.join(env['SystemRoot'], 'System32', 'cscript.exe'), '//B',
                                                       '//Nologo', str(app / 'ArchHub.vbs')]), cwd=str(app), env=env)
        cleanup.callback(desktop.k32.CloseHandle, shown.hProcess)
        cleanup.callback(desktop.k32.CloseHandle, shown.hThread)

        def alive():
            if desktop.k32.WaitForSingleObject(shown.hProcess, 0) == 0:
                raise Failed('ArchHub closed before it was ready')
            try:
                port = int((state / 'nograph-http-port').read_text(encoding='ascii'))
                with urllib.request.urlopen('http://127.0.0.1:%d/api/alive' % port, timeout=params['answer_timeout_seconds']) as answer:
                    return answer.status == 200
            except (OSError, ValueError):
                return False
        _until(alive, params['boot_timeout_seconds'], 'ArchHub did not open in time')
        passed(3, 'ArchHub is open with %d of %d programs ready' % (len(ready()), len(BASE)))

        def app_python(script):
            return subprocess.Popen([str(app / '.venv' / 'Scripts' / 'python.exe'), '-E', '-s', '-c', script, str(scratch)], cwd=app,
                                    env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    text=True, encoding='utf-8', errors='replace', creationflags=_NO_WINDOW)
        pick = app_python(PICK)  # he picks Claude Code and sends a message at once
        cleanup.callback(pick.kill)

        if offline:
            time.sleep(params['offline_seconds'])
            if ready() or not alive():
                raise Failed('offline: the app closed, or a program arrived although the network was blocked')
            _allow_network()
            passed(4, 'offline it stays open; the network is back, nothing is pressed')
        _until(lambda: ready() == set(BASE), params['programs_timeout_seconds'],
               lambda: 'these programs did not arrive: ' + ', '.join(sorted(set(BASE) - ready())))
        outside = new_process_environment()
        passed(5, 'started outside ArchHub: ' + ', '.join('%s %s' % (name, starts(name, outside)) for name in BASE.values()))

        if run_outside(['npx', '--yes', 'semver', '1.2.3'], outside) != '1.2.3':
            raise Failed('npx did not run a package')
        run_outside(['npm', 'install', '--global', 'semver'], outside)
        if not os.path.isfile(os.path.join(npm, 'semver.cmd')):
            raise Failed('npm install -g did not put the program in his own npm folder')
        passed(6, 'npx runs a package, and npm install -g goes to his own npm folder')

        picked = pick.communicate(timeout=params['agent_timeout_seconds'])[0].split()
        if pick.returncode or not picked:
            raise Failed('Claude Code, picked at once, did not start after Git (exit %s)' % pick.returncode)
        if offline and picked != ['EARLY']:
            raise Failed('Git was there before Claude Code was picked, although the network was blocked')
        for folder in scratch / 'project', Path(os.environ['USERPROFILE']):  # everything ArchHub brings lies below the second
            agent_runs_a_shell_command(new_process_environment(), folder)
        passed(7, 'Claude Code, picked %s Git was there, started after Git and ran "git --version" in its shell'
               % ('before' if picked == ['EARLY'] else 'when'))
        for folder in scratch / 'project', Path(os.environ['USERPROFILE']):
            agent_reads_one_page(new_process_environment(), folder)
            agent_uses_a_tool_server(new_process_environment(), folder)
        print('ALSO PASS: Claude Code read one page of a PDF as a picture and used a tool server on Node, also in the user folder',
              flush=True)

        speech = app_python(SPEECH)
        cleanup.callback(speech.kill)
        answer = speech.communicate(timeout=params['agent_timeout_seconds'])[0].split()
        if speech.returncode or answer not in (['SAID'], ['WORKS']):
            raise Failed("speech to text without Microsoft's files neither works nor says what is missing")
        passed(8, "speech to text without Microsoft's Visual C++ files " + (
            'works' if answer == ['WORKS'] else 'does not work yet, is not shown as ready and names the missing files'))

        told = [file.name for file in [state / 'launcher.log', *(state / 'logs').glob('*.log')] if file.is_file() and re.search(
            r'(?i)install (git|node(\.js)?|npm)\b|npm install', file.read_text(encoding='utf-8', errors='replace'))]
        if told:
            raise Failed('a text tells him to install something: ' + ', '.join(told))
        passed(9, 'no text asks to install Git, Node or npm')

    uninstaller = next(app.glob('unins*.exe'), None)
    if uninstaller is None:
        raise Failed('there is no uninstaller')
    subprocess.run([str(uninstaller), '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART'], env=env, cwd=scratch,
                   timeout=params['uninstall_timeout_seconds'])
    _until(lambda: user_path() == path_after_uninstall(before, npm) and not runtimes.exists(), params['uninstall_timeout_seconds'],
           'after the uninstall the user PATH is not his own, or the brought programs are still there')
    if not os.path.isfile(os.path.join(npm, 'semver.cmd')):
        raise Failed('the uninstall removed a program he installed with npm')
    passed(10, 'uninstalled: the brought programs are gone, his PATH keeps his entries and his npm folder, and what he '
               'installed with npm is still there')
    print('CLEAN PC: PASS', flush=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('hide', 'check', 'places', 'restore'))
    parser.add_argument('--scratch', type=Path, required=True)
    parser.add_argument('--installer', type=Path)
    parser.add_argument('--sha256')
    parser.add_argument('--offline-first', action='store_true')
    args = parser.parse_args(argv)
    only_on_github()
    scratch = args.scratch.resolve()
    scratch.mkdir(parents=True, exist_ok=True)
    journal = scratch / 'hidden.json'
    try:
        if args.command == 'hide':
            hide(journal)
            print('HIDDEN', flush=True)
        elif args.command == 'restore':
            restore(journal)
        elif args.command == 'places':
            places(scratch)
        else:
            check(args.installer.resolve(), args.sha256 or '', scratch, args.offline_first)
    except Failed as failed:
        print('CLEAN PC: FAIL: %s' % failed, flush=True)
        return 1
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print('CLEAN PC: FAIL: %s' % type(error).__name__, flush=True)  # its text may hold a path or a log
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
