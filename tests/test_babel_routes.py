"""Babel route costs into a node (babel_routes.py): parsing the mesh page and
trackers, and working out next hops and totals from refmetrics."""
import babel_routes as br


def test_parse_etx_mesh_page():
    html = 'var mesh={hosts:{},etx:[["10.0.0.1",0],["10.0.0.2",352],],services:{}};'
    assert br.parse_etx(html) == {'10.0.0.1': 0, '10.0.0.2': 352}
    assert br.parse_etx('<html>no data</html>') is None


def test_parse_links_falls_back_when_lqm_blocks():
    si = {'lqm': {'info': {'trackers': {
        'a': {'hostname': 'Node-A', 'type': 'RF', 'rxcost': 256, 'txcost': 512, 'metric': 516, 'routable': True},
        'b': {'hostname': 'node-b', 'type': 'DtD', 'rxcost': 96, 'txcost': 96, 'metric': None, 'routable': False},
        'c': {'hostname': 'node-c', 'type': 'Wireguard', 'rxcost': 65535, 'txcost': 65535, 'metric': None}}}}}
    links = br.parse_links(si)
    assert links['node-a']['cost'] == 516 and links['node-a']['type'] == 'RF'
    assert links['node-b']['cost'] == 96 and links['node-b']['routable'] and not links['node-b']['lqm_routable']
    assert not links['node-c']['routable'] and links['node-c']['type'] == 'TUNNEL'


def L(cost, t='RF'):
    return {'type': t, 'cost': cost, 'routable': True}


def test_resolve_next_hops_totals_and_alternatives():
    # D <- lb (RF 516) <- qth (DtD 96) <- prox (tunnel 206)
    # D <- sib (DtD 96) <- bb (RF 256) <- eoc (RF 448) <- prox (tunnel 225)
    pages = {
        'd': {'ref': None, 'links': {'lb': L(516), 'sib': L(96, 'DTD')}},
        'lb': {'ref': 0, 'links': {'d': L(516), 'qth': L(96, 'DTD')}},
        'qth': {'ref': 516, 'links': {'lb': L(96, 'DTD'), 'prox': L(206, 'TUNNEL')}},
        'sib': {'ref': 0, 'links': {'d': L(96, 'DTD'), 'bb': L(256)}},
        'bb': {'ref': 96, 'links': {'sib': L(256), 'eoc': L(448)}},
        'eoc': {'ref': 352, 'links': {'bb': L(448), 'prox': L(225, 'TUNNEL')}},
        'prox': {'ref': 800, 'links': {'qth': L(206, 'TUNNEL'), 'eoc': L(225, 'TUNNEL')}},
    }
    rows = {r['node']: r for r in br.resolve('d', pages)}
    assert rows['lb']['cost'] == 516 and rows['lb']['via'] == 'd'
    assert rows['qth']['cost'] == 612 and rows['qth']['via'] == 'lb'
    assert rows['bb']['cost'] == 352 and rows['eoc']['cost'] == 800
    # prox advertises 800 from its next hop: that is eoc, not the cheaper qth.
    p = rows['prox']
    assert p['via'] == 'eoc' and p['cost'] == 1025 and not p['approx']
    assert p['alternatives'][0]['via'] == 'qth' and p['alternatives'][0]['cost'] == 818
    # split horizon: lb's route goes via d, qth's via lb -> lb lists no alternative via qth
    assert all(a['via'] != 'qth' for a in rows['lb']['alternatives'])


def test_resolve_marks_drifted_costs_approximate():
    pages = {
        'lb': {'ref': 0, 'links': {'d': L(684)}},
        'qth': {'ref': 512, 'links': {'lb': L(96, 'DTD')}},   # lb's cost moved 512 -> 684 between reads
    }
    rows = {r['node']: r for r in br.resolve('d', pages)}
    assert rows['qth']['via'] == 'lb' and rows['qth']['approx'] and rows['qth']['cost'] == 608
    assert not rows['lb']['approx']


def test_vantage_nodes_bfs_with_monitor_path():
    g = {'d': {'a', 'b'}, 'a': {'d', 'c'}, 'b': {'d'}, 'c': {'a', 'e'}, 'e': {'c', 'f'}, 'f': {'e'}}
    depth = br.vantage_nodes('d', g, extra=['m'])
    assert depth['a'] == 1 and depth['c'] == 2 and depth['e'] == 3 and 'f' not in depth
    assert 'm' in depth and depth['m'] is None
