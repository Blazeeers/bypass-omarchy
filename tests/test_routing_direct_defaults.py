"""Стандартные исключения маршрутизации: работают у всех без правки файлов.

Steam Remote Play не работает через туннель: клиент соединяется с пиром по IP,
а steamwebhelper определяет «домашнюю сеть» по внешнему адресу. Через VPN Steam
видит зарубежный IP и отказывается стримить («трансляция вне дома»). Поэтому
имена процессов Valve и подсети SDR-релеев встроены в CLI и попадают в конфиг
sing-box из коробки, без правки direct_processes.txt/direct_cidrs.txt: иначе
клиент не получает карту релеев и выбирает далёкий релей (лаги, потеря звука).

Тест загружает CLI как модуль с подменённым HOME: реальные конфиг и состояние
пользователя не читаются.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import ipaddress
import itertools
import json
import os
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


def test_valve_relays_are_builtin(cli):
    """Подсети SDR-релеев Valve идут напрямую без direct_cidrs.txt."""
    nets = cli.direct_cidrs()
    assert cli.BUILTIN_DIRECT_CIDRS
    for cidr in cli.BUILTIN_DIRECT_CIDRS:
        assert cidr in nets, cidr
    # точечные проверки, чтобы список не «усох» при правке
    for cidr in ("155.133.224.0/22", "162.254.192.0/21", "185.25.182.0/23"):
        assert cidr in nets


def test_builtin_cidrs_are_valid_and_unique(cli):
    for cidr in cli.BUILTIN_DIRECT_CIDRS:
        ipaddress.ip_network(cidr, strict=False)   # мусор упадёт здесь
    assert len(set(cli.BUILTIN_DIRECT_CIDRS)) == len(cli.BUILTIN_DIRECT_CIDRS)


def test_cidr_file_adds_without_dropping_builtin(cli, tmp_path):
    path = tmp_path / "home" / ".config" / "omavpn" / "direct_cidrs.txt"
    path.parent.mkdir(parents=True)
    # 155.133.224.5/22 — та же сеть, что во встроенном списке: дубль снимаем.
    path.write_text("# свой домашний PC\n203.0.113.7\n155.133.224.5/22\n",
                    encoding="utf-8")
    nets = cli.direct_cidrs()
    assert "203.0.113.7/32" in nets
    assert nets.count("155.133.224.0/22") == 1
    for builtin in cli.BUILTIN_DIRECT_CIDRS:
        assert builtin in nets, builtin


def test_broken_cidr_line_is_skipped(cli, tmp_path):
    """Опечатка в файле не валит список и не теряет встроенные сети."""
    path = tmp_path / "home" / ".config" / "omavpn" / "direct_cidrs.txt"
    path.parent.mkdir(parents=True)
    path.write_text("не-сеть\n999.1.1.1/8\n\n192.0.2.0/24\n", encoding="utf-8")
    nets = cli.direct_cidrs()
    assert "192.0.2.0/24" in nets
    assert "999.1.1.1/8" not in nets
    assert len(nets) == len(cli.BUILTIN_DIRECT_CIDRS) + 1


def test_steam_domains_are_always_direct(cli):
    """Домены SDR и авторизации Steam встроены: их не перетирает автотюн."""
    for dom in ("steampowered.com", "steamcontent.com", "steamstatic.com",
                "steamcommunity.com", "steamusercontent.com"):
        assert dom in cli.ALWAYS_DIRECT_DOMAINS, dom
        assert dom in cli.direct_domains(), dom


def _build_rules(cli, monkeypatch):
    """Правила sing-box без сети, systemctl и файлов пользователя."""
    monkeypatch.setattr(cli, "settings", lambda: {})
    monkeypatch.setattr(cli, "telegram_outbound",
                        lambda: {"outbound": "direct", "reason": "", "source": "test"})
    monkeypatch.setattr(cli, "server_endpoints", lambda index: ([], []))
    monkeypatch.setattr(cli, "refilter_rules", lambda: ([], []))
    monkeypatch.setattr(cli, "bootstrap_doh_ip", lambda: "")
    monkeypatch.setattr(cli, "zapret_active", lambda: True)
    return cli.build_singbox(0, False, "gvisor")["route"]["rules"]


def _rule_index(rules, *, cidrs=None, direct_suffixes=None):
    for index, rule in enumerate(rules):
        if cidrs is not None and rule.get("ip_cidr") == cidrs:
            return index
        if direct_suffixes is not None and rule.get("domain_suffix") == direct_suffixes:
            return index
    return -1


def test_steam_domains_reach_direct_rule(cli, monkeypatch):
    rules = _build_rules(cli, monkeypatch)
    index = _rule_index(rules, direct_suffixes=cli.direct_domains())
    assert index >= 0
    assert rules[index]["outbound"] == "direct"
    for dom in ("steampowered.com", "steamcommunity.com", "steamusercontent.com"):
        assert dom in rules[index]["domain_suffix"], dom


def test_valve_cidrs_rule_between_proxy_and_direct(cli, monkeypatch):
    """Подсети Valve — после proxy-оверрайдов, но до direct-доменов.

    Иначе явный `route set <домен> proxy` молча проигрывал бы подсети:
    ip_cidr-правило стоит раньше и забирает адрес в direct.
    """
    rules = _build_rules(cli, monkeypatch)
    proxy_index = _rule_index(rules, direct_suffixes=cli.proxy_domains())
    cidr_index = _rule_index(rules, cidrs=cli.direct_cidrs())
    direct_index = _rule_index(rules, direct_suffixes=cli.direct_domains())
    assert proxy_index >= 0 and cidr_index >= 0 and direct_index >= 0
    assert proxy_index < cidr_index < direct_index
    assert rules[cidr_index]["outbound"] == "direct"


def test_proxy_override_beats_always_direct_domain(cli, monkeypatch):
    """`route set steampowered.com proxy` сильнее встроенного always-direct."""
    conf = Path(os.environ["HOME"]) / ".config" / "omavpn"
    conf.mkdir(parents=True)
    (conf / "route_overrides.json").write_text(
        json.dumps({"steampowered.com": {"path": "proxy",
                                         "reason": "ручное правило", "ts": 1}}),
        encoding="utf-8")
    assert "steampowered.com" in cli.proxy_domains()
    assert "steampowered.com" not in cli.direct_domains()
    rules = _build_rules(cli, monkeypatch)
    proxy_index = _rule_index(rules, direct_suffixes=cli.proxy_domains())
    assert "steampowered.com" in rules[proxy_index]["domain_suffix"]
    direct_index = _rule_index(rules, direct_suffixes=cli.direct_domains())
    assert "steampowered.com" not in rules[direct_index]["domain_suffix"]
