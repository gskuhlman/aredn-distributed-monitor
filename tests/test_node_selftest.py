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


def test_radio_firmware_added_in_overlay_fails():
    f = '/lib/firmware/ath10k/QCA4019/hw1.0/firmware-5.bin'
    stock = ('ath10k_ahb a800000.wifi: firmware ver 10.4-3.6-00140 api 5 features no-p2p\n'
             f'd569  {f}\nsize {f} 583344\noverlay {f}\n')
    ctx = _ctx({'sq': {}}, ssh_status={'sq': {}}, radiofw={'sq': {'timestamp': 't', 'text': stock}})
    r = st.t_radio_fwfile(ctx, 'sq')
    assert r['status'] == st.FAIL and r['value'] == '10.4-3.6-00140' and f'rm /overlay/upper{f}' in r['fix']
    ctx['radiofw']['sq']['text'] = f'firmware ver 10.4-ddwrt-4019-tW-13-7768 api 5\nd091  {f}\nsize {f} 564868\n'
    assert st.t_radio_fwfile(ctx, 'sq')['status'] == st.PASS
    assert st.t_radio_fwfile(_ctx({'x': {}}, ssh_status={}), 'x') is None          # not read over SSH
    assert st.t_radio_fwfile(_ctx({'x': {}}, ssh_status={'x': {}}), 'x')['status'] == st.SKIP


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


def test_runs_are_stored_with_changes_since_the_last(mesh):
    import selftest_history as sh
    mesh.node('n2', ip='10.0.0.8')
    first = st.run('n2', live=False)
    assert first['run_id'] and first['previous'] is None and first['changes'] == []
    second = st.run('n2', live=False)
    assert second['previous']['id'] == first['run_id'] and second['changes'] == []
    assert sh.latest('n2')['run_id'] == second['run_id']
    assert [h['id'] for h in sh.history('n2')] == [second['run_id'], first['run_id']]
    g = sh.grid(['n2'])
    assert g['nodes'][0]['run']['id'] == second['run_id'] and g['nodes'][0]['worse'] == 0


def test_diff_finds_worse_and_better():
    import selftest_history as sh

    def run(statuses):
        return {'sections': [{'kind': 'node', 'subject': 'x', 'results': [
            {'test': t, 'name': t, 'status': s, 'value': None} for t, s in statuses.items()]}]}
    old = run({'a': 'pass', 'b': 'fail', 'c': 'info', 'd': 'marginal'})
    new = run({'a': 'fail', 'b': 'pass', 'c': 'skip', 'e': 'marginal'})
    ch = {c['test']: c for c in sh.diff(old, new)}
    assert ch['a']['worse'] and ch['a']['before'] == 'pass'
    assert not ch['b']['worse'] and ch['b']['after'] == 'pass'
    assert 'c' not in ch                      # info -> skip is not graded
    assert ch['e']['before'] is None and ch['e']['worse']
    assert ch['d']['after'] == 'gone' and not ch['d']['worse']
    assert sh.diff(None, new) == []


def test_ethernet_grades():
    ctx = _ctx({'r': {}}, eth={'r': {
        'eth0': {'best': 1000, 'first24': {'rx_crc_errors': 0, 'carrier_changes': 1, 'rx_errors': 0},
                 'last': {'carrier': 1, 'speed': 1000, 'duplex': 'full', 'rx_crc_errors': 0, 'carrier_changes': 1,
                          'rx_errors': 0}},
        'lan2': {'best': 10, 'first24': None,
                 'last': {'carrier': 1, 'speed': 10, 'duplex': 'full', 'rx_crc_errors': 0, 'carrier_changes': 1}},
        'lan3': {'best': None, 'first24': None, 'last': {'carrier': 0}},
        'lan4': {'best': 1000, 'first24': {'rx_crc_errors': 10, 'carrier_changes': 1},
                 'last': {'carrier': 1, 'speed': 1000, 'duplex': 'half', 'rx_crc_errors': 50, 'carrier_changes': 1}}}})
    res = {r['name']: r for r in st.t_sys_ethernet(ctx, 'r')}
    assert res['Ethernet eth0']['status'] == st.PASS
    assert res['Ethernet lan2']['status'] == st.FAIL and '10 Mb/s' in res['Ethernet lan2']['detail']
    assert res['Ethernet lan3']['status'] == st.INFO
    assert res['Ethernet lan4']['status'] == st.FAIL and '40 CRC' in res['Ethernet lan4']['detail']
    assert st.t_sys_ethernet(_ctx({'q': {}}, eth={}), 'q') is None


def test_ack_window_stretched_by_a_far_neighbour():
    node = {'rf_status': 'on'}
    ctx = _ctx({'s': node}, ssh_settings={'s': {'coverage_m': 114750, 'distance_m': 160934}}, rf_longest={'s': 6169})
    r = st.t_radio_distance(ctx, 's')
    assert r['status'] == st.MARGINAL and 'wrong location' in r['detail']
    ctx['ssh_settings']['s']['coverage_m'] = 6750
    assert st.t_radio_distance(ctx, 's')['status'] == st.PASS
    ctx['ssh_settings']['s']['coverage_m'] = 3000
    assert 'shorter' in st.t_radio_distance(ctx, 's')['detail']


def test_tunnel_and_services_and_plan():
    link = {'peer': 't', 'kind': 'tunnel'}
    ctx = _ctx({'a': {}}, tunnel={'t': [{'up': 1, 'lq': 100, 'ping_ms': 40}] * 9 + [{'up': 0}]})
    assert st.t_link_tunnel(ctx, link)['status'] == st.FAIL  # down now
    ctx['tunnel']['t'][-1] = {'up': 1, 'lq': 100, 'ping_ms': 40}
    assert st.t_link_tunnel(ctx, link)['status'] == st.PASS
    assert st.t_link_tunnel(ctx, {'peer': 't', 'kind': 'cable'}) is None
    ctx = _ctx({'a': {}}, services={'a': [{'service_name': 'cam', 'alarm': 1, 'ok': 0, 'checks': 4, 'oks': 1},
                                          {'service_name': 'web', 'alarm': 0, 'ok': 1, 'checks': 4, 'oks': 4}]})
    res = {r['name']: r['status'] for r in st.t_sys_services(ctx, 'a')}
    assert res == {'Service cam': st.FAIL, 'Service web': st.PASS}
    ctx = _ctx({'a': {}}, plan={'a': [{'kind': 'azimuth', 'target': '43', 'matches': False, 'now': '135°'},
                                      {'kind': 'manual', 'target': 'lower TX power', 'note': 'x'}]})
    assert [r['status'] for r in st.t_plan_pending(ctx, 'a')] == [st.MARGINAL, st.INFO]


def test_hop_check_reports_the_lossy_segment():
    ctx = _ctx({'a': {}}, live_on=True, hop_loss={'hops': [
        {'name': 'gw', 'monitor': {'loss': 0}}, {'name': 'col', 'monitor': {'loss': 30}}],
        'verdict': {'status': 'marginal', 'segment': ['gw', 'col'], 'text': 'Loss starts at col.'}})
    r = st.t_reach_hops(ctx, 'a')
    assert r['status'] == st.MARGINAL and r['value'] == 'gw → col'
    ctx['hop_loss'] = None
    assert st.t_reach_hops(ctx, 'a')['status'] == st.PASS
