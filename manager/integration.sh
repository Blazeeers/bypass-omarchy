#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export BYPASS_DATA_DIR="$(mktemp -d)"
export BYPASS_COMPONENTS="$BYPASS_DATA_DIR/components"
mkdir "$BYPASS_COMPONENTS"
bypass-manager serve -data-dir "$BYPASS_DATA_DIR" -components "$BYPASS_COMPONENTS" &
daemon=$!
trap 'kill "$daemon" || true; wait "$daemon" || true' EXIT
ctl(){ bypass-ctl "$@" -data-dir "$BYPASS_DATA_DIR"; }
for _ in {1..50}; do if ctl status >/dev/null; then break; fi; sleep .2; done
ctl status | jq '.health|{status,session,graph,readiness}'
ctl nodes
ctl profiles
ctl settings | jq 'keys'
ctl modules runtime-status
ctl quality history

cargo build
client(){ target/debug/omarchy-manager "$@"; }
client details | jq -e '.state=="stopped" and .graph.edges[0].from=="session"'
client modules | jq -e '.items==[]'
client history | jq -e '.items==[]'
client flows | jq -e '.items==[]'
client configure automatic | tee /dev/stderr | jq -e '.mode=="automatic"'
client configure home example.org vpn | tee /dev/stderr | jq -e '.active=="home"'
printf '%s' 'socks://127.0.0.1:1080' | client import links https://example.org/ | tee /dev/stderr | jq -e '.count==1'
test -s "$BYPASS_COMPONENTS/nodes.json"
view=$(client details)
echo "$view" | jq -e '.profiles.items[0].active and .nodes.items[0].id'
client select "$(jq -r .nodes.items[0].id <<<"$view")" "$(jq -r .nodes.rev <<<"$view")" "$(jq -r .nodes.catalog <<<"$view")" | tee /dev/stderr | jq -e '.nodes.items[0].active'
