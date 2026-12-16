# Setup

For openHop Repeater 1.1.4 or newer, which has the Plugins page. The plugin
manager runs the bot, restarts it, keeps its settings and shows its log.

OpenBot's official site, **[openbot.party](https://openbot.party)**, has the
same install guide with pictures of each screen. This file is the full
reference: every setting, and how each part works.

## What you need

- An openHop repeater that already works and hears your mesh.
- Its web dashboard, usually at `http://<repeater-ip>:8000` (for example
  `http://192.168.1.50:8000`).
- Internet access on the repeater, to download plugins and their
  dependencies: `github.com`, `raw.githubusercontent.com` and `pypi.org`.
  Weather lookups (`!wx`, which calls Nominatim and Open-Meteo) also need it
  at run time, as do the optional CoreScope map links (for the link shortener).
- To get openHop ready for plugins (below), a way to type commands on the
  repeater: its keyboard and screen, or SSH (`ssh pi@192.168.1.50`).

## Before you start: get openHop ready for plugins

Plugins need openHop Repeater 1.1.4 or newer. If the dashboard already has a
**Plugins** page, skip to step 1. Otherwise follow the steps for how you run
openHop. openHop's own guides come first: if anything here doesn't match what
you see, follow the [openHop install
guide](https://docs.openhop.dev/projects/openhop-repeater/installation/) or
[Docker guide](https://docs.openhop.dev/projects/openhop-repeater/docker/).

**Raspberry Pi, PC or virtual machine** (installed with
`sudo bash ./manage.sh install`):

```bash
cd ~/openhop_repeater        # or: git clone https://github.com/openhop-dev/openhop_repeater.git
git pull
sudo bash ./manage.sh upgrade
systemctl is-active openhop-plugin-manager   # should print: active
sudo systemctl enable --now openhop-plugin-manager   # if it doesn't
```

Run the upgrade from the terminal at least once, even if you normally upgrade
from the dashboard: the terminal upgrade also installs the service that runs
plugins. Your settings are kept.

**Docker Compose.** The plugin service runs inside the container, so there is
nothing extra to install. Check that `docker-compose.yml` keeps openHop's data
folder, or your plugins disappear whenever the container is recreated:

```yaml
volumes:
  - openhop-repeater-config:/etc/openhop_repeater
  - openhop-repeater-data:/var/lib/openhop_repeater
```

Then `docker compose pull` and `docker compose up -d` (in Portainer: update the
stack with **Re-pull image and redeploy** on). Never run
`docker compose down -v`: `-v` deletes your settings, plugins and their data.
OpenBot needs no extra ports, and `OPENHOP_PLUGIN_MANAGER: "0"` turns plugins
off, so don't set it.

**Kubernetes.** openHop doesn't publish manifests; build one from the same
image (`openhop/openhop-repeater:main`). Check that it runs exactly one pod
(`replicas: 1`, `Recreate` strategy), keeps both `/etc/openhop_repeater` and
`/var/lib/openhop_repeater` on persistent volumes with `fsGroup: 15888`, has
access to the radio (pinned to its node, device passed through), and can reach
`github.com`, `raw.githubusercontent.com` and `pypi.org`. There's an example
manifest on [openbot.party](https://openbot.party). Restart the deployment to
pull the newest image.

The dashboard now has **Plugins**.

## Step 1. Install OpenBot

### With openCatalog (recommended)

[openCatalog](https://github.com/zfouts/openhop-opencatalog-plugin) is a
plugin that installs and updates other openHop plugins from a catalogue on
GitHub ([zfouts/opencatalog](https://github.com/zfouts/opencatalog) by
default). Every entry is pinned to an exact version and SHA-256, and it refuses
a file that doesn't match.

1. Download openCatalog's `.whl` from its [releases
   page](https://github.com/zfouts/openhop-opencatalog-plugin/releases) (under
   **Assets** on the newest release). Keep it as it is; don't unzip it.
2. On **Plugins**, press **Install wheel**, then **Browse…**, pick the file and
   press **Install**. It takes a minute or two on a Raspberry Pi, then
   openCatalog appears as `DISABLED`.
3. Press **Enable** on openCatalog, then open its page (the **Open** button in
   the Actions column).
4. On its **Browse** tab, press **Install** on OpenBot's row. openCatalog
   downloads it, checks the file, installs it and turns it on. (A row showing
   **Enable** means OpenBot is already installed but off: press **Enable**.)

### Without openCatalog

Download `openhop_openbot_plugin-<version>-py3-none-any.whl` from the [latest
release](https://github.com/zfouts/openhop-openbot-plugin/releases). To check
the download (optional), compare its SHA-256 with the one published on the
release (`shasum -a 256 <file>` on Mac or Linux, `Get-FileHash <file>` in
PowerShell). On **Plugins**, press **Install wheel** and upload it. Creating
the environment takes a minute or two on a Raspberry Pi. **OpenBot** then
appears as `DISABLED`: press **Enable**. For updates, see
[Updating](#updating).

## Step 2. Give the bot a companion

The bot is a real mesh node with its own keypair: an openHop companion.

Open OpenBot's page (the **Open** button on its row on **Plugins**), and on **Node & companion** press **Connect**
in the **Companion** card (**Overview** also has **Connect** while there is no
companion). It creates a companion named `OpenBot` with a
new key, on a free port from 5001 up, reachable only from the repeater
(`127.0.0.1`), and points the bot at it. openHop starts it at once: no
`config.yaml` edit, no restart. Set **Node name** (step 3) to the name you
want on air.

The same card has the last two buttons below; the first is on **Overview**, in
the top panel:

- **Turn off / Turn on**: off stops everything going out at once, replies
  already queued included, but the bot keeps listening and counting.
- **Rotate key**: a new identity for the bot. It creates a companion with a
  new key on a new port, moves the bot to it, and once the bot has connected
  removes the old one. The mesh sees a new node: DMs to the old key stop
  working, and anyone who saved the bot as a contact must add it again.
- **Remove**: turns the bot off and deletes its companion. The key is gone.

openHop keeps a removed companion's port until it restarts, so the page never
reuses one before then. If a removal fails it stays on the card, with
**Retry**, until it succeeds or the companion is gone.

These buttons use your openHop sign-in. They manage the companion on the
port the bot is set to; one on another host is left alone.

### Doing it by hand

To use a key you already have, or a companion on another machine, generate a
key:

```bash
/var/lib/openhop_repeater/plugins/openhop.openbot/current/venv/bin/openhop-openbot keygen
```

(in Docker, prefix `docker exec openhop-repeater`), add it to the repeater's
`config.yaml`, and restart the repeater:

```yaml
identities:
  companions:
    - name: "YOUR-NODE-NAME"
      identity_key: "PASTE-IDENTITY-KEY-HERE"
      settings:
        node_name: "YOUR-NODE-NAME"
        tcp_port: 5001
        bind_address: "127.0.0.1"
        tcp_timeout: 0
```

Then set the companion host and port on the **Node & companion** page, under **Connection settings for a companion
you set up by hand**. The bot follows
a changed host or port within seconds, without a restart. Keep the
`identity_key`: it is the private key, and without it the bot comes back as a
new node.

## Step 3. Configure in the plugin page

Open the plugin's page on the Plugins screen. Set:

| Setting | Notes |
|---|---|
| Companion host/port | Set by **Connect** (step 2), or by hand. |
| Node name | Renames the radio. If set and different from the companion's current name, the bot renames the companion when it connects and whenever you change it. openHop saves the new name into the companion's `node_name` in `config.yaml`, so it survives restarts. Empty leaves the radio's name alone. Max 31 bytes (UTF-8); a longer name is reported as a config problem and not applied. Other nodes see it after the next advert (see [Advertising](#advertising)). |
| Latitude, longitude | Position is used for `!path` distances. If left empty, the bot uses a position advertised on the companion. `!wx` does not use it: users ask for a place (`!wx 76131`, `!wx Karlsruhe`). |
| Timezone, units | `America/Chicago` and `imperial` by default. `metric` gives km. |
| Path hash bytes | `2` by default. Applied to the radio on every connect. |
| Channels | Slots the bot joins. `#name` channels need no secret; others need `secret` in hex. |
| Also join | Hashtag channels joined in any free slot, `#openbot` by default (where OpenBot operators meet). Never overwrites a slot; empty the list to stay out. |
| Commands | **Every command starts off**, so the bot answers nothing yet. On the **Commands** page, switch on the ones your mesh will use, for example `!ping`, `!path` and `!help`. Each command has two switches, **Channels** and **DMs**, so a command can answer direct messages only. Each command costs airtime when it's answered, so only turn on what people will use. Your choices are kept through upgrades and restarts; a built-in command that is new in an upgrade arrives off. `!openbots` is always on, and answers only on #openbot. |

Changes are saved to `config.json` and picked up within about 2 seconds. No
restart.

Every key is in [CONTRACT.md](CONTRACT.md) and the shipped
`config.default.json`.

## Step 4. Check the log

Open **Logs**. Within seconds of connecting:

```
device clock sync -> ok
path hash: 2-byte -> ok
channel slot 1 = '#bot' -> ok
```

On every connect the bot:

- sets the radio's clock (a repeater with no RTC will otherwise stamp wrong
  times);
- sets the path hash width from `node.path_hash_bytes`;
- writes each configured channel to its slot, then reads back all slots. This
  is additive: slots you did not list are left alone, and Public (slot 0) is
  never set;
- reads the companion's contacts to learn names.

## Step 5. Try it

On the **Commands** page, use **Test a message** (it sends a `test` action, see
[CONTRACT.md](CONTRACT.md#the-_cmd-mailbox)). It runs the real engine and never
transmits. Then, in the MeshCore app on your phone, join the same channel (for
example `#bot`) and send `!ping`. The bot should answer within a minute: it
waits for a quiet moment on the air before it replies.

## Running a bot with care

These apply to any bot on a mesh, not just OpenBot.

- **Check whether your area needs one.** On #openbot, `!openbots` lists the
  OpenBots already nearby. If your area is covered, you may not need another.
  Talk to your local mesh before you add one.
- **Scope it to your region.** Set your regions on **Regions & scope** and
  answer only requests that use them where you can, so replies stay local.
- **Keep the airtime defaults, or go lower.** The hourly budget, the shared
  budget and the busy-mesh backoff ([Airtime limits](#airtime-limits)) are set
  for a shared mesh. Raising them costs everyone's airtime.
- **Turn on only what your mesh will use.** A few commands, such as `!ping`,
  `!path` and `!help`, are a better start than all of them.
- **Give it its own channel.** Answer on a channel like `#bot` and keep it off
  the busy ones. It never replies on Public.

## Scoping

A command fires only when every check passes.

| Check | Global | Per command | Empty means |
|---|---|---|---|
| Channel | `scope.channels` | `commands[].channels` | every slot except protected |
| Region | `scope.regions` | `commands[].regions` | any region, including unscoped |
| DMs | `scope.allow_dm` | `commands[].dm` | inherit |
| Hops | `scope.max_hops` | | no limit |

A per-command value, when set, replaces the global one. When empty (or `null`
for `dm`), it inherits. On the **Commands** page, open a command: **Where it
answers** has a checkbox for each channel the bot is on (none ticked inherits
the bot's channels), the regions and the DM setting, and each row in the list
says where that command answers.

Channel names ignore case. A name listed without `#` also matches the hashtag
channel (`bot` matches `#bot`), but a listed `#openbot` doesn't match a private
channel called `openbot`.

`scope.protected_channels` defaults to `["Public"]` and always wins: even if a
command lists Public, the bot stays silent there. The shipped default scope is
`#bot` only. Widen it deliberately.

Other rules:

- The trigger is matched at the start of the message, case-insensitively, on a
  word boundary. `!path` does not match `!pathx`. The longest matching trigger
  wins.
- A command can have **aliases**: other triggers for it (`!p` for `!path`),
  set on the Commands page, under **More options**. They share its cooldown and usage, and `!help`
  lists only the main trigger. A trigger always wins over an alias.
- The bot ignores its own messages.
- A reply that renders empty is not sent and does not use a cooldown.
- Each sender is also held to the [per-sender limits](#per-sender-limits).

## Regions

MeshCore regions are transport-code scopes: a flood packet carries a code
derived from a region name such as `#tx-dfw`. These are the same names your
repeater's regions use.

List the regions you care about in the top-level `regions`. The bot checks each
incoming request's code against that list and classifies the request:

| Value | Meaning |
|---|---|
| `#name` | Scoped to that configured region |
| `*` | A plain, unscoped flood |
| `?` | Scoped to a region not in your list, or the frame could not be matched |
| `direct` | Arrived on a direct route; no region applies |

`scope.regions` and `commands[].regions` take region names, and `*` to allow
unscoped floods. Rules once a region list is non-empty:

- `*` must be listed to answer unscoped requests.
- `?` never matches. The bot fails closed rather than answer something it
  cannot place.
- `direct` always matches.

With `limits.reply_in_request_region` on (default), the reply goes out in the
region the request used: a `#tx-dfw` question gets a `#tx-dfw` answer, and an
unscoped one gets an unscoped answer. DMs are not region-scoped. Announcements
take an explicit `region`: empty for the companion's default scope,
`*` for unscoped, or `#name`.

Private `$` regions are not supported. Only `#name` regions can be matched.

### The Regions table

The **Regions & scope** page lists every region the bot knows about in one
table: the ones in `regions`, the ones CoreScope lists (with CoreScope on),
and any the radio has heard. Ticking **Use** adds a region to `regions`.
**Answer requests from** picks between any region (`scope.regions` empty) and
only the regions ticked under **Answer** (`scope.regions` lists them, plus `*`
for messages with no region). Switching to the second ticks every region in
use and `*`, so those keep being answered. A request in a region the bot can't
recognise (`?`: one not ticked under **Use**) is no longer answered; the page
shows how many arrived like that since the bot started. Answer matches region
names ignoring case, as the bot's scope check does; **Use** does not, because
a region's key depends on its case.

**Heard here** is what this radio heard over the last 7 days. The bot tests
every scoped packet it hears (any type, not just chat) against the regions in
use and against up to 64 of the regions CoreScope lists, so a region can show
as live before you tick it. Each packet counts once however many relays repeat
it, and the bot's own messages and adverts relayed back are not counted.
**Verified** means at least 3 separate packets, and more than chance would
explain: a region code is only 16 bits, so on a busy mesh any region matches
an unrelated packet now and then. **Heard, not confirmed** means some matches
but not enough to rule chance out. Counts are kept 30 days in `openbot.db`.

**CoreScope (7 days)** is what CoreScope reports: packets its observers
matched to the region, and how many repeaters say they carry it. The bot
fetches the list on start and every 6 hours (15 minutes after a failure), and
**Refresh from CoreScope** fetches it now. The last list is kept in
`data/corescope_regions.json`, so it survives restarts; a list from a
different CoreScope address is not used. The column is hidden, and nothing is
fetched, while CoreScope or its region list (`corescope.regions`) is off.

## `!path`

```
@[bob] [3h] 03b9,4216,d924 https://v.gd/AbC123
```

`[3h]` is the hop count, followed by the hop hashes in travel order (the
requester's first relay first, this node's neighbour last). With CoreScope
configured (see [CoreScope map links](#corescope-map-links-optional)) the
reply ends with a short link to that route on CoreScope's map. Without it,
the reply is the hop count and hashes only.

A long reply goes out as numbered parts (up to `limits.max_parts`), so every
hop fits in most cases. When even that is too short, the chain keeps its
first and last hops and drops hashes from the middle, marked with `…`. A link
is used only when it fits whole in one part; it is never split.

For hop names and distance instead, use the `{pathnames}` template token in
a command of your own:

```
@[bob] [3h] ~14.2mi RptA>RptB>c3d4?
```

There, `~14.2mi` is the estimated distance (`>` instead of `~` when only part
of the chain could be measured). A hop that cannot be named is shown as its
hash; a trailing `?` means the hash matches more than one node. Long names are
shortened to 10 and then 6 characters, then bare hashes, to fit the reply's
parts.
It resolves against this node's roster (plus CoreScope's nodes, when
configured), and distances need positions: set `node.latitude`/`longitude`
(or advertise a position on the companion).

## `!mpath`

`!path` shows the one route that reached this node. `!mpath` shows every route
the message took to CoreScope's observers. It needs CoreScope (see [CoreScope
map links](#corescope-map-links-optional)). Without it, `!mpath` stays silent
and `!help` leaves it out.

```
@[bob] asking CoreScope's observers, back in 30s
@[bob] 9 routes to 6 observers, 1-5 hops, 2 direct https://v.gd/AbC123
```

A flood keeps reaching observers for tens of seconds after the first copy
lands, so the bot answers in two parts. It acknowledges straight away, waits
`corescope.mpath_wait_s` seconds (default 30), then asks CoreScope for every
copy of the request's packet and replies on the same channel or DM.

- A **route** is one observer and one distinct hop chain. An observer that
  heard the message over three chains counts three routes.
- **Direct** routes reached an observer with no relays.
- The link opens CoreScope's map with every observed path of the packet drawn
  (`<base_url>/#/map?packet=<HASH>&paths=all`). It is shortened like `!path`'s
  links. It needs CoreScope 3.17.0 or newer; older instances ignore
  `paths=all` and draw only the first observation's route.

The request costs two messages of airtime, so `!mpath` has a 30 s cooldown.

New installs have the `!mpath` command. If your saved commands came from an
older version, open the CoreScope page and click **Add the !mpath command**,
then save.

## `!about`

`!about` says what is answering and which version it runs:

```
OpenBot 1.3.0: MeshCore command bot for openHop Repeater. Up 3d04h. !help for commands. https://openbot.party
```

It names your help command's trigger, or leaves that part out when no
enabled command uses `{help}`. `!version` answers with just the version
(`openbot 2.0.0`).

## `!region`

`!region` tells you how your message arrived, as the bot heard it:

```
@[bob] heard with region #tx-dfw: only repeaters that carry it pass it on
@[bob] heard with no region: every repeater passes it on, across the whole mesh. Set a region in your app to keep it local
```

Other answers: a region the bot doesn't know (it lists the ones in your
`regions` when they fit), a direct route (no region applies), or couldn't
tell, when the message could not be matched to the packet the radio heard.
On a channel with [replies to unscoped senders](#replies-to-unscoped-senders),
someone who asks `!region` gets this answer instead of an unprompted reply.

## `!me`

`!me` says what the bot knows about you:

```
@[bob] this msg 2 hops, SNR 6.5, first advert 12d ago, last 3h ago, 14.2mi from here, 23 msgs in 24h
```

The adverts and position come from your node's adverts, so they are missing
until the bot has heard one. Distance needs the bot's position
(`node.latitude`/`longitude`) and yours. On a channel the bot finds you by
exact name, and says so when several nodes use it (the details are then the
newest one's); by DM it finds you by your key.

New installs have `!about`, `!region` and `!me`. If your saved commands came
from an older version, the Commands page shows an **Add** button for whichever
are missing; click it, then save. Built-in commands newer than 1.9.0
(`!version`, `!channel`) are added to an older config by themselves, once; one
you delete stays deleted.

## Usage

The bot records every request that matches a command trigger in its SQLite
database (`openbot.db`, table `usage`). Each row has:

- the time it was heard and the command id;
- whether it was answered or skipped, and for a skip the category: banned,
  cooldown, rate limit, out of scope, empty reply, or other;
- the channel (or `dm`), the region, and the sender.

Rows are kept for 366 days; the maintenance prunes older ones. Sender names
are kept as long by default. **Keep requester names for** on the
**Moderation** page (`privacy.usage_sender_days`, 0-366) removes the name from
older rows and keeps the rest, so the charts still count them (Top requesters
leaves them out). The data stays on the node.

Not recorded: messages that match no command, and the plugin page's test box
(dry runs).

The **Usage** page shows it (Requests, What the bot sent and Channel traffic
views):

- Presets: 24 h, 7 d, 30 d, 90 d, 1 y. Or pick a From and To date. The same
  date twice is one day. Dates are in the node's timezone (`node.timezone`).
- Hourly bars for windows up to 48 h, daily bars beyond.
- Breakdowns by command (answered and skipped), the top 10 requesters,
  channels, regions, and skip reasons.
- **What the bot sent**: every message the bot transmitted (replies,
  follow-ups, unscoped replies, announcements, manual sends and adverts),
  with its estimated time on air, the share of the time that is, the busiest
  hour, and what was not sent. See [Airtime limits](#airtime-limits).
- **Channel traffic by region**: every channel message the radio heard, not
  only commands, by whether it carried a region. See
  [Unscoped traffic](#unscoped-traffic).

Each query goes through the `_cmd` mailbox, which saves the config, the same
as the test box. If you have unsaved edits you are asked first. The bot must
be running to answer.

## Advertising

The **Actions** card on the **Overview** page has two buttons:

- **Advertise to neighbours** (button **Send advert**): a zero-hop advert,
  heard by nodes in direct range.
- **Advertise to the whole mesh** (button **Send flood advert**): a flood
  advert. It asks you to confirm first.

Use them after you change `node.name`, so other nodes pick up the new name
without waiting for the next advert. The bot must be
connected to the companion.

**Scheduled adverts** (the **Adverts** card on the **Node** page) let people add
the bot as a contact and DM it. By default the bot sends a flood advert when it
starts, if it hasn't sent one in the last 24 hours, and then every 24 hours.

| Setting | Default | Effect |
|---|---|---|
| `adverts.mode` | `flood` | `flood` (whole mesh), `zero_hop` (neighbours only) or `off` |
| `adverts.interval_h` | 24 | Hours between adverts, 6-168 |

The time of the last advert is stored, so restarting the bot sends no extra one,
and pressing an advert button restarts the timer (a flood advert restarts both).
Scheduled adverts count against the airtime budget and wait when it is used up,
and none go out while the bot is turned off.

## Airtime limits

The air is shared, so the bot is careful about when and how much it sends. All
of these are on the **Advanced** page (**Sending limits**).

| Setting | Default | Effect |
|---|---|---|
| `limits.tx_gap_s` | 2.5 | Minimum seconds between transmissions. |
| `limits.tx_max_per_min` | 8 | Cap per minute. The rest wait. |
| `limits.tx_airtime_s_per_hour` | 36 | Airtime budget per hour (36 s = 1% duty cycle), kept across restarts. A frame that would go over is dropped, not sent late. |
| `limits.mesh_bot_airtime_s_per_hour` | 120 | One budget per hour shared by every OpenBot within 10 hops (see [Sharing the air](#sharing-the-air)). 0 turns sharing off. |
| `limits.congestion_floor` | 0 | The share of the budget left when the mesh is 30% busy or more. 0 (the default) stops sending while it is; 0.25 keeps a quarter. |
| `limits.quiet_s` | 2 | Wait until nothing has been heard for this long. |
| `limits.quiet_max_s` | 15 | ...but never longer than this, so a busy mesh can't silence the bot. |
| `limits.yield_hop_s`, `yield_jitter_s` | 2, 2 | How long a yielding reply waits per hop, plus a random extra. |
| `limits.max_packet_bytes` | 160 | Largest packet. Longer text goes out as numbered parts. |
| `limits.max_parts` | 4 | Most parts per message; past that it is cut and ends with `…`. |
| `limits.part_gap_s` | 10 | Gap between parts (quiet air comes on top). |

**Yielding.** Commands whose answer is the same from any bot (`!wx`, `!help`,
your own commands; not `!path`, `!ping` and the others that depend on this
bot) wait a little per hop, and stand down when another node answers the
requester (`@[name]`) first, so the nearest bot answers. Each command has a
**Yield to other bots** setting on the Commands page, under **More options**.

**Long replies.** A reply longer than one packet goes out as `@[bob] 1/3 ...`,
`2/3 ...`, all parts or none. Anyone who missed one can send `2/3` (or `2 of 3`)
within 10 minutes to get that part again.

**Busy neighbours.** When OpenBots nearby report (on #openbot) that they used
more than half their budget, this bot waits up to twice as long for quiet air.

### Sharing the air

Every repeater sends a flood on again, so one reply costs the mesh far more than
the bot's own airtime, and every bot in an area adds to it. Two rules keep the
total down. Neither sends anything extra.

- **A busy mesh shrinks the budget.** The bot adds up the airtime of everything
  its radio hears over the last 10 minutes. Up to 10% busy, it uses its whole
  budget. Busier than that, it uses less, down to `congestion_floor` at 30% busy
  or more. By default that's nothing: the bot stops sending until the mesh
  calms down. Every OpenBot hearing the same mesh backs off at once.
- **OpenBots nearby share one budget.** OpenBots within 10 hops that have sent
  their #openbot status in the last 6½ hours (a quiet bot sends one every 6) share
  `mesh_bot_airtime_s_per_hour` (120 s). Each is always allowed an equal share
  (120 s among 3 is 40 s), and may use what the others left, up to its own
  `tx_airtime_s_per_hour`. A status more than 90 minutes old counts as that
  bot having used its whole share, so old news makes the bot more careful, not
  less. It is best effort: each bot goes by the others' last status, so for a
  while the total can come out above the shared budget, though never above what
  each bot's own airtime per hour allows.

**The settings are a vote.** Each OpenBot puts its shared budget and floor in
its #openbot status, and the OpenBots that share use the median: the middle
setting, or the stricter of the two middle ones for an even count. So with two
bots the stricter setting wins, and with three or more one very strict or very
loose operator can't set the rule for everyone. Your bot's own airtime
per hour still caps it. Set the shared budget to 0 to opt out: your bot neither
votes nor follows. The **Channels** page shows each OpenBot's vote and the
settings in force.

The Overview's airtime card shows the budget in use right now and why it is
lower than yours (for example "Budget 36 s → 18 s: the mesh is 24% busy, 3
OpenBots share 120 s.").

Per-sender limits are in [their own section](#per-sender-limits). The full
rules are in CONTRACT.md (Sending).

The Usage page's **What the bot sent** shows how much airtime the bot actually
uses, so you can tell whether these are set right. Airtime is estimated from
each message's size and the radio settings the companion reports (shown on
the Overview page), plus `node.preamble_symbols` (Node & companion page, under
**Connection settings for a companion you set up by hand**, default 16),
which the companion does not report and which only affects the estimate. It
counts the bot's own transmission: every repeater that forwards a flood sends
it again.

Everything the bot sends (replies, unscoped replies, announcements, manual
sends, notifications) goes through one queue of at most 24 messages; beyond
that they are dropped.

## Admins

On the **Moderation** page, add yourself (pick from the companion's contacts,
or type a name and key). Admins skip the cooldowns, the per-sender cap and
automatic bans; the airtime budget still applies. In a DM an admin is known by
key. On a channel only the name is sent (MeshCore channel messages carry no
key), so anyone using an admin's name skips the limits there too, but gains
nothing else. Admins can hide a discovered channel by DM (`!channel del`).

## Per-sender limits

On the **Moderation** page. A request has to pass all three:

| Setting | Default | Effect |
|---|---|---|
| `limits.user_cooldown_s` | 5 | Seconds between one sender's commands, any command. |
| `commands[].cooldown_s` | per command | Seconds before the same sender can use that command again. |
| `limits.user_max_requests` per `limits.user_window_s` | 8 per 600 | Answered commands per sender in any 10 minutes. `0` turns it off. |

On a channel a sender is their name, ignoring case; that is all a channel
message carries. A DM sender is their public key, whatever name they use. All
three follow a sender across channels and regions: asking again elsewhere
does not start a new cooldown. A skip entry in the activity list says which
one stopped a request.

The cap is on by default from 1.4.0 (8 answered commands per 10 minutes).
Set `limits.user_max_requests` to `0` to turn it off.

## Bans

Also on the **Moderation** page. A ban is a regular expression (Python
syntax) searched anywhere in the sender's name:

| Pattern | Bans |
|---|---|
| `^bob$` | `bob`, `Bob`, `BOB` (with **Ignore case**, the default) |
| `^spam` | any name starting with `spam` |
| `bot\d+$` | names ending in `bot` and digits |

The bot ignores a banned sender completely: no command replies and no
unscoped replies. Their requests show as `banned` skips, and their messages
still count in the roster and traffic, since that is what the radio heard.

Things to know:

- On a channel the sender is only a name, whatever precedes `: ` in the
  message. Anyone can pick any name, so a ban stops a name, not a radio.
- On a DM the name is the contact's name, or the first 8 hex digits of its
  public key when the companion does not know the contact.
- Names are cut to 64 characters before matching, longer than any real node
  name. Avoid nested repeats such as `(a+)+`: a pattern like that can take a
  long time on a crafted name.
- A pattern that does not compile, or that matches an empty name and so
  everyone (a stray `|` as in `spammer|`), is skipped and listed under
  configuration problems at the top of the **Overview** page.

**Test a name** asks the running bot whether a name is banned and by which
rule. It uses the saved bans, so save first.

### Automatic bans

With **Ban a sender who keeps hitting the limits** on (`auto_ban.enabled`,
off by default), each request refused by the per-sender cap is a strike.
`auto_ban.strikes` strikes (default 5) within `auto_ban.window_s` seconds
(default 600) ban that sender for `auto_ban.ban_h` hours (default 24).
Cooldown refusals do not count: someone retrying over a weak link is not
abusing the bot. It needs the cap on (`limits.user_max_requests` above 0).

On a channel anyone can type anyone's name, so someone could get a name
banned there by flooding the bot as it. DM senders are counted by key, so
that never reaches the real owner's DMs. Lift a ban you think was caused
that way.

The bot sends nothing when it bans someone. The ban shows on the Moderation
page, with a **Lift** button, and as a `ban` entry in the activity list. It
ends on its own. Automatic bans are kept in `openbot.db`, so they survive
restarts.

## Channel discovery (`!channel`)

The bot finds the hashtag channels active nearby by trying names against
traffic it hears on channels it hasn't joined; a name is listed once its key
decrypts a packet. The decrypted text is never kept. Until a name is
found, up to 2048 packets it couldn't read are held, still encrypted, for up
to 7 days, so a name suggested later can be checked against them (see
[Message text and privacy](#message-text-and-privacy)). Names come from common ones,
your regions, CoreScope's channel list, `#tags` people mention, and
`!channel add #name`.

- `!channel`: the 5 busiest, from CoreScope's last 24 hours, `*` for heard
  here.
- `!channel add #name`: anyone can suggest one.
- `!channel del #name`: admins, by DM.

The **Channels** page lists them all, with Hide/Show and a box to try a name.
The `channels` notification tells you when a new one is found.

## OpenBots on #openbot

The bot joins `#openbot` in a free channel slot (never one in use; the
**Also join** list on the **Channels** page). There, OpenBots share a signed status
(version, uptime, airtime, load) at start and every 6 hours (hourly while a bot
uses more than half its budget or more than its share of the shared one), as channel data
that chat apps don't show. The **OpenBots** page lists the others, `!openbots`
on #openbot answers with them, and you get an `update` notification when a
neighbour runs a newer version. Empty the Also join list to stay out.

### The OpenBots page

**OpenBots** (under Monitor) shows every OpenBot heard on #openbot in the last
7 days, with this bot in the first row to compare against.
- **At the top:** how many were heard in 7 days and in the last 24 hours, how
  many share the airtime budget with this bot, how many run an older or newer
  version than this one, and how many are off or quiet.
- **Status:** On, Off (its operator turned it off), or Quiet (no status for
  more than 6½ hours: it may be off the air, out of range, or gone from
  #openbot). Below it, how long it has been up.
- **Distance** is from this bot (its configured position, else the radio's) to
  where the other bot's node last advertised, with a map link. A dash means
  its node hasn't advertised a position.
- **Shares airtime:** OpenBots within 10 hops that are on and reporting share
  one hourly airtime budget with this bot. Below it, each one's vote for that
  budget and the busy-mesh floor.
- **Airtime**, **replies** (and drops) and **last status** come from each
  bot's own signed status.

Click a column heading to sort. The page asks the bot again when a new status
is heard, or when you press **Refresh**.

## Unscoped traffic

MeshCore messages can carry a region. A message with none is a plain flood:
every repeater that hears it forwards it, across the whole mesh. The bot
counts every channel message the radio hears by how it was scoped:

| Class | Meaning |
|---|---|
| no region | A plain flood. |
| in a region | Scoped to one of your `regions`, or to a region you have not listed. |
| could not tell | The packet could not be matched to the message. |
| direct | Arrived on a direct route. |

The **Usage** page shows the totals, a chart, each channel's share of messages
with no region, and which regions scoped messages used. "Could not tell" is
left out of the share. Counts are hourly, kept 366 days, and never leave the
node.

### Replies to unscoped senders

Off by default. On the **Regions & scope** page, add a channel under
**Replies to unscoped senders** to have the bot reply to people who post
there with no region:

```
@[bob] your message had no region, so it flooded the whole mesh. Set a region in your app to keep it local.
```

| Setting | Default | Effect |
|---|---|---|
| `channel` | | The channel. One entry per channel. |
| `per_sender` | 1 | Replies to one sender... |
| `per_channel` | 6 | ...and in total on the channel... |
| `window_h` | 24 | ...in any this many hours. |
| `region` | empty | Where the reply is sent: empty for the companion default, `*` unscoped, or `#name`. Sending in a region keeps the reply itself from flooding the mesh. |
| `text` | as above | A template: `{sender}`, `{channel}` and the other tokens work. Keep `@[{sender}]` so they see it. |

The bot replies only when the packet it heard was a plain flood **and**
decrypts, with the channel's key, to exactly that message. It then waits a
few seconds: if a copy of the same packet that carries a region turns up
(the plain one may have come from a replay or a bridge), it stays quiet. A
message it cannot match is never answered. Banned senders, the bot itself,
requests beyond `scope.max_hops` and protected channels (Public, by default)
never get a reply.

It needs the channel's key: a channel listed under **Channels on the radio** (hashtag
channels derive theirs; others need the secret), or Public. A channel without
one is logged once as an error. `per_sender` counts replies to that sender on
that channel.

The **Test a message** card on the Commands page shows the reply when you test with region
`*` on that channel. Each reply sent is a `nudge` entry in the activity list.

## Announcements

```json
"announcements": [
  {"id": "morning", "enabled": true, "channel": "#bot", "region": "",
   "schedule": "0 8 * * *", "text": "Good morning, {date}. {forecast 76131}"}
]
```

`schedule` is 5-field cron in `node.timezone`, or `every 3600` (seconds; `m`,
`h`, `d` suffixes work).

An announcement is never sent to Public or a protected channel
(`scope.protected_channels`): it is refused when it is sent, and a saved
announcement whose channel is a number or a protected channel is disabled with
a config problem. See
[Public and protected channels](#public-and-protected-channels).

## Weather (`!wx`)

`!wx <place>` answers for the place asked about, anywhere: a postal code
(`!wx 76131`), a city (`!wx Karlsruhe`, `!wx Fort Worth, TX`) or coordinates
(`!wx 32.9,-97.3`). The lookup is OpenStreetMap Nominatim and the forecast is
Open-Meteo: current conditions plus three days, in the place's own time zone.

```
Fort Worth, TX: 64F Cloudy, wind 3mph | Today 69/53F Cloudy 12% | Tue 74/58F Cloudy 19%
```

| Setting | Default | Meaning |
|---|---|---|
| `weather.units` | `auto` | `auto` picks F/mph for the US (and the few other Fahrenheit countries) and C/km/h elsewhere, by the place asked about. Or force `imperial` / `metric`. |
| `weather.default_country` | `us` | A bare postal code is ambiguous (76131 is Fort Worth and Karlsruhe). It is searched in this country first, then worldwide. Users can add a country: `!wx 76131 DE`. Empty = worldwide. |
| `weather.contact` | empty | Optional email or URL added to the User-Agent, as the Nominatim, Open-Meteo and weather.gov usage policies ask. Up to 100 characters, no line breaks. |

Lookups are cached (places 30 days, forecasts 10 minutes) and Nominatim is
held to one request per second. Open-Meteo's free API is for non-commercial
use.

## Weather alerts (NOAA)

**Best effort only. This is not an official warning system.** An alert can be
late, capped, or never sent on a busy mesh. Use NOAA Weather Radio or Wireless
Emergency Alerts to stay safe.

OpenBot can announce National Weather Service alerts for the areas you pick,
on one mesh channel, and answer `!alerts` on request. It is for the US only:
the data comes from `api.weather.gov`. It is off until you turn it on, and
nothing is sent until a channel and at least one area are set.

Each alert goes out as one short line that fits one packet, never in parts:

```
WX: Flood Warning, Williamson, TX, until Tue 9:30 AM [A3F9]
```

The text always starts with `WX: `, so it can't be taken for a command. The
code in brackets names the alert, and it is how other OpenBots recognise it.

### Set it up

1. Open the **Weather** page and find the card **NOAA weather alerts (US
   only)**.
2. Turn on **Announce weather alerts**. The settings below it are greyed out
   until you do.
3. Pick the **Channel**. The list holds the bot's channels without Public or
   any protected channel. Everyone on the channel sees every alert, so choose
   one people have agreed to.
4. Optionally pick a **Mesh region for the message**. The default is the
   companion's own.
5. Choose **Areas**: counties and forecast zones to watch.
   - Press **Find areas in my mesh** to get suggestions. Each shows its name,
     code and how many nodes are in it. The lookup runs in the background and
     the page shows its progress.
   - Or type a code under **Add by code** (`TXC491` is a county, `TXZ192` a
     forecast zone) and press **Add**. The bot looks the code up at
     weather.gov. The page links to alerts.weather.gov to find yours.
   - Tick the areas to announce, up to 30.
6. Under **Which alerts**, tick the severities to announce. Or, for tighter
   control, tick events under **Only these events**: then only those are
   announced, whatever their severity.
7. Set **At most, per hour**.
8. Save. **Status** at the bottom shows the last check and the alerts now
   active in your areas. **Check now** asks weather.gov at once and tells you
   what would be announced; it sends nothing, and works once every 30 seconds.

### What each setting means

| Setting | Default | Meaning |
|---|---|---|
| **Announce weather alerts** (`weather.alerts.enabled`) | off | The switch. |
| **Channel** (`channel`) | none | One slot, by name. Never Public or a protected channel. |
| **Mesh region for the message** (`region`) | the companion's default | The message goes out scoped to this `#name`. |
| **Areas** (`zones`) | none | Up to 30 county and forecast zone codes. |
| **Include this bot's own position** (`include_own_position`) | on | Whether **Find areas in my mesh** also looks up where this bot is. |
| **Which alerts** (`severities`) | Extreme, Severe | Extreme is an extraordinary threat to life or property, such as a tornado emergency. Severe is a significant threat: most warnings. Moderate covers many watches and advisories, and Minor covers statements. Moderate and Minor send many more messages. At least one must be ticked. |
| **Only these events** (`events`) | none | Optional. Empty: the severities decide. With events ticked, only those events are announced, whatever their severity, and the severity boxes are not used. Tick a Freeze Warning or Air Quality Alert without taking every Moderate alert, but tick the warnings you still want too, such as Tornado Warning. Changing the list, like changing the areas, doesn't announce what is already active. |
| **At most, per hour** (`max_per_hour`) | 4 | 1 to 12 announcements in any hour. The last one each hour is kept for Severe and Extreme, so at 1 a Moderate or Minor alert is never sent, even one chosen under **Only these events**. Extreme goes first, then Severe, then the rest; what is over the cap is dropped, not sent late. |
| `weather.contact` | empty | Optional email or URL added to the User-Agent sent to weather.gov, which asks for one. |

### Find areas in my mesh

The bot takes its own position (if **Include this bot's own position** is
ticked) and the positions nodes advertised in the last 30 days. It groups
them into 0.1 degree cells (about 11 km), keeps the 25 cells with the most
nodes, and asks weather.gov for the county and forecast zone of each. Each
cell is looked up once and the answer is kept for 30 days in
`data/nws_zones.json`, so pressing the button again costs little. Positions
outside the US are skipped. Only the rounded cell goes to weather.gov, never
a node's name or exact position.

### How the bot avoids repeats

- **Once per alert.** An alert and its updates are one chain. The first
  message is announced; updates to it are not. If an alert is raised to
  Extreme, that is announced once more.
- **Only new alerts.** An alert already more than 30 minutes old when the bot
  first sees it is marked as seen, not announced. Turning alerts on never
  sends what was already active, and a restart doesn't repeat what was sent.
- **No cancel or expiry messages.**
- **Never on Public.** See [Public and protected channels](#public-and-protected-channels).

### How bots share one announcement

Several OpenBots in one area can watch the same zones. They check weather.gov
at the same moments (every 3 minutes on the clock), and each waits 5 to 35
seconds before sending, a delay worked out from its own key and the alert's
code, so they don't all pick the same one. If a bot hears another OpenBot
announce the same `WX: <event>, ... [CODE]` line, before or after its own
check, it marks the alert as announced and doesn't send its own. The line
must come from a sender using the name of an OpenBot whose signed status the
bot has heard on #openbot in the last 6½ hours. Channel messages carry only a
name, not a key, so someone who copies a nearby OpenBot's name could still
silence an alert. Every alert silenced this way is shown on the page, with the
name it was heard from.

An announcement goes through the normal send queue like any message: it waits
for quiet air and counts against the airtime budget, and when the mesh is
congested it can be dropped. A dropped alert is not retried. The status list
says why an alert was not sent, such as the hourly limit or no airtime.

### When it checks

While alerts are on with a channel and areas, the bot asks weather.gov every 3
minutes, and 10 minutes after a failed check.

### `!alerts`

`!alerts` lists what is active in your areas. It ships off, like every
command: switch it on on the **Commands** page. It doesn't yield to other
bots, and has a 60 second cooldown. It answers from the last check and
refreshes it first when that is older than 5 minutes. It works with
announcements off, as long as areas are set.

```
Extreme/Severe alerts as of 14:02: Flood Warning (Williamson, TX) til 9:30 AM; High Wind Warning (Travis, TX) til 6:00 PM
no Extreme/Severe alerts in 3 areas as of 14:02
alerts unavailable since 13:41
```

It lists the severities ticked under **Which alerts** and names them (left out
when all four are ticked), so "no Extreme/Severe alerts" doesn't hide an
advisory you didn't ask for. With **Only these events** set it lists those
events and says "selected alerts" instead. An alert NWS has cancelled, or that no longer
covers your areas, leaves the list at the next check. When the last good check
is more than 10 minutes old it says `alerts unavailable since HH:MM` and never
"no alerts", because it can't know.

### Telling you when something is wrong

With **Something needs attention** switched on under
[Operator notifications](#operator-notifications), the bot sends a
`problems` notification when:

- a Severe or Extreme alert was not sent (at most once an hour);
- three checks of weather.gov fail in a row;
- the bot's clock is more than 5 minutes off weather.gov's. Alert times can
  then be wrong, and alerts can be skipped.

The page also shows these under **Status**.

### What is sent to weather.gov

| When | What is sent |
|---|---|
| Every 3 minutes while alerts are on (10 after a failure), and for `!alerts` or **Check now** | The zone codes you picked |
| You press **Find areas in my mesh** | Positions rounded to 0.1 degrees: this bot's if ticked, and up to 25 places where nodes advertised one |
| You add a code by hand | That code |

Every request also carries a User-Agent with OpenBot's version and
repository, and `weather.contact` if you set one. weather.gov is public US
government data and needs no key. See
[ATTRIBUTION.md](ATTRIBUTION.md#what-leaves-the-repeater).

### Public and protected channels

Since 2.7.0 the bot sends nothing to Public (slot 0) or to a channel in
`scope.protected_channels`, except replies to commands, their follow-ups and
nudges, and those keep their own scope rules. Announcements and notifications
are refused there when they are sent. The page leaves these channels out of
its lists, and config validation disables an announcement whose channel is a
number or a protected channel, with a config problem on the page.

## Satellite passes (`!sat`)

`!sat` (off by default; turn it on with **Add the !sat command** on the
**Satellites** page, or on the Commands page) answers with the next pass of a
satellite, in one packet:

```
!sat iss                  ISS for you: Wed 04:06 SSW>NE 35° 11m
!sat so-50 Karlsruhe      SO-50 for Karlsruhe, DE: Tue 16:49 NW>SSE 71° 14m
!sat 25544 32.9,-97.3     ISS (ZARYA) for 32.90,-97.30: Wed 04:06 SSW>NE 35° 11m
!sat 51850                GOES 18 is geostationary; from Hilltop: az 237° el 33°
```

When the reply would be longer than one packet (a long node or place name,
say), it drops the duration, then `vis`, then the `for ...` part, then uses
the NORAD number for a long satellite name, rather than cut off the time.
Satellites that orbit once a day or slower but aren't geostationary (inclined
geosynchronous ones such as QZSS, or very eccentric orbits) are answered with
where they are right now.

The pass reads: the day and time it rises (always in this node's timezone,
even for a faraway place), the
direction it rises and sets, how high it climbs, and how long it is up. `vis`
means you can see it by eye: it is in sunlight while the sky where you are is
dark. A pass already under way shows `now-19:48 >SE 67°` (sets at 19:48 in the
southeast).

**Which satellite.** A built-in short name (ISS, CSS/Tiangong, Hubble, and
amateur satellites: SO-50, AO-7, FO-29, AO-27, AO-73, RS-44, IO-117, AO-123,
CAS-9), one of your own short names, or any NORAD catalogue number (look one up
on [celestrak.org](https://celestrak.org/)). Spaces and dashes don't matter:
`so-50`, `so50` and `so 50` are the same.

**Where.** First match wins: a place after the name (looked up like `!wx`:
postal code, city or `lat,lon`), else the sender's advertised position (a DM
sender by key, a channel sender by name), else this node's position (Node &
companion, or the radio's). With none of these it asks for a place.

**Settings** (Satellites page, `satellites` in config.json):

| Setting | Default | |
|---|---|---|
| Lowest peak (`min_elevation_deg`) | 10 | Only passes that climb at least this high count (0-60 degrees). |
| Look ahead (`hours`) | 48 | How far ahead to look (6-72 hours). |
| Short names (`aliases`) | none | Your own names for NORAD numbers, up to 50. Yours win over the built-in ones. |

**Try it** shows what the bot would answer, for this node or a place, without
sending anything. **Cached orbit data** lists the satellites people have asked
about and how old their orbit data is.

**Where the data comes from.** Orbital elements come from CelesTrak, free and
without a key, one satellite at a time: fetched the first time someone asks
about it, then refreshed after a day (an hour after a failed fetch, using the
cached copy meanwhile). Elements more than 14 days old are not used. The
passes are worked out on the node with SGP4, so only the satellite's number
goes to CelesTrak, never anyone's position. The cache (up to 100 satellites)
is kept in the bot's database. See
[ATTRIBUTION.md](ATTRIBUTION.md#what-leaves-the-repeater).

## Jokes (`!joke`)

`!joke` answers with a random joke. It ships off: turn it on with **Turn on
!joke** on the **Jokes** page (under Replies) or on the **Commands** page.
OpenBot comes with about 1000 clean jokes, a few of them about MeshCore and
radio. None repeats until every joke has been told.

The **Jokes** page lists them, 50 at a time, with a search box. Click **Joke**
to sort them alphabetically.
- **Add a joke:** type it and press **Add joke** (or Enter). One line, at
  most 200 bytes. About 60 bytes fit in one packet, so short jokes cost less
  airtime. A joke can't start with `!` or mention anyone.
- **Delete:** the button on each row, after a confirmation.
- **Restore the built-in jokes** puts back any shipped joke missing from the
  list, including ones you deleted. Jokes you added stay.
- **Tell me one** shows a joke on the page and sends nothing.

Changes take effect at once and need no **Save**. The list is kept in
`jokes.json` in the bot's data folder, next to the settings, so updates keep
your edits: jokes you added stay, and jokes you deleted stay deleted. When a
new version comes with new jokes, only those are added. You can edit the file
by hand too; the bot notices the change. If a hand edit leaves a mistake in
it, the page says so and changes nothing, and `!joke` stays quiet, until you
fix it (or remove the file to start again from the built-in jokes).

## CoreScope map links (optional)

If you run or use a [CoreScope](https://github.com/Kpa-clawbot/CoreScope)
instance (a MeshCore analyzer), tick **Use CoreScope** on the CoreScope page
(`corescope.enabled`), enter its address and pick a link shortener. This also turns on [`!mpath`](#mpath). `!path`
then links to the route on CoreScope's map:

```
<base_url>/#/map?packet=956DB1890EBA6B1D&hops=03b9,4216,d924
```

`packet` is the request's packet hash (the same one the firmware and
CoreScope compute), and `hops` the hop hashes the reply shows. The map loads
the packet by its hash, so it draws the route when CoreScope's observers heard
the same packet; `hops` makes it show the path this node heard.

The link is shortened before it goes on the air:

| `corescope.shortener` | Service |
|---|---|
| `v.gd` (default) | [v.gd](https://v.gd/apishorteningreference.php). 200 links an hour per IP. |
| `is.gd` | [is.gd](https://is.gd/apishorteningreference.php), v.gd's sister service, same limits. |
| `tinyurl.com` | TinyURL's keyless `api-create.php` endpoint. |
| `da.gd` | [da.gd](https://da.gd/help). |
| `custom` | Your own shortener running the same software as v.gd and is.gd. Set its address and, if it needs one, its key. |
| `none` | No shortener: the full link, used only when it fits beside the hashes (short paths). |

With CoreScope on, the Regions & scope page also lists the regions it knows
(see [The Regions table](#the-regions-table)). That list has its own switch,
**List CoreScope's regions** (`corescope.regions`,
on by default), in the **Region list** card on the CoreScope page; turn it off to keep map links and
`!mpath` without the bot fetching CoreScope's region list or listening for
its regions.

Each link is shortened once per run. If the shortener fails or is
rate-limited, `!path` uses the full link if it fits beside every hash, and
otherwise sends the hashes alone. Services that need an account token
(Bitly, TinyURL's v2 API) are not offered.

### Custom shortener

Pick **Custom (v.gd API)** to use a shortener you run yourself. It must speak
v.gd's API: the bot calls

```
<shortener_url>/create.php?format=simple&key=<shortener_key>&url=<map link>
```

and expects the short link back as plain text. `key` is left out when no key
is set. Only links on the shortener's own host (under its path, if it has
one) are accepted, as `<shortener_url>/<code>` or `<shortener_url>/<prefix>/<code>`. The key is never written to the log.

| Setting | Default | Meaning |
|---|---|---|
| `corescope.enabled` | `false` | The tick. |
| `corescope.base_url` | empty | The address you open CoreScope at, without `/api`, for example `https://analyzer.example.net` or `http://10.0.0.5:3000`. http and https both work. |
| `corescope.regions` | `true` | List CoreScope's regions on the Regions & scope page, and listen for the 64 busiest. Only applies while CoreScope is on. |
| `corescope.shortener` | `v.gd` | One of the services above. |
| `corescope.shortener_url` | empty | For `custom`: the shortener's https address, for example `https://short.example.org`. |
| `corescope.shortener_key` | empty | For `custom`: sent as the `key` parameter. Leave empty if your shortener needs none. |
| `corescope.mpath_wait_s` | `30` | Seconds `!mpath` waits for the flood to settle before asking CoreScope, 5 to 300. |

What is sent: the shortener gets the full map link (packet hash and hop
hashes) and nothing else. `!path` makes no request to CoreScope itself.
`!mpath` sends CoreScope only the packet hash (`GET /api/packets/<hash>`), and
the shortener gets the packet page link.

`{pathnames}` (names and distance, see [`!path`](#path)) also uses CoreScope
when it is on: it asks which nodes match each hop hash
(`GET /api/resolve-hops?hops=90e2,fe27`), sending only the hashes, and picks
among them by geography along the chain to this node, so a same-prefix
repeater far away is not chosen just because CoreScope lists it first. If
CoreScope is unreachable or slow (5 s), it answers from the local roster.

## Operator notifications

The bot can tell you when something needs you, so you don't have to log in
to find out. On the **Notifications** page, add where to send them and turn
on what you want. Everything is off until you do.

- **Send to**: a channel slot, optionally in a region, an admin by DM, or a
  webhook (below).
  Never Public or a protected channel: notifications are refused there.
  Everyone on a channel sees what is sent there, so use a private slot (one
  with a secret) for operator-only notices. Admins are picked from the
  companion's contacts and kept by public key, because anyone can copy a
  name. An admin who has never advertised to the companion can't be reached;
  the page marks them **not a contact**.
- **What to send**:
  - *A new version is out*: while this is on, the bot checks GitHub every 6
    hours, with the same rule as the update button (newest stable release
    with a wheel), and tells you once per new version. With it off, the bot
    makes no requests to GitHub.
  - *Someone was ignored*: a banned sender's command was ignored, or an
    automatic ban began. Once per sender per day, and at most 3 an hour.
  - *The bot started*: when it starts or restarts, with its version.
  - *Something needs attention*: new config problems after a save (how many;
    the text stays on the plugin page, since it can quote config), the CoreScope
    region list failing 3 times running, or 3 messages failing to send
    within 10 minutes. Each kind at most every 6 hours. With
    [weather alerts](#weather-alerts-noaa) on, also a Severe or Extreme alert
    that was not sent (at most hourly), three failed weather.gov checks in a
    row, and a clock more than 5 minutes off weather.gov's.
- **At most, per hour** caps messages on the air across every kind (default
  6). One notification to three targets is three messages, so this must be at
  least the number of targets. Each counts in the Usage page's airtime as
  "notifications".

**Webhooks.** **Add a webhook** sends notifications to Discord, Slack or any
service that takes a JSON POST. Give it a name, paste the webhook address and
pick the format (Discord, Slack or generic). The address must start with
`https://`, can't carry a user name or password, and is a secret: anyone who
has it can post to that channel, so the page hides it until you click **Show**,
and the bot never logs it or shows it in status. A webhook uses no airtime, so
it isn't counted in **At most, per hour**, and it is delivered even while the
bot is turned off. It is limited to 30 messages an hour. Each is sent in the
background (10 second timeout, redirects not followed), and a dead webhook
never delays the radio. The page shows each webhook's sent, failed and dropped
counts and its last error.

**Send a test notification** sends one to every target now.

## Message text and privacy

By default OpenBot keeps no message text. For each message it hears, channel or
DM, it keeps the sender, time, channel, region and hop count for 7 days, so
`!me`, `!stats`, top senders and the usage charts work. Only `{lastmsg}` needs
the words; at the default it answers "this bot doesn't keep message text".

On the **Moderation** page, **Message text** sets **Keep message text for**
0 to 30 days. Raising it keeps what people say for that long (never past the
7 days messages are kept). Lowering it erases older text as soon as you save,
and the database zeroes the deleted bytes on disk. Upgrading to 2.5.0 deletes
any text already stored, because the default is 0.

**Requester names** on the same page sets **Keep requester names for**, 0 to
366 days (default 366): how long the usage records and scope nudge records keep
who asked. After that the name is removed and the count stays. Nudges keep
names as long as your longest nudge window needs them to cap repeats.

Not governed by these settings: the node roster (60 days), usage counts, and
channel discovery's encrypted samples (up to 2048 packets, up to 7 days). The
samples are encrypted, but a hashtag channel's key comes from its public name,
so anyone who guesses the name can read them.

## Updating

The **Updates** card on the **Node & companion** page shows the version running
and the latest release on GitHub. When the release is newer, a notice appears
above every page with an **Update now** button (the card has the same button and the
release notes).

**Installed with openCatalog?** Its **Installed** tab shows **Update to
<version>** when the catalogue lists a newer release, which can lag behind
GitHub. **Update now** on OpenBot's page works too (below).

The check and the update are openHop's plugin updater, not code in the bot.
The page asks openHop (`GET /api/plugins/updates`), which asks GitHub for the
latest full release of the plugin's repository and compares versions (as text
on openHop images without Python's `packaging`: see below). Clicking update (`POST /api/plugins/update`) has openHop download
that release's wheel, stop the bot, install it and start it again. Settings
and data are kept. The bot is silent for about a minute, then the page reloads
on the new version. The page checks when it opens, when you click **Check
again**, and every six hours while it stays open.

- Only full releases are offered. The rolling `edge` pre-release never is.
- An edge build counts as newer than the release it was built from, so
  `2.4.1+edge.17` is offered `2.4.2`, not `2.4.1`.
- openHop installs whatever wheel is attached to the latest release of the
  repository, over HTTPS. It checks the plugin id, not a checksum.
- The repository must be public: openHop calls GitHub without signing in.

**openHop offers an older version, or none.** openHop 1.1.5 compares
versions with Python's `packaging` library when it's installed and as text
when it isn't, and its image doesn't have it. As text, `2.9.0` comes after
`2.12.0`, so on OpenBot 2.12.0 or later openHop's update check calls 2.9.0 the
latest release and says it's an update. OpenBot 2.13.0 and later don't take
its word for it: the Updates card only offers versions that really are newer.
When openHop offers nothing newer, the page asks the bot, which compares
numbers, and if GitHub has a newer release, **Update now** uses OpenBot's own
updater (the same one as automatic updates: it checks the wheel's SHA-256
against the release's, then installs it through openHop). The card says when
this is happening. OpenBot 2.10.0 to 2.12.0 don't have this check: on those,
don't accept an update to an older version. Installing `packaging` is not a
fix on its own: openHop then fails the check outright on a repository with a
release whose tag isn't a version, like OpenBot's rolling `edge`.

### Automatic updates (off by default)

Tick **Install new releases automatically** on the Updates card and save.
The bot then checks GitHub itself every 6 hours (1 hour after a failed
check). When a newer full release is out it:

1. downloads the release's wheel from GitHub into its data folder
   (`data/updates/`);
2. computes its SHA-256 and compares it with the digest GitHub publishes for
   the file and with the release's `.whl.sha256` file. Every one that is
   published must match, and at least one must be. Otherwise the wheel is
   deleted, nothing is installed, and a `problems` notification says why;
3. installs it and restarts through openHop's plugin manager (the
   `plugin-manager.sock` socket openHop's own Plugins page uses), and sends
   an `update` notification.

Each version is tried once; a failed one is tried again an hour later. The
card shows the last automatic update and how it went. With it off, nothing
changes: the button above is how you update.

**Installed from a wheel or through openCatalog.** openHop only records which
repository a plugin comes from when it installs it from its own catalogue, so
after an upload, or an openCatalog install (which installs a wheel the same
way), openHop's updater can't offer an update. From 2.5.1 the page then uses
OpenBot's own updater instead, with no setup: the card shows the latest
release the bot found (the page asks it to check when it opens, if its last
check is more than 6 hours old), **Check again** asks GitHub through the bot, and
**Update now** has the bot download the release, check its SHA-256, install it
through openHop's plugin manager and restart: the same steps as automatic
updates, above. Only one update runs at a time, and never to an older version.
The bot falls back to this repository when openHop hasn't recorded one.

**Optional: let openHop's updater handle it.** To use openHop's own updater
instead, record the repository once, and mark the plugin as a local install,
as root or the repeater user, on the repeater (inside its container if it runs
in one):

```bash
python3 - <<'EOF'
import json, pathlib
p = pathlib.Path("/var/lib/openhop_repeater/plugins/openhop.openbot/state.json")
s = json.loads(p.read_text())
s["repository"] = "zfouts/openhop-openbot-plugin"
s["source"] = "local"
p.write_text(json.dumps(s, indent=2) + "\n")
EOF
```

Set `source` too. Without it, openHop labels the plugin a catalogue install
after its first one-click update. It then looks for OpenBot in its own
catalogue, which doesn't list it, and every later check fails with `plugin not
in catalogue`. openHop keeps a `source` that is already set.

openHop keeps the field through later installs and updates, uploaded or not.

## Config backups

The bot keeps a copy of the configuration every time it changes, and before
an automatic update: the last 50, and one a day for 30 days, in
`data/config_backups/`. On the **Advanced** page, **Show backups** lists them;
**Restore** loads one into the form (your companion address stays as it is),
and Save applies it. **Download** saves a copy. They hold the same secrets as
the configuration.

## Troubleshooting

| Symptom | Check |
|---|---|
| There's no **Plugins** page | openHop is older than 1.1.4. Do [Before you start](#before-you-start-get-openhop-ready-for-plugins) again for your setup. |
| The Plugins page says plugins aren't available | The plugin service isn't running. On a Pi, PC or VM: `sudo systemctl enable --now openhop-plugin-manager`. On Docker or Kubernetes, check that nothing sets `OPENHOP_PLUGIN_MANAGER` to `0`. In `config.yaml`, `plugins: enabled:` must not be `false`. |
| An install fails while downloading | The repeater can't reach the internet. It needs `github.com`, `raw.githubusercontent.com` and `pypi.org`. |
| The bot doesn't answer at all | On **Overview**, check it's connected and turned on, and open **Logs**. Check the command is switched on under **Commands** (they all start off), and that you sent it on a channel the bot answers on, not Public. If the repeater's `repeater.mode` is `no_tx`, nothing can transmit: set it to `forward` or `monitor`. |
| Updates card says **Unavailable** | 2.5.0 or older, installed from an uploaded wheel or through openCatalog. Update once from openCatalog, with automatic updates, or by uploading the new wheel; from 2.5.1 the card updates through OpenBot itself ([Updating](#updating)). |
| Updates card says GitHub did not find the repository | openHop asks GitHub without signing in, so it cannot see a private repository. Update checks need the repository to be public. |
| Check fails with `plugin not in catalogue: openhop.openbot` | openHop marked the plugin as a catalogue install during a one-click update. Set `"source": "local"` in its `state.json` (the one-time step in [Updating](#updating)), then click **Check again**. |
| Updates card says **Check failed** | The repeater could not reach GitHub, or hit GitHub's limit of 60 unauthenticated API calls an hour (shared with openHop's own plugin checks). Wait and click **Check again**. |
| Update failed | The notice shows openHop's error. A failed download changes nothing. A failed install happens after openHop has stopped the bot, so check the plugin's state on the Plugins page and start it if needed; its log has the details. |
| State `FAILED` or log shows `Companion connection lost ... retry` | Companion not listening. Check the Companion card on Node & companion (step 2), the port, and that nothing else (another plugin, a phone app) holds the companion. |
| Bot never answers | Look at the activity list in the plugin page. A `skip` entry names the reason: `channel ... not in scope`, `region ... not in scope`, `protected channel`, `banned (...)`, `requester cooldown`, `command cooldown`, `requester rate limit`. |
| Someone is ignored and you don't know why | Moderation page: **Test a name**. A rule or an automatic ban is named; lift an automatic ban there. |
| No unscoped replies | The channel needs an enabled entry under **Replies to unscoped senders**, the bot needs the channel's key (an error entry says so), and the sender must have sent a plain flood the bot could verify. Check the caps: one per sender per 24 h by default. |
| Usage shows a lot of "could not tell" | The radio delivered messages it could not match to a heard packet, such as ones queued while the bot was disconnected. |
| Silent when you list regions | The request was `?` or unscoped. Add the region to the top-level `regions`, and add `*` to allow unscoped. |
| Silent on Public | By design. |
| `!path` has no link | CoreScope is off, the frame could not be matched to the message (no packet hash), or the shortener failed and the full link did not fit. Check the log for `link shortening failed`. |
| The map link shows no route | CoreScope's observers did not hear that packet. The link only draws packets CoreScope has. |
| `!mpath` never answers | CoreScope is off, or no enabled command uses `{mpath}` (CoreScope page: **Add the !mpath command**). |
| `!mpath` says `no CoreScope observer reported hearing that` | None of CoreScope's observers heard the packet, or it had not reached CoreScope by the time the bot asked. Raise `corescope.mpath_wait_s`. |
| `!mpath` says `can't trace that copy: no packet hash` | The raw frame could not be matched to the message. Retry. |
| `{pathnames}` shows only hashes or no distance | The roster is young: wait for adverts or turn on CoreScope. Distances need `node.latitude`/`longitude` and relays that advertise positions. |
| `hop hashes unavailable for that copy` | The raw frame could not be matched to the message. Retry. |
| `!wx` replies with usage | It needs a place: `!wx 76131`, `!wx Karlsruhe`, `!wx 32.9,-97.3`. |
| `!wx <place>` says `couldn't find` | Nominatim had no match. Try `City, Country` (`Paris, FR`) or a postal code with a country (`76131 DE`). |
| `!wx 76131` gives the wrong country | Set `weather.default_country`, or ask with the country: `!wx 76131 DE`. |
| Alerts are on but nothing is announced | The card needs a channel and at least one area. Also: the alert must match a ticked severity (or, if **Only these events** is set, be one of those events), it may have been active before you turned alerts on (those are never announced), another OpenBot may have announced it first (**Status** says "heard from"), or the hourly limit or airtime budget was reached. **Check now** shows what would be announced. |
| **Find areas in my mesh** finds nothing | Nodes must have advertised a position in the last 30 days and be in the US. Add an area by code instead. |
| Status says the last check failed | weather.gov could not be reached or answered badly. The bot tries again in 10 minutes and notifies you after three failures in a row. The repeater needs to reach `api.weather.gov`. |
| Status says the bot's clock is off | The clock is more than 5 minutes from weather.gov's. Fix the repeater's time (NTP). |
| `!alerts` says `alerts unavailable since HH:MM` | The last good check is more than 10 minutes old. See the failed check above. |
| `!alerts` is silent | The command is off (switch it on under **Commands**), or no areas are set. |
| An announcement to a channel is disabled with a config problem | The channel is a number or a protected channel such as Public. Choose a named, unprotected channel. |
| Usage page says the bot didn't answer | The bot is not running, or the mailbox timed out. Check the plugin state and the log, then try again. |
| Name didn't change on other nodes | Other nodes learn the new name from an advert. Send one from the Overview page ([Advertising](#advertising)). |
| `device clock sync -> REFUSED` | The radio rejected the time set. The bot continues; check repeater firmware. |
| Channel slot `REFUSED` | Bad name or secret for that slot. Hex secrets only. |
| Edits not applied | Config is re-read within 2 s. A syntax error in hand-edited `config.json` keeps the old config; check the log. |
| Duplicate replies | Another bot answers the same trigger on the same channel. Keep triggers or channels distinct. |

Logs: the Plugins page, or `.../openhop.openbot/logs/plugin.log`. Set
`log_level` to `DEBUG` for more.

## Day to day

- **Restart**, **Logs** on the Plugins page. Five unexpected exits in a minute
  put it in `FAILED`.
- **Upgrade**: openCatalog's **Update to <version>**, the **Update now** button on the **Node & companion** page ([Updating](#updating)),
  automatic updates, or upload the new wheel. `data/` survives every way.
- **Uninstall**: press **Remove** on the **Companion** card of the **Node & companion** page
  first if you want the bot's companion gone too, then uninstall on the
  Plugins page; the manager asks whether to delete `data/` (and the roster
  and config backups with it).
