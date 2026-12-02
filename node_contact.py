"""When the monitor last heard from a node, by each route (node page).

- last seen: the node table's last successful scanner poll;
- last ping: the newest answer of any kind, a scanner poll or a neighbour's
  ping (`node_health_history.probe_via`), with which one it was;
- last SSH: the newest successful SSH read (`ssh_status.last_ok`), only for
  nodes read over SSH.

Each is flagged ``stale`` when older than STALE_SCANS scanner scans. SSH runs
on its own cycle (SSH_INTERVAL_MINUTES, longer than a scan), so it is stale
after STALE_SCANS SSH rounds instead.
"""
from datetime import datetime, timedelta

import config
import database
from tape import SCAN_GAP_SECONDS, TS_FMT

STALE_SCANS = 3


def _parse(ts):
    try:
        return datetime.strptime(str(ts)[:19].replace('T', ' '), TS_FMT)
    except (TypeError, ValueError):
        return None


def scan_cutoff(conn, now, n=STALE_SCANS):
    """Start of the nth newest scanner scan; a time before it is 'more than n
    scans ago'. Falls back to n poll intervals when there aren't n scans."""
    since = (now - timedelta(hours=3)).strftime(TS_FMT)
    rows = conn.execute('''SELECT DISTINCT timestamp FROM node_health_history
                           WHERE probe_via IS NULL AND timestamp >= ? ORDER BY timestamp''', (since,))
    starts, prev = [], None
    for (ts,) in rows:
        t = _parse(ts)
        if t is None:
            continue
        if prev is None or (t - prev).total_seconds() > SCAN_GAP_SECONDS:
            starts.append(t)
        prev = t
    if len(starts) >= n:
        return starts[-n]
    return now - timedelta(seconds=n * max(60, config.POLL_INTERVAL))


def contact(name, last_seen=None, now=None):
    now = now or datetime.now()
    with database.get_connection() as conn:
        cutoff = scan_cutoff(conn, now)
        ping = conn.execute('''SELECT timestamp, probe_via FROM node_health_history
                               WHERE node_name = ? AND reachable = 1
                               ORDER BY timestamp DESC LIMIT 1''', (name,)).fetchone()
        try:
            ssh = conn.execute('SELECT last_ok, last_try, error FROM ssh_status WHERE node_name = ?',
                               (name,)).fetchone()
        except Exception:
            ssh = None

    def stamp(ts, limit):
        t = _parse(ts)
        return {'at': ts[:19] if t else None, 'stale': bool(t is None or t < limit)}

    out = {'stale_scans': STALE_SCANS, 'cutoff': cutoff.strftime(TS_FMT),
           'last_seen': stamp(last_seen, cutoff) if last_seen else None}
    if ping:
        out['last_ping'] = dict(stamp(ping[0], cutoff), via=ping[1])
    else:
        out['last_ping'] = None
    if ssh:
        limit = now - timedelta(minutes=STALE_SCANS * config.SSH_INTERVAL_MINUTES + 5)
        out['last_ssh'] = dict(stamp(ssh[0], limit) if ssh[0] else {'at': None, 'stale': True},
                               last_try=ssh[1], error=ssh[2])
    else:
        out['last_ssh'] = None
    return out
