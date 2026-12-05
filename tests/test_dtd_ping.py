"""Cable (DtD) link pings from the router end (dtd_ping.py)."""
import dtd_ping
import gateway
import rf_stats


def _cables(mesh):
    for n, ip in (('hub', '10.0.0.1'), ('s1', '10.0.0.2'), ('s2', '10.0.0.3'), ('s3', '10.0.0.4'),
                  ('pa', '10.0.0.5'), ('pb', '10.0.0.6')):
        mesh.node(n, ip=ip)
    for s in ('s1', 's2', 's3'):
        mesh.link('hub', s, link_type='DtD')
    mesh.link('pb', 'pa', link_type='DtD')
    mesh.link('s3', 'pa', link_type='RF')  # radio rows are not cable pairs


def test_pairs_ping_from_the_router_end(mesh):
    _cables(mesh)
    pairs = dtd_ping.cable_pairs()
    assert pairs == [('hub', 's1'), ('hub', 's2'), ('hub', 's3'), ('pa', 'pb')]


def test_round_records_and_counts_no_answer_as_lost(mesh, monkeypatch):
    _cables(mesh)
    monkeypatch.setattr(gateway, 'is_reachable', lambda: True)
    monkeypatch.setattr(gateway, 'failure_is_ours', lambda: False)
    calls = []

    def fake(target, source_node_ip=None):
        calls.append((source_node_ip, target))
        return None if target == '10.0.0.4' else {'min': 0.9, 'avg': 1.1, 'max': 1.4, 'loss': 0.0, 'jitter': 0.2}
    monkeypatch.setattr(rf_stats, 'ping_via_aredn', fake)
    assert dtd_ping.run_round() == 4
    assert ('10.0.0.1', '10.0.0.2') in calls and ('10.0.0.5', '10.0.0.6') in calls
    hist = dtd_ping.history('hub')
    assert set(hist) == {'s1', 's2', 's3'}
    assert hist['s3'][0]['loss'] == 100.0 and hist['s1'][0]['avg'] == 1.1
    # The far end sees the same rows.
    assert dtd_ping.history('s2')['hub'][0]['from'] == 'hub'
    s = dtd_ping.summary('hub', 's3')
    assert s['samples'] == 1 and s['total_loss'] == 1 and s['avg_ms'] is None


def test_round_skips_when_off_the_mesh(mesh, monkeypatch):
    _cables(mesh)
    monkeypatch.setattr(gateway, 'is_reachable', lambda: False)
    monkeypatch.setattr(gateway, 'unreachable_message', lambda: 'off mesh')
    assert dtd_ping.run_round() == 0
    assert dtd_ping.history('hub') == {}


def test_cable_alarm_after_two_bad_rounds_and_clears(mesh):
    import database
    from datetime import datetime, timedelta
    t0 = datetime(2026, 12, 5, 12, 0)
    good = {'min': 0.9, 'avg': 1.1, 'max': 1.4, 'loss': 0.0}
    bad = {'min': 0.9, 'avg': 1.1, 'max': 9, 'loss': 40.0}
    assert dtd_ping.evaluate([('hub', 's1', bad)], t0) == []
    ev = dtd_ping.evaluate([('hub', 's1', None)], t0 + timedelta(minutes=5))
    assert [e[0] for e in ev] == ['cable_link_poor'] and 'Cable link to s1' in ev[0][2]
    assert dtd_ping.alarms()[0]['target_node'] == 's1'
    assert dtd_ping.evaluate([('hub', 's1', good)], t0 + timedelta(minutes=10)) == []
    ev = dtd_ping.evaluate([('hub', 's1', good)], t0 + timedelta(minutes=15))
    assert [e[0] for e in ev] == ['cable_link_ok'] and dtd_ping.alarms() == []
    with database.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM events WHERE event_type LIKE 'cable_link%'").fetchone()[0] == 2


def test_judge_slow_cable():
    assert 'ms average' in dtd_ping.judge({'avg': 35.0, 'loss': 0.0})
    assert dtd_ping.judge({'avg': 1.2, 'loss': 0.0}) is None
