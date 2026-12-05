"""Full node self-test (node_selftest.py): grading of individual tests and a
whole run without live probes."""
from datetime import datetime

import node_selftest as st

VALID = {st.PASS, st.MARGINAL, st.FAIL, st.INFO, st.SKIP}


def _ctx(nodes, **extra):
    ctx = {'name': next(iter(nodes)), 'nodes': nodes, 'now': datetime.now(), 'live_on': False, 'live_skip': 'off',
           'live': {n: {} for n in nodes}, 'link_live': {}, 'ssh_radio': {}, 'ssh_node': {}, 'rf_good': {},
           'infra': set(), 'tags': {}, 'links': []}
    ctx.update(extra)
    return ctx


def test_ten_mhz_shown_as_twenty_is_not_a_mismatch():
    node = {'rf_status': 'on', 'rf_frequency': '5860', 'rf_chanbw': 10.0}
    ctx = _ctx({'x': node}, ssh_radio={'x': [{'type': 'IBSS', 'frequency': 5860, 'width': 20, 'timestamp': 't'}]})
    assert st.t_radio_running(ctx, 'x')['status'] == st.PASS
    ctx['ssh_radio']['x'][0]['frequency'] = 5910  # fell back to an old channel
    r = st.t_radio_running(ctx, 'x')
    assert r['status'] == st.FAIL and '5910' in r['value']
    node2 = {'rf_status': 'on', 'rf_frequency': '5660', 'rf_chanbw': 40.0}
    ctx = _ctx({'y': node2}, ssh_radio={'y': [{'type': 'IBSS', 'frequency': 5660, 'width': 20, 'timestamp': 't'}]})
    assert st.t_radio_running(ctx, 'y')['status'] == st.FAIL  # 40 MHz saved, 20 running


def test_noht_rule():
    sq = {'rf_status': 'on', 'model': 'MikroTik SXTsq 5 ac (RBSXTsqG-5acD)', 'rf_mode': 'adhoc', 'rf_chanbw': 10.0}
    ctx = _ctx({'sq': sq}, rf_good={'sq': 1})
    assert st.t_radio_noht(ctx, 'sq')['status'] == st.MARGINAL
    sq['rf_chanbw'] = 40.0
    assert st.t_radio_noht(ctx, 'sq')['status'] == st.PASS
    lb = {'rf_status': 'on', 'model': 'Ubiquiti LiteBeam AC Gen2', 'rf_mode': 'adhoc', 'rf_chanbw': 10.0}
    assert st.t_radio_noht(_ctx({'lb': lb}), 'lb')['status'] == st.PASS


def test_band_uses_the_real_forty_mhz_span():
    dish = {'rf_status': 'on', 'rf_frequency': '5660', 'rf_chanbw': 40.0}  # ch 132 + 136 = 5650-5690
    r = st.t_radio_band(_ctx({'d': dish}), 'd')
    assert r['status'] == st.PASS and r['value'] == '5650-5690 MHz'
    edge = {'rf_status': 'on', 'rf_frequency': '5920', 'rf_chanbw': 20.0}
    assert st.t_radio_band(_ctx({'e': edge}), 'e')['status'] == st.FAIL


def test_live_cable_ping_grades():
    link = {'peer': 'sec', 'kind': 'cable'}
    ctx = _ctx({'hub': {}}, live_on=True, link_live={'sec': {'lping': {'avg': 1.2, 'loss': 0.0}}})
    assert st.t_link_ping(ctx, link)['status'] == st.PASS
    ctx['link_live']['sec']['lping'] = {'avg': 12.0, 'loss': 0.0}
    assert st.t_link_ping(ctx, link)['status'] == st.MARGINAL
    ctx['link_live']['sec']['lping'] = {'avg': None, 'loss': 100.0}
    assert st.t_link_ping(ctx, link)['status'] == st.FAIL
    ctx['link_live']['sec']['lping'] = None
    assert st.t_link_ping(ctx, link)['status'] == st.FAIL
    radio = {'peer': 'sec', 'kind': 'radio'}
    ctx['link_live']['sec']['lping'] = {'avg': 12.0, 'loss': 0.0}
    assert st.t_link_ping(ctx, radio)['status'] == st.PASS


def test_snr_grades_hot_weak_and_imbalance():
    link = {'peer': 'b', 'kind': 'radio', 'out': {'snr': 45, 'rev_snr': 25}, 'in': None}
    res = {r['name']: r for r in st.t_link_snr(_ctx({'a': {}}), link)}
    assert res['SNR: a hears b']['status'] == st.MARGINAL      # too loud
    assert res['SNR: b hears a']['status'] == st.PASS
    assert res['SNR balance']['status'] == st.FAIL             # 20 dB apart
    assert 'raise a' in res['SNR balance']['fix']


def test_whole_run_without_live_probes(mesh):
    mesh.node('hub', ip='10.0.0.1', model='MikroTik hAP ac3', firmware_version='4.26.10.0', rf_status='off')
    mesh.node('sec', ip='10.0.0.2', model='Ubiquiti Rocket 5AC Lite', firmware_version='4.26.10.0',
              rf_status='on', rf_frequency='5860', rf_chanbw=10.0, rf_mode='adhoc', lat=42.0, lon=-91.6)
    mesh.node('cli', ip='10.0.0.3', model='Ubiquiti LiteBeam AC Gen2', firmware_version='20261201-c3fb154b',
              rf_status='on', rf_frequency='5860', rf_chanbw=10.0, rf_mode='adhoc', lat=42.1, lon=-91.6)
    mesh.link('hub', 'sec', link_type='DtD')
    mesh.link('sec', 'cli', link_type='RF', snr=28, rev_snr=27, quality=95)
    r = st.run('sec', live=False)
    assert not r.get('error')
    kinds = [s['kind'] for s in r['sections']]
    assert kinds.count('node') == 1 and kinds.count('link') == 2 and kinds.count('neighbour') == 2
    every = [x for s in r['sections'] for x in s['results']]
    assert every and all(x['status'] in VALID for x in every)
    assert {'reach.ping', 'link.live_ping'} <= {x['test'] for x in every if x['status'] == st.SKIP}
    fw = next(x for x in every if x['test'] == 'sys.firmware' and x['subject'] == 'sec')
    assert 'cli' in fw['detail'] or fw['status'] in (st.INFO, st.PASS)
    nightly = next(x for x in every if x['test'] == 'sys.firmware' and x['subject'] == 'cli')
    assert nightly['status'] in (st.INFO, st.MARGINAL)
    assert r['summary']['overall'] in (st.PASS, st.MARGINAL, st.FAIL)
    assert st.run('nope', live=False)['error']


def test_catalog_lists_every_test_with_a_scope():
    cat = st.catalog()
    assert len(cat) >= 30
    assert all(t['scope'] in ('node', 'link', 'mesh') and t['group'] for t in cat)
    assert len({t['id'] for t in cat}) == len(cat)


def test_one_run_per_node_at_a_time(mesh):
    mesh.node('n1', ip='10.0.0.9')
    st._running.add('n1')
    try:
        assert st.run('n1', live=False)['busy']
    finally:
        st._running.discard('n1')
    assert not st.run('n1', live=False).get('error')
