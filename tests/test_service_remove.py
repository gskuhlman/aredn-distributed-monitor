"""Obsolete services: removed after SERVICE_OBSOLETE_DAYS (not infrastructure), or by an admin."""

from datetime import datetime, timedelta

import pytest

import database
import service_check


def _svc(node, name):
    with database.get_connection() as conn:
        conn.execute("INSERT INTO services (node_name, name, protocol, link, ip) VALUES (?, ?, 'tcp', ?, '10.0.0.1')",
                     (node, name, f'http://{node}:80/'))
        conn.execute("INSERT INTO service_checks (node_name, service_name, ok) VALUES (?, ?, 0)", (node, name))


def _names():
    with database.get_connection() as conn:
        return sorted((r[0], r[1]) for r in conn.execute('SELECT node_name, name FROM services'))


@pytest.fixture
def setup(mesh, monkeypatch):
    service_check.ensure_tables()
    old = (datetime.now() - timedelta(days=40)).strftime('%Y-%m-%d %H:%M:%S')
    mesh.node('w0aa-gone', is_active=0, last_seen=old)
    mesh.node('w0gq-col-tower', is_active=0, last_seen=old)
    mesh.node('w0bb-live')
    with database.get_connection() as conn:
        conn.execute("INSERT INTO infrastructure_nodes (node_name, site) VALUES ('w0gq-col-tower', 'COL')")
    for node, name in (('w0aa-gone', 'Cam'), ('w0gq-col-tower', 'Wx'), ('w0bb-live', 'Chat'), ('nobody-node', 'X')):
        _svc(node, name)
    events = []
    monkeypatch.setattr(database, 'log_event', lambda *a, **k: events.append(a))
    return events


def test_prune_keeps_infrastructure_and_seen_nodes(setup):
    service_check.set_mute('w0aa-gone', 'Cam', 'ignore')
    removed = service_check.prune_obsolete()
    assert removed == [('nobody-node', 'X'), ('w0aa-gone', 'Cam')]
    assert _names() == [('w0bb-live', 'Chat'), ('w0gq-col-tower', 'Wx')]
    with database.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM service_checks WHERE node_name = 'w0aa-gone'").fetchone()[0] == 0
        assert not service_check.mutes(conn)
    assert setup[0][0] == 'services_removed'
    assert service_check.prune_obsolete() == []
    assert service_check.prune_obsolete(days=0) == []


def test_admin_remove(setup, monkeypatch):
    import app as app_module
    import auth
    client = app_module.app.test_client()
    monkeypatch.setattr(auth, 'is_admin', lambda: False)
    assert client.post('/api/services/remove', json={'node': 'w0bb-live', 'service': 'Chat'}).status_code == 403
    monkeypatch.setattr(auth, 'is_admin', lambda: True)
    r = client.post('/api/services/remove', json={'node': 'w0bb-live', 'service': 'Chat'})
    assert r.status_code == 200 and r.get_json()['removed']['node_active'] is True
    assert ('w0bb-live', 'Chat') not in _names()
    assert client.post('/api/services/remove', json={'node': 'w0bb-live', 'service': 'Chat'}).status_code == 404
    assert client.post('/api/services/remove', json={'node': 'w0bb-live'}).status_code == 400
