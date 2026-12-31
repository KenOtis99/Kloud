#!/bin/bash
# Lets the home network (IPv4) and Tailscale reach the dashboard on TCP 8090. Run with sudo; safe to re-run.
set -euo pipefail
CONF=${1:-/etc/nftables.conf}
OLD='ip saddr @lan4 tcp dport { 8080, 139, 445 } accept'
NEW='ip saddr @lan4 tcp dport { 8080, 8090, 139, 445 } accept'

if grep -qF "$NEW" "$CONF"; then
  echo "nftables: already open"
elif [ "$(grep -cF "$OLD" "$CONF")" = 1 ]; then
  tmp=$(mktemp); trap 'rm -f "$tmp"' EXIT
  sed "s/$OLD/$NEW/" "$CONF" > "$tmp"
  if [ $# -gt 0 ]; then diff "$CONF" "$tmp" || true; exit 0; fi   # dry run on a given file
  nft -c -f "$tmp"                       # check the new rules before touching anything
  cp -p "$CONF" "$CONF.before-dashboard"
  cat "$tmp" > "$CONF"
  echo "nftables: rule added (backup: $CONF.before-dashboard)"
else
  echo "The expected photo-app rule isn't in $CONF; nothing changed." >&2; exit 1
fi
[ $# -gt 0 ] && exit 0
nft -f "$CONF"
ufw allow from 10.0.0.0/24 to any port 8090 proto tcp comment 'kloud dashboard'
ufw allow in on tailscale0 to any port 8090 proto tcp comment 'kloud dashboard'
echo "Done: http://$(hostname -I | cut -d" " -f1):8090"
