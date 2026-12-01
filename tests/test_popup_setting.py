"""Settings "Pop-up alerts for": stored, validated, defaults to all."""


def test_popup_nodes_setting(mesh):
    import app as app_module
    c = app_module.app.test_client()
    assert c.get('/api/settings').get_json()['popup_nodes'] == 'all'
    assert c.post('/api/settings', json={'popup_nodes': 'infrastructure-connected'}).status_code == 200
    assert c.get('/api/settings').get_json()['popup_nodes'] == 'infrastructure-connected'
    c.post('/api/settings', json={'popup_nodes': 'bogus'})
    assert c.get('/api/settings').get_json()['popup_nodes'] == 'all'
