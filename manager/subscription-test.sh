#!/bin/bash
# Use a deterministic stand-in only for HTTPS transport. Parsing, publication,
# profile selection and revision checks run against the actual core.
set -euo pipefail
export real_import=$(command -v bypass-import)
mkdir "$BYPASS_DATA_DIR/fetch"
cat >"$BYPASS_DATA_DIR/fetch/bypass-import" <<'MOCK'
#!/bin/bash
set -eu
[[ $1 == -fetch && "$*" != *fixture-secret* ]]
shift
url=$(cat)
[[ $url == https://invalid.example/fixture-secret ]]
exec "$real_import" "$@" < "$BYPASS_DATA_DIR/reply"
MOCK
chmod 700 "$BYPASS_DATA_DIR/fetch/bypass-import"
export PATH="$BYPASS_DATA_DIR/fetch:$PATH"
client(){ target/debug/omarchy-manager "$@"; }
echo 'socks://127.0.0.1:1080' >"$BYPASS_DATA_DIR/reply"
echo "socks://127.0.0.1:1080#alias" >> "$BYPASS_DATA_DIR/reply"
printf '%s' https://invalid.example/fixture-secret | client import subscription https://example.org/ remember | tee /dev/stderr | jq -e '.count==1 and .subscription.hours==24'
file="$BYPASS_DATA_DIR/omarchy-subscription.json"
[[ $(stat -c %a "$file") == 600 ]]
client schedule 6 | jq -e '.hours==6'
client tick | jq -e '.saved and (.count==null)'
client refresh | jq -e '.unchanged'
nodes="$BYPASS_COMPONENTS/nodes.json"
jq 'map_values(.data_probe=.probe)' "$nodes" >"$nodes.tmp"
mv "$nodes.tmp" "$nodes"
client refresh | jq -e '.unchanged'
echo 'socks://127.0.0.1:1081' >>"$BYPASS_DATA_DIR/reply"
sed -i -E 's/"updated":[0-9]+/"updated":1/' "$file"
client tick | tee /dev/stderr | jq -e '.count==2'
jq -e '[.[] | select(.data_probe!=null)]|length==1' "$nodes"
client details | jq -e '(.nodes.items|length)==2 and (.subscription.failed==false)'
echo malformed >"$BYPASS_DATA_DIR/reply"
client refresh | jq -e '.error!=null'
client details | jq -e '(.nodes.items|length)==2 and .subscription.failed'
client forget | jq -e '.saved==false'
test ! -e "$file"
