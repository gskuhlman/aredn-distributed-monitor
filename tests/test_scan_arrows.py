"""On the Air arrows: state from the last two complete scans (tape.py)."""

from datetime import datetime, timedelta

import database
import tape

FMT = '%Y-%m-%d %H:%M:%S'


def _poll(node, t, ok):
    with database.get_connection() as conn:
        conn.execute('INSERT INTO node_health_history (node_name, timestamp, reachable) VALUES (?, ?, ?)',
                     (node, t.strftime(FMT), 1 if ok else 0))


def test_up_missed_down(mesh):
    now = datetime.now()
    scan1, scan2, scan3 = now - timedelta(minutes=15), now - timedelta(minutes=10), now - timedelta(minutes=5)
    for n in ('a-up', 'b-missed', 'c-down', 'd-gone'):
        mesh.node(n)
    for t in (scan1, scan2, scan3):
        _poll('a-up', t, True)
    _poll('b-missed', scan2, True)
    _poll('b-missed', scan3 + timedelta(seconds=2), False)       # same scan, a few seconds later
    _poll('c-down', scan2, False)
    _poll('c-down', scan3, False)
    _poll('d-gone', scan1, True)                                  # not polled in the last two scans
    rep = tape.report(hours=24, now=now)
    state = {n['name']: n['scan_state'] for n in rep['nodes']}
    assert state == {'a-up': 'up', 'b-missed': 'missed', 'c-down': 'down', 'd-gone': 'down'}
    assert [s['start'] for s in rep['last_scans']] == [scan3.strftime(FMT), scan2.strftime(FMT)]


def test_scan_in_progress_is_skipped(mesh):
    now = datetime.now()
    mesh.node('a-node')
    _poll('a-node', now - timedelta(minutes=10), True)
    _poll('a-node', now - timedelta(minutes=5), True)
    _poll('other', now - timedelta(seconds=5), True)              # a scan still being written
    rep = tape.report(hours=24, now=now)
    assert {n['name']: n['scan_state'] for n in rep['nodes']}['a-node'] == 'up'
    assert rep['last_scans'][0]['start'] == (now - timedelta(minutes=5)).strftime(FMT)
