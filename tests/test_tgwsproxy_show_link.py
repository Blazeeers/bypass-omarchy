"""tgwsproxy/install.sh: печать ссылки с секретом управляется TGWSPROXY_SHOW_LINK.

Скрипт лезет в сеть и pacman, поэтому целиком его не запустить. Из исходника
извлекаются только объявление выключателя с нормализацией, функция
``print_link`` и блок, где она вызывается: тест проверяет именно то, что
выполнится на машине, но с подставными ``say`` и ``read_conf`` — без сети,
порта и рабочего конфига.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
TGWSPROXY = REPO_ROOT / "tgwsproxy" / "install.sh"
BASH = shutil.which("bash") or "/bin/bash"
SECRET = "6ff4799e0fb673a7b33c3c0fba91021f"


def _pieces() -> str:
    text = TGWSPROXY.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)

    def find(pred, what: str) -> int:
        for n, line in enumerate(lines):
            if pred(line):
                return n
        pytest.fail(f"tgwsproxy/install.sh: не найден маркер «{what}»")

    show_start = find(lambda line: line.startswith("SHOW_LINK="), "SHOW_LINK=")
    esac = find(lambda line: line.strip() == "esac", "esac нормализации SHOW_LINK")
    if esac < show_start:
        pytest.fail("tgwsproxy/install.sh: case нормализации идёт раньше SHOW_LINK=")
    show = "".join(lines[show_start:esac + 1])

    fn_start = find(lambda line: line.startswith("print_link() {"), "print_link()")
    fn_end = next(
        (n for n in range(fn_start, len(lines)) if lines[n].strip() == "}"), None,
    )
    if fn_end is None:
        pytest.fail("tgwsproxy/install.sh: не найден конец функции print_link")
    fn = "".join(lines[fn_start:fn_end + 1])

    block_start = find(
        lambda line: line.startswith("# Конфиг мог появиться"), "блок вызова print_link",
    )
    block_end = next(
        (n for n in range(block_start, len(lines))
         if lines[n].startswith('if [ -n "$ASSET" ]; then')),
        None,
    )
    if block_end is None:
        pytest.fail("tgwsproxy/install.sh: не найден конец блока вызова print_link")
    block = "".join(lines[block_start:block_end])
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


@pytest.mark.parametrize("value", ["0", "false", "NO", "off"])
def test_show_link_off_values_hide_the_secret(tmp_path, value):
    done = _run(tmp_path, TGWSPROXY_SHOW_LINK=value)

    assert done.returncode == 0, done.stderr
    assert "tg://" not in done.stdout
    assert SECRET not in done.stdout
    assert "Ссылка для Telegram не печатается" in done.stdout
    assert "панели «Обходы» → Telegram" in done.stdout
