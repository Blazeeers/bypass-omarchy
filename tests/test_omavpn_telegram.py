"""bin/omavpn-telegram: установка клиента и подключение к мосту tg-ws.

Скрипт запускается в изолированном PATH: pacman/sudo/pkexec/setsid/ss и сам
Telegram — заглушки, которые пишут вызовы в лог. Настоящие пакеты и рабочий
Telegram на машине разработчика не трогаются.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "bin" / "omavpn-telegram"
BASH = shutil.which("bash") or "/bin/bash"
SECRET = "6ff4799e0fb673a7b33c3c0fba91021f"

TOOLS = ("bash", "sh", "python3", "awk", "sleep", "timeout", "cat", "chmod")


def _stub(path: Path, body: str) -> None:
    path.write_text(f"#!{BASH}\n{body}", encoding="utf-8")
    path.chmod(0o755)


def _stubbin(tmp: Path) -> Path:
    bindir = tmp / "stubbin"
    bindir.mkdir(exist_ok=True)
    for name in TOOLS:
        found = shutil.which(name)
        if found:
            (bindir / name).symlink_to(found)
    return bindir


def _conf(tmp: Path, port: int) -> Path:
    conf = tmp / "TgWsProxy" / "config.json"
    conf.parent.mkdir(parents=True, exist_ok=True)
    conf.write_text(
        json.dumps({"port": port, "host": "127.0.0.1", "secret": SECRET,
                    "cfproxy": True, "h2": True, "pool_size": 4}),
        encoding="utf-8",
    )
    return conf


def _run(tmp: Path, conf: Path | None, bindir: Path, *args: str,
         display: bool = True) -> tuple[subprocess.CompletedProcess[str], str]:
    log = tmp / "calls.log"
    env = {
        "PATH": str(bindir),
        "HOME": str(tmp / "home"),
        "OMAVPN_TGWS_CONF": str(conf) if conf else str(tmp / "нет.json"),
        "OMAVPN_TELEGRAM_PKG": "telegram-desktop",
        "OMAVPN_TELEGRAM_WAIT": "0",
    }
    if display:
        env["WAYLAND_DISPLAY"] = "wayland-test"
    proc = subprocess.run(
        [BASH, str(SCRIPT), *args], capture_output=True, text=True,
        env=env, timeout=30,
    )
    return proc, log.read_text(encoding="utf-8") if log.exists() else ""


def _install_stubs(tmp: Path, bindir: Path) -> None:
    """pacman/sudo/pkexec как в жизни: пакет ставится по sudo -n."""
    log = tmp / "calls.log"
    _stub(bindir / "pacman", (
        f'printf "pacman %s\\n" "$*" >>"{log}"\n'
        'case "$*" in\n'
        '  "-Q telegram-desktop") exit 1 ;;\n'
        '  "-Si telegram-desktop") exit 0 ;;\n'
        'esac\nexit 0\n'
    ))
    _stub(bindir / "sudo", (
        f'printf "sudo %s\\n" "$*" >>"{log}"\n'
        'case "$*" in\n'
        '  *"pacman -S"*)\n'
        f'    printf "#!/bin/sh\\nexit 0\\n" >"{bindir}/Telegram"\n'
        f'    chmod 0755 "{bindir}/Telegram"\n'
        '    exit 0 ;;\n'
        'esac\nexit 1\n'
    ))
    _stub(bindir / "pkexec", f'printf "pkexec %s\\n" "$*" >>"{log}"\nexit 1\n')
    _stub(bindir / "ss", f'printf "ss %s\\n" "$*" >>"{log}"\nexit 1\n')
    # setsid -f <клиент> <ссылка>: заглушка пишет вызов и запускает клиента.
    _stub(bindir / "setsid", (
        f'printf "setsid %s\\n" "$*" >>"{log}"\n'
        'shift\n'
        'exec "$@"\n'
    ))


def _telegram_stub(bindir: Path, tmp: Path) -> None:
    log = tmp / "calls.log"
    _stub(bindir / "Telegram", f'printf "Telegram %s\\n" "$*" >>"{log}"\nexit 0\n')


def _listener() -> socket.socket:
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    return srv


def test_check_reports_missing_client_and_bridge(tmp_path):
    bindir = _stubbin(tmp_path)
    proc, log = _run(tmp_path, None, bindir, "--check")

    assert proc.returncode == 1
    assert "Telegram Desktop не установлен" in proc.stdout
    assert "нет конфига моста" in proc.stdout
    assert "sudo" not in log and "pacman -S" not in log


def test_installs_package_and_opens_proxy_link(tmp_path):
    bindir = _stubbin(tmp_path)
    _install_stubs(tmp_path, bindir)
    srv = _listener()
    port = srv.getsockname()[1]
    conf = _conf(tmp_path, port)
    try:
        proc, log = _run(tmp_path, conf, bindir)
    finally:
        srv.close()

    assert proc.returncode == 0, proc.stderr
    assert "pacman -S --needed --noconfirm telegram-desktop" in log
    assert "Telegram tg://proxy?server=127.0.0.1" in log
    assert f"port={port}&secret=dd{SECRET}" in log
    # Секрет не печатается: его достаточно в конфиге и в argv клиента.
    assert SECRET not in proc.stdout
    assert SECRET not in proc.stderr


def test_no_install_does_not_ask_for_root(tmp_path):
    bindir = _stubbin(tmp_path)
    _install_stubs(tmp_path, bindir)
    proc, log = _run(tmp_path, None, bindir, "--no-install")

    assert proc.returncode == 1
    assert "sudo" not in log
    assert "не установлен" in proc.stdout


def test_no_open_leaves_client_alone(tmp_path):
    bindir = _stubbin(tmp_path)
    _install_stubs(tmp_path, bindir)
    _telegram_stub(bindir, tmp_path)
    srv = _listener()
    port = srv.getsockname()[1]
    conf = _conf(tmp_path, port)
    try:
        proc, log = _run(tmp_path, conf, bindir, "--no-open")
    finally:
        srv.close()

    assert proc.returncode == 0
    assert "готов к подключению" in proc.stdout
    assert "Telegram " not in log


def test_without_graphical_session_does_not_launch(tmp_path):
    bindir = _stubbin(tmp_path)
    _install_stubs(tmp_path, bindir)
    _telegram_stub(bindir, tmp_path)
    srv = _listener()
    port = srv.getsockname()[1]
    conf = _conf(tmp_path, port)
    try:
        proc, log = _run(tmp_path, conf, bindir, display=False)
    finally:
        srv.close()

    assert proc.returncode == 0
    assert "нет графической сессии" in proc.stdout
    assert "Telegram " not in log


def test_bridge_not_listening_is_reported(tmp_path):
    bindir = _stubbin(tmp_path)
    _install_stubs(tmp_path, bindir)
    _telegram_stub(bindir, tmp_path)
    srv = _listener()
    port = srv.getsockname()[1]
    srv.close()  # порт закрыт: мост «не слушает»
    conf = _conf(tmp_path, port)

    proc, log = _run(tmp_path, conf, bindir)

    assert proc.returncode == 1
    assert "мост не слушает" in proc.stdout
    assert "Telegram " not in log
