"""tgwsproxy/install.sh: печать ссылки с секретом управляется TGWSPROXY_SHOW_LINK.

Скрипт лезет в сеть и pacman, поэтому целиком его не запустить. Из исходника
извлекаются только объявление переменной, функция ``print_link`` и блок, где
она вызывается: тест проверяет именно то, что выполнится на машине, но с
подставными ``say`` и ``read_conf`` — без сети, порта и рабочего конфига.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TGWSPROXY = REPO_ROOT / "tgwsproxy" / "install.sh"
BASH = shutil.which("bash") or "/bin/bash"
SECRET = "6ff4799e0fb673a7b33c3c0fba91021f"


def _pieces() -> str:
    text = TGWSPROXY.read_text(encoding="utf-8")
    show = next(line for line in text.splitlines() if line.startswith("SHOW_LINK="))
    fn_start = text.index("print_link() {")
    fn_end = text.index("\n}\n", fn_start) + 3
    fn = text[fn_start:fn_end]
    block_start = text.index("# Конфиг мог появиться при первом запуске")
    block_end = text.index('\nif [ -n "$ASSET" ]; then', block_start)
    block = text[block_start:block_end]
    return f"{show}\n\n{fn}\n{block}"


def _run(tmp: Path, **extra: str) -> subprocess.CompletedProcess[str]:
    conf = tmp / "config.json"
    conf.write_text("{}", encoding="utf-8")
    body = (
        "set -euo pipefail\n"
        "say() { printf 'SAY %s\\n' \"$*\"; }\n"
        f"CONF=\"{conf}\"\nFAKE_SECRET=\"{SECRET}\"\n"
        "PORT=1443\nHOST=127.0.0.1\n"
        "read_conf() {\n"
        "  case \"$1\" in\n"
        "    secret) printf '%s\\n' \"$FAKE_SECRET\" ;;\n"
        "    port) printf '%s\\n' 1443 ;;\n"
        "    host) printf '%s\\n' 127.0.0.1 ;;\n"
        "    *) printf '%s\\n' \"$2\" ;;\n"
        "  esac\n"
        "}\n"
        + _pieces()
    )
    path = tmp / "script.sh"
    path.write_text(body, encoding="utf-8")
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp), "LANG": "C.UTF-8"}
    env.update(extra)
    return subprocess.run(
        [BASH, str(path)], capture_output=True, text=True, env=env,
        timeout=30, stdin=subprocess.DEVNULL,
    )


def _link() -> str:
    return f"tg://proxy?server=127.0.0.1&port=1443&secret=dd{SECRET}"


def test_link_is_printed_by_default(tmp_path):
    done = _run(tmp_path)

    assert done.returncode == 0, done.stderr
    assert _link() in done.stdout


def test_link_is_printed_with_show_link_one(tmp_path):
    done = _run(tmp_path, TGWSPROXY_SHOW_LINK="1")

    assert done.returncode == 0, done.stderr
    assert _link() in done.stdout


def test_show_link_zero_hides_the_secret(tmp_path):
    done = _run(tmp_path, TGWSPROXY_SHOW_LINK="0")

    assert done.returncode == 0, done.stderr
    assert "tg://" not in done.stdout
    assert SECRET not in done.stdout
    assert "панели «Обходы» → Telegram" in done.stdout
