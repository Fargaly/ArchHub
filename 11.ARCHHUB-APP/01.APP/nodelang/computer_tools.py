"""ArchHub's own browser, desktop control, universal agent and skill adoption: one owner for every model.

Founder 2026-12-03: every capability any vendor agent has (browser use, computer use, skills) is ArchHub's
own, usable the same way by any model through ArchHub's built-in universal agent and by every installed
agent through the archhub-agent MCP connector.

- Browse drives the installed Microsoft Edge or Chrome headless through Playwright (Apache-2.0). It
  downloads no browser, keeps no session and never touches the person's own browser.
- Desktop reads Windows programs through UI Automation (pywinauto, already shipped) and acts only through
  UIA patterns (Invoke, Value): it never moves the mouse or types. It refuses to act while the person is
  using the PC (GOVERNANCE F13).
- A click, a fill, an invoke or a set_text can send or change something outside the document, so each
  one waits for the Approve card on the canvas (session_files) and for agents (command_registry).
"""
from __future__ import annotations

import re
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Mapping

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


_FLOW = threading.local()  # one browse call (sync Playwright runs its route handlers on the calling thread)


def _serve(route):
    """Answer one page request through the pinned fetcher; a refused hop is aborted before anything is sent."""
    from http.client import HTTPException
    from .agent_parity_tools import fetch_pinned
    request = route.request
    try:
        status, headers, body, final = fetch_pinned(
            request.url, request.method, {k: v for k, v in request.headers.items() if k.lower() not in _HOP_HEADERS},
            request.post_data_buffer, skip_hosts=getattr(_FLOW, 'skip_hosts', ()))
    except (OSError, ValueError, HTTPException):
        route.abort()
        return
    if request.is_navigation_request() and request.frame.parent_frame is None:
        _FLOW.final = final  # the page's own address after redirects (fetch_pinned followed them, not the browser)
    route.fulfill(status=status, body=body,
                  headers={k: v for k, v in headers.items() if k.lower() not in _HOP_HEADERS})


def _browse(url, action, selector, text, timeout_ms, max_chars, html=False, skip_hosts=()):
    _FLOW.skip_hosts, _FLOW.final = tuple(skip_hosts), None
    try:
        from playwright.sync_api import Error as PlaywrightError, sync_playwright
    except ImportError:
        return {'ok': False, 'error': 'Browse needs Playwright, which this install does not have yet.'}
    from .hidden_children import install
    install()  # the driver's node.exe gets CREATE_NO_WINDOW when this process has no console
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
            response = page.goto(url, timeout=timeout_ms, wait_until='domcontentloaded')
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
                    'items': [item[:2000] for item in items],
                    'status': response.status if response else None,
                    **({'html': page.content(), 'final_url': _FLOW.final or page.url} if html else {})}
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
    from urllib.parse import urlsplit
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
    go = str(params.get('go') or '').strip()
    mode = 'outline' if go else str(params.get('mode') or 'text')
    if mode not in ('text', 'outline'):
        raise ValueError('mode is text or outline.')
    from .agent_parity_tools import _OUTLINES, _admit, keep_outline, outline_link, outline_of, outline_owner, outline_view
    key = ('browse', outline_owner(str(params.get('session') or 'browse')), url)  # per connection, never per name
    from .agent_work import redact
    if go and action in ('read', 'extract'):  # read and find use the page already rendered; follow opens the link
        if key not in _OUTLINES:
            first = browse_page({**params, 'url': url, 'go': '', 'mode': 'outline'})
            if key not in _OUTLINES:  # the page did not open: its answer says why
                return first
        target = outline_link(_OUTLINES[key], go)
        if target:  # a new page: the one decision admits it, as web_fetch's follow does
            held = _admit('browse_read', {'url': target}, str(params.get('session') or ''))
            if held:
                return {'out': held, 'text': '', 'snapshot': '', 'items': []}, 'Waiting for approval'
            return browse_page({**params, 'url': target, 'action': 'read', 'selector': '', 'go': '', 'mode': 'outline'})
        outline = _OUTLINES[key]
        view =outline_view(outline, go, int(params.get('budget') or 0))  # its text is redacted line by line
        out = {**redact({'ok': True, 'action': action, 'url': outline['url'], 'title': outline['title'],
                         'mode': 'outline', **{k: v for k, v in view.items() if k != 'text'}}), 'text': view['text']}
        return {'out': out, 'text': out['text'], 'snapshot': '', 'items': []}, ('outline %s' % out['title'])[:120]
    # Playwright's sync API refuses to run inside an asyncio loop (the MCP server's): give it its own thread.
    with ThreadPoolExecutor(1, thread_name_prefix='archhub-browse') as pool:
        out = pool.submit(_browse, url, action, selector, str(params.get('text') or ''), timeout_ms,
                          max_chars, mode == 'outline',
                          [str(s) for s in params.get('skip_hosts') or () if isinstance(s, str)]
                          ).result(timeout=timeout_ms / 1000 * 4 + 30)
    if 'html' in out:  # the same outline renderer as web_fetch, on the page as the browser rendered it
        # links resolve against the page's own address after redirects; the rendered DOM goes no further
        outline = {**outline_of(out.pop('html'), out.pop('final_url')), 'title': redact(out.get('title') or '')}
        keep_outline(key, outline)
        view = outline_view(outline, '', int(params.get('budget') or 0))
        out.update(mode='outline', text=view['text'], snapshot='', more=view['more'], blocks=len(outline['items']))
    view_text = out.pop('text') if out.get('mode') == 'outline' else None  # already redacted line by line
    out = redact(out)  # page text goes to a model: no credential shape leaves here
    if view_text is not None:
        out['text'] = view_text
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
    if action == 'invoke':
        element.iface_invoke.Invoke()  # a UIA pattern call: no cursor move, no key press
    else:
        element.iface_value.SetValue(str(params.get('text') or ''))
    return {'out': {'ok': True, 'action': action, 'window': window.window_text(), 'element': _row(element)}}, action


# ---------------------------------------------------------- universal agent --
def universal_agent(params: Mapping[str, object], feeds: Mapping[str, object] | None = None):
    """BABOOM on the canvas: the same loop BABOOM runs (D-093): any model route, every ArchHub tool, the same Approve
    card. A blank route takes BABOOM's route list from the one resolver; the node runs whether or not the companion is on."""
    from .model_router import resolve
    from .native_agentic_loop import run_universal_agent
    feeds = feeds or {}
    task = str(feeds.get('task') or params.get('task') or '').strip()
    instructions = str(params.get('instructions') or '').strip()
    if not task and not instructions:
        raise ValueError('Wire a task or write instructions.')
    route, *fallbacks = resolve('BABOOM', model=str(params.get('route') or AGENT_PARAMS['route']) or None)
    result = run_universal_agent(task or 'Follow the instructions.', route=route, instructions=instructions,
                                 max_steps=_int(params, 'max_steps', 12, 1, 32),
                                 **({'fallback_routes': fallbacks} if fallbacks else {}))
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


# The agent face of the same engines (integrations.py rows): every installed agent and the universal agent call these.
def browse_read(url: str, selector: str = '', timeout_s: int | None = None, max_chars: int | None = None,
                mode: str = 'text', budget: int = 0, go: str = '', session: str = '') -> dict:
    """Open a web page headless and read its text and accessibility snapshot; with a selector, also its items.
    mode outline: web_fetch's numbered view of the rendered page; go = read <n>, follow <n> or find <text>."""
    out, _label = browse_page({**BROWSE_PARAMS, 'url': url, 'action': 'extract' if selector else 'read',
                               'selector': selector, 'mode': mode, 'budget': budget, 'go': go,
                               'session': session, **_given(timeout_s=timeout_s, max_chars=max_chars)})
    return out['out']


def browse_act(url: str, action: str, selector: str, text: str = '', timeout_s: int | None = None) -> dict:
    """Click or fill one element on a page (action click or fill). Waits for the Approve card."""
    out, _label = browse_page({**BROWSE_PARAMS, 'url': url, 'action': action, 'selector': selector, 'text': text,
                               **_given(timeout_s=timeout_s)})
    return out['out']


def desktop_read(window: str = '', max_items: int | None = None) -> dict:
    """List open windows, or read one window's controls (names, types, ids) through UI Automation."""
    out, _label = desktop_control({**DESKTOP_PARAMS, 'action': 'read' if window else 'windows', 'window': window,
                                   **_given(max_items=max_items)})
    return out['out']


def desktop_act(window: str, element: str, action: str, text: str = '', idle_seconds: int | None = None) -> dict:
    """Invoke or set the text of one control (action invoke or set_text). Waits for the Approve card; never while the person works."""
    quiet = max(AGENT_IDLE_FLOOR, int(idle_seconds or 0))  # an agent never shortens the person's quiet time
    out, _label = desktop_control({**DESKTOP_PARAMS, 'action': action, 'window': window, 'element': element,
                                   'text': text, 'idle_seconds': quiet})
    return out['out']


def skill_adopt(text: str = '', path: str = '', name: str = '') -> dict:
    """Adopt a skill from any agent into the ArchHub Library: SKILL.md, Goose recipe, Gemini extension or AGENTS.md."""
    opened = adopt_skill(text=text, path=path, name=name)
    return {'ok': True, 'kind': opened['kind'], 'title': opened['document']['title'], 'path': opened['path']}


ENGINES = {'browse.page': browse_page, 'desktop.control': desktop_control, 'agent.universal': universal_agent}

# Library rows (native_host_tools.HOST_TOOLS shape): typed parameters and typed sockets. The rows own every default.
TOOL_ROWS = (
    {'id': 'browse_read', 'title': 'Browse', 'engine': 'browse.page', 'cat': 'connect',
     'sub': 'Open a web page and read, extract, click or fill',
     'params': {'url': '', 'action': 'read', 'selector': '', 'text': '', 'timeout_s': 20, 'max_chars': 20000,
                'mode': 'text', 'budget': 0, 'go': ''},  # budget 0 = Settings › Agents › Web reader
     'ports': {'target': [{'id': 'url', 'type': 'text'}],
               'source': [{'id': 'text', 'type': 'text'}, {'id': 'snapshot', 'type': 'text'},
                          {'id': 'items', 'type': 'list'}, {'id': 'out', 'type': 'any'}]}},
    {'id': 'browse_act', 'title': 'Browse: click or fill', 'engine': 'browse.page', 'cat': 'connect',
     'sub': 'Click or fill one element on a page',
     'params': {'url': '', 'action': 'click', 'selector': '', 'text': '', 'timeout_s': 20, 'max_chars': 20000}},
    {'id': 'desktop_read', 'title': 'Desktop', 'engine': 'desktop.control', 'cat': 'connect',
     'sub': 'Read or act on a Windows program through UI Automation',
     'params': {'action': 'windows', 'window': '', 'element': '', 'text': '', 'max_items': 300, 'idle_seconds': 120},
     'ports': {'target': [{'id': 'window', 'type': 'text'}],
               'source': [{'id': 'items', 'type': 'list'}, {'id': 'out', 'type': 'any'}]}},
    {'id': 'desktop_act', 'title': 'Desktop: invoke or type', 'engine': 'desktop.control', 'cat': 'connect',
     'sub': 'Invoke or set the text of one control',
     'params': {'action': 'invoke', 'window': '', 'element': '', 'text': '', 'max_items': 300, 'idle_seconds': 120}},
    {'id': 'agent_universal', 'title': 'BABOOM', 'engine': 'agent.universal', 'cat': 'agents',
     'sub': 'Any model, every ArchHub tool, the same Approve card',
     'params': {'route': '', 'instructions': '', 'max_steps': 12},
     'ports': {'target': [{'id': 'task', 'type': 'text'}],
               'source': [{'id': 'result', 'type': 'text'}, {'id': 'steps', 'type': 'list'}]}},
)
for _tool_row in TOOL_ROWS:  # each socket's type follows its parameter's own default
    _tool_row['types'] = {key: 'integer' if type(value) is int else 'text' for key, value in _tool_row['params'].items()}
BROWSE_PARAMS, DESKTOP_PARAMS, AGENT_PARAMS = (TOOL_ROWS[0]['params'], TOOL_ROWS[2]['params'], TOOL_ROWS[4]['params'])

__all__ = ['ACTING', 'ENGINES', 'TOOL_ROWS', 'adopt_skill', 'browse_act', 'browse_page', 'browse_read', 'desktop_act',
           'desktop_control', 'desktop_read', 'idle_seconds', 'needs_approval', 'skill_adopt', 'teach_skill',
           'universal_agent']
