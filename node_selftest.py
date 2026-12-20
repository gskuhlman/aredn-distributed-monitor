"""Full self-test of one node, its links and its neighbours (node page button).

Runs every check the monitor knows that does not disturb the node: live
probes (collector ping, sysinfo fetch, a traceroute from the collector, and
pings / traceroutes the node itself sends to each neighbour through its CGI)
plus every stored-data check (scanner history, SSH and Prometheus readings,
Mesh Health, the link diagnosis, clock, firmware, routing errors). It never
changes a setting, restarts anything or runs a WiFi scan.

Each test result is graded:
    pass      within the healthy range
    marginal  works, but outside the healthy range or a known weak setup
    fail      broken, or far outside the range
    info      a measurement with no pass mark (shown for context)
    skip      applies here, but there is no data to judge it

ADDING A TEST (do this whenever we learn something new about the mesh):
write a function and decorate it with @check(id, name, scope, group,
learned=...). `scope` is 'node' (runs on the node and on each neighbour),
'link' (each link of the node) or 'mesh' (once, for the node under test).
It gets (ctx, subject) and returns a result from _res(...), a list of them,
or None when it does not apply. `learned` says where the rule came from
(an analyst-notes finding, a date) so the catalog shows why it exists.
Add a case to tests/test_node_selftest.py.
"""
import logging
import re
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta

import config
import database
import gateway
import link_health
import mesh_diagnostics as md
import rf_stats
import scanner
import sysinfo_http

logger = logging.getLogger(__name__)
TS_FMT = '%Y-%m-%d %H:%M:%S'

PASS, MARGINAL, FAIL, INFO, SKIP = 'pass', 'marginal', 'fail', 'info', 'skip'
RANK = {FAIL: 0, MARGINAL: 1, SKIP: 2, INFO: 3, PASS: 4}
SEV_STATUS = {'critical': FAIL, 'warning': MARGINAL, 'info': INFO, 'ok': PASS}

# Thresholds owned here (others come from mesh_diagnostics / link_health).
CABLE_PING_GOOD_MS = 5.0      # a cable hop answers in ~1 ms (COL ac3 -> sectors 1.2 ms)
CABLE_PING_MARGINAL_MS = 20.0
TUNNEL_PING_GOOD_MS = 100.0
TUNNEL_PING_MARGINAL_MS = 250.0
WEB_SLOW_MS = 3000
MEM_FREE_GOOD_KB = 16 * 1024
MEM_FREE_LOW_KB = 8 * 1024
POLL_FAIL_GOOD_PCT = 5.0
UPTIME_RECENT_S = 3600
HAM_BANDS_MHZ = ((902, 928), (2390, 2450), (3300, 3500), (5650, 5925))
MAX_CGI_PER_NODE = 2          # parallel CGI requests sent to one node

# AREDN runs QCA4019 / QCA9888 radios NOHT (legacy rates, one stream, no
# aggregation) in mesh mode at 20 MHz or less (analyst notes, Dec 3 2026).
NOHT_MODELS = re.compile(r'SXTsq 5 ac|RBSXTsqG-5acD|LHG 5 ac|LHG XL 5 ac|LDF 5 ac|hAP ac2|hAP ac3|'
                         r'CPE710|GL-B1300|GL-B2200|GL-S1300|IPQ40', re.I)
# End of life per MikroTik and resellers (checked Dec 3 2026).
EOL_MODELS = ((re.compile(r'SXTsq 5 ?HP|SXTsq.*5HPnD|SXTsq 5 High Power', re.I), 'SXTsq 5 High Power'),
              (re.compile(r'LHG XL HP5|LHG.*XL.*5HPnD', re.I), 'LHG XL HP5'),
              (re.compile(r'LHG 5HPnD|LHG HP5', re.I), 'LHG HP5'),
              (re.compile(r'LHG 5nD\b|RBLHG-5nD', re.I), 'LHG 5'))
RELEASE_FW = re.compile(r'^\d+\.\d+\.\d+\.\d+$')

REGISTRY = []


def check(test_id, name, scope, group, learned=None):
    def deco(fn):
        REGISTRY.append({'id': test_id, 'name': name, 'scope': scope, 'group': group,
                         'learned': learned, 'doc': (fn.__doc__ or '').strip(), 'fn': fn})
        return fn
    return deco


def catalog():
    return [{k: v for k, v in t.items() if k != 'fn'} for t in REGISTRY]


def _res(status, value=None, detail='', fix=None, expect=None, name=None, subject=None):
    return {'status': status, 'value': value, 'detail': detail, 'fix': fix, 'expect': expect,
            'name': name, 'subject': subject}


def _num(v):
    try:
        return None if v is None or v == '' else float(v)
    except (TypeError, ValueError):
        return None


def _grade(value, good, marginal, higher_is_better=False):
    if value is None:
        return SKIP
    if higher_is_better:
        return PASS if value >= good else MARGINAL if value >= marginal else FAIL
    return PASS if value <= good else MARGINAL if value <= marginal else FAIL


def _fmt_ms(v):
    return None if v is None else f'{v:.1f} ms'


def _fw_tuple(v):
    return tuple(int(x) for x in v.split('.')) if v and RELEASE_FW.match(v) else None


# ------------------------------------------------------------------ gather --

def _pool(n):
    try:
        import eventlet
        return eventlet.GreenPool(n), eventlet.semaphore.Semaphore
    except ImportError:  # tests / plain threads
        import threading
        return None, threading.BoundedSemaphore


def _parallel(jobs, size=12):
    """Run [(fn, args)] concurrently; returns results in order (None on error)."""
    def run(job):
        fn, args = job
        try:
            return fn(*args)
        except Exception as exc:
            logger.warning('self-test probe %s failed: %s', getattr(fn, '__name__', fn), exc)
            return None
    pool, _ = _pool(size)
    if pool is None:
        return [run(j) for j in jobs]
    return list(pool.imap(run, jobs))


def _live_sysinfo(ip):
    started = time.monotonic()
    try:
        r = sysinfo_http.get(scanner.build_sysinfo_url(ip, full=False), config.REQUEST_TIMEOUT)
        r.raise_for_status()
        data = r.json()
        return {'data': data, 'ms': int((time.monotonic() - started) * 1000)}
    except Exception as exc:
        return {'error': scanner.fetch_fail_reason(exc) if hasattr(scanner, 'fetch_fail_reason') else str(exc),
                'ms': int((time.monotonic() - started) * 1000)}


def _peer_of(link, name):
    return link['target_node'] if link['source_node'] == name else link['source_node']


def _kind(types):
    up = {t.upper() for t in types}
    if 'DTD' in up:
        return 'cable'
    if 'RF' in up:
        return 'radio'
    return 'tunnel'


def gather(name, neighbours=True, live=True, now=None):
    now = now or datetime.now()
    node = database.get_node(name)
    if not node:
        return None
    links = database.get_node_links(name)
    by_peer = defaultdict(list)
    for l in links:
        peer = _peer_of(l, name)
        if peer != name:
            by_peer[peer].append(l)
    flaps = defaultdict(int)
    for r in database.get_link_flap_report(hours=24, node=name):
        flaps[frozenset((r['source_node'], r['target_node']))] += r.get('transitions') or 0
    ping_aggs = {(r['source_node'], r['target_node']): r for r in database.get_link_ping_aggregates(24)}

    link_ctx = []
    for peer, rows in sorted(by_peer.items()):
        types = {r['link_type'] for r in rows}
        out_row = next((r for r in rows if r['source_node'] == name and r['link_type'].upper() == 'RF'), None)
        in_row = next((r for r in rows if r['target_node'] == name and r['link_type'].upper() == 'RF'), None)
        link_ctx.append({'peer': peer, 'types': sorted(types), 'kind': _kind(types), 'rows': rows,
                         'out': out_row, 'in': in_row, 'peer_node': database.get_node(peer),
                         'flaps': flaps.get(frozenset((name, peer)), 0),
                         'ping_agg': [ping_aggs[k] for k in ((name, peer), (peer, name)) if k in ping_aggs]})

    subjects = [name] + ([l['peer'] for l in link_ctx if l['peer_node']] if neighbours else [])
    nodes = {n: (node if n == name else next(l['peer_node'] for l in link_ctx if l['peer'] == n))
             for n in subjects}

    ctx = {'name': name, 'node': node, 'now': now, 'links': link_ctx, 'nodes': nodes,
           'live': {n: {} for n in subjects}, 'link_live': {}, 'live_on': False, 'live_skip': None}

    if live and gateway.is_reachable():
        ctx['live_on'] = True
        _, Sem = _pool(1)
        sem = Sem(MAX_CGI_PER_NODE)
        jobs, keys = [], []
        for n in subjects:
            ip = nodes[n].get('ip')
            if not ip:
                continue
            jobs.append((rf_stats.ping_node, (ip, 5, 4)))
            keys.append(('ping', n))
            jobs.append((_live_sysinfo, (ip,)))
            keys.append(('sysinfo', n))
        if node.get('ip'):
            jobs.append((rf_stats.traceroute_local, (node['ip'],)))
            keys.append(('trace', name))

            def from_node(fn, target):
                with sem:
                    return fn(target, source_node_ip=node['ip'])
            for l in link_ctx:
                addr = (l['peer_node'] or {}).get('ip') or l['peer']
                jobs.append((from_node, (rf_stats.ping_via_aredn, addr)))
                keys.append(('lping', l['peer']))
                if l['kind'] == 'radio':
                    jobs.append((from_node, (rf_stats.traceroute_via_aredn, addr)))
                    keys.append(('ltrace', l['peer']))
        for (what, who), res in zip(keys, _parallel(jobs)):
            if what in ('lping', 'ltrace'):
                ctx['link_live'].setdefault(who, {})[what] = res
            else:
                ctx['live'][who][what] = res
    elif live:
        ctx['live_skip'] = gateway.unreachable_message()
    else:
        ctx['live_skip'] = 'live probes turned off for this run'

    # Shared stored data, read once.
    ctx['health'] = database.get_node_health_aggregates(24)
    ctx['reboots_24h'] = database.get_event_counts(database.EVENT_NODE_REBOOT, 24)
    ctx['reboots_7d'] = database.get_event_counts(database.EVENT_NODE_REBOOT, 24 * 7)
    ctx['infra'] = set(database.get_infrastructure_node_names())
    with database.get_connection() as conn:
        ctx['tags'] = defaultdict(set)
        for n, tag in conn.execute('SELECT node_name, tag FROM node_tags'):
            ctx['tags'][n].add(tag)
        try:
            ctx['ssh_status'] = {r['node_name']: dict(r) for r in conn.execute('SELECT * FROM ssh_status')}
        except Exception:
            ctx['ssh_status'] = {}
        ctx['ssh_node'], ctx['ssh_radio'], ctx['radiofw'] = {}, {}, {}
        try:
            for n in subjects:
                row = conn.execute('SELECT * FROM ssh_node_samples WHERE node_name = ? ORDER BY timestamp DESC LIMIT 1',
                                   (n,)).fetchone()
                if row:
                    ctx['ssh_node'][n] = dict(row)
                newest = conn.execute('SELECT MAX(timestamp) FROM ssh_radio_samples WHERE node_name = ?',
                                      (n,)).fetchone()[0]
                if newest:
                    ctx['ssh_radio'][n] = [dict(r) for r in conn.execute(
                        'SELECT * FROM ssh_radio_samples WHERE node_name = ? AND timestamp = ?', (n, newest))]
                fw = conn.execute("SELECT timestamp, text FROM ssh_snapshots WHERE node_name = ? AND kind = 'radiofw' "
                                  'ORDER BY id DESC LIMIT 1', (n,)).fetchone()
                if fw:
                    ctx['radiofw'][n] = {'timestamp': fw[0], 'text': fw[1] or ''}
        except Exception as exc:
            logger.warning('self-test SSH samples: %s', exc)
        try:
            since = (now - timedelta(days=7)).strftime(TS_FMT)
            ctx['syslog_7d'] = dict(conn.execute('SELECT node_name, COUNT(*) FROM syslog_messages '
                                                 'WHERE received_at >= ? GROUP BY node_name', (since,)).fetchall())
        except Exception:
            ctx['syslog_7d'] = None
        try:
            ctx['iperf'] = {}
            since = (now - timedelta(days=7)).strftime(TS_FMT)
            for l in link_ctx:
                ctx['iperf'][l['peer']] = [dict(r) for r in conn.execute(
                    '''SELECT timestamp, source, target, ok, mbps, error FROM iperf_results
                       WHERE timestamp >= ? AND ((source = ? AND target = ?) OR (source = ? AND target = ?))
                       ORDER BY timestamp DESC LIMIT 6''', (since, name, l['peer'], l['peer'], name))]
        except Exception:
            ctx['iperf'] = {}
        try:
            import ssh_health
            ctx['ssh_cond'] = ssh_health.conditions(conn, now)
        except Exception as exc:
            logger.warning('self-test SSH conditions: %s', exc)
            ctx['ssh_cond'] = {}
    try:
        import routing_errors
        ctx['routing_errors'] = routing_errors.active()
    except Exception:
        ctx['routing_errors'] = []
    try:
        import node_clock
        ctx['clock'] = {n: node_clock.node_state(n) for n in subjects}
    except Exception:
        ctx['clock'] = {}
    try:
        import node_contact
        ctx['contact'] = node_contact.contacts(subjects)
    except Exception:
        ctx['contact'] = {}
    ctx['prom'] = {}
    try:
        import prom_source
        if prom_source.enabled():
            latest = prom_source.latest_nodes()
            ctx['prom'] = {n: (latest[n], prom_source.node_history(n, 72)) for n in subjects if n in latest}
    except Exception as exc:
        logger.warning('self-test Prometheus: %s', exc)
    # Release most of the mesh runs (firmware check).
    fw = Counter()
    for n in database.get_all_nodes():
        if n.get('is_active') and _fw_tuple(n.get('firmware_version')):
            fw[n['firmware_version']] += 1
    ctx['fw_common'] = fw.most_common(1)[0][0] if fw else None
    ctx['fw_newest'] = max(fw, key=_fw_tuple) if fw else None
    # Noise floor each node reports on its RF links.
    ctx['noise'] = {}
    for n in subjects:
        vals = [_num(l.get('noise')) for l in database.get_node_links(n)
                if l['source_node'] == n and l['link_type'].upper() == 'RF' and l.get('status') == 'good']
        vals = [v for v in vals if v is not None]
        ctx['noise'][n] = max(vals) if vals else None
    ctx['rf_good'] = {n: sum(1 for l in database.get_node_links(n)
                             if l['link_type'].upper() == 'RF' and l.get('status') == 'good') for n in subjects}
    _gather_extra(ctx, subjects, now)
    return ctx


def _gather_extra(ctx, subjects, now):
    """Round 8 data (TODO #142, #143, #145): Ethernet ports, tunnels, service
    checks, radio distance settings, pending radio work and the lossy-hop locator."""
    since24 = (now - timedelta(hours=24)).strftime(TS_FMT)
    since7d = (now - timedelta(days=7)).strftime(TS_FMT)
    ctx['eth'], ctx['tunnel'], ctx['services'], ctx['ssh_settings'], ctx['plan'] = {}, {}, {}, {}, {}
    ctx['rf_longest'] = {}
    with database.get_connection() as conn:
        for n in subjects:
            try:
                ports = {}
                for r in conn.execute('''SELECT iface, timestamp, speed, duplex, carrier, carrier_changes, rx_errors,
                                              rx_crc_errors, tx_errors FROM ssh_eth_samples
                                       WHERE node_name = ? AND timestamp >= ? ORDER BY timestamp''', (n, since7d)):
                    p = ports.setdefault(r['iface'], {'first24': None, 'last': None, 'best': None})
                    if r['timestamp'] >= since24 and p['first24'] is None:
                        p['first24'] = dict(r)
                    p['last'] = dict(r)
                    if r['speed'] and r['speed'] > 0:
                        p['best'] = max(p['best'] or 0, r['speed'])
                if ports:
                    ctx['eth'][n] = ports
            except Exception:
                pass
            try:
                row = conn.execute('SELECT * FROM ssh_settings WHERE node_name = ?', (n,)).fetchone()
                if row:
                    ctx['ssh_settings'][n] = dict(row)
            except Exception:
                pass
            try:
                ctx['services'][n] = [dict(r) for r in conn.execute(
                    'SELECT service_name, kind, ok, alarm, fail_count, since, last_check, last_error, checks, oks '
                    'FROM service_checks WHERE node_name = ? ORDER BY service_name', (n,))]
            except Exception:
                ctx['services'][n] = []
            dists = [l.get('distance') for l in database.get_node_links(n)
                     if l['source_node'] == n and l['link_type'].upper() == 'RF' and l.get('status') == 'good'
                     and l.get('distance')]
            ctx['rf_longest'][n] = max(dists) if dists else None
        name = ctx['name']
        for l in ctx['links']:
            if l['kind'] != 'tunnel':
                continue
            try:
                rows = [dict(r) for r in conn.execute(
                    '''SELECT timestamp, up, lq, rtt_ms, ping_ms, link_type FROM tunnel_samples
                       WHERE timestamp >= ? AND ((source_node = ? AND target_node = ?) OR (source_node = ? AND target_node = ?))
                       ORDER BY timestamp''', (since24, name, l['peer'], l['peer'], name))]
                ctx['tunnel'][l['peer']] = rows
            except Exception:
                ctx['tunnel'][l['peer']] = []
    try:
        import radio_plan
        for n in subjects:
            ctx['plan'][n] = radio_plan.items('open', n)
    except Exception as exc:
        logger.warning('self-test radio plan: %s', exc)
    # Lossy hop locator: only when the monitor's own pings to the node lost packets.
    ctx['hop_loss'] = None
    if ctx['live_on']:
        ping = (ctx['live'].get(name) or {}).get('ping')
        trace = (ctx['live'].get(name) or {}).get('trace')
        lost = ping is None or (ping.get('loss') or 0) > 0
        if lost and trace and trace.get('hops'):
            try:
                import hop_loss
                ctx['hop_loss'] = hop_loss.locate(name, hops=trace['hops'])
            except Exception as exc:
                logger.warning('self-test hop loss: %s', exc)


def _sysinfo(ctx, n):
    s = (ctx['live'].get(n) or {}).get('sysinfo') or {}
    return s.get('data') or {}


def _live_skip(ctx):
    return _res(SKIP, detail=f"Live probe not run: {ctx['live_skip']}.")


# ---------------------------------------------------------- node: reach ----

@check('reach.ping', 'Ping from the monitor', 'node', 'Reachability')
def t_reach_ping(ctx, n):
    """Five pings from the collector to the node, right now."""
    if not ctx['live_on']:
        return _live_skip(ctx)
    p = ctx['live'][n].get('ping')
    if not ctx['nodes'][n].get('ip'):
        return _res(SKIP, detail='No IP address on record.')
    if not p:
        web = (ctx['live'][n].get('sysinfo') or {})
        if web.get('data'):
            return _res(MARGINAL, 'no result', 'The ping command gave no result, but the web API answered.',
                        'A very slow or lossy path: compare the scanner poll times and the route.')
        return _res(FAIL, 'no answer', 'Neither ping nor the web API answered.',
                    'Run Troubleshoot to see where the path stops; check power and the link it hangs off.')
    loss, avg = _num(p.get('loss')), _num(p.get('avg'))
    if loss is None or loss >= 100:
        return _res(FAIL, '100% loss', 'The node did not answer five pings from the monitor.',
                    'Run Troubleshoot to see where the path stops; check power and the link it hangs off.')
    st = max((_grade(loss, 0, 40), _grade(avg, link_health.LATENCY_GOOD * 3, link_health.LATENCY_MARGINAL * 3)),
             key=lambda s: -RANK[s])
    return _res(st, f'{loss:.0f}% loss, {_fmt_ms(avg)}', 'Round trip over the whole route from the monitor.',
                None if st == PASS else 'Loss or delay on the route: look at the weakest link on the path (traceroute).',
                f'0% loss, under {link_health.LATENCY_GOOD * 3:.0f} ms')


@check('reach.web', 'Node web API (sysinfo) answers', 'node', 'Reachability')
def t_reach_web(ctx, n):
    """Fetches the node's sysinfo (the same call the scanner makes)."""
    if not ctx['live_on']:
        return _live_skip(ctx)
    s = ctx['live'][n].get('sysinfo')
    if not s:
        return _res(SKIP, detail='No IP address on record.')
    if s.get('error'):
        return _res(FAIL, s['error'], f"sysinfo did not answer ({s['error']}) after {s['ms']} ms.",
                    'If ping works but the web API does not, the node is overloaded or its web server hung: '
                    'check load and memory; a reboot (owner\'s OK) clears a hung uhttpd.')
    st = PASS if s['ms'] < WEB_SLOW_MS else MARGINAL
    return _res(st, f"{s['ms']} ms", 'Answered.' if st == PASS else 'Answered, but slowly.',
                None if st == PASS else 'A slow sysinfo usually means high load or a lossy path; check both.',
                f'under {WEB_SLOW_MS} ms')


@check('reach.polls', 'Scanner polls answered (24 h)', 'node', 'Reachability')
def t_reach_polls(ctx, n):
    """Share of the scanner's polls the node answered, and how often only the
    bare sysinfo answered (degraded)."""
    h = ctx['health'].get(n)
    if not h or not h.get('samples'):
        return _res(SKIP, detail='No scanner polls in the last 24 h.')
    pct = 100.0 * (h.get('unreachable') or 0) / h['samples']
    st = _grade(pct, POLL_FAIL_GOOD_PCT, md.UNREACHABLE_WARNING_PCT)
    deg = h.get('degraded') or 0
    if st == PASS and deg >= md.DEGRADED_WARNING:
        st = MARGINAL
    return _res(st, f"{pct:.0f}% failed of {h['samples']}, {deg} degraded",
                'From this collector, so a failure can be the path rather than the node.',
                None if st == PASS else 'Check the hops between the monitor and the node, and the node\'s load.',
                f'under {POLL_FAIL_GOOD_PCT:.0f}% failed, under {md.DEGRADED_WARNING} degraded')


@check('reach.contact', 'Monitor contact is current', 'node', 'Reachability')
def t_reach_contact(ctx, n):
    """Last answer of any kind (poll or neighbour probe) within the last 3 scans."""
    c = (ctx['contact'] or {}).get(n) or {}
    p = c.get('last_ping')
    if not p:
        return _res(FAIL, 'none in 7 days', 'The monitor has had no answer from this node for a week.',
                    'The node is off or cut off: check its power and its only link.')
    return _res(MARGINAL if p.get('stale') else PASS, p.get('at'),
                f"Last answer via {p.get('via') or 'scanner poll'}.",
                'Older than three scans: the node or its path dropped recently.' if p.get('stale') else None,
                'within the last 3 scans')


@check('reach.trace', 'Traceroute from the monitor', 'mesh', 'Reachability')
def t_reach_trace(ctx, n):
    """Traceroute from the collector to the node; shows the path it takes."""
    if not ctx['live_on']:
        return _live_skip(ctx)
    tr = ctx['live'][n].get('trace')
    hops = (tr or {}).get('hops') or []
    if not hops:
        return _res(SKIP, detail='Traceroute gave no output.')
    last = hops[-1]
    reached = not last.get('timeout') and last.get('ip') == ctx['node'].get('ip')
    path = ' → '.join(h.get('host') or h.get('ip') or '*' for h in hops)
    return _res(PASS if reached else FAIL, f'{len(hops)} hops', path,
                None if reached else 'The path stops at the last hop shown: check that node and its next link.')


# --------------------------------------------------------- node: system ----

@check('reach.hops', 'Where packets are lost (hop by hop)', 'mesh', 'Reachability',
       learned='2026-12-05: monitor -> COL pings lost 20-40%; per-hop and per-segment pings place the loss')
def t_reach_hops(ctx, n):
    hl = ctx.get('hop_loss')
    if not ctx['live_on']:
        return _live_skip(ctx)
    if hl is None:
        return _res(PASS, None, 'The monitor\'s pings to the node lost nothing, so no hop needs checking.')
    if hl.get('error'):
        return _res(SKIP, None, hl['error'])
    v = hl['verdict']
    path = ' → '.join(
        f"{h['name']}" + (f" ({(h['monitor'] or {}).get('loss', 100):.0f}%)" if 'monitor' in h else '')
        for h in hl['hops'])
    status = {'fail': FAIL, 'marginal': MARGINAL, 'pass': PASS}.get(v['status'], INFO)
    return _res(status, ' → '.join(v['segment']) if v.get('segment') else None,
                f"{v['text']} Loss from the monitor per hop: {path}.",
                'Run the link diagnosis on that segment; for a cable segment check the cable and switch.'
                if v.get('segment') else None)


@check('sys.uptime', 'Uptime', 'node', 'System')
def t_sys_uptime(ctx, n):
    s = _sysinfo(ctx, n).get('sysinfo') or {}
    up = s.get('uptime') or ctx['nodes'][n].get('uptime')
    secs = _num(ctx['nodes'][n].get('uptime_seconds'))
    ssh = ctx['ssh_node'].get(n)
    if ssh and ssh.get('uptime_s'):
        secs = _num(ssh['uptime_s'])
    if up is None and secs is None:
        return _res(SKIP, detail='No uptime reading.')
    if secs is not None and secs < UPTIME_RECENT_S:
        return _res(MARGINAL, up, 'Rebooted within the last hour.',
                    'Check whether the reboot was planned; see the reboot count below.', 'over 1 hour')
    return _res(PASS, up, '', None, 'over 1 hour')


@check('sys.reboots', 'Reboots (24 h / 7 days)', 'node', 'System',
       learned='KJ0DX Dec 2: whole-site reboots together = power; a PoE-fed radio reboots with its router')
def t_sys_reboots(ctx, n):
    d, w = ctx['reboots_24h'].get(n, 0), ctx['reboots_7d'].get(n, 0)
    st = FAIL if d >= 2 or w >= 4 else MARGINAL if d >= 1 or w >= 2 else PASS
    return _res(st, f'{d} / {w}', 'Unplanned reboots drop every link through the node.',
                None if st == PASS else 'Check power first: PoE injector, cable, battery or a power blip at the site '
                '(nodes rebooting in the same minute share power; a radio fed from a router\'s PoE port reboots '
                'with it). A UPS helps. Then heat and the support log for watchdog or out-of-memory resets.',
                '0 in 24 h, at most 1 in 7 days')


@check('sys.load', 'CPU load', 'node', 'System')
def t_sys_load(ctx, n):
    s = _sysinfo(ctx, n).get('sysinfo') or {}
    loads = s.get('loads') or []
    node = ctx['nodes'][n]
    l5 = _num(loads[1]) if len(loads) > 1 else _num(node.get('load5'))
    if l5 is None:
        return _res(SKIP, detail='No load reading.')
    cores = _num((ctx['ssh_node'].get(n) or {}).get('cores')) or 1
    per = l5 / cores
    st = _grade(per, md.LOAD_WARNING, md.LOAD_WARNING * 2)
    return _res(st, f'{l5:.2f} (5 min)' + (f' on {int(cores)} cores' if cores > 1 else ''),
                'Busy nodes answer slowly and can drop routing packets.',
                None if st == PASS else 'Look for a busy tunnel server, a looping service or a broadcast storm on the LAN.',
                f'under {md.LOAD_WARNING} per core')


@check('sys.memory', 'Free memory', 'node', 'System')
def t_sys_memory(ctx, n):
    ssh = ctx['ssh_node'].get(n) or {}
    if ssh.get('mem_total_kb') and ssh.get('mem_avail_kb') is not None:
        pct = 100.0 * ssh['mem_avail_kb'] / ssh['mem_total_kb']
        st = _grade(pct, md.MEM_FREE_WARNING_PCT * 2, md.MEM_FREE_WARNING_PCT, higher_is_better=True)
        return _res(st, f"{pct:.0f}% ({ssh['mem_avail_kb'] // 1024} of {ssh['mem_total_kb'] // 1024} MB)",
                    'From the SSH read.', None if st == PASS else 'Reboot to recover; look for a leaking package.',
                    f'over {md.MEM_FREE_WARNING_PCT * 2:.0f}% available')
    free = _num((_sysinfo(ctx, n).get('sysinfo') or {}).get('freememory')) or _num(ctx['nodes'][n].get('mem_free'))
    if free is None:
        return _res(SKIP, detail='No memory reading.')
    st = _grade(free, MEM_FREE_GOOD_KB, MEM_FREE_LOW_KB, higher_is_better=True)
    return _res(st, f'{free / 1024:.0f} MB free', 'Free RAM from sysinfo (cache not counted, so this is a floor).',
                None if st == PASS else 'Low memory leads to slow sysinfo, dropped services and watchdog reboots: '
                'remove unused packages or reboot in a quiet period.', f'over {MEM_FREE_GOOD_KB // 1024} MB')


@check('sys.prom', 'Flash, /tmp, CPU, memory trend (Prometheus)', 'node', 'System')
def t_sys_prom(ctx, n):
    p = ctx['prom'].get(n)
    if not p:
        return None
    import prom_watch
    bad = prom_watch.node_conditions(p[0], p[1], ctx['now'])
    out = []
    for kind in ('mem_low', 'mem_leak', 'flash_low', 'tmp_full', 'cpu_busy'):
        if kind in bad:
            sev, detail = bad[kind]
            out.append(_res(SEV_STATUS.get(sev, MARGINAL), detail, '', 'See Mesh Health "Resources" for the fix.',
                            name=prom_watch.LABELS[kind]))
        else:
            out.append(_res(PASS, None, '', name=prom_watch.LABELS[kind]))
    return out


@check('sys.clock', 'Clock and time zone', 'node', 'System')
def t_sys_clock(ctx, n):
    st = (ctx['clock'] or {}).get(n)
    if not st:
        return _res(SKIP, detail='No clock reading yet (the clock check runs every few hours).')
    prob = st.get('problem')
    if not prob:
        return _res(PASS, ' '.join(x for x in (st.get('node_time'), st.get('zone')) if x) or 'on official time',
                    f"Checked {st.get('checked_at')}.")
    return _res(FAIL if prob['kind'] == 'clock' else MARGINAL, prob['title'], prob['detail'], prob['advice'])


@check('sys.firmware', 'Firmware', 'node', 'System',
       learned='Dec 1-2: nightlies serve /a/sysinfo and use v4-via-v6; 4.26.10 neighbours mark them routable:false')
def t_sys_firmware(ctx, n):
    fw = ctx['nodes'][n].get('firmware_version') or ((_sysinfo(ctx, n).get('node_details') or {}).get('firmware_version'))
    if not fw:
        return _res(SKIP, detail='No firmware version on record.')
    nightly = not RELEASE_FW.match(fw)
    peers = [l['peer_node'] for l in ctx['links'] if l['peer_node'] and l['kind'] != 'tunnel'] if n == ctx['name'] else []
    mixed = [p['name'] for p in peers if p.get('firmware_version') and
             (not RELEASE_FW.match(p['firmware_version'])) != nightly]
    if nightly:
        detail = 'AREDN nightly build.'
        if mixed:
            detail += (f" Neighbours on a release ({', '.join(mixed[:4])}) match routes only by IPv4 next hop, so they "
                       'mark this node routable: false (traffic still flows) and leave it out of hidden-node detection.')
        return _res(MARGINAL if mixed else INFO, fw, detail,
                    'Expected until the neighbours run a release that understands v4-via-v6 routing; nothing to fix '
                    'on this node.' if mixed else None)
    mine, common = _fw_tuple(fw), _fw_tuple(ctx['fw_common'])
    if mine and common and mine < common:
        return _res(MARGINAL, fw, f"Older than the release most of the mesh runs ({ctx['fw_common']}).",
                    f"Upgrade to {ctx['fw_newest']} (Firmware Plan page), keeping settings.",
                    f"{ctx['fw_common']} or newer")
    if mixed and n == ctx['name']:
        return _res(INFO, fw, f"Cabled/radio neighbours on a nightly: {', '.join(mixed[:4])} "
                    '(they show as routable: false here; expected).')
    return _res(PASS, fw, '', None, f"{ctx['fw_common']} or newer")


@check('sys.hardware', 'Hardware support status', 'node', 'System',
       learned='Hardware review Dec 3 2026 (MikroTik end-of-life list; AREDN freezing small-RAM devices)')
def t_sys_hardware(ctx, n):
    model = ctx['nodes'][n].get('model') or ''
    if not model:
        return _res(SKIP, detail='No model on record.')
    for rx, label in EOL_MODELS:
        if rx.search(model):
            return _res(MARGINAL, model, f'{label} is end of life (no longer made).',
                        'Plan a replacement; see the hardware review in the report (LiteBeam 5AC Gen2 / LR, '
                        'NanoBeam 5AC Gen2, SXTsq Lite5).')
    ssh = ctx['ssh_node'].get(n) or {}
    mem = _num(ssh.get('mem_total_kb'))
    if mem and mem <= 70 * 1024:
        return _res(MARGINAL, f'{model}, {mem / 1024:.0f} MB RAM',
                    'AREDN has already frozen 32 MB devices; 64 MB is next in line.',
                    'Prefer 128 MB or more when this radio is replaced.')
    return _res(PASS, model)


@check('sys.ssh', 'SSH read (deeper radio data)', 'node', 'System')
def t_sys_ssh(ctx, n):
    s = ctx['ssh_status'].get(n)
    if not s:
        return _res(INFO, 'not read over SSH',
                    'Retries, chains, Ethernet errors, running radio settings and dmesg are not available for this node.')
    c = ((ctx['contact'] or {}).get(n) or {}).get('last_ssh') or {}
    if s.get('error') and (c.get('stale', True)):
        return _res(FAIL, s.get('error_kind') or 'error', f"Last successful read {s.get('last_ok') or 'never'}: {s['error']}",
                    'Check the node is up, the SSH port (2222) answers and the monitor\'s key is on it.')
    return _res(MARGINAL if c.get('stale') else PASS, s.get('last_ok'), 'Last successful SSH read.',
                'SSH reads are late: the node or path was slow.' if c.get('stale') else None)


@check('sys.syslog', 'Remote syslog to the monitor', 'node', 'System',
       learned='KJ0DX Dec 3: a 12 h silent outage could not be explained without the node\'s own log')
def t_sys_syslog(ctx, n):
    counts = ctx.get('syslog_7d')
    if counts is None:
        return _res(SKIP, detail='Syslog table not available.')
    got = counts.get(n, 0)
    if got:
        return _res(PASS, f'{got} lines in 7 days')
    important = n in ctx['infra'] or 'permanent' in ctx['tags'].get(n, set())
    return _res(MARGINAL if important else INFO, 'none in 7 days',
                'Without the node\'s log an outage can only be seen, not explained.',
                'Ask the owner to point remote syslog at the monitor (needs their OK).' if important else None)


@check('sys.logreview', 'Syslog review: serious, new, spiking or constant messages', 'node', 'System',
       learned='2026-12-13 manual review of 7 days of CommDeck logs (NM5PB): kernel warnings, a flapping LAN port, '
               'a crashing AREDN script and route install failures that no other check saw')
def t_sys_logreview(ctx, n):
    if not (ctx.get('syslog_7d') or {}).get(n):
        return None   # no log from this node: sys.syslog says so
    try:
        import syslog_review
        r = syslog_review.review(24, n)
    except Exception as exc:
        return _res(SKIP, detail=f'Syslog review not available: {exc}')
    if n.lower() in r['learning']:
        return _res(INFO, 'learning', 'Fewer than %d days of this node\'s log counted; new message types are not '
                    'flagged yet.' % r['settings']['learn_days'])
    found = r['findings']
    if not found:
        return _res(PASS, f"{r['nodes'].get(n.lower(), {}).get('lines', 0)} lines in 24 h, nothing unusual")
    c = r['counts']
    value = ', '.join(f"{c[k]} {k}" for k in ('serious', 'new', 'spike', 'constant') if c.get(k))
    top = '; '.join(f"{f['kind']}: {f['program']}: {f['example'][len(f['program']) + 2:][:120] if f['example'] else f['template'][:120]}"
                    f" ({f['count']}x)" for f in found[:3])
    return _res(MARGINAL, value, top, 'Open Checks > Syslog for this node: judge each message type, fix it or mute it '
                '(mesh-wide or for this node) once it is known to be harmless.')


@check('sys.location', 'Location and antenna details', 'node', 'System',
       learned='KA0IES node-2 Dec 2: azimuth 0 and height 1,002,376 were unset or mistyped')
def t_sys_location(ctx, n):
    node = ctx['nodes'][n]
    problems = []
    portable = 'portable' in ctx['tags'].get(n, ())   # moves around: no fixed location to ask for
    if not portable and (node.get('lat') is None or node.get('lon') is None):
        problems.append('no location')
    radio = str(node.get('rf_status') or '').lower() == 'on'
    h, az = _num(node.get('antenna_height')), _num(node.get('antenna_azimuth'))
    if radio:
        if h is not None and (h < 0 or h > 1000):
            problems.append(f'antenna height {h:,.0f} m looks mistyped')
        if az is not None and not (0 <= az <= 360):
            problems.append(f'azimuth {az} out of range')
        if node.get('antenna_gain') is None and not (node.get('antenna_desc') or '').strip():
            problems.append('no antenna set')
    if not problems:
        if portable:
            return _res(PASS, 'portable: no fixed location')
        return _res(PASS, f"{node.get('lat')}, {node.get('lon')}" if node.get('lat') is not None else 'set')
    return _res(MARGINAL, '; '.join(problems),
                'Distance, coverage (ACK window), aim and channel-neighbour checks use these.',
                'Set the location and antenna on the node (Location and Radio settings; owner\'s change).')


@check('sys.routing', 'Routing errors', 'node', 'System',
       learned='Dec 2: a node neighbours call routable: false while it answers (often a nightly/release mismatch)')
def t_sys_routing(ctx, n):
    errs = [e for e in ctx['routing_errors'] if e.get('node_name') == n]
    if not errs:
        return _res(PASS, 'none open')
    e = errs[0]
    via = ', '.join(e.get('via') or [])
    return _res(MARGINAL if e.get('answered') else FAIL, f'since {e.get("since")}',
                f"Neighbours ({via}) report it connected but not routable over {e.get('link_type')}"
                + ('; it still answers.' if e.get('answered') else '; it does not answer.'),
                'If the node runs a nightly and the neighbours a release, this is expected (see Firmware). '
                'Otherwise check Babel on both ends (Babel Costs) and restart routing on the node (owner\'s OK).')


# ---------------------------------------------------------- node: radio ----

def _radio_on(ctx, n):
    return str(ctx['nodes'][n].get('rf_status') or '').lower() == 'on'


@check('radio.status', 'Radio on and has radio neighbours', 'node', 'Radio')
def t_radio_status(ctx, n):
    node = ctx['nodes'][n]
    status = str(node.get('rf_status') or '').lower()
    if not status:
        return None
    if status != 'on':
        return _res(INFO, 'radio off', 'Cable (DtD) or tunnel links only.')
    good = ctx['rf_good'].get(n, 0)
    if good:
        return _res(PASS, f'{good} radio links up')
    return _res(MARGINAL if n in ctx['infra'] else INFO, 'no radio links',
                'Radio is on but no radio neighbour is linked right now.',
                'If this radio should link: check channel, width and SSID match the neighbours; else turn it off '
                'to stop it adding noise.' if n in ctx['infra'] else None)


@check('radio.noht', 'Radio runs HT/VHT rates', 'node', 'Radio',
       learned='Dec 3: AREDN runs QCA4019/QCA9888 radios NOHT (legacy, one stream) in mesh mode at 20 MHz or less')
def t_radio_noht(ctx, n):
    node = ctx['nodes'][n]
    if not _radio_on(ctx, n):
        return None
    model, width = node.get('model') or '', _num(node.get('rf_chanbw'))
    mesh = str(node.get('rf_mode') or 'adhoc').lower() in ('adhoc', 'mesh', '')
    if not NOHT_MODELS.search(model):
        return _res(PASS, f'{model}', 'Not a chip AREDN limits to legacy rates.')
    if mesh and width is not None and width <= 20:
        return _res(MARGINAL if ctx['rf_good'].get(n) else INFO, f'NOHT at {width:.0f} MHz',
                    'QCA4019/QCA9888 radio in mesh mode at 20 MHz or less: AREDN runs it with legacy rates, '
                    'one stream and no aggregation (for stability), so its links top out far below the SNR.',
                    'Run 40 MHz where the plan allows, use point-to-point mode, or replace it with a QCA988x '
                    'radio (LiteBeam 5AC Gen2, NanoBeam 5AC Gen2) for client links.')
    return _res(PASS, f'{model}, {node.get("rf_mode")} {width or "?"} MHz', 'Outside the NOHT case (40 MHz or not mesh mode).')


RADIOFW_VER = re.compile(r'firmware ver (\S+)')
RADIOFW_OVERLAY = re.compile(r'^overlay (\S+)', re.M)


@check('radio.fwfile', 'Radio firmware is the one AREDN ships', 'node', 'Radio',
       learned='MMC<->COL SXTsq Dec 2026: a stock ath10k firmware-5.bin (10.4-3.6-00140) added in the overlay '
               'outlived a nightly upgrade and hid AREDN\'s 10.4-ddwrt-4019: heavy retries, duplicate packets')
def t_radio_fwfile(ctx, n):
    snap = (ctx.get('radiofw') or {}).get(n)
    if not snap:
        return None if n not in (ctx.get('ssh_status') or {}) else _res(
            SKIP, detail='No radio firmware reading yet (read once a day over SSH).')
    vers = RADIOFW_VER.findall(snap['text'])
    ver = vers[-1] if vers else 'unknown'
    added = RADIOFW_OVERLAY.findall(snap['text'])
    if added:
        return _res(FAIL, ver, f"{', '.join(added)} is a file added on the node (overlay), so the radio loads it "
                    f"instead of the firmware in the AREDN image. Read {snap['timestamp']}.",
                    'In a maintenance window: ' + '; '.join(f'rm /overlay/upper{f}' for f in added) +
                    '; reboot. Then check that dmesg shows the AREDN (ddwrt / CT) firmware.',
                    'the firmware in the AREDN image')
    return _res(PASS, ver, f"From the AREDN image. Read {snap['timestamp']}.")


@check('radio.running', 'Running settings match saved settings', 'node', 'Radio',
       learned='Nov 28-30: COL S and COL W ran old settings after a fall-back while sysinfo showed the saved ones')
def t_radio_running(ctx, n):
    if not _radio_on(ctx, n):
        return None
    rows = [r for r in ctx['ssh_radio'].get(n, []) if str(r.get('type') or '').upper() in ('IBSS', 'MESH POINT')]
    node = ctx['nodes'][n]
    if not rows:
        return _res(SKIP, detail='No SSH radio reading for the mesh interface.')
    r = rows[0]
    saved_f, saved_w = _num(node.get('rf_frequency')), _num(node.get('rf_chanbw'))
    run_f, run_w = _num(r.get('frequency')), _num(r.get('width'))
    diffs = []
    if saved_f and run_f and abs(saved_f - run_f) > 0.5:
        diffs.append(f'frequency {run_f:.0f} running vs {saved_f:.0f} saved')
    # AREDN makes 5 and 10 MHz channels under a 20 MHz setting, so iw shows
    # 20 for them: compare the width only for 20 MHz and wider.
    if saved_w and run_w and saved_w >= 20 and abs(saved_w - run_w) > 0.5:
        diffs.append(f'width {run_w:.0f} running vs {saved_w:.0f} MHz saved')
    if diffs:
        return _res(FAIL, '; '.join(diffs), f"SSH read {r.get('timestamp')}.",
                    'The radio fell back to older settings: a reboot (owner\'s OK) loads the saved ones.')
    return _res(PASS, f'{run_f:.0f} MHz' + (f' / {run_w:.0f} MHz' if run_w and (saved_w or 0) >= 20 else ''),
                f"SSH read {r.get('timestamp')}; TX power {r.get('txpower_dbm')} dBm.")


@check('radio.band', 'Channel inside the ham band', 'node', 'Radio',
       learned='Dec 3: COL W at 5900 MHz sits above 5875; check new models support it')
def t_radio_band(ctx, n):
    """The span the channel really occupies (band_check: 40/80 MHz blocks run
    upward from the listed channel; the measured centre when SSH has it)."""
    if not _radio_on(ctx, n):
        return None
    import band_check
    node = ctx['nodes'][n]
    f = _num(node.get('rf_frequency'))
    if not f:
        return _res(SKIP, detail='No frequency on record.')
    w = _num(node.get('rf_chanbw'))
    samples = [(r.get('frequency'), r.get('width'), r.get('center1')) for r in ctx['ssh_radio'].get(n, [])]
    lo, hi = band_check.true_span(f, w, band_check._center_for(samples, f))
    bad = band_check.check_span(lo, hi, f)
    if bad:
        return _res(FAIL, f'{lo:g}-{hi:g} MHz', bad['text'], 'Move to a channel that fits inside the band '
                    '(Channel Planner).')
    if not band_check.valid_primary(f, w):
        return _res(MARGINAL, f'{lo:g}-{hi:g} MHz', f'{w:g} MHz cannot start on this channel in AREDN.',
                    'Pick a channel AREDN lists for this width.')
    if hi > 5875:
        return _res(INFO, f'{lo:g}-{hi:g} MHz', 'Above 5875 MHz: some radios and channel lists stop there.',
                    'Check the AREDN channel list for any new radio before using it on this channel.')
    return _res(PASS, f'{lo:g}-{hi:g} MHz')


@check('radio.noise', 'Noise floor', 'node', 'Radio')
def t_radio_noise(ctx, n):
    if not _radio_on(ctx, n):
        return None
    noise = ctx['noise'].get(n)
    if noise is None:
        return _res(SKIP, detail='No noise reading (no radio links reported).')
    st = _grade(noise, md.NOISE_WARNING, md.NOISE_CRITICAL)
    return _res(st, f'{noise:.0f} dBm', 'Every link into this node loses margin to noise above the floor.',
                None if st == PASS else 'Look for co-located transmitters or WiFi on the channel (Spectrum, WiFi '
                'scan with the owner\'s OK); try a quieter channel or more separation.',
                f'below {md.NOISE_WARNING:.0f} dBm')


@check('radio.busy', 'Channel busy', 'node', 'Radio')
def t_radio_busy(ctx, n):
    if not _radio_on(ctx, n):
        return None
    busy = _num(ctx['nodes'][n].get('channel_busy'))
    if busy is None:
        return _res(SKIP, detail='Node does not report channel busy.')
    st = _grade(busy, md.CHANNEL_BUSY_WARNING, md.CHANNEL_BUSY_CRITICAL)
    return _res(st, f'{busy:.0f}%', '', None if st == PASS else
                'Reduce airtime: raise weak links\' rates, move bulk traffic, or split onto another channel.',
                f'under {md.CHANNEL_BUSY_WARNING:.0f}%')


@check('radio.hidden', 'Hidden nodes', 'node', 'Radio')
def t_radio_hidden(ctx, n):
    if not _radio_on(ctx, n):
        return None
    raw = ctx['nodes'][n].get('lqm_hidden_nodes')
    try:
        import json
        hidden = json.loads(raw) if raw else []
    except ValueError:
        hidden = []
    if not hidden:
        return _res(PASS, 'none')
    return _res(MARGINAL, f'{len(hidden)} hidden', 'Neighbours this node hears that cannot hear each other: '
                'their frames collide here.', 'AREDN turns on RTS/CTS for these; if retries stay high, aim or '
                'channel changes separate them.')


SSH_KIND_NAMES = {'interference': 'Airtime used by others (SSH)', 'rx_errors': 'Receive errors (SSH)',
                  'ethernet': 'Ethernet port (SSH)', 'coverage': 'ACK window vs longest link (SSH)',
                  'clock': 'Clock offset (SSH)', 'memory': 'Memory (SSH)', 'fw_crash': 'Radio firmware crashes (SSH)',
                  'phy_resets': 'Radio PHY resets (SSH)'}


@check('radio.ssh', 'Radio and port health from SSH', 'node', 'Radio',
       learned='Nov-Dec: retries, chain imbalance, coverage class vs distance, PHY resets, Ethernet renegotiation')
def t_radio_ssh(ctx, n):
    import ssh_health
    out = []
    for kind, label in SSH_KIND_NAMES.items():
        bad, evaluated = (ctx['ssh_cond'] or {}).get(kind, ({}, set()))
        for (node, subject) in sorted(k for k in set(evaluated) | set(bad) if k[0] == n):
            key = (node, subject)
            name = f'{label}: {subject}' if subject not in (kind, 'coverage', 'clock', 'memory') else label
            if key in bad:
                detail, sev = bad[key]
                out.append(_res(SEV_STATUS.get(sev, MARGINAL), None, detail, ssh_health.ADVICE.get(kind), name=name))
            else:
                out.append(_res(PASS, None, ssh_health.KINDS[kind][2].capitalize() + '.' if kind in ssh_health.KINDS
                                else '', name=name))
    return out or None


@check('sys.ethernet', 'Ethernet ports: speed, duplex, errors (SSH)', 'node', 'System',
       learned='2026-12-05: w0gq-mmc-ac2 lan2 negotiated 10 Mb/s; a 10/100 link or CRC errors mean a bad cable or pair')
def t_sys_ethernet(ctx, n):
    ports = (ctx.get('eth') or {}).get(n)
    if not ports:
        return None
    out = []
    for iface, p in sorted(ports.items()):
        last, first, best = p['last'], p['first24'], p['best']
        name = f'Ethernet {iface}'
        if not last.get('carrier'):
            out.append(_res(INFO, 'no link', 'Nothing plugged in (or the far end is off).', name=name))
            continue
        speed, duplex = last.get('speed'), (last.get('duplex') or '').lower()
        grow = lambda k: (last.get(k) or 0) - ((first or last).get(k) or 0)
        crc, flaps, rx = grow('rx_crc_errors'), grow('carrier_changes'), grow('rx_errors')
        value = f'{speed} Mb/s {duplex}'.strip() if speed and speed > 0 else duplex or 'up'
        problems, status = [], PASS
        if duplex == 'half':
            problems.append('half duplex (duplex mismatch: late collisions and loss)')
            status = FAIL
        if speed and 0 < speed <= 10:
            problems.append('10 Mb/s: a damaged cable or pair, a bad port, or a 10 Mb/s-only device')
            status = FAIL
        elif speed and best and speed < best:
            problems.append(f'running {speed} Mb/s but did {best} Mb/s this week (renegotiated down)')
            status = min(status, MARGINAL, key=lambda s: RANK[s])
        elif speed == 100 and iface.startswith('eth'):
            problems.append('100 Mb/s on the PoE / uplink port: two pairs of the cable may be broken')
            status = min(status, MARGINAL, key=lambda s: RANK[s])
        if crc > 0:
            problems.append(f'{crc} CRC errors in 24 h')
            status = min(status, FAIL if crc > 100 else MARGINAL, key=lambda s: RANK[s])
        elif rx > 100:
            problems.append(f'{rx} receive errors in 24 h')
            status = min(status, MARGINAL, key=lambda s: RANK[s])
        if flaps >= 3:
            problems.append(f'link went down {flaps // 2 or flaps} times in 24 h')
            status = min(status, FAIL if flaps >= 10 else MARGINAL, key=lambda s: RANK[s])
        text = '; '.join(problems)
        out.append(_res(status, value, text[:1].upper() + text[1:] + '.' if problems
                        else 'Full speed, full duplex, no errors in 24 h.',
                        'Reseat or replace the cable and connectors (outdoor runs: water in the RJ45), try another '
                        'switch port, check the PoE injector.' if problems else None,
                        expect='1000 Mb/s full, 0 CRC errors', name=name))
    return out


@check('sys.services', 'Advertised services answer', 'node', 'System')
def t_sys_services(ctx, n):
    rows = (ctx.get('services') or {}).get(n)
    if not rows:
        return None
    out = []
    for r in rows:
        name = f"Service {r['service_name']}"
        pct = f"{100 * r['oks'] / r['checks']:.0f}% of {r['checks']} checks" if r.get('checks') else None
        if r.get('alarm'):
            out.append(_res(FAIL, pct, f"Down since {r.get('since') or '?'}: {r.get('last_error') or 'no answer'}.",
                            'Check the device behind the service, or remove the advertisement if it is gone.', name=name))
        elif r.get('ok') == 0:
            out.append(_res(MARGINAL, pct, f"Last check failed: {r.get('last_error') or 'no answer'}.", name=name))
        elif r.get('ok'):
            out.append(_res(PASS, pct, f"Answered at {r.get('last_check')}.", name=name))
    return out or None


@check('radio.distance', 'Distance setting and ACK window vs real link distance', 'node', 'Radio',
       learned='2026-12-05: LQM stretches the ACK window to the farthest neighbour it believes in; a neighbour '
               'with a wrong location (sign of the longitude) can push it to 100+ km')
def t_radio_distance(ctx, n):
    st = (ctx.get('ssh_settings') or {}).get(n)
    longest = (ctx.get('rf_longest') or {}).get(n)
    if not st or not _radio_on(ctx, n):
        return None
    cov, dist = st.get('coverage_m'), st.get('distance_m')
    if not longest:
        return _res(INFO, f'{(cov or 0) / 1000:.1f} km', 'No current RF link with a distance to compare.',
                    name='ACK window')
    value = f'ACK window {(cov or 0) / 1000:.1f} km, longest link {longest / 1000:.1f} km'
    if cov and cov < longest * 0.9:
        return _res(MARGINAL, value, 'The ACK window is shorter than the longest RF link: its ACKs arrive late and '
                    'frames are resent.', 'Raise the distance setting (or let LQM manage it) above the longest link.',
                    expect='window >= longest link', name='ACK window')
    if cov and cov > 3 * longest and cov > 10000:
        return _res(MARGINAL, value, 'The ACK window is far longer than any real link: each frame waits longer '
                    'than it needs to (less throughput). LQM sizes it from the neighbours\' reported distances, so a '
                    'neighbour with a wrong location usually causes this.',
                    'Find the neighbour with an implausible LQM distance (Antenna Aim / location checks) and fix its '
                    'location; or set a maximum distance on this radio.', expect='about the longest link + 10%',
                    name='ACK window')
    detail = 'Matches the real links.'
    if dist and dist > 10 * longest and dist > 50000:
        detail += f' Maximum distance setting {dist / 1000:.0f} km (LQM keeps the window smaller).'
    return _res(PASS, value, detail, name='ACK window')


@check('plan.pending', 'Pending radio work for this node', 'node', 'System',
       learned='TODO.md "Pending radio work" (2026-11-06 channel plan and later findings)')
def t_plan_pending(ctx, n):
    items = (ctx.get('plan') or {}).get(n)
    if not items:
        return None
    out = []
    for it in items:
        name = f"Planned: {it['kind']} {it.get('target') or ''}".strip()
        if it['kind'] == 'manual':
            out.append(_res(INFO, None, it.get('note') or '', 'Tick it off on the self-test page once done.', name=name))
        elif it.get('matches'):
            out.append(_res(PASS, it.get('now'), 'Done: the node now reports the planned value (ticked off after the '
                            'next scan).', name=name))
        else:
            out.append(_res(MARGINAL, it.get('now'), it.get('note') or '', f"Set {it['kind']} to {it.get('target')}.",
                            expect=it.get('target'), name=name))
    return out


# ------------------------------------------------------------------ links ---

def _link_live(ctx, l, what):
    return (ctx['link_live'].get(l['peer']) or {}).get(what)


@check('link.state', 'Link state', 'link', 'Link')
def t_link_state(ctx, l):
    rows = l['rows']
    states = sorted({r.get('status') for r in rows})
    blocked = [r for r in rows if r.get('blocked') or (r.get('status') or '').startswith('blocked')]
    by_design = [r for r in blocked if str(r.get('blocked_reason') or '').lower() in ('dtd', 'dup', 'user')]
    blocked = [r for r in blocked if r not in by_design]
    if by_design and not blocked and 'good' in states:
        return _res(INFO, 'up; ' + ', '.join(sorted({str(r['blocked_reason']) for r in by_design})) + ' block',
                    '; '.join(sorted({md.BLOCK_REASON_HINTS.get(str(r['blocked_reason']).lower(), '')
                                      for r in by_design})))
    if blocked:
        reasons = '; '.join(sorted({str(b.get('blocked_reason') or 'blocked') for b in blocked}))
        hint = md.BLOCK_REASON_HINTS.get(blocked[0].get('blocked_reason')) if hasattr(md, 'BLOCK_REASON_HINTS') else None
        return _res(FAIL, 'LQM blocked', reasons, hint or 'See the link diagnosis below for why LQM blocks it.')
    if states == ['good']:
        return _res(PASS, f"up ({', '.join(l['types'])})")
    return _res(FAIL if 'good' not in states else MARGINAL, ', '.join(s or '?' for s in states),
                'One or both directions are not up.', 'See the link diagnosis below.')


@check('link.live_ping', 'Ping from the node to the neighbour (live)', 'link', 'Link',
       learned='Dec 5: a cable hop answers in about 1 ms (COL ac3 to its sectors)')
def t_link_ping(ctx, l):
    """Five pings sent by the node under test to the neighbour, through the
    node's own ping CGI, so the monitor's own path is not involved."""
    if not ctx['live_on']:
        return _live_skip(ctx)
    p = _link_live(ctx, l, 'lping')
    if p is None:
        return _res(FAIL, 'no answer', 'The node\'s ping CGI gave no result (peer unreachable from it, or the CGI '
                    'did not answer).', 'If the link is up in the table but this fails, compare with ping from the '
                    'monitor; check the cable / radio between the two.')
    loss, avg = _num(p.get('loss')) or 0.0, _num(p.get('avg'))
    if loss >= 100:
        return _res(FAIL, '100% loss', 'No reply from the neighbour.', 'Check the link: cable and switch port for a '
                    'cable link, aim and power for radio.')
    good, marg = {'cable': (CABLE_PING_GOOD_MS, CABLE_PING_MARGINAL_MS),
                  'tunnel': (TUNNEL_PING_GOOD_MS, TUNNEL_PING_MARGINAL_MS)}.get(
        l['kind'], (link_health.LATENCY_GOOD, link_health.LATENCY_MARGINAL))
    st = max((_grade(loss, 0, 20), _grade(avg, good, marg)), key=lambda s: -RANK[s])
    fix = None
    if st != PASS:
        fix = {'cable': 'A cable hop should answer in about 1 ms with no loss: check the cable, connectors, switch '
                        'port (speed/duplex) and the node\'s load.',
               'tunnel': 'Tunnels ride the internet: check the internet link at both ends.'}.get(
            l['kind'], 'Loss over the radio: see SNR, quality and retries for this link.')
    return _res(st, f'{loss:.0f}% loss, {_fmt_ms(avg)}', f"{ctx['name']} → {l['peer']}", fix,
                f'0% loss, under {good:.0f} ms')


@check('link.direct', 'Traffic uses the direct link (live traceroute)', 'link', 'Link')
def t_link_direct(ctx, l):
    if l['kind'] != 'radio':
        return None
    if not ctx['live_on']:
        return _live_skip(ctx)
    tr = _link_live(ctx, l, 'ltrace')
    hops = (tr or {}).get('hops') or []
    if not hops:
        return _res(SKIP, detail='Traceroute from the node gave no output.')
    path = ' → '.join(h.get('host') or h.get('ip') or '*' for h in hops)
    if len(hops) == 1 and not hops[0].get('timeout'):
        return _res(PASS, '1 hop', path)
    return _res(MARGINAL, f'{len(hops)} hops', path, 'Routing prefers another path: this link\'s quality is low in '
                'Babel\'s eyes (retries, LQ). See the link diagnosis.')


@check('link.ping_24h', 'Ping loss and delay (24 h)', 'link', 'Link')
def t_link_ping_24h(ctx, l):
    if l['kind'] == 'cable':
        import dtd_ping
        s = dtd_ping.summary(ctx['name'], l['peer'])
        if not s:
            return _res(SKIP, detail='No cable pings recorded yet (they run every few minutes from the router end).')
        st = max((_grade(s['loss_avg'], 0.5, md.LOSS_CRITICAL), _grade(s['avg_ms'], CABLE_PING_GOOD_MS,
                                                                         CABLE_PING_MARGINAL_MS)),
                 key=lambda x: -RANK[x])
        return _res(st, f"{s['loss_avg']}% loss, avg {_fmt_ms(s['avg_ms'])}, {s['samples']} rounds",
                    f"Measured from the router end; {s['total_loss']} rounds lost every packet.",
                    None if st == PASS else 'Intermittent loss on a cable: reseat or replace the cable, check the '
                    'switch port and PoE.', 'under 0.5% loss, under 5 ms')
    if not l['ping_agg']:
        return _res(SKIP, detail='No ping samples in 24 h.')
    loss = max((_num(r.get('loss_avg')) or 0) for r in l['ping_agg'])
    lat = max((_num(r.get('latency_avg')) or 0) for r in l['ping_agg'])
    n = sum(r.get('samples') or 0 for r in l['ping_agg'])
    st = max((_grade(loss, md.LOSS_WARNING, md.LOSS_CRITICAL), _grade(lat, md.LATENCY_WARNING, md.LATENCY_WARNING * 2)),
             key=lambda x: -RANK[x])
    return _res(st, f'{loss:.1f}% loss, avg {_fmt_ms(lat)}, {n} samples',
                'Pings from the monitor to the far end, so the route to it counts too.',
                None if st == PASS else 'Compare with the live ping from the node: if that is clean, the loss is '
                'elsewhere on the route.', f'under {md.LOSS_WARNING}% loss')


@check('link.quality', 'Link quality (LQ / NLQ)', 'link', 'Radio link')
def t_link_quality(ctx, l):
    if l['kind'] != 'radio':
        return None
    out = []
    for row, label in ((l['out'], f"{ctx['name']} → {l['peer']}"), (l['in'], f"{l['peer']} → {ctx['name']}")):
        q = _num((row or {}).get('quality'))
        if q is None:
            continue
        st = _grade(q, link_health.QUALITY_GOOD, link_health.QUALITY_POOR, higher_is_better=True)
        out.append(_res(st, f'{q:.0f}%', '', None if st == PASS else
                        'Low quality = lost hellos/retries: see SNR, retries and interference.',
                        f'{link_health.QUALITY_GOOD}% or more', name=f'Link quality {label}'))
    return out or _res(SKIP, detail='No quality reading.')


@check('link.snr', 'Signal-to-noise each way', 'link', 'Radio link',
       learned='Near-far: a neighbour over 40 dB SNR deafens the receiver to weaker ones')
def t_link_snr(ctx, l):
    if l['kind'] != 'radio':
        return None
    row = l['out'] or l['in']
    if not row:
        return _res(SKIP, detail='No radio row.')
    here, there = (_num(l['out'].get('snr')), _num(l['out'].get('rev_snr'))) if l['out'] else \
                  (_num(l['in'].get('rev_snr')), _num(l['in'].get('snr')))
    out = []
    for v, who in ((here, f"{ctx['name']} hears {l['peer']}"), (there, f"{l['peer']} hears {ctx['name']}")):
        if v is None:
            continue
        if v >= md.OVERLOAD_SNR:
            st, fix = FAIL, 'Far too loud: turn the transmitter down (Power Advisor) to protect the receiver.'
        elif v >= md.HOT_SNR:
            st, fix = MARGINAL, (f'Louder than any link needs: turning the far end down toward {md.TARGET_SNR:.0f} dB '
                                 'keeps it from drowning weaker neighbours (near-far).')
        else:
            st = _grade(v, link_health.SNR_GOOD, link_health.SNR_MARGINAL, higher_is_better=True)
            fix = None if st == PASS else 'Weak: check aim, feedline and power at both ends.'
        out.append(_res(st, f'{v:.0f} dB', '', fix, f'{link_health.SNR_GOOD}-{md.HOT_SNR:.0f} dB', name=f'SNR: {who}'))
    if here is not None and there is not None:
        gap = abs(here - there)
        st = _grade(gap, md.SNR_GAP_WARNING, md.SNR_GAP_CRITICAL)
        weak_rx = ctx['name'] if here < there else l['peer']
        weak_tx = l['peer'] if here < there else ctx['name']
        out.append(_res(st, f'{gap:.0f} dB apart', f'{weak_rx} hears less.',
                        None if st == PASS else f'Equalize TX power (raise {weak_tx} or lower {weak_rx}), and check '
                        f'the antenna aim and feedline on {weak_tx}.', f'under {md.SNR_GAP_WARNING:.0f} dB',
                        name='SNR balance'))
    return out or _res(SKIP, detail='No SNR reading.')


@check('link.rates', 'Radio rates each way', 'link', 'Radio link')
def t_link_rates(ctx, l):
    if l['kind'] != 'radio' or not l['out']:
        return None
    tx, rx = _num(l['out'].get('tx_rate')), _num(l['out'].get('rx_rate'))
    if not tx or not rx:
        return _res(SKIP, detail='No rate reading.')
    ratio = min(tx, rx) / max(tx, rx)
    st = PASS if ratio >= md.RATE_RATIO_WARNING else MARGINAL if ratio >= md.RATE_RATIO_CRITICAL else FAIL
    low = min(tx, rx) < md.LOW_PHY_RATE_MBPS
    if low and st == PASS:
        st = MARGINAL
    return _res(st, f'TX {tx:.0f} / RX {rx:.0f} Mbps', '', None if st == PASS else
                'One direction runs a much lower rate: interference at that receiver, a chain problem or NOHT. '
                'See the link diagnosis.', 'within 2x of each other, over 6 Mbps')


@check('link.flaps', 'Link drops (24 h)', 'link', 'Link')
def t_link_flaps(ctx, l):
    n = l['flaps']
    st = PASS if n < md.FLAP_WARNING else MARGINAL if n < md.FLAP_CRITICAL else FAIL
    return _res(st, f'{n} state changes', '', None if st == PASS else
                'Flapping links make Babel reroute: look at SNR swings, reboots at either end and LQM blocks.',
                f'under {md.FLAP_WARNING}')


@check('link.tunnel', 'Tunnel up and answering (24 h)', 'link', 'Link')
def t_link_tunnel(ctx, l):
    if l['kind'] != 'tunnel':
        return None
    rows = (ctx.get('tunnel') or {}).get(l['peer']) or []
    if not rows:
        return _res(SKIP, None, 'No tunnel samples in 24 h.')
    up = sum(1 for r in rows if r.get('up')) / len(rows) * 100
    last = rows[-1]
    rtt = last.get('ping_ms') or last.get('rtt_ms')
    value = f'up {up:.0f}% of {len(rows)} samples' + (f', {rtt:.0f} ms' if rtt else '')
    status = PASS if up >= 95 else MARGINAL if up >= 80 else FAIL
    if not last.get('up'):
        status = FAIL
    return _res(status, value, 'Down now.' if not last.get('up') else
                f"{last.get('link_type') or 'tunnel'} up now, LQ {last.get('lq')}.",
                'Check the internet connection at both ends and the tunnel settings (keys, server address).'
                if status != PASS else None, expect='up 95%+')


@check('link.ssh', 'Retries, reconnects and chains (SSH)', 'link', 'Radio link',
       learned='COL→MMC Dec 1: 4-5 retries per frame with good SNR = interference at the receiver')
def t_link_ssh(ctx, l):
    if l['kind'] != 'radio':
        return None
    import ssh_health
    out = []
    names = {'retries': 'Retries', 'reconnects': 'Reconnects', 'chain': 'Receive chains'}
    macs = {(r.get('mac_address') or '').lower() for r in l['rows']}
    for kind, label in names.items():
        bad, evaluated = (ctx['ssh_cond'] or {}).get(kind, ({}, set()))
        for key in sorted(set(evaluated) | set(bad)):
            node, subj = key
            if not ((node == ctx['name'] and (subj == l['peer'] or str(subj).lower() in macs)) or
                    (node == l['peer'] and subj == ctx['name'])):
                continue
            nm = f'{label} at {node}'
            if key in bad:
                detail, sev = bad[key]
                out.append(_res(SEV_STATUS.get(sev, MARGINAL), None, detail, ssh_health.ADVICE.get(kind), name=nm))
            else:
                out.append(_res(PASS, None, '', name=nm))
    return out or None


@check('link.iperf', 'Throughput (iPerf, 7 days)', 'link', 'Link')
def t_link_iperf(ctx, l):
    runs = (ctx.get('iperf') or {}).get(l['peer']) or []
    if not runs:
        return None
    ok = [r for r in runs if r.get('ok') and r.get('mbps') is not None]
    if not ok:
        return _res(INFO, 'no successful run', runs[0].get('error') or '',
                    'iPerf failures are often the tool (server busy), not the link.')
    best = {}
    for r in ok:
        k = f"{r['source']} → {r['target']}"
        best.setdefault(k, r)
    return _res(INFO, '; '.join(f"{k}: {r['mbps']:.1f} Mbps" for k, r in best.items()),
                f"Latest runs (spare capacity, not link capacity: backbone links also carry traffic).")


@check('link.diagnosis', 'Link diagnosis (every stored check)', 'link', 'Diagnosis')
def t_link_diagnosis(ctx, l):
    """link_diagnostics.diagnose_pair: visibility, delivery, receivers, RF,
    near-far, interference, noise band, settings, routing, rates, flaps, watch."""
    if l['peer_node'] is None:
        return None
    import link_diagnostics
    try:
        d = link_diagnostics.diagnose_pair(ctx['name'], l['peer'], hours=24)
    except Exception as exc:
        logger.warning('self-test diagnose %s %s: %s', ctx['name'], l['peer'], exc)
        return _res(SKIP, detail=f'Diagnosis failed: {exc}')
    out = []
    v = d.get('verdict') or {}
    if v.get('text'):
        # A summary of the findings below: shown, not counted twice.
        out.append(_res(INFO, None, v['text'], None, name='Verdict'))
    for f in d.get('findings') or []:
        out.append(_res(SEV_STATUS.get(f['severity'], INFO), None, f.get('detail') or '',
                        f.get('recommendation'), name=f.get('title') or f.get('category')))
    if not d.get('findings'):
        out.append(_res(PASS, None, 'No findings.', name='Findings'))
    return out


# ------------------------------------------------------------------- mesh ---

@check('mesh.health', 'Mesh Health findings naming this node', 'mesh', 'Mesh Health')
def t_mesh_health(ctx, n):
    """The whole-mesh check (Status page), kept to findings naming this node,
    with the causes of combined findings listed one by one."""
    try:
        report = md.run_health_check(hours=24)
    except Exception as exc:
        return _res(SKIP, detail=f'Mesh Health failed: {exc}')
    out = []
    for f in report.get('findings') or []:
        if n not in (f.get('nodes') or []):
            continue
        for c in (f.get('causes') or [f]):
            out.append(_res(SEV_STATUS.get(c.get('severity'), INFO), None, c.get('detail') or '',
                            c.get('recommendation'), name=c.get('title')))
    return out or _res(PASS, 'none', 'No Mesh Health finding names this node.')


# -------------------------------------------------------------------- run ---

def _norm(results, test, subject):
    if results is None:
        return []
    if isinstance(results, dict):
        results = [results]
    out = []
    for r in results:
        r = dict(r)
        r['test'] = test['id']
        r['group'] = test['group']
        r['name'] = r.get('name') or test['name']
        r['subject'] = subject
        if test.get('learned'):
            r['learned'] = test['learned']
        out.append(r)
    return out


def _summary(results):
    c = Counter(r['status'] for r in results)
    worst = min((r['status'] for r in results), key=lambda s: RANK[s], default=PASS)
    if worst in (SKIP, INFO):
        worst = PASS
    return {'pass': c[PASS], 'marginal': c[MARGINAL], 'fail': c[FAIL], 'info': c[INFO], 'skip': c[SKIP],
            'overall': worst}


def _run_tests(ctx, scope, subject_key, subject_obj):
    out = []
    for t in REGISTRY:
        if t['scope'] != scope:
            continue
        try:
            out += _norm(t['fn'](ctx, subject_obj), t, subject_key)
        except Exception as exc:
            logger.warning('self-test %s on %s failed: %s', t['id'], subject_key, exc)
            out += _norm(_res(SKIP, detail=f'Test error: {exc}'), t, subject_key)
    return out


_running = set()


def run(name, neighbours=True, live=True, trigger='manual', store=True):
    """One run per node at a time, so repeated clicks can't stack probes on it.
    Each finished run is stored (selftest_history) with its changes since the
    node's previous run."""
    name = (name or '').lower()
    if name in _running:
        return {'node': name, 'error': 'A self-test of this node is already running', 'busy': True}
    _running.add(name)
    try:
        result = _run(name, neighbours, live)
    finally:
        _running.discard(name)
    if store and not result.get('error'):
        try:
            import selftest_history
            selftest_history.record(result, trigger, neighbours)
        except Exception:
            logger.exception('storing the self-test of %s failed', name)
    result['trigger'] = trigger
    return result


def _run(name, neighbours, live):
    started = time.monotonic()
    ctx = gather(name, neighbours=neighbours, live=live)
    if ctx is None:
        return {'node': name, 'error': 'Node not found'}
    sections = []
    node_res = _run_tests(ctx, 'node', name, name) + _run_tests(ctx, 'mesh', name, name)
    sections.append({'kind': 'node', 'subject': name, 'title': name, 'results': node_res})
    seen = {(r['name'], r['detail']) for r in node_res}
    for l in ctx['links']:
        res = []
        for r in _run_tests(ctx, 'link', l['peer'], l):
            # Link diagnoses repeat node-level findings (slow polls, a loud
            # neighbour) for every pair: keep the first.
            key = (r['name'], r['detail'])
            if r['test'] == 'link.diagnosis' and r['name'] not in ('Verdict', 'Findings') and key in seen:
                continue
            seen.add(key)
            res.append(r)
        sections.append({'kind': 'link', 'subject': l['peer'], 'link_kind': l['kind'], 'types': l['types'],
                         'title': f"{name} ↔ {l['peer']} ({', '.join(l['types'])})", 'results': res})
        if neighbours and l['peer_node']:
            nres = _run_tests(ctx, 'node', l['peer'], l['peer'])
            sections.append({'kind': 'neighbour', 'subject': l['peer'], 'title': l['peer'], 'results': nres})
    for s in sections:
        s['results'].sort(key=lambda r: RANK[r['status']])
        s['summary'] = _summary(s['results'])
    order = {'node': 0, 'link': 1, 'neighbour': 2}
    sections.sort(key=lambda s: (order[s['kind']], RANK[s['summary']['overall']], s['subject']))
    every = [r for s in sections for r in s['results']]
    return {'node': name, 'generated_at': ctx['now'].strftime(TS_FMT),
            'duration_s': round(time.monotonic() - started, 1), 'live': ctx['live_on'],
            'live_skip': ctx['live_skip'], 'summary': _summary(every), 'sections': sections,
            'tests_known': len(REGISTRY)}
