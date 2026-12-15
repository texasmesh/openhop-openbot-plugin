"""services/satellites.py: pass math, aliases, reply format and the CelesTrak catalog.

Reference passes were computed with Skyfield (find_events, and DE421 for the
sun and Earth's shadow) from the same element set; nothing here touches the
network.
"""

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from openhop_openbot.services import satellites as S

FIX = Path(__file__).parent / "fixtures"
ISS = json.loads((FIX / "iss_2026-12-15.json").read_text())
GOES = json.loads((FIX / "goes18_2026-12-15.json").read_text())
START = datetime(2026, 12, 15, 18, 0, tzinfo=timezone.utc).timestamp()


def utc(s):
    """'15 19:03:50' (day of December 2026) -> epoch seconds."""
    day, hms = s.split()
    h, m, sec = map(int, hms.split(":"))
    return datetime(2026, 12, int(day), h, m, sec, tzinfo=timezone.utc).timestamp()


# rise, culmination, set (UTC), max elevation, rise az, set az, visible; 32.9,-97.3
REF_FW = [
    ("15 19:03:50", "15 19:09:13", "15 19:14:33", 57.37, 309.9, 143.4, False),
    ("16 10:06:48", "16 10:12:04", "16 10:17:21", 35.41, 207.6, 54.7, False),
    ("16 11:43:55", "16 11:48:53", "16 11:53:53", 18.87, 258.9, 32.6, True),
    ("16 18:15:34", "16 18:20:58", "16 18:26:20", 68.11, 316.2, 130.0, False),
    ("17 09:19:01", "17 09:23:55", "17 09:28:49", 18.51, 193.0, 62.9, False),
    ("17 10:55:14", "17 11:00:29", "17 11:05:45", 30.83, 245.9, 37.3, True),
    ("17 17:27:21", "17 17:32:39", "17 17:37:54", 34.73, 321.6, 116.9, False),
]


def az_close(a, b, tol=0.5):
    return abs((a - b + 180) % 360 - 180) <= tol


# ------------------------------------------------------------------ math ----

def test_passes_match_skyfield():
    got = S.predict_passes(S.satrec(ISS), 32.9, -97.3, 0, START, 48, 10)
    assert len(got) == len(REF_FW)
    for p, (rise, culm, st, el, raz, saz, vis) in zip(got, REF_FW):
        assert abs(p.rise - utc(rise)) <= 5
        assert abs(p.culm - utc(culm)) <= 5
        assert abs(p.set - utc(st)) <= 5
        assert abs(p.max_el - el) <= 0.5
        assert az_close(p.rise_az, raz) and az_close(p.set_az, saz)
        assert p.visible is vis
        assert p.in_progress is False


def test_min_elevation_zero_keeps_low_passes():
    got = S.predict_passes(S.satrec(ISS), 32.9, -97.3, 0, START, 48, 0, limit=20)
    assert len(got) == 15                     # every pass Skyfield finds in the window
    assert min(p.max_el for p in got) < 2


def test_limit():
    assert len(S.predict_passes(S.satrec(ISS), 32.9, -97.3, 0, START, 48, 0, limit=3)) == 3


def test_visibility_karlsruhe():
    got = S.predict_passes(S.satrec(ISS), 49.0, 8.4, 0, START, 48, 10)
    by_rise = {datetime.fromtimestamp(p.rise, timezone.utc).strftime("%d %H:%M"): p.visible
               for p in got}
    assert by_rise["16 04:00"] is True
    assert by_rise["16 05:36"] is True
    assert by_rise["16 07:13"] is False


def test_pass_in_progress():
    t = utc("15 19:06:00")
    p = S.predict_passes(S.satrec(ISS), 32.9, -97.3, 0, t, 48, 10)[0]
    assert p.in_progress is True and p.rise == t
    assert abs(p.set - utc("15 19:14:33")) <= 5


def test_geo():
    assert S.is_geo(GOES) is True and S.is_geo(ISS) is False
    az, el = S.geo_look(S.satrec(GOES), 32.9, -97.3, 0, START)
    assert 30 < el < 60 and 150 < az < 250


def test_bad_elements():
    with pytest.raises(S.OrbitError):
        S.satrec({})


def test_decayed_orbit_raises():
    dead = dict(ISS, MEAN_MOTION=16.4, BSTAR=0.5, MEAN_MOTION_DOT=0.1)
    with pytest.raises(S.OrbitError):
        S.predict_passes(S.satrec(dead), 32.9, -97.3, 0, START + 120 * 86400, 48, 10)


# --------------------------------------------------------------- aliases ----

def test_resolve():
    assert S.resolve("SO-50", {}) == 27607
    assert S.resolve("so 50", {}) == 27607
    assert S.resolve("ISS", {}) == 25544
    assert S.resolve("25544", {}) == 25544
    assert S.resolve("x", {}) is None
    assert S.resolve("0", {}) is None
    assert S.resolve("12345678901", {}) is None
    assert S.resolve("MyCube", {"mycube": 99999}) == 99999
    assert S.resolve("iss", {"iss": 12345}) == 12345           # the sysop's entry wins


def test_builtins_are_normalised():
    assert all(k == S.norm(k) for k in S.BUILTIN_ALIASES)


# ---------------------------------------------------------------- format ----

def _p(rise, mins, el, raz, saz, vis=False, now=False):
    return S.Pass(rise=rise, set=rise + mins * 60, culm=rise + mins * 30, max_el=el,
                  rise_az=raz, set_az=saz, visible=vis, in_progress=now)


T0 = datetime(2026, 12, 15, 19, 42, tzinfo=timezone.utc).timestamp()   # Tue


def test_format_passes():
    ps = [_p(T0, 6, 67.2, 315, 135, vis=True), _p(T0 + 36000, 4, 24, 202, 67)]
    out = S.format_passes("ISS", "you", ps, "UTC", 99, 10, 48)
    assert out == "ISS for you: Tue 19:42 NW>SE 67° 6m vis | Wed 05:42 SSW>ENE 24° 4m"


def test_format_drops_whole_passes():
    ps = [_p(T0 + i * 6000, 6, 40, 0, 180) for i in range(6)]
    out = S.format_passes("ISS", "Karlsruhe, DE", ps, "UTC", 99, 10, 48)
    assert len(out.encode()) <= 99
    assert out.endswith("6m") and out.count("|") == 2       # 3 whole passes fit, not 4
    assert all(ord(c) < 128 or c == "°" for c in out)


def test_format_first_pass_always_shown_when_room_is_tight():
    out = S.format_passes("ISS", "you", [_p(T0, 6, 40, 0, 180)], "UTC", 20, 10, 48)
    assert out.startswith("ISS for you: ")       # cut to the limit rather than empty


def test_format_in_progress_and_long():
    out = S.format_passes("ISS", "you", [_p(T0, 75, 40, 0, 180, vis=True, now=True)],
                          "UTC", 99, 10, 48)
    assert out == "ISS for you: now-20:57 >S 40° vis"
    out = S.format_passes("X", "you", [_p(T0, 75, 40, 0, 180)], "UTC", 99, 10, 48)
    assert out == "X for you: Tue 19:42 N>S 40° 1h15m"


def test_format_none_and_geo():
    assert S.format_passes("SO-50", "Karlsruhe", [], "UTC", 99, 10, 48) == \
        "SO-50 for Karlsruhe: no passes above 10° in 48h"
    assert S.format_geo("GOES 18", "you", 171.6, 41.2) == \
        "GOES 18 is geostationary; from you: az 172° el 41°"
    assert S.format_geo("GOES 18", "you", 10, -3) == \
        "GOES 18 is geostationary; below the horizon from you"


def test_compass():
    assert [S.compass(a) for a in (0, 11.2, 22.5, 348.75, 359.9)] == \
        ["N", "N", "NNE", "N", "N"]


def test_timezone():
    out = S.format_passes("ISS", "you", [_p(T0, 6, 40, 0, 180)], "America/Chicago", 99, 10, 48)
    assert "Tue 13:42" in out


# --------------------------------------------------------------- catalog ----

class Fetch:
    def __init__(self, *results):
        self.results = list(results)
        self.urls = []

    def __call__(self, url, timeout):
        self.urls.append(url)
        r = self.results.pop(0) if self.results else [ISS]
        if isinstance(r, Exception):
            raise r
        return r


class KV:
    def __init__(self):
        self.d = {}

    def kv_get(self, k):
        return self.d.get(k)

    def kv_set(self, k, v):
        self.d[k] = v


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


EPOCH = datetime(2026, 12, 15, 12, 22, 7, tzinfo=timezone.utc).timestamp()


def cat(*results, store=None, t=EPOCH + 3600):
    f, c = Fetch(*results), Clock(t)
    return S.SatelliteCatalog("ua/1", store=store, fetch=f, now=c), f, c


def test_fetch_url_and_cache():
    c, f, clk = cat()
    e = c.get(25544)
    assert e.name == "ISS (ZARYA)" and e.number == 25544 and abs(e.epoch - EPOCH) < 1
    assert f.urls == ["https://celestrak.org/NORAD/elements/gp.php?CATNR=25544&FORMAT=json"]
    clk.t += 23 * 3600
    c.get(25544)
    assert len(f.urls) == 1
    clk.t += 2 * 3600
    c.get(25544)
    assert len(f.urls) == 2


def test_failed_refresh_serves_cache_and_backs_off():
    c, f, clk = cat([ISS], OSError("down"))
    c.get(25544)
    clk.t += 25 * 3600
    assert c.get(25544).name == "ISS (ZARYA)"
    assert len(f.urls) == 2
    clk.t += 1800
    c.get(25544)
    assert len(f.urls) == 2                       # still backing off
    clk.t += 1801
    c.get(25544)
    assert len(f.urls) == 3
    assert [s["status"] for s in c.snapshot()] == ["fresh"]


def test_unreachable_with_nothing_cached():
    c, _, _ = cat(OSError("down"))
    with pytest.raises(S.SatDataUnavailable):
        c.get(25544)


def test_stale_elements_refused():
    c, f, clk = cat([ISS], OSError("down"))
    c.get(25544)
    clk.t = EPOCH + 15 * 86400
    with pytest.raises(S.SatDataUnavailable):
        c.get(25544)
    assert c.snapshot()[0]["status"] == "stale"


def test_no_such_object_cached():
    c, f, clk = cat([])
    assert c.get(99999) is None
    assert c.get(99999) is None
    assert len(f.urls) == 1
    assert c.snapshot()[0]["status"] == "none"
    clk.t += 86401
    c.get(99999)
    assert len(f.urls) == 2


def test_bad_payload_is_unavailable():
    c, _, _ = cat({"not": "a list"})
    with pytest.raises(S.SatDataUnavailable):
        c.get(25544)


def test_persisted_in_store():
    kv = KV()
    c, f, _ = cat(store=kv)
    c.get(25544)
    c2, f2, _ = cat(store=kv)
    assert c2.get(25544).name == "ISS (ZARYA)"
    assert f2.urls == []


def test_corrupt_store_is_ignored():
    kv = KV()
    kv.d[S.KV_KEY] = "{not json"
    c, f, _ = cat(store=kv)
    assert c.get(25544).name == "ISS (ZARYA)"


def test_cache_is_bounded():
    c, f, clk = cat()
    for n in range(1, S.CACHE_MAX + 2):
        clk.t += 1
        c.get(n)
    nums = [s["number"] for s in c.snapshot()]
    assert len(nums) == S.CACHE_MAX and 1 not in nums


def test_single_flight():
    gate = threading.Event()

    def slow(url, timeout):
        slow.calls += 1
        gate.wait(2)
        return [ISS]
    slow.calls = 0
    c = S.SatelliteCatalog("ua", fetch=slow, now=lambda: EPOCH + 3600)
    out = []
    ts = [threading.Thread(target=lambda: out.append(c.get(25544))) for _ in range(3)]
    for t in ts:
        t.start()
    time.sleep(0.1)
    gate.set()
    for t in ts:
        t.join()
    assert slow.calls == 1 and len(out) == 3


def test_default_fetch_sends_user_agent_and_maps_404(monkeypatch):
    import io
    import urllib.error
    seen = {}

    def urlopen(req, timeout):
        seen["ua"] = req.get_header("User-agent")
        seen["timeout"] = timeout
        if "CATNR=1&" in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, io.BytesIO(b"No GP data"))
        return io.BytesIO(json.dumps([ISS]).encode())

    monkeypatch.setattr(S.urllib.request, "urlopen", urlopen)
    c = S.SatelliteCatalog("openhop-openbot/9", now=lambda: EPOCH + 3600)
    assert c.get(25544).number == 25544
    assert seen == {"ua": "openhop-openbot/9", "timeout": S.TIMEOUT_S}
    assert c.get(1) is None
