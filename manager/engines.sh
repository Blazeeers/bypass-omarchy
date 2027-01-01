#!/bin/bash
set -euo pipefail
dest="${1:?components directory required}"
[[ "$dest" == /* ]]
case "$(uname -sm)" in
  "Linux x86_64")
    xray_arch=64
    sing_arch=amd64
    xray_sha=b651f7e1d9966ee2c1b1ee1bf8b52c72771824d3065dce96bbc8bcc19ed95f82
    sing_sha=24cadd90f6907ea0c5786a7dd61a3bfc1aa6b6fd0c4455fcf8737b57f6018f33
    ;;
  "Linux aarch64")
    xray_arch=arm64-v8a
    sing_arch=arm64
    xray_sha=64ed6858982a7f5eb85d88b811089063bd4f17561f4c8f44e0f1dc8e6f6430be
    sing_sha=4b5430e10694163a03abe0781213a4e1d9120394c21b65edcd6337d1b3a0d505
    ;;
  *) echo "Unsupported platform: $(uname -sm)" >&2; exit 1 ;;
esac
sing_dir="sing-box-1.14.9-linux-$sing_arch"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
curl -fLsS --retry 3 "https://github.com/XTLS/Xray-core/releases/download/v26.11.9/Xray-linux-$xray_arch.zip" -o xray.zip
curl -fLsS --retry 3 "https://github.com/SagerNet/sing-box/releases/download/v1.14.9/$sing_dir.tar.gz" -o sing.tar.gz
echo "$xray_sha  xray.zip" | sha256sum -c
echo "$sing_sha  sing.tar.gz" | sha256sum -c
unzip -q xray.zip xray
tar -xzf sing.tar.gz --strip-components=1 "$sing_dir/sing-box"
install -Dm755 xray "$dest/xray"
install -Dm755 sing-box "$dest/sing-box"
