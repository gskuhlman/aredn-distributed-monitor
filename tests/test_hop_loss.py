"""Lossy hop locator (hop_loss.py)."""
import gateway
import hop_loss
import rf_stats


def _h(name, loss, seg=None, node=True):
    h = {'name': name, 'node': name if node else None, 'monitor': None if loss is None else {'loss': loss, 'avg': 2}}
    if seg is not None:
        h.update(segment_tested=True, segment=None if seg == 'none' else {'loss': seg}, **{'from': 'prev'})
    return h


def test_monitor_loss_that_persists_names_the_segment():
    v = hop_loss.analyse([_h('gw', 0), _h('a', 0), _h('b', 30), _h('c', 25)])
    assert v['segment'] == ['a', 'b'] and v['basis'] == 'monitor' and v['status'] == 'marginal'


def test_loss_on_one_middle_hop_is_rate_limiting():
    v = hop_loss.analyse([_h('gw', 0), _h('a', 60), _h('b', 0), _h('c', 0)])
    assert v['status'] == 'pass' and v['segment'] is None


def test_segment_ping_wins():
    v = hop_loss.analyse([_h('gw', 0), _h('a', 0, seg=0), _h('b', 40, seg=60), _h('c', 40, seg=0)])
    assert v['basis'] == 'segment' and v['segment'] == ['prev', 'b'] and v['status'] == 'fail'


def test_locate_pings_hops_and_segments(mesh, monkeypatch):
    mesh.node('gwnode', ip='10.0.0.1')
    mesh.node('far', ip='10.0.0.2')
    monkeypatch.setattr(gateway, 'is_reachable', lambda: True)
    monkeypatch.setattr(rf_stats, 'ping_node', lambda ip, c, w: {'loss': 0 if ip != '10.0.0.2' else 20, 'avg': 3})
    seg = []
    monkeypatch.setattr(rf_stats, 'ping_via_aredn', lambda t, source_node_ip=None: seg.append((source_node_ip, t))
                        or {'loss': 20.0, 'avg': 4})
    r = hop_loss.locate('far', hops=[{'hop': 1, 'ip': '192.168.1.1'}, {'hop': 2, 'ip': '10.0.0.1'},
                                     {'hop': 3, 'ip': '10.0.0.2'}])
    assert seg == [('10.0.0.1', '10.0.0.2')]
    assert r['verdict']['segment'] == ['gwnode', 'far'] and r['verdict']['basis'] == 'segment'
