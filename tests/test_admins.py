"""Admins skip the cooldowns and per-sender limits."""


from openhop_openbot.config import deep_merge, defaults, validate as _validate
from openhop_openbot.engine.bot import Request

from .test_engine import make

KEY = "457d6a54c1863966cbbed3770448f7e50e716405256f359ff460750c8c2558d9"


def engine(**limits):
    eng, store = make({"admins": [{"name": "zane", "pubkey": KEY}]})
    eng.cfg["limits"].update(user_cooldown_s=60, user_max_requests=1, user_window_s=600,
                             **limits)
    return eng


def chan(sender, text="!ping"):
    return Request(sender=sender, text=text, channel="#bot", channel_idx=1, region="*",
                   hops_n=1)


def dm(prefix_hex, text="!ping"):
    return Request(sender="whoever", text=text, channel="dm",
                   sender_prefix=bytes.fromhex(prefix_hex)[:6])


def test_an_admin_on_a_channel_skips_cooldowns_and_the_cap():
    eng = engine()
    for _ in range(4):
        assert eng.handle(chan("zane")).reply
    assert eng.handle(chan("Zane ")).reply          # name case and spacing don't matter


def test_everyone_else_is_still_limited():
    eng = engine()
    assert eng.handle(chan("bob")).reply
    assert eng.handle(chan("bob")).reason == "requester cooldown"


def test_an_admin_dm_is_known_by_key():
    eng = engine()
    for _ in range(3):
        assert eng.handle(dm(KEY)).reply
    assert eng.handle(dm("ab" * 32)).reply
    assert eng.handle(dm("ab" * 32)).reason == "requester cooldown"


def test_is_admin():
    eng = engine()
    assert eng.is_admin(chan("zane")) and eng.is_admin(dm(KEY))
    assert not eng.is_admin(chan("zane2")) and not eng.is_admin(dm("ab" * 32))
    # a key-only admin is never matched by name
    eng.cfg["admins"] = [{"name": "", "pubkey": KEY}]
    assert not eng.is_admin(chan("zane")) and eng.is_admin(dm(KEY))


def test_admins_can_hide_channels_by_dm():
    from openhop_openbot.engine.builtins import _channel_admin
    eng = engine()
    ctx = eng.context(dm(KEY))
    assert _channel_admin(ctx)
    assert not _channel_admin(eng.context(chan("zane")))      # never on a channel


def validate(over):
    return _validate(deep_merge(defaults(), over))


def test_config():
    cfg, problems = validate({})
    assert cfg["admins"] == [] and not problems
    cfg, problems = validate({"admins": [{"name": "zane", "pubkey": KEY.upper()},
                                         {"name": "x", "pubkey": "zz"}, {}, "nope"]})
    assert cfg["admins"] == [{"name": "zane", "pubkey": KEY}]
    assert len([p for p in problems if "admins" in p]) == 3
