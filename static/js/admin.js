/**
 * Admin page: login for changes (auth.py), database care (db_care.py), SSH
 * radio details setup and status (ssh_collect.py) and collectors /
 * distributed status (distributed_status.py).
 */
const Admin = {
    ds: null,

    init() {
        const on = (id, fn) => document.getElementById(id)?.addEventListener('click', fn);
        on('admin-pw-set', () => this.setPassword(document.getElementById('admin-pw-new').value));
        on('admin-pw-clear', () => {
            if (window.confirm('Remove the password? Anyone on the network can then make changes.')) this.setPassword('');
        });
        on('admin-login', async () => { await Auth.prompt('Log in'); this.loadAuth(); });
        on('admin-logout', async () => { await Auth.logout(); this.loadAuth(); });
        on('db-refresh', () => this.loadDb());
        on('db-backup', () => this.dbAction('backup', 'Backing up…'));
        on('db-download', () => {
            document.getElementById('db-status').textContent = 'Copying the database; the download starts in a few seconds (gzip, .db.gz).';
        });
        on('db-vacuum', () => {
            if (window.confirm('Run VACUUM now? The database is locked while it runs (a minute or more on a large file); '
                + 'scans and pages wait for it.')) this.dbAction('vacuum', 'VACUUM running…');
        });
        on('an-save', () => this.saveNotes());
        on('an-reload', () => this.loadNotes());
        on('ds-refresh', () => this.loadDs());
        on('ssh-refresh', () => this.loadSsh());
        on('ssh-collect-all', () => this.collectSsh());
        document.getElementById('ds-filter')?.addEventListener('change', () => this.renderDs());
        document.addEventListener('auth-changed', () => this.loadAuth());
        this.loadAuth();
        this.loadDb();
        this.loadNotes();
        this.loadDs();
        this.loadSsh();
    },

    async loadSsh() {
        const el = document.getElementById('ssh-admin');
        if (!el) return;
        let d;
        try {
            d = await (await fetch('/api/ssh/status')).json();
        } catch (error) {
            el.innerHTML = '<p class="log-empty">Failed to load.</p>';
            return;
        }
        const setup = d.key_present
            ? `<p>Public key (paste into each node's SSH keys; AREDN's SSH is port ${this.esc(d.port)}, user ${this.esc(d.user)}):</p>
                <code class="ssh-pubkey">${this.esc(d.public_key || '(public key file missing)')}</code>`
            : `<p class="node-warning">No key yet. On this PC run <code>python ssh_collect.py --keygen</code> in the app folder,
                then reload this page for the public key.</p>`;
        const badge = n => n.error_kind ? `<span class="diag-badge infra-badge-warning">${this.esc(n.error_kind)}</span>`
            : n.last_ok ? '<span class="diag-badge infra-badge-ok">ok</span>' : '<span class="form-hint">not tried</span>';
        el.innerHTML = setup + `<p class="form-hint">${d.enabled ? `Collecting every ${d.interval_minutes} min (logs and settings every ${d.slow_hours} h)`
                : d.configured ? 'Not collecting until the key exists.' : 'Turned off (SSH_COLLECT_ENABLED).'}
            ${d.running ? ' · running now' : ''} · ssh: ${this.esc(d.ssh_exe)} · host keys pinned in ${this.esc(d.known_hosts)}</p>
            <div class="table-scroll-wrapper"><table class="info-table diag-table">
            <thead><tr><th>Node</th><th>State</th><th>Last OK</th><th>Logs & settings</th><th>Last error</th></tr></thead>
            <tbody>${d.nodes.map(n => `<tr><td><a href="/nodes/${encodeURIComponent(n.node_name)}">${this.esc(n.node_name)}</a></td>
                <td>${badge(n)}</td><td>${this.esc(n.last_ok || '-')}</td><td>${this.esc(n.last_slow || '-')}</td>
                <td class="form-hint">${this.esc(n.error || '')}${n.hint ? ` (${this.esc(n.hint)})` : ''}</td></tr>`).join('')}</tbody></table></div>`
            + (d.alarms.length ? `<p class="node-warning">${d.alarms.length} chain / stream alarm(s): ${d.alarms.map(a =>
                `${this.esc(a.node_name)} ↔ ${this.esc(a.peer)}`).join(', ')}</p>` : '');
    },

    async collectSsh() {
        const r = await fetch('/api/ssh/collect', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
        const d = await r.json().catch(() => ({}));
        if (!r.ok) {
            document.getElementById('ssh-admin').insertAdjacentHTML('afterbegin',
                `<p class="node-warning">${this.esc(d.error || 'Could not start the collection.')}</p>`);
            return;
        }
        setTimeout(() => this.loadSsh(), 1500);
    },

    async loadAuth() {
        const s = await Auth.status();
        if (!s) return;
        const el = document.getElementById('admin-auth');
        el.innerHTML = `<p>${s.enabled
            ? `<span class="diag-badge infra-badge-ok">On</span> Actions need a login`
              + (s.source === 'env' ? ' (password from ADMIN_PASSWORD).' : '.')
              + (s.proxy_header ? ` A reverse proxy header ${this.esc(s.proxy_header)} also counts.` : '')
            : '<span class="diag-badge infra-badge-warning">Off</span> No password: anyone on the network can make changes.'}</p>
            <p class="form-hint">${s.logged_in ? `Logged in as ${this.esc(s.user || 'operator')}` + (s.expires ? ` until ${this.esc(s.expires)}` : '') : 'Not logged in.'}</p>`;
        document.getElementById('admin-auth-badge').textContent = s.logged_in ? 'Logged in' : (s.enabled ? 'Read-only' : '');
        document.getElementById('admin-pw-set').disabled = s.source === 'env';
        document.getElementById('admin-pw-clear').disabled = s.source !== 'stored';
    },

    async setPassword(pw) {
        const status = document.getElementById('admin-pw-status');
        const r = await fetch('/api/auth/password', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ new: pw, current: document.getElementById('admin-pw-current').value })
        });
        const d = await r.json().catch(() => ({}));
        status.textContent = r.ok ? (pw ? 'Password set. Log in to make changes.' : 'Password removed.') : (d.error || 'Failed');
        document.getElementById('admin-pw-new').value = '';
        document.getElementById('admin-pw-current').value = '';
        this.loadAuth();
    },

    size(b) {
        if (b == null) return '-';
        const u = ['B', 'KB', 'MB', 'GB'];
        let i = 0;
        while (b >= 1024 && i < u.length - 1) { b /= 1024; i++; }
        return `${b.toFixed(i ? 1 : 0)} ${u[i]}`;
    },

    // Analyst notes (analyst_notes.py): Markdown carried in every backup's _readme.
    async loadNotes() {
        const status = document.getElementById('an-status');
        if (!status) return;
        try {
            const d = await (await fetch('/api/admin/analyst-notes')).json();
            document.getElementById('an-text').value = d.text || '';
            status.textContent = d.saved_at ? `Saved ${d.saved_at}${d.author ? ' by ' + d.author : ''} · ${d.versions} version(s)` : 'Nothing saved yet.';
        } catch (e) { status.textContent = 'Could not load the notes.'; }
    },

    async saveNotes() {
        const status = document.getElementById('an-status');
        const btn = document.getElementById('an-save');
        btn.disabled = true;
        status.textContent = 'Saving…';
        try {
            const r = await fetch('/api/admin/analyst-notes', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ text: document.getElementById('an-text').value }) });
            const d = await r.json().catch(() => ({}));
            if (!r.ok) throw new Error(d.error || `Failed (${r.status})`);
            status.textContent = `Saved ${d.saved_at}${d.author ? ' by ' + d.author : ''} · ${d.versions} version(s)`;
        } catch (e) { status.textContent = e.message; }
        btn.disabled = false;
    },

    async loadDb() {
        try {
            const d = await (await fetch('/api/admin/database')).json();
            document.getElementById('db-summary').innerHTML = `<p>File ${this.esc(d.path)}: <strong>${this.size(d.file_bytes)}</strong>`
                + (d.wal_bytes ? ` + WAL ${this.size(d.wal_bytes)}` : '') + ` · free pages ${this.size(d.free_bytes)}`
                + ` (${d.pages ? Math.round(100 * d.free_pages / d.pages) : 0}% reclaimable by VACUUM) · journal ${this.esc(d.journal_mode)}</p>`
                + (d.task.running ? `<p class="node-warning">${this.esc(d.task.running)} running…</p>` : '')
                + (d.task.last ? `<p class="form-hint">Last task: ${this.esc(d.task.last.task)} at ${this.esc(d.task.last.at)} — `
                    + `${d.task.last.ok ? 'ok' : 'failed: ' + this.esc(d.task.last.error)}</p>` : '');
            document.getElementById('db-tables').innerHTML = `<div class="table-scroll-wrapper"><table class="info-table diag-table">
                <thead><tr><th>Table</th><th>Rows</th><th>Size (est.)</th><th>Share</th><th>Rows/day (7 d)</th><th>Growth/day</th><th>Oldest</th></tr></thead>
                <tbody>${d.tables.map(t => `<tr><td>${this.esc(t.table)}</td><td>${t.rows.toLocaleString()}</td>
                    <td>${this.size(t.est_bytes)}</td><td>${t.est_pct}%</td><td>${t.rows_per_day_7d?.toLocaleString() ?? '-'}</td>
                    <td>${this.size(t.bytes_per_day)}</td><td>${this.esc((t.oldest || '').slice(0, 16))}</td></tr>`).join('')}</tbody></table></div>`;
            document.getElementById('db-retention').innerHTML = `<table class="info-table diag-table"><tbody>${d.retention.map(r =>
                `<tr><td>${this.esc(r.key)}</td><td>${this.esc(r.value)} ${this.esc(r.unit)}</td><td class="form-hint">${this.esc(r.applies)}</td></tr>`).join('')}
                </tbody></table><p class="form-hint">Set these as environment variables (or the database retention setting on the main page).</p>`;
            const b = d.backup;
            document.getElementById('db-backups').innerHTML = `<p class="form-hint">${b.enabled ? `Nightly at ${this.esc(b.time)}` : 'Nightly backups off (BACKUP_ENABLED=0)'},
                keeping ${b.keep} in ${this.esc(b.dir)}.</p>` + (d.backups.length ? `<table class="info-table diag-table"><tbody>${d.backups.map(x =>
                `<tr><td>${this.esc(x.file)}</td><td>${this.esc(x.taken_at)}</td><td>${this.size(x.bytes)}</td>
                <td><a class="btn btn-small btn-secondary" href="/api/admin/database/backups/${encodeURIComponent(x.file)}" download
                    title="Admins only: a full copy of the database, including password hashes and e-mail addresses">Download</a></td></tr>`).join('')}</tbody></table>
                <p class="form-hint">Downloads need an admin login. A backup holds password hashes and e-mail addresses; keep it private.</p>`
                : '<p class="log-empty">No backups yet.</p>');
        } catch (error) {
            document.getElementById('db-summary').innerHTML = '<p class="log-empty">Failed to load.</p>';
        }
    },

    async dbAction(kind, busy) {
        const status = document.getElementById('db-status');
        status.textContent = busy;
        const r = await fetch(`/api/admin/database/${kind}`, { method: 'POST' });
        const d = await r.json().catch(() => ({}));
        status.textContent = r.ok ? (kind === 'backup' ? `Backup ${d.file} (${this.size(d.bytes)}) written.`
            : `VACUUM done: ${this.size(d.before_bytes)} → ${this.size(d.after_bytes)}.`) : (d.error || 'Failed');
        this.loadDb();
    },

    async loadDs() {
        try {
            this.ds = await (await fetch('/api/status/distributed')).json();
            const d = this.ds;
            document.getElementById('ds-summary').innerHTML = `<p>Source: <strong>${this.esc(d.source)}</strong>`
                + (d.error ? ` <span class="node-warning">${this.esc(d.error)}</span>` : '') + ` · ${d.healthy_collectors} healthy collector(s)</p>`
                + `<table class="info-table diag-table"><thead><tr><th>Collector</th><th>Site</th><th>Last heartbeat (UTC)</th><th>State</th></tr></thead>
                <tbody>${d.collectors.map(c => `<tr><td>${this.esc(c.collector_id)}${c.local ? ' <small>(this PC)</small>' : ''}</td>
                    <td>${this.esc(c.site || '')}</td><td>${this.esc(c.last_heartbeat)}</td>
                    <td>${c.healthy ? '<span class="diag-badge infra-badge-ok">healthy</span>' : c.aborted ? 'lost its starting node' : 'stale'}</td></tr>`).join('')}</tbody></table>`
                + `<p>${Object.entries(d.counts).map(([k, v]) => `${this.esc(k)}: <strong>${v}</strong>`).join(' · ')}</p>`
                + (d.note ? `<p class="form-hint">${this.esc(d.note)}</p>` : '');
            this.renderDs();
        } catch (error) {
            document.getElementById('ds-summary').innerHTML = '<p class="log-empty">Failed to load.</p>';
        }
    },

    renderDs() {
        if (!this.ds) return;
        const f = document.getElementById('ds-filter').value;
        const rows = this.ds.nodes.filter(n => !f || (f === 'problem' ? n.status !== 'UP' : n.status === f));
        document.getElementById('ds-nodes').innerHTML = rows.length ? `<div class="table-scroll-wrapper"><table class="info-table diag-table">
            <thead><tr><th>Node</th><th>Status</th><th>Why</th><th>Last seen (UTC)</th></tr></thead>
            <tbody>${rows.map(n => `<tr><td><a href="/nodes/${encodeURIComponent(n.node)}">${this.esc(n.node)}</a></td>
                <td>${this.esc(n.status)}</td><td class="form-hint">${this.esc(n.why)}</td><td>${this.esc(n.last_seen || '-')}</td></tr>`).join('')}
            </tbody></table></div>` : '<p class="log-empty">No nodes in this state.</p>';
    },

    esc(value) {
        return String(value ?? '')
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }
};

document.addEventListener('DOMContentLoaded', () => Admin.init());
