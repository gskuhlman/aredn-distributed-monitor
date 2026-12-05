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
