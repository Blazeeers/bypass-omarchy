#!/bin/bash
set -euo pipefail
patch_dir=$(cd "$(dirname "$0")" && pwd)
cd "${1:?core source directory}"
[[ $(git rev-parse HEAD) == 6595da3af6aa6e186c576d65ca0fd4967abcc564 ]]
# Local bypass-manager commit 97ffb5f0fbb3bb255d5cccf3ee3a26136aa6eaf0
git apply "$patch_dir/core.patch"

# Keep stable endpoint IDs. Only equal serialized Xray outbounds are aliases.
importer=cmd/bypass-import/main.go
grep -Fq 'if _, exists := nodes[id]; exists {' "$importer"
sed -i '/^import ($/a\	"bytes"
s/if _, exists := nodes\[id\]; exists {/if previous, exists := nodes[id]; exists {\n			if bytes.Equal(previous.Outbound, b) {\n				continue\n			}/' "$importer"
