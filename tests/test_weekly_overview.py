"""Weekly report plain-language summary (weekly_report._overview) and the
service check accepting self-signed HTTPS (service_check.probe)."""
from datetime import datetime, timedelta

import database
import service_check
import weekly_report
from conftest import ts


def _event(kind, node, details, minutes_ago):
    with database.get_connection() as conn:
        conn.execute('INSERT INTO events (timestamp, event_type, node_name, details, severity) VALUES (?, ?, ?, ?, ?)',
                     (ts(minutes_ago), kind, node, details, 'warning'))


def test_overview(mesh):
    end = datetime.now().replace(second=0, microsecond=0) + timedelta(minutes=1)
    start = end - timedelta(days=7)
    for n, site in (('w0aa-col-ac3', 'COL'), ('w0aa-col-rkt', 'COL'), ('w0aa-mmc-sq', 'MMC'), ('w0aa-eoc-ac3', 'EOC'),
                    ('w0aa-eoc-old', 'EOC')):
        mesh.node(n)
        mesh.infra(n, site)
    mesh.node('w0aa-eoc-ac3', last_seen=ts(60 * 24 * 3))           # silent for 3 days
    mesh.node('w0aa-eoc-old', last_seen=ts(60 * 24 * 3))           # silent but tagged Stored: not listed
    database.set_node_tag('w0aa-eoc-old', 'stored', True)
    for m in (300, 200, 100):
        _event('node_reboot', 'w0aa-col-rkt', 'Node rebooted', m)
    _event('node_reboot', 'w0aa-mmc-sq', 'Node rebooted', 50)
    _event('route_count_drop', 'w0aa-col-ac3', 'Babel routes 232 vs usual 710 (67% fewer): part ...', 600)
    _event('route_count_drop', 'w0aa-mmc-sq', 'Babel routes 300 vs usual 600 (50% fewer): part ...', 595)
    _event('route_count_drop', 'w0aa-col-ac3', 'Babel routes 400 vs usual 700 (43% fewer): part ...', 2000)
    _event('route_count_drop', 'w0aa-home', 'Babel routes 1 vs usual 9 (89% fewer): part ...', 2000)   # not ours
    _event('service_unadvertised', 'w0aa-col-ac3', 'Service CollinsPBX (http://pbx:8089/) is no longer advertised', 900)
    r = {'site_uptime': [{'site': 'COL', 'name': 'Collins', 'site_uptime_pct': 100.0, 'radios': 2, 'radio_uptime_pct': 99.9},
                         {'site': 'EOC', 'name': 'EOC', 'site_uptime_pct': 99.25, 'radios': 1, 'radio_uptime_pct': 99.7}],
         'site_outages': [{'site': 'EOC', 'opened_at': '2026-12-15 08:21:22', 'resolved_at': '2026-12-15 09:37:00', 'cause': 'power'}],
         'capacity': {'flags': [], 'backbone': [{'link': 'w0aa-col-sq → w0aa-mmc-sq', 'capacity': 29.3},
                                               {'link': 'w0aa-mmc-sq → w0aa-col-sq', 'capacity': 43.4}]},
         'services': {'problems': [{'node_name': 'w0aa-col-ac3', 'service_name': 'CollinsPBX', 'availability_pct': 0.0,
                                    'checks': 73, 'outages': 2},
                                   {'node_name': 'w0aa-home', 'service_name': 'Cam', 'availability_pct': 0.0, 'checks': 9, 'outages': 0}]},
         'nodes': [{'node': 'w0aa-home', 'infrastructure': False, 'uptime_pct': 40.0},
                   {'node': 'w0aa-col-rkt', 'infrastructure': True, 'uptime_pct': 80.0}],
         'infrastructure': {'links': [{}], 'links_total': 7}}
    o = weekly_report._overview(r, start, end)
    assert o['verdict'].startswith('Every site stayed up apart from EOC (power outage 12-15 08:21 – 09:37)')
    assert [b for b in o['backbone']] == [{'a': 'w0aa-col-sq', 'b': 'w0aa-mmc-sq', 'min_mbps': 29, 'max_mbps': 43}]
    kinds = [(a['kind'], a.get('node')) for a in o['attention']]
    assert ('silent', 'w0aa-eoc-ac3') in kinds and ('silent', 'w0aa-eoc-old') not in kinds
    assert ('reboots', 'w0aa-col-rkt') in kinds and ('reboots', 'w0aa-mmc-sq') not in kinds
    svc = [a for a in o['attention'] if a['kind'] == 'service']
    assert len(svc) == 1 and 'CollinsPBX' in svc[0]['text'] and 'stopped advertising' in svc[0]['text']
    routes = [a for a in o['attention'] if a['kind'] == 'routes']
    assert [a['sites'] for a in routes] == [['COL', 'MMC'], ['COL']]
    assert 'beyond our sites' in routes[0]['text'] and '67% fewer' in routes[0]['text']
    assert routes[1]['text'].startswith('Babel routes dropped 1 time(s) only at COL (up to 43% fewer')
    assert o['outside'] == [{'node': 'w0aa-home', 'uptime_pct': 40.0}]
    text = '\n'.join(weekly_report._render_overview(o))
    assert 'Summary:' in text and 'Sites: COL 100%; EOC 99.25%.' in text and '29–43 Mbps' in text
    assert 'Lowest uptime, not ours: w0aa-home 40%.' in text


def test_overview_quiet_week(mesh):
    end = datetime.now().replace(second=0, microsecond=0)
    mesh.node('w0aa-col-ac3')
    mesh.infra('w0aa-col-ac3', 'COL')
    r = {'site_uptime': [{'site': 'COL', 'name': 'COL', 'site_uptime_pct': 100.0, 'radios': 1, 'radio_uptime_pct': 100.0}],
         'site_outages': [], 'services': {'error': 'boom'}, 'capacity': {'error': 'boom'}}
    o = weekly_report._overview(r, end - timedelta(days=7), end)
    assert o['verdict'].startswith('A good week') and o['attention'] == []


def test_https_self_signed_is_checked_without_verifying(monkeypatch):
    seen = {}

    class Resp:
        status_code = 200
        encoding = 'utf-8'

        def iter_content(self, n):
            return iter([b'ok'])

        def close(self):
            pass

    def fake_get(url, **kw):
        seen.update(kw, url=url)
        return Resp()
    monkeypatch.setattr(service_check.requests, 'get', fake_get)
    ok, err, ms, kind = service_check.probe({'link': 'https://eiedn-passwords:8000/', 'ip': '10.1.2.3'})
    assert ok and kind == 'http' and seen['verify'] is False
    assert seen['url'] == 'https://eiedn-passwords.local.mesh:8000/'
