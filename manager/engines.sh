#!/bin/bash
set -euo pipefail
dest="${1:?components directory required}"
[[ "$dest" == /* ]]
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
curl -fLsS --retry 3 https://github.com/XTLS/Xray-core/releases/download/v26.11.9/Xray-linux-64.zip -o xray.zip
curl -fLsS --retry 3 https://github.com/SagerNet/sing-box/releases/download/v1.14.9/sing-box-1.14.9-linux-amd64.tar.gz -o sing.tar.gz
echo 'b651f7e1d9966ee2c1b1ee1bf8b52c72771824d3065dce96bbc8bcc19ed95f82  xray.zip' | sha256sum -c
echo '24cadd90f6907ea0c5786a7dd61a3bfc1aa6b6fd0c4455fcf8737b57f6018f33  sing.tar.gz' | sha256sum -c
unzip -q xray.zip xray
tar -xzf sing.tar.gz --strip-components=1 sing-box-1.14.9-linux-amd64/sing-box
install -Dm755 xray "$dest/xray"
install -Dm755 sing-box "$dest/sing-box"
