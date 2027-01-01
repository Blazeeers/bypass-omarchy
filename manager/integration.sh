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

for script in *.sh; do bash -n "$script"; done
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
bash engines.sh "$BYPASS_COMPONENTS"
mkdir "$BYPASS_DATA_DIR/www"
echo ok > "$BYPASS_DATA_DIR/www/probe"
python3 -m http.server 18429 --bind 127.0.0.1 --directory "$BYPASS_DATA_DIR/www" &
web=$!
trap 'kill "$web" "$daemon" || true; wait || true' EXIT
id=$(client details | jq -r .nodes.items[0].id)
jq -n --arg id "$id" '{($id):{engine:"xray",probe:"http://127.0.0.1:18429/probe",outbound:{protocol:"freedom",settings:{}}}}' > "$BYPASS_COMPONENTS/nodes.json"
client configure manual | jq -e '.mode=="manual"'
client start | tee /dev/stderr | jq -e '.state=="running"'
ctl status | jq .health.executor
client status | jq -e '.path=="verified" and .engine=="xray" and .tun==false and .listen'
proxy=$(client status | jq -r .listen)
curl --max-time 10 --noproxy "" --socks5-hostname "$proxy" -fsS http://127.0.0.1:18429/probe | grep -qx ok
client restart | tee /dev/stderr | jq -e '.state=="running" and .error==null'
client stop | tee /dev/stderr | jq -e '.state=="stopped" and .error==null'
client select "$id" 0 0 | jq -e '.error != null'
client configure second example.net direct | tee /dev/stderr | jq -e '.active=="second" and (.names|index("home")!=null)'
client configure home | jq -e '.active=="home"'
client configure home example.net vpn | jq -e '.error!=null'
before=$(sha256sum "$BYPASS_COMPONENTS/nodes.json")
printf 'invalid' | client import links https://example.org/ | jq -e '.error!=null'
test "$before" = "$(sha256sum "$BYPASS_COMPONENTS/nodes.json")"
sudo env PATH="$PATH" unshare --net bash socks-test.sh "$BYPASS_COMPONENTS"
sudo env SUDO_UID="$(id -u)" SUDO_GID="$(id -g)" PATH="$PATH" unshare --net bash tun-test.sh "$BYPASS_COMPONENTS"
client module-install zapret2 "$BYPASS_DATA_DIR/www" | jq -e '.error!=null'
client module-install tg-ws-proxy "$BYPASS_DATA_DIR/www" | jq -e '.error!=null'
touch "$BYPASS_COMPONENTS/.import-pending"
client start | jq -e '.error | contains("прерван")'
rm "$BYPASS_COMPONENTS/.import-pending"
client tick | jq -e '.saved==false'
printf 'http://invalid' | client import subscription https://example.org/ remember | jq -e '.error!=null'
bash subscription-test.sh
bash tun-dns-test.sh
# Exercise the GUI module contract without supplying a production signing key.
(
  fixture=$(mktemp -d)
  export PATH="$fixture:$PATH"
  cat > "$fixture/bypass-ctl" <<'MOCK'
#!/bin/bash
[[ $1 == modules && $3 == -data-dir ]] || exit 2
case "$2" in
  runtime-status) echo '{"modules":[{"module_id":"tg-ws-proxy","autostart":"off","observed":"running","secret":"sensitive"}]}' ;;
  profiles-list) echo '{"profiles":[{"id":"demo"}]}' ;;
  profiles-validate) [[ $6 == demo ]] || exit 5; echo '{"valid":true}' ;;
  profiles-select) [[ $6 == demo ]] || exit 5; echo '{}' ;;
  settings-update) jq -e '.launch_policy=="on" or .port==1443' >/dev/null <<< "$6" || exit 5; echo '{}' ;;
  *) exit 2 ;;
esac
MOCK
  chmod 700 "$fixture/bypass-ctl"
  client modules | jq -e '.items[0] | .secret==null and .profiles==["demo"]'
  client module-port tg-ws-proxy 1443 | jq -e '.items[0].observed=="running"'
  client module-autostart tg-ws-proxy on | jq -e '.error==null'
  client module-profile tg-ws-proxy demo | jq -e '.error==null'
  client module-port tg-ws-proxy 0 | jq -e '.error!=null'
)
