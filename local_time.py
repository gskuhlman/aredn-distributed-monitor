"""Local time labels. Every time the monitor stores and shows is local time
in the official network zone (official_time.py: the zone set on
OFFICIAL_TIME_NODE, W0GQ-COL-AC3; UTC since 2026-12-20). The zone's name and
standard / daylight abbreviations come from official_time; TIME_ZONE_NAME /
TIME_ZONE_ABBRS override them when set.
"""

import time
from datetime import datetime

import config
import official_time


def _abbrs():
    return config.TIME_ZONE_ABBRS or official_time.abbrs()


def _name():
    return config.TIME_ZONE_NAME or official_time.name()


def abbr(dt=None):
    """CST or CDT (the zone's abbreviation in force at `dt`, default now)."""
    std, dst = _abbrs()
    if dt is None:
        return dst if time.localtime().tm_isdst > 0 else std
    if isinstance(dt, str):
        try:
            dt = datetime.strptime(dt[:19].replace('T', ' '), '%Y-%m-%d %H:%M:%S' if len(dt) >= 19 else '%Y-%m-%d %H:%M')
        except ValueError:
            return std
    try:
        return dst if time.localtime(dt.timestamp()).tm_isdst > 0 else std
    except (OverflowError, OSError, ValueError):
        return std


def label(dt=None):
    """'Central time (CST)', or 'UTC' when the zone's name is its abbreviation."""
    a = abbr(dt)
    return a if _name() == a else f'{_name()} time ({a})'


def stamp(value, seconds=False):
    """'2026-11-10 13:20 CST' from a stored local timestamp string."""
    if not value:
        return value
    text = str(value)[:19 if seconds else 16]
    return f'{text} {abbr(str(value))}'


def template_globals():
    """For Jinja: tz_label ('Central time (CST)' / 'UTC'), tz_abbr, tz_name and
    tz_zone (the IANA zone, for static/js/official-time.js)."""
    return {'tz_label': label(), 'tz_abbr': abbr(), 'tz_name': _name(), 'tz_zone': official_time.zone()}
