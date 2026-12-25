"""The page's "Update now": the same verified install, one update at a time."""

import asyncio

import pytest

import openhop_openbot.hub as hubmod
from openhop_openbot.engine.notify import render as render_notice
from openhop_openbot.services.github import GitHubError

from .test_autoupdate_hub import LATEST, PM
from .test_notify_hub import make_hub


@pytest.fixture
def setup(tmp_path, monkeypatch):
    def make(auto=True):
        h = make_hub(tmp_path, events=("update", "problems"), updates={"auto": auto})
        pm = PM()
        monkeypatch.setattr(hubmod, "PluginManager", lambda path: pm)

        def fetch(release, dest, download=None):
            p = dest / release["wheel"]["name"]
            dest.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"x")
            return p

        monkeypatch.setattr(hubmod, "fetch_verified", fetch)
        return h, pm
    return make


async def _settle(pm, n=2):
    for _ in range(100):
        await asyncio.sleep(0.01)
        if len(pm.calls) >= n:
            break


async def test_update_now_installs_and_restarts(setup, monkeypatch):
    h, pm = setup(auto=False)
    monkeypatch.setattr(h, "_fetch_latest", lambda: LATEST)
    sent = []
    monkeypatch.setattr(h, "notify", lambda *a, **k: sent.append((a, k)) or {"sent": 1})
    out = await h.execute("update_now", {"version": "99.0.0"})
    assert out["started"] is True and out["version"] == "99.0.0" and out["at"] > 0
    await _settle(pm)
    await h._update_task
    assert [c[0] for c in pm.calls] == ["install", "restart"]
    (notice,), fields = sent[-1]
    assert notice == "update_installed"
    assert render_notice(notice, "", fields) == \
        "OpenBot 99.0.0 installed from the plugin page (SHA-256 verified); restarting."
    assert h.update_info["latest"] == "99.0.0" and h.update_info["available"]


async def test_update_now_rejects_when_busy(setup, monkeypatch):
    h, pm = setup(auto=False)
    monkeypatch.setattr(h, "_fetch_latest", lambda: LATEST)
    h._update_task = asyncio.ensure_future(asyncio.sleep(10))
    try:
        with pytest.raises(ValueError, match="already running"):
            await h.execute("update_now", {})
    finally:
        h._update_task.cancel()
    assert pm.calls == []


async def test_update_now_rejects_when_not_newer(setup, monkeypatch):
    h, pm = setup(auto=False)
    monkeypatch.setattr(h, "_fetch_latest", lambda: dict(LATEST, version="0.0.1"))
    with pytest.raises(ValueError, match="no newer release: the latest is 0.0.1"):
        await h.execute("update_now", {})
    assert pm.calls == [] and h._update_task is None


async def test_update_now_rejects_a_version_mismatch(setup, monkeypatch):
    h, pm = setup(auto=False)
    monkeypatch.setattr(h, "_fetch_latest", lambda: LATEST)
    with pytest.raises(ValueError, match="latest release is 99.0.0, not 98.0.0"):
        await h.execute("update_now", {"version": "98.0.0"})
    assert h._update_task is None and pm.calls == []


async def test_github_error_becomes_value_error(setup, monkeypatch):
    h, _ = setup(auto=False)

    def boom():
        raise GitHubError("rate limited")

    monkeypatch.setattr(h, "_fetch_latest", boom)
    with pytest.raises(ValueError, match="could not reach GitHub: rate limited"):
        await h.execute("update_now", {})
    with pytest.raises(ValueError, match="could not reach GitHub: rate limited"):
        await h.execute("update_check", {})
    assert h.update_info["error"] == "rate limited"


async def test_update_check_updates_the_info(setup, monkeypatch):
    h, pm = setup(auto=False)
    monkeypatch.setattr(h, "_fetch_latest", lambda: LATEST)
    out = await h.execute("update_check", {})
    assert out["update"]["latest"] == "99.0.0" and out["update"]["available"]
    assert out["update"]["checked_at"] and h._update_task is None and pm.calls == []


async def test_auto_does_not_start_a_second_update(setup):
    h, pm = setup(auto=True)
    assert h._auto_update_due(LATEST)
    h._update_task = asyncio.ensure_future(asyncio.sleep(10))
    try:
        assert not h._auto_update_due(LATEST)
        h._apply_update(LATEST, None)
        await asyncio.sleep(0.05)
        assert pm.calls == []
    finally:
        h._update_task.cancel()


async def test_update_now_records_its_start_and_returns_it(setup, monkeypatch):
    h, pm = setup(auto=False)
    monkeypatch.setattr(h, "_fetch_latest", lambda: LATEST)
    monkeypatch.setattr(h, "notify", lambda *a, **k: {"sent": 1})
    out = await h.execute("update_now", {"version": "99.0.0"})
    st = h.update_info["auto_state"]
    assert out["at"] == pytest.approx(st["at"], abs=5) and st["version"] == "99.0.0"
    await h._update_task


async def test_a_restart_request_counts_as_busy_for_a_while(setup):
    import time
    h, pm = setup(auto=False)
    h.update_info["auto_state"] = {"version": "99.0.0", "state": "restarting",
                                   "error": None, "at": time.time()}
    assert h._update_busy()
    with pytest.raises(ValueError, match="already running"):
        await h.execute("update_now", {})
    h.update_info["auto_state"]["at"] = time.time() - 3600
    assert not h._update_busy()
