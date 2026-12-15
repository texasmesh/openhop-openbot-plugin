"""Satellite passes for `!sat`, predicted on the node.

Orbital elements come from CelesTrak (https://celestrak.org), free and without
a key, one catalogue number at a time, as OMM JSON. They are kept for a day in
memory and in the store, so each satellite costs CelesTrak at most one request
a day however often it is asked about. CelesTrak only ever sees the catalogue
number and the User-Agent: the observer's position never leaves the node.

Passes are computed here with SGP4 (the ``sgp4`` package): TEME position,
rotated to Earth-fixed by Greenwich mean sidereal time (polar motion ignored),
then azimuth and elevation for a WGS-84 observer. A 30 s scan finds each pass;
rise and set are refined by bisection and the peak by golden-section search,
to about a second. A pass is "vis" (visible by eye) when, at some moment while
it is up, the sun is more than 6 degrees below the observer's horizon and the
satellite is outside Earth's (cylindrical) shadow. Checked against Skyfield in
tests/test_satellites.py.
"""

from __future__ import annotations

import json
import logging
import math
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Dict, List, Mapping, Optional, Tuple

from sgp4 import omm
from sgp4.api import Satrec, jday

log = logging.getLogger("openbot.satellites")

API = "https://celestrak.org/NORAD/elements/gp.php?CATNR=%d&FORMAT=json"
TIMEOUT_S = 6.0
FRESH_S = 86400.0            # refetch a satellite's elements after a day
RETRY_S = 3600.0             # after a failed fetch, wait this long before trying again
MAX_AGE_S = 14 * 86400.0     # never predict from elements older than this
CACHE_MAX = 100
KV_KEY = "satellites.cache"
NORAD_MAX = 999_999_999
SAT_USAGE = "sat <name|NORAD> [place] e.g. iss, so-50, 25544"

RE_KM = 6378.137
FLAT = 1 / 298.257223563
AU_KM = 149_597_870.7
STEP_S = 30.0
GEO_REVS_PER_DAY = 1.1
TWILIGHT_DEG = -6.0

# Short names people can type. Keys are norm()-ed. Amateur satellites are the
# ones in CelesTrak's "amateur" group as of 2026-12.
BUILTIN_ALIASES: Dict[str, int] = {
    "iss": 25544, "zarya": 25544,
    "css": 48274, "tiangong": 48274,
    "hubble": 20580, "hst": 20580,
    "so50": 27607, "ao7": 7530, "fo29": 24278, "ao27": 22825, "ao73": 39444,
    "rs44": 44909, "io117": 53109, "ao123": 61781, "cas9": 50466,
}

COMPASS = ("N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
           "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW")


class OrbitError(Exception):
    """The elements can't be used: malformed, or SGP4 gave up (e.g. decayed)."""


class SatDataUnavailable(Exception):
    """CelesTrak couldn't be reached and nothing usable is cached."""


# ------------------------------------------------------------------- math ----

@dataclass(frozen=True)
class Pass:
    rise: float              # epoch seconds; the scan start when already up
    set: float
    culm: float
    max_el: float
    rise_az: float
    set_az: float
    visible: bool
    in_progress: bool


def satrec(fields: Mapping) -> Satrec:
    sat = Satrec()
    try:
        f = {k: str(v) for k, v in fields.items()}
        if "EPOCH" in f and "." not in f["EPOCH"]:
            f["EPOCH"] += ".0"                   # sgp4 wants fractional seconds
        omm.initialize(sat, f)
    except (KeyError, ValueError, TypeError) as exc:
        raise OrbitError("bad elements: %s" % exc) from None
    return sat


def is_geo(fields: Mapping) -> bool:
    """Orbits a day or slower: answered with where it is now, not with passes."""
    try:
        return float(fields.get("MEAN_MOTION")) < GEO_REVS_PER_DAY
    except (TypeError, ValueError):
        return False


def is_stationary(fields: Mapping) -> bool:
    """Geostationary: a slow, near-circular, near-equatorial orbit, so it stays
    put in the sky. Inclined geosynchronous (QZSS) or very eccentric (TESS)
    orbits are slow but move."""
    try:
        return is_geo(fields) and float(fields.get("ECCENTRICITY")) < 0.01 \
            and float(fields.get("INCLINATION")) < 5.0
    except (TypeError, ValueError):
        return False


def _jd(t: float) -> Tuple[float, float]:
    d = datetime.fromtimestamp(t, timezone.utc)
    return jday(d.year, d.month, d.day, d.hour, d.minute, d.second + d.microsecond / 1e6)


def _gmst(jd: float, fr: float) -> float:
    """Greenwich mean sidereal time in radians (IAU 1982, the frame SGP4's TEME uses)."""
    t = (jd - 2451545.0 + fr) / 36525.0
    s = 67310.54841 + (876600.0 * 3600 + 8640184.812866) * t + 0.093104 * t * t - 6.2e-6 * t ** 3
    return math.radians((s % 86400.0) / 240.0)


def _observer(lat: float, lon: float, alt_m: float):
    la, lo = math.radians(lat), math.radians(lon)
    e2 = FLAT * (2 - FLAT)
    n = RE_KM / math.sqrt(1 - e2 * math.sin(la) ** 2)
    h = alt_m / 1000.0
    return la, lo, ((n + h) * math.cos(la) * math.cos(lo), (n + h) * math.cos(la) * math.sin(lo),
                    (n * (1 - e2) + h) * math.sin(la))


def _look(r, gmst: float, obs) -> Tuple[float, float]:
    """(azimuth, elevation) in degrees of TEME position ``r`` (km) seen from ``obs``."""
    la, lo, (ox, oy, oz) = obs
    cg, sg = math.cos(gmst), math.sin(gmst)
    dx = cg * r[0] + sg * r[1] - ox
    dy = -sg * r[0] + cg * r[1] - oy
    dz = r[2] - oz
    sla, cla, slo, clo = math.sin(la), math.cos(la), math.sin(lo), math.cos(lo)
    e = -slo * dx + clo * dy
    n = -sla * clo * dx - sla * slo * dy + cla * dz
    u = cla * clo * dx + cla * slo * dy + sla * dz
    return math.degrees(math.atan2(e, n)) % 360.0, math.degrees(math.atan2(u, math.hypot(e, n)))


def _sun(jd: float, fr: float):
    """The sun's position in km, equatorial of date (Astronomical Almanac low-precision
    formula, about 0.01 degrees)."""
    n = jd - 2451545.0 + fr
    g = math.radians((357.528 + 0.9856003 * n) % 360)
    lam = math.radians((280.460 + 0.9856474 * n) % 360) + math.radians(1.915) * math.sin(g) \
        + math.radians(0.020) * math.sin(2 * g)
    eps = math.radians(23.439 - 0.0000004 * n)
    r = (1.00014 - 0.01671 * math.cos(g) - 0.00014 * math.cos(2 * g)) * AU_KM
    return (r * math.cos(lam), r * math.cos(eps) * math.sin(lam), r * math.sin(eps) * math.sin(lam))


def _sunlit(r, sun) -> bool:
    """Outside Earth's shadow, taken as a cylinder of Earth's radius."""
    s = math.sqrt(sum(c * c for c in sun))
    proj = sum(a * b / s for a, b in zip(r, sun))
    if proj > 0:
        return True
    return math.sqrt(max(0.0, sum(c * c for c in r) - proj * proj)) > RE_KM


class _Tracker:
    def __init__(self, sat: Satrec, lat: float, lon: float, alt_m: float):
        self.sat, self.obs = sat, _observer(lat, lon, alt_m)

    def _pos(self, t: float):
        jd, fr = _jd(t)
        err, r, _v = self.sat.sgp4(jd, fr)
        if err != 0:
            raise OrbitError("sgp4 error %d" % err)
        return jd, fr, r

    def look(self, t: float) -> Tuple[float, float]:
        jd, fr, r = self._pos(t)
        return _look(r, _gmst(jd, fr), self.obs)

    def el(self, t: float) -> float:
        return self.look(t)[1]

    def visible(self, t: float) -> bool:
        jd, fr, r = self._pos(t)
        g, sun = _gmst(jd, fr), _sun(jd, fr)
        if _look(sun, g, self.obs)[1] >= TWILIGHT_DEG:
            return False
        return _look(r, g, self.obs)[1] > 0 and _sunlit(r, sun)

    def cross(self, a: float, b: float) -> float:
        """When, in [a, b], the elevation crosses 0 (to half a second)."""
        up_a = self.el(a) > 0
        while b - a > 0.5:
            m = (a + b) / 2
            if (self.el(m) > 0) == up_a:
                a = m
            else:
                b = m
        return (a + b) / 2

    def peak(self, a: float, b: float) -> float:
        k = (math.sqrt(5) - 1) / 2
        c, d = b - k * (b - a), a + k * (b - a)
        fc, fd = self.el(c), self.el(d)
        while b - a > 0.5:
            if fc > fd:
                b, d, fd = d, c, fc
                c = b - k * (b - a)
                fc = self.el(c)
            else:
                a, c, fc = c, d, fd
                d = a + k * (b - a)
                fd = self.el(d)
        return (a + b) / 2


def predict_passes(sat: Satrec, lat: float, lon: float, alt_m: float, start: float,
                   hours: float = 48.0, min_el: float = 10.0, limit: int = 8) -> List[Pass]:
    """Passes peaking at ``min_el`` or higher that end within ``hours`` of
    ``start``, soonest first; one already up at ``start`` comes first, marked
    ``in_progress``. Raises OrbitError when SGP4 fails."""
    tr = _Tracker(sat, lat, lon, alt_m)
    end = start + hours * 3600
    out: List[Pass] = []
    t, prev = start, tr.el(start)
    rise: Optional[float] = start if prev > 0 else None
    samples: List[float] = [start] if prev > 0 else []
    while t < end and len(out) < limit:
        nt = min(t + STEP_S, end)
        e = tr.el(nt)
        if prev <= 0 < e:
            rise, samples = tr.cross(t, nt), []
            samples.append(rise)
        elif prev > 0 >= e and rise is not None:
            p = _finish(tr, rise, tr.cross(t, nt), samples, start, min_el)
            if p is not None:
                out.append(p)
            rise, samples = None, []
        elif e > 0:
            samples.append(nt)
        t, prev = nt, e
    return out


def _finish(tr: _Tracker, rise: float, st: float, samples: List[float], start: float,
            min_el: float) -> Optional[Pass]:
    pts = samples + [st]
    best = max(pts, key=tr.el)
    culm = tr.peak(max(rise, best - STEP_S), min(st, best + STEP_S))
    max_el = tr.el(culm)
    if max_el < min_el:
        return None
    return Pass(rise=rise, set=st, culm=culm, max_el=max_el, rise_az=tr.look(rise)[0],
                set_az=tr.look(st)[0], visible=any(tr.visible(x) for x in pts + [culm]),
                in_progress=rise <= start)


def geo_look(sat: Satrec, lat: float, lon: float, alt_m: float, t: float) -> Tuple[float, float]:
    """Where a geostationary satellite is from here: (azimuth, elevation)."""
    return _Tracker(sat, lat, lon, alt_m).look(t)


# ---------------------------------------------------------------- aliases ----

def norm(name: str) -> str:
    return "".join(c for c in str(name).lower() if c not in " -_")


def resolve(name: str, aliases: Mapping[str, int]) -> Optional[int]:
    """A NORAD catalogue number for what the user typed: digits, a sysop alias,
    or a built-in short name. None when it is none of those."""
    s = str(name).strip()
    if s.isdigit():
        n = int(s)
        return n if 0 < n <= NORAD_MAX else None
    key = norm(s)
    mine = {norm(k): v for k, v in (aliases or {}).items()}
    n = mine.get(key, BUILTIN_ALIASES.get(key))
    return int(n) if n is not None else None


# ----------------------------------------------------------------- format ----

def compass(az: float) -> str:
    return COMPASS[int(((az % 360) + 11.25) // 22.5) % 16]


def _dur(s: float) -> str:
    m = int(round(s / 60))
    return "%dh%02dm" % divmod(m, 60) if m >= 60 else "%dm" % m


def _zone(tz: str):
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(tz or "UTC")
    except Exception:
        return timezone.utc


def _fit(text: str, limit: int) -> str:
    b = text.encode("utf-8")
    return text if len(b) <= limit else b[:max(0, limit)].decode("utf-8", errors="ignore")


def _first_fit(candidates: List[str], limit: int) -> str:
    """The first candidate that fits ``limit`` bytes; the last one cut to fit
    when none does. Candidates go from most to least detailed, each dropping
    whole words, so a reply is never cut mid-word while a shorter form fits."""
    for c in candidates:
        if len(c.encode("utf-8")) <= limit:
            return c
    return _fit(candidates[-1], limit)


def _heads(sat_name: str, where: str, short_name: Optional[str]) -> List[str]:
    """``NAME for WHERE: ``, then without the place, then the short name."""
    out = ["%s for %s: " % (sat_name, where), "%s: " % sat_name]
    if short_name and short_name != sat_name:
        out.append("%s: " % short_name)
    return out


def format_passes(sat_name: str, where: str, passes: List[Pass], tz: str, limit_bytes: int,
                  min_el: float, hours: float, short_name: Optional[str] = None) -> str:
    """The first pass in ``passes`` as one line of at most ``limit_bytes``.
    Too long, it drops, in order: the duration, "vis", "for <where>", then
    uses ``short_name`` (e.g. the NORAD number for a long CelesTrak name)."""
    heads = _heads(sat_name, where, short_name)
    if not passes:
        tail = "no passes above %d° in %dh" % (round(min_el), round(hours))
        return _first_fit([h + tail for h in heads], limit_bytes)
    p = passes[0]
    zone = _zone(tz)
    el = "%d°" % round(p.max_el)
    if p.in_progress:
        core = "now-%s >%s %s" % (datetime.fromtimestamp(p.set, zone).strftime("%H:%M"),
                                  compass(p.set_az), el)
        dur = ""
    else:
        core = "%s %s>%s %s" % (datetime.fromtimestamp(p.rise, zone).strftime("%a %H:%M"),
                                compass(p.rise_az), compass(p.set_az), el)
        dur = " " + _dur(p.set - p.rise)
    vis = " vis" if p.visible else ""
    tails = [core + dur + vis, core + vis, core]
    return _first_fit([h + t for h in heads for t in tails], limit_bytes)


def format_geo(sat_name: str, where: str, az: float, el: float, stationary: bool = True,
               limit_bytes: int = 1000, short_name: Optional[str] = None) -> str:
    """Where a slow-moving satellite is: geostationary ones stay put, others
    (inclined geosynchronous, very eccentric) are given for right now."""
    names = [sat_name] + ([short_name] if short_name and short_name != sat_name else [])
    look = "az %d° el %d°" % (round(az), round(el))
    out = []
    for n in names:
        if stationary:
            out += ["%s is geostationary; below the horizon from %s" % (n, where),
                    "%s: below the horizon" % n] if el < 0 else \
                ["%s is geostationary; from %s: %s" % (n, where, look),
                 "%s (geostationary): %s" % (n, look), "%s: %s" % (n, look)]
        else:
            out += ["%s is below the horizon from %s right now" % (n, where),
                    "%s: below the horizon now" % n] if el < 0 else \
                ["%s from %s right now: %s" % (n, where, look), "%s now: %s" % (n, look)]
    return _first_fit(out, limit_bytes)


# ---------------------------------------------------------------- catalog ----

@dataclass
class Elements:
    number: int
    name: str
    fields: dict
    epoch: float
    fetched: float


Fetch = Callable[[str, float], object]


def _epoch(fields: Mapping) -> float:
    s = str(fields.get("EPOCH") or "")
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        raise OrbitError("bad EPOCH %r" % s[:40]) from None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


class SatelliteCatalog:
    """Elements per catalogue number, from CelesTrak, cached (see module doc).

    Each cache entry: {"name", "fields" (None when CelesTrak has no such
    object), "fetched", "used"}. Thread-safe; concurrent requests for the same
    uncached number share one fetch."""

    def __init__(self, user_agent: str, store=None, fetch: Optional[Fetch] = None,
                 now: Callable[[], float] = time.time):
        self.user_agent = user_agent
        self.store = store
        self._fetch = fetch or self._default_fetch
        self._now = now
        self._lock = threading.Lock()
        self._locks: Dict[int, threading.Lock] = {}
        self._retry_at: Dict[int, float] = {}
        self._cache: Optional[Dict[int, dict]] = None

    # -- fetching

    def _default_fetch(self, url: str, timeout: float = TIMEOUT_S):
        req = urllib.request.Request(url, headers={"User-Agent": self.user_agent,
                                                   "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:          # CelesTrak: "No GP data found"
                return []
            raise

    # -- cache

    def _entries(self) -> Dict[int, dict]:
        if self._cache is None:
            self._cache = {}
            raw = self.store.kv_get(KV_KEY) if self.store is not None else None
            try:
                data = json.loads(raw) if raw else {}
                for k, v in data.items():
                    e = self._clean(k, v)
                    if e is not None:
                        self._cache[int(k)] = e
            except (ValueError, TypeError, AttributeError):
                log.warning("satellite cache in the store is unreadable; starting empty")
                self._cache = {}
        return self._cache

    @staticmethod
    def _clean(k, v) -> Optional[dict]:
        """A cache entry read back from the store, or None when it is malformed
        (a hand-edited or damaged store must not break runtime.json)."""
        num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)  # noqa: E731
        if not str(k).isdigit() or not isinstance(v, dict) or not num(v.get("fetched")):
            return None
        f = v.get("fields")
        if f is not None:
            if not isinstance(f, dict):
                return None
            try:
                _epoch(f)
            except OrbitError:
                return None
        used = v.get("used", v["fetched"])
        if not num(used):
            return None
        return {"name": str(v.get("name") or k), "fields": f, "fetched": float(v["fetched"]),
                "used": float(used)}

    def _save(self) -> None:
        c = self._entries()
        while len(c) > CACHE_MAX:
            del c[min(c, key=lambda k: c[k].get("used", 0))]
        if self.store is not None:
            try:
                self.store.kv_set(KV_KEY, json.dumps({str(k): v for k, v in c.items()}))
            except Exception as exc:
                log.warning("satellite cache not saved: %s", exc)

    def _usable(self, e: Optional[dict], now: float) -> bool:
        if not e or not e.get("fields"):
            return False
        try:
            return now - _epoch(e["fields"]) <= MAX_AGE_S
        except OrbitError:
            return False

    @staticmethod
    def _elements(n: int, e: dict) -> Elements:
        return Elements(number=n, name=str(e.get("name") or n), fields=e["fields"],
                        epoch=_epoch(e["fields"]), fetched=float(e["fetched"]))

    def get(self, number: int) -> Optional[Elements]:
        """The elements for ``number``; None when CelesTrak has no such object.
        Raises SatDataUnavailable when it can't be reached and nothing usable is
        cached."""
        n = int(number)
        with self._lock:
            lock = self._locks.setdefault(n, threading.Lock())
        with lock:
            now = self._now()
            with self._lock:
                e = self._entries().get(n)
                fresh = e is not None and now - e["fetched"] < FRESH_S
                waiting = now < self._retry_at.get(n, 0)
                if e is not None and fresh:
                    # fetched within the day: never again, even when the
                    # elements are too old to use (CelesTrak has nothing newer)
                    e["used"] = now
                    return self._elements(n, e) if self._usable(e, now) else None
                if waiting:
                    if self._usable(e, now):
                        e["used"] = now
                        return self._elements(n, e)
                    raise SatDataUnavailable("CelesTrak unreachable")
            try:
                got = self._fetch(API % n, TIMEOUT_S)
                if not isinstance(got, list):
                    raise ValueError("unexpected reply")
                fields = got[0] if got else None
                if fields is not None:
                    if not isinstance(fields, dict):
                        raise ValueError("unexpected reply")
                    _epoch(fields)
                    satrec(fields)
            except Exception as exc:
                log.warning("CelesTrak fetch for %d failed: %s", n, exc)
                with self._lock:
                    self._retry_at[n] = now + RETRY_S
                    if self._usable(e, now):
                        e["used"] = now
                        return self._elements(n, e)
                raise SatDataUnavailable("CelesTrak unreachable") from None
            with self._lock:
                self._retry_at.pop(n, None)
                entry = {"name": str(fields.get("OBJECT_NAME") or n) if fields else str(n),
                         "fields": fields, "fetched": now, "used": now}
                self._entries()[n] = entry
                self._save()
                return self._elements(n, entry) if self._usable(entry, now) else None

    def snapshot(self) -> List[dict]:
        """Cached satellites for the plugin page, most recently asked about first."""
        now = self._now()
        with self._lock:
            items = sorted(self._entries().items(), key=lambda kv: -kv[1].get("used", 0))
            out = []
            for n, e in items[:CACHE_MAX]:
                f = e.get("fields") if isinstance(e.get("fields"), dict) else None
                epoch = None
                if f:
                    try:
                        epoch = _epoch(f)
                    except OrbitError:
                        pass
                if not f:
                    status = "none"
                elif epoch is None or now - epoch > MAX_AGE_S or now - e["fetched"] > FRESH_S:
                    status = "stale"
                else:
                    status = "fresh"
                out.append({"number": n, "name": e.get("name") or str(n), "epoch": epoch,
                            "fetched": e["fetched"], "status": status})
            return out
