"""Other OpenBots, known from their signed status on #openbot (mesh/beacon.py).

A status counts only when its signature verifies against the key inside it,
its time is within the last day (and not ahead), and it isn't this bot's own.
The name shown is the one in that key's advert, when the radio heard one.

OpenBots within ``SHARE_MAX_HOPS`` also share one hourly airtime budget
(``limits.mesh_bot_airtime_s_per_hour``): each is guaranteed an equal share and
may borrow what the others left unused, as their last status reported it. A
status older than ``SHARE_FRESH_S`` counts as that bot having used its whole
share, so stale news makes this bot more careful, never greedier.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional

CHANNEL = "#openbot"
STATUS_EVERY_S = 6 * 3600.0
STATUS_START_MIN_S = 3600.0     # a restart sends one only if the last is older
STATUS_BUSY_MIN_S = 3600.0      # nor more than hourly when this bot is busy
BUSY_SHARE = 0.5                # "busy": over half the hourly airtime budget
LOAD_WINDOW_S = 3 * 3600.0      # neighbours' load counts this long
MAX_AGE_S = 86400.0
MAX_AHEAD_S = 600.0
RECENT_S = 7 * 86400.0
MAX_PEERS = 500
SHARE_MAX_HOPS = 3              # further OpenBots don't compete for the same air
# a peer shares the budget until it misses a status: a quiet one sends every 6 h
SHARE_WINDOW_S = STATUS_EVERY_S + 1800.0
SHARE_FRESH_S = 90 * 60.0       # its reported airtime is trusted this long


@dataclass(frozen=True)
class Share:
    peers: int                  # OpenBots sharing the budget with this one
    fair_s: float               # the mesh budget / (peers + 1)
    borrowable_s: float         # the mesh budget less what the peers used


def share(rows: Iterable[Mapping[str, Any]], mesh_budget_s: float, now: float) -> Share:
    """This bot's part of the mesh-wide bot budget, from the peers' statuses."""
    near = [r for r in rows
            if r.get("active") and r.get("hops") is not None
            and int(r["hops"]) <= SHARE_MAX_HOPS
            and 0 <= now - float(r.get("last_seen") or 0) <= SHARE_WINDOW_S]
    mesh = max(0.0, float(mesh_budget_s))
    fair = mesh / (len(near) + 1)
    used = sum(float(r.get("airtime_s") or 0.0)
               if now - float(r["last_seen"]) <= SHARE_FRESH_S else fair
               for r in near)
    return Share(len(near), fair, max(0.0, mesh - used))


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

    def share(self, mesh_budget_s: float, now: Optional[float] = None) -> Share:
        return share(self.rows(), mesh_budget_s, time.time() if now is None else now)

    def status_at(self) -> Optional[float]:
        v = self.store.kv_get("openbot_status_at")
        try:
            return float(v) if v is not None else None
        except ValueError:
            return None

    def status_due(self, now: float, *, start: bool = False, busy: bool = False) -> bool:
        at = self.status_at()
        if at is None or now < at:
            return True
        since = now - at
        if start:
            return since >= STATUS_START_MIN_S
        return since >= STATUS_EVERY_S or (busy and since >= STATUS_BUSY_MIN_S)

    def status_sent(self, now: Optional[float] = None) -> None:
        self.store.kv_set("openbot_status_at", str(time.time() if now is None else now))
