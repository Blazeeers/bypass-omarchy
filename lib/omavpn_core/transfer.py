"""Перенос настроек между профилями: экспорт и импорт JSON (Ф5).

Файл переноса содержит только ключи ``config.DEFAULT_SETTINGS``. По умолчанию
секретов в нём нет: адрес подписки — это ключ доступа, и он попадает в файл
лишь с явным ``include_secrets=True``. Строки, похожие на ссылки серверов,
маскируются через :mod:`secrets` даже без этой галочки.

Импорт ничего не ломает при плохом входе:

* до разбора отсекается слишком большой вход (``MAX_BYTES``) и слишком много
  ссылок (``MAX_LINKS``);
* каждый ключ проверяется отдельно тем же ``config.validate_settings``, что и
  обычная запись; мусор уходит в ``skipped`` с причиной;
* перед записью делается копия ``settings.json.bak-<ts>``;
* пустой или битый файл не стирает текущие настройки: нет применённых
  ключей — нет записи.

Сетевых запросов модуль не делает: только работа с локальными файлами через
:mod:`paths` и :mod:`store`, поэтому песочница ``OMAVPN_ROOT`` соблюдается.
"""

from __future__ import annotations

import copy
import json
import os
import re
import time
from typing import Any

from . import config, paths, secrets
from .store import backup_file

__all__ = [
    "FORMAT_VERSION",
    "MAX_BYTES",
    "MAX_LINKS",
    "SECRET_KEYS",
    "export",
    "import_settings",
]

#: Версия формата файла переноса. Импорт понимает только её.
FORMAT_VERSION = 1
APP_NAME = "omavpn"

#: Лимиты из Windows 2.0.2/2.0.3 (G7): больше — отказ, конфиг не трогаем.
MAX_BYTES = 512 * 1024
MAX_LINKS = 500

#: Ключи настроек, в которых лежат доступы к серверам. Без галочки в файл не
#: попадают никогда, при импорте без пометки ``secrets_included`` — тоже.
SECRET_KEYS = ("subscription_url", "subscription")

#: Ссылки серверов: нужны только для подсчёта лимита, а не для разбора.
_LINK_RE = re.compile(
    r"(?:vless|vmess|trojan|ss|ssr|hysteria2|hy2|tuic)://[^\s\"'<>`,;]+",
    re.IGNORECASE,
)

#: Служебные ключи файла, которые не переносятся как настройки.
_META_KEYS = ("schema",)


def export(settings: dict[str, Any], include_secrets: bool = False) -> dict[str, Any]:
    """Собрать переносимый словарь настроек.

    Возвращает ``{version, app, exported_at, secrets_included, settings}``.
    Без ``include_secrets`` убираются ключи из :data:`SECRET_KEYS`, а остальные
    значения проходят :func:`secrets.redact_obj` — ссылки и UUID в файл не
    утекают. С галочкой значения сохраняются как есть: файл равен копии
    доступов, и пользователь должен понимать, что делает.
    """
    source = settings if isinstance(settings, dict) else {}
    exported: dict[str, Any] = {}
    for key, value in source.items():
        if key in _META_KEYS:
            continue
        if not include_secrets and key in SECRET_KEYS:
            continue
        exported[key] = copy.deepcopy(value)
    if not include_secrets:
        exported = secrets.redact_obj(exported)
    return {
        "version": FORMAT_VERSION,
        "app": APP_NAME,
        "exported_at": int(time.time()),
        "secrets_included": bool(include_secrets),
        "settings": exported,
    }


def _fail(error: str, **extra: Any) -> dict[str, Any]:
    """Отчёт об отказе: ничего не записано, настройки целы."""
    report = {
        "ok": False,
        "error": error,
        "applied": [],
        "skipped": [],
        "skipped_reasons": {},
        "dropped": [],
        "backup": "",
        "secrets_included": False,
    }
    report.update(extra)
    return report


def _decode(payload: Any) -> tuple[dict[str, Any] | None, int, str]:
    """Разобрать вход и посчитать его размер: ``(data, bytes, error)``.

    Размер считается по UTF-8 до разбора, поэтому огромная строка не
    превращается в дерево объектов. Для готового словаря размер — его
    сериализация; это дороже, но лимит нужен и для вызова из API.
    """
    if isinstance(payload, (bytes, bytearray)):
        raw = bytes(payload)
        if len(raw) > MAX_BYTES:
            return None, len(raw), "payload_too_large"
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError, RecursionError):
            # Глубоко вложенный JSON валит парсер по лимиту рекурсии; это
            # такой же негодный вход, как синтаксическая ошибка.
            return None, len(raw), "invalid_json"
        return (data if isinstance(data, dict) else None), len(raw), (
            "" if isinstance(data, dict) else "invalid_payload"
        )
    if isinstance(payload, str):
        raw = payload.encode("utf-8")
        if len(raw) > MAX_BYTES:
            return None, len(raw), "payload_too_large"
        try:
            data = json.loads(payload)
        except (ValueError, RecursionError):
            return None, len(raw), "invalid_json"
        return (data if isinstance(data, dict) else None), len(raw), (
            "" if isinstance(data, dict) else "invalid_payload"
        )
    if isinstance(payload, dict):
        try:
            size = len(
                json.dumps(payload, ensure_ascii=False).encode("utf-8")
            )
        except (TypeError, ValueError, RecursionError):
            return None, 0, "invalid_payload"
        if size > MAX_BYTES:
            return None, size, "payload_too_large"
        return copy.deepcopy(payload), size, ""
    return None, 0, "invalid_payload"


def _count_links(value: Any) -> int:
    """Сколько ссылок серверов внутри значения (рекурсивно по dict/list)."""
    if isinstance(value, str):
        return len(_LINK_RE.findall(value))
    if isinstance(value, dict):
        return sum(_count_links(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return sum(_count_links(item) for item in value)
    return 0


def _coerce(key: str, value: Any, default: Any) -> tuple[bool, Any, str, int]:
    """Привести значение из файла к типу умолчания.

    Возвращает ``(подходит, значение, причина, отброшено)``. ``отброшено`` —
    сколько элементов списка выкинуто как не-словари.
    """
    if isinstance(default, bool):
        if isinstance(value, bool):
            return True, value, "", 0
        if isinstance(value, int) and value in (0, 1):
            return True, bool(value), "", 0
        if isinstance(value, str):
            text = value.strip().lower()
            if text in ("true", "false"):
                return True, text == "true", "", 0
        return False, None, "ожидалось true/false", 0
    if isinstance(default, int):
        if isinstance(value, bool):
            return False, None, "ожидалось целое число", 0
        if isinstance(value, int):
            return True, value, "", 0
        if isinstance(value, str):
            try:
                return True, int(value.strip()), "", 0
            except ValueError:
                return False, None, "ожидалось целое число", 0
        return False, None, "ожидалось целое число", 0
    if isinstance(default, str):
        if not isinstance(value, str):
            return False, None, "ожидалось строковое значение", 0
        return True, value.strip(), "", 0
    if isinstance(default, list):
        if not isinstance(value, list):
            return False, None, "ожидался список", 0
        kept = [item for item in value if isinstance(item, dict)]
        return True, kept, "", len(value) - len(kept)
    if default is None:
        # ``mtu`` и ``scenario_snapshot``: None — «не задано», иначе тип
        # проверит ``validate_settings``.
        return True, value, "", 0
    return False, None, "неизвестный тип значения", 0


def import_settings(
    settings: dict[str, Any],
    payload: Any,
    *,
    root: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Применить файл переноса к текущим настройкам.

    ``settings`` — текущие настройки (как после ``config.load_settings``);
    функция не меняет этот словарь, а пишет результат через
    ``config.save_settings`` под ``root``. ``payload`` — словарь, JSON-строка
    или байты: строки проверяются по размеру до разбора.

    Отчёт: ``ok``, ``applied``, ``skipped`` (+ ``skipped_reasons``),
    ``dropped``, ``backup``, ``secrets_included``, ``links``. Неизвестные
    ключи и значения неверного типа не трогают конфиг.
    """
    data, size, error = _decode(payload)
    if data is None:
        return _fail(error or "invalid_payload", size=size)

    if data.get("app") not in (None, APP_NAME):
        return _fail("foreign_format")
    version = data.get("version")
    if (
        isinstance(version, bool)
        or not isinstance(version, int)
        or not 1 <= version <= FORMAT_VERSION
    ):
        return _fail("unsupported_version")

    section = data.get("settings")
    if not isinstance(section, dict):
        return _fail("missing_settings")

    links = _count_links(section)
    if links > MAX_LINKS:
        return _fail("too_many_links", links=links, max_links=MAX_LINKS)

    current = config.normalize_settings(settings)
    applied: list[str] = []
    skipped: list[str] = []
    reasons: dict[str, str] = {}
    dropped: list[str] = []
    now_secret = bool(data.get("secrets_included"))

    for key, value in section.items():
        name = str(key)
        if name in _META_KEYS:
            skipped.append(name)
            reasons[name] = "служебный ключ"
            continue
        if name in SECRET_KEYS and not now_secret:
            skipped.append(name)
            reasons[name] = "секрет не включён в файл"
            continue
        if name not in config.DEFAULT_SETTINGS:
            skipped.append(name)
            reasons[name] = "неизвестный ключ"
            continue

        ok, coerced, reason, removed = _coerce(
            name, value, config.DEFAULT_SETTINGS[name]
        )
        if not ok:
            skipped.append(name)
            reasons[name] = reason
            continue

        candidate = copy.deepcopy(current)
        candidate[name] = coerced
        try:
            checked = config.validate_settings(candidate)
        except config.SettingsError as exc:
            skipped.append(name)
            reasons[name] = str(exc)
            continue

        current = checked
        applied.append(name)
        if removed:
            dropped.append(name)

    report: dict[str, Any] = {
        "ok": True,
        "applied": applied,
        "skipped": skipped,
        "skipped_reasons": reasons,
        "dropped": sorted(dict.fromkeys(dropped)),
        "backup": "",
        "secrets_included": now_secret,
        "links": links,
        "size": size,
    }
    if not applied:
        # Пустой или целиком непригодный импорт ничего не пишет: иначе
        # случайный файл «обнулял» бы рабочие настройки.
        report["changed"] = False
        return report

    target = paths.settings_path(root)
    backup = ""
    if target.exists():
        try:
            backup = str(backup_file(target))
        except OSError as exc:
            return _fail(f"backup_failed: {exc}", applied=applied, links=links)
    report["backup"] = backup

    try:
        config.save_settings(current, root)
    except (config.SettingsError, OSError) as exc:
        report["ok"] = False
        report["error"] = f"settings.json не записан: {exc}"
        return report
    report["changed"] = True
    return report


# ``import`` — ключевое слово Python, поэтому функция называется
# import_settings; контракт плана (``transfer.import``) доступен через
# getattr(transfer, "import").
globals()["import"] = import_settings
