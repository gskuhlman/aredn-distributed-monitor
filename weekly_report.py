"""
Weekly report (Reports tab "Weekly Report").

A saved summary of one week (default: the 7 days before it is built):
  - headline: starting-node availability and outages, really-down /
    intermittent nodes (unreachable.py), warning events, maintenance windows;
  - worst links and nodes by health score (health_score.py), with the
    biggest drop;
  - new problems: warning/critical events of a (type, node) not seen in the
    week before, and nodes really down or intermittent this week but not last;
  - infrastructure: Infrastructure Review findings and the RF link verdicts
    that aren't OK (infra_audit.py, stored settings, no live refresh);
  - changes from the change log;
  - capacity flags and backbone capacity (capacity.py), single points of
    failure with the internet down (spof.py), weather-flagged links.
Each section is built on its own, so one failing leaves a note instead of
losing the report.

Stored in SQLite `weekly_reports` (JSON + plain text). The scheduled job runs
WEEKLY_REPORT_DAY at WEEKLY_REPORT_TIME and sends the text on the channels in
the `weekly_report_channels` setting (falls back to WEEKLY_REPORT_CHANNELS),
through notify.send, so channel secrets stay in notify's local config.
"""

import json
import re
import logging
from collections import defaultdict
from datetime import datetime, timedelta

import config
import database
import local_time

logger = logging.getLogger(__name__)
TS_FMT = '%Y-%m-%d %H:%M:%S'
DAYS = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')
PROBLEM_SEVERITIES = ('warning', 'critical')
# Frequent, mostly routine events: counted, not listed one by one.
ROUTINE_EVENTS = ('link_dropped', 'node_degraded', 'link_restored')
CHAT_LIMIT = 1800
_tables_ready = False


def ensure_tables():
    global _tables_ready
    if _tables_ready:
        return
    with database.get_connection() as conn:
        conn.execute('''
            CREATE TABLE IF NOT EXISTS weekly_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                start TEXT NOT NULL,
                end TEXT NOT NULL,
                trigger TEXT,
                summary TEXT,
                text TEXT,
                sent TEXT
            )
        ''')
    _tables_ready = True


def get_channels():
    raw = database.get_setting('weekly_report_channels', None)
    if raw is None:
        return list(config.WEEKLY_REPORT_CHANNELS)
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        value = [c.strip() for c in str(raw).split(',')]
    return [c for c in value if c in ('email', 'discord', 'ntfy', 'webhook')]


def set_channels(channels):
    clean = [c for c in (channels or []) if c in ('email', 'discord', 'ntfy', 'webhook')]
    database.set_setting('weekly_report_channels', json.dumps(clean))
    return clean


def _fmt(dt):
    return dt.strftime(TS_FMT)


def _iso(dt):
    return dt.strftime('%Y-%m-%dT%H:%M')


def _section(out, key, fn):
    try:
        out[key] = fn()
    except Exception as exc:
        logger.exception('weekly report section %s failed', key)
        out[key] = {'error': f'{type(exc).__name__}: {exc}'}


def _headline(start, end):
    import collector_health
    import maintenance
    import unreachable
    ch = collector_health.report(_fmt(start), _fmt(end))['summary']
    un = unreachable.summarize(unreachable.classify(_fmt(start), _fmt(end)))
    with database.get_connection() as conn:
        warn = conn.execute(f'''SELECT COUNT(*) FROM events WHERE timestamp >= ? AND timestamp < ?
                                AND severity IN ({','.join('?' * len(PROBLEM_SEVERITIES))})''',
                            (_fmt(start), _fmt(end)) + PROBLEM_SEVERITIES).fetchone()[0]
        reboots = conn.execute('''SELECT COUNT(*) FROM events WHERE timestamp >= ? AND timestamp < ?
                                  AND event_type = 'node_reboot' ''', (_fmt(start), _fmt(end))).fetchone()[0]
        polled = conn.execute('''SELECT COUNT(DISTINCT node_name) FROM node_health_history
                                 WHERE timestamp >= ? AND timestamp < ? AND probe_via IS NULL AND reachable = 1''',
                              (_fmt(start), _fmt(end))).fetchone()[0]
    return {'starting_node_availability_pct': ch.get('availability_pct'), 'starting_node_outages': ch.get('outages'),
            'starting_node_outage_minutes': ch.get('outage_minutes'), 'lost_scans': ch.get('lost_scans'),
            'nodes_answering': polled, 'really_down': un['really_down_nodes'], 'intermittent': un['intermittent_nodes'],
            'explained_unreachable': un['explained_nodes'], 'warning_events': warn, 'reboots': reboots,
            'maintenance_windows': len(maintenance.windows_between(start, end))}


def _worst(start, end, kind, n=8):
    import health_score
    r = health_score.scores(_iso(start), _iso(end), kind=kind, limit=100000)
    items = [i for i in r['items'] if i['avg'] is not None and not i.get('never_ok')]
    items.sort(key=lambda i: (i['avg'], i['min'] if i['min'] is not None else 101))
    out = []
    for i in items[:n]:
        out.append({'name': i.get('name') or f"{i['a']} ↔ {i['b']}", 'avg': i['avg'], 'min': i['min'],
                    'now': i['now'], 'infrastructure': i['infrastructure'],
                    'drop': {'points': i['drop']['points'], 'at': i['drop']['at']} if i['drop'] else None})
    return out


def _new_problems(start, end):
    import unreachable
    prev = start - (end - start)
    with database.get_connection() as conn:
        rows = conn.execute(f'''SELECT event_type, node_name, severity, MIN(timestamp), COUNT(*), MAX(details)
                                FROM events WHERE timestamp >= ? AND timestamp < ?
                                AND severity IN ({','.join('?' * len(PROBLEM_SEVERITIES))})
                                GROUP BY event_type, node_name''',
                            (_fmt(start), _fmt(end)) + PROBLEM_SEVERITIES).fetchall()
        before = {(r[0], r[1]) for r in conn.execute(f'''SELECT DISTINCT event_type, node_name FROM events
                                WHERE timestamp >= ? AND timestamp < ?
                                AND severity IN ({','.join('?' * len(PROBLEM_SEVERITIES))})''',
                            (_fmt(prev), _fmt(start)) + PROBLEM_SEVERITIES)}
        oldest = conn.execute('SELECT MIN(timestamp) FROM events').fetchone()[0]
    # No history before this week: nothing is "new", say so instead.
    baseline = bool(oldest and oldest < _fmt(start - timedelta(days=1)))
    new = [{'type': r[0], 'node': r[1], 'severity': r[2], 'first': r[3], 'count': r[4], 'detail': r[5]}
           for r in rows if (r[0], r[1]) not in before]
    routine = defaultdict(int)
    for e in new:
        if e['type'] in ROUTINE_EVENTS:
            routine[e['type']] += 1
    events = [e for e in new if e['type'] not in ROUTINE_EVENTS]
    rank = {'critical': 0, 'warning': 1}
    events.sort(key=lambda e: (rank.get(e['severity'], 2), -e['count'], e['first']))
    now_bad = {n: r for n, r in unreachable.classify(_fmt(start), _fmt(end)).items()
               if r['cause'] in ('really_down', 'intermittent')}
    was_bad = {n for n, r in unreachable.classify(_fmt(prev), _fmt(start)).items()
               if r['cause'] in ('really_down', 'intermittent')}
    nodes = [{'name': n, 'cause': r['cause_label'], 'failed_polls': r['failed_polls']}
             for n, r in sorted(now_bad.items()) if n not in was_bad]
    return {'events': events[:25], 'events_total': len(events), 'nodes': nodes,
            'routine': {t: n for t, n in routine.items()}, 'baseline': baseline}


def _infrastructure():
    import infra_audit
    r = infra_audit.run_review(refresh=False)
    if r.get('error'):
        return {'error': r['error']}
    bad = [l for l in r['links'] if l.get('severity') not in ('ok', 'info')]
    return {'counts': r['counts'],
            'findings': [{'severity': f['severity'], 'title': f['title']} for f in r['findings']
                         if f['severity'] in ('critical', 'warning')][:12],
            'links': [{'a': l['a'], 'b': l['b'], 'severity': l['severity'], 'verdict': l['verdict']} for l in bad][:12],
            'links_total': len(r['links'])}


def _changes(start, end):
    with database.get_connection() as conn:
        return [dict(r) for r in conn.execute('''
            SELECT timestamp, node_name, peer_node, category, description, source FROM change_log
            WHERE timestamp >= ? AND timestamp < ? ORDER BY timestamp''', (_fmt(start), _fmt(end)))]


def _verdicts(start, end):
    import change_verdict
    return [{'change_id': v['change_id'], 'node': v['node_name'], 'time': v['change_time'], 'verdict': v['verdict'],
             'text': v['text']}
            for v in change_verdict.list_verdicts(days=max(1, (datetime.now() - start).days + 1))
            if start.strftime(TS_FMT) <= (v['created_at'] or '') < end.strftime(TS_FMT)
            and v['verdict'] not in ('duplicate', 'n/a')]


def _capacity():
    import capacity
    r = capacity.report(hours=24 * 7)
    return {'flags': [{'link': f"{l['source']} → {l['target']}", 'flag': l['flag']} for l in r['links'] if l['flag']],
            'backbone': [{'link': f"{l['source']} → {l['target']}", 'capacity': l['capacity'],
                          'basis': l['capacity_basis'], 'phy': l['phy_mbps'], 'spare': l['spare_mbps']}
                         for l in r['links'] if l['backbone']]}


def _spof():
    import spof
    r = spof.report(exclude_tunnels=True)
    return [{'link': f"{l['a']} ↔ {l['b']}", 'type': l['type'], 'quality': l['quality'], 'behind': l['behind'],
             'behind_infra': l['behind_infra'], 'risk': l['risk']} for l in r.get('links', [])[:5]]


def _weather(start, end):
    import weather
    r = weather.summary(start=_fmt(start), end=_fmt(end))
    return [{'link': f"{x['source']} → {x['target']}", 'verdicts': x['verdicts']} for x in r.get('flagged', [])][:8]


def _site_outages(start, end):
    import incidents
    return [{'site': i.get('site'), 'title': i['title'], 'opened_at': i['opened_at'], 'resolved_at': i.get('resolved_at'),
             'cause': i.get('cause'), 'root_cause': i.get('root_cause'), 'nodes': len(i.get('nodes') or [])}
            for i in incidents.site_outages(_fmt(start), _fmt(end))]


def _site_uptime(start, end):
    """Per infrastructure site: site up % (time not in a site-outage incident,
    i.e. not every radio there down at once) and its radios' node uptime."""
    import incidents
    import site_dashboard
    import uptime
    incidents.ensure_tables()
    sites = site_dashboard.sites()
    if not sites:
        return []
    window_min = (end - start).total_seconds() / 60
    s_, e_ = _fmt(start), _fmt(end)
    down = {}
    with database.get_connection() as conn:
        for r in conn.execute('''SELECT site, opened_at, resolved_at FROM incidents WHERE kind = 'site_outage'
                                 AND opened_at < ? AND (resolved_at IS NULL OR resolved_at > ?)''', (e_, s_)):
            a = max(datetime.strptime(r['opened_at'][:19], '%Y-%m-%d %H:%M:%S'), start)
            b = min(datetime.strptime(r['resolved_at'][:19], '%Y-%m-%d %H:%M:%S'), end) if r['resolved_at'] else end
            if b > a and r['site']:
                code = r['site'].upper()
                down.setdefault(code, []).append((a, b))
        radios = uptime.node_uptime(s_, e_, [n for x in sites for n in x['nodes']], conn)
    out = []
    for x in sites:
        spans = sorted(down.get(x['code'].upper(), []))
        minutes, cur = 0.0, None
        for a, b in spans:                      # merge overlapping outages
            if cur and a <= cur[1]:
                cur = (cur[0], max(cur[1], b))
            else:
                if cur:
                    minutes += (cur[1] - cur[0]).total_seconds() / 60
                cur = (a, b)
        if cur:
            minutes += (cur[1] - cur[0]).total_seconds() / 60
        pcts = [(n, radios[n]['uptime_pct']) for n in x['nodes'] if radios.get(n, {}).get('uptime_pct') is not None]
        worst = min(pcts, key=lambda p: p[1]) if pcts else None
        out.append({'site': x['code'], 'name': x['name'], 'radios': len(x['nodes']),
                    'site_uptime_pct': round(100.0 * (1 - minutes / window_min), 2) if window_min else None,
                    'outages': len(spans), 'down_minutes': round(minutes),
                    'radio_uptime_pct': round(sum(p for _, p in pcts) / len(pcts), 2) if pcts else None,
                    'worst_radio': {'name': worst[0], 'uptime_pct': worst[1]} if worst else None,
                    'reboots': sum(radios.get(n, {}).get('reboots') or 0 for n in x['nodes'])})
    out.sort(key=lambda r: (r['site_uptime_pct'] if r['site_uptime_pct'] is not None else 101,
                            r['radio_uptime_pct'] if r['radio_uptime_pct'] is not None else 101))
    return out


def _node_table(start, end):
    """Every polled node this week: uptime %, down minutes, average response
    time and load (node_health_history: the scanner's own polls)."""
    import uptime
    s_, e_ = _fmt(start), _fmt(end)
    with database.get_connection() as conn:
        up = uptime.node_uptime(s_, e_, None, conn)
        avgs = {r['node_name']: r for r in conn.execute('''
            SELECT node_name, AVG(response_ms) AS resp, AVG(load1) AS load
            FROM node_health_history WHERE timestamp >= ? AND timestamp < ? AND reachable = 1
              AND probe_via IS NULL GROUP BY node_name''', (s_, e_))}
        infra = set(database.get_infrastructure_nodes())
    out = []
    for name, u in up.items():
        a = avgs.get(name)
        out.append({'node': name, 'infrastructure': name in infra, 'uptime_pct': u.get('uptime_pct'),
                    'down_minutes': round(u.get('down_minutes') or 0),
                    'avg_response_ms': round(a['resp']) if a and a['resp'] is not None else None,
                    'avg_load': round(a['load'], 2) if a and a['load'] is not None else None,
                    'reboots': u.get('reboots') or 0})
    out.sort(key=lambda r: (r['uptime_pct'] if r['uptime_pct'] is not None else 101, r['node']))
    return out


def _rf_links(start, end):
    """Every RF link this week, per direction (link_history_hourly, weighted by
    samples): quality, SNR both ways, ping, jitter, PHY rates, and the average
    iperf result for that direction."""
    s_, e_ = _fmt(start), _fmt(end)

    def w(col):
        return f'SUM({col} * samples) / NULLIF(SUM(CASE WHEN {col} IS NOT NULL THEN samples END), 0)'
    with database.get_connection() as conn:
        rows = conn.execute(f'''
            SELECT source_node, target_node, SUM(samples) AS n, {w('quality_med')} AS q, {w('snr_med')} AS snr,
                   {w('rev_snr_med')} AS rev_snr, {w('ping_avg_med')} AS ping, {w('jitter_med')} AS jitter,
                   {w('tx_bitrate_med')} AS tx, {w('rx_bitrate_med')} AS rx
            FROM link_history_hourly WHERE link_type = 'RF' AND hour >= ? AND hour < ?
            GROUP BY source_node, target_node''', (s_, e_)).fetchall()
        iperf = {(r['source'], r['target']): (r['mbps'], r['runs']) for r in conn.execute('''
            SELECT source, target, AVG(mbps) AS mbps, COUNT(*) AS runs FROM iperf_results
            WHERE ok = 1 AND mbps IS NOT NULL AND timestamp >= ? AND timestamp < ? GROUP BY source, target''', (s_, e_))}

    def r1(v, nd=1):
        return None if v is None else (round(v) if nd == 0 else round(v, nd))
    out = []
    for r in rows:
        ip = iperf.get((r['source_node'], r['target_node']))
        out.append({'source': r['source_node'], 'target': r['target_node'], 'samples': r['n'],
                    'avg_quality': r1(r['q'], 0), 'avg_snr': r1(r['snr'], 0), 'rev_snr': r1(r['rev_snr'], 0),
                    'avg_ping_ms': r1(r['ping']), 'jitter_ms': r1(r['jitter']),
                    'iperf_mbps': r1(ip[0]) if ip else None, 'iperf_runs': ip[1] if ip else 0,
                    'tx_mbps': r1(r['tx']), 'rx_mbps': r1(r['rx'])})
    out.sort(key=lambda r: (r['source'], r['target']))
    return out


def _table(headers, rows, aligns):
    """Fixed-width text table (email / copy)."""
    cells = [[('-' if v is None else str(v)) for v in row] for row in rows]
    widths = [max([len(h)] + [len(c[i]) for c in cells]) for i, h in enumerate(headers)]

    def line(vals):
        return '  ' + '  '.join(v.ljust(widths[i]) if aligns[i] == 'l' else v.rjust(widths[i])
                                for i, v in enumerate(vals)).rstrip()
    return [line(headers), line(['-' * x for x in widths])] + [line(c) for c in cells]


def _services(start, end):
    """Service checks this week (service_check.availability): totals and the services that missed checks."""
    import service_check
    rows = service_check.availability(start, end)
    checked = [r for r in rows if r['checks']]
    perfect = sum(1 for r in checked if r['availability_pct'] == 100)
    return {'services': len(checked), 'all_answered': perfect,
            'since': min((r['first_day'] for r in checked), default=None),
            'problems': [r for r in checked if r['availability_pct'] < 100 or r['outages']][:25]}


HYGIENE_LOW = 70          # nodes under this score are listed


def _hygiene(start):
    """Node hygiene (hygiene.py) now: average and change since the last saved
    report, the commonest fixes, the lowest-scoring nodes and owners."""
    import hygiene
    r = hygiene.report()
    rows = [n for n in r['nodes'] if n['score'] is not None]
    if not rows:
        return {}
    prev = None
    ensure_tables()
    with database.get_connection() as conn:
        last = conn.execute('SELECT summary FROM weekly_reports WHERE end <= ? ORDER BY end DESC LIMIT 1',
                            (_fmt(start + timedelta(hours=12)),)).fetchone()
    if last:
        try:
            prev = (json.loads(last[0]).get('hygiene') or {}).get('average')
        except (ValueError, AttributeError):
            prev = None
    fixes = defaultdict(int)
    for n in rows:
        for c in n['checks']:
            if not c['ok']:
                fixes[c['key']] += 1
    return {'average': r['average'], 'previous_average': prev, 'nodes': len(rows),
            'perfect': sum(1 for n in rows if n['score'] == 100),
            'low': sum(1 for n in rows if n['score'] < HYGIENE_LOW),
            'latest_release': r.get('latest_release'),
            'common_fixes': sorted(fixes.items(), key=lambda kv: -kv[1])[:6],
            'worst_nodes': [{'name': n['name'], 'score': n['score'], 'fixes': n['fixes'][:2]}
                            for n in rows if n['score'] < HYGIENE_LOW][:15],
            # Every node with something to fix, by owner then score: the full to-do list.
            'action_items': [{'name': n['name'], 'owner': n['owner'], 'score': n['score'], 'fixes': n['fixes']}
                             for n in sorted(rows, key=lambda n: (n['owner'], n['score'], n['name'])) if n['fixes']],
            'owners': [{'owner': o['owner'], 'nodes': o['nodes'], 'avg_score': o['avg_score'], 'fixes': o['fixes']}
                       for o in r['owners'] if o['avg_score'] < HYGIENE_LOW][:10]}


HYGIENE_FIX_LABEL = {'location': 'no location', 'location_plausible': 'location looks wrong',
                     'firmware': 'firmware behind', 'description': 'no description',
                     'contact': 'no owner contact', 'name': 'name lacks a callsign', 'azimuth': 'no antenna azimuth',
                     'antenna': 'antenna model not set', 'height': 'no antenna height',
                     'polled': 'not read in the last day', 'timezone': 'clock not on official time'}


# Plain-language overview at the top of the report (_overview).
OVERVIEW_SERVICE_PCT = 50        # an infrastructure service under this is "down"
OVERVIEW_REBOOTS = 3             # an infrastructure radio rebooting this often is listed
OVERVIEW_SILENT = timedelta(hours=1)   # infrastructure radio not heard this long before the end
OVERVIEW_EPISODE = timedelta(minutes=15)  # route-count drops this close together are one episode
OVERVIEW_OUTSIDE_UPTIME = 90     # other nodes under this uptime % are named


def _route_episodes(start, end, infra):
    """Babel route-count drops on infrastructure radios, grouped into episodes:
    [{start, sites, radios, worst_pct}]. Several sites at once means the routes
    went missing beyond our sites; one site means that site's own links."""
    with database.get_connection() as conn:
        rows = conn.execute("""SELECT timestamp, node_name, details FROM events WHERE event_type = 'route_count_drop'
                               AND timestamp >= ? AND timestamp < ? ORDER BY timestamp""", (_fmt(start), _fmt(end))).fetchall()
    eps = []
    for ts, node, details in rows:
        if node not in infra:
            continue
        t = datetime.strptime(ts[:19], '%Y-%m-%d %H:%M:%S')
        m = re.search(r'\((\d+)% fewer\)', details or '')
        pct = int(m.group(1)) if m else None
        if not eps or t - eps[-1]['last'] > OVERVIEW_EPISODE:
            eps.append({'start': ts[:19], 'last': t, 'sites': set(), 'radios': set(), 'worst_pct': None})
        e = eps[-1]
        e['last'] = t
        e['sites'].add(infra[node] or '?')
        e['radios'].add(node)
        if pct is not None and (e['worst_pct'] is None or pct > e['worst_pct']):
            e['worst_pct'] = pct
    return [{'start': e['start'], 'sites': sorted(e['sites']), 'radios': len(e['radios']), 'worst_pct': e['worst_pct']}
            for e in eps]


def _overview(r, start, end):
    """The week in a few lines, built from the other sections: how each site
    ran, the backbone links, what needs attention at our sites, and the worst
    nodes that are not ours. Each line names the section with the detail."""
    infra = database.get_infrastructure_nodes()
    stored = database.stored_node_names()
    sites = r.get('site_uptime') if isinstance(r.get('site_uptime'), list) else []
    outages = r.get('site_outages') if isinstance(r.get('site_outages'), list) else []
    cause = {'power': 'power outage', 'network': 'network outage'}
    site_lines = []
    for x in sorted(sites, key=lambda x: x['site']):
        line = {'site': x['site'], 'name': x['name'], 'uptime_pct': x['site_uptime_pct'], 'radios': x['radios'],
                'radio_uptime_pct': x['radio_uptime_pct'], 'outages': []}
        for o in outages:
            if (o.get('site') or '').upper() == x['site'].upper():
                line['outages'].append({'from': o['opened_at'][:16], 'to': (o.get('resolved_at') or '')[:16] or None,
                                        'cause': cause.get(o.get('cause'), 'cause not known')})
        site_lines.append(line)

    backbone = {}
    cap = r.get('capacity') if isinstance(r.get('capacity'), dict) and not _err(r.get('capacity')) else {}
    for b in cap.get('backbone') or []:
        a, _, z = b['link'].partition(' → ')
        key = tuple(sorted((a, z)))
        if b['capacity'] is not None:
            backbone.setdefault(key, []).append(b['capacity'])
    backbone_lines = [{'a': k[0], 'b': k[1], 'min_mbps': round(min(v)), 'max_mbps': round(max(v))}
                      for k, v in sorted(backbone.items())]

    attention = []
    with database.get_connection() as conn:
        for row in conn.execute(f"""SELECT name, last_seen FROM nodes WHERE name IN ({','.join('?' * len(infra)) or "''"})""",
                                sorted(infra)):
            if row['name'].lower() in stored or not row['last_seen']:
                continue
            seen = datetime.strptime(row['last_seen'][:19], '%Y-%m-%d %H:%M:%S')
            if seen < end - OVERVIEW_SILENT:
                attention.append({'kind': 'silent', 'node': row['name'], 'site': infra[row['name']],
                                  'text': f"{row['name']} ({infra[row['name']]}) has not been heard from since {row['last_seen'][5:16]}"})
        unadvertised = {(n, d.split('Service ', 1)[-1].split(' (', 1)[0]): ts[:16] for ts, n, d in conn.execute(
            """SELECT timestamp, node_name, details FROM events WHERE event_type = 'service_unadvertised'
               AND timestamp >= ? AND timestamp < ? ORDER BY timestamp""", (_fmt(start), _fmt(end)))}
        reboots = conn.execute("""SELECT node_name, COUNT(*), MIN(timestamp), MAX(timestamp) FROM events
                                  WHERE event_type = 'node_reboot' AND timestamp >= ? AND timestamp < ?
                                  GROUP BY node_name""", (_fmt(start), _fmt(end))).fetchall()
    sv = r.get('services') if isinstance(r.get('services'), dict) and not _err(r.get('services')) else {}
    for x in sv.get('problems') or []:
        if x['node_name'] in infra and x['availability_pct'] is not None and x['availability_pct'] < OVERVIEW_SERVICE_PCT:
            gone = unadvertised.get((x['node_name'], x['service_name']))
            attention.append({'kind': 'service', 'node': x['node_name'], 'site': infra[x['node_name']],
                              'text': f"{x['service_name']} on {x['node_name']} answered {x['availability_pct']:g}% of "
                                      f"{x['checks']} checks" + (f"; the node stopped advertising it on {gone[5:]}" if gone else '')})
    for name, n, first, last in reboots:
        if name in infra and n >= OVERVIEW_REBOOTS:
            attention.append({'kind': 'reboots', 'node': name, 'site': infra[name],
                              'text': f"{name} ({infra[name]}) rebooted {n} times ({first[5:16]} to {last[5:16]})"})
    eps = _route_episodes(start, end, infra)
    for e in (e for e in eps if len(e['sites']) > 1):
        attention.append({'kind': 'routes', 'sites': e['sites'], 'start': e['start'],
                          'text': f"Babel routes dropped {e['start'][5:16]} at {', '.join(e['sites'])} at once on "
                                  f"{e['radios']} radio(s)" + (f" (up to {e['worst_pct']}% fewer)" if e['worst_pct'] is not None else '')
                                  + ': the routes went missing beyond our sites'})
    local = defaultdict(list)
    for e in eps:
        if len(e['sites']) == 1:
            local[e['sites'][0]].append(e)
    for site, es in sorted(local.items()):
        worst = max((e['worst_pct'] for e in es if e['worst_pct'] is not None), default=None)
        attention.append({'kind': 'routes', 'sites': [site], 'start': es[0]['start'], 'count': len(es),
                          'text': f"Babel routes dropped {len(es)} time(s) only at {site}"
                                  + (f" (up to {worst}% fewer, last {es[-1]['start'][5:16]})" if worst is not None else '')
                                  + ": look at that site's links to the rest of the mesh"})
    inf = r.get('infrastructure') if isinstance(r.get('infrastructure'), dict) and not _err(r.get('infrastructure')) else {}
    if inf.get('links'):
        attention.append({'kind': 'links', 'text': f"{len(inf['links'])} of {inf.get('links_total', 0)} infrastructure RF "
                                                   "link(s) are not OK (see Infrastructure links)"})
    for f in cap.get('flags') or []:
        attention.append({'kind': 'capacity', 'text': f"{f['link']}: {f['flag']}"})

    nodes = r.get('nodes') if isinstance(r.get('nodes'), list) else []
    outside = [{'node': n['node'], 'uptime_pct': n['uptime_pct']} for n in nodes
               if not n['infrastructure'] and n['uptime_pct'] is not None and n['uptime_pct'] < OVERVIEW_OUTSIDE_UPTIME]

    down_sites = [s for s in site_lines if s['outages']]
    if not sites:
        verdict = 'No infrastructure sites are set up, so there is no site summary.'
    elif not down_sites and not any(a['kind'] in ('silent', 'service') for a in attention):
        verdict = 'A good week: every site stayed up and every infrastructure radio and service answered.'
    elif not down_sites:
        verdict = 'Every site stayed up, but some of our radios or services need attention.'
    else:
        verdict = ('Every site stayed up apart from ' + '; '.join(
            f"{s['site']} ({', '.join(o['cause'] + ' ' + o['from'][5:] + (' – ' + o['to'][11:] if o['to'] else ', still down') for o in s['outages'])})"
            for s in down_sites) + '.')
    return {'verdict': verdict, 'sites': site_lines, 'backbone': backbone_lines,
            'attention': attention, 'outside': outside[:5]}


def _render_overview(o, short=False):
    if not o or _err(o):
        return [f"\nSummary: unavailable ({o['error']})"] if _err(o) else []
    pct = lambda v: '?' if v is None else f'{v:g}%'
    lines = ['\nSummary:', '  ' + o['verdict']]
    if o['sites']:
        lines.append('  Sites: ' + '; '.join(f"{s['site']} {pct(s['uptime_pct'])}" for s in o['sites']) + '.')
    for b in o['backbone']:
        rng = f"{b['min_mbps']}" if b['min_mbps'] == b['max_mbps'] else f"{b['min_mbps']}–{b['max_mbps']}"
        lines.append(f"  Backbone {b['a']} ↔ {b['b']}: {rng} Mbps (nightly iPerf).")
    att = o['attention'][:6] if short else o['attention']
    if att:
        lines.append('  Needs attention:')
        lines.extend(f"    - {a['text']}." for a in att)
        if len(o['attention']) > len(att):
            lines.append(f"    - and {len(o['attention']) - len(att)} more in the full report.")
    if o['outside']:
        lines.append('  Lowest uptime, not ours: ' + ', '.join(f"{n['node']} {pct(n['uptime_pct'])}" for n in o['outside']) + '.')
    return lines


def build(end=None, days=7):
    end = end or datetime.now().replace(second=0, microsecond=0)
    start = end - timedelta(days=days)
    out = {'start': _fmt(start), 'end': _fmt(end), 'generated_at': _fmt(datetime.now())}
    _section(out, 'headline', lambda: _headline(start, end))
    _section(out, 'worst_links', lambda: _worst(start, end, 'link'))
    _section(out, 'worst_nodes', lambda: _worst(start, end, 'node'))
    _section(out, 'new_problems', lambda: _new_problems(start, end))
    _section(out, 'site_outages', lambda: _site_outages(start, end))
    _section(out, 'site_uptime', lambda: _site_uptime(start, end))
    _section(out, 'services', lambda: _services(start, end))
    _section(out, 'nodes', lambda: _node_table(start, end))
    _section(out, 'rf_links', lambda: _rf_links(start, end))
    _section(out, 'hygiene', lambda: _hygiene(start))
    _section(out, 'infrastructure', _infrastructure)
    _section(out, 'selftest', lambda: __import__('selftest_history').week_changes(start, end))
    _section(out, 'changes', lambda: _changes(start, end))
    _section(out, 'change_verdicts', lambda: _verdicts(start, end))
    _section(out, 'capacity', _capacity)
    _section(out, 'spof', _spof)
    _section(out, 'weather', lambda: _weather(start, end))
    _section(out, 'overview', lambda: _overview(out, start, end))
    return out


def _err(section):
    return isinstance(section, dict) and section.get('error')


def render_text(r, short=False):
    """Plain text for email/webhook (short=True: chat-sized summary)."""
    lines = [f"AREDN weekly report {r['start'][:10]} – {r['end'][:10]} (times are {local_time.label(r['end'])})"]
    h = r.get('headline') or {}
    if not _err(h):
        lines.append(f"Starting node: {h['starting_node_availability_pct'] if h['starting_node_availability_pct'] is not None else '?'}% available, "
                     f"{h['starting_node_outages']} outage(s), {h['lost_scans']} lost scan(s). "
                     f"Nodes answering: {h['nodes_answering']}; really down {h['really_down']}, intermittent {h['intermittent']}. "
                     f"Warnings: {h['warning_events']}, reboots: {h['reboots']}, maintenance windows: {h['maintenance_windows']}.")
    lines.extend(_render_overview(r.get('overview'), short))

    def block(title, items, fmt, limit):
        if _err(items):
            lines.append(f'\n{title}: unavailable ({items["error"]})')
            return
        if not items:
            return
        lines.append(f'\n{title}:')
        for i in items[:limit]:
            lines.append('  - ' + fmt(i))

    lim = 4 if short else 10
    block('Site outages', r.get('site_outages'),
          lambda o: f"{o['site'] or o['title']} {o['opened_at'][5:16]}"
                    + (f" – {o['resolved_at'][5:16]}" if o.get('resolved_at') else ' (still down)')
                    + f": {o['nodes']} radio(s), " + ({'power': 'power outage (radios came back rebooted)',
                                                      'network': 'network (radios kept running)'}.get(o.get('cause'))
                                                     or 'cause not known yet'), 4 if short else 10)
    def pct(v):
        return '?' if v is None else f'{v:g}%'

    block('Site uptime', r.get('site_uptime'),
          lambda x: f"{x['site']}{' ' + x['name'] if x['name'] and x['name'] != x['site'] else ''}: site {pct(x['site_uptime_pct'])}"
                    + (f" ({x['outages']} outage(s), {x['down_minutes']} min)" if x['outages'] else '')
                    + f"; {x['radios']} radio(s) avg {pct(x['radio_uptime_pct'])}"
                    + (f", worst {x['worst_radio']['name']} {pct(x['worst_radio']['uptime_pct'])}"
                       if x['worst_radio'] and x['worst_radio']['uptime_pct'] != x['radio_uptime_pct'] else '')
                    + (f", {x['reboots']} reboot(s)" if x['reboots'] else ''), 6 if short else 40)
    sv = r.get('services') or {}
    if _err(sv):
        lines.append(f"\nServices: unavailable ({sv['error']})")
    elif sv.get('services'):
        since = f" (tracked since {sv['since']})" if sv.get('since') and sv['since'] > r['start'][:10] else ''
        lines.append(f"\nServices: {sv['all_answered']} of {sv['services']} answered every check while their node was up{since}.")
        block('Services that missed checks', sv.get('problems'),
              lambda x: f"{x['node_name']} {x['service_name']}: {pct(x['availability_pct'])} of {x['checks']} checks"
                        + (f", {x['outages']} outage alert(s)" if x['outages'] else '')
                        + (f" [{x['mute']}d]" if x['mute'] else ''), lim)
    block('Worst links', r.get('worst_links'), lambda i: f"{i['name']}: avg {i['avg']}, min {i['min']}"
          + (f", dropped {i['drop']['points']} at {i['drop']['at'][5:16]}" if i['drop'] else ''), lim)
    block('Worst nodes', r.get('worst_nodes'), lambda i: f"{i['name']}: avg {i['avg']}, min {i['min']}", lim)
    np_ = r.get('new_problems') or {}
    if _err(np_):
        lines.append(f"\nNew problems: unavailable ({np_['error']})")
    else:
        if not np_.get('baseline'):
            lines.append("\nNew problems: no history before this week, so everything below is this week's, not new.")
        if np_.get('routine'):
            lines.append('Routine: ' + ', '.join(f"{t.replace('_', ' ')} on {n} node(s)" for t, n in np_['routine'].items()) + '.')
        block(f"New problems ({np_.get('events_total', 0)} new event kind(s))", np_.get('events'),
              lambda e: f"{e['severity']}: {e['type'].replace('_', ' ')} on {e['node']} ×{e['count']} (first {e['first'][5:16]})",
              lim)
        block('Newly unreachable', np_.get('nodes'), lambda n: f"{n['name']}: {n['cause']} ({n['failed_polls']} failed polls)", lim)
    hy = r.get('hygiene') or {}
    if _err(hy):
        lines.append(f"\nNode hygiene: unavailable ({hy['error']})")
    elif hy:
        trend = ''
        if hy.get('previous_average') is not None:
            d = hy['average'] - hy['previous_average']
            trend = f" ({'+' if d > 0 else ''}{d} since the last report)" if d else ' (no change since the last report)'
        lines.append(f"\nNode hygiene: average score {hy['average']}/100{trend}; {hy['perfect']} of {hy['nodes']} node(s) "
                     f"at 100, {hy['low']} under {HYGIENE_LOW}"
                     + (f"; newest firmware {hy['latest_release']}" if hy.get('latest_release') else '') + '.')
        if hy.get('common_fixes'):
            lines.append('Most common fixes: ' + ', '.join(f"{HYGIENE_FIX_LABEL.get(k, k)} ({n})"
                                                           for k, n in hy['common_fixes']) + '.')
        if short:
            block('Lowest hygiene scores', hy.get('worst_nodes'),
                  lambda n: f"{n['name']}: {n['score']}" + (f" – {'; '.join(n['fixes'])}" if n['fixes'] else ''), lim)
        else:
            items = hy.get('action_items') or []
            if items:
                lines.append(f"\nHygiene action items ({len(items)} node(s), by owner):")
                owner = None
                for n in items:
                    if n['owner'] != owner:
                        owner = n['owner']
                        lines.append(f"  {owner}:")
                    lines.append(f"    {n['name']} ({n['score']}/100):")
                    lines.extend(f"      - {f}" for f in n['fixes'])
            block('Owners to nudge', hy.get('owners'),
                  lambda o: f"{o['owner']}: avg {o['avg_score']} over {o['nodes']} node(s), {o['fixes']} fix(es)", lim)
    inf = r.get('infrastructure') or {}
    if _err(inf):
        lines.append(f"\nInfrastructure: unavailable ({inf['error']})")
    elif inf:
        c = inf.get('counts', {})
        lines.append(f"\nInfrastructure review: {c.get('critical', 0)} critical, {c.get('warning', 0)} warning finding(s); "
                     f"{len(inf.get('links', []))} of {inf.get('links_total', 0)} infrastructure RF link(s) not OK.")
        block('Infrastructure findings', inf.get('findings'), lambda f: f"{f['severity']}: {f['title']}", lim)
        block('Infrastructure links', inf.get('links'), lambda l: f"{l['a']} ↔ {l['b']}: {l['verdict']}", lim)
    block('Self-test results that got worse', r.get('selftest'),
          lambda t: f"{t['node']}: {t['worse_count']} worse ("
                    + '; '.join(f"{c['name']}{' on ' + c['subject'] if c['subject'] != t['node'] else ''}: "
                                f"{c['before'] or 'new'} -> {c['after']}" for c in t['worse'][:3]) + ')', lim)
    block('Changes', r.get('changes'), lambda c: f"{c['timestamp'][5:16]} {c['node_name']}: {c['category']} – {c['description'] or ''}", lim)
    block('Before/after verdicts', r.get('change_verdicts'), lambda v: f"{v['verdict']}: {v['text']}", lim)
    cap = r.get('capacity') or {}
    if not _err(cap):
        block('Capacity drops', cap.get('flags'), lambda f: f"{f['link']}: {f['flag']}", lim)
        if not short:
            block('Backbone capacity', cap.get('backbone'), lambda b: f"{b['link']}: {b['capacity'] if b['capacity'] is not None else '?'} Mbps"
                  + (f" (PHY {b['phy']})" if b['phy'] else '') + (f", spare {b['spare']}" if b['spare'] is not None else ''), lim)
    block('Single points of failure with the internet down', r.get('spof'),
          lambda s: f"{s['link']} ({s['type']}{', quality ' + str(s['quality']) + '%' if s['quality'] is not None else ''}): "
                    f"{s['behind']} node(s) behind" + (f", {s['behind_infra']} infrastructure" if s['behind_infra'] else ''),
          3 if short else 5)
    if not short:
        block('Weather-flagged links', r.get('weather'), lambda w: f"{w['link']}: {'; '.join(w['verdicts'])}", lim)
    nodes, rf = r.get('nodes'), r.get('rf_links')
    if short:
        if isinstance(nodes, list) and isinstance(rf, list):
            lines.append(f"\nNode list ({len(nodes)}) and RF links ({len(rf)}): in the full report.")
    else:
        if _err(nodes):
            lines.append(f"\nNodes: unavailable ({nodes['error']})")
        elif nodes:
            lines.append(f"\nNodes ({len(nodes)}, lowest uptime first; * = infrastructure):")
            lines.extend(_table(['Node', 'Uptime %', 'Down (min)', 'Avg resp (ms)', 'Avg load'],
                                [[n['node'] + (' *' if n['infrastructure'] else ''), n['uptime_pct'], n['down_minutes'],
                                  n['avg_response_ms'], n['avg_load']] for n in nodes], 'lrrrr'))
        if _err(rf):
            lines.append(f"\nRF links: unavailable ({rf['error']})")
        elif rf:
            lines.append(f"\nRF links ({len(rf)}, each direction; SNR dB, ping/jitter ms, Mbps):")
            lines.extend(_table(['Source', 'Target', 'Avg Q %', 'Avg SNR', 'Rev SNR', 'Avg ping', 'Jitter', 'iperf',
                                 'TX Mbps', 'RX Mbps'],
                                [[x['source'], x['target'], x['avg_quality'], x['avg_snr'], x['rev_snr'], x['avg_ping_ms'],
                                  x['jitter_ms'], x['iperf_mbps'], x['tx_mbps'], x['rx_mbps']] for x in rf], 'llrrrrrrrr'))
    text = '\n'.join(lines)
    if short and len(text) > CHAT_LIMIT:
        text = text[:CHAT_LIMIT - 20] + '\n… (full report in the app)'
    return text


def save(r, trigger='manual', sent=None):
    ensure_tables()
    with database.get_connection() as conn:
        cur = conn.execute('''INSERT INTO weekly_reports (created_at, start, end, trigger, summary, text, sent)
                              VALUES (?, ?, ?, ?, ?, ?, ?)''',
                           (r['generated_at'], r['start'], r['end'], trigger, json.dumps(r), render_text(r),
                            json.dumps(sent or {})))
        return cur.lastrowid


def _update_sent(report_id, sent):
    with database.get_connection() as conn:
        conn.execute('UPDATE weekly_reports SET sent = ? WHERE id = ?', (json.dumps(sent), report_id))


def send(report_id, channels=None, send_fn=None):
    """Send a saved report on channels (default: the configured ones).
    Returns {channel: 'sent' | error}."""
    import notify
    r = get(report_id)
    if not r:
        return None
    channels = channels if channels is not None else get_channels()
    title = f"AREDN weekly report {r['start'][:10]} – {r['end'][:10]}"
    sent = dict(r.get('sent') or {})
    for ch in channels:
        body = render_text(r['summary'], short=ch in ('discord', 'ntfy'))
        try:
            (send_fn or notify.send)(ch, title, body)
            sent[ch] = 'sent'
            notify.log_notification('weekly_report', ch, [], title, 'sent')
        except Exception as exc:
            sent[ch] = str(exc)
            notify.log_notification('weekly_report', ch, [], title, 'failed', str(exc))
    _update_sent(report_id, sent)
    return sent


def generate(trigger='manual', send_now=False, end=None, send_fn=None):
    r = build(end=end)
    report_id = save(r, trigger=trigger)
    sent = send(report_id, send_fn=send_fn) if send_now else {}
    return {'id': report_id, 'sent': sent}


def list_reports(limit=20):
    ensure_tables()
    with database.get_connection() as conn:
        return [dict(r, sent=json.loads(r['sent'] or '{}')) for r in conn.execute(
            'SELECT id, created_at, start, end, trigger, sent FROM weekly_reports ORDER BY id DESC LIMIT ?',
            (limit,))]


def get(report_id):
    ensure_tables()
    with database.get_connection() as conn:
        r = conn.execute('SELECT * FROM weekly_reports WHERE id = ?', (report_id,)).fetchone()
    if not r:
        return None
    r = dict(r)
    r['summary'] = json.loads(r['summary'] or '{}')
    r['sent'] = json.loads(r['sent'] or '{}')
    return r


def delete(report_id):
    ensure_tables()
    with database.get_connection() as conn:
        return conn.execute('DELETE FROM weekly_reports WHERE id = ?', (report_id,)).rowcount > 0


def install(scheduler, job):
    if not config.WEEKLY_REPORT_ENABLED:
        return
    day = config.WEEKLY_REPORT_DAY if config.WEEKLY_REPORT_DAY in DAYS else 'mon'
    try:
        h, m = (int(x) for x in config.WEEKLY_REPORT_TIME.split(':')[:2])
    except ValueError:
        h, m = 7, 0
    import official_time
    scheduler.add_job(job, 'cron', day_of_week=day, hour=h, minute=m, id='weekly_report', replace_existing=True,
                      timezone=official_time.schedule_zone())
    logger.info('Weekly report scheduled %s %02d:%02d %s', day, h, m, official_time.schedule_label())
