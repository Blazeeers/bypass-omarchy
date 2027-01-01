#!/bin/bash
# Run in a disposable network namespace. The same destination returns a
# different marker for direct access and each of the two VLESS servers.
set -euo pipefail
[[ $(readlink /proc/self/ns/net) != $(readlink /proc/1/ns/net) ]] || exit 2
ip link set lo up
ip addr add 198.51.100.57/32 dev lo
ip addr add 203.0.113.35/32 dev lo
export BYPASS_DATA_DIR=$(mktemp -d)
export BYPASS_COMPONENTS="$BYPASS_DATA_DIR/components"
mkdir "$BYPASS_COMPONENTS"
cp "$1"/{sing-box,xray} "$BYPASS_COMPONENTS/"
trap 'jobs -pr | xargs -r kill || true; wait || true' EXIT
client(){ target/debug/omarchy-manager "$@"; }
ctl(){ bypass-ctl "$@" -data-dir "$BYPASS_DATA_DIR"; }
uuid=1773ad9f-99c4-4f59-a7a1-a960b9b471b4
link(){ printf 'vless://%s@127.0.0.1:%s?encryption=none&security=none&type=tcp#%s\n' "$uuid" "$1" "$2"; }
for i in {1..17}; do link "$((19100+i))" "node$i"; done >"$BYPASS_DATA_DIR/links"
link 19101 second-name >>"$BYPASS_DATA_DIR/links"
for i in 0 1 2; do
  www="$BYPASS_DATA_DIR/www$i"
  mkdir "$www"; echo "exit-$i" >"$www/probe"
  bind=198.51.100.57
  python3 -m http.server "$((19200+i))" --bind "$bind" --directory "$www" &
  if (( i>0 )); then
    cat >"$www.json" <<JSON
{"inbounds":[{"listen":"127.0.0.1","port":$((19100+i)),"protocol":"vless","settings":{"clients":[{"id":"$uuid"}],"decryption":"none"}}],"outbounds":[{"protocol":"freedom","settings":{"redirect":"198.51.100.57:$((19200+i))"}}]}
JSON
    "$BYPASS_COMPONENTS/xray" run -c "$www.json" &
  fi
done
bypass-manager serve -data-dir "$BYPASS_DATA_DIR" -components "$BYPASS_COMPONENTS" &
sleep 1
client start | jq -e '.error | contains("Нет серверов")'
client import links https://example.org/ <"$BYPASS_DATA_DIR/links" | tee /dev/stderr | jq -e '.count==17'
client start | jq -e '.state=="stopped" and (.error | contains("Не выбран сервер"))'
python3 -m http.server 19203 --bind 203.0.113.35 --directory "$BYPASS_DATA_DIR/www0" &
sleep .3
url=http://198.51.100.57:19200/probe
curl --noproxy '*' -fsS --max-time 4 "$url" | grep -qx exit-0
# Only substitute the probe URL. Keep imported VLESS outbounds unmodified.
file="$BYPASS_COMPONENTS/nodes.json"
jq --arg url "http://203.0.113.35:19203/probe" 'map_values(.probe=$url)' "$file" >"$file.new"
mv "$file.new" "$file"
# Simulate a profile installed by 0.1.0.
echo '{"capture_mode":"existing_proxy","routing_mode":"blocked"}' >"$BYPASS_DATA_DIR/split.json"
ctl set -operation-id old-settings-test -expected-rev "$(ctl nodes | jq .config_rev)" -patch-file "$BYPASS_DATA_DIR/split.json"
for i in 1 2; do
  view=$(client details)
  id=$(printf 'vless/127.0.0.1/%s' "$((19100+i))" | sha256sum | cut -c1-20)
  client select "node-$id" "$(jq -r .nodes.rev <<<"$view")" "$(jq -r .nodes.catalog <<<"$view")" | jq -e '.error==null'
  if [[ "$i" == 1 ]]; then
    ctl settings -keys capture_mode,routing_mode | jq .settings
    ctl start -operation-id old-mode-start -expected-rev "$(ctl nodes | jq .config_rev)"
    proxy=$(client status | jq -r .listen)
    echo "Before migration: $(curl --noproxy '' --max-time 6 --socks5-hostname "$proxy" -fsS "$url")"
    client stop | jq -e '.state=="stopped"'
    if [[ -e "$BYPASS_DATA_DIR/routing/state.json" ]]; then echo 'Fresh core created routing/state.json'; fi
  fi
  client start | tee /dev/stderr | jq -e '.state=="running" and .path=="verified"'
  client rules | jq -e '.capture=="existing_proxy" and .routing=="all"'
  proxy=$(client status | jq -r .listen)
  answer=$(curl --noproxy '' --max-time 6 --socks5-hostname "$proxy" -fsS "$url")
  echo "Selected node $i: $answer"
  [[ $answer == "exit-$i" ]]
  client stop | jq -e '.state=="stopped"'
done
