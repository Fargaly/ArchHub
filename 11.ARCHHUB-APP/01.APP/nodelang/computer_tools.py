"""ArchHub's own browser, desktop control, universal agent and skill adoption: one owner for every model.

Founder 2026-12-03: every capability any vendor agent has (browser use, computer use, skills) is ArchHub's
own, usable the same way by any model through ArchHub's built-in universal agent and by every installed
agent through the archhub-agent MCP connector.

- Browse drives the installed Microsoft Edge or Chrome headless through Playwright (Apache-2.0). It
  downloads no browser, keeps no session and never touches the person's own browser.
- Desktop reads Windows programs through UI Automation (pywinauto, already shipped) and acts only through
  UIA patterns (Invoke, Value): it never moves the mouse or types. A Qt web view (ArchHub's own window)
  answers those and does nothing, so there it posts the keys to that one window, never to the keyboard. It
  refuses to act while the person is using the PC (GOVERNANCE F13), and never acts in ArchHub's or BABOOM's windows or in a page ArchHub or BABOOM serves.
- A click, a fill, an invoke or a set_text can send or change something outside the document, so each
  one waits for the Approve card on the canvas (session_files) and for agents (command_registry).
"""
from __future__ import annotations

import ipaddress
import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Mapping
from urllib.parse import urlsplit

ACTING = {'browse.page': frozenset({'click', 'fill'}), 'desktop.control': frozenset({'invoke', 'set_text'})}
BROWSE_ACTIONS = ('read', 'extract', 'click', 'fill')
DESKTOP_ACTIONS = ('windows', 'read', 'invoke', 'set_text')
_SCHEMES = re.compile(r'\Ahttps?://', re.I)
AGENT_IDLE_FLOOR = 120  # seconds; only the person (a canvas node) may set Desktop's quiet time lower


def needs_approval(engine, params) -> bool:
    """A Browse or Desktop node that acts (not reads) waits for the Approve card."""
    return str((params or {}).get('action') or '') in ACTING.get(engine, ())


def _released() -> bool:
    from .hook_decision import _RELEASING
    from .native_host_tools import SETTING_ALLOWS
    return bool(_RELEASING.get(False) or SETTING_ALLOWS.get(False))


def _require_release(engine, params):
    if needs_approval(engine, params) and not _released():
        raise ValueError('Approve this action first: %s %s acts outside the document.' % (engine, params.get('action')))


def _int(params, key, default, low, high):
    try:
        value = int(params.get(key) if params.get(key) not in (None, '') else default)
    except (TypeError, ValueError):
        raise ValueError('%s must be a whole number' % key) from None
    return max(low, min(high, value))


# ------------------------------------------------------------------ Browse --
def _public_address(host):
    """The one public address a page host resolves to (agent_parity_tools' SSRF check), or ''."""
    from .agent_parity_tools import _public_address as public
    return public(host)


# Chromium itself has no network: no name resolves, every other connection goes to a proxy that does not exist
# (loopback included). Every request the page makes is answered by fetch_pinned, which checks and pins every hop.
_NO_NETWORK = ['--host-resolver-rules=MAP * ~NOTFOUND', '--proxy-server=http://archhub-no-network.invalid:9',
               '--proxy-bypass-list=<-loopback>']
_HOP_HEADERS = {'host', 'content-length', 'transfer-encoding', 'connection', 'accept-encoding', 'content-encoding',
                'keep-alive', 'proxy-connection', 'upgrade'}


def _serve(route):
    """Answer one page request through the pinned fetcher; a refused hop is aborted before anything is sent."""
    from http.client import HTTPException
    from .agent_parity_tools import fetch_pinned
    request = route.request
    try:
        status, headers, body, _final = fetch_pinned(
            request.url, request.method, {k: v for k, v in request.headers.items() if k.lower() not in _HOP_HEADERS},
            request.post_data_buffer)
    except (OSError, ValueError, HTTPException):
        route.abort()
        return
    route.fulfill(status=status, body=body,
                  headers={k: v for k, v in headers.items() if k.lower() not in _HOP_HEADERS})


def _browse(url, action, selector, text, timeout_ms, max_chars):
    try:
        from playwright.sync_api import Error as PlaywrightError, sync_playwright
    except ImportError:
        return {'ok': False, 'error': 'Browse needs Playwright, which this install does not have yet.'}
    with sync_playwright() as playwright:
        browser, tried = None, []
        for channel in ('msedge', 'chrome', None):  # the installed browser first: nothing is downloaded
            try:
                browser = playwright.chromium.launch(headless=True, args=_NO_NETWORK,
                                                     **({'channel': channel} if channel else {}))
                break
            except PlaywrightError as error:
                tried.append('%s: %s' % (channel or 'chromium', str(error).splitlines()[0][:120]))
        if browser is None:
            return {'ok': False, 'error': 'No browser could start headless (%s).' % '; '.join(tried)}
        try:
            page = browser.new_context(service_workers='block').new_page()
            page.route('**/*', _serve)
            page.goto(url, timeout=timeout_ms, wait_until='domcontentloaded')
            target = page.locator(selector).first if selector else None
            if action == 'click':
                target.click(timeout=timeout_ms)
                page.wait_for_load_state('domcontentloaded', timeout=timeout_ms)
            elif action == 'fill':
                target.fill(text, timeout=timeout_ms)
            items = page.locator(selector).all_inner_texts()[:200] if action == 'extract' else []
            body = page.locator('body')
            return {'ok': True, 'action': action, 'url': page.url, 'title': page.title(),
                    'text': body.inner_text(timeout=timeout_ms)[:max_chars],
                    'snapshot': body.aria_snapshot(timeout=timeout_ms)[:max_chars],
                    'items': [item[:2000] for item in items]}
        except PlaywrightError as error:
            return {'ok': False, 'action': action, 'url': url, 'error': str(error).splitlines()[0][:400]}
        finally:
            browser.close()


def browse_page(params: Mapping[str, object], feeds: Mapping[str, object] | None = None):
    """Open a page, optionally click or fill one element, and read its text, accessibility snapshot and items."""
    feeds = feeds or {}
    params = dict(params)
    url = str(feeds.get('url') or params.get('url') or '').strip()
    action = str(params.get('action') or 'read')
    selector = str(params.get('selector') or '').strip()
    if not _SCHEMES.match(url):
        raise ValueError('Give an http or https address.')
    host = urlsplit(url).hostname or ''
    if not host or not _public_address(host):  # early, plain refusal; fetch_pinned checks every hop again
        raise ValueError('Not a public web address: %s' % (host or url))
    if action not in BROWSE_ACTIONS:
        raise ValueError('action must be one of %s' % ', '.join(BROWSE_ACTIONS))
    if action != 'read' and not selector:
        raise ValueError('%s needs a CSS or text selector' % action)
    params['action'] = action
    _require_release('browse.page', params)
    timeout_ms = _int(params, 'timeout_s', 20, 1, 120) * 1000
    max_chars = _int(params, 'max_chars', 20000, 200, 200000)
    # Playwright's sync API refuses to run inside an asyncio loop (the MCP server's): give it its own thread.
    with ThreadPoolExecutor(1, thread_name_prefix='archhub-browse') as pool:
        out = pool.submit(_browse, url, action, selector, str(params.get('text') or ''), timeout_ms,
                          max_chars).result(timeout=timeout_ms / 1000 * 4 + 30)
    from .agent_work import redact
    out = redact(out)  # page text goes to a model: no credential shape leaves here
    return {'out': out, 'text': out.get('text', ''), 'snapshot': out.get('snapshot', ''),
            'items': out.get('items', [])}, ('%s %s' % (action, out.get('title') or url))[:120]


# ----------------------------------------------------------------- Desktop --
def idle_seconds() -> float:
    """Seconds since the person last touched the mouse or keyboard (Windows GetLastInputInfo)."""
    import ctypes

    class LastInput(ctypes.Structure):
        _fields_ = [('cbSize', ctypes.c_uint), ('dwTime', ctypes.c_uint)]
    info = LastInput(ctypes.sizeof(LastInput), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    return ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0


def _window(desktop, needle):
    needle = needle.casefold()
    found = [w for w in desktop.windows() if needle and needle in (w.window_text() or '').casefold()]
    if not found:
        raise ValueError('No open window title contains %r.' % needle)
    return found[0]


def _row(element):
    info = element.element_info
    return {'name': info.name or '', 'control_type': info.control_type or '', 'automation_id': info.automation_id or ''}


def _element(window, name):
    for element in window.descendants():
        info = element.element_info
        if name in (info.name, info.automation_id):
            return element
    raise ValueError('No element named %r in %r.' % (name, window.window_text()))


def _process_line(pid):
    """(program name, command line) of a process, or None when Windows will not say."""
    import psutil
    try:
        process = psutil.Process(pid)
        if process.name().casefold().startswith('qtwebengine'):  # ArchHub's page renderer: its owner answers for it
            process = process.parent() or process
        return process.name().casefold(), process.cmdline()
    except (psutil.Error, TypeError, ValueError) as error:  # the caller counts it as ArchHub's and refuses
        logging.getLogger(__name__).debug('Process %s gave no description: %s', pid, type(error).__name__)
        return None


def _ours(pid):
    """Is this ArchHub or BABOOM, whose windows carry the person's own Run, Approve and Send? A process Windows will
    not describe counts as one of them."""
    line = _process_line(pid)
    if pid == os.getpid() or line is None:
        return True
    name, command = line
    return name.startswith(('archhub', 'baboom')) or (name.startswith('python')
                                                      and any('nodelang' in part.casefold() for part in command))


def _on_this_pc(address):
    parts = urlsplit(address)
    host = (parts.hostname or '').rstrip('.')
    if parts.scheme not in ('http', 'https') or not host:
        return False
    if host == 'localhost' or host.endswith('.localhost'):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_unspecified


_BROWSERS = ('msedge', 'chrome', 'firefox', 'brave', 'opera', 'vivaldi', 'msedgewebview2', 'chromium')


def _served_by_us(address):
    """Who listens on the page's port. When that cannot be known: yes."""
    import psutil
    parts = urlsplit(address)
    try:
        port = parts.port or (443 if parts.scheme == 'https' else 80)
        owners = {row.pid for row in psutil.net_connections(kind='tcp')
                  if row.status == psutil.CONN_LISTEN and row.laddr.port == port}
    except (psutil.Error, OSError, ValueError) as error:
        logging.getLogger(__name__).debug('Who serves this page is not known: %s', type(error).__name__)
        return True
    # 4 is Windows' own web service, not ArchHub
    return not owners or any(pid is None or pid != 4 and _ours(pid) for pid in owners)


def _refuse_his_buttons(window, element):
    """No agent presses or types in ArchHub's own windows or in a page ArchHub or BABOOM serves:
    that would be the person's Run, Approve or Send. Judged by the process that gets the call, never by a title."""
    if _ours(window.element_info.process_id) or _ours(element.element_info.process_id):
        raise ValueError('Not done: that is an ArchHub window, or one Windows will not describe. '
                         'Its buttons are for the person, not for an agent.')
    node = element
    for _ in range(64):  # up to the window: a page can sit inside another page
        if node is None:
            return
        if node.element_info.control_type == 'Document':
            try:
                address = str(node.iface_value.CurrentValue or '')
            except Exception as error:  # noqa: BLE001 - a document with no address is no web page
                logging.getLogger(__name__).debug('A document gave no address: %s', type(error).__name__)
                address = ''
            if not address:
                line = _process_line(node.element_info.process_id)
                if line is None or line[0].removesuffix('.exe') in _BROWSERS:
                    raise ValueError('Not done: the address of this page cannot be read, so it may be one ArchHub serves.')
            if _on_this_pc(address) and _served_by_us(address):
                raise ValueError('Not done: that is a page on this PC that ArchHub or BABOOM may serve. '
                                 'Its buttons are for the person, not for an agent.')
        node = node.parent()
    raise ValueError('Not done: this control sits too deep to tell which page it is in.')


def _in_qt_page(element):
    """A control of a web page shown by Qt WebEngine: its Invoke answers ok but only moves the focus, and its
    SetValue answers ok but changes nothing (Qt 6.11)."""
    if element.element_info.framework_id != 'Qt':
        return False
    held = element.element_info.parent
    while held is not None:
        if held.control_type == 'Document':
            return True
        held = held.parent
    return False


def _until(check, seconds):
    import time
    until = time.monotonic() + seconds
    while not check():
        if time.monotonic() >= until:
            return False
        time.sleep(seconds / 20)
    return True


def _key(window, key):
    """One key message to that window alone: his keyboard and the window in front are not touched."""
    import win32api
    import win32con
    win32api.PostMessage(window.handle, win32con.WM_KEYDOWN, key, 1)
    win32api.PostMessage(window.handle, win32con.WM_KEYUP, key, 0xC0000001)


def _press_in_qt_page(window, element, seconds):
    """Press the focused control with Enter; ok only when the window then shows something else."""
    import win32con

    def shown():
        return [_row(e) for e in window.descendants()], element.legacy_properties().get('State')
    if not _until(lambda: element.element_info.element.CurrentHasKeyboardFocus, seconds):
        return {'ok': False, 'error': 'Not pressed: the control did not take the focus.'}
    before = shown()
    _key(window, win32con.VK_RETURN)

    def changed():
        try:
            return shown() != before
        except Exception:  # noqa: BLE001 - the pressed control or its window is gone: that is a change
            return True
    if _until(changed, seconds):
        return {'ok': True}
    return {'ok': False, 'error': 'Not confirmed: Enter was sent to the control and nothing in the window changed. '
                                  'Check the result before trying again.'}


def _type_in_qt_page(window, element, text, seconds):
    """Replace a field's text; ok only when the field then holds exactly that text."""
    import win32api
    import win32con
    if '\n' in text or '\r' in text:
        return {'ok': False, 'error': 'Not typed: a line break would press Enter in this window. Send one line.'}
    element.element_info.element.SetFocus()
    if not _until(lambda: element.element_info.element.CurrentHasKeyboardFocus, seconds):
        return {'ok': False, 'error': 'Not typed: the field did not take the focus.'}
    held = element.iface_value.CurrentValue or ''
    if held:
        _key(window, win32con.VK_END)
        for _ in held:
            _key(window, win32con.VK_BACK)
        if not _until(lambda: not element.iface_value.CurrentValue, seconds):   # Qt drops text that arrives during these keys
            return {'ok': False, 'error': 'Not typed: the field could not be cleared first.'}
    units = text.encode('utf-16-le')
    for at in range(0, len(units), 2):
        win32api.PostMessage(window.handle, win32con.WM_CHAR, int.from_bytes(units[at:at + 2], 'little'), 1)
    if _until(lambda: (element.iface_value.CurrentValue or '') == text, seconds):
        return {'ok': True}
    return {'ok': False, 'error': 'Not confirmed: the field does not hold the text that was sent.'}


def desktop_control(params: Mapping[str, object], feeds: Mapping[str, object] | None = None):
    """List windows, read one window's controls, or invoke / set the text of one control through UI Automation."""
    params = dict(params)
    action = str(params.get('action') or 'windows')
    if action not in DESKTOP_ACTIONS:
        raise ValueError('action must be one of %s' % ', '.join(DESKTOP_ACTIONS))
    params['action'] = action
    _require_release('desktop.control', params)
    if action in ACTING['desktop.control']:
        quiet = _int(params, 'idle_seconds', 120, 30, 3600)
        if idle_seconds() < quiet:
            raise ValueError('You are using this PC; Desktop acts only after %d s without input (GOVERNANCE F13).' % quiet)
    try:
        from pywinauto import Desktop
    except ImportError:
        return {'out': {'ok': False, 'error': 'Desktop needs pywinauto, which this install does not have.'}}, 'unavailable'
    desktop = Desktop(backend='uia')
    if action == 'windows':
        rows = [{'title': w.window_text(), 'process': w.element_info.process_id, 'class': w.element_info.class_name}
                for w in desktop.windows() if w.window_text()][:100]
        return {'out': {'ok': True, 'windows': rows}, 'items': rows}, '%d windows' % len(rows)
    window = _window(desktop, str(feeds.get('window') if feeds and feeds.get('window') else params.get('window') or ''))
    if action == 'read':
        limit = _int(params, 'max_items', 300, 1, 2000)
        rows = [_row(e) for e in window.descendants()[:limit]]
        return {'out': {'ok': True, 'window': window.window_text(), 'controls': rows}, 'items': rows}, '%d controls' % len(rows)
    element = _element(window, str(params.get('element') or ''))
    title, row, result = window.window_text(), _row(element), {'ok': True}  # read first: a press can remove the control
    text, in_page = str(params.get('text') or ''), _in_qt_page(element)
    settle = _int(params, 'settle_s', 2, 1, 30)
    _refuse_his_buttons(window, element)  # last, on the very control about to be pressed
    if action == 'invoke':
        from pywinauto.uia_defines import NoPatternInterfaceError
        try:
            element.iface_invoke.Invoke()  # a UIA pattern call: no cursor move, no key press
        except NoPatternInterfaceError:
            raise ValueError('%r cannot be pressed: it is disabled or not a button.' % row['name']) from None
        if in_page:
            result = _press_in_qt_page(window, element, settle)
    elif in_page:
        result = _type_in_qt_page(window, element, text, settle)
    else:
        element.iface_value.SetValue(text)
    return {'out': {**result, 'action': action, 'window': title, 'element': row}}, action if result['ok'] else 'not done'


# ---------------------------------------------------------- universal agent --
def universal_agent(params: Mapping[str, object], feeds: Mapping[str, object] | None = None, *, is_halted=None):
    """ArchHub's own agent: any model route, every ArchHub tool, the same Approve card. is_halted is the run's Stop;
    without a run (a step released from its Approve card) it is the app's own Stop."""
    from .host_exec import StoppedByUser
    from .native_agentic_loop import run_universal_agent
    feeds = feeds or {}
    task = str(feeds.get('task') or params.get('task') or '').strip()
    instructions = str(params.get('instructions') or '').strip()
    if not task and not instructions:
        raise ValueError('Wire a task or write instructions.')
    if is_halted is None:
        from .nograph_server import _SERVER
        is_halted = _SERVER.is_halted if _SERVER is not None else None
    result = run_universal_agent(task or 'Follow the instructions.', route=str(params.get('route') or AGENT_PARAMS['route']),
                                 instructions=instructions, max_steps=max(0, int(params.get('max_steps') or 0)),
                                 is_halted=is_halted)
    if result.get('stopped') and is_halted is not None and is_halted():   # Stop; a used-up step limit has its answer
        raise StoppedByUser('Stopped by you.')
    return {'result': result['answer'], 'steps': result['steps'], 'out': result}, str(result['answer'])[:120]


# ------------------------------------------------------------------ skills --
def adopt_skill(text: str = '', path: str = '', name: str = '') -> dict:
    """Adopt a skill from any agent (SKILL.md, a Goose recipe, a Gemini extension, AGENTS.md/GEMINI.md) into the Library."""
    from .session_files import SessionFiles
    files = SessionFiles()
    if path:
        return files.import_file(path)
    if not text.strip():
        raise ValueError('Give the skill text or an absolute file path.')
    return files.import_skill_text(text, name or 'SKILL.md')


def teach_skill(skill: str) -> dict:
    """A Library skill as a SKILL.md any other agent can install."""
    from .session_files import load_skills
    for loaded in load_skills():
        document = loaded['skill']
        if skill in (document.get('id'), document.get('title')):
            agent = next((n for n in document['nodes'] if n['type'] in ('agent.universal', 'thing.agent')), None)
            instructions = str((agent or {}).get('params', {}).get('instructions') or '')
            if instructions.startswith('---'):
                return {'ok': True, 'name': document['title'], 'skill_md': instructions}
            about = document.get('properties', {}).get('description') or document['title']
            return {'ok': True, 'name': document['title'], 'skill_md': '---\nname: %s\ndescription: %s\n---\n\n%s\n' % (
                re.sub(r'[^A-Za-z0-9_-]+', '-', document['title']).strip('-'), about, instructions or about)}
    return {'ok': False, 'error': 'No Library skill named %r.' % skill}


def _given(**values):
    return {key: value for key, value in values.items() if value is not None}


def register_computer_tools(server) -> None:
    """The MCP face of the same engines: every installed agent and the universal agent call these."""
    @server.tool(name='browse_read')
    def browse_read(url: str, selector: str = '', timeout_s: int | None = None, max_chars: int | None = None) -> dict:
        """Open a web page headless and read its text and accessibility snapshot; with a selector, also its items."""
        out, _label = browse_page({**BROWSE_PARAMS, 'url': url, 'action': 'extract' if selector else 'read',
                                   'selector': selector, **_given(timeout_s=timeout_s, max_chars=max_chars)})
        return out['out']

    @server.tool(name='browse_act')
    def browse_act(url: str, action: str, selector: str, text: str = '', timeout_s: int | None = None) -> dict:
        """Click or fill one element on a page (action click or fill). Waits for the Approve card."""
        out, _label = browse_page({**BROWSE_PARAMS, 'url': url, 'action': action, 'selector': selector, 'text': text,
                                   **_given(timeout_s=timeout_s)})
        return out['out']

    @server.tool(name='desktop_read')
    def desktop_read(window: str = '', max_items: int | None = None) -> dict:
        """List open windows, or read one window's controls (names, types, ids) through UI Automation."""
        out, _label = desktop_control({**DESKTOP_PARAMS, 'action': 'read' if window else 'windows', 'window': window,
                                       **_given(max_items=max_items)})
        return out['out']

    @server.tool(name='desktop_act')
    def desktop_act(window: str, element: str, action: str, text: str = '', idle_seconds: int | None = None) -> dict:
        """Invoke or set the text of one control (action invoke or set_text). Waits for the Approve card; never while the person works."""
        quiet = max(AGENT_IDLE_FLOOR, int(idle_seconds or 0))  # an agent never shortens the person's quiet time
        out, _label = desktop_control({**DESKTOP_PARAMS, 'action': action, 'window': window, 'element': element,
                                       'text': text, 'idle_seconds': quiet})
        return out['out']

    @server.tool(name='skill_adopt')
    def skill_adopt(text: str = '', path: str = '', name: str = '') -> dict:
        """Adopt a skill from any agent into the ArchHub Library: SKILL.md, Goose recipe, Gemini extension or AGENTS.md."""
        opened = adopt_skill(text=text, path=path, name=name)
        return {'ok': True, 'kind': opened['kind'], 'title': opened['document']['title'], 'path': opened['path']}

    @server.tool(name='skill_teach')
    def skill_teach(skill: str) -> dict:
        """Give one Library skill as a SKILL.md another agent can install."""
        return teach_skill(skill)


ENGINES = {'browse.page': browse_page, 'desktop.control': desktop_control, 'agent.universal': universal_agent}

# Library rows (native_host_tools.HOST_TOOLS shape): typed parameters and typed sockets. The rows own every default.
TOOL_ROWS = (
    {'id': 'browse_read', 'title': 'Browse', 'engine': 'browse.page', 'cat': 'connect',
     'sub': 'Open a web page and read, extract, click or fill',
     'params': {'url': '', 'action': 'read', 'selector': '', 'text': '', 'timeout_s': 20, 'max_chars': 20000},
     'ports': {'target': [{'id': 'url', 'type': 'text'}],
               'source': [{'id': 'text', 'type': 'text'}, {'id': 'snapshot', 'type': 'text'},
                          {'id': 'items', 'type': 'list'}, {'id': 'out', 'type': 'any'}]}},
    {'id': 'browse_act', 'title': 'Browse: click or fill', 'engine': 'browse.page', 'cat': 'connect',
     'sub': 'Click or fill one element on a page',
     'params': {'url': '', 'action': 'click', 'selector': '', 'text': '', 'timeout_s': 20, 'max_chars': 20000}},
    {'id': 'desktop_read', 'title': 'Desktop', 'engine': 'desktop.control', 'cat': 'connect',
     'sub': 'Read or act on a Windows program through UI Automation',
     'params': {'action': 'windows', 'window': '', 'element': '', 'text': '', 'max_items': 300, 'idle_seconds': 120, 'settle_s': 2},
     'ports': {'target': [{'id': 'window', 'type': 'text'}],
               'source': [{'id': 'items', 'type': 'list'}, {'id': 'out', 'type': 'any'}]}},
    {'id': 'desktop_act', 'title': 'Desktop: invoke or type', 'engine': 'desktop.control', 'cat': 'connect',
     'sub': 'Invoke or set the text of one control',
     'params': {'action': 'invoke', 'window': '', 'element': '', 'text': '', 'max_items': 300, 'idle_seconds': 120, 'settle_s': 2}},
    {'id': 'agent_universal', 'title': 'ArchHub agent', 'engine': 'agent.universal', 'cat': 'agents',
     'sub': 'Any model, every ArchHub tool, the same Approve card',
     'params': {'route': '', 'instructions': '', 'max_steps': 0},
     'ports': {'target': [{'id': 'task', 'type': 'text'}],
               'source': [{'id': 'result', 'type': 'text'}, {'id': 'steps', 'type': 'list'}]}},
)
for _tool_row in TOOL_ROWS:  # each socket's type follows its parameter's own default
    _tool_row['types'] = {key: 'integer' if type(value) is int else 'text' for key, value in _tool_row['params'].items()}
BROWSE_PARAMS, DESKTOP_PARAMS, AGENT_PARAMS = (TOOL_ROWS[0]['params'], TOOL_ROWS[2]['params'], TOOL_ROWS[4]['params'])

__all__ = ['ACTING', 'ENGINES', 'TOOL_ROWS', 'adopt_skill', 'browse_page', 'desktop_control', 'idle_seconds',
           'needs_approval', 'register_computer_tools', 'teach_skill', 'universal_agent']
