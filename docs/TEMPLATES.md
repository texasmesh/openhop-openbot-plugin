# Reply templates

A command's `reply`, and an announcement's `text`, is a template: plain text
with `{placeholders}`.

## Syntax

- `{name}` inserts a context value or runs a built-in with no argument.
- `{name some text}` passes `some text` to the built-in: `{seen bob}`.
- **Nesting.** Two passes run, so one level works: `{roll {args}}`. Deeper
  levels stay literal.
- **Unknown names stay literal.** `{nosuch}` is sent as `{nosuch}`, which makes
  typos easy to spot in a test.
- **Failures render as `∅`.** A built-in that raises produces `∅`; the rest
  of the reply still goes out.
- **Brace neutralising.** Inserted values have `{` and `}` turned into `(` and
  `)`, and newlines into spaces. A node that names itself `{stats}` cannot
  inject a placeholder.
- **Byte cap.** The result is trimmed and clamped to what the reply's parts
  can hold (`limits.max_parts` packets of at most `limits.max_packet_bytes`;
  see CONTRACT.md, Sending), cut on a character boundary. A reply longer than
  one packet goes out as numbered parts. Non-ASCII characters cost 2 to 4
  bytes each.
- A reply that renders empty is not sent.

Try a template offline:

```bash
openhop-openbot render "pong {sender} {roll 2d6}" --sender bob
```

It prints the result and its byte count. Roster built-ins see an empty roster.

## Built-ins

| Name | What | Example output |
|---|---|---|
| `{sender}` | Who sent the command | `bob` |
| `{args}` | Text after the trigger | `2d6` |
| `{channel}` | Channel, `dm` for a DM | `#bot` |
| `{region}` | `#name`, `*`, `?` or `direct` | `#co-den` |
| `{region_tag}` | ` [#name]` if region-scoped, else empty | ` [#co-den]` |
| `{gateway}` | This bot's node name | `alice-bot` |
| `{snr}` / `{rssi}` | Signal the request was heard at, `?` if unknown | `5.5` |
| `{took}` | Seconds from the sender's own timestamp on the message to when this node heard it, one decimal. `?` without a timestamp, or when the sender's clock is ahead of ours or over an hour behind | `4.6` |
| `{hops}` | Hop count | `3` |
| `{time}` / `{date}` | Local time / date (node timezone) | `14:05 CST` / `2026-11-09` |
| `{path}` | Hop count, approximate distance (`node.units`: mi or km; `~` only when the requester, every relay and this node all have positions, else `>` for the part measured; left out when nothing has one) and hop hashes of the request; with `corescope.enabled`, plus a short link to the route on CoreScope's map | `@[bob] [3h] ~14.2mi 1a2b,6e7f,c8d9 https://v.gd/AbC123` |
| `{pathbot}` | Alias of `{path}` | same |
| `{pathnames}` | Resolve the request's hops to names and distance. With `corescope.enabled`, CoreScope's nodes are added to the roster for the lookup | `@[bob] [3h] ~14.2mi RptA>RptB>c3d4?` |
| `{route}` | Raw hop hashes | `a1b2>c3d4` |
| `{seen NAME}` | When a node was last heard | `RptA (repeater) 5m ago 2h` |
| `{whois HEX}` | Names for a hop hash prefix (2-8 hex chars, up to 3) | `RptA, RptC` |
| `{stats}` | Roster counts, and this bot's airtime in the last hour against its hourly budget | `120 nodes / 40 repeaters / 310 msgs 24h / airtime 4.2s of 36s 1h` |
| `{online}` | Heard in the last hour | `18 nodes heard in 1h (6 repeaters)` |
| `{new_nodes}` | First heard in 24h | `new 24h: Zed, Amy` |
| `{lastmsg NAME}` | Last thing a node said | `bob 3m ago in #bot: hi` |
| `{top_talkers N}` | Busiest senders, 24h (N up to 5, default 3) | `bob(12) / amy(7)` |
| `{top_relays N}` | Busiest relays in heard paths, 24h | `RptA(40) / RptB(22)` |
| `{forecast PLACE}` / `{wx PLACE}` | Open-Meteo forecast for a postal code, city or `lat,lon` anywhere, geocoded with OpenStreetMap Nominatim (see `weather.*` in SETUP). No argument replies with usage | `Karlsruhe, DE: 7C Lt rain, wind 1km/h \| Today 9/7C Lt showers 73% \| Wed 13/8C Lt showers 75%` |
| `{satpass NAME [PLACE]}` / `{sat …}` | The next pass of a satellite (one packet): a short name (`iss`, `so-50`, your own on the Satellites page) or a NORAD number, over the place given, else the sender's advertised position, else this node. Predicted on the node from CelesTrak elements (see `satellites.*` in SETUP); `vis` marks a pass you can see by eye. No argument replies with usage | `ISS for you: Tue 19:42 NW>SE 67° 6m vis` |
| `{alerts}` | Active National Weather Service alerts in the areas set under **Weather alerts**, from the last check (refreshed when over 5 minutes old). When the last good check is over 10 minutes old it says so instead of "no active alerts". US only; see [SETUP.md](SETUP.md#weather-alerts-noaa) | `alerts as of 14:02: Flood Warning (Broomfield, CO) til 9:30 AM` |
| `{roll 2d6}` / `{roll 100}` | Dice, up to 20 dice | `2d6: 3+4 = 7` |
| `{pick a, b, c}` | One of the options | `b` |
| `{8ball}` | Magic 8-ball | `outlook good` |
| `{joke}` | A random joke from the list on the **Jokes** page; none repeats until all have been told | `Why do repeaters sit on hills? For the view.` |
| `{help}` | Triggers of enabled commands | `cmds: !path !ping !seen` |
| `{uptime}` | Bot uptime | `up 3d04h` |
| `{airtime}` | This bot's time on air in the last hour against the hourly budget in force (lower than the configured cap when OpenBots share the air or the mesh is busy), and in the last 24 hours. A `~` marks a figure that includes sends with no estimate (radio settings not known yet), each counted as 1 s. The percentage is left out when the budget is 0 | `airtime 4.2s of 36s this hour (12%), 38.2s in 24h` |
| `{version}` | Plugin version | `openbot 1.0.0` |
| `{openbots}` | The OpenBots whose signed status was heard on #openbot in the last 7 days, this one first | `openbots: AspenMeadowBot 2.0.0 (me), ZeBot 2.0.0` |
| `{channels}` | Hashtag channels heard nearby (channel discovery). With `add #name`, tries a name; with `del #name`, hides one (discovery admins, by DM) | `channels: #wardriving, #test*, #greeley (* heard here)` |
| `{region_check}` | How the request was scoped, as the radio heard it: a configured region, a region this node doesn't know (with the ones it does, when they fit), no region, a direct route, or couldn't tell (the packet was not matched) | `@[bob] heard with no region: every repeater passes it on, across the whole mesh. Set a region in your app to keep it local` |
| `{me}` | What this node knows about the sender: this message's hops and SNR, their adverts, distance from this node (or whether a position is on file), and messages heard from them in 24 h. A DM sender is found by key, a channel sender by exact name (several nodes with the name are flagged). Detail is dropped from the end to fit | `@[bob] this msg 2 hops, SNR 6.5, first advert 12d ago, last 3h ago, 14.2mi from here, 23 msgs in 24h` |
| `{about}` | What the bot is: OpenBot and its version, uptime, the trigger of the enabled `{help}` command (left out when there is none) and the website (https://openbot.party). Uptime, then the help pointer, then the link are dropped if it would not fit one message | `OpenBot 1.3.0: MeshCore command bot for openHop Repeater. Up 3d04h. !help for commands. https://openbot.party` |

## Notification wording

An operator notification's **Wording** (the Notifications page) is a smaller
kind of template. It has no built-ins: only that notification's own
placeholders, which the page lists under the box and
[CONTRACT.md](CONTRACT.md#operator-notifications) lists in its shipped
wording, for example `{sender}`, `{channel}` and `{reason}` for *A banned
sender was ignored*.

- A placeholder the notification does not have is a config problem, and the
  shipped wording is used until it is fixed.
- The text is one line of at most 200 characters, can't start with `!` and
  can't hold `@[`. If a value (a sender's name, say) would make the message
  start with `!`, the shipped wording is sent instead.
- Values have braces and line breaks neutralised, as in replies, and the
  result is cut to one packet of 160 bytes.

## Worked examples

### Ping

```json
{"id": "ping", "trigger": "!ping", "enabled": true,
 "reply": "@[{sender}] pong! {hops} hops traversed, took {took} seconds.",
 "cooldown_s": 10}
```

`!ping` from bob at 4 hops: `@[bob] pong! 4 hops traversed, took 4.6 seconds.`

`{took}` relies on the sender's clock. Its timestamp is whole seconds, so
treat the figure as good to about a second; a sender with an unset or wrong
clock gets `?`. For a signal report instead, use
`@[{sender}] pong {hops}h snr {snr} via {gateway}{region_tag}`, which gives
`@[bob] pong 2h snr 5.5 via alice-bot [#co-den]`.

### Path

```json
{"id": "path", "trigger": "!path", "enabled": true, "reply": "{path}",
 "cooldown_s": 10}
```

Gives `@[bob] [3h] 1a2b,6e7f,c8d9 https://v.gd/AbC123`. The built-in already addresses the
sender, so the template is just `{path}`. See
[SETUP.md](SETUP.md#path) for how to read it.

### Dice with the user's arguments

```json
{"id": "roll", "trigger": "!roll", "reply": "@[{sender}] {roll {args}}"}
```

`!roll 2d6` gives `@[bob] 2d6: 3+4 = 7`. With no argument it rolls `1d6`.

### Weather announcement with cron

```json
{"id": "wx-morning", "enabled": true, "channel": "#bot", "region": "#co-den",
 "schedule": "0 7 * * 1-5",
 "text": "{forecast 80538}"}
```

Weekdays at 07:00 in `node.timezone`, scoped to `#co-den`. An announcement
has no requester, so name the place in the template. Use `"schedule": "every 6h"` for a plain interval. Mind the 160 byte
cap: if a forecast is long, the end is cut. Test first with `announce_now`
from the UI.

## Notes

- `{pathbot}` is an alias of `{path}`. `{pathnames}` gives names and distance
  inline.
- Roster functions (`{seen}`, `{stats}`, `{online}`, `{new_nodes}`,
  `{lastmsg}`, `{top_talkers}`, `{top_relays}`) count only what this radio
  heard. Messages are counted for 7 days and nodes kept 60. `{lastmsg}` also
  needs message text, which OpenBot keeps only if **Message text** (on the
  Moderation page) is set above 0 days; at 0, the default, it answers
  "this bot doesn't keep message text".
