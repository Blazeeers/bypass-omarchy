"""install.sh: вопрос о подписке спрашивается только когда можно и нужно.

Функция ``ask_subscription`` извлекается из установщика текстом и запускается
в песочнице с заглушкой ``omavpn``: тест видит, звали ли скрытый ввод, но не
трогает настоящий терминал и рабочий конфиг.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
INSTALL = REPO_ROOT / "install.sh"
BASH = shutil.which("bash") or "/bin/bash"


def _ask_block() -> str:
    text = INSTALL.read_text(encoding="utf-8")
    begin = text.index("ask_subscription() {")
    end = text.index('\nif [ ! -s "$SUB_FILE" ]; then', begin)
    return text[begin:end]


def _script(tmp: Path) -> tuple[Path, Path]:
    stub = tmp / "stub"
    stub.mkdir()
    log = tmp / "calls.log"
    omavpn = stub / "omavpn"
    omavpn.write_text(
        f'#!/bin/sh\nprintf "OMAVPN-CALL %s\\n" "$*" >>"{log}"\nexit 0\n',
        encoding="utf-8",
    )
    omavpn.chmod(0o755)
    body = (
        "set -euo pipefail\n"
        f'LOCAL_BIN="{stub}"\n'
        f'SUB_FILE="{tmp}/subscription"\n'
        "say() { :; }\n"
        'warn() { echo "WARN: $*"; }\n'
        + _ask_block()
        + "\nif ask_subscription; then echo RC=0; else echo RC=1; fi\n"
    )
    path = tmp / "script.sh"
    path.write_text(body, encoding="utf-8")
    return path, log


def _env(tmp: Path, **extra: str) -> dict[str, str]:
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp), "LANG": "C.UTF-8"}
    env.update(extra)
    return env


def _run(tmp: Path, **extra: str) -> tuple[subprocess.CompletedProcess[str], str]:
    path, log = _script(tmp)
    done = subprocess.run(
        [BASH, str(path)], capture_output=True, text=True,
        env=_env(tmp, **extra), timeout=30, stdin=subprocess.DEVNULL,
    )
    return done, (log.read_text(encoding="utf-8") if log.exists() else "")


def test_existing_subscription_is_not_asked(tmp_path):
    (tmp_path / "subscription").write_text("https://sub.example.com/x\n", encoding="utf-8")
    done, log = _run(tmp_path)

    assert done.returncode == 0, done.stderr
    assert "RC=0" in done.stdout
    assert log == ""


def test_env_url_is_not_asked(tmp_path):
    done, log = _run(tmp_path, OMAVPN_SUB_URL="https://sub.example.com/x")

    assert "RC=0" in done.stdout
    assert log == ""


def test_no_prompt_disables_the_question(tmp_path):
    done, log = _run(tmp_path, OMAVPN_NO_PROMPT="1")

    assert "RC=1" in done.stdout
    assert log == ""


@pytest.mark.skipif(not shutil.which("script"), reason="нет script(1) для pty")
def test_asks_on_a_terminal(tmp_path):
    path, log = _script(tmp_path)
    done = subprocess.run(
        ["script", "-qec", f"{BASH} {path}", "/dev/null"],
        capture_output=True, text=True,
        env=_env(tmp_path), timeout=30,
    )

    assert done.returncode == 0, done.stderr
    assert "RC=0" in done.stdout
    assert "OMAVPN-CALL subscription ask" in log.read_text(encoding="utf-8")
