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
    """Ping each cabled peer of one router in turn."""
    node = database.get_node(src)
    if not node or not node.get('ip') or not node.get('is_active'):
        return 0  # router not answering: its own node record shows that
    done = 0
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
        done += 1
    return done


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
        total = sum(pool.starmap(_ping_from, by_src.items()))
    except ImportError:
        total = sum(_ping_from(s, d) for s, d in by_src.items())
    logger.info('DtD ping round: %d cable links from %d routers', total, len(by_src))
    return total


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
