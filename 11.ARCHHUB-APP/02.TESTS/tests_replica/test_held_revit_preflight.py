"""P0: admission precedes execution; the bridge is a spy or compiled API double, never Revit."""
import asyncio
import json

import pytest

import founder_decision
from nodelang import hook_decision as hooks


CREATE_AND_LINK = '''var model = UIApp.Application.NewProjectDocument(UnitSystem.Metric);
using (var tx = new Transaction(model, "IFC reference")) {
    tx.Start();
    RevitLinkType.CreateFromIFC(model, "reference.ifc", "reference.ifc.RVT", false, new RevitLinkOptions(false));
    tx.Commit();
}
result = model.Title;'''
WRITES = [CREATE_AND_LINK,
          'var model = UIApp.Application.NewProjectDocument(UnitSystem.Metric);',
          'var model = UIApp.Application.NewFamilyDocument("template.rft");',
          'var model = UIApp.Application.OpenDocumentFile("model.rvt");',
          'var model = UIApp.OpenAndActivateDocument("model.rvt");',
          'Doc.Import("reference.ifc", options, view);',
          'RevitLinkType.CreateFromIFC(Doc, "reference.ifc", "reference.rvt", false, options);',
          'Doc.Regenerate();']


@pytest.fixture
def bridge(monkeypatch):
    from nodelang import command_registry, native_host_tools
    from nodelang.native_agent_mcp import build_server
    reached = []
    monkeypatch.setattr(command_registry, '_host_policy_call', lambda *args: None)
    monkeypatch.setattr(native_host_tools, '_broker', lambda *args, **kwargs:
                        reached.append((args, kwargs)) or {'ok': True})
    hooks.write_permissions({'tools': {'revit': 'Allowed'}}, capability=founder_decision.CAPABILITY)
    return build_server(mailbox_call=lambda *args, **kwargs: {}), reached


@pytest.mark.parametrize('code', WRITES)
def test_unsaved_document_and_reference_operations_are_writes(code):
    event = {'tool': 'mcp__archhub_agent_coordination__revit_execute_csharp',
             'input': {'code': code, 'transaction': False}}
    assert not hooks._read_only_host_code(event['input'])
    assert hooks._host_call_kind(event, 'write') == 'host-model write'


@pytest.mark.parametrize('code', WRITES)
def test_legacy_native_admission_holds_whole_script_before_bridge(bridge, code):
    server, reached = bridge
    answer = asyncio.run(server.call_tool('revit_execute_csharp', {'code': code, 'transaction': False}))
    text = json.dumps(answer, default=str)
    assert reached == [], (text, reached)
    assert 'Waiting for approval' in text and 'approvalId' in text


@pytest.mark.parametrize('code', WRITES)
def test_canvas_effect_boundary_never_probes_a_write_in_the_host(bridge, code):
    from nodelang.enforce import HostEffectHeld, guard_effect
    _server, reached = bridge
    with pytest.raises(HostEffectHeld):
        guard_effect('revit.execute_csharp', lambda *args: reached.append('execute'),
                     {'code': code, 'transaction': False}, {})
    assert reached == []


@pytest.mark.parametrize('standing_allow', [False, True])
def test_current_main_standing_admission_holds_new_document_and_ifc(bridge, tmp_path, monkeypatch, standing_allow):
    from nodelang import command_registry
    server, reached = bridge
    if standing_allow:
        hooks.write_permissions({'standing': {'General': {'host-model write': 'Allow'}}},
                                capability=founder_decision.CAPABILITY)
    monkeypatch.setattr(command_registry, '_host_policy_call', lambda name, params, context:
                        ({'tool_name': name, 'tool_input': params, 'cwd': str(tmp_path),
                          'session_id': 'p0-native'}, 'codex'))
    answer = asyncio.run(server.call_tool('revit_execute_csharp', {'code': CREATE_AND_LINK, 'transaction': False}))
    assert reached == []
    assert 'Waiting for approval' in json.dumps(answer, default=str)
    assert hooks.recent_decisions()[0]['class'] == 'host-model write'


def test_known_query_remains_a_read(bridge):
    assert hooks.host_effect_route('revit', {'code': 'result = Doc.Title;', 'transaction': False},
                                   hooks.DEFAULT_RUN_MODE, 'revit.execute_csharp') == ''


@pytest.mark.parametrize('flag', ['preview', 'dry_run', 'dryRun'])
def test_preview_cannot_use_an_approved_execution_context(flag):
    from nodelang.enforce import guard_effect
    reached = []
    token = hooks._RELEASING.set(True)
    try:
        out, _shown = guard_effect('revit.execute_csharp',
                                  lambda *args: (reached.append('execute') or {'ok': True}, 'ran'),
                                  {'code': CREATE_AND_LINK, 'transaction': False, flag: True}, {})
    finally:
        hooks._RELEASING.reset(token)
    assert reached == []
    assert out.get('refused') == 'live-host-preview'


@pytest.mark.parametrize('flag', ['preview', 'dry_run', 'dryRun'])
@pytest.mark.parametrize('active', [True, False])
def test_bridge_preview_never_submits_or_executes_live_code(fixture_exe, flag, active):
    from test_revit_open import run
    answer = run(fixture_exe, '/exec', {'code': CREATE_AND_LINK, 'transaction': False, flag: True}, active=active)
    assert answer['Calls'] == answer['Starts'] == answer['Opens'] == 0, answer
    assert answer['answer']['status'] == 'error'
    assert 'preview' in answer['answer']['error'].lower()


import test_revit_open  # noqa: E402 - existing real bridge compiled with API doubles
fixture_exe = test_revit_open.fixture_exe


@pytest.mark.parametrize('code', ['create-new', 'create-new-changed'])
def test_bridge_discards_documents_created_during_a_held_run(fixture_exe, code):
    from test_revit_open import run
    answer = run(fixture_exe, '/exec', {'code': code, 'transaction': False}, active=True)
    assert answer['answer']['status'] == 'held', answer
    assert 'create a model' in answer['answer']['attempted']
    assert answer['created_open'] == 0 and answer['created_closes'] == 1, answer
    assert answer['saved_by_title'] == {} and answer['closes'] == 0
    assert answer['effect_handlers'] == 0 and not answer['answer']['not_undone']
