"""Validation of weather.alerts, weather.contact and announcement channels."""

import pytest

from openhop_openbot.config import defaults, deep_merge, validate


def check(weather=None, **extra):
    cfg = deep_merge(defaults(), {"weather": weather or {}, **extra})
    out, problems = validate(cfg)
    return out["weather"], problems


def alerts(**kw):
    w, problems = check({"alerts": kw})
    return w["alerts"], problems


def test_defaults_are_clean():
    a, problems = alerts()
    assert a == {"enabled": False, "channel": "", "region": "", "zones": [],
                 "severities": ["Extreme", "Severe"], "max_per_hour": 4,
                 "include_own_position": True, "events": []}
    assert not [p for p in problems if "weather" in p]


def test_missing_block_is_filled():
    out, _ = validate({"weather": {"alerts": None}})
    assert out["weather"]["alerts"]["max_per_hour"] == 4


@pytest.mark.parametrize("bad", ["0", "12", "Public", "public", "#Public"])
def test_channel_rejects_digits_and_protected(bad):
    a, problems = alerts(channel=bad)
    assert a["channel"] == "" and any("weather.alerts.channel" in p for p in problems)


def test_channel_accepts_a_name():
    a, problems = alerts(channel="#alerts")
    assert a["channel"] == "#alerts" and not [p for p in problems if "alerts.channel" in p]


@pytest.mark.parametrize("bad", ["*", "co-den", 5])
def test_region_rejected(bad):
    a, problems = alerts(region=bad)
    assert a["region"] == "" and any("region" in p for p in problems)


def test_region_accepted():
    assert alerts(region="#co-den")[0]["region"] == "#co-den"


def test_zones_normalised():
    a, _ = alerts(zones=[
        {"code": "coc113", "name": "  Denver   <b>County</b>, CO  "},
        {"code": "COC113", "name": "again"},                     # duplicate
        "COZ104",                                                # bare string
        {"code": "COZ105", "name": ""},
        {"code": "COZ106", "name": "!!!"},
        {"code": "BAD1"}, {"code": "TXX123"}, 7,
    ])
    assert a["zones"] == [
        {"code": "COC113", "name": "Denver b County /b , CO"},   # removed -> a space
        {"code": "COZ104", "name": "COZ104"},
        {"code": "COZ105", "name": "COZ105"},
        {"code": "COZ106", "name": "COZ106"},
    ]


def test_zone_name_nfkc_and_cut():
    a, _ = alerts(zones=[{"code": "COC001", "name": "ＡＢ " + "x" * 100},
                         {"code": "COC002", "name": "a\nb\tc_d"}])
    assert a["zones"][0]["name"].startswith("AB x") and len(a["zones"][0]["name"]) == 60
    assert a["zones"][1]["name"] == "a b c d"     # line breaks, tabs and _ become spaces


def test_zone_name_accents_fold_to_letters():
    a, _ = alerts(zones=[{"code": "NMC013", "name": "Doña Ana, NM"},
                         {"code": "PRC011", "name": "Añasco, PR"}])
    assert [z["name"] for z in a["zones"]] == ["Dona Ana, NM", "Anasco, PR"]


def test_zone_name_keeps_allowed_punctuation():
    name = "St. Mary's (N/E); A&B: x-y, z"
    assert alerts(zones=[{"code": "COC001", "name": name}])[0]["zones"][0]["name"] == name


def test_zones_capped_at_30():
    zs = [{"code": "TXC%03d" % i, "name": "z"} for i in range(40)]
    a, problems = alerts(zones=zs)
    assert len(a["zones"]) == 30 and any("at most 30" in p for p in problems)


def test_zones_not_a_list():
    a, problems = alerts(zones="COC113")
    assert a["zones"] == [] and problems


def test_severities():
    assert alerts(severities=["Minor", "Extreme"])[0]["severities"] == ["Extreme", "Minor"]
    for bad in ([], ["Bogus"], ["Extreme", "Bogus"], "Extreme"):
        assert alerts(severities=bad)[0]["severities"] == ["Extreme", "Severe"]


@pytest.mark.parametrize("v,want", [(1, 1), (12, 12), (0, 4), (13, 4), ("x", 4), (2.5, 4),
                                    (True, 4), (None, 4)])
def test_max_per_hour(v, want):
    assert alerts(max_per_hour=v)[0]["max_per_hour"] == want


def test_include_own_position():
    assert alerts(include_own_position=False)[0]["include_own_position"] is False
    a, problems = alerts(include_own_position="no")
    assert a["include_own_position"] is True and problems


def test_enabled_must_be_bool():
    assert alerts(enabled=True)[0]["enabled"] is True
    assert alerts(enabled="yes")[0]["enabled"] is False


@pytest.mark.parametrize("bad", ["a\nb", "a\rb", "a\x00b", "a\x1bb", "x" * 101])
def test_contact_rejected(bad):
    w, problems = check({"contact": bad})
    assert w["contact"] == "" and any("weather.contact" in p for p in problems)


def test_contact_accepted():
    w, problems = check({"contact": "me@example.org", "alerts": {}})
    assert w["contact"] == "me@example.org" and not [p for p in problems if "contact" in p]
    assert check({"contact": "x" * 100})[0]["contact"] == "x" * 100


def ann(channel):
    cfg = deep_merge(defaults(), {"announcements": [
        {"id": "a1", "schedule": "0 8 * * *", "channel": channel, "text": "hi"}]})
    out, problems = validate(cfg)
    return out["announcements"], problems


@pytest.mark.parametrize("bad", ["0", "3", "Public", "public", "#public"])
def test_announcement_channel_rejected_but_kept_disabled(bad):
    anns, problems = ann(bad)
    assert len(anns) == 1 and anns[0]["enabled"] is False
    assert any("announcement a1" in p for p in problems)


def test_announcement_ordinary_channel_untouched():
    anns, problems = ann("#bot")
    assert anns[0].get("enabled", True) is True
    assert not [p for p in problems if "announcement" in p]


def test_events_allowlist():
    a, problems = alerts(events=["freeze  warning", "Air Quality Alert", "Freeze Warning"])
    assert a["events"] == ["Air Quality Alert", "Freeze Warning"] and problems == []
    assert alerts()[0]["events"] == []                  # default: the severities decide


@pytest.mark.parametrize("bad,want", [
    (["Freeze Warning", "Zombie Warning"], ["Freeze Warning"]),
    (["Freeze Warning", 7, None], ["Freeze Warning"]),
    (["Freez Warning"], []),
    ("Freeze Warning", []),
    ({"Freeze Warning": True}, []),
])
def test_events_allowlist_rejects_what_is_not_an_nws_event(bad, want):
    a, problems = alerts(events=bad)
    assert a["events"] == want and problems
    if isinstance(bad, list) and not want:
        assert "severities decide" in problems[-1]


def test_ui_event_list_matches_the_nws_list():
    import re
    from pathlib import Path

    from openhop_openbot.services.nws_events import EVENTS

    js = (Path(__file__).parent.parent / "ui" / "js" / "tabs" / "weather.js").read_text()
    body = re.search(r"const NWS_EVENTS = \[(.*?)\];", js, re.S).group(1)
    assert re.findall(r"'([^']*)'", body) == sorted(EVENTS)


# The page reads z.code and z.name, but the bot also accepts a bare "COC013"
# (docs/CONTRACT.md). A hand-edited list of strings showed blank rows and blocked
# every save with '"" is not a zone code', so the page turns them into objects
# when it loads the config, as config.validate does.
UI_ZONES_HARNESS = r"""
const isObj = (o) => o && typeof o === 'object' && !Array.isArray(o);
%s
console.log(JSON.stringify([
  alertZones(['COC013', ' coz192 ', {code: 'coc491', name: 'Broomfield, CO'}, 7]),
  alertZones('COC013'), alertZones(undefined)]));
"""


def core_js() -> str:
    from pathlib import Path
    return (Path(__file__).parent.parent / "ui" / "js" / "core.js").read_text(encoding="utf-8")


def test_ui_loads_zone_strings_as_objects():
    from pathlib import Path
    src = core_js()
    merge = src[src.index("function mergeSaved("):]
    assert "alertZones(" in merge[:merge.index("\n}\n")]
    # Every way a saved config reaches the form goes through mergeSaved: a load,
    # a backup restore and "Apply to the form".
    ui = Path(__file__).parent.parent / "ui" / "js"
    for f in [ui / "core.js", *sorted((ui / "tabs").glob("*.js"))]:
        assert "deepMerge(DEFAULTS, withCommands(" not in f.read_text(encoding="utf-8").replace(
            merge[:merge.index("\n}\n")], ""), f.name
    fetch = src[src.index("async function fetchConfig("):]
    assert "mergeSaved(" in fetch[:fetch.index("\n}\n")]
    assert (ui / "tabs" / "advanced.js").read_text(encoding="utf-8").count("mergeSaved(c)") == 2


def test_zone_code_links_point_to_live_pages():
    """alerts.weather.gov is gone; the page and docs link to weather.gov's lists."""
    from pathlib import Path
    root = Path(__file__).parent.parent
    for f in (root / "ui" / "js" / "tabs" / "weather.js", root / "docs" / "WEATHER_ALERTS.md"):
        text = f.read_text(encoding="utf-8")
        assert "alerts.weather.gov" not in text, f.name
        assert "https://www.weather.gov/pimar/FIPSCodes" in text, f.name
        assert "https://www.weather.gov/pimar/PubZone" in text, f.name


@pytest.mark.skipif(__import__("shutil").which("node") is None, reason="node is not installed")
def test_ui_zone_strings_become_objects(tmp_path):
    import json
    import subprocess

    src = core_js()
    start = src.index("function alertZones(")
    script = tmp_path / "zones.js"
    script.write_text(UI_ZONES_HARNESS % src[start:src.index("\n}\n", start) + 3], encoding="utf-8")
    res = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout) == [
        [{"code": "COC013", "name": "COC013"}, {"code": "COZ192", "name": "COZ192"},
         {"code": "COC491", "name": "Broomfield, CO"}, 7],
        "COC013", None]
