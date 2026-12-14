"""Аварийное выключение «Отключить всё» (Ф7, п.31).

Гасит обходы по шагам и честно отчитывается, что удалось: ``done``,
``skipped`` (например, системная служба zapret требует прав — это не сбой) или
``failed``. Порядок зафиксирован: сначала VPN (вместе с ним уходит TUN), затем
tg-ws-proxy, zapret, снятие автоподключения и быстрого локального
восстановления, проба прямого интернета.

Железные правила:

* никакого ``pkexec`` и паролей из кода — системная служба zapret
  останавливается через ``actions["zapret_stop"]`` (по умолчанию это
  :func:`omavpn_core.actions.zapret` с аргументом ``stop``); если polkit
  отказал в правах, шаг становится ``skipped`` с причиной;
* чужой системный прокси не трогаем: модуль не меняет ``gsettings`` и
  переменные окружения прокси — он вообще о них не знает;
* ничего не удаляем: только останавливаем процессы и снимаем флаги
  автозапуска и быстрого восстановления (иначе «Отключить всё» отменилось бы
  через несколько секунд).

По умолчанию действия реальные (:func:`default_actions`), но выполняются лишь
при явном вызове. В тестах передаётся словарь фейков.
"""

from __future__ import annotations

import os
import signal
import subprocess
import time
import urllib.error
import urllib.request
from typing import Any, Callable

from . import config, paths

__all__ = [
    "PROBE_URL",
    "PROBE_OK",
    "default_actions",
    "probe_direct",
    "disable_all",
]

#: Пустой ответ 204 у gstatic означает «прямой интернет есть».
PROBE_URL = "https://www.gstatic.com/generate_204"
PROBE_OK = (200, 204)
_SYSTEMCTL_TIMEOUT = 10


def _systemctl_user_stop(unit: str) -> dict[str, Any]:
    try:
        done = subprocess.run(
            ["systemctl", "--user", "stop", unit],
            capture_output=True,
            text=True,
            timeout=_SYSTEMCTL_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "reason": f"{type(exc).__name__}: {exc}"}
    if done.returncode == 0:
        return {"ok": True, "reason": f"{unit}: остановлена"}
    detail = (done.stderr or done.stdout or "").strip()
    return {"ok": False, "reason": detail or f"systemctl: код {done.returncode}"}


#: Сколько ждать добровольного выхода моста после SIGTERM, прежде чем SIGKILL.
_TGWS_STOP_GRACE = 5.0

#: Интерпретаторы, с которыми мост может быть запущен как скрипт с shebang.
_TGWS_INTERPRETERS = {"bash", "sh", "dash", "zsh", "env"}


def _tgws_binary(root: str | os.PathLike[str] | None) -> str:
    """Рабочий путь моста: ровно тот, что ставит ``tgwsproxy/install.sh``."""
    return str(paths.root(root) / ".local" / "bin" / "tg-ws-proxy")


def _tgws_pids(binary: str) -> list[int]:
    """PID наших экземпляров моста — по точному пути executable.

    Имя процесса ``tg-ws-proxy`` может носить и чужой бинарник из дистрибутива;
    гасить его «Отключить всё» не вправе. Поэтому сравниваем /proc/<pid>/exe и
    argv[0]/argv[1] с путём из домашнего каталога, а не имя из ``pgrep``.

    Второй путь нужен для установок, где ``tg-ws-proxy`` — скрипт с shebang:
    тогда ``exe`` указывает на интерпретатор, а настоящий путь лежит в
    ``cmdline`` (``/usr/bin/python3 /path/tg-ws-proxy …``).
    """
    wanted = os.path.realpath(binary)
    pids: list[int] = []
    try:
        entries = os.listdir("/proc")
    except OSError:
        return pids
    for entry in entries:
        if not entry.isdigit():
            continue
        pid = int(entry)
        if pid == os.getpid():
            continue
        try:
            exe = os.readlink(f"/proc/{pid}/exe")
        except OSError:
            exe = ""
        # « (deleted)» — бинарь обновили, процесс ещё жив под старым inode.
        if exe == wanted or exe == wanted + " (deleted)":
            pids.append(pid)
            continue
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as handle:
                raw = handle.read()
        except OSError:
            continue
        argv = [part.decode("utf-8", "replace") for part in raw.split(b"\0") if part]
        if len(argv) < 2:
            continue
        # Скрипт с shebang: argv[0] — интерпретатор, argv[1] — наш файл.
        # Сравниваем только эту позицию: путь в произвольном аргументе
        # (например, файл, открытый редактором) процессом моста не делает.
        runner = os.path.basename(argv[0])
        if not (runner.startswith("python") or runner in _TGWS_INTERPRETERS):
            continue
        if os.path.realpath(argv[1]) == wanted:
            pids.append(pid)
    return pids


def _stop_tgws(root: str | os.PathLike[str] | None) -> dict[str, Any]:
    """Остановить Telegram-мост любым штатным способом запуска.

    Мост поднимают двое: юнит ``tg-ws-proxy.service`` (``install.sh``) и
    XDG-автозапуск через ``setsid`` (``tgwsproxy/install.sh``). Раньше паника
    знала только юнит: на установке без юнита шаг падал, а процесс оставался.
    """
    unit = _systemctl_user_stop("tg-ws-proxy.service")
    binary = _tgws_binary(root)
    pids = _tgws_pids(binary)
    had_pids = bool(pids)
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    deadline = time.monotonic() + _TGWS_STOP_GRACE
    while pids and time.monotonic() < deadline:
        pids = [pid for pid in pids if os.path.isdir(f"/proc/{pid}")]
        if pids:
            time.sleep(0.1)
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    if pids:
        # Дать ядру снять процесс, чтобы следующий шаг не увидел его живым.
        time.sleep(0.2)
    still = _tgws_pids(binary)
    if still:
        return {"ok": False,
                "reason": "не удалось остановить tg-ws-proxy (pid "
                          + ", ".join(str(pid) for pid in still) + ")"}
    if unit.get("ok"):
        return unit
    if had_pids:
        return {"ok": True, "reason": "tg-ws-proxy остановлен (вне systemd)"}
    # Юнита нет и процесс не запущен — это не сбой, а уже выключенное состояние.
    return {"ok": True, "reason": "tg-ws-proxy не запущен"}


def default_actions(root: str | os.PathLike[str] | None = None) -> dict[str, Callable[[], Any]]:
    """Реальные обработчики для аварийного выключения.

    ``vpn_stop`` зовёт ``omavpn off`` (он останавливает sing-box/xray, а TUN
    снимается вместе с процессом). ``tgws_stop`` гасит юнит и — если мост
    поднят XDG-автозапуском — сам процесс по точному пути бинарника.
    ``zapret_stop`` пытается остановить системную службу через
    :func:`omavpn_core.actions.zapret`; pkexec и пароль из кода по-прежнему
    не используются — отказ polkit приходит как ``skipped`` с причиной.
    """

    def vpn_stop() -> Any:
        from . import vpn  # ленивый импорт: без вызова процесс не запускается

        return vpn.off()

    def tgws_stop() -> Any:
        return _stop_tgws(root)

    def zapret_stop() -> Any:
        # Импорт внутри функции: actions тянет vpn/status/config, на импорте
        # panic.py это дало бы цикл. Без вызова ничего не запускается.
        from . import actions

        return actions.zapret("stop")

    return {
        "vpn_stop": vpn_stop,
        "tgws_stop": tgws_stop,
        "zapret_stop": zapret_stop,
    }


def probe_direct(timeout: float = 5.0) -> bool | None:
    """Прямой запрос без прокси: True/False/None.

    ``False`` — сервер ответил ошибкой; ``None`` — таймаут/DNS/нет сети, это
    не доказывает отсутствие интернета и не считается провалом.
    """
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(PROBE_URL, timeout=timeout) as response:
            code = int(response.getcode() or 0)
    except urllib.error.HTTPError:
        return False
    except Exception:  # noqa: BLE001 - отсутствие сети здесь штатная ситуация
        return None
    return code in PROBE_OK


def _reason(outcome: Any) -> str:
    if isinstance(outcome, dict):
        return str(
            outcome.get("reason") or outcome.get("message") or outcome.get("error") or ""
        )
    return ""


def _needs_privileges(outcome: Any) -> bool:
    """Отказ прав в любом виде: флаг ``needs_privileges`` или ``error``.

    ``actions.zapret`` возвращает ``{"ok": False, "error": "needs_privileges"}``
    без отдельного флага, поэтому одной проверки флага мало.
    """
    if isinstance(outcome, dict):
        return bool(outcome.get("needs_privileges")) or (
            outcome.get("error") == "needs_privileges"
        )
    return str(outcome or "") == "needs_privileges"


def _step(name: str, result: str, reason: str = "") -> dict[str, str]:
    return {"name": name, "result": result, "reason": reason}


def _run_guard(name: str, callback: Callable[[], Any] | None) -> dict[str, str]:
    """Один шаг гашения: исключение и отказ прав не роняют остальные."""
    if callback is None:
        return _step(name, "skipped", "нет обработчика: действие не подключено")
    try:
        outcome = callback()
    except Exception as exc:  # noqa: BLE001 - шаг изолирован
        return _step(name, "failed", f"{type(exc).__name__}: {exc}")
    if _needs_privileges(outcome):
        return _step(name, "skipped", _reason(outcome) or "нужны права")
    if isinstance(outcome, dict) and not outcome.get("ok", False):
        return _step(name, "failed", _reason(outcome) or "обработчик вернул ошибку")
    if outcome is False:
        return _step(name, "failed", "обработчик вернул ошибку")
    return _step(name, "done", _reason(outcome))


def _write_all_off(root: str | os.PathLike[str] | None) -> str:
    """Поставить метку «Отключить всё» как можно раньше.

    Guard, net-rebuild и zapret-хук читают её и не поднимают ничего обратно
    (в том числе после смены Wi-Fi/Ethernet и перезапуска агента). Возвращает
    текст ошибки или пустую строку.
    """
    path = paths.all_off_path(root)
    try:
        paths.ensure_dir(path.parent)
        tmp = path.with_name(path.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(f"{int(time.time())}\n")
        os.replace(tmp, path)
        return ""
    except OSError as exc:
        return f"метка «Отключить всё» не записана: {exc}"


def _disable_autoconnect(
    root: str | os.PathLike[str] | None,
    marker_error: str = "",
) -> dict[str, str]:
    """Снять автозапуск/автовосстановление и желание VPN: после аварии тишина.

    ``desired_mode=off`` обязателен: без него FSM агента после перезапуска
    снова увидит «desired=on» и поднимет VPN вопреки «Отключить всё».
    ``local_recovery`` — opt-in-флаг 5-секундного ремонта; его тоже снимаем.
    """
    try:
        # Чтение и запись — под одним межпроцессным локом: иначе CLI или
        # панель могли записать свой снимок между ними и вернуть true.
        with config.settings_lock(root):
            settings = config.load_settings(root).data
            changed: list[str] = []
            if str(settings.get("desired_mode") or "on") != "off":
                settings["desired_mode"] = "off"
                changed.append("desired_mode")
            if settings.get("autoconnect"):
                settings["autoconnect"] = False
                changed.append("autoconnect")
            if settings.get("local_recovery"):
                settings["local_recovery"] = False
                changed.append("local_recovery")
            if changed:
                config.save_settings(settings, root)
    except (config.SettingsError, OSError) as exc:
        return _step("settings", "failed", f"настройки не записаны: {exc}")
    if marker_error:
        return _step("settings", "failed", marker_error)
    if not changed:
        return _step("settings", "done",
                     "VPN уже выключен, автозапуск и восстановление сняты")
    return _step("settings", "done", f"выключено: {', '.join(changed)}")


def _probe_step(probe: Callable[..., Any] | None) -> tuple[dict[str, str], bool | None]:
    check = probe or probe_direct
    try:
        answer = check()
    except Exception as exc:  # noqa: BLE001 - проба не должна валить отчёт
        return _step("internet", "skipped", f"проба не удалась: {type(exc).__name__}: {exc}"), None
    if answer is True:
        return _step("internet", "done", "прямой интернет есть"), True
    if answer is False:
        return _step("internet", "failed", "прямой интернет не отвечает"), False
    return _step("internet", "skipped", "проверить прямой интернет не удалось"), None


def disable_all(
    actions: dict[str, Callable[[], Any]] | None,
    root: str | os.PathLike[str] | None = None,
    *,
    probe: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Выключить все обходы и вернуть отчёт по шагам.

    ``actions`` — словарь ``vpn_stop``/``tgws_stop``/``zapret_stop``; отсутствие
    обработчика — честный ``skipped``. Итог ``ok`` = ни один шаг не упал и
    прямой интернет не ответил ошибкой (``None`` — проверить не вышло).
    """
    actions = actions if isinstance(actions, dict) else {}
    # Метку ставим ДО остановки: идущий restart/guard/сетевой worker увидит её
    # и не поднимет VPN обратно, пока мы его гасим.
    marker_error = _write_all_off(root)
    steps: list[dict[str, str]] = [
        # VPN гасится первым: его остановка снимает и TUN, пока маршруты целы.
        _run_guard("vpn", actions.get("vpn_stop")),
        _run_guard("tgws", actions.get("tgws_stop")),
        _run_guard("zapret", actions.get("zapret_stop")),
        _disable_autoconnect(root, marker_error),
    ]
    internet_step, internet = _probe_step(probe)
    steps.append(internet_step)
    ok = internet is not False and not any(step["result"] == "failed" for step in steps)
    return {"ok": bool(ok), "steps": steps}
