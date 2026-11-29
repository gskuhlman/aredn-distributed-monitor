/**
 * Quiet nodes (node tag `quiet`, node page checkbox, admins only): their
 * alarms and warnings stay off the Status page and the live displays.
 * Mesh Health, the ticker, On the Air and Node Uptime are filtered on the
 * server; this filters the lists the Status tiles and sections count.
 * Same rule as database.quiet_finding: a node or a link with a Quiet end.
 */
const Quiet = {
    set: new Set(),
    loadedAt: 0,

    async load(force) {
        if (!force && Date.now() - this.loadedAt < 60000) return this.set;
        try {
            const d = await (await fetch('/api/nodes/quiet')).json();
            this.set = new Set((d.nodes || []).map(n => String(n).toLowerCase()));
            this.loadedAt = Date.now();
        } catch (e) { /* keep the last list */ }
        return this.set;
    },

    has(name) {
        return !!name && this.set.has(String(name).toLowerCase());
    },

    /** True when an item about these nodes belongs to Quiet nodes only. */
    covers(...names) {
        const list = names.flat().filter(Boolean);
        if (!list.length || !this.set.size) return false;
        return list.length <= 2 ? list.some(n => this.has(n)) : list.every(n => this.has(n));
    },

    note(n) {
        return n ? ` · ${n} for Quiet node${n === 1 ? '' : 's'} hidden` : '';
    },
};
