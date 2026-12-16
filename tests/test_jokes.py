"""!joke: the operator's joke list, the shipped list, and the page's actions."""

import json
import os

import pytest

from openhop_openbot.config import defaults, load
from openhop_openbot.engine.builtins import BUILTINS
from openhop_openbot.engine.jokes import JOKE_MAX, SHIPPED, JokeBook, problem
from openhop_openbot.engine.templates import render
from openhop_openbot.hub import Hub


@pytest.fixture
def shipped(tmp_path):
    p = tmp_path / "shipped.json"
    p.write_text(json.dumps({"jokes": ["One.", "Two.", "Three."]}))
    return p


@pytest.fixture
def book(tmp_path, shipped):
    return JokeBook(tmp_path / "data", shipped)


def stored(book):
    return json.loads(book.path.read_text())["jokes"]


def test_first_use_copies_the_shipped_list(book):
    assert not book.path.exists()
    assert book.count() == 3
    assert stored(book) == ["One.", "Two.", "Three."]


def test_no_joke_repeats_until_all_are_told(book):
    told = [book.random() for _ in range(3)]
    assert sorted(told) == ["One.", "Three.", "Two."]
    assert book.random() in {"One.", "Two.", "Three."}      # a new deck


def test_add_delete_and_duplicates(book):
    assert book.add("  Four,\n  please. ") == "Four, please."
    assert stored(book)[-1] == "Four, please."
    with pytest.raises(ValueError, match="already"):
        book.add("four, PLEASE.")
    assert book.delete("TWO.") is True
    assert book.delete("Two.") is False
    assert stored(book) == ["One.", "Three.", "Four, please."]


@pytest.mark.parametrize("bad", ["", "   ", "!ping", "hi @[Bob]", "x" * (JOKE_MAX + 1)])
def test_add_rejects(book, bad):
    with pytest.raises(ValueError):
        book.add(bad)
    assert book.count() == 3


def test_a_hand_edit_is_picked_up_and_bad_entries_skipped(book):
    book.count()
    book.path.write_text(json.dumps(["Hand.", 7, "!cmd", "hand.", "Edited."]))
    import os
    os.utime(book.path, (1, 1))         # a different mtime than the bot wrote
    assert book.page()["jokes"] == ["Hand.", "Edited."]


def test_an_unreadable_file_is_left_alone(book):
    book.path.parent.mkdir(parents=True)
    book.path.write_text("{oops")
    assert book.random() is None
    assert book.path.read_text() == "{oops"


def test_page_search_sort_and_paging(book):
    book.add("Banana bread.")
    p = book.page(q="O", limit=2)
    assert p["jokes"] == ["One.", "Two."] and p["matches"] == 2 and p["total"] == 4
    assert book.page(sort="text")["jokes"] == ["Banana bread.", "One.", "Three.", "Two."]
    assert book.page(sort="text", desc=True)["jokes"][0] == "Two."
    assert book.page(offset=3)["jokes"] == ["Banana bread."]


def test_restore_puts_back_deleted_shipped_jokes_and_keeps_added_ones(book):
    book.delete("One.")
    book.add("Mine.")
    assert book.restore() == 1
    assert sorted(stored(book)) == ["Mine.", "One.", "Three.", "Two."]
    assert book.restore() == 0


def test_the_builtin(book):
    assert render("{joke}", {"jokes": book}, BUILTINS) in {"One.", "Two.", "Three."}
    assert render("{joke}", {}, BUILTINS) == "no jokes yet"
    empty = JokeBook(book.path.parent / "e", book.path.parent / "missing.json")
    assert render("{joke}", {"jokes": empty}, BUILTINS) == "no jokes yet"


# ------------------------------------------------------------ shipped list

def test_the_shipped_list():
    raw = json.loads(SHIPPED.read_text())["jokes"]
    assert len(raw) >= 1000
    assert all(problem(j) is None and j == " ".join(j.split()) for j in raw)
    assert all(j.isascii() and not set(j) & set("@#![]{}\\") for j in raw)
    assert len({" ".join(j.lower().split()) for j in raw}) == len(raw)


def test_joke_ships_off_and_legacy_configs_keep_it_off(tmp_path):
    cmd = next(c for c in defaults()["commands"] if c["id"] == "joke")
    assert cmd["enabled"] is False and cmd["reply"] == "{joke}" and cmd["trigger"] == "!joke"
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"limits": {"tx_gap_s": 3}}))           # no command list
    assert next(c for c in load(p)[0]["commands"] if c["id"] == "joke")["enabled"] is False


# ------------------------------------------------------------ the page

@pytest.fixture
def hub(tmp_path, shipped):
    (tmp_path / "config.json").write_text("{}")
    h = Hub(tmp_path / "config.json", tmp_path)
    h.jokes.shipped = shipped
    return h


async def test_page_actions(hub, tmp_path):
    out = await hub.execute("jokes", {"q": "", "offset": 0, "limit": 50})
    assert out["total"] == 3 and (tmp_path / "jokes.json").exists()
    assert (await hub.execute("joke_add", {"text": "Four."}))["total"] == 4
    assert (await hub.execute("joke_delete", {"text": "One."}))["total"] == 3
    with pytest.raises(ValueError, match="not in the list"):
        await hub.execute("joke_delete", {"text": "One."})
    with pytest.raises(ValueError):
        await hub.execute("joke_add", {"text": "!nope"})
    assert (await hub.execute("jokes_restore", {}))["restored"] == 1
    assert (await hub.execute("joke_test", {}))["reply"]
    out = await hub.execute("jokes", {"sort": "bogus", "desc": "yes", "limit": 9999})
    assert out["limit"] == 100 and out["jokes"][0] == "Two."      # file order, not reversed
    assert hub.client.sent == [] if hasattr(hub.client, "sent") else True


async def test_the_command_answers_with_a_joke(hub):
    hub.cfg["commands"] = [{"id": "joke", "enabled": True, "trigger": "!joke",
                            "reply": "{joke}"}]
    res = hub.engine.handle(__import__("openhop_openbot.engine.bot", fromlist=["Request"])
                            .Request(sender="al", text="!joke", channel="#bot", region="*"),
                            dry_run=True)
    assert res.matched and res.reply in {"One.", "Two.", "Three."}


# ------------------------------------------------------------ upgrades

def upgrade(book, shipped, jokes):
    """A new version ships ``jokes``, and the bot restarts."""
    shipped.write_text(json.dumps({"jokes": jokes}))
    return JokeBook(book.path.parent, shipped)


def test_an_upgrade_adds_only_new_shipped_jokes(book, shipped):
    book.delete("One.")
    book.add("Mine.")
    new = upgrade(book, shipped, ["One.", "Two.", "Three.", "Four."])
    assert new.page()["jokes"] == ["Two.", "Three.", "Mine.", "Four."]
    # and once only: deleting the new one survives the next restart too
    new.delete("Four.")
    assert upgrade(new, shipped, ["One.", "Two.", "Three.", "Four."]).count() == 3


def test_an_upgrade_never_restores_a_hand_edited_joke(book, shipped):
    book.count()
    data = json.loads(book.path.read_text())
    data["jokes"] = ["One.", "Two, edited.", "Three."]
    book.path.write_text(json.dumps(data))
    new = upgrade(book, shipped, ["One.", "Two.", "Three."])
    assert new.page()["jokes"] == ["One.", "Two, edited.", "Three."]


def test_an_upgrade_leaves_a_hand_written_list_alone(book, shipped):
    book.path.parent.mkdir(parents=True)
    book.path.write_text(json.dumps(["Only mine."]))
    new = upgrade(book, shipped, ["One.", "Two.", "Three.", "Four."])
    assert new.page()["jokes"] == ["Only mine."]
    assert json.loads(book.path.read_text()) == ["Only mine."]     # not rewritten


def test_a_restart_on_the_same_version_writes_nothing(book, shipped):
    book.count()
    before = book.path.stat().st_mtime_ns
    assert JokeBook(book.path.parent, shipped).count() == 3
    assert book.path.stat().st_mtime_ns == before


# ------------------------------------------------------------ never lose the list

def test_the_page_cannot_change_an_unreadable_file(book):
    book.path.parent.mkdir(parents=True)
    book.path.write_text('{"jokes": ["Mine.", "Also mine.",]}')      # a stray comma
    before = book.path.read_bytes()
    assert book.page()["error"] and book.page()["total"] == 0
    for act in (lambda: book.add("New."), lambda: book.delete("Mine."), book.restore):
        with pytest.raises(ValueError, match="can't be read"):
            act()
    assert book.random() is None
    assert book.path.read_bytes() == before
    # fixed by hand: back to normal, and still not merged into
    book.path.write_text('{"jokes": ["Mine.", "Also mine."]}')
    assert book.page()["jokes"] == ["Mine.", "Also mine."] and book.page()["error"] is None


def test_a_rewrite_keeps_entries_that_are_not_used(book):
    book.count()
    data = json.loads(book.path.read_text())
    long = "x" * (JOKE_MAX + 50)
    data["jokes"] += [long, "!cmd joke", 7]
    book.path.write_text(json.dumps(data))
    assert book.page()["unused"] == 3 and book.count() == 3
    book.add("Four.")
    assert stored(book)[-4:] == ["Four.", long, "!cmd joke", 7]
    assert book.count() == 4


def test_a_stat_error_never_recreates_the_file(book, monkeypatch):
    book.count()
    before = book.path.read_bytes()
    from pathlib import Path

    def denied(self, *a, **k):
        raise PermissionError("denied")
    monkeypatch.setattr(Path, "stat", denied)
    assert book.random() is None
    with pytest.raises(ValueError, match="can't be read"):
        book.add("New.")
    monkeypatch.undo()
    assert book.path.read_bytes() == before


def test_an_edit_that_keeps_the_old_mtime_is_noticed(book):
    book.count()
    st = book.path.stat()
    book.path.write_text(json.dumps({"jokes": ["Changed, longer text."], "offered": []}))
    os.utime(book.path, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert book.page()["jokes"][0] == "Changed, longer text."
