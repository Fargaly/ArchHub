"""Layout court: a screen that loses a dock, the strip or a working control fails the gate; no triage file can waive it.
Home is the exception the founder set on 2026-12-05 ("No panels on Home"): there a dock must be gone, and one drawn fails."""
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / '03.TOOLS' / 'tools' / 'real_app_check'))
import layout_court  # noqa: E402

DOCKS = [{'name': 'Fold the left dock to icons', 'cls': 'did-its-action'}, {'name': 'Fold the right dock to icons', 'cls': 'did-its-action'},
         {'name': 'River: Off', 'cls': 'did-its-action'}, {'name': 'ArchHub menu', 'design': 'header.mark', 'cls': 'opened-dialog-or-menu'}]


def crawl(folder: Path, rows, docks_drawn: bool, surface: str = 'Canvas'):
    folder.mkdir()
    image = Image.new('RGB', (1920, 1032), (14, 14, 17))
    if docks_drawn:
        draw = ImageDraw.Draw(image)
        for box in ((64, 88, 332, 1032), (1600, 88, 1920, 1032)):
            draw.rectangle(box, fill=(150, 150, 160))
    image.save(folder / 'shot.png')
    (folder / 'crawl.json').write_text(json.dumps({'all': [{'surface': surface, 'size': '1920x1032', 'shot': 'shot.png', 'rows': rows}]}), encoding='utf-8')
    return folder


def test_lost_docks_fail_and_kept_docks_pass(tmp_path):
    base = crawl(tmp_path / 'base', DOCKS, True)
    lost = layout_court.court(base, crawl(tmp_path / 'lost', DOCKS[3:], False), 20)
    assert not lost['pass']
    fails = '\n'.join(lost['fails'])
    for region in ('left dock', 'right dock', 'strip'):
        assert 'region lost: ' + region in fails
    assert 'band changed: left dock' in fails and 'element lost: River: Off' in fails
    kept = layout_court.court(base, crawl(tmp_path / 'kept', DOCKS, True), 20)
    assert kept['pass'], kept['fails']


def test_home_has_no_panels(tmp_path):
    base = crawl(tmp_path / 'base', DOCKS, True, 'Home')
    gone = layout_court.court(base, crawl(tmp_path / 'gone', DOCKS[2:], False, 'Home'), 20)
    assert gone['pass'], gone['fails']
    drawn = layout_court.court(base, crawl(tmp_path / 'drawn', DOCKS, True, 'Home'), 20)
    assert sorted(drawn['fails']) == ['Home|1920x1032: panel on Home: left dock', 'Home|1920x1032: panel on Home: right dock']
    strip_gone = layout_court.court(base, crawl(tmp_path / 'nostrip', DOCKS[3:], False, 'Home'), 20)
    assert 'Home|1920x1032: region lost: strip' in strip_gone['fails']


def test_landmarks_decide_regions_when_the_run_wrote_them(tmp_path):
    base = crawl(tmp_path / 'base', DOCKS, True)
    cand = crawl(tmp_path / 'cand', DOCKS, True)
    (cand / 'landmarks.json').write_text(json.dumps({'Canvas|1920x1032': {'header': [0, 0, 1920, 48], 'left dock': [64, 88, 268, 944], 'right dock': None, 'strip': [64, 48, 1536, 40]}}), encoding='utf-8')
    result = layout_court.court(base, cand, 20)
    assert result['fails'] == ['Canvas|1920x1032: region lost: right dock']
