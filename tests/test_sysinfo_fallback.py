"""Nightlies that dropped /cgi-bin/sysinfo.json are read at /a/sysinfo."""
from unittest import mock

import scanner
import sysinfo_http


class _Resp:
    def __init__(self, status, data=None):
        self.status_code = status
        self._data = data

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f'{self.status_code}')

    def json(self):
        return self._data


def test_falls_back_to_a_sysinfo_on_404():
    calls = []

    def fake_get(url, timeout=None, **kw):
        calls.append(url)
        if '/cgi-bin/sysinfo.json' in url:
            return _Resp(404)
        return _Resp(200, {'node': 'KA0IES-square-one', 'api_version': '2.0'})

    with mock.patch('requests.get', side_effect=fake_get):
        data = scanner.fetch_node_info('http://10.1.2.3/cgi-bin/sysinfo.json?lqm=1&hosts=1')
    assert data['node'] == 'KA0IES-square-one'
    assert calls == ['http://10.1.2.3/cgi-bin/sysinfo.json?lqm=1&hosts=1',
                     'http://10.1.2.3/a/sysinfo?lqm=1&hosts=1']


def test_old_path_used_when_it_answers():
    with mock.patch('requests.get', return_value=_Resp(200, {'node': 'x'})) as g:
        resp = sysinfo_http.get('http://n/cgi-bin/sysinfo.json', 5)
    assert resp.status_code == 200 and g.call_count == 1


def test_both_missing_reports_the_404():
    with mock.patch('requests.get', return_value=_Resp(404)):
        assert scanner.fetch_node_info('http://n/cgi-bin/sysinfo.json') is None


def test_other_errors_not_retried():
    with mock.patch('requests.get', return_value=_Resp(500)) as g:
        assert sysinfo_http.get('http://n/cgi-bin/sysinfo.json', 5).status_code == 500
    assert g.call_count == 1
