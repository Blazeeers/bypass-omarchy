#!/bin/bash
set -eu
client="$HOME/.local/share/bypass-omarchy/bin/omarchy-manager"
if systemctl --user is-active --quiet bypass-omarchy.service; then
  if "$client" status | jq -e '.state=="running"' >/dev/null; then
    "$client" stop | jq -e '.state=="stopped"' >/dev/null
  fi
  "$client" status | jq -e '.state=="stopped"' >/dev/null
fi
systemctl --user disable --now bypass-omarchy.service
omarchy plugin disable io.github.blazeeers.manager
