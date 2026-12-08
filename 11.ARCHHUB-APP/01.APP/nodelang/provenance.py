"""Where an agent's answer came from, read from what the agent really did (its tool calls), never from what it says.

One rule for every agent. Each runtime's tool calls reach the broker as ACP tool calls: acp_client's dialects turn
Claude Code's and Codex's own lines into them, and Gemini CLI, OpenCode and Goose speak ACP themselves. Of the calls
that completed:
  a fetch (or a search for a query, with no file path or pattern) is a fetched source: its URL (or query) and the date;
  a read or a search of files (or a shell call whose parsed actions name files) is a workspace file;
  none of them is training, with the model's published training cutoff when this node knows it;
  both is mixed.
The value is kept on the answer's own Workshop message, in its evidence field (marker first, as workshop-routing
does): no second store. Spec section 5: a Signal carries provenance; model output is untrusted.
"""
from __future__ import annotations

import json
import re
from datetime import date
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

PROVENANCE_NODE = {'id': 'agents.provenance', 'params': {
    # The vendor's published training cutoff (year-month) by model id prefix. A model not listed shows "Training"
    # with no cutoff: an unknown cutoff is never guessed.
    'cutoffs': {'claude-opus-5-5': '2026-06'},
    'sources': 60,       # sources kept on one answer (the message evidence field holds 64 entries)
    'entry_bytes': 500,  # one stored source (the message evidence field holds 512 bytes per entry)
}}
EVIDENCE = 'archhub-provenance'
_LABELS = {'training': 'Training', 'fetched': 'Fetched', 'workspace': 'Files', 'mixed': 'Mixed'}
_URL = re.compile(r'https?://\S+', re.IGNORECASE)
_USERINFO = re.compile(r'://[^/@\s]*@')
_PIECES = re.compile(r'([/\\?&#])')
_INPUTS = ('url', 'query', 'prompt', 'file_path', 'filePath', 'path', 'absolute_path', 'pattern')


def track(calls, item):
    """One ACP session/update item into this turn's tool-call record, keyed by toolCallId."""
    if not isinstance(item, dict) or item.get('sessionUpdate') not in ('tool_call', 'tool_call_update'):
        return
    row = calls.setdefault(str(item.get('toolCallId')), {})
    for key in ('kind', 'status'):
        if item.get(key) is not None:
            row[key] = item[key]
    if item.get('title') is not None:   # a title can carry the URL it names: redacted like any free text
        row['title'] = _clip(item['title'], whole=True)
    if isinstance(item.get('locations'), list):
        row['locations'] = [{'path': _clip(place['path'])} for place in item['locations']
                            if isinstance(place, dict) and place.get('path')]
    # only the fields a source is read from are kept, never a call's whole input or output (file text, a body)
    # and they are redacted here already, so no secret outlives the turn in a chat's record (acp_client keeps it)
    if isinstance(item.get('rawInput'), dict):
        row['rawInput'] = {key: _clip(item['rawInput'][key], whole=key in ('query', 'prompt', 'pattern'))
                           for key in _INPUTS if item['rawInput'].get(key)}
    if isinstance(item.get('rawOutput'), dict) and isinstance(item['rawOutput'].get('urls'), list):
        row['rawOutput'] = {'urls': [_clip(url) for url in item['rawOutput']['urls'][:PROVENANCE_NODE['params']['sources']]]}
    if row.get('status') == 'completed':
        row.setdefault('date', date.today().isoformat())   # the day the call finished: the fetch date


def cutoff(model):
    model = str(model or '')
    return next((value for prefix, value in PROVENANCE_NODE['params']['cutoffs'].items() if model.startswith(prefix)), '')


_SECRET_KEY = re.compile(r'(?i)^(code|state|c|sig|sid|.*token|.*key|.*secret|.*signature|.*pass.*|.*auth.*|.*session.*|.*cred.*)$')
# a secret-named field and its value in free text, quoted or not: "password": "x", token=x, api_key: x
_SECRET_PAIR = re.compile(r'''(?i)((?:pass\w*|secret\w*|\w*token|\w*key|auth\w*|cred\w*)["']?\s*[:=]\s*["']?)[^\s"',;&]+''')
_BEARER = re.compile(r'(?i)(\bBearer\s+)\S+')   # whole-text: its value may hold slashes the piece split would cut
# a key-shaped path segment: 24+ letters and digits with no hyphen (a readable slug has them), or a bot-style
# "<digits>:<key>" token
_SECRET_SEGMENT = re.compile(r'(?=\w*[0-9])(?=\w*[A-Za-z])\w{24,}|\w*[0-9]\w*:[\w-]{16,}', re.ASCII)


def _holds_secret(text):
    from .model_router import redact_user_visible
    return bool(_SECRET_PAIR.search(text) or _BEARER.search(text)) or redact_user_visible(text) != text


def _clean_url(text):
    """A URL without its user:password part, its fragment (OAuth answers carry tokens there), the values of query keys
    that carry secrets (as the cloud front door's log redaction names them) and key-shaped path segments (webhook URLs
    carry their secret in the path); '' when it does not parse as a URL, and the caller keeps it as text."""
    try:
        parts = urlsplit(text)
        netloc = parts.netloc.rpartition('@')[2]
        parts.port   # noqa: B018 - reading it validates the host:port part
    except ValueError:
        return ''   # not a URL: the caller redacts it as text instead
    # a value is replaced when its key names a secret or when it holds one itself (a redirect URL with a token in it)
    query = urlencode([('REDACTED' if _holds_secret(key) else key,   # a key can hold one too: ?tag[<key>]=1
                        'REDACTED' if _SECRET_KEY.match(key) or _holds_secret(item) else item)
                       for key, item in parse_qsl(parts.query, keep_blank_values=True)], safe='/:')
    path = '/'.join('REDACTED' if _SECRET_SEGMENT.fullmatch(part) else part for part in parts.path.split('/'))
    return urlunsplit(parts._replace(netloc=netloc, path=path, query=query, fragment=''))


def _clip(value, whole=False):
    """A source as kept, with what looks like a secret taken out. Every URL in it (the whole value or inside text) is
    cleaned as a URL (_clean_url; one that does not parse loses any user:password part); then it goes through
    model_router's one redactor (the credential shapes it knows) and the secret-named field rule.
    Free text (whole: a query, a search pattern, a title) is redacted as one string. A URL or a path is redacted piece
    by piece between / \\ ? & #, because that redactor blanks any 32-character run of letters, digits and slashes,
    so the whole address would be lost; a key inside one piece is still caught."""
    from .model_router import _USER_VISIBLE_SECRET_PATTERNS, redact_user_visible
    text = str(value)[:2000].encode('utf-8', 'replace').decode('utf-8').strip()   # a lone surrogate cannot be stored
    text = _URL.sub(lambda hit: _clean_url(hit.group(0)) or _USERINFO.sub('://', hit.group(0)), text)
    text = _SECRET_PAIR.sub(lambda hit: hit.group(1) + 'REDACTED', _BEARER.sub(lambda hit: hit.group(1) + 'REDACTED', text))
    # the router's named shapes (sk-, ghp_, password=..., and so on) over the whole text; only its generic long-run
    # rule waits for the piece pass below
    for pattern, keep in _USER_VISIBLE_SECRET_PATTERNS:
        if whole or '{32,}' not in pattern.pattern:
            text = pattern.sub((lambda hit: hit.group(1) + 'REDACTED') if keep else 'REDACTED', text)
    text = ''.join(redact_user_visible(piece) for piece in ([text] if whole else _PIECES.split(text)))
    return text[:PROVENANCE_NODE['params']['entry_bytes']]


def _entry(row):
    """One source as one evidence entry within its byte bound: a long URL or path keeps its start."""
    row = dict(row)
    key = next(name for name in ('url', 'query', 'path', 'search') if name in row)
    while len(json.dumps(row, ensure_ascii=False).encode('utf-8')) > PROVENANCE_NODE['params']['entry_bytes']:
        row[key] = row[key][:max(1, len(row[key]) * 4 // 5)]
    return json.dumps(row, ensure_ascii=False)


def of(calls, model=''):
    """The provenance of one answer from its tool-call record (track), as a plain dict."""
    fetched, workspace = [], []
    for row in calls.values():
        if row.get('status') != 'completed':
            continue   # a failed, refused or unfinished call brought nothing into the answer
        data = row.get('rawInput') if isinstance(row.get('rawInput'), dict) else {}
        kind = row.get('kind')
        paths = [data.get(key) for key in ('file_path', 'filePath', 'path', 'absolute_path') if data.get(key)]
        paths += [place.get('path') for place in row.get('locations') or () if isinstance(place, dict) and place.get('path')]
        web_query = kind == 'search' and data.get('query') and not paths and not data.get('pattern')
        if kind == 'fetch' or web_query:
            # the URLs a search returned, when its runtime reports them (an empty list: it found nothing)
            found = (row.get('rawOutput') or {}).get('urls') if isinstance(row.get('rawOutput'), dict) else None
            entries = ([{'url': _clip(url)} for url in found if isinstance(url, str) and url] if isinstance(found, list) else
                       [{'url': _clip(data['url'])}] if data.get('url') else
                       [{'query': _clip(data.get('query') or data.get('prompt') or row.get('title') or 'web', whole=True)}])
            fetched += [entry for entry in ({**entry, 'date': row['date']} for entry in entries) if entry not in fetched]
        elif kind == 'read' or (kind == 'execute' and row.get('locations')):
            workspace += [entry for entry in ({'path': _clip(path)} for path in paths) if entry not in workspace]
        elif kind == 'search':
            # a file search is kept as the search it was (its pattern, and its folder when named): a folder searched
            # is never shown as a file read, whatever it matched
            what = ' in '.join(str(part) for part in (data.get('pattern') or row.get('title') or 'files', *paths[:1]))
            entry = {'search': _clip(what, whole=True)}
            workspace += [entry] if entry not in workspace else []
    kind = 'mixed' if fetched and workspace else 'fetched' if fetched else 'workspace' if workspace else 'training'
    keep = PROVENANCE_NODE['params']['sources']
    # the model id is kept within 120 bytes so the head stays one evidence entry
    result = {'kind': kind, 'model': _clip(model or '').encode('utf-8')[:120].decode('utf-8', 'ignore'), 'cutoff': cutoff(model)}
    if fetched:   # both kinds keep a share when there are more sources than room: up to half each, the rest to either
        result['fetched'] = fetched[:keep - min(len(workspace), keep // 2)]
    if workspace:
        result['workspace'] = workspace[:keep - len(result.get('fetched', ()))]
    return result


def to_evidence(value):
    """The message evidence entries for one provenance: the marker, the head, then one entry per source."""
    if not isinstance(value, dict) or value.get('kind') not in _LABELS:
        return ()
    head = {key: value.get(key, '') for key in ('kind', 'model', 'cutoff')}
    if value.get('carried') is True:
        head['carried'] = True   # the sources were read earlier in this chat, not by this answer itself
    return (EVIDENCE, json.dumps(head, ensure_ascii=False),
            *dict.fromkeys(_entry(row) for row in [*value.get('fetched', ()), *value.get('workspace', ())]))


def from_evidence(evidence):
    """The provenance a stored message carries, or None (no marker, or an entry that does not read)."""
    if not isinstance(evidence, (list, tuple)) or len(evidence) < 2 or evidence[0] != EVIDENCE:
        return None
    try:
        rows = [json.loads(entry) for entry in evidence[1:]]
    except (TypeError, ValueError) as error:
        return _unread(error)
    if not all(isinstance(row, dict) for row in rows) or not isinstance(rows[0].get('kind'), str) or rows[0]['kind'] not in _LABELS:
        return _unread('not a provenance record')
    result = {key: str(rows[0].get(key) or '') for key in ('kind', 'model', 'cutoff')}
    if rows[0].get('carried') is True:
        result['carried'] = True

    def texts(row, keys):   # only text values reach the badge; anything else in a record is dropped
        return {key: row[key] for key in keys if isinstance(row.get(key), str)}
    fetched = [entry for row in rows[1:] if isinstance(row.get('date'), str)
               and len(entry := texts(row, ('url', 'query', 'date'))) == 2]
    workspace = [entry for row in rows[1:] if 'date' not in row and len(entry := texts(row, ('path', 'search'))) == 1]
    if fetched:
        result['fetched'] = fetched
    if workspace:
        result['workspace'] = workspace
    return result


def from_message_row(evidence_text):
    """from_evidence for a messages-table row, whose evidence column is JSON text."""
    try:
        return from_evidence(json.loads(evidence_text or '[]'))
    except (TypeError, ValueError) as error:
        return _unread(error)


def _unread(reason):
    """A stored record that does not read shows no badge (the answer itself still shows) and is named in the log."""
    import logging
    logging.getLogger(__name__).warning('An answer provenance record could not be read: %s', reason)
    return None
