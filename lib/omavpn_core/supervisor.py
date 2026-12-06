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
* ``state.json`` пишется только при реальной смене содержимого, ``rev``
  растёт только тогда же; события ``state``/``health``/``activity`` — по
  факту изменения.

**Ни одного действия** над VPN/сервисами здесь нет: только чтение статусов,
запись снапшота под ``OMAVPN_ROOT`` и события. Действия — Ф2+ и FSM.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any, Callable

from . import activity, config, netmap, state, status, traffic
from .events import EventBus, state_event

__all__ = ["Supervisor", "DEFAULT_REFRESH", "STATUS_SECTIONS"]

log = logging.getLogger("omavpn.supervisor")

#: Период основного цикла (статус) по умолчанию.
DEFAULT_REFRESH = 5.0
#: Период сэмплера трафика.
DEFAULT_TRAFFIC_INTERVAL = 1.0
#: Период health-проб (сеть): 10 минут.
DEFAULT_HEALTH_INTERVAL = 600.0
#: Период чтения журнала действий.
DEFAULT_ACTIVITY_INTERVAL = 30.0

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
            self._sampler = traffic.TrafficSampler()
        self._journal = journal if journal is not None else activity.ActivityJournal(root)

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

    # --- один шаг ---------------------------------------------------------
    def tick(self, now: float | None = None) -> bool:
        """Один цикл. ``True`` — снапшот изменился и записан."""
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

        self._maybe_start_health(settings, moment)
        return changed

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
    def _maybe_start_health(self, settings: dict, moment: float) -> None:
        if not self.health_enabled:
            return
        thread = self._health_thread
        if thread is not None and thread.is_alive():
            return
        if self._last_health > 0 and moment - self._last_health < self.health_interval:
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
