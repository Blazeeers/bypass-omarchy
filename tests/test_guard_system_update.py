"""Guard пропускает проверку и лечение во время обновления системы.

Инцидент 01.01.2027: omarchy update качал 1.3 ГБ пакетов, а guard в это время
лечил и перезапускал движок/TUN — закачка рвалась на «Connection reset by
peer». Пока виден pacman/paru/yay/omarchy-update или свежий db.lck, guard не
должен ни лечить, ни копить неудачи.
"""

import os
from pathlib import Path
import shutil
import subprocess

import pytest


GUARD = Path(__file__).resolve().parents[1] / "bin" / "omavpn-guard"


def _env(home: Path, **extra: str) -> dict[str, str]:
    """Окружение guard-харнесса с заданным HOME (как в test_youtube_guard)."""
    env = {key: value for key, value in os.environ.items() if key != "OMAVPN_ROOT"} | {
        "HOME": str(home),
    }
    env.update(extra)
    return env


def _definitions() -> str:
    definitions, marker, _ = GUARD.read_text().partition("# --- точка входа")
    assert marker
    return definitions


@pytest.mark.skipif(not shutil.which("jq"), reason="guard requires jq")
@pytest.mark.parametrize("proc", ["pacman", "paru", "yay", "omarchy-update"])
def test_guard_skips_check_while_system_updates(tmp_path, proc):
    """Во время обновления — только строка в лог и код 0, без лечения и паузы."""
    harness = tmp_path / "guard-harness"
    harness.write_text(_definitions() + f'''
pgrep() {{
    case "$*" in
        *"{proc}"*) return 0 ;;
    esac
    return 1
}}
net_key() {{ echo network-a; }}
intent_update() {{ echo on; }}
autotune_testing() {{ return 1; }}
caps_state() {{ echo ok; }}
vpn_alive() {{ return 0; }}
vpn_restart() {{ touch "$HOME/vpn_restart"; }}
vpn_up() {{ touch "$HOME/vpn_up"; }}
heal() {{ touch "$HOME/heal"; return 0; }}
tgws_churn_fix() {{ touch "$HOME/churn"; }}
yt_maybe_return() {{ touch "$HOME/yt_return"; }}
broken_services_quiet() {{ echo youtube; }}
cmd_check
''')
    done = subprocess.run(["bash", str(harness)], capture_output=True, text=True,
                          env=_env(tmp_path, OMAVPN_PACMAN_LOCK=str(tmp_path / "no.lck")),
                          timeout=10)
    assert done.returncode == 0, done.stdout + done.stderr
    state = tmp_path / ".local" / "state" / "omavpn-guard"
    log = (state / "guard.log").read_text()
    assert "идёт обновление системы — проверку пропускаю" in log
    assert proc in log
    for name in ("vpn_restart", "vpn_up", "heal", "churn", "yt_return"):
        assert not (tmp_path / name).exists(), name
    assert not (state / "fail_streak").exists(), "пропуск не должен считаться неудачей"


@pytest.mark.skipif(not shutil.which("jq"), reason="guard requires jq")
@pytest.mark.parametrize("age,expected", [
    (60, "db.lck"),
    (21600 + 60, ""),
])
def test_guard_db_lock_counts_only_when_fresh(tmp_path, age, expected):
    """Свежий db.lck — признак обновления; осиротевший (старый) не запирает guard."""
    lock = tmp_path / "db.lck"
    lock.write_text("")
    base = 1_700_000_000
    os.utime(lock, (base, base))
    harness = tmp_path / "guard-harness"
    harness.write_text(_definitions() + f'''
pgrep() {{ return 1; }}
now() {{ echo $(( {base} + {age} )); }}
system_updating
''')
    done = subprocess.run(["bash", str(harness)], capture_output=True, text=True,
                          env=_env(tmp_path, OMAVPN_PACMAN_LOCK=str(lock)), timeout=10)
    assert done.stdout.strip() == expected
    assert done.returncode == (0 if expected else 1)
