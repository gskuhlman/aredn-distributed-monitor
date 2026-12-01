"""'+ neighbours + permanent': the -connected scopes keep nodes tagged
permanent even when their link is gone, and the On the Air tape lists them
(slots the scanner ran without finding them show 'o', off the mesh)."""

from datetime import datetime, timedelta

import database
import reports
import tape

FMT = '%Y-%m-%d %H:%M:%S'


def _setup(mesh):
    mesh.node('w0gq-col-rkt-s')
    mesh.infra('w0gq-col-rkt-s', 'COL')
    mesh.node('kf9mt-home-litebeam')              # its link to COL S is gone
    mesh.node('kj0dx-qth-ub')
    mesh.link('w0gq-col-rkt-s', 'kj0dx-qth-ub')
    mesh.node('n0far-away')                       # not a neighbour, not permanent


def test_connected_scope_adds_permanent_nodes(mesh):
    _setup(mesh)
    with database.get_connection() as conn:
        before = reports.resolve_scope(conn, 'infrastructure-connected')
    assert before == {'w0gq-col-rkt-s', 'kj0dx-qth-ub'}
    database.set_node_tag('kf9mt-home-litebeam', 'permanent', True)
    with database.get_connection() as conn:
        assert reports.resolve_scope(conn, 'infrastructure-connected') == before | {'kf9mt-home-litebeam'}
        assert reports.resolve_scope(conn, 'infrastructure') == {'w0gq-col-rkt-s'}      # no checkbox, no extras
        assert 'kf9mt-home-litebeam' in reports.resolve_scope(conn, 'selected-connected')


def test_tape_keeps_a_permanent_node_off_the_mesh(mesh):
    _setup(mesh)
    database.set_node_tag('kf9mt-home-litebeam', 'permanent', True)
    now = datetime.now()
    with database.get_connection() as conn:
        # Heard 30 h ago (outside the window), then the scan stopped finding it.
        conn.execute('INSERT INTO node_health_history (node_name, timestamp, reachable) VALUES (?, ?, 1)',
                     ('kf9mt-home-litebeam', (now - timedelta(hours=30)).strftime(FMT)))
        for m in (5, 65, 125):
            conn.execute('INSERT INTO node_health_history (node_name, timestamp, reachable) VALUES (?, ?, 1)',
                         ('w0gq-col-rkt-s', (now - timedelta(minutes=m)).strftime(FMT)))
    rep = tape.report(hours=24, scope='infrastructure-connected', now=now)
    by = {n['name']: n for n in rep['nodes']}
    kf9mt = by['kf9mt-home-litebeam']
    assert kf9mt['permanent'] and not kf9mt['last_ok'] and kf9mt['polls'] == 0
    assert kf9mt['tape'].count('o') == 3 and set(kf9mt['tape']) == {'-', 'o'}   # only where the scanner ran
    assert kf9mt['last'] == (now - timedelta(hours=30)).strftime(FMT)
    assert rep['off_mesh'] == 1 and rep['headline']['text'] == '1 of 2 on the air'
    # Without the checkbox it is not listed.
    assert 'kf9mt-home-litebeam' not in {n['name'] for n in tape.report(hours=24, scope='infrastructure', now=now)['nodes']}


def test_permanent_node_that_answers_is_normal(mesh):
    _setup(mesh)
    database.set_node_tag('kj0dx-qth-ub', 'permanent', True)
    now = datetime.now()
    with database.get_connection() as conn:
        for n in ('kj0dx-qth-ub', 'w0gq-col-rkt-s'):
            conn.execute('INSERT INTO node_health_history (node_name, timestamp, reachable) VALUES (?, ?, 1)',
                         (n, (now - timedelta(minutes=5)).strftime(FMT)))
    kj = {n['name']: n for n in tape.report(hours=24, scope='infrastructure-connected', now=now)['nodes']}['kj0dx-qth-ub']
    assert kj['last_ok'] and 'o' not in kj['tape'] and kj['tape'].endswith('h')
