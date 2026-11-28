"""When did each Mesh Health finding start? (Status page times)

The health check is recomputed on every run, so a finding has no time of its
own. This remembers, per finding (category + the nodes it names), when it was
first seen and when it was last seen. A finding not seen for GAP_MINUTES
counts as new when it comes back. A background run every RUN_MINUTES keeps the
times right when nobody has the page open.

Only 24-hour runs record (the default window, and the one the background run
uses); other windows just read, so a 7-day look back cannot restart the times.
"""

import logging
from datetime import datetime, timedelta

import database

logger = logging.getLogger(__name__)

TS_FMT = '%Y-%m-%d %H:%M:%S'
GAP_MINUTES = 60
RUN_MINUTES = 15
KEEP_DAYS = 30

_tables_ready = False


def _ensure():
    global _tables_ready
    if _tables_ready:
        return
    with database.get_connection() as conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS health_finding_seen (
            key TEXT PRIMARY KEY,
            category TEXT,
            severity TEXT,
            first_seen TEXT NOT NULL,
            last_seen TEXT NOT NULL)''')
    _tables_ready = True


def key_of(finding):
    return f"{finding.get('category')}|{'|'.join(sorted(finding.get('nodes') or []))}"


def stamp(findings, record=True, now=None):
    """Add first_seen / last_seen to each finding (in place). record=False only
    reads what is stored."""
    _ensure()
    now = now or datetime.now()
    now_s = now.strftime(TS_FMT)
    gap_s = (now - timedelta(minutes=GAP_MINUTES)).strftime(TS_FMT)
    with database.get_connection() as conn:
        stored = {r['key']: dict(r) for r in conn.execute('SELECT * FROM health_finding_seen')}
        seen_now = {}
        for f in findings:
            k = key_of(f)
            row = stored.get(k)
            if record:
                if k not in seen_now:
                    first = row['first_seen'] if row and row['last_seen'] >= gap_s else now_s
                    seen_now[k] = first
                    conn.execute('''INSERT INTO health_finding_seen (key, category, severity, first_seen, last_seen)
                                    VALUES (?, ?, ?, ?, ?)
                                    ON CONFLICT(key) DO UPDATE SET severity = excluded.severity,
                                        first_seen = excluded.first_seen, last_seen = excluded.last_seen''',
                                 (k, f.get('category'), f.get('severity'), first, now_s))
                f['first_seen'], f['last_seen'] = seen_now[k], now_s
            elif row:
                f['first_seen'], f['last_seen'] = row['first_seen'], row['last_seen']
        if record:
            conn.execute('DELETE FROM health_finding_seen WHERE last_seen < ?',
                         ((now - timedelta(days=KEEP_DAYS)).strftime(TS_FMT),))
    return findings


def run():
    import mesh_diagnostics
    try:
        mesh_diagnostics.run_health_check(hours=24)
    except Exception as exc:
        logger.warning('Background health check failed: %s', exc)


def install(scheduler):
    scheduler.add_job(run, 'interval', minutes=RUN_MINUTES, id='health_finding_times', replace_existing=True,
                      next_run_time=datetime.now() + timedelta(minutes=3))
