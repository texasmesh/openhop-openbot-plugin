'use strict';
/* Licenses, attribution and what leaves the repeater. Everything on this page comes from about.json,
 * generated at build time from about/about.toml and the release's SBOM (docs/ABOUT.md,
 * docs/ATTRIBUTION.md). Every string from it is shown as text; only https links are links. */
let aboutDoc = null;   // the parsed about.json once loaded
let aboutLoading = null;   // the fetch in flight, shared by redraws

function aboutLoad() {
  if (!aboutLoading) {
    aboutLoading = fetch('about.json', { cache: 'no-store', credentials: 'same-origin' })
      .then((r) => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then((d) => { if (!isObj(d)) throw new Error('not an object'); aboutDoc = d; })
      .finally(() => { aboutLoading = null; });
  }
  return aboutLoading;
}

function aboutCards(d) {
  const txt = (v, max = 4000) => (typeof v === 'string' ? v.slice(0, max) : '');
  const list = (v) => (Array.isArray(v) ? v.filter(isObj) : []);
  const safeUrl = (u) => { try { const x = new URL(String(u)); return x.protocol === 'https:' ? x.href : ''; } catch (e) { return ''; } };
  const a = (url, label) => { const href = safeUrl(url); return href ? h('a', { href, target: '_blank', rel: 'noopener', text: label }) : label; };
  const table = (cols, rows) => sortWrap(h('div', { class: 'tablewrap' }, h('table', {}, h('thead', {}, h('tr', {}, cols.map((c) => h('th', { text: c })))),
    h('tbody', {}, rows.map((r) => h('tr', {}, r.map((c) => h('td', {}, c))))))), 'about:' + cols.join('|'));
  const p = (...kids) => h('p', {}, ...kids);
  const hint = (t) => h('p', { class: 'hint', text: t });

  const repoName = txt(d.repository, 200);
  const repo = /^[\w.-]+\/[\w.-]+$/.test(repoName) ? repoName : '';
  const lic = isObj(d.license) ? d.license : {};
  const links = list(d.links).filter((l) => safeUrl(l.url));
  const services = list(d.services), egress = list(d.egress), software = list(d.software);
  const texts = list(d.license_texts).filter((t) => txt(t.text, 200000));
  const acks = list(d.acknowledgements).filter((k) => txt(k.text));
  const sb = isObj(d.sbom) ? d.sbom : {};
  const cards = [];

  cards.push(card(txt(d.name, 100) || 'OpenBot', {},
    p('Version ' + (runningVersion() || txt(d.version, 60) || '?') + '. Free software under the ',
      repo ? a('https://github.com/' + repo + '/blob/main/LICENSE', (txt(lic.spdx, 60) || 'license') + ' License') : (txt(lic.spdx, 60) || 'license'),
      '. ' + txt(d.copyright, 300) + '.'),
    txt(d.summary) ? p(txt(d.summary)) : null,
    links.length ? p('Source, issues and releases: ', links.map((l, i) => [i ? ', ' : '', a(l.url, txt(l.label, 120))]), '.') : null,
    ...software.filter((s) => s.kind === 'artwork' && txt(s.notes)).map((s) => hint(txt(s.notes)))));

  if (services.length) {
    cards.push(card('Data and services', { desc: 'Where the weather, place and satellite data come from, and the terms and credit that go with it.' },
      table(['Service', 'Used for', 'Terms'], services.map((s) => [a(s.url, txt(s.name, 200)), txt(s.used_for, 500), txt(s.terms, 1000)]))));
  }

  cards.push(card('What leaves the repeater', { desc: 'Nothing is sent anywhere unless a feature that needs it is in use.' },
    egress.length ? [p('No telemetry.'), table(['To', 'What is sent', 'When'], egress.map((e) => [txt(e.to, 300), txt(e.what, 1000), txt(e.when, 500)]))]
      : p('Nothing. OpenBot sends no data off the repeater.')));

  if (software.length) {
    cards.push(card('Software', { desc: 'Open-source packages OpenBot is built on, and what ships with it. Read from the release\'s software bill of materials.' },
      table(['Name', 'Version', 'License', 'Kind', 'Notes'], software.map((s) => [a(s.url, txt(s.name, 200)), txt(s.version, 60), txt(s.license, 200), txt(s.kind, 40), txt(s.notes, 1000)])),
      txt(sb.format, 60) ? p(txt(sb.format, 60) + (typeof sb.components === 'number' ? ', ' + sb.components + ' components. ' : '. '), safeUrl(sb.url) ? a(sb.url, 'Download the SBOM for this version') : null) : null));
  }

  if (txt(lic.text, 200000) || texts.length) {
    cards.push(card('License texts', {},
      [{ name: (txt(lic.spdx, 60) || 'OpenBot') + ' License', text: txt(lic.text, 200000) }, ...texts].filter((t) => t.text).map((t) =>
        h('details', { class: 'explain' }, h('summary', { text: txt(t.name, 120) }), h('pre', { class: 'notes', tabindex: 0, text: txt(t.text, 200000) })))));
  }

  if (acks.length) {
    cards.push(card('Acknowledgements', { desc: 'Thanks to the projects and people who shaped OpenBot.' },
      h('ul', {}, acks.map((k) => h('li', {}, txt(k.text), safeUrl(k.url) ? [' ', a(k.url, safeUrl(k.url).replace(/^https:\/\//, '').replace(/\/$/, ''))] : null)))));
  }

  if (txt(d.disclaimer)) cards.push(card('Disclaimer', {}, p(txt(d.disclaimer))));
  return cards;
}

function tabAbout() {
  const el = h('div', {});
  const show = () => el.replaceChildren(...aboutCards(aboutDoc));
  const fail = () => { el.replaceChildren(h('p', { class: 'hint', role: 'status', text: 'Could not load the About information (about.json).' })); };
  if (aboutDoc) show();
  else { el.append(h('p', { class: 'hint', role: 'status', text: 'Loading…' })); aboutLoad().then(show, fail); }
  return { el };
}
