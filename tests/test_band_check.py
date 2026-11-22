"""Band edges (band_check.py): channels past a ham band edge, the real span of
40 MHz channels, and where the check shows up (Mesh Health, node span, API)."""

import band_check
import database
import infra_audit
import mesh_diagnostics


def test_true_span_rules():
    assert band_check.true_span(5920, 20) == (5910, 5930)
    assert band_check.true_span(5840, 10) == (5835, 5845)
    # AREDN 40 MHz: listed frequency is the lower half, centre 10 MHz up.
    assert band_check.true_span(5660, 40) == (5650, 5690)
    assert band_check.true_span(5745, 80) == (5735, 5815)
    assert band_check.true_span(5825, 80) == (5815, 5895)
    # A measured centre always wins.
    assert band_check.true_span(5660, 40, 5650) == (5630, 5670)
    assert band_check.true_span(5745, None) == (5735, 5755)  # width unknown: 20 assumed


def test_check_span_edges():
    assert band_check.check_span(5650, 5690, 5660) is None
    assert band_check.check_span(5905, 5925, 5915) is None  # exactly at the edge is inside
    over = band_check.check_span(5910, 5930, 5920)
    assert over['above_mhz'] == 5 and over['below_mhz'] == 0 and over['band'] == '5 cm'
    assert '6 GHz' in over['text']
    under = band_check.check_span(5640, 5660, 5650)
    assert under['below_mhz'] == 10 and 'TDWR' in under['text']
    assert band_check.check_span(2440, 2460, 2450)['above_mhz'] == 10  # 13 cm edge
    assert band_check.check_span(5170, 5190, 5180) is None  # Part 15 WiFi, not a ham radio


def test_out_of_band_lists_only_recent_transmitting_radios(mesh):
    mesh.node('col-w', rf_frequency='5920', rf_chanbw=20)
    mesh.node('col-mmc', rf_frequency='5660', rf_chanbw=40)
    mesh.node('off-radio', rf_frequency='5920', rf_chanbw=20, rf_status='off')
    mesh.node('old', rf_frequency='5920', rf_chanbw=20, is_active=0, last_seen='2020-01-01 00:00:00')
    names = [r['name'] for r in band_check.out_of_band()]
    assert names == ['col-w']
    assert [r['name'] for r in band_check.out_of_band(include_inactive=True)] == ['col-w', 'old']


def test_node_span_and_mesh_health_warning(mesh):
    mesh.node('col-w', rf_frequency='5920', rf_chanbw=20)
    mesh.node('ok', rf_frequency='5900', rf_chanbw=20)
    info = infra_audit.rf_span_info(database.get_node('col-w'))
    assert info['high'] == 5930 and info['out_of_band']['above_mhz'] == 5 and info['part15_note']
    assert infra_audit.rf_span_info(database.get_node('ok'))['out_of_band'] is None
    report = mesh_diagnostics.run_health_check(hours=24)
    found = [f for f in report['findings'] if f['category'] == 'band_edge']
    assert [f['nodes'] for f in found] == [['col-w']]
    assert found[0]['severity'] == 'warning'


def test_api_band_check(mesh):
    import app as app_module
    mesh.node('col-w', rf_frequency='5920', rf_chanbw=20)
    data = app_module.app.test_client().get('/api/band-check').get_json()
    assert data['count'] == 1 and data['radios'][0]['name'] == 'col-w'
    assert 'Part 15' in data['note']


def test_planner_and_channel_map_use_aredn_layout():
    import channel_map
    import channel_planner as cp
    assert cp._span(5660, 40) == (5650, 5690)
    assert cp._gap((5660, 40), (5700, 20)) == 0          # 5690 meets 5690
    cands = cp._candidates((5650, 5925), [40])
    assert (5660.0, 40.0) in cands and (5865.0, 40.0) in cands   # ch 132, 173
    assert (5670.0, 40.0) not in cands                     # ch 134 is not a 40 MHz start
    assert all(lo >= 5650 and hi <= 5925 for lo, hi in (cp._span(*c) for c in cands))
    assert (5920.0, 20.0) not in cp._candidates((5650, 5925), [20])
    r = {'frequency': 5660.0, 'chanbw': 40}
    channel_map._apply_span(r)
    assert (r['low'], r['high'], r['outside_ham']) == (5650, 5690, False)
    assert band_check.valid_primary(5745, 80) and not band_check.valid_primary(5765, 80)
