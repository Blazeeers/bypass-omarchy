#!/bin/bash
# Called by systemd after the service's cgroup has stopped. Only accept the
# exact detached rule set of the pinned bridge, never flush a shared table.
set -euo pipefail
export LC_ALL=C
[[ ${OMARCHY_TUN_SERVICE:-} == 1 && -n ${RUNTIME_DIRECTORY:-} ]] || exit 2
marker="$RUNTIME_DIRECTORY/bridge"
[[ -f $marker && ! -L $marker ]] || exit 0
name=$(<"$marker")
[[ $name =~ ^bypass-tun-[a-z0-9]{4}$ ]] || exit 1
[[ ! -e /sys/class/net/$name ]] || exit 1
rules(){
  local raw line
  raw=$(ip -color=never "$1" rule show) || return 1
  while read -r line; do
    if [[ $line =~ ^(900[0-9]|9010): ]]; then
      printf '%s\n' "${line//$'\t'/ }"
    fi
  done <<<"$raw"
}
expected4="9000: from all to 198.18.0.0/30 lookup 2022
9001: from all lookup 2022 suppress_prefixlength 0
9002: not from all dport 53 lookup main suppress_prefixlength 0
9002: from all iif $name [detached] goto 9010
9003: not from all iif lo lookup 2022
9003: from 0.0.0.0 iif lo lookup 2022
9003: from 198.18.0.0/30 iif lo lookup 2022
9010: from all nop"
expected6="9000: from all lookup 2022 suppress_prefixlength 0
9001: not from all dport 53 lookup main suppress_prefixlength 0
9001: from fdfe:dcba:9876::/126 iif lo lookup 2022
9002: from all iif $name [detached] goto 9010
9002: from ::/1 iif lo goto 9010
9002: from 8000::/1 iif lo goto 9010
9003: from all lookup 2022
9010: from all nop"
v4=$(rules -4)
v6=$(rules -6)
[[ -n $v4 || -n $v6 ]] || exit 0
if [[ $v4 != "$expected4" || $v6 != "$expected6" ]]; then
  echo 'Unexpected policy rules, refusing automatic deletion.' >&2
  exit 1
fi
remove(){
  local family=$1 spec pref
  local -a fields
  while read -r pref spec; do
    spec=${spec// \[detached\]/}
    read -ra fields <<<"$spec"
    ip "$family" rule del pref "${pref%:}" "${fields[@]}"
  done <<<"$2"
}
remove -4 "$expected4"
remove -6 "$expected6"
v4=$(rules -4)
v6=$(rules -6)
[[ -z $v4 && -z $v6 ]]
