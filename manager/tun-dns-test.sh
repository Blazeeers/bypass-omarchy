#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/sys/bypass-tun-abcd"
touch "$tmp/sys/bypass-tun-abcd/tun_flags"
echo 7 >"$tmp/sys/bypass-tun-abcd/ifindex"
sed -e 's|^export PATH=.*|export PATH="$PWD/bin:/usr/bin:/bin" LC_ALL=C|' -e 's|/sys/class/net|$PWD/sys|g' tun-dns.sh >"$tmp/helper"
cd "$tmp"
mkdir bin
cat >bin/ip <<'IP'
#!/bin/bash
if [[ $* == *addr* ]]; then
 echo "7: bypass-tun-abcd inet 198.18.0.1/30 scope global"
else
 [[ $* == *"ipproto 17 dport 53"* ]] || exit 1
 if [[ -e pending ]]; then
   mv pending ready
   DEVICE=wlan0
 fi
 echo "1.1.1.1 via 198.18.0.2 dev ${DEVICE:-bypass-tun-abcd} table 2022 src 198.18.0.1 uid 0"
 sleep .1
 echo "    cache"
fi
IP
cat >bin/resolvectl <<'RES'
#!/bin/bash
echo "$*" >> calls
RES
chmod +x bin/*
export DEVICE=wlan0
if echo 'bypass-tun-abcd 7' |bash helper 2>/dev/null; then exit 1; fi
[[ ! -e calls ]]
unset DEVICE
touch pending
echo 'bypass-tun-abcd 7'|bash helper
[[ -e ready ]]
diff -u <(printf 'dns 7 1.1.1.1\ndomain 7 ~.\n') calls
