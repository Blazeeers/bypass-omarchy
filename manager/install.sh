#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
for cmd in cargo bypass-ctl; do
  command -v "$cmd" >/dev/null || { echo "Не найден $cmd" >&2; exit 1; }
done
cargo test
cargo build --release
dest="$HOME/.config/omarchy/plugins/io.github.blazeeers.manager"
install -Dm755 target/release/omarchy-manager "$HOME/.local/bin/omarchy-manager"
install -Dm644 plugin/components/Board.qml "$dest/components/Board.qml"
install -Dm644 plugin/components/StatusIcon.qml "$dest/components/StatusIcon.qml"
install -Dm644 plugin/PanelV4.qml "$dest/PanelV4.qml"
install -Dm644 plugin/manifest.json "$dest/manifest.json"
echo 'Добавьте «Обходы · Manager» в бар после перезапуска оболочки.'
