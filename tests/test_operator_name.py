"""Operator name next to the QRZ lookup on node pages: private until the user
(or an admin) turns on show_name; only an admin edits someone else's."""

import auth
import users


def _setup(mesh):
    mesh.node('kf0jcl-qth-litebeam5ac')
    mesh.node('kf9mt-home-litebeam')
    users.sync_from_nodes()


def _operator(client, node):
    return client.get(f'/api/nodes/full/{node}?hours=1&event_limit=1').get_json()['operator']


def test_name_is_private_until_shown(mesh):
    _setup(mesh)
    u, err = users.update('kf0jcl', {'name': 'Pat Example'})
    assert not err and u['name'] == 'Pat Example' and u['show_name'] is False
    assert users.shown_name('kf0jcl') is None
    assert 'name' not in users.get('kf0jcl') and 'show_name' not in users.get('kf0jcl')   # public read
    users.update('kf0jcl', {'show_name': True})
    assert users.shown_name('KF0JCL') == 'Pat Example'
    users.update('kf0jcl', {'name': ''})
    assert users.shown_name('kf0jcl') is None                     # shown, but nothing to show
    assert users.shown_name(None) is None and users.shown_name('nosuch') is None


def test_node_page_gets_the_operator(mesh):
    import app as app_module
    _setup(mesh)
    client = app_module.app.test_client()
    users.update('kf0jcl', {'name': 'Pat Example'})
    assert _operator(client, 'kf0jcl-qth-litebeam5ac') == {'callsign': 'kf0jcl', 'name': None}
    users.update('kf0jcl', {'show_name': True})
    assert _operator(client, 'kf0jcl-qth-litebeam5ac') == {'callsign': 'kf0jcl', 'name': 'Pat Example'}


def test_user_sets_own_admin_sets_anyone(mesh):
    import app as app_module
    _setup(mesh)
    client = app_module.app.test_client()
    auth.set_password('admin password')
    auth._failures.clear()
    users.set_password('kf0jcl', 'correct horse')
    assert client.post('/api/auth/login', json={'user': 'kf0jcl', 'password': 'correct horse'}).status_code == 200
    r = client.patch('/api/me', json={'name': 'Pat Example', 'show_name': True})
    assert r.status_code == 200 and r.get_json()['user']['show_name'] is True
    # A user can't set someone else's name.
    assert client.patch('/api/users/kf9mt', json={'name': 'Not Me', 'show_name': True}).status_code == 403
    assert users.shown_name('kf9mt') is None
    # An admin can.
    assert client.post('/api/auth/login', json={'password': 'admin password'}).status_code == 200
    r = client.patch('/api/users/kf9mt', json={'name': 'Rickie Example', 'show_name': True})
    assert r.status_code == 200 and r.get_json()['user']['name'] == 'Rickie Example'
    assert users.shown_name('kf9mt') == 'Rickie Example'
    auth._failures.clear()
