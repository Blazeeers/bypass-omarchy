"""Скрипты zapret: синтаксис bash и версионный слой zapret1/zapret2."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ZDIR = Path(__file__).resolve().parents[1] / "zapret"
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(BASH is None, reason="bash недоступен")


def _scripts() -> list[Path]:
    items = [p for p in ZDIR.glob("*.sh")]
    autotune = ZDIR / "zapret-autotune"
    if autotune.is_file():
        items.append(autotune)
    return sorted(items)


@pytest.mark.parametrize("script", _scripts(), ids=lambda p: p.name)
def test_bash_syntax(script: Path):
    done = subprocess.run([BASH, "-n", str(script)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def _source_env(version: str) -> str:
    code = (
        'set -euo pipefail; '
        f'ZAPRET_FORCE_VERSION={version}; '
        f'. "{ZDIR / "zapret-env.sh"}"; '
        'printf "%s|%s|%s|%s|%s" '
        '"$ZAPRET_VERSION" "$ZAPRET_DIR" "$ZAPRET_SERVICE" '
        '"$ZAPRET_OPT_VAR" "$NFQWS_BIN"'
    )
    done = subprocess.run([BASH, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def test_env_picks_zapret2():
    ver, zdir, service, opt_var, binary = _source_env("2").split("|")
    assert ver == "2"
    assert zdir == "/opt/zapret2"
    assert service == "zapret2.service"
    assert opt_var == "NFQWS2_OPT"
    assert binary == "nfqws2"


def test_env_picks_zapret1():
    ver, zdir, service, opt_var, binary = _source_env("1").split("|")
    assert ver == "1"
    assert zdir == "/opt/zapret"
    assert service == "zapret.service"
    assert opt_var == "NFQWS_OPT"
    assert binary == "nfqws"
