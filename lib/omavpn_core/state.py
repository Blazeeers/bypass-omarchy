"""Рантайм-состояние omavpn (``state.json``, схема 2).

``state.json`` — единственный рантайм-источник. Его пишет только агент, атомарно
и с ростом ``rev``. Этот модуль отвечает за форму снапшота, безопасную загрузку,
запись без лишнего роста ``rev`` и перенос пользовательского намерения из
настроек.
"""

from __future__ import annotations

import copy
import json
import os
import time
from typing import Any

from . import paths
from .config import normalize_settings
from .store import bump_rev, load_json, save_json

__all__ = [
    "STATE_SCHEMA",
    "initial_state",
    "load_state",
    "save_state",
    "merge_intent",
]

STATE_SCHEMA = 2


def initial_state() -> dict[str, Any]:
    """Пустой снапшот схемы 2 со всеми секциями контракта (план 3.2).

    Значения — «данных ещё нет»: агент заполнит их первым циклом. ``ok=False``
    и ``icon.level="unknown"`` честнее, чем зелёная иконка на пустом месте.
    """
    now = time.time()
    return {
        "schema": STATE_SCHEMA,
        "rev": 0,
        "updated": now,
        "ok": False,
        "degraded": [],
        "intent": {
            "desired": "on",
            "autoconnect": False,
            "autoheal": True,
            "quiet": True,
            "theme": "auto",
            "youtube_via_vpn": True,
            "discord_via": "zapret",
        },
        "icon": {"level": "unknown", "busy": False, "quiet": True, "since": now},
        "vpn": {
            "installed": False,
            "state": "off",
            "mode": "tun",
            "stack": "gvisor",
            "strict_route": False,
            "pids": {},
            "started_at": 0,
            "uptime": 0,
            "profile_index": 0,
            "profile_name": "",
            "node_index": -1,
            "node_name": "auto",
            "socks_port": 10808,
            "http_port": 10809,
            "tun_iface": "omavpn0",
            "caps_ok": False,
            "last_error": "",
            "settings_error": "",
        },
        "zapret": {
            "installed": False,
            "active": False,
            "autotune": "idle",
            "strategy": "",
            "net_key": "",
        },
        "tgwsproxy": {
            "installed": False,
            "running": False,
            "port": 1080,
            "listening": False,
            "churn": {"fd": 0, "close_wait": 0},
        },
        "health": {
            "checked": 0,
            "stale": True,
            "level": "unknown",
            "verdict": "unknown",
            "items": [],
        },
        "route_audit": {"at": 0, "count": 0, "fixed": 0, "probes": []},
        "routes": {"overrides": [], "direct_count": 0},
        "refilter": {"enabled": True, "loaded": False, "updated": 0},
        "traffic": {
            "rx": 0,
            "tx": 0,
            "rx_total": 0,
            "tx_total": 0,
            "series": [],
        },
        "profiles": [],
        "activity": [],
        "history_summary": {
            "window_hours": 48,
            "max_rows": 500,
            "since": 0,
            "checks": 0,
            "ok": 0,
            "bad": 0,
            "uptime": 0,
            "connections": 0,
            "heals": 0,
        },
        "diagnose": {
            "level": "unknown",
            "code": "",
            "title": "",
            "action": None,
            "facts": [],
        },
        "wizard": {"needed": True, "step": "transfer", "done_at": 0},
        "updates": {"checked": 0, "components": {}, "outdated": []},
        "jobs": [],
        "net": {"key": "", "iface": "", "ssid": "", "strategy": "", "updated": 0},
    }


def _fill_missing(base: dict, extra: dict) -> dict:
    """Дополнить ``base`` недостающими ключами из ``extra`` (base приоритетнее).

    Нужно для снапшота, записанного прошлой версией пакета: новые секции
    появятся, а живые данные агента не затираются.
    """
    for key, value in extra.items():
        if key not in base:
            base[key] = copy.deepcopy(value)
        elif isinstance(base[key], dict) and isinstance(value, dict):
            _fill_missing(base[key], value)
    return base


def _comparable(state: dict) -> str:
    """Нормализованное содержимое без ``rev``/``updated`` — для проверки изменений."""
    body = {key: value for key, value in state.items() if key not in ("rev", "updated")}
    return json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _coerce_rev(state: dict) -> int:
    try:
        rev = int(state.get("rev", 0))
    except (TypeError, ValueError):
        rev = 0
    return max(rev, 0)


def load_state(
    root: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Прочитать ``state.json``; при отсутствии/старой схеме — пустой снапшот.

    Битый файл откладывается в ``*.bak-<ts>`` (это делает :func:`load_json`), а
    вызывающий получает чистый снапшот — падать из-за состояния нельзя.
    """
    loaded = load_json(paths.state_path(root), default=None)
    if not isinstance(loaded.data, dict) or loaded.data.get("schema") != STATE_SCHEMA:
        return initial_state()
    state = _fill_missing(loaded.data, initial_state())
    state["schema"] = STATE_SCHEMA
    state["rev"] = _coerce_rev(state)
    if not isinstance(state.get("updated"), (int, float)):
        state["updated"] = 0
    return state


def save_state(
    state: dict[str, Any],
    root: str | os.PathLike[str] | None = None,
) -> bool:
    """Атомарно записать снапшот. Возвращает ``True``, если содержимое изменилось.

    ``rev`` растёт только при реальном изменении: повторная запись того же
    снапшота (например, повторная миграция) не двигает ``rev`` и не трогает
    файл. Сравнение игнорирует ``rev`` и ``updated``.
    """
    if not isinstance(state, dict):
        raise TypeError("state должен быть объектом")
    if state.get("schema") != STATE_SCHEMA:
        state["schema"] = STATE_SCHEMA

    current_loaded = load_json(paths.state_path(root), default=None)
    current = current_loaded.data if isinstance(current_loaded.data, dict) else None
    if current is not None and current.get("schema") == STATE_SCHEMA:
        if _comparable(current) == _comparable(state):
            # Ничего не поменялось: сохраняем диск как источник rev/updated.
            state["rev"] = _coerce_rev(current)
            state["updated"] = current.get("updated", state.get("updated", 0))
            return False

    base_rev = 0
    if current is not None and current.get("schema") == STATE_SCHEMA:
        base_rev = _coerce_rev(current)
    state["rev"] = max(base_rev, _coerce_rev(state))
    bump_rev(state)
    state["updated"] = time.time()
    save_json(paths.state_path(root), state)
    return True


def merge_intent(state: dict[str, Any], settings: dict[str, Any]) -> dict[str, Any]:
    """Заполнить ``state["intent"]`` из настроек (декларация → намерение)."""
    source = normalize_settings(settings)
    intent = state.setdefault("intent", {})
    intent.update(
        {
            "desired": source["desired_mode"],
            "autoconnect": source["autoconnect"],
            "autoheal": source["autoheal"],
            "quiet": source["quiet"],
            "theme": source["theme"],
            "youtube_via_vpn": source["youtube_via_vpn"],
            "discord_via": source["discord_via"],
        }
    )
    return intent
