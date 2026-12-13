"""Syslog review (syslog_review.py, TODO #163): templates, counting and flags."""
from datetime import datetime, timedelta

import config
import database
import syslog_review as sr
import syslog_rx

TS = '%Y-%m-%d %H:%M:%S'
_seq = [0]


def add(node, program, message, at, n=1):
    syslog_rx.ensure_tables()
    with database.get_connection() as conn:
        for _ in range(n):
            _seq[0] += 1
            conn.execute('INSERT INTO syslog_messages (received_at, node_name, program, message, source, hash) '
                         'VALUES (?, ?, ?, ?, ?, ?)', (at.strftime(TS), node, program, message, 'commdeck',
                                                       f'h{_seq[0]}'))


def test_template_replaces_numbers_addresses_and_kernel_stamp():
    p, t = sr.template('kernel', '[ 1234.5678] qca8k-ipq4019 c000000.switch lan3: Link is Down')
    assert p == 'kernel' and t == 'qcaNk-ipqN <hex>.switch lanN: Link is Down'
    assert sr.template('netifd', "Network device 'lan3' link is down") == \
        sr.template('netifd', "Network device 'lan4' link is down")
    _, t = sr.template('hostapd', 'wlan0: STA 9c:13:9e:9f:b7:4c IEEE 802.11: associated (aid 1)')
    assert '<mac>' in t
    _, t = sr.template('babeld_wrapper[24635]', 'install_route(10.1.2.3/32 from 0.0.0.0/0)')
    assert t == 'install_route(<ip> from <ip>)'
    assert sr.template('netifd', "Interface 'wgcF4El7K' is now down") == \
        sr.template('netifd', "Interface 'wgc7Gv3vvqF' is now down")
    hint = sr.search_hint("Network device 'lanN' link is down")
    assert hint and hint in "Network device 'lan3' link is down"


def test_benign_and_dump_lines():
    assert sr.benign('netifd', 'wan (N): udhcpc: sending renew to server <ip>')
    assert sr.benign('kernel', 'N <hex> N N <hex> N')               # stack dump
    assert not sr.benign('kernel', '------------[ cut here ]------------')
    assert not sr.benign('kernel', "qcaNk-ipqN <hex>.switch lanN: Link is Down")


def test_review_flags_serious_new_spike_and_constant(mesh, monkeypatch):
    now = datetime.now().replace(minute=30, second=0, microsecond=0)
    old = now - timedelta(days=5)
    # history: a week of quiet lines on both nodes, a few port flaps a day on 'b'
    for d in range(1, 9):
        add('a', 'netifd', 'Interface wan is now up', now - timedelta(days=d))
        add('b', 'netifd', "Network device 'lan2' link is down", now - timedelta(days=d), n=2)
    add('a', 'kernel', '[ 5.1] ------------[ cut here ]------------', now - timedelta(hours=2))
    add('a', 'babeld', 'kernel_route(ADD): Operation not permitted', now - timedelta(hours=1), n=400)  # new + constant
    add('b', 'netifd', "Network device 'lan2' link is down", now - timedelta(hours=3), n=60)          # spike
    add('b', 'netifd', 'wan (1): udhcpc: sending renew to server 10.0.0.1', now - timedelta(hours=1), n=500)  # benign
    assert sr.update(now=now) > 0
    assert sr.update(now=now) == 0                      # nothing left to count
    r = sr.review(24, now=now)
    got = {(f['node'], f['template']): f for f in r['findings']}
    cut = got[('a', '------------[ cut here ]------------')]
    assert cut['kind'] == 'serious'
    route = got[('a', 'kernel_route(ADD): Operation not permitted')]
    assert route['kinds'] == ['new', 'constant'] and route['mesh_new'] and route['count'] == 400
    flap = got[('b', "Network device 'lanN' link is down")]
    assert 'spike' in flap['kinds'] and flap['usual_per_day'] == 2.0
    assert not any('udhcpc' in t for _, t in got)
    assert r['benign_lines'] == 500
    assert r['counts']['serious'] == 1
    # one node only
    assert {f['node'] for f in sr.review(24, 'B', now=now)['findings']} == {'b'}
    # mute on one node hides it there; un-mute brings it back
    sr.mute(flap['hash'], 'b', 'bad cable, owner told')
    assert ('b', "Network device 'lanN' link is down") not in {(f['node'], f['template']) for f in sr.review(24, now=now)['findings']}
    muted = [f for f in sr.review(24, now=now, include_muted=True)['findings'] if f['hash'] == flap['hash']]
    assert muted and muted[0]['muted']['reason'] == 'bad cable, owner told'
    assert sr.unmute(flap['hash'], 'b') == 1


def test_learning_node_gets_no_new_flags(mesh):
    now = datetime.now().replace(minute=30, second=0, microsecond=0)
    add('fresh', 'netifd', 'Interface lan is now up', now - timedelta(hours=5))
    add('fresh', 'kernel', '[ 1.0] Oops: something broke', now - timedelta(hours=4))
    sr.update(now=now)
    r = sr.review(24, now=now)
    assert r['learning'] == ['fresh']
    assert [f['kind'] for f in r['findings']] == ['serious']


def test_blind_infrastructure_nodes(mesh):
    mesh.infra('w0gq-col-rkt-n', 'COL')
    now = datetime.now()
    add('other', 'netifd', 'Interface lan is now up', now - timedelta(hours=1))
    sr.update(now=now)
    assert sr.review(24, now=now)['blind'] == ['w0gq-col-rkt-n']


def test_selftest_check(mesh):
    import node_selftest as st
    now = datetime.now().replace(minute=30, second=0, microsecond=0)
    for d in range(1, 6):
        add('x', 'netifd', 'Interface wan is now up', now - timedelta(days=d))
    ctx = {'syslog_7d': {'x': 5}}
    sr.update(now=now)
    assert st.t_sys_logreview(ctx, 'x')['status'] == st.PASS
    add('x', 'kernel', '[ 9.9] WARNING: CPU: 0 PID: 0 at net/mac80211/ibss.c:1206', now - timedelta(minutes=10))
    sr.update(now=now)
    r = st.t_sys_logreview(ctx, 'x')
    assert r['status'] == st.MARGINAL and 'serious' in r['value']
    assert st.t_sys_logreview({'syslog_7d': {}}, 'x') is None
