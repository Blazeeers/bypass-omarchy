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
import threading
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


def test_validate_choice_reuses_fresh_cache_without_dns(cli, sandbox, monkeypatch):
    """Повторная валидация с свежим кэшем не ходит в getaddrinfo заново."""
    sb = sandbox / "sing-box"
    sb.write_text("")
    monkeypatch.setattr(cli, "XRAY_BIN", sandbox / "no-xray")
    monkeypatch.setattr(cli, "SB_BIN", sb)
    monkeypatch.setattr(cli, "profiles", lambda: [{"name": "p0"}])
    monkeypatch.setattr(cli, "settings", lambda: {"mode": "tun",
                                                  "routing_mode": "normal"})
    monkeypatch.setattr(cli, "build_singbox", lambda *a, **k: {"inbounds": []})
    monkeypatch.setattr(cli, "validate", lambda *a, **k: "")
    calls: list[str] = []

    def fake_getaddrinfo(host, port, **kwargs):
        calls.append(host)
        return [(cli.socket.AF_INET, cli.socket.SOCK_STREAM, 6, "",
                 ("203.0.113.10", 443))]

    monkeypatch.setattr(cli.socket, "getaddrinfo", fake_getaddrinfo)
    cli._validate_choice(0, -1, "tun", False)
    assert sorted(calls) == ["api.deepseek.com", "deepseek.ai", "deepseek.com"]
    calls.clear()
    cli._validate_choice(0, -1, "tun", False)
    assert calls == [], "свежий кэш не должен снова резолвиться"


def test_hanging_dns_resolve_is_bounded_and_keeps_cache(cli, monkeypatch):
    """Зависший getaddrinfo обрывается по таймауту, прежний кэш остаётся."""
    fast = lambda host, port, **kwargs: [  # noqa: E731
        (cli.socket.AF_INET, cli.socket.SOCK_STREAM, 6, "",
         ("203.0.113.10", 443))]
    monkeypatch.setattr(cli.socket, "getaddrinfo", fast)
    assert "203.0.113.10/32" in cli.outside_tun_cidrs()

    release = threading.Event()

    def hang(host, port, **kwargs):
        release.wait(5.0)
        return []

    monkeypatch.setattr(cli.socket, "getaddrinfo", hang)
    monkeypatch.setattr(cli, "OUTSIDE_TUN_RESOLVE_TIMEOUT", 0.05)
    monkeypatch.setattr(cli, "OUTSIDE_TUN_RESOLVE_BUDGET", 0.15)
    started = time.monotonic()
    try:
        cidrs = cli.outside_tun_cidrs(ttl=0)
    finally:
        release.set()
    elapsed = time.monotonic() - started
    assert elapsed < 1.0, f"резолв держал вызов {elapsed:.2f} с"
    assert "203.0.113.10/32" in cidrs, "при таймауте должен остаться прежний кэш"


def _prepare_max_on(cli, sandbox, monkeypatch):
    """Песочница для `_cmd_on` в сценарии «Максимум» (routing_mode=all)."""
    xray = sandbox / "xray"
    sb = sandbox / "sing-box"
    xray.write_text("")
    sb.write_text("")
    monkeypatch.setattr(cli, "settings", lambda: {
        "routing_mode": "all", "mode": "tun", "profile_index": 0,
        "node_index": -1, "stack": "gvisor", "strict_route": False,
    })
    monkeypatch.setattr(cli, "ensure_dirs", lambda: None)
    monkeypatch.setattr(cli, "XRAY_BIN", xray)
    monkeypatch.setattr(cli, "SB_BIN", sb)
    monkeypatch.setattr(cli, "RUNTIME", sandbox / "state.json")
    monkeypatch.setattr(cli, "XRAY_CFG", sandbox / "xray.json")
    monkeypatch.setattr(cli, "SB_CFG", sandbox / "singbox.json")
    monkeypatch.setattr(cli, "XRAY_PID", sandbox / "xray.pid")
    monkeypatch.setattr(cli, "SB_PID", sandbox / "singbox.pid")
    monkeypatch.setattr(cli, "XRAY_LOG", sandbox / "xray.log")
    monkeypatch.setattr(cli, "SB_LOG", sandbox / "singbox.log")
    monkeypatch.setattr(cli, "warn", lambda *a, **k: None)
    monkeypatch.setattr(cli, "get_configs", lambda: [{"outbounds": [{"tag": "proxy"}]}])
    monkeypatch.setattr(cli, "check_profile", lambda index: 0)
    monkeypatch.setattr(cli, "check_node", lambda profile, node: -1)
    monkeypatch.setattr(cli, "node_outbounds", lambda profile: [{"tag": "proxy"}])
    monkeypatch.setattr(cli, "nodes", lambda profile: [{"tag": "proxy"}])
    monkeypatch.setattr(cli, "build_xray", lambda profile, node: {"outbounds": []})
    monkeypatch.setattr(cli, "validate", lambda *a, **k: "")
    monkeypatch.setattr(cli, "server_endpoints", lambda profile: ([], []))
    monkeypatch.setattr(cli, "build_singbox", lambda *a, **k: {
        "inbounds": [{"stack": "gvisor"}], "outbounds": [],
    })
    monkeypatch.setattr(cli, "save_singbox_config", lambda cfg: "")
    monkeypatch.setattr(cli, "set_settings", lambda **k: None)
    monkeypatch.setattr(cli, "wait_default_route", lambda: True)
    monkeypatch.setattr(cli, "has_physical_default_route", lambda: True)
    monkeypatch.setattr(cli, "profiles", lambda: [{"name": "p0"}])
    monkeypatch.setattr(cli, "_wait_port_free", lambda *a, **k: True)
    monkeypatch.setattr(cli, "_cmd_off", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(cli, "spawn", lambda *a, **k: object())
    monkeypatch.setattr(cli, "wait_port", lambda *a, **k: True)
    monkeypatch.setattr(cli, "wait_iface", lambda *a, **k: True)
    monkeypatch.setattr(cli, "_listen_inodes", lambda port: set())
    monkeypatch.setattr(cli, "log_tail", lambda *a, **k: "")
    monkeypatch.setattr(cli, "_proxy_ok", lambda *a, **k: True)
    monkeypatch.setattr(cli, "_tun_ok", lambda *a, **k: True)
    monkeypatch.setattr(cli, "stop_proc", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_session_on", lambda *a, **k: None)


def test_max_mode_on_and_validation_skip_dns(cli, sandbox, monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(cli, "_resolve_outside_tun_domain",
                        lambda d: calls.append(d) or ["203.0.113.10/32"])
    _prepare_max_on(cli, sandbox, monkeypatch)
    cli._validate_choice(0, -1, "tun", False)
    assert calls == [], "валидация в «Максимуме» не должна резолвить домены"
    result = cli._cmd_on(0, -1, "tun")
    assert result["ok"] is True
    assert calls == [], "on в «Максимуме» не должен резолвить домены"
