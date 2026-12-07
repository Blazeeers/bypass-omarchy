#!/usr/bin/env bash
# Установка автоматического подбора стратегии zapret2: скрипт, systemd-юниты
# (по таймеру) и NM-хук (по смене сети). Запуск от root:
#     sudo bash zapret/zapret2-strategy-install.sh
#
# Идемпотентно: юнит/хук перезаписываются только при изменении содержимого,
# прежняя версия сохраняется рядом как .bak-<ts>. Сторонние файлы и службы
# (включая legacy-автотюн) не меняются.
set -euo pipefail
_HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=/dev/null
. "$_HERE/zapret-env.sh"
. "$_HERE/zapret2-wan.sh"

[ "$(id -u)" -eq 0 ] || { echo "Запусти через sudo: sudo bash $0"; exit 1; }

BIN=/usr/local/bin/zapret2-strategy
UNIT_DIR=/etc/systemd/system
NM_DIR=/etc/NetworkManager/dispatcher.d
STATE_DIR=/var/lib/omavpn/zapret2-strategy

if ! zapret2_managed "$ZAPRET_CONFIG" && ! zapret2_adopted "$ZAPRET_CONFIG"; then
  echo "Нужен управляемый zapret2; сначала настрой его через zapret-setup.sh." >&2
  exit 1
fi

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }

if systemctl is-enabled --quiet zapret-autotune.timer 2>/dev/null ||
   systemctl is-active --quiet zapret-autotune.timer zapret-autotune.service 2>/dev/null ||
   [ -x "$NM_DIR/90-zapret-autotune" ]; then
  echo "Найден конкурирующий legacy-автотюн; отключи его вручную перед установкой." >&2
  exit 1
fi

for dst in "$BIN" "$BIN-env.sh" "$BIN-wan.sh" \
  "$UNIT_DIR/zapret2-strategy.service" "$UNIT_DIR/zapret2-strategy.timer" \
  "$UNIT_DIR/zapret2.service.d/90-omavpn-wan.conf" \
  "$NM_DIR/90-zapret2-strategy"; do
  # Симлинк не трогаем никогда: за ним может быть чужой файл.
  if [ -L "$dst" ]; then
    echo "Не заменяю существующий неуправляемый файл: $dst" >&2
    exit 1
  fi
  # Свой файл прошлой версии (без метки) заменяем: write_file сделает .bak.
  if [ -e "$dst" ] && ! zapret2_managed "$dst" && ! zapret2_legacy_owned "$dst"; then
    echo "Не заменяю существующий неуправляемый файл: $dst" >&2
    exit 1
  fi
done

# Запись файла только при изменении: иначе правки пользователя (интервалы в
# таймере) молча пропадали при повторной установке.
write_file() { # $1 путь, $2 режим
  local dst="$1" mode="$2" tmp
  tmp="$(mktemp)"
  cat > "$tmp"
  if [ -f "$dst" ] && cmp -s "$tmp" "$dst"; then
    rm -f "$tmp"
    return 0
  fi
  if [ -f "$dst" ]; then
    cp -p "$dst" "$dst.bak.$(date +%Y%m%d-%H%M%S)" 2>/dev/null || true
  fi
  install -Dm"$mode" "$tmp" "$dst"
  rm -f "$tmp"
}

say "Ставлю $BIN"
write_file "$BIN" 755 < "$_HERE/zapret2-strategy.sh"
{ printf '%s\n' "$ZAPRET2_MANAGED"; cat "$_HERE/zapret-env.sh"; } | write_file "$BIN-env.sh" 644
{ printf '%s\n' "$ZAPRET2_MANAGED"; cat "$_HERE/zapret2-wan.sh"; } | write_file "$BIN-wan.sh" 644
mkdir -p "$STATE_DIR"
chmod 700 "$STATE_DIR"

say "systemd: zapret2-strategy.service + .timer"
write_file "$UNIT_DIR/zapret2.service.d/90-omavpn-wan.conf" 644 <<'EOF'
# Managed by omavpn zapret2
[Service]
ExecStartPre=/usr/local/bin/zapret2-strategy check-wan
EOF

write_file "$UNIT_DIR/zapret2-strategy.service" 644 <<'EOF'
# Managed by omavpn zapret2
[Unit]
Description=Pick a working zapret2 desync strategy for the current network
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/local/bin/zapret2-strategy run
Nice=5
# Перебор держит zapret2 остановленным до нескольких минут: не даём systemd
# убить процесс раньше, чем он вернёт сервис обратно.
TimeoutStartSec=900
KillMode=control-group
EOF

write_file "$UNIT_DIR/zapret2-strategy.timer" 644 <<'EOF'
# Managed by omavpn zapret2
[Unit]
Description=Periodic zapret2 strategy auto-pick

[Timer]
OnBootSec=90s
OnUnitInactiveSec=30min
RandomizedDelaySec=120
Persistent=true

[Install]
WantedBy=timers.target
EOF

say "NM dispatcher: $NM_DIR/90-zapret2-strategy"
write_file "$NM_DIR/90-zapret2-strategy" 755 <<'EOF'
#!/bin/sh
# Managed by omavpn zapret2
case "${2:-}" in
  up|down|dhcp4-change|dhcp6-change)
    /usr/local/bin/zapret2-strategy physical "${1:-}" || exit 0 ;;
  connectivity-change) ;;
  *) exit 0 ;;
esac
systemctl start --no-block zapret2-strategy.service
EOF

say "Включаю таймер"
systemctl daemon-reload
systemctl enable --now zapret2-strategy.timer

cat <<EOF

Готово.

  Лог:            /var/log/zapret2-strategy.log
  Кэш сетей:      sudo zapret2-strategy show
  Подобрать:      sudo zapret2-strategy run
  Переподобрать:  sudo zapret2-strategy rescan
  Статус:         systemctl status zapret2-strategy.service zapret2-strategy.timer

Первый подбор запустится при смене сети или по таймеру (до 30 минут).
Учти: на время перебора zapret2.service останавливается; VPN не трогается.
При откате zapret2 запускается только при валидной привязке к текущему WAN.
EOF
