#!/usr/bin/env bash
# Установка автоматического подбора стратегии zapret2: скрипт, systemd-юниты
# (по таймеру) и NM-хук (по смене сети). Запуск от root:
#     sudo bash zapret/zapret2-strategy-install.sh
#
# Идемпотентно: юнит/хук перезаписываются только при изменении содержимого,
# прежняя версия сохраняется рядом как .bak-<ts>. Старый NM-хук автотюна
# (zapret1-синтаксис) отключается, чтобы два подборщика не спорили за конфиг.
set -euo pipefail
_HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=/dev/null
[ -f "$_HERE/zapret-env.sh" ] && . "$_HERE/zapret-env.sh"

[ "$(id -u)" -eq 0 ] || { echo "Запусти через sudo: sudo bash $0"; exit 1; }

BIN=/usr/local/bin/zapret2-strategy
UNIT_DIR=/etc/systemd/system
NM_DIR=/etc/NetworkManager/dispatcher.d
STATE_DIR=/var/lib/omavpn/zapret2-strategy

if [ "${ZAPRET_VERSION:-}" != 2 ]; then
  echo "Нужен zapret2 (/opt/zapret2): у zapret1 нет <HOSTLIST> и blockcheck2."
  exit 1
fi

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[!]\033[0m %s\n' "$*"; }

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
install -Dm755 "$_HERE/zapret2-strategy.sh" "$BIN"
# Скрипт подключает zapret-env.sh из своего каталога — положим рядом копию,
# чтобы /usr/local/bin/zapret2-strategy не зависел от чекаута репозитория.
install -Dm644 "$_HERE/zapret-env.sh" /usr/local/bin/zapret-env.sh
mkdir -p "$STATE_DIR"
chmod 700 "$STATE_DIR"

say "systemd: zapret2-strategy.service + .timer"
write_file "$UNIT_DIR/zapret2-strategy.service" 644 <<'EOF'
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
KillMode=process
EOF

write_file "$UNIT_DIR/zapret2-strategy.timer" 644 <<'EOF'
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
# Подбор стратегии zapret2 при появлении/смене физической сети.
# Виртуальные интерфейсы пропускаем: VPN/туннели, docker/podman, libvirt,
# wireguard, ppp — их поднятие физическую сеть не меняет.
case "$1" in
  omavpn0|tailscale0|tun*|lo|docker*|veth*|br-*|virbr*|wg*|ppp*) exit 0 ;;
esac
case "$2" in
  up|connectivity-change) systemctl start --no-block zapret2-strategy.service ;;
esac
EOF

# Старый подборщик в синтаксисе zapret1: не должен работать параллельно.
OLD_HOOK="$NM_DIR/90-zapret-autotune"
if [ -f "$OLD_HOOK" ]; then
  mv -f "$OLD_HOOK" "$OLD_HOOK.disabled"
  say "Старый NM-хук автотюна отключён: $OLD_HOOK.disabled"
fi
if systemctl is-enabled --quiet zapret-autotune.timer 2>/dev/null; then
  warn "zapret-autotune.timer был включён (стратегии zapret1) — отключаю"
  systemctl disable --now zapret-autotune.timer >/dev/null 2>&1 || true
fi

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
Учти: на время перебора zapret2.service останавливается; VPN не трогается,
сервис всегда возвращается (в том числе по трапу при Ctrl-C/таймауте).
EOF
