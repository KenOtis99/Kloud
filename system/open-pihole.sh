#!/bin/bash
# Lets the home network (IPv4) and Tailscale reach Pi-hole: DNS (53) and its admin page (80, 443).
# Run with sudo; safe to re-run. The ufw part assumes a 10.0.0.0/24 home network; change it for yours. Give it a file name to only show what would change in that file.
set -euo pipefail
CONF=${1:-/etc/nftables.conf}
AFTER='ip saddr @lan4 udp dport { 137, 138 } accept'
TCP='ip saddr @lan4 tcp dport { 53, 80, 443 } accept'
UDP='ip saddr @lan4 udp dport 53 accept'

if grep -qF "$TCP" "$CONF" && grep -qF "$UDP" "$CONF"; then
  echo "nftables: already open"
elif [ "$(grep -cF "$AFTER" "$CONF")" = 1 ]; then
  tmp=$(mktemp); trap 'rm -f "$tmp"' EXIT
  awk -v after="$AFTER" -v tcp="$TCP" -v udp="$UDP" '{print} index($0, after) {
    print "\t\t" tcp "        # Pi-hole DNS and admin page"; print "\t\t" udp "                     # Pi-hole DNS"}' "$CONF" > "$tmp"
  if [ $# -gt 0 ]; then diff "$CONF" "$tmp" || true; exit 0; fi
  nft -c -f "$tmp"                       # check the new rules before touching anything
  cp -p "$CONF" "$CONF.before-pihole"
  cat "$tmp" > "$CONF"
  echo "nftables: rules added (backup: $CONF.before-pihole)"
else
  echo "The expected rule isn't in $CONF; nothing changed." >&2; exit 1
fi
[ $# -gt 0 ] && exit 0
nft -f "$CONF"
command -v ufw >/dev/null || { echo "Done (no ufw here)"; exit 0; }
for from in "from 10.0.0.0/24" "in on tailscale0"; do
  ufw allow $from to any port 53 comment 'Pi-hole DNS'
  ufw allow $from to any port 80,443 proto tcp comment 'Pi-hole admin'
done
echo "Done: http://$(hostname -I | cut -d' ' -f1)/admin"
