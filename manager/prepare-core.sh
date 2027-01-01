#!/bin/bash
set -euo pipefail
cd "${1:?core source directory}"
[[ $(git rev-parse HEAD) == 6595da3af6aa6e186c576d65ca0fd4967abcc564 ]]
# Linux allows a non-root service to administer TUN with effective network
# capabilities. Keep all device, route, interface and address checks intact.
file=cmd/bypass-manager/linux_fulltunnel.go
grep -q 'if euid != 0 {' "$file"
sed -i 's/if euid != 0 {/if euid != 0 \&\& !omarchyNetworkCaps() {/' "$file"
cat >cmd/bypass-manager/omarchy_caps_linux.go <<'GO'
package main

import (
    "os"
    "strconv"
    "strings"
)

func omarchyNetworkCaps() bool {
    if os.Getenv("OMARCHY_TUN_SERVICE") != "1" { return false }
    data, err := os.ReadFile("/proc/thread-self/status")
    if err != nil { return false }
    const required = 1<<12 | 1<<13 // CAP_NET_ADMIN and CAP_NET_RAW
    for _, line := range strings.Split(string(data), "\n") {
        if v, ok := strings.CutPrefix(line,"CapEff:"); ok {
            bits, err := strconv.ParseUint(strings.TrimSpace(v),16,64)
            return err == nil && bits&required == required
        }
    }
    return false
}
GO

# Keep stable endpoint IDs. Only equal serialized Xray outbounds are aliases.
importer=cmd/bypass-import/main.go
grep -Fq 'if _, exists := nodes[id]; exists {' "$importer"
sed -i '/^import ($/a\	"bytes"
s/if _, exists := nodes\[id\]; exists {/if previous, exists := nodes[id]; exists {\n			if bytes.Equal(previous.Outbound, b) {\n				continue\n			}/' "$importer"
