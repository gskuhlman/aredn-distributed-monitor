"""
Band edges: radios whose occupied channel runs past the edge of the amateur
allocation it sits in.

An AREDN node transmits under FCC Part 97 (amateur rules), and only inside an
amateur allocation. Outside one, the only way to transmit legally is as a
Part 15 device: certified hardware with its certified firmware, the Part 15
power limits and that band's rules (DFS radar detection in U-NII-2C, indoor
use or AFC coordination in 6 GHz). AREDN firmware is not certified for Part 15,
so any part of a channel past a ham band edge is unauthorised, even a few MHz.

The span is the channel's real edges: the radio's centre frequency (`center1`
from `iw dev` over SSH) +/- half the width. Without SSH data the span follows
AREDN's own rule (hardware.uc getChannelFrequencyRange): up to 20 MHz wide the
listed frequency is the centre; a 40 or 80 MHz block starts 10 MHz below the
listed (lowest 20 MHz) channel and runs upward: f - 10 to f + width - 10.

Used by the Spectrum page (note + list), the node page (RF Frequency row),
Mesh Health (one warning per radio, which the Status page's Warnings tile
counts) and the Status page's "Out of band" tile. Read-only.
"""

from datetime import datetime, timedelta

import database

RECENT_DAYS = 7

# US amateur allocations AREDN uses, with what sits just past each edge.
ALLOCATIONS = [
    {'band': '33 cm', 'low': 902.0, 'high': 928.0,
     'below': 'land mobile and paging (licensed)',
     'above': 'paging and fixed links (licensed)'},
    {'band': '13 cm', 'low': 2390.0, 'high': 2450.0,
     'below': 'aeronautical flight-test telemetry (licensed)',
     'above': '2.4 GHz WiFi/ISM (Part 15 devices only)'},
    {'band': '9 cm', 'low': 3300.0, 'high': 3500.0,
     'below': 'federal radar',
     'above': '5G / CBRS (licensed)'},
    {'band': '5 cm', 'low': 5650.0, 'high': 5925.0,
     'below': 'U-NII-2C WiFi (Part 15, DFS) and TDWR airport weather radar (5600-5650)',
     'above': 'U-NII-5 6 GHz WiFi 6E/7 (Part 15, indoor or AFC-coordinated) and licensed fixed microwave links'},
]

PART15_NOTE = ('Outside an amateur band an AREDN radio has no Part 97 privileges, and Part 15 only covers '
               'certified devices running their certified firmware within Part 15 power and band rules '
               '(DFS, indoor-only or AFC). AREDN firmware is not Part 15 certified, so every MHz of the '
               'channel must stay inside the ham band.')


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def allocation_of(freq):
    """The amateur allocation a frequency belongs to (nearest within 50 MHz of
    an edge, so a channel centred just outside still finds its band)."""
    if freq is None:
        return None
    for a in ALLOCATIONS:
        if a['low'] - 50 <= freq <= a['high'] + 50:
            return a
    return None


def true_span(freq, width, center1=None):
    """(low, high) MHz the channel really occupies."""
    freq = _num(freq)
    if freq is None:
        return None, None
    width = _num(width) or 20.0
    centre = _num(center1)
    if centre is not None:
        return centre - width / 2, centre + width / 2
    if width > 20:
        # AREDN (hardware.uc getChannelFrequencyRange): the listed channel is
        # the lowest 20 MHz of a 40/80 MHz block, which runs upward from it.
        return freq - 10.0, freq + width - 10.0
    return freq - width / 2, freq + width / 2


# AREDN (hardware.uc HT40_FIRST, radios.uc RULE_VALID): 5 GHz channels a
# 40 / 80 MHz block may start on (the listed, lowest 20 MHz channel).
FIRST_CHANNELS = {
    40: frozenset((36, 44, 52, 60, 100, 108, 116, 124, 132, 140, 149, 157, 165, 173, 184, 192)),
    80: frozenset((36, 52, 100, 116, 132, 149, 165)),
}


def valid_primary(freq, width):
    """Can AREDN set a `width` MHz channel listed at `freq`? Always true up to
    20 MHz and outside 5 GHz; 40 / 80 MHz must start on an 802.11 pair."""
    freq, width = _num(freq), _num(width) or 20.0
    if freq is None or width <= 20 or freq < 5000:
        return True
    allowed = FIRST_CHANNELS.get(int(width))
    ch = (freq - 5000) / 5
    return allowed is None or (ch == int(ch) and int(ch) in allowed)


def check_span(low, high, freq=None):
    """None when [low, high] sits inside its amateur band, else what sticks out."""
    if low is None or high is None:
        return None
    a = allocation_of(freq if freq is not None else (low + high) / 2)
    if a is None:
        return None
    below = max(0.0, a['low'] - low)
    above = max(0.0, high - a['high'])
    if not below and not above:
        return None
    parts = []
    if below:
        parts.append(f"{below:g} MHz below {a['low']:g} MHz, into {a['below']}")
    if above:
        parts.append(f"{above:g} MHz above {a['high']:g} MHz, into {a['above']}")
    return {'band': a['band'], 'band_low': a['low'], 'band_high': a['high'],
            'low': low, 'high': high, 'below_mhz': below, 'above_mhz': above,
            'over_mhz': below + above,
            'text': (f"Occupies {low:g}–{high:g} MHz: " + ' and '.join(parts)
                     + f". Outside the {a['band']} amateur band ({a['low']:g}–{a['high']:g} MHz).")}


def latest_centers(conn, names=None):
    """{node: (frequency, width, center1)} from the newest SSH radio sample of
    each node's mesh radio (the interface whose frequency is its RF channel)."""
    try:
        rows = conn.execute(
            'SELECT s.node_name, s.iface, s.frequency, s.width, s.center1 FROM ssh_radio_samples s '
            'JOIN (SELECT node_name, MAX(timestamp) t FROM ssh_radio_samples GROUP BY node_name) m '
            'ON m.node_name = s.node_name AND m.t = s.timestamp').fetchall()
    except Exception:
        return {}
    out = {}
    for r in rows:
        r = dict(r)
        if names is not None and r['node_name'] not in names:
            continue
        out.setdefault(r['node_name'], []).append((r['frequency'], r['width'], r['center1']))
    return out


def _center_for(samples, freq):
    """center1 of the sampled interface on `freq` (None when not sampled)."""
    for f, w, c in samples or []:
        if f is not None and freq is not None and abs(float(f) - float(freq)) < 0.5 and c:
            return float(c)
    return None


def center_of(name, freq):
    """Measured centre frequency of one node's radio on `freq` (None if unknown)."""
    if not name:
        return None
    try:
        with database.get_connection() as conn:
            rows = conn.execute(
                'SELECT frequency, width, center1 FROM ssh_radio_samples WHERE node_name = ? AND timestamp = '
                '(SELECT MAX(timestamp) FROM ssh_radio_samples WHERE node_name = ?)', (name, name)).fetchall()
    except Exception:
        return None
    return _center_for([tuple(r) for r in rows], freq)


def node_check(node, samples=None):
    """Band-edge result for one nodes-table row (None = fine / no radio)."""
    if (node.get('rf_status') or 'on') not in ('on',):
        return None
    freq = _num(node.get('rf_frequency'))
    if freq is None:
        return None
    width = _num(node.get('rf_chanbw'))
    low, high = true_span(freq, width, _center_for(samples, freq))
    res = check_span(low, high, freq)
    if res:
        res.update(name=node.get('name'), frequency=freq, chanbw=width or 20.0,
                   width_assumed=not width, channel=node.get('rf_channel'))
    return res


def _recent(node, now):
    if node.get('is_active') == 1:
        return True
    try:
        seen = datetime.strptime((node.get('last_seen') or '')[:19], '%Y-%m-%d %H:%M:%S')
    except ValueError:
        return False
    return now - seen <= timedelta(days=RECENT_DAYS)


def out_of_band(include_inactive=False, names=None):
    """Every radio (active or seen in the last RECENT_DAYS) whose channel runs
    past an amateur band edge, worst first."""
    now = datetime.now()
    with database.get_connection() as conn:
        infra = {r[0]: r[1] for r in conn.execute('SELECT node_name, site FROM infrastructure_nodes')}
        nodes = [dict(r) for r in conn.execute(
            'SELECT name, rf_frequency, rf_chanbw, rf_channel, rf_status, is_active, last_seen FROM nodes')]
        centers = latest_centers(conn)
    out = []
    for n in nodes:
        if names is not None and n['name'] not in names:
            continue
        if not include_inactive and not _recent(n, now):
            continue
        res = node_check(n, centers.get(n['name']))
        if res:
            res['is_infrastructure'] = n['name'] in infra
            res['site'] = infra.get(n['name'])
            res['active'] = n.get('is_active') == 1
            out.append(res)
    out.sort(key=lambda r: (-r['over_mhz'], r['name']))
    return out


def summary(include_inactive=False):
    radios = out_of_band(include_inactive=include_inactive)
    return {'radios': radios, 'count': len(radios),
            'allocations': ALLOCATIONS, 'note': PART15_NOTE}
