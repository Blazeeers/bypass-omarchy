"""Panic «Отключить всё» (Ф7a): честные шаги, без pkexec, чужой прокси не трогаем."""

from __future__ import annotations

from omavpn_core import config, panic


def _by_name(report):
    return {step["name"]: step["result"] for step in report["steps"]}


def test_steps_and_report(tmp_path):
    calls = []
    actions = {
        "vpn_stop": lambda: calls.append("vpn") or {"ok": True},
        "tgws_stop": lambda: calls.append("tgws"),
        "zapret_stop": lambda: {"ok": False, "needs_privileges": True,
                                "reason": "нужен root"},
    }
    report = panic.disable_all(actions, root=tmp_path, probe=lambda: True)
    results = _by_name(report)
    assert results["vpn"] == "done"
    assert results["tgws"] == "done"
    assert results["zapret"] == "skipped"  # без pkexec
    assert results["internet"] == "done"
    assert calls == ["vpn", "tgws"]


def test_autoconnect_disabled(tmp_path):
    config.save_settings({"autoconnect": True}, tmp_path)
    panic.disable_all({"vpn_stop": lambda: None}, root=tmp_path, probe=lambda: True)
    assert config.load_settings(tmp_path).data["autoconnect"] is False


def test_missing_handler_is_skipped(tmp_path):
    report = panic.disable_all({}, root=tmp_path, probe=lambda: None)
    results = _by_name(report)
    assert results["vpn"] == "skipped"
    assert results["zapret"] == "skipped"


def test_failed_step_marks_not_ok(tmp_path):
    report = panic.disable_all(
        {"vpn_stop": lambda: {"ok": False, "error": "boom"}},
        root=tmp_path, probe=lambda: True,
    )
    assert report["ok"] is False
    assert _by_name(report)["vpn"] == "failed"
