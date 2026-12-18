"""Действия сервисов, маршрутов и мастера (Ф8): тонкие обёртки.

Модуль закрывает последние методы :data:`omavpn_core.api.STUB_METHODS`:
чтение health, Re:filter, маршруты доменов, путь Telegram, службы zapret и
tg-ws-proxy, быстрый тест мастера. Своей логики здесь нет — только вызов
уже отлаженных команд:

* ``bin/omavpn --json …`` — через :func:`vpn.run_omavpn` (в тестах
  ``run_omavpn`` подменяется: реальный VPN тесты не трогают);
* ``bin/bypass-status --route-audit`` / ``--rescan-request`` — через
  :func:`status._run_json` (точка подмены — :data:`_run_json`);
* ``systemctl`` — через :data:`_run_command` (точка подмены та же, что у
  тестов). ``pkexec`` не вызывается никогда: если для действия нужны права,
  ответ честный ``{"ok": false, "error": "needs_privileges"}``, а кнопку с
  паролем показывает человек.

Валидацию параметров API делает сам (``-32602``); здесь — вторая, дешёвая
проверка, чтобы аргумент с ведущим ``-`` или переводом строки не попал в
командную строку даже при ошибке верхнего слоя.
"""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import time
from pathlib import Path
from typing import Any, Sequence

from . import checks, config, diagnose, paths, state, status, store, vpn, zapret2

__all__ = [
    "AUDIT_TIMEOUT",
    "REFILTER_TIMEOUT",
    "SYSTEMCTL_TIMEOUT",
    "ROUTE_PATHS",
    "TELEGRAM_PATHS",
    "TGWS_UNITS",
    "ZAPRET_UNIT",
    "health_get",
    "refilter",
    "route_set",
    "route_unset",
    "route_audit",
    "telegram_mode",
    "tgws",
    "zapret",
    "zapret_set",
    "zapret_rescan",
    "wizard_test",
]

#: Пути оверрайда маршрута — те же имена, что в CLI.
ROUTE_PATHS = ("proxy", "direct")
#: Путь процессов Telegram: ``auto`` решает пробой.
TELEGRAM_PATHS = ("auto", "direct", "proxy")
#: Юнит tg-ws-proxy: новый и старое имя (fallback).
TGWS_UNITS = ("tg-ws-proxy.service", "TgWsProxy.service")
#: Системная служба zapret; без прав — ``needs_privileges``, не pkexec.
#: Целевая версия — zapret2 (bol-van/zapret2, ядро nfqws2): при наличии
#: ``zapret2.service`` используем его, иначе откатываемся на zapret1.
ZAPRET_UNIT = "zapret.service"
ZAPRET2_UNIT = "zapret2.service"
#: Вспомогательные юниты zapret2: при «стоп» их тоже гасим/снимаем с
#: автозапуска, иначе таймер/rebind поднимут обход или перебор после выключения.
_ZAPRET2_AUX_UNITS = (
    "zapret2-strategy.timer",
    "zapret2-strategy.service",
    "zapret2-rebind.timer",
    "zapret2-rescan.path",
    "zapret2-rescan.service",
)
_ZAPRET_UNIT_DIRS = (
    "/etc/systemd/system",
    "/usr/lib/systemd/system",
    "/lib/systemd/system",
    "/run/systemd/system",
)


def _clear_all_off() -> None:
    """Явный запуск обхода/моста/VPN снимает режим «Отключить всё»."""
    try:
        paths.all_off_path().unlink(missing_ok=True)
    except OSError:
        pass


def _zapret2_stop_units(unit: str) -> list[str]:
    """Служба zapret2 плюс установленные вспомогательные юниты."""
    units = [unit]
    if unit != ZAPRET2_UNIT:
        return units
    for name in _ZAPRET2_AUX_UNITS:
        if any(os.path.exists(os.path.join(base, name)) for base in _ZAPRET_UNIT_DIRS):
            units.append(name)
    return units


def _zapret_unit() -> str:
    """Какой юнит zapret дёргать: zapret2 при наличии, иначе zapret1.

    ``OMAVPN_ZAPRET_UNIT`` переопределяет выбор (тесты/ручная настройка).
    Проверка — по файлам юнитов, без вызова systemctl на каждом действии.
    """
    override = os.environ.get("OMAVPN_ZAPRET_UNIT", "").strip()
    if override:
        return override
    for base in _ZAPRET_UNIT_DIRS:
        if os.path.exists(os.path.join(base, ZAPRET2_UNIT)):
            return ZAPRET2_UNIT
    return ZAPRET_UNIT

#: Обновление списков Re:filter качает файлы из сети.
REFILTER_TIMEOUT = 300.0
#: Аудит маршрутов: семь проб плюс перезапуск VPN при переключении.
AUDIT_TIMEOUT = 300.0
#: systemctl должен ответить быстро: это команда, а не служба.
SYSTEMCTL_TIMEOUT = 30.0
#: Установка/миграция zapret2: установка пакета и настройка под root.
ZAPRET2_SETUP_TIMEOUT = 900.0

#: Признаки отказа в правах в выводе systemctl/polkit.
_PRIVILEGE_MARKERS = (
    "interactive authentication required",
    "authentication is required",
    "access denied",
    "permission denied",
    "not permitted",
    "polkit",
)


# --------------------------------------------------------------------------- #
# Точки подмены для тестов
# --------------------------------------------------------------------------- #

def _run_command(command: Sequence[str], timeout: float = SYSTEMCTL_TIMEOUT):
    """Запустить ``systemctl``. Подменяется в тестах, реально не зовётся."""
    return subprocess.run(
        [str(item) for item in command],
        capture_output=True,
        text=True,
        timeout=max(0.1, float(timeout)),
    )


#: JSON-вызов ``bypass-status``; в тестах подменяется фейком.
_run_json = status._run_json


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _bad(error: str) -> dict[str, Any]:
    return {"ok": False, "error": error}


# --------------------------------------------------------------------------- #
# Health (чтение)
# --------------------------------------------------------------------------- #

def health_get(
    *,
    root: str | os.PathLike[str] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """``health.get``: секция ``state.health`` плюс возраст отчёта.

    Только чтение: файл состояния не переписывается. ``ok`` — «удалось
    прочитать», а не «всё здорово»: сбой проверок виден по ``level``/``verdict``.
    """
    current = state.load_state(root)
    section = current.get("health")
    result = dict(section) if isinstance(section, dict) else {}
    checked = _num(result.get("checked")) or 0.0
    moment = time.time() if now is None else float(now)
    result["age"] = int(max(0.0, moment - checked)) if checked > 0 else 0
    result["ok"] = True
    result.setdefault("level", "unknown")
    result.setdefault("verdict", "unknown")
    return result


# --------------------------------------------------------------------------- #
# Re:filter
# --------------------------------------------------------------------------- #

def refilter(
    mode: str,
    *,
    path: str | os.PathLike[str] | None = None,
    timeout: float | None = None,
) -> dict[str, Any]:
    """``refilter.on|off|update``: ``omavpn --json refilter <mode>``."""
    if mode not in ("on", "off", "update"):
        return _bad("режим Re:filter должен быть on, off или update")
    wait = timeout if timeout is not None else (
        REFILTER_TIMEOUT if mode == "update" else vpn.ACTION_TIMEOUT
    )
    return vpn._action(["--json", "refilter", mode], path=path, timeout=wait)


# --------------------------------------------------------------------------- #
# Маршруты доменов
# --------------------------------------------------------------------------- #

def _domain_arg(domain: Any) -> str:
    """Дешёвая защита аргумента до CLI: без пробелов, переводов и ведущего '-'."""
    text = _text(domain)
    if not text or len(text) > 512:
        raise ValueError("домен пустой или длиннее 512 символов")
    if text.startswith("-"):
        raise ValueError("домен не должен начинаться с дефиса")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ValueError("домен не должен содержать пробелов и управляющих символов")
    if not any(ch.isalnum() for ch in text):
        raise ValueError("домен должен содержать буквы или цифры")
    return text


def route_set(
    domain: Any,
    route_path: str,
    reason: str = "",
    *,
    path: str | os.PathLike[str] | None = None,
    timeout: float = vpn.ACTION_TIMEOUT,
) -> dict[str, Any]:
    """Поставить оверрайд: ``omavpn --json route set <домен> <proxy|direct>``."""
    if route_path not in ROUTE_PATHS:
        return _bad(f"путь должен быть один из {ROUTE_PATHS}")
    try:
        clean = _domain_arg(domain)
    except ValueError as exc:
        return _bad(str(exc))
    args = ["--json", "route", "set", clean, route_path, "--no-restart"]
    text_reason = _text(reason)[:200]
    if text_reason:
        args.extend(["--reason", text_reason])
    return vpn._action(args, path=path, timeout=timeout)


def route_unset(
    domain: Any,
    *,
    path: str | os.PathLike[str] | None = None,
    timeout: float = vpn.ACTION_TIMEOUT,
) -> dict[str, Any]:
    """Снять оверрайд: ``omavpn --json route unset <домен>``."""
    try:
        clean = _domain_arg(domain)
    except ValueError as exc:
        return _bad(str(exc))
    return vpn._action(
        ["--json", "route", "unset", clean, "--no-restart"],
        path=path,
        timeout=timeout,
    )


def _audit_command(scripts: Any = None) -> list[str]:
    resolved = status._resolve_scripts(scripts)
    return [resolved["bypass_status"], "--route-audit"]


def _cached_audit_command(scripts: Any = None) -> list[str]:
    """Только чтение: агрегат ``--json`` отдаёт последний кэш аудита."""
    resolved = status._resolve_scripts(scripts)
    return [resolved["bypass_status"], "--json"]


def route_audit(
    *,
    apply: bool = False,
    scripts: Any = None,
    timeout: float = AUDIT_TIMEOUT,
) -> dict[str, Any]:
    """``route.audit`` (план) / ``route.audit_apply`` (применение).

    ``apply=False`` ничего не меняет: читает последний отчёт аудита из
    агрегата ``bypass-status --json`` и возвращает его с пометкой ``cached``.
    Мутирующий ``--route-audit`` (оверрайды пачкой + один ``omavpn restart``)
    вызывается только при ``apply=True`` — у CLI нет сухого режима, поэтому
    «проверить, ничего не трогая» иначе означало бы применить изменения.
    """
    if not apply:
        data, reason = _run_json(_cached_audit_command(scripts), timeout)
        if data is None:
            return _bad(reason)
        cached = data.get("route_audit")
        if not isinstance(cached, dict) or not cached:
            return {
                "ok": False,
                "error": "нет сохранённого отчёта аудита — запустите route.audit_apply",
                "cached": True,
                "applied": False,
            }
        result = dict(cached)
        result["ok"] = True          # чтение кэша удалось
        result["cached"] = True
        result["applied"] = False
        return result

    data, reason = _run_json(_audit_command(scripts), timeout)
    if data is None:
        return _bad(reason)
    ok, why = vpn._ok(data, "bypass-status --route-audit вернул ok=false")
    result: dict[str, Any] = dict(data)
    result["ok"] = ok
    if why:
        result["error"] = why
    applied = [
        item
        for item in data.get("actions", [])
        if isinstance(item, dict) and item.get("ok", True)
    ]
    result["applied"] = int(data.get("fixed", 0) or 0) or len(applied)
    result["applied_actions"] = applied
    return result


# --------------------------------------------------------------------------- #
# Telegram
# --------------------------------------------------------------------------- #

def telegram_mode(
    mode: str,
    reason: str = "",
    *,
    path: str | os.PathLike[str] | None = None,
    timeout: float = vpn.ACTION_TIMEOUT,
) -> dict[str, Any]:
    """Путь процессов Telegram: ``omavpn --json telegram <auto|direct|proxy>``."""
    if mode not in TELEGRAM_PATHS:
        return _bad(f"режим Telegram должен быть один из {TELEGRAM_PATHS}")
    args = ["--json", "telegram", mode, "--no-restart"]
    text_reason = _text(reason)[:200]
    if text_reason:
        args.extend(["--reason", text_reason])
    return vpn._action(args, path=path, timeout=timeout)


# --------------------------------------------------------------------------- #
# Службы systemd
# --------------------------------------------------------------------------- #

def _privileges_reason(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in _PRIVILEGE_MARKERS)


def _systemctl(
    command: Sequence[str],
    *,
    timeout: float = SYSTEMCTL_TIMEOUT,
) -> dict[str, Any]:
    """Один вызов systemctl с честным различением «нет прав» и «не вышло»."""
    try:
        done = _run_command(command, timeout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return _bad(f"{type(exc).__name__}: {exc}")
    if done.returncode == 0:
        return {"ok": True}
    lines = (done.stderr or done.stdout or "").strip().splitlines()
    detail = lines[0][:200] if lines else f"systemctl: код {done.returncode}"
    if _privileges_reason(detail):
        return {"ok": False, "error": "needs_privileges", "reason": detail}
    return {"ok": False, "reason": detail}


def tgws(op: str) -> dict[str, Any]:
    """``tgws.start|stop|restart``: пользовательский юнит, затем старое имя."""
    if op not in ("start", "stop", "restart"):
        return _bad("tgws: допустимо start, stop или restart")
    last: dict[str, Any] = _bad("юнит tg-ws-proxy не найден")
    for unit in TGWS_UNITS:
        result = _systemctl(["systemctl", "--user", op, unit])
        if result.get("ok"):
            if op == "start":
                _clear_all_off()
            return {"ok": True, "action": op, "unit": unit}
        last = result
        if result.get("error") == "needs_privileges":
            break
    out = dict(last)
    out["action"] = op
    return out


def _zapret2_installer_path() -> Path:
    """Путь к ``bin/omavpn-zapret2-install``: env, бандл, затем ~/.local/bin."""
    override = os.environ.get("OMAVPN_ZAPRET2_INSTALL", "").strip()
    if override:
        return Path(override).expanduser()
    bundle = Path(__file__).resolve().parents[2] / "bin" / "omavpn-zapret2-install"
    if bundle.is_file():
        return bundle
    return Path.home() / ".local" / "bin" / "omavpn-zapret2-install"


def _zapret2_cache() -> dict[str, Any]:
    """Пользовательский кэш установки zapret2; битый/отсутствующий — пусто."""
    try:
        data = json.loads(zapret2.cache_path().read_text(encoding="utf-8") or "{}")
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _zapret2_needs_setup() -> bool:
    """Пакет zapret2 есть, но установка не доведена до управления omavpn.

    Кнопка «Запустить zapret» на таком состоянии раньше делала только
    ``systemctl enable --now zapret2``: служба поднималась со стоковым
    конфигом (NFQWS2_ENABLE=0) и тут же выходила. Здесь ловим только нашу
    отложенную/незавершённую установку (fresh/pending в кэше или фаза
    pending/installed); чужой /opt/zapret2 без доказательств не трогаем.
    """
    try:
        info = zapret2.status()
    except Exception:  # noqa: BLE001 — чтение состояния не должно ломать кнопку
        return False
    phase = str(info.get("phase") or "")
    if phase in ("adopted", "migrated"):
        return False
    try:
        if zapret2.marker_path().exists():
            return False
    except OSError:
        return False
    cache = _zapret2_cache()
    install_phase = str(cache.get("install_phase") or "").strip().lower()
    fresh = str(cache.get("fresh") or "").strip().lower() in ("1", "true", "yes")
    if fresh and install_phase in ("pending", "fresh"):
        return True
    if phase in ("pending", "installed"):
        return True
    if phase == "foreign":
        return False
    if zapret2.dir().exists() and (
        install_phase == "pending" or cache.get("deferred") or cache.get("needs_user")
    ):
        return True
    return False


def _installer_output(done: Any) -> str:
    """Последняя содержательная строка вывода установщика zapret2."""
    text = "\n".join(
        part for part in (getattr(done, "stdout", ""), getattr(done, "stderr", ""))
        if part
    )
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1][:300] if lines else ""


def _run_zapret2_setup() -> dict[str, Any]:
    """Запустить ``omavpn-zapret2-install --quiet`` (он сам спросит пароль).

    Установщик уже умеет принять свежий /opt/zapret2, мигрировать zapret1,
    поставить автоподбор и запустить службу; при отказе pkexec — открыть
    терминал с интерактивным продолжением. Здесь только вызываем его и
    переводим код возврата в честный ответ API.
    """
    installer = _zapret2_installer_path()
    if not installer.is_file():
        return _bad(f"не найден установщик zapret2: {installer}")
    try:
        done = _run_command([str(installer), "--quiet"],
                            timeout=ZAPRET2_SETUP_TIMEOUT)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return _bad(f"установщик zapret2 не запустился: {type(exc).__name__}: {exc}")
    code = int(getattr(done, "returncode", 1) or 0)
    detail = _installer_output(done)
    if code == 0:
        return {"ok": True, "setup": True, "code": code, "unit": ZAPRET2_UNIT}
    if code == 3:
        # Открыт терминал с интерактивным продолжением — не ошибка, но и не
        # «служба уже работает»: UI получит обновление после завершения.
        out = {"ok": True, "setup": True, "deferred": True, "code": code,
               "unit": ZAPRET2_UNIT}
        if detail:
            out["note"] = detail
        return out
    reason = detail or f"установщик zapret2 завершился с кодом {code}"
    out = {"ok": False, "setup": True, "code": code, "reason": reason,
           "unit": ZAPRET2_UNIT}
    if code == 4:
        out["error"] = "needs_privileges"
    return out


def zapret(op: str) -> dict[str, Any]:
    """``zapret.start|stop|restart``: системная служба; без прав — отказ.

    ``start`` включает юнит и запускает его (``enable --now``), ``stop`` —
    выключает и снимает автозапуск (``disable --now``). Так «включено» — это
    намерение пользователя: после перезагрузки обход вернётся, а явное
    выключение переживёт ребут. ``restart`` не меняет автозапуск.

    Если zapret2 установлен, но ещё не принят под управление (наша
    отложенная установка), ``start`` сначала доводит установку/миграцию через
    ``omavpn-zapret2-install``, а не запускает службу со стоковым конфигом.

    VPN и системный zapret друг друга не блокируют: конфликт зависит от настроек
    фильтра (MODE_FILTER/IFACE_WAN), и на части конфигураций zapret2 с TUN
    работает. Поэтому проверок «TUN поднят» здесь нет (4.0.1).
    """
    if op not in ("start", "stop", "restart"):
        return _bad("zapret: допустимо start, stop или restart")
    unit = _zapret_unit()
    if op == "start" and unit == ZAPRET2_UNIT and _zapret2_needs_setup():
        result = _run_zapret2_setup()
        if result.get("ok"):
            _clear_all_off()
        result["action"] = op
        result.setdefault("unit", unit)
        return result
    if op == "start":
        command = ["systemctl", "enable", "--now", unit]
    elif op == "stop":
        command = ["systemctl", "disable", "--now", *_zapret2_stop_units(unit)]
    else:
        command = ["systemctl", op, unit]
    result = _systemctl(command)
    if op == "start" and result.get("ok"):
        _clear_all_off()
    result["action"] = op
    result["unit"] = unit
    return result


def zapret_inventory() -> dict[str, dict[str, Any]]:
    """Только чтение: оба системных юнита и владелец их файлов по базе pacman."""
    inventory = {}
    fields = ("LoadState", "ActiveState", "UnitFileState", "FragmentPath")
    for unit in (ZAPRET_UNIT, ZAPRET2_UNIT):
        info: dict[str, Any] = {"load": "unknown", "active": "unknown",
                               "enabled": "unknown", "fragment": "",
                               "owner": "unknown", "version": ""}
        inventory[unit] = info
        try:
            res = _run_command(["systemctl", "--system", "show",
                                "--property=" + ",".join(fields), unit], timeout=3)
            props = dict(line.split("=", 1) for line in res.stdout.splitlines()
                         if "=" in line)
            if res.returncode and props.get("LoadState") != "not-found":
                continue
            info.update(load=props.get("LoadState") or "unknown",
                        active=props.get("ActiveState") or "unknown",
                        enabled=props.get("UnitFileState") or "unknown",
                        fragment=props.get("FragmentPath") or "")
            fragment = info["fragment"]
            if not os.path.isabs(fragment):
                continue
            metadata = os.stat(fragment)
            info["uid"] = metadata.st_uid
            # Не передаём pacman устройства, сокеты, каталоги и т. п.
            if not stat.S_ISREG(metadata.st_mode):
                continue
            res = _run_command(["pacman", "-Qoq", "--", fragment], timeout=3)
            package = res.stdout.strip()
            if res.returncode == 1 and not package:
                info["owner"] = "unpackaged"
            if res.returncode or not re.fullmatch(r"[a-zA-Z0-9@._+-]+", package):
                continue
            info["owner"] = package
            res = _run_command(["pacman", "-Q", "--", package], timeout=3)
            parts = res.stdout.split()
            if not res.returncode and len(parts) == 2 and parts[0] == package:
                info["version"] = parts[1]
        except (OSError, subprocess.SubprocessError):
            continue
    return inventory


def zapret_set(
    strategy: Any,
    *,
    root: str | os.PathLike[str] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Запомнить выбранную стратегию zapret.

    Стратегия — файл ``zapret-strategy.json`` в каталоге состояния. Вне
    песочницы это системный параметр: менять его без прав нельзя, поэтому
    ответ ``needs_privileges``, а не тихая запись в домашний каталог.
    """
    text = _text(strategy)
    if not text or len(text) > 120:
        return _bad("стратегия пустая или длиннее 120 символов")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        return _bad("стратегия содержит управляющие символы")
    if not paths._is_sandbox(root):
        return {
            "ok": False,
            "error": "needs_privileges",
            "reason": "стратегия zapret — системный параметр: нужна запись под root",
        }
    target = paths.state_dir(root) / "zapret-strategy.json"
    payload = {
        "strategy": text,
        "ts": int(time.time() if now is None else now),
        "source": "api",
    }
    try:
        store.save_json(target, payload)
    except OSError as exc:
        return _bad(f"стратегия не записана: {exc}")
    return {"ok": True, "strategy": text, "file": str(target)}


def zapret_rescan(
    *,
    scripts: Any = None,
    timeout: float = vpn.ACTION_TIMEOUT,
) -> dict[str, Any]:
    """``zapret.rescan``: ``bypass-status --rescan-request`` (файл-триггер)."""
    resolved = status._resolve_scripts(scripts)
    data, reason = _run_json([resolved["bypass_status"], "--rescan-request"], timeout)
    if data is None:
        return _bad(reason)
    ok, why = vpn._ok(data, "bypass-status --rescan-request вернул ok=false")
    result: dict[str, Any] = dict(data)
    result["ok"] = ok
    if why:
        result["error"] = why
    return result


# --------------------------------------------------------------------------- #
# Быстрый тест мастера
# --------------------------------------------------------------------------- #

def wizard_test(
    *,
    root: str | os.PathLike[str] | None = None,
    prober: Any = None,
    settings: Any = None,
    snapshot: Any = None,
    now: float | None = None,
) -> dict[str, Any]:
    """``wizard.test``: свои проверки (если есть) плюс диагноз по снапшоту.

    Долгих сетевых проб здесь нет: выполняются только проверки пользователя
    через инъектируемый ``prober`` (в тестах — фейк), каждая со своим
    таймаутом. Уровень — из :func:`diagnose.diagnose`: ``ok`` в ответе значит
    «нет ошибок», ``degraded`` не блокирует мастер.
    """
    current_settings = (
        settings if isinstance(settings, dict) else config.load_settings(root).data
    )
    current_snapshot = (
        snapshot if isinstance(snapshot, dict) else state.load_state(root)
    )
    items = checks.normalize_checks(current_settings.get("health_checks"))
    results = checks.run(items, prober=prober) if items else []
    report = diagnose.diagnose(current_snapshot, current_settings, results, now=now)
    level = _text(report.get("level")) or "ok"
    return {
        "ok": level != "down",
        "level": level,
        "items": report.get("items", []),
        "checks": results,
    }
