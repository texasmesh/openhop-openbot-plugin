"""US National Weather Service alerts and zones (https://api.weather.gov).

This module is the trust boundary for NWS data that may go on the air: every
value taken from a response is checked against a fixed pattern or allowlist
(ids, UGC zone codes, event names, severities, message types) or passed
through ``clean`` before it leaves here. Anything that fails is dropped, and
the count of dropped features is reported.

Every URL is ``BASE`` plus a path built here; no URL found in a response is
ever fetched (zone codes are taken from the last path segment of the URLs that
``/points`` returns and checked against ``UGC_RE``). The default fetcher is
HTTPS only, follows no redirects (a 3xx is an error), caps the body and
enforces an overall deadline. Error messages never carry a response body or
coordinates.
"""

from __future__ import annotations

import email.utils
import json
import math
import re
import ssl
import string
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .nws_events import EVENTS
from .openmeteo import DEFAULT_USER_AGENT

BASE = "https://api.weather.gov"
UGC_RE = re.compile(r"^[A-Z]{2}[CZ][0-9]{3}$")
ID_RE = re.compile(r"^urn:oid:[0-9a-f.]{1,200}$")
SEVERITIES = ("Extreme", "Severe", "Moderate", "Minor")   # priority order
ALLOWED = set(string.ascii_letters + string.digits + " ,.;:/()'&-")

MESSAGE_TYPES = ("Alert", "Update", "Cancel")
DEADLINE_S = 15.0
ACTIVE_MAX_BYTES = 2 * 1024 * 1024
POINT_MAX_BYTES = 256 * 1024
FEATURES_MAX = 500
REFERENCES_MAX = 50
POINTS_GAP_S = 1.0
CHUNK = 16 * 1024        # one read: what has arrived, up to this
TIME_MAX_LEN = 40

# (lat_min, lat_max, lon_min, lon_max); coarse on purpose, the API has the last word
US_BOXES = (
    (24.3, 49.5, -125.0, -66.8),        # contiguous US
    (51.0, 71.6, -180.0, -129.9),       # Alaska
    (51.0, 55.0, 172.0, 180.0),         # Alaska, Aleutians west of 180
    (18.8, 28.5, -178.5, -154.7),       # Hawaii, with the northwestern islands
    (17.6, 18.6, -67.3, -64.5),         # Puerto Rico, US Virgin Islands
    (13.2, 20.6, 144.6, 146.1),         # Guam, Northern Mariana Islands
    (-14.6, -11.0, -171.2, -168.1),     # American Samoa
)

Fetch = Callable[[str, float, int], Tuple[int, Dict[str, str], bytes]]


class NWSError(Exception):
    pass


def _match(rx: "re.Pattern[str]", v: Any) -> bool:
    # fullmatch: "$" alone would also accept a trailing newline
    return isinstance(v, str) and rx.fullmatch(v) is not None


def clean(text, cap: int) -> str:
    """NFKD with combining marks dropped ("Doña" -> "Dona"), only ALLOWED
    characters (others become a space), whitespace collapsed, stripped, cut to
    ``cap`` characters."""
    if not isinstance(text, str) or cap <= 0:
        return ""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(" " if c not in ALLOWED else c for c in text
                   if not unicodedata.combining(c))
    return " ".join(text.split())[:cap].strip()


def _finite(*vals: Any) -> bool:
    return all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
               for v in vals)


def in_us(lat: float, lon: float) -> bool:
    """True if the point is finite, not 0,0, and inside one of the US boxes."""
    if not _finite(lat, lon) or (lat == 0 and lon == 0):
        return False
    return any(a <= lat <= b and c <= lon <= d for a, b, c, d in US_BOXES)


def cell(lat: float, lon: float) -> Tuple[float, float]:
    """The point rounded to 0.1 degree (about 11 km), as sent to /points."""
    return round(lat, 1) + 0.0, round(lon, 1) + 0.0        # + 0.0: no "-0.0"


@dataclass(frozen=True)
class Zone:
    code: str
    name: str
    state: str
    kind: str           # "county" | "forecast"


@dataclass(frozen=True)
class Alert:
    id: str
    event: str
    severity: str
    message_type: str   # "Alert" | "Update" | "Cancel"
    sent: float
    expires: float      # `ends` if set, else `expires`
    ugc: Tuple[str, ...]
    references: Tuple[Tuple[str, float], ...]


@dataclass(frozen=True)
class Fetched:
    alerts: Tuple[Alert, ...]
    server_time: float
    dropped: int


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None                                     # the 3xx surfaces as an HTTPError


def _build_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(
        _NoRedirect, urllib.request.HTTPSHandler(context=ssl.create_default_context()))


def _read_capped(fp, deadline: float, max_bytes: int, clock: Callable[[], float]) -> bytes:
    """The body, at most ``max_bytes``, read before ``deadline``. ``read1``
    returns whatever has arrived (``read(n)`` waits for all n bytes), so a
    slow trickle still meets the deadline check between reads."""
    read = getattr(fp, "read1", None) or fp.read
    buf = bytearray()
    while True:
        if clock() > deadline:
            raise NWSError("NWS request timed out")
        chunk = read(min(CHUNK, max_bytes + 1 - len(buf)))
        if not chunk:
            return bytes(buf)
        buf += chunk
        if len(buf) > max_bytes:
            raise NWSError("NWS response larger than %d bytes" % max_bytes)


def _default_fetch(user_agent: str, clock: Callable[[], float] = time.monotonic) -> Fetch:
    def fetch(url: str, deadline_s: float, max_bytes: int) -> Tuple[int, Dict[str, str], bytes]:
        if not url.startswith(BASE + "/"):
            raise NWSError("refusing a non-NWS address")
        deadline = clock() + deadline_s
        req = urllib.request.Request(url, method="GET", headers={
            "User-Agent": user_agent, "Accept": "application/geo+json"})
        try:
            resp = _build_opener().open(req, timeout=deadline_s)
        except urllib.error.HTTPError as exc:
            resp = exc
        except NWSError:
            raise
        except Exception as exc:
            raise NWSError("NWS connection failed (%s)" % type(exc).__name__) from None
        try:
            status = int(getattr(resp, "status", None) or resp.getcode())
            if 300 <= status < 400:
                raise NWSError("NWS redirected (HTTP %d)" % status)
            headers = {str(k).lower(): str(v) for k, v in resp.headers.items()}
            body = _read_capped(resp, deadline, max_bytes, clock)
        except NWSError:
            raise
        except Exception as exc:
            raise NWSError("NWS read failed (%s)" % type(exc).__name__) from None
        finally:
            try:
                resp.close()
            except Exception:
                pass
        return status, headers, body
    return fetch


def _parse_time(v: Any) -> Optional[float]:
    if not isinstance(v, str) or not 0 < len(v) <= TIME_MAX_LEN:
        return None
    if v.endswith("Z"):
        v = v[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(v)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    try:
        ts = dt.timestamp()
    except (OverflowError, OSError, ValueError):
        return None
    return ts if math.isfinite(ts) else None


def _server_time(headers: Dict[str, str]) -> float:
    try:
        ts = email.utils.parsedate_to_datetime(headers["date"]).timestamp()
        if math.isfinite(ts):
            return ts
    except Exception:
        pass
    return time.time()


def _alert(props: Any) -> Optional[Alert]:
    if not isinstance(props, dict):
        return None
    aid, event, severity, mtype = (props.get(k) for k in ("id", "event", "severity",
                                                           "messageType"))
    if not _match(ID_RE, aid) or not isinstance(event, str) or event not in EVENTS \
            or severity not in SEVERITIES or mtype not in MESSAGE_TYPES:
        return None
    sent = _parse_time(props.get("sent"))
    ends = props.get("ends")
    expires = _parse_time(ends if ends is not None else props.get("expires"))
    if sent is None or expires is None:
        return None
    geocode = props.get("geocode")
    codes = geocode.get("UGC") if isinstance(geocode, dict) else None
    ugc: List[str] = []
    if isinstance(codes, list):
        for c in codes:
            if _match(UGC_RE, c) and c not in ugc:
                ugc.append(c)
    if not ugc:
        return None
    refs: List[Tuple[str, float]] = []
    raw = props.get("references")
    if isinstance(raw, list):
        for r in raw:
            if len(refs) >= REFERENCES_MAX:
                break
            if not isinstance(r, dict) or not _match(ID_RE, r.get("identifier")):
                continue
            rsent = _parse_time(r.get("sent"))
            if rsent is not None:
                refs.append((r["identifier"], rsent))
    return Alert(id=aid, event=event, severity=severity, message_type=mtype, sent=sent,
                 expires=expires, ugc=tuple(ugc), references=tuple(refs))


class NWS:
    def __init__(self, user_agent: str = "", fetch: Optional[Fetch] = None):
        self.user_agent = (user_agent or "").strip() or DEFAULT_USER_AGENT
        self._fetch = fetch or _default_fetch(self.user_agent)
        self._lock = threading.Lock()
        self._clock: Callable[[], float] = time.monotonic
        self._sleep: Callable[[float], None] = time.sleep
        self._last_points: Optional[float] = None

    def _get(self, path: str, max_bytes: int, what: str) -> Tuple[int, Dict[str, str], Any]:
        """(status, headers, JSON or None on 404). Raises NWSError on anything
        else than 200 or 404. ``what`` names the request in errors (no path:
        a /points path carries coordinates)."""
        with self._lock:
            if path.startswith("/points/"):
                if self._last_points is not None:
                    wait = self._last_points + POINTS_GAP_S - self._clock()
                    if wait > 0:
                        self._sleep(wait)
                self._last_points = self._clock()
            try:
                status, headers, body = self._fetch(BASE + path, DEADLINE_S, max_bytes)
            except NWSError:
                raise
            except Exception as exc:
                raise NWSError("NWS %s failed (%s)" % (what, type(exc).__name__)) from None
        if not isinstance(status, int) or isinstance(status, bool):
            raise NWSError("NWS %s failed (bad status)" % what)
        if status == 404:
            return status, headers or {}, None
        if status != 200:
            raise NWSError("NWS %s failed (HTTP %d)" % (what, status))
        if not isinstance(body, (bytes, bytearray)) or len(body) > max_bytes:
            raise NWSError("NWS %s failed (bad body)" % what)
        try:
            data = json.loads(bytes(body))
        except (ValueError, RecursionError):
            raise NWSError("NWS %s returned bad JSON" % what) from None
        return status, headers if isinstance(headers, dict) else {}, data

    def active(self, zones: Sequence[str]) -> Fetched:
        """Actual alerts and updates for ``zones`` (invalid codes are left out)."""
        codes: List[str] = []
        for z in zones or ():
            if _match(UGC_RE, z) and z not in codes:
                codes.append(z)
        if not codes:
            return Fetched((), time.time(), 0)
        path = "/alerts/active?status=actual&message_type=alert,update&zone=" + ",".join(codes)
        status, headers, data = self._get(path, ACTIVE_MAX_BYTES, "alerts")
        if status == 404 or not isinstance(data, dict) or not isinstance(
                data.get("features"), list):
            raise NWSError("NWS alerts: unexpected response")
        features = data["features"]
        dropped = max(0, len(features) - FEATURES_MAX)
        alerts: List[Alert] = []
        for f in features[:FEATURES_MAX]:
            a = _alert(f.get("properties")) if isinstance(f, dict) else None
            if a is None:
                dropped += 1
            else:
                alerts.append(a)
        return Fetched(tuple(alerts), _server_time(headers), dropped)

    def point_zones(self, lat: float, lon: float) -> List[Zone]:
        """The county and forecast zones at a US point; [] outside the US or on 404."""
        if not in_us(lat, lon):
            return []
        clat, clon = cell(lat, lon)
        status, _, data = self._get("/points/%.1f,%.1f" % (clat, clon), POINT_MAX_BYTES,
                                    "points")
        if status == 404:
            return []
        props = data.get("properties") if isinstance(data, dict) else None
        if not isinstance(props, dict):
            raise NWSError("NWS points: unexpected response")
        out: List[Zone] = []
        for key in ("county", "forecastZone"):
            url = props.get(key)
            if not isinstance(url, str):
                continue
            code = url.rstrip("/").rsplit("/", 1)[-1]        # a code, never a URL to fetch
            if not _match(UGC_RE, code) or any(z.code == code for z in out):
                continue
            z = self.zone(code)
            out.append(z or Zone(code=code, name=code, state=code[:2],
                                 kind="county" if code[2] == "C" else "forecast"))
        return out

    def zone(self, code: str) -> Optional[Zone]:
        """A zone's name and state; None for a malformed code or a 404."""
        if not _match(UGC_RE, code):
            return None
        kind = "county" if code[2] == "C" else "forecast"
        # The zone list without geometry: /zones/<type>/<code> carries the whole
        # boundary polygon (300 KB and more), this is about 1 KB.
        status, _, data = self._get("/zones?id=%s&include_geometry=false" % code,
                                    POINT_MAX_BYTES, "zone")
        if status == 404:
            return None
        feats = data.get("features") if isinstance(data, dict) else None
        if not isinstance(feats, list):
            raise NWSError("NWS zone: unexpected response")
        for f in feats[:20]:
            props = f.get("properties") if isinstance(f, dict) else None
            if isinstance(props, dict) and props.get("id") == code:
                return Zone(code=code, name=clean(props.get("name"), 60) or code,
                            state=clean(props.get("state"), 2), kind=kind)
        return None
