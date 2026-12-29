"""REQ-d93822ef04: what agents need arrives by itself on a PC that has none of it. A local stand-in server and small
stand-in files; the makers' real downloads and a real clean PC are the job in .github/workflows/clean-pc.yml."""
from contextlib import contextmanager
import hashlib
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import os
from pathlib import Path
import re
import socket
import subprocess
import threading
import time
from types import SimpleNamespace
from urllib.error import HTTPError
from uuid import uuid4
import winreg
import zipfile

import pytest

from nodelang import daily_work_nodes as pinned
from nodelang import managed_dependencies as programs

BASE = ('git', 'node', 'uv', 'gh', 'pwsh')


class _Site(ThreadingHTTPServer):
    """The makers' download servers. asked: (file, first byte wanted). cut: end the answer once after that many bytes;
    breaks: end it there every time.
    gate holds every answer back, holds those of single files. refuse: a file -> the error code it is answered with."""
    daemon_threads = True

    def __init__(self):
        super().__init__(('127.0.0.1', 0), _Answer)
        self.files, self.asked, self.cut, self.breaks, self.refuse = {}, [], {}, {}, {}
        self.ranges, self.offline, self.gate, self.holds = True, False, threading.Event(), {}
        self.gate.set()

    def url(self, name):
        return 'http://127.0.0.1:%d/%s' % (self.server_address[1], name)

    def handle_error(self, request, client_address):
        pass  # a caller that stops half way is part of these tests

    def count(self, name):
        return sum(1 for file, _start in self.asked if file == name)


class _Answer(BaseHTTPRequestHandler):
    def do_GET(self):
        site, name = self.server, self.path.lstrip('/')
        wanted = re.fullmatch(r'bytes=(\d+)-', self.headers.get('Range') or '')
        start = int(wanted[1]) if wanted else 0
        site.asked.append((name, start))
        site.holds.get(name, site.gate).wait(60)
        self.close_connection = True
        if site.offline:
            return  # the line goes dead without an answer
        if name in site.refuse:
            self.send_error(site.refuse[name])
            return
        body = site.files[name]
        if start and site.ranges:
            if start >= len(body):
                self.send_error(416)
                return
            self.send_response(206)
            self.send_header('Content-Range', 'bytes %d-%d/%d' % (start, len(body) - 1, len(body)))
        else:
            start = 0
            self.send_response(200)
        self.send_header('Content-Length', str(len(body) - start))
        self.end_headers()
        self.wfile.write(body[start:site.cut.pop(name, site.breaks.get(name, len(body)))])

    def log_message(self, *_args):
        pass


def _zip(files):
    held = io.BytesIO()
    with zipfile.ZipFile(held, 'w') as bundle:
        for name, text in files.items():
            bundle.writestr(name, text)
    return held.getvalue()


STAND_INS = {
    'git': {'cmd/git.exe': 'git', 'bin/bash.exe': 'bash'},
    'node': {'node-v1/node.exe': 'node', 'node-v1/npm.cmd': 'npm', 'node-v1/npx.cmd': 'npx', 'node-v1/node_modules/npm/bin/npm-cli.js': 'npm'},
    'uv': {'uv.exe': 'uv'}, 'gh': {'bin/gh.exe': 'gh'}, 'pwsh': {'pwsh.exe': 'pwsh'},
    'claude': {'claude.exe': 'claude'}, 'codex': {'bin/codex.exe': 'codex'},
    'gemini': {'gemini.js': 'gemini', 'gemini.cmd': 'gemini'},
    'opencode': {'opencode.exe': 'opencode'}, 'opencode-baseline': {'opencode.exe': 'opencode'},
    'whisper': {'whisper-cli.exe': 'whisper'}, 'ocr': {'ocr.txt': 'ocr'},
}


@pytest.fixture
def site():
    served = _Site()
    threading.Thread(target=served.serve_forever, daemon=True).start()
    yield served
    served.gate.set()
    served.shutdown()
    served.server_close()


@pytest.fixture
def clean_pc(site, tmp_path, monkeypatch):
    """A PC with nothing but Windows, a registry key of its own instead of the user's, and stand-in downloads."""
    windows = Path(os.environ['SystemRoot'])
    monkeypatch.setenv('PATH', os.pathsep.join([str(windows / 'System32'), str(windows)]))
    monkeypatch.setenv('ProgramFiles', str(tmp_path / 'Program Files'))
    monkeypatch.setenv('APPDATA', str(tmp_path / 'Roaming'))
    monkeypatch.setenv('CLAUDE_CODE_GIT_BASH_PATH', '')
    monkeypatch.delenv('CLAUDE_CODE_GIT_BASH_PATH')
    key = 'Software\\ArchHubTest-' + uuid4().hex
    monkeypatch.setattr(programs, 'ENVIRONMENT_KEY', key)
    monkeypatch.setattr(programs, 'FETCH_IN_TESTS', True)
    monkeypatch.setattr(programs, '_metered', lambda: False)
    monkeypatch.setattr(programs, '_parts', lambda id: [('runtime', programs._runtime(id))])
    monkeypatch.setattr(pinned, 'WHISPER_NEEDS', ())  # whatever this machine has
    monkeypatch.setattr(pinned, 'TOOL_NEEDS', ())
    for name, files in STAND_INS.items():
        body = _zip(files)
        site.files[name + '.zip'] = body
        written = {file.replace('node-v24.23.0-win-x64', 'node-v1'): text
                   for file, text in pinned.RUNTIMES[name].get('write', {}).items()} if name == 'node' else {}
        monkeypatch.setitem(pinned.RUNTIMES, name, {'lock': '', 'write': written, 'files': [
            {'url': site.url(name + '.zip'), 'sha256': hashlib.sha256(body).hexdigest(), 'bytes': len(body), 'unzip': 'bin'}]})
    programs._JOBS.clear()
    yield SimpleNamespace(site=site, key=key, owner=programs.ManagedDependencies())
    with programs._CHANGED:
        for job in programs._JOBS.values():
            job['stop'] = 'cancel'
        programs._JOBS.clear()
        programs._CHANGED.notify_all()
    for gate in (site.gate, *site.holds.values()):
        gate.set()
    _until(lambda: not programs._LANES)
    for name in ('Path',):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_WRITE) as held:
                winreg.DeleteValue(held, name)
        except FileNotFoundError:
            pass
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
    except FileNotFoundError:
        pass


def _until(true, seconds=60):
    end = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < end, 'it did not happen in time'
        time.sleep(0.05)


def _row(pc, id):
    return next(row for row in pc.owner.listing() if row['id'] == id)


def _set_user_path(key, text, kind=winreg.REG_EXPAND_SZ):
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_WRITE) as held:
        winreg.SetValueEx(held, 'Path', 0, kind, text)


def _user_path(key):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as held:
            return winreg.QueryValueEx(held, 'Path')
    except FileNotFoundError:
        return None


def _his(tmp_path, monkeypatch, *names, first=True):
    """A program of his own on PATH."""
    folder = tmp_path / 'his tools'
    folder.mkdir(exist_ok=True)
    for name in names:
        (folder / name).write_text('his', encoding='utf-8')
    parts = [str(folder), os.environ['PATH']]
    monkeypatch.setenv('PATH', os.pathsep.join(parts if first else parts[::-1]))
    return folder


# ------------------------------------------------------------------ the downloader --
def test_a_download_that_breaks_goes_on_from_the_same_byte(site, tmp_path):
    body = os.urandom(3 << 20)
    site.files['tool.bin'], site.cut['tool.bin'] = body, (2 << 20) + 5000
    target, digest = tmp_path / 'get' / 'tool.bin', hashlib.sha256(body).hexdigest()
    with pytest.raises((OSError, HTTPException)):
        pinned.fetch(site.url('tool.bin'), digest, len(body), target)
    held = target.with_name('tool.bin.part').stat().st_size
    assert held >= 2 << 20 and not target.exists()
    heard = []
    assert pinned.fetch(site.url('tool.bin'), digest, len(body), target, told=lambda done, size: heard.append((done, size))) == target
    assert site.asked == [('tool.bin', 0), ('tool.bin', held)]
    assert target.read_bytes() == body and not target.with_name('tool.bin.part').exists()
    assert heard[0] == (held, len(body)) and heard[-1] == (len(body), len(body))


@pytest.mark.parametrize('changed', ['the server cannot go on', 'the file is another one now'])
def test_a_download_that_cannot_go_on_starts_anew(site, tmp_path, changed):
    body, target = os.urandom(1 << 20), tmp_path / 'tool.bin'
    site.files['tool.bin'] = body
    if changed == 'the server cannot go on':
        site.ranges, kept = False, body[:5000]
    else:
        kept = b'x' * 5000
    target.with_name('tool.bin.part').write_bytes(kept)
    pinned.fetch(site.url('tool.bin'), hashlib.sha256(body).hexdigest(), len(body), target)
    assert target.read_bytes() == body


@pytest.mark.parametrize('wrong', ['checksum', 'larger', 'smaller'])
def test_a_file_that_is_not_the_pinned_one_leaves_nothing(site, tmp_path, wrong):
    body, target = os.urandom(20000), tmp_path / 'get' / 'tool.bin'
    site.files['tool.bin'] = body
    digest = hashlib.sha256(body).hexdigest() if wrong != 'checksum' else '0' * 64
    size = len(body) + {'checksum': 0, 'larger': -10, 'smaller': 10}[wrong]
    with pytest.raises(ValueError, match=wrong):
        pinned.fetch(site.url('tool.bin'), digest, size, target)
    assert not list(target.parent.glob('*'))


def test_a_start_after_a_cut_off_unpacking_has_no_half_program(clean_pc):
    home = pinned.runtime_home('uv')
    half = home.with_name(home.name + '.building')
    (half / 'bin').mkdir(parents=True)
    (half / 'bin' / 'half.exe').write_text('half', encoding='utf-8')
    assert programs.program('uv') is None and _row(clean_pc, 'uv')['state'] == 'Not installed'
    programs.start('uv')
    _until(lambda: programs.program('uv'))
    assert not half.exists() and not list(home.rglob('half.exe'))


def test_two_callers_make_one_download(clean_pc):
    clean_pc.site.gate.clear()
    found = []
    callers = [threading.Thread(target=lambda: found.append(pinned.ensure_runtime('uv'))) for _ in range(2)]
    for caller in callers:
        caller.start()
    _until(lambda: clean_pc.site.count('uv.zip'))
    clean_pc.site.gate.set()
    for caller in callers:
        caller.join(60)
    assert len(found) == 2 and found[0] == found[1] and clean_pc.site.count('uv.zip') == 1


# ------------------------------------------------------------------ the first start --
def test_a_clean_pc_gets_everything_without_a_press_and_no_agent_program(clean_pc):
    programs.bring_at_start()
    _until(lambda: not programs._JOBS)
    rows = {row['id']: row for row in clean_pc.owner.listing()}
    assert set(rows) == set(programs.PROGRAMS)
    assert {id for id, row in rows.items() if row['state'] == 'Ready'} == {*BASE, 'whisper', 'ocr'}
    asked = [file for file, _start in clean_pc.site.asked]
    assert max(map(asked.index, ('git.zip', 'node.zip', 'uv.zip', 'gh.zip', 'pwsh.zip'))) \
        < min(map(asked.index, ('whisper.zip', 'ocr.zip'))), 'the large tools come after the agents\' tools'
    assert not {'claude.zip', 'codex.zip', 'gemini.zip', 'opencode.zip'} & set(asked)
    import shutil
    for name in BASE:
        assert Path(shutil.which(name)).is_relative_to(pinned.runtimes_root())
    assert os.environ['CLAUDE_CODE_GIT_BASH_PATH'] == programs.git_bash('A command')
    before = len(clean_pc.site.asked)
    programs.bring_at_start()  # the next start
    assert not programs._JOBS and len(clean_pc.site.asked) == before


def test_his_own_program_is_used_and_nothing_is_fetched_for_it(clean_pc, tmp_path, monkeypatch):
    his = _his(tmp_path, monkeypatch, 'uv.exe', 'gh.exe', 'node.exe', 'npm.cmd', 'pwsh.exe')
    _set_user_path(clean_pc.key, r'C:\Tools')
    programs.bring_at_start()
    _until(lambda: not programs._JOBS)
    assert Path(programs.program('uv')) == his / 'uv.exe'
    assert not {'uv.zip', 'gh.zip', 'node.zip', 'pwsh.zip'} & {file for file, _start in clean_pc.site.asked}
    row = _row(clean_pc, 'uv')
    assert row['state'] == 'Ready' and row['detail'] == 'Using the one already on this PC' and not row['removable']
    git = str(Path(programs.program('git')).parent)
    commands = str(pinned.runtimes_root() / 'commands')
    assert _user_path(clean_pc.key)[0] == ';'.join([r'C:\Tools', git, commands]), 'only the programs he lacks are added'


def test_his_own_pdftoppm_is_used(clean_pc, tmp_path, monkeypatch):
    import shutil
    programs.bring_at_start()
    _until(lambda: not programs._JOBS)
    assert Path(shutil.which('pdftoppm')) == pinned.runtimes_root() / 'commands' / 'pdftoppm.exe'
    assert 'pdftoppm' not in _row(clean_pc, 'claude-code')['description']
    his = _his(tmp_path, monkeypatch, 'pdftoppm.exe', first=False)
    programs.use_brought_programs()
    assert Path(shutil.which('pdftoppm')).parent == his and 'commands' not in _user_path(clean_pc.key)[0]


def test_without_the_command_the_row_says_what_claude_code_cannot_do(clean_pc, monkeypatch):
    monkeypatch.setattr(programs.importlib.util, 'find_spec', lambda _name: None)  # no pip, so no launcher
    programs.bring_at_start()
    assert "can't read single pages of a PDF, because the command pdftoppm does not start here" in _row(clean_pc, 'claude-code')['description']
    _until(lambda: _row(clean_pc, 'uv')['state'] == 'Ready')


@pytest.mark.parametrize('refusal', ['Smart App Control', 'it draws nothing'])
def test_a_command_windows_does_not_let_start_is_not_offered_and_check_all_tries_again(clean_pc, monkeypatch, refusal):
    import shutil
    programs.bring_at_start()  # an earlier start, at which it worked
    _until(lambda: not programs._JOBS)
    assert programs._pdf_command().is_file()
    real = subprocess.run

    def refused(words, **more):
        if Path(words[0]).name != 'pdftoppm.exe':
            return real(words, **more)
        if refusal == 'it draws nothing':
            return SimpleNamespace(returncode=0)
        raise OSError(22, 'An Application Control policy has blocked this file', None, 4551)
    monkeypatch.setattr(programs.subprocess, 'run', refused)
    programs.bring_at_start()
    said = _row(clean_pc, 'claude-code')['description']
    assert ('Windows or your office blocked the command pdftoppm' if refusal == 'Smart App Control' else 'does not start here') in said
    assert not shutil.which('pdftoppm') and 'commands' not in _user_path(clean_pc.key)[0]
    assert not list(programs._pdf_command().parent.glob('*')), 'nothing of the try stays'
    monkeypatch.setattr(programs.subprocess, 'run', real)  # allowed since
    clean_pc.owner.manage('claude-code', 'Check')
    assert 'pdftoppm' not in _row(clean_pc, 'claude-code')['description'] and shutil.which('pdftoppm')


def test_the_linux_bash_of_windows_does_not_count_as_gits(clean_pc, tmp_path, monkeypatch):
    linux = tmp_path / 'Windows' / 'System32'
    linux.mkdir(parents=True)
    (linux / 'bash.exe').write_text('wsl', encoding='utf-8')
    monkeypatch.setenv('PATH', str(linux) + os.pathsep + os.environ['PATH'])
    assert programs.his_bash() is None
    from nodelang.agent_parity_tools import _shell_argv
    shell, *rest = _shell_argv('git --version', 'bash')
    assert Path(shell).is_relative_to(pinned.runtimes_root()) and Path(shell).name == 'bash.exe'
    assert rest == ['-c', 'git --version']


def test_offline_waits_and_goes_on_without_a_second_press(clean_pc):
    clean_pc.site.offline = True
    programs.start('uv')
    _until(lambda: _row(clean_pc, 'uv')['state'] == 'Waiting')
    assert _row(clean_pc, 'uv')['detail'] == 'Waiting for the internet. Continues by itself.'
    clean_pc.site.offline = False
    _until(lambda: _row(clean_pc, 'uv')['state'] == 'Ready')


def test_one_that_fails_says_so_and_the_others_still_arrive(clean_pc, monkeypatch):
    monkeypatch.setitem(pinned.RUNTIMES['gh']['files'][0], 'sha256', '0' * 64)
    programs.bring_at_start()
    _until(lambda: _row(clean_pc, 'gh')['state'] == 'Failed')
    row = _row(clean_pc, 'gh')
    assert row['detail'] == 'The file from GitHub is not the one ArchHub expects, so it was not used.'
    assert row['button'] == {'action': 'Install', 'label': 'Retry'}
    _until(lambda: set(programs._JOBS) == {'gh'})
    assert all(_row(clean_pc, id)['state'] == 'Ready' for id in ('git', 'node', 'uv', 'pwsh', 'ocr'))


def test_too_little_room_and_a_data_limit_are_said_and_the_limit_can_be_overruled(clean_pc, monkeypatch):
    real = programs.shutil.disk_usage
    monkeypatch.setattr(programs.shutil, 'disk_usage', lambda _path: SimpleNamespace(total=1, used=1, free=1))
    programs.start('uv')
    _until(lambda: _row(clean_pc, 'uv')['state'] == 'Failed')
    assert re.match(r'Needs .* MB free on ', _row(clean_pc, 'uv')['detail']) and not clean_pc.site.asked
    monkeypatch.setattr(programs.shutil, 'disk_usage', real)
    monkeypatch.setattr(programs, '_metered', lambda: True)
    programs._JOBS.clear()
    programs.start('ocr')
    _until(lambda: _row(clean_pc, 'ocr')['state'] == 'Waiting')
    row = _row(clean_pc, 'ocr')
    assert 'data limit' in row['detail'] and row['button']['label'] == 'Get now' and not clean_pc.site.count('ocr.zip')
    clean_pc.owner.manage('ocr', 'Install')
    _until(lambda: _row(clean_pc, 'ocr')['state'] == 'Ready')


def test_on_a_connection_with_a_data_limit_only_git_and_what_he_asks_for_come(clean_pc, monkeypatch):
    monkeypatch.setattr(programs, '_metered', lambda: True)
    programs.bring_at_start()
    _until(lambda: set(programs._JOBS) == {'node', 'uv', 'gh', 'pwsh', 'whisper', 'ocr'}
           and all(job['state'] == 'Waiting' for job in programs._JOBS.values()))
    assert [file for file, _start in clean_pc.site.asked] == ['git.zip'] and _row(clean_pc, 'git')['state'] == 'Ready'
    row = _row(clean_pc, 'uv')
    assert 'waits because this connection has a data limit' in row['detail']
    assert row['button'] == {'action': 'Install', 'label': 'Get now'}
    clean_pc.owner.manage('uv', 'Install')
    _until(lambda: _row(clean_pc, 'uv')['state'] == 'Ready')
    assert programs.need('gh', 'Reading the issue'), 'an action he pressed does not wait for a second press'
    assert not {'node.zip', 'pwsh.zip', 'ocr.zip'} & {file for file, _start in clean_pc.site.asked}


@pytest.mark.parametrize('error', [
    OSError('Tunnel connection failed: 407 Proxy Authentication Required'),
    HTTPError('http://maker/uv.zip', 407, 'Proxy Authentication Required', {}, None)])
def test_a_network_that_wants_a_sign_in_is_said_plainly(error):
    state, text, again = programs._why('uv', error, 1)
    assert state == 'Waiting' and again == 300
    assert text.startswith('Your network asks for a sign-in (proxy)') and 'allow downloads from Astral' in text


def test_speech_is_not_ready_while_windows_lacks_a_file_it_needs(clean_pc, tmp_path, monkeypatch):
    from nodelang import agent_parity_tools, whatsapp_link
    monkeypatch.setattr(agent_parity_tools, '_tool', lambda name, file: file)
    monkeypatch.setattr(pinned, 'WHISPER_NEEDS', ('archhub-not-on-any-pc.dll',))
    programs.bring_at_start()
    _until(lambda: not programs._JOBS)
    row = _row(clean_pc, 'whisper')
    assert row['state'] == 'Not available' and row['button'] is None
    assert row['detail'] == ('Speech to text, also for WhatsApp voice notes, does not work on this PC yet: '
                             'Windows lacks archhub-not-on-any-pc.dll.')
    with pytest.raises(programs.NotReady, match='archhub-not-on-any-pc.dll'):
        programs.need('whisper', 'Writing down the recording')
    assert whatsapp_link._whisper() == {}
    assert not clean_pc.site.count('whisper.zip'), 'nothing is fetched for a program that cannot start'
    monkeypatch.setattr(pinned, 'WHISPER_NEEDS', ())  # Windows has it now
    programs.bring_at_start()
    _until(lambda: _row(clean_pc, 'whisper')['state'] == 'Ready')


@pytest.mark.parametrize('id,name', [('ocr', 'Text from images')])
def test_images_and_meetings_are_not_ready_while_windows_lacks_a_file_they_need(clean_pc, monkeypatch, id, name):
    programs.start(id)
    _until(lambda: _row(clean_pc, id)['state'] == 'Ready')
    monkeypatch.setattr(pinned, 'TOOL_NEEDS', ('archhub-not-on-any-pc.dll',))
    row = _row(clean_pc, id)
    assert row['state'] == 'Not available' and row['button'] is None, 'also when everything ArchHub brings is here'
    assert row['detail'] == name + ' does not work on this PC yet: Windows lacks archhub-not-on-any-pc.dll.'
    with pytest.raises(programs.NotReady, match='archhub-not-on-any-pc.dll'):
        programs.need(id, 'Reading the picture')


def _library(folder, kind):
    """The first bytes of a Windows library: x64 or x86."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'archhub-test.dll').write_bytes(b'MZ' + bytes(58) + (64).to_bytes(4, 'little') + b'PE\0\0'
                                              + {'x64': b'\x64\x86', 'x86': b'\x4c\x01'}[kind] + bytes(64))


def test_a_32_bit_copy_of_a_windows_file_does_not_count(tmp_path, monkeypatch):
    monkeypatch.setattr(pinned, 'WHISPER_NEEDS', ('archhub-test.dll',))
    monkeypatch.setattr(pinned, 'TOOL_NEEDS', ('archhub-test.dll',))
    monkeypatch.setattr(pinned.daily_work_worker, 'window_folders', lambda: [str(tmp_path / 'window')])
    monkeypatch.setenv('PATH', os.pathsep.join([str(tmp_path / 'first'), str(tmp_path / 'second')]))
    _library(tmp_path / 'second', 'x64')
    assert pinned.speech_lacks() == ''
    _library(tmp_path / 'first', 'x86')
    assert 'archhub-test.dll' in pinned.speech_lacks(), 'Windows takes the first one, and that does not load'
    _library(tmp_path / 'window', 'x86')
    assert 'archhub-test.dll' in pinned.tool_lacks('Meeting assistant')
    _library(tmp_path / 'window', 'x64')
    assert pinned.tool_lacks('Meeting assistant') == ''


def test_get_now_brings_an_update_that_a_data_limit_holds_while_the_earlier_copy_works(clean_pc, monkeypatch):
    programs.start('uv')
    _until(lambda: _row(clean_pc, 'uv')['state'] == 'Ready')
    old = programs.program('uv')
    monkeypatch.setitem(pinned.RUNTIMES, 'uv', {**pinned.RUNTIMES['uv'], 'note': 'the pin of the next ArchHub'})
    monkeypatch.setattr(programs, '_metered', lambda: True)
    programs.bring_at_start()
    _until(lambda: _row(clean_pc, 'uv')['state'] == 'Waiting')
    assert _row(clean_pc, 'uv')['button']['label'] == 'Get now' and programs.program('uv') == old
    clean_pc.owner.manage('uv', 'Install')
    _until(lambda: _row(clean_pc, 'uv')['state'] == 'Ready')
    assert programs.program('uv') != old and clean_pc.site.count('uv.zip') == 2


@pytest.mark.parametrize('use', ['a program from it runs', 'a terminal opened before has it on PATH'])
def test_an_earlier_folder_stays_while_something_uses_it(clean_pc, monkeypatch, use):
    import shutil
    programs.start('git')
    _until(lambda: _row(clean_pc, 'git')['state'] == 'Ready')
    old = Path(programs.program('git'))
    home, command = old.parents[2], Path(os.environ['SystemRoot'], 'System32', 'cmd.exe')
    env = {**os.environ, 'PATH': os.environ['PATH'] if 'terminal' in use else str(command.parent)}
    env.pop('CLAUDE_CODE_GIT_BASH_PATH', None)
    if 'runs' in use:
        shutil.copyfile(command, old)  # a real program, started from the folder
        command = old
    running = subprocess.Popen([str(command), '/d', '/q', '/k'], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        monkeypatch.setitem(pinned.RUNTIMES, 'git', {**pinned.RUNTIMES['git'], 'note': 'the pin of the next ArchHub'})
        programs.bring_at_start()
        _until(lambda: not programs._JOBS)
        programs.bring_at_start()  # the next start: the new one is whole
        assert Path(programs.program('git')) != old and running.poll() is None
        assert old.is_file() and (home / 'bin' / 'bin' / 'bash.exe').is_file() and (home / 'ready.json').is_file()
    finally:
        running.kill()
        running.wait(30)
    programs.bring_at_start()
    assert not home.exists(), 'nothing uses it any more'


def test_an_agent_program_that_runs_is_not_removed(clean_pc):
    import shutil
    clean_pc.owner.manage('codex', 'Install')
    _until(lambda: _row(clean_pc, 'codex')['state'] == 'Ready')
    codex = Path(programs.program('codex'))
    shutil.copyfile(Path(os.environ['SystemRoot'], 'System32', 'cmd.exe'), codex)
    running = subprocess.Popen([str(codex), '/d', '/q', '/k'], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        with pytest.raises(ValueError, match='Codex is open. Close it, then remove it.'):
            clean_pc.owner.manage('codex', 'Remove')
        assert Path(programs.program('codex')) == codex
    finally:
        running.kill()
        running.wait(30)
    clean_pc.owner.manage('codex', 'Remove')
    assert _row(clean_pc, 'codex')['state'] == 'Not installed'


def test_the_old_git_works_until_the_new_one_is_whole_then_goes_when_nothing_uses_it(clean_pc, monkeypatch):
    import shutil
    programs.start('git')
    _until(lambda: _row(clean_pc, 'git')['state'] == 'Ready')
    old = Path(programs.program('git'))
    old_home = old.parents[2]
    monkeypatch.setitem(pinned.RUNTIMES, 'git', {**pinned.RUNTIMES['git'], 'note': 'the pin of the next ArchHub'})
    clean_pc.site.holds['git.zip'] = threading.Event()
    programs.bring_at_start()
    _until(lambda: clean_pc.site.count('git.zip') == 2)
    assert Path(programs.program('git')) == old and Path(shutil.which('git')) == old and str(old.parent) in _user_path(clean_pc.key)[0]
    assert programs.need('git', 'A command') and _row(clean_pc, 'git')['state'] == 'Downloading'
    clean_pc.site.holds['git.zip'].set()
    _until(lambda: not programs._JOBS)
    new = Path(programs.program('git'))
    assert new != old and Path(shutil.which('git')) == new and str(old.parent) not in _user_path(clean_pc.key)[0]
    assert Path(os.environ['CLAUDE_CODE_GIT_BASH_PATH']).is_relative_to(new.parents[2])
    with old.open('rb'):
        programs.bring_at_start()
        assert old.is_file(), 'a program that is open keeps its folder'
    left = pinned.runtimes_root() / 'removing-uv-1'
    left.mkdir()
    programs.bring_at_start()
    assert not old_home.exists() and not left.exists() and new.is_file()


# ------------------------------------------------------------- an action that needs one --
def test_an_action_does_not_give_up_while_bytes_still_arrive(clean_pc):
    clean_pc.site.gate.clear()
    ran, said = [], []

    def act():
        try:
            ran.append(programs.need('uv', 'Listing the files', seconds=1))
        except programs.NotReady as refused:
            said.append(str(refused))
    acting = threading.Thread(target=act)
    acting.start()
    _until(lambda: clean_pc.site.count('uv.zip'))
    for _ in range(15):  # three times as long as it waits when nothing comes
        with programs._CHANGED:
            programs._JOBS['uv']['came'] += 1
        time.sleep(0.2)
    assert acting.is_alive() and not said
    clean_pc.site.gate.set()
    acting.join(60)
    assert ran == [programs.program('uv')] and not said
    clean_pc.site.gate.clear()
    with pytest.raises(programs.NotReady, match='gh|GitHub'):
        programs.need('gh', 'Reading the issue', seconds=1)


def test_a_server_that_breaks_off_at_the_same_place_does_not_keep_an_action_waiting(clean_pc, monkeypatch):
    clean_pc.site.breaks['uv.zip'] = 40
    monkeypatch.setattr(programs, '_why', lambda id, error, tries: ('Waiting', programs._OFFLINE, 0.2))  # tries often
    began = time.monotonic()
    with pytest.raises(programs.NotReady, match='Listing the files did not start: uv is not on this PC yet'):
        programs.need('uv', 'Listing the files', seconds=3)
    assert time.monotonic() - began < 20 and clean_pc.site.count('uv.zip') > 3, 'it tried again and again meanwhile'
    del clean_pc.site.breaks['uv.zip']
    _until(lambda: _row(clean_pc, 'uv')['state'] == 'Ready')


def test_an_action_waits_with_its_progress_then_runs_once(clean_pc):
    clean_pc.site.gate.clear()
    ran = []

    def act():
        ran.append(programs.need('uv', 'Listing the files'))
    acting = threading.Thread(target=act)
    acting.start()
    _until(lambda: clean_pc.site.count('uv.zip'))
    row = _row(clean_pc, 'uv')
    assert row['waitingFor'] == ['Listing the files'] and row['state'] == 'Downloading' and not ran
    clean_pc.site.gate.set()
    acting.join(60)
    assert ran == [programs.program('uv')] and ran[0]


def test_a_cancelled_action_does_not_run_and_the_program_still_arrives(clean_pc):
    clean_pc.site.gate.clear()
    ran, said = [], []

    def act():
        try:
            ran.append(programs.need('uv', 'Listing the files'))
        except programs.NotReady as refused:
            said.append(str(refused))
    acting = threading.Thread(target=act)
    acting.start()
    _until(lambda: _row(clean_pc, 'uv')['waitingFor'])
    clean_pc.owner.manage('uv', 'Cancel')
    acting.join(60)
    assert not ran and said == ['Listing the files was cancelled. uv still finishes downloading.']
    clean_pc.site.gate.set()
    _until(lambda: _row(clean_pc, 'uv')['state'] == 'Ready')


def test_two_actions_with_the_same_name_do_not_cancel_each_other(clean_pc):
    clean_pc.site.gate.clear()
    ran, first_stops = [], threading.Event()

    def act(stopped):
        try:
            ran.append(programs.need('uv', 'Your message to Claude Code', stopped=stopped))
        except programs.Cancelled:
            ran.append('stopped')
    first = threading.Thread(target=act, args=(first_stops.is_set,))
    second = threading.Thread(target=act, args=(lambda: False,))
    first.start()
    second.start()
    _until(lambda: 'uv' in programs._JOBS and len(programs._JOBS['uv']['for']) == 2)
    assert _row(clean_pc, 'uv')['waitingFor'] == ['Your message to Claude Code'], 'the row says it once'
    first_stops.set()
    first.join(30)
    time.sleep(1)
    assert ran == ['stopped'] and second.is_alive()
    clean_pc.site.gate.set()
    second.join(60)
    assert ran == ['stopped', programs.program('uv')]


def test_a_tool_server_waits_for_node_and_docker_is_said_plainly(clean_pc, tmp_path, monkeypatch):
    import shutil
    from nodelang import custom_mcp
    real, docker = shutil.which, []  # GitHub's machines have docker.exe in System32; this PC has it only when the test says so
    monkeypatch.setattr(shutil, 'which', lambda name, *more, **named: (docker or [None])[0] if name == 'docker' else real(name, *more, **named))
    found = custom_mcp._program({'command': 'npx', 'name': 'My server'})
    assert Path(found).is_relative_to(pinned.runtimes_root())
    with pytest.raises(custom_mcp.McpRefused, match='ArchHub cannot bring Docker, because it needs administrator rights'):
        custom_mcp._program({'command': 'docker', 'name': 'My server'})
    docker.append(str(tmp_path / 'docker.exe'))
    assert custom_mcp._program({'command': 'docker', 'name': 'My server'}) == docker[0], 'his own Docker is used'


def test_whatsapp_uses_the_same_node(clean_pc, tmp_path):
    from nodelang import whatsapp_link
    node, npm = whatsapp_link._runtime(tmp_path / 'link')
    assert Path(node).is_relative_to(pinned.runtime_home('node')) and npm[0] == node and Path(npm[1]).is_file()
    assert clean_pc.site.count('node.zip') == 1 and not (tmp_path / 'link').exists()


def test_a_passive_mailbox_check_fetches_nothing(clean_pc):
    from nodelang import outlook_graph
    for operation in ('prerequisites', 'status'):
        answer = outlook_graph.invoke(operation, {})
        assert answer['state'] == 'dependency-missing' and 'PowerShell 7' in answer['reason']
        assert 'install it' not in answer['reason'].lower()
    assert not clean_pc.site.asked and not programs._JOBS


# --------------------------------------------------------------------- agent programs --
def _chat(monkeypatch, tmp_path):
    """A message to Claude Code in chat, up to the point where its program would open: (the thread, what opened)."""
    from nodelang import acp_client
    opened = []
    monkeypatch.setattr(acp_client.AgentSession, '_open',
                        lambda self, argv, stopped: opened.append((Path(argv[0]), programs.program('git'))))
    sending = threading.Thread(target=acp_client.AgentSession('claude', tmp_path / 'chat').start)
    sending.start()
    return sending, opened


def test_an_agent_archhub_brings_starts_only_after_git(clean_pc, tmp_path, monkeypatch):
    clean_pc.site.holds['git.zip'] = threading.Event()
    clean_pc.owner.manage('claude-code', 'Install')
    _until(lambda: _row(clean_pc, 'claude-code')['state'] == 'Ready')
    sending, opened = _chat(monkeypatch, tmp_path)
    _until(lambda: clean_pc.site.count('git.zip'))
    time.sleep(1)
    assert sending.is_alive() and not opened
    assert _row(clean_pc, 'git')['waitingFor'] == ['Your message to Claude Code']
    clean_pc.site.holds['git.zip'].set()
    sending.join(60)
    assert opened == [(Path(programs.program('claude-code')), programs.program('git'))] and opened[0][1]


def test_an_agent_picked_with_the_first_message_waits_for_git_and_then_for_itself(clean_pc, tmp_path, monkeypatch):
    clean_pc.site.holds['git.zip'] = threading.Event()
    sending, opened = _chat(monkeypatch, tmp_path)
    _until(lambda: clean_pc.site.count('git.zip'))
    assert not opened and not clean_pc.site.count('claude.zip')
    clean_pc.site.holds['git.zip'].set()
    sending.join(60)
    assert len(opened) == 1 and opened[0][1] and clean_pc.site.count('claude.zip') == 1


@pytest.mark.parametrize('pc', ['has a bash', 'has none', 'has none and Git cannot come'])
def test_his_own_agent_waits_for_git_only_without_any_bash(clean_pc, tmp_path, monkeypatch, pc):
    his = _his(tmp_path, monkeypatch, 'claude.exe', *(['bash.exe'] if pc == 'has a bash' else []))
    if pc == 'has none and Git cannot come':
        monkeypatch.setitem(pinned.RUNTIMES['git']['files'][0], 'sha256', '0' * 64)
    sending, opened = _chat(monkeypatch, tmp_path)
    sending.join(60)
    assert [program for program, _git in opened] == [his / 'claude.exe'], 'it starts, as it did without ArchHub'
    assert bool(clean_pc.site.count('git.zip')) is (pc != 'has a bash') and bool(opened[0][1]) is (pc == 'has none')
    assert not clean_pc.site.count('claude.zip')


@pytest.mark.parametrize('network', ['a sign-in (407)', 'blocked (503)', 'offline', 'connection refused', 'no answer'])
def test_his_own_agent_starts_without_git_as_soon_as_git_cannot_come(clean_pc, tmp_path, monkeypatch, network):
    his = _his(tmp_path, monkeypatch, 'claude.exe')
    silent = clean_pc.site.holds['git.zip'] = threading.Event()
    if network == 'no answer':  # as with the real 60 seconds, only sooner
        real = pinned.urllib.request.urlopen
        monkeypatch.setattr(pinned.urllib.request, 'urlopen', lambda url, timeout: real(url, timeout=5))
    else:
        silent.set()
    if '(' in network:
        clean_pc.site.refuse['git.zip'] = int(network[-4:-1])
    clean_pc.site.offline = network == 'offline'
    if network == 'connection refused':
        with socket.socket() as closed:
            closed.bind(('127.0.0.1', 0))
            monkeypatch.setitem(pinned.RUNTIMES['git']['files'][0], 'url', 'http://127.0.0.1:%d/git.zip' % closed.getsockname()[1])
    sending, opened = _chat(monkeypatch, tmp_path)
    sending.join(30)
    assert opened == [(his / 'claude.exe', None)], 'it starts, as it did without ArchHub'
    row = _row(clean_pc, 'git')
    assert row['state'] in ('Waiting', 'Next in line', 'Downloading') and not row['waitingFor'], 'Git goes on in the background'
    # Every later chat too, also while the next try hangs without an answer.
    silent.clear()
    began = time.monotonic()
    sending, opened = _chat(monkeypatch, tmp_path)
    sending.join(30)
    assert len(opened) == 1 and time.monotonic() - began < 4, 'a second chat waits for nothing'


def test_his_own_agent_still_waits_for_a_git_that_is_arriving(clean_pc, tmp_path, monkeypatch):
    _his(tmp_path, monkeypatch, 'claude.exe')
    clean_pc.site.holds['git.zip'] = threading.Event()
    sending, opened = _chat(monkeypatch, tmp_path)
    _until(lambda: clean_pc.site.count('git.zip'))
    time.sleep(1)
    assert sending.is_alive() and not opened
    clean_pc.site.holds['git.zip'].set()
    sending.join(60)
    assert len(opened) == 1 and opened[0][1]


def test_an_agent_archhub_brings_goes_on_waiting_while_offline(clean_pc, tmp_path, monkeypatch):
    clean_pc.owner.manage('claude-code', 'Install')
    _until(lambda: _row(clean_pc, 'claude-code')['state'] == 'Ready')
    clean_pc.site.offline = True
    sending, opened = _chat(monkeypatch, tmp_path)
    _until(lambda: _row(clean_pc, 'git')['state'] == 'Waiting')
    time.sleep(1)
    assert sending.is_alive() and not opened
    clean_pc.site.offline = False
    sending.join(60)
    assert len(opened) == 1 and opened[0][1]


@pytest.mark.parametrize('whose', ['his own', 'one ArchHub brought'])
def test_start_without_git_lets_the_agent_begin_and_git_still_arrives(clean_pc, tmp_path, monkeypatch, whose):
    if whose == 'his own':
        _his(tmp_path, monkeypatch, 'claude.exe')
    else:
        clean_pc.owner.manage('claude-code', 'Install')
        _until(lambda: _row(clean_pc, 'claude-code')['state'] == 'Ready')
    clean_pc.site.holds['git.zip'] = threading.Event()  # very slow
    sending, opened = _chat(monkeypatch, tmp_path)
    needs_it = []
    other = threading.Thread(target=lambda: needs_it.append(programs.need('git', 'Reading the file versions')))
    other.start()
    _until(lambda: len(_row(clean_pc, 'git')['waitingFor']) == 2)
    assert _row(clean_pc, 'git')['mayStartWithout'] is True
    clean_pc.owner.manage('git', 'Start without')
    sending.join(30)
    assert opened == [(Path(programs.program('claude-code')), None)]
    row = _row(clean_pc, 'git')
    assert row['waitingFor'] == ['Reading the file versions'] and row['mayStartWithout'] is False, 'what needs Git goes on waiting'
    clean_pc.site.holds['git.zip'].set()
    other.join(60)
    assert needs_it == [programs.program('git')] and needs_it[0]


def test_the_picker_offers_a_missing_agent_and_a_press_gets_it(clean_pc):
    from nodelang.acp_client import chat_agents
    claude = next(row for row in chat_agents() if row['id'] == 'claude')
    assert claude['startable'] and claude['detail'] == 'Start a new chat · ArchHub gets Claude Code first'
    assert not clean_pc.site.asked, 'looking fetches nothing'
    assert _row(clean_pc, 'claude-code')['button'] == {'action': 'Install', 'label': 'Get'}
    clean_pc.owner.manage('claude-code', 'Install')
    _until(lambda: _row(clean_pc, 'claude-code')['state'] == 'Ready')
    assert not next(row for row in chat_agents() if row['id'] == 'claude').get('detail')


def test_gemini_runs_on_its_own_node(clean_pc):
    clean_pc.owner.manage('gemini-cli', 'Install')
    _until(lambda: _row(clean_pc, 'gemini-cli')['state'] == 'Ready')
    assert (Path(programs.program('gemini-cli')).parent / 'node.exe').read_text(encoding='utf-8') == 'node'


def test_an_agent_program_archhub_brought_is_removed_whole(clean_pc):
    clean_pc.owner.manage('codex', 'Install')
    _until(lambda: _row(clean_pc, 'codex')['state'] == 'Ready')
    folder = str(Path(programs.program('codex')).parent)
    assert _row(clean_pc, 'codex')['removable'] and folder in _user_path(clean_pc.key)[0]
    clean_pc.owner.manage('codex', 'Remove')
    assert _row(clean_pc, 'codex')['state'] == 'Not installed' and _user_path(clean_pc.key) is None
    assert not [path for path in pinned.runtimes_root().iterdir() if 'codex' in path.name]


# --------------------------------------------------------------- PATH and the uninstall --
@pytest.mark.parametrize('kind', [winreg.REG_EXPAND_SZ, winreg.REG_SZ])
def test_the_users_path_keeps_his_text_and_uninstall_takes_only_ours_away(clean_pc, kind):
    his = r'%USERPROFILE%\bin;' + ';'.join(r'C:\Tools\number %d' % n for n in range(400)) + ';'
    assert len(his) > 4096
    _set_user_path(clean_pc.key, his, kind)
    programs.start('uv')
    _until(lambda: _row(clean_pc, 'uv')['state'] == 'Ready')
    ours = str(Path(programs.program('uv')).parent)
    assert _user_path(clean_pc.key) == (his + ';' + ours, kind)
    programs.use_brought_programs()
    assert _user_path(clean_pc.key) == (his + ';' + ours, kind), 'never twice'
    assert programs.remove_at_uninstall()
    assert _user_path(clean_pc.key) == (his, kind) and not pinned.runtimes_root().exists()


def test_a_program_he_installs_later_wins(clean_pc, tmp_path, monkeypatch):
    programs.start('uv')
    _until(lambda: _row(clean_pc, 'uv')['state'] == 'Ready')
    assert _user_path(clean_pc.key)
    his = _his(tmp_path, monkeypatch, 'uv.exe', first=False)
    assert Path(programs.program('uv')).parent == his
    programs.use_brought_programs()
    import shutil
    assert Path(shutil.which('uv')).parent == his and _user_path(clean_pc.key) is None


@contextmanager
def _watched(pc):
    """ArchHub's watcher of PATH for as long as the test needs it; a last change lets it end."""
    over = threading.Event()
    watching = threading.Thread(target=programs._watch_path, args=(lambda: not over.is_set(),), daemon=True)
    watching.start()
    try:
        yield
    finally:
        over.set()
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, pc.key, 0, winreg.KEY_WRITE) as held:
            winreg.SetValueEx(held, 'Path', 0, winreg.REG_EXPAND_SZ, '')
        watching.join(30)
        assert not watching.is_alive()


def test_a_program_he_installs_while_archhub_is_open_wins_at_once_also_outside(clean_pc, tmp_path):
    import shutil
    programs.start('uv')
    _until(lambda: _row(clean_pc, 'uv')['state'] == 'Ready')
    ours = _user_path(clean_pc.key)[0]
    later = tmp_path / 'installed later'
    later.mkdir()
    (later / 'uv.exe').write_text('his', encoding='utf-8')
    with _watched(clean_pc):
        time.sleep(1)  # it waits inside Windows now
        _set_user_path(clean_pc.key, ours + ';' + str(later))  # an installer adds its folder at the end, after ours
        _until(lambda: _user_path(clean_pc.key)[0] == str(later), 30)
        _until(lambda: Path(shutil.which('uv')).parent == later, 30)
        assert Path(programs.program('uv')).parent == later


def test_a_change_of_path_during_the_last_one_is_not_missed(clean_pc, tmp_path, monkeypatch):
    programs.start('uv')
    _until(lambda: _row(clean_pc, 'uv')['state'] == 'Ready')
    ours, later = _user_path(clean_pc.key)[0], tmp_path / 'installed meanwhile'
    later.mkdir()
    (later / 'uv.exe').write_text('his', encoding='utf-8')
    real, looked = programs.use_brought_programs, []

    def look():
        real()
        looked.append(1)
        if len(looked) == 1:  # an installer writes just after it looked and before it waits again
            _set_user_path(clean_pc.key, ours + ';' + str(later))
    monkeypatch.setattr(programs, 'use_brought_programs', look)
    with _watched(clean_pc):
        _until(lambda: _user_path(clean_pc.key)[0] == str(later), 30)


def test_what_he_installs_with_npm_is_his_and_survives_the_uninstall(clean_pc, tmp_path):
    import shutil
    _set_user_path(clean_pc.key, r'C:\Tools')
    programs.start('node')
    _until(lambda: _row(clean_pc, 'node')['state'] == 'Ready')
    node = Path(programs.program('node')).parent
    assert (node / 'node_modules' / 'npm' / 'npmrc').read_text(encoding='utf-8').strip() == 'prefix=${APPDATA}\\npm'
    npm = tmp_path / 'Roaming' / 'npm'
    assert npm.is_dir(), 'npx fails without it'
    assert _user_path(clean_pc.key)[0] == ';'.join([r'C:\Tools', str(npm), str(node)])
    (npm / 'claude.cmd').write_text('his', encoding='utf-8')  # npm install -g @anthropic-ai/claude-code
    (npm / 'tool.cmd').write_text('his', encoding='utf-8')
    assert Path(programs.program('claude-code')) == npm / 'claude.cmd' and Path(shutil.which('tool')) == npm / 'tool.cmd'
    assert programs.remove_at_uninstall()
    assert (npm / 'tool.cmd').is_file() and (npm / 'claude.cmd').is_file()
    assert _user_path(clean_pc.key)[0] == ';'.join([r'C:\Tools', str(npm)])


# --------------------------------------------------------------------------- the pins --
def test_every_program_has_a_maker_a_version_and_a_full_pin():
    for id, row in programs.PROGRAMS.items():
        assert row['name'] and row['maker'] and (row.get('version') or row.get('large'))
        for file in pinned.RUNTIMES[programs._runtime(id)]['files']:
            assert file['url'].startswith('https://') and re.fullmatch('[0-9a-f]{64}', file['sha256']) and file['bytes'] > 0
            if row.get('version'):
                assert row['version'] in file['url']
    node = pinned.RUNTIMES['node']
    assert list(node['write']) == ['bin/%s/node_modules/npm/npmrc' % Path(node['files'][0]['url']).stem], "npm's setting is in its folder"


def test_the_licence_notice_names_every_program_archhub_fetches():
    notice = (Path(__file__).resolve().parents[3] / 'NOTICE').read_text(encoding='utf-8')
    names = [row['name'] for row in programs.PROGRAMS.values() if row['name'] != 'GitHub']
    assert not [name for name in (*names, 'GitHub CLI', 'whisper.cpp', 'RapidOCR', 'faster-whisper', 'FFmpeg', 'yt-dlp',
                                  'IfcOpenShell') if name not in notice]


def test_a_test_run_never_downloads_from_outside_this_pc(tmp_path):
    with pytest.raises(ConnectionRefusedError, match='a test downloads nothing from nodejs.org'):
        pinned.fetch('https://nodejs.org/dist/tool.zip', '0' * 64, 10, tmp_path / 'tool.zip')


def test_a_test_run_without_this_switch_downloads_nothing(monkeypatch):
    monkeypatch.delenv('ARCHHUB_TEST_STATE_DIR')
    assert not programs.can_bring() and not programs._may_write_user_path()
    with pytest.raises(programs.NotReady, match='downloads nothing'):
        programs.start('uv')


@pytest.mark.parametrize('written_at, present, passes', [(4, 5, True), (None, 5, False), (1, 4, False)],
                         ids=['written late', 'never written', 'one of five missing'])
def test_the_clean_pc_check_waits_for_the_path_and_only_reads(tmp_path, monkeypatch, written_at, present, passes):
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        'clean_pc_check', Path(__file__).resolve().parents[2] / '03.TOOLS/tools/clean_pc_check.py')
    check = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check)
    commands = ['git', 'node', 'uv', 'gh', 'pwsh']
    for name in commands[:present]:
        (tmp_path / (name + '.exe')).write_bytes(b'')
    reads, clock, step = [], [0.0], check.CHECK_NODE['params']['poll_seconds']

    def environment():
        reads.append(1)
        return {'PATH': str(tmp_path) if written_at and len(reads) >= written_at else str(tmp_path / 'not-yet')}

    monkeypatch.setattr(check, 'new_process_environment', environment)
    monkeypatch.setattr(check.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(check.time, 'sleep', lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    if passes:
        outside, waited = check.found_outside(commands)
        assert outside['PATH'] == str(tmp_path) and waited == (written_at - 1) * step
    else:
        with pytest.raises(check.Failed, match=r'is not found by a program opened outside ArchHub \(waited 30 seconds\)') as failed:
            check.found_outside(commands)
        assert 30 <= clock[0] < 30 + step and 'pwsh' in str(failed.value)
