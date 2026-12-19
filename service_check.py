"""
Service checks (Diagnostics tab "Service Checks"): probe the services nodes
advertise (web pages, PBX/phones, cameras, Winlink, chat) and alert when one
stops answering while its node is still up.

The job ticks every minute (gated by gateway.py: skipped when the starting
node is unreachable) and probes each advertised service whose interval has
passed: its own interval (`service_check_settings`, default
SERVICE_CHECK_INTERVAL_MINUTES), or its retry interval while it is failing
(default SERVICE_CHECK_RETRY_MINUTES), so an outage is confirmed sooner:
  http(s)://host:port/path   GET without following redirects; any answer
                              below 400 (or 401/403: up, needs a login) is up.
                              Per service (TODO #95): expected status codes
                              ("200", "200,301", "2xx", "200-299"), a keyword
                              that must be on the page (or must not be; case
                              ignored, first 1 MB read), follow redirects;
  sip/telnet/winlink/...      TCP connect to host:port;
  /a/redirect?... links       point outside the mesh: not probed (external);
  no link / udp (ntp)         not probed.
Mesh hostnames without a dot get `.local.mesh`; when the name doesn't
resolve, the service's advertised IP is tried.

A service alarm needs its `fails` setting (default SERVICE_CHECK_FAILS) failed checks in a row while its
node answered the scanner (is_active, seen within two poll intervals); a node
that is down is the scanner's alarm, not a service's. Events on transitions:
`service_down` (warning), `service_restored` (info); covered maintenance
windows suppress them via notifications as usual.
SQLite `service_checks` keeps per service the current state and counters.

An admin can mute one service on one node (`service_mutes`, node page):
  silence  still probed and shown, but raises no alarm or event until it
           ends (1 h .. 1 month, or until enabled again: until NULL); an
           alarm already up is cleared quietly. A service still failing when
           the silence ends alarms on its next failed check.
  ignore   not probed at all and left out of the counts, until enabled again.
Expired silences are dropped on the next run.
Hand-entered services (`manual_services`, Service Checks "Add a service",
admins): a link the node does not advertise, such as a PBX web page on a
host behind a node that is not ours. Checked, alarmed and reported exactly
like advertised ones (the alarm still needs their node up); never dropped as
unadvertised; Remove deletes them.
A device (a host on a node's LAN, Services & Devices page) is muted the same
way under service_name `device:<ip>`; phones.py honours it for the phone at
that IP (silence: no phone alarm; ignore: not pinged).
"""

import logging
import re
import socket
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from urllib.parse import urlsplit

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

import config
import database
import gateway

logger = logging.getLogger(__name__)
TS_FMT = '%Y-%m-%d %H:%M:%S'
TCP_PORTS = {'sip': 5060, 'telnet': 23, 'winlink': 8772, 'ssh': 22, 'rtsp': 554, 'vnc': 5900}
UDP_SCHEMES = ('ntp', 'udp', 'tftp')
TIMEOUT = 8

_tables_ready = False


def ensure_tables():
    global _tables_ready
    if _tables_ready:
        return
    with database.get_connection() as conn:
        conn.execute('''
            CREATE TABLE IF NOT EXISTS service_checks (
                node_name TEXT NOT NULL,
                service_name TEXT NOT NULL,
                link TEXT,
                kind TEXT,
                ok INTEGER,
                fail_count INTEGER NOT NULL DEFAULT 0,
                alarm INTEGER NOT NULL DEFAULT 0,
                since DATETIME,
                last_check DATETIME,
                last_ok DATETIME,
                last_error TEXT,
                last_ms INTEGER,
                checks INTEGER NOT NULL DEFAULT 0,
                oks INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (node_name, service_name)
            )
        ''')
        # Per-day tallies for weekly availability (service_checks only keeps running totals).
        # A check counts only while the node is up: a node outage is the scanner's, not the service's.
        conn.execute('''
            CREATE TABLE IF NOT EXISTS service_check_daily (
                day TEXT NOT NULL,
                node_name TEXT NOT NULL,
                service_name TEXT NOT NULL,
                checks INTEGER NOT NULL DEFAULT 0,
                oks INTEGER NOT NULL DEFAULT 0,
                ms_total INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (day, node_name, service_name)
            )
        ''')
        # Every probe (TODO #94): heartbeat bars, response-time charts, 24 h / 30 d uptime.
        conn.execute('''
            CREATE TABLE IF NOT EXISTS service_probes (
                ts DATETIME NOT NULL,
                node_name TEXT NOT NULL,
                service_name TEXT NOT NULL,
                ok INTEGER NOT NULL,
                ms INTEGER,
                error TEXT,
                node_up INTEGER NOT NULL DEFAULT 1
            )
        ''')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_service_probes_svc ON service_probes (node_name, service_name, ts)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_service_probes_ts ON service_probes (ts)')
        conn.execute('''
            CREATE TABLE IF NOT EXISTS service_mutes (
                node_name TEXT NOT NULL,
                service_name TEXT NOT NULL,
                mode TEXT NOT NULL CHECK (mode IN ('silence', 'ignore')),
                until DATETIME,
                set_at DATETIME NOT NULL,
                PRIMARY KEY (node_name, service_name)
            )
        ''')
        # Per-service check settings (TODO #95, #96); NULL = the default.
        conn.execute('''
            CREATE TABLE IF NOT EXISTS service_check_settings (
                node_name TEXT NOT NULL,
                service_name TEXT NOT NULL,
                interval_minutes INTEGER,
                retry_minutes INTEGER,
                fails INTEGER,
                expect_status TEXT,
                keyword TEXT,
                keyword_absent INTEGER NOT NULL DEFAULT 0,
                follow_redirects INTEGER NOT NULL DEFAULT 0,
                updated_at DATETIME,
                updated_by TEXT,
                PRIMARY KEY (node_name, service_name)
            )
        ''')
        conn.execute('''
            CREATE TABLE IF NOT EXISTS manual_services (
                node_name TEXT NOT NULL,
                name TEXT NOT NULL,
                link TEXT NOT NULL,
                ip TEXT,
                note TEXT,
                added_at DATETIME,
                added_by TEXT,
                PRIMARY KEY (node_name, name)
            )
        ''')
    _tables_ready = True


MANUAL_NAME_MAX = 80


def _services(conn):
    """Advertised services plus the hand-entered ones (`manual: True`); an
    advertised service wins when both have the same node and name."""
    rows = [dict(r, manual=False) for r in conn.execute('SELECT node_name, name, protocol, link, ip FROM services')]
    have = {(r['node_name'], r['name']) for r in rows}
    rows += [dict(r, protocol=None, manual=True) for r in conn.execute(
        'SELECT node_name, name, link, ip FROM manual_services ORDER BY node_name, name')
        if (r['node_name'], r['name']) not in have]
    return rows


def manual_list():
    ensure_tables()
    with database.get_connection() as conn:
        return [dict(r) for r in conn.execute('SELECT * FROM manual_services ORDER BY node_name, name')]


def add_manual(node, name, link, ip=None, note=None, by=None, now=None):
    """Add or replace one hand-entered service. `node` is the node whose
    LAN (or own address) the service is on: its alarm waits for that node to
    answer. Returns (row, error)."""
    ensure_tables()
    node, name, link = (node or '').strip(), (name or '').strip(), (link or '').strip()
    ip = (ip or '').strip() or None
    if not node or not name or not link:
        return None, 'node, name and link are required'
    if len(name) > MANUAL_NAME_MAX:
        return None, f'name is longer than {MANUAL_NAME_MAX} characters'
    t = target({'link': link})
    if t['kind'] not in ('http', 'tcp'):
        return None, f"that link can't be checked: {t.get('reason') or t['kind']}"
    with database.get_connection() as conn:
        found = conn.execute('SELECT name FROM nodes WHERE lower(name) = lower(?)', (node,)).fetchone()
        if not found:
            return None, f'no node named {node}'
        row = {'node_name': found[0], 'name': name, 'link': link, 'ip': ip, 'note': (note or '').strip() or None,
               'added_at': (now or datetime.now()).strftime(TS_FMT), 'added_by': by}
        conn.execute('''INSERT OR REPLACE INTO manual_services (node_name, name, link, ip, note, added_at, added_by)
                        VALUES (:node_name, :name, :link, :ip, :note, :added_at, :added_by)''', row)
        # a changed link starts its check history over
        conn.execute('DELETE FROM service_checks WHERE node_name = ? AND service_name = ? AND link IS NOT ?',
                     (row['node_name'], name, link))
    return row, None


MUTE_MODES = ('silence', 'ignore')
DAILY_KEEP_DAYS = 400
SILENCE_HOURS = (1, 6, 24, 168, 720)     # 1 h, 6 h, 1 d, 1 w, 1 month; None = until enabled again


def mutes(conn, now=None):
    """{(node, service): {'mode', 'until', 'set_at'}} for mutes still in force."""
    now_s = (now or datetime.now()).strftime(TS_FMT)
    return {(r['node_name'], r['service_name']): {'mode': r['mode'], 'until': r['until'], 'set_at': r['set_at']}
            for r in conn.execute('''SELECT * FROM service_mutes
                                     WHERE until IS NULL OR until > ?''', (now_s,))}


DEVICE_PREFIX = 'device:'


def device_mutes(conn, now=None):
    """{ip: mute} for muted devices (any node)."""
    return {k[1][len(DEVICE_PREFIX):]: m for k, m in mutes(conn, now).items() if k[1].startswith(DEVICE_PREFIX)}


def mute_counts(muted):
    """{'silenced': n, 'ignored': n} over services and devices."""
    vals = list(muted.values())
    return {'silenced': sum(1 for m in vals if m['mode'] == 'silence'),
            'ignored': sum(1 for m in vals if m['mode'] == 'ignore')}


def set_mute(node, service, mode, hours=None, now=None):
    """Silence (for `hours`, or until enabled again when None) or ignore one
    service on one node. Returns (mute, error)."""
    ensure_tables()
    node, service = (node or '').strip(), (service or '').strip()
    if not node or not service:
        return None, 'node and service are required'
    if mode not in MUTE_MODES:
        return None, f"mode must be one of {', '.join(MUTE_MODES)}"
    if mode == 'ignore':
        hours = None
    if hours is not None:
        try:
            hours = int(hours)
        except (TypeError, ValueError):
            return None, 'hours must be a number'
        if hours not in SILENCE_HOURS:
            return None, f"hours must be one of {', '.join(map(str, SILENCE_HOURS))} (or none: until enabled)"
    now = now or datetime.now()
    until = (now + timedelta(hours=hours)).strftime(TS_FMT) if hours else None
    with database.get_connection() as conn:
        conn.execute('''INSERT OR REPLACE INTO service_mutes (node_name, service_name, mode, until, set_at)
                        VALUES (?, ?, ?, ?, ?)''', (node, service, mode, until, now.strftime(TS_FMT)))
        # A muted service has no alarm; a silence that ends alarms afresh.
        conn.execute('''UPDATE service_checks SET alarm = 0, since = NULL
                        WHERE node_name = ? AND service_name = ?''', (node, service))
        if service.startswith(DEVICE_PREFIX):
            try:
                conn.execute('UPDATE phones SET alarm = 0, since = NULL WHERE ip = ?', (service[len(DEVICE_PREFIX):],))
            except Exception:
                pass    # no phones table yet
    return {'node_name': node, 'service_name': service, 'mode': mode, 'until': until}, None


def clear_mute(node, service):
    """Enable alerts (and checks) again. Returns True when a mute was removed."""
    ensure_tables()
    with database.get_connection() as conn:
        cur = conn.execute('DELETE FROM service_mutes WHERE node_name = ? AND service_name = ?', (node, service))
        if cur.rowcount:
            # An ignored service starts counting afresh.
            conn.execute('''UPDATE service_checks SET fail_count = 0
                            WHERE node_name = ? AND service_name = ? AND alarm = 0''', (node, service))
    return bool(cur.rowcount)


SETTING_FIELDS = ('interval_minutes', 'retry_minutes', 'fails', 'expect_status', 'keyword', 'keyword_absent',
                  'follow_redirects')
MAX_INTERVAL = 1440
MAX_FAILS = 10
KEYWORD_MAX = 200
BODY_MAX = 1024 * 1024        # bytes of a page read for a keyword
DUE_SLACK_S = 30              # a check due within this many seconds runs now (the job ticks every minute)


def defaults():
    return {'interval_minutes': int(config.SERVICE_CHECK_INTERVAL_MINUTES),
            'retry_minutes': min(int(config.SERVICE_CHECK_RETRY_MINUTES), int(config.SERVICE_CHECK_INTERVAL_MINUTES)),
            'fails': int(config.SERVICE_CHECK_FAILS), 'expect_status': None, 'keyword': None,
            'keyword_absent': False, 'follow_redirects': False}


def all_settings(conn):
    """{(node, service): stored row} (only services with settings)."""
    return {(r['node_name'], r['service_name']): dict(r) for r in conn.execute('SELECT * FROM service_check_settings')}


def effective(stored):
    """Defaults overlaid with one service's stored settings (None = default)."""
    out = defaults()
    for k in SETTING_FIELDS:
        v = (stored or {}).get(k)
        if v is not None and v != '':
            out[k] = bool(v) if k in ('keyword_absent', 'follow_redirects') else v
    if (stored or {}).get('retry_minutes') is None:
        out['retry_minutes'] = min(out['retry_minutes'], out['interval_minutes'])
    out['custom'] = any((stored or {}).get(k) not in (None, '', 0) for k in SETTING_FIELDS)
    return out


def parse_status(text):
    """'200', '200,301', '2xx', '200-299' -> list of (low, high), or raises ValueError."""
    out = []
    for part in str(text or '').replace(' ', '').split(','):
        if not part:
            continue
        m = re.fullmatch(r'([1-5])xx', part, re.I)
        if m:
            out.append((int(m.group(1)) * 100, int(m.group(1)) * 100 + 99))
            continue
        m = re.fullmatch(r'(\d{3})(?:-(\d{3}))?', part)
        if not m:
            raise ValueError(f'"{part}" is not a status code (use e.g. 200, 200,301, 2xx or 200-299)')
        lo, hi = int(m.group(1)), int(m.group(2) or m.group(1))
        if not (100 <= lo <= hi <= 599):
            raise ValueError(f'"{part}" is not a status code range between 100 and 599')
        out.append((lo, hi))
    return out


def status_ok(code, expect):
    """Default (no expectation): below 400, or 401/403 (up, needs a login)."""
    if not expect:
        return code < 400 or code in (401, 403)
    return any(lo <= code <= hi for lo, hi in parse_status(expect))


def set_settings(node, service, values, by=None, now=None):
    """Store one service's settings ({field: value or None for the default}).
    Returns (effective settings, error)."""
    ensure_tables()
    node, service = (node or '').strip(), (service or '').strip()
    if not node or not service:
        return None, 'node and service are required'
    row = {}
    for k in ('interval_minutes', 'retry_minutes', 'fails'):
        v = values.get(k)
        if v in (None, ''):
            row[k] = None
            continue
        try:
            v = int(v)
        except (TypeError, ValueError):
            return None, f'{k.replace("_", " ")} must be a whole number'
        hi = MAX_FAILS if k == 'fails' else MAX_INTERVAL
        if not 1 <= v <= hi:
            return None, f'{k.replace("_", " ")} must be 1 to {hi}'
        row[k] = v
    interval = row['interval_minutes'] or int(config.SERVICE_CHECK_INTERVAL_MINUTES)
    if row['retry_minutes'] and row['retry_minutes'] > interval:
        return None, f'retry interval must not be longer than the check interval ({interval} min)'
    expect = (values.get('expect_status') or '').strip() or None
    if expect:
        try:
            parse_status(expect)
        except ValueError as exc:
            return None, str(exc)
    row['expect_status'] = expect
    kw = (values.get('keyword') or '').strip() or None
    if kw and len(kw) > KEYWORD_MAX:
        return None, f'keyword is longer than {KEYWORD_MAX} characters'
    row['keyword'] = kw
    row['keyword_absent'] = 1 if kw and values.get('keyword_absent') else 0
    row['follow_redirects'] = 1 if values.get('follow_redirects') else 0
    with database.get_connection() as conn:
        if not any(row[k] for k in SETTING_FIELDS):
            conn.execute('DELETE FROM service_check_settings WHERE node_name = ? AND service_name = ?', (node, service))
        else:
            conn.execute('''INSERT OR REPLACE INTO service_check_settings (node_name, service_name, interval_minutes,
                                retry_minutes, fails, expect_status, keyword, keyword_absent, follow_redirects,
                                updated_at, updated_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                         (node, service, row['interval_minutes'], row['retry_minutes'], row['fails'],
                          row['expect_status'], row['keyword'], row['keyword_absent'], row['follow_redirects'],
                          (now or datetime.now()).strftime(TS_FMT), by))
        # New rules: count afresh.
        conn.execute('''UPDATE service_checks SET fail_count = 0 WHERE node_name = ? AND service_name = ?
                        AND alarm = 0''', (node, service))
    return effective(row), None


def get_settings(node, service):
    ensure_tables()
    with database.get_connection() as conn:
        r = conn.execute('SELECT * FROM service_check_settings WHERE node_name = ? AND service_name = ?',
                         (node, service)).fetchone()
    return {'settings': effective(dict(r) if r else None), 'stored': dict(r) if r else None, 'defaults': defaults()}


def due(state, eff, now):
    """True when a service should be probed now: never checked, or its interval
    (the retry interval while failing) has passed."""
    last = (state or {}).get('last_check')
    if not last:
        return True
    try:
        age = (now - datetime.strptime(last[:19], TS_FMT)).total_seconds()
    except ValueError:
        return True
    failing = (state.get('fail_count') or 0) > 0 or state.get('alarm')
    minutes = eff['retry_minutes'] if failing else eff['interval_minutes']
    return age >= minutes * 60 - DUE_SLACK_S


def _host(host):
    if not host:
        return host
    if re.match(r'^\d+\.\d+\.\d+\.\d+$', host) or '.' in host:
        return host
    return f'{host}.local.mesh'


def target(service):
    """How to probe one service: {kind, host, port, url} or {kind, reason}."""
    link = (service.get('link') or '').strip()
    if not link:
        return {'kind': 'none', 'reason': 'no link advertised'}
    if '/a/redirect?' in link or '/cgi-bin/redirect' in link:
        return {'kind': 'external', 'reason': 'points outside the mesh'}
    parts = urlsplit(link if '://' in link else 'tcp://' + link)
    scheme = (parts.scheme or '').lower()
    if scheme in UDP_SCHEMES:
        return {'kind': 'none', 'reason': f'{scheme} (UDP) is not probed'}
    try:
        port = parts.port
    except ValueError:
        port = None
    host = parts.hostname
    if not host:
        return {'kind': 'none', 'reason': 'no host in the link'}
    if scheme in ('http', 'https'):
        return {'kind': 'http', 'host': host, 'port': port or (443 if scheme == 'https' else 80),
                'url': f"{scheme}://{_host(host)}:{port or (443 if scheme == 'https' else 80)}"
                       f"{parts.path or '/'}" + (f'?{parts.query}' if parts.query else '')}
    port = port or TCP_PORTS.get(scheme)
    if not port:
        return {'kind': 'none', 'reason': f'no port for {scheme or "this link"}'}
    return {'kind': 'tcp', 'host': host, 'port': port}


def _body_text(r):
    data = b''
    for chunk in r.iter_content(16384):
        data += chunk
        if len(data) >= BODY_MAX:
            break
    return data[:BODY_MAX].decode(r.encoding or 'utf-8', errors='replace')


def judge_http(code, text, eff):
    """(ok, error) for an HTTP answer under one service's settings (pure)."""
    expect = eff.get('expect_status')
    if not status_ok(code, expect):
        return False, f'HTTP {code}' + (f' (expected {expect})' if expect else '')
    kw = eff.get('keyword')
    if kw:
        found = kw.lower() in (text or '').lower()
        if eff.get('keyword_absent') and found:
            return False, f'page contains "{kw}"'
        if not eff.get('keyword_absent') and not found:
            return False, f'"{kw}" not on the page'
    return True, None


def probe(service, eff=None):
    """(ok, error, ms, kind) for one service; never raises. `eff`: its
    settings (expected status, keyword, follow redirects)."""
    eff = eff or defaults()
    t = target(service)
    if t['kind'] in ('none', 'external'):
        return None, t['reason'], None, t['kind']
    started = datetime.now()
    hosts = [_host(t['host'])]
    if service.get('ip'):
        hosts.append(service['ip'])
    last_error = None
    for h in hosts:
        try:
            if t['kind'] == 'http':
                url = t['url'].replace(_host(t['host']), h, 1)
                # verify=False: mesh servers use self-signed certificates; this
                # check asks whether the service answers, not who signed it.
                r = requests.get(url, timeout=TIMEOUT, allow_redirects=bool(eff.get('follow_redirects')), stream=True,
                                 headers={'User-Agent': 'aredn-monitor service check'}, verify=False)
                try:
                    text = _body_text(r) if eff.get('keyword') else ''
                finally:
                    r.close()
                ms = int((datetime.now() - started).total_seconds() * 1000)
                ok, err = judge_http(r.status_code, text, eff)
                return ok, err, ms, 'http'
            with socket.create_connection((h, t['port']), timeout=TIMEOUT):
                pass
            return True, None, int((datetime.now() - started).total_seconds() * 1000), 'tcp'
        except requests.exceptions.ConnectTimeout:
            last_error = 'connect timeout'
        except requests.exceptions.ReadTimeout:
            last_error = 'no answer (read timeout)'
        except (requests.exceptions.ConnectionError, OSError) as exc:
            text = str(exc).lower()
            if 'getaddrinfo' in text or 'name resolution' in text or 'not known' in text or '11001' in text:
                last_error = 'name does not resolve'
                continue  # try the advertised IP
            last_error = ('refused' if 'refused' in text or '10061' in text else
                          'timeout' if 'timed out' in text or '10060' in text else 'connection error')
        except requests.exceptions.RequestException as exc:
            last_error = type(exc).__name__
        break
    return False, last_error, None, t['kind']


def _node_up(node, now):
    seen = node.get('last_seen')
    if not node.get('is_active') or not seen:
        return False
    try:
        age = (now - datetime.strptime(seen[:19], TS_FMT)).total_seconds()
    except ValueError:
        return False
    return age <= max(2 * int(config.POLL_INTERVAL or 180), 600)


def run(now=None, force=False):
    """Probe every service that is due (all with force). Returns {'events': [...], 'aborted': reason}."""
    ensure_tables()
    now = now or datetime.now()
    with database.get_connection() as conn:
        services = _services(conn)
        nodes = {r['name']: dict(r) for r in conn.execute('SELECT name, is_active, last_seen FROM nodes')}
        states = {(r['node_name'], r['service_name']): dict(r) for r in conn.execute('SELECT * FROM service_checks')}
        conn.execute('DELETE FROM service_mutes WHERE until IS NOT NULL AND until <= ?', (now.strftime(TS_FMT),))
        muted = mutes(conn, now)
        stored = all_settings(conn)
    advertised = {}
    for s in services:
        advertised.setdefault((s['node_name'], s['name']), s)
    # Ignored services are not probed; their rows stay as they were.
    eff = {k: effective(stored.get(k)) for k in advertised}
    seen = {k: s for k, s in advertised.items() if (muted.get(k) or {}).get('mode') != 'ignore'
            and (force or due(states.get(k), eff[k], now))}
    gone = _drop_unadvertised(states, advertised, muted, now)
    if not seen:
        return {'events': gone, 'aborted': None, 'checked': 0}
    # Asked only when something is due (the job ticks every minute).
    if not gateway.is_reachable():
        return {'events': [], 'aborted': 'starting node unreachable'}
    with ThreadPoolExecutor(max_workers=12) as pool:
        results = dict(zip(seen, pool.map(lambda k: probe(seen[k], eff[k]), seen)))
    now_s = now.strftime(TS_FMT)
    day = now.strftime('%Y-%m-%d')
    events = []
    rows = []
    daily = []
    probes = []
    for key, s in seen.items():
        ok, error, ms, kind = results[key]
        st = states.get(key) or {'fail_count': 0, 'alarm': 0, 'since': None, 'last_ok': None,
                                 'checks': 0, 'oks': 0}
        node_up = _node_up(nodes.get(s['node_name']) or {}, now)
        fail_count, alarm, since = st['fail_count'], st['alarm'], st['since']
        checks, oks, last_ok = st['checks'], st['oks'], st['last_ok']
        silenced = key in muted
        if ok is not None:
            checks += 1
        if ok:
            oks += 1
            last_ok = now_s
            if alarm and not silenced:
                events.append(('service_restored', s['node_name'],
                               f"Service {s['name']} ({s['link']}) answers again", 'info'))
            fail_count, alarm, since = 0, 0, None
        elif ok is False:
            if node_up:
                fail_count += 1
                if not alarm and not silenced and fail_count >= eff[key]['fails']:
                    alarm, since = 1, now_s
                    events.append(('service_down', s['node_name'],
                                   f"Service {s['name']} ({s['link']}) not answering: {error}; "
                                   f"node {s['node_name']} is up", 'warning'))
            # node down: the scanner reports that; keep the counters as they are
        if ok is not None:
            probes.append((now_s, s['node_name'], s['name'], 1 if ok else 0, ms if ok else None,
                           None if ok else (error or '')[:200], 1 if (ok or node_up) else 0))
        if ok or (ok is False and node_up):
            daily.append((day, s['node_name'], s['name'], 1 if ok else 0, int(ms or 0) if ok else 0))
        rows.append((s['node_name'], s['name'], s['link'], kind, None if ok is None else int(bool(ok)),
                     fail_count, alarm, since, now_s, last_ok, error, ms, checks, oks))
    with database.get_connection() as conn:
        conn.executemany('''INSERT OR REPLACE INTO service_checks (node_name, service_name, link, kind, ok,
                                fail_count, alarm, since, last_check, last_ok, last_error, last_ms, checks, oks)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''', rows)
        conn.executemany('''INSERT INTO service_check_daily (day, node_name, service_name, checks, oks, ms_total)
                            VALUES (?, ?, ?, 1, ?, ?)
                            ON CONFLICT(day, node_name, service_name) DO UPDATE SET
                                checks = checks + 1, oks = oks + excluded.oks, ms_total = ms_total + excluded.ms_total''',
                         daily)
        conn.executemany('''INSERT INTO service_probes (ts, node_name, service_name, ok, ms, error, node_up)
                            VALUES (?, ?, ?, ?, ?, ?, ?)''', probes)
        conn.execute('DELETE FROM service_probes WHERE ts < ?',
                     ((now - timedelta(hours=config.HISTORY_RETENTION_HOURS)).strftime(TS_FMT),))
        conn.execute('DELETE FROM service_check_daily WHERE day < ?',
                     ((now - timedelta(days=DAILY_KEEP_DAYS)).strftime('%Y-%m-%d'),))
    out = list(gone)
    for kind, node, text, sev in events:
        database.log_event(kind, node, text, sev)
        out.append({'timestamp': now_s, 'event_type': kind, 'node_name': node, 'details': text, 'severity': sev})
    return {'events': out, 'aborted': None, 'checked': sum(1 for r in results.values() if r[0] is not None)}


def _drop_unadvertised(states, advertised, muted, now):
    """Drop the check state of services their node no longer advertises.
    A service that was failing (alarm raised, or failures counting up) logs
    `service_unadvertised` (warning): from then on nothing checks it, so a
    dead service that also lost its advertisement would otherwise go quiet
    with its alarm still open (PyCams on w0gq-col-app01, 2026-12-11).
    The services table only changes on committed scans, so this needs no
    starting-node check. Returns the logged events."""
    stale = [k for k in states if k not in advertised]
    if not stale:
        return []
    now_s = now.strftime(TS_FMT)
    out = []
    for key in stale:
        st = states[key]
        if key in muted or not (st.get('alarm') or (st.get('fail_count') or 0) > 0):
            continue
        node, name = key
        link = st.get('link') or ''
        when = st.get('since') or st.get('last_check')
        last_ok = st.get('last_ok')
        text = (f"Service {name} ({link}) is no longer advertised by {node} while it was "
                f"{'down since ' + when if st.get('alarm') and when else 'failing'}"
                f"{' (last answered ' + last_ok + ')' if last_ok else ''}; it is not checked "
                f"any more until {node} advertises it again")
        database.log_event('service_unadvertised', node, text, 'warning')
        out.append({'timestamp': now_s, 'event_type': 'service_unadvertised', 'node_name': node,
                    'details': text, 'severity': 'warning'})
    with database.get_connection() as conn:
        conn.executemany('DELETE FROM service_checks WHERE node_name = ? AND service_name = ?', stale)
    return out


def availability(start, end):
    """Per service over the days in [start, end) (datetimes): checks while the
    node was up, answered %, average ms, and service_down events. Sorted worst first."""
    ensure_tables()
    d0, d1 = start.strftime('%Y-%m-%d'), end.strftime('%Y-%m-%d')
    with database.get_connection() as conn:
        rows = [dict(r) for r in conn.execute('''
            SELECT node_name, service_name, SUM(checks) AS checks, SUM(oks) AS oks, SUM(ms_total) AS ms_total,
                   MIN(day) AS first_day
            FROM service_check_daily WHERE day >= ? AND day <= ?
            GROUP BY node_name, service_name''', (d0, d1))]
        downs = {}
        for r in conn.execute('''SELECT node_name, details FROM events WHERE event_type = 'service_down'
                                 AND timestamp >= ? AND timestamp < ?''', (start.strftime(TS_FMT), end.strftime(TS_FMT))):
            downs[r['node_name']] = downs.get(r['node_name'], []) + [r['details'] or '']
        muted = mutes(conn)
    for r in rows:
        r['availability_pct'] = round(100.0 * r['oks'] / r['checks'], 2) if r['checks'] else None
        r['avg_ms'] = round(r['ms_total'] / r['oks']) if r['oks'] else None
        r['outages'] = sum(1 for d in downs.get(r['node_name'], []) if d.startswith(f"Service {r['service_name']} ("))
        m = muted.get((r['node_name'], r['service_name']))
        r['mute'] = m['mode'] if m else None
        del r['ms_total']
    rows.sort(key=lambda r: (r['availability_pct'] if r['availability_pct'] is not None else 101, r['node_name']))
    return rows


BEATS = 50


def _pct(oks, checks):
    return round(100.0 * oks / checks, 2) if checks else None


def beats_and_uptime(conn, now=None, node=None, limit=BEATS):
    """{(node, service): {'beats': [[ts, state, ms, error], ...] oldest first, 'uptime': {'24h', '30d', '1y'}}}.
    state 1 = answered, 0 = failed while the node was up, -1 = failed with the node down (not counted).
    24 h / 30 d come from the probes, 1 y from the daily tallies."""
    now = now or datetime.now()
    where, args = '', []
    if node:
        where, args = 'WHERE node_name = ?', [node]
    out = {}
    for r in conn.execute(f'''
            SELECT node_name, service_name, ts, ok, ms, error, node_up FROM (
                SELECT *, ROW_NUMBER() OVER (PARTITION BY node_name, service_name ORDER BY ts DESC) AS rn
                FROM service_probes {where})
            WHERE rn <= ? ORDER BY node_name, service_name, ts''', args + [limit]):
        state = 1 if r['ok'] else (0 if r['node_up'] else -1)
        out.setdefault((r['node_name'], r['service_name']), {'beats': [], 'uptime': {}})['beats'].append(
            [r['ts'], state, r['ms'], r['error']])
    spans = (('24h', now - timedelta(hours=24)), ('30d', now - timedelta(days=30)))
    for key, since in spans:
        for r in conn.execute(f'''SELECT node_name, service_name, SUM(ok) AS oks,
                                         SUM(CASE WHEN ok = 1 OR node_up = 1 THEN 1 ELSE 0 END) AS checks
                                  FROM service_probes WHERE ts >= ? {'AND node_name = ?' if node else ''}
                                  GROUP BY node_name, service_name''', [since.strftime(TS_FMT)] + args):
            out.setdefault((r['node_name'], r['service_name']), {'beats': [], 'uptime': {}})['uptime'][key] = \
                _pct(r['oks'] or 0, r['checks'])
    for r in conn.execute(f'''SELECT node_name, service_name, SUM(oks) AS oks, SUM(checks) AS checks
                              FROM service_check_daily WHERE day >= ? {'AND node_name = ?' if node else ''}
                              GROUP BY node_name, service_name''',
                          [(now - timedelta(days=365)).strftime('%Y-%m-%d')] + args):
        out.setdefault((r['node_name'], r['service_name']), {'beats': [], 'uptime': {}})['uptime']['1y'] = \
            _pct(r['oks'] or 0, r['checks'])
    return out


def history(node, service, hours=24, now=None):
    """One service's probes over `hours` (response-time chart), its last beats and uptime."""
    ensure_tables()
    now = now or datetime.now()
    hours = max(1, min(int(hours or 24), config.HISTORY_RETENTION_HOURS))
    with database.get_connection() as conn:
        probes = [{'ts': r['ts'], 'ok': bool(r['ok']), 'ms': r['ms'], 'error': r['error'], 'node_up': bool(r['node_up'])}
                  for r in conn.execute('''SELECT ts, ok, ms, error, node_up FROM service_probes
                                           WHERE node_name = ? AND service_name = ? AND ts >= ? ORDER BY ts''',
                                        (node, service, (now - timedelta(hours=hours)).strftime(TS_FMT)))]
        extra = beats_and_uptime(conn, now, node).get((node, service), {'beats': [], 'uptime': {}})
        first = conn.execute('SELECT MIN(ts) FROM service_probes WHERE node_name = ? AND service_name = ?',
                             (node, service)).fetchone()[0]
    ms = sorted(p['ms'] for p in probes if p['ms'] is not None)
    counted = [p for p in probes if p['ok'] or p['node_up']]
    return {'node': node, 'service': service, 'hours': hours, 'probes': probes, 'beats': extra['beats'],
            'uptime': extra['uptime'], 'history_since': first,
            'window': {'checks': len(counted), 'answered': sum(1 for p in counted if p['ok']),
                       'uptime_pct': _pct(sum(1 for p in counted if p['ok']), len(counted)),
                       'ms_median': ms[len(ms) // 2] if ms else None,
                       'ms_p95': ms[min(len(ms) - 1, int(len(ms) * 0.95))] if ms else None}}


def report(history=True):
    """Every service's state; with history, its last beats and uptime (beats_and_uptime)."""
    ensure_tables()
    with database.get_connection() as conn:
        rows = [dict(r) for r in conn.execute('''
            SELECT c.*, n.is_active AS node_active, n.last_seen AS node_last_seen
            FROM service_checks c LEFT JOIN nodes n ON n.name = c.node_name
            ORDER BY c.alarm DESC, (c.ok = 0) DESC, c.node_name, c.service_name''')]
        now = datetime.now()
        muted = mutes(conn, now)
        hist = beats_and_uptime(conn, now) if history else {}
        stored = all_settings(conn)
        manual = {(m['node_name'], m['name']): dict(m) for m in conn.execute('SELECT * FROM manual_services')}
    for r in rows:
        r['manual'] = (r['node_name'], r['service_name']) in manual
        h = hist.get((r['node_name'], r['service_name'])) or {}
        r['beats'] = h.get('beats', [])
        r['uptime'] = h.get('uptime', {})
        r['mute'] = muted.get((r['node_name'], r['service_name']))
        r['settings'] = effective(stored.get((r['node_name'], r['service_name'])))
        r['node_up'] = _node_up({'is_active': r['node_active'], 'last_seen': r['node_last_seen']}, now)
        r['availability_pct'] = round(100.0 * r['oks'] / r['checks'], 1) if r['checks'] else None
        r['state'] = ('alarm' if r['alarm'] else 'down' if r['ok'] == 0 and r['node_up'] else
                      'node_down' if r['ok'] == 0 else 'up' if r['ok'] else r['kind'] or 'unchecked')
        if r['mute'] and r['mute']['mode'] == 'ignore':
            r['state'] = 'ignored'
        elif r['mute'] and r['state'] in ('alarm', 'down'):
            r['state'] = 'silenced'
    mute_list = [{'node_name': k[0], 'service_name': k[1], **m,
                  'kind': 'device' if k[1].startswith(DEVICE_PREFIX) else 'service'} for k, m in muted.items()]
    counts = {}
    for r in rows:
        counts[r['state']] = counts.get(r['state'], 0) + 1
    last = max((r['last_check'] for r in rows if r['last_check']), default=None)
    return {'services': rows, 'counts': counts, 'last_check': last, 'mutes': mute_list,
            'manual': sorted(manual.values(), key=lambda m: (m['node_name'], m['name'])),
            'mute_counts': mute_counts(muted),
            'silence_hours': list(SILENCE_HOURS),
            'interval_minutes': config.SERVICE_CHECK_INTERVAL_MINUTES, 'defaults': defaults(),
            'enabled': config.SERVICE_CHECK_ENABLED}


# Tables holding per-service state that goes with the service (history in
# service_probes / service_check_daily ages out on its own).
_SERVICE_TABLES = (('services', 'name'), ('manual_services', 'name'), ('service_checks', 'service_name'), ('service_mutes', 'service_name'),
                   ('service_check_settings', 'service_name'), ('service_alert_recipients', 'service_name'),
                   ('service_seen', 'name'))


def _remove(conn, pairs):
    have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    n = 0
    for table, col in _SERVICE_TABLES:
        if table in have:
            cur = conn.executemany(f'DELETE FROM {table} WHERE node_name = ? AND {col} = ?', pairs)
            if table == 'services':
                n = cur.rowcount
    return n


def remove(node, service):
    """Delete one service (admin): its advertised rows, check state, settings,
    mutes and alert choices. It comes back if the node advertises it again."""
    ensure_tables()
    with database.get_connection() as conn:
        known = conn.execute('SELECT 1 FROM services WHERE node_name = ? AND name = ? UNION '
                             'SELECT 1 FROM manual_services WHERE node_name = ? AND name = ? UNION '
                             'SELECT 1 FROM service_checks WHERE node_name = ? AND service_name = ?',
                             (node, service, node, service, node, service)).fetchone()
        if not known:
            return None
        _remove(conn, [(node, service)])
        r = conn.execute('SELECT is_active FROM nodes WHERE name = ?', (node,)).fetchone()
    return {'node': node, 'service': service, 'node_active': bool(r and r[0])}


def prune_obsolete(now=None, days=None):
    """Remove the services of nodes that are not infrastructure and were not
    seen for `days` (SERVICE_OBSOLETE_DAYS; nodes gone from the nodes table
    count as not seen). Returns the removed (node, service) pairs."""
    days = config.SERVICE_OBSOLETE_DAYS if days is None else days
    if not days:
        return []
    ensure_tables()
    cutoff = ((now or datetime.now()) - timedelta(days=days)).strftime(TS_FMT)
    infra = set(database.get_infrastructure_nodes())
    with database.get_connection() as conn:
        rows = conn.execute('''SELECT DISTINCT s.node_name, s.name FROM services s LEFT JOIN nodes n ON n.name = s.node_name
                                WHERE n.name IS NULL OR n.last_seen IS NULL OR n.last_seen < ?
                                UNION SELECT DISTINCT c.node_name, c.service_name FROM service_checks c
                                LEFT JOIN nodes n ON n.name = c.node_name
                                WHERE n.name IS NULL OR n.last_seen IS NULL OR n.last_seen < ?''',
                            (cutoff, cutoff)).fetchall()
        pairs = sorted({(r[0], r[1]) for r in rows if r[0] not in infra})
        if pairs:
            _remove(conn, pairs)
    if pairs:
        nodes = sorted({p[0] for p in pairs})
        logger.info("Removed %d services of %d nodes not seen in %d days", len(pairs), len(nodes), days)
        database.log_event('services_removed', None,
                           f"Removed {len(pairs)} services of {len(nodes)} nodes not seen in {days} days: "
                           + ', '.join(nodes[:20]) + (' ...' if len(nodes) > 20 else ''), 'info')
    return pairs


def install(scheduler, job):
    if not config.SERVICE_CHECK_ENABLED:
        return
    # Ticks every minute; run() probes only the services whose own interval
    # (or retry interval while failing) has passed.
    scheduler.add_job(job, 'interval', minutes=1, id='service_checks', replace_existing=True,
                      next_run_time=datetime.now() + timedelta(minutes=4))
    scheduler.add_job(_prune_job, 'interval', hours=6, id='service_prune', replace_existing=True,
                      next_run_time=datetime.now() + timedelta(minutes=3))


def _prune_job():
    try:
        prune_obsolete()
    except Exception as exc:
        logger.error("Service prune error: %s", exc)
