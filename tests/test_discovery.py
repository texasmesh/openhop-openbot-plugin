"""Channel discovery: hashtag channels confirmed from packets the radio heard."""

import os


from openhop_openbot.mesh.discovery import (
    BUILTIN_NAMES,
    MAX_SAMPLES_PER_HASH,
    Discovery,
    tags,
    valid_name,
)
from openhop_openbot.mesh.frames import hashtag_secret
from openhop_openbot.store import Store

from .helpers import chan_hash, grp_payload

NOW = 1_800_000_000.0


def make(**kw):
    d = Discovery(Store(":memory:"))
    d.configure(enabled=True, names=kw.get("names", []), regions=kw.get("regions", []))
    return d


def pkt(n=[0]):
    n[0] += 1
    return "%016x" % n[0]


def hear(d, channel, text="hi", now=NOW, secret=None):
    d.heard(pkt(), grp_payload(text, channel, secret=secret), now)


def names(d, now=NOW):
    return [r["name"] for r in d.listing(now)[0]]


def test_valid_names():
    assert valid_name("#Greeley") == "#Greeley"
    assert valid_name(" #lkwd-wx ") == "#lkwd-wx"
    for bad in ("greeley", "#", "#a b", "#" + "x" * 32, "#ü", "##x", "#a,b"):
        assert valid_name(bad) is None


def test_tags_in_text():
    assert tags("come to #lkwd-wx or #Greeley, not #") == ["#lkwd-wx", "#Greeley"]
    assert tags("email a#b") == []


def test_a_packet_then_its_name():
    d = make()
    hear(d, "#greeley")
    hear(d, "#greeley")
    assert names(d) == []
    rows, private = d.listing(NOW)
    assert private == 1
    status, name, n = d.suggest("#greeley", "onair", by="bob", now=NOW)
    assert (status, name, n) == ("listed", "#greeley", 2)
    rows, private = d.listing(NOW)
    assert rows[0]["name"] == "#greeley" and rows[0]["day"] == 2 and private == 0
    assert d.take_new() == [("#greeley", "onair", "bob")]
    assert d.take_new() == []


def test_a_name_then_its_packet():
    d = make()
    assert d.suggest("#greeley", "onair", by="bob", now=NOW)[0] == "pending"
    hear(d, "#greeley")
    assert names(d) == ["#greeley"]
    assert d.take_new() == [("#greeley", "onair", "bob")]
    hear(d, "#greeley")
    assert d.listing(NOW)[0][0]["day"] == 2


def test_the_name_is_tried_lowercased_too():
    d = make()
    hear(d, "#greeley")
    assert d.suggest("#Greeley", "onair", now=NOW)[:2] == ("listed", "#greeley")


def test_builtin_and_region_names_are_candidates():
    d = make(regions=["#co-den"])
    hear(d, "#test")
    hear(d, "#co-den")
    assert set(names(d)) == {"#test", "#co-den"}
    assert "#test" in BUILTIN_NAMES


def test_operator_names():
    d = make(names=["#mychan"])
    hear(d, "#mychan")
    assert names(d) == ["#mychan"]
    assert d.take_new()[0][1] == "operator"


def test_a_hash_byte_collision_needs_the_right_key():
    target = chan_hash("#greeley")
    other = next("#c%d" % i for i in range(5000) if chan_hash("#c%d" % i) == target)
    d = make()
    d.suggest(other, "onair", now=NOW)
    hear(d, "#greeley")
    assert names(d) == []                       # same byte, wrong key
    assert d.suggest("#greeley", "onair", now=NOW)[0] == "listed"
    hear(d, other)
    assert set(names(d)) == {"#greeley", other}


def test_each_packet_counts_once():
    d = make(names=["#greeley"])
    payload = grp_payload("hi", "#greeley")
    for _ in range(3):
        d.heard("abcd", payload, NOW)               # relays of one packet
    assert d.listing(NOW)[0][0]["day"] == 1


def test_slot_channels_are_counted_and_listed():
    d = make()
    secret = os.urandom(16)
    d.set_known({"#bot": hashtag_secret("#bot"), "Ops": secret})
    hear(d, "#bot")
    hear(d, "ops", secret=secret)
    rows, private = d.listing(NOW)
    assert [(r["name"], r["source"]) for r in rows] == [("#bot", "slot")]
    assert private == 1
    assert d.take_new() == []                    # its own channel is no news


def test_hidden_channels_are_not_listed_or_announced():
    d = make()
    hear(d, "#greeley")
    d.suggest("#greeley", "onair", now=NOW)
    assert d.hide("#greeley") and names(d) == []
    assert d.suggest("#greeley", "onair", now=NOW)[0] == "already"
    assert d.suggest("#greeley", "onair", now=NOW, admin=True)[0] == "shown"
    assert names(d) == ["#greeley"]
    assert not d.hide("#nope")


def test_hidden_before_notice_is_not_announced():
    d = make()
    d.suggest("#greeley", "onair", now=NOW)
    hear(d, "#greeley")
    d.hide("#greeley")
    assert d.take_new() == []


def test_dry_run_changes_nothing():
    d = make()
    hear(d, "#greeley")
    assert d.suggest("#greeley", "onair", now=NOW, dry=True)[0] == "listed"
    assert names(d) == [] and d.take_new() == []


def test_invalid_suggestion():
    assert make().suggest("greeley", "onair", now=NOW)[0] == "invalid"


def test_samples_are_capped_per_hash():
    d = make()
    for i in range(MAX_SAMPLES_PER_HASH + 5):
        hear(d, "#greeley", text="m%d" % i)
    assert d.summary(NOW)["samples"] == MAX_SAMPLES_PER_HASH
    assert d.suggest("#greeley", "onair", now=NOW)[2] == MAX_SAMPLES_PER_HASH


def test_listing_order_and_windows():
    d = make(names=["#a", "#b"])
    hear(d, "#a", now=NOW - 3 * 86400)
    hear(d, "#a", now=NOW - 3 * 86400)
    hear(d, "#a", now=NOW - 3 * 86400)
    hear(d, "#b", now=NOW)
    rows, _ = d.listing(NOW)
    assert [(r["name"], r["day"], r["week"]) for r in rows] == [("#b", 1, 1), ("#a", 0, 3)]
    hear(d, "#a", now=NOW - 9 * 86400)
    assert d.listing(NOW + 8 * 86400)[0] == []


def test_state_survives_a_restart():
    store = Store(":memory:")
    d = Discovery(store)
    d.configure(enabled=True, names=[], regions=[])
    hear(d, "#greeley")
    d.suggest("#greeley", "onair", by="bob", now=NOW)
    d.suggest("#later", "onair", now=NOW)
    d.hide("#greeley")
    d2 = Discovery(store)
    d2.configure(enabled=True, names=[], regions=[])
    assert d2.listing(NOW)[0] == [] and d2.hide("#greeley") is True
    d2.show("#greeley")
    assert names(d2) == ["#greeley"]
    hear(d2, "#later")
    assert "#later" in names(d2)


def test_chat_candidates_expire():
    d = make()
    d.suggest("#old", "chat", now=NOW - 31 * 86400)
    d.prune(NOW)
    hear(d, "#old")
    assert names(d) == []


def test_disabled_ignores_packets():
    d = make(names=["#greeley"])
    d.configure(enabled=False, names=["#greeley"], regions=[])
    hear(d, "#greeley")
    assert names(d) == []


def test_garbage_payloads_are_ignored():
    d = make()
    d.heard(pkt(), b"", NOW)
    d.heard(pkt(), b"\x01\x02", NOW)
    assert d.summary(NOW)["samples"] == 0


def test_public_is_listed_by_its_well_known_key():
    d = make()
    secret = os.urandom(16)
    d.set_known({}, public=secret)
    hear(d, "Public", secret=secret)
    rows, private = d.listing(NOW)
    assert [(r["name"], r["source"]) for r in rows] == [("Public", "public")] and private == 0


def test_summary_includes_slots_and_hidden():
    d = make()
    d.set_known({"#bot": hashtag_secret("#bot")})
    hear(d, "#bot")
    hear(d, "#greeley")
    d.suggest("#greeley", "onair", now=NOW)
    d.hide("#greeley")
    got = {(c["name"], c["source"], c["hidden"]) for c in d.summary(NOW)["channels"]}
    assert got == {("#bot", "slot", False), ("#greeley", "onair", True)}


def test_hiding_a_name_only_corescope_knows():
    d = make()
    d.set_remote([{"name": "#spam", "count": 5, "last": NOW}], NOW)
    assert [n for n, _ in d.on_air_names(NOW)] == ["#spam"]
    assert d.hide("#spam")
    assert d.on_air_names(NOW) == []
    assert d.show("#spam") and d.on_air_names(NOW) == [("#spam", False)]


def test_on_air_names_leave_out_public():
    d = make()
    secret = os.urandom(16)
    d.set_known({}, public=secret)
    hear(d, "Public", secret=secret)
    assert d.on_air_names(NOW) == []
