"""Operator notifications: tell the people who run the bot what it noticed.

Off until the operator adds a destination and turns a notification on
(``notify`` in config.json). A destination is a channel slot (hashtag or
private; optionally sent in a region), an admin's DM (picked from the
companion's contacts and kept by public key, since a name can be copied) or a
webhook (services/webhook.py). Destinations marked ``default`` take every
notification that names no destinations of its own; a notification with its
own list (``to``) goes there instead, as a command's ``channels`` replaces
``scope.channels``.

Each notification in ``NOTICES`` has its own switch, destinations, wording,
hourly limit, repeat hold (where it repeats on a timer) and what to do in
quiet hours. It goes out as one message that fits one frame.

Limits, all of which only ever hold a message back:

* ``max_per_hour`` caps frames on the air across everything (a notification to
  three channel or DM destinations is three), because each one costs airtime
  on a shared channel; a notification goes to every mesh destination it may
  use or to none.
* A mesh destination's own ``max_per_hour`` (0 = none) skips that destination
  once it is reached; it never lifts the overall cap.
* A notification's own ``max_per_hour`` (0 = none) counts notifications, so
  senders rotating names that match a ban cannot crowd out the other notices.
* A webhook is off the air: it does not count toward the overall cap, has its
  own (30 an hour unless set), and is sent even if the mesh cap is reached.

Quiet hours are a daily window in the node's timezone when nothing goes on the
air: a notification is held until the window ends (the default), dropped, or
sent anyway, as its ``quiet`` says. Webhooks deliver throughout.
"""

from __future__ import annotations

import re
import time
from collections import deque
from typing import Any, Callable, Deque, Dict, List, Mapping, NamedTuple, Optional, Tuple

from .templates import clamp_bytes


class Notice(NamedTuple):
    id: str
    legacy: str                 # the switch that covered it before; a webhook's "event"
    text: str                   # the shipped wording
    fields: Tuple[str, ...]     # placeholders its wording may use
    every_s: Optional[int] = None   # shipped repeat hold per key; None = not on a timer
    per_hour: int = 0           # shipped hourly limit of its own; 0 = none


HOUR, DAY = 3600, 24 * 3600
_NOTICES = (
    Notice("update_available", "update",
           "OpenBot {latest} is out (running {running}). Update from the plugin page.",
           ("latest", "running")),
    Notice("update_nearby", "update",
           "OpenBot {version} is running nearby ({name}); you're on {running}.",
           ("version", "name", "running")),
    Notice("update_installed", "update",
           "OpenBot {version} installed {how} (SHA-256 verified); restarting.",
           ("version", "how")),
    Notice("update_failed", "problems", "{what} to OpenBot {version} failed: {error}",
           ("what", "version", "error"), 6 * HOUR),
    Notice("started", "started", "OpenBot {version} started on {node}", ("version", "node")),
    Notice("banned", "ignored", "Banned {sender} for now: {reason}", ("sender", "reason"),
           DAY, 2),
    Notice("ignored", "ignored", "Ignored {sender} on {channel}: {reason}",
           ("sender", "channel", "reason"), DAY, 2),
    Notice("channel_found", "channels", "New channel heard nearby: {channel} ({why})",
           ("channel", "why")),
    Notice("config_problems", "problems",
           "{count} new config problem{s} after a save; see the plugin page.",
           ("count", "s"), 6 * HOUR),
    Notice("corescope_failing", "problems", "CoreScope region list failed {count} times: {error}",
           ("count", "error"), 6 * HOUR),
    Notice("tx_failing", "problems",
           "{count} messages failed to send in {minutes} min, last: {error}",
           ("count", "minutes", "error"), 6 * HOUR),
    Notice("airtime_cap", "problems", "{detail}", ("detail",), HOUR),
    Notice("alert_unsent", "problems", "A {event} for {area} was not sent ({reason}).",
           ("event", "area", "reason"), HOUR),
    Notice("alerts_failing", "problems", "NOAA alerts: {count} checks in a row failed",
           ("count",), 6 * HOUR),
    Notice("alerts_clock", "problems",
           "NOAA alerts: this bot's clock is {seconds} s {direction} the National Weather "
           "Service's; check the host's time.", ("seconds", "direction"), 6 * HOUR),
)
NOTICES: Dict[str, Notice] = {n.id: n for n in _NOTICES}
LEGACY_EVENTS = ("update", "ignored", "started", "problems", "channels")

MAX_PER_HOUR = 6
MAX_PER_HOUR_RANGE = (1, 60)
EVERY_S_RANGE = (600, 7 * DAY)      # a repeat hold: 10 minutes to a week
WEBHOOK_PER_HOUR = 30               # per webhook destination, unless it sets its own
QUIET_MODES = ("hold", "drop", "send")
TEXT_MAX = 200
KEYS_MAX = 1000
HELD_MAX = 20
HELD_MAX_AGE_S = DAY

# send(target, text) -> None when queued, else why not
Send = Callable[[Dict[str, Any], str], Optional[str]]

_FIELD_RE = re.compile(r"\{(\w+)\}")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]+")


def is_webhook(t: Mapping[str, Any]) -> bool:
    return t.get("kind") == "webhook"


def target_label(t: Mapping[str, Any]) -> str:
    if is_webhook(t):
        return str(t.get("name") or "webhook")      # never the URL: it is a secret
    if t.get("kind") == "dm":
        return str(t.get("name") or str(t.get("pubkey") or "")[:12] or "admin")
    return str(t.get("channel") or "channel")


def notice_defaults(n: Notice) -> Dict[str, Any]:
    """The shipped settings of one notification (config.default.json holds the same)."""
    out: Dict[str, Any] = {"enabled": False, "to": [], "max_per_hour": n.per_hour,
                           "quiet": "hold", "text": ""}
    if n.every_s is not None:
        out["every_s"] = n.every_s
    return out


def text_problem(notice: str, text: str) -> Optional[str]:
    """Why ``text`` cannot be this notification's wording, or None."""
    n = NOTICES[notice]
    if len(text) > TEXT_MAX:
        return "is longer than %d characters" % TEXT_MAX
    if text.startswith("!"):
        return "starts with !, which other bots read as a command"
    if "@[" in text:
        return "holds @[, a mention"
    unknown = sorted(set(_FIELD_RE.findall(text)) - set(n.fields))
    if unknown:
        return "uses {%s}, which this notification does not have (it has %s)" % (
            unknown[0], ", ".join("{%s}" % f for f in n.fields))
    return None


def _fill(tmpl: str, fields: Mapping[str, Any]) -> str:
    def sub(m: re.Match) -> str:
        if m.group(1) not in fields:
            return ""
        val = _CTRL_RE.sub(" ", str(fields[m.group(1)]))
        return val.replace("{", "(").replace("}", ")").replace("@[", "@(")
    # '@[' once more over the whole line: a value ending in '@' next to a '['
    # in the wording would otherwise make a mention between them
    return " ".join(_FIELD_RE.sub(sub, tmpl).split()).replace("@[", "@(")


def render(notice: str, custom: Any, fields: Optional[Mapping[str, Any]] = None) -> str:
    """The message for ``notice``: the operator's wording, else the shipped one.
    Values are single-line and cannot add a placeholder or a mention (``@[``). Wording that would
    come out starting with ``!`` (a sender's name is the first thing in it)
    falls back to the shipped text, so the bot never sends a command."""
    n = NOTICES[notice]
    f = dict(fields or {})
    if "count" in f and "s" not in f:
        f["s"] = "" if f["count"] == 1 else "s"
    custom = custom.strip() if isinstance(custom, str) else ""
    if custom and text_problem(notice, custom) is None:
        out = _fill(custom, f)
        if out and not out.startswith("!"):
            return clamp_bytes(out)
    return clamp_bytes(_fill(n.text, f))


def _minutes(hhmm: Any) -> Optional[int]:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(hhmm or "").strip())
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        return None
    return int(m.group(1)) * 60 + int(m.group(2))


def _whole(v: Any, lo: int, hi: int, default: int) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi else default


def _target_key(t: Mapping[str, Any]) -> str:
    if is_webhook(t):
        return "w:" + str(t.get("url") or "")
    if t.get("kind") == "dm":
        return "d:" + str(t.get("pubkey") or "").lower()
    return "c:" + str(t.get("channel") or "").lower()


class Notifier:
    def __init__(self, send: Send, clock: Callable[[], float] = time.time,
                 minute_of_day: Optional[Callable[[], int]] = None) -> None:
        self._send = send
        self._clock = clock
        self._minute = minute_of_day or (lambda: time.localtime().tm_hour * 60
                                         + time.localtime().tm_min)
        self.targets: List[Dict[str, Any]] = []
        self.notices: Dict[str, Dict[str, Any]] = {k: notice_defaults(n)
                                                   for k, n in NOTICES.items()}
        self.max_per_hour = MAX_PER_HOUR
        self.quiet_window: Optional[Tuple[int, int]] = None
        self._recent: Deque[float] = deque()        # one entry per frame queued
        self._per_target: Dict[str, Deque[float]] = {}
        self._per_notice: Dict[str, Deque[float]] = {}
        self._per_hold: Dict[str, Deque[float]] = {}    # holds, against the same limit
        self._last: Dict[Tuple[str, str], float] = {}
        self.held: List[Dict[str, Any]] = []        # waiting for quiet hours to end
        self.stats: Dict[str, Dict[str, Any]] = {}
        self.sent = 0
        self.dropped = 0

    def configure(self, cfg: Mapping[str, Any]) -> None:
        """Take the validated ``notify`` block (config.validate cleans it)."""
        cfg = cfg if isinstance(cfg, Mapping) else {}
        self.targets = [dict(t) for t in cfg.get("targets") or [] if isinstance(t, Mapping)]
        raw = cfg.get("notices") if isinstance(cfg.get("notices"), Mapping) else {}
        self.notices = {}
        for k, n in NOTICES.items():
            s, r = notice_defaults(n), raw.get(k)
            r = r if isinstance(r, Mapping) else {}
            s["enabled"] = r.get("enabled") is True
            s["to"] = [str(x) for x in r.get("to") or []] if isinstance(r.get("to"), list) else []
            s["max_per_hour"] = _whole(r.get("max_per_hour"), 0, MAX_PER_HOUR_RANGE[1],
                                       n.per_hour)
            s["quiet"] = r.get("quiet") if r.get("quiet") in QUIET_MODES else "hold"
            s["text"] = r.get("text") if isinstance(r.get("text"), str) else ""
            if n.every_s is not None:
                s["every_s"] = _whole(r.get("every_s"), *EVERY_S_RANGE, n.every_s)
            self.notices[k] = s
        self.max_per_hour = _whole(cfg.get("max_per_hour"), *MAX_PER_HOUR_RANGE, MAX_PER_HOUR)
        q = cfg.get("quiet_hours") if isinstance(cfg.get("quiet_hours"), Mapping) else {}
        start, end = _minutes(q.get("start")), _minutes(q.get("end"))
        on = q.get("enabled") is True and start is not None and end is not None and start != end
        self.quiet_window = (start, end) if on else None        # type: ignore[assignment]

    # ------------------------------------------------------------ routing --

    def targets_for(self, notice: str) -> List[Dict[str, Any]]:
        """Its own destinations if it names any, else the default ones."""
        s = self.notices.get(notice)
        if s is None:
            return []
        if s["to"]:
            return [t for t in self.targets if str(t.get("id") or "") in s["to"]]
        return [t for t in self.targets if t.get("default") is not False]

    def wants(self, notice: str) -> bool:
        s = self.notices.get(notice)
        return bool(s and s["enabled"] and self.targets_for(notice))

    def quiet_now(self) -> bool:
        if self.quiet_window is None:
            return False
        start, end = self.quiet_window
        m = self._minute()
        return start <= m < end if start < end else m >= start or m < end

    # ------------------------------------------------------------ sending --

    def notify(self, notice: str, fields: Optional[Mapping[str, Any]] = None, *,
               key: Optional[str] = None, on_air: bool = True,
               meta: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
        """Send ``notice`` if it is on. Returns ``{"sent": destinations queued,
        "failed": [...], "why": reason if none, "text": the message}``.
        ``on_air`` is False while the bot is turned off: nothing is then held
        for later, and the send refuses the channel and DM copies. ``meta``
        stays with a held notification and comes back from ``flush``, for
        what the caller records only once it has really gone out."""
        s = self.notices.get(notice)
        if s is None or not s["enabled"]:
            return {"sent": 0, "failed": [], "why": "off"}
        targets = self.targets_for(notice)
        if not targets:
            return {"sent": 0, "failed": [], "why": "no targets"}
        now = self._clock()
        k = (notice, key) if key is not None and "every_s" in s else None
        if k is not None and now - self._last.get(k, float("-inf")) < s["every_s"]:
            return {"sent": 0, "failed": [], "why": "repeat"}
        budget = self._per_notice.setdefault(notice, deque())
        while budget and now - budget[0] >= HOUR:
            budget.popleft()
        if s["max_per_hour"] and len(budget) >= s["max_per_hour"]:
            self.dropped += 1
            return {"sent": 0, "failed": [], "why": "%s limit" % notice}
        text = render(notice, s["text"], fields)
        mesh = [t for t in targets if not is_webhook(t)]
        hooks = [t for t in targets if is_webhook(t)]
        why = None
        if mesh and on_air and s["quiet"] != "send" and self.quiet_now():
            if s["quiet"] == "hold" and self._may_hold(notice, s, now):
                self._hold(notice, key, text, now, meta)
                why = "held"
            elif s["quiet"] == "hold":
                self.dropped += 1
                why = "%s limit" % notice
            else:
                why = "quiet hours"
            mesh = []
            if not hooks:
                if why == "held":
                    self._mark(notice, k, budget, now, count=False)
                return {"sent": 0, "failed": [], "why": why, "text": text,
                        "held": why == "held"}
        out = self._deliver(text, now, mesh, hooks, NOTICES[notice].legacy)
        out["text"] = text
        if out["sent"] or why == "held":
            self._mark(notice, k, budget, now, count=bool(out["sent"]))
        if why == "held" and out["sent"]:
            # a webhook has it and it used its slot this hour: the copy that
            # waits is the same notification, not a second one
            self.held[-1]["counted"] = True
        if why and not out["sent"]:
            out["why"] = why
        if why == "held":
            out["held"] = True
        return out

    def _mark(self, notice: str, k: Optional[Tuple[str, str]], budget: Deque[float],
              now: float, *, count: bool) -> None:
        """Start the repeat hold; ``count`` when it was sent, not merely held
        (a held one counts toward its hourly limit when it is released)."""
        if count:
            budget.append(now)
            st = self.stats.setdefault(notice, {"sent": 0, "last": None})
            st["sent"] += 1
            st["last"] = now
        if k is not None:
            self._last[k] = now
            if len(self._last) > KEYS_MAX:
                oldest = sorted(self._last.items(), key=lambda kv: kv[1])[:len(self._last) // 2]
                for old, _ in oldest:
                    del self._last[old]

    def touch(self, notice: str, key: str) -> None:
        """Start ``notice``'s repeat hold for ``key`` without sending it: another
        notification has just said the same thing."""
        if "every_s" in self.notices.get(notice, {}):
            self._last[(notice, key)] = self._clock()

    def test(self, text: str) -> Dict[str, Any]:
        """A test message to every destination, whatever the switches and quiet
        hours say."""
        if not self.targets:
            return {"sent": 0, "failed": [], "why": "no targets"}
        return self._deliver(clamp_bytes(text), self._clock(),
                             [t for t in self.targets if not is_webhook(t)],
                             [t for t in self.targets if is_webhook(t)], "test")

    def _room(self, t: Mapping[str, Any], now: float, default: int) -> Optional[Deque[float]]:
        """The destination's own hourly window, or None when it is full."""
        q = self._per_target.setdefault(_target_key(t), deque())
        while q and now - q[0] >= HOUR:
            q.popleft()
        cap = _whole(t.get("max_per_hour"), 0, MAX_PER_HOUR_RANGE[1], default) or default
        return None if cap and len(q) >= cap else q

    def _deliver(self, text: str, now: float, mesh: List[Dict[str, Any]],
                 hooks: List[Dict[str, Any]], event: str) -> Dict[str, Any]:
        sent, failed, frames = 0, [], 0
        open_mesh = []
        for t in mesh:
            q = self._room(t, now, 0)
            if q is None:
                failed.append("%s: its hourly limit" % target_label(t))
            else:
                open_mesh.append((t, q))
        while self._recent and now - self._recent[0] >= HOUR:
            self._recent.popleft()
        capped = bool(open_mesh) and len(self._recent) + len(open_mesh) > self.max_per_hour
        if capped:
            self.dropped += 1
            open_mesh = []
        for t, q in open_mesh:
            why = self._send(t, text)
            if why is None:
                sent += 1
                frames += 1
                q.append(now)
            else:
                failed.append("%s: %s" % (target_label(t), why))
        for t in hooks:
            q = self._room(t, now, WEBHOOK_PER_HOUR)
            if q is None:
                failed.append("%s: webhook hourly cap" % target_label(t))
                continue
            why = self._send(dict(t, event=event), text)
            if why is None:
                sent += 1
                q.append(now)
            else:
                failed.append("%s: %s" % (target_label(t), why))
        if frames:
            self._recent.extend([now] * frames)
        if sent:
            self.sent += 1
        out: Dict[str, Any] = {"sent": sent, "failed": failed, "capped": capped}
        if not sent:
            out["why"] = "hourly cap" if capped and not failed else \
                "; ".join(failed) or "not sent"
        return out

    # -------------------------------------------------------- quiet hours --

    def _may_hold(self, notice: str, s: Mapping[str, Any], now: float) -> bool:
        """A notification's hourly limit also covers how many are held, so
        senders rotating names cannot fill the list through the night."""
        q = self._per_hold.setdefault(notice, deque())
        while q and now - q[0] >= HOUR:
            q.popleft()
        if s["max_per_hour"] and len(q) >= s["max_per_hour"]:
            return False
        q.append(now)
        return True

    def _hold(self, notice: str, key: Optional[str], text: str, now: float,
              meta: Optional[Mapping[str, str]] = None) -> None:
        # One per notification and key, the newest: also when there is no key,
        # so release checks or restarts through a long window do not pile up.
        entry = {"notice": notice, "key": key, "text": text, "at": now, "counted": False,
                 "meta": dict(meta or {})}
        self.held = [h for h in self.held if (h["notice"], h.get("key")) != (notice, key)]
        self.held.append(entry)
        while len(self.held) > HELD_MAX:
            # Full: the oldest of whichever notification holds the most goes,
            # so a flood of one kind drops its own and not the others.
            counts: Dict[str, int] = {}
            for h in self.held:
                counts[h["notice"]] = counts.get(h["notice"], 0) + 1
            most = max(counts, key=lambda k: counts[k])
            del self.held[next(i for i, h in enumerate(self.held) if h["notice"] == most)]
            self.dropped += 1

    def restore(self, held: Any) -> None:
        """Held notifications from before a restart (the hub saves ``held``)."""
        ok = []
        for h in held if isinstance(held, list) else []:
            if isinstance(h, Mapping) and h.get("notice") in NOTICES \
                    and isinstance(h.get("text"), str) \
                    and isinstance(h.get("at"), (int, float)) and not isinstance(h["at"], bool):
                key, meta = h.get("key"), h.get("meta")
                ok.append({"notice": h["notice"], "key": key if isinstance(key, str) else None,
                           "text": clamp_bytes(h["text"]), "at": float(h["at"]),
                           "counted": h.get("counted") is True,
                           "meta": dict(meta) if isinstance(meta, Mapping) and all(
                               isinstance(k, str) and isinstance(v, str)
                               for k, v in meta.items()) else {}})
        self.held = ok[-HELD_MAX:]

    def flush(self, max_frames: Optional[int] = None
              ) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
        """Once quiet hours are over, send what was held to its channel and DM
        destinations (webhooks got it at the time), at most ``max_frames``
        frames a call (one notification always goes): the send queue takes a
        few a minute and drops what waits too long. One that cannot go yet
        waits without holding up the others: its notification or every one of
        its destinations is at its hourly limit, or the send was refused (the
        radio is not ready). Once the overall cap refuses one, it and the rest
        wait for the next call. Returns ``[(held entry, result)]`` for those
        that went."""
        if not self.held or self.quiet_now():
            return []
        now = self._clock()
        frames = 0
        done: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
        keep: List[Dict[str, Any]] = []
        for i, h in enumerate(self.held):
            s = self.notices[h["notice"]]
            if now - h["at"] > HELD_MAX_AGE_S or not s["enabled"]:
                continue
            mesh = [t for t in self.targets_for(h["notice"]) if not is_webhook(t)]
            if not mesh:
                continue
            budget = self._per_notice.setdefault(h["notice"], deque())
            while budget and now - budget[0] >= HOUR:
                budget.popleft()
            counted = h.get("counted") is True
            if not counted and s["max_per_hour"] and len(budget) >= s["max_per_hour"]:
                keep.append(h)
                continue
            if max_frames is not None and frames and frames + len(mesh) > max_frames:
                keep.extend(self.held[i:])
                break
            out = self._deliver(h["text"], now, mesh, [], NOTICES[h["notice"]].legacy)
            if not out["sent"] and out["capped"]:
                self.dropped -= 1               # not dropped: it is still held
                keep.extend(self.held[i:])
                break
            if not out["sent"]:
                keep.append(h)                  # could not go now: tried again next call
                continue
            frames += out["sent"]
            if h.get("key") is not None and "every_s" in s:
                self._last[(h["notice"], h["key"])] = now   # the repeat hold runs from here
            if out["sent"] and not counted:
                budget.append(now)
                st = self.stats.setdefault(h["notice"], {"sent": 0, "last": None})
                st["sent"] += 1
                st["last"] = now
            done.append((h, out))
        self.held = keep
        return done
