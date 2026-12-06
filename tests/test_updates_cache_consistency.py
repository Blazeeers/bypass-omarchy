"""Единый источник проверки обновлений: CLI-кэш виден API и панели.

Таймер `omavpn-autoupdate` запускает `omavpn-updater --auto-json`, который
пишет `<cache>/updater.json`. Раньше API читал только `<state>/updates.json`,
и панель показывала outdated: [] после успешной проверки.
"""

from __future__ import annotations

from omavpn_core import api, paths, status, store, updater


def _write_cli_cache(root, checked: float = 1_796_500_000.0) -> None:
    path = paths.ensure_dir(paths.cache_dir(root)) / "updater.json"
    store.save_json(
        path,
        {
            "checked": checked,
            "partial": False,
            "updates": {
                "widget": {
                    "installed": "4.0.0-rc.1",
                    "latest": "4.0.0-rc.2",
                    "update": True,
                },
                "zapret": {
                    "installed": "1.0.0",
                    "latest": "1.0.1",
                    "update": True,
                },
                "tgwsproxy": {
                    "installed": "1.13.0",
                    "latest": "1.13.0",
                    "update": False,
                },
                "xray": {
                    "installed": "26.3.20",
                    "latest": "26.4.0",
                    "update": True,
                },
                "singbox": {
                    "installed": "1.14.1",
                    "latest": "1.14.1",
                    "update": False,
                },
            },
        },
    )


def test_cached_translates_cli_cache(tmp_path):
    _write_cli_cache(tmp_path)

    result = updater.cached(tmp_path)

    assert result["cached"] is True
    assert result["source"] == "cli-cache"
    assert set(result["outdated"]) == {"zapret", "xray-core"}
    assert result["program"]["outdated"] is True
    assert result["program"]["installed"] == "4.0.0-rc.1"
    assert result["components"]["tgws"]["outdated"] is False
    assert result["components"]["xray-core"]["latest"] == "26.4.0"
    assert result["components"]["tgws"]["installed"] == "1.13.0"


def test_api_updates_get_reads_timer_cache(tmp_path):
    _write_cli_cache(tmp_path)

    result = api.Api(root=tmp_path).call("updates.get")

    assert result["checked"] > 0
    assert result["program"]["outdated"] is True
    assert "xray-core" in result["outdated"]


def test_collect_state_prefers_v4_cache(monkeypatch, tmp_path):
    _write_cli_cache(tmp_path)
    # Скрипты статуса не запускаем: источник — кэш, а не subprocess.
    monkeypatch.setattr(status, "_run_json", lambda *a, **k: (None, "test"))

    result = status.collect_state(root=tmp_path)

    assert result["updates"]["checked"] > 0
    assert result["updates"]["program"]["outdated"] is True
    assert "zapret" in result["updates"]["outdated"]
    assert result["updates"]["components"]["zapret"]["outdated"] is True


def test_empty_cache_keeps_legacy_shape(tmp_path):
    """Нет проверок — collect_state отдаёт прежнюю (легаси) форму."""
    result = status.collect_state(root=tmp_path)

    assert result["updates"]["checked"] == 0
    assert result["updates"]["components"] == {}
    assert result["updates"]["outdated"] == []


def test_collect_state_adds_legacy_update_key_and_tolerates_missing_program(
    monkeypatch, tmp_path
):
    """Старый v4-кэш: checked строкой, нет program, есть только outdated."""
    path = paths.ensure_dir(paths.state_dir(tmp_path)) / "updates.json"
    store.save_json(
        path,
        {
            "checked": "1796500000",
            "components": {"zapret": {"installed": "1.0.0", "latest": "1.0.1",
                                      "outdated": True}},
            "outdated": ["zapret"],
        },
    )
    monkeypatch.setattr(status, "_run_json", lambda *a, **k: (None, "test"))

    result = status.collect_state(root=tmp_path)["updates"]

    assert result["checked"] == 1796500000.0
    assert result["components"]["zapret"]["outdated"] is True
    assert result["components"]["zapret"]["update"] is True
    assert "program" not in result, "отсутствующий program не выдумываем"
