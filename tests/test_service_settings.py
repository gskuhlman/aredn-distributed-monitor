"""Per-service check settings (TODO #95 keyword / status, #96 interval / retry / fails)."""

from datetime import datetime, timedelta

import pytest

import config
import database
import gateway
import service_check


@pytest.fixture
def svc(mesh, monkeypatch):
    mesh.node('w0aa-cam')
    with database.get_connection() as conn:
        conn.execute("INSERT INTO services (node_name, name, protocol, link, ip) VALUES (?, ?, ?, ?, ?)",
                     ('w0aa-cam', 'Camera', 'tcp', 'http://w0aa-cam:80/', '10.0.0.2'))
    monkeypatch.setattr(gateway, 'is_reachable', lambda: True)
    monkeypatch.setattr(config, 'SERVICE_CHECK_FAILS', 2)
    monkeypatch.setattr(config, 'SERVICE_CHECK_INTERVAL_MINUTES', 15)
    monkeypatch.setattr(config, 'SERVICE_CHECK_RETRY_MINUTES', 5)
    state = {'ok': True, 'probed': 0, 'eff': None}

    def probe(s, eff=None):
        state['probed'] += 1
        state['eff'] = eff
        return (state['ok'], None if state['ok'] else 'refused', 5, 'http')
    monkeypatch.setattr(service_check, 'probe', probe)
    monkeypatch.setattr(database, 'log_event', lambda *a, **k: None)
    monkeypatch.setattr(service_check, '_node_up', lambda node, now: True)
    return state


def test_status_parsing_and_judge():
    assert service_check.parse_status('200, 301') == [(200, 200), (301, 301)]
    assert service_check.parse_status('2xx') == [(200, 299)]
    assert service_check.parse_status('200-299') == [(200, 299)]
    for bad in ('20', 'abc', '600', '300-200'):
        with pytest.raises(ValueError):
            service_check.parse_status(bad)
    d = service_check.defaults()
    # Default: a 404 page is down, 401 is up (needs a login).
    assert service_check.judge_http(404, '', d) == (False, 'HTTP 404')
    assert service_check.judge_http(401, '', d)[0]
    assert service_check.judge_http(401, '', {**d, 'expect_status': '200'}) == (False, 'HTTP 401 (expected 200)')
    assert service_check.judge_http(404, '', {**d, 'expect_status': '404'})[0]
    kw = {**d, 'keyword': 'Live View'}
    assert service_check.judge_http(200, '<h1>live view</h1>', kw) == (True, None)
    assert service_check.judge_http(200, 'Error', kw) == (False, '"Live View" not on the page')
    absent = {**d, 'keyword': 'Error', 'keyword_absent': True}
    assert service_check.judge_http(200, 'Internal Error', absent) == (False, 'page contains "Error"')
    assert service_check.judge_http(200, 'all fine', absent)[0]


def test_set_settings_validation_and_default_reset(svc):
    assert service_check.set_settings('w0aa-cam', 'Camera', {'interval_minutes': 0})[1]
    assert service_check.set_settings('w0aa-cam', 'Camera', {'fails': 'x'})[1]
    assert service_check.set_settings('w0aa-cam', 'Camera', {'interval_minutes': 5, 'retry_minutes': 10})[1]
    assert service_check.set_settings('w0aa-cam', 'Camera', {'expect_status': 'abc'})[1]
    assert service_check.set_settings('w0aa-cam', 'Camera', {'keyword': 'x' * 201})[1]
    eff, err = service_check.set_settings('w0aa-cam', 'Camera', {'interval_minutes': 5, 'keyword': 'Live',
                                                                  'keyword_absent': True, 'expect_status': '200'},
                                          by='w0aa')
    assert not err and eff['interval_minutes'] == 5 and eff['retry_minutes'] == 5 and eff['keyword_absent']
    assert eff['custom'] and eff['fails'] == 2
    g = service_check.get_settings('w0aa-cam', 'Camera')
    assert g['stored']['updated_by'] == 'w0aa' and g['defaults']['interval_minutes'] == 15
    # keyword_absent without a keyword means nothing; all defaults removes the row.
    eff, _ = service_check.set_settings('w0aa-cam', 'Camera', {'keyword_absent': True})
    assert not eff['custom'] and service_check.get_settings('w0aa-cam', 'Camera')['stored'] is None


def test_interval_and_faster_retry_while_failing(svc):
    t0 = datetime(2026, 12, 6, 12, 0)
    service_check.run(t0)
    assert svc['probed'] == 1
    service_check.run(t0 + timedelta(minutes=5))        # default interval 15: not due
    assert svc['probed'] == 1
    service_check.run(t0 + timedelta(minutes=15))
    assert svc['probed'] == 2
    # Failing: checked every 5 min (retry), alarm after 2 failures = 5 min later, not 15.
    svc['ok'] = False
    service_check.run(t0 + timedelta(minutes=30))
    r = service_check.run(t0 + timedelta(minutes=35))
    assert [e['event_type'] for e in r['events']] == ['service_down']
    # Back up: interval again.
    svc['ok'] = True
    service_check.run(t0 + timedelta(minutes=40))
    n = svc['probed']
    service_check.run(t0 + timedelta(minutes=45))
    assert svc['probed'] == n


def test_own_interval_fails_and_settings_passed_to_probe(svc):
    t0 = datetime(2026, 12, 6, 12, 0)
    service_check.set_settings('w0aa-cam', 'Camera', {'interval_minutes': 2, 'fails': 3, 'keyword': 'Live'})
    svc['ok'] = False
    kinds = []
    for i in range(4):
        kinds += [e['event_type'] for e in service_check.run(t0 + timedelta(minutes=2 * i))['events']]
    assert svc['probed'] == 4 and kinds == ['service_down']     # on the 3rd failure
    assert svc['eff']['keyword'] == 'Live'
    # A forced run (Run checks now) probes regardless.
    service_check.run(t0 + timedelta(minutes=6, seconds=10), force=True)
    assert svc['probed'] == 5
    row = service_check.report()['services'][0]
    assert row['settings']['interval_minutes'] == 2 and row['settings']['custom']


def test_nothing_due_skips_gateway(svc, monkeypatch):
    t0 = datetime(2026, 12, 6, 12, 0)
    service_check.run(t0)
    monkeypatch.setattr(gateway, 'is_reachable', lambda: (_ for _ in ()).throw(AssertionError('asked')))
    assert service_check.run(t0 + timedelta(minutes=1)) == {'events': [], 'aborted': None, 'checked': 0}


def test_settings_api_owner_and_admin(svc, monkeypatch):
    import app as app_module
    import auth
    client = app_module.app.test_client()
    monkeypatch.setattr(auth, 'is_admin', lambda: False)
    monkeypatch.setattr(auth, 'current_callsign', lambda: 'k0zz')
    r = client.post('/api/services/settings', json={'node': 'w0aa-cam', 'service': 'Camera', 'interval_minutes': 5})
    assert r.status_code == 403
    monkeypatch.setattr(auth, 'current_callsign', lambda: 'w0aa')
    r = client.post('/api/services/settings', json={'node': 'w0aa-cam', 'service': 'Camera', 'interval_minutes': 5})
    assert r.status_code == 200 and r.get_json()['settings']['interval_minutes'] == 5
    r = client.post('/api/services/settings', json={'node': 'w0aa-cam', 'service': 'Camera', 'fails': 99})
    assert r.status_code == 400
    assert client.get('/api/services/settings?node=w0aa-cam&service=Camera').get_json()['settings']['interval_minutes'] == 5
    r = client.post('/api/services/settings/test', json={'node': 'w0aa-cam', 'service': 'Camera', 'keyword': 'x'})
    assert r.status_code == 200 and r.get_json()['ok'] is True and svc['eff']['keyword'] == 'x'
    assert client.post('/api/services/settings/test', json={'node': 'w0aa-cam', 'service': 'Nope'}).status_code == 404
