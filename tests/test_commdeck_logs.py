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


def _rec(i, host='W0GQ-MMC-AC2', sev=3, msg='Out of memory'):
    return {'id': i, 'received_at': '2026-11-29T15:00:0%d.000000+00:00' % (i % 10),
            'timestamp': '2026-11-29T15:00:0%d.000000+00:00' % (i % 10), 'hostname': host, 'ip': None,
            'sender_ip': '10.204.160.33', 'facility': 'kern', 'severity': sev, 'program': 'kernel',
            'pid': None, 'message': f'{msg} {i}'}


class _ApiSession:
    def __init__(self, pages, status=200):
        self.pages, self.status, self.calls = list(pages), status, []

    def get(self, url, params=None, timeout=None, verify=None, headers=None):
        self.calls.append(dict(params or {}, verify=verify, auth=(headers or {}).get('Authorization')))
        sess = self

        class R:
            status_code = sess.status

            def raise_for_status(self):
                pass

            def json(self):
                return sess.pages.pop(0)
        return R()


def _secrets(tmp_path, monkeypatch):
    import config
    (tmp_path / 'token').write_text('secret-token\n')
    (tmp_path / 'mesh.crt').write_text('-----BEGIN CERTIFICATE-----\n')
    monkeypatch.setattr(config, 'COMMDECK_DIR', str(tmp_path))
    monkeypatch.setattr(config, 'COMMDECK_TOKEN', '')


def test_api_pages_with_cursor(mesh, tmp_path, monkeypatch):
    _secrets(tmp_path, monkeypatch)
    s = _ApiSession([{'logs': [_rec(1), _rec(2)], 'latest_id': 2, 'has_more': True},
                     {'logs': [_rec(3, sev=6, msg='hello')], 'latest_id': 3, 'has_more': False}])
    assert syslog_rx.pull_commdeck(NOW, s) == 3
    assert 'since' in s.calls[0] and 'after_id' not in s.calls[0]      # first run starts from a time
    assert s.calls[1]['after_id'] == 2 and s.calls[0]['auth'] == 'Bearer secret-token'
    assert s.calls[0]['verify'].endswith('mesh.crt')
    rows = syslog_rx.query(source='commdeck', limit=10)['messages']
    r = next(m for m in rows if m['message'] == 'Out of memory 1')
    assert r['node_name'] == 'w0gq-mmc-ac2' and r['severity'] == 3 and r['facility'] == 'kern'
    # Next run continues from the saved cursor.
    s2 = _ApiSession([{'logs': [], 'latest_id': 3, 'has_more': False}])
    assert syslog_rx.pull_commdeck(NOW, s2) == 0
    assert s2.calls[0]['after_id'] == 3
    st = syslog_rx.status()['commdeck']
    assert st['mode'] == 'api' and st['cursor'] == 3 and st['error'] is None


def test_api_refused_token_is_reported_without_the_token(mesh, tmp_path, monkeypatch):
    _secrets(tmp_path, monkeypatch)
    assert syslog_rx.pull_commdeck(NOW, _ApiSession([], status=401)) == 0
    err = syslog_rx.status()['commdeck']['error']
    assert '401' in err and 'secret-token' not in err
    assert syslog_rx.status()['commdeck']['mode'] == 'open (API failing)'
