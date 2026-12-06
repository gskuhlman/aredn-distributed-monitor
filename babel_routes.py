"""Babel route costs into one node (node page "Babel route costs"), read live.

For the target node D and the nodes around it (up to MAX_DEPTH links out, plus
the hops of the monitor's own traceroute to D), each node V is read twice:
  - its mesh page (/a/mesh): `etx` there is Babel's refmetric for D, the cost
    from V's next hop onward (not V's full metric; checked against `babeld
    dump` on w0gq-mmc-ac2, 2026-12-06);
  - its LQM trackers (sysinfo lqm=1): `metric` is Babel's cost of the direct
    route to each neighbour, i.e. the link cost incl. the RTT penalty.
Then outward from D: V's next hop is the neighbour N whose full metric equals
V's refmetric, and V's full metric = cost(V, N) + refmetric. Every other
neighbour with a known metric is an alternative (cost(V, N') + full(N')), so
the table shows what each way in costs and why Babel picks the one it does.
Link costs change between reads (a lossy RF link's cost swings within seconds),
so a next hop that matches no neighbour is left as unknown.

Read-only: HTTP GETs of pages every node serves, and one traceroute.
"""
import json
import logging
import re
import threading
import time
from collections import deque

import requests

import babel_view
import database
import rf_stats
import sysinfo_http

logger = logging.getLogger(__name__)
MAX_DEPTH = 3
MAX_NODES = 45
HTTP_TIMEOUT = 15
MATCH_TOL = 8          # refmetric vs neighbour metric: an exact match
APPROX_FRAC = 0.5      # else the closest neighbour within half the refmetric, marked approximate
CACHE_SECONDS = 60
_cache = {}
_lock = threading.Lock()


def parse_etx(html):
    """{ip: refmetric} from an AREDN mesh page (`etx:[["ip",n],...]`), else None."""
    i = html.find('etx:[')
    if i < 0:
        return None
    j = i + 4
    depth = 0
    for k in range(j, len(html)):
        if html[k] == '[':
            depth += 1
        elif html[k] == ']':
            depth -= 1
            if depth == 0:
                break
    else:
        return None
    try:
        rows = json.loads(re.sub(r',\s*]', ']', html[j:k + 1]))
    except ValueError:
        return None
    return {r[0]: r[1] for r in rows if isinstance(r, list) and len(r) >= 2}


def parse_links(sysinfo):
    """{neighbour: {type, cost, rxcost, txcost, routable}} from live trackers."""
    out = {}
    trackers = (((sysinfo or {}).get('lqm') or {}).get('info') or {}).get('trackers') or {}
    for t in trackers.values():
        name = (t.get('hostname') or '').lower()
        if not name:
            continue
        cost = t.get('metric')
        if cost is None:        # LQM leaves `metric` empty when it blocks the link; Babel may still use it
            cost = babel_view._link_cost({'rxcost': t.get('rxcost'), 'txcost': t.get('txcost')})
        if cost is not None and cost >= babel_view.INFINITE:
            cost = None
        out[name] = {'type': babel_view._type(t.get('type')), 'cost': cost, 'rxcost': t.get('rxcost'),
                     'txcost': t.get('txcost'), 'routable': cost is not None, 'lqm_routable': bool(t.get('routable')),
                     'rtt': t.get('rtt'), 'routes': t.get('route_count')}
    return out


def _get(url):
    r = sysinfo_http.get(url, HTTP_TIMEOUT)
    r.raise_for_status()
    return r


def read_node(name, dest_ip):
    """{ref, links, error} for one node, live."""
    out = {'ref': None, 'links': {}, 'error': None}
    try:
        etx = parse_etx(_get(f'http://{name}.local.mesh/a/mesh').text)
        if etx is None:
            out['error'] = 'mesh page has no route costs'
        else:
            out['ref'] = etx.get(dest_ip)
    except requests.RequestException as exc:
        out['error'] = f'mesh page: {type(exc).__name__}'
    try:
        out['links'] = parse_links(_get(f'http://{name}.local.mesh/cgi-bin/sysinfo.json?lqm=1').json())
    except (requests.RequestException, ValueError) as exc:
        out['error'] = out['error'] or f'sysinfo: {type(exc).__name__}'
    return out


def resolve(dest, pages):
    """Full metric, next hop and alternatives for every node in `pages`
    ({node: {ref, links}}), working outward from `dest` (pure)."""
    full = {dest: 0}
    nexthop = {}
    approx = set()

    def match(v, p, exact):
        ref = p['ref']
        best = None
        for n, l in (p.get('links') or {}).items():
            if not l.get('routable') or n not in full:
                continue
            diff = abs(full[n] - ref)
            if diff > (MATCH_TOL if exact else max(MATCH_TOL, APPROX_FRAC * ref)):
                continue
            key = (diff, l['cost']) if not exact else (0, l['cost'])
            if best is None or key < best[0]:
                best = (key, n, l['cost'])
        return best

    # Exact matches first, all the way out; then approximate ones (link costs
    # that moved between reads), and exact again from those.
    for exact in (True, False, True, False):
        changed = True
        while changed:
            changed = False
            for v, p in pages.items():
                if v in full or p.get('ref') is None:
                    continue
                best = match(v, p, exact)
                if best:
                    full[v] = best[2] + p['ref']
                    nexthop[v] = best[1]
                    if not exact or best[1] in approx:
                        approx.add(v)
                    changed = True
            if not exact:
                break
    rows = []
    for v, p in pages.items():
        if v == dest:
            continue
        alts = []
        for n, l in (p.get('links') or {}).items():
            if n == nexthop.get(v) or n not in full:
                continue
            if nexthop.get(n) == v:          # its route goes back through v (split horizon)
                continue
            alts.append({'via': n, 'type': l['type'], 'link_cost': l['cost'] if l['routable'] else None,
                         'cost': (l['cost'] + full[n]) if l['routable'] else None,
                         'note': None if l['routable'] else
                         f"link not routable (rxcost {l.get('rxcost')}, txcost {l.get('txcost')})"})
        alts.sort(key=lambda a: (a['cost'] is None, a['cost'] or 0))
        nh = nexthop.get(v)
        rows.append({'node': v, 'ref': p.get('ref'), 'cost': full.get(v), 'via': nh,
                     'via_type': (p['links'].get(nh) or {}).get('type') if nh else None,
                     'link_cost': (p['links'].get(nh) or {}).get('cost') if nh else None,
                     'alternatives': alts, 'error': p.get('error'), 'approx': v in approx,
                     'unknown': p.get('ref') is not None and nh is None})
    rows.sort(key=lambda r: (r['cost'] is None, r['cost'] or 0, r['node']))
    return rows


def _neighbours_graph():
    with database.get_connection() as conn:
        nb = babel_view.neighbours(conn)
    graph = {}
    for s, rows in nb.items():
        for n in rows:
            graph.setdefault(s, set()).add(n['node'])
            graph.setdefault(n['node'], set()).add(s)
    return graph


def vantage_nodes(dest, graph, extra=()):
    """dest's neighbourhood by BFS (links out), plus `extra` (monitor path)."""
    depth = {dest: 0}
    q = deque([dest])
    while q and len(depth) < MAX_NODES:
        u = q.popleft()
        if depth[u] >= MAX_DEPTH:
            continue
        for v in sorted(graph.get(u, ())):
            if v not in depth and len(depth) < MAX_NODES:
                depth[v] = depth[u] + 1
                q.append(v)
    for e in extra:
        depth.setdefault(e, None)
    return depth


def _pool_map(fn, items, size=12):
    try:
        import eventlet
        pool = eventlet.GreenPool(size)
        return list(pool.imap(fn, items))
    except ImportError:
        return [fn(x) for x in items]


def report(name):
    """Live Babel route costs into `name`. Cached CACHE_SECONDS."""
    name = name.lower()
    with _lock:
        hit = _cache.get(name)
        if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
            return hit[1]
    started = time.monotonic()
    node = database.get_node(name)
    if not node or not node.get('ip'):
        return {'error': f'{name}: unknown node or no address'}
    ip = node['ip']
    names = database.get_ip_name_map()
    trace = []
    try:
        hops = (rf_stats.traceroute_local(ip) or {}).get('hops') or []
        trace = [names.get(h.get('ip')) for h in hops if names.get(h.get('ip'))]
    except Exception as exc:
        logger.warning('babel routes: traceroute failed: %s', exc)
    depth = vantage_nodes(name, _neighbours_graph(), extra=trace)
    order = list(depth)
    pages = dict(zip(order, _pool_map(lambda n: read_node(n, ip), order)))
    rows = resolve(name, pages)
    for r in rows:
        r['depth'] = depth.get(r['node'])
        r['on_monitor_path'] = r['node'] in trace
    links = [{'node': n, **l} for n, l in sorted((pages.get(name) or {}).get('links', {}).items(),
                                                   key=lambda kv: (kv[1]['type'] != 'RF', kv[0]))]
    res = {'node': name, 'ip': ip, 'links': links, 'routes': rows, 'monitor_path': trace,
           'read_at': time.strftime('%Y-%m-%d %H:%M:%S'), 'duration_s': round(time.monotonic() - started, 1),
           'node_error': (pages.get(name) or {}).get('error')}
    with _lock:
        _cache[name] = (time.monotonic(), res)
    return res
