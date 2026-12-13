"""Syslog review (TODO #163): the automatic version of reading the node logs.

Every stored log line (syslog_messages: CommDeck, SSH logread, the UDP
receiver) is reduced to a *template*: the kernel uptime stamp is dropped and
numbers, MACs, IP addresses and hex values become placeholders, so
`lan3 link is down` and `lan4 link is down` are one message type. `update()`
(job every SYSLOG_REVIEW_MINUTES) counts new lines per node, template and
hour; `review()` compares each node's last `hours` with its previous
SYSLOG_REVIEW_BASE_DAYS and flags:

    serious   kernel WARNING / "cut here", oops, panic, out of memory, segfault,
              script Exception, radio firmware crash, hung task, I/O errors
    new       a message type this node never logged before (and whether the
              whole mesh never did)
    spike     SYSLOG_REVIEW_SPIKE_FACTOR x its usual rate, at least
              SYSLOG_REVIEW_SPIKE_MIN lines
    constant  SYSLOG_REVIEW_LOUD_PER_DAY+ a day (chronic problems that are
              never new and never spike: a flapping port, a crashing script)

Lines in BENIGN (routine noise: DHCP renewals, clock syncs, nightly radio
restarts, our own SSH logins, kernel stack-dump continuation lines) are
counted but never flagged. Mutes (mesh-wide or one node) hide a template
after someone judged it. A node with less than SYSLOG_REVIEW_LEARN_DAYS of
history gets no "new" flags (everything is new at first). The first run
backfills SYSLOG_REVIEW_BACKFILL_DAYS of stored lines.

Read-only towards the nodes: it only reads lines already stored.
"""
import hashlib
import logging
import re
import time
from collections import Counter
from datetime import datetime, timedelta

import config
import database

logger = logging.getLogger(__name__)
TS_FMT = '%Y-%m-%d %H:%M:%S'
HOUR_FMT = '%Y-%m-%d %H'
BATCH = 2000

_tables_ready = False

KERNEL_STAMP = re.compile(r'^\[\s*\d+\.\d+\]\s*')
MAC = re.compile(r'\b[0-9a-f]{2}(?::[0-9a-f]{2}){5}\b', re.I)
IP6 = re.compile(r'\b(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4}(?:%\w+)?\b', re.I)
IP4 = re.compile(r'\b\d{1,3}(?:\.\d{1,3}){3}(?:/\d+)?\b')
HEX = re.compile(r'\b0x[0-9a-f]+\b|\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{6,}\b', re.I)
NUM = re.compile(r'\d+')
WG_IF = re.compile(r'\bwg[A-Za-z0-9]{5,}\b')   # WireGuard interface names are random
SPACE = re.compile(r'\s+')
# N as a placeholder: not the N of a word ("Network", "NETDEV")
PLACEHOLDER = re.compile(r'<mac>|<ip6>|<ip>|<hex>|wg<if>|(?<![A-Z])N(?![a-z])(?![A-Z]{2})')

SERIOUS = re.compile(r'cut here|WARNING: CPU|\bOops\b|Kernel panic|\bBUG:|out of memory|oom-killer|invoked oom|'
                     r'segfault|Exception:|firmware crashed|soft lockup|hard lockup|hung task|I/O error|'
                     r'Read-only file system|UBI error|SQUASHFS error|watchdog.*(?:bite|expired|triggered)', re.I)
# Routine lines: counted, never flagged (unless they also match SERIOUS).
BENIGN = re.compile(
    r'udhcpc: (?:sending renew|lease of|broadcasting discover|sending select|started|entering)|'
    r'Update clock from|^memhealth|\bmemhealth\b|'
    r'dropbear .*(?:Child connection from|Exit \(root\) from .*(?:Disconnect received|Exited normally)|'
    r'Pubkey auth succeeded for .root. with ssh-edN key SHAN:ivkQl)|'
    r'resetNetwork: \S+ \S+ \S+ daily-restart|Logread connected to|'
    r'group key handshake completed|pairwise key handshake completed|EAPOL-NWAY-HS-COMPLETED|'
    r'failed to enable peer stats info|pdev param N not supported|Firmware lacks feature flag|'
    r'entered (?:blocking|forwarding|disabled) state|'
    # kernel stack-dump continuation lines (the "cut here" / WARNING line is the one flagged)
    r'kernel (?:Stack :|<hex>(?: <hex>)+|\.\.\.$|\[<|Function entered at|Modules linked in|Hardware name|'
    r'Tainted:|CPU: N UID|CPU: N PID|Call [Tt]race:?$|---\[ end trace)')
KIND_RANK = {'serious': 0, 'new': 1, 'spike': 2, 'constant': 3}
KIND_LABEL = {'serious': 'Serious', 'new': 'New', 'spike': 'Spike', 'constant': 'Constant'}


def _program(p):
    return re.sub(r'\[\d*\]$', '', (p or '').strip())


def template(program, message):
    """(program, template) for one log line."""
    m = KERNEL_STAMP.sub('', (message or '').strip())
    m = MAC.sub('<mac>', m)
    m = IP4.sub('<ip>', m)
    m = IP6.sub(lambda x: '<ip6>' if x.group(0).count(':') >= 2 and len(x.group(0)) > 4 else x.group(0), m)
    m = WG_IF.sub('wg<if>', m)
    m = HEX.sub('<hex>', m)
    m = NUM.sub('N', m)
    m = SPACE.sub(' ', m).strip()
    return _program(program), m[:200]


def tpl_hash(program, tpl):
    return hashlib.sha1(f'{program}\x1f{tpl}'.encode('utf-8', 'replace')).hexdigest()[:16]


def search_hint(tpl):
    """The longest literal piece of a template, for the Node Logs text search."""
    parts = [p.strip(' :,-=()[]\'"') for p in PLACEHOLDER.split(tpl)]
    return max(parts, key=len) if parts else ''


def _dump_line(program, tpl):
    """Kernel register / stack dump lines: hardly any words, only numbers."""
    return program == 'kernel' and len(re.sub(r'<hex>|<ip6?>|<mac>|N|[^A-Za-z]', '', tpl)) <= 4


def benign(program, tpl):
    text = f'{program} {tpl}'
    if SERIOUS.search(text):
        return False
    return bool(BENIGN.search(text)) or _dump_line(program, tpl)


def ensure_tables():
    global _tables_ready
    if _tables_ready:
        return
    with database.get_connection() as conn:
        conn.executescript('''
            CREATE TABLE IF NOT EXISTS syslog_tpl (
                hash TEXT PRIMARY KEY, program TEXT, template TEXT, first_seen DATETIME, last_seen DATETIME,
                example TEXT);
            CREATE TABLE IF NOT EXISTS syslog_tpl_node (
                node TEXT NOT NULL, hash TEXT NOT NULL, first_seen DATETIME, last_seen DATETIME, example TEXT,
                PRIMARY KEY (node, hash));
            CREATE TABLE IF NOT EXISTS syslog_tpl_hourly (
                hour TEXT NOT NULL, node TEXT NOT NULL, hash TEXT NOT NULL, count INTEGER NOT NULL,
                PRIMARY KEY (hour, node, hash));
            CREATE INDEX IF NOT EXISTS idx_syslog_tpl_hourly_node ON syslog_tpl_hourly (node, hour);
            CREATE TABLE IF NOT EXISTS syslog_review_meta (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS syslog_review_mutes (
                hash TEXT NOT NULL, node TEXT NOT NULL DEFAULT '', reason TEXT, by_user TEXT,
                created_at DATETIME DEFAULT (datetime('now', 'localtime')), PRIMARY KEY (hash, node));
        ''')
    _tables_ready = True


def _meta(conn, key, default=None):
    r = conn.execute('SELECT value FROM syslog_review_meta WHERE key = ?', (key,)).fetchone()
    return r[0] if r else default


def _set_meta(conn, key, value):
    conn.execute('INSERT OR REPLACE INTO syslog_review_meta (key, value) VALUES (?, ?)', (key, str(value)))


def _start_id(conn, now):
    since = (now - timedelta(days=config.SYSLOG_REVIEW_BACKFILL_DAYS)).strftime(TS_FMT)
    try:
        r = conn.execute('SELECT MIN(id) FROM syslog_messages WHERE received_at >= ?', (since,)).fetchone()
    except Exception:
        return 0
    return (r[0] - 1) if r and r[0] else 0


def update(now=None, max_rows=None):
    """Count the log lines stored since the last run. Returns lines processed."""
    ensure_tables()
    now = now or datetime.now()
    max_rows = max_rows or config.SYSLOG_REVIEW_MAX_ROWS
    done = 0
    with database.get_connection() as conn:
        last = _meta(conn, 'last_id')
        last = int(last) if last is not None else _start_id(conn, now)
    while done < max_rows:
        try:
            with database.get_connection() as conn:
                rows = conn.execute('SELECT id, received_at, node_name, host, program, message FROM syslog_messages '
                                    'WHERE id > ? ORDER BY id LIMIT ?', (last, BATCH)).fetchall()
        except Exception as exc:   # no syslog table yet
            logger.debug('syslog review: %s', exc)
            return done
        if not rows:
            break
        hourly, per_node, per_tpl = Counter(), {}, {}
        for rid, at, node, host, program, message in rows:
            node = (node or host or '').strip().lower()
            if not node or not at:
                continue
            prog, tpl = template(program, message)
            h = tpl_hash(prog, tpl)
            hourly[(at[:13], node, h)] += 1
            line = f'{prog}: {message}' if prog else (message or '')
            k = (node, h)
            first, _, _ = per_node.get(k, (at, at, line))
            per_node[k] = (min(first, at), at, line[:500])
            t = per_tpl.get(h)
            per_tpl[h] = (prog, tpl, min(t[2], at) if t else at, at, line[:500])
        last = rows[-1][0]
        with database.get_connection() as conn:
            conn.executemany('INSERT INTO syslog_tpl_hourly (hour, node, hash, count) VALUES (?, ?, ?, ?) '
                             'ON CONFLICT(hour, node, hash) DO UPDATE SET count = count + excluded.count',
                             [(hr, n, h, c) for (hr, n, h), c in hourly.items()])
            conn.executemany('INSERT INTO syslog_tpl_node (node, hash, first_seen, last_seen, example) '
                             'VALUES (?, ?, ?, ?, ?) ON CONFLICT(node, hash) DO UPDATE SET '
                             'first_seen = MIN(first_seen, excluded.first_seen), '
                             'last_seen = MAX(last_seen, excluded.last_seen), example = excluded.example',
                             [(n, h, f, l, e) for (n, h), (f, l, e) in per_node.items()])
            conn.executemany('INSERT INTO syslog_tpl (hash, program, template, first_seen, last_seen, example) '
                             'VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(hash) DO UPDATE SET '
                             'first_seen = MIN(first_seen, excluded.first_seen), '
                             'last_seen = MAX(last_seen, excluded.last_seen), example = excluded.example',
                             [(h, p, t, f, l, e) for h, (p, t, f, l, e) in per_tpl.items()])
            _set_meta(conn, 'last_id', last)
            _set_meta(conn, 'updated_at', now.strftime(TS_FMT))
        done += len(rows)
        time.sleep(0)   # let the web server run between batches (eventlet)
    if done:
        prune(now)
    return done


def prune(now=None):
    now = now or datetime.now()
    keep = (now - timedelta(days=config.SYSLOG_REVIEW_KEEP_DAYS)).strftime(HOUR_FMT)
    with database.get_connection() as conn:
        conn.execute('DELETE FROM syslog_tpl_hourly WHERE hour < ?', (keep,))


def mutes(conn=None):
    """{(hash, node)}; node '' = muted on every node."""
    ensure_tables()
    if conn is None:
        with database.get_connection() as c:
            return mutes(c)
    return {(r[0], r[1]): {'reason': r[2], 'by': r[3], 'at': r[4]} for r in conn.execute(
        'SELECT hash, node, reason, by_user, created_at FROM syslog_review_mutes')}


def mute(h, node='', reason=None, by=None):
    ensure_tables()
    with database.get_connection() as conn:
        conn.execute('INSERT OR REPLACE INTO syslog_review_mutes (hash, node, reason, by_user) VALUES (?, ?, ?, ?)',
                     (h, (node or '').lower(), (reason or '')[:300] or None, by))
    return True


def unmute(h, node=''):
    ensure_tables()
    with database.get_connection() as conn:
        return conn.execute('DELETE FROM syslog_review_mutes WHERE hash = ? AND node = ?',
                            (h, (node or '').lower())).rowcount


def review(hours=24, node=None, now=None, include_muted=False):
    """Findings for the last `hours` (one node, or every node)."""
    ensure_tables()
    now = now or datetime.now()
    start = now - timedelta(hours=hours)
    base_days = config.SYSLOG_REVIEW_BASE_DAYS
    base_start = start - timedelta(days=base_days)
    node = node.lower() if node else None
    where, args = '', []
    if node:
        where, args = ' AND node = ?', [node]
    with database.get_connection() as conn:
        win = conn.execute(f'SELECT node, hash, SUM(count) FROM syslog_tpl_hourly WHERE hour >= ?{where} '
                           'GROUP BY node, hash', [start.strftime(HOUR_FMT)] + args).fetchall()
        base = {(r[0], r[1]): r[2] for r in conn.execute(
            f'SELECT node, hash, SUM(count) FROM syslog_tpl_hourly WHERE hour >= ? AND hour < ?{where} '
            'GROUP BY node, hash', [base_start.strftime(HOUR_FMT), start.strftime(HOUR_FMT)] + args)}
        node_first = dict(conn.execute(f'SELECT node, MIN(first_seen) FROM syslog_tpl_node WHERE 1 = 1{where} '
                                       'GROUP BY node', args).fetchall())
        hashes = {h for _, h, _ in win}
        tpls, tnode, spread = {}, {}, Counter()
        for h in hashes:
            r = conn.execute('SELECT program, template, first_seen, last_seen, example FROM syslog_tpl WHERE hash = ?',
                             (h,)).fetchone()
            if r:
                tpls[h] = r
        for n, h, _ in win:
            r = conn.execute('SELECT first_seen, last_seen, example FROM syslog_tpl_node WHERE node = ? AND hash = ?',
                             (n, h)).fetchone()
            if r:
                tnode[(n, h)] = r
        for h, c in conn.execute('SELECT hash, COUNT(DISTINCT node) FROM syslog_tpl_hourly WHERE hour >= ? '
                                 'GROUP BY hash', (start.strftime(HOUR_FMT),)):
            spread[h] = c
        muted = mutes(conn)
        updated_at = _meta(conn, 'updated_at')
    start_s = start.strftime(TS_FMT)
    findings, nodes, n_benign, n_muted = [], {}, 0, 0
    for n, h, count in win:
        if h not in tpls:
            continue
        prog, tpl, mesh_first, _, _ = tpls[h]
        first, last, example = tnode.get((n, h), (None, None, tpls[h][4]))
        st = nodes.setdefault(n, {'lines': 0, 'templates': 0, 'flagged': 0})
        st['lines'] += count
        st['templates'] += 1
        if benign(prog, tpl):
            n_benign += count
            continue
        per_day = count * 24.0 / hours
        nf = node_first.get(n)
        hist_days = ((start - datetime.strptime(nf[:19], TS_FMT)).total_seconds() / 86400) if nf else 0
        usual = (base.get((n, h), 0) / min(base_days, hist_days)) if hist_days > 0 else None
        kinds = []
        if SERIOUS.search(f'{prog} {tpl}'):
            kinds.append('serious')
        if first and first >= start_s and hist_days >= config.SYSLOG_REVIEW_LEARN_DAYS:
            kinds.append('new')
        if usual and per_day >= config.SYSLOG_REVIEW_SPIKE_FACTOR * usual and count >= config.SYSLOG_REVIEW_SPIKE_MIN:
            kinds.append('spike')
        if per_day >= config.SYSLOG_REVIEW_LOUD_PER_DAY:
            kinds.append('constant')
        if not kinds:
            continue
        m = muted.get((h, n)) or muted.get((h, ''))
        if m:
            n_muted += 1
            if not include_muted:
                continue
        st['flagged'] += 1
        kinds.sort(key=KIND_RANK.get)
        findings.append({
            'node': n, 'hash': h, 'program': prog, 'template': tpl, 'example': example,
            'kinds': kinds, 'kind': kinds[0], 'count': count, 'per_day': round(per_day, 1),
            'usual_per_day': round(usual, 1) if usual is not None else None,
            'first_seen': first, 'last_seen': last, 'mesh_first_seen': mesh_first,
            'mesh_new': bool(mesh_first and mesh_first >= start_s and 'new' in kinds),
            'mesh_nodes': spread.get(h, 1), 'search': search_hint(tpl),
            'muted': m, 'muted_all': bool(muted.get((h, ''))),
        })
    findings.sort(key=lambda f: (KIND_RANK[f['kind']], -f['count']))
    learning = sorted(n for n, nf in node_first.items()
                      if nf and (start - datetime.strptime(nf[:19], TS_FMT)).days < config.SYSLOG_REVIEW_LEARN_DAYS
                      and (not node or n == node))
    blind = []
    if not node:
        try:
            infra = {x.lower() for x in database.get_infrastructure_node_names()}
            blind = sorted(infra - set(nodes))
        except Exception:
            blind = []
    counts = Counter(f['kind'] for f in findings)
    return {'generated_at': now.strftime(TS_FMT), 'hours': hours, 'node': node, 'updated_at': updated_at,
            'findings': findings, 'counts': {k: counts.get(k, 0) for k in KIND_RANK},
            'nodes': nodes, 'benign_lines': n_benign, 'muted': n_muted, 'learning': learning, 'blind': blind,
            'settings': {'base_days': base_days, 'spike_factor': config.SYSLOG_REVIEW_SPIKE_FACTOR,
                         'spike_min': config.SYSLOG_REVIEW_SPIKE_MIN,
                         'loud_per_day': config.SYSLOG_REVIEW_LOUD_PER_DAY,
                         'learn_days': config.SYSLOG_REVIEW_LEARN_DAYS}}


def run():
    """Scheduler job."""
    try:
        n = update()
        if n:
            logger.info('Syslog review: counted %d new log lines', n)
    except Exception:
        logger.exception('Syslog review update failed')
