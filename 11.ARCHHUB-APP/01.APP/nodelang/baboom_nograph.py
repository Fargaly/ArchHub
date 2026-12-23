"""BABOOM without the graph: ArchHub's own agent loop joined to the Workshop like any agent (D-093).

  - OwnLoop.ask runs one turn on native_agentic_loop: every archhub-agent tool, the one Approve card, any model
    route from model_router.resolve('BABOOM') (best first; the router falls through on an empty answer);
  - BABOOM declares itself in the Workshop, so @BABOOM and @everyone reach it, and its
    answer is posted back to the sender in the same thread;
  - the composer's "BABOOM chooses" route, the canvas node agent.universal and skills ask the same loop;
  - the companion window (baboom_native_companion) runs on BaboomNativeHost over NoGraphTransport.
Startup follows settings/baboom.json {"startup": "on"|"off"}; it starts off the request path.
"""
from __future__ import annotations

from .user_paths import state_directory

import json
import re
import sqlite3
import threading
import time
from pathlib import Path

# A tool turn on a free model takes longer than a chat line; the Workshop turn has its own budget.
BABOOM_NODE = {'id': 'baboom', 'params': {'turn_seconds': 120}}
# The companion window's frames are leases; the host renews them every few seconds.
COMPANION_NODE = {'id': 'baboom.companion', 'params': {'frame_seconds': 12}}
_STATE = {'runtime': None, 'brain': None, 'error': '', 'turns': 0}


def startup_choice(state_dir):
    try:
        return json.loads((Path(state_dir) / 'settings' / 'baboom.json').read_text(encoding='utf-8')).get('startup', 'on')
    except (OSError, ValueError):
        return 'on'


def shows_as_choice(state_dir):
    """Where the companion lives: "Screen" (the pet on the desktop, default), "Tray" or "Hidden"."""
    try:
        choice = json.loads((Path(state_dir) / 'settings' / 'baboom.json').read_text(encoding='utf-8')).get('shows_as')
    except (OSError, ValueError, TypeError, AttributeError):
        choice = None
    return choice if choice in ('Screen', 'Tray', 'Hidden') else 'Screen'


def set_studio_surface(surface):
    _STATE['studio_surface'] = surface


def studio_surface():
    return _STATE.get('studio_surface', '')


def companion_shows_as(state_dir):
    """The chosen presence, except that the on-screen pet steps aside while Settings is open."""
    choice = shows_as_choice(state_dir)
    return 'Tray' if choice == 'Screen' and studio_surface().startswith('settings/') else choice


class OwnLoop:
    """BABOOM's brain: ArchHub's own agent loop (native_agentic_loop) with BABOOM's instructions.
    Turns run side by side (chat, companion, canvas node); each has its own transcript."""

    def ask(self, prompt, context, model, *, turn_seconds, is_halted=None, before_dispatch=None, max_turns=None,
            fallbacks=()):
        from .agent_composer import _SYSTEM
        from .baboom_persona import persona_instructions
        from .native_agentic_loop import run_universal_agent
        from .settings_owner import agent_reply_language, reply_instruction
        deadline = time.monotonic() + float(turn_seconds)
        instructions = '\n'.join(filter(None, (_SYSTEM, persona_instructions(),
                                               reply_instruction(agent_reply_language()), context)))
        if before_dispatch:
            before_dispatch()
        result = run_universal_agent(prompt, route=model, instructions=instructions, max_steps=max_turns or 12,
                                     fallback_routes=list(fallbacks),
                                     is_halted=lambda: bool(is_halted and is_halted()) or time.monotonic() > deadline)
        from .model_router import resolve_model_route
        return {'text': str(result['answer']), 'steps': result['steps'], 'tokens': result.get('tokens'),
                'provenance': _provenance(result['steps'], result.get('model') or model),
                'via': {'family': resolve_model_route(model).family, 'provider': 'BABOOM',
                        'model': result.get('model') or model}}


def _provenance(steps, model):
    """Where an answer came from, from the tools the loop actually ran: fetched pages, read files, else the model."""
    from datetime import date
    from . import provenance
    calls = {}
    for index, step in enumerate(steps):
        name, args = str(step.get('tool') or ''), step.get('args') or {}
        if not step.get('ok'):
            continue
        if any(part in name for part in ('fetch', 'browse_read', 'web_search')) and (args.get('url') or args.get('query')):
            calls[str(index)] = {'kind': 'fetch', 'status': 'completed', 'date': date.today().isoformat(),
                                 'rawInput': {key: args[key] for key in ('url', 'query') if args.get(key)}}
        elif name in ('file_read', 'file.read', 'read_image') and args.get('path'):
            calls[str(index)] = {'kind': 'read', 'status': 'completed', 'rawInput': {'path': args['path']}}
    return provenance.of(calls, model)


# A stored Authorization header holding a literal bearer (never the ${ARCHHUB_HOSTS_TOKEN} reference), as either
# {"Authorization": "Bearer x"} or {"name": "Authorization", "value": "Bearer x"}; matched on raw bytes, live or freed.
_LITERAL_BEARER = re.compile(rb'(?i)"authorization"\s*(?::|,\s*"value"\s*:)\s*"bearer\s+(?!\$\{)')


def _header_residue(db_path, live):
    """True when the file and its WAL hold more literal bearer headers than the live rows kept on purpose
    (an unrelated user MCP keeps its own header): the extra ones are freed bytes from earlier writes."""
    found = 0
    for path in (Path(db_path), Path(str(db_path) + "-wal")):
        try:
            found += len(_LITERAL_BEARER.findall(path.read_bytes()))
        except FileNotFoundError:
            continue
    return found > live


def _scrub_goose_sessions(work_dir):
    """Take old ArchHub host credentials out of the sessions the retired Goose engine left behind; the sessions stay.
    Every file is tried; a failure is raised with the file and error kind only (SQLite's text can quote a row)."""
    import contextlib
    import sqlite3

    def _is_exact_auth_ref(val):
        return bool(re.fullmatch(r"(?i)(?:bearer\s+)?\$\{ARCHHUB_HOSTS_TOKEN\}", str(val).strip()))

    candidate_paths = [
        Path(work_dir) / "data" / "sessions" / "sessions.db",
        Path(work_dir) / "sessions.sqlite3",
    ]
    scrubbed, failed = 0, []
    for db_path in candidate_paths:
        if not db_path.exists():
            continue
        try:
            with contextlib.closing(sqlite3.connect(db_path)) as conn:
                # D-021b: an UPDATE alone left each old header's bytes in SQLite free space (8 found at rest).
                conn.execute("PRAGMA secure_delete=ON")
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='sessions'"
                )
                if not cursor.fetchone():
                    continue
                cursor.execute("SELECT id, extension_data FROM sessions")
                for row in cursor.fetchall():
                    raw_data = row[1]
                    if not raw_data:
                        continue
                    try:
                        data = json.loads(raw_data)
                    except (ValueError, TypeError):
                        continue
                    if not isinstance(data, dict):
                        continue
                    changed = False
                    # Both layouts can coexist in one saved session (versioned and the older top-level list);
                    # each is cleaned on its own, so no credential survives in either and a second pass finds nothing.
                    versioned = data.get("enabled_extensions.v0")
                    collections = [versioned.get("extensions") if isinstance(versioned, dict) else None,
                                   data.get("extensions")]
                    for extensions in collections:
                        if not isinstance(extensions, list):
                            continue
                        for ext in extensions:
                            if not isinstance(ext, dict) or ext.get("name") != "archhub-hosts":
                                continue
                            headers = ext.get("headers")
                            if isinstance(headers, dict):
                                keys_to_remove = [
                                    k for k, v in headers.items()
                                    if k.lower() == "authorization"
                                    and not _is_exact_auth_ref(v)
                                ]
                                for k in keys_to_remove:
                                    del headers[k]
                                    changed = True
                            elif isinstance(headers, list):
                                kept = [h for h in headers
                                        if not (isinstance(h, dict) and str(h.get("name", "")).lower() == "authorization"
                                                and not _is_exact_auth_ref(h.get("value", "")))]
                                if len(kept) != len(headers):
                                    ext["headers"] = kept
                                    changed = True
                    if changed:
                        cursor.execute(
                            "UPDATE sessions SET extension_data = ? WHERE id = ?",
                            (json.dumps(data), row[0]),
                        )
                        scrubbed += 1
                conn.commit()
                live = sum(len(_LITERAL_BEARER.findall(str(text).encode("utf-8"))) for (text,) in
                           cursor.execute("SELECT extension_data FROM sessions WHERE extension_data IS NOT NULL"))
                if _header_residue(db_path, live):
                    # Rebuild the file so no freed page or WAL frame still holds a header from an earlier write.
                    conn.execute("VACUUM")
                    # A checkpoint blocked by another reader answers busy=1 instead of raising: the old bytes remain.
                    if conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
                        raise sqlite3.OperationalError("checkpoint busy")
        except (sqlite3.Error, OSError) as error:
            failed.append('%s: %s' % (db_path.name, getattr(error, 'sqlite_errorname', type(error).__name__)))
    if failed:
        raise RuntimeError('; '.join(failed))
    return scrubbed


def start(state_dir, app_root, url='', *, require_access=None):
    """Start BABOOM's loop and join the Workshop. Never raises into the app; the reason is kept.
    Runs on its own thread: a busy Workshop store only delays the join, so it tries again until it is in
    (each try waits out the store for the Workshop call's own deadline)."""
    _STATE['state_dir'] = state_dir
    _STATE['require_access'] = require_access
    # Before the off switch: the leftovers are on disk whether or not BABOOM runs. Nothing reads these files any
    # more, so a failed cleanup is reported and tried again on the next start; it does not keep BABOOM down.
    try:
        _scrub_goose_sessions(Path(state_dir) / 'goose')
    except RuntimeError as failed:
        print('  BABOOM     : old Goose sessions may still hold expired host credentials; cleanup failed (%s) and '
              'will be tried again at the next start' % failed, flush=True)
    while True:
        if startup_choice(state_dir) == 'off':
            _STATE['error'] = 'BABOOM is turned off in Settings.'
            return None
        try:
            _join_workshop(state_dir, url)
            break
        except Exception as refused:  # noqa: BLE001 - the reason is shown; the app stays up
            from .model_router import redact_user_visible
            busy = (getattr(refused, 'sqlite_errorcode', 0) & 0xff) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
            _STATE['error'] = ('BABOOM is waiting to join: the Workshop is busy. It tries again by itself.' if busy
                               else 'BABOOM could not join the Workshop: %s' % redact_user_visible(str(refused)))
            print('  BABOOM     : ' + _STATE['error'], flush=True)
            if not busy:
                return None
    _STATE.update(brain=OwnLoop(), error='')
    print('  BABOOM     : running (ArchHub agent loop) and joined the Workshop', flush=True)
    return _STATE['brain']


def brain():
    return _STATE['brain']


def reason():
    return _STATE['error'] or 'BABOOM is not running yet: it is starting or was never started.'


def ask(prompt, context='', model=None, max_turns=None):
    """One BABOOM turn with its tools; returns {'text', 'steps', 'via', 'actions'}.
    Off or without its brain, BABOOM answers nothing (its local persona and standard answers included) and says why."""
    from .baboom_persona import host_outcome, identity_answer, speech
    from .baboom_standard import ask_standard, is_standard_question
    if _STATE.get('state_dir') is not None and startup_choice(_STATE['state_dir']) == 'off':
        raise RuntimeError('BABOOM is turned off in Settings.')
    current = _STATE['brain']
    if current is None:
        raise RuntimeError(reason())
    identity = identity_answer(prompt)
    if identity:
        return {'text': identity, 'steps': [], 'via': {'family': 'local', 'provider': 'BABOOM', 'model': 'persona'}, 'actions': []}
    if is_standard_question(prompt):
        try:
            grounded = ask_standard(prompt)
        except (OSError, ValueError):
            grounded = {'answer': 'The standard index did not answer. Try again later.', 'links': []}
        return {'text': grounded['answer'], 'links': grounded['links'], 'steps': [],
                'via': {'family': 'standard', 'provider': 'BABOOM', 'model': 'shared-index'}, 'actions': []}
    from .agent_budget import paused
    from .model_router import ModelRouteRefused, redact_user_visible, resolve, resolve_model_route
    from .nograph_server import _SERVER
    from .settings_owner import read_router_settings
    stopped = _SERVER.is_halted if _SERVER is not None else None
    if stopped is not None and stopped():
        raise RuntimeError('Stopped by you. Press Resume to continue.')
    if paused('BABOOM'):
        raise ModelRouteRefused('This agent reached its token cap and is paused.', reason_code='agent_paused')
    settings = read_router_settings()
    # The one router decides (D-093): an explicit model (a canvas node's route) first, else BABOOM's Settings route.
    model, *fallbacks = resolve('BABOOM', model=model, settings=settings)
    if resolve_model_route(model).family == 'openrouter' and not settings['providers']['openrouter']['enabled']:
        raise ModelRouteRefused('OpenRouter is disabled in Settings.')
    active = False

    def dispatched():
        nonlocal active
        active = True
        _STATE['turns'] += 1

    try:
        result = current.ask(prompt, context, model, turn_seconds=BABOOM_NODE['params']['turn_seconds'],
                             is_halted=lambda: bool(stopped and stopped()) or paused('BABOOM'),
                             before_dispatch=dispatched,
                             **({'max_turns': max_turns} if max_turns else {}),
                             **({'fallbacks': fallbacks} if fallbacks else {}))
    finally:
        if active:
            _STATE['turns'] -= 1
    # BABOOM's instructions (agent_composer._SYSTEM) answer as {"answer": ..., "actions": [...]}.
    # A tool turn can stream more than one such object; the last answer is BABOOM's reply.
    decoder, text, index, shaped = json.JSONDecoder(), result['text'].strip(), 0, None
    while index < len(text):
        try:
            value, end = decoder.raw_decode(text, index)
        except ValueError:
            break
        if isinstance(value, dict) and isinstance(value.get('answer'), str):
            shaped = value
        index = end
        while index < len(text) and text[index].isspace():
            index += 1
    if shaped is not None:
        result = {**result, 'text': shaped['answer'], 'actions': shaped.get('actions') or []}
    outcome = host_outcome(result.get('steps') or [])
    if not result.get('steps') and re.match(r'(?i)\s*(done|completed|succeeded|all done)\b', result['text']):
        outcome = 'No tool outcome is confirmed. Open the task for its status.'
    # A chat answer is shown whole in the thread and his panel (speech() is the 140-character face line and turned
    # nearly every real answer into 'Open the task for details.'); credential shapes are still redacted.
    result = {**result, 'text': outcome or redact_user_visible(result['text']) or speech('')}
    if outcome:
        result['actions'] = []
    return result


def credential_reference(state_dir):
    import hashlib
    # Isolated validation must never rotate the live profile's capability.
    digest = hashlib.sha256(str(Path(state_dir).resolve()).casefold().encode('utf-8')).hexdigest()
    return 'wcm://ArchHub/baboom-turn:' + digest


def load_turn_credential(state_dir, reference):
    from app import secrets_store
    if reference != credential_reference(state_dir):
        raise ValueError('BABOOM secure credential reference does not match this profile')
    return secrets_store.load_credential(reference.removeprefix('wcm://ArchHub/'))


def _join_workshop(state_dir, url):
    from .workshop_mailbox import call
    import os
    import psutil
    import secrets
    from app import secrets_store
    from .nograph_server import JsonFile
    token = secrets.token_urlsafe(32)
    reference = credential_reference(state_dir)
    name = reference.removeprefix('wcm://ArchHub/')
    if secrets_store.os_store_refused():
        secrets_store.save_api_key(name, token)
    else:
        backend = secrets_store.credential_backend()
        if backend is None:
            raise RuntimeError('BABOOM secure credential store is unavailable')
        backend.set_password(secrets_store.SERVICE, name, token)
    if load_turn_credential(state_dir, reference) != token:
        raise RuntimeError('BABOOM secure credential could not be confirmed')
    _STATE['token'] = token
    declared = call('declare', {'task': 'BABOOM: answers with its tools and skills', 'paths': [str(Path(state_dir))],
                                'status': 'working', 'request_id': 'BABOOM'}, {'goose/sessionID': 'baboom'})
    # Which declaration is the app's own BABOOM: this process, recorded by the app (agents cannot claim the name).
    # Any process (the app, an agent's connector) reaches this BABOOM through the app's local turn door.
    JsonFile(Path(state_dir) / 'settings' / 'baboom-session.json', {}).write(
        {'session': declared['declaration']['session'], 'pid': os.getpid(), 'created_at': psutil.Process().create_time(),
         'url': url, 'credential': reference})


def _record(state_dir=None):
    import psutil
    root = Path(state_dir) if state_dir else state_directory()
    try:
        held = json.loads((root / 'settings' / 'baboom-session.json').read_text(encoding='utf-8'))
        alive = abs(psutil.Process(held['pid']).create_time() - held['created_at']) < 0.01
    except (OSError, ValueError, KeyError, psutil.Error) as missing:
        _STATE['record_error'] = 'no running BABOOM session (%s)' % missing
        return None
    _STATE['record_error'] = '' if alive else 'the BABOOM session belongs to a closed app'
    return held if alive else None


def own_session(state_dir=None):
    """The Workshop session key of the app's BABOOM, if it is running now."""
    held = _record(state_dir)
    return held['session'] if held else None


def accept_turn(token, text, message_id):
    """The app side of the turn door, which Workshop calls (workshop-apps.mjs): token-checked, answered in the thread."""
    import hmac
    if not _STATE.get('token') or not hmac.compare_digest(str(token or ''), _STATE['token']):
        return {'ok': False, 'error': 'BABOOM turn refused: wrong token.'}
    state, _channel, why = _adapter(None, text, message_id, ())
    return {'ok': state == 'delivered', 'error': why}


def _adapter(native_id, text, message_id, pids):
    """Workshop delivery to BABOOM: accepted now, answered in the thread when its turn ends."""
    from .cloud_session import DesktopAccessRefused
    require = _STATE.get('require_access')
    if require is not None:
        try:
            require()
        except DesktopAccessRefused as refused:
            return 'failed', 'goose-acp', str(refused)
    if _STATE['brain'] is None:
        return 'failed', 'goose-acp', reason()
    threading.Thread(target=_answer, args=(text, message_id), name='archhub-baboom-turn', daemon=True).start()
    return 'delivered', 'goose-acp', ''


def _answer(text, message_id):
    import re
    from .workshop_mailbox import call
    sender = re.search(r'\[ArchHub Workshop message from (.+?) · id', text)
    to = sender.group(1) if sender else 'founder'
    try:
        result = _turn(text)
        reply = result['text']
    except Exception as refused:  # noqa: BLE001 - the sender sees why BABOOM could not answer
        reply = 'BABOOM could not answer: %s' % refused
    from .baboom_persona import public_reply
    call('send', {'to': to, 'text': public_reply(reply), 'reply_to': message_id}, {'goose/sessionID': 'baboom'})


class NoGraphTransport:
    """The companion's transport, answered from the running app instead of the graph.

    Frames are quiet (motion only): BABOOM looks busy while a turn runs, its orb lights when
    the Goose brain is up; asks and acts go to the same Goose brain as @BABOOM in the Workshop.
    """

    def __init__(self):
        self.agent_session_root = ''
        self.revision = 0

    def bind_agent_session(self, *, runtime, external_session_id, device_credential_provider):
        self.agent_session_root = own_session() or 'app:baboom'
        return {'agent_session': self.agent_session_root}

    def renew_runtime_presence(self):
        return {'agent_session': self.agent_session_root, 'runtime': 'baboom',
                'expires_at': time.time() + COMPANION_NODE['params']['frame_seconds']}

    def baboom_native_frame(self, *, response_timeout_seconds=None):
        from .baboom_native_host import BABOOM_NATIVE_FRAME_PROJECTION
        self.revision += 1
        ttl, now, up = COMPANION_NODE['params']['frame_seconds'], time.time(), _STATE['brain'] is not None
        context = {'revision': self.revision, 'brain': {'ok': up, 'facts': 1 if up else 0},
                   'work': {'blocked': 0, 'review': 0, 'active_turns': _STATE['turns']}, 'attention': {'blocked_obligations': 0},
                   'workshop': {'entry_count': 0}, 'meeting_notes': {'active_sessions': 0},
                   # Without it the companion falls back to "Tray" and hides the on-screen pet every frame.
                   'shows_as': companion_shows_as(_STATE.get('state_dir'))}
        directive = {'revision': self.revision, 'motion': 'working' if _STATE.get('turns') else 'idle',
                     'persona_form': 'baboom', 'message': '', 'compact_message': '', 'action': '',
                     'action_label': '', 'fingerprint': '', 'ttl_seconds': ttl}
        return {'projection': BABOOM_NATIVE_FRAME_PROJECTION, 'revision': self.revision, 'issued_at': now,
                'expires_at': now + ttl, 'context': context, 'directive': directive, 'report': None}

    def respond_baboom_command(self, *, utterance, on_progress=None):
        answer = _turn(utterance)
        return {'command': {'intent': 'ask', 'catalog': 'app:baboom-command-catalog:v1'},
                'response': {'kind': 'answer', 'summary': answer['text'],
                             'data': {'steps': answer.get('steps', []), 'links': answer.get('links', [])}}}

    def execute_baboom_command(self, *, utterance):
        answer = _turn(utterance)
        return {'command': {'intent': 'ask', 'catalog': 'app:baboom-command-catalog:v1'},
                'kind': 'answer', 'summary': answer['text'] or 'BABOOM had nothing to add.'}

    def resolve_baboom_command(self, *, utterance):
        return {'catalog': 'app:baboom-command-catalog:v1', 'intent': 'ask', 'payload': utterance, 'revision': self.revision}

    def read_hosts_state(self):
        from .nograph_server import _SERVER
        return {'ok': True, 'hosts': (_SERVER._hosts.get() if _SERVER is not None else None) or []}

    def record_baboom_activity(self, *, app):
        return {'app': app, 'agent_session': self.agent_session_root, 'activity': 'app:baboom-activity:' + app,
                'expires_at': time.time() + 60.0, 'revision': self.revision}

    def record_baboom_steward_signal(self, *, fingerprint, source, summary):
        return {'signal': 'app:baboom-signal:' + fingerprint}


def _turn(utterance):
    return ask(utterance)
