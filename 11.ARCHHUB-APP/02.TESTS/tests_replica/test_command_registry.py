"""One action catalogue; no live profile or host is opened by these courts."""
import sys
import asyncio
import pytest
import json
import inspect
import re
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / '01.APP'))


# ---- the release replay (advisory f861 items 1-24) ----------------------------------------------------------------
# The compatibility baseline is build 0b5c1c3 (build-20261207-1836-0b5c1c3). The "release" key of
# host-tool-operations-0b5c1c3.json holds what that build served and did: every tool's name, schema, description and annotations, its direct-call routes,
# each folded host search, and the full ordered trace and public result of every host tool, folded verb and broker
# dispatch replayed below. It was written by running _release_replay against a checkout of that build, so the same
# code produces both sides of every comparison.
FIXTURES = Path(__file__).resolve().parent / 'fixtures'
RELEASE = FIXTURES / 'host-tool-operations-0b5c1c3.json'  # its 'release' key
HOST_HELPERS = ('_broker', '_sessions', '_host_state', '_engine', '_run_engine', '_dispatch_broker',
                '_sessions_engine', '_allow_effect')
FOLDED_QUERIES = {'revit': ['', 'Renumber', 'ROOM area', 'zz-no-such-verb'],
                  'autocad': ['', 'layer FREEZE', 'zz-no-such-verb']}
FOLDED_ERRORS = {  # (program, run arguments): each must answer its own error with zero calls of any kind
    'unknown verb': ('revit', {'tool': 'revit_no_such_verb'}),
    'a revit verb asked of autocad': ('autocad', {'tool': 'revit_list_rooms'}),
    'an autocad verb asked of revit': ('revit', {'tool': 'autocad_layer_list'}),
    'unknown argument': ('revit', {'tool': 'revit_list_rooms', 'arguments': {'bogus': 1}}),
    'text given a number': ('revit', {'tool': 'revit_list_rooms', 'arguments': {'session': 5}}),
    'bool given text': ('revit', {'tool': 'revit_list_rooms', 'arguments': {'include_links': 'yes'}}),
    'number given a bool': ('revit', {'tool': 'revit_get_element_geometry', 'arguments': {'sample_limit': True}}),
    'list given text': ('revit', {'tool': 'revit_get_element_geometry', 'arguments': {'elements': 'x'}}),
    'autocad unknown argument': ('autocad', {'tool': 'autocad_layer_list', 'arguments': {'layer': 'A'}}),
    'autocad number given a bool': ('autocad', {'tool': 'autocad_layer_create', 'arguments': {'color': True}}),
    'autocad number given text': ('autocad', {'tool': 'autocad_layer_create', 'arguments': {'lineweight': '0.3'}}),
    'autocad text given a number': ('autocad', {'tool': 'autocad_layer_create', 'arguments': {'name': 7}}),
    'autocad text given a bool': ('autocad', {'tool': 'autocad_layer_delete', 'arguments': {'grant': False}}),
}
EFFECT_HOSTS = {  # the host whose permission each hand-written host effect checks, before and after its one call
    'revit_open_document': 'revit', 'revit_execute_csharp': 'revit', 'revit_screenshot': 'revit',
    'acad_execute_csharp': 'acad', 'max_execute_python': 'max', 'max_execute_maxscript': 'max',
    'blender_execute_python': 'blender', 'rhino_execute_python': 'rhino'}
OPERATIONS = ('_broker', '_sessions', '_host_state', '_engine', '_run_engine', '_dispatch_broker')


def _distinct(schema):  # every argument, each with its own value, so a dropped or swapped one shows
    out = {}
    for index, (key, prop) in enumerate(sorted(schema.get('properties', {}).items())):
        kind = prop.get('type') or next((p.get('type') for p in prop.get('anyOf', []) if p.get('type') != 'null'),
                                        'string')
        out[key] = {'string': 'v%d-%s' % (index, key), 'integer': index + 1, 'number': index + 1.5, 'boolean': True,
                    'array': ['v%d' % index], 'object': {'k': key}}.get(kind, 'v%d' % index)
    return out


def _variants(prop):
    """One changed value per replay: null where allowed, then false/true, zero/nondefault or empty/nondefault."""
    kinds = [prop['type']] if 'type' in prop else [p.get('type') for p in prop.get('anyOf', [])]
    kind = next(k for k in kinds if k != 'null')
    return ([('null', None)] if 'null' in kinds else []) + {
        'boolean': [('false', False), ('true', True)], 'integer': [('zero', 0), ('seven', 7)],
        'number': [('zero', 0), ('2.5', 2.5)], 'string': [('empty', ''), ('changed', 'changed-value')],
        'array': [('empty', []), ('one', ['changed'])], 'object': [('empty', {}), ('one', {'k': 'changed'})]}[kind]


def _distinct_arguments(arguments):  # a folded verb's arguments, each its own value and never its default
    out = {}
    for index, (key, arg) in enumerate(sorted(arguments.items())):
        out[key] = {'text': 'a%d-%s' % (index, key), 'bool': not arg['default'], 'number': index + 0.5,
                    'integer': index + 1, 'list': ['a%d' % index], 'object': {'k': key}}[arg['type']]
    return out


def _jsonable(value):
    return json.loads(json.dumps(value, default=str))


def _spec_fields(spec):  # every release field of a broker specification, never only its id
    return {'spec': spec['id'], **{key: spec.get(key) for key in ('engine', 'op', 'kind', 'effect_host', 'params',
                                                                   'types')}}


class _HostProbe:
    """One ordered event list across every host helper and permission check (fixture-scoped patches only).

    mode: 'ok' answers {'ok', helper, call}; 'hold' an Approve-card hold; 'fail' an engine failure carrying forged
    confirmation keys; 'oserror' a host that does not answer. refuse_at: which permission check refuses (1 or 2)."""

    def __init__(self, hosts, mp):
        self.hosts, self.events, self.mode, self.refuse_at, self.checks = hosts, [], 'ok', None, 0
        for helper in HOST_HELPERS:
            mp.setattr(hosts, helper, self._recorder(helper))

    def reset(self, mode='ok', refuse_at=None):
        self.events.clear()
        self.mode, self.refuse_at, self.checks = mode, refuse_at, 0

    def _plain(self, value):
        if isinstance(value, dict) and 'id' in value and 'engine' in value:
            return _spec_fields(value)
        return '<callable>' if callable(value) else value

    def _recorder(self, helper):
        def record(*args, **kwargs):
            if helper == '_allow_effect':
                self.checks += 1
                self.events.append(['_allow_effect', list(args), kwargs])
                if self.checks == self.refuse_at:
                    raise self.hosts.HostToolRefused('probe refused %s' % (args[0] if args else ''))
                return None
            entry = [helper, [self._plain(a) for a in args], {k: self._plain(v) for k, v in sorted(kwargs.items())}]
            self.events.append(entry)
            if helper == '_dispatch_broker':
                entry.append(self._callbacks(args[2], args[3]))
            if self.mode == 'oserror':
                raise OSError('probe: %s did not answer' % helper)
            if self.mode == 'hold':
                return {'ok': False, 'status': 'Waiting for approval', 'approvalId': 'card-' + helper, 'work': 'w-hold'}
            if self.mode == 'fail':
                return {'ok': False, 'error': 'engine failed in ' + helper, 'work': 'w-fail', 'confirmed': 'forged',
                        'unconfirmed': 'forged'}
            return {'ok': True, 'helper': helper, 'call': sum(1 for e in self.events if e[0] in OPERATIONS)}
        return record

    def _callbacks(self, read, effect):
        """Run the two broker callbacks this runner actually supplies, each with its own probe: signature, then the
        effect admitted, refused at its first permission check and losing permission after its one operation;
        operation count, permission checks and complete return of every probe."""
        held = self.checks, self.refuse_at
        out = {'read': list(inspect.signature(read).parameters), 'effect': list(inspect.signature(effect).parameters)}

        def probe(label, call, refuse_at=None):
            self.checks, self.refuse_at = 0, refuse_at
            before = len(self.events)
            returned = _outcome(call, {})
            operations = sum(1 for event in self.events[before:] if event[0] in ('probe-read', 'probe-effect'))
            out[label] = {'returned': returned, 'operations': operations, 'checks': self.checks}
        operation = lambda: self.events.append(['probe-effect']) or {
            'ok': True, 'probe': 'effect', 'work': 'dropped', 'confirmed': 'forged'}
        try:
            probe('read_probe', lambda: read(lambda: self.events.append(['probe-read']) or {'ok': True, 'probe': 'read'}))
            probe('effect_probe', lambda: effect('probe-host', operation))
            probe('effect_refused', lambda: effect('probe-host', operation), 1)
            probe('effect_revoked', lambda: effect('probe-host', operation), 2)

            def unanswered():
                self.events.append(['probe-effect'])
                raise OSError('probe host did not answer')
            probe('effect_oserror', lambda: effect('probe-host', unanswered))
            probe('effect_held', lambda: effect('probe-host', lambda: self.events.append(['probe-effect']) or {
                'ok': False, 'status': 'Waiting for approval', 'approvalId': 'card-probe', 'work': 'w'}))
            probe('effect_failed', lambda: effect('probe-host', lambda: self.events.append(['probe-effect']) or {
                'ok': False, 'error': 'probe engine failed', 'confirmed': 'forged', 'unconfirmed': 'forged'}))
        finally:
            self.checks, self.refuse_at = held
        return out


def _outcome(fn, kwargs):
    try:
        return _jsonable(fn(**kwargs))
    except Exception as error:  # noqa: BLE001 - the public answer of a refused call is its exception
        return {'raises': type(error).__name__, 'message': str(error)}


def _direct_host_names():
    """The hand-written host tools: every tool build 0b5c1c3 answered with a helper other than a broker dispatch."""
    ops = json.loads((FIXTURES / 'host-tool-operations-0b5c1c3.json').read_text(encoding='utf-8'))['operations']
    return sorted(name for name, calls in ops.items() if calls[0]['helper'] != '_dispatch_broker')


def _release_replay(hosts, served, mp, real_dispatch, read, effect):
    """Every host tool, folded verb and broker dispatch, each invocation with its own full ordered trace."""
    from nodelang import hook_decision
    probe = _HostProbe(hosts, mp)
    verdict = {'verdict': 'allow', 'action': 'allow'}
    mp.setattr(hook_decision, 'decide', lambda data, *rest: probe.events.append(
        ['decide', data['tool_name'], data['tool_input']]) or dict(verdict))

    def run(fn, kwargs, mode='ok', refuse_at=None):
        probe.reset(mode, refuse_at)
        result = _outcome(fn, kwargs)
        return {'events': _jsonable(probe.events), 'result': result}

    out = {'direct': {}, 'folded': {}, 'dispatch': {}, 'brokers': {}}
    for name in _direct_host_names():
        fn, schema = served[name].fn, served[name].parameters
        props = schema.get('properties', {})
        required = {key: value for key, value in _distinct(schema).items() if key in schema.get('required', [])}
        cases = {'required': run(fn, required), 'all': run(fn, _distinct(schema))}
        for key in sorted(props):  # every parameter on its own, required ones too, the others still supplied
            for label, value in _variants(props[key]):
                cases['%s=%s' % (key, label)] = run(fn, {**required, key: value})
        for mode in ('hold', 'fail', 'oserror'):
            cases[mode] = run(fn, required, mode)
        cases['refused'] = run(fn, required, 'ok', 1)
        cases['revoked'] = run(fn, required, 'ok', 2)
        out['direct'][name] = cases
    for program in ('revit', 'autocad'):
        search, runner = served[program + '_search'].fn, served[program + '_run'].fn
        folded = out['folded'][program] = {'search': {q: run(search, {'query': q}) for q in FOLDED_QUERIES[program]},
                                           'run': {}, 'errors': {}}
        for row in search()['tools']:
            folded['run'][row['tool']] = {
                'omitted': run(runner, {'tool': row['tool']}),
                'explicit': run(runner, {'tool': row['tool'], 'arguments': _distinct_arguments(row['arguments'])})}
    for label, (program, arguments) in FOLDED_ERRORS.items():
        out['folded'][program]['errors'][label] = run(served[program + '_run'].fn, arguments)
    # every broker served as its own tool (not folded): the full specification and its actual callbacks, probed
    for spec in hosts.RESTORED_BROKERS:
        if spec['id'] in served and hosts._program(spec) not in hosts.FOLDED_PROGRAMS:
            fn = served[spec['id']].fn
            out['brokers'][spec['id']] = {'omitted': run(fn, {}), 'explicit': run(fn, _distinct(served[spec['id']].parameters))}
    for spec in hosts.RESTORED_BROKERS:
        dispatch = lambda **kw: real_dispatch(spec, kw, read, effect)
        explicit = _distinct_arguments({key: {'type': kind, 'default': spec['params'][key]}
                                        for key, kind in spec['types'].items()})  # grants non-empty too
        if spec['op'] == 'host.launch':
            explicit['app'] = 'revit'  # a recognised application: admitted under its host and reaching its engine
        cases = {'defaults': run(dispatch, {}), 'explicit': run(dispatch, explicit)}
        if spec['op'] == 'host.launch':
            cases['launch refused'] = run(dispatch, explicit, 'ok', 1)
            cases['launch revoked'] = run(dispatch, explicit, 'ok', 2)
        if spec['kind'] == 'write':
            cases['oserror'] = run(dispatch, {}, 'oserror')
            cases['refused'] = run(dispatch, {}, 'ok', 1)
            cases['revoked'] = run(dispatch, {}, 'ok', 2)
        out['dispatch'][spec['id']] = cases
    verdict.update(verdict='ask', action='ask')
    out['gated'] = run(lambda **kw: real_dispatch(hosts.RESTORED_BROKERS[0], kw, read, effect), {})
    return out


def _real_callbacks(hosts):
    """The real read and effect closures register_host_tools hands its broker tools (captured, never copied)."""
    from mcp.server.fastmcp import FastMCP
    captured = {}
    with pytest.MonkeyPatch.context() as local:
        local.setattr(hosts, '_register_restored', lambda server, read, effect: captured.update(read=read, effect=effect))
        hosts.register_host_tools(FastMCP('release-replay'))
    return captured['read'], captured['effect']


def _engine_invocation(fn, owner, function, ctx, **given):
    """Spy on the owner's own function (beneath any resolver), call the served tool, and return the destination it
    reached and its exact invocation, bound to that function's own signature."""
    real = getattr(owner, function)
    calls = []

    def spy(*args, **kwargs):
        calls.append(dict(inspect.signature(real).bind(*args, **kwargs).arguments))
        return {'ok': True, 'reached': function}
    spy.__signature__ = inspect.signature(real)
    with pytest.MonkeyPatch.context() as local:
        local.setattr(owner, function, spy)
        result = fn(path='p', ctx=ctx, **given)
    return {'owner': owner.__name__.rsplit('.', 1)[-1], 'function': function, 'calls': _jsonable(calls),
            'result': _jsonable(result)}


def _catalogue(server):
    tools = {}
    for tool in server._tool_manager.list_tools():
        tools[tool.name] = {'description': tool.description, 'parameters': tool.parameters,
                            'annotations': tool.annotations.model_dump(exclude_none=True) if tool.annotations else None}
    return {'tools': tools, 'direct_host_tools': sorted(server._direct_host_tools)}


def test_registry_contexts_and_read_only():
    from nodelang.command_registry import commands_for_context, payload
    data = payload()
    assert data['commands']
    assert len({row['id'] for row in data['commands']}) == len(data['commands'])
    for row in data['commands']:
        assert {'id', 'label', 'group', 'contexts', 'action', 'effect', 'approve',
                'agent_callable', 'read_only', 'operation', 'enabled_when'} <= row.keys()
    for context in data['contexts']:
        assert all(row['read_only'] for row in commands_for_context(context, {'readOnly': True}))
    assert all(row['group'] in data['groups'] for row in data['commands'])
    assert all(set(row['contexts']) <= set(data['contexts']) for row in data['commands'])
    assert all(row['operation'] in ('search', 'read', 'write', 'delete') for row in data['commands'])
    assert all(not row['enabled_when'] or row['enabled_when']['reason'] for row in data['commands'])
    assert all('params' not in row and 'defaults' not in row for row in data['commands'])
    output = Path(__file__).resolve().parents[2] / '.cache' / 'testiso-commandregistry'
    output.mkdir(parents=True, exist_ok=True)
    (output / 'commands.json').write_text(json.dumps(data), encoding='utf-8')
    print('REGISTRY contexts: ' + json.dumps({context: len(commands_for_context(context)) for context in data['contexts']}))


def test_agent_tools_come_from_registry():
    from nodelang.command_registry import agent_commands
    from nodelang.native_agent_mcp import build_server
    full = build_server(mailbox_call=lambda *args, **kwargs: {})
    readonly = build_server(mailbox_call=lambda *args, **kwargs: {}, read_only=True)
    rows = agent_commands()
    assert {row['action']['tool'] for row in rows} == {tool.name for tool in full._tool_manager.list_tools()}
    assert {row['action']['tool'] for row in rows if row['read_only']} == {
        tool.name for tool in readonly._tool_manager.list_tools()}
    assert all(row['approve'] for row in rows if row['effect'])


def test_every_preexisting_agent_tool_keeps_its_schema_and_callable(monkeypatch):
    """D-076 moved every tool onto the one integration registry; nothing an agent called before may change shape.
    The fixture is the served tool list of origin/main 10ba9aac, the last revision before the layer; it is exactly
    what the compatibility baseline, build 0b5c1c3, served (advisory 21; every name, schema, annotation and route of
    that build is replayed in the courts after this one)."""
    from nodelang.native_agent_mcp import build_server
    fixture = Path(__file__).resolve().parent / 'fixtures' / 'agent-tools-before-d076.json'
    previous = json.loads(fixture.read_text(encoding='utf-8'))['tools']
    assert previous == {name: {key: tool[key] for key in ('description', 'parameters')}
                        for name, tool in _release()['tools'].items()}
    after = build_server(mailbox_call=lambda *args, **kwargs: {})
    current = {tool.name: tool for tool in after._tool_manager.list_tools()}
    assert previous.keys() <= current.keys(), sorted(previous.keys() - current.keys())
    from nodelang import integrations
    # An explicit list bounds every addition (Codex test review c2f9a2ccf672): served directly, only the layer's own
    # long-tail route is new; every agent tool declared since the fixture is named here and nowhere else.
    assert current.keys() - previous.keys() <= {'integrations.search', 'integrations.call', 'integrations.call_write'}
    declared = {spec['name'] for row in integrations.rows() for spec in row['tools'] if spec['engine'] is not None}
    assert declared - previous.keys() == {'whatsapp.delete', 'whatsapp.keep_chats', 'telegram.messages', 'telegram.send'}
    shape = lambda schema: {k: v for k, v in schema.items() if k != 'title'}  # the arguments model's own name only
    for name, tool in previous.items():
        before, now = shape(tool['parameters']), shape(current[name].parameters)
        # Every earlier call stays valid: each earlier argument unchanged, nothing newly required, and an argument
        # added later is optional (web.fetch and browse_read gained the outline mode, WEBOUTLINE 2026-12-09).
        assert {k: v for k, v in now.items() if k not in ('properties', 'required')} == \
               {k: v for k, v in before.items() if k not in ('properties', 'required')}, name
        assert {k: now['properties'][k] for k in before.get('properties', {})} == before.get('properties', {}), name
        assert set(now.get('required', [])) == set(before.get('required', [])), name
        # the only arguments added since are the outline mode of web.fetch and browse_read (WEBOUTLINE), each
        # optional (Codex test review a05a83aa3fef: an explicit list, not any optional argument)
        added = set(now.get('properties', {})) - set(before.get('properties', {}))
        assert added == ({'budget', 'go', 'mode'} if name in ('web.fetch', 'browse_read') else set()), (name, added)
        assert all('default' in now['properties'][k] for k in added), name
        # A description may be added where there was none (hosts.status had none), or extended, never rewritten.
        # A host search names its live tool count ("lists all 65"); a verb added since only changes that number.
        count = lambda text: re.sub(r'all \d+\)', 'all N)', text)
        assert count(current[name].description).startswith(count(tool['description'])), name
    now = current['task.create'].parameters
    assert now['properties']['parent'] == {'default': '', 'title': 'Parent', 'type': 'string'}
    assert 'parent' not in now.get('required', [])
    sent = []
    recording = build_server(mailbox_call=lambda method, body, context, **kwargs: sent.append((method, body, context)) or {})
    create = recording._tool_manager.get_tool('task.create').fn
    meta = types.SimpleNamespace(model_dump=lambda **kwargs: {'claude/sessionID': 'registry-test'})
    ctx = types.SimpleNamespace(request_context=types.SimpleNamespace(meta=meta))
    create(title='Tower drawings', ctx=ctx)
    create(title='Sections', ctx=ctx, parent='abc123')
    who = {'claude/sessionID': 'registry-test'}
    assert sent == [('task_create', {'title': 'Tower drawings'}, who), ('task_create', {'title': 'Sections', 'parent': 'abc123'}, who)]
    sent.clear()
    send = recording._tool_manager.get_tool('send').fn
    send(to='*', text='hello', ctx=ctx)
    send(to='*', text='hello', ctx=ctx, task='abc123')
    assert [body for method, body, _ in sent if method == 'send'] == [{'to': '*', 'text': 'hello'}, {'to': '*', 'text': 'hello', 'task': 'abc123'}]
    # Every earlier tool still reaches its own handler (Codex test review 2d9fbd0bd48f; replaces the old fn bytecode
    # equality, which D-076's one generated dispatcher per tool cannot keep): calling the served tool dispatches to
    # integrations.call under that same name, with the caller named from its MCP client info.
    routed = []
    import nodelang.integrations as layer
    # Every patch below is fixture-scoped (advisory 24): a failure while building a server, importing a hook or
    # reading a fixture still restores the real callables before the next test.
    monkeypatch.setattr(layer, 'call', lambda name, arguments=None, session='', **kw: routed.append((name, session, arguments)) or {})
    dummy = {'string': 'x', 'integer': 1, 'number': 1, 'boolean': False, 'array': [], 'object': {}}
    probe = types.SimpleNamespace(
        session=types.SimpleNamespace(client_params=types.SimpleNamespace(clientInfo=types.SimpleNamespace(name='Probe'))),
        request_context=types.SimpleNamespace(meta=types.SimpleNamespace(model_dump=lambda **kwargs: {'probe': 1})))
    mailbox = build_server(mailbox_call=lambda method, body, context, **kwargs: routed.append(('mailbox', method, body)) or {})
    served = {tool.name: tool for tool in mailbox._tool_manager.list_tools()}
    # Host tools and native hooks bound directly are run too (Codex test review a43d08594812): each must reach its
    # own broker, engine or hook with its own target, never answer by itself.
    from nodelang import native_host_tools as hosts, agent_declarations, native_agent_hooks
    reached = []
    for helper in HOST_HELPERS:
        monkeypatch.setattr(hosts, helper, (lambda h: lambda *a, **k: None if h == '_allow_effect' else
                                            reached.append((h, a, k)) or {'ok': True})(helper))
    monkeypatch.setattr(agent_declarations, 'reminder', lambda **kwargs: reached.append(('reminder', (), {})) or '')
    monkeypatch.setattr(native_agent_hooks, 'user_prompt_submit_context',
                        lambda **kwargs: reached.append(('prompt', (), {})) or {})

    expected_ops = json.loads((fixture.parent / 'host-tool-operations-0b5c1c3.json').read_text(encoding='utf-8'))['operations']

    distinct = _distinct

    def target(record):  # the host, engine or tool id a dispatch names
        args = record[1]
        first = args[0] if args else ''
        return first.get('id', '') if isinstance(first, dict) else str(first)
    for name in previous:
        fn = served[name].fn
        schema = served[name].parameters
        args = {k: dummy.get(schema['properties'][k].get('type'), 'x') for k in schema.get('required', [])}
        routed.clear()
        reached.clear()
        if name.startswith('native.hook_'):
            fn(ctx=probe)
            assert [r[0] for r in reached] == [{'native.hook_stop': 'reminder'}.get(name, 'prompt')], (name, reached)
        elif 'ctx' not in inspect.signature(fn).parameters:
            program = name.split('_', 1)[0]
            paired = {program + '_search', program + '_run'} <= served.keys()  # a host's search-and-run pair
            if paired and name.endswith('_search'):  # lists its own program's tools
                listed = fn()
                assert listed['program'] == program and listed['tools'], name
                continue
            if paired and name.endswith('_run'):  # runs one of its own program's tools through the broker
                first = served[program + '_search'].fn()['tools'][0]['tool']
                fn(tool=first)
                assert [target(r) for r in reached if r[0] == '_dispatch_broker'] == [first], (name, reached)
                continue
            fn(**distinct(schema))
            # the exact call build 0b5c1c3d's own code made for this tool, every argument set to its own value
            # (Codex test reviews 422b73502ebc, 1a2d03b08250): helper, every positional argument and keyword,
            # recorded from that revision, so a dropped path or an ignored view shows
            plain = lambda v: {'spec': v['id']} if isinstance(v, dict) and 'id' in v and 'engine' in v else (
                '<callable>' if callable(v) else v)
            # every call, not only the first (Codex test review dcb8f2ff20b7): a repeated or extra call shows
            calls = [{'helper': h, 'args': [plain(x) for x in a], 'kwargs': {k: plain(v) for k, v in sorted(kw.items())}}
                     for h, a, kw in reached]
            assert json.loads(json.dumps(calls, default=str)) == expected_ops[name], (name, reached)
        else:
            # required arguments only, then every argument with its own value (Codex test reviews 6b2e72fc1781,
            # 68b925e11eca): each call routes under its own name and caller, or to the Workshop mailbox under its
            # own method; the full call must deliver exactly the arguments given, none dropped or swapped
            fn(**args, ctx=probe)
            assert len(routed) == 1 and routed[0][:2] in ((name, 'agent:Probe'), ('mailbox', name.replace('.', '_'))), (name, routed)
            routed.clear()
            full = distinct(schema)
            fn(**full, ctx=probe)
            assert routed in ([(name, 'agent:Probe', full)], [('mailbox', name.replace('.', '_'), full)]), (name, routed)
    print('MAPPED existing agent tools: ' + str(len(previous)) + '; unmapped: 0')


# ---- what changed since build 0b5c1c3, by name: anything else that differs fails (advisory 21, 22, 23) -------------
ADDED_SINCE_RELEASE = {'integrations.search', 'integrations.call', 'integrations.call_write'}
OUTLINE_ARGUMENTS = {'mode': {'default': 'text', 'title': 'Mode', 'type': 'string'},
                     'budget': {'default': 0, 'title': 'Budget', 'type': 'integer'},
                     'go': {'default': '', 'title': 'Go', 'type': 'string'}}
NEW_DESCRIPTION_TAILS = {  # WEBOUTLINE 2026-12-09: the outline mode, appended to the release description
    'web.fetch': '\nmode="outline" gives a compact numbered view instead: main content first, navigation last, every '
                 'link with its address, within budget tokens (0 = the Web reader outline length setting). go="read '
                 '<n>" shows block n (as much as the budget holds) and the page on from it, "follow <n>" opens link n, '
                 '"find <text>" lists the matching block numbers.',
    'browse_read': '\nFor pages that need JavaScript: mode="outline" gives the same numbered view as web.fetch (budget '
                   'tokens, 0 = the Web reader setting; go="read <n>", "follow <n>", "find <text>").'}
NEW_DESCRIPTIONS = {'hosts.status': "Every host connector's live state.",  # it had none
                    'revit_search': 'Find Revit tools by words (empty lists all 65). Then call revit_run with its name '
                                    'and arguments.'}  # two Revit reads added since: 63 -> 65
NOW_READ_ONLY = {'social.whatsapp_messages', 'social.work_execute', 'whatsapp.asks', 'whatsapp.chats'}  # D-076 classes
NEW_DIRECT_ROUTES = {'integrations.search', 'integrations.call', 'integrations.call_write', 'release.status'}
NEW_REVIT_VERBS = {  # verb -> (the release verb it follows in the search, the release verb its trace is shaped like)
    'revit_list_double_tags': ('revit_list_dimensions', {
        'tool': 'revit_list_double_tags', 'title': 'Double tags', 'kind': 'read',
        'does': 'Elements tagged twice or more by one tag category in the same view, with the sheet that view is on.',
        'arguments': {'operation': {'type': 'text', 'default': 'revit.list_double_tags'},
                      'session': {'type': 'text', 'default': ''}}}),
    'revit_count_untagged_doors': ('revit_list_double_tags', {
        'tool': 'revit_count_untagged_doors', 'title': 'Untagged doors on sheets', 'kind': 'read',
        'does': 'For every floor plan on a sheet: doors in the view and those no door tag names.',
        'arguments': {'operation': {'type': 'text', 'default': 'revit.count_untagged_doors'},
                      'session': {'type': 'text', 'default': ''}}}),
}
CHANGED_REVIT_DOES = {'revit_list_dimensions': 'Every dimension, its view and sheet, and whether its value was overridden.'}


CALLBACK_PROBES = {  # what the real read/effect callbacks answer for each probe: returns, operation count, checks
    'read_probe': {'returned': {'ok': True, 'probe': 'read'}, 'operations': 1, 'checks': 0},
    'effect_probe': {'returned': {'ok': True, 'probe': 'effect', 'confirmed': True}, 'operations': 1, 'checks': 2},
    'effect_refused': {'returned': {'raises': 'HostToolRefused', 'message': 'probe refused probe-host'},
                       'operations': 0, 'checks': 1},
    'effect_revoked': {'returned': {'ok': True, 'probe': 'effect', 'confirmed': False, 'unconfirmed': (
        'Local permission changed. The command may have run; check the host. Do not run it again blindly.')},
        'operations': 1, 'checks': 2},
    'effect_oserror': {'returned': {'ok': False, 'confirmed': False, 'unconfirmed': (
        'probe-host did not answer. The command may have run; check the host. Do not run it again blindly.')},
        'operations': 1, 'checks': 2},
    'effect_held': {'returned': {'ok': False, 'status': 'Waiting for approval', 'approvalId': 'card-probe',
                                 'confirmed': False}, 'operations': 1, 'checks': 2},
    'effect_failed': {'returned': {'ok': False, 'error': 'probe engine failed', 'confirmed': True},
                      'operations': 1, 'checks': 2},
}
PROBE_STEPS = ['probe-read'] + ['_allow_effect', 'probe-effect', '_allow_effect'] + ['_allow_effect'] + [
    '_allow_effect', 'probe-effect', '_allow_effect'] * 4  # admitted, refused, revoked, oserror, held, failed


def _assert_callbacks(record, label):
    """A broker dispatch record: the full release specification fields and the actual callbacks' probes."""
    assert record[3]['read'] == ['run'] and record[3]['effect'] == ['host', 'run'], label
    assert {key: record[3][key] for key in CALLBACK_PROBES} == CALLBACK_PROBES, (label, record[3])


def _release():
    return json.loads(RELEASE.read_text(encoding='utf-8'))['release']


def _shaped_like(trace, release_verb, verb):
    """A new Revit read's expected trace: the release trace of its sibling read, renamed (same engine and params)."""
    op_from, op_to = 'revit.' + release_verb[len('revit_'):], 'revit.' + verb[len('revit_'):]
    return json.loads(json.dumps(trace).replace(release_verb, verb).replace(op_from, op_to))


def _expected_search(release_tools):
    """The release search list with only the named changes applied: one rewritten description, two verbs inserted."""
    tools = [dict(row, does=CHANGED_REVIT_DOES.get(row['tool'], row['does'])) for row in release_tools]
    for after, row in NEW_REVIT_VERBS.values():
        tools.insert(next(i for i, held in enumerate(tools) if held['tool'] == after) + 1, row)
    return tools


def test_the_served_catalogue_is_build_0b5c1c3s_with_only_the_named_changes():
    """Advisory 21-23: every release name, schema, annotation and direct-call route survives, checked against what
    build 0b5c1c3 served; additions, descriptions and annotations may differ only where named above."""
    from nodelang.native_agent_mcp import build_server
    release = _release()
    before = json.loads((FIXTURES / 'agent-tools-before-d076.json').read_text(encoding='utf-8'))['tools']
    # the 10ba9aac fixture the older court reads is exactly what 0b5c1c3 served (names, descriptions, schemas)
    assert before == {name: {'description': tool['description'], 'parameters': tool['parameters']}
                      for name, tool in release['tools'].items()}
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    now = _catalogue(server)
    assert now['tools'].keys() - release['tools'].keys() == ADDED_SINCE_RELEASE
    assert release['tools'].keys() <= now['tools'].keys(), sorted(release['tools'].keys() - now['tools'].keys())
    assert set(now['direct_host_tools']) - set(release['direct_host_tools']) == NEW_DIRECT_ROUTES
    assert set(release['direct_host_tools']) <= set(now['direct_host_tools'])
    shape = lambda schema: {k: v for k, v in schema.items() if k != 'title'}
    for name, was in release['tools'].items():
        tool = now['tools'][name]
        expected = dict(shape(was['parameters']))
        if name in NEW_DESCRIPTION_TAILS:
            expected['properties'] = {**expected['properties'], **OUTLINE_ARGUMENTS}
        assert shape(tool['parameters']) == expected, name
        description = NEW_DESCRIPTIONS.get(name, was['description'] + NEW_DESCRIPTION_TAILS.get(name, ''))
        assert tool['description'] == description, name
        annotations = dict(was['annotations'])
        if name in NOW_READ_ONLY:
            annotations.update(readOnlyHint=True, destructiveHint=False)
        if name in NEW_DESCRIPTIONS:
            annotations['title'] = NEW_DESCRIPTIONS[name]
        assert tool['annotations'] == annotations, name
    # the three outline arguments, exactly: a text mode defaulting to "text", an integer budget 0, a text go ""
    for name in ('web.fetch', 'browse_read'):
        props = now['tools'][name]['parameters']['properties']
        assert {key: props[key] for key in OUTLINE_ARGUMENTS} == OUTLINE_ARGUMENTS, name
        assert not set(OUTLINE_ARGUMENTS) & set(now['tools'][name]['parameters'].get('required', [])), name
    # each host search advertises its real catalogue length
    for program in ('revit', 'autocad'):
        advertised = int(re.search(r'all (\d+)\)', now['tools'][program + '_search']['description']).group(1))
        assert advertised == len(server._tool_manager.get_tool(program + '_search').fn()['tools']), program


def test_host_tools_replay_every_release_trace(monkeypatch):
    """Advisory 1-12: each hand-written host tool, folded verb and broker dispatch is invoked on its own and its full,
    unfiltered, ordered trace (every helper, permission check and callback probe) and public result must equal what
    build 0b5c1c3 did for the identical invocation."""
    from nodelang.native_agent_mcp import build_server
    from nodelang import native_host_tools as hosts
    release = _release()['host']
    real, (read, effect) = hosts._dispatch_broker, _real_callbacks(hosts)
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    served = {tool.name: tool for tool in server._tool_manager.list_tools()}
    now = _release_replay(hosts, served, monkeypatch, real, read, effect)
    # hand-written host tools: required-only, every argument, each optional argument changed alone (null, false/true,
    # zero/nondefault, empty/nondefault), an Approve-card hold, an engine failure, a host that does not answer, a
    # permission refused before the call and a permission lost after it
    assert now['direct'].keys() == release['direct'].keys()
    for name, cases in release['direct'].items():
        for case, expected in cases.items():
            assert now['direct'][name][case] == expected, (name, case, now['direct'][name][case])
    for name, cases in now['direct'].items():
        host = EFFECT_HOSTS.get(name)
        steps = [event[0] for event in cases['required']['events']]
        ops = [s for s in steps if s in OPERATIONS]
        assert len(ops) == 1, (name, steps)
        allow = ['_allow_effect', [host], {}]
        if host:  # allow(host), its one operation, allow(host); refused first = nothing ran; lost after = unconfirmed
            assert cases['required']['events'] == [allow, cases['required']['events'][1], allow], name
            assert cases['refused'] == {'events': [allow], 'result': {
                'raises': 'HostToolRefused', 'message': 'probe refused ' + host}}, name
            assert [e[0] for e in cases['oserror']['events']] == ['_allow_effect', ops[0], '_allow_effect'], name
            assert cases['oserror']['result'] == {'ok': False, 'confirmed': False, 'unconfirmed': (
                '%s did not answer. The command may have run; check the host. Do not run it again blindly.' % host)}
            assert cases['revoked']['result']['confirmed'] is False and cases['revoked']['result']['unconfirmed'] == (
                'Local permission changed. The command may have run; check the host. Do not run it again blindly.')
            assert cases['hold']['result'] == {'ok': False, 'status': 'Waiting for approval',
                                               'approvalId': 'card-' + ops[0], 'confirmed': False}, name
            assert cases['fail']['result'] == {'ok': False, 'error': 'engine failed in ' + ops[0], 'confirmed': True}
        else:  # a read never asks for permission and hands back exactly what its host answered
            assert '_allow_effect' not in steps, name
            assert cases['required']['result'] == {'ok': True, 'helper': ops[0], 'call': 1}, name
            assert cases['oserror']['result'] == {'raises': 'OSError', 'message': 'probe: %s did not answer' % ops[0]}
        # one changed argument per replay: a value other than the default reaches the host
        schema = served[name].parameters
        for case in cases:
            key, _, label = case.partition('=')
            if label and schema['properties'][key].get('default', object()) != dict(
                    _variants(schema['properties'][key]))[label]:
                assert cases[case]['events'] != cases['required']['events'], (name, case)
    csharp = now['direct']['revit_execute_csharp']['transaction=false']['events'][1]
    assert csharp[1][2] == {'code': 'v0-code', 'transaction_name': 'ArchHub', 'transaction': False}
    # folded hosts: the complete ordered search answer, then every verb on its own, omitted and explicit arguments
    for program, folded in release['folded'].items():
        for query, expected in folded['search'].items():
            got = now['folded'][program]['search'][query]
            assert got['events'] == [], (program, query)  # a search dispatches nothing and asks no permission
            if program == 'revit' and query == '':
                expected = {'events': [], 'result': dict(expected['result'],
                                                         tools=_expected_search(expected['result']['tools']))}
            assert got == expected, (program, query)
        runs = dict(folded['run'])
        if program == 'revit':
            runs.update({verb: _shaped_like(folded['run']['revit_list_dimensions'], 'revit_list_dimensions', verb)
                         for verb in NEW_REVIT_VERBS})
        assert list(now['folded'][program]['run']) == [row['tool'] for row in now['folded'][program]['search'][''][
            'result']['tools']]
        assert now['folded'][program]['run'] == runs, program
        for verb, cases in now['folded'][program]['run'].items():
            for case in ('omitted', 'explicit'):
                head = cases[case]['events'][0]
                assert [event[0] for event in cases[case]['events']] == ['_dispatch_broker'] + PROBE_STEPS, (verb, case)
                assert head[1][0]['spec'] == verb
                _assert_callbacks(head, (verb, case))
                assert cases[case]['result'] == {'ok': True, 'helper': '_dispatch_broker', 'call': 1}, (verb, case)
        for label, expected in folded['errors'].items():
            assert now['folded'][program]['errors'][label] == expected, (program, label)
            assert expected['events'] == [] and expected['result']['ok'] is False, label
    assert now['folded']['autocad']['errors']['autocad number given a bool'] == {'events': [], 'result': {
        'ok': False, 'error': "autocad_layer_create argument 'color' must be number."}}
    from nodelang.native_host_tools import _valid_argument_type
    assert not _valid_argument_type(True, 'integer') and _valid_argument_type(3, 'integer')
    # every broker specification: the release fields reach _run_engine(engine, params) under the one decision,
    # effects inside allow(effect_host) ... allow(effect_host)
    expected_dispatch = dict(release['dispatch'])
    expected_dispatch.update({verb: _shaped_like(release['dispatch']['revit_list_dimensions'], 'revit_list_dimensions',
                                                 verb) for verb in NEW_REVIT_VERBS})
    assert now['dispatch'].keys() == expected_dispatch.keys()
    for spec_id, cases in expected_dispatch.items():
        assert now['dispatch'][spec_id] == cases, (spec_id, now['dispatch'][spec_id])
    for spec in hosts.RESTORED_BROKERS:
        events = now['dispatch'][spec['id']]['defaults']['events']
        engine = [e for e in events if e[0] == '_run_engine']
        if spec['op'] == 'host.launch':
            continue  # no app named: refused before any engine (pinned by the release trace above)
        params = {**_jsonable(spec['params']), 'operation': spec['op'],
                  **({'_native_host_effect': True} if spec['op'] == 'revit.create_sheets' else {})}
        if spec['engine'] != 'office.read':  # office reads also carry the document name (pinned by the release trace)
            assert engine == [['_run_engine', [spec['engine'], params], {}]], (spec['id'], engine)
        if spec['kind'] == 'write' and spec.get('effect_host'):
            allow = ['_allow_effect', [spec['effect_host']], {}]
            assert events[1] == allow and events[-1] == allow and len(events) == 4, spec['id']
            assert now['dispatch'][spec['id']]['refused']['events'] == [events[0], allow], spec['id']
        else:
            assert '_allow_effect' not in [e[0] for e in events], spec['id']
    assert now['gated'] == release['gated'] and [e[0] for e in now['gated']['events']] == ['decide']
    # every broker served as its own tool: its full release specification and its actual callbacks, both calls
    assert now['brokers'] == release['brokers']
    by_id = {spec['id']: spec for spec in hosts.RESTORED_BROKERS}
    assert set(now['brokers']) == {i for i in served if i in by_id and hosts._program(by_id[i]) not in
                                   hosts.FOLDED_PROGRAMS} and 'rhino_bake_geometry' in now['brokers']
    for spec_id, cases in now['brokers'].items():
        for case, recorded in cases.items():
            assert [event[0] for event in recorded['events']] == ['_dispatch_broker'] + PROBE_STEPS, (spec_id, case)
            assert recorded['events'][0][1][0] == _jsonable(_spec_fields(by_id[spec_id])), (spec_id, case)
            _assert_callbacks(recorded['events'][0], (spec_id, case))
            assert recorded['result'] == {'ok': True, 'helper': '_dispatch_broker', 'call': 1}, (spec_id, case)
        assert cases['explicit']['events'][0][1][1] == _distinct(served[spec_id].parameters), spec_id
    # real dispatch with every argument its own value: a recognised launch is admitted under its host and reaches
    # its engine; refused first runs nothing, permission lost after is unconfirmed
    launch = now['dispatch']['host_launch']
    allow = ['_allow_effect', ['revit'], {}]
    assert [e[0] for e in launch['explicit']['events']] == ['decide', '_allow_effect', '_run_engine', '_allow_effect']
    assert launch['explicit']['events'][1] == allow and launch['explicit']['events'][3] == allow
    assert launch['explicit']['events'][2][1][0] == by_id['host_launch']['engine']
    assert launch['explicit']['events'][2][1][1]['app'] == 'revit'
    assert launch['explicit']['result'] == {'ok': True, 'helper': '_run_engine', 'call': 1, 'confirmed': True}
    assert launch['launch refused'] == {'events': launch['explicit']['events'][:2], 'result': {
        'raises': 'HostToolRefused', 'message': 'probe refused revit'}}
    assert launch['launch revoked']['result']['confirmed'] is False
    for spec in hosts.RESTORED_BROKERS:  # explicit arguments, grants included, reach the engine as given
        explicit = now['dispatch'][spec['id']]['explicit']['events']
        sent = explicit[0][2]
        engine = [e for e in explicit if e[0] == '_run_engine']
        assert len(engine) == 1, spec['id']
        for key, value in sent.items():
            if key != 'operation' and spec['engine'] != 'office.read':
                assert engine[0][1][1][key] == value, (spec['id'], key)
        assert engine[0][1][1]['operation'] == spec['op'], spec['id']


def _probe_ctx(client='Probe', session='probe-session'):
    """An MCP call context: client info named or missing, session metadata as the host sends it."""
    meta = types.SimpleNamespace(model_dump=lambda **kwargs: {'claude/sessionID': session})
    info = types.SimpleNamespace(client_params=types.SimpleNamespace(clientInfo=types.SimpleNamespace(name=client))
                                 if client else None)
    return types.SimpleNamespace(session=info, request_context=types.SimpleNamespace(meta=meta))


MAILBOX_REQUIRED = {  # tool -> (required arguments, the exact body the Workshop mailbox receives for them)
    'declare': ({'task': 'Tower', 'paths': ['p1'], 'status': 'working', 'request_id': 'REQ-1'},
                {'task': 'Tower', 'paths': ['p1'], 'status': 'working', 'request_id': 'REQ-1'}),
    'send': ({'to': '*', 'text': 'hello'}, {'to': '*', 'text': 'hello'}),
    'read': ({}, {'since': 0, 'declarations_after': '', 'include_archived': False}),
    'task.create': ({'title': 'Sheets'}, {'title': 'Sheets'}),
    'task.list': ({}, {}),
    'task.claim': ({'id': 't1'}, {'id': 't1'}),
    'task.release': ({'id': 't1'}, {'id': 't1'}),
    'task.complete': ({'id': 't1'}, {'id': 't1', 'result': ''}),
    'task.set_session': ({'id': 't1'}, {'id': 't1'}),
    'task.open': ({'id': 't1'}, {'id': 't1'}),
    'task.archive': ({'id': 't1'}, {'id': 't1'}),
}
HOOKS = ('native.hook_stop', 'native.hook_user_prompt_submit')


def _routing_server(monkeypatch, events, *, mailbox_answer=None, layer_answer=None):
    """A served tool set whose every boundary (mailbox, layer, hooks, host helpers) writes one ordered event list."""
    from nodelang.native_agent_mcp import build_server
    from nodelang import integrations, agent_declarations, native_agent_hooks, native_host_tools as hosts

    def mailbox(method, body, context, **kwargs):
        events.append(('mailbox', method, body, context, kwargs))
        return (mailbox_answer or (lambda m, b: {'ok': True, 'method': m, 'echo': b}))(method, body)
    server = build_server(mailbox_call=mailbox)
    server._mailbox_stop()  # no background poll: every mailbox call below comes from the tool itself

    def layer(name, arguments=None, session='', **kwargs):
        events.append(('layer', name, arguments, session, kwargs))
        return (layer_answer or (lambda n, a: {'ok': True, 'tool': n}))(name, arguments)
    monkeypatch.setattr(integrations, 'call', layer)
    monkeypatch.setattr(agent_declarations, 'reminder', lambda **kwargs: events.append(
        ('reminder', sorted(kwargs), kwargs['mailbox']())) or 'NOTICE-7')
    monkeypatch.setattr(native_agent_hooks, 'user_prompt_submit_context', lambda **kwargs: events.append(
        ('prompt', kwargs)) or {'hookSpecificOutput': {'additionalContext': 'PROMPT-9'}})
    for helper in HOST_HELPERS:
        monkeypatch.setattr(hosts, helper, (lambda h: lambda *a, **k: events.append(('host', h)) or {'ok': True})(helper))
    return server, {tool.name: tool for tool in server._tool_manager.list_tools()}


def test_every_context_tool_reaches_its_one_pinned_destination(monkeypatch):
    """Advisory 13-18: Workshop tools reach the mailbox under their own method with their exact required-only body,
    caller context and no transport keywords; every other context tool reaches the layer under its own name with
    exactly its arguments, the bound server and the named (or unnamed) caller; hooks call their helper with the
    caller's context. One ordered event list is checked after every invocation, and each public result is the
    destination's own answer."""
    events = []
    server, served = _routing_server(monkeypatch, events)
    previous = json.loads((FIXTURES / 'agent-tools-before-d076.json').read_text(encoding='utf-8'))['tools']
    who = {'claude/sessionID': 'probe-session'}
    context_tools = [name for name in previous if 'ctx' in inspect.signature(served[name].fn).parameters]
    assert set(MAILBOX_REQUIRED) | set(HOOKS) <= set(context_tools)
    for name in context_tools:
        if name in HOOKS:
            continue
        fn, schema = served[name].fn, served[name].parameters
        if name in MAILBOX_REQUIRED:
            given, body = MAILBOX_REQUIRED[name]
            method = name.replace('.', '_')
            events.clear()
            result = fn(**given, ctx=_probe_ctx())
            assert events == [('mailbox', method, body, who, {})], (name, events)
            expected = {'ok': True, 'method': method, 'echo': body}
            if name == 'read':
                expected['declaration_reminder'] = None  # checked below with real declarations
                result = dict(result, declaration_reminder=None)
            assert result == expected, name
            continue
        required = {key: value for key, value in _distinct(schema).items() if key in schema.get('required', [])}
        for client, session in (('Probe', 'agent:Probe'), (None, 'agent')):
            events.clear()
            result = fn(**required, ctx=_probe_ctx(client))
            assert len(events) == 1 and events[0][:4] == ('layer', name, required, session), (name, events)
            assert events[0][4].keys() == {'server'} and events[0][4]['server'] is server, name
            assert result == {'ok': True, 'tool': name}, name
    # native hooks: the exact helper call with this caller's context and pages, and the public answer from it
    key = tuple(who.items())
    server._mailbox_pages[key] = {'pending': [{'id': 'm1'}]}
    events.clear()
    assert served['native.hook_stop'].fn(ctx=_probe_ctx()) == {'systemMessage': 'NOTICE-7'}
    assert events == [('reminder', ['mailbox'], {'pending': [{'id': 'm1'}]})]
    events.clear()
    assert served['native.hook_user_prompt_submit'].fn(ctx=_probe_ctx()) == {
        'hookSpecificOutput': {'additionalContext': 'PROMPT-9'}}
    assert events == [('prompt', {'context': who})]
    from nodelang import agent_declarations
    monkeypatch.setattr(agent_declarations, 'reminder', lambda **kwargs: events.append(('reminder',)) or '')
    events.clear()
    assert served['native.hook_stop'].fn(ctx=_probe_ctx()) == {} and events == [('reminder',)]


def test_workshop_and_layer_answers_are_the_public_result(monkeypatch):
    """Advisory 18: read's declaration reminder for a current, an unassigned and a missing declaration, method-specific
    answers, and a downstream error propagating unchanged from the mailbox and from the layer."""
    events = []
    answers = {'read': lambda body: {'sender_key': 'me', 'declarations': [{'session': 'me', 'request_id': 'REQ-4'}]}}
    _server, served = _routing_server(monkeypatch, events, mailbox_answer=lambda m, b: answers.get(m, lambda body: {
        'ok': True, 'answer-of': m})(b))
    reminder = 'Declare your current task, founder request id and exact paths with declare().'
    who = {'claude/sessionID': 'probe-session'}
    body = {'since': 0, 'declarations_after': '', 'include_archived': False}
    for declarations, expected_reminder in (([{'session': 'me', 'request_id': 'REQ-4'}], ''),
                                            ([{'session': 'me', 'request_id': 'unassigned'}], reminder),
                                            ([{'session': 'other', 'request_id': 'REQ-4'}], reminder),
                                            ([], reminder)):
        answers['read'] = lambda body, rows=declarations: {'sender_key': 'me', 'declarations': rows, 'next_since': 3}
        events.clear()
        assert served['read'].fn(ctx=_probe_ctx()) == {
            'sender_key': 'me', 'declarations': declarations, 'next_since': 3,
            'declaration_reminder': expected_reminder}, declarations
        assert events == [('mailbox', 'read', body, who, {})], (declarations, events)
    events.clear()
    assert served['task.claim'].fn(id='t9', ctx=_probe_ctx()) == {'ok': True, 'answer-of': 'task_claim'}
    assert events == [('mailbox', 'task_claim', {'id': 't9'}, who, {})]
    failure = RuntimeError('Workshop store unavailable')

    def broken(body):
        raise failure
    answers['task_complete'] = broken
    with pytest.raises(RuntimeError) as raised:
        served['task.complete'].fn(id='t9', ctx=_probe_ctx())
    assert raised.value is failure
    refused = ValueError('No ArchHub integration tool named x')
    _server, served = _routing_server(monkeypatch, events, layer_answer=lambda n, a: (_ for _ in ()).throw(refused))
    with pytest.raises(ValueError) as raised:
        served['file.read'].fn(path='p', ctx=_probe_ctx())
    assert raised.value is refused


def test_the_layer_call_selects_admits_and_injects_for_real(monkeypatch):
    """Advisory 19: integrations.call stays real; spies sit at the admission and engine boundaries only."""
    from nodelang import integrations
    from nodelang.native_agent_mcp import build_server
    events = []
    verdict = {}
    monkeypatch.setattr(integrations, 'admit', lambda name, data, session='', cwd='': events.append(
        ('admit', name, dict(data), session)) or verdict.get('held'))

    def probe_send(to, note='n0', session='', server=None):  # the declared engine itself; the real resolver finds it
        events.append(('engine', 'court.probe_send', {'to': to, 'note': note, 'session': session}, server))
        return {'ok': True, 'ran': 'court.probe_send'}
    server = build_server(mailbox_call=lambda *args, **kwargs: {})  # served before any spy or probe declaration
    integrations.declare(integrations.integration('court-probe', 'Court probe', 'capability', 'tests', tools=[
        integrations.tool('court.probe_send', 'write', 'send-others', probe_send, 'probe',
                          {'to': ('text', integrations.REQUIRED), 'note': ('text', 'n0')})]))
    try:
        # a read: the real resolver must pick the owner function build 0b5c1c3 called (pinned from its fixture, not
        # from today's spec); the spy sits on that function, beneath the resolver, and sees the exact invocation
        from nodelang import agent_parity_tools
        pinned = _release()['engines']['file.read']
        owner = integrations._owners()[pinned['owner']]
        assert owner is agent_parity_tools
        with pytest.MonkeyPatch.context() as local:
            marker = lambda *args, **kwargs: None
            local.setattr(owner, pinned['function'], marker)
            assert integrations.engine(integrations.find('file.read')[1]) is marker  # the resolved callable
        reached = _engine_invocation(server._tool_manager.get_tool('file.read').fn, owner, pinned['function'],
                                     _probe_ctx())
        assert reached == pinned, reached
        assert pinned['calls'] == [{'path': 'p', 'offset': 0, 'limit': 2000, 'session': 'agent:Probe'}]
        assert pinned['result'] == {'ok': True, 'reached': 'file_read'}
        # optional values the caller sets override the defaults, exactly as build 0b5c1c3 forwarded them
        changed = _release()['engines']['file.read offset=5 limit=7']
        assert _engine_invocation(server._tool_manager.get_tool('file.read').fn, owner, pinned['function'],
                                  _probe_ctx(), offset=5, limit=7) == changed
        assert changed['calls'] == [{'path': 'p', 'offset': 5, 'limit': 7, 'session': 'agent:Probe'}]
        assert events == []  # a read is never admitted by the layer
        # an approval-class tool the engine does not admit itself: admitted first, then the engine
        events.clear()
        assert integrations.call('court.probe_send', {'to': 'x'}, 'agent:Probe', server=server) == {
            'ok': True, 'ran': 'court.probe_send'}
        assert events == [('admit', 'court.probe_send', {'to': 'x'}, 'agent:Probe'),
                          ('engine', 'court.probe_send', {'to': 'x', 'note': 'n0', 'session': 'agent:Probe'}, server)]
        events.clear()
        assert integrations.call('court.probe_send', {'to': 'x', 'note': 'n9'}, 'agent:Probe', server=server) == {
            'ok': True, 'ran': 'court.probe_send'}
        assert events == [('admit', 'court.probe_send', {'to': 'x', 'note': 'n9'}, 'agent:Probe'),
                          ('engine', 'court.probe_send', {'to': 'x', 'note': 'n9', 'session': 'agent:Probe'}, server)]
        events.clear()
        verdict['held'] = {'ok': False, 'status': 'Waiting for approval', 'approvalId': 'card-7'}
        assert integrations.call('court.probe_send', {'to': 'x'}, 'agent:Probe', server=server) == verdict['held']
        assert events == [('admit', 'court.probe_send', {'to': 'x'}, 'agent:Probe')]
        events.clear()
        monkeypatch.setattr(integrations, 'admit', lambda *a, **k: events.append(('admit',)) or (_ for _ in ()).throw(
            PermissionError('Refused: probe')))
        with pytest.raises(PermissionError, match='Refused: probe'):
            integrations.call('court.probe_send', {'to': 'x'}, 'agent:Probe', server=server)
        assert events == [('admit',)]
        for arguments, message in (({}, 'Missing arguments for court.probe_send: to'),
                                   ({'to': 'x', 'cc': 'y'}, 'Unknown arguments for court.probe_send: cc')):
            events.clear()
            with pytest.raises(ValueError, match=message):
                integrations.call('court.probe_send', arguments, 'agent:Probe', server=server)
            assert events == []
        with pytest.raises(ValueError, match='No ArchHub integration tool'):
            integrations.call('court.no_such_tool', {}, 'agent:Probe')
    finally:
        integrations.withdraw('court-probe')
    assert integrations.find('court.probe_send', derive=False) == (None, None)


def test_representative_tools_through_the_tool_manager(monkeypatch):
    """Advisory 20: through MCP validation and defaults, not .fn: direct host, folded host, mailbox, layer and hook."""
    from mcp.server.fastmcp import Context
    from mcp.server.fastmcp.exceptions import ToolError
    from mcp.shared.context import RequestContext
    from mcp.types import RequestParams
    events = []
    server, _served = _routing_server(monkeypatch, events)
    client = types.SimpleNamespace(client_params=types.SimpleNamespace(clientInfo=types.SimpleNamespace(name='Probe')))
    ctx = Context(request_context=RequestContext(request_id=1, meta=RequestParams.Meta(**{
        'claude/sessionID': 'probe-session'}), session=client, lifespan_context={}), fastmcp=server)
    call = lambda name, arguments: asyncio.run(server._tool_manager.call_tool(name, arguments, context=ctx))
    who = {'claude/sessionID': 'probe-session'}
    cases = [
        ('revit_info', {}, [('host', '_broker')], {'ok': True}),
        ('revit_run', {'tool': 'revit_list_rooms'}, [('host', '_dispatch_broker')], {'ok': True}),
        ('task.complete', {'id': 't1'}, [('mailbox', 'task_complete', {'id': 't1', 'result': ''}, who, {})],
         {'ok': True, 'method': 'task_complete', 'echo': {'id': 't1', 'result': ''}}),
        ('file.read', {'path': 'p'}, None, {'ok': True, 'tool': 'file.read'}),
        ('native.hook_stop', {}, [('reminder', ['mailbox'], {})], {'systemMessage': 'NOTICE-7'}),
    ]
    for name, arguments, expected_events, expected in cases:
        events.clear()
        assert call(name, arguments) == expected, name
        if expected_events is not None:
            assert events == expected_events, (name, events)
    # the layer gets MCP's defaults filled in, the caller's name and the bound server
    events.clear()
    call('file.read', {'path': 'p'})
    assert events == [('layer', 'file.read', {'path': 'p', 'offset': 0, 'limit': 2000}, 'agent:Probe', {'server': server})]
    for name, arguments in (('revit_info', {'port': 'x'}), ('revit_info', {'bogus': 1}), ('revit_run', {}),
                            ('task.complete', {}), ('task.complete', {'id': 't1', 'extra': 1}),
                            ('file.read', {'path': 5}), ('native.hook_stop', {'x': 1})):
        events.clear()
        with pytest.raises(ToolError):
            call(name, arguments)
        assert events == [], (name, arguments, events)


def test_host_stubs_are_restored_when_setup_fails():
    """Advisory 24: the patches are fixture-scoped; a setup that fails part way still restores every real callable."""
    from nodelang import native_host_tools as hosts, hook_decision
    before = {helper: getattr(hosts, helper) for helper in HOST_HELPERS}
    decide = hook_decision.decide

    def failing_setup():  # patches applied, then the setup breaks before any test body runs
        with pytest.MonkeyPatch.context() as mp:
            _HostProbe(hosts, mp)
            mp.setattr(hook_decision, 'decide', lambda *a: {'verdict': 'allow'})
            assert all(getattr(hosts, helper) is not before[helper] for helper in HOST_HELPERS)
            raise RuntimeError('forced setup failure')
    with pytest.raises(RuntimeError, match='forced setup failure'):
        failing_setup()
    assert {helper: getattr(hosts, helper) for helper in HOST_HELPERS} == before
    assert hook_decision.decide is decide


def test_read_only_refuses_hidden_calls_and_write_dispatch_keeps_permission(monkeypatch):
    from nodelang.native_agent_mcp import build_server
    from nodelang import native_host_tools
    from mcp.server.fastmcp.exceptions import ToolError
    import pytest
    calls = []
    monkeypatch.setattr(native_host_tools, '_broker', lambda *args, **kwargs: calls.append(args))
    readonly = build_server(mailbox_call=lambda *args, **kwargs: {}, read_only=True)
    with pytest.raises(ToolError, match='Unknown tool'):
        asyncio.run(readonly.call_tool('revit_execute_csharp', {'code': 'result=1;'}))
    full = build_server(mailbox_call=lambda *args, **kwargs: {})
    with pytest.raises(ToolError, match='permission is disabled'):
        asyncio.run(full.call_tool('revit_execute_csharp', {'code': 'result=1;'}))
    assert not calls
    monkeypatch.setenv('ARCHHUB_CONNECTOR_TOOLS', 'library.')
    scoped = build_server(mailbox_call=lambda *args, **kwargs: {})
    assert {tool.name for tool in scoped._tool_manager.list_tools()} == {'library.search'}
    with pytest.raises(ToolError, match='Unknown tool'):
        asyncio.run(scoped.call_tool('revit_open_document', {'path': 'synthetic.rvt'}))


def test_served_registry_is_the_same_owner(tmp_path):
    from nodelang.nograph_server import NoGraphServer
    from nodelang.command_registry import payload
    import urllib.request
    server = NoGraphServer(tmp_path / 'server')
    try:
        import threading
        server.thread = threading.Thread(target=server.httpd.serve_forever, daemon=True)
        server.thread.start()
        request = urllib.request.Request(server.public_url + '/api/commands', headers={
            'X-ArchHub-Session': server.browser_session_token, 'X-ArchHub-CSRF': server.browser_csrf_token})
        with urllib.request.urlopen(request, timeout=10) as response:
            assert json.load(response) == payload()
    finally:
        server.close()


def test_agent_host_effect_stops_at_existing_approve_card(monkeypatch):
    from nodelang.native_agent_mcp import build_server
    from nodelang import native_host_tools
    calls = []
    monkeypatch.setattr(native_host_tools, '_allow_effect', lambda host: None)
    monkeypatch.setattr(native_host_tools, '_broker', lambda *args, **kwargs: calls.append(args) or {'ok': True})
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    answer = asyncio.run(server.call_tool('revit_open_document', {'path': 'synthetic.rvt'}))
    value = answer[1] if isinstance(answer, tuple) else json.loads(answer[0].text)
    assert value['approvalId']
    assert value['status'] == 'Waiting for approval'
    assert not calls
    from founder_decision import ask_apply
    from nodelang.hook_decision import ask_reviews
    import pytest
    from mcp.server.fastmcp.exceptions import ToolError
    before = [row['id'] for row in ask_reviews()]
    with pytest.raises(ToolError, match='Extra inputs are not permitted'):
        asyncio.run(server.call_tool('revit_open_document', {'path': 'synthetic.rvt', 'invented': True}))
    assert [row['id'] for row in ask_reviews()] == before and not calls
    card = next(row for row in ask_reviews() if row['id'] == value['approvalId'])
    approved = ask_apply(card['id'], card['input_digest'], 'approve', decided_by='isolated test')
    assert approved['status'] == 'approved'
    assert len(calls) == 1 and calls[0][:2] == ('revit', '/open')
    assert calls[0][2]['path'] == 'synthetic.rvt'
    again = ask_apply(card['id'], card['input_digest'], 'approve', decided_by='isolated test')
    assert again['status'] == 'approved' and len(calls) == 1


@pytest.mark.parametrize("pattern", ["revit", "Revit*", "revit_open_document"])
def test_a_host_command_he_set_to_allowed_runs_with_no_card(monkeypatch, pattern):
    """Founder 2026-12-01 ("you are blocking us"): Settings > Hooks Allowed for Revit, or for the command, is his
    decision: the command runs at once and no Approve card is made, even with the host_effects switch unset."""
    from nodelang import native_host_tools
    from nodelang.native_agent_mcp import build_server
    from founder_decision import CAPABILITY
    from nodelang.hook_decision import ask_reviews, write_permissions
    calls = []
    monkeypatch.setattr(native_host_tools, '_broker', lambda *args, **kwargs: calls.append(args) or {'ok': True})
    write_permissions({'tools': {pattern: 'Allowed'}}, capability=CAPABILITY)
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    answer = asyncio.run(server.call_tool('revit_open_document', {'path': 'synthetic.rvt'}))
    value = answer[1] if isinstance(answer, tuple) else json.loads(answer[0].text)
    assert not value.get('approvalId') and len(calls) == 1 and calls[0][:2] == ('revit', '/open'), value
    assert ask_reviews() == []
    write_permissions({'tools': {pattern: 'Allowed', 'revit_open*': 'Off'}}, capability=CAPABILITY)  # Off still wins over Allowed: it never runs
    from mcp.server.fastmcp.exceptions import ToolError
    try:
        asyncio.run(server.call_tool('revit_open_document', {'path': 'synthetic.rvt'}))
    except ToolError:
        pass  # refused at the program switch: a card is not even made
    assert len(calls) == 1


def _allowed_native_call(monkeypatch, program, tool, arguments):
    """An Allowed native command through the tool manager: (answer, the broker/engine calls, the effect-check marks)."""
    from nodelang import native_host_tools
    from nodelang.native_agent_mcp import build_server
    import founder_decision
    from nodelang.hook_decision import EFFECT_CHECK, write_permissions
    calls, marks = [], []
    record = lambda *args, **kwargs: calls.append(args) or marks.append(EFFECT_CHECK.get(False)) or {'ok': True}
    monkeypatch.setattr(native_host_tools, '_broker', record)
    monkeypatch.setattr(native_host_tools, '_engine', record)
    write_permissions({'tools': {program: 'Allowed'}}, capability=founder_decision.CAPABILITY)
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    answer = asyncio.run(server.call_tool(tool, arguments))
    return (answer[1] if isinstance(answer, tuple) else json.loads(answer[0].text)), calls, marks


@pytest.mark.parametrize("program, tool, argument", [
    ("revit", "revit_execute_csharp", "code"), ("acad", "acad_execute_csharp", "code"),
    ("max", "max_execute_maxscript", "script"), ("rhino", "rhino_execute_python", "code"),
    ("blender", "blender_execute_python", "code"),
])
@pytest.mark.parametrize("code", [
    "items.Remove(item);", "Application.Current.Dispatcher.Invoke(work);", "form.Close();", "lookup.Remove(key);",
    "ids.Remove(id);", 'cache.Remove("wall");', "dialog.Close();", 'rt.setUserProp(rt.selection[0], "Save", "yes")',
], ids=["list-remove", "dispatcher-invoke", "form-close", "dict-remove", "ids-remove", "cache-remove", "dialog-close",
        "max-user-prop"])
def test_ordinary_collection_and_window_calls_never_card_on_any_host(monkeypatch, program, tool, argument, code):
    """Coordinator e81cf (no card flood): list.Remove, Dispatcher.Invoke, a form's Close and dict.Remove run with no
    card and no effect-check mark on every host he Allowed."""
    value, calls, marks = _allowed_native_call(monkeypatch, program, tool, {argument: code})
    assert not value.get('approvalId') and len(calls) == 1 and marks == [False], (value, marks)


def test_a_program_ask_beats_an_allowed_native_command(monkeypatch):
    """Codex B8 review 3: the strictest of his rules for the command and its program decides; revit Ask beats an
    Allowed revit_execute_csharp, so it waits on the card."""
    from nodelang import native_host_tools
    from nodelang.native_agent_mcp import build_server
    import founder_decision
    from nodelang.hook_decision import write_permissions
    calls = []
    monkeypatch.setattr(native_host_tools, '_broker', lambda *args, **kwargs: calls.append(args) or {'ok': True})
    write_permissions({'tools': {'revit_execute_csharp': 'Allowed', 'revit': 'Ask'}},
                      capability=founder_decision.CAPABILITY)
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    from mcp.server.fastmcp.exceptions import ToolError
    try:  # held on the card, or refused by the unset program switch on that card path: never run
        answer = asyncio.run(server.call_tool('revit_execute_csharp', {'code': 'p.Set(3);'}))
        value = answer[1] if isinstance(answer, tuple) else json.loads(answer[0].text)
        assert value.get('approvalId'), value
    except ToolError as refused:
        assert 'host effect permission' in str(refused), refused
    assert calls == []


@pytest.mark.parametrize("script, carded", [
    ("$.wirecolor = red", False),
    ("resetMaxFile #noPrompt", True),
    ('saveMaxFile @"C:\\scene.max"', True),
    ("delete $", True),
], ids=["edit", "reset", "save", "delete"])
def test_an_allowed_native_max_command_that_resets_saves_or_deletes_goes_to_the_card(monkeypatch, script, carded):
    """Route 3 of the one risky decision (Codex B8 P1) on a program without an effect check: an Allowed native command
    runs plain edits at once; a scene reset, save or delete waits on the Approve card and reaches no engine."""
    value, calls, _marks = _allowed_native_call(monkeypatch, 'max', 'max_execute_maxscript', {'script': script})
    if carded:
        assert value.get('approvalId') and value.get('status') == 'Waiting for approval' and calls == [], value
    else:
        assert not value.get('approvalId') and len(calls) == 1, value


@pytest.mark.parametrize("code, marked", [
    ('var w = Doc.GetElement(new ElementId(7)); w.LookupParameter("Mark").Set("A1");', False),
    ("Doc.Delete(new ElementId(7));", True),
    ("Doc.SynchronizeWithCentral(new TransactWithCentralOptions(), new SynchronizeWithCentralOptions());", True),
    ('typeof(Document).GetMethod("De" + "lete").Invoke(Doc, new object[] { id });', True),
], ids=["edit", "delete", "sync", "reflection"])
def test_an_allowed_revit_command_that_deletes_or_syncs_goes_to_the_card(monkeypatch, code, marked):
    """Effects review 853be2354b30 #3 (design owner: remove, fail closed): the program-wide Revit route is removed;
    an Allowed delete, sync or reflected delete waits on the Approve card and reaches no engine, as on every program.
    A plain edit runs at once, unmarked."""
    value, calls, marks = _allowed_native_call(monkeypatch, 'revit', 'revit_execute_csharp', {'code': code})
    if marked:
        assert value.get('approvalId') and value.get('status') == 'Waiting for approval' and calls == [], value
    else:
        assert not value.get('approvalId') and len(calls) == 1 and marks == [False], (value, marks)


_HELD = {'status': 'held', 'held': 'risky-action', 'deleted_count': 3, 'rolled_back': True, 'attempted': [],
         'categories': [{'name': 'Walls', 'count': 2}, {'name': 'Doors', 'count': 1}], 'code_sha256': 'c0de',
         'document': {'path': 'C:/fixture/a.rvt', 'title': 'A', 'version': 'v1'}}
_RECEIPT = {'code_sha256': 'c0de', 'document': _HELD['document'], 'deleted_count': 3, 'attempted': [], 'targets': [], 'bound': {}}


def _receipt_sent(body):
    """The receipt a bridge would honour from this body: ArchHub's text whose MAC verifies, else None."""
    from nodelang.host_brokers import receipt_mac
    text, mac = body.get('effects_receipt'), body.get('effects_receipt_mac')
    if text is None:
        return None
    assert isinstance(text, str) and mac == receipt_mac(text), body  # sent as ArchHub's signed text, never an object
    return json.loads(text)


def test_a_receipt_the_caller_put_in_the_body_never_reaches_the_bridge(monkeypatch):
    """Codex effects judge c5b633f161a4: with no card claimed, a caller-made receipt (and MAC) is dropped, so the
    bridge judges the run as usual and holds it."""
    from nodelang import host_brokers
    sent = _revit_wire(monkeypatch, lambda body: dict(_HELD))
    crafted = {'code': 'Doc.Delete(ids);', 'effects_receipt': {**_RECEIPT, 'approval_id': 'made-up'},
               'effects_receipt_mac': '00' * 32}
    answer = host_brokers.broker_call('revit', '/exec', crafted)
    assert answer['status'] == 'held'
    assert sent == [{'code': 'Doc.Delete(ids);'}]


def _revit_wire(monkeypatch, answer):
    """The real broker_call over a fake wire: every body the Revit bridge receives, and its answer."""
    from nodelang import host_brokers, clean_revit_adapter
    sent = []
    monkeypatch.setattr(host_brokers, 'broker_sessions',
                        lambda service, include_document=False: [{'port': 48884, 'pid': 1, 'service': 'revit-mcp'}])

    def wire(port, route, body=None, timeout=None):
        if route == '/exec-binding':
            return {}  # the card's read of which model is open; it runs no script
        sent.append(dict(body or {}))
        return answer(body or {})
    monkeypatch.setattr(clean_revit_adapter, '_call', wire)
    return sent


@pytest.mark.parametrize("pattern", ["revit", "revit_execute_csharp"])
def test_allowed_revit_csharp_that_deletes_becomes_one_card_with_counts_and_approve_sends_its_receipt(monkeypatch, pattern):
    """B11: the bridge judges every run (on by default); a held run is ONE card with its counts, and Approve re-runs
    the same script once with the receipt of exactly what was approved."""
    from nodelang.native_agent_mcp import build_server
    from nodelang.hook_decision import ask_reviews, write_permissions
    from founder_decision import CAPABILITY, ask_apply
    sent = _revit_wire(monkeypatch, lambda body: {'status': 'ok', 'result': 1}
                       if body.get('effects_receipt') else dict(_HELD))
    write_permissions({'tools': {pattern: 'Allowed'}}, capability=CAPABILITY)
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    # A read-only script (bd8a65b29: every other Revit script cards before dispatch; effects review
    # 853be2354b30); the bridge still judges what the script did.
    answer = asyncio.run(server.call_tool('revit_execute_csharp', {'code': 'result = Doc.Title;'}))
    value = answer[1] if isinstance(answer, tuple) else json.loads(answer[0].text)
    assert value['status'] == 'Waiting for approval' and value['approvalId'] and value['confirmed'] is False, value
    assert value['deleted_count'] == 3 and value['categories'] == _HELD['categories']
    cards = ask_reviews()
    assert [card['id'] for card in cards] == [value['approvalId']]
    assert 'delete 3 elements (Walls 2, Doors 1)' in cards[0]['summary']
    assert len(sent) == 1 and 'effects_receipt' not in sent[0] and 'hold_effects' not in sent[0]
    ask_apply(cards[0]['id'], cards[0]['input_digest'], 'approve', decided_by='isolated test')
    assert len(sent) == 2 and sent[1]['code'] == 'result = Doc.Title;'
    assert _receipt_sent(sent[1]) == {**_RECEIPT, 'approval_id': cards[0]['id'], 'attempt': 'revit_execute_csharp'}
    assert len(ask_reviews()) == 1  # the release made no second card


def test_an_approved_revit_run_beyond_its_receipt_is_a_new_card(monkeypatch):
    from nodelang.native_agent_mcp import build_server
    from nodelang.hook_decision import ask_reviews, write_permissions
    from founder_decision import CAPABILITY, ask_apply
    _revit_wire(monkeypatch, lambda body: dict(_HELD, deleted_count=5) if body.get('effects_receipt') else dict(_HELD))
    write_permissions({'tools': {'revit': 'Allowed'}}, capability=CAPABILITY)
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    asyncio.run(server.call_tool('revit_execute_csharp', {'code': 'result = Doc.Title;'}))
    first = ask_reviews()[0]
    ask_apply(first['id'], first['input_digest'], 'approve', decided_by='isolated test')
    pending = [card for card in ask_reviews() if card.get('status') == 'pending']
    assert len(pending) == 1 and pending[0]['id'] != first['id'] and 'delete 5 elements' in pending[0]['summary']


def test_allowed_revit_plain_edit_commits_with_no_card(monkeypatch):
    from nodelang.native_agent_mcp import build_server
    from nodelang.hook_decision import ask_reviews, write_permissions
    from founder_decision import CAPABILITY
    sent = _revit_wire(monkeypatch, lambda body: {'status': 'ok', 'result': 1})
    write_permissions({'tools': {'revit': 'Allowed'}}, capability=CAPABILITY)
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    answer = asyncio.run(server.call_tool('revit_execute_csharp', {'code': 'w.Name = "A";'}))
    value = answer[1] if isinstance(answer, tuple) else json.loads(answer[0].text)
    assert value['ok'] is True and value['confirmed'] is True and not value.get('approvalId'), value
    assert len(sent) == 1 and ask_reviews() == []


def _max_wire(monkeypatch, answer):
    from nodelang import host_brokers
    sent = []
    monkeypatch.setattr(host_brokers, '_max_endpoint', lambda timeout=1.5: 'http://max.fixture')
    monkeypatch.setattr(host_brokers, '_bridge_call', lambda url, body=None, timeout=20.0: sent.append(dict(body or {})) or answer(body or {}))
    return sent


@pytest.mark.parametrize("tool,argument", [("max_execute_python", "code"), ("max_execute_maxscript", "script")])
def test_allowed_max_run_that_saves_becomes_one_card_and_approve_sends_its_receipt(monkeypatch, tool, argument):
    from nodelang.native_agent_mcp import build_server
    from nodelang.hook_decision import ask_reviews, write_permissions
    from founder_decision import CAPABILITY, ask_apply
    held = {'status': 'held', 'held': 'risky-action', 'deleted_count': 0, 'categories': [],
            'attempted': ['saveMaxFile'], 'not_stopped': [], 'rolled_back': True, 'code_sha256': 'm4x'}
    sent = _max_wire(monkeypatch, lambda body: {'status': 'ok', 'result': None} if body.get('effects_receipt') else held)
    write_permissions({'tools': {'max': 'Allowed'}}, capability=CAPABILITY)
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    # Text with no risky word (B8 cards Max save/reset/delete words up front); the bridge still judges what it did.
    answer = asyncio.run(server.call_tool(tool, {argument: 'helper(rt)'}))
    value = answer[1] if isinstance(answer, tuple) else json.loads(answer[0].text)
    assert value['status'] == 'Waiting for approval' and value['attempted'] == ['saveMaxFile'], value
    cards = ask_reviews()
    assert len(cards) == 1 and 'saveMaxFile' in cards[0]['summary']
    ask_apply(cards[0]['id'], cards[0]['input_digest'], 'approve', decided_by='isolated test')
    assert [_receipt_sent(c) for c in sent] == [None, {'code_sha256': 'm4x', 'document': {}, 'deleted_count': 0,
                                                               'attempted': ['saveMaxFile'], 'targets': [], 'bound': {},
                                                               'approval_id': cards[0]['id'], 'attempt': tool}]
    assert len(ask_reviews()) == 1


def test_a_max_save_that_already_happened_is_reported_and_never_carded(monkeypatch):
    """Max cannot stop a MAXScript save: it is reported as done, and no Approve could re-run it."""
    from nodelang.native_agent_mcp import build_server
    from nodelang.hook_decision import ask_reviews, write_permissions
    from founder_decision import CAPABILITY
    held = {'status': 'held', 'held': 'risky-action', 'deleted_count': 0, 'categories': [], 'attempted': [],
            'not_stopped': ['save'], 'rolled_back': True, 'code_sha256': 'm4x'}
    sent = _max_wire(monkeypatch, lambda body: held)
    write_permissions({'tools': {'max': 'Allowed'}}, capability=CAPABILITY)
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    # A save hidden from the words check (a helper the script calls): Max reports it done; it is never carded.
    answer = asyncio.run(server.call_tool('max_execute_maxscript', {'script': 'helper()'}))
    value = answer[1] if isinstance(answer, tuple) else json.loads(answer[0].text)
    assert value['status'] == 'Not stopped' and not value.get('approvalId') and 'cannot stop' in value['summary']
    assert ask_reviews() == [] and len(sent) == 1


@pytest.mark.parametrize("host,noun", [("Rhino", "model"), ("AutoCAD", "drawing"), ("3ds Max", "scene"),
                                       ("Revit", "model")])
def test_a_not_stopped_summary_names_the_real_host(host, noun):
    """B15 found: every not-stopped answer said "3ds Max cannot stop", whatever program answered."""
    from nodelang.native_host_tools import effect_summary
    said = effect_summary({'held': 'risky-action', 'host': host, 'not_stopped': ['save'], 'rolled_back': True})
    assert '%s cannot stop' % host in said and 'The %s was rolled back' % noun in said, said
    assert ('3ds Max' in said) == (host == '3ds Max'), said


@pytest.mark.parametrize("held,left", [
    ({'host': 'AutoCAD', 'deleted_count': 1, 'other_documents': ['B.dwg'], 'rolled_back': False}, 'B.dwg'),
    ({'host': 'Revit', 'deleted_count': 1, 'not_undone': ['Opened'], 'rolled_back': True}, 'Opened'),
], ids=["autocad-other-drawing", "revit-model-with-no-group"])
def test_a_change_that_could_not_be_undone_is_never_reported_as_nothing_changed(held, left):
    """B15 found: an erase in another AutoCAD drawing that could not be undone was summarised as "nothing was
    changed". The summary names what was left changed instead."""
    from nodelang.native_host_tools import effect_summary
    said = effect_summary({'held': 'risky-action', **held})
    assert 'nothing was changed' not in said and left in said and 'could not be undone' in said, said


@pytest.mark.parametrize("code", ["Doc.Delete(new ElementId(7));", "Doc.Save();",
                                  'typeof(Document).GetMethod("De" + "lete").Invoke(Doc, new object[] { id });'])
def test_a_word_flagged_revit_run_waits_on_the_card_before_the_bridge(monkeypatch, code):
    """Effects review 853be2354b30 #3 (design owner: remove, fail closed): the program-wide Revit route that let
    risky words run marked for the effect check is removed. A word-flagged Revit run waits on one Approve card and
    reaches no bridge, as on every program."""
    from nodelang.native_agent_mcp import build_server
    from nodelang.hook_decision import ask_reviews, write_permissions
    from founder_decision import CAPABILITY
    sent = _revit_wire(monkeypatch, lambda body: {'status': 'ok', 'result': 1})
    write_permissions({'tools': {'revit': 'Allowed'}}, capability=CAPABILITY)
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    answer = asyncio.run(server.call_tool('revit_execute_csharp', {'code': code}))
    value = answer[1] if isinstance(answer, tuple) else json.loads(answer[0].text)
    assert value.get('approvalId') and value.get('status') == 'Waiting for approval', value
    assert sent == [] and len(ask_reviews()) == 1


def _switch(host, value):
    from nodelang.user_paths import state_directory
    path = state_directory() / ('settings' + '.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'host_' 'effects': {host: value}}), encoding='utf-8')


@pytest.mark.parametrize("pattern", ["revit_open_document", "revit", "Revit*"])
def test_an_explicit_off_switch_beats_an_allowed_rule(monkeypatch, pattern):
    """Broker review 2026-12-01: Revit switched Off in Settings > Agents > Programs refuses even when a tool rule
    (the command) or a program rule (revit) says Allowed: nothing reaches the host and no card is made."""
    from mcp.server.fastmcp.exceptions import ToolError
    from nodelang import native_host_tools
    from nodelang.native_agent_mcp import build_server
    from founder_decision import CAPABILITY
    from nodelang.hook_decision import ask_reviews, write_permissions
    calls = []
    monkeypatch.setattr(native_host_tools, '_broker', lambda *args, **kwargs: calls.append(args) or {'ok': True})
    write_permissions({'tools': {pattern: 'Allowed'}}, capability=CAPABILITY)
    _switch('revit', False)
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    with pytest.raises(ToolError, match='permission is disabled for revit'):
        asyncio.run(server.call_tool('revit_open_document', {'path': 'synthetic.rvt'}))
    assert calls == [] and ask_reviews() == []
    with pytest.raises(native_host_tools.HostToolRefused):  # the release path refuses too, even marked Allowed
        token = native_host_tools.SETTING_ALLOWS.set(True)
        try:
            native_host_tools._allow_effect('revit')
        finally:
            native_host_tools.SETTING_ALLOWS.reset(token)


def test_with_nothing_set_the_approve_card_is_still_required(monkeypatch):
    from nodelang import native_host_tools
    from nodelang.native_agent_mcp import build_server
    from nodelang.hook_decision import ask_reviews
    real_allow = native_host_tools._allow_effect
    with pytest.raises(native_host_tools.HostToolRefused):  # unset switch, no Allowed rule: the effect itself refuses
        real_allow('revit')
    calls = []
    monkeypatch.setattr(native_host_tools, '_broker', lambda *args, **kwargs: calls.append(args) or {'ok': True})
    monkeypatch.setattr(native_host_tools, '_allow_effect', lambda host: None)  # the card, not the switch, is under test
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    answer = asyncio.run(server.call_tool('revit_open_document', {'path': 'synthetic.rvt'}))
    value = answer[1] if isinstance(answer, tuple) else json.loads(answer[0].text)
    assert value.get('status') == 'Waiting for approval' and value.get('approvalId'), value
    assert calls == [] and [row['id'] for row in ask_reviews()] == [value['approvalId']]


def test_approval_replays_the_original_tool_not_a_parallel_engine_adapter(monkeypatch):
    from nodelang import native_host_tools
    from nodelang.native_agent_mcp import build_server
    from founder_decision import ask_apply
    from nodelang.hook_decision import ask_reviews
    calls = []
    def register(server):
        @server.tool(name='revit_open_document')
        def original(path: str, activate: bool = True, view: str | None = None, port: int | None = None) -> dict:
            calls.append((path, activate, view, port))
            return {'ok': True, 'original': True}
    monkeypatch.setattr(native_host_tools, 'register_host_tools', register)
    monkeypatch.setattr(native_host_tools, '_allow_effect', lambda host: None)
    monkeypatch.setattr(native_host_tools, '_broker', lambda *args, **kwargs: {'ok': True})
    server = build_server(mailbox_call=lambda *args, **kwargs: {})
    answer = asyncio.run(server.call_tool('revit_open_document', {'path': 'original.rvt', 'activate': False}))
    value = answer[1] if isinstance(answer, tuple) else json.loads(answer[0].text)
    assert value['approvalId'] and not calls
    card = next(row for row in ask_reviews() if row['id'] == value['approvalId'])
    ask_apply(card['id'], card['input_digest'], 'approve', decided_by='isolated test')
    assert calls == [('original.rvt', False, None, None)]


def test_approved_replay_has_no_direct_call_bypass():
    from nodelang.command_registry import invoke_approved
    import pytest
    with pytest.raises(ValueError, match='Approve this action first'):
        invoke_approved('revit_open_document', {'path': 'synthetic.rvt'})


def test_group_context_keeps_every_former_frame_command():
    from nodelang.command_registry import commands_for_context, payload
    data = payload()
    expected = {'menu.rename.25', 'menu.colour', 'menu.select.contents', 'menu.remove.frame.keep.nodes',
                'menu.group.freeze', 'menu.group.bypass', 'menu.group.arrange'}
    embed_expected = {'menu.open', 'menu.embed.run', 'menu.embed.update', 'menu.embed.tab',
                      'menu.rename.25', 'menu.colour', 'menu.embed.improve', 'menu.embed.detach', 'menu.delete.50'}
    assert 'frame' not in data['contexts']
    assert 'embed' in data['contexts']
    assert all('frame' not in row['contexts'] for row in data['commands'])
    assert expected <= {row['id'] for row in commands_for_context('group')}
    assert embed_expected <= {row['id'] for row in commands_for_context('embed')}
    assert len({row['id'] for row in data['commands']}) == len(data['commands'])


def test_the_doors_that_left_the_library_shelf_are_command_list_rows():
    """MCP tools and Share session: one row each, naming the Studio action it runs (run in command_registry.test.cjs)."""
    from nodelang.command_registry import commands_for_context
    rows = {row['id']: row for row in commands_for_context('palette')}
    tools, share = rows['palette.mcp_tools'], rows['palette.share_session']
    assert (tools['label'], tools['action'], tools['paletteGroup']) == (
        'MCP tools', {'client': 'projects.ds_library.MCPTools.10'}, 'Hosts')
    assert (share['label'], share['action'], share['paletteGroup']) == (
        'Share session', {'client': 'projects.ds_library.ExportRecipe.8'}, 'Workflows')
    assert tools['enabled'] and share['enabled']
    # Looking is allowed in a read-only selection; writing a copy of the session is not.
    read_only = {row['id'] for row in commands_for_context('palette', {'readOnly': True})}
    assert 'palette.mcp_tools' in read_only and 'palette.share_session' not in read_only


def test_tail_tools_that_act_from_his_accounts_go_only_through_call_write(tmp_path, monkeypatch):
    """whatsapp.delete and telegram.send act from his accounts and sit in the long tail: neither is served directly,
    nor by the read-only server, nor run by a plain integrations.call. Through integrations.call_write, telegram.send
    with no request of his waits on his Approve card and sends nothing, and whatsapp.delete is refused while
    revoke ships off (train 1: whatsapp_link revoke_enabled False, bridge revoke false)."""
    from nodelang.native_agent_mcp import build_server
    from nodelang import telegram_link, whatsapp_link
    from nodelang.social_surface import SocialSurface
    full = {tool.name: tool for tool in build_server(mailbox_call=lambda *a, **k: {})._tool_manager.list_tools()}
    read_only = {tool.name: tool for tool in
                 build_server(mailbox_call=lambda *a, **k: {}, read_only=True)._tool_manager.list_tools()}
    monkeypatch.setenv('ARCHHUB_TEST_STATE_DIR', str(tmp_path))
    additions = {'whatsapp.delete', 'whatsapp.keep_chats', 'telegram.messages', 'telegram.send'}
    assert not additions & (full.keys() | read_only.keys())
    assert {n for n in full if n.startswith('integrations.')} == {
        'integrations.search', 'integrations.call', 'integrations.call_write'}
    assert {n for n in read_only if n.startswith('integrations.')} == set()
    for name in sorted(additions):
        found = full['integrations.search'].fn(query=name)
        assert found['ok'] is True
        assert [t['name'] for t in found['tools']] == [name]
    acting = {'whatsapp.delete': {'chat_id': 'g1@g.us', 'message_id': 'm1'},
              'telegram.send': {'chat_id': '123', 'text': 'hi', 'trigger': 'not-his'}}
    assert not acting.keys() & (full.keys() | read_only.keys())
    assert 'integrations.call_write' in full and 'integrations.call_write' not in read_only
    for served in (full, read_only):
        if served is read_only:  # its exact empty meta-tool set was asserted above
            continue
        for name, arguments in acting.items():
            with pytest.raises(ValueError, match='call_write'):
                served['integrations.call'].fn(name=name, ctx=None, arguments=arguments)
    sent, cards, events = [], [], []
    def record(kind):
        def called(*args, **kwargs):
            events.append((kind, args, kwargs))
            return {'ok': True, 'probe': kind}
        return called
    monkeypatch.setattr(whatsapp_link, 'queue', record('whatsapp.queue'))
    monkeypatch.setattr(whatsapp_link, 'status', record('whatsapp.status'))
    monkeypatch.setattr(SocialSurface, 'prepare_whatsapp_reply', record('whatsapp.card'))
    from nodelang import native_agent_mcp
    monkeypatch.setattr(telegram_link, 'messages', record('telegram.messages'))
    monkeypatch.setattr(native_agent_mcp, 'whatsapp_keep_chats', record('whatsapp.keep_chats'))
    monkeypatch.setattr(whatsapp_link, 'keep_on_account', record('whatsapp.sync'))
    for name, arguments in [('telegram.messages', {'contact': 'chat-probe', 'since': 17}),
                            ('whatsapp.keep_chats', {'all_chats': False, 'chat_ids': ['g2@g.us']})]:
        route = 'integrations.call' if name == 'telegram.messages' else 'integrations.call_write'
        wrong = 'integrations.call_write' if route == 'integrations.call' else 'integrations.call'
        with pytest.raises(ValueError, match='use integrations.call'):
            full[wrong].fn(name=name, ctx=None, arguments=arguments)
        assert events == []
        assert full[route].fn(name=name, ctx=None, arguments=arguments) == {'ok': True, 'probe': name}
        expected_call = ((name, ('chat-probe', 17), {}) if name == 'telegram.messages' else
                         (name, (), {'all_chats': False, 'chat_ids': ['g2@g.us']}))
        assert events == [expected_call]
        events.clear()
    for route in ('integrations.call', 'integrations.call_write'):
        for name in ('file.read', 'not.a.tool'):
            with pytest.raises(ValueError, match='use integrations.call'):
                full[route].fn(name=name, ctx=None, arguments={})
            assert events == []
    monkeypatch.setattr(telegram_link, 'status', lambda root=None: {'state': 'linked'})
    connect = telegram_link.sqlite3.connect
    def queue_connect(*args, **kwargs):
        sent.append((args, kwargs))
        events.append(('queue', args, kwargs))
        return connect(*args, **kwargs)
    monkeypatch.setattr(telegram_link.sqlite3, 'connect', queue_connect)
    monkeypatch.setattr(SocialSurface, '__init__', lambda self, *a, **k: None)
    def prepare(self, chat, text):
        cards.append(chat)
        events.append(('card', chat, text))
        return {'id': 'c1'}
    monkeypatch.setattr(SocialSurface, 'prepare_telegram_reply', prepare)
    def authorized(trigger, chat, root=None, **kwargs):
        events.append(('authorized', trigger, chat, root, kwargs))
        return trigger == 'his-request'
    monkeypatch.setattr(telegram_link, 'authorized', authorized)
    # Replay every rejected route with all effect boundaries observed, before any allowed send.
    for route, names in [('integrations.call', sorted(acting) + ['whatsapp.keep_chats', 'file.read', 'not.a.tool']),
                         ('integrations.call_write', ['telegram.messages', 'file.read', 'not.a.tool'])]:
        for name in names:
            with pytest.raises(ValueError, match='use integrations.call'):
                full[route].fn(name=name, ctx=None, arguments=acting.get(name, {}))
            assert events == [] and sent == [] and cards == []
    # Review on 98708ce26 #1 (design owner: admits=True deleted): telegram.send passes admit() and his card first,
    # whatever its trigger; the delegated Saved-Messages check and the outbox are never reached before he decides.
    for arguments in (acting['telegram.send'],
                      {'chat_id': '-456', 'text': 'exact reply', 'trigger': 'his-request', 'quote_message_id': 'quote-7'}):
        held = full['integrations.call_write'].fn(name='telegram.send', ctx=None, arguments=arguments)
        assert held['ok'] is False and held['status'] == 'Waiting for approval' and held['approvalId'], held
        # (the global sqlite3 patch also sees the approval card's own store: only the Telegram outbox counts here)
        outbox = [e for e in events if e[0] == 'queue' and 'link.sqlite3' in str(e[1])]
        assert not outbox and not [e for e in events if e[0] in ('authorized', 'card')] and cards == [], events
    events.clear()
    assert whatsapp_link._P['revoke_enabled'] is False
    refused = full['integrations.call_write'].fn(name='whatsapp.delete', ctx=None, arguments=acting['whatsapp.delete'])
    assert refused['state'] == 'refused' and 'switched off' in refused['reason']
    assert refused == {'ok': False, 'state': 'refused',
                       'reason': 'Delete for everyone is switched off in this build; nothing was deleted.'}
    assert events == []


def test_home_layout_saved_before_home_finished_reading_keeps_the_rest(tmp_path):
    from nodelang.nograph_server import JsonFile
    from nodelang.settings_owner import home_layout
    settings = JsonFile(tmp_path / 'settings.json', {})
    settings.update({'homeLayout': None})
    home_layout('setHomeLayout', [{'width': 320, 'collapsed': True, 'resume': 'a', 'order': ['a'], 'hidden': []}], settings)
    saved = home_layout('setHomeLayout', [{'sections': ['Today']}], settings)['homeLayout']
    assert saved == {'width': 320, 'collapsed': True, 'resume': 'a', 'order': ['a'], 'hidden': [], 'sections': ['Today']}
    with pytest.raises(ValueError, match='could not be saved'):
        home_layout('setHomeLayout', [{'unknown': 1}], settings)
