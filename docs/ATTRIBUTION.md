# Licenses and attribution

OpenBot is free software under the [MIT License](../LICENSE).
Copyright (c) 2026 openhop-openbot-plugin contributors.

The plugin page shows the same information on its **About** tab, generated from
`about/about.toml` and the release's SBOM (see [ABOUT.md](ABOUT.md)).

## Data and services

OpenBot fetches data from these services. Each has its own terms; the
attribution each asks for is given here and on the plugin page.

| Service | Used for | License and terms |
|---|---|---|
| [Open-Meteo](https://open-meteo.com/) | `!wx` forecasts | Weather data by [Open-Meteo.com](https://open-meteo.com/), licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Free API for non-commercial use ([terms](https://open-meteo.com/en/terms)). |
| [National Weather Service](https://www.weather.gov/) (`api.weather.gov`) | Weather alerts for the areas you pick (US only), and the county and forecast zone of a position | Data from a US government service, a work of the US government and in the public domain ([disclaimer](https://www.weather.gov/disclaimer)). It needs no key and asks for a contact in the User-Agent. |
| [Nominatim](https://nominatim.org/) | Turning the place in `!wx` into a position | Data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), available under the [Open Database License (ODbL)](https://opendatacommons.org/licenses/odbl/). Used under the [Nominatim usage policy](https://operations.osmfoundation.org/policies/nominatim/): at most one request a second, with an identifying User-Agent, and results cached. |
| [CelesTrak](https://celestrak.org/) | Orbital elements for `!sat` satellite passes | Free, no key. Fetched one satellite at a time and cached for a day, as CelesTrak's [usage guidance](https://celestrak.org/NORAD/documentation/gp-data-formats.php) asks (no more often than the data changes). |
| [OpenStreetMap](https://www.openstreetmap.org/) | Position links on the plugin page | Map data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) (ODbL). The page only links to openstreetmap.org; it loads no map tiles itself. |
| CoreScope (your choice of server) | `!path` map links, `{pathnames}` hop names, the region list, channel names | Data from the CoreScope server you configure, under its operator's terms. |
| Link shorteners: [v.gd](https://v.gd/), [is.gd](https://is.gd/), [TinyURL](https://tinyurl.com/), [da.gd](https://da.gd/), or your own | Short `!path` map links (optional) | Third-party services under their own terms. Only the CoreScope map link is sent. |
| [GitHub](https://github.com/) | Update checks and automatic updates | GitHub's API and release downloads, under [GitHub's terms](https://docs.github.com/en/site-policy/github-terms/github-terms-of-service). |

A `!wx` reply on air has no room for a credit line (packets are at most 160
bytes by default); the attribution for its data is here, on the plugin page and in the
README.

## What leaves the repeater

Nothing is sent anywhere unless a feature that needs it is in use. No
telemetry.

| To | What is sent | When |
|---|---|---|
| Nominatim | The place typed after `!wx`, the default country, and the User-Agent (OpenBot's version and repository, plus `weather.contact` if set) | A `!wx` for a place not looked up in the last 30 days |
| Open-Meteo | The place's latitude and longitude, and the same User-Agent | A `!wx` not answered for that place in the last 10 minutes |
| The National Weather Service (`api.weather.gov`) | The zone codes of the areas you picked, and the User-Agent (OpenBot's version and repository, plus `weather.contact` if set) | Every 3 minutes while weather alerts are on, and for `!alerts` or **Check now** when the last check is over 5 minutes old |
| The National Weather Service | Positions rounded to 0.1 degrees (about 11 km): this bot's if ticked, and up to 25 places where nodes advertised one, to look up their county and forecast zone; or the one code you add by hand | Only when you press **Find areas in my mesh** or add a code |
| CelesTrak | A satellite's NORAD catalogue number, and the User-Agent (OpenBot's version and repository, plus `weather.contact` if set). Never a position: passes are worked out on the node | The first `!sat` (or **Try it**) for a satellite, then at most once a day for it, or an hour after a failed fetch |
| Your CoreScope server | Hop hashes (`{pathnames}`), and requests for its region and channel lists | When CoreScope is on |
| A link shortener | The CoreScope map link | When a shortener is chosen |
| GitHub | A request for this repository's releases, with `openhop-openbot/<version>` as User-Agent (never your contact); the release wheel | Update notices or automatic updates on; and, even with both off, when you open the plugin page and the last check is over 6 hours old, or when you press **Check again** or **Update now** |
| The mesh, on #openbot | A signed status: time, the bot's public key, version, uptime, on/off, airtime used in the last hour and its hourly budget, replies sent and frames dropped or failed in 24 h, and its two votes for the budget OpenBots nearby share: the shared airtime in seconds an hour (0 if it doesn't share) and the busy-mesh floor in percent | When the bot is on #openbot (`join`) |
| A webhook you configure (generic JSON), at the https URL you put in Notifications | A POST of JSON with the notification text, the event name and `"OpenBot"` as the bot name. The text is one of the operator notifications you switched on (a new OpenBot version, a sender ignored or banned with the reason, the bot started with its version and companion name, a problem such as a failed send or a config error, a new channel heard nearby) or a test message, cut to 160 bytes, in the shipped wording or your own. It can include a sender's name, a channel name, the name of a nearby OpenBot or an error message. User-Agent `OpenBot`; redirects aren't followed | When a switched-on event happens, even while the bot is off; at most 30 an hour per webhook, or the limit you set (1 to 60) |
| A Discord webhook you configure | A POST of JSON with the same text as `content`, with mentions disabled (so `@everyone` in mesh text can't ping) | As above |
| A Slack webhook you configure | A POST of JSON with the same text (`&`, `<` and `>` escaped) | As above |

## Software

OpenBot runs on these libraries (installed by openHop's plugin manager):

| Package | License | Notes |
|---|---|---|
| [openhop-core](https://pypi.org/project/openhop-core/) | MIT | MeshCore protocol, packets and crypto |
| [PyNaCl](https://github.com/pyca/pynacl) | Apache-2.0 | Ed25519 signatures; bundles [libsodium](https://libsodium.org/) (ISC) |
| [cffi](https://github.com/python-cffi/cffi) | MIT-0 | Used by PyNaCl |
| [pycparser](https://github.com/eliben/pycparser) | BSD-3-Clause | Used by cffi |
| [PyCryptodome](https://www.pycryptodome.org/) | BSD-2-Clause, Unlicense and MIT | Used by openhop-core |
| [PyYAML](https://pyyaml.org/) | MIT | Used by openhop-core |
| [sgp4](https://pypi.org/project/sgp4/) | MIT | Satellite orbit propagation for `!sat` (Brandon Rhodes, after Vallado et al.) |

OpenBot speaks the [MeshCore](https://github.com/meshcore-dev/MeshCore)
companion protocol and packet formats (MeshCore is MIT licensed) and runs as a
plugin of openHop Repeater ([openhop-dev](https://github.com/openhop-dev)).
The page loads nothing from other sites: no web fonts, scripts or map tiles.

## Logo

The OpenBot logo (`assets/logo.png`, and the icon cropped from it,
`assets/icon.png` and `ui/icon.png`) was generated with Google Gemini for this
project.

## Jokes

The jokes `!joke` ships with (`openhop_openbot/data/jokes.json`) were written
for this project with the help of Claude (Anthropic). The MeshCore and radio
ones are new; many of the rest are retellings of traditional puns and riddles
that have no known author. They are covered by the project's license.

## Acknowledgements

- [Dhovin's meshhub-bot-openhop](https://github.com/Dhovin/meshhub-bot-openhop/)
  set the openHop plugin pattern OpenBot follows.
- [Porchlight](https://github.com/mutiny19/porchlight-openhop-plugin) (GPL-3.0)
  inspired careful sending (quiet air, yielding), packet-sized replies with
  resend, channel discovery, one-click companion setup and verified updates.
  OpenBot borrowed ideas and measurements from it (such as 99-byte packets),
  not code.
- Everyone on the mesh who tested OpenBot and reported what broke.
