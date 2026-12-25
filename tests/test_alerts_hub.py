"""NOAA weather alerts through the hub: polled, announced once, on one channel,
never on Public, never twice, and what wasn't sent is reported."""

import hashlib
import json
import time

import pytest

from openhop_openbot.engine.notify import NOTICES, render as render_notice
from openhop_openbot.engine import alerts as wx
from openhop_openbot.engine.builtins import BUILTINS
from openhop_openbot.engine.templates import render
from openhop_openbot.hub import Hub
from openhop_openbot.services.nws import Alert, Fetched, NWSError, Zone, cell

from .helpers import chan_hash, channel_msg, grp_frame
from .test_hub import FakeClient

PUB = "ab" * 32
ZONES = [{"code": "COC439", "name": "Douglas, CO"}]


class FakeNWS:
    """Stands in for services/nws.NWS: no network."""

    def __init__(self):
        self.alerts = []
        self.skew = 0.0                 # NWS clock minus ours
        self.fail = False
        self.points = {}                # cell -> [Zone]
        self.calls = []

    def active(self, zones):
        self.calls.append(("active", tuple(zones)))
        if self.fail:
            raise NWSError("NWS alerts failed (HTTP 503)")
        return Fetched(tuple(self.alerts), time.time() + self.skew, 0)

    def point_zones(self, lat, lon):
        self.calls.append(("points", cell(lat, lon)))
        return list(self.points.get(cell(lat, lon), []))

    def zone(self, code):
        self.calls.append(("zone", code))
        return Zone(code, "Douglas", "CO", "county") if code == "COC439" else None


def alert(n=1, event="Flood Warning", severity="Severe", age=60.0, ugc=("COC439",),
          refs=(), mtype="Alert"):
    now = time.time()
    return Alert(id="urn:oid:2.49.0.1.840.0.%d" % n, event=event, severity=severity,
                 message_type=mtype, sent=now - age, expires=now + 3 * 3600, ugc=tuple(ugc),
                 references=tuple(refs))


def code_of(n=1):
    return wx.code_for("urn:oid:2.49.0.1.840.0.%d" % n)


def make(tmp_path, nws=None, **alerts_cfg):
    a = {"enabled": True, "channel": "#wx", "region": "", "zones": ZONES,
         "severities": ["Extreme", "Severe"], "max_per_hour": 4}
    a.update(alerts_cfg)
    cfg = {"channels": [{"idx": 1, "name": "#bot"}, {"idx": 2, "name": "#wx"}],
           "node": {"timezone": "America/Chicago"},
           "limits": {"user_cooldown_s": 0, "quiet_s": 0, "tx_max_per_min": 100},
           "weather": {"alerts": a}}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    h = Hub(tmp_path / "config.json", tmp_path)
    h.client = FakeClient()
    h.slots = {0: {"name": "Public", "ok": True}, 1: {"name": "#bot", "ok": True},
               2: {"name": "#wx", "ok": True}}
    h.correlator.channel_hashes[1] = chan_hash("#bot")
    h.correlator.channel_hashes[2] = chan_hash("#wx")
    h.node.update(name="openbot", pubkey=PUB, self_pos=(39.8, -105.2))
    h.nws = nws or FakeNWS()
    h.notes = []

    def notify(notice, *, key=None, **fields):
        # the shipped wording and repeat hold, as the notifier would use them
        h.notes.append((notice, render_notice(notice, "", fields), key,
                        NOTICES[notice].every_s))
        return {"sent": 1, "failed": []}

    h.notify = notify
    return h


def alert_jobs(h):
    return [j for j in h.tx._jobs if j.kind == "alert"]


async def enabled(h, *alerts):
    """The first poll (the baseline), then these alerts as new."""
    assert await h.poll_alerts()
    h.nws.alerts = list(alerts)
    h.alerts_polled = None
    assert await h.poll_alerts()


@pytest.fixture
def hub(tmp_path):
    return make(tmp_path)


# ------------------------------------------------------------------ polling

async def test_first_enable_is_a_baseline_and_announces_nothing(hub):
    hub.nws.alerts = [alert()]
    assert await hub.poll_alerts()
    assert alert_jobs(hub) == []
    (c,) = hub.alert_book.active(time.time())
    assert (c.state, c.reason) == ("seen", "baseline")
    assert hub.alerts_ok_at is not None and hub.alerts_error is None


async def test_a_changed_area_list_takes_a_new_baseline(hub):
    await enabled(hub)
    hub.cfg["weather"]["alerts"]["zones"] = ZONES + [{"code": "COC113", "name": "Denver, CO"}]
    hub.nws.alerts = [alert(ugc=("COC113",))]
    hub.alerts_polled = None
    await hub.poll_alerts()
    assert alert_jobs(hub) == []


async def test_a_fresh_alert_queues_one_packet_on_its_channel(hub):
    t0 = time.monotonic()
    await enabled(hub, alert())
    (job,) = alert_jobs(hub)
    assert job.channel_idx == 2 and job.label == "alert:" + code_of() and job.group is None
    assert job.scope is None                            # region "": the companion's default
    assert wx.LINE_RE.fullmatch(job.text) and job.text.startswith("WX: Flood Warning, Douglas")
    assert len(hub._split(job.text, dm=False, scope=job.scope)) == 1
    delay = 5 + int(hashlib.sha256((PUB + code_of()).encode()).hexdigest(), 16) % 31
    assert t0 + delay <= job.not_before <= time.monotonic() + delay
    assert hub.alert_book.active(0)[0].state == "pending"
    assert list(hub.alerts_queued.values()) == [job]


async def test_never_on_public(tmp_path):
    h = make(tmp_path)
    h.slots = {0: {"name": "#wx", "ok": True}}           # the name resolves to slot 0
    await enabled(h, alert())
    assert alert_jobs(h) == [] and not h.client.sent
    (c,) = h.alert_book.active(time.time())
    assert (c.state, c.reason) == ("skipped", "channel")


async def test_a_protected_channel_is_never_used(hub):
    hub.cfg["scope"]["protected_channels"] = ["Public", "#wx"]
    await enabled(hub, alert())
    assert alert_jobs(hub) == []
    assert hub.alert_book.active(time.time())[0].reason == "channel"


async def test_turned_off_skips(hub):
    hub.cfg["active"] = False
    await enabled(hub, alert())
    assert alert_jobs(hub) == []
    assert hub.alert_book.active(time.time())[0].reason == "off"


async def test_not_configured_does_not_poll(tmp_path):
    h = make(tmp_path, channel="")
    assert not h._alerts_poll_due()
    h = make(tmp_path, enabled=False)
    assert not h._alerts_poll_due()


async def test_polls_fall_on_3_min_boundaries_and_10_min_after_a_failure(hub):
    t0 = time.time()
    await hub.poll_alerts()
    nxt = hub.alerts_next_at
    assert nxt % 180 == 0 and t0 < nxt <= time.time() + 180
    assert not hub._alerts_poll_due(nxt - 0.5) and hub._alerts_poll_due(nxt)
    assert hub._alerts_wait(nxt - 30) == 30 and hub._alerts_wait(nxt - 500) == 60
    assert hub._alerts_wait(nxt + 5) == 1.0
    hub.cfg["weather"]["alerts"]["enabled"] = False
    assert hub._alerts_wait(nxt + 5) == 60                # turned off: no busy loop
    hub.cfg["weather"]["alerts"]["enabled"] = True
    assert hub._alerts_poll_due(nxt - 700)              # the clock was set back
    hub.nws.fail = True
    t1 = time.time()
    await hub.poll_alerts()
    assert t1 + 600 <= hub.alerts_next_at <= time.time() + 600
    assert not hub._alerts_poll_due(t1 + 599) and hub._alerts_poll_due(time.time() + 600)


async def test_two_bots_started_apart_poll_at_the_same_moment(tmp_path, monkeypatch):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    a, b = make(tmp_path / "a"), make(tmp_path / "b")
    clock = [1_800_000_007.0]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    await a.poll_alerts()
    clock[0] = 1_800_000_121.0
    await b.poll_alerts()
    assert a.alerts_next_at == b.alerts_next_at == 1_800_000_180.0


# --------------------------------------------------------------------- cap

def sent_alerts(h, n):
    for _ in range(n):
        h.store.record_tx(kind="alert", channel="#wx", nbytes=80, airtime_ms=500,
                          outcome="sent")


async def test_the_hourly_cap_counts_sent_alerts(tmp_path):
    h = make(tmp_path, severities=["Extreme", "Severe", "Moderate"])
    sent_alerts(h, 3)
    h.store.record_tx(kind="alert", channel="#wx", nbytes=80, airtime_ms=None,
                      outcome="dropped", ts=time.time())          # not sent: not counted
    h.store.record_tx(kind="alert", channel="#wx", nbytes=80, airtime_ms=500,
                      outcome="sent", ts=time.time() - 3700)      # over an hour ago
    await enabled(h, alert(1, event="Wind Advisory", severity="Moderate"),
                  alert(2, severity="Severe"))
    # the last slot of the hour is kept for Extreme and Severe
    assert [j.label for j in alert_jobs(h)] == ["alert:" + code_of(2)]
    moderate = next(c for c in h.alert_book.active(0) if c.severity == "Moderate")
    assert (moderate.state, moderate.reason) == ("skipped", "cap")


async def test_the_cap_stops_severe_too_and_counts_queued_ones(tmp_path):
    h = make(tmp_path, max_per_hour=2)
    sent_alerts(h, 1)
    await enabled(h, alert(1), alert(2, age=30))
    assert len(alert_jobs(h)) == 1                      # 1 sent + 1 queued = 2
    reasons = sorted(c.reason for c in h.alert_book.active(0))
    assert reasons == ["", "cap"]
    assert h._alerts_runtime()["sent_last_hour"] == 1


# --------------------------------------------------- results and restarts

async def test_sent_is_recorded_and_a_restart_does_not_repeat_it(tmp_path):
    h = make(tmp_path)
    await enabled(h, alert())
    (job,) = alert_jobs(h)
    h.tx._jobs.remove(job)
    h._on_tx_result(job, True, "")
    assert h.alert_book.active(0)[0].state == "sent" and h.alerts_queued == {}
    assert h._alerts_sent_last_hour() == 1
    h.store.close()

    h2 = make(tmp_path)
    h2.nws.alerts = [alert()]
    assert await h2.poll_alerts()
    assert alert_jobs(h2) == []
    assert h2.alert_book.active(0)[0].state == "sent"


async def test_a_job_lost_in_a_restart_is_not_sent_late(tmp_path):
    h = make(tmp_path)
    await enabled(h, alert())
    h.store.close()
    h2 = make(tmp_path)
    (c,) = h2.alert_book.active(0)
    assert (c.state, c.reason) == ("skipped", "restart")
    h2.nws.alerts = [alert()]
    await h2.poll_alerts()
    assert alert_jobs(h2) == []


async def test_a_corrupt_book_is_an_empty_one(tmp_path):
    h = make(tmp_path)
    h.store.kv_set("nws_alert_book", "{not json")
    h.store.close()
    h2 = make(tmp_path)
    assert len(h2.alert_book) == 0


async def test_a_severe_alert_dropped_for_airtime_notifies(hub):
    await enabled(hub, alert())
    (job,) = alert_jobs(hub)
    hub.tx._jobs.remove(job)
    hub._on_tx_result(job, False, "airtime cap")
    c = hub.alert_book.active(0)[0]
    assert (c.state, c.reason) == ("skipped", "airtime")
    assert ("alert_unsent", "A Flood Warning for Douglas, CO was not sent (airtime).",
            "alerts-dropped", 3600) in hub.notes


async def test_a_stale_job_is_recorded_as_stale(hub):
    await enabled(hub, alert())
    (job,) = alert_jobs(hub)
    hub.tx._jobs.remove(job)
    hub._on_tx_result(job, False, "stale")
    assert hub.alert_book.active(0)[0].reason == "stale"


# ------------------------------------------------------------- heard lines

def add_peer(h, name, seen_ago=60.0):
    now = time.time()
    st = {"pubkey": "cd" * 32, "version": "2.7.0", "ts": now - seen_ago, "uptime_s": 10,
          "active": True, "airtime_s": 1.0, "budget_s": 36.0, "replies": 0, "dropped": 0}
    h.store.bot_seen(st, name, 1, now - seen_ago, 50)


async def hear(h, sender, text):
    full = "%s: %s" % (sender, text)
    raw, pl = grp_frame(full, channel="#wx")
    await h._on_raw_frame(raw, 6.0, -90)
    await h._on_message(channel_msg(full, pl, idx=2))


async def test_a_peer_announcing_it_first_cancels_ours(hub):
    add_peer(hub, "OtherBot")
    await enabled(hub, alert())
    (job,) = alert_jobs(hub)
    await hear(hub, "otherbot", job.text)               # names match without case
    assert alert_jobs(hub) == [] and hub.alerts_queued == {}
    c = hub.alert_book.active(0)[0]
    assert (c.state, c.reason, c.heard_from) == ("heard", "suppressed", "otherbot")
    assert not [n for n in hub.notes if n[2] == "alerts-dropped"]
    assert any(a["kind"] == "skip" and "announced by otherbot" in a.get("detail", "")
               for a in hub.activity)
    assert json.loads(hub.store.kv_get("nws_alert_book"))["chains"][0]["state"] == "heard"


async def test_a_line_from_someone_else_does_not(hub):
    add_peer(hub, "OtherBot", seen_ago=7 * 3600)        # not heard in the last 6.5 h
    await enabled(hub, alert())
    (job,) = alert_jobs(hub)
    await hear(hub, "Rando", job.text)
    await hear(hub, "OtherBot", job.text)
    assert alert_jobs(hub) == [job]
    assert hub.alert_book.active(0)[0].state == "pending"


async def test_a_line_on_another_channel_does_not(hub):
    add_peer(hub, "OtherBot")
    await enabled(hub, alert())
    (job,) = alert_jobs(hub)
    full = "OtherBot: " + job.text
    raw, pl = grp_frame(full)
    await hub._on_raw_frame(raw, 6.0, -90)
    await hub._on_message(channel_msg(full, pl, idx=1))  # #bot
    assert alert_jobs(hub) == [job]


async def test_a_line_in_another_region_does_not(tmp_path):
    h = make(tmp_path, region="#co-den")
    add_peer(h, "OtherBot")
    await enabled(h, alert())
    (job,) = alert_jobs(h)
    await hear(h, "OtherBot", job.text)                 # unscoped, not #co-den
    assert alert_jobs(h) == [job]


def wx_line(n=1, event="Flood Warning"):
    return "WX: %s, Douglas, CO [%s]" % (event, code_of(n))


async def test_a_peer_line_heard_before_our_poll_suppresses_it(hub):
    add_peer(hub, "OtherBot")
    await enabled(hub)
    await hear(hub, "OtherBot", wx_line())              # the peer polled first
    assert json.loads(hub.store.kv_get("nws_alert_book"))["heard"][0][:3] == \
        [code_of(), "Flood Warning", "OtherBot"]
    hub.nws.alerts = [alert()]
    hub.alerts_polled = None
    assert await hub.poll_alerts()
    assert alert_jobs(hub) == [] and hub.alerts_queued == {}
    c = hub.alert_book.active(0)[0]
    assert (c.state, c.reason, c.heard_from) == ("heard", "suppressed", "OtherBot")
    assert not [n for n in hub.notes if n[2] == "alerts-dropped"]


async def test_a_line_from_a_stranger_heard_before_our_poll_does_not(hub):
    await enabled(hub)
    await hear(hub, "Rando", wx_line())
    hub.nws.alerts = [alert()]
    hub.alerts_polled = None
    await hub.poll_alerts()
    assert len(alert_jobs(hub)) == 1


async def test_a_line_in_an_unknown_region_counts(tmp_path):
    h = make(tmp_path, region="#co-den")
    add_peer(h, "OtherBot")
    await enabled(h, alert())
    (job,) = alert_jobs(h)
    full = "OtherBot: " + job.text
    _, pl = grp_frame(full, channel="#wx")
    await h._on_message(channel_msg(full, pl, idx=2))   # no frame matched: region "?"
    assert alert_jobs(h) == []
    assert h.alert_book.active(0)[0].state == "heard"


# --------------------------------------------------- no longer listed

async def test_an_alert_no_longer_listed_leaves_the_list_and_its_job_is_cancelled(hub):
    await enabled(hub, alert(1), alert(2, event="Tornado Warning", age=30))
    assert len(alert_jobs(hub)) == 2
    hub.nws.alerts = [alert(2, event="Tornado Warning", age=30)]   # 1 was cancelled
    hub.alerts_polled = None
    assert await hub.poll_alerts()
    assert [j.label for j in alert_jobs(hub)] == ["alert:" + code_of(2)]
    assert list(hub.alerts_queued) == ["urn:oid:2.49.0.1.840.0.2"]
    c = hub.alert_book.get("urn:oid:2.49.0.1.840.0.1")
    assert (c.state, c.reason) == ("seen", "ended")
    assert [x["code"] for x in hub._alerts_runtime()["active"]] == [code_of(2)]
    assert "Flood Warning" not in say(hub) and "Tornado Warning" in say(hub)
    assert not [n for n in hub.notes if n[2] == "alerts-dropped"]
    hub.nws.alerts = []
    hub.alerts_polled = None
    await hub.poll_alerts()
    assert alert_jobs(hub) == [] and hub.alerts_queued == {}
    assert hub._alerts_runtime()["active"] == []
    assert say(hub).startswith("no Extreme/Severe alerts in 1 area as of ")


async def test_a_cancel_in_the_feed_cancels_the_queued_job(hub):
    await enabled(hub, alert(1))
    cancel = alert(2, mtype="Cancel", age=10, refs=(("urn:oid:2.49.0.1.840.0.1",
                                                     time.time() - 60),))
    hub.nws.alerts = [cancel]
    hub.alerts_polled = None
    await hub.poll_alerts()
    assert alert_jobs(hub) == [] and hub.alerts_queued == {}


# ------------------------------------------------------- config reloads

def rewrite(h, tmp_path, **alerts_cfg):
    cfg = json.loads((tmp_path / "config.json").read_text())
    cfg["weather"]["alerts"].update(alerts_cfg)
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    h._cfg_sig = None
    assert h._reload_config()


@pytest.mark.parametrize("change", [{"enabled": False}, {"channel": ""}, {"zones": []},
                                    {"channel": "#bot"}])
async def test_a_config_change_cancels_queued_alerts(tmp_path, change):
    h = make(tmp_path)
    await enabled(h, alert())
    assert len(alert_jobs(h)) == 1
    rewrite(h, tmp_path, **change)
    assert alert_jobs(h) == [] and h.alerts_queued == {}
    (c,) = h.alert_book.chains()
    assert (c.state, c.reason) == ("skipped", "config")
    assert json.loads(h.store.kv_get("nws_alert_book"))["chains"][0]["reason"] == "config"


async def test_a_config_change_keeping_the_channel_keeps_queued_alerts(tmp_path):
    h = make(tmp_path)
    await enabled(h, alert())
    rewrite(h, tmp_path, max_per_hour=6)
    assert len(alert_jobs(h)) == 1 and h.alert_book.chains()[0].state == "pending"


# ------------------------------------------------------- baselines

async def test_a_valid_empty_book_after_a_restart_is_not_a_baseline(tmp_path):
    h = make(tmp_path)
    assert await h.poll_alerts()                        # the baseline: nothing active
    assert json.loads(h.store.kv_get("nws_alert_book"))["chains"] == []
    h.store.close()
    h2 = make(tmp_path)
    h2.nws.alerts = [alert()]
    assert await h2.poll_alerts()
    assert len(alert_jobs(h2)) == 1


@pytest.mark.parametrize("stored", ["", "{not json", "[]", "null"])
async def test_a_missing_or_unreadable_book_is_a_baseline(tmp_path, stored):
    h = make(tmp_path)
    assert await h.poll_alerts()                        # the signature is stored
    h.store.kv_set("nws_alert_book", stored)
    h.store.close()
    h2 = make(tmp_path)
    h2.nws.alerts = [alert()]
    assert await h2.poll_alerts()
    assert alert_jobs(h2) == []
    assert h2.alert_book.active(0)[0].reason == "baseline"
    h2.nws.alerts = [alert(), alert(2, age=10)]         # the next poll announces
    h2.alerts_polled = None
    await h2.poll_alerts()
    assert [j.label for j in alert_jobs(h2)] == ["alert:" + code_of(2)]


# ------------------------------------------------------------------ failures

async def test_failures_count_and_the_third_notifies(hub):
    hub.nws.fail = True
    for n in (1, 2):
        assert not await hub.poll_alerts()
        assert hub.alerts_fail_n == n and hub.alerts_error == "NWS alerts failed (HTTP 503)"
        assert not hub.notes
    await hub.poll_alerts()
    assert hub.notes == [("alerts_failing", "NOAA alerts: 3 checks in a row failed", "alerts-fail",
                          6 * 3600)]
    hub.nws.fail = False
    await hub.poll_alerts()
    assert hub.alerts_fail_n == 0 and hub.alerts_error is None


async def test_clock_skew_is_measured_and_reported(hub):
    hub.nws.skew = -10
    await hub.poll_alerts()
    assert 9 <= hub.alerts_skew_s <= 11 and not hub.notes
    hub.nws.skew = 400                                  # the NWS clock is ahead of ours
    await hub.poll_alerts()
    assert -401 <= hub.alerts_skew_s <= -399
    (event, text, key, every) = hub.notes[0]
    assert (event, key, every) == ("alerts_clock", "alerts-clock", 6 * 3600) and "behind" in text


async def test_freshness_uses_the_nws_clock(hub):
    hub.nws.skew = 3600                                 # our clock an hour slow
    await enabled(hub, alert(age=-3600 + 60))           # sent a minute ago, NWS time
    assert len(alert_jobs(hub)) == 1


async def test_an_event_allowlist_picks_what_is_announced(tmp_path):
    h = make(tmp_path, events=["Freeze Warning"])
    await enabled(h, alert(1, event="Freeze Warning", severity="Moderate"),
                  alert(2, event="Tornado Warning", severity="Extreme"))
    (job,) = alert_jobs(h)
    assert job.text.startswith("WX: Freeze Warning, ")
    assert say(h).startswith("selected alerts as of ")


async def test_changing_the_event_allowlist_takes_a_new_baseline(tmp_path):
    h = make(tmp_path)
    await enabled(h)
    sig = h.store.kv_get("nws_alert_sig")
    h.cfg["weather"]["alerts"]["events"] = []           # empty: no change, no baseline
    assert h._alerts_sig(h.cfg["weather"]["alerts"]) == sig
    # the 2.9.0 signature, written before the key existed: upgrading keeps it
    old = {k: v for k, v in h.cfg["weather"]["alerts"].items() if k != "events"}
    assert sig == json.dumps([sorted(z["code"] for z in old["zones"]),
                              sorted(old["severities"]), old["channel"]])
    h.cfg["weather"]["alerts"]["events"] = ["Freeze Warning"]
    h.nws.alerts = [alert(event="Freeze Warning", severity="Moderate")]
    h.alerts_polled = None
    await h.poll_alerts()
    assert alert_jobs(h) == []
    (c,) = h.alert_book.active(time.time())
    assert (c.state, c.reason) == ("seen", "baseline")


# ------------------------------------------------------------------- !alerts

def say(h):
    return render("{alerts}", h.engine.context(), BUILTINS)


async def test_alerts_text_without_areas(tmp_path):
    h = make(tmp_path, enabled=False, channel="", zones=[])
    assert say(h) == "no weather alert areas are set up"
    assert h.nws.calls == []


async def test_alerts_text_when_fresh_does_not_fetch(hub):
    hub.nws.alerts = [alert()]
    await hub.poll_alerts()
    calls = len(hub.nws.calls)
    text = say(hub)
    assert text.startswith("Extreme/Severe alerts as of ")
    assert "Flood Warning (Douglas, CO) til" in text
    assert len(hub.nws.calls) == calls


async def test_alerts_text_when_stale_refreshes_once_and_never_announces(hub):
    await enabled(hub)
    hub.alerts_ok_at = time.time() - 400
    hub.nws.alerts = [alert()]
    calls = len(hub.nws.calls)
    text = say(hub)
    assert "Flood Warning (Douglas, CO)" in text and len(hub.nws.calls) == calls + 1
    assert alert_jobs(hub) == [] and len(hub.alert_book) == 0   # the real book is untouched
    say(hub)
    assert len(hub.nws.calls) == calls + 1              # at most once a minute
    # the loop still announces it: it is new to the real book
    hub.alerts_polled = None
    await hub.poll_alerts()
    assert len(alert_jobs(hub)) == 1


async def test_alerts_text_when_nws_is_down(hub):
    hub.nws.fail = True
    assert say(hub) == "alerts unavailable"
    hub.nws.fail = False
    await hub.poll_alerts()
    assert say(hub).startswith("no Extreme/Severe alerts in 1 area as of ")
    hub.cfg["weather"]["alerts"]["severities"] = ["Extreme", "Severe", "Moderate", "Minor"]
    assert say(hub).startswith("no active alerts in 1 area as of ")


async def test_alerts_works_with_announcements_off(tmp_path):
    h = make(tmp_path, enabled=False)
    h.nws.alerts = [alert()]
    assert "Flood Warning" in say(h)
    assert not h._alerts_poll_due()


# ------------------------------------------------------------- mailbox

async def test_alerts_check_sends_nothing_and_is_rate_limited(hub):
    await enabled(hub)
    hub.nws.alerts = [alert()]
    out = await hub.execute("alerts_check", {})
    assert out["would_announce"] == [code_of()]
    assert [a["code"] for a in out["active"]] == [code_of()]
    assert set(out["active"][0]) == {"code", "event", "severity", "area", "expires", "state",
                                     "reason", "heard_from"}
    assert alert_jobs(hub) == [] and len(hub.alert_book) == 0
    with pytest.raises(ValueError, match="try again"):
        await hub.execute("alerts_check", {})


async def test_alert_zone(hub):
    assert await hub.execute("alert_zone", {"code": "coc439"}) == {
        "zone": {"code": "COC439", "name": "Douglas", "state": "CO", "kind": "county"}}
    with pytest.raises(ValueError, match="no zone"):
        await hub.execute("alert_zone", {"code": "COC001"})
    with pytest.raises(ValueError, match="not a zone code"):
        await hub.execute("alert_zone", {"code": "../points/1,2"})
    assert ("zone", "../points/1,2") not in hub.nws.calls


async def test_alert_zones_uses_the_cache_skips_non_us_and_takes_25_cells(hub):
    # 30 cells with 2 nodes each, one with 3; and nodes in London and at 0,0
    for i in range(30):
        for k in range(3 if i == 5 else 2):
            hub.store.upsert_node("%02x%02x" % (i, k) + "0" * 60, lat=37.0 + i / 10,
                                  lon=-105.0, name="n")
    hub.store.upsert_node("ee" * 32, lat=51.5, lon=-0.1, name="london")
    hub.store.upsert_node(PUB, lat=40.0, lon=-80.0, name="me")     # its own advert: not a node
    hub.store.upsert_node("dd" * 32, lat=38.0, lon=-105.0, name="old",
                          heard=int(time.time()) - 31 * 86400)       # too old
    own = (39.8, -105.2)
    cached = (37.5, -105.0)
    (hub.data_dir / "nws_zones.json").write_text(json.dumps({"cells": {
        "37.5,-105.0": {"at": time.time() - 86400, "zones": [
            {"code": "COC491", "name": "Broomfield", "state": "CO", "kind": "county"},
            {"code": "bad", "name": "x"}]},
        "37.6,-105.0": {"at": time.time() - 40 * 86400, "zones": []}}}))   # expired
    hub.nws.points = {own: [Zone("COC439", "Douglas", "CO", "county")],
                      (39.3, -105.0): [Zone("COC439", "Douglas", "CO", "county"),
                                      Zone("COZ119", "Douglas", "CO", "forecast")]}
    assert await hub.execute("alert_zones", {}) == {"started": True}
    with pytest.raises(ValueError, match="already"):
        await hub.execute("alert_zones", {})
    await hub._suggest_task
    looked = [c[1] for c in hub.nws.calls if c[0] == "points"]
    assert len(looked) == 24 and own in looked and cached not in looked
    assert (51.5, -0.1) not in looked and (40.0, -80.0) not in looked
    assert hub.alert_suggest_job == {"state": "done", "done": 25, "total": 25, "error": None}
    sug = hub.alert_suggestions
    assert sug[0] == {"code": "COC439", "name": "Douglas", "state": "CO", "kind": "county",
                      "nodes": 2, "own": True}
    assert {s["code"] for s in sug} == {"COC439", "COZ119", "COC491"}
    cache = json.loads((hub.data_dir / "nws_zones.json").read_text())["cells"]
    assert (37.6, -105.0) in looked                      # its cached answer had expired
    assert cache["37.6,-105.0"]["at"] > time.time() - 60
    assert cache["37.5,-105.0"]["zones"][0]["code"] == "COC491"
    assert len(cache["37.5,-105.0"]["zones"]) == 1
    assert cache["39.8,-105.2"]["zones"][0]["code"] == "COC439"
    # a second run asks NWS for nothing: empty answers are cached too
    hub.nws.calls.clear()
    await hub.execute("alert_zones", {})
    await hub._suggest_task
    assert hub.nws.calls == []


async def test_alert_zones_without_own_position(tmp_path):
    h = make(tmp_path, include_own_position=False)
    h.store.upsert_node("aa" * 32, lat=37.0, lon=-105.0, name="n")
    await h.execute("alert_zones", {})
    await h._suggest_task
    assert [c[1] for c in h.nws.calls] == [(37.0, -105.0)]


async def test_an_oversized_zone_cache_is_ignored(hub):
    (hub.data_dir / "nws_zones.json").write_text(" " * (512 * 1024))
    assert hub._load_zones_cache() == {}


# ------------------------------------------------------------------- runtime

async def test_runtime_shape(hub):
    await enabled(hub, alert())
    hub._write_runtime()
    rt = json.loads((hub.data_dir / "runtime.json").read_text())["alerts"]
    assert set(rt) == {"enabled", "configured", "checked_at", "ok_at", "error", "clock_skew_s",
                       "zones", "sent_last_hour", "max_per_hour", "active", "suggestions",
                       "suggest_job"}
    assert rt["enabled"] is True and rt["configured"] is True and rt["zones"] == 1
    assert rt["max_per_hour"] == 4 and rt["sent_last_hour"] == 0 and rt["error"] is None
    assert isinstance(rt["ok_at"], int) and isinstance(rt["checked_at"], int)
    assert rt["suggestions"] == [] and rt["suggest_job"]["state"] == "idle"
    (a,) = rt["active"]
    assert a == {"code": code_of(), "event": "Flood Warning", "severity": "Severe",
                 "area": "Douglas, CO", "expires": a["expires"], "state": "pending",
                 "reason": "", "heard_from": ""}
    assert isinstance(a["expires"], int)


def test_alerts_is_a_documented_built_in():
    from openhop_openbot.engine.builtins import HELP
    assert "alerts" in BUILTINS and HELP["alerts"]
