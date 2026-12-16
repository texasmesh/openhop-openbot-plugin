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
from typing import Any, Dict, List, Optional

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


def _offered(path: Path) -> Optional[set]:
    """The ``offered`` record in ``path``, or None when it has none."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    got = data.get("offered") if isinstance(data, dict) else None
    if not isinstance(got, list):
        return None
    return {x for x in got if isinstance(x, str)}


def _read(path: Path) -> Optional[List[str]]:
    """The jokes in ``path``: a list of strings, or {"jokes": [...]}. None if unreadable."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    items = data.get("jokes") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return None
    out, seen = [], set()
    for x in items:
        if not isinstance(x, str):
            continue
        t = clean(x)
        if problem(t) is None and _key(t) not in seen:
            seen.add(_key(t))
            out.append(t)
    return out[:JOKES_MAX]


class JokeBook:
    def __init__(self, data_dir: Path, shipped: Path = SHIPPED):
        self.path = Path(data_dir) / FILE_NAME
        self.shipped = shipped
        self._lock = threading.Lock()
        self._jokes: Optional[List[str]] = None
        self._offered: set = set()
        self._mtime: Optional[float] = None
        self._deck: List[str] = []
        self._merged = False            # shipped jokes new since the last run: added once

    # ------------------------------------------------------------- file --

    def _load(self) -> List[str]:
        """The jokes, read again when the file changed on disk (an edit by hand).
        A missing file is created from the shipped list."""
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            mtime = None
        if self._jokes is not None and mtime == self._mtime:
            return self._jokes
        shipped = _read(self.shipped) or []
        if mtime is None:
            self._offered = {_tag(j) for j in shipped}
            self._write(shipped)
            self._merged = True
            return shipped
        jokes = _read(self.path)
        if jokes is None:
            logger.error("%s is unreadable; !joke has no jokes until it is fixed", self.path)
            self._jokes, self._mtime, self._deck = [], mtime, []
            return []
        offered = _offered(self.path)
        self._jokes, self._mtime, self._deck = jokes, mtime, []
        if offered is None:             # by hand: don't pour the shipped list into it
            # (kept in memory only: the file is left as written until the page changes it)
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
                self._write((jokes + new)[:JOKES_MAX])
                if new:
                    logger.info("!joke: %d new built-in jokes added", len(new))
        return self._jokes

    def _write(self, jokes: List[str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"jokes": jokes, "offered": sorted(self._offered)},
                                  ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)
        self._jokes, self._deck = jokes, []
        try:
            self._mtime = self.path.stat().st_mtime
        except OSError:
            self._mtime = None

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
        needle = _key(str(q or ""))
        hits = [j for j in jokes if needle in _key(j)] if needle else list(jokes)
        if sort == "text":
            hits.sort(key=_key)
        if desc:
            hits.reverse()
        return {"jokes": hits[offset:offset + limit], "matches": len(hits), "total": total,
                "offset": offset, "limit": limit}

    def add(self, text: Any) -> str:
        t = clean(text)
        why = problem(t)
        if why:
            raise ValueError(why)
        with self._lock:
            jokes = self._load()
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
            jokes = self._load()
            keep = [j for j in jokes if _key(j) != k]
            if len(keep) == len(jokes):
                return False
            self._write(keep)
        return True

    def restore(self) -> int:
        """Put the shipped jokes back that aren't in the list; returns how many.
        The operator's own jokes stay."""
        shipped = _read(self.shipped) or []
        with self._lock:
            jokes = self._load()
            have = {_key(j) for j in jokes}
            new = [j for j in shipped if _key(j) not in have]
            self._offered |= {_tag(j) for j in shipped}
            if new:
                self._write((jokes + new)[:JOKES_MAX])
        return len(new)
