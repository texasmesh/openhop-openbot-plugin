'use strict';
// ---------------------------------------------------------------- updates
// openHop's plugin manager does the work. GET /api/plugins/updates asks GitHub for
// the latest full release (never a pre-release) of the repository recorded in the
// plugin's state.json and compares versions (as text when Python's `packaging` is missing:
// see botMode and openhopWrong, so its answer is checked here). POST
// /api/plugins/update downloads that release's wheel, stops the bot, installs it
// and starts it again; settings and data are kept.
let upd = { state: 'idle', info: null, error: '', at: 0 }; // idle | checking | ok | error
let run = null; // {phase: installing | restarting | done | failed, target, started, error}

/* Bot mode: the bot updates itself, and availability comes from rt.update, which the bot
 * keeps current. Either openHop does not know the repository (wheel or openCatalog
 * install), or openHop's answer is wrong: openHop without Python's `packaging` compares
 * versions as text, so it takes 2.9.0 for newer than 2.12.0 and offers nothing (openHop
 * 1.1.5). Then the bot's own check, which compares numbers, finds the newer release. */
const botUpd = () => (rt && rt.update) || {};
const noV = (v) => String(v || '').replace(/^v/, '');
const botLatest = () => noV(botUpd().latest) || null;
const botAvailable = () => !!botUpd().available && !!botLatest();
/* openHop compares versions as text: it offers as an update a version that is older than
 * the one running (openHop 1.1.5's signature; a stale cache never does that). */
const openhopTextCompare = () => !!(upd.info || {}).updateAvailable && !!upd.info.latestVersion
  && cmpVer(upd.info.latestVersion, runningVersion()) < 0;
const openhopWrong = () => upd.state === 'ok' && !!(upd.info || {}).repository && !updAvailable()
  && botAvailable() && cmpVer(botLatest(), runningVersion()) > 0
  && (!(upd.info || {}).latestVersion || cmpVer(botLatest(), upd.info.latestVersion) > 0);
const botMode = () => upd.state === 'ok' && (!(upd.info || {}).repository || openhopWrong());
/* The bot's own update in progress for a version newer than the one running: its auto_state, or null. */
function botBusy() {
  const a = botUpd().auto_state;
  if (!a || !['downloading', 'installing', 'restarting'].includes(a.state) || !a.version) return null;
  return cmpVer(a.version, rt && rt.version) > 0 ? a : null;
}
let botChecking = false;
let botAutoChecked = false;   // once per page load
const BOT_CHECK_EVERY_S = 6 * 3600;
/* The bot only asks GitHub on its own when automatic updates or update notices are on,
 * so the page asks it once per load when its answer is old or missing: in bot mode, and
 * whenever openHop offers nothing (openHop may be wrong; see botMode). */
function botAutoCheck() {
  if (botAutoChecked || upd.state !== 'ok' || updAvailable() || isDirty() || updRunning()) return;
  const at = Number(botUpd().checked_at) || 0;
  if (at && Date.now() / 1000 - at < BOT_CHECK_EVERY_S) return;
  botAutoChecked = true;
  botCheck(true);
}

const updRunning = () => !!run && run.phase !== 'failed';
/* openHop's offer, only when it really is newer: openHop 1.1.5 compares versions as text
 * and offers 2.9.0 to a bot on 2.12.0 (a downgrade) as an update. */
const updAvailable = () => upd.state === 'ok' && !!upd.info && !!upd.info.updateAvailable && !!upd.info.latestVersion
  && cmpVer(upd.info.latestVersion, runningVersion()) > 0;
const safeUrl = (u) => (typeof u === 'string' && /^https:\/\/github\.com\//.test(u) ? u : null);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const runningVersion = () => (rt && rt.version) || (upd.info && upd.info.installedVersion) || null;

/* -1 / 0 / 1 for X.Y.Z[+local] strings; a +local build sorts above its base, as in pip. */
function cmpVer(a, b) {
  const parse = (v) => { const [base, local] = String(v || '').replace(/^v/, '').split('+'); return [base.split(/[.-]/).map((x) => parseInt(x, 10) || 0), !!local]; };
  const [x, xl] = parse(a), [y, yl] = parse(b);
  for (let i = 0; i < Math.max(x.length, y.length); i++) {
    if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0) ? 1 : -1;
  }
  return xl === yl ? 0 : xl ? 1 : -1;
}

/* Rebuild el only when sig changes, so buttons are not swapped out under the pointer. */
function paint(el, sig, build) {
  if (el._sig === sig) return;
  el._sig = sig;
  build();
}

function updRedraw() {
  chrome();
  if ((curTab === 'status' || curTab === 'node') && view && view.refresh) view.refresh();
}

async function checkUpdates(force) {
  if (updRunning()) return;
  upd = { ...upd, state: 'checking' };
  updRedraw();
  try {
    const r = await api('GET', API_UPDATES + '?id=' + encodeURIComponent(PLUGIN_ID) + (force ? '&refresh=1' : ''));
    upd = { state: 'ok', info: r, error: '', at: Date.now() / 1000 };
    botAutoCheck();
  } catch (e) {
    upd = { state: e.auth ? 'idle' : 'error', info: null, error: e.message, status: e.status || 0, at: Date.now() / 1000 };
  }
  updRedraw();
}

async function startUpdate() {
  if (!updAvailable() || updRunning()) return;
  if (isDirty()) { toast('Save or revert your edits first: the page reloads after the update.', true); return; }
  const target = upd.info.latestVersion;
  if (cmpVer(target, runningVersion()) <= 0) { toast('Not updating: ' + target + ' is not newer than ' + runningVersion() + '.', true); return; }
  if (!(await confirmDialog({ title: 'Update OpenBot from ' + (runningVersion() || '?') + ' to ' + target + '?', confirm: 'Update now', body: 'openHop downloads the release from GitHub, stops the bot, installs it and starts it again. '
    + 'The bot does not answer commands for about a minute. Settings and data are kept.' }))) return;
  run = { phase: 'installing', target, started: Date.now() / 1000 };
  updRedraw();
  let lost = false;
  try {
    await api('POST', API_UPDATE, { id: PLUGIN_ID, version: target });
  } catch (e) {
    if (e.auth) { run = null; updRedraw(); return; }
    // A gateway timeout or dropped connection does not stop the install: keep watching the bot.
    lost = !!e.network || e.status === 502 || e.status === 504 || e.outcome === 'unknown';
    if (!lost) { run = { phase: 'failed', target, error: e.message }; updRedraw(); return; }
  }
  run.phase = 'restarting';
  updRedraw();
  const deadline = Date.now() + (lost ? 15 * 60 : 3 * 60) * 1000;
  while (Date.now() < deadline) {
    await sleep(2000);
    await fetchRuntime();
    if (rtState === 'ok' && rt.version === target && !stale()) {
      run.phase = 'done';
      updRedraw();
      await sleep(1000);
      location.reload(); // the page itself ships in the new release
      return;
    }
    chrome();
  }
  run = { phase: 'failed', target, error: 'the bot has not reported version ' + target + ' yet. Check the plugin log on the Plugins page.' };
  updRedraw();
}

async function startBotUpdate(version) {
  version = noV(version);
  if (!version || updRunning()) return;
  if (isDirty()) { toast('Save or revert your edits first: the page reloads after the update.', true); return; }
  if (!(await confirmDialog({ title: 'Update OpenBot from ' + (runningVersion() || '?') + ' to ' + version + '?', confirm: 'Update now', body: 'OpenBot downloads v' + version + ' from GitHub, '
    + 'checks its SHA-256 against the one published with the release, installs it through openHop and restarts. It\'s off the air for about a minute.' }))) return;
  run = { phase: 'installing', target: version, started: Date.now() / 1000, bot: true };
  updRedraw();
  const fail = (error) => { run = { phase: 'failed', target: version, error, bot: true }; updRedraw(); };
  const before = JSON.stringify(botUpd().auto_state || null); // a failure left over from an earlier try is not this one's
  const sent = await runAction('update_now', { version }, { timeout: 30000 });
  if (!sent || !sent.result) return fail('The bot didn\'t answer. Check that it\'s running.');
  if (sent.result.ok === false) return fail(sent.result.error || 'The bot refused the update.');
  const since = Number(sent.result.at) || 0;   // this attempt's start, from the bot
  const mine = (a) => (since ? Number(a.at) >= since : JSON.stringify(a) !== before);
  updRedraw();
  // openHop may take up to 15 minutes to install on a Pi: wait while the bot reports
  // progress for this version, up to 20 minutes in all.
  const started = Date.now(), quiet = 10 * 60 * 1000, cap = 20 * 60 * 1000;
  while (Date.now() - started < cap) {
    const a0 = botUpd().auto_state;
    const working = a0 && noV(a0.version) === version && ['downloading', 'installing', 'restarting'].includes(a0.state);
    if (!working && Date.now() - started > quiet) break;
    await sleep(2000);
    await fetchRuntime();
    if (rtState === 'ok' && rt.version === version && !stale()) {
      run.phase = 'done';
      updRedraw();
      await sleep(1000);
      location.reload(); // the page itself ships in the new release
      return;
    }
    const a = botUpd().auto_state;
    if (a && a.version && noV(a.version) === version) {
      if (a.state === 'failed' && mine(a)) return fail(a.error || 'the update failed');
      if (a.state === 'downloading' || a.state === 'installing') run.phase = 'installing';
      if (a.state === 'restarting') run.phase = 'restarting';
    }
    updRedraw();
  }
  fail('the bot has not reported version ' + version + ' yet. Check the plugin log on the Plugins page.');
}

async function botCheck(quiet) {
  if (botChecking || updRunning()) return;
  botChecking = true;
  updRedraw();
  const r = await runAction('update_check', {}, { timeout: 30000 });
  botChecking = false;
  const res = r && r.result;
  if (res && res.ok !== false && res.update && rt) rt.update = res.update;
  else if (r && !quiet) toast(res ? 'Update check failed: ' + (res.error || 'unknown error') : 'The bot didn\'t answer. Check that it\'s running.', true);
  upd = { ...upd, at: Date.now() / 1000 };
  updRedraw();
}

/* One-line notice above every tab: an update is available, running, or failed. */
function updNotice() {
  const n = $('#update');
  const secs = run && run.started ? Math.round(Date.now() / 1000 - run.started) : 0;
  const i = upd.info || {};
  const bot = botMode();
  const avail = bot ? botAvailable() : updAvailable();
  const latestV = bot ? botLatest() : i.latestVersion;
  const sig = JSON.stringify([run && run.phase, run && run.error, avail && latestV, runningVersion(), run && run.phase !== 'failed' ? secs : 0]);
  paint(n, sig, () => {
    const show = (cls, ...kids) => { n.className = 'banner update ' + cls; n.replaceChildren(...kids); n.hidden = false; };
    const elapsed = h('span', { class: 'muted', 'aria-hidden': 'true', text: ' (' + secs + ' s)' });
    if (run && run.phase === 'installing') return show('busy', h('b', { text: 'Updating to ' + run.target + '.' }), run.bot ? ' OpenBot is downloading the release, checking its SHA-256 and installing it; the bot is offline meanwhile.' : ' openHop is downloading and installing the release; the bot is offline meanwhile.', elapsed);
    if (run && run.phase === 'restarting') return show('busy', h('b', { text: 'Updating to ' + run.target + '.' }), ' Waiting for the bot to start the new version.', elapsed);
    if (run && run.phase === 'done') return show('ok', h('b', { text: 'Updated to ' + run.target + '.' }), ' Reloading the page.');
    if (run && run.phase === 'failed') {
      const run0bot = !!run.bot;
      return show('bad', h('span', {}, h('b', { text: 'Update to ' + run.target + ' failed: ' }), run.error),
        h('button', { type: 'button', class: 'sm', text: 'Try again', onclick: () => { const t = run.target; run = null; if (run0bot) startBotUpdate(t); else startUpdate(); } }),
        h('button', { type: 'button', class: 'sm', text: 'Dismiss', onclick: () => { run = null; updRedraw(); } }));
    }
    if (avail && !(bot && botBusy())) {
      const url = safeUrl(bot ? botUpd().url : i.releaseUrl);
      return show('', h('span', {}, h('b', { text: 'OpenBot ' + latestV + ' is available' }), ' (running ' + (runningVersion() || '?') + ').'),
        url ? h('a', { href: url, target: '_blank', rel: 'noopener', text: 'Release notes' }) : null,
        h('button', { type: 'button', class: 'sm primary', text: 'Update now', onclick: () => (bot ? startBotUpdate(latestV) : startUpdate()) }));
    }
    n.hidden = true;
    n.replaceChildren();
  });
}

/* The update state in a word or two, for a pill: [text, pill kind]. */
function updSummary() {
  if (updRunning()) return ['Updating', 'warn'];
  if (upd.state === 'error') return ['Check failed', 'bad'];
  if (botMode()) {
    const b = botBusy();
    if (b) return ['Updating v' + noV(b.version), 'warn'];
    if (botAvailable()) return ['Update available', 'warn'];
    return botUpd().latest ? ['Up to date', 'ok'] : ['Not checked yet', ''];
  }
  if (updAvailable()) return ['Update available', 'warn'];
  if (upd.state === 'ok' && (upd.info || {}).latestVersion) return ['Up to date', 'ok'];
  if (upd.state === 'ok') return ['No releases', ''];
  return ['Checking', ''];
}

const OPENHOP_TEXT = 'This openHop compares version numbers as text, so 2.9.0 looks newer than 2.12.0 and it offers an older version as an update. This page ignores that offer. ';
const AUTO_ON = 'The bot checks GitHub every 6 hours. A new release is downloaded, its SHA-256 checked against the checksums GitHub publishes, and only then installed and restarted. Save to apply.';
const AUTO_OFF = 'Off: you update with the button. On: the bot installs new releases itself, after checking their SHA-256.';

/* Node & companion: the Updates card. */
function updCard(box) {
  const i = upd.info || {};
  const running = runningVersion();
  const ast = (rt && rt.update && rt.update.auto_state) || null;
  const bot = botMode();
  const sig = JSON.stringify([upd, run && run.phase, running, ast, bot && botUpd(), botChecking]);
  paint(box, sig, () => {
    const bu = botUpd(), bl = botLatest();
    // openHop's latest can be wrong (see botMode): the bot's own, when newer, is the true one
    const latest = bot || (bl && i.latestVersion && cmpVer(bl, i.latestVersion) > 0) ? (bl ? 'v' + bl : null)
      : i.latestVersion ? (i.releaseTag || 'v' + i.latestVersion) : null;
    const url = safeUrl(bot ? bu.url : i.releaseUrl);
    const avail = bot ? botAvailable() : updAvailable();
    const checking = bot ? botChecking : upd.state === 'checking';
    const [stText, stKind] = updSummary();
    let hint = null, notes = null;
    if (updRunning()) { /* the notice above the page says how far it got */ }
    else if (upd.state === 'error') {
      hint = /not in catalogue/i.test(upd.error || '')
        ? 'openHop treats this plugin as a catalogue install, but OpenBot is not in its catalogue. This happens after '
          + 'a one-click update when state.json has no "source". Set "source": "local" in the plugin\'s state.json '
          + '(see "Updating" in docs/SETUP.md), then check again.'
        : upd.status === 404
          ? 'GitHub did not find the repository or its releases. openHop asks GitHub without signing in, so a private '
            + 'repository looks the same as a missing one: update checks and one-click updates need a public repository.'
          : 'Could not check for updates: ' + upd.error + '.';
    }
    else if (bot && openhopWrong()) {
      hint = 'openHop says ' + (i.latestVersion ? 'v' + i.latestVersion + ' is the latest' : 'there is no update') + ', but GitHub has v' + bl + '. '
        + (openhopTextCompare() ? OPENHOP_TEXT : 'openHop\'s answer is out of date. ')
        + 'OpenBot updates itself instead: it downloads the release from GitHub, checks its SHA-256 and installs it through openHop.';
    } else if (bot) {
      hint = 'Installed from a wheel or through openCatalog, so openHop doesn\'t know where OpenBot comes from. OpenBot updates itself instead: '
        + 'it downloads the release from GitHub, checks its SHA-256 and installs it through openHop.'
        + (bu.error ? ' Last check failed: ' + bu.error + '.' : '');
    } else if (updAvailable()) {
      if (i.releaseNotes) notes = h('div', { class: 'stack tight' }, h('h3', { text: 'What\'s new in ' + latest }), h('pre', { class: 'notes', text: i.releaseNotes }));
    } else if (upd.state === 'ok' && i.latestVersion) {
      if (running && cmpVer(running, i.latestVersion) > 0) {
        hint = bl && cmpVer(bl, running) <= 0
          ? 'Up to date: GitHub\'s latest is v' + bl + '. openHop reports v' + i.latestVersion + '. '
            + (openhopTextCompare() ? OPENHOP_TEXT + 'OpenBot offers its updates here instead.' : 'Its answer is out of date and will catch up.')
          : 'Running ' + running + ', newer than the latest release ' + latest + '.';
      }
    } else if (upd.state === 'ok') hint = 'The repository has no published release yet.';
    // the hint follows the switch at once; rebuilding here would move the switch under the pointer
    const autoHint = h('span', { text: cfg.updates.auto === true ? AUTO_ON : AUTO_OFF });
    const auto = switchIn(null, cfg.updates, 'auto', { aria: 'Install new releases automatically',
      onchange: () => { autoHint.textContent = cfg.updates.auto === true ? AUTO_ON : AUTO_OFF; } });
    box.replaceChildren(card('Updates', { actions: pill(stText, stKind) },
      kv([['Running', running ? 'v' + running : null], ['Latest release', latest], ['Checked', bot ? (bu.checked_at ? clock(bu.checked_at) : null) : upd.at ? clock(upd.at) : null]]),
      hint ? h('p', { class: 'hint', text: hint }) : null,
      notes,
      h('div', { class: 'row' },
        avail && !updRunning() && !(bot && botBusy()) ? h('button', { type: 'button', class: 'primary', text: 'Update to v' + (bot ? bl : i.latestVersion), onclick: () => (bot ? startBotUpdate(bl) : startUpdate()) }) : null,
        url ? h('a', { href: url, target: '_blank', rel: 'noopener', text: 'Release notes' }) : null,
        h('span', { class: 'grow' }),
        h('button', { type: 'button', text: checking ? 'Checking…' : 'Check again', disabled: checking || updRunning(), onclick: () => (bot ? botCheck() : checkUpdates(true)) })),
      h('div', { class: 'upd-auto' }, setting('Install new releases automatically', autoHint, auto, { auto: true })),
      ast ? h('p', { class: 'small ' + (ast.state === 'failed' ? 'bad' : 'muted'), text: 'Update to v' + ast.version + ': ' + ast.state + (ast.error ? ' (' + ast.error + ')' : '') + (ast.at ? ', ' + ago(ast.at) : '') }) : null));
  });
}
