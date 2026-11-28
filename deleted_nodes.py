"""What we keep about a node an admin deleted (node page Delete button).

Deleting drops the node's history (links, link history, services, positions,
samples), but a short record stays here: its last name, the MAC addresses its
neighbours heard it on, and the facts that help recognise it if it comes back
or turns up as a MAC-only neighbour (mac_identity.py reads these MACs as
"previous names"). No time series is kept.
"""

import json
from datetime import datetime

import database

TS_FMT = '%Y-%m-%d %H:%M:%S'
NODE_FIELDS = ('ip', 'description', 'model', 'firmware_version', 'lat', 'lon', 'first_seen', 'last_seen',
               'rf_frequency', 'rf_channel', 'rf_chanbw', 'rf_ssid', 'rf_mode', 'is_supernode',
               'antenna_desc', 'antenna_azimuth', 'mesh_gateway')

_tables_ready = False


def ensure_tables():
    global _tables_ready
    if _tables_ready:
        return
    with database.get_connection() as conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS deleted_nodes (
            name TEXT PRIMARY KEY,
            macs TEXT,
            info TEXT,
            deleted_at TEXT NOT NULL,
            deleted_by TEXT)''')
    _tables_ready = True


def snapshot(conn, name):
    """The record for `name`, read before its rows are deleted."""
    node = conn.execute('SELECT * FROM nodes WHERE name = ?', (name,)).fetchone()
    node = dict(node) if node else {}
    macs = sorted({(r['mac_address'] or '').lower() for r in conn.execute(
        "SELECT mac_address FROM links WHERE target_node = ? AND mac_address IS NOT NULL AND mac_address != ''",
        (name,))})
    peers = sorted({r['peer'] for r in conn.execute(
        '''SELECT CASE WHEN source_node = ? THEN target_node ELSE source_node END AS peer, link_type
           FROM links WHERE source_node = ? OR target_node = ?''', (name, name, name))})
    link_types = sorted({r['link_type'] for r in conn.execute(
        'SELECT DISTINCT link_type FROM links WHERE source_node = ? OR target_node = ?', (name, name))
        if r['link_type']})
    site = conn.execute('SELECT site FROM infrastructure_nodes WHERE node_name = ?', (name,)).fetchone()
    tags = [r['tag'] for r in conn.execute('SELECT tag FROM node_tags WHERE node_name = ?', (name,))]
    services = [r['name'] for r in conn.execute('SELECT name FROM services WHERE node_name = ?', (name,))]
    info = {k: node.get(k) for k in NODE_FIELDS if node.get(k) not in (None, '')}
    info.update({'peers': peers, 'link_types': link_types, 'site': site['site'] if site else None,
                 'tags': tags, 'services': services})
    return macs, info


def record(conn, name, macs, info, by=None, now=None):
    ensure_tables()
    conn.execute('''INSERT INTO deleted_nodes (name, macs, info, deleted_at, deleted_by) VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(name) DO UPDATE SET macs = excluded.macs, info = excluded.info,
                        deleted_at = excluded.deleted_at, deleted_by = excluded.deleted_by''',
                 (name, json.dumps(macs), json.dumps(info), (now or datetime.now()).strftime(TS_FMT), by))


def _row(r):
    d = dict(r)
    d['macs'] = json.loads(d['macs'] or '[]')
    d['info'] = json.loads(d['info'] or '{}')
    return d


def get(name):
    ensure_tables()
    with database.get_connection() as conn:
        r = conn.execute('SELECT * FROM deleted_nodes WHERE name = ?', (name,)).fetchone()
    return _row(r) if r else None


def list_all():
    ensure_tables()
    with database.get_connection() as conn:
        return [_row(r) for r in conn.execute('SELECT * FROM deleted_nodes ORDER BY deleted_at DESC')]


def mac_names(conn):
    """[{name, mac, last_seen}] for mac_identity: one row per kept MAC."""
    ensure_tables()
    out = []
    for r in conn.execute('SELECT name, macs, info, deleted_at FROM deleted_nodes'):
        info = json.loads(r['info'] or '{}')
        for mac in json.loads(r['macs'] or '[]'):
            out.append({'name': r['name'], 'mac': mac, 'last_seen': info.get('last_seen') or r['deleted_at']})
    return out
