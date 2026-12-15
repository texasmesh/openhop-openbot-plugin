"""One advert counts once, however many relayed copies are heard."""

import sqlite3

import pytest

from openhop_openbot.store import Store

KEY = "ab" * 32


@pytest.fixture
def store():
    s = Store(":memory:")
    yield s
    s.close()


def adverts(store):
    return store.nodes_with_key(KEY)[0]["adverts"]


def test_relayed_copies_with_one_timestamp_count_once(store):
    for hops in (0, 2, 3):
        store.upsert_node(KEY, name="Hill", hops=hops, advert=True, advert_ts=1000)
    assert adverts(store) == 1


def test_a_new_timestamp_counts_again(store):
    for ts in (1000, 1000, 2000, 2000, 2000):
        store.upsert_node(KEY, advert=True, advert_ts=ts)
    assert adverts(store) == 2


def test_clock_reset_still_counts(store):
    store.upsert_node(KEY, advert_ts=5000)
    store.upsert_node(KEY, advert_ts=10)
    assert adverts(store) == 2


def test_no_timestamp_without_advert_flag_does_not_count(store):
    store.upsert_node(KEY, name="Hill")
    assert adverts(store) == 0


def test_migration_on_old_schema(tmp_path):
    db = tmp_path / "old.db"
    old = sqlite3.connect(db)
    old.execute("""CREATE TABLE nodes (pubkey TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '',
        type TEXT NOT NULL DEFAULT 'unknown', lat REAL, lon REAL, first_heard INTEGER NOT NULL,
        last_heard INTEGER NOT NULL, last_snr REAL, last_hops INTEGER, last_path TEXT,
        adverts INTEGER NOT NULL DEFAULT 0)""")
    old.execute("INSERT INTO nodes (pubkey, name, first_heard, last_heard, adverts) "
                "VALUES (?, 'Old', 1, 1, 7)", (KEY,))
    old.commit()
    old.close()
    s = Store(db)
    try:
        assert adverts(s) == 7                         # history untouched
        s.upsert_node(KEY, advert=True, advert_ts=100)
        s.upsert_node(KEY, advert=True, advert_ts=100)
        assert adverts(s) == 8
    finally:
        s.close()
    s = Store(db)                                      # reopening is idempotent
    assert adverts(s) == 8
    s.close()
