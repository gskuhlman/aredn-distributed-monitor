"""
Data dictionary: a description of the SQLite database written for someone
(or another AI) who gets a backup or download with no access to this code.

  markdown(conn)  the whole guide as Markdown: what the monitor is, the
                  conventions, how the main tables join, then every table with
                  its purpose, row count, time range and columns;
  embed(conn)     writes the guide into a database copy as three extra tables
                  (_readme, _tables, _columns), so every backup and download
                  explains itself. Never run on the live database.

TABLES must name every table the app creates; tests/test_data_dictionary.py
fails when a new CREATE TABLE has no entry here.
"""

TS_FMT = '%Y-%m-%d %H:%M:%S'
TIME_COLUMNS = ('timestamp', 'ts', 'hour', 'day', 'month', 'taken_at', 'received_at', 'ran_at',
                'created_at', 'opened_at', 'started_at', 'last_seen', 'checked_at', 'ts_local', 'marked_at')
OWN_TABLES = ('_readme', '_tables', '_columns')

OVERVIEW = """\
# AREDN Network Monitor database

This guide is in the `_readme` table of every backup and download. The
`_tables` and `_columns` tables hold the same descriptions as rows, along with
each table's row count and time range.

This SQLite file comes from the AREDN Network Monitor, a Flask app that watches
an AREDN amateur-radio mesh network. AREDN nodes are small routers (Ubiquiti,
MikroTik and others) running AREDN firmware; they link to each other over
5 GHz WiFi ("RF"), over Ethernet cables between nodes at the same site ("DtD",
device to device) and over internet tunnels ("Tunnel" = legacy, "Wireguard").
Babel/OLSR routing and AREDN's Link Quality Manager (LQM) run on every node.

The monitor, on one PC on the mesh, does the following:
- **Scans** the mesh every few minutes, breadth-first from a starting node, by
  reading each node's `/cgi-bin/sysinfo.json`. This fills `nodes`, `links`,
  `link_history`, `node_health_history`, `services`, `events`, `link_state_log`
  and `tunnel_samples`.
- **Reads infrastructure radios over SSH** every 15 minutes (`ssh_*` tables):
  channel, width, stations, airtime counters, interface counters and firmware
  statistics.
- **Reads a Prometheus server** that scrapes AREDN's metrics (`prom_*` tables).
- **Runs iPerf tests** between nodes (`iperf_results`), plus service checks,
  phone pings, traceroutes (`route_*`) and VoIP tests.
- **Keeps human records:** a change log of radio changes, maintenance windows,
  incidents, notes and users.

## Conventions
- **Times** are wall-clock time in the official network time zone (the zone set
  on W0GQ-COL-AC3: UTC since 2026-12-20; America/Chicago before, converted
  then), stored as text `YYYY-MM-DD HH:MM:SS` with no zone. They sort and
  compare correctly as strings. The `settings` row `stored_time_zone` names
  the zone. Dates in daily tables (`day`) before 2026-12-20 are Central days.
  `weather_observations` also has `ts_utc`.
- **Node names** are AREDN hostnames in lower case, for example
  `w0gq-col-rkt-n`. The first part is the owner's callsign (`users.callsign`).
  For club nodes the second part is often a site code (COL, MMC, EOC). A name
  such as `mac-f4e2c63efa24` is a neighbour known only by its MAC address.
- **Links are directional.** A row with `source_node` A and `target_node` B
  holds what node A reports about its neighbour B. For RF links, `snr` is how
  well A hears B; `rev_snr` is how well B hears A, as A's tracker reports it.
  Look for the B→A row as well to get B's own view.
- **Link quality** (`quality`, `lq`) is a percentage from 0 to 100. `snr` is in
  dB, `signal` and `noise` in dBm. Ping times are in ms. iPerf `mbps` is
  megabits per second. Frequencies are in MHz, and the AREDN channel number is
  (MHz - 5000) / 5 on 5 GHz. `width`/`chanbw` are channel widths in MHz.
- **Counters:** columns named `*_ms`, `*_packets`, `*_bytes`, `tx_retries`,
  `tx_failed` and so on in the `ssh_*` tables are cumulative counters as the
  radio reports them. Take the difference between two samples of the same
  node/interface to get a rate, and treat a drop to a lower value as a reboot
  or reset. For example, the share of airtime used by other networks is
  `(busy - rx - tx) / active` over the deltas in `ssh_survey_samples`.
- **Booleans** are integers 0/1. Lists and objects in text columns are JSON.
- **Severities** are `info`, `warning` and `critical`.

## How the main tables connect
- `nodes.name` is the key most tables use, as `node_name`, `source_node`,
  `target_node`, `source`, `target`, `peer` or `peer_node`.
- `links` holds the current neighbour table, one row per direction and link
  type. Three tables hold its history:
  - `link_history`: one sample per scan, kept about 30 days.
  - `link_history_hourly`: hourly medians, kept about 400 days.
  - `monthly_links`: monthly summaries, kept forever.
- `link_state_log` records each up/down transition of a link. `events` is the
  general event log, with ids that `change_log.event_id` and `incidents` refer
  to.
- `node_health_history` holds one poll result per node per scan; reachable = 1
  means the node answered. Uptime per day is in `node_uptime_daily`, and per
  month in `monthly_nodes`.
- `change_log` is what changed on a radio and when. Use it to compare
  before/after windows in the history tables. `change_verdicts` holds the
  automatic comparison.
- `infrastructure_nodes` lists the club's tower and high-site nodes, with a
  site code. The `ssh_*` tables cover mainly these nodes.
- `maintenance_windows` covers planned work. Outages inside a window were
  expected.

## Retention
Raw samples are pruned. Roughly, `link_history` and `node_health_history`
keep 30–31 days, the `ssh_*` and `prom_*` samples a few weeks, rollups about
400 days, and the monthly tables, change log and incidents forever. The
`_tables` rows give each table's actual oldest and newest time.

## Sensitive columns
These columns hold secrets or personal data. Don't publish them:
- `users.password_hash`, `users.email`, `users.ntfy_topic` and `users.discord_webhook`
- `auth_config`
- `notification_config`, which may hold SMTP passwords or webhook URLs
- `alert_acks.token`
- `audit_log.body` and `audit_log.client`
"""

# table: (area, description, {column: note})
TABLES = {
    # --- Mesh inventory and current state
    'nodes': ('Mesh state', 'One row per known node, updated by each scan: identity, hardware, firmware, '
              'location, current radio settings and the latest health numbers.', {
        'name': 'AREDN hostname, lower case (the key other tables use)',
        'ip': 'mesh IP (10.x)', 'model': 'hardware model', 'firmware_version': 'AREDN version',
        'lat': 'latitude (decimal degrees)', 'lon': 'longitude (decimal degrees)',
        'is_active': '1 = seen in recent scans', 'rf_frequency': 'radio frequency in MHz as the node reports it',
        'rf_channel': 'AREDN channel number', 'rf_chanbw': 'channel width MHz (5/10/20/40/80)',
        'rf_status': 'on / off (no mesh radio)', 'rf_ssid': 'mesh SSID, e.g. AREDN-10-v3',
        'rf_txpower': 'TX power dBm', 'is_supernode': '1 = AREDN supernode',
        'uptime_seconds': 'seconds since boot at last poll', 'mem_free': 'kB',
        'channel_busy': 'percent busy airtime reported by the node',
        'scan_depth': 'hops from the starting node in the last scan',
        'antenna_azimuth': 'degrees true', 'antenna_gain': 'dBi', 'antenna_height': 'metres above ground',
        'antenna_beamwidth': 'degrees', 'lqm_hidden_nodes': 'JSON list from LQM',
        'mesh_gateway': '1 = node gives the mesh internet access'}),
    'links': ('Mesh state', 'Current neighbour table: one row per direction and link type (what source_node '
              'reports about target_node). Rows with status removed/dropped are no longer present.', {
        'link_type': 'RF, DtD, Tunnel or Wireguard', 'quality': 'LQM link quality %',
        'snr': 'dB, how well source hears target', 'rev_snr': 'dB, how well target hears source (from source)',
        'signal': 'dBm', 'noise': 'dBm', 'tx_rate': 'Mbit/s PHY rate', 'rx_rate': 'Mbit/s PHY rate',
        'distance': 'metres, from LQM', 'status': 'good / dropped / removed',
        'stable_since': 'up continuously since', 'drop_count': 'drops counted by the monitor',
        'mac_address': 'neighbour radio MAC', 'identity_status': 'how the neighbour was identified (mac_only = name unknown)',
        'blocked': '1 = LQM blocked the link', 'blocked_reason': "LQM's reason",
        'raw_tracker': 'the LQM tracker JSON as the node returned it'}),
    'services': ('Mesh state', 'Services each node advertises (web pages, cameras, phones, PBXs, ...), '
                 'from the last scan.', {'link': 'URL', 'ip': 'host IP behind the service'}),
    'mesh_hosts': ('Mesh state', 'Every hostname/IP pair seen in nodes\' host lists (LAN devices too).', {}),
    'infrastructure_nodes': ('Mesh state', 'Nodes marked as club infrastructure (towers, high sites) and their '
                             'site code (e.g. COL, MMC, EOC).', {}),
    'node_tags': ('Mesh state', 'Free tags on nodes: quiet (no alarms), stored (in storage, not expected up), '
                  'ssh (read over SSH), portable (no fixed location: hygiene skips the location, azimuth and height checks), external (another owner: infrastructure but not read over SSH), and others.', {}),
    'node_positions': ('Mesh state', 'Saved x/y positions of nodes on the network graph (UI only).', {}),
    'selected_nodes': ('Mesh state', 'Nodes chosen for a "selected only" scan.', {}),
    'scan_boundaries': ('Mesh state', 'Nodes where the scan stops: exclude = never poll, stop = poll but do not '
                        'go past it.', {}),
    'deleted_nodes': ('Mesh state', 'Record kept when an admin deleted a node: last name, MACs, info JSON.', {}),
    'node_clock': ('Mesh state', "Each node's clock compared with this PC's.", {
        'offset_minutes': "node time minus this PC's time"}),
    'node_welcome': ('Mesh state', 'New nodes watched for their first days, with setup suggestions.', {}),
    'routing_errors': ('Mesh state', 'Tunnel neighbours that answer but that routing reports as not routable.', {}),

    # --- History
    'dtd_ping_history': ('History', 'Cable (DtD) link pings: every few minutes the router end of each cable '
                         'link pings the other end through its own ping CGI (5 packets). Kept about 31 days.', {
        'source_node': 'the node that sent the pings (the end with more cable links)',
        'target_node': 'the cabled neighbour', 'ping_avg': 'ms (healthy cable: about 1 ms)',
        'ping_loss': '% (100 when the CGI gave no result)', 'jitter': 'ms'}),
    'dtd_ping_state': ('Alarms', 'Cable link alarm state per pinged pair (dtd_ping.py): bad / good rounds in a '
                       'row; active = cable_link_poor raised.', {
        'source_node': 'the pinging (router) end', 'target_node': 'the cabled neighbour',
        'detail': 'the last problem seen (loss %, slow average)'}),
    'selftest_runs': ('History', 'Every self-test run (node page button or the nightly infrastructure run), kept '
                      '60 days.', {
        'trigger': 'manual or nightly', 'overall': 'worst graded status: pass / marginal / fail',
        'n_pass': 'results by status (also n_marginal, n_fail, n_info, n_skip)',
        'result': 'the whole result as zlib-compressed JSON (sections -> results with status, value, detail, fix)'}),
    'radio_plan_items': ('Records', 'Pending radio work (radio_plan.py): planned changes on nodes, ticked off '
                         'when the node reports the planned value.', {
        'kind': 'channel / azimuth / height / longitude / off / manual',
        'target': 'channel "MHz/width", azimuth degrees, height "plausible" or metres, longitude west/east',
        'status': 'open / done / dropped', 'done_by': 'scan (ticked off automatically) or the user'}),
    'link_history': ('History', 'One sample per link direction per scan (about every 5 minutes), kept about '
                     '30 days. The richest RF history.', {
        'quality': 'LQM quality %', 'lq': 'routing link quality %', 'snr': 'dB (source hears target)',
        'rev_snr': 'dB (target hears source)', 'signal': 'dBm',
        'tx_quality': 'LQM tx quality % (0 can mean retries reached frames sent)',
        'ping_quality': 'LQM ping quality %', 'ping_avg': 'ms (this PC pinging through the link, where measured)',
        'ping_loss': '%', 'jitter': 'ms', 'tx_bitrate': 'Mbit/s', 'rx_bitrate': 'Mbit/s',
        'tx_packets': 'cumulative', 'tx_retries': 'cumulative', 'tx_fail': 'cumulative',
        'throughput_tx': 'old iPerf results (now in iperf_results)', 'sample_type': 'scan or incident',
        'routable': '1 = routing uses the link', 'lqm_rtt': 'ms, LQM round-trip time'}),
    'link_history_hourly': ('History', 'Hourly rollup of link_history per direction: medians and 10th/90th '
                            'percentiles, kept about 400 days. Use for trends longer than a month.', {
        'hour': 'start of the hour', 'samples': 'link_history rows folded in',
        'snr_med': 'median SNR dB', 'lq_med': 'median routing LQ %', 'quality_med': 'median LQM quality %',
        'tx_bitrate_med': 'Mbit/s', 'ping_loss_avg': '%', 'routable_pct': '% of samples routable',
        'blocked_pct': '% of samples LQM-blocked', 'tx_packets_delta': 'packets sent in the hour',
        'tx_retries_delta': 'retries in the hour', 'tx_fail_delta': 'failed packets in the hour'}),
    'link_state_log': ('History', 'Up/down transitions per link direction.', {
        'state': 'up, down, or scanner_unreachable (the monitor lost the node, the link may be fine)',
        'origin': 'node_reported (the node said so) or scanner_inferred', 'detail': 'why'}),
    'node_health_history': ('History', 'One poll result per node per scan, kept about 31 days.', {
        'reachable': '1 = answered the poll', 'degraded': '1 = answered only partly',
        'response_ms': 'poll time ms', 'fail_reason': 'timeout, no_route, dns, refused, ...',
        'probe_via': 'neighbour that tried to reach it', 'reported_by': 'node that reported it',
        'channel_busy': '% busy airtime'}),
    'node_uptime_daily': ('History', 'Minutes up / down / unchecked per node per day.', {}),
    'monthly_nodes': ('History', 'Monthly node uptime, kept forever.', {'month': 'YYYY-MM'}),
    'monthly_links': ('History', 'Monthly link summary per direction, kept forever.', {
        'month': 'YYYY-MM', 'snr_med': 'dB', 'snr_low': 'dB, low percentile', 'lq_med': '%'}),
    'monthly_services': ('History', 'Monthly service availability, kept forever.', {'month': 'YYYY-MM'}),
    'monthly_meta': ('History', 'Bookkeeping for the monthly rollup (key/value).', {}),
    'rollup_meta': ('History', 'Bookkeeping for the hourly rollup (key/value).', {}),
    'tunnel_samples': ('History', 'Tunnel (legacy and WireGuard) state after each scan.', {
        'up': '1 = up', 'lq': '%', 'rtt_ms': 'ms', 'tx_fail': 'cumulative'}),
    'tunnel_state': ('History', 'Current tunnel alarm state.', {}),
    'events': ('History', 'The event log: every notable thing the monitor saw (node_offline, link_dropped, '
               'frequency_change, node_reboot, radio_interference, ...). About 70 event types.', {
        'event_type': 'machine name of the event', 'details': 'human-readable text',
        'severity': 'info / warning / critical'}),

    # --- SSH radio readings (infrastructure nodes, every 15 min)
    'ssh_radio_samples': ('SSH radio readings', 'Radio channel as running (from `iw dev`), every 15 minutes.', {
        'type': 'IBSS (adhoc mesh), AP or managed (station)', 'frequency': 'control channel MHz',
        'width': 'MHz (can read 20 for 5/10 MHz radios)', 'center1': 'centre of the occupied channel, MHz',
        'txpower_dbm': 'dBm'}),
    'ssh_survey_samples': ('SSH radio readings', 'Airtime counters of the in-use channel (`iw survey dump`).', {
        'noise': 'dBm noise floor', 'active_ms': 'cumulative ms radio on', 'busy_ms': 'cumulative ms channel busy',
        'rx_ms': 'cumulative ms receiving own traffic', 'tx_ms': 'cumulative ms transmitting'}),
    'ssh_station_samples': ('SSH radio readings', 'Per connected station (`iw station dump`).', {
        'peer': 'node name of the station when known', 'signal': 'dBm', 'chains': 'JSON dBm per antenna chain',
        'tx_rate': 'Mbit/s', 'tx_mcs': 'MCS index', 'tx_nss': 'spatial streams', 'tx_width': 'MHz',
        'tx_kind': 'HT / VHT / HE / legacy', 'tx_retries': 'cumulative', 'tx_failed': 'cumulative',
        'expected_mbps': "driver's expected throughput", 'connected_s': 'seconds connected',
        'ack_signal': 'dBm of ACKs'}),
    'ssh_fw_samples': ('SSH radio readings', 'ath10k/ath9k firmware counters (cumulative).', {
        'noise_floor': 'dBm', 'txpower_half_dbm': 'TX power in 0.5 dBm units', 'pdev_resets': 'radio resets'}),
    'ssh_iface_samples': ('SSH radio readings', 'Network interface byte/packet counters (cumulative).', {
        'role': 'wan / lan / wifi / dtdlink'}),
    'ssh_eth_samples': ('SSH radio readings', 'Ethernet port speed, duplex, carrier and error counters.', {}),
    'ssh_node_samples': ('SSH radio readings', 'Load, memory, uptime and clock offset per node.', {
        'clock_offset_s': "node clock minus this PC's, seconds"}),
    'ssh_settings': ('SSH radio readings', 'Saved wireless config (`/etc/config/wireless`) per radio. Can '
                     'differ from what is running (compare ssh_radio_samples).', {
        'channel': 'AREDN channel number', 'chanbw': 'MHz', 'txpower_set': 'dBm', 'distance_m': 'ACK distance m',
        'lqm': 'JSON LQM settings'}),
    'ssh_snapshots': ('SSH radio readings', 'Raw text captured over SSH (logread, dmesg, uci, iw phy, fw_stats).',
                      {'kind': 'logread / dmesg / uci / phy / fw_stats / radiofw'}),
    'ssh_status': ('SSH radio readings', 'Last SSH attempt and error per node.', {}),
    'ssh_alarm_state': ('SSH radio readings', 'Current alarms raised from the SSH samples.', {}),

    # --- Prometheus readings
    'prom_node_samples': ('Prometheus readings', 'Node resources from AREDN metrics via Prometheus.', {}),
    'prom_lqm_samples': ('Prometheus readings', 'LQM per neighbour via Prometheus.', {
        'quality': '%', 'snr': 'dB', 'rev_snr': 'dB', 'ping_ms': 'ms'}),
    'prom_station_samples': ('Prometheus readings', 'WiFi station rates via Prometheus.', {
        'tx_rate': 'bit/s (not Mbit/s)', 'rx_rate': 'bit/s', 'signal': 'dBm'}),
    'prom_iface_samples': ('Prometheus readings', 'Interface rates via Prometheus.', {
        'rx_bps': 'bits per second', 'tx_bps': 'bits per second'}),
    'prom_watch_state': ('Prometheus readings', 'Current alarms raised from the Prometheus samples.', {}),

    # --- Tests and measurements
    'iperf_results': ('Measurements', 'Every iPerf attempt, including failures. Traffic flows source -> target.', {
        'kind': 'queue / scheduled / manual', 'ok': '1 = completed', 'mbps': 'Mbit/s at the receiver',
        'quality': 'link quality % at the time', 'snr': 'dB at the time', 'tx_bitrate': 'Mbit/s PHY rate at the time'}),
    'iperf_schedule': ('Measurements', 'Scheduled iPerf pairs.', {}),
    'capacity_meta': ('Measurements', 'Bookkeeping for iPerf (key/value).', {}),
    'wifi_survey': ('Measurements', 'Other WiFi networks heard by each radio (scans).', {
        'signal': 'dBm', 'is_mesh': '1 = an AREDN mesh signal', 'low_mhz': 'lower edge of its channel',
        'high_mhz': 'upper edge of its channel'}),
    'wifi_survey_queue': ('Measurements', 'WiFi scans waiting to run.', {}),
    'route_paths': ('Measurements', 'Paths traced regularly (Route Watch).', {}),
    'route_history': ('Measurements', 'Each traceroute of a watched path.', {'hops': 'JSON list of hops',
                                                                              'rtt_ms': 'ms'}),
    'route_state': ('Measurements', 'Current state of each watched path.', {}),
    'service_checks': ('Measurements', 'Current state of each advertised service check.', {}),
    'service_probes': ('Measurements', 'Each service check result.', {'ms': 'response ms',
                                                                     'node_up': '1 = the node itself was up'}),
    'service_check_daily': ('Measurements', 'Daily service check tallies.', {'ms_total': 'sum of ms'}),
    'service_seen': ('Measurements', 'First/last seen per advertised service.', {}),
    'service_mutes': ('Measurements', 'Service checks silenced or ignored.', {}),
    'manual_services': ('App settings', 'Services entered by hand on Service Checks (links a node does not advertise); '
                        'checked like advertised ones.', {'node_name': 'node the service is behind (its alarm waits for it)',
                                                          'ip': 'address tried when the name does not resolve'}),
    'push_monitors': ('Measurements', 'Push (heartbeat) monitors: devices or scripts that call a secret URL every N '
                      'minutes; alarm when the calls stop (push_monitors.py).', {
        'token': 'SENSITIVE: the secret in the push URL /push/<token>', 'node_name': 'node it is attached to (optional)',
        'owner': 'callsign that gets its alerts', 'interval_minutes': 'expected minutes between calls',
        'grace_minutes': 'extra minutes before the alarm', 'last_status': "'up' or 'down' (status=down call)",
        'alarm': "NULL, 'missing' (calls stopped) or 'down' (device reported a failure)", 'since': 'alarm start',
        'last_ping_ms': 'the ping value the caller sent, if any'}),
    'push_calls': ('Measurements', 'Every call to a push URL (at most one per 10 s per monitor).', {
        'ok': '1 = up, 0 = status=down', 'ping_ms': 'value the caller sent', 'client': 'SENSITIVE: caller address'}),
    'service_check_settings': ('App settings', 'Per-service check settings set by an admin or the node owner; NULL = default.', {
        'interval_minutes': 'minutes between checks (default SERVICE_CHECK_INTERVAL_MINUTES)',
        'retry_minutes': 'minutes between checks while failing (default SERVICE_CHECK_RETRY_MINUTES)',
        'fails': 'failed checks in a row before the alarm (default SERVICE_CHECK_FAILS)',
        'expect_status': 'HTTP status codes counted as up: "200", "200,301", "2xx", "200-299" (NULL: below 400, 401, 403)',
        'keyword': 'text that must be on the page (case ignored)', 'keyword_absent': '1 = the keyword must not be on the page',
        'follow_redirects': '1 = follow HTTP redirects', 'updated_by': 'callsign of the user who saved it'}),
    'service_alert_recipients': ('Measurements', 'Who gets alerts for a service.', {}),
    'phones': ('Measurements', 'VoIP phones and PBXs pinged from this PC.', {
        'last_avg': 'ms', 'last_jitter': 'ms', 'last_loss': '%'}),
    'phone_pings': ('Measurements', 'Each ping round to a phone.', {'avg_ms': 'ms', 'jitter_ms': 'ms', 'loss': '%'}),
    'pbx_status': ('Measurements', 'PBX status (Asterisk), when configured.', {}),
    'pbx_endpoints': ('Measurements', 'PBX endpoint registrations.', {}),
    'pbx_samples': ('Measurements', 'PBX call counts over time.', {}),
    'call_quality_state': ('Measurements', 'Call-quality grade per node (jitter / MOS from this PC).', {}),
    'voip_test_results': ('Measurements', 'VoIP path tests between nodes (MOS, latency, jitter, loss).', {
        'mos': 'mean opinion score 1-5', 'latency_ms': 'ms', 'loss_pct': '%'}),
    'voip_sessions': ('Measurements', 'Live VoIP test sessions.', {}),
    'voip_samples': ('Measurements', 'Samples within a VoIP test session.', {}),
    'voip_routes': ('Measurements', 'Route hops recorded during a VoIP session.', {}),
    'voip_events': ('Measurements', 'Markers within a VoIP session.', {}),
    'collector_health': ('Measurements', "Health of this PC's path to the starting node after each scan.", {
        'dns_ms': 'ms', 'connect_ms': 'ms', 'http_ms': 'ms'}),
    'weather_observations': ('Measurements', 'Weather from the National Weather Service station, to correlate '
                             'with link changes.', {'ts_utc': 'UTC', 'ts_local': 'local time',
                                                    'wet': '1 = precipitation', 'wind_kmh': 'km/h'}),
    'weather_forecast': ('Measurements', 'Hourly NWS forecast (storm warning).', {'pop_pct': '% chance of rain'}),
    'weather_meta': ('Measurements', 'Weather bookkeeping (key/value).', {}),
    'elevation_cache': ('Measurements', 'Ground elevation lookups for link budgets (metres).', {}),
    'syslog_messages': ('Measurements', 'Log lines received from nodes (syslog / CommDeck).', {}),
    'syslog_cursor': ('Measurements', 'Read position for the CommDeck syslog source.', {}),
    'syslog_tpl': ('Measurements', 'Syslog review: every message type (template: numbers, MACs, IPs and hex '
                   'replaced by N / <mac> / <ip> / <hex>) with when the mesh first and last logged it.', {
        'hash': 'id of (program, template)', 'example': 'newest real line of this type'}),
    'syslog_tpl_node': ('Measurements', 'Syslog review: each message type per node, first and last seen there.', {}),
    'syslog_tpl_hourly': ('Measurements', 'Syslog review: lines per node, message type and hour.', {
        'hour': 'YYYY-MM-DD HH local time'}),
    'syslog_review_meta': ('Measurements', 'Syslog review: last syslog_messages id counted.', {}),
    'syslog_review_mutes': ('Records', 'Syslog review: message types someone judged and muted (node empty = '
                            'every node), with the reason.', {}),

    # --- People and records
    'change_log': ('Records', 'What changed on a radio and when: manual entries by people and auto entries '
                   'from detected changes. Compare history before/after these times.', {
        'category': 'channel / power / antenna / firmware / routing / other',
        'source': 'manual (a person wrote it) or auto (detected)', 'origin': 'user / scan / syslog',
        'peer_node': 'other end, for a link change', 'event_id': 'events.id for auto entries',
        'author': 'who wrote it'}),
    'change_verdicts': ('Records', 'Automatic before/after verdict per change_log entry.', {
        'change_id': 'change_log.id', 'verdict': 'better / worse / mixed / same / duplicate / n/a'}),
    'maintenance_windows': ('Records', 'Planned work: outages inside a window were expected.', {
        'scope': 'all / site / nodes', 'nodes': 'JSON list when scope = nodes',
        'include_rf_peers': '1 = also covers RF neighbours of those nodes'}),
    'incidents': ('Records', 'Outages and problems, opened automatically or by a person.', {
        'kind': 'starting_node / site_outage / cutoff / group / manual', 'auto': '1 = opened automatically',
        'status': 'open / monitoring / resolved / closed', 'nodes': 'JSON list'}),
    'incident_timeline': ('Records', 'Timeline entries of each incident.', {'incident_id': 'incidents.id'}),
    'incident_links': ('Records', 'References from an incident to other records.', {}),
    'notes': ('Records', 'Free notes on a node, link or site.', {}),
    'suppressions': ('Records', 'Alarms muted for a node/link, with a reason and review date.', {}),
    'status_notes': ('Records', 'Notices shown on the status page.', {}),
    'node_inventory': ('Records', 'The club equipment spreadsheet (EIEDN Node Inventory), one row per device, '
                       'replaced on each import. SENSITIVE: serial numbers and purchasers\' names.', {
        'node_name': 'name in the sheet, lower case (may differ from the monitor hostname; matched by IP too)',
        'device_serial': 'SENSITIVE', 'antenna_serial': 'SENSITIVE', 'notes': 'SENSITIVE: may name purchasers',
        'source': 'file name imported'}),
    'rollouts': ('Records', 'Channel-plan rollouts.', {}),
    'rollout_steps': ('Records', 'Ordered steps of a channel-plan rollout.', {
        'old_frequency': 'MHz', 'new_frequency': 'MHz', 'old_chanbw': 'MHz', 'new_chanbw': 'MHz'}),
    'firmware_rollouts': ('Records', 'Firmware upgrade plans.', {}),
    'firmware_rollout_steps': ('Records', 'Steps of a firmware upgrade plan.', {}),
    'weekly_reports': ('Records', 'Saved weekly reports (text).', {}),
    'users': ('Records', 'One user per node-owner callsign.', {
        'callsign': 'lower case; matches the first part of node names', 'name': 'operator name',
        'show_name': '1 = name shown on node pages', 'password_hash': 'SENSITIVE', 'email': 'SENSITIVE',
        'ntfy_topic': 'SENSITIVE', 'discord_webhook': 'SENSITIVE: the user\'s Discord webhook URL (anyone with it can post there)',
        'is_admin': '1 = admin', 'infra_team': '1 = gets infrastructure alerts',
        'setup_token_hash': 'SENSITIVE: SHA-256 of the one-time password setup link token',
        'setup_created': 'when the setup link was made', 'setup_expires': 'when it stops working'}),
    'analyst_notes': ('Records', 'Admin-written notes about this mesh (sites, timeline, how to read the data, known findings); '
                      'the newest row is current and is printed in _readme as "About this mesh".', {
        'text': 'Markdown', 'author': 'who saved it', 'saved_at': 'when'}),
    'audit_log': ('Records', 'Every change request made through the app (who, what, when).', {
        'body': 'SENSITIVE: request body', 'client': 'SENSITIVE: client address'}),

    # --- Alarms and notifications
    'link_watch_state': ('Alarms', 'Current Link Watch alarms (noise jumps, one-way links, MCS drops, ...).', {}),
    'link_alert_rules': ('Alarms', 'Per-link alert thresholds set by people.', {}),
    'link_alert_state': ('Alarms', 'Current state of each link alert rule.', {}),
    'link_potential_state': ('Alarms', 'Links performing well below their predicted potential.', {}),
    'degradation_state': ('Alarms', 'Links whose SNR or quality is slowly falling.', {}),
    'health_finding_seen': ('Alarms', 'First/last time each health-check finding was seen.', {}),
    'notification_rules': ('Alarms', 'Which events are sent where.', {}),
    'notifications_log': ('Alarms', 'Each notification sent and its result.', {}),
    'notification_config': ('Alarms', 'Notification channel settings. SENSITIVE: may hold passwords and '
                            'webhook URLs.', {}),
    'alert_acks': ('Alarms', 'Sent alerts and their acknowledgements.', {'token': 'SENSITIVE'}),

    # --- App settings
    'settings': ('App settings', 'Monitor settings (key/value): starting node, scan interval, ...', {}),
    'auth_config': ('App settings', 'Login settings. SENSITIVE: admin password hash.', {}),
    'welcome_meta': ('App settings', 'Bookkeeping (key/value).', {}),
}

# Meaning of common column names, used where a table gives none.
COMMON = {
    'id': 'row id', 'node_name': 'nodes.name', 'source_node': 'nodes.name of the reporting node',
    'target_node': 'nodes.name of the neighbour', 'peer_node': 'nodes.name of the other end',
    'peer': 'nodes.name of the other end, when known', 'source': 'nodes.name the test ran from',
    'target': 'nodes.name the test ran to', 'link_type': 'RF, DtD, Tunnel or Wireguard',
    'timestamp': 'local time of the sample', 'ts': 'local time', 'hour': 'start of the hour (local)',
    'day': 'YYYY-MM-DD', 'month': 'YYYY-MM', 'first_seen': 'local time first seen',
    'last_seen': 'local time last seen', 'created_at': 'local time created', 'updated_at': 'local time updated',
    'since': 'local time the current state began', 'iface': 'Linux interface, e.g. wlan0', 'mac': 'MAC address',
    'snr': 'dB', 'rev_snr': 'dB, as heard by the other end', 'signal': 'dBm', 'noise': 'dBm', 'quality': '%',
    'frequency': 'MHz', 'severity': 'info / warning / critical', 'key': 'setting name', 'value': 'setting value',
    'detail': 'human-readable explanation', 'note': 'free text', 'author': 'who wrote it',
    'enabled': '1 = on', 'active': '1 = alarm active', 'ok': '1 = success',
    'bad_count': 'bad checks in a row', 'good_count': 'good checks in a row',
}

AREAS = ('Mesh state', 'History', 'SSH radio readings', 'Prometheus readings', 'Measurements', 'Records',
         'Alarms', 'App settings', 'Other')


def _tables(conn):
    return [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")
        if r[0] not in OWN_TABLES]


def describe(conn):
    """Every table in conn with its description, size, time range and columns."""
    out = []
    for name in _tables(conn):
        area, desc, notes = TABLES.get(name, ('Other', '(not described yet)', {}))
        cols = [{'name': c[1], 'type': c[2] or '', 'pk': bool(c[5]), 'note': notes.get(c[1]) or COMMON.get(c[1], '')}
                for c in conn.execute(f'PRAGMA table_info("{name}")')]
        rows = conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
        names = [c['name'] for c in cols]
        tcol = next((c for c in TIME_COLUMNS if c in names), None)
        oldest = newest = None
        if tcol and rows:
            oldest, newest = conn.execute(f'SELECT MIN("{tcol}"), MAX("{tcol}") FROM "{name}"').fetchone()
        out.append({'table': name, 'area': area, 'description': desc, 'rows': rows, 'time_column': tcol,
                    'oldest': oldest, 'newest': newest, 'columns': cols})
    return out


def _demote(text):
    """Push the notes' headings down two levels so they sit under ours."""
    out = []
    for line in text.split('\n'):
        if line.startswith('#'):
            hashes = len(line) - len(line.lstrip('#'))
            line = '#' * min(6, hashes + 2) + line[hashes:]
        out.append(line)
    return '\n'.join(out)


def markdown(conn, generated_at=None):
    tables = describe(conn)
    lines = [OVERVIEW.rstrip(), '']
    if generated_at:
        lines += [f'Generated {generated_at}.', '']
    import analyst_notes
    notes = analyst_notes.current(conn)
    if notes and notes['text']:
        lines += ['## About this mesh (analyst notes)', '',
                  f"Written by the monitor's admins (table `analyst_notes`, last saved {notes['saved_at']}"
                  f"{' by ' + notes['author'] if notes['author'] else ''}). Trust the data over these notes where they differ.", '',
                  _demote(notes['text']), '']
    lines += ['## Tables', '']
    for area in AREAS:
        group = [t for t in tables if t['area'] == area]
        if not group:
            continue
        lines += [f'### {area}', '']
        for t in group:
            span = f", {t['time_column']} {t['oldest']} to {t['newest']}" if t['oldest'] else ''
            lines += [f"#### {t['table']}", '', f"{t['description']} ({t['rows']} rows{span})", '',
                      '| Column | Type | Meaning |', '|---|---|---|']
            for c in t['columns']:
                lines.append(f"| {c['name']}{' (key)' if c['pk'] else ''} | {c['type']} | {c['note']} |")
            lines.append('')
    return '\n'.join(lines)


def embed(conn, generated_at=None):
    """Write the guide into a database copy: _readme (the Markdown guide),
    _tables and _columns. Replaces any earlier copy of those tables."""
    tables = describe(conn)
    text = markdown(conn, generated_at)
    conn.execute('DROP TABLE IF EXISTS _readme')
    conn.execute('DROP TABLE IF EXISTS _tables')
    conn.execute('DROP TABLE IF EXISTS _columns')
    conn.execute('CREATE TABLE _readme (text TEXT)')
    conn.execute('CREATE TABLE _tables (table_name TEXT PRIMARY KEY, area TEXT, description TEXT, rows INTEGER, '
                 'time_column TEXT, oldest TEXT, newest TEXT)')
    conn.execute('CREATE TABLE _columns (table_name TEXT, position INTEGER, column_name TEXT, type TEXT, '
                 'is_key INTEGER, meaning TEXT, PRIMARY KEY (table_name, column_name))')
    conn.execute('INSERT INTO _readme VALUES (?)', (text,))
    conn.executemany('INSERT INTO _tables VALUES (?, ?, ?, ?, ?, ?, ?)',
                     [(t['table'], t['area'], t['description'], t['rows'], t['time_column'], t['oldest'],
                       t['newest']) for t in tables])
    conn.executemany('INSERT INTO _columns VALUES (?, ?, ?, ?, ?, ?)',
                     [(t['table'], i, c['name'], c['type'], int(c['pk']), c['note'])
                      for t in tables for i, c in enumerate(t['columns'])])
    conn.commit()
