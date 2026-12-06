"""Профили игр и стримов: именованные наборы доменных маршрутов (Ф3).

Профиль — это **набор маршрутов**, а не второй туннель. TUN на Linux и так
глобальный (``settings.mode=tun``, стек gvisor), поэтому профиль не поднимает
свой интерфейс, а расставляет оверрайды доменов через уже проверенный CLI:

    omavpn --json route set <domain> direct|proxy --no-restart --reason profile:<id>
    omavpn --json route unset <domain> --no-restart

Правила:

* **Никогда не перезапускаем туннель.** Все вызовы идут с ``--no-restart``:
  профили меняют только правила поверх существующего соединения.
* **Namespace через причину.** Каждая запись профиля помечена
  ``reason="profile:<id>"``. Выключение снимает только записи со своей
  причиной: ручные оверрайды пользователя и аудита маршрутов целы.
* **Хранение — только декларация.** Профили лежат в ``settings.profiles[]``
  (``config.load_settings``/``save_settings``); рантайм-статус пишет агент.
  Песочница — ``OMAVPN_ROOT``, пути берутся через :mod:`paths`.
* **Чтения пассивны.** Активность профиля проверяется разбором
  ``omavpn --json route list``; никаких действий из чтения.

Ограничение (TODO, следующая фаза): маршруты по процессу. Анти-чит игры,
OBS и голос Discord ходят по UDP/произвольным адресам, а не по доменам, и
требуют ``process_name`` в ``build_singbox()``. Пока такие профили помечены
``process_only: true``: шаблон виден в списке, но :func:`apply` возвращает
``{"ok": false, "error": "unsupported_process_rules"}`` и не трогает
маршруты. Доменные шаблоны для них — приближение (сайты/CDN), а не сама
игровая сессия; это записано в ``description`` шаблона.
"""

from __future__ import annotations

import copy
import os
import re
import time
import uuid
from typing import Any, Iterable

from . import config, vpn

__all__ = [
    "KINDS",
    "PATHS",
    "REASON_PREFIX",
    "UNSUPPORTED_PROCESS_RULES",
    "ProfileError",
    "normalize_domain",
    "normalize_domains",
    "templates",
    "template",
    "list_profiles",
    "find",
    "create",
    "update",
    "delete",
    "apply",
    "remove",
    "active",
]

#: Виды профилей (SPEC 2.5, как в Windows-версии) плюс ``service`` —
#: веб-сервисы, доступные только через туннель (ИИ, соцсети, биржи).
KINDS = ("game", "stream", "voice", "video", "launcher", "service")
#: Куда уводить домены профиля: прямо или через туннель.
PATHS = ("direct", "proxy")
#: Причина, которой помечаются записи профиля в ``route_overrides.json``.
REASON_PREFIX = "profile:"
#: Ошибка «профиль требует процессных правил» — их в этой фазе нет.
UNSUPPORTED_PROCESS_RULES = "unsupported_process_rules"

#: Домен для ``domain_suffix`` sing-box: та же проверка, что в ``bin/omavpn``.
#: Шаблоны (``*.x.com``), IP, пустые метки и кириллица не поддерживаются.
DOMAIN_RE = re.compile(r"^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,62}$")

#: Встроенные шаблоны. ``domains`` — только то, что действительно адресуется
#: доменом; игровой UDP-трафик доменом не описать (см. TODO в docstring).
BUILTIN_TEMPLATES: tuple[dict[str, Any], ...] = (
    {
        "id": "cs2",
        "name": "CS2",
        "kind": "game",
        "path": "direct",
        "domains": [],
        "process_only": True,
        "description": "Трафик игры и VAC идёт UDP на адреса серверов — "
                       "нужен process_name, доменного приближения нет.",
    },
    {
        "id": "dota2",
        "name": "Dota 2",
        "kind": "game",
        "path": "direct",
        "domains": ["dota2.com", "valvesoftware.com"],
        "process_only": False,
        "description": "Домены закрывают сайты и CDN Valve; сама игра — UDP, "
                       "её охватит только process_name (TODO).",
    },
    {
        "id": "valorant",
        "name": "Valorant",
        "kind": "game",
        "path": "direct",
        "domains": [],
        "process_only": True,
        "description": "Vanguard и игровой трафик — службы и UDP, не домены: "
                       "нужен process_name.",
    },
    {
        "id": "roblox",
        "name": "Roblox",
        "kind": "game",
        "path": "proxy",
        "domains": ["robloxlabs.com"],
        "process_only": False,
        "description": "roblox.com и rbxcdn.com уже приходят из Re:filter — "
                       "шаблон добавляет только то, чего в списке нет.",
    },
    {
        "id": "warframe",
        "name": "Warframe",
        "kind": "game",
        "path": "direct",
        "domains": ["warframe.com", "digitalextremes.com", "wfcdn.com"],
        "process_only": False,
        "description": "Сайт и CDN обновлений; бой — UDP, для него нужен "
                       "process_name (TODO).",
    },
    {
        "id": "minecraft",
        "name": "Minecraft",
        "kind": "game",
        "path": "direct",
        "domains": ["minecraft.net", "mojang.com", "minecraftservices.com"],
        "process_only": False,
        "description": "Авторизация и загрузка клиента/библиотек доменные; "
                       "серверы миров — произвольные адреса.",
    },
    {
        "id": "steam-downloads",
        "name": "Steam-загрузки",
        "kind": "launcher",
        "path": "direct",
        "domains": [
            "steamcontent.com",
            "steampowered.com",
            "steamstatic.com",
            "steamcdn-a.akamaihd.net",
        ],
        "process_only": False,
        "description": "Загрузки Steam идут напрямую: так быстрее и не тратит "
                       "туннель.",
    },
    {
        "id": "twitch",
        "name": "Twitch-стрим",
        "kind": "stream",
        "path": "proxy",
        "domains": ["twitch.tv", "ttvnw.net", "jtvnw.net", "twitchcdn.net", "ext-twitch.tv"],
        "process_only": False,
        "description": "Плеер, чат и CDN Twitch — целиком доменные, через "
                       "туннель.",
    },
    {
        "id": "obs",
        "name": "OBS",
        "kind": "video",
        "path": "direct",
        "domains": [],
        "process_only": True,
        "description": "Исходящий поток OBS идёт на ingest-сервер по адресу, "
                       "не домену: нужен process_name.",
    },
    {
        "id": "discord-voice",
        "name": "Голос Discord",
        "kind": "voice",
        "path": "direct",
        "domains": [],
        "process_only": True,
        "description": "Голос — UDP на медиасерверы Discord, доменом не "
                       "описывается: нужен process_name.",
    },
    # --- лаунчеры и магазины -------------------------------------------------
    {
        "id": "epic-games",
        "name": "Epic Games / Fortnite",
        "kind": "launcher",
        "path": "proxy",
        "domains": ["epicgames.com", "epicgames.dev", "fortnite.com",
                    "unrealengine.com", "easyanticheat.net"],
        "process_only": False,
        "description": "Магазин, авторизация и загрузки Epic через туннель; "
                       "игровая сессия идёт по UDP — её охватят только "
                       "процессные правила (TODO).",
    },
    {
        "id": "ea-app",
        "name": "EA app / Origin",
        "kind": "launcher",
        "path": "proxy",
        "domains": ["ea.com", "origin.com"],
        "process_only": False,
        "description": "Магазин, авторизация EA app/Origin и загрузки через "
                       "туннель; игровая сессия — UDP, нужны процессные "
                       "правила (TODO).",
    },
    {
        "id": "ubisoft-connect",
        "name": "Ubisoft Connect",
        "kind": "launcher",
        "path": "proxy",
        "domains": ["ubisoft.com", "ubi.com", "ubisoftconnect.com"],
        "process_only": False,
        "description": "Лаунчер, авторизация и загрузки Ubisoft через туннель; "
                       "игровая сессия — UDP, нужны процессные правила (TODO).",
    },
    {
        "id": "battlenet",
        "name": "Battle.net / Blizzard",
        "kind": "launcher",
        "path": "proxy",
        "domains": ["blizzard.com", "battle.net", "battlenet.com"],
        "process_only": False,
        "description": "Лаунчер, авторизация и обновления Blizzard через "
                       "туннель; игровые сессии — UDP, нужны процессные "
                       "правила (TODO).",
    },
    {
        "id": "gog-galaxy",
        "name": "GOG Galaxy",
        "kind": "launcher",
        "path": "proxy",
        "domains": ["gog.com", "gog-statics.com", "gogalaxy.com"],
        "process_only": False,
        "description": "Магазин, авторизация и загрузки GOG через туннель; "
                       "игровая сессия — UDP, нужны процессные правила (TODO).",
    },
    {
        "id": "rockstar",
        "name": "Rockstar Games",
        "kind": "launcher",
        "path": "proxy",
        "domains": ["rockstargames.com", "rockstarwarehouse.com",
                    "socialclub.rockstargames.com"],
        "process_only": False,
        "description": "Клиент Rockstar, Social Club и загрузки через туннель; "
                       "игровая сессия — UDP, нужны процессные правила (TODO).",
    },
    {
        "id": "riot-games",
        "name": "Riot Games",
        "kind": "launcher",
        "path": "proxy",
        "domains": ["riotgames.com", "leagueoflegends.com", "playvalorant.com"],
        "process_only": False,
        "description": "Клиент Riot, авторизация и патчи LoL/Valorant через "
                       "туннель; игровая сессия — UDP, нужны процессные "
                       "правила (TODO).",
    },
    {
        "id": "playstation",
        "name": "PlayStation Network",
        "kind": "launcher",
        "path": "proxy",
        "domains": ["playstation.com", "playstation.net",
                    "sonyentertainmentnetwork.com"],
        "process_only": False,
        "description": "Аккаунт PSN, магазин и обновления через туннель; "
                       "игровой трафик по UDP доменом не описывается.",
    },
    {
        "id": "xbox",
        "name": "Xbox / Microsoft Store",
        "kind": "launcher",
        "path": "proxy",
        "domains": ["xbox.com", "xboxlive.com", "xboxservices.com"],
        "process_only": False,
        "description": "Аккаунт Xbox, Microsoft Store и обновления через "
                       "туннель; игровой трафик по UDP доменом не описывается.",
    },
    {
        "id": "bethesda",
        "name": "Bethesda.net",
        "kind": "launcher",
        "path": "proxy",
        "domains": ["bethesda.net", "bethesda.com"],
        "process_only": False,
        "description": "Аккаунт, лаунчер и загрузки Bethesda через туннель; "
                       "игровая сессия — UDP, нужны процессные правила (TODO).",
    },
    {
        "id": "wargaming",
        "name": "Wargaming (WoT / WoWs)",
        "kind": "launcher",
        "path": "proxy",
        "domains": ["wargaming.net", "worldoftanks.com", "worldofwarships.com"],
        "process_only": False,
        "description": "Лаунчер Wargaming, аккаунт и патчи через туннель; бой "
                       "идёт по UDP — для него нужны процессные правила (TODO).",
    },
    {
        "id": "war-thunder",
        "name": "War Thunder (Gaijin)",
        "kind": "game",
        "path": "proxy",
        "domains": ["warthunder.com", "gaijinent.com"],
        "process_only": False,
        "description": "Сайт, лаунчер и CDN Gaijin через туннель; бой идёт по "
                       "UDP — для него нужен process_name (TODO).",
    },
    # --- сервисы -------------------------------------------------------------
    {
        "id": "perplexity",
        "name": "Perplexity",
        "kind": "service",
        "path": "proxy",
        "domains": ["perplexity.ai"],
        "process_only": False,
        "description": "Ограничения по региону — доступ через туннель.",
    },
    {
        "id": "midjourney",
        "name": "Midjourney",
        "kind": "service",
        "path": "proxy",
        "domains": ["midjourney.com"],
        "process_only": False,
        "description": "Ограничения по региону — доступ через туннель.",
    },
    {
        "id": "poe",
        "name": "Poe",
        "kind": "service",
        "path": "proxy",
        "domains": ["poe.com"],
        "process_only": False,
        "description": "Ограничения по региону — доступ через туннель.",
    },
    {
        "id": "suno",
        "name": "Suno",
        "kind": "service",
        "path": "proxy",
        "domains": ["suno.com"],
        "process_only": False,
        "description": "Ограничения по региону — доступ через туннель.",
    },
    {
        "id": "character-ai",
        "name": "Character.AI",
        "kind": "service",
        "path": "proxy",
        "domains": ["character.ai"],
        "process_only": False,
        "description": "Ограничения по региону — доступ через туннель.",
    },
    {
        "id": "runway",
        "name": "Runway",
        "kind": "service",
        "path": "proxy",
        "domains": ["runwayml.com"],
        "process_only": False,
        "description": "Ограничения по региону — доступ через туннель.",
    },
    {
        "id": "reddit",
        "name": "Reddit",
        "kind": "service",
        "path": "proxy",
        "domains": ["reddit.com", "redd.it", "redditmedia.com",
                    "reddituploads.com"],
        "process_only": False,
        "description": "Ограничения по региону — доступ и медиа через туннель.",
    },
    {
        "id": "pinterest",
        "name": "Pinterest",
        "kind": "service",
        "path": "proxy",
        "domains": ["pinterest.com", "pinimg.com"],
        "process_only": False,
        "description": "Ограничения по региону — доступ и картинки через туннель.",
    },
    {
        "id": "tumblr",
        "name": "Tumblr",
        "kind": "service",
        "path": "proxy",
        "domains": ["tumblr.com"],
        "process_only": False,
        "description": "Ограничения по региону — доступ через туннель.",
    },
    {
        "id": "binance",
        "name": "Binance",
        "kind": "service",
        "path": "proxy",
        "domains": ["binance.com", "binance.cloud"],
        "process_only": False,
        "description": "Ограничения по региону — доступ через туннель.",
    },
    {
        "id": "coinbase",
        "name": "Coinbase",
        "kind": "service",
        "path": "proxy",
        "domains": ["coinbase.com", "coinbaseusercontent.com"],
        "process_only": False,
        "description": "Ограничения по региону — доступ через туннель.",
    },
    {
        "id": "figma",
        "name": "Figma",
        "kind": "service",
        "path": "proxy",
        "domains": ["figma.com"],
        "process_only": False,
        "description": "Ограничения по региону — доступ через туннель.",
    },
    {
        "id": "duolingo",
        "name": "Duolingo",
        "kind": "service",
        "path": "proxy",
        "domains": ["duolingo.com"],
        "process_only": False,
        "description": "Ограничения по региону — доступ через туннель.",
    },
    {
        "id": "zoom",
        "name": "Zoom",
        "kind": "service",
        "path": "proxy",
        "domains": ["zoom.us", "zoom.com"],
        "process_only": False,
        "description": "Ограничения по региону — доступ через туннель; сам "
                       "звонок идёт по UDP (вне доменных правил).",
    },
)


class ProfileError(ValueError):
    """Некорректный профиль или домен; ничего не записано."""


# --------------------------------------------------------------------------- #
# Модель: чтение, поиск, шаблоны
# --------------------------------------------------------------------------- #

def templates() -> list[dict[str, Any]]:
    """Копии всех встроенных шаблонов: вызывающий может править без побочек."""
    return [copy.deepcopy(item) for item in BUILTIN_TEMPLATES]


def template(template_id: Any) -> dict[str, Any] | None:
    """Шаблон по идентификатору или ``None``."""
    key = str(template_id or "").strip()
    for item in BUILTIN_TEMPLATES:
        if item["id"] == key:
            return copy.deepcopy(item)
    return None


def list_profiles(settings: dict[str, Any]) -> list[dict[str, Any]]:
    """Профили из ``settings.profiles[]`` (копии, в порядке хранения)."""
    items = settings.get("profiles") if isinstance(settings, dict) else None
    if not isinstance(items, list):
        return []
    return [copy.deepcopy(item) for item in items if isinstance(item, dict)]


def find(settings: dict[str, Any], profile_id: Any) -> dict[str, Any] | None:
    """Профиль по ``id`` — сам объект из настроек, не копия."""
    key = str(profile_id or "").strip()
    if not key:
        return None
    items = settings.get("profiles") if isinstance(settings, dict) else None
    if not isinstance(items, list):
        return None
    for item in items:
        if isinstance(item, dict) and str(item.get("id") or "") == key:
            return item
    return None


def _save(settings: dict[str, Any], root: str | os.PathLike[str] | None) -> None:
    """Записать настройки после правки ``settings.profiles`` (атомарно)."""
    config.save_settings(settings, root)


def _now() -> int:
    return int(time.time())


def _unique_id(settings: dict[str, Any], base: str) -> str:
    """Свободный ``id``: ``base``, ``base-2``, ``base-3`` …"""
    used = {str(item.get("id") or "") for item in list_profiles(settings)}
    if base and base not in used:
        return base
    suffix = 2
    while f"{base}-{suffix}" in used:
        suffix += 1
    return f"{base}-{suffix}"


# --------------------------------------------------------------------------- #
# Валидация
# --------------------------------------------------------------------------- #

def normalize_domain(value: Any) -> str:
    """Домен в том виде, в каком его поймёт ``domain_suffix`` sing-box.

    Прощаем регистр, пробелы по краям и точку в конце FQDN — как
    ``valid_domain``/``norm_domain`` в ``bin/omavpn``. Всё остальное (схема,
    путь, пустые метки, IP, кириллица) — :class:`ProfileError`: тихая «починка»
    мусора дала бы правило, которое молча не совпадает.
    """
    if not isinstance(value, str):
        raise ProfileError(f"домен должен быть строкой: {value!r}")
    text = value.strip().lower()
    if not text or ".." in text or text.startswith("."):
        raise ProfileError(f"некорректный домен: {value!r}")
    dom = text.rstrip(".")
    if not DOMAIN_RE.fullmatch(dom):
        raise ProfileError(
            f"некорректный домен: {value!r} — нужен обычный домен без схемы и пути, "
            "например twitch.tv"
        )
    return dom


def normalize_domains(values: Iterable[Any] | None) -> list[str]:
    """Список доменов: нормализация, отказ на мусоре, без дублей (порядок цел)."""
    if values is None:
        return []
    if isinstance(values, (str, bytes)) or not isinstance(values, Iterable):
        raise ProfileError("domains должен быть списком доменов")
    result: list[str] = []
    for item in values:
        dom = normalize_domain(item)
        if dom not in result:
            result.append(dom)
    return result


def _check_kind(value: Any) -> str:
    kind = str(value or "").strip().lower()
    if kind not in KINDS:
        raise ProfileError(f"kind={value!r}: нужно одно из {KINDS}")
    return kind


def _check_path(value: Any) -> str:
    path = str(value or "").strip().lower()
    if path not in PATHS:
        raise ProfileError(f"path={value!r}: нужно direct или proxy")
    return path


def _check_name(value: Any) -> str:
    name = str(value or "").strip()
    if not name:
        raise ProfileError("имя профиля не должно быть пустым")
    return name[:80]


# --------------------------------------------------------------------------- #
# Создание, правка, удаление
# --------------------------------------------------------------------------- #

def create(
    settings: dict[str, Any],
    name: Any,
    kind: Any,
    path: Any,
    domains: Iterable[Any] | None = (),
    *,
    process_only: bool = False,
    template_id: Any = None,
    root: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Добавить профиль в ``settings.profiles[]`` и сохранить настройки.

    Новый профиль выключен: маршруты ставит только явный :func:`apply`.
    ``template_id`` задаёт основу ``id`` (``twitch``, ``twitch-2``), чтобы
    причина ``profile:twitch`` читалась человеком.
    """
    clean_name = _check_name(name)
    clean_kind = _check_kind(kind)
    clean_path = _check_path(path)
    clean_domains = normalize_domains(domains)
    base = str(template_id or "").strip() or f"{clean_kind}-{uuid.uuid4().hex[:8]}"
    profile = {
        "id": _unique_id(settings, base),
        "name": clean_name,
        "kind": clean_kind,
        "path": clean_path,
        "domains": clean_domains,
        "process_only": bool(process_only) or not clean_domains,
        "builtin": bool(template_id),
        "enabled": False,
        "created_at": _now(),
    }
    items = settings.get("profiles")
    if not isinstance(items, list):
        items = []
        settings["profiles"] = items
    items.append(profile)
    _save(settings, root)
    return {"ok": True, "profile": copy.deepcopy(profile)}


def update(
    settings: dict[str, Any],
    profile_id: Any,
    *,
    name: Any = None,
    kind: Any = None,
    path: Any = None,
    domains: Iterable[Any] | None = None,
    root: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Изменить профиль. Применяемый профиль менять нельзя: сначала :func:`remove`.

    Иначе пришлось бы гадать, какие записи остались от старого набора и
    какие поставил пользователь между вызовами.
    """
    profile = find(settings, profile_id)
    if profile is None:
        return {"ok": False, "error": "not_found", "id": str(profile_id or "")}
    changes_routing = path is not None or domains is not None
    if changes_routing and profile.get("enabled"):
        return {
            "ok": False,
            "error": "profile_active",
            "id": profile["id"],
            "hint": "сначала снимите профиль (enabled=false / profile.remove)",
        }
    if name is not None:
        profile["name"] = _check_name(name)
    if kind is not None:
        profile["kind"] = _check_kind(kind)
    if path is not None:
        profile["path"] = _check_path(path)
    if domains is not None:
        profile["domains"] = normalize_domains(domains)
    if "domains" in profile and not profile.get("domains"):
        profile["process_only"] = True
    if name is not None or kind is not None or path is not None or domains is not None:
        profile["builtin"] = False
    _save(settings, root)
    return {"ok": True, "profile": copy.deepcopy(profile)}


def delete(
    settings: dict[str, Any],
    profile_id: Any,
    *,
    root: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Удалить профиль. Применяемый сначала снимает свои маршруты.

    Снятие — до удаления записи: иначе оверрайды ``profile:<id>`` остались бы
    сиротами и «висели» в маршрутах без владельца. Сбой снятия — профиль не
    удаляется (лучше честная ошибка, чем брошенные правила).
    """
    profile = find(settings, profile_id)
    if profile is None:
        return {"ok": False, "error": "not_found", "id": str(profile_id or "")}
    removed: list[str] = []
    if profile.get("domains"):
        result = remove(settings, profile["id"], root=root)
        if not result.get("ok"):
            return {
                "ok": False,
                "error": result.get("error") or "remove_failed",
                "id": profile["id"],
                "removed": result.get("removed", []),
            }
        removed = list(result.get("removed") or [])
    settings["profiles"] = [
        item
        for item in (settings.get("profiles") or [])
        if not (isinstance(item, dict) and item.get("id") == profile["id"])
    ]
    _save(settings, root)
    return {"ok": True, "id": profile["id"], "deleted": True, "routes_removed": removed}


# --------------------------------------------------------------------------- #
# Применение: только через `omavpn route set/unset --no-restart`
# --------------------------------------------------------------------------- #

def _overrides(
    path: str | os.PathLike[str] | None = None,
) -> tuple[dict[str, dict[str, str]] | None, str]:
    """Текущие оверрайды из ``omavpn --json route list`` (пассивно).

    Возвращает ``(домен → {path, reason}, ошибка)``. ``None`` — прочитать не
    удалось: вызывающий сам решает, продолжать ли (маршруты при этом не
    снимаются, чтобы не задеть чужое).
    """
    data, error = vpn._call_json(["--json", "route", "list"], vpn.DEFAULT_TIMEOUT, path=path)
    if data is None:
        return None, error
    result: dict[str, dict[str, str]] = {}
    items = data.get("overrides")
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        dom = str(item.get("domain") or "").strip().lower()
        if not dom:
            continue
        result[dom] = {
            "path": str(item.get("path") or "").strip().lower(),
            "reason": str(item.get("reason") or "").strip(),
        }
    return result, ""


def _reason(profile_id: str) -> str:
    return f"{REASON_PREFIX}{profile_id}"


def _route_set(
    domain: str,
    path: str,
    reason: str,
    *,
    cli_path: str | os.PathLike[str] | None = None,
) -> tuple[bool, str]:
    args = ["--json", "route", "set", domain, path, "--no-restart", "--reason", reason]
    data, error = vpn._call_json(args, vpn.DEFAULT_TIMEOUT, path=cli_path)
    if data is None:
        return False, error
    if not data.get("ok", False):
        return False, str(data.get("error") or "omavpn route set вернул ok=false")
    return True, ""


def _route_unset(
    domain: str,
    *,
    cli_path: str | os.PathLike[str] | None = None,
) -> tuple[bool, str]:
    args = ["--json", "route", "unset", domain, "--no-restart"]
    data, error = vpn._call_json(args, vpn.DEFAULT_TIMEOUT, path=cli_path)
    if data is None:
        return False, error
    if not data.get("ok", False):
        return False, str(data.get("error") or "omavpn route unset вернул ok=false")
    return True, ""


def apply(
    settings: dict[str, Any],
    profile_id: Any,
    *,
    root: str | os.PathLike[str] | None = None,
    cli_path: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Включить профиль: поставить его домены на ``path`` без перезапуска.

    Идемпотентно: домены, у которых уже стоит наша причина и тот же путь,
    пропускаются — повторный вызов не плодит ни процессов, ни записей.
    ``process_only`` не применяется: процессных правил в этой фазе нет.
    """
    profile = find(settings, profile_id)
    if profile is None:
        return {"ok": False, "error": "not_found", "id": str(profile_id or "")}
    if profile.get("process_only"):
        return {
            "ok": False,
            "error": UNSUPPORTED_PROCESS_RULES,
            "id": profile["id"],
            "process_only": True,
            "hint": "профиль требует process_name в build_singbox — пока не поддержано",
        }
    domains = [str(item) for item in (profile.get("domains") or []) if isinstance(item, str)]
    if not domains:
        return {"ok": False, "error": "no_domains", "id": profile["id"]}

    reason = _reason(profile["id"])
    target = str(profile.get("path") or "")
    current, read_error = _overrides(path=cli_path)

    applied: list[str] = []
    skipped: list[str] = []
    failed: list[dict[str, str]] = []
    for dom in domains:
        entry = (current or {}).get(dom)
        if entry and entry.get("path") == target and entry.get("reason") == reason:
            skipped.append(dom)
            continue
        ok, error = _route_set(dom, target, reason, cli_path=cli_path)
        if ok:
            applied.append(dom)
        else:
            failed.append({"domain": dom, "error": error})

    result: dict[str, Any] = {
        "ok": not failed,
        "id": profile["id"],
        "path": target,
        "applied": applied,
        "skipped": skipped,
        "failed": failed,
        "changed": bool(applied),
    }
    if read_error:
        result["warning"] = f"route list: {read_error}"
    if failed:
        result["error"] = failed[0]["error"] or "route_set_failed"
        return result

    profile["enabled"] = True
    _save(settings, root)
    return result


def remove(
    settings: dict[str, Any],
    profile_id: Any,
    *,
    root: str | os.PathLike[str] | None = None,
    cli_path: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Снять только свои маршруты: записи с ``reason="profile:<id>"``.

    Чужой оверрайд на тот же домен (ручной или от аудита) не трогается — он
    сильнее профиля по смыслу. Если список маршрутов прочитать нельзя, ничего
    не снимаем: вслепую можно стереть правило пользователя.
    """
    profile = find(settings, profile_id)
    if profile is None:
        return {"ok": False, "error": "not_found", "id": str(profile_id or "")}
    reason = _reason(profile["id"])
    domains = [str(item) for item in (profile.get("domains") or []) if isinstance(item, str)]

    current, read_error = _overrides(path=cli_path)
    if current is None:
        return {
            "ok": False,
            "error": read_error or "route_list_failed",
            "id": profile["id"],
            "removed": [],
        }

    removed: list[str] = []
    kept: list[str] = []
    failed: list[dict[str, str]] = []
    for dom in domains:
        entry = current.get(dom)
        if not entry or entry.get("reason") != reason:
            if entry:
                kept.append(dom)
            continue
        ok, error = _route_unset(dom, cli_path=cli_path)
        if ok:
            removed.append(dom)
        else:
            failed.append({"domain": dom, "error": error})

    result: dict[str, Any] = {
        "ok": not failed,
        "id": profile["id"],
        "removed": removed,
        "kept": kept,
        "failed": failed,
        "changed": bool(removed),
    }
    if failed:
        result["error"] = failed[0]["error"] or "route_unset_failed"
        return result

    profile["enabled"] = False
    _save(settings, root)
    return result


def active(
    settings: dict[str, Any],
    *,
    cli_path: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Какие профили реально включены — сверка настроек с оверрайдами.

    Активен профиль, у которого ``enabled`` и есть хотя бы одна запись с
    ``reason="profile:<id>"``. Обратное тоже важно: маркеры есть, а профиль
    выключен — это ``orphans`` (следы прошлого сбоя), а не активный профиль.
    Только чтение ``route list``, действий нет.
    """
    current, error = _overrides(path=cli_path)
    if current is None:
        return {"ok": False, "error": error, "profiles": [], "orphans": []}

    by_reason: dict[str, list[str]] = {}
    for dom, entry in current.items():
        reason = entry.get("reason") or ""
        if not reason.startswith(REASON_PREFIX):
            continue
        by_reason.setdefault(reason[len(REASON_PREFIX):], []).append(dom)

    result: list[dict[str, Any]] = []
    orphans: list[str] = []
    for profile in list_profiles(settings):
        pid = str(profile.get("id") or "")
        domains = by_reason.get(pid) or []
        if profile.get("enabled") and domains:
            result.append(
                {
                    "id": pid,
                    "name": str(profile.get("name") or ""),
                    "kind": str(profile.get("kind") or ""),
                    "path": str(profile.get("path") or ""),
                    "domains": domains,
                }
            )
        elif domains and not profile.get("enabled"):
            orphans.append(pid)
    return {"ok": True, "profiles": result, "orphans": orphans}
