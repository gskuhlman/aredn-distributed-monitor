"""NM5PB CommDeck log collector pull (syslog_rx.pull_commdeck)."""

from datetime import datetime

import syslog_rx

NOW = datetime(2026, 11, 29, 9, 40, 0)
LOGS = {'count': 3, 'logs': [
    {'timestamp': '2026-11-29T09:38:30-06:00', 'hostname': 'W0GQ-COL-RKT-S', 'ip': '10.1.1.1',
     'message': "netifd: Network device 'lan3' link is down"},
    {'timestamp': '2026-11-29T09:38:31-06:00', 'hostname': 'W0GQ-COL-RKT-S', 'ip': '10.1.1.1',
     'message': 'kernel: [1.2] Out of memory: Killed process 12 (dnsmasq)'},
    {'timestamp': '2026-11-29T15:38:18-06:00', 'hostname': 'KF0JCL-QTH', 'ip': '10.1.1.2',
     'message': 'dropbear[123]: Child connection from 10.42.92.116:4000'},
]}


class _Resp:
    def raise_for_status(self):
        pass

    def json(self):
        return LOGS


class _Session:
    def get(self, url, timeout=None):
        assert url.endswith('/api/ops/logs')
        return _Resp()


def test_pull_parses_and_dedupes(mesh):
    assert syslog_rx.pull_commdeck(NOW, _Session()) == 3
    assert syslog_rx.pull_commdeck(NOW, _Session()) == 0
    rows = {r['program']: r for r in syslog_rx.query(source='commdeck', limit=10)['messages']}
    assert rows['netifd']['node_name'] == 'w0gq-col-rkt-s' and rows['netifd']['severity'] == 4
    assert rows['kernel']['severity'] == 3
    d = rows['dropbear']
    assert d['pid'] == 123 and d['severity'] == 6 and d['message'].startswith('Child connection')
    # A node clock running ahead keeps its own time but is filed under our receive time.
    assert d['node_time'][11:16] != d['received_at'][11:16] and d['received_at'] == '2026-11-29 09:40:00'
    assert syslog_rx.status()['commdeck']['fetched'] == 3


def test_pull_failure_is_reported(mesh):
    class Bad:
        def get(self, *a, **k):
            raise OSError('no route')
    assert syslog_rx.pull_commdeck(NOW, Bad()) == 0
    assert 'no route' in syslog_rx.status()['commdeck']['error']
