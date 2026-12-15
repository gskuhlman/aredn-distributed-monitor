"""
Database module for AREDN Network Monitor
SQLite database setup and CRUD operations
"""

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from contextlib import contextmanager
import config


def local_timestamp():
    """Return current local timestamp as string"""
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _parse_local_timestamp(timestamp):
    """Parse timestamps written by this application."""
    try:
        return datetime.strptime(timestamp, '%Y-%m-%d %H:%M:%S')
    except (TypeError, ValueError):
        return None


def _utc_to_local(value):
    """'YYYY-MM-DD HH:MM:SS' in UTC -> the same instant in local time, or None."""
    try:
        dt = datetime.strptime(str(value)[:19], '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None
    return dt.astimezone().strftime('%Y-%m-%d %H:%M:%S')


def get_db_path():
    return config.DATABASE_PATH


# LQM tracker fields promoted to link_history columns (column, tracker key) so
# link diagnostics outlive the short raw_tracker retention.
LQM_TRACKER_KEYS = (
    ('signal', 'signal'),
    ('lq', 'lq'),
    ('tx_quality', 'tx_quality'),
    ('ping_quality', 'ping_quality'),
    ('tx_packets', 'tx_packets'),
    ('tx_fail', 'tx_fail'),
    ('tx_retries', 'tx_retries'),
    ('tx_bitrate', 'tx_bitrate'),
    ('rx_bitrate', 'rx_bitrate'),
    ('txcost', 'txcost'),
    ('rxcost', 'rxcost'),
    ('routable', 'routable'),
    ('lqm_rtt', 'rtt'),
)
LQM_HISTORY_COLUMNS = (
    ('signal', 'REAL'), ('lq', 'REAL'), ('tx_quality', 'REAL'), ('ping_quality', 'REAL'),
    ('tx_packets', 'INTEGER'), ('tx_fail', 'INTEGER'), ('tx_retries', 'INTEGER'),
    ('tx_bitrate', 'REAL'), ('rx_bitrate', 'REAL'), ('txcost', 'INTEGER'),
    ('rxcost', 'INTEGER'), ('routable', 'INTEGER'), ('lqm_rtt', 'REAL'),
)


@contextmanager
def get_connection():
    """Context manager for database connections"""
    conn = sqlite3.connect(get_db_path())
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    """Initialize database tables"""
    with get_connection() as conn:
        cursor = conn.cursor()

        # Nodes table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS nodes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                ip TEXT,
                description TEXT,
                model TEXT,
                firmware_version TEXT,
                lat REAL,
                lon REAL,
                rf_frequency TEXT,
                rf_channel TEXT,
                first_seen DATETIME,
                last_seen DATETIME,
                is_active BOOLEAN DEFAULT 1,
                is_supernode BOOLEAN DEFAULT 0
            )
        ''')

        # Add rf_frequency column if it doesn't exist (migration)
        try:
            cursor.execute('ALTER TABLE nodes ADD COLUMN rf_frequency TEXT')
        except sqlite3.OperationalError:
            pass  # Column already exists
        try:
            cursor.execute('ALTER TABLE nodes ADD COLUMN rf_channel TEXT')
        except sqlite3.OperationalError:
            pass  # Column already exists
        try:
            cursor.execute('ALTER TABLE nodes ADD COLUMN is_supernode BOOLEAN DEFAULT 0')
        except sqlite3.OperationalError:
            pass  # Column already exists

        # Links table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS links (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_node TEXT NOT NULL,
                target_node TEXT NOT NULL,
                link_type TEXT NOT NULL,
                quality INTEGER DEFAULT 0,
                snr INTEGER,
                distance INTEGER,
                first_seen DATETIME DEFAULT (datetime('now', 'localtime')),
                last_seen DATETIME DEFAULT (datetime('now', 'localtime')),
                stable_since DATETIME DEFAULT (datetime('now', 'localtime')),
                drop_count INTEGER DEFAULT 0,
                status TEXT DEFAULT 'good',
                UNIQUE(source_node, target_node)
            )
        ''')

        # Services table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS services (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                node_name TEXT NOT NULL,
                name TEXT NOT NULL,
                protocol TEXT,
                link TEXT,
                ip TEXT,
                UNIQUE(node_name, name, ip)
            )
        ''')

        # Settings table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS selected_nodes (
                node_name TEXT PRIMARY KEY,
                selected_at DATETIME DEFAULT (datetime('now', 'localtime'))
            )
        ''')

        # Infrastructure nodes: towers/high sites the operator marks so filters
        # and diagnostics can treat them differently (e.g. never recommend
        # lowering their power). site is the location code from the node name.
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS infrastructure_nodes (
                node_name TEXT PRIMARY KEY,
                site TEXT,
                marked_at DATETIME DEFAULT (datetime('now', 'localtime'))
            )
        ''')

        # --- change log (TODO #1) ---------------------------------------
        # Operator/auto record of channel, power, antenna and firmware changes,
        # so a before/after comparison can show whether a change helped.
        # source 'auto' rows are imported from events (event_id is unique).
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS change_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp DATETIME NOT NULL,
                node_name TEXT NOT NULL,
                peer_node TEXT,
                category TEXT NOT NULL DEFAULT 'other',
                description TEXT,
                source TEXT NOT NULL DEFAULT 'manual',
                author TEXT,
                event_id INTEGER UNIQUE,
                created_at DATETIME DEFAULT (datetime('now', 'localtime'))
            )
        ''')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_change_log_node ON change_log(node_name, timestamp)')
        # Where an entry came from (user, syslog, scan, other) and, for syslog
        # imports, the syslog row hash ('syslog:<hash>') so they import once.
        for column in ('origin', 'ref'):
            try:
                cursor.execute(f'ALTER TABLE change_log ADD COLUMN {column} TEXT')
            except sqlite3.OperationalError:
                pass  # Column already exists
        cursor.execute("UPDATE change_log SET origin = CASE WHEN event_id IS NULL THEN 'user' ELSE 'scan' END "
                       "WHERE origin IS NULL")
        cursor.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_change_log_ref ON change_log(ref)')
        # --- end change log ----------------------------------------------

        # Scan boundaries: operator-chosen nodes that limit BFS discovery so a
        # local event isn't polluted by remote meshes. mode is 'exclude' (never
        # poll this node, so nothing beyond it is reached through it) or 'stop'
        # (poll it, but don't traverse past it -- like a supernode).
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS scan_boundaries (
                node_name TEXT PRIMARY KEY,
                mode TEXT NOT NULL DEFAULT 'exclude',
                created_at DATETIME DEFAULT (datetime('now', 'localtime'))
            )
        ''')

        # Infrastructure tags (permanent / event); independent of each other
        # and of selected_nodes. Local config, not replicated.
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS node_tags (
                node_name TEXT NOT NULL,
                tag TEXT NOT NULL,
                tagged_at DATETIME DEFAULT (datetime('now', 'localtime')),
                PRIMARY KEY (node_name, tag)
            )
        ''')

        # Saved graph layout (node positions from the vis.js network map)
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS node_positions (
                node_name TEXT PRIMARY KEY,
                x REAL NOT NULL,
                y REAL NOT NULL,
                updated_at DATETIME DEFAULT (datetime('now', 'localtime'))
            )
        ''')

        # Events table for logging
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp DATETIME DEFAULT (datetime('now', 'localtime')),
                event_type TEXT NOT NULL,
                node_name TEXT,
                details TEXT,
                severity TEXT DEFAULT 'info'
            )
        ''')

        # Link history table for RF statistics over time
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS link_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp DATETIME NOT NULL,
                source_node TEXT NOT NULL,
                target_node TEXT NOT NULL,
                link_type TEXT NOT NULL,
                quality INTEGER,
                snr INTEGER,
                ping_min REAL,
                ping_avg REAL,
                ping_max REAL,
                ping_loss REAL,
                throughput_tx REAL,
                throughput_rx REAL
            )
        ''')

        # Create indexes for performance
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_links_source ON links(source_node)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_links_target ON links(target_node)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_services_node ON services(node_name)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_events_timestamp ON events(timestamp DESC)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_link_history_link ON link_history(source_node, target_node, timestamp DESC)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_link_history_timestamp ON link_history(timestamp DESC)')

        for column, definition in (
            ('mac_address', 'TEXT'),
            ('canonical_ip', 'TEXT'),
            ('identity_status', 'TEXT'),
            ('routability_status', 'TEXT'),
            ('lqm_status_message', 'TEXT'),
            ('signal', 'TEXT'),
            ('noise', 'TEXT'),
            ('tx_rate', 'TEXT'),
            ('rx_rate', 'TEXT'),
            ('rev_snr', 'TEXT'),
            ('blocked', 'INTEGER'),
            ('blocked_reason', 'TEXT'),
            ('lqm_pending', 'TEXT'),
            ('raw_tracker', 'TEXT')
        ):
            try:
                cursor.execute(f'ALTER TABLE links ADD COLUMN {column} {definition}')
            except sqlite3.OperationalError:
                pass  # Column already exists

        # link_history additive columns (one snapshot row per scan/probe sample)
        for column, definition in (
            ('jitter', 'REAL'),
            ('rev_snr', 'REAL'),
            ('blocked', 'INTEGER'),
            ('blocked_reason', 'TEXT'),
            ('raw_tracker', 'TEXT'),
            ("sample_type", "TEXT DEFAULT 'scan'")
        ) + LQM_HISTORY_COLUMNS:
            try:
                cursor.execute(f'ALTER TABLE link_history ADD COLUMN {column} {definition}')
            except sqlite3.OperationalError:
                pass  # Column already exists

        # Promote LQM fields out of raw_tracker for rows recorded before these
        # columns existed (raw_tracker itself is only kept a short while).
        cursor.execute(f'''
            UPDATE link_history SET {", ".join(
                f"{col} = json_extract(raw_tracker, '$.{key}')" for col, key in LQM_TRACKER_KEYS)}
            WHERE raw_tracker IS NOT NULL AND tx_packets IS NULL AND json_valid(raw_tracker)
        ''')

        # nodes additive health columns (latest snapshot; time series in node_health_history)
        for column, definition in (
            ('uptime', 'TEXT'),
            ('uptime_seconds', 'INTEGER'),
            ('load1', 'REAL'),
            ('load5', 'REAL'),
            ('load15', 'REAL'),
            ('mem_free', 'INTEGER'),
            ('mem_total', 'INTEGER'),
            ('channel_busy', 'REAL'),
            ('scan_depth', 'INTEGER')
        ) + RADIO_CONFIG_COLUMNS:
            try:
                cursor.execute(f'ALTER TABLE nodes ADD COLUMN {column} {definition}')
            except sqlite3.OperationalError:
                pass  # Column already exists

        # Per-poll node health time series (uptime/load/memory for reboot + load
        # spike correlation). Captured even for degraded bare-sysinfo polls.
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS node_health_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp DATETIME NOT NULL,
                node_name TEXT NOT NULL,
                reachable INTEGER DEFAULT 1,
                degraded INTEGER DEFAULT 0,
                response_ms INTEGER,
                uptime_seconds INTEGER,
                load1 REAL,
                load5 REAL,
                load15 REAL,
                mem_free INTEGER,
                mem_total INTEGER,
                channel_busy REAL
            )
        ''')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_node_health_node ON node_health_history(node_name, timestamp DESC)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_node_health_timestamp ON node_health_history(timestamp DESC)')

        # `probe_via` is NULL for direct scanner polls; for a neighbor-relayed
        # mesh-reachability probe it holds the neighbor that did the pinging.
        # For failed scanner polls (unreachable classifier, unreachable.py):
        # `fail_reason` is why the fetch failed (timeout, refused, no_route,
        # dns, http_<code>, bad_json), `reported_by` / `via_link_type` the
        # neighbor whose LQM report queued the node and the link type it saw.
        for column, definition in (('probe_via', 'TEXT'), ('fail_reason', 'TEXT'),
                                   ('reported_by', 'TEXT'), ('via_link_type', 'TEXT')):
            try:
                cursor.execute(f'ALTER TABLE node_health_history ADD COLUMN {column} {definition}')
            except sqlite3.OperationalError:
                pass  # Column already exists

        # Structured link state-change log: one row per up/down/blocked/unblocked
        # transition. Tiny and the authoritative source for the flap report.
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS link_state_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp DATETIME NOT NULL,
                source_node TEXT NOT NULL,
                target_node TEXT NOT NULL,
                link_type TEXT,
                state TEXT NOT NULL,
                quality INTEGER,
                snr TEXT,
                rev_snr TEXT,
                blocked_reason TEXT,
                detail TEXT
            )
        ''')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_link_state_pair ON link_state_log(source_node, target_node, timestamp DESC)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_link_state_timestamp ON link_state_log(timestamp DESC)')

        # Cache of the most recent on-demand VOIP call-quality test per pair+codec.
        # Current-state cache only (like link_history ping/throughput), NOT an
        # append-only observation -- interactive diagnostics stay out of CouchDB.
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS voip_test_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_node TEXT NOT NULL,
                target_node TEXT NOT NULL,
                codec TEXT NOT NULL,
                ran_at DATETIME NOT NULL,
                mos REAL, mos_label TEXT,
                latency_ms REAL, jitter_ms REAL, loss_pct REAL,
                one_way_ms REAL, g114_rating TEXT,
                worst_segment TEXT, worst_segment_type TEXT,
                capacity_mbps REAL, max_calls INTEGER,
                path_mtu INTEGER, mtu_warning INTEGER,
                result_json TEXT,
                UNIQUE(source_node, target_node, codec)
            )
        ''')

        # `origin` distinguishes a real peer flap reported by a node we polled
        # (node_reported) from a state change our scanner only inferred because
        # it could not reach the source node (scanner_inferred). Only the latter
        # is excluded from node-reported flaps/hr.
        for column, definition in (('origin', "TEXT DEFAULT 'node_reported'"),):
            try:
                cursor.execute(f'ALTER TABLE link_state_log ADD COLUMN {column} {definition}')
            except sqlite3.OperationalError:
                pass  # Column already exists
        # Backfill historic rows: only the known timeout string was scanner-inferred.
        cursor.execute("UPDATE link_state_log SET origin = 'scanner_inferred' WHERE detail = 'link timeout' AND origin = 'node_reported'")

        # ---- Streamed VoIP sessions (ported from voip_diag) ----
        # Append-only session history (not CouchDB): each Start Test click opens a
        # session row, samples/routes/events land while it runs, stop fills the
        # ended_at + report. Interactive diagnostics stay local-only.
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS voip_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                mode TEXT NOT NULL,
                source TEXT, target TEXT, remote_host TEXT,
                pps REAL, packet_bytes INTEGER,
                started_at TEXT NOT NULL,
                ended_at TEXT,
                report TEXT
            )
        ''')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS voip_samples (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id INTEGER NOT NULL,
                ts TEXT NOT NULL,
                fwd_loss REAL, fwd_jitter REAL, fwd_late INTEGER,
                rev_loss REAL, rev_jitter REAL, rev_late INTEGER,
                rtt REAL, rtt_jitter REAL, echo_loss REAL,
                route_asymmetric INTEGER, route_changed INTEGER,
                severity TEXT, diagnosis TEXT
            )
        ''')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_voip_samples_session ON voip_samples(session_id, ts)')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS voip_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id INTEGER NOT NULL,
                ts TEXT NOT NULL,
                tag TEXT NOT NULL,
                note TEXT
            )
        ''')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_voip_events_session ON voip_events(session_id, ts)')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS voip_routes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id INTEGER NOT NULL,
                ts TEXT NOT NULL,
                direction TEXT NOT NULL,
                hop INTEGER, ip TEXT, name TEXT, rtt_ms REAL, timeout INTEGER
            )
        ''')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_voip_routes_session ON voip_routes(session_id, ts, direction, hop)')

        # change_log.created_at used SQLite's CURRENT_TIMESTAMP (UTC) until 2026-11,
        # while every other stored time is local: convert the old rows once.
        if not cursor.execute("SELECT 1 FROM settings WHERE key = 'created_at_local'").fetchone():
            for row_id, value in cursor.execute('SELECT id, created_at FROM change_log '
                                                'WHERE created_at IS NOT NULL').fetchall():
                local = _utc_to_local(value)
                if local:
                    cursor.execute('UPDATE change_log SET created_at = ? WHERE id = ?', (local, row_id))
            cursor.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('created_at_local', '1')")


# History deleted with a node (delete_node). Notes, change-log entries and
# events stay: they are operator records, not samples.
NODE_HISTORY_TABLES = (
    'node_health_history', 'node_uptime_daily', 'monthly_nodes', 'monthly_services', 'service_probes',
    'service_check_daily', 'service_checks', 'service_seen', 'call_quality_state', 'node_clock', 'node_welcome',
    'routing_errors', 'wifi_survey', 'wifi_survey_queue', 'syslog_messages', 'prom_node_samples',
    'prom_iface_samples', 'prom_station_samples', 'prom_lqm_samples', 'prom_watch_state', 'ssh_node_samples',
    'ssh_eth_samples', 'ssh_fw_samples', 'ssh_iface_samples', 'ssh_radio_samples', 'ssh_station_samples',
    'ssh_survey_samples', 'ssh_snapshots', 'ssh_settings', 'ssh_alarm_state',
)
PAIR_HISTORY_TABLES = ('link_history_hourly', 'link_state_log', 'monthly_links', 'degradation_state',
                       'tunnel_samples', 'voip_test_results')


def delete_node(name, deleted_by=None, keep_record=True):
    """Delete a node and its link/service/history state. keep_record leaves a
    short record (last name, MACs, model, location ...) in deleted_nodes."""
    with get_connection() as conn:
        cursor = conn.cursor()
        if keep_record:
            import deleted_nodes
            macs, info = deleted_nodes.snapshot(conn, name)
            deleted_nodes.record(conn, name, macs, info, by=deleted_by)
        for table in NODE_HISTORY_TABLES:
            try:
                cursor.execute(f'DELETE FROM {table} WHERE node_name = ?', (name,))
            except sqlite3.OperationalError:
                pass
        for table in PAIR_HISTORY_TABLES:
            try:
                cursor.execute(f'DELETE FROM {table} WHERE source_node = ? OR target_node = ?', (name, name))
            except sqlite3.OperationalError:
                pass
        try:
            cursor.execute("DELETE FROM health_finding_seen WHERE key LIKE ? OR key LIKE ?",
                           (f'%|{name}|%', f'%|{name}'))
        except sqlite3.OperationalError:
            pass
        # Delete services
        cursor.execute('DELETE FROM services WHERE node_name = ?', (name,))
        # Delete links (both directions)
        cursor.execute('DELETE FROM links WHERE source_node = ? OR target_node = ?', (name, name))
        # Delete link history (both directions)
        cursor.execute('DELETE FROM link_history WHERE source_node = ? OR target_node = ?', (name, name))
        # Delete node
        cursor.execute('DELETE FROM nodes WHERE name = ?', (name,))
        deleted = cursor.rowcount
        cursor.execute('DELETE FROM selected_nodes WHERE node_name = ?', (name,))
        cursor.execute('DELETE FROM infrastructure_nodes WHERE node_name = ?', (name,))
        cursor.execute('DELETE FROM node_tags WHERE node_name = ?', (name,))
        # Leftovers that would keep a defunct node listed or polled (tables
        # created lazily by their modules may not exist yet).
        for table in ('node_positions', 'ssh_status', 'scan_boundaries'):
            try:
                cursor.execute(f'DELETE FROM {table} WHERE node_name = ?', (name,))
            except sqlite3.OperationalError:
                pass
        return deleted


def prune_old_nodes(days):
    """Delete nodes and related local state when they exceed database retention."""
    cutoff = (datetime.now() - timedelta(days=days)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT name FROM nodes WHERE last_seen < ?', (cutoff,))
        stored = stored_node_names()   # Stored nodes are kept until untagged
        names = [row['name'] for row in cursor.fetchall() if row['name'].lower() not in stored]
        if not names:
            return 0

        placeholders = ','.join('?' * len(names))
        cursor.execute(f'DELETE FROM services WHERE node_name IN ({placeholders})', names)
        cursor.execute(
            f'DELETE FROM links WHERE source_node IN ({placeholders}) OR target_node IN ({placeholders})',
            names + names
        )
        cursor.execute(
            f'DELETE FROM link_history WHERE source_node IN ({placeholders}) OR target_node IN ({placeholders})',
            names + names
        )
        cursor.execute(f'DELETE FROM nodes WHERE name IN ({placeholders})', names)
        cursor.execute(f'DELETE FROM selected_nodes WHERE node_name IN ({placeholders})', names)
        cursor.execute(f'DELETE FROM infrastructure_nodes WHERE node_name IN ({placeholders})', names)
        # node_tags are kept on purpose: they record intent (e.g. permanent
        # infrastructure) and should reapply if the node returns.
        return len(names)


def get_node_history(name, hours=24):
    """Get link history for a node (as source or target) within time range"""
    cutoff = (datetime.now() - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT * FROM link_history
            WHERE (source_node = ? OR target_node = ?)
            AND timestamp > ?
            ORDER BY timestamp ASC
        ''', (name, name, cutoff))
        return [dict(row) for row in cursor.fetchall()]


def get_node_ping_history(name, hours=24):
    """Get ping history for links involving this node (where ping_avg is not null)"""
    cutoff = (datetime.now() - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT timestamp, source_node, target_node, link_type,
                   ping_min, ping_avg, ping_max, ping_loss, jitter
            FROM link_history
            WHERE (source_node = ? OR target_node = ?)
            AND timestamp > ?
            AND ping_avg IS NOT NULL
            ORDER BY timestamp ASC
        ''', (name, name, cutoff))
        return [dict(row) for row in cursor.fetchall()]


def get_node_connectivity_log(name, limit=200):
    """Get events related to a node"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT * FROM events
            WHERE node_name = ?
            ORDER BY timestamp DESC
            LIMIT ?
        ''', (name, limit))
        return [dict(row) for row in cursor.fetchall()]


def get_node_all_links(name):
    """Get all links (including dropped/removed) for a node"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT * FROM links
            WHERE (source_node = ? OR target_node = ?)
            ORDER BY last_seen DESC
        ''', (name, name))
        return [dict(row) for row in cursor.fetchall()]


def get_node_observed_events(name, limit=200):
    """Get events where a node was the event subject or mentioned in link details."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT * FROM events
            WHERE node_name = ?
            OR details LIKE ?
            ORDER BY timestamp DESC
            LIMIT ?
        ''', (name, f'%{name}%', limit))
        return [dict(row) for row in cursor.fetchall()]


def build_link_only_node(name):
    """Build a synthetic node record from link/event evidence."""
    links = get_node_all_links(name)
    events = get_node_observed_events(name, limit=1)
    if not links and not events:
        return None

    first_seen_values = [link.get('first_seen') for link in links if link.get('first_seen')]
    first_seen_values.extend(event.get('timestamp') for event in events if event.get('timestamp'))
    last_seen_values = [link.get('last_seen') for link in links if link.get('last_seen')]
    last_seen_values.extend(event.get('timestamp') for event in events if event.get('timestamp'))
    active_links = [link for link in links if link.get('status') != 'removed']
    reporters = sorted({
        link['source_node'] if link['target_node'] == name else link['target_node']
        for link in links
    })
    mac_addresses = sorted({link.get('mac_address') for link in links if link.get('mac_address')})
    canonical_ips = sorted({link.get('canonical_ip') for link in links if link.get('canonical_ip')})
    identity_values = {link.get('identity_status') for link in links if link.get('identity_status')}
    identity_status = 'mac_only' if 'mac_only' in identity_values else 'lqm_only'
    routability_values = {link.get('routability_status') for link in links if link.get('routability_status')}
    if 'routable' in routability_values:
        routability_status = 'routable'
    elif 'not_routable' in routability_values:
        routability_status = 'not_routable'
    else:
        routability_status = 'unknown'

    if not active_links:
        lqm_status_message = 'Stale LQM entry'
    elif routability_status == 'not_routable':
        lqm_status_message = 'Seen by LQM, not currently routable'
    elif any(ip and ':' in ip for ip in canonical_ips):
        lqm_status_message = 'IPv6 link-local only'
    elif not canonical_ips:
        lqm_status_message = 'Awaiting host/IP mapping'
    elif identity_status == 'mac_only':
        lqm_status_message = 'MAC-only neighbor'
    else:
        lqm_status_message = 'LQM-only neighbor'

    return {
        'name': name,
        'ip': None,
        'description': 'Seen in link data, but not successfully polled by this collector',
        'model': None,
        'firmware_version': None,
        'lat': None,
        'lon': None,
        'rf_frequency': None,
        'rf_channel': None,
        'first_seen': min(first_seen_values) if first_seen_values else None,
        'last_seen': max(last_seen_values) if last_seen_values else None,
        'is_active': 0,
        'is_supernode': 0,
        'is_link_only': True,
        'observed_status': 'link-only' if active_links else 'removed',
        'identity_status': identity_status,
        'routability_status': routability_status,
        'lqm_status_message': lqm_status_message,
        'mac_addresses': mac_addresses,
        'canonical_ips': canonical_ips,
        'reporters': reporters,
        'links_count': len(links),
        'active_links_count': len(active_links),
        'services_list': []
    }


def get_observed_node(name):
    """Get a real node or a synthetic link-only node."""
    node = get_node(name)
    if node:
        node['is_link_only'] = False
        node['observed_status'] = 'active' if node.get('is_active') == 1 else 'inactive'
        node['is_selected'] = is_node_selected(name)
        node.update(infrastructure_info(name))
        node['scan_boundary'] = get_scan_boundaries().get(name)
        node.update(node_tag_flags(name))
        return node
    link_only = build_link_only_node(name)
    if link_only:
        link_only['is_selected'] = is_node_selected(name)
        link_only.update(infrastructure_info(name))
        link_only['scan_boundary'] = get_scan_boundaries().get(name)
        link_only.update(node_tag_flags(name))
    return link_only


def get_all_observed_nodes():
    """Get all polled nodes plus link-only endpoint names ever seen in links."""
    nodes = get_all_nodes()
    node_names = {node['name'] for node in nodes}
    boundaries = get_scan_boundaries()
    infra = get_infrastructure_nodes()
    tags_map = get_node_tags_map()
    observed = []

    for node in nodes:
        item = dict(node)
        item['is_link_only'] = False
        item['observed_status'] = 'active' if item.get('is_active') == 1 else 'inactive'
        item['is_selected'] = is_node_selected(item['name'])
        item['is_infrastructure'] = item['name'] in infra
        item['infrastructure_site'] = infra.get(item['name'])
        item['scan_boundary'] = boundaries.get(item['name'])
        item.update(node_tag_flags(item['name'], tags_map))
        item['links_count'] = len(get_node_all_links(item['name']))
        item['active_links_count'] = len(get_node_links(item['name']))
        item['services_list'] = get_node_services(item['name'])
        observed.append(item)

    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT source_node AS name FROM links
            UNION
            SELECT target_node AS name FROM links
            ORDER BY name
        ''')
        link_names = [row['name'] for row in cursor.fetchall()]

    for name in link_names:
        if name in node_names:
            continue
        link_only = build_link_only_node(name)
        if link_only:
            link_only['is_selected'] = is_node_selected(name)
            link_only['is_infrastructure'] = name in infra
            link_only['infrastructure_site'] = infra.get(name)
            link_only['scan_boundary'] = boundaries.get(name)
            link_only.update(node_tag_flags(name, tags_map))
            observed.append(link_only)

    # MAC-only placeholders: the radios that hear them and a likely real name.
    import mac_identity
    macs = mac_identity.brief([o['name'] for o in observed if mac_identity.is_mac_name(o.get('name'))])
    for item in observed:
        info = macs.get(item.get('name'))
        if info:
            item['mac_peers'] = info['peers']
            item['mac_probably'] = info['probably']

    return sorted(observed, key=lambda item: item.get('name') or '')


# ============ Node Operations ============

def upsert_node(name, ip=None, description=None, model=None,
                firmware_version=None, lat=None, lon=None,
                rf_frequency=None, rf_channel=None, is_supernode=False):
    """Insert or update a node"""
    now = local_timestamp()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO nodes (name, ip, description, model, firmware_version, lat, lon,
                             rf_frequency, rf_channel, first_seen, last_seen, is_active, is_supernode)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
            ON CONFLICT(name) DO UPDATE SET
                ip = COALESCE(excluded.ip, ip),
                description = COALESCE(excluded.description, description),
                model = COALESCE(excluded.model, model),
                firmware_version = COALESCE(excluded.firmware_version, firmware_version),
                lat = COALESCE(excluded.lat, lat),
                lon = COALESCE(excluded.lon, lon),
                rf_frequency = COALESCE(excluded.rf_frequency, rf_frequency),
                rf_channel = COALESCE(excluded.rf_channel, rf_channel),
                last_seen = ?,
                is_active = 1,
                is_supernode = excluded.is_supernode
        ''', (name, ip, description, model, firmware_version, lat, lon,
              rf_frequency, rf_channel, now, now, is_supernode, now))


def set_node_scan_depth(name, depth):
    """Record the BFS hop distance from the seed at which this node was found."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('UPDATE nodes SET scan_depth = ? WHERE name = ?', (depth, name))


def get_node(name):
    """Get a single node by name"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM nodes WHERE name = ?', (name,))
        row = cursor.fetchone()
        return dict(row) if row else None


def has_recent_node_event(name, days):
    """Return whether this node has any retained event within the recent-node window."""
    cutoff = (datetime.now() - timedelta(days=days)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT 1 FROM events
            WHERE node_name = ?
            AND timestamp >= ?
            LIMIT 1
        ''', (name, cutoff))
        return cursor.fetchone() is not None


def get_all_nodes():
    """Get all nodes"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM nodes ORDER BY name')
        return [dict(row) for row in cursor.fetchall()]


def get_active_nodes():
    """Get all active nodes"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM nodes WHERE is_active = 1 ORDER BY name')
        return [dict(row) for row in cursor.fetchall()]


def mark_node_inactive(name):
    """Mark a node as inactive"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('UPDATE nodes SET is_active = 0 WHERE name = ?', (name,))


def get_nodes_to_mark_inactive(timeout_seconds, hold=None):
    """Get nodes that will be marked as inactive (for notifications)"""
    cutoff_str = (datetime.now() - timedelta(seconds=timeout_seconds)).strftime('%Y-%m-%d %H:%M:%S')
    hold_sql, hold_params = _not_in('name', hold)
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT name, ip FROM nodes
            WHERE last_seen < ?
            AND is_active = 1
        ''' + hold_sql, (cutoff_str, *hold_params))
        return [{'name': row['name'], 'ip': row['ip']} for row in cursor.fetchall()]


def mark_stale_nodes_inactive(timeout_seconds, hold=None):
    """Mark nodes not seen within timeout as inactive (except ``hold``)"""
    cutoff_str = (datetime.now() - timedelta(seconds=timeout_seconds)).strftime('%Y-%m-%d %H:%M:%S')
    hold_sql, hold_params = _not_in('name', hold)
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE nodes
            SET is_active = 0
            WHERE last_seen < ?
            AND is_active = 1
        ''' + hold_sql, (cutoff_str, *hold_params))
        return cursor.rowcount


def get_orphan_nodes():
    """Get active nodes that have no active links (status != 'removed')"""
    with get_connection() as conn:
        cursor = conn.cursor()
        # Find active nodes that don't appear in any non-removed link
        cursor.execute('''
            SELECT n.name, n.ip FROM nodes n
            WHERE n.is_active = 1
            AND NOT EXISTS (
                SELECT 1 FROM links l
                WHERE (l.source_node = n.name OR l.target_node = n.name)
                AND l.status != 'removed'
            )
        ''')
        return [{'name': row['name'], 'ip': row['ip']} for row in cursor.fetchall()]


def mark_orphan_nodes_inactive():
    """Mark active nodes with no active links as inactive"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE nodes
            SET is_active = 0
            WHERE is_active = 1
            AND NOT EXISTS (
                SELECT 1 FROM links l
                WHERE (l.source_node = nodes.name OR l.target_node = nodes.name)
                AND l.status != 'removed'
            )
        ''')
        return cursor.rowcount


# ============ Link Operations ============

def upsert_link(source_node, target_node, link_type, quality=0, snr=None, distance=None,
                mac_address=None, canonical_ip=None, identity_status=None,
                routability_status=None, lqm_status_message=None,
                signal=None, noise=None, tx_rate=None, rx_rate=None,
                rev_snr=None, blocked=None, blocked_reason=None,
                lqm_pending=None, raw_tracker=None):
    """Insert or update a link"""
    now = local_timestamp()
    blocked_int = None if blocked is None else (1 if blocked else 0)
    with get_connection() as conn:
        cursor = conn.cursor()

        # Check if link exists and was previously dropped
        cursor.execute('''
            SELECT status, drop_count FROM links
            WHERE source_node = ? AND target_node = ?
        ''', (source_node, target_node))
        existing = cursor.fetchone()

        if existing and existing['status'] in ('dropped', 'removed'):
            # Link was dropped/removed, now back - increment drop_count, reset stable_since
            cursor.execute('''
                UPDATE links SET
                    link_type = ?,
                    quality = ?,
                    snr = ?,
                    distance = ?,
                    mac_address = ?,
                    canonical_ip = ?,
                    identity_status = ?,
                    routability_status = ?,
                    lqm_status_message = ?,
                    signal = ?,
                    noise = ?,
                    tx_rate = ?,
                    rx_rate = ?,
                    rev_snr = ?,
                    blocked = ?,
                    blocked_reason = ?,
                    lqm_pending = ?,
                    raw_tracker = COALESCE(?, raw_tracker),
                    last_seen = ?,
                    stable_since = ?,
                    drop_count = drop_count + 1,
                    status = 'good'
                WHERE source_node = ? AND target_node = ?
            ''', (link_type, quality, snr, distance, mac_address, canonical_ip,
                  identity_status, routability_status, lqm_status_message,
                  signal, noise, tx_rate, rx_rate,
                  rev_snr, blocked_int, blocked_reason, lqm_pending, raw_tracker,
                  now, now, source_node, target_node))
        else:
            # Normal upsert
            cursor.execute('''
                INSERT INTO links (source_node, target_node, link_type, quality, snr, distance,
                                 mac_address, canonical_ip, identity_status, routability_status,
                                 lqm_status_message, signal, noise, tx_rate, rx_rate,
                                 rev_snr, blocked, blocked_reason, lqm_pending, raw_tracker,
                                 first_seen, last_seen, stable_since)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_node, target_node) DO UPDATE SET
                    link_type = excluded.link_type,
                    quality = excluded.quality,
                    snr = COALESCE(excluded.snr, snr),
                    distance = COALESCE(excluded.distance, distance),
                    mac_address = COALESCE(excluded.mac_address, mac_address),
                    canonical_ip = COALESCE(excluded.canonical_ip, canonical_ip),
                    identity_status = COALESCE(excluded.identity_status, identity_status),
                    routability_status = COALESCE(excluded.routability_status, routability_status),
                    lqm_status_message = COALESCE(excluded.lqm_status_message, lqm_status_message),
                    signal = COALESCE(excluded.signal, signal),
                    noise = COALESCE(excluded.noise, noise),
                    tx_rate = COALESCE(excluded.tx_rate, tx_rate),
                    rx_rate = COALESCE(excluded.rx_rate, rx_rate),
                    rev_snr = COALESCE(excluded.rev_snr, rev_snr),
                    blocked = excluded.blocked,
                    blocked_reason = excluded.blocked_reason,
                    lqm_pending = excluded.lqm_pending,
                    raw_tracker = COALESCE(excluded.raw_tracker, raw_tracker),
                    last_seen = ?,
                    status = 'good'
            ''', (source_node, target_node, link_type, quality, snr, distance,
                  mac_address, canonical_ip, identity_status, routability_status,
                  lqm_status_message, signal, noise, tx_rate, rx_rate,
                  rev_snr, blocked_int, blocked_reason, lqm_pending, raw_tracker,
                  now, now, now, now))


def get_link(source_node, target_node):
    """Get a specific link"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT * FROM links
            WHERE source_node = ? AND target_node = ?
        ''', (source_node, target_node))
        row = cursor.fetchone()
        return dict(row) if row else None


def get_all_links():
    """Get all links"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM links ORDER BY source_node, target_node')
        return [dict(row) for row in cursor.fetchall()]


def get_active_links():
    """Get links that are not removed (status != 'removed')"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT * FROM links
            WHERE status != 'removed'
            ORDER BY source_node, target_node
        ''')
        return [dict(row) for row in cursor.fetchall()]


def get_node_links(node_name):
    """Get active links for a specific node (as source or target), excluding removed links"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT * FROM links
            WHERE (source_node = ? OR target_node = ?)
            AND status != 'removed'
        ''', (node_name, node_name))
        return [dict(row) for row in cursor.fetchall()]


def _not_in(column, names):
    """(' AND column NOT IN (...)', params) for an optional exclusion list."""
    names = sorted(set(names or []))
    if not names:
        return '', []
    return f" AND {column} NOT IN ({','.join('?' * len(names))})", names


def get_links_to_drop(timeout_seconds, hold_sources=None):
    """Get links that will be marked as dropped (for notifications).
    Links from ``hold_sources`` are left alone (not observed this scan)."""
    cutoff_str = (datetime.now() - timedelta(seconds=timeout_seconds)).strftime('%Y-%m-%d %H:%M:%S')
    hold_sql, hold_params = _not_in('source_node', hold_sources)
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT source_node, target_node, link_type FROM links
            WHERE last_seen < ?
            AND status != 'dropped' AND status != 'removed'
        ''' + hold_sql, (cutoff_str, *hold_params))
        return [{'source': row['source_node'], 'target': row['target_node'],
                 'type': row['link_type']} for row in cursor.fetchall()]


def get_missing_source_links(source_node, current_targets):
    """Get active links from a scanned source node that were absent in this scan."""
    with get_connection() as conn:
        cursor = conn.cursor()
        if current_targets:
            placeholders = ','.join('?' * len(current_targets))
            cursor.execute(f'''
                SELECT source_node, target_node, link_type FROM links
                WHERE source_node = ?
                AND status != 'dropped' AND status != 'removed'
                AND target_node NOT IN ({placeholders})
            ''', (source_node, *current_targets))
        else:
            cursor.execute('''
                SELECT source_node, target_node, link_type FROM links
                WHERE source_node = ?
                AND status != 'dropped' AND status != 'removed'
            ''', (source_node,))

        return [{'source': row['source_node'], 'target': row['target_node'],
                 'type': row['link_type']} for row in cursor.fetchall()]


def mark_missing_source_links_dropped(source_node, current_targets):
    """Immediately mark links from a scanned source node as dropped when absent."""
    now = local_timestamp()
    with get_connection() as conn:
        cursor = conn.cursor()
        if current_targets:
            placeholders = ','.join('?' * len(current_targets))
            cursor.execute(f'''
                UPDATE links
                SET status = 'dropped',
                    last_seen = ?
                WHERE source_node = ?
                AND status != 'dropped' AND status != 'removed'
                AND target_node NOT IN ({placeholders})
            ''', (now, source_node, *current_targets))
        else:
            cursor.execute('''
                UPDATE links
                SET status = 'dropped',
                    last_seen = ?
                WHERE source_node = ?
                AND status != 'dropped' AND status != 'removed'
            ''', (now, source_node))
        return cursor.rowcount


def mark_link_dropped(source_node, target_node):
    """Mark a specific link as dropped and start its dropped retention timer."""
    now = local_timestamp()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE links
            SET status = 'dropped',
                last_seen = ?
            WHERE source_node = ?
            AND target_node = ?
            AND status != 'dropped' AND status != 'removed'
        ''', (now, source_node, target_node))
        return cursor.rowcount


def mark_stale_links_dropped(timeout_seconds, hold_sources=None):
    """Mark links not seen within timeout as dropped (except from ``hold_sources``)"""
    cutoff_str = (datetime.now() - timedelta(seconds=timeout_seconds)).strftime('%Y-%m-%d %H:%M:%S')
    hold_sql, hold_params = _not_in('source_node', hold_sources)
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE links
            SET status = 'dropped'
            WHERE last_seen < ?
            AND status != 'dropped' AND status != 'removed'
        ''' + hold_sql, (cutoff_str, *hold_params))
        return cursor.rowcount


def remove_old_dropped_links(remove_after_seconds):
    """Remove links that have been dropped for too long"""
    cutoff_str = (datetime.now() - timedelta(seconds=remove_after_seconds)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE links
            SET status = 'removed'
            WHERE last_seen < ?
            AND status = 'dropped'
        ''', (cutoff_str,))
        return cursor.rowcount


def get_links_to_remove(remove_after_seconds):
    """Get dropped links that will be removed from display."""
    cutoff_str = (datetime.now() - timedelta(seconds=remove_after_seconds)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT source_node, target_node, link_type FROM links
            WHERE last_seen < ?
            AND status = 'dropped'
        ''', (cutoff_str,))
        return [{'source': row['source_node'], 'target': row['target_node'],
                 'type': row['link_type']} for row in cursor.fetchall()]


def update_link_status(link_id, status):
    """Update a link's status"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('UPDATE links SET status = ? WHERE id = ?', (status, link_id))


# ============ Service Operations ============

def upsert_service(node_name, name, protocol=None, link=None, ip=None):
    """Insert or update a service"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO services (node_name, name, protocol, link, ip)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(node_name, name, ip) DO UPDATE SET
                protocol = COALESCE(excluded.protocol, protocol),
                link = COALESCE(excluded.link, link)
        ''', (node_name, name, protocol, link, ip))


def get_node_services(node_name):
    """Get all services for a node"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM services WHERE node_name = ?', (node_name,))
        return [dict(row) for row in cursor.fetchall()]


def get_all_services():
    """Get all services"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM services ORDER BY node_name, name')
        return [dict(row) for row in cursor.fetchall()]


def clear_node_services(node_name):
    """Remove all services for a node (before re-adding current ones)"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('DELETE FROM services WHERE node_name = ?', (node_name,))


# ============ Settings Operations ============

def get_setting(key, default=None):
    """Get a setting value"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT value FROM settings WHERE key = ?', (key,))
        row = cursor.fetchone()
        return row['value'] if row else default


def set_setting(key, value):
    """Set a setting value"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
        ''', (key, value))


def get_all_settings():
    """Get all settings as a dictionary"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT key, value FROM settings')
        return {row['key']: row['value'] for row in cursor.fetchall()}


# ============ Selected Node Operations ============

def get_selected_node_names():
    """Get node names included in selected-node scan/display mode."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT node_name FROM selected_nodes ORDER BY node_name')
        return [row['node_name'] for row in cursor.fetchall()]


def is_node_selected(name):
    """Return whether a node is included in selected-node mode."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT 1 FROM selected_nodes WHERE node_name = ?', (name,))
        return cursor.fetchone() is not None


def set_node_selected(name, selected):
    """Include or exclude a node from selected-node mode."""
    node_name = (name or '').lower()
    with get_connection() as conn:
        cursor = conn.cursor()
        if selected:
            cursor.execute('''
                INSERT INTO selected_nodes (node_name, selected_at)
                VALUES (?, ?)
                ON CONFLICT(node_name) DO UPDATE SET selected_at = excluded.selected_at
            ''', (node_name, local_timestamp()))
        else:
            cursor.execute('DELETE FROM selected_nodes WHERE node_name = ?', (node_name,))
    return is_node_selected(node_name)


# ============ Infrastructure Node Operations ============

DEFAULT_SITE_NAMES = {
    'COL': 'Collins Tower',
    'MMC': 'Mercy Medical Center',
    'EOC': 'Linn County EOC',
}


def site_code_from_name(name):
    """Location code from a CALL-SITE-... node name (w0gq-col-rkt-s -> COL)."""
    parts = (name or '').split('-')
    return parts[1].upper() if len(parts) >= 3 and parts[1] else None


def get_site_names():
    """Site code -> human-readable location, from settings over the defaults."""
    names = dict(DEFAULT_SITE_NAMES)
    try:
        names.update(json.loads(get_setting('site_names', '{}') or '{}'))
    except (TypeError, ValueError):
        pass
    return names


def get_infrastructure_nodes():
    """{node_name: site_code} for every infrastructure node."""
    with get_connection() as conn:
        rows = conn.execute('SELECT node_name, site FROM infrastructure_nodes ORDER BY node_name')
        return {row['node_name']: row['site'] for row in rows}


def get_infrastructure_node_names():
    return sorted(get_infrastructure_nodes())


def infrastructure_info(name):
    site = get_infrastructure_nodes().get(name, False)
    return {'is_infrastructure': site is not False,
            'infrastructure_site': site if site is not False else None}


def set_node_infrastructure(name, infrastructure, site=None):
    """Mark or unmark a node as infrastructure. The site defaults to the
    location code in the node name."""
    node_name = (name or '').lower()
    with get_connection() as conn:
        cursor = conn.cursor()
        if infrastructure:
            cursor.execute('''
                INSERT INTO infrastructure_nodes (node_name, site, marked_at)
                VALUES (?, ?, ?)
                ON CONFLICT(node_name) DO UPDATE SET site = excluded.site
            ''', (node_name, site or site_code_from_name(node_name), local_timestamp()))
        else:
            cursor.execute('DELETE FROM infrastructure_nodes WHERE node_name = ?', (node_name,))
    return node_name in get_infrastructure_nodes()


# ============ Radio configuration (from sysinfo meshrf) ============

RADIO_CONFIG_COLUMNS = (
    ('rf_status', 'TEXT'), ('rf_mode', 'TEXT'), ('rf_ssid', 'TEXT'), ('rf_chanbw', 'REAL'),
    ('antenna_azimuth', 'REAL'), ('antenna_elevation', 'REAL'), ('antenna_height', 'REAL'),
    ('antenna_gain', 'REAL'), ('antenna_beamwidth', 'REAL'), ('antenna_desc', 'TEXT'),
    ('lqm_user_blocks', 'TEXT'), ('lqm_hidden_nodes', 'TEXT'), ('rf_txpower', 'REAL'),
    ('radio_config_at', 'TEXT'),
    # node_details.mesh_gateway: the node shares its WAN (internet) with the mesh.
    ('mesh_gateway', 'INTEGER'),
)


def _num_or_none(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def radio_config_from_sysinfo(data):
    """Radio settings a node reports in sysinfo.json (meshrf + LQM config)."""
    meshrf = data.get('meshrf') or {}
    antenna = meshrf.get('antenna') or {}
    lqm_cfg = (data.get('lqm') or {}).get('config') or {}
    lqm_info = (data.get('lqm') or {}).get('info') or {}
    desc = antenna.get('description')
    # LQM's own hidden-node list: stations its RF neighbours hear but this
    # radio doesn't (JSON list of {hostname, ip, distance}).
    hidden = lqm_info.get('hidden_nodes') if isinstance(lqm_info.get('hidden_nodes'), list) else None
    details = data.get('node_details') or {}
    gateway = details.get('mesh_gateway')
    return {
        'mesh_gateway': (1 if gateway in (True, 1, '1', 'true') else 0) if gateway is not None else None,
        'rf_status': meshrf.get('status'),
        'rf_mode': meshrf.get('mode'),
        'rf_ssid': meshrf.get('ssid'),
        'rf_chanbw': _num_or_none(meshrf.get('chanbw')),
        'antenna_azimuth': _num_or_none(meshrf.get('azimuth')),
        'antenna_elevation': _num_or_none(meshrf.get('elevation')),
        'antenna_height': _num_or_none(meshrf.get('height')),
        'antenna_gain': _num_or_none(antenna.get('gain')),
        'antenna_beamwidth': _num_or_none(antenna.get('beamwidth')),
        'antenna_desc': desc.replace('&deg;', '°') if isinstance(desc, str) else desc,
        'lqm_user_blocks': lqm_cfg.get('user_blocks') if 'user_blocks' in lqm_cfg else None,
        # Not in current AREDN sysinfo; stored if a firmware ever reports it.
        'rf_txpower': _num_or_none(meshrf.get('txpower')),
        'lqm_hidden_nodes': json.dumps([
            {'hostname': (h.get('hostname') or '').lower() or None, 'ip': h.get('ip'), 'distance': h.get('distance')}
            for h in hidden if isinstance(h, dict)]) if hidden is not None else None,
    }


# Reported radio settings whose change logs a radio_config_change event.
RADIO_EVENT_COLS = ('rf_mode', 'rf_ssid', 'rf_chanbw', 'rf_txpower', 'antenna_azimuth',
                    'antenna_elevation', 'antenna_height', 'antenna_gain')


def set_node_radio_config(name, config_values):
    """Store a node's reported radio settings. Returns {field: (old, new)} for
    the settings whose change is worth an event (mode, SSID, width, TX power
    and antenna settings when the firmware reports them)."""
    if not any(v is not None for v in config_values.values()):
        return {}
    with get_connection() as conn:
        cursor = conn.cursor()
        old = cursor.execute(f"SELECT {', '.join(RADIO_EVENT_COLS)} FROM nodes WHERE name = ?",
                             (name,)).fetchone()
        cols = list(config_values)
        cursor.execute(
            f"UPDATE nodes SET {', '.join(f'{c} = ?' for c in cols)}, radio_config_at = ? WHERE name = ?",
            [config_values[c] for c in cols] + [local_timestamp(), name])
    changes = {}
    if old:
        for col in RADIO_EVENT_COLS:
            if old[col] is not None and config_values.get(col) is not None and old[col] != config_values[col]:
                changes[col] = (old[col], config_values[col])
    return changes


SCAN_BOUNDARY_MODES = ('exclude', 'stop')


def get_scan_boundaries():
    """Return {node_name: mode} for every configured scan boundary."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT node_name, mode FROM scan_boundaries ORDER BY node_name')
        return {row['node_name']: row['mode'] for row in cursor.fetchall()}


def set_scan_boundary(name, mode):
    """Set a node's scan boundary mode, or clear it when mode is falsy."""
    node_name = (name or '').strip().lower()
    if not node_name:
        raise ValueError('node name is required')
    if mode and mode not in SCAN_BOUNDARY_MODES:
        raise ValueError(f'mode must be one of {SCAN_BOUNDARY_MODES}')
    with get_connection() as conn:
        cursor = conn.cursor()
        if mode:
            cursor.execute('''
                INSERT INTO scan_boundaries (node_name, mode, created_at)
                VALUES (?, ?, ?)
                ON CONFLICT(node_name) DO UPDATE SET mode = excluded.mode
            ''', (node_name, mode, local_timestamp()))
        else:
            cursor.execute('DELETE FROM scan_boundaries WHERE node_name = ?', (node_name,))
    return get_scan_boundaries().get(node_name)


# ============ Infrastructure Tag Operations ============

# 'stored' (TODO #83): a retired or shelved node. Kept forever, not counted as
# down (uptime, unreachable), no alerts for it (notify.is_suppressed), never
# offered by Cleanup. Not an infrastructure tag: the Tag filter ignores it.
# 'ssh': read over SSH (ssh_collect.targets) without being infrastructure;
# node page "Read over SSH", admins only.
# 'quiet': its alarms and warnings stay off the Status page and the live
# displays (ticker, wall); notifications, the node page and Reports unchanged.
# 'portable': a node that moves (go-kit, field deployment): it has no fixed
# location, so hygiene (and the weekly report) skip the location, azimuth and
# antenna height checks.
# 'external': someone else's node (another agency's). It can be infrastructure,
# but being infrastructure doesn't make the monitor log in to it over SSH.
NODE_TAGS = ('permanent', 'event', 'stored', 'ssh', 'quiet', 'portable', 'external')


def external_node_names():
    """Lower-case names of nodes tagged Other owner."""
    with get_connection() as conn:
        return {r[0].lower() for r in conn.execute("SELECT node_name FROM node_tags WHERE tag = 'external'")}


def portable_node_names():
    """Lower-case names of nodes tagged Portable."""
    with get_connection() as conn:
        return {r[0].lower() for r in conn.execute("SELECT node_name FROM node_tags WHERE tag = 'portable'")}


def node_positions(names):
    """{name: [lat, lon]} for the named nodes that have a usable position."""
    names = [n for n in set(names or ()) if n]
    if not names:
        return {}
    with get_connection() as conn:
        rows = conn.execute(f"SELECT name, lat, lon FROM nodes WHERE name IN ({', '.join('?' * len(names))})",
                            names).fetchall()
    out = {}
    for r in rows:
        try:
            lat, lon = float(r['lat']), float(r['lon'])
        except (TypeError, ValueError):
            continue
        if (lat, lon) != (0.0, 0.0) and -90 <= lat <= 90 and -180 <= lon <= 180:
            out[r['name']] = [lat, lon]
    return out


def mesh_ip(name):
    """A node's mesh address (what <name>.local.mesh resolves to), as its
    neighbours list it (links.canonical_ip, newest first), else the mesh host
    list. nodes.ip is its LAN (br-lan) address."""
    with get_connection() as conn:
        r = conn.execute('''SELECT canonical_ip FROM links WHERE target_node = ? AND canonical_ip IS NOT NULL
                            AND canonical_ip != '' ORDER BY last_seen DESC LIMIT 1''', (name,)).fetchone()
        if r:
            return r[0]
        try:
            r = conn.execute('SELECT ip FROM mesh_hosts WHERE LOWER(name) = ? ORDER BY last_seen DESC LIMIT 1',
                             (name.lower(),)).fetchone()
        except sqlite3.OperationalError:
            r = None
        return r[0] if r else None


def quiet_node_names():
    with get_connection() as conn:
        return {r[0].lower() for r in conn.execute("SELECT node_name FROM node_tags WHERE tag = 'quiet'")}


def quiet_finding(nodes, quiet):
    """True when a finding / event about `nodes` belongs to Quiet nodes only:
    one or two nodes (a node or a link) with a Quiet one, or every node Quiet."""
    nodes = [n for n in (nodes or []) if n]
    if not nodes or not quiet:
        return False
    if len(nodes) <= 2:
        return any(n in quiet for n in nodes)
    return all(n in quiet for n in nodes)


def ssh_tagged_names():
    with get_connection() as conn:
        return {r[0].lower() for r in conn.execute("SELECT node_name FROM node_tags WHERE tag = 'ssh'")}


def stored_node_names():
    """Lower-case names of nodes tagged Stored."""
    with get_connection() as conn:
        return {r[0].lower() for r in conn.execute("SELECT node_name FROM node_tags WHERE tag = 'stored'")}


def get_node_tags_map():
    """Return {node_name: set(tags)} for every tagged node."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT node_name, tag FROM node_tags')
        tags = {}
        for row in cursor.fetchall():
            tags.setdefault(row['node_name'], set()).add(row['tag'])
        return tags


def get_tagged_node_names():
    """Return {tag: [node names]} for each infrastructure tag."""
    result = {tag: [] for tag in NODE_TAGS}
    for name, tags in sorted(get_node_tags_map().items()):
        for tag in tags:
            if tag in result:
                result[tag].append(name)
    return result


def node_tag_flags(name, tags_map=None):
    """Return the is_permanent / is_event flags for a node."""
    if tags_map is None:
        tags_map = get_node_tags_map()
    tags = tags_map.get(name, set())
    return {f'is_{tag}': tag in tags for tag in NODE_TAGS}


def set_node_tag(name, tag, enabled):
    """Add or remove an infrastructure tag on a node."""
    if tag not in NODE_TAGS:
        raise ValueError(f"Unknown tag: {tag}")
    node_name = (name or '').lower()
    with get_connection() as conn:
        cursor = conn.cursor()
        if enabled:
            cursor.execute('''
                INSERT INTO node_tags (node_name, tag, tagged_at)
                VALUES (?, ?, ?)
                ON CONFLICT(node_name, tag) DO UPDATE SET tagged_at = excluded.tagged_at
            ''', (node_name, tag, local_timestamp()))
        else:
            cursor.execute('DELETE FROM node_tags WHERE node_name = ? AND tag = ?', (node_name, tag))
    return node_tag_flags(node_name)


# ============ Node Layout Operations ============

def save_node_positions(positions):
    """Upsert saved graph positions from a {node_name: {x, y}} mapping.

    Positions for nodes not in the mapping are preserved, so saving while a
    display filter hides part of the graph does not discard the hidden nodes'
    layout. Entries without valid numeric x/y are skipped. Returns the number
    of positions saved.
    """
    now = local_timestamp()
    rows = []
    for name, pos in (positions or {}).items():
        if not name or not isinstance(pos, dict):
            continue
        try:
            rows.append((str(name).lower(), float(pos['x']), float(pos['y']), now))
        except (KeyError, TypeError, ValueError):
            continue

    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.executemany('''
            INSERT INTO node_positions (node_name, x, y, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(node_name) DO UPDATE SET
                x = excluded.x,
                y = excluded.y,
                updated_at = excluded.updated_at
        ''', rows)
    return len(rows)


def get_node_positions():
    """Get the saved graph layout as {node_name: {x, y}}."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT node_name, x, y FROM node_positions')
        return {row['node_name']: {'x': row['x'], 'y': row['y']} for row in cursor.fetchall()}


def clear_node_positions():
    """Delete the saved graph layout."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('DELETE FROM node_positions')


# ============ Event Operations ============

# Event types
EVENT_NODE_DISCOVERED = 'node_discovered'
EVENT_NODE_OFFLINE = 'node_offline'
EVENT_NODE_ONLINE = 'node_online'
EVENT_NODE_DEGRADED = 'node_degraded'
EVENT_LINK_NEW = 'link_new'
EVENT_LINK_DROPPED = 'link_dropped'
EVENT_LINK_REMOVED = 'link_removed'
EVENT_LINK_RESTORED = 'link_restored'
EVENT_FREQUENCY_CHANGE = 'frequency_change'
EVENT_LINK_BLOCKED = 'link_blocked'
EVENT_LINK_UNBLOCKED = 'link_unblocked'
EVENT_NODE_REBOOT = 'node_reboot'
EVENT_GATEWAY_LOST = 'gateway_lost'
EVENT_RADIO_CONFIG_CHANGE = 'radio_config_change'
EVENT_GATEWAY_RESTORED = 'gateway_restored'
EVENT_SCAN_INCOMPLETE = 'scan_incomplete'
EVENT_SCAN_COMPLETE_AGAIN = 'scan_complete_again'
EVENT_FIRMWARE_CHANGE = 'firmware_change'
# Link Watch (link_watch.py) transitions
EVENT_NOISE_JUMP = 'noise_jump'
EVENT_NOISE_CLEARED = 'noise_cleared'
EVENT_ONE_WAY_LINK = 'one_way_link'
EVENT_ONE_WAY_LINK_CLEARED = 'one_way_link_cleared'
# Maintenance windows (maintenance.py)
EVENT_MAINTENANCE_SCHEDULED = 'maintenance_scheduled'
EVENT_MAINTENANCE_STARTED = 'maintenance_started'
EVENT_MAINTENANCE_ENDED = 'maintenance_ended'
# Route Watch (route_watch.py) transitions
EVENT_ROUTE_CHANGED = 'route_changed'
EVENT_ROUTE_DETOUR = 'route_detour'
EVENT_ROUTE_RESTORED = 'route_restored'
EVENT_ROUTE_FLAPPING = 'route_flapping'
EVENT_ROUTE_STEADY = 'route_steady'


def trim_connectivity_log(days=None):
    """Trim file-based connectivity log entries older than the retention window."""
    retention_days = days if days is not None else config.CONNECTIVITY_LOG_RETENTION_DAYS
    cutoff = datetime.now() - timedelta(days=retention_days)
    path = config.CONNECTIVITY_LOG_PATH

    try:
        with open(path, 'r', encoding='utf-8') as log_file:
            lines = log_file.readlines()
    except FileNotFoundError:
        return 0
    except OSError:
        return 0

    kept_lines = []
    removed = 0
    for line in lines:
        timestamp = line[:19]
        parsed = _parse_local_timestamp(timestamp)
        if parsed is None or parsed >= cutoff:
            kept_lines.append(line)
        else:
            removed += 1

    if removed:
        try:
            with open(path, 'w', encoding='utf-8') as log_file:
                log_file.writelines(kept_lines)
        except OSError:
            return 0

    return removed


def append_connectivity_log(timestamp, event_type, node_name=None, details=None, severity='info'):
    """Append a connectivity event to the file-based log."""
    node = node_name or ''
    message = details or ''
    line = f"{timestamp}\t{severity}\t{event_type}\t{node}\t{message}\n"
    try:
        with open(config.CONNECTIVITY_LOG_PATH, 'a', encoding='utf-8') as log_file:
            log_file.write(line)
    except OSError:
        return False
    return True


# ---- event listeners (notifications) ----
# Callables registered here receive each logged event as a dict after it is
# committed. They must not block; failures are swallowed so logging never
# breaks because of a listener. notify.install() registers one.
_event_listeners = []


def add_event_listener(listener):
    if listener not in _event_listeners:
        _event_listeners.append(listener)


def _notify_event_listeners(event):
    for listener in list(_event_listeners):
        try:
            listener(event)
        except Exception as exc:
            import logging
            logging.getLogger(__name__).warning("Event listener failed: %s", type(exc).__name__)
# ---- end event listeners ----


def log_event(event_type, node_name=None, details=None, severity='info'):
    """Log an event to the database"""
    now = local_timestamp()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO events (timestamp, event_type, node_name, details, severity)
            VALUES (?, ?, ?, ?, ?)
        ''', (now, event_type, node_name, details, severity))
        append_connectivity_log(now, event_type, node_name, details, severity)
        event_id = cursor.lastrowid
    if _event_listeners:
        _notify_event_listeners({'id': event_id, 'timestamp': now, 'event_type': event_type,
                                 'node_name': node_name, 'details': details, 'severity': severity})
    return event_id


def get_events(limit=100, offset=0, event_types=None):
    """Get recent events, optionally filtered by type"""
    with get_connection() as conn:
        cursor = conn.cursor()
        if event_types:
            placeholders = ','.join('?' * len(event_types))
            cursor.execute(f'''
                SELECT * FROM events
                WHERE event_type IN ({placeholders})
                ORDER BY timestamp DESC
                LIMIT ? OFFSET ?
            ''', (*event_types, limit, offset))
        else:
            cursor.execute('''
                SELECT * FROM events
                ORDER BY timestamp DESC
                LIMIT ? OFFSET ?
            ''', (limit, offset))
        return [dict(row) for row in cursor.fetchall()]


def get_events_since(timestamp):
    """Get events since a given timestamp"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT * FROM events
            WHERE timestamp > ?
            ORDER BY timestamp ASC
        ''', (timestamp,))
        return [dict(row) for row in cursor.fetchall()]


def clear_old_events(days=30):
    """Remove events older than specified days"""
    cutoff = (datetime.now() - timedelta(days=days)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('DELETE FROM events WHERE timestamp < ?', (cutoff,))
        return cursor.rowcount


# ============ Link History Operations (RF Stats) ============

def lqm_history_fields(raw_tracker):
    """Pull the LQM diagnostic fields out of a raw tracker JSON string."""
    try:
        tracker = json.loads(raw_tracker) if raw_tracker else None
    except (TypeError, ValueError):
        tracker = None
    if not isinstance(tracker, dict):
        return {col: None for col, _ in LQM_TRACKER_KEYS}
    fields = {}
    for col, key in LQM_TRACKER_KEYS:
        value = tracker.get(key)
        if isinstance(value, bool):
            value = 1 if value else 0
        fields[col] = value if isinstance(value, (int, float)) else None
    return fields


def insert_link_history(source_node, target_node, link_type, quality=None, snr=None,
                        ping_min=None, ping_avg=None, ping_max=None, ping_loss=None,
                        jitter=None, throughput_tx=None, throughput_rx=None,
                        rev_snr=None, blocked=None, blocked_reason=None,
                        raw_tracker=None, sample_type='scan'):
    """Insert a new link history record"""
    now = local_timestamp()
    blocked_int = None if blocked is None else (1 if blocked else 0)
    lqm = lqm_history_fields(raw_tracker)
    lqm_cols = list(lqm)
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(f'''
            INSERT INTO link_history (timestamp, source_node, target_node, link_type,
                                     quality, snr, ping_min, ping_avg, ping_max, ping_loss,
                                     jitter, throughput_tx, throughput_rx,
                                     rev_snr, blocked, blocked_reason, raw_tracker, sample_type,
                                     {", ".join(lqm_cols)})
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?{", ?" * len(lqm_cols)})
        ''', (now, source_node, target_node, link_type, quality, snr,
              ping_min, ping_avg, ping_max, ping_loss, jitter, throughput_tx, throughput_rx,
              rev_snr, blocked_int, blocked_reason, raw_tracker, sample_type,
              *[lqm[c] for c in lqm_cols]))
        return cursor.lastrowid


def get_link_history(source_node, target_node, hours=24, limit=2000):
    """Get history for a specific link within the time range.

    Returns the newest `limit` samples, plus every throughput sample in the
    window: iperf results are sparse (one per test) and high-rate incident
    samples would otherwise push them out of the limit.
    """
    cutoff = (datetime.now() - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT * FROM link_history
            WHERE source_node = ? AND target_node = ?
            AND timestamp > ?
            AND (
                id IN (
                    SELECT id FROM link_history
                    WHERE source_node = ? AND target_node = ?
                    AND timestamp > ?
                    ORDER BY timestamp DESC
                    LIMIT ?
                )
                OR throughput_tx IS NOT NULL
                OR throughput_rx IS NOT NULL
            )
            ORDER BY timestamp ASC
        ''', (source_node, target_node, cutoff,
              source_node, target_node, cutoff, limit))
        return [dict(row) for row in cursor.fetchall()]


def get_all_rf_links_history(hours=24):
    """Get recent history for all RF links"""
    cutoff = (datetime.now() - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT * FROM link_history
            WHERE link_type = 'RF'
            AND timestamp > ?
            ORDER BY source_node, target_node, timestamp ASC
        ''', (cutoff,))
        return [dict(row) for row in cursor.fetchall()]


def get_rf_links():
    """Get all active RF-type links"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT * FROM links
            WHERE link_type = 'RF'
            AND status != 'removed'
            ORDER BY source_node, target_node
        ''')
        return [dict(row) for row in cursor.fetchall()]


def get_rf_links_with_latest_stats():
    """Get RF links with their most recent ping and throughput stats.

    Ping and throughput are written to link_history by separate probes, while
    every scan inserts a fresh row with NULL ping/throughput. Joining only the
    latest row would clear the display on each scan, so we independently pick the
    most recent non-null ping and non-null throughput per link.
    """
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT l.*,
                   p.ping_min, p.ping_avg, p.ping_max, p.ping_loss, p.jitter,
                   p.timestamp as last_ping_time,
                   t.throughput_tx, t.throughput_rx,
                   t.timestamp as last_throughput_time
            FROM links l
            LEFT JOIN (
                SELECT source_node, target_node, ping_min, ping_avg, ping_max,
                       ping_loss, jitter, timestamp,
                       ROW_NUMBER() OVER (PARTITION BY source_node, target_node
                                          ORDER BY timestamp DESC) as rn
                FROM link_history
                WHERE ping_avg IS NOT NULL
            ) p ON l.source_node = p.source_node
                AND l.target_node = p.target_node
                AND p.rn = 1
            LEFT JOIN (
                SELECT source_node, target_node, throughput_tx, throughput_rx,
                       timestamp,
                       ROW_NUMBER() OVER (PARTITION BY source_node, target_node
                                          ORDER BY timestamp DESC) as rn
                FROM link_history
                WHERE throughput_tx IS NOT NULL
            ) t ON l.source_node = t.source_node
                AND l.target_node = t.target_node
                AND t.rn = 1
            WHERE l.link_type = 'RF'
            AND l.status != 'removed'
            ORDER BY l.source_node, l.target_node
        ''')
        return [dict(row) for row in cursor.fetchall()]


def clear_link_ping_throughput(links=None):
    """Null out ping and throughput columns in link_history so the overview
    table stops showing stale values. If `links` (a list of (source, target)
    tuples) is given, only those links are cleared; otherwise all rows are."""
    with get_connection() as conn:
        cursor = conn.cursor()
        if not links:
            cursor.execute('''
                UPDATE link_history
                SET ping_min = NULL, ping_avg = NULL, ping_max = NULL,
                    ping_loss = NULL, jitter = NULL,
                    throughput_tx = NULL, throughput_rx = NULL
            ''')
            return cursor.rowcount
        placeholders = ','.join('?,?' for _ in links)
        flat = []
        for src, tgt in links:
            flat.extend([src, tgt])
        cursor.execute(f'''
            UPDATE link_history
            SET ping_min = NULL, ping_avg = NULL, ping_max = NULL,
                ping_loss = NULL, jitter = NULL,
                throughput_tx = NULL, throughput_rx = NULL
            WHERE (source_node, target_node) IN ({placeholders})
        ''', flat)
        return cursor.rowcount


def get_latest_link_stats(source_node, target_node):
    """Get the most recent stats for a specific link"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT * FROM link_history
            WHERE source_node = ? AND target_node = ?
            ORDER BY timestamp DESC
            LIMIT 1
        ''', (source_node, target_node))
        row = cursor.fetchone()
        return dict(row) if row else None


def cleanup_link_history(hours=24):
    """Remove link history records older than specified hours"""
    cutoff = (datetime.now() - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('DELETE FROM link_history WHERE timestamp < ?', (cutoff,))
        return cursor.rowcount


def strip_old_raw_trackers(hours=24):
    """Null out raw_tracker blobs older than `hours`; the promoted columns stay."""
    cutoff = (datetime.now() - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            'UPDATE link_history SET raw_tracker = NULL WHERE timestamp < ? AND raw_tracker IS NOT NULL',
            (cutoff,))
        return cursor.rowcount


def update_link_history_ping(source_node, target_node, ping_min, ping_avg, ping_max, ping_loss,
                             jitter=None):
    """Update the most recent history record with ping data, or insert new if none recent"""
    now = local_timestamp()
    # Check if there's a recent record (within last 2 minutes) to update
    cutoff = (datetime.now() - timedelta(minutes=2)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT id FROM link_history
            WHERE source_node = ? AND target_node = ?
            AND timestamp > ?
            AND ping_avg IS NULL
            ORDER BY timestamp DESC
            LIMIT 1
        ''', (source_node, target_node, cutoff))
        row = cursor.fetchone()

        if row:
            # Update existing record
            cursor.execute('''
                UPDATE link_history
                SET ping_min = ?, ping_avg = ?, ping_max = ?, ping_loss = ?, jitter = ?
                WHERE id = ?
            ''', (ping_min, ping_avg, ping_max, ping_loss, jitter, row['id']))
        else:
            # Get link info for new record
            cursor.execute('''
                SELECT link_type, quality, snr FROM links
                WHERE source_node = ? AND target_node = ?
            ''', (source_node, target_node))
            link = cursor.fetchone()
            if link:
                cursor.execute('''
                    INSERT INTO link_history (timestamp, source_node, target_node, link_type,
                                             quality, snr, ping_min, ping_avg, ping_max, ping_loss,
                                             jitter)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''', (now, source_node, target_node, link['link_type'],
                      link['quality'], link['snr'], ping_min, ping_avg, ping_max, ping_loss,
                      jitter))


def update_link_history_throughput(source_node, target_node, throughput_tx, throughput_rx):
    """Update the most recent history record with throughput data, or insert new if none recent"""
    now = local_timestamp()
    # Check if there's a recent record (within last 2 minutes) to update
    cutoff = (datetime.now() - timedelta(minutes=2)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT id FROM link_history
            WHERE source_node = ? AND target_node = ?
            AND timestamp > ?
            AND throughput_tx IS NULL
            ORDER BY timestamp DESC
            LIMIT 1
        ''', (source_node, target_node, cutoff))
        row = cursor.fetchone()

        if row:
            # Update existing record
            cursor.execute('''
                UPDATE link_history
                SET throughput_tx = ?, throughput_rx = ?
                WHERE id = ?
            ''', (throughput_tx, throughput_rx, row['id']))
        else:
            # Get link info for new record
            cursor.execute('''
                SELECT link_type, quality, snr FROM links
                WHERE source_node = ? AND target_node = ?
            ''', (source_node, target_node))
            link = cursor.fetchone()
            if link:
                cursor.execute('''
                    INSERT INTO link_history (timestamp, source_node, target_node, link_type,
                                             quality, snr, throughput_tx, throughput_rx)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ''', (now, source_node, target_node, link['link_type'],
                      link['quality'], link['snr'], throughput_tx, throughput_rx))


# ============ Node Health Time Series ============

def _coalesce_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def update_node_health(name, health=None, reachable=True, degraded=False, response_ms=None,
                       fail_reason=None, reported_by=None, via_link_type=None):
    """Store a node-health sample and detect reboots.

    Updates the latest health columns on ``nodes`` and appends a row to
    ``node_health_history``. Returns a dict describing a detected reboot
    (or None) by comparing the new uptime against the previously stored value.
    """
    health = health or {}
    now = local_timestamp()
    new_uptime = health.get('uptime_seconds')
    reboot = None

    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT uptime_seconds FROM nodes WHERE name = ?', (name,))
        row = cursor.fetchone()
        prior_uptime = row['uptime_seconds'] if row else None

        # A reboot shows up as uptime going backwards. Allow a little slack for
        # clock jitter / rounding so we do not false-positive on small dips.
        if (prior_uptime is not None and new_uptime is not None
                and new_uptime + 30 < prior_uptime):
            reboot = {'prior_uptime_seconds': prior_uptime, 'uptime_seconds': new_uptime}

        if reachable:
            cursor.execute('''
                UPDATE nodes SET
                    uptime = COALESCE(?, uptime),
                    uptime_seconds = COALESCE(?, uptime_seconds),
                    load1 = COALESCE(?, load1),
                    load5 = COALESCE(?, load5),
                    load15 = COALESCE(?, load15),
                    mem_free = COALESCE(?, mem_free),
                    mem_total = COALESCE(?, mem_total),
                    channel_busy = COALESCE(?, channel_busy)
                WHERE name = ?
            ''', (health.get('uptime'), new_uptime, health.get('load1'),
                  health.get('load5'), health.get('load15'), health.get('mem_free'),
                  health.get('mem_total'), health.get('channel_busy'), name))

        cursor.execute('''
            INSERT INTO node_health_history (timestamp, node_name, reachable, degraded,
                                             response_ms, uptime_seconds, load1, load5,
                                             load15, mem_free, mem_total, channel_busy,
                                             fail_reason, reported_by, via_link_type)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (now, name, 1 if reachable else 0, 1 if degraded else 0, response_ms,
              new_uptime, health.get('load1'), health.get('load5'), health.get('load15'),
              health.get('mem_free'), health.get('mem_total'), health.get('channel_busy'),
              fail_reason, reported_by, via_link_type))

    return reboot


def get_node_health_history(name, hours=24):
    """Get the node health time series for a node within the window."""
    cutoff = (datetime.now() - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT * FROM node_health_history
            WHERE node_name = ? AND timestamp > ?
            ORDER BY timestamp ASC, id ASC
        ''', (name, cutoff))
        return [dict(row) for row in cursor.fetchall()]


def get_last_reachable(node_name):
    """Return the most recent timestamp this scanner reached the node, or None."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT MAX(timestamp) AS ts FROM node_health_history
            WHERE node_name = ? AND reachable = 1
        ''', (node_name,))
        row = cursor.fetchone()
        return row['ts'] if row and row['ts'] else None


def was_reachable_within(node_name, seconds):
    """Whether this scanner reached the node within the last `seconds`.

    Distinguishes a real peer flap (source node reachable, but it reports a peer
    down) from the scanner merely losing its path to the source node.
    """
    last = get_last_reachable(node_name)
    if not last:
        return False
    last_dt = _parse_local_timestamp(last)
    if last_dt is None:
        return False
    return (datetime.now() - last_dt).total_seconds() <= seconds


def record_mesh_probe(node_name, prober, reachable, response_ms=None):
    """Record a neighbor-relayed reachability probe as a node_health_history row.

    ``prober`` is the neighbor that did the pinging (stored in ``probe_via``).
    This is distinct from a direct scanner poll (probe_via NULL).
    """
    now = local_timestamp()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO node_health_history (timestamp, node_name, reachable, degraded,
                                             response_ms, probe_via)
            VALUES (?, ?, ?, 0, ?, ?)
        ''', (now, node_name, 1 if reachable else 0, response_ms, prober))
        return cursor.lastrowid


def get_recent_mesh_probes(within_seconds):
    """Latest neighbor-relayed probe per node within the window.

    Returns {node_name: {'reachable': bool, 'prober': str, 'timestamp': str}}.
    """
    cutoff = (datetime.now() - timedelta(seconds=within_seconds)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT node_name, reachable, probe_via, timestamp
            FROM node_health_history
            WHERE probe_via IS NOT NULL AND timestamp > ?
            ORDER BY timestamp ASC, id ASC
        ''', (cutoff,))
        latest = {}
        for row in cursor.fetchall():
            latest[row['node_name']] = {
                'reachable': bool(row['reachable']),
                'prober': row['probe_via'],
                'timestamp': row['timestamp'],
            }
        return latest


def get_recently_answered(within_seconds):
    """Names that answered a scanner poll or a neighbor mesh probe within the window."""
    cutoff = (datetime.now() - timedelta(seconds=within_seconds)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        rows = conn.execute('''
            SELECT DISTINCT node_name FROM node_health_history
            WHERE reachable = 1 AND timestamp > ?
        ''', (cutoff,)).fetchall()
        return {row['node_name'] for row in rows}


def get_via_mesh_candidates(cooldown_seconds, limit):
    """Nodes the scanner can't poll but a reachable neighbor reports a live link to.

    Returns up to ``limit`` dicts {node, neighbor, neighbor_ip, target_ip},
    skipping nodes probed within ``cooldown_seconds``. The neighbor is an active
    node (recently polled) with a 'good' link to the candidate.
    """
    cutoff = (datetime.now() - timedelta(seconds=cooldown_seconds)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        cursor = conn.cursor()
        # Active nodes (recently polled) with their IP, for choosing a prober.
        cursor.execute("SELECT name, ip FROM nodes WHERE is_active = 1")
        active = {row['name']: row['ip'] for row in cursor.fetchall()}
        # Recently probed nodes to skip (cooldown).
        cursor.execute('''
            SELECT node_name, MAX(timestamp) AS ts FROM node_health_history
            WHERE probe_via IS NOT NULL GROUP BY node_name
        ''')
        recently_probed = {row['node_name'] for row in cursor.fetchall()
                           if row['ts'] and row['ts'] > cutoff}

        cursor.execute('''
            SELECT source_node, target_node, canonical_ip
            FROM links
            WHERE status = 'good'
        ''')
        candidates = {}
        for row in cursor.fetchall():
            src, tgt = row['source_node'], row['target_node']
            # The candidate is whichever end is NOT active; the prober is the active end.
            if src in active and tgt not in active:
                cand, neighbor = tgt, src
            elif tgt in active and src not in active:
                cand, neighbor = src, tgt
            else:
                continue
            if cand in recently_probed or cand in candidates:
                continue
            target_ip = get_node(cand)
            candidates[cand] = {
                'node': cand,
                'neighbor': neighbor,
                'neighbor_ip': active.get(neighbor),
                'target_ip': row['canonical_ip'] or (target_ip.get('ip') if target_ip else None),
            }
            if len(candidates) >= limit:
                break
        return list(candidates.values())


def get_reach_status_map(names):
    """Per-node reachability for the given names (the single source of truth used
    by both the network graph and the node detail page).

    Returns {name: {'reach_status', 'mesh_probe_status', 'mesh_prober'}} where
    reach_status is polled / via_mesh / down / link_only. A node the scanner
    can't poll is via_mesh when a recently-polled neighbor reports a live link to
    it, unless a neighbor probe FAILED (hears RF but can't route), which escalates
    it to down.
    """
    wanted = {(n or '').lower() for n in names}
    if not wanted:
        return {}
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT name, is_active FROM nodes")
        rows = cursor.fetchall()
        all_node_names = {r['name'] for r in rows}
        active = {r['name'] for r in rows if r['is_active'] == 1}
        cursor.execute("SELECT source_node, target_node FROM links WHERE status = 'good'")
        good = cursor.fetchall()

    seen_by_active = set()
    for r in good:
        if r['source_node'] in active:
            seen_by_active.add(r['target_node'])
        if r['target_node'] in active:
            seen_by_active.add(r['source_node'])

    mesh_probes = get_recent_mesh_probes(config.MESH_PROBE_FRESH_SECONDS)

    result = {}
    for name in wanted:
        probe = mesh_probes.get(name)
        if probe:
            mps = 'confirmed' if probe['reachable'] else 'failed'
            prober = probe['prober']
        else:
            mps, prober = 'none', None
        if name not in all_node_names:
            rs = 'link_only'
        elif name in active:
            rs = 'polled'
        elif name in seen_by_active:
            rs = 'down' if mps == 'failed' else 'via_mesh'
        else:
            rs = 'down'
        result[name] = {'reach_status': rs, 'mesh_probe_status': mps, 'mesh_prober': prober}
    return result


def get_ip_name_map():
    """Map known IP addresses to AREDN node names (for traceroute hop labels).

    Combines polled node IPs with neighbor-reported canonical IPs so traceroute
    hops shown only as IPs can be labeled with the node name we know.
    """
    mapping = {}
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT name, ip FROM nodes WHERE ip IS NOT NULL AND ip != ''")
        for row in cursor.fetchall():
            mapping[row['ip']] = row['name']
        cursor.execute("SELECT target_node, canonical_ip FROM links WHERE canonical_ip IS NOT NULL AND canonical_ip != ''")
        for row in cursor.fetchall():
            mapping.setdefault(row['canonical_ip'], row['target_node'])
    return mapping


def cleanup_node_health(hours):
    """Remove node health samples older than the retention window."""
    cutoff = (datetime.now() - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('DELETE FROM node_health_history WHERE timestamp < ?', (cutoff,))
        return cursor.rowcount


# ============ Link State Log & Flap Reporting ============

def log_link_state(source_node, target_node, state, link_type=None, quality=None,
                   snr=None, rev_snr=None, blocked_reason=None, detail=None,
                   origin='node_reported'):
    """Record a single link state transition.

    ``state``: up/down/blocked/unblocked, plus scanner_unreachable (the scanner
    lost its path to the source node, so we cannot speak to the peer link).
    ``origin``: node_reported (a polled node's own LQM) vs scanner_inferred
    (our scanner inferred it without the node confirming).
    """
    now = local_timestamp()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO link_state_log (timestamp, source_node, target_node, link_type,
                                        state, quality, snr, rev_snr, blocked_reason, detail, origin)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (now, source_node, target_node, link_type, state, quality,
              str(snr) if snr is not None else None,
              str(rev_snr) if rev_snr is not None else None,
              blocked_reason, detail, origin))
        return cursor.lastrowid


def cleanup_link_state_log(days):
    """Remove link state-log rows older than the retention window."""
    cutoff = (datetime.now() - timedelta(days=days)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('DELETE FROM link_state_log WHERE timestamp < ?', (cutoff,))
        return cursor.rowcount


def get_link_flap_report(hours=24, node=None, min_transitions=1):
    """Summarize link flapping over a window from the structured state log.

    Returns one row per directional link with transition counts and the most
    common block reason, ordered by total transitions (flappiest first).

    ``flaps_per_hour`` counts only node-reported peer downs. Scanner-inferred
    downs (we couldn't reach the source node) are reported separately as
    ``scanner_unreachable``/``inferred_downs`` and are NOT peer flaps.
    """
    cutoff = (datetime.now() - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')
    params = [cutoff]
    node_filter = ''
    if node:
        node_filter = 'AND (source_node = ? OR target_node = ?)'
        params.extend([node, node])

    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(f'''
            SELECT source_node, target_node, link_type,
                   COUNT(*) AS transitions,
                   SUM(CASE WHEN state = 'down' THEN 1 ELSE 0 END) AS downs,
                   SUM(CASE WHEN state = 'down' AND origin = 'node_reported' THEN 1 ELSE 0 END) AS node_reported_downs,
                   SUM(CASE WHEN state = 'down' AND origin = 'scanner_inferred' THEN 1 ELSE 0 END) AS inferred_downs,
                   SUM(CASE WHEN state = 'scanner_unreachable' THEN 1 ELSE 0 END) AS scanner_unreachable,
                   SUM(CASE WHEN state = 'up' THEN 1 ELSE 0 END) AS ups,
                   SUM(CASE WHEN state = 'blocked' THEN 1 ELSE 0 END) AS blocks,
                   SUM(CASE WHEN state = 'unblocked' THEN 1 ELSE 0 END) AS unblocks,
                   MAX(timestamp) AS last_change
            FROM link_state_log
            WHERE timestamp > ? {node_filter}
            GROUP BY source_node, target_node, link_type
            HAVING transitions >= ?
            ORDER BY transitions DESC
        ''', (*params, min_transitions))
        rows = [dict(row) for row in cursor.fetchall()]

        # Attach the dominant block reason per pair for quick root-cause hints.
        for row in rows:
            cursor.execute('''
                SELECT blocked_reason, COUNT(*) AS n
                FROM link_state_log
                WHERE timestamp > ? AND source_node = ? AND target_node = ?
                AND blocked_reason IS NOT NULL AND blocked_reason != ''
                GROUP BY blocked_reason
                ORDER BY n DESC
                LIMIT 1
            ''', (cutoff, row['source_node'], row['target_node']))
            reason = cursor.fetchone()
            row['top_block_reason'] = reason['blocked_reason'] if reason else None
            window_hours = max(hours, 1)
            # Peer flaps/hr = node-reported downs only.
            row['flaps_per_hour'] = round(row['node_reported_downs'] / window_hours, 3)
            row['inferred_flaps_per_hour'] = round(row['inferred_downs'] / window_hours, 3)

        return rows


def get_pair_flap_summary(node_a, node_b, hours=24):
    """Summarize state transitions for a peer pair across both directions."""
    cutoff = (datetime.now() - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT
                COUNT(*) AS transitions,
                SUM(CASE WHEN state = 'down' THEN 1 ELSE 0 END) AS downs,
                SUM(CASE WHEN state = 'down' AND origin = 'node_reported' THEN 1 ELSE 0 END) AS node_reported_downs,
                SUM(CASE WHEN state = 'down' AND origin = 'scanner_inferred' THEN 1 ELSE 0 END) AS inferred_downs,
                SUM(CASE WHEN state = 'scanner_unreachable' THEN 1 ELSE 0 END) AS scanner_unreachable,
                SUM(CASE WHEN state = 'blocked' THEN 1 ELSE 0 END) AS blocks
            FROM link_state_log
            WHERE timestamp > ?
            AND ((source_node = ? AND target_node = ?)
                 OR (source_node = ? AND target_node = ?))
        ''', (cutoff, node_a, node_b, node_b, node_a))
        row = cursor.fetchone()
        summary = {
            'transitions': row['transitions'] or 0,
            'downs': row['downs'] or 0,
            'node_reported_downs': row['node_reported_downs'] or 0,
            'inferred_downs': row['inferred_downs'] or 0,
            'scanner_unreachable': row['scanner_unreachable'] or 0,
            'blocks': row['blocks'] or 0,
            'top_block_reason': None
        }

        cursor.execute('''
            SELECT blocked_reason, COUNT(*) AS n
            FROM link_state_log
            WHERE timestamp > ?
            AND ((source_node = ? AND target_node = ?)
                 OR (source_node = ? AND target_node = ?))
            AND blocked_reason IS NOT NULL AND blocked_reason != ''
            GROUP BY blocked_reason
            ORDER BY n DESC
            LIMIT 1
        ''', (cutoff, node_a, node_b, node_b, node_a))
        reason = cursor.fetchone()
        if reason:
            summary['top_block_reason'] = reason['blocked_reason']
        return summary


def get_incident_samples(node_name, hours=24, limit=2000):
    """Return high-rate incident-mode probe samples involving a node.

    Rows are directional (source -> target), so forward/reverse latency can be
    compared by the UI to isolate which direction is failing.
    """
    cutoff = (datetime.now() - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT timestamp, source_node, target_node, ping_avg, ping_min,
                   ping_max, ping_loss, jitter
            FROM link_history
            WHERE sample_type = 'incident'
            AND (source_node = ? OR target_node = ?)
            AND timestamp > ?
            ORDER BY timestamp ASC
            LIMIT ?
        ''', (node_name, node_name, cutoff, limit))
        return [dict(row) for row in cursor.fetchall()]


def get_link_state_log(source_node, target_node, hours=24, limit=1000):
    """Get the raw state-change log for a specific directional link."""
    cutoff = (datetime.now() - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT * FROM link_state_log
            WHERE source_node = ? AND target_node = ? AND timestamp > ?
            ORDER BY timestamp ASC
            LIMIT ?
        ''', (source_node, target_node, cutoff, limit))
        return [dict(row) for row in cursor.fetchall()]


def get_link_asymmetry_report(min_delta=3.0):
    """Surface links whose two directions disagree on signal quality.

    Uses both the within-row snr/rev_snr pair (A's RX vs B's RX as reported by
    LQM) and, when available, the reverse-direction link row. Large gaps are a
    classic flapping cause.
    """
    def _num(value):
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT source_node, target_node, link_type, quality, snr, rev_snr
            FROM links
            WHERE status != 'removed' AND link_type = 'RF'
        ''')
        rows = {(r['source_node'], r['target_node']): dict(r) for r in cursor.fetchall()}

    report = []
    for (src, tgt), row in rows.items():
        snr = _num(row.get('snr'))
        rev_snr = _num(row.get('rev_snr'))
        within_delta = abs(snr - rev_snr) if snr is not None and rev_snr is not None else None

        reverse = rows.get((tgt, src))
        cross_delta = None
        if reverse is not None:
            rev_local = _num(reverse.get('snr'))
            if snr is not None and rev_local is not None:
                cross_delta = abs(snr - rev_local)

        deltas = [d for d in (within_delta, cross_delta) if d is not None]
        if not deltas or max(deltas) < min_delta:
            continue

        report.append({
            'source_node': src,
            'target_node': tgt,
            'snr': snr,
            'rev_snr': rev_snr,
            'within_row_delta': within_delta,
            'cross_direction_delta': cross_delta,
            'max_delta': max(deltas),
        })

    report.sort(key=lambda item: item['max_delta'], reverse=True)
    return report


# ============ Mesh Health Check aggregates ============

def get_link_ping_aggregates(hours=24):
    """Per directional link ping summary over a window (mesh health check)."""
    cutoff = (datetime.now() - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT source_node, target_node,
                   COUNT(*) AS samples,
                   AVG(ping_avg) AS latency_avg,
                   MAX(ping_max) AS latency_max,
                   AVG(ping_loss) AS loss_avg,
                   MAX(ping_loss) AS loss_max,
                   SUM(CASE WHEN ping_loss >= 100 THEN 1 ELSE 0 END) AS total_loss_samples,
                   AVG(jitter) AS jitter_avg,
                   MAX(timestamp) AS last_sample
            FROM link_history
            WHERE timestamp > ? AND (ping_avg IS NOT NULL OR ping_loss IS NOT NULL)
            GROUP BY source_node, target_node
        ''', (cutoff,))
        return [dict(row) for row in cursor.fetchall()]


def get_link_snr_spread(hours=24):
    """Per directional RF link SNR/quality min/max/avg over a window."""
    cutoff = (datetime.now() - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT source_node, target_node,
                   COUNT(*) AS samples,
                   MIN(CAST(snr AS REAL)) AS snr_min,
                   MAX(CAST(snr AS REAL)) AS snr_max,
                   AVG(CAST(snr AS REAL)) AS snr_avg,
                   MIN(quality) AS quality_min,
                   AVG(quality) AS quality_avg
            FROM link_history
            WHERE timestamp > ? AND snr IS NOT NULL AND snr != ''
            GROUP BY source_node, target_node
        ''', (cutoff,))
        return [dict(row) for row in cursor.fetchall()]


def get_node_health_aggregates(hours=24):
    """Per-node poll reliability summary over a window (mesh health check)."""
    cutoff = (datetime.now() - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT node_name,
                   COUNT(*) AS samples,
                   SUM(CASE WHEN reachable = 0 THEN 1 ELSE 0 END) AS unreachable,
                   SUM(CASE WHEN degraded = 1 THEN 1 ELSE 0 END) AS degraded,
                   AVG(response_ms) AS response_ms_avg,
                   MAX(load1) AS load1_max
            FROM node_health_history
            WHERE timestamp > ? AND probe_via IS NULL
            GROUP BY node_name
        ''', (cutoff,))
        return {row['node_name']: dict(row) for row in cursor.fetchall()}


def get_event_counts(event_type, hours=24):
    """Count events of one type per node over a window."""
    cutoff = (datetime.now() - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT node_name, COUNT(*) AS n FROM events
            WHERE event_type = ? AND timestamp > ? AND node_name IS NOT NULL
            GROUP BY node_name
        ''', (event_type, cutoff))
        return {row['node_name']: row['n'] for row in cursor.fetchall()}


def get_recent_voip_tests(hours=24):
    """On-demand VOIP call tests run within the window."""
    cutoff = (datetime.now() - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT source_node, target_node, codec, ran_at, mos, mos_label,
                   latency_ms, jitter_ms, loss_pct, worst_segment, mtu_warning
            FROM voip_test_results WHERE ran_at > ?
            ORDER BY mos ASC
        ''', (cutoff,))
        return [dict(row) for row in cursor.fetchall()]


def get_recent_voip_session_quality(hours=24):
    """Per streamed VoIP session: sample count by severity within the window."""
    cutoff = (datetime.now() - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT s.id, s.mode, s.source, s.target, s.remote_host, s.started_at,
                   COUNT(v.id) AS samples,
                   SUM(CASE WHEN v.severity = 'BAD' THEN 1 ELSE 0 END) AS bad,
                   SUM(CASE WHEN v.severity = 'WARN' THEN 1 ELSE 0 END) AS warn,
                   SUM(CASE WHEN v.route_changed = 1 THEN 1 ELSE 0 END) AS route_changes,
                   MAX(v.fwd_loss) AS fwd_loss_max, MAX(v.rev_loss) AS rev_loss_max
            FROM voip_sessions s
            JOIN voip_samples v ON v.session_id = s.id
            WHERE s.started_at > ?
            GROUP BY s.id
        ''', (cutoff,))
        return [dict(row) for row in cursor.fetchall()]


# ============ Utility Functions ============

def get_link_color(link):
    """Determine link color based on quality, status, and link type"""
    link_type = link.get('link_type', '').upper()

    # Dropped links are always red
    if link.get('status') == 'dropped':
        return 'red'

    # DTD links are blue while active (wired connections)
    if link_type == 'DTD':
        return 'blue'

    quality = link.get('quality', 0)

    # Tunnels and Xlinks don't have traditional quality metrics
    # If they're active (not dropped), treat them as good quality
    if link_type in ('TUN', 'TUNNEL', 'VTUN', 'WIREGUARD', 'WG', 'XLINK'):
        if quality == 0 or quality >= 100:
            return 'green'
        # Some tunnels may report actual quality - use it
        if quality > config.QUALITY_GOOD:
            return 'green'
        elif quality > config.QUALITY_POOR:
            return 'yellow'
        else:
            return 'red'

    # RF links - color based purely on quality percentage
    if quality > config.QUALITY_GOOD:  # >85%
        return 'green'
    elif quality > config.QUALITY_POOR:  # >50%
        return 'yellow'
    else:  # <=50%
        return 'red'


def get_starting_node_firmware():
    """Get the firmware version of the starting node (first active node)"""
    # Get the starting node setting
    starting_url = get_setting('starting_node', config.STARTING_NODE)
    # Extract hostname from URL
    host = starting_url.replace('http://', '').replace('https://', '').split('/')[0].split('.')[0].lower()

    with get_connection() as conn:
        cursor = conn.cursor()
        # Try to find a node that matches the starting hostname
        cursor.execute('SELECT firmware_version FROM nodes WHERE name LIKE ? AND is_active = 1', (f'%{host}%',))
        row = cursor.fetchone()
        if row:
            return row['firmware_version']

        # Fallback: get the first active node's firmware
        cursor.execute('SELECT firmware_version FROM nodes WHERE is_active = 1 ORDER BY first_seen LIMIT 1')
        row = cursor.fetchone()
        return row['firmware_version'] if row else None


def _voip_service_type(name):
    """Classify a service name as a VOIP endpoint type (mirrors get_service_icon)."""
    n = (name or '').lower()
    if 'pbx' in n or 'asterisk' in n or 'freepbx' in n:
        return 'pbx'
    if 'phone' in n or 'voip' in n or 'sip' in n or 'extension' in n or 'direct ip' in n:
        return 'phone'
    return None


def get_voip_endpoints():
    """List VOIP devices (phones/PBX) hosted on the mesh — one row per device, so
    a node with multiple VOIP services appears multiple times. Sorted by node,
    then PBX-before-phone, then device name."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT s.node_name, s.name AS service_name, s.link, s.ip AS service_ip,
                   n.ip AS node_ip, n.is_active, n.last_seen
            FROM services s
            LEFT JOIN nodes n ON n.name = s.node_name
        ''')
        endpoints = {}
        for row in cursor.fetchall():
            etype = _voip_service_type(row['service_name'])
            if not etype:
                continue
            # One row per (node, device name) so multiple devices per node are kept.
            key = (row['node_name'], (row['service_name'] or '').lower())
            if key in endpoints:
                continue
            endpoints[key] = {
                'node': row['node_name'],
                'type': etype,
                'device': row['service_name'],
                'device_ip': row['service_ip'] or row['node_ip'],
                'node_ip': row['node_ip'],
                'link': row['link'],
                'is_active': row['is_active'],
                'last_seen': row['last_seen'],
            }
        type_rank = {'pbx': 0, 'phone': 1}
        return sorted(endpoints.values(),
                      key=lambda e: (e['node'], type_rank.get(e['type'], 2), (e['device'] or '').lower()))


def get_canonical_ip_for_node(name):
    """Best routable address for a node: its br-lan IP, else a neighbor's canonical_ip."""
    node = get_node(name)
    if node and node.get('ip'):
        return node['ip']
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT canonical_ip FROM links
            WHERE target_node = ? AND canonical_ip IS NOT NULL AND canonical_ip != ''
            LIMIT 1
        ''', (name,))
        row = cursor.fetchone()
        return row['canonical_ip'] if row else None


def get_node_name_by_ip(ip):
    """Find the AREDN node name owning an IP (node br-lan IP, else canonical_ip)."""
    if not ip:
        return None
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT name FROM nodes WHERE ip = ? LIMIT 1', (ip,))
        row = cursor.fetchone()
        if row:
            return row['name']
        cursor.execute('''
            SELECT target_node FROM links
            WHERE canonical_ip = ? AND target_node IS NOT NULL LIMIT 1
        ''', (ip,))
        row = cursor.fetchone()
        return row['target_node'] if row else None


def save_voip_test(source_node, target_node, codec, result):
    """Upsert the latest VOIP test result for a pair+codec (current-state cache)."""
    import json as _json
    e2e = result.get('end_to_end') or {}
    g114 = result.get('g114') or {}
    cap = result.get('capacity') or {}
    mtu = result.get('mtu') or {}
    worst = (result.get('segments') or {}).get('worst') or {}
    now = local_timestamp()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO voip_test_results (source_node, target_node, codec, ran_at,
                mos, mos_label, latency_ms, jitter_ms, loss_pct, one_way_ms, g114_rating,
                worst_segment, worst_segment_type, capacity_mbps, max_calls,
                path_mtu, mtu_warning, result_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_node, target_node, codec) DO UPDATE SET
                ran_at=excluded.ran_at, mos=excluded.mos, mos_label=excluded.mos_label,
                latency_ms=excluded.latency_ms, jitter_ms=excluded.jitter_ms, loss_pct=excluded.loss_pct,
                one_way_ms=excluded.one_way_ms, g114_rating=excluded.g114_rating,
                worst_segment=excluded.worst_segment, worst_segment_type=excluded.worst_segment_type,
                capacity_mbps=excluded.capacity_mbps, max_calls=excluded.max_calls,
                path_mtu=excluded.path_mtu, mtu_warning=excluded.mtu_warning,
                result_json=excluded.result_json
        ''', (source_node, target_node, codec, now,
              e2e.get('mos'), e2e.get('mos_label'), e2e.get('latency_ms'),
              e2e.get('jitter_ms'), e2e.get('loss_pct'), g114.get('one_way_ms'), g114.get('rating'),
              worst.get('label'), worst.get('bucket'), cap.get('capacity_mbps'), cap.get('max_calls'),
              mtu.get('path_mtu'), 1 if mtu.get('mtu_warning') else 0,
              _json.dumps(result, default=str)))


def get_voip_test(source_node, target_node, codec):
    """Get the cached VOIP test result (full JSON) for a pair+codec, or None."""
    import json as _json
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT result_json, ran_at FROM voip_test_results
            WHERE source_node = ? AND target_node = ? AND codec = ?
        ''', (source_node, target_node, codec))
        row = cursor.fetchone()
        if not row or not row['result_json']:
            return None
        try:
            data = _json.loads(row['result_json'])
            data['ran_at'] = row['ran_at']
            return data
        except (ValueError, TypeError):
            return None


# ---- Streamed VoIP session persistence (ported from voip_diag) ----


def save_voip_session_start(mode, source, target, remote_host, pps, packet_bytes):
    """Open a new streamed session; returns its session id."""
    import datetime as _dt
    ts = _dt.datetime.now().astimezone().isoformat(timespec="milliseconds")
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO voip_sessions (mode, source, target, remote_host, pps, packet_bytes, started_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (mode, source, target, remote_host, pps, packet_bytes, ts))
        return cursor.lastrowid


def save_voip_session_finish(session_id, ended_at, report):
    """Close out a session: stamp ended_at and persist the correlation report."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('UPDATE voip_sessions SET ended_at = ?, report = ? WHERE id = ?',
                       (ended_at, report, session_id))


def save_voip_sample(session_id, sample):
    cols = ["ts", "fwd_loss", "fwd_jitter", "fwd_late",
            "rev_loss", "rev_jitter", "rev_late",
            "rtt", "rtt_jitter", "echo_loss",
            "route_asymmetric", "route_changed", "severity", "diagnosis"]
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"INSERT INTO voip_samples (session_id, {','.join(cols)}) "
            f"VALUES (?, {','.join('?' for _ in cols)})",
            [session_id] + [sample.get(c) for c in cols],
        )


def add_voip_event(session_id, tag, note=""):
    import datetime as _dt
    ts = _dt.datetime.now().astimezone().isoformat(timespec="milliseconds")
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('INSERT INTO voip_events (session_id, ts, tag, note) VALUES (?, ?, ?, ?)',
                       (session_id, ts, tag, note))


def save_voip_route(session_id, ts, direction, route, names):
    rows = []
    for h in route.get('hops') or []:
        ip = h.get('ip')
        rows.append((session_id, ts, direction, h.get('hop'), ip,
                     names.get(ip, "") if ip else "",
                     h.get('rtt_ms') if h.get('rtt_ms') is not None else h.get('ms'),
                     1 if h.get('timeout') else 0))
    if not rows:
        return
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.executemany(
            'INSERT INTO voip_routes (session_id, ts, direction, hop, ip, name, rtt_ms, timeout) '
            'VALUES (?,?,?,?,?,?,?,?)', rows)


def get_voip_samples(session_id):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM voip_samples WHERE session_id = ? ORDER BY ts', (session_id,))
        return [dict(r) for r in cursor.fetchall()]


def get_voip_events(session_id):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM voip_events WHERE session_id = ? ORDER BY ts', (session_id,))
        return [dict(r) for r in cursor.fetchall()]


def get_voip_routes(session_id):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM voip_routes WHERE session_id = ? ORDER BY ts, direction, hop',
                       (session_id,))
        return [dict(r) for r in cursor.fetchall()]


def list_voip_sessions(limit=25):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM voip_sessions ORDER BY id DESC LIMIT ?', (limit,))
        return [dict(r) for r in cursor.fetchall()]


def get_voip_session(session_id):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM voip_sessions WHERE id = ?', (session_id,))
        row = cursor.fetchone()
        return dict(row) if row else None


def get_service_icon(service_name):
    """Get icon character for a service based on its name"""
    name = service_name.lower()

    if 'phone' in name or 'voip' in name or 'sip' in name or 'extension' in name or 'direct ip' in name:
        return '\u260E'  # Phone
    if 'meshchat' in name or 'chat' in name:
        return '\u2709'  # Envelope/message
    if 'pbx' in name or 'asterisk' in name or 'freepbx' in name:
        return '\u2706'  # Telephone
    if 'camera' in name or 'cam' in name or 'video' in name or 'stream' in name:
        return '\u25CE'  # Camera/bullseye
    if 'weather' in name or 'weewx' in name:
        return '\u2600'  # Sun
    if 'winlink' in name:
        return '\u2709'  # Envelope
    if 'web' in name or 'http' in name:
        return '\u2302'  # House/web
    return '\u2022'  # Bullet point for unknown


def get_network_graph_data():
    """Get data formatted for vis.js network graph"""
    active_nodes = get_active_nodes()
    all_nodes = get_all_nodes()
    links = get_active_links()
    selected_node_names = set(get_selected_node_names())
    infra_nodes = get_infrastructure_nodes()
    scan_boundaries = get_scan_boundaries()
    tags_map = get_node_tags_map()

    # Create sets for quick lookup
    all_node_names = {n['name'] for n in all_nodes}
    active_node_names = {n['name'] for n in active_nodes}
    # Scan-boundary nodes act like supernodes here: their far-side neighbors
    # are outside the scan scope and shouldn't be drawn as inactive nodes.
    supernode_names = {n['name'] for n in active_nodes
                       if n.get('is_supernode') or n['name'] in scan_boundaries}
    active_non_supernode_names = active_node_names - supernode_names

    # Find inactive nodes that are DIRECTLY connected to active NON-SUPERNODE nodes
    # (don't show nodes that are only connected to supernodes - they're "beyond" the supernode)
    inactive_nodes_to_show = set()
    for link in links:
        source = link['source_node']
        target = link['target_node']
        # If one end is an active non-supernode and the other is not active, show the inactive one
        if source in active_non_supernode_names and target not in active_node_names:
            inactive_nodes_to_show.add(target)
        elif target in active_non_supernode_names and source not in active_node_names:
            inactive_nodes_to_show.add(source)

    # Include active nodes + inactive nodes directly connected to active nodes
    nodes = []
    nodes_to_show = set()
    for node in all_nodes:
        if node['name'] in active_node_names:
            node['is_inactive'] = False
            nodes.append(node)
            nodes_to_show.add(node['name'])
        elif node['name'] in inactive_nodes_to_show:
            # Inactive node but directly connected to an active node
            node['is_inactive'] = True
            nodes.append(node)
            nodes_to_show.add(node['name'])

    # Keep link-only endpoints visible when a scanned node reports them in LQM
    # but the scanner has not been able to poll that endpoint as a node.
    link_only_nodes = set()
    for link in links:
        source = link['source_node']
        target = link['target_node']
        if source in nodes_to_show and target not in all_node_names:
            link_only_nodes.add(target)
        elif target in nodes_to_show and source not in all_node_names:
            link_only_nodes.add(source)

    for node_name in sorted(link_only_nodes):
        reported_links = []
        for link in links:
            if link['source_node'] == node_name or link['target_node'] == node_name:
                reporter = link['target_node'] if link['source_node'] == node_name else link['source_node']
                reported_links.append({
                    'reporter': reporter,
                    'source': link['source_node'],
                    'target': link['target_node'],
                    'mac_address': link.get('mac_address'),
                    'canonical_ip': link.get('canonical_ip'),
                    'identity_status': link.get('identity_status'),
                    'routability_status': link.get('routability_status'),
                    'lqm_status_message': link.get('lqm_status_message'),
                    'signal': link.get('signal'),
                    'noise': link.get('noise'),
                    'tx_rate': link.get('tx_rate'),
                    'rx_rate': link.get('rx_rate'),
                    'link_type': link['link_type'],
                    'quality': link['quality'],
                    'snr': link.get('snr'),
                    'status': link['status'],
                    'last_seen': link['last_seen']
                })

        nodes_to_show.add(node_name)
        nodes.append({
            'name': node_name,
            'ip': None,
            'description': 'Seen as a link endpoint, but not pollable by this collector',
            'model': None,
            'firmware_version': None,
            'lat': None,
            'lon': None,
            'rf_frequency': None,
            'rf_channel': None,
            'first_seen': None,
            'last_seen': None,
            'is_active': 0,
            'is_supernode': 0,
            'is_inactive': False,
            'is_link_only': True,
            'is_selected': node_name in selected_node_names,
            'is_infrastructure': node_name in infra_nodes,
            'scan_boundary': scan_boundaries.get(node_name),
            **node_tag_flags(node_name, tags_map),
            'reported_links': reported_links
        })

    # Filter links to only include those where BOTH ends are in nodes_to_show
    links = [link for link in links if link['source_node'] in nodes_to_show and link['target_node'] in nodes_to_show]

    # Get reference firmware version
    reference_firmware = get_starting_node_firmware()

    # Per-node reachability (shared derivation, also used by the node page):
    # polled / via_mesh / down / link_only, refined by neighbor mesh probes.
    reach_map = get_reach_status_map([n['name'] for n in nodes])

    # Build node data for vis.js
    vis_nodes = []

    for node in nodes:
        link_only = node.get('is_link_only', False)
        # Coalesce with `or` rather than dict defaults: these columns can be
        # present-but-NULL, which a default argument would not catch.
        firmware = node.get('firmware_version') or ''
        firmware_mismatch = reference_firmware and firmware and firmware != reference_firmware
        rf_freq = node.get('rf_frequency', '')
        node_name = node['name']
        supernode = node.get('is_supernode', False)

        # Reachability status (shared derivation in get_reach_status_map).
        info = reach_map.get(node_name, {})
        reach_status = info.get('reach_status', 'polled')
        mesh_probe_status = info.get('mesh_probe_status', 'none')
        mesh_prober = info.get('mesh_prober')

        # Get services for this node and build icon string
        services = [] if link_only else get_node_services(node_name)
        service_icons = ' '.join([get_service_icon(s.get('name', '')) for s in services])

        # Build label with name, frequency, and service icons
        label_parts = [node_name]
        if rf_freq:
            label_parts.append(f"{rf_freq} MHz")
        if service_icons:
            label_parts.append(service_icons)
        label = '\n'.join(label_parts)

        # Build tooltip with service names
        if link_only:
            title_parts = [
                node_name,
                'Link-only endpoint',
                'Seen in a neighbor LQM table, but this collector has not polled sysinfo for it.',
                'Common causes: no routable canonical IP in LQM, depth/supernode boundary, DNS issue, or unreachable node.'
            ]
        else:
            title_parts = [node_name, node.get('model') or 'Unknown model', f"Firmware: {firmware or 'Unknown'}"]
        if supernode:
            title_parts.append("** SUPERNODE **")
        reach_label = {
            'polled': 'Reachability: polled by scanner',
            'via_mesh': 'Reachability: reachable via mesh (a neighbor reports it; scanner cannot poll it)',
            'down': 'Reachability: down / unseen (no reachable node reports a live link)',
            'link_only': 'Reachability: link-only (never pollable; only seen in a neighbor LQM)'
        }.get(reach_status)
        if reach_label and not link_only:
            title_parts.append(reach_label)
        if mesh_probe_status == 'confirmed':
            title_parts.append(f"Mesh probe: {mesh_prober} CAN reach it (confirmed via mesh)")
        elif mesh_probe_status == 'failed':
            title_parts.append(f"Mesh probe: {mesh_prober} hears it on RF but CANNOT route to it (likely down)")
        if services:
            title_parts.append("Services: " + ', '.join([s.get('name', '') for s in services]))
        title = '\n'.join(title_parts)

        vis_nodes.append({
            'id': node_name,
            'label': label,
            'title': title,
            'model': node.get('model'),
            'ip': node.get('ip'),
            'lat': node.get('lat'),
            'lon': node.get('lon'),
            'firmware': firmware,
            'firmware_mismatch': firmware_mismatch,
            'rf_frequency': rf_freq,
            'is_supernode': supernode,
            'is_selected': node_name in selected_node_names,
            'is_infrastructure': node_name in infra_nodes,
            'scan_boundary': scan_boundaries.get(node_name),
            **node_tag_flags(node_name, tags_map),
            'is_inactive': node.get('is_inactive', False),
            'is_link_only': link_only,
            'reach_status': reach_status,
            'mesh_probe_status': mesh_probe_status,
            'mesh_prober': mesh_prober,
            'reported_links': node.get('reported_links', []),
            'identity_status': node.get('identity_status'),
            'routability_status': node.get('routability_status'),
            'lqm_status_message': node.get('lqm_status_message'),
            'mac_addresses': node.get('mac_addresses', []),
            'canonical_ips': node.get('canonical_ips', []),
            'node_type': 'link_only' if link_only else 'main'
        })

    # Build edge data for vis.js
    vis_edges = []

    # COLOR = Quality (or fixed color for certain link types)
    quality_color_map = {
        'green': '#27ae60',   # Good quality (>85%)
        'yellow': '#f39c12',  # Poor quality (50-85%)
        'red': '#e74c3c',     # Bad quality (<50%) or dropped
        'blue': '#3498db',    # DTD links (always blue)
        'gray': '#7f8c8d'     # Unknown/no data
    }

    # First pass: collect all links and find best quality for each pair
    # (links can be asymmetric - A→B may have different quality than B→A)
    link_pairs = {}
    for link in links:
        pair = tuple(sorted([link['source_node'], link['target_node']]))
        if pair not in link_pairs:
            link_pairs[pair] = link.copy()
        else:
            # Use the LOWER quality of bidirectional links (conservative)
            existing = link_pairs[pair]
            if link.get('quality', 0) < existing.get('quality', 0):
                link_pairs[pair]['quality'] = link.get('quality', 0)
            # Keep the worse SNR too
            if link.get('snr') and existing.get('snr'):
                if link['snr'] < existing['snr']:
                    link_pairs[pair]['snr'] = link['snr']
            # A link blocked in EITHER direction is blocked for display.
            if link.get('blocked'):
                existing['blocked'] = link.get('blocked')
                existing['blocked_reason'] = link.get('blocked_reason')
            existing['drop_count'] = max(existing.get('drop_count', 0) or 0,
                                         link.get('drop_count', 0) or 0)

    for pair, link in link_pairs.items():
        link_type = link['link_type'].upper()

        # COLOR = Quality (same for all link types)
        link_color_status = get_link_color(link)
        quality_color = quality_color_map.get(link_color_status, '#27ae60')

        # PATTERN = Link Type
        # RF: Solid line, normal width
        # DTD: Thick solid line (direct wired connection)
        # Tunnel (old): Dashed line [10, 10]
        # Wireguard: Dotted line [3, 3]
        # Xlink: Dash-dot pattern [15, 5, 3, 5]
        dashes = False
        width = 2
        length = None  # Use physics default

        if link_type == 'DTD':
            # DTD: thick solid line, very short length (keeps paired nodes close)
            dashes = False
            width = 5
            length = 20
        elif link_type == 'XLINK':
            # Xlink: dash-dot pattern, slightly thicker for visibility
            dashes = [12, 4, 2, 4]
            width = 3
        elif link_type in ('TUN', 'TUNNEL', 'VTUN'):
            # Old-style tunnel: dashed line, longer length
            dashes = [10, 10]
            width = 1
            length = 300
        elif link_type in ('WIREGUARD', 'WG'):
            # Wireguard: dotted line, longer length
            dashes = [3, 3]
            width = 1
            length = 300
        # else: RF - solid line (dashes = False, width = 2)

        # Build edge object
        edge = {
            'from': link['source_node'],
            'to': link['target_node'],
            'color': {'color': quality_color, 'highlight': quality_color},
            'width': width,
            'dashes': dashes,
            'title': f"Type: {link['link_type']}\nQuality: {link['quality']}%\nSNR: {link.get('snr', 'N/A')}",
            'link_type': link['link_type'],
            'quality': link['quality'],
            'snr': link.get('snr'),
            'status': link['status'],
            'drop_count': link.get('drop_count', 0),
            'last_seen': link.get('last_seen'),
            'mac_address': link.get('mac_address'),
            'canonical_ip': link.get('canonical_ip'),
            'identity_status': link.get('identity_status'),
            'routability_status': link.get('routability_status'),
            'lqm_status_message': link.get('lqm_status_message'),
            'signal': link.get('signal'),
            'noise': link.get('noise'),
            'tx_rate': link.get('tx_rate'),
            'rx_rate': link.get('rx_rate'),
            'rev_snr': link.get('rev_snr'),
            'blocked': bool(link.get('blocked')),
            'blocked_reason': link.get('blocked_reason'),
            'watched': (config.is_watched_node(link['source_node'])
                        or config.is_watched_node(link['target_node'])),
            'verified': True
        }

        # A dropped link is only "unverified" when the scanner cannot reach
        # EITHER endpoint: nobody we polled actually told us it is down, we just
        # lost our route. Distinguish that (gray dashed) from a node-reported
        # drop (red). If a polled node is on either end, the drop is trusted.
        if (link.get('status') == 'dropped'
                and link['source_node'] not in active_node_names
                and link['target_node'] not in active_node_names):
            edge['verified'] = False
            edge['color'] = {'color': '#7f8c8d', 'highlight': '#7f8c8d'}
            edge['dashes'] = [2, 4]
            edge['title'] += "\nUNVERIFIED: scanner can't reach either end (true state unknown)"

        # LQM-blocked links get an orange dashed overlay so they stand out from
        # both healthy (green) and dropped (red) links on the graph.
        if edge['blocked']:
            edge['color'] = {'color': '#e67e22', 'highlight': '#e67e22'}
            edge['dashes'] = [6, 4]
            edge['title'] += f"\nLQM BLOCKED: {link.get('blocked_reason') or 'unspecified'}"

        # Only add length if specified (don't send null)
        if length is not None:
            edge['length'] = length

        vis_edges.append(edge)

    return {'nodes': vis_nodes, 'edges': vis_edges}


# Initialize database on module load
init_db()
