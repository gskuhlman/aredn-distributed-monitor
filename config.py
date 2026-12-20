"""
AREDN Network Monitor Configuration
"""

import os


def env_bool(name, default):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in ('1', 'true', 'yes', 'on')


def env_int(name, default):
    value = os.environ.get(name)
    if value is None:
        return default
    try:
        return int(value)
    except ValueError:
        return default

# Starting node - can be overridden via web UI
STARTING_NODE = os.environ.get(
    "STARTING_NODE",
    "http://localnode.local.mesh/cgi-bin/sysinfo.json?lqm=1&hosts=1&services=1&services_local=1"
)

# Polling interval in seconds (increase if scans take too long)
POLL_INTERVAL = env_int("POLL_INTERVAL_SECONDS", 60)

# Link timeout thresholds (in seconds)
LINK_TIMEOUT = env_int("LINK_TIMEOUT_SECONDS", 300)  # 5 minutes - fallback timeout for links/nodes not seen by scans
LINK_REMOVE_AFTER = env_int("LINK_REMOVE_AFTER_SECONDS", 3600)  # 60 minutes - remove dropped links from display
NEW_NODE_DAYS = env_int("NEW_NODE_DAYS", 30)  # Announce nodes as new only when not seen recently
DATABASE_RETENTION_DAYS = env_int("DATABASE_RETENTION_DAYS", 90)  # Keep inactive node records this many days

# Connectivity event log
CONNECTIVITY_LOG_PATH = os.environ.get("CONNECTIVITY_LOG_PATH", "connectivity.log")
CONNECTIVITY_LOG_RETENTION_DAYS = env_int("CONNECTIVITY_LOG_RETENTION_DAYS", 31)

# Link quality thresholds (0-100)
QUALITY_GOOD = 85  # Above this = green
QUALITY_POOR = 50  # Above this = yellow, below = red

# Connection types to show (filter out tunnels)
SHOW_TUNNELS = env_bool("SHOW_TUNNELS", False)

# Maximum hops from starting node during discovery
MAX_DEPTH = env_int("MAX_DEPTH", 5)

# Database file path
DATABASE_PATH = os.environ.get("DATABASE_PATH", "aredn_monitor.db")

# Request timeout for node queries (seconds). Kept modest because a slow/dead
# node otherwise stalls its scan wave; the bare-sysinfo fallback catches nodes
# that are merely slow to assemble the full response.
REQUEST_TIMEOUT = env_int("REQUEST_TIMEOUT_SECONDS", 15)

# How many nodes to poll concurrently within a BFS depth level. Serial polling
# of a large mesh makes the scan cycle far longer than LINK_TIMEOUT, which marks
# healthy nodes "unreachable" just because the scan can't revisit them in time.
SCAN_CONCURRENCY = env_int("SCAN_CONCURRENCY", 12)

# Web server settings
HOST = os.environ.get("HOST", "0.0.0.0")
PORT = env_int("PORT", 5000)
DEBUG = env_bool("DEBUG", False)  # Disabled - eventlet doesn't work well with werkzeug's reloader

# ============ Distributed CouchDB Configuration ============

COLLECTOR_ID = os.environ.get("COLLECTOR_ID", "collector-local")
COLLECTOR_SITE = os.environ.get("COLLECTOR_SITE", "Local Collector")
COLLECTOR_VERSION = os.environ.get("COLLECTOR_VERSION", "0.1.0")

# Empty COUCH_URL keeps the existing SQLite-only behavior.
COUCH_URL = os.environ.get("COUCH_URL", "").rstrip("/")
COUCH_DB = os.environ.get("COUCH_DB", "aredn_monitor")
LOCAL_CONFIG_DB = os.environ.get("LOCAL_CONFIG_DB", "aredn_local_config")
STORE_RAW_SYSINFO = env_bool("STORE_RAW_SYSINFO", False)

# Offline base map for the Channel Map tab: Protomaps .pmtiles extracts made
# by fetch_offline_map.py. Every file in the folder is drawn, less detailed
# ones underneath; OFFLINE_MAP_FILE is the script's default output name.
OFFLINE_MAP_DIR = os.environ.get("OFFLINE_MAP_DIR", "maps")
OFFLINE_MAP_FILE = os.environ.get("OFFLINE_MAP_FILE", "area.pmtiles")

# ============ RF Statistics Configuration ============

# Enable/disable RF stats collection
RF_STATS_ENABLED = True

# Ping test settings
PING_INTERVAL = 60      # Seconds between ping rounds
PING_COUNT = 5          # Number of pings per test
PING_TIMEOUT = 5        # Timeout per ping in seconds
# Cable (DtD) links: the router end pings each cabled neighbour through its
# ping CGI every this many minutes (dtd_ping.py); 0 turns it off.
DTD_PING_MINUTES = env_int("DTD_PING_MINUTES", 5)
SELFTEST_NIGHTLY_ENABLED = env_bool("SELFTEST_NIGHTLY_ENABLED", True)
SELFTEST_NIGHTLY_TIME = os.environ.get("SELFTEST_NIGHTLY_TIME", "04:40")

# Iperf3 test settings
IPERF_INTERVAL = 300    # Seconds between iperf queue processing (5 minutes)
IPERF_DURATION = 5      # Duration of each iperf test in seconds
IPERF_BANDWIDTH = '10M' # Bandwidth limit to avoid overwhelming network

# Quality threshold for running iperf tests (skip if below this)
QUALITY_THRESHOLD_IPERF = 50

# History retention
# Long enough for the Reports page to scrub back a month.
HISTORY_RETENTION_HOURS = env_int("HISTORY_RETENTION_HOURS", 24 * 31)
# raw_tracker blobs (~1KB each) are nulled out sooner to keep the DB small.
RAW_TRACKER_RETENTION_HOURS = env_int("RAW_TRACKER_RETENTION_HOURS", 24)

# ============ Diagnostics / Incident Mode ============

# Persist the full raw LQM tracker dict per link sample so reports can mine
# fields we have not promoted to columns yet. Trackers are small.
STORE_RAW_TRACKER = env_bool("STORE_RAW_TRACKER", True)

# Capture per-poll node health (uptime, load, memory) into node_health_history.
NODE_HEALTH_ENABLED = env_bool("NODE_HEALTH_ENABLED", True)
NODE_HEALTH_RETENTION_HOURS = env_int("NODE_HEALTH_RETENTION_HOURS", 24 * 31)

# Structured link state-change log (used by the flap report). Kept longer than
# RF history because it is tiny (one row per transition, not per sample).
LINK_STATE_LOG_RETENTION_DAYS = env_int("LINK_STATE_LOG_RETENTION_DAYS", 31)

# Incident mode: when a watched node's link drops or goes marginal, sample that
# one link hard (bidirectionally) for a short window instead of standing down.
INCIDENT_MODE_ENABLED = env_bool("INCIDENT_MODE_ENABLED", True)

# Comma-separated node-name substrings to watch closely (e.g. "w0gq-col").
# Empty string watches nothing; "*" watches every node.
def _parse_watched(raw):
    return [item.strip().lower() for item in (raw or "").split(",") if item.strip()]

WATCHED_NODES = _parse_watched(os.environ.get("WATCHED_NODES", "w0gq-col"))

# A link at/under this quality is "marginal" and worth incident probing.
INCIDENT_MARGINAL_QUALITY = env_int("INCIDENT_MARGINAL_QUALITY", 70)

# Mesh reachability probes: when the scanner can't poll a node but a reachable
# neighbor reports a live link to it, ask that neighbor to ping it. A success
# confirms "reachable via mesh"; a failure (neighbor hears it on RF but can't
# route to it) is strong evidence the node is really down/wedged.
MESH_PROBE_ENABLED = env_bool("MESH_PROBE_ENABLED", True)
# Cap probes per scan cycle and re-probe interval, to avoid flooding the mesh.
MESH_PROBE_MAX_PER_CYCLE = env_int("MESH_PROBE_MAX_PER_CYCLE", 8)
MESH_PROBE_COOLDOWN_SECONDS = env_int("MESH_PROBE_COOLDOWN_SECONDS", 300)
# A mesh probe result is "recent" (trusted for status) for this long.
MESH_PROBE_FRESH_SECONDS = env_int("MESH_PROBE_FRESH_SECONDS", 900)

# Poll connected tunnel neighbours Babel reports not routable when they answered a
# scanner poll or mesh probe this recently; flagged as routing errors (routing_errors.py).
POLL_UNROUTABLE_TUNNELS = env_bool("POLL_UNROUTABLE_TUNNELS", True)
UNROUTABLE_ANSWER_SECONDS = env_int("UNROUTABLE_ANSWER_SECONDS", 3600)

# --- Link Watch (link_watch.py): noise-floor watch and one-way link alarm ---
# Noise = signal - SNR from each radio's own LQM trackers, vs. a rolling
# baseline (same hour of day once NOISE_HOUR_MIN_DAYS days exist).
LINK_WATCH_ENABLED = env_bool("LINK_WATCH_ENABLED", True)
NOISE_JUMP_DB = env_int("NOISE_JUMP_DB", 5)              # dB above baseline to alarm
NOISE_CLEAR_DB = env_int("NOISE_CLEAR_DB", 2)            # dB above baseline to clear
NOISE_JUMP_SCANS = env_int("NOISE_JUMP_SCANS", 2)        # consecutive scans to raise/clear
NOISE_BASELINE_HOURS = env_int("NOISE_BASELINE_HOURS", 72)
NOISE_BASELINE_EXCLUDE_MINUTES = env_int("NOISE_BASELINE_EXCLUDE_MINUTES", 60)
NOISE_MIN_BASELINE_SAMPLES = env_int("NOISE_MIN_BASELINE_SAMPLES", 20)
NOISE_HOUR_MIN_DAYS = env_int("NOISE_HOUR_MIN_DAYS", 3)
# One-way: one end hears >= HIGH while the other hears <= LOW (LQ %), Babel
# cost infinite on one side with SNR >= SNR_OK both ways, or MAC-only identity.
ONE_WAY_HIGH_LQ = env_int("ONE_WAY_HIGH_LQ", 80)
ONE_WAY_LOW_LQ = env_int("ONE_WAY_LOW_LQ", 40)
ONE_WAY_SNR_OK = env_int("ONE_WAY_SNR_OK", 15)
ONE_WAY_SCANS = env_int("ONE_WAY_SCANS", 2)
ONE_WAY_ESCALATE_MINUTES = env_int("ONE_WAY_ESCALATE_MINUTES", 60)
ONE_WAY_FORGET_MINUTES = env_int("ONE_WAY_FORGET_MINUTES", 60)
# --- end Link Watch ---
# Maintenance windows (maintenance.py): alarms stay quiet this many minutes
# after a window ends while radios rejoin.
MAINTENANCE_GRACE_MINUTES = env_int("MAINTENANCE_GRACE_MINUTES", 10)
# Power-cut advisor (power_advisor.py): a neighbour stays "ok" while its
# median SNR of the radio after the cut is >= MIN_SNR + MARGIN (and its fade
# level >= MIN_SNR). 15 dB is AREDN LQM's default minimum SNR.
POWER_ADVISOR_MIN_SNR = env_int("POWER_ADVISOR_MIN_SNR", 15)
POWER_ADVISOR_MARGIN_DB = env_int("POWER_ADVISOR_MARGIN_DB", 6)

# --- Route Watch (route_watch.py): periodic traceroutes along key paths ---
ROUTE_WATCH_ENABLED = env_bool("ROUTE_WATCH_ENABLED", True)
ROUTE_WATCH_INTERVAL_MINUTES = env_int("ROUTE_WATCH_INTERVAL_MINUTES", 15)
ROUTE_BASELINE_HOURS = env_int("ROUTE_BASELINE_HOURS", 24)       # baseline = most common route in this window
ROUTE_BASELINE_MIN_RUNS = env_int("ROUTE_BASELINE_MIN_RUNS", 3)  # runs before a baseline exists
ROUTE_CHANGE_RUNS = env_int("ROUTE_CHANGE_RUNS", 2)              # runs in a row to raise / clear
ROUTE_DETOUR_HOPS = env_int("ROUTE_DETOUR_HOPS", 2)              # this many more hops = detour
ROUTE_HISTORY_RETENTION_DAYS = env_int("ROUTE_HISTORY_RETENTION_DAYS", 31)
ROUTE_FLAP_CHANGES = env_int("ROUTE_FLAP_CHANGES", 8)            # route switches in 24 h = a flapping site-to-site path
# --- end Route Watch ---

# --- Weather (weather.py): NWS observations to correlate with SNR/LQ ---
# api.weather.gov needs no key but asks for a User-Agent with a contact, e.g.
# "aredn-monitor (you@example.com)". Nothing personal is sent unless set here.
WEATHER_ENABLED = env_bool("WEATHER_ENABLED", True)
WEATHER_USER_AGENT = os.environ.get("WEATHER_USER_AGENT", "aredn-monitor (local)")
WEATHER_STATION = os.environ.get("WEATHER_STATION", "").strip().upper()  # empty = nearest to the mesh
WEATHER_POLL_MINUTES = env_int("WEATHER_POLL_MINUTES", 30)
WEATHER_BACKFILL_DAYS = env_int("WEATHER_BACKFILL_DAYS", 7)
WEATHER_TIMEOUT_SECONDS = env_int("WEATHER_TIMEOUT_SECONDS", 15)
# --- end Weather ---

# --- Scheduled iPerf + capacity view (capacity.py) ---
# Overnight iPerf runs on key links (RF links touching infrastructure plus any
# added on the Reports tab), both directions, trended night to night.
IPERF_SCHEDULE_ENABLED = env_bool("IPERF_SCHEDULE_ENABLED", True)
IPERF_SCHEDULE_START = os.environ.get("IPERF_SCHEDULE_START", "02:00")   # HH:MM in SCHEDULE_TIME_ZONE
IPERF_SCHEDULE_END = os.environ.get("IPERF_SCHEDULE_END", "04:30")       # stop starting tests after this
IPERF_SCHEDULE_ROUNDS = env_int("IPERF_SCHEDULE_ROUNDS", 2)              # passes over the key links per night
IPERF_SCHEDULE_GAP_SECONDS = env_int("IPERF_SCHEDULE_GAP_SECONDS", 30)   # pause between tests
CAPACITY_DROP_PCT = env_int("CAPACITY_DROP_PCT", 25)                     # last night this much below usual = flagged
# --- end Scheduled iPerf ---

# --- Link budget + terrain (link_budget.py) ---
# Ground elevations come from the Open-Meteo elevation API (no key; only the
# path's coordinates are sent) and are cached in SQLite; 0 = no terrain.
ELEVATION_ENABLED = env_bool("ELEVATION_ENABLED", True)
ELEVATION_API_URL = os.environ.get("ELEVATION_API_URL", "https://api.open-meteo.com/v1/elevation")
ELEVATION_TIMEOUT_SECONDS = env_int("ELEVATION_TIMEOUT_SECONDS", 15)
LINK_BUDGET_TX_DBM = env_int("LINK_BUDGET_TX_DBM", 25)   # AREDN does not report TX power
# --- end Link budget ---

# --- Weekly report (weekly_report.py) ---
# Saved every week (Reports tab "Weekly Report"); sent on the listed
# notification channels (email, discord, ntfy, webhook) when any are set.
WEEKLY_REPORT_ENABLED = env_bool("WEEKLY_REPORT_ENABLED", True)
WEEKLY_REPORT_DAY = os.environ.get("WEEKLY_REPORT_DAY", "sun").strip().lower()[:3]
WEEKLY_REPORT_TIME = os.environ.get("WEEKLY_REPORT_TIME", "07:00")
WEEKLY_REPORT_CHANNELS = [c.strip() for c in os.environ.get("WEEKLY_REPORT_CHANNELS", "").split(",") if c.strip()]
# --- end Weekly report ---
# Total incident capture window and gap between probe rounds, in seconds.
INCIDENT_DURATION = env_int("INCIDENT_DURATION_SECONDS", 90)
INCIDENT_PROBE_INTERVAL = env_int("INCIDENT_PROBE_INTERVAL_SECONDS", 5)
INCIDENT_PING_COUNT = env_int("INCIDENT_PING_COUNT", 3)


# ============ Incident Report (deterministic + optional AI summary) ============

# The deterministic evidence bundle always works offline. The AI narrative is
# opt-in and never in the live scan/outage path or the status-decision path.
INCIDENT_REPORT_AI_ENABLED = env_bool("INCIDENT_REPORT_AI_ENABLED", False)
INCIDENT_REPORT_MODEL = os.environ.get("INCIDENT_REPORT_MODEL", "claude-sonnet-4-6")
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")


# ============ VOIP Diagnostics ============

# Default voice codec for MOS + capacity math; the UI can override per test.
# 'mixed' is conservative (G.711 bitrate for capacity, G.729 loss model for MOS).
VOIP_CODEC = os.environ.get("VOIP_CODEC", "mixed")
# Per-call on-the-wire bitrate (kbps) by codec, for concurrent-call capacity.
VOIP_CODEC_KBPS = {'g711': 87, 'g729': 31, 'opus': 45, 'mixed': 87}
# Fraction of measured throughput usable for calls (leave headroom for signaling/jitter).
VOIP_CAPACITY_HEADROOM = float(os.environ.get("VOIP_CAPACITY_HEADROOM", "0.75"))
# Path MTU at/under which to warn (wireguard tunnels often need ~1420; RTP fragments below).
VOIP_WG_SAFE_MTU = env_int("VOIP_WG_SAFE_MTU", 1400)
# DF-bit ping payload sizes (descending) for the path-MTU sweep; +28 = IP+ICMP header.
VOIP_MTU_PROBE_SIZES = [1472, 1450, 1422, 1400, 1372, 1280]

# ---- Two-ended / one-ended streamed sessions (ported from voip_diag) ----
# Default stream characteristics resemble a 20ms-packtized RTP voice call.
VOIP_AGENT_PORT = env_int("VOIP_AGENT_PORT", 8765)      # agent HTTP control port
VOIP_PROBE_UDP_PORT = env_int("VOIP_PROBE_UDP_PORT", 8766)  # UDP stream + echo port
VOIP_STREAM_PPS = env_int("VOIP_STREAM_PPS", 50)
VOIP_STREAM_PACKET_BYTES = env_int("VOIP_STREAM_PACKET_BYTES", 172)
# Route refresh cadence during a session (seconds).
VOIP_SESSION_ROUTE_INTERVAL = env_int("VOIP_SESSION_ROUTE_INTERVAL", 30)
# Max session wall-clock length; the UI start button enforces nothing, this is a
# safety net so a forgotten test doesn't stream forever.
VOIP_SESSION_MAX_SECONDS = env_int("VOIP_SESSION_MAX_SECONDS", 2 * 3600)
# Only one streamed session runs at a time (it owns the UDP probe port).



# ---- Round 2 (TODO #29-46) ----
# Plan rollout tracker: a moved radio's RF links must be back within this.
ROLLOUT_LINK_GRACE_MINUTES = env_int("ROLLOUT_LINK_GRACE_MINUTES", 15)
# Automatic before/after verdict for channel/power/antenna changes.
CHANGE_VERDICT_ENABLED = env_bool("CHANGE_VERDICT_ENABLED", True)
CHANGE_VERDICT_HOURS = env_int("CHANGE_VERDICT_HOURS", 24)
CHANGE_VERDICT_MAX_AGE_DAYS = env_int("CHANGE_VERDICT_MAX_AGE_DAYS", 7)
# Service checks (services nodes advertise).
SERVICE_CHECK_ENABLED = env_bool("SERVICE_CHECK_ENABLED", True)
SERVICE_CHECK_INTERVAL_MINUTES = env_int("SERVICE_CHECK_INTERVAL_MINUTES", 15)
SERVICE_CHECK_FAILS = env_int("SERVICE_CHECK_FAILS", 2)
# While a service is failing it is checked this often (never less often than its interval).
SERVICE_CHECK_RETRY_MINUTES = env_int("SERVICE_CHECK_RETRY_MINUTES", 5)
# Services of a non-infrastructure node not seen for this many days are removed (0 = never).
SERVICE_OBSOLETE_DAYS = env_int("SERVICE_OBSOLETE_DAYS", 30)
# New node welcome.
WELCOME_ENABLED = env_bool("WELCOME_ENABLED", True)
WELCOME_WATCH_DAYS = env_int("WELCOME_WATCH_DAYS", 7)
# Antenna alignment mode: fastest allowed poll of one radio (seconds).
ALIGN_MIN_INTERVAL_SECONDS = float(os.environ.get("ALIGN_MIN_INTERVAL_SECONDS", "1.0"))
ALIGN_TIMEOUT_SECONDS = env_int("ALIGN_TIMEOUT_SECONDS", 5)
# WiFi survey: on demand only unless enabled (a scan briefly takes the radio off its channel).
WIFI_SURVEY_ENABLED = env_bool("WIFI_SURVEY_ENABLED", False)
WIFI_SURVEY_HOUR = env_int("WIFI_SURVEY_HOUR", 3)
WIFI_SURVEY_MAX_AGE_DAYS = env_int("WIFI_SURVEY_MAX_AGE_DAYS", 14)
# Database backups.
BACKUP_ENABLED = env_bool("BACKUP_ENABLED", True)
BACKUP_DIR = os.environ.get("BACKUP_DIR", "backups")
BACKUP_KEEP = env_int("BACKUP_KEEP", 4)
BACKUP_TIME = os.environ.get("BACKUP_TIME", "03:30")
BACKUP_MOUNT = os.environ.get("BACKUP_MOUNT", "")   # if set, must be mounted for a backup to run
# Login for changes: when a password is set (here or on the Admin page), every
# action (POST/PATCH/DELETE) needs a login; reading stays open.
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
# Trust a reverse proxy's authenticated-user header instead (e.g. "X-Remote-User").
AUTH_PROXY_HEADER = os.environ.get("AUTH_PROXY_HEADER", "")
AUTH_SESSION_HOURS = env_int("AUTH_SESSION_HOURS", 12)
# Distributed status (multi-collector rules).
DIST_RECENT_SECONDS = env_int("DIST_RECENT_SECONDS", 900)
DIST_HEALTHY_SECONDS = env_int("DIST_HEALTHY_SECONDS", 900)
DIST_DOWN_MIN_COLLECTORS = env_int("DIST_DOWN_MIN_COLLECTORS", 2)
DIST_DOWN_MIN_FAILS = env_int("DIST_DOWN_MIN_FAILS", 2)

# Prometheus (TODO #63-68, #74): extra node details from a Prometheus that
# already scrapes AREDN's /cgi-bin/metrics. Empty = off; our own polling is unchanged.
PROMETHEUS_URL = os.environ.get("PROMETHEUS_URL", "http://w0gsk-ubuntu:9090")
PROMETHEUS_TIMEOUT_SECONDS = env_int("PROMETHEUS_TIMEOUT_SECONDS", 10)
PROMETHEUS_POLL_MINUTES = env_int("PROMETHEUS_POLL_MINUTES", 10)
# Optional Grafana dashboard linked from the node page and embeds.
GRAFANA_URL = os.environ.get("GRAFANA_URL", "http://w0gsk-ubuntu:3125/grafanau/d/fLi0yXAWk/aredn-w0gsk")
# Resource alarms (prom_watch.py).
RESOURCE_MEM_LOW_PCT = env_int("RESOURCE_MEM_LOW_PCT", 10)
RESOURCE_FLASH_LOW_PCT = env_int("RESOURCE_FLASH_LOW_PCT", 10)
RESOURCE_CPU_BUSY_PCT = env_int("RESOURCE_CPU_BUSY_PCT", 90)
RESOURCE_LEAK_DAYS = env_int("RESOURCE_LEAK_DAYS", 3)
RESOURCE_LEAK_HORIZON_DAYS = env_int("RESOURCE_LEAK_HORIZON_DAYS", 7)
ROUTE_DROP_PCT = env_int("ROUTE_DROP_PCT", 30)
# MCS alarm: transmit rate this much below its usual while SNR is within MCS_SNR_HOLD_DB.
MCS_RATE_DROP_PCT = env_int("MCS_RATE_DROP_PCT", 40)
MCS_SNR_HOLD_DB = env_int("MCS_SNR_HOLD_DB", 3)
# Spectrum scan reminders (spectrum_view.py).
SCAN_REMINDER_DAYS = env_int("SCAN_REMINDER_DAYS", 14)
# Hourly watch: infrastructure RF links far below their potential (link_potential.py).
LINK_POTENTIAL_WATCH_ENABLED = env_bool("LINK_POTENTIAL_WATCH_ENABLED", True)
# Radio details over SSH (ssh_collect.py): key login only, runs once the key file exists.
SSH_COLLECT_ENABLED = env_bool("SSH_COLLECT_ENABLED", True)
SSH_EXE = os.environ.get("SSH_EXE", "")                  # empty = Windows OpenSSH, else ssh on PATH
SSH_KEYGEN_EXE = os.environ.get("SSH_KEYGEN_EXE", "")
SSH_KEY_PATH = os.environ.get("SSH_KEY_PATH", os.path.join(os.path.dirname(os.path.abspath(__file__)), "ssh", "aredn_monitor_ed25519"))
SSH_KNOWN_HOSTS = os.environ.get("SSH_KNOWN_HOSTS", os.path.join(os.path.dirname(os.path.abspath(__file__)), "ssh", "known_hosts"))
SSH_PORT = env_int("SSH_PORT", 2222)
SSH_USER = os.environ.get("SSH_USER", "root")
SSH_NODES = os.environ.get("SSH_NODES", "")              # extra nodes besides infrastructure, comma separated
SSH_TIMEOUT_SECONDS = env_int("SSH_TIMEOUT_SECONDS", 60)
SSH_CONNECT_TIMEOUT_SECONDS = env_int("SSH_CONNECT_TIMEOUT_SECONDS", 10)
SSH_INTERVAL_MINUTES = env_int("SSH_INTERVAL_MINUTES", 30)
SSH_SLOW_HOURS = env_int("SSH_SLOW_HOURS", 24)
SSH_RETRY_HOURS = env_int("SSH_RETRY_HOURS", 6)
SSH_SNAPSHOT_KEEP = env_int("SSH_SNAPSHOT_KEEP", 7)
SSH_CHAIN_IMBALANCE_DB = env_int("SSH_CHAIN_IMBALANCE_DB", 10)
# ssh_health.py alarms
SSH_RETRY_RATIO = float(os.environ.get("SSH_RETRY_RATIO", "0.5"))   # tx retries per tx packet
SSH_RETRY_MIN_PPS = env_int("SSH_RETRY_MIN_PPS", 20)                # ...with at least this much traffic
SSH_RECONNECTS_PER_DAY = env_int("SSH_RECONNECTS_PER_DAY", 3)
SSH_EXT_BUSY_PCT = env_int("SSH_EXT_BUSY_PCT", 20)                  # airtime busy with energy the radio cannot decode
SSH_RX_ERROR_PCT = env_int("SSH_RX_ERROR_PCT", 20)                  # received MPDUs failing FCS / MIC / decrypt
SSH_ETH_FLAPS_PER_HOUR = env_int("SSH_ETH_FLAPS_PER_HOUR", 2)
SSH_CLOCK_SKEW_SECONDS = env_int("SSH_CLOCK_SKEW_SECONDS", 120)
SSH_PHY_RESETS_PER_HOUR = env_int("SSH_PHY_RESETS_PER_HOUR", 30)    # ath10k "PDEV resets" (firmware resets the PHY)
# fw_stats timeouts in a row before a radio's fw_stats is backed off; a
# backed-off radio is retried once every SSH_FW_STATS_RETRY_DAYS, on a slow run
# (each timeout logs "failed to request fw stats: -145" in the node's syslog).
SSH_FW_STATS_BACKOFF_FAILS = env_int("SSH_FW_STATS_BACKOFF_FAILS", 3)
SSH_FW_STATS_RETRY_DAYS = env_int("SSH_FW_STATS_RETRY_DAYS", 7)
# Asterisk PBX status over SSH (pbx_status.py). The PBXs are a setting edited on
# the VoIP & Phones page; these are the defaults for a new entry and the timing.
PBX_STATUS_ENABLED = env_bool("PBX_STATUS_ENABLED", True)
PBX_INTERVAL_MINUTES = env_int("PBX_INTERVAL_MINUTES", 5)
PBX_SSH_PORT = env_int("PBX_SSH_PORT", 22)
PBX_SSH_USER = os.environ.get("PBX_SSH_USER", "root")
PBX_UNREACHABLE_RUNS = env_int("PBX_UNREACHABLE_RUNS", 2)   # checks in a row before a phone / PBX alarm
PBX_HISTORY_DAYS = env_int("PBX_HISTORY_DAYS", 7)
# A TDWR airport weather radar (5600-5650 MHz) within range of the mesh. The
# nearest to Cedar Rapids are Chicago, Milwaukee and Minneapolis (300+ km), so
# off: 5600-5650 is then only "below the ham band" and 5650-5660 is not penalised.
TDWR_NEARBY = env_bool("TDWR_NEARBY", False)
# Phone connectivity (phones.py): ping every listed phone after each committed scan.
PHONE_PING_ENABLED = env_bool("PHONE_PING_ENABLED", True)
PHONE_PING_COUNT = env_int("PHONE_PING_COUNT", 3)
PHONE_PING_TIMEOUT_SECONDS = env_int("PHONE_PING_TIMEOUT_SECONDS", 2)
PHONE_PING_FAILS = env_int("PHONE_PING_FAILS", 2)

# ---- Round 7 ----
# History rollup (rollup.py): raw link_history scan samples kept this many days,
# hourly aggregates this many (0 = forever).
LINK_HISTORY_RAW_DAYS = env_int("LINK_HISTORY_RAW_DAYS", 30)
ROLLUP_RETENTION_DAYS = env_int("ROLLUP_RETENTION_DAYS", 400)
# Audit log of changes made through the API (audit.py).
AUDIT_RETENTION_DAYS = env_int("AUDIT_RETENTION_DAYS", 365)
# Incidents (incidents.py): group events that share one cause.
INCIDENTS_ENABLED = env_bool("INCIDENTS_ENABLED", True)
INCIDENT_SITE_MIN_RADIOS = env_int("INCIDENT_SITE_MIN_RADIOS", 2)
INCIDENT_CUTOFF_MIN_NODES = env_int("INCIDENT_CUTOFF_MIN_NODES", 3)
# Slow degradation watch (degradation.py): daily trend of SNR / LQ per RF direction.
DEGRADE_WATCH_ENABLED = env_bool("DEGRADE_WATCH_ENABLED", True)
DEGRADE_DAYS = env_int("DEGRADE_DAYS", 30)
DEGRADE_MIN_DAYS = env_int("DEGRADE_MIN_DAYS", 10)
DEGRADE_DB_PER_MONTH = float(os.environ.get("DEGRADE_DB_PER_MONTH", "3"))
DEGRADE_LQ_PER_MONTH = float(os.environ.get("DEGRADE_LQ_PER_MONTH", "10"))
DEGRADE_MIN_R2 = float(os.environ.get("DEGRADE_MIN_R2", "0.4"))
# Storm warning (storm.py): NWS hourly forecast vs measured rain fade.
STORM_WARNING_ENABLED = env_bool("STORM_WARNING_ENABLED", True)
STORM_HOURS_AHEAD = env_int("STORM_HOURS_AHEAD", 12)
STORM_POP_PCT = env_int("STORM_POP_PCT", 60)
STORM_FADE_DB = float(os.environ.get("STORM_FADE_DB", "3"))
STORM_FADE_DAYS = env_int("STORM_FADE_DAYS", 30)
# Noise source finder (noise_source.py).
NOISE_SOURCE_WINDOW_MINUTES = env_int("NOISE_SOURCE_WINDOW_MINUTES", 30)
NOISE_SOURCE_RADIUS_KM = env_int("NOISE_SOURCE_RADIUS_KM", 30)
# Tunnel health (tunnels.py): below this health % over an hour = tunnel_degraded.
TUNNEL_HEALTH_PCT = env_int("TUNNEL_HEALTH_PCT", 80)
# Call quality per node from the ping rounds (call_quality.py).
CALL_JITTER_WARN_MS = env_int("CALL_JITTER_WARN_MS", 20)
CALL_JITTER_CRIT_MS = env_int("CALL_JITTER_CRIT_MS", 50)
CALL_MOS_WARN = float(os.environ.get("CALL_MOS_WARN", "3.6"))
CALL_MOS_CRIT = float(os.environ.get("CALL_MOS_CRIT", "3.1"))
# Syslog receiver (syslog_rx.py). Off by default: AREDN nodes send to one log
# server ("Remote logging" in Advanced Configuration), today NM5PB's.
SYSLOG_ENABLED = env_bool("SYSLOG_ENABLED", False)
SYSLOG_HOST = os.environ.get("SYSLOG_HOST", "0.0.0.0")
SYSLOG_PORT = env_int("SYSLOG_PORT", 514)
SYSLOG_RETENTION_DAYS = env_int("SYSLOG_RETENTION_DAYS", 31)
# How often the SSH collector reads each node's log (logread) on its regular
# runs; never more often than every 15 minutes. Pull now from the node page.
SYSLOG_PULL_MINUTES = env_int("SYSLOG_PULL_MINUTES", 15)
# NM5PB's CommDeck log collector (the W0GQ nodes' Remote logging server):
# its /api/ops/logs (newest 2000 lines, all nodes, no login) is read every
# COMMDECK_LOGS_MINUTES into the Node Logs store (source 'commdeck'); 0 = off.
COMMDECK_URL = os.environ.get("COMMDECK_URL", "http://meshnoc-nm5pb-lin01.local.mesh").rstrip("/")
COMMDECK_LOGS_MINUTES = env_int("COMMDECK_LOGS_MINUTES", 5)
# Fast SSH runs skip reading the log of nodes CommDeck already collects
# (a CommDeck line within COMMDECK_FRESH_MINUTES); slow runs still read it.
SSH_LOGREAD_SKIP_COMMDECK = env_bool("SSH_LOGREAD_SKIP_COMMDECK", True)
COMMDECK_FRESH_MINUTES = env_int("COMMDECK_FRESH_MINUTES", 60)
# Syslog review (TODO #163, syslog_review.py): message templates counted per
# node and hour; flags serious, new, spiking and constant message types.
SYSLOG_REVIEW_ENABLED = env_bool("SYSLOG_REVIEW_ENABLED", True)
SYSLOG_REVIEW_MINUTES = env_int("SYSLOG_REVIEW_MINUTES", 5)
SYSLOG_REVIEW_MAX_ROWS = env_int("SYSLOG_REVIEW_MAX_ROWS", 200000)   # lines per run (first run catches up over several)
SYSLOG_REVIEW_BACKFILL_DAYS = env_int("SYSLOG_REVIEW_BACKFILL_DAYS", 14)
SYSLOG_REVIEW_KEEP_DAYS = env_int("SYSLOG_REVIEW_KEEP_DAYS", 45)
SYSLOG_REVIEW_BASE_DAYS = env_int("SYSLOG_REVIEW_BASE_DAYS", 7)
SYSLOG_REVIEW_LEARN_DAYS = env_int("SYSLOG_REVIEW_LEARN_DAYS", 3)
SYSLOG_REVIEW_SPIKE_FACTOR = env_int("SYSLOG_REVIEW_SPIKE_FACTOR", 10)
SYSLOG_REVIEW_SPIKE_MIN = env_int("SYSLOG_REVIEW_SPIKE_MIN", 50)
SYSLOG_REVIEW_LOUD_PER_DAY = env_int("SYSLOG_REVIEW_LOUD_PER_DAY", 300)
# The authenticated CommDeck syslog API (cursor paging, real levels, every
# record): used when a token and the CA certificate are present in
# COMMDECK_DIR (default <data folder>/commdeck: `token`, and any `*.crt`),
# else the open dashboard feed above. COMMDECK_TOKEN overrides the token file.
COMMDECK_API_URL = os.environ.get("COMMDECK_API_URL", "https://10.246.137.98:5110").rstrip("/")
COMMDECK_DIR = os.environ.get("COMMDECK_DIR", os.path.join(os.path.dirname(os.path.abspath(DATABASE_PATH)), "commdeck"))
COMMDECK_TOKEN = os.environ.get("COMMDECK_TOKEN", "")
COMMDECK_FIRST_HOURS = env_int("COMMDECK_FIRST_HOURS", 48)   # history read on the first API pull
COMMDECK_MAX_PAGES = env_int("COMMDECK_MAX_PAGES", 25)       # pages of 2000 per run
# Time zone labels (local_time.py): every stored and shown time is local time in
# the official zone (OFFICIAL_TIME_NODE below); its name and abbreviations come
# from official_time.py unless these are set.
TIME_ZONE_NAME = os.environ.get("TIME_ZONE_NAME", "")
TIME_ZONE_ABBRS = tuple(os.environ["TIME_ZONE_ABBRS"].split(",")[:2]) if os.environ.get("TIME_ZONE_ABBRS") else ()
# Node clock / time-zone check (node_clock.py, hygiene "official time").
NODE_CLOCK_ENABLED = env_bool("NODE_CLOCK_ENABLED", True)
NODE_CLOCK_HOURS = env_int("NODE_CLOCK_HOURS", 6)
NODE_CLOCK_MAX_OFFSET_MINUTES = env_int("NODE_CLOCK_MAX_OFFSET_MINUTES", 10)
# end Round 7


def is_watched_node(node_name):
    """Return True when this node should get incident-mode attention."""
    if not node_name:
        return False
    if "*" in WATCHED_NODES:
        return True
    name = node_name.lower()
    return any(token in name for token in WATCHED_NODES)

# Official network time (official_time.py): the time zone set on this node is
# the club's official time; the monitor stores, shows and schedules in it.
OFFICIAL_TIME_NODE = os.environ.get("OFFICIAL_TIME_NODE", "w0gq-col-ac3").strip().lower()
OFFICIAL_TIME_ZONE_DEFAULT = os.environ.get("OFFICIAL_TIME_ZONE_DEFAULT", "UTC")
# Night and morning jobs (weekly report, overnight iPerf, backups, nightly
# self-test, WiFi survey) keep their times on this zone's wall clock, so they
# stay at the club's quiet local hours (and follow daylight saving) while
# everything else runs on official time.
SCHEDULE_TIME_ZONE = os.environ.get("SCHEDULE_TIME_ZONE", "America/Chicago")
OFFICIAL_TIME_ACTIVATE = env_bool("OFFICIAL_TIME_ACTIVATE", True)   # 0 = keep the process zone (tests)
