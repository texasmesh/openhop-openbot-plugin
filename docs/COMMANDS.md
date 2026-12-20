# Commands

What people can ask your bot, how to turn each command on, and where it
answers. [SETUP.md](SETUP.md) has the detail for every command and setting;
this page is the short reference.

## Turning commands on

Every command ships **off** (since 2.4.0). Switch on the ones you want, and
add your own, on the plugin's **Commands** page in the openHop web UI. Your
choices survive upgrades and restarts, and a command that is new in an upgrade
arrives off. (A config saved before 2.0, or one with no command list at all,
keeps the older rule: built-ins on, except `!wx`, `!alerts`, `!sat` and
`!joke`. See [CONTRACT.md](CONTRACT.md#commands).)

The one exception is `!openbots`, which is always on, and only in #openbot.

## The built-in commands

Triggers match at the start of the message, ignoring case. The cooldown is
the default, per sender; change it on the Commands page.

| Command | What it answers | Arguments | Cooldown |
|---|---|---|---|
| `!path` | The hop count, about how far your message travelled (mi or km, as set on the Node page) and the hop hashes it took to reach this bot, with a map link when CoreScope is set up | None | 10 s |
| `!ping` | `pong!`, the hop count and how long the message took | None | 10 s |
| `!seen <name>` | When a node was last heard, and its hop count | A node name: `!seen Bob`. Without one: `seen who?` | 10 s |
| `!whois <hex>` | The node names that match a hop hash | 2 to 8 hex digits: `!whois 1a2b`. Anything else: `whois <hex-prefix>` | 10 s |
| `!stats` | Roster and traffic counts: nodes, repeaters, messages in 24 hours, and the bot's airtime in the last hour against its hourly budget | None | 30 s |
| `!wx <place>` | Current weather and a three-day forecast, anywhere | A postal code, city or coordinates: `!wx 80538`, `!wx Karlsruhe`, `!wx 39.9,-105.3`, `!wx 80538 DE`. Without one it shows usage | 60 s |
| `!alerts` | Active National Weather Service alerts for the areas you set (US only). See [Weather alerts](WEATHER_ALERTS.md) | None | 60 s |
| `!sat <satellite> [place]` | The next pass of a satellite, in one packet | A name or NORAD number, then an optional place: `!sat iss`, `!sat so-50 Karlsruhe`, `!sat 25544 39.9,-105.3`. With no place it uses your advertised position, then the bot's | 60 s |
| `!joke` | A random joke from the bot's list | None | 30 s |
| `!help` | The triggers of the commands that are on | None | 30 s |
| `!about` | What the bot is, its version and uptime | None | 30 s |
| `!version` | Just the version, such as `openbot 2.15.0` | None | 30 s |
| `!region` | Whether your message carried a region, as the bot heard it | None | 30 s |
| `!me` | What the bot knows about you: this message's hops and SNR, your adverts, your distance | None | 30 s |
| `!channel` (also `!channels`) | The busiest hashtag channels heard nearby | `!channel add #name` suggests one (anyone). `!channel del #name` hides one (admins, by DM) | 10 s |
| `!openbots` | The OpenBots heard on #openbot, from their signed status | None | 30 s |
| `!airtime` | How long the bot transmitted in the last hour, against its hourly airtime budget, and in the last 24 hours: `airtime 4.2s of 36s this hour (12%), 38.2s in 24h`. A `~` marks a figure that includes sends whose length could not be estimated | None | 30 s |

For more on a command, see its section in SETUP.md: [`!path`](SETUP.md#path), [`!about`](SETUP.md#about),
[`!region`](SETUP.md#region), [`!me`](SETUP.md#me),
[`!wx`](SETUP.md#weather-wx), [`!sat`](SETUP.md#satellite-passes-sat),
[`!joke`](SETUP.md#jokes-joke) and
[`!channel`](SETUP.md#channel-discovery-channel).

## Where commands answer

A command fires only when its channel, region, DM and hop checks all pass.
Each has a global setting and a per-command one, and the per-command one
replaces the global one when set.

- **Channels:** which of the bot's channels it answers on. The shipped default
  is `#bot` only.
- **Regions:** which regions a request may carry, and whether unscoped
  requests count.
- **DMs:** whether it answers direct messages. Each command's row has its own
  **DMs** switch next to **Channels**, so a command can answer DMs while it is
  off on channels. To silence a command completely, switch off both.
- **Max hops:** the farthest a request may have travelled.

The bot never replies on a channel listed in `scope.protected_channels`,
even if a command lists it. Public is on that list by default. An operator can
take it off, and then a command that covers Public answers there: leave it on. Open a command on the
Commands page to set **Where it answers**.

Full detail is in [Scoping](SETUP.md#scoping) and [Regions](SETUP.md#regions).

## Cooldowns and limits

- Each command has its own **cooldown** per sender.
- Every sender is also held to a short gap between any two commands and a cap
  on answered commands per window.
- **Admins** skip the cooldowns and the cap. The airtime budget still applies.
- **Bans** make the bot ignore a sender completely.

See [Per-sender limits](SETUP.md#per-sender-limits),
[Admins](SETUP.md#admins) and [Bans](SETUP.md#bans).

## Yielding

Some commands wait a moment before answering and stand down if another bot
answers the requester first, so the nearest bot replies. This is for answers
that are the same from any bot: `!seen`, `!whois`, `!wx`, `!sat`, `!joke`,
`!help` and your own commands. Commands that depend on this bot (`!path`,
`!ping`, `!me` and the like) and `!alerts` answer at once. Each command has a
**Yield to other bots** setting under **More options**. See
[Airtime limits](SETUP.md#airtime-limits).

## Custom commands and aliases

On the Commands page you can add your own commands with a reply template, and
give any command **aliases**: other triggers for it, such as `!p` for
`!path`. An alias shares the command's cooldown, and `!help` lists only the
main trigger. Templates are described in [TEMPLATES.md](TEMPLATES.md).

## Long replies

A reply longer than one packet goes out as numbered parts: `@[bob] 1/3 ...`,
then `2/3`, all parts or none. Anyone who missed one can send `2/3` (or
`2 of 3`) within 10 minutes to get that part again.
