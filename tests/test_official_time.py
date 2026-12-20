"""Official network time zone (official_time.py): zone from W0GQ-COL-AC3,
labels, node clocks judged against it, stored history converted once."""

import os
import sqlite3
import time

import pytest

import config
import database
import local_time
import node_clock
import official_time


@pytest.fixture
def zone_reset():
    old_tz, old_active = os.environ.get('TZ'), official_time._active
    yield
    if old_tz is None:
        os.environ.pop('TZ', None)
    else:
        os.environ['TZ'] = old_tz
    time.tzset()
    official_time._active = old_active


def test_normalize():
    n = official_time.normalize
    assert n('utc') == n('UTC0') == n('Etc/UTC') == n('GMT') == 'UTC'
    assert n('cst') == n('CDT') == n('CST6CDT,M3.2.0,M11.1.0') == n('America/Chicago') == 'America/Chicago'
    assert n('time') is None and n('') is None and n('Not/AZone') is None


def test_converter_shapes():
    c = official_time.converter('America/Chicago', 'UTC')
    assert c('2026-12-20 07:00:00') == '2026-12-20 13:00:00'          # CST = UTC-6
    assert c('2026-07-01 07:00:00') == '2026-07-01 12:00:00'          # CDT = UTC-5
    assert c('2026-12-31 20:30') == '2027-01-01 02:30'                # next day, minutes only
    assert c('2026-12-20 05') == '2026-12-20 11'                      # hourly key
    assert c('2026-12-20T07:00:00.123456') == '2026-12-20T13:00:00.123456'
    assert c('2026-08-20T16:31:26.288-05:00') == '2026-08-20T21:31:26.288+00:00'
    for keep in ('2026-12-20', 'radio_plan', None, 5, '07:00'):
        assert c(keep) == keep


def test_resolve_from_reference_node(mesh, zone_reset):
    path = config.DATABASE_PATH
    with database.get_connection() as conn:
        conn.execute('CREATE TABLE IF NOT EXISTS ssh_snapshots (node_name TEXT, timestamp TEXT, kind TEXT, text TEXT)')
        conn.execute("INSERT INTO ssh_snapshots VALUES ('w0gq-col-ac3', '2026-12-19 10:00:00', 'uci', "
                     "\"system.@system[0].hostname='W0GQ-COL-AC3'\nsystem.@system[0].timezone='UTC'\")")
    assert official_time.resolve(path) == 'UTC'
    node_clock.ensure_tables()
    with database.get_connection() as conn:   # a newer status-page reading wins
        conn.execute("INSERT INTO node_clock VALUES ('w0gq-col-ac3', '2026-12-20 10:00:00', '4:00 am', 'cst', "
                     "'ntp', 0, 1, 'status', NULL)")
    assert official_time.resolve(path) == 'America/Chicago'


def test_labels_and_node_clock_on_utc(zone_reset):
    official_time.apply('UTC')
    assert local_time.label() == 'UTC' and local_time.abbr() == 'UTC'
    assert local_time.template_globals()['tz_zone'] == 'UTC'
    assert node_clock.from_uci("system.@system[0].timezone='UTC'")['central'] is True
    assert node_clock.from_uci("system.@system[0].timezone='CST6CDT,M3.2.0,M11.1.0'")['central'] is False
    assert node_clock.judge({'zone': 'utc', 'offset_minutes': None}) is True
    row = {'central': 0, 'offset_minutes': -360, 'zone': 'cst', 'node_time': '7:00 am', 'source': 'ntp',
           'checked_at': time.strftime('%Y-%m-%d %H:%M:%S')}
    text = node_clock.describe(row)
    assert 'UTC, the official network time' in text and 'behind UTC (looks like Central time)' in text
    assert node_clock.problem(row)['kind'] == 'zone'


def test_learn_logs_change(mesh, zone_reset):
    official_time.apply('UTC')
    node_clock.ensure_tables()
    logged = []
    with database.get_connection() as conn:
        conn.execute("INSERT INTO node_clock VALUES ('w0gq-col-ac3', '2026-12-20 10:00:00', '1:00 pm', 'utc', "
                     "'ntp', 0, 1, 'status', NULL)")
        assert official_time.learn(conn, logged.append) is None and not logged
        conn.execute("UPDATE node_clock SET zone = 'cst'")
        assert official_time.learn(conn, logged.append) == 'America/Chicago'
        assert 'restart the monitor' in logged[0]
        assert conn.execute("SELECT value FROM settings WHERE key = 'official_time_zone'").fetchone()[0] == \
            'America/Chicago'


def test_convert_history(tmp_path, zone_reset):
    path = str(tmp_path / 'conv.db')
    conn = sqlite3.connect(path)
    conn.executescript('''
        CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE events (id INTEGER PRIMARY KEY, timestamp DATETIME, details TEXT);
        CREATE TABLE link_history_hourly (hour DATETIME, source TEXT, PRIMARY KEY (hour, source));
        CREATE TABLE weather_observations (ts_utc TEXT, ts_local TEXT);
        CREATE TABLE service_check_daily (day TEXT, n INTEGER);
        CREATE TABLE node_clock (node_name TEXT, zone TEXT);
        CREATE TABLE syslog_messages (id INTEGER PRIMARY KEY, received_at DATETIME, node_time DATETIME,
                                      node_name TEXT, source TEXT);
    ''')
    conn.executemany('INSERT INTO events (timestamp, details) VALUES (?, ?)',
                     [('2026-12-20 07:00:00', 'at 07:00'), ('2026-07-04 12:00:00', None)])
    # Hours six apart: converting one onto the other must not break the key.
    conn.executemany('INSERT INTO link_history_hourly VALUES (?, ?)',
                     [('2026-12-20 01:00:00', 'a'), ('2026-12-20 07:00:00', 'a')])
    conn.execute("INSERT INTO weather_observations VALUES ('2026-12-20 13:00:00', '2026-12-20 07:00:00')")
    conn.execute("INSERT INTO service_check_daily VALUES ('2026-12-19', 3)")
    conn.executemany('INSERT INTO node_clock VALUES (?, ?)', [('utc-node', 'utc'), ('cst-node', 'cst')])
    conn.executemany('INSERT INTO syslog_messages (received_at, node_time, node_name, source) VALUES (?, ?, ?, ?)',
                     [('2026-12-20 13:00:00', '2026-12-20 13:00:00', 'utc-node', 'ssh'),
                      ('2026-12-20 07:00:00', '2026-12-20 07:00:00', 'cst-node', 'ssh'),
                      ('2026-12-20 07:00:00', '2026-12-20 07:00:00', 'utc-node', 'commdeck')])
    conn.commit()
    conn.close()

    official_time.apply('UTC')
    out = official_time.convert_history(path, backup=True)
    assert out['converted'] and out['from'] == 'America/Chicago' and out['to'] == 'UTC'
    assert os.path.exists(tmp_path / 'aredn_monitor.before-UTC.db')
    conn = sqlite3.connect(path)
    q = lambda sql: conn.execute(sql).fetchall()
    assert q('SELECT timestamp, details FROM events ORDER BY id') == [
        ('2026-12-20 13:00:00', 'at 07:00'), ('2026-07-04 17:00:00', None)]
    assert q('SELECT hour FROM link_history_hourly ORDER BY hour') == [('2026-12-20 07:00:00',), ('2026-12-20 13:00:00',)]
    assert q('SELECT * FROM weather_observations') == [('2026-12-20 13:00:00', '2026-12-20 13:00:00')]
    assert q('SELECT day FROM service_check_daily') == [('2026-12-19',)]
    assert q('SELECT received_at, node_time FROM syslog_messages ORDER BY id') == [
        ('2026-12-20 13:00:00', '2026-12-20 13:00:00'),     # UTC node's own log: already UTC
        ('2026-12-20 13:00:00', '2026-12-20 13:00:00'),     # Central node: converted
        ('2026-12-20 13:00:00', '2026-12-20 13:00:00')]     # CommDeck receive time was ours: converted
    settings = dict(q('SELECT key, value FROM settings'))
    assert settings['stored_time_zone'] == 'UTC' and 'time_zone_conversion' not in settings
    conn.close()
    assert official_time.convert_history(path)['converted'] is False     # once only


def test_night_jobs_stay_on_central_hours(zone_reset, monkeypatch):
    """Official time is UTC, but the night/morning jobs keep Central wall-clock times."""
    from datetime import datetime
    import capacity
    import db_care
    import selftest_history
    import weekly_report
    import wifi_survey
    official_time.apply('UTC')
    monkeypatch.setattr(config, 'SCHEDULE_TIME_ZONE', 'America/Chicago')
    monkeypatch.setattr(config, 'IPERF_SCHEDULE_START', '02:00')
    monkeypatch.setattr(config, 'IPERF_SCHEDULE_END', '04:30')
    # 02:30 Central = 08:30 UTC in winter, 07:30 UTC in summer: stop at 04:30 Central.
    assert capacity.window_end(datetime(2026, 12, 20, 8, 30)) == datetime(2026, 12, 20, 10, 30)
    assert capacity.window_end(datetime(2026, 7, 1, 7, 30)) == datetime(2026, 7, 1, 9, 30)

    class Sched:
        def __init__(self):
            self.jobs = {}

        def add_job(self, fn, trigger, **kw):
            self.jobs[kw['id']] = kw

    s = Sched()
    for k, v in {'IPERF_SCHEDULE_ENABLED': True, 'RF_STATS_ENABLED': True, 'WEEKLY_REPORT_ENABLED': True,
                 'BACKUP_ENABLED': True, 'SELFTEST_NIGHTLY_ENABLED': True}.items():
        monkeypatch.setattr(config, k, v)
    capacity.install(s, lambda: None)
    weekly_report.install(s, lambda: None)
    db_care.install(s)
    selftest_history.install(s)
    wifi_survey.install(s)
    for job in ('iperf_schedule', 'weekly_report', 'db_backup', 'selftest_nightly', 'wifi_survey'):
        assert str(s.jobs[job]['timezone']) == 'America/Chicago', job
