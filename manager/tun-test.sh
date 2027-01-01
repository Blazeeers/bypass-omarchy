#!/bin/bash
set -euo pipefail
[[ $(readlink /proc/self/ns/net) != $(readlink /proc/1/ns/net) ]] || exit 2
ip link set lo up
unshare --net sleep 300 &
peer=$!
sleep 0.3
remote(){ nsenter -t "$peer" -n "$@"; }
ip link add bmtest type veth peer name origin
ip link set origin netns "$peer"
remote ip link set lo up
remote ip addr add 203.0.113.41/32 dev lo
remote ip addr add 192.0.2.1/24 dev origin
remote ip link set origin up
ip addr add 192.0.2.10/24 dev bmtest
ip link set bmtest up
ip route add default via 192.0.2.1
export BYPASS_DATA_DIR=$(mktemp -d)
export BYPASS_COMPONENTS="$BYPASS_DATA_DIR/components"
mkdir "$BYPASS_COMPONENTS"
cp "$1"/{xray,sing-box} "$BYPASS_COMPONENTS/"
echo '{"local":{"engine":"xray","probe":"http://203.0.113.41:18431/probe","outbound":{"protocol":"freedom","settings":{}}}}' >"$BYPASS_COMPONENTS/nodes.json"
echo '{"rev":1,"nodes":[{"id":"local","name":"local","endpoint":"external:local"}]}' >"$BYPASS_DATA_DIR/input.json"
echo ok > "$BYPASS_DATA_DIR/probe"
nsenter -t "$peer" -n python3 -m http.server 18431 --bind 203.0.113.41 --directory "$BYPASS_DATA_DIR" &
web=$!
chown -R "$SUDO_UID:$SUDO_GID" "$BYPASS_DATA_DIR"
chmod 755 "$BYPASS_DATA_DIR"
OMARCHY_TUN_SERVICE=1 setpriv --reuid "$SUDO_UID" --regid "$SUDO_GID" --clear-groups --inh-caps=+net_admin,+net_raw --ambient-caps=+net_admin,+net_raw --no-new-privs bypass-manager serve -data-dir "$BYPASS_DATA_DIR" -components "$BYPASS_COMPONENTS" &
daemon=$!
trap 'kill "$daemon" "$web" "$peer" || true;wait || true' EXIT
ctl(){ setpriv --reuid "$SUDO_UID" --regid "$SUDO_GID" --clear-groups bypass-ctl "$@" -data-dir "$BYPASS_DATA_DIR"; }
client(){ setpriv --reuid "$SUDO_UID" --regid "$SUDO_GID" --clear-groups target/debug/omarchy-manager "$@"; }
sleep 1
grep -E "Uid:|CapEff:" "/proc/$daemon/status"
ctl catalog -source "$BYPASS_DATA_DIR/input.json" -expected-rev 0 -operation-id tun-test-001
sleep 1
client select local 1 1
for mode in tun_split tun_full; do
  echo "Testing $mode"
  client configure capture "$mode" | tee /dev/stderr | jq -e --arg m "$mode" '.capture==$m'
  client start | tee /dev/stderr | jq -e '.state=="running" and .tun and .path=="verified"'
  ip -br link | grep bypass-tun
  # Wait for the first scheduled measurement, not just the startup probe.
  sleep 7
  client status | jq -e '.level=="ok" and .path=="verified" and .tun'
  curl --noproxy '*' --max-time 10 -fsS http://203.0.113.41:18431/probe | grep -qx ok
  client stop | tee /dev/stderr | jq -e '.state=="stopped"'
  if ip -br link | grep bypass-tun; then exit 1; fi
done
