// Wall display (/wall): agency tiles, the Status page's ticker line, agency
// details (as on /board/agencies), located mesh plot and the on-the-air tape, refreshed every 30 s; F = full screen, keeps the screen
// awake where the browser allows it, reloads itself every 6 hours.
(function () {
    'use strict';
    const esc = window.AgencyTiles.esc;
    let lastOk = 0;

    async function get(url) {
        const res = await fetch(url, { cache: 'no-store' });
        if (!res.ok) throw new Error(url + ' ' + res.status);
        return res.json();
    }

    // The Status page's scrolling ticker line (ticker.js), same items and wording.
    function ticker(data) {
        const el = document.getElementById('wall-scroll');
        const text = data.items.slice(0, 10).map(i => `${(i.t || '').slice(11, 16)} ${i.text}`).join('   •   ');
        const next = text || 'All quiet in the last 24 hours.';
        if (el.dataset.text === next) return;      // don't restart the scroll when nothing changed
        el.dataset.text = next;
        el.innerHTML = `<span>${esc(next)}</span>`;
    }

    function agencies(d) {
        window.AgencyTiles.render(document.getElementById('wall-agencies'), d);
        window.AgencyTiles.renderDetails(document.getElementById('wall-details'), d);
    }

    // Leaflet map on the Channel Map's base map (offline Protomaps and/or
    // online tiles); the plain SVG plot stays as the fallback.
    let lmap = null, lgroup = null, fitted = false, mapFailed = false;
    async function plot(net) {
        if (!mapFailed && typeof ChannelMap !== 'undefined') {
            try {
                await mapPlot(net);
                return;
            } catch (e) {
                console.warn('wall map: falling back to the plain plot', e);
                mapFailed = true;
                document.getElementById('wall-map').hidden = true;
                document.getElementById('wall-plot').style.display = '';
            }
        }
        svgPlot(net);
    }

    const LINK_COLOR = { good: '#52be80', degraded: '#f0b429' };
    const VIEW_KEY = 'wall-map-view';
    let userMoved = false, autoMoving = false, lastNet = null;
    function loadView() {
        try {
            const v = JSON.parse(localStorage.getItem(VIEW_KEY) || 'null');
            return v && isFinite(v.lat) && isFinite(v.lon) && isFinite(v.zoom) ? v : null;
        } catch (e) { return null; }
    }
    function saveView() {
        const c = lmap.getCenter();
        try { localStorage.setItem(VIEW_KEY, JSON.stringify({ lat: c.lat, lon: c.lng, zoom: lmap.getZoom() })); }
        catch (e) { /* private mode */ }
    }
    async function mapPlot(net) {
        await ChannelMap.ensureBase();
        const box = document.getElementById('wall-map');
        if (!lmap) {
            box.hidden = false;
            document.getElementById('wall-plot').style.display = 'none';
            // Zoom with the +/- buttons, the wheel or a pinch, drag to pan; the
            // view is kept in this browser across the 6-hourly reloads. "Fit"
            // goes back to the automatic view.
            lmap = L.map(box, { zoomControl: true, attributionControl: true, keyboard: false, zoomSnap: 0.5 })
                .setView([42.0, -91.67], 10);
            ChannelMap.addBaseLayers(lmap);
            lgroup = L.layerGroup().addTo(lmap);
            window.addEventListener('resize', () => lmap.invalidateSize());
            const saved = loadView();
            if (saved) { lmap.setView([saved.lat, saved.lon], saved.zoom); fitted = true; }
            lmap.on('moveend', () => { if (userMoved) saveView(); });
            ['zoomstart', 'dragstart'].forEach(ev => lmap.on(ev, () => { if (!autoMoving) userMoved = true; }));
            const Fit = L.Control.extend({
                onAdd() {
                    const b = L.DomUtil.create('button', 'wall-map-fit');
                    b.type = 'button';
                    b.textContent = 'Fit';
                    b.title = 'Back to the automatic view';
                    L.DomEvent.disableClickPropagation(b);
                    b.addEventListener('click', () => {
                        try { localStorage.removeItem(VIEW_KEY); } catch (e) { /* private mode */ }
                        userMoved = false;
                        fitted = false;
                        mapPlot(lastNet);
                    });
                    return b;
                }
            });
            new Fit({ position: 'topleft' }).addTo(lmap);
        }
        lastNet = net;
        const nodes = net.nodes.filter(n => n.lat != null && n.lon != null && !n.is_link_only);
        const at = {};
        nodes.forEach(n => { at[n.id] = n; });
        lgroup.clearLayers();
        net.edges.filter(e => at[e.from] && at[e.to] && /rf|dtd/i.test(e.link_type || '')).forEach(e => {
            const a = at[e.from], b = at[e.to];
            L.polyline([[a.lat, a.lon], [b.lat, b.lon]], {
                color: LINK_COLOR[e.status] || '#ec7063', weight: 2, opacity: 0.85,
                dashArray: LINK_COLOR[e.status] ? null : '4 3', interactive: false
            }).addTo(lgroup);
        });
        nodes.forEach(n => {
            const color = n.is_inactive ? '#ec7063' : n.is_infrastructure ? '#2e86c1' : '#566573';
            L.circleMarker([n.lat, n.lon], {
                radius: n.is_infrastructure ? 6 : 4, color: '#fff', weight: n.is_infrastructure ? 1.5 : 1,
                fillColor: color, fillOpacity: 0.95
            }).bindTooltip(esc(n.id)).addTo(lgroup);
        });
        if (!fitted && nodes.length) {
            // Fit the main cluster: nodes within FIT_KM of the median position
            // (like the Map tab), so a few far nodes don't zoom the map out.
            const FIT_KM = 40;
            const med = a => a.slice().sort((x, y) => x - y)[Math.floor(a.length / 2)];
            const mlat = med(nodes.map(n => n.lat)), mlon = med(nodes.map(n => n.lon));
            const km = n => 111 * Math.hypot(n.lat - mlat, (n.lon - mlon) * Math.cos(mlat * Math.PI / 180));
            let keep = nodes.filter(n => km(n) <= FIT_KM);
            if (keep.length < 2) keep = nodes;
            lmap.invalidateSize();
            autoMoving = true;          // the automatic fit is not the viewer's choice: not saved
            lmap.once('moveend', () => { autoMoving = false; });
            lmap.fitBounds(keep.map(n => [n.lat, n.lon]), { padding: [20, 20], maxZoom: 13 });
            setTimeout(() => { autoMoving = false; }, 1500);
            fitted = true;
            userMoved = false;
        }
    }

    function svgPlot(net) {
        const svg = document.getElementById('wall-plot');
        const nodes = net.nodes.filter(n => n.lat != null && n.lon != null && !n.is_link_only);
        if (!nodes.length) { svg.innerHTML = '<text x="300" y="200" text-anchor="middle" class="wp-empty">No located nodes</text>'; return; }
        // Fit the densest part: drop the 5% farthest from the median so one far node doesn't squash the rest.
        const med = a => a.slice().sort((x, y) => x - y)[Math.floor(a.length / 2)];
        const mlat = med(nodes.map(n => n.lat)), mlon = med(nodes.map(n => n.lon));
        const dist = n => Math.hypot(n.lat - mlat, (n.lon - mlon) * Math.cos(mlat * Math.PI / 180));
        const keep = nodes.slice().sort((a, b) => dist(a) - dist(b)).slice(0, Math.max(1, Math.ceil(nodes.length * 0.95)));
        const k = Math.cos(mlat * Math.PI / 180);
        const xs = keep.map(n => n.lon * k), ys = keep.map(n => n.lat);
        const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
        const span = Math.max(x1 - x0, (y1 - y0) * 1.5, 1e-3), pad = 24;
        const sx = (600 - 2 * pad) / span, cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
        const P = {};
        nodes.forEach(n => {
            const x = 300 + (n.lon * k - cx) * sx, y = 200 - (n.lat - cy) * sx;
            if (x > -10 && x < 610 && y > -10 && y < 410) P[n.id] = [x, y, n];
        });
        const lines = net.edges.filter(e => P[e.from] && P[e.to] && /rf|dtd/i.test(e.link_type || '')).map(e => {
            const a = P[e.from], b = P[e.to];
            const cls = e.status === 'good' ? 'wp-good' : e.status === 'degraded' ? 'wp-degr' : 'wp-bad';
            return `<line x1="${a[0].toFixed(1)}" y1="${a[1].toFixed(1)}" x2="${b[0].toFixed(1)}" y2="${b[1].toFixed(1)}" class="${cls}"/>`;
        });
        const dots = Object.values(P).map(([x, y, n]) => {
            const cls = n.is_inactive ? 'wp-down' : n.is_infrastructure ? 'wp-infra' : 'wp-node';
            const r = n.is_infrastructure ? 5 : 3;
            return `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="${r}" class="${cls}"><title>${esc(n.id)}</title></circle>`;
        });
        svg.innerHTML = lines.join('') + dots.join('');
    }

    // Same arrows as the Status page (tape.py scan_state, last two scans).
    function scanArrow(state) {
        const a = { up: ['&#9650;', 'Heard on the last scan'],
                    missed: ['&#9654;', 'Not heard on the last scan, heard on the one before'],
                    down: ['&#9660;', 'Not heard on the last two scans'] }[state];
        return a ? `<span class="scan-arrow scan-${state}" title="${a[1]}">${a[0]}</span>` : '<span class="scan-arrow"></span>';
    }

    // Last ping / last SSH, same rules as the Status page (red = more than 3 scans / SSH rounds ago).
    function contact(c) {
        if (!c) return '<span class="wtape-contact"></span>';
        const d = new Date();
        const today = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
        const one = (label, v, extra) => {
            if (!v || !v.at) return `<span class="contact-stale">${label} —</span>`;
            const when = v.at.slice(0, 10) === today ? v.at.slice(11, 16) : v.at.slice(5, 16);
            return `<span class="${v.stale ? 'contact-stale' : ''}" title="${esc(`Last ${label}: ${v.at}${extra || ''}`)}">${label} ${esc(when)}</span>`;
        };
        const ping = one('ping', c.last_ping, c.last_ping && c.last_ping.via ? `, via ${c.last_ping.via}` : '');
        const ssh = c.last_ssh ? ' ' + one('ssh', c.last_ssh, c.last_ssh.error ? ` (${c.last_ssh.error})` : '') : '';
        return `<span class="wtape-contact">${ping}${ssh}</span>`;
    }

    function tape(data) {
        document.getElementById('wall-headline').textContent = data.headline ? data.headline.text : '';
        const el = document.getElementById('wall-tape');
        const rows = data.nodes.slice().sort((a, b) => (b.is_infrastructure - a.is_infrastructure) || a.name.localeCompare(b.name));
        el.innerHTML = rows.map(n => `<div class="wtape-row"><span class="wtape-name${n.is_infrastructure ? ' infra' : ''}">${esc(n.name)}</span>
            ${scanArrow(n.scan_state)}<span class="wtape-bar">${[...n.tape].map(c => `<i class="ts-${c === '-' ? 'n' : c}"></i>`).join('')}</span>
            <span class="wtape-pct">${n.heard_pct == null ? '' : Math.round(n.heard_pct) + '%'}</span>${contact(n.contact)}</div>`).join('');
    }

    function storm(s) {
        const el = document.getElementById('wall-storm');
        el.hidden = !s.warning;
        el.textContent = s.warning ? '⛈ ' + s.text : '';
    }

    function notes(d) {
        const el = document.getElementById('wall-notes');
        if (!el) return;
        el.hidden = !d.notes.length;
        el.textContent = d.notes.map(n => '📌 ' + n.text).join('   ·   ');
    }

    async function refresh() {
        const jobs = [
            get('/api/boards/agencies').then(agencies),
            get('/api/ticker?limit=20').then(ticker),
            get('/api/network').then(plot),
            get('/api/reports/tape?hours=24&scope=infrastructure-connected&quiet=hide').then(tape),
            get('/api/weather/storm').then(storm).catch(() => {}),
            get('/api/status-notes').then(notes).catch(() => {}),
        ];
        const res = await Promise.allSettled(jobs);
        if (res.some(r => r.status === 'fulfilled')) lastOk = Date.now();
    }

    function clock() {
        const now = new Date();
        document.getElementById('wall-clock').textContent = now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
        const live = document.getElementById('wall-live');
        const age = (Date.now() - lastOk) / 1000;
        live.className = 'wall-live ' + (!lastOk || age > 180 ? 'stale' : 'ok');
        live.title = lastOk ? `Updated ${Math.round(age)} s ago` : 'Not updated yet';
    }

    let wakeLock = null;
    async function keepAwake() {
        try { if ('wakeLock' in navigator && document.visibilityState === 'visible') wakeLock = await navigator.wakeLock.request('screen'); }
        catch (e) { /* not allowed here */ }
    }
    document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') keepAwake(); });
    document.addEventListener('keydown', e => {
        if ((e.key === 'f' || e.key === 'F') && !e.ctrlKey && !e.metaKey) {
            if (document.fullscreenElement) document.exitFullscreen(); else document.documentElement.requestFullscreen().catch(() => {});
        }
    });

    refresh();
    keepAwake();
    setInterval(refresh, 30000);
    setInterval(clock, 1000);
    setTimeout(() => location.reload(), 6 * 3600 * 1000);
})();
