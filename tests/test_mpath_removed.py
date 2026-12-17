"""2.18.0: !mpath is gone. A saved config loses the command, any command whose
reply used {mpath}, and corescope.mpath_wait_s, once."""

import json

from openhop_openbot.config import MPATH_REMOVED, apply_upgrades, defaults, load
from openhop_openbot.engine.builtins import BUILTINS, HELP


def cmd(cid, reply, **over):
    c = {"id": cid, "enabled": True, "trigger": "!" + cid, "reply": reply,
         "channels": [], "regions": [], "dm": None, "cooldown_s": 30}
    c.update(over)
    return c


def loaded(tmp_path, raw):
    p = tmp_path / "config.json"
    p.write_text(json.dumps(raw))
    return load(p)


def test_nothing_ships_mpath():
    d = defaults()
    assert "mpath" not in {c["id"] for c in d["commands"]}
    assert "mpath_wait_s" not in d["corescope"]
    assert "mpath" not in BUILTINS and "mpath" not in HELP


def test_upgrade_drops_mpath_commands_and_the_wait(tmp_path):
    cfg, problems = loaded(tmp_path, {
        "commands": [cmd("ping", "pong"), cmd("mpath", "{mpath}"),
                     cmd("routes", "all routes: {mpath}", trigger="!routes")],
        "corescope": {"enabled": True, "base_url": "https://cs.example", "mpath_wait_s": 45},
    })
    assert problems == []
    assert [c["id"] for c in cfg["commands"]][:1] == ["ping"]
    assert not {"mpath", "routes"} & {c["id"] for c in cfg["commands"]}
    assert "mpath_wait_s" not in cfg["corescope"]
    assert cfg["corescope"]["base_url"] == "https://cs.example"
    assert MPATH_REMOVED in cfg["upgrades_applied"]


def test_upgrade_runs_once(tmp_path):
    later = cmd("mpath", "my own !mpath, nothing to do with CoreScope")
    cfg, _ = loaded(tmp_path, {"commands": [later], "upgrades_applied": [MPATH_REMOVED]})
    assert "mpath" in {c["id"] for c in cfg["commands"]}


def test_upgrade_tolerates_odd_shapes():
    for cfg in ({"commands": None, "corescope": None}, {"commands": ["x", 3], "corescope": "x"}):
        assert MPATH_REMOVED in apply_upgrades(cfg, {})["upgrades_applied"]


def test_mpath_no_longer_answers(tmp_path):
    from openhop_openbot.engine.bot import Engine, Request
    from openhop_openbot.store import Store

    cfg, _ = loaded(tmp_path, {"commands": [cmd("mpath", "{mpath}")]})
    eng = Engine(cfg, Store(":memory:"), node={"name": "openbot"})
    res = eng.handle(Request(sender="bob", text="!mpath", channel="#bot", channel_idx=1,
                             region="*", hops_n=1, hops=["a1"], hash_size=1))
    assert res.reason == "no command matched" and not res.reply
