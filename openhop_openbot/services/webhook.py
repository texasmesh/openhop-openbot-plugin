"""Operator notifications to an incoming-webhook URL (Discord, Slack, or any
service that takes a JSON POST), delivered off the event loop.

``WebhookWorker.enqueue`` only puts the message on a bounded queue (50; when
full the event is dropped and counted), so a slow or dead webhook never holds
up a mesh send. ``run`` takes them one at a time and POSTs each in a thread
with a 10 s timeout. Redirects are not followed, and at most 4 KiB of the
response is read. 2xx is ok; anything else is an error with its status.

The URL is the secret (it carries the token): it is never logged, never in an
error message and never in the runtime summary, which has the name and host.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Mapping, Optional
from urllib.parse import urlsplit

log = logging.getLogger("openbot.webhook")

FORMATS = ("generic", "discord", "slack")
QUEUE_MAX = 50
TIMEOUT_S = 10.0
MAX_BYTES = 4096
URL_MAX = 500
NAME_MAX = 32


def check_url(url: Any) -> Optional[str]:
    """The URL if it is an https address with a host and no userinfo, else None."""
    if not isinstance(url, str):
        return None
    url = url.strip()
    if not url or len(url) > URL_MAX or any(c.isspace() or ord(c) < 32 for c in url):
        return None
    try:
        p = urlsplit(url)
        host = p.hostname
        p.port                                          # raises on a bad port
    except ValueError:
        return None
    if p.scheme != "https" or not host or p.username is not None or p.password is not None \
            or "@" in p.netloc:
        return None
    return url


def host_of(url: str) -> str:
    try:
        return urlsplit(url).hostname or ""
    except ValueError:
        return ""


def build_payload(fmt: str, text: str, event: str) -> bytes:
    if fmt == "discord":
        # no mention can fire: mesh-sourced text could carry @everyone
        body: Dict[str, Any] = {"content": text, "allowed_mentions": {"parse": []}}
    elif fmt == "slack":
        body = {"text": text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")}
    else:
        body = {"text": text, "event": event, "bot": "OpenBot"}
    return json.dumps(body, ensure_ascii=False).encode("utf-8")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None                                     # the 3xx surfaces as an HTTPError


class WebhookError(RuntimeError):
    pass


def _post(url: str, data: bytes, timeout: float, allow_http: bool) -> int:
    """POST ``data``; the status on 2xx, else WebhookError. Blocking."""
    if not allow_http and not url.startswith("https://"):
        raise WebhookError("not an https address")
    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "Content-Type": "application/json", "User-Agent": "OpenBot"})
    try:
        with opener.open(req, timeout=timeout) as resp:
            resp.read(MAX_BYTES)
            status = resp.status
    except urllib.error.HTTPError as exc:
        try:
            exc.read(MAX_BYTES)
        finally:
            exc.close()
        raise WebhookError("HTTP %d" % exc.code) from None
    except TimeoutError:
        raise WebhookError("timed out") from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise WebhookError("timed out") from None
        raise WebhookError("connection failed (%s)" % type(exc.reason).__name__) from None
    except OSError as exc:
        raise WebhookError("connection failed (%s)" % type(exc).__name__) from None
    if not 200 <= status < 300:
        raise WebhookError("HTTP %d" % status)
    return status


def _blank(name: str, url: str, fmt: str) -> Dict[str, Any]:
    return {"name": name, "host": host_of(url), "format": fmt, "sent": 0, "failed": 0,
            "dropped": 0, "last_ok": None, "last_error": None, "last_error_at": None}


class WebhookWorker:
    def __init__(self, *, timeout: float = TIMEOUT_S, allow_http: bool = False,
                 queue_max: int = QUEUE_MAX, clock: Callable[[], float] = time.time) -> None:
        self.timeout = timeout
        self.allow_http = allow_http        # tests only: a local http.server
        self._clock = clock
        self._queue: "asyncio.Queue[Dict[str, Any]]" = asyncio.Queue(maxsize=queue_max)
        self._stats: Dict[str, Dict[str, Any]] = {}     # by URL, never shown

    def configure(self, targets: List[Mapping[str, Any]]) -> None:
        """One stats row per webhook target; a kept URL keeps its counts."""
        old, self._stats = self._stats, {}
        for t in targets:
            if t.get("kind") != "webhook":
                continue
            url, name, fmt = str(t.get("url") or ""), str(t.get("name") or ""), \
                str(t.get("format") or "generic")
            row = old.get(url) or _blank(name, url, fmt)
            row["name"], row["format"] = name, fmt
            self._stats[url] = row

    def summary(self) -> List[Dict[str, Any]]:
        return [dict(r) for r in self._stats.values()]

    def enqueue(self, target: Mapping[str, Any], text: str, event: str) -> Optional[str]:
        """None when queued, else why not."""
        url = str(target.get("url") or "")
        row = self._stats.get(url)
        try:
            self._queue.put_nowait({"url": url, "format": str(target.get("format") or "generic"),
                                    "text": text, "event": event})
        except asyncio.QueueFull:
            if row is not None:
                row["dropped"] += 1
            return "webhook queue full"
        return None

    async def run(self) -> None:
        while True:
            item = await self._queue.get()
            try:
                await self._deliver(item)
            except asyncio.CancelledError:
                raise
            except Exception as exc:                    # never end the worker
                log.error("webhook delivery crashed: %s", type(exc).__name__)
            finally:
                self._queue.task_done()

    async def drain(self) -> None:
        """Wait until everything queued has been tried (tests)."""
        await self._queue.join()

    async def _deliver(self, item: Dict[str, Any]) -> None:
        row = self._stats.get(item["url"])
        data = build_payload(item["format"], item["text"], item["event"])
        try:
            await asyncio.to_thread(_post, item["url"], data, self.timeout, self.allow_http)
        except WebhookError as exc:
            why = str(exc)
            if row is not None:
                row["failed"] += 1
                row["last_error"], row["last_error_at"] = why, self._clock()
            log.warning("webhook %s failed: %s", row["name"] if row else "?", why)
            return
        if row is not None:
            row["sent"] += 1
            row["last_ok"] = self._clock()
