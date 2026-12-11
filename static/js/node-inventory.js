/**
 * Node page "Inventory": this node's row from the club's node inventory
 * spreadsheet (node_inventory.py): owner, device / antenna serial numbers,
 * model, antenna, location, height, channel, addresses, notes. Shown only to
 * a logged-in user; admins can upload a new CSV export (replaces every row).
 */
const NodeInventory = {
    FIELDS: [
        ['ownership', 'Ownership'], ['model', 'Brand / model'], ['device_serial', 'Device serial #'],
        ['antenna', 'Antenna / dish'], ['antenna_serial', 'Antenna serial #'], ['location', 'Location'],
        ['height', 'Height'], ['channel', 'Channel'], ['mesh_bandwidth', 'Mesh bandwidth'],
        ['mesh_address', 'Mesh address'], ['lan_address', 'LAN address'], ['lan_hosts', 'LAN hosts'],
        ['notes', 'Notes'],
    ],

    async load(node, el) {
        let d;
        try {
            d = await (await fetch(`/api/node-inventory/${encodeURIComponent(node)}`)).json();
        } catch (error) {
            el.innerHTML = '<p class="log-empty">Could not ask the server for the inventory.</p>';
            return;
        }
        if (d.hidden) {
            el.innerHTML = '<p class="log-empty">Log in to see the inventory (serial numbers are private).</p>';
            return;
        }
        const it = d.item;
        let body;
        if (!d.count) {
            body = '<p class="log-empty">No inventory imported yet.</p>';
        } else if (!it) {
            body = '<p class="log-empty">This node is not in the inventory spreadsheet (no row with its name or IP address).</p>';
        } else {
            const rows = this.FIELDS.filter(([k]) => it[k])
                .map(([k, label]) => `<tr><th>${label}</th><td>${this.esc(it[k])}</td></tr>`).join('');
            const named = it.node_name !== node ? `<p class="form-hint">Listed in the sheet as ${this.esc(it.node_name.toUpperCase())}.</p>` : '';
            body = `${named}<table class="kv-table">${rows}</table>`;
        }
        el.innerHTML = `${body}
            <p class="form-hint">${d.source ? `From ${this.esc(d.source)}, ` : ''}${d.imported_at ? `imported ${this.esc(d.imported_at)}. ` : ''}
                <label class="btn btn-small btn-secondary">Import CSV…<input type="file" accept=".csv,text/csv" hidden></label>
                <span class="ni-msg"></span></p>`;
        el.querySelector('input[type=file]').addEventListener('change', ev => this.upload(node, el, ev.target.files[0]));
    },

    async upload(node, el, file) {
        if (!file) return;
        const msg = el.querySelector('.ni-msg');
        msg.textContent = 'Importing...';
        const form = new FormData();
        form.append('file', file);
        const r = await fetch('/api/node-inventory/import', { method: 'POST', body: form });
        const d = await r.json().catch(() => ({}));
        if (!r.ok) {
            msg.textContent = d.error || 'Import failed.';
            return;
        }
        await this.load(node, el);
        el.querySelector('.ni-msg').textContent = `Imported ${d.count} rows, ${d.matched} matched to monitor nodes.`;
    },

    esc(value) {
        return String(value ?? '')
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }
};

document.addEventListener('DOMContentLoaded', () => {
    const el = document.getElementById('node-inventory');
    if (el && window.NODE_NAME) NodeInventory.load(window.NODE_NAME, el);
});
