"""
User accounts, one per node-owner callsign (Account page, /account).

Every callsign that starts a node name (`kf9mt-home-litebeam` -> `kf9mt`) gets
a user automatically (sync_from_nodes, after each committed scan and at
start); the user id is the callsign, lower case. A new user has no password,
so it can't log in until an admin sets one (Account page, admin section) or
sends them a one-time setup link (create_setup_link: /setup/<token>, valid
SETUP_DAYS, used once; only its SHA-256 is stored); then the user can change it. Admins can also add users that own no node.

A user can log in with callsign + password to configure their own alerts
(user_alerts.py: e-mail / ntfy destination, which services alert them, the
infrastructure team settings). `is_admin` users have the same powers as the
admin password (auth.py); admins grant and remove admin power.

Contact details (e-mail, ntfy topic) are returned only to the user and to
admins, never in public reads, CouchDB or logs. The name is private too,
unless show_name is on (the user or an admin turns it on): then shown_name()
gives it to the node page, next to the callsign's QRZ lookup. Passwords are salted hashes.
"""

import hashlib
import json
import re
import secrets
from datetime import datetime, timedelta

from werkzeug.security import check_password_hash, generate_password_hash

import database

TS_FMT = '%Y-%m-%d %H:%M:%S'
CALLSIGN_RE = re.compile(r'^[a-z]{1,2}\d{1,2}[a-z]{1,4}$')
EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
TOPIC_RE = re.compile(r'^[A-Za-z0-9_-]{1,64}$')
# Only Discord's own webhook URLs (no other host: the monitor posts to it).
DISCORD_RE = re.compile(r'^https://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/webhooks/\d{5,25}/[A-Za-z0-9_-]{20,100}$')
MIN_PASSWORD = 8
SETUP_DAYS = 14
SEVERITIES = ('info', 'warning', 'critical')
# Infrastructure-team alert groups (user_alerts.INFRA_GROUPS); defaults for a new member.
DEFAULT_INFRA_GROUPS = ['nodes', 'links', 'services']

_tables_ready = False


def ensure_tables():
    global _tables_ready
    if _tables_ready:
        return
    with database.get_connection() as conn:
        conn.execute('''
            CREATE TABLE IF NOT EXISTS users (
                callsign TEXT PRIMARY KEY,
                password_hash TEXT,
                is_admin INTEGER NOT NULL DEFAULT 0,
                email TEXT,
                ntfy_topic TEXT,
                alerts_enabled INTEGER NOT NULL DEFAULT 1,
                infra_team INTEGER NOT NULL DEFAULT 0,
                infra_groups TEXT,
                infra_min_severity TEXT NOT NULL DEFAULT 'warning',
                auto INTEGER NOT NULL DEFAULT 1,
                created_at DATETIME,
                updated_at DATETIME,
                last_login DATETIME
            )
        ''')
        cols = {r[1] for r in conn.execute('PRAGMA table_info(users)')}
        if 'name' not in cols:
            conn.execute('ALTER TABLE users ADD COLUMN name TEXT')
        if 'show_name' not in cols:
            # Opt-in: a name stays private until the user (or an admin) chooses to show it.
            conn.execute('ALTER TABLE users ADD COLUMN show_name INTEGER NOT NULL DEFAULT 0')
        for col in ('setup_token_hash TEXT', 'setup_created DATETIME', 'setup_expires DATETIME', 'discord_webhook TEXT'):
            if col.split()[0] not in cols:
                conn.execute(f'ALTER TABLE users ADD COLUMN {col}')
    _tables_ready = True


def _now():
    return datetime.now().strftime(TS_FMT)


def callsign_of(node_name):
    """The owner's callsign from a node name, or None."""
    head = (node_name or '').split('-')[0].strip().lower()
    return head if CALLSIGN_RE.match(head) else None


def normalize(callsign):
    cs = (callsign or '').strip().lower()
    return cs if CALLSIGN_RE.match(cs) else None


def sync_from_nodes():
    """Create a user (no password) for every node callsign not yet known. Returns how many were added."""
    ensure_tables()
    with database.get_connection() as conn:
        have = {r[0] for r in conn.execute('SELECT callsign FROM users')}
        found = {callsign_of(r[0]) for r in conn.execute('SELECT name FROM nodes')} - {None}
        new = sorted(found - have)
        now = _now()
        conn.executemany('INSERT OR IGNORE INTO users (callsign, auto, created_at, updated_at) VALUES (?, 1, ?, ?)',
                         [(cs, now, now) for cs in new])
    return len(new)


def _mask_webhook(url):
    """'https://discord.com/api/webhooks/123…/****': enough to recognise, never the token."""
    m = re.match(r'^(https://[^/]+/api/webhooks/\d{1,4})', url or '')
    return f'{m.group(1)}…/****' if m else ('set' if url else '')


def _public(r, nodes=None, private=False, secrets=False):
    u = {'callsign': r['callsign'], 'has_password': bool(r['password_hash']), 'is_admin': bool(r['is_admin']),
         'infra_team': bool(r['infra_team']), 'auto': bool(r['auto'])}
    if nodes is not None:
        u['nodes'] = nodes.get(r['callsign'], [])
    if private:
        try:
            groups = json.loads(r['infra_groups']) if r['infra_groups'] else list(DEFAULT_INFRA_GROUPS)
        except ValueError:
            groups = list(DEFAULT_INFRA_GROUPS)
        hook = r['discord_webhook'] if 'discord_webhook' in r.keys() else None
        u.update({'name': r['name'] or '', 'show_name': bool(r['show_name']), 'email': r['email'] or '', 'ntfy_topic': r['ntfy_topic'] or '',
                  'has_discord': bool(hook),
                  'discord_webhook': (hook or '') if secrets else _mask_webhook(hook),
                  'alerts_enabled': bool(r['alerts_enabled']), 'infra_groups': groups,
                  'infra_min_severity': r['infra_min_severity'] or 'warning',
                  'created_at': r['created_at'], 'last_login': r['last_login'],
                  'setup_created': r['setup_created'] if _setup_live(r) else None,
                  'setup_expires': r['setup_expires'] if _setup_live(r) else None})
    return u


def _setup_live(r):
    try:
        return bool(r['setup_token_hash']) and (r['setup_expires'] or '') > _now()
    except (IndexError, KeyError):
        return False


def _token_hash(token):
    return hashlib.sha256(str(token or '').encode()).hexdigest()


def create_setup_link(callsign):
    """Admin: a new one-time setup token for this user (replaces any earlier
    one). Returns (token, expires, error); the token itself is never stored."""
    ensure_tables()
    cs = (callsign or '').lower()
    token = secrets.token_urlsafe(24)
    now = datetime.now()
    expires = (now + timedelta(days=SETUP_DAYS)).strftime(TS_FMT)
    with database.get_connection() as conn:
        n = conn.execute('UPDATE users SET setup_token_hash = ?, setup_created = ?, setup_expires = ? WHERE callsign = ?',
                         (_token_hash(token), now.strftime(TS_FMT), expires, cs)).rowcount
    return (token, expires, None) if n else (None, None, 'No such user')


def cancel_setup_link(callsign):
    ensure_tables()
    with database.get_connection() as conn:
        conn.execute('UPDATE users SET setup_token_hash = NULL, setup_created = NULL, setup_expires = NULL '
                     'WHERE callsign = ?', ((callsign or '').lower(),))


def setup_user(token):
    """The callsign a live setup token belongs to, else None."""
    if not token:
        return None
    ensure_tables()
    with database.get_connection() as conn:
        r = conn.execute('SELECT callsign, setup_expires FROM users WHERE setup_token_hash = ?',
                         (_token_hash(token),)).fetchone()
    return r[0] if r and (r[1] or '') > _now() else None


def use_setup_link(token, new):
    """Set the password from a setup link; the link then stops working.
    Returns (callsign, error)."""
    cs = setup_user(token)
    if not cs:
        return None, 'This setup link has expired or was already used. Ask an admin for a new one.'
    new = str(new or '')
    if len(new) < MIN_PASSWORD:
        return None, f'Use at least {MIN_PASSWORD} characters.'
    with database.get_connection() as conn:
        conn.execute('UPDATE users SET password_hash = ?, setup_token_hash = NULL, setup_created = NULL, '
                     'setup_expires = NULL, updated_at = ? WHERE callsign = ?',
                     (generate_password_hash(new), _now(), cs))
    return cs, None


def _nodes_by_callsign(conn):
    out = {}
    for r in conn.execute('SELECT name FROM nodes ORDER BY name'):
        cs = callsign_of(r[0])
        if cs:
            out.setdefault(cs, []).append(r[0])
    return out


def get(callsign, private=False):
    ensure_tables()
    cs = (callsign or '').strip().lower()
    with database.get_connection() as conn:
        r = conn.execute('SELECT * FROM users WHERE callsign = ?', (cs,)).fetchone()
        if not r:
            return None
        return _public(r, _nodes_by_callsign(conn), private)


def list_users(private=False):
    ensure_tables()
    with database.get_connection() as conn:
        nodes = _nodes_by_callsign(conn)
        return [_public(r, nodes, private) for r in conn.execute('SELECT * FROM users ORDER BY callsign')]


def raw(callsign):
    """Full row (with contacts, no hash) for the alert router."""
    ensure_tables()
    with database.get_connection() as conn:
        r = conn.execute('SELECT * FROM users WHERE callsign = ?', ((callsign or '').lower(),)).fetchone()
    return _public(r, private=True, secrets=True) if r else None


def create(callsign):
    cs = normalize(callsign)
    if not cs:
        return None, 'Not a callsign (e.g. w0abc)'
    ensure_tables()
    with database.get_connection() as conn:
        if conn.execute('SELECT 1 FROM users WHERE callsign = ?', (cs,)).fetchone():
            return None, f'{cs.upper()} already exists'
        now = _now()
        conn.execute('INSERT INTO users (callsign, auto, created_at, updated_at) VALUES (?, 0, ?, ?)', (cs, now, now))
    return get(cs, private=True), None


def delete(callsign):
    """Remove a user that owns no node (node owners come back on the next sync)."""
    ensure_tables()
    cs = (callsign or '').lower()
    with database.get_connection() as conn:
        if _nodes_by_callsign(conn).get(cs):
            return False, f'{cs.upper()} owns nodes; remove their password instead'
        n = conn.execute('DELETE FROM users WHERE callsign = ?', (cs,)).rowcount
    return bool(n), None if n else 'No such user'


def check_password(callsign, password):
    """(ok, error). A user without a password can't log in."""
    ensure_tables()
    with database.get_connection() as conn:
        r = conn.execute('SELECT password_hash FROM users WHERE callsign = ?', ((callsign or '').lower(),)).fetchone()
    if not r:
        return False, 'Unknown callsign or wrong password.'
    if not r[0]:
        return False, 'No password is set for this callsign yet; ask an admin for a setup link.'
    if not check_password_hash(r[0], str(password or '')):
        return False, 'Unknown callsign or wrong password.'
    with database.get_connection() as conn:
        conn.execute('UPDATE users SET last_login = ? WHERE callsign = ?', (_now(), (callsign or '').lower()))
    return True, None


def set_password(callsign, new):
    """Admin: set (or with new='' remove) a user's password."""
    new = str(new or '')
    if new and len(new) < MIN_PASSWORD:
        return False, f'Use at least {MIN_PASSWORD} characters.'
    ensure_tables()
    with database.get_connection() as conn:
        n = conn.execute('UPDATE users SET password_hash = ?, updated_at = ? WHERE callsign = ?',
                         (generate_password_hash(new) if new else None, _now(), (callsign or '').lower())).rowcount
    return (True, None) if n else (False, 'No such user')


def change_password(callsign, current, new):
    """The user changes their own password (needs the current one)."""
    ok, _ = check_password(callsign, current)
    if not ok:
        return False, 'The current password is wrong.'
    if len(str(new or '')) < MIN_PASSWORD:
        return False, f'Use at least {MIN_PASSWORD} characters.'
    return set_password(callsign, new)


def update(callsign, data, as_admin=False):
    """Edit settings. Users change their contacts and alert choices; only an
    admin changes is_admin / infra_team. Returns (user, error)."""
    ensure_tables()
    cs = (callsign or '').lower()
    data = data or {}
    sets, vals = [], []
    if 'name' in data:
        name = ' '.join(str(data['name'] or '').split())[:80]
        sets.append('name = ?'); vals.append(name or None)
    if 'show_name' in data:
        sets.append('show_name = ?'); vals.append(1 if data['show_name'] else 0)
    if 'email' in data:
        email = str(data['email'] or '').strip()
        if email and not EMAIL_RE.match(email):
            return None, 'That e-mail address does not look right.'
        sets.append('email = ?'); vals.append(email or None)
    if 'ntfy_topic' in data:
        topic = str(data['ntfy_topic'] or '').strip()
        if topic and not TOPIC_RE.match(topic):
            return None, 'An ntfy topic is letters, digits, - and _ (up to 64).'
        sets.append('ntfy_topic = ?'); vals.append(topic or None)
    if 'discord_webhook' in data:
        hook = str(data['discord_webhook'] or '').strip()
        if hook and not DISCORD_RE.match(hook):
            return None, ('That is not a Discord webhook URL (Discord: channel > Edit Channel > Integrations > '
                          'Webhooks > Copy Webhook URL; it starts https://discord.com/api/webhooks/).')
        sets.append('discord_webhook = ?'); vals.append(hook or None)
    if 'alerts_enabled' in data:
        sets.append('alerts_enabled = ?'); vals.append(1 if data['alerts_enabled'] else 0)
    if 'infra_groups' in data:
        import user_alerts
        groups = [g for g in (data['infra_groups'] or []) if g in user_alerts.INFRA_GROUPS]
        sets.append('infra_groups = ?'); vals.append(json.dumps(groups))
    if 'infra_min_severity' in data:
        if data['infra_min_severity'] not in SEVERITIES:
            return None, 'Unknown severity'
        sets.append('infra_min_severity = ?'); vals.append(data['infra_min_severity'])
    for key in ('is_admin', 'infra_team'):
        if key in data:
            if not as_admin:
                return None, 'Only an admin can change that.'
            sets.append(f'{key} = ?'); vals.append(1 if data[key] else 0)
    if not sets:
        return get(cs, private=True), None
    sets.append('updated_at = ?'); vals.append(_now())
    with database.get_connection() as conn:
        n = conn.execute(f'UPDATE users SET {", ".join(sets)} WHERE callsign = ?', vals + [cs]).rowcount
    return (get(cs, private=True), None) if n else (None, 'No such user')


def shown_name(callsign):
    """The operator name to show publicly next to a callsign, or None: only
    when a name is set and the user (or an admin) turned on show_name."""
    cs = (callsign or '').strip().lower()
    if not cs:
        return None
    ensure_tables()
    with database.get_connection() as conn:
        r = conn.execute('SELECT name, show_name FROM users WHERE callsign = ?', (cs,)).fetchone()
    return r[0] if r and r[1] and r[0] else None


def is_admin(callsign):
    ensure_tables()
    with database.get_connection() as conn:
        r = conn.execute('SELECT is_admin FROM users WHERE callsign = ?', ((callsign or '').lower(),)).fetchone()
    return bool(r and r[0])


def owns(callsign, node_name):
    """True when the node name starts with this callsign (the node owner)."""
    cs = (callsign or '').lower()
    return bool(cs) and callsign_of(node_name) == cs
