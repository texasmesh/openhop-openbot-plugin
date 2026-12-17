"""NWS alert decisions: chains, freshness, suppression, the cap and the text."""

import json
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from openhop_openbot.engine.alerts import (BOOK_MAX, FRESH_S, HEARD_MAX, KEEP_MAX_S, LINE_RE,
                                           AlertBook, area_text, cap_allows, code_for,
                                           format_line, summary)

TZ = "America/Chicago"
# Tue 2026-12-15 14:02 in Chicago
NOW = datetime(2026, 12, 15, 14, 2, tzinfo=ZoneInfo(TZ)).timestamp()
ZONES = {"COC491": "Broomfield, CO", "COC453": "Gilpin, CO", "COZ192": "Broomfield, CO"}
ALL = {"Extreme", "Severe", "Moderate", "Minor"}


def oid(n):
    return "urn:oid:2.49.0.1.840.0.%d" % n


@dataclass(frozen=True)
class Alert:
    id: str
    event: str = "Flood Warning"
    severity: str = "Severe"
    message_type: str = "Alert"
    sent: float = NOW - 60
    expires: float = NOW + 3600
    ugc: tuple = ("COC491",)
    references: tuple = ()


def observe(book, *alerts, baseline=False, now=NOW, severities=ALL):
    return book.observe(list(alerts), ZONES, severities, now, baseline)


# ------------------------------------------------------------------ chains

def test_new_fresh_alert_is_pending_with_its_own_key():
    book = AlertBook()
    due = observe(book, Alert(oid(1)))
    assert [c.key for c in due] == [oid(1)]
    c = due[0]
    assert c.state == "pending" and c.code == code_for(oid(1))
    assert c.area == "Broomfield, CO" and c.first_seen == NOW


def test_update_joins_chain_and_is_not_announced_again():
    book = AlertBook()
    observe(book, Alert(oid(1)))
    book.mark(oid(1), "sent")
    upd = Alert(oid(2), message_type="Update", sent=NOW - 30, expires=NOW + 7200,
                ugc=("COC491", "COC453"), references=((oid(1), NOW - 60),))
    assert observe(book, upd) == []
    [c] = book.active(NOW)
    assert c.key == oid(1) and c.state == "sent"
    assert c.expires == NOW + 7200 and c.area == "Broomfield, CO; Gilpin, CO"


def test_update_referencing_only_an_intermediate_id_joins_the_chain():
    book = AlertBook()
    observe(book, Alert(oid(1)))
    observe(book, Alert(oid(2), "Flood Warning", message_type="Update", sent=NOW - 50,
                        references=((oid(1), NOW - 60),)))
    book.mark(oid(1), "sent")
    third = Alert(oid(3), message_type="Update", sent=NOW - 10,
                  references=((oid(2), NOW - 50),))
    assert observe(book, third) == []
    assert len(book) == 1 and book.get(oid(1)).sent == NOW - 10


def test_key_is_the_oldest_reference_ties_by_id():
    book = AlertBook()
    a = Alert(oid(9), message_type="Update", references=(
        (oid(7), NOW - 500), (oid(5), NOW - 900), (oid(4), NOW - 900), (oid(6), NOW - 100)))
    [c] = observe(book, a)
    assert c.key == oid(4) and c.code == code_for(oid(4))


def test_two_bots_seeing_different_parts_agree_on_the_code():
    one, two = AlertBook(), AlertBook()
    observe(one, Alert(oid(1), sent=NOW - 600))
    upd = Alert(oid(2), message_type="Update", references=((oid(1), NOW - 600),))
    [c2] = observe(two, upd)
    assert one.get(oid(1)).code == c2.code


def test_stale_and_baseline_are_seen_not_announced():
    book = AlertBook()
    assert observe(book, Alert(oid(1), sent=NOW - FRESH_S - 1)) == []
    assert book.get(oid(1)).state == "seen" and book.get(oid(1)).reason == "stale"
    assert observe(book, Alert(oid(2), sent=NOW - FRESH_S))[0].key == oid(2)
    assert observe(book, Alert(oid(3)), baseline=True) == []
    assert book.get(oid(3)).reason == "baseline"
    # seen again later: still nothing
    assert observe(book, Alert(oid(1), sent=NOW - FRESH_S - 1), Alert(oid(3))) == []


def test_repeated_polls_are_idempotent():
    book = AlertBook()
    a = Alert(oid(1))
    assert len(observe(book, a)) == 1
    assert observe(book, a) == []          # still pending, not newly due
    book.mark(oid(1), "sent")
    assert observe(book, a) == []


@pytest.mark.parametrize("kw", [
    {"severity": "Minor"}, {"expires": NOW}, {"ugc": ("CAC001",)},
    {"message_type": "Cancel"},
])
def test_unwanted_alerts_are_ignored(kw):
    book = AlertBook()
    assert observe(book, Alert(oid(1), **kw), severities={"Extreme", "Severe"}) == []
    assert len(book) == 0


def test_unwanted_then_upgraded_is_a_new_chain_keyed_on_the_original():
    book = AlertBook()
    observe(book, Alert(oid(1), severity="Moderate"), severities={"Severe"})
    upd = Alert(oid(2), message_type="Update", references=((oid(1), NOW - 60),))
    [c] = observe(book, upd, severities={"Severe"})
    assert c.key == oid(1)


def test_cancel_ends_the_chain_quietly():
    book = AlertBook()
    observe(book, Alert(oid(1)))
    cancel = Alert(oid(2), message_type="Cancel", references=((oid(1), NOW - 60),))
    assert observe(book, cancel) == []
    c = book.get(oid(1))
    assert c.state == "seen" and c.reason == "cancelled"
    assert book.active(NOW) == []
    # a straggling update cannot revive it
    upd = Alert(oid(3), message_type="Update", sent=NOW,
                references=((oid(1), NOW - 60),))
    assert observe(book, upd) == [] and book.get(oid(1)).reason == "cancelled"


def test_cancel_in_the_same_batch_removes_it_from_due():
    book = AlertBook()
    cancel = Alert(oid(2), message_type="Cancel", sent=NOW - 10,
                   references=((oid(1), NOW - 60),))
    assert observe(book, Alert(oid(1)), cancel) == []


def test_cancel_for_an_unknown_chain_keeps_it_quiet():
    book = AlertBook()
    observe(book, Alert(oid(2), message_type="Cancel", references=((oid(1), NOW - 60),)))
    assert observe(book, Alert(oid(1))) == []
    assert book.get(oid(1)).state == "seen"


def test_upgrade_to_extreme_is_announced_exactly_once():
    book = AlertBook()
    observe(book, Alert(oid(1)))
    book.mark(oid(1), "sent")
    assert book.get(oid(1)).announced_severity == "Severe"
    up = Alert(oid(2), message_type="Update", severity="Extreme", sent=NOW - 30,
               references=((oid(1), NOW - 60),))
    # both messages are listed on each poll; the older one must not undo the upgrade
    [c] = observe(book, Alert(oid(1)), up)
    assert c.key == oid(1) and c.state == "pending" and c.severity == "Extreme"
    assert observe(book, Alert(oid(1)), up) == []
    book.mark(oid(1), "sent")
    assert book.get(oid(1)).announced_severity == "Extreme"
    up2 = Alert(oid(3), message_type="Update", severity="Extreme", sent=NOW - 5,
                references=((oid(2), NOW - 30),))
    assert observe(book, up2) == []


def test_upgrade_of_a_chain_never_sent_is_not_reannounced():
    book = AlertBook()
    observe(book, Alert(oid(1)), baseline=True)
    up = Alert(oid(2), message_type="Update", severity="Extreme",
               references=((oid(1), NOW - 60),))
    assert observe(book, up) == []


def test_extreme_from_the_start_is_not_reannounced():
    book = AlertBook()
    observe(book, Alert(oid(1), severity="Extreme"))
    book.mark(oid(1), "sent")
    up = Alert(oid(2), message_type="Update", severity="Extreme",
               references=((oid(1), NOW - 60),))
    assert observe(book, up) == []


def test_due_ordering_extreme_first_then_by_sent():
    book = AlertBook()
    due = observe(book,
                  Alert(oid(1), severity="Minor", sent=NOW - 100),
                  Alert(oid(2), severity="Severe", sent=NOW - 50),
                  Alert(oid(3), severity="Extreme", sent=NOW - 10),
                  Alert(oid(4), severity="Severe", sent=NOW - 90),
                  Alert(oid(5), severity="Moderate", sent=NOW - 200))
    assert [c.key for c in due] == [oid(3), oid(4), oid(2), oid(5), oid(1)]


def test_active_is_newest_first_and_excludes_expired():
    book = AlertBook()
    observe(book, Alert(oid(1), sent=NOW - 100), Alert(oid(2), sent=NOW - 10),
            Alert(oid(3), sent=NOW - 50, expires=NOW + 10))
    assert [c.key for c in book.active(NOW)] == [oid(2), oid(3), oid(1)]
    assert [c.key for c in book.active(NOW + 10)] == [oid(2), oid(1)]


def test_mark_rejects_unknown_states_and_ignores_unknown_keys():
    book = AlertBook()
    book.mark("nope", "sent")
    with pytest.raises(ValueError):
        book.mark("nope", "bogus")


def test_area_text_in_zone_order_without_duplicates():
    assert area_text(("COZ192", "COC453", "COC491"), ZONES) == "Broomfield, CO; Gilpin, CO"
    assert area_text(("CAC001",), ZONES) == ""


# ------------------------------------------------------------------- heard

def _line(code, event="Flood Warning"):
    return "WX: %s, Broomfield, CO, until Tue 3:02 PM [%s]" % (event, code)


def test_heard_exact_match_suppresses():
    book = AlertBook()
    observe(book, Alert(oid(1)))
    code = code_for(oid(1))
    assert book.heard("  " + _line(code) + " ", "Bot2", True) == oid(1)
    c = book.get(oid(1))
    assert (c.state, c.reason, c.heard_from) == ("heard", "suppressed", "Bot2")


def test_heard_minimal_line_and_seen_chain():
    book = AlertBook()
    observe(book, Alert(oid(1)), baseline=True)
    assert book.heard("WX: Flood Warning, [%s]" % code_for(oid(1)), "B", True) == oid(1)


@pytest.mark.parametrize("text,peer", [
    (_line(code_for(oid(1)), "Flood Watch"), True),           # wrong event
    (_line(code_for(oid(2))), True),                          # wrong code
    (_line(code_for(oid(1))), False),                         # not a peer
    (_line(code_for(oid(1))).lower(), True),                  # near misses
    (_line(code_for(oid(1))).replace("WX: ", "WX:"), True),
    (_line(code_for(oid(1))).replace(" [", " [[", 1), True),
    (_line(code_for(oid(1))) + ".", True),
    ("@bot " + _line(code_for(oid(1))), True),
    ("WX: Flood Warning [%s]" % code_for(oid(1)), True),
    ("", True),
])
def test_heard_rejects(text, peer):
    book = AlertBook()
    observe(book, Alert(oid(1)))
    assert book.heard(text, "B", peer) is None
    assert book.get(oid(1)).state == "pending"


@pytest.mark.parametrize("state,reason", [("sent", ""), ("skipped", "cap"),
                                          ("seen", "cancelled")])
def test_heard_ignores_chains_not_pending_or_seen(state, reason):
    book = AlertBook()
    observe(book, Alert(oid(1)))
    book.mark(oid(1), state, reason)
    assert book.heard(_line(code_for(oid(1))), "B", True) is None
    assert book.get(oid(1)).state == state


def test_heard_matches_what_format_line_produces():
    book = AlertBook()
    [c] = observe(book, Alert(oid(1)))
    line = format_line(c.event, c.area, c.expires, TZ, c.code, 133, now=NOW)
    assert book.heard(line, "B", True) == oid(1)


# ------------------------------------------------------------------- prune

def test_prune_expired_and_old_and_tombstones_hold():
    book = AlertBook()
    observe(book, Alert(oid(1), expires=NOW + 10), Alert(oid(2), expires=NOW + 30 * 86400))
    book.prune(NOW + 10)
    assert book.get(oid(1)) is None and book.get(oid(2)) is not None
    book.prune(NOW + KEEP_MAX_S + 1)
    assert len(book) == 0
    # oid(1) reissued with a later expiry and a fresh sent: still not announced
    later = NOW + KEEP_MAX_S + 100
    assert observe(book, Alert(oid(1), sent=later, expires=later + 3600), now=later) == []
    assert book.get(oid(1)).state == "seen"


def test_tombstones_cover_intermediate_ids():
    book = AlertBook()
    observe(book, Alert(oid(1), expires=NOW + 10),
            Alert(oid(2), message_type="Update", sent=NOW - 30, expires=NOW + 10,
                  references=((oid(1), NOW - 60),)))
    book.prune(NOW + 10)
    t = NOW + 20
    upd = Alert(oid(3), message_type="Update", sent=t, expires=t + 3600,
                references=((oid(2), NOW - 30),))
    assert observe(book, upd, now=t) == []


def test_prune_over_book_max_drops_earliest_expiry():
    book = AlertBook()
    alerts = [Alert(oid(i), expires=NOW + 1000 + i) for i in range(BOOK_MAX + 5)]
    observe(book, *alerts)
    book.prune(NOW)
    assert len(book) == BOOK_MAX
    assert all(book.get(oid(i)) is None for i in range(5))
    assert book.get(oid(5)) is not None


# -------------------------------------------------------------------- json

def test_json_round_trip():
    book = AlertBook()
    observe(book, Alert(oid(1)), Alert(oid(5), severity="Extreme", expires=NOW + 10),
            Alert(oid(2), message_type="Update", sent=NOW - 30,
                  references=((oid(1), NOW - 60),)))
    book.mark(oid(1), "sent")
    book.heard(_line(code_for(oid(5)), "Flood Warning"), "Bot2", True)
    book.prune(NOW + 10)
    data = json.loads(json.dumps(book.to_json()))
    again = AlertBook.from_json(data)
    assert again.to_json() == book.to_json()
    assert again.get(oid(1)) == book.get(oid(1))
    # the index survived: an update referencing the intermediate id joins
    up = Alert(oid(3), message_type="Update", severity="Extreme", sent=NOW,
               references=((oid(2), NOW - 30),))
    assert [c.key for c in again.observe([up], ZONES, ALL, NOW, False)] == [oid(1)]
    # and the tombstone survived
    t = NOW + 20
    assert again.observe([Alert(oid(5), sent=t, expires=t + 99)], ZONES, ALL, t, False) == []


@pytest.mark.parametrize("junk", [
    None, 3, "x", [], {"chains": 5}, {"chains": [None, 1, "x"]},
    {"chains": [{"key": oid(1)}]},
    {"chains": [{"key": oid(1), "event": "E", "severity": "Severe", "area": "",
                 "state": "bogus", "first_seen": 1, "sent": 1, "expires": 2}]},
    {"chains": [{"key": oid(1), "event": "E", "severity": "Severe", "area": "",
                 "state": "sent", "first_seen": "1", "sent": 1, "expires": 2}]},
    {"chains": [{"key": oid(1), "event": "E", "severity": "Severe", "area": "",
                 "state": "sent", "first_seen": float("nan"), "sent": 1, "expires": 2}]},
    {"tombs": 7},
])
def test_from_json_on_junk_is_empty(junk):
    book = AlertBook.from_json(junk)
    assert len(book) == 0
    assert observe(book, Alert(oid(1)))[0].key == oid(1)


def test_from_json_keeps_good_chains_and_recomputes_code():
    good = AlertBook()
    observe(good, Alert(oid(1)))
    data = good.to_json()
    data["chains"][0]["code"] = "0000"
    data["chains"].append({"key": 5})
    book = AlertBook.from_json(data)
    assert len(book) == 1 and book.get(oid(1)).code == code_for(oid(1))


# ------------------------------------------------------------- format_line

EXP = datetime(2026, 12, 15, 21, 30, tzinfo=ZoneInfo(TZ)).timestamp()
CODE = "A3F9"


def test_format_line_full():
    line = format_line("Flood Warning", "Broomfield, CO", EXP, TZ, CODE, 200, now=NOW)
    assert line == "WX: Flood Warning, Broomfield, CO, until Tue 9:30 PM [A3F9]"
    assert LINE_RE.fullmatch(line)


def test_format_line_date_when_far_and_utc_fallback():
    far = NOW + 8 * 86400
    line = format_line("Flood Warning", "", far, TZ, CODE, 200, now=NOW)
    assert line == "WX: Flood Warning, until Wed Dec 23 2:02 PM [A3F9]"
    utc = format_line("Flood Warning", "", EXP, "Not/AZone", CODE, 200, now=NOW)
    assert utc == "WX: Flood Warning, until Wed 3:30 AM [A3F9]"


def test_format_line_shortening_order():
    area = "Broomfield, CO; Gilpin, CO; Elbert County, CO"
    full = format_line("Flood Warning", area, EXP, TZ, CODE, 500, now=NOW)
    n = len(full)
    assert full.endswith("Elbert County, CO, until Tue 9:30 PM [A3F9]")
    a = format_line("Flood Warning", area, EXP, TZ, CODE, n - 1, now=NOW)
    assert a == "WX: Flood Warning, Broomfield, CO; Gilpin, CO and 1 more, until Tue 9:30 PM [A3F9]"
    b = format_line("Flood Warning", area, EXP, TZ, CODE, len(a) - 1, now=NOW)
    assert b == "WX: Flood Warning, Broomfield, CO and 2 more, until Tue 9:30 PM [A3F9]"
    c = format_line("Flood Warning", area, EXP, TZ, CODE, len(b) - 1, now=NOW)
    assert "..." in c and "until" in c
    no_area = "WX: Flood Warning, until Tue 9:30 PM [A3F9]"
    assert format_line("Flood Warning", area, EXP, TZ, CODE, len(no_area), now=NOW) == no_area
    bare = "WX: Flood Warning, [A3F9]"
    assert format_line("Flood Warning", area, EXP, TZ, CODE, len(bare), now=NOW) == bare
    assert format_line("Flood Warning", area, EXP, TZ, CODE, len(bare) - 1, now=NOW) is None


@pytest.mark.parametrize("room", range(0, 140))
def test_format_line_always_fits_matches_and_keeps_code(room):
    area = "Broomfield, CO; Gilpin, CO; Baca, CO; Larimer, CO"
    line = format_line("Severe Thunderstorm Warning", area, EXP, TZ, CODE, room, now=NOW)
    if line is None:
        assert room < len("WX: Severe Thunderstorm Warning, [A3F9]")
        return
    assert len(line.encode("utf-8")) <= room
    assert LINE_RE.fullmatch(line)
    assert line.startswith("WX: Severe Thunderstorm Warning, ") and line.endswith(" [A3F9]") \
        or line == "WX: Severe Thunderstorm Warning, [A3F9]"


@pytest.mark.parametrize("event,area,code", [
    ("Flood Warning", "Broomfield, CO", "a3f9"), ("Flood Warning", "x", "A3F"),
    ("", "x", CODE), ("Flood, Warning", "x", CODE), ("Flood @Warning", "", CODE),
    ("Flood Warning!", "", CODE),
])
def test_format_line_none_on_bad_input(event, area, code):
    assert format_line(event, area, EXP, TZ, code, 200, now=NOW) is None


def test_format_line_bad_area_is_dropped_not_sent():
    line = format_line("Flood Warning", "#test @all", EXP, TZ, CODE, 200, now=NOW)
    assert line == "WX: Flood Warning, until Tue 9:30 PM [A3F9]"


def test_format_line_unusable_expiry_drops_until():
    for bad in (float("inf"), float("nan"), 1e20):
        assert format_line("Flood Warning", "", bad, TZ, CODE, 200, now=NOW) == \
            "WX: Flood Warning, [A3F9]"


# -------------------------------------------------------------------- cap

@pytest.mark.parametrize("sev,sent,mx,ok", [
    ("Moderate", 2, 4, True), ("Moderate", 3, 4, False), ("Minor", 3, 4, False),
    ("Severe", 3, 4, True), ("Extreme", 3, 4, True), ("Severe", 4, 4, False),
    ("Extreme", 5, 4, False), ("Moderate", 0, 1, False), ("Severe", 0, 1, True),
    ("Extreme", 1, 1, False),
])
def test_cap_allows(sev, sent, mx, ok):
    assert cap_allows(sev, sent, mx) is ok


# ---------------------------------------------------------------- summary

FORBIDDEN = set("@#![]")


def test_summary_lists_active_chains():
    book = AlertBook()
    observe(book, Alert(oid(1), sent=NOW - 100, expires=EXP),
            Alert(oid(2), event="High Wind Warning", ugc=("COC453",), sent=NOW - 10,
                  expires=EXP + 86400), baseline=True)
    text = summary(book.active(NOW), NOW - 60, NOW, TZ, 3)
    assert text == ("alerts as of 14:01: High Wind Warning (Gilpin, CO) til Wed 9:30 PM; "
                    "Flood Warning (Broomfield, CO) til 9:30 PM")


def test_summary_no_alerts_and_unavailable():
    assert summary([], NOW - 600, NOW, TZ, 3) == "no active alerts in 3 areas as of 13:52"
    assert summary([], NOW, NOW, TZ, 1) == "no active alerts in 1 area as of 14:02"
    assert summary([], NOW - 601, NOW, TZ, 3) == "alerts unavailable since 13:51"
    assert summary([], None, NOW, TZ, 3) == "alerts unavailable"


def test_summary_never_has_forbidden_characters():
    book = AlertBook()
    observe(book, Alert(oid(1), event="Flood [Warning]!"), baseline=True)
    book.get(oid(1)).area = "#chan @all [x]!"
    for text in (summary(book.active(NOW), NOW, NOW, TZ, 2), summary([], NOW, NOW, TZ, 2),
                 summary([], NOW - 9999, NOW, TZ, 2), summary([], None, NOW, TZ, 2)):
        assert not FORBIDDEN & set(text), text


def test_an_upgrade_to_extreme_is_due_after_another_bot_announced_it():
    from types import SimpleNamespace as A
    now = 1_800_000_000.0
    zones, sev = {"COC491": "Broomfield, CO"}, {"Extreme", "Severe"}

    def mk(i, mt="Alert", s="Severe", sent=now - 60, refs=()):
        return A(id=i, event="Tornado Warning", severity=s, message_type=mt, sent=sent,
                 expires=now + 7200, ugc=("COC491",), references=refs)
    b = AlertBook()
    c = b.observe([mk("urn:oid:9.1")], zones, sev, now, False)[0]
    b.mark(c.key, "heard", reason="suppressed", heard_from="BotN")
    up = b.observe([mk("urn:oid:9.2", mt="Update", s="Extreme", sent=now + 60,
                       refs=(("urn:oid:9.1", now - 60),))], zones, sev, now + 90, False)
    assert [(x.severity, x.state) for x in up] == [("Extreme", "pending")]
    line = format_line(up[0].event, up[0].area, up[0].expires, "UTC", up[0].code, 120, now=now)
    assert b.heard(line, "BotN", True) == c.key          # one bot still sends the upgrade


# ------------------------------------------------- heard before it was polled

def test_a_peer_line_heard_before_the_poll_suppresses_the_new_chain():
    book = AlertBook()
    code = code_for(oid(1))
    assert book.heard(_line(code), "Bot2", True, now=NOW - 30) is None   # no chain yet
    assert observe(book, Alert(oid(1))) == []
    c = book.get(oid(1))
    assert (c.state, c.reason, c.heard_from) == ("heard", "suppressed", "Bot2")
    assert [x.key for x in book.active(NOW)] == [oid(1)]


def test_a_buffered_line_needs_the_same_event_code_and_a_peer():
    code = code_for(oid(1))
    for text, peer in ((_line(code, "Flood Watch"), True), (_line(code_for(oid(2))), True),
                       (_line(code), False), ("WX: Flood Warning [%s]" % code, True)):
        book = AlertBook()
        book.heard(text, "Bot2", peer, now=NOW - 30)
        assert [c.key for c in observe(book, Alert(oid(1)))] == [oid(1)], text


def test_a_buffered_line_counts_from_the_chains_first_message():
    # the peer announced the alert; this bot first sees the chain through an update
    book = AlertBook()
    book.heard(_line(code_for(oid(1))), "Bot2", True, now=NOW - 500)
    upd = Alert(oid(2), message_type="Update", sent=NOW - 60,
                references=((oid(1), NOW - 600),))
    assert observe(book, upd) == []
    assert book.get(oid(1)).state == "heard"


def test_the_heard_buffer_expires_after_fresh_s():
    book = AlertBook()
    book.heard(_line(code_for(oid(1))), "Bot2", True, now=NOW - FRESH_S - 1)
    assert [c.key for c in observe(book, Alert(oid(1)))] == [oid(1)]
    assert book.to_json()["heard"] == []


def test_the_heard_buffer_is_capped_and_keeps_one_entry_per_line_and_sender():
    book = AlertBook()
    for n in range(HEARD_MAX + 50):
        book.heard(_line(code_for(oid(n))), "Bot2", True, now=NOW - 100 + n * 0.1)
    book.heard(_line(code_for(oid(HEARD_MAX + 49))), "Bot2", True, now=NOW)
    heard = book.to_json()["heard"]
    assert len(heard) == HEARD_MAX and heard[-1][3] == NOW
    assert heard[0][0] == code_for(oid(50))


def test_an_upgrade_heard_before_the_poll_is_not_sent_again():
    book = AlertBook()
    observe(book, Alert(oid(1)))
    book.mark(oid(1), "sent")
    code = code_for(oid(1))
    book.heard(_line(code), "Bot2", True, now=NOW - 50)       # the first line: not the upgrade
    up = Alert(oid(2), severity="Extreme", message_type="Update", sent=NOW - 20,
               references=((oid(1), NOW - 60),))
    assert [c.key for c in observe(book, up)] == [oid(1)]
    book.mark(oid(1), "sent")

    book2 = AlertBook()
    observe(book2, Alert(oid(1)))
    book2.mark(oid(1), "sent")
    book2.heard(_line(code), "Bot2", True, now=NOW - 10)      # after the upgrade was sent
    assert observe(book2, up) == []
    c = book2.get(oid(1))
    assert (c.state, c.heard_from, c.announced_severity) == ("heard", "Bot2", "Extreme")


def test_the_heard_buffer_round_trips_and_is_validated():
    book = AlertBook()
    book.heard(_line(code_for(oid(1))), "Bot2", True, now=NOW - 30)
    data = json.loads(json.dumps(book.to_json()))
    assert data["heard"] == [[code_for(oid(1)), "Flood Warning", "Bot2", NOW - 30]]
    again = AlertBook.from_json(data)
    assert again.to_json() == book.to_json()
    assert observe(again, Alert(oid(1))) == []
    data["heard"] += [None, 5, ["abcd", "E", "B", 1], ["ABCD", "", "B", 1],
                      ["ABCD", "E", 3, 1], ["ABCD", "E", "B", float("nan")],
                      ["ABCD", "E", "B", True], ["ABCD", "E", "B"], ["ABCD", "x" * 301, "B", 1]]
    assert AlertBook.from_json(data).to_json()["heard"] == [list(h) for h in book._heard]
    assert len(AlertBook.from_json({"heard": "x"})) == 0


# --------------------------------------------------- absent from the fetch

def test_an_alert_absent_from_the_next_fetch_is_no_longer_active():
    book = AlertBook()
    observe(book, Alert(oid(1)), Alert(oid(2), event="Wind Advisory"), baseline=True)
    assert len(book.active(NOW)) == 2
    observe(book, Alert(oid(2), event="Wind Advisory"))
    assert [c.key for c in book.active(NOW)] == [oid(2)]
    assert "Flood Warning" not in summary(book.active(NOW), NOW, NOW, TZ, 3)
    observe(book)                                            # nothing listed
    assert book.active(NOW) == []
    assert summary(book.active(NOW), NOW, NOW, TZ, 3) == "no active alerts in 3 areas as of 14:02"
    # listed again: back in the list, but not announced again
    assert observe(book, Alert(oid(1))) == []
    assert [c.key for c in book.active(NOW)] == [oid(1)]


def test_a_pending_chain_that_leaves_the_fetch_ends():
    book = AlertBook()
    assert [c.key for c in observe(book, Alert(oid(1)))] == [oid(1)]
    assert observe(book) == []
    c = book.get(oid(1))
    assert (c.state, c.reason) == ("seen", "ended")
    assert observe(book, Alert(oid(1))) == []                # not due again


def test_an_update_moving_out_of_the_zones_leaves_the_list():
    book = AlertBook()
    observe(book, Alert(oid(1)), baseline=True)
    moved = Alert(oid(2), message_type="Update", sent=NOW - 30, ugc=("OKC001",),
                  references=((oid(1), NOW - 60),))
    observe(book, moved)
    assert book.active(NOW) == []


def test_present_round_trips_and_an_older_book_lists_everything():
    book = AlertBook()
    observe(book, Alert(oid(1)), Alert(oid(2)), baseline=True)
    observe(book, Alert(oid(2)))
    data = json.loads(json.dumps(book.to_json()))
    assert data["present"] == [oid(2)]
    assert [c.key for c in AlertBook.from_json(data).active(NOW)] == [oid(2)]
    data.pop("present")                                      # written by 2.7.0
    assert len(AlertBook.from_json(data).active(NOW)) == 2
    data["present"] = [oid(2), 5, "", None]
    assert [c.key for c in AlertBook.from_json(data).active(NOW)] == [oid(2)]


# ------------------------------------------------------- summary's filter

def test_summary_names_the_severity_filter():
    book = AlertBook()
    observe(book, Alert(oid(1), sent=NOW - 100, expires=EXP), baseline=True)
    sev = {"Severe", "Extreme"}
    assert summary(book.active(NOW), NOW - 60, NOW, TZ, 3, severities=sev).startswith(
        "Extreme/Severe alerts as of 14:01: Flood Warning")
    assert summary([], NOW, NOW, TZ, 3, severities=sev) == \
        "no Extreme/Severe alerts in 3 areas as of 14:02"
    assert summary([], NOW, NOW, TZ, 1, severities=["Minor", "Extreme", "Moderate"]) == \
        "no Extreme/Moderate/Minor alerts in 1 area as of 14:02"
    assert summary([], NOW, NOW, TZ, 3, severities=ALL) == \
        "no active alerts in 3 areas as of 14:02"
    assert summary(book.active(NOW), NOW, NOW, TZ, 3, severities=ALL).startswith("alerts as of")
    assert summary([], None, NOW, TZ, 3, severities=sev) == "alerts unavailable"


# --------------------------------------------------------- event allowlist

def test_event_allowlist_replaces_the_severities():
    book = AlertBook()
    due = book.observe([Alert(oid(1), event="Freeze Warning", severity="Moderate"),
                        Alert(oid(2), event="Tornado Warning", severity="Extreme"),
                        Alert(oid(3), event="Wind Advisory", severity="Moderate")],
                       ZONES, {"Extreme", "Severe"}, NOW, False,
                       events={"Freeze Warning", "Air Quality Alert"})
    assert [c.event for c in due] == ["Freeze Warning"]
    assert len(book) == 1


def test_empty_event_allowlist_leaves_the_severities_in_charge():
    for events in (None, set(), []):
        due = AlertBook().observe([Alert(oid(1), event="Freeze Warning", severity="Moderate"),
                                   Alert(oid(2), severity="Severe")],
                                  ZONES, {"Severe"}, NOW, False, events=events)
        assert [c.key for c in due] == [oid(2)]


def test_event_allowlist_still_reannounces_an_upgrade_to_extreme():
    book = AlertBook()
    allow = {"Flood Warning"}
    [c] = book.observe([Alert(oid(1))], ZONES, set(), NOW, False, events=allow)
    book.mark(c.key, "sent")
    upd = Alert(oid(2), severity="Extreme", message_type="Update", sent=NOW - 30,
                references=((oid(1), NOW - 60),))
    [c2] = book.observe([upd], ZONES, set(), NOW, False, events=allow)
    assert c2.key == oid(1) and c2.severity == "Extreme"


def test_summary_names_an_event_allowlist():
    assert summary([], NOW, NOW, TZ, 2, severities={"Extreme"}, events={"Freeze Warning"}) \
        == "no selected alerts in 2 areas as of 14:02"
    assert summary([], NOW, NOW, TZ, 2, severities={"Extreme"}, events=set()) \
        == "no Extreme alerts in 2 areas as of 14:02"


def test_summary_with_an_allowlist_leaves_out_chains_kept_from_an_earlier_filter():
    book = AlertBook()
    observe(book, Alert(oid(1), event="Tornado Warning", severity="Extreme"))
    text = summary(book.active(NOW), NOW, NOW, TZ, 1, events={"Freeze Warning"})
    assert text == "no selected alerts in 1 area as of 14:02"


def test_the_reserved_slot_goes_by_severity_also_for_allowlisted_events():
    assert not cap_allows("Moderate", 0, 1)     # documented: at 1/hour Moderate never goes
    assert cap_allows("Moderate", 0, 2) and cap_allows("Severe", 0, 1)
