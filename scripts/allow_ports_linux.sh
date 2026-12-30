#!/usr/bin/env bash
# One-time Linux setup: allow non-root Pilgrim Garage to bind the PS5 Data Transfer ports
# (TCP 1004 control, TCP 1005 data, UDP 1006 discovery). Ports below 1024 are privileged on Linux.
# Needs sudo once; afterwards pairing/download/send-back work without admin rights.
set -euo pipefail
need=1004
cur="$(cat /proc/sys/net/ipv4/ip_unprivileged_port_start 2>/dev/null || echo 1024)"
if [ "$cur" -le "$need" ] 2>/dev/null; then
  echo "net.ipv4.ip_unprivileged_port_start is already $cur (<= $need): ports 1004-1006 are allowed for normal users."
  exit 0
fi
echo "Allowing unprivileged ports from 1004 (current value: $cur). This needs sudo once."
sudo sysctl -w "net.ipv4.ip_unprivileged_port_start=$need"
echo "net.ipv4.ip_unprivileged_port_start = $need" | sudo tee /etc/sysctl.d/99-pilgrim-garage.conf >/dev/null
echo "Persisted in /etc/sysctl.d/99-pilgrim-garage.conf"
echo "Done. Start pairing in Pilgrim Garage (UDP 1006 / TCP 1004) — the PS5 will now be able to find this computer."
