/*
 * Official network time in the browser (official_time.py).
 *
 * The server stores and sends times as wall-clock text in the official zone
 * (UTC since 2026-12-20) with no zone, and the pages read them with
 * `new Date('2026-12-20 13:05')`, i.e. as the browser's own local time, and
 * compare them with `Date.now()`. So that a browser in another zone (Central)
 * shows and compares them right, this script, loaded first on every page,
 * shifts the page's clock into the official zone: `Date.now()`, `new Date()`
 * and times with an explicit zone ("...Z", "+00:00", "GMT") give a Date whose
 * local fields (getHours, toLocaleString, Chart.js axes) are official wall
 * time. Zone-less text and numbers pass through unchanged. Nothing is done
 * when the browser already runs on the official zone.
 *
 * <script src=".../official-time.js" data-zone="UTC" data-name="UTC"></script>
 */
(function () {
    const tag = document.currentScript;
    const zone = (tag && tag.dataset.zone) || 'UTC';
    const name = (tag && tag.dataset.name) || zone;
    const Real = window.Date;
    window.OfficialTime = { zone, name, shifted: false, RealDate: Real };
    let fmt;
    try {
        fmt = new Intl.DateTimeFormat('en-US', {
            timeZone: zone, hourCycle: 'h23', year: 'numeric', month: '2-digit', day: '2-digit',
            hour: '2-digit', minute: '2-digit', second: '2-digit',
        });
    } catch (e) {
        return;     // unknown zone: leave the browser's clock alone
    }
    // Official wall time minus the instant (ms), at instant `ms`.
    function officialOffset(ms) {
        const p = {};
        fmt.formatToParts(new Real(ms)).forEach(x => { p[x.type] = x.value; });
        const wall = Real.UTC(+p.year, +p.month - 1, +p.day, +p.hour % 24, +p.minute, +p.second);
        return wall - Math.floor(ms / 1000) * 1000;
    }
    // Shift so that browser-local fields show official wall time.
    function shift(ms) {
        return officialOffset(ms) + new Real(ms).getTimezoneOffset() * 60000;
    }
    const nowMs = Real.now();
    const probe = [nowMs, nowMs + 183 * 86400e3];   // both halves of the year (DST)
    if (probe.every(ms => shift(ms) === 0)) return;
    const toOfficial = ms => (Number.isFinite(ms) ? ms + shift(ms) : ms);
    const ZONED = /(?:Z|[+-]\d\d:?\d\d|\bGMT|\bUTC)\s*$/i;
    const zoned = v => typeof v === 'string' && ZONED.test(v.trim());

    class OfficialDate extends Real {
        constructor(...args) {
            if (args.length === 0) super(toOfficial(Real.now()));
            else if (args.length === 1 && zoned(args[0])) super(toOfficial(Real.parse(args[0])));
            else super(...args);
        }
        static now() { return toOfficial(Real.now()); }
        static parse(s) { const v = Real.parse(s); return zoned(s) ? toOfficial(v) : v; }
    }
    OfficialDate.UTC = Real.UTC;
    window.Date = OfficialDate;
    window.OfficialTime.shifted = true;
})();
