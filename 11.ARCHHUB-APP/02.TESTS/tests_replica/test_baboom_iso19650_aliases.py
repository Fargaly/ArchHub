"""BABOOM standard search: an ISO 19650:2018 term and its ISO/DIS 19650 draft term find the same passage."""
import json

from nodelang import baboom_standard


def test_2018_and_draft_terms_find_the_same_passage(tmp_path):
    path = tmp_path / 'index.json'
    path.write_text(json.dumps({'chunks': [
        {'id': 'STD-10', 'title': 'BIM execution plan', 'head': 'Model breakdown', 'href': 'bep.html',
         'text': 'The BEP sets the model breakdown and the file strategy.'},
        {'id': 'STD-20', 'title': 'Delivery schedule', 'head': 'Containers', 'href': 'ips.html',
         'text': 'The information production schedule lists every container and its milestone.'},
        {'id': 'STD-30', 'title': 'Rights', 'head': 'Licence', 'href': 'ipr.html',
         'text': 'IPR stays with the author; the client gets a licence.'}]}), encoding='utf-8')
    index = baboom_standard.Index(path)
    for old, new in [('BEP', 'information production plan'), ('MIDP', 'IPS'), ('TIDP', 'information production schedule')]:
        for strict in (False, True):
            a, b = index.search(old, 1, strict=strict), index.search(new, 1, strict=strict)
            assert a and b and a[0]['href'] == b[0]['href'], (old, new, strict)
    assert [c['href'] for c in index.search('EIR', 3, strict=False)] == []  # IPR (property rights) is not an EIR
