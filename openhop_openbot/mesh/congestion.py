"""How busy the channel is, from the frames the radio hears.

Every frame the radio hears is counted by its time on air (mesh/airtime.py).
Their sum over the last ``WINDOW_S``, as a share of that window, is the
channel's utilization. The bot's own transmissions are not heard by its own
radio, but other repeaters' copies of them are, and they count: they are on
the air like anything else.

The busier the channel, the less of its hourly airtime budget the bot uses
(``factor``): all of it at ``UTIL_LOW`` or below, ``floor`` of it at
``UTIL_HIGH`` or above (LoRa collisions climb steeply around there), and a
straight line between. Every OpenBot hearing the same mesh backs off together,
without any messages between them.

Pure: the hub passes a monotonic clock in.
"""

from __future__ import annotations

from collections import deque
from typing import Deque, Tuple

WINDOW_S = 600.0
MIN_SPAN_S = 60.0       # just after start, divide by at least this
UTIL_LOW = 0.10
UTIL_HIGH = 0.30


def curve(util: float, floor: float) -> float:
    """The share of the budget to use at channel utilization ``util``."""
    floor = max(0.0, min(1.0, float(floor)))
    if util <= UTIL_LOW:
        return 1.0
    if util >= UTIL_HIGH:
        return floor
    return 1.0 - (1.0 - floor) * (util - UTIL_LOW) / (UTIL_HIGH - UTIL_LOW)


class ChannelLoad:
    def __init__(self, start: float):
        self.start = float(start)
        self._heard: Deque[Tuple[float, float]] = deque()
        self._sum = 0.0

    def heard(self, airtime_s: float, now: float) -> None:
        """A frame of ``airtime_s`` was on the air at ``now``."""
        a = float(airtime_s)
        if a > 0:
            self._heard.append((now, a))
            self._sum += a

    def _evict(self, now: float) -> None:
        while self._heard and now - self._heard[0][0] > WINDOW_S:
            self._sum -= self._heard.popleft()[1]
        if not self._heard:
            self._sum = 0.0             # no float drift on an idle channel

    def utilization(self, now: float) -> float:
        """Share of the last ``WINDOW_S`` (or of the time running, if shorter) on air."""
        self._evict(now)
        span = max(MIN_SPAN_S, min(WINDOW_S, now - self.start))
        return max(0.0, min(1.0, self._sum / span))

    def factor(self, floor: float, now: float) -> float:
        return curve(self.utilization(now), floor)
