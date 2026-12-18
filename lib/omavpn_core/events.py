"""Подписки на события агента и дроссель ``state``.

События — push-канал от агента к клиентам (``omavpnctl watch``, QML).
Формат один для всех типов::

    {"type": "state", "rev": 42, "signature": "ok", "state": {...}}
    {"type": "traffic", "rx": 1024, "tx": 512}
    {"type": "job", "action": "started", "job_id": "j-1", ...}

Подписчик — либо функция ``callback(event)``, либо очередь
:class:`queue.Queue` (её читает NDJSON-клиент). Можно и то и другое сразу:
удобно для тестов и для сервера.

``state`` дросселируется: событие проходит, только если сменилась подпись
(``rev``/``signature``) и с прошлого пропуска прошло не меньше 250 мс. Иначе
панель получала бы десятки одинаковых снапшотов в секунду.
"""

from __future__ import annotations

import json
import queue
import threading
import time
from typing import Any, Callable

from . import secrets

__all__ = [
    "EVENT_TYPES",
    "STATE_THROTTLE",
    "Subscriber",
    "EventBus",
    "state_event",
]

#: Типы событий из контракта (план 3.4).
EVENT_TYPES = frozenset(
    {"state", "traffic", "health", "audit", "activity", "job", "notice"}
)

#: Минимальный интервал между событиями ``state`` в секундах.
STATE_THROTTLE = 0.25

Callback = Callable[[dict[str, Any]], None]


def state_event(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Собрать событие ``state`` из снапшота (единая подпись для дросселя).

    Подпись включает ``rev``, уровень иконки и ``ok``: смена ``rev`` сама по
    себе достаточна, но при равном ``rev`` (перечитывание с диска) подпись не
    даёт слать дубликат.
    """
    icon = snapshot.get("icon") if isinstance(snapshot.get("icon"), dict) else {}
    signature = "{rev}:{level}:{ok}".format(
        rev=snapshot.get("rev", 0),
        level=icon.get("level", "unknown"),
        ok="1" if snapshot.get("ok") else "0",
    )
    return {
        "type": "state",
        "rev": snapshot.get("rev", 0),
        "signature": signature,
        "state": snapshot,
    }


class Subscriber:
    """Одна подписка: колбэк и/или очередь, опционально фильтр по типам."""

    __slots__ = ("callback", "queue", "types")

    def __init__(
        self,
        callback: Callback | None = None,
        events_queue: queue.Queue | None = None,
        types: frozenset[str] | None = None,
    ) -> None:
        self.callback = callback
        self.queue = events_queue
        self.types = types

    def wants(self, event: dict[str, Any]) -> bool:
        return self.types is None or event.get("type") in self.types


class EventBus:
    """Потокобезопасный вещатель событий.

    ``clock`` можно подменить в тестах, чтобы проверять дроссель без ``sleep``.
    """

    def __init__(
        self,
        *,
        state_throttle: float = STATE_THROTTLE,
        clock: Callable[[], float] | None = None,
        queue_maxsize: int = 256,
    ) -> None:
        self._lock = threading.RLock()
        self._subscribers: list[Subscriber] = []
        self._state_throttle = max(0.0, float(state_throttle))
        self._clock = clock or time.monotonic
        self._queue_maxsize = max(1, int(queue_maxsize))
        self._last_state_signature: Any = object()
        self._last_state_emit = float("-inf")
        # Отложенный хвостовой state: при бурсте изменений нельзя терять
        # последний снапшот. Держим один pending и выдаём его после окна
        # дросселя (таймером на реальных часах или при следующем emit).
        self._state_pending: dict[str, Any] | None = None
        self._state_pending_due = 0.0
        self._state_timer: threading.Timer | None = None
        self._state_timer_gen = 0
        self._state_auto_flush = clock is None
        self._dropped = 0
        self._closed = False

    # --- подписки ---------------------------------------------------------
    def subscribe(
        self,
        callback: Callback | None = None,
        *,
        events_queue: queue.Queue | None = None,
        types: frozenset[str] | set[str] | None = None,
    ) -> Subscriber:
        """Добавить подписчика. По умолчанию создаётся очередь на 256 событий.

        Перезполненная очередь не блокирует агента: событие отбрасывается,
        счётчик ``dropped`` растёт. Медленный клиент не должен вешать демон.
        """
        if callback is None and events_queue is None:
            events_queue = queue.Queue(maxsize=self._queue_maxsize)
        elif events_queue is not None and not hasattr(events_queue, "put_nowait"):
            raise TypeError("events_queue должен быть queue.Queue")
        allowed = frozenset(types) if types is not None else None
        subscriber = Subscriber(callback, events_queue, allowed)
        with self._lock:
            self._subscribers.append(subscriber)
        return subscriber

    def unsubscribe(self, subscriber: Subscriber) -> bool:
        """Убрать подписчика. ``False`` — его уже не было."""
        with self._lock:
            for index, current in enumerate(self._subscribers):
                if current is subscriber:
                    del self._subscribers[index]
                    return True
        return False

    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)

    @property
    def dropped(self) -> int:
        with self._lock:
            return self._dropped

    # --- доставка ---------------------------------------------------------
    def emit(self, event: dict[str, Any]) -> int:
        """Разослать событие. Возвращает число подписчиков, получивших его.

        Неизвестный тип — ошибка программиста, а не клиента: бросаем
        ``ValueError``, чтобы опечатка не терялась молча.
        """
        if not isinstance(event, dict):
            raise TypeError("событие должно быть объектом")
        event_type = event.get("type")
        if event_type not in EVENT_TYPES:
            raise ValueError(f"неизвестный тип события: {event_type!r}")
        # На границе шины секретов быть не должно: payload может содержать
        # last_error, имя узла или ссылку. Маскируем до дросселя и доставки.
        event = secrets.redact_obj(event)

        deliver: list[dict[str, Any]] = []
        with self._lock:
            if self._closed:
                return 0
            now = self._clock()
            # Сначала отдаём созревший хвостовой state: он не должен зависеть
            # от того, что после него пришло новое событие.
            due = self._take_due_state_locked(now)
            if due is not None:
                deliver.append(due["event"])
            if event_type == "state":
                self._gate_state_locked(event, now, deliver)
            else:
                deliver.append(event)
            subscribers = list(self._subscribers)

        delivered = 0
        for item in deliver:
            delivered += self._deliver(item, subscribers)
        return delivered

    def _deliver(self, event: dict[str, Any], subscribers: list[Subscriber]) -> int:
        dropped = 0
        delivered = 0
        for subscriber in subscribers:
            if not subscriber.wants(event):
                continue
            delivered += 1
            if subscriber.callback is not None:
                try:
                    subscriber.callback(event)
                except Exception:
                    # Ошибка одного клиента не должна рвать рассылку.
                    pass
            if subscriber.queue is not None:
                try:
                    subscriber.queue.put_nowait(event)
                except queue.Full:
                    dropped += 1
        if dropped:
            with self._lock:
                self._dropped += dropped
        return delivered

    def close(self) -> None:
        """Закрыть шину: новые события отбрасываются, подписки снимаются."""
        with self._lock:
            self._closed = True
            self._cancel_state_timer_locked()
            self._state_pending = None
            self._state_pending_due = 0.0
            self._subscribers.clear()

    @staticmethod
    def _state_signature(event: dict[str, Any]) -> Any:
        signature = (event.get("rev"), event.get("signature"))
        if signature == (None, None):
            # Событие без rev: сравниваем по содержимому, чтобы не спамить.
            body = {key: value for key, value in event.items() if key != "type"}
            try:
                signature = json.dumps(
                    body, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                )
            except (TypeError, ValueError):
                signature = repr(sorted(body.items()))
        return signature

    def _take_due_state_locked(self, now: float) -> dict[str, Any] | None:
        """Забрать отложенный state, если окно дросселя уже прошло."""
        pending = self._state_pending
        if pending is None or now < self._state_pending_due:
            return None
        self._state_pending = None
        self._state_pending_due = 0.0
        self._cancel_state_timer_locked()
        self._last_state_signature = pending["signature"]
        self._last_state_emit = now
        return pending

    def _gate_state_locked(
        self,
        event: dict[str, Any],
        now: float,
        deliver: list[dict[str, Any]],
    ) -> None:
        """Пропустить state сейчас или отложить самый свежий до конца окна."""
        signature = self._state_signature(event)
        if self._state_pending is not None:
            # Заменяем отложенный промежуточный снапшот более новым; окно
            # дросселя считается от последней фактической доставки.
            if signature != self._state_pending["signature"]:
                self._state_pending = {"event": event, "signature": signature}
                self._schedule_state_timer_locked(self._state_pending_due - now)
            return
        if signature == self._last_state_signature:
            return
        if now - self._last_state_emit < self._state_throttle:
            due = self._last_state_emit + self._state_throttle
            self._state_pending = {"event": event, "signature": signature}
            self._state_pending_due = due
            self._schedule_state_timer_locked(due - now)
            return
        self._last_state_signature = signature
        self._last_state_emit = now
        deliver.append(event)

    def _cancel_state_timer_locked(self) -> None:
        self._state_timer_gen += 1
        timer = self._state_timer
        self._state_timer = None
        if timer is not None:
            try:
                timer.cancel()
            except Exception:
                pass

    def _schedule_state_timer_locked(self, delay: float) -> None:
        if not self._state_auto_flush:
            return
        self._cancel_state_timer_locked()
        generation = self._state_timer_gen
        wait = max(0.001, float(delay))

        def fire() -> None:
            with self._lock:
                if self._closed or generation != self._state_timer_gen:
                    return
                pending = self._state_pending
                self._state_pending = None
                self._state_pending_due = 0.0
                self._state_timer = None
                self._state_timer_gen += 1
                if pending is None:
                    return
                now = self._clock()
                self._last_state_signature = pending["signature"]
                self._last_state_emit = now
                subscribers = list(self._subscribers)
            self._deliver(pending["event"], subscribers)

        timer = threading.Timer(wait, fire)
        timer.daemon = True
        self._state_timer = timer
        timer.start()
