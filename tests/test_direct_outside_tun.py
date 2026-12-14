"""Критичный трафик вне TUN: DeepSeek и direct_outside_tun.txt.

``route_exclude_address`` убирает адреса из таблицы маршрутов TUN, поэтому
такие соединения идут через физический интерфейс и не зависят от перезапусков
Xray/sing-box. Домены резолвятся в IP с кэшем; ручной proxy-оверрайд сильнее,
а в сценарии «Максимум» исключений нет.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import itertools
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
CLI = REPO_ROOT / "bin" / "omavpn"

_counter = itertools.count()


def _load_cli():
    name = f"omavpn_outside_tun_test_{next(_counter)}"
    loader = importlib.machinery.SourceFileLoader(name, str(CLI))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.fixture()
def cli(sandbox, monkeypatch):
    monkeypatch.setenv("HOME", str(sandbox))
    return _load_cli()


def _patch_build(cli, monkeypatch, settings=None):
    monkeypatch.setattr(cli, "settings", lambda: dict(settings or {}))
    monkeypatch.setattr(cli, "telegram_outbound",
                        lambda: {"outbound": "direct", "reason": "", "source": "test"})
    monkeypatch.setattr(cli, "server_endpoints", lambda index: ([], []))
    monkeypatch.setattr(cli, "refilter_rules", lambda: ([], []))
    monkeypatch.setattr(cli, "bootstrap_doh_ip", lambda: "")
    monkeypatch.setattr(cli, "youtube_confirmed", lambda: False)


def test_builtin_deepseek_is_outside_tun(cli):
    domains, cidrs = cli.outside_tun_entries()
    assert "api.deepseek.com" in domains
    assert "deepseek.com" in domains
    assert "deepseek.ai" in domains
    assert cidrs == []


def test_file_adds_domains_and_cidrs_without_removing_builtin(cli):
    path = cli.DIRECT_OUTSIDE_TUN_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "# комментарий\n"
        "https://Example.ORG/path?q=1  # ссылка тоже годится\n"
        "custom.example.com\n"
        "203.0.113.7\n"
        "192.0.2.0/24\n"
        "not a domain\n"
        "999.1.1.1/8\n",
        encoding="utf-8",
    )
    domains, cidrs = cli.outside_tun_entries()
    for dom in ("api.deepseek.com", "deepseek.com", "example.org",
                "custom.example.com"):
        assert dom in domains
    assert "203.0.113.7/32" in cidrs
    assert "192.0.2.0/24" in cidrs
    assert len(cidrs) == 2


def test_domains_resolve_and_cache_with_ttl(cli, monkeypatch):
    path = cli.DIRECT_OUTSIDE_TUN_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("198.51.100.0/24\n", encoding="utf-8")
    calls: list[str] = []
    table = {
        "api.deepseek.com": ["203.0.113.10/32", "203.0.113.11/32"],
        "deepseek.com": ["203.0.113.10/32"],
        "deepseek.ai": ["203.0.113.12/32"],
    }

    def fake(domain):
        calls.append(domain)
        return table.get(domain, [])

    monkeypatch.setattr(cli, "_resolve_outside_tun_domain", fake)
    cidrs = cli.outside_tun_cidrs()
    assert "203.0.113.10/32" in cidrs
    assert "203.0.113.11/32" in cidrs
    assert "198.51.100.0/24" in cidrs
    assert cli.OUTSIDE_TUN_CACHE.is_file()
    assert sorted(calls) == ["api.deepseek.com", "deepseek.ai", "deepseek.com"]

    calls.clear()
    assert "203.0.113.10/32" in cli.outside_tun_cidrs()
    assert calls == [], "свежий кэш не должен ходить в DNS"

    calls.clear()
    assert "203.0.113.10/32" in cli.outside_tun_cidrs(allow_resolve=False)
    assert calls == [], "allow_resolve=False не должен ходить в DNS"

    cached = cli.load_json(cli.OUTSIDE_TUN_CACHE, {})
    for item in cached["domains"].values():
        item["ts"] = time.time() - cli.OUTSIDE_TUN_TTL - 1
    cli.save_json(cli.OUTSIDE_TUN_CACHE, cached)
    calls.clear()
    cli.outside_tun_cidrs()
    assert sorted(calls) == ["api.deepseek.com", "deepseek.ai", "deepseek.com"]


def test_failed_resolve_keeps_stale_cache(cli, monkeypatch):
    table = {
        "api.deepseek.com": ["203.0.113.10/32"],
        "deepseek.com": ["203.0.113.10/32"],
        "deepseek.ai": ["203.0.113.12/32"],
    }
    monkeypatch.setattr(cli, "_resolve_outside_tun_domain", lambda d: table.get(d, []))
    assert "203.0.113.10/32" in cli.outside_tun_cidrs()

    # DNS пропал, а TTL истёк: старый IP остаётся, конфиг не теряет исключение.
    monkeypatch.setattr(cli, "_resolve_outside_tun_domain", lambda d: [])
    cidrs = cli.outside_tun_cidrs(ttl=0)
    assert "203.0.113.10/32" in cidrs


def test_build_singbox_excludes_outside_tun_from_kernel_tun(cli, monkeypatch):
    path = cli.DIRECT_OUTSIDE_TUN_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("198.51.100.0/24\n", encoding="utf-8")
    table = {
        "api.deepseek.com": ["203.0.113.10/32"],
        "deepseek.com": ["203.0.113.10/32"],
    }
    monkeypatch.setattr(cli, "_resolve_outside_tun_domain", lambda d: table.get(d, []))
    cli.outside_tun_cidrs()
    _patch_build(cli, monkeypatch)
    cfg = cli.build_singbox(0, False, "gvisor", endpoints=([], []))
    excludes = cfg["inbounds"][0]["route_exclude_address"]
    assert "203.0.113.10/32" in excludes
    assert "198.51.100.0/24" in excludes
    # Прежние исключения (серверы, Tailscale, LAN) на месте, дублей нет.
    assert "100.64.0.0/10" in excludes
    assert "192.168.0.0/16" in excludes
    assert excludes.count("203.0.113.10/32") == 1


def test_build_singbox_max_mode_has_no_outside_tun_exceptions(cli, monkeypatch):
    monkeypatch.setattr(cli, "_resolve_outside_tun_domain",
                        lambda d: ["203.0.113.10/32"] if "deepseek" in d else [])
    cli.outside_tun_cidrs()
    _patch_build(cli, monkeypatch, {"routing_mode": "all"})
    cfg = cli.build_singbox(0, False, "gvisor", endpoints=([], []))
    excludes = cfg["inbounds"][0]["route_exclude_address"]
    assert "203.0.113.10/32" not in excludes


def test_manual_proxy_override_removes_domain_from_outside_tun(cli, monkeypatch):
    monkeypatch.setattr(cli, "_resolve_outside_tun_domain",
                        lambda d: ["203.0.113.10/32"] if "deepseek" in d else [])
    cli.outside_tun_cidrs()
    cli.save_route_overrides({
        "deepseek.com": {"path": "proxy", "reason": "ручное правило", "ts": 1},
        "deepseek.ai": {"path": "proxy", "reason": "ручное правило", "ts": 1},
    })
    domains, _ = cli.outside_tun_entries()
    assert "api.deepseek.com" not in domains
    assert "deepseek.com" not in domains
    assert "deepseek.ai" not in domains
    assert "203.0.113.10/32" not in cli.outside_tun_cidrs(allow_resolve=False)
