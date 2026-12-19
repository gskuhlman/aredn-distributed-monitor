"""Hand-entered service checks (service_check.add_manual): links a node does
not advertise, such as the EOC PBX web page behind NM5PB's node (2026-12-19)."""
import gateway
import service_check


def test_manual_service_is_checked_alarmed_and_removable(mesh, monkeypatch):
    mesh.node('nm5pb-eoc-vm')
    monkeypatch.setattr(gateway, 'is_reachable', lambda: True)
    answers = {'ok': False}
    probed = []

    def probe(s, eff=None):
        probed.append(s)
        return (answers['ok'], None if answers['ok'] else 'connect timeout', 5, 'http')
    monkeypatch.setattr(service_check, 'probe', probe)

    assert service_check.add_manual('NM5PB-EOC-VM', 'EOC PBX web', 'udp://x:1')[1]      # can't be checked
    assert service_check.add_manual('w0zz-nope', 'X', 'https://x:8089/')[1] == 'no node named w0zz-nope'
    row, err = service_check.add_manual('NM5PB-EOC-VM', 'EOC PBX web', 'https://pbx-eoc:8089/', '10.92.106.241', by='W0GSK')
    assert err is None and row['node_name'] == 'nm5pb-eoc-vm'
    events = []
    for _ in range(service_check.defaults()['fails']):
        events += service_check.run(force=True)['events']
    assert probed[0]['link'] == 'https://pbx-eoc:8089/' and probed[0]['ip'] == '10.92.106.241'
    assert [e['event_type'] for e in events] == ['service_down']           # not dropped as unadvertised
    rep = service_check.report(history=False)
    s = next(x for x in rep['services'] if x['service_name'] == 'EOC PBX web')
    assert s['manual'] and s['state'] == 'alarm' and rep['manual'][0]['added_by'] == 'W0GSK'

    answers['ok'] = True
    assert [e['event_type'] for e in service_check.run(force=True)['events']] == ['service_restored']

    assert service_check.remove('nm5pb-eoc-vm', 'EOC PBX web')
    assert service_check.manual_list() == []
    assert service_check.run(force=True)['events'] == []
    assert not any(x['service_name'] == 'EOC PBX web' for x in service_check.report(history=False)['services'])


def test_advertised_service_wins_over_manual(mesh):
    mesh.node('w0aa-col-ac3')
    with service_check.database.get_connection() as conn:
        conn.execute("INSERT INTO services (node_name, name, protocol, link, ip) VALUES ('w0aa-col-ac3', 'PBX', 'tcp', 'https://pbx:8089/', NULL)")
    service_check.add_manual('w0aa-col-ac3', 'PBX', 'https://10.0.0.9:8089/')
    with service_check.database.get_connection() as conn:
        rows = [r for r in service_check._services(conn) if r['name'] == 'PBX']
    assert len(rows) == 1 and not rows[0]['manual']
