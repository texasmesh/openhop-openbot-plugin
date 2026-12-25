"""2.14.0: the largest packet defaults to 160 bytes, and a saved config still
at the old default of 99 moves to 160 once."""

import json
from pathlib import Path

import pytest

from openhop_openbot.config import (DM_SWITCH_UPGRADE, MPATH_REMOVED, NOTIFY_PER_NOTICE,
                                    PACKET_UPGRADE,
                                    apply_upgrades, defaults, load)
from openhop_openbot.engine.parts import LIMITS

ROOT = Path(__file__).resolve().parent.parent


def loaded(tmp_path, raw):
    p = tmp_path / "config.json"
    p.write_text(json.dumps(raw))
    cfg, problems = load(p)
    assert not [x for x in problems if "max_packet_bytes" in x]
    return cfg


def test_the_default_is_160_everywhere():
    manifest = json.loads((ROOT / "openhop-plugin.json").read_text())
    assert LIMITS["max_packet_bytes"][0] == 160
    assert defaults()["limits"]["max_packet_bytes"] == 160
    assert manifest["config"]["defaults"]["limits"]["max_packet_bytes"] == 160
    assert "max_packet_bytes: 160," in (ROOT / "ui/js/core.js").read_text()


@pytest.mark.parametrize("old", [99, 99.0])
def test_a_config_at_the_old_default_moves_to_160(tmp_path, old):
    cfg = loaded(tmp_path, {"limits": {"max_packet_bytes": old, "max_parts": 3}})
    assert cfg["limits"]["max_packet_bytes"] == 160
    assert cfg["limits"]["max_parts"] == 3
    assert cfg["upgrades_applied"] == [PACKET_UPGRADE, DM_SWITCH_UPGRADE, MPATH_REMOVED,
                                       NOTIFY_PER_NOTICE]


@pytest.mark.parametrize("chosen", [64, 100, 121, 200, 255])
def test_a_size_the_operator_chose_is_kept(tmp_path, chosen):
    cfg = loaded(tmp_path, {"limits": {"max_packet_bytes": chosen}})
    assert cfg["limits"]["max_packet_bytes"] == chosen
    assert PACKET_UPGRADE in cfg["upgrades_applied"]


def test_99_set_again_after_the_upgrade_is_kept(tmp_path):
    cfg = loaded(tmp_path, {"limits": {"max_packet_bytes": 99},
                            "upgrades_applied": [PACKET_UPGRADE]})
    assert cfg["limits"]["max_packet_bytes"] == 99
    assert cfg["upgrades_applied"] == [PACKET_UPGRADE, DM_SWITCH_UPGRADE, MPATH_REMOVED,
                                       NOTIFY_PER_NOTICE]


def test_a_config_without_the_setting_and_a_new_install_get_160(tmp_path):
    assert loaded(tmp_path, {"limits": {"tx_gap_s": 3}})["limits"]["max_packet_bytes"] == 160
    assert loaded(tmp_path, {})["limits"]["max_packet_bytes"] == 160


def test_other_upgrade_records_are_kept_and_odd_shapes_tolerated():
    cfg = apply_upgrades({"limits": {"max_packet_bytes": 99}}, {"upgrades_applied": ["later"]})
    assert cfg["upgrades_applied"] == ["later", PACKET_UPGRADE, DM_SWITCH_UPGRADE, MPATH_REMOVED,
                                       NOTIFY_PER_NOTICE]
    assert cfg["limits"]["max_packet_bytes"] == 160
    for raw in (None, [], "x", {"upgrades_applied": "nope"}):
        cfg = apply_upgrades({"limits": {"max_packet_bytes": 99}}, raw)
        assert cfg["limits"]["max_packet_bytes"] == 160
    assert apply_upgrades({"limits": "bad"}, {})["upgrades_applied"] == [
        PACKET_UPGRADE, DM_SWITCH_UPGRADE, MPATH_REMOVED, NOTIFY_PER_NOTICE]
    cfg = apply_upgrades({"limits": {"max_packet_bytes": True}}, {})
    assert cfg["limits"]["max_packet_bytes"] is True
