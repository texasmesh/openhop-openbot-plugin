"""Commands start off on a new install, keep their on/off state through upgrades,
and !openbots always answers on #openbot (and nowhere else)."""

import copy
import json
from pathlib import Path

from openhop_openbot.config import defaults, load, validate
from openhop_openbot.engine.bot import Engine, Request
from openhop_openbot.store import Store

ROOT = Path(__file__).parent.parent


def states(cfg):
    return {c["id"]: c.get("enabled", True) for c in cfg["commands"]}


def test_a_new_install_has_every_command_off_but_openbots(tmp_path):
    for raw in (None, "{}"):
        p = tmp_path / "config.json"
        if raw is None:
            p.unlink(missing_ok=True)
        else:
            p.write_text(raw)
        cfg, _ = load(p)
        on = [i for i, e in states(cfg).items() if e]
        assert on == ["openbots"]


def test_the_manifest_ships_the_same_defaults():
    manifest = json.loads((ROOT / "openhop-plugin.json").read_text())
    assert states(manifest["config"]["defaults"]) == states(defaults())


def test_saved_on_and_off_survive_an_upgrade_that_adds_a_command(tmp_path):
    shipped = defaults()
    saved = copy.deepcopy(shipped)
    for c in saved["commands"]:
        c["enabled"] = c["id"] in ("path", "ping", "help")
    saved["commands"] = [c for c in saved["commands"] if c["id"] != "version"]  # "new" one
    saved["commands_offered"] = [c["id"] for c in saved["commands"]]
    p = tmp_path / "config.json"
    p.write_text(json.dumps(saved))
    cfg, problems = load(p)
    assert not problems
    got = states(cfg)
    assert got.pop("version") is False                  # new in the upgrade: arrives off
    assert {i for i, e in got.items() if e} == {"path", "ping", "help"}


def test_a_saved_config_without_a_command_list_keeps_its_commands_on(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"limits": {"tx_gap_s": 3}}))
    cfg, _ = load(p)
    got = states(cfg)
    assert got["ping"] and got["help"] and got["openbots"]
    assert got["wx"] is False                           # off before 2.4.0 too


# ------------------------------------------------------------ !openbots

def engine(commands):
    cfg = defaults()
    cfg["commands"] = commands
    cfg["limits"]["user_cooldown_s"] = 0
    cfg, _ = validate(cfg)
    return Engine(cfg, Store(":memory:"), node={"name": "openbot"})


def req(channel="#openbot", **kw):
    base = dict(sender="bob", text="!openbots", channel=channel, channel_idx=4, region="*",
                hops_n=1, hops=["a1"], hash_size=1, snr=6.0)
    base.update(kw)
    return Request(**base)


def openbots_cmd(**over):
    c = copy.deepcopy(next(c for c in defaults()["commands"] if c["id"] == "openbots"))
    c.update(over)
    return c


def test_openbots_answers_on_openbot_even_when_switched_off():
    e = engine([openbots_cmd(enabled=False)])
    cmd, _ = e.match_command("!openbots")
    assert cmd is not None and cmd["id"] == "openbots"
    assert e.scope_check(cmd, req())[0]


def test_openbots_answers_nowhere_else():
    e = engine([openbots_cmd(channels=["#bot"], dm=True)])
    cmd, _ = e.match_command("!openbots")
    assert not e.scope_check(cmd, req(channel="#bot"))[0]
    assert not e.scope_check(cmd, req(channel="dm", channel_idx=None))[0]


def test_openbots_is_there_even_when_deleted():
    e = engine([])
    cmd, _ = e.match_command("!openbots")
    assert cmd is not None and e.scope_check(cmd, req())[0]


def test_openbots_still_obeys_protected_channels_regions_and_hops():
    e = engine([openbots_cmd()])
    cmd, _ = e.match_command("!openbots")
    e.cfg["scope"] = {"protected_channels": ["#openbot"]}
    assert not e.scope_check(cmd, req())[0]
    e.cfg["scope"] = {"max_hops": 2}
    assert not e.scope_check(cmd, req(hops_n=3))[0]
    assert e.scope_check(cmd, req(hops_n=2))[0]
    e.cfg["scope"] = {"channels": ["#bot"]}                 # the bot's channel list doesn't
    assert e.scope_check(cmd, req())[0]                     # take #openbot away from it


def test_a_private_channel_called_openbot_is_not_openbot():
    e = engine([openbots_cmd()])
    cmd, _ = e.match_command("!openbots")
    ok, why = e.scope_check(cmd, req(channel="openbot"))
    assert not ok and "not in scope" in why


def test_a_1_9_config_still_gets_version_and_channel_switched_on(tmp_path):
    from openhop_openbot.config import BASELINE_COMMANDS
    old = [c for c in defaults()["commands"] if c["id"] in BASELINE_COMMANDS]
    for c in old:
        c["enabled"] = c["id"] != "seen"
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"commands": old}))             # no commands_offered: before 2.0
    got = states(load(p)[0])
    assert got["version"] and got["channel"] and got["openbots"]
    assert got["seen"] is False and got["ping"]
    assert got["alerts"] is False                       # new after 2.4.0: arrives off


def test_a_saved_config_without_a_command_list_has_alerts_off(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"limits": {"tx_gap_s": 3}}))
    assert states(load(p)[0])["alerts"] is False


def test_alerts_ships_off_in_both_defaults():
    manifest = json.loads((ROOT / "openhop-plugin.json").read_text())
    want = {"id": "alerts", "enabled": False, "trigger": "!alerts",
            "description": "Weather alerts for this mesh's areas (US)", "reply": "{alerts}",
            "channels": [], "regions": [], "dm": None, "cooldown_s": 60, "yield": False}
    shipped = json.loads((ROOT / "config.default.json").read_text())["commands"]
    assert next(c for c in shipped if c["id"] == "alerts") == want
    assert manifest["config"]["defaults"]["commands"] == shipped


def test_a_2_x_config_gets_new_built_ins_switched_off(tmp_path):
    shipped = defaults()["commands"]
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"commands": [c for c in shipped if c["id"] != "me"],
                             "commands_offered": [c["id"] for c in shipped if c["id"] != "me"]}))
    assert states(load(p)[0])["me"] is False
