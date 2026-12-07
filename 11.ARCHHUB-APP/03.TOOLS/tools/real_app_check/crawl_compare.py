"""Before/after: compare the everything crawl of the installed build with the crawl of a candidate.

    python -B 03.TOOLS/tools/real_app_check/crawl_compare.py <installed crawl.json> <candidate crawl.json> [--removed <json>] [--out <json>]

A control that worked on the installed build (did its action, opened a place, a dialog or a menu) fails the
candidate when, on the candidate, it is gone, raises an error, opens a retired standalone page, or is DEAD after a
baseline click with strong evidence (a place, a dialog or menu, a stubbed effect). Keys ignore counts in any digit
script; a control whose label changed is matched by its data-design marker and position, or by its toggle twin
(Fold/Open, Show/Hide). Present-but-unpressed rows (NOT-CLICKED, COVERED, NOT-FOUND) and a gone toast "Dismiss" are
listed as unexercised; DEAD after a weak baseline click or on a <select> is listed as unconfirmed, to replay. A surface
that opened on the installed build and does not open on the candidate fails it too. A control removed on purpose is
named in --removed ({"<key>": "<why>"}) and reported as removed, never silently. Exit 1 on any regression.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

WORKED = {'did-its-action', 'did-its-action(stubbed-effect)', 'opened-a-design-place', 'opened-dialog-or-menu'}
BROKEN = {'DEAD', 'error', 'opened-a-standalone-page', 'NOT-FOUND', 'COVERED'}
# The baseline click proved itself (a place, a dialog or menu, a stubbed effect); plain 'did-its-action' can be async noise.
STRONG = {'did-its-action(stubbed-effect)', 'opened-a-design-place', 'opened-dialog-or-menu'}
# Present but not pressed on the candidate (time bound, past the cap, covered, not findable at click time).
UNEXERCISED = {'NOT-CLICKED', 'COVERED', 'NOT-FOUND'}
TWINS = {'Fold': 'Open', 'Open': 'Fold', 'Show': 'Hide', 'Hide': 'Show'}


def norm(name: str) -> str:
    """Label without counts: digit runs in any script (Python's \\d is Unicode) and the crawl's '#' placeholder dropped."""
    return ' '.join(re.sub(r'\d+([.:,]\d+)*', ' ', str(name)).replace('#', ' ').split())


def norm_key(key: str) -> str:
    """A crawl key (surface|size|name|design|nth) with its name normalised, so --removed keys match either digit form."""
    try:
        surface, size, rest = key.split('|', 2)
        name, design, nth = rest.rsplit('|', 2)
    except ValueError:
        return key
    return '|'.join([surface, size, norm(name), design, nth])


def inventory(crawl: dict) -> tuple[dict, dict]:
    """Surfaces, and controls keyed surface|size|normalised name|design|nth (nth recounted over the normalised name)."""
    surfaces, controls = {}, {}
    for block in crawl.get('all', []):
        where = (block['surface'], block['size'])
        surfaces[where] = block.get('opened', True)
        seen, by_design = {}, {}
        for row in block.get('rows', []):
            if not row.get('name'):
                continue
            ident = (norm(row['name']), row.get('design') or '')
            seen[ident] = seen.get(ident, -1) + 1
            by_design[ident[1]] = by_design.get(ident[1], -1) + 1
            controls['|'.join([*where, *ident, str(seen[ident])])] = {**row, '_where': where, '_dnth': by_design[ident[1]]}
    return surfaces, controls


def counterpart(row: dict, after: dict) -> dict | None:
    """The same control under a changed label: same data-design marker at the same position, else its toggle twin."""
    where, design = row['_where'], row.get('design') or ''
    if design:
        for now in after.values():
            if now['_where'] == where and (now.get('design') or '') == design and now['_dnth'] == row['_dnth']:
                return now
    first, _, tail = norm(row['name']).partition(' ')
    if first in TWINS:
        return after.get('|'.join([*where, (TWINS[first] + ' ' + tail).strip(), design, '0']))
    return None


def compare(installed: dict, candidate: dict, removed: dict | None = None) -> dict:
    removed = {norm_key(k): v for k, v in (removed or {}).items()}
    before_surfaces, before = inventory(installed)
    after_surfaces, after = inventory(candidate)
    regressions, removed_on_purpose, fixed, unexercised, unconfirmed = [], [], [], [], []
    for where, opened in before_surfaces.items():
        if opened and not after_surfaces.get(where, False):
            regressions.append({'key': '|'.join(where), 'was': 'opened', 'now': 'surface gone' if where not in after_surfaces else 'does not open'})
    for key, row in before.items():
        if row.get('cls') not in WORKED:
            continue
        if key in removed:
            removed_on_purpose.append({'key': key, 'why': removed[key]})
            continue
        now = after.get(key) or counterpart(row, after)
        tags = (row.get('tag'), (now or {}).get('tag'))
        if now is None:
            if not after_surfaces.get(row['_where']):
                continue  # the lost surface is reported above
            if norm(row['name']) == 'Dismiss':
                unexercised.append({'key': key, 'was': row['cls'], 'now': 'gone', 'why': 'dismiss of a transient toast'})
            else:
                regressions.append({'key': key, 'was': row['cls'], 'now': 'gone'})
        elif now.get('cls') in WORKED:
            continue
        elif now.get('cls') in UNEXERCISED:
            unexercised.append({'key': key, 'was': row['cls'], 'now': now['cls'], 'why': now.get('why') or ''})
        elif now.get('cls') == 'DEAD' and (row['cls'] not in STRONG or 'SELECT' in tags):
            unconfirmed.append({'key': key, 'was': row['cls'], 'now': 'DEAD', 'shot': now.get('shot', ''),
                                'why': 'select opens a native dropdown' if 'SELECT' in tags else 'baseline evidence was weak'})
        elif now.get('cls') == 'already-here':
            # The candidate crawl stood on that place already (Home on Home, the open tab); replay it from elsewhere.
            unconfirmed.append({'key': key, 'was': row['cls'], 'now': 'already-here', 'why': 'already the current place on the candidate'})
        else:
            regressions.append({'key': key, 'was': row['cls'], 'now': now['cls'], 'why': now.get('why') or now.get('status') or '', 'shot': now.get('shot', '')})
    for key, row in after.items():
        if row.get('cls') in WORKED and before.get(key, {}).get('cls') in BROKEN:
            fixed.append({'key': key, 'was': before[key]['cls'], 'now': row['cls']})
    return {'pass': not regressions, 'controls_installed': len(before), 'controls_candidate': len(after),
            'worked_installed': sum(r.get('cls') in WORKED for r in before.values()),
            'worked_candidate': sum(r.get('cls') in WORKED for r in after.values()),
            'regressions': regressions, 'removed_on_purpose': removed_on_purpose, 'fixed': fixed,
            'unexercised': unexercised, 'unconfirmed_replay': unconfirmed}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('installed', type=Path)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('--removed', type=Path, help='JSON {"<control key>": "<why it was removed on purpose>"}')
    parser.add_argument('--out', type=Path)
    args = parser.parse_args(argv)
    read = lambda path: json.loads(path.read_text(encoding='utf-8'))
    result = compare(read(args.installed), read(args.candidate), read(args.removed) if args.removed else None)
    if args.out:
        args.out.write_text(json.dumps(result, indent=1), encoding='utf-8')
    print('BEFORE/AFTER %s: installed %d controls (%d worked), candidate %d controls (%d worked), %d regressions, %d removed on purpose, %d fixed, %d unexercised, %d unconfirmed (replay)'
          % ('PASS' if result['pass'] else 'FAIL', result['controls_installed'], result['worked_installed'], result['controls_candidate'],
             result['worked_candidate'], len(result['regressions']), len(result['removed_on_purpose']), len(result['fixed']),
             len(result['unexercised']), len(result['unconfirmed_replay'])))
    for row in result['regressions']:
        print('REGRESSION %s: was %s, now %s %s' % (row['key'], row['was'], row['now'], row.get('why', '')))
    return 0 if result['pass'] else 1


if __name__ == '__main__':
    sys.exit(main())
