"""MAC-only neighbours (mac_identity.py), Mesh Health finding times
(finding_times.py) and the Links page site fields."""

from datetime import datetime, timedelta

import database
import finding_times
import mac_identity


def test_brief_lists_peers_and_previous_name(mesh):
    mesh.node('w0gq-col-rkt-e')
    mesh.link('w0gq-col-rkt-e', 'mac-e43883b67aad', both=False, mac_address='e4:38:83:b6:7a:ad')
    # Same MAC was named before (now removed).
    mesh.link('w0gq-col-rkt-e', 'kj0dx-qth-ub', both=False, mac_address='e4:38:83:b6:7a:ad', status='removed')
    info = mac_identity.brief()['mac-e43883b67aad']
    assert info['peers'] == ['w0gq-col-rkt-e']
    assert info['probably'] == 'kj0dx-qth-ub'
    assert info['label'] == 'mac-e43883b67aad [w0gq-col-rkt-e]'
    assert mac_identity.label('w0gq-col-rkt-e') == 'w0gq-col-rkt-e'


def test_identify_blocked_and_prefix(mesh):
    mesh.node('w0gq-col-rkt-s', lqm_user_blocks='DC:9F:DB:08:44:32')
    mesh.node('other', model='Ubiquiti NanoStation 5AC')
    mesh.link('w0gq-col-rkt-s', 'mac-dc9fdb084432', both=False, mac_address='dc:9f:db:08:44:32')
    mesh.link('w0gq-col-rkt-s', 'other', both=False, mac_address='dc:9f:db:11:22:33')
    ident = mac_identity.identify('mac-dc9fdb084432')
    assert ident['blocked_by'] == ['w0gq-col-rkt-s']
    assert ident['probably'] is None
    assert ident['prefix_models'] == {'Ubiquiti NanoStation 5AC': ['other']}
    assert any('Blocked on purpose' in h for h in ident['hints'])


def test_tunnel_guess_needs_same_reporter_and_never_names_a_peer(mesh):
    mac = '00:00:ac:1f:01:4a'
    mesh.link('ke9fcx-hapaclite1', 'mac-0000ac1f014a', link_type='Wireguard', both=False, mac_address=mac)
    # Another hub reused the tunnel address for a different node, and the peer itself.
    mesh.link('hub-b', 'someone-else', link_type='Wireguard', both=False, mac_address=mac)
    mesh.link('hub-c', 'ke9fcx-hapaclite1', link_type='Wireguard', both=False, mac_address=mac)
    assert mac_identity.brief()['mac-0000ac1f014a']['probably'] is None
    mesh.link('ke9fcx-hapaclite1', 'w9pvr-vpn', link_type='Wireguard', both=False, mac_address=mac, status='removed')
    assert mac_identity.brief()['mac-0000ac1f014a']['probably'] == 'w9pvr-vpn'
    assert any('tunnel peer' in h for h in mac_identity.identify('mac-0000ac1f014a')['hints'])


def test_node_api_and_nodes_list_carry_identity(mesh):
    import app as app_module
    mesh.node('w0gq-col-rkt-e')
    mesh.link('w0gq-col-rkt-e', 'mac-e43883b67aad', both=False, mac_address='e4:38:83:b6:7a:ad')
    client = app_module.app.test_client()
    data = client.get('/api/node/mac-e43883b67aad').get_json()
    assert data['identity']['peers'] == ['w0gq-col-rkt-e']
    full = client.get('/api/nodes/full/mac-e43883b67aad').get_json()
    assert full['identity']['mac'] == 'e4:38:83:b6:7a:ad'
    row = next(n for n in client.get('/api/nodes/all').get_json() if n['name'] == 'mac-e43883b67aad')
    assert row['mac_peers'] == ['w0gq-col-rkt-e']


def test_rf_links_api_has_sites(mesh):
    import app as app_module
    for n in ('w0gq-col-rkt-w', 'w0gq-mmc-sq-2col', 'ka0ies-square-one'):
        mesh.node(n)
    mesh.infra('w0gq-col-rkt-w', 'COL')
    mesh.infra('w0gq-mmc-sq-2col', 'MMC')
    mesh.link('w0gq-col-rkt-w', 'ka0ies-square-one')
    links = app_module.app.test_client().get('/api/rf-stats/links').get_json()
    row = next(l for l in links if l['source_node'] == 'w0gq-col-rkt-w')
    assert row['source_site'] == 'COL' and row['source_site_name'] == 'Collins Tower'
    assert row['target_site'] is None


def test_finding_times_keep_start_and_restart_after_gap(mesh):
    t0 = datetime(2026, 11, 28, 7, 0, 0)
    f = lambda: [{'category': 'link', 'nodes': ['b', 'a'], 'severity': 'warning'}]
    first = finding_times.stamp(f(), now=t0)[0]
    assert first['first_seen'] == '2026-11-28 07:00:00'
    later = finding_times.stamp(f(), now=t0 + timedelta(minutes=30))[0]
    assert later['first_seen'] == '2026-11-28 07:00:00' and later['last_seen'] == '2026-11-28 07:30:00'
    read = finding_times.stamp(f(), record=False)[0]
    assert read['last_seen'] == '2026-11-28 07:30:00'
    back = finding_times.stamp(f(), now=t0 + timedelta(hours=3))[0]
    assert back['first_seen'] == '2026-11-28 10:00:00'


def test_health_check_reports_times(mesh):
    import mesh_diagnostics
    mesh.node('col-w', rf_frequency='5920', rf_chanbw=20)
    report = mesh_diagnostics.run_health_check(hours=24)
    found = [x for x in report['findings'] if x['category'] == 'band_edge']
    assert found and found[0]['first_seen'] and found[0]['last_seen']
    assert 'node_labels' in report


def test_low_mcs_legacy_rate_does_not_crash(mesh):
    """A rate matching no 802.11n/ac rate (legacy frames, basis 'nearest')
    used to raise "cannot access local variable 'm'" and kill the rate check."""
    import prom_source
    import prom_watch
    mesh.node('a', rf_chanbw=20)
    mesh.node('b', rf_chanbw=20)
    prom_source.ensure_tables()
    now = datetime.now()
    with database.get_connection() as conn:
        for i in range(4):
            t = (now - timedelta(minutes=10 * i)).strftime('%Y-%m-%d %H:%M:%S')
            conn.execute('INSERT INTO prom_station_samples (node_name, timestamp, mac, peer, tx_rate) VALUES (?, ?, ?, ?, ?)',
                         ('a', t, 'aa:bb:cc:dd:ee:ff', 'b', 6e6))
            conn.execute('INSERT INTO prom_lqm_samples (node_name, timestamp, peer, snr) VALUES (?, ?, ?, ?)',
                         ('a', t, 'b', 35))
        out = prom_watch.low_mcs_for_snr(conn, now)
    row = next(r for r in out if r['node'] == 'a')
    assert row['basis'] == 'nearest' and row['mcs'] == row['per_stream'] == 0


def _weak_pair(mesh):
    mesh.node('w0aa-col-rkt-s', lat=42.0, lon=-91.6, rf_frequency='5910', rf_chanbw=20, rf_status='on')
    mesh.node('k9zz-far', lat=42.2, lon=-91.6, rf_frequency='5910', rf_chanbw=20, rf_status='on')
    mesh.link('w0aa-col-rkt-s', 'k9zz-far', 'RF', quality=40, snr=9)


def test_link_findings_carry_times_and_ignore_number_changes(mesh):
    import link_diagnostics
    _weak_pair(mesh)
    d = link_diagnostics.diagnose_pair('w0aa-col-rkt-s', 'k9zz-far')
    timed = [f for f in d['findings'] if f['severity'] in ('critical', 'warning')]
    assert timed and all(f.get('first_seen') for f in timed)
    key = finding_times.link_key(('k9zz-far', 'w0aa-col-rkt-s'))
    assert key({'category': 'ping', 'title': 'Pings are slow (130.7 ms)'}) == \
        key({'category': 'ping', 'title': 'Pings are slow (131 ms)'})
    # A 7-day look only reads.
    week = link_diagnostics.diagnose_pair('w0aa-col-rkt-s', 'k9zz-far', hours=168)
    assert any(f.get('first_seen') for f in week['findings'])


def test_recheck_endpoint_rediagnoses_without_gateway(mesh, monkeypatch):
    import app as app_module
    import gateway
    _weak_pair(mesh)
    monkeypatch.setattr(gateway, 'is_reachable', lambda: False)
    data = app_module.app.test_client().post('/api/rf-stats/recheck/w0aa-col-rkt-s/k9zz-far?hours=24').get_json()
    assert data['steps'][0]['step'] == 'Starting node' and not data['steps'][0]['ok']
    assert data['diagnosis']['pair'] == ['w0aa-col-rkt-s', 'k9zz-far']


def test_recheck_all_and_issue_counts(mesh, monkeypatch):
    import app as app_module
    import gateway
    _weak_pair(mesh)
    monkeypatch.setattr(gateway, 'is_reachable', lambda: False)
    client = app_module.app.test_client()
    data = client.post('/api/rf-stats/recheck-all').get_json()
    assert [s['step'] for s in data['steps']] == ['Starting node', 'Diagnose']
    counts = data['issues']['k9zz-far|w0aa-col-rkt-s']
    assert counts['critical'] + counts['warning'] > 0 and counts['checked']
    assert client.get('/api/rf-stats/issues').get_json() == data['issues']
