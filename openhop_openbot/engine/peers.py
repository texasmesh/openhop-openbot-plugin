"""Other OpenBots, known from their signed status on #openbot (mesh/beacon.py).

A status counts only when its signature verifies against the key inside it,
its time is within the last day (and not ahead), and it isn't this bot's own.
The name shown is the one in that key's advert, when the radio heard one.

OpenBots within ``SHARE_MAX_HOPS`` also share one hourly airtime budget
(``limits.mesh_bot_airtime_s_per_hour``): each is guaranteed an equal share and
may borrow what the others left unused, as their last status reported it. A
status older than ``SHARE_FRESH_S`` counts as that bot having used its whole
share, so stale news makes this bot more careful, never greedier.

How much they share, and the busy-mesh floor, are put to a vote: each OpenBot
sends its operator's settings in its status, and the bots that share use the
median (the lower middle one when the count is even). A bot whose shared budget
is 0 doesn't share: it neither votes nor follows.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional

CHANNEL = "#openbot"
STATUS_EVERY_S = 6 * 3600.0
STATUS_START_MIN_S = 3600.0     # a restart sends one only if the last is older
STATUS_BUSY_MIN_S = 3600.0      # nor more than hourly when this bot is busy
STATUS_VOTES_MIN_S = 600.0      # after the operator changes its votes, this soon
BUSY_SHARE = 0.5                # "busy": over half the hourly airtime budget
LOAD_WINDOW_S = 3 * 3600.0      # neighbours' load counts this long
MAX_AGE_S = 86400.0
MAX_AHEAD_S = 600.0
RECENT_S = 7 * 86400.0
MAX_PEERS = 500
SHARE_MAX_HOPS = 10             # floods carry this far: OpenBots this close share the air
# a peer shares the budget until it misses a status: a quiet one sends every 6 h
SHARE_WINDOW_S = STATUS_EVERY_S + 1800.0
SHARE_FRESH_S = 90 * 60.0       # its reported airtime is trusted this long


@dataclass(frozen=True)
class Share:
    peers: int                  # OpenBots sharing the budget with this one
    fair_s: float               # the mesh budget / (peers + 1)
    borrowable_s: float         # the mesh budget less what the peers used


@dataclass(frozen=True)
class Agreed:
    mesh_s: float               # the shared budget in force
    floor: float                # the busy-mesh floor in force
    voters: int                 # this bot and the peers that voted


def _near(rows: Iterable[Mapping[str, Any]], now: float) -> List[Mapping[str, Any]]:
    """The peers that share the budget with this bot."""
    return [r for r in rows
            if r.get("active") and r.get("hops") is not None
            and int(r["hops"]) <= SHARE_MAX_HOPS
            and 0 <= now - float(r.get("last_seen") or 0) <= SHARE_WINDOW_S]


def _low_median(values: List[float]) -> float:
    v = sorted(values)
    return v[(len(v) - 1) // 2]


def agreed(rows: Iterable[Mapping[str, Any]], own_mesh_s: float, own_floor: float,
           now: float) -> Optional[Agreed]:
    """The shared budget and floor in force: the median of this bot's settings and
    its sharing peers' votes. None when this bot doesn't share."""
    if own_mesh_s <= 0:
        return None
    votes = [(float(own_mesh_s), float(own_floor))]
    votes += [(float(r["mesh_budget_s"]), float(r["floor"])) for r in _near(rows, now)
              if r.get("mesh_budget_s") and r.get("floor") is not None]
    return Agreed(_low_median([m for m, _ in votes]), _low_median([f for _, f in votes]),
                  len(votes))


def share(rows: Iterable[Mapping[str, Any]], mesh_budget_s: float, now: float) -> Share:
    """This bot's part of the mesh-wide bot budget, from the peers' statuses."""
    near = _near(rows, now)
    mesh = max(0.0, float(mesh_budget_s))
    fair = mesh / (len(near) + 1)
    used = sum(float(r.get("airtime_s") or 0.0)
               if now - float(r["last_seen"]) <= SHARE_FRESH_S else fair
               for r in near)
    return Share(len(near), fair, max(0.0, mesh - used))


QUIET_S = STATUS_EVERY_S + 1800.0  # no status for longer than this: missed one


def dashboard(rows: Iterable[Mapping[str, Any]], node_of, self_pos, now: float,
              sharing_on: bool = True) -> List[Dict[str, Any]]:
    """The OpenBots page: each peer heard in the last ``RECENT_S``, with where its
    node advertised it is (``node_of(pubkey)`` -> a nodes row or None), how far
    that is from ``self_pos`` (lat, lon) in km, whether it shares the airtime
    budget with this bot (never while ``sharing_on`` is False: this bot's shared
    budget is 0), and whether it has missed a status (``quiet``)."""
    from .pathresolve import haversine_km

    rows = [r for r in rows if 0 <= now - float(r.get("last_seen") or 0) <= RECENT_S]
    near = {r["pubkey"] for r in _near(rows, now)}
    out = []
    for r in rows:
        d = dict(r)
        node = node_of(r["pubkey"]) or {}
        lat, lon = node.get("lat"), node.get("lon")
        if lat is None or lon is None or (lat == 0 and lon == 0):
            lat = lon = None
        d["lat"], d["lon"] = lat, lon
        d["km"] = (round(haversine_km(self_pos[0], self_pos[1], lat, lon), 1)
                   if lat is not None and self_pos else None)
        d["node_type"] = node.get("type")
        d["sharing"] = sharing_on and r["pubkey"] in near
        d["quiet"] = now - float(r.get("last_seen") or 0) > QUIET_S
        out.append(d)
    return out


class Peers:
    def __init__(self, store):
        self.store = store

    def accept(self, status: Dict[str, Any], me: Optional[str], now: Optional[float] = None
               ) -> bool:
        """Whether a verified status is fresh and not this bot's own."""
        now = time.time() if now is None else now
        if me and status["pubkey"] == str(me).lower():
            return False
        return -MAX_AHEAD_S <= now - status["ts"] <= MAX_AGE_S

    def update(self, status: Dict[str, Any], name: str, hops: Optional[int],
               now: Optional[float] = None) -> None:
        self.store.bot_seen(status, name, hops, time.time() if now is None else now, MAX_PEERS)

    def rows(self) -> List[Dict[str, Any]]:
        return self.store.bot_rows()

    def recent(self, now: Optional[float] = None) -> List[Dict[str, Any]]:
        now = time.time() if now is None else now
        return [r for r in self.rows() if now - r["last_seen"] <= RECENT_S]

    def load(self, now: Optional[float] = None) -> float:
        """The busiest recent neighbour's airtime as a share of its budget."""
        now = time.time() if now is None else now
        shares = [r["airtime_s"] / r["budget_s"] for r in self.rows()
                  if now - r["last_seen"] <= LOAD_WINDOW_S and r["budget_s"]]
        return max(shares, default=0.0)

    def agreed(self, own_mesh_s: float, own_floor: float, now: Optional[float] = None
               ) -> Optional[Agreed]:
        return agreed(self.rows(), own_mesh_s, own_floor, time.time() if now is None else now)

    def share(self, mesh_budget_s: float, now: Optional[float] = None) -> Share:
        return share(self.rows(), mesh_budget_s, time.time() if now is None else now)

    def status_at(self) -> Optional[float]:
        v = self.store.kv_get("openbot_status_at")
        try:
            return float(v) if v is not None else None
        except ValueError:
            return None

    def status_due(self, now: float, *, start: bool = False, busy: bool = False,
                   votes_changed: bool = False) -> bool:
        at = self.status_at()
        if at is None or now < at:
            return True
        since = now - at
        if votes_changed and since >= STATUS_VOTES_MIN_S:
            return True
        if start:
            return since >= STATUS_START_MIN_S
        return since >= STATUS_EVERY_S or (busy and since >= STATUS_BUSY_MIN_S)

    def status_sent(self, now: Optional[float] = None, votes: Optional[str] = None) -> None:
        self.store.kv_set("openbot_status_at", str(time.time() if now is None else now))
        if votes is not None:
            self.store.kv_set("openbot_status_votes", votes)

    def votes_sent(self) -> Optional[str]:
        """The votes in the last status that went out, as ``votes_key`` made them."""
        return self.store.kv_get("openbot_status_votes")


def votes_key(mesh_s: float, floor: float) -> str:
    return "%d,%d" % (int(mesh_s), round(float(floor) * 100))
