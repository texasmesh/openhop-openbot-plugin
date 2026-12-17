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
    p.update(decode(signed(other, ts=NOW, version="2.1.0")), "ZeBot", 2, NOW)
    p.update(decode(signed(other, ts=NOW - 60, version="2.0.0")), "ZeBot", 2, NOW + 1)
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
    # the sharing tests use the 2.2-2.5 defaults as their numbers
    cfg = {"limits": {"mesh_bot_airtime_s_per_hour": 72, "congestion_floor": 0.25,
                      "user_cooldown_s": 0, "quiet_s": 0,
                      "max_packet_bytes": 255},
           "channels": [{"idx": 1, "name": "#bot"}],
           "notify": {"targets": [{"kind": "channel", "channel": "#bot"}],
                      "events": {"update": True}}}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    h = Hub(tmp_path / "config.json", tmp_path)
    me = ident()
    h.client = SigningClient(me)
    h.slots = {1: {"name": "#bot", "ok": True}, 4: {"name": "#openbot", "ok": True}}
    h.correlator.channel_hashes[1] = chan_hash("#bot")
    h.node.update(name="AspenMeadowBot", pubkey=me.get_public_key().hex())
    return h


async def test_a_verified_status_is_recorded_with_its_advert_name(hub):
    other = ident()
    hub.store.upsert_node(other.get_public_key().hex(), name="ZeBot", type="chat")
    await hub._on_channel_data(4, DATA_TYPE, signed(other), 6.0, 2)
    (row,) = hub.peers.rows()
    assert (row["name"], row["version"], row["hops"]) == ("ZeBot", "2.0.0", 2)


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
    hub.store.upsert_node(other.get_public_key().hex(), name="ZeBot", type="chat")
    await hub._on_channel_data(4, DATA_TYPE, signed(other), 6.0, 1)
    hub.correlator.channel_hashes[4] = chan_hash("#openbot")
    raw, pl = grp_frame("bob: !openbots", channel="#openbot")
    await hub._on_raw_frame(raw, 6.0, -90)
    await hub._on_message(channel_msg("bob: !openbots", pl, idx=4))
    assert [j.text for j in hub.tx._jobs] == [
        "openbots: AspenMeadowBot %s (me), ZeBot 2.0.0" % __version__]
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


@pytest.mark.parametrize("row", [_row(10, hops=11), _row(10, hops=None),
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
    await hub._on_channel_data(4, DATA_TYPE, signed(ident(), airtime_s=30), 6.0, 11)
    assert hub._budget_runtime()["peers_sharing"] == 0


async def test_using_more_than_the_fair_share_sends_status_hourly(hub):
    hub.etiquette.configure({**hub.cfg["limits"], "tx_airtime_s_per_hour": 100})  # half: 50 s
    for _ in range(2):
        await hub._on_channel_data(4, DATA_TYPE, signed(ident(), airtime_s=1), 6.0, 1)
    assert hub.etiquette.fair_share() == 24                   # 72 s among 3
    hub.peers.status_sent(time.time() - 3700, votes="72,25")  # last status over an hour ago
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
    hub.etiquette.configure({**hub.cfg["limits"], "tx_airtime_s_per_hour": 100})
    hub._refresh_share()
    assert hub._budget_reason() == "the shared budget is 72 s"
    from openhop_openbot.engine.peers import Share
    hub.etiquette.configure({**hub.cfg["limits"], "tx_airtime_s_per_hour": 36})
    hub.etiquette.set_share(Share(2, 24.0, 60.0))         # may borrow past its own cap
    assert hub._budget_reason() == ""


def test_a_config_reload_changes_the_shared_budget(hub, tmp_path):
    cfg = json.loads((tmp_path / "config.json").read_text())
    cfg["limits"].update(tx_airtime_s_per_hour=100, mesh_bot_airtime_s_per_hour=50)
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    hub._cfg_sig = None
    assert hub._reload_config()
    assert hub.etiquette.budget() == 50


def test_an_older_database_gains_the_vote_columns(tmp_path):
    import sqlite3
    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.execute("""CREATE TABLE openbot_bots (pubkey TEXT PRIMARY KEY, name TEXT NOT NULL,
                   version TEXT NOT NULL, first_seen REAL NOT NULL, last_seen REAL NOT NULL,
                   status_ts REAL NOT NULL, hops INTEGER, uptime_s INTEGER NOT NULL,
                   active INTEGER NOT NULL, airtime_s REAL NOT NULL, budget_s INTEGER NOT NULL,
                   replies INTEGER NOT NULL, dropped INTEGER NOT NULL)""")
    con.commit()
    con.close()
    p = Peers(Store(db))
    p.update(decode(signed(ident(), ts=NOW, mesh_budget_s=90, floor=0.1)), "b", 1, NOW)
    (row,) = p.rows()
    assert row["mesh_budget_s"] == 90 and row["floor"] == 0.1


# ------------------------------------------------------------ settings votes

def _voter(mesh, floor, **kw):
    r = _row(**kw)
    r.update(mesh_budget_s=mesh, floor=floor)
    return r


def test_the_median_of_the_votes_is_in_force():
    from openhop_openbot.engine.peers import Agreed, agreed
    rows = [_voter(120, 0.5), _voter(90, 0.1)]
    assert agreed(rows, 72, 0.25, NOW) == Agreed(90.0, 0.25, 3)


def test_an_even_vote_takes_the_lower_middle():
    from openhop_openbot.engine.peers import agreed
    a = agreed([_voter(120, 0.5)], 72, 0.25, NOW)
    assert (a.mesh_s, a.floor, a.voters) == (72.0, 0.25, 2)


def test_who_votes():
    from openhop_openbot.engine.peers import agreed
    rows = [_voter(0, 0.0),                     # not sharing: no vote
            _voter(None, None),                 # 2.2.0: no vote
            _voter(10, 0.0, hops=11),           # too far
            _voter(10, 0.0, age_s=7 * 3600),    # gone quiet
            _voter(10, 0.0, active=False)]      # turned off
    a = agreed(rows, 72, 0.25, NOW)
    assert (a.mesh_s, a.floor, a.voters) == (72.0, 0.25, 1)


def test_a_bot_that_does_not_share_does_not_follow():
    from openhop_openbot.engine.peers import agreed
    assert agreed([_voter(10, 0.0), _voter(10, 0.0)], 0, 0.25, NOW) is None


def test_peers_agreed_reads_the_store():
    p = Peers(Store(":memory:"))
    for mesh in (30, 40):
        p.update(decode(signed(ident(), ts=NOW, mesh_budget_s=mesh, floor=0.0)), "b", 1, NOW)
    a = p.agreed(72, 0.25, NOW)
    assert (a.mesh_s, a.floor, a.voters) == (40.0, 0.0, 3)



async def test_the_status_carries_this_bots_votes(hub):
    await hub._send_status(start=True)
    (job,) = list(hub.tx._jobs)
    st = decode(job.data)
    assert st["mesh_budget_s"] == 72 and st["floor"] == 0.25


async def test_changed_votes_are_sent_within_ten_minutes(hub):
    hub.peers.status_sent(time.time() - 300, votes="72,25")
    hub.etiquette.configure({**hub.cfg["limits"], "mesh_bot_airtime_s_per_hour": 90})
    await hub._send_status()
    assert len(hub.tx) == 0                               # the last went 5 min ago
    hub.peers.status_sent(time.time() - 700, votes="72,25")
    await hub._send_status()
    (job,) = list(hub.tx._jobs)
    hub.tx._jobs.clear()
    hub._on_tx_result(job, True, "")
    assert hub.peers.votes_sent() == "90,25"
    hub.peers.status_sent(time.time() - 700)              # same votes: nothing new to say
    await hub._send_status()
    assert len(hub.tx) == 0


async def test_neighbours_votes_set_the_budget_in_force(hub):
    for mesh, floor in ((30, 0.0), (40, 0.1)):
        await hub._on_channel_data(4, DATA_TYPE, signed(ident(), airtime_s=0, mesh_budget_s=mesh,
                                                        floor=floor), 6.0, 1)
    tx = hub._budget_runtime()
    assert (tx["mesh_in_force_s"], tx["floor_in_force"], tx["voters"]) == (40, 0.1, 3)
    assert tx["fair_share_s"] == pytest.approx(40 / 3, abs=0.1)
    assert tx["effective_budget_s"] == 36                 # they used nothing: 40 s to borrow
    assert hub._budget_reason() == ""
    await hub._on_channel_data(4, DATA_TYPE, signed(ident(), airtime_s=20, mesh_budget_s=20,
                                                    floor=0.0), 6.0, 1)
    tx = hub._budget_runtime()
    assert tx["mesh_in_force_s"] == 30 and tx["voters"] == 4
    assert "the median of 4 OpenBots' settings" in tx["budget_reason"]


async def test_a_bot_that_does_not_share_ignores_the_votes(hub):
    hub.etiquette.configure({**hub.cfg["limits"], "mesh_bot_airtime_s_per_hour": 0,
                             "congestion_floor": 0.5})
    await hub._on_channel_data(4, DATA_TYPE, signed(ident(), mesh_budget_s=10, floor=0.0),
                               6.0, 1)
    tx = hub._budget_runtime()
    assert (tx["mesh_in_force_s"], tx["floor_in_force"], tx["voters"]) == (0, 0.5, 0)
    assert tx["effective_budget_s"] == 36



async def test_one_status_at_a_time_from_signing_to_sent(hub):
    import asyncio
    gate = asyncio.Event()
    sign = hub.client.sign

    async def slow_sign(data):
        await gate.wait()
        return await sign(data)
    hub.client.sign = slow_sign
    first = asyncio.ensure_future(hub._send_status(start=True))
    await asyncio.sleep(0)
    assert await hub._send_status(start=True) is False    # the first is still signing
    gate.set()
    assert await first
    (job,) = list(hub.tx._jobs)
    hub.tx._jobs.clear()                                  # in flight: off the queue
    assert await hub._send_status(start=True) is False
    hub.etiquette.configure({**hub.cfg["limits"], "mesh_bot_airtime_s_per_hour": 90})
    hub._on_tx_result(job, True, "")
    assert hub.peers.votes_sent() == "72,25"              # what that status carried


def test_the_reason_says_when_the_floor_was_voted(hub):
    from openhop_openbot.engine.peers import Agreed
    hub.etiquette.set_agreed(Agreed(72.0, 0.1, 3))
    hub.etiquette.congestion = lambda: (0.5, 0.25)
    assert "busy-mesh floor 10%, the median of 3 OpenBots' settings" in hub._budget_reason()


def test_bots_up_to_ten_hops_share():
    from openhop_openbot.engine.peers import share
    assert share([_row(0, hops=10)], 72, NOW).peers == 1
    assert share([_row(0, hops=11)], 72, NOW).peers == 0


# ------------------------------------------------------------ the OpenBots page

def test_dashboard_rows():
    from openhop_openbot.engine.peers import QUIET_S, RECENT_S, SHARE_MAX_HOPS, dashboard
    now = 1_000_000.0
    base = dict(version="2.11.0", active=True, airtime_s=1.0, budget_s=36, replies=0,
                dropped=0, uptime_s=60, mesh_budget_s=72, floor=0.25)
    rows = [dict(base, pubkey="aa", name="Near", hops=2, last_seen=now - 60),
            dict(base, pubkey="bb", name="Far", hops=SHARE_MAX_HOPS + 1, last_seen=now - 60),
            dict(base, pubkey="cc", name="Quiet", hops=1, last_seen=now - QUIET_S - 1),
            dict(base, pubkey="dd", name="Gone", hops=1, last_seen=now - RECENT_S - 1)]
    nodes = {"aa": {"lat": 37.5, "lon": -105.8, "type": "chat"}, "cc": {"lat": 0.0, "lon": 0.0}}
    out = {r["name"]: r for r in dashboard(rows, nodes.get, (37.4, -105.8), now)}
    assert set(out) == {"Near", "Far", "Quiet"}                 # 7 days only
    assert out["Near"]["km"] == pytest.approx(11.1, abs=0.1) and out["Near"]["sharing"]
    assert not out["Far"]["sharing"] and out["Far"]["km"] is None
    assert out["Quiet"]["quiet"] and not out["Quiet"]["sharing"]
    assert out["Quiet"]["lat"] is None                           # 0,0 is no position
    assert dashboard(rows, nodes.get, None, now)[0]["km"] is None


async def test_openbots_page_action(hub):
    other = ident()
    key = other.get_public_key().hex()
    hub.store.upsert_node(key, name="ZeBot", type="chat", lat=37.5, lon=-105.8)
    hub.node["self_pos"] = (37.4, -105.8)
    await hub._on_channel_data(4, DATA_TYPE, signed(other), 6.0, 2)
    out = await hub.execute("openbots", {})
    assert out["self"]["name"] == "AspenMeadowBot" and out["self"]["version"] == __version__
    assert out["slot"] == 4 and out["self"]["lat"] == 37.4
    (p,) = out["peers"]
    assert p["name"] == "ZeBot" and p["km"] == pytest.approx(11.1, abs=0.1)
    assert p["hops"] == 2 and p["sharing"] and not p["quiet"]
    json.dumps(out)                                              # fits runtime.json


def test_dashboard_no_one_shares_when_this_bot_does_not():
    from openhop_openbot.engine.peers import dashboard
    now = 1_000_000.0
    row = dict(pubkey="aa", name="Near", hops=2, last_seen=now - 60, active=True,
               version="2.11.0")
    assert dashboard([row], lambda k: None, None, now)[0]["sharing"]
    assert not dashboard([row], lambda k: None, None, now, sharing_on=False)[0]["sharing"]


async def test_openbots_page_with_sharing_off_and_a_zero_position(hub):
    other = ident()
    await hub._on_channel_data(4, DATA_TYPE, signed(other), 6.0, 2)
    hub.cfg["node"] = {"latitude": 0, "longitude": 0}
    hub.etiquette.mesh_bot_airtime_s_per_hour = 0
    out = await hub.execute("openbots", {})
    assert out["self"]["sharing"] is False and out["agreed"] is None
    assert out["self"]["lat"] is None and out["peers"][0]["km"] is None
    assert out["peers"][0]["sharing"] is False
