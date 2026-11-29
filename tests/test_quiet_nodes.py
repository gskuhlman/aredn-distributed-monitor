"""Quiet nodes (node tag `quiet`): their alarms stay off the Status page and
the live displays; nothing else changes."""

from datetime import datetime, timedelta

import boards
import database
import mesh_diagnostics
import tape
import uptime


def _setup(mesh):
    mesh.node('kf9mt-home', rf_frequency='5920', rf_chanbw=20)      # band-edge warning
    mesh.node('w0gq-col-rkt-s', rf_frequency='5920', rf_chanbw=20)
    mesh.infra('w0gq-col-rkt-s', 'COL')
    database.set_node_tag('kf9mt-home', 'quiet', True)


def test_quiet_rule():
    q = {'a'}
    assert database.quiet_finding(['a'], q) and database.quiet_finding(['a', 'b'], q)
    assert not database.quiet_finding(['b'], q) and not database.quiet_finding(['a', 'b', 'c'], q)
    assert database.quiet_finding(['a'], q) and not database.quiet_finding([], q)


def test_mesh_health_hides_quiet_findings_only_when_asked(mesh):
    _setup(mesh)
    names = lambda r: {n for x in r['findings'] if x['category'] == 'band_edge' for n in x['nodes']}
    shown = mesh_diagnostics.run_health_check(hours=24, hide_quiet=True)
    assert 'kf9mt-home' not in names(shown) and 'w0gq-col-rkt-s' in names(shown)
    assert shown['quiet_hidden'] >= 1
    assert 'kf9mt-home' in names(mesh_diagnostics.run_health_check(hours=24))


def test_api_mesh_health_hides_by_default(mesh):
    import app as app_module
    _setup(mesh)
    c = app_module.app.test_client()
    nodes = lambda d: {n for x in d['findings'] for n in x['nodes']}
    assert 'kf9mt-home' not in nodes(c.get('/api/reports/mesh-health?hours=24').get_json())
    assert 'kf9mt-home' in nodes(c.get('/api/reports/mesh-health?hours=24&quiet=show').get_json())
    assert c.get('/api/nodes/quiet').get_json() == {'nodes': ['kf9mt-home']}


def test_ticker_tape_and_uptime_leave_quiet_nodes_out(mesh):
    _setup(mesh)
    now = datetime.now()
    t = (now - timedelta(minutes=5)).strftime('%Y-%m-%d %H:%M:%S')
    for node, details in (('kf9mt-home', 'Node went quiet'), ('w0gq-col-rkt-s', 'RF link to kf9mt-home: dropped'),
                          ('w0gq-col-rkt-s', 'Noise up 8 dB')):
        database.log_event('node_inactive', node, details, 'warning')
    texts = [i['text'] for i in boards.ticker(limit=20)['items']]
    assert any('Noise up' in x for x in texts)
    assert not any('kf9mt-home' in x for x in texts)
    with database.get_connection() as conn:
        for n in ('kf9mt-home', 'w0gq-col-rkt-s'):
            conn.execute('INSERT INTO node_health_history (node_name, timestamp, reachable) VALUES (?, ?, 1)', (n, t))
    rep = tape.report(hours=24, hide_quiet=True)
    assert [n['name'] for n in rep['nodes']] == ['w0gq-col-rkt-s'] and rep['quiet_hidden'] == 1
    assert len(tape.report(hours=24)['nodes']) == 2
    up = uptime.report(now - timedelta(hours=24), now, hide_quiet=True)
    assert 'kf9mt-home' not in [n['name'] for n in up['nodes']]
