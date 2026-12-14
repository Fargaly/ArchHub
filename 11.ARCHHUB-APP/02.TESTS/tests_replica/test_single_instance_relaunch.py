"""Behavioral regressions for relaunch, duplicate launch and broker failure."""
import ast
import ctypes
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]


def launcher_functions():
    source = ROOT / '01.APP/nodelang/launcher.py'
    tree = ast.parse(source.read_text(encoding='utf-8'))
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef)]
    scope = {'Path': Path}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), 'exec'), scope)
    return scope


def test_existing_profile_is_consulted_even_when_a_new_mutex_was_acquired(tmp_path):
    (tmp_path / 'launcher-ipc-port').write_text('45678', encoding='ascii')
    scope = launcher_functions()
    sent = []
    scope['_verified_launch_owner'] = lambda port: object()
    scope['_hand_to_profile_holder'] = lambda port, state, args: sent.append((port, state, args)) or 'forwarded'
    assert scope['_handoff_existing_profile'](tmp_path, []) is True
    assert sent == [(45678, tmp_path, [])]
    scope['_verified_launch_owner'] = lambda port: None
    assert scope['_handoff_existing_profile'](tmp_path, []) is False
    assert len(sent) == 1


def test_a_failed_forward_never_starts_a_second_server(tmp_path):
    (tmp_path / 'launcher-ipc-port').write_text('45678', encoding='ascii')
    scope = launcher_functions()
    scope['_verified_launch_owner'] = lambda port: object()
    scope['_hand_to_profile_holder'] = lambda *args: ''
    focused = []
    scope['_front_running_archhub'] = lambda: focused.append(True) or True
    scope['_message_box'] = lambda text: None
    assert scope['_handoff_existing_profile'](tmp_path, []) is True
    assert focused == [True]
    scope['_hand_to_profile_holder'] = lambda *args: 'released'
    assert scope['_handoff_existing_profile'](tmp_path, []) is False


def test_relaunch_restores_a_minimized_window_without_touching_the_desktop():
    from nodelang.nograph_launcher import _show_unless_tray
    from PyQt6.QtCore import Qt
    state = {'minimized': True, 'visible': False}
    window = SimpleNamespace(isMinimized=lambda: state['minimized'],
        windowState=lambda: Qt.WindowState.WindowMinimized,
        setWindowState=lambda value: state.update(minimized=bool(value & Qt.WindowState.WindowMinimized)),
        show=lambda: state.update(visible=not state['minimized']), winId=lambda: 0,
        raise_=lambda: None, activateWindow=lambda: None)
    assert _show_unless_tray(window, [], True) is False
    assert state == {'minimized': False, 'visible': True}


def test_restore_overrides_inherited_windows_startup_hide(monkeypatch):
    from nodelang.window_commands import show_again
    visible = []
    class Show:
        def __call__(self, handle, mode):
            assert handle == 123 and mode == 5
            visible.append(True)
    monkeypatch.setattr(ctypes, 'WinDLL', lambda *a, **kw: SimpleNamespace(ShowWindow=Show()))
    window = SimpleNamespace(isMinimized=lambda: False, show=lambda: None, winId=lambda: 123)
    show_again(window)
    assert visible == [True]


def test_real_qt_relaunch_restores_visibility_and_preserves_maximised_state():
    script = """import sys
sys.path.insert(0, sys.argv[1])
from PyQt6.QtWidgets import QApplication, QMainWindow
from nodelang.nograph_launcher import _show_unless_tray
app = QApplication([])
window = QMainWindow()
window.showMinimized()
app.processEvents()
window.hide()
assert window.isMinimized()
assert not _show_unless_tray(window, [], True)
app.processEvents()
assert window.isVisible() and not window.isMinimized()
window.showMaximized()
window.hide()
assert not _show_unless_tray(window, [], True)
assert window.isVisible() and window.isMaximized()
window.hide()
assert _show_unless_tray(window, ['--tray'], True)
assert not window.isVisible()
window.close()
"""
    result = subprocess.run([sys.executable, '-c', script, str(ROOT / '01.APP')],
        env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen'}, capture_output=True, text=True, timeout=30,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    assert result.returncode == 0, result.stdout + result.stderr


def test_approve_reports_broker_failure_and_keeps_the_action_held(monkeypatch):
    from nodelang import nograph_server as server, hook_decision
    applied = []
    monkeypatch.setitem(server._BROKER_HEALTH, 'down', "(5, 'CreateNamedPipe', 'Access is denied.')")
    monkeypatch.setattr(hook_decision, 'decide', lambda payload: applied.append(payload) or {'status': 'approved'})
    result = server._answer_approval('request', 'ask', 'card', 'digest', 'approve')
    assert result['status'] == 'pending'
    assert result['ok'] is False
    assert 'Access is denied' in result['error']
    assert applied == []
    monkeypatch.setitem(server._BROKER_HEALTH, 'down', '')
    assert server._answer_approval('request', 'ask', 'card', 'digest', 'approve')['status'] == 'approved'
    assert len(applied) == 1
