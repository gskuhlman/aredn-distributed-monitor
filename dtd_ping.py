"""Ping history for cable (DtD) links, measured from the router end.

The RF ping round pings each RF link's far node from the collector, which
measures the whole route. A cable link is better measured from the node on
it: every DTD_PING_MINUTES the router (the end with more cable links, e.g. a
hAP ac3 feeding its sector radios) pings each cabled neighbour through its own
ping CGI (/cgi-bin/ping, 5 packets, read-only). A healthy cable answers in
about 1 ms with no loss; loss or tens of ms point at the cable, the switch or
an overloaded node.

Rows go to dtd_ping_history (not link_history, whose ping aggregates are RF).
Pings from one router run one at a time; routers run in parallel.

Cable alarm (TODO #144): a pair with loss >= ALARM_LOSS_PCT or an average over
ALARM_MS in ALARM_ROUNDS rounds in a row logs `cable_link_poor` (warning, node =
the pinging end, "Cable link to <peer>: ..."); as many good rounds clear it
(`cable_link_ok`). State in dtd_ping_state; maintenance windows respected.
"""
import logging
from collections import defaultdict
from datetime import datetime, timedelta

import config
import database
import gateway
import rf_stats

logger = logging.getLogger(__name__)
TS_FMT = '%Y-%m-%d %H:%M:%S'
ALARM_LOSS_PCT = 20.0
ALARM_MS = 20.0          # self-test marginal limit for a cable hop
ALARM_ROUNDS = 2
_tables_ready = False


def ensure_tables():
    global _tables_ready
    if _tables_ready:
        return
    with database.get_connection() as conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS dtd_ping_history (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            timestamp TEXT NOT NULL,
                            source_node TEXT NOT NULL,
                            target_node TEXT NOT NULL,
                            ping_min REAL, ping_avg REAL, ping_max REAL,
                            ping_loss REAL, jitter REAL)''')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_dtd_ping_src ON dtd_ping_history(source_node, timestamp)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_dtd_ping_tgt ON dtd_ping_history(target_node, timestamp)')
        conn.execute('''CREATE TABLE IF NOT EXISTS dtd_ping_state (
                            source_node TEXT NOT NULL, target_node TEXT NOT NULL,
                            active INTEGER NOT NULL DEFAULT 0, bad_count INTEGER NOT NULL DEFAULT 0,
                            good_count INTEGER NOT NULL DEFAULT 0, since TEXT, detail TEXT, updated_at TEXT,
                            PRIMARY KEY (source_node, target_node))''')
        conn.commit()
    _tables_ready = True


def cable_pairs(links=None):
    """[(router, peer)] once per cabled pair, pinged from the end with more
    cable links (ties: the first name). Only current ('good') DtD links."""
    if links is None:
        with database.get_connection() as conn:
            links = [dict(r) for r in conn.execute(
                "SELECT source_node, target_node FROM links WHERE UPPER(link_type) = 'DTD' AND status = 'good'")]
    degree = defaultdict(set)
    for l in links:
        a, b = l['source_node'], l['target_node']
        if a != b:
            degree[a].add(b)
            degree[b].add(a)
    pairs = set()
    for a, peers in degree.items():
        for b in peers:
            src, dst = sorted((a, b), key=lambda n: (-len(degree[n]), n))
            pairs.add((src, dst))
    return sorted(pairs)


def record(src, dst, res, now=None):
    ensure_tables()
    ts = (now or datetime.now()).strftime(TS_FMT)
    res = res or {}
    loss = res.get('loss')
    if not res:
        loss = 100.0  # the CGI answered nothing usable: count it as lost
    with database.get_connection() as conn:
        conn.execute('''INSERT INTO dtd_ping_history (timestamp, source_node, target_node, ping_min, ping_avg,
                            ping_max, ping_loss, jitter) VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
                     (ts, src, dst, res.get('min'), res.get('avg'), res.get('max'), loss, res.get('jitter')))
        conn.commit()


def _ping_from(src, jobs):
    """Ping each cabled peer of one router in turn; [(src, dst, res)] recorded."""
    node = database.get_node(src)
    if not node or not node.get('ip') or not node.get('is_active'):
        return []  # router not answering: its own node record shows that
    done = []
    for dst in jobs:
        peer = database.get_node(dst)
        addr = (peer or {}).get('ip') or dst
        try:
            res = rf_stats.ping_via_aredn(addr, source_node_ip=node['ip'])
        except Exception as exc:
            logger.warning('DtD ping %s -> %s failed: %s', src, dst, exc)
            res = None
        if res is None and gateway.failure_is_ours():
            return done  # our own path onto the mesh is gone
        record(src, dst, res)
        done.append((src, dst, res))
    return done


def judge(res):
    """Problem text for one round's result, or None when the cable looks fine."""
    if not res:
        return 'no answer (100% loss)'
    loss, avg = res.get('loss'), res.get('avg')
    bits = []
    if loss is not None and loss >= ALARM_LOSS_PCT:
        bits.append(f'{loss:.0f}% loss')
    if avg is not None and avg > ALARM_MS:
        bits.append(f'{avg:.1f} ms average (a cable answers in about 1 ms)')
    return ', '.join(bits) or None


def evaluate(results, now=None):
    """Update the alarm state from one round; returns the events logged."""
    import maintenance
    ensure_tables()
    now_s = (now or datetime.now()).strftime(TS_FMT)
    events = []
    with database.get_connection() as conn:
        for src, dst, res in results:
            row = conn.execute('SELECT * FROM dtd_ping_state WHERE source_node = ? AND target_node = ?',
                               (src, dst)).fetchone()
            st = dict(row) if row else {'active': 0, 'bad_count': 0, 'good_count': 0, 'since': None, 'detail': None}
            problem = judge(res)
            if problem:
                st['bad_count'] += 1
                st['good_count'] = 0
                st['detail'] = problem
                if not st['active'] and st['bad_count'] >= ALARM_ROUNDS:
                    if maintenance.is_in_maintenance(src, peer=dst):
                        st['bad_count'] = 0
                    else:
                        st['active'], st['since'] = 1, now_s
                        events.append(('cable_link_poor', src, f'Cable link to {dst}: {problem} in '
                                       f'{ALARM_ROUNDS} rounds in a row. Check the cable, the switch port and '
                                       f'both nodes\' load.', 'warning'))
            else:
                st['good_count'] += 1
                st['bad_count'] = 0
                if st['active'] and st['good_count'] >= ALARM_ROUNDS:
                    st['active'], st['since'] = 0, None
                    events.append(('cable_link_ok', src, f'Cable link to {dst}: answering normally again', 'info'))
            conn.execute('''INSERT OR REPLACE INTO dtd_ping_state (source_node, target_node, active, bad_count,
                                good_count, since, detail, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
                         (src, dst, st['active'], st['bad_count'], st['good_count'], st['since'], st['detail'], now_s))
        conn.commit()
    for ev in events:
        database.log_event(*ev)
    return events


def alarms():
    """Active cable alarms [{source_node, target_node, since, detail}]."""
    ensure_tables()
    with database.get_connection() as conn:
        return [dict(r) for r in conn.execute('SELECT source_node, target_node, since, detail FROM dtd_ping_state '
                                              'WHERE active = 1 ORDER BY since')]


def run_round():
    if not gateway.is_reachable():
        logger.info('Skipping DtD ping round: %s', gateway.unreachable_message())
        return 0
    by_src = defaultdict(list)
    for src, dst in cable_pairs():
        by_src[src].append(dst)
    if not by_src:
        return 0
    try:
        import eventlet
        pool = eventlet.GreenPool(min(8, len(by_src)))
        results = [r for part in pool.starmap(_ping_from, by_src.items()) for r in part]
    except ImportError:
        results = [r for s, d in by_src.items() for r in _ping_from(s, d)]
    logger.info('DtD ping round: %d cable links from %d routers', len(results), len(by_src))
    try:
        evaluate(results)
    except Exception:
        logger.exception('DtD cable alarm check failed')
    return len(results)


def history(name, hours=24):
    """{peer: [{timestamp, avg, min, max, loss, jitter, from}]} for each cable
    link of `name`, whichever end pinged."""
    ensure_tables()
    since = (datetime.now() - timedelta(hours=hours)).strftime(TS_FMT)
    out = defaultdict(list)
    with database.get_connection() as conn:
        for r in conn.execute('''SELECT timestamp, source_node, target_node, ping_min, ping_avg, ping_max,
                                        ping_loss, jitter FROM dtd_ping_history
                                 WHERE (source_node = ? OR target_node = ?) AND timestamp >= ?
                                 ORDER BY timestamp''', (name, name, since)):
            peer = r['target_node'] if r['source_node'] == name else r['source_node']
            out[peer].append({'timestamp': r['timestamp'], 'avg': r['ping_avg'], 'min': r['ping_min'],
                              'max': r['ping_max'], 'loss': r['ping_loss'], 'jitter': r['jitter'],
                              'from': r['source_node']})
    return dict(out)


def summary(a, b, hours=24):
    """Window stats for one cable pair (self-test), or None without samples."""
    rows = history(a, hours).get(b) or []
    if not rows:
        return None
    avgs = [r['avg'] for r in rows if r['avg'] is not None]
    losses = [r['loss'] for r in rows if r['loss'] is not None]
    return {'samples': len(rows), 'avg_ms': round(sum(avgs) / len(avgs), 2) if avgs else None,
            'max_ms': max((r['max'] for r in rows if r['max'] is not None), default=None),
            'loss_avg': round(sum(losses) / len(losses), 1) if losses else None,
            'total_loss': sum(1 for x in losses if x >= 100), 'last': rows[-1]['timestamp']}


def cleanup():
    ensure_tables()
    cutoff = (datetime.now() - timedelta(hours=config.HISTORY_RETENTION_HOURS)).strftime(TS_FMT)
    with database.get_connection() as conn:
        n = conn.execute('DELETE FROM dtd_ping_history WHERE timestamp < ?', (cutoff,)).rowcount
        conn.commit()
    return n


def install(scheduler):
    if config.DTD_PING_MINUTES <= 0:
        return
    scheduler.add_job(run_round, 'interval', minutes=config.DTD_PING_MINUTES, id='dtd_ping',
                      replace_existing=True, max_instances=1, coalesce=True,
                      next_run_time=datetime.now() + timedelta(seconds=90))
