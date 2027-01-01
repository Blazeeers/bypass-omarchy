import os
from pathlib import Path
import shutil
import subprocess

import pytest


GUARD = Path(__file__).resolve().parents[1] / "bin" / "omavpn-guard"


def _env(home: Path) -> dict[str, str]:
    """Окружение guard-харнесса с заданным HOME.

    Autouse-фикстура ``sandbox`` выставляет ``OMAVPN_ROOT``; эти тесты готовят
    файлы в своём ``HOME`` и проверяют именно его, поэтому песочницу корня
    убираем — иначе guard читал бы ``OMAVPN_ROOT`` вместо ``HOME``.
    """
    return {key: value for key, value in os.environ.items() if key != "OMAVPN_ROOT"} | {
        "HOME": str(home),
    }


@pytest.mark.skipif(not shutil.which("jq"), reason="guard requires jq")
@pytest.mark.parametrize("session,runtime,expected", [
    ("on", '{"running":false,"last_error":""}', "on"),
    ("off", '{"running":false,"last_error":"старая ошибка"}', "off"),
])
def test_intent_read_prefers_session_over_transient_state(
        tmp_path, session, runtime, expected):
    """Сессия — воля пользователя; running=false во время restart не off."""
    home = tmp_path / "home"
    state = home / ".local" / "state" / "omavpn"
    state.mkdir(parents=True)
    (state / "liveness-session.json").write_text(f'{{"state":"{session}"}}')
    (state / "state.json").write_text(runtime)

    definitions, marker, _ = GUARD.read_text().partition("# --- точка входа")
    assert marker
    harness = tmp_path / "guard-harness"
    harness.write_text(definitions + '''
vpn_alive() { return 1; }
intent_read
''')
    done = subprocess.run(["bash", str(harness)], capture_output=True, text=True,
                          env=_env(home), timeout=10)
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.strip() == expected


@pytest.mark.skipif(not shutil.which("jq"), reason="guard requires jq")
@pytest.mark.parametrize("second_network,second_ok,expected", [
    ("network-a", True, "network-a"),
    ("network-b", True, None),
    ("network-a", False, None),
])
def test_guard_returns_to_direct_only_after_two_fresh_probes(
        tmp_path, second_network, second_ok, expected):
    home = tmp_path / "home"
    bin_dir = home / ".local/bin"
    bin_dir.mkdir(parents=True)
    cli = bin_dir / "omavpn"
    cli.write_text(f"""#!/bin/sh
case "$*" in
  '--json route list') echo '{{"youtube_confirmed":false,"overrides":[]}}' ;;
  '--json youtube check')
    if [ ! -e "$HOME/first-probe" ]; then
      touch "$HOME/first-probe"
      echo '{{"direct_ok":true,"probed":true,"network":"network-a"}}'
    else
      touch "$HOME/second-probe"
      echo '{{"direct_ok":{str(second_ok).lower()},"probed":true,"network":"{second_network}"}}'
    fi ;;
  '--json youtube direct '*)
    shift 3
    while [ "$#" -gt 1 ]; do
      if [ "$1" = --confirmed-network ]; then printf '%s' "$2" > "$HOME/confirmed"; fi
      shift
    done
    echo '{{"changed":true}}' ;;
  *) exit 99 ;;
esac
""")
    cli.chmod(0o755)
    definitions, marker, _ = GUARD.read_text().partition("# --- точка входа")
    assert marker
    harness = tmp_path / "guard-harness"
    harness.write_text(definitions + '''
sleep() { :; }
vpn_alive() { return 1; }
yt_maybe_return
''')
    done = subprocess.run(["bash", str(harness)], capture_output=True, text=True,
                          env=_env(home), timeout=10)
    assert done.returncode == 0, done.stdout + done.stderr
    assert (home / "second-probe").exists(), "cached first result must not count twice"
    confirmed = home / "confirmed"
    assert (confirmed.read_text() if confirmed.exists() else None) == expected


@pytest.mark.skipif(not shutil.which("jq"), reason="guard requires jq")
def test_guard_reapplies_proxy_to_running_tunnel_after_network_change(tmp_path):
    definitions, marker, _ = GUARD.read_text().partition("# --- точка входа")
    assert marker
    harness = tmp_path / "guard-harness"
    harness.write_text(definitions + '''
net_key() { echo network-b; }
intent_update() { echo on; }
autotune_testing() { return 1; }
caps_state() { echo ok; }
vpn_consistent() { return 0; }
vpn_alive() { return 0; }
vpn_restart() {
    touch "$HOME/reapplied"
    [ "${1:-}" = strict ] || return 0
    printf '{"route":{"rules":[{"domain_suffix":["youtube.com"],"outbound":"proxy"}]}}\\n' > "$SINGBOX_CFG"
}
tgws_churn_fix() { :; }
broken_services_quiet() { :; }
path_now() { echo proxy; }
autotune_mode() { echo none; }
vpn_mode() { echo tun; }
printf 'network-a\\n' > "$LAST_NET_FILE"
mkdir -p "$(dirname "$SINGBOX_CFG")"
printf '{"route":{"rules":[{"domain_suffix":["youtube.com"],"outbound":"direct"}]}}\\n' > "$SINGBOX_CFG"
mkdir -p "$(dirname "$OMAVPN")"
cat > "$OMAVPN" <<'SH'
#!/bin/sh
case "$*" in
  '--json route list') echo '{"youtube_confirmed":false,"overrides":[],"routes":[{"domain":"youtube.com","path":"proxy"}]}' ;;
  '--json youtube check') echo '{"direct_ok":false,"probed":false,"network":"network-b"}' ;;
  *) exit 99 ;;
esac
SH
chmod +x "$OMAVPN"
cmd_check
''')
    done = subprocess.run(["bash", str(harness)], capture_output=True, text=True,
                          env=_env(tmp_path), timeout=10)
    assert done.returncode == 0, done.stdout + done.stderr
    assert (tmp_path / "reapplied").exists(), (
        "route list now says proxy, but living sing-box still has the old direct rule")


@pytest.mark.skipif(not shutil.which("jq"), reason="guard requires jq")
def test_guard_fails_when_restart_leaves_stale_direct(tmp_path):
    """Перезапуск вернул 0, но живой sing-box всё ещё держит direct: mark_ok
    вслепую оставил бы YouTube на мёртвом пути и следующий тик считал бы всё
    здоровым. Ожидаем mark_fail и код 1."""
    definitions, marker, _ = GUARD.read_text().partition("# --- точка входа")
    assert marker
    harness = tmp_path / "guard-harness"
    harness.write_text(definitions + '''
net_key() { echo network-b; }
intent_update() { echo on; }
autotune_testing() { return 1; }
caps_state() { echo ok; }
vpn_alive() { return 0; }
vpn_restart() { touch "$HOME/reapplied"; }
tgws_churn_fix() { :; }
broken_services_quiet() { :; }
path_now() { echo proxy; }
autotune_mode() { echo none; }
vpn_mode() { echo tun; }
mkdir -p "$STATE_DIR" "$(dirname "$SINGBOX_CFG")"
printf 'network-a\\n' > "$LAST_NET_FILE"
printf '{"route":{"rules":[{"domain_suffix":["youtube.com"],"outbound":"direct"}]}}\\n' > "$SINGBOX_CFG"
mkdir -p "$(dirname "$OMAVPN")"
cat > "$OMAVPN" <<'SH'
#!/bin/sh
case "$*" in
  '--json route list') echo '{"youtube_confirmed":false,"overrides":[],"routes":[{"domain":"youtube.com","path":"proxy"}]}' ;;
  *) exit 99 ;;
esac
SH
chmod +x "$OMAVPN"
cmd_check
''')
    done = subprocess.run(["bash", str(harness)], capture_output=True, text=True,
                          env=_env(tmp_path), timeout=10)
    assert done.returncode == 1, done.stdout + done.stderr
    assert (tmp_path / "reapplied").exists()
    guard_state = tmp_path / ".local" / "state" / "omavpn-guard"
    assert (guard_state / "fail_streak").read_text().strip() == "1"
    assert "после перезапуска" in (guard_state / "guard.log").read_text()


# --- YouTube в proxy-оверрайде: лечение только по подтверждённому bad --------

_YT_UNKNOWN_PROXY = ('{"direct_ok":false,"probed":false,"group_direct":[],'
                     '"group_size":10,"reason":"стратегия сети — обход выключен"}')
_YT_BAD_PROXY = ('{"direct_ok":false,"probed":true,"group_direct":[],'
                 '"group_size":10,"reason":"страница не открылась"}')


def _omavpn_youtube_stub(check_json: str) -> str:
    return f'''mkdir -p "$(dirname "$OMAVPN")"
cat > "$OMAVPN" <<'SH'
#!/bin/sh
case "$*" in
  '--json youtube check') cat <<'JSON'
{check_json}
JSON
  ;;
  *) exit 99 ;;
esac
SH
chmod +x "$OMAVPN"
'''


@pytest.mark.skipif(not shutil.which("jq"), reason="guard requires jq")
def test_guard_does_not_treat_youtube_in_proxy_override_when_direct_unknown(tmp_path):
    """Группа в proxy-оверрайде, прямой путь unknown → youtube не лечится и
    не попадает в «не работают», TUN не перезапускается."""
    definitions, marker, _ = GUARD.read_text().partition("# --- точка входа")
    assert marker
    harness = tmp_path / "guard-harness"
    harness.write_text(definitions + '''
net_key() { echo network-a; }
intent_update() { echo on; }
autotune_testing() { return 1; }
caps_state() { echo ok; }
yt_stale_direct() { return 1; }
vpn_consistent() { return 0; }
vpn_alive() { return 0; }
vpn_restart() { touch "$HOME/vpn_restart"; }
vpn_up() { touch "$HOME/vpn_up"; }
tgws_churn_fix() { :; }
yt_maybe_return() { :; }
broken_services_quiet() { echo youtube; }
heal() { touch "$HOME/heal"; return 0; }
path_now() { echo proxy; }
autotune_mode() { echo 22; }
vpn_mode() { echo tun; }
''' + _omavpn_youtube_stub(_YT_UNKNOWN_PROXY) + '''
cmd_check
''')
    done = subprocess.run(["bash", str(harness)], capture_output=True, text=True,
                          env=_env(tmp_path), timeout=10)
    assert done.returncode == 0, done.stdout + done.stderr
    log = (tmp_path / ".local/state/omavpn-guard/guard.log").read_text()
    assert "YouTube в proxy-оверрайде" in log and "unknown" in log
    assert "не работают:youtube" not in log
    assert not (tmp_path / "heal").exists(), "heal не должен запускаться"
    assert not (tmp_path / "vpn_restart").exists(), "TUN не должен перезапускаться"
    assert not (tmp_path / "vpn_up").exists()
    assert "всё в порядке" in log


@pytest.mark.skipif(not shutil.which("jq"), reason="guard requires jq")
def test_guard_treats_youtube_when_direct_path_is_bad(tmp_path):
    """Прямой путь подтверждённо bad → youtube остаётся в broken и лечится."""
    definitions, marker, _ = GUARD.read_text().partition("# --- точка входа")
    assert marker
    harness = tmp_path / "guard-harness"
    harness.write_text(definitions + '''
net_key() { echo network-a; }
intent_update() { echo on; }
autotune_testing() { return 1; }
caps_state() { echo ok; }
yt_stale_direct() { return 1; }
vpn_consistent() { return 0; }
vpn_alive() { return 0; }
vpn_restart() { touch "$HOME/vpn_restart"; }
vpn_up() { touch "$HOME/vpn_up"; }
tgws_churn_fix() { :; }
yt_maybe_return() { :; }
broken_services_quiet() { echo youtube; }
heal() { touch "$HOME/heal"; return 0; }
path_now() { echo proxy; }
autotune_mode() { echo 22; }
vpn_mode() { echo tun; }
''' + _omavpn_youtube_stub(_YT_BAD_PROXY) + '''
cmd_check
''')
    done = subprocess.run(["bash", str(harness)], capture_output=True, text=True,
                          env=_env(tmp_path), timeout=10)
    assert done.returncode == 0, done.stdout + done.stderr
    log = (tmp_path / ".local/state/omavpn-guard/guard.log").read_text()
    assert (tmp_path / "heal").exists(), "при подтверждённом bad лечение нужно"
    assert "не работают:youtube — запускаю лечение" in log
    assert "лечение по youtube пропускаю" not in log


@pytest.mark.skipif(not shutil.which("jq"), reason="guard requires jq")
@pytest.mark.parametrize("check_json,expect_heal_vpn", [
    (_YT_UNKNOWN_PROXY, False),
    (_YT_BAD_PROXY, True),
])
def test_heal_skips_youtube_heal_vpn_until_direct_bad(tmp_path, check_json,
                                                     expect_heal_vpn):
    """heal() не зовёт heal_vpn (перезапуск xray/sing-box) по youtube при
    unknown; при подтверждённом bad — зовёт."""
    definitions, marker, _ = GUARD.read_text().partition("# --- точка входа")
    assert marker
    harness = tmp_path / "guard-harness"
    harness.write_text(definitions + '''
autotune_mode() { echo 22; }
vpn_mode() { echo tun; }
vpn_alive() { return 0; }
path_now() { echo proxy; }
broken_services_quiet() { echo youtube; }
heal_vpn() { touch "$HOME/heal_vpn"; return 0; }
wait_vpn() { return 0; }
health_ok_quiet() { return 0; }
request_rescan() { return 1; }
vpn_up() { touch "$HOME/vpn_up"; return 1; }
''' + _omavpn_youtube_stub(check_json) + '''
heal
''')
    done = subprocess.run(["bash", str(harness)], capture_output=True, text=True,
                          env=_env(tmp_path), timeout=10)
    assert done.returncode == 0, done.stdout + done.stderr
    log = (tmp_path / ".local/state/omavpn-guard/guard.log").read_text()
    assert (tmp_path / "heal_vpn").exists() is expect_heal_vpn, log
    if expect_heal_vpn:
        assert "помогло: omavpn heal" in log
    else:
        assert "YouTube в proxy-оверрайде" in log and "unknown" in log
        assert "всё уже работает" in log
        assert not (tmp_path / "vpn_up").exists()
