"""Тесты рантайм-состояния: схема, запись/чтение, rev, намерение."""

from __future__ import annotations

import json

from omavpn_core import config, paths, state as state_mod

SECTIONS = {
    "intent",
    "vpn",
    "zapret",
    "tgwsproxy",
    "health",
    "route_audit",
    "routes",
    "refilter",
    "traffic",
    "profiles",
    "activity",
    "history_summary",
    "diagnose",
    "wizard",
    "updates",
    "jobs",
    "net",
    "icon",
}


def test_initial_state_has_all_sections():
    snapshot = state_mod.initial_state()

    assert snapshot["schema"] == 2
    assert snapshot["rev"] == 0
    assert snapshot["ok"] is False
    assert SECTIONS <= set(snapshot)
    for name in SECTIONS:
        assert isinstance(snapshot[name], dict) or isinstance(snapshot[name], list)
    assert snapshot["icon"]["level"] == "unknown"
    assert snapshot["vpn"]["state"] == "off"
    assert snapshot["refilter"]["enabled"] is True


def test_save_and_load_roundtrip(sandbox):
    snapshot = state_mod.initial_state()
    snapshot["vpn"]["state"] = "on"
    snapshot["activity"].append({"ts": 1, "kind": "heal", "text": "тест"})

    assert state_mod.save_state(snapshot) is True

    loaded = state_mod.load_state()
    assert loaded["schema"] == 2
    assert loaded["vpn"]["state"] == "on"
    assert loaded["activity"][0]["text"] == "тест"
    assert loaded["rev"] == 1
    disk = json.loads(paths.state_path(sandbox).read_text(encoding="utf-8"))
    assert disk["rev"] == 1


def test_save_same_state_does_not_bump_rev(sandbox):
    snapshot = state_mod.initial_state()
    assert state_mod.save_state(snapshot) is True
    updated_before = json.loads(paths.state_path(sandbox).read_text(encoding="utf-8"))

    assert state_mod.save_state(snapshot) is False

    on_disk = json.loads(paths.state_path(sandbox).read_text(encoding="utf-8"))
    assert on_disk["rev"] == 1
    assert on_disk["updated"] == updated_before["updated"]


def test_change_bumps_rev(sandbox):
    snapshot = state_mod.initial_state()
    state_mod.save_state(snapshot)
    snapshot["vpn"]["state"] = "on"

    assert state_mod.save_state(snapshot) is True
    assert state_mod.load_state()["rev"] == 2


def test_load_missing_state_returns_initial(sandbox):
    snapshot = state_mod.load_state()

    assert snapshot["schema"] == 2
    assert snapshot["rev"] == 0
    assert snapshot["updated"] == 0 or snapshot["updated"] > 0


def test_load_old_schema_returns_initial(sandbox):
    path = paths.state_path(sandbox)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"running": True}), encoding="utf-8")

    snapshot = state_mod.load_state()

    assert snapshot["schema"] == 2
    assert snapshot["vpn"]["state"] == "off"


def test_merge_intent_from_settings():
    snapshot = state_mod.initial_state()
    settings = config.default_settings()
    settings.update(
        {
            "desired_mode": "off",
            "autoconnect": True,
            "autoheal": False,
            "quiet": False,
            "theme": "dark",
            "youtube_via_vpn": False,
            "discord_via": "vpn",
        }
    )

    intent = state_mod.merge_intent(snapshot, settings)

    assert intent == {
        "desired": "off",
        "autoconnect": True,
        "autoheal": False,
        "quiet": False,
        "theme": "dark",
        "youtube_via_vpn": False,
        "discord_via": "vpn",
    }
    assert snapshot["intent"] == intent


def test_load_fills_missing_sections(sandbox):
    path = paths.state_path(sandbox)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"schema": 2, "rev": 7, "vpn": {"state": "on"}}),
        encoding="utf-8",
    )

    snapshot = state_mod.load_state()

    assert snapshot["rev"] == 7
    assert snapshot["vpn"]["state"] == "on"
    assert "activity" in snapshot  # секция дополнена умолчанием
