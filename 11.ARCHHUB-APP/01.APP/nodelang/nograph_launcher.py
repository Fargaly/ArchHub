"""The desktop shell for the NOGRAPH server: one window, one tray icon, file pickers.

Called by launcher.py after its single-instance lock and staged-update step.
Nothing runs in the background: no journal, no enrolment, no recovery at boot.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path


def edit_project_client(window, project, current, timeout_ms=600_000):
    from PyQt6.QtCore import Qt, QTimer
    from PyQt6.QtWidgets import QDialog, QInputDialog, QLabel, QLineEdit
    dialog = QInputDialog(window)
    dialog.setWindowTitle('Project register')
    dialog.setLabelText('Client · ' + project)
    dialog.findChild(QLabel).setTextFormat(Qt.TextFormat.PlainText)
    dialog.setTextValue(current)
    entry = dialog.findChild(QLineEdit)
    entry.setMaxLength(160)
    entry.setInputMethodHints(Qt.InputMethodHint.ImhSensitiveData | Qt.InputMethodHint.ImhNoPredictiveText)
    expiry = QTimer(dialog)
    expiry.setSingleShot(True)
    expiry.timeout.connect(dialog.reject)
    expiry.start(timeout_ms)
    try:
        result = dialog.exec()
        if not expiry.isActive():
            raise ValueError('Client editor expired. Reopen it to edit the client.')
        return dialog.textValue() if result == QDialog.DialogCode.Accepted else None
    finally:
        dialog.deleteLater()


RESUME_FILE = 'resume.json'   # <state>/updates: what an update relaunch puts back (window, screen, session, scroll)


def _resume_params():
    from .quiet_update import UPDATE_INSTALL_NODE
    return UPDATE_INSTALL_NODE['params']


def _save_resume(state_dir, geometry, page):
    """Write the view an update relaunch restores: window geometry (hex of saveGeometry) and the page's own state."""
    folder = Path(state_dir) / 'updates'
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / (RESUME_FILE + '.tmp')
    temporary.write_text(json.dumps({'saved': time.time(), 'geometry': geometry or '',
                                     'page': page if isinstance(page, dict) else None}), encoding='utf-8')
    os.replace(temporary, folder / RESUME_FILE)


def _take_resume(state_dir, now=None):
    """The carried view, read once and removed; {} when there is none, it is unreadable or it is too old."""
    path = Path(state_dir) / 'updates' / RESUME_FILE
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        print('  update     : carried view unreadable (%s); opening normally' % type(error).__name__, flush=True)
        data = {}
    try:
        path.unlink()
    except OSError as error:
        print('  update     : carried view not removed (%s)' % error, flush=True)
    fresh = isinstance(data, dict) and isinstance(data.get('saved'), (int, float)) and (
        (now or time.time()) - data['saved'] <= _resume_params()['resume_carry_seconds'])
    return data if fresh else {}


def _carry_view_then_quit(state_dir, window, page, quit_app, *, timer=None):
    """Before an update restart: keep the window geometry and ask the page for its view, then quit.

    The page answers through window.__archhubResumeState (studio/api.js); no answer within 2 s still quits,
    with the window geometry kept, so an update never hangs on a busy renderer.
    """
    done = {'value': False}
    try:
        geometry = bytes(window.saveGeometry().toHex()).decode('ascii') if window is not None else ''
    except Exception as error:  # noqa: BLE001 - a window going away still restarts, just without its place
        print('  update     : window place not kept (%s)' % type(error).__name__, flush=True)
        geometry = ''

    def finish(answer=None):
        if done['value']:
            return
        done['value'] = True
        try:
            _save_resume(state_dir, geometry, answer)
        except Exception as error:  # noqa: BLE001 - an odd page answer never stops the update restart
            print('  update     : view not carried (%s); restarting anyway' % type(error).__name__, flush=True)
        finally:
            quit_app()
    if page is None:
        finish()
        return
    try:
        page.runJavaScript("window.__archhubResumeState ? window.__archhubResumeState() : null", finish)
        if timer is None:
            from PyQt6.QtCore import QTimer
            timer = QTimer.singleShot
        timer(_resume_params()['resume_answer_ms'], finish)
    except Exception as error:  # noqa: BLE001 - a dead renderer: restart with the window place only
        print('  update     : page not asked (%s)' % type(error).__name__, flush=True)
        finish()


def _resume_script(page_state):
    """The page's carried state, set before any Studio script runs (QWebEngineScript at DocumentCreation)."""
    # ASCII-only JSON with "<" escaped: the draft text and file path are data, never markup or script.
    return 'window.__archhubResume=' + json.dumps(page_state, ensure_ascii=True).replace('<', '\\u003c') + ';'


def _native_boot_document():
    """The same #studio-boot card, with no script, so the window can paint before the server exists."""
    studio = Path(__file__).resolve().parent / 'studio'
    page = (studio / 'studio.html').read_text(encoding='utf-8')
    card_at = page.index('<div id="studio-boot"')
    card = page[card_at:page.index('<script>', card_at)].strip()
    css = (studio / 'style.css').read_text(encoding='utf-8')
    rules = css[css.index('/* boot-screen */'):css.index('/* boot-end */')]
    return ('<!doctype html><html><head><meta charset="utf-8"><style>'
            'html,body{margin:0;height:100%;background:#0e0e11}' + rules +
            '</style></head><body>' + card + '</body></html>')


def _open_launch(arguments, companion, show_home, show_unavailable):
    """Route both initial and handed-off argv through the existing windows."""
    if '--tray' in arguments:
        return None  # an update relaunch that was in the tray stays there
    if '--baboom' not in arguments:
        show_home()
        return None
    try:
        link = companion.get('link')
        if link is None:
            from .baboom_nograph import reason
            raise RuntimeError(companion.get('error') or reason())
        if companion.get('stopped'):
            raise RuntimeError('BABOOM is stopped for this launch.')
        from .baboom_nograph import shows_as_choice
        if shows_as_choice(link.state_dir) == 'Hidden':
            raise RuntimeError('BABOOM is hidden in Settings.')
        if not link.running():
            raise RuntimeError('BABOOM is starting.')
        link.tell('open')  # its own process opens its box
        return None
    except Exception as refusal:  # noqa: BLE001 - a launch must give a visible result
        detail = 'BABOOM unavailable: %s' % refusal
        show_unavailable(detail)
        return detail


def _open_task(window, view, task_id, node_id=''):
    if not isinstance(task_id, str) or not task_id.strip():
        raise ValueError('No such Workshop task')
    from .window_commands import show_again
    show_again(window)
    window.raise_()
    window.activateWindow()
    detail = {'task_id': task_id, **({'node_id': node_id} if node_id else {})}  # a node: its Canvas, that node selected
    view.page().runJavaScript("window.dispatchEvent(new CustomEvent('archhub:open-task', {detail: "
                              + json.dumps(detail) + "}))")


def _show_unless_tray(window, arguments, tray_available):
    """Show the Studio window, except for an update relaunch from the tray: that one never takes his screen.

    Returns True when the start stays in the tray.
    """
    in_tray = '--tray' in arguments and tray_available
    if not in_tray:
        from .window_commands import show_again
        show_again(window)
        window.raise_()
        window.activateWindow()
    return in_tray


def run(state_dir, instance_lock=None, serve_launch_requests=None):
    app_root = Path(__file__).resolve().parents[1]
    from .quiet_update import stage_app_folder, finish_app_folder
    from .session_files import migrate_sessions
    import atexit
    # A crash before health is acknowledged restores the staged entries on next launch.
    stage_app_folder(state_dir)
    atexit.register(finish_app_folder, state_dir, healthy=False)
    migrate_sessions(state_dir)
    restart = {'requested': False, 'quit': None, 'tray': False}
    app = window = view = icon = title_bar = None
    resume = {}
    started = time.perf_counter()

    def bring_programs():
        # Git, Node, uv, GitHub and PowerShell 7 for the agents, then the large tools (REQ-d93822ef04).
        try:
            from .managed_dependencies import bring_at_start
            bring_at_start()
        except Exception as failure:  # noqa: BLE001 - the app opens whatever happens here
            print('  programs   : not checked (%s: %s)' % (type(failure).__name__, str(failure)[:200]), flush=True)

    def boot_server():
        from .cloud_session import DesktopAccess
        from .nograph_server import NoGraphServer
        from .pipeline_engines import PIPELINE_ENGINES
        served = NoGraphServer(state_dir, port=int(os.environ.get('ARCHHUB_TEST_HTTP_PORT', '0')),
                               engines=PIPELINE_ENGINES, desktop_access=DesktopAccess()).start()
        threading.Thread(target=bring_programs, name='archhub-programs-start', daemon=True).start()
        return served

    if not os.environ.get('ARCHHUB_TEST_NO_OPEN'):
        # The server starts beside the window, not after it; the loading card stays up until it answers.
        box = {}

        def serve():
            try:
                box['server'] = boot_server()
            except Exception as failure:  # noqa: BLE001 - the GUI thread reports the start failure
                box['error'] = failure
        worker = threading.Thread(target=serve, name='archhub-nograph-http-boot', daemon=True)
        worker.start()
        from PyQt6.QtGui import QColor, QIcon
        from PyQt6.QtWebEngineCore import QWebEngineProfile
        from PyQt6.QtWebEngineWidgets import QWebEngineView
        from PyQt6.QtWidgets import QApplication, QMainWindow
        if os.name == 'nt':
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('ArchHub.ArchHub')
        app = QApplication(sys.argv)
        app.setApplicationName('ArchHub')
        profile_root = Path(state_dir) / 'web-profile'
        profile_root.mkdir(parents=True, exist_ok=True)
        QWebEngineProfile.defaultProfile().setPersistentStoragePath(str(profile_root))
        icon_path = app_root / 'archhub.ico'
        icon = QIcon(str(icon_path)) if icon_path.is_file() else QIcon()
        app.setWindowIcon(icon)
        window = QMainWindow()
        window.setWindowTitle('ArchHub')
        window.setMinimumWidth(900)
        view = QWebEngineView(window)
        window.setCentralWidget(view)
        window.resize(1440, 900)
        resume = _take_resume(state_dir)
        place = resume.get('geometry')
        if isinstance(place, str) and place and all(c in '0123456789abcdefABCDEF' for c in place):
            from PyQt6.QtCore import QByteArray
            # An update relaunch comes back where the window was: same screen, size and maximized state.
            window.restoreGeometry(QByteArray.fromHex(place.encode('ascii')))
        from .window_chrome import install_one_title_bar
        title_bar = install_one_title_bar(window, view)
        from .studio_window import forget_pages_behind_studio, lock_studio_navigation
        lock_studio_navigation(view)

        def studio_landed(ok):
            # The loading card is behind the first Studio page: Back, Alt+Left and the mouse's Back must not reach it.
            if ok and view.url().path().startswith('/studio'):
                forget_pages_behind_studio(view)
        view.loadFinished.connect(studio_landed)
        view.page().setBackgroundColor(QColor('#0e0e11'))
        view.setHtml(_native_boot_document())
        from PyQt6.QtWidgets import QSystemTrayIcon
        _show_unless_tray(window, sys.argv[1:], QSystemTrayIcon.isSystemTrayAvailable())
        app.processEvents()
    if app is None:
        server = boot_server()
    else:
        while worker.is_alive():
            app.processEvents()
            worker.join(0.05)
        if 'error' in box:
            raise box['error']
        server = box['server']
    print('  nograph    : server up in %.2fs at %s (no graph opened)' % (time.perf_counter() - started, server.public_url), flush=True)

    def request_restart():
        # "Update and reload": close the window; after the event loop ends the staged build is armed and relaunched.
        if restart['quit'] is None:
            raise RuntimeError('no desktop window to close')
        if restart['requested']:
            return  # already closing for this update; a second ask carries and quits nothing twice
        restart['requested'] = True
        restart['tray'] = window is not None and not window.isVisible()  # an idle install from the tray stays there
        # The founder: an update keeps his open work. The relaunch restores the window and the page's view.
        quit_app = restart['quit']
        asker.ask.emit(lambda: _carry_view_then_quit(state_dir, window, view.page() if view is not None else None,
                                                     quit_app))
    try:
        from .application_update import ApplicationUpdate
        # Restart, Quit-install and idle/tray auto-install all ask this first; live work is never interrupted.
        server.application_update = ApplicationUpdate(Path(state_dir), app_root, request_restart=request_restart,
                                                      report=lambda line: print('  update     : ' + line, flush=True),
                                                      restart_refusal=lambda: _update_refusal(server, state_dir, app_root))
    except Exception as refusal:  # noqa: BLE001 - updates say unavailable, the app still opens
        print('  update     : unavailable (%s: %s)' % (type(refusal).__name__, refusal), flush=True)

    boot_check = {'done': False, 'running': threading.Lock()}

    def confirm_boot():
        _confirm_boot_once(server, state_dir, app_root, boot_check)
    def start_baboom():
        try:
            import psutil
            psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
        except Exception:  # noqa: BLE001 - priority is a courtesy; BABOOM still starts
            print('  BABOOM     : running at normal priority', flush=True)
        from .baboom_nograph import start
        if start(Path(state_dir), Path(__file__).resolve().parents[1], server.public_url,
                 require_access=server.require_desktop_access) is None:
            return
        from .settings_owner import agent_setting
        if not agent_setting('bbStart'):  # Settings › Agents › BABOOM › Start with ArchHub is off: no companion window
            return
        try:
            # The companion window runs in its own process (founder: "why isn't it running outside the program?"):
            # nothing it draws, reads or waits on can slow or freeze this window. The app keeps the brain.
            from .baboom_companion_process import CompanionLink
            link = CompanionLink(Path(state_dir), Path(__file__).resolve().parents[1], server.public_url,
                                 pin=server.files['companion'])
            if os.environ.get('ARCHHUB_TEST_NO_OPEN'):
                companion['link'] = link
                return
            companion['link'] = link.supervise()  # set last: land_companion binds it once it appears
        except Exception as refused:  # noqa: BLE001 - the Studio stays; the face says why it is missing
            companion['error'] = str(refused)
            print('  BABOOM     : companion unavailable (%s)' % refused, flush=True)
    companion = {}
    server.desktop_ready = lambda: threading.Thread(
        target=start_baboom, name='archhub-baboom', daemon=True).start()
    if server.desktop_access is None:
        server.desktop_ready()
    if os.environ.get('ARCHHUB_TEST_NO_OPEN'):
        confirm_boot()
        threading.Event().wait()
        return 0
    from PyQt6.QtCore import QObject, QTimer, QUrl, pyqtSignal
    from PyQt6.QtWidgets import QFileDialog, QMenu
    from .window_commands import show_again

    def show_home():
        show_again(window)  # the tray and a second launch: a maximised window comes back maximised
        window.raise_()
        window.activateWindow()
        view.page().runJavaScript("window.dispatchEvent(new CustomEvent('archhub:open-home'))")

    def show_unavailable(detail):
        show_home()
        window.statusBar().showMessage(detail)

    def ask_baboom(words=''):
        # A click on BABOOM: ArchHub's one composer, pointed at BABOOM, with the caret in it. A line of his menu
        # that the user finishes in his own words (Remember..., Tell an agent...) starts the composer with them.
        if window.isMinimized() or not window.isVisible():
            show_again(window)  # minimised or in the tray: the same restore as the tray's Open ArchHub
        window.raise_()
        window.activateWindow()
        view.setFocus()
        view.page().runJavaScript("window.dispatchEvent(new CustomEvent('archhub:ask-baboom',{detail:{text:%s}}))"
                                  % json.dumps(str(words or '')))

    def open_launch(arguments):
        if '--baboom' in arguments:
            from .cloud_session import DesktopAccessRefused
            try:
                server.require_desktop_access()
            except DesktopAccessRefused as refused:
                show_unavailable(str(refused))
                return
        return _open_launch(arguments, companion, show_home, show_unavailable)

    class Asker(QObject):
        ask = pyqtSignal(object)
    asker = Asker()
    asker.ask.connect(lambda job: job())

    def on_gui(work, timeout):
        done, box = threading.Event(), {}
        def job():
            try:
                box['value'] = work()
            finally:
                done.set()
        asker.ask.emit(job)
        return box.get('value') if done.wait(timeout) else None

    server.native_file_picker = lambda title, name_filter='': on_gui(
        lambda: QFileDialog.getOpenFileName(window, title, '', name_filter or 'All files (*.*)')[0], 600) or ''
    server.native_save_file_picker = lambda title, name_filter='', default_path='': on_gui(
        lambda: QFileDialog.getSaveFileName(window, title, default_path, name_filter or 'All files (*.*)')[0], 600) or ''
    if os.name == 'nt':
        def edit_selected_client(identity, project, current, timeout=600):
            # The HTTP caller can ask to open Settings, but cannot authorize a native dialog.
            from concurrent.futures import Future
            answer = Future()
            def inspect():
                def checked(allowed):
                    if not answer.set_running_or_notify_cancel():
                        return
                    try:
                        if allowed is not True or not window.isActiveWindow():
                            raise ValueError('Open Client from the focused desktop Project register.')
                        answer.set_result(edit_project_client(window, project, current, timeout_ms=int(timeout * 1000)))
                    except Exception as error:
                        answer.set_exception(error)
                view.page().runJavaScript(
                    "navigator.userActivation.isActive && document.activeElement?.matches("
                    "'[data-design-section=\"Project register\"] button[aria-label=\"Edit local client\"]') && "
                    "document.querySelector('[aria-label=\"Registered project\"]')?.value === " + json.dumps(identity),
                    checked)
            asker.ask.emit(inspect)
            try:
                return answer.result(timeout=timeout)
            except TimeoutError:
                if answer.cancel():
                    raise ValueError('Client editor could not open in time.')
                return answer.result()
        server.native_project_client_editor = edit_selected_client
    server.native_folder_picker = lambda title: on_gui(lambda: QFileDialog.getExistingDirectory(window, title, ''), 600) or ''
    if instance_lock is not None and serve_launch_requests is not None:
        class Launch(QObject):
            requested = pyqtSignal(list)
        launch = Launch(app)
        launch.requested.connect(open_launch)
        threading.Thread(target=serve_launch_requests, args=(instance_lock, launch.requested.emit), daemon=True).start()
    from .window_commands import CloseToTray, bind_window_commands
    quit_app = app.quit
    if QSystemTrayIcon.isSystemTrayAvailable():
        # Closing the window keeps ArchHub, its server, BABOOM and agent work running in the tray.
        tray = QSystemTrayIcon(icon, app)
        app.setQuitOnLastWindowClosed(False)
        def install_on_close():
            # Never closes here: the next update tick asks the live page for unsaved work first.
            QTimer.singleShot(0, consider_update)
            return False
        stay = CloseToTray(window, tray, app.quit, Path(state_dir) / 'tray-notice-shown', install_on_close)
        quit_app = stay.quit
        open_window = show_home
        menu = QMenu()
        menu.addAction('Open ArchHub', open_window)
        restart_update = {'action': None}

        def show_restart_item():
            update = getattr(server, 'application_update', None)
            ready = False
            if update is not None:
                try:
                    status = update.status()
                    ready = status.get('state') == 'ready' and bool(status.get('available_build'))
                except Exception:
                    ready = False
            action = restart_update['action']
            if ready and action is None:
                def restart():
                    try:
                        update.reload()
                    except Exception as error:
                        print('  update     : restart refused (%s)' % error, flush=True)
                restart_update['action'] = menu.addAction('Restart to update', restart)
            elif action is not None and not ready:
                menu.removeAction(action)
                restart_update['action'] = None

        show_restart_item()
        menu.addAction('Quit ArchHub', quit_app)
        tray.setContextMenu(menu)
        tray.activated.connect(lambda reason: reason == QSystemTrayIcon.ActivationReason.Trigger and open_window())
        tray.show()
    from .studio_downloads import install_studio_downloads
    window_commands = bind_window_commands(view, window, quit_app, server.public_url, title_bar,
                                           require_access=server.require_desktop_access)  # Studio window buttons
    from .baboom_nograph import set_studio_surface
    from .window_commands import CompanionFollows, ReviveStudio, StudioGone
    StudioGone(window, view.page(), set_studio_surface)  # the pet comes back when the Studio is gone
    ReviveStudio(view.page(), server.public_url + '/studio')  # a dead renderer reloads; never a black window
    downloads = install_studio_downloads(view.page().profile(), view.page(), server.public_url, parent=window,
                                         on_status=lambda status: window.statusBar().showMessage(status['detail']))
    app.aboutToQuit.connect(downloads.close)
    app.aboutToQuit.connect(lambda: companion.get('link') and companion['link'].close())  # the companion process ends with the app
    if resume.get('page'):
        from PyQt6.QtWebEngineCore import QWebEngineScript
        carried = QWebEngineScript()
        carried.setName('archhub-resume')
        carried.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        carried.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        carried.setSourceCode(_resume_script(resume['page']))
        view.page().scripts().insert(carried)
        # Only the first Studio load is a resume; a later reload opens normally.
        def studio_loaded(ok):
            if ok and view.url().path() == '/studio':
                view.page().scripts().remove(carried)
        view.loadFinished.connect(studio_loaded)
    view.load(QUrl(server.public_url + '/studio?bootstrap=' + server.browser_bootstrap_token))

    def companion_asks(request):
        # A click on BABOOM in its own process: ArchHub's window answers it here, on its GUI thread.
        if request['do'] == 'home':
            asker.ask.emit(show_home)
        elif request['do'] == 'ask':
            asker.ask.emit(lambda: ask_baboom(request.get('words', '')))
        elif request['do'] == 'task':
            asker.ask.emit(lambda: _open_task(window, view, request['task_id'], request.get('node_id') or ''))
        elif request['do'] == 'work':
            # His panel's "Give BABOOM a task": the composer, scoped to a new task, with the caret in it.
            asker.ask.emit(lambda: (ask_baboom(), view.page().runJavaScript(
                "window.dispatchEvent(new CustomEvent('archhub:baboom-work'))")))
        elif request['do'] == 'approve':
            # His panel's Approve: the page's own approve, the same call its card makes.
            asker.ask.emit(lambda: view.page().runJavaScript(
                "window.dispatchEvent(new CustomEvent('archhub:baboom-approve',{detail:{id:%s}}))"
                % json.dumps(request['approval_id'])))
        elif request['do'] == 'go':
            # His right-click menu: a place in ArchHub (the page opens it) or his Do not disturb (Settings keeps it).
            def go():
                if not request['where'].startswith('dnd-'):
                    show_again(window)
                    window.raise_()
                    window.activateWindow()
                view.page().runJavaScript("window.dispatchEvent(new CustomEvent('archhub:baboom-go',{detail:{where:%s}}))"
                                          % json.dumps(request['where']))
            asker.ask.emit(go)
        elif request['do'] == 'stopped':
            companion['stopped'] = True

    def land_companion():
        link = companion.get('link')
        if link is None or companion.get('follows') is not None:
            return
        try:
            link.ui = companion_asks
            # BABOOM belongs to ArchHub: beside its composer, wherever the window goes, never left on another screen.
            companion['follows'] = CompanionFollows(window, view, window_commands, link)
            window_commands.companionOpenRequested.connect(lambda: link.tell('open'))  # his panel, in his window
            if '--baboom' in sys.argv[1:]:
                open_launch(['--baboom'])
            print('  BABOOM     : companion process started', flush=True)
        except Exception as refused:  # noqa: BLE001 - the Studio stays open without the face
            companion['error'] = str(refused)
            print('  BABOOM     : companion unavailable (%s)' % refused, flush=True)
        landing.stop()
    landing = QTimer()
    landing.timeout.connect(land_companion)
    landing.start(1000)
    in_tray = _show_unless_tray(window, sys.argv[1:], QSystemTrayIcon.isSystemTrayAvailable())
    if '--baboom' in sys.argv[1:]:
        QTimer.singleShot(0, lambda: open_launch(sys.argv[1:]))
    seen_open = {"value": in_tray}
    def prune_old_logs():  # Settings › This PC › Keep logs for / Cache size: once per launch
        try:
            from .pc_maintenance import _setting, prune_cache, prune_logs
            prune_logs(state_dir, _setting(state_dir, 'log_keep_days'))
            prune_cache(state_dir, _setting(state_dir, 'cache_limit_gb'))
            days = _setting(state_dir, 'conversation_retention_days')
            if days:  # Conversation retention archives old conversations; they stay readable, nothing is deleted
                from .pc_maintenance import archive_inactive_conversations
                from .workshop_mailbox import application_history
                with application_history() as history:
                    archive_inactive_conversations(history, days)
        except (OSError, ValueError, RuntimeError) as refused:
            print('  logs       : prune skipped (%s)' % refused, flush=True)
    QTimer.singleShot(60_000, prune_old_logs)
    def inspect_hotfix_window():
        from .quiet_update import hotfix_unconfirmed, observe_hotfix_window
        if not hotfix_unconfirmed(state_dir):
            return
        if observe_hotfix_window(state_dir, app_root, ready=False, failed=False).get('rolled_back'):
            return
        def observed(value):
            if isinstance(value, dict):
                def settle():
                    ready = value.get('ready') is True and server.health_check()
                    observe_hotfix_window(state_dir, app_root, ready=ready, failed=value.get('failed') is True)
                threading.Thread(target=settle, name='archhub-hotfix-confirm', daemon=True).start()
        view.page().runJavaScript("({ready:!!document.querySelector('#root > *') && !document.getElementById('studio-boot'),"
                                 "failed:document.getElementById('studio-boot')?.dataset.bootPhase === 'error'})", observed)
    def consider_update():
        update = server.application_update
        if update is None:
            return
        try:
            inspect_hotfix_window()
            if window.isVisible():
                seen_open["value"] = True
            if not boot_check['done']:
                threading.Thread(target=confirm_boot, name='archhub-update-confirm', daemon=True).start()
            update.check_if_due()
            # Each pulse starts at the long cadence; only an answered page probe whose install met nothing but agent
            # requests shortens it. A held build or a renderer that never answers cannot keep 2 s probes going.
            if update_pulse.interval() != 60_000:
                update_pulse.setInterval(60_000)
            from .application_update import canvas_job_running
            # Idle installs while the window is open. Closed to the tray installs
            # on the next tick, including a download that was not ready at the close.
            # A build already refused is left alone: no close, no relaunch, until a newer one or Retry.
            if not _auto_install_held(state_dir):
                closing = seen_open["value"] and not window.isVisible()

                def answered(live):
                    # Reconciled with the live Studio right before an automatic close: only a page that answers
                    # "nothing unsaved" lets it go on. No answer (a busy or broken page) holds the install.
                    server._connector_deferred = False
                    # The page answers later: he may have reopened the window from the tray meanwhile. Visibility is
                    # read again here, so a now-visible window is held to the idle check (542e bb5df86a).
                    visible = window.isVisible()
                    if visible:
                        seen_open["value"] = True
                    still_closing = _still_closing(closing, seen_open["value"], visible)
                    if _live_page_clean(live):
                        update.install_if_safe(closing=still_closing, canvas_running=canvas_job_running(server))
                    # Only agent requests stood in the way: their idle gaps last seconds, a 60 s pulse missed them
                    # (75 report changes in 100 s, longest gap 2.9 s). Recheck every 2 s while that holds; every
                    # other condition (idle, clean page, no canvas run, preflight, drain) is rechecked each time.
                    interval = 2_000 if getattr(server, '_connector_deferred', False) else 60_000
                    if update_pulse.interval() != interval:
                        update_pulse.setInterval(interval)
                view.page().runJavaScript(
                    "window.__archhubEditState ? window.__archhubEditState() : null", answered)
            if QSystemTrayIcon.isSystemTrayAvailable():
                show_restart_item()
        except Exception as error:  # noqa: BLE001 - a failed check is shown, the window stays
            update.note_failure(error)
    update_pulse = QTimer(app)
    update_pulse.timeout.connect(consider_update)
    update_pulse.start(60_000)
    app._update_pulse = update_pulse
    QTimer.singleShot(0, consider_update)
    QTimer.singleShot(0, lambda: print('  window     : Studio opened', flush=True))
    def warm_provider(ok):
        if not ok or getattr(server, '_provider_warm_started', False):
            return
        server._provider_warm_started = True

        def warm():
            try:
                if server.desktop_status()["admitted"]:
                    from .model_router import prewarm_default_provider
                    prewarm_default_provider()
            except Exception as failure:
                print('  router     : background provider warm skipped (%s)' % type(failure).__name__, flush=True)
        threading.Thread(target=warm, name='archhub-provider-warm', daemon=True).start()
    view.loadFinished.connect(warm_provider)
    view.loadFinished.connect(lambda ok: inspect_hotfix_window())
    view.loadFinished.connect(lambda ok: threading.Thread(target=confirm_boot if ok else lambda: finish_app_folder(state_dir, healthy=False), name='archhub-update-confirm', daemon=True).start())
    restart['quit'] = quit_app
    code = app.exec()
    del window_commands
    server.close()
    _arm_staged_update(server.application_update, Path(state_dir), app_root, instance_lock, relaunch=restart['requested'],
                       tray=restart['tray'])
    return code


def _confirm_boot_once(server, state_dir, app_root, boot_check):
    """Acknowledge the booted build once it is healthy; the update pulse calls again until it is answered.

    A build installed by the updater must acknowledge this boot, or the next start restores the old code.
    Build b0fad45 (2026-12-07): its one health check met a settings file mid-write, confirmation never ran again,
    and awaiting_boot hid every newer release from the running app.
    """
    from .quiet_update import confirm_when_free, finish_app_folder
    if boot_check['done'] or not boot_check['running'].acquire(blocking=False):
        return
    try:
        try:
            healthy = server.health_check()
        except Exception as error:  # noqa: BLE001 - any failure is "not yet healthy", asked again next pulse
            healthy = False
            print('  cleanup    : health check failed (%s)' % error, flush=True)
        finish_app_folder(state_dir, healthy=healthy)
        if not healthy:
            print('  cleanup    : staged entries restored; boot confirmation is asked again', flush=True)
            return
        result = confirm_when_free(Path(state_dir), app_root)
        if result.get('confirmed'):
            print('  update     : build %s confirmed after boot' % result.get('build_id'), flush=True)
        boot_check['done'] = bool(result.get('confirmed')) or result.get('status') not in ('applying', 'awaiting_boot')
    finally:
        boot_check['running'].release()


def _update_refusal(server, state_dir=None, app_root=None, *, preflight=None, desktop_pids=None):
    """Why an update must not close the Studio now; None when it may.

    First the NoGraph server's own live work (chat turns, canvas runs, automations). Then whether the
    install would be refused before Setup: then the Studio is never closed, and the refusal is recorded
    so persistent failures wait for a newer build or Retry. Connector deferrals clear on a later pulse.
    """
    busy = server.busy_reason()
    if busy or state_dir is None:
        return busy
    from .quiet_update import connector_install_deferred, hold_auto_install, preflight_refusal
    if desktop_pids is None:
        import psutil
        me = psutil.Process()
        desktop_pids = {me.pid, *(p.pid for p in me.parents()), *(p.pid for p in me.children(recursive=True))}
    refusal = (preflight or preflight_refusal)(Path(app_root), desktop_pids=desktop_pids)
    # Read by the update pulse: agent requests alone are a short wait worth rechecking soon.
    server._connector_deferred = bool(refusal) and connector_install_deferred(refusal)
    if refusal:
        if not connector_install_deferred(refusal):
            hold_auto_install(Path(state_dir), refusal)
            return "The update would be refused (%s); ArchHub stays open." % refusal
        # Agents busy is a wait, not a refusal: plain words for the founder, process ids in diagnostics only.
        import logging
        import re
        logging.getLogger(__name__).info('Update waits for agent connectors: %s', refusal)
        calls = sum(int(n) for n in re.findall(r'(\d+) call', refusal))
        # Promise only what happens: nothing installs by itself here (automatic updates may be off).
        from .quiet_update import _CONNECTOR_DEFERRED
        if calls and len(refusal) - len(_CONNECTOR_DEFERRED) >= 400:
            # The diagnostic is clipped at 400 characters, so its count is partial (16 calls read as 12).
            return "Requests are in progress. Try Update again when they finish."
        if calls:
            return "%d request%s in progress. Try Update again when they finish." % (
                calls, ' is' if calls == 1 else 's are')
        return "ArchHub is waiting for an agent connection to be ready. Try Update again later."
    return None


def _still_closing(closing, seen_open, visible):
    """Whether an install may treat ArchHub as closed to the tray, decided when the page answers, not when it was
    asked: a window reopened meanwhile is held to the idle check."""
    return bool(closing and seen_open and not visible)


def _live_page_clean(live):
    """The live Studio's own answer: True only for an explicit 'nothing unsaved'."""
    return isinstance(live, dict) and live.get('unsaved') is False


def _auto_install_held(state_dir):
    """A refused build is not tried again automatically (the minute-by-minute close/reopen loop)."""
    from .quiet_update import auto_install_held
    return auto_install_held(Path(state_dir))


def _apply_staged_after_quit(app_root, *, relaunch=False, tray=False):
    """A hidden helper waits for this process to exit, installs the staged build, and reopens it on Restart."""
    import sys
    python = Path(sys.executable)
    if python.name.lower() == "python.exe":
        windowless = python.with_name("pythonw.exe")
        if windowless.is_file():
            python = windowless
    from .quiet_update import spawn_detached
    spawn_detached([str(python), "-E", "-s", str(Path(app_root) / "nodelang" / "quiet_update.py"),
                    "--apply-staged", str(app_root)] + (["--relaunch"] if relaunch else [])
                   + (["--tray"] if relaunch and tray else []))


def _arm_staged_update(update, state_dir, app_root, instance_lock, *, relaunch, tray=False):
    """After the last window closed: arm the staged build. Restart relaunches into it.
    Quit installs it in a helper that does not open the window."""
    if update is None:
        return
    try:
        if relaunch or (not _auto_install_held(state_dir) and update.apply_on_quit()):
            # Canvas files and settings are not installer payloads; the updater
            # verifies the installer under its existing exclusive lock.
            if instance_lock is not None:
                instance_lock.close()
            _apply_staged_after_quit(app_root, relaunch=relaunch, tray=tray)
    except Exception as refused:  # noqa: BLE001 - the staged package stays; the next check offers it again
        print('  update     : not armed (%s: %s)' % (type(refused).__name__, refused), flush=True)
    finally:
        update.close()
