"""Transmit etiquette: whether a queued frame may go out now.

The air is shared, so three rules apply just before each send (TxQueue asks):

* **Yield.** A channel reply that another node already answered (it posted
  ``@[name]`` for the same requester on the same channel after the request) is
  dropped. Only commands whose answer is the same from any bot yield; replies
  that yield are also held back a little per hop, so the bot nearest the
  requester answers first.
* **Quiet air.** Nothing goes out until nothing has been heard for ``quiet_s``,
  but a job never waits more than ``quiet_max_s`` for that, so a busy mesh
  can't silence the bot.
* **Airtime budget.** Seconds on air in the last hour, from every frame the bot
  sent (loaded from ``tx_log`` at start, so a restart doesn't reset it). A frame
  that would take it past ``budget()`` is dropped, not delayed: a late reply is
  no use.

``budget()`` is the configured ``tx_airtime_s_per_hour``, limited by this bot's
part of the budget OpenBots within 10 hops share (``set_share``, engine/peers.py:
its fair share, or more if the others left some unused), times the congestion
factor (mesh/congestion.py: less when the channel is busy)::

    min(own cap, max(fair share, borrowable)) x congestion factor

Pure: the hub tells it what the radio heard and what was sent, and passes the
clocks in (monotonic for quiet air and answers, wall clock for the budget).
"""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass
from typing import (
    TYPE_CHECKING, Any, Callable, Deque, Dict, Iterable, List, Mapping, Optional, Tuple,
)

if TYPE_CHECKING:
    from ..engine.peers import Agreed, Share

# config key -> (default, lowest, highest)
LIMITS: Dict[str, Tuple[float, float, float]] = {
    "quiet_s": (2.0, 0, 30),
    "quiet_max_s": (15.0, 0, 60),
    "yield_hop_s": (2.0, 0, 30),
    "yield_jitter_s": (2.0, 0, 30),
    "tx_airtime_s_per_hour": (36.0, 1, 3600),   # 1% duty cycle
    "mesh_bot_airtime_s_per_hour": (120.0, 0, 3600),  # shared by nearby OpenBots; 0 = off
    "congestion_floor": (0.0, 0, 1),            # budget left on a congested mesh: none
}
YIELD_MAX_HOPS = 6          # unknown hops count as this many
ANSWER_KEEP_S = 120.0
HOUR_S = 3600.0
UNKNOWN_AIRTIME_S = 1.0     # radio settings not known yet

# Commands whose answer depends on this bot (where it is, what it counted):
# another bot's answer is not the same answer, so they don't yield by default.
OWN_VIEW = frozenset({"path", "ping", "me", "region", "about", "stats", "channel",
                      "version", "openbots", "airtime"})

_MENTION = re.compile(r"@\[([^\[\]]*)\]")


def mentions(text: Any) -> List[str]:
    """The names in MeshCore's ``@[name]`` mentions, in order."""
    return [m.strip() for m in _MENTION.findall(str(text or "")) if m.strip()]


def name_key(name: Any) -> str:
    return " ".join(str(name or "").split()).casefold()


def command_yields(cmd: Mapping[str, Any]) -> bool:
    """A command's ``yield``, or the default for its id."""
    v = cmd.get("yield")
    if isinstance(v, bool):
        return v
    return str(cmd.get("id") or "") not in OWN_VIEW


@dataclass(frozen=True)
class Verdict:
    action: str             # send | wait | drop
    wait_s: float = 0.0
    reason: str = ""


SEND = Verdict("send")


class Etiquette:
    def __init__(self, cost: Optional[Callable[[Any], Optional[float]]] = None,
                 congestion: Optional[Callable[[], Tuple[float, float]]] = None):
        # job -> its airtime in seconds, None when the radio is not known
        self.cost = cost or (lambda job: None)
        # () -> (budget factor, channel utilization), mesh/congestion.py
        self.congestion = congestion
        self.quiet_s = self.quiet_max_s = self.yield_hop_s = self.yield_jitter_s = 0.0
        self.tx_airtime_s_per_hour = self.mesh_bot_airtime_s_per_hour = 0.0
        self.congestion_floor = 0.0
        self.share: Optional["Share"] = None
        self.agreed: Optional["Agreed"] = None
        self.configure({})
        self._last_heard: Optional[float] = None
        self._answers: Dict[Tuple[int, str], Tuple[float, str]] = {}
        self._spent: Deque[Tuple[float, float]] = deque()
        self.yielded = 0
        self.capped = 0
        self.quiet_waits = 0
        self.load_factor = 1.0          # set_load: nearby OpenBots' airtime use

    def configure(self, limits: Mapping[str, Any]) -> None:
        for key, (default, lo, hi) in LIMITS.items():
            v = (limits or {}).get(key)
            ok = isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi
            setattr(self, key, float(v) if ok else default)
        self.agreed = None                  # the hub works it out again from the new votes

    def set_load(self, ratio: float) -> None:
        """Nearby OpenBots' busiest airtime use as a share of their budget
        (their signed status, mesh/beacon.py). Past half, this bot waits up to
        twice as long for quiet air and before a yielding reply."""
        try:
            r = float(ratio)
        except (TypeError, ValueError):
            r = 0.0
        self.load_factor = 1.0 + max(0.0, min(1.0, (r - 0.5) / 0.5))

    # --------------------------------------------------------- the budget

    def set_agreed(self, agreed: Optional["Agreed"]) -> None:
        """The shared budget and floor nearby OpenBots voted for (engine/peers.py);
        None: this bot's own settings."""
        self.agreed = agreed

    def mesh_s(self) -> float:
        """The shared budget in force; 0 when this bot doesn't share."""
        if self.mesh_bot_airtime_s_per_hour <= 0:
            return 0.0
        return self.agreed.mesh_s if self.agreed is not None else self.mesh_bot_airtime_s_per_hour

    def floor(self) -> float:
        """The busy-mesh floor in force."""
        return self.agreed.floor if self.agreed is not None else self.congestion_floor

    def set_share(self, share: Optional["Share"]) -> None:
        """This bot's part of the shared budget; None when no peers are known."""
        self.share = share

    def congestion_now(self) -> Tuple[float, float]:
        """(budget factor, channel utilization); (1, 0) without a congestion hook."""
        if self.congestion is None:
            return 1.0, 0.0
        try:
            factor, util = self.congestion()
            return max(0.0, min(1.0, float(factor))), max(0.0, min(1.0, float(util)))
        except Exception:
            return 1.0, 0.0

    def fair_share(self) -> Optional[float]:
        """This bot's guaranteed part of the shared budget, None when sharing is off."""
        mesh = self.mesh_s()
        if mesh <= 0:
            return None
        return self.share.fair_s if self.share is not None and self.share.peers else mesh

    def budget(self) -> float:
        """Seconds on air allowed in the last hour, right now."""
        own = self.tx_airtime_s_per_hour
        fair = self.fair_share()
        if fair is not None:
            s = self.share
            borrowable = s.borrowable_s if s is not None and s.peers else fair
            own = min(own, max(fair, borrowable))
        return own * self.congestion_now()[0]

    # --------------------------------------------------------- what we hear

    def heard(self, now: float) -> None:
        """A frame from someone else was on the air."""
        self._last_heard = now

    def answered(self, channel_idx: Optional[int], name: str, poster: str, now: float) -> None:
        """``poster`` mentioned ``@[name]`` on channel ``channel_idx``."""
        if channel_idx is None or not name_key(name):
            return
        self._answers[(channel_idx, name_key(name))] = (now, poster)
        if len(self._answers) > 256:
            self._answers = {k: v for k, v in self._answers.items()
                             if now - v[0] <= ANSWER_KEEP_S}

    # --------------------------------------------------------- what we send

    def spend(self, airtime_s: Optional[float], at: float) -> None:
        self._spent.append((at, UNKNOWN_AIRTIME_S if airtime_s is None else float(airtime_s)))

    def load_spent(self, rows: Iterable[Tuple[float, Optional[float]]]) -> None:
        for at, airtime_s in sorted(rows, key=lambda r: r[0]):
            self.spend(airtime_s, at)

    def used(self, at: float) -> float:
        while self._spent and at - self._spent[0][0] >= HOUR_S:
            self._spent.popleft()
        return sum(a for t, a in self._spent if t <= at)

    def reply_delay(self, hops: Optional[int], rnd: float) -> float:
        """How long a yielding reply waits: per hop, plus ``rnd`` (0-1) of the jitter."""
        n = YIELD_MAX_HOPS if hops is None else min(max(int(hops), 0), YIELD_MAX_HOPS)
        return (n * self.yield_hop_s + rnd * self.yield_jitter_s) * self.load_factor

    # --------------------------------------------------------------- verdict

    def clear(self, job: Any, now: float, wall: float) -> Verdict:
        yt = getattr(job, "yield_to", None)
        if yt is not None:
            ans = self._answers.get((yt[0], name_key(yt[1])))
            if ans is not None and ans[0] >= job.asked_at and now - ans[0] <= ANSWER_KEEP_S:
                self.yielded += 1
                return Verdict("drop", reason="answered by %s" % ans[1])
        quiet = self.quiet_s * self.load_factor
        if quiet > 0 and self._last_heard is not None:
            since = now - self._last_heard
            if since < quiet:
                if job.quiet_since is None:
                    job.quiet_since = now
                    self.quiet_waits += 1
                if now - job.quiet_since < self.quiet_max_s:
                    return Verdict("wait", wait_s=quiet - since)
        cost = self.cost(job)
        cost = UNKNOWN_AIRTIME_S if cost is None else cost
        if self.used(wall) + cost > self.budget():
            self.capped += 1
            return Verdict("drop", reason="airtime cap")
        return SEND
