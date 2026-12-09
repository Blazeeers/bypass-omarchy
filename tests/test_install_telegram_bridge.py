"""install.sh, шаг install_telegram: под-установщик моста зовётся со скрытой ссылкой.

Функция ``install_telegram`` извлекается из установщика текстом (как
``ask_subscription`` в test_install_subscription_prompt.py) и запускается в
песочнице: PATH — только заглушки, ``tgwsproxy/install.sh`` — подставной
скрипт, который пишет в лог, с какой переменной его позвали. Настоящий мост,
сеть и pacman не участвуют.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
INSTALL = REPO_ROOT / "install.sh"
BASH = shutil.which("bash") or "/bin/bash"


def _block() -> str:
    text = INSTALL.read_text(encoding="utf-8")
    begin = text.index("install_telegram() {")
    end = text.index("\ninstall_telegram\n", begin)
    return text[begin:end]


def _sandbox(tmp: Path, bridge_body: str) -> tuple[Path, Path]:
    stubbin = tmp / "stubbin"
    stubbin.mkdir()
    for tool in ("bash", "sh"):
        found = shutil.which(tool)
        if found:
            (stubbin / tool).symlink_to(found)

    local_bin = tmp / "local-bin"
    local_bin.mkdir()
    log = tmp / "calls.log"

    telegram = local_bin / "omavpn-telegram"
    telegram.write_text(
        f'#!{BASH}\nprintf "TELEGRAM %s\\n" "$*" >>"{log}"\nexit 0\n',
        encoding="utf-8",
    )
    telegram.chmod(0o755)

    here = tmp / "repo"
    (here / "tgwsproxy").mkdir(parents=True)
    bridge = here / "tgwsproxy" / "install.sh"
    bridge.write_text(bridge_body, encoding="utf-8")

    body = (
        "set -euo pipefail\n"
        "INSTALL_TELEGRAM=1\n"
        f'LOCAL_BIN="{local_bin}"\n'
        f'HERE="{here}"\n'
        'TELEGRAM_NOTE=""\n'
        "say() { printf 'SAY %s\\n' \"$*\"; }\n"
        + _block()
        + '\ninstall_telegram\nprintf "NOTE=%s\\n" "$TELEGRAM_NOTE"\n'
    )
    script = tmp / "script.sh"
    script.write_text(body, encoding="utf-8")
    return script, log


def _run(tmp: Path, bridge_body: str) -> tuple[subprocess.CompletedProcess[str], str]:
    script, log = _sandbox(tmp, bridge_body)
    env = {
        "PATH": str(tmp / "stubbin"),
        "HOME": str(tmp / "home"),
        "LANG": "C.UTF-8",
    }
    done = subprocess.run(
        [BASH, str(script)], capture_output=True, text=True, env=env,
        timeout=30, stdin=subprocess.DEVNULL,
    )
    return done, (log.read_text(encoding="utf-8") if log.exists() else "")


def test_bridge_is_called_with_show_link_zero(tmp_path):
    done, log = _run(
        tmp_path,
        f'#!{BASH}\nprintf "BRIDGE SHOW=%s\\n" "${{TGWSPROXY_SHOW_LINK:-unset}}" >"{tmp_path}/bridge.log"\n',
    )

    assert done.returncode == 0, done.stderr
    bridge_log = (tmp_path / "bridge.log").read_text(encoding="utf-8")
    assert "SHOW=0" in bridge_log
    assert "NOTE=telegram: прокси готов" in done.stdout


def test_bridge_failure_is_reported(tmp_path):
    done, log = _run(
        tmp_path,
        f'#!{BASH}\necho "ОШИБКА: нет сети" >&2\nexit 1\n',
    )

    assert done.returncode == 0, done.stderr
    assert "ОШИБКА: нет сети" in done.stderr
    assert "NOTE=telegram: мост tg-ws не установился" in done.stdout
    assert "TELEGRAM" not in log
