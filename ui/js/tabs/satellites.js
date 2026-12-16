'use strict';
// ---------------------------------------------------------------- tab: satellites
/* !sat: pass settings, the operator's short names, a dry run, and the orbit data
 * the bot has cached. Short names are stored the way the bot looks them up:
 * lowercase, without spaces, dashes or underscores. */
const satNorm = (s) => String(s || '').toLowerCase().replace(/[\s_-]+/g, '');
const SAT_CMD = { id: 'sat', enabled: true, trigger: '!sat', description: 'Satellite passes: !sat iss, !sat so-50 76131', reply: '{satpass}', channels: [], regions: [], dm: null, cooldown_s: 60 };
const SAT_STATUS = { fresh: ['Fresh', 'ok'], stale: ['Stale', 'warn'], none: ['No such object', ''] };
const hasSatCmd = () => cfg.commands.some((m) => (m.enabled !== false || m.dm === true) && /\{(satpass|sat)\b/.test(m.reply || ''));

function tabSatellites() {
  cfg.satellites = deepMerge(DEFAULTS.satellites, cfg.satellites || {});
  const s = cfg.satellites;
  const live = () => (typeof rt !== 'undefined' && rt && rt.satellites) || null;

  // ---- the command
  const cmdNote = h('span', { class: 'hint' });
  const addCmd = h('button', { type: 'button', class: 'sm', text: 'Add the !sat command', onclick: () => {
    const clash = cfg.commands.find((m) => m.id === 'sat' || String(m.trigger || '').trim().toLowerCase() === '!sat');
    if (clash) {
      // someone else's !sat: leave it exactly as it is
      if (!/\{(satpass|sat)\b/.test(clash.reply || '')) { toast('A command with ID "sat" or trigger !sat already exists. On the Commands page, set its reply to {satpass}.', true); return; }
      clash.enabled = true;
    } else cfg.commands.push(clone(SAT_CMD));
    changed(); showCmd(); toast('!sat is on. Save to apply.');
  } });
  const showCmd = () => {
    const has = hasSatCmd();
    addCmd.hidden = has;
    cmdNote.textContent = has ? 'A command using {satpass} is on.' : '!sat is off. Turn it on here or on the Commands page.';
  };
  showCmd();

  // ---- short names
  const rows = Object.entries(s.aliases || {}).map(([name, n]) => ({ name, n }));
  const write = () => {
    const out = {};
    rows.forEach((r) => { const k = satNorm(r.name); if (k) out[k] = r.n; });
    s.aliases = out;
    changed();
  };
  const aliasBox = h('div');
  const drawAliases = () => {
    aliasBox.replaceChildren(rows.length ? h('div', { class: 'tablewrap' }, h('table', {},
      h('thead', {}, h('tr', {}, ['Short name', 'NORAD number', ''].map((t) => h('th', { text: t })))),
      h('tbody', {}, rows.map((r, i) => {
        const name = h('input', { type: 'text', class: 'mono', value: r.name, placeholder: 'mycube', 'aria-label': 'Short name', autocomplete: 'off', spellcheck: 'false' });
        name.addEventListener('input', () => { r.name = name.value; write(); });
        const num = h('input', { type: 'number', class: 'mono', value: r.n, min: 1, step: 1, placeholder: '25544', 'aria-label': 'NORAD number for ' + (r.name || 'this name') });
        num.addEventListener('input', () => { r.n = num.value === '' ? '' : Number(num.value); write(); });
        const del = h('button', { type: 'button', class: 'sm', text: 'Remove', 'aria-label': 'Remove ' + (r.name || 'this short name'), onclick: () => { rows.splice(i, 1); write(); drawAliases(); } });
        return h('tr', {}, h('td', {}, name), h('td', {}, num), h('td', {}, del));
      })))) : emptyState('No short names of your own', 'People can still use the built-in names below, or any NORAD number.'));
  };
  drawAliases();
  const addAlias = h('button', { type: 'button', class: 'sm', text: 'Add a short name', onclick: () => {
    if (rows.length >= 50) { toast('At most 50 short names.', true); return; }
    rows.push({ name: '', n: '' }); drawAliases();
    const ins = aliasBox.querySelectorAll('input[type=text]');
    if (ins.length) ins[ins.length - 1].focus();
  } });
  const builtinBox = h('p', { class: 'hint' });

  // ---- try it
  const tryIn = h('input', { type: 'text', class: 'mono', placeholder: 'iss  or  so-50 Karlsruhe', 'aria-label': 'What to ask, after !sat', maxlength: 80, autocomplete: 'off', spellcheck: 'false' });
  const tryOut = h('p', { class: 'hint', role: 'status' });
  const tryBtn = h('button', { type: 'button', text: 'Try it' });
  tryBtn.addEventListener('click', async () => {
    tryOut.className = 'hint'; tryOut.textContent = 'Asking the bot…';
    const r = await busyWhile(tryBtn, runAction('sat_test', { text: tryIn.value }, { timeout: 20000 }));
    const res = r && r.result;
    if (!res) { tryOut.className = 'hint warn-text'; tryOut.textContent = r ? 'The bot did not answer. Is it running?' : ''; return; }
    if (!res.ok) { tryOut.className = 'hint warn-text'; tryOut.textContent = 'Could not try it: ' + (res.error || 'unknown error'); return; }
    tryOut.className = 'hint';
    tryOut.replaceChildren(h('code', { text: res.reply }), h('span', { text: ' (' + res.bytes + ' bytes)' }));
  });
  tryIn.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); tryBtn.click(); } });

  // ---- cached orbit data
  const cacheBox = h('div');
  const age = (ts) => ts ? ago(ts) : '-';
  const refresh = () => {
    const l = live();
    const built = (l && l.builtin) || {};
    const byNum = {};
    Object.entries(built).forEach(([k, n]) => { (byNum[n] = byNum[n] || []).push(k); });
    paint(builtinBox, JSON.stringify(built), () => {
      builtinBox.textContent = Object.keys(built).length
        ? 'Built in: ' + Object.entries(byNum).map(([n, ks]) => ks.join(' / ') + ' (' + n + ')').join(', ') + '. Yours take priority.'
        : 'The built-in names show here once the bot is running.';
    });
    const rows2 = (l && l.cached) || [];
    paint(cacheBox, rtState + JSON.stringify(rows2), () => cacheBox.replaceChildren(rows2.length ? sortWrap(h('div', { class: 'tablewrap' }, h('table', {},
      h('thead', {}, h('tr', {}, [['Satellite'], ['NORAD', 'num', 'asc'], ['Elements from', 'date'], ['Fetched', 'date'], ['Status']].map(([t, ty, d]) => h('th', { text: t, 'data-sort': ty || null, 'data-sort-default': d || null })))),
      h('tbody', {}, rows2.map((c) => {
        const [txt, kind] = SAT_STATUS[c.status] || [c.status, ''];
        return h('tr', {}, h('td', { text: c.name }), h('td', { class: 'mono', 'data-v': c.number, text: String(c.number) }),
          h('td', { 'data-v': c.epoch || '', text: age(c.epoch) }), h('td', { 'data-v': c.fetched || '', text: age(c.fetched) }), h('td', {}, pill(txt, kind)));
      })))), 'sat-cache') : emptyState('Nothing cached yet', 'The bot fetches a satellite\'s orbit the first time someone asks about it.')));
  };
  refresh();

  return { refresh, el: h('div', {},
    card('Satellite passes (!sat)', { desc: 'People ask for a satellite and, optionally, a place: !sat iss, !sat so-50 Karlsruhe, !sat 25544 32.9,-97.3. Without a place the bot uses the sender\'s advertised position, then this node\'s.',
      more: ['Where the data comes from', 'Orbital elements come from CelesTrak (celestrak.org), free and without a key. The bot sends only the satellite\'s catalogue number, the first time someone asks about it and then at most once a day. Passes are worked out on the node, so nobody\'s position leaves it.',
        '"vis" marks a pass you can see by eye: the satellite is in sunlight while the sky where you are is dark. Every other pass is still a radio pass.'],
      actions: addCmd },
      cmdNote,
      h('div', {},
        setting('Lowest peak', 'Only passes that climb at least this high are listed. Low passes are hard to hear behind trees and buildings.', unitIn(s, 'min_elevation_deg', '°', { min: 0, max: 60, step: 1 })),
        setting('Look ahead', 'How far ahead to search for passes.', unitIn(s, 'hours', 'hours', { min: 6, max: 72, step: 1 })))),
    card('Short names', { desc: 'Names people can type instead of a NORAD number, for your club\'s satellite for example. Find a number on celestrak.org.', actions: addAlias },
      aliasBox, builtinBox),
    card('Try it', { desc: 'What the bot would answer, for this node\'s position or a place you add. Nothing is sent.' },
      h('div', { class: 'row' }, h('span', { class: 'mono', text: '!sat' }), tryIn, tryBtn), tryOut),
    card('Cached orbit data', { desc: 'Satellites people have asked about. Elements are refreshed after a day and not used once they are two weeks old.' },
      cacheBox)) };
}
