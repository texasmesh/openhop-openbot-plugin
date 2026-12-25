# Changelog

Each release's section here is copied into its GitHub release notes, which
openHop's update card shows before you update. Releases before 2.0.0 are on
the [releases page](https://github.com/texasmesh/openhop-openbot-plugin/releases).

## Unreleased

The Notifications page is rebuilt: every notification has its own switch,
destinations, timing and wording, and there are quiet hours.

### Added

- **Fifteen notifications instead of five switches.** "Something needs
  attention" is now separate notifications for config problems, CoreScope,
  failed sends, the airtime cap, failed updates and the three weather alert
  faults; "A new version is out" is separate from a newer OpenBot nearby and
  an installed update; an automatic ban is separate from an ignored sender.
- **Per-notification destinations.** A destination marked **Default** gets
  every notification that has none of its own. Any notification can go to
  destinations you pick instead, so new channels can go to `#openbot` while
  problems stay on a private channel.
- **Timing and limits you can set.** How long a repeat is held back (10
  minutes to 7 days), an hourly limit per notification, and an hourly limit
  per destination. The overall on-air limit is still the ceiling.
- **Quiet hours.** A daily window, in the node's timezone, when nothing goes
  out on a channel or by DM. Each notification is held until it ends (kept
  across a restart), dropped, or sent anyway. Webhooks deliver throughout.
- **Your own wording** for any notification, with its placeholders and a
  preview. Text can't start with `!` or hold `@[`.
- The page shows where each notification goes and how many were sent.

### Changed

- Automatic bans and ignored senders each have a limit of 2 an hour. They
  shared one of 3 an hour before.
- A channel destination is sent only to the channel with exactly that name.
  `openbot` (a private channel) can no longer fall back to `#openbot` if its
  slot is gone, and `bot` no longer stands for `#bot` in a destination.
- `@[` in a notification (from a sender's name, say) is sent as `@(`, so it
  can't mention anyone.
- `runtime.json`'s `notify` gains `held`, `quiet` and `notices`. A generic
  webhook's `event` is unchanged.

### Fixed

- A hashtag channel and a private channel with the same name (`#openbot` and
  `openbot`) can both be notification destinations. Adding the second was
  refused as "listed twice".

### Upgrade

- Your five switches become one per notification, once: each notification is
  on if the switch that covered it was on, and every destination you had is a
  default one, so the bot sends what it sent before. Nothing to do.
- If you wrote a destination's channel by hand without its `#` (`bot` for
  `#bot`), pick the channel again on the Notifications page. The page has
  always saved the exact name, so destinations added there are unaffected.
- `notify.events` in `config.json` is replaced by `notify.notices`; see
  `docs/CONTRACT.md` if you edit the file by hand or with a script.

## 2.19.1

A docs release: a new page explains how OpenBots work together on the
mesh. Nothing in the bot itself changes.

### Added

- **A page on how OpenBots cooperate.** New `docs/COORDINATION.md`
  explains the signed status on #openbot, the shared airtime budget and its
  vote, how one bot answers, and what a false status can and can't do. It is
  on openbot.party with the other docs.

## 2.19.0

A new `!airtime` command tells the mesh how much airtime the bot is using,
and `!stats` now ends with the same figure. `!airtime` arrives switched off.

### Added

- **`!airtime`.** Answers with how long the bot transmitted in the last hour,
  against its hourly airtime budget, and in the last 24 hours, for example
  `airtime 4.2s of 36s this hour (12%), 38.2s in 24h`. It arrives switched
  off; turn it on from the Commands page. Use `{airtime}` in your own replies.

### Changed

- **`!stats` shows airtime.** Its answer now ends with the bot's airtime in
  the last hour against its budget: `120 nodes / 40 repeaters / 310 msgs 24h /
  airtime 4.2s of 36s 1h`. A command of your own that uses `{stats}` gets the
  longer answer too.
- **Safer release builds.** The build workflow now installs dependencies and
  runs the tests with a read-only token. A separate publish job, which runs no
  project code, is the only one that can create releases.

### Fixed

- **Commands page: the right default for standing down.** For `!channel`,
  `!version` and `!openbots`, the "stand down for another bot's answer" choice
  showed `Default (yes)`; the bot's default for them is no, and it now says
  so. The bot's behaviour is unchanged.

## 2.18.0

`!mpath` is removed, and `!path` now shows about how far your message
travelled. Nothing to set up; see the upgrade note below.

### Removed

- **`!mpath` is gone.** The command, the `{mpath}` template token, the
  **!mpath** card on the CoreScope page and the `corescope.mpath_wait_s`
  setting are removed. `!path` and its CoreScope map link stay.
  - **Upgrade note:** on the first start after updating, the bot removes the
    `!mpath` command and any command of your own whose reply used `{mpath}`
    (it would now send `{mpath}` as text), once. Nothing else in your
    settings changes.

### Changed

- **`!path` shows about how far your message travelled**, for example
  `@[bob] [3h] ~14.2mi 1a2b,6e7f,c8d9`. It uses positions this node has heard
  in adverts, so it needs no network request. Pick miles or kilometres with
  **Units for distances** on the Node page. It shows `~` only when the whole
  route is measured; when your position, a relay's or the bot's own is
  unknown it shows `>` (at least that far).

### Fixed

- **`{pathnames}` no longer passes a partly measured route off as the whole
  trip.** When every relay had a position but the requester or the bot did
  not, it showed `~` for a distance missing that leg. It now shows `>`.

## 2.17.2

Two fixes on the weather alerts page. Nothing to set up.

### Fixed

- **Weather alert areas typed into `config.json` as plain codes now show up.**
  A list such as `"zones": ["COC013"]` worked for the bot, but the page showed
  blank rows and refused to save anything. The page now reads them as areas.
- **The "find your zone code" link works again.** alerts.weather.gov is gone;
  the page now links to weather.gov's lists of county codes and forecast zone
  codes.

## 2.17.1

Fixes for seven bugs found by new tests. Nothing to set up.

### Fixed

- **`!wx` always answers.** A short or partial Open-Meteo response (a missing
  day, an odd value) used to drop the reply. Now the forecast leaves out what
  it can't read.
- **The bot reconnects quickly after a repeater restart.** The wait between
  reconnects grew with every restart, so after a few it was 30 seconds each
  time. A connection that stayed up for 30 seconds now resets it.
- **A send no longer takes most late replies as its answer.** A reply of
  another kind (such as channel details) that arrived after an earlier command
  gave up could be read as the result of the next channel message or DM. A late
  OK or error from an earlier command still can't be told apart from the send's
  own.
- **Channel names with accents or emoji aren't cut mid-character** when they
  are longer than the companion's 32 bytes.
- **A config with a section of the wrong type still loads.** An announcement
  that isn't an object, or `node`, `scope`, `corescope`, `channels`,
  `commands` or `announcements` of the wrong type, is now reported on the
  page and replaced by the default, instead of the whole config being refused.

## 2.17.0

OpenBot now meets the project's plugin standards. Nothing changes in how the
bot behaves on the mesh.

### Changed

- **The page follows your openHop theme.** All 10 of openHop's themes (light,
  dark, midnight, cyberpunk, dracula, nord, forest, synthwave, hacker,
  amoled), instead of your computer's light/dark setting. Switch themes in
  openHop and the page follows when you come back to its tab.
- **The About page is built from the release.** Its software list comes from
  the release's software bill of materials, so it can't drift. It also shows
  the license texts and a disclaimer.
- **What leaves the repeater, now complete** (About page and
  `docs/ATTRIBUTION.md`): webhooks are listed (Discord, Slack and generic
  JSON: which events and what text), and so is the update check the page
  makes when you open it more than 6 hours after the last one.

### Security

- The page has a strict Content-Security-Policy: it runs only OpenBot's own
  files, with no inline script or style, and can't submit forms or load
  anything from other sites.
- A page command (Send advert, Update now, and the rest) never runs twice,
  even across a restart: its id is saved to disk before it runs.
- When openHop stops the plugin, a stop that stalls on a slow network call
  now ends cleanly within 3 seconds instead of being killed at 5.
- CI checks that every file of the page is in the wheel, and release tags no
  longer reach shell commands directly.

### Docs

- New `docs/DESIGN.md`: what OpenBot must never do (17 hard limits, each with
  the code that enforces it and its test), the airtime rules, and the threat
  model.
- Corrected to match the code: Public is protected by default (it's on the
  protected channels list, which you can change, but shouldn't); old configs
  keep the pre-2.4.0 command defaults; adverts skip the send queue; message
  text is kept for at most 7 days.
- New `AGENTS.md` for AI coding agents, and the project's
  [contributing guide](https://github.com/texasmesh/.github/blob/main/CONTRIBUTING.md).

## 2.16.1

The repository moved to github.com/texasmesh; links, the update check's
default repository and the User-Agents now point there. GitHub redirects the
old addresses, so nothing breaks either way. No change to how the bot works.

### Docs

- New **Commands** page (`docs/COMMANDS.md`): every built-in command, its
  arguments and cooldown, where commands answer, and the limits on senders.
- The NOAA weather alerts section moved out of SETUP.md into its own page,
  `docs/WEATHER_ALERTS.md`. SETUP.md keeps a short pointer.
- `docs/site.json` lists the pages published on openbot.party, and CI runs
  `scripts/check_site_docs.py` to check them.
- The Commands page covers 2.16.0's per-command **Channels** and **DMs**
  switches.

## 2.16.0

### Added

- **A DMs switch for every command.** Each row on the **Commands** page now
  has two switches: **Channels** and **DMs**. A command can answer direct
  messages while it stays off on channels, for example `!wx` for people who
  DM the bot without it filling a busy channel. The **Direct messages** menu
  in the command's card sets the same thing, and **Default** goes back to
  following the channel switch and the **Answer direct messages** setting on
  **Regions & scope**.
- `!help` lists the commands that answer where it was asked: in a DM, the
  DM-only ones too; on a channel, not them.

### Changed

- **Upgrade note:** in config, `"dm": true` on a command now answers DMs even
  when `"enabled"` is `false`. Before, it did nothing on a command switched
  off. So that nothing switched off starts answering, a command that is off
  with `"dm": true` gets `"dm": null` once, on upgrade.
- To silence a command completely, switch off both **Channels** and **DMs**.
  A command whose **Direct messages** is set to **Yes** keeps answering DMs
  when you switch its channels off.

## 2.15.0

### Added

- **Scheduled adverts,** so people can add the bot as a contact and DM it.
  The **Adverts** card on the **Node** page sets whole mesh (flood),
  neighbours (zero-hop) or off, and how often: every 6 to 168 hours.
  - **Upgrade note:** this is **on by default**. After updating, the bot sends
    a flood advert within a minute or so, unless it sent an advert in the last
    24 hours, then one every 24 hours. Set it to **Off** to keep advertising by
    hand only.
  - The time of the last advert is stored, so restarting the bot never sends
    an extra one. Pressing an advert button restarts the timer (a neighbours
    advert only restarts a neighbours schedule).
  - Adverts go straight to the radio, as the buttons' do: they don't wait for
    quiet air. One the radio refuses or doesn't confirm is tried again 10
    minutes later.
  - Scheduled adverts count against the airtime budget and wait while it is
    used up, and none go out while the bot is turned off.
- **Keep requester names for** (Moderation page, `privacy.usage_sender_days`,
  0-366 days): how long the usage records keep who used each command. After
  that the name is removed and the rest of the row stays, so the Usage charts
  keep their counts; Top requesters leaves those rows out. The default, 366,
  keeps names as long as before. Scope nudge records follow it too, but keep a
  name as long as the longest nudge window needs it.

## 2.14.0

### Changed

- **Replies go out in packets of up to 160 bytes, not 99.** The 99 bytes
  counted the whole packet (node name, scope bytes and encryption padding),
  which left about 66 bytes of text, so a `!path` reply over a long route
  went out as three parts. At 160 there is room for about 130 bytes of text,
  so most replies fit in one packet: one flood instead of several.
  - **Upgrade note:** a bot whose **Largest packet** setting (Advanced tab,
    `limits.max_packet_bytes`) is exactly 99, the old default, moves to 160
    once. Any other size you chose is kept. Set it back to 99 afterwards and
    it stays 99. Smaller packets get through a busy mesh more often, but
    split replies into more parts.

## 2.13.1

### Fixed

- The Updates card no longer tells you to avoid the update button on
  openHop's Plugins page: that page only updates plugins from openHop's own
  catalogue, so it never offers OpenBot an update. The card now just says
  that it ignores openHop's offer of an older version.

## 2.13.0

### Fixed

- **Updates past 2.9.0 show up, and no downgrade is offered.** openHop 1.1.5
  compares version numbers as text when Python's `packaging` library is
  missing (its image doesn't have it), so a bot on 2.12.0 was offered 2.9.0
  as an "update", and a bot on 2.9.0 was never offered anything newer.
  - The Updates card and the notice above every page now only offer a
    version that really is newer.
  - When openHop offers nothing newer, the card asks OpenBot, which compares
    numbers. If GitHub has a newer release, **Update now** uses OpenBot's own
    updater (SHA-256 checked, installed through openHop), and the card says
    why.
  - A bot on 2.9.0 to 2.12.0 needs one update to 2.13.0 by another route:
    switch on **Install new releases automatically** on the Updates card (it
    compares numbers), then switch it off again if you like.

## 2.12.0

### Added

- **OpenBots page.** A new page under Monitor shows every OpenBot heard on
  #openbot in the last 7 days, with this bot in the first row to compare:
  version (older or newer than yours), on, off or quiet (no status for over
  6½ hours), uptime, distance and a map link, hops, whether it shares the
  airtime budget with this bot and its vote, airtime, replies and drops.
  Tiles at the top count them. The Channels page now links to it.

## 2.11.0

### Added

- **Jokes: `!joke`.** Answers with a random joke from a list of about 1000
  clean ones, a few of them about MeshCore and radio. None repeats until
  every joke has been told. Off by default, like every command.
  - The new **Jokes** page (under Replies) lists and searches them, adds your
    own, deletes ones you don't like, and can restore the built-in ones.
    Changes take effect at once, with no Save.
  - The list is kept in `jokes.json` in the bot's data folder, so updates
    never overwrite your edits: what you add stays, and what you delete
    stays deleted. Jokes added in later versions are merged in once.

## 2.10.0

### Added

- **Weather alerts: an optional event list.** Under **Only these events** on
  the Weather page, tick the NWS events to announce, such as Freeze Warning,
  Winter Weather Advisory or Air Quality Alert. When the list is set, only
  those events are announced, whatever their severity, so you can have a few
  Moderate advisories without every Moderate alert. Left empty (the default),
  the severity boxes decide as before. `!alerts` then says "selected alerts".
  Config key: `weather.alerts.events`.

## 2.9.0

- **Sortable tables.** Every table on the page sorts: click a column heading, and again to reverse it. On a phone, use the **Sort by** menu above the table. The order and keyboard focus stay put while the page refreshes. Nodes is sorted by the bot across all pages, as before, and now has the phone menu too. Tables you edit (aliases, channel slots, API rows) keep the order you gave them.
- Releases now include a CycloneDX software bill of materials (`sbom.cdx.json`).

## 2.8.0

### Added

- **Satellite passes: `!sat`.** `!sat iss`, `!sat so-50 Karlsruhe` or
  `!sat 25544` answers with the next pass of a satellite in one packet:
  `ISS for you: Wed 04:06 SSW>NE 35° 11m` (when it rises in this node's
  timezone, where it rises and sets, how high it climbs, how long it is up;
  `vis` when you can see it by eye). Off by default, like every command.
  - For the place given, else the sender's advertised position, else this
    node. Geostationary satellites get where to point instead.
  - Built-in short names for the ISS, Tiangong, Hubble and active amateur
    satellites (SO-50, AO-7, FO-29, RS-44, IO-117 and more), any NORAD number,
    and your own short names on the new **Satellites** page, which also has
    the lowest peak (10° by default), the look-ahead (48 h), a **Try it** box
    that sends nothing, and the orbit data cached so far.
  - Passes are worked out on the node with SGP4 from CelesTrak's orbital
    elements: free, no key, fetched once a day per satellite asked about.
    Only the satellite's number goes to CelesTrak, never anyone's position.
  - New dependency: `sgp4` (MIT), installed with the update.

## 2.7.0

### Added

- **NOAA weather alerts (US only).** On the **Weather** page, the new card
  **NOAA weather alerts (US only)** announces National Weather Service alerts
  for the counties and forecast zones you pick, on one channel, as a short
  line that fits one packet: `WX: Flood Warning, Williamson, TX, until Tue 9:30
  AM [A3F9]`. Off by default, and nothing is sent until a channel and an area
  are set. **Best effort only, not an official warning system: use NOAA
  Weather Radio or Wireless Emergency Alerts.**
  - **Find areas in my mesh** suggests zones from this bot's position (if
    ticked) and up to 25 places where nodes advertised a position in the last
    30 days, or add a code by hand. The lookups are kept for 30 days in
    `data/nws_zones.json`.
  - Tick which severities to announce (Extreme and Severe by default) and set
    **At most, per hour** (`weather.alerts.max_per_hour`, 1-12, default 4;
    the last one each hour is kept for Severe and Extreme).
  - Each alert is announced once, with its updates counted as the same alert,
    and announced once more if it becomes Extreme. Alerts more than 30 minutes
    old when first seen, and everything active when you turn it on, are not
    announced.
  - OpenBots share one announcement: they check weather.gov at the same
    moments, each waits 5 to 35 seconds, and stays quiet if it hears another
    OpenBot (by the name in its signed #openbot status) announce the same
    alert. Each silenced alert is shown on the page with who announced it.
  - The bot checks weather.gov every 3 minutes (10 after a failure). It
    notifies you (**Something needs attention**) when a Severe or Extreme
    alert was not sent (at most hourly), after three failed checks in a row,
    and when its clock is more than 5 minutes off weather.gov's.
  - **Check now** shows what is active and what would be announced, and sends
    nothing. `weather.contact`, if set, is also added to the User-Agent sent to
    weather.gov.
  - What is sent to weather.gov is in
    [ATTRIBUTION.md](docs/ATTRIBUTION.md#what-leaves-the-repeater).
- **`!alerts`** (off, like every command; doesn't yield; 60 s cooldown) lists
  the active alerts in your areas from the last check, refreshing it when it is
  over 5 minutes old. When the last good check is over 10 minutes old it says
  `alerts unavailable since HH:MM` instead of "no active alerts". The reply
  token is `{alerts}`.

### Fixed

- **Nothing is sent to Public or a protected channel except command replies.**
  Announcements and notifications are now refused at send time on Public (slot
  0) and on any channel in `scope.protected_channels`; replies, their
  follow-ups and nudges keep their own scope rules.
- **An announcement to a number or a protected channel is disabled** when the
  config is loaded, with a config problem on the page, instead of being sent.

## 2.6.0

### Changed

- **New installs go quiet on a congested mesh.** **Least budget on a busy
  mesh** (`limits.congestion_floor`) now defaults to 0: when 30% or more of
  the channel is in use, a new bot stops sending until it calms down, instead
  of keeping a quarter of its budget. It still uses less as the channel passes
  10%.
- **New installs share 120 s an hour** with the OpenBots within 10 hops
  (**Shared with nearby OpenBots**, `limits.mesh_bot_airtime_s_per_hour`, was
  72 s). With the range at 10 hops, more bots share one budget, so 72 s left
  each one little. Each bot is still capped by its own **Airtime per hour**.
- **Your settings are kept.** A config saved from the plugin page already holds
  both values, so an existing bot keeps what it has; only a new install, or a
  config that has never stored them, gets the new defaults. Both are still a
  vote among nearby OpenBots.
- The plugin's description on openHop's **Plugins** page now says that it
  coordinates airtime with other OpenBots and backs off when the mesh is busy.

## 2.5.1

### Fixed

- **Update now works after installing from a wheel or through openCatalog.**
  openHop doesn't record where a plugin came from when it's installed that
  way, so its updater showed **Unavailable** and asked for a hand edit of
  `state.json`. The page now hands the update to OpenBot itself: it downloads
  the release from GitHub, checks its SHA-256 against the one published with
  it, installs it through openHop and restarts. **Check again** works the same
  way. Only one update runs at a time, and never an older version.
- **Choosing the channels each command answers on is easy to find again.**
  Each command now has a checkbox for every channel the bot is on, at the top
  of its settings, and every row in the list says where it answers ("on #bot,
  #lhtx", or "on the bot's channels" when none are ticked).

## 2.5.0

### Changed

- **OpenBot no longer keeps message text by default.** A new setting,
  **Keep message text for** on the **Moderation** page (`privacy.message_text_days`,
  0-30 days, default 0), decides how long the words people say are kept. Each
  message is still counted as its sender, time, channel, region and hops, for 7
  days as before, so `!me`, `!stats`, top senders and the usage charts keep
  working. Only `{lastmsg}` needs the text; at 0 it answers "this bot doesn't
  keep message text".
- **Upgrading deletes the message text already stored,** because the default is
  0. Message counts are kept. To keep text, set the number of days; this
  can't bring back what was deleted. Lowering the setting later erases older
  text at once, and the database zeroes the deleted bytes on disk.
- **Channel discovery is unchanged and still keeps encrypted samples:** up to
  2048 packets of channel traffic it couldn't decrypt, for up to 7 days, so a
  channel name suggested later can be confirmed. They are encrypted, but a
  hashtag channel's key comes from its public name. The text of anything
  decrypted is never kept.

### Added

- **Operator notifications to a webhook:** Discord, Slack or any service that
  takes a JSON POST. HTTPS only, no credentials in the address, and the address
  is never logged or shown in status. Sent in the background (10 second
  timeout, no redirects, a queue of 50, at most 30 an hour per webhook), using
  no airtime, not counted in **At most, per hour**, and delivered even while the
  bot is turned off. Discord mentions are disabled and Slack text is escaped.
  `runtime.json` lists each webhook's sent, failed and dropped counts and last
  error under `notify.webhooks`.

### Fixed

- **An advert is counted once.** Relayed copies of the same advert were each
  counted; now it is counted by the advertiser's own timestamp. Counts already
  stored are not rewritten.

## 2.4.0

### Changed

- **Commands start off on a new install.** An operator switches on the ones
  they want on the **Commands** page, so a new bot doesn't start answering on
  its own.
- **Your on/off choices are kept** through upgrades and restarts. A built-in
  command that is new in an upgrade arrives off, so an upgrade never switches
  on something you didn't choose. Existing installs keep the commands they have.
- **`!openbots` is always on, and only on #openbot,** where OpenBots find each
  other. Its switch on the Commands page is locked.
- **`!about` links to https://openbot.party** instead of the repository.

## 2.3.1

### Changed

- **OpenBots within 10 hops share the airtime budget and vote on it** (was 3).
  A flood carries a bot's reply well past 3 hops, so bots further apart still
  compete for the same air. With more bots sharing, each one's guaranteed share
  is smaller, but it can still use what the others leave, up to its own
  **Airtime per hour**.

## 2.3.0

OpenBots nearby now agree on how they share the air.

### Added

- **The shared-budget settings are a vote.** Each OpenBot sends its **Shared
  with nearby OpenBots** and **Least budget on a busy mesh** settings in its
  signed #openbot status. The OpenBots within 3 hops use the median of the votes
  (the stricter middle one for an even count: with two bots the stricter
  setting wins; with three or more, one very strict or very loose operator
  can't set the rule for everyone). Each bot's own **Airtime per hour**
  still caps it. A bot set to 0 doesn't share: it neither votes nor follows.
- A bot sends its status within 10 minutes of its operator changing a vote.
- The **Channels** page shows each OpenBot's vote (**Shares**) and the
  settings in force; the Overview says when the vote changed your budget.
  `runtime.json` gains `tx.mesh_in_force_s`, `floor_in_force` and `voters`, and
  each peer's `mesh_budget_s` and `floor`.

### Changed

- 2.2.0 OpenBots still read the new status; they just don't vote.

## 2.2.0

OpenBots now coordinate airtime, so a busy mesh, or an area with several bots,
gets less bot traffic. Neither rule sends anything extra.

### Added

- **A busy mesh shrinks the budget.** The bot measures how much of the last 10
  minutes the channel was in use, from everything its radio hears. Above 10%
  busy it uses less of its hourly budget, down to a quarter at 30% or more
  (**Least budget on a busy mesh**, `limits.congestion_floor`; 0 stops it
  sending while the mesh is that busy). Every OpenBot hearing the same mesh
  backs off together.
- **One budget shared between OpenBots nearby.** OpenBots within 3 hops split
  72 s per hour (**Shared with nearby OpenBots**,
  `limits.mesh_bot_airtime_s_per_hour`; 0 turns it off). Each is always allowed
  an equal share and may use what the others left, from their signed #openbot
  status, up to its own **Airtime per hour**. Out-of-date statuses count
  against the bot, never for it.
- The Overview's airtime card measures against the budget in force now and
  says why it is lower ("Budget 36 s → 18 s: the mesh is 24% busy, 3 OpenBots
  share 72 s"). The airtime-cap notification says the same.

### Changed

- A bot using more than its share of the shared budget sends its #openbot
  status hourly, so the others see what it used.
- With the defaults, a bot whose **Airtime per hour** is set above 72 s is
  held to 72 s unless it turns sharing off.

## 2.1.0

A redesigned plugin page, built to be easier to use. The bot itself is
unchanged: settings and data are kept, and nothing behaves differently on the
air.

### Changed

- **New layout:** a sidebar grouped by what you come to do (Monitor, Replies,
  Mesh, Safety, Services, System), with a one-line description on every page.
  On a phone the sidebar becomes a menu.
- **Find a setting** (Ctrl+K, or ⌘K on a Mac) jumps to any page or setting.
- **Saving:** a bar appears at the bottom only when something is unsaved. It
  says which pages have changes, and lists any problems with a link to the
  page that has each one. The pages with changes are also marked in the
  sidebar.
- **Overview** (was Status) opens with the bot's state in plain words and one
  Turn off / Turn on button. Its counters have readable names, airtime is a
  bar, and the latest activity and where requests come from are on the same
  page. Settings the bot skipped as unusable are now shown here.
- **Node & companion** holds the bot's name, position, companion (Rotate key,
  Remove) and updates.
- **Commands:** switch a command on or off from the list, and filter the list.
  Each command has **Insert a value** under its reply, and **Try it** to see
  the answer as it would look on air. ID, cooldown, aliases and yielding are
  under **More options**.
- **Channels** now has every channel setting: the channels on the radio
  (**Write to the radio** reports each slot in words), where the bot answers,
  Also join, and the channels heard nearby, which have an **Add to radio**
  button. **Regions & scope** keeps regions, distance and direct messages.
- **Activity:** search, filter by kind, pause the list while you read it. A
  reply shows under the request it answers.
- **Usage** shows one view at a time: requests, what the bot sent, or channel
  traffic.
- **Nodes:** names with their key underneath, a map link, and one block per
  node on a phone.
- The settings pages use on/off switches and show units beside numbers. Long
  explanations are behind "How this works".
- Confirmations open inside the page instead of the browser's pop-up.
  Deleting a command, an announcement or a channel slot can be undone from the
  message that follows.
- Results from the bot (tests, writing channels, test notifications) are
  plain sentences instead of raw data.

## 2.0.0

A bigger release: the bot is more careful on the air, sends long replies in
small packets, finds the channels active nearby, sets itself up from the
plugin page, and can update itself. The page is reorganised.

### Upgrade notes

Settings and data are kept. Behaviour that changes on its own after updating:

- **Replies go out in packets of at most 99 bytes.** Anything longer is sent
  as numbered parts (`@[bob] 1/3 …`, `2/3 …`), 10 s apart. Set
  `limits.max_packet_bytes` (64-255) to change it.
- **The bot waits for quiet air** (2 s with nothing heard, at most 15 s) and
  keeps an **hourly airtime budget** of 36 s (a 1% duty cycle). A frame that
  would go over it is dropped.
- **Some commands now yield to other bots:** `!wx`, `!help` and your own
  commands wait a moment per hop and stand down when another node answers the
  same person first. `!path`, `!ping` and the other answers that depend on
  this bot never yield. Each command has a **Yield to other bots** setting.
- **The bot joins `#openbot`** in a free channel slot (it never overwrites a
  slot) and shares a small signed status there every 6 hours. Remove it from
  **Also join** on the Scope & Regions tab to stay out.
- **New commands are added to your config once:** `!version`, `!channel`
  (hashtag channels nearby) and `!openbots` (only answers on #openbot).
  Delete any you don't want; they won't come back.
- **Channel names respect the `#`:** `#openbot` in a command's channels, or as
  a notification target, no longer matches a private channel called
  `openbot`. A name without `#` still matches both.

### Added

- **Careful sending:** quiet air, yielding to the nearest bot, and the
  hourly airtime budget (kept across restarts), with an Airtime card on Status.
- **Long replies in packet-sized parts,** all parts or none; anyone who
  missed one can send `2/3` (or `2 of 3`) within 10 minutes to get it again.
  Built-ins fill the parts: `!help` lists every command and `!path` keeps
  every hop. Links are never split across parts.
- **Channel discovery:** the bot confirms which hashtag channels are active
  nearby by decrypting packets it hears (no message text is kept), trying
  names from common ones, your regions, CoreScope's channel list, `#tags` in
  chat and `!channel add #name`. `!channel` lists the 5 busiest; admins can
  hide one by DM. A **Channels** tab and a `channels` notification.
- **OpenBots on #openbot** share a signed status (version, uptime, airtime,
  load) as channel data that chat apps don't show. Each bot lists the others
  (page, `!openbots`), slows down when its neighbours are busy, and tells you
  when a neighbour runs a newer version.
- **One-click companion setup** on Status: **Connect** creates the bot's
  companion (no keygen, no `config.yaml`, no restart), plus **Turn off**,
  **Rotate key** (a new identity without restarting openHop) and **Remove**.
  The bot follows a changed companion address without a restart.
- **Turn off** stops everything going out at once, queued replies included,
  while the bot keeps listening.
- **Admins** (Moderation tab) skip cooldowns and per-sender limits: by key in
  DMs, by name on channels.
- **Config backups** on every change and before an automatic update (the last
  50, plus one a day for 30 days), with Restore and Download on the Advanced
  tab.
- **Optional automatic updates** (off by default): the bot downloads a new
  release, checks its SHA-256 against GitHub's digest and the release's
  checksum file, then installs it. The update button works as before.
- **Nodes tab:** search every node the bot knows, sort by any column, page
  through them; positions link to OpenStreetMap.
- **About tab** and `docs/ATTRIBUTION.md`: licenses, data sources (Open-Meteo,
  OpenStreetMap/Nominatim) and exactly what leaves the repeater.
- New commands `!version`, `!channel`, `!openbots`; new built-ins
  `{channels}` and `{openbots}`.
- New built-in commands now reach configs saved before they existed.
- A new logo.

### Changed

- **The plugin page has a grouped sidebar** (Monitor, Replies, Mesh, Safety,
  System) instead of 14 tabs in a row, and a section menu on phones. Banners
  line up with the cards.
- A **Node** tab holds the bot's name, position, timezone and companion
  settings; Weather has only weather settings.
- Status merges the two companion cards and lays out the rest more evenly.
- The send queue holds 24 messages (was 12); a late part of a long reply is
  never dropped as stale.

### Fixed

- A custom shortener that answers one path segment deeper
  (`https://short.example/s/<code>`) was rejected, so every `!path` fell back
  to the long link.
- A notification for a private channel could go to a hashtag channel with the
  same name (`openbot` sent to `#openbot`). Sends now pick the exact name and
  refuse to guess when two slots fit.
- A command limited to `#name` also answered on a private channel `name`.
