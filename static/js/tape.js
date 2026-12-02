/**
 * On-the-air tape (tape.py): one slot per poll interval per node, heard /
 * degraded / missed / not polled, grouped by callsign with an "N of M on the
 * air" headline. Status page section (Nodes, Time and Search from the filter
 * bar) and `Tape.mountNode(el, name)` for the node page.
 */
const Tape = {
    // Last two scans (tape.py scan_state): up = heard on the last scan,
    // missed = not heard on the last but heard on the one before, down = neither.
    ARROWS: {
        up: ['&#9650;', 'Heard on the last scan'],
        missed: ['&#9654;', 'Not heard on the last scan, heard on the one before'],
        down: ['&#9660;', 'Not heard on the last two scans'],
    },

    arrow(state) {
        const a = this.ARROWS[state];
        return a ? `<span class="scan-arrow scan-${state}" title="${a[1]}" aria-label="${a[1]}">${a[0]}</span>` : '<span class="scan-arrow"></span>';
    },

    row(n) {
        const title = `${n.heard_pct == null ? '' : Math.round(n.heard_pct) + '% heard'} · ${n.polls} polls · last ${n.last || '—'}`
            + (n.permanent ? ' · permanent node' : '');
        return `<div class="tape-row" title="${R7.esc(title)}"><span class="tape-name">${R7.node(n.name)}${n.permanent && !n.last_ok ? ' <small class="form-hint">off the air</small>' : ''}</span>
            ${this.arrow(n.scan_state)}<span class="tape-bar">${[...n.tape].map(c => `<i class="ts-${c === '-' ? 'n' : c}"></i>`).join('')}</span>
            <span class="tape-pct">${n.heard_pct == null ? '' : Math.round(n.heard_pct) + '%'}</span>${this.contact(n.contact)}</div>`;
    },

    /** Last ping / last SSH login; red when older than 3 scans (SSH: 3 SSH rounds). */
    contact(c) {
        const when = (at) => (at.slice(0, 10) === this.localDay() ? at.slice(11, 16) : at.slice(5, 16));
        const one = (label, v, extra) => {
            if (!v || !v.at) return `<span class="contact-stale" title="${label}: never">${label} —</span>`;
            return `<span class="${v.stale ? 'contact-stale' : ''}" title="${R7.esc(`Last ${label}: ${v.at}${extra || ''}${v.stale ? ' (more than 3 ' + (label === 'ssh' ? 'SSH rounds' : 'scans') + ' ago)' : ''}`)}">${label} ${R7.esc(when(v.at))}</span>`;
        };
        if (!c) return '<span class="tape-contact"></span>';
        const ping = one('ping', c.last_ping, c.last_ping && c.last_ping.via ? `, via ${c.last_ping.via}` : ' (scanner poll)');
        const ssh = c.last_ssh ? one('ssh', c.last_ssh, c.last_ssh.error ? ` (last error: ${c.last_ssh.error})` : '') : '';
        return `<span class="tape-contact">${ping}${ssh ? ' ' + ssh : ''}</span>`;
    },

    localDay() {
        const d = new Date();
        return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    },

    legend(d) {
        return `<p class="form-hint">${d.slot_minutes}-minute slots, ${R7.esc(d.start.slice(5, 16))} → ${R7.esc(d.end.slice(11, 16))}:
            <i class="ts-h tape-key"></i> heard <i class="ts-d tape-key"></i> degraded (bare sysinfo) <i class="ts-m tape-key"></i> missed${d.off_mesh ? ' <i class="ts-o tape-key"></i> off the mesh (permanent node the scan can\'t find)' : ''}, blank = not polled</p>`;
    },

    init() {
        if (!document.getElementById('tape-report')) return;
        document.getElementById('tape-refresh').addEventListener('click', () => this.load());
        // Off by default; the choice is remembered in this browser.
        const group = document.getElementById('tape-group');
        try { group.checked = localStorage.getItem('tape-group') === '1'; } catch (e) { /* private mode */ }
        group.addEventListener('change', () => {
            try { localStorage.setItem('tape-group', group.checked ? '1' : '0'); } catch (e) { /* private mode */ }
            this.render();
        });
        R7.onShow('status', null, () => this.load());
        // Refresh the arrows after each scan, once that scan counts as complete
        // (tape.py waits SCAN_SETTLE_SECONDS), while the list is on screen.
        setInterval(() => {
            if (document.visibilityState === 'visible' && document.getElementById('status-view')?.classList.contains('active')) this.load();
        }, 60000);
        document.addEventListener('scan-complete', () => setTimeout(() => {
            const el = document.getElementById('tape-report');
            if (el && el.offsetParent !== null) this.load();
        }, 35000));
    },

    async load() {
        const gf = (typeof GlobalFilter !== 'undefined' && GlobalFilter.state) ? GlobalFilter : null;
        const p = new URLSearchParams({ hours: Math.min(R7.hours(), 168), scope: gf ? gf.scope() : 'all', search: gf?.state?.q || '', quiet: 'hide' });
        try {
            this.data = await R7.json('/api/reports/tape?' + p);
            this.render();
        } catch (e) {
            document.getElementById('tape-report').innerHTML = `<p class="log-empty">${R7.esc(e.message)}</p>`;
        }
    },

    render() {
        const d = this.data;
        if (!d) return;
        document.getElementById('tape-headline').textContent = d.headline.text
            + (d.quiet_hidden ? ` · ${d.quiet_hidden} Quiet node${d.quiet_hidden === 1 ? '' : 's'} hidden` : '');
        const byCall = document.getElementById('tape-group').checked;
        let html = this.legend(d);
        if (byCall) {
            d.groups.forEach(g => {
                html += `<div class="tape-group">${R7.esc(g.callsign)} <small class="form-hint">${g.on_air} of ${g.nodes} on the air</small></div>`;
                html += d.nodes.filter(n => n.callsign === g.callsign).map(n => this.row(n)).join('');
            });
        } else {
            html += d.nodes.map(n => this.row(n)).join('');
        }
        document.getElementById('tape-report').innerHTML = d.nodes.length ? html : '<p class="log-empty">No polled nodes in scope.</p>';
    },

    async mountNode(el, name, hours = 24) {
        if (!el) return;
        try {
            const d = await R7.json(`/api/reports/tape?hours=${hours}&node=${encodeURIComponent(name)}`);
            const n = d.nodes[0];
            el.innerHTML = n ? this.row(n) + this.legend(d) : '<p class="log-empty">Not polled in the last 24 hours.</p>';
        } catch (e) { el.innerHTML = `<p class="log-empty">${R7.esc(e.message)}</p>`; }
    },
};

Tape.init();
