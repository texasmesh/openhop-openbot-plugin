'use strict';
// ---------------------------------------------------------------- tab: corescope
const SHORTENERS = [['v.gd', 'v.gd'], ['is.gd', 'is.gd'], ['tinyurl.com', 'TinyURL'], ['da.gd', 'da.gd'], ['custom', 'Custom (v.gd API)'], ['none', 'None (full link)']];
function shortenerLabel(cs) {
  if (cs.shortener !== 'custom') return cs.shortener || 'v.gd';
  try { return new URL(cs.shortener_url).host; } catch (_) { return 'custom shortener'; }
}
/* CoreScope's region list feeds the Regions & scope page: on with CoreScope unless switched off. */
function csListOn() { return !!cfg.corescope.enabled && cfg.corescope.regions !== false; }
function tabCoreScope() {
  const cs = cfg.corescope;
  const custom = h('div', {},
    setting('Shortener URL', 'Your own service with v.gd\'s API.', textIn(cs, 'shortener_url', { mono: true, ph: 'https://short.example.org' })),
    setting('Shortener key', 'Sent as the key parameter. Leave empty if your service needs none.', textIn(cs, 'shortener_key', { mono: true, type: 'password', ph: 'optional' })),
    explain('How a custom shortener is called', 'The bot calls <URL>/create.php?format=simple&key=…&url=… and accepts only links back on this host.'));
  const showCustom = () => { custom.hidden = cs.shortener !== 'custom'; };
  showCustom();
  const needs = (id) => h('p', { class: 'hint needs-cs', id, hidden: !!cs.enabled, text: 'These need CoreScope turned on at the top of this page. You can still edit them.' });
  const notes = [needs('cs-n1'), needs('cs-n2')];
  const showOff = () => notes.forEach((x) => { x.hidden = !!cs.enabled; });
  return { el: h('div', {},
    card('CoreScope', { desc: 'An analyzer that shows the packets observers around the mesh heard.',
      more: ['What CoreScope adds', 'CoreScope is a MeshCore analyzer: observers around the mesh send it the packets they hear. With it on, the bot links !path replies to CoreScope\'s map and lists the regions CoreScope knows on the Regions & scope page.'] },
      h('div', {},
        setting('Use CoreScope', null, switchIn('', cs, 'enabled', { aria: 'Use CoreScope', onchange: showOff }), { auto: true }),
        setting('CoreScope base URL', 'The address you open CoreScope at, without /api.', textIn(cs, 'base_url', { mono: true, ph: 'https://analyzer.example.net' })))),
    card('Map links in !path', { desc: '!path adds a short link to the route on CoreScope\'s map.',
      more: ['How map links work', '!path answers with the hop count, the approximate distance and the hop hashes in travel order. With CoreScope on, it adds a short link to that route on CoreScope\'s map: "@[bob] [3h] ~14.2mi 03b9,4216,d924 https://v.gd/AbC123". The map opens the packet by its hash, so it draws the route when CoreScope\'s observers heard the same packet.',
        'The shortener gets the full map link (the packet hash and hop hashes); nothing else leaves the node. If shortening fails, !path uses the full link when it fits in one message, otherwise just the hashes. The {pathnames} template token still resolves hops to names and distance, using CoreScope\'s node list when this is on (that sends only the hop hashes to CoreScope).',
        '"Custom" is your own v.gd-compatible service. "None" sends the full link, which only fits short paths.'] },
      notes[0],
      setting('Link shortener', 'Makes the map link short enough for a radio message.', sel(cs, 'shortener', SHORTENERS, { onchange: showCustom })),
      custom),
    card('Region list', { desc: 'Show the regions CoreScope knows on the Regions & scope page.',
      more: ['How the region list works', 'Lists the regions CoreScope knows on the Regions & scope page, with the packets its observers matched to each over 7 days and how many repeaters say they carry it. The bot also listens on air for the 64 busiest, so you can see a region is live here before you use it.',
        'The bot fetches the list when it starts and every 6 hours, from CoreScope\'s scope statistics; nothing about this node is sent. Turned off, the Regions & scope page lists only the regions you add, and the bot listens only for those.'] },
      notes[1],
      setting('List CoreScope\'s regions', null, switchIn('', cs, 'regions', { missingOn: true, aria: 'List CoreScope\'s regions on the Regions & scope page' }), { auto: true }),
      h('div', { class: 'row' }, h('button', { type: 'button', class: 'link', text: 'Open Regions & scope', onclick: () => go('scope') })))) };
}
