"""Мастер первого запуска: восемь шагов и их разрешённые переходы (Ф5).

Здесь только состояние и переходы: шаги ``transfer → components → vpn →
telegram → profiles → strategy → verify → autostart → done``. Сами шаги
(перенос настроек, установка компонентов, подбор сервера, проверки,
автозапуск) выполняет вызывающий — ``api``/``jobs`` — и сообщает результат
через :func:`next`. Такое разделение позволяет тестировать мастер без сети,
подпроцессов и прав администратора.

Состояние живёт в ``state.json`` под ключом ``wizard``:

    {"needed": true, "step": "transfer", "done": [], "skipped": [],
     "done_at": 0}

``done`` — шаги, которые прошли; ``skipped`` — те, что пользователь пропустил.
Шаг ``strategy`` пропустить нельзя: без выбранной стратегии обход не работает,
и мастер обязан довести пользователя до неё. ``needed`` снимается только
явным :func:`finish` или прохождением последнего шага.
"""

from __future__ import annotations

import copy
import time
from typing import Any

__all__ = [
    "STEPS",
    "SKIPPABLE",
    "WizardError",
    "blank",
    "status",
    "next",
    "back",
    "skip",
    "finish",
    "reset",
    "needs_run",
]

#: Порядок шагов мастера (план п.30).
STEPS: tuple[str, ...] = (
    "transfer",
    "components",
    "vpn",
    "telegram",
    "profiles",
    "strategy",
    "verify",
    "autostart",
)

#: Что можно пропустить. Подбор стратегии — нельзя, остальное можно.
SKIPPABLE: tuple[str, ...] = tuple(step for step in STEPS if step != "strategy")

_DONE = "done"


class WizardError(ValueError):
    """Недопустимый переход мастера; состояние не изменено."""


def blank() -> dict[str, Any]:
    """Чистое состояние мастера: первый шаг, ничего не пройдено."""
    return {
        "needed": True,
        "step": STEPS[0],
        "done": [],
        "skipped": [],
        "done_at": 0,
    }


def _number(value: Any) -> float:
    if isinstance(value, bool):
        return 0.0
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return 0.0


def _normalise(raw: Any) -> dict[str, Any]:
    """Привести сохранённое состояние к полному набору ключей.

    Умолчания ``state.initial_state`` старше этого модуля: в них нет
    ``done``/``skipped``. Недостающее добавляем, мусор отбрасываем, но шаг и
    отметку о завершении не сбрасываем — иначе обновление пакета снова звало
    бы мастер у всех.
    """
    base = blank()
    if not isinstance(raw, dict):
        return base

    step = str(raw.get("step") or "")
    if step == _DONE or step in STEPS:
        base["step"] = step
    needed = raw.get("needed")
    if isinstance(needed, bool):
        base["needed"] = needed

    done = raw.get("done")
    if isinstance(done, (list, tuple)):
        base["done"] = list(dict.fromkeys(str(item) for item in done if str(item) in STEPS))
    skipped = raw.get("skipped")
    if isinstance(skipped, (list, tuple)):
        base["skipped"] = list(
            dict.fromkeys(str(item) for item in skipped if str(item) in SKIPPABLE)
        )
    base["done_at"] = _number(raw.get("done_at"))
    return base


def _wizard(state: Any) -> dict[str, Any]:
    """Нормализованный ``state["wizard"]``; создаётся при отсутствии."""
    if not isinstance(state, dict):
        raise WizardError("состояние должно быть объектом")
    data = _normalise(state.get("wizard"))
    state["wizard"] = data
    return data


def _report(data: dict[str, Any]) -> dict[str, Any]:
    """Срез мастера для ответа API: шаг, прогресс и что можно нажимать."""
    current = data["step"]
    index = STEPS.index(current) if current in STEPS else len(STEPS)
    return {
        "ok": True,
        "wizard": copy.deepcopy(data),
        "step": current,
        "index": index,
        "total": len(STEPS),
        "steps": list(STEPS),
        "done": list(data["done"]),
        "skipped": list(data["skipped"]),
        "done_at": data["done_at"],
        "needed": bool(data["needed"]),
        "finished": current == _DONE,
        "can_back": current in STEPS and index > 0,
        "can_next": current in STEPS and index < len(STEPS) - 1,
    }


def status(state: Any) -> dict[str, Any]:
    """Текущий шаг, прогресс и доступные кнопки. Только чтение по смыслу."""
    return _report(_wizard(state))


def _advance(data: dict[str, Any]) -> None:
    """Шаг пройден: отметить и перейти к следующему (последний — ``done``)."""
    current = data["step"]
    if current not in STEPS:
        return
    if current not in data["done"]:
        data["done"].append(current)
    index = STEPS.index(current)
    if index + 1 < len(STEPS):
        data["step"] = STEPS[index + 1]
    else:
        data["step"] = _DONE
        data["needed"] = False
        data["done_at"] = time.time()


def next(state: Any, step: str | None = None) -> dict[str, Any]:
    """Перейти к следующему шагу, отметив текущий пройденным.

    ``step``, если передан, должен совпадать с текущим: так панель не
    «перескочит» шаг из-за устаревшего снапшота. На ``done`` повторный вызов
    ничего не меняет.
    """
    data = _wizard(state)
    current = data["step"]
    if step is not None and str(step) != current:
        raise WizardError(f"сейчас шаг «{current}», а не «{step}»")
    if current == _DONE:
        return _report(data)
    if current not in STEPS:
        data["step"] = STEPS[0]
        return _report(data)
    _advance(data)
    return _report(data)


def back(state: Any, step: str | None = None) -> dict[str, Any]:
    """Вернуться на предыдущий шаг; с первого и с ``done`` — отказ.

    Завершённый мастер назад не открывается: для повторного прохождения есть
    :func:`reset` — иначе «Назад» на экране «Готово» выглядела бы как
    случайный сброс.
    """
    data = _wizard(state)
    current = data["step"]
    if step is not None and str(step) != current:
        raise WizardError(f"сейчас шаг «{current}», а не «{step}»")
    if current == _DONE:
        raise WizardError("мастер уже завершён")
    if current not in STEPS:
        raise WizardError(f"неизвестный шаг мастера: {current!r}")
    index = STEPS.index(current)
    if index == 0:
        raise WizardError("это первый шаг мастера")
    data["step"] = STEPS[index - 1]
    return _report(data)


def skip(state: Any, step: str | None = None) -> dict[str, Any]:
    """Пропустить текущий шаг. Подбор стратегии пропускать нельзя.

    Пропуск фиксируется в ``skipped`` и сразу двигает мастер дальше: шаг,
    который пользователь не хочет проходить сейчас, не должен держать его на
    месте. В ``done`` пропущенный шаг не попадает.
    """
    data = _wizard(state)
    current = data["step"]
    name = current if step is None else str(step)
    if name != current:
        raise WizardError(f"сейчас шаг «{current}», а не «{name}»")
    if name not in STEPS:
        raise WizardError(f"неизвестный шаг мастера: {name!r}")
    if name not in SKIPPABLE:
        raise WizardError(f"шаг «{name}» пропустить нельзя")
    if name not in data["skipped"]:
        data["skipped"].append(name)
    _advance(data)
    if name in data["done"]:
        data["done"].remove(name)
    return _report(data)


def finish(state: Any) -> dict[str, Any]:
    """Закрыть мастер с любого шага и снять признак «нужен мастер»."""
    data = _wizard(state)
    data["step"] = _DONE
    data["needed"] = False
    data["done_at"] = time.time()
    return _report(data)


def reset() -> dict[str, Any]:
    """Чистое состояние мастера для повторного прохождения."""
    return blank()


def needs_run(settings: Any, state: Any) -> bool:
    """Нужно ли запускать мастер на этом профиле.

    Да, если мастер ещё не пройден или состояния нет вовсе. Пройденный мастер
    на непустых настройках повторно не зовётся: пользователь уже настроил
    обход, и навязчивый экран поверх панели только мешает. Пустые настройки
    (чистый профиль, файла нет) — снова да.
    """
    raw = state.get("wizard") if isinstance(state, dict) else None
    if not isinstance(raw, dict):
        return True
    data = _normalise(raw)
    if data["step"] != _DONE or data["needed"]:
        return True
    if settings is None:
        return True
    if isinstance(settings, dict) and not settings:
        return True
    return False
