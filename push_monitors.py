"""
Push (heartbeat) monitors (TODO #97, Status "Push Monitors"): for things the
monitor can't probe (a repeater controller, a battery / solar monitor, a backup
job, a Pi behind a node's NAT, anything off the mesh), the device or a script
calls a secret URL every N minutes and the monitor alarms when the calls stop.

  GET or POST /push/<token>[?status=up|down&msg=text&ping=ms]
      (outside /api: the token in the URL is the credential, like /ack links)
      status=down reports a failure the device saw itself: alarm at once.

Every minute `check()` raises `push_down` (warning, alarm 'missing') for an
enabled monitor whose last call (or its creation, or this app's start,
whichever is newest: calls made while the app was down are lost) is older than
its interval plus grace; a status=down call raises it at once (alarm 'down');
`push_restored` (info) on the next good call. Event node_name = the node the monitor is
attached to (maintenance windows and suppressions apply as for that node),
else empty; details start "Push monitor <name>: ". The monitor's owner
(callsign) gets them through user_alerts, besides the operator's rules.

Admins manage every monitor; a logged-in node owner manages monitors attached
to their own nodes. SQLite `push_monitors` (settings + state; `token` is the
secret) and `push_calls` (every call, kept HISTORY_RETENTION_HOURS; at most one
row per monitor per MIN_STORE_SECONDS so a runaway script can't fill the DB).
"""

import logging
import re
import secrets
from datetime import datetime, timedelta

import config
import database

logger = logging.getLogger(__name__)
TS_FMT = '%Y-%m-%d %H:%M:%S'
MIN_STORE_SECONDS = 10
MAX_INTERVAL = 7 * 24 * 60
MAX_GRACE = 24 * 60
MSG_MAX = 200
NAME_MAX = 80
BEATS = 50
EVENT_TYPES = ('push_down', 'push_restored')
_STARTED = datetime.now()

_tables_ready = False


def ensure_tables():
    global _tables_ready
    if _tables_ready:
        return
    with database.get_connection() as conn:
        conn.execute('''
            CREATE TABLE IF NOT EXISTS push_monitors (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                token TEXT NOT NULL UNIQUE,
                node_name TEXT,
                owner TEXT,
                interval_minutes INTEGER NOT NULL,
                grace_minutes INTEGER NOT NULL DEFAULT 5,
                enabled INTEGER NOT NULL DEFAULT 1,
                note TEXT,
                last_call DATETIME,
                last_status TEXT,
                last_msg TEXT,
                last_ping_ms REAL,
                calls INTEGER NOT NULL DEFAULT 0,
                alarm TEXT,
                since DATETIME,
                created_at DATETIME NOT NULL,
                created_by TEXT
            )
        ''')
        conn.execute('''
            CREATE TABLE IF NOT EXISTS push_calls (
                ts DATETIME NOT NULL,
                monitor_id INTEGER NOT NULL,
                ok INTEGER NOT NULL,
                msg TEXT,
                ping_ms REAL,
                client TEXT
            )
        ''')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_push_calls ON push_calls (monitor_id, ts)')
    _tables_ready = True


def _ts(dt):
    return dt.strftime(TS_FMT)


def _parse(ts):
    try:
        return datetime.strptime(str(ts)[:19], TS_FMT)
    except (TypeError, ValueError):
        return None


def _int(v, name, lo, hi):
    try:
        v = int(v)
    except (TypeError, ValueError):
        raise ValueError(f'{name} must be a whole number')
    if not lo <= v <= hi:
        raise ValueError(f'{name} must be {lo} to {hi}')
    return v


def _clean(data, partial=False):
    out = {}
    if 'name' in data or not partial:
        name = ' '.join(str(data.get('name') or '').split())[:NAME_MAX]
        if not name:
            raise ValueError('a name is required')
        out['name'] = name
    if 'interval_minutes' in data or not partial:
        out['interval_minutes'] = _int(data.get('interval_minutes', 5), 'interval (minutes)', 1, MAX_INTERVAL)
    if 'grace_minutes' in data or not partial:
        out['grace_minutes'] = _int(data.get('grace_minutes', 5), 'grace (minutes)', 0, MAX_GRACE)
    if 'node_name' in data:
        node = str(data.get('node_name') or '').strip().lower() or None
        if node and not database.get_node(node):
            raise ValueError(f'unknown node {node}')
        out['node_name'] = node
    if 'owner' in data:
        owner = str(data.get('owner') or '').strip().lower() or None
        if owner and not re.match(r'^[a-z0-9]{3,10}$', owner):
            raise ValueError('owner is a callsign')
        out['owner'] = owner
    if 'note' in data:
        out['note'] = str(data.get('note') or '').strip()[:500] or None
    if 'enabled' in data:
        out['enabled'] = 1 if data.get('enabled') else 0
    return out


def create(data, by=None, now=None):
    """Returns (monitor, error)."""
    ensure_tables()
    try:
        row = _clean(data or {})
    except ValueError as exc:
        return None, str(exc)
    if 'owner' not in row:
        import users
        row['owner'] = users.callsign_of(row.get('node_name')) or by
    now = now or datetime.now()
    with database.get_connection() as conn:
        cur = conn.execute('''INSERT INTO push_monitors (name, token, node_name, owner, interval_minutes, grace_minutes,
                                  enabled, note, created_at, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                           (row['name'], secrets.token_urlsafe(24), row.get('node_name'), row.get('owner'),
                            row['interval_minutes'], row['grace_minutes'], row.get('enabled', 1), row.get('note'),
                            _ts(now), by))
        mid = cur.lastrowid
    return get(mid), None


def get(mid):
    ensure_tables()
    with database.get_connection() as conn:
        r = conn.execute('SELECT * FROM push_monitors WHERE id = ?', (mid,)).fetchone()
    return dict(r) if r else None


def by_token(token):
    ensure_tables()
    if not token or len(token) > 100:
        return None
    with database.get_connection() as conn:
        r = conn.execute('SELECT * FROM push_monitors WHERE token = ?', (token,)).fetchone()
    return dict(r) if r else None


def update(mid, data, now=None):
    """Edit; {new_token: true} replaces the secret URL. Returns (monitor, error)."""
    ensure_tables()
    data = data or {}
    try:
        row = _clean(data, partial=True)
    except ValueError as exc:
        return None, str(exc)
    if data.get('new_token'):
        row['token'] = secrets.token_urlsafe(24)
    if not get(mid):
        return None, 'not found'
    if row:
        with database.get_connection() as conn:
            conn.execute(f"UPDATE push_monitors SET {', '.join(f'{k} = ?' for k in row)} WHERE id = ?",
                         list(row.values()) + [mid])
            if row.get('enabled') == 0:     # a paused monitor has no alarm; it starts afresh
                conn.execute('UPDATE push_monitors SET alarm = NULL, since = NULL WHERE id = ?', (mid,))
            if row.get('enabled') == 1:
                conn.execute('UPDATE push_monitors SET created_at = ? WHERE id = ? AND last_call IS NULL',
                             (_ts(now or datetime.now()), mid))
    return get(mid), None


def delete(mid):
    ensure_tables()
    with database.get_connection() as conn:
        n = conn.execute('DELETE FROM push_monitors WHERE id = ?', (mid,)).rowcount
        conn.execute('DELETE FROM push_calls WHERE monitor_id = ?', (mid,))
    return bool(n)


def _event(kind, m, text, sev):
    database.log_event(kind, m.get('node_name') or None, f"Push monitor {m['name']}: {text}", sev)
    return {'timestamp': _ts(datetime.now()), 'event_type': kind, 'node_name': m.get('node_name'),
            'details': f"Push monitor {m['name']}: {text}", 'severity': sev}


def record(token, status=None, msg=None, ping=None, client=None, now=None):
    """One call to /push/<token>. Returns (result, http_status)."""
    m = by_token(token)
    if not m:
        return {'ok': False, 'error': 'unknown push token'}, 404
    if not m['enabled']:
        return {'ok': False, 'error': 'monitor paused'}, 409
    now = now or datetime.now()
    ok = str(status or 'up').strip().lower() not in ('down', 'fail', 'failed', 'error', '0', 'false')
    msg = (str(msg).strip()[:MSG_MAX] or None) if msg else None
    try:
        ping = round(float(ping), 1) if ping not in (None, '') else None
    except (TypeError, ValueError):
        ping = None
    events = []
    alarm, since = m['alarm'], m['since']
    if ok and alarm:
        down_for = ''
        start = _parse(since)
        if start:
            down_for = f' after {max(1, int((now - start).total_seconds() // 60))} min'
        events.append(_event('push_restored', m, f'checking in again{down_for}' + (f' ({msg})' if msg else ''), 'info'))
        alarm, since = None, None
    elif not ok and alarm != 'down':
        events.append(_event('push_down', m, 'reports a failure' + (f': {msg}' if msg else ''), 'warning'))
        alarm, since = 'down', since or _ts(now)
    last = _parse(m['last_call'])
    store = (not last or (now - last).total_seconds() >= MIN_STORE_SECONDS or ok != (m['last_status'] == 'up')
             or events)
    with database.get_connection() as conn:
        conn.execute('''UPDATE push_monitors SET last_call = ?, last_status = ?, last_msg = ?, last_ping_ms = ?,
                            calls = calls + 1, alarm = ?, since = ? WHERE id = ?''',
                     (_ts(now), 'up' if ok else 'down', msg, ping, alarm, since, m['id']))
        if store:
            conn.execute('INSERT INTO push_calls (ts, monitor_id, ok, msg, ping_ms, client) VALUES (?, ?, ?, ?, ?, ?)',
                         (_ts(now), m['id'], 1 if ok else 0, msg, ping, (client or '')[:64] or None))
    return {'ok': True, 'monitor': m['name'], 'status': 'up' if ok else 'down', 'events': events}, 200


def overdue(m, now, started=None):
    """Minutes past due (> 0 = missing), judged from the newest of the last
    call, the monitor's creation and this app's start (pure)."""
    ref = max(x for x in (_parse(m.get('last_call')), _parse(m.get('created_at')), started or _STARTED) if x)
    limit = ref + timedelta(minutes=int(m['interval_minutes']) + int(m.get('grace_minutes') or 0))
    return (now - limit).total_seconds() / 60.0


def check(now=None, started=None):
    """Raise push_down for monitors that stopped calling. Returns events."""
    ensure_tables()
    now = now or datetime.now()
    events = []
    with database.get_connection() as conn:
        rows = [dict(r) for r in conn.execute('SELECT * FROM push_monitors WHERE enabled = 1 AND alarm IS NULL')]
        conn.execute('DELETE FROM push_calls WHERE ts < ?',
                     (_ts(now - timedelta(hours=config.HISTORY_RETENTION_HOURS)),))
    for m in rows:
        if overdue(m, now, started) <= 0:
            continue
        last = m.get('last_call')
        text = (f"no call for {int((now - _parse(last)).total_seconds() // 60)} min (expected every "
                f"{m['interval_minutes']} min)" if last else
                f"has never called (expected every {m['interval_minutes']} min)")
        events.append(_event('push_down', m, text, 'warning'))
        with database.get_connection() as conn:
            conn.execute("UPDATE push_monitors SET alarm = 'missing', since = ? WHERE id = ? AND alarm IS NULL",
                         (_ts(now), m['id']))
    return events


def state(m, now=None):
    if not m['enabled']:
        return 'paused'
    if m['alarm']:
        return m['alarm']
    if not m['last_call']:
        return 'waiting'
    return 'up' if m['last_status'] == 'up' else 'down'


def push_url(token, cfg=None):
    import notify
    cfg = cfg or notify.get_config()
    base = ((cfg.get('escalation') or {}).get('ack_base_url') or '').rstrip('/')
    if not base:
        import socket
        base = f'http://{socket.gethostname().lower()}:{config.PORT}'
    return f'{base}/push/{token}'


def report(can_see=None, now=None):
    """Every monitor with state and its last calls (oldest first). `can_see(m)`:
    whether the caller may see the secret URL (admin or owner)."""
    ensure_tables()
    now = now or datetime.now()
    with database.get_connection() as conn:
        rows = [dict(r) for r in conn.execute('SELECT * FROM push_monitors ORDER BY name COLLATE NOCASE')]
        beats = {}
        for r in conn.execute('''SELECT monitor_id, ts, ok, msg, ping_ms FROM (
                                     SELECT *, ROW_NUMBER() OVER (PARTITION BY monitor_id ORDER BY ts DESC) AS rn
                                     FROM push_calls) WHERE rn <= ? ORDER BY monitor_id, ts''', (BEATS,)):
            beats.setdefault(r['monitor_id'], []).append([r['ts'], r['ok'], r['ping_ms'], r['msg']])
        day = _ts(now - timedelta(hours=24))
        counts = {r['monitor_id']: (r['n'], r['oks']) for r in conn.execute(
            'SELECT monitor_id, COUNT(*) AS n, SUM(ok) AS oks FROM push_calls WHERE ts >= ? GROUP BY monitor_id', (day,))}
    cfg = None
    out = []
    for m in rows:
        token = m.pop('token')
        m['state'] = state(m, now)
        m['beats'] = beats.get(m['id'], [])
        n, oks = counts.get(m['id'], (0, 0))
        m['calls_24h'] = n
        m['down_calls_24h'] = n - (oks or 0)
        m['overdue_minutes'] = round(overdue(m, now), 1) if m['enabled'] else None
        m['can_edit'] = bool(can_see(m)) if can_see else True
        if m['can_edit']:
            if cfg is None:
                import notify
                cfg = notify.get_config()
            m['url'] = push_url(token, cfg)
        out.append(m)
    states = {}
    for m in out:
        states[m['state']] = states.get(m['state'], 0) + 1
    return {'monitors': out, 'counts': states, 'event_types': list(EVENT_TYPES)}


def owner_of(event, conn=None):
    """Callsign that owns the push monitor an event is about, or None."""
    m = re.match(r'^Push monitor (.+?): ', event.get('details') or '')
    if not m:
        return None
    ensure_tables()
    with database.get_connection() as c:
        r = c.execute('SELECT owner FROM push_monitors WHERE name = ? ORDER BY id LIMIT 1', (m.group(1),)).fetchone()
    return r[0] if r and r[0] else None


def install(scheduler, job):
    scheduler.add_job(job, 'interval', minutes=1, id='push_monitors', replace_existing=True,
                      next_run_time=datetime.now() + timedelta(minutes=2))
