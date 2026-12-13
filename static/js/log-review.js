/**
 * Checks > Syslog (tab `logreview`, syslog_review.py, TODO #163): the node
 * logs reduced to message types and flagged serious / new / spike / constant
 * against each node's previous week. Findings grouped by node; a node with
 * many new types (usually a reboot or someone working on it) starts folded.
 * "Show lines" opens Node Logs filtered to the node and the message text.
 * Admins can mute a type for one node or the whole mesh, with a reason.
 */
const LogReview = {
    hours: 24,
    kind: '',
    q: '',
    showMuted: false,
    data: null,
    KINDS: { serious: ['Serious', 'critical'], new: ['New', 'info'], spike: ['Spike', 'warning'], constant: ['Constant', 'warning'] },
    FOLD_AT: 6,

    init() {
        const el = document.getElementById('logreview-panel');
        if (!el || this.ready) return;
        this.ready = true;
        el.innerHTML = `
            <div class="lr-bar">
                <label>Window <select id="lr-hours"><option value="24">24 h</option><option value="72">3 days</option><option value="168">7 days</option></select></label>
                <label>Show <select id="lr-kind"><option value="">everything flagged</option><option value="serious">serious</option>
                    <option value="new">new</option><option value="spike">spikes</option><option value="constant">constant</option></select></label>
                <label>Node or text <input id="lr-q" type="search" placeholder="e.g. hap3-1, lan3"></label>
                <label><input type="checkbox" id="lr-muted"> muted too</label>
                <button class="btn btn-secondary btn-small" id="lr-reload">Reload</button>
            </div>
            <div id="lr-body"><p class="log-empty">Loading…</p></div>`;
        el.querySelector('#lr-hours').addEventListener('change', e => { this.hours = Number(e.target.value); this.load(); });
        el.querySelector('#lr-kind').addEventListener('change', e => { this.kind = e.target.value; this.render(); });
        el.querySelector('#lr-q').addEventListener('input', e => { this.q = e.target.value.trim().toLowerCase(); this.render(); });
        el.querySelector('#lr-muted').addEventListener('change', e => { this.showMuted = e.target.checked; this.load(); });
        el.querySelector('#lr-reload').addEventListener('click', () => this.load());
        el.addEventListener('click', e => this.click(e));
    },

    async load() {
        this.init();
        const body = document.getElementById('lr-body');
        if (!body) return;
        body.innerHTML = '<p class="loading">Loading…</p>';
        try {
            const r = await fetch(`/api/syslog/review?hours=${this.hours}${this.showMuted ? '&muted=1' : ''}`);
            this.data = await r.json();
        } catch (error) {
            body.innerHTML = '<p class="log-empty">Could not ask the server for the syslog review.</p>';
            return;
        }
        this.render();
    },

    matches(f) {
        if (this.kind && !f.kinds.includes(this.kind)) return false;
        if (!this.q) return true;
        return [f.node, f.program, f.template, f.example].join(' ').toLowerCase().includes(this.q);
    },

    badge(k) {
        const [label, cls] = this.KINDS[k] || [k, 'info'];
        return `<span class="badge-sev ${cls}">${label}</span>`;
    },

    rowHtml(f, i) {
        const usual = f.usual_per_day == null ? '—' : (f.usual_per_day < 1 && f.usual_per_day > 0 ? '<1' : Math.round(f.usual_per_day));
        const text = f.example ? f.example : `${f.program}: ${f.template}`;
        const firstNode = f.first_seen ? f.first_seen.slice(5, 16) : '—';
        const mesh = f.mesh_new ? ' <small class="form-hint">never seen on the mesh before</small>'
            : (f.mesh_nodes > 1 ? ` <small class="form-hint">${f.mesh_nodes} nodes</small>` : '');
        const muted = f.muted ? `<br><small class="form-hint">muted${f.muted_all ? ' everywhere' : ''}${f.muted.reason ? ': ' + this.esc(f.muted.reason) : ''}</small>` : '';
        const actions = `<button class="btn btn-secondary btn-small" data-act="lines" data-i="${i}">Show lines</button>`
            + (!this.data.is_admin ? '' : f.muted
                ? ` <button class="btn btn-secondary btn-small" data-act="unmute" data-i="${i}">Un-mute</button>`
                : ` <button class="btn btn-secondary btn-small" data-act="mute" data-i="${i}" title="Hide this message type after judging it">Mute…</button>`);
        return `<tr class="${f.muted ? 'lr-muted' : ''}">
            <td>${f.kinds.map(k => this.badge(k)).join(' ')}</td>
            <td><code class="lr-line" title="${this.esc(f.program + ': ' + f.template)}">${this.esc(text.slice(0, 300))}</code>${mesh}${muted}</td>
            <td class="num">${f.count}</td><td class="num">${usual}</td><td>${firstNode}</td><td class="lr-actions">${actions}</td>
        </tr>`;
    },

    render() {
        const body = document.getElementById('lr-body');
        const d = this.data;
        if (!body || !d) return;
        this.flat = [];
        const byNode = {};
        d.findings.filter(f => this.matches(f)).forEach(f => (byNode[f.node] = byNode[f.node] || []).push(f));
        const rank = f => ({ serious: 0, new: 1, spike: 2, constant: 3 })[f.kind];
        const nodes = Object.keys(byNode).sort((a, b) =>
            Math.min(...byNode[a].map(rank)) - Math.min(...byNode[b].map(rank)) || byNode[b].length - byNode[a].length || a.localeCompare(b));
        const head = '<thead><tr><th>Flag</th><th>Message (newest line; hover for the type)</th><th>Lines</th><th>Usual a day</th><th>First seen here</th><th></th></tr></thead>';
        const sections = nodes.map(n => {
            const list = byNode[n];
            const kinds = {};
            list.forEach(f => { kinds[f.kind] = (kinds[f.kind] || 0) + 1; });
            const summary = Object.entries(kinds).map(([k, c]) => `${c} ${this.KINDS[k][0].toLowerCase()}`).join(', ');
            const newOnly = list.filter(f => f.kind === 'new').length;
            const fold = newOnly >= this.FOLD_AT && !this.q ? ' lr-folded' : '';
            const rows = list.map(f => { this.flat.push(f); return this.rowHtml(f, this.flat.length - 1); }).join('');
            const stat = d.nodes[n] || {};
            return `<div class="lr-node${fold}">
                <h4><a href="/nodes/${encodeURIComponent(n)}">${this.esc(n)}</a> <small class="form-hint">${summary}; ${stat.lines || 0} lines</small>
                    ${fold ? `<button class="btn btn-secondary btn-small" data-act="unfold">Show ${list.length}</button>
                        <small class="form-hint">many new message types at once: usually a reboot or someone working on the node</small>` : ''}</h4>
                <div class="table-scroll-wrapper lr-table"><table class="info-table diag-table">${head}<tbody>${rows}</tbody></table></div>
            </div>`;
        }).join('');
        const c = d.counts;
        const s = d.settings;
        const notes = [];
        if (d.blind.length) notes.push(`<b>No log from</b> ${d.blind.map(n => `<a href="/nodes/${encodeURIComponent(n)}">${this.esc(n)}</a>`).join(', ')} <small class="form-hint">(infrastructure nodes: nothing can be reviewed for them)</small>`);
        if (d.learning.length) notes.push(`<b>Still learning</b> ${d.learning.map(n => this.esc(n)).join(', ')} <small class="form-hint">(under ${s.learn_days} days of log: new types not flagged yet)</small>`);
        body.innerHTML = `
            <p class="form-hint">${this.badge('serious')} ${c.serious} &nbsp; ${this.badge('new')} ${c.new} &nbsp; ${this.badge('spike')} ${c.spike} &nbsp; ${this.badge('constant')} ${c.constant}
                &nbsp;· ${Object.keys(d.nodes).length} nodes logged in the last ${d.hours} h; ${d.benign_lines} routine lines not shown${d.muted ? `, ${d.muted} muted` : ''}.
                Counted up to ${this.esc(d.updated_at || 'not yet')}.</p>
            <p class="form-hint">Serious = kernel warnings, crashes, out of memory, script exceptions. New = a message type this node never logged before.
                Spike = ${s.spike_factor}× its usual rate over the previous ${s.base_days} days (at least ${s.spike_min} lines). Constant = ${s.loud_per_day}+ a day.</p>
            ${notes.map(x => `<p>${x}</p>`).join('')}
            ${sections || '<p class="log-empty">Nothing flagged.</p>'}`;
    },

    async click(e) {
        const b = e.target.closest('button[data-act]');
        if (!b) return;
        const act = b.dataset.act;
        if (act === 'unfold') { b.closest('.lr-node').classList.remove('lr-folded'); b.remove(); return; }
        if (act === 'mute-cancel') { this.render(); return; }
        const f = this.flat[Number(b.dataset.i)];
        if (!f) return;
        if (act === 'lines') return this.showLines(f);
        if (act === 'unmute') {
            const node = f.muted_all ? '' : f.node;
            const r = await fetch(`/api/syslog/review/mute?hash=${f.hash}&node=${encodeURIComponent(node)}`, { method: 'DELETE' });
            if (r.ok) this.load();
            return;
        }
        if (act === 'mute') {
            const cell = b.closest('td');
            cell.innerHTML = `<div class="lr-mute-form">
                <select><option value="node">only ${this.esc(f.node)}</option><option value="all">every node</option></select>
                <input type="text" maxlength="300" placeholder="Why it is harmless or handled">
                <button class="btn btn-small" data-act="mute-save" data-i="${b.dataset.i}">Mute</button>
                <button class="btn btn-secondary btn-small" data-act="mute-cancel">Cancel</button>
                <small class="lr-msg"></small></div>`;
            cell.querySelector('input').focus();
            return;
        }
        if (act === 'mute-save') {
            const form = b.closest('.lr-mute-form');
            const r = await fetch('/api/syslog/review/mute', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ hash: f.hash, node: form.querySelector('select').value === 'all' ? '' : f.node,
                    reason: form.querySelector('input').value.trim() }) });
            if (!r.ok) {
                const d = await r.json().catch(() => ({}));
                form.querySelector('.lr-msg').textContent = d.error || 'Mute failed.';
                return;
            }
            this.load();
        }
    },

    showLines(f) {
        const set = (id, v) => { const el = document.getElementById(id); if (el) el.value = v; };
        set('sl-node', f.node);
        set('sl-q', f.search || '');
        set('sl-program', '');
        const hours = document.getElementById('sl-hours');
        if (hours) {
            const want = String(Math.max(this.hours, 24));
            hours.value = [...hours.options].some(o => o.value === want) ? want : hours.options[hours.options.length - 1].value;
        }
        document.querySelector('.tab-btn[data-tab="syslog"]')?.click();
        setTimeout(() => document.getElementById('sl-run')?.click(), 300);
    },

    esc(value) {
        return String(value ?? '')
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }
};
