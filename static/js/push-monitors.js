/**
 * Status "Push Monitors" (push_monitors.py, TODO #97): devices and scripts that
 * call a secret URL every N minutes; an alarm when the calls stop or the
 * device reports status=down. Everyone sees the list; admins (and a node owner,
 * for monitors on their own nodes) add, edit, pause and delete, and see the
 * secret URL with copy-ready examples.
 */
const PushMonitors = {
    data: null,
    bound: false,

    esc(v) {
        return String(v ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    },

    init() {
        if (this.bound || !document.getElementById('pm-report')) return;
        this.bound = true;
        document.getElementById('pm-refresh').addEventListener('click', () => this.load());
        document.getElementById('pm-add').addEventListener('click', () => this.form(null));
        document.getElementById('pm-report').addEventListener('click', (e) => this.click(e));
        if (typeof R7 !== 'undefined') R7.onShow('status', null, () => this.load());
    },

    async load() {
        const el = document.getElementById('pm-report');
        if (!el) return;
        try {
            this.data = await (await fetch('/api/push-monitors')).json();
            this.render();
        } catch (e) {
            el.innerHTML = '<p class="log-empty">Failed to load.</p>';
        }
    },

    stateBadge(m) {
        const label = { up: 'up', waiting: 'waiting for the first call', paused: 'paused',
            missing: 'calls stopped', down: 'reports a failure' }[m.state] || m.state;
        const cls = { up: 'sc-up', missing: 'sc-down', down: 'sc-down' }[m.state] || 'form-hint';
        return `<strong class="${cls}">${this.esc(label)}</strong>`;
    },

    beats(m) {
        if (!m.beats.length) return '';
        return `<span class="sh-bar" role="img" aria-label="Last ${m.beats.length} calls">${m.beats.map(b =>
            `<i class="${b[1] ? 'sh-up' : 'sh-down'}" title="${this.esc(b[0])}${b[3] ? ' · ' + this.esc(b[3]) : ''}${b[2] != null ? ` · ${b[2]} ms` : ''}"></i>`).join('')}</span>`;
    },

    render() {
        const el = document.getElementById('pm-report');
        const list = this.data?.monitors || [];
        const c = this.data?.counts || {};
        document.getElementById('pm-status').textContent = list.length
            ? `${list.length} monitor${list.length === 1 ? '' : 's'}: ${Object.entries(c).map(([k, n]) => `${n} ${k}`).join(', ')}` : '';
        if (!list.length) {
            el.innerHTML = '<p class="log-empty">No push monitors yet. Add one for a device or script that should call in every few minutes.</p>';
            return;
        }
        el.innerHTML = `<div class="table-scroll-wrapper"><table class="info-table diag-table">
            <thead><tr><th>Name</th><th>Node</th><th>State</th><th>Last call</th><th>Every</th><th>Last calls</th><th>Owner</th><th></th></tr></thead><tbody>
            ${list.map(m => `<tr data-pm="${m.id}">
                <td>${this.esc(m.name)}${m.note ? `<br><small class="form-hint">${this.esc(m.note)}</small>` : ''}</td>
                <td>${m.node_name ? `<a href="/nodes/${encodeURIComponent(m.node_name)}">${this.esc(m.node_name)}</a>` : '<small>none</small>'}</td>
                <td>${this.stateBadge(m)}${m.since && (m.state === 'missing' || m.state === 'down') ? `<br><small>since ${this.esc(m.since.slice(5, 16))}</small>` : ''}</td>
                <td>${m.last_call ? this.esc(m.last_call.slice(5, 16)) : '<small>never</small>'}${m.last_msg ? `<br><small>${this.esc(m.last_msg)}</small>` : ''}</td>
                <td>${m.interval_minutes} min <small>+${m.grace_minutes}</small></td>
                <td>${this.beats(m)}</td>
                <td>${m.owner ? this.esc(m.owner.toUpperCase()) : ''}</td>
                <td class="svc-actions">${m.can_edit ? `
                    <button class="btn btn-small btn-secondary" data-pm-act="url">URL</button>
                    <button class="btn btn-small btn-secondary" data-pm-act="edit">Edit</button>
                    <button class="btn btn-small btn-secondary" data-pm-act="${m.enabled ? 'pause' : 'resume'}">${m.enabled ? 'Pause' : 'Resume'}</button>
                    <button class="btn btn-small btn-secondary" data-pm-act="delete">Delete</button>` : ''}</td>
            </tr>`).join('')}</tbody></table></div>`;
    },

    find(id) { return (this.data?.monitors || []).find(m => m.id === Number(id)); },

    async click(e) {
        const b = e.target.closest('[data-pm-act]');
        if (!b) return;
        const tr = b.closest('tr');
        const m = this.find(tr.dataset.pm);
        const act = b.dataset.pmAct;
        if (act === 'url') return this.showUrl(tr, m);
        if (act === 'edit') return this.form(m, tr);
        if (act === 'pause' || act === 'resume') return this.send('PATCH', m.id, { enabled: act === 'resume' });
        if (act === 'delete') {
            // Inline confirm, no browser dialog.
            const cell = b.parentElement;
            cell.innerHTML = `<small>Delete ${this.esc(m.name)} and its history?</small>
                <button class="btn btn-small btn-danger" data-pm-act="delete-yes">Delete</button>
                <button class="btn btn-small btn-secondary" data-pm-act="cancel">Cancel</button>`;
            return;
        }
        if (act === 'delete-yes') return this.send('DELETE', m.id);
        if (act === 'cancel') return this.render();
        if (act === 'new-url') return this.send('PATCH', m.id, { new_token: true }, () => {
            const row = document.querySelector(`#pm-report tr[data-pm="${m.id}"]`);
            if (row) this.showUrl(row, this.find(m.id));
        });
    },

    closeExtra(tr) {
        const next = tr.nextElementSibling;
        if (next && next.classList.contains('pm-extra')) { next.remove(); return true; }
        return false;
    },

    showUrl(tr, m) {
        if (this.closeExtra(tr)) return;
        const url = m.url;
        const row = document.createElement('tr');
        row.className = 'pm-extra';
        row.innerHTML = `<td colspan="${tr.children.length}"><div class="pm-url">
            <label>Push URL (keep it secret: anyone with it can check in)
                <input class="form-input" readonly value="${this.esc(url)}"></label>
            <div class="mh-controls"><button class="btn btn-small btn-secondary" data-pm-copy>Copy</button>
                <button class="btn btn-small btn-secondary" data-pm-act="new-url" title="The old URL stops working">New URL</button></div>
            <p class="form-hint">Call it every ${m.interval_minutes} minutes. Add <code>?status=down&amp;msg=why</code> to report a failure
                (alarm at once), <code>?msg=text</code> to show a note, <code>?ping=ms</code> for a number. GET or POST both work.</p>
            <pre class="pm-examples">*/${Math.max(1, Math.min(59, m.interval_minutes))} * * * * curl -fsS -m 10 '${this.esc(url)}' &gt;/dev/null
wget -q -O /dev/null '${this.esc(url)}?msg=battery+12.6V'</pre></div></td>`;
        tr.after(row);
        row.querySelector('[data-pm-copy]').addEventListener('click', async (ev) => {
            const input = row.querySelector('input');
            try { await navigator.clipboard.writeText(input.value); ev.target.textContent = 'Copied'; }
            catch (err) { input.select(); }
        });
    },

    form(m, tr) {
        const host = tr || document.getElementById('pm-new');
        if (tr && this.closeExtra(tr)) return;
        const v = (k, d = '') => this.esc(m ? (m[k] ?? d) : d);
        const html = `<form class="pm-form">
            <div class="svcset-grid">
                <label>Name<input class="form-input" name="name" maxlength="80" required value="${v('name')}" placeholder="e.g. Collins battery monitor"></label>
                <label>Attached to node (optional)<input class="form-input" name="node_name" value="${v('node_name')}" placeholder="node name"></label>
                <label>Expect a call every (min)<input class="form-input" name="interval_minutes" type="number" min="1" max="10080" value="${v('interval_minutes', 5)}"></label>
                <label>Grace (min)<input class="form-input" name="grace_minutes" type="number" min="0" max="1440" value="${v('grace_minutes', 5)}"></label>
                <label>Note<input class="form-input" name="note" maxlength="500" value="${v('note')}"></label>
            </div>
            <p class="form-hint">Alerts go to the owner of the attached node (or whoever adds it) and to the Notifications rules;
                a maintenance window on the node holds them.</p>
            <div class="svcset-buttons"><button class="btn btn-small btn-primary" type="submit">${m ? 'Save' : 'Add'}</button>
                <button class="btn btn-small btn-secondary" type="button" data-pm-cancel>Cancel</button>
                <span class="svcset-msg"></span></div></form>`;
        let box;
        if (tr) {
            box = document.createElement('tr');
            box.className = 'pm-extra';
            box.innerHTML = `<td colspan="${tr.children.length}">${html}</td>`;
            tr.after(box);
        } else {
            host.innerHTML = html;
            box = host;
        }
        const form = box.querySelector('form');
        box.querySelector('[data-pm-cancel]').addEventListener('click', () => tr ? box.remove() : (host.innerHTML = ''));
        form.addEventListener('submit', async (e) => {
            e.preventDefault();
            const f = new FormData(form);
            const body = Object.fromEntries(['name', 'node_name', 'interval_minutes', 'grace_minutes', 'note'].map(k => [k, f.get(k)]));
            const ok = await this.send(m ? 'PATCH' : 'POST', m ? m.id : null, body, null, form.querySelector('.svcset-msg'));
            if (ok && !tr) host.innerHTML = '';
        });
    },

    async send(method, id, body, after, msgEl) {
        const r = await fetch(id ? `/api/push-monitors/${id}` : '/api/push-monitors', {
            method, headers: { 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined
        });
        const d = await r.json().catch(() => ({}));
        if (!r.ok) {
            const text = d.error || `Failed (${r.status})`;
            if (msgEl) { msgEl.textContent = text; msgEl.className = 'svcset-msg sc-down'; }
            else document.getElementById('pm-status').textContent = text;
            return false;
        }
        await this.load();
        if (after) after();
        return true;
    }
};

document.addEventListener('DOMContentLoaded', () => PushMonitors.init());
