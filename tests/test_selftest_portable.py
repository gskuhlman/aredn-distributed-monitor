"""Self-test sys.location: a node tagged Portable isn't asked for a location."""

from collections import defaultdict

import node_selftest


def _ctx(tags=()):
    t = defaultdict(set)
    t['k1aa-kit'].update(tags)
    node = {'lat': None, 'lon': None, 'rf_status': 'on', 'antenna_height': 2000, 'antenna_desc': 'sector'}
    return {'nodes': {'k1aa-kit': node}, 'tags': t}


def test_fixed_node_without_location_is_flagged():
    r = node_selftest.t_sys_location(_ctx(), 'k1aa-kit')
    assert r['status'] == 'marginal' and 'no location' in r['value']


def test_portable_node_skips_location_but_keeps_mistyped_height():
    r = node_selftest.t_sys_location(_ctx({'portable'}), 'k1aa-kit')
    assert 'no location' not in r['value'] and 'mistyped' in r['value']
    ctx = _ctx({'portable'})
    ctx['nodes']['k1aa-kit']['antenna_height'] = 3
    r = node_selftest.t_sys_location(ctx, 'k1aa-kit')
    assert r['status'] == 'pass' and 'portable' in r['value']
