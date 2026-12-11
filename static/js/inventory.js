/**
 * Admin > Inventory: every node in the filter bar's scope (All / Selected /
 * Infrastructure, + neighbours and permanent nodes) with its row from the
 * club's node inventory spreadsheet (node_inventory.report), grouped by
 * location then callsign. Admins only: serial numbers, owners' contacts.
 * Search filters the loaded rows here; Import CSV replaces the sheet.
 */
const Inventory = {
    scope: 'all',
    search: '',
    data: null,
    loadedScope: null,

    async load() {
        const el = document.getElementById('inventory-panel');
        if (!el) return;
        if (this.data && this.loadedScope === this.scope) return this.render();
        el.innerHTML = '<p class="loading">Loading…</p>';
        let d;
        try {
            d = await (await fetch(`/api/inventory?scope=${encodeURIComponent(this.scope)}`)).json();
        } catch (error) {
            el.innerHTML = '<p class="log-empty">Could not ask the server for the inventory.</p>';
            return;
        }
        if (d.hidden) {
            this.data = null;
            el.innerHTML = '<p class="log-empty">The inventory is for admins only (serial numbers and owners\' contacts are private). Log in as an admin.</p>';
            return;
        }
        this.data = d;
        this.loadedScope = this.scope;
        this.render();
    },

    matches(r, q) {
        if (!q) return true;
        const hay = [r.node, r.sheet_name, r.description, r.mesh_ip, r.lan_ip, ...(r.macs || []), r.device_serial,
            r.antenna_serial, r.model, r.ownership, r.owner_name, ...(r.contact || []), r.antenna, r.location,
            r.callsign, r.notes].filter(Boolean).join(' ').toLowerCase();
        return q.toLowerCase().split(/\s+/).every(w => hay.includes(w));
    },

    channel(r) {
        if (r.rf_status && String(r.rf_status).toLowerCase() === 'off') return 'radio off';
        const parts = [];
        if (r.channel != null && r.channel !== '') parts.push(`ch ${r.channel}`);
        if (r.frequency) parts.push(`${r.frequency} MHz`);
        if (r.chanbw) parts.push(`${r.chanbw} MHz wide`);
        const live = parts.join(', ');
        if (!live) return r.sheet_channel ? `${this.esc(r.sheet_channel)} <small class="form-hint">(sheet)</small>` : '—';
        return this.esc(live) + (r.sheet_channel ? `<br><small class="form-hint">sheet: ${this.esc(r.sheet_channel)}</small>` : '');
    },

    cell(v) { return v == null || v === '' ? '—' : this.esc(v); },

    rowHtml(r) {
        const node = r.node
            ? `<a href="/nodes/${encodeURIComponent(r.node)}">${this.esc(r.node)}</a>${r.infrastructure ? ' <span class="badge-sev info" title="Infrastructure">infra</span>' : ''}`
              + (r.sheet_name && r.sheet_name !== r.node ? `<br><small class="form-hint">sheet: ${this.esc(r.sheet_name.toUpperCase())}</small>` : '')
              + (!r.in_sheet ? '<br><small class="form-hint">not in the sheet</small>' : '')
            : `${this.esc((r.sheet_name || '').toUpperCase())}<br><small class="form-hint">not seen on the mesh</small>`;
        const ll = r.lat != null && r.lon != null && (r.lat || r.lon)
            ? `${Number(r.lat).toFixed(5)}, ${Number(r.lon).toFixed(5)}` : '—';
        const owner = [r.ownership, r.owner_name].filter(Boolean).map(v => this.esc(v)).join('<br>') || '—';
        const contact = (r.contact || []).length ? r.contact.map(c => this.esc(c)).join('<br>') : '—';
        const model = this.cell(r.model) + (r.sheet_model && r.model && r.sheet_model.toLowerCase() !== String(r.model).toLowerCase()
            ? `<br><small class="form-hint">sheet: ${this.esc(r.sheet_model)}</small>` : '');
        return `<tr>
            <td>${node}</td><td>${this.cell(r.description)}</td><td>${this.cell(r.mesh_ip)}</td><td>${this.cell(r.lan_ip)}</td>
            <td>${(r.macs || []).length ? r.macs.map(m => this.esc(m)).join('<br>') : '—'}</td>
            <td>${this.cell(r.device_serial)}</td><td>${this.channel(r)}</td><td>${ll}</td>
            <td>${contact}</td><td>${model}</td><td>${owner}</td>
            <td>${this.cell(r.antenna)}${r.height ? `<br><small class="form-hint">${this.esc(r.height)}</small>` : ''}</td>
            <td>${this.cell(r.antenna_serial)}</td>
        </tr>`;
    },

    render() {
        const el = document.getElementById('inventory-panel');
        const d = this.data;
        if (!el || !d) return;
        const q = this.search.trim();
        let shown = 0;
        const head = `<thead><tr><th>Node</th><th>Description</th><th>IP</th><th>LAN IP</th><th>MAC</th><th>Serial #</th>
            <th>Channel</th><th>Lat / long</th><th>Contact</th><th>Model</th><th>Owner</th><th>Antenna</th><th>Antenna serial #</th></tr></thead>`;
        const groups = d.groups.map(g => {
            const calls = g.callsigns.map(c => {
                const rows = c.rows.filter(r => this.matches(r, q));
                shown += rows.length;
                return rows.length ? `<tr class="inv-callsign"><th colspan="13">${this.esc(c.callsign)} <small class="form-hint">${rows.length}</small></th></tr>${rows.map(r => this.rowHtml(r)).join('')}` : '';
            }).join('');
            return calls ? `<h4>${this.esc(g.location)}</h4><div class="table-scroll-wrapper"><table class="info-table diag-table inv-table">${head}<tbody>${calls}</tbody></table></div>` : '';
        }).join('');
        el.innerHTML = `
            <p class="form-hint">${d.count} rows: ${d.in_sheet} in the sheet (${d.sheet_only} not seen on the mesh), ${d.not_in_sheet} monitor nodes not in the sheet.
                ${q ? `${shown} match the search.` : ''}
                ${d.source ? `Sheet: ${this.esc(d.source)}, imported ${this.esc(d.imported_at)}.` : 'No sheet imported yet.'}
                <label class="btn btn-small btn-secondary">Import CSV…<input type="file" accept=".csv,text/csv" hidden></label>
                <button class="btn btn-small btn-secondary" id="inv-export">Export CSV</button>
                <span class="inv-msg"></span></p>
            ${groups || '<p class="log-empty">No nodes in this scope.</p>'}`;
        el.querySelector('input[type=file]').addEventListener('change', ev => this.upload(ev.target.files[0]));
        el.querySelector('#inv-export').addEventListener('click', () => this.exportCsv());
    },

    async upload(file) {
        if (!file) return;
        const msg = document.querySelector('#inventory-panel .inv-msg');
        msg.textContent = 'Importing…';
        const form = new FormData();
        form.append('file', file);
        const r = await fetch('/api/node-inventory/import', { method: 'POST', body: form });
        const d = await r.json().catch(() => ({}));
        if (!r.ok) { msg.textContent = d.error || 'Import failed.'; return; }
        this.data = null;
        await this.load();
        const m = document.querySelector('#inventory-panel .inv-msg');
        if (m) m.textContent = `Imported ${d.count} rows, ${d.matched} matched to monitor nodes.`;
    },

    exportCsv() {
        const cols = ['location', 'callsign', 'node', 'sheet_name', 'description', 'mesh_ip', 'lan_ip', 'macs', 'device_serial',
            'channel', 'frequency', 'chanbw', 'sheet_channel', 'lat', 'lon', 'contact', 'model', 'ownership', 'owner_name',
            'antenna', 'antenna_serial', 'height', 'notes'];
        const q = this.search.trim();
        const lines = [cols.join(',')];
        this.data.groups.forEach(g => g.callsigns.forEach(c => c.rows.filter(r => this.matches(r, q)).forEach(r => {
            lines.push(cols.map(k => {
                const v = Array.isArray(r[k]) ? r[k].join(' ') : (r[k] ?? '');
                return /[",\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : String(v);
            }).join(','));
        })));
        const a = document.createElement('a');
        a.href = URL.createObjectURL(new Blob([lines.join('\n')], { type: 'text/csv' }));
        a.download = `inventory-${this.scope}.csv`;
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    },

    esc(value) {
        return String(value ?? '')
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }
};
