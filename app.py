"""
AREDN Network Monitor - Flask Application
Main entry point for the web application
"""

# Use the OS resolver instead of eventlet's greendns. greendns reads DNS
# servers from every adapter (including disconnected ones on Windows) and
# times out before reaching the mesh node's DNS, so localnode.local.mesh
# fails to resolve. Must be set before eventlet is imported.
import os
import re
import struct
os.environ.setdefault('EVENTLET_NO_GREENDNS', 'yes')

# Monkey-patch standard library for eventlet compatibility
# MUST be done before any other imports that use threading
import eventlet
eventlet.monkey_patch()

from flask import Flask, render_template, jsonify, request, send_from_directory, abort, Response
from flask_socketio import SocketIO, emit
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.executors.pool import ThreadPoolExecutor
import logging
import atexit
import signal
import time
import os
import html
from datetime import datetime, timedelta

import config
# Official time zone (W0GQ-COL-AC3's setting) before anything reads the clock
# zone: the scheduler below takes it from TZ when it is built.
import official_time
official_time.activate()
import database
import scanner
import rf_stats
import gateway
import reports
import health_score
import heatmap
import swimlanes
import unreachable
import uptime
import cleanup
import link_diagnostics
import infra_audit
import drift
import aim_check
import power_advisor
import airtime
import change_log
import notes
import channel_map
import spectrum_view
import band_check
import channel_planner
import link_watch
import route_watch
import power_steps
import users
import user_alerts
import status_notes
import node_inventory
import syslog_review
import path_view
import spof
import site_dashboard
import capacity
import weekly_report
import link_budget
import site_matrix
import collector_health
import weather
import link_health
import mesh_diagnostics
import mac_identity
import finding_times
import deleted_nodes
import incident_report
import troubleshoot
import dtd_ping
import node_selftest
import selftest_history
import radio_plan
import hop_loss
import babel_routes
import voip
import voip_session
import couch_client
import notify
import maintenance
import rollout
import firmware_plan
import monthly
import whats_new
import change_verdict
import ghost_trackers
import wifi_survey
import babel_view
import service_check
import push_monitors
import hygiene
import playback
import waterfall
import auth
import db_care
import distributed_status
import welcome
import align
import club_report
import prom_source
import prom_watch
import link_alerts
import phones
import pbx_status
import link_potential
import ssh_collect
import ssh_traffic
import embeds
# Round 7
import rollup
import audit
import incidents
import suppressions
import acks
import degradation
import storm
import noise_source
import tunnels
import tape
import call_quality
import iface_traffic
import services_catalog
import search
import route_traffic
import version
import syslog_rx
import boards
import public_status
import local_time
import node_clock
import node_contact

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Initialize Flask app
app = Flask(__name__)
app.context_processor(local_time.template_globals)
app.config['SECRET_KEY'] = 'aredn-monitor-secret-key'
# Login for changes (auth.py): random per-install session key, and a guard
# that asks for a login on actions once a password is set.
auth.install(app)
# Audit log of every change made through the API (audit.py).
audit.install(app)

# Initialize SocketIO
socketio = SocketIO(app, cors_allowed_origins="*", async_mode='eventlet')

# Initialize scheduler with eventlet-compatible executor
# Use a small thread pool since eventlet monkey-patches threading
executors = {
    'default': ThreadPoolExecutor(max_workers=3),
    # The network scan has its own worker: behind long jobs in the shared pool
    # (SSH, Route Watch, iPerf) its one-shot job was dropped as missed after
    # the 60 s grace and nothing re-armed it (no scans 12:33-18:54 on 2026-12-07).
    'scan': ThreadPoolExecutor(max_workers=1),
}
job_defaults = {
    'coalesce': True,  # Combine multiple pending executions into one
    'max_instances': 1,  # Only one instance of each job at a time
    'misfire_grace_time': 60  # Allow 60 seconds grace period for misfires
}
scheduler = BackgroundScheduler(executors=executors, job_defaults=job_defaults,
                                timezone=official_time.zone())

# Track scan state
scan_state = {
    'is_scanning': False,
    'last_scan': None,
    'last_result': None,
    'last_scan_finished': None  # Timestamp when last scan completed
}

# Minimum gap between scans (seconds)
MIN_SCAN_GAP = 10

# Track active ping sessions per client (sid -> {node_name, session_id})
active_ping_sessions = {}
ping_session_counter = 0


def get_poll_interval_seconds():
    """Get configured scan interval with the same bounds as the settings API."""
    try:
        return max(10, min(600, int(database.get_setting('poll_interval', config.POLL_INTERVAL))))
    except (TypeError, ValueError):
        return config.POLL_INTERVAL


def auto_scan_enabled():
    """Return whether automatic network scanning is enabled."""
    return database.get_setting('auto_scan', 'true') == 'true'


def selected_scan_enabled():
    """Return whether scans should be limited to selected nodes."""
    return database.get_setting('scan_selected_only', 'false') == 'true'


def run_configured_scan():
    """Run the currently configured scan mode."""
    if not selected_scan_enabled():
        return scanner.run_scan()

    selected_names = database.get_selected_node_names()
    result = {
        'nodes_found': 0,
        'links_found': 0,
        'nodes_visited': 0,
        'max_depth_reached': 0,
        'errors': [],
        'events': [],
        'timestamp': datetime.now().isoformat(),
        'starting_node_error': None,
        'aborted': False,
        'selected_scan': True,
        'selected_nodes': selected_names,
        'inactive_nodes': [],
        'dropped_links': []
    }

    if not selected_names:
        result['errors'].append('Selected-node scan mode is enabled, but no nodes are selected')
        return result

    for node_name in selected_names:
        node = database.get_node(node_name)
        if not node or not node.get('ip'):
            result['errors'].append(f'Selected node "{node_name}" has no pollable IP address')
            continue

        node_result = scanner.run_targeted_scan(node['ip'], max_depth=0, target_name=node_name)
        result['events'].extend(node_result.get('events', []))
        if node_result.get('aborted'):
            # Lost the starting node: stop, the remaining nodes can't be judged.
            result['aborted'] = True
            result['starting_node_error'] = node_result.get('starting_node_error')
            result['errors'].extend(node_result.get('errors', []))
            break
        result['nodes_found'] += node_result.get('nodes_found', 0)
        result['links_found'] += node_result.get('links_found', 0)
        result['nodes_visited'] += node_result.get('nodes_visited', 0)
        result['max_depth_reached'] = max(
            result['max_depth_reached'],
            node_result.get('max_depth_reached', 0)
        )
        result['errors'].extend(node_result.get('errors', []))

    result['timestamp'] = datetime.now().isoformat()
    return result


def schedule_next_network_scan(delay_seconds=None):
    """Schedule one automatic network scan after the requested delay."""
    if not auto_scan_enabled():
        job = scheduler.get_job('network_scan')
        if job:
            scheduler.remove_job('network_scan')
        return

    delay = get_poll_interval_seconds() if delay_seconds is None else delay_seconds
    run_at = datetime.now() + timedelta(seconds=delay)
    scheduler.add_job(
        scheduled_scan,
        'date',
        run_date=run_at,
        id='network_scan',
        replace_existing=True,
        executor='scan',
        misfire_grace_time=None,   # run however late; a missed one-shot would end the chain
    )
    scan_state['next_scan_at'] = run_at
    logger.info(f"Next automatic scan scheduled for {run_at.isoformat(timespec='seconds')}")


SCAN_WATCHDOG_GRACE_S = 300
_scan_watchdog_state = {'stuck_logged': False}


def scan_watchdog():
    """Every 5 min: re-arm automatic scans when no scan is running and none is
    booked (or the booked one is long overdue), so scanning can't stop for good.
    A scan running far too long is logged once (not restarted: it may finish)."""
    if not auto_scan_enabled():
        return None
    now = datetime.now()
    interval = get_poll_interval_seconds()
    if scan_state['is_scanning']:
        started = scan_state.get('scan_started_at')
        if started and (now - started).total_seconds() > max(1800, 4 * interval):
            if not _scan_watchdog_state['stuck_logged']:
                _scan_watchdog_state['stuck_logged'] = True
                database.log_event('scan_stuck', None,
                                   f"Network scan running since {started:%H:%M} and not finished", 'warning')
            return 'stuck'
        return None
    _scan_watchdog_state['stuck_logged'] = False
    job = scheduler.get_job('network_scan')
    due = getattr(job, 'next_run_time', None) if job else None
    if due is not None and (now - due.replace(tzinfo=None)).total_seconds() < SCAN_WATCHDOG_GRACE_S:
        return None
    finished = scan_state.get('last_scan_finished')
    if job is None and finished and (now - finished).total_seconds() < interval + SCAN_WATCHDOG_GRACE_S:
        return None
    logger.warning("Scan watchdog: no automatic scan booked; scheduling one now")
    database.log_event('scan_rearmed', None,
                       'Automatic scans had stopped (no scan booked); the watchdog started them again', 'warning')
    schedule_next_network_scan(delay_seconds=5)
    return 'rearmed'


def scheduled_scan():
    """Background task to scan the network"""
    global scan_state

    if scan_state['is_scanning']:
        logger.warning("Scan already in progress, skipping")
        return

    # Ensure minimum gap between scans
    if scan_state['last_scan_finished']:
        elapsed = (datetime.now() - scan_state['last_scan_finished']).total_seconds()
        if elapsed < MIN_SCAN_GAP:
            wait_time = MIN_SCAN_GAP - elapsed
            logger.info(f"Waiting {wait_time:.1f}s before starting scan (minimum gap: {MIN_SCAN_GAP}s)")
            socketio.sleep(wait_time)

    scan_state['is_scanning'] = True
    scan_state['scan_started_at'] = datetime.now()

    # Notify clients that scan is starting
    socketio.emit('scan_started', {'timestamp': datetime.now().isoformat()})

    scan_started = time.monotonic()
    try:
        result = run_configured_scan()
        scan_state['last_scan'] = result['timestamp']
        scan_state['last_result'] = result

        # Starting-node health: measure DNS/connect/HTTP to the starting node
        # (and the LAN gateway if that fails) off the scan path.
        socketio.start_background_task(collector_health.record, 'scan', result,
                                       int((time.monotonic() - scan_started) * 1000))

        # Check if starting node was unreachable
        if result.get('starting_node_error'):
            socketio.emit('starting_node_error', {
                'error': result['starting_node_error'],
                'timestamp': datetime.now().isoformat()
            })
            logger.error(f"Starting node error: {result['starting_node_error']}")

        if result.get('aborted'):
            # Results were discarded; skip RF history/probing (they'd act on
            # stale state or fail for our own lack of connectivity).
            for event in result.get('events', []):
                socketio.emit('new_event', event)
            socketio.emit('scan_aborted', {
                'error': result.get('starting_node_error'),
                'timestamp': result['timestamp']
            })
            return

        # Record RF link stats (quality/SNR) to history
        if config.RF_STATS_ENABLED:
            rf_stats.record_rf_link_stats()

        # --- Link Watch: noise-floor and one-way link detectors (transitions only) ---
        if config.LINK_WATCH_ENABLED:
            try:
                for event in link_watch.run_after_scan():
                    socketio.emit('new_event', event)
            except Exception as exc:
                logger.error("Link watch error: %s", exc)
        # --- end Link Watch ---

        # Channel-plan rollouts, new-node welcomes and per-link alert rules, from what this scan stored.
        for task in (rollout.check, firmware_plan.check, welcome.after_scan, link_alerts.evaluate,
                     incidents.after_scan, tunnels.check, call_quality.check, noise_source.check,
                     _sync_services_catalog, radio_plan.after_scan):
            try:
                for event in task():
                    socketio.emit('new_event', event)
            except Exception as exc:
                logger.error("%s error: %s", task.__module__, exc)

        # Phone connectivity: refresh the phone list and ping every phone once (off the scan path).
        if config.PHONE_PING_ENABLED:
            socketio.start_background_task(run_phone_pings_task)

        # Kick off high-rate incident probing for any watched link in trouble.
        if config.INCIDENT_MODE_ENABLED:
            rf_stats.maybe_run_incident_probes(socketio)

        # Ask neighbors to confirm reachability of nodes we couldn't poll, so we
        # can tell "reachable via mesh" from "really down". Background task.
        if config.MESH_PROBE_ENABLED:
            socketio.start_background_task(rf_stats.probe_mesh_reachability, socketio)

        # Emit notifications for dropped links
        for link in result.get('dropped_links', []):
            socketio.emit('link_dropped', {
                'source': link['source'],
                'target': link['target'],
                'type': link['type']
            })

        # Emit notifications for inactive nodes
        for node in result.get('inactive_nodes', []):
            socketio.emit('node_inactive', {
                'node': node['name'],
                'ip': node.get('ip')
            })

        # Emit all events from this scan for real-time log updates
        for event in result.get('events', []):
            socketio.emit('new_event', event)

        # Get updated network data
        network_data = database.get_network_graph_data()

        # Notify clients with updated data
        socketio.emit('scan_complete', {
            'result': result,
            'network': network_data
        })

    except Exception as e:
        logger.error(f"Scan error: {e}")
        socketio.emit('scan_error', {'error': str(e)})
        socketio.start_background_task(collector_health.record, 'scan', None,
                                       int((time.monotonic() - scan_started) * 1000), str(e))

    finally:
        scan_state['is_scanning'] = False
        scan_state['last_scan_finished'] = datetime.now()
        schedule_next_network_scan()


# ============ Web Routes ============

@app.route('/')
def index():
    """Main page"""
    return render_template('index.html')


@app.route('/nodes/<name>')
def node_page(name):
    """Full node information page."""
    return render_template('node.html', node_name=name.lower())


@app.route('/sites/<code>')
def site_page(code):
    """Site dashboard page (site_dashboard.py)."""
    return render_template('site.html', site_code=code.upper())


@app.route('/field/')
@app.route('/field')
def field_page():
    """Field mode (phone, installable): map, node list, alignment."""
    return render_template('field.html')


@app.route('/field/align')
def field_align_page():
    return render_template('align.html', node_name=(request.args.get('node') or '').lower(),
                           peer_name=(request.args.get('peer') or '').lower())


@app.route('/field/sw.js')
def field_service_worker():
    # Served from /field/ so its scope is the field pages only; the main app
    # is never controlled by it.
    resp = send_from_directory(os.path.join(app.root_path, 'static', 'field'), 'sw.js')
    resp.headers['Cache-Control'] = 'no-cache'
    resp.headers['Service-Worker-Allowed'] = '/field/'
    return resp


@app.route('/field/manifest.webmanifest')
def field_manifest():
    resp = send_from_directory(os.path.join(app.root_path, 'static', 'field'), 'manifest.webmanifest')
    resp.headers['Content-Type'] = 'application/manifest+json'
    return resp


@app.route('/admin')
def admin_page():
    return render_template('admin.html')


@app.route('/report/club')
def club_report_page():
    return render_template('club_report.html', r=club_report.build(request.args.get('days', 30, type=int)))


def _club_status_args():
    a = request.args
    flag = lambda k: a.get(k) == '1' if a.get('set') else k != 'ips'  # VoIP and checklist on, IPs off by default
    days = min(max(a.get('days', 30, type=int), 1), 31)
    return days, flag('voip'), flag('hygiene'), flag('ips')


@app.route('/export/club-status')
def club_status_page():
    """Preview of the club website status fragment with Copy / Download."""
    days, voip, hyg, ips = _club_status_args()
    frag = public_status.render(public_status.build(days, include_ips=ips), hygiene_details=hyg, voip=voip)
    q = request.query_string.decode()
    return render_template('club_status.html', fragment=frag, days=days, voip=voip, hygiene=hyg, ips=ips,
                           download_url='/export/club-status.html?download=1' + ('&' + q if q else ''))


@app.route('/export/club-status.html')
def club_status_fragment():
    """The bare HTML fragment (inline styles, no scripts) for pasting into a CMS."""
    days, voip, hyg, ips = _club_status_args()
    frag = public_status.render(public_status.build(days, include_ips=ips), hygiene_details=hyg, voip=voip)
    headers = {'Content-Disposition': 'attachment; filename="mesh-status.html"'} if request.args.get('download') else {}
    return Response(frag, mimetype='text/html', headers=headers)


@app.route('/api/reports/club-status')
def api_club_status():
    days, _, _, ips = _club_status_args()
    return jsonify(public_status.build(days, include_ips=ips))


# ============ API Routes ============

@app.context_processor
def inject_version():
    """Build number (version.py) for every page header."""
    return {'app_version': version.get()}


@app.url_defaults
def static_cache_buster(endpoint, values):
    """url_for('static', ...) gets ?v=<build>, so every update loads fresh CSS/JS
    (the wall display and long-open tabs kept old files from the cache)."""
    if endpoint == 'static' and 'v' not in values:
        values['v'] = version.get()


@app.route('/api/health')
def api_get_health():
    """Get app health and optional CouchDB connectivity."""
    couch_status = {
        'configured': bool(config.COUCH_URL),
        'ok': None,
        'error': None
    }

    client = couch_client.configured_client()
    if client:
        try:
            client.health()
            couch_status['ok'] = True
        except Exception as exc:
            couch_status['ok'] = False
            couch_status['error'] = str(exc)

    return jsonify({
        'ok': True,
        'app': 'aredn-network-monitor',
        'version': version.get(),
        'collector_id': config.COLLECTOR_ID,
        'collector_site': config.COLLECTOR_SITE,
        'couchdb': couch_status
    })


@app.route('/api/collectors')
def api_get_collectors():
    """Get known collectors from replicated heartbeat observations."""
    client = couch_client.configured_client()
    if not client:
        return jsonify([{
            'collector_id': config.COLLECTOR_ID,
            'collector_site': config.COLLECTOR_SITE,
            'last_heartbeat': scan_state['last_scan'],
            'source': 'local_runtime'
        }])

    try:
        docs = client.find(
            selector={'type': 'collector_heartbeat'},
            sort=[{'observed_at': 'desc'}],
            limit=500
        )
    except Exception as exc:
        return jsonify({'error': str(exc), 'collectors': []}), 503

    collectors = {}
    for doc in docs:
        collector_id = doc.get('collector_id')
        if not collector_id or collector_id in collectors:
            continue
        collectors[collector_id] = {
            'collector_id': collector_id,
            'collector_site': doc.get('collector_site'),
            'last_heartbeat': doc.get('observed_at'),
            'node_count_attempted': doc.get('node_count_attempted'),
            'node_count_reachable': doc.get('node_count_reachable'),
            'node_count_failed': doc.get('node_count_failed'),
            'source': 'couchdb'
        }

    return jsonify(list(collectors.values()))


@app.route('/api/nodes')
def api_get_nodes():
    """Get all nodes"""
    nodes = database.get_all_nodes()
    return jsonify(nodes)


@app.route('/api/nodes/active')
def api_get_active_nodes():
    """Get active nodes only"""
    nodes = database.get_active_nodes()
    return jsonify(nodes)


@app.route('/api/node/<name>')
def api_get_node(name):
    """Get a specific node with its services"""
    node_name = name.lower()
    node = database.get_observed_node(node_name)
    if not node:
        return jsonify({'error': 'Node not found'}), 404

    services = database.get_node_services(node_name)
    links = database.get_node_all_links(node_name) if node.get('is_link_only') else database.get_node_links(node_name)

    out = {'node': node, 'services': services, 'links': links}
    if mac_identity.is_mac_name(node_name):
        out['identity'] = mac_identity.identify(node_name)
    return jsonify(out)


@app.route('/api/nodes/all')
def api_get_all_nodes():
    """Get all node names ever seen, including link-only endpoints."""
    nodes = database.get_all_observed_nodes()
    return jsonify(nodes)


@app.route('/api/nodes/detail/<name>')
def api_get_node_detail(name):
    """Get detailed information about a node"""
    node_name = name.lower()
    node = database.get_observed_node(node_name)
    if not node:
        return jsonify({'error': 'Node not found'}), 404

    services = database.get_node_services(node_name)
    links = database.get_node_all_links(node_name)
    node['rf_span'] = infra_audit.annotate_link_rf(node_name, links, node)
    connectivity_log = database.get_node_observed_events(node_name)

    return jsonify({
        'node': node,
        'services': services,
        'links': links,
        'connectivity_log': connectivity_log,
        'unreachable_cause': unreachable.node_cause(node_name),
        'aim': _node_aim(node_name)
    })


@app.route('/api/nodes/full/<name>')
def api_get_node_full(name):
    """Get all locally available information for one node."""
    node_name = name.lower()
    node = database.get_observed_node(node_name)
    if not node:
        return jsonify({'error': 'Node not found'}), 404

    hours = request.args.get('hours', 24, type=int)
    event_limit = request.args.get('event_limit', 500, type=int)

    all_links = database.get_node_all_links(node_name)
    node['rf_span'] = infra_audit.annotate_link_rf(node_name, all_links, node)
    # Reachability for this node AND its peers (one shared derivation).
    names = {node_name}
    for l in all_links:
        names.add(l['source_node'])
        names.add(l['target_node'])
    reach_map = database.get_reach_status_map(list(names))

    return jsonify({
        'node': node,
        'mesh_ip': database.mesh_ip(node_name),
        'peer_positions': database.node_positions(names - {node_name}),
        'services': database.get_node_services(node_name),
        'active_links': database.get_node_links(node_name),
        'all_links': all_links,
        'connectivity_log': database.get_node_observed_events(node_name, limit=event_limit),
        'quality_history': database.get_node_history(node_name, hours=hours),
        'ping_history': database.get_node_ping_history(node_name, hours=hours),
        'cable_ping_history': _cable_ping(node_name, hours),
        'link_health': link_health.analyze_node_links(node_name, hours=hours),
        'node_health': database.get_node_health_history(node_name, hours=hours),
        'incident_samples': database.get_incident_samples(node_name, hours=hours),
        'flap_report': database.get_link_flap_report(hours=hours, node=node_name),
        'reach': reach_map.get(node_name),
        'unreachable_cause': unreachable.node_cause(node_name, hours=hours),
        'aim': _node_aim(node_name),
        'maintenance': _node_maintenance(node_name),
        'peer_reach': reach_map,
        'identity': mac_identity.identify(node_name) if mac_identity.is_mac_name(node_name) else None,
        'clock': node_clock.node_state(node_name),
        'contact': _node_contact(node_name, node.get('last_seen')),
        'peer_contact': _peer_contacts(names - {node_name}),
        'operator': _node_operator(node_name),
    })


def _cable_ping(node_name, hours):
    try:
        return dtd_ping.history(node_name, hours=hours)
    except Exception as exc:  # never break the node page over this
        app.logger.warning('cable ping history for %s failed: %s', node_name, exc)
        return {}


def _node_contact(node_name, last_seen):
    try:
        return node_contact.contact(node_name, last_seen)
    except Exception as exc:  # never break the node page over this
        app.logger.warning('node contact for %s failed: %s', node_name, exc)
        return None


def _peer_contacts(names):
    try:
        return node_contact.contacts(names)
    except Exception as exc:  # never break the node page over this
        app.logger.warning('peer contacts failed: %s', exc)
        return {}


def _node_operator(node_name):
    """{callsign, name} for the callsign that starts the node name; name only
    when its user chose to show it (users.shown_name), else None."""
    cs = users.callsign_of(node_name)
    if not cs:
        return None
    try:
        return {'callsign': cs, 'name': users.shown_name(cs)}
    except Exception as exc:
        logger.warning("Operator name for %s: %s", node_name, exc)
        return {'callsign': cs, 'name': None}


# ---- Round 2 routes (TODO #29-46) ----
def _json_error(exc, code=400):
    return jsonify({'error': str(exc)}), code


@app.route('/api/rollouts')
def api_rollouts():
    return jsonify({'rollouts': rollout.list_rollouts(include_finished=request.args.get('all') != '0'),
                    'grace_minutes': config.ROLLOUT_LINK_GRACE_MINUTES})


@app.route('/api/rollouts', methods=['POST'])
def api_rollout_create():
    """{plan: what-if lines | radios: [planner radios], name?, note?, author?}"""
    body = request.get_json(silent=True) or {}
    try:
        r = rollout.create(body.get('radios') or body.get('plan'), name=body.get('name'),
                           note=body.get('note'), author=body.get('author'))
    except ValueError as exc:
        return _json_error(exc)
    return jsonify(r), 201


@app.route('/api/rollouts/<int:rid>')
def api_rollout(rid):
    r = rollout.get(rid)
    return jsonify(r) if r else (jsonify({'error': 'not found'}), 404)


@app.route('/api/rollouts/<int:rid>', methods=['PATCH'])
def api_rollout_update(rid):
    try:
        ok = rollout.set_status(rid, (request.get_json(silent=True) or {}).get('status'))
    except ValueError as exc:
        return _json_error(exc)
    return jsonify(rollout.get(rid)) if ok else (jsonify({'error': 'not found'}), 404)


@app.route('/api/rollouts/<int:rid>', methods=['DELETE'])
def api_rollout_delete(rid):
    return jsonify({'deleted': rollout.delete(rid)})


@app.route('/api/whats-new')
def api_whats_new():
    """Release notes from TODO.md's finished items (whats_new.py)."""
    return jsonify(whats_new.notes())


@app.route('/api/reports/monthly')
def api_reports_monthly():
    """Long-term monthly rollups (monthly.py): ?months=12."""
    try:
        return jsonify(monthly.report(request.args.get('months', 12, type=int)))
    except ValueError as exc:
        return _json_error(exc)


# --- Firmware upgrade planner (TODO #58, firmware_plan.py) ---

def _fw_names(value):
    if isinstance(value, str):
        value = value.replace(',', '\n').splitlines()
    return [str(v).strip() for v in (value or []) if str(v).strip()] or None


@app.route('/api/firmware/plan')
def api_firmware_plan():
    """?target&nodes=a,b&infra=1: the ordered plan, not stored."""
    try:
        return jsonify(firmware_plan.plan(request.args.get('target'), _fw_names(request.args.get('nodes')),
                                          request.args.get('infra') == '1'))
    except ValueError as exc:
        return _json_error(exc)


@app.route('/api/firmware/rollouts')
def api_firmware_rollouts():
    return jsonify({'rollouts': firmware_plan.list_rollouts(include_finished=request.args.get('all') != '0')})


@app.route('/api/firmware/rollouts', methods=['POST'])
def api_firmware_rollout_create():
    """{target?, nodes?: [names] | "a, b", infra?, name?, note?}"""
    body = request.get_json(silent=True) or {}
    try:
        r = firmware_plan.create(body.get('target'), _fw_names(body.get('nodes')), name=body.get('name'),
                                 note=body.get('note'), author=auth.current_user(),
                                 infrastructure_only=bool(body.get('infra')))
    except ValueError as exc:
        return _json_error(exc)
    return jsonify(r), 201


@app.route('/api/firmware/rollouts/<int:rid>')
def api_firmware_rollout(rid):
    r = firmware_plan.get(rid)
    return jsonify(r) if r else (jsonify({'error': 'not found'}), 404)


@app.route('/api/firmware/rollouts/<int:rid>', methods=['PATCH'])
def api_firmware_rollout_update(rid):
    try:
        ok = firmware_plan.set_status(rid, (request.get_json(silent=True) or {}).get('status'))
    except ValueError as exc:
        return _json_error(exc)
    return jsonify(firmware_plan.get(rid)) if ok else (jsonify({'error': 'not found'}), 404)


@app.route('/api/firmware/rollouts/<int:rid>', methods=['DELETE'])
def api_firmware_rollout_delete(rid):
    return jsonify({'deleted': firmware_plan.delete(rid)})


@app.route('/api/firmware/rollouts/<int:rid>/steps/<int:sid>', methods=['POST'])
def api_firmware_rollout_step(rid, sid):
    body = request.get_json(silent=True) or {}
    try:
        ok = firmware_plan.set_step(rid, sid, body.get('status'), body.get('detail'))
    except ValueError as exc:
        return _json_error(exc)
    return jsonify(firmware_plan.get(rid)) if ok else (jsonify({'error': 'not found'}), 404)


@app.route('/api/rollouts/<int:rid>/steps/<int:sid>', methods=['POST'])
def api_rollout_step(rid, sid):
    body = request.get_json(silent=True) or {}
    try:
        ok = rollout.set_step(rid, sid, body.get('status'), body.get('detail'))
    except ValueError as exc:
        return _json_error(exc)
    return jsonify(rollout.get(rid)) if ok else (jsonify({'error': 'not found'}), 404)


@app.route('/api/rollouts/check', methods=['POST'])
def api_rollout_check():
    events = rollout.check()
    for event in events:
        socketio.emit('new_event', event)
    return jsonify({'events': events, 'rollouts': rollout.list_rollouts()})


@app.route('/api/change-verdicts')
def api_change_verdicts():
    ids = [i for i in (request.args.get('ids') or '').split(',') if i.strip().isdigit()]
    return jsonify({'verdicts': change_verdict.list_verdicts(days=request.args.get('days', 30, type=int),
                                                             change_ids=ids or None),
                    'hours': config.CHANGE_VERDICT_HOURS})


@app.route('/api/change-verdicts/run', methods=['POST'])
def api_change_verdicts_run():
    return jsonify({'written': change_verdict.run()})


@app.route('/api/reports/ghost-trackers')
def api_ghost_trackers():
    return jsonify(ghost_trackers.report())


@app.route('/api/reports/babel')
def api_babel_view():
    return jsonify(babel_view.report(node=request.args.get('node') or None))


@app.route('/api/reports/hygiene')
def api_hygiene():
    return jsonify(hygiene.report(node=request.args.get('node') or None,
                                  include_inactive=request.args.get('inactive') == '1'))


def run_node_clock_task(names=None):
    try:
        result = node_clock.check_all(names)
        if result.get('aborted'):
            logger.info("Node clock check skipped: %s", result['aborted'])
        return result
    except Exception as exc:
        logger.error("Node clock check error: %s", exc)
        return {'aborted': str(exc), 'checked': 0}


@app.route('/api/node-clock')
def api_node_clock():
    return jsonify({'nodes': node_clock.states(), 'tz': local_time.label(), 'zone': official_time.zone(),
                    'reference_node': config.OFFICIAL_TIME_NODE,
                    'max_offset_minutes': config.NODE_CLOCK_MAX_OFFSET_MINUTES})


@app.route('/api/node-clock/run', methods=['POST'])
def api_node_clock_run():
    """Read the clock of every active node now, or of `{nodes: [...]}`."""
    names = (request.get_json(silent=True) or {}).get('nodes') or None
    result = run_node_clock_task(names)
    return jsonify(result), (503 if result.get('aborted') == 'starting node unreachable' else 200)


@app.route('/api/node-clock/run/<name>', methods=['POST'])
def api_node_clock_run_one(name):
    """Read one node's clock now (node page; open like ping: one read)."""
    result = run_node_clock_task([name.lower()])
    return jsonify(result), (503 if result.get('aborted') == 'starting node unreachable' else 200)


@app.route('/api/services/checks')
def api_service_checks():
    return jsonify(service_check.report())


def run_service_check_task(force=False):
    try:
        result = service_check.run(force=force)
        for event in result['events']:
            socketio.emit('new_event', event)
        if result.get('aborted'):
            logger.info("Service checks skipped: %s", result['aborted'])
        return result
    except Exception as exc:
        logger.error("Service check error: %s", exc)
        return {'events': [], 'aborted': str(exc)}


def _mute_denied(node, mode):
    """Admins mute anything; a node owner may silence (not ignore) their own
    node's services and enable them again unless an admin ignored them."""
    if auth.is_admin():
        return None
    if not users.owns(auth.current_callsign(), node):
        return jsonify({'error': 'Only the node owner or an admin can do that', 'admin_required': True}), 403
    if mode == 'ignore':
        return jsonify({'error': 'Only an admin can ignore a service', 'admin_required': True}), 403
    return None


@app.route('/api/services/mute', methods=['POST'])
def api_service_mute():
    """Silence {node, service, mode: 'silence', hours: 1|6|24|168|720|null}
    or ignore {node, service, mode: 'ignore'} one service on one node. Admins,
    or the node owner for silence."""
    body = request.get_json(silent=True) or {}
    denied = _mute_denied(body.get('node'), body.get('mode'))
    if denied:
        return denied
    mute, error = service_check.set_mute(body.get('node'), body.get('service'), body.get('mode'), body.get('hours'))
    if error:
        return jsonify({'error': error}), 400
    return jsonify({'mute': mute})


@app.route('/api/services/mute', methods=['DELETE'])
def api_service_unmute():
    """Enable alerts and checks for one service again (admin, or the owner after a silence)."""
    node, service = request.args.get('node', ''), request.args.get('service', '')
    if not node or not service:
        return jsonify({'error': 'node and service are required'}), 400
    current = None
    if not auth.is_admin():
        service_check.ensure_tables()
        with database.get_connection() as conn:
            current = service_check.mutes(conn).get((node, service))
    denied = _mute_denied(node, current.get('mode') if current else 'silence')
    if denied:
        return denied
    return jsonify({'removed': service_check.clear_mute(node, service)})


@app.route('/api/services/remove', methods=['POST'])
def api_service_remove():
    """Delete one obsolete service {node, service} (admins). It comes back if
    the node still advertises it; Ignore keeps a live one out of the checks."""
    if not auth.is_admin():
        return jsonify({'error': 'That needs an admin', 'admin_required': True}), 403
    body = request.get_json(silent=True) or {}
    node, service = (body.get('node') or '').strip(), body.get('service') or ''
    if not node or not service:
        return _json_error('node and service are required')
    out = service_check.remove(node, service)
    if not out:
        return jsonify({'error': 'No such service'}), 404
    return jsonify({'removed': out})


@app.route('/api/services/manual', methods=['POST'])
def api_service_manual_add():
    """Add (or change) a hand-entered service {node, name, link, ip?, note?}
    (admins): a link its node does not advertise. Remove it with
    /api/services/remove."""
    if not auth.is_admin():
        return jsonify({'error': 'That needs an admin', 'admin_required': True}), 403
    body = request.get_json(silent=True) or {}
    row, error = service_check.add_manual(body.get('node'), body.get('name'), body.get('link'), body.get('ip'),
                                          body.get('note'), by=auth.current_callsign())
    if error:
        return _json_error(error)
    return jsonify({'service': row})


@app.route('/api/services/settings')
def api_service_settings_get():
    """One service's check settings (effective, stored, defaults)."""
    node, service = request.args.get('node', ''), request.args.get('service', '')
    if not node or not service:
        return _json_error('node and service are required')
    return jsonify(service_check.get_settings(node, service))


@app.route('/api/services/settings', methods=['POST'])
def api_service_settings_set():
    """{node, service, interval_minutes?, retry_minutes?, fails?, expect_status?, keyword?,
    keyword_absent?, follow_redirects?} (empty = default). Admins, or the node owner."""
    body = request.get_json(silent=True) or {}
    node = (body.get('node') or '').strip()
    denied = auth.node_denied(node.lower())
    if denied:
        return denied
    settings, error = service_check.set_settings(node, body.get('service'), body, by=auth.current_callsign())
    if error:
        return _json_error(error)
    return jsonify({'settings': settings})


@app.route('/api/services/settings/test', methods=['POST'])
def api_service_settings_test():
    """Probe one service now with the given (unsaved) settings; stores nothing."""
    body = request.get_json(silent=True) or {}
    node, service = (body.get('node') or '').strip(), (body.get('service') or '').strip()
    denied = auth.node_denied(node.lower())
    if denied:
        return denied
    service_check.ensure_tables()
    with database.get_connection() as conn:
        row = next((r for r in service_check._services(conn) if r['node_name'] == node and r['name'] == service), None)
    if not row:
        return _json_error('no such service', 404)
    eff = service_check.defaults()
    for k in ('expect_status', 'keyword'):
        eff[k] = (body.get(k) or '').strip() or None
    eff['keyword_absent'] = bool(body.get('keyword_absent'))
    eff['follow_redirects'] = bool(body.get('follow_redirects'))
    if eff['expect_status']:
        try:
            service_check.parse_status(eff['expect_status'])
        except ValueError as exc:
            return _json_error(str(exc))
    ok, error, ms, kind = service_check.probe(dict(row), eff)
    return jsonify({'ok': ok, 'error': error, 'ms': ms, 'kind': kind})


@app.route('/api/services/history')
def api_service_history():
    """One service's probes over ?hours (default 24), last beats and 24 h / 30 d / 1 y uptime."""
    node, service = request.args.get('node', ''), request.args.get('service', '')
    if not node or not service:
        return _json_error('node and service are required')
    try:
        hours = int(request.args.get('hours') or 24)
    except ValueError:
        return _json_error('hours must be a number')
    return jsonify(service_check.history(node, service, hours))


@app.route('/api/services/checks/run', methods=['POST'])
def api_service_checks_run():
    result = run_service_check_task(force=True)
    if result.get('aborted'):
        return jsonify({'error': result['aborted']}), 503
    return jsonify(service_check.report())


@app.route('/api/wifi-survey')
def api_wifi_survey():
    return jsonify(wifi_survey.report())


@app.route('/api/wifi-survey/detail')
def api_wifi_survey_detail():
    """One radio's (node=) or one site's pooled (site=) newest scan with a 5 MHz occupancy map."""
    try:
        low = float(request.args.get('low') or 5150)
        high = float(request.args.get('high') or 5925)
    except ValueError:
        return _json_error('low and high are MHz')
    if high - low < 10 or high - low > 2000:
        return _json_error('low/high range is out of bounds')
    try:
        return jsonify(wifi_survey.detail(node=request.args.get('node'), site=request.args.get('site'),
                                          low=low, high=high))
    except ValueError as exc:
        return _json_error(exc, 404)


@app.route('/api/wifi-survey/scan', methods=['POST'])
def api_wifi_survey_scan():
    node = ((request.get_json(silent=True) or {}).get('node') or '').strip().lower()
    if not node:
        return _json_error('node is required')
    try:
        return jsonify(wifi_survey.scan_node(node))
    except wifi_survey.ScanModeError as exc:
        return _json_error(exc, 409)
    except (RuntimeError, ValueError) as exc:
        return _json_error(exc, 502)


@app.route('/api/wifi-survey/import', methods=['POST'])
def api_wifi_survey_import():
    body = request.get_json(silent=True) or {}
    try:
        return jsonify(wifi_survey.import_text((body.get('node') or '').strip().lower(), body.get('text') or ''))
    except ValueError as exc:
        return _json_error(exc)


@app.route('/api/map/playback')
def api_map_playback():
    try:
        return jsonify(playback.build(request.args.get('start'), request.args.get('end')))
    except reports.ReportError as exc:
        return _json_error(exc)


@app.route('/api/map/node-down/<name>')
def api_map_node_down(name):
    return jsonify(spof.node_down(name.lower(), exclude_tunnels=request.args.get('tunnels') == '0'))


@app.route('/api/sites/<code>/waterfall')
def api_site_waterfall(code):
    r = waterfall.build(code, request.args.get('days', 7, type=int))
    return jsonify(r) if r is not None else (jsonify({'error': 'unknown site'}), 404)


@app.route('/api/welcome')
def api_welcomes():
    return jsonify({'welcomes': welcome.list_welcomes(include_past=request.args.get('all') == '1'),
                    'watch_days': config.WELCOME_WATCH_DAYS})


@app.route('/api/welcome/<name>')
def api_welcome(name):
    w = welcome.get(name.lower())
    return jsonify(w) if w else (jsonify({'error': 'no welcome for this node'}), 404)


@app.route('/api/welcome/<name>/dismiss', methods=['POST'])
def api_welcome_dismiss(name):
    return jsonify({'dismissed': welcome.dismiss(name.lower())})


@app.route('/api/align/<name>')
def api_align(name):
    out, code = align.read(name.lower())
    return jsonify(out), code


@app.route('/api/reports/club')
def api_club_report():
    return jsonify(club_report.build(request.args.get('days', 30, type=int)))


@app.route('/api/auth/status')
def api_auth_status():
    return jsonify(auth.status())


@app.route('/api/auth/login', methods=['POST'])
def api_auth_login():
    body = request.get_json(silent=True) or {}
    ok, error, code = auth.login(body.get('password'), body.get('user'))
    return (jsonify(auth.status()) if ok else jsonify({'error': error})), code


@app.route('/api/auth/logout', methods=['POST'])
def api_auth_logout():
    auth.logout()
    return jsonify(auth.status())


@app.route('/api/auth/password', methods=['POST'])
def api_auth_password():
    body = request.get_json(silent=True) or {}
    ok, error, code = auth.set_password(body.get('new'), body.get('current'))
    return (jsonify(auth.status()) if ok else jsonify({'error': error})), code


def _sync_users():
    try:
        n = users.sync_from_nodes()
        if n:
            logger.info("Users created for new node callsigns: %s", n)
    except Exception as exc:
        logger.error("User sync error: %s", exc)


def _need_login():
    return jsonify({'error': 'Log in with your callsign and password', 'login_required': True}), 401


def _need_admin():
    return jsonify({'error': 'That needs an admin', 'admin_required': True}), 403


def mesh_base_url():
    """The monitor's address on the mesh (Notifications > Escalation "ack base URL"), else this request's host."""
    cfg = notify.get_config() or {}
    return ((cfg.get('escalation') or {}).get('ack_base_url') or '').rstrip('/') or request.host_url.rstrip('/')


@app.route('/account')
def account_page():
    return render_template('account.html', mesh_url=mesh_base_url())


@app.route('/api/me', methods=['GET', 'PATCH'])
def api_me():
    """The logged-in user's own settings (callsign login)."""
    cs = auth.current_callsign()
    if not cs:
        return _need_login()
    if request.method == 'PATCH':
        u, error = users.update(cs, request.get_json(silent=True) or {}, as_admin=auth.is_admin())
        if error:
            return jsonify({'error': error}), 400
    return jsonify({'user': users.get(cs, private=True), 'services': user_alerts.my_services(cs),
                    'groups': user_alerts.GROUP_LABELS})


@app.route('/api/me/password', methods=['POST'])
def api_me_password():
    cs = auth.current_callsign()
    if not cs:
        return _need_login()
    body = request.get_json(silent=True) or {}
    ok, error = users.change_password(cs, body.get('current'), body.get('new'))
    return (jsonify({'ok': True}) if ok else jsonify({'error': error})), (200 if ok else 400)


@app.route('/api/me/test', methods=['POST'])
def api_me_test():
    cs = auth.current_callsign()
    if not cs:
        return _need_login()
    out = user_alerts.send_test(cs)
    return jsonify(out), (400 if 'error' in out else 200)


@app.route('/api/users/callsigns')
def api_user_callsigns():
    """Callsigns only (public), for picking alert recipients."""
    return jsonify({'callsigns': [u['callsign'] for u in users.list_users()]})


@app.route('/api/users', methods=['GET', 'POST'])
def api_users():
    if not auth.is_admin():
        return _need_admin()
    if request.method == 'POST':
        u, error = users.create((request.get_json(silent=True) or {}).get('callsign'))
        if error:
            return jsonify({'error': error}), 400
        return jsonify({'user': u})
    return jsonify({'users': users.list_users(private=True), 'groups': user_alerts.GROUP_LABELS})


@app.route('/api/users/<callsign>', methods=['PATCH', 'DELETE'])
def api_user(callsign):
    if not auth.is_admin():
        return _need_admin()
    if request.method == 'DELETE':
        ok, error = users.delete(callsign)
        return (jsonify({'ok': True}) if ok else jsonify({'error': error})), (200 if ok else 400)
    u, error = users.update(callsign, request.get_json(silent=True) or {}, as_admin=True)
    return (jsonify({'user': u}) if u else jsonify({'error': error})), (200 if u else 400)


@app.route('/api/users/<callsign>/password', methods=['POST'])
def api_user_password(callsign):
    """Admin: set or (empty) remove a user's password."""
    if not auth.is_admin():
        return _need_admin()
    ok, error = users.set_password(callsign, (request.get_json(silent=True) or {}).get('password'))
    return (jsonify({'ok': True}) if ok else jsonify({'error': error})), (200 if ok else 400)


@app.route('/api/users/<callsign>/setup-link', methods=['POST', 'DELETE'])
def api_user_setup_link(callsign):
    """Admin: create (POST) or cancel (DELETE) a user's one-time password setup link."""
    if not auth.is_admin():
        return _need_admin()
    if request.method == 'DELETE':
        users.cancel_setup_link(callsign)
        return jsonify({'ok': True})
    token, expires, error = users.create_setup_link(callsign)
    if error:
        return jsonify({'error': error}), 400
    return jsonify({'url': f'{mesh_base_url()}/setup/{token}', 'expires': expires})


@app.route('/setup/<token>', methods=['GET', 'POST'])
def setup_page(token):
    """One-time password setup from a link an admin sent (users.create_setup_link).
    Outside /api/, so the token, not a login, is the credential."""
    cs = users.setup_user(token)
    error = None
    if request.method == 'POST' and cs:
        new, again = request.form.get('password') or '', request.form.get('again') or ''
        if new != again:
            error = 'The two passwords differ.'
        else:
            done, error = users.use_setup_link(token, new)
            if done:
                auth.login(new, done)        # logged in straight away
                return render_template('setup.html', callsign=done, done=True)
    return render_template('setup.html', callsign=cs, error=error, done=False,
                           min_len=users.MIN_PASSWORD), (200 if cs else 404)


@app.route('/api/service-alerts', methods=['GET', 'POST'])
def api_service_alerts():
    """GET ?node=: who each of the node's services alerts. POST {node, service,
    callsign, enabled}: a user changes their own; an admin anyone's."""
    if request.method == 'GET':
        node = (request.args.get('node') or '').strip().lower()
        me = auth.current_callsign()
        return jsonify({'node': node, 'owner': users.callsign_of(node), 'services': user_alerts.node_recipients(node),
                        'me': me, 'admin': auth.is_admin() and auth.enabled() and auth.logged_in()})
    body = request.get_json(silent=True) or {}
    me = auth.current_callsign()
    target = (body.get('callsign') or me or '').strip().lower()
    if not auth.is_admin() and target != me:
        return (_need_login() if not me else
                (jsonify({'error': 'You can change only your own alerts'}), 403))
    rec, error = user_alerts.set_recipient((body.get('node') or '').strip().lower(), body.get('service') or '',
                                           target, bool(body.get('enabled')), by=auth.current_user())
    return (jsonify({'recipients': rec}) if rec is not None else jsonify({'error': error})), (200 if rec is not None else 400)


@app.route('/api/status-notes', methods=['GET', 'POST'])
def api_status_notes():
    """GET: notes showing now (public), plus scheduled ones for admins. POST (admin): add one."""
    if request.method == 'POST':
        b = request.get_json(silent=True) or {}
        note, error = status_notes.add(b.get('text'), b.get('starts_at'), b.get('ends_at'), b.get('level') or 'info',
                                       by=auth.current_user())
        return (jsonify({'note': note}) if note else jsonify({'error': error})), (200 if note else 400)
    out = {'notes': status_notes.active()}
    if auth.is_admin():
        out['all'] = status_notes.upcoming_and_active()
    return jsonify(out)


def _inventory_hidden():
    """Serial numbers, purchasers' names and owners' contacts: admins only (or no login set up)."""
    return not auth.is_admin()


@app.route('/api/node-inventory/<name>')
def api_node_inventory(name):
    """Node page Inventory card. 200 with `hidden` (not 401, so no login box pops up on every visit)."""
    if _inventory_hidden():
        return jsonify({'hidden': True})
    s = node_inventory.summary()
    return jsonify({'item': node_inventory.for_node(name), 'imported_at': s['imported_at'],
                    'source': s['source'], 'count': s['count']})


@app.route('/api/node-inventory')
def api_node_inventory_all():
    if _inventory_hidden():
        return jsonify({'hidden': True})
    return jsonify(node_inventory.summary())


@app.route('/api/inventory')
def api_inventory_report():
    """Admin > Inventory page: nodes in `scope` with their sheet rows, by location then callsign."""
    if _inventory_hidden():
        return jsonify({'hidden': True})
    return jsonify(node_inventory.report(request.args.get('scope') or 'all'))


@app.route('/api/node-inventory/import', methods=['POST'])
def api_node_inventory_import():
    """Admin (auth.guard): CSV upload (form field `file`) or JSON {text, source?}. Replaces the inventory."""
    upload = request.files.get('file')
    if upload:
        text = upload.read().decode('utf-8-sig', errors='replace')
        source = upload.filename
    else:
        body = request.get_json(silent=True) or {}
        text, source = body.get('text') or '', body.get('source')
    result, error = node_inventory.import_csv(text, source=source)
    if error:
        return jsonify({'error': error}), 400
    return jsonify(result)


@app.route('/api/status-notes/<int:note_id>', methods=['DELETE'])
def api_status_note_delete(note_id):
    return jsonify({'removed': status_notes.delete(note_id)})


@app.route('/api/admin/database')
def api_admin_database():
    return jsonify(db_care.report())


@app.route('/api/admin/database/backup', methods=['POST'])
def api_admin_database_backup():
    try:
        return jsonify(db_care.backup('manual'))
    except RuntimeError as exc:
        return _json_error(exc, 409)


@app.route('/api/admin/database/backups/<name>')
def api_admin_database_backup_download(name):
    """Admin: download one backup file (a plain SQLite database). It holds
    password hashes and contact details, so it needs admin even though it is a GET."""
    if auth.enabled() and not auth.is_admin():
        return jsonify({'error': 'Downloading a backup needs an admin', 'admin_required': True}), 403
    if not db_care.backup_file(name):
        return _json_error('No such backup', 404)
    who = auth.current_callsign() or 'admin'
    database.log_event('database_backup_download', None, f'Backup {name} downloaded by {who.upper()}', 'info')
    return send_from_directory(db_care.backup_dir(), name, as_attachment=True,
                               mimetype='application/vnd.sqlite3', max_age=0)


@app.route('/api/admin/database/download')
def api_admin_database_download():
    """Admin: download a fresh snapshot of the live database, gzip-compressed
    on the fly. Same privacy as a backup download (password hashes, e-mails)."""
    if auth.enabled() and not auth.is_admin():
        return jsonify({'error': 'Downloading the database needs an admin', 'admin_required': True}), 403
    from eventlet import tpool
    import zlib
    try:
        snap = tpool.execute(db_care.snapshot)      # the copy runs off the event loop
    except RuntimeError as exc:
        return _json_error(exc, 409)
    path = snap['path']
    fh = open(path, 'rb')
    os.remove(path)                                 # the open handle keeps it readable
    who = auth.current_callsign() or 'admin'
    database.log_event('database_download', None,
                       f"Live database ({snap['bytes']} bytes) downloaded by {who.upper()}", 'info')

    def stream():
        z = zlib.compressobj(6, zlib.DEFLATED, 31)  # 31 = gzip container
        try:
            while True:
                chunk = fh.read(1 << 20)
                if not chunk:
                    break
                out = z.compress(chunk)
                if out:
                    yield out
                eventlet.sleep(0)
            yield z.flush()
        finally:
            fh.close()

    name = f"aredn_monitor-{datetime.now():%Y%m%d-%H%M%S}.db.gz"
    return Response(stream(), mimetype='application/gzip', headers={
        'Content-Disposition': f'attachment; filename="{name}"', 'Cache-Control': 'no-store'})


@app.route('/api/admin/database/schema.md')
def api_admin_database_schema():
    """The data dictionary as Markdown: what the monitor stores and what each
    table and column means (the same guide backups carry in _readme)."""
    import data_dictionary
    with database.get_connection() as conn:
        text = data_dictionary.markdown(conn, datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
    return Response(text, mimetype='text/markdown; charset=utf-8', headers={
        'Content-Disposition': 'attachment; filename="aredn_monitor-schema.md"', 'Cache-Control': 'no-store'})


@app.route('/api/admin/analyst-notes', methods=['GET', 'POST'])
def api_analyst_notes():
    """Analyst notes (analyst_notes.py): GET the current Markdown (open, like
    the data dictionary it is part of); POST {text} saves a new version (admins)."""
    import analyst_notes
    if request.method == 'GET':
        return jsonify(analyst_notes.current() or {'text': '', 'author': None, 'saved_at': None, 'versions': 0})
    if not auth.is_admin():
        return _need_admin()
    try:
        return jsonify(analyst_notes.save((request.get_json(silent=True) or {}).get('text'), auth.current_user()))
    except ValueError as exc:
        return _json_error(exc, 400)


@app.route('/api/admin/database/vacuum', methods=['POST'])
def api_admin_database_vacuum():
    try:
        return jsonify(db_care.vacuum(scan_running=scan_state['is_scanning']))
    except RuntimeError as exc:
        return _json_error(exc, 409)


@app.route('/api/status/distributed')
def api_distributed_status():
    return jsonify(distributed_status.status())
# ---- end Round 2 routes ----


@app.route('/api/nodes/scan/<name>', methods=['POST'])
def api_scan_node(name):
    """Run a targeted scan against one known node."""
    node_name = name.lower()
    node = database.get_node(node_name)
    if not node:
        return jsonify({'error': 'Node not found'}), 404
    if not node.get('ip'):
        return jsonify({'error': f'Node "{node_name}" has no IP address'}), 400

    try:
        result = scanner.run_targeted_scan(node['ip'], max_depth=0, target_name=node_name)
        if result.get('aborted'):
            return jsonify({'error': result.get('starting_node_error'), 'result': result}), 503
        network_data = database.get_network_graph_data()
        socketio.emit('scan_complete', {
            'result': result,
            'network': network_data
        })
        return jsonify({'success': True, 'result': result})
    except Exception as exc:
        logger.error("Targeted scan failed for %s: %s", node_name, exc)
        return jsonify({'error': str(exc)}), 500


@app.route('/api/nodes/selected')
def api_get_selected_nodes():
    """Get nodes included in selected-node mode."""
    return jsonify({'selected_nodes': database.get_selected_node_names()})


@app.route('/api/nodes/selected/<name>', methods=['POST'])
def api_set_selected_node(name):
    """Include or exclude a node from selected-node mode."""
    node_name = name.lower()
    node = database.get_observed_node(node_name)
    if not node:
        return jsonify({'error': 'Node not found'}), 404

    data = request.get_json(silent=True) or {}
    selected = bool(data.get('selected'))
    is_selected = database.set_node_selected(node_name, selected)
    network_data = database.get_network_graph_data()
    socketio.emit('network_update', network_data)
    return jsonify({
        'success': True,
        'node': node_name,
        'is_selected': is_selected,
        'selected_nodes': database.get_selected_node_names()
    })


@app.route('/api/nodes/infrastructure')
def api_get_infrastructure_nodes():
    """Infrastructure nodes with their site codes, plus the site-name map."""
    return jsonify({'infrastructure_nodes': database.get_infrastructure_nodes(),
                    'sites': database.get_site_names()})


@app.route('/api/nodes/infrastructure/<name>', methods=['POST'])
def api_set_infrastructure_node(name):
    """Mark or unmark a node as infrastructure ({infrastructure: bool, site?})."""
    node_name = name.lower()
    if not database.get_observed_node(node_name):
        return jsonify({'error': 'Node not found'}), 404
    data = request.get_json(silent=True) or {}
    site = (data.get('site') or '').strip().upper() or None
    is_infra = database.set_node_infrastructure(node_name, bool(data.get('infrastructure')), site=site)
    socketio.emit('network_update', database.get_network_graph_data())
    info = database.infrastructure_info(node_name)
    return jsonify({'success': True, 'node': node_name, 'is_infrastructure': is_infra,
                    'infrastructure_site': info['infrastructure_site'],
                    'sites': database.get_site_names()})


@app.route('/api/nodes/tags')
def api_get_node_tags():
    """Get node names for each infrastructure tag (permanent / event)."""
    return jsonify(database.get_tagged_node_names())


@app.route('/api/nodes/tags/<name>', methods=['POST'])
def api_set_node_tag(name):
    """Add or remove an infrastructure tag: {"tag": "permanent"|"event", "enabled": bool}."""
    node_name = name.lower()
    node = database.get_observed_node(node_name)
    if not node:
        return jsonify({'error': 'Node not found'}), 404

    data = request.get_json(silent=True) or {}
    tag = data.get('tag')
    if tag not in database.NODE_TAGS:
        return jsonify({'error': f"tag must be one of {', '.join(database.NODE_TAGS)}"}), 400

    flags = database.set_node_tag(node_name, tag, bool(data.get('enabled')))
    network_data = database.get_network_graph_data()
    socketio.emit('network_update', network_data)
    return jsonify({'success': True, 'node': node_name, **flags})


@app.route('/api/node-positions', methods=['GET'])
def api_get_node_positions():
    """Get the saved graph layout."""
    return jsonify({'positions': database.get_node_positions()})


@app.route('/api/node-positions', methods=['POST'])
def api_save_node_positions():
    """Save the graph layout as {positions: {node_name: {x, y}}}."""
    data = request.get_json(silent=True) or {}
    positions = data.get('positions')
    if not isinstance(positions, dict):
        return jsonify({'error': 'positions must be an object of {node_name: {x, y}}'}), 400

    saved = database.save_node_positions(positions)
    logger.info(f"Saved node layout: {saved} positions")
    return jsonify({'success': True, 'saved': saved})


@app.route('/api/node-positions', methods=['DELETE'])
def api_clear_node_positions():
    """Delete the saved graph layout."""
    database.clear_node_positions()
    logger.info("Cleared saved node layout")
    return jsonify({'success': True})


@app.route('/api/nodes/history/<name>')
def api_get_node_history(name):
    """Get link quality/SNR history for a node"""
    node_name = name.lower()
    hours = request.args.get('hours', 24, type=int)
    history = database.get_node_history(node_name, hours=hours)
    return jsonify(history)


@app.route('/api/nodes/ping-history/<name>')
def api_get_node_ping_history(name):
    """Get ping history for links involving this node"""
    node_name = name.lower()
    hours = request.args.get('hours', 24, type=int)
    history = database.get_node_ping_history(node_name, hours=hours)
    return jsonify(history)


@app.route('/api/nodes/connectivity/<name>')
def api_get_node_connectivity(name):
    """Get connectivity events for a node"""
    node_name = name.lower()
    limit = request.args.get('limit', 200, type=int)
    log = database.get_node_observed_events(node_name, limit=limit)
    return jsonify(log)


@app.route('/api/nodes/delete/<name>', methods=['POST'])
def api_delete_node(name):
    """Delete a node and all its related data"""
    node_name = name.lower()
    # Link-only nodes (never polled, or gone: only other nodes' old links,
    # selection or infrastructure marks keep them listed) can be deleted too.
    if not database.get_observed_node(node_name):
        return jsonify({'error': 'Node not found'}), 404

    from flask import session as _session
    by = _session.get('auth_user') if auth.enabled() else None
    count = database.delete_node(node_name, deleted_by=by)
    database.log_event('node_deleted', node_name, f'Deleted by {by or "admin"}; name and MACs kept', 'info')
    return jsonify({'success': True, 'deleted': count, 'kept': deleted_nodes.get(node_name)})


@app.route('/api/nodes/quiet')
def api_quiet_nodes():
    """Nodes tagged Quiet: their alarms stay off the Status page and live displays."""
    return jsonify({'nodes': sorted(database.quiet_node_names())})


@app.route('/api/nodes/deleted')
def api_deleted_nodes():
    return jsonify(deleted_nodes.list_all())


@app.route('/api/nodes/deleted/<name>')
def api_deleted_node(name):
    row = deleted_nodes.get(name.lower())
    return (jsonify(row), 200) if row else (jsonify({'error': 'Not a deleted node'}), 404)


@app.route('/api/links')
def api_get_links():
    """Get all links"""
    links = database.get_all_links()
    return jsonify(links)


@app.route('/api/links/active')
def api_get_active_links():
    """Get active links only"""
    links = database.get_active_links()
    return jsonify(links)


@app.route('/api/network')
def api_get_network():
    """Get network graph data for vis.js"""
    data = database.get_network_graph_data()
    return jsonify(data)


@app.route('/api/settings', methods=['GET'])
def api_get_settings():
    """Get current settings"""
    settings = database.get_all_settings()

    # Add defaults if not set
    if 'starting_node' not in settings:
        settings['starting_node'] = config.STARTING_NODE
    if 'show_tunnels' not in settings:
        settings['show_tunnels'] = 'true' if config.SHOW_TUNNELS else 'false'
    if 'max_depth' not in settings:
        settings['max_depth'] = config.MAX_DEPTH
    if 'auto_scan' not in settings:
        settings['auto_scan'] = 'true'
    if 'scan_selected_only' not in settings:
        settings['scan_selected_only'] = 'false'
    if 'poll_interval' not in settings:
        settings['poll_interval'] = config.POLL_INTERVAL
    else:
        settings['poll_interval'] = int(settings['poll_interval'])
    if 'link_remove_after_minutes' not in settings:
        settings['link_remove_after_minutes'] = config.LINK_REMOVE_AFTER // 60
    else:
        settings['link_remove_after_minutes'] = int(settings['link_remove_after_minutes'])
    if 'new_node_days' not in settings:
        settings['new_node_days'] = config.NEW_NODE_DAYS
    else:
        settings['new_node_days'] = int(settings['new_node_days'])
    if 'database_retention_days' not in settings:
        settings['database_retention_days'] = config.DATABASE_RETENTION_DAYS
    else:
        settings['database_retention_days'] = int(settings['database_retention_days'])

    settings['tdwr_nearby'] = 'true' if channel_planner.tdwr_nearby() else 'false'
    if settings.get('popup_nodes') not in POPUP_NODES:
        settings['popup_nodes'] = 'all'

    settings['link_timeout'] = config.LINK_TIMEOUT
    settings['quality_good'] = config.QUALITY_GOOD
    settings['quality_poor'] = config.QUALITY_POOR

    return jsonify(settings)


# Which nodes raise the live pop-up alerts (node dropped / discovered / inactive,
# link dropped, incident probes): every node, or infrastructure nodes, their
# RF/DtD neighbours and nodes tagged permanent.
POPUP_NODES = ('all', 'infrastructure-connected')


@app.route('/api/settings', methods=['POST'])
def api_update_settings():
    """Update settings"""
    data = request.get_json()

    if 'starting_node' in data:
        scanner.set_starting_node_url(data['starting_node'])

    if 'show_tunnels' in data:
        database.set_setting('show_tunnels', 'true' if data['show_tunnels'] else 'false')
        logger.info(f"Show tunnels updated to: {data['show_tunnels']}")

    if 'max_depth' in data:
        max_depth = max(1, min(20, int(data['max_depth'])))  # Clamp between 1-20
        database.set_setting('max_depth', str(max_depth))
        logger.info(f"Max depth updated to: {max_depth}")

    if 'auto_scan' in data:
        auto_scan = 'true' if data['auto_scan'] else 'false'
        database.set_setting('auto_scan', auto_scan)
        logger.info(f"Auto scan updated to: {auto_scan}")

        # Update scheduler
        if data['auto_scan']:
            if not scan_state['is_scanning']:
                schedule_next_network_scan()
            logger.info(f"Scheduler resumed with completion-based interval")
        else:
            job = scheduler.get_job('network_scan')
            if job:
                scheduler.remove_job('network_scan')
                logger.info("Scheduler paused")

    if 'scan_selected_only' in data:
        scan_selected_only = 'true' if data['scan_selected_only'] else 'false'
        database.set_setting('scan_selected_only', scan_selected_only)
        logger.info(f"Selected-node scan mode updated to: {scan_selected_only}")

        if auto_scan_enabled() and not scan_state['is_scanning']:
            schedule_next_network_scan()

    if 'poll_interval' in data:
        poll_interval = max(10, min(600, int(data['poll_interval'])))  # Clamp between 10-600
        database.set_setting('poll_interval', str(poll_interval))
        logger.info(f"Poll interval updated to: {poll_interval}s")

        # Reschedule if auto_scan is enabled
        if auto_scan_enabled() and not scan_state['is_scanning']:
            schedule_next_network_scan()
            logger.info(f"Scheduler rescheduled with {poll_interval}s completion-based interval")

    if 'link_remove_after_minutes' in data:
        link_remove_after = max(1, min(10080, int(data['link_remove_after_minutes'])))
        database.set_setting('link_remove_after_minutes', str(link_remove_after))
        logger.info(f"Dropped link display retention updated to: {link_remove_after} minutes")

    if 'new_node_days' in data:
        new_node_days = max(1, min(3650, int(data['new_node_days'])))
        database.set_setting('new_node_days', str(new_node_days))
        logger.info(f"New node announcement window updated to: {new_node_days} days")

    if 'database_retention_days' in data:
        database_retention_days = max(1, min(3650, int(data['database_retention_days'])))
        database.set_setting('database_retention_days', str(database_retention_days))
        logger.info(f"Database retention updated to: {database_retention_days} days")

    if 'popup_nodes' in data:
        value = data['popup_nodes'] if data['popup_nodes'] in POPUP_NODES else 'all'
        database.set_setting('popup_nodes', value)
        logger.info(f"Pop-up alerts limited to: {value}")

    if 'tdwr_nearby' in data:
        channel_planner.set_tdwr_nearby(bool(data['tdwr_nearby']))
        logger.info(f"TDWR nearby updated to: {bool(data['tdwr_nearby'])}")

    return jsonify({'success': True, 'settings': database.get_all_settings()})


@app.route('/api/scan', methods=['POST'])
def api_trigger_scan():
    """Trigger an immediate scan"""
    if scan_state['is_scanning']:
        return jsonify({'error': 'Scan already in progress'}), 409

    # Run scan in background
    socketio.start_background_task(scheduled_scan)

    return jsonify({'success': True, 'message': 'Scan started'})


@app.route('/api/status')
def api_get_status():
    """Get current scan status"""
    return jsonify({
        'is_scanning': scan_state['is_scanning'],
        'last_scan': scan_state['last_scan'],
        'last_result': scan_state['last_result'],
        'node_count': len(database.get_active_nodes()),
        'link_count': len(database.get_active_links())
    })


@app.route('/api/events')
def api_get_events():
    """Get event log"""
    limit = request.args.get('limit', 100, type=int)
    offset = request.args.get('offset', 0, type=int)
    events = database.get_events(limit=limit, offset=offset)
    return jsonify(events)


@app.route('/api/events/categories')
def api_event_categories():
    """Event type -> category, as the Reports tab groups them (anything else is 'system')."""
    return jsonify({'categories': {cat: list(types) for cat, types in reports.EVENT_CATEGORIES.items()},
                    'default': 'system'})


@app.route('/api/events/clear', methods=['POST'])
def api_clear_events():
    """Clear old events"""
    days = request.args.get('days', 30, type=int)
    count = database.clear_old_events(days=days)
    return jsonify({'success': True, 'cleared': count})


# ============ RF Stats API Routes ============


def gateway_error_response():
    """503 response for a probe refused/discarded because the starting node is
    unreachable (the failure is ours, not the target's)."""
    return jsonify({'error': gateway.unreachable_message(), 'gateway_unreachable': True}), 503


@app.route('/api/rf-stats/links')
def api_get_rf_links():
    """Get all RF links with current stats"""
    links = database.get_rf_links_with_latest_stats()
    # Site of each end (Links page groups by site) and MAC-only hints.
    infra = database.get_infrastructure_nodes()
    codes = {c for c in infra.values() if c}
    names = database.get_site_names()

    def site(n):
        code = infra.get(n) or database.site_code_from_name(n)
        return code if code in codes else None
    macs = mac_identity.brief({l[k] for l in links for k in ('source_node', 'target_node')})
    for l in links:
        for end in ('source', 'target'):
            code = site(l[f'{end}_node'])
            l[f'{end}_site'] = code
            l[f'{end}_site_name'] = names.get(code, code) if code else None
            info = macs.get(l[f'{end}_node'])
            if info:
                l[f'{end}_mac_peers'] = info['peers']
                l[f'{end}_probably'] = info['probably']
    return jsonify(links)


@app.route('/api/rf-stats/ping-all', methods=['POST'])
def api_rf_ping_all():
    """Ping RF links from the collector concurrently and record the results, then
    return them so the overview table can repaint with fresh data.

    Optional JSON body ``{"links": [["src","tgt"], ...]}`` restricts the sweep to
    a caller-supplied set (e.g. only the filtered rows); otherwise all active RF
    links are pinged. Optional ``{"clear": true}`` nulls previous ping/throughput
    results in history before pinging."""
    body = request.get_json(silent=True) or {}
    links = body.get('links')
    do_clear = bool(body.get('clear', False))
    try:
        results = rf_stats.ping_all_rf_links(links=links, clear_first=do_clear)
    except rf_stats.GatewayUnreachable:
        return gateway_error_response()
    response = {'results': results}
    if any(r.get('aborted') for r in results):
        response['error'] = gateway.unreachable_message()
        response['gateway_unreachable'] = True
    return jsonify(response)


@app.route('/api/rf-stats/history/<source>/<target>')
def api_get_link_history(source, target):
    """Get historical data for a specific link"""
    hours = request.args.get('hours', 24, type=int)
    history = database.get_link_history(source, target, hours=hours)
    return jsonify(history)


@app.route('/api/rf-stats/history')
def api_get_all_rf_history():
    """Get summary history for all RF links"""
    hours = request.args.get('hours', 24, type=int)
    history = database.get_all_rf_links_history(hours=hours)
    return jsonify(history)


@app.route('/api/reports/infrastructure', methods=['GET', 'POST'])
def api_infrastructure_review():
    """Audit infrastructure radio settings. POST {refresh: true} first pulls
    current settings from each infrastructure node."""
    refresh = request.method == 'POST' and bool((request.get_json(silent=True) or {}).get('refresh', True))
    result = infra_audit.run_review(refresh=refresh)
    if result.get('gateway_unreachable'):
        return jsonify(result), 503
    return jsonify(result)


@app.route('/api/reports/aim')
def api_antenna_aim():
    """Antenna aim check: set azimuth/elevation vs. the bearings of the RF
    peers each directional radio hears, plus location sanity (?node= for one
    radio, ignoring scope)."""
    try:
        return jsonify(aim_check.run_report(scope=request.args.get('scope', 'all'),
                                            node=request.args.get('node') or None))
    except Exception as e:
        logger.exception("Antenna aim report failed")
        return jsonify({'error': str(e)}), 500


@app.route('/api/power-advisor/<node>')
def api_power_advisor(node):
    """Predicted neighbour SNR after a TX power cut (?cut_db=, ?hours=24).
    Without cut_db: the 0..20 dB curve and the largest safe cut. Refuses
    infrastructure radios (their power is never cut) unless an admin asks."""
    try:
        hours = max(1, min(24 * 31, int(request.args.get('hours', 24))))
        cut = request.args.get('cut_db')
        cut = float(cut) if cut not in (None, '') else None
    except (TypeError, ValueError):
        return jsonify({'error': 'hours and cut_db must be numbers'}), 400
    result = power_advisor.advise(node, cut_db=cut, hours=hours, allow_infra=auth.is_admin())
    if result.get('error'):
        return jsonify(result), 404
    return jsonify(result)


def _node_aim(node_name):
    """Aim summary for the node views; never breaks the page."""
    try:
        return aim_check.radio_aim(node_name)
    except Exception:
        logger.exception("Aim summary failed for %s", node_name)
        return None


@app.route('/api/reports/drift')
def api_settings_drift():
    """Firmware/settings drift across RF links, sites and the whole mesh."""
    scope = request.args.get('scope', 'all')
    try:
        return jsonify(drift.run_report(scope=scope))
    except Exception as e:
        logger.exception("Settings drift report failed")
        return jsonify({'error': str(e)}), 500


# ---- Sector Airtime (TODO #6) ----
@app.route('/api/reports/airtime', methods=['GET', 'POST'])
def api_sector_airtime():
    """Per-sector clients, hearing matrix, hidden pairs and contention.
    POST {overrides, scope?, hours?} previews a Channel Map what-if plan."""
    body = (request.get_json(silent=True) or {}) if request.method == 'POST' else {}
    scope = body.get('scope') or request.args.get('scope', 'all')
    try:
        hours = int(body.get('hours') or request.args.get('hours') or 24)
    except (TypeError, ValueError):
        return jsonify({'error': 'hours must be a number'}), 400
    try:
        return jsonify(airtime.run_report(scope=scope, hours=hours, overrides=body.get('overrides') or None))
    except Exception as e:
        logger.exception("Sector airtime report failed")
        return jsonify({'error': str(e)}), 500
# ---- end Sector Airtime ----


# ---- Channel Map (TODO #3) ----
def _pmtiles_header(path):
    """Zoom range and bounds from a PMTiles v3 header (first 127 bytes)."""
    with open(path, 'rb') as f:
        head = f.read(127)
    if len(head) < 127 or head[:7] != b'PMTiles' or head[7] != 3:
        return None
    min_zoom, max_zoom = head[100], head[101]
    west, south, east, north = (v / 1e7 for v in struct.unpack('<4i', head[102:118]))
    return {'min_zoom': min_zoom, 'max_zoom': max_zoom, 'bounds': [west, south, east, north]}


@app.route('/api/map/base')
def api_map_base():
    """Offline base map layers for the Channel Map: every .pmtiles extract in
    the maps folder, least detailed first (drawn underneath). Empty means
    online OpenStreetMap tiles."""
    layers = []
    folder = config.OFFLINE_MAP_DIR
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        path = os.path.join(folder, name)
        if not name.endswith('.pmtiles') or not os.path.isfile(path):
            continue
        header = _pmtiles_header(path)
        if not header:
            continue
        stat = os.stat(path)
        layers.append({'name': name[:-len('.pmtiles')], 'url': f'/maps/{name}', 'size_bytes': stat.st_size,
                       'updated': datetime.fromtimestamp(stat.st_mtime).strftime('%Y-%m-%d %H:%M'),
                       **header})
    layers.sort(key=lambda l: (l['max_zoom'], -(l['bounds'][2] - l['bounds'][0]) * (l['bounds'][3] - l['bounds'][1])))
    return jsonify({'offline': bool(layers), 'layers': layers})


@app.route('/maps/<path:filename>')
def offline_map_file(filename):
    """Serve the offline map with HTTP range support (the PMTiles reader
    fetches byte ranges, not the whole file)."""
    if not filename.endswith('.pmtiles'):
        abort(404)
    return send_from_directory(os.path.abspath(config.OFFLINE_MAP_DIR), filename, conditional=True)


@app.route('/api/channel-map')
def api_channel_map():
    """Located radios, channel conflicts and RF links for the Channel Map tab."""
    return jsonify(channel_map.build_map(
        scope=request.args.get('scope', 'all'),
        max_km=request.args.get('max_km'),
        center=request.args.get('center'),
        include_inactive=request.args.get('include_inactive') in ('1', 'true')))


@app.route('/api/channel-map/what-if', methods=['POST'])
def api_channel_map_what_if():
    """Recompute conflicts with temporary channel overrides (nothing is saved).
    Body: {overrides: {name: {frequency, chanbw}} or "name freq width" lines,
    scope?, max_km?, center?, include_inactive?}"""
    body = request.get_json(silent=True) or {}
    return jsonify(channel_map.build_map(
        scope=body.get('scope', 'all'), max_km=body.get('max_km'), center=body.get('center'),
        overrides=body.get('overrides') or {}, include_inactive=bool(body.get('include_inactive'))))


@app.route('/api/spectrum', methods=['GET', 'POST'])
def api_spectrum():
    """Spectrum by location: per site (and per scanned radio) which 5 MHz
    slots are ours, busy, partly used or free. GET ?scope=infrastructure|all
    &low&high&include_inactive; POST the same as JSON plus overrides (what-if
    lines, nothing is saved)."""
    body = (request.get_json(silent=True) or {}) if request.method == "POST" else request.args
    try:
        low = float(body.get('low') or spectrum_view.DEFAULT_BAND[0])
        high = float(body.get('high') or spectrum_view.DEFAULT_BAND[1])
    except (TypeError, ValueError):
        return jsonify({'error': 'low/high must be MHz'}), 400
    if high - low < 20 or high - low > 1000:
        return jsonify({'error': 'band must be 20 to 1000 MHz wide'}), 400
    inactive = body.get('include_inactive')
    at = None
    if body.get('at'):
        text = str(body['at']).replace('T', ' ').strip()
        for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M'):
            try:
                at = datetime.strptime(text, fmt)
                break
            except ValueError:
                pass
        if at is None:
            return jsonify({'error': 'at must be YYYY-MM-DD HH:MM[:SS]'}), 400
    return jsonify(spectrum_view.build(
        scope='all' if body.get('scope') == 'all' else 'infrastructure', band=(low, high),
        overrides=(body.get('overrides') or None) if request.method == 'POST' else None,
        include_inactive=inactive in (True, '1', 'true'), at=at))


@app.route('/api/band-check')
def api_band_check():
    """Radios whose channel runs past an amateur band edge (band_check.py):
    `radios` worst first, `count`, `allocations`, `note` (Part 97 vs Part 15).
    ?include_inactive=1 adds radios not seen for over 7 days."""
    return jsonify(band_check.summary(
        include_inactive=request.args.get('include_inactive') in ('1', 'true')))


@app.route('/api/wifi-survey/tonight', methods=['GET', 'POST', 'DELETE'])
def api_wifi_survey_tonight():
    """Radios queued for tonight's WiFi survey run (scan reminders). POST
    {radios: [...], reason?} adds, DELETE {radios?} removes (all without)."""
    if request.method == 'GET':
        return jsonify({'queued': wifi_survey.queued(), 'hour': config.WIFI_SURVEY_HOUR})
    body = request.get_json(silent=True) or {}
    radios = body.get('radios')
    if request.method == 'DELETE':
        removed = wifi_survey.unqueue(radios if isinstance(radios, list) else None)
        return jsonify({'removed': removed, 'queued': wifi_survey.queued()})
    if not isinstance(radios, list) or not radios:
        return _json_error('radios (a list) is required')
    added = wifi_survey.queue_tonight(radios, (body.get('reason') or '').strip() or None)
    return jsonify({'added': added, 'queued': wifi_survey.queued(), 'hour': config.WIFI_SURVEY_HOUR})


# ---- Prometheus details, alarms, per-link alerts, link potential (TODO #63-74) ----
@app.route('/api/prometheus/status')
def api_prometheus_status():
    return jsonify(prom_source.status())


@app.route('/api/prometheus/node/<name>')
def api_prometheus_node(name):
    """Extra details for one node read from Prometheus now (node page)."""
    hours = max(1, min(_hours_arg(24), 24 * 7))
    out = prom_source.node_details(name, hours=hours)
    out['alarms'] = prom_watch.active(name.lower())
    out['stored'] = prom_source.node_history(name.lower(), hours=72)[-1:] or None
    return jsonify(out)


@app.route('/api/prometheus/link/<a>/<b>')
def api_prometheus_link(a, b):
    """Per direction: station MCS / rate / signal and LQM ping quality."""
    return jsonify(prom_source.link_series(a.lower(), b.lower(), hours=max(1, min(_hours_arg(24), 24 * 31))))


def run_prometheus_task():
    try:
        result = prom_source.snapshot()
        for event in result['events']:
            socketio.emit('new_event', event)
        return result
    except Exception as exc:
        logger.error("Prometheus snapshot error: %s", exc)
        return {'nodes': 0, 'events': [], 'error': str(exc)}


@app.route('/api/prometheus/snapshot', methods=['POST'])
def api_prometheus_snapshot():
    result = run_prometheus_task()
    if result.get('error'):
        return jsonify(result), 502 if result['error'] != 'disabled' else 409
    return jsonify(result)


@app.route('/api/prometheus/alarms')
def api_prometheus_alarms():
    return jsonify({'alarms': prom_watch.active(request.args.get('node') or None)})


@app.route('/api/link-alerts', methods=['GET', 'POST'])
def api_link_alerts():
    if request.method == 'GET':
        return jsonify({'rules': link_alerts.list_rules()})
    try:
        rule_id = link_alerts.save_rule(request.get_json(silent=True) or {})
    except ValueError as exc:
        return _json_error(str(exc))
    return jsonify({'id': rule_id, 'rules': link_alerts.list_rules()})


@app.route('/api/link-alerts/<int:rule_id>', methods=['PATCH', 'DELETE'])
def api_link_alert(rule_id):
    if request.method == 'DELETE':
        if not link_alerts.delete_rule(rule_id):
            return jsonify({'error': 'no such rule'}), 404
        return jsonify({'deleted': rule_id, 'rules': link_alerts.list_rules()})
    try:
        link_alerts.save_rule(request.get_json(silent=True) or {}, rule_id=rule_id)
    except ValueError as exc:
        return _json_error(str(exc))
    except LookupError:
        return jsonify({'error': 'no such rule'}), 404
    return jsonify({'rules': link_alerts.list_rules()})


@app.route('/api/link-alerts/clients/<node>')
def api_link_alert_clients(node):
    """RF clients of a radio, to add one rule per client of a sector."""
    return jsonify({'node': node.lower(), 'clients': link_alerts.sector_clients(node.lower())})


# ---- Radio details over SSH (ssh_collect.py) ----

def run_ssh_collect_task(nodes=None, slow=None, manual=False):
    try:
        result = ssh_collect.run(nodes, slow=slow, manual=manual)
        for event in result.get('events', []):
            socketio.emit('new_event', event)
        return result
    except Exception as exc:
        logger.error("SSH collection error: %s", exc)
        return {'results': [], 'events': [], 'error': str(exc)}


@app.route('/api/ssh/status')
def api_ssh_status():
    return jsonify(ssh_collect.status())


@app.route('/api/ssh/collect', methods=['POST'])
def api_ssh_collect():
    body = request.get_json(silent=True) or {}
    if not ssh_collect.key_present():
        return jsonify({'error': 'No SSH key yet: run python ssh_collect.py --keygen on this PC.'}), 409
    if ssh_collect.status()['running']:
        return jsonify({'error': 'A collection is already running.'}), 409
    slow = body.get('slow') if isinstance(body.get('slow'), bool) else None
    if body.get('node'):
        result = run_ssh_collect_task([str(body['node'])], slow=slow, manual=True)
        if result.get('busy'):
            return jsonify({'error': 'A collection is already running.'}), 409
        return jsonify(result), 503 if result.get('error') else 200
    socketio.start_background_task(run_ssh_collect_task, None, slow, True)
    return jsonify({'started': True}), 202


@app.route('/api/ssh/node/<path:name>')
def api_ssh_node(name):
    return jsonify(ssh_collect.node_details(name, hours=max(1, min(_hours_arg(24), 24 * 31))))


@app.route('/api/ssh/traffic/<path:name>', methods=['POST'])
def api_ssh_traffic(name):
    """Node traffic now over SSH (read-only script; nothing stored). A POST,
    so it needs the login when a password is set: it names hosts and addresses."""
    body = request.get_json(silent=True) or {}
    node = database.get_node(name.lower())
    if not node:
        return jsonify({'error': 'Node not found'}), 404
    try:
        seconds = int(body.get('seconds') or ssh_traffic.DEFAULT_SECONDS)
    except (TypeError, ValueError):
        seconds = ssh_traffic.DEFAULT_SECONDS
    result = ssh_traffic.traffic(node['name'], seconds)
    if result.get('error'):
        return jsonify(result), 409 if result.get('error_kind') == 'no_key' else 502
    return jsonify(result)


@app.route('/routes/<int:path_id>/traffic')
def route_traffic_page(path_id):
    """Traffic along one Route Watch path (route_traffic.py)."""
    return render_template('traffic.html', path_id=path_id)


@app.route('/api/routes/<int:path_id>/traffic', methods=['POST'])
def api_route_traffic(path_id):
    """Read every SSH-reachable node on the path now (nothing stored). A POST,
    so it needs the login when a password is set: it names hosts and addresses."""
    body = request.get_json(silent=True) or {}
    try:
        seconds = int(body.get('seconds') or ssh_traffic.DEFAULT_SECONDS)
    except (TypeError, ValueError):
        seconds = ssh_traffic.DEFAULT_SECONDS
    result = route_traffic.route_traffic(path_id, seconds)
    if result.get('error_kind') == 'not_found':
        return jsonify(result), 404
    if result.get('error_kind') == 'no_key':
        return jsonify(result), 409
    return jsonify(result)


@app.route('/api/ssh/snapshot/<int:snap_id>')
def api_ssh_snapshot(snap_id):
    # Logs and settings: behind the login when one is set (uci secrets are already removed).
    if not auth.is_admin():
        return jsonify({'error': 'Log in as an admin to read node logs and settings', 'login_required': True}), 401
    snap = ssh_collect.snapshot(snap_id)
    return jsonify(snap) if snap else (jsonify({'error': 'not found'}), 404)


@app.route('/api/reports/link-potential')
def api_link_potential():
    return jsonify(link_potential.report(hours=max(1, min(_hours_arg(24), 24 * 31))))


# ---- Embeddable panels (embeds.py) ----
def _embed_args():
    try:
        refresh = max(0, min(int(request.args.get('refresh', 120)), 3600))
    except ValueError:
        refresh = 120
    return refresh, 'dark' if request.args.get('theme') == 'dark' else 'light'


def _embed_response(body, mimetype):
    resp = app.response_class(body, mimetype=mimetype)
    resp.headers['Cache-Control'] = 'max-age=60'
    resp.headers['Content-Security-Policy'] = "frame-ancestors *"
    return resp


@app.route('/embed/node/<name>')
def embed_node(name):
    card = embeds.node_card(name)
    if card is None:
        return _embed_response(f'<p>Unknown node {html.escape(name)}</p>', 'text/html'), 404
    refresh, theme = _embed_args()
    return _embed_response(embeds.render(card, request.host_url, refresh, theme), 'text/html')


@app.route('/embed/site/<code>')
def embed_site(code):
    card = embeds.site_card(code)
    if card is None:
        return _embed_response(f'<p>Unknown site {html.escape(code)}</p>', 'text/html'), 404
    refresh, theme = _embed_args()
    return _embed_response(embeds.render(card, request.host_url, refresh, theme), 'text/html')


@app.route('/embed/node/<name>/badge.svg')
def embed_node_badge(name):
    return _embed_response(embeds.node_badge(name), 'image/svg+xml')


@app.route('/embed/site/<code>/badge.svg')
def embed_site_badge(code):
    return _embed_response(embeds.site_badge(code), 'image/svg+xml')


# ---- Channel planner (TODO #4) ----
@app.route('/api/channel-planner', methods=['POST'])
def api_channel_planner():
    """Ranked channel plans for a site or radio list (nothing is saved).
    Body: {site? | radios?: [...], band?: [low, high], widths?: [..] | {name: [..]},
    locked?: [...], move_clients?: bool, top?: N, compare?: "name freq width" lines,
    idle_off?: bool (default true: radios with no RF links are suggested off),
    separate_sectors?: bool (default true: one channel per radio on a mast, as AREDN recommends),
    protected?: [...] (default: the saved list, /api/channel-planner/protected)}"""
    body = request.get_json(silent=True) or {}
    radios = body.get('radios')
    if isinstance(radios, str):
        radios = [n for n in radios.replace(',', ' ').split() if n]
    locked = body.get('locked')
    if isinstance(locked, str):
        locked = [n for n in locked.replace(',', ' ').split() if n]
    band = body.get('band')
    if band:
        try:
            band = [float(band[0]), float(band[1])]
        except (TypeError, ValueError, IndexError):
            return jsonify({'error': 'band must be [low, high] in MHz'}), 400
        if band[1] - band[0] < 10:
            return jsonify({'error': 'band is too narrow'}), 400
    if not body.get('site') and not radios:
        return jsonify({'error': 'site or radios is required'}), 400
    try:
        top = max(1, min(10, int(body.get('top') or 3)))
    except (TypeError, ValueError):
        top = 3
    result = channel_planner.plan(
        site=body.get('site'), radios=radios, band=band, widths=body.get('widths'),
        locked=locked, move_clients=body.get('move_clients', True) is not False,
        top=top, compare=body.get('compare') or None, idle_off=body.get('idle_off', True) is not False,
        separate_sectors=body.get('separate_sectors', True) is not False,
        protected=body.get('protected') if 'protected' in body else None)
    if result.get('error'):
        return jsonify(result), 400
    return jsonify(result)


@app.route('/api/channel-planner/protected', methods=['GET', 'POST'])
def api_channel_planner_protected():
    """Radios the planner protects by default (keep their channel, nothing in
    range may share or overlap it). POST {radios: [...] | "a, b"} replaces the list."""
    if request.method == 'POST':
        body = request.get_json(silent=True) or {}
        return jsonify({'radios': channel_planner.set_protected(body.get('radios') or [])})
    return jsonify({'radios': channel_planner.get_protected()})
# ---- end Channel Map ----
# --- Link Watch routes ---
@app.route('/api/reports/noise')
def api_noise_report():
    """Noise-floor watch: all radios' status, or ?node= one radio's series,
    baseline and hour-of-day profile."""
    hours = max(1, min(24 * 31, request.args.get('hours', 72, type=int)))
    days = max(1, min(31, request.args.get('days', 7, type=int)))
    return jsonify(link_watch.noise_report(node=request.args.get('node') or None, hours=hours, days=days))


@app.route('/api/reports/one-way')
def api_one_way_report():
    """One-way link alarm: flagged, pending and recently cleared RF pairs."""
    hours = max(1, min(24 * 31, request.args.get('hours', 24, type=int)))
    return jsonify(link_watch.one_way_report(hours=hours))
# --- end Link Watch routes ---


# --- Route Watch routes (route_watch.py) ---
def _hours_arg(default=24, limit=24 * 31):
    try:
        return max(1, min(limit, int(request.args.get('hours', default))))
    except (TypeError, ValueError):
        return default


@app.route('/api/routes', methods=['GET'])
def api_routes():
    """Watched paths with status, last route, baseline and hop-count series."""
    return jsonify(route_watch.list_report(hours=_hours_arg()))


@app.route('/api/routes', methods=['POST'])
def api_routes_add():
    """Add a path {source? (empty = starting node), target, label?}."""
    body = request.get_json(silent=True) or {}
    try:
        path_id = route_watch.add_path(body.get('source'), body.get('target'), body.get('label'))
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    return jsonify({'success': True, 'id': path_id})


@app.route('/api/routes/<int:path_id>', methods=['DELETE'])
def api_routes_delete(path_id):
    """Delete a manual path (an automatic one is disabled instead)."""
    if not route_watch.delete_path(path_id):
        return jsonify({'error': 'Path not found'}), 404
    return jsonify({'success': True})


@app.route('/api/routes/<int:path_id>/history')
def api_routes_history(path_id):
    result = route_watch.path_history(path_id, hours=_hours_arg())
    if result is None:
        return jsonify({'error': 'Path not found'}), 404
    return jsonify(result)


@app.route('/api/routes/<int:path_id>/why')
def api_routes_why(path_id):
    """Why did the route change: routes used, each switch with its likely cause, flaps per day."""
    result = route_watch.why_changed(path_id, hours=_hours_arg(default=72))
    if result is None:
        return jsonify({'error': 'Path not found'}), 404
    return jsonify(result)


@app.route('/api/routes/<int:path_id>/run', methods=['POST'])
def api_routes_run(path_id):
    """Traceroute one path now (gated by the starting node)."""
    result = route_watch.run_one(path_id)
    if result is None:
        return jsonify({'error': 'Path not found'}), 404
    for event in result['events']:
        socketio.emit('new_event', event)
    if result.get('aborted'):
        return jsonify({'error': result['aborted'], 'gateway_unreachable': result['aborted'] != 'busy'}), 503
    return jsonify(result)


@app.route('/api/path')
def api_path_view():
    """Expected path, watched-route history and per-hop link quality between
    source (empty = starting node) and target (path_view.py)."""
    try:
        return jsonify(path_view.view(request.args.get('source'), request.args.get('target'),
                                      hours=_hours_arg()))
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400


@app.route('/api/path/live', methods=['POST'])
def api_path_live():
    """Traceroute source -> target now and grade each hop (503 when the
    starting node is unreachable)."""
    body = request.get_json(silent=True) or {}
    try:
        result = path_view.live(body.get('source'), body.get('target'), hours=int(body.get('hours') or 24))
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    if result.get('error'):
        return jsonify(result), 503 if result.get('gateway_unreachable') else 502
    return jsonify(result)


@app.route('/api/reports/spof')
def api_report_spof():
    """Links and nodes whose loss cuts nodes off from the starting node,
    ranked by nodes behind x weakness (spof.py); tunnels=0 = internet down."""
    return jsonify(spof.report(hours=_hours_arg(),
                               exclude_tunnels=request.args.get('tunnels') in ('0', 'false', 'no')))


@app.route('/api/search')
def api_search():
    """Global search (search.py): nodes, callsigns, sites, MACs, IPs,
    LAN devices, services and phones, ranked, each with a URL to open."""
    return jsonify(search.search(request.args.get('q', ''),
                                 limit=max(1, min(request.args.get('limit', search.LIMIT, type=int), 100))))


@app.route('/api/sites')
def api_sites():
    return jsonify({'sites': site_dashboard.sites()})


@app.route('/api/sites/<code>')
def api_site(code):
    """Site dashboard data: radios, spectrum pairs, clients per sector, uplink
    paths, dependencies, health scores, events, notes, maintenance."""
    result = site_dashboard.build(code, hours=_hours_arg())
    if result is None:
        return jsonify({'error': f'No infrastructure nodes with site {code.upper()}',
                        'sites': site_dashboard.sites()}), 404
    return jsonify(result)


# --- Capacity + scheduled iPerf (capacity.py) ---
@app.route('/api/capacity')
def api_capacity():
    """Capacity per key link direction: overnight iPerf capacity, PHY rate,
    traffic estimate, spare, nightly trend; plus the schedule's state."""
    return jsonify(capacity.report(hours=_hours_arg(168)))


@app.route('/api/capacity/link')
def api_capacity_link():
    source = (request.args.get('source') or '').strip().lower()
    target = (request.args.get('target') or '').strip().lower()
    if not source or not target:
        return jsonify({'error': 'source and target are required'}), 400
    return jsonify(capacity.link_series(source, target, hours=_hours_arg(168)))


@app.route('/api/capacity/links', methods=['POST'])
def api_capacity_links():
    """Add a key pair {source, target} or turn one on/off {source, target, enabled}."""
    body = request.get_json(silent=True) or {}
    try:
        if 'enabled' in body:
            capacity.set_enabled((body.get('source') or '').lower(), (body.get('target') or '').lower(),
                                 bool(body['enabled']))
        else:
            capacity.add_link(body.get('source'), body.get('target'))
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    return jsonify({'success': True, 'key_links': len(capacity.key_links())})


@app.route('/api/capacity/run', methods=['POST'])
def api_capacity_run():
    """Start the scheduled iPerf pass now (background; ends at the schedule end
    or after one round when run outside the window)."""
    if capacity.schedule_state['running']:
        return jsonify({'error': 'already running', 'state': capacity.schedule_state}), 409
    if not gateway.is_reachable():
        return gateway_error_response()
    socketio.start_background_task(run_iperf_schedule_task, True)
    return jsonify({'success': True, 'planned': len(capacity.key_links())})


def run_iperf_schedule_task(manual=False):
    try:
        deadline = datetime.now() + timedelta(hours=1) if manual else None
        result = capacity.run_schedule(deadline=deadline, rounds=1 if manual else None)
        logger.info("Scheduled iPerf: %s", result)
    except Exception as exc:
        logger.error("Scheduled iPerf error: %s", exc)
# --- end Capacity ---


# --- Weekly report (weekly_report.py) ---
@app.route('/api/weekly-reports')
def api_weekly_reports():
    return jsonify({'reports': weekly_report.list_reports(),
                    'channels': weekly_report.get_channels(),
                    'schedule': {'enabled': config.WEEKLY_REPORT_ENABLED, 'day': config.WEEKLY_REPORT_DAY,
                                 'time': config.WEEKLY_REPORT_TIME,
                                 'time_zone': official_time.schedule_label()}})


@app.route('/api/weekly-reports/<int:report_id>')
def api_weekly_report(report_id):
    r = weekly_report.get(report_id)
    if not r:
        return jsonify({'error': 'Report not found'}), 404
    return jsonify(r)


@app.route('/api/weekly-reports', methods=['POST'])
def api_weekly_report_generate():
    """Build and save a report for the last 7 days now; {send: true} also sends it."""
    body = request.get_json(silent=True) or {}
    return jsonify(weekly_report.generate(trigger='manual', send_now=bool(body.get('send'))))


@app.route('/api/weekly-reports/<int:report_id>/send', methods=['POST'])
def api_weekly_report_send(report_id):
    body = request.get_json(silent=True) or {}
    sent = weekly_report.send(report_id, channels=body.get('channels'))
    if sent is None:
        return jsonify({'error': 'Report not found'}), 404
    return jsonify({'sent': sent})


@app.route('/api/weekly-reports/<int:report_id>', methods=['DELETE'])
def api_weekly_report_delete(report_id):
    if not weekly_report.delete(report_id):
        return jsonify({'error': 'Report not found'}), 404
    return jsonify({'success': True})


@app.route('/api/weekly-reports/channels', methods=['POST'])
def api_weekly_report_channels():
    """Channels the scheduled report is sent on (names only; secrets stay in notify)."""
    body = request.get_json(silent=True) or {}
    return jsonify({'channels': weekly_report.set_channels(body.get('channels') or [])})


def run_weekly_report_task():
    try:
        result = weekly_report.generate(trigger='scheduled', send_now=True)
        logger.info("Weekly report %s saved, sent: %s", result['id'], result['sent'])
    except Exception as exc:
        logger.error("Weekly report error: %s", exc)
# --- end Weekly report ---


# --- Link budget + terrain (link_budget.py) ---
@app.route('/api/link-budget/<a>/<b>')
def api_link_budget(a, b):
    """Predicted vs measured signal both ways, terrain profile and Fresnel
    clearance for an RF pair (elevations from the cache or Open-Meteo)."""
    result = link_budget.budget(a, b, hours=_hours_arg())
    if result.get('error'):
        return jsonify(result), 404
    return jsonify(result)


@app.route('/api/reports/link-budget')
def api_link_budget_report():
    """Link budget summary for every current RF link with an infrastructure end."""
    return jsonify(link_budget.infrastructure_links(hours=_hours_arg()))
# --- end Link budget ---


def run_route_watch_task():
    """Scheduled Route Watch run; never blocks scans (own APScheduler job)."""
    try:
        result = route_watch.run_paths()
        for event in result['events']:
            socketio.emit('new_event', event)
        if result.get('aborted'):
            logger.info("Route watch skipped: %s", result['aborted'])
    except Exception as exc:
        logger.error("Route watch error: %s", exc)
# --- end Route Watch routes ---


@app.route('/api/reports/site-matrix', methods=['GET', 'POST'])
def api_site_matrix():
    """Site neighbor matrix: ?site=COL or ?radios=a,b,c, &hours=24. POST
    {site|radios, hours, overrides} adds planned channel relations (what-if)."""
    body = request.get_json(silent=True) or {}
    site = body.get('site') or request.args.get('site')
    radios = body.get('radios') or request.args.get('radios')
    if isinstance(radios, str):
        radios = [n for n in radios.replace(',', ' ').split() if n]
    if not site and not radios:
        return jsonify({'error': 'site or radios is required'}), 400
    try:
        hours = int(body.get('hours') or request.args.get('hours') or 24)
    except (TypeError, ValueError):
        return jsonify({'error': 'hours must be a number'}), 400
    result = site_matrix.build(site=site, radios=radios, hours=hours,
                               overrides=body.get('overrides') or request.args.get('overrides') or None)
    if result.get('error'):
        return jsonify(result), 404
    return jsonify(result)


@app.route('/api/rf-stats/diagnose/<a>/<b>')
def api_rf_diagnose_pair(a, b):
    """Diagnose everything known about the link between two nodes."""
    hours = max(1, min(24 * 31, request.args.get('hours', 24, type=int)))
    return jsonify(link_diagnostics.diagnose_pair(a, b, hours=hours))


@app.route('/api/rf-stats/diagnose/<a>/<b>/live', methods=['POST'])
def api_rf_diagnose_pair_live(a, b):
    """Ping/traceroute between the two nodes from their own CGI."""
    result = link_diagnostics.run_live_checks(a, b)
    if result.get('gateway_unreachable'):
        return jsonify(result), 503
    if result.get('error'):
        return jsonify(result), 400
    return jsonify(result)


# --- change log (TODO #1) ---------------------------------------------------

@app.route('/api/changes', methods=['GET'])
def api_list_changes():
    """Channel/power/antenna/firmware changes, newest first."""
    node = (request.args.get('node') or '').strip().lower() or None
    hours = request.args.get('hours', type=int)
    limit = max(1, min(5000, request.args.get('limit', 2000, type=int)))
    return jsonify({'changes': change_log.list_changes(node=node, hours=hours, limit=limit),
                    'categories': list(change_log.CATEGORIES), 'origins': list(change_log.ORIGINS)})


@app.route('/api/changes', methods=['POST'])
def api_add_change():
    """Record a manual change {node_name, description, category?, timestamp?, peer_node?, author?,
    origin? (user|syslog|scan|other, default user)}."""
    data = request.get_json(silent=True) or {}
    try:
        change = change_log.add_change(
            data.get('node_name'), data.get('description'), data.get('category') or 'other',
            data.get('timestamp'), data.get('peer_node'), data.get('author'), data.get('origin') or 'user')
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    return jsonify({'success': True, 'change': change})


@app.route('/api/changes/<int:change_id>', methods=['PATCH'])
def api_update_change(change_id):
    """Edit an entry {category?, description?, peer_node?, origin?, timestamp? (user entries)}
    (admin login)."""
    data = request.get_json(silent=True) or {}
    try:
        change = change_log.update_change(change_id, data.get('category'), data.get('description'),
                                          data.get('peer_node'), data.get('origin'), data.get('timestamp'))
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    if not change:
        return jsonify({'error': 'Change not found'}), 404
    return jsonify({'success': True, 'change': change})


@app.route('/api/changes/<int:change_id>', methods=['DELETE'])
def api_delete_change(change_id):
    if not change_log.delete_change(change_id):
        return jsonify({'error': 'Change not found'}), 404
    return jsonify({'success': True})


@app.route('/api/changes/<int:change_id>/compare')
def api_compare_change(change_id):
    """Before vs. after stats for every RF link of the changed node."""
    hours = request.args.get('hours', 24, type=int)
    result = change_log.compare_change(change_id, window_hours=hours)
    if result is None:
        return jsonify({'error': 'Change not found'}), 404
    return jsonify(result)

# --- end change log ---------------------------------------------------------

# --- notes on nodes, links and sites (TODO #23) ----------------------------

@app.route('/api/notes', methods=['GET'])
def api_list_notes():
    """Notes for ?node (its own, its links' and its site's), ?node&peer (the
    pair, both nodes and both sites), ?site, or all; ?pinned=1 for pinned only."""
    pinned = request.args.get('pinned')
    return jsonify({'notes': notes.list_notes(
        node=request.args.get('node'), peer=request.args.get('peer'), site=request.args.get('site'),
        pinned=None if pinned in (None, '') else pinned in ('1', 'true'),
        limit=request.args.get('limit', 200, type=int))})


@app.route('/api/notes', methods=['POST'])
def api_add_note():
    """{target_type?, node_name?, peer_node?, site?, text, author?, pinned?, event_time?}"""
    try:
        note = notes.add_note(request.get_json(silent=True) or {})
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    return jsonify({'success': True, 'note': note})


@app.route('/api/notes/<int:note_id>', methods=['PATCH'])
def api_update_note(note_id):
    """Edit {text?, pinned?, event_time?, author?}."""
    try:
        note = notes.update_note(note_id, request.get_json(silent=True) or {})
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    if not note:
        return jsonify({'error': 'Note not found'}), 404
    return jsonify({'success': True, 'note': note})


@app.route('/api/notes/<int:note_id>', methods=['DELETE'])
def api_delete_note(note_id):
    if not notes.delete_note(note_id):
        return jsonify({'error': 'Note not found'}), 404
    return jsonify({'success': True})

# --- end notes ---------------------------------------------------------------


# --- maintenance windows (TODO #22) -------------------------------------------

def _node_maintenance(node_name):
    """The window covering a node now (for the node page), plus its site code."""
    try:
        w = maintenance.covering_window(node_name)
        return {'active': w, 'site': maintenance.site_of(node_name)}
    except Exception as exc:
        logger.debug(f"maintenance lookup failed for {node_name}: {exc}")
        return {'active': None, 'site': None}


@app.route('/api/maintenance', methods=['GET'])
def api_list_maintenance():
    """Maintenance windows ending within the last `days` (default 14), plus active ones."""
    days = max(1, min(90, request.args.get('days', 14, type=int)))
    return jsonify({'windows': maintenance.list_windows(days=days),
                    'active': maintenance.active_windows(),
                    'grace_minutes': config.MAINTENANCE_GRACE_MINUTES,
                    'sites': database.get_site_names(), 'scopes': list(maintenance.SCOPES)})


@app.route('/api/maintenance/active')
def api_active_maintenance():
    """Windows covering now (grace period included), for the header banner."""
    return jsonify({'active': maintenance.active_windows(),
                    'grace_minutes': config.MAINTENANCE_GRACE_MINUTES})


@app.route('/api/maintenance', methods=['POST'])
def api_create_maintenance():
    """{scope, site?, nodes?, start?, end? | duration_minutes?, note?, author?,
    include_rf_peers?, change_log?}"""
    try:
        window = maintenance.create_window(request.get_json(silent=True) or {})
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    socketio.emit('maintenance_update', {'active': maintenance.active_windows()})
    return jsonify({'success': True, 'window': window})


@app.route('/api/maintenance/<int:window_id>', methods=['PATCH'])
def api_update_maintenance(window_id):
    """{end_now: true} | {extend_minutes: N} | {end: ts} | {note}"""
    try:
        window = maintenance.update_window(window_id, request.get_json(silent=True) or {})
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    if window is None:
        return jsonify({'error': 'Window not found'}), 404
    socketio.emit('maintenance_update', {'active': maintenance.active_windows()})
    return jsonify({'success': True, 'window': window})


@app.route('/api/maintenance/<int:window_id>', methods=['DELETE'])
def api_delete_maintenance(window_id):
    if not maintenance.delete_window(window_id):
        return jsonify({'error': 'Window not found'}), 404
    socketio.emit('maintenance_update', {'active': maintenance.active_windows()})
    return jsonify({'success': True})

# --- end maintenance windows ---------------------------------------------------


@app.route('/api/rf-stats/summary')
def api_get_rf_stats_summary():
    """Get RF stats collection status"""
    summary = rf_stats.get_rf_stats_summary()
    return jsonify(summary)


# ============ Time-Window Reports ============

def _report_args():
    """Common Reports-tab query args: the window plus the page filters."""
    cats = request.args.get('events')
    return {
        'start': request.args.get('start'),
        'end': request.args.get('end'),
        'scope': request.args.get('scope', 'all'),
        'link_type': request.args.get('link_type', 'all'),
        'search': request.args.get('search', ''),
        'sample_type': request.args.get('sample_type', 'all'),
        'event_categories': cats.split(',') if cats else None,
        'severity': request.args.get('severity', 'all'),
    }


@app.route('/api/reports/window')
def api_report_window():
    """Everything collected in [start, end), filtered like the other pages."""
    try:
        return jsonify(reports.window_report(**_report_args()))
    except reports.ReportError as exc:
        return jsonify({'error': str(exc)}), 400


@app.route('/api/reports/window/node/<name>')
def api_report_window_node(name):
    try:
        return jsonify(reports.node_series(
            name.lower(), request.args.get('start'), request.args.get('end')))
    except reports.ReportError as exc:
        return jsonify({'error': str(exc)}), 400


# --- Health score + what changed (health_score.py) ---
@app.route('/api/reports/health-score')
def api_health_score():
    """Per-bucket 0-100 scores for nodes (kind=node) or RF links (kind=link)
    in [start, end), filtered like the Reports tab; worst drops first."""
    try:
        return jsonify(health_score.scores(
            request.args.get('start'), request.args.get('end'),
            kind='link' if request.args.get('kind') == 'link' else 'node',
            scope=request.args.get('scope', 'all'),
            link_type=request.args.get('link_type', 'all'),
            search=request.args.get('search', '')))
    except reports.ReportError as exc:
        return jsonify({'error': str(exc)}), 400


@app.route('/api/reports/what-changed')
def api_what_changed():
    """Events, reboots, config/noise/route changes, starting-node outages,
    maintenance and notes around [start, end) for node (and optional peer)."""
    node = (request.args.get('node') or '').strip().lower()
    if not node:
        return jsonify({'error': 'node is required'}), 400
    peer = (request.args.get('peer') or '').strip().lower() or None
    try:
        return jsonify(health_score.what_changed(
            node, request.args.get('start'), request.args.get('end'), peer=peer,
            pad_minutes=request.args.get('pad_minutes', type=float)))
    except reports.ReportError as exc:
        return jsonify({'error': str(exc)}), 400
# --- end health score ---


@app.route('/api/reports/heatmap')
def api_report_heatmap():
    """Node x hour heatmap (heatmap.py): metric=reach|lq, fold=1 for hour of day."""
    try:
        return jsonify(heatmap.build(
            request.args.get('start'), request.args.get('end'),
            metric=request.args.get('metric', 'reach'),
            fold=request.args.get('fold') in ('1', 'true'),
            scope=request.args.get('scope', 'all'),
            link_type=request.args.get('link_type', 'all'),
            search=request.args.get('search', '')))
    except reports.ReportError as exc:
        return jsonify({'error': str(exc)}), 400


@app.route('/api/reports/swimlanes')
def api_report_swimlanes():
    """One lane per link: good/degraded/flapping/down per bucket, with reboot
    and config-change markers (swimlanes.py)."""
    try:
        return jsonify(swimlanes.build(
            request.args.get('start'), request.args.get('end'),
            scope=request.args.get('scope', 'all'),
            link_type=request.args.get('link_type', 'all'),
            search=request.args.get('search', '')))
    except reports.ReportError as exc:
        return jsonify({'error': str(exc)}), 400


@app.route('/api/reports/unreachable')
def api_report_unreachable():
    """Why each node with failed polls was unreachable (unreachable.py):
    start/end (local YYYY-MM-DDTHH:MM) or hours, plus scope/link_type/search."""
    try:
        return jsonify(reports.unreachable_report(
            start=request.args.get('start'), end=request.args.get('end'),
            hours=request.args.get('hours', 24, type=float),
            scope=request.args.get('scope', 'all'),
            link_type=request.args.get('link_type', 'all'),
            search=request.args.get('search', '')))
    except reports.ReportError as exc:
        return jsonify({'error': str(exc)}), 400


@app.route('/api/reports/uptime')
def api_report_uptime():
    """Node uptime % (uptime.py): start/end (local YYYY-MM-DDTHH:MM) or the
    last `hours` (default 24), plus scope/link_type/search."""
    try:
        start = request.args.get('start')
        end = request.args.get('end')
        if start or end:
            start_dt, end_dt = reports.parse_window(start, end)
        else:
            end_dt = datetime.now()
            hours = min(max(request.args.get('hours', 24, type=float), 0.25), 24 * 32)
            start_dt = end_dt - timedelta(hours=hours)
        return jsonify(uptime.report(start_dt, end_dt,
                                     scope=request.args.get('scope', 'all'),
                                     link_type=request.args.get('link_type', 'all'),
                                     search=request.args.get('search', ''),
                                     hide_quiet=request.args.get('quiet') == 'hide'))
    except reports.ReportError as exc:
        return jsonify({'error': str(exc)}), 400


@app.route('/api/collector/health')
def api_collector_health():
    """Starting-node health (collector_health.py): start/end (local
    YYYY-MM-DDTHH:MM) or the last `hours` (default 24)."""
    try:
        start = request.args.get('start')
        end = request.args.get('end')
        if start or end:
            start_dt, end_dt = reports.parse_window(start, end)
        else:
            end_dt = datetime.now()
            hours = min(max(request.args.get('hours', 24, type=float), 0.25), 24 * 32)
            start_dt = end_dt - timedelta(hours=hours)
        return jsonify(collector_health.report(start_dt.strftime(reports.TS_FMT),
                                               end_dt.strftime(reports.TS_FMT)))
    except reports.ReportError as exc:
        return jsonify({'error': str(exc)}), 400


@app.route('/api/collector/health/check', methods=['POST'])
def api_collector_health_check():
    """Measure the path to the starting node now and store it (kind 'manual')."""
    row = collector_health.record('manual')
    if row is None:
        return jsonify({'error': 'Measurement failed'}), 500
    return jsonify({'success': True, 'check': row})


# --- Weather (weather.py) ---
def _weather_window():
    """(start, end) local timestamps from ?start&end (YYYY-MM-DDTHH:MM) or ?hours."""
    start, end = request.args.get('start'), request.args.get('end')
    if start and end:
        try:
            s = datetime.strptime(start.replace(' ', 'T')[:16], '%Y-%m-%dT%H:%M')
            e = datetime.strptime(end.replace(' ', 'T')[:16], '%Y-%m-%dT%H:%M')
        except ValueError:
            raise ValueError('start and end must be YYYY-MM-DDTHH:MM')
        if e <= s or (e - s).days > 32:
            raise ValueError('end must be after start, at most 32 days')
        return s.strftime('%Y-%m-%d %H:%M:%S'), e.strftime('%Y-%m-%d %H:%M:%S')
    hours = min(max(1, request.args.get('hours', 72, type=int)), 24 * 32)
    e = datetime.now()
    return (e - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S'), e.strftime('%Y-%m-%d %H:%M:%S')


@app.route('/api/weather')
def api_weather():
    """Stored weather observations in a window plus station/poller status."""
    try:
        start, end = _weather_window()
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    return jsonify({'status': weather.status(), 'start': start, 'end': end,
                    'observations': weather.observations(start, end)})


@app.route('/api/weather/correlation')
def api_weather_correlation():
    """Weather vs SNR for one link (?source&target) or one radio (?source)."""
    source = (request.args.get('source') or '').strip()
    if not source:
        return jsonify({'error': 'source is required'}), 400
    try:
        start, end = _weather_window() if request.args.get('start') else (None, None)
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    hours = min(max(1, request.args.get('hours', 168, type=int)), 24 * 32)
    return jsonify(weather.correlation(source, request.args.get('target'), hours=hours, start=start, end=end))


@app.route('/api/weather/summary')
def api_weather_summary():
    """RF link directions ranked by rain fade, wind sensitivity and temperature."""
    try:
        start, end = _weather_window() if request.args.get('start') else (None, None)
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    hours = min(max(1, request.args.get('hours', 168, type=int)), 24 * 32)
    return jsonify(weather.summary(hours=hours, start=start, end=end))


@app.route('/api/weather/refresh', methods=['POST'])
def api_weather_refresh():
    """Fetch observations from NWS now (backfills when nothing is stored)."""
    if not config.WEATHER_ENABLED:
        return jsonify({'error': 'Weather is disabled (WEATHER_ENABLED=0)'}), 409
    result = weather.fetch()
    if result.get('error'):
        return jsonify(result), 502
    return jsonify({'success': True, **result})
# --- end Weather ---


@app.route('/api/reports/window/link/<source>/<target>')
def api_report_window_link(source, target):
    try:
        return jsonify(reports.link_series(
            source.lower(), target.lower(), request.args.get('start'),
            request.args.get('end'), request.args.get('sample_type', 'all')))
    except reports.ReportError as exc:
        return jsonify({'error': str(exc)}), 400


# ============ Diagnostic Reports ============

@app.route('/api/reports/flaps')
def api_report_flaps():
    """Flap-rate report: transitions per link with the dominant LQM block reason."""
    hours = request.args.get('hours', 24, type=int)
    node = request.args.get('node', type=str)
    min_transitions = request.args.get('min_transitions', 1, type=int)
    if node:
        node = node.lower()
    report = database.get_link_flap_report(
        hours=hours, node=node, min_transitions=min_transitions
    )
    return jsonify({'hours': hours, 'node': node, 'links': report})


@app.route('/api/reports/asymmetry')
def api_report_asymmetry():
    """Links whose two directions disagree on signal (asymmetry report)."""
    min_delta = request.args.get('min_delta', 3.0, type=float)
    return jsonify({'min_delta': min_delta, 'links': database.get_link_asymmetry_report(min_delta=min_delta)})


@app.route('/api/reports/mesh-health')
def api_report_mesh_health():
    """Network-wide health check: near-far, SNR/rate imbalance, loss, VoIP, etc.

    Scoped to nodes reachable from the scan seed without crossing a scan boundary.
    """
    hours = request.args.get('hours', 24, type=int)
    try:
        return jsonify(mesh_diagnostics.run_health_check(hours=hours, node_filter=request.args.get('scope', 'all'),
                                                         hide_quiet=request.args.get('quiet') != 'show'))
    except Exception as e:
        logger.exception("Mesh health check failed")
        return jsonify({'error': str(e)}), 500


# ============ Scan Boundaries ============

@app.route('/api/scan-boundaries')
def api_get_scan_boundaries():
    """Nodes that stop or exclude BFS discovery (keeps remote meshes out)."""
    return jsonify({'boundaries': database.get_scan_boundaries()})


@app.route('/api/scan-boundaries/<name>', methods=['POST'])
def api_set_scan_boundary(name):
    """Set a node's boundary mode: 'exclude', 'stop', or null/'' to clear."""
    data = request.get_json(silent=True) or {}
    mode = data.get('mode') or None
    try:
        result = database.set_scan_boundary(name, mode)
    except ValueError as e:
        return jsonify({'success': False, 'error': str(e)}), 400
    logger.info(f"Scan boundary for {name.lower()} set to {result}")
    return jsonify({
        'success': True,
        'node': name.lower(),
        'mode': result,
        'boundaries': database.get_scan_boundaries()
    })


# ============ Cleanup (stale and junk nodes) ============

@app.route('/api/cleanup/candidates')
def api_cleanup_candidates():
    """Junk, stale and known-unreachable nodes, grouped by reason."""
    stale_days = max(1, request.args.get('stale_days', cleanup.STALE_DAYS, type=int))
    hours = min(max(1, request.args.get('hours', cleanup.WINDOW_HOURS, type=int)), 24 * 31)
    return jsonify(cleanup.candidates(stale_days=stale_days, hours=hours))


def _cleanup_names():
    data = request.get_json(silent=True) or {}
    names = data.get('names')
    if not isinstance(names, list) or not names:
        return None, bool(data.get('force'))
    return names, bool(data.get('force'))


@app.route('/api/cleanup/exclude', methods=['POST'])
def api_cleanup_exclude():
    """Exclude nodes from scanning: {names: [...], force?}."""
    names, force = _cleanup_names()
    if names is None:
        return jsonify({'error': 'names must be a non-empty list'}), 400
    return jsonify({'success': True, **cleanup.exclude(names, force=force)})


@app.route('/api/cleanup/unexclude', methods=['POST'])
def api_cleanup_unexclude():
    """Remove the exclude scan boundary from nodes: {names: [...]}."""
    names, _ = _cleanup_names()
    if names is None:
        return jsonify({'error': 'names must be a non-empty list'}), 400
    return jsonify({'success': True, **cleanup.unexclude(names)})


@app.route('/api/cleanup/delete', methods=['POST'])
def api_cleanup_delete():
    """Delete node records and their history: {names: [...], force?}."""
    names, force = _cleanup_names()
    if names is None:
        return jsonify({'error': 'names must be a non-empty list'}), 400
    result = cleanup.delete(names, force=force)
    if result['deleted']:
        socketio.emit('network_update', database.get_network_graph_data())
    return jsonify({'success': True, **result})


@app.route('/api/reports/link-state/<source>/<target>')
def api_report_link_state(source, target):
    """Raw state-change log for a single directional link."""
    hours = request.args.get('hours', 24, type=int)
    log = database.get_link_state_log(source.lower(), target.lower(), hours=hours)
    return jsonify(log)


@app.route('/api/node/<name>/health')
def api_node_health(name):
    """Node health time series (uptime/load/memory) for charts and reports."""
    hours = request.args.get('hours', 24, type=int)
    return jsonify(database.get_node_health_history(name.lower(), hours=hours))


@app.route('/api/reports/incident/<name>')
def api_report_incident(name):
    """Problem report for a node: deterministic findings + optional AI summary."""
    hours = request.args.get('hours', 24, type=int)
    report = incident_report.build_report(name.lower(), hours=hours)
    return jsonify(report)


@app.route('/api/selftest/<name>', methods=['POST'])
def api_selftest(name):
    """Full self-test of a node and its links and neighbours (node_selftest.py):
    every non-disruptive live probe plus every stored-data check, each graded
    pass / marginal / fail with a fix. Admins test any node; a logged-in owner
    tests their own."""
    denied = auth.node_denied(name.lower())
    if denied:
        return denied
    result = node_selftest.run(name.lower(), neighbours=request.args.get('neighbours', '1') != '0')
    if result.get('error'):
        return jsonify(result), 429 if result.get('busy') else 404
    return jsonify(result)


@app.route('/api/selftest-catalog')
def api_selftest_catalog():
    return jsonify(node_selftest.catalog())


@app.route('/selftest')
def selftest_page():
    """Mesh-wide self-test grid, pending radio work and the test catalog."""
    return render_template('selftest.html')


@app.route('/api/selftest/<name>/latest')
def api_selftest_latest(name):
    res = selftest_history.latest(name.lower())
    return jsonify(res or {'node': name.lower(), 'none': True})


@app.route('/api/selftest/<name>/history')
def api_selftest_history(name):
    return jsonify(selftest_history.history(name.lower(), request.args.get('limit', 30, type=int)))


@app.route('/api/selftest/runs/<int:run_id>')
def api_selftest_run(run_id):
    run = selftest_history.get(run_id)
    if not run:
        return jsonify({'error': 'not found'}), 404
    return jsonify(run)


@app.route('/api/selftest-grid')
def api_selftest_grid():
    return jsonify(selftest_history.grid())


@app.route('/api/hop-loss/<name>', methods=['POST'])
def api_hop_loss(name):
    """Where along the path from the monitor are packets lost (hop_loss.py).
    Admins check any node; a logged-in owner checks their own."""
    denied = auth.node_denied(name.lower())
    if denied:
        return denied
    res = hop_loss.locate(name.lower())
    if res.get('error') and not res.get('hops'):
        return jsonify(res), 503 if 'hops' not in res and 'ip' not in res else 502
    return jsonify(res)


@app.route('/api/babel-routes/<name>')
def api_babel_routes(name):
    """Live Babel route costs into a node from the nodes around it (babel_routes.py)."""
    if not gateway.is_reachable():
        return jsonify({'error': gateway.unreachable_message()}), 503
    res = babel_routes.report(name.lower())
    return jsonify(res), (404 if res.get('error') else 200)


@app.route('/api/dtd-alarms')
def api_dtd_alarms():
    return jsonify(dtd_ping.alarms())


@app.route('/api/radio-plan')
def api_radio_plan():
    """Pending radio work items (radio_plan.py), checked against the nodes now."""
    radio_plan.seed()
    radio_plan.check()
    return jsonify({'items': radio_plan.items(), 'kinds': radio_plan.KINDS})


@app.route('/api/radio-plan', methods=['POST'])
def api_radio_plan_add():
    body = request.get_json(silent=True) or {}
    try:
        item_id = radio_plan.add(body.get('node'), body.get('kind'), body.get('target'), body.get('note'))
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    return jsonify({'id': item_id})


@app.route('/api/radio-plan/<int:item_id>', methods=['PATCH', 'DELETE'])
def api_radio_plan_item(item_id):
    if request.method == 'DELETE':
        return jsonify({'deleted': radio_plan.delete(item_id)})
    body = request.get_json(silent=True) or {}
    try:
        n = radio_plan.set_status(item_id, body.get('status'), by=str(auth.current_user() or 'user'))
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    return jsonify({'updated': n})


@app.route('/api/selftest-nightly', methods=['POST'])
def api_selftest_nightly():
    """Run the nightly infrastructure self-test now, in the background."""
    eventlet.spawn_n(selftest_history.nightly)
    return jsonify({'started': True})


@app.route('/api/troubleshoot/<name>', methods=['POST'])
def api_troubleshoot(name):
    """Actively troubleshoot a node: enumerate problems and run live probes."""
    hours = request.args.get('hours', 24, type=int)
    result = troubleshoot.troubleshoot_node(name.lower(), hours=hours)
    if result.get('error'):
        return jsonify(result), 404
    return jsonify({'success': True, 'result': result})


@app.route('/api/voip/endpoints')
def api_voip_endpoints():
    """List VOIP endpoints (phones/PBX) for the Call-Quality view."""
    return jsonify(voip.list_endpoints())


@app.route('/api/voip/ping-all', methods=['POST'])
def api_voip_ping_all():
    """Ping every VOIP endpoint device from the collector for a reachability sweep."""
    try:
        results = voip.ping_all_endpoints()
    except rf_stats.GatewayUnreachable:
        return gateway_error_response()
    response = {'results': results}
    if any(r.get('aborted') for r in results):
        response['error'] = gateway.unreachable_message()
        response['gateway_unreachable'] = True
    return jsonify(response)


def run_phone_pings_task():
    try:
        result = phones.run()
    except Exception as exc:
        logger.error("Phone pings error: %s", exc)
        return
    for event in result['events']:
        socketio.emit('new_event', event)
    if result.get('checked'):
        socketio.emit('phones_update', {'checked': result['checked']})


@app.route('/api/voip/phones', methods=['GET', 'POST'])
def api_voip_phones():
    """Phone connectivity list (GET ?hours=24) or add a phone (POST {ip, name?, extension?, node_name?, kind?, note?})."""
    if request.method == 'POST':
        try:
            phone_id = phones.save_phone(request.get_json(silent=True) or {})
        except ValueError as exc:
            return jsonify({'error': str(exc)}), 400
        return jsonify({'id': phone_id})
    return jsonify(phones.report(hours=max(1, min(request.args.get('hours', 24, type=int), 24 * 31))))


@app.route('/api/voip/phones/<int:phone_id>', methods=['PATCH', 'DELETE'])
def api_voip_phone(phone_id):
    try:
        if request.method == 'DELETE':
            if not phones.delete_phone(phone_id):
                raise KeyError(phone_id)
            return jsonify({'deleted': phone_id})
        phones.save_phone(request.get_json(silent=True) or {}, phone_id=phone_id)
    except KeyError:
        return jsonify({'error': 'no such phone'}), 404
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    return jsonify({'id': phone_id})


@app.route('/api/voip/phones/<int:phone_id>/ping', methods=['POST'])
def api_voip_phone_ping(phone_id):
    """Ping one phone now; the result is shown, not stored (503 when the starting node is unreachable)."""
    try:
        result = phones.ping_one(phone_id)
    except KeyError:
        return jsonify({'error': 'no such phone'}), 404
    if result.get('aborted'):
        return jsonify({'error': gateway.unreachable_message(), **result}), 503
    return jsonify(result)


@app.route('/api/voip/phones/import', methods=['POST'])
def api_voip_phones_import():
    """Phones from pasted PBX output (pjsip show contacts / sip show peers / ext,name,ip lines)."""
    return jsonify(phones.import_pbx((request.get_json(silent=True) or {}).get('text', '')))


@app.route('/api/voip/phones/run', methods=['POST'])
def api_voip_phones_run():
    """Refresh the list and ping every phone now (503 when the starting node is unreachable)."""
    result = phones.run()
    for event in result['events']:
        socketio.emit('new_event', event)
    if result.get('aborted') and result['aborted'] != 'disabled':
        return jsonify({'error': gateway.unreachable_message(), 'aborted': result['aborted']}), 503
    return jsonify(result)


# ---- Asterisk PBX status over SSH (pbx_status.py) ----

def run_pbx_status_task(names=None):
    try:
        result = pbx_status.run(names)
    except Exception as exc:
        logger.error("PBX status error: %s", exc)
        return {'results': [], 'events': [], 'aborted': str(exc)}
    for event in result['events']:
        socketio.emit('new_event', event)
    if result.get('results'):
        socketio.emit('pbx_update', {'checked': len(result['results'])})
    return result


@app.route('/api/voip/pbx')
def api_voip_pbx():
    """Configured PBXs with calls in progress and phone registrations."""
    return jsonify(pbx_status.status())


@app.route('/api/voip/pbx/hosts', methods=['POST'])
def api_voip_pbx_hosts():
    """Replace the PBX list: {pbxes: [{name, host, port?, user?}]}."""
    try:
        hosts = pbx_status.save_hosts((request.get_json(silent=True) or {}).get('pbxes') or [])
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    return jsonify({'pbxes': hosts})


@app.route('/api/voip/pbx/check', methods=['POST'])
def api_voip_pbx_check():
    """Check every PBX now (or {name}); 503 when the starting node is unreachable."""
    name = (request.get_json(silent=True) or {}).get('name')
    result = run_pbx_status_task([name] if name else None)
    if result.get('aborted') == 'no PBX configured':
        return jsonify({'error': 'Add a PBX first'}), 400
    if result.get('aborted'):
        return jsonify({'error': result['aborted']}), 503
    return jsonify(result)


@app.route('/api/voip/hosts')
def api_voip_hosts():
    """Mesh hosts not on the phone list yet (?q=), for adding one by hand."""
    return jsonify({'hosts': phones.hosts(request.args.get('q', ''))})


@app.route('/api/voip/call-quality/<source>/<target>', methods=['POST'])
def api_voip_call_quality(source, target):
    """Run live end-to-end VOIP diagnostics between two endpoints."""
    codec = request.args.get('codec')
    result = voip.run_call_quality(source.lower(), target.lower(), codec=codec)
    if result.get('gateway_unreachable'):
        return jsonify(result), 503
    if result.get('error'):
        return jsonify(result), 404
    return jsonify({'success': True, 'result': result})


@app.route('/api/voip/last/<source>/<target>')
def api_voip_last(source, target):
    """Return the cached last VOIP test for a pair+codec (instant repaint)."""
    codec = voip._resolve_codec(request.args.get('codec'))
    cached = database.get_voip_test(source.lower(), target.lower(), codec)
    return jsonify({'result': cached})


# ---- Streamed VoIP sessions (two-ended / one-ended) ----

@app.route('/api/voip/session/start', methods=['POST'])
def api_voip_session_start():
    """Start a streamed VoIP session (two-ended with agent, or one-ended)."""
    data = request.get_json(silent=True) or {}
    mode = (data.get('mode') or 'full').strip().lower()
    if mode not in ('full', 'one_ended'):
        return jsonify({'error': 'mode must be "full" or "one_ended"'}), 400
    remote_host = (data.get('remote_host') or '').strip()
    if not remote_host:
        return jsonify({'error': 'remote_host is required'}), 400
    source_label = (data.get('source') or 'collector').strip()
    target_label = (data.get('target') or remote_host).strip()
    agent_key = (data.get('agent_key') or '').strip()
    pps = data.get('pps', config.VOIP_STREAM_PPS)
    packet_bytes = data.get('packet_bytes', config.VOIP_STREAM_PACKET_BYTES)
    source_node_ip = (data.get('source_node_ip') or '').strip() or None

    if mode == 'full' and not agent_key:
        return jsonify({'error': 'agent_key is required for a two-ended session'}), 400

    session, err = voip_session.start_session(
        mode, source_label, target_label, remote_host,
        agent_key=agent_key, pps=pps, packet_bytes=packet_bytes,
        source_node_ip=source_node_ip)
    if err:
        return jsonify({'error': err}), 409
    return jsonify({'success': True, 'session': session.snapshot()})


@app.route('/api/voip/session/stop', methods=['POST'])
def api_voip_session_stop():
    sid = voip_session.stop_session()
    if sid is None:
        return jsonify({'error': 'no session running'}), 404
    return jsonify({'success': True, 'session_id': sid})


@app.route('/api/voip/session/status')
def api_voip_session_status():
    s = voip_session.current_session()
    if not s:
        return jsonify({'running': False})
    return jsonify(s.snapshot())


@app.route('/api/voip/session/event', methods=['POST'])
def api_voip_session_event():
    s = voip_session.current_session()
    if not s or s.done:
        return jsonify({'error': 'no session running'}), 404
    data = request.get_json(silent=True) or {}
    tag = (data.get('tag') or '').strip().upper()
    note = (data.get('note') or '').strip()
    if not tag:
        return jsonify({'error': 'tag required'}), 400
    s.mark_event(tag, note)
    return jsonify({'success': True})


@app.route('/api/voip/session/refresh-routes', methods=['POST'])
def api_voip_session_refresh_routes():
    s = voip_session.current_session()
    if not s or s.done:
        return jsonify({'error': 'no session running'}), 404
    s.force_route.set()
    return jsonify({'success': True})


@app.route('/api/voip/sessions')
def api_voip_sessions():
    return jsonify({'sessions': database.list_voip_sessions()})


@app.route('/api/voip/session/<int:session_id>')
def api_voip_session_detail(session_id):
    s = database.get_voip_session(session_id)
    if not s:
        return jsonify({'error': 'not found'}), 404
    return jsonify({'session': s,
                    'samples': database.get_voip_samples(session_id),
                    'events': database.get_voip_events(session_id),
                    'routes': database.get_voip_routes(session_id)})


@app.route('/api/ping/<node_name>', methods=['POST'])
def api_ping_node(node_name):
    """Simple ping to a node - used by node panel and RF stats"""
    # Normalize node name to lowercase
    node_name = node_name.lower()

    # Get node's IP
    node = database.get_node(node_name)
    if not node:
        return jsonify({'error': f'Node "{node_name}" not found'}), 404
    if not node.get('ip'):
        return jsonify({'error': f'Node "{node_name}" has no IP address'}), 404

    # Run single ping (count=1 for quick response)
    result = rf_stats.ping_node(node['ip'], count=1, timeout=2)
    if not rf_stats.ping_ok(result) and gateway.failure_is_ours():
        return gateway_error_response()

    if result:
        return jsonify({
            'success': result.get('loss', 100) < 100,
            'node': node_name,
            'ip': node['ip'],
            'time': result.get('avg'),
            'loss': result.get('loss', 100)
        })

    return jsonify({'error': 'Ping failed'}), 500


@app.route('/api/traceroute/<node_name>', methods=['POST'])
def api_traceroute_node(node_name):
    """Traceroute FROM the scanner (this host) TO a node - used by the node panel."""
    node_name = node_name.lower()
    node = database.get_node(node_name)
    if not node:
        return jsonify({'error': f'Node "{node_name}" not found'}), 404

    target = node.get('ip') or node_name
    result = rf_stats.traceroute_local(target)
    if result:
        result['node'] = node_name
        return jsonify({'success': True, 'result': result})
    if gateway.failure_is_ours():
        return gateway_error_response()
    return jsonify({'error': 'Traceroute failed or target unreachable'}), 500


@app.route('/api/rf-stats/issues')
def api_rf_issues():
    """Critical / warning / info counts per pair from each pair's latest check."""
    return jsonify(finding_times.link_summary())


@app.route('/api/rf-stats/recheck-all', methods=['POST'])
def api_rf_recheck_all():
    """RF links page "Check health" (overview): ping every RF link from the
    collector, then diagnose every current pair again. Needs the login."""
    steps = []
    if gateway.is_reachable():
        try:
            results = rf_stats.ping_all_rf_links()
            answered = sum(1 for r in (results or []) if r.get('reachable'))
            steps.append({'step': 'Ping all', 'ok': True, 'detail': f'{len(results or [])} link(s) pinged, {answered} answered'})
        except Exception as exc:
            steps.append({'step': 'Ping all', 'ok': False, 'detail': str(exc)})
    else:
        steps.append({'step': 'Starting node', 'ok': False, 'detail': 'not answering: no fresh pings'})
    n, failed = finding_times.diagnose_all_links()
    steps.append({'step': 'Diagnose', 'ok': not failed, 'detail': f'{n} pair(s) checked' + (f', {failed} failed' if failed else '')})
    return jsonify({'steps': steps, 'issues': finding_times.link_summary()})


@app.route('/api/rf-stats/recheck/<a>/<b>', methods=['POST'])
def api_rf_recheck(a, b):
    """Links page "Check health": scan both nodes now (fresh LQM, SNR,
    routes), ping both from the collector, then diagnose the pair again.
    {steps: [{step, ok, detail}], diagnosis}. A scan, so it needs the login."""
    a, b = a.lower(), b.lower()
    hours = max(1, min(24 * 31, request.args.get('hours', 24, type=int)))
    steps = []
    reachable = gateway.is_reachable()
    if not reachable:
        steps.append({'step': 'Starting node', 'ok': False,
                      'detail': 'not answering: no fresh data, diagnosed from what is stored'})
    scanned = False
    for name in (a, b):
        node = database.get_node(name)
        if not reachable:
            break
        if not node or not node.get('ip'):
            steps.append({'step': f'Scan {name}', 'ok': False, 'detail': 'not a polled node (no IP)'})
            continue
        try:
            result = scanner.run_targeted_scan(node['ip'], max_depth=0, target_name=name)
            ok = not result.get('aborted') and not result.get('error')
            scanned = scanned or ok
            steps.append({'step': f'Scan {name}', 'ok': ok,
                          'detail': 'read' if ok else (result.get('starting_node_error') or result.get('error') or 'failed')})
        except Exception as exc:
            steps.append({'step': f'Scan {name}', 'ok': False, 'detail': str(exc)})
        try:
            ping = rf_stats.ping_node(node['ip'])
            ok = rf_stats.ping_ok(ping)
            if ping:
                src = b if name == a else a
                database.update_link_history_ping(src, name, ping.get('min'), ping.get('avg'), ping.get('max'),
                                                  ping.get('loss'), jitter=ping.get('jitter'))
            steps.append({'step': f'Ping {name}', 'ok': ok,
                          'detail': (f"{ping.get('avg')} ms, {ping.get('loss')}% loss" if ping else 'no answer')})
        except Exception as exc:
            steps.append({'step': f'Ping {name}', 'ok': False, 'detail': str(exc)})
    if scanned:
        socketio.emit('scan_complete', {'result': {'recheck': [a, b]}, 'network': database.get_network_graph_data()})
    return jsonify({'steps': steps, 'diagnosis': link_diagnostics.diagnose_pair(a, b, hours=hours)})


@app.route('/api/rf-stats/test/<source>/<target>', methods=['POST'])
def api_trigger_rf_test(source, target):
    """Manually trigger a ping or iperf test for a specific link"""
    test_type = request.args.get('type', 'ping')

    # Normalize node names to lowercase (database stores them in lowercase)
    source = source.lower()
    target = target.lower()

    if not gateway.is_reachable():
        return gateway_error_response()

    # Try to get target node's IP from database
    target_node = database.get_node(target)
    target_ip = target_node.get('ip') if target_node else None

    if test_type == 'ping':
        result = None

        # If we have the target IP, ping directly
        if target_ip:
            result = rf_stats.ping_node(target_ip)
        else:
            # Target not in database - use AREDN node's built-in ping
            # This allows pinging nodes beyond our scan depth
            result = rf_stats.ping_via_aredn(target)

        if not rf_stats.ping_ok(result) and gateway.failure_is_ours():
            return gateway_error_response()
        if result:
            database.update_link_history_ping(
                source, target,
                result.get('min'), result.get('avg'),
                result.get('max'), result.get('loss'),
                jitter=result.get('jitter')
            )
            return jsonify({'success': True, 'result': result})
        return jsonify({'error': 'Ping failed - target may not be reachable'}), 500

    elif test_type == 'iperf':
        source_node = database.get_node(source)
        source_ip = source_node.get('ip') if source_node else None

        # iPerf requires source and target AREDN nodes. The source node is the
        # AREDN client; the target node is the temporary iperf3 server.
        if target_ip:
            result = rf_stats.run_iperf_test(
                target_ip,
                source_node_ip=source_ip,
                source_node_name=source,
                target_node_name=target
            )
        else:
            # Try using target hostname with .local.mesh suffix
            target_hostname = f"{target}.local.mesh"
            result = rf_stats.run_iperf_test(
                target_hostname,
                source_node_ip=source_ip,
                source_node_name=source,
                target_node_name=target
            )

        if result or not gateway.failure_is_ours():
            capacity.record(source, target, result, kind='manual')
        if result:
            database.update_link_history_throughput(
                source, target,
                result.get('tx_mbps'), result.get('rx_mbps')
            )
            return jsonify({'success': True, 'result': result})
        if gateway.failure_is_ours():
            return gateway_error_response()
        return jsonify({'error': 'iPerf test failed - target may not be reachable'}), 500

    elif test_type == 'traceroute':
        # Run the trace FROM the source node (arbitrary vantage point) toward the
        # target, using the source node's own traceroute CGI.
        source_node = database.get_node(source)
        source_ip = source_node.get('ip') if source_node else None
        result = rf_stats.traceroute_via_aredn(target, source_node_ip=source_ip)
        if result:
            return jsonify({'success': True, 'result': result})
        if gateway.failure_is_ours():
            return gateway_error_response()
        return jsonify({'error': 'Traceroute failed - source node unreachable or target invalid'}), 500

    return jsonify({'error': 'Invalid test type'}), 400


# ============ SocketIO Events ============

@socketio.on('connect')
def handle_connect():
    """Handle client connection"""
    logger.info("Client connected")

    # Send current state
    emit('status', {
        'is_scanning': scan_state['is_scanning'],
        'last_scan': scan_state['last_scan']
    })

    # Send current network data
    emit('network_update', database.get_network_graph_data())


@socketio.on('disconnect')
def handle_disconnect():
    """Handle client disconnection"""
    from flask import request as flask_request

    sid = flask_request.sid

    # Stop any active ping for this client
    if sid in active_ping_sessions:
        del active_ping_sessions[sid]

    logger.info(f"Client {sid} disconnected")


@socketio.on('request_scan')
def handle_request_scan():
    """Handle scan request from client. Socket.IO skips the HTTP login check,
    so a scan here needs the login too (the page uses POST /api/scan)."""
    if not auth.is_admin():
        emit('scan_acknowledged', {'message': 'Log in as an admin to start a scan', 'login_required': True})
        return
    if not scan_state['is_scanning']:
        socketio.start_background_task(scheduled_scan)
        emit('scan_acknowledged', {'message': 'Scan started'})
    else:
        emit('scan_acknowledged', {'message': 'Scan already in progress'})


@socketio.on('request_network')
def handle_request_network():
    """Handle request for current network data"""
    emit('network_update', database.get_network_graph_data())


@socketio.on('request_events')
def handle_request_events(data=None):
    """Handle request for event log"""
    limit = 100
    if data and 'limit' in data:
        limit = data['limit']
    events = database.get_events(limit=limit)
    emit('events_update', events)


@socketio.on('start_node_ping')
def handle_start_node_ping(data):
    """Start continuous ping to a node"""
    global ping_session_counter
    from flask import request as flask_request

    node_name = data.get('node')
    if not node_name:
        emit('ping_error', {'error': 'No node specified'})
        return

    # Get node's IP
    node = database.get_node(node_name.lower())
    if not node or not node.get('ip'):
        emit('ping_error', {'error': 'Node IP not found'})
        return

    ip = node['ip']
    sid = flask_request.sid

    # Generate unique session ID for this ping
    ping_session_counter += 1
    session_id = ping_session_counter

    # Store the new session (this automatically invalidates any previous session)
    active_ping_sessions[sid] = {'node': node_name, 'session_id': session_id}

    logger.info(f"Starting continuous ping to {node_name} ({ip}) for client {sid}, session {session_id}")
    emit('ping_started', {'node': node_name, 'ip': ip})

    # Start ping loop using socketio's background task
    def ping_loop():
        nonlocal session_id, node_name, ip, sid

        logger.debug(f"Ping loop started for session {session_id}")

        while True:
            # Check if this session is still active
            current_session = active_ping_sessions.get(sid)
            if not current_session or current_session.get('session_id') != session_id:
                logger.debug(f"Session {session_id} no longer active, exiting loop")
                break

            result = rf_stats.ping_node(ip, count=1, timeout=2)

            # Check again after ping (it may have taken a few seconds)
            current_session = active_ping_sessions.get(sid)
            if not current_session or current_session.get('session_id') != session_id:
                logger.debug(f"Session {session_id} cancelled during ping, exiting loop")
                break

            ping_data = {
                'node': node_name,
                'ip': ip,
                'success': result.get('loss', 100) < 100 if result else False,
                'time': result.get('avg') if result else None,
                'loss': result.get('loss') if result else 100
            }
            if not ping_data['success'] and gateway.failure_is_ours():
                ping_data['gateway_unreachable'] = True
                ping_data['error'] = gateway.unreachable_message()
            socketio.emit('ping_result', ping_data)

            # Wait 1 second between pings
            socketio.sleep(1)

        logger.info(f"Stopped ping to {node_name} ({ip}), session {session_id}")

    socketio.start_background_task(ping_loop)


@socketio.on('stop_node_ping')
def handle_stop_node_ping(data=None):
    """Stop continuous ping"""
    from flask import request as flask_request

    sid = flask_request.sid
    current_session = active_ping_sessions.get(sid)
    node_name = current_session.get('node') if current_session else None

    if sid in active_ping_sessions:
        del active_ping_sessions[sid]
        logger.info(f"Stopped ping for client {sid}")
        emit('ping_stopped', {'node': node_name})


# ============ Startup ============

def run_ping_round_task():
    """Background task for ping tests"""
    if config.RF_STATS_ENABLED:
        rf_stats.run_ping_round(socketio)


def process_iperf_queue_task():
    """Background task for iperf queue processing"""
    if config.RF_STATS_ENABLED:
        # Queue all RF links for testing periodically
        rf_stats.queue_all_rf_links_for_iperf()
        rf_stats.process_iperf_queue(socketio)


# ============ Notifications (#21) ============
# Secrets are masked in every response; see notify.py.

@app.route('/api/notifications/settings', methods=['GET'])
def api_notifications_settings():
    return jsonify({
        'config': notify.masked_config(),
        'status': notify.status(),
        'event_types': notify.EVENT_TYPES,
        'severities': list(notify.SEVERITY_RANK.keys()),
        'scopes': notify.SCOPES,
        'channels': notify.CHANNELS,
    })


@app.route('/api/notifications/settings', methods=['POST'])
def api_notifications_update_settings():
    try:
        cfg = notify.update_config(request.get_json(silent=True) or {})
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    return jsonify({'success': True, 'config': cfg, 'status': notify.status()})


@app.route('/api/notifications/rules', methods=['GET'])
def api_notifications_rules():
    return jsonify({'rules': notify.get_rules()})


@app.route('/api/notifications/rules', methods=['POST'])
def api_notifications_save_rule():
    try:
        rule = notify.save_rule(request.get_json(silent=True) or {})
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    except LookupError as exc:
        return jsonify({'error': str(exc)}), 404
    return jsonify({'success': True, 'rule': rule})


@app.route('/api/notifications/rules', methods=['DELETE'])
@app.route('/api/notifications/rules/<int:rule_id>', methods=['DELETE'])
def api_notifications_delete_rule(rule_id=None):
    rule_id = rule_id or request.args.get('id', type=int) or (request.get_json(silent=True) or {}).get('id')
    if not rule_id:
        return jsonify({'error': 'Rule id required'}), 400
    if not notify.delete_rule(rule_id):
        return jsonify({'error': 'Rule not found'}), 404
    return jsonify({'success': True})


@app.route('/api/notifications/test', methods=['POST'])
def api_notifications_test():
    channel = (request.get_json(silent=True) or {}).get('channel')
    if channel not in notify.CHANNELS:
        return jsonify({'error': 'Unknown channel'}), 400
    result = notify.send_test(channel)
    return jsonify(result), (200 if result.get('success') else 502)


@app.route('/api/notifications/log')
def api_notifications_log():
    return jsonify({'log': notify.get_log(request.args.get('limit', 100, type=int))})

# ============ End notifications ============


# ============ Round 7: incidents, suppressions, acks, audit, history, boards ============

def _author(data=None):
    return (data or {}).get('author') or auth.current_user() or None


def _hours_arg(default=24, cap=24 * 31):
    return max(1, min(cap, request.args.get('hours', default, type=int) or default))


@app.route('/api/incidents', methods=['GET'])
def api_incidents():
    return jsonify(incidents.list_incidents(request.args.get('status') or None,
                                            request.args.get('days', 30, type=int),
                                            request.args.get('limit', 200, type=int)))


@app.route('/api/incidents', methods=['POST'])
def api_incident_create():
    data = request.get_json(silent=True) or {}
    data.setdefault('owner', _author(data))
    try:
        return jsonify({'success': True, 'incident': incidents.create(data)})
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400


@app.route('/api/incidents/<int:iid>', methods=['GET'])
def api_incident_get(iid):
    inc = incidents.get(iid)
    return (jsonify(inc), 200) if inc else (jsonify({'error': 'Incident not found'}), 404)


@app.route('/api/incidents/<int:iid>', methods=['PATCH'])
def api_incident_update(iid):
    data = request.get_json(silent=True) or {}
    try:
        return jsonify({'success': True, 'incident': incidents.update(iid, data, _author(data))})
    except LookupError as exc:
        return jsonify({'error': str(exc)}), 404
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400


@app.route('/api/incidents/<int:iid>', methods=['DELETE'])
def api_incident_delete(iid):
    return jsonify({'success': bool(incidents.delete(iid))})


@app.route('/api/incidents/<int:iid>/notes', methods=['POST'])
def api_incident_note(iid):
    data = request.get_json(silent=True) or {}
    try:
        return jsonify({'success': True, 'incident': incidents.add_note(iid, data.get('text'), _author(data))})
    except LookupError as exc:
        return jsonify({'error': str(exc)}), 404
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400


@app.route('/api/incidents/<int:iid>/links', methods=['POST'])
def api_incident_link(iid):
    data = request.get_json(silent=True) or {}
    try:
        return jsonify({'success': True, 'incident': incidents.link_ref(
            iid, data.get('ref_type'), data.get('ref_id'), bool(data.get('remove')))})
    except LookupError as exc:
        return jsonify({'error': str(exc)}), 404
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400


@app.route('/api/suppressions', methods=['GET'])
def api_suppressions():
    return jsonify(suppressions.list_all(request.args.get('all') in ('1', 'true')))


@app.route('/api/suppressions', methods=['POST'])
def api_suppression_create():
    data = request.get_json(silent=True) or {}
    data.setdefault('author', _author(data))
    try:
        return jsonify({'success': True, 'suppression': suppressions.create(data)})
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400


@app.route('/api/suppressions/<int:sid>', methods=['PATCH'])
def api_suppression_update(sid):
    """{review_date, note?} = reviewed, keep until then; {end: true, note?} = stop suppressing."""
    data = request.get_json(silent=True) or {}
    try:
        if data.get('end'):
            item = suppressions.end(sid, data.get('note'))
        else:
            item = suppressions.review(sid, data.get('review_date'), data.get('note'))
        return jsonify({'success': True, 'suppression': item})
    except LookupError as exc:
        return jsonify({'error': str(exc)}), 404
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400


@app.route('/api/alerts')
def api_alerts():
    out = acks.list_alerts(_hours_arg(72), request.args.get('open') in ('1', 'true'))
    out['escalation'] = notify.masked_config().get('escalation')
    return jsonify(out)


@app.route('/api/alerts/ack/<token>', methods=['POST'])
def api_alert_ack_token(token):
    """Acknowledge from the link in a notification (the token is the credential)."""
    data = request.get_json(silent=True) or request.form or {}
    alert = acks.acknowledge(token=token, by=(data.get('by') or auth.current_user() or 'link')[:60],
                             note=(data.get('note') or '')[:300] or None)
    return (jsonify({'success': True, 'alert': alert}), 200) if alert else (jsonify({'error': 'Unknown alert'}), 404)


@app.route('/api/alerts/<int:ack_id>/ack', methods=['POST'])
def api_alert_ack(ack_id):
    data = request.get_json(silent=True) or {}
    alert = acks.acknowledge(ack_id=ack_id, by=_author(data) or 'operator', note=data.get('note'))
    return (jsonify({'success': True, 'alert': alert}), 200) if alert else (jsonify({'error': 'Unknown alert'}), 404)


@app.route('/push/<token>', methods=['GET', 'POST'])
def push_call(token):
    """A push monitor's check-in (#97): ?status=up|down&msg=&ping= (GET or POST,
    form or JSON). The token is the credential; nothing else is needed."""
    body = request.get_json(silent=True) if request.is_json else None
    args = {**request.args.to_dict(), **request.form.to_dict(), **(body if isinstance(body, dict) else {})}
    result, code = push_monitors.record(token, args.get('status'), args.get('msg'), args.get('ping'),
                                        client=request.remote_addr)
    for event in result.pop('events', []):
        socketio.emit('new_event', event)
    return jsonify(result), code


def _push_can_edit(m):
    if auth.is_admin():
        return True
    cs = auth.current_callsign()
    return bool(cs) and (m.get('owner') == cs or users.owns(cs, m.get('node_name') or ''))


def _push_denied(m=None, node=None):
    if auth.is_admin():
        return None
    cs = auth.current_callsign()
    if m is not None and _push_can_edit(m):
        return None
    if m is None and node and cs and users.owns(cs, node):
        return None
    return jsonify({'error': 'Only an admin, or the owner of the node it is attached to, can do that',
                    'admin_required': True}), 403


@app.route('/api/push-monitors')
def api_push_monitors():
    """Every push monitor with its state and last calls; the secret URL only for admins and owners."""
    return jsonify(push_monitors.report(can_see=_push_can_edit))


@app.route('/api/push-monitors', methods=['POST'])
def api_push_monitor_create():
    """{name, interval_minutes?, grace_minutes?, node_name?, owner? (admin), note?}. A node owner
    may add one attached to their own node."""
    body = request.get_json(silent=True) or {}
    node = (body.get('node_name') or '').strip().lower()
    denied = _push_denied(node=node)
    if denied:
        return denied
    if not auth.is_admin():
        body.pop('owner', None)
    m, error = push_monitors.create(body, by=auth.current_callsign())
    if error:
        return _json_error(error)
    return jsonify({'monitor': next(x for x in push_monitors.report(can_see=_push_can_edit)['monitors']
                                    if x['id'] == m['id'])}), 201


@app.route('/api/push-monitors/<int:mid>', methods=['PATCH', 'DELETE'])
def api_push_monitor_edit(mid):
    m = push_monitors.get(mid)
    if not m:
        return _json_error('not found', 404)
    denied = _push_denied(m)
    if denied:
        return denied
    if request.method == 'DELETE':
        return jsonify({'deleted': push_monitors.delete(mid)})
    body = request.get_json(silent=True) or {}
    if not auth.is_admin():
        body.pop('owner', None)
        node = (body.get('node_name') or '').strip().lower()
        if 'node_name' in body and not (node and users.owns(auth.current_callsign(), node)):
            return jsonify({'error': 'Attach it to one of your own nodes', 'admin_required': True}), 403
    _, error = push_monitors.update(mid, body)
    if error:
        return _json_error(error)
    return jsonify({'monitor': next(x for x in push_monitors.report(can_see=_push_can_edit)['monitors']
                                    if x['id'] == mid)})


def run_push_monitor_task():
    try:
        for event in push_monitors.check():
            socketio.emit('new_event', event)
    except Exception as exc:
        logger.error("Push monitor check error: %s", exc)


@app.route('/ack/<token>', methods=['GET', 'POST'])
def ack_page(token):
    alert = acks.by_token(token)
    if alert is None:
        abort(404)
    done = None
    if request.method == 'POST':
        done = acks.acknowledge(token=token, by=(request.form.get('by') or 'link')[:60],
                                note=(request.form.get('note') or '')[:300] or None)
        alert = done or alert
    return render_template('ack.html', alert=alert, token=token, done=bool(done))


@app.route('/api/audit')
def api_audit():
    return jsonify({'entries': audit.list_entries(request.args.get('limit', 200, type=int),
                                                  request.args.get('q') or None, request.args.get('since') or None)})


@app.route('/api/admin/rollup')
def api_rollup_status():
    return jsonify(rollup.status())


@app.route('/api/reports/degradation')
def api_degradation():
    days = max(3, min(90, request.args.get('days', config.DEGRADE_DAYS, type=int)))
    return jsonify(degradation.report(days))


@app.route('/api/weather/storm')
def api_storm():
    return jsonify(storm.assess())


@app.route('/api/reports/noise-sources')
def api_noise_sources():
    return jsonify(noise_source.report(_hours_arg(24)))


@app.route('/api/tunnels')
def api_tunnels():
    return jsonify(tunnels.report(_hours_arg(24)))


@app.route('/api/reports/tape')
def api_tape():
    return jsonify(tape.report(_hours_arg(24), request.args.get('scope', 'all'), request.args.get('link_type', 'all'),
                               request.args.get('search', ''), request.args.get('node') or None,
                               hide_quiet=request.args.get('quiet') == 'hide'))


@app.route('/api/reports/call-quality')
def api_call_quality():
    return jsonify(call_quality.report(_hours_arg(24), request.args.get('node') or None))


@app.route('/api/ssh/iface/<path:node_name>')
def api_ssh_iface(node_name):
    return jsonify(iface_traffic.report(node_name.strip().lower(), _hours_arg(24, 24 * 14)))


@app.route('/api/services/catalog')
def api_services_catalog():
    return jsonify(services_catalog.catalog(search=request.args.get('q', '')))


@app.route('/api/devices')
def api_devices():
    return jsonify(services_catalog.devices(request.args.get('node') or None, request.args.get('q', '')))


def _syslog_filters():
    a = request.args
    chips = [c for c in (a.get('chips') or '').split(',') if c]
    return dict(node=a.get('node') or None, max_severity=a.get('severity'), program=a.get('program') or None,
                chips=chips, q=a.get('q') or None, since=a.get('since') or None, until=a.get('until') or None,
                source=a.get('source') or None, collapse=a.get('collapse') in ('1', 'true'),
                limit=a.get('limit', 500, type=int))


@app.route('/api/syslog')
def api_syslog():
    return jsonify(syslog_rx.query(**_syslog_filters()))


@app.route('/api/syslog/rate')
def api_syslog_rate():
    return jsonify(syslog_rx.rate(_hours_arg(24), request.args.get('node') or None))


@app.route('/api/syslog/review')
def api_syslog_review():
    """Syslog review (TODO #163): serious, new, spiking and constant message types."""
    r = syslog_review.review(_hours_arg(24, 24 * 14), request.args.get('node') or None,
                             include_muted=request.args.get('muted') == '1')
    r['is_admin'] = auth.is_admin()
    return jsonify(r)


@app.route('/api/syslog/review/mute', methods=['POST', 'DELETE'])
def api_syslog_review_mute():
    """Mute (POST {hash, node?, reason?}) or un-mute (DELETE ?hash&node) a message type. Admins."""
    if not auth.is_admin():
        return jsonify({'error': 'admins only'}), 403
    if request.method == 'DELETE':
        h, node = request.args.get('hash', ''), request.args.get('node', '')
        if not h:
            return jsonify({'error': 'hash is required'}), 400
        return jsonify({'removed': syslog_review.unmute(h, node)})
    data = request.get_json(silent=True) or {}
    h = str(data.get('hash') or '')
    if not re.fullmatch(r'[0-9a-f]{16}', h):
        return jsonify({'error': 'hash is required'}), 400
    syslog_review.mute(h, data.get('node') or '', data.get('reason'), auth.current_user())
    return jsonify({'muted': True})


@app.route('/api/syslog/status')
def api_syslog_status():
    return jsonify(syslog_rx.status())


@app.route('/api/syslog/export.csv')
def api_syslog_csv():
    return Response(syslog_rx.csv_text(**_syslog_filters()), mimetype='text/csv',
                    headers={'Content-Disposition': 'attachment; filename=syslog.csv'})


@app.route('/api/syslog/pull/<name>', methods=['POST'])
def api_syslog_pull(name):
    """Read one node's log over SSH now (node page "Pull latest logs"; needs the login)."""
    result = ssh_collect.pull_logs(name)
    if result.get('ok'):
        return jsonify(result)
    status = {'no_key': 409, 'not_target': 409}.get(result.get('error_kind'), 502)
    return jsonify(result), status


@app.route('/api/syslog/import', methods=['POST'])
def api_syslog_import():
    """Import the SSH collector's logread snapshots of the last `hours` (default 48)."""
    data = request.get_json(silent=True) or {}
    return jsonify({'success': True, 'added': syslog_rx.import_snapshots(int(data.get('hours') or 48))})


@app.route('/api/boards/agencies', methods=['GET'])
def api_board_agencies():
    return jsonify(boards.agencies())


@app.route('/api/boards/agencies/config', methods=['GET', 'POST'])
def api_board_agencies_config():
    if request.method == 'POST':
        data = request.get_json(silent=True) or {}
        return jsonify({'success': True, 'agencies': boards.save_config(data.get('agencies'))})
    return jsonify({'agencies': boards.agencies_config()})


@app.route('/api/ticker')
def api_ticker():
    return jsonify(boards.ticker(request.args.get('limit', 20, type=int), _hours_arg(24)))


@app.route('/board/agencies')
def agencies_board_page():
    return render_template('agencies.html')


@app.route('/wall')
def wall_page():
    return render_template('wall.html')

# ============ End Round 7 ============


def _sync_services_catalog():
    services_catalog.sync()
    return []


def cleanup_history_task():
    """Background task for cleaning up old history"""
    rf_stats.cleanup_old_history()
    capacity.cleanup()
    phones.cleanup()
    for task in (audit.cleanup, acks.cleanup, syslog_rx.cleanup, dtd_ping.cleanup, selftest_history.cleanup):
        try:
            task()
        except Exception as exc:
            logger.warning('%s cleanup failed: %s', task.__module__, exc)


def start_scheduler():
    """Start the background scheduler"""
    # Network scans are scheduled one at a time and re-armed after each scan completes.
    if auto_scan_enabled():
        schedule_next_network_scan(delay_seconds=5)
    scheduler.add_job(scan_watchdog, 'interval', minutes=5, id='scan_watchdog', replace_existing=True)

    # RF Stats jobs (if enabled)
    if config.RF_STATS_ENABLED:
        # Ping round every PING_INTERVAL seconds
        scheduler.add_job(
            run_ping_round_task,
            'interval',
            seconds=config.PING_INTERVAL,
            id='rf_ping_scan',
            replace_existing=True
        )

        # Iperf queue processing every IPERF_INTERVAL seconds
        scheduler.add_job(
            process_iperf_queue_task,
            'interval',
            seconds=config.IPERF_INTERVAL,
            id='rf_iperf_processor',
            replace_existing=True
        )

        # History cleanup every hour
        scheduler.add_job(
            cleanup_history_task,
            'interval',
            hours=1,
            id='rf_history_cleanup',
            replace_existing=True
        )

    # Syslog review (syslog_review.py): count new log lines into message types.
    if config.SYSLOG_REVIEW_ENABLED:
        scheduler.add_job(
            syslog_review.run,
            'interval',
            minutes=config.SYSLOG_REVIEW_MINUTES,
            id='syslog_review',
            next_run_time=datetime.now() + timedelta(seconds=90),
            replace_existing=True,
            max_instances=1,
            coalesce=True
        )

    # NM5PB's CommDeck log collector -> Node Logs (syslog_rx.pull_commdeck).
    if config.COMMDECK_LOGS_MINUTES > 0:
        scheduler.add_job(
            syslog_rx.pull_commdeck,
            'interval',
            minutes=config.COMMDECK_LOGS_MINUTES,
            id='commdeck_logs',
            next_run_time=datetime.now() + timedelta(seconds=30),
            replace_existing=True,
            max_instances=1,
            coalesce=True
        )

        logger.info(f"RF Stats enabled: ping every {config.PING_INTERVAL}s, iperf every {config.IPERF_INTERVAL}s")

    if config.ROUTE_WATCH_ENABLED:
        scheduler.add_job(
            run_route_watch_task,
            'interval',
            minutes=config.ROUTE_WATCH_INTERVAL_MINUTES,
            id='route_watch',
            replace_existing=True,
            next_run_time=datetime.now() + timedelta(minutes=2)
        )
    # NWS weather observations (background; failures never touch scans)
    weather.install(scheduler)
    # Overnight iPerf on key links (capacity.py) and the weekly report.
    capacity.install(scheduler, run_iperf_schedule_task)
    weekly_report.install(scheduler, run_weekly_report_task)
    # Round 2: change verdicts, service checks, database backups, WiFi survey.
    change_verdict.install(scheduler)
    # Hourly: one-way signal steps = likely TX power changes (Changes tab).
    power_steps.install(scheduler)
    # Every DTD_PING_MINUTES: routers ping their cabled neighbours (dtd_ping.py).
    dtd_ping.install(scheduler)
    selftest_history.install(scheduler)
    # Hourly: a user (no password) for every new node callsign (users.py).
    scheduler.add_job(_sync_users, 'cron', minute=11, id='users_sync', replace_existing=True)
    service_check.install(scheduler, run_service_check_task)
    push_monitors.install(scheduler, run_push_monitor_task)
    db_care.install(scheduler)
    wifi_survey.install(scheduler)
    # Round 4: extra node details from Prometheus (alarms after each snapshot).
    prom_source.install(scheduler, run_prometheus_task)
    # Hourly: infrastructure links far below their potential.
    link_potential.install(scheduler)
    # Every 15 min: Mesh Health run so each finding keeps its start time (Status page).
    finding_times.install(scheduler)
    # Radio details over SSH from infrastructure nodes (once the key exists).
    ssh_collect.install(scheduler, run_ssh_collect_task)
    # Round 7: hourly scan-sample rollups, slow-degradation watch, storm forecast.
    rollup.install(scheduler)
    monthly.install(scheduler)   # long-term monthly rollups, kept forever (#83)
    degradation.install(scheduler)
    node_clock.install(scheduler, run_node_clock_task)
    storm.install(scheduler)
    if config.PBX_STATUS_ENABLED:
        scheduler.add_job(run_pbx_status_task, 'interval', minutes=config.PBX_INTERVAL_MINUTES, id='pbx_status',
                          replace_existing=True, next_run_time=datetime.now() + timedelta(minutes=1))

    scheduler.start()
    logger.info("Scheduler started")


# Ensure scheduler shuts down cleanly on exit
def shutdown_scheduler():
    """Safely shutdown the scheduler"""
    try:
        if scheduler.running:
            scheduler.shutdown(wait=False)
            logger.info("Scheduler shut down cleanly")
    except Exception as e:
        logger.warning(f"Error shutting down scheduler: {e}")

atexit.register(shutdown_scheduler)

# Seconds to let an SSH session in progress finish on SIGTERM (docker stop),
# so nodes log a normal disconnect, not a connection cut mid-handshake. Kept
# under the container's 30 s stop grace period.
SHUTDOWN_SSH_WAIT_SECONDS = 25


def handle_sigterm(signum, frame):
    """docker stop / systemctl stop: no new SSH sessions, let the open one
    finish, then exit the way Ctrl+C does (KeyboardInterrupt stops the server
    and runs the atexit handlers)."""
    logger.info("SIGTERM received: finishing the SSH session in progress, then exiting")
    ssh_collect.stop()

    def finish():
        deadline = time.monotonic() + SHUTDOWN_SSH_WAIT_SECONDS
        while ssh_collect.busy() and time.monotonic() < deadline:
            socketio.sleep(0.5)
        shutdown_scheduler()
        # A process started in the background by a shell inherits SIGINT as
        # ignored; restore Python's handler so the SIGINT below stops the server.
        signal.signal(signal.SIGINT, signal.default_int_handler)
        os.kill(os.getpid(), signal.SIGINT)
    socketio.start_background_task(finish)


if __name__ == '__main__':
    logger.info("Starting AREDN Network Monitor")
    signal.signal(signal.SIGTERM, handle_sigterm)

    # Stored times follow the official zone: convert them once when it changed.
    try:
        official_time.convert_history()
    except Exception as exc:
        logger.error("Official time: converting stored times failed: %s", exc)
    # Initialize database
    database.init_db()
    official_time.record_stored_zone()

    # Only start scheduler in the main process (not the reloader)
    # When debug=True, Flask uses a reloader that spawns a child process
    # WERKZEUG_RUN_MAIN is set to 'true' in the child process
    if not config.DEBUG or os.environ.get('WERKZEUG_RUN_MAIN') == 'true':
        # Start scheduler
        start_scheduler()

        # Notifications: listen to logged events (sends only when enabled)
        notify.install(socketio.start_background_task)
        # Alerts to node owners and the infrastructure team (user_alerts.py).
        user_alerts.install(socketio.start_background_task)
        _sync_users()
        # Automatic incidents from starting-node events; syslog receiver (only when SYSLOG_ENABLED).
        incidents.install()
        syslog_rx.install(socketio.start_background_task)

        if auto_scan_enabled():
            logger.info("Initial scan scheduled to run in 5 seconds...")

    # Start server
    logger.info(f"Starting server on {config.HOST}:{config.PORT}")
    socketio.run(
        app,
        host=config.HOST,
        port=config.PORT,
        debug=config.DEBUG,
        use_reloader=config.DEBUG
    )
