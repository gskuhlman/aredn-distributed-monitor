/**
 * Per-service check settings (service_check.py service_check_settings, TODO #95/#96):
 * how often to check, how often while failing, failures before the alarm, and for
 * web pages the expected HTTP status, a keyword that must (or must not) be on the
 * page and whether to follow redirects. Node page Services table: a "Check
 * settings" button per service opens an inline form under the row. Admins, or
 * the node owner logged in with their callsign (a login is asked for on click).
 *
 *   ServiceSettings.summary(settings)          short text for the Check cell ('' = defaults)
 *   ServiceSettings.button(node, service)      the button
 *   ServiceSettings.bind(table, defaults, onDone)
 */
const ServiceSettings = {
    esc(v) { return MuteControls.esc(v); },

    summary(s) {
        if (!s || !s.custom) return '';
        const d = this.defaults || {};
        const parts = [];
        if (s.interval_minutes !== d.interval_minutes) parts.push(`every ${s.interval_minutes} min`);
        if (s.retry_minutes !== Math.min(d.retry_minutes, s.interval_minutes)) parts.push(`${s.retry_minutes} min while failing`);
        if (s.fails !== d.fails) parts.push(`alarm after ${s.fails}`);
        if (s.expect_status) parts.push(`HTTP ${s.expect_status}`);
        if (s.keyword) parts.push(`${s.keyword_absent ? 'without' : 'with'} "${s.keyword}"`);
        if (s.follow_redirects) parts.push('follows redirects');
        return parts.join(' · ');
    },

    button(node, service) {
        return `<button class="btn btn-small btn-secondary" data-svcset-node="${this.esc(node)}" data-svcset-svc="${this.esc(service)}"
            title="How often to check this service and what counts as answering">Check settings</button>`;
    },

    bind(table, defaults, onDone) {
        this.defaults = defaults || this.defaults;
        if (!table || table.dataset.svcsetBound) return;
        table.dataset.svcsetBound = '1';
        table.addEventListener('click', (e) => {
            const b = e.target.closest('[data-svcset-node]');
            if (b && table.contains(b)) {
                e.preventDefault();
                this.open(b, onDone);
            }
        });
    },

    async open(btn, onDone) {
        const node = btn.dataset.svcsetNode, service = btn.dataset.svcsetSvc;
        if (MuteControls.admin === null) await MuteControls.loadAuth();
        if (!MuteControls.allowed(node, 'settings')) {
            if (typeof Auth === 'undefined' || !await Auth.prompt('Log in as the node owner (your callsign) or an admin')) return;
            await MuteControls.loadAuth();
        }
        const tr = btn.closest('tr');
        const old = tr.nextElementSibling;
        if (old && old.classList.contains('svcset-row')) { old.remove(); return; }
        let d;
        try {
            d = await (await fetch(`/api/services/settings?node=${encodeURIComponent(node)}&service=${encodeURIComponent(service)}`)).json();
        } catch (e) { return; }
        const st = d.stored || {}, def = d.defaults || {};
        const http = /^https?:/i.test(tr.dataset.link || '');
        const v = (k) => st[k] == null ? '' : this.esc(st[k]);
        const row = document.createElement('tr');
        row.className = 'svcset-row';
        row.innerHTML = `<td colspan="${tr.children.length}"><form class="svcset-form">
            <strong>${this.esc(service)}</strong> <small>Empty = the default.</small>
            <div class="svcset-grid">
                <label>Check every (min)<input class="form-input" name="interval_minutes" type="number" min="1" max="1440" value="${v('interval_minutes')}" placeholder="${def.interval_minutes}"></label>
                <label>While failing, every (min)<input class="form-input" name="retry_minutes" type="number" min="1" max="1440" value="${v('retry_minutes')}" placeholder="${def.retry_minutes}"></label>
                <label>Alarm after (failures in a row)<input class="form-input" name="fails" type="number" min="1" max="10" value="${v('fails')}" placeholder="${def.fails}"></label>
            </div>
            ${http ? `<div class="svcset-grid">
                <label>Expected HTTP status<input class="form-input" name="expect_status" value="${v('expect_status')}" placeholder="below 400, 401, 403" title="e.g. 200, 200,301, 2xx or 200-299"></label>
                <label>Keyword (case ignored)<input class="form-input" name="keyword" maxlength="200" value="${v('keyword')}" placeholder="none"></label>
                <label>The keyword<select class="form-input" name="keyword_absent">
                    <option value="">must be on the page</option>
                    <option value="1"${st.keyword_absent ? ' selected' : ''}>must not be on the page</option></select></label>
                <label class="checkbox-label"><input type="checkbox" name="follow_redirects"${st.follow_redirects ? ' checked' : ''}> Follow redirects</label>
            </div>` : '<p class="form-hint">Not a web page: the check is a TCP connect, so there is no status or keyword to set.</p>'}
            <div class="svcset-buttons">
                <button type="submit" class="btn btn-small btn-primary">Save</button>
                ${http ? '<button type="button" class="btn btn-small btn-secondary" data-svcset-test>Test now</button>' : ''}
                <button type="button" class="btn btn-small btn-secondary" data-svcset-reset>Use defaults</button>
                <button type="button" class="btn btn-small btn-secondary" data-svcset-cancel>Cancel</button>
                <span class="svcset-msg" aria-live="polite"></span>
            </div></form></td>`;
        tr.after(row);
        const form = row.querySelector('form');
        const msg = row.querySelector('.svcset-msg');
        const values = () => {
            const f = new FormData(form);
            return {
                node, service,
                interval_minutes: f.get('interval_minutes') || null, retry_minutes: f.get('retry_minutes') || null,
                fails: f.get('fails') || null, expect_status: f.get('expect_status') || '',
                keyword: f.get('keyword') || '', keyword_absent: !!f.get('keyword_absent'),
                follow_redirects: !!f.get('follow_redirects')
            };
        };
        const say = (text, bad) => { msg.textContent = text; msg.className = `svcset-msg ${bad ? 'sc-down' : 'sc-up'}`; };
        const save = async (body) => {
            const r = await fetch('/api/services/settings', {
                method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
            });
            const j = await r.json().catch(() => ({}));
            if (!r.ok) return say(j.error || `Failed (${r.status})`, true);
            row.remove();
            if (onDone) await onDone();
        };
        form.addEventListener('submit', (e) => { e.preventDefault(); save(values()); });
        row.querySelector('[data-svcset-cancel]').addEventListener('click', () => row.remove());
        row.querySelector('[data-svcset-reset]').addEventListener('click', () => save({ node, service }));
        const test = row.querySelector('[data-svcset-test]');
        if (test) test.addEventListener('click', async () => {
            say('Testing…');
            const r = await fetch('/api/services/settings/test', {
                method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(values())
            });
            const j = await r.json().catch(() => ({}));
            if (!r.ok) return say(j.error || `Failed (${r.status})`, true);
            say(j.ok ? `Answers${j.ms != null ? ` (${j.ms} ms)` : ''}: these settings would count it up` : `Would count as down: ${j.error}`, !j.ok);
        });
    }
};
