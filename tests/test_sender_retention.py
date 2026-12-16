"""2.15.0: privacy.usage_sender_days clears requester names on usage and nudge
rows after N days; the rows (and the charts' counts) stay."""

import json
import time

import pytest

from openhop_openbot.config import validate
from openhop_openbot.engine.usage import parse_window, summarize
from openhop_openbot.hub import Hub
from openhop_openbot.store import Store

DAY = 86400


def use(s, ts, sender="bob", cmd="ping"):
    s.record_usage(ts=ts, cmd_id=cmd, outcome="answered", reason=None, channel="#bot",
                   region=None, sender=sender)


def senders(s):
    return [r["sender"] for r in s._q("SELECT sender FROM usage ORDER BY ts")]


def nudge_senders(s):
    return [r["sender"] for r in s._q("SELECT sender FROM nudges ORDER BY ts")]


def test_names_older_than_the_setting_are_cleared_and_rows_kept():
    s, now = Store(), time.time()
    use(s, now - 10 * DAY, "old")
    use(s, now - 2 * DAY, "new")
    s.set_sender_retention(7)
    assert senders(s) == ["", "new"]
    s.set_sender_retention(1)
    assert senders(s) == ["", ""]


def test_default_keeps_names_for_the_whole_usage_history():
    s, now = Store(), time.time()
    use(s, now - 300 * DAY, "old")
    s.prune()
    assert s.sender_retention_days == 366 and senders(s) == ["old"]


def test_zero_keeps_no_names_even_for_new_requests():
    s, now = Store(), time.time()
    use(s, now, "before")
    s.set_sender_retention(0)
    use(s, now, "after")
    assert senders(s) == ["", ""]


def test_prune_clears_names_as_they_age():
    s, now = Store(), time.time()
    s.set_sender_retention(7)
    use(s, now - 6 * DAY, "bob")
    s.prune(int(now))
    assert senders(s) == ["bob"]
    s.prune(int(now + 2 * DAY))
    assert senders(s) == [""]


def test_nudge_names_stay_as_long_as_the_nudge_window_needs_them():
    s, now = Store(), time.time()
    s.take_nudge("bot", "bob", 1, 6, 48 * 3600, now=now - 30 * 3600)
    s.set_sender_retention(0, nudge_keep_s=48 * 3600)
    assert nudge_senders(s) == ["bob"]
    assert s.take_nudge("bot", "bob", 1, 6, 48 * 3600, now=now) is None   # cap still holds
    s.set_sender_retention(0, nudge_keep_s=24 * 3600)
    assert nudge_senders(s) == [""]


def test_cleared_names_do_not_show_as_a_requester():
    now = time.time()
    rows = [{"ts": now - 60, "cmd_id": "ping", "outcome": "answered", "reason": None,
             "channel": "#bot", "region": None, "sender": s} for s in ("", "", "bob")]
    window = parse_window({"range": "24h"}, now, "UTC")
    out = summarize(rows, window, "UTC", [])
    assert out["requesters"] == [{"name": "bob", "requests": 1}]
    assert out["totals"]["requests"] == 3


@pytest.mark.parametrize("days, want, bad", [
    (None, 366, False), (0, 0, False), (7, 7, False), (366, 366, False),
    (367, 366, True), (-1, 366, True), (7.5, 366, True), ("x", 366, True),
])
def test_config(days, want, bad):
    p = {} if days is None else {"usage_sender_days": days}
    cfg, problems = validate({"privacy": p})
    assert cfg["privacy"]["usage_sender_days"] == want
    assert bool([x for x in problems if "usage_sender_days" in x]) == bad


def test_the_hub_applies_the_setting_and_the_longest_nudge_window(tmp_path):
    cfg = {"privacy": {"usage_sender_days": 7},
           "nudges": [{"channel": "#a", "text": "hi", "window_h": 12},
                      {"channel": "#b", "text": "hi", "window_h": 48}]}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    h = Hub(tmp_path / "config.json", tmp_path)
    assert h.store.sender_retention_days == 7
    assert h.store._nudge_keep_s == 48 * 3600
