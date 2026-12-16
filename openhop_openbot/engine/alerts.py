"""US National Weather Service alerts: which ones the bot puts on the air.

Pure decision logic: no I/O, and every clock is passed in (``server_now`` is
the NWS server's time, so a skewed local clock cannot make an old alert look
fresh). The hub fetches alerts (services/nws.py), hands them to an
``AlertBook`` and announces what comes back.

Every announcement costs airtime the whole mesh shares, so:

- **Once per chain.** An alert and its updates are one chain, keyed by the
  oldest message they reference, so every bot that sees any part of it
  derives the same key and the same 4-hex ``code``. A chain is announced
  once, and once more only if it is upgraded to Extreme.
- **Fresh only.** A chain first seen more than ``FRESH_S`` after it was sent,
  or during the first poll after a start (``baseline``), is recorded as seen.
  An id seen again after its chain was pruned stays seen.
- **One bot per alert.** ``heard`` matches another bot's line by event and
  code; the chain is then suppressed here. A line is also kept for ``FRESH_S``
  (``HEARD_MAX`` lines at most), so a chain this bot first sees after another
  bot announced it is recorded as heard and never becomes due.
- **Only what NWS still lists.** Every ``observe`` is one successful fetch;
  ``active`` lists only chains present in the latest one, and a chain still
  waiting to go out (pending) that is no longer listed ends (seen, "ended").
- **An hourly cap**, whose last slot is kept for Extreme and Severe.
- **Safe text.** A line is ``WX: <event>, <area>, until <when> [CODE]`` built
  only from the characters ``LINE_RE`` allows: never ``@``, ``#``, ``!``,
  ``[`` or ``]`` outside the code, so it can neither trigger a command nor
  mention anyone.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import OrderedDict
from dataclasses import asdict, dataclass
from datetime import datetime, timezone, tzinfo
from typing import (TYPE_CHECKING, Any, Dict, Iterable, List, Mapping, Optional,
                    Sequence, Tuple)

if TYPE_CHECKING:  # written in parallel; duck-typed at runtime
    from ..services.nws import Alert  # noqa: F401

FRESH_S = 1800
KEEP_MAX_S = 7 * 86400
BOOK_MAX = 200
TOMBS_MAX = 1000        # ids of dropped chains, most recent kept
HEARD_MAX = 200         # peer lines kept for FRESH_S
PRESENT_MAX = 1000      # chain keys in the latest fetch, as persisted
LINE_RE = re.compile(
    r"^WX: ([A-Za-z0-9 ,.;:/()'&-]+), [A-Za-z0-9 ,.;:/()'&-]*\[([0-9A-F]{4})\]$")

STATES = ("pending", "sent", "heard", "skipped", "seen")
RANK = {"Extreme": 0, "Severe": 1, "Moderate": 2, "Minor": 3}
WANTED_TYPES = ("Alert", "Update")
OK_FRESH_S = 600        # summary: "no active alerts" only if checked this recently
_UNSAFE = re.compile(r"[^A-Za-z0-9 ,.;:/()'&-]+")
_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_STR_MAX = 300          # from_json: longest string field accepted


def code_for(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:4].upper()


def area_text(ugc: Iterable[str], zones: Mapping[str, str]) -> str:
    covered = set(ugc)
    names: List[str] = []
    for code, name in zones.items():
        if code in covered and name and name not in names:
            names.append(name)
    return "; ".join(names)


# ----------------------------------------------------------------- time ----

def _zone(tz: str) -> tzinfo:
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(tz or "UTC")
    except Exception:
        return timezone.utc


def _local(ts: float, tz: str) -> Optional[datetime]:
    try:
        return datetime.fromtimestamp(ts, _zone(tz))
    except (OverflowError, OSError, ValueError):
        return None


def _clock(dt: datetime) -> str:
    return "%d:%02d %s" % (dt.hour % 12 or 12, dt.minute, "AM" if dt.hour < 12 else "PM")


def _when(ts: float, tz: str, now: float, today_bare: bool = False) -> str:
    """``Tue 9:30 AM``; ``Tue Dec 22 9:30 AM`` if more than 6 days away; just
    ``9:30 AM`` on the same local day when ``today_bare``. "" if unusable."""
    dt, ref = _local(ts, tz), _local(now, tz)
    if dt is None or ref is None:
        return ""
    if today_bare and dt.date() == ref.date():
        return _clock(dt)
    day = _DAYS[dt.weekday()]
    if ts - now > 6 * 86400:
        return "%s %s %d %s" % (day, _MONTHS[dt.month - 1], dt.day, _clock(dt))
    return "%s %s" % (day, _clock(dt))


def _hhmm(ts: float, tz: str) -> str:
    dt = _local(ts, tz)
    return "%02d:%02d" % (dt.hour, dt.minute) if dt else "?"


# ----------------------------------------------------------------- text ----

def _line(event: str, extras: Sequence[str], code: str) -> str:
    body = ", ".join(x for x in extras if x)
    return "WX: %s, %s%s[%s]" % (event, body, " " if body else "", code)


def _areas(area: str) -> List[str]:
    """``area`` first, then shorter forms of it, longest first."""
    out = [area]
    names = area.split("; ")
    for k in range(len(names) - 1, 0, -1):
        out.append("%s and %d more" % ("; ".join(names[:k]), len(names) - k))
    first = names[0]
    for n in range(len(first) - 1, 2, -1):
        cut = first[:n].rstrip(" ,;:/-")
        if len(cut) >= 3:
            out.append(cut + "...")
    return out


def format_line(event: str, area: str, expires: float, tz: str, code: str, room: int,
                *, now: Optional[float] = None) -> Optional[str]:
    """The announcement, or None when it cannot fit ``room`` UTF-8 bytes.

    Shortens the area, then drops it, then drops "until ..."; never cuts
    "WX: ", the event or the code. ``now`` decides whether the date is shown
    (more than 6 days away); it defaults to the local clock.
    """
    if not re.fullmatch(r"[0-9A-F]{4}", code or "") or not event or "," in event:
        return None
    if now is None:
        import time

        now = time.time()
    until = ""
    if isinstance(expires, (int, float)) and math.isfinite(expires):
        when = _when(expires, tz, now)
        until = "until " + when if when else ""
    candidates = [[a, until] for a in (_areas(area) if area else [])]
    candidates += [["", until], ["", ""]]
    for extras in candidates:
        text = _line(event, extras, code)
        if len(text.encode("utf-8")) <= room and LINE_RE.fullmatch(text):
            return text
    return None


def _safe(text: str) -> str:
    return " ".join(_UNSAFE.sub(" ", text or "").split())


def cap_allows(severity: str, sent_last_hour: int, max_per_hour: int) -> bool:
    if severity in ("Extreme", "Severe"):
        return sent_last_hour < max_per_hour
    return sent_last_hour < max_per_hour - 1


# ---------------------------------------------------------------- chains ----

@dataclass
class Chain:
    key: str
    code: str
    event: str
    severity: str
    area: str
    first_seen: float
    sent: float
    expires: float
    state: str            # "pending" | "sent" | "heard" | "skipped" | "seen"
    reason: str = ""      # why skipped/seen: cap, airtime, off, stale, baseline, suppressed, ...
    heard_from: str = ""
    announced_severity: str = ""


def _order(c: Chain) -> Tuple[int, float, str]:
    return (RANK.get(c.severity, len(RANK)), c.sent, c.key)


class AlertBook:
    """Alert chains seen so far, by key, and every id that belongs to them."""

    def __init__(self) -> None:
        self._chains: Dict[str, Chain] = {}
        self._ids: Dict[str, str] = {}                      # id -> chain key
        self._tombs: "OrderedDict[str, None]" = OrderedDict()  # ids of dropped chains
        # (code, event, sender, ts on the NWS clock) of peer lines, oldest first
        self._heard: List[Tuple[str, str, str, float]] = []
        # chain keys in the latest fetch; None: no fetch recorded (an older book)
        self._present: Optional[set] = None

    # ------------------------------------------------------------ persist --

    def to_json(self) -> dict:
        ids: Dict[str, List[str]] = {}
        for i, key in self._ids.items():
            ids.setdefault(key, []).append(i)
        chains = []
        for key, chain in self._chains.items():
            d = asdict(chain)
            d.pop("code")
            d["ids"] = ids.get(key, [])
            chains.append(d)
        out = {"v": 1, "chains": chains, "tombs": list(self._tombs),
               "heard": [list(h) for h in self._heard]}
        if self._present is not None:
            out["present"] = sorted(self._present)
        return out

    @classmethod
    def from_json(cls, data: Any) -> "AlertBook":
        """A book from ``to_json`` output. Bad entries are skipped; anything
        that is not a book at all gives an empty one."""
        book = cls()
        if not isinstance(data, dict):
            return book
        try:
            for d in data.get("chains") or ():
                chain, ids = _chain_from(d)
                if chain is None or chain.key in book._chains:
                    continue
                book._chains[chain.key] = chain
                for i in [chain.key] + ids:
                    book._ids.setdefault(i, chain.key)
            for i in list(data.get("tombs") or ())[-TOMBS_MAX:]:
                if isinstance(i, str) and 0 < len(i) <= _STR_MAX:
                    book._tombs[i] = None
            for h in list(data.get("heard") or ())[-HEARD_MAX:]:
                entry = _heard_from(h)
                if entry is not None:
                    book._heard.append(entry)
            book._heard.sort(key=lambda h: h[3])
            present = data.get("present")
            if isinstance(present, list):
                book._present = {k for k in present[:PRESENT_MAX]
                                 if isinstance(k, str) and 0 < len(k) <= _STR_MAX}
        except Exception:
            return cls()
        return book

    # ------------------------------------------------------------ observe --

    def observe(self, alerts: Iterable["Alert"], zones: Mapping[str, str], severities: set,
                server_now: float, baseline: bool,
                events: Optional[Iterable[str]] = None) -> List[Chain]:
        """Record ``alerts``, one successful fetch, and return the chains newly
        due (state "pending"): Extreme first, then Severe, Moderate, Minor; by
        sent within each.

        ``events``, when not empty, is the operator's allowlist of event names:
        only those are wanted, whatever their severity, and ``severities`` is
        not used. Empty or None: ``severities`` decides.

        A chain whose line a peer was heard sending in the last ``FRESH_S`` is
        recorded as heard instead of due. Chains no fetched message belongs to
        leave ``active``; a pending one ends (seen, "ended")."""
        self._expire_heard(server_now)
        allow = frozenset(events or ())
        due: Dict[str, Chain] = {}
        present: set = set()
        for a in sorted(alerts, key=lambda a: (a.sent, a.id)):
            refs = sorted(a.references, key=lambda r: (r[1], r[0]))
            ids = [a.id] + [r[0] for r in refs]
            area = area_text(a.ugc, zones)
            cancel = a.message_type == "Cancel"
            picked = a.event in allow if allow else a.severity in severities
            wanted = (a.message_type in WANTED_TYPES and picked
                      and a.expires > server_now and bool(area))

            key = next((self._ids[i] for i in [a.id] + [r[0] for r in refs]
                        if i in self._ids), None)
            chain = self._chains.get(key) if key is not None else None
            if chain is None:
                if cancel:
                    self._tomb(ids)         # anything later in this chain stays quiet
                    continue
                if not wanted:
                    continue
                key = refs[0][0] if refs else a.id
                tombed = key in self._tombs or any(i in self._tombs for i in ids)
                stale = server_now - a.sent > FRESH_S
                state, reason = "pending", ""
                if baseline:
                    state, reason = "seen", "baseline"
                elif stale or tombed:
                    state, reason = "seen", "stale"
                chain = Chain(key=key, code=code_for(key), event=a.event, severity=a.severity,
                              area=area, first_seen=server_now, sent=a.sent,
                              expires=a.expires, state=state, reason=reason)
                self._chains[key] = chain
                self._index(key, ids)
                if state == "pending":
                    # the code exists from the chain's first message on
                    peer = self._heard_line(chain.code, chain.event,
                                            refs[0][1] if refs else a.sent)
                    if peer is not None:
                        chain.state, chain.reason, chain.heard_from = "heard", "suppressed", peer
                    else:
                        due[key] = chain
                present.add(key)
                continue

            self._index(chain.key, ids)
            if chain.reason == "cancelled":
                continue
            if cancel:                      # ends the chain whatever its order
                chain.state, chain.reason = "seen", "cancelled"
                chain.sent = max(chain.sent, a.sent)
                chain.expires = min(chain.expires, server_now)
                due.pop(chain.key, None)
                present.discard(chain.key)
                continue
            if a.message_type in WANTED_TYPES and area:
                present.add(chain.key)
            if a.sent < chain.sent:
                continue                    # an older message of the chain
            if a.message_type not in WANTED_TYPES or not area:
                continue
            was = chain.severity
            chain.event, chain.severity, chain.area = a.event, a.severity, area
            chain.sent, chain.expires = a.sent, a.expires
            # Announced, by this bot or another (heard): an upgrade to Extreme goes
            # out once more. Its line has the same event and code, so the usual
            # heard-line rule still leaves one bot to send it.
            if (wanted and chain.state in ("sent", "heard") and a.severity == "Extreme"
                    and was != "Extreme" and chain.announced_severity != "Extreme"
                    and not baseline and server_now - a.sent <= FRESH_S):
                # a peer's line since this message was sent is the upgrade's
                peer = self._heard_line(chain.code, chain.event, a.sent)
                if peer is not None:
                    chain.state, chain.reason, chain.heard_from = "heard", "suppressed", peer
                    chain.announced_severity = "Extreme"
                else:
                    chain.state, chain.reason, chain.heard_from = "pending", "", ""
                    due[chain.key] = chain
        for key, chain in self._chains.items():
            if key not in present and chain.state == "pending":
                chain.state, chain.reason = "seen", "ended"
                due.pop(key, None)
        self._present = present
        return sorted(due.values(), key=_order)

    def _index(self, key: str, ids: Iterable[str]) -> None:
        for i in ids:
            self._ids.setdefault(i, key)

    def _heard_line(self, code: str, event: str, since: float) -> Optional[str]:
        """Who was heard sending this line, the latest first; only lines heard
        at or after ``since`` (an upgrade's line, not the first one's)."""
        for c, e, sender, ts in reversed(self._heard):
            if c == code and e == event and ts >= since:
                return sender
        return None

    def _expire_heard(self, now: float) -> None:
        self._heard = [h for h in self._heard if now - h[3] <= FRESH_S][-HEARD_MAX:]

    def _tomb(self, ids: Iterable[str]) -> None:
        for i in ids:
            self._tombs.pop(i, None)
            self._tombs[i] = None
        while len(self._tombs) > TOMBS_MAX:
            self._tombs.popitem(last=False)

    # ------------------------------------------------------------- query ---

    def get(self, key: str) -> Optional[Chain]:
        return self._chains.get(key)

    def chains(self) -> List[Chain]:
        """Every chain in the book, listed by NWS or not, expired or not."""
        return list(self._chains.values())

    def active(self, server_now: float) -> List[Chain]:
        """Chains in the latest fetch that have not expired, newest first."""
        live = [c for c in self._chains.values() if c.expires > server_now
                and (self._present is None or c.key in self._present)]
        return sorted(live, key=lambda c: (c.sent, c.key), reverse=True)

    def mark(self, key: str, state: str, reason: str = "", heard_from: str = "") -> None:
        if state not in STATES:
            raise ValueError("unknown alert state %r" % state)
        chain = self._chains.get(key)
        if chain is None:
            return
        chain.state, chain.reason, chain.heard_from = state, reason, heard_from
        if state == "sent":
            chain.announced_severity = chain.severity

    def heard(self, text: str, sender: str, sender_is_peer: bool,
              now: Optional[float] = None) -> Optional[str]:
        """Another bot announced one of our chains: suppress it here, and
        return its key. With ``now`` (the NWS clock) the line is also kept for
        ``FRESH_S``, chain or no chain, for ``observe`` to match later.

        The event is read up to the first ", " (no NWS event name has a comma;
        LINE_RE's greedy first group would swallow the area too)."""
        if not sender_is_peer:
            return None
        line = (text or "").strip()
        m = LINE_RE.fullmatch(line)
        if not m:
            return None
        event, code = line[4:line.index(", ")], m.group(2)
        sender = str(sender or "")[:_STR_MAX]
        if now is not None and math.isfinite(now):
            self._heard = [h for h in self._heard if h[:3] != (code, event, sender)]
            self._heard.append((code, event, sender, float(now)))
            self._expire_heard(now)
        for chain in self._chains.values():
            if chain.code != code or chain.event != event:
                continue
            if chain.state == "pending" or (chain.state == "seen"
                                            and chain.reason != "cancelled"):
                chain.state, chain.reason, chain.heard_from = "heard", "suppressed", sender
                return chain.key
        return None

    def prune(self, server_now: float) -> None:
        drop = [k for k, c in self._chains.items()
                if c.expires <= server_now or server_now > c.first_seen + KEEP_MAX_S]
        dropped = set(drop)
        left = sorted((c for k, c in self._chains.items() if k not in dropped),
                      key=lambda c: (c.expires, c.key))
        drop += [c.key for c in left[:max(0, len(left) - BOOK_MAX)]]
        if not drop:
            return
        gone = set(drop)
        for k in drop:
            self._chains.pop(k, None)
        dead = [i for i, k in self._ids.items() if k in gone]
        for i in dead:
            del self._ids[i]
        self._tomb(sorted(gone) + [i for i in dead if i not in gone])

    def __len__(self) -> int:
        return len(self._chains)


def _chain_from(d: Any) -> Tuple[Optional[Chain], List[str]]:
    if not isinstance(d, dict):
        return None, []
    s = {f: d.get(f) for f in ("key", "event", "severity", "area", "state", "reason",
                               "heard_from", "announced_severity")}
    n = {f: d.get(f) for f in ("first_seen", "sent", "expires")}
    for f in ("reason", "heard_from", "announced_severity"):
        s[f] = "" if s[f] is None else s[f]
    if not all(isinstance(v, str) and len(v) <= _STR_MAX for v in s.values()):
        return None, []
    if not s["key"] or not s["event"] or s["state"] not in STATES:
        return None, []
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
               for v in n.values()):
        return None, []
    ids = [i for i in d.get("ids") or () if isinstance(i, str) and 0 < len(i) <= _STR_MAX]
    return Chain(code=code_for(s["key"]), **s, **{k: float(v) for k, v in n.items()}), ids


def _heard_from(h: Any) -> Optional[Tuple[str, str, str, float]]:
    if not isinstance(h, (list, tuple)) or len(h) != 4:
        return None
    code, event, sender, ts = h
    if not isinstance(code, str) or not re.fullmatch(r"[0-9A-F]{4}", code):
        return None
    if not isinstance(event, str) or not 0 < len(event) <= _STR_MAX:
        return None
    if not isinstance(sender, str) or len(sender) > _STR_MAX:
        return None
    if not isinstance(ts, (int, float)) or isinstance(ts, bool) or not math.isfinite(ts):
        return None
    return code, event, sender, float(ts)


# --------------------------------------------------------------- summary ---

def summary(chains: Iterable[Chain], ok_at: Optional[float], now: float, tz: str,
            zones_n: int, *, severities: Optional[Iterable[str]] = None,
            events: Optional[Iterable[str]] = None) -> str:
    """The ``!alerts`` reply. Never contains @ # ! [ ]; the caller splits it.

    ``severities`` is the configured filter: unless it is all four (or not
    given), the reply names it ("Extreme/Severe alerts as of ..."). With an
    ``events`` allowlist the filter is that list instead: "selected alerts"."""
    chains = list(chains)
    wanted = set(severities) if severities is not None else set(RANK)
    named = "/".join(s for s in RANK if s in wanted)
    if not named or wanted >= set(RANK):
        named = ""
    if events:
        named = "selected"
        # chains kept from an earlier filter are not "selected"
        allow = set(events)
        chains = [c for c in chains if c.event in allow]
    if chains:
        items = []
        for c in chains:
            item = _safe(c.event)
            area = _safe(c.area)
            if area:
                item += " (%s)" % area
            when = _when(c.expires, tz, now, today_bare=True)
            if when:
                item += " til " + when
            items.append(item)
        return "%salerts as of %s: %s" % (named + " " if named else "",
                                          _hhmm(ok_at if ok_at is not None else now, tz),
                                          "; ".join(items))
    if ok_at is not None and now - ok_at <= OK_FRESH_S:
        return "no %s alerts in %d area%s as of %s" % (
            named or "active", zones_n, "" if zones_n == 1 else "s", _hhmm(ok_at, tz))
    if ok_at is not None:
        return "alerts unavailable since %s" % _hhmm(ok_at, tz)
    return "alerts unavailable"
