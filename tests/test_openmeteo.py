"""services/openmeteo.py: request shape, parsing, caching and failures.

HTTP is faked at the ``fetch`` seam (and, for the default fetcher, at
``urllib.request.urlopen``); nothing touches the network.
"""

import io
import json
import types
from urllib.parse import parse_qs, urlsplit

import pytest

from openhop_openbot.services import openmeteo
from openhop_openbot.services.openmeteo import (
    API,
    CACHE_MAX,
    DEFAULT_USER_AGENT,
    TIMEOUT_S,
    OpenMeteo,
    pick_units,
    truncate_bytes,
)

DAILY = {"time": ["2026-12-11", "2026-12-12", "2026-12-13"],          # Fri, Sat, Sun
         "weather_code": [0, 63, 71],
         "temperature_2m_max": [10.4, 7.5, 1.0], "temperature_2m_min": [2.6, 3.0, -4.5],
         "precipitation_probability_max": [0, 70, 35.4]}
RESPONSE = {"current": {"temperature_2m": 8.6, "weather_code": 2, "wind_speed_10m": 14.4},
            "daily": DAILY}


class Fetch:
    def __init__(self, *responses):
        self.responses = list(responses) or [RESPONSE]
        self.calls = []

    def __call__(self, url, timeout):
        self.calls.append((url, timeout))
        r = self.responses[min(len(self.calls), len(self.responses)) - 1]
        if isinstance(r, BaseException):
            raise r
        return r


def query(url):
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


# ---------------------------------------------------------------- request --

def test_metric_request_asks_for_celsius_kmh_and_three_local_days():
    f = Fetch()
    OpenMeteo(fetch=f).forecast(49.00937, 8.40444, "metric")
    (url, timeout), = f.calls
    assert url.startswith(API + "?") and timeout == TIMEOUT_S
    q = query(url)
    assert q["latitude"] == "49.009" and q["longitude"] == "8.404"
    assert q["temperature_unit"] == "celsius" and q["wind_speed_unit"] == "kmh"
    assert q["timezone"] == "auto" and q["forecast_days"] == "3"
    assert q["current"] == "temperature_2m,weather_code,wind_speed_10m"
    assert set(q["daily"].split(",")) == {"weather_code", "temperature_2m_max",
                                          "temperature_2m_min", "precipitation_probability_max"}


def test_imperial_request_asks_for_fahrenheit_and_mph():
    f = Fetch()
    OpenMeteo(fetch=f).forecast(-33.86, 151.21, "imperial")
    q = query(f.calls[0][0])
    assert q["temperature_unit"] == "fahrenheit" and q["wind_speed_unit"] == "mph"
    assert q["latitude"] == "-33.860"


# ---------------------------------------------------------------- parsing --

def test_full_forecast_text_metric():
    out = OpenMeteo(fetch=Fetch()).forecast_text(49.0, 8.4, units="metric")
    assert out == ("9C Partly cloudy, wind 14km/h | Today 10/3C Clear | Sat 8/3C Rain 70%"
                   " | Sun 1/-4C Lt snow 35%")


def test_zero_precipitation_and_unknown_codes_are_left_out():
    data = {"current": {"temperature_2m": 20, "weather_code": 12345},
            "daily": {"time": ["2026-12-11"], "weather_code": [777],
                      "temperature_2m_max": [25], "temperature_2m_min": [15],
                      "precipitation_probability_max": [0]}}
    out = OpenMeteo(fetch=Fetch(data)).forecast_text(0, 0)
    assert out == "20C | Today 25/15C"


def test_missing_wind_and_missing_temperatures():
    data = {"current": {"temperature_2m": 5.5, "weather_code": 45},
            "daily": {"time": ["2026-12-11", "2026-12-12"],
                      "temperature_2m_max": [None, 3], "temperature_2m_min": [1, None],
                      "weather_code": [3, 3]}}
    out = OpenMeteo(fetch=Fetch(data)).forecast_text(0, 0)
    assert out == "6C Fog | Today Cloudy | Sat Cloudy"


def test_only_daily_or_only_current():
    only_daily = {"daily": DAILY}
    assert OpenMeteo(fetch=Fetch(only_daily)).forecast_text(0, 0).startswith("Today 10/3C")
    only_current = {"current": RESPONSE["current"]}
    assert OpenMeteo(fetch=Fetch(only_current)).forecast_text(0, 0) == \
        "9C Partly cloudy, wind 14km/h"


def test_more_than_three_days_are_cut_to_three():
    daily = {k: v + v[:1] for k, v in DAILY.items()}
    daily["time"][-1] = "2026-12-14"
    out = OpenMeteo(fetch=Fetch({"daily": daily})).forecast_text(0, 0, limit_bytes=500)
    assert out.count("|") == 2 and "Mon" not in out


def test_a_bad_date_is_shown_as_a_question_mark():
    daily = dict(DAILY, time=["2026-12-11", "not-a-date", None])
    out = OpenMeteo(fetch=Fetch({"daily": daily})).forecast_text(0, 0, limit_bytes=500)
    assert out.split(" | ")[1].startswith("? ") and out.split(" | ")[2].startswith("? ")


def test_strings_where_numbers_belong_are_ignored():
    data = {"current": {"temperature_2m": "8.6", "wind_speed_10m": "3"},
            "daily": {"time": ["2026-12-11"], "temperature_2m_max": ["1"],
                      "temperature_2m_min": [0], "weather_code": [0]}}
    assert OpenMeteo(fetch=Fetch(data)).forecast_text(0, 0) == "Today Clear"


@pytest.mark.parametrize("data", [{}, {"current": {}, "daily": {}},
                                  {"current": None, "daily": {"time": []}}])
def test_nothing_usable_is_no_forecast(data):
    assert OpenMeteo(fetch=Fetch(data)).forecast_text(0, 0) == "no forecast available"


# ------------------------------------------------------------------- size --

def test_whole_parts_are_dropped_to_fit():
    om = OpenMeteo(fetch=Fetch())
    full = om.forecast_text(0, 0, limit_bytes=500)
    first_two = " | ".join(full.split(" | ")[:2])
    assert om.forecast_text(0, 0, limit_bytes=len(first_two.encode())) == first_two
    assert om.forecast_text(0, 0, limit_bytes=len(first_two.encode()) + 2) == first_two


def test_a_first_part_longer_than_the_limit_is_cut_at_a_character():
    out = OpenMeteo(fetch=Fetch()).forecast_text(0, 0, limit_bytes=5)
    assert out == "9C Pa"
    assert OpenMeteo(fetch=Fetch()).forecast_text(0, 0, limit_bytes=0) == ""


def test_truncate_bytes_never_splits_a_character():
    assert truncate_bytes("héllo", 2) == "h"            # é is two bytes
    assert truncate_bytes("héllo", 3) == "hé"
    assert truncate_bytes("abc", 10) == "abc"
    assert truncate_bytes("abc", -1) == ""
    assert truncate_bytes("🌧️ rain", 4) == "🌧"


def test_the_apology_also_fits():
    om = OpenMeteo(fetch=Fetch(OSError("down")))
    assert om.forecast_text(0, 0, limit_bytes=7) == "weather"
    assert OpenMeteo(fetch=Fetch({})).forecast_text(0, 0, limit_bytes=2) == "no"


# --------------------------------------------------------------- failures --

@pytest.mark.parametrize("exc", [OSError("unreachable"), TimeoutError(),
                                 json.JSONDecodeError("x", "doc", 0), RuntimeError("boom")])
def test_fetch_failures_are_an_apology(exc, caplog):
    assert OpenMeteo(fetch=Fetch(exc)).forecast_text(0, 0) == "weather unavailable, try later"
    assert "open-meteo failed" in caplog.text


@pytest.mark.parametrize("data", [None, [], [1, 2], "text", 42])
def test_a_response_that_is_not_an_object_is_an_apology(data):
    assert OpenMeteo(fetch=Fetch(data)).forecast_text(0, 0) == "weather unavailable, try later"


def test_an_api_error_raises_its_reason():
    om = OpenMeteo(fetch=Fetch({"error": True, "reason": "Latitude must be in range"}))
    with pytest.raises(ValueError, match="Latitude must be in range"):
        om.forecast(99, 0)
    with pytest.raises(ValueError, match="bad response"):
        OpenMeteo(fetch=Fetch({"error": True})).forecast(0, 0)


def test_errors_are_not_cached():
    f = Fetch(OSError("down"), {"error": True, "reason": "x"}, RESPONSE)
    om = OpenMeteo(fetch=f)
    assert om.forecast_text(0, 0) == "weather unavailable, try later"
    assert om.forecast_text(0, 0) == "weather unavailable, try later"
    assert om.forecast_text(0, 0).startswith("9C")
    assert len(f.calls) == 3


def test_daily_arrays_shorter_than_the_days_never_raise():
    data = {"daily": {"time": ["2026-12-11", "2026-12-12"], "temperature_2m_max": [10],
                      "temperature_2m_min": [2], "weather_code": [0]}}
    out = OpenMeteo(fetch=Fetch(data)).forecast_text(0, 0)
    assert out.startswith("Today 10/2C Clear")


@pytest.mark.parametrize("data", [{"current": "n/a", "daily": DAILY},
                                  {"current": RESPONSE["current"], "daily": ["x"]}])
def test_sections_of_the_wrong_type_never_raise(data):
    assert isinstance(OpenMeteo(fetch=Fetch(data)).forecast_text(0, 0), str)


# ------------------------------------------------------------------ cache --

class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def time(self):
        return self.t


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(openmeteo, "time", types.SimpleNamespace(time=c.time))
    return c


def test_cache_holds_for_ten_minutes_per_place_and_units(clock):
    f = Fetch()
    om = OpenMeteo(fetch=f)
    om.forecast(1.0001, 2.0001)
    om.forecast(1.0004, 2.0004)                        # same 3-decimal place
    assert len(f.calls) == 1
    om.forecast(1.0, 2.0, "imperial")                  # other units
    om.forecast(1.1, 2.0)                              # other place
    assert len(f.calls) == 3
    clock.t += openmeteo.CACHE_S - 1
    om.forecast(1.0, 2.0)
    assert len(f.calls) == 3
    clock.t += 1
    om.forecast(1.0, 2.0)
    assert len(f.calls) == 4


def test_cache_can_be_turned_off(clock):
    f = Fetch()
    om = OpenMeteo(fetch=f, cache_s=0)
    om.forecast(1, 2)
    om.forecast(1, 2)
    assert len(f.calls) == 2


def test_cache_is_bounded_and_drops_the_oldest(clock):
    f = Fetch()
    om = OpenMeteo(fetch=f)
    for i in range(CACHE_MAX + 1):
        clock.t += 1
        om.forecast(i / 100, 0)
    assert len(om._cache) == CACHE_MAX
    n = len(f.calls)
    om.forecast(CACHE_MAX / 100, 0)                    # newest: cached
    assert len(f.calls) == n
    om.forecast(0, 0)                                  # oldest: evicted
    assert len(f.calls) == n + 1


# --------------------------------------------------------- default fetch ---

class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def test_default_fetch_sends_the_user_agent_and_parses_json(monkeypatch):
    seen = {}

    def urlopen(req, timeout):
        seen.update(url=req.full_url, timeout=timeout, ua=req.get_header("User-agent"),
                    accept=req.get_header("Accept"))
        return FakeResponse(json.dumps(RESPONSE).encode())

    monkeypatch.setattr(openmeteo.urllib.request, "urlopen", urlopen)
    om = OpenMeteo(user_agent="  mybot/1 (ops@example.org) ")
    assert om.forecast_text(49.0, 8.4).startswith("9C Partly cloudy")
    assert seen["ua"] == "mybot/1 (ops@example.org)" and seen["accept"] == "application/json"
    assert seen["timeout"] == TIMEOUT_S and seen["url"].startswith(API)


def test_default_user_agent_when_none_is_given(monkeypatch):
    agents = []

    def urlopen(req, timeout):
        agents.append(req.get_header("User-agent"))
        return FakeResponse(b"{}")

    monkeypatch.setattr(openmeteo.urllib.request, "urlopen", urlopen)
    OpenMeteo(user_agent="   ").forecast_text(0, 0)
    assert agents == [DEFAULT_USER_AGENT]


def test_default_fetch_garbage_body_is_an_apology(monkeypatch):
    monkeypatch.setattr(openmeteo.urllib.request, "urlopen",
                        lambda req, timeout: FakeResponse(b"<html>502</html>"))
    assert OpenMeteo().forecast_text(0, 0) == "weather unavailable, try later"


# ------------------------------------------------------------------ units --

@pytest.mark.parametrize("setting, country, fallback, want", [
    ("auto", "US", "metric", "imperial"),
    ("auto", "pr", "metric", "imperial"),
    ("auto", "gb", "imperial", "metric"),
    ("", None, "imperial", "imperial"),
    (None, None, "kelvin", "metric"),
    ("IMPERIAL", "de", "metric", "imperial"),
    ("Metric", "us", "imperial", "metric"),
    ("nonsense", "us", "metric", "imperial"),           # unknown setting acts as auto
])
def test_pick_units(setting, country, fallback, want):
    assert pick_units(setting, country, fallback) == want


@pytest.mark.parametrize("bad", [True, float("nan"), float("inf"), [1], {"x": 1}, "8"])
def test_odd_values_are_left_out_not_raised(bad):
    data = {"current": {"temperature_2m": bad, "weather_code": [2], "wind_speed_10m": bad},
            "daily": {"time": ["2026-12-11"], "temperature_2m_max": [bad],
                      "temperature_2m_min": [1], "weather_code": [[0]],
                      "precipitation_probability_max": [bad]}}
    assert OpenMeteo(fetch=Fetch(data)).forecast_text(0, 0) == "Today"


def test_an_integer_too_large_for_a_float_is_left_out():
    huge = 10 ** 400
    data = {"current": {"temperature_2m": huge, "weather_code": 0},
            "daily": {"time": ["2026-12-11"], "temperature_2m_max": [huge],
                      "temperature_2m_min": [1], "weather_code": [0]}}
    assert OpenMeteo(fetch=Fetch(data)).forecast_text(0, 0) == "Today Clear"
