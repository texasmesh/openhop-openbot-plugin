# Plugin contract: config, mailbox, runtime

openHop's plugin manager gives a plugin two files in its data directory
(`$OPENHOP_PLUGIN_DATA`, normally
`/var/lib/openhop_repeater/plugins/openhop.openbot/data/`):

| File | Written by | Read by | API |
|---|---|---|---|
| `config.json` | the web UI (`POST /api/plugins/settings`) or the operator | the bot, re-read within 2 s of any change | `GET/POST /api/plugins/settings?id=openhop.openbot` |
| `runtime.json` | the bot only, every few seconds and on change | the web UI | `GET /api/plugins/runtime?id=openhop.openbot` |

The bot never writes `config.json`, so a save from the UI can never race the
bot. Everything the bot wants to tell the UI goes in `runtime.json`.

## config.json

The shipped `config.default.json` is the complete schema. A saved config is
deep-merged over it, so a partial config is valid. Lists replace, they do
not merge.

### Automatic updates

```json
"updates": {"auto": false}
```

On, the bot checks GitHub for a newer full release every 6 hours (1 hour
after a failure), downloads its wheel, checks its SHA-256 against GitHub's
asset digest and the release's `.whl.sha256` (every one published must match,
at least one must exist), and only then installs it and restarts through
openHop's plugin-manager socket. One try per version, again an hour after a
failure, which also sends an `update_failed` notification. Off (the default),
nothing installs on its own: an update needs **Update now** on the page,
which uses openHop's updater, or, when openHop can't offer the update, the
`update_now` action, which runs the same download, SHA-256 check and install
as automatic updates.

### Companion and on/off

```json
"companion": {"host": "127.0.0.1", "port": 5001}, "active": true
```

A changed `host` or `port` takes effect within seconds: the bot drops its
session and connects to the new address, with no restart. `active: false`
turns the bot off: everything queued or waiting to go out is cancelled
(`tx_log` outcome `dropped`), and from then on it answers nothing and sends
nothing (replies, unscoped replies, announcements, notifications, the `send`
action), while it keeps listening, counting and discovering channels.

`setup` belongs to the page's Companion card on Node & companion (Connect, Rotate key,
Remove, which call openHop's identity API with the operator's sign-in); the
bot ignores it: `{"retired": [{"port": 5003, "at": 1731170000}],
"remove_failed": null | {"name", "port", "error", "at"}}`. `retired` are
ports of companions removed since openHop last started (openHop keeps them
until it restarts), never reused before then.

### Backups

Every time the bot loads a changed `config.json`, and right before an
automatic update installs, it keeps a copy in `data/config_backups/` (the
file as saved, without `_cmd`), with the bot version and the top-level keys
that changed (commands as `+id` / `-id`). It keeps the last 50 and the newest
copy of each day for 30 days. The `backups` and `backup_get` actions read
them; the page's Restore loads one into the form (keeping the current
`companion` and `setup`) to review and save.

### Joining channels

```json
"join": ["#openbot"]
```

Hashtag channels the bot joins without a fixed slot. On every connect, after
writing `channels`, the bot reads every slot back; each `join` name goes in
the slot that already holds it, or else the first slot the radio reports
empty. A slot that holds something else, or doesn't answer, is never
written. With no empty slot the channel is skipped and an `error` activity
says so. `#openbot` is joined by default (a config saved without `join` gets
it); `[]` joins nothing.

**OpenBots on #openbot.** OpenBots on the channel named `#openbot` share a
signed status, as MeshCore channel data (`GRP_DATA`, data type `0x4F42`):
chat apps show channel data nowhere, so people on #openbot see nothing, but
nothing is hidden either. Anyone can read, check or send one:

| Offset | Size | Field |
|---|---|---|
| 0 | 1 | protocol, `1` |
| 1 | 1 | type, `1` = status |
| 2 | 4 | unix time (little-endian, as all integers) |
| 6 | 32 | the sender's MeshCore public key |
| 38 | 1 | flags: bit 0 = turned on |
| 39 | 1 | version length *n* (at most 24), then *n* bytes of ASCII version |
| 40+*n* | 4 | uptime, seconds |
| | 2 | airtime used in the last hour, tenths of a second |
| | 2 | hourly airtime budget, seconds |
| | 2 | replies sent in 24 h |
| | 2 | frames dropped or failed in 24 h |
| | 2 | vote for the shared budget, seconds an hour; `0` = doesn't share (2.3.0+) |
| | 1 | vote for the busy-mesh floor, percent (2.3.0+) |
| | | (later versions may add fields here; readers ignore them) |
| end − 64 | 64 | Ed25519 signature over every byte before it |

The companion signs it with the bot's own identity key (MeshCore
`CMD_SIGN_*`; the private key stays in openHop). A bot accepts a status only
if the signature verifies against the key inside it, its time is within the
last 24 hours and at most 10 minutes ahead, and the key isn't its own. The
name shown is the one in that key's advert, when the radio heard one (else
the key's first 8 hex digits).

A bot sends its status after connecting (unless it sent one in the last
hour), every 6 hours, when its own airtime passes half its budget or its fair
share of the shared budget (at most hourly), and within 10 minutes of its
operator changing either vote (`limits.mesh_bot_airtime_s_per_hour`,
`limits.congestion_floor`). A status counts as sent once it went out. From
what it hears it:

- lists the other OpenBots (page, `runtime.openbots`, and `!openbots`, the
  default `openbots` command that answers only on #openbot: `openbots:
  AspenMeadowBot 2.0.0 (me), ZeBot 2.0.0`, statuses from the last 7 days);
- backs off when a neighbour that reported in the last 3 hours used over half
  its budget: quiet air and the wait before yielding replies grow up to 2x
  (at a full budget);
- tells the operator (`update` event), once per version, when a neighbour runs
  a newer OpenBot;
- uses the median of its own votes and those of the OpenBots it shares with
  (within 10 hops, a status in the last 6½ hours, voting more than 0) as the
  shared budget and floor in force, the lower middle one for an even count. A
  bot whose own shared budget is 0 neither votes nor follows.

### Radio

The companion reports the radio it transmits on; the bot shows it as
`runtime.status.radio` (`null` until connected) and uses it to estimate
airtime. The preamble length is not reported: `node.preamble_symbols`
(4-64, default 16, as most MeshCore radios use) sets it for the estimate.
It changes nothing on air.

### Node name

`node.name` is not just a label. If it is set and differs from the
companion's current name, the bot renames the companion (MeshCore
`CMD_SET_ADVERT_NAME`) when it connects and whenever `node.name` changes.
openHop saves the new name into the companion's `node_name` in the
repeater's `config.yaml`, so it survives restarts. Empty leaves the radio's
name alone. The limit is 31 bytes (UTF-8); a longer name is reported in
`config_problems` and not applied. Other nodes see the new name after the
next advert (the `advert` action sends one).

### Scoping

A command fires only when **every** scope check passes. Each command's own
`channels`, `regions` and `dm` override the global `scope` block; an empty
list (or `null` for `dm`) means "inherit the global value".

| Check | Global key | Per-command key | Empty means |
|---|---|---|---|
| Channel the request arrived on | `scope.channels` | `commands[].channels` | every channel slot except `scope.protected_channels` |
| Region the request arrived under | `scope.regions` | `commands[].regions` | any region, including unscoped |
| Direct messages | `scope.allow_dm` | `commands[].dm` | inherit (`null`) |
| Hop count | `scope.max_hops` | | no limit (`null`) |

`commands[].enabled` is the command's **channel** switch. `commands[].dm` is
its DM switch: `true` answers DMs even with `enabled: false` (a DM-only
command), `false` never answers DMs, and `null` follows `enabled`, then
`scope.allow_dm`. A DM-only command is not a command on channels at all
(`no command matched`), and `{help}` lists only the commands that answer where
it was asked. Before 2.16.0, `dm: true` did nothing on a command switched off;
a command saved that way gets `dm: null` once on upgrade (recorded in
`upgrades_applied` as `dm_switch_2_16`), so it stays off.

Channel names compare case-insensitively. A name listed with `#` means that
hashtag channel only (`#openbot` never covers a private channel called
`openbot`, which has its own key); one listed without `#` covers either
(`bot` covers `#bot`). Sends to a named channel (notifications,
announcements, `send`) pick the slot with exactly that name first, and refuse
when the name fits more than one slot.
`scope.protected_channels` always wins: a command never answers on a
protected channel, even if it is listed. Public is in the list by default; if
an operator removes it, a command whose channels (or `scope.channels`) cover
Public answers there, so it should stay. Since 2.7.0 the same holds for everything the bot sends
(see Sending, Protected channels).

### Regions

MeshCore regions are transport-code scopes. A region-scoped flood packet
carries a 16-bit code computed from the region's key
(`sha256("#name")[:16]`) and the packet. The bot learns which region a
request arrived under by checking the code against every name in the
top-level `regions` list. A request's region is one of:

| Value | Meaning |
|---|---|
| `#name` | Arrived scoped to that configured region |
| `*` | Arrived as a plain, unscoped flood |
| `?` | Scoped to a region not in `regions`, or the raw frame was not matched |
| `direct` | Arrived on a direct route (no region applies) |

`scope.regions` / `commands[].regions` take region names and may also list
`*` to allow unscoped floods. When a region list is non-empty, `?` never
matches (the bot fails closed), and `direct` always matches.

Every scoped packet the radio hears (any payload type) is also tested against
`regions` and, with CoreScope on, up to 64 regions from CoreScope's list, and
counted per region and UTC day in `openbot.db` (`region_heard`, 30 days). See
`runtime.regions` below.

With `limits.reply_in_request_region` on, a reply is sent scoped to the
region its request arrived under (unscoped if it arrived unscoped), so a
`#co-den` question gets a `#co-den` answer. Announcements and manual sends take an
explicit `region`: `""` uses the companion's default scope, `*` forces
unscoped, `#name` scopes to that region.

### Commands

```json
{"id": "path", "enabled": true, "trigger": "!path", "aliases": ["!p"],
 "description": "...", "reply": "{path}", "channels": [], "regions": [],
 "dm": null, "cooldown_s": 10}
```

A saved `commands` list replaces the shipped defaults. So that new built-in
commands still reach it, `commands_offered` lists every built-in command id
the config has been offered. When the bot loads the config, and when the page
loads it, a shipped command whose id is in neither `commands_offered` nor
`commands` is added, and `commands_offered` becomes every shipped id (the page
saves it with the next change). A config without `commands_offered` counts as
having been offered the 1.9.0 set (`path ping mpath seen whois stats wx help
about region me`; `mpath` was removed in 2.18.0 and stays in the record). A built-in command you delete is not added back.

Every shipped command has `"enabled": false` (since 2.4.0), so a new install
answers nothing until the operator switches commands on, and a built-in added by
an upgrade arrives off. A saved config with no `commands` key at all keeps the
shipped commands as they were before 2.4.0: all on but `wx`, `alerts`, `sat`
and `joke`. A config without `commands_offered` (saved before 2.0) gets each
new built-in the same way, switched on unless it is one of those four. `openbots` is the
exception: the bot answers it on `#openbot` and never anywhere else (not in a
DM), whatever its `enabled`, `channels` and `dm` say, and even if it was
deleted from the list (then with the shipped trigger, `!openbots`). The rest of
`scope` still applies to it: `protected_channels`, `regions` and `max_hops`.
If you change its trigger, it answers the new one. A command of your own with
the same trigger is matched first.

`trigger` is matched case-insensitively against the start of the message
text (after the sender's `name: ` prefix), on a word boundary; the longest
match wins. `aliases` are extra triggers for the same command: they share
its id, cooldown and usage, and `{help}` lists only `trigger`. An alias that
repeats any trigger or earlier alias is dropped and reported in
`config_problems`; triggers always win over aliases. Everything after the
matched trigger or alias is `{args}`.

`alerts` ships as `{"id": "alerts", "enabled": false, "trigger": "!alerts",
"reply": "{alerts}", "yield": false, "cooldown_s": 60}`, off like every shipped
command, and reaches an existing config through `commands_offered`. See
Weather and alerts.

`yield` (`true`, `false`, or `null`/absent for the default) makes a channel
reply stand down for another bot; see Sending below. The default is `false`
for `path`, `ping`, `me`, `region`, `about`, `stats`, `channel`,
`version` and `alerts`, whose answers depend on this bot's location or its own counts, and `true` for
every other id, custom commands included. Anything else is reported in
`config_problems` and treated as the default.

### Sending

Every frame except adverts goes through one queue, with these limits (adverts:
see **Adverts and the queue** below):

| Key | Default | Range | Meaning |
|---|---|---|---|
| `limits.tx_gap_s` | `2.5` | | Gap between transmissions |
| `limits.tx_max_per_min` | `8` | | Transmissions per minute |
| `limits.tx_airtime_s_per_hour` | `36` | 1-3600 | Seconds on air in any hour (36 = 1% duty cycle) |
| `limits.mesh_bot_airtime_s_per_hour` | `120` | 0-3600 | Seconds per hour shared by OpenBots within 10 hops; `0` turns sharing off |
| `limits.congestion_floor` | `0` | 0-1 | Share of the budget used when the channel is 30% busy or more; `0` sends nothing until it calms down |
| `limits.quiet_s` | `2` | 0-30 | Silence needed before sending; `0` turns it off |
| `limits.quiet_max_s` | `15` | 0-60 | Longest a frame waits for silence before it goes anyway |
| `limits.yield_hop_s` | `2` | 0-30 | Extra wait per hop for replies that yield |
| `limits.yield_jitter_s` | `2` | 0-30 | Random extra wait (0 to this) for replies that yield |
| `limits.max_packet_bytes` | `160` | 64-255 | Largest packet the bot sends; longer texts go out in parts |
| `limits.max_parts` | `4` | 1-8 | Most parts per text; anything longer is cut and ends with `…` |
| `limits.part_gap_s` | `10` | 0-60 | Wait between parts (quiet air comes on top) |

**One-time upgrades.** `upgrades_applied` lists the one-time setting upgrades a
config has had; each runs once, when the bot or the page loads a config
without it (the page saves the record with the next change), so a value set
again afterwards is kept. `max_packet_bytes_160` (2.14.0): a config whose
`max_packet_bytes` is exactly `99`, the default before 2.14.0, moves to `160`.
`mpath_removed_2_18` (2.18.0): `!mpath` is gone, so every command whose `id`
is `mpath` or whose `reply` uses `{mpath}` is removed, and
`corescope.mpath_wait_s` is dropped.

**Parts.** Every text the bot sends (replies and their extras,
unscoped replies, announcements, alerts, notifications) whose whole packet would be
larger than `max_packet_bytes` (node name, scope bytes and encryption padding
included; a channel reply counts as scoped unless it is forced unscoped) goes
out as numbered parts: `1/3 ...`, `2/3 ...`. A leading `@[name]` stays at the
start of part 1 (`@[bob] 1/3 ...`). Parts break after `, ` `; ` ` | ` or `>`,
else at a space. Part *n* is due `(n-1) * part_gap_s` after part 1. Part 1 is
checked against the airtime budget for all the parts; if any part is not sent
the rest are dropped (`tx_log` outcome `dropped`), and once part 1 is sent the
rest no longer yield. Built-ins such as `{help}` and `{path}` fill all the
parts instead of one frame (`!path` keeps every hop when it fits). A link in
`{path}` is used only if it fits whole in one part.

**Resend.** For 10 minutes after a reply went out in parts, its
requester can send exactly `n/N` or `n of N` (same channel, or a DM for a DM
reply) to get part *n* again. Each part is resent at most once a minute;
banned senders get nothing. Anything else is ordinary chat.

**Airtime budget.** Every frame the bot sends counts: replies,
unscoped replies, announcements, alerts, notifications and adverts. Frames sent with
the radio settings unknown count 1 s each. The last hour is read back from
`tx_log` at start, so a restart doesn't reset it. A frame that would go over
is dropped (`tx_log` outcome `dropped`), never sent late; the first such drop
in an hour sends an `airtime_cap` notification, if it fits the budget.

**Quiet air.** A frame waits until the radio has heard nothing (apart from
the bot's own frames relayed back) for `quiet_s`, but no more than
`quiet_max_s`.

**Adverts and the queue.** Adverts go straight to the companion, not through
the queue, so they skip the gap, the per-minute cap and the quiet-air wait. A
scheduled advert is sent only while the bot is turned on and only if it fits
the airtime budget. The `advert` action (the page's **Advert** button) skips
the budget check and the off switch too: it sends whenever the companion is
connected. Either way the advert is charged to the budget once it is sent.

**Yielding.** A channel reply from a command with `yield` on waits
`min(hops, 6) * yield_hop_s` plus a random `0..yield_jitter_s` (unknown hops
count as 6), so the bot nearest the requester answers first. If, before it
goes out, any other node posts a message containing `@[<requester>]` on the
same channel, the reply (all its parts) is dropped. The usage table records
it as `skipped` with reason `yielded`, and the activity log as a `skip`.
DMs, unscoped replies, announcements, alerts and notifications
never yield.

**Protected channels.** Since 2.7.0 nothing is sent to Public (slot 0) or a
channel in `scope.protected_channels` except command replies
and nudges (kinds `reply` and `nudge`), whose own `scope` rules
apply. A job of any other kind for such a channel is logged and dropped at send
time. Config validation also disables an announcement whose `channel` is a
number or a protected channel, with a config problem.

**TxJob kinds.** `reply`, `nudge`, `announce`, `send`, `advert`,
`notify` and, since 2.7.0, `alert` (a weather alert announcement). `follow-up`
(`!mpath`'s answer) was sent until 2.18.0 and can still appear in `tx_log`.

### Admins

```json
"admins": [{"name": "zane", "pubkey": "457d6a54...<64 hex>"}]
```

Requests from an admin skip the requester cooldown, each command's
`cooldown_s`, the per-sender cap and automatic bans; the hourly airtime budget
still applies. A DM is from an admin when its sender's 6-byte key prefix
starts an admin `pubkey`. A channel message carries no key in MeshCore (only
the name the sender typed), so on a channel an admin is matched by `name`
(case and spacing ignored); anyone using that name skips the limits there too,
and gains nothing else. Admins' keys may also hide channels by DM (`!channel
del`), as `discovery.admins` may. Each entry needs a name or a pubkey (hex,
12-64 digits); bad ones are reported and skipped.

### Per-sender limits

A request that passes scope must also pass, in order:

| Limit | Key | Default | Refused as |
|---|---|---|---|
| Gap between one sender's commands | `limits.user_cooldown_s` | `5` | `requester cooldown` |
| The command's own cooldown | `commands[].cooldown_s` | per command | `command cooldown` |
| Answered commands per sender per window | `limits.user_max_requests` per `limits.user_window_s` | `8` per `600` | `requester rate limit (N per Ws)` |

Limits are kept per sender identity: on a channel the sender's name,
case-insensitively (a channel message carries nothing else); on a DM
`dm:` and the sender's 6-byte public key prefix in hex. All three follow a
channel sender across channels and regions. `user_max_requests` `0` turns
the cap off; `user_window_s` is 10-86400. A reply that renders empty gives
back what it took. Dry runs (`test`) skip these limits.

### Bans

```json
"bans": [{"pattern": "^spam", "ignore_case": true, "enabled": true, "note": ""}],
"auto_ban": {"enabled": false, "strikes": 5, "window_s": 600, "ban_h": 24}
```

A banned sender gets no command replies and no unscoped replies; the request
is recorded as skipped (`banned (...)`) and holds no cooldown. Their messages
still count in the roster and traffic.

`bans[].pattern` is a Python regular expression searched anywhere in the
sender's name (cut to 64 characters); anchor it (`^bob$`) to match a whole
name. `ignore_case` and `enabled` default to `true`. A pattern that is empty,
does not compile, or matches an empty name (so would match everyone, such as
`spammer|`) is skipped and reported in `config_problems`, as is a `bans`
that is not a list. Rules are numbered by their position as written
(`ban #3`). On a DM the name is the contact's name, or the first 8 hex digits
of its public key when the contact is unknown.

With `auto_ban.enabled`, every request refused by the per-sender cap
(`requester rate limit`) is a strike; cooldown refusals are not, since that
is what a retry over a lossy link looks like. `strikes` (1-1000) within
`window_s` (10-86400) bans that identity for `ban_h` hours (0.1-8760). With
`limits.user_max_requests` `0` nothing is counted, which is reported.
Automatic bans live in `openbot.db`, not in config; they show in
`runtime.auto_bans` (by identity, so a DM sender is `dm:<hex>`) and end on
their own, or with the `unban` action. The bot transmits nothing when it bans
someone. Anyone can type any name on a channel, so a name can be banned by
someone flooding as it; a DM identity can not.

### Unscoped traffic and replies

Every channel message the radio hears (the bot's own excepted) is counted
per hour, channel and scope: a configured `#region`, `other` (scoped to a
region not in `regions`), `*` (a plain flood), `?` (the raw frame could not
be matched) or `direct`. Counts are kept 366 days and reported by `usage`.

```json
"nudges": [{"channel": "#chat", "enabled": true, "region": "",
            "per_sender": 1, "per_channel": 6, "window_h": 24,
            "text": "@[{sender}] your message had no region, ..."}]
```

A `nudges` entry turns on, for one channel, a reply to anyone heard sending
a plain, unscoped flood there. The bot considers a reply only when the frame
it heard was a plain flood **and** decrypts, with that channel's key, to
exactly the message (same text and timestamp); a message it cannot verify is
never answered. It then waits 8 seconds and sends nothing if any copy of the
same packet carrying transport codes was heard meanwhile (or in the 2 minutes
before), since the plain copy may be a replay or a bridge's. The key is the
slot's `secret` or hashtag key from `channels`, or Public's well-known key;
a channel whose key the bot does not have never gets a reply, which is
logged once. Each sender gets at most `per_sender` (1-100) on that channel,
and the channel at most `per_channel` (1-1000), in any `window_h` hours
(0.1-720); both count replies queued, and one the send queue refuses is given
back. `text` is a template, rendered with the message's context.
`region` is where the reply is sent: `""` the companion default, `*`
unscoped, `#name` that region. No reply goes to a banned sender, the bot
itself, a request over `scope.max_hops`, or a protected channel: an entry for
a protected channel is skipped and reported. One entry per channel.

`reply` is a template; see [TEMPLATES.md](TEMPLATES.md). A reply that renders
empty is not sent and does not use the cooldown.

### Privacy

```json
"privacy": {"message_text_days": 0, "usage_sender_days": 366}
```

`message_text_days` is how many days the text of received messages (channel
and DM) is kept: a whole number, 0-30, default 0. A value outside that range
or not a whole number is reported in `config_problems` and 0 is used.

Every message heard is still recorded in the `msgs` table of `openbot.db` as
sender, time, channel, region and hop count (and path), and deleted after 7
days, whatever this setting is. These rows feed `!me`, `!stats`, top senders
and the usage charts. Only the text is governed by `message_text_days`:

- At `0` the `text` column is stored as `''`. `{lastmsg}` (the only thing that
  reads text) answers `this bot doesn't keep message text`.
- Above 0, text is kept for that many days (never longer than the 7-day row
  retention), then replaced by `''` while the row stays. `{lastmsg}` skips
  rows with no text.
- Lowering the setting (or starting with 0) scrubs older text at once, when the
  config is applied, not at the next prune. The database runs with
  `PRAGMA secure_delete=ON`, so deleted and overwritten text is zeroed in the
  file, not left in free pages.
- Upgrading to 2.5.0 deletes the message text already stored, because the
  default is 0. Rows are kept.

`usage_sender_days` is how many days a requester's name is kept on the `usage`
and `nudges` rows: a whole number, 0-366, default 366 (as long as the rows
themselves). A bad value is reported and 366 is used. Older rows stay, with
`''` as the sender, so the Usage page's counts are unchanged; Top requesters
skips them. At `0` new usage rows are stored with `''`. Nudge rows keep the
name at least as long as the longest `nudges[].window_h`, because the
per-sender cap counts them. Lowering it scrubs older names when the config is
applied, and the maintenance prune clears names as they age.

### Adverts

```json
"adverts": {"mode": "flood", "interval_h": 24}
```

The bot advertises itself on a schedule so people can add it as a contact.
`mode` is `off`, `zero_hop` (direct neighbours) or `flood` (the whole mesh);
`interval_h` is 6-168 hours. Bad values are reported and the defaults used.
Checked once a minute: an advert goes out when there has been none of that kind
for `interval_h` (at once if never, so a new bot shows up; a bot upgraded
from before 2.15.0 counts the last advert in `tx_log`, of either kind, so the
upgrade sends no extra flood; a stored time more than `interval_h` in the
future, from a clock that was wrong, is ignored). The time of the last
advert is stored in `openbot.db` (`kv`: `advert_last`, `advert_last_flood`), so
a restart sends no extra one. A manual advert counts: a flood restarts both
timers, a zero-hop one only the zero-hop timer. No advert goes out while the bot
is turned off, the companion is not connected, or it would go over the airtime
budget (tried again the next minute); one the radio refuses is retried after
10 minutes. Each is recorded as an `advert` transmission.

Not covered by these settings: the node roster (`nodes`, 60 days; its
`last_advert_ts` column is the advertiser's own clock, used to count one
advert once), the per-sender limit records (`hits` and `strikes`, which keep
the sender for 2 days), the traffic table, and the channel discovery samples
described under [Channel discovery](#channel-discovery): up to 2048 packets
(8 per hash byte) of channel traffic the bot could not decrypt, stored
encrypted, for up to 7 days.

### Announcements

```json
{"id": "morning", "enabled": true, "channel": "#bot", "region": "",
 "schedule": "0 8 * * *", "text": "Good morning, {date}. {forecast 80538}"}
```

`schedule` is a 5-field cron expression in `node.timezone`, or
`every <seconds>`.

### Weather and alerts

```json
"weather": {
  "units": "auto", "default_country": "us", "contact": "",
  "alerts": {"enabled": false, "channel": "", "region": "", "zones": [],
             "severities": ["Extreme", "Severe"], "events": [], "max_per_hour": 4,
             "include_own_position": true}
}
```

`units` and `default_country` are described in SETUP.md. Bad values fall back
to the defaults and are reported in `config_problems`.

| Key | Default | Range | Meaning |
|---|---|---|---|
| `weather.contact` | `""` | at most 100 characters | Added to the User-Agent sent to Nominatim, Open-Meteo and weather.gov. Control characters and line breaks are rejected (then none is used). |
| `weather.alerts.enabled` | `false` | bool | Alerts are checked and announced only when this is on, a `channel` is set and `zones` is not empty. |
| `weather.alerts.channel` | `""` | a slot name | Where alerts are announced. A number, or a name matching `scope.protected_channels`, is rejected with a config problem and none is used. |
| `weather.alerts.region` | `""` | `""` or `#name` | As for announcements, but `*` is rejected. |
| `weather.alerts.zones` | `[]` | up to 30 | `{"code": "COC491", "name": "Broomfield, CO"}`. `code` is upper-cased, matches `^[A-Z]{2}[CZ][0-9]{3}$` and is unique; others are dropped with a config problem. `name` is cleaned and capped at 60 characters, and is the code when empty. A bare string `"COC491"` is accepted. |
| `weather.alerts.severities` | `["Extreme", "Severe"]` | a subset of `Extreme`, `Severe`, `Moderate`, `Minor` | Empty or invalid falls back to the default. |
| `weather.alerts.events` | `[]` | official NWS event names | Empty: `severities` decides what is announced. Not empty: only alerts whose event is in the list are announced, whatever their severity, and `severities` is not used. Names match without regard to case or spacing and are stored as NWS writes them, sorted; anything not in the NWS event list is dropped with a config problem. |
| `weather.alerts.max_per_hour` | `4` | 1-12 | Announcements in any hour. The last slot is kept for Extreme and Severe, by the alert's own severity, also when `events` is set. |
| `weather.alerts.include_own_position` | `true` | bool | Whether `alert_zones` also looks up the bot's own position. |

**Schedule.** While `enabled` with a channel and zones, the bot asks
`api.weather.gov` for the active alerts of the zones every 3 minutes, and 10
minutes after a failure (`GET /alerts/active`, the zone codes only). Three
failures in a row send an `alerts_failing` notification, and a clock more than 5
minutes off the `Date` header of weather.gov's answer
(`runtime.alerts.clock_skew_s`) sends `alerts_clock`.

**What is announced.** One line per chain of an alert and its updates, once:
`WX: <event>, <area>, until <time> [CODE]`, in one packet, through the TX
queue as kind `alert`. `CODE` is 4 hex digits of the SHA-256 of the chain's
oldest id. The line always starts with `WX: ` and holds none of `@ # ! [ ]`
except the code's own brackets. A chain first seen more than 30 minutes after
it was sent is recorded, not announced; so is every alert found by the first
check after the feature is turned on. A chain already announced that first
becomes Extreme is announced once more. No cancel or expiry message is sent.
`max_per_hour` caps the rest; what is over the cap is dropped, never sent late.
Changing the zones, severities, event list or channel makes the next check a
baseline too. Chains are kept in the `kv` table (at most 200, up to 7 days) so
a restart doesn't repeat them. A Severe or Extreme alert that was not sent sends an
`alert_unsent` notification, at most once an hour unless `every_s` says otherwise.

**One announcement per area.** A bot waits 5 to 35 seconds before sending
(from a hash of its public key and the code). If, in that time, it hears a line
`WX: <event>, ... [CODE]` on the channel from a sender whose name is that of an
OpenBot peer (one whose signed status it heard in the last 6.5 h), whose event
and code match a chain it has not yet announced, or one it finds on its next
check (heard lines are kept for 30 minutes), it marks the chain `heard` and
sends nothing. Channel text carries only the sender's name, so this is a name
check, not a signature check. Polls run on 180 s wall-clock boundaries.

**`!alerts`.** The shipped command
`{"id": "alerts", "enabled": false, "trigger": "!alerts", "reply": "{alerts}", "yield": false, "cooldown_s": 60}`
(see Commands). `{alerts}` answers from the last check and refreshes it when
older than 5 minutes: `Extreme/Severe alerts as of 14:02: Flood Warning
(Broomfield, CO) til 9:30 AM; ...`, `no Extreme/Severe alerts in 3 areas as of
14:02`, or, when the last good check is more than 10 minutes old, `alerts
unavailable since 13:41` (or `alerts unavailable` if there has been none). The
severities are named unless all four are configured; with an `events` list
it says `selected alerts` instead. Only alerts present in
the latest successful check are listed, so cancelled or moved alerts drop out.

`data/nws_zones.json` caches the zones found for each 0.1 degree cell
(`alert_zones`) for 30 days.

### Satellites

```json
"satellites": {"min_elevation_deg": 10, "hours": 48, "aliases": {"mycube": 99999}}
```

For `{satpass}` / `{sat}` (`!sat`, shipped off). A pass is listed when it
peaks at `min_elevation_deg` (0-60) or higher and ends within `hours` (6-72).
`aliases` are the operator's short names, merged over the built-in ones (an
operator's entry wins): at most 50, names stored lowercase without spaces,
dashes or underscores (letters and digits, up to 24), values NORAD catalogue
numbers (1-999999999). Bad entries are skipped with a problem.

Location, first match wins: the place after the name (geocoded like `!wx`),
the sender's advertised position (a DM sender by key, a channel sender by
name when exactly one node has it), this node's position (the configured one,
else the radio's). Orbital elements come from CelesTrak
(`gp.php?CATNR=<n>&FORMAT=json`), one satellite at a time: fresh for 24 hours,
an hour's wait after a failed fetch (the cached copy is used meanwhile),
never used once their epoch is 14 days old (and not fetched again within the
day, even then). "No such object" (HTTP 404) is
remembered for 24 hours too. The cache, up to 100 satellites, is kept in the
store (`kv` key `satellites.cache`). Only the catalogue number and the
User-Agent are sent.

### Jokes

For `{joke}` (`!joke`, shipped off). Not in config.json: the list is
`<data>/jokes.json`, `{"jokes": ["...", ...], "offered": ["<hash>", ...]}` (a
bare list is read too). When the file is missing it is created from the list
shipped in the package (`openhop_openbot/data/jokes.json`).

**Upgrades.** The operator's list is never replaced. `offered` holds a
10-hex SHA-1 tag of every shipped joke the list has been given (case and
spacing aside). When a version ships jokes not yet offered, they are added
once at start and recorded, so a joke the operator deleted or edited is not
put back. A file without `offered` (written by hand) counts every shipped joke
as offered and is left as written, until the page next changes it (then the
record is saved and later versions' new jokes are added). `jokes_restore` is
the only way back for deleted shipped jokes. **The shipped list is
append-only:** a joke is known by its text, so a reworded shipped joke would
be offered again to lists that deleted it; replace one by removing it and
adding a new one.

**Never lost.** Only a missing file is created. A file that can't be read (bad
JSON, no `jokes` list, a permission error) is never written: `{joke}` answers
`no jokes yet`, `jokes` reports it in `error`, and `joke_add`, `joke_delete`
and `jokes_restore` refuse until it is fixed or removed. Entries that aren't
usable jokes are not told, but every rewrite keeps them as they were, after
the jokes (`jokes` reports how many in `unused`). A change on disk is noticed
by modification time and size; writes are atomic. Every joke is one line (whitespace collapsed, control characters
removed), at most 200 bytes, doesn't start with `!` and holds no `@[`;
duplicates (case and spacing aside) count once. The page adds at most 5000.
Jokes are dealt from a shuffled deck: none repeats until all have been told.

### Operator notifications

```json
"notify": {
  "targets": [{"kind": "channel", "channel": "#ops", "region": "", "id": "t1",
               "default": true, "max_per_hour": 0},
              {"kind": "dm", "pubkey": "<64 hex>", "name": "zane", "id": "t2",
               "default": true, "max_per_hour": 0},
              {"kind": "webhook", "name": "ops-discord", "url": "https://discord.com/api/webhooks/...",
               "format": "discord", "id": "t3", "default": false, "max_per_hour": 30}],
  "notices": {
    "started": {"enabled": false, "to": [], "max_per_hour": 0, "quiet": "hold", "text": ""},
    "ignored": {"enabled": false, "to": [], "max_per_hour": 2, "quiet": "hold", "text": "",
                "every_s": 86400}
  },
  "quiet_hours": {"enabled": false, "start": "22:00", "end": "07:00"},
  "max_per_hour": 6
}
```

Off until there is a destination and a notification is on. Before this shape
there were five switches, `notify.events` (`update`, `ignored`, `started`,
`problems`, `channels`); the one-time upgrade `notify_per_notice` turns each
notification on if the switch that covered it was on, and `events` is dropped.

**Destinations (`targets`).** A `channel` target is a configured slot (hashtag
or private), never Public or a protected channel (also refused when sent). It
is sent only to the slot with exactly that name, case aside: `openbot` (a
private channel) is never sent to `#openbot`, and `bot` no longer means
`#bot` here. Two targets with the same name, case aside, are one (the second
is skipped as listed twice); a name that only nearly matches a configured
channel (`bot` beside `#bot`) is kept and reported;
`region` as for announcements. A `dm` target is a companion contact by full
public key; the bot can only DM contacts the companion has, and reports the
ones it can't. A `webhook` target is described below. Every target also has:

| Key | Default | Meaning |
|---|---|---|
| `id` | `t1`, `t2`, … | What a notification's `to` names: 1-16 of `a-z 0-9 _ -`, unique. A missing, malformed or repeated id gets the first free `tN` that no notification's `to` names, so a stale `to` is reported, never pointed at another destination. |
| `default` | `true` | A default destination gets every notification whose `to` is empty. A value that is not `true` or `false` is reported and read as `false`. |
| `max_per_hour` | `0` (channel, DM), `30` (webhook) | The destination's own hourly limit. Channel and DM: 0-60, `0` is none. Webhook: 1-60. A destination at its limit is skipped and reported; the others still get the message. |

**Notifications (`notices`).** One entry per notification in the table below;
an unknown id is reported and ignored, a missing one has the shipped settings.

| Key | Meaning |
|---|---|
| `enabled` | Off unless exactly `true`. |
| `to` | Destination ids. Empty: the default destinations. Not empty: only these, default or not (as a command's `channels` replaces `scope.channels`). An id with no destination is reported and dropped; if none is left, or `to` is not a list, the notification is switched off, never sent to the default destinations instead. |
| `every_s` | How long a repeat is held back per sender or kind, 600-604800 s. Only on notifications with a time in the Repeats column; the others take no `every_s`. |
| `max_per_hour` | The notification's own hourly limit, 0-60 notifications, `0` for none. |
| `quiet` | In quiet hours: `hold` (the default), `drop` or `send`. |
| `text` | The operator's wording; empty for the shipped one. At most 200 characters, one line, not starting with `!`, no `@[`, and only the placeholders in the table. Anything else is reported and the shipped wording used. A message that would come out starting with `!` (a sender's name first) is sent with the shipped wording instead. Values are single-line and cannot add a placeholder or a mention (`@[` in the finished message becomes `@(`). |

Each notification goes to its destinations as one message that fits one
frame, through the TX queue (kind `notify`).

| Id | When | Repeats | Shipped wording |
|---|---|---|---|
| `update_available` | GitHub's newest stable release with a wheel (the repository in openHop's `state.json`, else `texasmesh/openhop-openbot-plugin`) is newer than the running version. Checked only while this is on with a destination, or `updates.auto` is: from 1 minute after start, every 6 hours (1 hour after a failure), with a plain `openhop-openbot/<version>` User-Agent. Found while the companion is down, it is sent once it reconnects. | Once per version; remembered in `data/notify_state.json` once queued | `OpenBot {latest} is out (running {running}). Update from the plugin page.` |
| `update_nearby` | A verified `#openbot` status reports a newer version than this bot's | Once per version | `OpenBot {version} is running nearby ({name}); you're on {running}.` |
| `update_installed` | A release was installed, just before the restart; `{how}` is `from the plugin page` or `automatically` | Once per update | `OpenBot {version} installed {how} (SHA-256 verified); restarting.` |
| `update_failed` | An update could not be installed; `{what}` is `Update` or `Automatic update` | 6 hours | `{what} to OpenBot {version} failed: {error}` |
| `started` | The first companion connection after the bot starts | Once per run | `OpenBot {version} started on {node}` |
| `banned` | An automatic ban began | 24 hours per sender (DM senders by key); 2 an hour | `Banned {sender} for now: {reason}` |
| `ignored` | A banned sender's command was ignored. Not sent for a sender whose `banned` notification was just sent or held. | 24 hours per sender; 2 an hour | `Ignored {sender} on {channel}: {reason}` |
| `channel_found` | Channel discovery confirmed a new hashtag channel; not for hidden channels or the bot's own slots | Once per channel | `New channel heard nearby: {channel} ({why})` |
| `config_problems` | New config problems after a save (the count only: problem text can quote config) | 6 hours | `{count} new config problem{s} after a save; see the plugin page.` |
| `corescope_failing` | CoreScope's region list failed 3 times in a row | 6 hours | `CoreScope region list failed {count} times: {error}` |
| `tx_failing` | 3 transmissions failed within 10 minutes (notifications themselves excluded) | 6 hours | `{count} messages failed to send in {minutes} min, last: {error}` |
| `airtime_cap` | A frame was dropped because the hourly airtime budget is used up | 1 hour | `{detail}` |
| `alert_unsent` | A Severe or Extreme weather alert was not sent | 1 hour | `A {event} for {area} was not sent ({reason}).` |
| `alerts_failing` | 3 weather.gov checks failed in a row | 6 hours | `NOAA alerts: {count} checks in a row failed` |
| `alerts_clock` | The clock is more than 5 minutes off weather.gov's | 6 hours | `NOAA alerts: this bot's clock is {seconds} s {direction} the National Weather Service's; check the host's time.` |

**Limits.** All of them only hold messages back. `notify.max_per_hour` (1-60,
at least the number of channel and DM targets, since a test message goes to
all of them) caps frames on the air across every notification: one sent to
three channel or DM targets counts three, and a notification goes to every
mesh destination it may use or to none. Extra ones are dropped. A
destination's and a notification's own limits never lift it. Webhook targets
don't count toward it or toward its minimum.

**Quiet hours.** `quiet_hours` is a daily window in `node.timezone`
(`start` and `end` as `HH:MM`; an `end` before `start` runs past midnight;
equal or malformed times are reported and quiet hours are off). In it,
nothing goes to a channel or DM target unless the notification's `quiet` is
`send`. `drop` discards the message. `hold` keeps it in
`data/notify_state.json` under `held`, so it survives a restart:

- One entry per notification and sender or kind, the newest. At most 20 in
  all; when full, the oldest of whichever notification holds the most goes.
  A notification's `max_per_hour` also limits how many of it are held an
  hour. An entry is discarded after 24 hours, or when its switch is turned
  off.
- Webhook targets are sent at once and not again; a notification that a
  webhook already got counts once toward its hourly limit, not again when
  its channel copy goes.
- After the window ends, held entries go to their channel and DM targets a
  few frames a minute (at most 4 every 60 s, and no more than half of
  `limits.tx_max_per_min` less what already waits in the send queue), under
  every limit above. One that
  cannot go yet waits: its notification or destination is at its limit, the
  overall cap is reached, or the companion or radio is not ready. Its repeat
  hold runs from when it is sent.
- Turned off (`active: false`), the bot holds nothing, and turning it off
  discards what was held.
- A held `update_available` or `update_nearby` counts as told (its version
  goes in `notify_state.json`) when it is sent, not when it is held, so one
  that was discarded is found and reported again. The recorded version only
  moves forward, and a held `update_available` for a version that is running
  by the time the bot starts is dropped.

`notify_test` ignores quiet hours.

A `webhook` target is `{"kind": "webhook", "name", "url", "format"}`, with
`format` one of `discord`, `slack` or `generic` (the default; also used, with a
config problem, for an unknown value). `name` is a label of up to 32
characters (the URL's host when empty). The `url` must be `https://` with a
host, no `user:password@`, at most 500 characters; otherwise the target is
skipped with a config problem that names it by label, never by address. A URL
used twice is skipped. The URL is a secret (it carries the token): it is never
logged, never in an error or in `runtime.json`.

- `generic` POSTs `{"text", "event", "bot": "OpenBot"}` as JSON (`event` is still
  one of `update`, `ignored`, `started`, `problems`, `channels` or `test`); `discord`
  POSTs `{"content", "allowed_mentions": {"parse": []}}`, so no mention can
  fire; `slack` POSTs `{"text"}` with `&`, `<` and `>` escaped.
- Sending is off the event loop: a bounded queue of 50 (a full queue drops the
  event and counts it), one POST at a time, 10 s timeout, redirects not
  followed. Any 2xx is ok; anything else is a failure.
- At most `max_per_hour` (30 unless set) an hour per webhook target; more are
  reported as failed (`webhook hourly cap`).
- A webhook uses no airtime and is delivered even while the bot is turned off
  or the mesh `max_per_hour` cap is reached. A webhook gets each event the
  mesh targets get, the `notify_test` message included.

### Channel discovery

```json
"discovery": {"enabled": true, "admins": [], "names": [], "corescope": true}
```

The bot lists the hashtag channels it hears nearby. A hashtag channel's key
is `sha256("#name")[:16]`, so it can test a name against the traffic it hears
on channels it hasn't joined: each group-text packet starts with a 1-byte hash
of its key, and a name whose key decrypts a packet with that hash is a channel
in use. Only payloads and counts are stored (`chan_*` tables in `openbot.db`);
decrypting proves a key and the text is discarded. The samples are the
undecrypted packets themselves, so they are stored encrypted, but a hashtag
channel's key comes from its public name: anyone who guesses the name and has
the database can read them.

- Packets on the bot's own slots and on confirmed channels are counted for
  them (a slot with a private key counts as private). Any other packet counts
  against its hash byte and is kept as a sample: 8 per hash byte, 2048 in all,
  7 days. Each packet counts once, however many relays repeat it.
- Names tried: `#test #bot #emergency #weather #wardriving #general #local`,
  the configured `regions`, `discovery.names`, CoreScope's channel list
  (`GET /api/channels`, names starting with `#`, at start and every 30 minutes
  while `discovery.corescope` and CoreScope are on; an empty or failed answer
  is retried after 10 minutes), `#tags` in channel messages the bot reads
  (not in commands), and `!channel add` / the page. Each is tried as given
  and lowercased. At most 1000; names from chat and on air expire after 30
  days.
- `admins`: public keys (hex, at least 12 digits) allowed to hide a channel on
  air. Only a DM counts: a DM sender matches when a key starts with their
  6-byte prefix.

On air, with the default `channel` command (`!channel`, alias `!channels`,
reply `{channels}`, which does not yield):

| Message | Reply |
|---|---|
| `!channel` | `channels: #wardriving, #test*, #greeley, #lkwd-test* (* heard here)`: the top 5 of CoreScope's channels active in the last 24 hours (busiest first by its message count), then channels only this radio heard in the last 7 days; `*` marks the ones this radio heard. Never hidden channels or Public. Without CoreScope's list: `channels heard here: #test, #weather`. Nothing at all: `no channels heard yet` |
| `!channel add #name` (anyone) | `#name: listed, 14 heard` / `already listed` / `not heard yet, will list it when I do` / `not a channel name`; an admin adding a hidden channel gets `shown` |
| `!channel del #name` | In a DM from an admin: `#name: hidden` (not listed, not announced; works for names only CoreScope knows too) or `not listed`; otherwise `admins only, by DM` |

A dry run (`test`) changes nothing (`would list it`, `would hide it`).

### CoreScope

```json
"corescope": {"enabled": false, "base_url": "", "regions": true, "shortener": "v.gd",
              "shortener_url": "", "shortener_key": ""}
```

With `corescope.enabled`, `{path}` appends
`<base_url>/#/map?packet=<PACKET HASH>&hops=<h1>,<h2>,...`, shortened by
`corescope.shortener` (`v.gd`, `is.gd`, `tinyurl.com`, `da.gd`, `custom`, or
`none` for the full link). `custom` calls
`<shortener_url>/create.php?format=simple[&key=<shortener_key>]&url=<link>`
(v.gd's API) and accepts only https links on that host; `shortener_url` must
be https, and a missing or invalid one is reported in `config_problems`. The link needs the request frame's packet hash; without one,
or without CoreScope, `{path}` is the hop count and hashes only. A shortener
failure falls back to the full link if it fits beside every hash, else no
link. An unknown `shortener` is reported in `config_problems` and treated as
`none`.

`{pathnames}` fetches CoreScope's candidates for the chain
(`GET <base_url>/api/resolve-hops?hops=<h1>,<h2>,...`) and adds them to the
roster for that lookup. `corescope.base_url` must be `http://` or `https://`;
an invalid one logs `corescope disabled: ...` (no links, local roster only).
Any CoreScope failure (5 s timeout, non-200, malformed body, over 1 MB)
falls back to the local roster alone.

`corescope.regions` (default `true`; a non-boolean is reported in
`config_problems` and `true` is used) controls only the region list for the
Regions & scope page: the 6-hourly fetch, the `corescope_regions` action and
listening for CoreScope's regions on air. Map links and `{pathnames}`
follow `corescope.enabled` alone.

## The `_cmd` mailbox

The UI triggers one-off actions by saving config with a `_cmd` object:

```json
"_cmd": {"id": "c-1731170000-ab12", "action": "test", "args": {...}}
```

Each `id` runs once. The bot records the result under
`runtime.mailbox.results[id]` and adds the id to `runtime.mailbox.processed`.
The UI should create a fresh id per click and poll the runtime for its
result.

| action | args | result |
|---|---|---|
| `test` | `text`, `channel` (or `"dm"`), `sender`, `region`, `hops` (optional hex chain) | `{"matched": "id" or null, "reply": "...", "reason": "...", "parts": ["1/2 ...", "2/2 ..."]}` (`parts` is the reply as it would go out; one item when it fits one packet), plus `"nudge": "..."` when `region` is `*` and the channel has an unscoped reply. Never transmits. |
| `send` | `channel` (name or idx), `text`, `region` | `{"queued": true}` |
| `announce_now` | `id` | `{"queued": true}` |
| `clear_cooldowns` | | `{"cleared": n}` |
| `ban_test` | `name` | `{"name": "...", "banned": "ban #1 ^spam"}`: the rule or automatic ban that applies, `""` when none. Uses the saved config. |
| `unban` | `sender` | `{"sender": "bob", "lifted": bool}`: lifts an automatic ban and clears that sender's strikes. |
| `provision_channels` | | `{"channels": [...]}` |
| `notify_test` | | `{"sent": n, "failed": ["zane: not a contact ..."]}`. A test message to every target, whatever the event switches; error when nothing could be sent. |
| `update_check` | | `{"update": {...}}`, the same object as `runtime.update`. Asks GitHub for the latest full release now (the repository in openHop's `state.json`, else `texasmesh/openhop-openbot-plugin`). Error when GitHub can't be reached. |
| `update_now` | `version` (optional) | `{"started": true, "version": "X.Y.Z"}`, at once. Fetches the latest full release and installs it in the background the way automatic updates do (download, SHA-256 check, install through `plugin-manager.sock`, restart); `runtime.update.auto_state` shows the progress. Error when an update is already running, the latest isn't newer than the running version, or `version` isn't the latest. The page uses it when openHop's updater doesn't know the repository. |
| `corescope_regions` | | `{"regions": n, "partial": null \| "why"}`. Fetches CoreScope's region list now (`/api/scope-stats?window=7d` and `/api/scope-audit?window=1h`) and caches it in `data/corescope_regions.json`. Error when CoreScope or its region list (`corescope.regions`) is off, or the stats fetch fails; `partial` is set when only the repeater counts failed. The bot also fetches on start and every 6 hours. |
| `alert_zones` | | `{"started": true}`. Looks up the counties and forecast zones for the bot's own position (when `include_own_position`) and up to 25 0.1 degree cells (about 11 km) where nodes advertised a position in the last 30 days, in the background (one run at a time), and caches them in `data/nws_zones.json` for 30 days. Progress and the result are `runtime.alerts.suggest_job` and `runtime.alerts.suggestions`. Sends the rounded positions to weather.gov. |
| `alert_zone` | `code` | `{"zone": {"code": "COC491", "name": "Broomfield, CO", "state": "CO", "kind": "county"}}`. Looks up one code at weather.gov. Error when the code doesn't match `^[A-Z]{2}[CZ][0-9]{3}$` or isn't found. |
| `alerts_check` | | `{"active": [...], "would_announce": ["A3F9", ...]}`. Fetches the active alerts now and returns them with the codes that would be announced. Sends nothing on the mesh. At most once every 30 seconds. |
| `openbots` | none | `{"self": {...}, "peers": [...], "slot": 4, "agreed": {"mesh_s": 72, "floor": 0.25, "voters": 3}, "now": ..., "quiet_s": 23400, "share_max_hops": 10}`: the OpenBots page. `self` is this bot's status fields (as it would send them) with `name`, `pubkey`, `lat`, `lon` (the configured position, else the radio's) and `status_at`. `peers` are the OpenBots heard in the last 7 days (at most 200), each a `runtime.openbots.peers` row plus `lat`/`lon` from its node's advert (null when none), `km` from this node, `node_type`, `sharing` (shares the airtime budget with this bot) and `quiet` (no status for over 6.5 h). `agreed` is null when this bot doesn't share. |
| `jokes` | `q`, `sort` (`listed`, the file's order, or `text`), `desc`, `offset`, `limit` (1-100, default 50) | `{"jokes": [...], "matches": 12, "total": 1000, "offset": 0, "limit": 50, "error": null, "unused": 0}`: the jokes containing `q` (any case). `error` says why jokes.json can't be read; `unused` counts entries kept but not told. |
| `joke_add` | `text` | `{"added": "...", "total": 1001}`; refused when empty, over 200 bytes, starting with `!`, holding `@[`, or already listed. |
| `joke_delete` | `text` | `{"deleted": true, "total": 999}`; an error when no joke has that text. |
| `jokes_restore` | none | `{"restored": 3, "total": 1000}`: puts back the shipped jokes missing from the list; the operator's own stay. |
| `joke_test` | none | `{"reply": "..."}`: the next joke, as `!joke` would tell it. Sends nothing. |
| `sat_test` | `text` (what follows `!sat`, at most 80 characters) | `{"reply": "ISS for openbot: ...", "bytes": 61}`: what `!sat <text>` would answer, for this node's position or the place in the text, with the saved settings, whether or not the command is on. May fetch the satellite's elements from CelesTrak. Sends nothing on the mesh. |
| `usage` | `{"range": "24h"\|"7d"\|"30d"\|"90d"\|"1y"}` or `{"from": "YYYY-MM-DD", "to": "YYYY-MM-DD"}` | The usage report below. Dates are in `node.timezone`. |
| `advert` | `{"flood": true\|false}` (default `true`) | `{"sent": bool, "flood": bool}`. Error if the companion is not connected. |
| `nodes` | `q` (name, or the start of a key), `type`, `sort` (`name` `type` `last` `first` `hops` `snr` `adverts`), `desc` (bool; default newest/most first, names A-Z), `offset`, `limit` (at most 200) | `{"nodes": [{"pubkey", "name", "type", "first_heard", "last_heard", "hops", "snr", "path", "adverts", "latitude", "longitude"}], "total": n, "offset": n, "limit": n, "types": {"repeater": n, ...}}`: every node the bot knows, a page at a time. The page sends it with the last saved config, so unsaved edits are untouched. |
| `backups` | | `{"backups": [{"id": "20261211-231500-123", "saved_at": 1797030900.1, "version": "2.0.0", "reason": "" \| "before update to 2.1.0", "config_changes": ["commands +version", "limits"]}]}`, newest first. |
| `backup_get` | `id` | `{"id": "...", "config": {...}}`: that copy of `config.json`. |
| `channel_add` | `name` | `{"status": "listed"\|"already"\|"shown"\|"pending", "name": "#name", "heard": n}`. Tries a channel name (and shows it if hidden). Error for a name that isn't one. |
| `channel_hide`, `channel_show` | `name` | `{"changed": bool, "name": "#name"}`; `changed` is false when the channel isn't listed. |
| `channel_names` | | `{"names": n, "listed": n}`. Fetches CoreScope's channel names now and tries them. Error when discovery, its CoreScope names or CoreScope are off, or the fetch fails. |

`usage` reads the `usage` table in `openbot.db`: one row per request that
matched a command trigger (not messages that matched none, and not `test`
dry runs), kept 366 days. Result:

```json
{"tz": "America/Chicago", "from": 1731000000.0, "to": 1731086400.0,
 "label": "Last 24 hours", "bucket": "hour",
 "totals": {"requests": 12, "answered": 10, "skipped": 2},
 "commands": [{"id": "path", "trigger": "!path", "answered": 6, "skipped": 1}],
 "series": [{"t": 1731000000.0, "label": "14:00", "counts": {"path": 2, "ping": 1}}],
 "requesters": [{"name": "bob", "requests": 5}],
 "channels": [{"name": "#bot", "requests": 9}],
 "regions": [{"name": "*", "requests": 9}],
 "skipped": [{"reason": "cooldown", "count": 2}],
 "traffic": {"bucket": "hour",
             "totals": {"scoped": 30, "unscoped": 60, "unknown": 5, "direct": 0,
                        "messages": 95, "nudges": 2, "unscoped_pct": 66.7},
             "series": [{"t": 1731000000.0, "label": "14:00",
                         "counts": {"scoped": 3, "unscoped": 5, "unknown": 0, "direct": 0}}],
             "channels": [{"name": "#chat", "scoped": 20, "unscoped": 40, "unknown": 3,
                           "direct": 0, "nudges": 2, "messages": 63, "unscoped_pct": 66.7}],
             "regions": [{"name": "#co-den", "requests": 25},
                         {"name": "other regions", "requests": 5}]}}
```

`airtime` covers what the bot transmitted (the `tx_log` table, kept 366
days): every reply, follow-up, unscoped reply, announcement, manual send and
advert, as `sent`, `failed` (the companion refused it) or `dropped` (queue
full, or stale after 60 s):

```json
"airtime": {"bucket": "hour",
            "totals": {"sent": 57, "failed": 0, "dropped": 4, "bytes": 3900,
                       "airtime_ms": 25800.0, "unestimated": 0, "share_pct": 0.03},
            "busiest_hour": {"t": 1731099600.0, "label": "Nov 22 22:00",
                             "airtime_ms": 1800.0, "share_pct": 0.05},
            "kinds": [{"kind": "reply", "sent": 29, "failed": 0, "dropped": 1,
                       "bytes": 2000, "airtime_ms": 13000.0}],
            "series": [{"t": 1731000000.0, "label": "14:00", "counts": {"reply": 2}}]}
```

Sizes and airtime are estimates: the size from the text (the companion builds
the packet: header, region codes when scoped, channel hash, MAC and 16-byte
AES blocks over the timestamp, flags and `name: text`), the airtime from that
size with the radio settings the companion reports (frequency, bandwidth,
SF, CR) and `node.preamble_symbols`, using openhop_core's
`calculate_lora_airtime_ms`. A DM along a known route also carries its hop
hashes, which the bot can not see; they are not counted. `unestimated` counts
messages sent before the radio settings were known. `share_pct` is airtime
over the window; `busiest_hour` is the clock hour with the most. Only the
bot's own transmission is counted, not repeaters forwarding it.

Skip reasons are `banned`, `cooldown`, `rate limit`, `out of scope`,
`empty reply` or `other`. In `traffic`, `scoped` is a configured region or
`other`; `unscoped_pct` is unscoped over scoped plus unscoped, leaving out
`unknown` and `direct` (`null` when both are zero). An hour that straddles
the window's start counts in full.

`bucket` is `hour` for windows up to 48 h, else `day`. An unknown range, bad
dates, `from` after `to`, a window over 366 days, or a `from` in the future
comes back as the action's error.

## runtime.json

```json
{
  "id": "openhop.openbot", "version": "1.0.0",
  "timestamp": 1731170000, "started_at": 1731160000,
  "status": {"companion": "connected", "companion_host": "127.0.0.1",
             "companion_port": 5001, "active": true, "node_name": "alice-bot",
             "pubkey": "ab12...", "latitude": 39.9, "longitude": -105.3,
             "radio": {"freq_khz": 910525, "bw_hz": 250000, "sf": 10, "cr": 5,
                       "preamble": 16},
             "config_problems": []},
  "counters": {"rx_messages": 0, "rx_frames": 0, "commands": 0,
               "replies": 0, "skipped": 0, "tx_sent": 0, "tx_dropped": 0,
               "tx_queue": 0},
  "channels": [{"idx": 1, "name": "#bot", "ok": true}],
  "regions_seen": {"#co-den": 12, "*": 40, "?": 3, "direct": 1},
  "regions": {"window_days": 7, "scoped_packets": 5210,
              "watching": ["#co-den", "#co-fc"],
              "heard": [{"name": "#co-den", "packets": 412,
                         "last_heard": 1731170000, "verified": true}],
              "corescope": {"enabled": true, "fetched_at": 1731160000,
                            "error": null, "error_at": null, "partial": null,
                            "regions": [{"name": "#co-den", "packets": 1203,
                                         "repeaters": 9}]}},
  "activity": [{"ts": 1731170000, "kind": "reply", "channel": "#bot",
                "region": "#co-den", "sender": "bob", "text": "...",
                "detail": "path"}],
  "roster": {"nodes": 120, "repeaters": 40,
             "recent": [{"pubkey": "ab12cd34", "name": "RptA",
                         "type": "repeater", "last_heard": 1731170000,
                         "hops": 2, "snr": 5.5, "latitude": 39.9,
                         "longitude": -105.3}]},
  "builtins": [{"name": "path", "help": "..."}],
  "commands": [{"id": "path", "fires": 3, "last_fired": 1731170000}],
  "auto_bans": [{"sender": "bob", "since": 1731160000.0, "until": 1731246400.0,
                 "reason": "5 refusals by the per-sender cap in 600s"}],
  "update": {"running": "1.7.0", "latest": "1.7.0", "url": "https://github.com/...",
             "available": false, "checked_at": 1731170000, "error": null,
             "auto_state": null | {"version": "1.8.0", "state": "downloading" | "installing"
                                   | "restarting" | "failed", "error": null, "at": 1731170000}},
  "contacts": [{"name": "zane", "pubkey": "<64 hex>"}],
  "notify": {"sent": 3, "dropped": 0, "held": 1, "quiet": true,
             "notices": {"started": {"sent": 1, "last": 1731170000.1}},
             "webhooks": [{"name": "ops-discord", "host": "discord.com", "format": "discord",
                           "sent": 5, "failed": 1, "dropped": 0, "last_ok": 1731170000.1,
                           "last_error": "HTTP 429", "last_error_at": 1731169000.4}]},
  "tx": {"airtime_hour_s": 4.2, "budget_s": 36, "effective_budget_s": 18.0,
         "utilization": 0.24, "congestion_factor": 0.775, "fair_share_s": 24.0,
         "peers_sharing": 2, "budget_reason": "the mesh is 24% busy, 3 OpenBots share 72 s",
         "mesh_in_force_s": 72, "floor_in_force": 0.25, "voters": 3,
         "yielded": 1, "capped": 0, "quiet_waits": 7},
  "openbots": {"slot": 4, "status_at": 1731170000, "load_factor": 1.0,
               "peers": [{"pubkey": "<64 hex>", "name": "ZeBot", "version": "2.0.0",
                          "first_seen": 1731100000, "last_seen": 1731170000,
                          "status_ts": 1731169990, "hops": 3, "uptime_s": 86400,
                          "active": true, "airtime_s": 4.2, "budget_s": 36,
                          "replies": 12, "dropped": 0, "mesh_budget_s": 72,
                          "floor": 0.25}]},
  "discovery": {"enabled": true, "private_7d": 2, "candidates": 61, "samples": 40,
                "channels": [{"name": "#greeley", "source": "onair", "added_by": "bob",
                              "first_heard": 1731100000, "last_heard": 1731170000,
                              "hidden": false, "day": 4, "week": 31}],
                "corescope": {"enabled": true, "attempt_at": 1731160000,
                              "fetched_at": 1731160000, "error": null, "names": 49}},
  "alerts": {"enabled": false, "configured": false, "checked_at": null, "ok_at": null,
             "error": null, "clock_skew_s": null, "zones": 0,
             "sent_last_hour": 0, "max_per_hour": 4,
             "active": [{"code": "A3F9", "event": "Flood Warning", "severity": "Severe",
                         "area": "Broomfield, CO", "expires": 1797400000,
                         "state": "sent", "reason": "", "heard_from": ""}],
             "suggestions": [{"code": "COC491", "name": "Broomfield, CO", "state": "CO",
                              "kind": "county", "nodes": 12, "own": true}],
             "suggest_job": {"state": "idle", "done": 0, "total": 0, "error": null}},
  "satellites": {"cached": [{"number": 25544, "name": "ISS (ZARYA)", "epoch": 1797337327.5,
                             "fetched": 1797340000, "status": "fresh"}],
                 "builtin": {"iss": 25544, "so50": 27607}},
  "mailbox": {"processed": ["c-..."], "results": {"c-...": {"ok": true}}}
}
```

`regions.heard` lists every region with a count kept (30 days): `packets` is
the last `window_days` UTC days, `last_heard` the latest packet at all.
`verified` is `packets >= 3` and a Poisson tail below 1e-6, with
`scoped_packets / 65536` expected chance matches. `watching` is every region
the bot tests packets against. `corescope.regions` is empty, and `corescope.enabled`
false, when CoreScope or its region list (config `corescope.regions`) is off;
the list is also empty when the cached one came from another base URL.

`activity.kind` is one of `rx`, `reply`, `skip`, `nudge` (an unscoped
reply), `ban` (an automatic ban began or was lifted), `notify` (an operator
notification was queued), `announce`, `tx`, `error`. `contacts` is the
companion's contact list (up to 300), for picking notification admins.
`update` is the bot's own release check; `notify` counts notifications sent
and dropped by an hourly limit since start, how many are `held` for quiet
hours, whether it is `quiet` hours now, and under `notices` each
notification's `sent` count and `last` time since start (only those sent).
A `notify` activity entry's `detail` is the notification's id, followed by
`: held until quiet hours end` or `: held, sent now` for a held one.
`notify.webhooks` has one entry per
webhook target, with its `name`, `host` (never the URL), `format`, and counts
since start of `sent`, `failed` and `dropped` (queue full); `last_ok` and
`last_error_at` are timestamps and `last_error` a short reason (`HTTP 404`,
`timed out`, `connection failed (...)`), `null` until they happen. `tx.airtime_hour_s` is airtime
used in the last hour and `budget_s` the configured cap. `effective_budget_s` is
the budget in force now: `min(budget_s, max(fair_share_s, what the peers left))
× congestion_factor`. `utilization` is the share of the last 10 minutes the radio
heard something on air (0-1), and `congestion_factor` the share of the budget
that leaves (1 up to 0.10, `limits.congestion_floor` from 0.30). `fair_share_s`
is the shared budget divided among `peers_sharing` + 1 OpenBots, null when
sharing is off. `mesh_in_force_s` and `floor_in_force` are the shared budget
and floor in use (the median of `voters` votes, this bot's included; `voters`
is 0 when it doesn't share, and `mesh_in_force_s` 0). A peer's `mesh_budget_s`
and `floor` are its votes, null for a version before 2.3.0. `budget_reason` says in words why the budget is below
`budget_s`, or is empty. `yielded`, `capped` and `quiet_waits` count replies
left to another bot, frames dropped at the airtime budget and frames that
waited for quiet air since start. `activity` holds the newest 100 entries, newest last.
`roster.recent` holds up to 50 nodes, newest first.
`satellites.cached` lists the satellites `!sat` has elements for, most
recently asked about first: `epoch` is when the elements were valid (null when
CelesTrak had none), `fetched` when they were fetched, and `status` is
`fresh`, `stale` (refresh overdue, or elements over 14 days old, which are
not used) or `none` (CelesTrak has no such object). `satellites.builtin` is the
built-in short names (name: NORAD number), for the page to list.

`alerts` is the weather alerts state. `configured` is `enabled` with a channel
and at least one zone. `checked_at` is the last attempt and `ok_at` the last
good answer from weather.gov (unix, `null` until they happen); `error` is a
short reason after a failed check, else `null`. `clock_skew_s` is the bot's
clock minus weather.gov's, in seconds. `zones` is the number of areas set and
`sent_last_hour` the announcements sent in the last hour. `active` lists the
alerts in force for the areas: `code` is the 4-hex code in the announcement,
`state` is `pending` (waiting to send), `sent`, `heard` (another OpenBot sent it
first; `heard_from` names it), `skipped` (wanted but not sent) or `seen`
(recorded, not announced), and `reason` says why for the last two (`cap`,
`airtime`, `off`, `stale`, `baseline`, `suppressed`, `quiet`). `suggestions`
and `suggest_job` are the result and progress of `alert_zones`
(`state` is `idle`, `running`, `done` or `error`).

## Updates (openHop's API, not the bot)

The Updates card's check and **Update now** button (Node & companion page, and the notice above every page) call openHop's plugin
updater directly; the bot is not involved and `runtime.json` only matters
for spotting the new version after a restart. The exception: when openHop has
no repository recorded, or offers nothing newer while the bot's own check
finds a newer release, the card uses the bot's `update_check` and
`update_now` actions instead (see the mailbox table).

| Call | What the page uses |
|---|---|
| `GET /api/plugins/updates?id=openhop.openbot[&refresh=1]` | `installedVersion`, `latestVersion`, `updateAvailable`, `repository` (null for a wheel install with no recorded repository; the reply then carries a `reason`), `releaseTag`, `releaseUrl`, `releaseNotes` (only when an update is available). openHop caches GitHub's answer for 10 minutes; `refresh=1` skips the cache. |
| `POST /api/plugins/update {"id": "openhop.openbot", "version": "<latestVersion>"}` | Downloads the release's single `.whl`, stops the plugin, installs it, starts it again. Returns `{"plugin": {...status...}}` when done. The version is pinned to the one the user confirmed. |

After the POST, or if it times out (HTTP 502/504, `outcome: "unknown"`, or a
dropped connection), the page polls `runtime.json` until `version` equals the
target and `timestamp` is fresh, then reloads, because the page itself ships
in the new release.
