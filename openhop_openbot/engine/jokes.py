"""`!joke`: a random joke from a JSON file the operator can edit.

The jokes live in ``<data>/jokes.json``, ``{"jokes": [...], "offered": [...]}``,
next to config.json, which updates never touch. On first use the file is
created from the list shipped with the plugin (``openhop_openbot/data/
jokes.json``). The web page lists, adds and deletes jokes through mailbox
actions (hub.py); the file is written atomically.

**Upgrades keep the operator's list.** ``offered`` records (by a short hash)
every shipped joke this list has been given. When a newer version ships more
jokes, only those never offered are added; a joke the operator deleted or
edited is never put back. A file without ``offered`` (written by hand) counts
every shipped joke as offered, so nothing is added to it. "Restore" (the page)
is the one way to put deleted shipped jokes back.

**The shipped list is append-only.** A joke is known by a hash of its text, so
rewording a shipped joke would offer it again to every list that deleted it.
Fix a shipped joke only by removing it and adding a new one.

**An unreadable file is never overwritten.** Until it is fixed or removed,
``!joke`` tells nothing and the page can't change the list. Entries that
aren't usable jokes (too long, starting with ``!``, not text) are kept in the
file as they were on every rewrite, just not told.

Jokes are dealt from a shuffled deck, so none repeats until all have been
told. Every joke is one line of at most ``JOKE_MAX`` bytes and can't start a
command (``!``) or mention someone (``@[``).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import random
import threading
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

JOKE_MAX = 200          # bytes: four short packets at most
JOKES_MAX = 5000
FILE_NAME = "jokes.json"
SHIPPED = Path(__file__).resolve().parent.parent / "data" / "jokes.json"
SORTS = ("listed", "text")


def clean(text: Any) -> str:
    """One line, single spaces, no control characters."""
    t = "".join(" " if unicodedata.category(c).startswith("C") else c for c in str(text or ""))
    return " ".join(t.split())


def problem(text: str) -> Optional[str]:
    """Why ``text`` (already cleaned) can't be a joke, or None."""
    if not text:
        return "the joke is empty"
    n = len(text.encode("utf-8"))
    if n > JOKE_MAX:
        return "at most %d bytes (this is %d)" % (JOKE_MAX, n)
    if text.startswith("!"):
        return "a joke can't start with ! (it would look like a command)"
    if "@[" in text:
        return "a joke can't mention anyone (@[...])"
    return None


def _key(text: str) -> str:
    return " ".join(text.lower().split())


def _tag(text: str) -> str:
    return hashlib.sha1(_key(text).encode("utf-8")).hexdigest()[:10]


class Unreadable(Exception):
    """jokes.json exists but isn't a list of jokes: left alone until fixed."""


def _parse(path: Path) -> Tuple[List[str], List[Any], Optional[set]]:
    """(jokes, other entries, offered) from ``path``: a list, or {"jokes": [...],
    "offered": [...]}. Other entries are what isn't a usable joke (too long, a
    command, not text): they aren't told, but a rewrite keeps them as they
    were. ``offered`` is None when the file has no record. Duplicates (case and
    spacing aside) count once. Raises FileNotFoundError, or Unreadable."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise
    except (OSError, ValueError) as exc:
        raise Unreadable(str(exc)[:120]) from None
    items = data.get("jokes") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise Unreadable('no "jokes" list')
    got = data.get("offered") if isinstance(data, dict) else None
    offered = {x for x in got if isinstance(x, str)} if isinstance(got, list) else None
    jokes: List[str] = []
    other: List[Any] = []
    seen: set = set()
    for x in items:
        t = clean(x) if isinstance(x, str) else ""
        if not isinstance(x, str) or problem(t) is not None:
            other.append(x)
        elif _key(t) not in seen:
            seen.add(_key(t))
            jokes.append(t)
    return jokes, other, offered


def _shipped(path: Path) -> List[str]:
    try:
        return _parse(path)[0]
    except (FileNotFoundError, Unreadable):
        logger.error("the shipped joke list %s is missing or unreadable", path)
        return []


class JokeBook:
    def __init__(self, data_dir: Path, shipped: Path = SHIPPED):
        self.path = Path(data_dir) / FILE_NAME
        self.shipped = shipped
        self._lock = threading.Lock()
        self._jokes: Optional[List[str]] = None
        self._other: List[Any] = []     # entries kept in the file but not told
        self._offered: set = set()
        self._sig: Any = None           # (mtime_ns, size) of the file as last read
        self._broken: Optional[str] = None
        self._deck: List[str] = []
        self._merged = False            # shipped jokes new since the last run: added once

    # ------------------------------------------------------------- file --

    def _stat(self) -> Any:
        """(mtime_ns, size); None when there is no file. Other errors are raised."""
        try:
            st = self.path.stat()
        except FileNotFoundError:
            return None
        return (st.st_mtime_ns, st.st_size)

    def _load(self) -> List[str]:
        """The jokes, read again when the file changed on disk (an edit by hand).
        Only a file that doesn't exist is created (from the shipped list); one
        that can't be read is left alone, and nothing is told or changed."""
        try:
            sig = self._stat()
        except OSError as exc:
            self._fail(str(exc)[:120])
            return []
        if self._jokes is not None and sig == self._sig and sig is not None:
            return self._jokes
        if sig is None:
            shipped = _shipped(self.shipped)
            self._offered, self._other, self._broken = {_tag(j) for j in shipped}, [], None
            self._write(shipped)
            self._merged = True
            return shipped
        try:
            jokes, other, offered = _parse(self.path)
        except FileNotFoundError:           # gone between stat and read: next call creates it
            self._jokes, self._sig = None, None
            return []
        except Unreadable as exc:
            self._fail(str(exc))
            self._sig = sig
            return []
        self._jokes, self._other, self._sig, self._broken = jokes, other, sig, None
        self._deck = []
        if other:
            logger.warning("%s: %d entries are not used (too long, start with !, or not "
                           "text); they are kept in the file", self.path, len(other))
        shipped = _shipped(self.shipped)
        if offered is None:
            # written by hand: no shipped jokes are poured into it. Kept in memory
            # only; the record is saved with the next change made on the page.
            self._offered = {_tag(j) for j in shipped}
            self._merged = True
            return jokes
        self._offered = offered
        if not self._merged:
            self._merged = True
            have = {_key(j) for j in jokes}
            new = [j for j in shipped if _tag(j) not in offered and _key(j) not in have]
            if any(_tag(j) not in offered for j in shipped):
                self._offered = offered | {_tag(j) for j in shipped}
                self._write(jokes + new)
                if new:
                    logger.info("!joke: %d new built-in jokes added", len(new))
        return self._jokes or []

    def _fail(self, why: str) -> None:
        if self._broken != why:
            logger.error("%s can't be read (%s): !joke tells nothing and the page changes "
                         "nothing until it is fixed or removed", self.path, why)
        self._broken, self._jokes, self._deck = why, [], []

    def _writable(self) -> List[str]:
        jokes = self._load()
        if self._broken is not None:
            raise ValueError("jokes.json can't be read (%s); fix it or remove it first"
                             % self._broken)
        return jokes

    def _write(self, jokes: List[str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"jokes": jokes + self._other,
                                   "offered": sorted(self._offered)},
                                  ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)
        self._jokes, self._deck = jokes, []
        try:
            self._sig = self._stat()
        except OSError:
            self._sig = None

    # -------------------------------------------------------------- use --

    def random(self) -> Optional[str]:
        """The next joke from a shuffled deck: none repeats until all are told."""
        with self._lock:
            jokes = self._load()
            if not jokes:
                return None
            if not self._deck:
                self._deck = list(jokes)
                random.shuffle(self._deck)
            return self._deck.pop()

    def count(self) -> int:
        with self._lock:
            return len(self._load())

    def page(self, q: str = "", offset: int = 0, limit: int = 50, sort: str = "listed",
             desc: bool = False) -> Dict[str, Any]:
        """Jokes containing ``q`` (any case), ``limit`` from ``offset``. ``listed``
        is the file's order (newest added last); ``text`` is alphabetical."""
        limit = max(1, min(int(limit), 100))
        offset = max(0, int(offset))
        with self._lock:
            jokes = self._load()
            total = len(jokes)
            error, other = self._broken, len(self._other)
        needle = _key(str(q or ""))
        hits = [j for j in jokes if needle in _key(j)] if needle else list(jokes)
        if sort == "text":
            hits.sort(key=_key)
        if desc:
            hits.reverse()
        return {"jokes": hits[offset:offset + limit], "matches": len(hits), "total": total,
                "offset": offset, "limit": limit, "error": error, "unused": other}

    def add(self, text: Any) -> str:
        t = clean(text)
        why = problem(t)
        if why:
            raise ValueError(why)
        with self._lock:
            jokes = self._writable()
            if any(_key(j) == _key(t) for j in jokes):
                raise ValueError("that joke is already in the list")
            if len(jokes) >= JOKES_MAX:
                raise ValueError("at most %d jokes" % JOKES_MAX)
            self._write(jokes + [t])
        return t

    def delete(self, text: Any) -> bool:
        """Remove the joke whose text is ``text`` (spacing and case aside)."""
        k = _key(clean(text))
        with self._lock:
            jokes = self._writable()
            keep = [j for j in jokes if _key(j) != k]
            if len(keep) == len(jokes):
                return False
            self._write(keep)
        return True

    def restore(self) -> int:
        """Put the shipped jokes back that aren't in the list; returns how many.
        The operator's own jokes stay."""
        shipped = _shipped(self.shipped)
        with self._lock:
            jokes = self._writable()
            have = {_key(j) for j in jokes}
            new = [j for j in shipped if _key(j) not in have]
            self._offered |= {_tag(j) for j in shipped}
            self._write(jokes + new)
        return len(new)
