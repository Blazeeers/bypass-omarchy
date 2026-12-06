"""Сетевая карта: путь YouTube/Discord/Telegram/заблокированных и маршрутов."""

from __future__ import annotations

from omavpn_core.netmap import build_map, entry_path


def _state(**extra) -> dict:
    state = {
        "vpn": {"state": "on", "tun_iface": "omavpn0", "node_name": "nl-2"},
        "zapret": {"active": True, "strategy": "11"},
        "tgwsproxy": {"running": True},
        "refilter": {"enabled": True, "loaded": True},
        "routes": {"entries": [], "overrides": [], "youtube_path": {}, "telegram_path": {}},
        "direct": {},
    }
    state.update(extra)
    return state


def _target(result: dict, target_id: str) -> dict:
    return next(item for item in result["targets"] if item["id"] == target_id)


def test_nodes_and_edges_shape():
    result = build_map(_state(), {"youtube_via_vpn": True})

    ids = [node["id"] for node in result["nodes"]]
    assert ids == ["wan", "tun", "direct", "dpi", "vpn"]
    assert {"from": "tun", "to": "vpn"} in result["edges"]
    assert result["vpn_on"] is True
    assert result["zapret_active"] is True


def test_youtube_via_vpn_true_goes_to_vpn():
    result = build_map(_state(), {"youtube_via_vpn": True})

    assert _target(result, "youtube")["path"] == "vpn"


def test_youtube_without_vpn_uses_dpi_when_zapret_alive():
    state = _state()
    state["routes"]["youtube_path"] = {"path": "direct", "reason": "обход работает"}

    result = build_map(state, {"youtube_via_vpn": False})

    assert _target(result, "youtube")["path"] == "dpi"


def test_youtube_without_vpn_and_zapret_down_goes_direct():
    state = _state(zapret={"active": False, "strategy": ""})
    state["routes"]["youtube_path"] = {"path": "direct"}

    result = build_map(state, {"youtube_via_vpn": False})

    assert _target(result, "youtube")["path"] == "direct"


def test_discord_via_zapret_is_dpi():
    result = build_map(_state(), {"youtube_via_vpn": True, "discord_via": "zapret"})

    assert _target(result, "discord")["path"] == "dpi"


def test_discord_via_vpn_is_vpn():
    result = build_map(_state(), {"youtube_via_vpn": True, "discord_via": "vpn"})

    assert _target(result, "discord")["path"] == "vpn"


def test_blocked_prefers_dpi_when_zapret_on():
    result = build_map(_state(), {"youtube_via_vpn": True})

    blocked = _target(result, "blocked")
    assert blocked["intended"] == "vpn"
    assert blocked["path"] == "dpi"


def test_blocked_goes_vpn_when_zapret_off():
    state = _state(zapret={"active": False, "strategy": ""})

    result = build_map(state, {"youtube_via_vpn": True})

    assert _target(result, "blocked")["path"] == "vpn"


def test_blocked_without_refilter_is_direct():
    state = _state(refilter={"enabled": False, "loaded": False})

    result = build_map(state, {"youtube_via_vpn": True})

    assert _target(result, "blocked")["path"] == "direct"


def test_direct_domain_from_routes_stays_direct():
    state = _state(
        routes={
            "entries": [
                {"domain": "webdav.yandex.ru", "path": "direct", "source": "override"},
                {"domain": "example.com", "path": "proxy", "source": "override"},
            ],
            "overrides": [],
            "youtube_path": {},
            "telegram_path": {},
        }
    )

    result = build_map(state, {"youtube_via_vpn": True})

    assert result["paths"]["webdav.yandex.ru"]["path"] == "direct"
    # webdav.yandex.ru — категория «Яндекс» (домен в её списке, не отдельный target).
    assert _target(result, "yandex")["path"] == "direct"
    assert "webdav.yandex.ru" in _target(result, "yandex")["domains"]
    assert result["paths"]["example.com"]["path"] == "vpn"


def test_telegram_proxy_goes_to_vpn():
    state = _state()
    state["routes"]["telegram_path"] = {"setting": "auto", "now": "proxy"}

    result = build_map(state, {"youtube_via_vpn": True})

    assert _target(result, "telegram")["path"] == "vpn"


def test_entry_path_normalizes_cli_values():
    assert entry_path("proxy") == "vpn"
    assert entry_path("direct") == "direct"
    assert entry_path("zapret") == "dpi"
    assert entry_path("") == "direct"
    assert entry_path(None) == "direct"


def test_active_profiles_listed_and_domains_not_duplicated():
    state = _state()
    state["routes"]["entries"] = [
        {"domain": "twitch.tv", "path": "proxy", "reason": "profile:twitch"},
        {"domain": "ttvnw.net", "path": "proxy", "reason": "profile:twitch"},
        {"domain": "rtmp.example.ru", "path": "direct", "reason": "profile:obs"},
    ]
    settings = {
        "youtube_via_vpn": False,
        "discord_via": "zapret",
        "profiles": [
            {"id": "twitch", "name": "Twitch-стрим", "kind": "site",
             "path": "proxy", "enabled": True},
            {"id": "obs", "name": "Мой OBS", "kind": "site",
             "path": "direct", "enabled": True},
            {"id": "off", "name": "Выключен", "kind": "site",
             "path": "direct", "enabled": False},
        ],
    }
    result = build_map(state, settings)

    profiles = {item["id"]: item for item in result["profiles"]}
    assert set(profiles) == {"twitch", "obs"}
    assert profiles["twitch"]["path"] == "vpn"
    assert profiles["twitch"]["count"] == 2
    assert profiles["obs"]["path"] == "direct"
    # Домены активных профилей не дублируются как отдельные маршруты.
    target_ids = [item["id"] for item in result["targets"]]
    assert "route:twitch.tv" not in target_ids
    assert "route:rtmp.example.ru" not in target_ids


def _state_vpn_off(**extra) -> dict:
    state = _state(**extra)
    state["vpn"] = {"state": "off", "tun_iface": "omavpn0", "node_name": ""}
    return state


def test_youtube_falls_back_to_dpi_when_vpn_off_and_zapret_on():
    result = build_map(_state_vpn_off(), {"youtube_via_vpn": True})
    yt = _target(result, "youtube")
    assert yt["intended"] == "vpn"
    assert yt["path"] == "dpi"


def test_youtube_falls_back_to_direct_when_vpn_and_zapret_off():
    state = _state_vpn_off(zapret={"active": False, "strategy": ""})
    yt = _target(build_map(state, {"youtube_via_vpn": True}), "youtube")
    assert yt["path"] == "direct"


def test_blocked_falls_back_to_dpi_when_vpn_off():
    blocked = _target(build_map(_state_vpn_off(), {}), "blocked")
    assert blocked["intended"] == "vpn"
    assert blocked["path"] == "dpi"


def test_blocked_direct_when_vpn_and_zapret_off():
    state = _state_vpn_off(zapret={"active": False, "strategy": ""})
    assert _target(build_map(state, {}), "blocked")["path"] == "direct"


def test_discord_falls_back_to_vpn_when_zapret_off():
    state = _state(zapret={"active": False, "strategy": ""})
    discord = _target(build_map(state, {"discord_via": "zapret"}), "discord")
    assert discord["intended"] == "dpi"
    assert discord["path"] == "vpn"


def test_discord_falls_back_to_direct_when_zapret_and_vpn_off():
    state = _state_vpn_off(zapret={"active": False, "strategy": ""})
    discord = _target(build_map(state, {"discord_via": "zapret"}), "discord")
    assert discord["path"] == "direct"


def test_profile_proxy_falls_back_when_vpn_off():
    state = _state_vpn_off()
    state["routes"]["entries"] = [
        {"domain": "twitch.tv", "path": "proxy", "reason": "profile:twitch"},
    ]
    settings = {
        "profiles": [
            {"id": "twitch", "name": "Twitch", "kind": "site",
             "path": "proxy", "enabled": True},
        ],
    }
    result = build_map(state, settings)
    prof = next(p for p in result["profiles"] if p["id"] == "twitch")
    assert prof["intended"] == "vpn"
    assert prof["path"] == "dpi"


def test_telegram_prefers_dpi_when_tgws_off():
    state = _state()
    state["tgwsproxy"] = {"running": False}
    state["routes"]["telegram_path"] = {"now": "direct", "reason": "tg-ws"}
    tg = _target(build_map(state, {}), "telegram")
    assert tg["path"] == "dpi"


def test_telegram_goes_vpn_when_tgws_and_zapret_off():
    state = _state(zapret={"active": False, "strategy": ""})
    state["tgwsproxy"] = {"running": False}
    state["routes"]["telegram_path"] = {"now": "direct", "reason": "tg-ws"}
    tg = _target(build_map(state, {}), "telegram")
    assert tg["path"] == "vpn"


def test_telegram_stays_direct_when_tgws_on():
    state = _state()
    state["routes"]["telegram_path"] = {"now": "direct", "reason": "tg-ws"}
    tg = _target(build_map(state, {}), "telegram")
    assert tg["path"] == "direct"


def test_telegram_falls_back_to_tgws_not_dpi_when_vpn_off():
    """VPN выключен, но жив tg-ws: мост важнее обхода DPI."""
    state = _state_vpn_off()
    state["routes"]["telegram_path"] = {"now": "proxy", "setting": "proxy"}

    tg = _target(build_map(state, {}), "telegram")

    assert tg["intended"] == "vpn"
    assert tg["path"] == "direct"


def test_telegram_uses_dpi_when_vpn_and_tgws_off():
    state = _state_vpn_off()
    state["tgwsproxy"] = {"running": False}
    state["routes"]["telegram_path"] = {"now": "proxy", "setting": "proxy"}

    tg = _target(build_map(state, {}), "telegram")

    assert tg["path"] == "dpi"


def test_routing_mode_all_forces_vpn_targets():
    state = _state(zapret={"active": False, "strategy": ""})
    settings = {
        "routing_mode": "all",
        "youtube_via_vpn": False,
        "discord_via": "zapret",
    }
    result = build_map(state, settings)

    for target_id in ("youtube", "discord", "blocked", "telegram"):
        item = _target(result, target_id)
        assert item["intended"] == "vpn", target_id
        assert item["path"] == "vpn", target_id


def test_routing_mode_all_with_vpn_off_keeps_reserve():
    state = _state_vpn_off(zapret={"active": False, "strategy": ""})
    settings = {"routing_mode": "all", "youtube_via_vpn": False}

    result = build_map(state, settings)

    assert _target(result, "youtube")["path"] == "direct"


# --- категории адресатов ------------------------------------------------
_YT_DOMAINS = [
    "googlevideo.com", "youtu.be", "youtube-nocookie.com", "youtube.com",
    "youtube.googleapis.com", "youtubeeducation.com", "youtubegaming.com",
    "youtubei.googleapis.com", "youtubekids.com", "youtubemusic.com",
    "ytimg.com", "ytstatic.com",
]
_YA_DOMAINS = [
    "webdav.yandex.ru", "ya.ru", "yandex-team.ru", "yandex.com",
    "yandex.net", "yandex.ru", "yastatic.net",
]


def _routes(*pairs) -> dict:
    return {
        "entries": [{"domain": d, "path": p, "reason": "маршрут"} for d, p in pairs],
        "overrides": [],
        "youtube_path": {},
        "telegram_path": {},
    }


def test_youtube_domains_grouped_into_single_target():
    state = _state(routes=_routes(*[(d, "proxy") for d in _YT_DOMAINS]))
    result = build_map(state, {"youtube_via_vpn": True})

    yt = _target(result, "youtube")
    assert yt["label"] == "YouTube"
    assert yt["path"] == "vpn"
    assert yt["count"] == len(_YT_DOMAINS)
    assert yt["domains"] == _YT_DOMAINS
    # Категория одна: ни route-таргетов, ни второго «YouTube».
    assert [t["id"] for t in result["targets"]].count("youtube") == 1
    assert not [t for t in result["targets"] if t["id"].startswith("route:")]


def test_yandex_domains_grouped_into_single_target():
    state = _state(routes=_routes(*[(d, "direct") for d in _YA_DOMAINS]))
    result = build_map(state, {"youtube_via_vpn": True})

    ya = _target(result, "yandex")
    assert ya["label"] == "Яндекс"
    assert ya["path"] == "direct"
    assert ya["count"] == len(_YA_DOMAINS)
    assert ya["domains"] == _YA_DOMAINS
    assert [t["id"] for t in result["targets"]].count("yandex") == 1


def test_deepseek_tailscale_max_are_categories():
    state = _state(
        routes=_routes(
            ("deepseek.ai", "direct"),
            ("deepseek.com", "direct"),
            ("tailscale.com", "direct"),
            ("tailscale.io", "direct"),
            ("ts.net", "direct"),
            ("max.ru", "direct"),
        )
    )
    result = build_map(state, {"youtube_via_vpn": True})

    assert _target(result, "deepseek")["count"] == 2
    assert _target(result, "deepseek")["label"] == "DeepSeek"
    assert _target(result, "tailscale")["count"] == 3
    assert _target(result, "tailscale")["label"] == "Tailscale"
    assert _target(result, "max")["domains"] == ["max.ru"]
    assert _target(result, "max")["label"] == "MAX"


def test_same_path_domains_share_one_category_target():
    state = _state(
        routes=_routes(
            ("yandex.ru", "direct"),
            ("yandex.net", "direct"),
            ("deepseek.com", "direct"),
        )
    )
    result = build_map(state, {"youtube_via_vpn": True})

    by_cat = [t for t in result["targets"] if t["id"] in ("yandex", "deepseek")]
    assert len(by_cat) == 2
    assert result["paths"]["yandex.ru"]["path"] == "direct"
    assert result["paths"]["yandex.net"]["path"] == "direct"


def test_category_does_not_spread_across_paths():
    """Домены одной категории с разными путями — отдельные таргеты по веткам."""
    state = _state(
        routes=_routes(
            ("yandex.ru", "direct"),
            ("yandex-team.ru", "proxy"),
        )
    )
    result = build_map(state, {"youtube_via_vpn": True})

    ya = [t for t in result["targets"] if t["id"] == "yandex"]
    assert sorted(t["path"] for t in ya) == ["direct", "vpn"]
    for item in ya:
        assert item["count"] == len(item["domains"]) == 1


def test_unknown_domain_is_its_own_category():
    state = _state(routes=_routes(("example.com", "direct")))
    result = build_map(state, {"youtube_via_vpn": True})

    item = _target(result, "example.com")
    assert item["label"] == "example.com"
    assert item["domains"] == ["example.com"]
    assert item["count"] == 1


def test_domain_classification_ignores_case():
    from omavpn_core.netmap import classify_domain

    assert classify_domain("YOUTU.BE") == ("youtube", "YouTube")
    assert classify_domain("WWW.Yandex.RU") == ("yandex", "Яндекс")
    assert classify_domain("Chat.DeepSeek.com") == ("deepseek", "DeepSeek")
    assert classify_domain("login.tailscale.com") == ("tailscale", "Tailscale")
    assert classify_domain("max.ru") == ("max", "MAX")
    assert classify_domain("vendor.example.org") == ("vendor.example.org", "vendor.example.org")


def test_leaf_targets_have_empty_domains():
    result = build_map(_state(), {"youtube_via_vpn": True})

    for target_id in ("discord", "telegram", "blocked"):
        item = _target(result, target_id)
        assert item["domains"] == []
        assert item["count"] == 0


def test_no_duplicate_youtube_with_named_target():
    """Именованный YouTube и его route-домены — один target, а не два."""
    state = _state(zapret={"active": False, "strategy": ""})
    state["routes"]["entries"] = [
        {"domain": "youtube.com", "path": "proxy", "reason": "маршрут"},
        {"domain": "youtu.be", "path": "proxy", "reason": "маршрут"},
    ]

    result = build_map(state, {"youtube_via_vpn": True})

    yt = [t for t in result["targets"] if t["id"] == "youtube"]
    assert len(yt) == 1
    assert yt[0]["path"] == "vpn"
    assert yt[0]["count"] == 2
    assert yt[0]["domains"] == ["youtube.com", "youtu.be"]
