const NodePage = {
    nodeName: window.NODE_NAME,
    data: null,
    charts: {},
    testResults: [],

    async init() {
        document.getElementById('node-scan-now')?.addEventListener('click', () => this.scanNow());
        document.getElementById('node-incident-report-btn')?.addEventListener('click', () => this.generateIncidentReport());
        document.getElementById('node-troubleshoot-btn')?.addEventListener('click', () => this.runTroubleshoot());
        document.getElementById('node-selftest-btn')?.addEventListener('click', () => this.runSelfTest());
        this.loadLastSelfTest();
        document.getElementById('node-hoploss-btn')?.addEventListener('click', () => this.runHopLoss());
        document.getElementById('node-babel-btn')?.addEventListener('click', () => this.loadBabelRoutes());
        const traceSource = document.getElementById('trace-source');
        if (traceSource && !traceSource.value) traceSource.value = this.nodeName;
        document.getElementById('trace-run')?.addEventListener('click', () => {
            const src = (document.getElementById('trace-source')?.value || '').trim() || this.nodeName;
            const tgt = (document.getElementById('trace-target')?.value || '').trim();
            if (!tgt) { this.showToast('error', 'Traceroute', 'Enter a target node or IP'); return; }
            this.runTraceroute(src, tgt, document.getElementById('trace-run'));
        });
        document.getElementById('node-log-search')?.addEventListener('input', () => this.renderLog());
        document.getElementById('node-boundary-select')?.addEventListener('change', (event) => {
            this.setBoundary(event.target.value);
        });
        document.getElementById('node-selected-toggle')?.addEventListener('change', (event) => {
            this.setSelected(event.target.checked);
        });
        document.getElementById('node-infrastructure-toggle')?.addEventListener('change', (event) => {
            this.setInfrastructure(event.target.checked);
        });
        for (const tag of ['permanent', 'event', 'stored', 'ssh', 'quiet', 'portable', 'external']) {
            document.getElementById(`node-${tag}-toggle`)?.addEventListener('change', (event) => {
                this.setTag(tag, event.target.checked);
            });
        }
        document.getElementById('node-delete')?.addEventListener('click', () => this.deleteNode());
        document.getElementById('node-summary')?.addEventListener('click', (ev) => {
            if (ev.target.closest('#node-clock-check')) this.checkClock(false);
        });
        document.addEventListener('auth-changed', () => this.showDelete());
        this.showDelete();
        await this.load();
    },

    // Delete is shown to admins only (the server refuses everyone else too).
    async showDelete() {
        const btn = document.getElementById('node-delete');
        if (!btn) return;
        const s = typeof Auth !== 'undefined' ? await Auth.status() : null;
        const admin = !!(s && s.is_admin && (s.logged_in || s.enabled === false));
        btn.hidden = !admin;
        const titles = {
            ssh: 'Read this radio over SSH every 15 minutes, like an infrastructure node (needs the monitor\'s key on the node)',
            quiet: 'Keep this node\'s alarms and warnings off the Status page, the ticker and the wall. ' +
                   'Notifications, this page and Reports still show everything.',
        };
        for (const [tag, title] of Object.entries(titles)) {
            const box = document.getElementById(`node-${tag}-toggle`);
            if (!box) continue;
            box.disabled = !admin;
            box.closest('label').title = admin ? title : 'Admins only: log in as an admin to change';
        }
    },

    async deleteNode() {
        const name = this.nodeName;
        if (!confirm(`Delete ${name}?\n\nIts links, services and all history are removed. ` +
                     'Its last name, MAC addresses, model, location and neighbours are kept as a deleted-node record. ' +
                     'If it is still on the air the next scan adds it back.')) return;
        const btn = document.getElementById('node-delete');
        btn.disabled = true;
        try {
            const r = await fetch(`/api/nodes/delete/${encodeURIComponent(name)}`, { method: 'POST' });
            const d = await r.json().catch(() => ({}));
            if (!r.ok || !d.success) throw new Error(d.error || `HTTP ${r.status}`);
            this.showToast('success', 'Node deleted', `${name} removed; its record is kept`);
            this.renderDeleted(d.kept);
        } catch (e) {
            this.showToast('error', 'Delete failed', e.message);
        } finally {
            btn.disabled = false;
        }
    },

    // Read the radio over SSH right away after "Read over SSH" is ticked.
    async firstSshRead() {
        this.setStatus('Reading over SSH...');
        try {
            const r = await fetch('/api/ssh/collect', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ node: this.nodeName, slow: true }) });
            const d = await r.json().catch(() => ({}));
            const res = (d.results || [])[0];
            if (!r.ok || !res || !res.ok) {
                const why = d.error || (res && (res.error + (res.hint ? ` (${res.hint})` : ''))) || `HTTP ${r.status}`;
                this.showToast('error', 'SSH read failed', `${why}. It is retried with every SSH run.`);
            } else {
                this.showToast('success', 'Read over SSH', `${this.nodeName}: first read done`);
            }
        } finally {
            this.setStatus('Loaded');
        }
    },

    renderDeleted(rec) {
        const e = (v) => this.escapeHtml(v == null ? '' : String(v));
        const i = (rec && rec.info) || {};
        const rows = [
            ['Last name', rec ? rec.name : this.nodeName],
            ['MAC addresses', (rec && rec.macs.length) ? rec.macs.join(', ') : 'none heard'],
            ['IP', i.ip], ['Model', i.model], ['Firmware', i.firmware_version],
            ['Location', i.lat != null && i.lon != null ? `${i.lat}, ${i.lon}` : null],
            ['Channel', i.rf_frequency ? `${i.rf_frequency} MHz${i.rf_chanbw ? ` / ${i.rf_chanbw} MHz` : ''}` : null],
            ['SSID / mode', [i.rf_ssid, i.rf_mode].filter(Boolean).join(' / ')],
            ['Site', i.site], ['Tags', (i.tags || []).join(', ')],
            ['Neighbours', (i.peers || []).join(', ')], ['Link types', (i.link_types || []).join(', ')],
            ['Services', (i.services || []).join(', ')], ['Description', i.description],
            ['First / last seen', [i.first_seen, i.last_seen].filter(Boolean).join(' → ')],
            ['Deleted', rec ? `${rec.deleted_at}${rec.deleted_by ? ` by ${rec.deleted_by}` : ''}` : null],
        ].filter(([, v]) => v);
        document.getElementById('node-delete').hidden = true;
        document.querySelector('.node-page-content').innerHTML = `<section class="node-section deleted-node">
            <h2>Deleted node</h2>
            <p>This node was deleted: its history is gone, this record is kept. If it comes back on the air the next scan adds it again.</p>
            <table class="kv-table">${rows.map(([k, v]) => `<tr><th>${e(k)}</th><td>${e(v)}</td></tr>`).join('')}</table>
        </section>`;
        this.setStatus('Deleted');
    },

    async load() {
        this.setStatus('Loading...');
        try {
            const response = await fetch(`/api/nodes/full/${encodeURIComponent(this.nodeName)}?hours=24&event_limit=500`);
            if (!response.ok) throw new Error('Node not found');
            this.data = await response.json();
            this.render();
            this.setStatus('Loaded');
        } catch (error) {
            const gone = await fetch(`/api/nodes/deleted/${encodeURIComponent(this.nodeName)}`).catch(() => null);
            if (gone && gone.ok) { this.renderDeleted(await gone.json()); return; }
            this.setStatus('Failed to load');
            document.getElementById('node-summary').innerHTML = `<p class="error">${this.escapeHtml(error.message)}</p>`;
        }
    },

    async scanNow() {
        const button = document.getElementById('node-scan-now');
        const original = button.textContent;
        button.disabled = true;
        button.textContent = 'Scanning...';
        this.setStatus('Scanning...');
        try {
            const response = await fetch(`/api/nodes/scan/${encodeURIComponent(this.nodeName)}`, { method: 'POST' });
            const result = await response.json();
            if (!response.ok || !result.success) throw new Error(result.error || 'Scan failed');
            this.showToast('success', 'Scan Complete', `${this.nodeName} was scanned`);
            await this.load();
        } catch (error) {
            this.showToast('error', 'Scan Failed', error.message);
            this.setStatus('Scan failed');
        } finally {
            button.disabled = false;
            button.textContent = original;
        }
    },

    render() {
        const node = this.data.node;
        const title = document.getElementById('node-page-title');
        title.textContent = node.name;
        const qrz = this.qrzLink(node.name);
        if (qrz) title.insertAdjacentHTML('beforeend', ` <small class="node-qrz">${qrz}${this.operatorName(' ')}</small>`);
        const scanButton = document.getElementById('node-scan-now');
        if (scanButton && node.is_link_only) {
            scanButton.disabled = true;
            scanButton.title = 'No polled IP address is available for this link-only endpoint';
        }
        const selectedToggle = document.getElementById('node-selected-toggle');
        if (selectedToggle) {
            selectedToggle.checked = Boolean(node.is_selected);
        }
        this.renderInfrastructure(node.is_infrastructure, node.infrastructure_site);
        const boundarySelect = document.getElementById('node-boundary-select');
        if (boundarySelect) {
            boundarySelect.value = node.scan_boundary || '';
        }
        for (const tag of ['permanent', 'event', 'stored', 'ssh', 'quiet', 'portable', 'external']) {
            const tagToggle = document.getElementById(`node-${tag}-toggle`);
            if (tagToggle) tagToggle.checked = Boolean(node[`is_${tag}`]);
        }
        this.renderSummary();
        this.renderMap();
        this.renderNodeHealth();
        this.renderLinks();
        this.renderServices();
        this.renderCharts();
        this.renderLinkHealth();
        this.renderIncidents();
        this.renderLog();
    },

    async setBoundary(mode) {
        const select = document.getElementById('node-boundary-select');
        const previous = this.data?.node?.scan_boundary || '';
        if (select) select.disabled = true;
        try {
            const response = await fetch(`/api/scan-boundaries/${encodeURIComponent(this.nodeName)}`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ mode: mode || null })
            });
            const result = await response.json();
            if (!response.ok || !result.success) throw new Error(result.error || 'Failed to update boundary');
            if (this.data?.node) this.data.node.scan_boundary = result.mode;
            const label = result.mode === 'exclude' ? 'Node Blocked'
                : result.mode === 'stop' ? 'Scan Stops Here' : 'Boundary Cleared';
            this.showToast('success', label, `${this.nodeName} - takes effect on the next scan`);
        } catch (error) {
            if (select) select.value = previous;
            this.showToast('error', 'Boundary Failed', error.message);
        } finally {
            if (select) select.disabled = false;
        }
    },

    async setSelected(selected) {
        const toggle = document.getElementById('node-selected-toggle');
        if (toggle) toggle.disabled = true;
        try {
            const response = await fetch(`/api/nodes/selected/${encodeURIComponent(this.nodeName)}`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ selected })
            });
            const result = await response.json();
            if (!response.ok || !result.success) throw new Error(result.error || 'Failed to update node');
            if (this.data?.node) {
                this.data.node.is_selected = result.is_selected;
            }
            if (toggle) toggle.checked = result.is_selected;
            this.showToast('success', result.is_selected ? 'Node Selected' : 'Node Excluded', this.nodeName);
        } catch (error) {
            if (toggle) toggle.checked = !selected;
            this.showToast('error', 'Selection Failed', error.message);
        } finally {
            if (toggle) toggle.disabled = false;
        }
    },

    renderInfrastructure(isInfra, site, sites = null) {
        const toggle = document.getElementById('node-infrastructure-toggle');
        if (toggle) toggle.checked = Boolean(isInfra);
        const label = document.getElementById('node-infrastructure-site');
        if (label) {
            const name = site && sites ? sites[site] : null;
            label.textContent = isInfra && site ? `(${site}${name ? ' – ' + name : ''})` : '';
            if (isInfra && site) {
                const link = document.createElement('a');
                link.href = `/sites/${encodeURIComponent(site)}`;
                link.className = 'site-link';
                link.textContent = 'site dashboard';
                label.append(' ', link);
            }
        }
        if (isInfra && site && !sites) {
            fetch('/api/nodes/infrastructure').then(r => r.json())
                .then(d => this.renderInfrastructure(isInfra, site, d.sites || {})).catch(() => {});
        }
    },

    async setInfrastructure(infrastructure) {
        const toggle = document.getElementById('node-infrastructure-toggle');
        if (toggle) toggle.disabled = true;
        try {
            const response = await fetch(`/api/nodes/infrastructure/${encodeURIComponent(this.nodeName)}`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ infrastructure })
            });
            const result = await response.json();
            if (!response.ok || !result.success) throw new Error(result.error || 'Failed to update node');
            if (this.data?.node) {
                this.data.node.is_infrastructure = result.is_infrastructure;
                this.data.node.infrastructure_site = result.infrastructure_site;
            }
            this.renderInfrastructure(result.is_infrastructure, result.infrastructure_site, result.sites);
            this.showToast('success', result.is_infrastructure ? 'Marked as Infrastructure' : 'Infrastructure Mark Removed',
                this.nodeName);
        } catch (error) {
            if (toggle) toggle.checked = !infrastructure;
            this.showToast('error', 'Update Failed', error.message);
        } finally {
            if (toggle) toggle.disabled = false;
        }
    },

    async setTag(tag, enabled) {
        const toggle = document.getElementById(`node-${tag}-toggle`);
        if (toggle) toggle.disabled = true;
        try {
            const response = await fetch(`/api/nodes/tags/${encodeURIComponent(this.nodeName)}`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ tag, enabled })
            });
            const result = await response.json();
            if (!response.ok || !result.success) throw new Error(result.error || 'Failed to update node');
            if (this.data?.node) {
                this.data.node.is_permanent = result.is_permanent;
                this.data.node.is_event = result.is_event;
            }
            if (toggle) toggle.checked = result[`is_${tag}`];
            const label = { permanent: 'Permanent', event: 'Event', stored: 'Stored', ssh: 'Read over SSH', quiet: 'Quiet' }[tag] || tag;
            this.showToast('success', enabled ? `Tagged ${label}` : `${label} Tag Removed`, this.nodeName);
            if (tag === 'ssh' && enabled) this.firstSshRead();
        } catch (error) {
            if (toggle) toggle.checked = !enabled;
            this.showToast('error', 'Tag Update Failed', error.message);
        } finally {
            if (toggle) toggle.disabled = false;
        }
    },

    // Clock / time zone (node_clock.py), read from the node's status page.
    // The background job reads every node only every few hours, so the time
    // the node showed then is older than Last Seen: show the offset (which
    // doesn't age) and read it again when the page opens with an old reading.
    renderClockRow(c) {
        const e = (v) => this.escapeHtml(v == null ? '' : String(v));
        const btn = '<button type="button" class="btn btn-small btn-secondary" id="node-clock-check">Check now</button>';
        if (!c) return `<tr><td>Clock:</td><td id="node-clock-cell">Not read yet ${btn}</td></tr>`;
        const off = c.offset_minutes;
        const tz = (window.OfficialTime && window.OfficialTime.name) || 'official time';
        const rel = off == null ? '' : Math.abs(off) < 3 ? `same as ${tz}`
            : `${Math.abs(off) >= 90 ? (Math.abs(off) / 60).toFixed(0) + ' h' : Math.abs(off) + ' min'} ${off > 0 ? 'ahead of' : 'behind'} ${tz}`;
        const zone = c.zone ? c.zone.toUpperCase() : null;
        const shown = c.via === 'uci' ? `time zone ${c.zone || 'not set'} (SSH settings)`
            : [zone ? `shows ${zone}` : 'shows', rel ? `(${rel})` : '', c.source ? `· time from ${c.source}` : ''].filter(Boolean).join(' ');
        const p = c.problem;
        const state = p ? `<span class="${p.kind === 'no_source' ? 'cm-note' : 'cm-warn'}">${e(p.title)}</span>`
            : (c.central ? `On official time (${tz})` : 'Not judged (old reading)');
        const ago = this.agoText(c.checked_at);
        return `<tr><td>Clock:</td><td id="node-clock-cell">${e(shown)} · ${state}
            <small title="The node's clock showed ${e(c.node_time || '?')} at ${e(c.checked_at)}">read ${e((c.checked_at || '').slice(11, 16))}${ago ? ` (${e(ago)})` : ''}</small> ${btn}
            ${p ? `<br>${e(p.detail)}<br><small>${e(p.advice)}</small>` : ''}</td></tr>`;
    },

    agoText(ts) {
        if (!ts) return '';
        const ms = Date.now() - new Date(ts.replace(' ', 'T')).getTime();
        if (!isFinite(ms) || ms < 0) return '';
        const min = Math.round(ms / 60000);
        return min < 2 ? 'just now' : min < 90 ? `${min} min ago` : `${Math.round(min / 60)} h ago`;
    },

    // Read this node's clock now (open endpoint: a read, stores only the reading).
    async checkClock(auto) {
        const btn = document.getElementById('node-clock-check');
        if (btn) { btn.disabled = true; btn.textContent = 'Checking…'; }
        try {
            const r = await fetch(`/api/node-clock/run/${encodeURIComponent(this.nodeName)}`, { method: 'POST' });
            const d = await r.json().catch(() => ({}));
            if (!r.ok || d.aborted) throw new Error(d.aborted || d.error || `HTTP ${r.status}`);
            if (!d.checked && !auto) this.showToast('error', 'Clock', 'The node did not answer; the last reading is kept');
            const full = await (await fetch(`/api/nodes/full/${encodeURIComponent(this.nodeName)}?hours=1&event_limit=1`)).json();
            this.data.clock = full.clock;
            this.renderSummary();
        } catch (err) {
            if (!auto) this.showToast('error', 'Clock', err.message);
            if (btn) { btn.disabled = false; btn.textContent = 'Check now'; }
        }
    },

    /** Small map of the node's position and its links (Leaflet and base tiles from ChannelMap). */
    async renderMap() {
        const section = document.getElementById('node-map-section');
        const node = this.data?.node || {};
        const lat = parseFloat(node.lat), lon = parseFloat(node.lon);
        if (!section || !Number.isFinite(lat) || !Number.isFinite(lon) || (lat === 0 && lon === 0)
            || typeof ChannelMap === 'undefined') {
            if (section) section.hidden = true;
            return;
        }
        section.hidden = false;
        try {
            await ChannelMap.ensureBase();
        } catch (err) {
            document.getElementById('node-map').innerHTML = '<p class="log-empty">The map library could not be loaded.</p>';
            return;
        }
        if (!this.miniMap) {
            this.miniMap = L.map('node-map', { scrollWheelZoom: false }).setView([lat, lon], 14);
            ChannelMap.addBaseLayers(this.miniMap);
            this.miniLinks = L.layerGroup().addTo(this.miniMap);
            // Section may have been hidden when the map was sized.
            setTimeout(() => this.miniMap.invalidateSize(), 50);
            document.querySelectorAll('.node-group-btn').forEach(btn =>
                btn.addEventListener('click', () => setTimeout(() => this.miniMap.invalidateSize(), 50)));
        }
        const firstDraw = !this.miniDrawn;
        this.miniDrawn = true;
        this.miniLinks.clearLayers();

        const here = [lat, lon];
        const pos = this.data.peer_positions || {};
        const links = this.deduplicateLinks(this.data.all_links || []);
        const fit = [here];
        let unplaced = 0, sameSite = 0;
        const counts = {};
        for (const link of links) {
            const kind = this.mapLinkKind(link.link_type);
            counts[kind] = (counts[kind] || 0) + 1;
            const p = pos[link._peer];
            if (!p) { unplaced++; continue; }
            const q = link.quality;
            const color = kind === 'tunnel' ? '#7c3aed' : kind === 'dtd' ? '#64748b'
                : q == null ? '#94a3b8' : q >= 80 ? '#16a34a' : q >= 50 ? '#d97706' : '#dc2626';
            const tip = `${this.escapeHtml(link._peer)} · ${this.escapeHtml(link.link_type || '?')}`
                + (q != null ? ` ${Math.round(q)}%` : '') + (link.snr != null ? ` · SNR ${this.escapeHtml(link.snr)} dB` : '');
            const atSite = Math.abs(p[0] - lat) < 1e-4 && Math.abs(p[1] - lon) < 1e-4;
            if (atSite) { sameSite++; continue; }
            L.polyline([here, p], { color, weight: kind === 'rf' ? 3 : 2, opacity: 0.85,
                dashArray: kind === 'tunnel' ? '6 6' : kind === 'dtd' ? '2 4' : null })
                .bindTooltip(tip, { sticky: true }).addTo(this.miniLinks);
            L.circleMarker(p, { radius: 5, color: '#fff', weight: 1.5, fillColor: color, fillOpacity: 1 })
                .bindTooltip(tip).on('click', () => { window.location.href = `/nodes/${encodeURIComponent(link._peer)}`; })
                .addTo(this.miniLinks);
            // Fit to the radio and cable neighbours; far tunnel ends would zoom the map out to the state.
            if (kind !== 'tunnel') fit.push(p);
        }
        this.drawBeam(node, here);
        L.circleMarker(here, { radius: 8, color: '#fff', weight: 2, fillColor: '#2563eb', fillOpacity: 1 })
            .bindTooltip(this.escapeHtml(node.name || this.nodeName)).addTo(this.miniLinks);
        if (firstDraw) {
            // Fit once the map has its real size (it was created while the section was hidden).
            const fitNow = () => {
                this.miniMap.invalidateSize();
                if (fit.length > 1) this.miniMap.fitBounds(L.latLngBounds(fit), { padding: [24, 24], maxZoom: 15 });
                else this.miniMap.setView(here, 14);
            };
            fitNow();
            requestAnimationFrame(() => setTimeout(fitNow, 60));
        }
        const parts = [`${lat.toFixed(5)}, ${lon.toFixed(5)}`];
        if (Number.isFinite(parseFloat(node.antenna_azimuth))) {
            const bw = parseFloat(node.antenna_beamwidth);
            parts.push(bw >= 300 ? 'omni antenna' : `aimed ${Math.round(node.antenna_azimuth)}°`);
        }
        const kinds = [['rf', 'RF'], ['dtd', 'DtD'], ['tunnel', 'tunnel']].filter(([k]) => counts[k])
            .map(([k, label]) => `${counts[k]} ${label}`);
        if (kinds.length) parts.push(kinds.join(', '));
        if (sameSite) parts.push(`${sameSite} at the same spot`);
        if (unplaced) parts.push(`${unplaced} with no location`);
        document.getElementById('node-map-note').textContent = parts.join(' · ');
    },

    /** Antenna direction: a wedge as wide as the beamwidth (a narrow pointer
     * when it isn't set), a fixed size on screen, redrawn after each zoom. */
    drawBeam(node, here) {
        const az = parseFloat(node.antenna_azimuth);
        const bw = parseFloat(node.antenna_beamwidth);
        if (!this.miniBeam) {
            this.miniBeam = L.layerGroup().addTo(this.miniMap);
            this.miniMap.on('zoomend', () => this.miniBeamDraw && this.miniBeamDraw());
        }
        this.miniBeamDraw = null;
        this.miniBeam.clearLayers();
        if (!Number.isFinite(az) || (Number.isFinite(bw) && bw >= 300)) return;
        const width = Number.isFinite(bw) && bw > 0 ? bw : 8;
        const tip = `Antenna azimuth ${Math.round(az)}°` + (Number.isFinite(bw) && bw > 0 ? `, beamwidth ${Math.round(bw)}°` : '')
            + (node.antenna_elevation != null ? `, tilt ${this.escapeHtml(node.antenna_elevation)}°` : '');
        this.miniBeamDraw = () => {
            this.miniBeam.clearLayers();
            const c = this.miniMap.latLngToLayerPoint(here);
            const r = 70;                                    // pixels
            const at = (deg, len) => {
                const a = deg * Math.PI / 180;               // compass bearing: 0 = north, clockwise
                return this.miniMap.layerPointToLatLng(L.point(c.x + len * Math.sin(a), c.y - len * Math.cos(a)));
            };
            const pts = [here];
            for (let d = az - width / 2; d <= az + width / 2 + 0.001; d += Math.max(1, width / 16)) pts.push(at(d, r));
            L.polygon(pts, { color: '#2563eb', weight: 1, fillColor: '#3b82f6', fillOpacity: 0.18, interactive: true })
                .bindTooltip(tip, { sticky: true }).addTo(this.miniBeam);
            L.polyline([here, at(az, r + 12)], { color: '#1d4ed8', weight: 2, interactive: false }).addTo(this.miniBeam);
        };
        this.miniBeamDraw();
    },

    mapLinkKind(type) {
        const t = String(type || '').toLowerCase();
        if (t === 'dtd') return 'dtd';
        if (/wireguard|tun|xlink|supernode/.test(t)) return 'tunnel';
        return 'rf';
    },

    /** QRZ lookup for the callsign that starts a node name (kf0jcl-qth-... -> KF0JCL), or ''. */
    qrzLink(name) {
        const call = String(name || '').split('-')[0];
        if (!/^[a-z\d]{1,3}\d[a-z]{1,4}$/i.test(call)) return '';
        const c = call.toUpperCase();
        return `<a href="https://www.qrz.com/db/${encodeURIComponent(c)}" target="_blank" rel="noopener"
            title="Look up ${this.escapeHtml(c)} on QRZ.com">QRZ ${this.escapeHtml(c)}</a>`;
    },

    /** The operator's name after the QRZ lookup, when they chose to show it (Account page). */
    operatorName(sep) {
        const name = this.data && this.data.operator && this.data.operator.name;
        return name ? `${sep}<span class="node-operator" title="Operator of ${this.escapeHtml(this.data.operator.callsign.toUpperCase())}">${this.escapeHtml(name)}</span>` : '';
    },

    renderSummary() {
        const node = this.data.node;
        // Old clock reading (over 30 min): read it again once, in the background.
        const c = this.data.clock;
        if (!this.clockRefreshed && !node.is_link_only
            && (!c || Date.now() - new Date((c.checked_at || '').replace(' ', 'T')).getTime() > 30 * 60000)) {
            this.clockRefreshed = true;
            setTimeout(() => this.checkClock(true), 0);
        }
        document.getElementById('node-summary').innerHTML = `
            <table class="info-table">
                <tr><td>Name:</td><td>${this.escapeHtml(node.name)}${this.qrzLink(node.name) ? ` · ${this.qrzLink(node.name)}${this.operatorName(' ')}` : ''}</td></tr>
                <tr><td>IP:</td><td>${this.renderIps(node.ip, this.data.mesh_ip)}</td></tr>
                <tr><td>Model:</td><td>${this.escapeHtml(node.model || 'Unknown')}</td></tr>
                <tr><td>Firmware:</td><td>${this.escapeHtml(node.firmware_version || 'Unknown')}</td></tr>
                <tr><td>Description:</td><td>${this.escapeHtml(node.description || 'N/A')}</td></tr>
                <tr><td>RF Frequency:</td><td>${RfChannel.frequencyText(node.rf_span, node.rf_frequency)}</td></tr>
                <tr><td>RF Channel:</td><td>${RfChannel.channelText(node.rf_span, node.rf_channel)}</td></tr>
                ${node.rf_span?.out_of_band ? `<tr><td>Band edge:</td><td><span class="cm-warn">Outside the ${this.escapeHtml(node.rf_span.out_of_band.band)} ham band (warning)</span><br>
                    ${this.escapeHtml(node.rf_span.out_of_band.text)}<br><small>${this.escapeHtml(node.rf_span.part15_note || '')}</small></td></tr>` : ''}
                <tr><td>Radio Mode / SSID:</td><td>${this.escapeHtml([node.rf_status === 'off' ? 'radio off' : node.rf_mode, node.rf_ssid].filter(Boolean).join(' / ') || 'N/A')}</td></tr>
                <tr><td>Antenna:</td><td>${this.escapeHtml([node.antenna_desc,
                    node.antenna_azimuth != null ? `azimuth ${node.antenna_azimuth}°` : null,
                    node.antenna_elevation != null ? `tilt ${node.antenna_elevation}°` : null,
                    node.antenna_height != null ? `height ${node.antenna_height} m` : null].filter(Boolean).join(', ') || 'N/A')}</td></tr>
                <tr><td>Infrastructure:</td><td>${node.is_infrastructure ? `Yes${node.infrastructure_site ? ' (' + this.escapeHtml(node.infrastructure_site) + ')' : ''}` : 'No'}</td></tr>
                <tr><td>First Seen:</td><td>${this.formatDate(node.first_seen)}</td></tr>
                ${this.renderContactRows(node, this.data.contact)}
                <tr><td>Status:</td><td>${this.getNodeStatusText(node)}</td></tr>
                ${this.renderClockRow(this.data.clock)}
                <tr><td>Supernode:</td><td>${node.is_supernode === 1 ? 'Yes' : 'No'}</td></tr>
                <tr><td>Shares WAN with mesh:</td><td>${node.mesh_gateway == null ? 'Not read yet' : (node.mesh_gateway ? 'Yes' : 'No')}</td></tr>
                <tr><td>Latitude:</td><td>${this.escapeHtml(node.lat || 'N/A')}</td></tr>
                <tr><td>Longitude:</td><td>${this.escapeHtml(node.lon || 'N/A')}</td></tr>
                ${node.is_link_only ? `<tr><td>Reported By:</td><td>${this.escapeHtml((node.reporters || []).join(', ') || 'N/A')}</td></tr>` : ''}
            </table>
            ${node.is_link_only ? `
                <p class="node-warning">${this.escapeHtml(node.lqm_status_message || 'LQM-only neighbor')}</p>
                <table class="info-table">
                    <tr><td>Identity Status:</td><td>${this.escapeHtml(node.identity_status || 'lqm_only')}</td></tr>
                    <tr><td>Routability Status:</td><td>${this.escapeHtml(node.routability_status || 'unknown')}</td></tr>
                    <tr><td>MAC Address:</td><td>${this.escapeHtml((node.mac_addresses || []).join(', ') || 'N/A')}</td></tr>
                    <tr><td>Canonical IP:</td><td>${this.escapeHtml((node.canonical_ips || []).join(', ') || 'N/A')}</td></tr>
                    <tr><td>Likely causes:</td><td>No routable canonical IP, DNS failure, discovery depth limit, supernode boundary, or node HTTP/sysinfo unreachable</td></tr>
                    <tr><td>Useful check:</td><td>Inspect the reporter's LQM tracker entry for routable and canonical_ip</td></tr>
                </table>
            ` : ''}
            ${this.renderIdentity(this.data.identity)}
        `;
        const cause = UnreachableCause.render(this.data.unreachable_cause, this.escapeHtml.bind(this));
        if (cause) document.getElementById('node-summary').insertAdjacentHTML('afterbegin', cause);
        const aim = typeof AimCheck !== 'undefined' ? AimCheck.nodeBlock(this.data.aim, this.escapeHtml.bind(this)) : '';
        if (aim) document.getElementById('node-summary').insertAdjacentHTML('beforeend', aim);
    },

    /** Who a MAC-only neighbour probably is (mac_identity.identify). */
    renderIdentity(id) {
        if (!id) return '';
        const e = v => this.escapeHtml(v ?? '');
        const link = n => `<a href="/nodes/${encodeURIComponent(n)}">${e(n)}</a>`;
        const rows = [];
        rows.push(`<tr><td>MAC:</td><td><code>${e(id.mac)}</code>${id.locally_administered ? ' (locally administered)' : ''}</td></tr>`);
        if (id.ipv6ll) rows.push(`<tr><td>IPv6 link-local:</td><td><code>${e(id.ipv6ll)}</code></td></tr>`);
        rows.push(`<tr><td>Heard by:</td><td>${(id.peers || []).map(link).join(', ') || 'none now'}</td></tr>`);
        if (id.probably) rows.push(`<tr><td>Probably:</td><td><strong>${link(id.probably)}</strong></td></tr>`);
        if ((id.blocked_by || []).length) rows.push(`<tr><td>Blocked by:</td><td>${id.blocked_by.map(link).join(', ')} (LQM user block)</td></tr>`);
        const prev = (id.previous_names || []).map(p => `<tr><td>${link(p.name)}</td><td>${link(p.reporter)}</td><td>${e(p.source)}</td>
            <td>${e(p.mac)}</td><td>${e(p.last_seen)}</td></tr>`).join('');
        const seen = (id.seen_by || []).map(s => `<tr><td>${link(s.peer)}</td><td>${e(s.link_type)}${s.device ? ' · ' + e(s.device) : ''}</td>
            <td>${e(s.status)}</td><td>${s.lq ?? '—'}</td><td>${s.routable === false ? 'no' : s.routable ? 'yes' : '—'}${s.user_blocks ? ' · blocked' : ''}</td>
            <td>${e(s.first_seen)}</td><td>${e(s.last_seen)}</td></tr>`).join('');
        const station = (id.station || []).map(s => `<tr><td>${link(s.node_name)}</td><td>${s.signal ?? '—'} dBm${s.chains ? ' ' + e(s.chains) : ''}</td>
            <td>${s.tx_rate ?? '—'} / ${s.rx_rate ?? '—'} Mbps${s.tx_width ? ' · ' + e(s.tx_width) + ' MHz' : ''}</td>
            <td>${s.connected_s != null ? Math.round(s.connected_s / 60) + ' min' : '—'}</td><td>${e(s.timestamp)}</td></tr>`).join('');
        return `
            <h3 class="node-identity-title">Who is this?</h3>
            <ul class="node-identity-hints">${(id.hints || []).map(h => `<li>${e(h)}</li>`).join('')}</ul>
            <table class="info-table">${rows.join('')}</table>
            ${seen ? `<h4>Radios that list it</h4><table class="info-table diag-table"><thead><tr><th>Radio</th><th>Type</th><th>Status</th><th>LQ</th><th>Routable</th><th>First seen</th><th>Last seen</th></tr></thead><tbody>${seen}</tbody></table>` : ''}
            ${prev ? `<h4>Names this MAC had</h4><table class="info-table diag-table"><thead><tr><th>Name</th><th>Reported by</th><th>From</th><th>MAC</th><th>Last seen</th></tr></thead><tbody>${prev}</tbody></table>` : ''}
            ${station ? `<h4>Last station dump</h4><table class="info-table diag-table"><thead><tr><th>Radio</th><th>Signal</th><th>TX / RX rate</th><th>Connected</th><th>At</th></tr></thead><tbody>${station}</tbody></table>` : ''}`;
    },

    renderNodeHealth() {
        const container = document.getElementById('node-health-summary');
        if (!container) return;
        this.initCharts();
        const health = this.data.node_health || [];

        if (!health.length) {
            container.innerHTML = '<p class="log-empty">No node health samples yet. Uptime, load, and memory are captured each poll.</p>';
            if (this.charts.load) { this.charts.load.data.datasets.forEach(d => d.data = []); this.charts.load.update('none'); }
            if (this.charts.mem) { this.charts.mem.data.datasets[0].data = []; this.charts.mem.update('none'); }
            return;
        }

        // Latest reachable sample for current values.
        const latest = [...health].reverse().find(h => h.reachable) || health[health.length - 1];

        // Reboots = uptime going backwards; degraded/unreachable counts over window.
        let reboots = 0;
        let prevUptime = null;
        for (const h of health) {
            if (h.uptime_seconds != null) {
                if (prevUptime != null && h.uptime_seconds + 30 < prevUptime) reboots++;
                prevUptime = h.uptime_seconds;
            }
        }
        const degraded = health.filter(h => h.degraded).length;
        const unreachable = health.filter(h => !h.reachable).length;

        const memPct = (latest.mem_free != null && latest.mem_total)
            ? ` (${Math.round(100 * latest.mem_free / latest.mem_total)}% free)` : '';

        container.innerHTML = `
            <table class="info-table">
                <tr><td>Uptime:</td><td>${this.formatUptime(latest.uptime_seconds)}</td></tr>
                <tr><td>Load (1/5/15):</td><td>${this.fmt(latest.load1)} / ${this.fmt(latest.load5)} / ${this.fmt(latest.load15)}</td></tr>
                <tr><td>Free Memory:</td><td>${latest.mem_free != null ? latest.mem_free + ' KB' + memPct : 'N/A'}</td></tr>
                <tr><td>Channel Busy:</td><td>${latest.channel_busy != null ? this.fmt(latest.channel_busy) + '%' : 'N/A'}</td></tr>
                <tr><td>Reboots (window):</td><td>${reboots > 0 ? `<span class="health-val health-poor">${reboots}</span>` : '0'}</td></tr>
                <tr><td>Degraded polls:</td><td>${degraded > 0 ? `<span class="health-val health-marginal">${degraded}</span>` : '0'}</td></tr>
                <tr><td>Scanner unreachable polls:</td><td>${unreachable > 0 ? `<span class="health-val health-poor">${unreachable}</span>` : '0'}</td></tr>
                <tr><td>Samples:</td><td>${health.length}</td></tr>
            </table>`;

        const load1 = health.filter(h => h.load1 != null).map(h => ({ x: new Date(h.timestamp), y: h.load1 }));
        const load5 = health.filter(h => h.load5 != null).map(h => ({ x: new Date(h.timestamp), y: h.load5 }));
        const load15 = health.filter(h => h.load15 != null).map(h => ({ x: new Date(h.timestamp), y: h.load15 }));
        const mem = health.filter(h => h.mem_free != null).map(h => ({ x: new Date(h.timestamp), y: h.mem_free }));

        if (this.charts.load) {
            this.charts.load.data.datasets[0].data = load1;
            this.charts.load.data.datasets[1].data = load5;
            this.charts.load.data.datasets[2].data = load15;
            this.charts.load.update('none');
        }
        if (this.charts.mem) {
            this.charts.mem.data.datasets[0].data = mem;
            this.charts.mem.update('none');
        }
    },

    renderIncidents() {
        const container = document.getElementById('node-incident-probes');
        if (!container) return;
        const samples = this.data.incident_samples || [];
        if (!samples.length) {
            container.innerHTML = '<p class="log-empty">No incident probes recorded. These run automatically when a watched link drops, is LQM-blocked, or goes marginal.</p>';
            return;
        }

        // Show most recent first, capped for readability.
        const rows = [...samples].reverse().slice(0, 60).map(s => {
            const lossClass = s.ping_loss == null ? 'unknown' : (s.ping_loss >= 50 ? 'poor' : s.ping_loss > 0 ? 'marginal' : 'good');
            return `<tr>
                <td>${this.formatDate(s.timestamp)}</td>
                <td>${this.escapeHtml(s.source_node)} &rarr; ${this.escapeHtml(s.target_node)}</td>
                <td>${s.ping_avg != null ? this.fmt(s.ping_avg) + ' ms' : '-'}</td>
                <td><span class="health-val health-${lossClass}">${s.ping_loss != null ? this.fmt(s.ping_loss) + '%' : '-'}</span></td>
                <td>${s.jitter != null ? this.fmt(s.jitter) + ' ms' : '-'}</td>
            </tr>`;
        }).join('');

        container.innerHTML = `
            <div class="table-scroll-wrapper">
                <table class="info-table">
                    <thead><tr><th>Time</th><th>Direction</th><th>Avg</th><th>Loss</th><th>Jitter</th></tr></thead>
                    <tbody>${rows}</tbody>
                </table>
            </div>`;
    },

    async generateIncidentReport() {
        const btn = document.getElementById('node-incident-report-btn');
        const container = document.getElementById('node-incident-report');
        if (!container) return;
        const original = btn ? btn.textContent : '';
        if (btn) { btn.disabled = true; btn.textContent = 'Generating...'; }
        container.innerHTML = '<p class="log-empty">Analyzing collected data...</p>';
        try {
            const resp = await fetch(`/api/reports/incident/${encodeURIComponent(this.nodeName)}?hours=24`);
            if (!resp.ok) throw new Error('Report failed');
            const report = await resp.json();

            const sevClass = { high: 'poor', medium: 'marginal', low: 'unknown', info: 'good' };
            const findings = (report.findings || []).map(f => {
                const rec = f.recommendation
                    ? `<div class="ts-rec"><strong>Suggested:</strong> ${this.escapeHtml(f.recommendation)}</div>` : '';
                return `<li><span class="health-val health-${sevClass[f.severity] || 'unknown'}">${this.escapeHtml(f.severity)}</span>
                 <strong>${this.escapeHtml(f.cause)}</strong> &mdash; ${this.escapeHtml(f.evidence)}${rec}</li>`;
            }).join('');

            const narrative = report.narrative
                ? `<div class="incident-narrative"><h4>AI Summary</h4><p>${this.escapeHtml(report.narrative)}</p></div>`
                : `<p class="health-footnote">AI summary ${report.ai_enabled ? 'unavailable (check API key / SDK)' : 'disabled'}; showing deterministic findings only.</p>`;

            container.innerHTML = `
                ${narrative}
                <h4>Problems detected</h4>
                <ul class="incident-findings">${findings || '<li>No problems detected.</li>'}</ul>
                <details><summary>Full report (markdown)</summary><pre class="incident-md">${this.escapeHtml(report.markdown || '')}</pre></details>
            `;
        } catch (error) {
            container.innerHTML = `<p class="error">${this.escapeHtml(error.message)}</p>`;
        } finally {
            if (btn) { btn.disabled = false; btn.textContent = original; }
        }
    },

    async runSelfTest() {
        const btn = document.getElementById('node-selftest-btn');
        const box = document.getElementById('node-selftest');
        if (!box) return;
        const neighbours = document.getElementById('node-selftest-neighbours')?.checked !== false;
        if (btn) { btn.disabled = true; btn.textContent = 'Testing…'; }
        const started = Date.now();
        box.innerHTML = '<p class="loading">Running every test on this node' + (neighbours ? ', its links and its neighbours' : ' and its links')
            + '. Live probes run in parallel; this takes about a minute…</p>';
        try {
            const resp = await fetch(`/api/selftest/${encodeURIComponent(this.nodeName)}?neighbours=${neighbours ? 1 : 0}`, { method: 'POST' });
            const data = await resp.json();
            if (!resp.ok || data.error) throw new Error(data.error || `HTTP ${resp.status}`);
            this.selfTest = data;
            this.selfTestStored = false;
            this.renderSelfTest();
        } catch (error) {
            box.innerHTML = `<p class="error">Self-test failed: ${this.escapeHtml(error.message)} (after ${Math.round((Date.now() - started) / 1000)} s)</p>`;
        } finally {
            if (btn) { btn.disabled = false; btn.textContent = 'Run full self-test'; }
        }
    },

    async runHopLoss() {
        const btn = document.getElementById('node-hoploss-btn');
        const box = document.getElementById('node-hoploss');
        if (!box) return;
        const e = v => this.escapeHtml(v == null ? '' : String(v));
        if (btn) btn.disabled = true;
        box.innerHTML = '<p class="loading">Tracing the path, then pinging every hop (10 packets) and every segment from its near end…</p>';
        try {
            const resp = await fetch(`/api/hop-loss/${encodeURIComponent(this.nodeName)}`, { method: 'POST' });
            const d = await resp.json();
            if (!resp.ok && !d.hops) throw new Error(d.error || `HTTP ${resp.status}`);
            const v = d.verdict || { status: 'info', text: d.error || '' };
            const pct = r => r == null ? '<span class="st-badge st-fail">no answer</span>' : `${e(r.loss ?? 0)}% · ${e(r.avg ?? '–')} ms`;
            const rows = (d.hops || []).map(h => `<tr class="${v.segment && v.segment[1] === h.name ? 'st-row-' + e(v.status) : ''}">
                <td>${e(h.hop)}</td><td>${h.node ? `<a href="/nodes/${encodeURIComponent(h.node)}">${e(h.name)}</a>` : e(h.name)}<div class="form-hint">${e(h.ip || '')}</div></td>
                <td>${'monitor' in h ? pct(h.monitor) : ''}</td>
                <td>${h.segment_tested ? `${e(h.from)} → here: ${pct(h.segment)}` : '<span class="form-hint">not an AREDN node before it</span>'}</td></tr>`).join('');
            box.innerHTML = `<div class="st-header st-head-${e(v.status)}"><span class="st-badge st-${e(v.status)}">${e((v.status || '').toUpperCase())}</span>
                <strong>${e(v.text)}</strong> <span class="form-hint">${e(d.duration_s ?? '')} s</span></div>
                <table class="data-table st-table"><thead><tr><th>Hop</th><th>Node</th><th>From the monitor</th><th>Segment, pinged by the hop before</th></tr></thead><tbody>${rows}</tbody></table>`;
        } catch (error) {
            box.innerHTML = `<p class="error">Hop check failed: ${e(error.message)}</p>`;
        } finally {
            if (btn) btn.disabled = false;
        }
    },

    async loadBabelRoutes() {
        const btn = document.getElementById('node-babel-btn');
        const box = document.getElementById('node-babel');
        if (!box) return;
        const e = v => this.escapeHtml(v == null ? '' : String(v));
        const link = n => `<a href="/nodes/${encodeURIComponent(n)}#links">${e(n)}</a>`;
        const cost = (c, approx) => c == null ? '<span class="form-hint">–</span>' : `${approx ? '~' : ''}${e(Math.round(c))}`;
        if (btn) btn.disabled = true;
        box.innerHTML = '<p class="loading">Reading the route tables of this node and the nodes around it…</p>';
        try {
            const resp = await fetch(`/api/babel-routes/${encodeURIComponent(this.nodeName)}`);
            const d = await resp.json();
            if (!resp.ok || d.error) throw new Error(d.error || `HTTP ${resp.status}`);
            const links = d.links.map(l => `<tr><td>${link(l.node)}</td><td>${e(l.type)}</td><td>${e(l.rxcost)}</td><td>${e(l.txcost)}</td>
                <td><strong>${cost(l.cost)}</strong>${l.lqm_routable ? '' : ' <span class="form-hint">LQM blocks it</span>'}</td><td>${e(l.routes ?? '')}</td></tr>`).join('');
            const rows = d.routes.map(r => {
                const alts = (r.alternatives || []).slice(0, 4).map(a => a.cost == null
                    ? `<div class="form-hint">via ${e(a.via)}: ${e(a.note || 'no cost')}</div>`
                    : `<div>via ${e(a.via)}: <strong>${cost(a.cost)}</strong> <span class="form-hint">(${e(a.type)} ${e(Math.round(a.link_cost))})</span>${r.cost != null && a.cost < r.cost ? ' <span class="st-badge st-marginal">cheaper</span>' : ''}</div>`).join('');
                const via = r.via ? `${link(r.via)} <span class="form-hint">${e(r.via_type || '')} ${cost(r.link_cost)}</span>`
                    : (r.ref == null ? `<span class="form-hint">${e(r.error || 'no route')}</span>` : `<span class="form-hint">next hop not read (cost from it on: ${e(r.ref)})</span>`);
                return `<tr class="${r.on_monitor_path ? 'babel-monitor-path' : ''}"><td>${link(r.node)}${r.on_monitor_path ? ' <span class="form-hint">monitor path</span>' : ''}</td>
                    <td>${e(r.depth ?? '')}</td><td><strong>${cost(r.cost, r.approx)}</strong></td><td>${via}</td><td>${alts}</td></tr>`;
            }).join('');
            box.innerHTML = `<p class="form-hint">Read ${e(d.read_at)} in ${e(d.duration_s)} s${d.monitor_path.length ? ` · monitor's path now: ${d.monitor_path.map(e).join(' → ')}` : ''}</p>
                <h3>This node's Babel links</h3>
                <table class="data-table st-table"><thead><tr><th>Neighbour</th><th>Type</th><th>rxcost</th><th>txcost</th><th>Link cost</th><th>Routes via</th></tr></thead>
                <tbody>${links || '<tr><td colspan="6">No links read.</td></tr>'}</tbody></table>
                <h3>Route cost to ${e(d.node)} from each nearby node</h3>
                <table class="data-table st-table"><thead><tr><th>From</th><th>Links away</th><th>Total cost</th><th>Babel uses (next hop, link cost)</th><th>Other ways in (total)</th></tr></thead>
                <tbody>${rows || '<tr><td colspan="5">No routes read.</td></tr>'}</tbody></table>`;
        } catch (error) {
            box.innerHTML = `<p class="error">Babel read failed: ${e(error.message)}</p>`;
        } finally {
            if (btn) btn.disabled = false;
        }
    },

    async loadLastSelfTest() {
        try {
            const resp = await fetch(`/api/selftest/${encodeURIComponent(this.nodeName)}/latest`);
            const data = await resp.json();
            if (!resp.ok || data.none || data.error || this.selfTest) return;
            this.selfTest = data;
            this.selfTestStored = true;
            this.renderSelfTest();
        } catch (e) { /* no stored run yet */ }
    },

    renderSelfTestChanges(r, e, badge) {
        const ch = r.changes || [];
        if (!r.previous) return '<p class="form-hint">First stored run of this node: the next run will show what changed.</p>';
        const when = `${e(r.previous.generated_at)}${r.previous.trigger === 'nightly' ? ' (nightly)' : ''}`;
        if (!ch.length) return `<p class="form-hint st-changes-none">No graded result changed since the run at ${when}.</p>`;
        const rows = ch.map(c => `<tr class="${c.worse ? 'st-worse' : 'st-better'}">
            <td>${c.worse ? '▼ worse' : (c.after === 'gone' ? '✓ gone' : '▲ better')}</td>
            <td>${c.before ? badge(c.before) : '<span class="form-hint">new</span>'} → ${c.after === 'gone' ? '<span class="form-hint">no longer reported</span>' : badge(c.after)}</td>
            <td><strong>${e(c.name)}</strong>${c.subject !== r.node ? ` <span class="form-hint">${e(c.kind)} ${e(c.subject)}</span>` : ''}</td>
            <td>${e(c.before_value ?? '')}${c.before_value != null && c.value != null ? ' → ' : ''}${e(c.value ?? '')}
                <div class="form-hint">${e(c.detail || '')}</div></td></tr>`).join('');
        const worse = ch.filter(c => c.worse).length;
        return `<details class="st-section st-changes" open><summary><strong>Changed since ${when}</strong>
            <span class="st-counts">${worse ? `<span class="st-count st-fail">${worse} worse</span>` : ''}
            ${ch.length - worse ? `<span class="st-count st-pass">${ch.length - worse} better</span>` : ''}</span></summary>
            <table class="data-table st-table"><thead><tr><th></th><th>Status</th><th>Test</th><th>Measured</th></tr></thead>
            <tbody>${rows}</tbody></table></details>`;
    },

    renderSelfTest() {
        const box = document.getElementById('node-selftest');
        const r = this.selfTest;
        if (!box || !r) return;
        const e = v => this.escapeHtml(v == null ? '' : String(v));
        const label = { pass: 'PASS', marginal: 'MARGINAL', fail: 'FAIL', info: 'INFO', skip: 'SKIP' };
        const badge = st => `<span class="st-badge st-${e(st)}">${label[st] || e(st)}</span>`;
        const counts = s => ['fail', 'marginal', 'pass', 'info', 'skip']
            .filter(k => s[k]).map(k => `<span class="st-count st-${k}">${s[k]} ${label[k].toLowerCase()}</span>`).join(' ');
        const showAll = !!this.selfTestShowAll;
        const row = x => `<tr class="st-row st-row-${e(x.status)}">
            <td>${badge(x.status)}</td>
            <td><strong>${e(x.name)}</strong>${x.learned ? ` <span class="st-learned" title="Why this test exists: ${e(x.learned)}">learned</span>` : ''}</td>
            <td>${e(x.value ?? '')}${x.expect ? `<div class="st-expect">expect ${e(x.expect)}</div>` : ''}</td>
            <td>${e(x.detail || '')}${x.fix ? `<div class="st-fix"><strong>Fix:</strong> ${e(x.fix)}</div>` : ''}</td></tr>`;
        const kindLabel = { node: 'This node', link: 'Link', neighbour: 'Neighbour' };
        const sections = r.sections.map(s => {
            const shown = showAll ? s.results : s.results.filter(x => x.status === 'fail' || x.status === 'marginal');
            const hidden = s.results.length - shown.length;
            const open = s.kind === 'node' || s.summary.overall !== 'pass';
            const href = s.kind === 'neighbour' ? ` <a href="/nodes/${encodeURIComponent(s.subject)}" class="form-hint">open</a>` : '';
            return `<details class="st-section st-sec-${e(s.summary.overall)}" ${open ? 'open' : ''}>
                <summary>${badge(s.summary.overall)} <span class="st-kind">${kindLabel[s.kind] || ''}</span>
                    <strong>${e(s.title)}</strong>${href} <span class="st-counts">${counts(s.summary)}</span></summary>
                ${shown.length ? `<table class="data-table st-table"><thead><tr><th></th><th>Test</th><th>Measured</th><th>Detail and fix</th></tr></thead>
                    <tbody>${shown.map(row).join('')}</tbody></table>` : '<p class="st-allgood">Every test passed.</p>'}
                ${hidden && !showAll ? `<p class="form-hint">${hidden} passing / info / skipped results hidden.</p>` : ''}
            </details>`;
        }).join('');
        const o = r.summary.overall;
        const headline = { pass: 'Everything passed', marginal: 'Working, with marginal results', fail: 'Problems found' }[o] || o;
        box.innerHTML = `<div class="st-header st-head-${e(o)}">
                ${badge(o)} <strong>${e(headline)}</strong> <span class="st-counts">${counts(r.summary)}</span>
                <span class="form-hint">${this.selfTestStored ? 'Last run ' : ''}${e(r.generated_at)}${r.trigger === 'nightly' ? ' (nightly)' : ''} · ${e(r.duration_s)} s · ${e(r.tests_known)} tests in the catalog
                ${r.live ? '' : ` · live probes skipped: ${e(r.live_skip || '')}`}</span>
                <label class="header-checkbox"><input type="checkbox" id="node-selftest-all" ${showAll ? 'checked' : ''}> Show passing results</label>
            </div>${this.renderSelfTestChanges(r, e, badge)}${sections}`;
        document.getElementById('node-selftest-all')?.addEventListener('change', ev => {
            this.selfTestShowAll = ev.target.checked;
            this.renderSelfTest();
        });
    },

    async runTroubleshoot() {
        const btn = document.getElementById('node-troubleshoot-btn');
        const container = document.getElementById('node-troubleshoot');
        if (!container) return;
        const original = btn ? btn.textContent : '';
        if (btn) { btn.disabled = true; btn.textContent = 'Troubleshooting...'; }
        container.innerHTML = '<p class="loading">Running live probes (ping, traceroute, neighbor relay)…</p>';
        try {
            const resp = await fetch(`/api/troubleshoot/${encodeURIComponent(this.nodeName)}`, { method: 'POST' });
            const data = await resp.json();
            if (!resp.ok || !data.success) throw new Error(data.error || 'Troubleshoot failed');
            this.renderTroubleshoot(data.result);
        } catch (error) {
            container.innerHTML = `<p class="error">${this.escapeHtml(error.message)}</p>`;
        } finally {
            if (btn) { btn.disabled = false; btn.textContent = original; }
        }
    },

    renderTroubleshoot(result) {
        const container = document.getElementById('node-troubleshoot');
        if (!container) return;
        const sevClass = { high: 'poor', medium: 'marginal', low: 'unknown', info: 'good' };
        const steps = (result.steps || []).map(s => {
            const checks = (s.checks || []).map(c =>
                `<li><strong>${this.escapeHtml(c.action)}:</strong> ${this.escapeHtml(c.result)}</li>`
            ).join('');
            const checksHtml = checks ? `<ul class="ts-checks">${checks}</ul>` : '';
            const rec = s.recommendation
                ? `<p class="ts-rec"><strong>Next step:</strong> ${this.escapeHtml(s.recommendation)}</p>` : '';
            return `
                <div class="ts-step">
                    <div class="ts-step-head">
                        <span class="health-val health-${sevClass[s.severity] || 'unknown'}">${this.escapeHtml(s.severity)}</span>
                        <strong>${this.escapeHtml(s.problem)}</strong>
                    </div>
                    <p class="ts-detail">${this.escapeHtml(s.detail || '')}</p>
                    ${checksHtml}
                    ${rec}
                </div>`;
        }).join('');
        const reach = result.reachable_from_collector ? 'reachable from collector' : 'NOT reachable from collector';
        container.innerHTML = `
            <p class="trace-head">${this.escapeHtml(result.node)} &mdash; ${result.problem_count} problem(s); ${reach}</p>
            ${steps || '<p class="log-empty">No problems to troubleshoot.</p>'}`;
    },

    fmt(value) {
        if (value === null || value === undefined || Number.isNaN(Number(value))) return 'N/A';
        return String(Number(Number(value).toFixed(2)));
    },

    formatUptime(seconds) {
        if (seconds === null || seconds === undefined) return 'N/A';
        const d = Math.floor(seconds / 86400);
        const h = Math.floor((seconds % 86400) / 3600);
        const m = Math.floor((seconds % 3600) / 60);
        return `${d}d ${h}h ${m}m`;
    },

    deduplicateLinks(links) {
        // Links are directional (A→B and B→A are separate rows).
        // Merge into one row per peer, preferring the row where this node is
        // the source (local LQM perspective), falling back to the reverse.
        const byPeer = {};
        const me = this.data.node.name;
        for (const link of links) {
            const peer = link.source_node === me ? link.target_node : link.source_node;
            const isLocal = link.source_node === me;
            const existing = byPeer[peer];
            if (!existing) {
                byPeer[peer] = { peer, local: isLocal ? link : null, remote: isLocal ? null : link };
            } else {
                if (isLocal) existing.local = link; else existing.remote = link;
            }
        }
        return Object.values(byPeer).map(({ peer, local, remote }) => {
            // Prefer local (this node's LQM report), fill gaps from remote
            const primary = local || remote;
            const secondary = local ? remote : null;
            if (!secondary) return { ...primary, _peer: peer };
            // Merge: take primary values, fill nulls from secondary
            const merged = { ...primary, _peer: peer };
            for (const key of ['snr', 'signal', 'noise', 'tx_rate', 'rx_rate', 'distance',
                               'mac_address', 'canonical_ip', 'identity_status',
                               'routability_status', 'lqm_status_message']) {
                if (merged[key] == null) merged[key] = secondary[key];
            }
            // Use earliest first_seen, latest last_seen, sum drop_count
            if (secondary.first_seen && (!merged.first_seen || secondary.first_seen < merged.first_seen))
                merged.first_seen = secondary.first_seen;
            if (secondary.last_seen && (!merged.last_seen || secondary.last_seen > merged.last_seen))
                merged.last_seen = secondary.last_seen;
            merged.drop_count = (merged.drop_count || 0) + (secondary.drop_count || 0);
            // Use worse status
            const statusRank = { removed: 0, dropped: 1, good: 2 };
            if ((statusRank[secondary.status] ?? 2) < (statusRank[merged.status] ?? 2))
                merged.status = secondary.status;
            return merged;
        });
    },

    renderLinks() {
        const rawLinks = this.data.all_links || [];
        if (!rawLinks.length) {
            document.getElementById('node-links').innerHTML = '<p>No links recorded for this node.</p>';
            return;
        }
        const links = this.deduplicateLinks(rawLinks);

        const rows = links.map(link => {
            const other = link._peer;
            const actions = this.data.node.is_link_only
                ? 'N/A'
                : `
                    <button class="btn btn-small btn-secondary" data-action="ping" data-source="${this.escapeAttr(this.data.node.name)}" data-target="${this.escapeAttr(other)}">Ping</button>
                    <button class="btn btn-small btn-secondary" data-action="traceroute" data-source="${this.escapeAttr(this.data.node.name)}" data-target="${this.escapeAttr(other)}">Trace</button>
                    <button class="btn btn-small btn-secondary" data-action="iperf" data-source="${this.escapeAttr(this.data.node.name)}" data-target="${this.escapeAttr(other)}">iPerf3</button>
                `;
            return `
                <tr class="${RfChannel.rowClass(link.peer_rf)}">
                    <td><a href="/nodes/${encodeURIComponent(other)}">${this.escapeHtml(other)}</a></td>
                    <td>${this.escapeHtml(link.link_type || '')}</td>
                    <td>${RfChannel.peerCell(link.peer_rf)}</td>
                    <td>${RfChannel.relationCell(link.peer_rf)}</td>
                    <td>${this.escapeHtml(link.quality ?? '')}</td>
                    <td>${this.escapeHtml(link.snr ?? 'N/A')}</td>
                    <td>${this.escapeHtml(link.distance ?? 'N/A')}</td>
                    <td>${this.escapeHtml(link.signal || 'N/A')}</td>
                    <td>${this.escapeHtml(link.noise || 'N/A')}</td>
                    <td>${this.escapeHtml(link.tx_rate || 'N/A')}</td>
                    <td>${this.escapeHtml(link.rx_rate || 'N/A')}</td>
                    <td>${this.escapeHtml(link.mac_address || 'N/A')}</td>
                    <td>${this.escapeHtml(link.canonical_ip || 'N/A')}</td>
                    <td>${this.escapeHtml(link.identity_status || 'N/A')}</td>
                    <td>${this.escapeHtml(link.routability_status || 'unknown')}</td>
                    <td>${this.escapeHtml(link.lqm_status_message || 'N/A')}</td>
                    <td>${this.escapeHtml(link.status || '')}</td>
                    <td>${this.escapeHtml(link.drop_count ?? 0)}</td>
                    <td>${this.formatDate(link.first_seen)}</td>
                    <td>${this.formatDate(link.stable_since)}</td>
                    <td>${this.formatDate(link.last_seen)}</td>
                    ${this.peerContactCells((this.data.peer_contact || {})[other])}
                    <td>${actions}</td>
                </tr>
            `;
        }).join('');

        const container = document.getElementById('node-links');
        container.innerHTML = `
            ${RfChannel.summary(links, l => l._peer)}
            <div class="table-scroll-wrapper">
                <table class="info-table diag-table">
                    <tr><th>Node</th><th>Type</th><th>Peer Channel / Freq</th><th>Channel Relation</th><th>Quality</th><th>SNR</th><th>Distance</th><th>Signal</th><th>Noise</th><th>TX Rate</th><th>RX Rate</th><th>MAC</th><th>Canonical IP</th><th>Identity</th><th>Routability</th><th>LQM Status</th><th>Status</th><th>Drops</th><th>First Seen</th><th>Stable Since</th><th>Last Seen</th><th title="The peer node's newest answer to a scanner poll or a neighbour's ping; red when more than 3 scans ago">Peer Last Ping</th><th title="The peer node's last SSH login; red when more than 3 SSH rounds ago">Peer Last SSH</th><th>Actions</th></tr>
                    ${rows}
                </table>
            </div>
        `;
        container.querySelectorAll('[data-action]').forEach(button => {
            button.addEventListener('click', () => {
                const action = button.dataset.action;
                if (action === 'traceroute') {
                    this.runTraceroute(button.dataset.source, button.dataset.target, button);
                } else {
                    this.runLinkTest(button.dataset.source, button.dataset.target, action, button);
                }
            });
        });
    },

    renderServices() {
        const services = this.data.services || [];
        if (typeof NodeServices !== 'undefined') {
            NodeServices.render(services);
            return;
        }
        document.getElementById('node-services').innerHTML = services.length
            ? services.map(s => this.escapeHtml(s.name)).join(', ') : '<p>No services recorded for this node.</p>';
    },

    chartHours: 24,

    /** Link history (these four charts) is only kept for radio links. A node
     *  with no radio links, such as a site router on cable links, gets a note
     *  in place of four empty charts. */
    renderNoRadioNote() {
        const charts = document.getElementById('np-link-charts');
        if (!charts) return;
        const links = this.data.all_links || [];
        const radio = links.some(l => String(l.link_type || '').toUpperCase() === 'RF');
        const history = (this.data.quality_history || []).length || (this.data.ping_history || []).length;
        const noRadio = links.length > 0 && !radio && !history;
        const cable = Object.keys(this.data.cable_ping_history || {}).length > 0;
        let note = document.getElementById('np-no-radio-note');
        if (noRadio && !note) {
            note = document.createElement('p');
            note.id = 'np-no-radio-note';
            note.className = 'form-hint';
            charts.parentNode.insertBefore(note, charts);
        }
        if (note) {
            const types = [...new Set(links.map(l => l.link_type).filter(Boolean))].join(', ');
            note.textContent = noRadio
                ? `This node has only cable or tunnel links (${types}), so there are no radio link charts. `
                  + (cable ? 'Its cable links are charted below. ' : '')
                  + 'See Node Health above for its own load and memory, and Connected Nodes below for its links.'
                : '';
            note.hidden = !noRadio;
        }
        charts.hidden = noRadio;
        const range = document.getElementById('np-chart-hours');
        if (range) range.hidden = noRadio && !cable;
    },

    /** One line per cable (DtD) link: ping avg from the router end (dtd_ping.py). */
    renderCablePing(since) {
        const box = document.getElementById('np-cable-ping');
        const canvas = document.getElementById('node-page-cable-ping-chart');
        if (!box || !canvas) return;
        const hist = this.data.cable_ping_history || {};
        const peers = Object.keys(hist).sort();
        box.hidden = peers.length === 0;
        if (this.charts.cablePing) { this.charts.cablePing.destroy(); this.charts.cablePing = null; }
        if (!peers.length) return;
        const colors = ['#2a7de1', '#e67e22', '#16a085', '#8e44ad', '#c0392b', '#7f8c8d', '#d4ac0d', '#2c3e50'];
        const rowsOf = p => hist[p].filter(r => { const t = new Date(r.timestamp).getTime(); return isNaN(t) || t >= since; });
        const datasets = peers.map((p, i) => {
            const rows = rowsOf(p);
            return {
                label: p, borderColor: colors[i % colors.length], backgroundColor: colors[i % colors.length],
                borderWidth: 1.5, spanGaps: false,
                data: rows.map(r => ({ x: new Date(r.timestamp), y: r.avg, loss: r.loss, from: r.from })),
                pointRadius: rows.map(r => (r.loss > 0 ? 4 : 0)),
                pointBackgroundColor: rows.map(r => (r.loss > 0 ? '#d63031' : colors[i % colors.length])),
                pointStyle: rows.map(r => (r.loss > 0 ? 'triangle' : 'circle')),
            };
        });
        this.charts.cablePing = new Chart(canvas, {
            type: 'line',
            data: { datasets },
            options: {
                responsive: true, maintainAspectRatio: false,
                interaction: { intersect: false, mode: 'nearest', axis: 'x' },
                scales: { x: { type: 'time' }, y: { beginAtZero: true, title: { display: true, text: 'ms' } } },
                plugins: {
                    legend: { display: true, position: 'top' },
                    tooltip: { callbacks: { label: c => {
                        const r = c.raw || {};
                        return `${c.dataset.label}: ${r.y == null ? 'no reply' : r.y.toFixed(2) + ' ms'}`
                            + (r.loss ? `, ${r.loss}% loss` : '') + (r.from ? ` (from ${r.from})` : '');
                    } } }
                }
            }
        });
        const e = v => this.escapeHtml(v == null ? '' : String(v));
        const stat = rows => {
            const avgs = rows.map(r => r.avg).filter(v => v != null);
            const losses = rows.map(r => r.loss).filter(v => v != null);
            return {
                n: rows.length,
                avg: avgs.length ? avgs.reduce((a, b) => a + b, 0) / avgs.length : null,
                max: avgs.length ? Math.max(...avgs) : null,
                loss: losses.length ? losses.reduce((a, b) => a + b, 0) / losses.length : null,
                lost: losses.filter(v => v >= 100).length,
            };
        };
        const cls = (v, good, marg) => (v == null ? '' : v <= good ? 'st-pass' : v <= marg ? 'st-marginal' : 'st-fail');
        const rows = peers.map(p => {
            const s = stat(rowsOf(p));
            return `<tr><td><a href="/nodes/${encodeURIComponent(p)}">${e(p)}</a></td><td>${s.n}</td>
                <td class="${cls(s.avg, 5, 20)}">${s.avg == null ? '—' : s.avg.toFixed(2) + ' ms'}</td>
                <td>${s.max == null ? '—' : s.max.toFixed(2) + ' ms'}</td>
                <td class="${cls(s.loss, 0.5, 5)}">${s.loss == null ? '—' : s.loss.toFixed(1) + '%'}</td><td>${s.lost}</td></tr>`;
        }).join('');
        document.getElementById('np-cable-ping-table').innerHTML = `<table class="data-table compact">
            <thead><tr><th>Cabled to</th><th>Rounds</th><th>Avg</th><th>Worst avg</th><th>Loss</th><th>Rounds all lost</th></tr></thead>
            <tbody>${rows}</tbody></table>`;
    },

    /** 1H / 6H / 12H / 24H over the 24 h the page loads (as the Nodes list's old Details panel had). */
    bindChartHours() {
        const box = document.getElementById('np-chart-hours');
        if (!box || box.dataset.bound) return;
        box.dataset.bound = '1';
        box.addEventListener('click', e => {
            const btn = e.target.closest('[data-hours]');
            if (!btn) return;
            this.chartHours = Number(btn.dataset.hours) || 24;
            box.querySelectorAll('.time-btn').forEach(b => b.classList.toggle('active', b === btn));
            this.renderCharts();
        });
    },

    renderCharts() {
        this.initCharts();
        this.bindChartHours();
        this.renderNoRadioNote();
        const since = Date.now() - this.chartHours * 3600e3;
        this.renderCablePing(since);
        const recent = rows => rows.filter(row => { const t = new Date(row.timestamp).getTime(); return isNaN(t) || t >= since; });
        const qualityHistory = recent(this.data.quality_history || []);
        const pingHistory = recent(this.data.ping_history || []);

        const quality = qualityHistory
            .filter(row => row.quality !== null)
            .map(row => ({ x: new Date(row.timestamp), y: row.quality }));
        const snr = qualityHistory
            .filter(row => row.snr !== null && row.snr !== undefined)
            .map(row => ({ x: new Date(row.timestamp), y: row.snr }));
        const throughputTx = qualityHistory
            .filter(row => row.throughput_tx !== null && row.throughput_tx !== undefined)
            .map(row => ({ x: new Date(row.timestamp), y: row.throughput_tx }));
        const throughputRx = qualityHistory
            .filter(row => row.throughput_rx !== null && row.throughput_rx !== undefined)
            .map(row => ({ x: new Date(row.timestamp), y: row.throughput_rx }));

        const pingAvg = pingHistory
            .filter(row => row.ping_avg !== null)
            .map(row => ({ x: new Date(row.timestamp), y: row.ping_avg }));
        const pingMin = pingHistory
            .filter(row => row.ping_min !== null && row.ping_min !== undefined)
            .map(row => ({ x: new Date(row.timestamp), y: row.ping_min }));
        const pingMax = pingHistory
            .filter(row => row.ping_max !== null && row.ping_max !== undefined)
            .map(row => ({ x: new Date(row.timestamp), y: row.ping_max }));
        const pingLoss = pingHistory
            .filter(row => row.ping_loss !== null && row.ping_loss !== undefined)
            .map(row => ({ x: new Date(row.timestamp), y: row.ping_loss }));
        const jitter = pingHistory
            .filter(row => row.jitter !== null && row.jitter !== undefined)
            .map(row => ({ x: new Date(row.timestamp), y: row.jitter }));

        this.charts.quality.data.datasets[0].data = quality;
        this.charts.quality.update('none');

        this.charts.snr.data.datasets[0].data = snr;
        this.charts.snr.update('none');

        this.charts.ping.data.datasets[0].data = pingAvg;
        this.charts.ping.data.datasets[1].data = pingMin;
        this.charts.ping.data.datasets[2].data = pingMax;
        this.charts.ping.data.datasets[3].data = jitter;
        this.charts.ping.data.datasets[4].data = pingLoss;
        this.charts.ping.update('none');

        this.charts.throughput.data.datasets[0].data = throughputTx;
        this.charts.throughput.data.datasets[1].data = throughputRx;
        this.charts.throughput.update('none');
        if (typeof Notes !== 'undefined') Notes.markCharts(Object.values(this.charts), this.nodeName);
        if (typeof Weather !== 'undefined') Weather.markCharts([this.charts.quality, this.charts.snr]);
    },

    renderLog() {
        const container = document.getElementById('node-log');
        const search = (document.getElementById('node-log-search')?.value || '').toLowerCase();
        const events = (this.data?.connectivity_log || []).filter(event => {
            const haystack = `${event.timestamp || ''} ${event.event_type || ''} ${event.node_name || ''} ${event.details || ''}`.toLowerCase();
            return !search || haystack.includes(search);
        });

        if (!events.length) {
            container.innerHTML = '<p class="log-empty">No matching log entries.</p>';
            return;
        }

        container.innerHTML = events.map(event => `
            <div class="log-entry ${event.severity === 'warning' ? 'event-warning' : 'event-info'}">
                <div class="log-details">
                    <div class="log-header">
                        <span class="log-type">${this.escapeHtml(event.event_type)}</span>
                        <span class="log-time">${this.formatDate(event.timestamp)}</span>
                    </div>
                    <div class="log-message">${this.escapeHtml(event.details || '')}</div>
                </div>
            </div>
        `).join('');
    },

    renderLinkHealth() {
        const container = document.getElementById('node-link-health');
        const health = this.data.link_health || [];
        if (!health.length) {
            container.innerHTML = '<p class="log-empty">No health data available. Link metrics are computed from scan and ping history.</p>';
            return;
        }

        const rows = health.map(h => {
            const grade = h.overall || {};
            const ping = h.ping || {};
            const mos = h.mos || {};
            const snr = h.snr || {};
            const noise = h.noise || {};
            const stability = h.stability || {};
            const flapping = h.flapping || {};
            const asymmetry = h.rate_asymmetry || {};
            const block = h.lqm_block || {};
            const snrAsym = h.snr_asymmetry || {};
            const lqmTx = h.lqm_tx || {};

            return `<tr>
                <td><a href="/nodes/${encodeURIComponent(h.peer)}">${this.escapeHtml(h.peer)}</a></td>
                <td>${this.escapeHtml(h.link_type)}</td>
                <td>${this.reachCell((this.data.peer_reach || {})[h.peer])}</td>
                <td><span class="health-badge health-grade-${grade.rating || 'unknown'}">${this.escapeHtml(grade.grade || '?')}</span></td>
                <td>${this.blockCell(block)}</td>
                <td>${this.flapCell(flapping)}</td>
                <td>${this.scannerCell(flapping)}</td>
                <td>${this.snrAsymCell(snrAsym)}</td>
                <td>${this.healthCell(ping.latency_avg, 'ms', ping.latency_rating)}</td>
                <td>${this.healthCell(ping.jitter_avg, 'ms', ping.jitter_rating)}</td>
                <td>${this.healthCell(ping.loss_avg, '%', ping.loss_rating)}</td>
                <td>${this.lqmPingCell(h.lqm_ping)}</td>
                <td>${this.healthCell(mos.score, mos.label ? ' ' + mos.label : '', mos.rating)}</td>
                <td>${this.healthCell(snr.snr, ' dB', snr.rating)}</td>
                <td>${this.healthCell(noise.noise_floor, ' dBm', noise.noise_rating)}${noise.interference_likely ? ' <span class="health-flag health-poor" title="Elevated noise floor suggests interference">!</span>' : ''}</td>
                <td>${this.healthCell(stability.quality_stddev, '%', stability.rating)}</td>
                <td>${this.lqmTxCell(lqmTx)}</td>
                <td>${this.trendCell(stability.quality_trend)}</td>
                <td>${this.trendCell(stability.snr_trend)}</td>
                <td>${this.healthCell(asymmetry.ratio, '', asymmetry.rating)}</td>
            </tr>`;
        }).join('');

        container.innerHTML = `
            <div class="table-scroll-wrapper">
                <table class="info-table health-table">
                    <thead>
                        <tr>
                            <th>Peer</th>
                            <th>Type</th>
                            <th>Reachability</th>
                            <th>Grade</th>
                            <th>LQM Blocked</th>
                            <th>Node-reported flaps</th>
                            <th>Scanner-to-node</th>
                            <th>SNR Asym</th>
                            <th>Latency</th>
                            <th>Jitter</th>
                            <th>Loss</th>
                            <th title="AREDN LQM's own pings to this neighbour: quality % (our scans, else Prometheus) and round trip">LQM Ping</th>
                            <th>VoIP MOS</th>
                            <th>SNR</th>
                            <th>Noise</th>
                            <th>RF Stability</th>
                            <th title="Share of LQM samples where retries reached the frames sent: AREDN then shows ping quality alone, so a 100% quality hides heavy retries">Hidden retries</th>
                            <th>Quality Trend</th>
                            <th>SNR Trend</th>
                            <th>TX/RX Ratio</th>
                        </tr>
                    </thead>
                    <tbody>${rows}</tbody>
                </table>
            </div>
            <div class="health-footnote">
                <p><strong>LQM Blocked</strong> shows whether AREDN's Link Quality Manager is currently blocking the link and why (signal, distance, dtd, dup, quality, user). A blocked link is the most direct explanation for flapping &mdash; the node itself is tearing the link down.</p>
                <p><strong>SNR Asym</strong> is the gap between the SNR you hear from the peer and the SNR the peer hears from you (rev_snr). A large gap ("you hear them, they can't hear you") commonly drives one-directional flapping and is invisible in a single SNR figure.</p>
                <p><strong>Node-reported flaps</strong> counts peer link drops that a node we successfully polled reported about itself (from its LQM data) in the window. This is the real flap signal. The chip classifies the heuristic cause:</p>
                <ul>
                    <li><strong>Node outage</strong> &mdash; link drops coincided with the source or peer node going offline (reboot, power loss, unreachable). DTD and Xlink (wired) drops are always attributed to the node since physical cables do not independently flap.</li>
                    <li><strong>RF instability</strong> &mdash; the RF link dropped with no corresponding node outage, indicating actual wireless signal issues such as interference, marginal SNR, or environmental factors.</li>
                    <li><strong>Mixed</strong> (e.g. "3 link / 2 node") &mdash; some drops were caused by node outages and others by independent link instability.</li>
                </ul>
                <p><strong>Scanner-to-node</strong> counts times <em>this scanner</em> could not reach the node, so a link looked down only because we lost our path to it &mdash; not because the peer link flapped. A high number here with low node-reported flaps means the problem is the collector's route to this node, not the node's RF links. (See also "Scanner unreachable polls" under Node Health.)</p>
                <p><strong>VoIP MOS</strong> is an estimated Mean Opinion Score (ITU-T E-model) from 1.0&ndash;4.5 computed from average latency, jitter, and packet loss. Scores above 4.0 are good for voice; below 3.5 most users will notice degradation.</p>
                <p><strong>RF Stability</strong> is the standard deviation of link quality over the measurement window. Low stddev with no dips below 50% is rated good; high variance or frequent quality dips indicates an unstable RF environment.</p>
            </div>
        `;
    },

    lqmPingCell(p) {
        if (!p) return '<span class="health-val health-unknown">-</span>';
        const q = p.quality_avg ?? p.prom_quality;
        const ms = p.rtt_avg ?? p.prom_ms;
        const tip = `our scans: ${p.quality_avg ?? '-'}% avg, ${p.quality_min ?? '-'}% min, ${p.rtt_avg ?? '-'} ms (${p.samples ?? 0} samples)`
            + (p.prom_quality != null ? ` · Prometheus now: ${p.prom_quality}%, ${p.prom_ms ?? '-'} ms` : '');
        return `<span class="health-val health-${p.rating || 'unknown'}" title="${this.escapeHtml(tip)}">${q != null ? Math.round(q) + '%' : '-'}${ms != null ? ' · ' + ms + ' ms' : ''}</span>`;
    },

    healthCell(value, suffix, rating) {
        if (value === null || value === undefined) return '<span class="health-val health-unknown">-</span>';
        return `<span class="health-val health-${rating || 'unknown'}">${this.escapeHtml(String(value))}${suffix}</span>`;
    },

    lqmTxCell(m) {
        if (m.masked_pct === null || m.masked_pct === undefined) return '<span class="health-val health-unknown">-</span>';
        const dirs = (m.directions || []).map(d => `${d.source} → ${d.target}: ${d.masked_pct}% of samples, quality ${d.reported_quality_avg}% shown, ${d.quality_avg}% counting transmit quality`).join('\n');
        return `<span class="health-val health-${m.rating || 'unknown'}" title="${this.escapeHtml((m.message ? m.message + '\n' : '') + dirs)}">${this.escapeHtml(String(m.masked_pct))}%</span>`;
    },

    trendCell(trend) {
        if (!trend) return '<span class="health-val health-unknown">-</span>';
        const arrow = trend === 'improving' ? '&#9650;' : trend === 'degrading' ? '&#9660;' : '&#9654;';
        const rating = trend === 'degrading' ? 'poor' : trend === 'improving' ? 'good' : 'marginal';
        return `<span class="health-val health-${rating}">${arrow} ${this.escapeHtml(trend)}</span>`;
    },

    flapCell(flapping) {
        if (!flapping) return '<span class="health-val health-unknown">-</span>';
        // Headline = node-reported peer downs (de-conflated). Fall back to the
        // event-based flap_count only when the pair summary is unavailable.
        const count = (flapping.logged_downs !== undefined && flapping.logged_downs !== null)
            ? flapping.logged_downs : flapping.flap_count;
        if (count === undefined || count === null) return '<span class="health-val health-unknown">-</span>';
        const reason = flapping.top_block_reason
            ? ` <span class="flap-cause flap-link" title="Dominant LQM block reason">${this.escapeHtml(flapping.top_block_reason)}</span>`
            : '';
        const cause = flapping.cause_label
            ? ` <span class="flap-cause flap-${flapping.cause || 'unknown'}" title="Cause heuristic from connectivity events">${this.escapeHtml(flapping.cause_label)}</span>`
            : '';
        if (!count && !reason) return `<span class="health-val health-good">0</span>${cause}`;
        const rating = count >= 8 ? 'poor' : count >= 3 ? 'marginal' : (flapping.rating || 'good');
        const title = `${count} node-reported peer down(s) in window`;
        return `<span class="health-val health-${rating}" title="${this.escapeAttr(title)}">${count}${cause}${reason}</span>`;
    },

    scannerCell(flapping) {
        if (!flapping) return '<span class="health-val health-unknown">-</span>';
        // Times this scanner could not reach the node — NOT a peer flap.
        const lost = (flapping.scanner_unreachable || 0) + (flapping.inferred_downs || 0);
        if (!lost) return '<span class="health-val health-good">0</span>';
        const title = `${flapping.scanner_unreachable || 0} scanner-unreachable + ${flapping.inferred_downs || 0} inferred down — the scanner lost its path to this node (not a peer flap)`;
        return `<span class="health-val health-marginal" title="${this.escapeAttr(title)}">${lost}</span>`;
    },

    reachCell(reach) {
        if (!reach) return '<span class="health-val health-unknown">-</span>';
        let rating = 'unknown', label = reach.reach_status || '?';
        if (reach.reach_status === 'polled') { rating = 'good'; label = 'polled'; }
        else if (reach.reach_status === 'via_mesh') {
            rating = reach.mesh_probe_status === 'confirmed' ? 'good' : 'marginal';
            label = reach.mesh_probe_status === 'confirmed' ? 'via mesh ✓' : 'via mesh';
        }
        else if (reach.reach_status === 'down') {
            rating = 'poor';
            label = reach.mesh_probe_status === 'failed' ? 'down (no route)' : 'down';
        }
        else if (reach.reach_status === 'link_only') { rating = 'unknown'; label = 'link-only'; }
        let title = '';
        if (reach.mesh_prober) {
            const verb = reach.mesh_probe_status === 'confirmed' ? 'can reach it'
                : reach.mesh_probe_status === 'failed' ? 'hears RF but cannot route to it' : '';
            if (verb) title = `mesh probe: ${reach.mesh_prober} ${verb}`;
        }
        return `<span class="health-val health-${rating}" title="${this.escapeAttr(title)}">${this.escapeHtml(label)}</span>`;
    },

    blockCell(block) {
        if (!block || block.blocked === null || block.blocked === undefined) {
            return '<span class="health-val health-unknown">-</span>';
        }
        if (!block.blocked) return '<span class="health-val health-good">No</span>';
        return `<span class="health-val health-poor" title="LQM is blocking this link">BLOCKED: ${this.escapeHtml(block.reason || 'unspecified')}</span>`;
    },

    snrAsymCell(asym) {
        if (!asym || asym.delta === null || asym.delta === undefined) {
            return '<span class="health-val health-unknown">-</span>';
        }
        const title = asym.details || '';
        return `<span class="health-val health-${asym.rating || 'unknown'}" title="${this.escapeAttr(title)}">${this.escapeHtml(String(asym.delta))} dB</span>`;
    },

    initCharts() {
        if (this.charts.quality) return;
        const baseOptions = {
            responsive: true,
            maintainAspectRatio: false,
            interaction: { intersect: false, mode: 'index' },
            scales: { x: { type: 'time' }, y: { beginAtZero: true } },
            plugins: { legend: { display: true, position: 'top' } }
        };
        const thinLine = { borderWidth: 1, pointRadius: 0 };

        this.charts.quality = new Chart(document.getElementById('node-page-quality-chart'), {
            type: 'line',
            data: { datasets: [{ label: 'Quality %', borderColor: '#27ae60', data: [], ...thinLine, borderWidth: 2 }] },
            options: { ...baseOptions, scales: { ...baseOptions.scales, y: { beginAtZero: true, max: 100 } } }
        });

        this.charts.snr = new Chart(document.getElementById('node-page-snr-chart'), {
            type: 'line',
            data: { datasets: [{ label: 'SNR dB', borderColor: '#8e44ad', data: [], ...thinLine, borderWidth: 2 }] },
            options: baseOptions
        });

        this.charts.ping = new Chart(document.getElementById('node-page-ping-chart'), {
            type: 'line',
            data: {
                datasets: [
                    { label: 'Avg', borderColor: '#f39c12', data: [], ...thinLine, borderWidth: 2 },
                    { label: 'Min', borderColor: '#27ae60', data: [], ...thinLine, borderDash: [4, 2] },
                    { label: 'Max', borderColor: '#e74c3c', data: [], ...thinLine, borderDash: [4, 2] },
                    { label: 'Jitter', borderColor: '#8e44ad', data: [], ...thinLine, borderDash: [6, 3] },
                    { label: 'Loss %', borderColor: '#95a5a6', data: [], ...thinLine, borderDash: [2, 2], yAxisID: 'yLoss' }
                ]
            },
            options: {
                ...baseOptions,
                scales: {
                    x: { type: 'time' },
                    y: { beginAtZero: true, position: 'left', title: { display: true, text: 'ms' } },
                    yLoss: { beginAtZero: true, max: 100, position: 'right', grid: { drawOnChartArea: false }, title: { display: true, text: 'Loss %' } }
                }
            }
        });

        this.charts.throughput = new Chart(document.getElementById('node-page-throughput-chart'), {
            type: 'line',
            data: {
                datasets: [
                    { label: 'TX Mbps', borderColor: '#3498db', data: [], ...thinLine, borderWidth: 2 },
                    { label: 'RX Mbps', borderColor: '#e67e22', data: [], ...thinLine, borderWidth: 2 }
                ]
            },
            options: baseOptions
        });

        const loadCanvas = document.getElementById('node-page-load-chart');
        if (loadCanvas) {
            this.charts.load = new Chart(loadCanvas, {
                type: 'line',
                data: {
                    datasets: [
                        { label: '1 min', borderColor: '#e74c3c', data: [], ...thinLine, borderWidth: 2 },
                        { label: '5 min', borderColor: '#f39c12', data: [], ...thinLine },
                        { label: '15 min', borderColor: '#27ae60', data: [], ...thinLine }
                    ]
                },
                options: baseOptions
            });
        }

        const memCanvas = document.getElementById('node-page-mem-chart');
        if (memCanvas) {
            this.charts.mem = new Chart(memCanvas, {
                type: 'line',
                data: { datasets: [{ label: 'Free KB', borderColor: '#16a085', data: [], ...thinLine, borderWidth: 2 }] },
                options: baseOptions
            });
        }
    },

    async runLinkTest(source, target, type, button) {
        const original = button.textContent;
        button.disabled = true;
        button.textContent = type === 'ping' ? 'Pinging...' : 'Testing...';
        try {
            const response = await fetch(`/api/rf-stats/test/${encodeURIComponent(source)}/${encodeURIComponent(target)}?type=${type}`, { method: 'POST' });
            const result = await response.json();
            if (!response.ok || !result.success) throw new Error(result.error || 'Test failed');
            this.addTestResult(type, source, target, result.result || result);
            this.showToast('success', type === 'ping' ? 'Ping Complete' : 'iPerf Complete', `${source} -> ${target}`);
            await this.load();
        } catch (error) {
            this.addTestResult(type, source, target, null, error.message);
            this.showToast('error', 'Test Failed', error.message);
        } finally {
            button.disabled = false;
            button.textContent = original;
        }
    },

    async runTraceroute(source, target, button) {
        const original = button ? button.textContent : '';
        if (button) { button.disabled = true; button.textContent = 'Tracing...'; }
        const container = document.getElementById('node-traceroute-results');
        if (container) {
            container.innerHTML = `<p class="loading">Tracing ${this.escapeHtml(source)} &rarr; ${this.escapeHtml(target)}&hellip;</p>`;
        }
        try {
            const response = await fetch(
                `/api/rf-stats/test/${encodeURIComponent(source)}/${encodeURIComponent(target)}?type=traceroute`,
                { method: 'POST' }
            );
            const data = await response.json();
            if (!response.ok || !data.success) throw new Error(data.error || 'Traceroute failed');
            this.renderTraceroute(source, target, data.result);
            this.showToast('success', 'Traceroute Complete', `${source} → ${target}`);
        } catch (error) {
            if (container) container.innerHTML = `<p class="error">${this.escapeHtml(error.message)}</p>`;
            this.showToast('error', 'Traceroute Failed', error.message);
        } finally {
            if (button) { button.disabled = false; button.textContent = original; }
        }
    },

    renderTraceroute(source, target, result) {
        const container = document.getElementById('node-traceroute-results');
        if (!container) return;
        const hops = (result && result.hops) || [];
        const rows = hops.map(h => `
            <tr>
                <td>${h.hop}</td>
                <td>${h.timeout ? '<span class="health-val health-poor">* * *</span>' : this.escapeHtml(h.host || h.ip || '?')}</td>
                <td>${this.escapeHtml(h.ip || '')}</td>
                <td>${h.ms !== null && h.ms !== undefined ? this.fmt(h.ms) + ' ms' : '-'}</td>
            </tr>`).join('');
        container.innerHTML = `
            <p class="trace-head">From <strong>${this.escapeHtml(result.source || source)}</strong>
               to <strong>${this.escapeHtml(result.target || target)}</strong> &mdash; ${hops.length} hop(s)</p>
            <table class="info-table">
                <thead><tr><th>#</th><th>Host</th><th>IP</th><th>RTT</th></tr></thead>
                <tbody>${rows || '<tr><td colspan="4" class="log-empty">No hops returned</td></tr>'}</tbody>
            </table>`;
    },

    addTestResult(type, source, target, result, error = null) {
        this.testResults.unshift({
            type,
            source,
            target,
            result,
            error,
            timestamp: new Date()
        });
        this.testResults = this.testResults.slice(0, 20);
        this.renderTestResults();
    },

    renderTestResults() {
        const pingContainer = document.getElementById('node-ping-results');
        const iperfContainer = document.getElementById('node-iperf-results');
        if (!pingContainer || !iperfContainer) return;

        const pings = this.testResults.filter(r => r.type === 'ping');
        const iperfs = this.testResults.filter(r => r.type === 'iperf');

        if (!pings.length) {
            pingContainer.innerHTML = '<p class="log-empty">No ping tests run yet.</p>';
        } else {
            const rows = pings.map(item => {
                const r = item.result;
                const err = item.error;
                return `<tr class="${err ? 'test-row-failed' : ''}">
                    <td>${this.escapeHtml(item.source)}</td>
                    <td>${this.escapeHtml(item.target)}</td>
                    <td>${err ? '-' : this.formatNumber(r.min)}</td>
                    <td>${err ? '-' : this.formatNumber(r.avg)}</td>
                    <td>${err ? '-' : this.formatNumber(r.max)}</td>
                    <td>${err ? '-' : this.formatNumber(r.jitter)}</td>
                    <td>${err ? '-' : this.formatNumber(r.loss)}</td>
                    <td>${err ? `<span class="test-result-error">${this.escapeHtml(err)}</span>` : ''}</td>
                    <td>${this.formatDate(item.timestamp)}</td>
                </tr>`;
            }).join('');
            pingContainer.innerHTML = `
                <table class="info-table">
                    <thead><tr><th>Source</th><th>Target</th><th>Min (ms)</th><th>Avg (ms)</th><th>Max (ms)</th><th>Jitter (ms)</th><th>Loss (%)</th><th>Error</th><th>Time</th></tr></thead>
                    <tbody>${rows}</tbody>
                </table>`;
        }

        if (!iperfs.length) {
            iperfContainer.innerHTML = '<p class="log-empty">No iPerf3 tests run yet.</p>';
        } else {
            const rows = iperfs.map(item => {
                const r = item.result;
                const err = item.error;
                return `<tr class="${err ? 'test-row-failed' : ''}">
                    <td>${this.escapeHtml(item.source)}</td>
                    <td>${this.escapeHtml(item.target)}</td>
                    <td>${err ? '-' : this.formatNumber(r.tx_mbps)}</td>
                    <td>${err ? '-' : this.formatNumber(r.rx_mbps)}</td>
                    <td>${err ? `<span class="test-result-error">${this.escapeHtml(err)}</span>` : ''}</td>
                    <td>${this.formatDate(item.timestamp)}</td>
                </tr>`;
            }).join('');
            iperfContainer.innerHTML = `
                <table class="info-table">
                    <thead><tr><th>Source</th><th>Target</th><th>TX (Mbps)</th><th>RX (Mbps)</th><th>Error</th><th>Time</th></tr></thead>
                    <tbody>${rows}</tbody>
                </table>`;
        }
    },

    formatNumber(value) {
        if (value === null || value === undefined || Number.isNaN(Number(value))) return 'N/A';
        return Number(value).toFixed(2).replace(/\\.00$/, '');
    },

    setStatus(text) {
        document.getElementById('node-page-status').textContent = text;
    },

    /** Last seen / last ping / last SSH, red when older than 3 scans (SSH: 3 of its rounds). */
    renderContactRows(node, c) {
        const cell = (v, tip) => {
            if (!v || !v.at) return '<span class="contact-stale">never</span>';
            return `<span class="${v.stale ? 'contact-stale' : ''}" title="${this.escapeHtml(tip)}">${this.formatDate(v.at.replace(' ', 'T'))}</span>`;
        };
        if (!c) return `<tr><td>Last Seen:</td><td>${this.formatDate(node.last_seen)}</td></tr>`;
        const n = c.stale_scans || 3;
        const scanTip = `Red: more than ${n} scans ago (before ${c.cutoff})`;
        const seen = c.last_seen ? cell(c.last_seen, `Last answered the scanner's poll. ${scanTip}`) : this.formatDate(node.last_seen);
        let ping = '<span class="contact-stale">never</span>';
        if (c.last_ping) {
            ping = cell(c.last_ping, `Newest answer to a scanner poll or a neighbour's ping. ${scanTip}`)
                + (c.last_ping.via ? ` <small>(ping via ${this.escapeHtml(c.last_ping.via)})</small>` : ' <small>(scanner poll)</small>');
        }
        let ssh = '<small>not read over SSH</small>';
        if (c.last_ssh) {
            ssh = cell(c.last_ssh, `Last successful SSH login. Red: more than ${n} SSH rounds ago`);
            if (c.last_ssh.error) ssh += ` <small class="contact-stale">(last try ${this.escapeHtml(c.last_ssh.last_try || '')}: ${this.escapeHtml(c.last_ssh.error)})</small>`;
        }
        return `<tr><td>Last Seen:</td><td>${seen}</td></tr>
                <tr><td>Last Ping:</td><td>${ping}</td></tr>
                <tr><td>Last SSH Login:</td><td>${ssh}</td></tr>`;
    },

    /** Two cells for a link's peer: last ping, last SSH (node_contact.contacts). */
    peerContactCells(c) {
        const cell = (v, extra) => {
            if (!v || !v.at) return '<td><span class="contact-stale">never</span></td>';
            return `<td><span class="${v.stale ? 'contact-stale' : ''}" title="${this.escapeHtml(v.at + (extra || ''))}">${this.formatDate(v.at.replace(' ', 'T'))}</span></td>`;
        };
        if (!c) return '<td>N/A</td><td>N/A</td>';
        const ping = cell(c.last_ping, c.last_ping && c.last_ping.via ? `, ping via ${c.last_ping.via}` : ', scanner poll');
        const ssh = c.last_ssh ? cell(c.last_ssh, c.last_ssh.error ? ` (last error: ${c.last_ssh.error})` : '')
            : '<td><small>not read over SSH</small></td>';
        return ping + ssh;
    },

    formatDate(value) {
        return value ? new Date(value).toLocaleString() : 'N/A';
    },

    escapeHtml(value) {
        return String(value ?? '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    },

    escapeAttr(value) {
        return this.escapeHtml(value).replace(/`/g, '&#96;');
    },

    // Mesh address (<name>.local.mesh, made from the MAC) and the LAN
    // (br-lan) address the scanner stores: both reach the same node.
    renderIps(lan, mesh) {
        if (!mesh || mesh === lan) return this.renderNodeIpLink(lan);
        const hint = (t) => `<small class="form-hint" style="display:inline">${t}</small>`;
        return `${hint('Mesh')} ${this.renderNodeIpLink(mesh)}`
            + (lan ? ` · ${hint('LAN')} ${this.renderNodeIpLink(lan)}` : '')
            + `<br><small>The mesh address is what ${this.escapeHtml(this.nodeName)}.local.mesh resolves to; the LAN address is the first of the block it gives to devices plugged into it.</small>`;
    },

    renderNodeIpLink(ip) {
        if (!ip) return 'N/A';
        const address = String(ip).trim();
        return `<a href="${this.escapeAttr(`http://${address}`)}" target="_blank" rel="noopener noreferrer">${this.escapeHtml(address)}</a>`;
    },

    getNodeStatusText(node) {
        const reach = this.data && this.data.reach;
        if (node.is_link_only || (reach && reach.reach_status === 'link_only')) {
            return node.observed_status === 'removed' ? 'Link-only / removed' : 'Link-only / not pollable';
        }
        if (reach) {
            const prober = reach.mesh_prober;
            if (reach.reach_status === 'polled') return 'Polled (scanner reached it)';
            if (reach.reach_status === 'via_mesh') {
                return reach.mesh_probe_status === 'confirmed'
                    ? `Reachable via mesh — confirmed by ${prober}`
                    : "Reachable via mesh (a neighbor reports it; scanner can't poll it)";
            }
            if (reach.reach_status === 'down') {
                return reach.mesh_probe_status === 'failed'
                    ? `Down — ${prober} hears it on RF but can't route to it`
                    : 'Down / unseen (no reachable node reports a live link)';
            }
        }
        // Fallback before reachability data is available.
        return node.is_active === 1 ? 'Active' : 'Inactive';
    },

    showToast(type, title, message) {
        const container = document.getElementById('toast-container');
        const toast = document.createElement('div');
        toast.className = `toast toast-${type}`;
        toast.innerHTML = `
            <div class="toast-content">
                <div class="toast-title">${this.escapeHtml(title)}</div>
                <div class="toast-message">${this.escapeHtml(message)}</div>
            </div>
            <button class="toast-close" type="button">&times;</button>
        `;
        toast.querySelector('button').addEventListener('click', () => toast.remove());
        container.appendChild(toast);
        setTimeout(() => toast.remove(), 7000);
    }
};

document.addEventListener('DOMContentLoaded', () => NodePage.init());
