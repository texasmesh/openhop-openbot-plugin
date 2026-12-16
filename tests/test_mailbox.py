"""Page commands (`_cmd`) run once: their ids are kept in mailbox.json, written
before the action runs, so neither a restart nor a crash part-way runs one again."""

from __future__ import annotations

import json

import pytest

import openhop_openbot.hub as hub_mod
from openhop_openbot.hub import MAILBOX_KEEP, Hub


def make_hub(tmp_path, cmd=None):
    cfg = {"limits": {"user_cooldown_s": 0, "quiet_s": 0}}
    if cmd:
        cfg["_cmd"] = cmd
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return Hub(tmp_path / "config.json", tmp_path)


def record_actions(h, seen):
    async def execute(action, args):
        seen.append((action, json.loads(h.mailbox_path.read_text())["processed"]))
        return {"done": action}
    h.execute = execute


async def test_id_is_on_disk_before_the_action_runs(tmp_path):
    h = make_hub(tmp_path, {"id": "c-1", "action": "send", "args": {}})
    seen = []
    record_actions(h, seen)
    await h._run_mailbox()
    assert seen == [("send", ["c-1"])]
    assert h.mailbox_results["c-1"] == {"ok": True, "done": "send"}


async def test_processed_id_survives_a_restart(tmp_path):
    cmd = {"id": "c-1", "action": "send", "args": {}}
    first = make_hub(tmp_path, cmd)
    seen = []
    record_actions(first, seen)
    await first._run_mailbox()
    first.store.close()

    again = make_hub(tmp_path, cmd)            # same data dir, config still holds the _cmd
    assert list(again.mailbox_done) == ["c-1"]
    record_actions(again, seen)
    await again._run_mailbox()
    assert [a for a, _ in seen] == ["send"]    # not run a second time
    again._write_runtime()
    rt = json.loads((tmp_path / "runtime.json").read_text())
    assert rt["mailbox"]["processed"] == ["c-1"]


@pytest.mark.parametrize("text", ["{not json", "[]", '{"processed": 7}', "{}",
                                  '{"processed": [1, null, "", "c-ok"]}'])
async def test_corrupt_mailbox_file_is_tolerated(tmp_path, text):
    (tmp_path / "mailbox.json").write_text(text)
    h = make_hub(tmp_path, {"id": "c-2", "action": "send", "args": {}})
    assert set(h.mailbox_done) <= {"c-ok"}
    seen = []
    record_actions(h, seen)
    await h._run_mailbox()
    assert [a for a, _ in seen] == ["send"]
    assert json.loads(h.mailbox_path.read_text())["processed"][-1] == "c-2"


async def test_mailbox_keeps_the_newest_ids(tmp_path):
    h = make_hub(tmp_path)
    record_actions(h, [])
    for n in range(MAILBOX_KEEP + 10):
        h.cfg["_cmd"] = {"id": "c-%d" % n, "action": "send", "args": {}}
        await h._run_mailbox()
    want = ["c-%d" % n for n in range(10, MAILBOX_KEEP + 10)]
    assert json.loads(h.mailbox_path.read_text())["processed"] == want
    h.store.close()
    assert list(make_hub(tmp_path).mailbox_done) == want


async def test_action_is_not_run_when_its_id_cannot_be_recorded(tmp_path, monkeypatch):
    h = make_hub(tmp_path, {"id": "c-3", "action": "send", "args": {}})
    seen = []
    record_actions(h, seen)

    def fail(path, data):
        raise OSError("disk full")
    monkeypatch.setattr(hub_mod, "atomic_write_json", fail)
    await h._run_mailbox()
    assert seen == []
    assert h.mailbox_results["c-3"]["ok"] is False
    await h._run_mailbox()                     # and not retried on the next reload
    assert seen == []


def test_durable_write_is_fsynced_and_plain_write_is_not(tmp_path, monkeypatch):
    synced = []
    real_fsync = hub_mod.os.fsync
    monkeypatch.setattr(hub_mod.os, "fsync", lambda fd: (synced.append(fd), real_fsync(fd)))
    hub_mod.atomic_write_json(tmp_path / "runtime.json", {"a": 1})
    assert synced == []                     # the heartbeat file: no fsync (SD card wear)
    hub_mod.atomic_write_json(tmp_path / "mailbox.json", {"processed": ["x"]}, durable=True)
    assert len(synced) == 1
    assert json.loads((tmp_path / "mailbox.json").read_text()) == {"processed": ["x"]}


@pytest.mark.asyncio
async def test_mailbox_ids_are_written_durably(tmp_path, monkeypatch):
    calls = []
    real = hub_mod.atomic_write_json
    monkeypatch.setattr(hub_mod, "atomic_write_json",
                        lambda path, data, durable=False: (calls.append((path.name, durable)),
                                                           real(path, data, durable))[1])
    h = make_hub(tmp_path, {"id": "c1", "action": "noop"})
    record_actions(h, [])
    await h._run_mailbox()
    assert ("mailbox.json", True) in calls
