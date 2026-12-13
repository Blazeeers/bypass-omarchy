"""Регрессии инцидента 14.12.2026: переустановка, из-за которой «ничего не работает».

Что случилось в тот день, по порядку:

* ``uninstall --purge`` унёс подписку и настройки, а свежий ``install.sh``
  поставил агент в dry-run — виджет показывал статус, но кнопки молчали;
* воткнутый Ethernet переключил default route, ``omavpn-net-rebuild`` вызвал
  ``restart``, получил «другой процесс управляет VPN» (ctrl.lock держал
  boot-аудит) и ушёл в fail-open: TUN снят, VPN выключен;
* каждое сетевое событие перезапускало полный перебор zapret на 9–20 минут;
  blockcheck падал на ложном «DNS hijack» (публичный 53 закрыт, DoH с
  таймаутом 2 с не успевал), а сервис оставался выключенным;
* ручное обновление tg-ws-proxy до 1.12 падало на ``ModuleNotFoundError:
  httpx``, а ``versions.json`` продолжал показывать старую версию;
* карточка «Диагностика» писала «туннель не поднят» без причины, и было
  непонятно, что нужен ``omavpn subscription``.

Тесты зелёные на исправлениях; каждый падает на коде до них.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from omavpn_core import diagnose, paths, state as state_mod, supervisor, updater

REPO = Path(__file__).resolve().parents[1]
BASH = "/bin/bash"


# --------------------------------------------------------------------------- #
# 1. Свежая установка умеет действовать
# --------------------------------------------------------------------------- #


def test_agent_unit_enables_actions_by_default():
    unit = (REPO / "system/omavpn-agent.service").read_text(encoding="utf-8")
    exec_start = next(
        line for line in unit.splitlines() if line.startswith("ExecStart=")
    )
    assert "--enable-actions" in exec_start, (
        "без --enable-actions агент работает в dry-run, и панель не может "
        "включить VPN"
    )


def test_installer_reports_actions_enabled():
    text = (REPO / "install.sh").read_text(encoding="utf-8")
    assert "включёнными действиями" in text
    assert "безопасном режиме" not in text


# --------------------------------------------------------------------------- #
# 2. Версия tg-ws-proxy берётся из файла компонента
# --------------------------------------------------------------------------- #


def test_updater_prefers_component_version_file(sandbox: Path):
    state_dir = paths.state_dir(sandbox)
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "versions.json").write_text(
        json.dumps({"tgws": "1.10.4"}), encoding="utf-8"
    )
    component = sandbox / ".local/share/tgwsproxy/version"
    component.parent.mkdir(parents=True, exist_ok=True)
    component.write_text("1.12.0\n", encoding="utf-8")

    installed = updater.installed_versions(root=sandbox)
    assert installed["tgws"] == "1.12.0", (
        "ручное обновление моста не должно оставлять бейдж «есть обновление»"
    )


# --------------------------------------------------------------------------- #
# 3. Установщик моста ставит httpx (нужен cf_h2 в 1.12+)
# --------------------------------------------------------------------------- #


def test_tgws_installer_installs_console_httpx():
    text = (REPO / "tgwsproxy/install.sh").read_text(encoding="utf-8")
    assert "importlib.metadata" in text, "зависимость должна читаться из пакета"
    assert "httpx" in text


def test_tgws_installer_restarts_process_after_force_rebuild():
    text = (REPO / "tgwsproxy/install.sh").read_text(encoding="utf-8")
    assert 'FRESH_INSTALL" = 1' in text
    assert "pkill -x tg-ws-proxy" in text, (
        "FORCE-пересборка обязана перезапустить процесс, иначе работает старый код"
    )


def test_installer_ships_tgws_updater():
    text = (REPO / "install.sh").read_text(encoding="utf-8")
    assert "install_tgws_updater" in text
    assert ".local/share/omavpn/tgwsproxy" in text


def _fake_tgws_installer(sandbox: Path, body: str) -> Path:
    script = sandbox / ".local/share/omavpn/tgwsproxy/install.sh"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text("#!/bin/bash\nset -eu\n" + body, encoding="utf-8")
    script.chmod(0o755)
    return script


def test_update_tgws_uses_component_installer(sandbox, monkeypatch):
    _fake_tgws_installer(
        sandbox,
        f'mkdir -p "{sandbox}/.local/share/tgwsproxy"\n'
        f'printf "%s\\n" "$TGWSPROXY_VERSION" > "{sandbox}/.local/share/tgwsproxy/version"\n'
        '[ "$FORCE" = 1 ] || exit 9\n',
    )
    monkeypatch.setattr(
        updater,
        "cached",
        lambda root=None: {"components": {"tgws": {"latest": "v1.12.0"}}},
    )
    result = updater._update_tgws(sandbox)
    assert result["ok"] is True
    assert result["updated"] == ["tgws"]
    assert updater.tgws_installed_version(sandbox) == "1.12.0"


def test_update_tgws_reports_failure(sandbox, monkeypatch):
    _fake_tgws_installer(sandbox, "echo 'нет сети' >&2\nexit 1\n")
    monkeypatch.setattr(
        updater,
        "cached",
        lambda root=None: {"components": {"tgws": {"latest": "v1.12.0"}}},
    )
    result = updater._update_tgws(sandbox)
    assert result["ok"] is False
    assert "нет сети" in json.dumps(result, ensure_ascii=False)


def test_update_tgws_without_installer_stays_manual(sandbox):
    result = updater._update_tgws(sandbox)
    assert result["ok"] is False
    assert result.get("manual") is True
    assert "вручную" in json.dumps(result, ensure_ascii=False)


# --------------------------------------------------------------------------- #
# 4. Пересборка TUN переживает занятый ctrl.lock
# --------------------------------------------------------------------------- #

PHYSICAL = "default via 192.0.2.1 dev wlan0 metric 600"
TUN = "default dev omavpn0 metric 50"


def _stub(directory: Path, name: str, body: str) -> None:
    path = directory / name
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


@pytest.fixture
def rebuild(tmp_path, monkeypatch, sandbox):
    state = sandbox / ".local/state/omavpn"
    commands = tmp_path / "commands"
    system_bin = sandbox / "system-bin"
    for directory in (state, commands, system_bin):
        directory.mkdir(parents=True, exist_ok=True)
    for name, value in {
        "OMAVPN_SYSTEM_BIN": system_bin,
        "XDG_RUNTIME_DIR": tmp_path,
        "PATH": f"{commands}:{os.environ['PATH']}",
        "OMAVPN_NET_SETTLE": "0",
        "OMAVPN_NET_WAN_WAIT": "0",
        "OMAVPN_NET_LOCK_WAIT": "0",
        "AUDIT_DIR": tmp_path,
        "AUDIT_ROUTES": TUN,
    }.items():
        monkeypatch.setenv(name, str(value))
    (state / "state.json").write_text(json.dumps({"running": True, "mode": "tun"}))
    (state / "liveness-session.json").write_text('{"state":"on"}')
    (tmp_path / "status").write_text(json.dumps({"running": True, "mode": "tun"}))
    _stub(commands, "ip", f"""
case "$*" in
  'route show default') printf '%s\\n' "$AUDIT_ROUTES" ;;
  '-6 route show default') echo 'default via fe80::1 dev wlan0' ;;
  'link show dev omavpn0') exit 0 ;;
  'route show table all') echo '192.0.2.0/24 dev omavpn0 table 2022' ;;
  'route get '*) echo '203.0.113.20 via 192.0.2.1 dev wlan0' ;;
  *) exit 1 ;;
esac
""")
    _stub(commands, "curl", 'echo 200')
    _stub(commands, "logger", 'echo "$*" >> "$AUDIT_DIR/journal"')
    _stub(commands, "systemctl", 'echo "$*" >> "$AUDIT_DIR/systemctl"')
    _stub(commands, "sleep", "exit 0")
    # omavpn restart дважды отвечает «лок занят», затем успех. suspend пишем
    # отдельной строкой: fail-open в этом сценарии недопустим.
    _stub(system_bin, "omavpn", """
case "$*" in
  '--json status') cat "$AUDIT_DIR/status" ;;
  status) echo 'подключён · tun' ;;
  restart)
    n=$(cat "$AUDIT_DIR/restarts" 2>/dev/null || echo 0)
    n=$((n + 1))
    echo "$n" > "$AUDIT_DIR/restarts"
    if [ "$n" -le 2 ]; then
      echo 'omavpn: другой процесс управляет VPN (перезапуск, аудит маршрутов или heal) — повторите через несколько секунд' >&2
      exit 1
    fi
    exit 0 ;;
  *) echo "$*" >> "$AUDIT_DIR/actions" ;;
esac
""")

    def run() -> list[str]:
        result = subprocess.run(
            [BASH, str(REPO / "bin/omavpn-net-rebuild")],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 0, result.stderr
        actions = tmp_path / "actions"
        return actions.read_text().splitlines() if actions.exists() else []

    return tmp_path, run


def test_rebuild_retries_when_ctrl_lock_is_busy(rebuild):
    tmp_path, run = rebuild
    run()
    restarts = int((tmp_path / "restarts").read_text())
    assert restarts == 3, "после двух «занято» пересборка обязана повторить restart"
    actions = tmp_path / "actions"
    text = actions.read_text() if actions.exists() else ""
    assert "suspend" not in text, "fail-open при занятом локе — причина инцидента"


# --------------------------------------------------------------------------- #
# 5. zapret: сервис не остаётся выключенным, DoH не блокирует подбор
# --------------------------------------------------------------------------- #


def test_strategy_resets_failed_before_start():
    text = (REPO / "zapret/zapret2-strategy.sh").read_text(encoding="utf-8")
    assert 'systemctl reset-failed "$SERVICE"' in text


def test_strategy_survives_closed_public_dns():
    text = (REPO / "zapret/zapret2-strategy.sh").read_text(encoding="utf-8")
    assert "public_dns_ok" in text
    assert "SECURE_DNS=0" in text, (
        "без этого blockcheck объявляет ложный DNS hijack и выходит до проб"
    )
    assert "CURL_MAX_TIME_DOH" in text


def test_dispatcher_debounces_repeated_up():
    text = (REPO / "zapret/zapret2-strategy-install.sh").read_text(encoding="utf-8")
    assert "omavpn-zapret2.dispatcher" in text
    assert "-lt 120" in text, "повторный up того же интерфейса не должен запускать перебор"
    # «down» больше не запускает сканирование без сети.
    assert "down|dhcp4-change|dhcp6-change)" in text


# --------------------------------------------------------------------------- #
# 6. Диагностика называет причину
# --------------------------------------------------------------------------- #


def _snapshot(vpn_state: str = "off") -> dict:
    snapshot = state_mod.initial_state()
    snapshot["intent"]["desired"] = "on"
    snapshot["health"] = {
        "level": "unknown",
        "verdict": "unknown",
        "checked": 0,
        "stale": True,
        "items": [],
    }
    snapshot["vpn"].update({"state": vpn_state, "installed": True, "caps_ok": True})
    return snapshot


def test_diagnose_explains_why_vpn_did_not_start():
    snapshot = _snapshot()
    snapshot["vpn"]["last_error"] = "нет данных подписки — выполните `omavpn update`"
    answer = diagnose._decide(snapshot, {}, now=1_800_000_000.0)
    item = next(item for item in answer["items"] if item["id"] == "vpn_off")
    assert "нет данных подписки" in item["detail"], (
        "«туннель не поднят» без причины и есть та самая немая карточка"
    )


def test_diagnose_keeps_plain_detail_without_error():
    answer = diagnose._decide(_snapshot(), {}, now=1_800_000_000.0)
    item = next(item for item in answer["items"] if item["id"] == "vpn_off")
    assert item["detail"] == "Намерение — включённый VPN, но туннель не поднят."


# --------------------------------------------------------------------------- #
# 7. Действие пользователя сразу сбрасывает устаревший health
# --------------------------------------------------------------------------- #


def test_invalidate_health_forces_recheck():
    fake = supervisor.Supervisor.__new__(supervisor.Supervisor)
    fake._lock = __import__("threading").RLock()
    fake._last_health = 12345.0
    fake.invalidate_health()
    assert fake._last_health == 0.0
