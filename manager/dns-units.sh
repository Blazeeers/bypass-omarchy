#!/bin/bash
# Sourced by the TUN installer with $lib and $tmp set.
dns="bypass-omarchy-dns-$UID"
sudo install -o root -g root -m755 tun-dns.sh "$lib/"
cat >"$tmp/$dns.socket" <<UNIT
[Unit]
PartOf=$system
[Socket]
ListenStream=/run/$dns.sock
SocketUser=$UID
SocketMode=0600
Accept=yes
MaxConnections=2
RemoveOnStop=yes
UNIT
cat >"$tmp/$dns@.service" <<UNIT
[Service]
ExecStart=$lib/tun-dns.sh
StandardInput=socket
StandardOutput=socket
StandardError=journal
RuntimeMaxSec=8
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
NoNewPrivileges=yes
RestrictAddressFamilies=AF_UNIX AF_NETLINK AF_INET AF_INET6
UNIT
sudo install -o root -g root -m644 "$tmp/$dns.socket" "$tmp/$dns@.service" /etc/systemd/system/
