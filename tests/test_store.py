"""store.py: what is kept in openbot.db, across restarts and upgrades."""

import sqlite3
import threading

import pytest

from openhop_openbot.hub import Hub
from openhop_openbot.store import (
    LIMIT_RETENTION_S,
    MSG_RETENTION_S,
    NODE_RETENTION_S,
    Store,
)

NOW = 1_800_000_000
KEY = "ab" * 32


@pytest.fixture
def db(tmp_path):
    return tmp_path / "openbot.db"


@pytest.fixture
def store():
    s = Store(":memory:")
    yield s
    s.close()


def reopen(store, path):
    store.close()
    return Store(path)


# ---------------------------------------------------------------- restart ---

def test_everything_survives_a_clean_restart(db):
    s = Store(db)
    s.upsert_node(KEY, name="Hill", type="repeater", lat=45.5, lon=12.3, heard=NOW,
                  snr=-4.5, hops=2, path="a1b2", advert=True)
    s.record_msg(channel="#bot", sender="bob", text="!ping", region="#east", hops_n=2,
                 path="a1b2", ts=NOW)
    s.record_chain(["A1", "B2"], ts=NOW)
    assert s.claim("ping", "#bot", 30, now=NOW)
    hit = s.take_hit("bob", 5, 600, now=NOW)
    s.add_strike("eve", 600, now=NOW)
    s.auto_ban("mallory", NOW + 3600, "flood", now=NOW)
    s.record_usage(ts=NOW, cmd_id="ping", outcome="answered", reason=None, channel="#bot",
                   region="#east", sender="bob")
    s.count_traffic("#bot", "#east", ts=NOW)
    s.take_nudge("bot", "bob", 1, 10, 3600, now=NOW)
    s.record_tx(kind="reply", channel="#bot", nbytes=40, airtime_ms=250.0, outcome="sent", ts=NOW)
    s.count_region("#east", ts=NOW)
    s.chan_found_add("#found", "onair", "", NOW)
    s.chan_name_put("#named", "chat", "bob", NOW)
    s.chan_hidden_set("#hidden", True)
    s.chan_sample_add(0x42, b"\x01\x02", NOW, per_hash=8, total=100)
    s.kv_set("openbot_status_at", "123.5")

    s = reopen(s, db)
    try:
        node = s.nodes_with_key(KEY)[0]
        assert (node["name"], node["type"], node["lat"], node["lon"], node["last_snr"],
                node["last_hops"], node["last_path"], node["adverts"]) == \
            ("Hill", "repeater", 45.5, 12.3, -4.5, 2, "a1b2", 1)
        assert s.last_msg("BOB")["text"] == "!ping"
        assert sorted(s.top_relays(NOW - 1)) == [("a1", 1), ("b2", 1)]   # tied counts: any order
        assert not s.claim("ping", "#bot", 30, now=NOW + 10)    # cooldown kept
        assert s.take_hit("bob", 1, 600, now=NOW + 1) is None   # hit kept
        assert hit is not None
        assert s.add_strike("eve", 600, now=NOW + 1) == 2
        assert s.auto_ban_until("mallory", now=NOW + 1) == NOW + 3600
        assert len(s.usage_rows(NOW, NOW + 1)) == 1
        assert s.traffic_rows(NOW, NOW + 1)[0]["count"] == 1
        assert s.take_nudge("bot", "bob", 1, 10, 3600, now=NOW + 1) is None
        assert s.tx_rows(NOW, NOW + 1)[0]["airtime_ms"] == 250.0
        assert s.region_counts(NOW)["#east"]["packets"] == 1
        assert [r["name"] for r in s.chan_found_rows()] == ["#found"]
        assert [r["name"] for r in s.chan_name_rows()] == ["#named"]
        assert s.chan_hidden_rows() == ["#hidden"]
        assert s.chan_samples(0x42)[0][1] == b"\x01\x02"
        assert s.kv_get("openbot_status_at") == "123.5"
    finally:
        s.close()


def test_writes_are_durable_without_a_clean_close(db):
    """Autocommit: a second connection (a restarted bot after a crash) sees
    every write at once, though the first never closed."""
    a = Store(db)
    b = None
    try:
        a.kv_set("k", "v")
        a.record_tx(kind="reply", channel="#bot", nbytes=10, airtime_ms=None, outcome="sent",
                    ts=NOW)
        b = Store(db)
        assert b.kv_get("k") == "v"
        assert len(b.tx_rows(NOW, NOW + 1)) == 1
    finally:
        a.close()
        if b:
            b.close()


def test_an_empty_file_becomes_a_fresh_database(db):
    db.write_bytes(b"")
    s = Store(db)
    try:
        s.kv_set("a", "1")
        assert s.kv_get("a") == "1"
    finally:
        s.close()


def test_opening_twice_is_harmless(db):
    s = Store(db)
    s.kv_set("a", "1")
    s = reopen(s, db)
    s = reopen(s, db)
    try:
        assert s.kv_get("a") == "1"
    finally:
        s.close()


# ----------------------------------------------------------- corrupt files ---

def test_a_file_that_is_not_a_database_is_refused_and_left_alone(db):
    junk = b"definitely not sqlite " * 64
    db.write_bytes(junk)
    with pytest.raises(sqlite3.DatabaseError):
        Store(db)
    assert db.read_bytes() == junk                       # never overwritten


def test_a_truncated_database_is_refused_not_silently_replaced(db):
    s = Store(db)
    for i in range(1500):
        s.record_msg(channel="#bot", sender="a", text="x" * 100, ts=NOW + i)
    s.close()
    whole = db.read_bytes()
    db.write_bytes(whole[: len(whole) // 2])
    with pytest.raises(sqlite3.DatabaseError):
        Store(db)
    assert len(db.read_bytes()) == len(whole) // 2


# --------------------------------------------------------- old databases ---

V1_0_SCHEMA = """
CREATE TABLE nodes (pubkey TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '',
    type TEXT NOT NULL DEFAULT 'unknown', lat REAL, lon REAL,
    first_heard INTEGER NOT NULL, last_heard INTEGER NOT NULL, last_snr REAL,
    last_hops INTEGER, last_path TEXT, adverts INTEGER NOT NULL DEFAULT 0);
CREATE TABLE msgs (id INTEGER PRIMARY KEY, ts INTEGER NOT NULL, channel TEXT NOT NULL,
    sender TEXT NOT NULL, text TEXT NOT NULL, region TEXT, hops_n INTEGER, path TEXT);
CREATE TABLE edges (a TEXT NOT NULL, b TEXT NOT NULL, count INTEGER NOT NULL DEFAULT 0,
    last INTEGER NOT NULL, PRIMARY KEY (a, b));
CREATE TABLE fires (cmd_id TEXT NOT NULL, scope TEXT NOT NULL, last_fired REAL NOT NULL,
    PRIMARY KEY (cmd_id, scope));
CREATE TABLE usage (id INTEGER PRIMARY KEY, ts REAL NOT NULL, cmd_id TEXT NOT NULL,
    outcome TEXT NOT NULL, reason TEXT, channel TEXT NOT NULL, region TEXT,
    sender TEXT NOT NULL);
"""


def test_a_1_0_database_keeps_its_rows_and_gains_the_new_tables(db):
    old = sqlite3.connect(db)
    old.executescript(V1_0_SCHEMA)
    old.execute("INSERT INTO nodes (pubkey, name, type, first_heard, last_heard, adverts) "
                "VALUES (?, 'Old', 'companion', ?, ?, 3)", (KEY, NOW - 100, NOW - 50))
    old.execute("INSERT INTO msgs (ts, channel, sender, text) VALUES (?, '#bot', 'bob', 'hi')",
                (NOW,))
    old.execute("INSERT INTO usage (ts, cmd_id, outcome, channel, sender) "
                "VALUES (?, 'ping', 'answered', '#bot', 'bob')", (NOW,))
    old.commit()
    old.close()

    s = Store(db)
    try:
        node = s.nodes_with_key(KEY)[0]
        assert (node["name"], node["adverts"], node["first_heard"]) == ("Old", 3, NOW - 100)
        assert s.last_msg("bob")["text"] == "hi"
        assert len(s.usage_rows(NOW, NOW + 1)) == 1
        # New tables work straight away.
        s.record_tx(kind="reply", channel="#bot", nbytes=1, airtime_ms=1.0, outcome="sent",
                    ts=NOW)
        assert s.add_strike("x", 60, now=NOW) == 1
        s.upsert_node(KEY, heard=NOW, advert=True)
        assert s.nodes_with_key(KEY)[0]["adverts"] == 4
    finally:
        s.close()


def test_the_retired_peers_table_is_dropped(db):
    old = sqlite3.connect(db)
    old.execute("CREATE TABLE openbot_peers (pubkey TEXT PRIMARY KEY, hello TEXT)")
    old.commit()
    old.close()
    Store(db).close()
    names = {r[0] for r in sqlite3.connect(db).execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "openbot_peers" not in names and "openbot_bots" in names


# ------------------------------------------------------------ roster -------

def test_upsert_never_erases_what_is_known(store):
    store.upsert_node(KEY.upper(), name="Hill", type="repeater", lat=1.5, lon=2.5, heard=NOW,
                      snr=3.0, hops=1, path="aa", advert=True)
    store.upsert_node(KEY, heard=NOW - 500)              # older, empty
    n = store.nodes_with_key(KEY)[0]
    assert n["pubkey"] == KEY
    assert (n["name"], n["type"], n["lat"], n["lon"], n["last_snr"], n["last_hops"],
            n["last_path"]) == ("Hill", "repeater", 1.5, 2.5, 3.0, 1, "aa")
    assert n["last_heard"] == NOW and n["first_heard"] == NOW
    assert n["adverts"] == 1


def test_zero_zero_is_no_position(store):
    store.upsert_node(KEY, name="A", lat=10.0, lon=20.0, heard=NOW)
    store.upsert_node(KEY, lat=0.0, lon=0.0, heard=NOW + 1)
    assert store.position_of("A") == (10.0, 20.0)


def test_empty_pubkey_is_ignored(store):
    store.upsert_node("", name="ghost", heard=NOW)
    store.upsert_node(None, name="ghost", heard=NOW)
    assert store.counts()["nodes"] == 0


def test_position_needs_a_unique_name(store):
    store.upsert_node("aa" * 32, name="Twin", lat=1.0, lon=1.0, heard=NOW)
    assert store.position_of("twin") == (1.0, 1.0)
    store.upsert_node("bb" * 32, name="Twin", lat=2.0, lon=2.0, heard=NOW)
    assert store.position_of("Twin") is None
    assert store.position_of("") is None


def test_find_name_treats_like_wildcards_literally(store):
    store.upsert_node("aa" * 32, name="100% Hill", heard=NOW)
    store.upsert_node("bb" * 32, name="100x Hill", heard=NOW + 1)
    assert store.find_name("100%")["name"] == "100% Hill"
    assert store.find_name("_00") is None
    assert store.find_name("   ") is None


def test_whois_and_candidates_by_prefix(store):
    store.upsert_node("a1" + "0" * 62, name="Old", heard=NOW)
    store.upsert_node("a1" + "f" * 62, name="New", heard=NOW + 5)
    assert store.whois("A1") == ["New", "Old"]
    assert [c["name"] for c in store.candidates("a1")] == ["New", "Old"]
    assert store.node_name("A1" + "F" * 62) == "New"
    assert store.node_name("ff") is None


# ---------------------------------------------------------- rate limits ----

def test_claim_respects_the_cooldown_and_release(store):
    assert store.claim("wx", "#bot", 60, now=NOW)
    assert not store.claim("wx", "#bot", 60, now=NOW + 59)
    assert store.claim("wx", "dm", 60, now=NOW + 1)         # other scope
    assert store.claim("wx", "#bot", 60, now=NOW + 60)
    store.release("wx", "#bot")
    assert store.claim("wx", "#bot", 60, now=NOW + 61)
    assert store.clear_fires() == 2


def run_together(n, fn):
    """Run ``fn`` on ``n`` threads released at the same moment; return results."""
    gate = threading.Barrier(n)
    out = [None] * n
    errors = []

    def work(i):
        gate.wait()
        try:
            out[i] = fn()
        except BaseException as exc:                    # surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    return out


def test_claim_is_atomic_across_threads(db):
    s = Store(db)
    try:
        wins = run_together(16, lambda: s.claim("ping", "#bot", 30, now=NOW))
        assert wins.count(True) == 1
    finally:
        s.close()


def test_take_hit_caps_exactly_across_threads(db):
    s = Store(db)
    try:
        got = run_together(20, lambda: s.take_hit("bob", 5, 600, now=NOW))
        assert len([g for g in got if g is not None]) == 5
        assert len(set(g for g in got if g is not None)) == 5
    finally:
        s.close()


def test_take_nudge_caps_exactly_across_threads(db):
    s = Store(db)
    try:
        got = run_together(12, lambda: s.take_nudge("bot", "bob", 3, 100, 3600, now=NOW))
        assert len([g for g in got if g is not None]) == 3
    finally:
        s.close()


def test_hits_window_and_give_back(store):
    a = store.take_hit("bob", 2, 600, now=NOW)
    b = store.take_hit("bob", 2, 600, now=NOW + 1)
    assert a and b and store.take_hit("bob", 2, 600, now=NOW + 2) is None
    store.drop_hit(b)
    assert store.take_hit("bob", 2, 600, now=NOW + 3) is not None
    assert store.take_hit("bob", 2, 600, now=NOW + 601) is not None    # a expired


def test_nudge_caps_per_sender_and_channel(store):
    assert store.take_nudge("bot", "a", 1, 2, 3600, now=NOW)
    assert store.take_nudge("bot", "a", 1, 2, 3600, now=NOW + 1) is None
    rid = store.take_nudge("bot", "b", 1, 2, 3600, now=NOW + 2)
    assert rid and store.take_nudge("bot", "c", 1, 2, 3600, now=NOW + 3) is None
    store.drop_nudge(rid)
    assert store.take_nudge("bot", "c", 1, 2, 3600, now=NOW + 4)
    assert store.take_nudge("other", "a", 1, 2, 3600, now=NOW + 5)


def test_auto_ban_lifecycle(store):
    assert store.add_strike("eve", 600, now=NOW) == 1
    assert store.add_strike("eve", 600, now=NOW + 700) == 1          # first expired
    store.auto_ban("eve", NOW + 3600, "flood", now=NOW + 700)
    assert store.add_strike("eve", 600, now=NOW + 701) == 1          # strikes reset
    assert store.auto_ban_until("eve", now=NOW + 701) == NOW + 3600
    assert store.auto_ban_until("eve", now=NOW + 3600) is None       # expired
    assert [b["sender"] for b in store.auto_bans(now=NOW + 701)] == ["eve"]
    store.auto_ban("eve", NOW + 7200, "again", now=NOW + 800)        # re-ban extends
    assert store.auto_bans(now=NOW + 801)[0]["reason"] == "again"
    assert store.lift_auto_ban("eve") and not store.lift_auto_ban("eve")
    assert store.auto_ban_until("eve", now=NOW + 801) is None


# -------------------------------------------------------- airtime budget ---

def test_tx_rows_window_is_half_open_and_ordered(store):
    for ts, out in [(NOW + 2, "sent"), (NOW, "dropped"), (NOW + 1, "failed"),
                    (NOW + 3, "sent")]:
        store.record_tx(kind="reply", channel="#bot", nbytes=10, airtime_ms=None, outcome=out,
                        ts=ts)
    rows = store.tx_rows(NOW, NOW + 3)
    assert [r["ts"] for r in rows] == [NOW, NOW + 1, NOW + 2]
    assert [r["outcome"] for r in rows] == ["dropped", "failed", "sent"]


def test_hub_reads_the_last_hours_airtime_back_after_a_restart(tmp_path):
    """The airtime budget is kept across restarts: a new Hub on the same data
    dir counts what was sent in the last hour (unknown airtime as 1 s), and
    nothing dropped, refused or older."""
    import time

    now = time.time()
    s = Store(tmp_path / "openbot.db")
    rows = [(now - 1800, 2000.0, "sent"), (now - 600, None, "sent"),
            (now - 7200, 9000.0, "sent"), (now - 300, None, "dropped"),
            (now - 300, 500.0, "failed")]
    for ts, ms, out in rows:
        s.record_tx(kind="reply", channel="#bot", nbytes=40, airtime_ms=ms, outcome=out, ts=ts)
    s.close()

    hub = Hub(tmp_path / "config.json", tmp_path)
    try:
        assert hub.etiquette.used(now) == pytest.approx(3.0)
    finally:
        hub.store.close()


def test_hub_starts_with_an_empty_budget_on_a_fresh_data_dir(tmp_path):
    hub = Hub(tmp_path / "config.json", tmp_path)
    try:
        assert hub.etiquette.used(NOW) == 0
    finally:
        hub.store.close()


# --------------------------------------------------------------- regions ---

def test_region_counts_add_up_and_keep_the_latest(store):
    store.count_region("#east", ts=NOW)
    store.add_region_counts([(NOW // 86400, "#east", 4, NOW - 10),
                             (NOW // 86400 - 2, "#east", 3, NOW - 2 * 86400)])
    c = store.region_counts(NOW)
    assert c["#east"] == {"packets": 5, "last": NOW}
    assert store.region_counts(NOW - 2 * 86400)["#east"]["packets"] == 8


def test_a_failed_batch_leaves_no_open_transaction(store):
    with pytest.raises(sqlite3.Error):
        store.add_region_counts([(1, "#a", 1, 1.0), (1, "#b")])  # second row is short
    assert store.region_counts(0) == {}
    store.kv_set("after", "1")                                 # autocommit still on
    assert not store._db.in_transaction


# --------------------------------------------------------------- discovery -

def test_chan_samples_keep_the_newest_per_hash_and_in_all(store):
    for i in range(5):
        store.chan_sample_add(1, bytes([i]), NOW + i, per_hash=3, total=4)
    assert [p for _, p, _ in store.chan_samples(1)] == [b"\x02", b"\x03", b"\x04"]
    store.chan_sample_add(2, b"\x09", NOW, per_hash=3, total=4)
    store.chan_sample_add(2, b"\x0a", NOW, per_hash=3, total=4)
    assert store.chan_sample_count() == 4
    assert [p for _, p, _ in store.chan_samples(1)] == [b"\x03", b"\x04"]


def test_chan_found_set_updates_only_known_columns(store):
    store.chan_found_add("#a", "onair", "", NOW)
    store.chan_found_add("#a", "chat", "bob", NOW + 5)                # first one stays
    assert store.chan_found_set("#a", hidden=1, notified=1, source="evil")
    assert not store.chan_found_set("#a", source="evil")
    assert not store.chan_found_set("#missing", hidden=1)
    (row,) = store.chan_found_rows()
    assert (row["source"], row["hidden"], row["notified"]) == ("onair", 1, 1)


def test_bot_seen_ignores_an_older_status_and_caps_the_list(store):
    def st(key, ts, version="2.0.0"):
        return {"pubkey": key, "version": version, "ts": ts, "uptime_s": 1, "active": True,
                "airtime_s": 1.0, "budget_s": 36, "replies": 0, "dropped": 0}

    store.bot_seen(st("aa", NOW, "2.0.0"), "A", 1, NOW, cap=2)
    store.bot_seen(st("aa", NOW - 10, "1.0.0"), "A", 1, NOW + 1, cap=2)
    assert store.bot_rows()[0]["version"] == "2.0.0"
    assert store.bot_rows()[0]["active"] is True
    store.bot_seen(st("bb", NOW), "B", 1, NOW + 2, cap=2)
    store.bot_seen(st("cc", NOW), "C", 1, NOW + 3, cap=2)
    assert [b["pubkey"] for b in store.bot_rows()] == ["cc", "bb"]


# --------------------------------------------------------------- retention -

def test_prune_drops_only_what_is_past_retention(store):
    store.record_msg(channel="#bot", sender="old", text="x", ts=NOW - MSG_RETENTION_S - 1)
    store.record_msg(channel="#bot", sender="new", text="x", ts=NOW - MSG_RETENTION_S + 1)
    store.upsert_node("aa" * 32, name="Gone", heard=NOW - NODE_RETENTION_S - 1)
    store.upsert_node("bb" * 32, name="Here", heard=NOW - 1)
    store.take_hit("bob", 10, 1e9, now=NOW - LIMIT_RETENTION_S - 1)
    store.take_hit("bob", 10, 1e9, now=NOW - 1)
    store.auto_ban("eve", NOW - 1, "x", now=NOW - 100)
    store.auto_ban("mal", NOW + 100, "x", now=NOW - 100)
    store.prune(NOW)
    assert store.last_msg("old") is None and store.last_msg("new") is not None
    assert [n["name"] for n in store.recent_nodes()] == ["Here"]
    assert store._q("SELECT count(*) FROM hits")[0][0] == 1
    assert [b["sender"] for b in store._q("SELECT sender FROM auto_bans")] == ["mal"]
