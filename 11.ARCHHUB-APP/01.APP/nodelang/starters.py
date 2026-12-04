"""The built-in starters (Book ch.12 "Your daily work, one click"), each a real .archhub workflow.

Every step is a node the canvas already has. A step no host node does yet is an agent node whose
instructions say the step, so a connected agent does it through its own tools; nothing fakes output.
Every chain ends at an Approval gate: Start runs until that Approve point.
"""
from __future__ import annotations

import copy

# (item id in the session catalogue, title shown on the canvas, params)
def _agent(title, instructions):
    return ('thing:agent:claude', title, {'instructions': instructions})


STARTERS = [
    {'id': 'starter:submittal', 'title': 'Submittal turnaround', 'programs': ['revit', 'pdf'],
     'stops_at': 'Stops at one Approve card with every sheet before/after',
     'steps': [('n_file', 'Markup PDF', {'extensions': '.pdf'}),
               ('pdf_extract_text', 'Read markups', {}),
               _agent('Clouds', 'Place and tighten revision clouds for every marked change in the open Revit model.'),
               _agent('Titleblock', 'Update the title block and the revision row on every changed sheet; check signatures.'),
               ('o_pdf_handoff', 'Print', {}),
               _agent('Package', 'Print PDF and DWG in drawing-list order and file the submittal package.'),
               ('g_approval_gate', 'QC · your Approve', {'operation': 'submittal'})]},
    {'id': 'starter:redline-qc', 'title': 'Redline QC with proof table', 'programs': ['revit', 'pdf'],
     'stops_at': 'Stops at accept/reject per row; rejected rows go back to Submittal turnaround',
     'steps': [('n_file', 'Sheets PDF', {'extensions': '.pdf'}),
               ('pdf_extract_text', 'Compare', {}),
               ('pdf_snip', 'Comments · image proof', {}),
               ('f_write_table', 'Proof table', {'format': 'xlsx'}),
               ('g_approval_gate', 'Accept / reject per row', {'operation': 'redline-qc'})]},
    {'id': 'starter:sheets', 'title': 'Sheets production', 'programs': ['revit'],
     'stops_at': 'Stops at a strip of every new sheet',
     'steps': [('thing:host:revit', 'Views', {}),
               ('b_create_sheets', 'Sheets', {}),
               ('d_place_sheet', 'Place and centre', {}),
               ('b_renumber', 'Number and order', {}),
               ('g_approval_gate', 'Strip of new sheets', {'operation': 'sheets'})]},
    {'id': 'starter:cad-detail', 'title': 'CAD detail into the model', 'programs': ['acad', 'revit'],
     'stops_at': 'Stops at your marks on the view if something is off',
     'steps': [('thing:host:acad', 'CAD file', {}),
               _agent('Detail', 'Find the requested detail in the open AutoCAD drawing.'),
               _agent('Place', 'Bring only that detail into the Revit model view.'),
               _agent('Align', 'Align the detail to the level.'),
               _agent('Fix dims', 'Fix leaders, dimensions, hatches and the break line.'),
               ('g_approval_gate', 'Your marks on the view', {'operation': 'cad-detail'})]},
    {'id': 'starter:email-triage', 'title': 'Email triage in house format', 'programs': ['outlook'],
     'stops_at': 'Stops before anything is sent: nothing leaves until you Approve',
     'steps': [('outlook_search', 'Inbox and sent', {}),
               ('s_group', 'Sort by project', {}),
               ('outlook_reply_draft', 'Draft reply · your signature', {}),
               ('g_approval_gate', 'Your OK', {'operation': 'email-triage'})]},
    {'id': 'starter:research-notion', 'title': 'Research to Notion', 'programs': ['notion'],
     'stops_at': 'Stops at one Approve for the page and its plan row',
     'steps': [('n_list', 'Links', {}),
               _agent('Read', 'Read every dropped link in Chrome and judge what is useful.'),
               ('ai_master', 'Findings', {}),
               _agent('Notion page', 'Write one page in the Notion system and fold it into the plan.'),
               ('g_approval_gate', 'Approve page and plan row', {'operation': 'research-notion'})]},
    {'id': 'starter:text-standard', 'title': 'One title block and text standard', 'programs': ['revit', 'acad'],
     'stops_at': 'Stops at the diff first; text is never shrunk silently',
     'steps': [('thing:host:revit', 'Text styles', {}),
               _agent('Propose a standard', 'List every text style and size in Revit and AutoCAD and propose one standard.'),
               ('g_dryrun_diff', 'Diff', {}),
               ('g_approval_gate', 'Approve the standard', {'operation': 'text-standard'})]},
    {'id': 'starter:print-defects', 'title': 'Printed-set defect sweep', 'programs': ['revit', 'pdf'],
     'stops_at': 'Stops at approving the new print',
     'steps': [('n_file', 'Printed set', {'extensions': '.pdf'}),
               ('pdf_extract_text', 'Find defects', {}),
               _agent('Fix at the source', 'Fix stray viewport lines, wrong colours and empty fields in the model, then reprint.'),
               ('g_approval_gate', 'Approve the new print', {'operation': 'print-defects'})]},
    {'id': 'starter:workspace-cleanup', 'title': 'Workspace cleanup', 'programs': [],
     'stops_at': 'Stops before anything leaves WIP: only you move it out',
     'steps': [('thing:file', 'Folder', {}),
               _agent('File loose items', 'File loose items into the right folders, rebuild the register, archive old items; never delete.'),
               ('g_approval_gate', 'Your move out of WIP', {'operation': 'workspace-cleanup'})]},
]

# Supply air check: rooms (architecture model) against MEP spaces (mechanical model) and a requirements table.
# Revit totals each Space's air terminals into "Actual Supply Airflow"; the corrected value goes to the
# writable "Specified Supply Airflow". Room and space names match ("Office 101"), as Revit makes spaces from rooms.
SUPPLY_AIR_CHECK = '''def run(rooms, shared_rooms, airflow, requirements):
    rates = dict([(str(r.get('room_type') or '').strip().lower(), float(r.get('litres_per_second_per_m2') or 0)) for r in requirements])
    flows = dict([(str(s.get('name') or '').strip().lower(), float(str(s.get('value') or '0').split()[0].replace(',', ''))) for s in airflow])
    spaces = dict([(str(s.get('name') or '').strip().lower(), s.get('id')) for s in airflow])
    base = [{'room': str(r.get('name') or '').strip(), 'key': str(r.get('name') or '').strip().lower(),
             'type': str(r.get('name') or '')[:len(str(r.get('name') or '')) - len(str(r.get('number') or ''))].strip().lower(),
             'area_m2': round(float(r.get('area') or 0) * 0.09290304, 2)} for r in rooms + shared_rooms]
    unique = dict([(b['key'], b) for b in base])
    base = [unique[key] for key in unique]
    rows =[{'room': b['room'], 'area_m2': b['area_m2'], 'space_id': spaces.get(b['key']),
             'required': round(rates.get(b['type'], 0) * b['area_m2'], 1), 'actual': flows.get(b['key'], 0),
             'status': 'No requirement' if b['type'] not in rates else 'No MEP space' if b['key'] not in spaces
             else 'Short' if flows.get(b['key'], 0) < rates.get(b['type'], 0) * b['area_m2'] else 'OK'} for b in base]
    return {'report': rows, 'shortfalls': [r for r in rows if r['status'] == 'Short']}
'''

# Rounds each shortfall up to the next 5 L/s; values go to Revit in the project's airflow display unit.
SUPPLY_AIR_PROPOSAL = '''def run(shortfalls):
    rows = [{'room': s['room'], 'space_id': s['space_id'], 'actual': s['actual'], 'required': s['required'],
             'proposed': int(-(-s['required'] // 5)) * 5} for s in shortfalls]
    return {'proposals': rows, 'spaces': [[{'id': r['space_id']}] for r in rows],
            'values': [str(r['proposed']) for r in rows]}
'''

_ANY = 'any'


def _script(code, inputs, outputs):
    return {'params': {'code': code, 'kind': 'pure'},
            'ports': {'target': [{'id': name, 'type': _ANY} for name in inputs],
                      'source': [{'id': name, 'type': _ANY} for name in outputs]}}


STARTERS += [
    {'id': 'starter:supply-air', 'title': 'Supply air check', 'programs': ['revit'],
     'stops_at': 'Stops at your Approve before any corrected value is written to the model',
     # (item, title, params[, node extras]); 'wires' are (from step, socket, to step, socket), 1-based.
     # Rooms come from the architecture model linked into the mechanical model, or from its Speckle branch
     # when it is not linked; the check merges both by room name.
     'steps': [('tr_host', 'When the model is published', {'event': 'revit.published', 'armed': False,
                                                           'ask_before_running': True}),
               ('revit_list_rooms', 'Rooms (linked architecture model)', {'session': '', 'include_links': True}),
               ('b_all_category', 'MEP spaces (mechanical model)', {'category': 'Spaces', 'session': ''}),
               ('b_get_parameter', 'Supply air in each space', {'parameter': 'Actual Supply Airflow', 'session': ''}),
               ('h_speckle_receive', 'Rooms over Speckle', {'branch': 'supply-air/rooms'}),
               ('data.dataset', 'Required supply air per room type', {},
                {'fields': [('Room type', 'text'), ('Litres per second per m2', 'number')],
                 'rows': [('office', 5.0), ('meeting room', 7.5), ('corridor', 2.0), ('lobby', 4.0)]}),
               ('script_python', 'Check: flag shortfalls', {},
                _script(SUPPLY_AIR_CHECK, ('rooms', 'shared_rooms', 'airflow', 'requirements'), ('report', 'shortfalls'))),
               ('script_python', 'Propose corrected values', {},
                _script(SUPPLY_AIR_PROPOSAL, ('shortfalls',), ('proposals', 'spaces', 'values'))),
               ('g_approval_gate', 'Review before writing to the model', {'operation': 'revit.write'}),
               ('l_foreach', 'Each space to correct', {}),
               ('l_foreach', 'Each corrected value', {}),
               ('b_set_parameter', 'Write corrected supply air', {'parameter': 'Specified Supply Airflow', 'session': ''})],
     'wires': [(1, 'fire', 2, 'in'),
               (3, 'elements', 4, 'elements'),
               (2, 'out', 7, 'rooms'), (5, 'out', 7, 'shared_rooms'), (4, 'values', 7, 'airflow'),
               (6, 'records', 7, 'requirements'),
               (7, 'shortfalls', 8, 'shortfalls'),
               (8, 'spaces', 9, 'in'), (9, 'out', 10, 'items'), (8, 'values', 11, 'items'),
               (10, 'each', 12, 'elements'), (11, 'each', 12, 'value'), (9, 'grant', 12, 'grant')]}]

PROGRAM_NAMES = {'revit': 'Revit', 'acad': 'AutoCAD', 'outlook': 'Outlook', 'notion': 'Notion'}


def missing_programs(starter, host_rows):
    """Programs a starter needs that this PC has not got (pdf and files need nothing installed)."""
    present = {str(row.get('id', '')).split('-')[0] for row in host_rows or () if row.get('state') not in ('absent', 'off')}
    return [PROGRAM_NAMES[p] for p in starter['programs'] if p in PROGRAM_NAMES and p not in present]


def listing(host_rows):
    """Home cards: name, chain, Stops-at line, Needs chips. Book order; no counters before real runs."""
    return [{'id': s['id'], 'title': s['title'], 'stops_at': s['stops_at'], 'needs': missing_programs(s, host_rows),
             'children': [{'title': step[1]} for step in s['steps']], 'run_count': None}
            for s in STARTERS]


def document(starter_id):
    """The starter as a fresh .archhub document: its nodes in a row, each wired to the next."""
    from .session_files import catalogue, new_document, validate
    starter = next((s for s in STARTERS if s['id'] == starter_id), None)
    if starter is None:
        raise ValueError('No built-in starter %r' % starter_id)
    items = {row['id']: row for row in catalogue()}
    doc = new_document(starter['title'])
    from .node_datasets import add_field, add_record
    previous = None
    for index, step in enumerate(starter['steps']):
        item_id, title, params = step[:3]
        extras = step[3] if len(step) > 3 else {}
        item = items[item_id]
        node = {'id': 'n%d' % (index + 1), 'item': item_id, 'type': item['engine'], 'title': title,
                'params': {**copy.deepcopy(item.get('params') or {}), **params, **extras.get('params', {})},
                'position': {'x': 40 + index * 260, 'y': 120}}
        if 'ports' in extras:
            # Named Script sockets replace the default input 'a', which the Script would otherwise pass to run().
            node['ports'] = copy.deepcopy(extras['ports'])
            node['params'].pop('a', None)
        doc['nodes'].append(node)
        for name, kind in extras.get('fields', ()):
            add_field(doc, node['id'], name, kind)
        for row in extras.get('rows', ()):
            add_record(doc, node['id'], {d['id']: value for d, value in zip(node['paramDefs'], row)})
        if 'wires' in starter:
            continue
        if previous is not None:
            out = (previous[1].get('ports') or {}).get('source') or []
            into = (item.get('ports') or {}).get('target') or []
            target = next((p for p in into if p['id'] in ('in', 'task', 'prompt', 'value')), into[0] if into else None)
            if out and target:
                doc['wires'].append({'id': 'w%d' % index, 'from': {'node': previous[0]['id'], 'socket': out[0]['id']},
                                     'to': {'node': node['id'], 'socket': target['id']}})
        previous = (node, item)
    for index, (source, out, target, into) in enumerate(starter.get('wires', ())):
        doc['wires'].append({'id': 'w%d' % (index + 1), 'from': {'node': 'n%d' % source, 'socket': out},
                             'to': {'node': 'n%d' % target, 'socket': into}})
    doc['notes'] = [{'text': starter['stops_at']}]
    return validate(doc)


def _usage_starters():
    """Runnable subchains from SCENARIOS-from-usage-2026-10-15; never full-job promises.

    Frequencies are source scenario windows, NOT execution counters. These
    records only install the ordinary catalogue; subsequent reads use Cells.
    """
    from .library_engines import LIBRARY_ITEM_ENGINES

    def part(item, title, **params):
        held = LIBRARY_ITEM_ENGINES[item]
        return {"item": item, "title": title, "engine": held["engine"],
                "params": {**held["params"], **params}}

    def chain(item, title, frequency, source, columns, by, direction="asc"):
        children = [source, part("s_sort", "Sort", by=by, direction=direction),
                    part("d_schedule", "Table", columns=columns),
                    part("w_watch", "Review")]
        for index in range(1, len(children)):
            children[index]["input"] = {"child": index - 1,
                "source": "out", "target": "in"}
        return item, title, frequency, children

    return (
        chain("tpl-sheet-register", "Sheet register review", 134,
              part("r_sheets", "Sheets"), "number,name,id", "number"),
        chain("tpl-model-table", "Model data → table", 66,
              part("r_walls", "Model elements"), "name,type,level,id", "level"),
        chain("tpl-notion-review", "Notion sources review", 30,
              part("h_notion", "Notion search"), "title,url,id", "title"),
        chain("tpl-cad-inventory", "CAD import inventory", 28,
              part("r_views", "CAD imports", operation="revit.list_cad_imports"),
              "name,id", "name"),
        chain("tpl-inbox-review", "Inbox review table", 23,
              part("h_outlook", "Inbox"), "subject,sender,received,unread", "received", "desc"),
        chain("tpl-titleblocks", "Titleblock inventory", 22,
              part("r_views", "Titleblocks", operation="revit.list_titleblocks"),
              "family,name,id", "family"),
    )
