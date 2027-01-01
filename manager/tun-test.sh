#!/bin/bash
set -euo pipefail
[[ $(readlink /proc/self/ns/net) != $(readlink /proc/1/ns/net) ]] || exit 2
ip link set lo up
ip link add bmtest type dummy
ip addr add 192.0.2.10/24 dev bmtest
ip link set bmtest up
ip route add default via 192.0.2.1
export BYPASS_DATA_DIR=$(mktemp -d)
export BYPASS_COMPONENTS="$BYPASS_DATA_DIR/components"
mkdir "$BYPASS_COMPONENTS"
cp "$1"/{xray,sing-box} "$BYPASS_COMPONENTS/"
echo '{"local":{"engine":"xray","probe":"http://127.0.0.1:18431/probe","outbound":{"protocol":"freedom","settings":{}}}}' >"$BYPASS_COMPONENTS/nodes.json"
echo '{"rev":1,"nodes":[{"id":"local","name":"local","endpoint":"external:local"}]}' >"$BYPASS_DATA_DIR/input.json"
echo ok > "$BYPASS_DATA_DIR/probe"
python3 -m http.server 18431 --bind 127.0.0.1 --directory "$BYPASS_DATA_DIR" &
web=$!
bypass-manager serve -data-dir "$BYPASS_DATA_DIR" -components "$BYPASS_COMPONENTS" &
daemon=$!
trap 'kill "$daemon" "$web" || true;wait || true' EXIT
ctl(){ bypass-ctl "$@" -data-dir "$BYPASS_DATA_DIR"; }
client(){ target/debug/omarchy-manager "$@"; }
sleep 1
ctl catalog -source "$BYPASS_DATA_DIR/input.json" -expected-rev 0 -operation-id tun-test-001
sleep 1
client select local 1 1
for mode in tun_split tun_full; do
  echo "Testing $mode"
  rev=$(ctl nodes|jq -r .config_rev)
  jq -n --arg m "$mode" '{capture_mode:$m,routing_mode:(if $m=="tun_full" then "all" else "blocked" end)}' > "$BYPASS_DATA_DIR/patch.json"
  ctl set -expected-rev "$rev" -operation-id "set-$mode" -patch-file "$BYPASS_DATA_DIR/patch.json"
  client start
  ctl status |jq '.health|{executor,session,readiness}'
  ip -br link
  client stop
done
