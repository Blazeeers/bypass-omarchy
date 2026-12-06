"""История состояния: компактная летопись отчётов агента (Ф6).

``state.json`` хранит только последний снапшот, а «что было за сутки»
приходится читать отдельно. История лежит в ``<state>/history.json`` и не
раздувает ``state.json``: в снапшот попадает только сводка
(``state["history_summary"]``).

Записи — минимум для счёта: время, уровень/вердикт здоровья, состояние VPN,
узел и состояния пунктов по ``id``. ``detail`` не пишется: в нём бывают
адреса серверов и причины отказа, а для сводки они не нужны.

Правила:

* одна запись на отчёт; одинаковые подряд (та же подпись) не плодятся;
* хвост старше :data:`MAX_AGE_HOURS` и сверх :data:`MAX_ROWS` отрезается и
  при записи, и при чтении — раздутый файл прошлой версии сам ужмётся;
* история вспомогательная: битый/отсутствующий файл даёт пустой список, а не
  исключение. Перезапуск агента историю не теряет — она на диске.
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, Iterable

from . import paths
from .store import save_json

__all__ = [
    "MAX_ROWS",
    "MAX_AGE_HOURS",
    "DEFAULT_WINDOW_HOURS",
    "append",
    "rows",
    "summary",
    "signature",
]

#: Окно хранения — двое суток с запасом, чтобы сравнивать «вчера» и «сегодня».
MAX_AGE_HOURS = 48.0
#: Предел записей. Штатный темп (раз в 10 минут) даёт 288 в сутки; потолок
#: нужен на случай ручных перепроверок и старых раздутых файлов.
MAX_ROWS = 500
#: Окно сводки по умолчанию — сутки (история хранится дольше, чем показываем).
DEFAULT_WINDOW_HOURS = 24.0

_LEVEL_RANK = {"ok": 0, "degraded": 1, "down": 2}
_HEAL_KINDS = ("heal", "reconnect")

_LOCK = threading.Lock()


def _as_time(value: Any, default: float) -> float:
    if isinstance(value, bool):
        return float(default)
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _str(value: Any) -> str:
    return str(value or "").strip()


def _window(hours: Any) -> float:
    try:
        value = float(hours)
    except (TypeError, ValueError):
        return DEFAULT_WINDOW_HOURS
    if value <= 0 or value > MAX_AGE_HOURS:
        return DEFAULT_WINDOW_HOURS
    return value


def _read(root: str | os.PathLike[str] | None = None) -> list[dict]:
    """Записи с диска в порядке добавления (старые сверху)."""
    try:
        data = json.loads(paths.history_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [row for row in data if isinstance(row, dict)][-MAX_ROWS:]


def _write(rows: list[dict], root: str | os.PathLike[str] | None = None) -> None:
    save_json(paths.history_path(root), rows)


def _trim(rows: Iterable[dict], now: float) -> list[dict]:
    cutoff = now - MAX_AGE_HOURS * 3600.0
    kept = [row for row in rows if _as_time(row.get("at"), 0.0) >= cutoff]
    return kept[-MAX_ROWS:]


def _row_from_state(state: dict, moment: float) -> dict:
    health = state.get("health") if isinstance(state.get("health"), dict) else {}
    vpn = state.get("vpn") if isinstance(state.get("vpn"), dict) else {}
    items: dict[str, str] = {}
    for item in health.get("items") or []:
        if not isinstance(item, dict):
            continue
        item_id = _str(item.get("id"))
        if item_id:
            items[item_id] = _str(item.get("state")) or "unknown"
    node = f"{vpn.get('node_index', -1)}:{_str(vpn.get('node_name')) or 'auto'}"
    return {
        "at": float(moment),
        "level": _str(health.get("level")) or "unknown",
        "verdict": _str(health.get("verdict")) or "unknown",
        "vpn": _str(vpn.get("state")) or "off",
        "node": node,
        "items": items,
    }


def signature(row: dict) -> str:
    """Подпись записи без времени: одинаковые подписи подряд не дублируются."""
    items = row.get("items") if isinstance(row.get("items"), dict) else {}
    return json.dumps(
        [
            _str(row.get("level")),
            _str(row.get("verdict")),
            _str(row.get("vpn")),
            _str(row.get("node")),
            sorted((str(key), str(value)) for key, value in items.items()),
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )


def append(
    state: dict,
    now: float | None = None,
    root: str | os.PathLike[str] | None = None,
) -> bool:
    """Дописать одну запись из снапшота состояния.

    Возвращает ``True``, если на диск действительно легла новая запись.
    Повтор того же состояния (та же подпись, что у последней строки) не
    пишется — история хранит изменения, а не поток одинаковых тиков.

    После записи в ``state["history_summary"]`` кладётся только сводка:
    сам ``state.json`` функция не сохраняет, это делает вызывающий.
    """
    if not isinstance(state, dict):
        return False
    moment = _as_time(now, time.time()) if now is not None else time.time()
    row = _row_from_state(state, moment)
    with _LOCK:
        existing = _read(root)
        if existing and signature(existing[-1]) == signature(row):
            kept = existing
            changed = False
        else:
            kept = _trim(existing, moment) + [row]
            kept = kept[-MAX_ROWS:]
            _write(kept, root)
            changed = True
    state["history_summary"] = summary(
        rows=kept,
        activity=state.get("activity"),
        now=moment,
        root=root,
    )
    return changed


def rows(
    hours: float = DEFAULT_WINDOW_HOURS,
    now: float | None = None,
    root: str | os.PathLike[str] | None = None,
) -> list[dict]:
    """Записи за окно ``hours``, старые сверху. Битый файл — пустой список."""
    when = time.time() if now is None else _as_time(now, time.time())
    window = _window(hours)
    cutoff = when - window * 3600.0
    with _LOCK:
        data = _read(root)
    return [row for row in data if _as_time(row.get("at"), 0.0) >= cutoff]


def _activity_heals(activity: Any, cutoff: float) -> int:
    count = 0
    for entry in activity or []:
        if not isinstance(entry, dict):
            continue
        ts = _as_time(entry.get("ts", entry.get("at", 0)), 0.0)
        if ts < cutoff:
            continue
        kind = _str(entry.get("kind")).lower()
        text = _str(entry.get("text")).lower()
        if kind in _HEAL_KINDS or "перезапустил" in text or "вылеч" in text:
            count += 1
    return count


def summary(
    rows: Iterable[dict] | None = None,
    activity: Iterable[dict] | None = None,
    hours: float = DEFAULT_WINDOW_HOURS,
    now: float | None = None,
    root: str | os.PathLike[str] | None = None,
) -> dict:
    """Сводка за окно: uptime, сбои, смены сервера, лечения, окно.

    ``rows``/``activity`` можно передать готовыми (тест, API); без них записи
    читаются с диска, а журнал действий считается пустым. ``now`` — явное
    время для детерминированных тестов.

    ``failures`` считает только ухудшения уровня: два ``down`` подряд — один
    сбой, ``down → ok → down`` — два. ``switches`` — смена узла между двумя
    отчётами с работающим VPN (первый ``auto`` после выбора не в счёт, пока
    VPN не поднят).
    """
    when = time.time() if now is None else _as_time(now, time.time())
    window = _window(hours)
    cutoff = when - window * 3600.0
    if rows is None:
        with _LOCK:
            source = _read(root)
    else:
        source = [row for row in rows or [] if isinstance(row, dict)]
    kept = sorted(
        (row for row in source if _as_time(row.get("at"), 0.0) >= cutoff),
        key=lambda row: _as_time(row.get("at"), 0.0),
    )

    rated = 0
    ok_count = 0
    bad_count = 0
    failures = 0
    switches = 0
    previous_rank: int | None = None
    previous_node: str | None = None
    for row in kept:
        level = _str(row.get("level"))
        rank = _LEVEL_RANK.get(level)
        if rank is not None:
            rated += 1
            if level == "ok":
                ok_count += 1
            elif level == "down":
                bad_count += 1
            if previous_rank is not None and rank > previous_rank:
                failures += 1
            previous_rank = rank

        node = _str(row.get("node"))
        if _str(row.get("vpn")) == "on" and node:
            if previous_node is not None and node != previous_node:
                switches += 1
            previous_node = node
        else:
            # VPN выключен — следующая пара «до/после» не должна считаться
            # сменой сервера из-за состояния «off».
            previous_node = None

    return {
        "window_hours": window,
        "window": window,
        "max_rows": MAX_ROWS,
        "checks": len(kept),
        "ok": ok_count,
        "bad": bad_count,
        "uptime": round(100.0 * ok_count / rated) if rated else None,
        "failures": failures,
        "switches": switches,
        "heals": _activity_heals(activity, cutoff),
        "since": _as_time(kept[0].get("at"), 0.0) if kept else 0,
        "last_at": _as_time(kept[-1].get("at"), 0.0) if kept else 0,
    }
