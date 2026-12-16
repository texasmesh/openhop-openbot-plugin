"""Stopping: openHop SIGKILLs the plugin 5 s after SIGTERM, so a stop that stalls
(asyncio.run() waiting for a to_thread worker) ends by os._exit after a grace."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from openhop_openbot import main as main_mod
from openhop_openbot.main import StopWatchdog

ROOT = Path(__file__).resolve().parents[1]


def test_watchdog_exits_after_the_grace():
    fired = threading.Event()
    codes = []

    def fake_exit(code):
        codes.append(code)
        fired.set()

    wd = StopWatchdog(grace_s=0.05, exit_fn=fake_exit)
    wd.arm()
    assert wd.timer.daemon                    # never holds up a clean exit
    assert fired.wait(5)
    assert codes == [0]


def test_watchdog_waits_for_the_grace_and_arms_once():
    codes = []
    wd = StopWatchdog(grace_s=60, exit_fn=codes.append)
    try:
        wd.arm()
        first = wd.timer
        wd.arm()                               # a second signal keeps the first deadline
        assert wd.timer is first and first.is_alive()
        assert codes == []
    finally:
        wd.timer.cancel()


def test_default_grace_is_well_inside_openhops_kill():
    assert StopWatchdog().grace_s == main_mod.STOP_GRACE_S == 3.0


def test_stop_signal_stops_the_hub_and_arms_the_watchdog():
    class FakeHub:
        stopped = False

        def stop(self):
            self.stopped = True

    hub, codes = FakeHub(), []
    wd = StopWatchdog(grace_s=60, exit_fn=codes.append)
    try:
        main_mod._on_stop_signal(hub, wd)
        assert hub.stopped and wd.timer is not None and wd.timer.is_alive()
    finally:
        wd.timer.cancel()


# The real entry point in a child process, with a stand-in Hub: the test process is
# never signalled and never os._exit()s.
CHILD = r"""
import asyncio, sys, time
import openhop_openbot.hub as hub_mod
import openhop_openbot.main as main_mod

main_mod.STOP_GRACE_S = float(sys.argv[1])
STUCK = sys.argv[2] == "stuck"

class FakeHub:
    def __init__(self, config_path, data_dir):
        self._stop = asyncio.Event()

    async def run(self):
        if STUCK:   # a slow HTTP call in a worker thread: asyncio.run() waits for it
            asyncio.ensure_future(asyncio.to_thread(time.sleep, 60))
        print("ready", flush=True)
        await self._stop.wait()

    def stop(self):
        self._stop.set()

hub_mod.Hub = FakeHub
sys.argv = ["openhop-openbot", "--config", sys.argv[3]]
raise SystemExit(main_mod.main())
"""


def _run_child(tmp_path, grace, mode):
    proc = subprocess.Popen([sys.executable, "-c", CHILD, str(grace), mode,
                             str(tmp_path / "config.json")],
                            cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True)
    try:
        assert proc.stdout.readline().strip() == "ready"
        os.kill(proc.pid, signal.SIGTERM)
        _, err = proc.communicate(timeout=20)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()
    return proc.returncode, err


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_stalled_stop_exits_after_the_grace(tmp_path):
    code, err = _run_child(tmp_path, 0.3, "stuck")
    assert code == 0
    assert "shutdown took longer than 0.3s" in err


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_clean_stop_exits_normally_inside_the_grace(tmp_path):
    code, err = _run_child(tmp_path, 60, "clean")   # the armed timer must not hold the exit
    assert code == 0
    assert "shutdown took longer" not in err
