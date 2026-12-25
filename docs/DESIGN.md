# OpenBot: design

This is the reference for anyone changing OpenBot, people and AI agents alike.
It says what OpenBot is for, what it must never do, how it treats the shared
air, and what its security properties are, so a reviewer can check a change
against it. It describes the code as it is in 2.16.1. Where something is
planned rather than done, it says so.

Shapes (`config.json`, the `_cmd` mailbox, `runtime.json`) are in
[CONTRACT.md](CONTRACT.md). Setup and day-to-day use are in
[SETUP.md](SETUP.md). What leaves the repeater is in
[ATTRIBUTION.md](ATTRIBUTION.md).

## What OpenBot is, and is not

OpenBot is a MeshCore command bot that runs as an openHop Repeater plugin
(`openhop.openbot`). It joins the mesh as its own companion node on the
repeater, answers `!commands` on channels and in DMs, announces NOAA weather
alerts, coordinates with other OpenBots on `#openbot`, and gives the operator
a web console. It runs entirely on the repeater, with no server of its own.

It is **not**:

- a chat bridge, logger or archive. It keeps no message text by default;
- a way to talk on Public. It never originates traffic there;
- an official warning system. Weather alerts are best effort;
- a repeater feature. It reaches the radio only as a companion client, like
  a phone app does, and changes nothing in openHop's own routing;
- a remote-control channel. Nothing a mesh user sends changes its config.
  Admins listed in config skip rate limits; they gain no other powers.

## Architecture

```
openHop admin UI origin
  plugin page (ui/, admin session) ──GET/POST /api/plugins/settings──▶ config.json
        │                          ◀──GET /api/plugins/runtime──────── runtime.json
        │  Connect: /api/create_identity, /api/delete_identity (openHop's API)
        ▼
config.json ──mtime poll, 2 s──▶ openhop-openbot service ──write ~5 s──▶ runtime.json
                                   │   ▲
              companion TCP (127.0.0.1:<port>, frame protocol) │   │ frames, messages
                                   ▼   │
                           openHop companion identity ── radio ── mesh
service ──AF_UNIX JSON──▶ plugin-manager.sock     (self-update only)
service ──HTTPS──▶ GitHub, NWS, Open-Meteo, Nominatim, CelesTrak, CoreScope,
                   link shortener, webhooks       (only when a feature needs it)
```

- **Service** (`openhop_openbot/`). `main.py:_run` builds one `Hub` (`hub.py`)
  and stops it on SIGTERM. The hub owns the companion session
  (`mesh/companion.py`), the transmit queue (`mesh/txqueue.py`), and loops for
  config, runtime, announcements, adverts, the `#openbot` status, weather
  alerts, update checks, CoreScope and webhooks. Command matching, scope and
  rendering are in `engine/bot.py:Engine`, which never transmits; it runs in a
  worker thread so a slow lookup never blocks the radio.
- **Page** (`ui/`). Plain JavaScript, no build step, no CDN. openHop serves it
  from its own origin to a signed-in admin. It reads and writes config and
  reads runtime through openHop's settings and runtime endpoints, and calls
  openHop's identity API to create the bot's companion (**Connect**).
- **`config.json`** (plugin data dir). openHop rewrites it whole on every
  save. `config.py:load` merges it over `config.default.json`, runs the
  one-time upgrades and validates it. Validation reports problems and skips
  bad entries; it never stops the bot.
- **The `_cmd` mailbox.** The page saves config with a `_cmd` object
  (`{id, action, args}`). When the file changes, `Hub._run_mailbox` runs it
  through `Hub.execute` and puts the result in `runtime.mailbox`. Ids are
  remembered in memory (the last 50), so an id runs once per process.
- **`runtime.json`**: everything the page shows, written atomically
  (`hub.py:atomic_write_json`) on change and every 5 s.
- **`openbot.db`**: SQLite (WAL, `secure_delete=ON`, `store.py`): roster,
  message counts, usage, transmissions, cooldowns, bans, discovery, peers.
- **State files** in the data dir: `config_backups/` (`backups.py`),
  `corescope_regions.json`, `nws_zones.json`, `notify_state.json`,
  `jokes.json`, and `updates/` (a downloaded release wheel).
- **Companion link.** A TCP connection to one of openHop's companion
  identities, normally `127.0.0.1:<port>` created by **Connect** with
  `bind_address: 127.0.0.1`. A companion takes one client, so the bot gets its
  own. openHop holds the identity key; the bot asks the companion to sign
  (`CompanionClient.sign`) and never reads the key.

## Hard limits (what OpenBot must never do)

Each limit names where it is enforced and the test that covers it. A change
that breaks one needs a design change here first.

1. **Nothing the bot originates goes out on Public (slot 0) or a protected
   channel.** Announcements, alerts, notifications and manual sends to such a
   channel are refused at queue time. (The `#openbot` status goes only to the
   slot named `#openbot`, `Hub._openbot_slot`.) Enforced:
   `hub.py:Hub._may_send` and `Hub._put_text`; config validation disables such
   targets (`config.py:validate`, `_validate_notify`, `_validate_weather`,
   `_validate_moderation`). Tests: `tests/test_send_gate.py`,
   `tests/test_alerts_hub.py`.
2. **A command reply never answers on a channel in
   `scope.protected_channels`** (`["Public"]` by default). Enforced:
   `engine/bot.py:Engine.scope_check`. Test: `tests/test_engine.py`
   (`test_protected_channel_always_wins`). This is a setting: see the
   threat table.
3. **Every built-in command ships off, except `!openbots`.** A new install
   answers nothing until the operator switches commands on, and a built-in
   added by an upgrade arrives off. Configs with no `commands` list, or saved
   before 2.0, keep the pre-2.4.0 rule (`config.py:load`, `OFF_BEFORE_2_4`).
   Enforced: `config.default.json`,
   `config.py:offer_new_commands`. Test: `tests/test_commands_default_off.py`.
4. **`!openbots` answers only on the hashtag channel `#openbot`, never in a
   DM**, whatever its own settings say. Enforced: `Engine.commands`,
   `Engine.scope_check`. Test: `tests/test_commands_default_off.py`.
5. **Every text and status frame goes through one queue that enforces the
   gap, the per-minute cap, quiet air and the hourly airtime budget; a frame
   over the budget is dropped, never sent late.** Enforced:
   `mesh/txqueue.py:TxQueue.run`, `mesh/etiquette.py:Etiquette.clear`. Tests:
   `tests/test_txqueue.py`, `tests/test_etiquette.py`. Adverts are the
   exception (see [Airtime](#airtime-and-the-mesh)).
6. **A restart does not reset the airtime budget.** The last hour of
   `tx_log` is loaded at start. Enforced: `Hub._load_budget`. Test:
   `tests/test_etiquette.py` (`test_load_spent_counts_unknown_airtime_as_one_second`).
7. **Nothing other OpenBots report can raise this bot above its own
   `limits.tx_airtime_s_per_hour`.** Enforced: `Etiquette.budget`. Test:
   `tests/test_etiquette.py`
   (`test_a_bot_borrows_what_its_peers_left_up_to_its_own_cap`).
8. **A long reply goes out whole or not at all, and part 1 is charged for
   every part.** Enforced: `Hub._put_text`, `Hub._on_tx_result`,
   `Hub._job_airtime_s`. Test: `tests/test_long_replies.py`.
9. **A yielding reply stands down when another node answers the requester
   first.** Enforced: `Etiquette.clear`, `mesh/etiquette.py:command_yields`.
   Test: `tests/test_etiquette.py`.
10. **Joining `#openbot` never overwrites a channel slot, and slot 0 is never
    written.** Enforced: `Hub._join_channels`, `Hub._provision_channels`;
    `config.py:validate` allows slots 1-39 only. Test: `tests/test_join.py`.
11. **Turned off (`active: false`), the bot queues nothing and cancels what was
    waiting.** That includes notifications held for quiet hours: turning off
    discards them, none is held while off, and none saved before a restart is
    restored into a bot that starts off. Enforced: `Hub._put_text`,
    `Hub._turn_off`, `Hub._send_status`, `Hub._scheduled_advert`,
    `Hub.notify`, `Hub.flush_held`. Tests: `tests/test_connect.py`,
    `tests/test_scheduled_adverts.py`, `tests/test_notify_hub.py`. The page's manual **Advert** button is
    the one exception.
12. **Message text is not stored unless the operator sets
    `privacy.message_text_days`** (default 0), **and text decrypted by channel
    discovery is never stored.** Enforced: `store.py:Store.record_msg`,
    `Store.set_text_retention`; `mesh/discovery.py:_decrypts` returns only
    true or false. Tests: `tests/test_privacy_retention.py`,
    `tests/test_discovery.py` (it has no canary test for the plaintext).
13. **No telemetry: the service makes no request unless a feature that needs
    it is on, or someone used a command that needs it.** Enforced per feature:
    `Hub._update_due`, `Hub._build_services` (CoreScope only when
    `corescope.enabled`), `Hub._alerts_configured`, the built-ins. Test:
    `tests/test_autoupdate_hub.py` (`test_off_by_default_and_the_check_runs_when_on`)
    covers GitHub only. Opening the page is an exception (see Data).
14. **The service uses no openHop API token and no admin login.** It reaches
    openHop only through the companion port, its own data dir, `state.json`
    and the plugin-manager socket. Enforced: by absence (no token code in
    `openhop_openbot/`). Test: none.
15. **The page never renders service or mesh text as HTML.** Elements are
    built with `ui/js/core.js:h` (and `svg()` in `ui/js/tabs/usage.js`), which
    add text as text nodes or `textContent`. There is no `innerHTML` in `ui/`.
    Test: none (review with `grep -rn innerHTML ui/`).
16. **Only a verified `#openbot` status is used**: its Ed25519 signature must
    check against the key inside it, it must be dated within the last day (at
    most 10 minutes ahead), it must not be this bot's own, and it must arrive
    on the `#openbot` slot. Enforced: `mesh/beacon.py:decode`,
    `engine/peers.py:Peers.accept`, `Hub._on_channel_data`. Test:
    `tests/test_peers.py`.
17. **Self-update installs only a checked release wheel.** See
    [Self-update](#self-update) for exactly what is checked. Enforced:
    `services/github.py:latest_release`, `services/selfupdate.py:fetch_verified`,
    `Hub._auto_update_due`, `Hub.execute` (`update_now`). Tests:
    `tests/test_selfupdate.py`, `tests/test_autoupdate_hub.py`,
    `tests/test_update_now.py`.

## Airtime and the mesh

Every repeater sends a flood on again, so a reply costs the mesh far more than
the bot's own transmission. The rules below run just before each frame goes
out. Defaults are from `config.default.json`, `mesh/etiquette.py:LIMITS` and
`engine/parts.py:LIMITS`; [SETUP.md](SETUP.md#airtime-limits) explains them
for operators.

| Rule | Default | Where |
|---|---|---|
| Gap between frames | `tx_gap_s` 2.5 s | `TxQueue.run` |
| Frames per minute | `tx_max_per_min` 8 | `TxQueue.run` |
| Queue depth; a frame not sent within 60 s of its due time is dropped | 24 | `txqueue.MAX_DEPTH`, `MAX_AGE_S` |
| Quiet air: wait until nothing is heard for `quiet_s`, at most `quiet_max_s` | 2 s, 15 s | `Etiquette.clear` |
| Hourly airtime budget, from estimated time on air | `tx_airtime_s_per_hour` 36 s (1%) | `Etiquette.budget` |
| Shared budget for OpenBots within 10 hops | `mesh_bot_airtime_s_per_hour` 120 s | `engine/peers.py:share` |
| Busy-mesh floor | `congestion_floor` 0 | `mesh/congestion.py:curve` |
| Packet size; longer text goes as numbered parts | 160 bytes, 4 parts, 10 s apart | `engine/parts.py:split` |

**Budget.** `Etiquette.budget` is
`min(own cap, max(fair share, borrowable)) × congestion factor`. Every sent
frame is charged at its estimated airtime (`Hub._record_tx`, via
`mesh/airtime.py`); with the radio settings unknown, a frame counts 1 s. A
frame that would go over is dropped and logged.

**Congestion.** `mesh/congestion.py:ChannelLoad` adds up the airtime of every
frame the radio hears over 10 minutes. Up to 10% busy the bot uses its whole
budget; from 30% it uses `congestion_floor` of it; in between, a straight
line. With the default floor of 0, the bot stops sending on a busy mesh.
Every OpenBot hearing the same mesh backs off together, with no messages.

**Sharing and votes.** Each OpenBot puts its airtime, budget and two votes
(shared budget and floor) in its signed `#openbot` status. Peers within 10
hops with a status in the last 6.5 hours share the budget: each gets an equal
share and may borrow what the others left. A status older than 90 minutes
counts as its bot having used its whole share. The settings in force are the
lower median of the votes (`engine/peers.py:agreed`). A shared budget of 0
opts out. When a neighbour reports over half its budget used, this bot waits
up to twice as long for quiet air and before yielding (`Etiquette.set_load`).

**The status itself** goes through the queue like any frame: at start (if the
last was over an hour ago), every 6 hours, hourly while busy, and within 10
minutes of a vote change (`engine/peers.py:Peers.status_due`). It is channel
data, which chat apps don't show.

**One bot answers.** Commands whose answer is the same from any bot yield;
those that depend on this bot (`OWN_VIEW` in `mesh/etiquette.py`: `!path`,
`!ping`, `!me` and others) don't. A yielding reply waits
`min(hops, 6) × yield_hop_s` plus up to `yield_jitter_s` of jitter, and is
dropped if anyone posts `@[requester]` on that channel first. DMs never yield.

**Per sender.** `Engine.handle` applies, in order: bans (regex on the name,
or an automatic ban), scope, a per-sender gap (`user_cooldown_s` 5 s), the
command's own cooldown (10-60 s in the shipped commands), and a cap of
`user_max_requests` 8 answers per `user_window_s` 600 s. Limits follow the
sender across channels: a channel sender by name, a DM sender by key
(`Engine.identity`). Automatic bans (off by default) count refusals by the
cap only.

**Multi-part replies.** Part 1 is charged for every part. If any part is not
sent, the rest are cancelled. For 10 minutes the requester can send `n/N` to
get a part again, at most once a minute per part (`Hub._maybe_resend`).

**Adverts** do not go through the queue. A scheduled advert (flood every 24 h
by default, `adverts`) is sent only if it fits the budget
(`Hub._scheduled_advert`); the manual **Advert** action sends at once
(`Hub._send_advert`). Both are charged to the budget afterwards.

**Weather alerts** go out as one line each, at most `max_per_hour` 4, and an
alert another OpenBot announced first is not repeated (`Hub._alert_heard`).

## Threat model

### Assets

- **The repeater account.** The service runs unsandboxed as openHop's user,
  like every plugin. Code that runs as OpenBot can do anything openHop can.
- **The companion identity key.** It signs the bot's messages and its
  `#openbot` status. openHop holds it.
- **The admin session on the page's origin.** The page is same-origin with
  openHop's admin UI, so script running in it is an admin.
- **People's positions and messages.** The roster keeps advertised
  positions; the bot hears the text of every channel it has a key for.
- **Airtime**, shared by everyone on the mesh.

### Trust boundaries

- **Mesh input is hostile.** Names, text, adverts and positions are typed by
  anyone. A channel sender is only a name, which anyone can copy.
- **The page** trusts the admin's session and nothing else. Data from the
  service and the mesh is text, never markup.
- **Outbound services** (NWS, Open-Meteo, Nominatim, CelesTrak, CoreScope,
  shorteners, webhooks) return untrusted data; replies are built from parsed
  fields, not passed through.
- **Other OpenBots.** A verified status proves only that the holder of that
  key sent it. Anyone can make a key.
- **GitHub** is trusted to serve this repository's releases. That trust is
  the whole of self-update's authenticity.

### Threats

| Threat | Mitigation today | Residual risk |
|---|---|---|
| A bug or setting makes the bot talk on Public | Hard limits 1 and 2 | Replies on Public are refused only while `Public` is in `scope.protected_channels`. An operator can remove it on the Channels page; a command whose channels (or `scope.channels`) cover Public can then answer there. |
| Command flood drains airtime | Queue, budget and per-sender limits (Hard limit 5) | Limits are per name on channels: rotating names gets around them. The queue and budget still cap total airtime. |
| A sender uses an admin's name | `Engine.is_admin` gives a channel admin no powers | A copied admin name skips cooldowns and the cap on channels. DMs match by key. |
| Script injection into the page | `ui/js/core.js:h` sets text, no `innerHTML`; links checked (`updates.js:safeUrl`); nothing loaded from other sites | No Content-Security-Policy before 2.17.0. `h()` sets any attribute name it is given; only its callers keep `on*`, `style` and `href` safe. |
| Admin token leaks from the page | The page uses the session cookie where it can | `ui/js/core.js:getToken` reads a token from a `?token=` URL parameter, and `saveToken` keeps it in `localStorage` and `sessionStorage`. The page's own sign-in form also saves its token to `localStorage`. A URL token lands in browser history and possibly logs; a stored one outlives the session and any script on the origin can read it. |
| Forged or Sybil `#openbot` statuses | Hard limit 16; peers only within 10 hops share; a stale status counts as full use; votes take the median | Anyone can mint keys and send valid statuses. Enough of them can vote the floor to 100% (no congestion back-off, still within this bot's own cap) or shrink this bot's share to near nothing. A fake peer can also claim a newer version and trigger a notice. |
| Spoofed weather alert lines suppress real ones | A line counts only from a sender whose name matches a verified OpenBot seen in the last 6.5 h | Names are not authenticated: anyone posting as that name on the alerts channel can suppress an alert. |
| A malicious release is installed | Hard limit 17; auto-update off by default | Checksums prove integrity, not authenticity (see Self-update). Whoever can publish a release in the repository gets code execution on every bot with auto-update on, at the next check. |
| Hostile input drives outbound requests | Commands are off by default; cooldowns; Nominatim at most 1 a second; caches | A `!wx` place or `!sat` name typed on the mesh is sent to that service. |
| Etiquette bug silences or unleashes the bot | Tests on every rule | It fails open: an exception in `Etiquette.clear` sends anyway (`TxQueue._clear`), and a broken congestion hook counts as an idle channel. The queue's gap and per-minute cap still apply. |
| Adverts outside the queue | Scheduled adverts check the budget first | Adverts skip quiet air. The manual Advert action skips the budget and the off switch. |
| A stale `_cmd` runs again | Ids remembered per process; the page makes a fresh id per click | Ids are in memory only, with no age limit, and actions take any args. A `_cmd` id kept in config can run again after a restart. On-disk ids come in 2.17.0. |
| Stopping hangs past openHop's 5 s | SIGTERM handler; atomic `runtime.json`; SQLite WAL | No exit watchdog before 2.17.0: a worker thread blocked on the network delays exit, and openHop then kills the process. |
| Secrets in config | Problems never print secrets; webhook URLs never logged | Private channel secrets, webhook URLs and the shortener key sit in `config.json` and in `config_backups/` (up to 30 days). Any admin and any plugin can read them. |
| Local processes use the bot's identity | The companion binds to 127.0.0.1 | The companion port has no authentication: any local process can connect when the bot isn't. |
| openHop's error text reaches the page | Short messages for most errors | `services/selfupdate.py:PluginManager.call` puts openHop's error text into `runtime.update.auto_state.error`. |

Three items are being added on parallel branches. From 2.17.0 the page
carries a Content-Security-Policy, the service has a shutdown watchdog, and
mailbox ids are kept on disk. Until those ship, the rows above stand.

## Self-update

Two paths install a new version. openHop's own updater (the page calls
`/api/plugins/update`) is openHop's code and its checks. OpenBot's updater
(`updates.auto`, off by default, and **Update now** when openHop can't offer
an update) is this:

1. The repository comes from openHop's `state.json` next to the data dir,
   checked against an `owner/name` pattern, else
   `texasmesh/openhop-openbot-plugin` (`services/github.py:repository`).
2. `latest_release` lists the 30 newest releases from `api.github.com`
   (2 MiB cap), skips drafts, pre-releases (including `edge`) and releases
   with no `.whl`, and takes the highest version. The bot installs it only
   if it is strictly newer than the running version.
3. `fetch_verified` requires an asset named
   `openhop_openbot_plugin-*-py3-none-any.whl`, with its URL and every
   redirect's final host on `github.com`, `objects.githubusercontent.com` or
   `release-assets.githubusercontent.com`, at most 20 MiB. Its SHA-256 must
   match GitHub's digest for the asset and the release's `.sha256` (or
   `SHA256SUMS`) file: every one published must match, and at least one must
   exist.
4. The service backs up the config, writes `runtime.json`, asks the plugin
   manager to `install` and then to `restart` (`PluginManager.call`).

**Not verified:** any signature; that the wheel's manifest id and version
match the release; that the wheel's version matches the tag; the openHop
version after install. The checksums come from the same release as the
wheel, so they catch corruption, not a malicious release. There is no delay
after a release is published. A release with an inflated version would block
every real one after it, since the bot never downgrades.

## Data

**Kept on the repeater** (data dir; `store.py` retention constants):

| What | How long |
|---|---|
| Message rows (sender, time, channel, region, hops); text only if `privacy.message_text_days` > 0 | 7 days; text 0 days by default |
| Node roster (name, type, advertised position, last heard, hops, SNR) | 60 days after last heard |
| Usage rows (one per command request), traffic counts, transmissions, nudges | 366 days; requester names `privacy.usage_sender_days` (366 by default) |
| Undecrypted channel samples for discovery | 7 days, at most 8 per hash and 2048 in all |
| Candidate channel names from chat or on air; hourly channel counts; region counts | 30 days |
| Confirmed channel names (name, source, who suggested it, first and last heard) | not pruned |
| Cooldowns; rate-limit hits and strikes; automatic bans | 7 days; 2 days; until the ban ends |
| Other OpenBots' statuses | the newest 500 |
| Config backups (`config_backups/`) | the last 50, and one a day for 30 days |
| `runtime.json`: the last 100 activity entries (command and reply text included), 50 recent nodes, contacts | rewritten every few seconds |

The activity log in `runtime.json` holds the text of commands people sent and
the bot's replies. `message_text_days` does not cover it.

**Leaves the repeater.** No telemetry. The full table of what goes where, and
when, is in [ATTRIBUTION.md](ATTRIBUTION.md#what-leaves-the-repeater). In
short: weather services and CelesTrak when someone uses `!wx`, `!alerts` or
`!sat` or alerts are on; CoreScope and a link shortener when CoreScope is on;
webhooks when the operator adds them; GitHub for update checks. Opening the
page also asks the bot to check GitHub once per load when its last check is
over 6 hours old (`ui/js/updates.js:botAutoCheck`), and the page asks openHop,
which asks GitHub. On the mesh, the signed status on `#openbot`.

## Upgrades and compatibility

An existing install must keep working, with its settings, after any upgrade.

- **Config is merged, never replaced.** `config.py:load` deep-merges the
  saved file over the shipped defaults; lists replace. A new setting needs a
  default in `config.default.json` and in the manifest's `config.defaults`
  (`tests/test_hub.py` checks they match) and in `ui/js/core.js` `DEFAULTS`.
- **One-time upgrades** run once and are recorded in `upgrades_applied`
  (`config.py:apply_upgrades`): `max_packet_bytes_160` (2.14.0: 99 becomes
  160), `dm_switch_2_16` (2.16.0: an off command with `dm: true` gets
  `dm: null`), `mpath_removed_2_18` (2.18.0: commands using `{mpath}` and
  `corescope.mpath_wait_s` are removed) and `notify_per_notice` (the five
  `notify.events` switches become one switch per notification in
  `notify.notices`, each on if its old switch was). The page applies the same rules (`ui/js/core.js:applyUpgrades`).
  A new one needs both, and a test.
- **New built-in commands** are offered once, off, and recorded in
  `commands_offered` (`config.py:offer_new_commands`); one the operator
  deleted stays deleted. A saved config with no command list keeps the
  shipped commands on as they were before 2.4.0.
- **Database.** Tables are created if missing; new columns go in
  `store.py:ADDED_COLUMNS`. Never drop data a feature still reads.
- **Versions.** `X.Y.Z` in `pyproject.toml`, `openhop-plugin.json` and
  `openhop_openbot/__init__.py`, set together by `scripts/set_version.py`.
  CI stamps `+edge.N` on `main` builds (the `edge` pre-release) and refuses a
  tag that doesn't match. Each release gets a CHANGELOG section, which becomes
  its release notes. Use `-rc.N` for builds you install by hand.
- **Requires** openHop Repeater 1.1.4 or newer (`min_repeater_version`).

## How OpenBot meets the openHop plugin facts

The ten rules are in the plugin starter's `docs/GUIDE.md`.

| Rule | How and where | Met |
|---|---|---|
| 1. No SDK, no sandbox | Data dir from `OPENHOP_PLUGIN_DATA` (`config.py:data_dir`), id from `OPENHOP_PLUGIN_ID`. Also reads openHop's `state.json` beside the data dir for the update repository. | Yes |
| 2. Config rewritten whole | The page saves the whole config (`postConfig`); `_cmd` results in `runtime.mailbox`; `runtime.json` written atomically | Partly: ids in memory only (on disk from 2.17.0); the page doesn't wait for a pending `_cmd` before sending another |
| 3. Plugin-manager socket | `services/selfupdate.py:PluginManager`, called from a thread, 30 s timeout (900 s for an install); `OPENHOP_PLUGIN_SOCKET` override | Partly: no fallback for paths over 92 bytes; openHop's error text can reach the page |
| 4. SIGTERM, then SIGKILL | `main.py:_run` stops the hub on SIGTERM; `runtime.json` written before a self-update restart | Partly: no watchdog or `os._exit` before 2.17.0 |
| 5. Same version reinstalls nothing | `scripts/set_version.py`; CI stamps `+edge.N` | Yes |
| 6. Same-origin page | `h()` and `textContent`, no `innerHTML`, nothing from other sites | Partly: no CSP before 2.17.0 |
| 7. API tokens | The service uses none; the page uses the session | Partly: the page reads `?token=` and stores tokens (Threats) |
| 8. Wheel layout | `[tool.setuptools.data-files]` lists `ui/`, `ui/css`, `ui/js`, `ui/js/tabs`; `tests/test_hub.py` checks every file the page loads is packaged | Yes |
| 9. openHop theme | `ui/css/base.css` follows the system's light or dark setting | No: the `openhop_theme` cookie is not read |
| 10. Version ordering | `set_version.py` pattern; `edge` is a pre-release, never offered; updates only to strictly newer | Yes |
