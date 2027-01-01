#!/bin/bash
set -eu
client="$HOME/.local/share/bypass-omarchy/bin/omarchy-manager"
system="bypass-omarchy-$UID.service"
systemctl --user disable --now bypass-omarchy-refresh.timer
if systemctl --user is-active --quiet bypass-omarchy.service || systemctl is-active --quiet "$system"; then
  if "$client" status | jq -e '.state=="running" or .state=="degraded"' >/dev/null; then
    "$client" stop | jq -e '.state=="stopped"' >/dev/null
  fi
  "$client" status | jq -e '.state=="stopped"' >/dev/null
fi
if [[ -f /etc/systemd/system/$system ]]; then
  sudo systemctl disable --now "$system"
fi
systemctl --user disable --now bypass-omarchy.service
omarchy plugin disable io.github.blazeeers.manager
