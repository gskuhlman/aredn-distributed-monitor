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


def test_api_admins_only(mesh, monkeypatch):
    import app as app_module
    mesh.node('test-site-ac3', ip='10.9.9.9')
    node_inventory.import_csv(CSV)
    client = app_module.app.test_client()
    monkeypatch.setattr(auth, 'is_admin', lambda: False)        # e.g. a logged-in node owner
    for url in ('/api/node-inventory/test-site-ac3', '/api/node-inventory', '/api/inventory'):
        r = client.get(url)
        assert r.status_code == 200 and r.get_json() == {'hidden': True}, url
    monkeypatch.setattr(auth, 'is_admin', lambda: True)
    d = client.get('/api/node-inventory/test-site-ac3').get_json()
    assert d['item']['model'] == 'Mikrotik hAP AC3' and d['count'] == 3
    assert client.get('/api/inventory?scope=all').get_json()['count'] == 3


def test_report_groups_and_scope(mesh):
    import database
    mesh.node('test-site-ac3', ip='10.2.2.33', description='Shack router, call 319-555-0100', lat=42.0, lon=-91.6,
              model='hAP ac3', rf_channel='180', rf_frequency=5900, rf_chanbw=20)
    mesh.node('test-site-rkt-e', ip='10.2.2.1')
    mesh.node('kd0abc-home', ip='10.3.3.1')
    mesh.link('test-site-rkt-e', 'test-site-ac3', mac_address='AA:BB:CC:00:11:22', canonical_ip='10.1.1.2')
    with database.get_connection() as conn:
        conn.execute("INSERT INTO selected_nodes (node_name) VALUES ('kd0abc-home')")
    node_inventory.import_csv(CSV)

    rep = node_inventory.report('all')
    assert rep['count'] == 4 and rep['sheet_only'] == 1 and rep['not_in_sheet'] == 1
    assert [g['location'] for g in rep['groups']] == ['Shack', 'Tower', 'No location']
    tower = rep['groups'][1]['callsigns']
    assert [c['callsign'] for c in tower] == ['Other']        # TEST-SITE is not a callsign
    rows = {r['node'] or r['sheet_name']: r for g in rep['groups'] for c in g['callsigns'] for r in c['rows']}
    ac3 = rows['test-site-ac3']
    assert ac3['mesh_ip'] == '10.1.1.2' and ac3['lan_ip'] == '10.2.2.33'
    assert ac3['macs'] == ['aa:bb:cc:00:11:22'] and ac3['contact'] == ['319-555-0100']
    assert ac3['channel'] == '180' and ac3['ownership'] == 'CLUB' and ac3['lat'] == 42.0
    rkt = rows['test-site-rkt-e']
    assert rkt['device_serial'] == 'SER-A1' and rkt['antenna_serial'] == 'ANT-1' and rkt['antenna'] == 'Sector'
    assert rows['kd0abc-home']['callsign'] == 'KD0ABC' and not rows['kd0abc-home']['in_sheet']
    assert rows['test-site-sw01']['node'] is None

    sel = node_inventory.report('selected')
    assert sel['count'] == 1 and sel['groups'][0]['callsigns'][0]['rows'][0]['node'] == 'kd0abc-home'


def test_api_import(mesh):
    import app as app_module
    r = app_module.app.test_client().post('/api/node-inventory/import', json={'text': CSV, 'source': 'x.csv'})
    assert r.status_code == 200 and r.get_json()['count'] == 3
    r = app_module.app.test_client().post('/api/node-inventory/import', json={'text': 'nope'})
    assert r.status_code == 400
