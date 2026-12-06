"""Цикл агента: перечитывание настроек/состояния и запись снапшота.

Ф0 — только каркас. Здесь есть:

* загрузка ``settings.json`` → ``state.intent`` (``merge_intent``);
* периодическая запись ``state.json`` (``rev`` растёт только при реальном
  изменении содержимого — это делает :func:`omavpn_core.state.save_state`);
* событие ``state`` при смене ``rev``;
* синхронизация списка активных задач в ``state.jobs``.

Места под будущие проверки (health, guard, audit, traffic, updates) помечены
``TODO`` и ничего не делают: Ф0 не имеет права трогать сеть, VPN или сервисы.
"""

from __future__ import annotations

import logging
import os
import threading
from typing import Any

from . import config, state
from .events import EventBus, state_event

__all__ = ["Supervisor"]

log = logging.getLogger("omavpn.supervisor")

#: Период цикла по умолчанию. Реальные проверки health/traffic придут в Ф1.
DEFAULT_REFRESH = 5.0


class Supervisor:
    """Периодический цикл агента. Один экземпляр на процесс."""

    def __init__(
        self,
        root: str | os.PathLike[str] | None = None,
        *,
        bus: EventBus | None = None,
        jobs: Any = None,
        refresh: float = DEFAULT_REFRESH,
    ) -> None:
        self.root = root
        self.bus = bus if bus is not None else EventBus()
        self.jobs = jobs
        self.refresh = max(0.1, float(refresh))
        self.last_error = ""
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # --- один шаг ---------------------------------------------------------
    def tick(self) -> bool:
        """Один цикл. Возвращает ``True``, если снапшот изменился и записан."""
        loaded = config.load_settings(self.root)
        snapshot = state.load_state(self.root)
        state.merge_intent(snapshot, loaded.data)

        degraded = snapshot.get("degraded")
        if not isinstance(degraded, list):
            degraded = []
        degraded = [item for item in degraded if item != "settings_error"]
        if not loaded.ok:
            degraded.append("settings_error")
        snapshot["degraded"] = degraded

        self._sync_jobs(snapshot)

        # --- каркас под будущие фазы (ничего не выполняют) ----------------
        self._refresh_vpn(snapshot)          # TODO Ф2: процессы, iface, ports
        self._refresh_health(snapshot)       # TODO Ф1: health-проверки
        self._refresh_traffic(snapshot)      # TODO Ф1: сэмплер 1 Гц
        self._refresh_audit(snapshot)        # TODO Ф1/Ф4: аудит маршрутов
        self._refresh_activity(snapshot)     # TODO Ф1: журнал действий
        self._refresh_updates(snapshot)      # TODO Ф7: проверка обновлений

        changed = state.save_state(snapshot, self.root)
        if changed:
            log.debug("state.json обновлён: rev=%s", snapshot.get("rev"))
            self.bus.emit(state_event(snapshot))
        return changed

    # --- цикл -------------------------------------------------------------
    def start(self) -> None:
        """Сделать первый тик и запустить фоновый поток."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        try:
            self.tick()
        except Exception as exc:  # первый тик не должен мешать подняться API
            self.last_error = f"{type(exc).__name__}: {exc}"
            log.exception("первый тик supervisor упал")
        self._thread = threading.Thread(
            target=self._loop, name="omavpn-supervisor", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=timeout)
        self._thread = None

    def _loop(self) -> None:
        while not self._stop.wait(self.refresh):
            try:
                self.tick()
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
                log.exception("тик supervisor упал")
            # TODO Ф1: health по расписанию, traffic 1 Гц, guard/audit.

    # --- скелетные места --------------------------------------------------
    def _sync_jobs(self, snapshot: dict[str, Any]) -> None:
        if self.jobs is None:
            return
        try:
            snapshot["jobs"] = self.jobs.list(active_only=True)
        except Exception:  # не даём реестру задач уронить тик
            log.exception("не удалось прочитать список задач")

    def _refresh_vpn(self, snapshot: dict[str, Any]) -> None:
        # TODO Ф2: по state.vpn.pids (pid+starttime) обновлять state/uptime.
        return None

    def _refresh_health(self, snapshot: dict[str, Any]) -> None:
        # TODO Ф1: health_items()/уровень/кэш в state.health.
        return None

    def _refresh_traffic(self, snapshot: dict[str, Any]) -> None:
        # TODO Ф1: traffic.py, ring buffer 120, событие traffic.
        return None

    def _refresh_audit(self, snapshot: dict[str, Any]) -> None:
        # TODO Ф1/Ф4: аудит по расписанию; сейчас — ничего.
        return None

    def _refresh_activity(self, snapshot: dict[str, Any]) -> None:
        # TODO Ф1: activity.py, окно 2 ч, 60 записей.
        return None

    def _refresh_updates(self, snapshot: dict[str, Any]) -> None:
        # TODO Ф7: updater.check по update_check_hours.
        return None
