"""A failing service that stops being advertised logs service_unadvertised
(PyCams on w0gq-col-app01, 2026-12-11: the alarm went quiet when the ad vanished)."""

from datetime import datetime, timedelta

import pytest

import config
import database
import gateway
import service_check
import user_alerts


def _advertise(node, name, link='http://w0aa-cam:80/'):
    with database.get_connection() as conn:
        conn.execute("INSERT INTO services (node_name, name, protocol, link, ip) VALUES (?, ?, ?, ?, ?)",
                     (node, name, 'tcp', link, '10.0.0.2'))


def _unadvertise(node, name):
    with database.get_connection() as conn:
        conn.execute('DELETE FROM services WHERE node_name = ? AND name = ?', (node, name))


@pytest.fixture
def svc(mesh, monkeypatch):
    mesh.node('w0aa-cam')
    _advertise('w0aa-cam', 'Camera [server]')
    _advertise('w0aa-cam', 'Other', 'http://w0aa-cam:81/')
    monkeypatch.setattr(gateway, 'is_reachable', lambda: True)
    monkeypatch.setattr(config, 'SERVICE_CHECK_FAILS', 2)
    monkeypatch.setattr(config, 'SERVICE_CHECK_INTERVAL_MINUTES', 15)
    monkeypatch.setattr(config, 'SERVICE_CHECK_RETRY_MINUTES', 5)
    state = {'down': set(), 'logged': []}

    def probe(s, eff=None):
        ok = s['name'] not in state['down']
        return (ok, None if ok else 'refused', 5, 'http')
    monkeypatch.setattr(service_check, 'probe', probe)
    monkeypatch.setattr(database, 'log_event', lambda *a, **k: state['logged'].append(a))
    monkeypatch.setattr(service_check, '_node_up', lambda node, now: True)
    return state


def _rows():
    with database.get_connection() as conn:
        return {r[0] for r in conn.execute('SELECT service_name FROM service_checks')}


T0 = datetime(2026, 12, 11, 17, 0)


def test_down_service_that_vanishes_logs_event(svc):
    svc['down'].add('Camera [server]')
    service_check.run(T0)
    r = service_check.run(T0 + timedelta(minutes=5))
    assert [e['event_type'] for e in r['events']] == ['service_down']
    _unadvertise('w0aa-cam', 'Camera [server]')
    r = service_check.run(T0 + timedelta(minutes=10))
    ev = [e for e in r['events'] if e['event_type'] == 'service_unadvertised']
    assert len(ev) == 1 and ev[0]['severity'] == 'warning' and ev[0]['node_name'] == 'w0aa-cam'
    assert ev[0]['details'].startswith('Service Camera [server] (http://w0aa-cam:80/) is no longer advertised')
    assert 'down since 2026-12-11 17:05' in ev[0]['details']
    assert ('service_unadvertised', 'w0aa-cam') == svc['logged'][-1][:2]
    assert _rows() == {'Other'}
    # Once only: the state row is gone.
    r = service_check.run(T0 + timedelta(minutes=30))
    assert not [e for e in r['events'] if e['event_type'] == 'service_unadvertised']
    # Owner alert routing can still name the service from the text.
    assert user_alerts.service_of(ev[0]) == 'Camera [server]'
    assert 'service_unadvertised' in user_alerts.SERVICE_EVENTS


def test_failing_before_alarm_counts_too(svc):
    service_check.run(T0)
    svc['down'].add('Camera [server]')
    service_check.run(T0 + timedelta(minutes=15))        # one failure, no alarm yet
    _unadvertise('w0aa-cam', 'Camera [server]')
    r = service_check.run(T0 + timedelta(minutes=20))
    ev = [e for e in r['events'] if e['event_type'] == 'service_unadvertised']
    assert len(ev) == 1 and 'while it was failing' in ev[0]['details']


def test_healthy_service_vanishing_is_quiet(svc):
    service_check.run(T0)
    _unadvertise('w0aa-cam', 'Camera [server]')
    r = service_check.run(T0 + timedelta(minutes=15))
    assert r['events'] == []
    assert _rows() == {'Other'}


def test_dropped_even_when_nothing_else_is_due(svc):
    svc['down'].add('Camera [server]')
    service_check.run(T0)
    service_check.run(T0 + timedelta(minutes=5))
    _unadvertise('w0aa-cam', 'Camera [server]')
    _unadvertise('w0aa-cam', 'Other')
    r = service_check.run(T0 + timedelta(minutes=6))     # nothing advertised, nothing due
    assert [e['event_type'] for e in r['events']] == ['service_unadvertised']
    assert _rows() == set()


def test_silenced_service_vanishing_is_quiet(svc):
    svc['down'].add('Camera [server]')
    service_check.run(T0)
    service_check.run(T0 + timedelta(minutes=5))
    with database.get_connection() as conn:
        conn.execute("INSERT INTO service_mutes (node_name, service_name, mode, set_at) VALUES (?, ?, 'silence', '2026-12-11 17:06:00')",
                     ('w0aa-cam', 'Camera [server]'))
    _unadvertise('w0aa-cam', 'Camera [server]')
    r = service_check.run(T0 + timedelta(minutes=10))
    assert not [e for e in r['events'] if e['event_type'] == 'service_unadvertised']
