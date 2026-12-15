"""!sat: config validation, the default command, the {satpass} builtin and the hub."""

import copy
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from openhop_openbot.config import deep_merge, defaults, load, validate
from openhop_openbot.services import satellites as S

ROOT = Path(__file__).resolve().parent.parent
FIX = Path(__file__).parent / "fixtures"
ISS = json.loads((FIX / "iss_2026-12-15.json").read_text())
GOES = json.loads((FIX / "goes18_2026-12-15.json").read_text())
START = datetime(2026, 12, 15, 18, 0, tzinfo=timezone.utc).timestamp()


# ---------------------------------------------------------------- config ----

def sats(block):
    out, problems = validate(deep_merge(defaults(), {"satellites": block}))
    return out["satellites"], [p for p in problems if "satellites" in p]


def test_defaults():
    s, problems = sats({})
    assert s == {"min_elevation_deg": 10, "hours": 48, "aliases": {}}
    assert problems == []


def test_default_command_ships_off():
    for cfg in (defaults(), json.loads((ROOT / "openhop-plugin.json").read_text())
                ["config"]["defaults"]):
        cmd = next(c for c in cfg["commands"] if c["id"] == "sat")
        assert cmd["enabled"] is False and cmd["trigger"] == "!sat"
        assert cmd["reply"] == "{satpass}" and cmd["cooldown_s"] == 60
        assert cfg["satellites"] == {"min_elevation_deg": 10, "hours": 48, "aliases": {}}


def test_ranges():
    s, problems = sats({"min_elevation_deg": 70, "hours": 2})
    assert s["min_elevation_deg"] == 10 and s["hours"] == 48
    assert any("satellites.min_elevation_deg" in p for p in problems)
    assert any("satellites.hours" in p for p in problems)
    s, problems = sats({"min_elevation_deg": 0, "hours": 72})
    assert (s["min_elevation_deg"], s["hours"], problems) == (0, 72, [])


def test_not_an_object():
    s, problems = sats(["x"])
    assert s["hours"] == 48 and problems


def test_aliases():
    s, problems = sats({"aliases": {"My-Cube": 99999, "SO 50": "27607", "bad": "abc",
                                    "zero": 0, "flag": True, "": 5, "x" * 30: 7}})
    assert s["aliases"] == {"mycube": 99999, "so50": 27607}
    assert len(problems) == 5


def test_aliases_not_object():
    s, problems = sats({"aliases": [1, 2]})
    assert s["aliases"] == {} and problems


def test_alias_limit():
    s, problems = sats({"aliases": {"a%d" % i: i + 1 for i in range(51)}})
    assert len(s["aliases"]) == 50 and any("at most 50" in p for p in problems)


def test_upgrade_offers_sat_off(tmp_path):
    saved = copy.deepcopy(defaults())
    saved["commands"] = [c for c in saved["commands"] if c["id"] != "sat"]
    for c in saved["commands"]:
        c["enabled"] = True
    saved["commands_offered"] = [c["id"] for c in saved["commands"]]
    del saved["satellites"]
    p = tmp_path / "config.json"
    p.write_text(json.dumps(saved))
    cfg, problems = load(p)
    assert next(c for c in cfg["commands"] if c["id"] == "sat")["enabled"] is False
    assert cfg["satellites"]["hours"] == 48
