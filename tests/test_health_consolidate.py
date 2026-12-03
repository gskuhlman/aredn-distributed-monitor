"""Mesh Health: several findings on one node pair become one finding."""
from mesh_diagnostics import consolidate_pairs, CATEGORY_LABELS


def f(sev, cat, nodes, title, first='2026-12-01 00:00:00', last='2026-12-03 00:00:00'):
    return {'severity': sev, 'category': cat, 'category_label': CATEGORY_LABELS.get(cat, cat),
            'title': title, 'nodes': nodes, 'subject': ' ↔ '.join(nodes), 'detail': 'd ' + title,
            'recommendation': 'fix ' + title, 'evidence': {}, 'first_seen': first, 'last_seen': last}


def test_pair_findings_combined_at_worst_severity():
    items = [
        f('critical', 'packet_loss', ['kf9mt', 'col-s'], 'loss kf9mt → col-s', first='2026-11-30 10:00:00'),
        f('critical', 'packet_loss', ['col-s', 'kf9mt'], 'loss col-s → kf9mt'),
        f('critical', 'voip', ['col-s', 'kf9mt'], 'mos col-s → kf9mt', last='2026-12-03 01:00:00'),
        f('warning', 'snr_imbalance', ['kf9mt', 'col-s'], 'snr'),
        f('warning', 'topology', ['col-s'], 'single point'),
        f('warning', 'packet_loss', ['a', 'b'], 'lone'),
    ]
    out = consolidate_pairs(items)
    assert len(out) == 3
    combined = out[0]
    assert combined['severity'] == 'critical'
    assert combined['category'] == 'link_combined'
    assert len(combined['causes']) == 4
    assert [c['severity'] for c in combined['causes']] == ['critical'] * 3 + ['warning']
    assert set(combined['categories']) == {'packet_loss', 'voip', 'snr_imbalance'}
    assert combined['first_seen'] == '2026-11-30 10:00:00'
    assert combined['last_seen'] == '2026-12-03 01:00:00'
    assert '4 related problems' in combined['title']
    assert {x['title'] for x in out[1:]} == {'single point', 'lone'}


def test_warning_only_pair_combined_as_warning():
    out = consolidate_pairs([f('warning', 'retries', ['x', 'y'], 'r1'), f('warning', 'retries', ['y', 'x'], 'r2')])
    assert len(out) == 1 and out[0]['severity'] == 'warning' and len(out[0]['causes']) == 2


def test_snr_imbalance_names_both_radios():
    from mesh_diagnostics import _Findings, _check_link_pairs
    f = _Findings()
    # col-w hears sq at 48 dB; sq hears col-w at only 30 dB, so col-w's signal is the weak one.
    rf = {('col-w', 'sq'): {'status': 'good', 'snr': 48, 'rev_snr': 30, 'link_type': 'RF'}}
    _check_link_pairs(f, rf, {}, {'col-w', 'sq'}, set())
    x = next(i for i in f.items if i['category'] == 'snr_imbalance')
    assert 'col-w transmitting with less power than sq' in x['detail']
    assert 'raise col-w or lower sq' in x['recommendation']
