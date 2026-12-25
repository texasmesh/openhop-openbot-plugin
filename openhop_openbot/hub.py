"""The hub: one companion session, everything the bot does around it.

    companion ──► on_raw_frame ──► correlator (hop chain, region) + roster
              └─► on_message ───► Request ──► Engine (worker thread) ──► TxQueue ──► companion
    config.json ──(mtime poll)──► reload + `_cmd` mailbox
    runtime.json ◄── snapshot every few seconds and on change
    scoped frames ──► RegionWatch (which regions this radio hears) ◄── CoreScope's region list

Nothing here blocks the event loop: template rendering (which may call NWS)
runs in a worker thread, and the companion reader only ever enqueues.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import copy
import dataclasses
import hashlib
import itertools
import json
import re
import logging
import math
import os
import random
import sqlite3
import tempfile
import threading
import time
from collections import Counter, deque
from datetime import datetime
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Tuple

from . import __version__
from .backups import Backups
from .config import PLUGIN_ID, load, read_json
from .engine import alerts as wx_alerts
from .engine import parts
from .engine import peers as openbots
from .engine.bot import DM, Engine, Request, chan_norm, channel_matches
from .engine.builtins import BUILTINS, builtin_help, _node_pos, sat_reply
from .engine.jokes import SORTS as JOKE_SORTS, JokeBook
from .engine.pathresolve import split_chain
from .engine.schedule import Schedule
from .engine.templates import clamp_bytes, render
from .engine.moderation import sender_key
from .engine.notify import Notifier
from .services.webhook import WebhookWorker
from .engine.usage import (
    parse_window,
    skip_category,
    summarize,
    summarize_airtime,
    summarize_traffic,
)
from .mesh import airtime
from .mesh.companion import Advert, CompanionClient, Message
from .mesh.congestion import ChannelLoad
from .mesh.correlate import FrameCorrelator, region_of
from .mesh.frames import (
    PAYLOAD_TYPE_GRP_TXT,
    REGION_UNKNOWN,
    REGION_UNSCOPED,
    canonical_region,
    channel_hash_byte,
    decode_advert_frame,
    decode_frame_header,
    frame_scope,
    group_text_plain,
    hashtag_secret,
    region_key,
)
from .mesh import beacon
from .mesh.discovery import Discovery, tags
from .mesh.etiquette import (HOUR_S, UNKNOWN_AIRTIME_S, Etiquette, command_yields, mentions,
                             name_key)
from .mesh.regionwatch import RegionWatch
from .mesh.txqueue import EXTRA_GAP_S, TxJob, TxQueue
from .services.geocode import Geocoder
from .services.nws import NWS, UGC_RE, NWSError, cell, clean, in_us
from .services.openmeteo import OpenMeteo
from .services.satellites import BUILTIN_ALIASES, SatelliteCatalog
from .services.corescope import CoreScope, CoreScopeError, region_name
from .services.github import GitHubError, latest_release, newer, repository
from .services.selfupdate import PluginManager, UpdateError, fetch_verified, manager_socket
from .services.shortener import DEFAULT as DEFAULT_SHORTENER
from .services.shortener import make_shortener
from .store import Store

logger = logging.getLogger("openbot")

ACTIVITY_MAX = 100
CONFIG_POLL_S = 2.0
RUNTIME_HEARTBEAT_S = 5.0
CONTACTS_INTERVAL_S = 300
ANNOUNCE_TICK_S = 15
# Multi-part replies kept so a requester can ask for one part again ("2/3").
RESEND_KEEP_S = 600.0
RESEND_MAX = 64
RESEND_EVERY_S = 60.0           # the same part to the same requester
_RESEND = re.compile(r"\s*([1-8])\s*(?:/|of)\s*([1-8])\s*", re.IGNORECASE)
# Wait this long before replying to an unscoped sender: copies of the same
# packet keep arriving, and one that carries a region means the sender did
# scope it (the plain copy came from a replay or a bridge). At most this many
# wait at once.
NUDGE_SETTLE_S = 8.0
MAX_NUDGES_WAITING = 16
SCOPED_SEEN_S = 120.0
# CoreScope's region list: fetched at start, then this often; a failed fetch
# is retried sooner. The loop looks this often whether one is due.
CS_REGIONS_EVERY_S = 6 * 3600
CS_REGIONS_RETRY_S = 15 * 60
CS_REGIONS_TICK_S = 60.0
CS_REGIONS_MAX = 200
# CoreScope's channel names, for channel discovery (mesh/discovery.py).
CS_NAMES_EVERY_S = 30 * 60     # also what !channel lists: CoreScope's last 24 h
CS_NAMES_RETRY_S = 10 * 60
# Why a channel was a candidate, for the new-channel notification.
CHANNEL_SOURCES = {"chat": "seen in chat", "corescope": "from CoreScope",
                   "operator": "your list", "builtin": "a common name",
                   "page": "added on the page"}
# Operator notifications (engine/notify.py).
UPDATE_EVERY_S = 6 * 3600
UPDATE_RETRY_S = 3600           # after a failed check
UPDATE_RESTART_S = 600.0       # a restart request counts as an update this long
UPDATE_FIRST_S = 60.0           # first check this long after start
UPDATE_TICK_S = 60.0
NOTIFY_TICK_S = 60.0            # how often held notifications are looked at
HELD_FRAMES_PER_TICK = 4        # ... and at most how many frames go each time
TX_FAIL_N, TX_FAIL_WINDOW_S = 3, 600.0
CS_FAIL_N = 3
CONTACTS_MAX = 300
# NOAA / NWS weather alerts (engine/alerts.py, services/nws.py).
ALERTS_TICK_S = 60.0
ALERTS_EVERY_S = 180.0
ALERTS_RETRY_S = 600.0          # after a failed check
ALERTS_FAIL_N = 3               # failures in a row before the operator hears of it
ALERTS_SKEW_S = 300.0           # this far off the NWS clock is a problem
ALERTS_STALE_S = 300.0          # !alerts refreshes a list older than this
ALERTS_SYNC_EVERY_S = 60.0      # ... at most this often
ALERTS_CHECK_EVERY_S = 30.0     # the page's "Check now"
ALERTS_PEER_S = 6.5 * 3600      # a heard line counts from an OpenBot seen this recently
ALERT_BOOK_KEY = "nws_alert_book"
ALERT_SIG_KEY = "nws_alert_sig"
# why a queued alert was not sent -> the chain's reason
ALERT_REASONS = {"airtime cap": "airtime", "stale": "stale", "turned off": "off",
                 "queue full": "queue full", "too long": "too long"}
SAT_TEST_MAX = 80                # characters after "!sat" in the page's Try it box
ZONES_CACHE_S = 30 * 86400      # a cell's zones, and how recent a node's position must be
ZONES_CACHE_MAX_BYTES = 512 * 1024
ADVERT_CHECK_S = 60.0          # how often the advert schedule is checked
ADVERT_RETRY_S = 600.0         # after the radio refused a scheduled advert
KV_ADVERT_ANY = "advert_last"  # wall time of the last advert sent (either kind)
KV_ADVERT_FLOOD = "advert_last_flood"
ZONES_CACHE_CELLS = 2000
MAILBOX_KEEP = 50   # page-command ids remembered, in memory and in mailbox.json
ZONE_CELLS_MAX = 25


def _public_secret() -> bytes:
    from openhop_core.companion.constants import PUBLIC_GROUP_PSK

    return base64.b64decode(PUBLIC_GROUP_PSK)


def atomic_write_json(path: Path, data: Dict[str, Any], durable: bool = False) -> None:
    """Write ``path`` whole or not at all. ``durable`` also flushes it to disk
    before the rename, so a power cut can't leave it empty; only for rare writes
    (fsync on every runtime.json heartbeat would wear an SD card)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1, default=str)
            if durable:
                fh.flush()
                os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp)


def split_sender(text: str) -> tuple[str, str]:
    """Channel text arrives as '<sender>: <body>'."""
    name, sep, body = text.partition(": ")
    if not sep or not name or len(name) > 32:
        return "", text
    return name.strip(), body.strip()


class Hub:
    def __init__(self, config_path: Path, data_dir: Path):
        self.config_path = config_path
        self.data_dir = data_dir
        self.runtime_path = data_dir / "runtime.json"
        self.started_at = int(time.time())

        self.cfg: Dict[str, Any] = {}
        self.problems: List[str] = []
        self._cfg_sig: Optional[tuple] = None
        self._reload_config(initial=True)

        self.store = Store(data_dir / "openbot.db")
        self._apply_privacy()
        self.regionwatch = RegionWatch(self.store)
        self.cs_regions_path = data_dir / "corescope_regions.json"
        self.cs_regions: Dict[str, Any] = self._load_cs_regions()
        self._cs_lock = asyncio.Lock()
        self._cs_seq = 0                                  # fetches finished
        self._cs_last: Optional[tuple] = None             # (ok, result or error) of the last one
        self.node: Dict[str, Any] = {"started_at": self.started_at}
        self.engine = Engine(self.cfg, self.store, node=self.node)
        self.discovery = Discovery(self.store)
        self.engine.discovery = self.discovery
        self.peers = openbots.Peers(self.store)
        self.engine.peers = self.peers
        self.engine.alerts_text = self.alerts_text
        self._configure_discovery()
        self._known_sig: Any = None
        self.cs_names: Dict[str, Any] = {"attempt_at": None, "fetched_at": None,
                                         "error": None, "names": 0}
        self.user_agent = "openhop-openbot/%s" % __version__
        # NOAA alerts: kept here, not in the NWS client, so a config save keeps it
        self.nws = NWS(self.user_agent)
        # !sat: one catalog for the bot's life, so a config save keeps its cache
        self.satellites = SatelliteCatalog(self.user_agent, store=self.store)
        self.engine.satellites = self.satellites
        # !joke: the operator's list in <data>/jokes.json, created from the shipped one
        self.jokes = JokeBook(data_dir)
        self.engine.jokes = self.jokes
        self._book_lock = threading.Lock()          # the engine thread reads the book
        self._alert_book_lost = False                 # no readable book at the start
        self.alert_book = self._load_alert_book()
        self.alerts_polled: Optional[float] = None    # monotonic, last poll started
        self.alerts_next_at: Optional[float] = None   # wall clock, next poll due
        self.alerts_ok_at: Optional[float] = None
        self.alerts_checked_at: Optional[float] = None
        self.alerts_error: Optional[str] = None
        self.alerts_fail_n = 0
        self.alerts_skew_s: Optional[float] = None    # local clock minus NWS's
        self.alerts_queued: Dict[str, TxJob] = {}     # chain key -> its job
        self._alerts_polling = False
        self._alerts_check_at: Optional[float] = None  # monotonic, last "Check now"
        self._alerts_sync_lock = threading.Lock()    # !alerts' own refresh
        self._alerts_sync_at: Optional[float] = None
        self._alerts_view: Optional[Tuple[wx_alerts.AlertBook, float, float]] = None
        self.alert_suggestions: List[Dict[str, Any]] = []
        self.alert_suggest_job: Dict[str, Any] = {"state": "idle", "done": 0, "total": 0,
                                                  "error": None}
        self._suggest_task: Optional[asyncio.Task] = None
        self.zones_cache_path = data_dir / "nws_zones.json"
        self._build_services()

        self.notifier = Notifier(self._send_notify, minute_of_day=self._minute_of_day)
        self.notifier.configure(self.cfg.get("notify") or {})
        self.webhooks = WebhookWorker()
        self.webhooks.configure(self.notifier.targets)
        self.notify_state_path = data_dir / "notify_state.json"
        self.notify_state: Dict[str, Any] = self._load_notify_state()
        if self.active:                 # off: nothing waits to go out later
            self.notifier.restore(self.notify_state.get("held"))
            # held before an update that has since been installed: not news now
            self.notifier.held = [
                h for h in self.notifier.held if h["notice"] != "update_available"
                or newer(h["meta"].get("update_version") or "", __version__)]
        self.update_info: Dict[str, Any] = {"running": __version__, "latest": None, "url": None,
                                            "available": False, "checked_at": None,
                                            "error": None}
        self._update_task: Optional[asyncio.Task] = None    # one update at a time
        self._started_notified = False
        self._update_unsent: Optional[Dict[str, str]] = None   # found while the radio was down
        self._tx_failures: Deque[float] = deque(maxlen=TX_FAIL_N)
        self._cs_failures = 0
        self._contacts_list: List[Dict[str, str]] = []

        comp = self.cfg.get("companion") or {}
        self.client = CompanionClient(comp.get("host", "127.0.0.1"), int(comp.get("port", 5001)))
        self.client.on_connected = self._on_connected
        self.client.on_message = self._on_message
        self.client.on_advert = self._on_advert
        self.client.on_raw_frame = self._on_raw_frame
        self.client.on_channel_data = self._on_channel_data

        self.correlator = FrameCorrelator()
        self.region_keys: Dict[str, bytes] = {}
        self._rebuild_regions()
        self.slots: Dict[int, Dict[str, Any]] = {}       # idx -> {name, ok}
        self.channel_secrets: Dict[int, bytes] = {}      # idx -> key, for configured slots
        self._contacts: Dict[bytes, str] = {}            # 6-byte prefix -> name
        self._last_rssi: Optional[int] = None

        limits = self.cfg.get("limits") or {}
        self.channel_load = ChannelLoad(time.monotonic())
        # a status is being signed, queued or sent: one at a time, from the first
        # await until _on_tx_result
        self._status_busy = False
        self._advert_retry_at = 0.0
        self.etiquette = Etiquette(cost=self._job_airtime_s, congestion=self._congestion)
        self.etiquette.configure(limits)
        self._load_budget()
        self._refresh_share()
        self._rand = random.random
        self._groups = itertools.count(1)
        # (channel idx or DM key, requester) -> [{t, texts, job, resent}], newest last
        self._resend: Dict[Any, List[Dict[str, Any]]] = {}
        self.tx = TxQueue(self._transmit, gap_s=float(limits.get("tx_gap_s", 2.5)),
                          max_per_min=int(limits.get("tx_max_per_min", 8)),
                          on_result=self._on_tx_result, etiquette=self.etiquette)

        self.counters = Counter()
        self.regions_seen: Counter = Counter()
        self.activity: Deque[Dict[str, Any]] = deque(maxlen=ACTIVITY_MAX)
        self.cmd_stats: Dict[str, Dict[str, Any]] = {}
        self.mailbox_path = data_dir / "mailbox.json"
        self.mailbox_done: Deque[str] = self._load_mailbox()
        self.mailbox_results: Dict[str, Any] = {}
        self._dirty = asyncio.Event()
        self._stop = asyncio.Event()
        self._ann_minute: Dict[str, str] = {}
        self._nudges_waiting: set = set()
        self.nudge_settle_s = NUDGE_SETTLE_S
        self._scoped_seen: Dict[str, float] = {}   # packet hash -> when a scoped copy was heard
        self._keyless_warned: set = set()

    # ------------------------------------------------------------ config ----

    def _cfg_signature(self) -> Optional[tuple]:
        try:
            st = self.config_path.stat()
            return (st.st_mtime_ns, st.st_size)
        except FileNotFoundError:
            return None

    def _reload_config(self, initial: bool = False) -> bool:
        sig = self._cfg_signature()
        if not initial and sig == self._cfg_sig:
            return False
        self._cfg_sig = sig
        try:
            cfg, problems = load(self.config_path)
        except (OSError, ValueError) as exc:
            logger.error("config.json unreadable, keeping the last good config: %s", exc)
            self.problems = [f"config.json unreadable: {exc}"]
            return False
        except Exception as exc:
            logger.error("config.json could not be validated, keeping the last good config: "
                         "%s", exc, exc_info=True)
            self.problems = [f"config.json could not be validated: {exc}"]
            return False
        for p in problems:
            logger.warning("config: %s", p)
        old, old_problems = self.cfg, getattr(self, "_good_problems", [])
        self.cfg, self.problems = cfg, problems
        self._good_problems = list(problems)
        self._backup_config()
        logging.getLogger().setLevel(str(cfg.get("log_level") or "INFO").upper())
        if not initial:
            self.engine.cfg = cfg
            self._apply_privacy()
            self.notifier.configure(cfg.get("notify") or {})
            self.webhooks.configure(self.notifier.targets)
            new = [p for p in problems if p not in old_problems]
            if new:
                # A count, never the text: a problem can quote config the operator
                # would not want on the air (a ban pattern, a channel's details).
                self.notify("config_problems", key="config", count=len(new))
            self._rebuild_regions()
            self._configure_discovery()
            limits = cfg.get("limits") or {}
            self.tx.gap_s = float(limits.get("tx_gap_s", 2.5))
            self.tx.max_per_min = int(limits.get("tx_max_per_min", 8))
            self.etiquette.configure(limits)
            self._refresh_share()
            if (old.get("weather"), old.get("corescope")) != \
                    (cfg.get("weather"), cfg.get("corescope")):
                self._build_services()
            self._alerts_reconfigured()
            oc, nc = old.get("companion") or {}, cfg.get("companion") or {}
            if (oc.get("host"), oc.get("port")) != (nc.get("host"), nc.get("port")) \
                    and hasattr(self.client, "retarget"):
                host, port = str(nc.get("host") or "127.0.0.1"), int(nc.get("port") or 5001)
                if self.client.retarget(host, port):
                    logger.info("companion moved to %s:%s", host, port)
                    self.log_activity("info", detail="companion now %s:%s" % (host, port))
            if old.get("active", True) is not False and cfg.get("active") is False:
                self._turn_off()
            elif old.get("active") is False and cfg.get("active") is not False:
                logger.info("turned on")
                self.log_activity("info", detail="turned on")
            if (old.get("node") or {}).get("name") != (cfg.get("node") or {}).get("name"):
                asyncio.ensure_future(self._apply_node_name())
            if self._strip_cmd(old.get("channels")) != self._strip_cmd(cfg.get("channels")) \
                    or old.get("join") != cfg.get("join"):
                if self.client.is_connected():
                    asyncio.ensure_future(self._provision_channels())
            logger.info("config reloaded (%d commands)", len(cfg.get("commands") or []))
            self._dirty.set()
        return True

    def _apply_privacy(self) -> None:
        """How long message text is kept; the store scrubs older text at once."""
        p = self.cfg.get("privacy") or {}
        self.store.set_text_retention(p.get("message_text_days", 0))
        windows = [float(r.get("window_h") or 0) for r in self.cfg.get("nudges") or []
                   if isinstance(r, dict)]
        self.store.set_sender_retention(p.get("usage_sender_days", 366),
                                        max(windows, default=0.0) * 3600)

    def _build_services(self) -> None:
        """Open-Meteo and Nominatim clients from `weather`, the optional
        CoreScope client from `corescope`, and the link shortener
        (`corescope.shortener`) for the CoreScope map links in `!path` replies.

        `weather.contact` goes into the User-Agent: Nominatim's policy asks
        heavy users to be reachable, and it costs nothing to say who we are.
        """
        w = self.cfg.get("weather") or {}
        contact = str(w.get("contact") or "").strip()
        ua = "openhop-openbot/%s (https://github.com/texasmesh/openhop-openbot-plugin%s)" % (
            __version__, "; " + contact if contact else "")
        self.user_agent = ua
        self.engine.weather = OpenMeteo(ua)
        self.nws = NWS(ua)
        self.satellites.user_agent = ua
        self.engine.geocoder = Geocoder(ua, default_country=str(w.get("default_country") or ""))
        cs = self.cfg.get("corescope") or {}
        self.engine.corescope = None
        if cs.get("enabled"):
            try:
                self.engine.corescope = CoreScope(str(cs.get("base_url") or ""), user_agent=ua)
            except ValueError as exc:
                logger.error("corescope disabled: %s", exc)
        try:
            self.engine.shortener = make_shortener(
                cs.get("shortener", DEFAULT_SHORTENER), user_agent=ua,
                base_url=str(cs.get("shortener_url") or ""),
                key=str(cs.get("shortener_key") or ""))
        except ValueError as exc:
            self.engine.shortener = None
            logger.error("no link shortener: %s", exc)
        if self.engine.corescope is not None:
            logger.info("CoreScope at %s: !path map links (shortener: %s), "
                        "region list %s", self.engine.corescope.base,
                        self.engine.shortener.label if self.engine.shortener else "none",
                        "off" if cs.get("regions") is False else "on")
        self._apply_cs_regions()

    @staticmethod
    def _strip_cmd(v: Any) -> str:
        return json.dumps(v, sort_keys=True)

    def _rebuild_regions(self) -> None:
        keys = {}
        for name in self.cfg.get("regions") or []:
            canon = canonical_region(str(name))
            try:
                keys[canon] = region_key(canon)
            except ValueError:
                logger.warning("region %r has no auto key (private '$' regions are not "
                               "supported); it can never match", name)
        self.region_keys = keys
        self.regionwatch.set_enabled(keys)

    # ------------------------------------------------- CoreScope regions ----

    def _load_cs_regions(self) -> Dict[str, Any]:
        """The last region list fetched from CoreScope, from data/. A missing,
        unreadable or malformed file is an empty cache: the next fetch
        rewrites it. Only known fields of the right type are kept."""
        try:
            data = json.loads(self.cs_regions_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}

        def count(v: Any) -> int:
            return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else 0

        def when(v: Any) -> Optional[int]:
            ok = isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
            return int(v) if ok else None

        def text(v: Any) -> Optional[str]:
            return v[:300] if isinstance(v, str) and v else None

        rows, seen = [], set()
        raw = data.get("regions")
        for r in raw if isinstance(raw, list) else []:
            name = region_name(r.get("name")) if isinstance(r, dict) else None
            if name is not None and name not in seen:
                seen.add(name)
                rows.append({"name": name, "packets": count(r.get("packets")),
                             "repeaters": count(r.get("repeaters"))})
            if len(rows) >= CS_REGIONS_MAX:
                break
        return {"base_url": text(data.get("base_url")), "attempt_at": when(data.get("attempt_at")),
                "fetched_at": when(data.get("fetched_at")), "error": text(data.get("error")),
                "error_at": when(data.get("error_at")), "partial": text(data.get("partial")),
                "regions": rows}

    def _cs_regions_for(self, cs: Any) -> Dict[str, Any]:
        """The cache, when it came from this CoreScope; else nothing."""
        if cs is None or self.cs_regions.get("base_url") != cs.base:
            return {}
        return self.cs_regions

    def _cs_list_client(self) -> Any:
        """The CoreScope client while its region list is on (``corescope.regions``,
        on by default); else None. Map links do not depend on it."""
        if (self.cfg.get("corescope") or {}).get("regions") is False:
            return None
        return self.engine.corescope

    def _apply_cs_regions(self) -> None:
        cache = self._cs_regions_for(self._cs_list_client())
        self.regionwatch.set_candidates(r["name"] for r in cache.get("regions") or [])

    def _cs_regions_due(self, cs: Any, now: Optional[float] = None) -> bool:
        now = time.time() if now is None else now
        cache = self._cs_regions_for(cs)
        at = cache.get("attempt_at")
        if not isinstance(at, (int, float)) or not math.isfinite(at) or at > now:
            return True                 # never tried, or a time that cannot be right
        return now - at >= (CS_REGIONS_RETRY_S if cache.get("error") else CS_REGIONS_EVERY_S)

    async def refresh_corescope_regions(self, force: bool = True) -> Optional[Dict[str, Any]]:
        """Fetch CoreScope's region list, cache it, and start watching for its
        regions on air. Returns ``{"regions": n, "partial": ...}``.

        ``force`` (the Refresh button) always fetches; otherwise (the
        background loop) it fetches only when one is due and returns None
        when not. A call that waited while another fetch ran takes that
        fetch's outcome rather than asking CoreScope again. Raises ValueError
        when CoreScope is off or the fetch fails; a failure keeps the last
        list and records why."""
        if self.engine.corescope is None:
            raise ValueError("CoreScope is off. Turn it on, with a base URL, on the "
                             "CoreScope tab.")
        cs = self._cs_list_client()
        if cs is None:
            raise ValueError("CoreScope's region list is off. Turn it on on the "
                             "CoreScope tab.")
        seq = self._cs_seq
        async with self._cs_lock:
            if self._cs_seq != seq and self._cs_last is not None:
                ok, outcome = self._cs_last
                if ok:
                    return outcome
                raise ValueError(outcome)
            if not force and not self._cs_regions_due(cs):
                return None
            now = int(time.time())
            cache = dict(self._cs_regions_for(cs)) or {"base_url": cs.base, "regions": []}
            cache["attempt_at"] = now
            try:
                res = await asyncio.to_thread(cs.regions)
            except CoreScopeError as exc:
                cache.update(error=str(exc), error_at=now)
                self._save_cs_regions(cache)
                logger.warning("CoreScope region list failed: %s", exc)
                msg = "CoreScope region list failed: %s" % exc
                self._cs_seq, self._cs_last = self._cs_seq + 1, (False, msg)
                self._cs_failures += 1
                if self._cs_failures >= CS_FAIL_N:
                    self.notify("corescope_failing", key="corescope",
                                count=self._cs_failures, error=exc)
                raise ValueError(msg) from exc
            cache = {"base_url": cs.base, "attempt_at": now, "fetched_at": now,
                     "error": None, "error_at": None, "partial": res["partial"],
                     "regions": res["regions"]}
            self._save_cs_regions(cache)
            logger.info("CoreScope knows %d regions%s", len(res["regions"]),
                        " (%s)" % res["partial"] if res["partial"] else "")
            out = {"regions": len(res["regions"]), "partial": res["partial"]}
            self._cs_seq, self._cs_last = self._cs_seq + 1, (True, out)
            self._cs_failures = 0
            return out

    def _save_cs_regions(self, cache: Dict[str, Any]) -> None:
        self.cs_regions = cache
        try:
            atomic_write_json(self.cs_regions_path, cache)
        except OSError as exc:
            logger.error("could not save CoreScope's region list: %s", exc)
        self._apply_cs_regions()
        self._dirty.set()

    async def _corescope_loop(self) -> None:
        while not self._stop.is_set():
            if self._cs_list_client() is not None:
                try:
                    await self.refresh_corescope_regions(force=False)
                except ValueError:
                    pass                    # logged and recorded by the refresh
                except Exception as exc:
                    logger.error("CoreScope region refresh failed: %s", exc, exc_info=True)
            if await self._sleep(CS_REGIONS_TICK_S):
                return

    def _regions_runtime(self) -> Dict[str, Any]:
        cs = self._cs_list_client()
        cache = self._cs_regions_for(cs)
        return {**self.regionwatch.summary(),
                "corescope": {"enabled": cs is not None,
                              "fetched_at": cache.get("fetched_at"),
                              "error": cache.get("error"),
                              "error_at": cache.get("error_at"),
                              "partial": cache.get("partial"),
                              "regions": cache.get("regions") or []}}

    # ----------------------------------------------------------- lifecycle --

    async def run(self) -> None:
        logger.info("openbot %s starting: companion %s:%s, data %s", __version__,
                    self.client.host, self.client.port, self.data_dir)
        tasks = [
            asyncio.create_task(self.client.run(), name="companion"),
            asyncio.create_task(self.tx.run(), name="txqueue"),
            asyncio.create_task(self._config_loop(), name="config"),
            asyncio.create_task(self._runtime_loop(), name="runtime"),
            asyncio.create_task(self._announce_loop(), name="announce"),
            asyncio.create_task(self._maintenance_loop(), name="maintenance"),
            asyncio.create_task(self._corescope_loop(), name="corescope-regions"),
            asyncio.create_task(self._update_loop(), name="update-check"),
            asyncio.create_task(self._discovery_loop(), name="channel-discovery"),
            asyncio.create_task(self._status_loop(), name="openbot-status"),
            asyncio.create_task(self._advert_loop(), name="scheduled-advert"),
            asyncio.create_task(self._alerts_loop(), name="nws-alerts"),
            asyncio.create_task(self.webhooks.run(), name="webhooks"),
            asyncio.create_task(self._notify_loop(), name="held-notifications"),
        ]
        try:
            await self._stop.wait()
        finally:
            self.tx.stop()
            await self.client.stop()
            tasks += list(self._nudges_waiting)
            if self._suggest_task is not None:
                tasks.append(self._suggest_task)
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self._write_runtime()
            self.store.close()

    def stop(self) -> None:
        self._stop.set()

    async def _sleep(self, secs: float) -> bool:
        """Sleep unless stopped; True if stopping."""
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self._stop.wait(), timeout=secs)
        return self._stop.is_set()

    # ---------------------------------------------------------- activity ----

    def log_activity(self, kind: str, **fields: Any) -> None:
        entry = {"ts": int(time.time()), "kind": kind}
        entry.update({k: v for k, v in fields.items() if v not in (None, "")})
        self.activity.append(entry)
        self._dirty.set()

    # ---------------------------------------------------------- companion ---

    async def _on_connected(self) -> None:
        si = self.client.self_info
        node = self.cfg.get("node") or {}
        if si is not None:
            self.node["name"] = si.name
            self.node["pubkey"] = si.public_key.hex()
            radio = {"freq_khz": si.radio_freq_khz, "bw_hz": si.radio_bw_hz,
                     "sf": si.radio_sf, "cr": si.radio_cr}
            self.node["radio"] = radio if airtime.radio_known(radio) else None
        lat, lon = node.get("latitude"), node.get("longitude")
        if lat is None and si is not None and (si.latitude or si.longitude):
            lat, lon = si.latitude, si.longitude
        self.node["self_pos"] = (float(lat), float(lon)) if lat is not None and lon is not None \
            else None
        try:
            ok = await self.client.set_device_time()
            logger.info("device clock sync -> %s", "ok" if ok else "REFUSED")
        except Exception as exc:
            logger.error("device clock sync failed: %s", exc)
        hb = node.get("path_hash_bytes")
        if hb in (1, 2, 3):
            try:
                ok = await self.client.set_path_hash_mode(int(hb))
                logger.info("path hash: %d-byte -> %s", hb, "ok" if ok else "REFUSED")
            except Exception as exc:
                logger.error("path hash mode failed: %s", exc)
        await self._apply_node_name()
        await self._provision_channels()
        await self._refresh_contacts()
        self.log_activity("tx", detail="companion connected as %s" % self.node.get("name", "?"))
        self._notify_started()

    async def _apply_node_name(self) -> None:
        """Make the radio's name match `node.name` from the plugin page.

        Empty means "leave the radio's name alone". openHop saves a rename to
        the companion's node_name in config.yaml, so it survives restarts."""
        want = str((self.cfg.get("node") or {}).get("name") or "").strip()
        have = self.node.get("name")
        if not want or want == have or not self.client.is_connected():
            return
        try:
            ok = await self.client.set_advert_name(want)
        except Exception as exc:
            logger.error("rename %r -> %r failed: %s", have, want, exc)
            return
        logger.info("node name %r -> %r: %s", have, want, "ok" if ok else "REFUSED")
        if ok:
            self.node["name"] = want
            self.log_activity("tx", detail="renamed %s -> %s" % (have, want))

    async def _provision_channels(self) -> List[Dict[str, Any]]:
        """Write configured slots to the companion, then read every slot back.

        Additive: slots not in config are left exactly as they are, so an
        operator's hand-added channels survive. Slot 0 (Public) is never set.
        """
        for entry in self.cfg.get("channels") or []:
            idx, name = int(entry["idx"]), str(entry["name"])
            try:
                secret = bytes.fromhex(entry["secret"]) if entry.get("secret") \
                    else hashtag_secret(name)
                self.channel_secrets[idx] = secret
                self.correlator.channel_hashes[idx] = channel_hash_byte(secret)
                ok = await self.client.set_channel(idx, name, secret)
                logger.info("channel slot %s = %r -> %s", idx, name, "ok" if ok else "REFUSED")
            except Exception as exc:
                ok = False
                logger.error("channel slot %s (%r) rejected: %s", idx, name, exc)
            self.slots[idx] = {"name": name, "ok": bool(ok)}
        empty: List[int] = []           # slots the radio said are empty (not just silent)
        for idx in range(40):
            if idx in self.slots:
                continue
            with contextlib.suppress(Exception):
                name = await self.client.get_channel(idx)
                if name == "" and idx > 0:
                    empty.append(idx)
                if name:
                    self.slots[idx] = {"name": name, "ok": True}
                    if name.startswith("#"):
                        self.correlator.channel_hashes.setdefault(
                            idx, channel_hash_byte(hashtag_secret(name)))
        await self._join_channels(empty)
        asyncio.ensure_future(self._send_status(start=True))   # on #openbot, at most hourly
        self._dirty.set()
        return [{"idx": i, **s} for i, s in sorted(self.slots.items())]

    async def _join_channels(self, empty: List[int]) -> None:
        """``join``: hashtag channels (#openbot by default) in the slot that
        already holds one, else the first slot the radio reported empty. Never
        overwrites a slot, nor one that didn't answer."""
        free = [i for i in empty if i not in self.slots]
        for name in self.cfg.get("join") or []:
            if any(s.get("name") == name for s in self.slots.values()):
                continue
            idx = free.pop(0) if free else None
            if idx is None:
                logger.warning("can't join %s: no free channel slot", name)
                self.log_activity("error", detail="can't join %s: no free channel slot" % name)
                continue
            try:
                secret = hashtag_secret(name)
                ok = await self.client.set_channel(idx, name, secret)
            except Exception as exc:
                logger.error("joining %s in slot %s failed: %s", name, idx, exc)
                continue
            logger.info("channel slot %s = %r (joined) -> %s", idx, name, "ok" if ok else "REFUSED")
            if ok:
                self.channel_secrets[idx] = secret
                self.correlator.channel_hashes[idx] = channel_hash_byte(secret)
            self.slots[idx] = {"name": name, "ok": bool(ok)}

    async def _refresh_contacts(self) -> None:
        try:
            contacts = await self.client.get_contacts()
        except Exception as exc:
            logger.warning("contact walk failed: %s", exc)
            return
        types = {1: "chat", 2: "repeater", 3: "room", 4: "sensor"}
        for c in contacts:
            self.store.upsert_node(
                c.public_key.hex(), name=c.name, type=types.get(c.type, "unknown"),
                lat=c.latitude or None, lon=c.longitude or None,
                heard=c.last_advert or None,
            )
        self._contacts = {c.public_key[:6]: c.name for c in contacts}
        self._contacts_list = sorted(
            ({"name": str(c.name or "")[:32], "pubkey": c.public_key.hex()} for c in contacts
             if len(c.public_key) == 32), key=lambda c: c["name"].lower())[:CONTACTS_MAX]

    async def _on_advert(self, advert: Advert) -> None:
        # bare pubkey push; the rich advert comes through the raw frame
        self.store.upsert_node(advert.public_key.hex())

    async def _on_raw_frame(self, raw: bytes, snr: float, rssi: int) -> None:
        self.counters["rx_frames"] += 1
        self._last_rssi = rssi
        # Channel load. Approximate: openHop cuts long frames short in LOG_RX_DATA
        # and frames heard before the radio settings are known aren't counted (both
        # make the mesh look quieter), and every radio counts at the companion's
        # settings.
        with contextlib.suppress(Exception):
            air = airtime.airtime_ms(len(raw), self.node.get("radio"), self._preamble())
            if air is not None:
                self.channel_load.heard(air / 1000.0, time.monotonic())
        frame = None
        with contextlib.suppress(Exception):
            frame = self.correlator.remember(raw, snr, rssi)
        if frame is not None and frame.type == PAYLOAD_TYPE_GRP_TXT \
                and frame.hdr.get("transport_codes"):
            now = time.monotonic()
            self._scoped_seen[frame.hash] = now
            if len(self._scoped_seen) > 512:
                self._scoped_seen = {h: t for h, t in self._scoped_seen.items()
                                     if now - t < SCOPED_SEEN_S}
        try:
            adv = decode_advert_frame(raw)
        except Exception:
            adv = None
        hdr = frame.hdr if frame is not None else None
        if hdr is None:
            with contextlib.suppress(Exception):
                hdr = decode_frame_header(raw)
        own = hdr is not None and self._is_own(hdr, adv)
        if not own:
            self.etiquette.heard(time.monotonic())
        if frame is not None and frame.type == PAYLOAD_TYPE_GRP_TXT and not own \
                and self.discovery.enabled:
            try:
                self._sync_known_channels()
                self.discovery.heard(frame.hash, frame.hdr.get("payload") or b"")
            except Exception as exc:
                logger.warning("channel discovery failed: %s", exc, exc_info=True)
            self._announce_channels()
        if hdr is not None and hdr.get("transport_codes") and not own:
            try:
                self.regionwatch.observe(hdr)      # runtime.json picks it up on its heartbeat
            except Exception as exc:
                logger.warning("region count failed: %s", exc)
        if adv is not None:
            hs = adv.get("hash_size") or 1
            path = adv.get("path") or b""
            hops = [path[i:i + hs].hex() for i in range(0, len(path), hs)]
            self.store.upsert_node(
                adv["pubkey"].hex(), name=adv.get("node_name", ""),
                type=adv.get("contact_type", "unknown"),
                lat=adv.get("latitude"), lon=adv.get("longitude"),
                snr=snr, hops=len(hops), path=">".join(hops) or None, advert=True,
                advert_ts=adv.get("timestamp"),
            )
            if hops:
                self.store.record_chain(hops)

    def _is_own(self, hdr: Dict[str, Any], adv: Optional[Dict[str, Any]]) -> bool:
        """The bot's own packet, relayed back: its advert, or a channel message
        that decrypts to "<our name>: ...". Hearing a repeater relay the bot's
        own reply would otherwise verify a region nobody else uses."""
        me = self.node.get("pubkey")
        if adv is not None:
            return bool(me) and adv.get("pubkey", b"").hex() == me
        name = str(self.node.get("name") or "")
        payload = hdr.get("payload") or b""
        if not name or hdr.get("payload_type") != PAYLOAD_TYPE_GRP_TXT or not payload:
            return False
        for idx, hb in list(self.correlator.channel_hashes.items()):
            if hb != payload[0]:
                continue
            secret = self._secret_for(idx)
            plain = group_text_plain(secret, payload) if secret else None
            if plain is not None:
                return plain[1].startswith(name + ": ")
        return False

    async def _on_message(self, msg: Message) -> None:
        self.counters["rx_messages"] += 1
        asked_at = time.monotonic()
        try:
            req = self._request_from(msg)
        except Exception as exc:
            logger.error("could not decode message: %s", exc, exc_info=True)
            return
        if req is None:
            return
        self.regions_seen[req.region] += 1
        self.store.record_msg(channel=req.channel, sender=req.sender, text=req.text,
                              region=req.region, hops_n=req.hops_n,
                              path=">".join(req.hops) or None, ts=req.ts)
        if req.hops:
            self.store.record_chain(req.hops)
        if not req.is_dm and not self._is_me(req.sender):
            try:
                self._alert_heard(req)
            except Exception as exc:
                logger.error("weather alert line check failed: %s", exc, exc_info=True)
        cmd = self.engine.find_command(req.text, req.is_dm)
        if not req.is_dm and not self._is_me(req.sender):
            for name in mentions(req.text):
                self.etiquette.answered(req.channel_idx, name, req.sender, asked_at)
            if self.discovery.enabled and not cmd:      # a command's #name is its own
                for tag in tags(req.text):
                    with contextlib.suppress(Exception):
                        self.discovery.suggest(tag, "chat", by=req.sender)
                self._announce_channels()
            self.store.count_traffic(req.channel, req.scope, req.heard_at)
            # Someone asking !region gets that answer, not an unprompted one as well.
            if not (cmd and "{region_check" in str(cmd.get("reply") or "")):
                await self._maybe_nudge(req)
        if not self.active:
            if cmd:
                self.log_activity("skip", channel=req.channel, region=req.region,
                                  sender=req.sender, detail="%s: turned off" % cmd.get("id"))
            return
        if not cmd:
            self._maybe_resend(req)
            return
        self.counters["commands"] += 1
        self.log_activity("rx", channel=req.channel, region=req.region, sender=req.sender,
                          text=req.text)
        self._note_budget()
        result = await asyncio.to_thread(self.engine.handle, req)
        self._announce_channels()           # !channel add may have found one
        if result.auto_banned:
            self.log_activity("ban", channel=req.channel, region=req.region,
                              sender=req.sender, detail=result.reason)
            who = self.engine.identity(req)
            out = self.notify("banned", key=who, sender=req.sender, reason=result.reason)
            if out.get("sent") or out.get("held"):
                # their commands are ignored from here on: that needs no second notice
                self.notifier.touch("ignored", who)
        elif result.reason.startswith("banned"):
            self.notify("ignored", key=self.engine.identity(req), sender=req.sender,
                        channel=req.channel, reason=result.reason)
        # A reply that may stand down for another bot's answer: its usage is
        # recorded once the transmit queue has decided (_on_tx_result).
        yields = bool(result.reply) and not req.is_dm and command_yields(cmd or {})
        usage = None
        if result.matched:
            answered = bool(result.reply)
            usage = dict(ts=req.heard_at or time.time(), cmd_id=result.matched,
                         channel=req.channel, region=req.region, sender=req.sender)
            if not yields:
                self._record_usage(usage, "answered" if answered else "skipped",
                                   None if answered else skip_category(result.reason))
        if not result.reply:
            self.counters["skipped"] += 1
            self.log_activity("skip", channel=req.channel, region=req.region,
                              sender=req.sender, detail="%s: %s" % (result.matched or "-",
                                                                    result.reason))
            return
        st = self.cmd_stats.setdefault(result.matched, {"fires": 0, "last_fired": None})
        st["fires"] += 1
        st["last_fired"] = int(time.time())
        self.counters["replies"] += 1
        delay = self.etiquette.reply_delay(req.hops_n, self._rand()) if yields else 0.0
        step = max(self._part_gap_s(), EXTRA_GAP_S)
        for i, text in enumerate([result.reply] + result.extra):
            job = self._reply_job(req, result.matched, text, delay)
            if yields:
                job.yield_to = (req.channel_idx, req.sender)
                job.asked_at = asked_at
                job.usage = usage if i == 0 else None
            # each text after the parts of the one before it
            delay += step * max(1, len(self._put_text(job, remember=req)))
        self.log_activity("reply", channel=req.channel, region=req.region, sender=req.sender,
                          text=result.reply, detail=result.matched)

    # ---------------------------------------------------------- parts ----

    def _part_gap_s(self) -> float:
        return parts.settings(self.cfg.get("limits") or {})[2]

    def _split(self, text: str, *, dm: bool, scope: Optional[bytes]) -> List[str]:
        """``text`` as the parts it goes out as (engine/parts.py). Counted as
        scoped unless forced unscoped: the companion may add its default."""
        packet, max_parts, _ = parts.settings(self.cfg.get("limits") or {})
        room = parts.text_room(packet, node_name=str(self.node.get("name") or ""),
                               dm=dm, scoped=not dm and scope != b"")
        return parts.split(text, room, max_parts)

    def _may_send(self, idx: int) -> bool:
        """False for Public (slot 0) and for any slot whose name is a protected
        channel: the bot never transmits there, whatever asked."""
        if idx == 0:
            return False
        name = str((self.slots.get(idx) or {}).get("name") or "")
        protected = (self.cfg.get("scope") or {}).get("protected_channels") or []
        return not any(channel_matches(p, name) for p in protected)

    def _put_text(self, job: TxJob, remember: Optional[Request] = None) -> List[TxJob]:
        """Queue ``job``, as numbered parts when its text is too long for one
        packet. The parts share a group: part 1 is budgeted for all of them,
        and if any is not sent the rest are cancelled (_on_tx_result).
        Returns the jobs queued, [] when the queue refused them. With
        ``remember``, a multi-part text is kept so that requester can ask for
        a part again."""
        if not self.active:
            return []
        # replies and nudges answer a sender where they spoke; the
        # command's own scope (protected channels win) decided that already
        if (job.dm_prefix is None and job.kind not in ("reply", "nudge")
                and not self._may_send(job.channel_idx)):
            name = str((self.slots.get(job.channel_idx) or {}).get("name") or job.channel_idx)
            self.log_activity("error", channel=name, text=job.text,
                              detail="%s not sent: %s is a protected channel"
                                     % (job.kind, name if job.channel_idx else "Public"))
            return []
        texts = self._split(job.text, dm=job.dm_prefix is not None, scope=job.scope)
        if len(texts) == 1:
            job.text = texts[0]
            return [job] if self.tx.put(job) else []
        gid, n, gap = next(self._groups), len(texts), self._part_gap_s()
        start = max(job.not_before, time.monotonic())
        out = [dataclasses.replace(
            job, text=t, group=gid, part=(i + 1, n), not_before=start + i * gap,
            group_rest=tuple(texts[1:]) if i == 0 else (),
            usage=job.usage if i == 0 else None) for i, t in enumerate(texts)]
        for p in out:
            if not self.tx.put(p):          # its report cancels the parts already queued
                return []
        if remember is not None:
            self._remember(remember, out[0], texts)
        return out

    def _resend_key(self, req: Request) -> Any:
        if req.is_dm:
            return ("dm", bytes(req.sender_prefix).hex())
        return (req.channel_idx, name_key(req.sender))

    def _remember(self, req: Request, job: TxJob, texts: List[str]) -> None:
        now = time.monotonic()
        key = self._resend_key(req)
        entries = [e for e in self._resend.pop(key, []) if now - e["t"] <= RESEND_KEEP_S]
        entries.append({"t": now, "texts": list(texts), "job": job, "resent": {}})
        self._resend[key] = entries[-4:]
        while len(self._resend) > RESEND_MAX:
            self._resend.pop(next(iter(self._resend)))

    def _maybe_resend(self, req: Request) -> bool:
        """``req`` is exactly ``n/N`` (or ``n of N``) from someone the bot
        recently sent an N-part reply: send part n again. True when handled."""
        m = _RESEND.fullmatch(req.text or "")
        if not m or self._is_me(req.sender):
            return False
        n, total = int(m.group(1)), int(m.group(2))
        now = time.monotonic()
        entries = [e for e in self._resend.get(self._resend_key(req), [])
                   if now - e["t"] <= RESEND_KEEP_S and len(e["texts"]) == total]
        if not entries or not 1 <= n <= total:
            return False
        if self.engine.ban_reason(req.sender, time.time(), self.engine.identity(req)):
            return True
        entry = entries[-1]
        if now - entry["resent"].get(n, -RESEND_EVERY_S) < RESEND_EVERY_S:
            self.log_activity("skip", channel=req.channel, sender=req.sender,
                              detail="resend %d/%d: sent again under a minute ago" % (n, total))
            return True
        entry["resent"][n] = now
        tmpl: TxJob = entry["job"]
        job = TxJob(text=entry["texts"][n - 1], channel_idx=tmpl.channel_idx,
                    dm_prefix=tmpl.dm_prefix, scope=tmpl.scope, kind=tmpl.kind,
                    label="%s resend %d/%d" % (tmpl.label, n, total), part=(n, total))
        self.tx.put(job)
        self.log_activity("reply", channel=req.channel, region=req.region, sender=req.sender,
                          text=job.text, detail="resend %d/%d" % (n, total))
        return True

    # ----------------------------------------------------- #openbot peers ---

    def _openbot_slot(self) -> Optional[int]:
        return next((i for i, s in sorted(self.slots.items())
                     if str(s.get("name") or "").lower() == openbots.CHANNEL and s.get("ok")),
                    None)

    def _tx_counts(self, now: float) -> Tuple[int, int]:
        """(replies sent, sends dropped or failed) in the last 24 h."""
        replies = dropped = 0
        with contextlib.suppress(Exception):
            for r in self.store.tx_rows(now - 86400, now + 1):
                if r["outcome"] == "sent" and r["kind"] in ("reply", "follow-up"):
                    replies += 1
                elif r["outcome"] in ("dropped", "failed"):
                    dropped += 1
        return replies, dropped

    def _status_fields(self, now: float, counts: Optional[Tuple[int, int]] = None
                       ) -> Dict[str, Any]:
        """What this bot reports about itself (mesh/beacon.py). Reads the event
        loop's state: call it on the loop (``counts`` may come from a thread)."""
        replies, dropped = counts if counts is not None else self._tx_counts(now)
        return {"version": __version__, "uptime_s": now - self.started_at,
                "active": self.active, "airtime_s": self.etiquette.used(now),
                "budget_s": self.etiquette.tx_airtime_s_per_hour, "replies": replies,
                "dropped": dropped, "mesh_budget_s": self.etiquette.mesh_bot_airtime_s_per_hour,
                "floor": self.etiquette.congestion_floor}

    async def _send_status(self, start: bool = False) -> bool:
        """A signed status on #openbot: at start (at most hourly), every 6 h, and
        when this bot passes half its airtime budget or uses more than its fair
        share of the budget nearby OpenBots share (at most hourly)."""
        idx = self._openbot_slot()
        pub = self.node.get("pubkey")
        if idx is None or not self.active or not pub or not self.client.is_connected():
            return False
        now = time.time()
        fields = self._status_fields(now)
        fair = self.etiquette.fair_share()
        # a bot using more than its part of the shared budget reports hourly, so the
        # others see what it borrowed
        busy = fields["airtime_s"] >= openbots.BUSY_SHARE * max(fields["budget_s"], 1) \
            or (fair is not None and fields["airtime_s"] > fair)
        votes = openbots.votes_key(fields["mesh_budget_s"], fields["floor"])
        if not self.peers.status_due(now, start=start, busy=busy,
                                     votes_changed=votes != self.peers.votes_sent()):
            return False
        if self._status_busy:
            return False                        # one is already on its way
        self._status_busy = True
        queued = False
        try:
            queued = await self._queue_status(idx, pub, now, fields)
        finally:
            if not queued:
                self._status_busy = False       # else _on_tx_result clears it
        return queued

    async def _queue_status(self, idx: int, pub: str, now: float,
                            fields: Dict[str, Any]) -> bool:
        try:
            body = beacon.unsigned_status(bytes.fromhex(pub), int(now), **fields)
            sig = await self.client.sign(body)
            if sig is None:
                logger.warning("the companion would not sign the #openbot status")
                return False
            payload = beacon.sign_payload(body, sig)
        except Exception as exc:
            logger.error("#openbot status failed: %s", exc, exc_info=True)
            return False
        if not self.tx.put(TxJob(text="", data=payload, data_type=beacon.DATA_TYPE,
                                 channel_idx=idx, label="openbot:status", kind="status")):
            return False
        # counted as sent in _on_tx_result, once it went out: one dropped at the
        # airtime cap is tried again a minute later. Only one waits at a time.
        logger.info("#openbot status queued (%d bytes)", len(payload))
        return True

    # ------------------------------------------------------------ adverts ----

    def _advert_bytes(self) -> int:
        return airtime.advert_packet_bytes(str(self.node.get("name") or ""),
                                           self.node.get("self_pos") is not None)

    async def _send_advert(self, flood: bool, why: str = "",
                           now: Optional[float] = None) -> bool:
        """Advertise now, count it, and remember when: a flood advert restarts
        both schedules (it reaches neighbours too), a zero-hop one only its own."""
        sent = bool(await self.client.send_self_advert(flood=flood))
        self._record_tx("advert", "", self._advert_bytes(), "sent" if sent else "failed")
        self.log_activity("tx", detail="%sadvert to %s -> %s" % (
            why + " " if why else "", "the whole mesh" if flood else "neighbours",
            "ok" if sent else "refused"))
        if sent:
            at = "%.0f" % (time.time() if now is None else now)
            with contextlib.suppress(Exception):
                self.store.kv_set(KV_ADVERT_ANY, at)
                if flood:
                    self.store.kv_set(KV_ADVERT_FLOOD, at)
        return sent

    def _last_advert(self, flood: bool) -> Optional[float]:
        """When the last advert of that kind went out. Before 2.15.0 none was
        stored, so the transmission log stands in (it doesn't say which kind,
        so any advert counts: an upgrade sends no extra flood)."""
        try:
            v = self.store.kv_get(KV_ADVERT_FLOOD if flood else KV_ADVERT_ANY)
            if v:
                return float(v)
            if self.store.kv_get(KV_ADVERT_ANY):
                return None                 # stored since 2.15.0: no flood yet
            return self.store.last_tx("advert")
        except (TypeError, ValueError, sqlite3.Error):
            return None

    async def _scheduled_advert(self, now: Optional[float] = None) -> bool:
        """Advertise when ``adverts.interval_h`` has passed since the last advert
        of that kind (at once when there never was one, so a new bot shows up).
        The time is stored, so restarting the bot never sends an extra one. Not
        while the bot is off, and not past the airtime budget."""
        a = self.cfg.get("adverts") or {}
        mode = a.get("mode")
        if mode not in ("zero_hop", "flood") or not self.active \
                or not self.client.is_connected():
            return False
        now = time.time() if now is None else now
        if now < self._advert_retry_at:
            return False
        flood = mode == "flood"
        last = self._last_advert(flood)
        interval = float(a.get("interval_h") or 24) * 3600
        if last is not None and last > now + interval:
            last = None                     # stored while the clock was far ahead
        if last is not None and now - last < interval:
            return False
        air = airtime.airtime_ms(self._advert_bytes(), self.node.get("radio"), self._preamble())
        need = UNKNOWN_AIRTIME_S if air is None else air / 1000.0
        if self.etiquette.used(now) + need > self.etiquette.budget():
            return False                         # over the airtime budget: next minute
        sent = await self._send_advert(flood, "scheduled", now)
        if not sent:
            self._advert_retry_at = now + ADVERT_RETRY_S
        return sent

    async def _advert_loop(self) -> None:
        while not await self._sleep(ADVERT_CHECK_S):
            try:
                await self._scheduled_advert()
            except Exception as exc:
                logger.warning("scheduled advert: %s", exc)

    async def _status_loop(self) -> None:
        while not await self._sleep(60.0):
            with contextlib.suppress(Exception):
                self._refresh_share()           # peers' statuses age out
                await self._send_status()

    def _congestion(self) -> Tuple[float, float]:
        """(budget factor, channel utilization) for the etiquette."""
        now = time.monotonic()
        return (self.channel_load.factor(self.etiquette.floor(), now),
                self.channel_load.utilization(now))

    def _refresh_share(self) -> None:
        """This bot's part of the airtime budget nearby OpenBots share."""
        e = self.etiquette
        try:
            e.set_agreed(self.peers.agreed(e.mesh_bot_airtime_s_per_hour, e.congestion_floor))
            mesh = e.mesh_s()
            e.set_share(self.peers.share(mesh) if mesh > 0 else None)
        except Exception as exc:
            logger.warning("shared airtime budget: %s", exc)
            e.set_agreed(None)
            e.set_share(None)

    def _budget_reason(self) -> str:
        """Why the airtime budget is below the configured cap, or ''."""
        e = self.etiquette
        factor, util = e.congestion_now()
        why = []
        if factor < 1.0:
            floor_voted = e.agreed is not None and e.agreed.voters > 1 \
                and e.floor() != e.congestion_floor
            why.append("the mesh is %d%% busy" % round(util * 100)
                       + (" (busy-mesh floor %d%%, the median of %d OpenBots' settings)"
                          % (round(e.floor() * 100), e.agreed.voters) if floor_voted else ""))
        fair, s, mesh = e.fair_share(), e.share, e.mesh_s()
        if fair is not None:
            peers = s.peers if s is not None else 0
            allowed = max(fair, s.borrowable_s) if peers else mesh
            if allowed < e.tx_airtime_s_per_hour:
                voted = e.agreed is not None and e.agreed.voters > 1 \
                    and mesh != e.mesh_bot_airtime_s_per_hour
                why.append(("%d OpenBots share %g s" % (peers + 1, mesh) if peers
                            else "the shared budget is %g s" % mesh)
                           + (" (the median of %d OpenBots' settings)" % e.agreed.voters
                              if voted else ""))
        return ", ".join(why)

    async def _on_channel_data(self, idx: int, data_type: int, payload: bytes, snr: float,
                               path_len: int) -> None:
        """Another OpenBot's signed status on #openbot (mesh/beacon.py)."""
        if data_type != beacon.DATA_TYPE or idx != self._openbot_slot():
            return
        st = beacon.decode(payload)
        if st is None:
            logger.info("#openbot: a status that does not verify; ignored")
            return
        if not self.peers.accept(st, self.node.get("pubkey")):
            return
        name = self.store.node_name(st["pubkey"]) or st["pubkey"][:8]
        hops = 0 if path_len in (0, 0xFF) else path_len & 0x3F
        self.peers.update(st, name, hops)
        self.etiquette.set_load(self.peers.load())
        self._refresh_share()
        self.log_activity("info", channel=openbots.CHANNEL, sender=name,
                          detail="OpenBot %s status (verified)" % st["version"])
        self._peer_version_notice(name, st["version"])
        self._dirty.set()

    def _peer_version_notice(self, name: str, version: str) -> None:
        """Tell the operator, once per version, that a neighbour runs a newer OpenBot."""
        if not newer(version, __version__):
            return
        # ... and not one already told, or waiting to be told once quiet hours end
        seen = [self.notify_state.get("peer_version")] + [
            (h.get("meta") or {}).get("peer_version") for h in self.notifier.held
            if h["notice"] == "update_nearby"]
        if any(v and not newer(version, v) for v in seen):
            return
        out = self.notify("update_nearby", key="peer:" + version, version=version,
                          name=name, running=__version__, meta={"peer_version": version})
        if out.get("sent"):
            self.notify_state["peer_version"] = version
            with contextlib.suppress(OSError):
                atomic_write_json(self.notify_state_path, self.notify_state)

    # ----------------------------------------------------------- backups ---

    def _backup_config(self, reason: str = "", force: bool = False) -> None:
        """A copy of config.json as saved, for roll-back (backups.py)."""
        try:
            if not hasattr(self, "backups"):
                self.backups = Backups(self.data_dir)
            if self.backups.save(read_json(self.config_path), __version__, reason=reason,
                                 force=force):
                logger.info("config backed up%s", " (%s)" % reason if reason else "")
        except Exception as exc:
            logger.error("config backup failed: %s", exc)

    # ------------------------------------------------------------ on/off ---

    @property
    def active(self) -> bool:
        """Turned on (``active``): when off the bot listens but sends nothing."""
        return self.cfg.get("active", True) is not False

    def _turn_off(self) -> None:
        """Cancel everything queued or waiting to go out."""
        n = self.tx.cancel(lambda j: True, "turned off")
        n += len(self.notifier.held)            # held for quiet hours: cancelled too
        self.notifier.held = []
        self._save_held()
        waiting = list(self._nudges_waiting)
        for task in waiting:
            task.cancel()
        logger.info("turned off: %d queued message(s) and %d waiting reply(ies) cancelled",
                    n, len(waiting))
        self.log_activity("info", detail="turned off; %d queued and %d waiting cancelled"
                          % (n, len(waiting)))

    # --------------------------------------------------- channel discovery --

    def _configure_discovery(self) -> None:
        d = self.cfg.get("discovery") or {}
        self.discovery.configure(enabled=d.get("enabled", True) is not False,
                                 names=d.get("names") or [],
                                 regions=self.cfg.get("regions") or [])

    def _sync_known_channels(self) -> None:
        """Tell discovery the bot's own slots and their keys, when they change."""
        sig = (tuple(sorted((i, str(s.get("name") or "")) for i, s in self.slots.items())),
               tuple(sorted(self.channel_secrets.items())))
        if sig == self._known_sig:
            return
        self._known_sig = sig
        known = {}
        for idx, slot in self.slots.items():
            secret = self._secret_for(idx)
            name = str(slot.get("name") or "")
            if secret and name:
                known[name] = secret
        public = None
        with contextlib.suppress(Exception):
            public = _public_secret()
        self.discovery.set_known(known, public=public)

    def _announce_channels(self) -> None:
        """Tell the operator about channels discovery just confirmed (once each)."""
        try:
            new = self.discovery.take_new()
        except Exception as exc:
            logger.error("channel discovery notices failed: %s", exc, exc_info=True)
            return
        for name, source, by in new:
            if source == "onair":
                why = "suggested by %s" % by if by else "suggested on air"
            else:
                why = CHANNEL_SOURCES.get(source, source)
            logger.info("channel discovered: %s (%s)", name, why)
            self.log_activity("channel", channel=name, detail=why)
            self.notify("channel_found", key=name, channel=name, why=why)

    def _cs_names_client(self) -> Any:
        d = self.cfg.get("discovery") or {}
        if not self.discovery.enabled or d.get("corescope") is False:
            return None
        return self.engine.corescope

    async def refresh_channel_names(self, force: bool = True) -> Optional[Dict[str, Any]]:
        """Fetch CoreScope's channel names and try each. ``{"names": n,
        "listed": newly listed}``, None when not due (``force`` False).
        Raises ValueError when off or the fetch fails (empty counts as failed:
        CoreScope answers empty while loading)."""
        cs = self._cs_names_client()
        if cs is None:
            raise ValueError("channel discovery or its CoreScope names are off, or CoreScope is")
        now = time.time()
        at = self.cs_names.get("attempt_at")
        wait = CS_NAMES_RETRY_S if self.cs_names.get("error") else CS_NAMES_EVERY_S
        if not force and at is not None and 0 <= now - at < wait:
            return None
        self.cs_names["attempt_at"] = now
        try:
            rows = await asyncio.to_thread(cs.channels)
        except Exception as exc:
            self.cs_names.update(error=str(exc) or type(exc).__name__)
            logger.warning("CoreScope channel names failed: %s", exc)
            self._dirty.set()
            raise ValueError("CoreScope channel names failed: %s" % exc) from exc
        names = [r["name"] for r in rows]
        self.discovery.set_remote(rows, now)
        listed = await asyncio.to_thread(self.discovery.suggest_many, names, "corescope")
        self.cs_names.update(fetched_at=now, error=None, names=len(names))
        logger.info("CoreScope knows %d channel names; %d newly listed", len(names), listed)
        self._announce_channels()
        self._dirty.set()
        return {"names": len(names), "listed": listed}

    async def _discovery_loop(self) -> None:
        while not self._stop.is_set():
            if self._cs_names_client() is not None:
                try:
                    await self.refresh_channel_names(force=False)
                except ValueError:
                    pass                    # logged and recorded
                except Exception as exc:
                    logger.error("CoreScope channel names failed: %s", exc, exc_info=True)
            if await self._sleep(CS_REGIONS_TICK_S):
                return

    def _reply_job(self, req: Request, cid: str, text: str, delay_s: float = 0.0,
                   kind: str = "reply") -> TxJob:
        """A frame answering ``req``: back where it came from, in its region."""
        return TxJob(
            text=text,
            channel_idx=None if req.is_dm else req.channel_idx,
            dm_prefix=req.sender_prefix if req.is_dm else None,
            scope=None if req.is_dm else self.engine.reply_scope(req.region),
            label="%s:%s" % (cid, req.region),
            kind=kind,
            not_before=time.monotonic() + delay_s,
        )

    def _record_usage(self, usage: Dict[str, Any], outcome: str, reason: Optional[str]) -> None:
        try:
            self.store.record_usage(outcome=outcome, reason=reason, **usage)
        except Exception as exc:
            logger.error("could not record usage: %s", exc, exc_info=True)

    def _is_me(self, sender: str) -> bool:
        me = (self.node.get("name") or "").strip().lower()
        return bool(me) and sender.strip().lower() == me

    def _secret_for(self, idx: Optional[int]) -> Optional[bytes]:
        if idx is None:
            return None
        if idx in self.channel_secrets:
            return self.channel_secrets[idx]
        name = (self.slots.get(idx) or {}).get("name") or ""
        if name.startswith("#"):
            with contextlib.suppress(ValueError):
                return hashtag_secret(name)
        if idx == 0 and name.lower() in ("", "public"):
            with contextlib.suppress(Exception):
                return _public_secret()
        return None

    def _verify_unscoped(self, msg: Message, frame) -> bool:
        """The frame is a plain flood that decrypts, with this slot's key, to
        exactly this message: the evidence a nudge needs. The structural match
        the correlator makes is good enough to count traffic, not to tell
        someone their message had no region."""
        if frame is None or msg.channel_idx is None:
            return False
        if frame_scope(frame.hdr, self.region_keys) != REGION_UNSCOPED:
            return False
        secret = self._secret_for(msg.channel_idx)
        if secret is None:
            if msg.channel_idx not in self._keyless_warned:
                self._keyless_warned.add(msg.channel_idx)
                logger.warning("unscoped replies on slot %s need its key: list the channel "
                               "under channels with its secret", msg.channel_idx)
                self.log_activity("error", detail="unscoped replies on slot %s need the "
                                  "channel's key; add it under Channel slots" % msg.channel_idx)
            return False
        plain = group_text_plain(secret, frame.hdr.get("payload") or b"")
        return plain is not None and plain[0] == msg.timestamp \
            and plain[1].strip() == msg.text.strip()

    async def _maybe_nudge(self, req: Request) -> None:
        if not req.unscoped_verified or not self.active:
            return
        if len(self._nudges_waiting) >= MAX_NUDGES_WAITING:
            logger.info("unscoped reply to %s dropped: %d already waiting", req.sender,
                        MAX_NUDGES_WAITING)
            return
        task = asyncio.ensure_future(self._nudge_later(req))
        self._nudges_waiting.add(task)
        task.add_done_callback(self._nudges_waiting.discard)

    async def _nudge_later(self, req: Request) -> None:
        """Reply to an unscoped sender once copies of the packet have settled,
        unless a copy that carried a region was heard after all."""
        if await self._sleep(self.nudge_settle_s):
            return
        if req.packet_hash and req.packet_hash in self._scoped_seen:
            logger.info("no unscoped reply to %s: a copy of %s carried a region",
                        req.sender, req.packet_hash)
            return
        self._note_budget()
        try:
            rule, text, row = await asyncio.to_thread(self.engine.nudge, req)
        except Exception as exc:
            logger.error("unscoped reply failed: %s", exc, exc_info=True)
            return
        if rule is None:
            return
        if not self._put_text(TxJob(text=text, channel_idx=req.channel_idx,
                                    scope=self.scope_for(str(rule.get("region") or "")),
                                    label="nudge:%s" % req.channel, kind="nudge")):
            self.store.drop_nudge(row)      # not sent, so it does not count
            return
        self.log_activity("nudge", channel=req.channel, region=req.region,
                          sender=req.sender, text=text)

    def _request_from(self, msg: Message) -> Optional[Request]:
        frame = self.correlator.claim(msg)
        # When the radio heard it: the frame's receive time (monotonic) moved
        # onto the wall clock, or now when the frame could not be matched.
        heard_at = time.time()
        if frame is not None:
            heard_at -= max(0.0, time.monotonic() - frame.t)
        hops_n = 0 if msg.path_len in (0, 0xFF) else msg.path_len & 0x3F
        hops: List[str] = []
        hash_size = None
        if frame is not None:
            hash_size = frame.hash_size
            if frame.path:
                with contextlib.suppress(ValueError):
                    hops = split_chain(frame.path.hex(), len(frame.path) // frame.hash_size)
        region = region_of(frame, self.region_keys)
        snr = msg.snr if msg.snr else (frame.snr if frame else None)
        rssi = frame.rssi if frame else None
        if msg.channel_idx is None:
            sender = self._contacts.get(bytes(msg.sender_prefix[:6]))
            if not sender:
                sender = msg.sender_prefix.hex()[:8]
            return Request(sender=sender, text=msg.text.strip(), channel=DM, region=region,
                           hops_n=hops_n, hops=hops, hash_size=hash_size, snr=snr, rssi=rssi,
                           ts=msg.timestamp, sender_prefix=bytes(msg.sender_prefix[:6]),
                           packet_hash=frame.hash if frame else None, heard_at=heard_at,
                           scope=frame_scope(frame.hdr if frame else None, self.region_keys))
        sender, body = split_sender(msg.text)
        if not sender:
            return None
        slot = self.slots.get(msg.channel_idx)
        channel = slot["name"] if slot else str(msg.channel_idx)
        if msg.channel_idx == 0 and not slot:
            channel = "Public"
        scope = frame_scope(frame.hdr if frame else None, self.region_keys)
        verified = (scope == REGION_UNSCOPED and self.engine.nudge_rule(channel) is not None
                    and self._verify_unscoped(msg, frame))
        return Request(sender=sender, text=body, channel=channel, channel_idx=msg.channel_idx,
                       region=region, hops_n=hops_n, hops=hops, hash_size=hash_size, snr=snr,
                       rssi=rssi, ts=msg.timestamp, packet_hash=frame.hash if frame else None,
                       heard_at=heard_at, scope=scope, unscoped_verified=verified)

    # ---------------------------------------------------------- transmit ----

    async def _transmit(self, job: TxJob) -> bool:
        if not self.client.is_connected():
            return False
        if job.data is not None:
            return await self.client.send_channel_data(job.channel_idx, job.data_type, job.data)
        if job.dm_prefix is not None:
            return await self.client.send_text_message(job.dm_prefix, job.text)
        return await self.client.send_channel_message(job.channel_idx, job.text, scope=job.scope)

    def _on_tx_result(self, job: TxJob, ok: bool, why: str) -> None:
        yielded = not ok and why.startswith("answered by")
        capped = not ok and why == "airtime cap"
        # "heard": another OpenBot announced the same weather alert first
        cancelled = not ok and why in ("cancelled", "turned off", "heard")
        if job.group is not None:
            if not ok and not cancelled:        # all of a long reply or none of it
                self.tx.cancel(lambda j: j.group == job.group)
            elif ok and job.part and job.part[0] == 1:
                for j in self.tx.find(lambda j: j.group == job.group):
                    j.yield_to = None           # it has started answering: finish
        if ok and job.kind == "status":
            st = beacon.decode(job.data or b"")   # the votes this status carried
            self.peers.status_sent(votes=None if st is None or st["mesh_budget_s"] is None
                                   else openbots.votes_key(st["mesh_budget_s"], st["floor"]))
        if job.kind == "status":
            self._status_busy = False
        if job.kind == "alert":
            self._alert_result(job, ok, why)
        if job.usage is not None:
            self._record_usage(job.usage, "skipped" if yielded else "answered",
                               "yielded" if yielded else None)
        if cancelled:
            logger.debug("tx %s part %s cancelled", job.label, job.part)
        elif yielded:
            self.log_activity("skip", text=job.text, detail="%s: %s" % (job.label, why))
        elif capped:
            self.log_activity("error", text=job.text, detail="tx %s: %s" % (job.label, why))
            if job.kind != "notify":
                self.notify("airtime_cap", key="airtime", detail=self._cap_text())
        elif not ok:
            self.log_activity("error", text=job.text, detail="tx %s: %s" % (job.label, why))
            if job.kind != "notify":            # a failed notification never notifies
                now = time.time()
                self._tx_failures.append(now)
                if len(self._tx_failures) == TX_FAIL_N \
                        and now - self._tx_failures[0] <= TX_FAIL_WINDOW_S:
                    self.notify("tx_failing", key="tx", count=TX_FAIL_N,
                                minutes=int(TX_FAIL_WINDOW_S // 60), error=why)
        dm = job.dm_prefix is not None
        nbytes = self._job_bytes(job)
        channel = "dm" if dm else str((self.slots.get(job.channel_idx) or {}).get("name")
                                      or job.channel_idx)
        outcome = "sent" if ok else ("dropped" if why in ("queue full", "stale") or yielded
                                     or capped or cancelled else "failed")
        self._record_tx(job.kind, channel, nbytes, outcome)

    def _note_budget(self) -> None:
        """Give the engine the airtime budget in force, for {airtime} and {stats}.
        Call it on the event loop before anything renders a template: built-ins
        run on a worker thread and must not read the etiquette's state."""
        self.node["airtime_budget_s"] = self.etiquette.budget()

    def _budget_runtime(self) -> Dict[str, Any]:
        e = self.etiquette
        factor, util = e.congestion_now()
        fair = e.fair_share()
        return {"effective_budget_s": round(e.budget(), 1), "utilization": round(util, 3),
                "congestion_factor": round(factor, 3),
                "fair_share_s": None if fair is None else round(fair, 1),
                "peers_sharing": e.share.peers if fair is not None and e.share else 0,
                "mesh_in_force_s": e.mesh_s(), "floor_in_force": e.floor(),
                "voters": e.agreed.voters if e.agreed is not None else 0,
                "budget_reason": self._budget_reason()}

    def _cap_text(self) -> str:
        cap, budget = self.etiquette.tx_airtime_s_per_hour, self.etiquette.budget()
        if budget < cap - 0.05:
            why = self._budget_reason()
            return "Hit the hourly airtime cap (%.1f s of %g s%s); replies are being " \
                "dropped." % (budget, cap, "; " + why if why else "")
        return "Hit the hourly airtime cap (%g s); replies are being dropped." % cap

    def _preamble(self) -> int:
        return int((self.cfg.get("node") or {}).get("preamble_symbols")
                   or airtime.DEFAULT_PREAMBLE)

    def _record_tx(self, kind: str, channel: str, nbytes: int, outcome: str) -> None:
        air = airtime.airtime_ms(nbytes, self.node.get("radio"), self._preamble()) \
            if outcome == "sent" else None
        if outcome == "sent":
            self.etiquette.spend(None if air is None else air / 1000.0, time.time())
        try:
            self.store.record_tx(kind=kind, channel=channel, nbytes=nbytes, airtime_ms=air,
                                 outcome=outcome)
        except Exception as exc:
            logger.error("could not record a transmission: %s", exc)

    def _job_bytes(self, job: TxJob, text: Optional[str] = None) -> int:
        """The packet size of ``job`` (or of another part's ``text``)."""
        if job.data is not None and text is None:
            return airtime.data_packet_bytes(len(job.data), scoped=bool(job.scope))
        return airtime.text_packet_bytes(job.text if text is None else text,
                                         node_name=str(self.node.get("name") or ""),
                                         dm=job.dm_prefix is not None, scoped=bool(job.scope))

    def _job_airtime_s(self, job: TxJob) -> Optional[float]:
        """Estimated time on air for ``job``, None when the radio is not known."""
        total = 0.0
        sizes = [self._job_bytes(job)] + [self._job_bytes(job, t) for t in job.group_rest]
        for nbytes in sizes:                         # part 1 pays for the whole reply
            ms = airtime.airtime_ms(nbytes, self.node.get("radio"), self._preamble())
            if ms is None:
                return None
            total += ms / 1000.0
        return total

    def _load_budget(self) -> None:
        """The last hour's transmissions, so a restart doesn't reset the airtime budget."""
        now = time.time()
        try:
            rows = self.store.tx_rows(now - HOUR_S, now + 1)
        except Exception as exc:
            logger.error("could not read the last hour's transmissions: %s", exc)
            return
        self.etiquette.load_spent(
            (r["ts"], None if r["airtime_ms"] is None else r["airtime_ms"] / 1000.0)
            for r in rows if r["outcome"] == "sent")

    def resolve_channel(self, token: Any, loose: bool = True) -> Optional[int]:
        if isinstance(token, int) or (isinstance(token, str) and token.strip().isdigit()):
            idx = int(token)
            return idx if idx in self.slots or idx == 0 else None
        # The '#' matters: '#openbot' (hashtag key) and 'openbot' (a private
        # key) are different channels, and sending a private notice to the
        # public one leaks it. Exact name first, then without case, then the
        # loose match ('bot' for '#bot') only when it is unambiguous.
        tok = str(token or "").strip()
        names = sorted((idx, str(slot.get("name") or "").strip())
                       for idx, slot in self.slots.items())
        # ``loose=False`` (notifications) stops before the last: a destination
        # 'openbot' whose private slot is gone must not become '#openbot'.
        for same in (lambda n: n == tok, lambda n: n.lower() == tok.lower(),
                     lambda n: chan_norm(n) == chan_norm(tok))[:3 if loose else 2]:
            hits = [idx for idx, n in names if same(n)]
            if len(hits) == 1:
                return hits[0]
            if hits:
                return None             # several fit: never guess
        return None

    def scope_for(self, region: str) -> Optional[bytes]:
        """Scope for an announcement/alert/manual send: '' default, '*' unscoped."""
        region = (region or "").strip()
        if not region:
            return None
        if region == "*":
            return b""
        try:
            return region_key(region)
        except ValueError:
            return None

    def send_text(self, channel: Any, text: str, region: str = "", label: str = "",
                  kind: str = "send") -> bool:
        idx = self.resolve_channel(channel)
        if idx is None:
            self.log_activity("error", text=text, detail="no channel %r" % channel)
            return False
        return bool(self._put_text(TxJob(text=text, channel_idx=idx,
                                         scope=self.scope_for(region),
                                         label=label or "send", kind=kind)))

    # ------------------------------------------------------ weather alerts --

    def _alerts_cfg(self) -> Dict[str, Any]:
        return (self.cfg.get("weather") or {}).get("alerts") or {}

    def _alerts_configured(self, a: Optional[Dict[str, Any]] = None) -> bool:
        a = self._alerts_cfg() if a is None else a
        return bool(a.get("enabled")) and bool(str(a.get("channel") or "").strip()) \
            and bool(a.get("zones"))

    def _alerts_tz(self) -> str:
        return str((self.cfg.get("node") or {}).get("timezone") or "UTC")

    def _alerts_server_now(self) -> float:
        """The NWS clock, as far as the last check could tell."""
        return time.time() - (self.alerts_skew_s or 0.0)

    @staticmethod
    def _alerts_sig(a: Dict[str, Any]) -> str:
        """What the announced set depends on: a change starts again from a baseline."""
        return json.dumps([sorted(str(z.get("code")) for z in a.get("zones") or []),
                           sorted(str(s) for s in a.get("severities") or []),
                           str(a.get("channel") or "")]
                          + ([sorted(str(e) for e in a["events"])] if a.get("events") else []))

    @staticmethod
    def _alerts_observe_args(a: Dict[str, Any]) -> Tuple[Dict[str, str], set, set]:
        """Zones, severities and the event allowlist (empty: severities decide)."""
        zones = {str(z["code"]): str(z.get("name") or z["code"]) for z in a.get("zones") or []}
        return zones, set(a.get("severities") or ()), set(a.get("events") or ())

    def _load_alert_book(self) -> wx_alerts.AlertBook:
        """The book from the last run. A chain that was waiting to go out then has
        lost its queued job: it is recorded as not sent, never sent late. With no
        readable book the first poll is a baseline (``_alert_book_lost``)."""
        try:
            raw = self.store.kv_get(ALERT_BOOK_KEY)
            data = json.loads(raw) if raw else None
            if not isinstance(data, dict):
                self._alert_book_lost = True
                if raw:
                    logger.error("weather alert book unreadable, starting empty")
                return wx_alerts.AlertBook()
            book = wx_alerts.AlertBook.from_json(data)
        except Exception as exc:
            logger.error("weather alert book unreadable, starting empty: %s", exc)
            self._alert_book_lost = True
            return wx_alerts.AlertBook()
        lost = [c.key for c in book.chains() if c.state == "pending"]
        for key in lost:
            book.mark(key, "skipped", "restart")
        if lost:
            logger.info("%d weather alert(s) were waiting to go out at the last stop; "
                        "not sent", len(lost))
            with contextlib.suppress(Exception):
                self.store.kv_set(ALERT_BOOK_KEY, json.dumps(book.to_json()))
        return book

    def _save_alert_book(self) -> None:
        with self._book_lock:
            data = self.alert_book.to_json()
        try:
            self.store.kv_set(ALERT_BOOK_KEY, json.dumps(data))
        except Exception as exc:
            logger.error("could not save the weather alert book: %s", exc)
        self._dirty.set()

    def _alerts_sent_last_hour(self, now: Optional[float] = None) -> int:
        now = time.time() if now is None else now
        try:
            rows = self.store.tx_rows(now - HOUR_S, now + 1)
        except Exception as exc:
            logger.error("could not read the last hour's transmissions: %s", exc)
            return 0
        return sum(1 for r in rows if r["kind"] == "alert" and r["outcome"] == "sent")

    def _alerts_poll_due(self, now: Optional[float] = None) -> bool:
        """``now`` is the wall clock: polls fall on its ALERTS_EVERY_S boundaries,
        so bots that hear each other poll at about the same moment and the
        per-bot delay decides which one sends."""
        if not self._alerts_configured() or self._alerts_polling:
            return False
        if self.alerts_polled is None or self.alerts_next_at is None:
            return True
        now = time.time() if now is None else now
        # further off than any wait: the clock was set back
        return now >= self.alerts_next_at or self.alerts_next_at - now > ALERTS_RETRY_S

    def _alerts_wait(self, now: Optional[float] = None) -> float:
        """How long the loop sleeps: until the next poll is due, at most a tick."""
        if self.alerts_next_at is None or not self._alerts_configured():
            return ALERTS_TICK_S
        now = time.time() if now is None else now
        return max(1.0, min(ALERTS_TICK_S, self.alerts_next_at - now))

    async def _alerts_loop(self) -> None:
        while not self._stop.is_set():
            try:
                if self._alerts_poll_due():
                    await self.poll_alerts()
            except Exception as exc:
                logger.error("weather alert check failed: %s", exc, exc_info=True)
            if await self._sleep(self._alerts_wait()):
                return

    def _alerts_baseline(self, sig: str) -> bool:
        """The next poll records what is active without announcing it: no
        readable book at the start, or the zones, severities or channel changed."""
        return self._alert_book_lost or self.store.kv_get(ALERT_SIG_KEY) != sig

    async def poll_alerts(self) -> bool:
        """Fetch the active alerts for the configured zones, record them and queue
        the ones due. One at a time; False when one is already running or it failed."""
        if self._alerts_polling:
            return False
        self._alerts_polling = True
        try:
            return await self._poll_alerts()
        finally:
            self._alerts_polling = False

    async def _poll_alerts(self) -> bool:
        a = self._alerts_cfg()
        codes = [str(z["code"]) for z in a.get("zones") or []]
        self.alerts_polled = time.monotonic()
        self.alerts_checked_at = time.time()
        self.alerts_next_at = self.alerts_checked_at + ALERTS_RETRY_S     # unless it works
        try:
            fetched = await asyncio.to_thread(self.nws.active, codes)
        except Exception as exc:
            # the class only: no detail, which for some requests could hold coordinates
            self.alerts_error = str(exc)[:120] or type(exc).__name__   # never a body or coordinates
            self.alerts_fail_n += 1
            if isinstance(exc, NWSError):
                logger.warning("NOAA alerts check failed (%d in a row)", self.alerts_fail_n)
            else:
                logger.error("NOAA alerts check failed: %s", exc, exc_info=True)
            if self.alerts_fail_n >= ALERTS_FAIL_N:
                self.notify("alerts_failing", key="alerts-fail", count=self.alerts_fail_n)
            self._dirty.set()
            return False
        now = time.time()
        self.alerts_next_at = (math.floor(now / ALERTS_EVERY_S) + 1) * ALERTS_EVERY_S
        server_now = fetched.server_time
        self.alerts_skew_s = round(now - server_now, 1)
        if abs(now - server_now) > ALERTS_SKEW_S:
            self.notify("alerts_clock", key="alerts-clock",
                        seconds="%d" % abs(now - server_now),
                        direction="ahead of" if now > server_now else "behind")
        sig = self._alerts_sig(a)
        baseline = self._alerts_baseline(sig)
        zones, severities, events = self._alerts_observe_args(a)
        with self._book_lock:
            due = self.alert_book.observe(fetched.alerts, zones, severities, server_now,
                                          baseline, events)
            self.alert_book.prune(server_now)
            # queued, but ended (no longer listed, or cancelled) or gone from the book
            done = [(k, j) for k, j in self.alerts_queued.items()
                    if (self.alert_book.get(k) is None
                        or self.alert_book.get(k).state != "pending")]
        for key, job in done:
            self.alerts_queued.pop(key, None)
            self.tx.cancel(lambda j, job=job: j is job, "ended")
            logger.info("weather alert %s: no longer active; not sent", job.label)
            self.log_activity("skip", detail="%s: no longer active" % job.label)
        self.store.kv_set(ALERT_SIG_KEY, sig)
        self._alert_book_lost = False
        self.alerts_ok_at, self.alerts_error, self.alerts_fail_n = now, None, 0
        if baseline:
            logger.info("NOAA alerts: baseline taken (%d active); nothing announced",
                        len(self.alert_book))
        if fetched.dropped:
            logger.info("NOAA alerts: %d feature(s) not usable", fetched.dropped)
        sent = self._alerts_sent_last_hour(now)
        for chain in due:
            self._queue_alert(chain, a, sent, server_now)
        self._save_alert_book()
        return True

    def _alerts_reconfigured(self) -> None:
        """After a config reload: queued alerts are cancelled when alerts are no
        longer set up, or their channel now resolves to another slot."""
        if not self.alerts_queued:
            return
        a = self._alerts_cfg()
        idx = self.resolve_channel(str(a.get("channel") or "")) \
            if self._alerts_configured(a) else None
        gone = [(k, j) for k, j in self.alerts_queued.items()
                if idx is None or j.channel_idx != idx]
        if not gone:
            return
        with self._book_lock:
            for key, _ in gone:
                chain = self.alert_book.get(key)
                if chain is not None and chain.state == "pending":
                    self.alert_book.mark(key, "skipped", "config")
        for key, job in gone:
            self.alerts_queued.pop(key, None)
            self.tx.cancel(lambda j, job=job: j is job, "config")
            logger.info("weather alert %s not sent: the alerts settings changed", job.label)
            self.log_activity("skip", detail="%s: config" % job.label)
        self._save_alert_book()

    def _skip_alert(self, chain: wx_alerts.Chain, reason: str) -> None:
        with self._book_lock:
            self.alert_book.mark(chain.key, "skipped", reason)
        logger.info("weather alert [%s] %s not sent: %s", chain.code, chain.event, reason)
        self.log_activity("skip", detail="alert [%s] %s: %s" % (chain.code, chain.event, reason))
        self._alert_not_sent(chain, reason)

    def _alert_not_sent(self, chain: wx_alerts.Chain, reason: str) -> None:
        if chain.severity in ("Extreme", "Severe"):
            # event and area only: both from allowlists, never other NWS text
            self.notify("alert_unsent", key="alerts-dropped", event=chain.event,
                        area=chain.area, reason=reason)

    def _queue_alert(self, chain: wx_alerts.Chain, a: Dict[str, Any], sent_last_hour: int,
                     server_now: float) -> None:
        """One packet on the alerts channel after a per-bot delay, or the reason why not."""
        # queued alerts count too: they go out within the minute
        used = sent_last_hour + len(self.alerts_queued)
        if not wx_alerts.cap_allows(chain.severity, used, int(a.get("max_per_hour") or 4)):
            return self._skip_alert(chain, "cap")
        if not self.active:
            return self._skip_alert(chain, "off")
        idx = self.resolve_channel(str(a.get("channel") or ""))
        if idx is None or not self._may_send(idx):
            return self._skip_alert(chain, "channel")
        scope = self.scope_for(str(a.get("region") or ""))
        packet = parts.settings(self.cfg.get("limits") or {})[0]
        room = parts.text_room(packet, node_name=str(self.node.get("name") or ""),
                               scoped=scope != b"")
        line = wx_alerts.format_line(chain.event, chain.area, chain.expires, self._alerts_tz(),
                                     chain.code, room, now=server_now)
        if line is None or len(self._split(line, dm=False, scope=scope)) != 1:
            return self._skip_alert(chain, "too long")
        digest = hashlib.sha256((str(self.node.get("pubkey") or "") + chain.code)
                                .encode("utf-8")).hexdigest()
        delay = 5 + int(digest, 16) % 31
        job = TxJob(text=line, channel_idx=idx, scope=scope, kind="alert",
                    label="alert:" + chain.code, not_before=time.monotonic() + delay)
        self.alerts_queued[chain.key] = job         # before: a refusal reports at once
        out = self._put_text(job)
        if len(out) > 1:
            self.tx.cancel(lambda j: j.group == out[0].group, "too long")
        elif not out:
            self.alerts_queued.pop(chain.key, None)
            current = self.alert_book.get(chain.key)
            if current is not None and current.state == "pending":   # nothing reported
                self._skip_alert(chain, "failed")
        else:
            logger.info("weather alert [%s] %s queued in %d s", chain.code, chain.event, delay)
            self.log_activity("announce", channel=str(a.get("channel")),
                              region=str(a.get("region") or ""), text=line,
                              detail="alert [%s], in %d s" % (chain.code, delay))

    def _alert_result(self, job: TxJob, ok: bool, why: str) -> None:
        """A queued alert went out or didn't: record it on its chain."""
        key = next((k for k, j in self.alerts_queued.items() if j is job), None)
        if key is None:
            code = job.label.partition(":")[2]
            with self._book_lock:
                key = next((c.key for c in self.alert_book.chains()
                            if c.code == code and c.state == "pending"), None)
        if key is None:
            return
        self.alerts_queued.pop(key, None)
        chain = self.alert_book.get(key)
        if chain is None or chain.state != "pending":
            return                                  # heard from another bot meanwhile
        if ok:
            with self._book_lock:
                self.alert_book.mark(key, "sent")
            logger.info("weather alert [%s] %s sent", chain.code, chain.event)
        elif why != "heard":
            reason = ALERT_REASONS.get(why, "failed")
            with self._book_lock:
                self.alert_book.mark(key, "skipped", reason)
            self._alert_not_sent(chain, reason)
        self._save_alert_book()

    def _alert_heard(self, req: Request) -> None:
        """Another OpenBot's alert line on the alerts channel: stand ours down."""
        text = req.text or ""
        if not text.startswith("WX: "):
            return
        a = self._alerts_cfg()
        channel = str(a.get("channel") or "").strip()
        if not channel or not channel_matches(channel, req.channel):
            return
        region = str(a.get("region") or "").strip()
        # "?": a frame not matched to its region, maybe ours; another known one is not
        if region and req.region != REGION_UNKNOWN and canonical_region(region) != req.region:
            return
        now, who = time.time(), (req.sender or "").strip().lower()
        is_peer = bool(who) and any(
            str(r.get("name") or "").strip().lower() == who
            and 0 <= now - float(r.get("last_seen") or 0) <= ALERTS_PEER_S
            for r in self.peers.rows())
        with self._book_lock:
            key = self.alert_book.heard(text, req.sender, is_peer,
                                        now=self._alerts_server_now())
            chain = self.alert_book.get(key) if key else None
        if chain is None:
            if is_peer:
                self._save_alert_book()             # the line is kept for later polls
            return
        self.tx.cancel(lambda j: j.kind == "alert" and j.label == "alert:" + chain.code,
                       "heard")
        self.alerts_queued.pop(chain.key, None)
        self._save_alert_book()
        self.log_activity("skip", channel=req.channel, region=req.region, sender=req.sender,
                          detail="alert [%s] %s: announced by %s" % (chain.code, chain.event,
                                                                     req.sender))

    def alerts_text(self) -> str:
        """The !alerts answer. Runs in the engine's thread: a list older than
        ALERTS_STALE_S is fetched again (at most once a minute, one at a time) into
        a copy of the book, so it never announces nor marks anything sent."""
        a = self._alerts_cfg()
        if not a.get("zones"):
            return "no weather alert areas are set up"
        now = time.time()
        if self.alerts_ok_at is None or now - self.alerts_ok_at > ALERTS_STALE_S:
            self._alerts_refresh_view(a)
        view = self._alerts_view
        if view is not None and (self.alerts_ok_at is None or view[2] > self.alerts_ok_at):
            book, server_now, ok_at = view
            server_now += now - ok_at
            chains = book.active(server_now)
        elif self.alerts_ok_at is None:
            ok_at, chains = None, []            # never checked this run: "unavailable"
        else:
            ok_at = self.alerts_ok_at
            with self._book_lock:
                chains = self.alert_book.active(self._alerts_server_now())
        _, severities, events = self._alerts_observe_args(a)
        return wx_alerts.summary(chains, ok_at, now, self._alerts_tz(), len(a["zones"]),
                                 severities=severities, events=events)

    def _alerts_refresh_view(self, a: Dict[str, Any]) -> None:
        if not self._alerts_sync_lock.acquire(blocking=False):
            return
        try:
            mono = time.monotonic()
            if self._alerts_sync_at is not None and mono - self._alerts_sync_at < \
                    ALERTS_SYNC_EVERY_S:
                return
            self._alerts_sync_at = mono
            try:
                fetched = self.nws.active([str(z["code"]) for z in a["zones"]])
            except Exception as exc:
                logger.warning("!alerts refresh failed (%s)", type(exc).__name__)
                return
            baseline = self._alerts_baseline(self._alerts_sig(a))
            zones, severities, events = self._alerts_observe_args(a)
            with self._book_lock:
                book = wx_alerts.AlertBook.from_json(self.alert_book.to_json())
            book.observe(fetched.alerts, zones, severities, fetched.server_time, baseline, events)
            self._alerts_view = (book, fetched.server_time, time.time())
        finally:
            self._alerts_sync_lock.release()

    @staticmethod
    def _chain_runtime(c: wx_alerts.Chain) -> Dict[str, Any]:
        return {"code": c.code, "event": c.event, "severity": c.severity, "area": c.area,
                "expires": int(c.expires), "state": c.state, "reason": c.reason,
                "heard_from": c.heard_from}

    def _alerts_runtime(self) -> Dict[str, Any]:
        a = self._alerts_cfg()
        with self._book_lock:
            active = [self._chain_runtime(c)
                      for c in self.alert_book.active(self._alerts_server_now())]

        def when(v: Optional[float]) -> Optional[int]:
            return None if v is None else int(v)

        return {"enabled": bool(a.get("enabled")), "configured": self._alerts_configured(a),
                "checked_at": when(self.alerts_checked_at), "ok_at": when(self.alerts_ok_at),
                "error": self.alerts_error, "clock_skew_s": self.alerts_skew_s,
                "zones": len(a.get("zones") or []),
                "sent_last_hour": self._alerts_sent_last_hour(),
                "max_per_hour": int(a.get("max_per_hour") or 4), "active": active,
                "suggestions": copy.deepcopy(self.alert_suggestions),
                "suggest_job": dict(self.alert_suggest_job)}

    async def alerts_check(self) -> Dict[str, Any]:
        """The page's "Check now": what is active and what would be announced.
        Sends nothing and leaves the book as it was."""
        a = self._alerts_cfg()
        if not a.get("zones"):
            raise ValueError("no weather alert areas are set up")
        mono = time.monotonic()
        if self._alerts_check_at is not None and mono - self._alerts_check_at < \
                ALERTS_CHECK_EVERY_S:
            raise ValueError("checked under %d s ago; try again shortly"
                             % ALERTS_CHECK_EVERY_S)
        self._alerts_check_at = mono
        try:
            fetched = await asyncio.to_thread(self.nws.active,
                                              [str(z["code"]) for z in a["zones"]])
        except Exception as exc:
            raise ValueError("could not reach the National Weather Service (%s)"
                             % type(exc).__name__) from None
        zones, severities, events = self._alerts_observe_args(a)
        with self._book_lock:
            book = wx_alerts.AlertBook.from_json(self.alert_book.to_json())
        due = book.observe(fetched.alerts, zones, severities, fetched.server_time, False, events)
        return {"active": [self._chain_runtime(c) for c in book.active(fetched.server_time)],
                "would_announce": [c.code for c in due]}

    async def alert_zone(self, code: Any) -> Dict[str, Any]:
        code = str(code or "").strip().upper()
        if not UGC_RE.fullmatch(code):
            raise ValueError("not a zone code (like TXC491 or TXZ192)")
        try:
            zone = await asyncio.to_thread(self.nws.zone, code)
        except Exception as exc:
            raise ValueError("could not reach the National Weather Service (%s)"
                             % type(exc).__name__) from None
        if zone is None:
            raise ValueError("the National Weather Service has no zone %s" % code)
        return {"zone": dataclasses.asdict(zone)}

    def start_zone_suggestions(self) -> Dict[str, Any]:
        if self._suggest_task is not None and not self._suggest_task.done():
            raise ValueError("already looking up areas")
        self.alert_suggest_job = {"state": "running", "done": 0, "total": 0, "error": None}
        self._suggest_task = asyncio.ensure_future(self._suggest_zones())
        self._dirty.set()
        return {"started": True}

    def _load_zones_cache(self) -> Dict[str, Dict[str, Any]]:
        """data/nws_zones.json, checked: a bad file or entry is a miss."""
        try:
            if self.zones_cache_path.stat().st_size >= ZONES_CACHE_MAX_BYTES:
                return {}
            data = json.loads(self.zones_cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        cells = data.get("cells") if isinstance(data, dict) else None
        if not isinstance(cells, dict):
            return {}
        now, out = time.time(), {}
        for key, entry in cells.items():
            if not isinstance(key, str) or not isinstance(entry, dict):
                continue
            try:
                lat, lon = (float(x) for x in key.split(","))
            except ValueError:
                continue
            if not in_us(lat, lon) or "%.1f,%.1f" % cell(lat, lon) != key:
                continue
            at, zones = entry.get("at"), entry.get("zones")
            if not isinstance(at, (int, float)) or isinstance(at, bool) \
                    or not math.isfinite(at) or not 0 <= now - at <= ZONES_CACHE_S \
                    or not isinstance(zones, list):
                continue
            good = []
            for z in zones[:10]:
                if not isinstance(z, dict) or not isinstance(z.get("code"), str) \
                        or not UGC_RE.fullmatch(z["code"]):
                    continue
                code = z["code"]
                good.append({"code": code, "name": clean(z.get("name"), 60) or code,
                             "state": clean(z.get("state"), 2),
                             "kind": "county" if code[2] == "C" else "forecast"})
            out[key] = {"at": float(at), "zones": good}
        return out

    def _save_zones_cache(self, cells: Dict[str, Dict[str, Any]]) -> None:
        keep = dict(sorted(cells.items(), key=lambda kv: kv[1]["at"])[-ZONES_CACHE_CELLS:])
        try:
            atomic_write_json(self.zones_cache_path, {"cells": keep})
        except OSError as exc:
            logger.error("could not save the NWS zone cache: %s", exc)

    async def _suggest_zones(self) -> None:
        """Zones the mesh is in: the bot's own position and those nodes advertised
        in the last 30 days, by 0.1 degree cell, the busiest ZONE_CELLS_MAX cells."""
        job = self.alert_suggest_job
        try:
            a = self._alerts_cfg()
            now = time.time()
            own_cell = None
            pos = self.node.get("self_pos")
            if pos is None:                 # not connected yet: the configured position
                n = self.cfg.get("node") or {}
                if n.get("latitude") is not None and n.get("longitude") is not None:
                    with contextlib.suppress(TypeError, ValueError):
                        pos = (float(n["latitude"]), float(n["longitude"]))
            if a.get("include_own_position", True) and pos and in_us(*pos):
                own_cell = cell(*pos)
            rows = await asyncio.to_thread(self.store.positions_since, now - ZONES_CACHE_S,
                                           str(self.node.get("pubkey") or ""))
            counts: Counter = Counter(cell(lat, lon) for lat, lon in rows if in_us(lat, lon))
            ranked = [c for c, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]
            if own_cell is not None:
                ranked = [own_cell] + [c for c in ranked if c != own_cell]
            cells = ranked[:ZONE_CELLS_MAX]
            job["total"] = len(cells)
            self._dirty.set()
            cache = self._load_zones_cache()
            found: Dict[Tuple[float, float], List[Dict[str, Any]]] = {}
            try:
                for c in cells:
                    key = "%.1f,%.1f" % c
                    if key not in cache:
                        zones = await asyncio.to_thread(self.nws.point_zones, *c)
                        cache[key] = {"at": time.time(),
                                      "zones": [dataclasses.asdict(z) for z in zones]}
                    found[c] = cache[key]["zones"]
                    job["done"] += 1
                    self._dirty.set()
            except Exception as exc:
                job["error"] = "NWS lookup failed (%s)" % type(exc).__name__
                logger.warning("NWS zone lookup failed (%s)", type(exc).__name__)
            self._save_zones_cache(cache)
            by_code: Dict[str, Dict[str, Any]] = {}
            for c, zones in found.items():
                for z in zones:
                    s = by_code.setdefault(z["code"], {**z, "nodes": 0, "own": False})
                    s["nodes"] += counts.get(c, 0)
                    s["own"] = s["own"] or c == own_cell
            self.alert_suggestions = sorted(by_code.values(),
                                            key=lambda s: (not s["own"], -s["nodes"], s["code"]))
            job["state"] = "error" if job["error"] else "done"
        except Exception as exc:
            logger.error("zone suggestions failed: %s", exc, exc_info=True)
            job.update(state="error", error="failed (%s)" % type(exc).__name__)
        self._dirty.set()

    # ------------------------------------------------------- announcements --

    async def _announce(self, ann: Dict[str, Any]) -> bool:
        """Render in a worker thread (templates may call web services), then
        queue on the event loop: the TX queue and its callbacks, notifications
        among them, are not thread-safe."""
        self._note_budget()
        text = await asyncio.to_thread(
            render, str(ann.get("text") or ""), self.engine.context(), BUILTINS)
        if not text:
            return False
        ok = self.send_text(ann.get("channel"), text, ann.get("region") or "",
                            label="announce:%s" % ann.get("id"), kind="announce")
        if ok:
            self.log_activity("announce", channel=ann.get("channel"),
                              region=ann.get("region"), text=text, detail=ann.get("id"))
        return ok

    def _local_now(self) -> datetime:
        try:
            from zoneinfo import ZoneInfo

            return datetime.now(ZoneInfo((self.cfg.get("node") or {}).get("timezone") or "UTC"))
        except Exception:
            return datetime.now()

    async def _announce_loop(self) -> None:
        while not await self._sleep(ANNOUNCE_TICK_S):
            if not self.client.is_connected():
                continue
            now = self._local_now()
            minute = now.strftime("%Y%m%d%H%M")
            for ann in self.cfg.get("announcements") or []:
                if not ann.get("enabled", True):
                    continue
                try:
                    sched = Schedule.parse(str(ann.get("schedule")))
                    if sched.every_s:
                        due = self.store.claim("_ann:" + ann["id"], "*", sched.every_s)
                    else:
                        due = sched.matches(now) and self._ann_minute.get(ann["id"]) != minute
                        if due:
                            self._ann_minute[ann["id"]] = minute
                    if due:
                        await self._announce(ann)
                except Exception as exc:
                    logger.error("announcement %s failed: %s", ann.get("id"), exc)

    # ------------------------------------------------------ notifications --

    def notify(self, notice: str, *, key: Optional[str] = None,
               meta: Optional[Dict[str, str]] = None, **fields: Any) -> Dict[str, Any]:
        """Tell the operator, if they asked for ``notice`` (engine/notify.py).
        ``fields`` fill its wording; ``key`` is what its repeat hold is per;
        ``meta`` is what to put in notify_state once a held copy is sent."""
        try:
            out = self.notifier.notify(notice, fields, key=key, on_air=self.active,
                                       meta=meta)
        except Exception as exc:
            logger.error("notification failed: %s", exc, exc_info=True)
            return {"sent": 0, "failed": [str(exc)]}
        text = out.get("text", "")
        if out["sent"]:
            self.log_activity("notify", text=text, detail=notice)
        elif out.get("why") == "hourly cap":
            logger.info("notification dropped (hourly cap): %s", text)
        if out.get("held"):
            self.log_activity("notify", text=text,
                              detail="%s: held until quiet hours end" % notice)
            self._save_held()
        for f in out["failed"]:
            self.log_activity("error", detail="notification to %s" % f)
        return out

    def _minute_of_day(self) -> int:
        now = self._local_now()
        return now.hour * 60 + now.minute

    def _save_held(self, force: bool = False) -> None:
        """Held notifications go to disk as they change, so a restart (an
        update, say) does not lose them."""
        held = [dict(h) for h in self.notifier.held]
        if held == (self.notify_state.get("held") or []) and not force:
            return
        self.notify_state["held"] = held
        try:
            atomic_write_json(self.notify_state_path, self.notify_state)
        except OSError as exc:
            logger.error("could not save notification state: %s", exc)

    def flush_held(self) -> None:
        """Send what quiet hours held back, once they are over, a few frames
        at a time and only while the radio can take them."""
        if not self.active or not self.client.is_connected():
            return
        # No more than the send queue will clear well inside a minute, after
        # what already waits in it: it sends tx_max_per_min a minute and drops
        # a frame that has waited 60 s.
        per_min = self.tx.max_per_min
        room = min(HELD_FRAMES_PER_TICK, max(1, per_min // 2)) - len(self.tx) \
            if per_min > 0 else 0
        if room <= 0:
            return
        try:
            done = self.notifier.flush(max_frames=room)
        except Exception as exc:
            logger.error("held notifications failed: %s", exc, exc_info=True)
            return
        told = False
        for h, out in done:
            if out["sent"]:
                self.log_activity("notify", text=h["text"],
                                  detail="%s: held, sent now" % h["notice"])
                for k in ("update_version", "peer_version"):
                    v, was = (h.get("meta") or {}).get(k), self.notify_state.get(k)
                    if v and (not was or newer(v, was)):    # told now; never backwards
                        self.notify_state[k] = v
                        told = True
            for f in out["failed"]:
                self.log_activity("error", detail="notification to %s" % f)
        self._save_held(force=told)
        if done:
            self._dirty.set()

    async def _notify_loop(self) -> None:
        while not await self._sleep(NOTIFY_TICK_S):
            self.flush_held()

    def _send_notify(self, target: Dict[str, Any], text: str) -> Optional[str]:
        if target.get("kind") == "webhook":      # off the air: sent even while turned off
            return self.webhooks.enqueue(target, text, str(target.get("event") or ""))
        if not self.active:
            return "the bot is turned off"
        if target.get("kind") == "dm":
            try:
                prefix = bytes.fromhex(str(target.get("pubkey") or ""))[:6]
            except ValueError:
                return "bad key"
            if len(prefix) < 6 or prefix not in self._contacts:
                return "not a contact of the companion (they need to advertise)"
            job = TxJob(text=text, dm_prefix=prefix, label="notify:dm", kind="notify")
        else:
            idx = self.resolve_channel(target.get("channel"), loose=False)
            if idx is None:
                return "no channel slot with exactly that name on the radio"
            job = TxJob(text=text, channel_idx=idx, kind="notify",
                        scope=self.scope_for(str(target.get("region") or "")),
                        label="notify:%s" % target.get("channel"))
        return None if self._put_text(job) else "send queue full"

    def _notify_started(self) -> None:
        if self._started_notified:
            return
        self._started_notified = True
        self.notify("started", version=__version__,
                    node=self.node.get("name") or "the companion")

    def _load_notify_state(self) -> Dict[str, Any]:
        try:
            data = json.loads(self.notify_state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _fetch_latest(self) -> Optional[Dict[str, str]]:
        # A plain User-Agent: the one for the weather services carries the
        # operator's contact, which GitHub has no need for.
        return latest_release(repository(self.data_dir),
                              user_agent="openhop-openbot/%s" % __version__)

    @property
    def auto_update(self) -> bool:
        return (self.cfg.get("updates") or {}).get("auto") is True

    def _update_due(self, now: Optional[float] = None) -> bool:
        """Only while the operator wants update notices or automatic updates:
        both off means no requests."""
        if not self.notifier.wants("update_available") and not self.auto_update:
            return False
        at = self.update_info.get("checked_at")
        if not isinstance(at, (int, float)):
            return True
        return (now or time.time()) - at >= (UPDATE_RETRY_S if self.update_info.get("error")
                                             else UPDATE_EVERY_S)

    def check_update(self, fetch: Optional[Any] = None) -> None:
        """Ask GitHub now and apply the answer (blocking; for tests)."""
        try:
            latest = (fetch or self._fetch_latest)()
        except GitHubError as exc:
            self._apply_update(None, str(exc))
            return
        self._apply_update(latest, None)

    def _apply_update(self, latest: Optional[Dict[str, str]], error: Optional[str]) -> None:
        info = self.update_info
        info["checked_at"] = int(time.time())
        info["error"] = error
        if error is not None:
            logger.warning("update check failed: %s", error)
            self._dirty.set()
            return
        info["latest"] = latest["version"] if latest else None
        info["url"] = latest.get("url") if latest else None
        info["available"] = bool(latest) and newer(latest["version"], __version__)
        self._dirty.set()
        if info["available"] and self._auto_update_due(latest):
            with contextlib.suppress(RuntimeError):         # no running loop (a test)
                asyncio.get_running_loop()
                self._start_update(latest)
        self._update_unsent = None
        if not info["available"] or self.notify_state.get("update_version") == info["latest"]:
            return
        if not self.client.is_connected():
            self._update_unsent = latest            # told once the companion is back
            return
        # Told once it is sent: a notice held for quiet hours carries the
        # version, and flush_held records it when that copy goes out. Held and
        # then discarded (the bot was turned off), it is found again here.
        out = self.notify("update_available", latest=info["latest"], running=__version__,
                          meta={"update_version": info["latest"]})
        if out["sent"]:
            self.notify_state["update_version"] = info["latest"]
            try:
                atomic_write_json(self.notify_state_path, self.notify_state)
            except OSError as exc:
                logger.error("could not save notification state: %s", exc)

    def _update_busy(self) -> bool:
        """An update is running, or has asked openHop to restart the bot (the old
        process still runs until then; at most UPDATE_RESTART_S)."""
        if self._update_task is not None and not self._update_task.done():
            return True
        st = self.update_info.get("auto_state") or {}
        return st.get("state") == "restarting" and \
            time.time() - float(st.get("at") or 0) < UPDATE_RESTART_S

    def _start_update(self, latest: Dict[str, Any], manual: bool = False) -> None:
        self._update_task = asyncio.ensure_future(self._auto_update(latest, manual=manual))

    def _auto_update_due(self, latest: Optional[Dict[str, Any]]) -> bool:
        """``updates.auto`` is on, nothing is updating, and this version wasn't tried in
        the last hour."""
        if not self.auto_update or not latest or self._update_busy():
            return False
        st = self.update_info.get("auto_state") or {}
        if st.get("version") != latest.get("version"):
            return True
        return st.get("state") == "failed" and time.time() - float(st.get("at") or 0) >= \
            UPDATE_RETRY_S

    async def _auto_update(self, latest: Dict[str, Any], manual: bool = False) -> None:
        """Download, verify (services/selfupdate.py), install, restart."""
        version = str(latest.get("version"))
        st = {"version": version, "state": "downloading", "error": None, "at": time.time()}
        self.update_info["auto_state"] = st
        self._dirty.set()
        try:
            path = await asyncio.to_thread(
                fetch_verified, latest, self.data_dir / "updates")
            self._backup_config("before update to %s" % version, force=True)
            st.update(state="installing", at=time.time())
            logger.info("automatic update: installing %s (SHA-256 verified)", path.name)
            self.log_activity("info", detail="updating to %s (SHA-256 verified)" % version)
            self._write_runtime()
            pm = PluginManager(manager_socket(self.data_dir))
            await asyncio.to_thread(pm.call, "install", wheel_path=str(path))
            st.update(state="restarting", at=time.time())
            self._write_runtime()
            self.notify("update_installed", version=version,
                        how="from the plugin page" if manual else "automatically")
            await asyncio.to_thread(pm.call, "restart", plugin_id=PLUGIN_ID)
        except (UpdateError, OSError) as exc:
            st.update(state="failed", error=str(exc), at=time.time())
            what = "Update" if manual else "Automatic update"
            logger.error("%s to %s failed: %s", what.lower(), version, exc)
            self.log_activity("error", detail="%s to %s failed: %s"
                              % (what.lower(), version, exc))
            self.notify("update_failed", key="autoupdate", what=what, version=version,
                        error=exc)
        self._dirty.set()

    async def _update_loop(self) -> None:
        if await self._sleep(UPDATE_FIRST_S):
            return
        while True:
            try:
                if self._update_unsent is not None and self.client.is_connected():
                    self._apply_update(self._update_unsent, None)
                elif self._update_due():
                    latest = await asyncio.to_thread(self._fetch_latest)
                    self._apply_update(latest, None)
            except GitHubError as exc:
                self._apply_update(None, str(exc))
            except Exception as exc:
                logger.error("update check failed: %s", exc, exc_info=True)
            if await self._sleep(UPDATE_TICK_S):
                return

    # ------------------------------------------------------- maintenance ----

    async def _maintenance_loop(self) -> None:
        while not await self._sleep(CONTACTS_INTERVAL_S):
            if self.client.is_connected():
                await self._refresh_contacts()
            with contextlib.suppress(Exception):
                self.store.prune()
            with contextlib.suppress(Exception):
                self.discovery.prune()

    # ----------------------------------------------------------- mailbox ----

    async def _config_loop(self) -> None:
        while not await self._sleep(CONFIG_POLL_S):
            try:
                if self._reload_config():
                    await self._run_mailbox()
            except Exception as exc:
                logger.error("config reload failed: %s", exc, exc_info=True)

    async def _run_mailbox(self) -> None:
        cmd = self.cfg.get("_cmd")
        if not isinstance(cmd, dict) or not cmd.get("id"):
            return
        cid = str(cmd["id"])
        if cid in self.mailbox_done:
            return
        self.mailbox_done.append(cid)
        # On disk before the action runs: a crash part-way must not run it again
        # (config.json keeps its `_cmd` until the page sends another).
        if not self._save_mailbox():
            self.mailbox_results[cid] = {"ok": False, "error": "could not record the command "
                                         "in mailbox.json (is the disk full?), so it was "
                                         "not run"}
            self._dirty.set()
            return
        try:
            result = await self.execute(str(cmd.get("action")), cmd.get("args") or {})
            self.mailbox_results[cid] = {"ok": True, **result}
        except Exception as exc:
            logger.warning("mailbox %s failed: %s", cmd.get("action"), exc)
            self.mailbox_results[cid] = {"ok": False, "error": str(exc)}
        while len(self.mailbox_results) > 20:
            self.mailbox_results.pop(next(iter(self.mailbox_results)))
        self._dirty.set()

    def _load_mailbox(self) -> Deque[str]:
        """The `_cmd` ids already run, so a restart does not run one again."""
        try:
            data = json.loads(self.mailbox_path.read_text(encoding="utf-8"))
            ids = data["processed"] if isinstance(data, dict) else None
        except FileNotFoundError:
            ids = []
        except (OSError, ValueError, KeyError) as exc:
            logger.warning("mailbox.json unreadable, starting with no processed ids: %s", exc)
            ids = []
        if not isinstance(ids, list):
            logger.warning("mailbox.json has no list of processed ids; starting with none")
            ids = []
        return deque((i for i in ids if isinstance(i, str) and i), maxlen=MAILBOX_KEEP)

    def _save_mailbox(self) -> bool:
        try:
            atomic_write_json(self.mailbox_path, {"processed": list(self.mailbox_done)},
                              durable=True)
            return True
        except Exception as exc:
            logger.error("mailbox.json write failed: %s", exc)
            return False

    async def execute(self, action: str, args: Dict[str, Any]) -> Dict[str, Any]:
        if action == "test":
            return await asyncio.to_thread(self.dry_run, args)
        if action == "update_check":
            try:
                latest = await asyncio.to_thread(self._fetch_latest)
            except GitHubError as exc:
                self._apply_update(None, str(exc))
                raise ValueError("could not reach GitHub: %s" % exc)
            self._apply_update(latest, None)
            return {"update": dict(self.update_info)}
        if action == "update_now":
            if self._update_busy():
                raise ValueError("an update is already running")
            try:
                latest = await asyncio.to_thread(self._fetch_latest)
            except GitHubError as exc:
                raise ValueError("could not reach GitHub: %s" % exc)
            info = self.update_info
            info["latest"] = latest["version"] if latest else None
            info["url"] = latest.get("url") if latest else None
            info["available"] = bool(latest) and newer(latest["version"], __version__)
            info["checked_at"] = int(time.time())
            info["error"] = None
            self._dirty.set()
            if not latest or not newer(latest["version"], __version__):
                raise ValueError("no newer release: the latest is %s, this bot runs %s"
                                 % (latest["version"] if latest else "unknown", __version__))
            want = str(args.get("version") or "").strip()
            if want and want != latest["version"]:
                raise ValueError("the latest release is %s, not %s" % (latest["version"], want))
            if self._update_busy():                 # another started during the fetch
                raise ValueError("an update is already running")
            # Its state now, so the page can tell this attempt from an earlier one.
            at = time.time()
            self.update_info["auto_state"] = {"version": str(latest["version"]),
                                              "state": "downloading", "error": None, "at": at}
            self._start_update(latest, manual=True)
            return {"started": True, "version": latest["version"], "at": at}
        if action == "usage":
            tz = (self.cfg.get("node") or {}).get("timezone") or "America/Chicago"
            window = parse_window(args, time.time(), tz)
            rows = await asyncio.to_thread(self.store.usage_rows, window["from"], window["to"])
            out = summarize(rows, window, tz, self.engine.commands())
            traffic = await asyncio.to_thread(self.store.traffic_rows, window["from"],
                                              window["to"])
            nudges = await asyncio.to_thread(self.store.nudge_rows, window["from"],
                                             window["to"])
            out["traffic"] = summarize_traffic(traffic, nudges, window, tz)
            sent = await asyncio.to_thread(self.store.tx_rows, window["from"], window["to"])
            out["airtime"] = summarize_airtime(sent, window, tz)
            return out
        if action == "advert":
            flood = args.get("flood", True)
            if not isinstance(flood, bool):
                flood = str(flood).strip().lower() in ("1", "true", "yes", "on")
            if not self.client.is_connected():
                raise RuntimeError("companion not connected")
            sent = await self._send_advert(flood)
            return {"sent": sent, "flood": flood}
        if action == "send":
            text = str(args.get("text") or "").strip()
            if not text:
                raise ValueError("empty text")
            if not self.active:
                raise ValueError("the bot is turned off; turn it on to send")
            if not self.send_text(args.get("channel"), text, args.get("region") or "",
                                  label="manual"):
                raise ValueError("not queued (unknown channel or queue full)")
            self.log_activity("tx", channel=str(args.get("channel")), text=text,
                              detail="manual send")
            return {"queued": True}
        if action == "announce_now":
            ann = next((a for a in self.cfg.get("announcements") or []
                        if a.get("id") == args.get("id")), None)
            if ann is None:
                raise ValueError("no announcement %r" % args.get("id"))
            return {"queued": await self._announce(ann)}
        if action == "clear_cooldowns":
            return {"cleared": self.store.clear_fires()}
        if action == "ban_test":
            name = str(args.get("name") or "").strip()
            if not name:
                raise ValueError("give a name to test")
            return {"name": name,
                    "banned": await asyncio.to_thread(self.engine.ban_reason, name)}
        if action == "nodes":
            desc = args.get("desc")
            page = await asyncio.to_thread(
                self.store.search_nodes, str(args.get("q") or ""), str(args.get("type") or ""),
                str(args.get("sort") or "last"), int(args.get("offset") or 0),
                int(args.get("limit") or 100), desc if isinstance(desc, bool) else None)
            page["nodes"] = [{"pubkey": r["pubkey"], "name": r["name"], "type": r["type"],
                              "first_heard": r["first_heard"], "last_heard": r["last_heard"],
                              "hops": r["last_hops"], "snr": r["last_snr"], "path": r["last_path"],
                              "adverts": r["adverts"], "latitude": r["lat"], "longitude": r["lon"]}
                             for r in page["nodes"]]
            return page
        if action == "backups":
            return {"backups": await asyncio.to_thread(self.backups.list)}
        if action == "backup_get":
            return {"id": str(args.get("id") or ""),
                    "config": await asyncio.to_thread(self.backups.get, args.get("id"))}
        if action == "channel_add":
            status, name, n = await asyncio.to_thread(
                self.discovery.suggest, args.get("name"), "page", "", None, True)
            if status == "invalid":
                raise ValueError("%r is not a channel name (#name)" % name)
            self._announce_channels()
            self._dirty.set()
            return {"status": status, "name": name, "heard": n}
        if action in ("channel_hide", "channel_show"):
            fn = self.discovery.hide if action == "channel_hide" else self.discovery.show
            ok = await asyncio.to_thread(fn, args.get("name"))
            self._dirty.set()
            return {"changed": ok, "name": str(args.get("name") or "")}
        if action == "channel_names":
            return await self.refresh_channel_names(force=True)
        if action == "unban":
            sender = sender_key(args.get("sender"))
            if not sender:
                raise ValueError("give the sender to unban")
            lifted = self.store.lift_auto_ban(sender)
            if lifted:
                self.log_activity("ban", sender=sender, detail="automatic ban lifted")
            return {"sender": sender, "lifted": lifted}
        if action == "notify_test":
            out = self.notifier.test("Test notification from OpenBot %s" % __version__)
            if not out["sent"]:
                raise ValueError("nothing sent: %s" % out.get("why", "no targets"))
            self.log_activity("notify", detail="test: sent to %d" % out["sent"])
            return out
        if action == "corescope_regions":
            return await self.refresh_corescope_regions()
        if action == "alert_zones":
            return self.start_zone_suggestions()
        if action == "alert_zone":
            return await self.alert_zone(args.get("code"))
        if action == "alerts_check":
            return await self.alerts_check()
        if action == "openbots":
            return await self.openbots_page()
        if action == "jokes":
            desc = args.get("desc")
            sort = str(args.get("sort") or "listed")
            return await asyncio.to_thread(
                self.jokes.page, str(args.get("q") or ""), int(args.get("offset") or 0),
                int(args.get("limit") or 50), sort if sort in JOKE_SORTS else "listed",
                desc is True)
        if action == "joke_add":
            text = await asyncio.to_thread(self.jokes.add, args.get("text"))
            return {"added": text, "total": await asyncio.to_thread(self.jokes.count)}
        if action == "joke_delete":
            ok = await asyncio.to_thread(self.jokes.delete, args.get("text"))
            if not ok:
                raise ValueError("that joke is not in the list")
            return {"deleted": True, "total": await asyncio.to_thread(self.jokes.count)}
        if action == "jokes_restore":
            n = await asyncio.to_thread(self.jokes.restore)
            return {"restored": n, "total": await asyncio.to_thread(self.jokes.count)}
        if action == "joke_test":
            return {"reply": await asyncio.to_thread(self.jokes.random) or "no jokes yet"}
        if action == "sat_test":
            return await asyncio.to_thread(self.sat_test, args.get("text"))
        if action == "provision_channels":
            if not self.client.is_connected():
                raise ValueError("companion not connected")
            return {"channels": await self._provision_channels()}
        raise ValueError("unknown action %r" % action)

    async def openbots_page(self) -> Dict[str, Any]:
        """The OpenBots page: this bot, then every OpenBot heard on #openbot in the
        last 7 days, with distance and whether it shares the airtime budget.
        The loop's own state is read here; only the database work runs in a thread."""
        now = time.time()
        e = self.etiquette
        sharing_on = e.mesh_s() > 0
        agreed = e.agreed
        slot = self._openbot_slot()
        pos = _node_pos({"cfg": self.cfg, "self_pos": self.node.get("self_pos")})
        if pos is not None and abs(pos[0]) < 1e-6 and abs(pos[1]) < 1e-6:
            pos = None                          # (0, 0) is no position, as in adverts

        def node_of(pubkey: str) -> Optional[Dict[str, Any]]:
            rows = self.store.nodes_with_key(pubkey)
            return rows[0] if rows else None

        def from_db():
            return (self._tx_counts(now),
                    openbots.dashboard(self.peers.rows(), node_of, pos, now,
                                       sharing_on=sharing_on)[:200])

        counts, peers = await asyncio.to_thread(from_db)
        me = {**self._status_fields(now, counts), "pubkey": self.node.get("pubkey"),
              "name": self.node.get("name") or (self.cfg.get("node") or {}).get("name") or "",
              "lat": pos[0] if pos else None, "lon": pos[1] if pos else None,
              "status_at": self.peers.status_at(), "sharing": sharing_on}
        return {"self": me, "slot": slot, "now": int(now), "peers": peers,
                "agreed": None if agreed is None or not sharing_on else
                {"mesh_s": agreed.mesh_s, "floor": agreed.floor, "voters": agreed.voters},
                "quiet_s": openbots.QUIET_S, "share_max_hops": openbots.SHARE_MAX_HOPS}

    def sat_test(self, text: Any) -> Dict[str, Any]:
        """What `!sat <text>` would answer for this node's position (or the place
        in the text), on the command's own code path, without sending."""
        text = str(text or "").strip()
        if len(text) > SAT_TEST_MAX:
            raise ValueError("at most %d characters" % SAT_TEST_MAX)
        req = Request(sender="", text="!sat " + text, channel="#bot", region="*")
        ctx = self.engine.context(req, sender="", args=text,
                                  part_bytes=self.engine.part_bytes(req),
                                  max_bytes=self.engine.text_budget(req))
        reply = sat_reply(ctx, text)
        return {"reply": reply, "bytes": len(reply.encode("utf-8"))}

    def dry_run(self, args: Dict[str, Any]) -> Dict[str, Any]:
        """Render what the bot would answer, on the real code path, without sending."""
        text = str(args.get("text") or "")
        channel = str(args.get("channel") or "")
        chain = str(args.get("hops") or "").replace(">", "").replace(",", "").strip().lower()
        hops: List[str] = []
        hash_size = None
        if chain:
            hash_size = int(args.get("hash_size") or (self.cfg.get("node") or {})
                            .get("path_hash_bytes") or 2)
            hops = split_chain(chain, len(chain) // (2 * hash_size))
        hops_n = args.get("hops_n")
        req = Request(
            sender=str(args.get("sender") or "tester"), text=text,
            channel=DM if channel.lower() == DM else (channel or "#bot"),
            region=canonical_region(str(args.get("region") or "*")) or REGION_UNKNOWN,
            hops_n=int(hops_n) if hops_n is not None else len(hops),
            hops=hops, hash_size=hash_size, snr=args.get("snr"),
        )
        req.scope = req.region
        self._note_budget()
        res = self.engine.handle(req, dry_run=True)
        scope = None if req.is_dm else self.engine.reply_scope(req.region)
        out = {"matched": res.matched, "reply": res.reply, "extra": res.extra,
               "reason": res.reason,
               "bytes": len(res.reply.encode("utf-8")),
               "parts": self._split(res.reply, dm=req.is_dm, scope=scope) if res.reply else []}
        if req.region == REGION_UNSCOPED:
            nudge = self.engine.nudge_preview(req)
            if nudge:
                out["nudge"] = clamp_bytes(nudge)
        return out

    # ----------------------------------------------------------- runtime ----

    def runtime_payload(self) -> Dict[str, Any]:
        counts = self.store.counts()
        recent = []
        for r in self.store.recent_nodes(50):
            recent.append({"pubkey": r["pubkey"][:8], "name": r["name"], "type": r["type"],
                           "last_heard": r["last_heard"], "hops": r["last_hops"],
                           "snr": r["last_snr"], "latitude": r["lat"], "longitude": r["lon"]})
        pos = self.node.get("self_pos")
        return {
            "id": os.environ.get("OPENHOP_PLUGIN_ID", PLUGIN_ID),
            "version": __version__,
            "timestamp": int(time.time()),
            "started_at": self.started_at,
            "status": {
                "companion": "connected" if self.client.is_connected() else "connecting",
                "companion_host": getattr(self.client, "host", None),
                "companion_port": getattr(self.client, "port", None),
                "active": self.active,
                "node_name": self.node.get("name"),
                "pubkey": self.node.get("pubkey"),
                "latitude": pos[0] if pos else None,
                "longitude": pos[1] if pos else None,
                "radio": {**self.node["radio"], "preamble": self._preamble()}
                if self.node.get("radio") else None,
                "config_problems": self.problems,
            },
            "counters": {**{k: self.counters.get(k, 0) for k in
                            ("rx_messages", "rx_frames", "commands", "replies", "skipped")},
                         "tx_sent": self.tx.sent, "tx_dropped": self.tx.dropped,
                         "tx_queue": len(self.tx)},
            "channels": [{"idx": i, **s} for i, s in sorted(self.slots.items())],
            "regions_seen": dict(self.regions_seen),
            "regions": self._regions_runtime(),
            "openbots": {"slot": self._openbot_slot(),
                         "status_at": self.peers.status_at(),
                         "load_factor": self.etiquette.load_factor,
                         "peers": self.peers.rows()},
            "discovery": {**self.discovery.summary(),
                          "corescope": {"enabled": self._cs_names_client() is not None,
                                        **self.cs_names}},
            "activity": list(self.activity),
            "roster": {"nodes": counts["nodes"], "repeaters": counts["repeaters"],
                       "recent": recent},
            "builtins": builtin_help(),
            "commands": [{"id": k, **v} for k, v in self.cmd_stats.items()],
            "auto_bans": self.store.auto_bans(),
            "update": dict(self.update_info),
            "contacts": list(self._contacts_list),
            "notify": {"sent": self.notifier.sent, "dropped": self.notifier.dropped,
                       "held": len(self.notifier.held), "quiet": self.notifier.quiet_now(),
                       "notices": {k: dict(v) for k, v in self.notifier.stats.items()},
                       "webhooks": self.webhooks.summary()},
            "tx": {"airtime_hour_s": round(self.etiquette.used(time.time()), 1),
                   "budget_s": self.etiquette.tx_airtime_s_per_hour,
                   **self._budget_runtime(),
                   "yielded": self.etiquette.yielded, "capped": self.etiquette.capped,
                   "quiet_waits": self.etiquette.quiet_waits},
            "alerts": self._alerts_runtime(),
            "satellites": {"cached": self.satellites.snapshot(),
                           "builtin": dict(BUILTIN_ALIASES)},
            "mailbox": {"processed": list(self.mailbox_done),
                        "results": copy.deepcopy(self.mailbox_results)},
        }

    def _write_runtime(self) -> None:
        try:
            atomic_write_json(self.runtime_path, self.runtime_payload())
        except Exception as exc:
            logger.error("runtime.json write failed: %s", exc)

    async def _runtime_loop(self) -> None:
        while not self._stop.is_set():
            self._write_runtime()
            self._dirty.clear()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._dirty.wait(), timeout=RUNTIME_HEARTBEAT_S)
            await asyncio.sleep(0.5)    # coalesce bursts
