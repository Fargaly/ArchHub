"""Nodes that only calculate solve on edit without Approve; nodes that reach outside keep it. A wire shapes its value."""
import pytest

from nodelang import canvas_documents, session_files
from nodelang.nodeslib_v2_engines import expression, text_ops


def _node(key, engine, params, x=0):
    return {'id': key, 'type': engine, 'params': params, 'position': {'x': x, 'y': 0}}


@pytest.mark.parametrize('engine', [
    'input.slider', 'math.expression', 'math.series', 'text.ops', 'library.move', 'library.rotate', 'library.scale',
    'library.set_field', 'library.build_schedule', 'library.make_legend', 'library.rule_check'])
def test_a_calculating_node_needs_no_approve(engine):
    assert canvas_documents.is_pure(engine) is True


@pytest.mark.parametrize('engine', [
    'library.tag_rooms', 'library.place_tags', 'library.place_on_sheet', 'library.draft_email', 'library.publish_pdf',
    'library.think', 'revit.set_parameter_by_name', 'excel.write_range', 'connector.call', 'host.exec', 'unknown.engine'])
def test_a_node_that_reaches_outside_still_waits(engine):
    assert canvas_documents.is_pure(engine) is False


def test_a_slider_feeds_an_expression_on_edit():
    document = session_files.new_document('Slider')
    document['nodes'] = [_node('s', 'input.slider', {'min': 0, 'max': 100, 'step': 1, 'value': 40}),
                         _node('e', 'math.expression', {'expression': 'a * 2', 'a': 0}, 300)]
    document['wires'] = [{'id': 'w', 'from': {'node': 's', 'socket': 'value'}, 'to': {'node': 'e', 'socket': 'a'}}]
    done = canvas_documents.solve(document, ['s'], invoke=lambda engine, effect, params, feeds: effect(params, feeds))
    assert done['stale'] == [] and done['results']['e']['output']['value'] == 80


def test_a_runaway_formula_is_refused_at_once():
    with pytest.raises(ValueError, match='too large'):
        expression({'expression': '9 ** 9 ** 9'}, {})
    assert expression({'expression': '2 ** 10'}, {})[0]['value'] == 1024
    with pytest.raises(ValueError):
        text_ops({'operation': 'pad', 'text': 'a', 'width': 10 ** 9}, {})
    with pytest.raises(ValueError):
        text_ops({'operation': 'format', 'text': 'a', 'template': '{value:>999999999}'}, {})


