/* /selftest page: mesh-wide self-test grid, cable alarms, pending radio work, test catalog. */
(function () {
    const e = v => String(v == null ? '' : v).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const label = { pass: 'PASS', marginal: 'MARGINAL', fail: 'FAIL', info: 'INFO', skip: 'SKIP' };
    const badge = st => st ? `<span class="st-badge st-${e(st)}">${label[st] || e(st)}</span>` : '<span class="form-hint">no run</span>';
    const nodeLink = n => `<a href="/nodes/${encodeURIComponent(n)}#overview">${e(n)}</a>`;

    async function json(url, opts) {
        const r = await fetch(url, opts);
        const d = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
        return d;
    }

    async function loadGrid() {
        const box = document.getElementById('stp-grid');
        try {
            const d = await json('/api/selftest-grid');
            const rows = d.nodes.map(n => {
                const r = n.run;
                if (!r) return `<tr><td>${badge(null)}</td><td>${nodeLink(n.node_name)}${n.infrastructure ? ' <span class="form-hint">infra</span>' : ''}</td><td colspan="4" class="form-hint">Not tested yet</td></tr>`;
                const fails = (n.fails || []).map(f => `<li><strong>${e(f.name)}</strong>${f.subject !== n.node_name ? ` <span class="form-hint">${e(f.kind)} ${e(f.subject)}</span>` : ''}: ${e(f.detail || '')}</li>`).join('');
                return `<tr class="st-row-${e(r.overall)}">
                    <td>${badge(r.overall)}</td>
                    <td>${nodeLink(n.node_name)}${n.infrastructure ? ' <span class="form-hint">infra</span>' : ''}</td>
                    <td>${e(r.generated_at)}<div class="form-hint">${e(r.trigger)}${r.neighbours ? ' + neighbours' : ''} · ${e(r.duration_s)} s</div></td>
                    <td><span class="st-count st-fail">${r.n_fail || 0}</span> <span class="st-count st-marginal">${r.n_marginal || 0}</span> <span class="st-count st-pass">${r.n_pass || 0}</span></td>
                    <td>${n.previous_at ? `${n.worse ? `<span class="st-count st-fail">▼ ${n.worse}</span>` : ''} ${n.better ? `<span class="st-count st-pass">▲ ${n.better}</span>` : ''}${!n.worse && !n.better ? '<span class="form-hint">no change</span>' : ''}` : '<span class="form-hint">first run</span>'}</td>
                    <td>${fails ? `<details><summary>${n.fails.length} fail${n.fails.length > 1 ? 's' : ''}</summary><ul class="st-fail-list">${fails}</ul></details>` : ''}</td></tr>`;
            }).join('');
            const c = { pass: 0, marginal: 0, fail: 0 };
            d.nodes.forEach(n => { if (n.run && c[n.run.overall] != null) c[n.run.overall]++; });
            box.innerHTML = `<p><span class="st-count st-fail">${c.fail} fail</span> <span class="st-count st-marginal">${c.marginal} marginal</span>
                <span class="st-count st-pass">${c.pass} pass</span> <span class="form-hint">· nightly ${d.nightly_enabled ? 'at ' + e(d.nightly_time) : 'off'}</span></p>
                <table class="data-table st-table"><thead><tr><th></th><th>Node</th><th>Newest run</th><th>Fail / marginal / pass</th><th>Since the run before</th><th>Fails</th></tr></thead>
                <tbody>${rows || '<tr><td colspan="6">No nodes.</td></tr>'}</tbody></table>`;
        } catch (err) {
            box.innerHTML = `<p class="error">${e(err.message)}</p>`;
        }
    }

    async function loadCable() {
        const box = document.getElementById('stp-cable');
        try {
            const d = await json('/api/dtd-alarms');
            box.innerHTML = d.length ? `<table class="data-table"><thead><tr><th>Pinging end</th><th>Cabled neighbour</th><th>Since</th><th>Problem</th></tr></thead><tbody>${d.map(a => `<tr class="st-row-fail"><td>${nodeLink(a.source_node)}</td><td>${nodeLink(a.target_node)}</td><td>${e(a.since)}</td><td>${e(a.detail)}</td></tr>`).join('')}</tbody></table>`
                : '<p class="st-allgood">No cable link alarm.</p>';
        } catch (err) {
            box.innerHTML = `<p class="error">${e(err.message)}</p>`;
        }
    }

    async function loadPlan() {
        const box = document.getElementById('stp-plan');
        try {
            const d = await json('/api/radio-plan');
            const sel = document.querySelector('#stp-plan-add select[name=kind]');
            if (sel && !sel.options.length) sel.innerHTML = d.kinds.map(k => `<option>${e(k)}</option>`).join('');
            const rows = d.items.map(it => {
                const st = it.status === 'open' ? (it.kind === 'manual' ? 'info' : (it.matches ? 'pass' : 'marginal')) : (it.status === 'done' ? 'pass' : 'skip');
                const stText = it.status === 'open' ? (it.kind === 'manual' ? 'to do (by hand)' : (it.matches ? 'matches now' : 'not yet')) : it.status;
                const btns = it.status === 'open'
                    ? `<button class="btn btn-secondary btn-small" data-id="${it.id}" data-status="done">Done</button> <button class="btn btn-secondary btn-small" data-id="${it.id}" data-status="dropped">Drop</button>`
                    : `<button class="btn btn-secondary btn-small" data-id="${it.id}" data-status="open">Reopen</button>`;
                return `<tr class="st-row-${st}"><td><span class="st-badge st-${st}">${e(stText)}</span></td><td>${nodeLink(it.node_name)}</td>
                    <td>${e(it.kind)} ${e(it.target || '')}</td><td>${e(it.status === 'open' ? (it.now || '') : (it.observed || ''))}</td>
                    <td>${e(it.note || '')}${it.done_at ? `<div class="form-hint">${e(it.status)} ${e(it.done_at)} by ${e(it.done_by || '')}</div>` : ''}</td><td>${btns}</td></tr>`;
            }).join('');
            box.innerHTML = `<table class="data-table st-table"><thead><tr><th></th><th>Node</th><th>Planned</th><th>Node reports</th><th>Note</th><th></th></tr></thead>
                <tbody>${rows || '<tr><td colspan="6">Nothing pending.</td></tr>'}</tbody></table>`;
            box.querySelectorAll('button[data-id]').forEach(b => b.addEventListener('click', async () => {
                b.disabled = true;
                try {
                    await json(`/api/radio-plan/${b.dataset.id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ status: b.dataset.status }) });
                    loadPlan();
                } catch (err) { b.disabled = false; alertStatus(err.message); }
            }));
        } catch (err) {
            box.innerHTML = `<p class="error">${e(err.message)}</p>`;
        }
    }

    function alertStatus(msg) {
        const s = document.getElementById('stp-plan-status');
        if (s) s.textContent = msg;
    }

    async function loadCatalog() {
        const box = document.getElementById('stp-catalog');
        try {
            const d = await json('/api/selftest-catalog');
            const groups = {};
            d.forEach(t => (groups[t.group] = groups[t.group] || []).push(t));
            const scope = { node: 'node and each neighbour', link: 'each link', mesh: 'once per run' };
            box.innerHTML = `<p class="form-hint">${d.length} tests, ${d.filter(t => t.learned).length} of them from lessons learned on this mesh.</p>`
                + Object.entries(groups).map(([g, ts]) => `<h3>${e(g)}</h3><table class="data-table st-table"><thead><tr><th>Test</th><th>Runs on</th><th>What it checks</th><th>Learned</th></tr></thead><tbody>
                ${ts.map(t => `<tr><td><strong>${e(t.name)}</strong><div class="form-hint"><code>${e(t.id)}</code></div></td><td>${e(scope[t.scope] || t.scope)}</td>
                    <td>${e(t.doc || '')}</td><td>${t.learned ? `<span class="st-learned">learned</span> ${e(t.learned)}` : ''}</td></tr>`).join('')}</tbody></table>`).join('');
        } catch (err) {
            box.innerHTML = `<p class="error">${e(err.message)}</p>`;
        }
    }

    function loadAll() { loadGrid(); loadCable(); loadPlan(); loadCatalog(); }

    document.getElementById('stp-refresh').addEventListener('click', loadAll);
    document.getElementById('stp-nightly').addEventListener('click', async ev => {
        const s = document.getElementById('stp-nightly-status');
        ev.target.disabled = true;
        try {
            await json('/api/selftest-nightly', { method: 'POST' });
            s.textContent = 'Started: one node at a time, about 20 s each. Refresh to see results come in.';
        } catch (err) { s.textContent = err.message; }
        ev.target.disabled = false;
    });
    document.getElementById('stp-plan-add').addEventListener('submit', async ev => {
        ev.preventDefault();
        const f = new FormData(ev.target);
        try {
            await json('/api/radio-plan', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(Object.fromEntries(f)) });
            ev.target.reset();
            alertStatus('Added.');
            loadPlan();
        } catch (err) { alertStatus(err.message); }
    });
    loadAll();
})();
