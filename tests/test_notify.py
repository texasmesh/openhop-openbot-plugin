"""Operator notifications: the update check, the notifier, config, and the hub."""

import json

import pytest

from openhop_openbot.config import validate
from openhop_openbot.engine.notify import HELD_MAX, NOTICES, Notifier, render
from openhop_openbot.services.github import GitHubError, latest_release, newer, repository

ADMIN = "ab" * 32


# ------------------------------------------------------------------ versions

@pytest.mark.parametrize("a,b", [
    ("1.6.0", "1.5.0"), ("v1.10.0", "1.9.9"), ("1.6.0", "1.6.0-rc.1"), ("1.6.0", "1.6.0rc1"),
    ("1.6.0+edge.3", "1.6.0"), ("1.6.1", "1.6.0+edge.99"), ("2.0", "1.99.99"),
    ("1.6.0-rc.2", "1.6.0-rc.1"), ("1.6.0b1", "1.6.0a9"),
])
def test_newer(a, b):
    assert newer(a, b) and not newer(b, a)


def test_post_releases_and_numeric_local_segments():
    assert newer("1.6.0.post1", "1.6.0") and newer("1.6.1", "1.6.0.post3")
    assert newer("1.6.0+edge.10", "1.6.0+edge.9")


@pytest.mark.parametrize("a,b", [("1.6.0", "1.6.0"), ("v1.6.0", "1.6"), ("junk", "1.0.0"),
                                 ("1.0.0", "junk"), ("", "")])
def test_not_newer(a, b):
    assert not newer(a, b)


# ------------------------------------------------------------- GitHub check

class FakeGet:
    def __init__(self, status=200, data=None):
        self.status, self.data, self.calls = status, data, []

    def __call__(self, url, headers, timeout):
        self.calls.append((url, headers))
        if isinstance(self.data, Exception):
            raise self.data
        return self.status, self.data


def rel(tag, draft=False, pre=False, wheel=True):
    whl = "openhop_openbot_plugin-%s-py3-none-any.whl" % tag.lstrip("v")
    assets = [{"name": whl}] if wheel else []
    return {"tag_name": tag, "draft": draft, "prerelease": pre, "assets": assets,
            "html_url": "https://github.com/o/r/releases/tag/" + tag}


def test_latest_release_is_the_highest_stable_one_with_a_wheel():
    get = FakeGet(data=[rel("edge", pre=True), rel("v1.7.0", draft=True), rel("v1.6.0"),
                        rel("v1.10.0", wheel=False), rel("v1.5.0"), rel("v2.0.0-rc.1", pre=True)])
    out = latest_release("texasmesh/openhop-openbot-plugin", user_agent="ua", get=get)
    assert {k: out[k] for k in ("version", "tag", "url")} == {
        "version": "1.6.0", "tag": "v1.6.0", "url": "https://github.com/o/r/releases/tag/v1.6.0"}
    url, headers = get.calls[0]
    assert url.startswith("https://api.github.com/repos/texasmesh/openhop-openbot-plugin/releases")
    assert headers["User-Agent"] == "ua"


def test_no_stable_release_is_none():
    assert latest_release("o/r", get=FakeGet(data=[rel("edge", pre=True)])) is None


@pytest.mark.parametrize("status,data", [(403, {"message": "API rate limit exceeded"}),
                                         (404, {"message": "Not Found"}), (200, {"x": 1}),
                                         (200, OSError("timed out"))])
def test_github_failures_raise(status, data):
    with pytest.raises(GitHubError):
        latest_release("o/r", get=FakeGet(status, data))


def test_repository_from_openhop_state(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    assert repository(data) == "texasmesh/openhop-openbot-plugin"            # no state.json
    (tmp_path / "state.json").write_text(json.dumps({"repository": "someone/fork"}))
    assert repository(data) == "someone/fork"
    (tmp_path / "state.json").write_text(json.dumps({"repository": "../../etc"}))
    assert repository(data) == "texasmesh/openhop-openbot-plugin"
    (tmp_path / "state.json").write_text("not json")
    assert repository(data) == "texasmesh/openhop-openbot-plugin"


# ----------------------------------------------------------------- notifier

OPS = {"kind": "channel", "channel": "#ops", "region": "", "id": "ops"}
ZANE = {"kind": "dm", "pubkey": ADMIN, "name": "zane", "id": "zane"}
BOT = {"kind": "channel", "channel": "#openbot", "region": "", "id": "bot", "default": False}
HOOK = {"kind": "webhook", "name": "ops-hook", "url": "https://example.invalid/hook",
        "format": "generic", "id": "hook"}


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t
        self.minute = 12 * 60               # minute of the day, node time

    def __call__(self):
        return self.t


def notifier(on=("update_available", "ignored", "started", "config_problems"), targets=None,
             cap=6, quiet=None, **per):
    """A notifier with ``on`` switched on; ``per`` overrides one notification's
    settings (``ignored={"every_s": 600}``)."""
    sent = []
    clock = Clock()

    def send(target, text):
        sent.append((target.get("channel") or target.get("pubkey") or target.get("name"), text))
        return None

    n = Notifier(send, clock=clock, minute_of_day=lambda: clock.minute)
    notices = {k: {"enabled": True} for k in on}
    for k, v in per.items():
        notices.setdefault(k, {"enabled": True}).update(v)
    n.configure({"targets": targets if targets is not None else [OPS, ZANE],
                 "notices": notices, "max_per_hour": cap,
                 "quiet_hours": quiet or {"enabled": False}})
    return n, sent, clock


QUIET = {"enabled": True, "start": "22:00", "end": "07:00"}


def test_a_notification_goes_to_every_default_destination():
    n, sent, _ = notifier(targets=[OPS, ZANE, BOT])
    assert n.notify("started", {"version": "1.7.0", "node": "openbot"})["sent"] == 2
    assert sent == [("#ops", "OpenBot 1.7.0 started on openbot"),
                    (ADMIN, "OpenBot 1.7.0 started on openbot")]


def test_a_notification_with_its_own_destinations_skips_the_default_ones():
    n, sent, _ = notifier(targets=[OPS, ZANE, BOT], channel_found={"to": ["bot"]})
    out = n.notify("channel_found", {"channel": "#greeley", "why": "heard here"})
    assert out["sent"] == 1
    assert sent == [("#openbot", "New channel heard nearby: #greeley (heard here)")]
    assert n.notify("started", {"version": "1", "node": "x"})["sent"] == 2     # still the default


def test_its_own_destinations_may_include_a_default_one():
    n, sent, _ = notifier(targets=[OPS, ZANE, BOT], channel_found={"to": ["bot", "ops"]})
    n.notify("channel_found", {"channel": "#a", "why": "b"})
    assert [who for who, _ in sent] == ["#ops", "#openbot"]


def test_notifications_are_opt_in():
    n, sent, _ = notifier(on=("update_available",))
    assert n.notify("ignored", {"sender": "x"})["why"] == "off"
    assert n.notify("update_available", {"latest": "2", "running": "1"})["sent"] == 2
    assert len(sent) == 2


def test_an_unknown_notification_is_off():
    n, sent, _ = notifier()
    assert n.notify("nonsense", {})["why"] == "off" and not sent


def test_no_destinations_sends_nothing():
    n, sent, _ = notifier(targets=[])
    assert n.notify("started", {})["why"] == "no targets" and not sent
    n, sent, _ = notifier(targets=[BOT])                 # none of them a default
    assert n.notify("started", {})["why"] == "no targets" and not sent


def test_wants_needs_the_switch_and_somewhere_to_send():
    n, _, _ = notifier(targets=[BOT], channel_found={"to": ["bot"]})
    assert n.wants("channel_found") and not n.wants("started") and not n.wants("banned")


def test_repeats_are_held_back_per_key_for_the_configured_time():
    n, sent, clock = notifier(ignored={"every_s": 600, "max_per_hour": 0})
    f = {"sender": "bob", "channel": "#bot", "reason": "banned"}
    assert n.notify("ignored", f, key="bob")["sent"] == 2
    assert n.notify("ignored", f, key="bob")["why"] == "repeat"
    assert n.notify("ignored", dict(f, sender="eve"), key="eve")["sent"] == 2
    clock.t += 600
    assert n.notify("ignored", f, key="bob")["sent"] == 2


def test_the_shipped_repeat_hold_is_used_when_none_is_set():
    n, _, clock = notifier(on=("config_problems",))
    assert NOTICES["config_problems"].every_s == 6 * 3600
    assert n.notify("config_problems", {"count": 1}, key="config")["sent"] == 2
    clock.t += 6 * 3600 - 1
    assert n.notify("config_problems", {"count": 1}, key="config")["why"] == "repeat"


def test_a_notification_without_a_timer_is_not_held_back():
    n, sent, _ = notifier(on=("channel_found",), cap=60)
    assert NOTICES["channel_found"].every_s is None
    for _ in range(2):
        assert n.notify("channel_found", {"channel": "#a", "why": "b"}, key="#a")["sent"] == 2


def test_hourly_cap_counts_frames_on_air():
    n, sent, clock = notifier(on=("started",), cap=5)    # 2 targets: 2 frames a notification
    assert n.notify("started", {})["sent"] == 2
    assert n.notify("started", {})["sent"] == 2
    assert n.notify("started", {})["why"] == "hourly cap"     # 4 + 2 > 5
    assert n.dropped == 1 and len(sent) == 4
    clock.t += 3601
    assert n.notify("started", {})["sent"] == 2


def test_ignored_ships_with_its_own_smaller_limit():
    """Senders rotating names that match a ban must not crowd out the rest."""
    n, sent, _ = notifier(cap=60, targets=[OPS])
    for i in range(10):
        n.notify("ignored", {"sender": "spam%d" % i}, key="spam%d" % i)
    assert len(sent) == NOTICES["ignored"].per_hour == 2
    assert n.notify("config_problems", {"count": 1})["sent"] == 1


def test_a_notification_s_own_hourly_limit_can_be_set():
    n, sent, clock = notifier(cap=60, targets=[OPS], started={"max_per_hour": 1})
    assert n.notify("started", {})["sent"] == 1
    assert n.notify("started", {})["why"] == "started limit"
    clock.t += 3600
    assert n.notify("started", {})["sent"] == 1


def test_a_destination_s_own_hourly_limit_holds():
    ops = dict(OPS, max_per_hour=1)
    n, sent, clock = notifier(on=("started",), cap=60, targets=[ops, ZANE])
    assert n.notify("started", {})["sent"] == 2
    out = n.notify("started", {})
    assert out["sent"] == 1 and out["failed"] == ["#ops: its hourly limit"]
    assert [who for who, _ in sent] == ["#ops", ADMIN, ADMIN]
    clock.t += 3600
    assert n.notify("started", {})["sent"] == 2


def test_a_destination_limit_never_lifts_the_overall_cap():
    ops = dict(OPS, max_per_hour=50)
    n, sent, _ = notifier(on=("started",), cap=2, targets=[ops])
    for _ in range(5):
        n.notify("started", {})
    assert len(sent) == 2


def test_a_webhook_s_hourly_limit_can_be_set():
    n, sent, _ = notifier(on=("started",), targets=[dict(HOOK, max_per_hour=2)])
    assert [n.notify("started", {})["sent"] for _ in range(3)] == [1, 1, 0]


def test_text_is_clamped_to_one_frame():
    n, sent, _ = notifier()
    n.notify("started", {"version": "é" * 200, "node": "x"})
    assert sent and all(len(t.encode()) <= 160 for _, t in sent)


def test_a_target_that_cannot_send_is_reported():
    sent = []
    n = Notifier(lambda t, text: "not a contact" if t["kind"] == "dm" else sent.append(text))
    n.configure({"targets": [OPS, ZANE], "notices": {"started": {"enabled": True}}})
    out = n.notify("started", {"version": "1", "node": "x"})
    assert out["sent"] == 1 and out["failed"] == ["zane: not a contact"]


def test_test_message_goes_to_every_destination_whatever_the_switches():
    n, sent, _ = notifier(on=(), targets=[OPS, ZANE, BOT])
    assert n.test("Test notification")["sent"] == 3


def test_counts_per_notification():
    n, _, clock = notifier(on=("started",))
    n.notify("started", {})
    assert n.stats["started"] == {"sent": 1, "last": clock.t}


# ------------------------------------------------------------------ wording

def test_own_wording_replaces_the_shipped_text():
    n, sent, _ = notifier(targets=[OPS], started={"text": "up: {node} v{version}"})
    n.notify("started", {"version": "2.0", "node": "openbot"})
    assert sent == [("#ops", "up: openbot v2.0")]


def test_blank_wording_is_the_shipped_text():
    assert render("started", "  ", {"version": "2.0", "node": "n"}) == "OpenBot 2.0 started on n"


def test_a_value_cannot_add_a_line_or_a_placeholder():
    out = render("ignored", "{sender} / {channel}", {"sender": "a\nb{channel}", "channel": "#x"})
    assert out == "a b(channel) / #x"


def test_a_value_cannot_add_a_mention():
    f = {"sender": "@[bob]", "channel": "#bot", "reason": "banned"}
    assert render("ignored", "{sender} was ignored", f) == "@(bob] was ignored"
    assert render("ignored", "", f) == "Ignored @(bob] on #bot: banned"


def test_a_value_cannot_complete_a_mention_begun_by_the_wording():
    out = render("ignored", "{sender}[ops] ignored on {channel}",
                 {"sender": "eve@", "channel": "#bot", "reason": "banned"})
    assert out == "eve@(ops] ignored on #bot"


def test_own_wording_that_would_start_a_command_falls_back_to_the_shipped_text():
    """'{sender} was ignored' with a sender named '!ping' would make the bot
    send a command to every other bot on the channel."""
    out = render("ignored", "{sender} was ignored", {"sender": "!ping", "channel": "#bot",
                                                     "reason": "banned"})
    assert out == "Ignored !ping on #bot: banned"


def test_every_shipped_text_uses_only_its_own_fields():
    import re
    for n in NOTICES.values():
        assert set(re.findall(r"\{(\w+)\}", n.text)) <= set(n.fields), n.id
        assert not n.text.startswith(("!", "{sender")), n.id


# -------------------------------------------------------------- quiet hours

def test_quiet_hours_hold_a_notification_until_they_end():
    n, sent, clock = notifier(on=("started",), quiet=QUIET)
    clock.minute = 23 * 60
    out = n.notify("started", {"version": "1", "node": "x"})
    assert out["sent"] == 0 and out["why"] == "held" and not sent
    assert n.flush() == [] and not sent                  # still quiet
    clock.minute = 6 * 60 + 59                           # past midnight, still quiet
    assert n.flush() == [] and not sent
    clock.minute = 7 * 60
    done = n.flush()
    assert [o["sent"] for _, o in done] == [2] and len(sent) == 2 and not n.held
    assert sent[0] == ("#ops", "OpenBot 1 started on x")


def test_quiet_hours_within_one_day():
    n, sent, clock = notifier(on=("started",), quiet={"enabled": True, "start": "01:00",
                                                      "end": "05:00"})
    clock.minute = 30
    assert n.notify("started", {})["sent"] == 2
    clock.minute = 60
    assert n.notify("started", {})["why"] == "held"
    clock.minute = 5 * 60
    assert n.notify("started", {})["sent"] == 2


def test_quiet_hours_off_hold_nothing():
    n, sent, clock = notifier(on=("started",), quiet=dict(QUIET, enabled=False))
    clock.minute = 23 * 60
    assert n.notify("started", {})["sent"] == 2


def test_a_notification_can_be_dropped_in_quiet_hours():
    n, sent, clock = notifier(quiet=QUIET, started={"quiet": "drop"})
    clock.minute = 0
    assert n.notify("started", {})["why"] == "quiet hours"
    assert not sent and not n.held


def test_a_notification_can_be_sent_through_quiet_hours():
    n, sent, clock = notifier(quiet=QUIET, started={"quiet": "send"})
    clock.minute = 0
    assert n.notify("started", {})["sent"] == 2


def test_webhooks_deliver_through_quiet_hours():
    n, sent, clock = notifier(on=("started",), quiet=QUIET, targets=[OPS, HOOK])
    clock.minute = 0
    out = n.notify("started", {"version": "1", "node": "x"})
    assert out["sent"] == 1 and [who for who, _ in sent] == ["ops-hook"]
    clock.minute = 8 * 60
    n.flush()
    assert [who for who, _ in sent] == ["ops-hook", "#ops"]      # not the webhook twice


def test_a_held_notification_is_kept_once_per_key_with_the_newest_text():
    n, sent, clock = notifier(quiet=QUIET, targets=[OPS],
                              config_problems={"every_s": 600})
    clock.minute = 0
    n.notify("config_problems", {"count": 1}, key="config")
    clock.t += 700
    n.notify("config_problems", {"count": 4}, key="config")
    assert len(n.held) == 1
    clock.minute = 8 * 60
    n.flush()
    assert len(sent) == 1 and sent[0][1].startswith("4 new config problems")


def test_held_notifications_are_bounded():
    n, _, clock = notifier(on=("channel_found",), quiet=QUIET, targets=[OPS])
    clock.minute = 0
    for i in range(HELD_MAX + 5):
        n.notify("channel_found", {"channel": "#c%d" % i, "why": "x"}, key="#c%d" % i)
    assert len(n.held) == HELD_MAX and n.held[-1]["key"] == "#c%d" % (HELD_MAX + 4)


def test_held_notifications_still_obey_the_hourly_cap():
    n, sent, clock = notifier(on=("channel_found",), quiet=QUIET, targets=[OPS], cap=2)
    clock.minute = 0
    for i in range(4):
        n.notify("channel_found", {"channel": "#c%d" % i, "why": "x"}, key="#c%d" % i)
    clock.minute = 8 * 60
    n.flush()
    assert len(sent) == 2 and len(n.held) == 2           # the rest wait for the cap
    clock.t += 3601
    n.flush()
    assert len(sent) == 4 and not n.held


def test_held_notifications_obey_their_own_hourly_limit_when_released():
    """Four bans held over two quiet hours must not all leave at once."""
    n, sent, clock = notifier(on=("banned",), quiet=QUIET, targets=[OPS], cap=60)
    assert NOTICES["banned"].per_hour == 2
    clock.minute = 0
    for i in range(4):
        n.notify("banned", {"sender": "s%d" % i, "reason": "x"}, key="s%d" % i)
        clock.t += 1800
    assert len(n.held) == 4
    clock.minute = 8 * 60
    n.flush()
    assert len(sent) == 2 and len(n.held) == 2           # the rest wait their turn
    assert n.notify("banned", {"sender": "new", "reason": "x"}, key="new")["why"] == \
        "banned limit"
    clock.t += 3600
    n.flush()
    assert len(sent) == 4 and not n.held


def test_a_held_copy_already_counted_by_its_webhook_is_not_counted_again():
    """The webhook got it in quiet hours, which used the notification's one
    slot this hour; its channel copy is the same notification."""
    n, sent, clock = notifier(quiet=QUIET, targets=[OPS, HOOK], cap=60,
                              started={"max_per_hour": 1})
    clock.minute = 6 * 60 + 55
    assert n.notify("started", {"version": "1", "node": "x"})["sent"] == 1     # the webhook
    assert n.held[0]["counted"] is True
    clock.t += 300
    clock.minute = 7 * 60
    n.flush()
    assert [who for who, _ in sent] == ["ops-hook", "#ops"] and not n.held
    assert n.notify("started", {})["why"] == "started limit"       # one slot used, not two
    clock.t += 3300                                                # an hour after the webhook
    assert n.notify("started", {})["sent"] == 2
    n.restore([{"notice": "started", "text": "x", "at": clock.t, "counted": True}])
    assert n.held[0]["counted"] is True


def test_a_limited_notification_does_not_block_other_held_ones():
    n, sent, clock = notifier(on=("banned", "started"), quiet=QUIET, targets=[OPS], cap=60,
                              banned={"max_per_hour": 1})
    clock.minute = 0
    n.notify("banned", {"sender": "a", "reason": "x"}, key="a")
    clock.t += 3600                                      # its limit of 1 an hour applies to holds
    n.notify("banned", {"sender": "b", "reason": "x"}, key="b")
    n.notify("started", {"version": "1", "node": "x"})
    clock.minute = 8 * 60
    n.flush()
    assert [t.split()[0] for _, t in sent] == ["Banned", "OpenBot"]
    assert [h["key"] for h in n.held] == ["b"]


def test_a_held_notification_without_a_key_is_kept_once():
    """Release checks through a long quiet window, or restarts, must not pile up."""
    n, sent, clock = notifier(on=("update_available", "started"), quiet=QUIET, targets=[OPS])
    clock.minute = 0
    for _ in range(3):
        n.notify("update_available", {"latest": "9", "running": "8"})
        n.notify("started", {"version": "8", "node": "x"})
    assert [h["notice"] for h in n.held] == ["update_available", "started"]


def test_a_held_notification_waits_when_the_cap_and_a_destination_limit_both_refuse():
    """The overall cap is why nothing went out, so it must not be discarded
    just because one destination also reported its own limit."""
    ops = dict(OPS, max_per_hour=1)
    n, sent, clock = notifier(on=("started",), quiet=QUIET, targets=[ops, ZANE], cap=2)
    assert n.notify("started", {})["sent"] == 2          # fills #ops and the cap
    clock.minute = 0
    n.notify("started", {"version": "1", "node": "x"})
    clock.minute = 8 * 60
    assert n.flush() == [] and len(n.held) == 1
    clock.t += 3601
    n.flush()
    assert len(sent) == 4 and not n.held


def test_a_held_notification_waits_when_its_destination_is_at_its_own_limit():
    ops = dict(OPS, max_per_hour=2)
    n, sent, clock = notifier(on=("channel_found",), quiet=QUIET, targets=[ops], cap=60)
    clock.minute = 0
    for i in range(5):
        n.notify("channel_found", {"channel": "#c%d" % i, "why": "x"}, key="#c%d" % i)
    clock.minute = 8 * 60
    n.flush()
    assert len(sent) == 2 and len(n.held) == 3
    clock.t += 3600
    n.flush()
    assert len(sent) == 4 and len(n.held) == 1


def test_a_held_notification_that_cannot_be_sent_yet_is_kept():
    """Quiet hours can end before the radio is ready (after a restart)."""
    ready, sent = [], []
    clock = Clock()
    n = Notifier(lambda t, text: sent.append(text) if ready else "no such channel slot",
                 clock=clock, minute_of_day=lambda: clock.minute)
    n.configure({"targets": [OPS], "notices": {"started": {"enabled": True}},
                 "quiet_hours": QUIET})
    clock.minute = 0
    n.notify("started", {"version": "1", "node": "x"})
    clock.minute = 8 * 60
    assert n.flush() == [] and len(n.held) == 1
    ready.append(True)
    assert len(n.flush()) == 1 and sent == ["OpenBot 1 started on x"] and not n.held


def test_a_release_can_be_spread_over_several_calls():
    """The send queue takes a few frames a minute: a backlog released at once
    would go stale in it."""
    n, sent, clock = notifier(on=("channel_found",), quiet=QUIET, targets=[OPS, ZANE], cap=60)
    clock.minute = 0
    for i in range(5):
        n.notify("channel_found", {"channel": "#c%d" % i, "why": "x"}, key="#c%d" % i)
    clock.minute = 8 * 60
    n.flush(max_frames=4)
    assert len(sent) == 4 and len(n.held) == 3           # two notifications, two frames each
    n.flush(max_frames=1)                                # one always goes, however many frames
    assert len(sent) == 6 and len(n.held) == 2


def test_senders_rotating_names_cannot_push_out_other_held_notifications():
    n, sent, clock = notifier(on=("alert_unsent", "ignored"), quiet=QUIET, targets=[OPS],
                              cap=60)
    clock.minute = 0
    n.notify("alert_unsent", {"event": "Tornado Warning", "area": "Example County",
                              "reason": "airtime"}, key="alerts-dropped")
    for i in range(40):
        n.notify("ignored", {"sender": "spam%d" % i}, key="spam%d" % i)
    held = [h["notice"] for h in n.held]
    assert held.count("alert_unsent") == 1
    assert held.count("ignored") == NOTICES["ignored"].per_hour       # its limit covers holds


def test_a_full_hold_list_drops_from_the_notification_that_fills_it():
    n, sent, clock = notifier(on=("started", "channel_found"), quiet=QUIET, targets=[OPS])
    clock.minute = 0
    n.notify("started", {"version": "1", "node": "x"})
    for i in range(HELD_MAX + 5):
        n.notify("channel_found", {"channel": "#c%d" % i, "why": "x"}, key="#c%d" % i)
    assert len(n.held) == HELD_MAX and n.held[0]["notice"] == "started"
    assert n.held[-1]["key"] == "#c%d" % (HELD_MAX + 4)


def test_the_repeat_hold_starts_again_when_a_held_notification_is_released():
    """Held at 22:05 and sent at 07:00, it must not repeat at 07:02."""
    n, sent, clock = notifier(on=("alerts_failing",), quiet=QUIET, targets=[OPS])
    clock.minute = 22 * 60 + 5
    n.notify("alerts_failing", {"count": 3}, key="alerts-fail")
    clock.t += 9 * 3600
    clock.minute = 7 * 60
    n.flush()
    clock.t += 120
    assert n.notify("alerts_failing", {"count": 4}, key="alerts-fail")["why"] == "repeat"
    assert len(sent) == 1


def test_nothing_is_held_while_the_bot_is_turned_off():
    """Off means nothing waits to go on the air later (DESIGN.md, hard limit 11)."""
    sent = []
    clock = Clock()
    n = Notifier(lambda t, text: sent.append(t["name"]) if t["kind"] == "webhook"
                 else "the bot is turned off", clock=clock, minute_of_day=lambda: clock.minute)
    n.configure({"targets": [OPS, HOOK], "notices": {"started": {"enabled": True}},
                 "quiet_hours": QUIET})
    clock.minute = 0
    out = n.notify("started", {"version": "1", "node": "x"}, on_air=False)
    assert not n.held and not out.get("held") and sent == ["ops-hook"]
    assert out["failed"] == ["#ops: the bot is turned off"]


def test_a_held_notification_carries_what_the_caller_must_record_once_it_is_sent():
    """The hub marks a version as told only when its notice really went out."""
    n, sent, clock = notifier(on=("update_available",), quiet=QUIET, targets=[OPS])
    clock.minute = 0
    out = n.notify("update_available", {"latest": "9", "running": "8"},
                   meta={"update_version": "9"})
    assert out["held"] and n.held[0]["meta"] == {"update_version": "9"}
    n.restore([dict(n.held[0]), {"notice": "started", "text": "x", "at": clock.t,
                                 "meta": {"k": ["not", "text"]}}])
    assert [h["meta"] for h in n.held] == [{"update_version": "9"}, {}]
    clock.minute = 8 * 60
    done = n.flush()
    assert done[0][0]["meta"] == {"update_version": "9"} and done[0][1]["sent"] == 1


def test_a_held_notification_goes_stale_after_a_day():
    n, sent, clock = notifier(on=("started",), quiet=QUIET, targets=[OPS])
    clock.minute = 0
    n.notify("started", {})
    clock.t += 24 * 3600 + 1
    clock.minute = 8 * 60
    assert n.flush() == [] and not sent and not n.held


def test_a_held_notification_switched_off_is_not_sent():
    n, sent, clock = notifier(on=("started",), quiet=QUIET, targets=[OPS])
    clock.minute = 0
    n.notify("started", {})
    n.configure({"targets": [OPS], "notices": {}, "quiet_hours": QUIET})
    clock.minute = 8 * 60
    n.flush()
    assert not sent and not n.held


def test_held_notifications_can_be_restored():
    """The hub keeps them in notify_state.json across a restart."""
    n, sent, clock = notifier(on=("started",), quiet=QUIET, targets=[OPS])
    n.restore([{"notice": "started", "key": None, "text": "OpenBot 1 started on x",
                "at": clock.t - 60}, {"notice": "bogus", "text": "x", "at": clock.t}, "junk",
               {"notice": "started", "text": 5, "at": clock.t}])
    assert len(n.held) == 1
    n.flush()
    assert sent == [("#ops", "OpenBot 1 started on x")]


# ------------------------------------------------------------------- config

def notify_cfg(**notify):
    cfg, problems = validate({"scope": {"protected_channels": ["Public"]}, "notify": notify})
    return cfg["notify"], " | ".join(problems)


def test_notify_targets_are_validated():
    n, text = notify_cfg(targets=[
        {"kind": "channel", "channel": "#ops", "region": "co-den"},
        {"kind": "channel", "channel": "Public"},
        {"kind": "channel", "channel": ""},
        {"kind": "dm", "pubkey": ADMIN.upper(), "name": "zane", "default": False,
         "max_per_hour": 2},
        {"kind": "channel", "channel": "0"},
        {"kind": "dm", "pubkey": "abcd"},
        {"kind": "carrier-pigeon"},
        "junk"], max_per_hour=500)
    assert n["targets"] == [
        {"kind": "channel", "channel": "#ops", "region": "#co-den", "id": "t1", "default": True,
         "max_per_hour": 0},
        {"kind": "dm", "pubkey": ADMIN, "name": "zane", "id": "t2", "default": False,
         "max_per_hour": 2}]
    assert n["max_per_hour"] == 6
    for needle in ("Public", "no channel", "abcd", "carrier-pigeon", "max_per_hour",
                   "slot name"):
        assert needle in text


BOTH = [{"idx": 4, "name": "#openbot"},
        {"idx": 5, "name": "openbot", "secret": "00112233445566778899aabbccddeeff"}]


def test_a_hashtag_channel_and_a_private_one_of_the_same_name_are_two_destinations():
    """'#openbot' and a private 'openbot' have different keys: the bot sends to
    each by its exact name, so both can be destinations."""
    cfg, problems = validate({"channels": BOTH, "notify": {"targets": [
        {"kind": "channel", "channel": "openbot"}, {"kind": "channel", "channel": "#openbot"},
        {"kind": "channel", "channel": "#OpenBot"}]}})
    assert [t["channel"] for t in cfg["notify"]["targets"]] == ["openbot", "#openbot"]
    assert sum("listed twice" in p for p in problems) == 1


def test_a_name_without_its_hash_is_another_destination_and_is_reported():
    """A notification goes only to the slot with exactly that name, so 'bot' is
    not '#bot': it is kept (a private 'bot' may be on the radio) and the
    operator is told it does not mean '#bot'."""
    cfg, problems = validate({"channels": [{"idx": 1, "name": "#bot"}], "notify": {"targets": [
        {"kind": "channel", "channel": "#bot"}, {"kind": "channel", "channel": "bot"}]}})
    assert [t["channel"] for t in cfg["notify"]["targets"]] == ["#bot", "bot"]
    assert not any("listed twice" in p for p in problems)
    assert any("bot" in p and "#bot" in p and "exactly" in p for p in problems)


def test_channels_added_on_the_radio_by_hand_are_told_apart_too():
    """Neither is in the config: '#ops2' and a private 'ops2' are still two
    destinations, since each is sent to by its exact name."""
    cfg, problems = validate({"notify": {
        "targets": [{"kind": "channel", "channel": "#ops2", "id": "a"},
                    {"kind": "channel", "channel": "ops2", "id": "b"},
                    {"kind": "channel", "channel": "OPS2", "id": "c"}],
        "notices": {"started": {"enabled": True, "to": ["b"]}}}})
    assert [t["id"] for t in cfg["notify"]["targets"]] == ["a", "b"]
    assert cfg["notify"]["notices"]["started"]["enabled"] is True
    assert sum("listed twice" in p for p in problems) == 1
    assert not any("exactly" in p for p in problems)


def test_the_page_tells_destinations_apart_the_same_way():
    got = page()
    assert got["keys"] == ["openbot", "#openbot", "#openbot", "bot", "#bot"]


def test_a_destination_keeps_its_id_and_ids_are_unique():
    n, text = notify_cfg(targets=[
        {"kind": "channel", "channel": "#ops", "id": "ops"},
        {"kind": "channel", "channel": "#b", "id": "ops"},
        {"kind": "channel", "channel": "#c", "id": "Not OK!"},
        {"kind": "channel", "channel": "#d", "id": "t1"}])
    assert [t["id"] for t in n["targets"]] == ["ops", "t2", "t3", "t1"]


def test_an_id_a_notification_still_names_is_never_given_to_another_destination():
    """A script rewrote targets without ids. Handing '#openbot' the id that
    'config problems' names would publish them on a channel nobody picked."""
    n, text = notify_cfg(
        targets=[{"kind": "channel", "channel": "#openbot"}],
        notices={"config_problems": {"enabled": True, "to": ["t1"]},
                 "banned": {"enabled": True, "to": ["t2", "t3"]}})
    assert [t["id"] for t in n["targets"]] == ["t4"]
    assert n["notices"]["config_problems"]["enabled"] is False
    assert n["notices"]["banned"]["enabled"] is False
    assert "config_problems.to" in text


def test_a_destination_s_hourly_limit_is_checked():
    n, text = notify_cfg(targets=[
        {"kind": "channel", "channel": "#ops", "max_per_hour": 61},
        {"kind": "webhook", "name": "h", "url": "https://example.invalid/x", "max_per_hour": 0},
        {"kind": "webhook", "name": "i", "url": "https://example.invalid/y"}])
    assert [t["max_per_hour"] for t in n["targets"]] == [0, 30, 30]
    assert text.count("max_per_hour") == 2


def test_notify_ships_off():
    from openhop_openbot.config import defaults
    from openhop_openbot.engine.notify import notice_defaults
    d = defaults()["notify"]
    assert d == {"targets": [], "notices": {k: notice_defaults(v) for k, v in NOTICES.items()},
                 "max_per_hour": 6,
                 "quiet_hours": {"enabled": False, "start": "22:00", "end": "07:00"}}
    assert list(d["notices"]) == list(NOTICES)
    assert not any(s["enabled"] for s in d["notices"].values())


def test_notice_settings_are_validated():
    n, text = notify_cfg(
        targets=[{"kind": "channel", "channel": "#ops", "id": "ops"}],
        notices={"started": {"enabled": True, "to": ["ops"], "max_per_hour": 3,
                             "quiet": "send", "text": "  up   on {node} "},
                 "ignored": {"enabled": "yes", "every_s": 60, "max_per_hour": 99,
                             "quiet": "loudly"},
                 "banned": {"enabled": True, "every_s": 1200},
                 "channel_found": {"enabled": True, "every_s": 1200},
                 "bogus": {"enabled": True}, "tx_failing": "junk"})
    s = n["notices"]
    assert s["started"] == {"enabled": True, "to": ["ops"], "max_per_hour": 3, "quiet": "send",
                            "text": "up on {node}"}
    assert s["ignored"] == {"enabled": False, "to": [], "max_per_hour": 2, "quiet": "hold",
                            "text": "", "every_s": 86400}
    assert s["banned"]["every_s"] == 1200
    assert "every_s" not in s["channel_found"] and "bogus" not in s
    assert list(s) == list(NOTICES)
    for needle in ("ignored.every_s", "ignored.max_per_hour", "ignored.quiet", "bogus",
                   "tx_failing"):
        assert needle in text


def test_a_notice_whose_destinations_are_all_gone_is_switched_off():
    """Falling back to the default destinations could put an ops notice on a
    channel the operator never chose for it."""
    n, text = notify_cfg(
        targets=[{"kind": "channel", "channel": "#ops", "id": "ops"}],
        notices={"started": {"enabled": True, "to": ["gone"]},
                 "banned": {"enabled": True, "to": ["gone", "ops"]}})
    assert n["notices"]["started"]["enabled"] is False and n["notices"]["started"]["to"] == []
    assert n["notices"]["banned"] == dict(n["notices"]["banned"], enabled=True, to=["ops"])
    assert "started" in text and "gone" in text


def test_a_malformed_destination_list_switches_the_notification_off():
    n, text = notify_cfg(
        targets=[{"kind": "channel", "channel": "#ops", "id": "ops"},
                 {"kind": "channel", "channel": "#pub", "id": "pub"}],
        notices={"started": {"enabled": True, "to": "ops"}})
    assert n["notices"]["started"]["enabled"] is False and "started.to" in text


@pytest.mark.parametrize("value", ["false", 0, "no", []])
def test_a_default_flag_that_is_not_true_or_false_is_not_a_default(value):
    n, text = notify_cfg(targets=[{"kind": "channel", "channel": "#ops", "default": value}])
    assert n["targets"][0]["default"] is False and "default" in text


@pytest.mark.parametrize("text,needle", [
    ("{nope} happened", "{nope}"), ("!ping everyone", "command"), ("hi @[bob]", "@["),
    ("x" * 201, "200"), (5, "text")])
def test_bad_wording_falls_back_to_the_shipped_text(text, needle):
    n, problems = notify_cfg(notices={"started": {"enabled": True, "text": text}})
    assert n["notices"]["started"]["text"] == "" and needle in problems
    assert n["notices"]["started"]["enabled"] is True


def test_quiet_hours_are_validated():
    n, text = notify_cfg(quiet_hours={"enabled": True, "start": "9:30", "end": "17:05"})
    assert n["quiet_hours"] == {"enabled": True, "start": "09:30", "end": "17:05"}
    assert "quiet_hours" not in text
    for bad in ({"enabled": True, "start": "25:00", "end": "07:00"},
                {"enabled": True, "start": "07:00", "end": "07:00"},
                {"enabled": True, "start": "22:00"}, "junk"):
        n, text = notify_cfg(quiet_hours=bad)
        assert n["quiet_hours"]["enabled"] is False and "quiet_hours" in text, bad
    n, text = notify_cfg(quiet_hours={"enabled": "yes", "start": "22:00", "end": "07:00"})
    assert n["quiet_hours"]["enabled"] is False


def test_the_cap_covers_every_mesh_destination():
    n, text = notify_cfg(max_per_hour=1, targets=[{"kind": "channel", "channel": "#a"},
                                                  {"kind": "channel", "channel": "#b"}])
    assert n["max_per_hour"] == 2 and "max_per_hour" in text


def test_a_problem_never_carries_a_channel_secret():
    secret = "00112233445566778899aabbccddeeff"
    _, problems = validate({"channels": [{"idx": "x", "name": "Ops", "secret": secret}]})
    assert problems and not any(secret in p for p in problems)


# ------------------------------------------------------------------ upgrade

OLD = {"targets": [{"kind": "channel", "channel": "#ops", "region": ""},
                   {"kind": "dm", "pubkey": ADMIN, "name": "zane"}],
       "events": {"update": True, "ignored": False, "started": True, "problems": True,
                  "channels": False},
       "max_per_hour": 9}


def load_saved(tmp_path, saved):
    from openhop_openbot.config import load
    (tmp_path / "config.json").write_text(json.dumps(saved))
    return load(tmp_path / "config.json")


def test_the_five_switches_become_per_notification_switches_once(tmp_path):
    cfg, problems = load_saved(tmp_path, {"notify": OLD})
    n = cfg["notify"]
    on = {k for k, s in n["notices"].items() if s["enabled"]}
    assert on == {k for k, v in NOTICES.items() if v.legacy in ("update", "started", "problems")}
    assert "events" not in n and n["max_per_hour"] == 9
    assert all(t["default"] is True for t in n["targets"]) and len(n["targets"]) == 2
    assert "notify_per_notice" in cfg["upgrades_applied"]
    assert not [p for p in problems if "notify" in p]


def test_an_upgraded_config_sends_what_it_sent_before(tmp_path):
    cfg, _ = load_saved(tmp_path, {"notify": OLD})
    sent = []
    n = Notifier(lambda t, text: sent.append(t.get("channel") or t.get("name")))
    n.configure(cfg["notify"])
    assert n.notify("corescope_failing", {"count": 3, "error": "x"})["sent"] == 2
    assert n.notify("ignored", {"sender": "x"})["why"] == "off"
    assert sent == ["#ops", "zane"]


def test_the_upgrade_does_not_run_again(tmp_path):
    saved = {"notify": dict(OLD, notices={"started": {"enabled": False}}),
             "upgrades_applied": ["notify_per_notice"]}
    cfg, _ = load_saved(tmp_path, saved)
    assert not any(s["enabled"] for s in cfg["notify"]["notices"].values())


def test_a_config_saved_in_the_new_shape_is_left_alone(tmp_path):
    cfg, _ = load_saved(tmp_path, {"notify": {"targets": OLD["targets"],
                                              "notices": {"banned": {"enabled": True}}}})
    assert [k for k, s in cfg["notify"]["notices"].items() if s["enabled"]] == ["banned"]


PAGE_HARNESS = """
const isObj = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);
const DEFAULTS = { notify: { notices: {} } };
%s
const run = (saved) => {
  const out = JSON.parse(JSON.stringify(saved)); applyUpgrades(out, saved); return out;
};
const inputs = JSON.parse(process.argv[process.argv.length - 1]);
const err = (t) => noticeTextError('started', t);
const chanNorm = (n) => String(n || '').trim().replace(/^#/, '').trim().toLowerCase();

console.log(JSON.stringify({
  legacy: NOTICE_LEGACY, shipped: NOTICE_SHIPPED, defaults: DEFAULTS.notify.notices,
  keys: ['openbot', '#openbot', ' #OpenBot ', 'BOT', '#bot'].map(notifyChanKey),
  out: inputs.map(run), errors: [err('{nope}'), err('!x'), err('a @[b]'), err('up on {node}')],
}));
"""


def page(*saved):
    """Run the page's own upgrade code (ui/js/core.js) on saved configs."""
    import shutil
    import subprocess
    from pathlib import Path
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    js = (Path(__file__).parent.parent / "ui" / "js" / "core.js").read_text(encoding="utf-8")
    src = js[js.index("const NOTICE_LEGACY"):js.index("async function fetchRuntime(")]
    res = subprocess.run(["node", "-e", PAGE_HARNESS % src, "--", json.dumps(saved)],
                         capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def test_the_page_lists_the_same_notifications_as_the_bot():
    from openhop_openbot.engine.notify import notice_defaults
    got = page()
    assert got["legacy"] == {k: v.legacy for k, v in NOTICES.items()}
    assert list(got["legacy"]) == list(NOTICES)
    assert got["shipped"] == {k: [v.every_s, v.per_hour, v.text] for k, v in NOTICES.items()}
    assert got["defaults"] == {k: notice_defaults(v) for k, v in NOTICES.items()}
    assert [bool(e) for e in got["errors"]] == [True, True, True, False]


def test_the_page_applies_the_same_upgrade(tmp_path):
    saved = [{"notify": OLD},
             {"notify": dict(OLD, notices={"started": {"enabled": False}}),
              "upgrades_applied": ["notify_per_notice"]},
             {"notify": {"targets": OLD["targets"], "notices": {"banned": {"enabled": True}},
                         "max_per_hour": 6}},
             # a destination removed from the file by hand: the notification that
             # went only there is switched off, on the page as in the bot
             {"notify": {"targets": [dict(OLD["targets"][0], id="ops")], "max_per_hour": 6,
                         "notices": {"started": {"enabled": True, "to": ["gone"]},
                                     "banned": {"enabled": True, "to": ["gone", "ops"]}}}},
             # targets rewritten without ids: an id a notification names is not reused
             {"notify": {"targets": [{"kind": "channel", "channel": "#openbot", "region": ""}],
                         "max_per_hour": 6,
                         "notices": {"config_problems": {"enabled": True, "to": ["t1"]}}}},
             # hand-edited values of the wrong type must not widen where things go
             {"notify": {"targets": [dict(OLD["targets"][0], id="ops", default="false")],
                         "max_per_hour": 6,
                         "notices": {"started": {"enabled": True, "to": "ops"}}}}]
    for mine, raw in zip(page(*saved)["out"], saved):
        bot, _ = load_saved(tmp_path, raw)
        assert mine["notify"] == bot["notify"]
        assert mine["upgrades_applied"] == bot["upgrades_applied"]
        assert "notify_per_notice" in mine["upgrades_applied"]
    assert mine["notify"]["notices"]["started"]["enabled"] is False
    assert mine["notify"]["targets"][0]["default"] is False
    out = page(*saved)["out"]
    assert out[4]["notify"]["targets"][0]["id"] == "t2"
    assert out[4]["notify"]["notices"]["config_problems"]["enabled"] is False
    gone = out[3]["notify"]["notices"]
    assert gone["started"]["enabled"] is False
    assert gone["banned"] == dict(gone["banned"], enabled=True, to=["ops"])
