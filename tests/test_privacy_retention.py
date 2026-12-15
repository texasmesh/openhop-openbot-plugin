"""privacy.message_text_days: message text is kept for that many days, 0 = none."""

import time

import pytest

from openhop_openbot.engine.builtins import fn_lastmsg
from openhop_openbot.store import Store

DAY = 86400


@pytest.fixture
def store():
    s = Store(":memory:")
    yield s
    s.close()


def text_of(store):
    return {r["id"]: r["text"] for r in store._q("SELECT id, text FROM msgs")}


def add(store, n, age_days=0.0, sender="bob"):
    for i in range(n):
        store.record_msg(channel="#bot", sender=sender, text="hello %d" % i,
                         ts=int(time.time() - age_days * DAY))


def test_text_not_stored_at_zero(store):
    store.set_text_retention(0)
    add(store, 2)
    assert set(text_of(store).values()) == {""}
    assert store.msg_count("bob", 0) == 2
    assert store.last_msg("bob") is None


def test_text_stored_at_seven(store):
    store.set_text_retention(7)
    add(store, 1)
    assert store.last_msg("bob")["text"] == "hello 0"


def test_lowering_to_zero_scrubs_everything(store):
    store.set_text_retention(7)
    add(store, 2)
    add(store, 1, age_days=3, sender="amy")
    store.set_text_retention(0)
    assert set(text_of(store).values()) == {""}


def test_lowering_to_two_scrubs_only_old_rows(store):
    store.set_text_retention(7)
    add(store, 1, age_days=0.5)
    add(store, 1, age_days=5)
    store.set_text_retention(2)
    assert sorted(text_of(store).values()) == ["", "hello 0"]


def test_counts_unchanged_by_scrub(store):
    store.set_text_retention(7)
    add(store, 2)
    add(store, 1, sender="amy")
    before = (store.counts()["msgs24"], store.top_talkers(0), store.msg_count("bob", 0))
    store.set_text_retention(0)
    assert (store.counts()["msgs24"], store.top_talkers(0), store.msg_count("bob", 0)) == before
    assert before[0] == 3


def test_prune_scrubs_text_past_retention(store):
    store.set_text_retention(3)
    add(store, 1, age_days=1)
    add(store, 1, age_days=2.9)
    store._x("UPDATE msgs SET ts = ts - ? WHERE id = 2", (DAY,))   # now 3.9 days old
    store.prune()
    assert sorted(text_of(store).values()) == ["", "hello 0"]
    assert len(text_of(store)) == 2                                  # rows stay under 7 days


def test_prune_still_deletes_rows_after_seven_days(store):
    store.set_text_retention(30)
    add(store, 1, age_days=8)
    add(store, 1)
    store.prune()
    assert len(text_of(store)) == 1


def ctx(store):
    return {"store": store, "args": "bob", "max_bytes": 140}


def test_lastmsg_at_zero_says_nothing_is_kept(store):
    store.set_text_retention(0)
    add(store, 1)
    assert fn_lastmsg(ctx(store), None) == "this bot doesn't keep message text"


def test_lastmsg_with_retention_answers(store):
    store.set_text_retention(7)
    add(store, 1)
    out = fn_lastmsg(ctx(store), None)
    assert "hello 0" in out and out.startswith("bob")
    assert fn_lastmsg({**ctx(store), "args": "nobody"}, None).startswith("nothing heard")
