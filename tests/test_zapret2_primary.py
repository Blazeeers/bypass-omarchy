"""zapret2 — основной обход: omavpn не читает legacy-кэш zapret-autotune.

При установленном /opt/zapret2 режим стратегии берётся из публичной сводки
`zapret2-strategy status` (ok / no-strategy с проверкой свежести), а сервис —
zapret2.service. Без zapret2 всё по-прежнему на legacy-стеке.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from test_fix_tun_health import _load


def _strategy_bin(tmp_path: Path, line: str) -> Path:
    path = tmp_path / "zapret2-strategy"
    path.write_text(f"#!/bin/sh\nprintf '%s\\n' '{line}'\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def _cli(tmp_path, sandbox, monkeypatch, name, line, *, zapret2=True,
         service_active=True):
    monkeypatch.setenv("HOME", str(sandbox))
    z2 = tmp_path / "opt-zapret2"
    if zapret2:
        z2.mkdir(exist_ok=True)
    monkeypatch.setenv("ZAPRET2_DIR_OVERRIDE", str(z2))
    monkeypatch.setenv("ZAPRET2_STRATEGY_BIN", str(_strategy_bin(tmp_path, line)))
    mod = _load(name, "bin/omavpn")
    if service_active:
        monkeypatch.setattr(mod, "zapret_service_active", lambda: True)
    return mod


def test_strategy_mode_ok_from_zapret2_status(tmp_path, sandbox, monkeypatch):
    line = f"wlan0 wifi-Lab ok {int(time.time())}"
    mod = _cli(tmp_path, sandbox, monkeypatch, "omavpn_z2_mode_ok", line)

    assert mod._zapret2_present() is True
    assert mod._strategy_mode() == "ok"
    assert mod.zapret_active() is True


def test_strategy_mode_no_strategy_means_no_bypass(tmp_path, sandbox, monkeypatch):
    line = f"wlan0 wifi-Lab no-strategy {int(time.time())}"
    mod = _cli(tmp_path, sandbox, monkeypatch, "omavpn_z2_mode_none", line)

    assert mod._strategy_mode() == "no-strategy"
    assert mod.zapret_active() is False


def test_strategy_mode_stale_or_missing_returns_none(tmp_path, sandbox, monkeypatch):
    stale = f"wlan0 wifi-Lab ok {int(time.time()) - 4000}"
    mod = _cli(tmp_path, sandbox, monkeypatch, "omavpn_z2_mode_stale", stale)
    assert mod._strategy_mode() is None

    missing = "wlan0 wifi-Lab"
    mod = _cli(tmp_path, sandbox, monkeypatch, "omavpn_z2_mode_missing", missing)
    assert mod._strategy_mode() is None


def test_youtube_probe_treats_no_strategy_as_disabled_bypass(
        tmp_path, sandbox, monkeypatch):
    line = f"wlan0 wifi-Lab no-strategy {int(time.time())}"
    mod = _cli(tmp_path, sandbox, monkeypatch, "omavpn_z2_yt_nostrategy", line)
    monkeypatch.setattr(mod, "youtube_path_now",
                        lambda: {"path": "proxy", "source": "final"})
    monkeypatch.setattr(mod, "youtube_group_state", lambda over=None: {
        "group": ["youtube.com"], "proxied": [], "ours": [],
        "zapret_active": False})

    res = mod.youtube_direct_ok()

    assert res["probed"] is False and res["direct_ok"] is False, res
    assert "no-strategy" in res["reason"], res["reason"]


def test_zapret_service_active_uses_zapret2_unit(tmp_path, sandbox, monkeypatch):
    mod = _cli(tmp_path, sandbox, monkeypatch, "omavpn_z2_unit",
               f"wlan0 wifi-Lab ok {int(time.time())}", service_active=False)
    calls: list[list[str]] = []

    class Done:
        returncode = 0

    def fake_run(cmd, **kwargs):
        calls.append([str(x) for x in cmd])
        return Done()

    monkeypatch.setattr(mod.subprocess, "run", fake_run)

    assert mod.zapret_service_active() is True
    assert calls and calls[0][-1] == "zapret2.service", calls


def test_zapret_service_active_legacy_without_zapret2(sandbox, monkeypatch):
    monkeypatch.setenv("HOME", str(sandbox))
    monkeypatch.setenv("ZAPRET2_DIR_OVERRIDE", str(sandbox / "no-zapret2"))
    mod = _load("omavpn_z1_unit", "bin/omavpn")
    calls: list[list[str]] = []

    class Done:
        returncode = 0

    def fake_run(cmd, **kwargs):
        calls.append([str(x) for x in cmd])
        return Done()

    monkeypatch.setattr(mod.subprocess, "run", fake_run)

    assert mod._zapret2_present() is False
    assert mod.zapret_service_active() is True
    assert calls and calls[0][-1] == "zapret.service", calls
