"""Lossy hop locator (TODO #143): where along the path are packets lost?

1. Traceroute from the monitor to the node (rf_stats.traceroute_local), or use
   the hops given.
2. Ping every hop from the monitor (MONITOR_COUNT packets, in parallel), like
   mtr: loss that starts at a hop and stays at every later hop points at the
   segment just before it; loss at one hop only is ICMP rate limiting on that
   hop and is ignored.
3. Ping each segment from its near end: for hop i that is an AREDN node, its own
   ping page (/cgi-bin/ping) pings hop i+1 (one request per node at a time).
   This measures the segment itself, without the path to it.

The verdict names the first segment whose own ping loses LOSS_PCT+ or, without
segment pings, where the monitor's loss begins and persists. Read-only: only
pings and one traceroute.
"""
import logging
import time

import database
import gateway
import rf_stats

logger = logging.getLogger(__name__)
MONITOR_COUNT = 10
MONITOR_WAIT = 3
LOSS_PCT = 10.0
PERSIST_PCT = 5.0       # later hops must lose at least this much for loss to count as real


def _pool(n):
    try:
        import eventlet
        return eventlet.GreenPool(n)
    except ImportError:
        return None


def _imap(fn, items, size=12):
    def safe(x):
        try:
            return fn(*x)
        except Exception as exc:
            logger.warning('hop-loss probe failed: %s', exc)
            return None
    pool = _pool(size)
    return [safe(x) for x in items] if pool is None else list(pool.imap(safe, items))


def _node_ips():
    """{ip: name} for nodes with an address (hops are named from this)."""
    try:
        return database.get_ip_name_map()
    except Exception:
        return {}


def _lossy(res):
    return res is None or (res.get('loss') or 0) >= LOSS_PCT


def analyse(hops):
    """Verdict from hops carrying `monitor` and `segment` results (pure)."""
    seg_bad = [h for h in hops if h.get('segment_tested') and _lossy(h.get('segment'))]
    if seg_bad:
        h = seg_bad[0]
        s = h.get('segment')
        loss = 100.0 if s is None else s.get('loss')
        return {'status': 'fail' if loss >= 50 else 'marginal', 'segment': [h['from'], h['name']],
                'loss_pct': loss, 'basis': 'segment',
                'text': f"{h['from']} → {h['name']} loses {loss:.0f}% when {h['from']} pings it itself: "
                        f"the loss is on that hop (radio link, cable or the far node)."}
    # mtr style: first hop where monitor loss begins and persists to the end.
    tested = [h for h in hops if 'monitor' in h]
    for i, h in enumerate(tested):
        m = h['monitor']
        loss = 100.0 if m is None else (m.get('loss') or 0)
        if loss < LOSS_PCT:
            continue
        later = tested[i + 1:]
        if all((100.0 if x['monitor'] is None else (x['monitor'].get('loss') or 0)) >= PERSIST_PCT for x in later):
            prev = tested[i - 1]['name'] if i else 'the monitor'
            return {'status': 'fail' if loss >= 50 else 'marginal', 'segment': [prev, h['name']], 'loss_pct': loss,
                    'basis': 'monitor',
                    'text': f"Loss starts at {h['name']} ({loss:.0f}% from the monitor) and stays on every hop "
                            f"after it: look at {prev} → {h['name']}."}
    end = tested[-1]['monitor'] if tested else None
    if tested and end is not None and (end.get('loss') or 0) < LOSS_PCT:
        return {'status': 'pass', 'segment': None, 'loss_pct': end.get('loss'), 'basis': 'monitor',
                'text': 'No hop loses packets beyond what a busy node drops to ICMP.'}
    return {'status': 'info', 'segment': None, 'loss_pct': None, 'basis': None,
            'text': 'Loss could not be placed on one hop (it comes and goes, or hops do not answer pings).'}


def locate(target, hops=None, segments=True):
    """Find the lossy hop on the path from the monitor to `target` (node name
    or IP). Returns {target, ip, hops, verdict, duration_s} or {error}."""
    started = time.monotonic()
    if not gateway.is_reachable():
        return {'error': gateway.unreachable_message()}
    node = database.get_node(target)
    ip = (node or {}).get('ip') or target
    if hops is None:
        trace = rf_stats.traceroute_local(ip)
        hops = (trace or {}).get('hops') or []
    if not hops:
        return {'target': target, 'ip': ip, 'error': 'traceroute from the monitor returned no hops'}
    names = _node_ips()
    out = []
    for h in hops:
        hip = h.get('ip')
        if not hip:
            out.append({'hop': h.get('hop'), 'ip': None, 'name': '*', 'node': None})
            continue
        name = names.get(hip) or (h.get('host') if h.get('host') != hip else None)
        out.append({'hop': h.get('hop'), 'ip': hip, 'name': name or hip, 'node': names.get(hip)})
    # 2. monitor -> each hop
    pinged = [h for h in out if h['ip']]
    for h, res in zip(pinged, _imap(rf_stats.ping_node, [(h['ip'], MONITOR_COUNT, MONITOR_WAIT) for h in pinged])):
        h['monitor'] = res
    # 3. each segment from its near end (AREDN nodes only)
    if segments:
        # Hops that don't answer the traceroute ('*') are bridged: the last hop
        # with an address pings the next one that has one.
        jobs, idx, srcs = [], [], []
        prev = None
        for i, b in enumerate(out):
            if not b['ip']:
                continue
            if prev is not None and prev.get('node'):
                jobs.append((rf_stats.ping_via_aredn, b['ip'], prev['ip']))
                idx.append(i)
                srcs.append(prev['name'])
            prev = b
        res = _imap(lambda fn, t, s: fn(t, source_node_ip=s), jobs, size=6)
        for i, r, src in zip(idx, res, srcs):
            out[i]['segment'] = r
            out[i]['segment_tested'] = True
            out[i]['from'] = src
    return {'target': target, 'ip': ip, 'hops': out, 'verdict': analyse(out),
            'duration_s': round(time.monotonic() - started, 1)}
