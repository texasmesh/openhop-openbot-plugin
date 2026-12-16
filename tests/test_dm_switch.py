"""2.16.0: a command has its own DM switch. ``enabled`` is the channel switch;
``dm: true`` answers DMs even when the command is off on channels."""

import json

import pytest

from openhop_openbot.config import DM_SWITCH_UPGRADE, apply_upgrades, defaults, load, validate
from openhop_openbot.engine.bot import Engine, Request
from openhop_openbot.store import Store


def cmd(**over):
    c = {"id": "ping", "enabled": True, "trigger": "!ping", "reply": "pong",
         "channels": [], "regions": [], "dm": None, "cooldown_s": 0}
    c.update(over)
    return c


def engine(*commands, allow_dm=True):
    cfg = defaults()
    cfg["commands"] = list(commands)
    cfg["limits"]["user_cooldown_s"] = 0
    cfg["scope"]["allow_dm"] = allow_dm
    cfg, _ = validate(cfg)
    return Engine(cfg, Store(":memory:"), node={"name": "openbot"})


def chan(text="!ping"):
    return Request(sender="bob", text=text, channel="#bot", channel_idx=2, region="*",
                   hops_n=1, hops=["a1"], hash_size=1, snr=6.0)


def dm(text="!ping"):
    return Request(sender="bob", text=text, channel="dm", channel_idx=-1, region="",
                   hops_n=0, hops=[], hash_size=1, snr=6.0, sender_prefix=bytes(6))


@pytest.mark.parametrize("enabled,dm_flag,allow,on_chan,on_dm", [
    (True, None, True, True, True),      # the default: both
    (True, None, False, True, False),    # Scope says no DMs
    (True, False, True, True, False),    # DM switch off
    (True, True, False, True, True),     # DM switch on beats Scope
    (False, None, True, False, False),   # off is off everywhere
    (False, False, True, False, False),
    (False, True, True, False, True),    # the new case: DMs only
    (False, True, False, False, True),
])
def test_channel_and_dm_switches(enabled, dm_flag, allow, on_chan, on_dm):
    e = engine(cmd(enabled=enabled, dm=dm_flag), allow_dm=allow)
    assert (e.handle(chan()).reply == "pong") is on_chan
    assert (e.handle(dm()).reply == "pong") is on_dm


def test_a_dm_only_command_is_not_a_command_on_channels():
    e = engine(cmd(enabled=False, dm=True))
    assert e.handle(chan()).reason == "no command matched"
    assert e.find_command("!ping", False) is None
    assert e.find_command("!ping", True)["id"] == "ping"
    assert [c["id"] for c in e.commands() if c["id"] == "ping"] == ["ping"]


def test_help_lists_what_answers_where_it_was_asked():
    e = engine(cmd(), cmd(id="secret", trigger="!secret", enabled=False, dm=True),
               cmd(id="help", trigger="!help", reply="{help}", dm=True))
    assert "!secret" not in e.handle(chan("!help")).reply
    assert "!secret" in e.handle(dm("!help")).reply


def loaded(tmp_path, raw):
    p = tmp_path / "config.json"
    p.write_text(json.dumps(raw))
    return load(p)[0]


def test_upgrade_keeps_a_switched_off_command_off_in_dms(tmp_path):
    cfg = loaded(tmp_path, {"commands": [cmd(enabled=False, dm=True),
                                         cmd(id="b", trigger="!b", enabled=True, dm=True),
                                         cmd(id="c", trigger="!c", enabled=False, dm=False)]})
    got = {c["id"]: c["dm"] for c in cfg["commands"]}
    assert got["ping"] is None and got["b"] is True and got["c"] is False
    assert DM_SWITCH_UPGRADE in cfg["upgrades_applied"]


def test_dm_only_set_after_the_upgrade_is_kept(tmp_path):
    cfg = loaded(tmp_path, {"commands": [cmd(enabled=False, dm=True)],
                            "upgrades_applied": [DM_SWITCH_UPGRADE]})
    assert cfg["commands"][0]["dm"] is True


def test_upgrade_tolerates_odd_shapes():
    apply_upgrades({"commands": None}, {})
    apply_upgrades({"commands": ["x", 3]}, None)


def test_help_in_a_dm_leaves_out_what_refuses_dms():
    e = engine(cmd(dm=False), cmd(id="b", trigger="!b"),
               cmd(id="help", trigger="!help", reply="{help}", dm=True), allow_dm=False)
    got = e.handle(dm("!help")).reply
    assert "!help" in got
    for absent in ("!ping", "!b", "!openbots"):
        assert absent not in got
    assert e.handle(dm()).reason == "DMs not allowed"     # still says why


def test_odd_hand_edited_values_are_cleaned():
    cfg, problems = validate({**defaults(), "commands": [
        cmd(dm="false"), cmd(id="b", trigger="!b", enabled=None)]})
    got = {c["id"]: c for c in cfg["commands"]}
    assert got["ping"]["dm"] is None and got["b"]["enabled"] is False
    assert any("dm must be" in p for p in problems)
    assert any("enabled must be" in p for p in problems)
