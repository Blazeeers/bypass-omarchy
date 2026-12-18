"""VPN сам поднимается, когда подписка появилась/обновилась.

Инцидент 14.12.2026: установщик запустил агент до ввода URL подписки, первый
автостарт упал «нет данных подписки», а после сохранения URL VPN остался
выключен до ручного `omavpn on`. Здесь проверяем, что `update` и
`subscription set/ask` поднимают туннель сами, но уважают ручной off и
desired_mode=off.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CLI = REPO_ROOT / "bin" / "omavpn"
URL = "https://sub.example.com/token-SECRET-123"
CONFIGS = [{
    "remarks": "Тест",
    "outbounds": [{
        "tag": "node-1",
        "protocol": "vless",
        "settings": {"vnext": [{"address": "203.0.113.7", "port": 443}]},
        "streamSettings": {},
    }],
}]


def _load_cli():
    loader = importlib.machinery.SourceFileLoader("omavpn_cli_autostart", str(CLI))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    plugin = importlib.util.module_from_spec(spec)
    loader.exec_module(plugin)
    return plugin


def _prep(monkeypatch, cli):
    cli.XRAY_BIN.parent.mkdir(parents=True, exist_ok=True)
    cli.XRAY_BIN.write_text("#!/bin/sh\n", encoding="utf-8")
    cli.XRAY_BIN.chmod(0o755)
    cli.SB_BIN.write_text("#!/bin/sh\n", encoding="utf-8")
    cli.SB_BIN.chmod(0o755)
    monkeypatch.setattr(cli, "is_on", lambda: False)
    monkeypatch.setattr(cli, "is_running_any", lambda: False)
    called = []

    def fake_on(*args, **kwargs):
        called.append((args, kwargs))
        return {"ok": True, "running": True}

    monkeypatch.setattr(cli, "cmd_on", fake_on)
    return called


def _fake_update(cli, stamp=1.0):
    def update():
        cli.save_json(cli.SUBFILE, {"updated": stamp, "configs": CONFIGS})
        return CONFIGS

    return update


def _run(cli, argv):
    try:
        return cli.main(argv)
    except SystemExit as exc:
        return int(exc.code or 0)


def test_subscription_ask_autostarts_vpn(sandbox, monkeypatch, capsys):
    cli = _load_cli()
    called = _prep(monkeypatch, cli)
    monkeypatch.setattr(cli, "_read_subscription_url", lambda: URL)
    monkeypatch.setattr(cli, "update_sub", _fake_update(cli))

    assert _run(cli, ["--json", "subscription", "ask"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["started"] is True
    assert len(called) == 1, "после сохранения подписки VPN должен подняться сам"
    assert URL not in json.dumps(payload)


def test_update_autostarts_vpn_when_subscription_loaded(sandbox, monkeypatch, capsys):
    cli = _load_cli()
    called = _prep(monkeypatch, cli)
    cli.SUBSCRIBER = None
    cli.SUBSCRIPTION_FILE.parent.mkdir(parents=True, exist_ok=True)
    cli.SUBSCRIPTION_FILE.write_text(URL + "\n", encoding="utf-8")
    monkeypatch.setattr(cli, "update_sub", _fake_update(cli, stamp=2.0))

    assert _run(cli, ["--json", "update"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["started"] is True
    assert len(called) == 1, "omavpn update после падения автостарта должен поднять VPN"


def test_manual_off_blocks_autostart(sandbox, monkeypatch, capsys):
    cli = _load_cli()
    called = _prep(monkeypatch, cli)
    cli.SESSION.parent.mkdir(parents=True, exist_ok=True)
    cli.SESSION.write_text(json.dumps({"state": "off"}), encoding="utf-8")
    cli.SUBSCRIPTION_FILE.parent.mkdir(parents=True, exist_ok=True)
    cli.SUBSCRIPTION_FILE.write_text(URL + "\n", encoding="utf-8")
    monkeypatch.setattr(cli, "update_sub", _fake_update(cli))

    assert _run(cli, ["--json", "update"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["started"] is False
    assert called == [], "ручной off нельзя перебивать автостартом"


def test_desired_mode_off_blocks_autostart(sandbox, monkeypatch, capsys):
    cli = _load_cli()
    called = _prep(monkeypatch, cli)
    cli.SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    cli.SETTINGS.write_text(json.dumps({"desired_mode": "off"}), encoding="utf-8")
    cli.SUBSCRIPTION_FILE.parent.mkdir(parents=True, exist_ok=True)
    cli.SUBSCRIPTION_FILE.write_text(URL + "\n", encoding="utf-8")
    monkeypatch.setattr(cli, "update_sub", _fake_update(cli))

    assert _run(cli, ["--json", "update"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["started"] is False
    assert called == []
