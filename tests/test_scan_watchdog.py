"""Scan watchdog: automatic scans must never stop for good (2026-12-07: none from 12:33 to 18:54)."""

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest


@pytest.fixture
def wd(mesh, monkeypatch):
    import app as app_module
    import database
    booked, events = [], []
    monkeypatch.setattr(app_module, 'auto_scan_enabled', lambda: True)
    monkeypatch.setattr(app_module, 'get_poll_interval_seconds', lambda: 180)
    monkeypatch.setattr(app_module, 'schedule_next_network_scan', lambda delay_seconds=None: booked.append(delay_seconds))
    monkeypatch.setattr(database, 'log_event', lambda *a, **k: events.append(a[0]))
    state = {'job': None}
    monkeypatch.setattr(app_module.scheduler, 'get_job', lambda jid: state['job'])
    monkeypatch.setattr(app_module, 'scan_state', {'is_scanning': False, 'last_scan': None, 'last_result': None,
                                                   'last_scan_finished': datetime.now()})
    app_module._scan_watchdog_state['stuck_logged'] = False
    return SimpleNamespace(app=app_module, booked=booked, events=events, state=state)


def test_rearms_when_no_scan_booked(wd):
    assert wd.app.scan_watchdog() is None                      # just finished, next not booked yet
    wd.app.scan_state['last_scan_finished'] = datetime.now() - timedelta(minutes=30)
    assert wd.app.scan_watchdog() == 'rearmed' and wd.booked == [5] and wd.events == ['scan_rearmed']


def test_leaves_a_booked_scan_alone_until_long_overdue(wd):
    wd.app.scan_state['last_scan_finished'] = datetime.now() - timedelta(hours=2)
    wd.state['job'] = SimpleNamespace(next_run_time=datetime.now() + timedelta(minutes=2))
    assert wd.app.scan_watchdog() is None
    wd.state['job'] = SimpleNamespace(next_run_time=datetime.now() - timedelta(minutes=10))
    assert wd.app.scan_watchdog() == 'rearmed'


def test_long_scan_logged_once_not_restarted(wd):
    wd.app.scan_state.update(is_scanning=True, scan_started_at=datetime.now() - timedelta(hours=1))
    assert wd.app.scan_watchdog() == 'stuck' and wd.app.scan_watchdog() == 'stuck'
    assert wd.events == ['scan_stuck'] and wd.booked == []


def test_scan_job_has_own_worker_and_never_misfires(mesh, monkeypatch):
    import app as app_module
    added = {}
    monkeypatch.setattr(app_module, 'auto_scan_enabled', lambda: True)
    monkeypatch.setattr(app_module.scheduler, 'add_job', lambda fn, trigger, **kw: added.update(kw))
    app_module.schedule_next_network_scan(delay_seconds=1)
    assert added['executor'] == 'scan' and added['misfire_grace_time'] is None
    assert 'scan' in app_module.executors
