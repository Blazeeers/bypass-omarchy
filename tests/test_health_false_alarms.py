"""Ложные тревоги health на живой машине (4.0.12).

1. zapret2 — обход ведёт он: legacy-строка ``zapret`` не может быть bad.
2. Прямой Telegram заблокирован провайдером — мост обязан слушать и работать,
   а не «ломаться» из-за блокировки (working=None, не False).
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
STATUS = REPO / "bin" / "bypass-status"


def _load(name: str):
    loader = importlib.machinery.SourceFileLoader(name, str(STATUS))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def _health_stubs(mod, monkeypatch) -> None:
    """Всё, кроме zapret, — заведомо здоровое и без сети."""
    monkeypatch.setattr(mod, "resolve_cli", lambda: ("", ""))
    monkeypatch.setattr(mod, "wan_iface", lambda: "wlan0")
    monkeypatch.setattr(mod, "vpn_status", lambda cli: {"running": False})
    monkeypatch.setattr(mod, "youtube_status",
                        lambda check_video=True: {"ok": True, "page": 200, "video": {}})
    monkeypatch.setattr(mod, "tgwsproxy_status", lambda **kwargs: {
        "listening": True, "working": True, "port": 1443})
    monkeypatch.setattr(mod, "versions_item", lambda: {
        "id": "versions", "name": "Версии", "state": "idle", "detail": ""})
    monkeypatch.setattr(mod, "_http", lambda *args, **kwargs: (200, 0.0, ""))
    monkeypatch.setattr(mod, "_omavpn_settings", lambda: {})


@pytest.mark.parametrize("zapret, expected_state, detail, verdict", [
    # Живой случай: служба активна → строка нейтральна, поломки нет.
    ({"service": "active", "mode": "", "testing": False},
     "idle", "обход ведёт zapret2", "ok"),
    # Подбор стратегии — штатная работа, не в вердикт.
    ({"service": "inactive", "mode": "", "testing": True},
     "tuning", "подбор", "tuning"),
    # autotune отключил обход намеренно.
    ({"service": "inactive", "mode": "off", "testing": False},
     "idle", "сеть чистая", "ok"),
    ({"service": "inactive", "mode": "vpn", "testing": False},
     "idle", "режим VPN", "ok"),
    # Мёртвый zapret2 не маскируется: сигнал остаётся в health.
    ({"service": "inactive", "mode": "", "testing": False},
     "bad", "zapret2 не работает", "bad"),
])
def test_legacy_zapret_line_follows_zapret2(
        sandbox, monkeypatch, zapret, expected_state, detail, verdict):
    """При zapret2 legacy-строка отражает его состояние, а не гасит его."""
    mod = _load(f"bypass_status_legacy_zapret_{expected_state}_{zapret['mode']}")
    _health_stubs(mod, monkeypatch)
    monkeypatch.setattr(mod, "zapret2_present", lambda: True)
    monkeypatch.setattr(mod, "zapret_status", lambda iface: dict(zapret))

    result = mod.run_health(heal_vpn=False)

    item = next(i for i in result["items"] if i["id"] == "zapret")
    assert item["state"] == expected_state, item
    assert detail in item["detail"], item
    assert result["verdict"] == verdict, result["summary"]


@pytest.mark.parametrize("zapret, expected_state, verdict", [
    # Без zapret2 работают прежние ветки legacy zapret.
    ({"service": "active", "mode": "3"}, "ok", "ok"),
    ({"service": "inactive", "mode": "", "testing": False}, "bad", "bad"),
    ({"service": "inactive", "mode": "off"}, "ok", "ok"),
    ({"service": "inactive", "mode": "vpn"}, "idle", "ok"),
    ({"service": "inactive", "mode": "", "testing": True}, "tuning", "tuning"),
])
def test_legacy_zapret_line_without_zapret2(
        sandbox, monkeypatch, zapret, expected_state, verdict):
    mod = _load(f"bypass_status_no_z2_{expected_state}_{zapret['mode']}_{zapret['service']}")
    _health_stubs(mod, monkeypatch)
    monkeypatch.setattr(mod, "zapret2_present", lambda: False)
    monkeypatch.setattr(mod, "zapret_status", lambda iface: dict(zapret))

    result = mod.run_health(heal_vpn=False)

    item = next(i for i in result["items"] if i["id"] == "zapret")
    assert item["state"] == expected_state, item
    assert result["verdict"] == verdict, result["summary"]


def _tgws_stubs(mod, monkeypatch, *, pids, listening, reachable, sandbox):
    monkeypatch.setattr(mod, "HOME", str(sandbox))
    monkeypatch.setattr(mod, "_tgws_pids", lambda: pids)
    monkeypatch.setattr(mod, "port_open", lambda port: listening)
    monkeypatch.setattr(mod, "tgws_reachable", lambda: {"reachable": reachable})
    monkeypatch.setattr(mod, "_tgws_churn", lambda pids_, log: {})


def test_blocked_direct_telegram_is_not_a_broken_bridge(sandbox, monkeypatch):
    """Мост слушает, прямой Telegram режет провайдер → working=None."""
    mod = _load("bypass_status_tgws_blocked")
    _tgws_stubs(mod, monkeypatch, pids=[123], listening=True,
                reachable=False, sandbox=sandbox)

    result = mod.tgwsproxy_status()

    assert result["running"] is True
    assert result["listening"] is True
    assert result["reachable"] is False, "факт блокировки не прячем"
    assert result["working"] is None
    assert "не проверена" in result["reason"]


def test_silent_port_still_means_broken_bridge(sandbox, monkeypatch):
    """Нет процесса/порта — вот это настоящая поломка: working=False."""
    mod = _load("bypass_status_tgws_silent")
    _tgws_stubs(mod, monkeypatch, pids=[123], listening=False,
                reachable=False, sandbox=sandbox)
    assert mod.tgwsproxy_status()["working"] is False

    _tgws_stubs(mod, monkeypatch, pids=[], listening=True,
                reachable=False, sandbox=sandbox)
    assert mod.tgwsproxy_status()["working"] is False


def test_reachable_bridge_works_without_vpn(sandbox, monkeypatch):
    mod = _load("bypass_status_tgws_reachable")
    _tgws_stubs(mod, monkeypatch, pids=[123], listening=True,
                reachable=True, sandbox=sandbox)

    result = mod.tgwsproxy_status()

    assert result["working"] is True
    assert result["reason"] == "ok"
