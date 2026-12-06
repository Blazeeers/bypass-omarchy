"""Цикл агента: реальные данные дашборда (Ф1a), режим «только чтение».

Что делает супервизор:

* раз в ``status_interval`` (5 с) собирает статус через :mod:`status` и
  раскладывает секции по снапшоту, затем пересчитывает производные поля
  (:func:`state.derive`) и сетевую карту (:func:`netmap.build_map`);
* раз в секунду в **отдельном** daemon-потоке снимает трафик
  (:class:`traffic.TrafficSampler`) и шлёт событие ``traffic``; в ``state``
  точка попадает на ближайшем тике;
* health — только если ``health_enabled`` и прошёл ``health_interval``
  (по умолчанию 600 с). Тяжёлая проба идёт в фоне, чтобы не блокировать цикл;
* журнал действий — раз в ``activity_interval`` (30 с);
* FSM надзора (Ф4b) — на каждом тике: намерение из ``settings``, свежий
  ``health`` и ``tick`` дают :class:`~omavpn_core.fsm.Decision`. Действия
  выполняются **только** через инъектируемый словарь ``actions`` и только при
  ``dry_run=False``; по умолчанию ``dry_run=True`` — решение попадает в
  ``state.fsm.decision``, но система не трогается. ``needs_privileges`` —
  флаг в состоянии, никакого ``pkexec`` из цикла;
* память сети (Ф4b) — только чтение ``zapret-autotune`` через :mod:`netmem`;
* ``state.json`` пишется только при реальной смене содержимого, ``rev``
  растёт только тогда же; события ``state``/``health``/``activity`` — по
  факту изменения.

Старых отдельных heal-путей здесь нет и не должно появляться: единственный
владелец действий — FSM (``actions``). Health-проба идёт с
``--health-json`` (``heal_vpn=False``), поэтому чтение статуса ничего не лечит.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import activity, config, diagnose, fsm, history, netmap, netmem, paths, secrets, state, status, traffic
from .events import EventBus, state_event

__all__ = [
    "Supervisor",
    "DEFAULT_REFRESH",
    "STATUS_SECTIONS",
    "LOG_MAX_BYTES",
    "default_actions",
    "action_ok",
    "rotate_log",
]

log = logging.getLogger("omavpn.supervisor")

#: Период основного цикла (статус) по умолчанию.
DEFAULT_REFRESH = 5.0
#: Период сэмплера трафика.
DEFAULT_TRAFFIC_INTERVAL = 1.0
#: Период health-проб (сеть): 10 минут.
DEFAULT_HEALTH_INTERVAL = 600.0
#: Период чтения журнала действий.
DEFAULT_ACTIVITY_INTERVAL = 30.0
#: Перепровод health при плохом уровне: один отчёт — ещё не приговор.
HEALTH_BAD_RECHECK = 120.0
#: Сколько подряд идущих разных отчётов плохого уровня нужно, чтобы лечить.
HEALTH_BAD_CONFIRM = 2
#: Прежние имена (совместимость со старыми ссылками).
HEALTH_DOWN_RECHECK = HEALTH_BAD_RECHECK
HEALTH_DOWN_CONFIRM = HEALTH_BAD_CONFIRM
#: Порог ротации ``agent.log``: 256 КБ (G8). Старый лог уходит в ``.1``.
LOG_MAX_BYTES = 256 * 1024


def rotate_log(path: str | os.PathLike[str], max_bytes: int = LOG_MAX_BYTES) -> bool:
    """Переименовать разросшийся лог в ``<имя>.1``. ``True`` — ротация была.

    Вызывается до открытия файла на запись: держать два открытых дескриптора
    на одном логе нельзя, иначе старые строки продолжат писаться в ``.1``.
    Предыдущий ``.1`` перезаписывается: храним один архив, как в Windows.
    """
    target = Path(path)
    try:
        if target.stat().st_size <= max(0, int(max_bytes)):
            return False
    except OSError:
        return False
    try:
        os.replace(target, target.with_name(target.name + ".1"))
    except OSError:
        return False
    return True

#: Секции, которые приходят из :func:`status.collect_state`.
STATUS_SECTIONS = (
    "vpn",
    "zapret",
    "tgwsproxy",
    "health",
    "route_audit",
    "routes",
    "refilter",
    "updates",
    "direct",
)

Collector = Callable[..., dict]
Action = Callable[[], Any]


def default_actions() -> dict[str, Action]:
    """Реальные действия агента. Вызываются только при ``dry_run=False``.

    Импорт :mod:`vpn` ленивый: при ``dry_run=True`` (умолчание) модуль не нужен
    и ни один процесс не запускается. ``switch_server`` — подбор лучшей пары;
    это долгая операция, поэтому включать её стоит осознанно.
    """
    from . import vpn

    def switch_server() -> Any:
        """Смена сервера: ``ok`` только если CLI действительно применил выбор."""
        result = vpn.best()
        if isinstance(result, dict) and result.get("ok") and not result.get("applied", False):
            # Нашли лучшую пару, но настройки/переподключение не применились:
            # для FSM это неудача, иначе счётчик неудач сбросится впустую.
            failed = dict(result)
            failed["ok"] = False
            failed["error"] = result.get("error") or "лучшая нода не применена"
            return failed
        return result

    return {
        "start": lambda: vpn.on(),
        "stop": lambda: vpn.off(),
        "heal": lambda: vpn.restart(),
        "switch_server": switch_server,
    }


def action_ok(result: Any) -> bool:
    """Привести ответ действия к ``bool``. ``None`` — «выполнено без ошибки».

    Действия :mod:`vpn` возвращают ``{"ok": bool, ...}``; тестовые фейки могут
    вернуть ``True``/``False`` или ``None``. Исключение обрабатывает
    вызывающий и превращает в ``ok=False``.
    """
    if isinstance(result, dict):
        return bool(result.get("ok", False))
    if result is None:
        return True
    return bool(result)


def _as_float(value: Any, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _net_signature(net: Any) -> tuple[Any, ...] | None:
    """Поля сети, из-за которых стоит писать state (без ``age``)."""
    if not isinstance(net, dict):
        return None
    return (
        net.get("key", ""),
        net.get("iface", ""),
        net.get("strategy", ""),
        net.get("source", ""),
    )


def _dedupe(items: list[Any]) -> list[Any]:
    seen: set[Any] = set()
    out: list[Any] = []
    for item in items:
        key = item if isinstance(item, str) else repr(item)
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


#: Поля ошибок, в которые может попасть текст команды со ссылкой или UUID.
_ERROR_FIELDS = ("last_error", "settings_error", "privileges_reason")


def _redact_snapshot(snapshot: dict[str, Any]) -> None:
    """Маскировать секреты в строках ошибок и журнале перед записью state.

    ``state.json`` читает панель и человек; ``vless://``, UUID и ключи REALITY
    не должны попадать даже в отладочный текст упавшей команды. Полный
    ``redact_obj`` по снапшоту не нужен: черновик телеграм-конфига и route
    overrides сюда не кладутся.
    """
    vpn = snapshot.get("vpn")
    if isinstance(vpn, dict):
        for key in _ERROR_FIELDS:
            value = vpn.get(key)
            if isinstance(value, str) and value:
                vpn[key] = secrets.redact_text(value)
    fsm_state = snapshot.get("fsm")
    if isinstance(fsm_state, dict):
        record = fsm_state.get("last_action")
        if isinstance(record, dict) and isinstance(record.get("error"), str):
            record["error"] = secrets.redact_text(record["error"])
    degraded = snapshot.get("degraded")
    if isinstance(degraded, list):
        snapshot["degraded"] = [
            secrets.redact_text(item) if isinstance(item, str) else item
            for item in degraded
        ]
    activity = snapshot.get("activity")
    if isinstance(activity, list):
        for row in activity:
            if isinstance(row, dict) and isinstance(row.get("text"), str):
                row["text"] = secrets.redact_text(row["text"])


class Supervisor:
    """Периодический цикл агента. Один экземпляр на процесс."""

    def __init__(
        self,
        root: str | os.PathLike[str] | None = None,
        *,
        bus: EventBus | None = None,
        jobs: Any = None,
        refresh: float = DEFAULT_REFRESH,
        status_enabled: bool = True,
        health_enabled: bool = True,
        traffic_enabled: bool = True,
        status_interval: float | None = None,
        traffic_interval: float = DEFAULT_TRAFFIC_INTERVAL,
        health_interval: float = DEFAULT_HEALTH_INTERVAL,
        activity_interval: float = DEFAULT_ACTIVITY_INTERVAL,
        collector: Collector | None = None,
        sampler: Any = None,
        journal: Any = None,
        fsm_instance: fsm.GuardFSM | None = None,
        fsm_policy: fsm.GuardPolicy | None = None,
        clock: Callable[[], float] | None = None,
        actions: dict[str, Action] | None = None,
        dry_run: bool = True,
        privileges: bool = False,
        privileges_reason: str = "",
        net_snapshot: Callable[..., dict] | None = None,
    ) -> None:
        self.root = root
        self.bus = bus if bus is not None else EventBus()
        self.jobs = jobs
        self.refresh = max(0.1, float(refresh))
        self.status_enabled = bool(status_enabled)
        self.health_enabled = bool(health_enabled)
        self.traffic_enabled = bool(traffic_enabled)
        self.status_interval = max(0.1, float(status_interval or self.refresh))
        self.traffic_interval = max(0.1, float(traffic_interval))
        self.health_interval = max(1.0, float(health_interval))
        self.activity_interval = max(0.5, float(activity_interval))

        self._collector: Collector = collector or status.collect_state
        self._sampler = sampler
        if self._sampler is None and self.traffic_enabled:
            # База «за сутки» живёт в state, чтобы перезапуск агента её не терял.
            self._sampler = traffic.TrafficSampler(
                day_file=paths.state_dir(root) / "traffic_day.json"
            )
        self._journal = journal if journal is not None else activity.ActivityJournal(root)

        # --- FSM надзора (Ф4b) ------------------------------------------
        self.dry_run = bool(dry_run)
        self.fsm = (
            fsm_instance
            if fsm_instance is not None
            else fsm.GuardFSM(
                desired="on", policy=fsm_policy, clock=clock, dry_run=dry_run
            )
        )
        # Режим наблюдения принадлежит супервизору: даже инъектированный FSM
        # не должен взводить дедлайны, если действия выполняет не он.
        self.fsm.dry_run = bool(dry_run)
        if privileges:
            self.fsm.set_privileges_required(True, privileges_reason)
        if actions is not None:
            self.actions: dict[str, Action] = dict(actions)
        elif self.dry_run:
            self.actions = {}
        else:
            self.actions = default_actions()
        self.last_action: dict[str, Any] | None = None
        self._net_snapshot = net_snapshot or netmem.snapshot
        self._tick_lock = threading.Lock()

        self.last_error = ""
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._traffic_thread: threading.Thread | None = None
        self._health_thread: threading.Thread | None = None
        self._lock = threading.RLock()
        self._last_status = 0.0
        self._last_activity = 0.0
        self._last_health = 0.0
        self._pending_health: dict | None = None
        #: Подтверждение плохого health: сколько разных отчётов подряд и какой.
        self._health_down_streak = 0
        self._health_down_checked = 0.0
        self._health_bad_level = ""
        self._fsm_bootstrapped = False

    # --- один шаг ---------------------------------------------------------
    def tick(self, now: float | None = None) -> bool:
        """Один цикл. ``True`` — снапшот изменился и записан.

        Блокировка не даёт ручному ``guard.tick`` из API и фоновому циклу
        выполнить действия одновременно (один владелец — FSM).
        """
        with self._tick_lock:
            return self._tick(now)

    def _tick(self, now: float | None = None) -> bool:
        moment = time.time() if now is None else float(now)
        loaded = config.load_settings(self.root)
        settings = loaded.data
        snapshot = state.load_state(self.root)
        state.merge_intent(snapshot, settings)

        degraded = [
            item
            for item in (snapshot.get("degraded") or [])
            if item not in ("settings_error", "status")
        ]
        if not loaded.ok:
            degraded.append("settings_error")

        # --- статус (только чтение) --------------------------------------
        if self.status_enabled and (
            self._last_status <= 0 or moment - self._last_status >= self.status_interval
        ):
            fresh = self._safe_collect(settings, health=False)
            self._last_status = moment
            if fresh is None:
                degraded.append("status")
            else:
                for key in STATUS_SECTIONS:
                    if key in fresh:
                        snapshot[key] = fresh[key]
                degraded.extend(fresh.get("degraded") or [])
                # Карта путей — производная от status/settings, без сети.
                snapshot["netmap"] = netmap.build_map(snapshot, settings)

        # --- health, доехавший из фонового потока ------------------------
        pending = self._take_pending_health()
        health_changed = False
        if pending is not None:
            health_changed = pending != snapshot.get("health")
            snapshot["health"] = pending

        # --- FSM надзора и память сети (Ф4b) -----------------------------
        self._update_health_confirmation(snapshot, moment)
        self._apply_fsm(snapshot, moment)
        self._apply_net(snapshot, moment)
        self._apply_history(snapshot, moment)
        self._apply_diagnose(snapshot, settings)

        # --- журнал действий ---------------------------------------------
        activity_changed = False
        if moment - self._last_activity >= self.activity_interval:
            rows = self._safe_activity()
            self._last_activity = moment
            if rows is not None and rows != snapshot.get("activity"):
                snapshot["activity"] = rows
                activity_changed = True

        # --- трафик: последняя точка сэмплера ----------------------------
        if self._sampler is not None and self.traffic_enabled:
            snapshot["traffic"] = self._sampler.snapshot()

        self._sync_jobs(snapshot)
        state.derive(snapshot, settings, now=moment)
        snapshot["degraded"] = _dedupe(degraded)
        _redact_snapshot(snapshot)

        changed = state.save_state(snapshot, self.root)
        if changed:
            log.debug("state.json обновлён: rev=%s", snapshot.get("rev"))
            self.bus.emit(state_event(snapshot))
        if health_changed:
            self.bus.emit(
                {
                    "type": "health",
                    "level": snapshot.get("health", {}).get("level", "unknown"),
                    "verdict": snapshot.get("health", {}).get("verdict", "unknown"),
                    "checked": snapshot.get("health", {}).get("checked", 0),
                    "items": snapshot.get("health", {}).get("items", []),
                }
            )
        if activity_changed:
            self.bus.emit(
                {"type": "activity", "entries": list(snapshot.get("activity") or [])[:5]}
            )

        self._maybe_start_health(
            settings, moment, str(snapshot.get("health", {}).get("level", "unknown"))
        )
        return changed

    # --- здоровье: свежесть и подтверждение down --------------------------
    def _health_view(
        self, snapshot: dict[str, Any], moment: float
    ) -> tuple[str, float, bool]:
        """``(уровень, checked, свежий)`` по секции health.

        Свежесть та же, что у FSM (``2 * health_minutes``), плюс явный флаг
        ``stale`` от источника: кэш bypass-status живёт 15 минут и может
        держать разовый ``down`` дольше, чем ему можно верить.
        """
        health = snapshot.get("health") if isinstance(snapshot.get("health"), dict) else {}
        verdict = str(health.get("verdict", "") or "").strip().lower()
        level = str(health.get("level", "unknown") or "unknown").strip().lower()
        if verdict == "tuning":
            # Autotune zapret — штатный процесс: ни лечить, ни желтить бар.
            level = "ok"
        if level not in fsm.HEALTH_LEVELS:
            level = "unknown"
        checked = _as_float(health.get("checked"), 0.0)
        stale = bool(health.get("stale", False))
        fresh = bool(
            checked > 0
            and not stale
            and (moment - checked) < self.fsm.policy.freshness()
        )
        return level, checked, fresh

    def _update_health_confirmation(self, snapshot: dict[str, Any], moment: float) -> None:
        """Считать разные отчёты плохого уровня подряд, не накручивая один.

        Подтверждение общее для ``down`` и ``degraded``: разовый флап пробы
        (Telegram через прокси, троттлинг YouTube) не должен запускать restart.
        Серия считается по паре ``(level, checked)``; ``ok``/``unknown`` или
        смена уровня её сбрасывают.
        """
        level, checked, fresh = self._health_view(snapshot, moment)
        if not fresh or level in ("ok", "unknown"):
            self._health_down_streak = 0
            self._health_down_checked = 0.0
            self._health_bad_level = ""
            return
        if checked == self._health_down_checked and level == self._health_bad_level:
            return  # тот же отчёт повторно не считаем
        if (
            level == self._health_bad_level
            and self._health_down_checked > 0
            and checked > self._health_down_checked
        ):
            self._health_down_streak += 1
        else:
            # Новый уровень (в том числе лучше) — серия начинается заново.
            self._health_down_streak = 1
        self._health_down_checked = checked
        self._health_bad_level = level

    def _fsm_health_level(self, snapshot: dict[str, Any], moment: float) -> str:
        """Уровень для FSM: плохой — только после подтверждения двумя отчётами."""
        level, _checked, fresh = self._health_view(snapshot, moment)
        if not fresh:
            return "unknown"
        if level in ("down", "degraded"):
            if (
                self._health_bad_level != level
                or self._health_down_streak < HEALTH_BAD_CONFIRM
            ):
                return "unknown"
        return level

    # --- FSM надзора ------------------------------------------------------
    def set_privileges(self, required: bool, reason: str = "") -> None:
        """Отметить нехватку прав без вызова ``pkexec`` (кнопка у человека)."""
        self.fsm.set_privileges_required(required, reason)

    def _apply_fsm(self, snapshot: dict[str, Any], moment: float) -> None:
        """Скормить FSM намерение и свежий health, выполнить его решение.

        Порядок важен: ``set_desired`` может выдать start/stop, ``update_health``
        — heal, ``tick`` — дедлайн/повтор. Действий за тик не больше одного:
        FSM после выдачи действия находится в CONNECTING/HEALING/STOPPING и
        второго не отдаст.
        """
        intent = snapshot.get("intent") if isinstance(snapshot.get("intent"), dict) else {}
        desired = "off" if str(intent.get("desired", "on")) == "off" else "on"
        self.fsm.set_heal_enabled(bool(intent.get("autoheal", True)))

        if not self._fsm_bootstrapped:
            self._fsm_bootstrapped = True
            vpn_section = snapshot.get("vpn")
            vpn_state = (
                str(vpn_section.get("state", "")) if isinstance(vpn_section, dict) else ""
            )
            if vpn_state in ("on", "partial"):
                # Туннель уже поднят: ``omavpn on`` — это off+on, рестарт не нужен.
                self.fsm.adopt_running(now=moment)

        decisions = [
            self.fsm.set_desired(desired, now=moment),
        ]

        _level, checked, fresh = self._health_view(snapshot, moment)
        fsm_level = self._fsm_health_level(snapshot, moment)
        decisions.append(
            self.fsm.update_health(
                fsm_level,
                checked_at=checked if fresh else 0.0,
                now=moment,
            )
        )
        decisions.append(self.fsm.tick(moment))

        decision = next((item for item in decisions if item.kind), decisions[-1])
        # Все три вызова пишут last_reason; в состоянии оставляем то решение,
        # которое реально выбрано.
        self.fsm.last_reason = decision.reason

        if decision.kind in fsm.ACTION_KINDS:
            if not self.dry_run:
                self.last_action = self._run_action(decision.kind, moment)
            # dry_run: решение видно в state.fsm.decision, действий нет.
        elif decision.kind == "needs_privileges":
            vpn_section = snapshot.setdefault("vpn", {})
            if isinstance(vpn_section, dict):
                vpn_section["needs_privileges"] = True
                vpn_section["privileges_reason"] = decision.reason
        elif not self.fsm.needs_privileges:
            vpn_section = snapshot.get("vpn")
            if isinstance(vpn_section, dict):
                vpn_section["needs_privileges"] = False
                vpn_section.pop("privileges_reason", None)

        fsm_state = self.fsm.to_state_dict(now=moment)
        fsm_state["decision"] = {
            "kind": decision.kind,
            "reason": decision.reason,
            "deadline": decision.deadline,
        }
        fsm_state["dry_run"] = self.dry_run
        fsm_state["last_action"] = self.last_action
        snapshot["fsm"] = fsm_state

    def _run_action(self, kind: str, moment: float) -> dict[str, Any]:
        """Вызвать ровно один инъектированный callback и отдать результат FSM.

        ``moment`` — время решения; результат фиксируем по часам FSM уже после
        действия: долгий ``switch_server`` не должен «завершаться» в прошлом
        (иначе backoff начинается раньше, чем закончилась попытка).
        """
        callback = self.actions.get(kind)
        if callback is None:
            ok = False
            error = f"нет callback для действия {kind}"
        else:
            error = ""
            try:
                ok = action_ok(callback())
            except Exception as exc:  # действие не должно ронять цикл
                ok = False
                error = f"{type(exc).__name__}: {exc}"
                log.exception("действие %s упало", kind)
        finished = self.fsm.now()
        self.fsm.action_result(kind, ok, now=finished)
        record: dict[str, Any] = {
            "kind": kind,
            "ok": bool(ok),
            "at": float(finished),
            "started": float(moment),
        }
        if error:
            record["error"] = error[:300]
        log.info("действие %s: %s", kind, "ok" if ok else f"ошибка ({error})")
        return record

    # --- память сети ------------------------------------------------------
    def _apply_net(self, snapshot: dict[str, Any], moment: float) -> None:
        """Обновить ``state.net``, не двигая ``rev`` из-за одного ``age``."""
        zapret = snapshot.get("zapret") if isinstance(snapshot.get("zapret"), dict) else {}
        key = str(zapret.get("net_key", "") or "").strip()
        iface = str(zapret.get("iface", "") or "").strip()
        try:
            fresh = self._net_snapshot(
                root=self.root,
                key=key or None,
                iface=iface or None,
                now=moment,
            )
        except Exception:
            log.exception("не удалось прочитать память сети")
            return
        if not isinstance(fresh, dict):
            return
        current = snapshot.get("net")
        if _net_signature(fresh) != _net_signature(current):
            snapshot["net"] = fresh

    # --- история и диагностика (Ф6) --------------------------------------
    def _apply_history(self, snapshot: dict[str, Any], moment: float) -> None:
        """Записать строку истории (дедуп по подписи) и обновить сводку."""
        try:
            history.append(snapshot, now=moment, root=self.root)
            snapshot["history_summary"] = history.summary(
                activity=snapshot.get("activity"),
                root=self.root,
                now=moment,
            )
        except Exception:
            log.exception("не удалось обновить историю")

    def _apply_diagnose(self, snapshot: dict[str, Any], settings: dict[str, Any]) -> None:
        """Список проблем по фактам снапшота; сеть не трогается."""
        try:
            snapshot["diagnose"] = diagnose.diagnose(snapshot, settings)
        except Exception:
            log.exception("не удалось построить диагноз")

    # --- цикл -------------------------------------------------------------
    def start(self) -> None:
        """Первый тик и фоновые потоки (основной + трафик)."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        try:
            self.tick()
        except Exception as exc:  # первый тик не должен мешать подняться API
            self.last_error = f"{type(exc).__name__}: {exc}"
            log.exception("первый тик supervisor упал")
        if self.traffic_enabled and self._sampler is not None:
            self._traffic_thread = threading.Thread(
                target=self._traffic_loop, name="omavpn-traffic", daemon=True
            )
            self._traffic_thread.start()
        self._thread = threading.Thread(
            target=self._loop, name="omavpn-supervisor", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        for thread in (self._thread, self._traffic_thread, self._health_thread):
            if thread is not None:
                thread.join(timeout=timeout)
        self._thread = None
        self._traffic_thread = None
        self._health_thread = None

    def _loop(self) -> None:
        while not self._stop.wait(self.refresh):
            try:
                self.tick()
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
                log.exception("тик supervisor упал")

    def _traffic_loop(self) -> None:
        """Раз в секунду снять точку и разослать событие ``traffic``."""
        sampler = self._sampler
        if sampler is None:
            return
        while not self._stop.wait(self.traffic_interval):
            try:
                point = sampler.sample()
            except Exception:
                log.exception("сэмплер трафика упал")
                continue
            try:
                self.bus.emit(
                    {
                        "type": "traffic",
                        "rx": point.get("rx", 0),
                        "tx": point.get("tx", 0),
                        "rx_total": point.get("rx_total", 0),
                        "tx_total": point.get("tx_total", 0),
                        "iface": point.get("iface", ""),
                        "updated": point.get("updated", 0),
                    }
                )
            except Exception:
                log.exception("не удалось отправить событие traffic")

    # --- health в фоне ----------------------------------------------------
    def _maybe_start_health(
        self, settings: dict, moment: float, level: str = "unknown"
    ) -> None:
        if not self.health_enabled:
            return
        thread = self._health_thread
        if thread is not None and thread.is_alive():
            return
        due = self._last_health <= 0 or moment - self._last_health >= self.health_interval
        if not due and level in ("down", "degraded"):
            # Плохой отчёт без подтверждения: перепроверяем раньше обычного
            # периода, чтобы не лечить по разовому флапу пробы.
            due = moment - self._last_health >= HEALTH_BAD_RECHECK
        if not due:
            return
        self._last_health = moment
        thread = threading.Thread(
            target=self._health_work,
            args=(settings,),
            name="omavpn-health",
            daemon=True,
        )
        self._health_thread = thread
        thread.start()

    def _health_work(self, settings: dict) -> None:
        try:
            fresh = self._safe_collect(settings, health=True)
        except Exception:
            log.exception("health-проба упала")
            return
        if not isinstance(fresh, dict):
            return
        health = fresh.get("health")
        if isinstance(health, dict):
            with self._lock:
                self._pending_health = health

    def _take_pending_health(self) -> dict | None:
        with self._lock:
            pending = self._pending_health
            self._pending_health = None
        return pending

    # --- безопасные обёртки ----------------------------------------------
    def _safe_collect(self, settings: dict, *, health: bool) -> dict | None:
        try:
            result = self._collector(settings, health=health)
        except Exception as exc:  # сбор статуса не должен ронять агент
            self.last_error = f"{type(exc).__name__}: {exc}"
            log.exception("сбор статуса упал")
            return None
        return result if isinstance(result, dict) else None

    def _safe_activity(self) -> list | None:
        try:
            return self._journal.collect()
        except Exception:
            log.exception("не удалось прочитать журнал действий")
            return None

    def _sync_jobs(self, snapshot: dict[str, Any]) -> None:
        if self.jobs is None:
            return
        try:
            snapshot["jobs"] = self.jobs.list(active_only=True)
        except Exception:  # не даём реестру задач уронить тик
            log.exception("не удалось прочитать список задач")
