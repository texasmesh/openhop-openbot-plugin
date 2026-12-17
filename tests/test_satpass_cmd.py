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


# --------------------------------------------------------------- builtin ----

from openhop_openbot.engine.builtins import BUILTINS, HELP, sat_reply  # noqa: E402
from openhop_openbot.services.geocode import Place  # noqa: E402

from .test_engine import make, req  # noqa: E402

KEY = "a1b2c3d4e5f6" + "0" * 52


class FakeCatalog:
    def __init__(self, result=None, exc=None):
        self.result, self.exc, self.asked = result, exc, []

    def get(self, n):
        self.asked.append(n)
        if self.exc:
            raise self.exc
        if self.result is None:
            return None
        return S.Elements(number=n, name=self.result["OBJECT_NAME"], fields=self.result,
                          epoch=START, fetched=START)


class FakeGeo:
    def __init__(self, place=None, exc=None):
        self.place, self.exc, self.asked = place, exc, []

    def lookup(self, q):
        self.asked.append(q)
        if self.exc:
            raise self.exc
        return self.place


KA = Place(lat=49.0, lon=8.4, label="Karlsruhe, DE", country="de")


def ctx(cat=None, geo=None, **kw):
    eng, store = make()
    base = eng.context(req("!sat"), args="", now=START, part_bytes=99, max_bytes=396)
    base.update(satellites=cat if cat is not None else FakeCatalog(ISS), geocoder=geo,
                tz="UTC", **kw)
    return base, store


def sat(text, **kw):
    c, _ = ctx(**kw)
    return BUILTINS["satpass"](c, text)


def test_usage():
    assert sat("") == S.SAT_USAGE


def test_disabled_without_catalog():
    c, _ = ctx()
    c["satellites"] = None
    assert BUILTINS["satpass"](c, "iss") == "satellite passes disabled"


def test_unknown_name():
    assert sat("bogus") == "don't know 'bogus'; try a NORAD number"


def test_no_location_anywhere():
    assert sat("iss", self_pos=None) == "no location: add a place, e.g. !sat iss 76131"


def test_node_position_and_name():
    out = sat("iss", self_pos=(39.9, -105.3), gateway="Hilltop")
    assert out == "ISS for Hilltop: Tue 19:01 WNW>SE 52° 11m"       # the next pass only


def test_sender_advert_beats_node():
    c, store = ctx(self_pos=(39.9, -105.3))
    store.upsert_node(KEY, name="bob", lat=49.0, lon=8.4, heard=START - 60, advert=True)
    out = BUILTINS["satpass"](c, "iss")
    assert out.startswith("ISS for you: Wed 04:00 ")


def test_dm_sender_found_by_key():
    c, store = ctx(self_pos=None, sender_prefix=bytes.fromhex(KEY[:12]))
    store.upsert_node(KEY, name="Robert", lat=49.0, lon=8.4, advert=True)
    store.upsert_node("ff" * 32, name="bob", lat=-33.9, lon=151.2, advert=True)
    assert BUILTINS["satpass"](c, "iss").startswith("ISS for you: Wed 04:00 ")


def test_place_beats_sender():
    geo = FakeGeo(KA)
    c, store = ctx(geo=geo, self_pos=(39.9, -105.3))
    store.upsert_node(KEY, name="bob", lat=-33.9, lon=151.2, advert=True)
    out = BUILTINS["satpass"](c, "SO-50 Karlsruhe")
    assert geo.asked == ["Karlsruhe"]
    assert out.startswith("SO-50 for Karlsruhe, DE: ")
    assert c["satellites"].asked == [27607]


def test_two_word_short_name():
    geo = FakeGeo(KA)
    c, _ = ctx(geo=geo)
    out = BUILTINS["satpass"](c, "so 50 karlsruhe")
    assert c["satellites"].asked == [27607] and geo.asked == ["karlsruhe"]
    assert out.startswith("SO 50 for Karlsruhe, DE: ")


def test_norad_number_uses_object_name():
    assert sat("25544", self_pos=(39.9, -105.3)).startswith("ISS (ZARYA) for openbot: ")


def test_sysop_alias():
    c, _ = ctx(self_pos=(39.9, -105.3))
    c["cfg"] = dict(c["cfg"], satellites={"aliases": {"club": 25544}, "hours": 48,
                                          "min_elevation_deg": 10})
    assert BUILTINS["satpass"](c, "Club").startswith("CLUB for openbot: ")


def test_place_errors():
    assert sat("iss nowhere", geo=FakeGeo(None)) == "couldn't find 'nowhere'"
    assert sat("iss x", geo=FakeGeo(exc=OSError())) == "location lookup unavailable, try later"
    assert sat("iss x", geo=None) == "location lookup unavailable, try later"


def test_catalog_errors():
    assert sat("iss", self_pos=(1, 2), cat=FakeCatalog(None)) == "no orbit data for 25544"
    assert sat("iss", self_pos=(1, 2), cat=FakeCatalog(exc=S.SatDataUnavailable())) == \
        "satellite data unavailable, try later"


def test_geo():
    out = sat("51850", self_pos=(39.9, -105.3), cat=FakeCatalog(GOES))
    assert out.startswith("GOES 18 is geostationary; from openbot: az ")


def test_no_passes_respects_settings():
    c, _ = ctx(self_pos=(80.0, 0.0), cat=FakeCatalog(ISS))   # ISS never rises this far north
    assert BUILTINS["satpass"](c, "iss") == "ISS for openbot: no passes above 10° in 48h"


def test_documented():
    assert "satpass" in HELP and "sat" in HELP and BUILTINS["sat"] is BUILTINS["satpass"]


def test_sat_reply_helper():
    c, _ = ctx(self_pos=(39.9, -105.3))
    assert sat_reply(c, "iss").startswith("ISS for openbot: ")


def test_through_the_engine(monkeypatch):
    cmds = [c for c in defaults()["commands"]]
    for c in cmds:
        c["enabled"] = c["id"] == "sat"
    eng, _ = make({"commands": cmds}, self_pos=(39.9, -105.3))
    eng.satellites = FakeCatalog(ISS)
    monkeypatch.setattr(S.time, "time", lambda: START)
    res = eng.handle(req("!sat iss"))
    assert res.matched == "sat" and res.reply.startswith("ISS for openbot: ")


# ------------------------------------------------------------------- hub ----

from openhop_openbot.hub import Hub  # noqa: E402

from .test_hub import FakeClient  # noqa: E402


@pytest.fixture
def hub(tmp_path):
    (tmp_path / "config.json").write_text(json.dumps({"node": {"timezone": "UTC"}}))
    h = Hub(tmp_path / "config.json", tmp_path)
    h.client = FakeClient()
    h.node.update(name="openbot", self_pos=(39.9, -105.3))
    return h


def test_hub_builds_one_catalog_on_the_store(hub):
    cat = hub.engine.satellites
    assert isinstance(cat, S.SatelliteCatalog) and cat.store is hub.store
    assert "openhop-openbot/" in cat.user_agent
    hub.cfg = deep_merge(hub.cfg, {"weather": {"contact": "ops@example.org"}})
    hub._build_services()
    assert hub.engine.satellites is cat and "ops@example.org" in cat.user_agent


def test_runtime_lists_the_cache(hub):
    hub.satellites._fetch = lambda url, timeout: [ISS]
    hub.satellites._now = lambda: START
    hub.satellites.get(25544)
    rt = hub.runtime_payload()["satellites"]
    assert rt["builtin"]["iss"] == 25544 and rt["builtin"]["so50"] == 27607
    rows = rt["cached"]
    assert [(r["number"], r["name"], r["status"]) for r in rows] == \
        [(25544, "ISS (ZARYA)", "fresh")]


async def test_sat_test_answers_for_the_node(hub, monkeypatch):
    hub.engine.satellites = FakeCatalog(ISS)
    monkeypatch.setattr(S.time, "time", lambda: START)
    out = await hub.execute("sat_test", {"text": "iss"})
    assert out["reply"].startswith("ISS for openbot: Tue 19:01 ")
    assert out["bytes"] == len(out["reply"].encode())
    assert hub.client.sent == [] and len(hub.tx) == 0


async def test_sat_test_usage_and_limits(hub):
    assert (await hub.execute("sat_test", {"text": ""}))["reply"] == S.SAT_USAGE
    with pytest.raises(ValueError):
        await hub.execute("sat_test", {"text": "x" * 81})


def test_legacy_configs_get_sat_off(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"limits": {"tx_gap_s": 3}}))           # no command list
    assert next(c for c in load(p)[0]["commands"] if c["id"] == "sat")["enabled"] is False
    p.write_text(json.dumps({"commands": [{"id": "ping", "trigger": "!ping", "reply": "x"}]}))
    assert next(c for c in load(p)[0]["commands"] if c["id"] == "sat")["enabled"] is False


def test_configured_position_beats_radio_and_needs_no_connect():
    c, _ = ctx(self_pos=None)
    c["cfg"] = dict(c["cfg"], node=dict(c["cfg"]["node"], latitude=49.0, longitude=8.4))
    assert BUILTINS["satpass"](c, "iss").startswith("ISS for openbot: Wed 04:00 ")
    c["self_pos"] = (39.9, -105.3)
    assert BUILTINS["satpass"](c, "iss").startswith("ISS for openbot: Wed 04:00 ")


def test_ambiguous_channel_sender_name_falls_back_to_node():
    c, store = ctx(self_pos=(39.9, -105.3))
    store.upsert_node(KEY, name="bob", lat=49.0, lon=8.4, advert=True)
    store.upsert_node("ff" * 32, name="BOB", lat=-33.9, lon=151.2, advert=True)
    assert BUILTINS["satpass"](c, "iss").startswith("ISS for openbot: ")


def test_long_node_name_never_cuts_the_time():
    c, _ = ctx(self_pos=(39.9, -105.3), gateway="KC1ABC Estes Park Gateway", part_bytes=44)
    assert BUILTINS["satpass"](c, "so-50") .startswith("SO-50: ")
    c["part_bytes"] = 30
    out = BUILTINS["satpass"](c, "25544")
    assert out.startswith("25544: ") and out.endswith("°")
