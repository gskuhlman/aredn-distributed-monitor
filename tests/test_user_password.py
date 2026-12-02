"""Admin sets a user's password: short ones are refused with a reason."""

import users


def test_admin_sets_user_password(mesh):
    import app as app_module
    users.ensure_tables()
    users.create('kd0cgn')
    c = app_module.app.test_client()          # no admin password configured: admin
    r = c.post('/api/users/kd0cgn/password', json={'password': 'short'})
    assert r.status_code == 400 and '8 characters' in r.get_json()['error']
    assert c.post('/api/users/kd0cgn/password', json={'password': 'long enough'}).status_code == 200
    assert users.check_password('kd0cgn', 'long enough')[0]
