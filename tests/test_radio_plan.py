"""Pending radio work tracker (radio_plan.py)."""
import database
import radio_plan as rp


def test_items_tick_off_when_the_node_matches(mesh):
    mesh.node('sq1', antenna_azimuth=135.0, antenna_height=2357498.0, lon=-91.6, rf_status='on',
              rf_frequency='5860', rf_chanbw=10.0)
    a = rp.add('sq1', 'azimuth', '43')
    h = rp.add('sq1', 'height', 'plausible')
    c = rp.add('sq1', 'channel', '5845/20')
    m = rp.add('sq1', 'manual', 'lower TX power')
    assert rp.check() == []
    with database.get_connection() as conn:
        conn.execute("UPDATE nodes SET antenna_azimuth = 45, antenna_height = 12, rf_frequency = '5845', "
                     "rf_chanbw = 20 WHERE name = 'sq1'")
        conn.commit()
    done = {r['id'] for r in rp.check()}
    assert done == {a, h, c}
    st = {r['id']: r['status'] for r in rp.items()}
    assert st[m] == 'open' and st[a] == 'done'
    assert rp.set_status(m, 'done') == 1
    with database.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM events WHERE event_type = 'radio_plan_done'").fetchone()[0] == 3


def test_evaluate_kinds():
    assert rp.evaluate({'kind': 'longitude', 'target': 'west'}, {'lon': 90.62})[0] is False
    assert rp.evaluate({'kind': 'longitude', 'target': 'west'}, {'lon': -90.62})[0] is True
    assert rp.evaluate({'kind': 'off', 'target': 'off'}, {'rf_status': 'off', 'is_active': 1})[0] is True
    assert rp.evaluate({'kind': 'off', 'target': 'off'}, None)[0] is True
    assert rp.evaluate({'kind': 'azimuth', 'target': '358'}, {'antenna_azimuth': 2})[0] is True
    assert rp.evaluate({'kind': 'manual', 'target': 'x'}, {})[0] is None


def test_seed_once(mesh):
    assert rp.seed() == len(rp.SEED)
    assert rp.seed() == 0
