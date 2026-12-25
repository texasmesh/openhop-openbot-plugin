'use strict';
// ---------------------------------------------------------------- tab: notifications
/* Every notification the bot can send, by group:
 * [id, label, when it is sent, how often when it is not on a timer, example values].
 * The ids, wording and shipped limits are in core.js (NOTICE_SHIPPED). */
const NOTICE_GROUPS = [
  ['Updates', [
    ['update_available', 'A new version is out', 'GitHub has a newer release than the one running. The bot checks every 6 hours while this or automatic updates is on.', 'Once per version.', { latest: '9.9.0', running: '9.8.0' }],
    ['update_nearby', 'A newer OpenBot is nearby', 'Another OpenBot heard on #openbot runs a newer version than this one.', 'Once per version.', { version: '9.9.0', name: 'hilltop-bot', running: '9.8.0' }],
    ['update_installed', 'An update was installed', 'An update went in, from this page or automatically, just before the bot restarts.', 'Once per update.', { version: '9.9.0', how: 'automatically' }],
    ['update_failed', 'An update failed', 'An update, started here or automatic, could not be installed.', '', { what: 'Automatic update', version: '9.9.0', error: 'checksum mismatch' }],
  ]],
  ['The bot', [
    ['started', 'The bot started', 'The bot reached the companion after starting or restarting. Handy to confirm an update took.', 'Once per start.', { version: '9.9.0', node: 'my-repeater' }],
  ]],
  ['Senders', [
    ['banned', 'An automatic ban began', 'A sender went over the limits and was banned for a while.', '', { sender: 'N0CALL', reason: 'too many requests' }],
    ['ignored', 'A banned sender was ignored', 'Someone on the ban list sent a command and got no answer.', '', { sender: 'N0CALL', channel: '#bot', reason: 'banned' }],
  ]],
  ['Channels', [
    ['channel_found', 'A new channel was found', 'Channel discovery confirmed a hashtag channel active nearby (see the Channels page).', 'Once per channel.', { channel: '#example', why: 'seen in chat' }],
  ]],
  ['Problems', [
    ['config_problems', 'New config problems', 'A save left new config problems. It says how many, never what they say, since a problem can quote your settings.', '', { count: 2, s: 's' }],
    ['corescope_failing', 'CoreScope is failing', 'The CoreScope region list failed 3 times in a row.', '', { count: 3, error: 'HTTP 503' }],
    ['tx_failing', 'Messages are failing to send', '3 messages failed to send within 10 minutes.', '', { count: 3, minutes: 10, error: 'companion not connected' }],
    ['airtime_cap', 'The airtime cap was reached', 'A reply was dropped because the hour\'s airtime budget is used up.', '', { detail: 'Hit the hourly airtime cap (36 s); replies are being dropped.' }],
  ]],
  ['Weather alerts', [
    ['alert_unsent', 'A severe alert was not sent', 'A Severe or Extreme weather alert could not be announced.', '', { event: 'Tornado Warning', area: 'Example County', reason: 'airtime' }],
    ['alerts_failing', 'Alert checks are failing', '3 checks of weather.gov failed in a row.', '', { count: 3 }],
    ['alerts_clock', 'The clock is off', 'This bot\'s clock is more than 5 minutes off weather.gov\'s, so alert times cannot be trusted.', '', { seconds: 400, direction: 'behind' }],
  ]],
];
const NOTICE_META = Object.fromEntries(NOTICE_GROUPS.flatMap(([, list]) => list.map((m) => [m[0], m])));
const WEBHOOK_FORMATS = [
  ['discord', 'Discord', 'For a Discord channel webhook (Channel settings, Integrations, Webhooks).'],
  ['slack', 'Slack', 'For a Slack incoming webhook URL.'],
  ['generic', 'Generic JSON', 'Posts {"text": "..."} as JSON. Works with Matrix hookshot and Mattermost.'],
];
const QUIET_CHOICES = [['hold', 'Hold until they end'], ['drop', 'Drop it'], ['send', 'Send anyway']];
const HOLD_UNITS = [[60, 'minutes'], [3600, 'hours'], [86400, 'days']];
const formatHint = (f) => (WEBHOOK_FORMATS.find(([k]) => k === f) || [0, 0, ''])[2];
/* scheme + host only: the path of a webhook URL is its secret. */
function maskUrl(u) {
  try { const p = new URL(String(u || '').trim()); return p.protocol + '//' + p.host + '/…'; } catch (e) { return '(not a web address)'; }
}
/* A span of time in words: 21600 -> "6 hours". */
function holdText(sec) {
  const u = [[86400, 'day'], [3600, 'hour'], [60, 'minute']].find(([n]) => sec >= n && sec % n === 0) || [60, 'minute'];
  return plural(Math.round(sec / u[0] * 10) / 10, u[1]);
}
/* The message a notification would send, as the bot builds it (engine/notify.py render). */
function noticePreview(k, text, values) {
  const fill = (tmpl) => tmpl.replace(/\{(\w+)\}/g, (m, f) => (f in values ? String(values[f]) : '')).split(/\s+/).filter(Boolean).join(' ').replace(/@\[/g, '@(');
  const own = String(text || '').trim();
  if (own && !noticeTextError(k, own)) { const out = fill(own); if (out && !out.startsWith('!')) return out; }
  return fill(NOTICE_SHIPPED[k][2]);
}
function tabNotify() {
  const n = cfg.notify;
  const contacts = () => (rt && Array.isArray(rt.contacts) ? rt.contacts : []);
  const contactFor = (pk) => contacts().find((c) => String(c.pubkey).toLowerCase() === String(pk).toLowerCase());
  const hooks = () => (rt && rt.notify && Array.isArray(rt.notify.webhooks) ? rt.notify.webhooks : null);
  const openChannels = () => channelNames().filter((c) => !cfg.scope.protected_channels.map(chanNorm).includes(chanNorm(c)));
  const destName = (t) => (t.kind === 'dm' ? (t.name || 'an admin') + ' (DM)' : t.kind === 'webhook' ? (t.name || 'a webhook') + ' (webhook)' : t.channel || 'a channel');
  const destsFor = (s) => (s.to.length ? n.targets.filter((t) => s.to.includes(t.id)) : n.targets.filter((t) => t.default));
  const onNotices = () => Object.keys(NOTICE_SHIPPED).filter((k) => n.notices[k].enabled);
  const newId = () => { const used = new Set([...n.targets.map((t) => t.id), ...Object.values(n.notices).flatMap((s) => s.to)]); let k = 1; while (used.has('t' + k)) k++; return 't' + k; };

  const summary = h('p', { class: 'summary-line' });
  const state = h('div', { class: 'row ntf-state' });
  const updLine = h('p', { class: 'hint update-line' });
  const destList = h('div', { class: 'stack tight' });
  const picker = h('div', { class: 'row picker', hidden: true });
  const noticeBox = h('div', { class: 'stack' });
  const statusUpdaters = [];
  const rowUpdaters = [];
  const openRows = new Set();
  // "Only the ones I pick" is remembered in NOTIFY_OWN (core.js), not worked out
  // from the list: unticking the last one must not flip the row back to the
  // default destinations, which may be a channel it was kept off. Saving is
  // refused while one that is on has nothing picked.
  const ownMode = NOTIFY_OWN;
  Object.keys(NOTICE_SHIPPED).forEach((k) => { if (n.notices[k].to.length) ownMode.add(k); });

  // ------------------------------------------------------------ summary --
  const describe = () => {
    const on = onNotices();
    if (!n.targets.length && !on.length) return 'Off. Add somewhere to send notifications, then switch on the ones you want.';
    if (!n.targets.length) return 'Off until you add somewhere to send them.';
    if (!on.length) return 'Off until you switch on at least one notification below.';
    const nowhere = on.filter((k) => !destsFor(n.notices[k]).length);
    const reach = new Set(on.flatMap((k) => destsFor(n.notices[k]).map(destName)));
    if (!reach.size) return 'Nothing is sent: none of the notifications that are on has a destination. Tick Default on one, or pick destinations for each.';
    const mesh = n.targets.some(isMeshTarget);
    return plural(on.length, 'notification') + ' on, going to ' + listText([...reach]) + '.'
      + (mesh ? ' At most ' + plural(n.max_per_hour, 'message') + ' on the air an hour.' : '')
      + (nowhere.length ? ' ' + plural(nowhere.length, 'of them has', 'of them have') + ' nowhere to go.' : '');
  };
  const paintState = () => {
    const r = rt && rt.notify;
    const q = n.quiet_hours;
    state.replaceChildren(...[
      q.enabled ? pill(r && r.quiet ? 'Quiet hours now' : 'Quiet hours ' + q.start + ' to ' + q.end, r && r.quiet ? 'warn' : '') : null,
      r && r.held ? h('span', { class: 'pill info', title: 'Held for quiet hours; sent when they end.', text: plural(r.held, 'notification') + ' held' }) : null,
      r && r.dropped ? h('span', { class: 'pill warn', title: 'Held back by an hourly limit since the bot started.', text: r.dropped + ' dropped' }) : null,
    ].filter(Boolean));
    state.hidden = !state.childNodes.length;
  };
  const updateText = () => {
    const u = rt && rt.update;
    if (!n.notices.update_available.enabled && !(cfg.updates && cfg.updates.auto)) return 'Off: the bot does not check for updates.';
    if (!u) return 'The bot reports its update check once it is running this version.';
    if (u.error) return 'Last update check failed' + (u.checked_at ? ' ' + ago(u.checked_at) : '') + ': ' + u.error;
    if (!u.checked_at) return 'The bot checks for updates a minute after it starts.';
    if (u.available) return 'OpenBot ' + u.latest + ' is out (running ' + u.running + '), checked ' + ago(u.checked_at) + '.';
    return 'Up to date: ' + (u.latest ? 'the latest release is ' + u.latest + ', ' : '') + 'checked ' + ago(u.checked_at) + '.';
  };
  const showUpdate = () => { updLine.textContent = updateText(); updLine.classList.toggle('mark', !!(rt && rt.update && rt.update.available)); };
  const sync = () => {
    summary.textContent = describe();
    test.disabled = !n.targets.length;
    test.title = n.targets.length ? '' : 'Add somewhere to send notifications first.';
    paintState(); showUpdate();
    rowUpdaters.forEach((f) => f());
  };

  // ------------------------------------------------------- destinations --
  const statusNode = (t) => {
    const box = h('div', { class: 'wh-status', 'aria-live': 'off' });
    const paint = () => {
      const all = hooks();
      if (all === null) { box.replaceChildren(h('p', { class: 'hint', text: 'Delivery status shows once the bot is running.' })); return; }
      const w = all.find((x) => x.name === String(t.name || '').trim() && x.host === webhookHost(t.url));
      if (!w) { box.replaceChildren(h('p', { class: 'hint', text: 'No status yet. Save, and the bot reports here once it has a notification to send.' })); return; }
      box.replaceChildren(
        h('div', { class: 'row wh-counts' },
          pill(plural(w.sent || 0, 'sent', 'sent'), (w.sent || 0) ? 'ok' : ''),
          pill((w.failed || 0) + ' failed', (w.failed || 0) ? 'bad' : ''),
          h('span', { class: 'pill' + ((w.dropped || 0) ? ' warn' : ''), title: 'Dropped: the queue to this webhook was full.', text: (w.dropped || 0) + ' dropped' })),
        kv([['Last delivered', w.last_ok ? ago(w.last_ok) : 'never'],
          w.last_error ? ['Last error', h('span', { class: 'wh-err' }, w.last_error, w.last_error_at ? h('span', { class: 'muted', text: ' (' + ago(w.last_error_at) + ')' }) : null)] : null]));
    };
    paint(); statusUpdaters.push(paint);
    return box;
  };
  /* Default tick and the destination's own hourly limit: the same on every kind. */
  const destOpts = (t, i) => {
    const used = h('span', { class: 'hint' });
    const paint = () => {
      const by = onNotices().filter((k) => destsFor(n.notices[k]).includes(t));
      used.textContent = by.length ? 'Gets ' + plural(by.length, 'notification') + ' that ' + (by.length === 1 ? 'is' : 'are') + ' on.' : 'Gets nothing yet.';
    };
    paint(); rowUpdaters.push(paint);
    const def = h('input', { type: 'checkbox', checked: t.default, 'aria-label': 'Default destination: ' + destName(t) });
    def.addEventListener('change', () => { t.default = def.checked; changed(sync); });
    const limit = t.kind === 'webhook'
      ? field('Its limit', unitIn(t, 'max_per_hour', 'an hour', { min: 1, max: 60, step: 1, aria: 'Hourly limit for notification destination ' + (i + 1) }), '1 to 60. Off the air, so not counted in the on-air limit.')
      : field('Its limit', unitIn(t, 'max_per_hour', 'an hour', { min: 0, max: 60, step: 1, aria: 'Hourly limit for notification destination ' + (i + 1) }), '0 = only the on-air limit below.');
    return h('div', { class: 'dest-opts' },
      h('div', { class: 'dest-default' },
        h('label', { class: 'chk' }, def, h('span', {}, h('b', { text: 'Default' }), ' ', h('span', { class: 'muted', text: 'gets every notification that has no destinations of its own' }))),
        used),
      limit);
  };
  const webhookHead = (t, i, remove) => {
    const err = h('p', { class: 'form-err', role: 'alert', hidden: true });
    const hint = h('small', { text: formatHint(t.format) });
    const fmt = sel(t, 'format', WEBHOOK_FORMATS.map(([k, l]) => [k, l]), { onchange: () => { hint.textContent = formatHint(t.format); sync(); } });
    fmt.setAttribute('aria-label', 'Format for notification destination ' + (i + 1));
    const urlBox = h('div', { class: 'wh-url' });
    let shown = false;
    const toggle = h('button', { type: 'button', class: 'sm', text: 'Show', 'aria-pressed': 'false', onclick: () => { shown = !shown; paintUrl(); if (shown) urlBox.querySelector('input').focus(); } });
    const paintUrl = () => {
      toggle.textContent = shown ? 'Hide' : 'Show'; toggle.setAttribute('aria-pressed', String(shown));
      toggle.setAttribute('aria-label', (shown ? 'Hide' : 'Show') + ' the URL for ' + (t.name || 'this webhook'));
      if (shown) {
        urlBox.replaceChildren(textIn(t, 'url', { mono: true, aria: 'Webhook URL for notification destination ' + (i + 1), ph: 'https://…',
          onchange: () => { const why = webhookUrlError(t.url); err.hidden = !why; err.textContent = why ? 'The URL ' + why + '.' : ''; sync(); } }));
      } else urlBox.replaceChildren(h('span', { class: 'mono wh-mask', text: maskUrl(t.url) }));
    };
    paintUrl();
    const why0 = t.url ? webhookUrlError(t.url) : '';
    if (why0) { err.hidden = false; err.textContent = 'The URL ' + why0 + '.'; }
    return [
      h('div', { class: 'dest-head' },
        h('span', { class: 'pill info', text: 'Webhook' }),
        h('label', { class: 'field grow' }, h('span', { class: 'lbl', text: 'Name' }), textIn(t, 'name', { aria: null, onchange: sync })),
        h('label', { class: 'field' }, h('span', { class: 'lbl', text: 'Format' }), fmt),
        remove),
      hint,
      h('div', { class: 'wh-urlrow' }, h('span', { class: 'lbl', text: 'URL' }), h('div', { class: 'wh-urlctl' }, urlBox, toggle)),
      err];
  };
  const removeDest = (i) => {
    const [gone] = n.targets.splice(i, 1);
    // A notification that went only there is switched off, not sent to the
    // default destinations instead: those may be a channel it was kept off.
    const off = [];
    Object.keys(NOTICE_SHIPPED).forEach((k) => {
      const s = n.notices[k];
      if (!s.to.includes(gone.id)) return;
      s.to = s.to.filter((id) => id !== gone.id);
      if (!s.to.length && s.enabled) { s.enabled = false; off.push(NOTICE_META[k][1]); }
    });
    changed(); renderAll();
    if (off.length) toast('Switched off, since ' + destName(gone) + ' was the only place ' + (off.length === 1 ? 'it' : 'they') + ' went: ' + listText(off) + '.', true);
  };
  const renderDests = () => {
    statusUpdaters.length = 0;
    destList.replaceChildren(...(n.targets.length ? n.targets.map((t, i) => {
      const remove = h('button', { type: 'button', class: 'sm danger', text: 'Remove', 'aria-label': 'Remove notification destination ' + (i + 1) + ', ' + destName(t), onclick: () => removeDest(i) });
      let head, extra = [];
      if (t.kind === 'dm') {
        const known = !!contactFor(t.pubkey);
        const live = rt && Array.isArray(rt.contacts);
        head = h('div', { class: 'dest-head' },
          h('span', { class: 'pill', text: 'DM' }),
          h('span', { class: 'grow' }, h('b', { text: t.name || 'admin' }), ' ', h('span', { class: 'mono muted small', text: String(t.pubkey).slice(0, 12) })),
          live ? h('span', { class: 'pill ' + (known ? 'ok' : 'warn'), text: known ? 'contact' : 'not a contact',
            title: known ? 'The companion can reach them.' : 'The companion does not have them as a contact, so DMs cannot be sent. Ask them to advertise.' }) : null,
          remove);
      } else if (t.kind === 'webhook') {
        [head, ...extra] = webhookHead(t, i, remove);
      } else {
        const ch = h('select', { 'aria-label': 'Channel for notification destination ' + (i + 1) },
          [...new Set([...openChannels(), t.channel].filter(Boolean))].map((c) => h('option', { value: c, text: c })));
        ch.value = t.channel || '';
        ch.addEventListener('change', () => { t.channel = ch.value; changed(sync); });
        head = h('div', { class: 'dest-head' },
          h('span', { class: 'pill', text: 'Channel' }),
          h('label', { class: 'field grow' }, h('span', { class: 'lbl', text: 'Channel' }), ch),
          field('Send in region', textIn(t, 'region', { mono: true, list: 'dl-ntf-rg', ph: 'companion default' })),
          remove);
      }
      return h('div', { class: 'dest ' + t.kind }, head, ...extra, destOpts(t, i), t.kind === 'webhook' ? statusNode(t) : null);
    }) : [emptyState('Nowhere to send yet', 'Add a channel, an admin or a webhook. Until then nothing is sent.')]));
  };
  const addDest = (t) => { n.targets.push({ ...t, id: newId(), default: true, max_per_hour: t.kind === 'webhook' ? 30 : 0 }); changed(); renderAll(); };

  const addChannel = h('button', { type: 'button', text: 'Add a channel', onclick: () => {
    const used = new Set(n.targets.filter((t) => t.kind === 'channel').map((t) => notifyChanKey(t.channel)));
    const ch = openChannels().find((c) => !used.has(notifyChanKey(c)));
    if (!ch) { toast(openChannels().length ? 'Every channel slot is already listed.' : 'Add a channel on the Channels page first.', true); return; }
    addDest({ kind: 'channel', channel: ch, region: '' });
  } });
  const addAdmin = h('button', { type: 'button', text: 'Add an admin', onclick: () => {
    const taken = new Set(n.targets.filter((t) => t.kind === 'dm').map((t) => String(t.pubkey).toLowerCase()));
    const opts = contacts().filter((c) => !taken.has(String(c.pubkey).toLowerCase()));
    if (!opts.length) {
      toast(contacts().length ? 'Every contact is already listed.' : 'The companion has no contacts yet. Ask the admin to advertise, then try again.', true);
      return;
    }
    const pick = h('select', { 'aria-label': 'Admin to notify' }, opts.map((c) => h('option', { value: c.pubkey, text: (c.name || '(no name)') + '  ' + String(c.pubkey).slice(0, 8) })));
    picker.replaceChildren(h('label', { class: 'field grow' }, h('span', { class: 'lbl', text: 'Admin (from the companion\'s contacts)' }), pick),
      h('button', { type: 'button', class: 'primary', text: 'Add', onclick: () => {
        const c = opts.find((x) => x.pubkey === pick.value);
        picker.hidden = true;
        if (c) addDest({ kind: 'dm', pubkey: String(c.pubkey).toLowerCase(), name: String(c.name || '').slice(0, 32) });
      } }),
      h('button', { type: 'button', text: 'Cancel', onclick: () => { picker.hidden = true; } }));
    picker.hidden = false; pick.focus();
  } });
  const addWebhook = h('button', { type: 'button', text: 'Add a webhook', onclick: () => {
    const draft = { name: '', url: '', format: 'discord' };
    const err = h('p', { class: 'form-err', role: 'alert', hidden: true });
    const hint = h('small', { text: formatHint(draft.format) });
    const nm = textIn(draft, 'name', { ph: 'e.g. Ops Discord' });
    const url = textIn(draft, 'url', { mono: true, ph: 'https://…', type: 'url' });
    const fmt = sel(draft, 'format', WEBHOOK_FORMATS.map(([k, l]) => [k, l]), { onchange: () => { hint.textContent = formatHint(draft.format); } });
    const add = () => {
      draft.name = nm.value.trim(); draft.url = url.value.trim();
      const taken = n.targets.some((t) => t.kind === 'webhook' && String(t.url || '').trim() === draft.url);
      const why = !draft.name ? 'Give the webhook a name.' : draft.name.length > 32 ? 'The name can be 32 characters at most.'
        : webhookUrlError(draft.url) ? 'The URL ' + webhookUrlError(draft.url) + '.' : taken ? 'Another destination already uses that URL.' : '';
      if (why) { err.hidden = false; err.textContent = why; (!draft.name || draft.name.length > 32 ? nm : url).focus(); return; }
      picker.hidden = true;
      addDest({ kind: 'webhook', name: draft.name, url: draft.url, format: draft.format });
    };
    [nm, url].forEach((el) => el.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); add(); } }));
    picker.replaceChildren(
      h('div', { class: 'wh-form stack tight' },
        h('div', { class: 'grid two' }, field('Name', nm, 'Only for you; shown in the list and the status.'), field('Format', fmt)),
        hint,
        field('Webhook URL', url, 'https only. Treat it like a password: anyone with it can post there.'),
        err,
        h('div', { class: 'row' },
          h('button', { type: 'button', class: 'primary', text: 'Add webhook', onclick: add }),
          h('button', { type: 'button', text: 'Cancel', onclick: () => { picker.hidden = true; addWebhook.focus(); } }))));
    picker.hidden = false; nm.focus();
  } });

  // ------------------------------------------------------ notifications --
  /* Where one notification goes: the default destinations, or its own pick. */
  const whereEditor = (k, s, label) => {
    const box = h('fieldset', { class: 'chan-set' }, h('legend', { text: 'Send to' }));
    const draw = () => {
      const own = ownMode.has(k);
      const defaults = n.targets.filter((t) => t.default);
      const mode = (value, text, on) => {
        const r = h('input', { type: 'radio', name: 'ntf-to-' + k, value, checked: on });
        r.addEventListener('change', () => {
          if (value === 'own') ownMode.add(k); else { ownMode.delete(k); s.to = []; }
          changed(sync); draw();
        });
        return h('label', { class: 'chan-opt' }, r, h('span', { text }));
      };
      const kids = [h('legend', { text: 'Send to' }),
        h('div', { class: 'chan-opts' },
          mode('default', 'The default destinations' + (defaults.length ? ' (' + listText(defaults.map(destName)) + ')' : ' (none yet)'), !own),
          mode('own', 'Only the ones I pick', own))];
      if (own) {
        kids.push(n.targets.length
          ? h('div', { class: 'chan-opts' }, n.targets.map((t) => {
            const c = h('input', { type: 'checkbox', checked: s.to.includes(t.id) });
            c.addEventListener('change', () => {
              s.to = n.targets.filter((x) => (x === t ? c.checked : s.to.includes(x.id))).map((x) => x.id); changed(sync); draw();
              const again = box.querySelectorAll('input[type=checkbox]')[n.targets.indexOf(t)]; if (again) again.focus();
            });
            return h('label', { class: 'chan-opt' }, c, h('span', { text: destName(t) }));
          }))
          : h('p', { class: 'hint', text: 'Add a destination above first.' }));
        if (n.targets.length && !s.to.length) kids.push(h('p', { class: 'form-err', role: 'alert', text: 'Nothing is picked. Pick at least one, choose the default destinations, or switch the notification off before saving.' }));
      }
      box.replaceChildren(...kids);
    };
    draw();
    return box;
  };
  const holdEditor = (s) => {
    const unit = [86400, 3600, 60].find((u) => s.every_s % u === 0) || 60;
    const st = { n: s.every_s / unit, unit: String(unit) };
    const set = () => { s.every_s = Math.round(Number(st.n) * Number(st.unit)); sync(); };
    const num = numIn(st, 'n', { min: 1, step: 1, aria: 'Repeat hold', onchange: set });
    const u = sel(st, 'unit', HOLD_UNITS.map(([v, l]) => [String(v), l]), { onchange: set });
    u.setAttribute('aria-label', 'Repeat hold unit');
    return h('div', { class: 'hold' }, num, u);
  };
  const wordingEditor = (k, s, values) => {
    const shipped = NOTICE_SHIPPED[k][2];
    const err = h('p', { class: 'form-err', role: 'alert', hidden: true });
    const preview = h('p', { class: 'ntf-preview' });
    const size = h('span', { class: 'counter-bytes' });
    const inp = textIn(s, 'text', { ph: shipped, aria: 'Wording', onchange: () => paint() });
    inp.maxLength = NOTICE_TEXT_MAX;
    const paint = () => {
      const why = noticeTextError(k, s.text);
      err.hidden = !why; err.textContent = why ? 'The wording ' + why + '. The shipped wording is used until this is fixed.' : '';
      const out = noticePreview(k, s.text, values);
      preview.textContent = out;
      size.textContent = bytes(out) + ' / ' + MAX_BYTES + ' bytes with these example values';
      reset.disabled = !String(s.text || '').trim();
    };
    const reset = h('button', { type: 'button', class: 'sm', text: 'Use the shipped wording', onclick: () => { s.text = ''; inp.value = ''; changed(sync); paint(); } });
    const insert = (f) => {
      const at = inp.selectionStart == null ? inp.value.length : inp.selectionStart;
      const start = inp.value || shipped;
      const base = inp.value ? at : start.length;
      inp.value = start.slice(0, base) + '{' + f + '}' + start.slice(base);
      s.text = inp.value; changed(sync); paint(); inp.focus();
    };
    paint();
    return h('div', { class: 'ntf-word stack tight' },
      field('Wording', inp, 'Leave empty for the shipped wording, which later versions may improve.'),
      h('div', { class: 'row' }, h('span', { class: 'hint', text: 'Insert:' }),
        noticeFields(k).map((f) => h('button', { type: 'button', class: 'sm mono', text: '{' + f + '}', 'aria-label': 'Insert {' + f + '}', onclick: () => insert(f) })), reset),
      err,
      h('div', { class: 'ntf-sample' }, h('span', { class: 'lbl', text: 'It would send' }), preview, size));
  };
  const noticeRow = ([k, label, when, fixed, values]) => {
    const s = n.notices[k];
    const timed = 'every_s' in s;
    const sw = switchIn('', s, 'enabled', { aria: label, onchange: () => sync() });
    const whereEl = h('span', { class: 'ntf-where' });
    const useEl = h('span', { class: 'cmd-use' });
    const d = h('details', { class: 'ntf', open: openRows.has(k) });
    const paint = () => {
      const to = destsFor(s);
      d.classList.toggle('off', !s.enabled);
      whereEl.replaceChildren(...(to.length
        ? [s.to.length ? pill('own', 'info') : null, h('span', { text: listText(to.map(destName)) })].filter(Boolean)
        : [pill(s.enabled ? 'nowhere to go' : 'no destination', s.enabled ? 'warn' : '')]));
      const st = rt && rt.notify && rt.notify.notices && rt.notify.notices[k];
      useEl.textContent = st && st.sent ? st.sent + ' sent, last ' + ago(st.last) : '';
    };
    paint(); rowUpdaters.push(paint);
    d.addEventListener('toggle', () => { if (d.open) openRows.add(k); else openRows.delete(k); });
    const often = timed
      ? field('Hold back repeats for', holdEditor(s), '10 minutes to 7 days, per ' + (NOTICE_LEGACY[k] === 'ignored' ? 'sender' : 'kind of problem') + '. Shipped: ' + holdText(NOTICE_SHIPPED[k][0]) + '.')
      : h('div', { class: 'field' }, h('span', { class: 'lbl', text: 'How often' }), h('p', { class: 'ntf-fixed', text: fixed }), h('small', { text: 'Not on a timer, so there is nothing to set.' }));
    const quiet = sel(s, 'quiet', QUIET_CHOICES, { onchange: sync });
    d.append(
      h('summary', {}, sw, h('span', { class: 'ntf-name' }, h('b', { text: label }), h('span', { class: 'ntf-when', text: when.split(/(?<=\.)\s+/)[0] })), whereEl, useEl),
      h('div', { class: 'cmd-body stack' },
        h('p', { class: 'hint', text: when }),
        k === 'update_available' ? updLine : null,
        whereEditor(k, s, label),
        h('div', { class: 'grid three' },
          often,
          field('Its own limit', unitIn(s, 'max_per_hour', 'an hour', { min: 0, max: 60, step: 1, aria: 'Hourly limit for ' + label }), '0 = no limit of its own. The on-air limit below always applies.' + (NOTICE_SHIPPED[k][1] ? ' Shipped: ' + NOTICE_SHIPPED[k][1] + '.' : '')),
          field('In quiet hours', quiet, 'For channel and DM destinations. Webhooks always deliver.')),
        wordingEditor(k, s, values)));
    return d;
  };
  const renderNotices = () => {
    noticeBox.replaceChildren(...NOTICE_GROUPS.map(([title, list]) => {
      const all = (on) => h('button', { type: 'button', class: 'sm', text: on ? 'All on' : 'All off', 'aria-label': (on ? 'Switch on' : 'Switch off') + ' every notification under ' + title,
        onclick: () => { list.forEach(([k]) => { n.notices[k].enabled = on; }); changed(); renderAll(); } });
      return h('section', { class: 'ntf-group' },
        h('div', { class: 'ntf-group-head' }, h('h3', { text: title }), list.length > 1 ? h('div', { class: 'row' }, all(true), all(false)) : null),
        h('div', { class: 'cmd-list ntf-list' }, list.map(noticeRow)));
    }));
  };

  // -------------------------------------------------------------- recent --
  const test = h('button', { type: 'button', text: 'Send a test notification', onclick: async () => {
    const r = await busyWhile(test, runAction('notify_test', {}));
    sync();
    if (!r) return;
    const res = r.result;
    if (!res) toast('Asked the bot; no answer yet. Is it running?', true);
    else if (!res.ok) toast(res.error || 'Nothing was sent.', true);
    else toast('Queued for ' + plural(res.sent, 'destination') + '.' + (res.failed && res.failed.length ? ' Not sent: ' + res.failed.join('; ') : ''), !!(res.failed && res.failed.length));
  } });
  const recent = h('div');
  const renderRecent = () => {
    const items = ((rt && rt.activity) || []).filter((a) => a.kind === 'notify').slice(-8).reverse();
    const name = (detail) => { const [id, ...rest] = String(detail || '').split(': '); return (NOTICE_META[id] ? NOTICE_META[id][1] : id) + (rest.length ? ' (' + rest.join(': ') + ')' : ''); };
    recent.replaceChildren(items.length
      ? h('ul', { class: 'plain' }, items.map((a) => h('li', {}, h('span', { class: 'muted small', text: ago(a.ts) + ' · ' + name(a.detail) + ' · ' }), a.text || '')))
      : emptyState('Nothing sent yet', 'Notifications the bot sends show up here. None since the bot started.'));
  };

  const renderAll = () => { rowUpdaters.length = 0; renderDests(); renderNotices(); sync(); };
  renderAll(); renderRecent();
  const tz = (cfg.node && cfg.node.timezone) || 'UTC';
  const q = n.quiet_hours;

  return { el: h('div', {},
    card('Operator notifications', { desc: 'The bot tells you on a channel, by DM or through a webhook when something needs you.',
      more: ['How notifications work', 'Add the places notifications can go, then switch on the ones you want. A destination marked Default gets every notification that has no destinations of its own; open a notification to send it somewhere else, change how often it repeats, or reword it. Every message on a channel or by DM costs airtime like any other, so all of this is off until you choose.'] }, summary, state),
    card('Destinations', { desc: 'Where notifications can go.', actions: h('div', { class: 'row' }, addChannel, addAdmin, addWebhook),
      more: ['Who can read them', 'Everyone on a channel sees what is sent there, so use a private channel slot (one with a secret) for notices only operators should read. DMs reach contacts the companion knows; an admin who has not advertised cannot get them. A webhook sends to the service that issued the URL (Discord, Slack, Matrix hookshot, Mattermost), so whoever can read that room reads the notification. The bot never sends to Public or another protected channel.'] },
      destList, picker, datalist('dl-ntf-rg', ['*', ...regionNames()])),
    card('What to send', { desc: 'Switch on the ones worth some airtime. Open one to choose where it goes, how often, and what it says.' }, noticeBox),
    card('Limits and quiet hours', { desc: 'What holds messages back, whatever is switched on above.' },
      h('div', {},
        setting('At most, on the air, per hour', 'Across every notification: one sent to 3 channel or DM destinations counts 3. Extra ones are dropped, not queued. Webhooks are not counted. 1 to 60.', unitIn(n, 'max_per_hour', 'messages', { min: 1, max: 60, step: 1, onchange: sync })),
        setting('Quiet hours', 'A daily window when nothing goes out on a channel or by DM. Each notification says whether it is held until the window ends, dropped, or sent anyway. Webhooks deliver throughout.', switchIn('', q, 'enabled', { aria: 'Quiet hours', onchange: sync }), { auto: true }),
        setting('From', 'When quiet hours begin, in the node\'s timezone (' + tz + ', set on the Node page).', textIn(q, 'start', { type: 'time', aria: 'Quiet hours start', onchange: sync })),
        setting('Until', 'When they end. An end before the start runs past midnight.', textIn(q, 'end', { type: 'time', aria: 'Quiet hours end', onchange: sync }))),
      explain('How the limits fit together', 'The on-air limit is the ceiling: a destination\'s own limit and a notification\'s own limit can only hold back more, never lift it.',
        'A notification goes to all of its channel and DM destinations or to none, so a message is never half delivered because the limit ran out part way. A destination that has reached its own limit is skipped on its own.',
        'Held notifications are kept across a restart, at most 20 of them and for at most a day, and go out when quiet hours end, still under the on-air limit. A test message ignores quiet hours and the switches.')),
    card('Recently sent', { desc: 'The last few notifications from this run.', actions: test }, recent)),
  refresh: () => { paintState(); showUpdate(); renderRecent(); statusUpdaters.forEach((f) => f()); rowUpdaters.forEach((f) => f()); } };
}
