"""Layout court: no screen may lose a region, panel, button, row or section the last good build or the design had.

    python -B 03.TOOLS/tools/real_app_check/layout_court.py <baseline crawl dir> <candidate crawl dir> --band-limit 20 [--design <dir>] [--out <json>]

The release gate's crawl_compare lists every lost control, but a person could triage a lost dock as an "approved
removal" and call the gate PASS (81342e1: Home lost both docks and the strip, 66 rows waived, gate PASS). This court has
no waiver file. Per screen (surface and size, from each crawl.json) it checks:

1. Regions: the app's fixed layout regions (header, rail, left dock, right dock, strip) present on the baseline must
   be present on the candidate. Presence comes from landmarks.json when the run wrote one ({"<surface>|<size>":
   {"<region>": [x, y, w, h] or null}}), else from the crawl rows that only exist inside that region.
2. Elements: every baseline control that worked (crawl_compare's WORKED set) is still on the candidate under the same
   or a counterpart key; a lost one is a FAIL here, whatever any triage says.
3. Pixels: at 1920x1032 the fixed bands (header, rail, left dock, right dock) of the candidate's base shot are compared
   with the baseline's; a band whose mean absolute grey difference (0-255) passes --band-limit fails. The gate passes 20:
   the same layout with other data reads 0-17 (427baf0 vs 81342e1 Canvas), a lost dock 30.
   With --design, the Home and Canvas shots are also compared with the design's shots and the score is reported.

Exit 1 on any FAIL. Pillow is the only dependency.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

sys.path.insert(0, str(Path(__file__).resolve().parent))
from crawl_compare import WORKED, counterpart, inventory  # noqa: E402

# Region: crawl control names that only exist inside it (any one present = region present).
REGION_ROWS = {
    'left dock': re.compile(r'^(Fold the left dock|Open the left dock|(Workshop|Library|Map): drag onto a panel)'),
    'right dock': re.compile(r'^(Fold the right dock|Open the right dock|(Inspector|Properties): drag onto a panel)'),
    'strip': re.compile(r'^(River: |This PC$|Customise Home$|Session history$)|^(Save|Automate|Run all|Run · needs Approve)$'),
}
# Bands at 1920x1032 (x0, y0, x1, y1): fixed chrome that a design change in the centre never moves.
BANDS = {'header': (0, 0, 1920, 48), 'rail': (0, 48, 64, 1032), 'left dock': (64, 88, 332, 1032), 'right dock': (1600, 88, 1920, 1032)}
DESIGN_SCREENS = {'Home': 'design_Home.png', 'Canvas': 'design_Canvas.png'}
# Founder 2026-12-05 "No panels on Home": Home is the blocks only; a dock on Home fails, a dock gone from Home is right.
DOCKS = ('left dock', 'right dock')


def dockless(where: tuple) -> bool:
    return where[0] == 'Home'


def read(folder: Path) -> tuple[dict, dict, dict]:
    crawl = json.loads((folder / 'crawl.json').read_text(encoding='utf-8'))
    marks = folder / 'landmarks.json'
    return crawl, {(b['surface'], b['size']): b for b in crawl.get('all', [])}, json.loads(marks.read_text(encoding='utf-8')) if marks.exists() else {}


def regions(block: dict, marks: dict) -> set[str]:
    key = block['surface'] + '|' + block['size']
    if key in marks:
        return {name for name, box in marks[key].items() if box}
    names = [r.get('name') or '' for r in block.get('rows', [])]
    found = {region for region, pattern in REGION_ROWS.items() if any(pattern.search(n) for n in names)}
    if any((r.get('design') or '').startswith('header.') for r in block.get('rows', [])):
        found.add('header')
    return found


def band_diff(a: Path, b: Path, box: tuple) -> float:
    with Image.open(a) as x, Image.open(b) as y:
        x, y = x.convert('L'), y.convert('L')
        if x.size != y.size:
            y = y.resize(x.size)
        return round(ImageStat.Stat(ImageChops.difference(x.crop(box), y.crop(box))).mean[0], 1)


def court(base_dir: Path, cand_dir: Path, band_limit: float, design_dir: Path | None = None) -> dict:
    base, base_blocks, base_marks = read(base_dir)
    cand, cand_blocks, cand_marks = read(cand_dir)
    _, before = inventory(base)
    _, after = inventory(cand)
    screens, fails = [], []
    for where, block in base_blocks.items():
        if not block.get('rows') and where not in base_marks:
            continue  # the baseline never drew this screen
        row = {'screen': '|'.join(where), 'fail': []}
        now = cand_blocks.get(where)
        if now is None:
            row['fail'].append('screen gone')
        else:
            row['regions_baseline'] = sorted(regions(block, base_marks))
            row['regions_candidate'] = sorted(regions(now, cand_marks))
            need = set(row['regions_baseline']) - (set(DOCKS) if dockless(where) else set())
            row['fail'] += ['region lost: ' + r for r in sorted(need - set(row['regions_candidate']))]
            if dockless(where):
                row['fail'] += ['panel on Home: ' + r for r in DOCKS if r in row['regions_candidate']]
            in_dock = lambda r: dockless(where) and any(REGION_ROWS[d].search(r.get('name') or '') for d in DOCKS)
            lost = [k for k, r in before.items() if r['_where'] == where and r.get('cls') in WORKED and k not in after and counterpart(r, after) is None and not in_dock(r)]
            row['elements_lost'] = len(lost)
            row['fail'] += ['element lost: ' + k.split('|', 2)[2] for k in lost]
            if where[1] == '1920x1032' and block.get('shot') and now.get('shot'):
                a, b = base_dir / block['shot'], cand_dir / now['shot']
                if a.exists() and b.exists():
                    row['bands'] = {name: band_diff(a, b, box) for name, box in BANDS.items() if not (dockless(where) and name in DOCKS)}
                    row['fail'] += ['band changed: %s %.1f > %.1f' % (n, v, band_limit) for n, v in row['bands'].items() if v > band_limit]
                    if design_dir and where[0] in DESIGN_SCREENS and (design_dir / DESIGN_SCREENS[where[0]]).exists():
                        row['design_diff'] = {n: band_diff(design_dir / DESIGN_SCREENS[where[0]], b, box) for n, box in BANDS.items()}
        row['verdict'] = 'FAIL' if row['fail'] else 'PASS'
        fails += [row['screen'] + ': ' + f for f in row['fail']]
        screens.append(row)
    return {'pass': not fails, 'screens': screens, 'fails': fails, 'band_limit': band_limit}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('baseline', type=Path)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('--band-limit', type=float, required=True)
    parser.add_argument('--design', type=Path)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding='utf-8')
    result = court(args.baseline, args.candidate, args.band_limit, args.design)
    if args.out:
        args.out.write_text(json.dumps(result, indent=1), encoding='utf-8')
    for row in result['screens']:
        print('%s %s regions %s bands %s lost %s' % (row['verdict'], row['screen'], row.get('regions_candidate'), row.get('bands', '-'), row.get('elements_lost', '-')))
    for line in result['fails']:
        print('FAIL ' + line)
    print('LAYOUT COURT %s: %d screens, %d failures' % ('PASS' if result['pass'] else 'FAIL', len(result['screens']), len(result['fails'])))
    return 0 if result['pass'] else 1


if __name__ == '__main__':
    sys.exit(main())
