"""Guard на zapret2-машине: перебор берётся у zapret2, legacy не мешает.

Поколения не смешиваются: «идёт перебор» — это zapret2-strategy.service
(active/activating) или занятый /run/zapret2-strategy.lock; legacy
zapret-autotune.service и его probe.json при установленном zapret2 не читаются.
"""

import os
from pathlib import Path
import subprocess

GUARD = Path(__file__).resolve().parents[1] / "bin" / "omavpn-guard"


def _env(home: Path, **extra: str) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key != "OMAVPN_ROOT"} | {
        "HOME": str(home),
    }
    env.update(extra)
    return env


def _definitions() -> str:
    definitions, marker, _ = GUARD.read_text().partition("# --- точка входа")
    assert marker
    return definitions


def _harness(tmp_path: Path, body: str, *, zapret2: bool = True):
    z2 = tmp_path / "opt-zapret2"
    if zapret2:
        z2.mkdir(exist_ok=True)
    elif z2.exists():
        z2.rmdir()
    lock = tmp_path / "strategy.lock"
    harness = tmp_path / "guard-harness"
    harness.write_text(_definitions() + body)
    env = _env(tmp_path, ZAPRET2_DIR_OVERRIDE=str(z2),
               OMAVPN_ZAPRET2_LOCK=str(lock))
    return harness, env, lock


def _run(harness: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["bash", str(harness)], capture_output=True, text=True,
                          env=env, timeout=10)


def test_guard_testing_uses_zapret2_unit_and_ignores_legacy(tmp_path):
    """zapret2-strategy activating → «идёт перебор», даже если legacy молчит."""
    harness, env, _lock = _harness(tmp_path, '''
AUTOTUNE_DIR="$HOME/autotune"; mkdir -p "$AUTOTUNE_DIR"
printf '{"active":true}' > "$AUTOTUNE_DIR/probe.json"
systemctl() {
    case "$*" in
        "is-active zapret2-strategy.service") echo "activating"; return 3 ;;
    esac
    return 1
}
if autotune_testing; then echo testing; else echo idle; fi
if autotune_running; then echo running; else echo stopped; fi
''')
    done = _run(harness, env)
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.split() == ["testing", "running"], done.stdout


def test_guard_ignores_legacy_autotune_when_zapret2_present(tmp_path):
    """legacy zapret-autotune активен и probe свежий — при zapret2 это не перебор."""
    harness, env, _lock = _harness(tmp_path, '''
AUTOTUNE_DIR="$HOME/autotune"; mkdir -p "$AUTOTUNE_DIR"
printf '{"active":true}' > "$AUTOTUNE_DIR/probe.json"
systemctl() {
    case "$*" in
        *"zapret-autotune.service"*) return 0 ;;
        "is-active zapret2-strategy.service") echo "inactive"; return 3 ;;
    esac
    return 1
}
if autotune_testing; then echo testing; else echo idle; fi
''')
    done = _run(harness, env)
    assert done.returncode == 0
    assert done.stdout.strip() == "idle", done.stdout


def test_guard_detects_zapret2_scan_by_flock(tmp_path):
    """Type=oneshot в переборе не active — ловим по занятому flock."""
    harness, env, lock = _harness(tmp_path, '''
systemctl() { echo inactive; return 3; }
if autotune_testing; then echo testing; else echo idle; fi
if zapret2_scanning; then echo scanning; else echo free; fi
''')
    done = _run(harness, env)
    assert done.stdout.split() == ["idle", "free"], done.stdout
    done = subprocess.run(["flock", str(lock), "bash", str(harness)],
                          capture_output=True, text=True, env=env, timeout=10)
    assert done.stdout.split() == ["testing", "scanning"], done.stdout


def test_guard_legacy_without_zapret2_still_uses_legacy_autotune(tmp_path):
    """Машина без zapret2: прежний legacy-автотюн работает как раньше."""
    harness, env, _lock = _harness(tmp_path, '''
AUTOTUNE_DIR="$HOME/autotune"; mkdir -p "$AUTOTUNE_DIR"
printf '%s' '{"active":true}' > "$AUTOTUNE_DIR/probe.json"
systemctl() {
    case "$*" in
        *"zapret-autotune.service"*) return 0 ;;
    esac
    return 1
}
if autotune_testing; then echo testing; else echo idle; fi
''', zapret2=False)
    done = _run(harness, env)
    assert done.returncode == 0
    assert done.stdout.strip() == "testing", done.stdout


def test_guard_zapret2_mode_lastscan_and_rescan_request(tmp_path):
    """autotune_mode/autotune_lastscan читают сводку zapret2; запрос — свой файл."""
    status = tmp_path / "zapret2-strategy"
    status.write_text(
        "#!/bin/sh\n"
        "[ \"$1\" = status ] && printf 'wlan0 wifi-Lab ok 1800000100\\n'\n",
        encoding="utf-8")
    status.chmod(0o755)
    harness, env, _lock = _harness(tmp_path, '''
echo "mode=$(autotune_mode)"
echo "last=$(autotune_lastscan)"
systemctl() { return 1; }
request_rescan
''')
    env["ZAPRET2_STRATEGY_BIN"] = str(status)
    done = _run(harness, env)
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.split() == ["mode=ok", "last=1800000100"], done.stdout
    assert (tmp_path / ".cache/omavpn/zapret2-rescan.request").exists()
    assert not (tmp_path / ".cache/zapret-autotune/rescan.request").exists()
    log = (tmp_path / ".local/state/omavpn-guard/guard.log").read_text()
    assert "запросил перебор стратегий zapret2" in log


def test_guard_zapret2_mode_no_strategy_or_no_record(tmp_path):
    for index, line in enumerate(("wlan0 wifi-Lab no-strategy 1800000100",
                                  "wlan0 wifi-Lab")):
        status = tmp_path / f"zapret2-strategy-{index}"
        status.write_text(f"#!/bin/sh\nprintf '%s\\n' '{line}'\n", encoding="utf-8")
        status.chmod(0o755)
        harness, env, _lock = _harness(tmp_path, '''
echo "mode=$(autotune_mode)"
echo "last=$(autotune_lastscan)"
''')
        env["ZAPRET2_STRATEGY_BIN"] = str(status)
        done = _run(harness, env)
        if index == 0:
            assert done.stdout.split() == ["mode=no-strategy", "last=1800000100"], done.stdout
        else:
            assert done.stdout.split() == ["mode=unknown", "last=0"], done.stdout


def test_guard_cmd_check_skips_while_zapret2_scans(tmp_path):
    """cmd_check пропускает проверку при переборе zapret2; legacy не считается."""
    harness, env, _lock = _harness(tmp_path, '''
system_updating() { return 1; }
net_key() { echo network-a; }
intent_update() { echo on; }
systemctl() {
    case "$*" in
        "is-active zapret2-strategy.service") echo "activating"; return 3 ;;
    esac
    return 1
}
caps_state() { echo ok; }
vpn_alive() { return 0; }
vpn_restart() { touch "$HOME/vpn_restart"; }
vpn_up() { touch "$HOME/vpn_up"; }
heal() { touch "$HOME/heal"; return 0; }
broken_services_quiet() { echo youtube; }
cmd_check
''')
    done = _run(harness, env)
    assert done.returncode == 0
    log = (tmp_path / ".local/state/omavpn-guard/guard.log").read_text()
    assert "идёт перебор стратегий zapret — проверку пропускаю" in log
    assert not (tmp_path / "heal").exists()
    assert not (tmp_path / "vpn_restart").exists()


def test_guard_cmd_check_ignores_legacy_autotune_when_zapret2_present(tmp_path):
    """legacy-автотюн активен, перебора zapret2 нет → cmd_check работает."""
    harness, env, _lock = _harness(tmp_path, '''
system_updating() { return 1; }
net_key() { echo network-a; }
intent_update() { echo on; }
systemctl() {
    case "$*" in
        *"zapret-autotune.service"*) return 0 ;;
        "is-active zapret2-strategy.service") echo "inactive"; return 3 ;;
    esac
    return 1
}
caps_state() { echo ok; }
yt_stale_direct() { return 1; }
vpn_consistent() { return 0; }
vpn_alive() { return 0; }
tgws_churn_fix() { :; }
yt_maybe_return() { :; }
broken_services_quiet() { :; }
path_now() { echo proxy; }
autotune_mode() { echo ok; }
vpn_mode() { echo tun; }
cmd_check
''')
    done = _run(harness, env)
    assert done.returncode == 0, done.stdout + done.stderr
    log = (tmp_path / ".local/state/omavpn-guard/guard.log").read_text()
    assert "идёт перебор стратегий zapret" not in log
    assert "всё в порядке" in log
