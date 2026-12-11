"""Смена WAN: проба TUN без DNS, окно наблюдения и fail-open.

Живые сеть, VPN и systemd не трогаются: `ip`, `curl`, `logger`, `sleep`,
`systemd-run` и сам CLI подменены заглушками в песочнице ``OMAVPN_ROOT``.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
WORKER = REPO / "bin" / "omavpn-net-rebuild"


def _load_cli():
    loader = importlib.machinery.SourceFileLoader(
        "omavpn_cli_handover", str(REPO / "bin" / "omavpn")
    )
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def cli():
    return _load_cli()


# --------------------------------------------------------------------------- #
# 1. Проба пути через TUN не зависит от системного DNS
# --------------------------------------------------------------------------- #

def test_tun_probe_uses_ip_not_hostname(cli, monkeypatch):
    """После смены WAN резолвер отваливается на секунды — проба по имени
    выдавала живой туннель за мёртвый (замер 2026-12-10)."""
    assert cli.TUN_PROBE_URL.startswith("https://1.1.1.1"), cli.TUN_PROBE_URL

    seen: dict = {}

    def fake_path(url=None):
        seen["path"] = url
        return True

    def fake_run(cmd, timeout=0):
        seen["cmd"] = list(cmd)
        return "200"

    monkeypatch.setattr(cli, "_tun_path_ok", fake_path)
    monkeypatch.setattr(cli, "_run_out", fake_run)

    assert cli._tun_ok() is True
    assert seen["path"] == cli.TUN_PROBE_URL
    joined = " ".join(seen["cmd"])
    assert "1.1.1.1" in joined
    assert "cloudflare.com" not in joined


# --------------------------------------------------------------------------- #
# 2. Worker: окно наблюдения после смены WAN и fail-open
# --------------------------------------------------------------------------- #

def _stub(bindir: Path, name: str, body: str) -> None:
    target = bindir / name
    target.write_text("#!/bin/bash\n" + body, encoding="utf-8")
    target.chmod(0o755)


def _run_worker(
    tmp: Path,
    *,
    healthy: bool = True,
    restart_rc: int = 0,
    wan: str = "eth0",
    prev_wan: str | None = None,
    watch: tuple[str, int] | None = None,
    iface: str = "omavpn0",
    route_dev: str | None = None,
    fail_next: int | None = None,
    mark_ago: int | None = None,
    restart_hang: bool = False,
    restart_timeout: int = 150,
) -> dict:
    home = tmp / "home"
    root = tmp / "root"
    runtime = tmp / "run"
    bindir = tmp / "stub"
    state = root / ".local" / "state" / "omavpn"
    dbindir = root / ".local" / "bin"
    for directory in (home, root, runtime, bindir, state, dbindir):
        directory.mkdir(parents=True, exist_ok=True)

    marks = {
        "restarted": tmp / "restarted",
        "suspended": tmp / "suspended",
        "suspend_args": tmp / "suspend_args",
        "followup": tmp / "followup",
        "log": tmp / "log",
    }
    status = {
        "running": True,
        "mode": "tun",
        "sbox_alive": True,
        "tun_iface": iface,
    }
    cli = dbindir / "omavpn"
    cli.write_text(
        "#!/bin/bash\n"
        'if [ "$1" = "--json" ]; then printf \'%s\\n\' "$FAKE_STATUS"; exit 0; fi\n'
        'if [ "$1" = "restart" ]; then touch "$RESTART_MARK"; '
        'if [ "$RESTART_HANG" = 1 ]; then exec /bin/sleep 30; fi; '
        'echo restart; exit "$RESTART_RC"; fi\n'
        'if [ "$1" = "suspend" ]; then printf \'%s\\n\' "$*" >> "$SUSPEND_ARGS"; '
        "touch \"$SUSPEND_MARK\"; echo ok; exit 0; fi\n"
        'if [ "$1" = "status" ]; then echo "подключён"; exit 0; fi\n'
        "exit 0\n",
        encoding="utf-8",
    )
    cli.chmod(0o755)

    _stub(bindir, "logger", f'echo "$*" >>"{marks["log"]}"\n')
    _stub(bindir, "sleep", "exit 0\n")
    _stub(bindir, "systemd-run", f'touch "{marks["followup"]}"; exit 0\n')
    _stub(bindir, "curl", (
        'case "$*" in\n'
        '  *--socks5-hostname*) echo "$SOCKS_CODE" ;;\n'
        '  *) echo "$TUN_CODE" ;;\n'
        "esac\n"
    ))
    dev = route_dev or iface
    _stub(bindir, "ip", (
        'case "$*" in\n'
        '  "link show dev"*) exit 0 ;;\n'
        f'  "route show table all"*) echo "default dev {dev} table 2022"; exit 0 ;;\n'
        f'  "route get "*) echo "1.1.1.1 via 172.19.0.2 dev {dev} src 172.19.0.1"; exit 0 ;;\n'
        f'  "route show default") echo "default via 192.0.2.1 dev {wan} proto dhcp"; exit 0 ;;\n'
        "  *) exit 0 ;;\n"
        "esac\n"
    ))

    (state / "state.json").write_text(json.dumps(status), encoding="utf-8")
    (state / "liveness-session.json").write_text(
        json.dumps({"state": "on"}), encoding="utf-8"
    )
    if prev_wan is not None:
        (runtime / "omavpn-net.wan").write_text(prev_wan + "\n", encoding="utf-8")
    if watch is not None:
        (runtime / "omavpn-net.watch").write_text(
            f"{watch[0]} {watch[1]}\n", encoding="utf-8"
        )
    if fail_next is not None:
        (runtime / "omavpn-net.fail").write_text(
            f"{fail_next}\n2\n", encoding="utf-8"
        )
    if mark_ago is not None:
        (runtime / "omavpn-net.last").write_text(
            f"{int(time.time()) - mark_ago}\n", encoding="utf-8"
        )

    env = {
        "PATH": str(bindir) + ":" + os.environ.get("PATH", ""),
        "HOME": str(home),
        "OMAVPN_ROOT": str(root),
        "OMAVPN_SYSTEM_BIN": str(root / "system-bin"),
        "XDG_RUNTIME_DIR": str(runtime),
        "FAKE_STATUS": json.dumps(status),
        "RESTART_MARK": str(marks["restarted"]),
        "SUSPEND_MARK": str(marks["suspended"]),
        "SUSPEND_ARGS": str(marks["suspend_args"]),
        "FOLLOWUP_MARK": str(marks["followup"]),
        "RESTART_RC": str(restart_rc),
        "RESTART_HANG": "1" if restart_hang else "0",
        "OMAVPN_NET_RESTART_TIMEOUT": str(restart_timeout),
        "SOCKS_CODE": "200" if healthy else "000",
        "TUN_CODE": "200" if healthy else "000",
        "OMAVPN_NET_WAN_WAIT": "0",
        "OMAVPN_NET_SETTLE": "0",
        "OMAVPN_NET_WATCH_STEP": "30",
        "OMAVPN_NET_WATCH_WINDOW": "300",
        "LANG": "C.UTF-8",
    }
    done = subprocess.run(
        ["bash", str(WORKER)], capture_output=True, text=True, env=env, timeout=60
    )
    log = marks["log"].read_text("utf-8") if marks["log"].exists() else ""
    return {
        "rc": done.returncode,
        "log": log,
        "restarted": marks["restarted"].is_file(),
        "suspended": marks["suspended"].is_file(),
        "suspend_args": (
            marks["suspend_args"].read_text("utf-8")
            if marks["suspend_args"].exists() else ""
        ),
        "followup": marks["followup"].is_file(),
        "watch": runtime / "omavpn-net.watch",
    }


def test_handover_arms_watch_without_restart(tmp_path):
    res = _run_worker(tmp_path, healthy=True)
    assert res["rc"] == 0
    assert not res["restarted"], "здоровый туннель перезапускать не нужно"
    assert res["followup"], "после смены WAN нет отложенной проверки"
    assert res["watch"].is_file(), "окно наблюдения не сохранено"
    assert "наблюдаю за туннелем" in res["log"]


def test_same_wan_does_not_arm_watch(tmp_path):
    res = _run_worker(tmp_path, healthy=True, prev_wan="eth0")
    assert res["rc"] == 0
    assert not res["followup"], "повторное событие на том же WAN не должно ставить окно"
    assert not res["watch"].exists()


def test_expired_watch_is_dropped(tmp_path):
    old = int(time.time()) - 600
    res = _run_worker(tmp_path, healthy=True, prev_wan="eth0",
                      watch=("eth0", old))
    assert res["rc"] == 0
    assert not res["followup"], "окно истекло — проверку ставить не нужно"
    assert not res["watch"].exists(), "просроченное окно осталось"


def test_active_watch_is_checked_and_rescheduled(tmp_path):
    res = _run_worker(tmp_path, healthy=True, prev_wan="eth0",
                      watch=("eth0", int(time.time()) + 300))
    assert res["rc"] == 0
    assert not res["restarted"]
    assert res["followup"], "активное окно не продолжило цепочку проверок"


def test_failed_restart_removes_tun_fail_open(tmp_path):
    res = _run_worker(tmp_path, healthy=False, restart_rc=1)
    assert res["rc"] != 0
    assert res["restarted"]
    assert res["suspended"], "после неудачного restart TUN оставлен поднятым"
    assert "--force" in res["suspend_args"]
    assert "fail-open" in res["log"]
    assert not res["watch"].exists(), "окно наблюдения пережило снятие TUN"


def test_watch_heals_when_tunnel_stalls_after_handover(tmp_path):
    """Сеанс к ноде умирает позже handover: проверка окна лечит по факту."""
    res = _run_worker(tmp_path, healthy=False, restart_rc=0, prev_wan="eth0",
                      watch=("eth0", int(time.time()) + 300))
    assert res["rc"] == 0
    assert res["restarted"], "провалившаяся проверка окна не перезапустила VPN"
    assert res["followup"], "после лечения окно не продолжило наблюдение"


def test_backoff_keeps_watch_alive(tmp_path):
    """Пауза после неудачного ремонта не должна обрывать окно наблюдения."""
    res = _run_worker(tmp_path, healthy=True, prev_wan="eth0",
                      watch=("eth0", int(time.time()) + 300),
                      fail_next=int(time.time()) + 120)
    assert res["rc"] == 0
    assert not res["restarted"], "во время паузы ремонт запускаться не должен"
    assert "пауза после неудачного ремонта" in res["log"]
    assert res["watch"].is_file(), "пауза сбросила окно наблюдения"
    assert res["followup"], "пауза не поставила следующую проверку окна"


def test_antiflap_keeps_watch_alive(tmp_path):
    """Анти-флап не должен обрывать окно наблюдения."""
    res = _run_worker(tmp_path, healthy=True, prev_wan="eth0",
                      watch=("eth0", int(time.time()) + 300), mark_ago=5)
    assert res["rc"] == 0
    assert not res["restarted"]
    assert "пропуск: восстановление было" in res["log"]
    assert res["watch"].is_file(), "анти-флап сбросил окно наблюдения"
    assert res["followup"], "анти-флап не поставил следующую проверку окна"


def test_tun_route_match_is_literal(tmp_path):
    """Точка в имени интерфейса — не regex: `grep -q` без -F ложно матчил
    чужой маршрут (`omavpn.1` против `omavpnX1`) и выдавал мёртвый стек за живой."""
    res = _run_worker(tmp_path, healthy=True, iface="omavpn.1",
                      route_dev="omavpnX1")
    assert res["restarted"], "чужой интерфейс принят за TUN — точка сыграла regex"
    assert "восстановление:" in res["log"]


def test_hung_restart_times_out_and_fails_open(tmp_path):
    """Подвисший restart не должен держать oneshot до systemd-таймаута: по
    `timeout` управление возвращается в worker, и fail-open снимает TUN."""
    res = _run_worker(tmp_path, healthy=False, restart_hang=True,
                      restart_timeout=1)
    assert res["restarted"], "restart не запускался"
    assert res["rc"] == 124, f"код {res['rc']}: таймаут restart не сработал"
    assert "не уложился в 1 с" in res["log"], res["log"]
    assert res["suspended"], "после таймаута restart TUN оставлен поднятым"
    assert "--force" in res["suspend_args"]


def test_zero_restart_timeout_falls_back_to_default(tmp_path):
    """RESTART_TIMEOUT=0 (или мусор) вернул бы исходный баг: oneshot без
    ограничения живёт до таймаута systemd. Эффективное значение видно в логе."""
    res = _run_worker(tmp_path, healthy=True, restart_timeout=0)
    assert res["rc"] == 0
    assert "restart не дольше 150 с" in res["log"], res["log"]
