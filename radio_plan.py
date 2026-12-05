"""Pending radio work that ticks itself off (TODO #145).

The "Pending radio work" list in TODO.md as tracked items in `radio_plan_items`:
each names a node, what should change and the target. `check()` runs after
every committed scan (and when the list is read) and compares the target with
what the node itself reports (nodes table): an item whose node now matches is
marked done (`radio_plan_done` event, info). Items the scanner can't see
(TX power, a talk with the owner) are kind `manual` and are ticked by hand.
Shown on the /selftest page and as the self-test check `plan.pending`.

Kinds and targets:
    channel     "5915/20"   centre MHz / width MHz (rf_frequency, rf_chanbw)
    azimuth     "43"        degrees, within AZIMUTH_TOL (antenna_azimuth)
    height      "plausible" or metres: set, 1..MAX_HEIGHT_M (antenna_height)
    longitude   "west"/"east" sign of lon (west = negative)
    off         radio off (rf_status off) or the node gone
    manual      ticked by hand
Never changes a node.
"""
import logging
from datetime import datetime

import database

logger = logging.getLogger(__name__)
TS_FMT = '%Y-%m-%d %H:%M:%S'
KINDS = ('channel', 'azimuth', 'height', 'longitude', 'off', 'manual')
AZIMUTH_TOL = 5.0
MAX_HEIGHT_M = 300.0
_tables_ready = False

# Seeded once (setting radio_plan_seeded) from TODO.md "Pending radio work",
# 2026-12-05. Channel moves belong in a planner rollout (rollout.py), which
# already tracks them step by step, so none are seeded here.
SEED = (
    ('ka0ies-square-one', 'azimuth', '43', 'Azimuth was set to 135°, but Collins is at 43° from it.'),
    ('ka0ies-square-one', 'height', 'plausible', 'Antenna height reads 2,357,498 m (mistyped).'),
    ('kj0dx-qth-ub', 'azimuth', '257', '15° dish with no azimuth set: 257° points at w0gq-col-rkt-e.'),
    ('n9pno-dstar', 'longitude', 'west', 'Longitude 90.62 should be -90.62.'),
    ('w0gq-col-sq-2bldg112', 'off', 'off', 'Turn off until its far end exists.'),
    ('w0gq-col-sq-2hiwt', 'off', 'off', 'Turn off until its far end exists.'),
    ('kf9mt-home-litebeam', 'manual', 'lower TX power',
     'Near-far at Collins: lower its TX power (never Collins\'s). Check with the Power Advisor.'),
    ('kf9mt-home-litebeam', 'manual', 're-save location',
     'Its LQM places it at Collins (16 m to rkt-s): re-save its location so LQM distance is right.'),
    ('w0gq-mmc-rkt-o13', 'manual', 'check channel and SSID', 'Omni hearing nothing: check channel and SSID.'),
    ('w0gq-eoc-rkt-o13', 'manual', 'check channel and SSID', 'Omni hearing nothing: check channel and SSID.'),
)


def ensure_tables():
    global _tables_ready
    if _tables_ready:
        return
    with database.get_connection() as conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS radio_plan_items (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            node_name TEXT NOT NULL, kind TEXT NOT NULL, target TEXT, note TEXT,
                            status TEXT NOT NULL DEFAULT 'open', created_at TEXT, done_at TEXT,
                            observed TEXT, done_by TEXT)''')
        conn.commit()
    _tables_ready = True


def seed():
    """Insert SEED once per database."""
    ensure_tables()
    if database.get_setting('radio_plan_seeded'):
        return 0
    now = datetime.now().strftime(TS_FMT)
    with database.get_connection() as conn:
        for node, kind, target, note in SEED:
            conn.execute('INSERT INTO radio_plan_items (node_name, kind, target, note, created_at) VALUES (?, ?, ?, ?, ?)',
                         (node, kind, target, note, now))
        conn.commit()
    database.set_setting('radio_plan_seeded', now)
    return len(SEED)


def _num(v):
    try:
        return None if v is None or v == '' else float(v)
    except (TypeError, ValueError):
        return None


def evaluate(item, node):
    """(matches, observed text) for one item against the node's stored record.
    matches is None for manual items or when the node is unknown."""
    kind, target = item['kind'], (item.get('target') or '').strip()
    if kind == 'manual':
        return None, 'checked by hand'
    if not node:
        return (True, 'node no longer known') if kind == 'off' else (None, 'node not found')
    if kind == 'off':
        off = (node.get('rf_status') or '').lower() == 'off' or not node.get('is_active')
        return off, 'radio off' if (node.get('rf_status') or '').lower() == 'off' else (
            'node inactive' if not node.get('is_active') else f"radio on at {node.get('rf_frequency')} MHz")
    if kind == 'channel':
        try:
            freq, width = (float(x) for x in target.split('/'))
        except ValueError:
            return None, f'target {target!r} is not "MHz/width"'
        f, w = _num(node.get('rf_frequency')), _num(node.get('rf_chanbw'))
        return (f == freq and w == width), f"{f:g}/{w:g}" if f is not None and w is not None else 'channel not reported'
    if kind == 'azimuth':
        az, want = _num(node.get('antenna_azimuth')), _num(target)
        if az is None:
            return False, 'azimuth not set'
        off = abs((az - want + 180) % 360 - 180)
        return off <= AZIMUTH_TOL, f'{az:g}°'
    if kind == 'height':
        h = _num(node.get('antenna_height'))
        if h is None:
            return False, 'height not set'
        if target and target != 'plausible':
            want = _num(target)
            return want is not None and abs(h - want) <= 2, f'{h:,.0f} m'
        return 1 <= h <= MAX_HEIGHT_M, f'{h:,.0f} m'
    if kind == 'longitude':
        lon = _num(node.get('lon'))
        if lon is None:
            return False, 'location not set'
        return (lon < 0) == (target != 'east'), f'{lon:.3f}'
    return None, f'unknown kind {kind}'


def items(status=None, node=None):
    ensure_tables()
    sql, args = 'SELECT * FROM radio_plan_items WHERE 1=1', []
    if status:
        sql += ' AND status = ?'
        args.append(status)
    if node:
        sql += ' AND node_name = ?'
        args.append(node)
    with database.get_connection() as conn:
        rows = [dict(r) for r in conn.execute(sql + ' ORDER BY status = "open" DESC, node_name, id', args)]
    for r in rows:
        if r['status'] == 'open':
            r['matches'], r['now'] = evaluate(r, database.get_node(r['node_name']))
    return rows


def check(now=None):
    """Mark open items whose node now matches as done; returns them."""
    ensure_tables()
    now_s = (now or datetime.now()).strftime(TS_FMT)
    done = []
    for r in items('open'):
        if r.get('matches'):
            with database.get_connection() as conn:
                conn.execute("UPDATE radio_plan_items SET status = 'done', done_at = ?, observed = ?, done_by = 'scan' "
                             "WHERE id = ? AND status = 'open'", (now_s, r['now'], r['id']))
                conn.commit()
            database.log_event('radio_plan_done', r['node_name'],
                               f"Pending radio work done: {r['kind']} {r['target']} (now {r['now']}). {r.get('note') or ''}".strip(),
                               'info')
            done.append(r)
    return done


def add(node, kind, target=None, note=None):
    if kind not in KINDS:
        raise ValueError(f'kind must be one of {", ".join(KINDS)}')
    if not node:
        raise ValueError('node is required')
    ensure_tables()
    with database.get_connection() as conn:
        cur = conn.execute('INSERT INTO radio_plan_items (node_name, kind, target, note, created_at) VALUES (?, ?, ?, ?, ?)',
                           (node.lower(), kind, target, note, datetime.now().strftime(TS_FMT)))
        conn.commit()
        return cur.lastrowid


def set_status(item_id, status, by='user'):
    if status not in ('open', 'done', 'dropped'):
        raise ValueError('status must be open, done or dropped')
    ensure_tables()
    with database.get_connection() as conn:
        n = conn.execute('UPDATE radio_plan_items SET status = ?, done_at = ?, done_by = ? WHERE id = ?',
                         (status, None if status == 'open' else datetime.now().strftime(TS_FMT),
                          None if status == 'open' else by, item_id)).rowcount
        conn.commit()
    return n


def delete(item_id):
    ensure_tables()
    with database.get_connection() as conn:
        n = conn.execute('DELETE FROM radio_plan_items WHERE id = ?', (item_id,)).rowcount
        conn.commit()
    return n


def after_scan():
    """Post-scan task: seed once, tick off what now matches (events are logged
    by check(); nothing to emit)."""
    seed()
    check()
    return []
