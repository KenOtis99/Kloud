#!/bin/bash
# photo-drive-watchdog: keeps /mnt/backup (the 1.8 TB "File" USB drive) usable for photo-gallery.
# If the drive drops off USB and comes back under a new name (sda -> sdb), the old mount goes stale and
# every read fails with "Input/output error". This notices that, remounts by UUID (/etc/fstab) and
# restarts photo-gallery. Run every 2 minutes by photo-drive-watchdog.timer. Logs: journalctl -t photo-drive-watchdog
set -u
MNT=/mnt/backup
CHECK=/mnt/backup/mobile/iphone-photos
DEV=/dev/disk/by-uuid/YOUR-DRIVE-UUID   # same UUID as in /etc/fstab; find it with: lsblk -f

log() { logger -t photo-drive-watchdog "$*"; echo "$*"; }

# Healthy: mounted and the photo folder can be read (timeout in case the stale mount hangs).
if mountpoint -q "$MNT" && timeout 20 find "$CHECK" -maxdepth 1 -print -quit >/dev/null 2>&1; then
  exit 0
fi

# Drive not plugged in / not detected yet: nothing to do until it shows up.
if [ ! -e "$DEV" ]; then
  log "drive not connected; waiting"
  exit 0
fi

log "$MNT is not readable; remounting from $(readlink -f "$DEV")"
systemctl stop photo-gallery
umount -l "$MNT" 2>/dev/null
systemctl daemon-reload
if ! mount "$MNT"; then
  log "mount failed; clearing the NTFS dirty flag (ntfsfix -d) and retrying"
  ntfsfix -d "$DEV"
  if ! mount "$MNT"; then
    log "mount still failing; will retry next run"
    exit 1
  fi
fi
systemctl start photo-gallery
log "remounted $(findmnt -no SOURCE "$MNT") on $MNT and restarted photo-gallery"
