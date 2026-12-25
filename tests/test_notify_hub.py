"""Operator notifications through the hub: what triggers them and where they go."""

import json

import pytest

from openhop_openbot import __version__
from openhop_openbot.hub import Hub
from openhop_openbot.mesh.frames import region_key

from .helpers import chan_hash, channel_msg, grp_frame
from .test_hub import FakeClient

ADMIN = "ab" * 32


def make_hub(tmp_path, events=("update", "ignored", "started", "problems"), **extra):
    cfg = {"channels": [{"idx": 1, "name": "#bot"}, {"idx": 2, "name": "#ops"}],
           "limits": {"user_cooldown_s": 0, "tx_max_per_min": 100, "max_packet_bytes": 255},
           "notify": {"targets": [{"kind": "channel", "channel": "#ops", "region": "#co-den"},
                                  {"kind": "dm", "pubkey": ADMIN, "name": "zane"}],
                      "events": {e: True for e in events}, "max_per_hour": 20},
           **extra}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    h = Hub(tmp_path / "config.json", tmp_path)
    h.client = FakeClient()
    h.slots = {1: {"name": "#bot", "ok": True}, 2: {"name": "#ops", "ok": True}}
    h.correlator.channel_hashes[1] = chan_hash("#bot")
    h._contacts = {bytes.fromhex(ADMIN)[:6]: "zane"}
    h.node.update(name="openbot")
    return h


def notes(h):
    return [j for j in h.tx._jobs if j.kind == "notify"]


async def deliver(h, text):
    raw, pl = grp_frame(text)
    await h._on_raw_frame(raw, 6.0, -90)
    await h._on_message(channel_msg(text, pl))


def test_channel_and_dm_targets(tmp_path):
    h = make_hub(tmp_path)
    h.notify("started", version="1.0", node="hello")
    ch, dm = notes(h)
    text = "OpenBot 1.0 started on hello"
    assert ch.channel_idx == 2 and ch.scope == region_key("#co-den") and ch.text == text
    assert dm.dm_prefix == bytes.fromhex(ADMIN)[:6] and dm.text == text


def test_an_admin_who_is_not_a_contact_is_reported(tmp_path):
    h = make_hub(tmp_path)
    h._contacts = {}
    out = h.notify("started", version="1.0", node="hello")
    assert out["sent"] == 1 and "not a contact" in out["failed"][0]
    assert any(a["kind"] == "error" and "zane" in a.get("detail", "") for a in h.activity)


def test_started_is_sent_once_per_run(tmp_path):
    h = make_hub(tmp_path)
    h._notify_started()
    h._notify_started()
    assert len(notes(h)) == 2 and __version__ in notes(h)[0].text


async def test_a_banned_sender_is_reported_once_a_day(tmp_path):
    h = make_hub(tmp_path, bans=[{"pattern": "^spammer$"}])
    await deliver(h, "spammer: !ping")
    await deliver(h, "spammer: !ping")
    texts = [j.text for j in notes(h)]
    assert len(texts) == 2 and "spammer" in texts[0]          # one message, two targets


async def test_an_automatic_ban_then_ignored_commands_notify_once(tmp_path):
    h = make_hub(tmp_path, limits={"user_cooldown_s": 0, "tx_max_per_min": 100,
                                   "user_max_requests": 1, "user_window_s": 600,
                                   "max_packet_bytes": 255},
                 auto_ban={"enabled": True, "strikes": 1, "window_s": 600, "ban_h": 2})
    await deliver(h, "bob: !ping")
    await deliver(h, "bob: !path")                            # auto-ban: one notice
    await deliver(h, "bob: !help")                            # now ignored: no second one
    assert len(notes(h)) == 2


async def test_an_automatic_ban_is_reported(tmp_path):
    h = make_hub(tmp_path, limits={"user_cooldown_s": 0, "tx_max_per_min": 100,
                                   "user_max_requests": 1, "user_window_s": 600},
                 auto_ban={"enabled": True, "strikes": 1, "window_s": 600, "ban_h": 2})
    await deliver(h, "bob: !ping")                            # answered
    await deliver(h, "bob: !path")                            # over the cap: strike 1 -> ban
    assert any("bob" in j.text and "ban" in j.text.lower() for j in notes(h))


def test_update_is_announced_once_per_version(tmp_path):
    h = make_hub(tmp_path)
    latest = {"version": "99.0.0", "tag": "v99.0.0", "url": "https://github.com/x"}
    h.check_update(fetch=lambda: latest)
    assert len(notes(h)) == 2 and "99.0.0" in notes(h)[0].text
    h.check_update(fetch=lambda: latest)
    assert len(notes(h)) == 2
    assert h.update_info["latest"] == "99.0.0" and h.update_info["available"] is True
    h2 = make_hub(tmp_path)                                   # survives a restart
    h2.check_update(fetch=lambda: latest)
    assert not notes(h2)


def test_update_not_marked_while_notifications_are_off(tmp_path):
    h = make_hub(tmp_path, events=())
    latest = {"version": "99.0.0", "tag": "v99.0.0", "url": "https://github.com/x"}
    h.check_update(fetch=lambda: latest)
    assert not notes(h)
    h2 = make_hub(tmp_path)                                   # turned on later: still told
    h2.check_update(fetch=lambda: latest)
    assert len(notes(h2)) == 2


def test_no_update_when_running_the_latest(tmp_path):
    h = make_hub(tmp_path)
    h.check_update(fetch=lambda: {"version": __version__, "tag": "v" + __version__, "url": ""})
    assert not notes(h) and h.update_info["available"] is False


def test_a_failed_update_check_is_recorded_not_sent(tmp_path):
    from openhop_openbot.services.github import GitHubError
    h = make_hub(tmp_path)

    def boom():
        raise GitHubError("HTTP 403 API rate limit exceeded")

    h.check_update(fetch=boom)
    assert not notes(h) and "rate limit" in h.update_info["error"]


def test_new_config_problems_are_reported_without_their_text(tmp_path):
    secret = "00112233445566778899aabbccddeeff"
    h = make_hub(tmp_path)
    cfg = json.loads((tmp_path / "config.json").read_text())
    cfg["node"] = {"path_hash_bytes": 9}
    cfg["channels"].append({"idx": "x", "name": "Ops", "secret": secret})
    cfg["bans"] = [{"pattern": "(unclosed"}]
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    assert h._reload_config()
    texts = [j.text for j in notes(h)]
    assert texts and all("3 new config problems" in t for t in texts)
    assert not any(secret in t or "unclosed" in t for t in texts)


def test_an_unreadable_config_does_not_make_old_problems_new(tmp_path):
    import os
    h = make_hub(tmp_path)
    cfg = json.loads((tmp_path / "config.json").read_text())
    cfg["node"] = {"path_hash_bytes": 9}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg))
    assert h._reload_config()
    n = len(notes(h))
    h.notifier._last.clear()                                   # repeat window passed
    path.write_text("{not json")
    os.utime(path, ns=(1, 1))
    h._reload_config()
    path.write_text(json.dumps(cfg))
    assert h._reload_config()
    assert len(notes(h)) == n


def test_repeated_tx_failures_are_reported_once(tmp_path):
    from openhop_openbot.mesh.txqueue import TxJob
    h = make_hub(tmp_path)
    for _ in range(5):
        h._on_tx_result(TxJob(text="x", channel_idx=1, kind="reply"), False, "refused")
    assert len(notes(h)) == 2
    h._on_tx_result(TxJob(text="x", channel_idx=1, kind="notify"), False, "refused")
    assert len(notes(h)) == 2                                  # its own failures never loop


async def test_corescope_failing_three_times_is_reported(tmp_path):
    from .test_scope_regions import FakeCoreScope
    h = make_hub(tmp_path, corescope={"enabled": True, "base_url": "https://cs.example"})
    h.engine.corescope = FakeCoreScope(error="HTTP 503 down")
    for _ in range(3):
        with pytest.raises(ValueError):
            await h.refresh_corescope_regions()
    assert len([j for j in notes(h) if "CoreScope" in j.text]) == 2


async def test_test_action_and_runtime(tmp_path):
    h = make_hub(tmp_path, events=())
    res = await h.execute("notify_test", {})
    assert res["sent"] == 2 and len(notes(h)) == 2
    h._contacts_list = [{"name": "zane", "pubkey": ADMIN}]
    h._write_runtime()
    rt = json.loads((tmp_path / "runtime.json").read_text())
    assert rt["contacts"] == [{"name": "zane", "pubkey": ADMIN}]
    assert rt["notify"]["sent"] == 1 and "update" in rt


def test_update_check_is_off_with_the_update_event_off(tmp_path):
    h = make_hub(tmp_path, events=("ignored",))
    assert not h._update_due(1_800_000_000)
    h2 = make_hub(tmp_path)                                    # all events on
    assert h2._update_due(1_800_000_000)
    h2.update_info["checked_at"] = 1_800_000_000 - 60
    assert not h2._update_due(1_800_000_000)
    h2.update_info["checked_at"] = 1_800_000_000 - 6 * 3600
    assert h2._update_due(1_800_000_000)


def test_github_never_gets_the_operators_contact(tmp_path, monkeypatch):
    import openhop_openbot.hub as hubmod
    h = make_hub(tmp_path, weather={"contact": "op@example.com"})
    seen = {}
    monkeypatch.setattr(hubmod, "latest_release",
                        lambda repo, user_agent: seen.setdefault("ua", user_agent))
    h._fetch_latest()
    assert seen["ua"] == "openhop-openbot/" + __version__


def test_update_waits_for_the_companion(tmp_path):
    h = make_hub(tmp_path)
    latest = {"version": "99.0.0", "tag": "v99.0.0", "url": ""}
    h.client.is_connected = lambda: False
    h.check_update(fetch=lambda: latest)
    assert not notes(h) and "update_version" not in h.notify_state
    h.client.is_connected = lambda: True
    h.check_update(fetch=lambda: latest)
    assert len(notes(h)) == 2


async def test_announcements_queue_on_the_event_loop_thread(tmp_path):
    import threading
    h = make_hub(tmp_path, announcements=[{"id": "a1", "channel": "#bot", "region": "",
                                           "schedule": "every 3600", "text": "hello"}])
    loop_thread = threading.get_ident()
    seen = []
    real = h.tx.put
    h.tx.put = lambda job: (seen.append(threading.get_ident()), real(job))[1]
    assert (await h.execute("announce_now", {"id": "a1"}))["queued"] is True
    assert seen == [loop_thread]


# ------------------------------------------- per-notification destinations --

def new_hub(tmp_path, notices, targets=None, quiet=None, **extra):
    """A hub on the per-notification config shape."""
    cfg = {"channels": [{"idx": 1, "name": "#bot"}, {"idx": 2, "name": "#ops"},
                        {"idx": 3, "name": "#openbot"}],
           "limits": {"user_cooldown_s": 0, "tx_max_per_min": 100, "max_packet_bytes": 255},
           "notify": {"targets": targets or [
               {"kind": "channel", "channel": "#ops", "id": "ops"},
               {"kind": "channel", "channel": "#openbot", "id": "openbot", "default": False}],
               "notices": notices, "max_per_hour": 20,
               "quiet_hours": quiet or {"enabled": False}},
           **extra}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    h = Hub(tmp_path / "config.json", tmp_path)
    h.client = FakeClient()
    h.slots = {1: {"name": "#bot", "ok": True}, 2: {"name": "#ops", "ok": True},
               3: {"name": "#openbot", "ok": True}}
    h.node.update(name="openbot")
    return h


def at(h, hour, minute=0):
    from datetime import datetime
    h._local_now = lambda: datetime(2026, 1, 1, hour, minute)


def test_new_channels_can_go_to_openbot_while_the_rest_stay_on_the_ops_channel(tmp_path):
    h = new_hub(tmp_path, {"channel_found": {"enabled": True, "to": ["openbot"]},
                           "started": {"enabled": True}})
    h.notify("channel_found", key="#greeley", channel="#greeley", why="seen in chat")
    h._notify_started()
    found, started = notes(h)
    assert found.channel_idx == 3 and "#greeley" in found.text
    assert started.channel_idx == 2 and "started" in started.text


def test_own_wording_is_used_and_logged(tmp_path):
    h = new_hub(tmp_path, {"started": {"enabled": True, "text": "{node} is up ({version})"}})
    h._notify_started()
    assert notes(h)[0].text == "openbot is up (%s)" % __version__
    log = [a for a in h.activity if a["kind"] == "notify"]
    assert log[-1]["detail"] == "started" and log[-1]["text"] == notes(h)[0].text


def test_a_protected_channel_is_never_a_destination(tmp_path):
    h = new_hub(tmp_path, {"started": {"enabled": True}},
                targets=[{"kind": "channel", "channel": "Public", "id": "pub"}])
    assert h.notify("started", version="1", node="x")["why"] == "no targets" and not notes(h)


QUIET = {"enabled": True, "start": "22:00", "end": "07:00"}


def test_quiet_hours_hold_a_notification_across_a_restart(tmp_path):
    h = new_hub(tmp_path, {"started": {"enabled": True}}, quiet=QUIET)
    at(h, 23)
    out = h.notify("started", version="1", node="x")
    assert out["why"] == "held" and not notes(h)
    assert json.loads((tmp_path / "notify_state.json").read_text())["held"][0]["notice"] == \
        "started"
    h.flush_held()
    assert not notes(h)                                        # still quiet

    h2 = new_hub(tmp_path, {"started": {"enabled": True}}, quiet=QUIET)     # restarted
    at(h2, 7)
    h2.flush_held()
    assert [j.text for j in notes(h2)] == ["OpenBot 1 started on x"]
    assert notes(h2)[0].channel_idx == 2
    assert json.loads((tmp_path / "notify_state.json").read_text())["held"] == []
    h2.flush_held()
    assert len(notes(h2)) == 1


def test_a_held_notification_still_goes_through_the_send_queue_and_its_cap(tmp_path):
    h = new_hub(tmp_path, {"channel_found": {"enabled": True}}, quiet=QUIET)
    h.notifier.max_per_hour = 2
    at(h, 23)
    for i in range(5):
        h.notify("channel_found", key="#c%d" % i, channel="#c%d" % i, why="x")
    at(h, 8)
    h.flush_held()
    assert len(notes(h)) == 2 and all(j.kind == "notify" for j in notes(h))
    assert len(h.notifier.held) == 3


def test_turned_off_nothing_is_held_for_later(tmp_path):
    h = new_hub(tmp_path, {"started": {"enabled": True}}, quiet=QUIET, active=False)
    at(h, 23)
    out = h.notify("started", version="1", node="x")
    assert not h.notifier.held and not out.get("held")
    at(h, 8)
    h.flush_held()
    assert not notes(h)


def test_turning_off_cancels_held_notifications(tmp_path):
    h = new_hub(tmp_path, {"started": {"enabled": True}}, quiet=QUIET)
    at(h, 23)
    h.notify("started", version="1", node="x")
    assert len(h.notifier.held) == 1
    h._turn_off()
    assert not h.notifier.held
    assert json.loads((tmp_path / "notify_state.json").read_text())["held"] == []
    at(h, 8)
    h.flush_held()
    assert not notes(h)


def test_held_notifications_from_before_a_restart_are_dropped_if_the_bot_starts_off(tmp_path):
    h = new_hub(tmp_path, {"started": {"enabled": True}}, quiet=QUIET)
    at(h, 23)
    h.notify("started", version="1", node="x")
    h2 = new_hub(tmp_path, {"started": {"enabled": True}}, quiet=QUIET, active=False)
    assert not h2.notifier.held


def test_held_notifications_wait_for_the_companion_and_the_radio(tmp_path):
    h = new_hub(tmp_path, {"started": {"enabled": True}}, quiet=QUIET)
    at(h, 23)
    h.notify("started", version="1", node="x")
    at(h, 8)
    h.client.is_connected = lambda: False
    h.flush_held()
    assert len(h.notifier.held) == 1 and not notes(h)
    h.client.is_connected = lambda: True
    slots, h.slots = h.slots, {}                              # connected, slots not read yet
    h.flush_held()
    assert len(h.notifier.held) == 1 and not notes(h)
    h.slots = slots
    h.flush_held()
    assert len(notes(h)) == 1 and not h.notifier.held


def test_a_backlog_is_released_a_few_frames_at_a_time(tmp_path):
    """Eight frames a minute leave the send queue and older ones go stale."""
    h = new_hub(tmp_path, {"channel_found": {"enabled": True}}, quiet=QUIET)
    at(h, 23)
    for i in range(12):
        h.notify("channel_found", key="#c%d" % i, channel="#c%d" % i, why="x")
    at(h, 8)
    h.flush_held()
    assert len(notes(h)) == 4 and len(h.notifier.held) == 8
    h.flush_held()                                            # the first four still wait
    assert len(notes(h)) == 4 and len(h.notifier.held) == 8
    h.tx._jobs.clear()                                        # ... and now they have gone out
    h.flush_held()
    assert len(notes(h)) == 4 and len(h.notifier.held) == 4


def test_a_slow_send_queue_gets_held_notifications_one_at_a_time(tmp_path):
    """With tx_max_per_min at 2, four at once would leave two to go stale."""
    h = new_hub(tmp_path, {"channel_found": {"enabled": True}}, quiet=QUIET,
                limits={"user_cooldown_s": 0, "tx_max_per_min": 2, "max_packet_bytes": 255})
    at(h, 23)
    for i in range(6):
        h.notify("channel_found", key="#c%d" % i, channel="#c%d" % i, why="x")
    at(h, 8)
    h.flush_held()
    assert len(notes(h)) == 1 and len(h.notifier.held) == 5


def test_a_private_destination_never_falls_back_to_the_hashtag_channel(tmp_path):
    """'openbot' was a private channel; its slot was reused. Its notices must
    not go out on '#openbot', which anyone can read."""
    h = new_hub(tmp_path, {"started": {"enabled": True}},
                targets=[{"kind": "channel", "channel": "openbot", "id": "p"}])
    out = h.notify("started", version="1", node="x")
    assert out["sent"] == 0 and not notes(h)
    assert "openbot" in out["failed"][0] and "exact" in out["failed"][0]
    h.slots[5] = {"name": "OpenBot", "ok": True}              # the private slot, any case
    assert h.notify("started", version="1", node="x")["sent"] == 1
    assert notes(h)[0].channel_idx == 5


def test_runtime_reports_quiet_hours_and_per_notification_counts(tmp_path):
    h = new_hub(tmp_path, {"started": {"enabled": True}, "banned": {"enabled": True}},
                quiet=QUIET)
    at(h, 12)
    h.notify("started", version="1", node="x")
    at(h, 23)
    h.notify("banned", key="bob", sender="bob", reason="flood")
    rt = h.runtime_payload()["notify"]
    assert rt["quiet"] is True and rt["held"] == 1
    assert rt["notices"]["started"]["sent"] == 1 and "banned" not in rt["notices"]


def test_an_update_held_for_quiet_hours_is_reported_once(tmp_path):
    """Held counts as told: the next release check must not hold or send it again."""
    h = new_hub(tmp_path, {"update_available": {"enabled": True}}, quiet=QUIET)
    latest = {"version": "99.0.0", "tag": "v99.0.0", "url": ""}
    at(h, 23)
    h.check_update(fetch=lambda: latest)
    h.check_update(fetch=lambda: latest)
    assert len(h.notifier.held) == 1
    assert "update_version" not in h.notify_state             # not told yet: only held
    at(h, 8)
    h.flush_held()
    assert h.notify_state["update_version"] == "99.0.0"
    assert json.loads((tmp_path / "notify_state.json").read_text())["update_version"] == \
        "99.0.0"
    h.check_update(fetch=lambda: latest)
    assert len(notes(h)) == 1 and "99.0.0" in notes(h)[0].text


def test_an_update_whose_held_notice_was_discarded_is_still_reported(tmp_path):
    """Turning the bot off cancels what was held; the version must not count
    as told, or its notice would never be sent."""
    h = new_hub(tmp_path, {"update_available": {"enabled": True}}, quiet=QUIET)
    latest = {"version": "99.0.0", "tag": "v99.0.0", "url": ""}
    at(h, 23)
    h.check_update(fetch=lambda: latest)
    h._turn_off()
    at(h, 8)
    h.flush_held()
    assert not notes(h)
    h.check_update(fetch=lambda: latest)
    assert len(notes(h)) == 1 and "99.0.0" in notes(h)[0].text


def test_a_newer_neighbour_held_for_quiet_hours_is_reported_once(tmp_path):
    h = new_hub(tmp_path, {"update_nearby": {"enabled": True}}, quiet=QUIET)
    at(h, 23)
    h._peer_version_notice("hilltop", "99.0.0")
    h._peer_version_notice("hilltop", "99.0.0")
    assert len(h.notifier.held) == 1 and "peer_version" not in h.notify_state
    at(h, 8)
    h.flush_held()
    assert h.notify_state["peer_version"] == "99.0.0"
    h._peer_version_notice("hilltop", "99.0.0")
    assert len(notes(h)) == 1


def test_a_held_older_neighbour_never_winds_the_told_version_back(tmp_path):
    """Two neighbours heard in quiet hours: the newer was told, so the older
    must neither be held after it nor overwrite what was recorded."""
    h = new_hub(tmp_path, {"update_nearby": {"enabled": True}}, quiet=QUIET)
    at(h, 23)
    h._peer_version_notice("hilltop", "99.1.0")
    h._peer_version_notice("valley", "99.0.0")
    assert [x["meta"]["peer_version"] for x in h.notifier.held] == ["99.1.0"]
    at(h, 8)
    h.flush_held()
    assert h.notify_state["peer_version"] == "99.1.0" and len(notes(h)) == 1
    h._peer_version_notice("hilltop", "99.1.0")
    assert len(notes(h)) == 1


def test_recorded_versions_only_move_forward_when_held_notices_go_out(tmp_path):
    h = new_hub(tmp_path, {"update_nearby": {"enabled": True}}, quiet=QUIET)
    at(h, 23)
    h._peer_version_notice("valley", "99.0.0")
    h._peer_version_notice("hilltop", "99.1.0")           # newer: held as well
    h.notifier.held.reverse()                             # whatever order they go out in
    at(h, 8)
    h.flush_held()
    assert h.notify_state["peer_version"] == "99.1.0"


def test_a_held_update_notice_is_dropped_once_that_version_is_running(tmp_path):
    """Found at 23:00 and held; installed overnight. At 08:00 the bot must not
    announce the version it is already running."""
    (tmp_path / "notify_state.json").write_text(json.dumps({"held": [
        {"notice": "update_available", "key": None, "at": 4102444800.0, "counted": False,
         "text": "OpenBot %s is out (running 0.0.1). Update from the plugin page." % __version__,
         "meta": {"update_version": __version__}},
        {"notice": "update_available", "key": None, "at": 4102444800.0, "counted": False,
         "text": "OpenBot 999.0.0 is out", "meta": {"update_version": "999.0.0"}}]}))
    h = new_hub(tmp_path, {"update_available": {"enabled": True}}, quiet=QUIET)
    assert [x["meta"]["update_version"] for x in h.notifier.held] == ["999.0.0"]
