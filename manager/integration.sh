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
printf '%s' 'socks://127.0.0.1:1080' | bypass-import -out "$BYPASS_DATA_DIR/demo" -rev 1 -probe https://example.org/
ctl catalog -source "$BYPASS_DATA_DIR/demo/catalog.json" -expected-rev "$(ctl nodes|jq .config_rev)" -operation-id demo-init-001
ctl nodes
ctl profiles
