"""Nothing the bot originates goes out on Public or a protected channel."""

import json

import pytest

from openhop_openbot.hub import Hub
from openhop_openbot.mesh.txqueue import TxJob

from .test_hub import FakeClient


@pytest.fixture
def hub(tmp_path):
    (tmp_path / "config.json").write_text(json.dumps({"limits": {"user_cooldown_s": 0}}))
    h = Hub(tmp_path / "config.json", tmp_path)
    h.client = FakeClient()
    h.slots = {1: {"name": "#bot", "ok": True}, 2: {"name": "Public", "ok": True},
               3: {"name": "#Public", "ok": True}}
    return h


def errors(h):
    return [e for e in h.activity if e["kind"] == "error"]


def test_may_send(hub):
    assert not hub._may_send(0)
    assert hub._may_send(1)
    assert not hub._may_send(2)         # a slot renamed to a protected name
    assert not hub._may_send(3)


@pytest.mark.parametrize("channel", ["0", 0, "Public", "public", "2", "#Public"])
@pytest.mark.parametrize("kind", ["announce", "notify", "send", "status", "alert"])
def test_protected_destinations_are_refused(hub, channel, kind):
    assert hub.send_text(channel, "hello", kind=kind) is False
    assert not hub.tx._jobs
    (err,) = errors(hub)
    assert "protected" in err["detail"]


def test_notify_to_slot_zero_is_refused(hub):
    err = hub._send_notify({"kind": "channel", "channel": "0"}, "hi")
    assert err == "send queue full" and not hub.tx._jobs and errors(hub)


async def test_announce_to_public_is_refused(hub):
    assert await hub._announce({"id": "a", "channel": "0", "text": "hi"}) is False
    assert not hub.tx._jobs and errors(hub)


def test_ordinary_channel_works(hub):
    assert hub.send_text("#bot", "hello", kind="announce") is True
    (job,) = hub.tx._jobs
    assert job.channel_idx == 1 and not errors(hub)


@pytest.mark.parametrize("idx", [0, 2])
@pytest.mark.parametrize("kind", ["reply", "follow-up", "nudge"])
def test_replies_are_not_gated_here(hub, idx, kind):
    assert hub._put_text(TxJob(text="pong", channel_idx=idx, kind=kind))
    assert not errors(hub)


def test_dm_is_unaffected(hub):
    job = TxJob(text="hi", dm_prefix=b"\x01" * 6, kind="notify")
    assert hub._put_text(job)
    assert not errors(hub)
