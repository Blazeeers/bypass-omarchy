"""Фактический путь Telegram — по его активным соединениям (`ss -tnp`)."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import subprocess
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parents[1] / "bin" / "omavpn"


def _load_omavpn():
    # У файла нет расширения .py, поэтому нужен явный SourceFileLoader.
    loader = importlib.machinery.SourceFileLoader("omavpn_cli", str(BIN))
    spec = importlib.util.spec_from_loader("omavpn_cli", loader)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def omavpn(tmp_path, monkeypatch):
    module = _load_omavpn()
    # Порт моста берётся из конфига; в тесте фиксируем 1443.
    cfg = tmp_path / "tgws.json"
    cfg.write_text('{"port": 1443}', encoding="utf-8")
    monkeypatch.setattr(module, "TGWS_CONFIG_FILE", str(cfg))
    return module


def _fake_ss(monkeypatch, output: str) -> None:
    def fake_run(cmd, **kwargs):
        assert cmd[:2] == ["ss", "-tnp"]
        return subprocess.CompletedProcess(cmd, 0, stdout=output, stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)


def test_telegram_via_socks5(omavpn, monkeypatch):
    _fake_ss(monkeypatch,
             'ESTAB 0 0 127.0.0.1:33326 127.0.0.1:10808 '
             'users:(("Telegram",pid=2186,fd=43))\n')

    assert omavpn.telegram_proxy_usage() == "socks5"


def test_telegram_via_tgws(omavpn, monkeypatch):
    _fake_ss(monkeypatch,
             'ESTAB 0 0 127.0.0.1:40122 127.0.0.1:1443 '
             'users:(("telegram-desktop",pid=2186,fd=51))\n')

    assert omavpn.telegram_proxy_usage() == "tgws"


def test_tgws_wins_when_both(omavpn, monkeypatch):
    _fake_ss(monkeypatch,
             'ESTAB 0 0 127.0.0.1:33326 127.0.0.1:10808 '
             'users:(("Telegram",pid=2186,fd=43))\n'
             'ESTAB 0 0 127.0.0.1:40122 127.0.0.1:1443 '
             'users:(("Telegram",pid=2186,fd=51))\n')

    assert omavpn.telegram_proxy_usage() == "tgws"


def test_no_telegram_connections(omavpn, monkeypatch):
    _fake_ss(monkeypatch,
             'ESTAB 0 0 127.0.0.1:50000 127.0.0.1:10808 '
             'users:(("firefox",pid=999,fd=7))\n')

    assert omavpn.telegram_proxy_usage() == ""


def test_ss_missing(omavpn, monkeypatch):
    def fake_run(cmd, **kwargs):
        raise FileNotFoundError("ss: not found")

    monkeypatch.setattr(subprocess, "run", fake_run)

    assert omavpn.telegram_proxy_usage() == ""
