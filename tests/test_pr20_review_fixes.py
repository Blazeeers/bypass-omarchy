"""Правки по ревью PR #20: бюджет юнита, лок suspend и текст `omavpn suspend`.

Живые сеть, VPN и systemd не трогаются: CLI загружается как модуль, лок берётся
на файле в ``tmp_path``, юнит разбирается как текст.
"""

from __future__ import annotations

import fcntl
import importlib.machinery
import importlib.util
import json
import os
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


def _load_cli():
    loader = importlib.machinery.SourceFileLoader(
        "omavpn_cli_pr20", str(REPO / "bin" / "omavpn")
    )
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def cli():
    return _load_cli()


# --------------------------------------------------------------------------- #
# 1. Бюджет времени: юнит должен перекрывать худший прогон worker'а
# --------------------------------------------------------------------------- #

def test_unit_timeout_covers_worst_case_run():
    """Если systemd убьёт oneshot посреди `omavpn restart`, fail-open не
    выполнится и мёртвый TUN останется — ровно то, что PR и лечит."""
    unit = (REPO / "system" / "omavpn-net-rebuild.service").read_text("utf-8")
    found = re.findall(r"^TimeoutStartSec=(\d+)$", unit, re.M)
    assert found, "в юните нет TimeoutStartSec"
    timeout = int(found[0])

    worker = (REPO / "bin" / "omavpn-net-rebuild").read_text("utf-8")
    settle_cap = int(re.search(r'\[ "\$SETTLE" -gt (\d+) \]', worker).group(1))
    wan_cap = int(re.search(r'\[ "\$WAN_WAIT" -gt (\d+) \]', worker).group(1))
    probe_times = [int(x) for x in re.findall(r"--max-time (\d+)", worker)]
    assert probe_times, "у проб нет ограничения времени"
    restart = re.search(
        r'RESTART_TIMEOUT="\$\{OMAVPN_NET_RESTART_TIMEOUT:-(\d+)\}"', worker
    )
    assert restart, "у restart нет дефолтного таймаута RESTART_TIMEOUT"
    # Таймаут должен реально применяться к вызову restart, а не лежать рядом.
    assert re.search(
        r'timeout --kill-after="\$RESTART_KILL_AFTER" "\$attempt_timeout" "\$OMAVPN"',
        worker,
    ), "restart не ограничен внешним timeout — юнит может убить worker"
    # Суммарный бюджет цикла ретраев: все попытки и паузы между ними вместе.
    budget = re.search(
        r'RESTART_BUDGET="\$\{OMAVPN_NET_RESTART_BUDGET:-(\d+)\}"', worker
    )
    assert budget, "у цикла ретраев нет суммарного бюджета RESTART_BUDGET"
    kill_after = int(re.search(r"^RESTART_KILL_AFTER=(\d+)$", worker, re.M).group(1))
    # Одна попытка с добиванием timeout'ом обязана влезать в бюджет.
    assert int(restart.group(1)) + kill_after <= int(budget.group(1)), (
        "RESTART_TIMEOUT + добивание больше RESTART_BUDGET"
    )
    # sleep 3 после restart и две паузы с запасом на запуск/лог.
    worst = settle_cap + wan_cap + sum(probe_times) + int(budget.group(1)) + 3

    assert timeout >= 300, f"TimeoutStartSec={timeout} с: меньше согласованных 300"
    assert timeout > worst, (
        f"TimeoutStartSec={timeout} с не перекрывает худший прогон {worst} с"
    )


# --------------------------------------------------------------------------- #
# 2. suspend ждёт короткий чужой лок вместо мгновенного «занято»
# --------------------------------------------------------------------------- #

@pytest.fixture
def held_ctrl_lock(cli, tmp_path, monkeypatch):
    """Занятый ctrl.lock. flock привязан к open file description, поэтому
    второй open() в том же процессе честно конфликтует."""
    monkeypatch.setattr(cli, "STATE", tmp_path / "state")
    monkeypatch.setattr(cli, "CTRL_LOCK", tmp_path / "ctrl.lock")
    cli.STATE.mkdir(parents=True, exist_ok=True)
    fd = os.open(cli.CTRL_LOCK, os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        yield fd
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def test_suspend_waits_for_short_ctrl_lock(cli, monkeypatch, held_ctrl_lock):
    """suspend зовётся при смене сети, когда restart может держать лок."""
    slept: list[float] = []

    def fake_sleep(seconds):
        slept.append(seconds)
        fcntl.flock(held_ctrl_lock, fcntl.LOCK_UN)  # лок отпустили, пока ждали

    monkeypatch.setattr(cli.time, "sleep", fake_sleep)
    monkeypatch.setattr(cli, "has_physical_default_route", lambda: False)
    suspended: list[str] = []

    def fake_suspend(reason):
        suspended.append(reason)
        return {"ok": True, "running": False}

    monkeypatch.setattr(cli, "_suspend_tunnel", fake_suspend)

    assert cli.cmd_suspend("нет WAN")["ok"] is True
    assert slept, "suspend упал на занятом локе вместо короткого ожидания"
    assert suspended == ["нет WAN"]


def test_suspend_busy_lock_survives_several_seconds(cli, monkeypatch, held_ctrl_lock):
    """Долгий чужой лок по-прежнему даёт «занято», но только после 3–5 с попыток."""
    attempts: list[float] = []
    monkeypatch.setattr(cli.time, "sleep", lambda seconds: attempts.append(seconds))
    monkeypatch.setattr(cli, "has_physical_default_route", lambda: False)
    monkeypatch.setattr(
        cli, "_suspend_tunnel",
        lambda *a, **k: pytest.fail("TUN снят без ctrl.lock"),
    )

    with pytest.raises(RuntimeError, match="другой процесс управляет VPN"):
        cli.cmd_suspend("нет WAN")

    waited = len(attempts) * cli.CTRL_LOCK_RETRY_DELAY
    assert attempts, "повторов не было — suspend падает сразу, как до правки"
    assert 3.0 <= waited <= 5.0, f"ожидание лока {waited:.1f} с вне коридора 3–5 с"


# --------------------------------------------------------------------------- #
# 3. Текст `omavpn suspend`, когда сеть вернулась
# --------------------------------------------------------------------------- #

def test_suspend_text_does_not_promise_teardown(cli, monkeypatch, capsys):
    monkeypatch.setattr(
        cli, "cmd_suspend",
        lambda reason="", force=False: {"ok": True, "running": True, "suspended": False},
    )
    assert cli.main(["suspend"]) == 0
    out = capsys.readouterr().out
    assert "сеть вернулась" in out
    assert "Туннель снят" not in out, "обещание снятия при живом TUN"


def test_suspend_text_after_real_teardown(cli, monkeypatch, capsys):
    monkeypatch.setattr(
        cli, "cmd_suspend",
        lambda reason="", force=False: {"ok": True, "running": False, "suspended": True},
    )
    assert cli.main(["suspend"]) == 0
    assert "Туннель снят, сессия сохранена" in capsys.readouterr().out


def test_suspend_json_is_passed_through_unchanged(cli, monkeypatch, capsys):
    payload = {"ok": True, "running": True, "suspended": False}
    monkeypatch.setattr(
        cli, "cmd_suspend", lambda reason="", force=False: dict(payload)
    )
    assert cli.main(["--json", "suspend"]) == 0
    assert json.loads(capsys.readouterr().out) == payload
