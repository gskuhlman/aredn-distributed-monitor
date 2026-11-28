"""Who is a MAC-only neighbour? (mac-xxxxxxxxxxxx placeholder names)

A radio's LQM sometimes lists a neighbour by MAC with no hostname; the scanner
names it mac-<12 hex>. Everything the collector already knows about that MAC is
gathered here, nothing is fetched from the mesh:

  - which radios hear it (the links rows) -> shown as "mac-... [radio, radio]"
  - names the same MAC had before (a links row with a hostname, or a station
    dump that named the peer) -> "probably <name>"
  - radios that block it on purpose (LQM user blocks)
  - WiFi survey entries for it as a BSSID (SSID, channel, signal)
  - the last station dump (signal, chains, rates, connected time)
  - models of named radios whose MAC shares the first three octets

A MAC key ignores the first octet, as link_diagnostics._mac_key does: radios
derive locally administered addresses that differ only there.
"""

import json
import re
import sqlite3

import database


def is_mac_name(name):
    return bool(name) and str(name).startswith('mac-') and len(_hex(name)) == 12


def _hex(name):
    return re.sub('[^0-9a-f]', '', str(name)[4:].lower())


def mac_of(name):
    h = _hex(name)
    return ':'.join(h[i:i + 2] for i in range(0, 12, 2)) if len(h) == 12 else None


def _key(mac):
    parts = re.split('[:-]', (mac or '').lower())
    return ':'.join(parts[1:]) if len(parts) == 6 else None


def _rows(conn, sql, params=()):
    """Rows of an optional table (SSH, Prometheus and survey tables appear
    only once those features have run)."""
    try:
        return [dict(r) for r in conn.execute(sql, params)]
    except sqlite3.OperationalError:
        return []


def _previous_names(conn):
    """{mac key: [{name, reporter, last_seen, source}]} newest first, from named
    links rows and station dumps that named the peer."""
    out = {}
    for r in _rows(conn, '''SELECT target_node AS name, source_node AS reporter, mac_address AS mac,
                                   last_seen FROM links
                            WHERE mac_address IS NOT NULL AND target_node NOT LIKE 'mac-%' '''):
        out.setdefault(_key(r['mac']), []).append({**r, 'source': 'LQM'})
    for table, src in (('ssh_station_samples', 'station dump'), ('prom_station_samples', 'Prometheus')):
        for r in _rows(conn, f'''SELECT peer AS name, node_name AS reporter, mac, MAX(timestamp) AS last_seen
                                 FROM {table} WHERE peer IS NOT NULL AND peer != '' AND peer NOT LIKE 'mac-%'
                                 GROUP BY peer, node_name, mac'''):
            out.setdefault(_key(r['mac']), []).append({**r, 'source': src})
    try:
        import deleted_nodes
        for r in deleted_nodes.mac_names(conn):
            out.setdefault(_key(r['mac']), []).append({**r, 'reporter': None, 'source': 'deleted node'})
    except sqlite3.OperationalError:
        pass
    for key, items in out.items():
        best = {}
        for i in items:
            k = (i['name'], i['reporter'])
            if k not in best or (i['last_seen'] or '') > (best[k]['last_seen'] or ''):
                best[k] = i
        out[key] = sorted(best.values(), key=lambda i: i['last_seen'] or '', reverse=True)
    out.pop(None, None)
    return out


TUNNEL_TYPES = ('WIREGUARD', 'TUN', 'TUNNEL', 'VTUN', 'WG')


def _guesses(name, prev, peers, link_types):
    """Earlier names for this MAC, best first. Exact MAC before a match that
    differs only in the first octet; never one of its own neighbours. A tunnel
    "MAC" comes from the tunnel IP, which other hubs reuse, so for a tunnel-only
    neighbour only a name the same radio reported counts."""
    mac = mac_of(name)
    tunnel_only = bool(link_types) and all((t or '').upper() in TUNNEL_TYPES for t in link_types)
    out = [g for g in prev.get(_key(mac)) or []
           if g['name'] not in peers and g['name'] != name and (not tunnel_only or g['reporter'] in peers)]
    return sorted(out, key=lambda g: ((g.get('mac') or '').lower() != mac, -_ts_num(g['last_seen'])))


def _ts_num(ts):
    return int(re.sub('[^0-9]', '', ts or '') or 0)


def brief(names=None):
    """{mac-name: {'peers': [...], 'probably': name|None, 'label': 'mac-... [a, b]'}}
    for the given placeholder names (all of them when None). Peers are the
    radios that list it now, else ever."""
    with database.get_connection() as conn:
        rows = _rows(conn, '''SELECT source_node, target_node, status, link_type FROM links
                              WHERE source_node LIKE 'mac-%' OR target_node LIKE 'mac-%' ''')
        prev = _previous_names(conn)
    peers = {}
    for r in rows:
        for me, other in ((r['target_node'], r['source_node']), (r['source_node'], r['target_node'])):
            if is_mac_name(me) and not is_mac_name(other):
                p = peers.setdefault(me, {'now': set(), 'ever': set(), 'types': set()})
                p['ever'].add(other)
                p['types'].add(r['link_type'])
                if r['status'] != 'removed':
                    p['now'].add(other)
    wanted = set(peers) if names is None else {n for n in names if is_mac_name(n)}
    out = {}
    for name in wanted:
        p = peers.get(name) or {'now': set(), 'ever': set(), 'types': set()}
        listed = sorted(p['now'] or p['ever'])
        guesses = _guesses(name, prev, p['ever'], p['types'])
        probably = guesses[0]['name'] if guesses else None
        out[name] = {'peers': listed, 'probably': probably,
                     'label': name + (f" [{', '.join(listed)}]" if listed else '')}
    return out


def label(name, info=None):
    """'mac-... [a, b]' for a placeholder, the name itself otherwise."""
    if not is_mac_name(name):
        return name
    info = info if info is not None else brief([name]).get(name)
    return (info or {}).get('label') or name


def identify(name):
    """Everything known about one MAC-only neighbour, for its node page."""
    mac = mac_of(name)
    if not mac:
        return None
    key = _key(mac)
    first = int(mac[:2], 16)
    with database.get_connection() as conn:
        links = _rows(conn, '''SELECT source_node, target_node, link_type, status, first_seen, last_seen,
                                      quality, snr, signal, raw_tracker FROM links
                               WHERE source_node = ? OR target_node = ? ORDER BY last_seen DESC''', (name, name))
        prev_all = _previous_names(conn)
        blocked = [r['name'] for r in _rows(conn, "SELECT name, lqm_user_blocks FROM nodes WHERE lqm_user_blocks LIKE ?",
                                            (f'%{mac[3:]}%',))
                   if any(_key(m.strip()) == key for m in re.split('[,; ]+', r['lqm_user_blocks'] or ''))]
        survey = _rows(conn, '''SELECT node_name, MAX(taken_at) AS taken_at, ssid, channel, frequency, signal
                                FROM wifi_survey WHERE LOWER(bssid) LIKE ? GROUP BY node_name''', (f'%{mac[3:]}',))
        survey = [s for s in survey if s['taken_at']]
        station = _rows(conn, '''SELECT node_name, MAX(timestamp) AS timestamp, signal, chains, tx_rate, rx_rate,
                                        tx_width, connected_s, inactive_ms FROM ssh_station_samples
                                 WHERE LOWER(mac) LIKE ? GROUP BY node_name''', (f'%{mac[3:]}',))
        station = [s for s in station if s['timestamp']]
        prefix_models = {}
        for r in _rows(conn, '''SELECT n.name, n.model, l.mac_address FROM links l JOIN nodes n ON n.name = l.target_node
                                WHERE l.mac_address IS NOT NULL AND n.model IS NOT NULL AND n.model != '' '''):
            if (r['mac_address'] or '').lower()[:8] == mac[:8]:
                prefix_models.setdefault(r['model'], set()).add(r['name'])

    seen_by, ipv6 = [], None
    for l in links:
        try:
            raw = json.loads(l.pop('raw_tracker') or '{}')
        except ValueError:
            raw = {}
        ipv6 = ipv6 or raw.get('ipv6ll')
        peer = l['source_node'] if l['target_node'] == name else l['target_node']
        seen_by.append({**l, 'peer': peer, 'device': raw.get('device'), 'lq': raw.get('lq'),
                        'routable': raw.get('routable'), 'user_blocks': raw.get('user_blocks')})

    prev = _guesses(name, prev_all, {s['peer'] for s in seen_by}, {s['link_type'] for s in seen_by})
    probably = prev[0]['name'] if prev else None
    tunnel = bool(seen_by) and all((s['link_type'] or '').upper() in TUNNEL_TYPES for s in seen_by)
    hints = []
    if tunnel:
        hints.append('A tunnel peer: its "MAC" is made from the tunnel address, not a radio. '
                     'Ask the owner of ' + ', '.join(sorted({s['peer'] for s in seen_by})) + ' who is on that tunnel.')
    if probably:
        p = prev[0]
        if p['source'] == 'deleted node':
            hints.append(f"Same MAC belonged to {probably}, a node deleted here (last seen {p['last_seen']}): "
                         "probably that node back on the air, listed without its hostname.")
        else:
            hints.append(f"Same MAC was named {probably} (seen by {p['reporter']} via {p['source']}, "
                         f"last {p['last_seen']}): probably that node, now listed without its hostname.")
    if blocked:
        hints.append(f"Blocked on purpose in the LQM settings of {', '.join(blocked)}: "
                     "a blocked neighbour is never asked for its name, so it stays MAC-only.")
    if any(s.get('routable') is False for s in seen_by) and not blocked:
        hints.append('Not routable from the radios that hear it: no Babel route, so the collector '
                     'cannot reach it to read its name.')
    for s in survey:
        hints.append(f"WiFi survey from {s['node_name']} ({s['taken_at']}) saw it as SSID "
                     f"{s['ssid'] or '(hidden)'} on channel {s['channel']} at {s['signal']} dBm.")
    if prefix_models and not tunnel:
        hints.append('Named radios with the same MAC prefix ' + mac[:8] + ': '
                     + '; '.join(f"{m} ({', '.join(sorted(n)[:3])})" for m, n in sorted(prefix_models.items()))
                     + '. Same maker, often the same model.')
    if first & 2 and not tunnel:
        hints.append('Locally administered MAC (second bit of the first octet set): the radio made it up '
                     'for a virtual interface, so the label on the device will differ in the first octet.')
    if not hints:
        hints.append('Nothing else on record. Check the listed radio\'s WiFi station list or LQM page, '
                     'or run a WiFi survey from it.')

    return {
        'name': name, 'mac': mac, 'ipv6ll': ipv6, 'locally_administered': bool(first & 2),
        'peers': sorted({s['peer'] for s in seen_by if s['status'] != 'removed'} or {s['peer'] for s in seen_by}),
        'probably': probably, 'previous_names': prev[:10], 'blocked_by': blocked,
        'seen_by': seen_by, 'survey': survey, 'station': station,
        'prefix_models': {m: sorted(n) for m, n in prefix_models.items()},
        'hints': hints,
    }
