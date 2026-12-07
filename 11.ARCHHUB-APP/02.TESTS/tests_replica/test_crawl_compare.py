"""Before/after compare: what worked on the installed build must still work on the candidate."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('crawl_compare', ROOT / '03.TOOLS/tools/real_app_check/crawl_compare.py')
crawl_compare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(crawl_compare)


def crawl(*blocks):
    return {'all': [{'surface': s, 'size': '1920x1032', 'rows': rows, **extra} for s, rows, extra in blocks]}


def row(name, cls, **more):
    return {'name': name, 'design': '', 'nth': 0, 'cls': cls, **more}


def test_a_control_that_worked_and_now_is_dead_or_gone_fails_the_candidate():
    installed = crawl(('Settings:This PC', [row('Show all', 'opened-dialog-or-menu'), row('Check all', 'did-its-action'), row('Retry', 'DEAD')], {}))
    candidate = crawl(('Settings:This PC', [row('Show all', 'DEAD')], {}))
    result = crawl_compare.compare(installed, candidate)
    assert not result['pass']
    assert {(r['key'].split('|')[2], r['now']) for r in result['regressions']} == {('Show all', 'DEAD'), ('Check all', 'gone')}


def test_same_behaviour_with_changed_counts_passes_and_a_fix_is_reported():
    installed = crawl(('Home', [row('3 need you', 'opened-a-design-place'), row('Open', 'DEAD')], {}))
    candidate = crawl(('Home', [row('4 need you', 'opened-a-design-place'), row('Open', 'did-its-action')], {}))
    result = crawl_compare.compare(installed, candidate)
    assert result['pass'] and len(result['fixed']) == 1


def test_a_removal_on_purpose_is_reported_not_failed_and_a_lost_surface_fails():
    installed = crawl(('Settings:This PC', [row('Updates & About', 'opened-dialog-or-menu')], {}), ('Workspaces', [row('Open', 'did-its-action')], {}))
    candidate = crawl(('Settings:This PC', [], {}), ('Workspaces', [], {'opened': False}))
    key = 'Settings:This PC|1920x1032|Updates & About||0'
    result = crawl_compare.compare(installed, candidate, {key: 'design: no inline page in The app'})
    assert [r['key'] for r in result['removed_on_purpose']] == [key]
    assert [r['now'] for r in result['regressions']] == ['does not open']


def test_the_command_line_exits_nonzero_on_a_regression(tmp_path, capsys):
    (tmp_path / 'a.json').write_text(json.dumps(crawl(('Canvas', [row('Run', 'did-its-action(stubbed-effect)')], {}))), encoding='utf-8')
    (tmp_path / 'b.json').write_text(json.dumps(crawl(('Canvas', [row('Run', 'error')], {}))), encoding='utf-8')
    assert crawl_compare.main([str(tmp_path / 'a.json'), str(tmp_path / 'b.json'), '--out', str(tmp_path / 'r.json')]) == 1
    assert 'REGRESSION Canvas|1920x1032|Run||0: was did-its-action(stubbed-effect), now error' in capsys.readouterr().out
    assert json.loads((tmp_path / 'r.json').read_text(encoding='utf-8'))['pass'] is False


def test_a_previously_working_menu_action_skipped_fails_and_unpressed_is_listed_unexercised():
    installed = crawl(('Canvas', [row('ArchHub menu > App health', 'opened-dialog-or-menu')], {}))
    result = crawl_compare.compare(installed, crawl(('Canvas', [row('ArchHub menu > App health', 'SKIPPED')], {})))
    assert [detail['now'] for detail in result['regressions']] == ['SKIPPED']
    for classification in ('NOT-CLICKED', 'COVERED', 'NOT-FOUND'):
        result = crawl_compare.compare(installed, crawl(('Canvas', [row('ArchHub menu > App health', classification)], {})))
        assert result['pass'] and [detail['now'] for detail in result['unexercised']] == [classification]


def test_counts_in_any_digit_script_and_changed_labels_match_the_same_control():
    installed = crawl(('Settings:Projects', [row('3 wait for you', 'did-its-action'), row('Changed', 'opened-a-design-place'),
                                             row('1 working · 0 idle', 'opened-a-design-place', design='header.running'),
                                             row('Fold Map', 'did-its-action'), row('Dismiss', 'did-its-action')], {}))
    candidate = crawl(('Settings:Projects', [row('٣ wait for you', 'did-its-action'), row('Changed ٤', 'opened-a-design-place'),
                                             row('No agents are running.', 'opened-a-design-place', design='header.running'),
                                             row('Open Map', 'did-its-action')], {}))
    result = crawl_compare.compare(installed, candidate)
    assert result['pass'], result['regressions']
    assert [r['why'] for r in result['unexercised']] == ['dismiss of a transient toast']
    assert crawl_compare.norm('Accent #3d4') == crawl_compare.norm('Accent #d#')


def test_dead_after_weak_or_select_baseline_is_unconfirmed_but_dead_after_strong_evidence_fails():
    installed = crawl(('Settings:Account', [row('Account', 'did-its-action'), row('Which project', 'opened-dialog-or-menu', tag='SELECT'),
                                            row('Team', 'opened-dialog-or-menu')], {}))
    candidate = crawl(('Settings:Account', [row('Account', 'DEAD'), row('Which project', 'DEAD', tag='SELECT'), row('Team', 'DEAD')], {}))
    result = crawl_compare.compare(installed, candidate)
    assert [r['key'].split('|')[2] for r in result['unconfirmed_replay']] == ['Account', 'Which project']
    assert [(r['key'].split('|')[2], r['now']) for r in result['regressions']] == [('Team', 'DEAD')]


FIXTURES = ROOT / '02.TESTS/tests_replica/fixtures/crawl_compare'


def test_the_427baf02_crawls_replayed_keep_only_the_unexplained_rows_once_the_removals_are_named():
    """Trimmed copies of the e988 PROOF crawl pairs (installed 0377f10 vs candidate 427baf02) and their triage A keys."""
    result = {}
    for name in ('matched-v2', 'crawl'):
        fixture = json.loads((FIXTURES / f'427baf02-{name}.json').read_text(encoding='utf-8'))
        assert len(crawl_compare.compare(fixture['installed'], fixture['candidate'])['regressions']) >= len(fixture['removed'])
        result[name] = crawl_compare.compare(fixture['installed'], fixture['candidate'], fixture['removed'])
        assert len(result[name]['removed_on_purpose']) == len(fixture['removed'])
    assert len(result['matched-v2']['removed_on_purpose']) == 12
    # Left on the matched pair: "N more" (Models card) scrolled below the fold; the crawler lists in-viewport controls only.
    assert [r['key'] for r in result['matched-v2']['regressions']] == ['Settings:Agents|1920x1032|more||0']
    # Left on the unmatched pair: the candidate Canvas opened a 70-node task-file view, not the baseline's bare graph.
    assert len(result['crawl']['regressions']) == 21
    assert sum(r['key'].startswith('Canvas|1920x1032|') for r in result['crawl']['regressions']) == 17


def test_a_real_regression_still_fails_on_the_replayed_crawl():
    """RED: the candidate truly loses a control whose baseline click opened a dialog, with no marker or toggle twin left."""
    fixture = json.loads((FIXTURES / '427baf02-matched-v2.json').read_text(encoding='utf-8'))
    for block in fixture['candidate']['all']:
        if (block['surface'], block['size']) == ('Settings:Account', '1920x1032'):
            block['rows'] = [r for r in block['rows'] if r.get('name') != 'Docs']
    result = crawl_compare.compare(fixture['installed'], fixture['candidate'], fixture['removed'])
    assert not result['pass']
    assert ('Settings:Account|1920x1032|Docs||0', 'opened-a-design-place', 'gone') in [(r['key'], r['was'], r['now']) for r in result['regressions']]


def test_already_here_on_the_candidate_is_replayed_not_failed():
    installed = crawl(('Settings:Account', [row('Account', 'opened-a-design-place')], {}))
    candidate = crawl(('Settings:Account', [row('Account', 'already-here')], {}))
    result = crawl_compare.compare(installed, candidate)
    assert result['pass'], result['regressions']
    assert [r['why'] for r in result['unconfirmed_replay']] == ['already the current place on the candidate']
