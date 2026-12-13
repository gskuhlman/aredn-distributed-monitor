/**
 * AREDN Network Monitor - RF Statistics Module
 * Uses Chart.js for time-series visualization of RF link metrics
 */

// RF Stats Module
const RFStats = {
    selectedLink: null,
    charts: {},
    timeRangeHours: 24,
    rfLinks: [],
    filteredLinks: [],
    networkData: { nodes: [], edges: [] },
    initialized: false,

    /**
     * Initialize the RF Stats module
     */
    init() {
        if (this.initialized) return;

        this.initCharts();
        this.initEventListeners();
        this.initialized = true;

        console.log('RF Stats module initialized');
    },

    /**
     * Initialize Chart.js chart instances
     */
    initCharts() {
        const commonOptions = {
            responsive: true,
            maintainAspectRatio: false,
            interaction: {
                intersect: false,
                mode: 'index'
            },
            scales: {
                x: {
                    type: 'time',
                    time: {
                        unit: 'minute',
                        displayFormats: {
                            minute: 'HH:mm',
                            hour: 'HH:mm'
                        }
                    },
                    title: {
                        display: false
                    }
                },
                y: {
                    beginAtZero: true
                }
            },
            plugins: {
                legend: {
                    display: true,
                    position: 'top'
                }
            }
        };

        // Quality chart (0-100%)
        const qualityCtx = document.getElementById('quality-chart');
        if (qualityCtx) {
            this.charts.quality = new Chart(qualityCtx, {
                type: 'line',
                data: {
                    datasets: [{
                        label: 'Quality %',
                        borderColor: '#27ae60',
                        backgroundColor: 'rgba(39, 174, 96, 0.1)',
                        fill: true,
                        tension: 0.3,
                        data: []
                    }]
                },
                options: {
                    ...commonOptions,
                    scales: {
                        ...commonOptions.scales,
                        y: { beginAtZero: true, max: 100 }
                    }
                }
            });
        }

        // SNR chart
        const snrCtx = document.getElementById('snr-chart');
        if (snrCtx) {
            this.charts.snr = new Chart(snrCtx, {
                type: 'line',
                data: {
                    datasets: [{
                        label: 'SNR (dB)',
                        borderColor: '#3498db',
                        backgroundColor: 'rgba(52, 152, 219, 0.1)',
                        fill: true,
                        tension: 0.3,
                        data: []
                    }]
                },
                options: commonOptions
            });
        }

        // Ping chart (min/avg/max)
        const pingCtx = document.getElementById('ping-chart');
        if (pingCtx) {
            this.charts.ping = new Chart(pingCtx, {
                type: 'line',
                data: {
                    datasets: [
                        {
                            label: 'Min',
                            borderColor: '#27ae60',
                            backgroundColor: 'transparent',
                            tension: 0.3,
                            data: []
                        },
                        {
                            label: 'Avg',
                            borderColor: '#f39c12',
                            backgroundColor: 'rgba(243, 156, 18, 0.1)',
                            fill: true,
                            tension: 0.3,
                            data: []
                        },
                        {
                            label: 'Max',
                            borderColor: '#e74c3c',
                            backgroundColor: 'transparent',
                            tension: 0.3,
                            data: []
                        }
                    ]
                },
                options: commonOptions
            });
        }

        // Throughput chart (TX/RX)
        const throughputCtx = document.getElementById('throughput-chart');
        if (throughputCtx) {
            this.charts.throughput = new Chart(throughputCtx, {
                type: 'line',
                data: {
                    datasets: [
                        {
                            label: 'TX (Mbps)',
                            borderColor: '#3498db',
                            backgroundColor: 'rgba(52, 152, 219, 0.1)',
                            fill: true,
                            tension: 0.3,
                            data: []
                        },
                        {
                            label: 'RX (Mbps)',
                            borderColor: '#9b59b6',
                            backgroundColor: 'rgba(155, 89, 182, 0.1)',
                            fill: true,
                            tension: 0.3,
                            data: []
                        }
                    ]
                },
                options: commonOptions
            });
        }
    },

    /**
     * Time x-axis for the chosen window: spans the whole window (so a 7-day
     * pick shows 7 days even where data is thin) and labels days when it
     * covers more than one.
     */
    timeAxis(hours, endTs) {
        hours = Number(hours) || 24;
        const end = endTs ? new Date(String(endTs).replace(' ', 'T')) : new Date();
        const max = Number.isNaN(end.getTime()) ? Date.now() : end.getTime();
        const unit = hours <= 6 ? 'minute' : hours <= 48 ? 'hour' : hours <= 24 * 31 ? 'day' : 'month';
        return {
            type: 'time',
            min: max - hours * 3600 * 1000,
            max,
            time: { unit, displayFormats: { minute: 'HH:mm', hour: hours <= 24 ? 'HH:mm' : 'MMM d HH:mm', day: 'MMM d', month: 'MMM yyyy' } },
            ticks: { maxRotation: 0, autoSkip: true },
            title: { display: false }
        };
    },

    /** Chart window in hours (from the shared filter bar's Time). */
    setHours(hours) {
        hours = Number(hours) || 24;
        if (hours === this.timeRangeHours) return;
        this.timeRangeHours = hours;
        document.querySelectorAll('#rf-stats-view .time-btn').forEach(b =>
            b.classList.toggle('active', Number(b.dataset.hours) === hours));
        if (this.selectedLink) {
            this.loadLinkHistory(this.selectedLink.source, this.selectedLink.target);
            LinkDiagnosis.load(this.selectedLink.source, this.selectedLink.target, this.timeRangeHours);
        }
    },

    /**
     * Initialize event listeners
     */
    initEventListeners() {
        // Time range buttons (this page's own; the Nodes detail panel has its own set)
        document.querySelectorAll('#rf-stats-view .time-btn').forEach(btn => {
            btn.addEventListener('click', (e) => {
                document.querySelectorAll('#rf-stats-view .time-btn').forEach(b => b.classList.remove('active'));
                e.target.classList.add('active');
                this.timeRangeHours = parseInt(e.target.dataset.hours);

                if (this.selectedLink) {
                    this.loadLinkHistory(this.selectedLink.source, this.selectedLink.target);
                    LinkDiagnosis.load(this.selectedLink.source, this.selectedLink.target, this.timeRangeHours);
                }
            });
        });

        // Ping All button
        const pingAllBtn = document.getElementById('rf-ping-all');
        if (pingAllBtn) {
            pingAllBtn.addEventListener('click', () => this.pingAll());
        }

        // Back button
        const backBtn = document.getElementById('rf-back-btn');
        if (backBtn) {
            backBtn.addEventListener('click', () => {
                this.deselectLink();
            });
        }

        // Chart view test buttons
        const chartPingBtn = document.getElementById('chart-ping-btn');
        if (chartPingBtn) {
            chartPingBtn.addEventListener('click', (e) => {
                if (this.selectedLink) {
                    this.triggerTest(this.selectedLink.source, this.selectedLink.target, 'ping', e.target);
                }
            });
        }

        const chartIperfBtn = document.getElementById('chart-iperf-btn');
        if (chartIperfBtn) {
            chartIperfBtn.addEventListener('click', (e) => {
                if (this.selectedLink) {
                    this.triggerTest(this.selectedLink.source, this.selectedLink.target, 'iperf', e.target);
                }
            });
        }

        document.getElementById('rf-check-health')?.addEventListener('click', (e) => {
            if (this.selectedLink) LinkDiagnosis.recheck(e.currentTarget);
            else this.recheckAll(e.currentTarget);
        });

        const chartLiveBtn = document.getElementById('chart-live-btn');
        if (chartLiveBtn) {
            chartLiveBtn.addEventListener('click', (e) => LinkDiagnosis.runLive(e.target));
        }

        // Filter / sort controls (overview table)
        const search = document.getElementById('rf-search');
        const statusFilter = document.getElementById('rf-status-filter');
        const sortSelect = document.getElementById('rf-sort');
        if (search) {
            search.addEventListener('input', () => this.filterLinks());
        }
        if (statusFilter) {
            statusFilter.addEventListener('change', () => this.filterLinks());
        }
        document.getElementById('rf-infra-filter')?.addEventListener('change', () => this.filterLinks());
        if (sortSelect) {
            sortSelect.addEventListener('change', () => this.filterLinks());
        }
        const groupBox = document.getElementById('rf-group-site');
        if (groupBox) {
            try { if (localStorage.getItem('rf-group-site') === '0') groupBox.checked = false; } catch (e) { /* no storage */ }
            groupBox.addEventListener('change', () => {
                try { localStorage.setItem('rf-group-site', groupBox.checked ? '1' : '0'); } catch (e) { /* no storage */ }
                this.filterLinks();
            });
        }
    },

    /**
     * Load RF links from server
     */
    async loadRFLinks() {
        try {
            const [linksResp, netResp, issuesResp] = await Promise.all([
                fetch('/api/rf-stats/links'),
                fetch('/api/network'),
                fetch('/api/rf-stats/issues').catch(() => null)
            ]);
            this.rfLinks = await linksResp.json();
            this.issues = issuesResp && issuesResp.ok ? await issuesResp.json() : {};
            this.networkData = netResp.ok ? await netResp.json() : { nodes: [], edges: [] };

            this.filterLinks();

        } catch (error) {
            console.error('Error loading RF links:', error);
        }
    },

    // Infrastructure node names (from node rows and the network graph).
    getInfrastructureNodeNames() {
        const names = new Set([].filter(n => n.is_infrastructure).map(n => n.name).filter(Boolean));
        for (const node of this.networkData.nodes || []) {
            if (node.is_infrastructure && node.id) names.add(node.id);
        }
        return names;
    },

    // A node set plus every node one RF/DtD hop from it.
    withConnected(base) {
        const visible = new Set(base);
        for (const edge of this.networkData.edges || []) {
            const t = String(edge.link_type || '').toUpperCase();
            if (t !== 'RF' && t !== 'DTD') continue;
            if (base.has(edge.from) || base.has(edge.to)) {
                visible.add(edge.from);
                visible.add(edge.to);
            }
        }
        for (const n of this.networkData.nodes || []) if (n.is_permanent && n.id) visible.add(n.id);   // + permanent: shown even when off the air
        return visible;
    },

    // Selected node names, gathered from the network graph (mirrors NodesModule).
    getSelectedNodeNames() {
        const selected = new Set();
        for (const node of this.networkData.nodes || []) {
            if (node.is_selected && node.id) {
                selected.add(node.id);
            }
        }
        return selected;
    },

    getSelectedConnectedNodeNames() {
        const selected = this.getSelectedNodeNames();
        const visible = new Set(selected);

        for (const edge of this.networkData.edges || []) {
            const linkType = String(edge.link_type || '').toUpperCase();
            if (linkType !== 'RF' && linkType !== 'DTD') continue;
            if (selected.has(edge.from) || selected.has(edge.to)) {
                visible.add(edge.from);
                visible.add(edge.to);
            }
        }

        for (const n of this.networkData.nodes || []) if (n.is_permanent && n.id) visible.add(n.id);   // + permanent: shown even when off the air
        return visible;
    },

    /**
     * Apply the search / status / sort filters to the loaded RF links and
     * repaint the overview table. Mirrors the nodes-page filter logic.
     */
    filterLinks() {
        const search = (document.getElementById('rf-search')?.value || '').toLowerCase();
        const status = document.getElementById('rf-status-filter')?.value || 'all';
        const sortBy = document.getElementById('rf-sort')?.value || 'alpha';
        const infra = document.getElementById('rf-infra-filter')?.value || 'all';
        const infraLookup = InfraFilter.lookup(this.networkData.nodes);

        const selectedNames = status === 'selected' ? this.getSelectedNodeNames() : null;
        const selectedConnectedNames = status === 'selected-connected' ? this.getSelectedConnectedNodeNames() : null;
        const infraNames = status.startsWith('infrastructure') ? this.getInfrastructureNodeNames() : null;
        const infraSet = status === 'infrastructure-connected' ? this.withConnected(infraNames) : infraNames;

        this.filteredLinks = (this.rfLinks || []).filter(link => {
            const source = (link.source_node || '').toLowerCase();
            const target = (link.target_node || '').toLowerCase();
            const extra = [link.source_probably, link.target_probably, link.source_site_name, link.target_site_name,
                ...(link.source_mac_peers || []), ...(link.target_mac_peers || [])].join(' ').toLowerCase();
            const matchesSearch = !search ||
                source.includes(search) || target.includes(search) || extra.includes(search);

            let matchesStatus = true;
            if (status === 'selected') {
                matchesStatus = selectedNames.has(link.source_node) || selectedNames.has(link.target_node);
            } else if (status === 'selected-connected') {
                matchesStatus = selectedConnectedNames.has(link.source_node) || selectedConnectedNames.has(link.target_node);
            } else if (infraSet) {
                matchesStatus = infraSet.has(link.source_node) || infraSet.has(link.target_node);
            }

            const matchesInfra = InfraFilter.linkMatches(infraLookup, link.source_node, link.target_node, infra);

            return matchesSearch && matchesStatus && matchesInfra;
        });

        this.filteredLinks.sort((a, b) => {
            if (sortBy === 'alpha') {
                const aKey = `${a.source_node || ''}-${a.target_node || ''}`;
                const bKey = `${b.source_node || ''}-${b.target_node || ''}`;
                return aKey.localeCompare(bKey);
            } else if (sortBy === 'last-seen') {
                // Most recent first; links seen in the same scan share a
                // timestamp, so fall back to alpha for a stable order
                const aTime = a.last_seen ? new Date(a.last_seen).getTime() || 0 : 0;
                const bTime = b.last_seen ? new Date(b.last_seen).getTime() || 0 : 0;
                if (bTime !== aTime) return bTime - aTime;
                const aKey = `${a.source_node || ''}-${a.target_node || ''}`;
                const bKey = `${b.source_node || ''}-${b.target_node || ''}`;
                return aKey.localeCompare(bKey);
            } else if (sortBy === 'quality') {
                return (a.quality || 0) - (b.quality || 0);
            } else if (sortBy === 'snr') {
                return (a.snr || -999) - (b.snr || -999);
            } else if (sortBy === 'ping') {
                const aPing = a.ping_avg == null ? Infinity : a.ping_avg;
                const bPing = b.ping_avg == null ? Infinity : b.ping_avg;
                return aPing - bPing;
            }
            return 0;
        });

        this.renderOverviewTable(this.filteredLinks);

        const countEl = document.getElementById('rf-stats-link-count');
        if (countEl) {
            const total = (this.rfLinks || []).length;
            const shown = this.filteredLinks.length;
            countEl.textContent = (shown === total) ? `${shown}` : `${shown}/${total}`;
        }
    },

    /**
     * Render the overview table
     */
    renderOverviewTable(links) {
        const tbody = document.getElementById('rf-overview-body');
        if (!tbody) return;

        if (links.length === 0) {
            tbody.innerHTML = '<tr><td colspan="7">No RF links found</td></tr>';
            return;
        }
        const grouped = document.getElementById('rf-group-site')?.checked !== false;
        tbody.innerHTML = grouped ? this.groupedRows(links)
            : links.map(link => this.linkRow(link, this.pairLabel(link, '&harr;') + this.issueBadge(link.source_node, link.target_node))).join('');
        tbody.querySelectorAll('tr.rf-group-row').forEach(row => row.addEventListener('click', () => {
            const g = row.dataset.group;
            const open = row.classList.toggle('collapsed');
            tbody.querySelectorAll(`tr[data-in-group="${CSS.escape(g)}"]`).forEach(r => { r.hidden = open; });
            this.collapsedGroups = this.collapsedGroups || new Set();
            open ? this.collapsedGroups.add(g) : this.collapsedGroups.delete(g);
        }));
    },

    /**
     * "Check health" on the list: ping every RF link, diagnose every pair
     * again (/api/rf-stats/recheck-all), then repaint with the new counts.
     */
    async recheckAll(btn) {
        const status = document.getElementById('rf-ping-status');
        const label = btn.textContent;
        btn.disabled = true;
        btn.textContent = 'Checking…';
        if (status) status.textContent = 'Pinging every RF link and diagnosing every pair… ';
        try {
            const resp = await fetch('/api/rf-stats/recheck-all', { method: 'POST' });
            const data = await resp.json().catch(() => ({}));
            if (!resp.ok) {
                if (status) status.textContent = `Check health: ${data.error || 'HTTP ' + resp.status}. `;
                return;
            }
            this.issues = data.issues || {};
            await this.loadRFLinks();
            if (status) status.textContent = 'Checked ' + new Date().toTimeString().slice(0, 5) + ': '
                + (data.steps || []).map(s => `${s.ok ? '✓' : '✗'} ${s.step} (${s.detail})`).join(', ') + '. ';
        } catch (error) {
            if (status) status.textContent = 'Check health failed. ';
            console.error('Check health failed:', error);
        } finally {
            btn.disabled = false;
            btn.textContent = label;
        }
    },

    /** "2 critical · 1 warning" for a pair, from its latest check. */
    issueBadge(a, b) {
        const s = (this.issues || {})[[a, b].sort().join('|')];
        if (!s) return '';
        const parts = [];
        if (s.critical) parts.push(`<span class="mh-sev mh-sev-critical">${s.critical} critical</span>`);
        if (s.warning) parts.push(`<span class="mh-sev mh-sev-warning">${s.warning} warning</span>`);
        const body = parts.length ? parts.join(' ') : '<span class="rf-issues-none">no problems</span>';
        return ` <span class="rf-issues" title="From the pair diagnosis at ${R7.esc(s.checked)}; open the link for details">${body}</span>`;
    },

    /** "a ↔ b" with MAC-only hints ([radios that hear it] probably name). */
    pairLabel(link, arrow) {
        const end = (side, other) => `<strong>${R7.esc(link[side + '_node'])}</strong>${(link[side + '_mac_peers'] || link[side + '_probably'])
            ? R7.macHint(link[side + '_mac_peers'], link[side + '_probably'], [link[other + '_node']]) : ''}`;
        return `${end('source', 'target')} ${arrow} ${end('target', 'source')}`;
    },

    /**
     * Links grouped by site (either end at an infrastructure site; a link
     * between two sites is listed under both), then "At large". Inside a group
     * the two directions of a pair sit under one pair row. Pairs keep the
     * order of the chosen sort.
     */
    groupedRows(links) {
        const pairs = new Map();
        for (const link of links) {
            const key = [link.source_node, link.target_node].sort().join('\u0000');
            if (!pairs.has(key)) pairs.set(key, { names: [link.source_node, link.target_node].sort(), links: [], sites: new Map() });
            const p = pairs.get(key);
            p.links.push(link);
            for (const side of ['source', 'target']) {
                if (link[side + '_site']) p.sites.set(link[side + '_site'], link[side + '_site_name'] || link[side + '_site']);
            }
        }
        const groups = new Map();
        for (const p of pairs.values()) {
            const sites = p.sites.size ? [...p.sites.entries()] : [['', 'At large']];
            for (const [code, name] of sites) {
                if (!groups.has(code)) groups.set(code, { code, name, pairs: [] });
                groups.get(code).pairs.push(p);
            }
        }
        const order = [...groups.values()].sort((a, b) => (a.code === '') - (b.code === '') || a.name.localeCompare(b.name));
        const collapsed = this.collapsedGroups || new Set();
        let html = '';
        for (const g of order) {
            const gid = g.code || 'at-large';
            const hide = collapsed.has(gid) ? ' hidden' : '';
            const nLinks = g.pairs.reduce((n, p) => n + p.links.length, 0);
            const bad = g.pairs.filter(p => p.links.some(l => l.status && l.status !== 'good')).length;
            html += `<tr class="rf-group-row${collapsed.has(gid) ? ' collapsed' : ''}" data-group="${R7.esc(gid)}">
                <td colspan="7"><span class="rf-group-caret">▾</span> ${R7.esc(g.name)}${g.code ? ` <small>(${R7.esc(g.code)})</small>` : ''}
                <small class="rf-group-count">${g.pairs.length} pair${g.pairs.length === 1 ? '' : 's'} · ${nLinks} direction${nLinks === 1 ? '' : 's'}${bad ? ` · ${bad} with a dropped direction` : ''}</small>
                ${g.code ? '' : '<small class="rf-group-count">neither end at an infrastructure site</small>'}</td></tr>`;
            for (const p of g.pairs) {
                const others = [...p.sites.keys()].filter(c => c && c !== g.code);
                const also = others.length ? ` <small class="rf-group-count">also under ${others.map(c => R7.esc(c)).join(', ')}</small>` : '';
                if (p.links.length === 1) {
                    const l = p.links[0];
                    html += this.linkRow(l, `${this.pairLabel(l, '&rarr;')} <small class="rf-group-count">one direction only</small>${also}${this.issueBadge(l.source_node, l.target_node)}`, gid, hide, 'rf-pair-single');
                    continue;
                }
                const [a, b] = p.names;
                const first = p.links[0];
                html += `<tr class="rf-pair-row" data-in-group="${R7.esc(gid)}"${hide}>
                    <td colspan="7">${this.pairLabel({ ...first, source_node: a, target_node: b,
                        source_mac_peers: first.source_node === a ? first.source_mac_peers : first.target_mac_peers,
                        source_probably: first.source_node === a ? first.source_probably : first.target_probably,
                        target_mac_peers: first.source_node === a ? first.target_mac_peers : first.source_mac_peers,
                        target_probably: first.source_node === a ? first.target_probably : first.source_probably }, '&harr;')}${also}${this.issueBadge(a, b)}</td></tr>`;
                for (const l of p.links) {
                    html += this.linkRow(l, `<span class="rf-dir">${R7.esc(l.source_node)} &rarr; ${R7.esc(l.target_node)}</span>`, gid, hide, 'rf-dir-row');
                }
            }
        }
        return html;
    },

    /** One direction of a link (the source's view of the target). */
    linkRow(link, label, group = '', hide = '', cls = '') {
        const qualityClass = this.getQualityClass(link.quality);
        const pingDisplay = link.ping_avg != null ? `${link.ping_avg.toFixed(1)} ms` : '--';
        const pingTime = link.last_ping_time ? this.formatRelTime(link.last_ping_time) : '';
        const throughputDisplay = (link.throughput_tx !== null && link.throughput_tx !== undefined)
            ? `${this.formatThroughput(link.throughput_tx)} / ${this.formatThroughput(link.throughput_rx)}`
            : '--';
        const throughputTime = link.last_throughput_time ? this.formatRelTime(link.last_throughput_time) : '';
        const src = R7.esc(link.source_node).replace(/&#39;/g, "\\'");
        const tgt = R7.esc(link.target_node).replace(/&#39;/g, "\\'");
        const status = link.status && link.status !== 'good' ? ` <span class="rf-link-status">${R7.esc(link.status)}</span>` : '';
        return `
                <tr class="rf-link-row ${cls}"${group ? ` data-in-group="${R7.esc(group)}"` : ''}${hide}
                    data-source="${R7.esc(link.source_node)}"
                    data-target="${R7.esc(link.target_node)}"
                    onclick="RFStats.selectLink('${src}', '${tgt}')">
                    <td>${label}${status}</td>
                    <td class="${qualityClass}">${link.quality || 0}%</td>
                    <td>${link.snr || 'N/A'}</td>
                    <td title="${R7.esc(link.last_seen || '')}">${link.last_seen ? this.formatRelTime(link.last_seen) : '--'}</td>
                    <td>${pingDisplay}${pingTime ? ` <small class="rf-last-time">(${pingTime})</small>` : ''}</td>
                    <td>${throughputDisplay}${throughputTime ? ` <small class="rf-last-time">(${throughputTime})</small>` : ''}</td>
                    <td>
                        <button class="btn btn-small btn-secondary"
                                onclick="event.stopPropagation(); RFStats.triggerTest('${src}', '${tgt}', 'ping', this)">
                            Ping
                        </button>
                        <button class="btn btn-small btn-secondary"
                                onclick="event.stopPropagation(); RFStats.triggerTest('${src}', '${tgt}', 'iperf', this)">
                            iPerf
                        </button>
                    </td>
                </tr>`;
    },

    /**
     * Render a relative-time label like "2m ago" / "3h ago" / "just now".
     */
    formatRelTime(ts) {
        const t = new Date(ts).getTime();
        if (!t) return '';
        const sec = Math.max(0, Math.floor((Date.now() - t) / 1000));
        if (sec < 60) return 'just now';
        const min = Math.floor(sec / 60);
        if (min < 60) return `${min}m ago`;
        const hr = Math.floor(min / 60);
        if (hr < 24) return `${hr}h ago`;
        const d = Math.floor(hr / 24);
        return `${d}d ago`;
    },

    /**
     * Format an iperf throughput value (stored in Mbps) with a unit label.
     * Sub-1 Mbps values are shown in Kbps so slow links are still legible.
     */
    formatThroughput(mbps) {
        if (mbps === null || mbps === undefined) return '--';
        if (mbps >= 1) return `${mbps.toFixed(1)} Mbps`;
        return `${(mbps * 1000).toFixed(0)} Kbps`;
    },

    /**
     * Ping the currently filtered RF links from the collector and repaint the
     * overview table. Previous ping/throughput results for those links are
     * cleared first so the table shows only the fresh values.
     */
    async pingAll() {
        const btn = document.getElementById('rf-ping-all');
        if (btn && btn.disabled) return;  // a sweep is already running
        const status = document.getElementById('rf-ping-status');
        const original = btn ? btn.textContent : '';
        // Ping only the links currently passing the filter/sort bar.
        const links = (this.filteredLinks || this.rfLinks || []).map(l => [l.source_node, l.target_node]);
        const n = links.length;
        if (btn) { btn.disabled = true; btn.textContent = 'Pinging...'; }
        if (status) status.textContent = `Pinging ${n} link(s)... `;
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 90000);
        try {
            const resp = await fetch('/api/rf-stats/ping-all', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ links, clear: true }),
                signal: controller.signal
            });
            const data = await resp.json();
            const results = data.results || [];
            const reached = results.filter(r => r.reachable).length;
            // The server recorded the pings to link history; reload to repaint.
            await this.loadRFLinks();
            if (data.gateway_unreachable) {
                if (status) status.textContent = 'Ping all aborted: starting node unreachable. ';
                showToast('error', 'Starting Node Unreachable', data.error);
            } else if (status) {
                status.textContent = `Pinged ${results.length}; ${reached} reachable. `;
            }
        } catch (e) {
            if (status) status.textContent = (e.name === 'AbortError')
                ? 'Ping all timed out (still running on the server?). '
                : 'Ping all failed. ';
        } finally {
            clearTimeout(timer);
            if (btn) { btn.disabled = false; btn.textContent = original; }
        }
    },

    /**
     * Select a link and show its charts
     */
    async selectLink(source, target) {
        this.selectedLink = { source, target };

        // Show back button
        const backBtn = document.getElementById('rf-back-btn');
        if (backBtn) {
            backBtn.classList.remove('hidden');
        }

        // Update selected link info
        const linkInfo = document.getElementById('selected-link-info');
        if (linkInfo) {
            linkInfo.classList.remove('hidden');
            document.getElementById('selected-link-title').textContent = `${source} ↔ ${target}`;
        }

        // Show charts, hide overview table
        document.getElementById('rf-charts-grid').classList.remove('hidden');
        document.getElementById('rf-overview-table').classList.add('hidden');
        const rfFilters = document.getElementById('rf-filters');
        if (rfFilters) rfFilters.classList.add('hidden');

        // Load history data and the pair diagnosis
        LinkDiagnosis.load(source, target, this.timeRangeHours);
        await this.loadLinkHistory(source, target);
    },

    /**
     * Deselect link and show overview
     */
    deselectLink() {
        this.selectedLink = null;
        LinkDiagnosis.hide();

        // Hide back button
        const backBtn = document.getElementById('rf-back-btn');
        if (backBtn) {
            backBtn.classList.add('hidden');
        }

        // Hide link info
        const linkInfo = document.getElementById('selected-link-info');
        if (linkInfo) {
            linkInfo.classList.add('hidden');
        }

        // Hide charts, show overview table
        document.getElementById('rf-charts-grid').classList.add('hidden');
        document.getElementById('rf-overview-table').classList.remove('hidden');
        const rfFilters = document.getElementById('rf-filters');
        if (rfFilters) rfFilters.classList.remove('hidden');
    },

    /**
     * Load historical data for a link
     */
    async loadLinkHistory(source, target) {
        try {
            const response = await fetch(
                `/api/rf-stats/history/${encodeURIComponent(source)}/${encodeURIComponent(target)}?hours=${this.timeRangeHours}`
            );
            const history = await response.json();

            this.updateCharts(history);
            if (typeof ChangesModule !== 'undefined') {
                ChangesModule.markCharts(Object.values(this.charts), source, target);
            }
            if (typeof Notes !== 'undefined') Notes.markCharts(Object.values(this.charts), source, target);
            if (typeof Weather !== 'undefined') Weather.markCharts([this.charts.quality, this.charts.snr]);

        } catch (error) {
            console.error('Error loading link history:', error);
        }
    },

    /**
     * Update all charts with new data
     */
    updateCharts(history) {
        // Every chart follows the chosen window (shared filter bar's Time).
        const axis = this.timeAxis(this.timeRangeHours);
        Object.values(this.charts).forEach(c => { if (c?.options?.scales) c.options.scales.x = { ...axis }; });
        // Quality chart
        if (this.charts.quality) {
            const qualityData = history
                .filter(h => h.quality !== null)
                .map(h => ({ x: new Date(h.timestamp), y: h.quality }));

            this.charts.quality.data.datasets[0].data = qualityData;
            this.charts.quality.update('none');
        }

        // SNR chart
        if (this.charts.snr) {
            const snrData = history
                .filter(h => h.snr !== null)
                .map(h => ({ x: new Date(h.timestamp), y: h.snr }));

            this.charts.snr.data.datasets[0].data = snrData;
            this.charts.snr.update('none');
        }

        // Ping chart
        if (this.charts.ping) {
            const pingMin = history
                .filter(h => h.ping_min !== null)
                .map(h => ({ x: new Date(h.timestamp), y: h.ping_min }));
            const pingAvg = history
                .filter(h => h.ping_avg !== null)
                .map(h => ({ x: new Date(h.timestamp), y: h.ping_avg }));
            const pingMax = history
                .filter(h => h.ping_max !== null)
                .map(h => ({ x: new Date(h.timestamp), y: h.ping_max }));

            this.charts.ping.data.datasets[0].data = pingMin;
            this.charts.ping.data.datasets[1].data = pingAvg;
            this.charts.ping.data.datasets[2].data = pingMax;
            this.charts.ping.update('none');
        }

        // Throughput chart
        if (this.charts.throughput) {
            const txData = history
                .filter(h => h.throughput_tx !== null)
                .map(h => ({ x: new Date(h.timestamp), y: h.throughput_tx }));
            const rxData = history
                .filter(h => h.throughput_rx !== null)
                .map(h => ({ x: new Date(h.timestamp), y: h.throughput_rx }));

            this.charts.throughput.data.datasets[0].data = txData;
            this.charts.throughput.data.datasets[1].data = rxData;
            this.charts.throughput.update('none');
        }
    },

    /**
     * Trigger a manual test (ping or iperf)
     * @param {string} source - Source node name
     * @param {string} target - Target node name
     * @param {string} testType - 'ping' or 'iperf'
     * @param {HTMLElement} clickedButton - Optional button element that was clicked
     */
    async triggerTest(source, target, testType, clickedButton = null) {
        // Find the button - either passed in or find chart button
        let button = clickedButton;
        if (!button) {
            const buttonSelector = testType === 'ping' ? '#chart-ping-btn' : '#chart-iperf-btn';
            button = document.querySelector(buttonSelector);
        }
        const originalText = button ? button.textContent : '';

        // Show loading state
        if (button) {
            button.disabled = true;
            button.textContent = testType === 'ping' ? 'Pinging...' : 'Testing...';
        }

        // Show immediate feedback toast
        showToast('info', testType === 'ping' ? 'Running Ping' : 'Running iPerf',
            `Testing ${source} -> ${target}...`);

        try {
            const response = await fetch(
                `/api/rf-stats/test/${encodeURIComponent(source)}/${encodeURIComponent(target)}?type=${testType}`,
                { method: 'POST' }
            );
            const result = await response.json();

            if (result.success) {
                if (testType === 'ping' && result.result) {
                    showToast('success', 'Ping Complete',
                        `${source} -> ${target}: ${result.result.avg?.toFixed(1) || 'N/A'} ms avg, ${result.result.loss || 0}% loss`);
                } else if (testType === 'iperf' && result.result) {
                    showToast('success', 'iPerf Complete',
                        `${source} -> ${target}: ${result.result.tx_mbps?.toFixed(1) || 'N/A'} Mbps`);
                }

                // Reload data
                this.loadRFLinks();
                if (this.selectedLink &&
                    this.selectedLink.source === source &&
                    this.selectedLink.target === target) {
                    this.loadLinkHistory(source, target);
                }
            } else {
                showToast('error', 'Test Failed', result.error || 'Unknown error');
            }

        } catch (error) {
            console.error('Error triggering test:', error);
            showToast('error', 'Test Failed', 'Network error');
        } finally {
            // Restore button state
            if (button) {
                button.disabled = false;
                button.textContent = originalText;
            }
        }
    },

    /**
     * Handle real-time stats update from WebSocket
     */
    handleRealTimeUpdate(data) {
        // Update overview table
        this.loadRFLinks();

        // Update charts if this link is selected
        if (this.selectedLink &&
            this.selectedLink.source === data.link.source &&
            this.selectedLink.target === data.link.target) {

            const timestamp = new Date(data.timestamp);

            // Add new data points to charts
            if (data.quality !== undefined && this.charts.quality) {
                this.charts.quality.data.datasets[0].data.push({
                    x: timestamp, y: data.quality
                });
                this.charts.quality.update('none');
            }

            if (data.snr !== undefined && this.charts.snr) {
                this.charts.snr.data.datasets[0].data.push({
                    x: timestamp, y: data.snr
                });
                this.charts.snr.update('none');
            }

            if (data.ping && this.charts.ping) {
                if (data.ping.min !== null) {
                    this.charts.ping.data.datasets[0].data.push({
                        x: timestamp, y: data.ping.min
                    });
                }
                if (data.ping.avg !== null) {
                    this.charts.ping.data.datasets[1].data.push({
                        x: timestamp, y: data.ping.avg
                    });
                }
                if (data.ping.max !== null) {
                    this.charts.ping.data.datasets[2].data.push({
                        x: timestamp, y: data.ping.max
                    });
                }
                this.charts.ping.update('none');
            }

            if (data.throughput && this.charts.throughput) {
                if (data.throughput.tx_mbps !== undefined) {
                    this.charts.throughput.data.datasets[0].data.push({
                        x: timestamp, y: data.throughput.tx_mbps
                    });
                }
                if (data.throughput.rx_mbps !== undefined) {
                    this.charts.throughput.data.datasets[1].data.push({
                        x: timestamp, y: data.throughput.rx_mbps
                    });
                }
                this.charts.throughput.update('none');
            }
        }
    },

    /**
     * Handle iperf test status update
     */
    handleIperfStatus(data) {
        if (data.status === 'complete' && data.result) {
            showToast('success', 'iPerf Complete',
                `${data.link.source} -> ${data.link.target}: TX=${data.result.tx_mbps}Mbps, RX=${data.result.rx_mbps}Mbps`);
        } else if (data.status === 'failed') {
            showToast('warning', 'iPerf Failed',
                `${data.link.source} -> ${data.link.target}: Test failed`);
        } else if (data.status === 'aborted') {
            showToast('error', 'iPerf Aborted', data.error || 'Starting node unreachable');
        }
    },

    /**
     * Get CSS class for quality value
     */
    getQualityClass(quality) {
        if (quality > 70) return 'quality-good';
        if (quality > 40) return 'quality-poor';
        return 'quality-bad';
    }
};

/**
 * Tab switching functionality
 */
function initTabSwitching() {
    const tabBtns = document.querySelectorAll('.tab-btn');
    const networkView = document.getElementById('network-view');
    const rfStatsView = document.getElementById('rf-stats-view');
    const nodesView = document.getElementById('nodes-view');
    const voipView = document.getElementById('voip-view');
    const reportsView = document.getElementById('reports-view');
    const legend = document.querySelector('.legend');
    const allViews = [networkView, rfStatsView, nodesView, voipView, reportsView];
    // Pages that only need their view shown (plus the start-up below).
    const simpleViews = ['status', 'diagnostics', 'radio', 'routing', 'setup', 'maintenance', 'notifications', 'sites',
        'incidents', 'services', 'syslog', 'settings', 'eventlog', 'inventory', 'logreview'];
    let graphShown = false;

    tabBtns.forEach(btn => {
        btn.addEventListener('click', () => {
            const tab = btn.dataset.tab;

            // Update button states
            tabBtns.forEach(b => b.classList.remove('active'));
            btn.classList.add('active');

            // Hide all views, then activate the selected one.
            allViews.forEach(v => v && v.classList.remove('active'));
            document.querySelectorAll('.view-container.active').forEach(v => v.classList.remove('active'));
            if (legend) legend.style.display = (tab === 'network' || tab === 'geo-map') ? 'block' : 'none';

            if (simpleViews.includes(tab)) {
                document.getElementById(`${tab}-view`)?.classList.add('active');
            }
            if (tab === 'status' || tab === 'rf-stats') {
                // Status: Mesh Health; Links: the Link Stability tables at its bottom.
                if (typeof DiagnosticsModule !== 'undefined') {
                    DiagnosticsModule.init();
                    DiagnosticsModule.load({ health: tab === 'status' });
                }
            }
            if (tab === 'status') {
                if (typeof LinkWatch !== 'undefined') LinkWatch.init();
                if (typeof NewNodes !== 'undefined' && !NewNodes.loaded) { NewNodes.loaded = true; NewNodes.load(); }
                if (typeof ServiceChecks !== 'undefined' && !ServiceChecks.data) ServiceChecks.load();
            } else if (tab === 'setup') {
                if (typeof InfraReview !== 'undefined') InfraReview.init();
            } else if (tab === 'maintenance') {
                if (typeof Maintenance !== 'undefined' && !Maintenance.loaded) Maintenance.load();
            } else if (tab === 'inventory') {
                if (typeof Inventory !== 'undefined') Inventory.load();
            } else if (tab === 'logreview') {
                if (typeof LogReview !== 'undefined') LogReview.load();
            } else if (tab === 'notifications') {
                if (typeof Notifications !== 'undefined' && !Notifications.loaded) Notifications.load();
            } else if (tab === 'sites') {
                if (typeof SitesList !== 'undefined' && !SitesList.loaded) SitesList.load();
            } else if (tab === 'planning') {
                if (typeof Rollouts !== 'undefined') Rollouts.load();
            }

            if (tab === 'network') {
                networkView.classList.add('active');
                // The graph starts in a hidden view (Status is the home page):
                // size it to the view and fit it the first time it is shown.
                if (typeof network !== 'undefined' && network && !graphShown) {
                    graphShown = true;
                    setTimeout(() => { network.redraw(); network.fit(); }, 50);
                }
            } else if (tab === 'geo-map') {
                document.getElementById('geo-map-view')?.classList.add('active');
                if (typeof GeoMap !== 'undefined') GeoMap.open();
            } else if (tab === 'rf-stats') {
                rfStatsView.classList.add('active');
                RFStats.init();
                RFStats.loadRFLinks();
            } else if (tab === 'nodes') {
                nodesView.classList.add('active');
                if (typeof NodesModule !== 'undefined') {
                    NodesModule.init();
                    NodesModule.loadNodes();
                }
            } else if (tab === 'voip') {
                if (voipView) voipView.classList.add('active');
                if (typeof VOIPModule !== 'undefined') {
                    VOIPModule.init();
                    VOIPModule.load();
                }
            } else if (tab === 'reports') {
                if (reportsView) reportsView.classList.add('active');
                if (typeof ReportsModule !== 'undefined') {
                    ReportsModule.init();
                    ReportsModule.load();
                }
            } else if (tab === 'changes') {
                const changesView = document.getElementById('changes-view');
                if (changesView) changesView.classList.add('active');
                if (typeof ChangesModule !== 'undefined') {
                    ChangesModule.init();
                    ChangesModule.load();
                }
            }
        });
    });
}

// Initialize tab switching when DOM is ready
document.addEventListener('DOMContentLoaded', () => {
    initTabSwitching();
});

// Add WebSocket handlers for RF stats (called from network.js socket setup)
function setupRFStatsSocketHandlers(socket) {
    socket.on('rf_stats_update', (data) => {
        if (RFStats.initialized) {
            RFStats.handleRealTimeUpdate(data);
        }
    });

    socket.on('iperf_test_status', (data) => {
        if (RFStats.initialized) {
            RFStats.handleIperfStatus(data);
        }
    });
}
