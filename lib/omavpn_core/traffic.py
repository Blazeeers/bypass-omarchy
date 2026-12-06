"""Сэмплер трафика: счётчики интерфейса, EWMA и ring buffer на 120 точек.

Данные для графа (план 2.2, п.10): ``state.traffic`` и событие ``traffic``
раз в секунду. Источник — счётчики интерфейса TUN:

* ``/proc/net/dev`` (по умолчанию, без внешних процессов);
* либо готовые ``(rx, tx)`` из ``omavpn status --json`` (``iface_stats``),
  если вызывающий уже их прочитал.

Счётчики монотонны, поэтому скорость = прирост / прошедшее время. Резкое
уменьшение счётчика (интерфейс пересоздали) не даёт отрицательной скорости:
база сбрасывается, точка остаётся нулевой.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

__all__ = [
    "CAPACITY",
    "ALPHA",
    "read_netdev_counters",
    "TrafficSampler",
]

#: Сколько точек хранит ring buffer (2 минуты при 1 Гц).
CAPACITY = 120
#: Коэффициент EWMA: 0.4 сглаживает одноминутные всплески, но реагирует быстро.
ALPHA = 0.4


def read_netdev_counters(
    iface: str,
    proc_path: str = "/proc/net/dev",
) -> tuple[int, int] | None:
    """Суммарные rx/tx байты интерфейса из ``/proc/net/dev``.

    ``None`` — файла нет или интерфейса в нём нет (TUN выключен). Это не
    ошибка: сэмплер честно запишет нулевую скорость.
    """
    try:
        with open(proc_path, "r", encoding="utf-8") as handle:
            lines = handle.readlines()
    except OSError:
        return None
    for line in lines:
        name, sep, rest = line.partition(":")
        if not sep or name.strip() != iface:
            continue
        fields = rest.split()
        if len(fields) < 9:
            return None
        try:
            return int(fields[0]), int(fields[8])
        except ValueError:
            return None
    return None


class TrafficSampler:
    """Потокобезопасный сэмплер. Один экземпляр на агент."""

    def __init__(
        self,
        iface: str = "omavpn0",
        *,
        capacity: int = CAPACITY,
        alpha: float = ALPHA,
        clock: Callable[[], float] = time.time,
        reader: Callable[[str], tuple[int, int] | None] | None = None,
    ) -> None:
        self.iface = iface or "omavpn0"
        self.capacity = max(2, int(capacity))
        self.alpha = min(1.0, max(0.0, float(alpha)))
        self._clock = clock
        self._reader = reader or read_netdev_counters
        self._lock = threading.Lock()
        self._last_at: float | None = None
        self._last_rx = 0
        self._last_tx = 0
        self._ewma_rx = 0.0
        self._ewma_tx = 0.0
        self._series: list[list[int]] = []

    # --- публичный API ----------------------------------------------------
    def sample(
        self,
        counters: tuple[int, int] | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        """Одна точка: ``{rx, tx, rx_total, tx_total, series, iface, updated}``.

        ``counters`` — готовые ``(rx, tx)``; без них читается ``/proc/net/dev``.
        ``now`` подменяется в тестах, чтобы не зависеть от реального времени.
        """
        moment = self._clock() if now is None else float(now)
        if counters is None:
            counters = self._reader(self.iface)
        if counters is None:
            counters = (0, 0)
        rx_total = max(0, int(counters[0]))
        tx_total = max(0, int(counters[1]))

        with self._lock:
            rx_rate, tx_rate = self._rates(rx_total, tx_total, moment)
            self._ewma_rx = self._ewma(self._ewma_rx, rx_rate)
            self._ewma_tx = self._ewma(self._ewma_tx, tx_rate)
            self._last_at = moment
            self._last_rx = rx_total
            self._last_tx = tx_total
            point = [int(moment), int(round(self._ewma_rx)), int(round(self._ewma_tx))]
            self._series.append(point)
            if len(self._series) > self.capacity:
                del self._series[: len(self._series) - self.capacity]
            return {
                "rx": point[1],
                "tx": point[2],
                "rx_total": rx_total,
                "tx_total": tx_total,
                # Копия: вызывающий не должен менять внутренний буфер.
                "series": [list(item) for item in self._series],
                "iface": self.iface,
                "updated": int(moment),
            }

    def snapshot(self) -> dict[str, Any]:
        """Последнее состояние без нового замера (для записи state)."""
        with self._lock:
            return {
                "rx": int(round(self._ewma_rx)),
                "tx": int(round(self._ewma_tx)),
                "rx_total": self._last_rx,
                "tx_total": self._last_tx,
                "series": [list(item) for item in self._series],
                "iface": self.iface,
                "updated": int(self._last_at or 0),
            }

    def reset(self) -> None:
        """Сбросить базу (смена интерфейса/сети). История сохраняется."""
        with self._lock:
            self._last_at = None
            self._last_rx = 0
            self._last_tx = 0
            self._ewma_rx = 0.0
            self._ewma_tx = 0.0

    # --- внутреннее -------------------------------------------------------
    def _rates(self, rx_total: int, tx_total: int, moment: float) -> tuple[float, float]:
        if self._last_at is None:
            return 0.0, 0.0
        dt = moment - self._last_at
        if dt <= 0:
            return 0.0, 0.0
        delta_rx = rx_total - self._last_rx
        delta_tx = tx_total - self._last_tx
        # Счётчик уменьшился: интерфейс пересоздали. Не показываем «минус
        # гигабайт в секунду» — просто новая база с этого момента.
        if delta_rx < 0:
            delta_rx = 0
        if delta_tx < 0:
            delta_tx = 0
        return delta_rx / dt, delta_tx / dt

    def _ewma(self, previous: float, instant: float) -> float:
        return self.alpha * instant + (1.0 - self.alpha) * previous
