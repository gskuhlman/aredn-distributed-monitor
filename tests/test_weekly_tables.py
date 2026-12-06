"""Weekly report node list and RF link table (weekly_report._node_table, _rf_links)."""
from datetime import datetime, timedelta

import capacity
import database
import rollup
import weekly_report

TS = '%Y-%m-%d %H:%M:%S'


def test_node_list_and_rf_links(mesh):
    now = datetime.now().replace(second=0, microsecond=0)
    start = now - timedelta(days=7)
    mesh.node('w0aa-hub')
    rollup.ensure_tables()
    capacity.ensure_tables()
    with database.get_connection() as conn:
        for i in range(12):                     # a poll every 5 min, two failed in the middle
            t = (now - timedelta(minutes=5 * (12 - i))).strftime(TS)
            ok = i not in (4, 5)
            conn.execute('''INSERT INTO node_health_history (timestamp, node_name, reachable, response_ms, load1,
                            uptime_seconds) VALUES (?, ?, ?, ?, ?, ?)''',
                         (t, 'w0aa-hub', int(ok), 100 + (i if i < 4 else i - 2) if ok else None, 0.5 if ok else None, 300 * (i + 1) if ok else None))
        for h, (q, snr, n) in enumerate([(100, 30, 10), (70, 20, 30)]):
            conn.execute('''INSERT INTO link_history_hourly (hour, source_node, target_node, link_type, samples, quality_med,
                            snr_med, rev_snr_med, ping_avg_med, jitter_med, tx_bitrate_med, rx_bitrate_med)
                            VALUES (?, 'w0aa-hub', 'w0bb-ptp', 'RF', ?, ?, ?, 25, 3.0, 1.0, 26, 39)''',
                         ((now - timedelta(hours=3 - h)).strftime('%Y-%m-%d %H:00:00'), n, q, snr))
        conn.execute('''INSERT INTO link_history_hourly (hour, source_node, target_node, link_type, samples, quality_med)
                        VALUES (?, 'w0aa-hub', 'w0aa-ap', 'DtD', 5, 100)''', ((now - timedelta(hours=2)).strftime('%Y-%m-%d %H:00:00'),))
        for mbps, ok in ((20.0, 1), (30.0, 1), (None, 0)):
            conn.execute("INSERT INTO iperf_results (timestamp, source, target, kind, ok, mbps) VALUES (?, 'w0aa-hub', 'w0bb-ptp', 'queue', ?, ?)",
                         ((now - timedelta(hours=1)).strftime(TS), ok, mbps))
    nodes = weekly_report._node_table(start, now)
    hub = next(n for n in nodes if n['node'] == 'w0aa-hub')
    assert hub['avg_response_ms'] in (104, 105) and hub['avg_load'] == 0.5
    assert hub['uptime_pct'] is not None and hub['uptime_pct'] < 100 and hub['down_minutes'] > 0
    links = weekly_report._rf_links(start, now)
    assert [(l['source'], l['target']) for l in links] == [('w0aa-hub', 'w0bb-ptp')]     # RF only
    l = links[0]
    assert l['avg_quality'] == 78 and l['avg_snr'] == 22 and l['rev_snr'] == 25          # sample-weighted
    assert l['avg_ping_ms'] == 3.0 and l['jitter_ms'] == 1.0 and l['tx_mbps'] == 26 and l['rx_mbps'] == 39
    assert l['iperf_mbps'] == 25.0 and l['iperf_runs'] == 2
    text = weekly_report.render_text({'start': weekly_report._fmt(start), 'end': weekly_report._fmt(now),
                                      'headline': {'error': 'n/a'}, 'nodes': nodes, 'rf_links': links})
    assert 'Avg resp (ms)' in text and 'w0bb-ptp' in text and 'iperf' in text
    short = weekly_report.render_text({'start': 'a' * 10, 'end': 'b' * 16, 'headline': {'error': 'n/a'},
                                       'nodes': nodes, 'rf_links': links}, short=True)
    assert 'in the full report' in short and 'Avg resp' not in short
