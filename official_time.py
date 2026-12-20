"""Official network time zone.

The club's official time is the time zone set on one node, OFFICIAL_TIME_NODE
(W0GQ-COL-AC3; UTC since 2026-12-20). The monitor runs in that zone: every
time it stores, shows and schedules (the weekly report, overnight iPerf ...)
is official time, and node clocks are judged against it (node_clock.py).

  zone      the zone in force: the reference node's newest reading (its SSH
            `uci` snapshot, else its status-page clock in node_clock), else
            the last one learned (settings `official_time_zone`), else
            OFFICIAL_TIME_ZONE_DEFAULT. `activate()` sets it as the process
            time zone (TZ + tzset) before the scheduler is built.
  history   `convert_history()` (startup, before init_db) rewrites stored
            times once when the zone changes: settings `stored_time_zone`
            names the zone the stored times are in (America/Chicago before
            2026-12-20). The database is copied first (BACKUP_NAME next to
            it). Dates (daily rollups) stay as they are; times inside report
            text and JSON stay as written.
  schedule  the night / morning cron jobs keep their times in
            SCHEDULE_TIME_ZONE (Central): `schedule_zone()` is passed to their
            triggers, so they stay at the club's quiet local hours.
  learn     after each node-clock check `learn()` stores the reference node's
            zone; a change is logged as an event and takes effect at the next
            restart (redeploy), which converts the history again.

The browser keeps official time too (static/js/official-time.js).
"""

import logging
import os
import re
import sqlite3
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import config

logger = logging.getLogger(__name__)

SETTING = 'official_time_zone'
STORED_SETTING = 'stored_time_zone'
PROGRESS_SETTING = 'time_zone_conversion'
LEGACY_ZONE = 'America/Chicago'      # stored times before the official zone existed
BACKUP_NAME = 'aredn_monitor.before-{zone}.db'

# Status-page abbreviations and POSIX TZ strings (uci `timezone`) -> IANA.
ABBRS = {'utc': 'UTC', 'gmt': 'UTC', 'z': 'UTC', 'cst': 'America/Chicago', 'cdt': 'America/Chicago',
         'central': 'America/Chicago', 'est': 'America/New_York', 'edt': 'America/New_York',
         'mst': 'America/Denver', 'mdt': 'America/Denver', 'pst': 'America/Los_Angeles',
         'pdt': 'America/Los_Angeles'}
POSIX = (('UTC0', 'UTC'), ('GMT0', 'UTC'), ('UTC', 'UTC'), ('GMT', 'UTC'), ('CST6CDT', 'America/Chicago'),
         ('EST5EDT', 'America/New_York'), ('MST7MDT', 'America/Denver'), ('MST7', 'America/Phoenix'),
         ('PST8PDT', 'America/Los_Angeles'))
# IANA -> (name shown on the pages, (standard, daylight) abbreviations).
NAMES = {'UTC': ('UTC', ('UTC', 'UTC')), 'America/Chicago': ('Central', ('CST', 'CDT')),
         'America/New_York': ('Eastern', ('EST', 'EDT')), 'America/Denver': ('Mountain', ('MST', 'MDT')),
         'America/Phoenix': ('Mountain', ('MST', 'MST')), 'America/Los_Angeles': ('Pacific', ('PST', 'PDT'))}
UTC_ALIASES = {'etc/utc', 'etc/gmt', 'etc/zulu', 'utc', 'gmt', 'zulu', 'universal', 'etc/universal'}

_active = None


def normalize(value):
    """An IANA zone name from a status-page label, uci zonename / POSIX string or IANA name, or None."""
    text = (value or '').strip()
    if not text:
        return None
    if text.lower() in UTC_ALIASES:
        return 'UTC'
    if text.lower() in ABBRS:
        return ABBRS[text.lower()]
    if '/' in text:
        try:
            ZoneInfo(text)
            return text
        except (KeyError, ValueError):
            return None
    for prefix, zone in POSIX:
        if text.upper() == prefix or text.upper().startswith(prefix) and prefix not in ('UTC', 'GMT'):
            return zone
    return None


def _uci_zone(text):
    z = re.search(r"system\.@system\[0\]\.zonename='([^']*)'", text or '')
    t = re.search(r"system\.@system\[0\]\.timezone='([^']*)'", text or '')
    return normalize(z.group(1) if z else '') or normalize(t.group(1) if t else '')


def from_node(conn, node=None):
    """The reference node's zone from what the monitor last read of it, or None."""
    node = (node or config.OFFICIAL_TIME_NODE).lower()
    try:
        snap = conn.execute("SELECT timestamp, text FROM ssh_snapshots WHERE node_name = ? AND kind = 'uci' "
                            "ORDER BY timestamp DESC LIMIT 1", (node,)).fetchone()
    except sqlite3.Error:
        snap = None
    try:
        clock = conn.execute('SELECT checked_at, zone FROM node_clock WHERE node_name = ?', (node,)).fetchone()
    except sqlite3.Error:
        clock = None
    snap_zone = _uci_zone(snap[1]) if snap else None
    clock_zone = normalize(clock[1]) if clock and clock[1] else None
    if snap_zone and clock_zone and clock[0] and snap[0] and clock[0] > snap[0]:
        return clock_zone            # the status page was read after the snapshot
    return snap_zone or clock_zone


def _setting(conn, key):
    try:
        row = conn.execute('SELECT value FROM settings WHERE key = ?', (key,)).fetchone()
    except sqlite3.Error:
        return None
    return row[0] if row else None


def _set(conn, key, value):
    conn.execute('INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)', (key, value))


def resolve(path=None):
    """The official zone for the database at `path` (default the live one)."""
    path = path or config.DATABASE_PATH
    zone = None
    if os.path.exists(path):
        try:
            conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True, timeout=10)
            try:
                zone = from_node(conn) or normalize(_setting(conn, SETTING))
            finally:
                conn.close()
        except sqlite3.Error as exc:
            logger.warning('official time: cannot read %s: %s', path, exc)
    return zone or normalize(config.OFFICIAL_TIME_ZONE_DEFAULT) or 'UTC'


def apply(zone):
    """Make `zone` this process's local time zone."""
    global _active
    os.environ['TZ'] = zone
    if hasattr(time, 'tzset'):
        time.tzset()
    _active = zone


def activate(path=None):
    """Resolve and apply the official zone (app start, before the scheduler exists).
    OFFICIAL_TIME_ACTIVATE=0 (the tests) keeps the process's own zone."""
    if not config.OFFICIAL_TIME_ACTIVATE:
        return zone()
    zone_ = resolve(path)
    apply(zone_)
    logger.info('Official time zone: %s (from %s)', zone_, config.OFFICIAL_TIME_NODE)
    return zone_


def _system_zone():
    """The machine's zone from /etc/localtime (read each time: no cache)."""
    try:
        real = os.path.realpath('/etc/localtime')
        if 'zoneinfo/' in real:
            return normalize(real.split('zoneinfo/', 1)[1])
        with open('/etc/timezone') as fh:
            return normalize(fh.read().strip())
    except OSError:
        return None


def zone():
    """The zone in force: the applied one, else the process's own local zone."""
    if _active:
        return _active
    found = normalize(os.environ.get('TZ'))
    if not found and not os.environ.get('TZ'):
        found = _system_zone()
    return found or normalize(config.OFFICIAL_TIME_ZONE_DEFAULT) or 'UTC'


def name(z=None):
    z = z or zone()
    return NAMES.get(z, (z, None))[0]


def abbrs(z=None):
    """(standard, daylight) abbreviations of the zone."""
    z = z or zone()
    if z in NAMES:
        return NAMES[z][1]
    tz = ZoneInfo(z)
    jan, jul = datetime(2026, 1, 15, tzinfo=tz).tzname(), datetime(2026, 7, 15, tzinfo=tz).tzname()
    return (jan, jul)


def describe(z=None):
    """'UTC' or 'Central (America/Chicago)': the zone as fix texts name it."""
    z = z or zone()
    n = name(z)
    return z if n == z else f'{n} ({z})'


def short(z=None):
    """'UTC' / 'Central': the zone in running text ("2 h ahead of UTC")."""
    return name(z)


def schedule_zone():
    """ZoneInfo the night/morning cron jobs are set in (SCHEDULE_TIME_ZONE,
    else the official zone)."""
    return ZoneInfo(normalize(config.SCHEDULE_TIME_ZONE) or zone())


def schedule_label():
    """'Central' / 'UTC': the zone named next to a job's time."""
    return name(normalize(config.SCHEDULE_TIME_ZONE) or zone())


def to_schedule(naive):
    """A naive official-time datetime as an aware one in the schedule zone."""
    return naive.replace(tzinfo=ZoneInfo(zone())).astimezone(schedule_zone())


def from_schedule(aware):
    """Back to naive official time."""
    return aware.astimezone(ZoneInfo(zone())).replace(tzinfo=None)


def matches(value, z=None):
    """True when a node's zone label / uci value is the official zone."""
    return normalize(value) == (z or zone())


def learn(conn, log_event=None):
    """After a node-clock check: store the reference node's zone. Returns the
    new zone when it differs from the one in force (needs a restart), else None."""
    found = from_node(conn)
    if not found:
        return None
    if _setting(conn, SETTING) != found:
        _set(conn, SETTING, found)
    if found != zone():
        msg = (f"The official time zone on {config.OFFICIAL_TIME_NODE.upper()} is now {found} "
               f"(the monitor runs on {zone()}): restart the monitor (redeploy) to switch; "
               "stored times are converted at the restart.")
        logger.warning(msg)
        if log_event:
            log_event(msg)
        return found
    return None


# ---- history conversion -----------------------------------------------------

STAMP = re.compile(r'^(\d{4})-(\d\d)-(\d\d)([ T])(\d\d)(?::(\d\d)(?::(\d\d)(\.\d+)?)?)?(Z|[+-]\d\d:?\d\d)?$')
GLOB = "[12][0-9][0-9][0-9]-[01][0-9]-[0-3][0-9][ T][0-2][0-9]*"
# Columns already in UTC (or not times at all) are never converted.
SKIP = {('weather_observations', 'ts_utc')}
# Times written in the sending node's own zone: converted only for nodes whose
# clock was not already on the target zone.
NODE_ZONED = {('syslog_messages', 'received_at'): "source = 'ssh'",
              ('syslog_messages', 'node_time'): "source IN ('ssh', 'udp')"}


def converter(src, dst):
    """f(text) -> the same instant written in `dst` (same shape), or the text unchanged."""
    src_tz, dst_tz = ZoneInfo(src), ZoneInfo(dst)

    def conv(value):
        if not isinstance(value, str):
            return value
        m = STAMP.match(value)
        if not m:
            return value
        y, mo, d, sep, hh, mi, ss, frac, off = m.groups()
        try:
            naive = datetime(int(y), int(mo), int(d), int(hh), int(mi or 0), int(ss or 0))
        except ValueError:
            return value
        if off:
            o = off.replace(':', '') if off != 'Z' else '+0000'
            sign = 1 if o[0] == '+' else -1
            secs = sign * (int(o[1:3]) * 3600 + int(o[3:5]) * 60)
            aware = naive.replace(tzinfo=timezone.utc).timestamp() - secs
            out = datetime.fromtimestamp(aware, dst_tz)
        else:
            out = naive.replace(tzinfo=src_tz).astimezone(dst_tz)
        text = out.strftime('%Y-%m-%d') + sep + out.strftime('%H')
        if mi is not None:
            text += out.strftime(':%M')
        if ss is not None:
            text += out.strftime(':%S')
        if frac:
            text += frac
        if off:
            z = out.strftime('%z')
            text += ('Z' if off == 'Z' and z == '+0000' else
                     (z[:3] + ':' + z[3:] if ':' in off else z))
        return text
    return conv


def _time_columns(conn):
    """[(table, column, unique)] holding timestamp text."""
    out = []
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                                         "AND name NOT LIKE 'sqlite_%'")]
    for t in tables:
        unique = set()
        for idx in conn.execute(f'PRAGMA index_list("{t}")').fetchall():
            if idx[2]:
                unique.update(c[2] for c in conn.execute(f'PRAGMA index_info("{idx[1]}")'))
        cols = conn.execute(f'PRAGMA table_info("{t}")').fetchall()
        pk = [c[1] for c in cols if c[5]]
        if len(pk) > 1 or (pk and not any(c[1] == pk[0] and (c[2] or '').upper() == 'INTEGER' for c in cols)):
            unique.update(pk)
        for c in cols:
            if (t, c[1]) in SKIP:
                continue
            hit = conn.execute(f'SELECT 1 FROM "{t}" WHERE typeof("{c[1]}") = \'text\' AND "{c[1]}" GLOB ? '
                               'LIMIT 1', (GLOB,)).fetchone()
            if hit:
                out.append((t, c[1], c[1] in unique))
    return out


def _node_zone_nodes(conn, dst):
    """Nodes whose clock is on `dst` (their own-zone times need no conversion)."""
    try:
        return [r[0] for r in conn.execute('SELECT node_name, zone FROM node_clock') if normalize(r[1]) == dst]
    except sqlite3.Error:
        return []


def convert_history(path=None, backup=True):
    """Convert stored times to the zone in force. Returns a summary dict."""
    path = path or config.DATABASE_PATH
    dst = zone()
    if not os.path.exists(path):
        return {'converted': False, 'reason': 'no database'}
    conn = sqlite3.connect(path, timeout=60)
    try:
        has_settings = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'settings'").fetchone()
        if not has_settings:
            return {'converted': False, 'reason': 'new database'}
        src = normalize(_setting(conn, STORED_SETTING)) or LEGACY_ZONE
        if src == dst:
            return {'converted': False, 'reason': f'already {dst}', 'zone': dst}
        progress = _setting(conn, PROGRESS_SETTING) or ''
        job, _, done_s = progress.partition('|')
        done = set(done_s.split(',')) if job == f'{src}>{dst}' and done_s else set()
        if backup and not done:
            target = os.path.join(os.path.dirname(os.path.abspath(path)),
                                  BACKUP_NAME.format(zone=dst.replace('/', '-')))
            logger.info('Official time: copying the database to %s before converting %s -> %s', target, src, dst)
            if os.path.exists(target):
                os.remove(target)
            out = sqlite3.connect(target)
            conn.backup(out)
            out.close()
        conv = converter(src, dst)
        conn.create_function('tz_conv', 1, conv, deterministic=True)
        own_zone_nodes = _node_zone_nodes(conn, dst)
        started, rows = time.monotonic(), 0
        for table, col, unique in _time_columns(conn):
            key = f'{table}.{col}'
            if key in done:
                continue
            where = f'typeof("{col}") = \'text\' AND "{col}" GLOB ?'
            params = [GLOB]
            extra = NODE_ZONED.get((table, col))
            if extra and own_zone_nodes:
                marks = ','.join('?' * len(own_zone_nodes))
                where += f' AND NOT ({extra} AND node_name IN ({marks}))'
                params += own_zone_nodes
            with conn:
                if unique:
                    # Two passes so a shifted value never meets one not yet shifted.
                    n = conn.execute(f'UPDATE "{table}" SET "{col}" = char(1) || tz_conv("{col}") WHERE {where}',
                                     params).rowcount
                    conn.execute(f'UPDATE "{table}" SET "{col}" = substr("{col}", 2) '
                                 f'WHERE substr("{col}", 1, 1) = char(1)')
                else:
                    n = conn.execute(f'UPDATE "{table}" SET "{col}" = tz_conv("{col}") WHERE {where}',
                                     params).rowcount
                done.add(key)
                _set(conn, PROGRESS_SETTING, f'{src}>{dst}|' + ','.join(sorted(done)))
            rows += n
        with conn:
            _set(conn, STORED_SETTING, dst)
            _set(conn, SETTING, dst)
            conn.execute('DELETE FROM settings WHERE key = ?', (PROGRESS_SETTING,))
        took = time.monotonic() - started
        logger.info('Official time: converted %d stored times in %d columns from %s to %s in %.0f s',
                    rows, len(done), src, dst, took)
        return {'converted': True, 'from': src, 'to': dst, 'rows': rows, 'columns': len(done), 'seconds': took}
    finally:
        conn.close()


def record_stored_zone(path=None):
    """A new database: its times are in the zone in force."""
    path = path or config.DATABASE_PATH
    conn = sqlite3.connect(path, timeout=60)
    try:
        with conn:
            if not _setting(conn, STORED_SETTING):
                _set(conn, STORED_SETTING, zone())
    finally:
        conn.close()
