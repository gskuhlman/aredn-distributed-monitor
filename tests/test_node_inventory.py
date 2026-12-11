"""Node inventory: CSV import, matching sheet rows to monitor nodes, and the login gate."""
import auth
import node_inventory

# Made-up rows in the sheet's layout (blank spacer rows and a free-text note row included).
CSV = '''Ownership,Device Serial #,Brand / Model,Antenna / Dish,Antenna Serial #,Node Name,Location,Height,Channel,Mesh Bandwidth,Mesh Address,LAN Address,LAN Hosts,Notes
CLUB,SER-A1,Ubiquiti Rocket 5AC ,Sector,ANT-1,TEST-SITE-RKT-S120-E,Tower,250 ft,Mesh 180,20,10.1.1.1,10.2.2.1,29,"Bought by X | Sector by Y"
CLUB,,Mikrotik hAP AC3,Stock,NA,TEST-SITE-AC3,Tower,Bench Height,NA,NA,10.1.1.2,10.2.2.33,29,
,,,,,,,,,,,,,
CLUB,SW-1,TP-Link switch,NA,NA,TEST-SITE-SW01,Shack,Bench Height,NA,NA,NA,NA,NA,
,Note: a free text line with no node name,,,,,,,,,,,,
'''


def test_parse_skips_blank_and_note_rows():
    rows, error = node_inventory.parse_csv('﻿' + CSV)
    assert error is None
    assert [r['node_name'] for r in rows] == ['test-site-rkt-s120-e', 'test-site-ac3', 'test-site-sw01']
    rkt = rows[0]
    assert rkt['model'] == 'Ubiquiti Rocket 5AC' and rkt['device_serial'] == 'SER-A1'
    assert rkt['antenna_serial'] == 'ANT-1' and rkt['channel'] == 'Mesh 180'
    assert rows[1]['device_serial'] is None and rows[1]['antenna_serial'] is None   # empty / NA
    assert rows[2]['mesh_address'] is None


def test_parse_errors():
    assert node_inventory.parse_csv('')[1]
    assert node_inventory.parse_csv('a,b\n1,2\n')[1]


def test_match_by_name_then_ip(mesh):
    mesh.node('test-site-ac3', ip='10.9.9.9')
    mesh.node('test-site-rkt-e', ip='10.2.2.1')        # hostname differs from the sheet: LAN address matches
    s, error = node_inventory.import_csv(CSV, source='inv.csv')
    assert error is None and s['count'] == 3 and s['matched'] == 2
    assert s['unmatched'] == ['test-site-sw01']
    assert node_inventory.for_node('test-site-ac3')['model'] == 'Mikrotik hAP AC3'
    rkt = node_inventory.for_node('TEST-SITE-RKT-E')
    assert rkt['node_name'] == 'test-site-rkt-s120-e' and rkt['device_serial'] == 'SER-A1'
    assert node_inventory.for_node('unknown') is None


def test_reimport_replaces(mesh):
    node_inventory.import_csv(CSV)
    s, _ = node_inventory.import_csv(CSV.split('\n')[0] + '\nCLUB,S2,M,A,,ONLY-ONE,L,1,,,,,,\n')
    assert s['count'] == 1 and node_inventory.for_node('test-site-ac3') is None


def test_api_hidden_until_logged_in(mesh, monkeypatch):
    import app as app_module
    mesh.node('test-site-ac3', ip='10.9.9.9')
    node_inventory.import_csv(CSV)
    client = app_module.app.test_client()
    monkeypatch.setattr(auth, 'enabled', lambda: True)
    monkeypatch.setattr(auth, 'logged_in', lambda: False)
    r = client.get('/api/node-inventory/test-site-ac3')
    assert r.status_code == 200 and r.get_json() == {'hidden': True}
    assert client.get('/api/node-inventory').get_json() == {'hidden': True}
    monkeypatch.setattr(auth, 'logged_in', lambda: True)
    d = client.get('/api/node-inventory/test-site-ac3').get_json()
    assert d['item']['model'] == 'Mikrotik hAP AC3' and d['count'] == 3


def test_api_import(mesh):
    import app as app_module
    r = app_module.app.test_client().post('/api/node-inventory/import', json={'text': CSV, 'source': 'x.csv'})
    assert r.status_code == 200 and r.get_json()['count'] == 3
    r = app_module.app.test_client().post('/api/node-inventory/import', json={'text': 'nope'})
    assert r.status_code == 400
