"""Research Library: every link he sends becomes a result ArchHub gains (Brief A; founder R113, R131, R205).

Founder: "هو أنا ببعتلك كسم الريسرش ده علشان تعمل لي تسجيل في اللايبراري وخلاص" (do I send you research only so you
file it in the library?). So one built-in workflow, the same for every model and every agent: read or watch the
link, scan the creator's recent public posts, try it hands-on in a temporary folder, then adopt, fit or drop.
A verdict is refused until a trial ran.

One owner, one file (spec 3.1): <state>/research/library.json, replaced atomically, following the ArchHub account
(account_sync namespace research/). The Studio's Research -> Distill rows live here too (social_surface reads and
writes them through this owner). The plan workbook has one writer: a decided row waits here as
workbook.state = "Waiting for the workbook writer"; the writer reads this file (feed_path) and calls filed().
Nothing here opens the workbook.

Reads go through agent_parity_tools (web_fetch, watch_video, web_search, fetch_pinned): content is redacted and
untrusted. The trial runs through shell_run, so the one decision (hook_decision) admits or holds it.
"""
import json
import shutil
import tempfile
import threading
import time
import uuid
from pathlib import Path
from urllib import parse as urlparse

from . import agent_parity_tools as tools

RESEARCH_NODE = {'id': 'research.link', 'params': {'creator_posts': 25, 'read_chars': 12000, 'log_chars': 8000,
                                                   'library_cards': 30, 'trial_timeout_s': 300}}
LIMITS = RESEARCH_NODE['params']
VERDICTS = ('adopt', 'fit', 'drop')
VIDEO_HOSTS = ('youtube.com', 'youtu.be', 'instagram.com', 'tiktok.com', 'vimeo.com')
WAITING = 'Waiting for the workbook writer'
SYNC_PATH = 'research/library.json'
_LOCK = threading.RLock()
_MANIFESTS = ('package.json', 'pyproject.toml', 'setup.py', 'requirements.txt', 'Cargo.toml', 'go.mod', 'Dockerfile',
              'mcp.json', 'SKILL.md', 'AGENTS.md')


# ---- the owner file --------------------------------------------------------------------------------

def feed_path():
    from .user_paths import state_directory
    return state_directory() / 'research' / 'library.json'


def _store():
    from .nograph_server import JsonFile
    return JsonFile(feed_path(), {'rows': []})


def rows():
    return list(_store().read().get('rows') or [])


def _write(held):
    store = _store()
    with _LOCK:
        store.write({'rows': held})
    _follow_account(held)
    return held


def _follow_account(held):
    """The account copy follows each save in the background; an unreached account is retried on restore."""
    from . import account_sync
    try:
        if not account_sync.signed_in():
            return
    except OSError:  # no readable account session: the local save stands, restore uploads it later
        return
    content = account_sync.canonical({'rows': held})
    threading.Thread(target=account_sync.put, args=(SYNC_PATH, content), daemon=True).start()


def save_row(row):
    """Insert or replace one row by id (the Studio's Research -> Distill and the agent workflow share it)."""
    with _LOCK:
        held = [r for r in rows() if r.get('id') != row['id']]
        held.append(dict(row, updated=time.time()))
        _write(held)
    return row


def _row(identity):
    found = [r for r in rows() if r.get('id') == identity]
    if len(found) != 1:
        raise ValueError('No research row %s. Use research.list.' % identity)
    return found[0]


def _merge(*copies):
    """Rows from every copy, the newest version of each id kept."""
    joined = {}
    for held in copies:
        for row in held:
            if row.get('id') and row.get('updated', 0) >= joined.get(row['id'], {}).get('updated', -1):
                joined[row['id']] = row
    return sorted(joined.values(), key=lambda r: r.get('created', r.get('updated', 0)))


def _account_items():
    from . import account_sync
    return {SYNC_PATH: ({}, account_sync.canonical({'rows': rows()}))}


def _account_cache(path, content):
    if path == SYNC_PATH:
        with _LOCK:
            _store().write({'rows': _merge(rows(), json.loads(content).get('rows') or [])})


def _account_merge(path, local, account):
    from . import account_sync
    return account_sync.canonical({'rows': _merge(json.loads(local).get('rows') or [],
                                                  json.loads(account).get('rows') or [])})


def register_with_account():
    """The research/ namespace of the account-sync owner (idempotent)."""
    from . import account_sync
    account_sync.register('research/', items=_account_items, cache=_account_cache, drop=lambda path, meta: None,
                          conflict_copies=False, merge=_account_merge)


register_with_account()


# ---- the workflow steps ----------------------------------------------------------------------------

def _github(url):
    parts = urlparse.urlsplit(url)
    if (parts.hostname or '').lower() not in ('github.com', 'www.github.com'):
        return None
    path = [p for p in parts.path.split('/') if p]
    return (path[0], path[1].removesuffix('.git') if len(path) > 1 else '') if path else None


def _is_video(url):
    parts = urlparse.urlsplit(url)
    host = (parts.hostname or '').lower()
    return Path(parts.path).suffix.lower() in tools.VIDEO_TYPES or any(
        host == h or host.endswith('.' + h) for h in VIDEO_HOSTS)


def _source(source):
    source = str(source or '').strip()
    if not source.lower().startswith(('http://', 'https://')):
        raise ValueError('Give the link to research (http or https).')
    return source


def read(source, session=''):
    """Read or watch the link; one new Research Library row with an honest read depth."""
    from .agent_work import redact
    url = _source(source)
    row = {'id': uuid.uuid4().hex[:12], 'source': url, 'title': url, 'created': time.time(),
           'by': session or 'agent', 'status': 'Read', 'trials': []}
    try:
        if _is_video(url):
            answer = tools.watch_video(url, question='What does it show or teach: which tool, method or idea?',
                                       session=session)
            if answer.get('approvalId'):
                return answer
            words = len(answer.get('transcript', '').split())
            row.update(kind='video', summary=answer['summary'], transcript=answer.get('transcript', ''),
                       read_depth='Watched: %d frames of %.0f s, transcript %d words' % (
                           answer['frames_seen'], answer['duration_s'], words))
        else:
            answer = tools.web_fetch(url, LIMITS['read_chars'], session=session)
            if answer.get('approvalId'):
                return answer
            text = answer['text']
            row.update(kind='page', summary=text[:600], text=text, url=answer['url'],
                       title=next((line for line in text.splitlines() if line.strip()), url)[:200],
                       read_depth='Read: %d characters%s' % (len(text), ', cut at the limit' if answer.get('cut') else ''))
    except Exception as failed:  # noqa: BLE001 - an unreadable link is still recorded, with the reason, never as read
        row.update(kind='unread', summary='', read_depth='Not read: %s' % redact(str(failed))[:300])
    row['untrusted'] = True
    save_row(row)
    return {'ok': True, 'id': row['id'], 'kind': row['kind'], 'read_depth': row['read_depth'],
            'summary': row['summary'], 'untrusted': True, 'note': tools.UNTRUSTED_NOTE}


def _creator_posts(url, limit, session):
    gh = _github(url)
    if gh:
        status, _headers, body, _final = tools.fetch_pinned(
            'https://api.github.com/users/%s/repos?sort=pushed&per_page=%d' % (urlparse.quote(gh[0]), limit),
            headers={'User-Agent': 'ArchHub research', 'Accept': 'application/vnd.github+json'})
        if status != 200:
            raise ValueError('GitHub answered %s for %s' % (status, gh[0]))
        return gh[0], [{'title': r['full_name'], 'url': r['html_url'], 'when': r.get('pushed_at') or '',
                        'text': r.get('description') or ''} for r in json.loads(body)]
    if _is_video(url):
        ytdlp = tools._tool('ytdlp', 'yt-dlp.exe')
        base = ['--ignore-config', '--no-progress', '--use-extractors', 'default,-generic', '-J']
        first = tools._quiet([ytdlp, *base, '--skip-download', '--no-playlist', '--', url], 120)
        if first.returncode:
            raise ValueError((first.stderr or b'').decode('utf-8', 'replace').strip().splitlines()[-1][:300])
        info = json.loads(first.stdout)
        channel = info.get('channel_url') or info.get('uploader_url')
        if not channel:
            raise ValueError('The video names no public channel page.')
        if 'youtube.com' in channel and not channel.rstrip('/').endswith('/videos'):
            channel = channel.rstrip('/') + '/videos'
        listed = tools._quiet([ytdlp, *base, '--flat-playlist', '--playlist-end', str(limit), '--', channel], 180)
        if listed.returncode:
            raise ValueError((listed.stderr or b'').decode('utf-8', 'replace').strip().splitlines()[-1][:300])
        whole = json.loads(listed.stdout)
        return info.get('channel') or info.get('uploader') or channel, [
            {'title': e.get('title') or '', 'url': e.get('url') or e.get('webpage_url') or '',
             'when': str(e.get('upload_date') or ''), 'text': ''} for e in whole.get('entries') or []][:limit]
    host = urlparse.urlsplit(url).hostname
    found = tools.web_search('site:%s' % host, limit, session=session)
    return host, [{'title': r['title'], 'url': r['url'], 'when': '', 'text': r['snippet']} for r in found.get('results', [])]


def creator_scan(identity, session=''):
    """The same creator's recent public posts (GitHub repos, a channel's videos, or the site's pages)."""
    from .agent_work import redact
    row = _row(identity)
    try:
        creator, posts = _creator_posts(row['source'], int(LIMITS['creator_posts']), session)
        posts = [{k: redact(str(v))[:400] for k, v in post.items()} for post in posts]
        row['creator'] = {'name': redact(str(creator)), 'posts': posts,
                          'depth': '%d recent public posts listed' % len(posts)}
    except Exception as failed:  # noqa: BLE001 - recorded with its reason; the scan is never claimed
        row['creator'] = {'name': '', 'posts': [], 'depth': 'Creator scan failed: %s' % redact(str(failed))[:300]}
    save_row(row)
    return {'ok': True, 'id': identity, **row['creator'], 'untrusted': True, 'note': tools.UNTRUSTED_NOTE}


def _inventory(folder):
    lines = []
    for root in [folder, *[p for p in folder.iterdir() if p.is_dir() and not p.name.startswith('.')]][:3]:
        for name in _MANIFESTS:
            if (root / name).is_file():
                lines.append('found %s' % (root / name).relative_to(folder))
        readme = next((p for p in root.glob('README*') if p.is_file()), None)
        if readme:
            head = readme.read_text(encoding='utf-8', errors='replace').splitlines()[:25]
            lines.append('--- %s (first lines) ---\n%s' % (readme.relative_to(folder), '\n'.join(head)))
    return '\n'.join(lines)


def trial(identity, command='', session=''):
    """A hands-on try in a new temporary folder through the one decision; the log stays on the row."""
    from .agent_work import redact
    row = _row(identity)
    command = str(command or '').strip()
    if not command:
        gh = _github(row['source'])
        if not gh or not gh[1]:
            raise ValueError('Give the trial command: what you try hands-on from what you read '
                             '(it runs in a new temporary folder).')
        # No percent signs: cmd.exe expands them.
        command = 'git clone --depth 1 --quiet https://github.com/%s/%s.git repo && git -C repo log -1 --oneline' % gh
    folder = Path(tempfile.mkdtemp(prefix='archhub-research-'))
    try:
        answer = tools.shell_run(command, str(folder), 'cmd', float(LIMITS['trial_timeout_s']), session=session)
        if answer.get('approvalId'):
            return answer
        log = '%s\n%s' % (answer.get('output', ''), _inventory(folder))
    finally:
        shutil.rmtree(folder, onerror=lambda f, p, _e: (Path(p).chmod(0o700), f(p)))
    entry = {'command': command, 'exit_code': answer.get('exit_code'), 'at': time.time(), 'by': session or 'agent',
             'log': redact(log)[:int(LIMITS['log_chars'])]}
    row['trials'] = [*row.get('trials', []), entry]
    row['status'] = 'Tried'
    save_row(row)
    return {'ok': True, 'id': identity, **entry}


def verdict(identity, verdict, reason, mechanism='', lane='', session=''):
    """Adopt, fit or drop, with the mechanism and the running lane it maps to. Refused until a trial ran."""
    from .agent_work import redact
    if verdict not in VERDICTS:
        raise ValueError('Choose adopt, fit or drop.')
    if not str(reason or '').strip():
        raise ValueError('Say why, from what was read and tried.')
    row = _row(identity)
    if not any(t.get('exit_code') is not None for t in row.get('trials', [])):
        raise ValueError('No trial ran for this link. Run research.trial first: filing a row without a trial is '
                         'not research.')
    row.update(verdict=verdict, reason=redact(str(reason)), mechanism=redact(str(mechanism or '')),
               lane=redact(str(lane or '')), decided_by=session or 'agent', decided_at=time.time(),
               status='Decided: %s' % verdict)
    row['workbook'] = {'state': WAITING, 'sheet': 'LEDGER', 'row': {
        'Item': row['title'][:200], 'Source': row['source'], 'Verdict': verdict, 'Why': row['reason'][:1000],
        'Mechanism': row['mechanism'], 'Lane': row['lane'], 'Read depth': row.get('read_depth', ''),
        'Evidence': 'research/library.json#%s' % identity}}
    save_row(row)
    return {'ok': True, 'id': identity, 'verdict': verdict, 'read_depth': row.get('read_depth', ''),
            'trials': len(row['trials']), 'workbook': row['workbook']['state'], 'feed': str(feed_path())}


def filed(identity, ledger_row, session=''):
    """The workbook writer says where the row landed; the Research Library row shows it."""
    row = _row(identity)
    if not row.get('workbook'):
        raise ValueError('This row has no verdict yet.')
    row['workbook'] = dict(row['workbook'], state='Filed', ledger_row=str(ledger_row), filed_by=session or 'agent')
    save_row(row)
    return {'ok': True, 'id': identity, 'workbook': 'Filed', 'ledger_row': str(ledger_row)}


def listing(limit=30, waiting=False):
    held = [r for r in rows() if not waiting or (r.get('workbook') or {}).get('state') == WAITING]
    shown = [{k: r.get(k) for k in ('id', 'source', 'title', 'kind', 'status', 'read_depth', 'verdict', 'reason',
                                    'mechanism', 'lane')} | {'trials': len(r.get('trials', [])),
                                                             'creator': (r.get('creator') or {}).get('depth', ''),
                                                             'workbook': r.get('workbook')}
             for r in held[-max(1, int(limit)):]]
    return {'ok': True, 'rows': shown, 'feed': str(feed_path())}


def run(source, command='', session=''):
    """The whole workflow up to the trial in one call; the verdict stays the agent's judgement (research.verdict)."""
    first = read(source, session)
    if first.get('approvalId'):
        return first
    scan = creator_scan(first['id'], session)
    repo = _github(_source(source))
    tried = trial(first['id'], command, session) if command or (repo and repo[1]) else None
    return {'ok': True, 'id': first['id'], 'read': first, 'creator': {k: scan[k] for k in ('name', 'depth', 'posts')},
            'trial': tried, 'next': 'Decide with research.verdict (adopt, fit or drop).'
                                     if tried and not tried.get('approvalId')
                                     else 'Run research.trial with a hands-on command, then research.verdict.'}


# ---- the MCP connector (any vendor's agent) --------------------------------------------------------

def register_research_tools(server):
    from mcp.server.fastmcp import Context

    def who(ctx):
        try:
            return 'agent:' + ctx.session.client_params.clientInfo.name
        except Exception:  # noqa: BLE001 - a client that sends no name is still one agent session
            return 'agent'

    @server.tool(name='research.run')
    def research_run(source: str, ctx: Context, command: str = '') -> dict:
        """Research a link: read or watch it, scan the creator's recent public posts, try it hands-on in a temporary folder (a GitHub repo is cloned by default; otherwise give command). Then call research.verdict."""
        return run(source, command, session=who(ctx))

    @server.tool(name='research.trial')
    def research_trial(id: str, ctx: Context, command: str = '') -> dict:
        """Try a researched link hands-on: the command runs in a new temporary folder; the log stays on the row."""
        return trial(id, command, session=who(ctx))

    @server.tool(name='research.verdict')
    def research_verdict(id: str, verdict: str, reason: str, ctx: Context, mechanism: str = '', lane: str = '') -> dict:
        """Decide adopt, fit or drop for a researched link (refused until a trial ran). The Research Library row is kept and its workbook row waits for the one workbook writer."""
        return verdict_(id, verdict, reason, mechanism, lane, session=who(ctx))

    @server.tool(name='research.list')
    def research_list(limit: int = 30, waiting: bool = False) -> dict:
        """The Research Library rows; waiting=True lists the decided rows the workbook writer has not filed yet."""
        return listing(limit, waiting)

    @server.tool(name='research.filed')
    def research_filed(id: str, ledger_row: str, ctx: Context) -> dict:
        """For the workbook writer: record the workbook row a decided research row landed in."""
        return filed(id, ledger_row, session=who(ctx))

    @server.tool(name='research.workflow')
    def research_workflow_tool(ctx: Context) -> dict:
        """Place the Research link workflow (research-link.archhub) among the Library's saved workflows."""
        return workflow(who(ctx))


verdict_ = verdict

# The D-076 row (integrations.integration / tool shape), for integrations.declare() once that layer is on main;
# until then register_research_tools above serves the same tools. A param default of None marks it required
# (integrations.REQUIRED at declare time).
_E = 'research_links:'
INTEGRATION = {
    'id': 'research-link', 'title': 'Research link', 'type': 'recurring', 'owner': 'research_links', 'icon': 'search',
    'account': 'none', 'triggers': [], 'health': '', 'quality': 'bronze', 'state': '', 'tools': [
        {'name': name, 'op': op, 'class': cls, 'engine': _E + engine, 'description': '', 'params': params,
         'title': '', 'untrusted_output': untrusted, 'admits': admits, 'node': node, 'hand': False, 'context': ''}
        for name, op, cls, engine, params, untrusted, admits, node in (
            ('research.run', 'write', 'write-own', 'run', {'source': ('text', None), 'command': ('text', '')},
             True, True, 'research.read'),
            ('research.trial', 'write', 'run-code', 'trial', {'id': ('text', None), 'command': ('text', '')},
             False, True, 'research.trial'),
            ('research.verdict', 'write', 'write-own', 'verdict',
             {'id': ('text', None), 'verdict': ('choice', None), 'reason': ('text', None), 'mechanism': ('text', ''),
              'lane': ('text', '')}, False, False, 'research.verdict'),
            ('research.list', 'read', 'read', 'listing', {'limit': ('integer', 30), 'waiting': ('bool', False)},
             False, False, 'research.row'),
            ('research.filed', 'write', 'write-own', 'filed', {'id': ('text', None), 'ledger_row': ('text', None)},
             False, False, ''),
            ('research.workflow', 'write', 'write-own', 'workflow', {}, False, False, ''))]}


# ---- canvas nodes and Library cards (everything is a node) -----------------------------------------

def _engine(step, outputs, display):
    def engine(params, feeds, **_context):
        merged = {**params, **{k: v for k, v in dict(feeds or {}).items() if v not in (None, '')}}
        answer = step(merged)
        if answer.get('approvalId'):
            return {'approvalId': answer['approvalId']}, 'Waiting for approval'
        return outputs(answer), display(answer)
    return engine


_P, _A = tools._port, tools._param
RESEARCH_ENGINES = {
    'research.read': {
        'engine': 'research.read', 'cat': 'skill', 'pure': False, 'title': 'Research: read link',
        'sub': 'Read or watch a link; a new Research Library row',
        'run': _engine(lambda p: read(p.get('source', ''), 'canvas'),
                       lambda a: {'id': a['id'], 'summary': a['summary'], 'read_depth': a['read_depth']},
                       lambda a: a['read_depth']),
        'in': [], 'out': [_P('id', 'string'), _P('summary', 'string'), _P('read_depth', 'string')],
        'params': {'source': ''}, 'paramDefs': [_A('source', 'Link', 'text')]},
    'research.creator_scan': {
        'engine': 'research.creator_scan', 'cat': 'skill', 'pure': False, 'title': 'Research: creator scan',
        'sub': "The creator's recent public posts",
        'run': _engine(lambda p: creator_scan(p.get('id', ''), 'canvas'),
                       lambda a: {'id': a['id'], 'posts': a['posts']}, lambda a: a['depth']),
        'in': [_P('id', 'string')], 'out': [_P('id', 'string'), _P('posts', 'list')], 'params': {}, 'paramDefs': []},
    'research.trial': {
        'engine': 'research.trial', 'cat': 'skill', 'pure': False, 'title': 'Research: trial',
        'sub': 'Try it hands-on in a temporary folder',
        'run': _engine(lambda p: trial(p.get('id', ''), p.get('command', ''), 'canvas'),
                       lambda a: {'id': a['id'], 'log': a['log'], 'exit_code': a['exit_code']},
                       lambda a: 'exit %s' % a['exit_code']),
        'in': [_P('id', 'string')], 'out': [_P('id', 'string'), _P('log', 'string'), _P('exit_code', 'number')],
        'params': {'command': ''}, 'paramDefs': [_A('command', 'Trial command (blank: clone a GitHub repo)', 'text')]},
    'research.verdict': {
        'engine': 'research.verdict', 'cat': 'skill', 'pure': False, 'title': 'Research: verdict',
        'sub': 'Adopt, fit or drop; the Library row and the workbook row',
        'run': _engine(lambda p: verdict(p.get('id', ''), p.get('verdict', ''), p.get('reason', ''),
                                         p.get('mechanism', ''), p.get('lane', ''), 'canvas'),
                       lambda a: {'verdict': a['verdict'], 'workbook': a['workbook']},
                       lambda a: a['verdict']),
        'in': [_P('id', 'string')], 'out': [_P('verdict', 'string'), _P('workbook', 'string')],
        'params': {'verdict': 'fit', 'reason': '', 'mechanism': '', 'lane': ''},
        'paramDefs': [_A('verdict', 'Verdict', 'choice', options=list(VERDICTS)), _A('reason', 'Why', 'text'),
                      _A('mechanism', 'Mechanism', 'text'), _A('lane', 'Running lane', 'text')]},
    # One Research Library row as a card: its result can be wired into any canvas.
    'research.row': {
        'engine': 'research.row', 'cat': 'skill', 'pure': True, 'title': 'Research row', 'sub': 'One Research Library row',
        'run': _engine(lambda p: {'row': _row(p.get('id', ''))},
                       lambda a: {'source': a['row']['source'], 'verdict': a['row'].get('verdict', ''),
                                  'reason': a['row'].get('reason', '')},
                       lambda a: a['row'].get('status', '')),
        'in': [], 'out': [_P('source', 'string'), _P('verdict', 'string'), _P('reason', 'string')],
        'params': {'id': ''}, 'paramDefs': [_A('id', 'Row', 'text')]},
}
for _spec in RESEARCH_ENGINES.values():
    _spec['budget'] = {'seconds': tools.LIMITS['max_timeout_s']}


def _card(item, engine, title=None, sub=None, params=None):
    spec = RESEARCH_ENGINES[engine]
    return {'id': item, 'cat': spec['cat'], 'title': title or spec['title'], 'sub': sub or spec['sub'], 'engine': engine,
            'params': dict(params if params is not None else spec['params']), 'pure': spec['pure'],
            'budget': dict(spec['budget']), 'paramDefs': [dict(d) for d in spec['paramDefs']],
            'ports': {'source': list(spec['out']), 'target': list(spec['in'])}}


def research_items():
    """Library cards: the four workflow nodes, then the newest Research Library rows (read live from the owner)."""
    items = [_card('research:' + engine.split('.', 1)[1], engine) for engine in RESEARCH_ENGINES if engine != 'research.row']
    for row in rows()[-int(LIMITS['library_cards']):]:
        items.append(_card('research:row:' + row['id'], 'research.row', (row.get('title') or row['source'])[:80],
                           '%s · %s' % (row.get('verdict') or row.get('decision') or row.get('status', ''),
                                        row.get('read_depth', '')), {'id': row['id']}))
    return items


def workflow(session=''):
    """research-link.archhub among the saved workflows (the Library's skills): read -> creator scan -> trial -> verdict."""
    from . import canvas_documents as docs
    from .user_paths import sessions_directory
    path = sessions_directory() / 'research-link.archhub'
    if path.exists():
        return {'ok': True, 'path': str(path), 'created': False}
    path.parent.mkdir(parents=True, exist_ok=True)
    steps = ['research.read', 'research.creator_scan', 'research.trial', 'research.verdict']

    def change(document):
        placed = []
        for index, engine in enumerate(steps):
            card = _card('research:' + engine.split('.', 1)[1], engine)
            node = {'id': str(uuid.uuid4()), 'type': engine, 'item': card['id'], 'title': card['title'],
                    'pure': card['pure'], 'budget': card['budget'], 'params': card['params'],
                    'paramDefs': card['paramDefs'], 'ports': card['ports'],
                    'position': {'x': 80.0 + 300 * index, 'y': 120.0}}
            document['nodes'].append(node)
            placed.append(node['id'])
        document['wires'].extend({'id': str(uuid.uuid4()), 'from': {'node': a, 'socket': 'id'},
                                  'to': {'node': b, 'socket': 'id'}} for a, b in zip(placed, placed[1:]))
        return placed
    docs.edit(str(path), session or 'agent', 'new research workflow', change, create_title='Research link',
              solve_changed=False)
    return {'ok': True, 'path': str(path), 'created': True}
