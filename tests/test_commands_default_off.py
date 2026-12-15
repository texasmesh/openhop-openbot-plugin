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
