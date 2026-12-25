"""Автообновление подписки и защита выбора от съезда индексов (4.2.1).

Инцидент 23.12.2026: подписка обновлялась только вручную `omavpn update`,
после чего `profile_index=13` из «🇩🇪 Германия 1» стал «🇯🇵 Японией» с мёртвой
нодой, и VPN упал с «TUN поднят, но трафик через него не идёт».

Здесь проверяем: настройки/миграцию, восстановление выбора по имени профиля и
тегу сервера, fallback при исчезновении профиля и мёртвой ноде, безопасный
авто-режим `update --auto` (порог, занятый лок, ошибка сети, счастливый путь)
и наличие юнитов таймера в установщике. Всё в песочнице OMAVPN_ROOT.
"""

from __future__ import annotations

import fcntl
import importlib.machinery
import importlib.util
import json
import os
import time
from pathlib import Path

import pytest

from omavpn_core import config, paths, support

REPO_ROOT = Path(__file__).resolve().parents[1]
CLI = REPO_ROOT / "bin" / "omavpn"
INSTALL = REPO_ROOT / "install.sh"
UNINSTALL = REPO_ROOT / "uninstall.sh"


# --------------------------------------------------------------------------- #
# песочница CLI
# --------------------------------------------------------------------------- #

def _load_cli(name: str = "omavpn_cli_subupdate"):
    loader = importlib.machinery.SourceFileLoader(name, str(CLI))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    module._ctrl_lock["depth"] = 0
    return module


def _node(tag: str, address: str = "203.0.113.7") -> dict:
    return {
        "tag": tag,
        "protocol": "vless",
        "settings": {"vnext": [{"address": address, "port": 443}]},
        "streamSettings": {},
    }


def _profile(remarks: str, *tags: str) -> dict:
    return {
        "remarks": remarks,
        "outbounds": [_node(t) for t in (tags or ("auto-node",))],
    }


def _run(cli, argv: list[str]) -> int:
    try:
        return cli.main(argv)
    except SystemExit as exc:
        return int(exc.code or 0)


@pytest.fixture()
def cli(sandbox):
    return _load_cli()


# --------------------------------------------------------------------------- #
# settings.json: новые поля и миграция старых файлов
# --------------------------------------------------------------------------- #

def test_config_defaults_include_subscription_update(sandbox):
    data = config.default_settings()

    assert data["subscription_update_hours"] == 24
    assert data["profile_name"] == ""
    assert data["node_tag"] == ""


def test_old_settings_with_only_profile_index_are_readable(sandbox):
    path = paths.settings_path(sandbox)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"profile_index": 2, "node_index": 3}),
                    encoding="utf-8")

    loaded = config.load_settings()

    assert loaded.ok is True
    assert loaded.data["profile_index"] == 2
    assert loaded.data["node_index"] == 3
    assert loaded.data["profile_name"] == ""
    assert loaded.data["node_tag"] == ""
    assert loaded.data["subscription_update_hours"] == 24


def test_subscription_update_hours_is_validated(sandbox):
    for bad in ("много", -1, True, 1.5):
        payload = config.default_settings()
        payload["subscription_update_hours"] = bad
        with pytest.raises(config.SettingsError) as excinfo:
            config.save_settings(payload)
        assert "subscription_update_hours" in str(excinfo.value)

    payload = config.default_settings()
    payload["subscription_update_hours"] = 0
    assert config.save_settings(payload)["subscription_update_hours"] == 0


def test_selection_identity_fields_are_optional_and_validated(sandbox):
    payload = config.default_settings()
    payload["profile_name"] = "🇩🇪 Германия 1"
    payload["node_tag"] = "de-1"
    written = config.save_settings(payload)
    assert written["profile_name"] == "🇩🇪 Германия 1"
    assert written["node_tag"] == "de-1"

    for key in ("profile_name", "node_tag"):
        bad = config.default_settings()
        bad[key] = ["не строка"]
        with pytest.raises(config.SettingsError):
            config.save_settings(bad)

    # Мусор при чтении не роняет запуск: поле пустое, индекс сохраняется.
    path = paths.settings_path(sandbox)
    path.write_text(json.dumps({"profile_index": 1, "profile_name": 42,
                                "node_tag": None}), encoding="utf-8")
    loaded = config.load_settings().data
    assert loaded["profile_index"] == 1
    assert loaded["profile_name"] == ""
    assert loaded["node_tag"] == ""


# --------------------------------------------------------------------------- #
# resolve_selection_after_update: чистые сценарии
# --------------------------------------------------------------------------- #

def test_shifted_indices_restore_by_profile_name_and_node_tag(cli):
    old = [
        _profile("🇵🇱 Польша", "pl-1"),
        _profile("🇩🇪 Германия 1", "de-1", "de-2"),
    ]
    new = [
        _profile("🇵🇱 Польша", "pl-1"),
        _profile("🇯🇵 Япония", "jp-1"),
        _profile("🇫🇷 Франция", "fr-1"),
        _profile("🇩🇪 Германия 1", "de-1", "de-2"),
    ]
    # Старый файл настроек: только индексы, без новых полей.
    saved = {"profile_index": 1, "node_index": 1,
             "profile_name": "", "node_tag": ""}

    res = cli.resolve_selection_after_update(new, old, saved)

    assert res["profile_index"] == 3, "должны найти «Германию 1» по имени"
    assert res["node_index"] == 1
    assert res["profile_name"] == "🇩🇪 Германия 1"
    assert res["node_tag"] == "de-2"
    assert res["fallback"] == ""
    assert res["changed"] is True
    assert "Япония" not in json.dumps(res, ensure_ascii=False)


def test_identity_from_settings_works_without_old_cache(cli):
    new = [
        _profile("🇯🇵 Япония", "jp-1"),
        _profile("🇩🇪 Германия 1", "de-1", "de-2"),
    ]
    saved = {"profile_index": 0, "node_index": 0,
             "profile_name": "🇩🇪 Германия 1", "node_tag": "de-2"}

    res = cli.resolve_selection_after_update(new, None, saved)

    assert res["profile_index"] == 1
    assert res["node_index"] == 1
    assert res["fallback"] == ""


def test_duplicate_profile_name_prefers_previous_index(cli):
    new = [
        _profile("🇩🇪 Германия 1", "de-a"),
        _profile("🇩🇪 Германия 1", "de-b"),
    ]
    saved = {"profile_index": 1, "node_index": 0,
             "profile_name": "🇩🇪 Германия 1", "node_tag": "de-b"}

    res = cli.resolve_selection_after_update(new, None, saved)

    assert res["profile_index"] == 1
    assert res["node_index"] == 0


def test_missing_profile_falls_back_to_automatic_vip(cli, sandbox):
    old = [_profile("🇩🇪 Германия 1", "de-1")]
    new = [
        _profile("🇯🇵 Япония", "jp-1"),
        _profile("Автоматический выбор VIP", "auto-1", "auto-2"),
    ]
    saved = {"profile_index": 0, "node_index": 0,
             "profile_name": "🇩🇪 Германия 1", "node_tag": "de-1"}

    res = cli.resolve_selection_after_update(new, old, saved)

    assert res["profile_index"] == 1, "fallback — «Автоматический выбор VIP»"
    assert res["node_index"] == -1, "на авто-профиле берём авто-ноду"
    assert res["fallback"] == "profile_missing"
    assert "Германия 1" in res["reason"]
    assert "Автоматический выбор VIP" in res["reason"]

    # И сохранение причины в state/selection.json.
    cli.save_json(cli.SUBFILE, {"updated": 1.0, "configs": new})
    cli.save_json(cli.SETTINGS, saved)
    applied = cli.apply_selection_after_update(new, old)
    assert applied["fallback"] == "profile_missing"
    saved_settings = json.loads(cli.SETTINGS.read_text(encoding="utf-8"))
    assert saved_settings["profile_index"] == 1
    assert saved_settings["node_index"] == -1
    assert saved_settings["profile_name"] == "Автоматический выбор VIP"
    marker = json.loads(cli.SELECTION_STATE.read_text(encoding="utf-8"))
    assert marker["reason"] == applied["reason"]
    assert marker["from"]["profile_name"] == "🇩🇪 Германия 1"
    assert marker["to"]["profile_name"] == "Автоматический выбор VIP"


def test_missing_node_tag_falls_back_to_auto_in_same_profile(cli):
    old = [_profile("🇩🇪 Германия 1", "de-1", "de-2")]
    new = [_profile("🇩🇪 Германия 1", "de-1", "de-3")]
    saved = {"profile_index": 0, "node_index": 1,
             "profile_name": "🇩🇪 Германия 1", "node_tag": "de-2"}

    res = cli.resolve_selection_after_update(new, old, saved)

    assert res["profile_index"] == 0
    assert res["node_index"] == -1
    assert res["fallback"] == "node_missing"
    assert "de-2" in res["reason"]


def test_legacy_out_of_range_index_falls_back(cli):
    new = [
        _profile("🇯🇵 Япония", "jp-1"),
        _profile("Автоматический выбор VIP", "auto-1"),
    ]
    saved = {"profile_index": 13, "node_index": -1,
             "profile_name": "", "node_tag": ""}

    res = cli.resolve_selection_after_update(new, None, saved)

    assert res["profile_index"] == 1
    assert res["node_index"] == -1
    assert res["fallback"] == "index_out_of_range"
    assert res["changed"] is True


def test_happy_path_unchanged_keeps_selection(cli):
    same = [
        _profile("🇵🇱 Польша", "pl-1"),
        _profile("🇩🇪 Германия 1", "de-1", "de-2"),
    ]
    saved = {"profile_index": 1, "node_index": 1,
             "profile_name": "🇩🇪 Германия 1", "node_tag": "de-2"}

    res = cli.resolve_selection_after_update(same, same, saved)

    assert res["changed"] is False
    assert res["profile_index"] == 1
    assert res["node_index"] == 1
    assert res["fallback"] == ""
    assert res["reason"] == ""


# --------------------------------------------------------------------------- #
# Мёртвая нода при применении
# --------------------------------------------------------------------------- #

def test_dead_node_retries_on_automatic_profile(cli, monkeypatch):
    configs = [
        _profile("🇩🇪 Германия 1", "de-1"),
        _profile("Автоматический выбор VIP", "auto-1", "auto-2"),
    ]
    cli.save_json(cli.SUBFILE, {"updated": 1.0, "configs": configs})
    cli.save_json(cli.SETTINGS, {
        "profile_index": 0, "node_index": 0,
        "profile_name": "🇩🇪 Германия 1", "node_tag": "de-1",
    })
    calls = []

    def fake_on(*args, **kwargs):
        calls.append((args, kwargs))
        if len(calls) == 1:
            raise RuntimeError("TUN поднят, но трафик через него не идёт: журнал")
        return {"ok": True, "running": True}

    monkeypatch.setattr(cli, "cmd_on", fake_on)

    ok, error, fallback = cli._cmd_on_with_fallback(quiet=True)

    assert ok is True, error
    assert len(calls) == 2, "должен быть ровно один повтор на авто-профиле"
    assert "Автоматический выбор VIP" in fallback
    saved = json.loads(cli.SETTINGS.read_text(encoding="utf-8"))
    assert saved["profile_index"] == 1
    assert saved["node_index"] == -1
    assert saved["profile_name"] == "Автоматический выбор VIP"
    marker = json.loads(cli.SELECTION_STATE.read_text(encoding="utf-8"))
    assert "Автоматический выбор VIP" in marker["reason"]


def test_dead_node_second_failure_reports_error_and_no_loop(cli, monkeypatch):
    configs = [
        _profile("🇩🇪 Германия 1", "de-1"),
        _profile("Автоматический выбор VIP", "auto-1"),
    ]
    cli.save_json(cli.SUBFILE, {"updated": 1.0, "configs": configs})
    cli.save_json(cli.SETTINGS, {
        "profile_index": 0, "node_index": 0,
        "profile_name": "🇩🇪 Германия 1", "node_tag": "de-1",
    })
    calls = []

    def fake_on(*args, **kwargs):
        calls.append((args, kwargs))
        raise RuntimeError("TUN поднят, но трафик через него не идёт: журнал")

    monkeypatch.setattr(cli, "cmd_on", fake_on)

    ok, error, fallback = cli._cmd_on_with_fallback(quiet=True)

    assert ok is False
    assert len(calls) == 2
    assert "повтор на «Автоматический выбор VIP»" in error
    assert fallback
    saved = json.loads(cli.SETTINGS.read_text(encoding="utf-8"))
    assert saved["profile_index"] == 1


def test_non_node_error_does_not_switch_profile(cli, monkeypatch):
    configs = [
        _profile("🇩🇪 Германия 1", "de-1"),
        _profile("Автоматический выбор VIP", "auto-1"),
    ]
    cli.save_json(cli.SUBFILE, {"updated": 1.0, "configs": configs})
    cli.save_json(cli.SETTINGS, {
        "profile_index": 0, "node_index": 0,
        "profile_name": "🇩🇪 Германия 1", "node_tag": "de-1",
    })
    calls = []

    def fake_on(*args, **kwargs):
        calls.append((args, kwargs))
        raise RuntimeError("физический default route не появился за 20 с")

    monkeypatch.setattr(cli, "cmd_on", fake_on)

    ok, error, fallback = cli._cmd_on_with_fallback(quiet=True)

    assert ok is False
    assert len(calls) == 1
    assert fallback == ""
    saved = json.loads(cli.SETTINGS.read_text(encoding="utf-8"))
    assert saved["profile_index"] == 0


# --------------------------------------------------------------------------- #
# update --auto и ручной update
# --------------------------------------------------------------------------- #

def _seed_settings(cli, **kw) -> None:
    data = {"subscription_update_hours": 24}
    data.update(kw)
    cli.save_json(cli.SETTINGS, data)


def test_auto_disabled_by_zero_timeout_does_not_touch_network(cli, monkeypatch):
    _seed_settings(cli, subscription_update_hours=0)

    def boom():
        raise AssertionError("сеть не должна зваться при subscription_update_hours=0")

    monkeypatch.setattr(cli, "update_sub", boom)

    res = cli.auto_update_subscription()

    assert res["ok"] is True
    assert res["skipped"] == "disabled"
    assert res["changed"] is False


def test_auto_skips_when_interval_not_elapsed(cli, monkeypatch):
    _seed_settings(cli, subscription_update_hours=24)
    cli.save_json(cli.SUBUPDATE_STATE, {"checked": time.time()})

    def boom():
        raise AssertionError("интервал не прошёл — сеть не зовём")

    monkeypatch.setattr(cli, "update_sub", boom)

    res = cli.auto_update_subscription()

    assert res["ok"] is True
    assert res["skipped"] == "interval"
    assert res["next_check"] > time.time()


def test_auto_skips_when_ctrl_lock_busy(cli, monkeypatch):
    _seed_settings(cli, subscription_update_hours=24)
    cli.STATE.mkdir(parents=True, exist_ok=True)
    fd = os.open(cli.CTRL_LOCK, os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        def boom():
            raise AssertionError("при занятом ctrl.lock в сеть не ходим")

        monkeypatch.setattr(cli, "update_sub", boom)
        res = cli.auto_update_subscription()
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)

    assert res["ok"] is True
    assert res["skipped"] == "busy"
    assert res["changed"] is False


def test_auto_network_error_keeps_state_intact(cli, monkeypatch):
    _seed_settings(cli, profile_index=0, node_index=0)
    old = {"updated": 10.0, "configs": [_profile("🇩🇪 Германия 1", "de-1")]}
    cli.save_json(cli.SUBFILE, old)
    before_sub = cli.SUBFILE.read_text(encoding="utf-8")
    before_settings = cli.SETTINGS.read_text(encoding="utf-8")

    def broken():
        raise RuntimeError("сеть недоступна: timed out")

    monkeypatch.setattr(cli, "update_sub", broken)
    monkeypatch.setattr(cli, "cmd_on", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("VPN не должен трогаться при ошибке сети")))

    res = cli.auto_update_subscription()

    assert res["ok"] is False
    assert "состояние не тронуто" in res["error"]
    assert cli.SUBFILE.read_text(encoding="utf-8") == before_sub
    assert cli.SETTINGS.read_text(encoding="utf-8") == before_settings
    marker = json.loads(cli.SUBUPDATE_STATE.read_text(encoding="utf-8"))
    assert marker["ok"] is False
    assert "сеть недоступна" in marker["error"]


def test_auto_unchanged_does_not_restart_vpn(cli, monkeypatch):
    _seed_settings(cli, profile_index=0, node_index=0)
    configs = [_profile("🇩🇪 Германия 1", "de-1")]
    cli.save_json(cli.SUBFILE, {"updated": 10.0, "configs": configs})

    def same():
        return configs

    monkeypatch.setattr(cli, "update_sub", same)
    monkeypatch.setattr(cli, "is_on", lambda: True)
    monkeypatch.setattr(cli, "is_running_any", lambda: True)
    monkeypatch.setattr(cli, "cmd_on", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("подписка не изменилась — VPN перезапускать нельзя")))

    res = cli.auto_update_subscription()

    assert res["ok"] is True
    assert res["changed"] is False
    assert res["restarted"] is False
    assert res["started"] is False
    marker = json.loads(cli.SUBUPDATE_STATE.read_text(encoding="utf-8"))
    assert marker["ok"] is True
    assert marker["applied"] == 10.0


def test_auto_changed_applies_shifted_selection_and_restarts(cli, monkeypatch):
    _seed_settings(cli, profile_index=0, node_index=0)
    old_configs = [_profile("🇩🇪 Германия 1", "de-1")]
    new_configs = [
        _profile("🇯🇵 Япония", "jp-1"),
        _profile("🇩🇪 Германия 1", "de-1", "de-2"),
    ]
    cli.save_json(cli.SUBFILE, {"updated": 10.0, "configs": old_configs})
    cli.save_json(cli.SESSION, {"state": "on", "generation": "g",
                                "profile_index": 0, "node_index": 0,
                                "mode": "tun"})

    def changed():
        cli.save_json(cli.SUBFILE, {"updated": 20.0, "configs": new_configs})
        return new_configs

    called = []

    def fake_on(*args, **kwargs):
        called.append((args, kwargs))
        return {"ok": True, "running": True}

    monkeypatch.setattr(cli, "update_sub", changed)
    monkeypatch.setattr(cli, "is_on", lambda: True)
    monkeypatch.setattr(cli, "is_running_any", lambda: True)
    monkeypatch.setattr(cli, "_runtime_dict", lambda: {"running": True})
    monkeypatch.setattr(cli, "cmd_on", fake_on)

    res = cli.auto_update_subscription()

    assert res["ok"] is True
    assert res["changed"] is True
    assert res["restarted"] is True
    assert len(called) == 1
    saved = json.loads(cli.SETTINGS.read_text(encoding="utf-8"))
    assert saved["profile_index"] == 1, "выбор восстановлен по имени профиля"
    assert saved["node_index"] == 0
    assert saved["profile_name"] == "🇩🇪 Германия 1"
    assert saved["node_tag"] == "de-1"
    marker = json.loads(cli.SUBUPDATE_STATE.read_text(encoding="utf-8"))
    assert marker["applied"] == 20.0
    assert marker["ok"] is True


def test_manual_update_shifted_indices_do_not_switch_to_foreign_profile(
        cli, monkeypatch, capsys):
    _seed_settings(cli, profile_index=0, node_index=0)
    old_configs = [_profile("🇩🇪 Германия 1", "de-1")]
    new_configs = [
        _profile("🇯🇵 Япония", "jp-1"),
        _profile("🇩🇪 Германия 1", "de-1"),
    ]
    cli.save_json(cli.SUBFILE, {"updated": 10.0, "configs": old_configs})

    def changed():
        cli.save_json(cli.SUBFILE, {"updated": 20.0, "configs": new_configs})
        return new_configs

    called = []
    monkeypatch.setattr(cli, "update_sub", changed)
    monkeypatch.setattr(cli, "is_on", lambda: True)
    monkeypatch.setattr(cli, "is_running_any", lambda: True)
    monkeypatch.setattr(cli, "_runtime_dict", lambda: {"running": True})
    monkeypatch.setattr(cli, "cmd_on",
                        lambda *a, **k: called.append(a) or {"ok": True})

    rc = _run(cli, ["--json", "update"])

    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["changed"] is True
    assert payload["restarted"] is True
    assert len(called) == 1
    saved = json.loads(cli.SETTINGS.read_text(encoding="utf-8"))
    assert saved["profile_index"] == 1, "не должен остаться на «Японии» (индекс 0)"
    assert saved["profile_name"] == "🇩🇪 Германия 1"
    assert payload["selection"]["profile_name"] == "🇩🇪 Германия 1"


def test_main_update_auto_returns_json_and_rc(cli, capsys):
    _seed_settings(cli, subscription_update_hours=0)

    rc = _run(cli, ["--json", "update", "--auto"])

    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["auto"] is True
    assert payload["skipped"] == "disabled"


# --------------------------------------------------------------------------- #
# Установщик, удаление, контракт
# --------------------------------------------------------------------------- #

def test_install_sh_ships_subscription_update_timer():
    install = INSTALL.read_text(encoding="utf-8")
    uninstall = UNINSTALL.read_text(encoding="utf-8")

    service_start = install.index(
        'write_unit "$HOME_DIR/.config/systemd/user/omavpn-subupdate.service"')
    timer_start = install.index(
        'write_unit "$HOME_DIR/.config/systemd/user/omavpn-subupdate.timer"')
    assert service_start < timer_start
    block = install[service_start:timer_start + 800]
    assert "%h/.local/bin/omavpn --json update --auto" in block
    assert "OnUnitInactiveSec=24h" in block
    assert "Persistent=true" in block
    assert "KillMode=process" in block, "перезапуск VPN живёт в cgroup юнита"
    assert "systemctl --user enable --now omavpn-subupdate.timer" in install
    assert "Не удалось включить omavpn-subupdate.timer" in install
    # vpn_timers_ready-гейт и предупреждение, если runtime не готов.
    assert "omavpn-subupdate.timer НЕ включён" in install
    # uninstall не оставляет включённый таймер на удалённый CLI.
    assert "omavpn-subupdate.timer" in uninstall
    assert "omavpn-subupdate.service" in uninstall


def test_support_units_include_subscription_update_timer():
    assert "omavpn-subupdate.timer" in support.SUPPORTED_UNITS
    from omavpn_core import profile_snapshot

    assert "omavpn-subupdate.service" in profile_snapshot._USER_UNITS
    assert "omavpn-subupdate.timer" in profile_snapshot._USER_UNITS
