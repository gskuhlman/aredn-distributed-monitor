"""Node page Delete (admins only): history goes, a short record stays
(deleted_nodes.py) and its MACs still name MAC-only neighbours."""

import auth
import database
import deleted_nodes
import mac_identity
import users


def _node(mesh):
    mesh.node('kf9mt-home-litebeam', model='Ubiquiti LiteBeam 5AC', ip='10.1.2.3', lat=42.0, lon=-91.6,
              rf_frequency='5805', rf_chanbw=10)
    mesh.node('w0gq-col-rkt-s')
    mesh.link('w0gq-col-rkt-s', 'kf9mt-home-litebeam', mac_address='DC:9F:DB:08:44:32')
    with database.get_connection() as conn:
        conn.execute("INSERT INTO services (node_name, name, protocol, link, ip) VALUES (?, ?, ?, ?, ?)",
                     ('kf9mt-home-litebeam', 'Cam', 'tcp', 'http://kf9mt-cam:80/', '10.1.2.4'))
        conn.execute("INSERT INTO node_health_history (node_name, timestamp, reachable) VALUES (?, ?, ?)",
                     ('kf9mt-home-litebeam', '2026-11-28 07:00:00', 1))


def test_delete_keeps_record_and_drops_history(mesh):
    import app as app_module
    _node(mesh)
    client = app_module.app.test_client()
    d = client.post('/api/nodes/delete/kf9mt-home-litebeam').get_json()
    assert d['success']
    kept = d['kept']
    assert kept['macs'] == ['dc:9f:db:08:44:32']
    assert kept['info']['model'] == 'Ubiquiti LiteBeam 5AC' and kept['info']['ip'] == '10.1.2.3'
    assert kept['info']['peers'] == ['w0gq-col-rkt-s'] and kept['info']['services'] == ['Cam']
    for table, col in (('nodes', 'name'), ('services', 'node_name'), ('node_health_history', 'node_name'),
                       ('links', 'target_node')):
        assert not mesh.sql(f'SELECT 1 FROM {table} WHERE {col} = ?', ('kf9mt-home-litebeam',))
    assert client.get('/api/nodes/deleted/kf9mt-home-litebeam').get_json()['name'] == 'kf9mt-home-litebeam'
    assert client.get('/api/nodes/deleted/nobody').status_code == 404
    assert [r['name'] for r in client.get('/api/nodes/deleted').get_json()] == ['kf9mt-home-litebeam']


def test_deleted_mac_names_a_mac_only_neighbour(mesh):
    _node(mesh)
    database.delete_node('kf9mt-home-litebeam')
    mesh.link('w0gq-col-rkt-s', 'mac-dc9fdb084432', both=False, mac_address='dc:9f:db:08:44:32')
    assert mac_identity.brief()['mac-dc9fdb084432']['probably'] == 'kf9mt-home-litebeam'
    assert any('deleted here' in h for h in mac_identity.identify('mac-dc9fdb084432')['hints'])


def test_delete_needs_an_admin(mesh):
    import app as app_module
    _node(mesh)
    users.sync_from_nodes()
    auth.set_password('admin password')
    auth._failures.clear()
    client = app_module.app.test_client()
    assert client.post('/api/nodes/delete/kf9mt-home-litebeam').status_code == 401
    users.set_password('kf9mt', 'correct horse')
    client.post('/api/auth/login', json={'user': 'kf9mt', 'password': 'correct horse'})
    assert client.post('/api/nodes/delete/kf9mt-home-litebeam').status_code == 403
    client.post('/api/auth/login', json={'password': 'admin password'})
    assert client.post('/api/nodes/delete/kf9mt-home-litebeam').status_code == 200
    assert deleted_nodes.get('kf9mt-home-litebeam')['deleted_by'] == 'admin'
    auth._failures.clear()


def test_read_over_ssh_tag_adds_an_ssh_target(mesh):
    import app as app_module
    import ssh_collect
    _node(mesh)
    assert 'kf9mt-home-litebeam' not in ssh_collect.targets()
    r = app_module.app.test_client().post('/api/nodes/tags/kf9mt-home-litebeam', json={'tag': 'ssh', 'enabled': True})
    assert r.get_json()['is_ssh']
    assert 'kf9mt-home-litebeam' in ssh_collect.targets()
    database.set_node_tag('kf9mt-home-litebeam', 'ssh', False)
    assert 'kf9mt-home-litebeam' not in ssh_collect.targets()


def test_node_full_has_mesh_ip(mesh):
    import app as app_module
    mesh.node('hub', ip='10.222.94.153')
    mesh.node('ne5')
    mesh.link('ne5', 'hub', link_type='DtD', both=False, canonical_ip='10.251.203.211')
    d = app_module.app.test_client().get('/api/nodes/full/hub').get_json()
    assert d['mesh_ip'] == '10.251.203.211' and d['node']['ip'] == '10.222.94.153'


def test_node_full_has_peer_positions(mesh):
    import app as app_module
    mesh.node('hub', lat=41.97, lon=-91.65)
    mesh.node('far', lat=42.1, lon=-91.5)
    mesh.node('nowhere', lat=0, lon=0)
    mesh.link('hub', 'far')
    mesh.link('hub', 'nowhere')
    d = app_module.app.test_client().get('/api/nodes/full/hub').get_json()
    assert d['peer_positions'] == {'far': [42.1, -91.5]}
