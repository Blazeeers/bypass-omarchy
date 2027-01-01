#!/bin/bash
# Called over a per-user systemd socket. Never accept addresses, resolver
# options or arbitrary device names from the caller.
set -euo pipefail
export PATH=/usr/bin:/bin LC_ALL=C
trap 'echo "TUN DNS check failed at line $LINENO" >&2' ERR
IFS= read -rt 3 -n 40 request
[[ $request =~ ^(bypass-tun-[a-z0-9]{4})\ ([1-9][0-9]{0,8})$ ]]
name=${BASH_REMATCH[1]}
index=${BASH_REMATCH[2]}
[[ -e /sys/class/net/$name/tun_flags && $(<"/sys/class/net/$name/ifindex") == "$index" ]]
# Read the entire ip output before matching. An early grep -q exit can
# give ip SIGPIPE on the second ("cache") line under pipefail.
addresses=$(ip -color=never -o -4 addr show dev "$name")
[[ $addresses == *" inet 198.18.0.1/30 "* ]]
for attempt in {1..8}; do
  route=$(ip -color=never -4 route get 1.1.1.1 ipproto 17 dport 53)
  if [[ $route == *" dev $name "* ]]; then break; fi
  sleep .15
done
[[ $route == *" dev $name "* ]]
[[ $(<"/sys/class/net/$name/ifindex") == "$index" ]]
resolvectl dns "$index" 1.1.1.1
resolvectl domain "$index" '~.'
echo ok
