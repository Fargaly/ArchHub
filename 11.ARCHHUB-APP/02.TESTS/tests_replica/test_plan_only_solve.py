"""Plan only stops effects only (SPEC 1.4, 3.2): pure nodes still solve; Run returns a result, never a crash.

Gate on d12fba4: with Plan only set, every solve failed with KeyError 'results' and Run crashed the Studio.
"""
import os

import pytest

from nodelang import canvas_documents, hook_decision, session_files


def _document():
    document = session_files.new_document('Plan only proof')
    document['properties'].setdefault('settings', {})[hook_decision.RUN_MODE_ROW] = 'Plan only'
    document['nodes'] = [
        {'id': 'p', 'type': 'param.value', 'params': {'type': 'number', 'value': 3}, 'position': {'x': 0, 'y': 0}},
        {'id': 'calc', 'type': 'script.python', 'paramDefs': [{'id': 'a', 'name': 'A', 'type': 'number'}],
         'params': {'code': 'def run(a):\n    return {"result": a + 2}', 'a': 0, 'kind': 'pure', 'timeout': 5},
         'position': {'x': 200, 'y': 0}},
        {'id': 'eff', 'type': 'script.python', 'params': {'code': 'def run():\n    return {}', 'kind': 'effect'},
         'position': {'x': 400, 'y': 0}},
    ]
    document['wires'] = [{'id': 'w', 'from': {'node': 'p', 'socket': 'value'}, 'to': {'node': 'calc', 'socket': 'param:a'}}]
    return document


def test_plan_only_solves_pure_and_plans_effects(monkeypatch):
    from nodelang import agent_work
    monkeypatch.setattr(agent_work, 'request_approval', lambda *a, **k: pytest.fail('an effect was started under Plan only'))
    document = _document()
    assert hook_decision.approval_scope(document, os.environ)['mode'] == 'Plan only'

    document['nodes'][0]['params']['value'] = 7
    solved = canvas_documents.solve(document, ['p', 'eff'])
    assert solved['results']['calc']['output'] == {'result': 9}
    assert solved['results']['eff']['status'] in ('Out of date', 'Planned')

    ran = session_files.run_document(document)
    assert ran['results']['calc']['output'] == {'result': 9}
    assert ran['results']['eff']['status'] == 'Planned'
    ran = session_files.run_document(document, roots=['eff'])
    assert ran['results']['eff']['status'] == 'Planned'
    print('PASS Plan only: pure re-solved (calc=9), effect Planned, Run returned results without an exception')
