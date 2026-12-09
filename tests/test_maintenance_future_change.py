"""A maintenance window scheduled ahead with a change-log entry must not be
refused as 'in the future' (2026-12-08: Friday 16:00 window for two nodes)."""
from datetime import datetime, timedelta

import pytest

import change_log
import maintenance


def test_future_window_with_change_log(mesh):
    start = (datetime.now() + timedelta(days=3)).replace(second=0, microsecond=0)
    w = maintenance.create_window({'scope': 'nodes', 'nodes': ['a-node', 'b-node'],
                                   'start': start.strftime('%Y-%m-%d %H:%M'),
                                   'duration_minutes': 120, 'change_log': True,
                                   'note': 'swap radios'})
    assert w['change_id']
    change = change_log.get_change(w['change_id'])
    assert change['timestamp'].startswith(start.strftime('%Y-%m-%d %H:%M'))
    assert 'a-node, b-node' in change['description']
    # Editing the planned entry while resending its unchanged time still works.
    updated = change_log.update_change(w['change_id'], description='swap radios (rev 2)',
                                       timestamp=change['timestamp'])
    assert updated['description'] == 'swap radios (rev 2)'
    # Before/after compare on a change that hasn't happened yet doesn't fail.
    assert change_log.compare_change(w['change_id']) is not None


def test_manual_change_still_refuses_future(mesh):
    later = (datetime.now() + timedelta(days=3)).strftime('%Y-%m-%d %H:%M')
    with pytest.raises(ValueError, match='in the future'):
        change_log.add_change('a-node', 'oops', timestamp=later)
    c = change_log.add_change('a-node', 'ok')
    with pytest.raises(ValueError, match='in the future'):
        change_log.update_change(c['id'], timestamp=later)
