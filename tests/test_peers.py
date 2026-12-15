"""OpenBots know each other from signed status messages on #openbot."""

import json
import os
import time

import pytest
from openhop_core.protocol import LocalIdentity

from openhop_openbot import __version__
from openhop_openbot.engine.peers import Peers
from openhop_openbot.hub import Hub
from openhop_openbot.mesh.beacon import DATA_TYPE, decode, sign_payload, unsigned_status
from openhop_openbot.store import Store

from .helpers import chan_hash
from .test_hub import FakeClient, deliver

NOW = time.time()


def signed(me, ts=None, **over):
    f = dict(version="2.0.0", uptime_s=3600, active=True, airtime_s=4.0, budget_s=36,
             replies=5, dropped=0)
    f.update(over)
    body = unsigned_status(me.get_public_key(), int(ts or time.time()), **f)
    return sign_payload(body, me.sign(body))


def ident():
    return LocalIdentity(seed=os.urandom(32))


# ------------------------------------------------------------------ Peers

def test_accept_fresh_statuses_from_others_only():
    p = Peers(Store(":memory:"))
    me, other = ident(), ident()
    st = decode(signed(other, ts=NOW))
    assert p.accept(st, me.get_public_key().hex(), NOW)
    assert not p.accept(decode(signed(me, ts=NOW)), me.get_public_key().hex(), NOW)
    assert not p.accept(decode(signed(other, ts=NOW - 2 * 86400)), None, NOW)
    assert not p.accept(decode(signed(other, ts=NOW + 3600)), None, NOW)


def test_an_older_status_does_not_overwrite_a_newer_one():
    p = Peers(Store(":memory:"))
    other = ident()
    p.update(decode(signed(other, ts=NOW, version="2.1.0")), "SaBot", 2, NOW)
    p.update(decode(signed(other, ts=NOW - 60, version="2.0.0")), "SaBot", 2, NOW + 1)
    assert p.rows()[0]["version"] == "2.1.0"


def test_load_is_the_busiest_recent_neighbour():
    p = Peers(Store(":memory:"))
    p.update(decode(signed(ident(), airtime_s=27, budget_s=36)), "A", 1, NOW)
    p.update(decode(signed(ident(), airtime_s=9, budget_s=36)), "B", 1, NOW)
    p.update(decode(signed(ident(), airtime_s=36, budget_s=36)), "Old", 1, NOW - 4 * 3600)
    assert p.load(NOW) == pytest.approx(0.75)


def test_status_due():
    p = Peers(Store(":memory:"))
    assert p.status_due(NOW, start=True)
    p.status_sent(NOW)
    assert not p.status_due(NOW + 1800, start=True)
    assert p.status_due(NOW + 3601, start=True)
    assert not p.status_due(NOW + 3601)
    assert p.status_due(NOW + 3601, busy=True)
    assert p.status_due(NOW + 6 * 3600)


# ------------------------------------------------------------------ hub

class SigningClient(FakeClient):
    def __init__(self, me):
        super().__init__()
        self.me = me
        self.data = []

    async def sign(self, data):
        return self.me.sign(data)

    async def send_channel_data(self, idx, data_type, payload):
        self.data.append((idx, data_type, payload))
        return True


@pytest.fixture
def hub(tmp_path):
    cfg = {"limits": {"user_cooldown_s": 0, "quiet_s": 0, "max_packet_bytes": 255},
           "channels": [{"idx": 1, "name": "#bot"}],
           "notify": {"targets": [{"kind": "channel", "channel": "#bot"}],
                      "events": {"update": True}}}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    h = Hub(tmp_path / "config.json", tmp_path)
    me = ident()
    h.client = SigningClient(me)
    h.slots = {1: {"name": "#bot", "ok": True}, 4: {"name": "#openbot", "ok": True}}
    h.correlator.channel_hashes[1] = chan_hash("#bot")
    h.node.update(name="LibertyHillBot", pubkey=me.get_public_key().hex())
    return h


async def test_a_verified_status_is_recorded_with_its_advert_name(hub):
    other = ident()
    hub.store.upsert_node(other.get_public_key().hex(), name="SaBot", type="chat")
    await hub._on_channel_data(4, DATA_TYPE, signed(other), 6.0, 2)
    (row,) = hub.peers.rows()
    assert (row["name"], row["version"], row["hops"]) == ("SaBot", "2.0.0", 2)


async def test_an_unknown_key_is_named_by_its_prefix(hub):
    other = ident()
    await hub._on_channel_data(4, DATA_TYPE, signed(other), 6.0, 0)
    assert hub.peers.rows()[0]["name"] == other.get_public_key().hex()[:8]


@pytest.mark.parametrize("idx,dtype", [(1, DATA_TYPE), (4, 0x1234)])
async def test_other_channels_and_types_are_ignored(hub, idx, dtype):
    await hub._on_channel_data(idx, dtype, signed(ident()), 6.0, 0)
    assert hub.peers.rows() == []


async def test_forged_and_own_statuses_are_ignored(hub):
    bad = bytearray(signed(ident()))
    bad[45] ^= 1
    await hub._on_channel_data(4, DATA_TYPE, bytes(bad), 6.0, 0)
    await hub._on_channel_data(4, DATA_TYPE, signed(hub.client.me), 6.0, 0)
    assert hub.peers.rows() == []


async def test_a_busy_neighbour_slows_this_bot_down(hub):
    await hub._on_channel_data(4, DATA_TYPE, signed(ident(), airtime_s=36, budget_s=36), 6.0, 1)
    assert hub.etiquette.load_factor == 2.0


async def test_a_newer_version_nearby_tells_the_operator_once(hub):
    for _ in range(2):
        await hub._on_channel_data(4, DATA_TYPE, signed(ident(), version="99.0.0"), 6.0, 1)
    notes = [j.text for j in hub.tx._jobs if j.kind == "notify"]
    assert len(notes) == 1 and "99.0.0" in notes[0] and __version__ in notes[0]


async def test_sends_a_signed_status_on_openbot(hub):
    await hub._send_status(start=True)
    (job,) = list(hub.tx._jobs)
    assert job.channel_idx == 4 and job.data_type == DATA_TYPE and job.kind == "status"
    st = decode(job.data)
    assert st["pubkey"] == hub.node["pubkey"] and st["version"] == __version__
    assert st["budget_s"] == 36 and st["active"] is True
    await hub._send_status(start=True)                     # not again within the hour
    assert len(hub.tx) == 1
    assert await hub._transmit(job)
    assert hub.client.data == [(4, DATA_TYPE, job.data)]


async def test_no_status_without_the_channel(hub):
    del hub.slots[4]
    await hub._send_status(start=True)
    assert len(hub.tx) == 0


async def test_openbots_command_lists_verified_bots_only_on_openbot(hub):
    from .helpers import channel_msg, grp_frame
    other = ident()
    hub.store.upsert_node(other.get_public_key().hex(), name="SaBot", type="chat")
    await hub._on_channel_data(4, DATA_TYPE, signed(other), 6.0, 1)
    hub.correlator.channel_hashes[4] = chan_hash("#openbot")
    raw, pl = grp_frame("bob: !openbots", channel="#openbot")
    await hub._on_raw_frame(raw, 6.0, -90)
    await hub._on_message(channel_msg("bob: !openbots", pl, idx=4))
    assert [j.text for j in hub.tx._jobs] == [
        "openbots: LibertyHillBot %s (me), SaBot 2.0.0" % __version__]
    hub.tx._jobs.clear()
    await deliver(hub, "bob: !openbots")
    assert len(hub.tx) == 0


def test_runtime(hub, tmp_path):
    hub._write_runtime()
    ob = json.loads((tmp_path / "runtime.json").read_text())["openbots"]
    assert ob["slot"] == 4 and ob["peers"] == [] and ob["load_factor"] == 1.0


# ------------------------------------------------------------ shared budget

def _row(airtime_s=0.0, hops=1, active=True, age_s=60.0):
    return {"pubkey": "x", "airtime_s": airtime_s, "hops": hops, "active": active,
            "last_seen": NOW - age_s, "budget_s": 36}


def test_share_with_no_peers_is_the_whole_mesh_budget():
    from openhop_openbot.engine.peers import Share, share
    assert share([], 72, NOW) == Share(0, 72.0, 72.0)


def test_share_fair_and_borrowable_from_fresh_peers():
    from openhop_openbot.engine.peers import share
    s = share([_row(10), _row(5)], 72, NOW)
    assert (s.peers, s.fair_s, s.borrowable_s) == (2, 24.0, 57.0)


def test_a_stale_peer_counts_as_using_its_fair_share():
    from openhop_openbot.engine.peers import share
    s = share([_row(1, age_s=2 * 3600), _row(5)], 72, NOW)
    assert s.peers == 2 and s.borrowable_s == pytest.approx(72 - 24 - 5)


@pytest.mark.parametrize("row", [_row(10, hops=4), _row(10, hops=None),
                                 _row(10, active=False), _row(10, age_s=7 * 3600)])
def test_distant_inactive_and_old_peers_do_not_share(row):
    from openhop_openbot.engine.peers import share
    s = share([row], 72, NOW)
    assert (s.peers, s.fair_s, s.borrowable_s) == (0, 72.0, 72.0)


def test_borrowable_is_never_negative():
    from openhop_openbot.engine.peers import share
    assert share([_row(100), _row(100)], 72, NOW).borrowable_s == 0.0


def test_peers_share_reads_the_store():
    p = Peers(Store(":memory:"))
    st = decode(signed(ident(), ts=NOW, airtime_s=6.0))
    p.update(st, "b1", 2, NOW)
    s = p.share(72, NOW)
    assert (s.peers, s.fair_s, s.borrowable_s) == (1, 36.0, 66.0)


async def test_a_nearby_bot_shares_the_budget(hub):
    await hub._on_channel_data(4, DATA_TYPE, signed(ident(), airtime_s=30), 6.0, 2)
    tx = hub._budget_runtime()
    assert tx["peers_sharing"] == 1 and tx["fair_share_s"] == 36
    assert tx["effective_budget_s"] == 36             # 72 - 30 = 42 borrowable, own cap 36


async def test_a_distant_bot_does_not_share_the_budget(hub):
    await hub._on_channel_data(4, DATA_TYPE, signed(ident(), airtime_s=30), 6.0, 5)
    assert hub._budget_runtime()["peers_sharing"] == 0


async def test_using_more_than_the_fair_share_sends_status_hourly(hub):
    hub.etiquette.configure({"tx_airtime_s_per_hour": 100})   # half of it: 50 s
    for _ in range(2):
        await hub._on_channel_data(4, DATA_TYPE, signed(ident(), airtime_s=1), 6.0, 1)
    assert hub.etiquette.fair_share() == 24                   # 72 s among 3
    hub.peers.status_sent(time.time() - 3700)                 # last status over an hour ago
    await hub._send_status()
    assert len(hub.tx) == 0                                   # used nothing: not busy
    hub.etiquette.spend(30.0, time.time())                    # under 50, over the fair 24
    await hub._send_status()
    assert len(hub.tx) == 1


def test_a_quiet_peer_keeps_counting_between_its_six_hourly_statuses():
    from openhop_openbot.engine.peers import share
    budgets = [share([_row(0, age_s=m * 60)] * 2, 72, NOW) for m in (1, 100, 181, 359, 391)]
    assert [b.peers for b in budgets] == [2, 2, 2, 2, 0]
    assert budgets[0].borrowable_s == 72                  # fresh: they used nothing
    assert all(b.borrowable_s == 24 for b in budgets[1:4])  # stale: their fair share


async def test_a_status_dropped_at_the_cap_is_tried_again(hub):
    await hub._send_status(start=True)
    (job,) = list(hub.tx._jobs)
    await hub._send_status(start=True)
    assert len(hub.tx) == 1                               # one waiting is enough
    hub.tx.cancel(lambda j: True, "airtime cap")          # dropped: _on_tx_result
    assert hub.peers.status_at() is None
    await hub._send_status(start=True)
    (job,) = list(hub.tx._jobs)
    hub.tx._jobs.clear()
    hub._on_tx_result(job, True, "")
    assert hub.peers.status_at() is not None
    await hub._send_status(start=True)
    assert len(hub.tx) == 0                               # sent: not again within the hour


def test_a_cap_over_the_shared_budget_says_so(hub):
    hub.etiquette.configure({"tx_airtime_s_per_hour": 100})
    hub._refresh_share()
    assert hub._budget_reason() == "the shared budget is 72 s"
    from openhop_openbot.engine.peers import Share
    hub.etiquette.configure({"tx_airtime_s_per_hour": 36})
    hub.etiquette.set_share(Share(2, 24.0, 60.0))         # may borrow past its own cap
    assert hub._budget_reason() == ""


def test_a_config_reload_changes_the_shared_budget(hub, tmp_path):
    cfg = json.loads((tmp_path / "config.json").read_text())
    cfg["limits"].update(tx_airtime_s_per_hour=100, mesh_bot_airtime_s_per_hour=50)
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    hub._cfg_sig = None
    assert hub._reload_config()
    assert hub.etiquette.budget() == 50
