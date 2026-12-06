"""Push (heartbeat) monitors (TODO #97) and per-user Discord alerts (#99)."""

from datetime import datetime, timedelta

import pytest

import database
import push_monitors
import user_alerts
import users

T0 = datetime(2026, 12, 6, 12, 0)
LONG_AGO = datetime(2026, 1, 1)


@pytest.fixture
def events(mesh, monkeypatch):
    seen = []
    monkeypatch.setattr(database, 'log_event', lambda *a, **k: seen.append(a))
    return seen


def _mk(**kw):
    m, err = push_monitors.create({'name': 'Solar', 'interval_minutes': 10, 'grace_minutes': 2, **kw},
                                  by='w0aa', now=T0)
    assert not err
    return m


def test_create_validation(events):
    assert push_monitors.create({'name': ''})[1]
    assert push_monitors.create({'name': 'x', 'interval_minutes': 0})[1]
    assert push_monitors.create({'name': 'x', 'grace_minutes': -1})[1]
    assert push_monitors.create({'name': 'x', 'node_name': 'nope-node'})[1]
    m = _mk()
    assert len(m['token']) >= 30 and m['owner'] == 'w0aa' and m['enabled'] == 1


def test_missing_alarm_and_restore(events):
    m = _mk()
    # Not yet due (10 + 2 min from creation).
    assert push_monitors.check(T0 + timedelta(minutes=11), started=LONG_AGO) == []
    ev = push_monitors.check(T0 + timedelta(minutes=13), started=LONG_AGO)
    assert [e['event_type'] for e in ev] == ['push_down'] and 'has never called' in ev[0]['details']
    assert push_monitors.check(T0 + timedelta(minutes=20), started=LONG_AGO) == []     # once
    r, code = push_monitors.record(m['token'], msg='battery 12.6 V', ping='3.5', now=T0 + timedelta(minutes=21))
    assert code == 200 and [e['event_type'] for e in r['events']] == ['push_restored']
    assert 'after 8 min' in r['events'][0]['details']
    # Calls keep it up; a gap raises it again.
    push_monitors.record(m['token'], now=T0 + timedelta(minutes=30))
    assert push_monitors.check(T0 + timedelta(minutes=41), started=LONG_AGO) == []
    ev = push_monitors.check(T0 + timedelta(minutes=43), started=LONG_AGO)
    assert ev and 'no call for 13 min (expected every 10 min)' in ev[0]['details']
    assert events[0][0] == 'push_down' and events[0][2].startswith('Push monitor Solar: ')


def test_status_down_alarms_at_once(events):
    m = _mk()
    r, _ = push_monitors.record(m['token'], status='down', msg='UPS on battery', now=T0 + timedelta(minutes=1))
    assert [e['event_type'] for e in r['events']] == ['push_down'] and 'UPS on battery' in r['events'][0]['details']
    r, _ = push_monitors.record(m['token'], status='down', now=T0 + timedelta(minutes=2))
    assert r['events'] == []
    r, _ = push_monitors.record(m['token'], status='up', now=T0 + timedelta(minutes=3))
    assert [e['event_type'] for e in r['events']] == ['push_restored']


def test_app_restart_and_pause_do_not_alarm(events):
    m = _mk()
    # The app started 5 min ago: calls made while it was down were lost.
    assert push_monitors.check(T0 + timedelta(hours=5), started=T0 + timedelta(hours=5) - timedelta(minutes=5)) == []
    push_monitors.update(m['id'], {'enabled': False})
    assert push_monitors.check(T0 + timedelta(days=1), started=LONG_AGO) == []
    assert push_monitors.record(m['token'], now=T0)[1] == 409
    assert push_monitors.record('bad-token')[1] == 404


def test_store_throttle_and_report(events):
    m = _mk()
    for s in (0, 2, 4, 15):
        push_monitors.record(m['token'], now=T0 + timedelta(seconds=s))
    rep = push_monitors.report(can_see=lambda x: False, now=T0 + timedelta(seconds=20))
    row = rep['monitors'][0]
    assert row['calls'] == 4 and len(row['beats']) == 2 and row['state'] == 'up'
    assert 'url' not in row and 'token' not in row
    row = push_monitors.report(can_see=lambda x: True, now=T0)['monitors'][0]
    assert row['url'].endswith('/push/' + m['token'])
    old = m['token']
    push_monitors.update(m['id'], {'new_token': True})
    assert push_monitors.record(old)[1] == 404


def test_push_events_go_to_owner(events, monkeypatch):
    _mk()
    people = {'w0aa': {'callsign': 'w0aa', 'alerts_enabled': True, 'discord_webhook': 'https://discord.com/api/webhooks/1/x'},
              'k0zz': {'callsign': 'k0zz', 'alerts_enabled': True, 'email': 'k@example.com'}}
    t = user_alerts.targets({'event_type': 'push_down', 'node_name': None, 'severity': 'warning',
                             'details': 'Push monitor Solar: no call'}, people=people, infra=set())
    assert [cs for cs, _ in t] == ['w0aa']


def test_push_endpoint_and_api(mesh, events, monkeypatch):
    import app as app_module
    import auth
    mesh.node('w0aa-home')
    client = app_module.app.test_client()
    monkeypatch.setattr(auth, 'is_admin', lambda: False)
    monkeypatch.setattr(auth, 'current_callsign', lambda: 'k0zz')
    assert client.post('/api/push-monitors', json={'name': 'Pi', 'node_name': 'w0aa-home'}).status_code == 403
    monkeypatch.setattr(auth, 'current_callsign', lambda: 'w0aa')
    r = client.post('/api/push-monitors', json={'name': 'Pi', 'node_name': 'w0aa-home', 'interval_minutes': 5})
    assert r.status_code == 201
    mon = r.get_json()['monitor']
    assert mon['owner'] == 'w0aa' and '/push/' in mon['url']
    token = mon['url'].rsplit('/', 1)[1]
    assert client.get(f'/push/{token}?msg=hi&ping=4').get_json()['status'] == 'up'
    assert client.post(f'/push/{token}', json={'status': 'down', 'msg': 'disk full'}).get_json()['status'] == 'down'
    assert client.get('/push/nope').status_code == 404
    monkeypatch.setattr(auth, 'current_callsign', lambda: 'k0zz')
    lst = client.get('/api/push-monitors').get_json()['monitors']
    assert lst[0]['state'] == 'down' and 'url' not in lst[0]
    assert client.patch(f"/api/push-monitors/{mon['id']}", json={'interval_minutes': 9}).status_code == 403
    monkeypatch.setattr(auth, 'current_callsign', lambda: 'w0aa')
    assert client.patch(f"/api/push-monitors/{mon['id']}", json={'interval_minutes': 9}).get_json()['monitor'][
        'interval_minutes'] == 9
    assert client.delete(f"/api/push-monitors/{mon['id']}").get_json()['deleted']


def test_user_discord_webhook(mesh, monkeypatch):
    users.create('w0aa')
    _, err = users.update('w0aa', {'discord_webhook': 'https://evil.example.com/api/webhooks/1/abc'})
    assert err
    hook = 'https://discord.com/api/webhooks/123456789012/' + 'A' * 40
    u, err = users.update('w0aa', {'discord_webhook': hook})
    assert not err and u['has_discord'] and 'AAAA' not in u['discord_webhook'] and u['discord_webhook'].endswith('/****')
    assert users.raw('w0aa')['discord_webhook'] == hook
    cfg = user_alerts.user_config(users.raw('w0aa'), base={'channels': {'email': {}, 'ntfy': {}}, 'escalation': {}})
    assert cfg['channels']['discord'] == {'enabled': True, 'webhook_url': hook}
    sent = []
    import notify
    monkeypatch.setattr(notify, 'send', lambda ch, title, body, cfg=None, **k: sent.append((ch, cfg['channels'][ch])))
    out = user_alerts.send_test('w0aa')
    assert out == {'discord': 'sent'} and sent[0][1]['webhook_url'] == hook
    u, _ = users.update('w0aa', {'discord_webhook': ''})
    assert not u['has_discord']


def test_each_push_monitor_has_its_own_notify_slot():
    import notify
    a = notify.event_subject({'event_type': 'push_down', 'node_name': None, 'details': 'Push monitor Solar: x'})
    b = notify.event_subject({'event_type': 'push_down', 'node_name': None, 'details': 'Push monitor Backup: x'})
    assert a != b and a[0] == 'push:solar'
