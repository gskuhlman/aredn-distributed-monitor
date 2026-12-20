"""Self-test history, "what changed" and the mesh-wide grid (TODO #139, #140).

Every self-test run (node page button or the nightly run) is stored in
`selftest_runs`: counts in columns, the whole result zlib-compressed JSON, so
the node page can show the last run again and say which results changed since
the run before it. The nightly job (SELFTEST_NIGHTLY_TIME, 04:40) self-tests
every infrastructure node without its neighbours, one node at a time; the
/selftest page shows each node's newest run as a pass / marginal / fail grid
and the weekly report lists tests that got worse during the week.
Read-only on the mesh: it only calls node_selftest.run.
"""
import json
import logging
import zlib
from datetime import datetime, timedelta

import config
import database

logger = logging.getLogger(__name__)
TS_FMT = '%Y-%m-%d %H:%M:%S'
KEEP_DAYS = 60
RANK = {'fail': 0, 'marginal': 1, 'skip': 2, 'info': 3, 'pass': 4}
GRADED = ('pass', 'marginal', 'fail')
_tables_ready = False


def ensure_tables():
    global _tables_ready
    if _tables_ready:
        return
    with database.get_connection() as conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS selftest_runs (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            node_name TEXT NOT NULL, generated_at TEXT NOT NULL, trigger TEXT NOT NULL,
                            neighbours INTEGER, live INTEGER, duration_s REAL, overall TEXT,
                            n_pass INTEGER, n_marginal INTEGER, n_fail INTEGER, n_info INTEGER, n_skip INTEGER,
                            result BLOB)''')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_selftest_node ON selftest_runs(node_name, generated_at)')
        conn.commit()
    _tables_ready = True


def _pack(result):
    return zlib.compress(json.dumps(result, separators=(',', ':')).encode('utf-8'), 6)


def _unpack(blob):
    return json.loads(zlib.decompress(blob).decode('utf-8')) if blob else None


def _key(section, r):
    return (section['kind'], section['subject'], r.get('test'), r.get('name'))


def _flatten(result):
    out = {}
    for s in (result or {}).get('sections') or []:
        for r in s['results']:
            out.setdefault(_key(s, r), r)
    return out


def diff(before, after):
    """Graded results whose status changed between two runs, worst first.
    Results only one run has count when the newer one is a fail or marginal
    ('new'); sections the older run had but the newer didn't (neighbours off)
    are left out."""
    if not before:
        return []
    old, new = _flatten(before), _flatten(after)
    old_subjects = {(k[0], k[1]) for k in old}
    out = []
    for k, r in new.items():
        prev = old.get(k)
        st = r.get('status')
        if prev is None:
            if st in ('fail', 'marginal') and (k[0], k[1]) in old_subjects:
                out.append({'kind': k[0], 'subject': k[1], 'test': k[2], 'name': k[3], 'before': None,
                            'after': st, 'detail': r.get('detail'), 'value': r.get('value')})
            continue
        pst = prev.get('status')
        if pst == st or not (pst in GRADED or st in GRADED):
            continue
        out.append({'kind': k[0], 'subject': k[1], 'test': k[2], 'name': k[3], 'before': pst, 'after': st,
                    'detail': r.get('detail'), 'value': r.get('value'), 'before_value': prev.get('value')})
    for k, prev in old.items():
        if k not in new and prev.get('status') in ('fail', 'marginal') and any(
                (k[0], k[1]) == (n[0], n[1]) for n in new):
            out.append({'kind': k[0], 'subject': k[1], 'test': k[2], 'name': k[3], 'before': prev['status'],
                        'after': 'gone', 'detail': prev.get('detail'), 'value': None})
    for c in out:
        c['worse'] = c['after'] != 'gone' and RANK.get(c['after'], 5) < RANK.get(c['before'], 5)
    out.sort(key=lambda c: (not c['worse'], RANK.get(c['after'], 5), c['subject'], c['name'] or ''))
    return out


def save(result, trigger='manual', neighbours=True):
    """Store one run; returns its id."""
    ensure_tables()
    s = result.get('summary') or {}
    with database.get_connection() as conn:
        cur = conn.execute('''INSERT INTO selftest_runs (node_name, generated_at, trigger, neighbours, live, duration_s,
                                  overall, n_pass, n_marginal, n_fail, n_info, n_skip, result)
                              VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                           (result['node'], result['generated_at'], trigger, 1 if neighbours else 0,
                            1 if result.get('live') else 0, result.get('duration_s'), s.get('overall'),
                            s.get('pass'), s.get('marginal'), s.get('fail'), s.get('info'), s.get('skip'),
                            _pack(result)))
        conn.commit()
        return cur.lastrowid


def _row(r, with_result=False):
    d = {k: r[k] for k in r.keys() if k != 'result'}
    if with_result:
        d['result'] = _unpack(r['result'])
    return d


def get(run_id):
    ensure_tables()
    with database.get_connection() as conn:
        r = conn.execute('SELECT * FROM selftest_runs WHERE id = ?', (run_id,)).fetchone()
    return _row(r, True) if r else None


def previous(node, before_id=None):
    """Newest stored run of `node` (before run `before_id` when given), with result."""
    ensure_tables()
    sql, args = 'SELECT * FROM selftest_runs WHERE node_name = ?', [node]
    if before_id:
        sql += ' AND id < ?'
        args.append(before_id)
    with database.get_connection() as conn:
        r = conn.execute(sql + ' ORDER BY id DESC LIMIT 1', args).fetchone()
    return _row(r, True) if r else None


def history(node, limit=30):
    ensure_tables()
    with database.get_connection() as conn:
        return [_row(r) for r in conn.execute('SELECT * FROM selftest_runs WHERE node_name = ? ORDER BY id DESC LIMIT ?',
                                              (node, limit))]


def record(result, trigger='manual', neighbours=True):
    """Save a run and attach `changes` against the node's previous run."""
    prev = previous(result['node'])
    run_id = save(result, trigger, neighbours)
    result['run_id'] = run_id
    result['previous'] = {'id': prev['id'], 'generated_at': prev['generated_at'],
                          'overall': prev['overall'], 'trigger': prev['trigger']} if prev else None
    result['changes'] = diff(prev['result'], result) if prev else []
    return result


def latest(node):
    """The newest run with its changes against the one before (node page on load)."""
    cur = previous(node)
    if not cur:
        return None
    res = cur['result']
    prev = previous(node, cur['id'])
    res['run_id'] = cur['id']
    res['trigger'] = cur['trigger']
    res['previous'] = {'id': prev['id'], 'generated_at': prev['generated_at'], 'overall': prev['overall'],
                       'trigger': prev['trigger']} if prev else None
    res['changes'] = diff(prev['result'], res) if prev else []
    return res


def grid(names=None):
    """Newest run per node (infrastructure by default, plus any node with a run in
    the last 7 days), its counts, and how many results got worse / better than
    the run before."""
    ensure_tables()
    infra = set(database.get_infrastructure_node_names())
    since = (datetime.now() - timedelta(days=7)).strftime(TS_FMT)
    with database.get_connection() as conn:
        recent = {r[0] for r in conn.execute('SELECT DISTINCT node_name FROM selftest_runs WHERE generated_at >= ?',
                                             (since,))}
    wanted = sorted(set(names) if names else infra | recent)
    rows = []
    for n in wanted:
        cur = previous(n)
        if not cur:
            rows.append({'node_name': n, 'infrastructure': n in infra, 'run': None})
            continue
        prev = previous(n, cur['id'])
        ch = diff(prev['result'], cur['result']) if prev else []
        fails = [{'name': r['name'], 'subject': s['subject'], 'kind': s['kind'], 'detail': r.get('detail')}
                 for s in cur['result']['sections'] for r in s['results'] if r['status'] == 'fail']
        rows.append({'node_name': n, 'infrastructure': n in infra,
                     'run': {k: v for k, v in cur.items() if k != 'result'},
                     'sections': [{'kind': s['kind'], 'subject': s['subject'], 'overall': s['summary']['overall'],
                                   'summary': s['summary']} for s in cur['result']['sections']],
                     'fails': fails[:12], 'worse': sum(1 for c in ch if c['worse']),
                     'better': sum(1 for c in ch if not c['worse'] and c['after'] != 'gone'),
                     'previous_at': prev['generated_at'] if prev else None})
    rows.sort(key=lambda r: (r['run'] is None, RANK.get((r['run'] or {}).get('overall'), 5),
                             -((r['run'] or {}).get('n_fail') or 0), r['node_name']))
    import official_time
    return {'nodes': rows, 'nightly_time': f'{config.SELFTEST_NIGHTLY_TIME} {official_time.schedule_label()} time',
            'nightly_enabled': config.SELFTEST_NIGHTLY_ENABLED}


def week_changes(start, end):
    """Weekly report: per node, results worse at the end of the week than at its
    start (newest run before `start` vs newest run before `end`)."""
    ensure_tables()
    s, e = start.strftime(TS_FMT), end.strftime(TS_FMT)
    out = []
    with database.get_connection() as conn:
        nodes = [r[0] for r in conn.execute('SELECT DISTINCT node_name FROM selftest_runs WHERE generated_at >= ? '
                                            'AND generated_at < ?', (s, e))]
        for n in sorted(nodes):
            new = conn.execute('SELECT * FROM selftest_runs WHERE node_name = ? AND generated_at < ? ORDER BY id DESC '
                               'LIMIT 1', (n, e)).fetchone()
            old = conn.execute('SELECT * FROM selftest_runs WHERE node_name = ? AND generated_at < ? ORDER BY id DESC '
                               'LIMIT 1', (n, s)).fetchone()
            if not old:
                old = conn.execute('SELECT * FROM selftest_runs WHERE node_name = ? AND generated_at >= ? '
                                   'ORDER BY id LIMIT 1', (n, s)).fetchone()
            if not new or not old or new['id'] == old['id']:
                continue
            worse = [c for c in diff(_unpack(old['result']), _unpack(new['result'])) if c['worse']]
            if worse:
                out.append({'node': n, 'from': old['generated_at'], 'to': new['generated_at'],
                            'overall': new['overall'], 'worse': worse[:10], 'worse_count': len(worse)})
    return out


def nightly():
    """Self-test every infrastructure node (no neighbours), one at a time."""
    import gateway
    import node_selftest
    if not gateway.is_reachable():
        logger.info('Skipping nightly self-test: %s', gateway.unreachable_message())
        return 0
    done = 0
    for n in database.get_infrastructure_node_names():
        node = database.get_node(n)
        if not node or not node.get('is_active'):
            continue
        try:
            res = node_selftest.run(n, neighbours=False, trigger='nightly')
            if not res.get('error'):
                done += 1
        except Exception:
            logger.exception('nightly self-test of %s failed', n)
        if not gateway.is_reachable():
            break
    logger.info('Nightly self-test: %d infrastructure nodes', done)
    return done


def cleanup():
    ensure_tables()
    cutoff = (datetime.now() - timedelta(days=KEEP_DAYS)).strftime(TS_FMT)
    with database.get_connection() as conn:
        n = conn.execute('DELETE FROM selftest_runs WHERE generated_at < ?', (cutoff,)).rowcount
        conn.commit()
    return n


def install(scheduler):
    if not config.SELFTEST_NIGHTLY_ENABLED:
        return
    hh, mm = (int(x) for x in config.SELFTEST_NIGHTLY_TIME.split(':'))
    import official_time
    scheduler.add_job(nightly, 'cron', hour=hh, minute=mm, id='selftest_nightly', replace_existing=True,
                      max_instances=1, coalesce=True, misfire_grace_time=3600,
                      timezone=official_time.schedule_zone())
