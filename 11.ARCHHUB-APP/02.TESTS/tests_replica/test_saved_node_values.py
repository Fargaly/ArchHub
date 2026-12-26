"""How a saved node type reads its values.

A type file saved before has no mark and reads as it always did; only text that reading refused now goes into a text
input. A type saved from now on is marked "typed": text stays text on a text input, and every other input is read by
its own declared type.

Through the real Save as node type, placing and Run. The inner Script node hands back what it got."""
import pytest

from nodelang import node_params, session_files
from nodelang.enforce import guard_effect

ECHO = 'def run(a):\n    return {"result": a}'
TIMES = 'def run(a):\n    return {"result": a * 3}'
PLUS = 'def run(a):\n    return {"result": a + 1}'
BRANCH = 'def run(a):\n    return {"result": "yes" if a else "no"}'
BOTH = pytest.mark.parametrize('old', [True, False], ids=['saved-before', 'typed'])


def _script(default, kind=None, code=ECHO, socket=None, **limits):
    """The Script step; with a kind its 'a' is a declared parameter, with a socket type it has that input socket."""
    node = {'id': 'echo', 'type': 'script.python', 'params': {'code': code, 'kind': 'pure', 'a': default, 'timeout': 20},
            'position': {'x': 400, 'y': 0}}
    if kind:
        node['paramDefs'] = [{'id': 'a', 'name': 'A', 'type': kind, **limits}]
    if socket:
        node['ports'] = {'source': [{'id': 'result', 'type': 'any'}], 'target': [{'id': 'a', 'type': socket}]}
    return node


def _value(identity, kind, value, **more):
    return {'id': identity, 'type': 'param.value', 'params': {'type': kind, 'value': value},
            'position': {'x': 0, 'y': 0}, **more}


def _wire(source, socket, target, into):
    return {'id': '%s>%s' % (source, into), 'from': {'node': source, 'socket': socket},
            'to': {'node': target, 'socket': into}}


def _save_as_type(document, ids, name, public=()):
    """Save as node type, as the dialog does; the saved file."""
    return session_files.SessionFiles().dispatch({
        'action': 'save-node-type', 'document': document, 'ids': ids, 'name': name,
        'public': [{'node': node, 'key': key} for node, key in public]})['path']


def _save(nodes, ids, name, public=(), wires=()):
    document = session_files.new_document('Source of ' + name)
    document['nodes'], document['wires'] = list(nodes), list(wires)
    return _save_as_type(document, ids, name, public)


def _as_saved_before(path):
    """The type file as the app wrote it before: no mark."""
    saved = session_files.read_document(path)
    saved['properties']['nodeType'].pop('text', None)
    session_files.write_document(path, saved)
    return path


def _type(old, path):
    return _as_saved_before(path) if old else path


def _echo(old, default, kind, name='Echo', code=ECHO, socket=None, **limits):
    """A node type with the step's parameter made public."""
    return _type(old, _save([_script(default, kind, code, socket, **limits)], ['echo'], name, [('echo', 'a')]))


def _fed(old, step, into='param:a', name='Fed'):
    """A node type with a data input: a wire from outside into the step."""
    return _type(old, _save([_value('outside', 'text', 'x'), step], ['echo'], name,
                            wires=[_wire('outside', 'value', 'echo', into)]))


def _placed(path):
    canvas = session_files.new_document('Caller')
    return canvas, session_files.insert_session(canvas, path)


def _wire_in(canvas, node, socket, kind, value):
    canvas['nodes'].append(_value('source', kind, value))
    canvas['wires'].append(_wire('source', 'value', node['id'], socket))


def _result(canvas, node):
    ran = session_files.SessionFiles().dispatch({'action': 'run', 'document': canvas, 'again': True},
                                                invoke=guard_effect)
    return ran['results'][node['id']]


def _run(canvas, node, output='out:echo:result'):
    result = _result(canvas, node)
    assert result['status'] == 'Done', result
    return result['output'][output]


def _error(canvas, node):
    result = _result(canvas, node)
    assert result['status'] != 'Done', result
    return result['error']


def _same(got, wanted):
    assert (type(got), got) == (type(wanted), wanted)


def _roads(old, step_code, value, default=''):
    """The three ways a text reaches a text input: typed or saved on the node, wired to it, wired to a data input."""
    canvas, node = _placed(_echo(old, value, 'text', 'Saved', step_code))
    yield _result(canvas, node)
    canvas, node = _placed(_echo(old, default, 'text', 'Wired', step_code))
    _wire_in(canvas, node, 'public_0', 'text', value)
    yield _result(canvas, node)
    canvas, node = _placed(_fed(old, _script(default, 'text', step_code)))
    _wire_in(canvas, node, 'in:echo:param:a', 'text', value)
    yield _result(canvas, node)


# A type saved before: what ran then gives the same result.

@pytest.mark.parametrize('code,value,wanted', [
    (ECHO, '123', 123), (TIMES, '5', 15), (BRANCH, 'false', 'no'), (ECHO, '[1, 2]', [1, 2]),
    (ECHO, '{"a": 1}', {'a': 1}), (ECHO, '"Tower"', 'Tower')])
def test_a_type_saved_before_reads_text_on_a_text_input_as_it_did(code, value, wanted):
    for result in _roads(True, code, value):
        assert result['status'] == 'Done', result
        _same(result['output']['out:echo:result'], wanted)


def test_a_type_saved_before_reads_what_is_stored_on_a_placed_node_as_it_did():
    canvas, node = _placed(_echo(True, 'x', 'text'))
    for stored, read in (('123', 123), ('"Tower Two"', 'Tower Two'), ('plain words', 'plain words'), ('', ''),
                         ('"half', '"half')):
        node['params']['public_0'] = stored
        _same(_run(canvas, node), read)


def test_a_type_saved_before_gets_no_new_limits_or_choices_check():
    canvas, node = _placed(_echo(True, 2, 'number', min=1, max=10))
    node['params']['public_0'] = 99  # written past the control
    _same(_run(canvas, node), 99)
    canvas, node = _placed(_echo(True, 'a', 'choice', 'Pick', options=['a', 'b']))
    node['params']['public_0'] = '7'  # not one of them
    _same(_run(canvas, node), 7)


@pytest.mark.parametrize('socket', ['public_0', 'param:public_0'])
@pytest.mark.parametrize('kind,default,text', [
    ('number', 1, 'abc'), ('bool', True, 'False'), ('list', [1], 'abc'), ('object', {'a': 1}, 'abc'),
    ('text', [1], 'abc')])  # a list filed as text
def test_a_type_saved_before_still_refuses_unreadable_text_on_a_typed_input(kind, default, text, socket):
    canvas, node = _placed(_echo(True, default, kind))
    _wire_in(canvas, node, socket, 'text', text)
    assert 'Expecting value' in _error(canvas, node)


def test_a_type_saved_before_with_both_public_sockets_wired_uses_the_public_one():
    canvas, node = _placed(_echo(True, 1, 'number'))
    _wire_in(canvas, node, 'public_0', 'number', 2.5)
    canvas['nodes'].append(_value('second', 'number', 3.5))
    canvas['wires'].append(_wire('second', 'value', node['id'], 'param:public_0'))
    _same(_run(canvas, node), 2.5)


# Both kinds.

TYPED_TEXT = [('number', 1, '5', 5), ('integer', 1, '5', 5), ('bool', True, 'false', False),
              ('list', [1], '[2, "three"]', [2, 'three']), ('object', {'a': 1}, '{"b": 2}', {'b': 2})]


@BOTH
@pytest.mark.parametrize('socket', ['public_0', 'param:public_0'])
@pytest.mark.parametrize('kind,default,text,wanted', TYPED_TEXT + [('text', [1], '[2]', [2])])  # a list filed as text
def test_text_wired_into_a_typed_public_parameter_is_read_as_that_type(kind, default, text, wanted, socket, old):
    canvas, node = _placed(_echo(old, default, kind))
    _wire_in(canvas, node, socket, 'text', text)
    _same(_run(canvas, node), wanted)


@BOTH
@pytest.mark.parametrize('kind,default,text,wanted', TYPED_TEXT)
def test_text_wired_into_a_typed_data_input_is_read_as_that_type(kind, default, text, wanted, old):
    canvas, node = _placed(_fed(old, _script(default, kind)))
    _wire_in(canvas, node, 'in:echo:param:a', 'text', text)
    _same(_run(canvas, node), wanted)


@BOTH
@pytest.mark.parametrize('socket', ['any', 'elements'])
def test_a_script_input_set_to_any_or_elements_is_not_text(socket, old):
    """The window keeps a hidden "text" parameter for it; the socket's own type counts."""
    canvas, node = _placed(_fed(old, _script('', 'text', socket=socket), 'a'))
    _wire_in(canvas, node, 'in:echo:a', 'text', '[1, 2]')
    _same(_run(canvas, node), [1, 2])
    canvas['nodes'][-1]['params']['value'] = 'abc'
    assert 'Expecting value' in _error(canvas, node)


@BOTH
def test_plain_text_goes_into_a_text_input(old):
    for value in ('hello there', 'say "hi"\nthen go'):
        for result in _roads(old, ECHO, value, 'x'):
            assert result['status'] == 'Done', result
            _same(result['output']['out:echo:result'], value)


@BOTH
@pytest.mark.parametrize('value,wanted', [('123', 123), ('[1, 2]', [1, 2]), ('hello there', 'hello there')])
def test_text_wired_into_a_saved_task_parameters_input(value, wanted, old):
    task = {'id': 'task', 'type': 'thing.session', 'params': {'value': ''}, 'position': {'x': 0, 'y': 0}}
    canvas, node = _placed(_type(old, _save([task], ['task'], 'Task input')))
    _wire_in(canvas, node, 'in:task', 'text', value)
    _same(_run(canvas, node, 'out:task:value'), wanted)


@BOTH
def test_text_wired_into_a_saved_choice_input_is_checked_against_its_choices(old):
    pick = _value('pick', 'choice', 'a', paramDefs=[{'id': 'value', 'name': 'Value', 'type': 'choice',
                                                     'options': ['a', 'b']}])
    path = _save([pick, _script('', 'text')], ['pick', 'echo'], 'Choose',
                 wires=[_wire('pick', 'value', 'echo', 'param:a')])
    canvas, node = _placed(_type(old, path))
    _wire_in(canvas, node, 'in:pick', 'text', 'b')
    _same(_run(canvas, node), 'b')
    canvas['nodes'][-1]['params']['value'] = 'c'
    assert 'Choose one of' in _error(canvas, node)


@BOTH
def test_an_unlisted_text_wired_into_a_public_choice_is_refused(old):
    canvas, node = _placed(_echo(old, 'a', 'choice', options=['a', 'b']))
    _wire_in(canvas, node, 'public_0', 'text', 'c')
    assert 'A: Choose one of' in _error(canvas, node)
    canvas['nodes'][-1]['params']['value'] = 'b'
    _same(_run(canvas, node), 'b')


# A type saved from now on.

@pytest.mark.parametrize('value', ['5', '123', 'true', 'false', 'null', '[1, 2]', '{"a": 1}', '"quoted"', ''])
def test_a_new_type_keeps_text_as_text(value):
    for result in _roads(False, ECHO, value, 'x'):
        assert result['status'] == 'Done', result
        _same(result['output']['out:echo:result'], value)


def test_a_new_type_keeps_text_on_a_script_socket_declared_text():
    canvas, node = _placed(_fed(False, _script('', socket='text'), 'a'))
    _wire_in(canvas, node, 'in:echo:a', 'text', '5')
    _same(_run(canvas, node), '5')


@pytest.mark.parametrize('kind,default,value', [
    ('text', 'Tower', 'hello there'), ('number', 1, 2.5), ('bool', True, False), ('list', [1], [2, 'three']),
    ('object', {'a': 1}, {'b': [2]})])
def test_a_public_value_set_on_a_new_type_reaches_the_inner_node(kind, default, value):
    canvas, node = _placed(_echo(False, default, kind))
    _same(_run(canvas, node), default)
    node_params.set_value(canvas, node['id'], 'public_0', value)
    _same(_run(canvas, node), value)


@pytest.mark.parametrize('value', [5, True, [1, 'two'], {'k': True}])
def test_a_value_that_is_not_text_goes_into_a_new_text_input_as_it_is(value):
    canvas, node = _placed(_echo(False, 'Tower', 'text'))
    _wire_in(canvas, node, 'public_0', 'json', value)
    _same(_run(canvas, node), value)


def test_a_new_type_checks_the_limits_and_choices_of_what_is_set_on_it():
    canvas, node = _placed(_echo(False, 2, 'number', min=1, max=10))
    node['params']['public_0'] = 99
    assert 'A: Value is outside max' in _error(canvas, node)
    canvas, node = _placed(_echo(False, 'a', 'choice', 'Pick', options=['a', 'b']))
    node['params']['public_0'] = 'c'
    assert 'A: Choose one of' in _error(canvas, node)


@pytest.mark.parametrize('kind,default,text', [
    ('number', 1, 'abc'), ('bool', True, 'False'), ('list', [1], 'abc'), ('object', {'a': 1}, 'abc')])
def test_a_new_type_names_the_input_whose_text_cannot_be_read(kind, default, text):
    canvas, node = _placed(_echo(False, default, kind))
    _wire_in(canvas, node, 'public_0', 'text', text)
    assert "A: the text %r cannot be read as %s." % (text, kind) in _error(canvas, node)


def test_a_new_type_says_what_to_do_when_a_script_fails_on_a_number_that_is_text():
    canvas, node = _placed(_fed(False, _script(0, 'text', PLUS)))
    _wire_in(canvas, node, 'in:echo:param:a', 'text', '5')
    assert "set that Script input to number" in _error(canvas, node)


# The mark, and saved nodes inside saved nodes.

def test_the_mark_is_written_on_a_new_type_and_an_old_type_saved_again_stays_old():
    mark = lambda path: session_files.read_document(path)['properties']['nodeType'].get('text')
    assert mark(_echo(False, 'x', 'text')) == 'typed'
    opened = session_files.read_document(_echo(True, '123', 'text', 'Old'))
    again = _save_as_type(opened, ['echo'], 'Old again', [('echo', 'a')])
    assert mark(again) is None
    canvas, node = _placed(again)
    _same(_run(canvas, node), 123)
    opened = session_files.read_document(_echo(False, '123', 'text', 'New'))
    assert mark(_save_as_type(opened, ['echo'], 'New again', [('echo', 'a')])) == 'typed'


@pytest.mark.parametrize('outer_old', [True, False], ids=['outer-before', 'outer-typed'])
@pytest.mark.parametrize('value,wanted', [('"Tower Two"', 'Tower Two'), ('123', 123)])
def test_a_wrapped_type_saved_before_still_reads_what_is_typed_on_it(value, wanted, outer_old):
    canvas, inner = _placed(_echo(True, 'Tower', 'text'))
    inner['params']['public_0'] = value
    canvas, node = _placed(_type(outer_old, _save(canvas['nodes'], [inner['id']], 'Wrapped',
                                                  [(inner['id'], 'public_0')])))
    _same(_run(canvas, node, 'out:%s:out:echo:result' % inner['id']), wanted)


@pytest.mark.parametrize('value', ['123', 'hello there', '"quoted"'])
def test_a_new_type_inside_a_new_type_keeps_text(value):
    canvas, inner = _placed(_echo(False, 'Tower', 'text'))
    canvas, node = _placed(_save(canvas['nodes'], [inner['id']], 'Wrapped', [(inner['id'], 'public_0')]))
    node_params.set_value(canvas, node['id'], 'public_0', value)
    _same(_run(canvas, node, 'out:%s:out:echo:result' % inner['id']), value)
