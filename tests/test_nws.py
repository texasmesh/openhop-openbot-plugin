"""services/nws.py: parsing, filtering, the URL boundary and the default fetcher.

HTTP is faked at the ``fetch`` seam (and, for the default fetcher, at
``nws._build_opener``); nothing touches the network.
"""

import io
import json
import math
import urllib.error
from email.message import Message

import pytest

from openhop_openbot.services import nws
from openhop_openbot.services.nws import (
    BASE,
    NWS,
    Alert,
    NWSError,
    Zone,
    cell,
    clean,
    in_us,
)

DATE = "Tue, 15 Dec 2026 20:02:00 GMT"
DATE_TS = 1797364920.0
ID = "urn:oid:2.49.0.1.840.0.0b1ccb2bb7b8d6a4e5a1b6d1d7d4f7a8c0a3e2b1.001.1"
REF = "urn:oid:2.49.0.1.840.0.aa11.001.1"


def feature(**over):
    props = {
        "id": ID,
        "event": "Flood Warning",
        "severity": "Severe",
        "messageType": "Update",
        "sent": "2026-12-15T14:02:00-06:00",
        "expires": "2026-12-15T22:00:00-06:00",
        "ends": None,
        "geocode": {"UGC": ["COC491", "COZ173"], "SAME": ["048491"]},
        "references": [{"identifier": REF, "sender": "w-nws.webmaster@noaa.gov",
                        "sent": "2026-12-15T10:00:00-06:00"}],
        "headline": "ignored @everyone",
    }
    props.update(over)
    return {"id": "https://api.weather.gov/alerts/" + str(props["id"]), "type": "Feature",
            "properties": props}


class FakeFetch:
    def __init__(self, routes=None, default=None):
        self.routes = routes or {}
        self.default = default
        self.calls = []

    def __call__(self, url, deadline_s, max_bytes):
        self.calls.append((url, deadline_s, max_bytes))
        assert url.startswith(BASE + "/")
        path = url[len(BASE):]
        if path in self.routes:
            return self.routes[path]
        if self.default is not None:
            return self.default
        return 404, {}, b"{}"


def ok(obj, headers=None):
    return 200, dict(headers or {}), json.dumps(obj).encode()


def run_active(features, headers=None):
    f = FakeFetch(default=ok({"type": "FeatureCollection", "features": features},
                             headers if headers is not None else {"date": DATE}))
    return NWS(fetch=f).active(["COC491", "COZ173"]), f


# --- active -----------------------------------------------------------------

def test_active_parses_a_realistic_feature():
    got, f = run_active([feature()])
    assert got.dropped == 0
    assert got.server_time == DATE_TS
    (a,) = got.alerts
    assert a == Alert(id=ID, event="Flood Warning", severity="Severe", message_type="Update",
                      sent=1797364920.0, expires=1797393600.0, ugc=("COC491", "COZ173"),
                      references=((REF, 1797350400.0),))
    url, deadline, cap = f.calls[0]
    assert url == BASE + "/alerts/active?status=actual&message_type=alert,update" \
                         "&zone=COC491,COZ173"
    assert (deadline, cap) == (15.0, 2 * 1024 * 1024)


def test_active_empty_or_invalid_zones_make_no_request():
    f = FakeFetch()
    for zones in ([], ["coc491", "COC491\n", "http://x", 5]):
        got = NWS(fetch=f).active(zones)
        assert got.alerts == () and got.dropped == 0 and math.isfinite(got.server_time)
    assert f.calls == []


@pytest.mark.parametrize("over", [
    {"id": "urn:oid:2.49.0.ZZ"},
    {"id": ID + "\n"},
    {"id": None},
    {"event": "Zombie Apocalypse Warning"},
    {"event": ["Flood Warning"]},
    {"severity": "Unknown"},
    {"messageType": "Ack"},
    {"sent": "yesterday"},
    {"sent": None},
    {"expires": "2026-12-15T22:00:00"},              # no offset
    {"expires": None},
    {"ends": "soon"},
    {"geocode": {"UGC": ["coc491", "TXX001", "<b>"]}},
    {"geocode": {"UGC": "COC491"}},
    {"geocode": None},
])
def test_active_each_rejection_is_counted(over):
    got, _ = run_active([feature(), feature(**over)])
    assert len(got.alerts) == 1
    assert got.dropped == 1


def test_active_drops_non_dict_features_and_counts_over_the_cap():
    got, _ = run_active(["x", None, {"properties": 3}] + [feature()] * 501)
    assert len(got.alerts) == 497
    assert got.dropped == 3 + 4


def test_active_keeps_only_matching_ugc_codes():
    got, _ = run_active([feature(geocode={"UGC": ["COC491", "bad", "COC491", "OKZ001"]})])
    assert got.alerts[0].ugc == ("COC491", "OKZ001")


def test_references_are_filtered_and_capped():
    refs = [{"identifier": "urn:oid:2.49.0.%x" % i, "sent": "2026-12-15T10:00:00Z"}
            for i in range(80)]
    refs[0:0] = [{"identifier": "javascript:1", "sent": "2026-12-15T10:00:00Z"},
                 {"identifier": REF, "sent": "garbage"},
                 "not a dict"]
    got, _ = run_active([feature(references=refs)])
    r = got.alerts[0].references
    assert len(r) == 50
    assert r[0] == ("urn:oid:2.49.0.0", 1797328800.0)
    assert all(nws.ID_RE.fullmatch(i) for i, _ in r)
    got, _ = run_active([feature(references="nope")])
    assert got.alerts[0].references == () and got.dropped == 0


def test_ends_wins_over_expires():
    got, _ = run_active([feature(ends="2026-12-16T04:00:00-06:00")])
    assert got.alerts[0].expires == 1797415200.0
    got, _ = run_active([feature(ends=None)])
    assert got.alerts[0].expires == 1797393600.0


def test_server_time_from_date_header_else_local(monkeypatch):
    monkeypatch.setattr(nws.time, "time", lambda: 1234.0)
    assert run_active([], {"date": DATE})[0].server_time == DATE_TS
    assert run_active([], {})[0].server_time == 1234.0
    assert run_active([], {"date": "not a date"})[0].server_time == 1234.0


@pytest.mark.parametrize("resp", [
    (500, {}, b"internal secret body"),
    (404, {}, b""),
    (200, {}, b"not json"),
    (200, {}, b"[" * 100000),
    (200, {}, b'{"features": {}}'),
    (200, {}, b"[]"),
])
def test_active_bad_responses_raise_without_the_body(resp):
    with pytest.raises(NWSError) as ei:
        NWS(fetch=FakeFetch(default=resp)).active(["COC491"])
    assert "secret" not in str(ei.value)


def test_fetch_exceptions_are_wrapped():
    def boom(url, d, m):
        raise RuntimeError("leaky detail 39.7,-105.0")
    with pytest.raises(NWSError) as ei:
        NWS(fetch=boom).active(["COC491"])
    assert "39.7" not in str(ei.value) and "leaky" not in str(ei.value)


# --- clean, in_us, cell -----------------------------------------------------

def test_clean_strips_markup_controls_and_normalises():
    assert clean("@everyone #chan !cmd [x]", 100) == "everyone chan cmd x"
    assert clean("Den‮ver⁦ ​Co", 100) == "Den ver Co"
    assert clean("line1\nline2\r\tend", 100) == "line1 line2 end"
    assert "!" not in clean("Hi！", 100) and clean("ＡＢ", 100) == "AB"
    assert clean("Doña Ana", 100) == "Dona Ana"
    assert clean("Añasco", 100) == "Anasco"
    assert clean("Doña", 100) == "Dona"                # already decomposed
    assert clean("Broomfield, CO (O'Brien) & Co.; 1/2: a-b", 100) == \
        "Broomfield, CO (O'Brien) & Co.; 1/2: a-b"
    assert clean("abcdef  ", 3) == "abc"
    assert clean("ab   cd", 3) == "ab"
    assert clean(None, 10) == "" and clean(5, 10) == "" and clean("x", 0) == ""


@pytest.mark.parametrize("lat,lon,want", [
    (39.7, -105.0, True),           # Denver
    (37.5, -105.7, True),            # Colorado
    (61.2, -149.9, True),           # Anchorage
    (21.3, -157.8, True),           # Honolulu
    (18.4, -66.1, True),            # San Juan
    (13.5, 144.8, True),            # Guam
    (-14.3, -170.7, True),          # Pago Pago
    (19.4, -99.1, False),           # Mexico City
    (51.5, -0.1, False),            # London
    (0.0, 0.0, False),
    (float("nan"), -100.0, False),
    (39.7, float("inf"), False),
    (True, -100.0, False),
    ("39.7", "-105", False),
])
def test_in_us(lat, lon, want):
    assert in_us(lat, lon) is want


def test_cell_rounds_to_a_tenth():
    assert cell(39.7392, -104.9903) == (39.7, -105.0)
    assert cell(37.26, -105.74) == (37.3, -105.7)
    lat, lon = cell(-0.04, 0.04)
    assert "%.1f,%.1f" % (lat, lon) == "0.0,0.0"


# --- point_zones and zone ---------------------------------------------------

def zpath(code):
    return "/zones?id=%s&include_geometry=false" % code


def zone_props(code, name, state, typ):
    return ok({"features": [{"properties": {"id": code, "name": name, "state": state,
                                            "type": typ}}]})


def denver_routes(county="https://api.weather.gov/zones/county/COC031",
                  forecast="https://api.weather.gov/zones/forecast/COZ040"):
    return {
        "/points/39.7,-105.0": ok({"properties": {"county": county, "forecastZone": forecast}}),
        zpath("COC031"): zone_props("COC031", "Denver", "CO", "county"),
        zpath("COZ040"): zone_props("COZ040", "Central Denver @here [x]", "CO", "public"),
    }


def test_point_zones_reads_both_zones():
    f = FakeFetch(denver_routes())
    got = NWS(fetch=f).point_zones(39.7392, -104.9903)
    assert got == [Zone("COC031", "Denver", "CO", "county"),
                   Zone("COZ040", "Central Denver here x", "CO", "forecast")]
    assert [c[0] for c in f.calls] == [BASE + "/points/39.7,-105.0",
                                       BASE + zpath("COC031"),
                                       BASE + zpath("COZ040")]
    assert all(c[1:] == (15.0, 256 * 1024) for c in f.calls)


def test_point_zones_404_and_outside_us():
    f = FakeFetch()
    assert NWS(fetch=f).point_zones(39.7, -105.0) == []
    assert len(f.calls) == 1
    assert NWS(fetch=f).point_zones(51.5, -0.1) == []
    assert NWS(fetch=f).point_zones(float("nan"), 0) == []
    assert len(f.calls) == 1


def test_point_zones_never_fetches_a_response_url():
    f = FakeFetch(denver_routes(county="http://evil/zones/county/COC001",
                                forecast="https://evil.example/x?u=../../COZ040#"))
    f.routes[zpath("COC001")] = zone_props("COC001", "Anderson", "CO", "county")
    got = NWS(fetch=f).point_zones(39.7, -105.0)
    assert got == [Zone("COC001", "Anderson", "CO", "county")]
    assert all(c[0].startswith(BASE + "/") and "evil" not in c[0] for c in f.calls)


def test_point_zones_unknown_zone_falls_back_to_its_code():
    f = FakeFetch(denver_routes())
    del f.routes[zpath("COZ040")]
    got = NWS(fetch=f).point_zones(39.7, -105.0)
    assert got[1] == Zone("COZ040", "COZ040", "CO", "forecast")


def test_point_zones_error_has_no_coordinates():
    f = FakeFetch(default=(503, {}, b"down"))
    with pytest.raises(NWSError) as ei:
        NWS(fetch=f).point_zones(39.7, -105.0)
    assert "39.7" not in str(ei.value) and "105" not in str(ei.value)


def test_points_requests_are_spaced_a_second_apart():
    f = FakeFetch()
    n = NWS(fetch=f)
    now = [100.0]
    slept = []
    n._clock = lambda: now[0]

    def sleep(s):
        slept.append(s)
        now[0] += s
    n._sleep = sleep
    n.point_zones(39.7, -105.0)
    now[0] += 0.25
    n.point_zones(39.7, -105.0)
    assert slept == [pytest.approx(0.75)]
    now[0] += 5
    n.point_zones(39.7, -105.0)
    assert len(slept) == 1


def test_zone_bad_code_makes_no_request():
    f = FakeFetch()
    n = NWS(fetch=f)
    for code in ("coc491", "COX491", "COC49", "COC491\n", "../x", None, 491):
        assert n.zone(code) is None
    assert f.calls == []


def test_zone_kinds_404_and_cleaning():
    f = FakeFetch({zpath("COC491"): zone_props("COC491", "Broomfield‮!", "Colorado",
                                                       "county")})
    n = NWS(fetch=f)
    assert n.zone("COC491") == Zone("COC491", "Broomfield", "Co", "county")
    assert n.zone("COZ173") is None
    assert f.calls[-1][0] == BASE + zpath("COZ173")


# --- default fetcher --------------------------------------------------------

class FakeResp:
    def __init__(self, body, status=200, headers=None, per_read=None):
        self.fp = io.BytesIO(body)
        self.status = status
        self.headers = Message()
        for k, v in (headers or {}).items():
            self.headers[k] = v
        self.per_read = per_read
        self.closed = False

    def read(self, n):
        if self.per_read:
            self.per_read()
            n = min(n, 1)
        return self.fp.read(n)

    def close(self):
        self.closed = True


class FakeOpener:
    def __init__(self, outcome):
        self.outcome = outcome
        self.requests = []

    def open(self, req, timeout=None):
        self.requests.append((req, timeout))
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def use_opener(monkeypatch, outcome):
    op = FakeOpener(outcome)
    monkeypatch.setattr(nws, "_build_opener", lambda: op)
    return op


def test_default_fetch_sends_headers_and_returns_the_body(monkeypatch):
    resp = FakeResp(b'{"a": 1}', headers={"Date": DATE, "Content-Type": "application/geo+json"})
    op = use_opener(monkeypatch, resp)
    status, headers, body = nws._default_fetch("TestBot/1 (ops)")(BASE + "/x", 15.0, 100)
    assert (status, body) == (200, b'{"a": 1}')
    assert headers["date"] == DATE and headers["content-type"] == "application/geo+json"
    req, timeout = op.requests[0]
    assert req.get_header("User-agent") == "TestBot/1 (ops)"
    assert req.get_header("Accept") == "application/geo+json"
    assert req.get_header("Accept-encoding") is None
    assert req.full_url == BASE + "/x" and timeout == 15.0
    assert resp.closed


def test_nws_uses_its_user_agent(monkeypatch):
    op = use_opener(monkeypatch, FakeResp(b'{"features": []}'))
    NWS(user_agent="Ops/2 (me@example.com)").active(["COC491"])
    assert op.requests[0][0].get_header("User-agent") == "Ops/2 (me@example.com)"


def test_default_fetch_refuses_other_hosts(monkeypatch):
    op = use_opener(monkeypatch, FakeResp(b"{}"))
    f = nws._default_fetch("ua")
    for url in ("http://api.weather.gov/x", "https://evil/x", BASE + ".evil.com/x", BASE):
        with pytest.raises(NWSError):
            f(url, 1.0, 10)
    assert op.requests == []


@pytest.mark.parametrize("code", [301, 302, 307, 308])
def test_default_fetch_3xx_raises(monkeypatch, code):
    err = urllib.error.HTTPError(BASE + "/x", code, "Moved", Message(), io.BytesIO(b"body"))
    use_opener(monkeypatch, err)
    with pytest.raises(NWSError, match="redirect"):
        nws._default_fetch("ua")(BASE + "/x", 1.0, 100)
    use_opener(monkeypatch, FakeResp(b"", status=code))
    with pytest.raises(NWSError, match="redirect"):
        nws._default_fetch("ua")(BASE + "/x", 1.0, 100)


def test_default_fetch_http_error_status_is_returned(monkeypatch):
    err = urllib.error.HTTPError(BASE + "/x", 404, "NF", Message(), io.BytesIO(b"nope"))
    use_opener(monkeypatch, err)
    assert nws._default_fetch("ua")(BASE + "/x", 1.0, 100)[0] == 404


def test_default_fetch_oversize_raises(monkeypatch):
    use_opener(monkeypatch, FakeResp(b"x" * 101))
    with pytest.raises(NWSError, match="larger"):
        nws._default_fetch("ua")(BASE + "/x", 1.0, 100)
    use_opener(monkeypatch, FakeResp(b"x" * 100))
    assert len(nws._default_fetch("ua")(BASE + "/x", 1.0, 100)[2]) == 100


def test_default_fetch_slow_trickle_hits_the_deadline(monkeypatch):
    now = [0.0]

    def tick():
        now[0] += 0.5
    use_opener(monkeypatch, FakeResp(b"x" * 50, per_read=tick))
    with pytest.raises(NWSError, match="timed out"):
        nws._default_fetch("ua", clock=lambda: now[0])(BASE + "/x", 3.0, 1000)
    assert now[0] < 5


class TrickleResp(FakeResp):
    """``read1`` hands out one byte a call while the clock moves on; ``read``
    would block for the whole chunk, so it must not be used."""

    def __init__(self, body, clock, step):
        super().__init__(body)
        self.clock, self.step, self.read1_calls = clock, step, []

    def read(self, n):
        raise AssertionError("read() used although read1() exists")

    def read1(self, n):
        self.read1_calls.append(n)
        self.clock[0] += self.step
        return self.fp.read(min(n, 1))


def test_default_fetch_reads_what_arrived_and_stops_at_the_deadline(monkeypatch):
    now = [0.0]
    resp = TrickleResp(b"x" * 10_000, now, 0.25)
    use_opener(monkeypatch, resp)
    with pytest.raises(NWSError, match="timed out"):
        nws._default_fetch("ua", clock=lambda: now[0])(BASE + "/x", 3.0, 1_000_000)
    assert 12 <= len(resp.read1_calls) <= 13 and now[0] <= 3.25
    assert max(resp.read1_calls) <= nws.CHUNK <= 16 * 1024


def test_read1_keeps_the_size_cap(monkeypatch):
    now = [0.0]
    use_opener(monkeypatch, TrickleResp(b"x" * 101, now, 0.0))
    with pytest.raises(NWSError, match="larger"):
        nws._default_fetch("ua", clock=lambda: now[0])(BASE + "/x", 3.0, 100)
    use_opener(monkeypatch, TrickleResp(b"x" * 100, now, 0.0))
    assert nws._default_fetch("ua", clock=lambda: now[0])(BASE + "/x", 3.0, 100)[2] == \
        b"x" * 100


def test_default_fetch_connection_errors_are_wrapped(monkeypatch):
    use_opener(monkeypatch, urllib.error.URLError(OSError("secret 39.7,-105.0")))
    with pytest.raises(NWSError) as ei:
        nws._default_fetch("ua")(BASE + "/points/39.7,-105.0", 1.0, 100)
    assert "39.7" not in str(ei.value) and "secret" not in str(ei.value)
