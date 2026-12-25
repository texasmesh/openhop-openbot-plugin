# Weather alerts

**Best effort only. This is not an official warning system.** An alert can be
late, capped, or never sent on a busy mesh. Use NOAA Weather Radio or Wireless
Emergency Alerts to stay safe.

OpenBot can announce National Weather Service alerts for the areas you pick,
on one mesh channel, and answer `!alerts` on request. It is for the US only:
the data comes from `api.weather.gov`. It is off until you turn it on, and
nothing is sent until a channel and at least one area are set.

Each alert goes out as one short line that fits one packet, never in parts:

```
WX: Flood Warning, Broomfield, CO, until Tue 9:30 AM [A3F9]
```

The text always starts with `WX: `, so it can't be taken for a command. The
code in brackets names the alert, and it is how other OpenBots recognise it.

## Set it up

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
   - Or type a code under **Add by code** (`COC491` is a county, `COZ192` a
     forecast zone) and press **Add**. The bot looks the code up at
     weather.gov. To find yours, the page links to weather.gov's lists of
     [county codes](https://www.weather.gov/pimar/FIPSCodes) and
     [forecast zone codes](https://www.weather.gov/pimar/PubZone). A county's
     code is its state, `C`, and the last three digits of its FIPS code:
     FIPS 08013 in Colorado is `COC013`.
   - Tick the areas to announce, up to 30.
6. Under **Which alerts**, tick the severities to announce. Or, for tighter
   control, tick events under **Only these events**: then only those are
   announced, whatever their severity.
7. Set **At most, per hour**.
8. Save. **Status** at the bottom shows the last check and the alerts now
   active in your areas. **Check now** asks weather.gov at once and tells you
   what would be announced; it sends nothing, and works once every 30 seconds.

## What each setting means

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

## Find areas in my mesh

The bot takes its own position (if **Include this bot's own position** is
ticked) and the positions nodes advertised in the last 30 days. It groups
them into 0.1 degree cells (about 11 km), keeps the 25 cells with the most
nodes, and asks weather.gov for the county and forecast zone of each. Each
cell is looked up once and the answer is kept for 30 days in
`data/nws_zones.json`, so pressing the button again costs little. Positions
outside the US are skipped. Only the rounded cell goes to weather.gov, never
a node's name or exact position.

## How the bot avoids repeats

- **Once per alert.** An alert and its updates are one chain. The first
  message is announced; updates to it are not. If an alert is raised to
  Extreme, that is announced once more.
- **Only new alerts.** An alert already more than 30 minutes old when the bot
  first sees it is marked as seen, not announced. Turning alerts on never
  sends what was already active, and a restart doesn't repeat what was sent.
- **No cancel or expiry messages.**
- **Never on Public.** See [Public and protected channels](#public-and-protected-channels).

## How bots share one announcement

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

## When it checks

While alerts are on with a channel and areas, the bot asks weather.gov every 3
minutes, and 10 minutes after a failed check.

## `!alerts`

`!alerts` lists what is active in your areas. It ships off, like every
command: switch it on on the **Commands** page. It doesn't yield to other
bots, and has a 60 second cooldown. It answers from the last check and
refreshes it first when that is older than 5 minutes. It works with
announcements off, as long as areas are set.

```
Extreme/Severe alerts as of 14:02: Flood Warning (Broomfield, CO) til 9:30 AM; High Wind Warning (Gilpin, CO) til 6:00 PM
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

## Telling you when something is wrong

Under [Operator notifications](SETUP.md#operator-notifications), three
notifications cover weather alerts. Switch on the ones you want:

- **A severe alert was not sent**: a Severe or Extreme alert could not be
  announced (at most once an hour unless you change it);
- **Alert checks are failing**: three checks of weather.gov failed in a row;
- **The clock is off**: the bot's clock is more than 5 minutes off
  weather.gov's. Alert times can then be wrong, and alerts can be skipped.

The page also shows these under **Status**.

## What is sent to weather.gov

| When | What is sent |
|---|---|
| Every 3 minutes while alerts are on (10 after a failure), and for `!alerts` or **Check now** | The zone codes you picked |
| You press **Find areas in my mesh** | Positions rounded to 0.1 degrees: this bot's if ticked, and up to 25 places where nodes advertised one |
| You add a code by hand | That code |

Every request also carries a User-Agent with OpenBot's version and
repository, and `weather.contact` if you set one. weather.gov is public US
government data and needs no key. See
[ATTRIBUTION.md](ATTRIBUTION.md#what-leaves-the-repeater).

## Public and protected channels

Since 2.7.0 the bot sends nothing to Public (slot 0) or to a channel in
`scope.protected_channels`, except replies to commands, their follow-ups and
nudges, and those keep their own scope rules. Announcements and notifications
are refused there when they are sent. The page leaves these channels out of
its lists, and config validation disables an announcement whose channel is a
number or a protected channel, with a config problem on the page.
