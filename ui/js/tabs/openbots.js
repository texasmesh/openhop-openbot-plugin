'use strict';
// ---------------------------------------------------------------- tab: openbots
/* Every OpenBot heard on #openbot in the last 7 days, this one first: version,
 * whether it is on and still reporting, how far away it is, whether it shares
 * the airtime budget with this bot, and how busy it has been. Asked of the bot
 * (the `openbots` action), again when a new status is heard. */
const OB = { data: null, loading: false, err: '', seq: 0, sig: '' };
/* "3d 4h", "5h 12m", "8m": the two largest units. */
const obUp = (s) => {
  s = Math.max(0, Math.floor(Number(s) || 0));
  const d = Math.floor(s / 86400), hh = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  return d ? d + 'd ' + hh + 'h' : hh ? hh + 'h ' + m + 'm' : m + 'm';
};
const obDist = (km) => {
  if (km == null) return '';
  const mi = (cfg.node && cfg.node.units) !== 'metric';
  const v = mi ? km * 0.621371 : km;
  return (v < 10 ? v.toFixed(1) : Math.round(v).toLocaleString()) + (mi ? ' mi' : ' km');
};

function tabOpenBots() {
  const body = h('div', { class: 'stack' });
  const load = async () => {
    const seq = ++OB.seq;
    OB.loading = true; OB.err = ''; paint();
    const r = await runAction('openbots', {}, { readOnly: true, timeout: 15000 });
    if (seq !== OB.seq) return;
    OB.loading = false;
    const res = r && r.result;
    if (!res) OB.err = r ? 'The bot did not answer. Is it running?' : 'Could not ask the bot.';
    else if (!res.ok) OB.err = res.error || 'Could not list the OpenBots.';
    else OB.data = res;
    paint();
  };
  const refreshBtn = h('button', { type: 'button', text: 'Refresh', onclick: load });

  const statusPill = (p, self) => {
    if (!p.active) return pill('Off', 'warn');
    if (!self && p.quiet) return pill('Quiet', 'warn');
    return pill('On', 'ok');
  };
  const verCell = (v, running, self) => {
    const rel = !self && running && v ? cmpVer(v, running) : 0;
    return h('td', { class: 'mono' + (rel > 0 ? ' warn-text' : ''), 'data-v': v || '', text: (v || '?') + (rel > 0 ? ' (newer)' : rel < 0 ? ' (older)' : '') });
  };
  const shareCell = (p, self, d) => {
    const vote = p.mesh_budget_s == null ? '' : p.mesh_budget_s === 0 ? 'not sharing' : p.mesh_budget_s + ' s, floor ' + Math.round((p.floor || 0) * 100) + '%';
    const yes = !!p.sharing;
    const word = self ? (yes ? 'Yes' : 'No, turned off')
      : !d.self.sharing ? 'No'
        : yes ? (p.mesh_budget_s === 0 ? 'Counted' : 'Yes')
          : p.hops != null && p.hops > d.share_max_hops ? 'No, too far' : 'No';
    return h('td', { 'data-v': yes ? 1 : 0, title: p.mesh_budget_s === 0 && yes ? 'Within reach, so its airtime counts against the shared budget, but it doesn\u2019t share its own' : 'Its vote for the shared budget and the busy-mesh floor' },
      h('span', { text: word }),
      vote ? h('small', { class: 'hint', text: vote }) : null);
  };
  const row = (p, self, d, running) => h('tr', { class: self ? 'ob-self' : '' },
    h('td', { class: 'ob-name', title: p.pubkey || '' }, h('b', { text: p.name || '(unnamed)' }), self ? pill('this bot', 'info') : null,
      h('span', { class: 'mono muted small', text: String(p.pubkey || '').slice(0, 8) })),
    verCell(p.version, running, self),
    h('td', { 'data-v': self ? 2 : p.active ? (p.quiet ? 1 : 2) : 0 }, statusPill(p, self), p.uptime_s != null ? h('small', { class: 'hint', text: 'up ' + obUp(p.uptime_s) }) : null),
    h('td', { class: 'num', 'data-v': self ? 0 : p.km ?? '', 'data-l': 'Distance' },
      self ? (p.lat != null ? mapLink(p.lat, p.lon, 'Map') : '')
        : p.lat == null ? h('span', { class: 'muted', title: 'Its node has not advertised a position', text: '\u2014' })
          : h('span', { class: 'nowrap' }, p.km != null ? obDist(p.km) + ' ' : '', mapLink(p.lat, p.lon, 'Map'))),
    h('td', { class: 'num', 'data-v': self ? 0 : p.hops ?? '', 'data-l': 'Hops', text: self ? '' : p.hops ?? '' }),
    shareCell(p, self, d),
    h('td', { class: 'num', 'data-v': p.airtime_s ?? '', text: p.airtime_s == null ? '' : Number(p.airtime_s).toFixed(1) + ' / ' + p.budget_s + ' s' }),
    h('td', { class: 'num', 'data-v': p.replies ?? '' }, h('span', { text: p.replies ?? '' }), p.dropped ? h('small', { class: 'hint', text: p.dropped + ' dropped' }) : null),
    h('td', { 'data-v': self ? p.status_at || '' : p.last_seen || '' },
      h('span', { text: self ? (p.status_at ? 'sent ' + ago(p.status_at) : 'not sent yet') : ago(p.last_seen) }),
      !self && p.first_seen ? h('small', { class: 'hint', text: 'first ' + ago(p.first_seen) }) : null));

  const paint = () => {
    const d = OB.data;
    if (!d) {
      body.replaceChildren(...[
        OB.err ? h('div', { class: 'banner bad row', role: 'alert' }, h('span', { class: 'grow', text: OB.err }), h('button', { type: 'button', class: 'sm', text: 'Retry', onclick: load })) : null,
        OB.loading ? h('p', { class: 'muted', role: 'status', text: 'Asking the bot…' }) : null].filter(Boolean));
      return;
    }
    const running = runningVersion() || d.self.version;
    const peers = d.peers || [];
    const day = peers.filter((p) => d.now - p.last_seen <= 86400).length;
    const sharing = peers.filter((p) => p.sharing).length;
    const older = peers.filter((p) => p.version && cmpVer(p.version, running) < 0).length;
    const newer = peers.filter((p) => p.version && cmpVer(p.version, running) > 0).length;
    const quiet = peers.filter((p) => p.quiet || !p.active).length;
    const tiles = h('div', { class: 'stats' },
      stat(peers.length.toLocaleString(), 'OpenBots heard in 7 days'),
      stat(day.toLocaleString(), 'in the last 24 hours'),
      stat(sharing.toLocaleString(), 'share airtime with this bot', sharing ? 'ok' : ''),
      stat(older + ' / ' + newer, 'on an older / newer version', newer ? 'warn' : ''),
      stat(quiet.toLocaleString(), 'off or quiet', quiet ? 'warn' : ''));
    const notes = [];
    if (d.slot == null) notes.push(h('p', { class: 'banner warn', text: 'This bot is not on #openbot, so it neither hears other OpenBots nor tells them about itself. Add #openbot under Also join on the Channels page.' }));
    else notes.push(h('p', { class: 'hint', text: 'On #openbot (slot ' + d.slot + '). ' + (d.self.status_at ? 'This bot last sent its status ' + ago(d.self.status_at) + '.' : 'This bot has not sent its status yet.') }));
    if (d.agreed) notes.push(h('p', { class: 'hint', text: 'Shared airtime budget in force: ' + d.agreed.mesh_s + ' s an hour, busy-mesh floor ' + Math.round(d.agreed.floor * 100) + '%' + (d.agreed.voters > 1 ? ', the median of ' + d.agreed.voters + ' OpenBots’ settings (this one’s included).' : ', this bot’s own settings: no OpenBot within ' + d.share_max_hops + ' hops has voted.') }));
    else notes.push(h('p', { class: 'hint', text: 'This bot doesn’t share an airtime budget with other OpenBots (Advanced, Shared with nearby OpenBots = 0).' }));
    const head = h('tr', {}, [['OpenBot'], ['Version'], ['Status'], ['Distance', 'num', 'asc', 'num'], ['Hops', 'num', 'asc', 'num'], ['Shares airtime', 'num', 'desc'], ['Airtime (last h)', 'num', 'desc', 'num'], ['Replies 24 h', 'num', 'desc', 'num'], ['Last status', 'date', 'desc']]
      .map(([t, ty, dflt, cls]) => h('th', { scope: 'col', class: cls || '', 'data-sort': ty || null, 'data-sort-default': dflt || null, text: t })));
    const table = h('table', { class: 'ob-table' }, h('thead', {}, head),
      h('tbody', {}, row(d.self, true, d, running), ...peers.map((p) => row(p, false, d, running))));
    body.replaceChildren(...[
      OB.err ? h('div', { class: 'banner bad row', role: 'alert' }, h('span', { class: 'grow', text: OB.err }), h('button', { type: 'button', class: 'sm', text: 'Retry', onclick: load })) : null,
      tiles,
      card(null, {}, ...notes,
        sortWrap(h('div', { class: 'tablewrap' + (OB.loading ? ' busy' : '') }, table), 'openbots-dash'),
        peers.length ? null : emptyState('No other OpenBots heard yet', d.slot == null ? 'Join #openbot to hear them.' : 'They show up here when one shares its status on #openbot, at start and every 6 hours.')),
      explain('What this shows',
        'Every OpenBot shares a short signed status on #openbot when it starts and every 6 hours: its version, uptime, whether it is on, its airtime and budget, replies and drops in the last day, and its vote for the shared airtime budget. Only statuses whose signature checks out are listed, for 7 days.',
        'Quiet means no status for more than 6½ hours: it may be off the air, out of range, or no longer on #openbot. Distance is from where its node last advertised, when it advertised a position. OpenBots within ' + d.share_max_hops + ' hops that are on and reporting share one hourly airtime budget with this bot.')].filter(Boolean));
  };

  // a new status heard (the runtime's list changed): ask again
  const liveSig = () => JSON.stringify(((rt && rt.openbots && rt.openbots.peers) || []).map((p) => [p.pubkey, p.status_ts]));
  OB.sig = liveSig();
  paint();
  load();
  return { wide: true, refresh: () => { const s = liveSig(); if (s !== OB.sig && !OB.loading) { OB.sig = s; load(); } },
    el: h('div', { class: 'stack' }, h('div', { class: 'row end' }, refreshBtn), body) };
}
