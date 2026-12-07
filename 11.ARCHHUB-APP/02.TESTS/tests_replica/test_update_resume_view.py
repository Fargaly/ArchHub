"""An update relaunch keeps his open work (founder 2026-12-07: "reload in place, keep his open work").

The running Python server cannot be swapped under a live window, so the update restart carries the view across:
the closing desktop keeps the window geometry and asks the live page for its view (window.__archhubResumeState);
the relaunched desktop restores the geometry before it shows and hands the view back to the page before any
Studio script runs (window.__archhubResume). Two real PyQt processes, offscreen, in a throwaway profile.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace

import pytest

APP = Path(__file__).resolve().parents[2] / "01.APP"
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))
from nodelang import nograph_launcher as launcher  # noqa: E402

PAGE = """<!doctype html><html><body><div id="pane" style="height:200px;overflow:auto">
<div style="height:4000px">long</div></div><script>
window.__archhubResumeState = () => ({view: {route: 'canvas', task: 'T-7', selected: 'n3',
  composerDraft: {home: 'half-typed words'}}, file: 'C:/work/plan.archhub',
  scroll: [{id: 'pane', label: '', top: document.getElementById('pane').scrollTop, left: 0}]});
document.getElementById('pane').scrollTop = 1234;
</script></body></html>"""

CLOSING = r"""
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from PyQt6.QtCore import Qt, QCoreApplication
QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)  # QtWebEngine needs it before the app
from PyQt6.QtWidgets import QApplication, QMainWindow
from PyQt6.QtWebEngineWidgets import QWebEngineView
from nodelang import nograph_launcher as launcher
app = QApplication(["archhub-resume"])  # QtWebEngine needs an argv[0]
window = QMainWindow(); view = QWebEngineView(window); window.setCentralWidget(view)
window.setGeometry(213, 117, 1111, 777); window.show()
done = {}
def loaded(ok):
    def quit_app():
        done['quit'] = True
        app.quit()
    launcher._carry_view_then_quit(sys.argv[2], window, view.page(), quit_app)
view.loadFinished.connect(loaded)
view.setHtml(Path(sys.argv[3]).read_text(encoding='utf-8'))
app.exec()
print(json.dumps({'quit': done.get('quit', False), 'geometry': [window.x(), window.y(), window.width(), window.height()]}), flush=True)
import os; os._exit(0)  # QtWebEngine teardown at exit is not part of this check
"""

RELAUNCHED = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
from PyQt6.QtCore import QByteArray, QTimer
from PyQt6.QtCore import Qt, QCoreApplication
QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)  # QtWebEngine needs it before the app
from PyQt6.QtWidgets import QApplication, QMainWindow
from PyQt6.QtWebEngineCore import QWebEngineScript
from PyQt6.QtWebEngineWidgets import QWebEngineView
from nodelang import nograph_launcher as launcher
app = QApplication(["archhub-resume"])  # QtWebEngine needs an argv[0]
window = QMainWindow(); view = QWebEngineView(window); window.setCentralWidget(view); window.resize(1440, 900)
resume = launcher._take_resume(sys.argv[2])
window.restoreGeometry(QByteArray.fromHex(resume['geometry'].encode('ascii')))
window.show()
carried = QWebEngineScript(); carried.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
carried.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld); carried.setSourceCode(launcher._resume_script(resume['page']))
view.page().scripts().insert(carried)
out = {}
def loaded(ok):
    def read(value):
        out['page'] = value
        app.quit()
    view.page().runJavaScript('JSON.stringify(window.__archhubResume || null)', read)
view.loadFinished.connect(loaded)
view.setHtml('<!doctype html><title>new build</title>')
QTimer.singleShot(20000, app.quit)
app.exec()
print(json.dumps({'geometry': [window.x(), window.y(), window.width(), window.height()],
                  'page': json.loads(out.get('page') or 'null'), 'left': launcher._take_resume(sys.argv[2])}), flush=True)
import os; os._exit(0)
"""


def _rig():
    import importlib.util
    tool = Path(__file__).resolve().parents[2] / "03.TOOLS" / "tools" / "real_app_check" / "real_app_check.py"
    spec = importlib.util.spec_from_file_location("real_app_check", tool)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(desktop, tmp_path, name, code, *args):
    """One real PyQt process with a real Windows window, on the rig's hidden desktop: nothing on his screen."""
    script = tmp_path / name
    script.write_text(code, encoding="utf-8")
    env = {key: value for key, value in os.environ.items() if key != "QT_QPA_PLATFORM"}
    env.update(ARCHHUB_TEST_STATE_DIR=str(tmp_path / "state"), QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu",
               QT_OPENGL="software")  # as launcher.py starts the real desktop
    output = desktop.run(" ".join('"%s"' % part for part in (sys.executable, script, APP, *args)), timeout=120,
                         env=env, cwd=str(tmp_path))
    lines = [line for line in output.splitlines() if line.startswith("{")]
    assert lines, output[-2000:]
    return json.loads(lines[-1])


def test_a_real_window_and_page_come_back_as_they_were_after_an_update_relaunch(tmp_path):
    pytest.importorskip("PyQt6.QtWebEngineWidgets")
    if os.name != "nt":
        pytest.skip("the rig's hidden desktop is Windows")
    state = tmp_path / "state"
    page = tmp_path / "page.html"
    page.write_text(PAGE, encoding="utf-8")
    rig = _rig()
    job = rig.RunJob()
    desktop = rig.HiddenDesktop(job)
    try:
        closed = _run(desktop, tmp_path, "closing.py", CLOSING, state, page)
        assert closed["quit"] is True
        carried = json.loads((state / "updates" / launcher.RESUME_FILE).read_text(encoding="utf-8"))
        assert carried["page"]["view"]["route"] == "canvas" and carried["page"]["scroll"][0]["top"] == 1234
        reopened = _run(desktop, tmp_path, "relaunched.py", RELAUNCHED, state)
    finally:
        desktop.close()
        job.close()
    assert reopened["geometry"] == closed["geometry"]                     # same place and size
    assert reopened["page"] == carried["page"]                           # the page gets its view before its scripts
    assert reopened["page"]["view"]["composerDraft"]["home"] == "half-typed words"
    assert reopened["left"] == {}                                        # read once: a later start opens normally


def test_a_page_that_never_answers_still_restarts_with_the_window_kept(tmp_path):
    quits, timers = [], []
    window = SimpleNamespace(saveGeometry=lambda: SimpleNamespace(toHex=lambda: b"abcd"))
    page = SimpleNamespace(runJavaScript=lambda _code, _callback: None)  # a busy renderer: no answer
    launcher._carry_view_then_quit(tmp_path, window, page, lambda: quits.append(1), timer=lambda _ms, fn: timers.append(fn))
    assert quits == [] and len(timers) == 1
    timers[0]()
    timers[0]()                                                          # a late answer or second tick quits once
    assert quits == [1]
    assert launcher._take_resume(tmp_path)["geometry"] == "abcd"


def test_a_stale_or_broken_carry_opens_normally(tmp_path):
    launcher._save_resume(tmp_path, "abcd", {"view": {"route": "canvas"}})
    assert launcher._take_resume(tmp_path, now=time.time() + launcher._resume_params()['resume_carry_seconds'] + 1) == {}
    (tmp_path / "updates" / launcher.RESUME_FILE).write_text("{not json", encoding="utf-8")
    assert launcher._take_resume(tmp_path) == {}
    assert not (tmp_path / "updates" / launcher.RESUME_FILE).exists()
