<p align="center"><img src="assets/logo.png" alt="OpenBot" width="360"></p>

# openhop-openbot-plugin

**OpenBot** is a MeshCore command bot that runs as a plugin on your
[openHop](https://openhop.dev) Repeater. It shares the repeater's radio, joins
the mesh as its own node, and answers commands. It runs entirely on the
repeater, with no server.

**Official site: [openbot.party](https://openbot.party)**, with the install
guide step by step, where OpenBot came from, and how it keeps its airtime down.

## Kind to the mesh

Airtime is shared by everyone on the mesh, and every repeater sends a flood on
again, so one reply costs far more than the bot's own transmission. OpenBot is
built to use as little as it can:

- **It waits its turn.** It sends only when the channel has gone quiet, keeps a
  strict hourly airtime budget (1% by default) that survives restarts, sends
  long replies as small packets, and never replies on a protected channel
  (Public is one by default).
- **OpenBots coordinate with each other.** When several hear the same request,
  the nearest one answers and the others stay quiet. OpenBots within 10 hops
  split one hourly airtime budget, set by a vote among them, so more bots in an
  area doesn't mean more bot traffic.
- **It backs off when the mesh is busy.** Each bot measures how busy the channel
  is from what its radio hears, and uses less of its budget as it fills up. All
  the OpenBots hearing the same mesh back off together.
- **Weather alerts are capped, sent once and shared.** Each alert goes out as
  one short line, at most a few an hour, and an OpenBot that hears another
  announce it first stays quiet.

The coordination sends no extra packets: it uses the signed status OpenBots
already share on `#openbot`, and what each radio hears. The details are in
[Sharing the air](docs/SETUP.md#sharing-the-air).

## Commands

| Command | Reply |
|---|---|
| `!path` | The hops your message took and about how far it travelled, with an optional map link |
| `!ping` | Hop count and time in flight |
| `!seen <name>` | When a node was last heard |
| `!whois <hash>` | Node names for a hop hash |
| `!stats` | Roster and traffic counts, and the bot's airtime this hour |
| `!wx <place>` | Weather forecast (off by default) |
| `!alerts` | Active National Weather Service alerts for the areas you set, US only (off by default) |
| `!sat <name> [place]` | The next pass of a satellite (ISS, SO-50, any NORAD number), predicted on the node (off by default) |
| `!help` | The list of commands |
| `!about` | What the bot is and the version it runs |
| `!version` | Just the version: `openbot 2.0.0` |
| `!region` | Whether your message carried a region, as the bot heard it |
| `!me` | What the bot knows about you: this message's hops and SNR, your adverts, distance |
| `!channel` | Hashtag channels active nearby (`add #name` to suggest one) |
| `!openbots` | The other OpenBots on #openbot, from their signed status (answers only there) |
| `!airtime` | The bot's airtime: this hour against its budget, and in 24 hours |

On a new install every command starts **off**: switch on the ones you want,
and add your own, on the plugin's **Commands** page in the openHop web UI. Your
choices are kept through upgrades and restarts, and a built-in command that is
new in an upgrade arrives off. The exception is `!openbots`, which is always
on, and only on #openbot. Two kinds of old config keep the pre-2.4.0 rule,
where built-ins were on except `!wx`, `!alerts`, `!sat`, `!joke` and `!airtime`: a
`config.json` with no `commands` list runs the shipped commands that way, and
one saved before 2.0 (no `commands_offered`) gets each new built-in that way.
`!about` links to [openbot.party](https://openbot.party).

## Features

**Setup and control**

- One-click setup: **Connect** creates the bot's own companion from the plugin page (no keygen, no `config.yaml`, no restart), with **Turn off**, **Rotate key** and **Remove**
- One-click updates from GitHub releases, or optional automatic updates that check each release's SHA-256 before installing
- Config backups on every change, with one-click restore from the plugin page

**Answering**

- Custom commands with reply templates ([docs/TEMPLATES.md](docs/TEMPLATES.md)), and aliases; new built-in commands reach existing installs
- Scope commands by channel, region, DM or hop count. The bot never replies on a protected channel, and Public is protected by default. You can remove it from the list; please don't: every node in range hears Public.
- Long replies go out as numbered parts of at most 160 bytes, spaced apart, and anyone who missed one can send `2/3` to get it again
- Scheduled announcements
- Scheduled adverts (whole mesh once a day by default, or neighbours only, or off), so people can add the bot as a contact and DM it

**Good on the air**

- Waits for a quiet channel, keeps an hourly airtime budget that survives restarts, and lets the nearest bot answer when several hear the same request
- Shares the air: uses less of its budget as the mesh gets busy (measured from what the radio hears, at no extra airtime), and splits one hourly budget with the OpenBots nearby, on settings they vote on
- Joins `#openbot` in a free channel slot (never overwriting one), where OpenBots share a signed status that chat apps don't show: each lists the others (`!openbots`), backs off when its neighbours are busy, and says when a neighbour runs a newer version
- Per-sender limits that follow the sender across channels; admins who skip them
- Bans by regular expression, and optional automatic bans for senders who keep hitting the limits
- Optional, rate-limited replies telling senders their message had no region

**Seeing the mesh**

- Channel discovery: the hashtag channels active nearby, confirmed by decrypting traffic the radio hears (the decrypted text is never stored; see [Privacy](#privacy)), with `!channel` and a notification when a new one turns up
- NOAA weather alerts (US only): National Weather Service alerts for areas picked from where the mesh's nodes are, announced once on one channel and shared between OpenBots, plus `!alerts`. Best effort only, not an official warning system; use NOAA Weather Radio or Wireless Emergency Alerts ([docs/WEATHER_ALERTS.md](docs/WEATHER_ALERTS.md))
- Satellite passes: `!sat iss`, `!sat so-50 Karlsruhe` or any NORAD number, for a place, the sender's advertised position or the node, worked out on the node from CelesTrak orbit data; nobody's position leaves it ([docs/SETUP.md](docs/SETUP.md#satellite-passes-sat))
- Every node the bot has heard: search, sort, page through, positions on a map
- A region table that pulls the regions CoreScope knows and marks the ones this radio has verified on air
- Channel traffic by region: how much of each channel's traffic has no region
- Usage charts for each command, user, channel and region, and the airtime the bot uses
- Operator notifications by channel, by DM, or to a Discord, Slack or JSON webhook: fifteen notifications (a new release, a ban, the bot started, a new channel found, problems), each with its own switch, destinations, repeat time, limit and wording, plus quiet hours

## Privacy

By default OpenBot keeps no message text. It keeps:

- **Message counts, with no text.** For each channel or DM message heard: the sender, time, channel, region and hop count, for 7 days. This feeds `!me`, `!stats`, top senders and the usage charts. Only the `{lastmsg}` reply token needs the words, and it answers "this bot doesn't keep message text".
- **The node roster:** every node heard (name, type, position if advertised, last heard, hops, SNR, advert count), for 60 days.
- **Encrypted discovery samples.** [Channel discovery](docs/SETUP.md#channel-discovery-channel) keeps up to 2048 packets of channel traffic the bot couldn't decrypt (at most 8 per channel hash), still encrypted, for up to 7 days, so a channel name suggested later can be checked against them. Once a name decrypts a packet, the decrypted text is discarded. These are encrypted, but a hashtag channel's key comes from its public name, so anyone who guesses the name can read them.
- **Usage stats:** one row per command request, and traffic and airtime counts, for up to a year. Who asked is kept as long by default; set `privacy.usage_sender_days` (0-366) to remove names sooner and keep the counts.

Set `privacy.message_text_days` (default 0) on the **Moderation** page (**Message text**) to keep message text, so `{lastmsg}` works. It accepts 0-30, but message rows are deleted after 7 days, so 7 days is the most text is kept. Lowering it erases older text at once, and the database zeroes the deleted bytes on disk. Upgrading to 2.5.0 deletes all stored message text, because the default is 0. See [docs/CONTRACT.md](docs/CONTRACT.md#privacy).

## Install

You need openHop Repeater 1.1.4 or newer with plugins turned on. The
step-by-step guide, with pictures and setup for Raspberry Pi, Docker and
Kubernetes, is on **[openbot.party](https://openbot.party)**.

1. Install it. The recommended way is
   [openCatalog](https://github.com/texasmesh/openhop-opencatalog-plugin), a plugin
   that installs and updates other plugins from a checked catalogue: install
   its wheel on the repeater's **Plugins** page, enable it, and press
   **Install** on OpenBot's row. Or download OpenBot's wheel from
   [Releases](https://github.com/texasmesh/openhop-openbot-plugin/releases),
   upload it on **Plugins** and press **Enable**.
2. Open OpenBot's page. On **Overview** (or the **Companion** card on **Node & companion**), press **Connect**: it
   creates the bot's own companion (a companion accepts only one client at a
   time) with a new key, and points the bot at it. No `config.yaml` edit, no
   restart.
3. On **Node & companion**, set the node name and position; on **Regions &
   scope**, the regions; on **Channels**, the channels; on **Commands**, switch
   on the commands you want (they all start off). Save.

The full walkthrough is in [docs/SETUP.md](docs/SETUP.md).

`v*` releases are stable. The `edge` release is rebuilt on every push to `main`.

## Docs

- [openbot.party](https://openbot.party): the official site and install guide
- [SETUP.md](docs/SETUP.md): install, configuration, troubleshooting
- [COMMANDS.md](docs/COMMANDS.md): every built-in command, where it answers, its limits
- [WEATHER_ALERTS.md](docs/WEATHER_ALERTS.md): NOAA weather alerts and `!alerts`
- [TEMPLATES.md](docs/TEMPLATES.md): reply template syntax and examples
- [CONTRACT.md](docs/CONTRACT.md): `config.json`, `runtime.json` and the command mailbox
- [DESIGN.md](docs/DESIGN.md): what OpenBot must never do, its airtime rules and threat model
- [ATTRIBUTION.md](docs/ATTRIBUTION.md): licenses, data sources and what leaves the repeater
- [CHANGELOG.md](CHANGELOG.md): what changed in each release

## Development

```bash
pip install -e ".[dev]"
pytest -q
```

## Credits

- Weather data by [Open-Meteo.com](https://open-meteo.com/), licensed under
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
- Weather alerts from the [National Weather Service](https://www.weather.gov/)
  (api.weather.gov), US government data in the public domain.
- Place search by [Nominatim](https://nominatim.org/). Data ©
  [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), under
  the [ODbL](https://opendatacommons.org/licenses/odbl/).
- [Dhovin's meshhub-bot-openhop](https://github.com/Dhovin/meshhub-bot-openhop/)
  set the openHop plugin pattern this follows.
- [Porchlight](https://github.com/mutiny19/porchlight-openhop-plugin) inspired
  several 2.0 features (ideas, not code).

Every service, library and license, and what data leaves the repeater, is in
[docs/ATTRIBUTION.md](docs/ATTRIBUTION.md) and on the plugin page's **About**
page.

## Support

If OpenBot is useful to you, you can [buy me a coffee](https://buymeacoffee.com/zfouts).

## License

MIT. See [LICENSE](LICENSE).
