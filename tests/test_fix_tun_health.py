"""Регрессии из разбора RC2: TUN, zapret, degraded, tg-ws, auth.

Тесты не запускают реальные VPN/systemctl: только чистые функции и
инъектированные подмены.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
from pathlib import Path

import pytest

from omavpn_core import actions, state as state_mod
from omavpn_core.supervisor import Supervisor

REPO = Path(__file__).resolve().parents[1]


def _load(name: str, relative: str):
    loader = importlib.machinery.SourceFileLoader(name, str(REPO / relative))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def cli():
    return _load("omavpn_cli_fix_test", "bin/omavpn")


@pytest.fixture(scope="module")
def status_script():
    return _load("bypass_status_fix_test", "bin/bypass-status")


def test_resolve_server_address_ip_literal(cli):
    assert cli.resolve_server_address("203.0.113.7") == ["203.0.113.7/32"]
    assert cli.resolve_server_address("2001:db8::1") == ["2001:db8::1/128"]


def test_resolve_server_address_resolves_domain(cli, monkeypatch):
    def fake_getaddrinfo(host, port, type=0):
        assert host == "vpn.example"
        return [
            (2, 1, 6, "", ("203.0.113.7", 443)),
            (2, 1, 6, "", ("203.0.113.8", 443)),
            (2, 1, 6, "", ("203.0.113.7", 443)),
        ]

    monkeypatch.setattr(cli.socket, "getaddrinfo", fake_getaddrinfo)
    assert cli.resolve_server_address("vpn.example") == [
        "203.0.113.7/32",
        "203.0.113.8/32",
    ]


def test_server_endpoints_keeps_domain_and_adds_resolved_ip(cli, monkeypatch):
    monkeypatch.setattr(cli, "get_configs", lambda: [{}])
    monkeypatch.setattr(cli, "node_outbounds", lambda cfg: [{"outbound": {}}])
    monkeypatch.setattr(cli, "node_meta", lambda outbound: ("tag", "vpn.example", {}))
    monkeypatch.setattr(
        cli.socket,
        "getaddrinfo",
        lambda host, port, type=0: [(2, 1, 6, "", ("203.0.113.7", 443))],
    )

    ips, domains = cli.server_endpoints(0)
    assert domains == ["vpn.example"]
    assert "203.0.113.7/32" in ips


def test_route_via_tun_detects_tun_and_physical(cli, monkeypatch):
    def fake_run(cmd, timeout):
        assert cmd[:3] == ["ip", "route", "get"] or cmd[:3] == ["ip", "-6", "route"]
        return "203.0.113.7 via 172.19.0.2 dev omavpn0 src 172.19.0.1"

    monkeypatch.setattr(cli, "_run_out", fake_run)
    assert cli.route_via_tun("203.0.113.7") is True

    monkeypatch.setattr(
        cli, "_run_out",
        lambda cmd, timeout: "203.0.113.7 via 192.168.1.1 dev eth0 src 192.168.1.5",
    )
    assert cli.route_via_tun("203.0.113.7") is False


def test_system_zapret_active(cli, monkeypatch):
    monkeypatch.setattr(
        cli, "_run_out",
        lambda cmd, timeout: "active" if cmd[-1] == "zapret.service" else "inactive",
    )
    assert cli.system_zapret_active() is True


def test_zapret_start_refused_while_tun_is_up(monkeypatch):
    # _is_sandbox(None) в тестах True из-за OMAVPN_ROOT; снимаем это для гейта.
    monkeypatch.setattr(actions.paths, "_is_sandbox", lambda root: False)
    monkeypatch.setattr(actions.os.path, "exists", lambda path: path == "/sys/class/net/omavpn0")
    called = []
    monkeypatch.setattr(actions, "_run_command", lambda *a, **k: called.append(a))

    result = actions.zapret("start")
    assert result["ok"] is False
    assert result["error"] == "disabled_by_vpn"
    assert called == []


def test_supervisor_clears_old_degraded_on_success(sandbox):
    snapshot = state_mod.load_state()
    snapshot["degraded"] = ["bypass_status"]
    state_mod.save_state(snapshot)

    def collector(settings, health=False):
        return {
            "vpn": {"installed": True, "state": "on", "mode": "tun"},
            "zapret": {"installed": True, "service": "inactive"},
            "tgwsproxy": {"running": True},
            "health": {"checked": 100, "verdict": "ok", "items": []},
            "route_audit": {},
            "routes": {},
            "refilter": {},
            "updates": {},
            "direct": {},
            "degraded": [],
        }

    supervisor = Supervisor(
        refresh=0.1,
        status_interval=0.1,
        status_enabled=True,
        health_enabled=False,
        traffic_enabled=False,
        activity_interval=99999,
        collector=collector,
    )
    supervisor.tick(now=100.0)
    assert state_mod.load_state()["degraded"] == []


def test_tgws_proxy_is_unverified_when_telegram_goes_via_tun(
    status_script, sandbox, monkeypatch,
):
    monkeypatch.setattr(status_script, "HOME", str(sandbox))
    cfg = sandbox / ".config" / "omavpn"
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "process_overrides.json").write_text(
        json.dumps({"telegram": {"path": "proxy"}}), encoding="utf-8"
    )
    monkeypatch.setattr(status_script, "_tgws_pids", lambda: [123])
    monkeypatch.setattr(status_script, "port_open", lambda port: True)
    monkeypatch.setattr(status_script, "tgws_reachable", lambda: {"reachable": False})
    monkeypatch.setattr(status_script, "_tgws_churn", lambda pids, log: {})

    result = status_script.tgwsproxy_status(tun_running=True)
    assert result["working"] is None
    assert "не проверена" in result["reason"]


def test_preferred_bin_uses_root_owned_copy(tmp_path, cli, monkeypatch):
    system = tmp_path / "system"
    user = tmp_path / "user"
    system.mkdir()
    user.mkdir()
    for directory in (system, user):
        for name in ("xray", "sing-box"):
            path = directory / name
            path.write_text("#!/bin/sh\n", encoding="utf-8")
            path.chmod(0o755)
    monkeypatch.setattr(cli, "SYSTEM_BIN", system)
    monkeypatch.setattr(cli, "BIN", user)
    monkeypatch.setattr(cli, "_has_file_caps", lambda path: path == system / "sing-box")
    assert cli._preferred_bin("xray") == system / "xray"
    assert cli._preferred_bin("sing-box") == system / "sing-box"

    # Без caps на root-owned sing-box — откат на пользовательский бинарник.
    monkeypatch.setattr(cli, "_has_file_caps", lambda path: False)
    assert cli._preferred_bin("sing-box") == user / "sing-box"

    (system / "xray").unlink()
    assert cli._preferred_bin("xray") == user / "xray"


def test_update_component_refuses_missing_sha(tmp_path):
    from omavpn_core import updater

    called = []
    result = updater.update_component(
        "zapret",
        root=tmp_path,
        url="https://example.invalid/zapret.zip",
        sha256="",
        downloader=lambda *a, **k: called.append("download"),
        installer=lambda *a, **k: called.append("install"),
    )
    assert result["ok"] is False
    assert "sha256" in result["errors"]["zapret"]
    assert called == []


def test_agent_unit_keeps_vpn_on_restart():
    unit = (REPO / "system" / "omavpn-agent.service").read_text(encoding="utf-8")
    assert "KillMode=process" in unit


def test_installer_ships_root_owned_binaries_and_uses_them_in_hook():
    install = (REPO / "install.sh").read_text(encoding="utf-8")
    assert "/usr/local/libexec/omavpn" in install
    assert "setcap cap_net_admin,cap_net_raw+ep '$SYS_BIN/sing-box'" in install
    assert "omavpn-net-rebuild" in install
    hook = (REPO / "system" / "95-omavpn-net").read_text(encoding="utf-8")
    assert "omavpn-net-rebuild.service" in hook
    assert "runuser" in hook


@pytest.fixture(scope="module")
def updater_cli():
    return _load("omavpn_updater_fix_test", "bin/omavpn-updater")


def test_release_ref_pins_tag_and_commit(updater_cli, monkeypatch):
    sha = "a" * 40

    def fake_http(url, api=False):
        if url == updater_cli.RELEASES_API:
            return json.dumps([
                {"tag_name": "v9.9.9", "draft": True},
                {"tag_name": "v4.0.0-rc.2", "draft": False},
            ])
        if url.startswith(updater_cli.COMMIT_BY_REF):
            return json.dumps({"sha": sha})
        return ""

    monkeypatch.setattr(updater_cli, "_http_text", fake_http)
    assert updater_cli._release_ref() == ("v4.0.0-rc.2", sha)


def test_release_ref_requires_release(updater_cli, monkeypatch):
    monkeypatch.setattr(updater_cli, "_http_text", lambda url, api=False: "[]")
    assert updater_cli._release_ref() == ("", "")


def test_gather_updates_uses_release_commit_for_manifest_and_install(
    updater_cli, sandbox, monkeypatch,
):
    sha = "b" * 40
    seen = []

    def fake_http(url, api=False):
        if url == updater_cli.RELEASES_API:
            return json.dumps([{"tag_name": "v4.0.0-rc.2", "draft": False}])
        if url.startswith(updater_cli.COMMIT_BY_REF):
            return json.dumps({"sha": sha})
        seen.append(url)
        if url.endswith("/manifest.json"):
            return json.dumps({"version": "4.0.1"})
        if url.endswith("/install.sh"):
            return 'XRAY_VER="26.3.27"\nSB_VER="1.14.1"\n'
        return ""

    monkeypatch.setattr(updater_cli, "_http_text", fake_http)
    monkeypatch.setattr(updater_cli, "_gh_latest", lambda repo: "1.0.0")
    monkeypatch.setattr(updater_cli, "_components_meta", lambda: {})
    monkeypatch.setattr(updater_cli, "_bin_version", lambda *a, **k: "1.0.0")
    monkeypatch.setattr(updater_cli, "HOME", str(sandbox))
    monkeypatch.setattr(updater_cli, "PLUGIN_DIR", str(sandbox / "plugin"))
    monkeypatch.setattr(updater_cli, "BIN_DIR", str(sandbox / "bin"))

    updates = updater_cli._gather_updates()
    raw = f"{updater_cli.RAW_BY_SHA}{sha}"
    assert f"{raw}/manifest.json" in seen
    assert f"{raw}/install.sh" in seen
    assert updates["widget"]["release"] == "v4.0.0-rc.2"
