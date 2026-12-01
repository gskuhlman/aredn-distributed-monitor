/**
 * AREDN Network Monitor - Network Visualization
 * Uses vis.js for interactive network graph
 */

// Global state
let network = null;
let nodesDataset = null;
let edgesDataset = null;
let socket = null;
let selectedNode = null;
let knownNodes = new Set();  // Track known nodes for drop detection
let isInitialLoad = true;    // Track if this is the first load (for physics)
let droppedNodes = new Map(); // Track dropped nodes with timestamp: {nodeId: {timestamp, nodeData}}
let isPinging = false;       // Track if continuous ping is active
let pingTargetNode = null;   // Track which node is being pinged
let pingIntervalId = null;   // Interval ID for REST API ping
let fullNetworkData = { nodes: [], edges: [] };

// How long to keep dropped nodes visible (15 minutes in milliseconds)
const DROPPED_NODE_VISIBILITY_MS = 15 * 60 * 1000;

// LocalStorage key for node positions
const POSITIONS_STORAGE_KEY = 'aredn_node_positions';

// Layout saved to the server database via the Save Node Layout button.
// Used as a fallback under localStorage so the arrangement survives
// browser-storage resets and nodes that leave and rejoin the mesh.
let serverPositions = {};

function getGraphFilters() {
    return {
        rfOnly: document.getElementById('filter-rf-only')?.checked || false,
        selectedOnly: document.getElementById('scan-selected-only')?.checked || false,
        infraOnly: document.getElementById('filter-infra-only')?.checked || false,
        selectedView: document.getElementById('filter-selected-view')?.checked || false,
        neighbours: document.getElementById('filter-neighbours')?.checked || false,
        infra: document.getElementById('filter-infra')?.value || 'all'
    };
}

function filterNetworkData(data) {
    if (!data || !data.nodes || !data.edges) {
        return { nodes: [], edges: [] };
    }

    const filters = getGraphFilters();
    let nodes = data.nodes.map(node => ({ ...node }));
    let edges = data.edges.map(edge => ({ ...edge }));

    if (filters.selectedOnly) {
        const selectedIds = new Set(nodes.filter(node => node.is_selected).map(node => node.id));
        nodes = nodes.filter(node => selectedIds.has(node.id));
        edges = edges.filter(edge => selectedIds.has(edge.from) && selectedIds.has(edge.to));
    }

    // Infrastructure / selected nodes, plus (with + neighbours) every node one
    // RF or DtD hop from them and every node tagged permanent, like the
    // `-connected` scopes on the server.
    if (filters.infraOnly || filters.selectedView) {
        const keep = new Set(nodes.filter(node =>
            (filters.infraOnly && node.is_infrastructure) || (filters.selectedView && node.is_selected)).map(node => node.id));
        if (filters.neighbours) {
            const base = new Set(keep);
            for (const edge of edges) {
                const type = String(edge.link_type || '').toUpperCase();
                if (type !== 'RF' && type !== 'DTD') continue;
                if (base.has(edge.from)) keep.add(edge.to);
                if (base.has(edge.to)) keep.add(edge.from);
            }
            for (const node of nodes) if (node.is_permanent) keep.add(node.id);   // + permanent
        }
        nodes = nodes.filter(node => keep.has(node.id));
        edges = edges.filter(edge => keep.has(edge.from) && keep.has(edge.to));
    }

    if (filters.infra !== 'all') {
        const infraIds = new Set(nodes.filter(node => InfraFilter.matchesNode(node, filters.infra)).map(node => node.id));
        nodes = nodes.filter(node => infraIds.has(node.id));
        edges = edges.filter(edge => infraIds.has(edge.from) && infraIds.has(edge.to));
    }

    if (filters.rfOnly) {
        const rfNodeIds = new Set();
        const dtdEdgesToKeep = [];
        const rfEdges = edges.filter(edge => String(edge.link_type || '').toUpperCase() === 'RF');

        for (const edge of rfEdges) {
            rfNodeIds.add(edge.from);
            rfNodeIds.add(edge.to);
        }

        for (const edge of edges) {
            if (String(edge.link_type || '').toUpperCase() !== 'DTD') continue;
            if (rfNodeIds.has(edge.from) || rfNodeIds.has(edge.to)) {
                dtdEdgesToKeep.push(edge);
                rfNodeIds.add(edge.from);
                rfNodeIds.add(edge.to);
            }
        }

        edges = [...rfEdges, ...dtdEdgesToKeep];
        nodes = nodes.filter(node => rfNodeIds.has(node.id));
    }

    return { nodes, edges };
}

function renderCurrentNetwork(options = {}) {
    updateNetwork(filterNetworkData(fullNetworkData), options);
}

/**
 * Save node positions to localStorage
 */
function saveNodePositions() {
    const positions = {};
    nodesDataset.forEach(node => {
        if (node.x !== undefined && node.y !== undefined) {
            positions[node.id] = { x: node.x, y: node.y };
        }
    });
    localStorage.setItem(POSITIONS_STORAGE_KEY, JSON.stringify(positions));
}

/**
 * Load node positions from localStorage
 */
function loadNodePositions() {
    try {
        const stored = localStorage.getItem(POSITIONS_STORAGE_KEY);
        return stored ? JSON.parse(stored) : {};
    } catch (e) {
        console.error('Error loading positions:', e);
        return {};
    }
}

// DOM elements
const networkContainer = document.getElementById('network-container');
const sidePanel = document.getElementById('side-panel');
// Scanning settings and the Event Log are pages (#/settings, #/eventlog).
const settingsPanel = document.getElementById('settings-view');
const logPanel = document.getElementById('eventlog-view');
const panelTitle = document.getElementById('panel-title');
const panelContent = document.getElementById('panel-content');
const logContent = document.getElementById('log-content');
const statusIndicator = document.getElementById('status-indicator');
const statusText = document.getElementById('status-text');

// Event log state
let eventLog = [];

// Countdown timer state
let lastScanTime = null;
let pollInterval = 30;  // Default poll interval in seconds
let countdownInterval = null;

// Node colors
const NODE_COLORS = {
    normal: {
        background: '#97C2FC',
        border: '#2B7CE9',
        highlight: { background: '#D2E5FF', border: '#2B7CE9' }
    },
    firmwareMismatch: {
        background: '#FFA500',
        border: '#FF6600',
        highlight: { background: '#FFD280', border: '#FF6600' }
    },
    supernode: {
        background: '#9B59B6',
        border: '#8E44AD',
        highlight: { background: '#D7BDE2', border: '#8E44AD' }
    },
    dropped: {
        background: '#CCCCCC',
        border: '#e74c3c',
        highlight: { background: '#DDDDDD', border: '#e74c3c' }
    },
    inactive: {
        background: '#E0E0E0',
        border: '#999999',
        highlight: { background: '#EEEEEE', border: '#999999' }
    },
    // Scanner can't poll it, but a neighbor still reports a live link to it.
    viaMesh: {
        background: '#76D7C4',
        border: '#16A085',
        highlight: { background: '#A3E4D7', border: '#16A085' }
    },
    // Scanner can't poll it AND no reachable node reports a live link.
    down: {
        background: '#CCCCCC',
        border: '#e74c3c',
        highlight: { background: '#DDDDDD', border: '#e74c3c' }
    },
    linkOnly: {
        background: '#FADBD8',
        border: '#C0392B',
        highlight: { background: '#FDEDEC', border: '#C0392B' }
    }
};

// vis.js network options
const networkOptions = {
    nodes: {
        shape: 'dot',
        size: 25,
        font: {
            size: 12,
            color: '#333',
            multi: 'html'
        },
        borderWidth: 2,
        shadow: true,
        color: NODE_COLORS.normal,
        fixed: {
            x: false,
            y: false
        }
    },
    edges: {
        width: 2,
        smooth: {
            type: 'continuous',
            roundness: 0.5
        },
        shadow: true
    },
    physics: {
        enabled: true,
        barnesHut: {
            gravitationalConstant: -3000,
            centralGravity: 0.3,
            springLength: 200,
            springConstant: 0.04,
            damping: 0.09,
            avoidOverlap: 0.5
        },
        stabilization: {
            enabled: true,
            iterations: 150,
            updateInterval: 25
        }
    },
    interaction: {
        hover: true,
        tooltipDelay: 200,
        zoomView: true,
        dragNodes: true
    }
};

/**
 * Initialize the network visualization
 */
function initNetwork() {
    nodesDataset = new vis.DataSet([]);
    edgesDataset = new vis.DataSet([]);

    const data = {
        nodes: nodesDataset,
        edges: edgesDataset
    };

    network = new vis.Network(networkContainer, data, networkOptions);

    // Event handlers
    network.on('click', handleNetworkClick);
    network.on('hoverNode', handleNodeHover);
    network.on('blurNode', handleNodeBlur);

    // Disable physics after initial stabilization and save positions
    network.on('stabilized', function() {
        if (isInitialLoad) {
            console.log('Initial layout stabilized, disabling physics');
            network.setOptions({ physics: { enabled: false } });
            isInitialLoad = false;

            // Save all positions after initial layout
            const allPositions = network.getPositions();
            for (const nodeId in allPositions) {
                nodesDataset.update({
                    id: nodeId,
                    x: allPositions[nodeId].x,
                    y: allPositions[nodeId].y
                });
            }
            saveNodePositions();
        }
    });

    // Temporarily unfix node when dragging starts so it can be moved
    network.on('dragStart', function(params) {
        if (params.nodes.length > 0) {
            const nodeId = params.nodes[0];
            nodesDataset.update({
                id: nodeId,
                fixed: { x: false, y: false }
            });
        }
    });

    // Save node position after drag and fix it in place
    network.on('dragEnd', function(params) {
        if (params.nodes.length > 0) {
            const nodeId = params.nodes[0];
            const positions = network.getPositions([nodeId]);
            const pos = positions[nodeId];

            // Update node with position AND fixed property to prevent movement
            nodesDataset.update({
                id: nodeId,
                x: pos.x,
                y: pos.y,
                fixed: { x: true, y: true }
            });

            // Save to localStorage (fast local cache) AND to the server so the
            // placement is permanent: it survives the node being dropped,
            // rediscovered, or hidden by a filter, on any browser, until the
            // node is moved again or "Reset Node Positions" is pressed.
            saveNodePositions();
            persistNodePosition(nodeId, pos.x, pos.y);
        }
    });
}

/**
 * Persist a single node's position to the server (durable layout).
 * Merges into serverPositions so it is re-applied whenever the node reappears.
 */
async function persistNodePosition(nodeId, x, y) {
    serverPositions[nodeId] = { x, y };
    try {
        await fetch('/api/node-positions', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ positions: { [nodeId]: { x, y } } })
        });
    } catch (e) {
        console.error('Failed to persist node position to server:', e);
    }
}

/**
 * Handle click on network
 */
function handleNetworkClick(params) {
    if (params.nodes.length > 0) {
        const nodeId = params.nodes[0];
        showNodeDetails(nodeId);
    } else {
        hidePanel();
    }
}

/**
 * Handle node hover
 */
function handleNodeHover(params) {
    networkContainer.style.cursor = 'pointer';
}

/**
 * Handle node blur (mouse leave)
 */
function handleNodeBlur(params) {
    networkContainer.style.cursor = 'default';
}

/**
 * Show node details in side panel
 */
async function showNodeDetails(nodeId) {
    // Stop any active ping if switching to a different node
    if (isPinging && pingTargetNode !== nodeId) {
        stopNodePing();
    }

    selectedNode = nodeId;
    panelTitle.textContent = nodeId;

    const graphNode = nodesDataset.get(nodeId);
    if (graphNode && graphNode.is_link_only) {
        renderLinkOnlyNodeDetails(graphNode);
        sidePanel.classList.remove('hidden');
        return;
    }

    try {
        const response = await fetch(`/api/node/${encodeURIComponent(nodeId)}`);
        if (!response.ok) throw new Error('Node not found');

        const data = await response.json();
        renderNodeDetails(data);
        sidePanel.classList.remove('hidden');

    } catch (error) {
        console.error('Error fetching node details:', error);
        panelContent.innerHTML = '<p class="error">Failed to load node details</p>';
        sidePanel.classList.remove('hidden');
    }
}

function renderLinkOnlyNodeDetails(node) {
    const reportedLinks = node.reported_links || [];
    const linksHtml = reportedLinks.length > 0
        ? `
            <div class="node-links">
                <h3>Reported Links</h3>
                <table class="info-table">
                    <tr><th>Reporter</th><th>Type</th><th>Quality</th><th>SNR</th><th>MAC</th><th>Routability</th><th>Status</th><th>Last Seen</th></tr>
                    ${reportedLinks.map(link => `
                        <tr>
                            <td><a href="#" onclick="showNodeDetails('${link.reporter}'); return false;">${link.reporter}</a></td>
                            <td>${link.link_type || 'N/A'}</td>
                            <td>${link.quality !== null && link.quality !== undefined ? `${link.quality}%` : 'N/A'}</td>
                            <td>${link.snr || 'N/A'}</td>
                            <td>${link.mac_address || 'N/A'}</td>
                            <td>${link.routability_status || 'unknown'}</td>
                            <td>${link.status || 'N/A'}</td>
                            <td>${formatDate(link.last_seen)}</td>
                        </tr>
                    `).join('')}
                </table>
            </div>
        `
        : '';

    panelContent.innerHTML = `
        <div class="node-info">
            <h3>Link-Only Endpoint</h3>
            <table class="info-table">
                <tr><td>Name:</td><td>${node.id}</td></tr>
                <tr><td>Status:</td><td>Seen in link data only</td></tr>
                <tr><td>IP:</td><td>No routable IP known to this collector</td></tr>
                <tr><td>Reported By:</td><td>${reportedLinks.length || 'Unknown'}</td></tr>
                <tr><td>Identity Status:</td><td>${node.identity_status || 'lqm_only'}</td></tr>
                <tr><td>Routability Status:</td><td>${node.routability_status || 'unknown'}</td></tr>
                <tr><td>MAC Address:</td><td>${(node.mac_addresses || []).join(', ') || 'N/A'}</td></tr>
                <tr><td>Canonical IP:</td><td>${(node.canonical_ips || []).join(', ') || 'N/A'}</td></tr>
            </table>
            <label class="checkbox-label node-selected-control">
                <input type="checkbox" id="panel-node-selected" ${node.is_selected ? 'checked' : ''}>
                Include in selected nodes
            </label>
            <label class="checkbox-label node-selected-control" title="Towers / high sites: used by filters; diagnostics never suggest lowering their power">
                <input type="checkbox" id="panel-node-infrastructure" ${node.is_infrastructure ? 'checked' : ''}>
                Infrastructure node
            </label>
            ${renderBoundaryControl(node.scan_boundary)}
            <label class="checkbox-label node-selected-control">
                <input type="checkbox" id="panel-node-permanent" ${node.is_permanent ? 'checked' : ''}>
                Permanent infrastructure
            </label>
            <label class="checkbox-label node-selected-control">
                <input type="checkbox" id="panel-node-event" ${node.is_event ? 'checked' : ''}>
                Event infrastructure
            </label>
            <p class="node-warning">
                ${node.lqm_status_message || 'LQM-only neighbor'}
            </p>
            <p class="node-warning">
                Check whether the advertising node reports a routable canonical IP, whether DNS resolves the hostname, and whether discovery depth or a supernode boundary is stopping traversal.
            </p>
        </div>
        ${linksHtml}
        <div class="node-info">
            <h3>Useful Checks</h3>
            <table class="info-table">
                <tr><td>From collector:</td><td>Resolve and browse to this hostname if DNS should work</td></tr>
                <tr><td>On reporter:</td><td>Check the LQM tracker entry for routable and canonical_ip</td></tr>
                <tr><td>Scan settings:</td><td>Confirm max depth and supernode boundaries are expected</td></tr>
            </table>
        </div>
    `;
    bindPanelSelectedToggle(node.id);
    bindPanelInfrastructureToggle(node.id);
    bindPanelBoundarySelect(node.id);
    mountPanelNotes(node.id);
}

/**
 * Render node details in panel
 */
function renderNodeDetails(data) {
    const node = data.node;
    const services = data.services || [];
    const links = data.links || [];

    // Determine if this is the currently pinging node
    const isCurrentlyPinging = isPinging && pingTargetNode === node.name;

    let html = `
        <div class="node-info">
            <h3>Node Information</h3>
            <table class="info-table">
                <tr><td>Name:</td><td>${node.name}</td></tr>
                <tr><td>IP:</td><td>${renderNodeIpLink(node.ip)}</td></tr>
                <tr><td>Model:</td><td>${node.model || 'Unknown'}</td></tr>
                <tr><td>Firmware:</td><td>${node.firmware_version || 'Unknown'}</td></tr>
                <tr><td>Description:</td><td>${node.description || 'N/A'}</td></tr>
                <tr><td>First Seen:</td><td>${formatDate(node.first_seen)}</td></tr>
                <tr><td>Last Seen:</td><td>${formatDate(node.last_seen)}</td></tr>
            </table>
            <label class="checkbox-label node-selected-control">
                <input type="checkbox" id="panel-node-selected" ${node.is_selected ? 'checked' : ''}>
                Include in selected nodes
            </label>
            <label class="checkbox-label node-selected-control" title="Towers / high sites: used by filters; diagnostics never suggest lowering their power">
                <input type="checkbox" id="panel-node-infrastructure" ${node.is_infrastructure ? 'checked' : ''}>
                Infrastructure node
            </label>
            ${renderBoundaryControl(node.scan_boundary)}
            <label class="checkbox-label node-selected-control">
                <input type="checkbox" id="panel-node-permanent" ${node.is_permanent ? 'checked' : ''}>
                Permanent infrastructure
            </label>
            <label class="checkbox-label node-selected-control">
                <input type="checkbox" id="panel-node-event" ${node.is_event ? 'checked' : ''}>
                Event infrastructure
            </label>
            <div class="node-panel-actions">
                <a class="btn btn-secondary" href="/nodes/${encodeURIComponent(node.name)}">Full Node Info</a>
            </div>
            <div class="node-ping-section">
                <button id="ping-btn" class="btn ${isCurrentlyPinging ? 'btn-danger' : 'btn-primary'}"
                        onclick="toggleNodePing('${node.name}')" ${!node.ip ? 'disabled' : ''}>
                    ${isCurrentlyPinging ? 'Stop Ping' : 'Ping'}
                </button>
                <button id="trace-btn" class="btn btn-secondary"
                        onclick="runNodeTraceroute('${node.name}')" ${!node.ip ? 'disabled' : ''}>
                    Traceroute
                </button>
                <div id="ping-output" class="ping-output ${isCurrentlyPinging ? '' : 'hidden'}"></div>
                <div id="trace-output" class="ping-output hidden"></div>
            </div>
        </div>
    `;

    if (node.lat && node.lon) {
        html += `
            <div class="node-location">
                <h3>Location</h3>
                <p>Lat: ${node.lat}, Lon: ${node.lon}</p>
            </div>
        `;
    }

    if (links.length > 0) {
        html += `
            <div class="node-links">
                <h3>Links (${links.length})</h3>
                <table class="info-table">
                    <tr><th>Node</th><th>Type</th><th>Quality</th><th>SNR</th><th>Actions</th></tr>
        `;

        for (const link of links) {
            const otherNode = link.source_node === node.name ? link.target_node : link.source_node;
            const qualityClass = getQualityClass(link.quality);
            html += `
                <tr>
                    <td><a href="#" onclick="showNodeDetails('${otherNode}'); return false;">${otherNode}</a></td>
                    <td>${link.link_type}</td>
                    <td class="${qualityClass}">${link.quality}%</td>
                    <td>${link.snr || 'N/A'}</td>
                    <td>
                        <button class="btn btn-small btn-secondary" onclick="runLinkedNodeTest('${node.name}', '${otherNode}', 'ping', this)">Ping</button>
                        <button class="btn btn-small btn-secondary" onclick="runLinkedNodeTest('${node.name}', '${otherNode}', 'iperf', this)">iPerf3</button>
                    </td>
                </tr>
            `;
        }

        html += '</table></div>';
    }

    // Add iPerf3 as a built-in service for all AREDN nodes
    const allServices = [...services];
    if (node.ip) {
        allServices.push({
            name: 'iPerf3 (built-in)',
            link: null,
            builtin: true
        });
    }

    if (allServices.length > 0) {
        html += `
            <div class="node-services">
                <h3>Services (${allServices.length})</h3>
                <ul class="services-list">
        `;

        for (const service of allServices) {
            const icon = getServiceIcon(service.name);
            const iconHtml = icon ? `<span class="service-icon">${icon}</span> ` : '';
            if (service.link) {
                html += `<li>${iconHtml}<a href="${service.link}" target="_blank">${service.name}</a></li>`;
            } else if (service.builtin && service.name.includes('iPerf')) {
                html += `<li class="builtin-service">${iconHtml}${service.name}</li>`;
            } else {
                html += `<li>${iconHtml}${service.name}</li>`;
            }
        }

        html += '</ul></div>';
    }

    // Scan depth: BFS hop distance from the seed at which this node was found.
    const depth = node.scan_depth;
    const depthText = (depth !== null && depth !== undefined)
        ? `${depth} hop${depth === 1 ? '' : 's'} from seed`
        : 'Unknown';
    html += `
        <div class="node-info node-scan-depth">
            <h3>Scan</h3>
            <table class="info-table">
                <tr><td>Scan Depth:</td><td>${depthText}</td></tr>
            </table>
        </div>
    `;

    panelContent.innerHTML = html;
    bindPanelSelectedToggle(node.name);
    bindPanelInfrastructureToggle(node.name);
    bindPanelBoundarySelect(node.name);
    mountPanelNotes(node.name);
}

/** Operator notes (pinned first) at the bottom of the node side panel. */
function mountPanelNotes(nodeName) {
    if (typeof Notes === 'undefined' || !nodeName) return;
    Notes.appendSection(panelContent, { node: nodeName, compact: true }, 'node-info');
}

function renderBoundaryControl(mode) {
    const opt = (value, label) => `<option value="${value}" ${(mode || '') === value ? 'selected' : ''}>${label}</option>`;
    return `<label class="scan-boundary-control" title="Limit network discovery at this node so remote meshes aren't scanned">
        Scan boundary:
        <select id="panel-node-boundary" class="form-input">
            ${opt('', 'None')}
            ${opt('stop', "Stop here (poll, don't scan past)")}
            ${opt('exclude', "Block (don't poll it or beyond)")}
        </select>
    </label>`;
}

function bindPanelBoundarySelect(nodeName) {
    const select = document.getElementById('panel-node-boundary');
    if (!select) return;
    select.addEventListener('change', () => setNodeBoundary(nodeName, select.value, select));
}

async function setNodeBoundary(nodeName, mode, select = null) {
    const previous = ((fullNetworkData.nodes || []).find(n => n.id === nodeName) || {}).scan_boundary || '';
    if (select) select.disabled = true;
    try {
        const response = await fetch(`/api/scan-boundaries/${encodeURIComponent(nodeName)}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ mode: mode || null })
        });
        const result = await response.json();
        if (!response.ok || !result.success) throw new Error(result.error || 'Failed to update boundary');
        fullNetworkData.nodes = (fullNetworkData.nodes || []).map(node =>
            node.id === nodeName ? { ...node, scan_boundary: result.mode } : node
        );
        renderScanBoundaryList(result.boundaries);
        const label = result.mode === 'exclude' ? 'Node Blocked'
            : result.mode === 'stop' ? 'Scan Stops Here' : 'Boundary Cleared';
        showToast('success', label, `${nodeName} - takes effect on the next scan`);
    } catch (error) {
        console.error('Error updating scan boundary:', error);
        if (select) select.value = previous;
        showToast('error', 'Boundary Failed', error.message);
    } finally {
        if (select) select.disabled = false;
    }
}

async function loadScanBoundaries() {
    try {
        const response = await fetch('/api/scan-boundaries');
        const data = await response.json();
        renderScanBoundaryList(data.boundaries || {});
    } catch (error) {
        console.error('Error loading scan boundaries:', error);
    }
}

function renderScanBoundaryList(boundaries) {
    const container = document.getElementById('scan-boundary-list');
    if (!container) return;
    const names = Object.keys(boundaries || {}).sort();
    if (!names.length) {
        container.innerHTML = '<small class="form-hint">None - the whole reachable mesh is scanned</small>';
        return;
    }
    container.innerHTML = names.map(name => `
        <div class="scan-boundary-row">
            <span>${escapeBoundaryText(name)} <small class="form-hint">${boundaries[name] === 'exclude' ? 'Block' : 'Stop'}</small></span>
            <button class="btn btn-secondary btn-small" data-boundary-node="${escapeBoundaryText(name)}">Remove</button>
        </div>`).join('');
    container.querySelectorAll('[data-boundary-node]').forEach(btn =>
        btn.addEventListener('click', () => setNodeBoundary(btn.dataset.boundaryNode, '')));
}

function escapeBoundaryText(value) {
    return String(value ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;')
        .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function bindPanelSelectedToggle(nodeName) {
    const toggle = document.getElementById('panel-node-selected');
    if (!toggle) return;
    toggle.addEventListener('change', () => setNodeSelected(nodeName, toggle.checked, toggle));

    for (const tag of ['permanent', 'event']) {
        const tagToggle = document.getElementById(`panel-node-${tag}`);
        if (tagToggle) {
            tagToggle.addEventListener('change', () => setNodeTag(nodeName, tag, tagToggle.checked, tagToggle));
        }
    }
}

async function setNodeTag(nodeName, tag, enabled, toggle = null) {
    if (toggle) toggle.disabled = true;
    try {
        const response = await fetch(`/api/nodes/tags/${encodeURIComponent(nodeName)}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ tag, enabled })
        });
        const result = await response.json();
        if (!response.ok || !result.success) throw new Error(result.error || 'Failed to update node');

        fullNetworkData.nodes = (fullNetworkData.nodes || []).map(node =>
            node.id === nodeName
                ? { ...node, is_permanent: result.is_permanent, is_event: result.is_event }
                : node
        );
        renderCurrentNetwork({ notifyChanges: false });
        const label = tag === 'permanent' ? 'Permanent' : 'Event';
        showToast('success', enabled ? `Tagged ${label}` : `${label} Tag Removed`, nodeName);
    } catch (error) {
        console.error('Error updating node tag:', error);
        if (toggle) toggle.checked = !enabled;
        showToast('error', 'Tag Update Failed', error.message);
    } finally {
        if (toggle) toggle.disabled = false;
    }
}

function bindPanelInfrastructureToggle(nodeName) {
    const toggle = document.getElementById('panel-node-infrastructure');
    if (!toggle) return;
    toggle.addEventListener('change', () => setNodeInfrastructure(nodeName, toggle.checked, toggle));
}

async function setNodeInfrastructure(nodeName, infrastructure, toggle = null) {
    if (toggle) toggle.disabled = true;
    try {
        const response = await fetch(`/api/nodes/infrastructure/${encodeURIComponent(nodeName)}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ infrastructure })
        });
        const result = await response.json();
        if (!response.ok || !result.success) throw new Error(result.error || 'Failed to update node');
        fullNetworkData.nodes = (fullNetworkData.nodes || []).map(node =>
            node.id === nodeName ? { ...node, is_infrastructure: result.is_infrastructure } : node
        );
        renderCurrentNetwork({ notifyChanges: false });
        showToast('success', result.is_infrastructure ? 'Marked as Infrastructure' : 'Infrastructure Mark Removed', nodeName);
    } catch (error) {
        console.error('Error updating infrastructure node:', error);
        if (toggle) toggle.checked = !infrastructure;
        showToast('error', 'Update Failed', error.message);
    } finally {
        if (toggle) toggle.disabled = false;
    }
}

async function setNodeSelected(nodeName, selected, toggle = null) {
    if (toggle) toggle.disabled = true;
    try {
        const response = await fetch(`/api/nodes/selected/${encodeURIComponent(nodeName)}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ selected })
        });
        const result = await response.json();
        if (!response.ok || !result.success) throw new Error(result.error || 'Failed to update node');

        fullNetworkData.nodes = (fullNetworkData.nodes || []).map(node =>
            node.id === nodeName ? { ...node, is_selected: result.is_selected } : node
        );
        renderCurrentNetwork({ notifyChanges: false });
        showToast('success', result.is_selected ? 'Node Selected' : 'Node Excluded', nodeName);
    } catch (error) {
        console.error('Error updating selected node:', error);
        if (toggle) toggle.checked = !selected;
        showToast('error', 'Selection Failed', error.message);
    } finally {
        if (toggle) toggle.disabled = false;
    }
}

async function runLinkedNodeTest(source, target, testType, button) {
    const originalText = button ? button.textContent : '';
    if (button) {
        button.disabled = true;
        button.textContent = testType === 'ping' ? 'Pinging...' : 'Testing...';
    }

    try {
        const response = await fetch(
            `/api/rf-stats/test/${encodeURIComponent(source)}/${encodeURIComponent(target)}?type=${testType}`,
            { method: 'POST' }
        );
        const result = await response.json();
        if (result.success) {
            showToast('success', testType === 'ping' ? 'Ping Complete' : 'iPerf Complete', `${source} -> ${target}`);
        } else {
            showToast('error', 'Test Failed', result.error || 'Unknown error');
        }
    } catch (error) {
        console.error('Linked node test failed:', error);
        showToast('error', 'Test Failed', 'Network error');
    } finally {
        if (button) {
            button.disabled = false;
            button.textContent = originalText;
        }
    }
}

/**
 * Get CSS class for quality value
 */
function getQualityClass(quality) {
    if (quality > 70) return 'quality-good';
    if (quality > 40) return 'quality-poor';
    return 'quality-bad';
}

/**
 * Get service icon based on service name
 */
function getServiceIcon(serviceName) {
    const name = serviceName.toLowerCase();

    // Phone/VOIP services
    if (name.includes('phone') || name.includes('voip') || name.includes('sip') ||
        name.includes('x1') || name.includes('extension') || name.includes('direct ip')) {
        return '&#128222;';  // Phone icon
    }

    // MeshChat services
    if (name.includes('meshchat') || name.includes('chat')) {
        return '&#128172;';  // Chat bubble icon
    }

    // PBX services
    if (name.includes('pbx') || name.includes('asterisk') || name.includes('freepbx')) {
        return '&#9742;';  // Telephone icon
    }

    // Camera/Video services
    if (name.includes('camera') || name.includes('cam') || name.includes('video') ||
        name.includes('stream') || name.includes('webcam')) {
        return '&#127909;';  // Camera icon
    }

    // Weather services
    if (name.includes('weather') || name.includes('weewx')) {
        return '&#127780;';  // Sun behind cloud
    }

    // Winlink services
    if (name.includes('winlink')) {
        return '&#9993;';  // Envelope icon
    }

    // iPerf3 service (built into AREDN nodes)
    if (name.includes('iperf')) {
        return '&#128200;';  // Chart icon (speed test)
    }

    return null;  // No icon
}

/**
 * Format date string
 */
function formatDate(dateStr) {
    if (!dateStr) return 'N/A';
    const date = new Date(dateStr);
    return date.toLocaleString();
}

// Settings "Pop-up alerts for": 'all', or 'infrastructure-connected' =
// infrastructure nodes, their RF/DtD neighbours and nodes tagged permanent
// (the same set as the "+ neighbours + permanent" filter).
let popupNodes = 'all';

function popupAllowed(...names) {
    if (popupNodes === 'all') return true;
    const data = fullNetworkData || { nodes: [], edges: [] };
    const keep = new Set();
    for (const n of data.nodes || []) if (n.is_infrastructure || n.is_permanent) keep.add(n.id);
    const infra = new Set((data.nodes || []).filter(n => n.is_infrastructure).map(n => n.id));
    for (const e of data.edges || []) {
        const t = String(e.link_type || '').toUpperCase();
        if (t !== 'RF' && t !== 'DTD') continue;
        if (infra.has(e.from)) keep.add(e.to);
        if (infra.has(e.to)) keep.add(e.from);
    }
    return names.some(n => n && keep.has(String(n).toLowerCase()));
}

/**
 * Show a toast notification
 */
function showToast(type, title, message, duration = 10000) {
    const container = document.getElementById('toast-container');
    if (!container) return;

    const icons = {
        warning: '&#9888;',    // Warning triangle
        error: '&#10060;',     // Red X
        info: '&#8505;',       // Info symbol
        success: '&#10004;'    // Checkmark
    };

    const toast = document.createElement('div');
    toast.className = `toast toast-${type}`;
    toast.innerHTML = `
        <span class="toast-icon">${icons[type] || icons.info}</span>
        <div class="toast-content">
            <div class="toast-title">${title}</div>
            <div class="toast-message">${message}</div>
        </div>
        <button class="toast-close" onclick="this.parentElement.remove()">&times;</button>
    `;

    container.appendChild(toast);

    // Auto-remove after duration
    if (duration > 0) {
        setTimeout(() => {
            toast.style.animation = 'fadeOut 0.3s ease';
            setTimeout(() => toast.remove(), 300);
        }, duration);
    }
}

/**
 * Hide the side panel
 */
function hidePanel() {
    // Stop any active ping when closing panel
    if (isPinging) {
        stopNodePing();
    }
    sidePanel.classList.add('hidden');
    selectedNode = null;
}

/**
 * Toggle continuous ping to a node
 */
function toggleNodePing(nodeName) {
    if (isPinging && pingTargetNode === nodeName) {
        stopNodePing();
    } else {
        startNodePing(nodeName);
    }
}

/**
 * Start continuous ping to a node using REST API
 */
function startNodePing(nodeName) {
    // Stop any existing ping first
    if (pingIntervalId) {
        clearInterval(pingIntervalId);
        pingIntervalId = null;
    }

    isPinging = true;
    pingTargetNode = nodeName;

    // Update button state
    const pingBtn = document.getElementById('ping-btn');
    if (pingBtn) {
        pingBtn.textContent = 'Stop Ping';
        pingBtn.classList.remove('btn-primary');
        pingBtn.classList.add('btn-danger');
    }

    // Show and clear output area
    const pingOutput = document.getElementById('ping-output');
    if (pingOutput) {
        pingOutput.classList.remove('hidden');
        pingOutput.innerHTML = '<div class="ping-line ping-info">Starting ping...</div>';
    }

    // Function to perform a single ping via REST API
    const doPing = async () => {
        if (!isPinging || pingTargetNode !== nodeName) {
            return;
        }

        try {
            const response = await fetch(`/api/ping/${encodeURIComponent(nodeName)}`, {
                method: 'POST'
            });
            const data = await response.json();

            if (!isPinging || pingTargetNode !== nodeName) {
                return; // Stopped while waiting for response
            }

            handlePingResult(data);
        } catch (error) {
            console.error('Ping error:', error);
            handlePingResult({
                success: false,
                ip: nodeName,
                error: error.message
            });
        }
    };

    // Start immediate ping, then repeat every 1 second
    doPing();
    pingIntervalId = setInterval(doPing, 1000);
}

/**
 * Run a traceroute FROM the scanner TO a node (default vantage point) and
 * render the hops with hostname + IP.
 */
async function runNodeTraceroute(nodeName) {
    const out = document.getElementById('trace-output');
    const btn = document.getElementById('trace-btn');
    if (out) {
        out.classList.remove('hidden');
        out.innerHTML = '<div class="ping-line ping-info">Running traceroute from scanner…</div>';
    }
    if (btn) { btn.disabled = true; btn.textContent = 'Tracing...'; }
    try {
        const response = await fetch(`/api/traceroute/${encodeURIComponent(nodeName)}`, { method: 'POST' });
        const data = await response.json();
        if (!response.ok || !data.success) throw new Error(data.error || 'Traceroute failed');
        const hops = (data.result && data.result.hops) || [];
        const lines = hops.map(h => {
            if (h.timeout) return `<div class="ping-line ping-fail">${h.hop} * * *</div>`;
            const named = (h.host && h.host !== h.ip)
                ? `${escapeHtml(h.host)} (${escapeHtml(h.ip || '?')})`
                : escapeHtml(h.ip || '?');
            const ms = (h.ms !== null && h.ms !== undefined) ? ` — ${h.ms} ms` : '';
            return `<div class="ping-line ping-success">${h.hop} ${named}${ms}</div>`;
        }).join('');
        out.innerHTML = `<div class="ping-line ping-info">scanner → ${escapeHtml(nodeName)} (${hops.length} hop(s))</div>` + lines;
    } catch (error) {
        if (out) out.innerHTML = `<div class="ping-line ping-fail">${escapeHtml(error.message)}</div>`;
    } finally {
        if (btn) { btn.disabled = false; btn.textContent = 'Traceroute'; }
    }
}

/**
 * Stop continuous ping
 */
function stopNodePing() {
    // Clear the ping interval
    if (pingIntervalId) {
        clearInterval(pingIntervalId);
        pingIntervalId = null;
    }

    isPinging = false;
    pingTargetNode = null;

    // Update button state
    const pingBtn = document.getElementById('ping-btn');
    if (pingBtn) {
        pingBtn.textContent = 'Ping';
        pingBtn.classList.remove('btn-danger');
        pingBtn.classList.add('btn-primary');
    }

    // Add stopped message to output
    const pingOutput = document.getElementById('ping-output');
    if (pingOutput) {
        const stopLine = document.createElement('div');
        stopLine.className = 'ping-line ping-info';
        stopLine.textContent = '--- Ping stopped ---';
        pingOutput.appendChild(stopLine);
    }
}

/**
 * Handle ping result from server
 */
function handlePingResult(data) {
    const pingOutput = document.getElementById('ping-output');
    if (!pingOutput) return;

    const line = document.createElement('div');
    line.className = 'ping-line';

    if (data.success) {
        line.classList.add('ping-success');
        line.textContent = `Reply from ${data.ip}: time=${data.time}ms`;
    } else {
        line.classList.add('ping-fail');
        line.textContent = `Request timed out (${data.ip})`;
    }

    pingOutput.appendChild(line);

    // Keep only last 50 lines
    while (pingOutput.children.length > 50) {
        pingOutput.removeChild(pingOutput.firstChild);
    }

    // Auto-scroll to bottom
    pingOutput.scrollTop = pingOutput.scrollHeight;
}

/**
 * Update network with new data
 */
function updateNetwork(data, options = {}) {
    if (!data || !data.nodes || !data.edges) return;
    if (!nodesDataset) {
        // Graph library failed to load; keep the counts accurate anyway
        updateStats(data.nodes.length, data.edges.length);
        return;
    }
    const notifyChanges = options.notifyChanges !== false;

    const currentNodeIds = nodesDataset.getIds();
    const newNodeIds = data.nodes.map(n => n.id);
    // localStorage wins (it reflects the latest drags in this browser);
    // the server-saved layout fills in for nodes localStorage doesn't know
    const savedPositions = { ...serverPositions, ...loadNodePositions() };
    const now = Date.now();

    if (!notifyChanges) {
        droppedNodes.clear();
        knownNodes = new Set(newNodeIds);
        nodesDataset.remove(currentNodeIds.filter(id => !newNodeIds.includes(id)));
    }

    // Check for nodes that came back online (were dropped but now active)
    if (notifyChanges) {
        for (const node of data.nodes) {
            if (droppedNodes.has(node.id)) {
                console.log(`Node ${node.id} came back online`);
                droppedNodes.delete(node.id);
            }
        }
    }

    // Detect newly dropped nodes (were known but no longer in the network)
    const newlyDroppedNodes = [];
    if (notifyChanges) {
        for (const nodeId of knownNodes) {
            if (!newNodeIds.includes(nodeId) && !droppedNodes.has(nodeId)) {
                newlyDroppedNodes.push(nodeId);
            }
        }
    }

    // Mark newly dropped nodes and keep them visible
    for (const nodeId of newlyDroppedNodes) {
        if (notifyChanges) {
            if (popupAllowed(nodeId)) showToast('warning', 'Node Dropped', `${nodeId} is no longer responding`);
        }

        // Get existing node data to preserve position
        const existingNode = nodesDataset.get(nodeId);
        if (existingNode) {
            droppedNodes.set(nodeId, {
                timestamp: now,
                nodeData: existingNode
            });

            // Update node appearance to show it's dropped
            nodesDataset.update({
                id: nodeId,
                color: NODE_COLORS.dropped,
                label: existingNode.label + '\n(gone — no longer reported)',
                opacity: 0.6
            });
        }
        knownNodes.delete(nodeId);
    }

    // Remove expired dropped nodes (older than 15 minutes)
    if (notifyChanges) {
        for (const [nodeId, data] of droppedNodes.entries()) {
            if (now - data.timestamp > DROPPED_NODE_VISIBILITY_MS) {
                console.log(`Removing expired dropped node: ${nodeId}`);
                droppedNodes.delete(nodeId);
                nodesDataset.remove(nodeId);
            }
        }
    }

    // Detect new nodes
    const newNodes = [];
    for (const nodeId of newNodeIds) {
        if (!knownNodes.has(nodeId)) {
            newNodes.push(nodeId);
            knownNodes.add(nodeId);
        }
    }

    // Show info for new nodes (after initial load)
    if (notifyChanges && currentNodeIds.length > 0) {
        for (const nodeId of newNodes) {
            if (popupAllowed(nodeId)) showToast('success', 'Node Discovered', `${nodeId} joined the network`);
        }
    } else {
        // Initial load - just add all to known nodes
        for (const nodeId of newNodeIds) {
            knownNodes.add(nodeId);
        }
    }

    // Only remove nodes that are not in the dropped list
    const nodesToRemove = currentNodeIds.filter(id =>
        !newNodeIds.includes(id) && !droppedNodes.has(id)
    );
    nodesDataset.remove(nodesToRemove);

    // Add or update nodes with appropriate coloring. Color reflects
    // reachability (reach_status from the server), not just whether OUR scanner
    // could poll the node:
    //   polled    – scanner reached it
    //   via_mesh  – scanner can't poll it, but a neighbor reports a live link
    //   down      – scanner can't poll it AND no reachable node reports it
    //   link_only – never pollable; only seen in a neighbor's LQM
    for (const node of data.nodes) {
        const reach = node.reach_status || (node.is_link_only ? 'link_only' : (node.is_inactive ? 'down' : 'polled'));
        if (node.scan_boundary === 'exclude') {
            // Deliberately not polled, so "down" would be misleading.
            node.color = NODE_COLORS.linkOnly;
            node.label = node.label + '\n(scan blocked)';
            node.opacity = 0.7;
        } else if (reach === 'link_only' || node.is_link_only) {
            node.color = NODE_COLORS.linkOnly;
            if (!node.label.includes('(link-only)')) {
                node.label = node.label + '\n(link-only)';
            }
            node.opacity = 0.85;
        } else if (reach === 'down') {
            node.color = NODE_COLORS.down;
            node.label = node.label + '\n(down)';
            node.opacity = 0.6;
        } else if (reach === 'via_mesh') {
            node.color = NODE_COLORS.viaMesh;
            // A neighbor that was asked to ping it and succeeded confirms the mesh path.
            node.label = node.label + (node.mesh_probe_status === 'confirmed' ? '\n(via mesh ✓)' : '\n(via mesh)');
            node.opacity = 0.85;
        } else if (node.is_supernode) {
            node.color = NODE_COLORS.supernode;
            node.size = 35;  // Make supernodes larger
        } else if (node.firmware_mismatch) {
            node.color = NODE_COLORS.firmwareMismatch;
        } else {
            node.color = NODE_COLORS.normal;
        }
        if (node.scan_boundary === 'stop') {
            node.label = node.label + '\n(scan stops)';
        }
        // Infrastructure (tower) nodes are drawn as diamonds.
        node.shape = node.is_infrastructure ? 'diamond' : 'dot';

        if (currentNodeIds.includes(node.id)) {
            // Preserve existing position and fixed state if node was manually positioned
            const existingNode = nodesDataset.get(node.id);
            if (existingNode && existingNode.x !== undefined) {
                node.x = existingNode.x;
                node.y = existingNode.y;
                // Preserve fixed property if it was set
                if (existingNode.fixed) {
                    node.fixed = existingNode.fixed;
                }
            }
            nodesDataset.update(node);
        } else {
            // New node - check if we have a saved position from localStorage
            if (savedPositions[node.id]) {
                node.x = savedPositions[node.id].x;
                node.y = savedPositions[node.id].y;
                // Fix position since it was manually saved
                node.fixed = { x: true, y: true };
            }
            nodesDataset.add(node);
        }
    }

    // Update edges
    edgesDataset.clear();
    for (let i = 0; i < data.edges.length; i++) {
        const edge = data.edges[i];
        edge.id = `${edge.from}-${edge.to}`;
        edgesDataset.add(edge);
    }

    // Update footer stats
    updateStats(data.nodes.length, data.edges.length);
}

function escapeHtml(value) {
    return String(value ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function renderNodeIpLink(ip) {
    if (!ip) return 'N/A';
    const address = String(ip).trim();
    const href = escapeHtml(`http://${address}`).replace(/`/g, '&#96;');
    return `<a href="${href}" target="_blank" rel="noopener noreferrer">${escapeHtml(address)}</a>`;
}

/**
 * Update statistics display
 */
function updateStats(nodeCount, linkCount, lastScan, maxDepth) {
    document.getElementById('footer-nodes').textContent = nodeCount;
    document.getElementById('footer-links').textContent = linkCount;
    document.getElementById('node-count').textContent = nodeCount;
    document.getElementById('link-count').textContent = linkCount;

    if (maxDepth !== undefined) {
        document.getElementById('footer-depth').textContent = maxDepth;
    }

    if (lastScan) {
        const formattedDate = formatDate(lastScan);
        document.getElementById('footer-last-scan').textContent = formattedDate;
        document.getElementById('last-scan').textContent = formattedDate;

        // Update countdown timer
        lastScanTime = new Date(lastScan);
        startCountdown();
    }
}

/**
 * Start or restart the countdown timer
 */
function startCountdown() {
    // Clear existing interval
    if (countdownInterval) {
        clearInterval(countdownInterval);
    }

    // Update immediately
    updateCountdown();

    // Then update every second
    countdownInterval = setInterval(updateCountdown, 1000);
}

/**
 * Update the countdown display
 */
function updateCountdown() {
    const countdownElement = document.getElementById('footer-countdown');
    const when = document.getElementById('scan-when');

    if (!lastScanTime) {
        countdownElement.textContent = '--';
        if (when) when.textContent = '';
        return;
    }

    const now = new Date();
    const nextScan = new Date(lastScanTime.getTime() + (pollInterval * 1000));
    const remaining = Math.max(0, Math.floor((nextScan - now) / 1000));
    // Header: "scanned 5 min ago · next in 4 min" (minutes are enough there).
    if (when && countdownElement.textContent !== 'Scanning...') {
        const ago = Math.max(0, Math.round((now - lastScanTime) / 60000));
        const next = Math.ceil(remaining / 60);
        when.textContent = `scanned ${ago < 1 ? 'just now' : `${ago} min ago`} · ${remaining <= 0 ? 'next soon' : `next in ${next} min`}`;
    }

    if (remaining <= 0) {
        countdownElement.textContent = 'Soon...';
    } else {
        const minutes = Math.floor(remaining / 60);
        const seconds = remaining % 60;
        if (minutes > 0) {
            countdownElement.textContent = `${minutes}m ${seconds}s`;
        } else {
            countdownElement.textContent = `${seconds}s`;
        }
    }
}

/**
 * Set connection status indicator
 */
function setStatus(connected, message) {
    statusIndicator.className = 'status-indicator ' + (connected ? 'connected' : 'disconnected');
    statusText.textContent = message || (connected ? 'Connected' : 'Disconnected');
}

/**
 * Initialize Socket.IO connection
 */
function initSocket() {
    socket = io();

    socket.on('connect', () => {
        console.log('Connected to server');
        setStatus(true, 'Connected');
    });

    socket.on('disconnect', () => {
        console.log('Disconnected from server');
        setStatus(false, 'Disconnected');
    });

    socket.on('status', (data) => {
        if (data.is_scanning) {
            setStatus(true, 'Scanning...');
        }
    });

    socket.on('network_update', (data) => {
        console.log('Received network update:', data);
        fullNetworkData = data;
        renderCurrentNetwork({ notifyChanges: true });
    });

    socket.on('scan_started', (data) => {
        setStatus(true, 'Scanning...');
        document.getElementById('scan-btn').disabled = true;
        // Show scanning in countdown
        document.getElementById('footer-countdown').textContent = 'Scanning...';
        const when = document.getElementById('scan-when');
        if (when) when.textContent = 'scan running';
        // Update scan status in footer
        const scanStatus = document.getElementById('footer-scan-status');
        if (scanStatus) {
            scanStatus.textContent = 'Scanning network...';
            scanStatus.className = 'scan-status scanning';
        }
        if (countdownInterval) {
            clearInterval(countdownInterval);
            countdownInterval = null;
        }
    });

    socket.on('scan_complete', (data) => {
        console.log('Scan complete:', data);
        document.dispatchEvent(new CustomEvent('scan-complete', { detail: data }));
        setStatus(true, 'Connected');
        document.getElementById('scan-btn').disabled = false;

        // Update scan status in footer
        const scanStatus = document.getElementById('footer-scan-status');
        if (scanStatus && data.result) {
            const nodes = data.result.nodes_found || 0;
            const links = data.result.links_found || 0;
            scanStatus.textContent = `Scan complete: ${nodes} nodes, ${links} links`;
            scanStatus.className = 'scan-status idle';
        }

        if (data.network) {
            fullNetworkData = data.network;
            renderCurrentNetwork({ notifyChanges: true });
        }

        if (data.result && data.result.timestamp) {
            updateStats(
                data.result.nodes_found,
                data.result.links_found,
                data.result.timestamp,
                data.result.max_depth_reached
            );
        }
    });

    socket.on('scan_error', (data) => {
        console.error('Scan error:', data);
        setStatus(true, 'Scan failed');
        document.getElementById('scan-btn').disabled = false;
        showToast('error', 'Scan Failed', data.error || 'An error occurred during the network scan');
    });

    // Scan aborted because the starting node was lost; results were discarded
    socket.on('scan_aborted', (data) => {
        setStatus(true, 'Connected');
        document.getElementById('scan-btn').disabled = false;
        const scanStatus = document.getElementById('footer-scan-status');
        if (scanStatus) {
            scanStatus.textContent = 'Scan aborted: starting node unreachable (results discarded)';
            scanStatus.className = 'scan-status idle';
        }
    });

    // Handle starting node unreachable error
    socket.on('starting_node_error', (data) => {
        console.error('Starting node error:', data);
        showToast('error', 'Starting Node Unreachable',
            data.error || 'Cannot connect to the starting node. Check your network connection and settings.');
    });

    // Handle link drop notifications
    socket.on('link_dropped', (data) => {
        console.log('Link dropped:', data);
        if (popupAllowed(data.source, data.target)) showToast('warning', 'Link Dropped',
            `Connection lost between ${data.source} and ${data.target}`);
    });

    // Handle node inactive notifications
    socket.on('node_inactive', (data) => {
        console.log('Node inactive:', data);
        if (popupAllowed(data.node)) showToast('warning', 'Node Inactive',
            `${data.node} has gone offline`);
    });

    // Handle new events for real-time log updates
    socket.on('new_event', (data) => {
        console.log('New event:', data);
        addEventToLog(data);
    });

    // Incident-mode notifications for watched links under high-rate probing
    socket.on('incident_started', (data) => {
        if (popupAllowed(data.source, data.target)) showToast('warning', 'Incident Probe Started',
            `High-rate probing ${data.source} ↔ ${data.target}`);
    });
    socket.on('incident_complete', (data) => {
        if (popupAllowed(data.source, data.target)) showToast('info', 'Incident Probe Complete',
            `${data.source} ↔ ${data.target} (${data.rounds} rounds)`);
    });

    // Setup RF Stats socket handlers if available
    if (typeof setupRFStatsSocketHandlers === 'function') {
        setupRFStatsSocketHandlers(socket);
    }

    // Note: Ping now uses REST API with setInterval instead of WebSocket
    // The ping_result, ping_started, ping_stopped, and ping_error handlers
    // have been removed as they are no longer needed.
}

/**
 * Request a network scan
 */
function requestScan() {
    // REST, not Socket.IO: a scan needs the login, and auth.js asks for it on a 401.
    fetch('/api/scan', { method: 'POST' })
        .then(response => response.json())
        .then(data => console.log('Scan triggered:', data))
        .catch(error => console.error('Scan error:', error));
}

/**
 * Load and display settings
 */
async function loadSettings() {
    try {
        const response = await fetch('/api/settings');
        const settings = await response.json();

        document.getElementById('starting-node').value = settings.starting_node || '';
        document.getElementById('show-tunnels').checked = settings.show_tunnels === 'true';
        document.getElementById('scan-selected-only').checked = settings.scan_selected_only === 'true';
        document.getElementById('max-depth').value = settings.max_depth || 5;
        document.getElementById('auto-scan').checked = settings.auto_scan !== 'false';
        document.getElementById('poll-interval').value = settings.poll_interval || 30;
        document.getElementById('link-remove-after').value = settings.link_remove_after_minutes || 60;
        document.getElementById('new-node-days').value = settings.new_node_days || 30;
        document.getElementById('database-retention-days').value = settings.database_retention_days || 90;
        document.getElementById('tdwr-nearby').checked = settings.tdwr_nearby === 'true';
        popupNodes = settings.popup_nodes || 'all';
        const popupSelect = document.getElementById('popup-nodes');
        if (popupSelect) popupSelect.value = popupNodes;
        loadScanBoundaries();

        // Update poll interval for countdown
        if (settings.poll_interval) {
            pollInterval = settings.poll_interval;
        }

    } catch (error) {
        console.error('Error loading settings:', error);
    }
}

/**
 * Save settings
 */
async function saveSettings() {
    const startingNode = document.getElementById('starting-node').value.trim();
    const showTunnels = document.getElementById('show-tunnels').checked;
    const maxDepth = parseInt(document.getElementById('max-depth').value) || 5;
    const autoScan = document.getElementById('auto-scan').checked;
    const newPollInterval = parseInt(document.getElementById('poll-interval').value) || 30;
    const linkRemoveAfter = parseInt(document.getElementById('link-remove-after').value) || 60;
    const newNodeDays = parseInt(document.getElementById('new-node-days').value) || 30;
    const databaseRetentionDays = parseInt(document.getElementById('database-retention-days').value) || 90;

    try {
        const response = await fetch('/api/settings', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                starting_node: startingNode,
                show_tunnels: showTunnels,
                scan_selected_only: document.getElementById('scan-selected-only').checked,
                max_depth: maxDepth,
                auto_scan: autoScan,
                poll_interval: newPollInterval,
                link_remove_after_minutes: linkRemoveAfter,
                new_node_days: newNodeDays,
                database_retention_days: databaseRetentionDays,
                tdwr_nearby: document.getElementById('tdwr-nearby').checked,
                popup_nodes: document.getElementById('popup-nodes')?.value || 'all'
            })
        });

        if (response.ok) {
            // Update local poll interval
            pollInterval = newPollInterval;
            popupNodes = document.getElementById('popup-nodes')?.value || 'all';
            alert('Settings saved successfully. A new scan will apply the changes.');
            // Trigger a new scan to apply the changes
            requestScan();
        } else {
            alert('Failed to save settings');
        }

    } catch (error) {
        console.error('Error saving settings:', error);
        alert('Failed to save settings');
    }
}

async function saveSelectedScanMode() {
    const selectedOnly = document.getElementById('scan-selected-only')?.checked || false;
    try {
        const response = await fetch('/api/settings', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ scan_selected_only: selectedOnly })
        });
        if (!response.ok) throw new Error('Failed to save selected-node mode');
    } catch (error) {
        console.error('Error saving selected-node mode:', error);
        showToast('error', 'Setting Not Saved', error.message);
    }
}


/**
 * Event type icons and labels
 */
const EVENT_ICONS = {
    'node_discovered': { icon: '&#10133;', label: 'Node Discovered', class: 'event-info' },
    'node_offline': { icon: '&#10060;', label: 'Node Offline', class: 'event-warning' },
    'node_online': { icon: '&#10004;', label: 'Node Reconnected', class: 'event-success' },
    'link_new': { icon: '&#128279;', label: 'New Link', class: 'event-info' },
    'link_dropped': { icon: '&#128280;', label: 'Link Dropped', class: 'event-warning' },
    'link_removed': { icon: '&#128465;', label: 'Link Removed', class: 'event-info' },
    'link_restored': { icon: '&#128279;', label: 'Link Restored', class: 'event-success' },
    'frequency_change': { icon: '&#128246;', label: 'Frequency Change', class: 'event-warning' },
    'gateway_lost': { icon: '&#9888;', label: 'Starting Node Lost', class: 'event-warning' },
    'gateway_restored': { icon: '&#10004;', label: 'Starting Node Restored', class: 'event-success' },
    'scan_incomplete': { icon: '&#9888;', label: 'Scan Incomplete', class: 'event-warning' },
    'scan_complete_again': { icon: '&#10004;', label: 'Scans Complete Again', class: 'event-success' },
    'radio_config_change': { icon: '&#128225;', label: 'Radio Settings Changed', class: 'event-warning' },
    'firmware_change': { icon: '&#128190;', label: 'Firmware Changed', class: 'event-info' },
    // Link Watch (link_watch.py)
    'noise_jump': { icon: '&#128266;', label: 'Noise Floor Jump', class: 'event-warning' },
    'noise_cleared': { icon: '&#128264;', label: 'Noise Floor Normal', class: 'event-success' },
    'one_way_link': { icon: '&#10145;', label: 'One-Way Link', class: 'event-warning' },
    'one_way_link_cleared': { icon: '&#8646;', label: 'Link Two-Way Again', class: 'event-success' },
    // Maintenance windows (maintenance.py)
    'maintenance_scheduled': { icon: '&#128197;', label: 'Maintenance Scheduled', class: 'event-info' },
    'maintenance_started': { icon: '&#128679;', label: 'Maintenance Started', class: 'event-info' },
    'maintenance_ended': { icon: '&#9989;', label: 'Maintenance Ended', class: 'event-info' },
    // Route Watch (route_watch.py)
    'route_changed': { icon: '&#128256;', label: 'Route Changed', class: 'event-info' },
    'route_detour': { icon: '&#8618;', label: 'Route Detour', class: 'event-warning' },
    'route_restored': { icon: '&#128257;', label: 'Route Restored', class: 'event-success' },
    'route_flapping': { icon: '&#128256;', label: 'Route Flapping', class: 'event-warning' },
    'route_steady': { icon: '&#128257;', label: 'Route Steady', class: 'event-success' },
    // Prometheus alarms (prom_watch.py) and per-link alerts (link_alerts.py)
    'resource_alarm': { icon: '&#128202;', label: 'Node Resources', class: 'event-warning' },
    'resource_cleared': { icon: '&#10004;', label: 'Node Resources OK', class: 'event-success' },
    'route_count_drop': { icon: '&#128201;', label: 'Babel Routes Dropped', class: 'event-warning' },
    'route_count_restored': { icon: '&#128200;', label: 'Babel Routes Back', class: 'event-success' },
    'mcs_drop': { icon: '&#128246;', label: 'MCS Drop (SNR Steady)', class: 'event-warning' },
    'mcs_restored': { icon: '&#128246;', label: 'MCS Back to Usual', class: 'event-success' },
    'link_alert': { icon: '&#128276;', label: 'Link Alert', class: 'event-warning' },
    'link_alert_cleared': { icon: '&#128277;', label: 'Link Alert Cleared', class: 'event-success' },
    // Infrastructure links far below their potential (link_potential.py)
    'link_underperforming': { icon: '&#128201;', label: 'Link Below Potential', class: 'event-warning' },
    'link_underperforming_cleared': { icon: '&#128200;', label: 'Link Back Near Potential', class: 'event-success' },
    // Antenna chain / stream alarms (ssh_collect.py)
    'radio_chain_alarm': { icon: '&#128225;', label: 'Antenna Chain / Stream', class: 'event-warning' },
    'radio_chain_cleared': { icon: '&#128225;', label: 'Antenna Chains OK', class: 'event-success' },
    // More SSH radio health alarms (ssh_health.py)
    'radio_retries_high': { icon: '&#128257;', label: 'Heavy Retries', class: 'event-warning' },
    'radio_retries_cleared': { icon: '&#128257;', label: 'Retries Normal', class: 'event-success' },
    'radio_reconnects': { icon: '&#128279;', label: 'Link Reconnects', class: 'event-warning' },
    'radio_reconnects_cleared': { icon: '&#128279;', label: 'Reconnects Stopped', class: 'event-success' },
    'radio_interference': { icon: '&#128246;', label: 'Airtime Used by Others', class: 'event-warning' },
    'radio_interference_cleared': { icon: '&#128246;', label: 'Airtime Normal', class: 'event-success' },
    'iperf_one_way_failing': { icon: '&#8646;', label: 'iPerf Failing One Way', class: 'event-warning' },
    'radio_rx_errors': { icon: '&#9888;', label: 'Receive Errors', class: 'event-warning' },
    'radio_rx_errors_cleared': { icon: '&#9888;', label: 'Receive Errors Normal', class: 'event-success' },
    'radio_fw_crash': { icon: '&#128165;', label: 'Radio Firmware Crash', class: 'event-warning' },
    'radio_fw_crash_cleared': { icon: '&#128165;', label: 'Radio Firmware Stable', class: 'event-success' },
    'radio_phy_resets': { icon: '&#128260;', label: 'Radio PHY Resets', class: 'event-warning' },
    'radio_phy_resets_cleared': { icon: '&#128260;', label: 'PHY Resets Normal', class: 'event-success' },
    'incident_opened': { icon: '&#128680;', label: 'Incident Opened', class: 'event-error' },
    'incident_resolved': { icon: '&#9989;', label: 'Incident Resolved', class: 'event-success' },
    'link_degrading': { icon: '&#128201;', label: 'Link Slowly Degrading', class: 'event-warning' },
    'link_degrading_cleared': { icon: '&#128200;', label: 'Link Trend Normal', class: 'event-success' },
    'storm_warning': { icon: '&#9928;', label: 'Storm Warning', class: 'event-warning' },
    'storm_warning_cleared': { icon: '&#9728;', label: 'Storm Warning Over', class: 'event-success' },
    'noise_source': { icon: '&#128225;', label: 'Noise Source', class: 'event-warning' },
    'tunnel_degraded': { icon: '&#128279;', label: 'Tunnel Degraded', class: 'event-warning' },
    'tunnel_restored': { icon: '&#128279;', label: 'Tunnel Healthy', class: 'event-success' },
    'rf_path_lost': { icon: '&#128225;', label: 'Lost Last RF Path', class: 'event-warning' },
    'rf_path_restored': { icon: '&#128225;', label: 'RF Path Back', class: 'event-success' },
    'call_quality_poor': { icon: '&#128222;', label: 'Call Quality Poor', class: 'event-warning' },
    'call_quality_ok': { icon: '&#128222;', label: 'Call Quality OK', class: 'event-success' },
    'ethernet_problem': { icon: '&#128268;', label: 'Ethernet Port Problem', class: 'event-warning' },
    'ethernet_cleared': { icon: '&#128268;', label: 'Ethernet Port OK', class: 'event-success' },
    'radio_distance_short': { icon: '&#128207;', label: 'ACK Window Too Short', class: 'event-warning' },
    'radio_distance_ok': { icon: '&#128207;', label: 'ACK Window OK', class: 'event-success' },
    'node_clock_skew': { icon: '&#128339;', label: 'Node Clock Off', class: 'event-warning' },
    'node_clock_ok': { icon: '&#128339;', label: 'Node Clock OK', class: 'event-success' },
    // Phone connectivity (phones.py)
    'phone_unreachable': { icon: '&#128222;', label: 'Phone Not Answering', class: 'event-warning' },
    'phone_restored': { icon: '&#128222;', label: 'Phone Answering', class: 'event-success' }
};


/**
 * Load event log from server
 */
async function loadEventLog() {
    try {
        const response = await fetch('/api/events?limit=200');
        const events = await response.json();
        eventLog = events;
        renderEventLog();
    } catch (error) {
        console.error('Error loading event log:', error);
    }
}

// Event categories as the Reports tab groups them (/api/events/categories);
// these few are known before it loads, anything uncategorized is System.
let eventCategories = {
    node_discovered: 'node', node_offline: 'node', node_online: 'node',
    link_new: 'link', link_dropped: 'link', link_removed: 'link', link_restored: 'link',
    frequency_change: 'freq',
};
fetch('/api/events/categories').then(r => r.json()).then(data => {
    const map = {};
    for (const [cat, types] of Object.entries(data.categories || {})) types.forEach(t => { map[t] = cat; });
    eventCategories = map;
    if (eventLog.length) renderEventLog();
}).catch(() => { /* keep the built-in few */ });

function eventCategory(type) {
    return eventCategories[type] || 'system';
}

/**
 * Render event log with filters
 */
function renderEventLog() {
    const showNodes = document.getElementById('filter-nodes').checked;
    const showLinks = document.getElementById('filter-links').checked;
    const showFreq = document.getElementById('filter-freq').checked;
    const showSystem = document.getElementById('filter-system')?.checked ?? true;
    const nodeSearch = (document.getElementById('log-node-search')?.value || '').toLowerCase();
    const shown = { node: showNodes, link: showLinks, freq: showFreq, system: showSystem };

    const filtered = eventLog.filter(event => {
        if (!shown[eventCategory(event.event_type)]) return false;
        if (nodeSearch) {
            const haystack = `${event.node_name || ''} ${event.details || ''} ${event.event_type || ''}`.toLowerCase();
            if (!haystack.includes(nodeSearch)) return false;
        }
        return true;
    });

    if (filtered.length === 0) {
        logContent.innerHTML = '<p class="log-empty">No events to display</p>';
        return;
    }

    let html = '';
    for (const event of filtered) {
        const eventInfo = EVENT_ICONS[event.event_type] || { icon: '&#8226;', label: event.event_type, class: 'event-info' };
        const timestamp = formatLogTimestamp(event.timestamp);

        html += `
            <div class="log-entry ${eventInfo.class}">
                <span class="log-icon">${eventInfo.icon}</span>
                <div class="log-details">
                    <div class="log-header">
                        <span class="log-type">${eventInfo.label}</span>
                        <span class="log-time">${timestamp}</span>
                    </div>
                    <div class="log-node">${event.node_name || ''}</div>
                    <div class="log-message">${event.details || ''}</div>
                </div>
            </div>
        `;
    }

    logContent.innerHTML = html;
}

/**
 * Format timestamp for log display
 */
function formatLogTimestamp(timestamp) {
    if (!timestamp) return '';
    const date = new Date(timestamp);
    return date.toLocaleString();
}

/**
 * Add new event to log (called from WebSocket)
 */
function addEventToLog(event) {
    console.log('Adding event to log:', event);

    // Add to beginning of array
    eventLog.unshift({
        event_type: event.type,
        node_name: event.node,
        details: event.details,
        severity: event.severity,
        // Local time, like the server's timestamps (YYYY-MM-DD HH:MM:SS).
        timestamp: new Date().toLocaleString('sv-SE')
    });

    // Keep only last 200 events in memory
    if (eventLog.length > 200) {
        eventLog.pop();
    }

    // Re-render if log panel is visible
    if (logPanel && logPanel.classList.contains('active')) {
        renderEventLog();
        // Scroll to top to show new event
        if (logContent) {
            logContent.scrollTop = 0;
        }
    }
}

/**
 * Clear the displayed event log and remove dropped nodes from display
 * Note: This does NOT clear events from the database
 */
function clearDisplayedLog() {
    // Clear the in-memory event log
    eventLog = [];

    // Remove all dropped nodes from the network visualization
    for (const [nodeId, data] of droppedNodes.entries()) {
        console.log(`Clearing dropped node from display: ${nodeId}`);
        if (nodesDataset) nodesDataset.remove(nodeId);
    }
    droppedNodes.clear();

    // Re-render the empty log
    renderEventLog();

    showToast('info', 'Log Cleared', 'Displayed events and offline nodes have been cleared');
}

/**
 * Initialize event listeners
 */
function initEventListeners() {
    // Scan button
    document.getElementById('scan-btn').addEventListener('click', requestScan);

    // Scanning settings and Event Log pages load when opened.
    R7.onShow('settings', null, loadSettings);
    // The pop-up filter applies on every page, so read it at start too.
    fetch('/api/settings').then(r => r.ok ? r.json() : null)
        .then(s => { if (s && s.popup_nodes) popupNodes = s.popup_nodes; }).catch(() => {});
    R7.onShow('eventlog', null, loadEventLog);

    document.getElementById('filter-rf-only').addEventListener('change', () => {
        renderCurrentNetwork({ notifyChanges: false });
    });

    for (const id of ['filter-infra-only', 'filter-selected-view', 'filter-neighbours']) {
        document.getElementById(id)?.addEventListener('change', () => {
            renderCurrentNetwork({ notifyChanges: false });
        });
    }

    document.getElementById('filter-infra').addEventListener('change', () => {
        renderCurrentNetwork({ notifyChanges: false });
    });

    document.getElementById('scan-selected-only').addEventListener('change', async () => {
        renderCurrentNetwork({ notifyChanges: false });
        await saveSelectedScanMode();
    });

    // Close panel buttons
    document.getElementById('close-panel').addEventListener('click', hidePanel);

    // Save settings button
    document.getElementById('save-settings').addEventListener('click', saveSettings);

    // Save layout button
    document.getElementById('save-layout').addEventListener('click', saveNodeLayout);

    // Reset positions button
    document.getElementById('reset-positions').addEventListener('click', resetNodePositions);

    // Log filter checkboxes
    document.getElementById('filter-nodes').addEventListener('change', renderEventLog);
    document.getElementById('filter-links').addEventListener('change', renderEventLog);
    document.getElementById('filter-freq').addEventListener('change', renderEventLog);
    document.getElementById('filter-system')?.addEventListener('change', renderEventLog);
    document.getElementById('log-node-search').addEventListener('input', renderEventLog);

    // Clear log button
    document.getElementById('clear-log-btn').addEventListener('click', clearDisplayedLog);
}

/**
 * Save the current node layout to the server database
 */
async function saveNodeLayout() {
    if (!network) return;

    const positions = {};
    const livePositions = network.getPositions();
    for (const [nodeId, pos] of Object.entries(livePositions)) {
        positions[nodeId] = { x: pos.x, y: pos.y };
    }

    if (Object.keys(positions).length === 0) {
        showToast('warning', 'Nothing to Save', 'No nodes are currently displayed');
        return;
    }

    try {
        const response = await fetch('/api/node-positions', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ positions: positions })
        });
        const result = await response.json();
        if (!response.ok || !result.success) {
            throw new Error(result.error || 'Server rejected the layout');
        }

        // Keep the in-memory server layout in sync without a reload.
        // Merge: the server preserves positions for nodes a filter is hiding.
        serverPositions = { ...serverPositions, ...positions };
        showToast('success', 'Layout Saved', `Saved positions for ${result.saved} nodes to the database`);
    } catch (error) {
        console.error('Error saving node layout:', error);
        showToast('error', 'Layout Not Saved', error.message);
    }
}

/**
 * Reset all node positions and re-run physics layout
 */
async function resetNodePositions() {
    if (!confirm('Reset all node positions? This will re-run the automatic layout and delete the layout saved in the database.')) {
        return;
    }

    // Clear localStorage
    localStorage.removeItem(POSITIONS_STORAGE_KEY);

    // Clear the layout saved in the database so it does not reapply on reload
    serverPositions = {};
    try {
        await fetch('/api/node-positions', { method: 'DELETE' });
    } catch (error) {
        console.error('Error clearing saved node layout:', error);
    }

    if (!network) return;

    // Clear fixed positions from all nodes
    nodesDataset.forEach(node => {
        nodesDataset.update({
            id: node.id,
            x: undefined,
            y: undefined,
            fixed: { x: false, y: false }
        });
    });

    // Re-enable physics temporarily to re-layout
    isInitialLoad = true;
    network.setOptions({ physics: { enabled: true } });
}

/**
 * Load initial data
 */
async function loadInitialData() {
    try {
        // Load settings first to get poll interval
        const settingsResponse = await fetch('/api/settings');
        const settings = await settingsResponse.json();
        if (settings.poll_interval) {
            pollInterval = settings.poll_interval;
        }
        document.getElementById('scan-selected-only').checked = settings.scan_selected_only === 'true';

        // Load the saved layout before the first render so it applies
        // to nodes that have no position in this browser's localStorage
        try {
            const positionsResponse = await fetch('/api/node-positions');
            const positionsData = await positionsResponse.json();
            serverPositions = positionsData.positions || {};
        } catch (error) {
            console.error('Error loading saved node layout:', error);
        }

        const response = await fetch('/api/network');
        fullNetworkData = await response.json();
        renderCurrentNetwork({ notifyChanges: false });

        // Also get status
        const statusResponse = await fetch('/api/status');
        const status = await statusResponse.json();
        const maxDepth = status.last_result ? status.last_result.max_depth_reached : 0;
        updateStats(status.node_count, status.link_count, status.last_scan, maxDepth);

    } catch (error) {
        console.error('Error loading initial data:', error);
    }
}

/**
 * Main initialization
 */
/**
 * Run one startup step so a failure (e.g. a library that did not load)
 * is reported on screen instead of silently aborting the remaining steps.
 */
function runStartupStep(label, step) {
    try {
        step();
    } catch (error) {
        console.error(`Startup step failed: ${label}`, error);
        showToast('error', `${label} failed to start`,
            escapeHtml(error && error.message ? error.message : String(error)) +
            '<br>Other features should still work. Try a hard refresh (Ctrl+F5).', 0);
    }
}

document.addEventListener('DOMContentLoaded', () => {
    console.log('Initializing AREDN Network Monitor');

    runStartupStep('Network graph', initNetwork);
    runStartupStep('Live updates', initSocket);
    runStartupStep('Page controls', initEventListeners);
    runStartupStep('Initial data load', loadInitialData);
});
