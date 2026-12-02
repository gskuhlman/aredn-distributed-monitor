"""GET a node's sysinfo, coping with AREDN builds that dropped the old path.

AREDN nightlies from about 2026-12-01 (seen on 20261201-c3fb154b) no longer
serve `/cgi-bin/sysinfo.json` (404) and answer the same JSON, same query
parameters, at `/a/sysinfo`. Released 4.26.x still uses the old path, so we
try it first and fall back only on a 404.
"""
import requests

OLD_PATH = '/cgi-bin/sysinfo.json'
NEW_PATH = '/a/sysinfo'


def alternate_url(url):
    """The `/a/sysinfo` form of a `/cgi-bin/sysinfo.json` URL, else None."""
    return url.replace(OLD_PATH, NEW_PATH, 1) if OLD_PATH in url else None


def get(url, timeout, **kwargs):
    """requests.get(url), retried at /a/sysinfo when the old path is a 404."""
    resp = requests.get(url, timeout=timeout, **kwargs)
    alt = alternate_url(url) if resp.status_code == 404 else None
    if alt:
        retry = requests.get(alt, timeout=timeout, **kwargs)
        if retry.status_code != 404:
            return retry
    return resp
