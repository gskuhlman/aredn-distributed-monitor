"""Node page: last seen / last ping / last SSH, stale after 3 scans."""
from datetime import datetime, timedelta

import database
import node_contact

FMT = '%Y-%m-%d %H:%M:%S'


def _row(node, t, ok=1, via=None):
    with database.get_connection() as conn:
        conn.execute('INSERT INTO node_health_history (node_name, timestamp, reachable, probe_via) VALUES (?, ?, ?, ?)',
                     (node, t.strftime(FMT), ok, via))


def test_ping_via_neighbour_and_staleness(mesh):
    now = datetime.now().replace(microsecond=0)
    scans = [now - timedelta(minutes=m) for m in (20, 15, 10, 5)]
    for t in scans:
        _row('other', t)                                   # defines the scans
    _row('sq', scans[0])                                    # last direct poll: 4 scans ago
    _row('sq', scans[3] + timedelta(seconds=90), via='hap')  # neighbour ping, recent
    c = node_contact.contact('sq', last_seen=scans[0].strftime(FMT), now=now)
    assert c['last_seen']['stale'] is True
    assert c['last_ping']['via'] == 'hap' and c['last_ping']['stale'] is False
    assert c['last_ssh'] is None

    c = node_contact.contact('other', last_seen=scans[3].strftime(FMT), now=now)
    assert c['last_seen']['stale'] is False and c['last_ping']['via'] is None
    # Exactly 3 scans ago (start of the 3rd newest) is not stale; older is.
    assert node_contact.contact('x', last_seen=scans[1].strftime(FMT), now=now)['last_seen']['stale'] is False
    assert node_contact.contact('x', last_seen=scans[0].strftime(FMT), now=now)['last_seen']['stale'] is True


def test_ssh_staleness(mesh):
    now = datetime.now().replace(microsecond=0)
    with database.get_connection() as conn:
        conn.execute('CREATE TABLE IF NOT EXISTS ssh_status (node_name TEXT PRIMARY KEY, last_try TEXT, last_ok TEXT, error TEXT)')
        conn.execute('INSERT INTO ssh_status (node_name, last_try, last_ok) VALUES (?, ?, ?)',
                     ('a', now.strftime(FMT), (now - timedelta(minutes=14)).strftime(FMT)))
        conn.execute('INSERT INTO ssh_status (node_name, last_try, last_ok, error) VALUES (?, ?, ?, ?)',
                     ('b', now.strftime(FMT), (now - timedelta(hours=3)).strftime(FMT), 'timeout'))
    assert node_contact.contact('a', now=now)['last_ssh']['stale'] is False
    b = node_contact.contact('b', now=now)['last_ssh']
    assert b['stale'] is True and b['error'] == 'timeout'


def test_bulk_contacts_match_single(mesh):
    now = datetime.now().replace(microsecond=0)
    scans = [now - timedelta(minutes=m) for m in (20, 15, 10, 5)]
    for t in scans:
        _row('other', t)
    _row('sq', scans[0])
    _row('sq', scans[3] + timedelta(seconds=90), via='hap')
    bulk = node_contact.contacts(['sq', 'other', 'nobody'], now=now)
    assert bulk['sq']['last_ping']['via'] == 'hap' and bulk['sq']['last_ping']['stale'] is False
    assert bulk['other']['last_ping']['via'] is None
    assert bulk['nobody']['last_ping'] is None and bulk['nobody']['last_ssh'] is None
