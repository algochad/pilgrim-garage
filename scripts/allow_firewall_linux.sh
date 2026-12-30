#!/usr/bin/env bash
# Allow inbound PS5 Data Transfer ports through ufw on the local network interface.
# Needs sudo once. Ports: TCP 1004 (control), TCP 1005 (data), UDP 1006 (discovery).
set -euo pipefail
if ! command -v ufw >/dev/null 2>&1; then
  echo "ufw is not installed. Allow inbound TCP 1004-1005 and UDP 1006 on the local network interface in your firewall."
  exit 0
fi
DEV="${1:-$(ip route show default 2>/dev/null | awk '{print $5; exit}')}"
if [ -z "${DEV:-}" ]; then
  echo "Could not detect the default network interface; run: $0 <interface> (e.g. wlp0s20f3)" >&2
  exit 1
fi
if ! sudo ufw status 2>/dev/null | head -1 | grep -q "Status: active"; then
  echo "ufw is not active; no ufw rules needed."
  exit 0
fi
echo "Allowing inbound on $DEV: TCP 1004-1005, UDP 1006 (PS5 Data Transfer)."
sudo ufw allow in on "$DEV" to any port 1004:1005 proto tcp
sudo ufw allow in on "$DEV" to any port 1006 proto udp
sudo ufw status verbose | sed -n '1,40p'
