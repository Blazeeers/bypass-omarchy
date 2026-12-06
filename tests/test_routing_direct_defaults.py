"""Стандартные исключения маршрутизации: работают у всех без правки файлов.

Steam Remote Play не работает через туннель: клиент соединяется с пиром по IP,
а steamwebhelper определяет «домашнюю сеть» по внешнему адресу. Через VPN Steam
видит зарубежный IP и отказывается стримить («трансляция вне дома»). Поэтому
имена процессов Steam и локальные подсети должны попадать в конфиг sing-box
из коробки, а не только после ручной правки direct_processes.txt.

Тест загружает CLI как модуль с подменённым HOME: реальные конфиг и состояние
пользователя не читаются.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import itertools
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
CLI = REPO_ROOT / "bin" / "omavpn"

_counter = itertools.count()


def _load_cli():
    name = f"omavpn_cli_test_{next(_counter)}"
    loader = importlib.machinery.SourceFileLoader(name, str(CLI))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.fixture()
def cli(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return _load_cli()


def test_steam_processes_are_builtin(cli):
    """Steam идёт мимо туннеля даже без direct_processes.txt."""
    assert cli.direct_processes() == cli.BUILTIN_DIRECT_PROCESSES
    for name in ("steam", "steamwebhelper", "streaming_client",
                 "streaming_clien"):
        assert name in cli.direct_processes()


def test_file_adds_processes_without_dropping_builtin(cli, tmp_path):
    path = tmp_path / "home" / ".config" / "omavpn" / "direct_processes.txt"
    path.parent.mkdir(parents=True)
    path.write_text("# свои процессы\nmygame\nsteam\n", encoding="utf-8")
    names = cli.direct_processes()
    assert "mygame" in names
    assert names.count("steam") == 1
    for builtin in cli.BUILTIN_DIRECT_PROCESSES:
        assert builtin in names


def test_private_ranges_never_enter_tunnel(cli):
    """Локальные сети не должны уходить в omavpn0 (иначе нет Remote Play по Wi-Fi)."""
    for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
                 "169.254.0.0/16"):
        assert cidr in cli.PRIVATE_CIDRS
