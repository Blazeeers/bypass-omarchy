"""Профиль диагностики: локальный снимок системы для разбора инцидента.

Скрипт нужен, когда состояние вот-вот изменится: переключение Ethernet↔Wi‑Fi,
выход из сна, перезапуск VPN или агента уничтожают улики. Профиль сохраняет
всё важное на диск одним атомарным каталогом (и .tar.gz рядом), не требуя
работающего агента и не трогая сеть.

Правила:

* только чтение системы: фиксированные команды без shell, у каждой таймаут;
  ни одного запуска VPN/zapret/перезапуска служб;
* сеть по умолчанию не используется: локальный RPC-опрос сокета агента и
  чтение `/proc`, `ip`, `nmcli`, журналов — это не сетевые запросы;
  ``live=True`` (флаг ``--live``) добавляет сетевые проверки отчёта поддержки;
* секреты не читаются и не попадают в профиль: файл подписки, кэш серверов
  ``sub.json``, конфиги sing-box/xray и NetworkManager не копируются; весь
  текст и JSON проходят :func:`omavpn_core.support._scrub` плюс локальную
  маскировку Bearer/JWT/паролей командной строки; в ``ps_all`` только ``comm``
  всех процессов, полные ``args`` — только у omavpn-контура в ``ps_omavpn``;
* каждый файл профиля создаётся с правами 0600, каталог — 0700; запись идёт
  во временный каталог и публикуется rename'ом, чтобы обрыв не оставил
  полупустой «профиль».
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import pwd
import grp
import re
import shutil
import socket
import stat as stat_mod
import subprocess
import tarfile
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Mapping

from . import __version__, paths, secrets, support, zapret2

__all__ = [
    "PROFILE_SCHEMA",
    "KIND",
    "ProfileError",
    "capture",
    "add_cli_arguments",
    "run_cli",
    "main",
]

PROFILE_SCHEMA = 1
KIND = "omavpn-diagnostic-profile"
PROFILES_SUBDIR = "profiles"

#: Ограничения одного сбора: команда не должна подвесить профиль, а лог —
#: раздуть архив. Значения с запасом покрывают реальные выводы ip/nmcli/ps.
_COMMAND_TIMEOUT = 2.0
_COMMAND_OUTPUT_LIMIT = 256 * 1024
_LOG_TAIL_BYTES = 128 * 1024
_JSON_FILE_LIMIT = 2 * 1024 * 1024
_RPC_TIMEOUT = 1.5
_RPC_MAX_LINE = 2 * 1024 * 1024

_UNSAFE_LABEL_RE = re.compile(r"[^A-Za-z0-9._-]+")

#: Дополнительная маскировка профиля поверх support._scrub_text: заголовок
#: Authorization, JWT и пароль в командной строке (ps args).
_BEARER_RE = re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
_CLI_PASSWORD_RE = re.compile(
    r"(?<![\w-])(?P<long>--password|--passwd)(?P<sep>\s*=\s*|\s+)"
    r"(?P<val>\"[^\"]*\"|'[^']*'|\S+)"
    r"|(?<![\w-])(?P<short>-p)(?P<direct>[A-Za-z0-9_./+=-]+)"
)
#: Процессы omavpn-контура: только для них сохраняем полную командную строку.
_PS_OMAVPN_NAMES = frozenset({
    "omavpn", "omavpn-agent", "omavpn-guard", "omavpn-net-rebuild",
    "sing-box", "xray", "tg-ws-proxy", "nfqws", "nfqws2",
})
_PS_INTERPRETERS = frozenset({"python", "python3", "bash", "sh", "dash", "env"})

_USER_UNITS = (
    "omavpn-agent.service",
    "omavpn-guard.service",
    "omavpn-guard.timer",
    "omavpn-net-rebuild.service",
    "omavpn-route-audit.service",
    "omavpn-route-audit.timer",
    "omavpn-route-recheck.service",
    "omavpn-route-recheck.timer",
    "omavpn-updates.service",
    "omavpn-updates.timer",
    "omavpn-autoupdate.service",
    "omavpn-autoupdate.timer",
    "omavpn-subupdate.service",
    "omavpn-subupdate.timer",
    "omavpn-refilter.service",
    "omavpn-refilter.timer",
    "omavpn-autostart.service",
    "tg-ws-proxy.service",
)
_SYSTEM_UNITS = (
    "zapret2.service",
    "zapret2-strategy.service",
    "zapret2-strategy.timer",
    "zapret2-rebind.timer",
    "zapret2-rescan.path",
    "zapret2-rescan.service",
    "zapret.service",
    "zapret-autotune.service",
    "zapret-autotune.timer",
)
_UNIT_PROPS = (
    "LoadState,ActiveState,SubState,UnitFileState,MainPID,ExecMainPID,"
    "ExecMainStatus,NRestarts,ActiveEnterTimestamp,InactiveEnterTimestamp,"
    "Result,MemoryCurrent,TasksCurrent,FragmentPath,DropInPaths,ExecStart"
)

#: Безопасные JSON/текстовые файлы omavpn, которые можно положить в профиль
#: после маскировки. Секретные файлы сюда не входят принципиально.
_SAFE_STATE_FILES = (
    "state.json",
    "history.json",
    "updates.json",
    "versions.json",
    "dns_bootstrap.json",
    "liveness-session.json",
    "traffic_day.json",
    "youtube_media.json",
    "refilter/meta.json",
)
_SAFE_CONFIG_FILES = (
    "settings.json",
    "route_overrides.json",
)
_SAFE_CACHE_FILES = (
    "health.json",
    "route-audit.json",
    "route-audit-recheck.json",
    "route-audit-state.json",
    "tgws-reach.json",
    "updates.json",
    "updater.json",
    "zapret2-install.json",
)
_SAFE_LOGS = (
    "agent.log",
    "singbox.log",
    "xray.log",
)
_SYSCTL_PATHS = (
    "net/ipv4/ip_forward",
    "net/ipv6/conf/all/forwarding",
    "net/ipv4/conf/all/rp_filter",
    "net/ipv4/tcp_congestion_control",
    "net/core/default_qdisc",
)
_EXCLUDED_EXPLANATION = (
    "~/.config/omavpn/subscription — только факт наличия в files.json, содержимое не читается",
    "~/.cache/omavpn/sub.json — кэш серверов/подписки, содержимое не читается",
    "~/.local/state/omavpn/singbox.json и xray.json — конфиги с ключами, содержимое не читается",
    "~/.config/NetworkManager/system-connections/* — Wi‑Fi пароли и ключи, не читаются",
    "переменные окружения целиком — сохраняется только безопасный набор XDG/DISPLAY/OMAVPN_*",
    "любые секреты в тексте/JSON маскируются через secrets.redact_text и support._scrub",
)

Runner = Callable[[list[str], float], Any]


class ProfileError(RuntimeError):
    """Ошибка подготовки/записи профиля (не путать с недоступностью агента)."""


# --------------------------------------------------------------------------- #
# Маскировка и запись
# --------------------------------------------------------------------------- #
def _scrub_text(value: Any) -> str:
    text = "" if value is None else str(value)
    masked = support._scrub_text(text)
    masked = _BEARER_RE.sub("Bearer [скрыто]", masked)
    masked = _JWT_RE.sub("[скрыто]", masked)
    masked = _CLI_PASSWORD_RE.sub(
        lambda m: (
            f"{m.group('long')}{m.group('sep')}[скрыто]"
            if m.group("long")
            else f"{m.group('short')}[скрыто]"
        ),
        masked,
    )
    return masked


def _scrub_obj(value: Any) -> Any:
    return support._scrub(value)


def _short(path: str | os.PathLike[str] | None) -> str:
    return support._short(path)


def _ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def _write_bytes(path: Path, data: bytes) -> None:
    _ensure_dir(path.parent)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    fd = os.open(path, flags, 0o600)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, data)
    finally:
        os.close(fd)


def _write_text(path: Path, text: str) -> None:
    _write_bytes(path, text.encode("utf-8", "replace"))


def _write_json(path: Path, data: Any) -> None:
    _write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _read_text_tail(path: Path, limit: int = _LOG_TAIL_BYTES) -> tuple[str, bool, int]:
    """Хвост файла в UTF-8; ``(text, truncated, size)``. Только обычный файл."""
    try:
        info = path.lstat()
    except OSError:
        return "", False, 0
    if not stat_mod.S_ISREG(info.st_mode):
        return "", False, int(info.st_size)
    size = int(info.st_size)
    offset = max(0, size - limit)
    try:
        with path.open("rb") as handle:
            handle.seek(offset)
            data = handle.read(limit)
    except OSError:
        return "", False, size
    return data.decode("utf-8", "replace"), offset > 0, size


def _file_meta(path: Path) -> dict[str, Any]:
    """Метаданные пути без чтения содержимого и без перехода по симлинкам."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return {"path": _short(path), "exists": False}
    except OSError as exc:
        return {"path": _short(path), "exists": False, "error": str(exc)}
    entry: dict[str, Any] = {
        "path": _short(path),
        "exists": True,
        "is_file": stat_mod.S_ISREG(info.st_mode),
        "is_dir": stat_mod.S_ISDIR(info.st_mode),
        "is_socket": stat_mod.S_ISSOCK(info.st_mode),
        "is_symlink": stat_mod.S_ISLNK(info.st_mode),
        "mode": oct(stat_mod.S_IMODE(info.st_mode)),
        "size": int(info.st_size),
        "mtime": info.st_mtime,
        "age_seconds": round(max(0.0, time.time() - info.st_mtime), 1),
    }
    try:
        entry["uid"] = pwd.getpwuid(info.st_uid).pw_name
    except KeyError:
        entry["uid"] = str(info.st_uid)
    try:
        entry["gid"] = grp.getgrgid(info.st_gid).gr_name
    except KeyError:
        entry["gid"] = str(info.st_gid)
    return entry


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_json_ro(path: Path) -> tuple[Any, str, bool]:
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, "", True
    except OSError as exc:
        return None, f"не читается: {exc.strerror or exc}", False
    try:
        return json.loads(raw), "", False
    except ValueError as exc:
        return None, f"битый JSON: {exc}", False


def _iso(ts: float | None) -> str:
    if not ts:
        return ""
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat()


def _limit_text(text: str, limit: int = _COMMAND_OUTPUT_LIMIT) -> tuple[str, bool]:
    raw = text.encode("utf-8", "replace")
    if len(raw) <= limit:
        return text, False
    cut = raw[-limit:]
    return cut.decode("utf-8", "replace"), True


# --------------------------------------------------------------------------- #
# Команды
# --------------------------------------------------------------------------- #
class _CommandLog:
    """Фиксированные read-only команды с таймаутами и отдельными файлами."""

    def __init__(self, base_dir: Path, runner: Runner | None) -> None:
        self.dir = _ensure_dir(base_dir / "commands")
        self.runner = runner
        self.index: list[dict[str, Any]] = []
        self.results: dict[str, dict[str, Any]] = {}

    def run(
        self,
        label: str,
        argv: list[str],
        timeout: float = _COMMAND_TIMEOUT,
        output_limit: int = _COMMAND_OUTPUT_LIMIT,
        line_filter: Callable[[str], bool] | None = None,
    ) -> dict[str, Any]:
        if not re.fullmatch(r"[A-Za-z0-9._-]+", label):
            raise ProfileError(f"недопустимая метка команды: {label!r}")
        started = time.monotonic()
        stdout = ""
        stderr = ""
        rc: int | None = None
        error = ""
        available = True
        if self.runner is None:
            if shutil.which(argv[0]) is None:
                available = False
                error = f"команда не найдена: {argv[0]}"
            else:
                try:
                    proc = subprocess.run(
                        list(argv),
                        capture_output=True,
                        text=True,
                        errors="replace",
                        timeout=timeout,
                        check=False,
                        stdin=subprocess.DEVNULL,
                    )
                    rc = int(getattr(proc, "returncode", 1))
                    stdout = str(getattr(proc, "stdout", "") or "")
                    stderr = str(getattr(proc, "stderr", "") or "")
                except subprocess.TimeoutExpired:
                    error = f"таймаут {timeout:g} с"
                except OSError as exc:
                    error = f"{type(exc).__name__}: {exc}"
        else:
            try:
                proc = self.runner(list(argv), timeout)
                rc = int(getattr(proc, "returncode", 1))
                out_raw = getattr(proc, "stdout", "") or ""
                err_raw = getattr(proc, "stderr", "") or ""
                if isinstance(out_raw, bytes):
                    out_raw = out_raw.decode("utf-8", "replace")
                if isinstance(err_raw, bytes):
                    err_raw = err_raw.decode("utf-8", "replace")
                stdout = str(out_raw)
                stderr = str(err_raw)
            except Exception as exc:  # noqa: BLE001 — сбор профиля не должен падать
                error = f"{type(exc).__name__}: {exc}"
        duration_ms = round((time.monotonic() - started) * 1000.0, 1)
        if line_filter is not None:
            stdout = "".join(
                line for line in stdout.splitlines(keepends=True)
                if line_filter(line)
            )
        stdout_scrubbed = _scrub_text(stdout)
        stderr_scrubbed = _scrub_text(stderr)
        shown_out, truncated_out = _limit_text(stdout_scrubbed, output_limit)
        shown_err, truncated_err = _limit_text(stderr_scrubbed, output_limit // 4)
        content = f"$ {' '.join(argv)}\n"
        if rc is not None:
            content += f"# returncode={rc} duration_ms={duration_ms:g}\n"
        if error:
            content += f"# error={error}\n"
        if truncated_out or truncated_err:
            content += "# output_truncated=true\n"
        content += shown_out
        if shown_err:
            if not content.endswith("\n"):
                content += "\n"
            content += "\n--- stderr ---\n" + shown_err
        _write_text(self.dir / f"{label}.txt", content)
        entry = {
            "label": label,
            "file": f"commands/{label}.txt",
            "argv": list(argv),
            "available": available,
            "returncode": rc,
            "duration_ms": duration_ms,
            "stdout_bytes": len(stdout.encode("utf-8", "replace")),
            "stderr_bytes": len(stderr.encode("utf-8", "replace")),
            "truncated": bool(truncated_out or truncated_err),
            "ok": bool(available and rc == 0 and not error),
        }
        if error:
            entry["error"] = error
        self.index.append(entry)
        result = {
            "ok": bool(entry["ok"]),
            "returncode": rc,
            "stdout": shown_out,
            "stderr": shown_err,
            "error": error,
            "available": available,
        }
        self.results[label] = result
        return result

    def write_index(self) -> None:
        _write_json(self.dir / "_index.json", {"commands": self.index})

    def get(self, label: str) -> dict[str, Any]:
        return self.results.get(
            label,
            {"ok": False, "returncode": None, "stdout": "", "stderr": "",
             "error": "команда не выполнялась", "available": False},
        )


def _load_json_stdout(result: Mapping[str, Any]) -> Any:
    if not result.get("ok"):
        return None
    text = str(result.get("stdout") or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


# --------------------------------------------------------------------------- #
# Сбор данных
# --------------------------------------------------------------------------- #
def _collect_system(out_dir: Path, moment: float) -> dict[str, Any]:
    info: dict[str, Any] = {
        "generated_at": _iso(moment),
        "generated_local": datetime.fromtimestamp(moment).isoformat(),
        "hostname": socket.gethostname(),
        "platform": platform.platform(),
        "kernel": platform.release(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "uid": os.getuid(),
        "euid": os.geteuid(),
        "omavpn_version": __version__,
    }
    try:
        info["user"] = pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        info["user"] = ""
    try:
        info["boot_time"] = float(
            next(line.split()[1] for line in Path("/proc/stat").read_text().splitlines()
                 if line.startswith("btime "))
        )
    except (OSError, StopIteration, ValueError):
        info["boot_time"] = None
    try:
        uptime_val = float(Path("/proc/uptime").read_text().split()[0])
        info["uptime_seconds"] = uptime_val
    except (OSError, IndexError, ValueError):
        info["uptime_seconds"] = None
    if info.get("boot_time"):
        info["boot_time_iso"] = _iso(info["boot_time"])
    try:
        info["loadavg"] = Path("/proc/loadavg").read_text().strip()
    except OSError:
        info["loadavg"] = ""
    meminfo: dict[str, str] = {}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, _, value = line.partition(":")
            if key in ("MemTotal", "MemAvailable", "SwapTotal", "SwapFree"):
                meminfo[key] = value.strip()
    except OSError:
        pass
    info["meminfo"] = meminfo
    env_names = (
        "XDG_RUNTIME_DIR", "XDG_STATE_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME",
        "XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE", "WAYLAND_DISPLAY",
        "DBUS_SESSION_BUS_ADDRESS", "OMAVPN_ROOT", "OMAVPN_SOCKET",
        "OMAVPN_SYSTEM_BIN", "OMAVPN_CTL", "HOME", "PATH",
    )
    info["env"] = {name: _short(os.environ[name]) if name == "HOME" and name in os.environ
                   else os.environ.get(name, "") for name in env_names}
    info["env"]["PATH"] = _scrub_text(info["env"].get("PATH", ""))
    info["source"] = "repo" if support.detect_source(paths.root()) == "repo" else "installed"
    info["core_file"] = _short(Path(__file__).resolve())
    info["paths"] = {
        "root": _short(paths.root()),
        "config": _short(paths.config_dir()),
        "state": _short(paths.state_dir()),
        "cache": _short(paths.cache_dir()),
        "runtime": _short(paths.runtime_dir()),
        "socket": _short(paths.runtime_dir() / "agent.sock"),
        "profiles": _short(paths.state_dir() / PROFILES_SUBDIR),
    }
    _write_json(out_dir / "system.json", _scrub_obj(info))
    return info


def _collect_files(
    out_dir: Path,
    root: str | os.PathLike[str] | None,
    moment: float,
) -> dict[str, Any]:
    files_dir = _ensure_dir(out_dir / "files")
    logs_dir = _ensure_dir(out_dir / "logs")
    inventory: list[dict[str, Any]] = []
    written: list[dict[str, Any]] = []

    def copy_json(label: str, path: Path) -> None:
        meta = _file_meta(path)
        meta["label"] = label
        inventory.append(meta)
        if not meta.get("exists") or not meta.get("is_file"):
            return
        if int(meta.get("size", 0)) > _JSON_FILE_LIMIT:
            meta["skipped"] = "файл больше лимита"
            return
        data, error, missing = _read_json_ro(path)
        if missing:
            return
        stem = label[:-5] if label.endswith(".json") else label
        target_name = re.sub(r"[^A-Za-z0-9._-]+", "_", stem) + ".json"
        target = files_dir / target_name
        if error:
            text, truncated, _size = _read_text_tail(path, _LOG_TAIL_BYTES)
            _write_text(target.with_suffix(".invalid.txt"), _scrub_text(text))
            meta["invalid"] = error
            written.append({"label": label, "file": f"files/{target.with_suffix('.invalid.txt').name}",
                            "truncated": truncated})
            return
        _write_json(target, _scrub_obj(data))
        meta["error"] = error
        written.append({"label": label, "file": f"files/{target.name}"})

    for name in _SAFE_STATE_FILES:
        copy_json(f"state-{name}", paths.state_dir(root) / name)
    for name in _SAFE_CONFIG_FILES:
        copy_json(f"config-{name}", paths.config_dir(root) / name)
    for name in _SAFE_CACHE_FILES:
        copy_json(f"cache-{name}", paths.cache_dir(root) / name)

    # Файлы, которые нельзя копировать, но важно знать, есть ли они.
    excluded_present = {
        "subscription": _file_meta(paths.subscription_path(root)),
        "cache-sub.json": _file_meta(paths.cache_dir(root) / "sub.json"),
        "state-singbox.json": _file_meta(paths.state_dir(root) / "singbox.json"),
        "state-xray.json": _file_meta(paths.state_dir(root) / "xray.json"),
    }
    for label, meta in excluded_present.items():
        meta = dict(meta)
        meta["label"] = label
        meta["content_read"] = False
        inventory.append(meta)

    # Логи: только хвост, только известные безопасные файлы.
    for name in _SAFE_LOGS:
        path = paths.state_dir(root) / name
        meta = _file_meta(path)
        meta["label"] = name
        inventory.append(meta)
        if not meta.get("exists") or not meta.get("is_file"):
            continue
        text, truncated, _size = _read_text_tail(path, _LOG_TAIL_BYTES)
        target = logs_dir / f"{name}.tail.txt"
        _write_text(target, _scrub_text(text))
        written.append({"label": name, "file": f"logs/{target.name}",
                        "truncated": truncated, "bytes": len(text.encode("utf-8"))})

    # Рантайм-метка сети и прочие маркеры: только маленькие текстовые файлы.
    runtime_meta = paths.runtime_dir(root) / "omavpn-net.fail"
    meta = _file_meta(runtime_meta)
    meta["label"] = "runtime-omavpn-net.fail"
    inventory.append(meta)
    if meta.get("exists") and meta.get("is_file"):
        text, _truncated, _size = _read_text_tail(runtime_meta, 4096)
        _write_text(logs_dir / "runtime-omavpn-net.fail.txt", _scrub_text(text))

    # Метка «Отключить всё» есть не во всех версиях ядра — путь тот же,
    # что в paths.all_off_path(), но без жёсткой зависимости от неё.
    all_off_path = getattr(paths, "all_off_path", None)
    marker = all_off_path(root) if callable(all_off_path) else paths.state_dir(root) / "all-off"
    meta = _file_meta(marker)
    meta["label"] = "all-off-marker"
    inventory.append(meta)

    try:
        z2 = zapret2.status(root)
    except Exception as exc:  # noqa: BLE001
        z2 = {"error": f"{type(exc).__name__}: {exc}"}

    payload = {
        "inventory": inventory,
        "written": written,
        "zapret2_status": _scrub_obj(z2),
        "excluded": list(_EXCLUDED_EXPLANATION),
        "generated_at": _iso(moment),
    }
    _write_json(out_dir / "files.json", _scrub_obj(payload))
    return payload


def _proc_cmdline(pid: int) -> list[str]:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return []
    return [part.decode("utf-8", "replace") for part in raw.split(b"\0") if part]


def _proc_start_epoch(pid: int, boot_time: float | None) -> float | None:
    if not boot_time:
        return None
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        fields = raw.rsplit(")", 1)[1].split()
        ticks = int(fields[19])
        hz = os.sysconf("SC_CLK_TCK")
        return boot_time + ticks / float(hz)
    except (OSError, IndexError, ValueError):
        return None


def _proc_agent_pids() -> list[int]:
    pids: list[int] = []
    try:
        entries = os.listdir("/proc")
    except OSError:
        return pids
    for name in entries:
        if not name.isdigit():
            continue
        pid = int(name)
        if pid == os.getpid():
            continue
        argv = _proc_cmdline(pid)
        if any(os.path.basename(arg) == "omavpn-agent" for arg in argv):
            pids.append(pid)
    return sorted(pids)


def _proc_details(pid: int, boot_time: float | None) -> dict[str, Any]:
    entry: dict[str, Any] = {"pid": pid}
    argv = _proc_cmdline(pid)
    entry["cmdline"] = [_scrub_text(arg) for arg in argv]
    started = _proc_start_epoch(pid, boot_time)
    if started:
        entry["started_at"] = started
        entry["started_at_iso"] = _iso(started)
        entry["uptime_seconds"] = round(max(0.0, time.time() - started), 1)
    try:
        entry["exe"] = _short(os.readlink(f"/proc/{pid}/exe"))
    except OSError:
        entry["exe"] = ""
    try:
        entry["cwd"] = _short(os.readlink(f"/proc/{pid}/cwd"))
    except OSError:
        entry["cwd"] = ""
    try:
        entry["cgroup"] = Path(f"/proc/{pid}/cgroup").read_text().strip()
    except OSError:
        entry["cgroup"] = ""

    status: dict[str, str] = {}
    keep = ("Name", "State", "Pid", "PPid", "Threads", "VmPeak", "VmRSS",
            "VmSwap", "FDSize", "SigQ", "SigPnd", "ShdPnd")
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            key, sep, value = line.partition(":")
            if sep and key in keep:
                status[key] = value.strip()
    except OSError:
        pass
    entry["status"] = status

    threads: list[dict[str, Any]] = []
    task_dir = Path(f"/proc/{pid}/task")
    try:
        tids = sorted((int(name) for name in os.listdir(task_dir) if name.isdigit()))[:200]
    except OSError:
        tids = []
    for tid in tids:
        item: dict[str, Any] = {"tid": tid}
        try:
            item["comm"] = (task_dir / str(tid) / "comm").read_text().strip()
        except OSError:
            item["comm"] = ""
        try:
            raw = (task_dir / str(tid) / "stat").read_text(encoding="utf-8", errors="replace")
            fields = raw.rsplit(")", 1)[1].split()
            item["state"] = fields[0] if fields else ""
            item["wchan"] = (task_dir / str(tid) / "wchan").read_text().strip()
        except (OSError, IndexError):
            item["state"] = ""
        threads.append(item)
    entry["threads"] = threads

    fds: list[dict[str, Any]] = []
    fd_count = 0
    try:
        fd_names = sorted(os.listdir(f"/proc/{pid}/fd"), key=lambda x: int(x) if x.isdigit() else 0)
    except OSError:
        fd_names = []
    fd_count = len(fd_names)
    for fd in fd_names[:200]:
        try:
            target = os.readlink(f"/proc/{pid}/fd/{fd}")
        except OSError:
            target = ""
        fds.append({"fd": fd, "target": _scrub_text(target)})
    entry["fd_count"] = fd_count
    entry["fds"] = fds
    return entry


def _rpc_probe(
    socket_path: Path,
    method: str,
    params: Mapping[str, Any] | None = None,
    timeout: float = _RPC_TIMEOUT,
) -> dict[str, Any]:
    """Локальный JSON-RPC опрос сокета; ошибки возвращаются данными, не throw."""
    started = time.monotonic()
    result: dict[str, Any] = {"method": method, "ok": False}
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout)
        try:
            sock.connect(str(socket_path))
        except OSError as exc:
            result["error"] = f"connect: {exc.strerror or exc}"
            return result
        result["connect_ms"] = round((time.monotonic() - started) * 1000.0, 2)
        request: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": method}
        if params is not None:
            request["params"] = dict(params)
        sock.sendall((json.dumps(request, ensure_ascii=False, separators=(",", ":")) + "\n")
                     .encode("utf-8"))
        reader = sock.makefile("rb")
        raw = reader.readline(_RPC_MAX_LINE + 1)
        result["elapsed_ms"] = round((time.monotonic() - started) * 1000.0, 2)
        if not raw:
            result["error"] = "соединение закрыто без ответа"
            return result
        if len(raw) > _RPC_MAX_LINE:
            result["error"] = "ответ больше лимита"
            return result
        try:
            payload = json.loads(raw.decode("utf-8", "replace"))
        except ValueError as exc:
            result["error"] = f"битый JSON: {exc}"
            return result
        result["response"] = _scrub_obj(payload)
        if isinstance(payload, dict) and "error" in payload:
            result["error"] = str((payload.get("error") or {}).get("message", "RPC error"))
            return result
        result["ok"] = True
        return result
    except (OSError, TimeoutError) as exc:
        result["elapsed_ms"] = round((time.monotonic() - started) * 1000.0, 2)
        result["error"] = f"{type(exc).__name__}: {exc}"
        return result
    finally:
        try:
            sock.close()
        except OSError:
            pass


def _collect_agent(
    out_dir: Path,
    root: str | os.PathLike[str] | None,
    cmdlog: _CommandLog,
    include_system: bool,
    boot_time: float | None,
) -> dict[str, Any]:
    socket_path = paths.runtime_dir(root) / "agent.sock"
    sock_meta = _file_meta(socket_path)
    sock_meta["path"] = _short(socket_path)

    # /proc/net/unix: строки про сокет агента и соседние omavpn-сокеты.
    unix_lines: list[str] = []
    try:
        rows = Path("/proc/net/unix").read_text(encoding="utf-8", errors="replace").splitlines()
        unix_lines = [rows[0]] if rows else []
        unix_lines += [
            row for row in rows[1:]
            if "omavpn" in row or "agent.sock" in row
        ]
    except OSError:
        pass

    ss_agent_lines: list[str] = []
    if include_system:
        for label, argv in (
            ("ss_unix_listening", ["ss", "-H", "-xlnp"]),
            ("ss_unix_processes", ["ss", "-H", "-xpn"]),
        ):
            ss = cmdlog.run(label, argv)
            if not ss.get("ok"):
                continue
            for line in str(ss.get("stdout") or "").splitlines():
                if "omavpn" in line or "agent.sock" in line:
                    cleaned = _scrub_text(line)
                    if cleaned not in ss_agent_lines:
                        ss_agent_lines.append(cleaned)

    probe_jobs = _rpc_probe(socket_path, "jobs.list", {}, timeout=_RPC_TIMEOUT)
    probe_status = _rpc_probe(socket_path, "status.snapshot", {}, timeout=_RPC_TIMEOUT)
    status_file = ""
    if probe_status.get("ok") and isinstance(probe_status.get("response"), dict):
        _write_json(out_dir / "agent/status.rpc.json",
                    _scrub_obj(probe_status["response"]))
        status_file = "agent/status.rpc.json"

    # В ответе status.snapshot лежит большой state — в agent.json оставляем
    # только факт/тело jobs.list и метаданные второго опроса.
    jobs_probe = dict(probe_jobs)
    status_probe = dict(probe_status)
    status_probe.pop("response", None)

    processes = []
    if include_system:
        for pid in _proc_agent_pids():
            processes.append(_proc_details(pid, boot_time))

    payload: dict[str, Any] = {
        "socket": sock_meta,
        "probes": {
            "jobs.list": jobs_probe,
            "status.snapshot": status_probe,
        },
        "rpc_status_file": status_file,
        "proc_net_unix": unix_lines,
        "ss_agent_lines": ss_agent_lines,
        "processes": processes,
        "agent_pids": [item.get("pid") for item in processes],
    }
    _write_json(out_dir / "agent.json", _scrub_obj(payload))
    return payload


def _active_wireless(_links: Any = None) -> list[str]:
    """Имена Wi‑Fi-интерфейсов по sysfs; обычный Ethernet сюда не попадает."""
    names: list[str] = []
    try:
        for name in os.listdir("/sys/class/net"):
            if os.path.isdir(f"/sys/class/net/{name}/wireless") and re.fullmatch(
                r"[A-Za-z0-9_.:-]+", name
            ):
                names.append(name)
    except OSError:
        pass
    return names


def _collect_network(
    out_dir: Path,
    root: str | os.PathLike[str] | None,
    cmdlog: _CommandLog,
    include_system: bool,
) -> dict[str, Any]:
    if not include_system:
        payload = {"collected": False, "reason": "include_system=False"}
        _write_json(out_dir / "network.json", payload)
        return payload

    def run(label: str, argv: list[str], timeout: float = _COMMAND_TIMEOUT) -> dict[str, Any]:
        return cmdlog.run(label, argv, timeout=timeout)

    ip_link = run("ip_link_json", ["ip", "-j", "link"])
    ip_addr = run("ip_addr_json", ["ip", "-j", "addr"])
    default_v4 = run("ip_route_default_json", ["ip", "-j", "route", "show", "default"])
    default_v6 = run("ip_route_default_v6_json", ["ip", "-j", "-6", "route", "show", "default"])
    routes_all = run("ip_route_all_json", ["ip", "-j", "route", "show", "table", "all"],
                     timeout=3.0)
    rules_v4 = run("ip_rule_json", ["ip", "-j", "rule"])
    rules_v6 = run("ip_rule_v6_json", ["ip", "-j", "-6", "rule"])
    run("ip_route_main", ["ip", "route", "show", "table", "main"])
    run("ip_br_link", ["ip", "-br", "link"])
    run("ip_stats", ["ip", "-s", "link"])

    links_parsed = _load_json_stdout(ip_link)
    addrs_parsed = _load_json_stdout(ip_addr)
    defaults_parsed = _load_json_stdout(default_v4)
    defaults6_parsed = _load_json_stdout(default_v6)
    rules_parsed = _load_json_stdout(rules_v4)
    rules6_parsed = _load_json_stdout(rules_v6)

    run("nm_general_status", ["nmcli", "-t", "general", "status"])
    run("nm_device_status", ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION",
                             "device", "status"])
    run("nm_active_connections", ["nmcli", "-t", "-f", "NAME,DEVICE,STATE,TYPE",
                                  "connection", "show", "--active"])
    run("nm_radio", ["nmcli", "radio"])

    iface_names: list[str] = []
    if isinstance(links_parsed, list):
        for item in links_parsed:
            if not isinstance(item, Mapping):
                continue
            name = str(item.get("ifname") or "")
            if name and name != "lo" and re.fullmatch(r"[A-Za-z0-9_.:-]+", name):
                iface_names.append(name)
    for index, name in enumerate(iface_names[:8]):
        run(f"nm_device_show_{index}", ["nmcli", "-t", "-f", "GENERAL,IP4,IP6",
                                        "device", "show", name])

    wireless = _active_wireless(links_parsed)
    run("iw_dev", ["iw", "dev"])
    for index, name in enumerate(wireless[:4]):
        safe_label = re.sub(r"[^A-Za-z0-9_.-]+", "_", name)
        run(f"iw_link_{safe_label}", ["iw", "dev", name, "link"])
        run(f"iw_info_{safe_label}", ["iw", "dev", name, "info"])

    resolv_conf = ""
    try:
        raw = Path("/etc/resolv.conf").read_text(encoding="utf-8", errors="replace")
        resolv_conf = _scrub_text(raw[:32 * 1024])
        _write_text(out_dir / "network-resolv.conf.txt", resolv_conf)
    except OSError as exc:
        resolv_conf = f"не читается: {exc.strerror or exc}"
    run("resolvectl_status", ["resolvectl", "status"], timeout=2.0)
    run("resolvectl_dns", ["resolvectl", "dns"], timeout=2.0)
    run("networkctl_list", ["networkctl", "list", "--no-pager"])

    sysctl: dict[str, Any] = {}
    for rel in _SYSCTL_PATHS:
        try:
            sysctl[rel] = Path("/proc/sys", rel).read_text().strip()
        except OSError as exc:
            sysctl[rel] = f"error: {exc.strerror or exc}"

    # Краткие сводки по сети для summary и машинного чтения.
    routes_all_count = None
    if routes_all.get("ok"):
        parsed_routes = _load_json_stdout(routes_all)
        if isinstance(parsed_routes, list):
            routes_all_count = len(parsed_routes)
    payload: dict[str, Any] = {
        "collected": True,
        "links": links_parsed if links_parsed is not None else ip_link.get("stdout", ""),
        "addrs": addrs_parsed if addrs_parsed is not None else ip_addr.get("stdout", ""),
        "default_routes_v4": (
            defaults_parsed if defaults_parsed is not None else default_v4.get("stdout", "")
        ),
        "default_routes_v6": (
            defaults6_parsed if defaults6_parsed is not None else default_v6.get("stdout", "")
        ),
        "routes_all_count": routes_all_count,
        "rules_v4": rules_parsed if rules_parsed is not None else rules_v4.get("stdout", ""),
        "rules_v6": rules6_parsed if rules6_parsed is not None else rules_v6.get("stdout", ""),
        "resolv_conf": resolv_conf,
        "sysctl": sysctl,
    }
    _write_json(out_dir / "network.json", _scrub_obj(payload))
    return payload


def _ps_omavpn_line(line: str) -> bool:
    """Оставить строку ps только для процесса omavpn-контура (и заголовок).

    Полную командную строку прочих процессов в профиль не кладём: там
    встречаются токены, пароли и URL с ключами. ``comm`` для всех процессов
    остаётся в ``ps_all``.
    """
    parts = line.split(None, 7)
    if not parts:
        return False
    if parts[0] == "PID":
        return True
    if len(parts) < 8:
        return False
    tokens = parts[7].split()
    if not tokens:
        return False
    index = 0
    while index < len(tokens):
        base = os.path.basename(tokens[index].strip("\"'"))
        if base in _PS_INTERPRETERS:
            index += 1
            while index < len(tokens) and tokens[index].startswith("-"):
                index += 1
            continue
        if base in _PS_OMAVPN_NAMES or base.startswith(("omavpn-", "zapret2-")):
            return True
        return False
    return False


def _collect_services(
    out_dir: Path,
    cmdlog: _CommandLog,
    include_system: bool,
) -> dict[str, Any]:
    if not include_system:
        payload = {"collected": False, "reason": "include_system=False"}
        _write_json(out_dir / "services.json", payload)
        return payload

    for unit in _USER_UNITS:
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", unit)
        cmdlog.run(f"systemctl_user_show_{safe}", [
            "systemctl", "--user", "show", unit,
            f"--property={_UNIT_PROPS}",
        ])
    cmdlog.run("systemctl_user_list_timers", [
        "systemctl", "--user", "list-timers", "--all", "--no-pager",
    ])
    cmdlog.run("systemctl_user_is_system_running", [
        "systemctl", "--user", "is-system-running",
    ])

    for unit in _SYSTEM_UNITS:
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", unit)
        cmdlog.run(f"systemctl_system_show_{safe}", [
            "systemctl", "show", unit, f"--property={_UNIT_PROPS}",
        ])
    cmdlog.run("systemctl_system_zapret2_status", [
        "systemctl", "status", "zapret2.service", "--no-pager", "-n", "0",
    ], timeout=2.0)

    user_units_args: list[str] = ["journalctl", "--user"]
    for unit in _USER_UNITS:
        user_units_args += ["-u", unit]
    user_units_args += ["-n", "400", "--no-pager", "-o", "short-iso-precise"]
    cmdlog.run("journal_user_omavpn_units", user_units_args, timeout=3.0,
               output_limit=512 * 1024)
    cmdlog.run("journal_user_agent", [
        "journalctl", "--user", "-u", "omavpn-agent.service",
        "-n", "300", "--no-pager", "-o", "short-iso-precise",
    ], timeout=3.0, output_limit=512 * 1024)
    cmdlog.run("journal_omavpn_net_hook", [
        "journalctl", "-b", "-t", "omavpn-net", "-n", "300",
        "--no-pager", "-o", "short-iso-precise",
    ], timeout=3.0, output_limit=512 * 1024)
    cmdlog.run("journal_system_network_sleep", [
        "journalctl", "-b", "-u", "NetworkManager", "-u", "systemd-resolved",
        "-n", "300", "--no-pager", "-o", "short-iso-precise",
    ], timeout=3.0, output_limit=512 * 1024)
    cmdlog.run("journal_system_zapret", [
        "journalctl", "-b", "-u", "zapret2.service", "-u", "zapret2-strategy.service",
        "-u", "zapret.service", "-n", "200", "--no-pager", "-o", "short-iso-precise",
    ], timeout=3.0, output_limit=512 * 1024)
    cmdlog.run("journal_kernel_tail", [
        "journalctl", "-b", "-k", "-n", "120", "--no-pager", "-o", "short-iso-precise",
    ], timeout=3.0, output_limit=256 * 1024)

    cmdlog.run("ps_all", [
        "ps", "-eo", "pid,ppid,etimes,stat,pcpu,pmem,wchan:24,comm", "--sort=pid",
    ], timeout=2.0, output_limit=512 * 1024)
    cmdlog.run("ps_omavpn", [
        "ps", "-eo", "pid,ppid,etimes,stat,pcpu,pmem,wchan:24,args", "--sort=pid",
    ], timeout=2.0, output_limit=512 * 1024, line_filter=_ps_omavpn_line)
    cmdlog.run("ss_listening", ["ss", "-lntup"], timeout=2.0)
    cmdlog.run("ss_summary", ["ss", "-s"], timeout=2.0)
    cmdlog.run("timedatectl", ["timedatectl", "status"], timeout=2.0)

    payload = {"collected": True}
    _write_json(out_dir / "services.json", payload)
    return payload


def _state_overview(root: str | os.PathLike[str] | None, moment: float) -> dict[str, Any]:
    data, error, missing = _read_json_ro(paths.state_path(root))
    out: dict[str, Any] = {
        "present": not missing,
        "parse_error": error,
        "age_seconds": None,
    }
    if not isinstance(data, dict):
        return out
    updated = data.get("updated")
    try:
        updated_f = float(updated)
        out["updated"] = updated_f
        out["updated_iso"] = _iso(updated_f)
        out["age_seconds"] = round(max(0.0, moment - updated_f), 1)
    except (TypeError, ValueError):
        pass
    out["rev"] = data.get("rev")
    out["degraded"] = data.get("degraded")
    out["last_error"] = data.get("last_error")
    for section in ("intent", "vpn", "zapret", "tgwsproxy", "health", "net", "route_audit"):
        value = data.get(section)
        if isinstance(value, dict):
            out[section] = _scrub_obj(value)
    activity = data.get("activity")
    if isinstance(activity, list):
        out["activity_tail"] = _scrub_obj(activity[-12:])
    return out


def _collect_support_report(
    out_dir: Path,
    root: str | os.PathLike[str] | None,
    live: bool,
    runner: Runner | None,
) -> dict[str, Any]:
    support_runner = runner
    if support_runner is None:
        def support_runner(argv: list[str], timeout: float) -> Any:
            try:
                return subprocess.run(
                    list(argv),
                    capture_output=True,
                    text=True,
                    errors="replace",
                    timeout=min(float(timeout), 2.0),
                    check=False,
                    stdin=subprocess.DEVNULL,
                )
            except (OSError, subprocess.SubprocessError):
                return SimpleNamespace(returncode=1, stdout="", stderr="")
    try:
        report = support.build_report(root=root, live=live, runner=support_runner)
        report = _scrub_obj(report)
        _write_json(out_dir / "report.json", report)
        return {"ok": True, "state_status": (report.get("state") or {}).get("status")}
    except Exception as exc:  # noqa: BLE001
        error = f"{type(exc).__name__}: {exc}"
        _write_json(out_dir / "report.json", {"error": _scrub_text(error)})
        return {"ok": False, "error": error}


# --------------------------------------------------------------------------- #
# Сводка и манифест
# --------------------------------------------------------------------------- #
def _summary_text(
    manifest: Mapping[str, Any],
    system: Mapping[str, Any],
    agent: Mapping[str, Any],
    network: Mapping[str, Any],
    state: Mapping[str, Any],
    files_info: Mapping[str, Any],
    support_info: Mapping[str, Any],
) -> str:
    lines: list[str] = ["Профиль диагностики omavpn", "=" * 27]
    lines.append(f"Создан: {manifest.get('created_at', '')}")
    if manifest.get("label"):
        lines.append(f"Метка: {manifest['label']}")
    lines.append(
        "Версия: {} ({}; {}), kernel {}, uptime {} с".format(
            system.get("omavpn_version", ""),
            manifest.get("source", ""),
            system.get("core_file", ""),
            system.get("kernel", ""),
            system.get("uptime_seconds"),
        )
    )
    lines.append("")

    lines.append("Агент")
    lines.append("-" * 5)
    sock = agent.get("socket") or {}
    lines.append(
        "Сокет: {} | существует={} сокет={} возраст={} с".format(
            sock.get("path", ""), sock.get("exists"), sock.get("is_socket"),
            sock.get("age_seconds"),
        )
    )
    pids = agent.get("agent_pids") or []
    lines.append(f"Процессы omavpn-agent: {', '.join(map(str, pids)) if pids else 'не найдены'}")
    probes = agent.get("probes") or {}
    for name in ("jobs.list", "status.snapshot"):
        probe = probes.get(name) or {}
        if probe.get("ok"):
            lines.append(
                f"RPC {name}: ok (connect {probe.get('connect_ms')} мс, всего {probe.get('elapsed_ms')} мс)"
            )
        else:
            lines.append(
                f"RPC {name}: ошибка — {probe.get('error') or 'нет ответа'}"
            )
    ss_lines = agent.get("ss_agent_lines") or []
    listen = sum(1 for row in ss_lines if " LISTEN " in f" {row} ")
    estab = sum(1 for row in ss_lines if " ESTAB " in f" {row} ")
    lines.append(f"Соединения на сокет (ss): LISTEN={listen}, ESTAB={estab}")
    if agent.get("rpc_status_file"):
        lines.append(f"Живой статус по RPC: {agent['rpc_status_file']}")
    lines.append("")

    lines.append("Сеть")
    lines.append("-" * 4)
    defaults = network.get("default_routes_v4")
    if isinstance(defaults, list):
        if defaults:
            for route in defaults:
                if isinstance(route, Mapping):
                    lines.append(
                        "default v4: dev={} via={} metric={} src={}".format(
                            route.get("dev"), route.get("gateway"),
                            route.get("metric"), route.get("prefsrc") or route.get("src"),
                        )
                    )
        else:
            lines.append("default v4: нет маршрута")
    elif isinstance(defaults, str) and defaults.strip():
        lines.append("default v4: " + defaults.strip().replace("\n", " | "))
    else:
        lines.append("default v4: нет данных")
    links = network.get("links")
    if isinstance(links, list):
        for item in links:
            if not isinstance(item, Mapping):
                continue
            lines.append(
                "link {}: operstate={} flags={} mtu={}".format(
                    item.get("ifname"), item.get("operstate"),
                    ",".join(item.get("flags") or []), item.get("mtu"),
                )
            )
    elif isinstance(links, str) and links.strip():
        lines.append("links: " + _scrub_text(links.strip()[:1000]))
    lines.append(f"Таблица маршрутов (всего строк): {network.get('routes_all_count')}")
    net_state = state.get("net") if isinstance(state.get("net"), Mapping) else {}
    if net_state:
        lines.append(
            "state.net: iface={} key={} ssid={} strategy={} source={}".format(
                net_state.get("iface"), net_state.get("key"), net_state.get("ssid"),
                net_state.get("strategy"), net_state.get("source"),
            )
        )
    lines.append("")

    lines.append("VPN / обходы / здоровье (из state.json)")
    lines.append("-" * 37)
    vpn = state.get("vpn") if isinstance(state.get("vpn"), Mapping) else {}
    zapret = state.get("zapret") if isinstance(state.get("zapret"), Mapping) else {}
    health = state.get("health") if isinstance(state.get("health"), Mapping) else {}
    tgws = state.get("tgwsproxy") if isinstance(state.get("tgwsproxy"), Mapping) else {}
    lines.append(
        "vpn: state={} mode={} tun={} uptime={} last_error={}".format(
            vpn.get("state"), vpn.get("mode"), vpn.get("tun_iface"),
            vpn.get("uptime"), vpn.get("last_error") or "—",
        )
    )
    lines.append(
        "zapret: active={} service={} strategy={} iface={} testing={}".format(
            zapret.get("active"), zapret.get("service"), zapret.get("strategy"),
            zapret.get("iface"), zapret.get("testing"),
        )
    )
    lines.append(
        "health: level={} verdict={} stale={} summary={}".format(
            health.get("level"), health.get("verdict"), health.get("stale"),
            health.get("summary"),
        )
    )
    lines.append(
        "tgwsproxy: running={} listening={} working={} reachable={}".format(
            tgws.get("running"), tgws.get("listening"), tgws.get("working"),
            tgws.get("reachable"),
        )
    )
    lines.append(
        "state.json: present={} age={} с rev={} parse_error={}".format(
            state.get("present"), state.get("age_seconds"), state.get("rev"),
            state.get("parse_error") or "—",
        )
    )
    lines.append(
        "support report: ok={} state_status={} {}".format(
            support_info.get("ok"), support_info.get("state_status"),
            support_info.get("error") or "",
        ).strip()
    )
    activity = state.get("activity_tail") or []
    if activity:
        lines.append("")
        lines.append("Последние события activity")
        lines.append("-" * 24)
        for event in activity[-8:]:
            if isinstance(event, Mapping):
                lines.append(
                    f"{_iso(event.get('ts'))} [{event.get('kind')}] {_scrub_text(event.get('text'))}"
                )
    lines.append("")
    lines.append("Файлы и команды")
    lines.append("-" * 15)
    lines.append(
        "Файлов в профиле: {}, записей инвентаря: {}, команд: {}".format(
            manifest.get("file_count"), len(files_info.get("inventory") or []),
            manifest.get("command_count"),
        )
    )
    lines.append(f"Каталог профиля: {_short(manifest.get('directory'))}")
    if manifest.get("archive"):
        lines.append(f"Архив: {_short(manifest['archive'])}")
    lines.append("Секреты не читались; подписка, sub.json и конфиги ядра исключены.")
    return _scrub_text("\n".join(lines) + "\n")


def _manifest_files(bundle: Path) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for path in sorted(bundle.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        rel = path.relative_to(bundle).as_posix()
        if rel == "manifest.json":
            continue
        info = path.stat()
        result.append({
            "path": rel,
            "size": int(info.st_size),
            "sha256": _sha256_file(path),
        })
    return result


def _make_archive(bundle: Path, archive_path: Path) -> None:
    tmp_fd, tmp_name = tempfile.mkstemp(
        prefix=f".{archive_path.name}.tmp-", dir=str(archive_path.parent)
    )
    os.close(tmp_fd)
    tmp_path = Path(tmp_name)
    try:
        os.chmod(tmp_path, 0o600)
        with tarfile.open(tmp_path, "w:gz") as tar:
            tar.add(bundle, arcname=bundle.name)
        os.replace(tmp_path, archive_path)
        try:
            os.chmod(archive_path, 0o600)
        except OSError:
            pass
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _update_latest(parent: Path, name: str) -> None:
    latest = parent / "latest"
    try:
        if latest.exists() and not latest.is_symlink():
            return
        tmp = parent / f".latest.tmp-{os.getpid()}"
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        os.symlink(name, tmp)
        os.replace(tmp, latest)
    except OSError:
        pass


def _unique_dir(parent: Path, base: str) -> str:
    candidate = base
    n = 2
    while (parent / candidate).exists() or (parent / candidate).is_symlink():
        candidate = f"{base}-{n}"
        n += 1
    return candidate


# --------------------------------------------------------------------------- #
# Публичный API
# --------------------------------------------------------------------------- #
def capture(
    root: str | os.PathLike[str] | None = None,
    *,
    output: str | os.PathLike[str] | None = None,
    label: str = "",
    live: bool = False,
    archive: bool = True,
    link_latest: bool = True,
    now: float | None = None,
    runner: Runner | None = None,
    include_system: bool = True,
) -> dict[str, Any]:
    """Собрать профиль диагностики и вернуть манифест с путями.

    ``output`` — каталог профиля (не должен существовать); без него профиль
    кладётся в ``<state>/profiles/<UTC-время>[-метка]``. Ошибки отдельных
    сборщиков не роняют профиль: они попадают в ``errors`` манифеста/сводки,
    потому что цель — сохранить максимально полную картину.
    """
    moment = time.time() if now is None else float(now)
    clean_label = _UNSAFE_LABEL_RE.sub("-", str(label or "").strip()).strip("-._")
    clean_label = clean_label[:48]

    if output is not None:
        dest = Path(output).expanduser()
        if not dest.is_absolute():
            dest = Path.cwd() / dest
        if dest.exists() or dest.is_symlink():
            raise ProfileError(f"путь уже существует: {dest}")
        parent = dest.parent
        _ensure_dir(parent)
        name = dest.name
        archive_path = parent / f"{name}.tar.gz" if archive else None
        if archive_path is not None and (archive_path.exists() or archive_path.is_symlink()):
            raise ProfileError(f"архив уже существует: {archive_path}")
        update_latest = False
    else:
        parent = _ensure_dir(paths.state_dir(root) / PROFILES_SUBDIR)
        stamp = datetime.fromtimestamp(moment, tz=timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        base = f"{stamp}-{clean_label}" if clean_label else stamp
        name = _unique_dir(parent, base)
        dest = parent / name
        archive_path = parent / f"{name}.tar.gz" if archive else None
        update_latest = bool(link_latest)

    tmp_dir = Path(tempfile.mkdtemp(prefix=f".{name}.tmp-", dir=str(parent)))
    try:
        os.chmod(tmp_dir, 0o700)
        system = _collect_system(tmp_dir, moment)
        files_info = _collect_files(tmp_dir, root, moment)
        cmdlog = _CommandLog(tmp_dir, runner)
        agent = _collect_agent(
            tmp_dir, root, cmdlog, include_system, system.get("boot_time"),
        )
        network = _collect_network(tmp_dir, root, cmdlog, include_system)
        _collect_services(tmp_dir, cmdlog, include_system)
        cmdlog.write_index()
        support_info = _collect_support_report(tmp_dir, root, live, runner)
        state = _state_overview(root, moment)

        manifest: dict[str, Any] = {
            "schema": PROFILE_SCHEMA,
            "kind": KIND,
            "version": __version__,
            "created_at": _iso(moment),
            "created_local": datetime.fromtimestamp(moment).isoformat(),
            "label": clean_label,
            "source": system.get("source"),
            "root": _short(paths.root(root)),
            "hostname": system.get("hostname"),
            "live": bool(live),
            "read_only": True,
            "network_used": bool(live),
            "secrets_read": False,
            "include_system": bool(include_system),
            "command_count": len(cmdlog.index),
            "excluded": list(_EXCLUDED_EXPLANATION),
        }
        # Сводка пишется до manifest, чтобы её хеш тоже попал в манифест.
        # В file_count входят summary и сам manifest.
        manifest["file_count"] = sum(
            1 for item in tmp_dir.rglob("*") if item.is_file()
        ) + 2
        summary = _summary_text(
            manifest | {"directory": str(dest), "archive": str(archive_path) if archive_path else ""},
            system, agent, network, state, files_info, support_info,
        )
        _write_text(tmp_dir / "summary.txt", summary)
        files = _manifest_files(tmp_dir)
        manifest["files"] = files
        _write_json(tmp_dir / "manifest.json", manifest)
        os.replace(tmp_dir, dest)
    except Exception:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise

    archive_written = ""
    if archive_path is not None:
        _make_archive(dest, archive_path)
        archive_written = str(archive_path)
    if update_latest and output is None:
        _update_latest(parent, dest.name)

    result = dict(manifest)
    result["directory"] = str(dest)
    result["archive"] = archive_written
    result["latest"] = str(parent / "latest") if update_latest and output is None else ""
    return result


# --------------------------------------------------------------------------- #
# CLI (используется и bin/omavpn-profile, и `omavpnctl profile`)
# --------------------------------------------------------------------------- #
def add_cli_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "-o", "--output", default=None,
        help="каталог профиля (не должен существовать; по умолчанию "
             "<state>/profiles/<время>[-метка])",
    )
    parser.add_argument(
        "-l", "--label", default="",
        help="метка снимка, например before-wifi или ethernet-on",
    )
    parser.add_argument(
        "--live", action="store_true",
        help="добавить сетевые проверки отчёта поддержки (по умолчанию сеть не трогается)",
    )
    parser.add_argument(
        "--no-archive", action="store_true",
        help="не создавать .tar.gz рядом с каталогом профиля",
    )
    parser.add_argument(
        "--no-latest", action="store_true",
        help="не обновлять ссылку profiles/latest",
    )
    parser.add_argument(
        "--no-system", action="store_true",
        help="только файлы omavpn и опрос сокета, без ip/nmcli/journalctl/ps",
    )
    parser.add_argument(
        "--json", action="store_true",
        help="напечатать манифест профиля в JSON",
    )
    parser.add_argument(
        "-q", "--quiet", action="store_true",
        help="напечатать только путь к каталогу профиля",
    )


def run_cli(args: argparse.Namespace) -> int:
    try:
        result = capture(
            output=args.output,
            label=args.label,
            live=bool(args.live),
            archive=not bool(args.no_archive),
            link_latest=not bool(args.no_latest),
            include_system=not bool(args.no_system),
        )
    except ProfileError as exc:
        print(f"omavpn-profile: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"omavpn-profile: не удалось записать профиль: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.quiet:
        print(result["directory"])
        return 0
    print("Профиль диагностики сохранён:")
    print(f"  каталог: {result['directory']}")
    if result.get("archive"):
        print(f"  архив:   {result['archive']}")
    print(f"  файлов:  {result.get('file_count', 0)}")
    print(f"  сводка:  {Path(result['directory']) / 'summary.txt'}")
    if result.get("latest"):
        print(f"  latest:  {result['latest']}")
    return 0


def build_parser(prog: str = "omavpn-profile") -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog,
        description=(
            "Снять локальный профиль диагностики omavpn: состояние агента, "
            "сеть, маршруты, службы, журналы и логи без сетевых запросов и "
            "без чтения секретов."
        ),
    )
    add_cli_arguments(parser)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return run_cli(args)
