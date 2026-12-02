"""
Reachability tape per node (TODO #76): one slot per poll interval over the
window (heard / degraded / missed / none), from the scanner's own polls in
node_health_history, for the Nodes list, node page and wall display.

`report(hours, scope...)`: per node a slot string (`h` heard, `d` degraded =
answered bare sysinfo or slowly, `m` missed, `-` no poll; a slot shows its
worst poll), heard %, last poll, and the callsign group (name up to the first
'-'); groups with their own counts; headline "N of M on the air" (nodes whose
latest poll answered, of the nodes polled in the window). Nodes with only
explained failures (unreachable.py: placeholder, excluded, behind a
supernode...) are listed with `explained`. Nodes tagged permanent in scope
are always listed, even with no poll in the window: the scan stops polling a
node it can no longer find, so their slots with no poll while the scanner ran
show `o` (off the mesh) and `permanent` is set. `scan_state` per node, from
the last two complete scans (polls grouped by gaps of SCAN_GAP_SECONDS; a scan
still being written is skipped): `up` heard on the last scan, `missed` not
heard on the last but heard on the one before, `down` not heard on either.
Not being polled at all counts as not heard. Read-only.
"""

from datetime import datetime, timedelta

import config
import database
import reports

TS_FMT = '%Y-%m-%d %H:%M:%S'
RANK = {'-': 0, 'o': 0, 'h': 1, 'd': 2, 'm': 3}
MAX_SLOTS = 288
SCAN_GAP_SECONDS = 60       # polls further apart than this belong to different scans
SCAN_SETTLE_SECONDS = 30    # a scan whose last poll is newer than this may still be running


def last_scans(rows, now):
    """The last two complete scans as [(start, end, {node: heard})], newest
    first, from (node, timestamp, reachable, degraded) rows sorted by time."""
    scans, cur, prev = [], None, None
    for node, ts, ok, _deg in rows:
        t = datetime.strptime(ts[:19], TS_FMT)
        if cur is None or (t - prev).total_seconds() > SCAN_GAP_SECONDS:
            cur = [ts[:19], ts[:19], {}]
            scans.append(cur)
        cur[1] = ts[:19]
        cur[2][node] = cur[2].get(node, False) or bool(ok)
        prev = t
    if scans and (now - datetime.strptime(scans[-1][1], TS_FMT)).total_seconds() < SCAN_SETTLE_SECONDS:
        scans.pop()
    return [tuple(x) for x in scans[-2:][::-1]]


def scan_state(name, scans):
    """up / missed / down from the last two scans (see last_scans), or None."""
    if not scans:
        return None
    heard = [sc[2].get(name, False) for sc in scans]
    if heard[0]:
        return 'up'
    return 'missed' if len(heard) > 1 and heard[1] else 'down'


def slot_minutes(hours):
    """Slot length: the scan interval, but no more than MAX_SLOTS slots."""
    poll = max(1, round(config.POLL_INTERVAL / 60))
    return max(poll, -(-hours * 60 // MAX_SLOTS))


def callsign(name):
    head = (name or '').split('-')[0].upper()
    return head if head and head[0].isalpha() and any(c.isdigit() for c in head) else 'OTHER'


def build(rows, start, slots, minutes):
    """{node: {'tape', 'heard', 'degraded', 'missed', 'last', 'last_ok'}} from
    (node, timestamp, reachable, degraded) rows, oldest first."""
    t0 = datetime.strptime(start, TS_FMT)
    out = {}
    for node, ts, ok, deg in rows:
        d = out.setdefault(node, {'tape': ['-'] * slots, 'heard': 0, 'degraded': 0, 'missed': 0,
                                  'last': None, 'last_ok': None})
        i = int((datetime.strptime(ts[:19], TS_FMT) - t0).total_seconds() // (minutes * 60))
        state = 'm' if not ok else 'd' if deg else 'h'
        d['missed' if state == 'm' else 'degraded' if state == 'd' else 'heard'] += 1
        if 0 <= i < slots and RANK[state] > RANK[d['tape'][i]]:
            d['tape'][i] = state
        d['last'], d['last_ok'] = ts, bool(ok)
    for d in out.values():
        d['tape'] = ''.join(d['tape'])
        polls = d['heard'] + d['degraded'] + d['missed']
        d['polls'] = polls
        d['heard_pct'] = round(100 * (d['heard'] + d['degraded']) / polls, 1) if polls else None
    return out


def permanent_in_scope(allowed):
    with database.get_connection() as conn:
        names = {r[0].lower() for r in conn.execute("SELECT node_name FROM node_tags WHERE tag = 'permanent'")}
    return names if allowed is None else names & set(allowed)


def last_poll(name):
    with database.get_connection() as conn:
        r = conn.execute('SELECT MAX(timestamp) FROM node_health_history WHERE node_name = ? AND probe_via IS NULL',
                         (name,)).fetchone()
        if r and r[0]:
            return r[0]
        r = conn.execute('SELECT last_seen FROM nodes WHERE name = ?', (name,)).fetchone()
    return r[0] if r else None


def report(hours=24, scope='all', link_type='all', search='', node=None, now=None, hide_quiet=False):
    hours = max(1, min(int(hours or 24), 24 * 31))
    now = now or datetime.now()
    minutes = slot_minutes(hours)
    slots = -(-hours * 60 // minutes)
    start_dt = now - timedelta(minutes=minutes * slots)
    start = start_dt.strftime(TS_FMT)
    with database.get_connection() as conn:
        allowed = {node} if node else reports.resolve_scope(conn, scope, link_type, search)
        rows = conn.execute('''SELECT node_name, timestamp, reachable, degraded FROM node_health_history
                               WHERE timestamp >= ? AND probe_via IS NULL ORDER BY timestamp''', (start,)).fetchall()
        meta = {r['name']: dict(r) for r in conn.execute('SELECT name, is_active, description FROM nodes')}
    ran = set()                                    # slots in which the scanner polled anything
    t0 = start_dt.replace(microsecond=0)
    for r in rows:
        ran.add(int((datetime.strptime(r[1][:19], TS_FMT) - t0).total_seconds() // (minutes * 60)))
    scans = last_scans([tuple(r) for r in rows], now)
    rows = [tuple(r) for r in rows if allowed is None or r[0] in allowed]
    tapes = build(rows, start, slots, minutes)
    permanent = set() if node else permanent_in_scope(allowed)
    for name in permanent:
        d = tapes.get(name)
        if d is None:
            last = last_poll(name)
            d = tapes[name] = {'tape': '-' * slots, 'heard': 0, 'degraded': 0, 'missed': 0, 'polls': 0,
                               'heard_pct': None, 'last': last, 'last_ok': False}
        d['tape'] = ''.join('o' if c == '-' and i in ran else c for i, c in enumerate(d['tape']))
        d['permanent'] = True
    explained = {}
    try:
        import unreachable
        for name, r in unreachable.classify(start, now.strftime(TS_FMT), sorted(tapes)).items():
            if r.get('explained'):
                explained[name] = r.get('cause_label') or r.get('cause')
    except Exception:
        pass
    infra = database.get_infrastructure_nodes()
    quiet = database.quiet_node_names() if hide_quiet and not node else set()
    try:
        import node_contact
        contact = node_contact.contacts(tapes.keys(), now)
    except Exception:
        contact = {}
    nodes, groups = [], {}
    for name, d in tapes.items():
        if name.startswith('mac-') or name in quiet:
            continue
        item = dict(d, name=name, callsign=callsign(name), is_infrastructure=name in infra,
                    site=infra.get(name), explained=explained.get(name), scan_state=scan_state(name, scans),
                    contact=contact.get(name))
        nodes.append(item)
        g = groups.setdefault(item['callsign'], {'callsign': item['callsign'], 'nodes': 0, 'on_air': 0})
        g['nodes'] += 1
        g['on_air'] += 1 if d['last_ok'] else 0
    nodes.sort(key=lambda n: (n['callsign'] == 'OTHER', n['callsign'], n['name']))
    on_air = sum(1 for n in nodes if n['last_ok'])
    return {'generated_at': now.strftime(TS_FMT), 'start': start, 'end': now.strftime(TS_FMT), 'hours': hours,
            'slot_minutes': minutes, 'slots': slots, 'nodes': nodes,
            'groups': sorted(groups.values(), key=lambda g: (g['callsign'] == 'OTHER', g['callsign'])),
            'quiet_hidden': sum(1 for n in tapes if n in quiet),
            'last_scans': [{'start': sc[0], 'end': sc[1]} for sc in scans],
            'off_mesh': sum(1 for n in nodes if n.get('permanent') and 'o' in n['tape']),
            'headline': {'on_air': on_air, 'polled': len(nodes),
                         'text': f'{on_air} of {len(nodes)} on the air'}}
