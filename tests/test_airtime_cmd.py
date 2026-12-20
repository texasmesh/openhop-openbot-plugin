"""!airtime and the airtime part of !stats: what this bot spent on air."""

import copy
import json
import re
import time
from pathlib import Path

import pytest

from openhop_openbot.config import defaults, load, validate
from openhop_openbot.engine.bot import Engine, Request
from openhop_openbot.hub import Hub
from openhop_openbot.mesh.etiquette import OWN_VIEW, command_yields
from openhop_openbot.store import Store

from .helpers import chan_hash
from .test_hub import FakeClient, deliver

ROOT = Path(__file__).parent.parent
NOW = 1_800_000_000.0


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch):
    """The wall clock stands still, so which sends fall in the hour and the day
    never depends on when or how slowly the test runs."""
    monkeypatch.setattr(time, "time", lambda: NOW)


def make(limits=None, **node):
    cfg = copy.deepcopy(defaults())
    for c in cfg["commands"]:
        c["enabled"] = True
    cfg["limits"]["user_cooldown_s"] = 0
    cfg["limits"].update(limits or {})
    cfg, problems = validate(cfg)
    assert not problems
    store = Store(":memory:")
    return Engine(cfg, store, node={"name": "openbot", **node}), store


def req(text="!airtime", **kw):
    base = dict(sender="bob", text=text, channel="#bot", channel_idx=1, region="*",
                hops_n=2, hops=["a1b2", "c3d4"], hash_size=2, snr=6.5)
    base.update(kw)
    return Request(**base)


def sent(store, airtime_ms, ago_s=60, outcome="sent"):
    store.record_tx(kind="reply", channel="#bot", nbytes=40, airtime_ms=airtime_ms,
                    outcome=outcome, ts=NOW - ago_s)


def test_airtime_reports_the_hour_against_the_budget_and_the_day():
    eng, store = make(airtime_budget_s=18.0)
    sent(store, 3000.0)
    sent(store, 1200.0, ago_s=1800)
    sent(store, 34000.0, ago_s=7200)             # outside the hour, inside the day
    sent(store, 50000.0, ago_s=90000)            # older than a day
    assert eng.handle(req()).reply == \
        "airtime 4.2s of 18s this hour (23%), 38.2s in 24h"


def test_airtime_without_a_live_budget_uses_the_configured_cap():
    eng, store = make(limits={"tx_airtime_s_per_hour": 36})
    sent(store, 9000.0)
    assert eng.handle(req()).reply == "airtime 9.0s of 36s this hour (25%), 9.0s in 24h"


def test_airtime_counts_only_what_was_sent():
    eng, store = make(airtime_budget_s=36.0)
    sent(store, 2000.0)
    sent(store, 5000.0, outcome="dropped")
    sent(store, 5000.0, outcome="failed")
    assert eng.handle(req()).reply == "airtime 2.0s of 36s this hour (6%), 2.0s in 24h"


def test_airtime_with_unknown_radio_settings_is_marked_approximate():
    # no estimate was possible: each counts 1 s, as the budget counts it
    eng, store = make(airtime_budget_s=36.0)
    sent(store, None)
    sent(store, None, ago_s=7200)
    assert eng.handle(req()).reply == "airtime ~1.0s of 36s this hour (3%), ~2.0s in 24h"


def test_airtime_with_nothing_sent_and_long_totals():
    eng, store = make(airtime_budget_s=0.0)      # a congested mesh can leave no budget
    assert eng.handle(req()).reply == "airtime 0.0s of 0s this hour, 0.0s in 24h"
    sent(store, 125000.0, ago_s=7200)
    assert eng.handle(req(sender="al")).reply == \
        "airtime 0.0s of 0s this hour, 2m05s in 24h"


def test_stats_includes_the_hours_airtime():
    eng, store = make(airtime_budget_s=36.0)
    sent(store, 4200.0)
    assert eng.handle(req("!stats")).reply == \
        "0 nodes / 0 repeaters / 0 msgs 24h / airtime 4.2s of 36s 1h"


def test_airtime_ships_off_and_does_not_yield():
    for cfg in (defaults(), json.loads((ROOT / "openhop-plugin.json").read_text())
                ["config"]["defaults"]):
        (cmd,) = [c for c in cfg["commands"] if c["id"] == "airtime"]
        assert cmd["enabled"] is False
        assert cmd["trigger"] == "!airtime" and cmd["reply"] == "{airtime}"
    assert command_yields({"id": "airtime"}) is False


def test_configs_from_before_2_4_get_airtime_off(tmp_path):
    for i, raw in enumerate(({"node": {"name": "N0CALL"}},                        # no list
                             {"commands": [{"id": "ping", "trigger": "!ping",     # pre-2.0
                                            "reply": "pong"}]})):
        p = tmp_path / ("config%d.json" % i)
        p.write_text(json.dumps(raw))
        (cmd,) = [c for c in load(p)[0]["commands"] if c["id"] == "airtime"]
        assert cmd["enabled"] is False


# ------------------------------------------------------------------ hub ----

@pytest.fixture
def hub(tmp_path):
    cfg = copy.deepcopy(defaults())
    for c in cfg["commands"]:
        c["enabled"] = True
    cfg["limits"].update(user_cooldown_s=0, tx_airtime_s_per_hour=20)
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    h = Hub(tmp_path / "config.json", tmp_path)
    h.client = FakeClient()
    h.slots = {1: {"name": "#bot", "ok": True}}
    h.correlator.channel_hashes[1] = chan_hash("#bot")
    h.node.update(name="openbot", self_pos=(39.8, -105.2))
    h._rand = lambda: 0.5
    return h


async def test_the_hub_answers_with_the_budget_in_force(hub):
    hub.etiquette.spend(5.0, NOW - 60)
    hub.store.record_tx(kind="reply", channel="#bot", nbytes=40, airtime_ms=5000.0,
                        outcome="sent", ts=NOW - 60)
    await deliver(hub, "bob: !airtime")
    (job,) = list(hub.tx._jobs)
    assert job.text == "airtime 5.0s of 20s this hour (25%), 5.0s in 24h"
    assert job.yield_to is None                  # this bot's own figure: no yielding


async def test_an_announcement_shows_the_budget_in_force(hub):
    # no command has been answered yet, and a busy mesh has halved the budget
    hub.etiquette.congestion = lambda: (0.5, 0.4)
    hub.store.record_tx(kind="reply", channel="#bot", nbytes=40, airtime_ms=5000.0,
                        outcome="sent", ts=NOW - 60)
    assert await hub._announce({"id": "a", "channel": "#bot", "text": "{airtime}"})
    (job,) = list(hub.tx._jobs)
    assert job.text == "airtime 5.0s of 10s this hour (50%), 5.0s in 24h"


async def test_the_airtime_reply_is_dropped_at_the_cap(hub):
    hub.etiquette.spend(20.0, NOW - 60)          # the hour's budget is used up
    await deliver(hub, "bob: !airtime")
    (job,) = list(hub.tx._jobs)
    quiet = hub.etiquette._last_heard + 60       # long after the last frame heard
    v = hub.etiquette.clear(job, quiet, NOW)
    assert v.action == "drop" and v.reason == "airtime cap"


def test_the_page_lists_the_same_non_yielding_commands_as_the_bot():
    src = (ROOT / "ui" / "js" / "core.js").read_text()
    (ids,) = re.findall(r"const OWN_VIEW = new Set\(\[(.*?)\]\)", src)
    assert set(re.findall(r"'([^']+)'", ids)) == set(OWN_VIEW)
