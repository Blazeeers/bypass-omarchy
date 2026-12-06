"""Сетевая карта дашборда: узлы и фактический путь адресатов (Ф1b).

Чистая функция: только ``state`` и ``settings``, никакой сети и действий.
Модель — ``wan → tun → {direct, dpi, vpn}`` плюс адресаты (YouTube, Discord,
Telegram, заблокированные, пользовательские маршруты) с вычисленным путём.

Путь берётся из фактов снапшота, а не из намерения:

* ``settings.youtube_via_vpn`` — первоклассный флаг; иначе работает обход
  DPI, и путь будет ``dpi`` (а если zapret не активен — ``direct``);
* ``settings.discord_via`` — ``zapret`` → ``dpi``, ``vpn`` → ``vpn``;
* Telegram — по ``routes.telegram_path`` (``proxy`` → ``vpn``, иначе direct);
* заблокированные — Re:filter включён → ``vpn``;
* пользовательские маршруты/оверрайды — по полю ``path`` записи.
"""

from __future__ import annotations

from typing import Any, Mapping

__all__ = ["build_map", "entry_path"]

_PATHS = ("direct", "dpi", "vpn")
#: В режиме «весь трафик через VPN» эти адресаты идут в туннель, если он поднят.
_ALL_MODE_TARGETS = ("youtube", "discord", "blocked", "telegram")


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _bool(value: Any, default: bool = False) -> bool:
    return value if isinstance(value, bool) else default


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def entry_path(path: Any) -> str:
    """Нормализовать путь маршрута CLI в один из ``direct/dpi/vpn``."""
    text = _text(path).lower()
    if text in ("proxy", "vpn", "tunnel", "tun"):
        return "vpn"
    if text in ("zapret", "dpi", "bypass"):
        return "dpi"
    return "direct"


def _youtube_path(state: dict, settings: dict, zapret_active: bool) -> tuple[str, str]:
    if _bool(settings.get("youtube_via_vpn"), True):
        return "vpn", "настройка youtube_via_vpn"
    routes = _dict(state.get("routes"))
    current = _dict(routes.get("youtube_path")) or _dict(
        _dict(state.get("direct")).get("youtube")
    )
    if current.get("path"):
        path = entry_path(current["path"])
        reason = _text(current.get("reason")) or "текущий маршрут YouTube"
        if path == "vpn":
            return "vpn", reason
        # YouTube не в туннеле: его ведёт обход DPI, если служба жива.
        return ("dpi" if zapret_active else "direct"), reason
    return ("dpi" if zapret_active else "direct"), "обход DPI"


def _telegram_path(state: dict) -> tuple[str, str]:
    routes = _dict(state.get("routes"))
    current = _dict(routes.get("telegram_path")) or _dict(
        _dict(state.get("direct")).get("telegram")
    )
    if entry_path(current.get("now")) == "vpn":
        return "vpn", "Telegram идёт через VPN"
    if current.get("now"):
        return "direct", "Telegram идёт напрямую (tg-ws)"
    return "direct", "нет данных о пути Telegram"


def build_map(
    state: Mapping[str, Any] | None,
    settings: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Собрать узлы, рёбра и адресатов из снапшота. Без сети и без записи."""
    snapshot = state if isinstance(state, Mapping) else {}
    source = settings if isinstance(settings, Mapping) else {}
    vpn = _dict(snapshot.get("vpn"))
    zapret = _dict(snapshot.get("zapret"))
    refilter = _dict(snapshot.get("refilter"))
    routes = _dict(snapshot.get("routes"))

    vpn_on = _text(vpn.get("state")) in ("on", "partial")
    zapret_active = _bool(zapret.get("active"), False)
    tgws_on = _bool(_dict(snapshot.get("tgwsproxy")).get("running"), False)
    tun_iface = _text(vpn.get("tun_iface")) or "omavpn0"
    routing_all = _text(source.get("routing_mode")).lower() == "all"

    nodes = [
        {
            "id": "wan",
            "kind": "wan",
            "label": "Интернет",
            "detail": "",
            "active": True,
        },
        {
            "id": "tun",
            "kind": "tun",
            "label": tun_iface,
            "detail": "TUN" if vpn_on else "TUN выключен",
            "active": vpn_on,
        },
        {
            "id": "direct",
            "kind": "direct",
            "label": "Напрямую",
            "detail": "РФ и приватные",
            "active": True,
        },
        {
            "id": "dpi",
            "kind": "zapret",
            "label": "Обход DPI",
            "detail": _text(zapret.get("strategy")) or "zapret",
            "active": zapret_active,
        },
        {
            "id": "vpn",
            "kind": "vpn",
            "label": "VPN",
            "detail": _text(vpn.get("node_name")) or "auto",
            "active": vpn_on,
        },
    ]
    edges = [
        {"from": "wan", "to": "tun"},
        {"from": "tun", "to": "direct"},
        {"from": "tun", "to": "dpi"},
        {"from": "tun", "to": "vpn"},
    ]

    targets: list[dict] = []
    paths: dict[str, dict] = {}

    def _effective(path: str, target_id: str) -> str:
        """Фактический путь: сперва лёгкий инструмент, VPN — только если он недоступен.

        Правило: для проблемных ресурсов сначала обход DPI (или свой мост —
        tg-ws для Telegram), а VPN берём лишь когда лёгкий инструмент выключен.
        Если недоступно ничего — идём напрямую.
        """
        if target_id == "telegram":
            if path == "vpn":
                # Telegram явно настроен через VPN — уважаем.
                if vpn_on:
                    return "vpn"
                # Туннель недоступен: свой мост (tg-ws) приоритетнее обхода DPI.
                if tgws_on:
                    return "direct"
                return "dpi" if zapret_active else "direct"
            if tgws_on:
                return "direct"  # локальный мост: путь «напрямую» через tg-ws
            if zapret_active:
                return "dpi"
            return "vpn" if vpn_on else "direct"
        if target_id == "blocked":
            # Заблокированные: сперва DPI, затем VPN, иначе напрямую.
            if path == "direct":
                return "direct"  # Re:filter выключен — ведём напрямую
            if zapret_active:
                return "dpi"
            return "vpn" if vpn_on else "direct"
        if path == "direct":
            return "direct"
        if path == "dpi":
            if zapret_active:
                return "dpi"
            return "vpn" if vpn_on else "direct"
        if path == "vpn":
            if vpn_on:
                return "vpn"
            return "dpi" if zapret_active else "direct"
        return "direct"

    def add(target_id: str, label: str, path: str, reason: str, domain: str = "") -> None:
        # Режим «весь трафик через VPN» сильнее обычного резерва: при поднятом
        # туннеле эти адресаты идут только в VPN.
        forced = routing_all and vpn_on and target_id in _ALL_MODE_TARGETS
        intended = "vpn" if forced else (path if path in _PATHS else "direct")
        actual = "vpn" if forced else _effective(intended, target_id)
        if actual != intended:
            reason = f"{reason} (резерв: {actual})"
        item = {
            "id": target_id,
            "label": label,
            "path": actual,
            "intended": intended,
            "reason": reason,
        }
        if domain:
            item["domain"] = domain
            paths[domain] = {"path": item["path"], "reason": reason}
        targets.append(item)

    yt_path, yt_reason = _youtube_path(snapshot, source, zapret_active)
    add("youtube", "YouTube", yt_path, yt_reason)

    discord_via = _text(source.get("discord_via")) or "zapret"
    if discord_via == "vpn":
        add("discord", "Discord", "vpn", "настройка discord_via=vpn")
    else:
        add("discord", "Discord", "dpi", "настройка discord_via=zapret")

    tg_path, tg_reason = _telegram_path(snapshot)
    add("telegram", "Telegram", tg_path, tg_reason)

    if _bool(refilter.get("enabled"), True):
        loaded = _bool(refilter.get("loaded"), False)
        add(
            "blocked",
            "Заблокированные",
            "vpn",
            "Re:filter: список загружен" if loaded else "Re:filter включён, список грузится",
        )
    else:
        add("blocked", "Заблокированные", "direct", "Re:filter выключен")

    # Активные профили (наборы доменных маршрутов) — отдельной строкой в графе.
    # Признак активности: правило с reason="profile:<id>" в маршрутах.
    profile_domains: dict[str, list[str]] = {}
    for entry in list(routes.get("entries") or []) + list(routes.get("overrides") or []):
        if not isinstance(entry, dict):
            continue
        reason = _text(entry.get("reason"))
        if not reason.startswith("profile:"):
            continue
        pid = reason[len("profile:"):]
        dom = _text(entry.get("domain")).strip()
        if pid and dom and dom not in profile_domains.setdefault(pid, []):
            profile_domains[pid].append(dom)

    profiles_out: list[dict] = []
    covered: set[str] = set()
    for item in source.get("profiles") or []:
        if not isinstance(item, dict):
            continue
        pid = _text(item.get("id"))
        if not pid or not _bool(item.get("enabled")):
            continue
        doms = profile_domains.get(pid) or []
        if not doms:
            continue
        intended = "vpn" if _text(item.get("path")).lower() == "proxy" else "direct"
        path = _effective(intended, f"profile:{pid}")
        covered.update(doms)
        profiles_out.append(
            {
                "id": pid,
                "name": _text(item.get("name")) or pid,
                "kind": _text(item.get("kind")),
                "path": path,
                "intended": intended,
                "domains": doms,
                "count": len(doms),
            }
        )

    # Пользовательские маршруты и оверрайды: показываем фактический путь.
    seen: set[str] = set()
    for entry in list(routes.get("entries") or []) + list(routes.get("overrides") or []):
        if not isinstance(entry, dict):
            continue
        domain = _text(entry.get("domain")).strip()
        if not domain or domain in seen or domain in covered:
            continue
        seen.add(domain)
        path = entry_path(entry.get("path"))
        reason = _text(entry.get("reason")) or f"маршрут {path}"
        add(f"route:{domain}", domain, path, reason, domain=domain)

    return {
        "nodes": nodes,
        "edges": edges,
        "targets": targets,
        "paths": paths,
        "profiles": profiles_out,
        "vpn_on": vpn_on,
        "zapret_active": zapret_active,
        "tgws_on": tgws_on,
        "vpn_mode": _text(vpn.get("mode")) or "tun",
        "vpn_server": _text(vpn.get("node_name")) or "",
        "tun_iface": tun_iface,
    }
