"""Improve this skill (res-094 brief D; WikiSkill, arXiv 2608.27454, Alg. 1, fitted to ArchHub). Runs only on Run.

Three layers per skill, all inside the skill's own .archhub file (session_files owns it, so they follow the account):
  raw    append-only run traces (properties.skillImprove.raw);
  wiki   what broke, what worked, and every edit tried with its held-out score, kept or not (…wiki.patterns/impact);
  skill  the nodes themselves, changed only through the Approve card; a worse or equal edit is never kept.
The proposer reads the wiki; the skill under test never does (the paper's best ablation). No Codegraff code.
"""
from __future__ import annotations

import copy
import hashlib
import json
import time

KNOWLEDGE = 'skillImprove'
RAW_KEEP = 400      # shortcut: the newest traces are kept in the file; a trace store owner replaces this when one exists
SAMPLE_FAILING, SAMPLE_PASSING, TRACE_CHARS = 5, 3, 4000   # Alg. 1 step 3b, traces shortened for one free-route call


def _digest(document) -> str:
    return hashlib.sha256(json.dumps(document['nodes'], sort_keys=True, default=str).encode()).hexdigest()[:16]


def _nodes_digest(nodes) -> str:
    return hashlib.sha256(json.dumps(nodes, sort_keys=True, default=str).encode()).hexdigest()


def only_parameter_edits(document, nodes):
    """The candidate is the document changed only through apply_edit's rule (existing editable parameters, same
    types); anything else (a node added, removed, retyped or rewired) raises ValueError."""
    if not isinstance(nodes, list) or len(nodes) != len(document['nodes']):
        raise ValueError('The candidate adds or removes nodes.')
    allowed = {(row['node'], row['param']) for row in editable(document)}
    variant = document
    for old, new in zip(document['nodes'], nodes):
        if not isinstance(new, dict) or {k: v for k, v in old.items() if k != 'params'} \
                != {k: v for k, v in new.items() if k != 'params'} \
                or set(old.get('params') or {}) != set(new.get('params') or {}):
            raise ValueError('The candidate changes more than parameters.')
        for key, value in new['params'].items():
            if value != old['params'][key]:
                if (old['id'], key) not in allowed:
                    raise ValueError('The candidate changes a parameter the proposer may not edit.')
                variant = apply_edit(variant, {'node': old['id'], 'param': key, 'value': value})
    if variant['nodes'] != nodes:
        raise ValueError('The candidate is not the approved edit.')


def _passed(output, expect) -> bool:
    return str(expect).casefold() in json.dumps(output, default=str, ensure_ascii=False).casefold()


def split(cases):
    """Train on the even cases, judge on the odd ones (held out); one case is both."""
    return cases[0::2], cases[1::2] or cases[0::2]


def editable(document) -> list:
    """What the proposer may change: one existing parameter of one node (text, number or yes/no)."""
    return [{'node': node['id'], 'title': node.get('title') or node['type'], 'param': key, 'value': value}
            for node in document['nodes'] for key, value in (node.get('params') or {}).items()
            if type(value) in (str, int, float, bool)
            and key not in ('session_file', 'skill', 'setting', 'reference', 'kind', 'code')]  # these decide purity


def apply_edit(document, edit):
    variant = copy.deepcopy(document)
    node = next((n for n in variant['nodes'] if n['id'] == edit.get('node')), None)
    if node is None or edit.get('param') not in (node.get('params') or {}):
        raise ValueError('The edit names no parameter of this skill.')
    if not any(row['node'] == node['id'] and row['param'] == edit['param'] for row in editable(document)):
        raise ValueError('The edit names a parameter the proposer may not change.')
    old = node['params'][edit['param']]
    new = edit.get('value')
    if type(old) is bool and type(new) is not bool or type(old) is str and type(new) is not str \
            or type(old) in (int, float) and type(new) not in (int, float):
        raise ValueError('The edit changes the parameter type.')
    node['params'][edit['param']] = new
    return variant


def _parse(reply) -> dict:
    text = str(reply or '')
    start, end = text.find('{'), text.rfind('}')
    try:
        held = json.loads(text[start:end + 1]) if 0 <= start < end else {}
    except ValueError:
        held = {}
    return held if isinstance(held, dict) else {}


def _prompt(document, knowledge, sample) -> str:
    wiki = knowledge['wiki']
    rejected = [row for row in wiki['impact'] if row['decision'] == 'Rejected']
    return ('You improve one ArchHub skill. Propose ONE atomic edit to ONE parameter, or no_action.\n'
            'Do not repeat rejected approaches.\nReply with JSON only: {"note": "<what broke or worked, one line>", '
            '"node": "<node id>", "param": "<parameter>", "value": <new value>, "why": "<one line>"} '
            'or {"note": "...", "no_action": true}.\n\n'
            'Skill: ' + document['title'] + '\nParameters you may change:\n' + json.dumps(editable(document), ensure_ascii=False)
            + '\n\nWiki, patterns:\n' + '\n'.join('- ' + p for p in wiki['patterns'][-30:])
            + '\n\nRejected edits (keep away from these):\n' + json.dumps(rejected[-20:], ensure_ascii=False, default=str)
            + '\n\nRun traces:\n' + json.dumps(sample, ensure_ascii=False, default=str))


def improve(path, cases, *, read, write, run_case, propose, hold_card, card_status, card_detail=None,
            rounds=3, promote='Ask me', now=time.time):
    """One Run of the node. Returns ({'best': path, 'report': rows}, display).

    read/write: the session_files owner. run_case(document, inputs) -> output. propose(prompt) -> text (the model
    route). hold_card(title, detail) -> {'id', 'digest'}: an Approve card. card_status(id) -> its status.
    card_detail(id) -> the detail the card was asked with, read from the approval store (never the skill file).
    """
    if not isinstance(cases, list) or not cases or not all(isinstance(c, dict) and 'expect' in c for c in cases):
        raise ValueError('Wire cases: a list of {inputs, expect}.')
    if promote not in ('Ask me', 'Never'):
        raise ValueError('Promote is Ask me or Never.')
    document = read(path)
    knowledge = copy.deepcopy((document.get('properties') or {}).get(KNOWLEDGE) or {})
    knowledge.setdefault('raw', [])
    knowledge.setdefault('wiki', {'patterns': [], 'impact': []})
    report = []

    def save(nodes=None, note=''):
        current = read(path)
        if nodes is not None:
            current['nodes'] = nodes
        current.setdefault('properties', {})[KNOWLEDGE] = knowledge
        write(path, current, note)

    # An edit proposed by an earlier Run waits on its Approve card: Approve applies it, anything else drops it.
    held = knowledge.get('card')
    if held:
        status = card_status(held['id'])
        if status == 'pending':
            return {'best': str(path), 'report': [{'variant': 'proposed', 'decision': 'Waiting for your approval'}]}, \
                'Waiting for approval'
        candidate, knowledge['card'], knowledge['candidate'] = knowledge.get('candidate') or {}, None, None
        bound = (card_detail(held['id']) or {}) if card_detail and status in ('approved', 'releasing') else {}
        try:  # the nodes promoted are the nodes the card named, and still only parameter edits
            if not bound.get('promotes') or _nodes_digest(candidate.get('nodes')) != bound['promotes'] \
                    or candidate.get('digest') != bound['promotes']:
                raise ValueError('changed since its Approve card')
            only_parameter_edits(document, candidate['nodes'])
        except (ValueError, KeyError, TypeError) as unbound:
            if status in ('approved', 'releasing'):
                status = 'refused: ' + str(unbound)
        if status in ('approved', 'releasing') and candidate.get('base') == _digest(document):
            knowledge['previous'] = document['nodes']   # one step back stays in the file
            knowledge['wiki']['impact'].append({'at': now(), 'decision': 'Promoted', 'val': candidate.get('val')})
            save(candidate['nodes'], 'improved skill promoted on its Approve card')
            return {'best': str(path), 'report': [{'variant': 'promoted', 'score': candidate.get('val'),
                                                   'decision': 'Promoted'}]}, 'Promoted'
        knowledge['wiki']['impact'].append({'at': now(), 'decision': 'Not promoted', 'card': status})
        save(None, 'improved skill not promoted')
        return {'best': str(path), 'report': [{'variant': 'proposed', 'decision': 'Not promoted (' + str(status) + ')'}]}, \
            'Not promoted'

    train, val = split(cases)

    def score(variant, subset):
        traces, passed = [], 0
        for case in subset:
            started = now()
            try:
                output = run_case(variant, case.get('inputs') or {})
                ok = _passed(output, case['expect'])
            except Exception as failed:  # noqa: BLE001 - a failing case is a score and a trace, never a crash
                output, ok = {'error': str(failed)}, False
            passed += ok
            traces.append({'at': started, 'variant': _digest(variant), 'inputs': case.get('inputs'), 'expect': case['expect'],
                           'output': json.dumps(output, default=str, ensure_ascii=False)[:TRACE_CHARS], 'passed': ok,
                           'seconds': round(now() - started, 3)})
        knowledge['raw'] = (knowledge['raw'] + traces)[-RAW_KEEP:]
        return passed / len(subset), traces

    best_doc = document
    baseline, _ = score(document, val)
    best = baseline
    report.append({'variant': 'original', 'score': baseline, 'decision': 'Baseline'})
    for round_number in range(1, int(rounds) + 1):
        if best >= 1:
            break
        _, traces = score(best_doc, train)
        sample = [t for t in traces if not t['passed']][:SAMPLE_FAILING] + [t for t in traces if t['passed']][:SAMPLE_PASSING]
        edit = _parse(propose(_prompt(best_doc, knowledge, sample)))
        if edit.get('note'):
            knowledge['wiki']['patterns'].append(str(edit['note'])[:400])
        row = {'at': now(), 'round': round_number, 'edit': {k: edit.get(k) for k in ('node', 'param', 'value')},
               'why': str(edit.get('why') or '')[:400]}
        if edit.get('no_action') or not edit.get('node'):
            knowledge['wiki']['impact'].append({**row, 'decision': 'No action'})
            report.append({'variant': 'round %d' % round_number, 'score': best, 'decision': 'No action'})
            continue
        try:
            variant = apply_edit(best_doc, edit)
        except ValueError as refused:
            knowledge['wiki']['impact'].append({**row, 'decision': 'Rejected', 'reason': str(refused)})
            report.append({'variant': 'round %d' % round_number, 'score': None, 'decision': 'Rejected: ' + str(refused)})
            continue
        val_score, _ = score(variant, val)
        kept = val_score > best   # strict: an equal score keeps the last accepted version (the gate does real work)
        knowledge['wiki']['impact'].append({**row, 'val': val_score, 'best': best, 'decision': 'Accepted' if kept else 'Rejected'})
        report.append({'variant': 'round %d' % round_number, 'score': val_score, 'decision': 'Kept' if kept else 'Reverted'})
        if kept:
            best_doc, best = variant, val_score
    if best > baseline and promote == 'Ask me':
        promotes = _nodes_digest(best_doc['nodes'])
        card = hold_card('Replace skill "%s" with its improved version' % document['title'],
                         {'skill': str(path), 'held-out score before': baseline, 'after': best,
                          'edits': [r['edit'] for r in knowledge['wiki']['impact'][-int(rounds):] if r.get('decision') == 'Accepted'],
                          'promotes': promotes})
        knowledge['card'] = card
        knowledge['candidate'] = {'base': _digest(document), 'nodes': best_doc['nodes'], 'val': best, 'digest': promotes}
        report.append({'variant': 'best', 'score': best, 'decision': 'Waiting for your approval'})
    save(None, 'improve: traces and wiki recorded')
    return {'best': str(path), 'report': report}, '%d%% → %d%% on held-out cases' % (round(baseline * 100), round(best * 100))
