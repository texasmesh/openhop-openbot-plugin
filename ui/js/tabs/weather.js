'use strict';
/* The name a zone goes on air with: "Lemhi, ID", so listeners know where it is.
 * A plain suffix test: no pattern is built from NWS data. */
/* "Extreme/Severe " when only some severities are ticked, "" for all four;
 * "selected " when the event allowlist decides instead. */
const sevWords = () => {
  const al = cfg.weather.alerts || {};
  if ((al.events || []).length) return 'selected ';
  const order = ['Extreme', 'Severe', 'Moderate', 'Minor'];
  const on = order.filter((x) => (al.severities || []).includes(x));
  return on.length && on.length < 4 ? on.join('/') + ' ' : '';
};
const withState = (name, state) => {
  const n = String(name || '').trim(), st = String(state || '').trim();
  return st && !n.replace(/\s+/g, ' ').toLowerCase().endsWith(', ' + st.toLowerCase()) ? n + ', ' + st : n;
};
// ---------------------------------------------------------------- tab: weather
function tabWeather() {
  const w = cfg.weather;
  const al = alertsCard();
  return { refresh: al.refresh, el: h('div', {},
    card('Weather (!wx)', { desc: 'Users ask for a place: !wx 76131, !wx Karlsruhe, !wx 32.9,-97.3.',
      more: ['Where the data comes from', 'Places are looked up with OpenStreetMap Nominatim and forecasts come from Open-Meteo. Both are free, need no key, and work worldwide.'] },
      h('div', {},
        setting('Units', 'Auto picks by the place asked about.', sel(w, 'units', [['auto', 'Auto (by the place asked about)'], ['imperial', 'Imperial (F, mph)'], ['metric', 'Metric (C, km/h)']])),
        setting('Default country for bare postal codes', 'Empty = worldwide. Users can still type "76131 DE".', textIn(w, 'default_country', { mono: true, ph: 'us' })),
        setting('Contact (optional)', 'Added to the User-Agent sent to Nominatim and Open-Meteo, as their usage policies ask.', textIn(w, 'contact', { mono: true, ph: 'you@example.com' }))),
      explain('Why a default country', 'A bare 76131 is Fort Worth in the US and Karlsruhe in Germany. This picks which one; users can still type "76131 DE". Empty = worldwide.')),
    al.el) };
}

// ---------------------------------------------------------------- NOAA weather alerts
/* The NWS event names (services/nws_events.py; tests/test_alerts_config.py keeps
 * the two lists the same). Only these can be put in the allowlist. */
const NWS_EVENTS = [
  '911 Telephone Outage', 'Administrative Message', 'Air Quality Alert', 'Air Stagnation Advisory',
  'Ashfall Advisory', 'Ashfall Warning', 'Avalanche Advisory', 'Avalanche Warning', 'Avalanche Watch',
  'Beach Hazards Statement', 'Blizzard Warning', 'Blowing Dust Advisory', 'Blowing Dust Warning', 'Blue Alert',
  'Brisk Wind Advisory', 'Child Abduction Emergency', 'Civil Danger Warning', 'Civil Emergency Message',
  'Coastal Flood Advisory', 'Coastal Flood Statement', 'Coastal Flood Warning', 'Coastal Flood Watch',
  'Cold Weather Advisory', 'Dense Fog Advisory', 'Dense Smoke Advisory', 'Dust Advisory', 'Dust Storm Warning',
  'Earthquake Warning', 'Evacuation Immediate', 'Extreme Cold Warning', 'Extreme Cold Watch',
  'Extreme Fire Danger', 'Extreme Heat Warning', 'Extreme Heat Watch', 'Extreme Wind Warning', 'Fire Warning',
  'Fire Weather Watch', 'Flash Flood Statement', 'Flash Flood Warning', 'Flash Flood Watch', 'Flood Advisory',
  'Flood Statement', 'Flood Warning', 'Flood Watch', 'Freeze Warning', 'Freeze Watch', 'Freezing Fog Advisory',
  'Freezing Spray Advisory', 'Frost Advisory', 'Gale Warning', 'Gale Watch', 'Hazardous Materials Warning',
  'Hazardous Seas Warning', 'Hazardous Seas Watch', 'Hazardous Weather Outlook', 'Heat Advisory',
  'Heavy Freezing Spray Warning', 'Heavy Freezing Spray Watch', 'High Surf Advisory', 'High Surf Warning',
  'High Wind Warning', 'High Wind Watch', 'Hurricane Force Wind Warning', 'Hurricane Force Wind Watch',
  'Hurricane Warning', 'Hurricane Watch', 'Hydrologic Outlook', 'Ice Storm Warning',
  'Lake Effect Snow Warning', 'Lake Wind Advisory', 'Lakeshore Flood Advisory', 'Lakeshore Flood Statement',
  'Lakeshore Flood Warning', 'Lakeshore Flood Watch', 'Law Enforcement Warning', 'Local Area Emergency',
  'Low Water Advisory', 'Marine Weather Statement', 'Nuclear Power Plant Warning',
  'Radiological Hazard Warning', 'Red Flag Warning', 'Rip Current Statement', 'Severe Thunderstorm Warning',
  'Severe Thunderstorm Watch', 'Severe Weather Statement', 'Shelter In Place Warning', 'Short Term Forecast',
  'Small Craft Advisory', 'Snow Squall Warning', 'Special Marine Warning', 'Special Weather Statement',
  'Storm Surge Warning', 'Storm Surge Watch', 'Storm Warning', 'Storm Watch', 'Test', 'Tornado Warning',
  'Tornado Watch', 'Tropical Cyclone Local Statement', 'Tropical Storm Warning', 'Tropical Storm Watch',
  'Tsunami Advisory', 'Tsunami Warning', 'Tsunami Watch', 'Typhoon Warning', 'Typhoon Watch',
  'Volcano Warning', 'Wind Advisory', 'Winter Storm Warning', 'Winter Storm Watch', 'Winter Weather Advisory'];
const ALERT_SEVERITIES = [
  ['Extreme', 'Extreme', 'An extraordinary threat to life or property, such as a tornado emergency or extreme wind warning.'],
  ['Severe', 'Severe', 'A significant threat: most warnings, such as tornado, severe thunderstorm, flash flood and winter storm warnings.'],
  ['Moderate', 'Moderate', 'A possible threat: many watches and advisories, such as a winter weather advisory. Many more messages.'],
  ['Minor', 'Minor', 'Little or no threat: statements and minor advisories. Many more messages.']];
const ALERT_STATE = { sent: ['Sent', 'ok'], heard: ['Heard', 'info'], pending: ['Waiting to send', 'warn'], skipped: ['Not sent', 'bad'], seen: ['Not announced', ''] };
const ALERT_REASON = { cap: 'hourly limit reached', airtime: 'no airtime to spare', off: 'alerts were off', stale: 'already old when first seen',
  baseline: 'already active when turned on', suppressed: 'another bot announced it', quiet: 'the mesh was busy' };

function alertsCard() {
  cfg.weather.alerts = deepMerge(DEFAULTS.weather.alerts, cfg.weather.alerts || {});
  const a = cfg.weather.alerts;
  const live = () => (typeof rt !== 'undefined' && rt && rt.alerts) || null;
  const when = (ts) => ts ? new Date(ts * 1000).toLocaleString([], { weekday: 'short', hour: 'numeric', minute: '2-digit' }) : '';
  const kindText = (k) => (k === 'county' ? 'county' : k === 'forecast' ? 'forecast zone' : '');

  // ---- channel and region
  const isProt = (n) => (cfg.scope.protected_channels || []).some((p) => chanNorm(p) === chanNorm(n));
  const chanOpts = () => {
    const names = [...channelNames(), ...((rt && rt.channels) || []).filter((c) => c.idx !== 0).map((c) => c.name), ...(cfg.join || [])];
    const seen = new Set(), out = [['', 'Choose a channel…']];
    names.forEach((n) => { const k = chanNorm(n); if (n && k && !seen.has(k) && !isProt(n)) { seen.add(k); out.push([n, n]); } });
    if (a.channel && !seen.has(chanNorm(a.channel))) out.push([a.channel, a.channel + (isProt(a.channel) ? ' (protected, pick another)' : '')]);
    return out;
  };
  const regOpts = () => {
    const out = [['', 'The companion\'s default']];
    regionNames().filter((r) => r.startsWith('#')).forEach((r) => out.push([r, r]));
    if (a.region && !out.some((o) => o[0] === a.region)) out.push([a.region, a.region]);
    return out;
  };

  // ---- areas
  const listBox = h('div', { class: 'zone-list-box' });
  const addMsg = h('p', { class: 'hint', role: 'status' });
  const jobMsg = h('p', { class: 'hint', role: 'status' });
  const findBtn = h('button', { type: 'button', text: 'Find areas in my mesh' });
  let listSig = '';
  const rows = () => {
    const out = [], by = new Map();
    a.zones.forEach((z) => { const r = { code: z.code, name: z.name || z.code }; by.set(z.code, r); out.push(r); });
    ((live() || {}).suggestions || []).forEach((s) => {
      if (!s || !s.code) return;
      const r = by.get(s.code);
      if (r) Object.assign(r, { state: s.state, kind: s.kind, nodes: s.nodes, own: s.own });
      else { const n = { code: s.code, name: s.name || s.code, state: s.state, kind: s.kind, nodes: s.nodes, own: s.own }; by.set(s.code, n); out.push(n); }
    });
    return out;
  };
  const drawList = () => {
    const rs = rows();
    const sig = JSON.stringify([rs, a.zones.map((z) => z.code)]);
    if (sig === listSig) return;
    listSig = sig;
    if (!rs.length) { listBox.replaceChildren(h('p', { class: 'hint', text: 'No areas yet. Press "Find areas in my mesh", or add one by its code below.' })); return; }
    const ul = h('ul', { class: 'zone-list' });
    rs.forEach((r) => {
      const on = a.zones.some((z) => z.code === r.code);
      const box = h('input', { type: 'checkbox', checked: on });
      box.addEventListener('change', () => {
        if (box.checked) {
          if (a.zones.length >= 30) { box.checked = false; toast('At most 30 areas. Untick one first.', true); return; }
          a.zones.push({ code: r.code, name: withState(r.name, r.state) });
        } else a.zones = a.zones.filter((z) => z.code !== r.code);
        listSig = ''; changed(); drawList();
      });
      const meta = [kindText(r.kind), r.own ? 'this bot' : '', r.nodes ? plural(r.nodes, 'node') : ''].filter(Boolean).join(', ');
      ul.append(h('li', {}, h('label', { class: 'chk zone-row' }, box,
        h('span', {}, h('b', { text: r.name }), ' ', h('code', { text: r.code }), meta ? h('small', { class: 'hint', text: meta }) : null))));
    });
    listBox.replaceChildren(ul);
  };
  const paintJob = () => {
    const j = (live() || {}).suggest_job || {};
    const running = j.state === 'running';
    findBtn.disabled = running || findBtn.closest('fieldset[disabled]') != null;
    findBtn.setAttribute('aria-busy', running ? 'true' : 'false');
    jobMsg.className = 'hint' + (j.state === 'error' ? ' warn-text' : '');
    jobMsg.textContent = running ? 'Looking up places… ' + (j.done || 0) + ' of ' + (j.total || '?')
      : j.state === 'error' ? 'The lookup failed: ' + (j.error || 'unknown error') + '. Try again in a minute.'
      : j.state === 'done' ? 'Done. Tick the areas you want.' : '';
    return running;
  };
  let polling = false;
  const poll = async () => {
    if (polling) return;
    polling = true;
    try {
      while (paintJob() && findBtn.isConnected) { await new Promise((r) => setTimeout(r, 2000)); await fetchRuntime(); drawList(); }
    } finally { polling = false; paintJob(); drawList(); }
  };
  findBtn.addEventListener('click', async () => {
    jobMsg.className = 'hint'; jobMsg.textContent = 'Starting…';
    const r = await busyWhile(findBtn, runAction('alert_zones', {}));
    const res = r && r.result;
    if (!res) { jobMsg.textContent = r ? 'The bot did not answer. Is it running?' : ''; return; }
    if (!res.ok) { jobMsg.className = 'hint warn-text'; jobMsg.textContent = 'Could not start: ' + (res.error || 'unknown error'); return; }
    await fetchRuntime(); drawList(); poll();
  });
  const code = h('input', { type: 'text', class: 'mono', maxlength: 6, autocomplete: 'off', spellcheck: 'false', placeholder: 'TXC491', 'aria-label': 'Area code' });
  const addBtn = h('button', { type: 'button', text: 'Add' });
  const addCode = async () => {
    const c = code.value.trim().toUpperCase();
    addMsg.className = 'hint';
    if (!/^[A-Z]{2}[CZ][0-9]{3}$/.test(c)) { addMsg.className = 'hint warn-text'; addMsg.textContent = 'A code is two letters, C or Z, then three digits, such as TXC491 or TXZ192.'; return; }
    if (a.zones.some((z) => z.code === c)) { addMsg.textContent = c + ' is already in the list.'; return; }
    if (a.zones.length >= 30) { addMsg.className = 'hint warn-text'; addMsg.textContent = 'At most 30 areas. Untick one first.'; return; }
    addMsg.textContent = 'Looking up ' + c + '…';
    const r = await busyWhile(addBtn, runAction('alert_zone', { code: c }, { timeout: 30000 }));
    const res = r && r.result;
    if (!res) { addMsg.className = 'hint warn-text'; addMsg.textContent = 'The bot did not answer. Is it running?'; return; }
    if (!res.ok || !res.zone) { addMsg.className = 'hint warn-text'; addMsg.textContent = 'Could not add ' + c + ': ' + (res.error || 'not found') + '.'; return; }
    a.zones.push({ code: res.zone.code, name: withState(res.zone.name || res.zone.code, res.zone.state) });
    code.value = ''; addMsg.textContent = 'Added ' + (res.zone.name || res.zone.code) + '.';
    listSig = ''; changed(); drawList();
  };
  addBtn.addEventListener('click', addCode);
  code.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); addCode(); } });

  // ---- severities
  const sevBoxes = ALERT_SEVERITIES.map(([v, l, d]) => {
    const box = h('input', { type: 'checkbox', checked: a.severities.includes(v) });
    box.addEventListener('change', () => {
      const next = ALERT_SEVERITIES.map((x) => x[0]).filter((x) => (x === v ? box.checked : a.severities.includes(x)));
      if (!next.length) { box.checked = true; toast('Keep at least one kind of alert ticked.', true); return; }
      a.severities = next; changed();
    });
    return h('label', { class: 'chk sev-row' }, box, h('span', {}, h('b', { text: l }), h('small', { class: 'hint', text: d })));
  });
  const sevFs = h('fieldset', { class: 'sev-boxes' }, ...sevBoxes);
  const sevNote = h('p', { class: 'hint', role: 'status' });

  // ---- event allowlist: empty = the severities decide
  const evFilter = h('input', { type: 'search', class: 'ev-filter', autocomplete: 'off', spellcheck: 'false', placeholder: 'Filter, such as freeze or watch', 'aria-label': 'Filter event names' });
  const evCount = h('span', { class: 'hint', role: 'status' });
  const evClear = h('button', { type: 'button', text: 'Clear all' });
  const evChosen = h('p', { class: 'hint ev-chosen' });
  const evBoxes = NWS_EVENTS.map((name) => {
    const box = h('input', { type: 'checkbox', checked: a.events.includes(name) });
    box.addEventListener('change', () => {
      a.events = NWS_EVENTS.filter((x) => (x === name ? box.checked : a.events.includes(x)));
      changed(); paintEvents();
    });
    return { name, box, li: h('li', {}, h('label', { class: 'chk' }, box, h('span', { text: name }))) };
  });
  const evList = h('ul', { class: 'zone-list ev-list' }, evBoxes.map((x) => x.li));
  const paintEvents = () => {
    const n = a.events.length;
    evCount.textContent = n ? n + ' chosen' : 'None chosen';
    evClear.disabled = !n;
    evChosen.textContent = n ? 'Chosen: ' + [...a.events].sort().join(', ') + '.' : '';
    evChosen.hidden = !n;
    sevFs.disabled = n > 0;
    sevNote.textContent = n ? 'Not used while events are chosen below: only those events are announced, whatever their severity.' : '';
    sevNote.hidden = !n;
  };
  evFilter.addEventListener('input', () => {
    const q = evFilter.value.trim().toLowerCase();
    evBoxes.forEach((x) => { x.li.hidden = !!q && !x.name.toLowerCase().includes(q); });
  });
  evClear.addEventListener('click', () => {
    a.events = []; evBoxes.forEach((x) => { x.box.checked = false; });
    changed(); paintEvents();
  });

  // ---- status
  const statusBox = h('div', { class: 'stack tight', 'aria-live': 'polite' });
  const checkOut = h('p', { class: 'hint', role: 'status' });
  const checkBtn = h('button', { type: 'button', text: 'Check now' });
  const stateText = (c) => {
    const [label] = ALERT_STATE[c.state] || [c.state];
    if (c.state === 'heard') return 'Not sent: heard from ' + (c.heard_from || 'another bot');
    if (c.state === 'sent') return 'Sent';
    if (c.state === 'pending') return 'Waiting to send';
    const why = ALERT_REASON[c.reason] || c.reason;
    return label + (why ? ' (' + why + ')' : '');
  };
  const paintStatus = () => {
    const r = live();
    if (!r) { statusBox.replaceChildren(h('p', { class: 'hint', text: 'The bot has not reported on alerts yet. Save, and make sure the bot is running the latest version.' })); return; }
    const kids = [];
    if (!r.configured && !r.enabled) kids.push(h('p', { class: 'hint', text: 'Off. Nothing is checked or sent.' }));
    else kids.push(h('p', { text: r.checked_at ? 'Last checked ' + ago(r.checked_at) + (r.ok_at && r.ok_at !== r.checked_at ? ', last answer from weather.gov ' + ago(r.ok_at) : '') + '.' : 'Not checked yet.' }));
    if (r.sent_last_hour != null && r.enabled) kids.push(h('p', { class: 'hint', text: r.sent_last_hour + ' of at most ' + (r.max_per_hour || a.max_per_hour) + ' sent in the last hour.' }));
    if (r.error) kids.push(h('p', { class: 'banner bad', role: 'alert', text: 'The last check failed: ' + r.error }));
    if (Math.abs(Number(r.clock_skew_s) || 0) > 300) kids.push(h('p', { class: 'banner warn', text: 'The bot\'s clock is about ' + Math.round(Math.abs(r.clock_skew_s) / 60) + ' minutes ' + (r.clock_skew_s > 0 ? 'ahead of' : 'behind') + ' weather.gov. Alert times can be wrong or alerts skipped until it is fixed.' }));
    const act = r.active || [];
    if (act.length) {
      kids.push(h('ul', { class: 'alert-list' }, act.map((c) => h('li', {},
        h('b', { text: c.event }), ' ', c.area ? h('span', { text: 'for ' + c.area }) : null, c.expires ? h('span', { text: ', until ' + when(c.expires) }) : null,
        h('span', { class: 'pill ' + ((ALERT_STATE[c.state] || [])[1] || ''), text: stateText(c) })))));
    } else if (r.enabled) kids.push(h('p', { class: 'hint', text: 'No ' + sevWords() + 'alerts active in your areas.' }));
    statusBox.replaceChildren(...kids);
  };
  let cool = null;
  checkBtn.addEventListener('click', async () => {
    checkOut.className = 'hint'; checkOut.textContent = 'Checking weather.gov…';
    const r = await busyWhile(checkBtn, runAction('alerts_check', {}, { timeout: 30000 }));
    const res = r && r.result;
    if (!res) { checkOut.className = 'hint warn-text'; checkOut.textContent = r ? 'The bot did not answer. Is it running?' : ''; return; }
    if (!res.ok) { checkOut.className = 'hint warn-text'; checkOut.textContent = 'Could not check: ' + (res.error || 'unknown error'); return; }
    const n = (res.active || []).length, m = (res.would_announce || []).length;
    checkOut.textContent = n ? plural(n, 'alert') + ' active in your areas; ' + (m ? m + ' would be announced now (' + res.would_announce.join(', ') + ').' : 'none would be announced now.') : 'No ' + sevWords() + 'alerts active in your areas.';
    checkBtn.disabled = true; clearTimeout(cool); cool = setTimeout(() => { checkBtn.disabled = false; }, 30000);
    fetchRuntime().then(() => { paintStatus(); });
  });

  // ---- layout
  const fs = h('fieldset', { class: 'alerts-fs', disabled: !a.enabled },
    h('p', { class: 'hint off-hint', text: 'Turn on "Announce weather alerts" to change these.', hidden: !!a.enabled }),
    setting('Channel', 'One short message per alert, sent once. Never on Public.', sel(a, 'channel', chanOpts())),
    setting('Mesh region for the message', null, sel(a, 'region', regOpts())),
    h('div', { class: 'setting stack tight', role: 'group', 'aria-labelledby': 'al-areas' },
      h('div', { class: 'txt' }, h('b', { id: 'al-areas', text: 'Areas' }), h('span', { text: 'Counties and forecast zones to watch. Tick the ones to announce.' })),
      listBox,
      h('p', { class: 'hint', text: 'Sends rounded positions (about 11 km): this bot\'s, if ticked below, and up to 25 places where nodes have advertised a position, to the National Weather Service (weather.gov) to look up their county and forecast zone.' }),
      h('div', { class: 'row' }, findBtn), jobMsg,
      check('Include this bot\'s own position', a, 'include_own_position'),
      h('div', { class: 'row' }, h('label', { class: 'field inline-field' }, h('span', { class: 'lbl', text: 'Add by code' }), code), addBtn,
        h('a', { href: 'https://www.weather.gov/pimar/FIPSCodes', target: '_blank', rel: 'noopener', text: 'county codes' }),
        h('a', { href: 'https://www.weather.gov/pimar/PubZone', target: '_blank', rel: 'noopener', text: 'forecast zone codes' })), addMsg),
    h('fieldset', { class: 'setting sev-fs' }, h('legend', { text: 'Which alerts' }), sevNote, sevFs),
    h('div', { class: 'setting stack tight', role: 'group', 'aria-labelledby': 'al-events' },
      h('div', { class: 'txt' }, h('b', { id: 'al-events', text: 'Only these events (optional)' }),
        h('span', { text: 'Leave empty and the severities above decide. Choose events and only those are announced, whatever their severity, so also tick the warnings you still want, such as Tornado Warning.' })),
      h('div', { class: 'row' }, evFilter, evClear, evCount),
      evList, evChosen),
    setting('At most, per hour', 'The last one each hour is kept for Severe and Extreme alerts, so at 1 per hour Moderate and Minor alerts (such as a Freeze Warning) are never sent, even when chosen by event.', unitIn(a, 'max_per_hour', 'alerts', { min: 1, max: 12, step: 1, aria: 'At most alerts per hour' })));
  const onoff = () => { fs.disabled = !a.enabled; fs.querySelector('.off-hint').hidden = !!a.enabled; paintJob(); };
  const el = card('NOAA weather alerts (US only)', { desc: 'The bot can announce National Weather Service alerts for the areas you pick, on one mesh channel.',
    more: ['How alerts work', 'Every few minutes the bot asks weather.gov which alerts are active in your areas. Each new one is sent once as a short line like "WX: Flood Warning, Williamson, TX, until Tue 9:30 AM [A1B2]". If another OpenBot on the mesh sends the same alert first, this one stays quiet. Alerts already active when you turn this on are not announced.'] },
    h('p', { class: 'banner warn', role: 'note', text: 'Best effort only, not an official warning system. Alerts can be delayed, capped, or not sent on a busy mesh. Use NOAA Weather Radio or Wireless Emergency Alerts to stay safe.' }),
    setting('Announce weather alerts', 'Off by default. Nothing is sent to weather.gov until you turn this on or press Find areas.', switchIn('', a, 'enabled', { aria: 'Announce weather alerts', onchange: onoff }), { auto: true }),
    fs,
    h('h3', { text: 'Status' }), statusBox,
    h('div', { class: 'row' }, checkBtn), checkOut);
  drawList(); paintStatus(); paintJob(); paintEvents();
  if ((live() || {}).suggest_job && live().suggest_job.state === 'running') poll();
  return { el, refresh: () => { drawList(); paintStatus(); if (paintJob()) poll(); } };
}
