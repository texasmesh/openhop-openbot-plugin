'use strict';
// ---------------------------------------------------------------- tab: jokes
/* !joke: the list of jokes in <data>/jokes.json on the bot. Not part of the
 * config: every change here is an action the bot carries out at once, so it
 * needs no Save. Listed, searched and sorted by the bot a page at a time
 * (sortable.js in server mode), like Nodes. */
const JOKE_CMD = { id: 'joke', enabled: true, trigger: '!joke', description: 'A random joke', reply: '{joke}', channels: [], regions: [], dm: null, cooldown_s: 30 };
const JOKE_MAX = 200;
const JOKES = { q: '', sort: 'listed', desc: false, offset: 0, data: null, loading: false, err: '', seq: 0 };
const hasJokeCmd = () => cfg.commands.some((m) => (m.enabled !== false || m.dm === true) && /\{joke\}/.test(m.reply || ''));
const jokeBytes = (s) => new TextEncoder().encode(String(s || '').replace(/\s+/g, ' ').trim()).length;

function tabJokes() {
  // ---- the command
  const cmdNote = h('span', { class: 'hint' });
  const addCmd = h('button', { type: 'button', class: 'sm', text: 'Turn on !joke', onclick: () => {
    const clash = cfg.commands.find((m) => m.id === 'joke' || String(m.trigger || '').trim().toLowerCase() === '!joke');
    if (clash) {
      if (!/\{joke\}/.test(clash.reply || '')) { toast('A command with ID "joke" or trigger !joke already exists. On the Commands page, set its reply to {joke}.', true); return; }
      clash.enabled = true;
    } else cfg.commands.push(clone(JOKE_CMD));
    changed(); showCmd(); toast('!joke is on. Save to apply.');
  } });
  const showCmd = () => {
    const has = hasJokeCmd();
    addCmd.hidden = has;
    cmdNote.textContent = has ? 'A command using {joke} is on.' : '!joke is off. Turn it on here or on the Commands page.';
  };
  showCmd();
  const tryOut = h('p', { class: 'hint', role: 'status' });
  const tryBtn = h('button', { type: 'button', class: 'sm', text: 'Tell me one' });
  tryBtn.addEventListener('click', async () => {
    const r = await busyWhile(tryBtn, runAction('joke_test', {}, { readOnly: true }));
    const res = r && r.result;
    tryOut.className = 'hint' + (res && res.ok ? '' : ' warn-text');
    tryOut.textContent = !res ? 'The bot did not answer. Is it running?' : res.ok ? res.reply : 'Could not get one: ' + (res.error || 'unknown error');
  });

  // ---- add
  const addIn = h('textarea', { rows: 2, maxlength: 400, placeholder: 'Why did the repeater go to therapy? Too many unresolved paths.', 'aria-label': 'New joke', spellcheck: 'true' });
  const addCount = h('span', { class: 'hint' });
  const addMsg = h('p', { class: 'hint', role: 'status' });
  const addBtn = h('button', { type: 'button', class: 'primary', text: 'Add joke' });
  const countAdd = () => {
    const n = jokeBytes(addIn.value);
    addCount.textContent = n + ' of ' + JOKE_MAX + ' bytes';
    addCount.className = 'hint' + (n > JOKE_MAX ? ' warn-text' : '');
  };
  addIn.addEventListener('input', countAdd);
  countAdd();
  const addJoke = async () => {
    const text = addIn.value.replace(/\s+/g, ' ').trim();
    addMsg.className = 'hint warn-text';
    if (!text) { addMsg.textContent = 'Type a joke first.'; return; }
    if (jokeBytes(text) > JOKE_MAX) { addMsg.textContent = 'At most ' + JOKE_MAX + ' bytes, so it fits a few packets.'; return; }
    if (text.startsWith('!')) { addMsg.textContent = 'A joke can\'t start with ! (it would look like a command).'; return; }
    if (text.includes('@[')) { addMsg.textContent = 'A joke can\'t mention anyone.'; return; }
    const r = await busyWhile(addBtn, runAction('joke_add', { text }, { readOnly: true }));
    const res = r && r.result;
    if (!res) { addMsg.textContent = r ? 'The bot did not answer. Is it running?' : ''; return; }
    if (!res.ok) { addMsg.textContent = 'Not added: ' + (res.error || 'unknown error') + '.'; return; }
    addMsg.className = 'hint'; addMsg.textContent = 'Added. ' + res.total.toLocaleString() + ' jokes now.';
    addIn.value = ''; countAdd();
    load();
  };
  addBtn.addEventListener('click', addJoke);
  addIn.addEventListener('keydown', (ev) => { if (ev.key === 'Enter' && !ev.shiftKey) { ev.preventDefault(); addJoke(); } });

  // ---- the list
  const body = h('div', { class: 'stack' });
  const q = h('input', { type: 'search', placeholder: 'Search jokes', 'aria-label': 'Search jokes', autocomplete: 'off' });
  q.value = JOKES.q;
  const summary = h('span', { class: 'muted small' });
  const topPager = h('div', { class: 'row' });
  let timer = null;
  const load = async () => {
    const seq = ++JOKES.seq;
    JOKES.loading = true; JOKES.err = ''; paint();
    const r = await runAction('jokes', { q: JOKES.q, sort: JOKES.sort, desc: JOKES.desc, offset: JOKES.offset, limit: 50 }, { readOnly: true, timeout: 15000 });
    if (seq !== JOKES.seq) return;      // a newer search, sort or page was asked for meanwhile
    JOKES.loading = false;
    const res = r && r.result;
    if (!res) JOKES.err = r ? 'The bot did not answer. Is it running?' : 'Could not ask the bot.';
    else if (!res.ok) JOKES.err = res.error || 'Could not list the jokes.';
    else {
      JOKES.data = res;
      // the last joke on the last page was deleted: step back a page
      if (!res.jokes.length && res.offset > 0 && res.matches) { JOKES.offset = Math.max(0, res.offset - res.limit); return load(); }
    }
    paint();
  };
  const search = () => { clearTimeout(timer); JOKES.q = q.value.trim(); JOKES.offset = 0; load(); };
  q.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(search, 400); });
  q.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') search(); });
  // sortable.js: column 0 is the joke (alphabetical); null is "As listed" (the file's order)
  const sortBy = (col, dir) => {
    if (col == null) { JOKES.sort = 'listed'; JOKES.desc = false; }
    else { JOKES.sort = 'text'; JOKES.desc = dir === 'desc'; }
    JOKES.offset = 0; load();
  };
  const del = async (text, btn) => {
    if (!(await confirmDialog({ title: 'Delete this joke?', body: h('p', { text }), confirm: 'Delete', danger: true }))) return;
    const r = await busyWhile(btn, runAction('joke_delete', { text }, { readOnly: true }));
    const res = r && r.result;
    if (!res) { toast(r ? 'The bot did not answer. Is it running?' : 'Could not ask the bot.', true); return; }
    if (!res.ok) { toast('Not deleted: ' + (res.error || 'unknown error'), true); return; }
    toast('Deleted. ' + res.total.toLocaleString() + ' jokes left.');
    load();
  };
  const pagerBtns = (d, to) => [
    h('button', { type: 'button', text: 'Previous', disabled: JOKES.loading || d.offset === 0, onclick: () => { JOKES.offset = Math.max(0, d.offset - d.limit); load(); } }),
    h('button', { type: 'button', text: 'Next', disabled: JOKES.loading || to >= d.matches, onclick: () => { JOKES.offset = d.offset + d.limit; load(); } })];
  const paint = () => {
    const d = JOKES.data;
    const rows = (d && d.jokes) || [];
    const from = d ? d.offset + 1 : 0, to = d ? d.offset + rows.length : 0;
    const paged = d && d.matches > d.limit;
    summary.textContent = JOKES.loading ? 'Loading…' : !d ? ''
      : (JOKES.q ? d.matches.toLocaleString() + ' of ' + d.total.toLocaleString() + ' match' : d.total.toLocaleString() + ' jokes')
        + (rows.length && paged ? ', showing ' + from + '–' + to : '');
    topPager.replaceChildren(...(paged ? pagerBtns(d, to) : []));
    let main, table = null;
    if (rows.length) {
      table = h('table', { class: 'jokes-table' },
        h('thead', {}, h('tr', {}, h('th', { 'data-sort': 'text', 'data-sort-default': 'asc', text: 'Joke' }), h('th', { 'data-sort': 'none', text: '' }))),
        h('tbody', {}, rows.map((text) => {
          const b = h('button', { type: 'button', class: 'sm', text: 'Delete', 'aria-label': 'Delete: ' + text });
          b.addEventListener('click', () => del(text, b));
          return h('tr', {}, h('td', { class: 'joke-text', text }), h('td', { class: 'joke-act' }, b));
        })));
      main = h('div', { class: 'tablewrap' + (JOKES.loading ? ' busy' : '') }, table);
    } else if (d && d.error && !JOKES.loading) {
      main = h('div', { class: 'banner bad', role: 'alert' }, h('b', { text: 'jokes.json can\u2019t be read. ' }),
        'It looks like it was edited by hand and has a mistake (' + d.error + '). Until it is fixed or removed, !joke tells nothing and nothing here changes it, so your jokes are safe. Removing the file starts again from the built-in jokes.');
    } else if (d && !JOKES.loading) {
      main = JOKES.q
        ? emptyState('No jokes match', 'Nothing in the list contains that.', h('button', { type: 'button', text: 'Clear search', onclick: () => { q.value = ''; search(); } }))
        : emptyState('No jokes', 'Add one above, or put back the jokes OpenBot ships with.', restoreBtn());
    } else main = JOKES.loading ? h('p', { class: 'muted', role: 'status', text: 'Loading jokes…' }) : null;
    const unused = d && d.unused ? h('p', { class: 'banner warn', text: plural(d.unused, 'entry', 'entries') + ' in jokes.json ' + (d.unused === 1 ? 'is' : 'are') + ' not used: too long, starting with !, or not text. ' + (d.unused === 1 ? 'It stays' : 'They stay') + ' in the file; fix or remove them there.' }) : null;
    body.replaceChildren(...[
      unused,
      JOKES.err ? h('div', { class: 'banner bad row', role: 'alert' }, h('span', { class: 'grow', text: JOKES.err }), h('button', { type: 'button', class: 'sm', text: 'Retry', onclick: load })) : null,
      main,
      paged && rows.length ? h('div', { class: 'row end' }, ...pagerBtns(d, to)) : null].filter(Boolean));
    if (table) makeSortable(table, 'jokes', { server: sortBy, initial: JOKES.sort === 'text' ? { col: 0, dir: JOKES.desc ? 'desc' : 'asc' } : undefined });
  };
  const restoreBtn = () => {
    const b = h('button', { type: 'button', text: 'Restore the built-in jokes' });
    b.addEventListener('click', async () => {
      if (!(await confirmDialog({ title: 'Restore the built-in jokes?', body: h('p', { text: 'Puts back every joke OpenBot ships with that is missing from the list, including ones you deleted. Jokes you added stay.' }), confirm: 'Restore' }))) return;
      const r = await busyWhile(b, runAction('jokes_restore', {}, { readOnly: true }));
      const res = r && r.result;
      if (!res || !res.ok) { toast('Not restored: ' + ((res && res.error) || 'the bot did not answer'), true); return; }
      toast(res.restored ? 'Put back ' + res.restored.toLocaleString() + ' jokes.' : 'Nothing to put back: every built-in joke is in the list.');
      load();
    });
    return b;
  };
  paint();
  load();

  return { wide: true, el: h('div', { class: 'stack' },
    card('!joke', { desc: 'Answers with a random joke from the list below. None repeats until every joke has been told.',
      more: ['Where the jokes are kept', 'In jokes.json in the bot\'s data folder, next to the settings. The first time, it is filled with the jokes OpenBot ships with. Updates keep your edits: jokes you added stay, jokes you deleted stay deleted, and only jokes new in that version are added. Changes here take effect at once and need no Save.'] },
      h('div', { class: 'row' }, addCmd, cmdNote),
      h('div', { class: 'row' }, tryBtn, h('span', { class: 'hint', text: 'Shows one here. Sends nothing.' })), tryOut),
    card('Add a joke', { desc: 'One line, at most ' + JOKE_MAX + ' bytes. Shorter jokes take fewer packets: about 60 bytes fit in one.' },
      addIn, h('div', { class: 'row' }, addBtn, addCount), addMsg),
    card('Jokes', { actions: restoreBtn() },
      h('div', { class: 'row' }, h('div', { class: 'grow' }, q), h('button', { type: 'button', text: 'Refresh', onclick: load })),
      h('div', { class: 'row' }, summary, h('span', { class: 'grow' }), topPager),
      body)) };
}
