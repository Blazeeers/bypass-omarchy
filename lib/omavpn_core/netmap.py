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

__all__ = ["build_map", "classify_domain", "entry_path"]

_PATHS = ("direct", "dpi", "vpn")
#: В режиме «весь трафик через VPN» эти адресаты идут в туннель, если он поднят.
_ALL_MODE_TARGETS = ("youtube", "discord", "blocked", "telegram")
#: Подписи категорий: домены одной категории в графе идут одной строкой.
_CATEGORY_LABELS = {
    "youtube": "YouTube",
    "yandex": "Яндекс",
    "deepseek": "DeepSeek",
    "tailscale": "Tailscale",
    "max": "MAX",
}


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


def classify_domain(domain: Any) -> tuple[str, str]:
    """Категория домена: ``(category_id, category_label)``, регистр не важен.

    Известный сервис → общая категория (в графе одна строка со счётчиком);
    неизвестный домен → одиночная категория ``(domain, domain)``.
    """
    text = _text(domain).strip().lower()
    labels = [part for part in text.split(".") if part]
    head = labels[0] if labels else ""
    # YouTube: сам домен, короткие youtu/ytimg/ytstatic и видео-хосты googlevideo.
    if head.startswith(("youtub", "youtu", "ytimg", "ytstatic")) or any(
        part.startswith("googlevideo") for part in labels
    ):
        return "youtube", _CATEGORY_LABELS["youtube"]
    if (
        any(part.startswith(("yandex", "yastatic")) for part in labels)
        or text == "ya.ru"
        or text.endswith(".ya.ru")
    ):
        return "yandex", _CATEGORY_LABELS["yandex"]
    if any(part.startswith("deepseek") for part in labels):
        return "deepseek", _CATEGORY_LABELS["deepseek"]
    if (
        any(part.startswith("tailscale") for part in labels)
        or text == "ts.net"
        or text.endswith(".ts.net")
    ):
        return "tailscale", _CATEGORY_LABELS["tailscale"]
    if text == "max.ru" or text.endswith(".max.ru"):
        return "max", _CATEGORY_LABELS["max"]
    return text, text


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


def _telegram_path(state: dict, tgws_working: bool | None = None) -> tuple[str, str]:
    routes = _dict(state.get("routes"))
    current = _dict(routes.get("telegram_path")) or _dict(
        _dict(state.get("direct")).get("telegram")
    )
    if entry_path(current.get("now")) == "vpn":
        if _text(current.get("source")).lower() == "socks5":
            return "vpn", "Telegram идёт через SOCKS5 (Xray/VPN)"
        return "vpn", "Telegram идёт через VPN"
    if current.get("now"):
        if tgws_working is False:
            return "direct", "мост tg-ws не проходит проверку Telegram"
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
    # Идёт автоподбор стратегии zapret2: служба обхода на это время
    # остановлена, но это штатная работа, а не выключенный обход.
    zapret_tuning = _bool(zapret.get("testing"), False)
    # Идёт подбор сервера VPN (job vpn.best/vpn.probe): туннель может кратко
    # перезапускаться — в графе показываем это, а не «VPN выключен».
    vpn_selecting = _bool(vpn.get("selecting"), False)
    tgws = _dict(snapshot.get("tgwsproxy"))
    tgws_on = _bool(tgws.get("running"), False)
    # Проба прямого канала приходит из снапшота: сеть здесь не трогаем.
    # None — не проверяли, тогда ведём себя как раньше (мост считается живым).
    tgws_working = tgws.get("working") if isinstance(tgws.get("working"), bool) else None
    tgws_reason = _text(tgws.get("reason"))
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
            "detail": "подбор стратегии…" if zapret_tuning
            else (_text(zapret.get("strategy")) or "zapret"),
            "active": zapret_active or zapret_tuning,
        },
        {
            "id": "vpn",
            "kind": "vpn",
            "label": "VPN",
            "detail": "подбор сервера…" if vpn_selecting
            else (_text(vpn.get("node_name")) or "auto"),
            "active": vpn_on or vpn_selecting,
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
        # Пока идёт подбор стратегии, обход DPI остановлен намеренно: показываем
        # задуманный путь, а не «резерв», иначе граф мигал бы на VPN/напрямую.
        if zapret_tuning and path == "dpi":
            return "dpi"
        if vpn_selecting and path == "vpn":
            return "vpn"
        if target_id == "telegram":
            if path == "vpn":
                # Telegram явно настроен через VPN — уважаем.
                if vpn_on:
                    return "vpn"
                # Туннель недоступен: свой мост (tg-ws) приоритетнее обхода DPI.
                # Сломанный мост (проба не проходит) рабочим не считаем.
                if tgws_on and tgws_working is not False:
                    return "direct"
                return "dpi" if zapret_active else "direct"
            if tgws_on and tgws_working is not False:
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
            # Домены категории (по клику в графе); у листовых — пусто.
            "domains": [],
            "count": 0,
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

    tg_path, tg_reason = _telegram_path(snapshot, tgws_working)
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

    # Пользовательские маршруты и оверрайды: показываем фактический путь,
    # но группируем домены в КАТЕГОРИИ — один target на (категория, путь),
    # чтобы одна категория не расползалась по веткам разных путей.
    groups: dict[tuple[str, str], dict] = {}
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
        cat_id, cat_label = classify_domain(domain)
        forced = routing_all and vpn_on and cat_id in _ALL_MODE_TARGETS
        intended = "vpn" if forced else (path if path in _PATHS else "direct")
        actual = "vpn" if forced else _effective(intended, cat_id)
        cat_reason = f"{reason} (резерв: {actual})" if actual != intended else reason
        paths[domain] = {"path": actual, "reason": cat_reason}
        item = groups.get((cat_id, actual))
        if item is None:
            # Именованный адресат (например, YouTube) уже в списке: домены
            # его категории дописываем туда, дубль «YouTube» не плодим.
            item = next(
                (t for t in targets if t["id"] == cat_id and t["path"] == actual),
                None,
            )
            if item is None:
                item = {
                    "id": cat_id,
                    "label": cat_label,
                    "path": actual,
                    "intended": intended,
                    "reason": cat_reason,
                    "domains": [],
                    "count": 0,
                }
                targets.append(item)
            groups[(cat_id, actual)] = item
        if domain not in item["domains"]:
            item["domains"].append(domain)
            item["count"] = len(item["domains"])

    return {
        "nodes": nodes,
        "edges": edges,
        "targets": targets,
        "paths": paths,
        "profiles": profiles_out,
        "vpn_on": vpn_on,
        "zapret_active": zapret_active,
        "zapret_tuning": zapret_tuning,
        "vpn_selecting": vpn_selecting,
        "tgws_on": tgws_on,
        # Результат пробы прямого канала (из снапшота, не сеть): граф красит
        # ветку tg-ws тревожным цветом, когда мост жив, а Telegram недоступен.
        "tgws_working": tgws_working,
        "tgws_reason": tgws_reason,
        "vpn_mode": _text(vpn.get("mode")) or "tun",
        "vpn_server": _text(vpn.get("node_name")) or "",
        "tun_iface": tun_iface,
    }
