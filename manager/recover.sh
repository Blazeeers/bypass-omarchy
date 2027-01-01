#!/bin/bash
# Works without the daemon, Quickshell or network access.
set -uo pipefail
if (( EUID == 0 )); then
  echo 'Запустите от пользователя, установившего Manager, без sudo.' >&2
  exit 2
fi
system="bypass-omarchy-$UID.service"
failed=0
# A previous TUN installation may leave a disabled system unit on disk.
if [[ -f /etc/systemd/system/$system ]] &&
   { systemctl is-active --quiet "$system" || systemctl is-enabled --quiet "$system"; }; then
  sudo systemctl disable --now "$system" || failed=1
fi
for unit in bypass-omarchy-refresh.timer bypass-omarchy.service; do
  if [[ -f "$HOME/.config/systemd/user/$unit" ]]; then
    systemctl --user disable --now "$unit" || failed=1
  fi
done
if [[ -f "$HOME/.config/systemd/user/bypass-omarchy-refresh.service" ]]; then
  systemctl --user stop bypass-omarchy-refresh.service || failed=1
fi
# Never flush policy tables shared with other VPNs.
state=$(ip -o link show && ip -4 rule show && ip -6 rule show) || failed=1
if grep -q 'bypass-tun-' <<<"$state"; then
  echo 'Остались интерфейс или правила bypass-tun. Не удаляйте общие таблицы маршрутизации.' >&2
  failed=1
fi
if ((failed)); then
  echo 'Восстановление не подтверждено. Проверьте сообщения выше.' >&2
  exit 1
fi
echo 'Службы Manager остановлены. Доступ в интернет не проверялся.'
