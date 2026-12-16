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


@pytest.mark.parametrize("bad", ["*", "tx-dfw", 5])
def test_region_rejected(bad):
    a, problems = alerts(region=bad)
    assert a["region"] == "" and any("region" in p for p in problems)


def test_region_accepted():
    assert alerts(region="#tx-dfw")[0]["region"] == "#tx-dfw"


def test_zones_normalised():
    a, _ = alerts(zones=[
        {"code": "txc113", "name": "  Dallas   <b>County</b>, TX  "},
        {"code": "TXC113", "name": "again"},                     # duplicate
        "TXZ104",                                                # bare string
        {"code": "TXZ105", "name": ""},
        {"code": "TXZ106", "name": "!!!"},
        {"code": "BAD1"}, {"code": "TXX123"}, 7,
    ])
    assert a["zones"] == [
        {"code": "TXC113", "name": "Dallas b County /b , TX"},   # removed -> a space
        {"code": "TXZ104", "name": "TXZ104"},
        {"code": "TXZ105", "name": "TXZ105"},
        {"code": "TXZ106", "name": "TXZ106"},
    ]


def test_zone_name_nfkc_and_cut():
    a, _ = alerts(zones=[{"code": "TXC001", "name": "ＡＢ " + "x" * 100},
                         {"code": "TXC002", "name": "a\nb\tc_d"}])
    assert a["zones"][0]["name"].startswith("AB x") and len(a["zones"][0]["name"]) == 60
    assert a["zones"][1]["name"] == "a b c d"     # line breaks, tabs and _ become spaces


def test_zone_name_accents_fold_to_letters():
    a, _ = alerts(zones=[{"code": "NMC013", "name": "Doña Ana, NM"},
                         {"code": "PRC011", "name": "Añasco, PR"}])
    assert [z["name"] for z in a["zones"]] == ["Dona Ana, NM", "Anasco, PR"]


def test_zone_name_keeps_allowed_punctuation():
    name = "St. Mary's (N/E); A&B: x-y, z"
    assert alerts(zones=[{"code": "TXC001", "name": name}])[0]["zones"][0]["name"] == name


def test_zones_capped_at_30():
    zs = [{"code": "TXC%03d" % i, "name": "z"} for i in range(40)]
    a, problems = alerts(zones=zs)
    assert len(a["zones"]) == 30 and any("at most 30" in p for p in problems)


def test_zones_not_a_list():
    a, problems = alerts(zones="TXC113")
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
