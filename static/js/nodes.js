/**
 * AREDN Network Monitor - Nodes Database Module
 * Displays all nodes ever scanned. The node name opens its full page
 * (/nodes/<name>), which has the callsign's QRZ lookup.
 */

const NodesModule = {
    nodes: [],
    filteredNodes: [],
    networkData: { nodes: [], edges: [] },
    initialized: false,

    init() {
        if (this.initialized) return;
        this.initEventListeners();
        this.initialized = true;
        console.log('Nodes module initialized');
    },

    initEventListeners() {
        const searchInput = document.getElementById('nodes-search');
        const statusFilter = document.getElementById('nodes-status-filter');
        const typeFilter = document.getElementById('nodes-type-filter');
        const sortSelect = document.getElementById('nodes-sort');

        if (searchInput) {
            // Global search's callsign result: /?nodes-search=<call>#/nodes
            const preset = new URLSearchParams(location.search).get('nodes-search');
            if (preset) searchInput.value = preset;
            searchInput.addEventListener('input', () => this.filterNodes());
        }
        if (statusFilter) {
            statusFilter.addEventListener('change', () => this.filterNodes());
        }
        document.getElementById('nodes-infra-filter')?.addEventListener('change', () => this.filterNodes());
        document.getElementById('nodes-export')?.addEventListener('click', () => this.exportCsv());
        if (typeFilter) {
            typeFilter.addEventListener('change', () => this.filterNodes());
        }
        if (sortSelect) {
            sortSelect.addEventListener('change', () => this.filterNodes());
        }
    },

    async loadNodes() {
        try {
            const response = await fetch('/api/nodes/all');
            this.nodes = await response.json();
            await this.loadNetworkData();
            this.filterNodes();
        } catch (error) {
            console.error('Error loading nodes:', error);
        }
    },

    async loadNetworkData() {
        try {
            const response = await fetch('/api/network');
            this.networkData = response.ok ? await response.json() : { nodes: [], edges: [] };
        } catch (error) {
            console.error('Error loading network data for node filters:', error);
            this.networkData = { nodes: [], edges: [] };
        }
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

    renderNodeIpLink(ip) {
        if (!ip) return 'N/A';
        const address = String(ip).trim();
        return `<a href="${this.escapeAttr(`http://${address}`)}" target="_blank" rel="noopener noreferrer">${this.escapeHtml(address)}</a>`;
    },

    // Infrastructure node names (from node rows and the network graph).
    getInfrastructureNodeNames() {
        const names = new Set((this.nodes || []).filter(n => n.is_infrastructure).map(n => n.name).filter(Boolean));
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

    getSelectedNodeNames() {
        const selected = new Set(
            this.nodes
                .filter(node => node.is_selected)
                .map(node => node.name)
                .filter(Boolean)
        );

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

    // Map an edge link_type to one of our coarse filter buckets.
    linkTypeBucket(linkType) {
        const t = String(linkType || '').toUpperCase();
        if (t === 'RF') return 'rf';
        if (t === 'DTD') return 'dtd';
        if (t === 'WIREGUARD' || t === 'WG') return 'wireguard';
        if (t === 'TUN' || t === 'TUNNEL' || t === 'VTUN') return 'tunnel';
        return null;
    },

    // Node names that participate in at least one link of the given bucket.
    nodesWithLinkType(bucket) {
        const names = new Set();
        for (const edge of this.networkData.edges || []) {
            if (this.linkTypeBucket(edge.link_type) === bucket) {
                if (edge.from) names.add(edge.from);
                if (edge.to) names.add(edge.to);
            }
        }
        return names;
    },

    filterNodes() {
        const search = (document.getElementById('nodes-search')?.value || '').toLowerCase();
        // Which nodes comes from the shared filter bar (global-filter.js writes
        // #nodes-scope); the page's own select is node status only.
        const scope = document.getElementById('nodes-scope')?.value || 'all';
        const status = document.getElementById('nodes-status-filter')?.value || 'all';
        const typeFilter = document.getElementById('nodes-type-filter')?.value || 'all';
        const sortBy = document.getElementById('nodes-sort')?.value || 'alpha';
        const infra = document.getElementById('nodes-infra-filter')?.value || 'all';

        const now = Date.now();
        const ms24h = 24 * 60 * 60 * 1000;
        const ms7d = 7 * ms24h;
        const selectedNames = scope === 'selected' ? this.getSelectedNodeNames() : null;
        const selectedConnectedNames = scope === 'selected-connected' ? this.getSelectedConnectedNodeNames() : null;
        const infraNames = scope.startsWith('infrastructure') ? this.getInfrastructureNodeNames() : null;
        const infraSet = scope === 'infrastructure-connected' ? this.withConnected(infraNames) : infraNames;
        const typeNames = typeFilter !== 'all' ? this.nodesWithLinkType(typeFilter) : null;

        // The neighbours that report a link-only node are not searched: "w0gq"
        // would otherwise list every node a w0gq radio can hear.
        this.filteredNodes = this.nodes.filter(node => {
            const name = (node.name || '').toLowerCase();
            const ip = (node.ip || '').toLowerCase();
            const model = (node.model || '').toLowerCase();
            const firmware = (node.firmware_version || '').toLowerCase();
            const description = (node.description || '').toLowerCase();
            const rfFreq = (node.rf_frequency || '').toLowerCase();
            const rfChannel = (node.rf_channel || '').toLowerCase();
            const services = (node.services_list || []).map(s => (s.name || '').toLowerCase()).join(' ');
            const observedStatus = (node.observed_status || '').toLowerCase();
            const macHints = [...(node.mac_peers || []), node.mac_probably || ''].join(' ').toLowerCase();

            const matchesSearch = !search ||
                name.includes(search) ||
                ip.includes(search) ||
                model.includes(search) ||
                firmware.includes(search) ||
                description.includes(search) ||
                rfFreq.includes(search) ||
                rfChannel.includes(search) ||
                services.includes(search) ||
                macHints.includes(search) ||
                observedStatus.includes(search);

            let matchesScope = true;
            if (scope === 'selected') {
                matchesScope = selectedNames.has(node.name);
            } else if (scope === 'selected-connected') {
                matchesScope = selectedConnectedNames.has(node.name);
            } else if (infraSet) {
                matchesScope = infraSet.has(node.name);
            }

            let matchesStatus = true;
            if (status === 'active') {
                matchesStatus = node.is_active === 1 && !node.is_link_only;
            } else if (status === 'link-only') {
                matchesStatus = !!node.is_link_only;
            } else if (status === 'inactive') {
                matchesStatus = node.is_active !== 1 && !node.is_stored;
            } else if (status === 'stored') {
                matchesStatus = !!node.is_stored;
            } else if (status === '24h') {
                const lastSeen = node.last_seen ? new Date(node.last_seen).getTime() : 0;
                matchesStatus = (now - lastSeen) < ms24h;
            } else if (status === '7d') {
                const lastSeen = node.last_seen ? new Date(node.last_seen).getTime() : 0;
                matchesStatus = (now - lastSeen) < ms7d;
            }

            const matchesType = !typeNames || typeNames.has(node.name);

            const matchesInfra = InfraFilter.matchesNode(node, infra);

            return matchesSearch && matchesScope && matchesStatus && matchesType && matchesInfra;
        });

        // Sort
        this.filteredNodes.sort((a, b) => {
            if (sortBy === 'alpha') {
                return (a.name || '').localeCompare(b.name || '');
            } else if (sortBy === 'last-seen') {
                const aTime = a.last_seen ? new Date(a.last_seen).getTime() : 0;
                const bTime = b.last_seen ? new Date(b.last_seen).getTime() : 0;
                return bTime - aTime; // Most recent first
            } else if (sortBy === 'firmware') {
                return (a.firmware_version || '').localeCompare(b.firmware_version || '');
            } else if (sortBy === 'model') {
                return (a.model || '').localeCompare(b.model || '');
            }
            return 0;
        });

        this.renderTable();
        const countEl = document.getElementById('nodes-total-count');
        if (countEl) countEl.textContent = this.filteredNodes.length;
    },


    renderTable() {
        const tbody = document.getElementById('nodes-table-body');
        if (!tbody) return;

        if (this.filteredNodes.length === 0) {
            tbody.innerHTML = '<tr><td colspan="10" class="nodes-empty">No nodes found</td></tr>';
            return;
        }

        let html = '';
        for (const node of this.filteredNodes) {
            const statusClass = node.is_link_only ? 'status-link-only' : (node.is_active === 1 ? 'status-active'
                : node.is_stored ? 'status-stored' : 'status-inactive');
            const statusText = node.is_link_only
                ? (node.observed_status === 'removed' ? 'Link-only Removed' : 'Link-only')
                : (node.is_active === 1 ? (node.is_stored ? 'Active (tagged Stored)' : 'Active') : node.is_stored ? 'Stored' : 'Inactive');
            const lastSeen = node.last_seen ? new Date(node.last_seen).toLocaleString() : 'Never';
            const servicesCount = (node.services_list || []).length;
            const nodeName = node.name || '';
            const encodedName = encodeURIComponent(nodeName);

            const ipLink = this.renderNodeIpLink(node.ip);
            const nameLink = `<a href="/nodes/${encodedName}" title="Open ${this.escapeAttr(nodeName)}'s page">${this.escapeHtml(nodeName)}</a>`;
            const modelText = node.is_link_only ? 'Not polled' : (node.model || 'Unknown');
            const firmwareText = node.is_link_only ? 'Not polled' : (node.firmware_version || 'Unknown');
            const wanText = node.is_link_only || node.mesh_gateway == null ? '-' : (node.mesh_gateway ? 'Yes' : 'No');
            const deleteButton = `<button class="btn btn-small btn-danger" data-node-action="delete" data-node-name="${encodedName}"${node.is_link_only && node.observed_status !== 'removed' ? ' title="Another node still lists it: it comes back on the next scan"' : ''}>Delete</button>`;

            html += `
                <tr>
                    <td><strong>${nameLink}</strong>${node.mac_peers || node.mac_probably ? R7.macHint(node.mac_peers, node.mac_probably) : ''}${typeof Notes !== 'undefined' ? Notes.indicator(nodeName) : ''}</td>
                    <td>${ipLink}</td>
                    <td>${this.escapeHtml(modelText)}</td>
                    <td>${this.escapeHtml(firmwareText)}</td>
                    <td><span class="status-badge ${statusClass}">${statusText}</span></td>
                    <td>${this.escapeHtml(lastSeen)}</td>
                    <td>${node.links_count || 0}</td>
                    <td>${servicesCount}</td>
                    <td title="Shares its internet (WAN) connection with the mesh (AREDN mesh gateway)">${wanText}</td>
                    <td>
                        <a class="btn btn-small btn-secondary" href="/nodes/${encodedName}">Full</a>
                        ${deleteButton}
                    </td>
                </tr>
            `;
        }
        tbody.innerHTML = html;

        tbody.querySelectorAll('[data-node-action]').forEach(button => {
            button.addEventListener('click', () => {
                const name = decodeURIComponent(button.dataset.nodeName || '');
                if (button.dataset.nodeAction === 'delete') {
                    this.deleteNode(name);
                }
            });
        });
    },

    async deleteNode(name) {
        if (!confirm(`Are you sure you want to delete node "${name}" and all its related data (links, services, history)?`)) {
            return;
        }

        try {
            const response = await fetch(`/api/nodes/delete/${encodeURIComponent(name)}`, {
                method: 'POST'
            });
            const result = await response.json();

            if (result.success) {
                showToast('success', 'Node Deleted', `${name} has been removed`);
                // Close detail panel if it was open for this node
                // Reload the table
                this.loadNodes();
            } else {
                showToast('error', 'Delete Failed', result.error || 'Unknown error');
            }
        } catch (error) {
            console.error('Error deleting node:', error);
            showToast('error', 'Delete Failed', 'Network error');
        }
    },

    // Aggregate the flap report (directional rows) into per-peer totals for the
    // selected node, separating node-reported peer flaps from scanner-to-node loss.



    /** The rows shown now (filters and sort applied) as a CSV download (TODO #83). */
    exportCsv() {
        const cols = [
            ['name', n => n.name], ['status', n => this.getNodeStatusText(n)], ['ip', n => n.ip],
            ['model', n => n.model], ['firmware', n => n.firmware_version],
            ['rf_frequency_mhz', n => n.rf_frequency], ['rf_width_mhz', n => n.rf_chanbw],
            ['infrastructure', n => n.is_infrastructure ? 'yes' : ''], ['site', n => n.infrastructure_site],
            ['tags', n => ['permanent', 'event', 'stored'].filter(t => n[`is_${t}`]).join(' ')],
            ['selected', n => n.is_selected ? 'yes' : ''], ['lat', n => n.lat], ['lon', n => n.lon],
            ['services', n => (n.services_list || []).length], ['first_seen', n => n.first_seen],
            ['last_seen', n => n.last_seen], ['description', n => n.description],
        ];
        const cell = v => {
            const s = String(v ?? '');
            // Quote when needed; a leading = + - @ would be read as a formula by spreadsheets.
            const safe = /^[=+\-@]/.test(s) && !/^-?\d/.test(s) ? `'${s}` : s;
            return /[",\n\r]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe;
        };
        const rows = [cols.map(c => c[0]).join(',')].concat(
            (this.filteredNodes || []).map(n => cols.map(c => cell(c[1](n))).join(',')));
        const blob = new Blob([rows.join('\r\n') + '\r\n'], { type: 'text/csv' });
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = `aredn-nodes-${new Date().toISOString().slice(0, 10)}.csv`;
        document.body.appendChild(a);
        a.click();
        setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
    },

    getNodeStatusText(node) {
        if (node.is_link_only) {
            return node.observed_status === 'removed' ? 'Link-only / removed' : 'Link-only / not pollable';
        }
        if (node.is_stored) return node.is_active === 1 ? 'Active (tagged Stored)' : 'Stored (retired)';
        return node.is_active === 1 ? 'Active' : 'Inactive';
    }
};

// Re-draw the table's pinned-note flags once the pinned notes arrive or change.
document.addEventListener('notes:pinned', () => {
    if (NodesModule.filteredNodes?.length) NodesModule.renderTable();
});
