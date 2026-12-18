"""«Отключить всё» и смена сети: система не остаётся без прямого интернета.

Проверяем, что режим «Отключить всё»:
* ставит desired_mode=off и persistent-метку all-off;
* guard, net-rebuild и zapret-rebind не поднимают ничего обратно после смены
  Wi-Fi/Ethernet и перезапуска агента;
* явный ручной `omavpn on` снимает метку и возвращает desired_mode=on;
* `omavpn off` синхронизирует desired_mode, чтобы FSM не поднял VPN снова.
"""

from __future__ import annotations

import fcntl
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from omavpn_core import actions, config, panic, paths

REPO = Path(__file__).resolve().parents[1]
BASH = shutil.which("bash") or "/bin/bash"
GUARD = REPO / "bin" / "omavpn-guard"
WORKER = REPO / "bin" / "omavpn-net-rebuild"


def _load_cli(name="omavpn_cli_failsafe"):
    loader = importlib.machinery.SourceFileLoader(name, str(REPO / "bin" / "omavpn"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def test_panic_sets_desired_off_and_marker(tmp_path):
    report = panic.disable_all(
        {
            "vpn_stop": lambda: {"ok": True},
            "tgws_stop": lambda: {"ok": True},
            "zapret_stop": lambda: {"ok": True},
        },
        root=tmp_path,
        probe=lambda: True,
    )
    assert report["ok"] is True
    settings = config.load_settings(tmp_path).data
    assert settings["desired_mode"] == "off"
    assert settings["autoconnect"] is False
    assert settings["local_recovery"] is False
    assert paths.all_off_path(tmp_path).is_file()


def test_panic_still_marks_off_when_vpn_stop_fails(tmp_path):
    report = panic.disable_all(
        {"vpn_stop": lambda: {"ok": False, "error": "busy"}},
        root=tmp_path,
        probe=lambda: None,
    )
    assert report["ok"] is False
    assert paths.all_off_path(tmp_path).is_file()
    assert config.load_settings(tmp_path).data["desired_mode"] == "off"


def test_guard_skips_everything_when_all_off_marker_present(tmp_path):
    root = tmp_path / "root"
    marker = paths.all_off_path(root)
    marker.parent.mkdir(parents=True)
    marker.write_text("1\n", encoding="utf-8")
    env = dict(
        os.environ,
        HOME=str(tmp_path / "home"),
        OMAVPN_ROOT=str(root),
        PATH=os.environ.get("PATH", ""),
        LANG="C.UTF-8",
    )
    (tmp_path / "home").mkdir()
    done = subprocess.run([BASH, str(GUARD)], capture_output=True, text=True,
                          env=env, timeout=20)
    assert done.returncode == 0, done.stdout + done.stderr
    log = root / ".local" / "state" / "omavpn-guard" / "guard.log"
    assert "режим «Отключить всё»" in log.read_text(encoding="utf-8")


def test_net_rebuild_skips_when_all_off_marker_present(tmp_path):
    root = tmp_path / "root"
    runtime = tmp_path / "run"
    bindir = tmp_path / "stub"
    for directory in (root, runtime, bindir):
        directory.mkdir(parents=True, exist_ok=True)
    state = root / ".local" / "state" / "omavpn"
    state.mkdir(parents=True, exist_ok=True)
    marker = state / "all-off"
    marker.write_text("1\n", encoding="utf-8")
    (state / "state.json").write_text(json.dumps({"running": True, "mode": "tun"}))
    (state / "liveness-session.json").write_text('{"state":"on"}')
    log = tmp_path / "log"
    # Даже если бы worker пошёл дальше — вот эти заглушки отметили бы действие.
    for name, body in {
        "logger": f'echo "$*" >>"{log}"\n',
        "curl": "echo 200\n",
        "ip": "echo 'default via 192.0.2.1 dev eth0'\n",
        "sleep": "exit 0\n",
    }.items():
        path = bindir / name
        path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        path.chmod(0o755)
    cli = root / ".local" / "bin" / "omavpn"
    cli.parent.mkdir(parents=True, exist_ok=True)
    cli.write_text("#!/bin/sh\ntouch '\''" + str(tmp_path / "called") + "'\''\nexit 0\n")
    cli.chmod(0o755)
    env = dict(
        os.environ,
        HOME=str(tmp_path / "home"),
        OMAVPN_ROOT=str(root),
        OMAVPN_SYSTEM_BIN=str(root / "system-bin"),
        XDG_RUNTIME_DIR=str(runtime),
        PATH=f"{bindir}:{os.environ.get('PATH', '')}",
        OMAVPN_NET_WAN_WAIT="0",
        OMAVPN_NET_SETTLE="0",
    )
    (tmp_path / "home").mkdir()
    done = subprocess.run([BASH, str(WORKER)], capture_output=True, text=True,
                          env=env, timeout=20)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "режим «Отключить всё»" in log.read_text(encoding="utf-8")
    assert not (tmp_path / "called").exists(), "CLI не должен вызываться в all-off"


def test_explicit_off_sets_desired_off_and_on_clears_marker(sandbox, monkeypatch):
    cli = _load_cli()
    cli.SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    cli.set_settings(desired_mode="on")
    monkeypatch.setattr(cli, "stop_proc", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_session_off", lambda: None)

    assert cli.cmd_off()["ok"] is True
    assert cli.settings()["desired_mode"] == "off"

    # Явный on снимает метку all-off и возвращает desired_mode=on.
    cli.ALL_OFF_FILE.parent.mkdir(parents=True, exist_ok=True)
    cli.ALL_OFF_FILE.write_text("1\n", encoding="utf-8")
    called = {}

    def fake_cmd_on(*a, **k):
        called["on"] = True
        return {"ok": True}

    monkeypatch.setattr(cli, "_cmd_on", fake_cmd_on)
    assert cli.cmd_on(0, -1, "tun", quiet=True)["ok"] is True
    assert called.get("on") is True
    assert not cli.ALL_OFF_FILE.exists()
    assert cli.settings()["desired_mode"] == "on"


def test_auto_start_after_subscription_respects_all_off_marker(sandbox, monkeypatch,
                                                               tmp_path):
    cli = _load_cli()
    cli.SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    cli.set_settings(desired_mode="on")
    # Условия, при которых без проверки метки автостарт дошёл бы до cmd_on.
    xray = tmp_path / "xray"
    sbox = tmp_path / "sing-box"
    for binary in (xray, sbox):
        binary.write_text("#!/bin/sh\n", encoding="utf-8")
        binary.chmod(0o755)
    monkeypatch.setattr(cli, "XRAY_BIN", xray)
    monkeypatch.setattr(cli, "SB_BIN", sbox)
    monkeypatch.setattr(cli, "profiles", lambda: [{"index": 0}])
    monkeypatch.setattr(
        cli, "cmd_on",
        lambda *a, **k: pytest.fail("автостарт не должен поднимать VPN при all-off"))
    cli.ALL_OFF_FILE.parent.mkdir(parents=True, exist_ok=True)
    cli.ALL_OFF_FILE.write_text("1\n", encoding="utf-8")

    started, error = cli._auto_start_after_subscription(quiet=True)

    assert started is False and error == ""
    assert cli.ALL_OFF_FILE.exists()

    # Повторное сохранение той же подписки идёт через тот же автостарт.
    monkeypatch.delenv("OMAVPN_SUB_URL", raising=False)
    cli.SUBSCRIPTION_FILE.write_text("https://sub.example.com/x\n", encoding="utf-8")
    payload = cli.subscription_set("https://sub.example.com/x")
    assert payload["ok"] is True and payload["started"] is False
    assert cli.ALL_OFF_FILE.exists()


def test_inflight_start_aborts_when_all_off_marker_appears(sandbox, monkeypatch):
    cli = _load_cli()
    cli.ALL_OFF_FILE.parent.mkdir(parents=True, exist_ok=True)
    cli.ALL_OFF_FILE.write_text("1\n", encoding="utf-8")
    monkeypatch.setattr(cli, "spawn", lambda *a, **k: pytest.fail("не должен стартовать"))
    with pytest.raises(RuntimeError, match="Отключить всё"):
        cli._cmd_on(0, -1, "tun")


def test_actions_start_clears_all_off_marker(sandbox, monkeypatch):
    marker = paths.all_off_path()
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("1\n", encoding="utf-8")
    monkeypatch.setenv("OMAVPN_ZAPRET_UNIT", "zapret2.service")
    monkeypatch.setattr(actions, "_run_command", lambda *a, **k: subprocess.CompletedProcess(a[0], 0, "", ""))
    assert actions.zapret("start")["ok"] is True
    assert not marker.exists()


def test_dispatcher_hook_ignores_network_when_zapret_disabled():
    text = (REPO / "zapret" / "zapret2-strategy-install.sh").read_text(encoding="utf-8")
    begin = text.index('write_file "$NM_DIR/90-zapret2-strategy" 755')
    end = text.index("\nEOF\n", begin)
    hook = text[begin:end]
    assert "systemctl is-enabled --quiet zapret2.service" in hook
    assert hook.index("systemctl is-enabled --quiet zapret2.service") < hook.index("zapret2-strategy physical")
