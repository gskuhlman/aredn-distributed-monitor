"""
Node inventory: the club's equipment spreadsheet ("EIEDN Node Inventory -
Production", exported as CSV) shown on each node's page: owner, device and
antenna serial numbers, model, antenna, location, height, channel, mesh and
LAN addresses and notes.

The sheet is the source of truth: each import replaces every stored row.
Rows without a Node Name (blank spacer rows, free-text notes) are skipped.
A sheet row belongs to a monitor node with the same name, or else to the
node whose polled IP is the row's mesh or LAN address (the sheet's names can
differ from the hostnames, e.g. W0GQ-COL-RKT-S120-E is w0gq-col-rkt-e).

Serial numbers and purchasers' names are private: the API returns them only
to a logged-in user (app.py). The data lives in the local SQLite table
`node_inventory`, never in the repository, and is never replicated.

Import: POST /api/node-inventory/import (admin, CSV upload), or
    python node_inventory.py import <file.csv>
"""

import csv
import io
import sys
from datetime import datetime

import database

TS_FMT = '%Y-%m-%d %H:%M:%S'
EMPTY = {'', 'na', 'n/a', 'none', '-'}

# Sheet heading (lower case, spaces collapsed) -> column.
HEADINGS = {
    'ownership': 'ownership',
    'device serial #': 'device_serial',
    'brand / model': 'model',
    'antenna / dish': 'antenna',
    'antenna serial #': 'antenna_serial',
    'node name': 'node_name',
    'location': 'location',
    'height': 'height',
    'channel': 'channel',
    'mesh bandwidth': 'mesh_bandwidth',
    'mesh address': 'mesh_address',
    'lan address': 'lan_address',
    'lan hosts': 'lan_hosts',
    'notes': 'notes',
}
FIELDS = [c for c in HEADINGS.values() if c != 'node_name']

_tables_ready = False


def ensure_tables():
    global _tables_ready
    if _tables_ready:
        return
    with database.get_connection() as conn:
        conn.execute('''
            CREATE TABLE IF NOT EXISTS node_inventory (
                node_name TEXT PRIMARY KEY,
                ownership TEXT,
                device_serial TEXT,
                model TEXT,
                antenna TEXT,
                antenna_serial TEXT,
                location TEXT,
                height TEXT,
                channel TEXT,
                mesh_bandwidth TEXT,
                mesh_address TEXT,
                lan_address TEXT,
                lan_hosts TEXT,
                notes TEXT,
                source TEXT,
                imported_at DATETIME NOT NULL
            )
        ''')
    _tables_ready = True


def _clean(value):
    text = ' '.join(str(value or '').split())
    return None if text.lower() in EMPTY else text


def parse_csv(text):
    """Returns (rows, error). Each row is a dict keyed by column, node_name lower case."""
    text = text.lstrip('﻿')
    reader = csv.reader(io.StringIO(text))
    header = next(reader, None)
    if not header:
        return [], 'The file is empty'
    cols = [HEADINGS.get(' '.join(h.split()).lower()) for h in header]
    if 'node_name' not in cols:
        return [], 'No "Node Name" column in the first row'
    rows, seen = [], set()
    for raw in reader:
        row = {c: _clean(v) for c, v in zip(cols, raw) if c}
        name = (row.get('node_name') or '').lower()
        if not name or name in seen:
            continue
        seen.add(name)
        row['node_name'] = name
        rows.append(row)
    if not rows:
        return [], 'No rows with a Node Name'
    return rows, None


def import_rows(rows, source=None, now=None):
    """Replace the stored inventory with these rows; returns summary()."""
    ensure_tables()
    stamp = (now or datetime.now()).strftime(TS_FMT)
    cols = ['node_name'] + FIELDS + ['source', 'imported_at']
    with database.get_connection() as conn:
        conn.execute('DELETE FROM node_inventory')
        conn.executemany(
            f'INSERT INTO node_inventory ({", ".join(cols)}) VALUES ({", ".join("?" * len(cols))})',
            [[r.get('node_name')] + [r.get(f) for f in FIELDS] + [source, stamp] for r in rows])
    return summary()


def import_csv(text, source=None, now=None):
    """Returns (summary, error)."""
    rows, error = parse_csv(text)
    if error:
        return None, error
    return import_rows(rows, source=source, now=now), None


def _match(row, names, by_ip):
    """The monitor node this sheet row describes, or None."""
    if row['node_name'] in names:
        return row['node_name']
    for addr in (row['mesh_address'], row['lan_address']):
        if addr and addr in by_ip:
            return by_ip[addr]
    return None


def _monitor_nodes(conn):
    names, by_ip = set(), {}
    for name, ip in conn.execute('SELECT name, ip FROM nodes'):
        names.add(name)
        if ip:
            by_ip.setdefault(ip, name)
    return names, by_ip


def _all_rows(conn):
    conn.row_factory = None
    cur = conn.execute('SELECT * FROM node_inventory ORDER BY node_name')
    keys = [d[0] for d in cur.description]
    return [dict(zip(keys, r)) for r in cur.fetchall()]


def summary():
    """Every stored row with the monitor node it matched, and counts."""
    ensure_tables()
    with database.get_connection() as conn:
        rows = _all_rows(conn)
        names, by_ip = _monitor_nodes(conn)
    for r in rows:
        r['monitor_node'] = _match(r, names, by_ip)
    return {
        'rows': rows,
        'count': len(rows),
        'matched': sum(1 for r in rows if r['monitor_node']),
        'unmatched': [r['node_name'] for r in rows if not r['monitor_node']],
        'imported_at': rows[0]['imported_at'] if rows else None,
        'source': rows[0]['source'] if rows else None,
    }


def for_node(name):
    """The sheet row for this monitor node (by name, else by its IP), or None."""
    ensure_tables()
    name = (name or '').lower()
    with database.get_connection() as conn:
        rows = _all_rows(conn)
        if not rows:
            return None
        exact = next((r for r in rows if r['node_name'] == name), None)
        if exact:
            return exact
        ip_row = conn.execute('SELECT ip FROM nodes WHERE name = ?', (name,)).fetchone()
        names, _ = _monitor_nodes(conn)
    ip = ip_row[0] if ip_row else None
    if not ip:
        return None
    for r in rows:
        # A row whose own name is a monitor node belongs to that node, not this one.
        if r['node_name'] not in names and ip in (r['mesh_address'], r['lan_address']):
            return r
    return None


def main(argv):
    if len(argv) != 3 or argv[1] != 'import':
        print('usage: python node_inventory.py import <file.csv>')
        return 2
    with open(argv[2], encoding='utf-8-sig', errors='replace') as fh:
        result, error = import_csv(fh.read(), source=argv[2].rsplit('/', 1)[-1])
    if error:
        print(error)
        return 1
    print(f"Imported {result['count']} rows, {result['matched']} matched to monitor nodes.")
    if result['unmatched']:
        print('Not matched (no monitor node by name or IP): ' + ', '.join(result['unmatched']))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
