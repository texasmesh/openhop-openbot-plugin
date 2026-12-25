# How OpenBots cooperate

A LoRa mesh carries very little. Every repeater that hears a flood sends it
on again, so one short reply from a bot costs the mesh many times the bot's
own airtime. Put three bots in the same area and a single `!wx` can bring
three answers, each one repeated across the mesh.

OpenBot is built so that adding a bot to an area adds as little traffic as
possible. Bots near each other share one airtime budget, only one of them
answers a question, and all of them go quiet together when the mesh is busy.
The detail here is enough to check the behaviour yourself or to build
something compatible.

If you only want to change the settings, they are in
[Airtime limits](SETUP.md#airtime-limits).

## The short version

OpenBots send each other one kind of message: a small signed status on the
`#openbot` channel, a few times a day. From those statuses each bot works out
who its neighbours are, how much airtime they have used, and which settings
the group has agreed on.

The rest of the cooperation needs no messages between bots. Each bot listens
to the channel it is already on and decides from what it hears: whether
someone else has answered, how busy the mesh is, and whether another bot has
already announced a weather alert.

Four rules shaped the design:

- There is no server and no leader. Every bot decides for itself from what
  its own radio hears.
- Nothing is hidden. The status format is public, and anyone can read, check
  or send one.
- What another bot reports can make your bot quieter. It can never make your
  bot send more than the hourly budget you set.
- When a bot is unsure, it sends less. A neighbour it hasn't heard from for a
  while is counted as having used its whole share.

## The status message

### What it carries

Each status is one MeshCore channel-data packet (`GRP_DATA`, data type
`0x4F42`, the letters "OB") on the hashtag channel `#openbot`. Chat apps
don't show channel data, so people on `#openbot` don't see the statuses.

All integers are little-endian.

| Offset | Size | Field |
|---|---|---|
| 0 | 1 | Protocol, `1` |
| 1 | 1 | Type, `1` = status |
| 2 | 4 | Unix time, seconds |
| 6 | 32 | The sender's MeshCore public key |
| 38 | 1 | Flags. Bit 0: the bot is turned on |
| 39 | 1 | Version length *n*, at most 24, then *n* bytes of ASCII version |
| 40+*n* | 4 | Uptime, seconds |
| | 2 | Airtime used in the last hour, in tenths of a second |
| | 2 | Its own hourly airtime budget, seconds |
| | 2 | Replies sent in the last 24 hours |
| | 2 | Frames dropped or failed in the last 24 hours |
| | 2 | Its vote for the shared budget, seconds an hour. `0` means it doesn't share |
| | 1 | Its vote for the busy-mesh floor, percent |
| end − 64 | 64 | Ed25519 signature over every byte before it |

The two votes were added in OpenBot 2.3.0. A status without them is still
valid, and its sender is counted as a neighbour that doesn't vote. Later
versions may add fields before the signature; a reader ignores the ones it
doesn't know.

With a version such as `2.19.0` the whole status is 125 bytes. MeshCore
allows 165.

### Who signs it

The bot's companion signs the status with the node's own MeshCore identity
key. The private key stays inside openHop, and OpenBot never reads it.

A bot uses a status only when all of these hold:

- the signature checks against the public key inside the status,
- its time is within the last 24 hours and no more than 10 minutes ahead,
- the key isn't the bot's own,
- it arrived on the channel slot named `#openbot`.

Anything else is ignored. The name shown for a neighbour is the one in that
key's advert, if the radio has heard one, and otherwise the first 8 hex
digits of the key.

### When it is sent

| When | How often |
|---|---|
| After the bot connects | Only if its last status is more than an hour old |
| Routinely | Every 6 hours |
| While the bot is busy | At most once an hour |
| After you change either vote | Within 10 minutes |

"Busy" means the bot has used more than half its own hourly budget, or more
than its equal share of the shared one. A busy bot reports hourly so its
neighbours can see what it borrowed.

The status is charged to the airtime budget like any reply, and waits in the
same queue. If the budget has no room, the status is dropped and tried again
a minute later. A bot that is turned off sends none.

## Sharing one airtime budget

Each bot has its own hourly budget, `limits.tx_airtime_s_per_hour`. The
default is 36 seconds, which is a 1% duty cycle. Nearby bots also share a
second budget, `limits.mesh_bot_airtime_s_per_hour`, 120 seconds by default.

### Who counts as nearby

A neighbour shares the budget with your bot when:

- its status arrived over 10 hops or fewer,
- it is turned on,
- its last status is no more than 6½ hours old. A quiet bot sends one every
  6 hours, so this drops a neighbour once it misses one.

### How the share is worked out

With *n* neighbours sharing, your bot's equal share is the shared budget
divided by *n* + 1. It may also borrow what the others left unused: the
shared budget less the airtime each neighbour last reported. The bot's
budget for the hour is

```
min(own budget, max(equal share, shared budget − neighbours' use)) × busy-mesh factor
```

A neighbour's reported airtime is trusted for 90 minutes. After that the
neighbour is counted as having used its whole equal share, so old news makes
your bot more careful.

Your bot always keeps its equal share, however much the others use, and the
result is never above your own budget, whatever the others report.

### An example

Five OpenBots within 10 hops of each other share 120 s. Each has the default
36 s of its own. The equal share is 120 ÷ 5 = 24 s.

On a quiet evening the other four report 2 s, 5 s and 1 s, and the fourth
hasn't reported for two hours, so it counts as 24 s. That is 32 s used and
88 s left. Your bot may use `min(36, max(24, 88))` = 36 s, its full budget.

During a storm they report 30 s, 28 s and 25 s, and the fourth again counts
as 24 s. That is 107 s used and 13 s left. Your bot may use
`min(36, max(24, 13))` = 24 s, its equal share.

### It is best effort

Each bot goes by its neighbours' last status, which can be an hour old. For
a while the bots together can use more than the shared budget. No bot can
use more than its own hourly budget.

## Voting on the settings

The shared budget and the busy-mesh floor only work when neighbours use the
same values, and each operator sets their own. So each bot puts its
operator's two settings in its status as votes, and the bots that share use
the median of the votes, their own included.

With an even number of votes the lower of the two middle ones is used, which
is the stricter one for both settings.

| Votes for the shared budget | In force |
|---|---|
| 60 s, 120 s | 60 s |
| 60 s, 120 s, 240 s | 120 s |
| 30 s, 120 s, 120 s, 3600 s | 120 s |

With two bots the stricter setting wins. With three or more, one very strict
or very loose operator can't set the rule for everyone.

A bot whose shared budget is 0 has opted out. It doesn't vote, it doesn't
follow the result, and it uses only its own budget.

## Only one bot answers

Some answers are the same whichever bot gives them: `!wx`, `!help`, most
commands you write yourself. For those, the bots near the requester should
send one reply between them.

A bot that is about to send such a reply waits first:

```
(hops to the requester, at most 6) × 2 s  +  a random 0 to 2 s
```

A bot that heard the request directly waits up to 2 seconds. A bot three
hops away waits 6 to 8 seconds. If the hop count isn't known, it counts as 6.

While it waits, the bot watches the channel. If any node posts
`@[requester]` on that channel after the request, the bot drops its own
reply. The answer doesn't have to come from an OpenBot; any bot or person
who mentions the requester counts.

The bot closest to the requester usually answers, which also makes for the
shortest path back. The random part separates two bots at the same distance.

Some commands never stand down, because the answer depends on which bot
gives it: `!path`, `!ping`, `!me`, `!region`, `!about`, `!stats`,
`!channel`, `!version`, `!openbots` and `!airtime`. Replies to direct
messages never stand down either. You can change this for any command with
its **Yield to other bots** setting on the Commands page.

The two waits are `limits.yield_hop_s` and `limits.yield_jitter_s`.

## Backing off when the mesh is busy

Each bot adds up the airtime of every frame its radio hears over the last 10
minutes, and works out what share of that time the channel was in use.

| Channel in use | Share of the budget the bot uses |
|---|---|
| 10% or less | All of it |
| 10% to 30% | A straight line from all of it down to the floor |
| 30% or more | The floor, `limits.congestion_floor` |

The default floor is 0, so at 30% the bot stops sending until the mesh calms
down. At 20% busy with the default floor, the factor is one half. In the
storm example above, that turns 24 s into 12 s.

Bots that hear the same mesh measure about the same load and back off at
about the same time, without telling each other anything. The floor in force is the
voted one, so neighbours also agree on how far to back off.

### A busy neighbour

A bot also looks at how hard its neighbours are working. If one that
reported in the last 3 hours has used more than half its own budget, your
bot waits longer before it sends: longer for quiet air, and longer before a
reply that can stand down. The waits grow steadily and reach double when the
neighbour has used its whole budget.

### Waiting for quiet air

Before it sends a reply, an announcement or a status, the bot waits until
it has heard nothing for 2 seconds (`limits.quiet_s`). It won't wait more
than 15 seconds for that (`limits.quiet_max_s`), so a busy mesh can't
silence it for good. Adverts are the exception: they go straight to the
radio without this wait.

## Weather alerts are announced once

When weather alerts are on, each alert is one line that starts with `WX: `.
If your bot hears that line for an alert it was about to announce, on its
alerts channel and in its region, it cancels its own copy.

The line counts only when the sender's name matches an OpenBot whose
verified status arrived in the last 6½ hours. More about alerts is in
[Weather alerts](WEATHER_ALERTS.md).

## What you see as the operator

- The **OpenBots** page lists every OpenBot heard in the last 7 days: its
  version, airtime, votes, distance, and whether it shares the budget with
  yours.
- `!openbots` on `#openbot` answers with the same list, for example
  `openbots: AspenMeadowBot 2.0.0 (me), ZeBot 2.0.0`.
- The Overview's airtime card shows the budget in force and why it is below
  yours, for example "Budget 36 s → 18 s: the mesh is 24% busy, 3 OpenBots
  share 120 s."
- You get the **A newer OpenBot is nearby** notification, once per version,
  when a neighbour runs a newer OpenBot than yours (if you switched it on).

To keep a new bot out of all of it, remove `#openbot` from the **Also join**
list on the Channels page before it first connects. A bot that has already
joined keeps `#openbot` in its channel slot, and goes on sending and reading
statuses until that slot holds another channel. Set a channel of your own
for that slot on the Channels page to replace it.

A bot that isn't on `#openbot` sends no status and hears none. It still
stands down when someone else answers, and still backs off on a busy mesh,
because those rules need no status.

## What the signature does and doesn't prove

A verified status proves that whoever holds that key sent it, and that
nobody changed it on the way. It doesn't prove the sender is an honest
OpenBot. Anyone can make a MeshCore key and send well-formed statuses.

Someone who sends enough false statuses from enough keys can:

- shrink your bot's part of the shared budget to almost nothing, by posing
  as many busy neighbours,
- vote the busy-mesh floor up to 100%, so your bot no longer backs off on a
  busy mesh,
- slow your bot's replies, by posing as one busy neighbour,
- claim a newer version and trigger one **A newer OpenBot is nearby**
  notification.

They cannot make your bot use more airtime than your own hourly budget. That
limit is applied last and nothing in a status changes it.

Weather alert lines are weaker than statuses, because a channel message
carries a name and no key. Anyone who posts under the name of an OpenBot your
bot has heard recently can stop your bot announcing an alert.

For the shared budget and its votes, the damage stays small because only
bots within 10 hops count, so a status from farther away changes neither.
The median stops a single odd vote from deciding the settings, and stale or
missing news is always read as "the others are busy".

The hop limit doesn't cover everything. A status from any distance can
lengthen your bot's waits as a busy neighbour, trigger the `update`
notification, or make its sender's name count for weather alert lines.

The full threat model is in [DESIGN.md](DESIGN.md).

## Building something compatible

A bot that isn't OpenBot can take part. The least it needs to do:

1. Join the hashtag channel `#openbot`.
2. Send a status in the format above, signed with its node's MeshCore
   identity key, every 6 hours. Send one sooner, at most hourly, when it has
   used more than half its budget.
3. Report its airtime honestly. The neighbours' budgets depend on it.
4. Check the signature and the time of every status it hears, and ignore
   its own.
5. Before a reply that any bot could give, wait a time that grows with the
   hop count, and drop the reply if `@[requester]` appears on the channel
   first.
6. Mention the requester as `@[requester]` in every channel reply, so other
   bots can tell the question has been answered.

To share the budget as well, it sends the two votes and applies the formula
and the median described above.

The exact format and timings are in [CONTRACT.md](CONTRACT.md), under
"OpenBots on #openbot".
