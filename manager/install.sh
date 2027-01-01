#!/bin/bash
set -euo pipefail
umask 077
mode=${1:---proxy}
[[ $mode == --tun || $mode == --proxy ]] || { echo 'install.sh [--tun|--proxy]'; exit 2; }
system="bypass-omarchy-$UID.service"
if [[ $mode == --tun ]]; then
  [[ -c /dev/net/tun && -r /dev/net/tun && -w /dev/net/tun && $HOME =~ ^/home/[a-zA-Z0-9._-]+$ ]] || { echo 'Проверьте права чтения и записи /dev/net/tun и путь домашнего каталога'; exit 1; }
  echo 'Системная служба работает от вашего UID с CAP_NET_ADMIN и CAP_NET_RAW. Сетевые права наследуют дочерние процессы ядра.'
  sudo -n true 2>/dev/null || sudo -v
fi
cd "$(dirname "$0")"
[[ "$EUID" != 0 && "$(uname -s)" == Linux && "$(uname -m)" =~ ^(x86_64|aarch64)$ ]] || { echo 'Нужен обычный пользователь Linux x86_64 или aarch64' >&2; exit 1; }
tools=(sha256sum systemctl omarchy omarchy-shell jq ip)
if [[ ! -d offline ]]; then tools+=(git cargo go curl unzip tar); fi
for cmd in "${tools[@]}"; do
  command -v "$cmd" >/dev/null || { echo "Не найден $cmd" >&2; exit 1; }
done
# Report enabled timers even if they have not fired since login.
legacy=()
for timer in omavpn-{guard,route-audit,route-recheck,updates,autoupdate,refilter,subupdate}.timer; do
  if systemctl --user is-enabled --quiet "$timer" 2>/dev/null ||
     systemctl --user is-active --quiet "$timer" 2>/dev/null; then
    legacy+=("$timer")
  fi
done
if (( ${#legacy[@]} )); then
  printf 'ВНИМАНИЕ! Обнаружены включённые или активные таймеры v4. Они могут повторно запустить старый клиент.\n' >&2
  printf '  %s\n' "${legacy[@]}" >&2
  printf 'Перед подключением проверьте их. Команда отключения: systemctl --user disable --now %s\n' "${legacy[*]}" >&2
fi
id=io.github.blazeeers.manager
base="$HOME/.local/share/bypass-omarchy"
bin="$base/bin"
dest="$HOME/.config/omarchy/plugins/$id"
unit="$HOME/.config/systemd/user/bypass-omarchy.service"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$base"/{bin,components,data} "$(dirname "$unit")"
if systemctl --user is-active --quiet bypass-omarchy.service || systemctl is-active --quiet "$system"; then
  "$bin/omarchy-manager" status | jq -e '.state=="stopped"' >/dev/null || { echo 'Остановите сеанс перед обновлением'; exit 1; }
fi
export CARGO_TARGET_DIR="$tmp/target"
if [[ -d offline ]]; then
  (cd offline && sha256sum --strict -c SHA256SUMS && [[ $(<arch) == "$(uname -m)" ]])
  mkdir -p "$tmp"/{bin,engines,target/release}
  install -m755 offline/{bypass-manager,bypass-ctl,bypass-import} "$tmp/bin/"
  install -m755 offline/{xray,sing-box} "$tmp/engines/"
  install -m755 offline/omarchy-manager "$CARGO_TARGET_DIR/release/"
else
  cargo test --locked
  cargo build --release --locked
  pin=6595da3af6aa6e186c576d65ca0fd4967abcc564
  git init -q "$tmp/core"
  git -C "$tmp/core" fetch -q --depth=1 https://github.com/Blazeeers/bypass-manager.git "$pin"
  git -C "$tmp/core" checkout -q --detach "$pin"
  bash prepare-core.sh "$tmp/core"
  (cd "$tmp/core" && go build -trimpath -o "$tmp/bin/" ./cmd/bypass-manager ./cmd/bypass-ctl ./cmd/bypass-import)
  bash engines.sh "$tmp/engines"
fi
test -s "$tmp/bin/bypass-ctl"
if systemctl --user is-active --quiet bypass-omarchy.service || systemctl is-active --quiet "$system"; then
  "$bin/omarchy-manager" status | jq -e '.state=="stopped"' >/dev/null || { echo 'Сеанс активен'; exit 1; }
fi
if systemctl --user is-active --quiet bypass-omarchy-refresh.timer; then
  systemctl --user stop bypass-omarchy-refresh.timer
fi
if systemctl --user is-active --quiet bypass-omarchy-refresh.service; then echo "Дождитесь обновления подписки и повторите установку"; exit 1; fi
if systemctl is-active --quiet "$system" || systemctl is-enabled --quiet "$system" 2>/dev/null; then
  sudo systemctl disable --now "$system"
fi
if systemctl --user is-active --quiet bypass-omarchy.service || systemctl --user is-enabled --quiet bypass-omarchy.service 2>/dev/null; then
  systemctl --user disable --now bypass-omarchy.service
fi
install -m755 recover.sh "$bin/recover"
for f in "$tmp/engines/"*; do install -m755 "$f" "$base/components/"; done
install -m755 "$tmp/bin/"* "$bin/"
install -m755 "$CARGO_TARGET_DIR/release/omarchy-manager" "$bin/client"
cat >"$bin/omarchy-manager" <<'WRAPPER'
#!/bin/bash
set -eu
umask 077
base="$HOME/.local/share/bypass-omarchy"
export BYPASS_DATA_DIR="$base/data" BYPASS_COMPONENTS="$base/components" PATH="$base/bin:$PATH"
if [[ "${1:-}" == import && "${2:-}" == legacy ]]; then
  file="$HOME/.config/omavpn/subscription"
  if [[ ! -f "$file" || -L "$file" || ! -O "$file" ]]; then
    echo '{"error":"Файл подписки v4 не найден или недоступен"}'
    exit 0
  fi
  exec "$base/bin/client" import subscription "$3" "${4:-once}" < "$file"
fi
exec "$base/bin/client" "$@"
WRAPPER
chmod 700 "$bin/omarchy-manager"
cat >"$unit" <<'UNIT'
[Unit]
Description=Bypass Manager for Omarchy
[Service]
ExecStart="%h/.local/share/bypass-omarchy/bin/bypass-manager" serve -data-dir "%h/.local/share/bypass-omarchy/data" -components "%h/.local/share/bypass-omarchy/components"
Restart=on-failure
RestartSec=5
UMask=0077
[Install]
WantedBy=default.target
UNIT
cat >"${unit%.service}-refresh.service" <<'UNIT'
[Unit]
Description=Update the saved Omarchy subscription while disconnected
[Service]
Type=oneshot
UMask=0077
ExecStart="%h/.local/share/bypass-omarchy/bin/omarchy-manager" tick
UNIT
cat >"${unit%.service}-refresh.timer" <<'UNIT'
[Unit]
Description=Check whether the Omarchy subscription is due
[Timer]
OnStartupSec=5min
OnUnitInactiveSec=30min
RandomizedDelaySec=60
[Install]
WantedBy=timers.target
UNIT
systemctl --user daemon-reload
if [[ $mode == --tun ]]; then
  lib="/usr/local/libexec/bypass-omarchy-$UID"
  sudo install -d -m755 -o root -g root "$lib"
  sudo install -o root -g root -m755 "$tmp/bin/bypass-manager" "$tmp/engines/"* "$lib/"
  sudo install -o root -g root -m755 cleanup-tun.sh "$lib/"
  source ./dns-units.sh
  cat >"$tmp/$system" <<UNIT
[Unit]
Description=Bypass Manager network service for UID $UID
RequiresMountsFor=$base
Requires=$dns.socket
After=network.target $dns.socket
[Service]
User=$UID
Environment=OMARCHY_TUN_SERVICE=1 OMARCHY_DNS_SOCKET=/run/$dns.sock
RuntimeDirectory=bypass-omarchy-$UID
RuntimeDirectoryMode=0700
ExecStopPost=$lib/cleanup-tun.sh
ExecStart=$lib/bypass-manager serve -data-dir $base/data -components $base/components
CapabilityBoundingSet=CAP_NET_ADMIN CAP_NET_RAW
AmbientCapabilities=CAP_NET_ADMIN CAP_NET_RAW
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths=$base/data
BindReadOnlyPaths=$lib/xray:$base/components/xray $lib/sing-box:$base/components/sing-box
PrivateTmp=yes
RestrictSUIDSGID=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
UMask=0077
Restart=on-failure
RestartSec=5
[Install]
WantedBy=multi-user.target
UNIT
  sudo install -o root -g root -m644 "$tmp/$system" "/etc/systemd/system/$system"
  sudo systemctl daemon-reload
  sudo systemctl enable --now "$system"
  touch "$base/tun-service"
else
  rm -f "$base/tun-service"
  systemctl --user enable --now bypass-omarchy.service
fi
for _ in {1..40}; do
  if "$bin/omarchy-manager" status | jq -e '.state' >/dev/null; then break; fi
  sleep .25
done
"$bin/omarchy-manager" details | jq -e '.state and .nodes.items and .profiles.items' >/dev/null
if [[ $mode == --proxy ]]; then
  "$bin/omarchy-manager" rules | jq -e '.capture=="existing_proxy" and .routing=="all"' >/dev/null ||
    "$bin/omarchy-manager" configure capture existing_proxy | jq -e '.capture=="existing_proxy" and .routing=="all"' >/dev/null
fi
systemctl --user enable --now bypass-omarchy-refresh.timer
install -Dm644 plugin/components/Board.qml "$dest/components/Board.qml"
install -Dm644 plugin/components/StatusIcon.qml "$dest/components/StatusIcon.qml"
install -Dm644 plugin/PanelV4.qml "$dest/PanelV4.qml"
install -Dm644 plugin/manifest.json "$dest/manifest.json"
omarchy-shell shell rescanPlugins
# Quickshell updates its plugin catalog asynchronously.
for _ in {1..20}; do
  if omarchy-shell shell listPlugins | jq -e --arg id "$id" 'any(.[]; .id == $id)' >/dev/null; then break; fi
  sleep 0.25
done
omarchy plugin enable "$id"
echo "Ядро отвечает. Если щит не появился, выполните omarchy bar move $id --section right"
