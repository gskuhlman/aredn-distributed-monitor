/**
 * Service Checks section on the Diagnostics tab (service_check.py): every
 * advertised service with its probe result. An alarm needs consecutive
 * failures while the node itself answers the scanner.
 */
const ServiceChecks = {
    initialized: false,
    data: null,

    init() {
        if (this.initialized || !document.getElementById('sc-report')) return;
        this.initialized = true;
        document.getElementById('sc-refresh')?.addEventListener('click', () => this.load());
        document.getElementById('sc-run')?.addEventListener('click', () => this.run());
        document.getElementById('sc-all')?.addEventListener('change', () => this.render());
        if (typeof MuteControls !== 'undefined') MuteControls.bind(document.getElementById('sc-report'), () => this.load());
        document.getElementById('sc-m-add')?.addEventListener('click', () => this.addManual());
    },

    async addManual() {
        const v = id => document.getElementById(id).value.trim();
        const status = document.getElementById('sc-m-status');
        const btn = document.getElementById('sc-m-add');
        btn.disabled = true;
        status.textContent = 'Adding...';
        try {
            const r = await fetch('/api/services/manual', {
                method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ node: v('sc-m-node'), name: v('sc-m-name'), link: v('sc-m-link'), ip: v('sc-m-ip') })
            });
            const d = await r.json();
            if (!r.ok) throw new Error(d.error || 'failed');
            status.textContent = `Added ${d.service.name}. Checking...`;
            ['sc-m-name', 'sc-m-link', 'sc-m-ip'].forEach(id => { document.getElementById(id).value = ''; });
            await this.run();
            status.textContent = `Added ${d.service.name}.`;
        } catch (error) {
            status.textContent = `Not added: ${error.message}`;
        } finally {
            btn.disabled = false;
        }
    },

    async load() {
        this.init();
        this.setStatus('Loading...');
        try {
            this.data = await (await fetch('/api/services/checks')).json();
            if (typeof Quiet !== 'undefined') await Quiet.load();
            if (typeof MuteControls !== 'undefined') await MuteControls.loadAuth();
            this.render();
        } catch (error) {
            this.setStatus('Failed to load.');
        }
    },

    async run() {
        const btn = document.getElementById('sc-run');
        btn.disabled = true;
        this.setStatus('Checking every service (up to a minute)...');
        try {
            const r = await fetch('/api/services/checks/run', { method: 'POST' });
            const d = await r.json();
            if (!r.ok) throw new Error(d.error || 'check failed');
            this.data = d;
            this.render();
        } catch (error) {
            this.setStatus(`Check failed: ${error.message}`);
        } finally {
            btn.disabled = false;
        }
    },

    render() {
        const d = this.data;
        if (!d) return;
        const all = document.getElementById('sc-all')?.checked;
        const rank = { alarm: 0, down: 1, node_down: 2, silenced: 3, up: 4, ignored: 9 };
        const quiet = (s) => typeof Quiet !== 'undefined' && Quiet.has(s.node_name);
        const rows = d.services.filter(s => all || (['alarm', 'down', 'node_down', 'silenced'].includes(s.state) && !quiet(s)))
            .sort((a, b) => (rank[a.state] ?? 9) - (rank[b.state] ?? 9));
        const label = { alarm: 'alarm', down: 'failing', node_down: 'node down', up: 'up', external: 'outside mesh',
                        none: 'not probed', http: 'unchecked', tcp: 'unchecked', silenced: 'silenced', ignored: 'ignored' };
        const badge = { alarm: 'critical', down: 'warning', node_down: 'info', up: 'ok' };
        const muteNote = (m) => !m ? '' : m.mode === 'ignore' ? ' <small>(ignored)</small>'
            : ` <small>(silenced ${m.until ? 'until ' + this.esc(m.until.slice(0, 16)) : 'until enabled'})</small>`;
        const el = document.getElementById('sc-report');
        const admin = typeof MuteControls !== 'undefined' && MuteControls.admin;
        document.getElementById('sc-manual')?.classList.toggle('hidden', !admin);
        el.innerHTML = rows.length ? `<div class="table-scroll-wrapper"><table class="info-table diag-table">
            <thead><tr><th>State</th><th>Node</th><th>Service</th><th>Link</th><th>Last result</th><th>Last 50 checks · uptime</th><th>Last OK</th>${admin ? '<th></th>' : ''}</tr></thead>
            <tbody>${rows.map(s => `<tr>
                <td><span class="diag-badge infra-badge-${badge[s.state] || 'info'}">${this.esc(label[s.state] || s.state)}</span></td>
                <td><a href="/nodes/${encodeURIComponent(s.node_name)}">${this.esc(s.node_name)}</a></td>
                <td>${this.esc(s.service_name)}${s.manual ? ' <small title="Entered by hand: the node does not advertise it">(hand-entered)</small>' : ''}${muteNote(s.mute)}</td>
                <td class="sc-link">${this.esc(s.link || '')}</td>
                <td>${s.ok === 1 ? `answered${s.last_ms != null ? ` in ${s.last_ms} ms` : ''}` : this.esc(s.last_error || '-')}</td>
                <td>${ServiceHistory.cell(s.node_name, s.service_name, s.beats, s.uptime)}</td>
                <td>${this.esc(s.last_ok || '-')}</td>${admin ? `<td>${MuteControls.removeButton(s.node_name, s.service_name)}</td>` : ''}</tr>`).join('')}</tbody></table></div>`
            : '<p class="log-empty">Every probed service answers.</p>';
        ServiceHistory.bind(el, document.getElementById('sc-history'));
        const c = d.counts;
        this.setStatus(`${c.up || 0} up, ${c.alarm || 0} alarm, ${c.down || 0} failing, ${c.node_down || 0} on down nodes, `
            + `${(c.external || 0) + (c.none || 0)} not probed`
            + (c.silenced ? `, ${c.silenced} silenced` : '') + (c.ignored ? `, ${c.ignored} ignored` : '')
            + ` · checked every ${d.interval_minutes} min`
            + (d.last_check ? ` · last ${d.last_check}` : '') + (d.enabled ? '' : ' · scheduled checks off'));
    },

    setStatus(text) {
        const el = document.getElementById('sc-status');
        if (el) el.textContent = text;
    },

    esc(value) {
        return String(value ?? '')
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }
};

document.addEventListener('DOMContentLoaded', () => ServiceChecks.init());
