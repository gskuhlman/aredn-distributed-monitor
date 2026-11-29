"""Power advisor on infrastructure radios: refused for everyone but admins."""

import auth
import power_advisor


def _sector(mesh):
    mesh.node('col-rkt-n')
    mesh.node('kf0jcl-qth')
    mesh.infra('col-rkt-n', 'COL')
    mesh.link('col-rkt-n', 'kf0jcl-qth', snr=45)


def test_infrastructure_refused_without_admin(mesh):
    _sector(mesh)
    d = power_advisor.advise('col-rkt-n')
    assert d['refused'] and [a['node'] for a in d['alternatives']] == ['kf0jcl-qth']


def test_admin_gets_the_advisor_on_infrastructure(mesh):
    _sector(mesh)
    d = power_advisor.advise('col-rkt-n', allow_infra=True)
    assert not d['refused'] and d['admin_override'] and d['curve']
    assert d['suggested_cut_db'] > 0
    assert [a['node'] for a in d['alternatives']] == ['kf0jcl-qth']


def test_api_follows_the_login(mesh):
    import app as app_module
    _sector(mesh)
    client = app_module.app.test_client()
    assert client.get('/api/power-advisor/col-rkt-n').get_json()['admin_override']   # no login set up: admin
    auth.set_password('admin password')
    auth._failures.clear()
    assert client.get('/api/power-advisor/col-rkt-n').get_json()['refused']
    client.post('/api/auth/login', json={'password': 'admin password'})
    assert client.get('/api/power-advisor/col-rkt-n').get_json()['admin_override']
    auth._failures.clear()
