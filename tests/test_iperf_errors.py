"""iPerf failures keep the node's reason, a 'busy' server gets one kill=1 retry,
and a test that fails one way only (the other way works) raises one warning."""

import capacity
import rf_stats

BUSY = '<html><head><title>SERVER BUSY</title></head><body><pre>iperf server is busy</pre></body></html>'
OK = ('<html><head><title>SUCCESS</title></head><body><pre>Client: a\nServer: b\n'
      '[  5]   0.00-10.00  sec  43.2 MBytes  36.2 Mbits/sec    0   sender\n</pre></body></html>')


class _Resp:
    status_code = 200

    def __init__(self, text):
        self.text = text


def _fake(monkeypatch, pages):
    urls = []

    def get(url, timeout=None):
        urls.append(url)
        return _Resp(pages.pop(0))
    monkeypatch.setattr(rf_stats.requests, 'get', get)
    return urls


def test_busy_server_is_retried_with_kill(mesh, monkeypatch):
    urls = _fake(monkeypatch, [BUSY, OK])
    r = rf_stats.run_iperf_test('10.0.0.2', source_node_ip='10.0.0.1', source_node_name='a', target_node_name='b')
    assert r['tx_mbps'] == 36.2 and 'kill=1' in r['note']
    assert 'kill=1' not in urls[0] and 'kill=1' in urls[1]
    assert rf_stats.last_iperf_error() is None


def test_still_busy_keeps_the_reason(mesh, monkeypatch):
    mesh.node('a', ip='10.0.0.1')
    mesh.node('b', ip='10.0.0.2')
    _fake(monkeypatch, [BUSY, BUSY])
    assert rf_stats.run_iperf_test('10.0.0.2', source_node_ip='10.0.0.1', target_node_name='b') is None
    assert rf_stats.last_iperf_error() == 'server busy (still after kill=1 retry)'
    capacity.record('a', 'b', None)
    assert mesh.sql('SELECT error FROM iperf_results')[0]['error'] == 'server busy (still after kill=1 retry)'


def test_one_way_failure_warns_once(mesh):
    mesh.node('a')
    mesh.node('b')
    capacity.record('b', 'a', {'tx_mbps': 36.0})
    for _ in range(5):
        capacity.record('a', 'b', None, error='server busy')
    rows = mesh.sql("SELECT node_name, details FROM events WHERE event_type = 'iperf_one_way_failing'")
    assert len(rows) == 1 and rows[0]['node_name'] == 'a' and 'server busy' in rows[0]['details']


def test_both_ways_failing_is_not_one_way(mesh):
    for _ in range(4):
        capacity.record('a', 'b', None, error='server busy')
        capacity.record('b', 'a', None, error='client web page timed out')
    assert not mesh.sql("SELECT 1 FROM events WHERE event_type = 'iperf_one_way_failing'")
