"""Webhook notification targets: validation, payloads, caps, delivery, secrecy."""

import asyncio
import http.server
import json
import logging
import threading

import pytest

from openhop_openbot.config import validate
from openhop_openbot.engine.notify import Notifier, target_label
from openhop_openbot.services.webhook import WebhookWorker, build_payload

from .test_notify_hub import make_hub

SECRET = "TOKEN-s3cr3t-abc123"
URL = "https://discord.com/api/webhooks/123/" + SECRET


def hook(url=URL, **kw):
    return {"kind": "webhook", "url": url, **kw}


def check(*targets):
    cfg, problems = validate({"notify": {"targets": list(targets)}})
    return cfg["notify"]["targets"], problems


# ---------------------------------------------------------------- validation

def test_good_webhook_defaults():
    t, problems = check(hook(format="slack", name="  ops  "))
    assert t == [{"kind": "webhook", "name": "ops", "url": URL, "format": "slack", "id": "t1",
                  "default": True, "max_per_hour": 30}]
    assert not [p for p in problems if "webhook" in p]
    t, _ = check(hook())
    assert t[0]["format"] == "generic" and t[0]["name"] == "discord.com"


@pytest.mark.parametrize("url", [
    "http://discord.com/api/webhooks/1/" + SECRET,
    "https:///api/webhooks/1/" + SECRET,
    "https://user:" + SECRET + "@discord.com/x",
    "https://" + SECRET + "@discord.com/x",
    "https://discord.com/" + "a" * 500 + SECRET,
    "ftp://discord.com/x/" + SECRET, "", None, 5,
])
def test_bad_urls_skipped_without_echoing_them(url):
    t, problems = check(hook(url=url, name="ops"))
    assert t == []
    mine = [p for p in problems if "webhook" in p]
    assert len(mine) == 1 and "ops" in mine[0]
    assert all(SECRET not in p and "discord.com" not in p for p in problems)


def test_unknown_format_becomes_generic_with_problem():
    t, problems = check(hook(format="teams", name="ops"))
    assert t[0]["format"] == "generic"
    assert any("format" in p and "ops" in p for p in problems)
    assert all(SECRET not in p for p in problems)


def test_duplicate_url_skipped_and_name_capped():
    t, problems = check(hook(name="a"), hook(name="b"), hook(url=URL + "2", name="x" * 50))
    assert [x["name"] for x in t] == ["a", "x" * 32]
    assert any("twice" in p and "b" in p for p in problems)
    assert all(SECRET not in p for p in problems)


def test_webhooks_do_not_raise_max_per_hour():
    cfg, _ = validate({"notify": {"max_per_hour": 1, "targets": [hook()]}})
    assert cfg["notify"]["max_per_hour"] == 1


def test_label_is_the_name():
    assert target_label({"kind": "webhook", "name": "ops", "url": URL}) == "ops"


# ----------------------------------------------------------------- payloads

def test_payloads():
    d = json.loads(build_payload("discord", "hi @everyone", "update"))
    assert d == {"content": "hi @everyone", "allowed_mentions": {"parse": []}}
    s = json.loads(build_payload("slack", "a & <!channel> > b", "update"))
    assert s == {"text": "a &amp; &lt;!channel&gt; &gt; b"}
    g = json.loads(build_payload("generic", "hé", "problems"))
    assert g == {"text": "hé", "event": "problems", "bot": "OpenBot"}


# ------------------------------------------------------------- notifier caps

def make_notifier(targets, max_per_hour=2, clock=None):
    sent = []

    def send(t, text):
        sent.append((target_label(t), t.get("event"), text))
        return None
    n = Notifier(send, clock or (lambda: 1000.0))
    n.configure({"targets": targets, "notices": {"started": {"enabled": True, "text": "x"}},
                 "max_per_hour": max_per_hour})
    return n, sent


def test_off_air_cap_is_separate_from_max_per_hour():
    ch = {"kind": "channel", "channel": "#ops", "region": ""}
    n, sent = make_notifier([ch, hook(name="w")], max_per_hour=1)
    for _ in range(3):
        n.notify("started")
    labels = [s[0] for s in sent]
    assert labels.count("#ops") == 1 and labels.count("w") == 3    # mesh capped, hook not
    assert ("w", "started", "x") in sent


def test_webhook_only_ignores_max_per_hour():
    n, sent = make_notifier([hook(name="w")], max_per_hour=1)
    for _ in range(5):
        assert n.notify("started")["sent"] == 1
    assert len(sent) == 5


def test_per_target_hourly_cap():
    t = [100.0]
    n, sent = make_notifier([hook(name="a"), hook(url=URL + "b", name="b")], clock=lambda: t[0])
    for _ in range(30):
        n.notify("started")
    out = n.notify("started")
    assert out["sent"] == 0 and len(out["failed"]) == 2 and len(sent) == 60
    t[0] += 3601
    assert n.notify("started")["sent"] == 2


# ----------------------------------------------------------- local server

class Handler(http.server.BaseHTTPRequestHandler):
    log = []
    mode = "ok"

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        Handler.log.append((self.path, self.headers.get("Content-Type"), body))
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/landed")
            self.end_headers()
        elif self.path == "/slow":
            threading.Event().wait(1.0)
            self.send_response(200)
            self.end_headers()
        elif self.path == "/500":
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b"boom" * 5000)
        else:
            self.send_response(204)
            self.end_headers()

    def log_message(self, *a):
        pass


@pytest.fixture
def server():
    Handler.log = []
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d" % srv.server_address[1]
    srv.shutdown()
    srv.server_close()


async def run_one(base, path, timeout=10.0, fmt="generic"):
    w = WebhookWorker(allow_http=True, timeout=timeout)
    t = hook(url=base + path, name="local", format=fmt)
    t["kind"] = "webhook"
    w.configure([t])
    task = asyncio.create_task(w.run())
    assert w.enqueue(t, "hello", "started") is None
    await w.drain()
    task.cancel()
    return w.summary()[0]


async def test_2xx_is_ok(server):
    row = await run_one(server, "/ok/" + SECRET)
    assert row["sent"] == 1 and row["failed"] == 0 and row["last_ok"] is not None
    path, ctype, body = Handler.log[0]
    assert ctype == "application/json"
    assert json.loads(body) == {"text": "hello", "event": "started", "bot": "OpenBot"}


async def test_500_is_an_error_with_status(server):
    row = await run_one(server, "/500")
    assert row["failed"] == 1 and row["sent"] == 0
    assert row["last_error"] == "HTTP 500" and row["last_error_at"] is not None


async def test_timeout(server):
    row = await run_one(server, "/slow", timeout=0.2)
    assert row["failed"] == 1 and row["last_error"] == "timed out"


async def test_redirect_not_followed(server):
    row = await run_one(server, "/redirect")
    assert row["last_error"] == "HTTP 302" and row["sent"] == 0
    assert [p for p, *_ in Handler.log] == ["/redirect"]


async def test_connection_refused_hides_url():
    row = await run_one("http://127.0.0.1:1", "/" + SECRET)
    assert row["failed"] == 1 and SECRET not in json.dumps(row)


async def test_https_required_outside_tests():
    w = WebhookWorker()
    t = hook(url="http://127.0.0.1:1/x", name="n")
    w.configure([t])
    task = asyncio.create_task(w.run())
    w.enqueue(t, "x", "started")
    await w.drain()
    task.cancel()
    assert w.summary()[0]["last_error"] == "not an https address"


async def test_queue_full_drops_and_counts():
    w = WebhookWorker(queue_max=2)        # no worker running
    t = hook(name="n")
    w.configure([t])
    assert w.enqueue(t, "1", "e") is None and w.enqueue(t, "2", "e") is None
    assert w.enqueue(t, "3", "e") == "webhook queue full"
    assert w.summary()[0]["dropped"] == 1


# --------------------------------------------------------------------- hub

def hub_with_hook(tmp_path, **kw):
    h = make_hub(tmp_path, events=("started",))
    t = {"kind": "webhook", "name": "ops", "url": URL, "format": "discord"}
    h.notifier.targets = [t]
    h.webhooks.configure([t])
    return h


def test_hub_queues_even_while_off_and_runtime_has_no_url(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    h = hub_with_hook(tmp_path)
    h.cfg["active"] = False
    assert not h.active
    out = h.notify("started", version="1", node="hello")
    assert out["sent"] == 1 and out["failed"] == []
    assert not [j for j in h.tx._jobs if j.kind == "notify"]
    rt = h.runtime_payload()["notify"]["webhooks"]
    assert rt == [{"name": "ops", "host": "discord.com", "format": "discord", "sent": 0,
                   "failed": 0, "dropped": 0, "last_ok": None, "last_error": None,
                   "last_error_at": None}]
    assert SECRET not in json.dumps(h.runtime_payload(), default=str)
    assert SECRET not in caplog.text


async def test_hub_test_notification_counts_webhook_as_sent(tmp_path):
    h = hub_with_hook(tmp_path)
    out = h.notifier.test("t")
    assert out["sent"] == 1
    assert h.webhooks._queue.qsize() == 1
    item = h.webhooks._queue.get_nowait()
    assert item["event"] == "test" and item["format"] == "discord"


async def test_hub_queue_full_reports_reason(tmp_path):
    h = hub_with_hook(tmp_path)
    h.webhooks = WebhookWorker(queue_max=1)
    h.webhooks.configure(h.notifier.targets)
    assert h.notify("started", version="1", node="a")["sent"] == 1
    out = h.notify("started", version="1", node="b")
    assert out["sent"] == 0 and "ops: webhook queue full" in out["failed"]
    assert SECRET not in json.dumps(out)
