#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
[[ "$EUID" != 0 && "$(uname -sm)" == "Linux x86_64" ]] || { echo 'Нужен обычный пользователь Linux x86_64' >&2; exit 1; }
for cmd in git cargo go curl unzip tar sha256sum systemctl omarchy omarchy-shell jq; do
  command -v "$cmd" >/dev/null || { echo "Не найден $cmd" >&2; exit 1; }
done
id=io.github.blazeeers.manager
base="$HOME/.local/share/bypass-omarchy"
bin="$base/bin"
dest="$HOME/.config/omarchy/plugins/$id"
unit="$HOME/.config/systemd/user/bypass-omarchy.service"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$base"/{bin,components,data} "$(dirname "$unit")"
if systemctl --user is-active --quiet bypass-omarchy.service; then
  "$bin/omarchy-manager" status | jq -e '.state=="stopped"' >/dev/null || { echo 'Остановите сеанс перед обновлением'; exit 1; }
fi
export CARGO_TARGET_DIR="$tmp/target"
cargo test
cargo build --release
pin=6595da3af6aa6e186c576d65ca0fd4967abcc564
git init -q "$tmp/core"
git -C "$tmp/core" fetch -q --depth=1 https://github.com/Blazeeers/bypass-manager.git "$pin"
git -C "$tmp/core" checkout -q --detach "$pin"
(cd "$tmp/core" && go build -trimpath -o "$tmp/bin/" ./cmd/bypass-manager ./cmd/bypass-ctl ./cmd/bypass-import)
bash engines.sh "$tmp/engines"
test -s "$tmp/bin/bypass-ctl"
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
  exec "$base/bin/client" import subscription "$3" < "$file"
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
systemctl --user daemon-reload
systemctl --user enable bypass-omarchy.service
systemctl --user restart bypass-omarchy.service
for _ in {1..40}; do
  if "$bin/omarchy-manager" status | jq -e '.state' >/dev/null; then break; fi
  sleep .25
done
"$bin/omarchy-manager" details | jq -e '.state and .nodes.items and .profiles.items' >/dev/null
install -Dm644 plugin/components/Board.qml "$dest/components/Board.qml"
install -Dm644 plugin/components/StatusIcon.qml "$dest/components/StatusIcon.qml"
install -Dm644 plugin/PanelV4.qml "$dest/PanelV4.qml"
install -Dm644 plugin/manifest.json "$dest/manifest.json"
omarchy-shell shell rescanPlugins
omarchy plugin enable "$id"
echo "Ядро отвечает. Если щит не появился, выполните omarchy bar move $id --section right"
