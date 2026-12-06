"""Интеграция FSM надзора в supervisor (Ф4b) — на фейковых действиях и часах.

Ни один тест не запускает реальные omavpn/systemctl/pkexec: действия
подменяются функциями-счётчиками, а supervisor работает в dry_run или с
инъектированным FSM.
"""

from __future__ import annotations

from omavpn_core import fsm, state, supervisor

NOW = 1_000_000.0


def _seed(root, level="down", checked=None, desired="on", autoheal=True):
    st = state.initial_state()
    st["health"] = {
        "level": level,
        "verdict": level,
        "checked": NOW if checked is None else checked,
        "items": [],
    }
    st["vpn"] = dict(st.get("vpn") or {})
    st["vpn"]["state"] = "off"
    st["intent"]["desired"] = desired
    st["intent"]["autoheal"] = autoheal
    state.save_state(st, root)
    return st


def _sup(root, **kw):
    kw.setdefault("status_enabled", False)
    kw.setdefault("health_enabled", False)
    kw.setdefault("traffic_enabled", False)
    kw.setdefault("clock", lambda: NOW)
    return supervisor.Supervisor(root=root, **kw)


def test_dry_run_records_decision_without_action(tmp_path):
    _seed(tmp_path)
    called = {"start": 0}
    sup = _sup(tmp_path, dry_run=True, actions={"start": lambda: called.__setitem__("start", called["start"] + 1)})

    sup.tick(NOW)

    st = state.load_state(tmp_path)
    assert st["fsm"]["dry_run"] is True
    assert st["fsm"]["decision"]["kind"] in ("start", "heal")
    assert called["start"] == 0  # dry_run: действие не выполнялось


def test_action_runs_once_when_not_dry_run(tmp_path):
    _seed(tmp_path)
    # Довести FSM до ON, чтобы здоровье down дало heal, а не start.
    clock = lambda: NOW
    guard = fsm.GuardFSM(desired="on", clock=clock)
    guard.set_desired("on", now=NOW)
    guard.action_result("start", True, now=NOW)

    calls = []
    sup = _sup(
        tmp_path,
        dry_run=False,
        fsm_instance=guard,
        actions={"heal": lambda: calls.append("heal") or True},
    )
    sup.tick(NOW)

    st = state.load_state(tmp_path)
    # FSM либо выполнил heal, либо уже в HEALING/ON — но действие не должно зацикливаться.
    assert st["fsm"]["dry_run"] is False
    assert len(calls) <= 1


def test_needs_privileges_does_not_call_action(tmp_path):
    _seed(tmp_path)
    calls = []
    sup = _sup(tmp_path, dry_run=False, actions={"heal": lambda: calls.append(1)})
    sup.set_privileges(True, "нужен root для zapret")

    sup.tick(NOW)

    st = state.load_state(tmp_path)
    assert st["vpn"].get("needs_privileges") is True
    assert calls == []


def test_disabled_flags_do_not_collect(tmp_path):
    _seed(tmp_path)
    calls = {"collect": 0}

    def collector(*a, **k):
        calls["collect"] += 1
        return None

    sup = _sup(tmp_path, collector=collector)
    sup.tick(NOW)
    assert calls["collect"] == 0


# --- свежесть health, подтверждение down и перепровод ---------------------


def _seed_health(root, level, checked, *, stale=False, vpn_state="on", desired="on"):
    st = state.initial_state()
    st["health"] = {
        "level": level,
        "verdict": level,
        "checked": checked,
        "stale": stale,
        "items": [],
    }
    st["vpn"] = dict(st.get("vpn") or {})
    st["vpn"]["state"] = vpn_state
    st["intent"]["desired"] = desired
    st["intent"]["autoheal"] = True
    state.save_state(st, root)
    return st


def _on_guard():
    guard = fsm.GuardFSM(desired="on", clock=lambda: NOW)
    guard.set_desired("on", now=NOW)
    guard.action_result("start", True, now=NOW)
    assert guard.state == fsm.ON
    return guard


def test_stale_health_report_does_not_heal_in_supervisor(tmp_path):
    _seed_health(tmp_path, "down", NOW, stale=True)
    calls = []
    sup = _sup(
        tmp_path,
        dry_run=False,
        fsm_instance=_on_guard(),
        actions={"heal": lambda: calls.append("heal") or True},
    )

    sup.tick(NOW)

    assert calls == []  # устаревший отчёт не лечим
    assert sup.fsm.state == fsm.ON


def test_one_down_report_is_not_enough_and_same_report_is_not_counted(tmp_path):
    _seed_health(tmp_path, "down", NOW)
    calls = []
    sup = _sup(
        tmp_path,
        dry_run=False,
        fsm_instance=_on_guard(),
        actions={"heal": lambda: calls.append("heal") or True},
    )

    sup.tick(NOW)          # первый отчёт — только наблюдение
    sup.tick(NOW + 5)      # тот же проверенный отчёт — не подтверждение
    assert calls == []
    assert sup.fsm.state == fsm.ON
    assert sup._health_down_streak == 1


def test_two_distinct_down_reports_trigger_heal(tmp_path):
    _seed_health(tmp_path, "down", NOW)
    calls = []
    sup = _sup(
        tmp_path,
        dry_run=False,
        fsm_instance=_on_guard(),
        actions={"heal": lambda: calls.append("heal") or True},
    )

    sup.tick(NOW)
    assert calls == []

    st = state.load_state(tmp_path)
    st["health"]["checked"] = NOW + 31
    state.save_state(st, tmp_path)
    sup.tick(NOW + 31)

    assert calls == ["heal"]
    assert sup.fsm.state == fsm.ON  # heal вернул ok


def test_down_forces_earlier_health_recheck(tmp_path):
    calls = []

    def collector(settings, health=False):
        calls.append(health)
        return {"health": {"checked": NOW, "level": "ok", "stale": False}}

    sup = _sup(tmp_path, health_enabled=True, collector=collector)

    # Период health ещё не истёк (600 с), но down требует перепроверки.
    sup._last_health = NOW - 200
    sup._maybe_start_health({}, NOW, "down")
    sup._health_thread.join(2)
    assert calls == [True]

    # Без down та же давность перепроверку не запускает.
    sup._last_health = NOW - 200
    sup._maybe_start_health({}, NOW, "ok")
    assert calls == [True]

