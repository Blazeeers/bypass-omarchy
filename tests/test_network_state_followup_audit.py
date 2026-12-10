"""Audit-only regression contracts; no live VPN or network commands.

Known defects are strict xfails until fixes are approved. Use --runxfail to
reproduce failures. The pre-existing test_network_state_audit.py is unchanged.
"""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

import pytest

from test_fix_tun_health import _prepare_cmd_on, cli
from test_review_411_issue13 import _stub

REPO = Path(__file__).resolve().parents[1]
PHYSICAL = 'default via 192.0.2.1 dev wlan0 metric 600'
TUN = 'default dev omavpn0 metric 50'


def defect(number):
    return pytest.mark.xfail(strict=True, reason=f'network audit {number}: fix not approved')


@pytest.fixture
def network(tmp_path, sandbox, monkeypatch):
    state = sandbox / '.local/state/omavpn'
    scripts = tmp_path / 'commands'
    system = sandbox / 'system-bin'
    for directory in (state, scripts, system):
        directory.mkdir(parents=True, exist_ok=True)
    for key, value in {
        'PATH': f'{scripts}:{os.environ["PATH"]}',
        'XDG_RUNTIME_DIR': tmp_path, 'AUDIT_DIR': tmp_path,
        'OMAVPN_SYSTEM_BIN': system, 'OMAVPN_NET_WAN_WAIT': '0',
        'AUDIT_ROUTES': PHYSICAL, 'AUDIT_V6': '', 'AUDIT_OTHER_TABLE': '',
        'AUDIT_SOCKS': '200', 'AUDIT_DIRECT': '200', 'AUDIT_LINK': '0',
        'AUDIT_OFF_BEFORE_RESTART': '0',
    }.items():
        monkeypatch.setenv(key, str(value))
    status = {'running': True, 'mode': 'tun', 'sbox_alive': True}
    (state / 'state.json').write_text(json.dumps(status))
    (state / 'liveness-session.json').write_text(json.dumps({
        'state': 'on', 'generation': 'audit', 'profile_index': 0,
        'node_index': -1, 'mode': 'tun',
    }))
    (tmp_path / 'status').write_text(json.dumps(status))
    _stub(scripts, 'ip', '''
case "$*" in
 'route show default') printf '%s\\n' "$AUDIT_ROUTES" ;;
 '-6 route show default') printf '%s\\n' "$AUDIT_V6" ;;
 'rule show') echo '100: from all lookup 100'; echo '32766: from all lookup main' ;;
 'link show dev omavpn0'|'link show omavpn0') exit "$AUDIT_LINK" ;;
 'route show table all')
   echo '192.0.2.0/24 dev omavpn0 table 2022'
   printf '%s\\n' "$AUDIT_OTHER_TABLE" ;;
 'route get '*) echo "203.0.113.20 via 192.0.2.1 dev ${AUDIT_PROBE_DEV:-wlan0}" ;;
 *) exit 1 ;;
esac
''')
    _stub(scripts, 'curl', '''
case "$*" in *--socks5-hostname*) echo "$AUDIT_SOCKS" ;;
 *) echo "$AUDIT_DIRECT" ;; esac
''')
    _stub(scripts, 'logger', '''
echo "$*" >> "$AUDIT_DIR/journal"
case "$*" in *'восстановление: mode='*)
 if [ "$AUDIT_OFF_BEFORE_RESTART" = 1 ]; then
  echo '{"state":"off","generation":"audit"}' > "$OMAVPN_ROOT/.local/state/omavpn/liveness-session.json"
  echo '{"running":false,"last_error":""}' > "$OMAVPN_ROOT/.local/state/omavpn/state.json"
 fi ;; esac
''')
    _stub(scripts, 'systemctl', 'echo "$*" >> "$AUDIT_DIR/units"; exit 1')
    _stub(scripts, 'runuser', 'echo "$*" >> "$AUDIT_DIR/units"')
    _stub(scripts, 'sleep', ':')
    _stub(system, 'omavpn', '''
case "$*" in
 '--json status') cat "$AUDIT_DIR/status" ;;
 status) echo VPN ;;
 *) echo "$*" >> "$AUDIT_DIR/actions" ;;
esac
''')

    def run(relative='bin/omavpn-net-rebuild', args=()):
        result = subprocess.run(['bash', str(REPO / relative), *args],
                                capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, result.stderr
        file = tmp_path / 'actions'
        return file.read_text().splitlines() if file.exists() else []

    return state, scripts, run


def guard(tmp_path, hooks, command):
    source = (REPO / 'bin/omavpn-guard').read_text().split('# --- точка входа')[0]
    script = tmp_path / 'guard-harness'
    script.write_text(source + '\n' + hooks + '\n' + command + '\n')
    return subprocess.run(['bash', str(script)], capture_output=True, text=True, timeout=10)


def test_guard_explicit_off_is_not_permission_to_start(network, tmp_path):
    state, _, _ = network
    (state / 'liveness-session.json').write_text('{"state":"off"}')
    (state / 'state.json').write_text('{"running":false,"last_error":""}')
    result = guard(tmp_path, '''
OMAVPN="$OMAVPN_SYSTEM_BIN/omavpn"
net_key() { echo wlan0; }
autotune_testing() { return 1; }
tun_needed() { return 0; }
caps_state() { echo ok; }
tun_up() { return 1; }
tgws_churn_fix() { :; }
yt_maybe_return() { :; }
broken_services_quiet() { echo telegram; }
restart_tg() { return 1; }
wait_vpn() { return 0; }
health_ok_quiet() { return 0; }
''', 'cmd_check')
    assert result.returncode in (0, 1), result.stderr
    assert not (tmp_path / 'actions').exists()


def test_worker_off_after_last_session_read_wins(network, monkeypatch):
    _, _, run = network
    monkeypatch.setenv('AUDIT_SOCKS', '000')
    # Deterministic interleaving: off is published by the final log callback,
    # after session_now was read but before restart is executed.
    monkeypatch.setenv('AUDIT_OFF_BEFORE_RESTART', '1')
    assert run() == []


@pytest.mark.parametrize('device', ['docker0', 'br-audit', 'veth123', 'wlan0 linkdown'])
def test_worker_rejects_non_wan_default(network, monkeypatch, device):
    _, _, run = network
    monkeypatch.setenv('AUDIT_ROUTES', f'default dev {device}')
    assert any(action.startswith('suspend ') for action in run())


@pytest.mark.parametrize('device', ['docker0', 'br-audit', 'veth123', 'wlan0 linkdown'])
def test_cli_rejects_non_wan_default(cli, monkeypatch, device):
    monkeypatch.setattr(cli, '_run_out', lambda *a: f'default dev {device}')
    assert not cli.has_physical_default_route()


@pytest.mark.parametrize('kind', ['ipv6', 'policy-table'])
def test_worker_recognizes_wan_outside_ipv4_main(network, monkeypatch, kind):
    _, _, run = network
    monkeypatch.setenv('AUDIT_ROUTES', TUN)
    monkeypatch.setenv('AUDIT_PROBE_DEV', 'omavpn0')
    monkeypatch.setenv('AUDIT_V6' if kind == 'ipv6' else 'AUDIT_OTHER_TABLE',
                       'default via fe80::1 dev wlan0' if kind == 'ipv6' else
                       'default via 192.0.2.1 dev wlan0 table 100')
    assert run() == []


def test_proxy_start_without_ipv4_default(cli, monkeypatch, tmp_path):
    _prepare_cmd_on(cli, monkeypatch, tmp_path, wait=False)
    assert cli._cmd_on(0, -1, 'proxy')['running']


def test_worker_does_not_confuse_direct_http_with_tun(network):
    _, _, run = network
    # ip route get goes through wlan0; unrelated TUN subnet exists.
    actions = run()
    assert actions and actions[0].startswith('restart')


def test_cli_tun_probe_requires_tun_path(cli, monkeypatch):
    monkeypatch.setattr(cli, '_run_out', lambda cmd, *a:
                        '203.0.113.20 dev wlan0' if cmd[0] == 'ip' else '200')
    assert not cli._tun_ok()


def test_guard_proxy_probe_must_observe_traffic(network, monkeypatch, tmp_path):
    state, _, _ = network
    (state / 'state.json').write_text('{"running":true,"mode":"proxy"}')
    monkeypatch.setenv('AUDIT_SOCKS', '000')
    result = guard(tmp_path, '''
tun_up() { return 1; }
xray_up() { return 0; }
''', 'vpn_alive')
    assert result.returncode == 1, (result.stdout, result.stderr)


@pytest.mark.parametrize('event', ['down', 'dhcp6-change', 'vpn-down'])
def test_dispatcher_route_loss_notifies_worker(network, tmp_path, event):
    _, _, run = network
    run('system/95-omavpn-net', ('wlan0', event))
    file = tmp_path / 'units'
    assert file.exists() and 'omavpn-net-rebuild.service' in file.read_text()


@pytest.mark.parametrize('failure', ['xray', 'sing-box', 'subscription', 'nodes', 'validation'])
def test_preflight_failure_still_releases_dead_tun(cli, monkeypatch, tmp_path, failure):
    _prepare_cmd_on(cli, monkeypatch, tmp_path, wait=False)
    if failure in ('xray', 'sing-box'):
        (tmp_path / failure).unlink()
    elif failure == 'subscription':
        def missing():
            raise RuntimeError('subscription unavailable')
        monkeypatch.setattr(cli, 'get_configs', missing)
    elif failure == 'nodes':
        monkeypatch.setattr(cli, 'node_outbounds', lambda *a: [])
    else:
        monkeypatch.setattr(cli, 'save_xray_config', lambda *a: 'bad config')
    stopped = []
    monkeypatch.setattr(cli, '_suspend_tunnel', lambda *a: stopped.append(a))
    monkeypatch.setattr(cli, 'is_running_any', lambda: True)
    with pytest.raises(RuntimeError):
        cli._cmd_on(0, -1, 'tun', restart=True)
    assert stopped


def test_retry_rechecks_wan_before_each_singbox_spawn(cli, monkeypatch, tmp_path):
    _prepare_cmd_on(cli, monkeypatch, tmp_path)
    wan = {'up': True}
    spawns = []
    monkeypatch.setattr(cli, 'has_physical_default_route', lambda: wan['up'])
    monkeypatch.setattr(cli, 'spawn', lambda cmd, *a, **k:
                        spawns.append((cmd[0], wan['up'])) or object())
    def failed_traffic(*a):
        wan['up'] = False
        return False
    monkeypatch.setattr(cli, '_tun_ok', failed_traffic)
    monkeypatch.setattr(cli.time, 'sleep', lambda *a: None)
    with pytest.raises(RuntimeError):
        cli._cmd_on(0, -1, 'tun', restart=True)
    assert not [item for item in spawns if item == (str(cli.SB_BIN), False)]


def test_failed_new_selection_session_matches_settings(cli, monkeypatch, tmp_path):
    _prepare_cmd_on(cli, monkeypatch, tmp_path, wait=False, patch_session=False)
    monkeypatch.setattr(cli, 'SESSION', tmp_path / 'session.json')
    cli._session_on(1, 3, 'proxy')
    current = {'profile_index': 1, 'node_index': 3, 'mode': 'proxy'}
    monkeypatch.setattr(cli, 'settings', lambda: dict(current))
    monkeypatch.setattr(cli, 'set_settings', lambda **kw: current.update(kw))
    with pytest.raises(RuntimeError):
        cli._cmd_on(0, -1, 'tun')
    assert (current['profile_index'], current['node_index'], current['mode']) == (0, -1, 'tun')
    session = cli._session_read()
    assert (session['profile_index'], session['node_index'], session['mode']) == (
        current['profile_index'], current['node_index'], current['mode'])


def test_initial_no_wan_really_preserves_session(cli, monkeypatch, tmp_path):
    # Unlike the pre-existing audit, DO NOT replace _session_on with a no-op.
    _prepare_cmd_on(cli, monkeypatch, tmp_path, wait=False, patch_session=False)
    monkeypatch.setattr(cli, 'SESSION', tmp_path / 'session.json')
    cli._session_off()
    with pytest.raises(RuntimeError, match='default route'):
        cli._cmd_on(0, -1, 'tun')
    assert cli._session_read()['state'] == 'on'


def test_suspend_returned_wan_is_noop(cli, monkeypatch, tmp_path):
    monkeypatch.setattr(cli, 'CTRL_LOCK', tmp_path / 'ctrl.lock')
    monkeypatch.setattr(cli, 'has_physical_default_route', lambda: True)
    monkeypatch.setattr(cli, 'is_running_any', lambda: True)
    monkeypatch.setattr(cli, '_suspend_tunnel', lambda *a: pytest.fail('must not suspend'))
    assert cli.cmd_suspend()['suspended'] is False


def test_sigterm_during_start_cleans_detached_children(sandbox, tmp_path):
    """Real harmless sleep processes; no interfaces, caps or systemd touched."""
    harness = tmp_path / 'start-harness.py'
    harness.write_text('''
import sys, time
from pathlib import Path
import pytest
sys.path[:0] = [sys.argv[1] + '/tests', sys.argv[1] + '/lib']
from test_fix_tun_health import _load, _prepare_cmd_on
cli = _load('audit_termination', 'bin/omavpn')
real_spawn = cli.spawn
m = pytest.MonkeyPatch()
base = Path(sys.argv[2])
_prepare_cmd_on(cli, m, base)
cli.STATE = base
cli.CTRL_LOCK = base / 'ctrl.lock'
cli.spawn = real_spawn
for name in ('xray', 'sing-box'):
    binary = base / name
    binary.write_text('#!/bin/sh\\nexec sleep 120\\n')
    binary.chmod(0o755)
def block(*a):
    (base / 'ready').touch()
    time.sleep(120)
    return True
cli._tun_ok = block
cli.cmd_on(0, -1, 'tun')
''')
    process = subprocess.Popen([sys.executable, str(harness), str(REPO), str(tmp_path)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                               start_new_session=True)
    children = []
    try:
        deadline = time.monotonic() + 10
        while not (tmp_path / 'ready').exists() and process.poll() is None:
            assert time.monotonic() < deadline, 'harness did not become ready'
            time.sleep(.02)
        assert (tmp_path / 'ready').exists(), process.stderr.read().decode()
        children = [int((tmp_path / name).read_text()) for name in ('xray.pid', 'singbox.pid')]
        process.send_signal(signal.SIGTERM)
        process.wait(timeout=5)
        assert all(not Path(f'/proc/{pid}').exists() for pid in children)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        children = set(children)
        for name in ('xray.pid', 'singbox.pid'):
            file = tmp_path / name
            if file.exists():
                children.add(int(file.read_text()))
        for pid in children:
            try:
                os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        process.stderr.close()


def test_agent_stale_snapshot_cannot_undo_cli_suspend(cli, sandbox, monkeypatch):
    from omavpn_core import paths, state as state_mod
    runtime = paths.state_path(sandbox)
    monkeypatch.setattr(cli, 'RUNTIME', runtime)
    monkeypatch.setattr(cli, 'SESSION', runtime.parent / 'liveness-session.json')
    monkeypatch.setattr(cli, 'stop_proc', lambda *a, **k: None)
    initial = state_mod.initial_state()
    initial.update(running=True, mode='tun', last_error='')
    state_mod.save_state(initial, sandbox)
    snapshot = state_mod.load_state(sandbox)  # agent read, before CLI action
    cli._session_on(0, -1, 'tun')
    cli._suspend_tunnel('WAN lost')
    snapshot['degraded'] = ['status']  # agent finishes an independent collection
    state_mod.save_state(snapshot, sandbox)
    result = json.loads(runtime.read_text())
    assert result['running'] is False and result['last_error'] == 'WAN lost'


def test_first_agent_save_does_not_drop_cli_runtime(cli, sandbox, monkeypatch):
    from omavpn_core import paths, state as state_mod
    runtime = paths.state_path(sandbox)
    cli.save_json(runtime, {'running': False, 'mode': 'proxy',
                            'last_error': 'WAN lost', 'last_heal': 123})
    state_mod.save_state(state_mod.load_state(sandbox), sandbox)
    result = json.loads(runtime.read_text())
    assert result.get('last_error') == 'WAN lost' and result.get('last_heal') == 123


def test_guard_backoff_is_bounded_and_reset_on_network_change(network, tmp_path):
    result = guard(tmp_path, '''
notify() { :; }
net_key() { echo ethernet; }
echo wifi > "$LAST_NET_FILE"
''', '''
for i in $(seq 1 12); do mark_fail; done
[ "$(streak)" = 10 ] || exit 1
[ "$(cat "$NEXT_TRY_FILE")" -le "$(( $(now) + MAX_BACKOFF ))" ] || exit 1
in_backoff || exit 1
reset_on_net_change
! in_backoff && [ "$(streak)" = 0 ]
''')
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize('wan', ['wlan0', 'enu1', 'wlan0'])
def test_interface_handover_healthy_stack_is_unchanged(network, monkeypatch, wan):
    _, _, run = network
    monkeypatch.setenv('AUDIT_ROUTES', f'default via 192.0.2.1 dev {wan} metric 600')
    monkeypatch.setenv('AUDIT_PROBE_DEV', 'omavpn0')
    assert run() == []


@pytest.mark.parametrize('failure', ['dns', 'caps'])
def test_start_failure_stops_both_workers(cli, monkeypatch, tmp_path, failure):
    _prepare_cmd_on(cli, monkeypatch, tmp_path)
    if failure == 'dns':
        monkeypatch.setattr(cli, '_proxy_ok', lambda *a: False)
    else:
        monkeypatch.setattr(cli, 'wait_iface', lambda *a: False)
    monkeypatch.setattr(cli.time, 'sleep', lambda *a: None)
    stopped = []
    monkeypatch.setattr(cli, 'stop_proc', lambda pid, marker, **k: stopped.append(marker))
    with pytest.raises(RuntimeError):
        cli._cmd_on(0, -1, 'tun')
    assert stopped[-2:] == ['sing-box', 'xray']


def test_failed_worker_repairs_are_rate_limited(network, monkeypatch):
    _, _, run = network
    monkeypatch.setenv('AUDIT_SOCKS', '000')
    system = Path(os.environ['OMAVPN_SYSTEM_BIN'])
    _stub(system, 'omavpn', '''
case "$*" in
 '--json status') cat "$AUDIT_DIR/status" ;;
 status) echo VPN ;;
 restart*) echo restart >> "$AUDIT_DIR/actions"; exit 1 ;;
esac
''')
    # Distinct rapid NM events. A failed repair must retain a retry deadline,
    # not block forever, and not permit unbounded full restarts either.
    for _ in range(4):
        result = subprocess.run(['bash', str(REPO / 'bin/omavpn-net-rebuild')],
                                capture_output=True, text=True, timeout=10)
        assert result.returncode in (0, 1), result.stderr
    actions = Path(os.environ['AUDIT_DIR']) / 'actions'
    assert len(actions.read_text().splitlines()) <= 2


def test_process_only_unit_kill_does_not_leave_restart_writer(network, tmp_path):
    _, _, _ = network
    system = Path(os.environ['OMAVPN_SYSTEM_BIN'])
    _stub(system, 'omavpn', '''
case "$*" in
 '--json status') cat "$AUDIT_DIR/status" ;;
 restart*)
  echo $$ > "$AUDIT_DIR/restart-pid"
  touch "$AUDIT_DIR/restart-ready"
  /usr/bin/sleep 120 ;;
 status) echo VPN ;;
esac
''')
    env = dict(os.environ, AUDIT_SOCKS='000')
    process = subprocess.Popen(['bash', str(REPO / 'bin/omavpn-net-rebuild')],
                               env=env, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        deadline = time.monotonic() + 10
        while not (tmp_path / 'restart-ready').exists() and process.poll() is None:
            assert time.monotonic() < deadline, 'restart did not begin'
            time.sleep(.02)
        assert (tmp_path / 'restart-ready').exists()
        child = int((tmp_path / 'restart-pid').read_text())
        # Emulate exactly KillMode=process: signal only ExecStart main PID.
        process.send_signal(signal.SIGTERM)
        process.wait(timeout=5)
        assert not Path(f'/proc/{child}').exists()
    finally:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=5)


def test_suspend_does_not_rewrite_dns_settings_or_restart_tg_unit(cli, network,
                                                               monkeypatch, tmp_path):
    state, _, _ = network
    resolver = tmp_path / 'etc/resolv.conf'
    resolver.parent.mkdir()
    resolver.write_text('nameserver 192.0.2.53\n')
    monkeypatch.setattr(cli, 'RUNTIME', state / 'state.json')
    monkeypatch.setattr(cli, 'SESSION', state / 'liveness-session.json')
    stopped = []
    monkeypatch.setattr(cli, 'stop_proc', lambda path, marker: stopped.append(marker))
    result = cli._suspend_tunnel('no WAN')
    assert result['running'] is False
    assert stopped == ['sing-box', 'xray']
    assert resolver.read_text() == 'nameserver 192.0.2.53\n'
    assert not (tmp_path / 'units').exists()
    assert cli._session_read()['state'] == 'on'
