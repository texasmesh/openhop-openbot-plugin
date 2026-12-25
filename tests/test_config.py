"""config.py: loading, defaults, validation, and configs saved by older versions.

The old configs below are shaped like what the plugin page saved under each
release (the shipped config.default.json of that tag, with an operator's
edits), so an upgrade keeps settings and gains only what is new.
"""

import copy
import json

import pytest

from openhop_openbot import config
from openhop_openbot.config import (
    BASELINE_COMMANDS,
    deep_merge,
    defaults,
    load,
    offer_new_commands,
    read_json,
    validate,
)
from openhop_openbot.engine.bot import channel_matches

PRIVATE_SECRET = "0123456789abcdef0123456789ABCDEF"
NEW_SINCE_1_9 = ["version", "channel", "openbots", "alerts", "sat", "joke", "airtime"]


def ids(cfg):
    return [c["id"] for c in cfg["commands"]]


def cmd(cid, trigger=None, reply=None, cooldown=10, **extra):
    return {"id": cid, "enabled": True, "trigger": trigger or "!" + cid,
            "description": "", "reply": reply or "{%s}" % cid, "channels": [],
            "regions": [], "dm": None, "cooldown_s": cooldown, **extra}


def write(tmp_path, obj):
    p = tmp_path / "config.json"
    p.write_text(json.dumps(obj) if not isinstance(obj, str) else obj)
    return p


# ------------------------------------------------------- old saved configs --

def v1_0_config():
    """1.0.0: no bans/auto_ban/nudges/notify, four limits, seven commands."""
    return {
        "schema_version": 1, "log_level": "DEBUG",
        "companion": {"host": "10.0.0.5", "port": 5002},
        "node": {"name": "Hilltop Bot", "latitude": 39.75, "longitude": -105.33,
                 "timezone": "America/Denver", "units": "metric", "path_hash_bytes": 1},
        "channels": [{"idx": 1, "name": "#bot"}, {"idx": 3, "name": "#east"}],
        "regions": [],
        "scope": {"channels": ["#bot", "#east"], "regions": [], "allow_dm": False,
                  "protected_channels": ["Public"], "max_hops": 4},
        "limits": {"tx_gap_s": 4, "tx_max_per_min": 5, "user_cooldown_s": 9,
                   "reply_in_request_region": False},
        "commands": [
            cmd("path"),
            cmd("ping", reply="@[{sender}] PONG {hops}"),
            cmd("seen"), cmd("whois"),
            cmd("stats", cooldown=120),
            {**cmd("wx", reply="{forecast}", cooldown=60), "enabled": True},
            cmd("help", cooldown=30),
            cmd("motd", trigger="!motd", reply="Net tonight 8pm", cooldown=300),
        ],
        "announcements": [{"id": "net", "schedule": "0 20 * * 2", "channel": "#east",
                           "text": "Net in 1 hour"}],
        "weather": {"units": "metric", "default_country": "de", "contact": "op@example.org"},
        "corescope": {"enabled": True, "base_url": "https://cs.example.org",
                      "shortener": "is.gd"},
    }


def v1_6_config():
    """1.6.0: moderation arrived; region and me are built-ins; no notify."""
    return {
        "schema_version": 1, "log_level": "INFO",
        "companion": {"host": "127.0.0.1", "port": 5001},
        "node": {"name": "Ridge", "latitude": None, "longitude": None,
                 "timezone": "Europe/Berlin", "units": "metric", "path_hash_bytes": 3,
                 "preamble_symbols": 32},
        "channels": [{"idx": 1, "name": "#bot"},
                     {"idx": 2, "name": "ops", "secret": PRIVATE_SECRET}],
        "regions": [],
        "scope": {"channels": ["#bot", "ops"], "regions": [], "allow_dm": True,
                  "protected_channels": ["Public", "#emergency"], "max_hops": None},
        "limits": {"tx_gap_s": 2.5, "tx_max_per_min": 8, "user_cooldown_s": 5,
                   "user_max_requests": 3, "user_window_s": 900,
                   "reply_in_request_region": True},
        "bans": ["spam*", {"pattern": "^badguy$", "ignore_case": False, "enabled": False}],
        "auto_ban": {"enabled": True, "strikes": 7, "window_s": 1200, "ban_h": 48},
        "nudges": [{"channel": "#bot", "text": "Use a region!", "per_sender": 2,
                    "per_channel": 20, "window_h": 12}],
        "commands": [cmd(c) for c in ("path", "ping", "mpath", "seen", "whois", "stats",
                                      "help", "about", "region", "me")],
        "announcements": [],
        "weather": {"units": "auto", "default_country": "us", "contact": ""},
        "corescope": {"enabled": False, "base_url": "", "shortener": "tinyurl.com",
                      "shortener_url": "", "shortener_key": "", "mpath_wait_s": 45},
    }


def v1_9_config():
    """1.9.0: notify without the 'channels' event; wx deleted by the operator."""
    cfg = v1_6_config()
    cfg["commands"] = [cmd(c) for c in ("path", "ping", "mpath", "seen", "whois", "stats",
                                        "help", "about", "region", "me")]
    cfg["commands"].append(cmd("openbot", trigger="!openbot", reply="ours"))
    cfg["corescope"] = {"enabled": True, "base_url": "https://cs.example.org", "regions": False,
                        "shortener": "custom", "shortener_url": "https://s.example.org/",
                        "shortener_key": "k3y", "mpath_wait_s": 20}
    cfg["notify"] = {"targets": [{"kind": "channel", "channel": "ops", "region": ""}],
                     "events": {"update": True, "ignored": False, "started": True,
                                "problems": True},
                     "max_per_hour": 4}
    return cfg


@pytest.mark.parametrize("make", [v1_0_config, v1_6_config, v1_9_config])
def test_every_old_config_loads_cleanly(tmp_path, make):
    cfg, problems = load(write(tmp_path, make()))
    assert problems == []
    # Everything 2.0 needs is there, from the defaults.
    for key in defaults():
        assert key in cfg, key
    # 1.x never saved max_packet_bytes (it arrived in 2.0.0), so these get the
    # current default; the 99 -> 160 upgrade itself is in test_packet_upgrade.py.
    assert cfg["limits"]["max_packet_bytes"] == 160 and cfg["limits"]["max_parts"] == 4
    assert "max_packet_bytes_160" in cfg["upgrades_applied"]
    assert cfg["limits"]["tx_airtime_s_per_hour"] == 36
    assert cfg["join"] == ["#openbot"]
    assert cfg["updates"] == {"auto": False} and cfg["active"] is True
    # Built-ins new since 1.9.0 arrive, after the operator's own list.
    assert ids(cfg)[-len(NEW_SINCE_1_9):] == NEW_SINCE_1_9
    # !mpath was offered before it was removed in 2.18.0; the record keeps it
    assert set(cfg["commands_offered"]) == {c["id"] for c in defaults()["commands"]} | {"mpath"}


def test_v1_0_settings_are_kept(tmp_path):
    cfg, _ = load(write(tmp_path, v1_0_config()))
    assert cfg["log_level"] == "DEBUG"
    assert cfg["companion"] == {"host": "10.0.0.5", "port": 5002}
    assert cfg["node"]["name"] == "Hilltop Bot" and cfg["node"]["path_hash_bytes"] == 1
    assert cfg["node"]["timezone"] == "America/Denver" and cfg["node"]["units"] == "metric"
    assert cfg["node"]["preamble_symbols"] == 16            # new key, default
    assert cfg["channels"] == [{"idx": 1, "name": "#bot"}, {"idx": 3, "name": "#east"}]
    assert cfg["scope"]["allow_dm"] is False and cfg["scope"]["max_hops"] == 4
    lim = cfg["limits"]
    assert (lim["tx_gap_s"], lim["tx_max_per_min"], lim["user_cooldown_s"]) == (4, 5, 9)
    assert lim["reply_in_request_region"] is False
    assert lim["user_max_requests"] == 8 and lim["user_window_s"] == 600   # new, defaults
    assert cfg["bans"] == [] and cfg["nudges"] == [] and cfg["auto_ban"]["enabled"] is False
    alerts = cfg["weather"].pop("alerts")                  # new in 2.7.0, defaults
    assert alerts == defaults()["weather"]["alerts"]
    assert cfg["weather"] == {"units": "metric", "default_country": "de",
                              "contact": "op@example.org"}
    assert cfg["corescope"]["base_url"] == "https://cs.example.org"
    assert cfg["corescope"]["shortener"] == "is.gd"
    assert "mpath_wait_s" not in cfg["corescope"]            # !mpath removed in 2.18.0
    assert cfg["announcements"] == [{"id": "net", "schedule": "0 20 * * 2", "channel": "#east",
                                     "text": "Net in 1 hour"}]
    assert not any(s["enabled"] for s in cfg["notify"]["notices"].values())
    assert "events" not in cfg["notify"]


def test_v1_0_commands_keep_their_edits_and_custom_ones(tmp_path):
    cfg, _ = load(write(tmp_path, v1_0_config()))
    by_id = {c["id"]: c for c in cfg["commands"]}
    assert ids(cfg) == ["path", "ping", "seen", "whois", "stats", "wx", "help", "motd",
                        *NEW_SINCE_1_9]
    assert by_id["ping"]["reply"] == "@[{sender}] PONG {hops}"
    assert by_id["stats"]["cooldown_s"] == 120
    assert by_id["wx"]["enabled"] is True
    assert by_id["motd"]["reply"] == "Net tonight 8pm" and by_id["motd"]["cooldown_s"] == 300
    # Keys added in later versions are normalised, not missing.
    assert all(c["aliases"] == [] or c["id"] == "channel" for c in cfg["commands"])
    assert all(c["yield"] is None or c["id"] == "alerts" for c in cfg["commands"])


def test_v1_0_config_is_treated_as_offered_the_1_9_0_set(tmp_path):
    """Documented in CONTRACT.md: a config without commands_offered counts as
    offered the 1.9.0 set, so built-ins added between 1.0 and 1.9 (mpath,
    about, region, me) are not added to a 1.0 config the operator kept."""
    cfg, _ = load(write(tmp_path, v1_0_config()))
    for cid in ("mpath", "about", "region", "me"):
        assert cid in BASELINE_COMMANDS and cid not in ids(cfg)


def test_v1_6_moderation_and_private_channel_are_kept(tmp_path):
    cfg, _ = load(write(tmp_path, v1_6_config()))
    assert cfg["channels"][1] == {"idx": 2, "name": "ops", "secret": PRIVATE_SECRET}
    assert cfg["node"]["preamble_symbols"] == 32 and cfg["node"]["path_hash_bytes"] == 3
    assert cfg["limits"]["user_max_requests"] == 3 and cfg["limits"]["user_window_s"] == 900
    assert [b["pattern"] for b in cfg["bans"]] == ["spam*", "^badguy$"]
    assert cfg["bans"][0]["enabled"] is True and cfg["bans"][0]["ignore_case"] is True
    assert cfg["bans"][1]["enabled"] is False and cfg["bans"][1]["ignore_case"] is False
    assert cfg["auto_ban"] == {"enabled": True, "strikes": 7, "window_s": 1200, "ban_h": 48}
    (n,) = cfg["nudges"]
    assert (n["channel"], n["text"], n["per_sender"], n["per_channel"], n["window_h"]) == \
        ("#bot", "Use a region!", 2, 20, 12)
    assert cfg["corescope"]["shortener"] == "tinyurl.com"
    assert "mpath_wait_s" not in cfg["corescope"]          # !mpath removed in 2.18.0
    assert "mpath" not in ids(cfg)
    assert cfg["corescope"]["regions"] is True             # new key, default


def test_v1_9_notify_and_deleted_wx(tmp_path):
    cfg, problems = load(write(tmp_path, v1_9_config()))
    assert problems == []
    # wx was in the 1.9.0 set and the operator deleted it: it stays deleted.
    assert "wx" not in ids(cfg)
    assert "wx" in cfg["commands_offered"]
    n = cfg["notify"]
    assert n["targets"] == [{"kind": "channel", "channel": "ops", "region": "", "id": "t1",
                             "default": True, "max_per_hour": 0}]
    # the five switches of 1.9.0 became one per notification, each as its switch was
    from openhop_openbot.engine.notify import NOTICES
    assert {k: s["enabled"] for k, s in n["notices"].items()} == {
        k: v.legacy in ("update", "started", "problems") for k, v in NOTICES.items()}
    assert n["max_per_hour"] == 4
    cs = cfg["corescope"]
    assert (cs["shortener"], cs["shortener_url"], cs["shortener_key"]) == \
        ("custom", "https://s.example.org/", "k3y")
    assert cs["regions"] is False and "mpath_wait_s" not in cs


def test_a_custom_command_named_like_a_new_built_in_wins(tmp_path):
    """The operator's !openbot custom command (id 'openbot') is not the
    'openbots' built-in, so both exist; one with the built-in's id blocks it."""
    old = v1_9_config()
    old["commands"].append(cmd("channel", trigger="!chan", reply="mine"))
    cfg, problems = load(write(tmp_path, old))
    assert problems == []
    by_id = {c["id"]: c for c in cfg["commands"]}
    assert by_id["openbot"]["reply"] == "ours" and "openbots" in by_id
    assert by_id["channel"]["reply"] == "mine" and by_id["channel"]["trigger"] == "!chan"
    assert ids(cfg).count("channel") == 1


def test_a_new_built_in_that_takes_an_existing_trigger_is_reported_not_doubled(tmp_path):
    old = v1_9_config()
    old["commands"].append(cmd("myver", trigger="!version", reply="v0"))
    cfg, problems = load(write(tmp_path, old))
    by_trigger = {c["trigger"]: c["id"] for c in cfg["commands"]}
    assert by_trigger["!version"] == "myver"                 # the operator's wins
    assert "version" not in ids(cfg)
    assert any("version" in p and "duplicate" in p for p in problems)


# ------------------------------------------- once, and deleted stays deleted --

def save_like_the_page(path, cfg, delete=()):
    """What the page writes back: the commands it shows, and commands_offered."""
    raw = json.loads(path.read_text())
    raw["commands"] = [c for c in cfg["commands"] if c["id"] not in delete]
    raw["commands_offered"] = cfg["commands_offered"]
    path.write_text(json.dumps(raw))


def test_new_built_ins_are_offered_once_and_deleted_ones_do_not_return(tmp_path):
    p = write(tmp_path, v1_9_config())
    cfg, _ = load(p)
    assert ids(cfg)[-len(NEW_SINCE_1_9):] == NEW_SINCE_1_9
    save_like_the_page(p, cfg, delete={"openbots", "version"})
    cfg2, problems = load(p)
    assert problems == []
    assert "openbots" not in ids(cfg2) and "version" not in ids(cfg2)
    assert ids(cfg2).count("channel") == 1
    # And again: a restart changes nothing.
    cfg3, _ = load(p)
    assert ids(cfg3) == ids(cfg2)


def test_load_is_repeatable_without_the_page_saving(tmp_path):
    """The bot never writes config.json; loading twice gives the same result
    (the new built-ins once each, not twice)."""
    p = write(tmp_path, v1_9_config())
    a, _ = load(p)
    b, _ = load(p)
    assert ids(a) == ids(b)
    assert len(ids(b)) == len(set(ids(b)))


def test_a_built_in_shipped_later_reaches_a_config_that_recorded_offers(tmp_path):
    """A 2.0 config that already recorded every 2.0 id gets a 2.1 built-in."""
    shipped = defaults()
    future = copy.deepcopy(shipped)
    future["commands"].append(cmd("future"))
    saved = {"commands": [cmd("ping")], "commands_offered": [c["id"] for c in shipped["commands"]]}
    cfg, added = offer_new_commands(deep_merge(future, saved), future)
    assert added == ["future"] and ids(cfg) == ["ping", "future"]
    cfg2, added2 = offer_new_commands(cfg, future)
    assert added2 == [] and ids(cfg2) == ["ping", "future"]


def test_offer_ignores_unusable_saved_shapes():
    cfg, added = offer_new_commands({"commands": "garbage"}, defaults())
    assert added == [] and cfg["commands"] == "garbage"
    cfg, added = offer_new_commands({"commands": [], "commands_offered": "nope"}, defaults())
    assert added == NEW_SINCE_1_9                           # treated as never recorded


def test_offer_does_not_share_objects_with_the_defaults():
    dflt = defaults()
    cfg, _ = offer_new_commands({"commands": []}, dflt)
    first = cfg["commands"][0]["id"]
    cfg["commands"][0]["reply"] = "changed"
    (shipped,) = [c for c in dflt["commands"] if c["id"] == first]
    assert shipped["reply"] != "changed"


def test_without_saved_commands_the_shipped_list_is_used_untouched(tmp_path):
    cfg, _ = load(write(tmp_path, {"node": {"name": "x"}}))
    assert ids(cfg) == ids(defaults())
    assert "commands_offered" not in cfg


# ------------------------------------------------ '#name' vs private 'name' --

def test_hashtag_and_private_channels_with_the_same_name_stay_distinct(tmp_path):
    p = write(tmp_path, {
        "channels": [{"idx": 1, "name": "#openbot"},
                     {"idx": 2, "name": "openbot", "secret": PRIVATE_SECRET}],
        "commands": [cmd("ob", channels=["#openbot"]), cmd("any", channels=["openbot"])],
        "commands_offered": [c["id"] for c in defaults()["commands"]],
    })
    cfg, problems = load(p)
    assert problems == []
    assert [(c["idx"], c["name"], c.get("secret")) for c in cfg["channels"]] == \
        [(1, "#openbot", None), (2, "openbot", PRIVATE_SECRET)]
    ob, any_ = cfg["commands"]
    assert ob["channels"] == ["#openbot"] and any_["channels"] == ["openbot"]
    # '#openbot' is the hashtag channel only; 'openbot' covers either.
    assert channel_matches("#openbot", "#openbot")
    assert not channel_matches("#openbot", "openbot")
    assert channel_matches("openbot", "openbot") and channel_matches("openbot", "#openbot")


def test_a_private_channel_needs_its_secret():
    cfg, problems = validate(deep_merge(defaults(), {"channels": [
        {"idx": 1, "name": "#bot"},
        {"idx": 2, "name": "ops"},
        {"idx": 3, "name": "ops2", "secret": "not-hex"},
        {"idx": 4, "name": "ops3", "secret": PRIVATE_SECRET[:-1]},
    ]}))
    assert [c["name"] for c in cfg["channels"]] == ["#bot"]
    assert len([p for p in problems if "32-hex secret" in p]) == 3
    # The secret never appears in a problem.
    assert not any("not-hex" in p for p in problems)


def test_a_hashtag_channel_may_carry_a_secret_and_keeps_it():
    cfg, problems = validate(deep_merge(defaults(), {"channels": [
        {"idx": 5, "name": "#x", "secret": PRIVATE_SECRET}]}))
    assert problems == [] and cfg["channels"] == [{"idx": 5, "name": "#x",
                                                   "secret": PRIVATE_SECRET}]


def test_channel_slots_must_be_1_to_39_and_unique():
    cfg, problems = validate(deep_merge(defaults(), {"channels": [
        {"idx": 0, "name": "#public"}, {"idx": 40, "name": "#hi"},
        {"idx": "7", "name": "#seven"}, {"idx": 7, "name": "#dup"},
        {"idx": "x", "name": "priv", "secret": PRIVATE_SECRET}, "junk",
    ]}))
    assert cfg["channels"] == [{"idx": 7, "name": "#seven"}]
    assert len(problems) == 5
    assert not any(PRIVATE_SECRET in p for p in problems)
    assert any(p.startswith("channel priv: idx must be a number") for p in problems)


# ------------------------------------------------------------ loading/files --

def test_missing_config_file_is_the_defaults(tmp_path):
    cfg, problems = load(tmp_path / "nope.json")
    assert problems == [] and ids(cfg) == ids(defaults())
    assert cfg["limits"]["max_packet_bytes"] == 160


@pytest.mark.parametrize("text", ["{not json", "", "\x00\x01garbage"])
def test_unparseable_config_raises_value_error(tmp_path, text):
    # The hub catches ValueError and keeps the last good config.
    with pytest.raises(ValueError):
        load(write(tmp_path, text))


@pytest.mark.parametrize("text", ["[]", "[1, 2]", "42", '"str"', "null"])
def test_config_that_is_not_an_object_raises_value_error(tmp_path, text):
    with pytest.raises(ValueError, match="JSON object"):
        read_json(write(tmp_path, text))


def test_read_json_missing_file_is_empty(tmp_path):
    assert read_json(tmp_path / "missing.json") == {}


def test_defaults_fall_back_through_candidates(tmp_path, monkeypatch, caplog):
    bad = tmp_path / "bad.json"
    bad.write_text("{oops")
    good = tmp_path / "good.json"
    good.write_text('{"log_level": "WARNING"}')
    monkeypatch.setattr(config, "_default_paths", lambda: [tmp_path / "none.json", bad, good])
    assert defaults() == {"log_level": "WARNING"}
    monkeypatch.setattr(config, "_default_paths", lambda: [tmp_path / "none.json", bad])
    assert defaults() == {}
    assert "config.default.json not found" in caplog.text


def test_the_shipped_defaults_validate_without_problems():
    cfg, problems = validate(defaults())
    assert problems == []
    assert ids(cfg) == ids(defaults())


def test_data_dir_follows_the_plugin_manager(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENHOP_PLUGIN_DATA", str(tmp_path))
    assert config.data_dir() == tmp_path.resolve()
    assert config.default_config_path() == tmp_path.resolve() / "config.json"


def test_deep_merge_merges_objects_and_replaces_lists():
    base = {"a": {"x": 1, "y": [1, 2]}, "l": [1], "keep": True}
    out = deep_merge(base, {"a": {"y": [3]}, "l": [], "new": {"z": 1}})
    assert out == {"a": {"x": 1, "y": [3]}, "l": [], "keep": True, "new": {"z": 1}}
    out["a"]["x"] = 99
    assert base["a"]["x"] == 1                              # no shared state
    assert deep_merge(base, None) == base
    assert deep_merge({"a": {"x": 1}}, {"a": 5}) == {"a": 5}


# ----------------------------------------------------------------- clamps ---

def lim(over):
    cfg, problems = validate(deep_merge(defaults(), {"limits": over}))
    return cfg["limits"], problems


@pytest.mark.parametrize("value, expect", [(64, 64), (255, 255), ("120", 120), (99.0, 99)])
def test_max_packet_bytes_in_range_is_kept(value, expect):
    limits, problems = lim({"max_packet_bytes": value})
    assert problems == [] and limits["max_packet_bytes"] == expect
    assert isinstance(limits["max_packet_bytes"], int)


@pytest.mark.parametrize("value", [63, 256, 0, -1, 99.5, "abc", True, float("nan"),
                                   float("inf"), [99], {"n": 99}])
def test_max_packet_bytes_out_of_range_falls_back_to_the_default(value):
    limits, problems = lim({"max_packet_bytes": value})
    assert limits["max_packet_bytes"] == 160
    assert len(problems) == 1 and "limits.max_packet_bytes must be 64-255" in problems[0]


@pytest.mark.parametrize("value", [None, ""])
def test_blank_limit_is_the_default_without_a_problem(value):
    limits, problems = lim({"max_packet_bytes": value})
    assert problems == [] and limits["max_packet_bytes"] == 160


def test_other_limits_clamp_to_their_ranges():
    limits, problems = lim({"tx_airtime_s_per_hour": 0, "quiet_s": 31, "max_parts": 2.5,
                            "user_max_requests": 1001, "user_window_s": "x",
                            "part_gap_s": 5})
    assert limits["tx_airtime_s_per_hour"] == 36 and limits["quiet_s"] == 2
    assert limits["max_parts"] == 4 and limits["user_max_requests"] == 8
    assert limits["user_window_s"] == 600 and limits["part_gap_s"] == 5
    assert len(problems) == 5


def test_limits_that_are_not_an_object_are_reported_and_defaulted():
    cfg, problems = validate(deep_merge(defaults(), {"limits": "fast"}))
    assert any("limits must be an object" in p for p in problems)
    assert cfg["limits"]["max_packet_bytes"] == 160 and cfg["limits"]["user_max_requests"] == 8


def test_node_settings_are_checked():
    cfg, problems = validate(deep_merge(defaults(), {"node": {
        "path_hash_bytes": 4, "preamble_symbols": 2, "name": "x" * 32}}))
    assert cfg["node"]["path_hash_bytes"] is None
    assert cfg["node"]["preamble_symbols"] == 16
    assert cfg["node"]["name"] == "x" * 32                  # kept; just not applied
    assert len(problems) == 3 and any("31" in p for p in problems)


def test_bad_booleans_fall_back_with_a_problem():
    cfg, problems = validate(deep_merge(defaults(), {
        "active": "yes", "updates": {"auto": 1}, "corescope": {"regions": "no"},
        "discovery": {"enabled": "off"}}))
    assert cfg["active"] is True and cfg["updates"] == {"auto": False}
    assert cfg["corescope"]["regions"] is True and cfg["discovery"]["enabled"] is True
    assert len(problems) == 4


def test_commands_are_normalised_and_bad_ones_skipped():
    cfg, problems = validate(deep_merge(defaults(), {"commands": [
        {"trigger": "!a", "cooldown_s": "x"},
        {"id": "b", "trigger": "  "},
        "not a command",
        {"id": "c", "trigger": "!A"},                          # same trigger, any case
        {"id": "d", "trigger": "!d", "cooldown_s": -5, "yield": "yes",
         "aliases": "!dd, !a, !e"},
    ]}))
    by_id = {c["id"]: c for c in cfg["commands"]}
    assert list(by_id) == ["a", "d"]
    assert by_id["a"]["cooldown_s"] == 10.0                 # bad -> 10 s
    assert by_id["d"]["cooldown_s"] == 0.0 and by_id["d"]["yield"] is None
    assert by_id["d"]["aliases"] == ["!dd", "!e"]           # !a is a trigger
    assert len(problems) == 6


def test_join_keeps_hashtag_names_once():
    cfg, problems = validate(deep_merge(defaults(), {"join": "#a, b, #a, #c"}))
    assert cfg["join"] == ["#a", "#c"] and len(problems) == 1


def test_announcements_need_a_schedule_and_a_channel():
    cfg, problems = validate(deep_merge(defaults(), {"announcements": [
        {"schedule": "every 1h", "channel": "#bot", "text": "hi"},
        {"id": "bad", "schedule": "whenever", "channel": "#bot"},
        {"id": "nochan", "schedule": "*/5 * * * *"},
    ]}))
    assert [a["id"] for a in cfg["announcements"]] == ["ann1"]
    assert len(problems) == 2


def test_shortener_choice_is_checked():
    _, problems = validate(deep_merge(defaults(), {"corescope": {"shortener": "bit.ly"}}))
    assert len(problems) == 1 and "corescope.shortener must be one of" in problems[0]
    _, problems = validate(deep_merge(defaults(), {"corescope": {
        "shortener": "custom", "shortener_url": "http://insecure.example"}}))
    assert len(problems) == 1 and problems[0].startswith("corescope.shortener_url")


def test_validate_does_not_modify_its_input():
    raw = deep_merge(defaults(), {"limits": {"max_packet_bytes": 999}, "channels": [{"idx": 0}]})
    before = copy.deepcopy(raw)
    validate(raw)
    assert raw == before


# ------------------------------------------------- sections of the wrong type --

def test_an_announcement_that_is_not_an_object_is_skipped():
    cfg, problems = validate(deep_merge(defaults(), {"announcements": [
        "every 1h", {"schedule": "every 1h", "channel": "#bot", "text": "hi"}]}))
    assert [a["id"] for a in cfg["announcements"]] == ["ann2"] and len(problems) == 1


@pytest.mark.parametrize("key", ["node", "scope", "corescope"])
def test_a_section_that_is_not_an_object_is_reported_not_fatal(key):
    cfg, problems = validate(deep_merge(defaults(), {key: "oops"}))
    assert problems


@pytest.mark.parametrize("key", ["channels", "commands", "announcements"])
@pytest.mark.parametrize("bad", ["oops", 5, True, {"a": 1}])
def test_a_list_section_of_the_wrong_type_is_reported_and_defaulted(key, bad):
    cfg, problems = validate(deep_merge(defaults(), {key: bad}))
    assert f"{key} must be a list; using the defaults" in problems
    assert isinstance(cfg[key], list)


@pytest.mark.parametrize("key, bad", [("commands", 5), ("commands", True), ("commands", "x"),
                                      ("node", "oops"), ("scope", 7), ("announcements", 3)])
def test_load_reports_a_section_of_the_wrong_type_before_upgrading(tmp_path, key, bad):
    """load() runs the one-time upgrades and the command offer before
    validate(); a saved section of the wrong type must not crash them."""
    cfg, problems = load(write(tmp_path, {key: bad}))      # no upgrades_applied yet
    assert any(p.startswith(key + " must be") for p in problems)
    assert isinstance(cfg[key], type(defaults()[key]))
    assert "dm_switch_2_16" in cfg["upgrades_applied"]
