"""The programs ArchHub and its agents need: which are here, which ArchHub brings, and how far each one is.

Founder REQ-d93822ef04: nobody finds out that something is missing or installs it by hand. His own program is always used
and never replaced; what he lacks is fetched by the one pinned downloader (daily_work_nodes) at first start: the agents'
tools first, then the large ones in the background. Agent programs come when he picks one. Downloads and whole folders on
disk are the state; nothing else is stored but which large tool he paused.

Agent programs he installed with npm stay npm's: it is asked for their version, and Update, Repair and Remove go to it.
"""
from __future__ import annotations

import errno
import http.client
import importlib.util
import io
import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError

from . import daily_work_nodes as pinned
from . import pdftoppm  # runs as its own command; imported so the app ships it

_LOG = logging.getLogger(__name__)
_HIDDEN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

# Publisher-owned package IDs; never interpolate a UI package name into a command.
PACKAGES = {'claude-code': '@anthropic-ai/claude-code', 'codex': '@openai/codex',
            'gemini-cli': '@google/gemini-cli', 'opencode': 'opencode-ai'}

# One row per program, in the order they arrive. 'file' is the program inside its folder, 'exe' its name on PATH and
# 'places' where its own installer puts it when he kept it off PATH.
PROGRAMS = {
    'git': {'name': 'Git', 'maker': 'Git for Windows', 'version': '2.56.1', 'exe': 'git', 'file': 'bin/cmd/git.exe',
            'about': 'Agents use it for commands and file versions.', 'places': (('ProgramFiles', 'Git/cmd/git.exe'),
                                                                                 ('LOCALAPPDATA', 'Programs/Git/cmd/git.exe'))},
    'node': {'name': 'Node', 'maker': 'Node.js', 'version': '24.23.0', 'exe': 'node', 'file': 'bin/*/node.exe',
             'about': 'Runs agent programs and tool servers.', 'places': (('ProgramFiles', 'nodejs/node.exe'),)},
    'uv': {'name': 'uv', 'maker': 'Astral', 'version': '0.14.0', 'exe': 'uv', 'file': 'bin/**/uv.exe',
           'about': 'Runs tool servers written in Python.', 'places': (('USERPROFILE', '.local/bin/uv.exe'),)},
    'gh': {'name': 'GitHub', 'maker': 'GitHub', 'version': '2.108.0', 'exe': 'gh', 'file': 'bin/**/gh.exe',
           'about': 'Lets agents work with GitHub after you sign in.', 'places': (('ProgramFiles', 'GitHub CLI/gh.exe'),)},
    'pwsh': {'name': 'PowerShell 7', 'maker': 'Microsoft', 'version': '7.7.1', 'exe': 'pwsh', 'file': 'bin/pwsh.exe',
             'about': 'Connects your Microsoft mailbox.', 'places': (('ProgramFiles', 'PowerShell/7/pwsh.exe'),)},
    'claude-code': {'name': 'Claude Code', 'maker': 'Anthropic', 'version': '2.1.358', 'runtime': 'claude', 'exe': 'claude',
                    'file': 'bin/claude.exe', 'places': (('USERPROFILE', '.local/bin/claude.exe'), ('APPDATA', 'npm/claude.cmd'))},
    'codex': {'name': 'Codex', 'maker': 'OpenAI', 'version': '0.180.0', 'exe': 'codex', 'file': 'bin/bin/codex.exe',
              'places': (('USERPROFILE', '.codex/.sandbox-bin/codex.exe'), ('APPDATA', 'npm/codex.cmd'))},
    'gemini-cli': {'name': 'Gemini CLI', 'maker': 'Google', 'version': '0.74.1', 'runtime': 'gemini', 'exe': 'gemini',
                   'file': 'bin/gemini.cmd', 'places': (('APPDATA', 'npm/gemini.cmd'),)},
    # OpenCode's desktop app is another program: agents and chats start the command-line one.
    'opencode': {'name': 'OpenCode', 'maker': 'OpenCode', 'version': '1.19.6', 'exe': 'opencode', 'file': 'bin/**/opencode.exe',
                 'places': (('USERPROFILE', '.opencode/bin/opencode.exe'), ('APPDATA', 'npm/opencode.cmd'))},
    'whisper': {'name': 'Speech to text', 'maker': 'whisper.cpp', 'about': 'Works on this PC.', 'large': True},
    'ocr': {'name': 'Text from images', 'maker': 'RapidOCR', 'about': 'Works on this PC.', 'large': True},
    'meeting': {'name': 'Meeting assistant', 'maker': 'faster-whisper', 'about': 'Works on this PC.', 'large': True},
    # 'first_use': listed like the others, but fetched when something first needs it (or on his press).
    'ffmpeg': {'name': 'FFmpeg', 'maker': 'FFmpeg', 'about': 'Reads sound and video.', 'large': True, 'first_use': True},
    'ytdlp': {'name': 'yt-dlp', 'maker': 'yt-dlp', 'about': 'Fetches shared video links.', 'large': True, 'first_use': True},
    'ifc': {'name': 'IfcOpenShell', 'maker': 'IfcOpenShell', 'about': 'Reads and writes IFC models.', 'large': True,
            'first_use': True},
    'bcf': {'name': 'bcf-client', 'maker': 'IfcOpenShell', 'about': 'Reads and writes BCF issues.', 'large': True,
            'first_use': True},
}
BASE = ('git', 'node', 'uv', 'gh', 'pwsh')
AGENTS = tuple(PACKAGES)
LARGE = tuple(id for id, row in PROGRAMS.items() if row.get('large'))
# Package downloads pip makes itself (daily_work_nodes locks), measured 2026-12: the sizes shown and the room asked for.
_PIP_BYTES = {'meeting': 68_894_659, 'meeting-gpu': 1_251_481_950, 'ifc': 26_757_898, 'bcf': 284_524}
_ROOM = 4            # an archive, what it unpacks to and some air
_NPM_KEEP_S = 600    # npm's answer about his own installs is asked again after this
_WAIT_S = 900        # how long an action waits for a program on its way; the same as the downloader's own budget
FETCH_IN_TESTS = False  # a test profile never starts a real download by accident
ENVIRONMENT_KEY = 'Environment'  # HKCU: the user's own variables


class NotReady(ValueError):
    """The program an action needs isn't here and didn't arrive; the text says why. Nothing was started."""


class GoesWithout(NotReady):
    """He pressed Start without it: the action goes on, the program still arrives."""


class Cancelled(NotReady):
    """He cancelled the action, or stopped it, while it waited."""


class _Stopped(Exception):
    """He pressed Pause or Cancel."""


# ------------------------------------------------------------------ what is here --
def _is_ours(path) -> bool:
    return os.path.normcase(os.path.abspath(str(path))).startswith(os.path.normcase(str(pinned.runtimes_root())) + os.sep)


def _his_folders():
    """His PATH without what ArchHub added: as this process got it, then as Windows holds it now, so a program he installs
    while ArchHub is open is found at once."""
    parts = os.environ.get('PATH', '').split(os.pathsep) + _saved_path()
    return list(dict.fromkeys(part for part in parts if part and not _is_ours(part)))


def _environment_keys():
    """Where Windows holds PATH: for everybody on this PC, then for him."""
    import winreg
    everybody = (winreg.HKEY_LOCAL_MACHINE, r'SYSTEM\CurrentControlSet\Control\Session Manager\Environment')
    return [*([everybody] if ENVIRONMENT_KEY == 'Environment' else []), (winreg.HKEY_CURRENT_USER, ENVIRONMENT_KEY)]


def _saved_path():
    if not _may_write_user_path():
        return []
    import winreg
    parts = []
    for hive, name in _environment_keys():
        try:
            with winreg.OpenKey(hive, name) as key:
                held = winreg.QueryValueEx(key, 'Path')[0]
        except OSError:  # no such variable: nothing to add
            continue
        parts += os.path.expandvars(held).split(';') if isinstance(held, str) else []
    return parts


def _his_which(name):
    return shutil.which(name, path=os.pathsep.join(_his_folders()))


def _his(id):
    """The copy he has, on PATH or where its own installer puts it; None when he has none."""
    row = PROGRAMS[id]
    found = _his_which(row['exe'])
    for base, place in () if found else row['places']:
        beside = Path(os.environ.get(base) or '?', place)
        if beside.is_file():
            found = str(beside)
            break
    if id == 'node' and found and not (shutil.which('npm', path=str(Path(found).parent)) or _his_which('npm')):
        return None  # Node without npm can't start the tool servers agents use
    return found


def his_bash():
    """Git's own bash beside his Git, or another bash on PATH; the one in System32 is Linux (WSL), not Git's."""
    git = _his('git')
    for root in Path(git).parents[1:3] if git else ():
        if (root / 'bin' / 'bash.exe').is_file():
            return str(root / 'bin' / 'bash.exe')
    for folder in _his_folders():
        if not re.search(r'(?i)[\\/](system32|sysnative|windowsapps)[\\/]*$', folder) and Path(folder, 'bash.exe').is_file():
            return str(Path(folder, 'bash.exe'))
    return None


def _runtime(id) -> str:
    if id == 'opencode' and os.name == 'nt':
        import ctypes
        if not ctypes.windll.kernel32.IsProcessorFeaturePresent(40):  # PF_AVX2_INSTRUCTIONS_AVAILABLE
            return 'opencode-baseline'
    return PROGRAMS[id].get('runtime', id)


def _inside(home, id):
    """The program in one folder ArchHub brought; a folder without ready.json is not whole."""
    if not (home / 'ready.json').is_file():
        return None
    found = next(home.glob(PROGRAMS[id]['file']), None)
    if id == 'gemini-cli' and found and not (found.parent / 'node.exe').is_file():
        return None
    return str(found) if found else None


def _newest(id):
    """The copy of the version this ArchHub pins."""
    return _inside(pinned.runtime_home(_runtime(id)), id)


def _ours(id):
    """The copy ArchHub brought: this version's, and until that one is whole the earlier one, so an update never leaves the
    agents without it."""
    earlier = lambda: sorted(pinned.old_homes(_runtime(id)), key=lambda home: (home / 'ready.json').stat().st_mtime, reverse=True)
    return _newest(id) or next(filter(None, (_inside(home, id) for home in earlier())), None)


def program(id):
    """The program to start: his own copy first, then the one ArchHub brought; None while neither is here, and for the
    large tools, which run inside ArchHub."""
    return None if id in LARGE else _his(id) or _ours(id)


def _parts(id):
    """A large tool's pieces: (kind, name). The meeting tools need more on a PC with an NVIDIA card."""
    if id == 'whisper':
        from .whatsapp_link import WHATSAPP_LINK_NODE
        models = dict.fromkeys(('base-q5_1', WHATSAPP_LINK_NODE['params']['voice_model']))  # recordings, voice notes
        return [('runtime', 'whisper'), *(('whisper-model', name) for name in models)]
    if id == 'meeting':
        gpu = _nvidia()
        return [('runtime', 'meeting'), *([('runtime', 'meeting-gpu')] if gpu else []),
                ('meeting-model', 'large-v3-turbo' if gpu else 'small')]
    return [('runtime', _runtime(id))]


_NVIDIA = []


def _nvidia():
    if not _NVIDIA:
        try:
            _NVIDIA.append(pinned._has_nvidia(10))
        except (OSError, subprocess.SubprocessError):
            _NVIDIA.append(False)
    return _NVIDIA[0]


def _files(part):
    """[(file, bytes)] a piece downloads itself, and whether it is whole."""
    kind, name = part
    root = pinned.runtimes_root()
    if kind == 'whisper-model':
        row = pinned.WHISPER_MODELS[name]
        file = root / 'whisper-models' / Path(row['url']).name
        return [(file, row['bytes'])], file.is_file()
    if kind == 'meeting-model':
        rows = [(root / 'meeting-models' / name / file, size) for file, size, _sha in pinned.MEETING_MODELS[name][2]]
        return rows, all(file.is_file() for file, _size in rows)
    if name == 'whisper' and pinned.bundled_speech():
        return [], True  # it came with the installer: nothing of it downloads
    return ([(root / 'downloads' / Path(row['url']).name, row['bytes']) for row in pinned.RUNTIMES[name]['files']],
            (pinned.runtime_home(name) / 'ready.json').is_file())


def _lacks(id) -> str:
    """Why a program can't work here whatever ArchHub brings; '' when nothing stands in the way."""
    return (pinned.speech_lacks() if id == 'whisper'
            else pinned.tool_lacks(PROGRAMS[id]['name']) if id in ('ocr', 'meeting') else '')


def _here(id) -> bool:
    if id in LARGE:
        return not _lacks(id) and all(_files(part)[1] for part in _parts(id))
    return bool(program(id)) and (id != 'git' or bool(his_bash() or _ours('git')))


def _wanted(id) -> bool:
    """True when a start of ArchHub brings this one: a tool that is missing or has a newer pin; an agent program only once
    he picked it, which an earlier copy or a download cut off by closing the app shows."""
    if PROGRAMS[id].get('first_use'):  # only finishes a download a closed app cut off
        return not _here(id) and any(file.with_name(file.name + '.part').is_file()
                                     for part in _parts(id) for file, _size in _files(part)[0])
    if id in LARGE:
        return not _lacks(id) and not _here(id)
    if _newest(id):
        return False
    if id in AGENTS:
        return not _his(id) and (bool(_ours(id)) or any(
            file.is_file() or file.with_name(file.name + '.part').is_file() for part in _parts(id) for file, _size in _files(part)[0]))
    return not (_his(id) and (id != 'git' or his_bash()))


def _bytes(id):
    """What is still to come, in bytes; None when only pip knows."""
    total = 0
    for part in _parts(id):
        files, whole = _files(part)
        if whole:
            continue
        packages = _PIP_BYTES.get(part[1], 0) if part[0] == 'runtime' else 0
        if part[0] == 'runtime' and pinned.RUNTIMES[part[1]]['lock'] and not packages:
            return None
        total += packages + sum(size for _file, size in files)
    return total


def _mb(count):
    return '{:,}'.format(max(1, round(count / 1_000_000))) if count else '0'


# ------------------------------------------------------------------ the one queue --
# id -> {'state', 'text', 'done', 'size', 'due', 'tries', 'stop', 'force', 'stuck', 'came', 'most', 'for': {one waiting call: its
# action}, 'may': the calls that can go on without it, 'without': those he let go on}; kept while a program is on its way, paused
# or refused. 'stuck': the last try failed and its maker has sent nothing new since. 'came' counts only bytes that were never
# here before ('most' per file), so a server that breaks off at the same place again and again is no progress. Two lanes, so a
# program he asks for never waits behind a large model.
_JOBS = {}
_CHANGED = threading.Condition(threading.RLock())
_LANES = {}


def _may_fetch() -> bool:
    return FETCH_IN_TESTS or not pinned.in_a_test()


def _paused_file():
    return pinned.runtimes_root() / 'paused.json'


def _paused() -> list:
    try:
        held = json.loads(_paused_file().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    return [id for id in held if id in PROGRAMS] if isinstance(held, list) else []


def _keep_paused(id, paused):
    """A large tool he paused or an agent program he cancelled stays that way after a restart."""
    from .canvas_documents import write_json_atomic
    write_json_atomic(_paused_file(), json.dumps([other for other in _paused() if other != id] + ([id] if paused else [])))


def start(id, *, force=False):
    """Bring one program in the background; a second call while it is on its way only wakes it."""
    if id not in PROGRAMS:
        raise ValueError('Choose a listed dependency and a supported operation.')
    if not _may_fetch():
        raise NotReady('%s is not on this PC, and this test profile downloads nothing.' % PROGRAMS[id]['name'])
    if _lacks(id):
        raise NotReady(_lacks(id))
    with _CHANGED:
        job = _JOBS.setdefault(id, {'state': 'Next in line', 'text': '', 'done': 0, 'size': None, 'due': 0, 'tries': 0,
                                    'stop': '', 'force': False, 'stuck': False, 'came': 0, 'most': {}, 'for': {},
                                    'may': set(), 'without': set()})
        if job['state'] in ('Failed', 'Paused', 'Waiting'):
            job.update(state='Next in line', text='', due=0, tries=0, stop='')
        job['force'] = job['force'] or force
        lane = 'large' if id in LARGE else 'programs'
        if lane not in _LANES:
            _LANES[lane] = threading.Thread(target=_lane, args=(lane,), name='archhub-programs-' + lane, daemon=True)
            _LANES[lane].start()
        _CHANGED.notify_all()


def _lane(lane):
    """Bring what is due, one at a time: first what an action waits for, then Git, which every agent needs for its commands,
    then the agent programs he picked, then the rest in order."""
    order = {id: place for place, id in enumerate(dict.fromkeys(('git', *AGENTS, *BASE, *LARGE)))}
    while True:
        with _CHANGED:
            mine = [id for id, job in _JOBS.items() if (id in LARGE) == (lane == 'large')
                    and job['state'] not in ('Failed', 'Paused')]
            if not mine:
                _LANES.pop(lane, None)
                return
            due = [id for id in mine if _JOBS[id]['due'] <= time.monotonic()]
            if not due:
                _CHANGED.wait(max(0.05, min(_JOBS[id]['due'] for id in mine) - time.monotonic()))
                continue
            id = min(due, key=lambda id: (not _JOBS[id]['for'], order[id]))
            job = _JOBS[id]
            job.update(state='Downloading', stop='')
        try:
            if _held_back(id, job):
                continue
            job['size'] = _bytes(id)
            _bring(id, job)
            use_brought_programs()  # before the waiting action goes on: it looks on PATH
            with _CHANGED:
                _JOBS.pop(id, None)
                _CHANGED.notify_all()
        except _Stopped:
            with _CHANGED:
                if job['stop'] == 'cancel':
                    _JOBS.pop(id, None)
                else:
                    job['state'] = 'Paused'
                _CHANGED.notify_all()
        except Exception as error:  # noqa: BLE001 - one program that fails says so in its row; the others go on
            _LOG.warning('%s: %s: %s', id, type(error).__name__, str(error)[:400])
            with _CHANGED:
                job.update(tries=job['tries'] + 1, stuck=True)
                job['state'], job['text'], again = _why(id, error, job['tries'])
                job['due'] = time.monotonic() + again
                _CHANGED.notify_all()


def _held_back(id, job):
    """Room on the drive for all. On a connection with a data limit only Git and what he asks for come; the rest waits for his
    press. A large tool also waits for the agents' tools."""
    def wait(state, text, seconds):
        with _CHANGED:
            if job['stop']:  # Pause or Cancel came during these checks: _bring stops at once
                return False
            job.update(state=state, text=text, due=time.monotonic() + seconds)
            _CHANGED.notify_all()
        return True
    name, size = PROGRAMS[id]['name'], _bytes(id)
    if id != 'git' and not job['force']:
        if _metered():
            return wait('Waiting', '%s%s waits because this connection has a data limit.'
                        % (name, ' is %s MB. It' % _mb(size) if size else ''), 900)
        with _CHANGED:
            if id in LARGE and any(other in _JOBS and _JOBS[other]['state'] != 'Failed' for other in BASE):
                return wait('Next in line', '', 5)
    root = pinned.runtimes_root()
    root.mkdir(parents=True, exist_ok=True)
    need, free = (size or 250_000_000) * _ROOM, shutil.disk_usage(root).free
    if free < need:
        text = 'Needs %s MB free on %s There is %s MB.' % (_mb(need), root.drive + '.', _mb(free))
        return wait('Waiting', text, 900) if id in LARGE and not job['force'] else wait('Failed', text, 0)
    return False


_LIMIT = {}  # {'at', 'metered'}: Windows' last answer, kept a minute because several programs ask in a row


def _metered() -> bool:
    if time.monotonic() - _LIMIT.get('at', -60) >= 60:
        _LIMIT.update(metered=_ask_metered(), at=time.monotonic())
    return _LIMIT['metered']


def _ask_metered(timeout_seconds=30) -> bool:
    """Windows' own answer about the connection; unknown counts as no limit (a cable, usually)."""
    shell = Path(os.environ.get('SystemRoot', r'C:\Windows'), 'System32/WindowsPowerShell/v1.0/powershell.exe')
    ask = ('[void][Windows.Networking.Connectivity.NetworkInformation,Windows,ContentType=WindowsRuntime];'
           '[Windows.Networking.Connectivity.NetworkInformation]::GetInternetConnectionProfile()'
           '.GetConnectionCost().NetworkCostType')
    try:
        said = subprocess.run([str(shell), '-NoProfile', '-NonInteractive', '-Command', ask], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=timeout_seconds, creationflags=_HIDDEN).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return False
    return said in ('Fixed', 'Variable')


def _bring(id, job):
    seen = {'before': 0, 'held': 0, 'size': 0}

    def told(held, size):
        if job['stop']:
            raise _Stopped()
        if size != seen['size']:  # the next file of the same tool
            seen['before'] += seen['size']
            seen['size'] = size
        seen['held'] = held
        with _CHANGED:
            new = held > job['most'].get(size, 0)
            if new:
                job['stuck'], job['came'], job['most'][size] = False, job['came'] + 1, held
            job['done'] = seen['before'] + held
            job['state'] = 'Setting up' if held >= size else 'Downloading'
            if new and held < size and job['text'] == _OFFLINE:
                job['tries'] = 0

    if id == 'gemini-cli':
        pinned.ensure_runtime('node', told=told)  # its own Node: an older one on this PC can't run it
    for kind, name in _parts(id):
        if job['stop']:
            raise _Stopped()
        if kind == 'whisper-model':
            pinned.ensure_whisper_model(name, told=told)
        elif kind == 'meeting-model':
            pinned.ensure_meeting_model(name, told=told)
        else:
            if pinned.RUNTIMES[name]['lock']:
                job['state'] = 'Setting up'  # pip downloads and installs in one go
            pinned.ensure_runtime(name, told=told)
    if id == 'gemini-cli':
        beside = pinned.runtime_home('gemini') / 'bin' / 'node.exe'
        if not beside.is_file():
            node = _ours('node')
            try:
                os.link(node, beside)
            except OSError:
                shutil.copyfile(node, beside)
    if not (_here(id) if id in LARGE else _newest(id)):  # an earlier copy that still works is not this one
        raise RuntimeError('%s arrived but its program is not in the folder' % PROGRAMS[id]['name'])


_OFFLINE = 'Waiting for the internet. Continues by itself.'
_DAMAGED = 'The download was damaged and was removed. ArchHub gets it again.'


def _why(id, error, tries):
    """(state, what the row says, seconds until the next try)."""
    name, maker = PROGRAMS[id]['name'], PROGRAMS[id]['maker']
    again = time.strftime('%H:%M', time.localtime(time.time() + 300))
    if re.search(r'Error 407|failed: 407|407 Proxy', str(error)):  # said by the server, by a tunnel, or by pip in words
        return 'Waiting', ('Your network asks for a sign-in (proxy) before a download, and ArchHub does not have one. Ask your '
                           'IT to allow downloads from %s, or use another network. ArchHub tries again at %s.' % (maker, again)), 300
    if isinstance(error, HTTPError):
        return 'Waiting', '%s did not answer. ArchHub tries again at %s.' % (maker, again), 300
    if isinstance(error, ValueError):
        return (('Waiting', _DAMAGED, 5) if tries < 3 else
                ('Failed', 'The file from %s is not the one ArchHub expects, so it was not used.' % maker, 0))
    code = getattr(error, 'winerror', None)
    if code in (112, 39) or getattr(error, 'errno', None) == errno.ENOSPC:
        return 'Failed', 'The drive is full. Make room, then try again.', 0
    if code in (225, 1260, 4551) or isinstance(error, PermissionError):  # virus scanner, office policy, a file held open
        return ('Waiting', 'Setting up', 15) if tries < 3 else ('Failed', 'Windows or your office blocked %s.' % name, 0)
    if isinstance(error, (OSError, http.client.HTTPException)) or re.search(
            r'(?i)getaddrinfo|connection|timed out|resolve|network|retries', str(error)):  # pip says it in words
        return 'Waiting', _OFFLINE, min(60, 5 * tries)
    return ('Waiting', 'Setting up again.', 30) if tries < 3 else ('Failed', '%s could not be set up.' % name, 0)


def can_bring() -> bool:
    return _may_fetch()


def need(id, action, *, seconds=_WAIT_S, stopped=lambda: False, patient=True, optional=False):
    """The program an action needs. Not here yet: bring it, show the action as waiting, and go on by itself. It gives up only
    after `seconds` in which nothing new arrived, for this program or for one before it in the line. Not patient: it gives up as
    soon as the row says that it can't come now. Optional: he is offered to start without it (GoesWithout)."""
    name = PROGRAMS[id]['name']
    if _here(id):
        found = program(id)
        if found and not shutil.which(PROGRAMS[id]['exe']):  # brought by the app after this process started
            use_brought_programs()
        return found
    start(id, force=True)
    until, last, seen, mine = time.monotonic() + seconds, '', None, object()  # two chats of one agent wait side by side
    with _CHANGED:
        if id in _JOBS:
            _JOBS[id]['for'][mine] = action
            _JOBS[id]['may'].update({mine} if optional else ())
        _CHANGED.notify_all()
        try:
            while time.monotonic() < until:
                job = _JOBS.get(id)
                if job is None:
                    if _here(id):
                        return program(id)
                    raise Cancelled('%s did not start: %s was cancelled. Nothing was changed.' % (action, name))
                last = job['text']
                held = {other: row['came'] for other, row in _JOBS.items()}
                if held != seen:
                    seen, until = held, time.monotonic() + seconds
                if mine in job['without'] and not stopped():
                    raise GoesWithout('%s starts without %s, which still finishes downloading.' % (action, name))
                if stopped() or mine not in job['for']:
                    raise Cancelled('%s was cancelled. %s still finishes downloading.' % (action, name))
                if job['state'] == 'Failed' or job['stuck'] and not patient:
                    raise NotReady('%s did not start: %s Nothing was changed.' % (action, job['text']))
                _CHANGED.wait(0.5)
        finally:
            if id in _JOBS:
                _JOBS[id]['for'].pop(mine, None)
                _JOBS[id]['may'].discard(mine)
                _JOBS[id]['without'].discard(mine)
    raise NotReady('%s did not start: %s is not on this PC yet. %s' % (action, name, last or 'It is still downloading.'))


def first_use(id, action):
    """Before something uses a program that comes on first use: bring it through the one queue, so its row shows it."""
    if can_bring() and not _here(id):
        need(id, action)


def git_bash(action):
    """Git's bash for an action, never the Linux one in System32."""
    found = his_bash()
    if found:
        return found
    need('git', action)
    return his_bash() or str(Path(_ours('git')).parents[1] / 'bin' / 'bash.exe')


def shell_first(action, agent, *, stopped=lambda: False):
    """Before an agent starts: Git, so its commands have a shell. One ArchHub brings (agent: its program, None while it isn't
    here yet) waits for Git. His own waits only while this PC has no bash at all and Git is really arriving: offline, blocked,
    behind a proxy or without an answer it starts at once, as it did without ArchHub, and Git goes on in the background. While
    either waits he can press Start without Git: agents then use the PowerShell that is part of Windows."""
    his = bool(agent) and not _is_ours(agent)
    if his and his_bash():
        return
    try:
        need('git', action, stopped=stopped, patient=not his, optional=True)
    except Cancelled:
        raise
    except GoesWithout as chosen:
        _LOG.info('%s', chosen)
    except NotReady as failed:
        if not his:
            raise
        _LOG.info('%s goes on without Git: %s', action, str(failed)[:300])


# --------------------------------------------------------------- how agents find them --
_PATHS = threading.RLock()  # the start, a finished download and a change he makes can come together


def use_brought_programs():
    """Put what ArchHub brought at the END of PATH: for ArchHub and all it starts, and for agents opened outside it. Only a
    program he doesn't have is added, so his own copy, also one he installs later, always wins."""
    with _PATHS:
        _put_on_path()


def _npm_folder():
    """Where the npm that ArchHub brought puts what he installs for himself; [] when he has his own Node. The folder is his:
    it stays on PATH and on the drive after an uninstall. npx also wants it to exist."""
    if _his('node') or not _ours('node') or not os.environ.get('APPDATA'):
        return []
    folder = Path(os.environ['APPDATA'], 'npm')
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as refused:
        _LOG.warning('npm folder: %s', type(refused).__name__)
        return []
    return [str(folder)]


def _pdf_command():
    """There only while it really starts on this PC (_set_up_pdf_command)."""
    return pinned.runtimes_root() / 'commands' / 'pdftoppm.exe'


# Windows' answers for a program it or the office does not let run: virus scanner, group policy, Smart App Control.
_BLOCKED = (225, 1260, 4551)
_PDF = {'blocked': False}  # why the last start failed, for the row
_ONE_PAGE = (b'%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/MediaBox[0 0 72 72]/Count 1/Kids[3 0 R]>>'
             b'endobj\n3 0 obj<</Type/Page/Parent 2 0 R/Resources<<>>>>endobj\ntrailer<</Size 4/Root 1 0 R>>\n%%EOF\n')


def _set_up_pdf_command(timeout_seconds=120):
    """Make the command, then draw one small page with it. One that Windows does not let start, or that draws nothing, goes away
    again: agents don't find a command that can't work, and the row says what is missing. Tried again at every start and by
    Check all."""
    _PDF['blocked'] = False
    page, picture = (_pdf_command().with_name('check-%d.%s' % (os.getpid(), kind)) for kind in ('pdf', 'png'))
    try:
        _make_pdf_command()
        page.write_bytes(_ONE_PAGE)
        done = subprocess.run([str(_pdf_command()), '-png', '-singlefile', str(page), str(picture.with_suffix(''))],
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout_seconds, creationflags=_HIDDEN)
        works = done.returncode == 0 and picture.is_file()
        if not works:
            _LOG.warning('pdftoppm: exit %d', done.returncode)
    except (OSError, AttributeError, subprocess.SubprocessError) as failed:  # no pip here, a full drive, blocked, or no answer
        works, _PDF['blocked'] = False, getattr(failed, 'winerror', None) in _BLOCKED
        _LOG.warning('pdftoppm: %s %s', type(failed).__name__, getattr(failed, 'winerror', ''))
    for file in (page, picture, *(() if works else (_pdf_command(),))):
        try:
            file.unlink(missing_ok=True)
        except OSError as held:  # open in a scanner or in an agent: the next start takes it away
            _LOG.warning('%s stays: %s', file.name, type(held).__name__)
    return works


def _pdf_text():
    """What Claude Code can't do here while no pdftoppm works; '' when one does."""
    if _his_which('pdftoppm') or _pdf_command().is_file():
        return ''
    return 'It can\'t read single pages of a PDF, because %s. Whole PDFs work.' % (
        'Windows or your office blocked the command pdftoppm' if _PDF['blocked'] else 'the command pdftoppm does not start here')


def _make_pdf_command():
    """pdftoppm.exe, made the way pip makes a command: its small launcher (part of pip, already here), the Python to start, and
    what to run. Made again when the app's own place changed; an open one stays until the next start."""
    from .workshop_config import console_python
    launcher = Path(importlib.util.find_spec('pip').origin).with_name('_vendor') / 'distlib' / 't64.exe'
    held = io.BytesIO()
    with zipfile.ZipFile(held, 'w') as bundle:
        bundle.writestr(zipfile.ZipInfo('__main__.py'),
                        'import runpy\nrunpy.run_path(%r, run_name="__main__")\n' % str(Path(pdftoppm.__file__).resolve()))
    body = b'%s#!"%s" -I -B\n%s' % (launcher.read_bytes(), str(console_python(sys.executable)).encode('utf-8'), held.getvalue())
    target = _pdf_command()
    if target.is_file() and target.read_bytes() == body:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    fresh = target.with_name('pdftoppm.new')
    fresh.write_bytes(body)
    os.replace(fresh, target)


def _put_on_path():
    his_npm, beside, ours = _npm_folder(), [], []
    for id, row in PROGRAMS.items():
        if 'file' not in row:
            continue
        his = _his(id)
        if his and not _his_which(row['exe']):
            beside.append(str(Path(his).parent))  # installed, but he kept it off PATH: only ArchHub's own children see it
        elif not his and _ours(id):
            ours.append(str(Path(_ours(id)).parent))
    if _pdf_command().is_file() and not _his_which('pdftoppm'):
        ours.append(str(_pdf_command().parent))
    os.environ['PATH'] = os.pathsep.join(dict.fromkeys([*_his_folders(), *his_npm, *beside, *ours]))
    named = os.environ.get('CLAUDE_CODE_GIT_BASH_PATH')
    if _ours('git') and not his_bash() and (not named or _is_ours(named)):
        # Claude Code looks beside the first git.exe; a Git of his without bash would leave it with none.
        os.environ['CLAUDE_CODE_GIT_BASH_PATH'] = str(Path(_ours('git')).parents[1] / 'bin' / 'bash.exe')
    if _may_write_user_path():
        _write_user_path(ours, his_npm)


def _watch_path(going=lambda: True):
    """Whenever Windows' variables change, put ours after his again, so a program he installs wins at once, also outside
    ArchHub. Windows wakes it; until then it costs nothing. It asks for the next change before it looks at this one, so one
    that comes meanwhile wakes it again."""
    import ctypes
    import winreg
    kernel, registry = ctypes.WinDLL('kernel32'), ctypes.WinDLL('advapi32')
    kernel.CreateEventW.restype = ctypes.c_void_p
    changed = ctypes.c_void_p(kernel.CreateEventW(None, False, False, None))
    keys = []
    try:
        for hive, name in _environment_keys():
            keys.append(winreg.OpenKey(hive, name, 0, winreg.KEY_NOTIFY))
        while going():
            for key in keys:
                refused = registry.RegNotifyChangeKeyValue(ctypes.c_void_p(int(key)), 0, 0x4, changed, 1)  # 0x4: a value was set
                if refused:
                    raise OSError(refused, 'RegNotifyChangeKeyValue')
            use_brought_programs()
            if kernel.WaitForSingleObject(changed, 0xFFFFFFFF):
                raise OSError('the wait ended')
    except OSError as failed:
        _LOG.warning('PATH is not watched: %s', failed)
    finally:
        for key in keys:
            key.Close()
        kernel.CloseHandle(changed)


def _may_write_user_path() -> bool:
    return os.name == 'nt' and (not pinned.in_a_test() or ENVIRONMENT_KEY != 'Environment')


def _write_user_path(folders, his_new=()):
    """The user's PATH with exactly these folders of ours after his own entries; his_new become his own when he lacks them.
    His text, its length and its kind (REG_EXPAND_SZ or REG_SZ) stay; without folders our entries are gone."""
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, ENVIRONMENT_KEY, 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
        try:
            held, kind = winreg.QueryValueEx(key, 'Path')
        except FileNotFoundError:
            held, kind = None, winreg.REG_EXPAND_SZ
        if held is not None and (not isinstance(held, str) or kind not in (winreg.REG_SZ, winreg.REG_EXPAND_SZ)):
            return False  # not a PATH we understand: left alone
        his = ';'.join(part for part in (held or '').split(';') if not (part and '%' not in part and _is_ours(part)))
        same = lambda part: os.path.normcase(os.path.expandvars(part)).rstrip('\\')
        there = {same(part) for part in his.split(';')}
        wanted = ';'.join([*([his] if his else []), *(part for part in his_new if same(part) not in there), *folders])
        if wanted == (held or ''):
            return False
        if wanted:
            winreg.SetValueEx(key, 'Path', 0, kind, wanted)
        else:
            winreg.DeleteValue(key, 'Path')  # it held nothing but ours
    if ENVIRONMENT_KEY == 'Environment':
        import ctypes
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, 'Environment', 2, 1000, None)  # new programs see it
    return True


def forget_user_path() -> bool:
    """Uninstall: only ArchHub's own entries leave the user's PATH."""
    return _may_write_user_path() and _write_user_path([])


def _remove_ours(id):
    """An agent program ArchHub brought goes again, with an earlier version of it: its own folders under runtimes only."""
    now = pinned.runtime_home(_runtime(id))
    running = _running()
    for home in ([now] if now.is_dir() else []) + pinned.old_homes(_runtime(id)):
        if running is None or any(_within(home, exe) for exe, _named in running) or not _put_aside(home):
            raise ValueError('%s is open. Close it, then remove it.' % PROGRAMS[id]['name'])
    use_brought_programs()
    _clear_aside()


def _running():
    """[(its program, every folder its environment names)] of all processes; None when that can't be read. Windows keeps the
    environment of a program of an administrator to itself: there only the program is known."""
    try:
        import psutil
        return [(os.path.normcase(p.info.get('exe') or ''), os.path.normcase('|'.join((p.info.get('environ') or {}).values())))
                for p in psutil.process_iter(['exe', 'environ'])]
    except (ImportError, OSError) as unread:
        _LOG.warning('running programs not read: %s', type(unread).__name__)
        return None


def _within(home, text) -> bool:
    return os.path.normcase(str(home)) + os.sep in text


def _put_aside(home) -> bool:
    """Move a folder away before it is deleted: Windows refuses while a file in it is open, so nothing is half gone. It allows
    it while a program from it only runs, so _running is asked first."""
    try:
        os.replace(home, home.with_name('removing-%s-%d' % (home.name, time.time_ns())))
    except OSError:
        return False
    return True


def _clear_aside():
    for left in pinned.runtimes_root().glob('removing-*'):
        shutil.rmtree(left, ignore_errors=True)


def _clear_earlier():
    """Folders of earlier versions go once this version's is whole and nothing uses them: no program from one runs, and no
    terminal or other program that was opened before still has it on its PATH. Else it waits for a later start."""
    earlier = [home for name in pinned.RUNTIMES if (pinned.runtime_home(name) / 'ready.json').is_file()
               for home in pinned.old_homes(name)]
    running = _running() if earlier else []
    for home in earlier if running is not None else ():
        if not any(_within(home, exe) or _within(home, named) for exe, named in running):
            _put_aside(home)
    _clear_aside()


def remove_at_uninstall() -> bool:
    """Uninstall: ArchHub's entries leave the user's PATH, then the folder with everything it fetched goes. His own
    programs, what he installed with npm, settings and sessions are in other folders and stay. True when the folder is gone."""
    forget_user_path()
    if _may_fetch():
        shutil.rmtree(pinned.runtimes_root(), ignore_errors=True)
        forget_user_path()  # an ArchHub that was still open may have put them back meanwhile
    return not pinned.runtimes_root().exists()


def bring_at_start():
    """First start, and every start until all is here. Never stops the app: a failure is a row, not an error."""
    if not _may_fetch():
        return
    _set_up_pdf_command()
    use_brought_programs()
    if not pinned.in_a_test():
        threading.Thread(target=_watch_path, name='archhub-programs-path', daemon=True).start()
    paused = _paused()
    for id in PROGRAMS:
        if id not in paused and _wanted(id):
            start(id)
    _clear_earlier()


# ------------------------------------------------------------------ Settings, Dependencies --
def _processes():
    """Command line and memory of every running process."""
    import psutil
    return [(p.info.get('cmdline') or [], p.info.get('memory_info'))
            for p in psutil.process_iter(['cmdline', 'memory_info'])]


_NPM = {}   # {'at', 'answer', 'asking'}: npm's last answer, shared by every read of the page
_DISK = {}  # folder -> MB, counted once per whole folder
_SEEN = {}  # {'at', 'rows'}: the running programs, read at most every 5 s


def _disk_mb(folder):
    key = str(folder)
    if key not in _DISK:
        _DISK[key] = round(sum(p.stat().st_size for p in Path(folder).rglob('*') if p.is_file() and not p.is_symlink())
                           / 1048576, 1) if Path(folder).is_dir() else 0
    return _DISK[key]


def _npm_program():
    """npm: his own, or the one ArchHub brought once he installed something with it."""
    name = 'npm.cmd' if os.name == 'nt' else 'npm'
    found = _his_which(name)
    if not found and _ours('node') and Path(os.environ.get('APPDATA') or '?', 'npm', 'node_modules').is_dir():
        found = str(Path(_ours('node')).parent / name)
    return found


class ManagedDependencies:
    def __init__(self, *, run=None, find=None, timeout_seconds=180):
        self.run = run or self._run
        self.asked = run is not None  # an injected npm answers at once
        self.timeout_seconds = timeout_seconds
        self.find = find or (lambda exe: _his(next(id for id in AGENTS if PROGRAMS[id]['exe'] == exe)))

    def _run(self, args):
        npm = _npm_program()
        if not npm:
            raise ValueError('This tool was not installed by ArchHub. Update or remove it with the program that installed it.')
        try:
            result = subprocess.run([npm, *args], capture_output=True, text=True,
                                    encoding='utf-8', errors='replace', timeout=self.timeout_seconds,
                                    creationflags=(subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS) if os.name == 'nt' else 0)
        except (OSError, subprocess.TimeoutExpired):
            raise ValueError('The change could not be confirmed. Press Check all, then try again.') from None
        if result.returncode:
            raise ValueError('The change was refused: ' + result.stderr[-1500:])
        return result.stdout

    def _inventory(self):
        """npm's global root and what npm installed there. A profile where npm never installed a global package has
        no global folder yet; `npm ls --global` refuses that with ENOENT, but it simply means nothing is installed."""
        root = Path(self.run(['root', '--global']).strip())
        if not root.is_absolute():
            raise ValueError('The folder of your installed tools could not be read. Press Check all, then try again.')
        if not root.is_dir():
            return root, {}
        return root, json.loads(self.run(['ls', '--global', '--depth=0', '--json'])).get('dependencies', {})

    def _ask_npm(self):
        # The npm calls are independent network/disk reads: run together, one check is the slowest call, not their sum.
        with ThreadPoolExecutor(len(PACKAGES) + 1) as pool:
            inventory = pool.submit(self._inventory)
            views = {package: pool.submit(self.run, ['view', package, 'version', '--json']) for package in PACKAGES.values()}
            root, installed = inventory.result()
            return root, installed, {package: json.loads(view.result()) for package, view in views.items()}

    def _npm(self):
        """(root, installed, latest) from his npm, or None: he has none, it refused, or it has not answered yet. Its answer
        takes seconds, so it is asked in the background and the page never waits for it."""
        if self.asked:
            return self._ask_npm()
        if not _npm_program():
            return None

        def ask():
            try:
                answer = self._ask_npm()
            except (OSError, ValueError) as refused:
                _LOG.info('npm did not answer: %s', str(refused)[:300])
                answer = None
            _NPM.update(at=time.monotonic(), answer=answer, asking=None)
        with _CHANGED:
            if not _NPM.get('asking') and time.monotonic() - _NPM.get('at', -_NPM_KEEP_S) >= _NPM_KEEP_S:
                _NPM['asking'] = threading.Thread(target=ask, name='archhub-npm-inventory', daemon=True)
                _NPM['asking'].start()
        return _NPM.get('answer')

    def check(self):
        """The agent programs npm can hold (PACKAGES)."""
        return self._rows(AGENTS)

    def tools(self):
        """The other programs, beside those: Git, Node and the rest that agents use, and the ones inside ArchHub."""
        return self._rows([id for id in PROGRAMS if id not in PACKAGES])

    def listing(self):
        """Both lists, as the Settings page shows them."""
        return self._rows(PROGRAMS)

    def _rows(self, ids):
        npm = self._npm()
        if self.asked or time.monotonic() - _SEEN.get('at', -9) > 5:
            try:
                _SEEN['rows'] = _processes()
            except (ImportError, OSError):
                _SEEN['rows'] = None
            _SEEN['at'] = time.monotonic()
        return [self._row(id, npm, _SEEN['rows']) for id in ids]

    def _row(self, id, npm, processes):
        spec = PROGRAMS[id]
        package, large = PACKAGES.get(id, ''), id in LARGE
        root, installed, latest_versions = npm or (None, {}, {})
        held = installed.get(package, {}).get('version') if package else None
        if package:
            his = self.find(spec['exe'])
            his = his if his and not _is_ours(his) else None
        else:
            his = None if large else _his(id)
        ours = None if large else _ours(id)
        latest = (latest_versions.get(package) if his or held else None) or spec.get('version', '')
        here = _here(id) if large or id == 'git' else bool(his or ours)
        with _CHANGED:
            job = dict(_JOBS[id], **{'for': list(dict.fromkeys(_JOBS[id]['for'].values()))}) if id in _JOBS else None
        size = _mb(job['size']) if job and job['size'] else ''
        if held and not his and not ours:  # npm holds a package whose executable is gone: the one case Repair can fix
            state, text = 'Needs repair', 'Its program is missing'
        elif here and not job:
            state = 'Update ready' if his and held and held != latest else 'Ready'
            text = 'Using the one already on this PC' if his else ''
        elif job:
            state, text = job['state'], job['text']
            if state == 'Downloading':
                text = 'Downloading, %s of %s MB' % (_mb(job['done']), size) if size else 'Downloading'
            elif state == 'Paused':
                text = 'Paused at %s of %s MB' % (_mb(job['done']), size) if size else 'Paused'
            elif state in ('Setting up', 'Next in line'):
                text = ''  # what an earlier try said is over
        elif _lacks(id):
            state, text = 'Not available', _lacks(id)
        elif large and id in _paused():
            state, text = 'Paused', 'Paused'
        else:
            state = 'Not installed'
            text = '%s MB from %s' % (_mb(_bytes(id)), spec['maker']) if _bytes(id) else 'From ' + spec['maker']
            if spec.get('first_use'):
                text = 'Not here yet; comes the first time it is used. ' + text
        button = {'Not installed': ('Install', 'Get'), 'Update ready': ('Update', 'Update'), 'Needs repair': ('Repair', 'Repair'),
                  'Failed': ('Install', 'Retry'), 'Paused': ('Install', 'Continue'),
                  'Waiting': ('Install', 'Get now' if 'data limit' in text else 'Try now'),
                  'Next in line': ('Cancel', 'Cancel') if package else None,
                  'Downloading': ('Cancel', 'Cancel') if package else ('Pause', 'Pause') if large else None}.get(state)
        folder = pinned.runtimes_root() / Path(ours).relative_to(pinned.runtimes_root()).parts[0] if ours else None
        found = his or ours
        disk = 0
        if package and root and (root / package).is_dir():
            disk = _disk_mb(root / package)
        elif ours and not his:
            disk = _disk_mb(folder)
        elif large and here:
            disk = round(sum(_disk_mb(pinned.runtime_home(name)) for kind, name in _parts(id) if kind == 'runtime'), 1)
        named = [part.casefold() for part in (package, str(folder).replace('\\', '/') if ours else '') if part]
        ram = None if processes is None or not named else sum(
            m.rss for cmd, m in processes if m and any(part in arg.replace('\\', '/').casefold() for arg in cmd for part in named)) / 1048576
        return {'id': id, 'name': spec['name'], 'maker': spec['maker'],
                'group': 'Agents' if package else 'Works on this PC' if large else 'Tools your agents use',
                'version': held or (spec.get('version', '') if ours and not his and _newest(id) else 'External installation' if his else ''),
                'availableVersion': latest, 'diskMb': disk, 'ramMb': ram, 'state': state, 'detail': text,
                'progress': {'done': job['done'], 'size': job['size']} if job and job['size'] and state in ('Downloading', 'Setting up', 'Paused') else None,
                'button': {'action': button[0], 'label': button[1]} if button else None,
                'waitingFor': job['for'] if job else [], 'mayStartWithout': bool(job and job['may']),
                'removable': bool(held or package and ours and not his), 'checking': bool(package and _NPM.get('asking')),  # npm still answers: read again
                'description': ' '.join(part for part in (
                    _lacks(id) or spec.get('about') or 'From %s. You sign in with your own account.' % spec['maker'],
                    id == 'claude-code' and _pdf_text()) if part),
                'usedBy': ['BABOOM'] if package else ['Agents'] if not large else ['ArchHub'],
                'integrity': "The maker's own file, checked before use" if not his else 'Installed on this PC, not by ArchHub',
                'logs': [spec['name'] + ': ' + state + (', ' + text if text else ''),
                         'Program: ' + str(found) if found else 'Program not on this PC yet' if not large else 'Runs inside ArchHub']}

    def manage(self, id, action):
        if id not in PROGRAMS or action not in ('Check', 'Install', 'Update', 'Repair', 'Remove', 'Pause', 'Cancel', 'Start without'):
            raise ValueError('Choose a listed dependency and a supported operation.')
        name = PROGRAMS[id]['name']
        if action == 'Check':
            _NPM.pop('at', None)
            _DISK.clear()
            if _may_fetch() and not _pdf_command().is_file() and _set_up_pdf_command():
                use_brought_programs()
        elif action in ('Pause', 'Cancel', 'Start without'):
            self._hold(id, action)
        elif action == 'Install':
            if id in _paused():
                _keep_paused(id, False)
            if id in _JOBS or not _here(id):  # an update that waits, while the earlier copy still runs
                start(id, force=True)
        elif action == 'Remove' and id in AGENTS and _ours(id) and not self.find(PROGRAMS[id]['exe']):
            _remove_ours(id)
            _DISK.clear()
        else:  # Update, Repair, Remove: what npm installed for him is changed by npm; a vendor's own install never here
            package = PACKAGES.get(id)
            if not package or not _npm_program() and not self.asked or package not in self._inventory()[1]:
                raise ValueError('%s was not installed by npm. Update or remove it with the program that installed it.' % name)
            command = ['uninstall' if action == 'Remove' else 'install', '--global', package + ('' if action == 'Remove' else '@latest')]
            if action == 'Repair':
                command.append('--force')
            self.run(command)
            _NPM.clear()
            _DISK.clear()
            if not self.asked:
                _NPM.update(at=time.monotonic(), answer=self._ask_npm())
        rows = self.listing()
        row = next(r for r in rows if r['id'] == id)
        if action == 'Remove' and row['state'] != 'Not installed':
            raise ValueError('Another copy of %s is still on this PC.' % name)
        if action in ('Update', 'Repair') and row['state'] != 'Ready':
            raise ValueError('%s is not ready yet. Press Check all, then try again.' % name)
        return {'dependencies': rows, 'message': row['name'] + ': ' + (row['detail'] or row['state'])}

    @staticmethod
    def _hold(id, action):
        """Cancel lets go of the action that waits, else of the program he picked; Pause keeps what a large tool has; Start
        without lets an agent that waits for Git begin."""
        with _CHANGED:
            job = _JOBS.get(id)
            if job is None:
                return
            if action == 'Start without':  # only the calls that can; one that needs it goes on waiting
                job['without'].update(job['may'])
            elif action == 'Cancel' and job['for']:
                job['for'].clear()
            elif action == 'Pause' and id in LARGE:
                _keep_paused(id, True)
                job['stop'] = 'pause'
                if job['state'] in ('Next in line', 'Waiting'):
                    job['state'] = 'Paused'
            elif action == 'Cancel' and id in AGENTS:
                _keep_paused(id, True)
                job['stop'] = 'cancel'
                if job['state'] in ('Next in line', 'Waiting', 'Failed'):
                    _JOBS.pop(id, None)
            else:
                raise ValueError('%s is needed by your agents, so it goes on.' % PROGRAMS[id]['name'])
            _CHANGED.notify_all()
