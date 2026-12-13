# TODO: feature ideas

Ideas from a project review (2026-10-18), grounded in problems already found:
the MMC↔Collins one-way link, overlapping Collins sectors, near-far at kf9mt,
legacy-tunnel nodes that can't be reached, and overnight starting-node outages.

Recommended order: 2, 1, 3, 8, 7, 21.

## Where we left off (2026-12-06)

Last done (2026-12-06): owners self-test their own nodes (login); node page "Babel Route Costs"; one-time setup
links for user passwords (/account, admin); alert-ack and setup links use http://w0gsk-ubuntu.local.mesh:5000
(Notifications > Escalation "ack base URL"; 192.168.10.153 is home-LAN only); weekly report Nodes table (uptime %,
down min, avg resp, avg load) and RF links table (Q, SNR, rev SNR, ping, jitter, iperf, TX/RX Mbps); hygiene
"way to reach the owner" no longer counts a callsign (it belongs in the node name); per-service check settings
(#95, #96); push monitors (#97); per-user Discord alerts (#99); obsolete services removed after 30 days unseen
(not infrastructure) and an admin Delete button on Service Checks / Services & Devices. Before that: Round 8 (#139–145) and #155.

Loose ends to pick up:
- [ ] Try Admin > Download current database once while logged in as admin (gunzip, open in SQLite).
- [ ] The radio work section below still says "Diagnostics → Maintenance"; check where maintenance
      windows live now and fix the wording.
- [ ] E-mail From address is aredn-monitor@eiedn-app1.local.mesh; change it if a real domain is wanted.
- [ ] Roll out user logins (the user does this): on /account (admin) press "Setup link" for a callsign and send
      the link; the owner picks their own password (once, 14 days). Added 2026-12-06.
- [ ] Open in a browser (logged in) and check: node page self-test, cable ping chart, Babel Route Costs and
      Services "Check settings"; /account setup-link buttons and a /setup/<token> page; weekly report tables
      (Generate now: older reports have no tables).
- [ ] Five services answer HTTP 404 at their advertised link (2026-12-06): n0ywb-4 WeeWx, ke9fcx-nsm2 OfficePhone
      and MeshChat, kd9usw-rt Tower Cam #1, n0zjt-qth Weather (2 in alarm). Owners: fix the link, or set an
      expected status / keyword in Check settings if the service is fine.
- [x] Self-test login (2026-12-06, the user's call): stays behind the login. Owners log in with their callsign
      and test (and run the hop-loss check on) their own nodes; admins test any node (auth.node_denied).

Open items, by group: features on hold (2026-12-06, low return for now) #59, #61, #90, #91, #49;
need others or field work #47, #75, #84, #93; plus the pending radio work at the bottom.

## Top picks

- [x] 1. **Change log + before/after.** Record channel/power/antenna changes (from
      `radio_config_change` events or manual entry); show a link's LQ, SNR, noise and
      retries for 24 h before vs. after, side by side.
- [x] 2. **"Why is this node unreachable?" classifier.** Never resolves, legacy TUN
      tunnel route only, answers ping but not HTTP, not seen in more than 30 days, behind a supernode, or
      starting-node outage. Count only "really down" nodes as unreachable in Reports.
- [x] 3. **Area channel map.** Map with each radio colored by frequency, antenna beams
      as wedges, and lines between radios whose channels overlap and point at each other.
- [x] 4. **Channel planner.** Pick a site (or radios plus their clients) and get suggested
      channels using band edges, busy WiFi ranges, beams, guard bands, and clients that
      must follow their sector. Simulate the result before applying it.
- [x] 5. **Health score + "what changed?"** Score each node/link 0–100 over time;
      clicking a drop lists new neighbors, reboots, config changes, noise jumps, route
      changes and starting-node outages in that window.

## Troubleshooting checks

- [x] 6. **Hidden-node / airtime check per sector.** Clients that can't hear each other,
      combined with channel busy and retries; suggest RTS/CTS or fewer clients.
- [x] 7. **Noise-floor watch.** Noise (signal − SNR) per radio over time; alert on jumps
      of 5 dB or more; show the time-of-day pattern (WiFi follows when people are home).
- [x] 8. **One-way link alarm.** One end's LQ high and the other low, routing cost
      infinite, or one end knows the other only by MAC. Flag it continuously instead of
      only when someone runs a diagnosis.
- [x] 9. **Route-change log.** Periodic traceroute along key paths (starting node to
      each site, MMC↔COL↔EOC); record hop count and path; alert on detours.
- [x] 10. **Starting-node health page.** Outages, latency, DNS resolution time and lost
      scans, to separate problems with this PC or its uplink from problems on the mesh.
- [x] 11. **Power-cut advisor.** Predict receive levels at every neighbor after a
      proposed TX power cut, so nobody drops below the SNR they need. Never cut
      infrastructure power.
- [x] 12. **Firmware/settings drift report.** Mismatches in firmware, mode, SSID, width,
      distance setting and LQM settings, within a site and across each link.
- [x] 13. **Weather correlation.** Overlay NWS rain, temperature and wind on SNR/LQ
      (rain fade, ice, wind-shifted antennas).
- [x] 14. **Antenna aim check.** Compare each antenna's set azimuth with the bearings of
      the neighbors it hears best; flag misaims or unset azimuths.

## New ways to view the data

- [x] 15. **Heatmap, node × hour.** Colored by reachability or LQ; shows whole sites
      dropping together and nightly patterns.
- [x] 16. **Site neighbor matrix.** Every radio at a site against every radio it hears,
      with SNR/LQ per cell; one-way and lopsided pairs stand out.
- [x] 17. **Link swimlanes.** One bar per link, colored good/flapping/down over time,
      with reboots and config changes marked.
- [x] 18. **Path view.** Current and historical route between two nodes, each hop
      colored by link quality.
- [x] 19. **Site dashboard.** Per-site page (COL, MMC, EOC): radios, spectrum chart,
      clients per sector, uplink paths, node health.
- [x] 20. **Weakest-link / single-point-of-failure map.** Rank links whose loss splits
      the mesh, weighted by how many nodes are behind each one.

## Alerts and operations

- [x] 21. **Notifications.** Email, Discord, ntfy or APRS when an infrastructure node
      goes down, a sector loses a client, the starting node is lost, or a link score
      drops; respect maintenance windows.
- [x] 22. **Maintenance windows.** Planned work is excluded from reports and alarms.
- [x] 23. **Notes on nodes and links.** For example "tilted 2° on 10/20" or "call
      KF9MT first", shown in diagnoses and on charts.
- [x] 24. **Cleanup of stale and junk entries.** Exclude or delete nodes that never
      answer (k9lrd-home, the fake "10" node, `mac-…` placeholders). Exclude the
      kc0wkp-ar750 legacy TUN clients from scanning.
- [x] 25. **Weekly report.** Saved or emailed summary of the worst links, new problems,
      infrastructure verdicts and changes.

## Planning

- [x] 26. **Link budget + terrain.** Free-space loss, antenna gains, Fresnel zone and
      elevation data give a predicted SNR to compare with the measured SNR
      (obstructions, misaims).
- [x] 27. **Capacity view.** iPerf results with bit rate and channel busy give the spare
      capacity on each backbone link (MMC–COL, MMC–EOC).
- [x] 28. **Scheduled iPerf.** Overnight runs on key links, trended over time.

## Round 2 ideas (2026-10-20)

Grounded in what turned up since: a fake RF tracker named after a node whose radio is off,
a planner that gave different plans after each restart, 252 links aged out by one short scan,
and a channel plan that now has to be carried out by hand across three sites.

All built 2026-10-24 (see CLAUDE.md for each module). Not verified against live radios: the WiFi scan page path (#34; import works), alignment readings (#31) and service probes (#36) were only tested off the network.

### Carrying out changes

- [x] 29. **Plan rollout tracker.** Turn a planner plan into an ordered checklist (clients before
      their sector, backbones last), tick each step off automatically when the scanner sees the
      radio on its new channel, and flag a link that hasn't come back within N minutes.
- [x] 30. **Automatic before/after verdict.** 24 h after a `frequency_change` or channel change-log
      entry, run the Changes comparison by itself and send "better / worse / same" per link
      (notification + weekly report).
- [x] 31. **Antenna alignment mode.** Phone-friendly page that polls one radio's LQM every 1–2 s
      and shows SNR/signal to a chosen peer as a big number, bar and tone, with the best value
      seen, for tower work.
- [x] 32. **Field mode / PWA.** Installable, phone-sized Map + node pages that work from the
      offline maps and the last data when the laptop has no internet.

### Troubleshooting checks

- [x] 33. **Ghost tracker check.** RF trackers that can't be what they claim: named after a node
      whose radio is off, a node cabled to the radio, LQM distance far from the coordinates, or one
      MAC under two names. List them (Mesh Health) and leave them out of every RF check.
- [x] 34. **WiFi survey at the sites.** Use the nodes' own WiFi scan (where the firmware exposes it)
      on a schedule to record non-mesh access points per channel near COL/MMC/EOC, and feed
      that into the planner's noise cost instead of the fixed UNII-3/UNII-4 guesses.
- [x] 35. **Babel cost view.** Read Babel neighbour costs/metrics from the nodes and show where
      routing prefers a tunnel or a long detour over an RF path that looks fine.
- [x] 36. **Service checks.** Probe the services nodes advertise (web pages, PBX, cameras,
      Winlink) and alert when one stops answering while its node is still up.
- [x] 37. **Node hygiene score.** Per node: location set and plausible, antenna/azimuth set,
      firmware current, description, contact; a "fix these" list for each owner.

### New ways to view the data

- [x] 38. **Map playback.** Time slider on the Map page replaying links, colors and outages over a
      chosen window (from link_state_log), to see how an event spread.
- [x] 39. **Map overlays.** Toggle SNR/quality coloring, SPOF links, Route Watch paths and channel
      conflicts on the Map page; click a node for "what loses connectivity if this goes down".
- [x] 40. **Spectrum waterfall per site.** Channel occupancy and measured noise per 5 MHz slot over
      time at each site, with planned changes marked.

### Operations and robustness

- [x] 41. **Test suite.** pytest with a small fixture database: scan guards (seed degraded, short
      scan aging), planner determinism and plan quality, pair diagnosis (wired pair, radio off),
      unreachable classifier, reports. Run before each commit.
- [x] 42. **Login for changes.** The UI has no authentication: anyone on the LAN can delete nodes,
      schedule maintenance or send the weekly report. Read-only by default, a password (or
      reverse-proxy auth) for actions.
- [x] 43. **Database care page.** Size per table, growth per day, retention settings, VACUUM, and a
      nightly backup of the SQLite file (keep N copies).
- [x] 44. **Distributed status.** Build the multi-collector status rules from CLAUDE.md (UP /
      LOCALLY_UNREACHABLE / PARTITIONED / STALE / DOWN_CONFIRMED) from CouchDB observations, and a
      second collector to test it.
- [x] 45. **New node welcome.** When a node appears for the first time: notify, show its hygiene
      checklist (#37), suggest a channel from the planner for its site, and mark it to watch for
      a week.
- [x] 46. **Club report export.** One-page PDF/printable summary (map, health, changes made, what's
      next) for meetings.

## Round 3 ideas (2026-10-24)

Grounded in what turned up while building Round 2: link_history is 80% of the database and grows
about 15 MB a day, one collector can only ever say UP / STALE, three Round 2 features have never
met a live radio, and alarms for one root cause (the starting node, a site losing power) still
arrive as many separate events.

### Verify and harden

- [ ] 47. **Live check of Round 2 radio features.** With the operator present: find which WiFi scan
      page the firmware offers (#34), watch alignment readings update during a real adjustment
      (#31), and confirm service probes against a few known services (#36). Fix what differs.
- [x] 48. **History rollup.** Keep raw link_history scan samples for 7 days, then hourly
      aggregates (median/p10/p90 SNR, LQ, counters) for the rest of the retention, so the database
      stops growing ~15 MB/day and old Reports windows load faster.
      *Built with 30 days of raw scan samples (`LINK_HISTORY_RAW_DAYS`), then hourly rollups kept 400 days (rollup.py).*
- [ ] 49. *(On hold 2026-12-06: not enough return for now.)* **Second collector kit.** A setup page and script for another PC: `COLLECTOR_ID`,
      `COUCH_URL`, CouchDB replication check, clock skew check, and a "collectors agree?" view, so
      distributed status (#44) can say LOCALLY_UNREACHABLE / PARTITIONED / DOWN_CONFIRMED for real.
- [x] 50. **Audit log.** Who did what and when: deletes, excludes, maintenance, rollouts,
      settings, password changes, with the client address and (once logged in) the session.

### Smarter alarms

- [x] 51. **Incident grouping.** Fold events that share one cause into one incident with a root
      cause and a timeline: starting node lost, a site where every radio dropped at once, a
      backbone link whose loss cut off the nodes behind it (spof). One notification per incident.
- [x] 52. **Site power outage detection.** All radios at a site unreachable together, then all
      back with uptime reset = power, not RF. Say so in the alarm and in the weekly report.
- [x] 53. **Slow degradation watch.** Per RF link direction, the 30-day SNR/LQ trend and the gap
      to the link budget prediction (#26); flag links slipping a few dB per month (antenna
      moving, corrosion, foliage) before they fail.
- [x] 54. **Storm warning.** Use the NWS forecast with the measured rain fade per link (#13):
      "heavy rain expected at 18:00; these 3 links lost 6+ dB in the last rain".
- [x] 55. **Notification acknowledgement.** Ack an alert from the page or a link in the message;
      unacknowledged critical alerts repeat or escalate to a second channel after N minutes.

### Troubleshooting

- [x] 56. **Noise source finder.** When noise jumps on several directional radios at about the
      same time, intersect their antenna beams on the Channel Map to point at the likely
      interference area.
- [x] 57. **Tunnel health.** Per tunnel (legacy and WireGuard): up time, flaps, latency, which
      nodes reach the mesh only through it, and what loses the mesh if the internet goes down.
- [x] 58. **Firmware upgrade planner.** Order upgrades far ends first so no node loses its path
      mid-upgrade, tracked like a rollout (#29) and ticked off when the scanner sees the new
      version. *Built: see #120.*

### For the club

- [ ] 59. *(On hold 2026-12-06: not enough return for now.)* **"Can I reach the mesh from here?"** Enter an address or click the map: nearest sites in
      view, predicted signal per sector from the link budget and terrain, suggested antenna and
      aim bearing. For new members.
- [x] 60. **Served-agency status board.** Big tiles for the EOC, hospital and other served
      agencies: their nodes and services, path health to them, uptime this month. For use during
      an activation.
- [ ] 61. *(On hold 2026-12-06: not enough return for now.)* **Prometheus / Grafana export.** Read-only `/metrics` (node up, link SNR/LQ, noise, scan
      duration) with an optional token, for anyone who already runs Grafana.
- [x] 62. **Global search.** One box in the header for node, site, MAC, IP, callsign or service
      that jumps to the right page.
      *Built: search.py + /api/search and global-search.js on every page with a header ("/" to focus);
      also LAN devices and phones. A callsign opens the Nodes list filtered to it (`?nodes-search=`).*

## Round 4 ideas (2026-10-25)

From the W0GSK Grafana dashboard (AREDN's built-in Prometheus exporter, `/cgi-bin/metrics`,
firmware 3.24.4.0+), other mesh/WISP tools (MeshMap, Freifunk meshviewer, UISP, LibreNMS) and what
the Spectrum page showed. sysinfo.json only gives free memory (`sysinfo.freememory`, KB, now
captured); the metrics page has everything else, at ~60 KB a poll. Our own polling stays; these add to it.

### Node health from the metrics page

- [x] 63. **Prometheus details on the node page.** Keep our own polling as it is; add a section
      to the node page that pulls extra details for that node from W0GSK's Prometheus (behind the
      Grafana at w0gsk-ubuntu:3125, which already scrapes `/cgi-bin/metrics`): memory total and
      used, CPU, flash, conntrack, per-interface traffic, per-station MCS. Read on demand when the
      page opens; nothing replaces the scanner's data, and the page still works when Prometheus
      is unreachable.
- [x] 64. **Full node health.** Total RAM and % used, CPU busy, root filesystem free, conntrack
      entries vs limit, process count and file descriptors, on the node page and in Mesh Health
      (low memory, conntrack near full, flash nearly full, CPU pegged).
      *Built from Prometheus: node page tiles and Mesh Health `resources`. conntrack and file descriptors are not in the exporter, so they are listed as unavailable.*
- [x] 65. **Traffic per interface.** wlan0 / eth / DtD / tunnel bytes and packets per second,
      drops, errors, FIFO and frame errors; "busiest radios" ranking. Shown in Capacity next to
      the LQM packet estimate, not instead of it: the estimate covers every RF link from our own
      polls, the measured traffic covers what Prometheus scrapes, and the two together show when
      the estimate is off.
- [x] 66. **Per-station MCS and signal.** `node_wifi_station_*` transmit/receive MCS, rate, signal
      and noise per client: an MCS chart per link next to SNR, and an alarm when MCS falls while
      SNR holds (interference, not path loss) -- exactly the COL<->MMC 7.2 Mbps case.
      *Built: RF Stats "MCS, rate & LQM ping", `mcs_drop` alarm, and Mesh Health `mcs` for links stuck at a low MCS with good SNR.*
- [x] 67. **LQM ping success and quality** (`node_lqm_tracker_ping_*`) per link in RF Stats and
      Link Health, alongside our own pings.
- [x] 68. **Babel route and neighbour counts over time** (`node_arednlink_neighbors_count_total`,
      routes): a sudden route-count drop flags a partition before nodes go unreachable.

### Seeing the network

- [x] 69. **Link potential plot (UISP style).** Every RF link as a dot: distance across, SNR or
      capacity up, coloured by measured / theoretical capacity from the link budget. Links far
      below the curve are the ones to re-aim or re-channel.
      *Built: Diagnostics "Link Potential" (PHY rate vs what the SNR supports; iPerf only as a fallback).*
- [x] 70. **Spectrum history.** The Spectrum page over time: replay WiFi surveys and our channel
      changes per site, and "what changed since the last scan" per slot.
- [x] 71. **Scan reminders.** Spectrum rows marked "not scanned" or older than 14 days get a
      to-do (radio, why, how long the link drops), and a "scan all sector radios tonight" job for
      infrastructure when WiFi survey is enabled.
- [x] 72. **Embeddable panels.** Like meshviewer's nodeInfos: per-node and per-site image/iframe
      URLs (or links into Grafana) so the club website or a Grafana dashboard can show our charts.
      *Built: /embed/node/<name>, /embed/site/<code> and badge.svg for each.*

### Alarms

- [x] 73. **Per-link alerts on PtMP sectors.** Alert rules that target one client link of a sector
      (SNR, MCS, capacity, flaps), not just the whole radio -- the gap LibreNMS/SolarWinds users
      hit with multipoint radios.
- [x] 74. **Resource alarms.** Memory low / falling for days (leak before a reboot), conntrack near
      limit, root FS full, using the metrics from #64.
      *Built: memory low / leak trend, flash, /tmp, CPU (prom_watch.py). No conntrack metric to alarm on.*

## Round 5 ideas (2026-11-09, from MeshWatch at meshwatch.hosted-by.me)

MeshWatch (v3.3.0) runs on ct-meshwatch behind kd0cgn-prox; its PyCams viewer (port 15001)
pulls the RTSP camera streams seen crossing the MMC tunnel.

- [ ] 75. **MeshWatch as a second collector.** It sees the mesh from kd0cgn-prox's side; feed its
      node view into distributed_status (UP / LOCALLY_UNREACHABLE / DOWN_CONFIRMED). Needs a
      readable API and the owner's agreement.
- [x] 76. **24 h reachability tape per node.** One slot per poll (heard / degraded / missed) on
      the Nodes list and node page, grouped by callsign, "N of M on the air" headline.
- [x] 77. **Wall display for an operations room.** 1080p page: every node as a tile with its tape,
      needs attention, activity, offline mesh plot; live indicator red when data stops, full
      screen with F, wake lock, reloads itself after an update.
      *Built: /wall (agency tiles, ticker, located mesh plot, 24 h tape, storm banner); every node as its own tile was left out in favour of the tape rows.*
- [x] 78. **Continuous call quality per node.** Jitter (ping mdev) and E-model MOS from each poll,
      alerts at jitter > 20 / 50 ms and MOS <= 3.6 / 3.1; pairs with Route Watch flapping.
- [x] 79. **Asterisk PBX status over SSH.** Active calls, registered vs unreachable peers
      (`core show channels concise`, `pjsip show endpoints`), alert when a phone drops off.
      *Built: pbx_status.py, "PBX Status" on VoIP & Phones (PBX list is a setting edited there; key login only,
      fixed read-only `asterisk -rx` script, chan_sip peers too). `pbx_phone_unregistered` / `pbx_unreachable`
      after 2 checks in a row, only for phones that have registered before. Needs the monitor's public key in
      the PBX user's authorized_keys; not yet tried against a live PBX.*
- [x] 80. **Interface traffic history.** Store per-interface counters (tunnel, WAN, DtD) from the
      SSH fast runs and chart 1 h .. 7 d, e.g. how much went over the MMC tunnel this week.
- [x] 81. **Services catalog and devices.** Every advertised service grouped by category
      (cameras, weather, phones, Winlink, chat, time), "new today" badge, services that left
      listed for a week; devices = hosts plugged into each node.
- [x] 82. **Tunnel dependency.** RF native vs needs a tunnel vs off air summary (spof with tunnels
      removed), plus an alert when a node loses its last RF path.
- [x] 83. **Smaller ones.** "Stored" state for retired nodes (not counted as down); "polled 5 min
      ago, next in 4" in the header; CSV export of the node list; long-term rollups (monthly
      kept forever); in-app "What changed" release notes; audit log of who changed what. *Built: see #121.*
- [ ] 84. **Cross-check MeshWatch's findings.** w0gq-col-rkt-w 86 failed TX/min and
      w0gq-col-sq-2mmc 61/min; KD0CGN nodes with 25-40 ms jitter (route flapping?).

## Round 6 ideas (2026-11-09, from NM5PB's CommDeck at meshnoc-nm5pb-lin01.local.mesh)

CommDeck runs on NM5PB-VM: workstation (map, inventory by Babel metric, iperf3 box, services,
attached devices), Link Health map, Log Viewer (syslog), Incidents, Changes, Alignment (login).

- [x] 85. **Central syslog receiver.** Nodes send AREDN "Remote logging" (UDP 514) to us; log page
      with node / level / service filters, WireGuard / Network / Auth / Kernel chips, collapse
      duplicates, saved views, event-rate chart, CSV export. Today we only read logread over SSH daily.
      *Built: Node Logs page fed by the SSH logread snapshots now; the UDP receiver exists but is off (`SYSLOG_ENABLED`) until nodes are pointed at this PC, since they send to NM5PB today.*
- [x] 86. **Incidents.** An investigation record: symptoms, suspected cause, current action,
      owner contacted, resolution, status open / monitoring / resolved / closed, timeline, linked
      changes and notes (e.g. their INC-2026-0001 Collins South / KF9MT location, = our TODO).
- [x] 87. **Suppressions with a review date.** Muting an alert for a node/link needs a reason and
      a review date; "review overdue" banner when it passes (their CHG-2026-0001).
- [x] 88. **Tunnel health.** Measured RTT and loss per tunnel, a tunnel-health % next to RF link
      health, "tunnel health degraded" per pair (they flag KD0CGN-Prox -- W0GQ-MMC-AC2), and
      dependency lines: "25 nodes, 32 services depend on this tunnel".
- [x] 89. **Live insight ticker.** A scrolling line of the newest findings (high loss, low SNR
      unchanged for 1 h, tunnel degraded, dependencies) for the Status page or wall (#77).
- [ ] 90. *(On hold 2026-12-06: not enough return for now.)* **Weather radar overlay on the map** (RainViewer tiles) to set beside rain fade (#weather).
- [ ] 91. *(On hold 2026-12-06: not enough return for now.)* **Quick iperf3 box** on the home page: pick two nodes, TCP/UDP, Run test, last result
      and history (we have iPerf in Links; this is just faster to reach).
- [x] 92. **Our SSH collector in their syslog.** NM5PB's log viewer (all W0GQ nodes already send
      syslog to nm5pb-lin01, 10.246.137.98:514) shows this PC (10.42.92.116) logging in to every
      infrastructure radio every 15 min (3 dropbear lines each), sometimes "Connection reset by
      peer". On W0GQ-COL-RKT-S every run also logs "ath10k_pci: failed to request fw stats: -145"
      (timeout): stop reading fw_stats on a radio once it times out there (Collins South has
      "ath10k mesh unresponsive" resets, their INC-2026-0001), and close sessions cleanly.
      *Built: a backed-off radio's fw_stats is retried once a week on a slow run (`SSH_FW_STATS_RETRY_DAYS`),
      not on every daily slow run; sessions already ended with `exit` (dropbear logs "Disconnect
      received"), and on SIGTERM (docker stop) the app now starts no new session and lets the open
      one finish before exiting.*
- [x] 93. **Read NM5PB's log collector instead of running our own** (#85), if it has an API and
      NM5PB agrees. Seen there now: KD0CGN-Prox (starting node) babeld "kernel_route(ADD):
      Operation not permitted" for 192.168.1.214/32 x191 in 3 h; KF0JCL-QTH lan_monitor ucode
      exception (services.uc:259) every 2 min and a LAN WiFi client re-joining 78 times;
      W0GQ-MMC-AC2 firewall reload on each guest-WiFi reconnect.
      *Built: CommDeck's open `/api/ops/logs` (newest 2000 lines, all nodes, ~7 h) is read every
      `COMMDECK_LOGS_MINUTES` (5) into Node Logs as source 'commdeck'; level guessed from the words.*

## Round 7 ideas (2026-11-15, from Uptime Kuma)

Four Uptime Kuma instances are on the mesh (KE0UZC, N6LKA, N3FUD and one unnamed); only KE0UZC's
has a public page, so these come from Kuma's feature set compared with ours. Recurring maintenance,
reading the other Kuma pages and certificate expiry were dropped. Already covered: notifications with repeat /
escalation, maintenance windows, public status page + badges, silence / ignore, starting-node DNS.

- [x] 94. **Service check history.** Store each probe (ok, ms, error) like phone_pings; per service
      a Kuma-style heartbeat bar (last 50 checks), response-time chart, uptime 24 h / 30 d / 1 y.
      *Built: `service_probes` (every probe, node up or not, kept `HISTORY_RETENTION_HOURS`) and
      `service_check_daily` (400 days, for 1 y); `GET /api/services/history`; bar + uptime on the node
      page Services table and Status → Service Checks, click for the response-time chart (24 h / 7 d /
      30 d) and the failed checks. Checks while the node was down are grey and not counted.*
- [x] 95. **Keyword / status checks for web services.** Per service: expected text on the page (or
      absent), expected HTTP status, follow redirects. A page that answers "404" or an error page
      counts as up today unless the status is >= 400 (n0ywb-4-CAM1 returns 404 at its advertised link).
      *Built 2026-12-06: node page Services "Check settings": expected status ("200", "200,301", "2xx",
      "200-299"), keyword on / not on the page (case ignored), follow redirects, Test now.*
- [x] 96. **Per-service check settings.** Interval, failures before alarm, retry interval while
      failing (Kuma checks faster once a monitor fails, so an outage is confirmed sooner).
      Today SERVICE_CHECK_INTERVAL_MINUTES / SERVICE_CHECK_FAILS apply to every service.
      *Built 2026-12-06: same form; the job ticks every minute and checks what is due; while failing a
      service is rechecked every 5 min by default (SERVICE_CHECK_RETRY_MINUTES), so the alarm comes 5 min
      after the first failed check instead of 15. Admins or the node owner.*
- [x] 97. **Push (heartbeat) monitors.** A URL a device or script calls every N minutes
      (repeater controller, battery / solar monitor, a backup job, a Pi behind a node); alarm when
      the calls stop. Covers things we can't probe (behind NAT, outbound-only, off-mesh).
      *Built 2026-12-06: Status "Push Monitors": name, optional node, interval + grace; secret URL
      /push/<token> (?status=down&msg=… alarms at once); alarm `push_down` / `push_restored` to the owner
      and the Notifications rules; admins or the node's owner manage them.*
- [x] 99. **More notification channels.** Telegram, Pushover, Gotify, Matrix, SMS gateway, or
      Apprise (one library, ~90 services). We have email, Discord, ntfy and webhook.
      *Done 2026-12-06 as the user chose: Discord only, per user (account page "Discord webhook", next to
      e-mail and ntfy). Telegram, Pushover, Gotify, Matrix and Apprise were skipped.*
- [x] 101. **Status page notes.** A pinned operator message on the club status page and /wall
      ("Collins tower work Saturday 9-12"), separate from maintenance windows; Kuma calls these
      incidents on a status page.
      *Built: status_notes.py; "Status notes" on the Status page (admins add / remove, start and end time,
      Notice / Important), shown as a banner there, on /wall and in the club status page notices.*
- [x] 103. **Dependency groups.** Kuma's monitor groups: a group is down when its children are.
      For us: alerts for services and phones behind a node that is down are already held; extend it
      so a site's nodes behind one failed backbone link raise one alarm, not one per node.
      *Already there: incidents.py `cutoff` (nodes down behind one bridge link -> one incident, member
      events held) and `site_outage`; the new per-user alerts (#104) go through the same suppression.*
- [x] 104. **Accounts and alerts to people.** A user per node callsign (user id = callsign, no
      password until an admin sets one); log in with callsign + password; admins grant admin power.
      Each service alerts its node owner by default; users turn their own on/off, admins anyone's.
      Infrastructure team members get alerts for infrastructure nodes by group and severity. E-mail
      (operator's SMTP) and ntfy per user, through notify.py's pipeline per user.
      *Built: users.py, user_alerts.py, /account page, "Alerts go to" on the node page Services table.*

## Round 8 ideas (2026-12-05, from the first self-test runs)

- [x] 139. **Self-test history and "what changed".** Store every run; show which results changed since the
      node's last run (e.g. link.snr pass -> fail).
- [x] 140. **Mesh-wide self-test grid.** Nightly self-test of infrastructure nodes; a page with each node's
      pass / marginal / fail counts; changes in the weekly report.
- [x] 141. **Self-test catalog page.** Every test with its group, scope and where its rule was learned.
- [x] 142. **More read-only self-test checks.** Ethernet speed / duplex / CRC growth, tunnel state, service
      checks of the node's services, distance setting vs real link distance.
- [x] 143. **Lossy hop locator.** Traceroute, then ping each hop from the monitor and each segment from the
      hop node's own ping page, to find where packets are lost (monitor -> COL showed 20–40% loss).
- [x] 144. **Cable link alarm.** Event + notification when a cabled (DtD) link loses packets or answers slowly
      in two rounds in a row, from the 5-minute cable pings.
- [x] 145. **Pending radio work ticks itself off.** The planned settings below as tracked items, marked done
      when the node reports them; shown in the self-test and on the self-test page.

## Round 9 ideas (2026-12-13, from NM5PB's CommDeck syslog review of 2026-12-12)

Three problems Pete (NM5PB) found in the node logs that the monitor was not watching. We already pull
these lines from CommDeck (syslog_messages, source 'commdeck'); none of them matches LOG_PATTERNS.

- [ ] 156. **Babel route install failures.** Count `babeld ... kernel_route(ADD): Operation not permitted`
      (and the `install_route(...)` line before it) per node per hour; event + Mesh Health finding when a
      node logs more than a threshold (KD0CGN-Prox: ~1,100-1,200 a day since at least 2026-11-30, 7,300 in
      7 days, nearly all of its log). Show which routes fail (the install_route line has the prefix).
      Self-test candidate (`sys.routing`), ask first.
- [ ] 157. **Node web server broken pipes (uhttpd/socat).** Count `socat ... E write(...): Broken pipe` and
      `W ... only wrote N bytes` per node per hour; put them beside the Prometheus scrape duration / failed
      scrapes for that node (a client hanging up on a slow /cgi-bin/metrics page). Alert on bursts.
      Baseline: W0GQ-EOC-PB5AC-2MMC 12 in the day before the 2026-12-12 Prometheus change (15 s / 10 s ->
      60 s / 20 s), 2 in the 19 h after; 56 lines on 12 nodes in 7 days.
- [ ] 158. **AREDN script (ucode) exceptions.** Watch for `Failed to parse JSON string` from
      `/usr/local/bin/metrics/lqm.uc` (reads /tmp/lqm.info while AREDN rewrites it; 13 on 7 nodes in 7 days)
      and other ucode `Exception:` lines with their file and line. Same mechanism also catches
      kf0jcl-qth's lan_monitor services.uc:259 exception (~680 a day, task restarted each time).

- [ ] 159. **Ethernet port flapping (syslog).** Count `Network device 'lanN' link is down` per node and port
      per hour; marginal above ~20 a day, fail above ~10 an hour. Covers every CommDeck node, not only SSH
      ones. Would have caught ka0ies-hap3-1 lan3 (~10,250 in 7 days, 1,500-2,500 a day) and
      kd0cgn-prt02-ac2 lan3 (240 in 3 h). Rule on top of #163.
- [ ] 160. **WiFi client churn on a node's LAN access point.** hostapd connects and "deauthenticated due to
      inactivity" per client MAC per day. kf0jcl-qth: one client (9c:13:9e:9f:b7:4c) ~570 a day. Rule on
      top of #163.
- [ ] 161. **AREDN radio self-restarts.** `manager.wireless_monitor resetNetwork` reasons other than
      daily-restart: `unresponsive` (a neighbour stopped answering), `zero-hard` / `zero-soft` (no neighbours).
      w0gq-col-rkt-w 6 and kf0jcl-qth-litebeam5ac 5 (the West <-> kf0jcl problem), w0gq-col-rkt-n 19 in 7 days.
      Rule on top of #163.
- [ ] 162. **"Someone worked on this node" in the change log.** Root password logins, `- shutdown -` and
      reboots from syslog -> one change-log entry per work session (Kraig on MMC<->COL 2026-12-11
      15:55-16:23; on Prox and the prt nodes 2026-12-12 16:15-21:37). Rule on top of #163.
- [x] 163. **Syslog review (automatic version of the 2026-12-13 manual review).** Turn every line into a
      template (numbers, MACs, IPs, hex -> placeholders), count per node per hour, and flag: **serious**
      (kernel WARNING / cut here, oops, out of memory, script Exception), **new** (a message type the node or
      the mesh never logged before), **spike** (10x its usual rate), **constant** (hundreds a day). Seeded
      benign list + mute button (mesh-wide or one node). Page Checks > Syslog, a self-test check, blind spots
      (infrastructure nodes with no log). Later: weekly report section and notifications. #156-#162 become
      named rules on top of it. *Built 2026-12-13: syslog_review.py, Checks > Syslog, self-test sys.logreview;
      weekly report section and notifications still to do.*

## Done 2026-11-30 to 2026-12-05

- [x] 146. **Data dictionary in every backup and download**, plus a schema.md download on Admin.
- [x] 147. **Permanent nodes stay in view** with "+ neighbours"; hygiene: built-in antennas pass azimuth /
      antenna, any set height counts.
- [x] 148. **On the Air arrows** (up / sideways / down from the last two scans) on Status and the wall;
      Status refreshes each minute; "Pop-up alerts for" setting.
- [x] 149. **Analyst notes** (admin Markdown about the mesh, in every backup); the Account page says why a
      password wasn't saved.
- [x] 150. **Agency board and wall: uptime last month** under this month.
- [x] 151. **Nightly firmware support:** sysinfo read at /a/sysinfo when /cgi-bin/sysinfo.json is 404; poll
      not-routable RF/DtD neighbours that answered recently.
- [x] 152. **Last ping and last SSH** per node on the node page, links table, On the Air and the wall, red when
      stale.
- [x] 153. **Mesh Health: one finding per node pair** with all its causes listed under it; SNR imbalance
      names the other radio.
- [x] 154. **Node page cable-only note** in place of empty radio link charts.
- [x] 155. **Full self-test and cable link pings.** Node page "Run full self-test" (37 read-only tests on the
      node, its links and neighbours, pass / marginal / fail with fixes and "learned" tags); the router end
      pings each cabled neighbour every 5 minutes (Cable Link Ping chart); monitor traceroute works with
      inetutils (no -n); cabled pairs no longer flagged for different channels.

## Done since Round 7 (2026-11-15)

- [x] 105. **Node owners silence their own services.** Logged in with their callsign, an owner can
      Silence / Enable services on their own nodes (node page, Services & Devices); Ignore stays
      admin-only, and an owner can't re-enable something an admin ignored.
- [x] 106. **User names and the club roster.** `users.name` (shown and filterable in the admin
      Users table, editable on /account); the club's members loaded with name, e-mail and admin
      flag (data in the database only, not in the repo). Passwords still to be set by an admin.
- [x] 107. **Backup download.** Admin-only Download button per backup on the Database page;
      each download is logged with who took it.
- [x] 108. **Wall display map.** The Mesh panel draws on the Channel Map base map (offline +
      online tiles), fitted to the main cluster; the SVG plot stays as the fallback.
- [x] 109. **Changes page Refresh.** Refresh (reload + re-filter) where Add change was; Add change
      moved to the right end of the header.
- [x] 110. **Reports fixes.** Starting-node DNS on its own axis (it was real but ~0.7 ms, so it lay
      on zero); the VoIP section lists every pinged phone (reachable %, ms, jitter, loss) as well
      as call tests and sessions.
- [x] 111. **Weekly report: site uptime and services.** Per infrastructure site: site up % from
      site-outage incidents, outages and minutes down, radio uptime average / worst, reboots.
      Services: how many answered every check while their node was up, and the ones that missed.
- [x] 112. **Weekly report: node hygiene.** Average score with the change since the last report,
      most common fixes, owners to nudge, and the action items for every node grouped by owner
      (short chat version: lowest scores only).
- [x] 113. **Spectrum: who else uses these frequencies.** Reference list of US allocations near the
      AREDN bands (ham, WiFi / U-NII, ISM, radars, cellular / CBRS, C-V2X, drone video, satellite,
      fixed links) with a shares-with-ham column, lanes over the chart's range, kind filters, and
      WiFi / AREDN channel tables. *Check against current FCC rules, especially 3.4 GHz and 5.9 GHz.*
- [x] 114. **Spectrum: WiFi scan results.** The Channel Planning scan results also at the bottom
      of the Spectrum page (`WifiScans.copy('sp-ws-', 'spectrum')`).
- [x] 115. **Page menu on small screens.** The drop-down fits the window (fixed under the button,
      scrolls inside) and becomes a wrapping grid on narrow screens, so every group is reachable.
- [x] 116. **README rewritten** for the current features, accounts and alerts, and Docker.
- [x] 117. **Service check history (#94).** Every probe stored (`service_probes`); last-50 heartbeat
      bar and 24 h / 30 d / 1 y uptime on the node page Services table and Status > Service Checks;
      click for a response-time chart (24 h / 7 d / 30 d) and the failed checks. Checks while the node
      itself was down don't count against the service.
- [x] 118. **E-mail through the club mail server.** Alerts go out through Postfix on
      eiedn-app1.local.mesh (port 25, relay for the monitor, no TLS: its certificate is self-signed),
      from aredn-monitor@eiedn-app1.local.mesh; test mail delivered. Members with an e-mail address
      now get their node-owner alerts. The operator e-mail channel is still off (no To address).
- [x] 119. **Diagnostics page.** Every check on one page (Checks > Diagnostics, `#/diagnostics`):
      Mesh Health sections from Status, all of Radio & RF, Routing and Setup, Link Stability and
      the WiFi Survey, with a jump menu. The sections move in while it is open and back when it
      closes, so their own pages are unchanged.
- [x] 120. **Firmware upgrade planner (#58).** Setup > Firmware Upgrades (also on Diagnostics):
      pick a version (default the newest release on the mesh) and optionally nodes or infrastructure
      only; the plan puts every node after the nodes that reach the mesh through it, in waves that
      can go together, with what goes dark during each reboot. Nightlies are left out unless named.
      "Track this plan" makes a checklist that ticks itself off when the scanner reads the new
      version, flags a version that is neither old nor new, and notes a node upgraded before the
      nodes behind it.
- [x] 121. **Smaller ones (#83).** *Stored* tag on the node page for retired or shelved nodes: kept
      forever, not counted as down (uptime, unreachable), no alerts, never offered by Cleanup,
      own filter and badge on the Nodes page. Header shows "scanned 5 min ago · next in 4 min".
      Nodes page Export CSV (the rows shown, with filters). Long-term monthly rollups kept forever
      (node uptime, RF link SNR, service availability; Reports > Long-term). What's new: click the
      build number in the header (from these done items; new ones marked). The audit log was
      already there (#50, Admin page).
- [x] 122. **Download the live database.** Admin page > Database > Download current database: a
      fresh snapshot (not kept as a backup, so the nightly copies stay), streamed gzip-compressed as
      aredn_monitor-<time>.db.gz, admin login required, each download logged. *Not yet tried with a
      real admin download (1 GB database); click it once to confirm.*
- [x] 123. **Out-of-band check.** A radio whose channel runs past a ham band edge (5 cm =
      5650–5925 MHz; also 33, 13 and 9 cm) is a Mesh Health warning, a Status tile ("Out of band"),
      a "Band edge" row on the node page and a note on the Spectrum page. The note explains that
      AREDN may only transmit inside the ham band (Part 97), and what lies past each edge: U-NII-2C
      WiFi and TDWR below 5650, 6 GHz WiFi 6E/7 and licensed fixed links above 5925 (Part 15 needs
      certified gear; AREDN isn't). Edges use the radio's measured centre, so a 40 MHz channel is no
      longer drawn 10 MHz low: COL–MMC on 5660/40 really is 5650–5690, not below the band.
- [x] 124. **40 MHz channels placed as AREDN does everywhere.** The channel planner, Channel
      Map (conflicts, spans), Spectrum page and WiFi survey now put a 40/80 MHz channel from 10 MHz
      below its listed channel upward, as AREDN does, instead of centring it. The planner only
      suggests 40/80 MHz on channels AREDN accepts as a block start (5 GHz: 132, 140, 149, 157,
      165, 173 for 40; 132, 149, 165 for 80).
- [x] 125. **Scanning settings and Event Log are pages.** The header Settings and Event Log
      buttons (slide-out panels) are gone: Scanning settings is a page under Admin (`#/settings`)
      and Event Log a page under Nodes & links (`#/eventlog`), opened from the menu like the others.
- [x] 126. **Finding times, Links by site and pair, MAC-only neighbours identified.** Mesh Health
      findings show "since HH:MM (duration)" from `finding_times.py` (first/last seen per category +
      nodes, kept by a 15-minute background run; a 60-minute gap starts a new occurrence). The Links
      page groups by infrastructure site (a link between two sites under both) with "At large" last,
      and nests both directions of a link under one pair row ("Group by site and pair" box).
      `mac_identity.py` gathers what is known about `mac-…` names: the radios that hear them (shown
      as `[radio]` on Nodes, Links and Mesh Health), the name the same MAC had before ("probably"),
      LQM user blocks, WiFi survey BSSID, last station dump and same-prefix models; the node page
      has a "Who is this?" section. Tunnel "MACs" only trust a name the same radio reported.
- [x] 127. **Link view: finding times, Check health, charts follow Time.** Link diagnosis
      findings show "since HH:MM (duration)" (finding_times.link_key: pair + category + title with
      numbers blanked; the 15-minute background run diagnoses every current RF pair). "Check health"
      (`POST /api/rf-stats/recheck/<a>/<b>`, needs the login) scans both nodes, pings both and
      diagnoses again. The page's own 1H-7D buttons are gone: every chart spans the shared Time
      window, with day labels past 24 h.
- [x] 128. **"RF links" page; Check health in its top bar.** The Links page is renamed RF links.
      Check health sits next to Ping all: on the list it pings every RF link and diagnoses every pair
      (`POST /api/rf-stats/recheck-all`), on one link it re-checks that link. Each pair shows its
      critical / warning counts from its latest check (`GET /api/rf-stats/issues`).
- [x] 129. **Delete node on the node page (admins only).** A Delete node button shows only when logged
      in as an admin (the server refuses everyone else: 401 / 403). Deleting removes the node's links,
      services and every history table (`database.NODE_HISTORY_TABLES`, `PAIR_HISTORY_TABLES`); notes,
      change-log entries and events stay. A record is kept in `deleted_nodes` (deleted_nodes.py): last
      name, the MACs neighbours heard it on, IP, model, firmware, location, channel, site, tags,
      neighbours, services, who deleted it and when (`GET /api/nodes/deleted[/<name>]`); the node page
      shows it for a deleted name. Its MACs still name MAC-only neighbours ("probably <name>").
- [x] 130. **"Read over SSH" checkbox on the node page (admins only).** Node tag `ssh`: the SSH collector
      reads the node like an infrastructure node (`ssh_collect.targets()` = infrastructure + tagged +
      `SSH_NODES`) without marking it infrastructure. Ticking it runs a first read at once.
- [x] 131. **Clock / time zone warnings.** Mesh Health category `timezone` (`node_clock.problem()`, readings
      from the last 3 days): "Wrong time zone" (warning: time right but another zone, usually UTC),
      "Clock not set" (warning: offset not whole hours), "Clock has no time source" (info: on time, no
      NTP). The node page summary has a Clock row with the reading and the fix (`/api/nodes/full` `clock`).
      Non-infrastructure nodes are one summary finding (nodes listed by problem); infrastructure nodes
      keep one finding each.
- [x] 132. **Wall map zoom; compact On the Air groups.** The wall map zooms (+/-, wheel, pinch) and pans;
      the view is kept in the browser across reloads, "Fit" returns to the automatic view. Status "On the
      Air" callsign headings are one short line, so the rows sit close together like on the wall.
- [x] 133. **Quiet nodes.** Node page "Quiet" checkbox (admins only, node tag `quiet`): the node's alarms
      and warnings stay off the Status page and the live displays. Server: Mesh Health hides findings
      about one or two nodes with a Quiet one, or all-Quiet (`database.quiet_finding`; `?quiet=show`
      shows them, `quiet_hidden` counts them), the ticker (Status "What's Happening", wall) skips their
      events (and `RF link to <quiet>` lines), On the Air and Node Uptime leave them out with
      `quiet=hide`. Client (`quiet.js`, `/api/nodes/quiet`): Status tiles, Link Watch and Service Checks.
      Notifications, the node page, Reports and the Event Log are unchanged.
- [x] 134. **Node page Clock row reads fresh.** The background clock job runs every `NODE_CLOCK_HOURS`, so
      the node time it showed was hours older than Last Seen. The row now shows the zone and offset
      ("shows UTC (6 h ahead of Central)") and when it was read, re-reads a reading over 30 min old when
      the page opens, and has Check now (`POST /api/node-clock/run/<name>`, open like ping). Status
      "On the Air" Group by callsign is off by default (remembered per browser).
- [x] 135. **Mesh and LAN address on the node page; slower clock reads allowed.** `/api/nodes/full` adds
      `mesh_ip` (`database.mesh_ip`: neighbours' canonical IP, else the mesh host list), shown beside
      the stored LAN (br-lan) address. Clock reads wait up to 30 s (`node_clock.FETCH_TIMEOUT`).
- [x] 136. **iPerf failure reasons, busy-server retry, one-way warning; power advisor how-to; Nodes list
      opens the node page.** `rf_stats.run_iperf_test` keeps the node's reason (`last_iperf_error()`: 'server
      busy', 'client web page timed out', ...) and `capacity.record` stores it in `iperf_results.error`
      instead of 'failed'. A BUSY server (a stuck iperf3 left by a test that never ended: EOC -> MMC failed
      from 2026-11-23 to 11-29 that way) gets one retry with AREDN's `kill=1`. Three failures in a row one
      way while the other way works log `iperf_one_way_failing` (warning, once per streak). Power Advisor:
      a How-to-use list and a "To make this cut: set Transmit power to N dBm" line that follows the slider.
      Nodes list: the Details button and inline panel are gone (the node page has everything, plus a
      1H/6H/12H/24H range on its charts); the node name opens /nodes/<name>, whose title and Name row
      carry the QRZ lookup.
- [x] 137. **Power advisor for admins on infrastructure radios.** `power_advisor.advise(allow_infra=)`;
      the API passes `auth.is_admin()`. Admins get the full advisor with a warning (a tower cut costs every
      link the same dB) and the clients that could be cut instead; everyone else is still refused.
- [x] 138. **Operator name next to the QRZ lookup.** `users.show_name` (opt-in, default off: the 27 names
      already entered stay private). The user ticks "Show my name ..." on the Account page; an admin edits
      any user's name and "Shown" in the users table. `/api/nodes/full` returns `operator` {callsign, name}
      via `users.shown_name()`; node-page.js shows it after the QRZ pill and in the Name row.

## Pending radio work (outside the app)

Tracked in the app since 2026-12-05 (#145): /selftest "Pending radio work" ticks items off when the node reports
the planned value. On the first check square-one's azimuth (45°) and both COL sq-2bldg112 / sq-2hiwt (off) were
already done. Channel moves: use a planner rollout.

Channel plan for Collins + MMC + EOC, 2026-11-06, from WiFi scans (pasted /a/scan tables of col-rkt-n,
col-rkt-e, col-rkt-s, col-rkt-w, col-sq-2mmc, eoc-rkt-o13, eoc-pb5ac-2mmc; mmc-rkt-o13 returned
nothing). Replaces the 2026-10-20 plan, whose COL S on 5775 sits on ch 153/157, among the busiest WiFi
the Collins scans heard (75 APs on ch 136, 64 on 149, 47 on 157; nothing at all on 5855–5925). One
channel per sector, as AREDN's channel-planning guide recommends; no TDWR within range of Cedar Rapids.
Collins has about 90 MHz of clean spectrum (5835–5925), not enough for four 20 MHz sectors with 20 MHz
guards, so three sectors sit there (W–S 20 MHz apart, the back-to-back N–S pair 10 MHz) and COL E
takes 5650–5670 (14 weak APs, -77 dBm). This is the planner's top plan since it weighs guard bands on
a mast above weak WiFi (before, its top plan packed all four sectors edge to edge).
Scores: today 7 critical / 19 warning; this plan 0 critical / 3 warning (N–S 10 MHz apart; same
channel at other sites: COL W with the EOC omni 13 km away, COL E with the MMC omni 6.2 km away).
Today two radios are partly outside the 5650–5925 ham band: COL W 5920/20 (to 5930) and the
COL ↔ MMC backbone 5660/40 (from 5640).

- [ ] Start a maintenance window for COL, MMC and EOC (Diagnostics → Maintenance, RF peers
      included) so alarms and reports ignore the change.
- [ ] COL N on ch 183 (5915/20): w0gq-col-rkt-n with kf0jcl-qth-litebeam5ac.
- [ ] COL S on ch 177 (5885/20): w0gq-col-rkt-s with kf9mt-home-litebeam.
- [ ] COL W on ch 169 (5845/20): w0gq-col-rkt-w with ka0ies-square-one.
- [ ] COL E on ch 132 (5660/20): w0gq-col-rkt-e with kj0dx-qth-ub.
- [ ] COL ↔ MMC backbone on ch 142 (5710/40): w0gq-col-sq-2mmc and w0gq-mmc-sq-2col together
      (also brings it back inside the band: today 5640–5680).
- [ ] MMC ↔ EOC backbone on ch 159 (5795/40): w0gq-mmc-pb5ac-2eoc and w0gq-eoc-pb5ac-2mmc together
      (30 MHz down from 5825, 20 MHz clear of COL W, which the EOC dish looks toward past MMC; the
      EOC dish itself heard almost no WiFi).
- [ ] EOC omni w0gq-eoc-rkt-o13 to ch 169 (5845/20); MMC omni w0gq-mmc-rkt-o13 to ch 132 (5660/20).
- [ ] Turn off w0gq-col-sq-2bldg112 and w0gq-col-sq-2hiwt until their far ends exist.
- [ ] Move each client before (or with) its sector, so no link is stranded.
- [ ] Lower kf9mt-home-litebeam's TX power (near-far at Collins). Never Collins's.
- [ ] Fix ka0ies-square-one's azimuth setting: set to 135°, but Collins is at 43° from it (link is
      good, so it's the setting, not the aim). Set it to 43°.
- [ ] Re-save kf9mt-home-litebeam's location: its LQM places it at Collins (reports 16 m to rkt-s,
      really 2.29 km).
- [ ] Set kj0dx-qth-ub's azimuth (15° dish, unset): 257°, toward w0gq-col-rkt-e.
- [ ] Fix ka0ies-square-one's antenna height (2,357,498 m, mistyped) and find why it rebooted 4 times in
      7 days (2026-12-05 self-test).
- [ ] COL S (w0gq-col-rkt-s) has 8–9% 24 h ping loss to ka0ies-square-one and kf9mt-home-litebeam, and a
      14 dB SNR imbalance on the square-one link (2026-12-05); recheck after the channel move.
- [ ] w0gq-mmc-ac2 port lan2 runs at 10 Mb/s (2026-12-05 self-test): check the cable or what is plugged in.
- [ ] kf0jcl-qth-litebeam5ac <-> w0gq-col-rkt-w (5900/10, 1.86 km) loses 20-60% in both directions (2026-12-06,
      5-ping rounds from each end; rkt-e->kj0dx and rkt-s->kf9mt 0% at the same time). Started 2026-12-04 00:00:
      litebeam tx failures 1.4% -> 12.5% within the hour, SNR -3 dB; since then 6-10%, rate 6-18 Mb/s, SNR 30-35 dB
      (15-19 dB under the path budget). rkt-w's own noise floor is clean (-115 dBm, SSH survey); no SSH data from the
      litebeam (6 m up). Traffic over it doubled 12-04 evening when square-one (re-aimed) dropped its link to rkt-w.
      Suspects at the litebeam end: obstruction/icing or local interference (not kd0cgn-prt01/02-sq: test nodes
      in kd0cgn's basement ~10 miles away). Ask kf0jcl for the litebeam's noise floor / a look at the dish.
- [ ] Babel into COL (2026-12-06, from the nodes' own route tables; the AREDN mesh page `etx` is the refmetric):
      from kd0cgn-prox, rkt-w goes via kf0jcl-qth -> litebeam (206 + 96 + litebeam link 256-682, swinging every
      few seconds as its hellos get lost = 558-984) instead of the backbone (225 + 704 = 1025 via nm5pb-eoc-vm ->
      EOC -> MMC -> COL); the rest of COL stays on the backbone. The prox <-> mmc-ac2 tunnel costs 1000 on purpose
      (set with kd0cgn to stop the 2-hour MMC WiFi reset flapping routes). kj0dx-qth-ub and kf9mt-home-litebeam
      reach the mesh only through COL; square-one via the ka0ies-hapac4 tunnel (600) is 952 to rkt-s.
      Option (kf0jcl's / the owners' OK): raise the litebeam link cost until the link is fixed.
- [x] Node page "Babel Route Costs" (2026-12-06, babel_routes.py, GET /api/babel-routes/<node>): live link costs
      and every nearby node's route cost into the node, next hop and alternatives.
- [ ] kf9mt-home-node1's tunnel to kd0cgn-prox has been down since 2026-11-27 (prox side went to 65535, then
      removed; the node still counts 1 tunnel). kf9mt's nodes reach the mesh only via COL rkt-s until it is back.
- [ ] Fix n9pno-dstar's longitude: 90.62 should be -90.62.
- [ ] Check w0gq-mmc-rkt-o13 and w0gq-eoc-rkt-o13 (omnis hearing nothing): channel and SSID.
- [ ] Afterwards: check RF Stats for an rkt-n ↔ rkt-s link or clients linked to the opposite
      sector, and compare before/after on the Changes tab.
- [ ] Trade-offs to watch: COL N and COL S are 10 MHz apart (back to back), COL E and the MMC omni
      share 5650–5670 with weak WiFi, COL N (5905–5925) is in the C-V2X band. Check Link Watch noise and
      the Site Matrix for Collins after the change.
- [ ] Rescan mmc-rkt-o13 (empty scan) and import all scans on the Diagnostics tab
      (WiFi survey → Import) so the app keeps them.
