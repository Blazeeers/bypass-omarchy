#!/bin/bash
set -euo pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]]
cd "$(dirname "$0")"
export XDG_RUNTIME_DIR="/run/user/$UID"
export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
sudo systemctl start "user@$UID.service"
mock=$(mktemp -d)
for cmd in omarchy omarchy-shell; do
  printf '#!/bin/sh\necho "$0 $*"\n' > "$mock/$cmd"
  chmod 755 "$mock/$cmd"
done
export PATH="$mock:$PATH"
trap 'sudo journalctl -u "bypass-omarchy-$UID.service" --no-pager -n 20 || true; bash disable.sh || true' EXIT
bash install.sh --tun
cli="$HOME/.local/share/bypass-omarchy/bin/omarchy-manager"
"$cli" details | jq -e '.tunAvailable==true and .state=="stopped"'
"$cli" configure capture tun_split | jq -e '.capture=="tun_split"'
systemctl --user start bypass-omarchy-refresh.service
bash disable.sh
# Detect both a running timer and an enabled but currently stopped timer.
mkdir -p "$HOME/.config/systemd/user"
for timer in omavpn-guard.timer omavpn-subupdate.timer; do
  cat >"$HOME/.config/systemd/user/$timer" <<'TIMER'
[Timer]
OnActiveSec=24h
Unit=bypass-omarchy-refresh.service
[Install]
WantedBy=timers.target
TIMER
done
systemctl --user daemon-reload
systemctl --user enable omavpn-subupdate.timer
systemctl --user start omavpn-guard.timer
bash install.sh --proxy 2> >(tee "$mock/warnings" >&2)
grep -F '  omavpn-subupdate.timer' "$mock/warnings"
grep -F '  omavpn-guard.timer' "$mock/warnings"
systemctl --user is-active --quiet omavpn-guard.timer
systemctl --user is-enabled --quiet omavpn-subupdate.timer
systemctl --user stop omavpn-guard.timer
systemctl --user disable omavpn-subupdate.timer
"$cli" details | jq -e '.tunAvailable==false and .state=="stopped"'
"$cli" rules | jq -e '.capture=="existing_proxy" and .routing=="all"'
# Run the installed v4 wrapper, replacing only the external subscription fetch.
bin="$HOME/.local/share/bypass-omarchy/bin"
mkdir -p "$HOME/.config/omavpn"
printf '%s\n' 'https://invalid.example/test-subscription' >"$HOME/.config/omavpn/subscription"
chmod 600 "$HOME/.config/omavpn/subscription"
mv "$bin/bypass-import" "$bin/fixture-import"
cat >"$bin/bypass-import" <<'IMPORT'
#!/bin/bash
set -euo pipefail
[[ $1 == -fetch && $(cat) == https://invalid.example/test-subscription ]]
shift
link(){ printf 'vless://1773ad9f-99c4-4f59-a7a1-a960b9b471b4@node%s.invalid:443?type=tcp&security=none#%s\n' "$1" "$2"; }
{ for i in {1..17}; do link "$i" "$i"; done; link 1 alias; } | "$(dirname "$0")/fixture-import" "$@"
IMPORT
chmod 700 "$bin/bypass-import"
"$cli" import legacy https://example.org/ remember | tee /dev/stderr | jq -e '.count==17 and .subscription.saved'
"$cli" refresh | jq -e '.count==17 and .unchanged'
"$cli" details | jq -e '(.nodes.items|length)==17 and .subscription.hours==24'
"$cli" forget | jq -e '.saved==false'
mv "$bin/fixture-import" "$bin/bypass-import"
test -s "$HOME/.config/omarchy/plugins/io.github.blazeeers.manager/components/Board.qml"
bash disable.sh
trap - EXIT
