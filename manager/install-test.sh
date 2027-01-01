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
bash install.sh --proxy
"$cli" details | jq -e '.tunAvailable==false and .state=="stopped"'
"$cli" rules | jq -e '.capture=="existing_proxy" and .routing=="all"'
test -s "$HOME/.config/omarchy/plugins/io.github.blazeeers.manager/components/Board.qml"
bash disable.sh
trap - EXIT
