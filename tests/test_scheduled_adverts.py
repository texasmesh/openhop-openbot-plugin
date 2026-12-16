"""2.15.0: the bot advertises itself on a schedule (adverts.mode, adverts.interval_h)."""

import json

import pytest

from openhop_openbot.config import validate
from openhop_openbot.hub import ADVERT_RETRY_S, Hub

from .test_hub import FakeClient

H = 3600.0
T0 = 1_800_000_000.0


class AdvertClient(FakeClient):
    def __init__(self, ok=True):
        super().__init__()
        self.adverts, self.ok = [], ok

    async def send_self_advert(self, *, flood=True):
        self.adverts.append(flood)
        return self.ok


def make(tmp_path, adverts=None, **cfg):
    if adverts is not None:
        cfg["adverts"] = adverts
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    h = Hub(tmp_path / "config.json", tmp_path)
    h.client = AdvertClient()
    h.node.update(name="openbot")
    return h


async def test_default_is_a_flood_advert_at_start_then_every_24_hours(tmp_path):
    h = make(tmp_path)
    assert h.cfg["adverts"] == {"mode": "flood", "interval_h": 24}
    assert await h._scheduled_advert(T0) is True
    assert h.client.adverts == [True]
    assert await h._scheduled_advert(T0 + 23.9 * H) is False
    assert await h._scheduled_advert(T0 + 24 * H) is True
    assert h.client.adverts == [True, True]


async def test_interval_counts_from_the_last_advert(tmp_path, monkeypatch):
    clock = [T0]
    monkeypatch.setattr("openhop_openbot.hub.time.time", lambda: clock[0])
    h = make(tmp_path, {"mode": "flood", "interval_h": 6})
    assert await h._scheduled_advert(T0)
    clock[0] = T0 + 5.9 * H
    assert not await h._scheduled_advert(clock[0])
    clock[0] = T0 + 6 * H
    assert await h._scheduled_advert(clock[0])
    assert h.client.adverts == [True, True]


async def test_a_restart_does_not_send_an_extra_advert(tmp_path, monkeypatch):
    monkeypatch.setattr("openhop_openbot.hub.time.time", lambda: T0)
    h = make(tmp_path)
    assert await h._scheduled_advert(T0)
    h.store.close()
    again = Hub(tmp_path / "config.json", tmp_path)
    again.client = AdvertClient()
    assert not await again._scheduled_advert(T0 + 60)
    assert again.client.adverts == []


async def test_off_and_turned_off_send_nothing(tmp_path):
    h = make(tmp_path, {"mode": "off", "interval_h": 24})
    assert not await h._scheduled_advert(T0)
    p = tmp_path / "b"
    p.mkdir()
    h = make(p, {"mode": "flood", "interval_h": 24}, active=False)
    assert not await h._scheduled_advert(T0)
    assert h.client.adverts == []


async def test_zero_hop_and_a_manual_flood_restart_its_timer(tmp_path, monkeypatch):
    clock = [T0]
    monkeypatch.setattr("openhop_openbot.hub.time.time", lambda: clock[0])
    h = make(tmp_path, {"mode": "zero_hop", "interval_h": 12})
    assert await h.execute("advert", {"flood": True}) == {"sent": True, "flood": True}
    clock[0] = T0 + 11 * H
    assert not await h._scheduled_advert(clock[0])          # the flood reached neighbours
    clock[0] = T0 + 12 * H
    assert await h._scheduled_advert(clock[0])
    assert h.client.adverts == [True, False]


async def test_a_manual_zero_hop_advert_does_not_delay_a_flood_schedule(tmp_path, monkeypatch):
    monkeypatch.setattr("openhop_openbot.hub.time.time", lambda: T0)
    h = make(tmp_path)
    await h.execute("advert", {"flood": False})
    assert await h._scheduled_advert(T0 + 1)
    assert h.client.adverts == [False, True]


async def test_a_refused_advert_is_retried_later(tmp_path):
    h = make(tmp_path)
    h.client.ok = False
    assert not await h._scheduled_advert(T0)
    assert not await h._scheduled_advert(T0 + 60)
    h.client.ok = True
    assert await h._scheduled_advert(T0 + ADVERT_RETRY_S)
    assert h.client.adverts == [True, True]


async def test_no_advert_past_the_airtime_budget(tmp_path):
    h = make(tmp_path)
    h.etiquette.spend(h.etiquette.budget(), T0 - 10)
    assert not await h._scheduled_advert(T0)
    assert h.client.adverts == []


async def test_not_while_the_companion_is_away(tmp_path):
    h = make(tmp_path)
    h.client.is_connected = lambda: False
    assert not await h._scheduled_advert(T0)


@pytest.mark.parametrize("adverts, want, bad", [
    ({}, {"mode": "flood", "interval_h": 24}, False),
    ({"mode": "zero_hop", "interval_h": 6}, {"mode": "zero_hop", "interval_h": 6}, False),
    ({"mode": "off", "interval_h": 168}, {"mode": "off", "interval_h": 168}, False),
    ({"mode": "loud"}, {"mode": "flood", "interval_h": 24}, True),
    ({"interval_h": 5}, {"mode": "flood", "interval_h": 24}, True),
    ({"interval_h": 169}, {"mode": "flood", "interval_h": 24}, True),
    ({"mode": ["flood"]}, {"mode": "flood", "interval_h": 24}, True),
    ("nope", {"mode": "flood", "interval_h": 24}, True),
])
def test_config(adverts, want, bad):
    cfg, problems = validate({"adverts": adverts})
    assert cfg["adverts"] == want
    assert bool([p for p in problems if "adverts" in p]) == bad


async def test_an_upgraded_bot_counts_its_last_logged_advert(tmp_path):
    h = make(tmp_path)
    h.store.record_tx(kind="advert", channel="", nbytes=110, airtime_ms=None, outcome="sent")
    import time as _t
    now = _t.time()
    assert not await h._scheduled_advert(now + 60)          # sent within the last 24 h
    assert await h._scheduled_advert(now + 24 * H + 60)
    assert h.client.adverts == [True]


async def test_after_2_15_a_zero_hop_advert_does_not_stand_in_for_a_flood(tmp_path):
    h = make(tmp_path)
    h.store.record_tx(kind="advert", channel="", nbytes=110, airtime_ms=None, outcome="sent")
    await h.execute("advert", {"flood": False})            # writes advert_last only
    assert await h._scheduled_advert()
    assert h.client.adverts == [False, True]


async def test_a_time_stored_far_in_the_future_is_ignored(tmp_path):
    h = make(tmp_path)
    h.store.kv_set("advert_last_flood", "%.0f" % (T0 + 100 * H))
    h.store.kv_set("advert_last", "%.0f" % (T0 + 100 * H))
    assert await h._scheduled_advert(T0)
