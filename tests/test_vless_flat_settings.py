"""Формат settings proxy-outbound'ов Xray: плоский (26.12.x) и vnext/servers.

Xray 26.12.x убрал settings.vnext/settings.servers и принимает только плоский
settings (address/port/... прямо в settings). Парсеры ссылок отдают новый вид,
build_xray подгоняет подписку Happ (она может прийти в любом виде) под
установленное ядро, читатели понимают оба вида.
"""

from __future__ import annotations

import base64
import importlib.machinery
import importlib.util
import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
CLI = REPO_ROOT / "bin" / "omavpn"
STATUS = REPO_ROOT / "bin" / "bypass-status"
UUID = "11111111-2222-3333-4444-555555555555"
ADDRESS = "198.51.100.10"


def _load(path: Path, name: str):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.fixture()
def cli(sandbox):
    return _load(CLI, "omavpn_cli_flat_settings")


@pytest.fixture()
def status(sandbox):
    return _load(STATUS, "bypass_status_flat_settings")


def _node_vnext(tag: str = "node", address: str = ADDRESS) -> dict:
    return {
        "tag": tag, "protocol": "vless",
        "settings": {"vnext": [{"address": address, "port": 443, "users": [
            {"id": UUID, "encryption": "none", "flow": "xtls-rprx-vision"}]}]},
        "streamSettings": {"network": "tcp", "security": "none"},
    }


def _node_flat(tag: str = "node", address: str = ADDRESS) -> dict:
    return {
        "tag": tag, "protocol": "vless",
        "settings": {"address": address, "port": 443, "id": UUID,
                     "encryption": "none", "flow": "xtls-rprx-vision"},
        "streamSettings": {"network": "tcp", "security": "none"},
    }


def _use_subscription(cli, monkeypatch, *outbounds: dict) -> None:
    cfg = {"remarks": "тест", "outbounds": list(outbounds)}
    monkeypatch.setattr(cli, "get_configs", lambda: [cfg])


def _fake_xray(tmp_path: Path, version_line: str) -> Path:
    path = tmp_path / "xray"
    path.write_text(f"#!/bin/sh\necho '{version_line}'\n", encoding="utf-8")
    path.chmod(0o755)
    return path


# --------------------------------------------------------------------------- #
# (а) генерация плоского формата из share-ссылок
# --------------------------------------------------------------------------- #

def _vmess_link(**over) -> str:
    data = {"v": "2", "ps": "vm", "add": ADDRESS, "port": "443", "id": UUID,
            "aid": "0", "net": "tcp", "tls": "", "scy": "auto"}
    data.update(over)
    return "vmess://" + base64.b64encode(json.dumps(data).encode()).decode()


def _ss_link() -> str:
    creds = base64.b64encode(b"aes-256-gcm:secret").decode()
    return f"ss://{creds}@{ADDRESS}:8388#ss"


@pytest.mark.parametrize("url,protocol,expected", [
    (f"vless://{UUID}@{ADDRESS}:443?security=tls&flow=xtls-rprx-vision#vl",
     "vless", {"address": ADDRESS, "port": 443, "id": UUID,
               "encryption": "none", "flow": "xtls-rprx-vision"}),
    (f"trojan://secret@{ADDRESS}:443?security=tls#tr",
     "trojan", {"address": ADDRESS, "port": 443, "password": "secret"}),
    (_vmess_link(), "vmess",
     {"address": ADDRESS, "port": 443, "id": UUID, "alterId": 0,
      "security": "auto"}),
    (_ss_link(), "shadowsocks",
     {"address": ADDRESS, "port": 8388, "method": "aes-256-gcm",
      "password": "secret"}),
    (f"socks5://user:pass@{ADDRESS}:1080#sx",
     "socks", {"address": ADDRESS, "port": 1080, "user": "user", "pass": "pass"}),
], ids=["vless", "trojan", "vmess", "ss", "socks"])
def test_share_link_generates_flat_settings(cli, url, protocol, expected):
    configs = cli.parse_share_links(url)

    out = configs[0]["outbounds"][0]
    assert out["protocol"] == protocol
    assert out["settings"] == expected
    assert "vnext" not in out["settings"]
    assert "servers" not in out["settings"]


# --------------------------------------------------------------------------- #
# (б) чтение обоих видов: node_meta и bypass-status extract_nodes
# --------------------------------------------------------------------------- #

def test_node_meta_reads_flat_and_vnext(cli):
    assert cli.node_meta(_node_flat()) == cli.node_meta(_node_vnext())
    assert cli.node_meta(_node_flat())[:2] == ("node", ADDRESS)


def test_status_extract_nodes_reads_flat_and_vnext(status):
    configs = [{"outbounds": [_node_flat("flat"), _node_vnext("legacy")]}]

    nodes = status.extract_nodes(configs, 0)

    assert [(n["tag"], n["address"], n["port"]) for n in nodes] == [
        ("flat", ADDRESS, 443),
        ("legacy", ADDRESS, 443),
    ]


# --------------------------------------------------------------------------- #
# (в) выбор формата по версии ядра
# --------------------------------------------------------------------------- #

def _build_with_xray(cli, monkeypatch, tmp_path, version_line: str, *outbounds):
    _use_subscription(cli, monkeypatch, *outbounds)
    monkeypatch.setattr(cli, "XRAY_BIN", _fake_xray(tmp_path, version_line))
    cli._XRAY_VERSION_CACHE.clear()
    monkeypatch.setattr(cli, "_XRAY_FORMAT_OVERRIDE", "")
    return cli.build_xray(0, 0)


def test_build_xray_flat_for_26_12(cli, monkeypatch, tmp_path):
    built = _build_with_xray(cli, monkeypatch, tmp_path,
                             "Xray 26.12.31 (Xray, Penetrates Everything.)",
                             _node_vnext())

    settings = built["outbounds"][0]["settings"]
    assert "vnext" not in settings
    assert settings == {"address": ADDRESS, "port": 443, "id": UUID,
                        "encryption": "none", "flow": "xtls-rprx-vision"}


def test_build_xray_legacy_for_26_11(cli, monkeypatch, tmp_path):
    built = _build_with_xray(cli, monkeypatch, tmp_path,
                             "Xray 26.11.9 (Xray, Penetrates Everything.)",
                             _node_flat())

    settings = built["outbounds"][0]["settings"]
    assert "address" not in settings
    assert settings["vnext"] == [{
        "address": ADDRESS, "port": 443,
        "users": [{"id": UUID, "encryption": "none",
                   "flow": "xtls-rprx-vision"}],
    }]


def test_build_xray_legacy_subscription_stays_vnext_for_old_xray(
        cli, monkeypatch, tmp_path):
    built = _build_with_xray(cli, monkeypatch, tmp_path,
                             "Xray 26.11.9 (test)", _node_vnext())

    assert built["outbounds"][0]["settings"]["vnext"][0]["address"] == ADDRESS


def test_xray_recorded_override_wins_over_version(cli, monkeypatch, tmp_path):
    _use_subscription(cli, monkeypatch, _node_vnext())
    monkeypatch.setattr(cli, "XRAY_BIN", _fake_xray(tmp_path, "Xray 26.12.31"))
    cli._XRAY_VERSION_CACHE.clear()
    monkeypatch.setattr(cli, "_XRAY_FORMAT_OVERRIDE", "legacy")

    built = cli.build_xray(0, 0)

    assert "vnext" in built["outbounds"][0]["settings"]


# --------------------------------------------------------------------------- #
# (г) текст ошибки Xray без баннера
# --------------------------------------------------------------------------- #

XRAY_FAIL = """Xray 26.12.31 (Xray, Penetrates Everything.) b1ed35b (go1.27.5 linux/amd64)
A unified platform for anti-censorship.
2027/01/01 20:43:29.152338 [Info] infra/conf/serial: Reading config: &{Name:/tmp/x.json Format:json}
Failed to start: main: failed to load config files: [/tmp/x.json] > infra/conf: failed to build outbound config with tag proxy > infra/conf: failed to build outbound handler for protocol vless > common/errors: The feature VLESS outbound "settings.vnext" has been removed and migrated to flat "settings" ("address", "port", ... directly in "settings"). Please update your config(s) according to release note and documentation.
"""


def test_xray_error_line_drops_banner_and_keeps_reason(cli):
    line = cli._xray_error_line(XRAY_FAIL)

    assert "Xray 26.12.31" not in line
    assert "A unified platform" not in line
    assert "Reading config" not in line
    assert "Failed to start" in line
    assert "common/errors" in line
    assert "settings.vnext" in line
    assert len(line) <= 300


def test_xray_error_line_keeps_plain_error(cli):
    assert cli._xray_error_line("inbound[0]: bad") == "inbound[0]: bad"
    assert cli._xray_error_line("") == ""
