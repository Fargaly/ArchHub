"""Portable Canvas documents. No CellStore, enrollment or graph lock."""
from __future__ import annotations

from .user_paths import state_directory, test_writer, stamp_test_write, strip_test_write, _metadata_io

from collections import Counter
from contextvars import ContextVar
import copy
from functools import lru_cache
import hashlib
from hmac import compare_digest
import json
import logging
import marshal
import math
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from uuid import NAMESPACE_URL, uuid4, uuid5

from .computer_tools import needs_approval


class _Canvas:
    """The canvas engines, imported on first use: reading a session file for a hook decision needs none of them."""
    def __getattr__(self, name):
        global canvas_documents
        from . import canvas_documents
        return getattr(canvas_documents, name)


canvas_documents = _Canvas()


def check_shape(node):
    """Refuse a malformed budget or loop in a file (canvas_documents.check_contract adds the engine's purity)."""
    budget = node.get('budget')
    if budget is not None and (not isinstance(budget, dict) or set(budget) - {'seconds', 'calls', 'cost_usd'} or any(
            type(v) not in (int, float) or v < 0 for v in budget.values())):
        raise ValueError('Node budget must hold non-negative seconds, calls and cost_usd')
    loop = node.get('loop')
    if loop is not None and (not isinstance(loop, dict) or set(loop) != {'trigger', 'stop', 'evaluator', 'cap'}
                             or any(not isinstance(loop[k], str) for k in ('trigger', 'stop', 'evaluator'))
                             or type(loop['cap']) is not int or loop['cap'] < 1):
        raise ValueError('Node loop must declare trigger, stop, evaluator and a positive cap')


def _host_engine_card(engine, params):
    """A host engine the effect boundary would hold (his Ask, or a delete/save/reset he has not approved) waits at
    the card with its run continuation instead of failing there (hook_decision.host_engine_hold)."""
    from .hook_decision import host_engine_hold
    return host_engine_hold(engine, params).startswith('card:')


def rhino_bake_held(engine):
    """A Canvas Rhino bake waits at the card with its run continuation, unless Rhino host effects are on."""
    if engine != 'rhino.bake_geometry':
        return False
    from .host_brokers import _rhino_effect_allowed
    return not _rhino_effect_allowed()


# A write sent to a program that got no reply: the program may have done it.
NO_REPLY_MESSAGE = ('No reply from the program, so this step may have run. Look in the model, then press '
                    'Run this step again to send it again.')


def _step_models_path():
    from .hook_decision import _settings_dir
    return _settings_dir(os.environ) / 'step-models.json'


def _step_models():
    """The model each bound step last ran on, kept on this PC only. None: the record cannot be read just now.
    False: it is damaged."""
    try:
        held = json.loads(_metadata_io(_step_models_path().read_text, encoding='utf-8'))
    except FileNotFoundError:
        return {}
    except OSError as broken:
        logging.getLogger(__name__).warning('The record of step models cannot be read: %s', broken)
        return None
    except ValueError as broken:
        logging.getLogger(__name__).warning('The record of step models is damaged: %s', broken)
        return False
    return held if type(held) is dict else False


def _step_key(document, node, continuation):
    """The record belongs to the calling canvas: its id and file, each placed saved node on the way down, the step."""
    link, placed = continuation or {}, [node['id']]
    while link.get('parent'):
        link = link['parent']
        placed.insert(0, link['node']['id'])
    canvas = link.get('document') or document
    path = os.path.normcase(os.path.abspath(link['path'])) if link.get('path') else ''
    return json.dumps([canvas['id'], path, *placed])


def _step_records(held, step):
    """What the step is known by: its own record, else the same step under this canvas's other file names (renamed,
    moved or copied), so none of those runs on another model without asking."""
    if step in held:
        return [held[step]]
    canvas, _path, *placed = json.loads(step)
    rows = [(json.loads(key), model) for key, model in held.items()]
    return [model for row, model in rows if row[0] == canvas and row[2:] == placed]


def _open_token(bound):
    """Revit's one-time token for the open, never-saved model; nothing when the add-in cannot give one. The script
    is not run: the add-in only reads which model it would run on."""
    from . import clean_revit_adapter as revit
    try:
        answer = revit._call(bound['port'], '/exec-binding', {'code': 'result = null;', 'transaction': False},
                             timeout=revit._PING_TIMEOUT)
        model = answer['effects']['document']
        if answer.get('status') == 'ok' and not model['path'] and model['title'] == bound.get('document') \
                and model['incarnation']:
            return {'token': str(model['incarnation'])}
    except Exception as failed:  # an older add-in or no answer: no token, so the card asks
        logging.getLogger(__name__).info('Revit gave no token for the open model (%s)', type(failed).__name__)
    return {}


def _saved_model(model):
    # A new drawing reports the template it was made from, so a .dwt path names no drawing of its own.
    path = str(model.get('path') or '')
    return bool(path) and not path.lower().endswith('.dwt')


def _other_model(first, now):
    """What the card says when the open model is not the step's; empty for the same saved model, or the same
    never-saved Revit model still open."""
    same_file = first is not None and _saved_model(first) and first['path'].casefold() == now['path'].casefold()
    if first is not None and first.get('project_id') == now['project_id'] and (
            same_file or now.get('token') and first.get('token') == now['token']):
        return ''
    def name(model):
        return model['path'] if _saved_model(model) else '%s (never saved)' % (model.get('document') or 'a model')
    if first is None:
        return ('ArchHub cannot read which model this step last ran on. Open now: %s. Approve only if that is the '
                'right model.' % name(now))
    if same_file:
        return 'This step last ran on %s under another project.' % name(first)
    words = 'This step last ran on %s. Open now: %s.' % (name(first), name(now))
    if _saved_model(first) and _saved_model(now):
        return words
    return words + ' A model that was never saved cannot be recognised again.'


def _keep_step_model(step, model):
    from app.credential_lock import exclusive
    target = _step_models_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    with exclusive(target):
        held = _step_models()
        if held is False:  # damaged, and this run of the step was released: set it aside and start the record again
            _metadata_io(os.replace, target, target.with_name(target.name + '.damaged'))
            held = {}
        if held is None or held.get(step) == model:  # an unreadable record is left as it is: later runs keep asking
            return
        temporary = target.with_name(target.name + '.tmp')
        temporary.write_text(json.dumps({**held, step: model}, ensure_ascii=False), encoding='utf-8')
        _metadata_io(os.replace, temporary, target)


MAX_BYTES = 8 * 1024 * 1024
# Windows readers must close metadata handles before another request replaces the file.
_METADATA_LOCK = threading.RLock()

_SECRET = re.compile(r'(^|_)(password|secret|token|api_key|private_key|credential)(_|$)', re.I)
# Connection-node choices on the wire record itself. The first choice is what a
# missing field means, so an old .archhub file still loads. Mirrored in studio/api.js.
_WIRE_MENUS = (
    ('matching', ('By index', 'Longest', 'Shortest', 'Cross')),
    ('order', ('Source order', 'Reverse')),
    ('missing', ('Preserve', 'Drop', 'Blank')),
    ('units', ('From source', 'From target')),
    ('conversion', ('None', 'Number', 'Text')),
    ('route', ('Bezier', 'Straight', 'Step')),
)


def wire_choice(wire, name):
    """Saved choice, or the first choice when the file omits the field."""
    choices = next(items for key, items in _WIRE_MENUS if key == name)
    held = wire.get(name) if isinstance(wire, dict) else None
    if held in (None, ''):
        return choices[0]
    if not isinstance(held, str) or held not in choices:
        raise ValueError('Wire %s must be one of: %s' % (name, ', '.join(choices)))
    return held


def _blank_missing(value):
    if value is None:
        return ''
    if isinstance(value, list):
        return ['' if item is None else item for item in value]
    return value


def _convert_carried(kind, value):
    if kind == 'None':
        return value
    if isinstance(value, list):
        return [_convert_carried(kind, item) for item in value]
    if kind == 'Text':
        return '' if value is None else str(value)
    if kind == 'Number':
        if isinstance(value, bool) or value is None:
            raise ValueError('Wire conversion Number cannot read %r' % (value,))
        if isinstance(value, (int, float)):
            return value
        try:
            number = float(str(value).strip())
        except ValueError:
            raise ValueError('Wire conversion Number cannot read %r' % (value,)) from None
        if not math.isfinite(number):
            raise ValueError('Wire conversion Number cannot read %r' % (value,))
        return int(number) if number == int(number) else number
    raise ValueError('Wire conversion %r is not one this version applies' % (kind,))


def _shape_carried(wire, value):
    """Order, then missing values, then conversion, on the one value this wire carries.

    Units stay on the record and are not converted here. Route is the drawn path.
    From, To, Data, Access, Direction and State are read from the sockets and the run.
    """
    if wire_choice(wire, 'order') == 'Reverse' and isinstance(value, list):
        value = list(reversed(value))
    missing = wire_choice(wire, 'missing')
    if missing == 'Drop' and isinstance(value, list):
        value = [item for item in value if item is not None]
    elif missing == 'Blank':
        value = _blank_missing(value)
    return _convert_carried(wire_choice(wire, 'conversion'), value)


def _match_feeds(rows):
    """Align list feeds into one node. A single list is already indexed."""
    lists = [row for row in rows if isinstance(row[2], list)]
    if len(lists) < 2:
        return
    lengths = [len(row[2]) for row in lists]
    shortest = min(lengths)
    longest = max(lengths)
    product = 1
    for length in lengths:
        product *= length
    originals = [list(row[2]) for row in lists]
    for row, original, length in zip(lists, originals, lengths):
        mode = wire_choice(row[0], 'matching')
        if mode == 'Shortest':
            row[2] = original[:shortest]
        elif mode == 'Longest' and length and length < longest:
            row[2] = original + [original[-1]] * (longest - length)
        elif mode == 'Cross' and length:
            span = product // length
            row[2] = [item for item in original for _count in range(span)]


def _split_each_wires(wired, nodes, outputs, engine, target_id):
    """Separate foreach.each streams from inputs that stay constant."""
    from .library_engines import canonical_engine_interface
    from .stem_graph_evaluation import StemWire, _carry, _Refusal, foreach_each_items
    shaped = []
    streams = {}
    for wire in wired:
        source = nodes[wire['from']['node']]
        socket = canonical_engine_interface(source['type'], 'source', wire['from']['socket'])
        produced = outputs[source['id']]
        if socket not in produced:
            raise ValueError('Source socket produced no value: ' + str(socket))
        target = canonical_engine_interface(engine, 'target', wire['to']['socket'])
        gate = StemWire(source['id'], str(socket), target_id, wire['to']['socket'], condition=wire.get('rule', ''))
        items = foreach_each_items(source['type'], socket, produced)
        if items is None:
            value = _carry(gate, _shape_carried(wire, produced[socket]))
            if isinstance(value, _Refusal):
                raise ValueError(value.reason)
            shaped.append([wire, target, value])
            continue
        ordered = _shape_carried(wire, items)
        if not isinstance(ordered, list):
            ordered = [ordered]
        carried = []
        for item in ordered:
            value = _carry(gate, item)
            if isinstance(value, _Refusal):
                raise ValueError(value.reason)
            carried.append(value)
        streams[target] = carried
    return shaped, streams


# The declared types that hold text.
_TEXT_TYPES = frozenset({'text', 'string', 'file', 'folder', 'path', 'color', 'date', 'choice', 'enum'})


def _checked(kind, value, definition, label):
    """node_params.coerce's refusal, naming the input."""
    from .node_params import coerce
    try:
        coerce(kind, value, definition)
    except ValueError as refused:
        raise ValueError('%s: %s' % (label, refused)) from None


def _inner_input(node, socket):
    """(type, definition) declared by the inner input a saved node feeds; no type when it declares none. A Script's
    own socket type wins over the hidden parameter the window keeps for it."""
    from .node_params import PARAM_ENGINE
    name = socket.removeprefix('param:')
    definition = next((d for d in node.get('paramDefs', []) if d['id'] == name), {})
    if node['type'] == PARAM_ENGINE and name == 'value':
        return node['params'].get('type'), definition
    port = next((p for p in node.get('ports', {}).get('target', []) if p['id'] == name), {})
    first, second = (port, definition) if node['type'] == 'script.python' else (definition, port)
    return first.get('type') or second.get('type'), definition


def _as_input(typed, kind, definition, value, label):
    """What goes into the json Parameter that feeds a saved node's input; it reads text as JSON. A node type marked
    "typed" keeps text as text on a text input. Otherwise only text that reading refuses changes: on a text input it
    goes in as the plain text."""
    if not isinstance(value, str):
        return value
    try:
        json.loads(value)
    except ValueError:
        if kind in ('date', 'color') or kind in ('choice', 'enum') and definition.get('options'):
            _checked(kind, value, definition, label)
        if kind in _TEXT_TYPES:
            return json.dumps(value)
        if typed and kind not in (None, 'any', 'elements', 'event'):
            raise ValueError('%s: the text %r cannot be read as %s.' % (label, value[:80], kind)) from None
        return value
    return json.dumps(value) if typed and kind in _TEXT_TYPES else value


def _params_and_feeds(node, engine, feeds):
    """Base sockets and param:<id> set the same value; param:<id> takes precedence."""
    from .canvas_documents import THING_ENGINES
    from .library_engines import canonical_engine_parameters
    from .node_params import PARAM_ENGINE
    own = {k: v for k, v in node['params'].items() if k not in {d['id'] for d in node.get('paramDefs', [])}}
    extra = {k: v for k, v in node['params'].items() if k not in own}
    for definition in node.get('paramDefs', []):
        if definition['id'] in feeds:
            extra[definition['id']] = feeds[definition['id']]
    for socket in [s for s in list(feeds) if str(s).startswith('param:')]:
        extra[socket[6:]] = feeds.pop(socket)
        if engine == 'library.publish_pdf' and socket == 'param:sheets':
            feeds['sheets'] = extra['sheets']
        if engine == 'skill' and socket.startswith('param:public_'):
            feeds.setdefault(socket[6:], extra[socket[6:]])  # a saved node tells a wired value from a typed one by this
    if engine == 'thing.file.write':
        # Imported file-write nodes may have base sockets without parameter definitions.
        for name in ('path', 'content'):
            if name in feeds:
                extra.setdefault(name, feeds[name])
                feeds[name] = extra[name]
    params = own if engine in ('skill', PARAM_ENGINE) or engine in THING_ENGINES else canonical_engine_parameters(engine, own)
    return {**params, **extra}, feeds


def _refuse_if_off(node, engine, data, *, program='', refused=False):
    """A program or tool switched off in Settings refuses, whatever card or release follows."""
    from .hook_decision import _program_key, _strictest, host_switched_off, read_permissions
    from .host_brokers import HOST_EFFECT_PROGRAMS
    program = program or engine.split('.')[0]
    key = _program_key(program)
    names = {engine.lower(), program, key, HOST_EFFECT_PROGRAMS.get(key, '').casefold()} - {''}
    if (refused or _strictest(read_permissions(os.environ), names) == 'Off'
            or host_switched_off({program, key, str(data.get('host') or '')}, os.environ)):
        raise ValueError('Refused: %s is switched off in Settings.' % node.get('title', engine))


def _runs_without_asking(document, node, engine, params, feeds) -> bool:
    """Founder 2026-12-24 "Run without asking": a canvas effect runs with no card in that run mode, except what
    mode_verdict still asks there, a mandate, and a write into the approval store or a read-only workspace. An
    Approve gate he placed still waits; a switched-off program or tool refuses."""
    from .hook_decision import (RUN_DOCUMENT, _settings_dir, _under, approval_scope, founder_data_targeted,
                                log_decision, mode_verdict, read_only_workspace, read_permissions)
    scope = approval_scope(RUN_DOCUMENT.get() or document, os.environ)
    if scope['mode'] != 'Run without asking' or engine == 'approval.gate':
        return False
    data = {**params, **feeds}
    tool = 'Write' if engine == 'thing.file.write' else engine
    if engine in ('brain.remember', 'memory.write') and str(data.get('kind') or '') == 'mandate':
        return False
    code = str(data.get('command') or data.get('code') or '')
    founder = bool(code) and bool(founder_data_targeted(code, os.getcwd(), os.environ, session=scope['session']))
    event = {'tool': tool, 'input': data, 'vendor': 'archhub', 'session': scope['session'], 'cwd': os.getcwd(),
             '_founder_ask': founder}
    action = 'delete' if founder else 'write'
    if engine == 'thing.file.write':
        path = Path(str(data.get('path') or ''))
        if (not path.is_absolute() or _under(path.resolve(), _settings_dir(os.environ))
                or read_only_workspace(event, 'write', os.environ)):
            return False
    verdict = mode_verdict(event, action, read_permissions(os.environ), os.environ, scope)
    _refuse_if_off(node, engine, data, refused=bool(verdict and verdict[0] == 'refuse'))
    if verdict:
        return False
    if not log_decision(os.environ, event=event, action=action, verdict='allow', rules=['canvas-run-mode'],
                        scope=scope):
        raise ValueError('The approval decision could not be recorded.')
    return True


def _only_reads(engine, params):
    """The step's own declaration says it reads: nothing is left unknown, so it stays an Error and may run again.
    One engine can serve reads and writes, so the declared operation is matched too."""
    if canvas_documents.is_pure(engine, params):
        return True
    from .host_brokers import BROKER_ACTIONS
    from .native_host_tools import HOST_TOOLS
    if engine == 'host.exec':
        from .hook_decision import _read_only_host_code, _script_language
        inner = str(params.get('engine') or params.get('host') or '')
        if _script_language(inner.split('.')[0], inner) == 'csharp' and _read_only_host_code(params):
            return True
    operation = params.get('operation')
    kinds = {spec.get('kind') for spec in (*BROKER_ACTIONS, *HOST_TOOLS)
             if spec.get('engine') == engine and spec.get('op', operation) == operation}
    return kinds == {'read'}


def _dispatch_node(document, node, engine, params, feeds, **options):
    """One engine call. A write sent with no reply is Unconfirmed, whatever the adapter made of the silence."""
    from .host_bridge_auth import LOST_REPLIES
    from .host_exec import UnconfirmedHostRun
    lost = []
    token = LOST_REPLIES.set(lost)
    try:
        answer = _run_engine(document, node, engine, params, feeds, **options)
    except UnconfirmedHostRun:
        raise
    except Exception as failure:
        if lost and not _only_reads(engine, {**params, **feeds}):
            raise UnconfirmedHostRun(NO_REPLY_MESSAGE) from failure
        raise
    finally:
        LOST_REPLIES.reset(token)
    if lost and not _only_reads(engine, {**params, **feeds}):
        raise UnconfirmedHostRun(NO_REPLY_MESSAGE)
    return answer


def _run_engine(document, node, engine, params, feeds, *, invoke, stopped, depth, continuation=None,
                trigger_admission=None, pure_only=False):
    """The engine itself. Effect engines receive the application invoke boundary."""
    from .canvas_documents import THING_ENGINES, run_thing
    from .library_engines import STEM_RUN_ENGINES
    from .node_params import PARAM_ENGINE, bound_value, coerce
    from .pipeline_engines import PIPELINE_ENGINES
    from .stem_graph_evaluation import run_stem_operation
    from .hook_decision import RUN_DOCUMENT, _RELEASING
    pure = canvas_documents.is_pure(engine, params)
    if pure_only and not pure:
        raise ValueError('A done check can only run pure nodes. Run effects separately.')
    work = node.get('agentWork', {})
    if work.get('runnable') is False:
        raise ValueError('Shell and edit steps require the escape hatch; replay is unavailable.')
    if engine == 'library.publish_pdf':
        from .library_engines import pdf_sheet_set, pdf_sheet_size
        if feeds.get('sheet_set', params.get('sheet_set')) == 'From Projects' and not (
                'sheets' in feeds or 'in' in feeds or params.get('sheets', '') != ''):
            feeds = {**feeds, 'sheet_set': pdf_sheet_set('From Projects', document)}
        selected_size = pdf_sheet_size(feeds.get('sheet_size', params.get('sheet_size', 'From Projects')), document)
        params = {**params, 'sheet_size': selected_size}
        feeds = {**feeds, 'sheet_size': selected_size}
    sheet_write = engine == 'revit.create_sheets'
    if sheet_write or engine == 'library.place_on_sheet':
        from .nodeslib_v2_engines import sheet_title_block
        selected = sheet_title_block(params, feeds, document)
        if continuation and not _RELEASING.get(False):
            continuation = {**continuation, 'sheet_binding': {'params': copy.deepcopy(params),
                            'feeds': copy.deepcopy(feeds), 'selected': selected}}
        if not sheet_write:
            params = {**params, 'title_block': selected}
            feeds = {**feeds, 'title_block': selected}
    if sheet_write:
        if params.get('_native_host_effect'):
            from .native_host_tools import _allow_effect
            _allow_effect('revit')
        from .nodeslib_v2_engines import sheet_request, sheet_effect
        from .clean_revit_adapter import sheet_target
        effect = sheet_effect(sheet_request(params, feeds, document), sheet_target(params.get('instance')))
        if _RELEASING.get(False) and params.get('_sheet_effect') != effect:
            raise ValueError('Sheet inputs or the target model changed after approval. Run again.')
        params = {**params, '_sheet_effect': effect}
    # A parameter write waits at its own Approve card showing the exact values; the release binds that call.
    param_write = engine == 'revit.set_parameter_by_name'
    if param_write:
        from .nodeslib_v2_engines import parameter_effect
        from .clean_revit_adapter import sheet_target as reviewed_model
        # The card binds the reviewed session and model; a different model at release is refused.
        effect = parameter_effect(params, feeds, reviewed_model(params.get('instance') or params.get('session')))
        if _RELEASING.get(False) and params.get('_param_effect') != effect:
            raise ValueError('The values or the target model changed after approval. Run again.')
        params = {**params, '_param_effect': effect}
    # A renumber/rename waits at its own card showing each element's new number and name.
    renumber_write = engine == 'revit.renumber_rename'
    if renumber_write:
        from .nodeslib_v2_engines import renumber_effect
        from .clean_revit_adapter import sheet_target as renumber_model
        effect = renumber_effect(params, feeds, renumber_model(params.get('instance') or params.get('session')))
        if _RELEASING.get(False) and params.get('_renumber_effect') != effect:
            raise ValueError('The elements, formats or the target model changed after approval. Run again.')
        params = {**params, '_renumber_effect': effect}
    # An AutoCAD layer write waits at its own card bound to the drawing it was asked on.
    from .clean_autocad_adapter import LAYER_WRITE_OPS
    layer_write = engine == 'autocad.verb' and params.get('operation') in LAYER_WRITE_OPS
    if layer_write:
        from .clean_autocad_adapter import drawing_target, layer_effect
        effect = layer_effect(params['operation'], params, drawing_target(params.get('session') or params.get('instance')))
        if _RELEASING.get(False) and params.get('_acad_effect') != effect:
            raise ValueError('The layer values or the target drawing changed after approval. Run again.')
        params = {**params, '_acad_effect': effect}
    exports ={'revit.export_ifc': 'ifc', 'revit.export_dwg': 'dwg'}
    export = exports.get(engine)
    if export:
        from .nodeslib_v2_engines import ifc_export_request, dwg_export_request
        request = dwg_export_request if export == 'dwg' else ifc_export_request
        effect = request(params, feeds, document)
        binding_key, effect_key = export + '_binding', '_' + export + '_effect'
        if continuation and not _RELEASING.get(False):
            continuation = {**continuation, binding_key: {'params': copy.deepcopy(params),
                            'feeds': copy.deepcopy(feeds), 'effect': effect}}
        if _RELEASING.get(False) and params.get(effect_key) != effect:
            raise ValueError(export.upper() + ' inputs or workspace changed after approval. Run again.')
        # The values before the open model's path was filled in: the card and the release carry the filled ones.
        asked = ((continuation or {}).get(binding_key) or {}).get('params') or params
        blank = export == 'dwg' and bool(params.get('_dwg_blank') or not str({**asked, **feeds}.get('document') or ''))
        params = {**params, **{key: value for key, value in effect.items() if key != 'pending_write'}, effect_key: effect}
        if blank:  # the re-entry sees the filled document; the model is still recorded for this step
            params['_dwg_blank'] = True
    bcf_write = False
    if engine == 'daily.ifc_check_bcf':
        from .daily_work_nodes import bcf_request, BCF_VERSIONS
        version_input = feeds.get('bcf_version', params.get('bcf_version', BCF_VERSIONS[0]))
        original_bcf_params = params
        params = bcf_request(params, feeds, document)
        bcf_write = bool(params['bcf_path'])
        if bcf_write and continuation and not _RELEASING.get(False):
            source = params['bcf'] or params['ifc']
            with open(source, 'rb') as stream:
                digest = hashlib.file_digest(stream, 'sha256').hexdigest()
            continuation = {**continuation, 'bcf_binding': {'node': node['id'], 'source': source,
                            'digest': digest, 'version': params['bcf_version'], 'output': params['bcf_path'],
                            'version_input': version_input, 'assigned': params.get('_assigned_bcf'), **({'naming_inputs': [original_bcf_params, feeds]} if params['create_only'] else {})}}
    if engine == 'thing.file.write' and not node.get('approvalRequired') and not _RELEASING.get(False):
        from .hook_decision import (APPROVED_UP_FRONT, approval_scope, log_decision, mode_verdict,
                                    own_folder, read_only_workspace, read_permissions, _settings_dir, _under)
        scope = approval_scope(RUN_DOCUMENT.get() or document, os.environ)
        path = Path(str(params.get('path') or ''))
        event = {'tool': 'Write', 'input': {'path': str(path)}, 'vendor': 'archhub',
                 'session': scope['session'], 'cwd': ''}
        if (scope['mode'] in ('Run without asking', APPROVED_UP_FRONT) and path.is_absolute()
                and not _under(path.resolve(), _settings_dir(os.environ))
                and own_folder(event, os.environ) and not read_only_workspace(event, 'write', os.environ)
                and mode_verdict(event, 'write', read_permissions(os.environ), os.environ, scope) is None):
            if not log_decision(os.environ, event=event, action='write', verdict='allow',
                                rules=['canvas-run-mode'], scope=scope):
                raise ValueError('The approval decision could not be recorded.')
            if continuation:
                begin_attempt(continuation, node, params, feeds)
            token = _RELEASING.set(True)
            try:
                return run_thing(engine, params, feeds, document=document)
            finally:
                _RELEASING.reset(token)
    # Model quantities read Revit without asking; writing their workbook is a file write and waits at the card,
    # bound to the model it was asked on: a different model at release is refused.
    quantities_write = engine == 'daily.model_quantities_xlsx' and bool(str(params.get('path') or '').strip())
    if quantities_write:
        from .clean_revit_adapter import sheet_target as quantities_model_of
        if _RELEASING.get(False):  # the node's budget starts before this release-time identity read
            params = {**params, '_quantities_started': time.monotonic()}
        model = quantities_model_of(params.get('instance'))
        if _RELEASING.get(False) and params.get('_quantities_model') != model:
            raise ValueError('The Revit model changed after approval. Run again.')
        params = {**params, '_quantities_model': model}
    # A typed write, a quantities workbook and a DWG export of whatever is open stay on the model they last ran on;
    # another one waits at its card, in every run mode.
    step, other, bound = '', '', None
    if sheet_write or param_write or renumber_write or layer_write:
        bound = effect.get('model_target') or effect.get('sheet_target') or effect.get('drawing_target')
    elif quantities_write:
        bound = model
    elif export == 'dwg' and blank:
        bound = {'path': effect['document'], 'project_id': effect['project_id']}
    if bound or export:
        _refuse_if_off(node, engine, {**params, **feeds}, program='revit' if quantities_write else '')
    if bound:
        opened = {key: str(bound.get(key) or '') for key in ('document', 'path', 'project_id')}
        if not layer_write and not opened['path'] and bound.get('port'):
            opened.update(_open_token(bound))
        step = _step_key(document, node, continuation)
        held = _step_models()
        if not isinstance(held, dict):
            other = _other_model(None, opened)
        else:
            other = next(filter(None, (_other_model(first, opened) for first in _step_records(held, step))), '')
    asks = not _RELEASING.get(False) and (engine == 'approval.gate' or not pure and (work.get('role') == 'step' or node.get('approvalRequired') or bcf_write or export or sheet_write or param_write or renumber_write or layer_write or quantities_write or engine in ('thing.file.write', 'script.python', 'account.share') or rhino_bake_held(engine) or needs_approval(engine, params) or _host_engine_card(engine, params)))
    if asks and not other and _runs_without_asking(document, node, engine, params, feeds):
        token = _RELEASING.set(True)  # the same release an Approve runs, with the same values
        try:
            return _dispatch_node(document, node, engine, params, feeds, invoke=invoke, stopped=stopped, depth=depth,
                                  continuation=continuation, trigger_admission=trigger_admission, pure_only=pure_only)
        finally:
            _RELEASING.reset(token)
    if asks:
        from .agent_work import request_approval
        named = {'summary': other, 'canvas': document['id']} if step else {}
        card = request_approval(node, params, feeds, continuation=continuation, **named)
        return {'approvalId': card['id']}, 'Waiting for approval'
    if step:  # released: on his card, or by Run without asking on this same model; this is now the step's model
        _keep_step_model(step, opened)
    if sheet_write:
        params = {**params, 'title_block': selected}
        feeds = {**feeds, 'title_block': selected}
    if engine == 'approval.gate' and _RELEASING.get(False):
        from hashlib import sha256
        from .nodeslib_v2_engines import approval_gate
        digest = sha256(json.dumps({'node': node, 'feeds': feeds}, sort_keys=True).encode()).hexdigest()
        granted = {**params, 'grant': {'digest': digest, 'operations': [params.get('operation', '*')], 'scope': params.get('scope', 'revit.write')}}
        produced, _display = approval_gate(granted, feeds)
        return produced, 'Approved'
    if continuation and not pure and engine != 'host.exec':
        begin_attempt(continuation, node, params, feeds)
    if engine == PARAM_ENGINE:
        value = bound_value(document, node) if node.get('bind') else feeds.get('value', params.get('value'))
        owner = next((n for n in document['nodes'] if n['id'] == (node.get('bind') or {}).get('node')), node)
        key = (node.get('bind') or {}).get('param', 'value')
        entry = next((d for d in owner.get('paramDefs', []) if d['id'] == key), {})
        return {'value': coerce(node['params'].get('type', 'json'), value, entry)}, str(value)
    if engine in ('data.dataset', 'data.field'):
        from .node_datasets import outputs as dataset_outputs
        return dataset_outputs(node, feeds)
    if engine in THING_ENGINES:
        return run_thing(engine, params, feeds, document=document)
    if engine == 'skill':
        token = _RELEASING.set(False)
        try:
            return run_skill({**params, 'called_by': document['title']}, invoke=invoke, stopped=stopped, depth=depth, feeds=feeds,
                             parent={**continuation, 'node': node} if continuation else None,
                             trigger_admission=trigger_admission, pure_only=pure_only)
        finally:
            _RELEASING.reset(token)
    if engine == 'skill.improve':
        return _improve_skill(node, params, feeds, invoke=invoke, stopped=stopped, depth=depth)
    if engine == 'note':
        if type(params.get('plan_order')) is int:
            if params.get('status') != 'done':
                raise ValueError('This planned step has no completed work recorded.')
            return {'next': params.get('result', feeds.get('task'))}, node.get('title', 'Step')
        return {}, node.get('title', 'Note')
    if engine == 'script.python':
        from .host_exec import script_python
        produced, display = script_python(params, {**{p['id']: params.get(p['id'], '') for p in node.get('ports', {'target': [{'id': 'a'}]}).get('target', [])}, **feeds})
        if any(p['id'] not in produced for p in node.get('ports', {}).get('source', [])):
            raise ValueError('Return a value for every declared output.')
        return produced, display
    if engine in STEM_RUN_ENGINES:
        return run_stem_operation(engine, params, feeds)
    effect = PIPELINE_ENGINES[engine]
    if invoke is None:
        raise ValueError('This engine needs the application effect boundary')
    from .enforce import HostEffectHeld, held_engine_result
    try:
        if engine == 'host.exec':
            from functools import partial
            output, display = invoke(engine, partial(effect, node=node, continuation=continuation), params, feeds)
            if display == 'Failed' and output.get('result') is None:
                raise ValueError(output['log'])
        else:
            output, display = invoke(engine, effect, params, feeds)
    except HostEffectHeld as held:  # the boundary held it: his one Approve card, never a failed node
        return _held_card(node, params, feeds, continuation, held.summary or held.rule)
    # The engine held itself (B11's effect check): the same card, its counts in the summary and its effect facts in the
    # replay, so Approve sends the bridge the receipt of exactly this run. An approved run that went beyond its
    # receipt is held again by the bridge and is a new card, even inside a release.
    summary = held_engine_result(output)
    if summary:
        from .native_host_tools import effect_facts, held_effect
        return _held_card(node, params, feeds, continuation, summary, effects=effect_facts(held_effect(output)))
    return output, display


def _held_card(node, params, feeds, continuation, summary, effects=None):
    """A held host effect is his one Approve card (agent_work.request_approval): Waiting for approval, card linked."""
    from .agent_work import request_approval
    card = request_approval(node, params, feeds, continuation=continuation, summary=summary, effects=effects)
    return {'approvalId': card['id']}, 'Waiting for approval'


def new_document(title='Untitled'):
    return {'format': 'archhub', 'version': 1, 'id': str(uuid4()), 'title': title,
            'nodes': [], 'wires': [], 'groups': [], 'notes': [],
            'viewport': {'x': 0, 'y': 0, 'zoom': 1}, 'properties': {'viewportSaved': False}}


def dormant_copy(document, source_path=None, target_path=None):
    """Copy workflow data without transferring permission to run its automations."""
    nodes = [
        {**node, 'params': {**node['params'], 'armed': False}}
        if node['type'] in ('trigger.schedule', 'trigger.file', 'trigger.host') else node
        for node in document['nodes']
    ]
    if source_path and target_path and Path(source_path).parent != Path(target_path).parent:
        for node in nodes:
            if node['type'] == 'trigger.file' and node['params'].get('folder'):
                node['params']['folder'] = resolve_file_parameter(node['params']['folder'], source_path)
    return {**document, 'nodes': nodes}


_WARNED_DOCUMENT_KINDS = set()


def document_kind(document):
    # A known explicit kind wins; otherwise truthy taskContext means agent session; everything else is a workflow.
    properties = document.get('properties', {})
    kind = properties.get('kind')
    if kind in ('workflow', 'agent-session', 'skill'):
        return kind
    identity = document.get('id')
    if kind is not None and identity not in _WARNED_DOCUMENT_KINDS:
        logging.getLogger(__name__).warning('Unsupported document kind %r in %s; using task context', kind, identity)
        _WARNED_DOCUMENT_KINDS.add(identity)
    return 'agent-session' if properties.get('taskContext') else 'workflow'


def wire_rule(document, identity, rule):
    from .stem_graph_evaluation import rule_holds
    wire = next((w for w in document['wires'] if w['id'] == identity), None)
    if wire is None:
        raise ValueError('Choose a wire.')
    if not isinstance(rule, str) or len(rule) > 4096 or rule.strip() and rule_holds(rule, None) is None:
        raise ValueError('Use a wire comparison such as value > 0 or count >= 1.')
    return rule


def _open_legacy_groups(document):
    if not any(node.get('frameMembers') for node in document['nodes']):
        return document
    document = copy.deepcopy(document)
    nodes = {node['id']: node for node in document['nodes']}
    frames = [node for node in nodes.values() if node.get('frameMembers')]
    memberships = Counter(identity for frame in frames for identity in frame['frameMembers'])
    eligible = {}
    for frame in frames:
        members = [nodes[key] for key in frame['frameMembers']]
        # An overlap cannot become a single-owner tree without silently choosing an owner.
        if frame.get('fixed') or frame.get('children') or any(
            member.get('fixed') or memberships[member['id']] != 1
            or (member.get('parent') or '') != (frame.get('parent') or '')
            for member in members
        ):
            continue
        eligible[frame['id']] = frame['frameMembers']

    # Convert inner frames first. A cyclic legacy membership never becomes parent links.
    containing = {member: identity for identity, members in eligible.items() for member in members}
    pending = {identity: sum(member in eligible for member in members) for identity, members in eligible.items()}
    ordered = [identity for identity, count in pending.items() if not count]
    for identity in ordered:
        outer = containing.get(identity)
        if outer:
            pending[outer] -= 1
            if not pending[outer]:
                ordered.append(outer)

    groups = {group['id']: group for group in document['groups']}
    for identity in ordered:
        frame = nodes[identity]
        parent = nodes.get(frame.get('parent'))
        member_ids = eligible[identity]
        frame['children'] = frame.pop('frameMembers')
        frame['collapsed'] = False
        if frame.get('title') == 'Frame':
            frame['title'] = 'Group'
        if identity not in groups:
            groups[identity] = {'id': identity, 'nodes': []}
            document['groups'].append(groups[identity])
        groups[identity]['nodes'] = list(member_ids)
        for member in member_ids:
            nodes[member]['parent'] = identity
        if parent and 'children' in parent:
            replaced = set(member_ids)
            siblings = [key for key in parent['children'] if key not in replaced]
            if identity not in siblings:
                siblings.append(identity)
            parent['children'] = siblings
            if parent['id'] in groups:
                groups[parent['id']]['nodes'] = list(siblings)
    return document


def validate(document, *, engines=True):
    """Reject corrupt/secret-bearing files before changing the open document."""
    if not isinstance(document, dict) or document.get('format') != 'archhub' or (type(document.get('version')) is not int or document.get('version') != 1):
        raise ValueError('Unsupported .archhub format or version')
    if not isinstance(document.get('id'), str) or not document['id'] or not isinstance(document.get('title'), str):
        raise ValueError('Session id and title are required')
    if set(document) - {'format','version','id','title','nodes','wires','groups','notes','viewport','properties'}:
        raise ValueError('Unknown session fields')
    for key in ('nodes','wires','groups','notes'):
        if not isinstance(document.get(key), list):
            raise ValueError(key + ' must be an array')
    if len(document['nodes']) > 10000 or len(document['wires']) > 50000:
        raise ValueError('Session exceeds 10000 nodes or 50000 wires')
    def safe(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if _SECRET.search(key) and child not in ('', None):
                    raise ValueError('Credentials belong in Connections, never session files')
                safe(child)
        elif isinstance(value, list):
            for child in value:
                safe(child)
        elif isinstance(value, float) and not math.isfinite(value):
            raise ValueError('Session numbers must be finite')
    safe(document)
    _check_model(document.get('properties'))
    nodes = {}
    for node in document['nodes']:
        if not isinstance(node, dict) or not isinstance(node.get('id'), str) or not node['id'] or node['id'] in nodes:
            raise ValueError('Node ids must be unique nonempty strings')
        if not isinstance(node.get('type'), str) or not isinstance(node.get('params'), dict):
            raise ValueError('Each node needs a type and params')
        position = node.get('position')
        if not isinstance(position, dict) or set(position) != {'x','y'} or any(type(v) not in (int,float) or not math.isfinite(v) for v in position.values()):
            raise ValueError('Each node needs a finite x/y position')
        for field in ('title','item','parent'):
            if field in node and not isinstance(node[field],str):
                raise ValueError('Node '+field+' must be text')
        if 'children' in node and (not isinstance(node['children'],list) or any(not isinstance(child,str) for child in node['children'])):
            raise ValueError('Group children must be node ids')
        if engines:
            canvas_documents.check_contract(node)
        else:
            check_shape(node)
        for field in ('portVisibility','parameterPresentation','ports','result'):
            if field in node and not isinstance(node[field],dict):
                raise ValueError('Node '+field+' must be an object')
        if node['type'] == 'thing.you':
            # Spec 3.1 rule 2: the You node's live profile output never enters the file.
            node.pop('result', None)
        if 'result' in node:
            if not isinstance(node['result'].get('status',''),str) or not isinstance(node['result'].get('error',''),str):
                raise ValueError('Node result status and error must be text')
        if 'ports' in node:
            for side in ('source','target'):
                if not isinstance(node['ports'].get(side),list) or any(not isinstance(port,dict) or not isinstance(port.get('id'),str) for port in node['ports'][side]):
                    raise ValueError('Node ports must declare source and target sockets')
        if node['type'] == 'script.python':
            if not isinstance(node['params'].get('code', ''), str) or len(node['params'].get('code', '')) > 65536:
                raise ValueError('Script code must be text, up to 64 KiB.')
            if node['params'].get('kind', 'pure') not in ('pure', 'effect'):
                raise ValueError('Script kind must be Pure or Effect.')
            for side, ports in node.get('ports', {}).items():
                if len({p['id'] for p in ports}) != len(ports) or any(not re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_]*', p['id']) or p.get('type') not in ('text','number','file','elements','color','event','any') for p in ports):
                    raise ValueError('Use unique Script socket names and a supported type.')
            if node.get('ports') and not node['ports']['source']:
                raise ValueError('Keep at least one Script output.')
        nodes[node['id']] = node
    for node in nodes.values():
        if node.get('parent') and node['parent'] not in nodes or any(child not in nodes for child in node.get('children',[])):
            raise ValueError('Group members must exist')
        if 'frameMembers' in node and (not isinstance(node['frameMembers'], list) or len(set(node['frameMembers'])) != len(node['frameMembers']) or any(not isinstance(child, str) or child not in nodes or child == node['id'] for child in node['frameMembers'])):
            raise ValueError('Frame members must name existing nodes once.')
        for flag in ('collapsed', 'bypassed', 'frozen', 'pinned'):
            if flag in node and type(node[flag]) is not bool:
                raise ValueError('Node ' + flag + ' must be Boolean')
        for field in ('color', 'icon'):
            if field in node and not isinstance(node[field], str):
                raise ValueError('Node ' + field + ' must be text')
    for group in document['groups']:
        if not isinstance(group,dict) or not isinstance(group.get('id'),str) or not isinstance(group.get('nodes'),list) or any(key not in nodes for key in group['nodes']):
            raise ValueError('Groups must name existing nodes')
    for note in document['notes']:
        if not isinstance(note,dict) or not isinstance(note.get('text'),str):
            raise ValueError('Notes must contain text')
    ids, inputs = set(), set()
    for wire in document['wires']:
        if not isinstance(wire, dict) or not isinstance(wire.get('id'), str) or wire['id'] in ids:
            raise ValueError('Wire ids must be unique strings')
        ids.add(wire['id'])
        for side in ('from','to'):
            end = wire.get(side)
            if not isinstance(end, dict) or set(end) != {'node','socket'} or end['node'] not in nodes or not isinstance(end['socket'], str) or not end['socket']:
                raise ValueError('Wire endpoints must name existing nodes and sockets')
        target = (wire['to']['node'], wire['to']['socket'])
        if target in inputs:
            raise ValueError('An input socket accepts one wire')
        inputs.add(target)
        if 'rule' in wire and not isinstance(wire.get('rule'), str):
            raise ValueError('Wire rule must be text')
        if 'enabled' in wire and type(wire['enabled']) is not bool:
            raise ValueError('Wire enabled state must be Boolean')
        for name, _choices in _WIRE_MENUS:
            if name in wire:
                wire_choice(wire, name)
    viewport = document.get('viewport', {'x':0,'y':0,'zoom':1})
    if not isinstance(viewport, dict) or any(type(viewport.get(k)) not in (int,float) or not math.isfinite(viewport[k]) for k in ('x','y','zoom')) or not 0 < viewport['zoom'] <= 10:
        raise ValueError('Invalid session viewport')
    raw = json.dumps(document, ensure_ascii=False, allow_nan=False).encode('utf-8')
    if len(raw) > MAX_BYTES:
        raise ValueError('Session exceeds 8 MiB')
    migrated = _open_legacy_groups(document)
    if migrated is not document and len(json.dumps(migrated, ensure_ascii=False, allow_nan=False).encode('utf-8')) <= MAX_BYTES:
        return migrated
    return document


def local_path(path):
    if not isinstance(path, str) or path.startswith(('\\\\','//')) or path.upper().startswith(('FILE:','SMB:','\\\\?')):
        raise ValueError('Choose a local .archhub file')
    result = Path(path)
    if not result.is_absolute() or result.suffix.lower() != '.archhub':
        raise ValueError('Choose an absolute local .archhub path')
    resolved = result.resolve()
    if resolved.suffix.lower() != '.archhub' or str(resolved).startswith(('\\\\','//')):
        raise ValueError('Choose a local .archhub target, not a link to another file type')
    return resolved


# Resolved path -> [file stamp, validated document as marshal bytes, shared read-only document or None]. A file whose
# stamp (id, size, mtime) is unchanged is not read, parsed or validated again (installed launcher re-read every skill
# and schedule file on every poll, 2026-11-26; a 7.9 MB open session missed the old 1 MiB per-file cap on every poll);
# each read still rebuilds a detached document, and node purity is the engine's answer now.
_DOCUMENTS = {}
_DOCUMENTS_LIMIT, _DOCUMENT_CACHE_BYTES, _SHARED_DOCUMENT_BYTES = 512, 64 << 20, 1 << 20
_SESSION_FIELDS_CACHE = {}
_DOCUMENTS_LOCK = threading.Lock()


def _stamp(status):
    return status.st_ino, status.st_size, status.st_mtime_ns


def read_document(path, *, shared=False, engines=True):
    """shared: a read-only caller (it changes nothing in the document and ignores node 'pure') gets the one parsed
    copy kept for this unchanged file instead of a rebuilt one."""
    target = local_path(str(path))
    key = str(target)
    with _DOCUMENTS_LOCK:
        held = _DOCUMENTS.get(key)
    if held is not None and held[0] == _stamp(_metadata_io(os.stat, target)):
        if shared:
            if held[2] is not None:
                return held[2]
            document = _without_test_writer(marshal.loads(held[1]))
            if len(held[1]) <= _SHARED_DOCUMENT_BYTES:   # a large file's objects are not held in memory between reads
                with _DOCUMENTS_LOCK:
                    if held[2] is None:
                        held[2] = document
                    return held[2]
            return document
        document = marshal.loads(held[1])
        for node in document['nodes'] if engines else ():
            if 'pure' in node:   # as validate's check_contract sets it: engines and linked skills can change
                node['pure'] = canvas_documents.is_pure(node.get('type'), node.get('params'))
        return _without_test_writer(document)
    with _metadata_io(target.open, 'rb') as stream:
        status = os.fstat(stream.fileno())
        # read(n) allocates n bytes up front: size the read by the file (still bounded) so a list stays fast.
        raw = stream.read(min(status.st_size, MAX_BYTES) + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError('Session exceeds 8 MiB')
    document = validate(json.loads(raw.decode('utf-8-sig')), engines=engines)
    # A file changed in the last 2 s may change again inside one timestamp tick at the same size: not kept (git's
    # racy-clean rule), so a kept stamp always means unchanged bytes.
    # A read without the engine check is never kept: a later caller gets a fully validated document.
    if engines and time.time_ns() - status.st_mtime_ns > 2_000_000_000:
        kept = marshal.dumps(document)
        if len(kept) <= _DOCUMENT_CACHE_BYTES:
            with _DOCUMENTS_LOCK:
                _DOCUMENTS.pop(key, None)
                if (len(_DOCUMENTS) >= _DOCUMENTS_LIMIT
                        or sum(len(row[1]) for row in _DOCUMENTS.values()) + len(kept) > _DOCUMENT_CACHE_BYTES):
                    _DOCUMENTS.clear()   # shortcut: refilled by the next reads; memory stays bounded by the limits
                _DOCUMENTS[key] = [_stamp(status), kept, None]
    return _without_test_writer(document)


def _without_test_writer(document):
    properties = document.get('properties', {}) if isinstance(document, dict) else {}
    writer = properties.get('_test_writer') if isinstance(properties, dict) else None
    if isinstance(writer, dict) and writer.get('test_run_id'):
        properties.pop('_test_writer')
        if not properties and not writer.get('had_properties', False):
            document.pop('properties')
    return document


def file_parameters(node):
    """Declared file/folder parameters, including the existing file-reference cards."""
    keys = {d['id'] for d in node.get('paramDefs', []) if d.get('type') in ('file', 'folder', 'path')}
    keys.update(p['id'].removeprefix('param:') for p in node.get('ports', {}).get('target', []) if p.get('type') == 'file')
    if node['type'] == 'param.value' and node['params'].get('type') in ('file', 'folder', 'path'):
        keys.add('value')
    if node['type'] in ('thing.file', 'thing.file.write', 'thing.workspace'):
        keys.add('path')
    if node['type'] == 'trigger.file':
        keys.add('folder')
    return keys


def resolve_file_parameter(value, path):
    if not isinstance(value, str) or not value or not path:
        return value
    sample = resolve_sample_input(value)
    if sample:
        return sample
    from urllib.parse import urlsplit, unquote
    from .settings_owner import SettingsOwner
    root = local_path(str(path)).parent.resolve()
    if value.startswith('workspace://'):
        reference = urlsplit(value)
        root = Path(SettingsOwner(None, dependencies=object())._workspace(unquote(reference.netloc))['path']).resolve()
        target = Path(unquote(reference.path.lstrip('/')))
        if target.is_absolute() or target.drive:
            raise ValueError('Workspace path must be relative to its registered root.')
    else:
        target = Path(value)
    if target.drive and not target.is_absolute():
        raise ValueError('Choose an absolute path or a path relative to the document.')
    if target.is_absolute():
        return str(target)
    resolved = (root / target).resolve()
    allowed = [root] + [Path(row['path']).resolve() for row in SettingsOwner(None, dependencies=object())._roots() if row.get('path')]
    if not any(resolved.is_relative_to(folder) for folder in allowed):
        raise ValueError('Relative file path escapes the document folder and registered workspaces.')
    if value.startswith('workspace://') and not resolved.is_relative_to(root):
        raise ValueError('Workspace path escapes its registered root.')
    return str(resolved)


def portable_parameters(document, path, previous=None):
    """Only new/edited path values change; metadata-only legacy saves retain their values."""
    old = {n['id']: n for n in (previous or {}).get('nodes', [])}
    root = local_path(str(path)).parent
    for node in document['nodes']:
        before = old.get(node['id'], {})
        old_keys = file_parameters(before) if before else set()
        for key in file_parameters(node):
            value = node['params'].get(key)
            if not isinstance(value, str) or not value or key in old_keys and before['params'].get(key) == value:
                continue
            if resolve_sample_input(value):
                continue
            target = Path(resolve_file_parameter(value, path)).resolve()
            if target.is_relative_to(root):
                node['params'][key] = target.relative_to(root).as_posix()
            else:
                from .settings_owner import SettingsOwner
                from urllib.parse import quote
                match = next((row for row in SettingsOwner(None, dependencies=object())._roots()
                              if row.get('path') and target.is_relative_to(Path(row['path']).resolve())), None)
                node['params'][key] = ('workspace://' + quote(match.get('root_id', match.get('id')), safe='') + '/' +
                                       quote(target.relative_to(Path(match['path']).resolve()).as_posix(), safe='/')) if match else str(target)


def checkpoint_archive_path(target):
    """Checkpoints older than the newest few live beside the document, one JSON line each."""
    target = Path(target)
    return target.with_name(target.name + '.checkpoints.jsonl')


def archived_checkpoints(target):
    archive = checkpoint_archive_path(target)
    if not archive.is_file():
        return []
    return [json.loads(line) for line in archive.read_text(encoding='utf-8').splitlines() if line.strip()]


def _archive_old_checkpoints(target, document):
    """Keep the newest checkpoint_limit in the document; older ones are fsynced to the archive first, never lost."""
    rows = (document.get('properties') or {}).get('checkpoints') or []
    limit = canvas_documents.DOCUMENT_NODE['params']['checkpoint_limit']
    if len(rows) <= limit:
        return
    older, kept = rows[:-limit], rows[-limit:]
    known = {row.get('id') for row in archived_checkpoints(target)}
    fresh = [row for row in older if row.get('id') not in known]
    if fresh:
        with checkpoint_archive_path(target).open('a', encoding='utf-8') as stream:
            for row in fresh:
                stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + '\n')
            stream.flush()
            os.fsync(stream.fileno())
    document['properties']['checkpoints'] = kept


def write_document(path, document):
    target = local_path(str(path))
    validate(document)
    _archive_old_checkpoints(target, document)
    # Preserve formatting and bytes when an old document is saved without edits.
    if target.exists() and read_document(target) == document:
        return str(target)
    if writer := test_writer():
        document = {**document, 'properties': {**document.get('properties', {}),
                    '_test_writer': {**writer, 'had_properties': 'properties' in document}}}
    raw = json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False).encode('utf-8')
    if len(raw) > MAX_BYTES:
        raise ValueError('Session exceeds 8 MiB')
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.'+target.name, suffix='.tmp', delete=False) as stream:
            temporary = stream.name
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        _metadata_io(os.replace, temporary, target)
        with _DOCUMENTS_LOCK:
            _DOCUMENTS.pop(str(target), None)
            _SESSION_FIELDS_CACHE.pop(str(target), None)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)
    follow_to_account(document.get('id'))
    return str(target)


def checkpoint_document(document, label=None):
    """Append a non-recursive checkpoint while the caller holds this document's edit lock."""
    import copy
    from datetime import datetime, timezone
    snapshot = copy.deepcopy(document)
    props = snapshot.setdefault('properties', {})
    for key in ('checkpoints', 'history', 'revision'):
        props.pop(key, None)
    at = datetime.now(timezone.utc).isoformat()
    title = label if label is not None else 'Checkpoint ' + at
    if not isinstance(title, str) or not title.strip() or len(title) > 200:
        raise ValueError('Checkpoint label must be 1 to 200 characters')
    saved = {'id': str(uuid4()), 'title': title.strip(), 'at': at}
    document.setdefault('properties', {}).setdefault('checkpoints', []).append({**saved, 'document': snapshot})
    return saved


def checkpoint(path, label=None):
    """Keep a non-recursive document snapshot in its own portable file."""
    saved = None
    def change(document):
        nonlocal saved
        saved = checkpoint_document(document, label)

    canvas_documents.edit(path, 'You', 'save checkpoint', change, solve_changed=False)
    return saved


def restore_checkpoint(path, identity):
    """Restore content as a new revision; keep checkpoints and attributed history."""
    import copy

    def change(document):
        props = document.get('properties') or {}
        saved = next((row for row in [*props.get('checkpoints', []), *archived_checkpoints(local_path(str(path)))]
                      if row.get('id') == identity), None)
        if saved is None:
            raise ValueError('No such checkpoint')
        snapshot = copy.deepcopy(validate(saved['document']))
        if snapshot['id'] != document['id']:
            raise ValueError('Checkpoint belongs to another document')
        snapshot.setdefault('properties', {}).update({key: props[key] for key in ('checkpoints', 'history', 'revision') if key in props})
        document.clear()
        document.update(snapshot)

    document, _ = canvas_documents.edit(path, 'You', 'restore checkpoint', change, solve_changed=False)
    return document


def catalogue():
    """The one library, flat: the same cards r_node_library serves, hidden compatibility rows aside."""
    from .library_engines import library_catalogue
    return [item for group in library_catalogue() for item in group['items']
            if not item.get('hidden') or item.get('id') == 'data.field']


def load_skills(paths=None):
    """Saved Canvas sessions, read by the Library and reusable-node engine."""
    found = []
    for path in sorted(sessions_directory(_wait_for_locks=False).glob('*.archhub')):
        if paths is not None and str(path) not in paths:
            continue
        try:
            skill = read_document(path)
        except (OSError, ValueError):
            continue
        found.append({'path': path, 'skill': skill})
    return found


def _dir_stamp(status):
    return status.st_size, status.st_mtime_ns


def _scandir_archhub(folder, paths=()):
    """Yield (path, resolved_key, dir_stamp_or_None) for *.archhub in folder using one directory scan."""
    folder = Path(folder)
    if str(folder).startswith(('\\\\', '//')) or str(folder).upper().startswith(('FILE:', 'SMB:', '\\\\?')) or not folder.is_absolute():
        raise ValueError('Choose an absolute local sessions folder')
    resolved_folder = folder.resolve()
    if str(resolved_folder).startswith(('\\\\', '//')):
        raise ValueError('Choose an absolute local sessions folder')
    items = []
    try:
        with os.scandir(folder) as it:
            for entry in it:
                if not entry.name.lower().endswith('.archhub'):
                    continue
                child = folder / entry.name
                try:
                    if entry.is_symlink():
                        items.append((child, None, None))
                    elif entry.is_file(follow_symlinks=False):
                        st = entry.stat(follow_symlinks=False)
                        items.append((child, str(resolved_folder / entry.name), _dir_stamp(st)))
                except OSError:
                    continue
    except FileNotFoundError:
        logging.getLogger(__name__).debug('Sessions folder is absent; checking indexed saved files.')
    scanned = {item[0]: item for item in items}
    for name in paths:
        try:
            path = local_path(str(name))
        except (OSError, ValueError):
            continue
        scanned.setdefault(path, (path, None, None))
    return sorted(scanned.values(), key=lambda item: item[0])


def _session_summary_entry(path, *, resolved_key=None, fast_dir_stamp=None):
    """Stamp-verified (base_fields, raw_props, updated) for one .archhub file; avoids re-materializing full graphs."""
    if resolved_key is not None and fast_dir_stamp is not None:
        with _DOCUMENTS_LOCK:
            cached = _SESSION_FIELDS_CACHE.get(resolved_key)
        if cached is not None and cached[1] == fast_dir_stamp:
            return cached[2], cached[3], cached[4]
    target = local_path(str(path))
    key = str(target)
    status = _metadata_io(os.stat, target)
    stamp = _stamp(status)
    d_stamp = _dir_stamp(status)
    with _DOCUMENTS_LOCK:
        cached = _SESSION_FIELDS_CACHE.get(key)
    if cached is not None and cached[0] == stamp:
        return cached[2], cached[3], cached[4]
    document = read_document(target, shared=True)
    props = document.get('properties') if isinstance(document.get('properties'), dict) else {}
    held = props.get('taskContext') if isinstance(props.get('taskContext'), dict) else {}
    raw_props = {'state': props.get('state'),
                 'pinned': bool(props.get('pinned')),
                 'nodes': [{'id': n['id']} for n in document.get('nodes', [])
                           if isinstance(n, dict) and isinstance(n.get('id'), str)],
                 'taskContext': {'project': held.get('project'), 'workspace': held.get('workspace')}}
    if 'project' in props:
        raw_props['project'] = props['project']
    base = session_fields(document, target, roots={}, task_row=None)
    updated = (props.get('history') or [{}])[-1].get('at', '')
    if time.time_ns() - status.st_mtime_ns > 2_000_000_000:
        with _DOCUMENTS_LOCK:
            if len(_SESSION_FIELDS_CACHE) >= _DOCUMENTS_LIMIT and key not in _SESSION_FIELDS_CACHE:
                _SESSION_FIELDS_CACHE.pop(next(iter(_SESSION_FIELDS_CACHE)))
            _SESSION_FIELDS_CACHE[key] = (stamp, d_stamp, base, raw_props, updated)
    return base, raw_props, updated


def _find_skill_path(identity, directory):
    if not identity:
        return Path(directory) / 'missing.archhub'
    for path, rkey, dstamp in _scandir_archhub(sessions_directory(_wait_for_locks=False)):
        try:
            base, _, _ = _session_summary_entry(path, resolved_key=rkey, fast_dir_stamp=dstamp)
        except (OSError, ValueError):
            continue
        if base['id'] == identity:
            return path
    return Path(directory) / 'missing.archhub'


def skill_template_rows(paths=None):
    """Each saved skill as the Library template row. id is skill:<document id>."""
    rows_out = []
    for path, rkey, dstamp in _scandir_archhub(sessions_directory(_wait_for_locks=False)):
        if paths is not None and str(path) not in paths:
            continue
        try:
            base, _, _ = _session_summary_entry(path, resolved_key=rkey, fast_dir_stamp=dstamp)
        except (OSError, ValueError):
            continue
        rows_out.append({'id': 'skill:' + base['id'], 'title': base['title'], 'path': str(path)})
    return rows_out


def profile_directory():
    return state_directory()


def _lock_poll_timeout():
    return float(canvas_documents.DOCUMENT_NODE['params']['lock_poll_seconds'])


def sessions_directory(*, _wait_for_locks=True):
    recover_session_move(_wait_for_locks=_wait_for_locks)
    owner = _folder_move_owner()
    if owner.path.exists():
        try:
            lock_ctx = (canvas_documents.locked(owner.path) if _wait_for_locks
                        else canvas_documents.locked(owner.path, timeout=_lock_poll_timeout()))
            with lock_ctx:
                _restore_folder_move(owner, _wait_for_locks=_wait_for_locks)
                return _selected_sessions_directory()
        except TimeoutError as error:
            if _wait_for_locks:
                raise
            logging.getLogger(__name__).debug('Folder recovery deferred while another editor holds lock: %s', error)
    return _selected_sessions_directory()


def _default_sessions_directory():
    from .user_paths import sessions_directory as default_sessions
    path = default_sessions()
    if os.environ.get('ARCHHUB_TEST_STATE_DIR'):
        return path
    home = path.parent.parent
    if os.name == 'nt':
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r'Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders') as key:
                documents = Path(os.path.expandvars(winreg.QueryValueEx(key, 'Personal')[0]))
            # A redirected folder may be an offline network share; compare registry paths without probing it.
            if documents != home / 'Documents':
                logging.getLogger(__name__).info('Documents is redirected; default sessions stay under the user profile')
        except OSError as error:
            logging.getLogger(__name__).debug('Documents redirection lookup unavailable: %s', error)
    return path


def _selected_sessions_directory():
    from .nograph_server import JsonFile
    settings = JsonFile(profile_directory() / 'settings' / 'settings.json', {}).read()
    path = Path(settings.get('sessionsFolder') or _default_sessions_directory())
    if not path.is_absolute() or str(path).startswith(('\\\\', '//')):
        raise ValueError('Choose an absolute local sessions folder')
    path.mkdir(parents=True, exist_ok=True)
    return path


def _clean_session_stem(title_text):
    title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '-', title_text).strip(' .')[:160] or 'Untitled'
    if title.split('.')[0].upper() in {'CON', 'PRN', 'AUX', 'NUL', *('COM%d' % n for n in range(1, 10)), *('LPT%d' % n for n in range(1, 10))}:
        title = '_' + title
    return title


def document_path(directory, document):
    """Readable Windows filename, without overwriting another session of the same title."""
    title = _clean_session_stem(document['title'])
    path, index = Path(directory) / (title + '.archhub'), 2
    while path.exists():
        try:
            if read_document(path)['id'] == document['id']:
                return path
        except (OSError, ValueError) as error:
            logging.getLogger(__name__).debug('Existing session filename retained: %s', error)
        path = Path(directory) / ('%s (%d).archhub' % (title, index))
        index += 1
    return path


def _folder_move_owner():
    from .nograph_server import JsonFile
    return JsonFile(profile_directory() / 'data/sessions/folder-move.json', {})


def _restore_folder_move(owner, *, _wait_for_locks=True):
    """An interrupted folder change rolls back before any reader selects a folder."""
    if not owner.path.exists():
        return
    from contextlib import ExitStack
    from .nograph_server import JsonFile
    from .quiet_update import _cleanup_plain
    import shutil
    pending = owner.read()
    pairs = []
    for row in reversed(pending['moves']):
        old, new = local_path(row['old']), local_path(row['new'])
        if old == new or not _cleanup_plain(old) or not _cleanup_plain(new):
            raise ValueError('Folder recovery requires distinct plain session paths')
        pairs.append((row, old, new))
    poll_s = _lock_poll_timeout()
    with ExitStack() as locks:
        if not _wait_for_locks:
            for _row, old, new in pairs:
                locks.enter_context(canvas_documents.locked(old, timeout=poll_s))
                locks.enter_context(canvas_documents.locked(new, timeout=poll_s))
        for row, old, new in pairs:
            with (ExitStack() if not _wait_for_locks
                  else canvas_documents.locked(old)) as _l1, (
                  ExitStack() if not _wait_for_locks
                  else canvas_documents.locked(new)) as _l2:
                if new.exists():
                    if old.exists():
                        if old.read_bytes() != new.read_bytes():
                            raise OSError('Folder recovery conflict; both sessions retained')
                        if not row['duplicate']:
                            new.unlink()
                    elif row['duplicate']:
                        with new.open('rb') as source, old.open('xb') as target:
                            shutil.copyfileobj(source, target)
                    else:
                        try:
                            new.rename(old)
                        except OSError as error:
                            import errno
                            if error.errno != errno.EXDEV and getattr(error, 'winerror', None) != 17:
                                raise
                            _copy_session_across_volumes(new, old)
    with _METADATA_LOCK:
        for snapshot in pending['metadata']:
            path = profile_directory() / snapshot['path']
            if snapshot['path'] not in ('settings/settings.json', 'data/sessions/current.json', 'data/sessions/recent.json'):
                raise ValueError('Invalid folder recovery metadata')
            if snapshot['existed']:
                JsonFile(path, {}).write(snapshot['value'])
            else:
                path.unlink(missing_ok=True)
    from .workshop_tasks import relocate_sessions
    relocate_sessions(profile_directory(), [(row['new'], row['old']) for row in pending['moves']])
    owner.path.unlink()


def set_default_sessions_directory(target):
    """Select the folder for future saves without moving any existing document."""
    from .nograph_server import JsonFile
    from .quiet_update import _cleanup_plain
    if not isinstance(target, str) or not target.strip():
        raise ValueError('Choose an absolute local sessions folder without links')
    path = Path(target)
    if not path.is_absolute() or target.startswith(('\\\\', '//')) or not _cleanup_plain(path):
        raise ValueError('Choose an absolute local sessions folder without links')
    from .assistant_registration import install_roots
    resolved = path.resolve()
    protected = (profile_directory().resolve(), *(root.resolve() for root in install_roots()))
    if any(resolved == root or root in resolved.parents for root in protected):
        raise ValueError('Choose a sessions folder outside the ArchHub profile and app installation')
    path.mkdir(parents=True, exist_ok=True)
    JsonFile(profile_directory() / 'settings/settings.json', {}).update({'sessionsFolder': str(path.resolve())})


def set_sessions_directory(target):
    """One recoverable folder change, including local current/recent pointers."""
    from .nograph_server import JsonFile
    from .quiet_update import _cleanup_plain
    import sqlite3
    target = Path(target)
    if not target.is_absolute() or str(target).startswith(('\\\\', '//')) or not _cleanup_plain(target):
        raise ValueError('Choose an absolute local sessions folder without links')
    target.mkdir(parents=True, exist_ok=True)
    owner = _folder_move_owner()
    with canvas_documents.locked(owner.path):
        _restore_folder_move(owner)
        previous = _selected_sessions_directory()
        if previous.resolve() == target.resolve():
            return []
        metadata = []
        with _METADATA_LOCK:
            for name, default in (('settings/settings.json', {}), ('data/sessions/current.json', {}), ('data/sessions/recent.json', [])):
                path = profile_directory() / name
                metadata.append({'path': name, 'existed': path.exists(), 'value': JsonFile(path, default).read()})
        pending = {'moves': [], 'metadata': metadata}
        owner.write(pending)
        def before_move(old, new):
            pending['moves'].append({'old': str(old), 'new': str(new), 'duplicate': new.exists()})
            owner.write(pending)
        try:
            moved = [(str(path), move_session(path, target, before_move=before_move)) for path in list(previous.glob('*.archhub'))]
            _relocate_pointers(profile_directory(), moved)
            settings = JsonFile(profile_directory() / 'settings/settings.json', {})
            settings.write({**settings.read(), 'sessionsFolder': str(target)})
            owner.path.unlink()
            return moved
        except (OSError, ValueError, sqlite3.Error):
            _restore_folder_move(owner)
            raise


def _relocate_pointers(state_dir, moved):
    with _METADATA_LOCK:
        from .nograph_server import JsonFile
        replacements = dict(moved)
        for name in ('recent.json', 'current.json'):
            owner = JsonFile(Path(state_dir) / 'data/sessions' / name, [] if name == 'recent.json' else {})
            value = owner.read()
            for row in value if isinstance(value, list) else [value]:
                if isinstance(row, dict) and row.get('path') in replacements:
                    row['path'] = replacements[row['path']]
            if owner.path.exists():
                owner.write(value)


def recover_session_move(*, _wait_for_locks=True):
    from .nograph_server import JsonFile
    owner = JsonFile(profile_directory() / 'data/sessions/file-move.json', {})
    if not owner.path.exists():
        return
    try:
        lock_ctx = (canvas_documents.locked(owner.path) if _wait_for_locks
                    else canvas_documents.locked(owner.path, timeout=_lock_poll_timeout()))
        with lock_ctx:
            _recover_session_move(owner, _wait_for_locks=_wait_for_locks)
    except TimeoutError as error:
        if _wait_for_locks:
            raise
        logging.getLogger(__name__).debug('Session move recovery deferred while another editor holds lock: %s', error)


def _recover_session_move(owner, *, _wait_for_locks=True):
    from .workshop_tasks import relocate_sessions
    if not owner.path.exists():
        return
    pending = owner.read()
    old, new = pending['old'], pending['new']
    from .quiet_update import _cleanup_plain
    if not _cleanup_plain(local_path(old)) or not _cleanup_plain(local_path(new)):
        raise ValueError('Session recovery requires plain local document paths')
    poll_s = _lock_poll_timeout()
    old_lock = canvas_documents.locked(old) if _wait_for_locks else canvas_documents.locked(old, timeout=poll_s)
    new_lock = canvas_documents.locked(new) if _wait_for_locks else canvas_documents.locked(new, timeout=poll_s)
    with old_lock, new_lock:
        for current, other in ((old, new), (new, old)):
            try:
                if read_document(current)['id'] == pending['id']:
                    moved = [(other, current)]
                    break
            except (OSError, ValueError):
                continue
        else:
            raise OSError('Session move recovery cannot find the original document')
        relocate_sessions(profile_directory(), moved)
        _relocate_pointers(profile_directory(), moved)
        owner.path.unlink()


def move_session(path, destination, *, before_move=None):
    """Journal the file move before publication; replay bindings before any reopen."""
    from .nograph_server import JsonFile
    import sqlite3
    owner = JsonFile(profile_directory() / 'data/sessions/file-move.json', {})
    with canvas_documents.locked(owner.path):
        _recover_session_move(owner)
        def prepare(old, new):
            if before_move:
                before_move(old, new)
            owner.write({'old': str(old), 'new': str(new), 'id': read_document(old)['id'],
                         'duplicate': new.exists()})
        try:
            result = _move_session(path, destination, before_move=prepare)
            _recover_session_move(owner)
            return result
        except (OSError, ValueError, sqlite3.Error):
            if owner.path.exists():
                pending = owner.read()
                old, new = Path(pending['old']), Path(pending['new'])
                with canvas_documents.locked(old), canvas_documents.locked(new):
                    if not old.exists() and new.exists():
                        if pending['duplicate']:
                            import shutil
                            with new.open('rb') as source, old.open('xb') as target:
                                shutil.copyfileobj(source, target)
                        else:
                            try:
                                new.rename(old)
                            except OSError as error:
                                import errno
                                if error.errno != errno.EXDEV and getattr(error, 'winerror', None) != 17:
                                    raise
                                _copy_session_across_volumes(new, old)
                _recover_session_move(owner)
            raise


def _move_session(path, destination, *, before_move=None):
    """Move one document under the same exclusion used by Canvas and agent editors."""
    from .quiet_update import _cleanup_plain, _unlocked
    path, destination = Path(path), Path(destination)
    if not _cleanup_plain(path) or not _cleanup_plain(destination):
        raise OSError('Linked session paths are retained')
    with canvas_documents.locked(path):
        document = read_document(path)
        target = document_path(destination, document)
        if path.resolve() == target.resolve():
            return str(target)
        _unlocked(path)
        with canvas_documents.locked(target):
            if target.exists():
                if target.read_bytes() == path.read_bytes():
                    if before_move:
                        before_move(path, target)
                    path.unlink()
                    return str(target)
                target = document_path(destination, {**document, 'id': str(uuid4())})
            if before_move:
                before_move(path, target)
            try:
                # Same-volume rename is atomic and does not copy a concurrently
                # edited file. Cross-volume publication uses a complete temp file.
                path.rename(target)
            except OSError as error:
                import errno
                if error.errno != errno.EXDEV and getattr(error, 'winerror', None) != 17:
                    raise
                _copy_session_across_volumes(path, target)
        return str(target)


def _copy_session_across_volumes(path, target):
    """Hold Windows write exclusion until the verified source is deleted."""
    import ctypes
    import msvcrt
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                  ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    kernel.CreateFileW.restype = wintypes.HANDLE
    # Readers and deletion may share this handle; writers may not.
    handle = kernel.CreateFileW(str(path), 0x80000000, 5, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    with os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY), 'rb') as original:
        raw = original.read(MAX_BYTES + 1)
        validate(json.loads(raw.decode('utf-8-sig')))
        if len(raw) > MAX_BYTES:
            raise ValueError('Session exceeds 8 MiB')
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=target.parent, suffix='.tmp', delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            temporary.rename(target)
            path.unlink()
        finally:
            if temporary:
                temporary.unlink(missing_ok=True)


def migrate_sessions(state_dir):
    """Move legacy documents byte-for-byte; unknown files and invalid documents stay put."""
    from .quiet_update import _cleanup_plain
    source = Path(state_dir) / 'sessions-files'
    if not source.is_dir() or not _cleanup_plain(source):
        return []
    destination, moved = sessions_directory(), []
    for path in [*source.glob('*.archhub'), *(source / 'skills').glob('*.archhub')]:
        try:
            if not _cleanup_plain(path) or verification_document(read_document(path)):
                continue
            target = move_session(path, destination)
            if path.resolve() != Path(target).resolve():
                moved.append((str(path), target))
        except (OSError, ValueError):
            continue
    with _METADATA_LOCK:
        for name in ('recent.json', 'current.json'):
            old = source / name
            if not old.is_file() or not _cleanup_plain(old):
                continue
            try:
                value = json.loads(old.read_text(encoding='utf-8'))
                replacements = dict(moved)
                def update(row):
                    if isinstance(row, dict) and row.get('path') in replacements:
                        row['path'] = replacements[row['path']]
                    return row
                if isinstance(value, list):
                    value = [update(row) for row in value]
                else:
                    if not value.get('path') and value.get('id'):
                        value['path'] = str(source / (value['id'] + '.archhub'))
                    update(value)
                from .nograph_server import JsonFile
                target = Path(state_dir) / 'data' / 'sessions' / name
                if not target.exists():
                    JsonFile(target, {}).write(value)
                if JsonFile(target, {}).read() == strip_test_write(value):
                    old.unlink()
            except (OSError, ValueError, AttributeError):
                continue
    try:
        (source / 'skills').rmdir()
    except OSError as error:
        logging.getLogger(__name__).debug('Legacy session directory retained: %s', error)
    try:
        source.rmdir()
    except OSError as error:
        logging.getLogger(__name__).debug('Legacy session directory retained: %s', error)
    return moved


def verification_document(document):
    return document.get('title', '').strip().casefold() in {
        'archhub interface verification a', 'archhub interface verification b', 'ui verification'}


def skill_ports(skill, items=()):
    """A skill's sockets come from its inner workflow: each unbound Parameter node is a typed input
    ('in:<node>'), each output of a node nothing inside reads is a typed output ('out:<node>:<socket>').
    'out' (the last node's values) stays for skills placed before typed sockets existed."""
    from .node_params import PARAM_ENGINE, ports as node_ports, socket_type
    known = {item['id']: item for item in items}
    read = {w['from']['node'] for w in skill['wires']}
    target = [{'id': 'in:' + n['id'], 'type': socket_type(n['params'].get('type')), 'label': n.get('title') or 'Input'}
              for n in skill['nodes'] if n['type'] in (PARAM_ENGINE, 'thing.session') and not n.get('bind')]
    source = [{'id': 'out', 'type': 'any', 'label': 'Result'}]
    for n in skill['nodes']:
        if n['id'] in read or n['type'] in (PARAM_ENGINE, 'note'):
            continue
        entry = known.get(n.get('item')) or next((i for i in known.values() if i['engine'] == n['type']), None) or {}
        for port in node_ports(n, entry.get('ports') or {})['source']:
            source.append({'id': 'out:%s:%s' % (n['id'], port['id']), 'type': port.get('type', 'any'),
                           'label': '%s · %s' % (n.get('title') or n['type'], port.get('label') or port['id'])})
    for side, ports in (('source', source), ('target', target)):
        for port in skill.get('properties', {}).get('sessionPorts', {}).get(side, []):
            if not any(p['id'] == port['id'] for p in ports):
                ports.append(dict(port))
    return {'source': source, 'target': target}


def node_type_document(document, ids, name, category='Scripts', public=(), kind=None):
    """Extract one reusable file; the source task and its private metadata stay put."""
    from .agent_work import redact
    document = validate(copy.deepcopy(document))
    if not isinstance(ids, list) or not ids or not isinstance(name, str) or not name.strip():
        raise ValueError('Choose nodes and name the node type.')
    selected = set(ids)
    by_id = {n['id']: n for n in document['nodes']}
    if any(key not in by_id or by_id[key].get('fixed') for key in selected):
        raise ValueError('Choose editable nodes for the node type.')
    pending = list(selected)
    while pending:
        node = by_id[pending.pop()]
        for child in [*node.get('children', []), *node.get('frameMembers', [])]:
            if child not in selected:
                selected.add(child)
                pending.append(child)
    saved = new_document(name.strip())
    saved['nodes'] = [n for n in document['nodes'] if n['id'] in selected]
    saved['wires'] = [w for w in document['wires'] if w['from']['node'] in selected and w['to']['node'] in selected]
    saved['groups'] = [g for g in document['groups'] if g['id'] in selected]
    for node in saved['nodes']:
        node.pop('result', None)
        node.pop('agentWork', None)
        if node.get('parent') not in selected:
            node.pop('parent', None)
    if redact(saved) != saved:
        raise ValueError('Remove credentials before saving. Nothing was saved.')
    ports = skill_ports(saved, catalogue())
    public_parameters = []
    for item in public:
        if not isinstance(item, dict) or item.get('node') not in selected:
            raise ValueError('Public parameter must belong to the selected nodes.')
        node, key = by_id[item['node']], item.get('key')
        definition = next((p for p in node.get('paramDefs', []) if p['id'] == key), None)
        if definition is None or key not in node['params']:
            raise ValueError('Choose a declared public parameter.')
        socket = 'in:' + node['id'] + ':param:' + key
        ports['target'].append({'id': socket, 'label': definition.get('name', key), 'type': definition['type']})
        public_parameters.append({'node': node['id'], 'key': key, 'socket': socket, 'definition': definition, 'value': node['params'][key]})
    for wire in document['wires']:
        if wire['from']['node'] not in selected and wire['to']['node'] in selected:
            target = wire['to']
            socket = 'in:' + target['node'] + ':' + target['socket']
            if not any(p['id'] == socket for p in ports['target']):
                ports['target'].append({'id': socket, 'label': target['socket'], 'type': 'any'})
        if wire['from']['node'] in selected and wire['to']['node'] not in selected:
            source = wire['from']
            socket = 'out:' + source['node'] + ':' + source['socket']
            if not any(p['id'] == socket for p in ports['source']):
                ports['source'].append({'id': socket, 'label': source['socket'], 'type': 'any'})
    pure = all(canvas_documents.is_pure(n['type'], n['params']) for n in saved['nodes'])
    if kind not in (None, 'pure', 'effect') or kind == 'pure' and not pure:
        raise ValueError('This definition contains effects and cannot be saved as Pure.')
    saved['properties'] = {'nodeType': {'category': str(category)[:80], 'public': public_parameters, 'kind': kind or ('pure' if pure else 'effect')}, 'sessionPorts': ports}
    # "typed": text stays text on a text input (_as_input). A type file opened and saved again keeps how it reads.
    source = (document.get('properties') or {}).get('nodeType')
    if not source or source.get('text') == 'typed':
        saved['properties']['nodeType']['text'] = 'typed'
    validate(saved)
    return saved


def run_skill(params, *, invoke, stopped, depth, feeds=None, parent=None, trigger_admission=None, pure_only=False):
    path = params.get('session_file')
    if path:
        path, _skill = linked_session(params)
    else:
        saved = next((row for row in load_skills() if row['skill']['id'] == params.get('skill')), None)
        path = str(saved['path']) if saved else None
    if not path:
        raise ValueError('Saved session is unavailable')
    with canvas_documents.locked(path):
        return _run_skill(params, invoke=invoke, stopped=stopped, depth=depth, feeds=feeds, parent=parent,
                          trigger_admission=trigger_admission, pure_only=pure_only)


def _run_skill(params, *, invoke, stopped, depth, feeds=None, parent=None, trigger_admission=None, pure_only=False):
    if depth > 8:
        raise ValueError('Skills nest at most 8 deep')
    name = str(params.get('skill',''))
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', name):
        raise ValueError('Skill id is invalid')
    from .node_params import PARAM_ENGINE, coerce
    path = params.get('session_file')
    if path:
        path, skill = linked_session(params)
    else:
        saved = next((row for row in load_skills() if row['skill']['id'] == name), None)
        path, skill = (str(saved['path']), saved['skill']) if saved else (None, None)
    if skill is None:
        raise ValueError('Saved session is unavailable')
    pure = skill.get('properties', {}).get('nodeType', {}).get('kind') == 'pure'
    if pure_only and not pure:
        raise ValueError('A done check can only run pure nodes. Run effects separately.')
    if pure and not all(canvas_documents.is_pure(node['type'], node['params']) for node in skill['nodes']):
        raise ValueError('A pure saved node cannot run a node with effects')
    source = None if pure else copy.deepcopy(skill)
    original = {n['id']: dict(n['params']) for n in skill['nodes']}
    inputs = {n['id']: n for n in skill['nodes'] if n['type'] in (PARAM_ENGINE, 'thing.session') and not n.get('bind')}
    feeds = dict(feeds or {})
    typed = (skill.get('properties', {}).get('nodeType') or {}).get('text') == 'typed'  # no mark: saved before
    public, hint = {}, ''
    for index, entry in enumerate(skill.get('properties', {}).get('nodeType', {}).get('public', [])):
        key, socket = 'public_' + str(index), entry['socket']
        public[socket] = entry
        if not typed:
            feeds[socket] = feeds.pop(key, params.get(key, entry['value']))
        elif key in feeds:
            feeds[socket] = feeds.pop(key)
        elif socket not in feeds:  # set on the node, not wired: its limits and choices
            value = feeds[socket] = params.get(key, entry['value'])
            definition = entry.get('definition') or {}
            kind = definition.get('type')
            if value not in (None, '') and (kind in ('number', 'integer')
                                            or kind in ('choice', 'enum') and definition.get('options')):
                _checked(kind, value, definition, definition.get('name') or socket)
    for socket, value in feeds.items():
        held = inputs.get(str(socket)[3:]) if str(socket).startswith('in:') else None
        if held is None:
            endpoint = []
            for node in skill['nodes']:
                prefix = 'in:' + node['id'] + ':'
                if str(socket).startswith(prefix):
                    endpoint = [node['id'], str(socket)[len(prefix):]]
                    break
            if len(endpoint) != 2 or not any(n['id'] == endpoint[0] for n in skill['nodes']):
                raise ValueError('This skill has no input %s' % socket)
            node = next(n for n in skill['nodes'] if n['id'] == endpoint[0])
            kind, declared = _inner_input(node, endpoint[1])
            saved = public.get(socket, {}).get('value')
            if kind in _TEXT_TYPES and isinstance(saved, (list, dict)):  # a list or object filed as text stays one
                kind = 'list' if isinstance(saved, list) else 'object'
            if typed and kind == 'text' and node['type'] == 'script.python' and isinstance(value, str) \
                    and re.fullmatch(r'\s*-?\d+(\.\d+)?\s*', value):
                hint = (' The Script got the text %r. If it needs a number, set that Script input to number and save'
                        ' the node type again, or set the wire\'s Conversion to Number.' % value)
            value = _as_input(typed, kind, declared, value, declared.get('name') or endpoint[1].removeprefix('param:'))
            identity = 'input-' + hashlib.sha256(str(socket).encode()).hexdigest()[:24]
            skill['nodes'].append({'id': identity, 'type': PARAM_ENGINE, 'params': {'type': 'json', 'value': value}, 'position': {'x': 0, 'y': 0}})
            skill['wires'] = [w for w in skill['wires'] if w['to'] != {'node': endpoint[0], 'socket': endpoint[1]}]
            skill['wires'].append({'id': identity, 'from': {'node': identity, 'socket': 'value'}, 'to': {'node': endpoint[0], 'socket': endpoint[1]}})
            continue
        try:
            value = coerce(held['params'].get('type', 'json'), value)
        except ValueError:
            # Plain text into Task parameters (no type) or a Choice goes in; a Choice checks it when it runs.
            if held['params'].get('type') not in (None, 'choice', 'enum'):
                raise
        held['params']['value'] = value   # a wired value sets the inner Parameter
    # A pure call computes outputs without recording a run in its definition file.
    only = {node['id'] for node in skill['nodes']} if pure else None
    inner = run_document(skill, invoke=invoke, stopped=stopped, depth=depth+1, path=path,
                         only=only, _source=source, _parent=parent, trigger_admission=trigger_admission,
                         pure_only=pure_only)
    if path and not pure:
        def record(document):
            for node in document['nodes']:
                if node['id'] in inner['results'] and node['params'] == original.get(node['id']):
                    node['result'] = inner['results'][node['id']]
            if inner.get('run'):
                document.setdefault('properties', {})['canvasRun'] = inner['run']
            return []
        recorded = copy.deepcopy(source)
        record(recorded)
        _leave_unconfirmed_to_caller(recorded)
        canvas_documents._stamp(recorded, source, 'Session', 'called by ' + str(params.get('called_by') or 'canvas'))
        write_document(path, recorded)
    if inner.get('approvalId'):
        return {'approvalId': inner['approvalId']}, 'Waiting for approval'
    if inner.get('run', {}).get('state') == 'Unconfirmed':
        from .host_exec import UNCONFIRMED_HOST_MESSAGE, UnconfirmedHostRun
        raise UnconfirmedHostRun(UNCONFIRMED_HOST_MESSAGE)
    if not inner['succeeded']:
        raise ValueError('Skill failed: '+'; '.join(r.get('error','') for r in inner['results'].values() if r.get('error')) + hint)
    return skill_result(inner)


# Engines whose purity a parameter decides: a case input or public socket may not feed them while scoring.
_PURITY_BY_PARAMS = ('thing.agent', 'skill', 'script.python')


def _scoring_admitted(variant, inputs):
    """Improve scores only pure steps and tool-free model calls (thing.model), whatever the file's nodeType or a
    case input says: a candidate or an input that would turn a step into an effect is refused before it runs."""
    for step in variant.get('nodes') or []:
        if step['type'] != 'thing.model' and not canvas_documents.is_pure(step['type'], step.get('params') or {}):
            raise ValueError('Improve never runs an effect while scoring: %s' % (step.get('title') or step['type']))
    by_id = {step['id']: step for step in variant.get('nodes') or []}
    public = [entry.get('socket') for entry in (variant.get('properties') or {}).get('nodeType', {}).get('public', [])
              if isinstance(entry, dict)]
    for socket in [*dict(inputs or {}), *public]:
        parts = str(socket).split(':')
        target = by_id.get(parts[1]) if len(parts) >= 2 and parts[0] == 'in' else None
        if target is not None and target['type'] in _PURITY_BY_PARAMS:
            raise ValueError('A case input may not feed %s while scoring.' % (target.get('title') or target['type']))


def _improve_skill(node, params, feeds, *, invoke, stopped, depth):
    """Improve this skill (skill_improve.py): variants run through run_skill on a scratch copy; layers 1-2 and the
    promoted nodes are written into the skill's own file; promotion is an Approve card (agent_permission)."""
    from . import skill_improve
    from .hook_decision import agent_permission, approval_input, approval_status
    from .model_router import composer_chat
    skill = feeds.get('skill') or params.get('skill_file')
    if isinstance(skill, dict):
        skill = skill.get('path') or skill.get('session_file')
    if not isinstance(skill, str) or not skill.strip():
        raise ValueError('Wire a saved skill (.archhub file) into skill.')
    path = str(local_path(skill.strip()))
    document = read_document(path)
    effects = [n.get('title') or n['type'] for n in document['nodes']
               if not canvas_documents.is_pure(n['type'], n['params']) and n['type'] != 'thing.model']
    if effects:
        raise ValueError('Improve runs skills made of pure steps and model calls; these change things outside it: '
                         + ', '.join(effects[:5]))
    if float(params.get('budget') or 0) != 0:
        raise ValueError('Budget above $0 needs a paid route; set it to $0 to use the free routes.')

    def run_case(variant, inputs):
        _scoring_admitted(variant, inputs)  # every candidate and every case input, before anything runs
        with tempfile.TemporaryDirectory(prefix='archhub-improve-') as folder:
            scratch = Path(folder) / 'variant.archhub'
            scratch.write_text(json.dumps(variant, ensure_ascii=False), encoding='utf-8')
            produced, _display = run_skill({'session_file': str(scratch), 'skill': variant['id'], 'called_by': 'Improve this skill'},
                                           invoke=invoke, stopped=stopped, depth=depth, feeds=dict(inputs))
        return produced.get('out')

    def write(target, current, note):
        with canvas_documents.locked(target):
            before = read_document(target)
            canvas_documents._stamp(current, before, 'Session', note)
            write_document(target, current)

    def hold_card(title, detail):
        hold, digest = agent_permission(os.environ, 'Improve this skill', title, 'write', detail, '')
        if not hold:
            raise ValueError('The Approve card could not be saved.')
        return {'id': hold, 'digest': digest}

    # shortcut: the model route is the router default (free first); a per-node route parameter comes with paid routes.
    propose = lambda prompt: composer_chat({'prompt': prompt, 'agent': 'BABOOM', 'model': canvas_documents._router()['default_model']})['answer']
    return skill_improve.improve(path, feeds.get('cases') or params.get('cases') or [], read=read_document, write=write,
                                 run_case=run_case, propose=propose, hold_card=hold_card,
                                 card_status=lambda hold: approval_status(os.environ, hold),
                                 card_detail=lambda hold: approval_input(os.environ, hold),
                                 rounds=int(params.get('rounds') or 3), promote=str(params.get('promote') or 'Ask me'))


def skill_result(inner):
    last = inner['results'][inner['order'][-1]]['output'] if inner['order'] else {}
    produced = {'out': last}
    for key, result in inner['results'].items():
        for socket, value in (result.get('output') or {}).items():
            produced['out:%s:%s' % (key, socket)] = value
    return produced, 'Skill ran %d nodes' % len(inner['order'])


def linked_session(params, *, shared=False):
    """Follow identity across APPTIDY renames; never execute a replacement at an old path.
    shared: a read-only caller (read_document(shared=True))."""
    path = local_path(params.get('session_file'))
    try:
        document = read_document(path, shared=shared)
    except FileNotFoundError:
        matches = [row for row in load_skills() if row['skill']['id'] == params.get('skill')]
        if len(matches) != 1:
            raise ValueError('Linked session is missing or ambiguous')
        path, document = matches[0]['path'], matches[0]['skill']
    if document['id'] != params.get('skill'):
        raise ValueError('Linked session identity changed')
    return str(path), document


def check_session_links(document, ancestors=frozenset(), visited=None):
    """Refuse linked recursion before any effect, including files changed since placement."""
    visited = set() if visited is None else visited
    if document['id'] in ancestors:
        raise ValueError('Cycle detected in linked sessions')
    if len(ancestors) > 8 or len(visited) > 128:
        raise ValueError('Linked sessions exceed 8 levels or 128 files')
    if document['id'] in visited:
        return
    for node in document['nodes']:
        if node['type'] == 'skill' and node['params'].get('session_file'):
            check_session_links(linked_session(node['params'])[1], ancestors | {document['id']}, visited)
    visited.add(document['id'])


def insert_session(document, path, x=80, y=100):
    """One linked group; the referenced document remains the owner of its graph."""
    from uuid import uuid4
    document = validate(document)
    path = local_path(path)
    child = read_document(path)
    check_session_links(child, {document['id']})
    node = {'id': str(uuid4()), 'type': 'skill', 'title': child['title'], 'children': [],
            'params': {'skill': child['id'], 'session_file': str(path)},
            'ports': skill_ports(child, catalogue()), 'position': {'x': x, 'y': y}}
    item = next((row for row in catalogue() if row['id'] == 'skill:' + child['id']), None)
    if item:
        node.update(item=item['id'], params=copy.deepcopy(item['params']), ports=copy.deepcopy(item['ports']),
                    paramDefs=copy.deepcopy(item.get('paramDefs', [])))
        node.update(canvas_documents.node_contract('skill'))
        node['pure'] = canvas_documents.is_pure('skill', item['params'])
        node['approvalRequired'] = child.get('properties', {}).get('nodeType', {}).get('kind') == 'effect'
    document['nodes'].append(node)
    return node


def split_sessions(path):
    """Replace legacy session islands with references, retaining the source in Undo."""
    import copy
    path = local_path(path)
    saved = []
    source = read_document(path)
    if source.get('properties', {}).get('taskContext') or source.get('properties', {}).get('sessionMigration') == 1 or sum(
            n.get('agentWork', {}).get('role') == 'session' or n['type'] == 'thing.agent' and bool(n['params'].get('session'))
            for n in source['nodes']) < 2:
        return saved
    recovery = checkpoint(path, 'Before splitting task sessions')
    def split(document):
        document.setdefault('properties', {})['sessionMigration'] = 1
        snapshot = next(row['document'] for row in document['properties']['checkpoints'] if row['id'] == recovery['id'])
        snapshot.setdefault('properties', {})['sessionMigration'] = 1
        sessions = [n for n in document['nodes'] if n.get('agentWork', {}).get('role') == 'session'
                    or n['type'] == 'thing.agent' and n['params'].get('session')]
        if len(sessions) < 2:
            return []
        ownership = {}
        for session in sessions:
            ownership[session['id']] = session['id']
        changed = True
        while changed:
            changed = False
            for node in document['nodes']:
                owner = ownership.get(node.get('agentWork', {}).get('owner') or node.get('parent'))
                if owner and node['id'] not in ownership:
                    ownership[node['id']] = owner
                    changed = True
        replacements, crossings = {}, []
        for session in sessions:
            ids = {key for key, owner in ownership.items() if owner == session['id']}
            child = new_document(session.get('title') or 'Session')
            child['id'] = 'session-' + hashlib.sha256((document['id'] + '\0' + session['id']).encode()).hexdigest()[:32]
            child['nodes'] = copy.deepcopy([n for n in document['nodes'] if n['id'] in ids])
            for node in child['nodes']:
                if node.get('parent') not in ids:
                    node.pop('parent', None)
            child['wires'] = copy.deepcopy([w for w in document['wires'] if w['from']['node'] in ids and w['to']['node'] in ids])
            child['groups'] = [copy.deepcopy(g) for g in document['groups'] if g['id'] in ids and set(g['nodes']) <= ids]
            ports = skill_ports(child, catalogue())
            for wire in document['wires']:
                for side, other, direction in (('from', 'to', 'source'), ('to', 'from', 'target')):
                    if wire[side]['node'] in ids and wire[other]['node'] not in ids:
                        endpoint = wire[side]
                        socket = ('out:' if side == 'from' else 'in:') + endpoint['node'] + ':' + endpoint['socket']
                        if not any(p['id'] == socket for p in ports[direction]):
                            ports[direction].append({'id': socket, 'type': 'any', 'label': endpoint['socket']})
            child.setdefault('properties', {})['sessionPorts'] = ports
            target = document_path(path.parent, child)
            if target.exists():
                existing = read_document(target)
                if existing['nodes'] != child['nodes'] or existing['wires'] != child['wires']:
                    raise ValueError('Migration destination contains different work')
            else:
                write_document(target, child)
            group = {'id': session['id'], 'type': 'skill', 'title': child['title'], 'children': [],
                     'params': {'skill': child['id'], 'session_file': str(target)},
                     'position': dict(session['position']), 'ports': ports}
            replacements[session['id']] = group
            saved.append(str(target))
        for wire in document['wires']:
            a, b = ownership.get(wire['from']['node']), ownership.get(wire['to']['node'])
            if a and a == b:
                continue
            wire = copy.deepcopy(wire)
            for side, owner in (('from', a), ('to', b)):
                if owner:
                    endpoint = wire[side]
                    socket = ('out:' if side == 'from' else 'in:') + endpoint['node'] + ':' + endpoint['socket']
                    ports = replacements[owner]['ports']['source' if side == 'from' else 'target']
                    if not any(p['id'] == socket for p in ports):
                        ports.append({'id': socket, 'type': 'any', 'label': endpoint['socket']})
                    wire[side] = {'node': owner, 'socket': socket}
            crossings.append(wire)
        document['nodes'] = [replacements[n['id']] if n['id'] in replacements else n for n in document['nodes']
                             if n['id'] not in ownership or n['id'] in replacements]
        document['wires'] = crossings
        document['groups'] = [{**g, 'nodes': list(dict.fromkeys(ownership.get(n, n) for n in g['nodes']))}
                              for g in document['groups'] if g['id'] not in ownership]
        for node in document['nodes']:
            if node.get('children'):
                node['children'] = list(dict.fromkeys(ownership.get(n, n) for n in node['children']))
        return []
    canvas_documents.edit(path, 'Migration', 'split task sessions (Undo restores shared canvas)', split, solve_changed=False)
    return saved


def execution_wires(document, known=None, *, strict=False):
    """Resolve saved group aliases for execution, leaving portable wire records alone."""
    from .node_params import ports as node_ports

    nodes = {node['id']: node for node in document['nodes']}
    groups = {identity for identity, node in nodes.items() if node.get('children') and not node.get('fixed')}
    if not groups:
        return document['wires']

    def contains(group, member):
        seen = set()
        while member['id'] not in seen and member.get('parent') in nodes:
            seen.add(member['id'])
            parent = nodes[member['parent']]
            if member['id'] not in parent.get('children', []):
                break
            if parent['id'] == group:
                return True
            member = parent
        return False

    def physical(endpoint, prefix, side):
        nonlocal known
        group, key = endpoint['node'], endpoint['socket']
        if group not in groups or not key.startswith(prefix):
            return endpoint
        suffix = key[len(prefix):]
        matches = []
        for split, char in enumerate(suffix):
            if char != ':':
                continue
            member = nodes.get(suffix[:split])
            socket = suffix[split + 1:]
            if not member or member['id'] in groups or not contains(group, member):
                continue
            if known is None:
                known = {row['id']: row for row in catalogue()}
            engine = member['type']
            item = known.get(member.get('item')) or next((r for r in known.values() if r['engine'] == engine), None)
            base = member.get('ports') if engine in ('skill', 'script.python') else None
            if item and item['engine'] == engine and any(p['id'] == socket for p in node_ports(member, base or item['ports'])[side]):
                matches.append({'node': member['id'], 'socket': socket})
        if len(matches) == 1:
            return matches[0]
        if strict:
            raise ValueError('Unknown or ambiguous group socket on ' + nodes[group].get('title', group))
        return endpoint

    return [
        wire if wire.get('inferred') or wire.get('enabled') is False else {
            **wire, 'from': physical(wire['from'], 'out:', 'source'), 'to': physical(wire['to'], 'in:', 'target')
        }
        for wire in document['wires']
    ]


def approval_current(document, continuation, identity):
    expected = continuation['document'].get('properties', {}).get('canvasRun', {})
    current = document.get('properties', {}).get('canvasRun', {})
    if not current.get('id') or current['id'] != expected.get('id') or current.get('inputs', {}).get(identity) != expected.get('inputs', {}).get(identity):
        return False
    binding = continuation.get('sheet_binding')
    if binding:
        from .nodeslib_v2_engines import sheet_title_block
        if sheet_title_block(binding['params'], binding['feeds'], document) != binding['selected']:
            return False
    binding = continuation.get('ifc_binding') or continuation.get('dwg_binding')
    if binding:
        from .nodeslib_v2_engines import ifc_export_request, dwg_export_request
        request = dwg_export_request if 'dwg_binding' in continuation else ifc_export_request
        try:
            if request(binding['params'], binding['feeds'], document) != binding['effect']:
                return False
        except (OSError, ValueError, KeyError):
            return False
    binding = continuation.get('bcf_binding')
    if binding:
        from .daily_work_nodes import resolve_bcf_version
        try:
            if resolve_bcf_version({'bcf_version': binding['version_input']}, {}, document) != binding['version']:
                return False
            if 'naming_inputs' in binding:
                from .daily_work_nodes import bcf_request
                resolved = bcf_request(*binding['naming_inputs'], document)
                if resolved['bcf_path'] != binding['output'] or resolved.get('_assigned_bcf') != binding.get('assigned'):
                    return False
            with open(binding['source'], 'rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != binding['digest']:
                    return False
        except (OSError, ValueError):
            return False
    def canonical(value):
        value = copy.deepcopy(value)
        for row in value['nodes']:
            row.pop('result', None)
            row.pop('position', None)
            for key in file_parameters(row):
                if key in row['params']:
                    row['params'][key] = resolve_file_parameter(row['params'][key], continuation['path'])
        return value['nodes'], value['wires']
    if canonical(document) != canonical(continuation.get('source') or continuation['document']):
        return False
    execution = continuation['document'] if continuation.get('source') else document
    try:
        wires = execution_wires(execution, strict=True)
    except ValueError:
        return False
    for row in execution['nodes']:
        incoming = [wire for wire in wires if wire['to']['node'] == row['id'] and not wire.get('inferred') and wire.get('enabled') is not False]
        if input_signature(row, incoming, continuation['path']) != expected.get('inputs', {}).get(row['id']):
            return False
    return True


def input_signature(node, incoming, path):
    return hashlib.sha256(json.dumps({
        'node': {k: v for k, v in node.items() if k not in ('result', 'position', 'title', 'color', 'icon')},
        'incoming': incoming,
        'paths': {p: resolve_file_parameter(node['params'].get(p), path) for p in file_parameters(node)}},
        sort_keys=True).encode()).hexdigest()


def _leave_unconfirmed_to_caller(document):
    """A called saved node's own file never keeps an unknown result: the calling canvas holds it. Kept in the shared
    file it would stick every canvas that uses the node."""
    properties = document.get('properties', {})
    run = properties.get('canvasRun')
    if run:
        properties['canvasRun'] = {**run, 'state': 'Ended' if run.get('state') == 'Unconfirmed' else run.get('state'),
                                   'attempts': {key: row for key, row in run.get('attempts', {}).items()
                                                if 'outcome' in row}}
    for node in document['nodes']:
        if (node.get('result') or {}).get('status') == 'Unconfirmed':
            node['result'] = {'status': 'Out of date', 'output': {}}  # not reused: the caller's retry runs it again


def persist_run(document, path, source=None, called=False):
    """Record the run's results and state into the file as it is now; retain portable inputs for linked invocations.

    A run may execute outside the document lock (canvas.run, Studio run to node), so only node results and
    canvasRun are merged under the lock: an edit or autosave made meanwhile is kept, never overwritten."""
    run = document['properties']['canvasRun']
    run.setdefault('start', time.time())
    if not AUTOMATION_FIRE.get(None):
        run['hand'] = uuid4().hex  # every save of his Run uploads: a half-done record that got up is not the finished one
    results = {node['id']: node.get('result') for node in document['nodes']}
    with canvas_documents.locked(path):
        try:
            current = read_document(path)
        except FileNotFoundError:
            current = None
        if current is None or current.get('id') != (source if source is not None else document).get('id'):
            current = copy.deepcopy(source) if source is not None else copy.deepcopy(document)
        saved = current
        for node in saved['nodes']:
            if results.get(node['id']) is not None:
                node['result'] = copy.deepcopy(results[node['id']])
        saved.setdefault('properties', {})['canvasRun'] = copy.deepcopy(document['properties']['canvasRun'])
        if called:
            _leave_unconfirmed_to_caller(saved)
        write_document(path, saved)
    order = set(run.get('order', (node['id'] for node in document['nodes'])))
    results = {node['id']: node.get('result') or {} for node in document['nodes'] if node['id'] in order}
    state = run.get('state')
    if state in ('Waiting', 'Ended'):
        approval = next((result['output'].get('approvalId') for result in results.values()
                         if result.get('status') == 'Waiting for approval'
                         and isinstance(result.get('output'), dict)), None)
        outcome = run_outcome({'approvalId': approval, 'results': results,
                               'succeeded': state == 'Ended' and all(
                                   result.get('status') in ('Done', 'Disabled', 'Skipped')
                                   for result in results.values())})
    else:
        outcome = {'state': 'unconfirmed' if state == 'Unconfirmed' else 'running'}
    # The history holds status only; node results remain in the document.
    append_run(path, {'id': run['id'], 'trigger': 'manual', 'kind': 'manual', 'start': run['start'],
                     'end': time.time() if state == 'Ended' else None,
                     'approvalId': None, 'failedNode': '', 'error': '', **outcome}, saved['id'])


def begin_attempt(continuation, node, params, feeds):
    document = continuation['document']
    run = document['properties']['canvasRun']
    attempts = run.setdefault('attempts', {})
    previous = copy.deepcopy(attempts.get(node['id'], {}))
    history = previous.pop('history', [])
    attempts[node['id']] = {
        'runId': run['id'], 'nodeId': node['id'],
        'inputSignature': hashlib.sha256(json.dumps({'params': params, 'feeds': feeds}, sort_keys=True).encode()).hexdigest(),
        'history': history + ([previous] if previous else [])}
    if node['type'] == 'thing.file.write':
        attempts[node['id']]['check'] = {'path': params['path'], 'sha256': hashlib.sha256(str(params.get('content', '')).encode('utf-8')).hexdigest()}
    for row in document['nodes']:
        if row['id'] in continuation['completed']:
            row['result'] = copy.deepcopy(continuation['completed'][row['id']])
        if row['id'] == node['id']:
            row['result'] = {'status': 'Unconfirmed', 'output': {},
                             'error': 'This step may have run. Check result or Run this step again.'}
    persist_run(document, continuation['path'], continuation.get('source'))  # on disk until the reply, also in a saved node


class TriggerWaitingForApproval(ValueError):
    pass


_RUNS = threading.Condition()
_RUNNING = [0]
_HOLDING = ContextVar('run_slot_held')
# Set by a trigger's own fire (not Run now, not Approve), for the run and every skill run inside it.
AUTOMATION_FIRE = ContextVar('automation_fire')


def _plan_only_run(document, *, roots=None, invoke=None, stopped=None, path=None, **_ignored):
    """D-057 Plan only stops effects only (SPEC 1.4, 3.2): pure nodes still solve; an effect node, a frozen node
    and every node it feeds show Planned and nothing outside the document changes."""
    order = _run_document(document, roots=roots, plan_only=True)['order']
    nodes = {n['id']: n for n in document['nodes']}
    incoming = {}
    for wire in execution_wires(document):
        if wire.get('enabled') is not False:
            incoming.setdefault(wire['to']['node'], []).append(wire['from']['node'])
    held = set()
    for key in order:
        node = nodes[key]
        if (node.get('frozen') or not canvas_documents.is_pure(node['type'], node['params'])
                or any(source in held for source in incoming.get(key, []))):
            held.add(key)
    pure = [key for key in order if key not in held]
    results = {}
    if pure:
        ran = _run_document(document, roots=pure, invoke=invoke, stopped=stopped, only=set(pure),
                            cached=set(order) - set(pure), path=path, pure_only=True)
        results.update({key: ran['results'][key] for key in pure if key in ran.get('results', {})})
    for key in held:
        results[key] = {'status': 'Planned', 'output': (nodes[key].get('result') or {}).get('output', {}), 'error': ''}
    return {'ok': True, 'planOnly': True, 'order': order, 'results': results,
            'succeeded': not any(row.get('status') == 'Error' for row in results.values())}


def run_document(document, **options):
    """Settings › Agents › Running agents at once: above it a new top-level run waits in line; Model calls per run caps it."""
    # A run started from inside a run (a nested or skill run, at any depth) uses its parent's slot: no self-wait.
    from .hook_decision import RUN_DOCUMENT, approval_scope
    owner = RUN_DOCUMENT.get() or document  # the session document; anything else cannot run (validate refuses it)
    if (not options.get('pure_only') and not options.get('plan_only') and not options.get('depth')
            and isinstance(owner, dict) and approval_scope(owner, os.environ)['mode'] == 'Plan only'):
        return _plan_only_run(document, **options)
    if options.get('depth') or options.get('plan_only') or options.get('pure_only') or _HOLDING.get(None):
        return _run_document(document, **options)
    from .model_router import RUN_CALLS
    from .settings_owner import agent_setting
    calls = RUN_CALLS.set([0, agent_setting('runCalls')])
    with _RUNS:
        _RUNS.wait_for(lambda: _RUNNING[0] < agent_setting('maxRuns'))
        _RUNNING[0] += 1
    held = _HOLDING.set(True)
    run_owner = RUN_DOCUMENT.set(document)
    try:
        return _run_document(document, **options)
    finally:
        RUN_DOCUMENT.reset(run_owner)
        _HOLDING.reset(held)
        RUN_CALLS.reset(calls)
        with _RUNS:
            _RUNNING[0] -= 1
            _RUNS.notify_all()


def _run_document(document, *, invoke=None, roots=None, stopped=None, depth=0, plan_only=False, cached=(), only=None, path=None, again=False, budget_s=None, _resume=None, _each=None, _source=None, _parent=None, trigger_admission=None, pure_only=False):
    """Validate the whole plan before invoking existing engines in wire order."""
    from collections import deque
    from .host_exec import UnconfirmedHostRun
    from .library_engines import STEM_RUN_ENGINES
    from .pipeline_engines import PIPELINE_ENGINES
    from .stem_graph_evaluation import longest_each_plans, collect_each_runs, each_fault
    validate(document)
    if not plan_only and only is None:
        check_session_links(document)
    nodes = {n['id']: n for n in document['nodes']}
    incoming = {key: [] for key in nodes}
    outgoing = {key: [] for key in nodes}
    known = {row['id']: row for row in catalogue()}
    all_wires = execution_wires(document, known, strict=True)
    connected_inputs = set()
    for wire in all_wires:
        if wire.get('inferred') or wire.get('enabled') is False:
            continue
        target = wire['to']['node'], wire['to']['socket']
        if target in connected_inputs:
            raise ValueError('An input socket accepts one wire')
        connected_inputs.add(target)
        incoming[wire['to']['node']].append(wire)
        outgoing[wire['from']['node']].append(wire)
    selected = set(nodes)
    if roots:
        if any(root not in nodes for root in roots):
            raise ValueError('Run target is absent')
        selected = set(roots)
        pending = list(roots)
        while pending:
            for wire in incoming[pending.pop()]:
                source = wire['from']['node']
                if source not in selected:
                    selected.add(source)
                    pending.append(source)
    degrees = {key: len(incoming[key]) for key in selected}
    queue = deque(key for key in nodes if key in selected and degrees[key] == 0)
    order = []
    while queue:
        key = queue.popleft()
        order.append(key)
        for wire in outgoing[key]:
            target = wire['to']['node']
            if target in degrees:
                degrees[target] -= 1
                if degrees[target] == 0:
                    queue.append(target)
    if len(order) != len(selected):
        raise ValueError('Cycle detected: disconnect a feedback wire before Run')
    if plan_only:
        return {'ok': True, 'order': order}
    if not pure_only:
        from .workshop_tasks import check_work_record
        check_work_record(document)
        if any(nodes[key]['params'].get('workshop_step') for key in order):
            raise ValueError('Historical work record: run the executable workflow for fresh results, not the saved evidence.')
    # SPEC 3.2: every run has an explicit budget: the session's Run budget (Session card › Parameters) when it sets one,
    # otherwise the sum of its nodes' own seconds.
    if budget_s is None and depth == 0:
        budget_s = canvas_documents.session_run_budget(document)
    if budget_s is None:
        budget_s = sum((nodes[key].get('budget') or {}).get('seconds', canvas_documents.BUDGET_DEFAULT['seconds']) for key in order)
        if depth == 0:  # Settings › Agents › Time per run: the ceiling when the session sets no Run budget
            from .settings_owner import agent_setting
            budget_s = min(budget_s, agent_setting('runSecs'))
    if type(budget_s) not in (int, float) or budget_s < 0:
        raise ValueError('Run budget must be non-negative seconds')
    deadline = time.monotonic() + budget_s
    from .canvas_documents import THING_ENGINES
    from .node_params import PARAM_ENGINE, ports as node_ports
    for key in order:
        node = nodes[key]
        if node.get('agentWork', {}).get('role') == 'session':
            continue
        engine = node['type']
        if engine not in PIPELINE_ENGINES and engine not in STEM_RUN_ENGINES and engine not in ('note', 'skill', PARAM_ENGINE, 'data.dataset', 'data.field') and engine not in THING_ENGINES:
            raise ValueError('Missing engine: '+engine)
        entry = known.get(node.get('item')) or next((r for r in known.values() if r['engine'] == engine), None)
        if entry and entry['engine'] != engine:
            raise ValueError('Library item and engine disagree')
        if entry:
            for side, wires, end in [('source', outgoing[key], 'from'), ('target', incoming[key], 'to')]:
                base = node.get('ports') if engine in ('skill', 'script.python') or engine == 'note' and type(node['params'].get('plan_order')) is int else None
                sockets = {p['id'] for p in node_ports(node, base or entry['ports'])[side]}
                if any(wire[end]['socket'] not in sockets for wire in wires):
                    raise ValueError('Unknown socket on '+node.get('title',key))
    if trigger_admission is not None:
        trigger_admission()
    run = None
    if only is None and not pure_only:
        signatures = {key: input_signature(nodes[key], incoming[key], path) for key in nodes}
        previous = document.get('properties', {}).get('canvasRun', {})
        invalid = canvas_documents.downstream(document, [key for key in nodes if signatures[key] != previous.get('inputs', {}).get(key)], wires=all_wires)
        if previous and _resume is None:
            from .hook_decision import approval_status
            closed = [key for key in nodes if nodes[key].get('result', {}).get('status') == 'Waiting for approval'
                      and approval_status(os.environ, nodes[key]['result'].get('output', {}).get('approvalId')) not in ('pending', 'releasing')]
            invalid.update(canvas_documents.downstream(document, closed, wires=all_wires))
        if previous and (invalid or again) and _resume is None:
            from .hook_decision import ask_reviews, withdraw_approval
            pending = {c['id'] for c in ask_reviews() if c['status'] == 'pending'}
            waiting_nodes = [key for key in nodes if nodes[key].get('result', {}).get('status') == 'Waiting for approval']
            invalid.update(canvas_documents.downstream(document, waiting_nodes, wires=all_wires))
            for key in waiting_nodes:
                identity = nodes[key]['result'].get('output', {}).get('approvalId')
                if identity in pending:
                    if trigger_admission is not None:
                        raise TriggerWaitingForApproval('This workflow has a run waiting for approval.')
                    withdraw_approval(os.environ, identity, 'canvas input changed' if not again else 'Run all again')
        run = {'id': previous.get('id') or str(uuid4()), 'inputs': signatures, 'budget_s': budget_s, 'order': order,
               'start': time.time() if again else previous.get('start', time.time()),
               'attempts': copy.deepcopy(previous.get('attempts', {}))}
        if again:
            run['id'] = str(uuid4())
        elif _resume is None:
            _resume = {key: copy.deepcopy(nodes[key]['result']) for key in order
                       if key not in invalid and nodes[key].get('result')
                       # A failed, blocked or stopped step runs again from itself; upstream results are reused.
                       and nodes[key]['result'].get('status') not in ('Idle', 'Running', 'Out of date', 'Error', 'Declined', 'Blocked', 'Stopped')
                       and not (nodes[key]['type'] == 'skill' and nodes[key]['params'].get('session_file'))}
        _mark_run(run, document)
        document.setdefault('properties', {})['canvasRun'] = run
        # Uncertain effects survive edits and Run all again until explicitly reconciled.
        for key, attempt in run['attempts'].items():
            if key in nodes and 'outcome' not in attempt:
                if _resume is None:
                    _resume = {}
                for downstream in canvas_documents.downstream(document, [key]) - {key}:
                    _resume.pop(downstream, None)
                prior = _resume.get(key) or nodes[key].get('result') or {}
                reason = prior.get('error') if prior.get('status') == 'Unconfirmed' else None
                _resume[key] = {'status': 'Unconfirmed', 'output': {},
                                'error': reason or 'This step may have run. Check result or Run this step again.'}

    def finish(results, approval_id=None):
        if run is not None:
            for key, result in results.items():
                nodes[key]['result'] = copy.deepcopy(result)
                # An Unconfirmed step keeps an open attempt, so Run again and Run all do not send it again.
                attempt = run['attempts'].get(key)
                if result['status'] == 'Unconfirmed' and (attempt is None or 'outcome' in attempt):
                    history = [*attempt.get('history', []), {k: v for k, v in attempt.items() if k != 'history'}
                               ] if attempt else []
                    run['attempts'][key] = {'runId': run['id'], 'nodeId': key, 'history': history}
            run['state'] = 'Unconfirmed' if any(r['status'] == 'Unconfirmed' for r in results.values()) else 'Waiting' if approval_id else 'Ended'
            if path:
                persist_run(document, path, _source, depth > 0)
        answer = {'ok': True, 'succeeded': all(r['status'] in ('Done', 'Disabled', 'Skipped') for r in results.values()),
                  'results': results, 'order': order}
        if run is not None:
            answer['run'] = run
        if approval_id:
            answer['approvalId'] = approval_id
        return answer

    results = copy.deepcopy(_resume or {})
    waiting = next((r.get('output', {}).get('approvalId') for r in results.values() if r.get('status') == 'Waiting for approval'), None)
    if waiting:
        return finish(results, waiting)
    outputs = {key: value.get('output', {}) for key, value in results.items() if value.get('status') in ('Done', 'Solved', 'Skipped')}
    for key in order:
        if key in results:
            continue
        if stopped is not None and stopped():
            for pending_key in order:
                if pending_key not in results:
                    results[pending_key] = {'status':'Stopped','output':{},'error':'Stopped by you.'}
            break
        if time.monotonic() > deadline:
            for pending_key in order:
                if pending_key not in results:
                    results[pending_key] = {'status': 'Stopped', 'output': {}, 'error': 'Run budget of %g s reached before this step.' % budget_s}
            break
        node = nodes[key]
        if only is not None and key not in only:
            # A solve reuses the outputs upstream nodes already show; it never re-runs them.
            held = node.get('result') or {}
            if held.get('status') in ('Done', 'Solved') and key not in cached:
                outputs[key] = held.get('output', {})
            continue
        if node.get('frozen'):
            results[key] = {'status':'Disabled', 'output':{}}
            continue
        # A branch If/Switch did not take, and everything only it feeds, is Skipped, not an error.
        untaken = [w for w in incoming[key] if results.get(w['from']['node'], {}).get('status') == 'Skipped' or (
            nodes[w['from']['node']]['type'] in ('control.if', 'control.switch') and w['from']['node'] in outputs
            and w['from']['socket'] not in outputs[w['from']['node']])]
        # A Merge takes whichever branch arrived; it is Skipped only when none did.
        if untaken and (node['type'] != 'control.merge' or len(untaken) == len(incoming[key])):
            results[key] = {'status': 'Skipped', 'output': {}}
            continue
        wired = [w for w in incoming[key] if w not in untaken]
        blocked = next((w['from']['node'] for w in wired if w['from']['node'] not in outputs), None)
        if blocked:
            results[key] = {'status':'Blocked', 'output':{}, 'error':'Upstream node did not produce output'}
            continue
        if node.get('bypassed'):
            values = [outputs[w['from']['node']][w['from']['socket']] for w in wired]
            ports = node_ports(node, (known.get(node.get('item')) or {}).get('ports', {}))['source']
            if len(values) != 1 or not ports or len({p.get('type', 'any') for p in ports}) != 1:
                results[key] = {'status': 'Error', 'output': {}, 'error': 'Bypass needs one connected input and outputs of one type.'}
                continue
            outputs[key] = {p['id']: values[0] for p in ports}
            results[key] = {'status': 'Skipped', 'output': outputs[key]}
            continue
        engine = node['type']
        started = time.perf_counter()
        try:
            if node.get('agentWork', {}).get('role') == 'session':
                outputs[key] = {'result': node['params'].get('result', '')}
                results[key] = {'status': 'Skipped', 'output': outputs[key]}
                continue
            shaped, streams = _split_each_wires(wired, nodes, outputs, engine, key)
            _match_feeds(shaped)
            constants = {}
            for _wire, socket_name, value in shaped:
                constants[socket_name] = value
            plans = longest_each_plans(streams, constants)

            each_state = None
            def run_once(plan):
                params, bound = _params_and_feeds(node, engine, dict(plan))
                for name in file_parameters(node) if engine != PARAM_ENGINE else ():
                    if name in params:
                        params[name] = resolve_file_parameter(params[name], path)
                entry = known.get(node.get('item')) or next((r for r in known.values() if r['engine'] == engine), {})
                for port in node_ports(node, node.get('ports') or entry.get('ports', {}))['target']:
                    if engine != PARAM_ENGINE and port.get('type') == 'file' and port['id'] in bound:
                        bound[port['id']] = resolve_file_parameter(bound[port['id']], path)
                produced, display = _dispatch_node(
                    document, node, engine, params, bound,
                    invoke=invoke, stopped=stopped, depth=depth, trigger_admission=trigger_admission,
                    pure_only=pure_only,
                    continuation={'document': document, 'source': _source or document, 'roots': roots, 'completed': results,
                                  'path': str(path), 'each': each_state, 'parent': _parent, 'depth': depth} if path else None)
                if run is not None and key in run['attempts'] and 'outcome' not in run['attempts'][key]:
                    outcome = {'status': 'Waiting for approval' if isinstance(produced, dict) and produced.get('approvalId') else 'Done', 'output': produced, 'display': display}
                    run['attempts'][key]['outcome'] = copy.deepcopy(outcome)
                    nodes[key]['result'] = copy.deepcopy(outcome)
                    if path:
                        persist_run(document, path, _source, depth > 0)
                return produced, display

            if plans is None:
                produced, display = run_once(constants)
                if node.get('agentWork') or node.get('approvalRequired'):
                    from .agent_work import redact
                    produced, display = redact(produced), redact(display)
                json.dumps(produced, allow_nan=False)
                outputs[key] = produced
                results[key] = {'status':'Done', 'output':produced, 'display':display, 'elapsed_ms': round((time.perf_counter() - started) * 1000, 2)}
                if isinstance(produced, dict) and produced.get('approvalId'):
                    results[key]['status'] = 'Waiting for approval'
                    for pending_key in order:
                        if pending_key not in results:
                            results[pending_key] = {'status': 'Waiting', 'output': {}, 'error': 'Waiting for approval before continuing.'}
                    return finish(results, produced['approvalId'])
            else:
                # foreach.each: one run per item. decide() stays inside the effect.
                held_each = (_each or {}).get(key)
                rows = copy.deepcopy(held_each['rows']) if held_each else []
                plans = held_each['remaining'] if held_each else list(plans)
                for index, plan in enumerate(plans):
                    if stopped is not None and stopped():
                        rows.append((None, None, 'Stopped by you.'))
                        continue
                    try:
                        each_state = {'rows': rows, 'remaining': plans[index+1:]}
                        produced, display = run_once(plan)
                        if isinstance(produced, dict) and produced.get('approvalId'):
                            results[key] = {'status': 'Waiting for approval', 'output': produced, 'display': display}
                            for pending_key in order:
                                if pending_key not in results:
                                    results[pending_key] = {'status': 'Waiting', 'output': {}, 'error': 'Waiting for approval before continuing.'}
                            return finish(results, produced['approvalId'])
                        json.dumps(produced, allow_nan=False)
                        rows.append((produced, display, each_fault(produced, display)))
                    except UnconfirmedHostRun:
                        raise
                    except Exception as error:
                        rows.append((None, None, str(error)))
                entry = known.get(node.get('item')) or next(
                    (r for r in known.values() if r.get('engine') == engine), None)
                names = [
                    p['id'] for p in node_ports(node, (entry or {}).get('ports') or {}).get('source') or []
                    if isinstance(p, dict) and p.get('id')]
                output, shown, error = collect_each_runs(rows, names)
                if not error:
                    outputs[key] = output
                held_result = {'status': 'Error' if error else 'Done', 'output': output, 'display': shown}
                if error:
                    held_result['error'] = error
                results[key] = held_result
        except UnconfirmedHostRun as error:
            results[key] = {'status': 'Unconfirmed', 'output': {}, 'error': str(error)}
        except Exception as error:
            results[key] = {'status':'Error', 'output':{}, 'error':str(error), 'elapsed_ms': round((time.perf_counter() - started) * 1000, 2)}
        if run is not None:
            nodes[key]['result'] = copy.deepcopy(results[key])
            if key in run['attempts'] and results[key]['status'] != 'Unconfirmed':
                run['attempts'][key]['outcome'] = copy.deepcopy(results[key])
            if path:
                persist_run(document, path, _source, depth > 0)
    return finish(results)


class SessionFiles:
    """Files are data; recent paths and crash recovery remain local to the profile."""
    def __init__(self, directory=None, *, sign_resume_pointer=None, _resolved_directory=None, _read_only=False):
        self.sign_resume_pointer = sign_resume_pointer
        self.directory = (Path(directory) if directory
                          else (_resolved_directory or sessions_directory(_wait_for_locks=not _read_only)))
        self.directory.mkdir(parents=True, exist_ok=True)
        self.metadata = Path(directory) if directory else profile_directory() / 'data' / 'sessions'
        self.metadata.mkdir(parents=True, exist_ok=True)

    def _recent(self):
        path = self.metadata/'recent.json'
        try:
            rows = strip_test_write(json.loads(_metadata_io(path.read_text, encoding='utf-8')))
        except FileNotFoundError:
            return []
        if not isinstance(rows, list):
            raise ValueError('Recent session list is invalid')
        return [row for row in rows if isinstance(row, dict) and isinstance(row.get('path'), str) and row['path']]

    def recent(self):
        """Home's recent files: the newest 20 of the account's files."""
        return self._owned()[:20]

    def _owned(self):
        """Every file this account opened or saved, newest first (signed pointers; no cap: the Library lists them all)."""
        target = self.metadata/'recent.json'
        with _METADATA_LOCK:
            rows = self._recent()
            if self.sign_resume_pointer is not None and any(self._legacy_resume_parts(row) for row in rows):
                try:
                    with canvas_documents.locked(target, timeout=_lock_poll_timeout()):
                        rows = self._recent()
                        changed = False
                        for row in rows:
                            if self._upgrade_resume_pointer(row):
                                changed = True
                        if changed:
                            self._write_pointer_metadata(target, rows)
                except TimeoutError:
                    rows = [dict(row) for row in rows]
                    for row in rows:
                        self._upgrade_resume_pointer(row)
            return [{key: value for key, value in row.items() if key != 'desktop_resume'}
                    for row in rows if self._owns_resume_pointer(row)]

    def known_paths(self):
        return None if self.sign_resume_pointer is None else {row['path'] for row in self._owned()}

    def remember(self, path, document):
        with _METADATA_LOCK, canvas_documents.locked(self.metadata/'recent.json'):
            row = {'id': str(path), 'path': str(path), 'name': document['title'], 'title': document['title']}
            self._sign_pointer(row)
            rows = [row] + [r for r in self._recent() if r['path'] != str(path)]
            self._write_pointer_metadata(self.metadata/'recent.json', rows)

    def forget_path(self, path):
        """Remove the deleted file from startup recovery and Home recents."""
        path = Path(path)
        recent = self.metadata/'recent.json'
        current = self.metadata/'current.json'
        with _METADATA_LOCK, canvas_documents.locked(recent):
            rows = self._recent()
            kept = [row for row in rows if Path(row['path']) != path]
            if len(kept) != len(rows):
                self._write_pointer_metadata(recent, kept)
        with _METADATA_LOCK, canvas_documents.locked(current):
            pointer = self._load_resume_pointer(current)
            if isinstance(pointer, dict):
                selected = pointer.get('path')
                if not selected and isinstance(pointer.get('id'), str):
                    selected = self.directory/(pointer['id']+'.archhub')
                if selected and Path(selected) == path:
                    _metadata_io(current.unlink)

    def remove_session(self, identity):
        """Remove a workflow from the user's Sessions directory (or forget an external recent)."""
        if not isinstance(identity, str) or not identity.strip():
            raise ValueError('Choose a workflow to remove.')
        candidates = []
        known = self.known_paths()
        for row in load_skills(known):
            if str(row['path']) == identity or row['skill'].get('id') == identity:
                candidates.append((Path(row['path']).resolve(), row['skill'].get('id', '')))
        if not candidates:
            candidate = local_path(identity)
            if candidate.exists() and (known is None or str(candidate) in known):
                doc = read_document(candidate)
                candidates.append((candidate, doc.get('id', '')))
        if not candidates:
            raise ValueError('No such saved workflow.')
        target, doc_id = candidates[0]
        try:
            from .workshop_mailbox import application_history, profile_database
            if profile_database().is_file():
                with application_history(read_only=True, existing_only=True) as history:
                    if history._db.execute("SELECT 1 FROM sqlite_master WHERE name='workshop_tasks'").fetchone():
                        active = history._db.execute(
                            "SELECT id FROM workshop_tasks WHERE session_path=? AND status='claimed' AND lease_until>=?",
                            (str(target), time.time())).fetchone()
                        if active:
                            raise ValueError('Stop active agent work on this workflow before removing it.')
        except ValueError:
            raise
        except Exception as error:  # noqa: BLE001
            logging.getLogger(__name__).debug('Task check skipped during workflow removal: %s', error)
        if target.parent == self.directory.resolve():
            with canvas_documents.locked(target):
                if doc_id and _PORTABLE_ID.fullmatch(doc_id):
                    run_file = runs_path(target, doc_id)
                    if run_file.exists() and run_file.parent == target.parent and not run_file.is_symlink():
                        run_file.unlink(missing_ok=True)
                if target.exists() and not target.is_symlink():
                    target.unlink()
            follow_to_account(doc_id, removed=True)
        self.forget_path(str(target))
        return {'ok': True, 'removed': str(target), 'id': doc_id}

    def _write_pointer_metadata(self, target, value):
        with tempfile.NamedTemporaryFile(dir=self.metadata, suffix='.tmp', delete=False, mode='w', encoding='utf-8') as stream:
            temporary = stream.name
            json.dump(stamp_test_write(value), stream)
        try:
            _metadata_io(os.replace, temporary, target)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def _current(self, identity, path):
        current = self.metadata/'current.json'
        with _METADATA_LOCK, canvas_documents.locked(current):
            pointer = {'id': identity, 'path': str(local_path(path)) if path else ''}
            self._sign_pointer(pointer)
            self._write_pointer_metadata(current, pointer)

    def _read_current(self):
        current = self.metadata/'current.json'
        with _METADATA_LOCK:
            held = self._load_resume_pointer(current)
            if self.sign_resume_pointer is not None and self._legacy_resume_parts(held):
                try:
                    with canvas_documents.locked(current, timeout=_lock_poll_timeout()):
                        held = self._load_resume_pointer(current)
                        if self._upgrade_resume_pointer(held):
                            self._write_pointer_metadata(current, held)
                except TimeoutError:
                    held = dict(held)
                    self._upgrade_resume_pointer(held)
            return held

    def _sign_pointer(self, pointer):
        if self.sign_resume_pointer is not None:
            pointer['desktop_resume'] = self.sign_resume_pointer(pointer['id'], pointer['path'])

    @staticmethod
    def _resume_pointer_parts(held):
        if isinstance(held, dict):
            parts = tuple(held.get(key) for key in ('id', 'path', 'desktop_resume'))
            if all(type(value) is str for value in parts) and parts[2].isascii():
                return parts
        return None

    def _legacy_resume_parts(self, held):
        parts = self._resume_pointer_parts(held)
        return parts if parts is not None and len(parts[2]) == 64 else None

    def has_legacy_resume_pointers(self):
        """Check the pointer format before making the extra old-account verification."""
        with _METADATA_LOCK:
            try:
                current = self._load_resume_pointer(self.metadata/'current.json')
            except (OSError, ValueError):
                current = None
            return bool(self._legacy_resume_parts(current)) or any(
                self._legacy_resume_parts(row) for row in self._recent())

    def _upgrade_resume_pointer(self, held):
        verify = getattr(self.sign_resume_pointer, 'verify_legacy', None)
        legacy = self._legacy_resume_parts(held) if verify is not None else None
        if legacy is None or not verify(*legacy):
            return False
        self._sign_pointer(held)
        return True

    def _owns_resume_pointer(self, held):
        if self.sign_resume_pointer is None:
            return True
        parts = self._resume_pointer_parts(held)
        return parts is not None and compare_digest(parts[2], self.sign_resume_pointer(*parts[:2]))

    def current_path(self):
        """The file the founder has open. Every reader asks here; none of them writes this choice."""
        with _METADATA_LOCK:
            held = self._read_current()
            if held and self._owns_resume_pointer(held):
                path = held.get('path') or str(self.directory/(held['id']+'.archhub'))
                if isinstance(path, str):
                    return path
        return ''

    def open_files(self):
        """The file the app has open now (agents edit the same file), then recent files."""
        with _METADATA_LOCK:
            held = self._read_current()
            current_open = (held.get('path') or str(self.directory/(held['id']+'.archhub'))
                            if held and self._owns_resume_pointer(held) else '')
            recent = self.recent()
        rows = []
        if current_open:
            title = next((r.get('title', '') for r in recent if r['path'] == current_open and r.get('title')), '')
            try:
                base, _, _ = _session_summary_entry(current_open)
                title = base['title']
            except (OSError, ValueError) as error:
                logging.getLogger(__name__).debug('Open session summary unavailable: %s', error)
            rows.append({'path': current_open, 'open_in_app': True, 'title': title})
        seen = {x['path'] for x in rows}
        rows += [{'path': r['path'], 'open_in_app': False, 'title': r.get('title', '')}
                 for r in recent if r['path'] not in seen]
        return rows

    def _load_resume_pointer(self, path):
        try:
            held = json.loads(_metadata_io(path.read_text, encoding='utf-8')) if path.exists() else {}
            return {} if self.sign_resume_pointer is not None and not isinstance(held, dict) else held
        except (OSError, ValueError):
            if self.sign_resume_pointer is None:
                raise
            return {}  # old/unreadable pointers never authorize automatic document recovery

    def import_file(self, path):
        """A Node-RED/Langflow .json flow opens as a new .archhub beside the session files; a SKILL.md
        becomes a Library skill. Re-importing the same source updates its nodes in place."""
        from .flow_import import gemini_extension_text, import_text
        source = Path(str(path))
        if not source.is_absolute() or not source.is_file() or source.suffix.lower() not in ('.json', '.md', '.yaml', '.yml'):
            raise ValueError('Choose a local Node-RED or Langflow .json flow, or a skill: SKILL.md, AGENTS.md, '
                             'a Goose recipe .yaml or a gemini-extension.json')
        with source.open('rb') as stream:
            raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError('Imported file exceeds 8 MiB')
        text = raw.decode('utf-8-sig')
        if source.name.lower() == 'gemini-extension.json':
            text = gemini_extension_text(text, source.parent)
        kind, imported = import_text(text, source.name)
        if kind != 'skill':
            imported['id'] = 'import-' + hashlib.sha1(str(source.resolve()).lower().encode()).hexdigest()[:16]
        return self._save_import(kind, imported, source.name)

    def import_skill_text(self, text, name='SKILL.md'):
        """A skill given as text (from any agent) becomes a Library skill, exactly as its file would."""
        from .flow_import import import_text
        if len(str(text).encode()) > MAX_BYTES:
            raise ValueError('Imported skill exceeds 8 MiB')
        kind, imported = import_text(str(text), Path(str(name)).name, skill=True)
        return self._save_import(kind, imported, Path(str(name)).name)

    def _save_import(self, kind, imported, label):
        from .flow_import import reimport
        target = document_path(self.directory, imported)
        with canvas_documents.locked(target):
            existing = read_document(target) if target.exists() else None
            document = reimport(existing, imported)
            canvas_documents._stamp(document, existing, 'Import', 'import ' + label)
            write_document(target, document)
        self.remember(target, document)
        return {'ok':True,'document':document,'path':str(target),'kind':kind}

    def dispatch(self, body, *, invoke=None, picker=None, save_picker=None, stopped=None):
        if not isinstance(body,dict) or not isinstance(body.get('action'),str):
            raise ValueError('Session file action is required')
        action = body['action']
        if action == 'resolve-session':
            path, document = linked_session(body.get('params') or {})
            return {'ok': True, 'path': path, 'document': document}
        if action == 'update-session':
            document = validate(body.get('document'))
            node = next((n for n in document['nodes'] if n['id'] == body.get('node')), None)
            if not node or not (node.get('params') or {}).get('session_file'):
                raise ValueError('Choose a linked session group')
            resolved_path, child = linked_session(node['params'])
            ports = skill_ports(child, catalogue())
            valid_out = {p['id'] for p in ports['source']}
            valid_in = {p['id'] for p in ports['target']}
            removed = {w['id'] for w in document['wires']
                       if (w['from']['node'] == node['id'] and w['from']['socket'] not in valid_out)
                       or (w['to']['node'] == node['id'] and w['to']['socket'] not in valid_in)}
            document['wires'] = [w for w in document['wires'] if w['id'] not in removed]
            node['title'] = child['title']
            node['ports'] = ports
            node['params']['session_file'] = resolved_path
            return {'ok': True, 'document': validate(document), 'removedWires': len(removed)}
        if action == 'detach-session':
            document = validate(body.get('document'))
            node = next((n for n in document['nodes'] if n['id'] == body.get('node')), None)
            if not node or node['type'] != 'skill' or not node['params'].get('session_file'):
                raise ValueError('Choose a linked session group')
            _, child = linked_session(node['params'])
            child['id'], child['title'] = str(uuid4()), child['title'] + ' copy'
            for key in ('taskContext', 'history', 'revision', 'checkpoints'):
                child.get('properties', {}).pop(key, None)
            _first_row(child, 'detached copy')
            check_session_links(child, {document['id']})
            path = write_document(document_path(self.directory, child), child)
            node['params'] = {'skill': child['id'], 'session_file': path}
            node['title'], node['ports'] = child['title'], skill_ports(child, catalogue())
            return {'ok': True, 'document': document, 'path': path}
        if action == 'insert-session':
            document = validate(body.get('document'))
            node = insert_session(document, body.get('session'), body.get('x', 80), body.get('y', 100))
            return {'ok': True, 'document': validate(document), 'node': node['id']}
        if action == 'split-sessions':
            return {'ok': True, 'sessions': split_sessions(body.get('path'))}
        if action == 'duplicate-home-task':
            from .workshop_mailbox import application_history
            from .workshop_tasks import duplicate_home_task
            with application_history() as history:
                return duplicate_home_task(history, body.get('task'), body.get('path'), self)
        if action == 'add-automation':
            identity = str(uuid4())
            trigger = body.get('trigger', 'manual')
            if trigger not in ('manual', 'schedule', 'file-change', 'host-event'):
                raise ValueError('Choose a supported trigger')
            item_id = {'manual': 'tr_manual', 'schedule': 'tr_schedule', 'file-change': 'tr_file', 'host-event': 'tr_host'}[trigger]
            item = next(i for i in catalogue() if i['id'] == item_id)
            params = dict(item['params'])
            if trigger == 'schedule' and body.get('armed') is False:
                params['armed'] = False
            def automate(document):
                target = next((n for n in document['nodes'] if n['id'] == 'start'), None)
                if target is None:
                    raise ValueError('Choose a task session with a Start input')
                document['nodes'].append({'id': identity, 'type': item['engine'], 'item': item['id'], 'title': item['title'],
                    'params': params, 'position': {'x': target['position']['x'] - 300, 'y': target['position']['y']}})
                occupied = any(w['to'] == {'node': target['id'], 'socket': 'value'} for w in document['wires'])
                if occupied and trigger == 'schedule' and params.get('armed') is False:
                    # A paused alternative stays unwired until the user chooses its destination.
                    return [identity]
                document['wires'] = [w for w in document['wires'] if w['to'] != {'node': target['id'], 'socket': 'value'}]
                document['wires'].append({'id': 'trigger-' + identity, 'from': {'node': identity, 'socket': 'fire'},
                                          'to': {'node': target['id'], 'socket': 'value'}})
                return [identity]
            document, _ = canvas_documents.edit(local_path(body.get('path')), 'You', 'add automation trigger', automate)
            return {'ok': True, 'document': document, 'node': identity}
        if action in ('open', 'initial'):
            from .enforce import guard_effect
            invoke = invoke or guard_effect
        if action in ('agent-skills', 'adopt-skill'):
            # Library > Add a node or plugin > Adopt a skill: every installed agent's skills folder, any vendor.
            from .pipeline_engines import skills_catalogue
            rows = skills_catalogue({}, {})[0]['out']
            if action == 'agent-skills':
                return {'ok': True, 'skills': [{key: row[key] for key in ('name', 'source', 'agent', 'description')}
                                               for row in rows]}
            # Only a skill the listing found is adopted; the window never names a file path.
            chosen = next((row for row in rows if (row['source'], row['name']) == (body.get('source'), body.get('name'))), None)
            if chosen is None:
                raise ValueError('That skill is no longer in its agent\'s skills folder.')
            adopted = self.import_file(chosen['path'])
            return {'ok': True, 'kind': adopted['kind'], 'title': adopted['document']['title'], 'path': adopted['path']}
        if action == 'catalogue':
            known = self.known_paths()
            sessions_out = []
            for candidate, rkey, dstamp in _scandir_archhub(self.directory, (row['path'] for row in self._owned())):
                if known is not None and str(candidate) not in known:
                    continue
                try:
                    base, raw_props, _ = _session_summary_entry(candidate, resolved_key=rkey, fast_dir_stamp=dstamp)
                except (OSError, ValueError):
                    continue
                sessions_out.append({'id': base['id'], 'title': base['title'],
                                     'path': str(candidate), 'kind': base['kind'],
                                     'state': _state_of(raw_props, None),
                                     'pinned': bool(raw_props.get('pinned')),
                                     'nodes': [{'id': n['id']} for n in raw_props.get('nodes', [])]})
            return {'ok':True,'items':catalogue(),'recent':self.recent(),'directory':str(self.directory),
                    'sessions':sessions_out}
        if action == 'initial':
            import sys
            launch = next((a for a in sys.argv[1:] if str(a).lower().endswith('.archhub')), None)
            held = self._read_current()
            if self.sign_resume_pointer is not None and (
                    not self._owns_resume_pointer(held)
                    or launch and str(Path(launch).resolve()) != held.get('path')):
                return {'ok': True, 'document': new_document(), 'path': ''}
            recovery = Path(held['path']) if held.get('path') else self.directory/(held['id']+'.archhub') if held else self.directory/'autosave.archhub'
            selected_path = Path(launch) if launch else recovery
            before_migration = read_document(selected_path) if selected_path.exists() else None
            if self.sign_resume_pointer is not None and (not before_migration or before_migration['id'] != held['id']):
                return {'ok': True, 'document': new_document(), 'path': ''}
            migrated = split_sessions(str(selected_path)) if before_migration else []
            if migrated:
                before_migration.setdefault('properties', {})['sessionMigration'] = 1
            document = read_document(selected_path) if before_migration else new_document()
            if before_migration:
                canvas_documents.remember(local_path(str(selected_path)), document)
            return {'ok':True,'document':document,'path':str(launch or held.get('path', '')),
                    **({'migrationDocument': before_migration} if migrated else {})}
        if action == 'starter':
            # A built-in starter becomes the founder's own new session file (the starter itself never changes).
            from .starters import document as starter_document
            document = dormant_copy(starter_document(str(body.get('id') or '')))
            _first_row(document, 'new from a starter')
            path = write_document(document_path(self.directory, document), document)
            canvas_documents.remember(path, document)
            self.remember(path, document)
            self._current(document['id'], path)
            return {'ok':True,'document':document,'path':str(path)}
        if action == 'open':
            path = body.get('path')
            if not path and picker:
                path = picker('Open session','ArchHub session, Node-RED or Langflow flow, a skill from any agent (*.archhub *.json *.md *.yaml *.yml)')
            if not path:
                return {'ok':True,'cancelled':True}
            if not str(path).lower().endswith('.archhub'):
                return self.import_file(path)
            before_migration = read_document(path)
            migrated = split_sessions(path)
            if migrated:
                before_migration.setdefault('properties', {})['sessionMigration'] = 1
            document = read_document(path)
            canvas_documents.remember(local_path(path), document)
            self.remember(local_path(path),document)
            self._current(document['id'], path)
            return {'ok':True,'document':document,'path':str(local_path(path)),
                    **({'migrationDocument': before_migration} if migrated else {})}
        if action in ('save','autosave'):
            document = validate(body.get('document'))
            if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',document['id']):
                raise ValueError('Session id must be a portable filename identifier')
            if action == 'autosave':
                # Autosave is in place: the open file IS the document agents edit too.
                from .canvas_documents import commit_ui
                path = str(local_path(body['path'])) if body.get('path') else str(document_path(self.directory, document))
                issued_save_revision(document, body.get('path') or path)
                base = int(body.get('base_revision', canvas_documents.revision(document)))
                merged = commit_ui(path, document, base, expect_existing=bool(body.get('path')))
                # APPTIDY owns names only in Sessions; external filenames belong to the user.
                parent_dir = Path(path).parent
                if parent_dir == self.directory.resolve():
                    expected_first = parent_dir / (_clean_session_stem(merged['title']) + '.archhub')
                    needs_move = Path(path) != expected_first and document_path(parent_dir, merged).resolve() != Path(path).resolve()
                    renamed = move_session(path, parent_dir) if needs_move else path
                else:
                    renamed = path
                if renamed != path:
                    _relocate_pointers(profile_directory(), [(path, renamed)])
                    path = renamed
                canvas_documents.remember(path, merged)
                self._current(document['id'], path)
                return {'ok':True,'path':path,'document':merged,'revision':merged.get('properties',{}).get('revision',0)}
            path = body.get('path')
            conflict_copy = body.get('conflict_copy_of') if body.get('save_as') else None
            if conflict_copy:
                original = local_path(conflict_copy)
                copy_id = str(uuid4())
                path = str(original.with_name(original.stem + ' (my changes ' + copy_id[:8] + ').archhub'))
                document = {**document, 'id': copy_id, 'properties': {
                    key: value for key, value in document.get('properties', {}).items()
                    if key not in ('revision', 'history', 'checkpoints', 'canvasRun')
                }}
            elif not path and body.get('save_as') and save_picker:
                path = save_picker('Save session','ArchHub session (*.archhub)',str(document_path(self.directory, document)))
                if not path:
                    return {'ok':True,'cancelled':True}
            elif not path:
                path = str(document_path(self.directory, document))
            if not path:
                return {'ok':True,'cancelled':True}
            issue_revision = issued_save_revision(document, path)
            path = str(local_path(path))
            copy_source = conflict_copy or body.get('copy_source')
            if body.get('save_as') and copy_source and local_path(copy_source) == Path(path):
                raise ValueError('Choose a different file for the copy.')
            if body.get('save_as'):
                document = dormant_copy({**document, 'title': Path(path).stem}, copy_source, path)
            if conflict_copy:
                document = canvas_documents.commit_ui(path, document, 0, record_creation=False)
            elif body.get('save_as'):
                portable_parameters(document, path, read_document(path) if Path(path).exists() else None)
                path = write_document(path, document)
                canvas_documents.remember(path, document)
            else:
                base = int(body.get('base_revision', canvas_documents.revision(document)))
                document = canvas_documents.commit_ui(path, document, base, record_creation=False,
                                                      expect_existing=body.get('expect_existing') is True)
            self.remember(path,document)
            self._current(document['id'], path)
            return {'ok':True,'path':path,'document':document,'revision':canvas_documents.revision(document),
                    **({'issueRevision': issue_revision} if issue_revision else {})}
        if action == 'save-skill':
            document = dormant_copy(validate(body.get('document')))
            if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',document['id']):
                raise ValueError('Skill id must be a portable filename identifier')
            return self.dispatch({'action':'save', 'document':document, **({'path': body['path']} if body.get('path') else {})})
        if action in ('scan-node-type', 'save-node-type'):
            document = node_type_document(body.get('document'), body.get('ids'), body.get('name'),
                                          body.get('category', 'Scripts'), body.get('public', []), body.get('kind'))
            if action == 'scan-node-type':
                return {'ok': True, 'pure': all(canvas_documents.is_pure(n['type'], n['params']) for n in document['nodes']),
                        'paths': bool(re.search(r'(?:[A-Za-z]:[\\/]|/Users/|/home/)', json.dumps(document)))}
            return self.dispatch({'action': 'save-skill', 'document': document})
        if action == 'param-op':
            # One implementation of typed parameters for the window and the agents (node_params.py).
            from . import node_params
            document = validate(body.get('document'))
            operations = {'add': node_params.add_param, 'promote': node_params.promote,
                          'demote': node_params.demote, 'set': node_params.set_value}
            operation = operations.get(body.get('op'))
            if operation is None or not isinstance(body.get('args'), list):
                raise ValueError('Parameter operation must be add, promote, demote or set')
            args = body['args']
            if body['op'] == 'add':
                options = dict(args[4]) if len(args) > 4 and isinstance(args[4], dict) else {}
                show = options.pop('show_as_node', False)
                changed = operation(document, *args[:4], **options)
                if show:  # "Show as node" in the add form: expose at once
                    owner = next(n for n in document['nodes'] if n['id'] == changed[0])
                    changed = node_params.promote(document, owner['id'], owner['paramDefs'][-1]['id'])
            else:
                changed = operation(document, *args)
                if body['op'] == 'set' and len(args) >= 3 and args[1] == 'prefer_no_agent' and type(args[2]) is bool:
                    edited_node = next((n for n in document['nodes'] if n['id'] == args[0]), None)
                    if edited_node and edited_node.get('type') == 'thing.session':
                        props = document.setdefault('properties', {})
                        props['preferNoAgent'] = args[2]
                        props['prefer_no_agent'] = args[2]
            return {'ok': True, 'document': validate(document), 'changed': changed}
        if action == 'wire-rule':
            document = validate(body.get('document'))
            return {'ok': True, 'rule': wire_rule(document, body.get('id'), body.get('rule'))}
        if action == 'dataset-op':
            # One implementation of fields, records and cells for the window and the agents (node_datasets.py).
            from . import node_datasets
            document = validate(body.get('document'))
            operations = {'new': node_datasets.new_dataset, 'add-field': node_datasets.add_field,
                          'add-record': node_datasets.add_record, 'set-cell': node_datasets.set_cell,
                          'expose-field': node_datasets.expose_field}
            operation = operations.get(body.get('op'))
            if operation is None or not isinstance(body.get('args'), list):
                raise ValueError('Dataset operation must be new, add-field, add-record, set-cell or expose-field')
            args, options = body['args'], body.get('options') if isinstance(body.get('options'), dict) else {}
            changed = operation(document, *args, **options)
            return {'ok': True, 'document': validate(document), 'changed': changed}
        if action == 'solve':
            from .canvas_documents import solve, write_through
            document = validate(body.get('document'))
            written = []
            for change in body.get('params') or []:
                node = next((n for n in document['nodes'] if n['id'] == change.get('node')), None)
                if node is not None and write_through(node, change.get('key'), change.get('value'), document=document):
                    written.append(change.get('key'))
            return {**solve(document, list(body.get('changed') or []), invoke=invoke, stopped=stopped, path=body.get('path')), 'written': written}
        if action in ('head', 'read'):
            ident = str(body.get('id', ''))
            if not re.fullmatch(r'[A-Za-z0-9_-]{0,128}', ident):
                return {'ok':True,'revision':-1}
            path = local_path(body.get('path')) if body.get('path') else _find_skill_path(ident, self.directory)
            if not path.exists():
                return {'ok':True,'revision':-1}
            from .workshop_tasks import refresh_steps
            refresh_steps(path)
            document = read_document(path)
            canvas_documents.remember(path, document)
            history = document.get('properties',{}).get('history',[])
            head = {'ok':True,'revision':canvas_documents.revision(document),'path':str(path),'by':history[-1]['by'] if history else ''}
            return {**head,'document':document} if action == 'read' else head
        if action == 'member-op':
            # One implementation of pulling an agent out of a group and dropping it back (canvas_documents.py).
            document = validate(body.get('document'))
            operation = {'detach': canvas_documents.detach_member, 'attach': canvas_documents.attach_member}.get(body.get('op'))
            args = body.get('args')
            if operation is None or not isinstance(args, list) or len(args) < 2:
                raise ValueError('Member operation must be detach or attach')
            changed = operation(document, *args)
            return {'ok': True, 'document': validate(document), 'changed': changed}
        if action == 'validate':
            return {'ok':True,'document':validate(body.get('document'))}
        if action == 'copy-watch-folders':
            folders = body.get('folders')
            if not isinstance(folders, list) or any(not isinstance(folder, str) for folder in folders):
                raise ValueError('Choose file watcher folders to copy.')
            source = local_path(body.get('source_path'))
            return {'ok': True, 'folders': [resolve_file_parameter(folder, source) for folder in folders]}
        if action == 'recover-run':
            def recover(document):
                identity = body.get('node')
                node = next(row for row in document['nodes'] if row['id'] == identity)
                run = document.get('properties', {}).get('canvasRun', {})
                attempt = run.get('attempts', {}).get(identity)
                if not attempt or 'outcome' in attempt:
                    raise ValueError('This step has no unconfirmed attempt.')
                if body.get('decision') == 'check':
                    if node['type'] != 'thing.file.write':
                        raise ValueError('This step does not support Check result. Verify the target before running it again.')
                    target = Path(attempt['check']['path'])
                    if hashlib.sha256(target.read_bytes()).hexdigest() != attempt['check']['sha256']:
                        raise ValueError('The real target does not match this attempted write.')
                    node['result'] = {'status': 'Done', 'output': {'path': str(target)}, 'display': 'Checked the real file'}
                    attempt['outcome'] = copy.deepcopy(node['result'])
                elif body.get('decision') == 'retry':
                    attempt['outcome'] = {'status': 'Retry requested', 'output': {}}
                    node['result'] = {'status': 'Out of date', 'output': {}}
                else:
                    raise ValueError('Choose Check result or Run this step again.')
                for row in document['nodes']:
                    if row['id'] != identity and row['id'] in canvas_documents.downstream(document, [identity]):
                        row['result'] = {'status': 'Out of date', 'output': {}}
                run['hand'] = uuid4().hex  # his decision on the step uploads with the record
                return []
            document, _ = canvas_documents.edit(local_path(body['path']), 'You', 'resolve unconfirmed step', recover, solve_changed=False)
            return {'ok': True, 'document': document, 'revision': canvas_documents.revision(document)}
        if action == 'run':
            outcome = {}
            def execute(document):
                shown = validate(body.get('document'))
                def inputs(value):
                    return {'id': value['id'], 'nodes': [{k: v for k, v in n.items() if k != 'result'} for n in value['nodes']],
                            'wires': value['wires']}
                if inputs(shown) != inputs(document):
                    raise ValueError('The canvas changed before Run. Reopen its current values.')
                outcome.update(run_document(document, invoke=invoke, roots=body.get('roots'), stopped=stopped,
                                            path=body.get('path'), again=body.get('again') is True, budget_s=body.get('budget_s')))
                return []
            if body.get('path'):
                document, _ = canvas_documents.edit(local_path(body['path']), 'You', 'Run all again' if body.get('again') else 'Run',
                                                     execute, solve_changed=False)
                return {**outcome, 'document': document, 'revision': canvas_documents.revision(document)}
            execute(validate(body.get('document')))
            return outcome
        if action in ('agent-history', 'fork-node'):
            document = validate(body.get('document'))
            node = next(n for n in document['nodes'] if n['id'] == body.get('node'))
            if action == 'agent-history':
                from .agent_work import history
                return {'ok': True, **history(node)}
            from .agent_work import fork
            ids = fork(document, node['id'])
            return {'ok': True, 'document': validate(document), 'ids': ids}
        raise ValueError('Unknown session file action')


# ------------------------------------------------ session model (ONE BUILD 1) --
# Founder 2026-11-16: one .archhub session = one piece of work; the file (plus one append-only run
# history file beside it) holds everything about it. Every key is optional: a missing key is its default,
# so old files read unchanged and opening never writes. Values that have another owner are referenced,
# never copied (project label -> settings/workspaces.json, global settings -> settings owner,
# members and lease -> workshop_tasks, an input link's value -> the source file, read live).
SESSION_STATES = ('open', 'done', 'archived')
_MODEL_KEYS = frozenset({
    'project', 'state', 'pinned', 'doneCheck', 'settings', 'inputLinks', 'automation',
    'preferNoAgent', 'prefer_no_agent', 'checkpointsOnHome',
})
_PORTABLE_ID = re.compile(r'[A-Za-z0-9_-]{1,128}')
DONE_CHECK_TRIES = 3


def _off(value):
    """A trigger switch is on unless it was switched off (bool, or the text a widget sends)."""
    return value is False or str(value).strip().lower() in ('false', 'off', 'no', '0')


def _check_link(link):
    if not isinstance(link, dict) or set(link) - {'source', 'output', 'input', 'rule'} or not {'source', 'output', 'input'} <= set(link):
        raise ValueError('An input link holds only source, output, input and rule.')
    source = link['source']
    if not isinstance(source, dict) or set(source) != {'path', 'id'} or not isinstance(source['path'], str) or not isinstance(source['id'], str):
        raise ValueError('An input link source is the session path and its document id.')
    relative = source['path'].replace('\\', '/')
    if (not relative.lower().endswith('.archhub') or relative.startswith('/') or ':' in relative
            or any(part in ('', '.', '..') for part in relative.split('/')) or not _PORTABLE_ID.fullmatch(source['id'])):
        raise ValueError('An input link source path is relative to the workspace root, never absolute.')
    for key in ('output', 'input'):
        if not isinstance(link[key], str) or not link[key].strip() or len(link[key]) > 128:
            raise ValueError('An input link names one source output and one receiving input.')
    if not isinstance(link.get('rule', ''), str) or len(link.get('rule', '')) > 4096:
        raise ValueError('An input link rule is text.')


def _check_model(props):
    """The shape of the session-model keys a file may carry; validate() calls this on every read and write."""
    if not isinstance(props, dict):
        return
    if 'project' in props and (not isinstance(props['project'], str) or len(props['project']) > 128):
        raise ValueError('Session project must be a workspace id.')
    if 'state' in props and props['state'] not in SESSION_STATES:
        raise ValueError('Session state must be open, done or archived.')
    if 'pinned' in props and type(props['pinned']) is not bool:
        raise ValueError('Session pinned must be Boolean.')
    if 'preferNoAgent' in props and type(props['preferNoAgent']) is not bool:
        raise ValueError('Session preferNoAgent must be Boolean.')
    if 'prefer_no_agent' in props and type(props['prefer_no_agent']) is not bool:
        raise ValueError('Session prefer_no_agent must be Boolean.')
    if 'checkpointsOnHome' in props and type(props['checkpointsOnHome']) is not bool:
        raise ValueError('Session checkpointsOnHome must be Boolean.')
    if 'doneCheck' in props:
        check = props['doneCheck']
        if (not isinstance(check, dict) or len({'command', 'node'} & set(check)) != 1
                or set(check) - {'command', 'node', 'tries', 'blocked', 'lastError'}
                or not isinstance(check.get('command', check.get('node')), str) or not check.get('command', check.get('node')).strip()
                or len(check.get('command', '')) > 2000 or type(check.get('tries', 0)) is not int or check.get('tries', 0) < 0
                or type(check.get('blocked', False)) is not bool or not isinstance(check.get('lastError', ''), str)):
            raise ValueError('A done check is one command or one check node.')
    if 'settings' in props and (not isinstance(props['settings'], dict) or any(
            not isinstance(key, str) or len(key) > 120 or type(value) not in (str, int, float, bool)
            for key, value in props['settings'].items())):
        raise ValueError('Session settings map a Settings row to one value.')
    if 'inputLinks' in props:
        if not isinstance(props['inputLinks'], list) or len(props['inputLinks']) > 200:
            raise ValueError('Input links must be a list of at most 200 links.')
        for link in props['inputLinks']:
            _check_link(link)


def _registered_roots():
    from .workspace_roots_catalogue import read_registered_roots
    return read_registered_roots()[0]


def _project_of(props, roots, task_row=None):
    held = props.get('taskContext') if isinstance(props.get('taskContext'), dict) else {}
    # Explicitly set project wins (even empty = cleared). Otherwise fall back
    # to held workspace and the unambiguous legacy-label mapping.
    if 'project' in props:
        identity = props.get('project')
        identity = identity if isinstance(identity, str) else ''
        if not identity:
            return {'id': '', 'label': ''}
    else:
        identity = held.get('workspace') or ''
        identity = identity if isinstance(identity, str) else ''
    label = held.get('project')
    if not isinstance(label, str) or not label.strip():
        label = (task_row or {}).get('project')
    label = label.strip() if isinstance(label, str) else ''
    # Only auto-resolve a legacy label when exactly one registered root matches.
    # Ambiguous labels stay visible without granting workspace access.
    if not identity and label:
        matches = [key for key, row in roots.items() if row.get('label') == label]
        if len(matches) == 1:
            identity = matches[0]
    row = roots.get(identity)
    if row:
        return {'id': identity, 'label': row.get('label') or identity}
    # An old project name can group files, but cannot grant access to a workspace.
    return {'id': '' if label else identity, 'label': label}


def _state_of(props, task_row=None):
    if props.get('state') in SESSION_STATES:
        return props['state']
    if task_row and task_row.get('archived'):
        return 'archived'
    return 'done' if task_row and task_row.get('status') == 'done' else 'open'


def _pinned_of(props):
    held = props.get('taskContext') if isinstance(props.get('taskContext'), dict) else {}
    return props['pinned'] if type(props.get('pinned')) is bool else held.get('homePinned') is True


def _prefer_no_agent_of(document):
    props = document.get('properties') if isinstance(document.get('properties'), dict) else {}
    session_node = next((n for n in document.get('nodes', []) if n.get('type') == 'thing.session' and n.get('fixed')), None)
    param_val = ((session_node or {}).get('params') or {}).get('prefer_no_agent')
    if type(param_val) is bool:
        return param_val
    if type(props.get('prefer_no_agent')) is bool:
        return props['prefer_no_agent']
    if type(props.get('preferNoAgent')) is bool:
        return props['preferNoAgent']
    return True


def _checkpoints_on_home_of(props):
    held = props.get('taskContext') if isinstance(props.get('taskContext'), dict) else {}
    return props['checkpointsOnHome'] if type(props.get('checkpointsOnHome')) is bool else held.get('checkpointsOnHome') is True


def authored_registration(document):
    """Distinguish edited declaration canvases from the Workshop's generated registration wiring."""
    if document.get('notes') or document.get('groups'):
        return True
    fixed = {'start':'thing.session', 'fixed-agent':'thing.agent', 'fixed-you':'thing.you', 'fixed-workshop':'thing.workshop'}
    steps = set()
    for node in document['nodes']:
        identity, kind, params = node['id'], node['type'], node['params']
        work = node.get('agentWork') or {}
        if kind == 'thing.agent' and params.get('workshop_step') is True and re.fullmatch(r'step-[0-9a-f]{24}', identity):
            steps.add(identity)
        elif fixed.get(identity) == kind and node.get('fixed'):
            if identity == 'start':
                defaults = canvas_documents.session_param_values()
                if (any(key in params and params[key] != value for key, value in defaults.items())
                        or any(definition['id'] not in defaults for definition in node.get('paramDefs', []))):
                    return True
            continue
        elif identity == 'start' and kind == 'param.value' and params == {'type':'text','value':document['title']}:
            continue
        elif work.get('role') != 'step' or work.get('runnable') is not False:
            return True
    for wire in document['wires']:
        source, target = wire['from'], wire['to']
        if wire.get('rule'):
            return True
        if wire.get('agentOwner'):
            continue
        if (target['node'] in steps and wire['id'] == 'wire-' + target['node'] and target['socket'] == 'task'
                and (source == {'node':'start','socket':'value'} or source['node'] in steps and source['socket'] == 'result')):
            continue
        if (target['node'] == 'start' and target['socket'] in ('agent','profile','rules')
                and wire['id'] == 'fixed-' + target['socket'] and source['socket'] == target['socket']
                and source['node'] == {'agent':'fixed-agent','profile':'fixed-you','rules':'fixed-workshop'}[target['socket']]):
            continue
        return True
    return False


def task_context(document, task=None):
    root = (document.get('properties') or {}).get('taskContext') or {}
    if not task:
        return root
    if root.get('task') == task and not root.get('anchor'):
        return root
    if root.get('task') == task and any(n['id'] == root['anchor'] and n.get('workshopTask') == task for n in document['nodes']):
        return root
    anchor = next((n for n in document['nodes'] if n['id'] == task and n.get('taskContext', {}).get('task') == task), None)
    if anchor is None:
        raise ValueError('This task is no longer on its canvas. Undo its removal to reopen it.')
    return anchor['taskContext']


def session_plan(document, task=None):
    root = (document.get('properties') or {}).get('taskContext') or {}
    held = task_context(document, task)
    if isinstance(held.get('plan'), list):
        return list(held['plan'])
    steps = [n for n in document['nodes'] if type(n['params'].get('plan_order')) is int
             and n.get('workshopTask', root.get('task')) == held.get('task')]
    # the session's own recorded card is left out only when there are other steps
    steps = [n for n in steps if not n['params'].get('unplanned')] or steps
    return [n['title'] for n in sorted(steps, key=lambda n: n['params']['plan_order'])]


def session_fields(document, path=None, *, roots=None, task_row=None):
    """Every session-model field with its default; reads only, never writes."""
    props = document.get('properties') if isinstance(document.get('properties'), dict) else {}
    held = props.get('taskContext') if isinstance(props.get('taskContext'), dict) else {}
    roots = _registered_roots() if roots is None else roots
    state, pinned = _state_of(props, task_row), _pinned_of(props)
    automation = [{'node': node['id'], 'kind': node['type'], 'title': node.get('title', ''),
                   'armed': not _off(node['params'].get('armed', True)),
                   'askBeforeRunning': not _off(node['params'].get('ask_before_running', True))}
                  for node in document['nodes'] if node['type'].startswith('trigger.')]
    return {'id': document['id'], 'title': document['title'], 'path': str(path) if path else '',
            'kind': document_kind(document), 'task': held.get('task') or '',
            **({'authoredRegistration': authored_registration(document)} if str(held.get('task') or '').startswith('declared-') else {}),
            'revision': canvas_documents.revision(document),
            'project': _project_of(props, roots, task_row), 'state': state, 'pinned': pinned,
            'preferNoAgent': _prefer_no_agent_of(document),
            'checkpointsOnHome': _checkpoints_on_home_of(props),
            'onHome': pinned or state == 'open',
            'doneCheck': copy.deepcopy(props['doneCheck']) if isinstance(props.get('doneCheck'), dict) else None,
            'automation': automation, 'settings': dict(props.get('settings') or {}),
            'inputLinks': copy.deepcopy(props.get('inputLinks') or []),
            'context': {'plan': session_plan(document),
                        'handover': dict(held['handover']) if isinstance(held.get('handover'), dict) else {}}}


def _setting_value(identity, value):
    """A session override must be a value the global Settings row accepts (that row stays its owner)."""
    from .settings_owner import preference_setting, keyboard_settings, _PreferenceValues
    if identity.startswith('Keyboard.'):
        commands = keyboard_settings(settings=_PreferenceValues({}))['keyboardCommands']
        if identity.removeprefix('Keyboard.') not in {row['id'] for row in commands} or type(value) is not str or len(value) > 64:
            raise ValueError('Choose a registered keyboard action and a text shortcut.')
        return value
    row = preference_setting(identity)
    if isinstance(value, str) and value in row.get('disabledOptions', {}):
        raise ValueError(row['disabledOptions'][value])
    default = row['default']
    kind = bool if type(default) is bool else int if type(default) is int else str
    if type(value) is not kind or (row.get('options') and value not in row['options']) or (
            'min' in row and not row['min'] <= value <= row['max']):
        raise ValueError('Choose a valid value for ' + row['label'] + '.')
    return value


def resolve_setting(document, identity):
    """The session value when this session sets one, otherwise the global value from its owner."""
    from .settings_owner import preference_setting, keyboard_settings
    props = document.get('properties') or {}
    held = props.get('settings') or {}
    if identity in held:
        return {'value': held[identity], 'scope': 'session'}
    from .workspace_roots_catalogue import applied_workspace_settings
    roots = _registered_roots()
    project = _project_of(props, roots)['id']
    workspace = applied_workspace_settings(roots.get(project, {}))
    if identity in workspace:
        return {'value': workspace[identity], 'scope': 'workspace'}
    if identity.startswith('Keyboard.'):
        row = next((row for row in keyboard_settings()['keyboardCommands'] if 'Keyboard.' + row['id'] == identity), None)
        if row is None:
            raise ValueError('Choose a registered keyboard action.')
        return {'value': row['value'], 'scope': 'global'}
    return {'value': preference_setting(identity)['value'], 'scope': 'global'}


def issued_save_revision(document, path):
    from .daily_work_nodes import assigned_container
    from .workspace_roots_catalogue import folder_identity, issued_destination, register_paths
    target = local_path(path)
    roots = _registered_roots()
    owners = []
    for project, row in roots.items():
        if not row.get('issued_destination'):
            continue
        root = Path(row['path'])
        folder = root / row['issued_destination']
        if not any(candidate.is_relative_to(folder) for candidate in (Path(path), target)):
            continue
        issued_destination(root, row['issued_destination'])
        if not target.is_relative_to(folder) or (row.get('identity') and list(folder_identity(root) or ()) != row['identity']):
            raise ValueError('The issued destination changed. Choose the project folder again.')
        owners.append((project, row))
    if len(owners) > 1:
        raise ValueError('More than one project claims this issued destination. Correct the project registers.')
    if owners:
        project, row = owners[0]
        if _project_of(document.get('properties', {}), roots)['id'] != project:
            raise ValueError('Select the project that owns this issued destination on the document.')
        if resolve_setting(document, 'Projects.Check names before saving')['value'] is False:
            return None
        if not row.get('project_number'):
            raise ValueError('Set the project number used in the naming register.')
        refs = register_paths(row)
        if any(key not in refs or refs[key].suffix.lower() != '.xlsx' for key in ('issuedRegister', 'namingRegister')):
            raise ValueError('Choose both project register workbooks (.xlsx) before saving in the issued folder.')
        rule, revision, _ = assigned_container(refs, row.get('project_number'), None, target.stem, 'ARCHHUB')
        scheme = resolve_setting(document, 'Projects.Revisions')['value']
        formats = {'P01, C01 (ISO 19650)': r'[PC][0-9]{2,}', 'A, B, C': r'[A-Z]+',
                   'Rev 0, 1, 2': r'(?:Rev )?(?:0|[1-9][0-9]*)'}
        if scheme not in formats or not re.fullmatch(formats[scheme], revision):
            raise ValueError(f'The issued register records {revision} under {rule["StandardID"]}. Choose its revision display in Projects or correct the assigned record.')
        return ('Rev ' + revision if scheme == 'Rev 0, 1, 2' and revision.isdecimal() else revision)
    return None


def resolve_project_folder(document, explicit=''):
    """Resolve at use; never copy a machine folder into the portable preference or node parameter."""
    if type(explicit) is not str:
        raise ValueError('Choose a folder for the Session node.')
    if document is None:
        return explicit
    from pathlib import PureWindowsPath
    if explicit and (Path(explicit).is_absolute() or PureWindowsPath(explicit).is_absolute()):
        return explicit
    from .settings_owner import project_subfolder
    relative = project_subfolder(explicit or resolve_setting(document, 'Projects.Working subfolder')['value'])
    roots = _registered_roots()
    project = _project_of(document.get('properties') or {}, roots)['id']
    row = roots.get(project)
    if not row or not row.get('path'):
        return explicit
    return str(Path(row['path']).joinpath(*relative.replace('\\', '/').split('/')))


def _link_root(document, path):
    """Input-link paths are relative to the receiving session's workspace root, else to its own folder."""
    project = _project_of(document.get('properties') or {}, _registered_roots())
    row = _registered_roots().get(project['id']) if project['id'] else None
    return Path(row['path']) if row and row.get('path') else Path(path).parent


def _link_source(document, path, link):
    """Find a link's source by its relative path, then by its document id; None when it is missing."""
    candidate = _link_root(document, path) / link['source']['path']
    try:
        held = read_document(candidate) if candidate.exists() else None
    except (OSError, ValueError):
        held = None
    if held and held['id'] == link['source']['id']:
        return candidate, held
    for folder in {Path(path).parent, sessions_directory(_wait_for_locks=False)}:
        for other in folder.glob('*.archhub'):
            try:
                found = read_document(other)
            except (OSError, ValueError):
                continue
            if found['id'] == link['source']['id']:
                return other, found
    return None, None


def link_states(document, path):
    """State of each input link, read live from its source: waiting, ready, failed or source missing."""
    states = []
    for link in (document.get('properties') or {}).get('inputLinks') or []:
        _found, source = _link_source(document, path, link)
        node_id = link['output'].split('.', 1)[0]
        node = next((n for n in (source or {}).get('nodes', []) if n['id'] == node_id), None)
        status = (node or {}).get('result', {}).get('status', '') if source else ''
        state = ('source missing' if source is None else 'output missing' if node is None else
                 'ready' if status in ('Done', 'Solved') else 'failed' if status == 'Error' else 'waiting')
        states.append({**copy.deepcopy(link), 'state': state})
    return states


def _link_cycle(document, path, depth=0, seen=None):
    """Refuse input links that lead back to this session (spec 3.2), before anything runs."""
    seen = [document['id']] if seen is None else seen
    if depth > 16:
        raise ValueError('Input links exceed 16 levels.')
    for link in (document.get('properties') or {}).get('inputLinks') or []:
        if link['source']['id'] in seen:
            raise ValueError('Cycle detected in input links: ' + link['source']['path'])
        found, source = _link_source(document, path, link)
        if source is not None:
            _link_cycle(source, found, depth + 1, seen + [source['id']])


def _set_project(props, identity, roots):
    """The project writer shared by Session-model and Workshop edits."""
    if type(identity) is not str or (identity and identity not in roots):
        raise ValueError('Choose a registered workspace for the project.')
    props['project'] = identity
    held = props.get('taskContext')
    if isinstance(held, dict):
        held.pop('workspace', None)
        held.pop('project', None)


def set_session_fields(path, values, by='You', *, expected_revision=None):
    """Change session-model fields through the one file edit (lock, attributed history, atomic replace)."""
    if not isinstance(values, dict) or not values or set(values) - _MODEL_KEYS:
        raise ValueError('Unsupported session fields')
    roots = _registered_roots()

    def change(document):
        if expected_revision is not None and canvas_documents.revision(document) != expected_revision:
            raise ValueError('The session changed. Refresh Settings and retry.')
        props = document.setdefault('properties', {})
        held = props.get('taskContext') if isinstance(props.get('taskContext'), dict) else None
        if 'project' in values:
            _set_project(props, values['project'], roots)
        if 'state' in values:
            props['state'] = values['state']
        if 'pinned' in values:
            props['pinned'] = values['pinned']
            if held is not None:
                held.pop('homePinned', None)
        if 'preferNoAgent' in values or 'prefer_no_agent' in values:
            flag = values['prefer_no_agent'] if 'prefer_no_agent' in values else values['preferNoAgent']
            if type(flag) is not bool:
                raise ValueError('Prefer steps with no agent must be Boolean.')
            props['preferNoAgent'] = flag
            props['prefer_no_agent'] = flag
            for node in document['nodes']:
                if node.get('type') == 'thing.session' and node.get('fixed'):
                    node.setdefault('params', {})['prefer_no_agent'] = flag
        if 'checkpointsOnHome' in values:
            if type(values['checkpointsOnHome']) is not bool:
                raise ValueError('Checkpoints on Home must be Boolean.')
            props['checkpointsOnHome'] = values['checkpointsOnHome']
            if held is not None:
                held['checkpointsOnHome'] = values['checkpointsOnHome']
        if 'doneCheck' in values:
            check = values['doneCheck']
            if check is None:
                props.pop('doneCheck', None)
            else:
                if not isinstance(check, dict) or set(check) - {'command', 'node'}:
                    raise ValueError('A done check is one command or one check node.')
                if 'node' in check and not any(n['id'] == check['node'] for n in document['nodes']):
                    raise ValueError('Choose a check node on this canvas.')
                props['doneCheck'] = {**check, 'tries': 0, 'blocked': False}
        if 'settings' in values:
            if not isinstance(values['settings'], dict):
                raise ValueError('Session settings map a Settings row to one value.')
            merged = dict(props.get('settings') or {})
            for identity, value in values['settings'].items():
                if value is None:
                    merged.pop(identity, None)
                else:
                    merged[identity] = _setting_value(identity, value)
            from .settings_owner import validate_session_preferences
            validate_session_preferences(document, merged)
            props['settings'] = merged
        if 'inputLinks' in values:
            from .stem_graph_evaluation import rule_holds
            links = values['inputLinks']
            if not isinstance(links, list):
                raise ValueError('Input links must be a list.')
            for link in links:
                _check_link(link)
                if link.get('rule', '').strip() and rule_holds(link['rule'], None) is None:
                    raise ValueError('Use a wire comparison such as value > 0 or count >= 1.')
            props['inputLinks'] = copy.deepcopy(links)
            _link_cycle(document, path)
        if 'automation' in values:
            if not isinstance(values['automation'], list):
                raise ValueError('Automation lists trigger nodes and their switches.')
            for row in values['automation']:
                node = next((n for n in document['nodes'] if isinstance(row, dict) and n['id'] == row.get('node')), None)
                if node is None or not node['type'].startswith('trigger.') or set(row) - {'node', 'armed', 'askBeforeRunning'} or any(
                        type(row[key]) is not bool for key in ('armed', 'askBeforeRunning') if key in row):
                    raise ValueError('Choose a trigger node and set armed or ask before running on or off.')
                if 'armed' in row:
                    node['params']['armed'] = row['armed']
                if 'askBeforeRunning' in row:
                    node['params']['ask_before_running'] = row['askBeforeRunning']
        for key in ('settings', 'inputLinks'):
            if key in props and not props[key]:
                props.pop(key)
        return []
    document, _ = canvas_documents.edit(str(local_path(str(path))), by, 'session settings', change, solve_changed=False)
    return session_fields(document, path, roots=roots)


def list_sessions(directory=None, *, active_paths=(), saved_paths=()):
    """Home and the Sessions panel: every session file with its fields, grouped by project.

    One directory scan, one workspace read and one task-table read; no polling (the caller refreshes on
    a save or a file change)."""
    from .workshop_tasks import member_presence, rows
    roots = _registered_roots()
    tasks = {}
    try:
        from .workshop_mailbox import application_history, profile_database
        if profile_database().is_file():
            with application_history(read_only=True, existing_only=True) as history:
                for row in rows(history, settle=False):
                    path = row.get('session_path')
                    if isinstance(path, str) and path:
                        tasks[Path(path)] = row
    except Exception as error:  # noqa: BLE001 - no Workshop database yet: files still list, without members
        logging.getLogger(__name__).debug('Session list without task rows: %s', error)
    groups = {}
    resumable = {}
    folder = Path(directory) if directory else sessions_directory(_wait_for_locks=False)
    active = {Path(path) for path in active_paths}
    scanned = {path: (rkey, dstamp) for path, rkey, dstamp in _scandir_archhub(folder, saved_paths)}
    for extra in active:
        scanned.setdefault(Path(extra), (None, None))
    for path in sorted(scanned):
        rkey, dstamp = scanned[path]
        try:
            base, raw_props, updated_at = _session_summary_entry(path, resolved_key=rkey, fast_dir_stamp=dstamp)
        except (OSError, ValueError):
            continue
        # External trigger files appear only while the scheduler admits them.
        # Ordinary saves remain discoverable after choosing another default folder.
        if path.parent != folder and path not in active and base['automation']:
            continue
        row = tasks.get(path)
        state = _state_of(raw_props, row)
        pinned = base['pinned']
        fields = {
            **base,
            'path': str(path),
            'project': _project_of(raw_props, roots, row),
            'state': state,
            'onHome': pinned or state == 'open',
            'doneCheck': copy.deepcopy(base['doneCheck']) if base['doneCheck'] is not None else None,
            'automation': copy.deepcopy(base['automation']),
            'settings': dict(base['settings']),
            'inputLinks': copy.deepcopy(base['inputLinks']),
            'context': copy.deepcopy(base['context']),
            'members': member_presence((row or {}).get('members') or []),
            'updated': updated_at,
        }
        if not isinstance(fields['task'], str) or not fields['task'].strip():
            fields['task'] = (row or {}).get('id', '')
        if fields['task'] and fields['state'] != 'archived' and not (row or {}).get('archived'):
            resumable[path] = fields['task']
        project = fields['project'] if fields['project']['label'] else {'id': '', 'label': ''}
        group = groups.setdefault((project['id'], project['label']), {'project': project, 'sessions': []})
        group['sessions'].append(fields)
    ordered = sorted(groups.values(), key=lambda g: (not g['project']['label'], g['project']['label'].casefold()))
    recent_task = None
    if resumable:
        try:
            for entry in SessionFiles(directory, _resolved_directory=folder, _read_only=True).recent():
                if isinstance(entry, dict) and isinstance(entry.get('path'), str):
                    recent_task = resumable.get(Path(entry['path']))
                    if recent_task:
                        break
        except (OSError, ValueError, RecursionError) as error:
            logging.getLogger(__name__).debug('Recent session history unavailable: %s', error)
    return {'ok': True, 'groups': ordered, 'count': sum(len(g['sessions']) for g in ordered), 'recentTask': recent_task}


def runs_path(path, identity=None):
    """The append-only run history beside the session, named by the document id so a rename keeps it."""
    path = Path(path)
    return path.parent / ((identity or read_document(path)['id']) + '.runs.jsonl')


def _append_run_line(target, entry):
    line = json.dumps({**entry, 'at': time.time()}, ensure_ascii=False, allow_nan=False)
    with target.open('a', encoding='utf-8') as stream:
        stream.write(line + '\n')
        stream.flush()
        os.fsync(stream.fileno())


def append_run(path, entry, identity=None):
    """Append one run line. A later line with the same id is the newer state of that run."""
    target = runs_path(path, identity)
    with canvas_documents.locked(target):
        _append_run_line(target, entry)
    return entry


def claim_run_approval(path, run_id):
    """Consume an asking run once across all writers before dispatch can start."""
    identity = read_document(path)['id']
    target = runs_path(path, identity)
    with canvas_documents.locked(target):
        asking = next((run for run in read_runs(path, identity=identity)
                       if run['id'] == run_id and run.get('state') == 'asking'), None)
        if asking is None:
            raise ValueError('That run is not waiting to be asked.')
        document = read_document(path)
        if document['id'] != identity:
            raise ValueError('The session file changed. Reopen it before approving.')
        node = next((node for node in document['nodes'] if node['id'] == asking['trigger']), None)
        if node is None:
            raise ValueError('The trigger node is no longer on this canvas.')
        _append_run_line(target, {**asking, 'state': 'approved', 'end': time.time()})
        return node


def read_runs(path, limit=200, identity=None):
    """Runs oldest first, each at its newest state. A missing file is no runs yet."""
    try:
        target = runs_path(path, identity)
    except (OSError, ValueError):
        return []
    return _run_rows(target)[-limit:]


def recent_runs(limit=60, directory=None, known_paths=()):
    """App health > Activity: the newest run receipts of every session file (its .runs.jsonl), newest first.

    Runs sit beside their file, so the folders of every file this account opened or saved are read too."""
    folder = Path(directory) if directory else sessions_directory(_wait_for_locks=False)
    folders = list(dict.fromkeys([folder, *(Path(known).parent for known in known_paths)]))
    rows = []
    for each in folders:
        titles = {}
        try:
            scanned = list(_scandir_archhub(each))
        except (OSError, ValueError):  # a network or missing folder lists no runs
            continue
        for path, rkey, dstamp in scanned:
            try:
                base, _, _ = _session_summary_entry(path, resolved_key=rkey, fast_dir_stamp=dstamp)
            except (OSError, ValueError):
                continue
            titles[base['id']] = (base['title'] or path.stem, str(path))
        try:
            targets = list(each.glob('*.runs.jsonl'))
        except OSError:
            continue
        for target in targets:
            title, path = titles.get(target.name[:-len('.runs.jsonl')], (target.name[:-len('.runs.jsonl')], ''))
            rows.extend({**run, 'title': title, 'path': path} for run in _run_rows(target)[-limit:])
    rows.sort(key=lambda row: row.get('end') or row.get('start') or row.get('at') or 0, reverse=True)
    return rows[:limit]


def _run_rows(target):
    try:
        lines = target.read_text(encoding='utf-8').splitlines()
    except (OSError, ValueError):
        return []
    merged = {}
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and isinstance(entry.get('id'), str):
            previous = merged.get(entry['id'], {})
            # Approval continuations write through the ordinary Canvas runner. The run's origin stays fixed.
            if entry.get('kind') == 'manual' and previous.get('trigger') and str(previous.get('kind', '')).startswith('trigger.'):
                entry.update(kind=previous['kind'], trigger=previous['trigger'])
            merged[entry['id']] = {**previous, **entry}
    return list(merged.values())


def last_automation_runs(path, identity):
    target = runs_path(path, identity)
    try:
        info = target.stat()
    except OSError:
        return {}
    return _last_automation_runs(target, info.st_mtime_ns, info.st_size)


@lru_cache(maxsize=64)
def _last_automation_runs(target, modified_ns, size):
    # Read journal changes only; visible Studio surfaces refresh the same schedule rows often.
    return {row['trigger']: row for row in _run_rows(target)
            if str(row.get('kind', '')).startswith('trigger.') and row.get('trigger')
            and row.get('state') in ('succeeded', 'waiting-for-approval', 'unconfirmed', 'failed', 'declined')}


def run_outcome(result):
    """The run state the engine reported: waiting for approval, succeeded or failed (with the failed node)."""
    if not isinstance(result, dict):
        return {'state': 'failed', 'failedNode': '', 'error': str(result)[:500]}
    if result.get('approvalId'):
        return {'state': 'waiting-for-approval', 'approvalId': result['approvalId']}
    if result.get('succeeded'):
        return {'state': 'succeeded'}
    results = result.get('results') or {}
    declined = next((key for key, row in results.items() if row.get('status') == 'Declined'), None)
    if declined is not None:
        return {'state': 'declined', 'failedNode': declined, 'error': results[declined].get('error', '')}
    failed = next((key for key in list(result.get('order') or []) + list(results)
                   if (results.get(key) or {}).get('status') == 'Error'), '')
    return {'state': 'failed', 'failedNode': failed, 'error': str((results.get(failed) or {}).get('error', ''))[:500]}


def record_run(path, trigger, run, *, kind='manual', reason=''):
    """Run once and keep its start and end in the run history; the engine's result is returned unchanged."""
    identity = read_document(path)['id']
    entry = {'id': uuid4().hex, 'trigger': trigger, 'kind': kind, 'reason': reason, 'state': 'running', 'start': time.time()}
    append_run(path, entry, identity)
    try:
        result = run()
    except Exception as refused:
        append_run(path, {**entry, 'state': 'failed', 'failedNode': '', 'error': str(refused)[:500], 'end': time.time()}, identity)
        raise
    append_run(path, {**entry, **run_outcome(result), 'end': time.time()}, identity)
    return result


_SAMPLE_REF_PREFIX = "samples/"
_SAMPLES = Path(__file__).resolve().parent / "samples"

def resolve_sample_input(value: object) -> str | None:
    """Resolve a graph-held sample reference to its shipped local file."""
    text = str(value or "").strip().replace("\\", "/")
    if not text.startswith(_SAMPLE_REF_PREFIX):
        return None
    name = text[len(_SAMPLE_REF_PREFIX):]
    # Only a file the app actually ships under samples/ is a sample reference;
    # any other "samples/..." value is the user's own relative path, unchanged.
    if not name or "/" in name or name in (".", ".."):
        return None
    shipped = _SAMPLES / name
    try:
        if shipped.resolve().parent != _SAMPLES.resolve() or not shipped.is_file():
            return None
    except OSError as error:
        raise ValueError("Shipped sample could not be inspected.") from error
    return str(shipped)


# ------------------------------------------------------------------ account --
# Settings > Account > Sync .archhub files (D-055). "ArchHub account": every session file is the sessions/
# namespace of the one account-sync owner (D-051), keyed by document id. "OneDrive" / "Google Drive": the
# Sessions folder moves into that drive's own synced folder (set_sessions_directory) and its app syncs it.
_ACCOUNT_PREFIX = 'sessions/'
_ACCOUNT_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,127}')
_FOLLOW = {}  # document id -> another save arrived while its upload ran
_FOLLOW_LOCK = threading.Lock()
_SHARED_LOCK = threading.Lock()
SYNC_ACCOUNT = 'ArchHub account'
SYNC_DRIVES = ('Office server', 'OneDrive', 'Google Drive')  # places whose own folder carries the Sessions folder


def files_follow_account():
    from .settings_owner import declared_setting
    return declared_setting('Account.Sync .archhub files') == SYNC_ACCOUNT


def _account_files():
    """{document id: (path, bytes)} for this account's own sessions (a session shared with it is its owner's)."""
    shared = {entry['id'] for entry in _shared_held().values()}
    return {identity: held for identity, held in _session_files_by_id().items() if identity not in shared}


def _session_files_by_id():
    """{document id: (path, bytes)} for every session in the Sessions folder that fits one account item."""
    found = {}
    for path in sorted(sessions_directory(_wait_for_locks=False).glob('*.archhub')):
        try:
            raw = path.read_bytes()
            identity = str(json.loads(raw).get('id') or '')
        except (OSError, ValueError, AttributeError):
            continue
        if _ACCOUNT_ID.fullmatch(identity) and len(raw) <= MAX_BYTES:
            found[identity] = (path, raw)
    return found


def _account_items():
    if not files_follow_account():
        return {}
    return {_ACCOUNT_PREFIX + identity + '.archhub': ({'path': str(path)}, raw)
            for identity, (path, raw) in _account_files().items()}


def _account_cache(logical, content, expected=''):
    """The account's copy of one session lands in the Sessions folder byte for byte (so both sides hash alike)."""
    if not files_follow_account():
        return False  # nothing written, so this PC has not got the account's copy
    document = json.loads(content)
    validate(document)
    identity = str(document.get('id') or '')
    if _ACCOUNT_PREFIX + identity + '.archhub' != logical:
        raise ValueError('The account item does not match its session id')
    held = _account_files().get(identity)
    return _write_account_copy(held[0] if held else document_path(sessions_directory(), document), content, expected)


def _first_row(document, op):
    """A canvas made whole (a starter, a detached copy) gets its first history row, so a later version is known to hold
    it. Not undoable: there is no canvas before it."""
    canvas_documents._stamp(document, None, 'Studio', op)
    document['properties']['history'][-1]['undoable'] = False


def _rows(document, *, edits=False):
    """The history rows by identity (a row from before rows had ids: revision, time and who), or only the edits."""
    history = (document.get('properties') or {}).get('history') or []
    return [row.get('id') or (row.get('revision'), row.get('at'), row.get('by'))
            for row in history if not (edits and canvas_documents.left_no_edit(row))]


def _holds(newer, older):
    """Whether the newer canvas has what was edited in the older one: the same canvas, or its last edit's row."""
    last = _rows(older, edits=True)[-1:]
    return canvas_documents.authored(newer) == canvas_documents.authored(older) or bool(last) and last[0] in _rows(newer)


def _descends(newer, older):
    """_holds for two files' bytes; False when they cannot be read."""
    try:
        return _holds(json.loads(newer), json.loads(older))
    except (ValueError, KeyError, TypeError, AttributeError) as unread:
        logging.getLogger(__name__).warning('Two versions of a canvas not compared: %s', type(unread).__name__)
        return False


def _hand(document):
    """Which Run of his a canvas's run record carries ('' none). A record with no mark, from before this version, is his
    unless an automation has written here."""
    properties = document.get('properties') or {}
    run = properties.get('canvasRun')
    if not run:
        return ''
    if 'hand' in run:
        return run['hand']
    if any(str(row.get('by')).startswith('trigger:') for row in properties.get('history') or []):
        return ''
    return hashlib.sha256(json.dumps(run, sort_keys=True).encode('utf-8')).hexdigest()


def _mark_run(run, document):
    """His Run gets its own mark; an automation's fire carries the last one on, so a fire is never taken for his."""
    run['hand'] = _hand(document) if AUTOMATION_FIRE.get(None) else uuid4().hex


def _kept(held, arriving, agreed):
    """THE decision: is this version of a canvas kept as its own canvas before another takes its place?

    held: the version about to go. arriving: the one taking its place (for a removal, the agreed one: only what the
    account has survives). agreed: the version the account and this PC last both held; unsent means not in it. File
    bytes; None: there is none. -> None for no copy, else what the copy is (the same answer is the same canvas).

    His edit: anything in a canvas but the view, results, the run record and the save log. His Run: one he pressed
    (Run, Run to here, Run now, Approve) or an agent started. An automation's fire is neither.

        his edit    the arriving file holds it      copy
        none        -                               no
        unsent      yes                             no
        unsent      no                              yes
        sent        yes                             no
        sent        no (an older file arrives)      yes

        his Run     the arriving file holds it      copy
        none        -                               no
        unsent      yes                             no
        unsent      no                              yes, once
        sent        yes or no                       no (the account has it)

    A copy when either part says yes. So fires alone never make a canvas, sent or not, and a fire on top of any row
    above changes no answer: it carries his Run's mark on and edits nothing. A history full of fires gives the same
    answers too: a run, a fire or a view save never pushes an edit's row out.

    A canvas with no edit row (written whole, or a log the previous version had filled with fires) cannot say what
    holds it: then only an edit the account never got is kept.
    """
    authored = canvas_documents.authored
    mine, other, sent = (json.loads(raw) if raw else {} for raw in (held, arriving, agreed))
    unsent = authored(mine) != authored(sent)
    last = _rows(mine, edits=True)[-1:]
    # Unsent with the last edit's row the agreed one already had: a change that left no row (Save As over itself).
    edit = authored(mine) != authored(other) and (
        unsent if not last else not _holds(other, mine) or unsent and last == _rows(sent, edits=True)[-1:])
    hand = _hand(mine)
    run = hand not in ('', _hand(other), _hand(sent))
    if not (edit or run):
        return None
    return json.dumps([authored(mine), hand if run else ''], sort_keys=True)


def _write_copy(document, identity, said):
    """One kept copy, disarmed like every copy here and tied to no task. It can always be written: the name is kept
    short, and one that would pass the size limit indented is written without indentation."""
    properties = {key: value for key, value in (document.get('properties') or {}).items() if key != 'taskContext'}
    kept = dormant_copy({**document, 'id': identity, 'properties': properties,
                         'title': '%s (%s)' % (str(document.get('title') or 'Session')[:80], said)})
    target = document_path(sessions_directory(), kept)
    if len(json.dumps(kept, ensure_ascii=False, indent=2).encode('utf-8')) > MAX_BYTES:
        _write_account_copy(target, json.dumps(kept, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
    else:
        write_document(target, kept)


def _keep_beside(content, arriving, agreed, said, removed=()):
    """The copy _kept asks for, made once however often it is met: answers its account path, None when none is made.
    removed: copies made before, which are not made again."""
    document = json.loads(content)
    validate(document)
    what = _kept(content, arriving, agreed)
    if what is None:
        return None
    identity = str(uuid5(NAMESPACE_URL, 'archhub-kept:' + what))
    logical = _ACCOUNT_PREFIX + identity + '.archhub'
    if logical in removed or identity in _session_files_by_id():
        return None
    _write_copy(document, identity, said)
    return logical


def _account_keep_mine(logical, content, arriving=None, agreed=None):
    # This PC's own file is about to go: a copy that is not here now is made, whatever was made before.
    return _keep_beside(content, arriving, agreed, 'version from ' + os.environ.get('COMPUTERNAME', 'this PC'))


def _account_keep_theirs(logical, content):
    """content: the account's version an upload of this PC replaced. It reached the account, so nothing in it is unsent."""
    from . import account_sync
    held = _account_files().get(logical[len(_ACCOUNT_PREFIX):-len('.archhub')])
    # The other PC's version comes round again and again: one he removed stays removed.
    return _keep_beside(content, held[1] if held else None, content if held else None,
                        'replaced by the save from ' + os.environ.get('COMPUTERNAME', 'this PC'),
                        account_sync.mark('made') or [])


def _write_account_copy(target, content, expected=''):
    """One account item's bytes land in the Sessions folder exactly (so both sides hash alike). With expected (the
    sha256 compared) a file that changed since is left as it is: False, nothing written."""
    with canvas_documents.locked(target):
        if expected and expected != (hashlib.sha256(target.read_bytes()).hexdigest() if target.exists() else None):
            return False
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.' + target.name, suffix='.tmp', delete=False) as stream:
            temporary = stream.name
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            _metadata_io(os.replace, temporary, target)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    with _DOCUMENTS_LOCK:
        _DOCUMENTS.pop(str(target), None)
        _SESSION_FIELDS_CACHE.pop(str(target), None)
    return True


def _account_drop(logical, meta):
    """Removed on another PC: removed here too (only a file still in the Sessions folder)."""
    path = Path(meta.get('path') or '')
    if path.parent == sessions_directory(_wait_for_locks=False) and path.is_file() and not path.is_symlink():
        with canvas_documents.locked(path):
            path.unlink()


# ---- sessions shared with this account by another (F426, D-067) ----
# shared/<owner id>/sessions/<id>.archhub: the owner's item, read (and for an editor written) through the share.
# The copy lands in the Sessions folder like any session; which files are shared copies is this PC's metadata
# (settings/shared-sessions.json, per account), never synced.
_SHARED_PREFIX = 'shared/'
_SHARED_ITEM = re.compile(r'shared/[A-Za-z0-9_-]{1,64}/sessions/([A-Za-z0-9][A-Za-z0-9_-]{0,127})\.archhub')
_SHARE_ROLES = {'Viewer': 'viewer', 'Editor': 'editor', 'Remove': 'removed'}
CLIENT_DATA = 'Client data'


def _shared_state():
    from . import account_sync
    from .user_paths import state_directory
    path = state_directory() / 'settings' / 'shared-sessions.json'
    try:
        whole = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        whole = {}
    whole = whole if isinstance(whole, dict) else {}
    return path, whole, account_sync._account()


def _shared_held():
    """{shared logical path: {'id', 'sha'}} for the signed-in account; 'out' lists this account's shared ids."""
    _path, whole, account = _shared_state()
    mine = whole.get(account, {})
    held = mine.get('in', {}) if isinstance(mine, dict) else {}
    return {key: value for key, value in held.items() if isinstance(value, dict) and _SHARED_ITEM.fullmatch(key)}


def _shared_update(change):
    with _SHARED_LOCK:
        path, whole, account = _shared_state()
        mine = whole.get(account) if isinstance(whole.get(account), dict) else {}
        mine = {'in': dict(mine.get('in', {})), 'out': list(mine.get('out', []))}
        change(mine)
        whole[account] = mine
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps(whole, indent=1, sort_keys=True), encoding='utf-8')
        os.replace(temporary, path)


def _shared_items():
    files = _session_files_by_id()
    return {logical: ({'path': str(files[entry['id']][0])}, files[entry['id']][1])
            for logical, entry in _shared_held().items() if entry['id'] in files}


def _shared_cache(logical, content, expected=''):
    match = _SHARED_ITEM.fullmatch(logical)
    document = json.loads(content)
    validate(document)
    if not match or str(document.get('id') or '') != match.group(1):
        raise ValueError('The shared item does not match its session id')
    held = _session_files_by_id().get(match.group(1))
    if held and logical not in _shared_held() and _kept(held[1], content, None) is not None:
        _shared_keep_copy(logical, held[1])  # this PC's own file with that id: never written over without a copy
    if not _write_account_copy(held[0] if held else document_path(sessions_directory(), document), content, expected):
        return False
    _shared_update(lambda mine: mine['in'].__setitem__(logical, {'id': match.group(1),
                                                                 'sha': hashlib.sha256(content).hexdigest()}))
    return True


def _shared_keep_copy(logical, content):
    """This PC's edit lost to the owner's newer head: it stays as this account's own session, next to theirs."""
    _write_copy(json.loads(content), str(uuid4()), 'my copy')


def _shared_drop(logical, meta):
    """The owner ended the share: the copy goes, unless this PC changed it (then it is kept as this account's own)."""
    entry = _shared_held().get(logical, {})
    path = Path(meta.get('path') or '')
    if path.parent == sessions_directory(_wait_for_locks=False) and path.is_file() and not path.is_symlink():
        raw = path.read_bytes()
        with canvas_documents.locked(path):
            path.unlink()
        if hashlib.sha256(raw).hexdigest() != entry.get('sha'):
            _shared_keep_copy(logical, raw)
    _shared_update(lambda mine: mine['in'].pop(logical, None))


def share_session(session, email, role_name, data_class):
    """Share node (effect, after the Approve card): share one session file with another ArchHub account by email."""
    from . import account_sync
    from .computer_tools import _released
    if not _released():  # whatever calls it, a grant to another account runs only as the Approve card releases it
        raise ValueError('Approve this share first: giving another account a session waits for the Approve card.')
    path = Path(session)
    role = _SHARE_ROLES.get(role_name)
    if role is None:
        raise ValueError('Role must be Viewer, Editor or Remove.')
    if not path.is_file():
        raise ValueError('Choose the session file to share.')
    if any(part.casefold() == '20.clients' for part in path.resolve().parts) and data_class != CLIENT_DATA:
        raise ValueError('This file is client data (20.CLIENTS). Set Data class to Client data so the Approve card '
                         'names it, then Run again.')
    raw = path.read_bytes()
    identity = str(read_document(path).get('id') or '')
    if not _ACCOUNT_ID.fullmatch(identity) or len(raw) > MAX_BYTES:
        raise ValueError('This session cannot ride the account (id or size).')
    logical = _ACCOUNT_PREFIX + identity + '.archhub'
    if role != 'removed' and not account_sync.put(logical, raw):
        raise ValueError('Sign in to your ArchHub account to share.')
    code, answer = account_sync.share(logical, email, role)
    if code != 200:
        detail = answer.get('detail') if isinstance(answer, dict) else None
        raise ValueError('The account did not share it: ' + str(detail or 'not signed in'))

    def note(mine):
        mine['out'] = sorted({*mine['out'], identity})
    _shared_update(note)
    shared = {'session': str(path), 'email': answer.get('grantee_email', email), 'role': role}
    return {'out': shared}, ('Stopped sharing with ' if role == 'removed' else 'Shared with ') + shared['email']


def register_sessions_sync():
    """The sessions/ and shared/ namespaces of the account-sync owner (idempotent), next to settings/ and connections/."""
    from . import account_sync
    account_sync.register(_ACCOUNT_PREFIX, items=_account_items, cache=_account_cache, drop=_account_drop,
                          keep_copy=_account_keep_mine, keep_theirs=_account_keep_theirs, enabled=files_follow_account,
                          descends=_descends, checks_disk=True)
    account_sync.register(_SHARED_PREFIX, items=_shared_items, cache=_shared_cache, drop=_shared_drop,
                          keep_copy=_shared_keep_copy, checks_disk=True)


def follow_to_account(identity, removed=False):
    """A save uploads (a burst coalesces into at most one more upload); a removal leaves the account. Inert unless the row says so.

    A session shared with this account follows to its owner's item (an editor's write; a viewer's is refused there);
    a session this account shared follows even when the row is Off."""
    if not (isinstance(identity, str) and _ACCOUNT_ID.fullmatch(identity)):
        return
    shared = next((key for key, entry in _shared_held().items() if entry['id'] == identity), None)
    if shared and removed:
        return  # removing a shared copy here never removes the owner's session
    _path, whole, account = _shared_state()
    if not account:
        return  # signed out: nothing to follow to, and no thread per save; restore at sign-in sends what is missing
    if not shared and not files_follow_account() and identity not in (whole.get(account) or {}).get('out', []):
        return
    from . import account_sync
    register_sessions_sync()  # an agent's save runs in a process that started no server: the hooks go with the save
    logical = shared or _ACCOUNT_PREFIX + identity + '.archhub'
    if removed:
        threading.Thread(target=account_sync.delete, args=(logical,), name='archhub-session-account', daemon=True).start()
        return
    with _FOLLOW_LOCK:
        if identity in _FOLLOW:  # an upload of this session is running: it sends once more with the newest file
            _FOLLOW[identity] = True
            return
        _FOLLOW[identity] = False

    def send():
        try:
            while True:
                held = _session_files_by_id().get(identity)
                if held and account_sync.put(logical, held[1]) and shared:
                    _shared_update(lambda mine: mine['in'].get(shared, {}).__setitem__(
                        'sha', hashlib.sha256(held[1]).hexdigest()))
                with _FOLLOW_LOCK:
                    if not _FOLLOW.get(identity):
                        return
                    _FOLLOW[identity] = False
        finally:
            with _FOLLOW_LOCK:
                _FOLLOW.pop(identity, None)
    threading.Thread(target=send, name='archhub-session-account', daemon=True).start()


def drive_folder(name, office_folder=None):
    """The synced folder the Sessions folder moves into for a place, or None when that place is not reachable here.

    Office server: the folder the row names (a mapped drive such as Z:\\Projects). OneDrive and Google Drive: the
    folder their own app keeps in sync (pc_maintenance.drive_root, the same answer the backup place uses)."""
    if name == 'Office server':
        if office_folder is None:
            from .settings_owner import declared_setting
            office_folder = declared_setting('Account.Office server folder')
        root = Path(office_folder) if office_folder else None
        root = root if root is not None and root.is_absolute() and root.is_dir() else None
    else:
        from .pc_maintenance import drive_root
        root = drive_root(name)
    return root / 'ArchHub' / 'Sessions' if root is not None else None


def apply_files_sync(previous, choice, office_folder=None):
    """Settings changed Sync .archhub files: move the Sessions folder in or out of a synced place, or follow the account."""
    if choice in SYNC_DRIVES:
        folder = drive_folder(choice, office_folder)
        if folder is None:
            raise ValueError('Choose the office server folder in this row first (a mapped drive such as Z:\\Projects).'
                             if choice == 'Office server' else
                             choice + ' is not set up on this PC. Install it and sign in, then choose it again.')
        set_sessions_directory(folder)
    elif previous in SYNC_DRIVES:
        set_sessions_directory(_default_sessions_directory())
    if choice == SYNC_ACCOUNT:
        from . import account_sync
        threading.Thread(target=account_sync.pull_and_restore, args=(_ACCOUNT_PREFIX,), name='archhub-sessions-account',
                         daemon=True).start()
