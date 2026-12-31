#!/bin/bash
# pi-icloud-sync.sh — downloads new iCloud photos onto the photo drive (run by cron at 03:00).
#
#   bash ~/pi-icloud-sync.sh          quick run: stops once it reaches 100 photos it already has
#   bash ~/pi-icloud-sync.sh --full   walks the whole iCloud library (also happens every Sunday)
#
# Safety: never runs unless the photo drive is mounted and readable, so it can't fill the SD card.
# A run counts as failed if icloudpd exits non-zero OR logs any ERROR (e.g. a file it couldn't save).
# Failures and "iCloud needs you to sign in again" are pushed to the phone with the ntfy app; the
# private topic name is in ~/.config/kloud/ntfy-topic. Log: ~/icloudpd.log (rotated at 20 MB).
# HEIC files are kept as-is (no JPG conversion).
set -u
export PATH="/home/otisk/.local/bin:/usr/local/bin:/usr/bin:/bin"

MOUNT="/mnt/backup"
PHOTOS_DIR="$MOUNT/mobile/iphone-photos"
ICLOUD_USER_FILE="/home/otisk/.config/kloud/icloud-user"   # one line: the Apple ID email
COOKIE_DIR="/home/otisk/.icloudpd"
LOG="/home/otisk/icloudpd.log"
TOPIC_FILE="/home/otisk/.config/kloud/ntfy-topic"
LOG_MAX_BYTES=$((20 * 1024 * 1024))

RUN_LOG=$(mktemp)
trap 'rm -f "$RUN_LOG"' EXIT

log() { echo "$(date '+%Y-%m-%d %H:%M:%S') $1" >> "$LOG"; }

# Phone alert. Keep messages free of personal details: they pass through the public ntfy.sh server.
notify() {
  [ -s "$TOPIC_FILE" ] || return 0
  curl -fsS -m 20 -H "Title: kloud: $1" -H "Tags: warning" -d "$2" \
    "https://ntfy.sh/$(cat "$TOPIC_FILE")" >/dev/null 2>&1 || log "(could not send phone alert)"
}

finish_failed() { # $1 log detail, $2 alert title, $3 alert text
  log "$1"
  log "===== Sync finished: FAILED ====="
  echo "" >> "$LOG"
  notify "$2" "$3"
  exit 1
}

# Keep the log from growing forever: one gzipped previous copy.
if [ -f "$LOG" ] && [ "$(stat -c%s "$LOG")" -gt "$LOG_MAX_BYTES" ]; then
  mv "$LOG" "$LOG.1" && gzip -f "$LOG.1"
fi

log "===== Starting sync ====="

ICLOUD_USER=$(head -n1 "$ICLOUD_USER_FILE" 2>/dev/null)
if [ -z "$ICLOUD_USER" ]; then
  finish_failed "No Apple ID in $ICLOUD_USER_FILE; skipped." \
    "photo sync not set up" "kloud doesn't know which Apple ID to sync."
fi

if ! mountpoint -q "$MOUNT"; then
  finish_failed "Photo drive is not mounted at $MOUNT; skipped so nothing is written to the SD card." \
    "photo sync skipped" "The photo drive isn't mounted, so tonight's iCloud sync was skipped."
fi
if ! timeout 30 find "$PHOTOS_DIR" -maxdepth 1 -print -quit >/dev/null 2>&1; then
  finish_failed "Photo folder $PHOTOS_DIR is not readable (drive error?); skipped." \
    "photo sync skipped" "The photo drive isn't readable, so tonight's iCloud sync was skipped."
fi

MODE=(--until-found 100)
LABEL="quick"
if [ "${1:-}" = "--full" ] || [ "$(date +%u)" = "7" ]; then
  MODE=()
  LABEL="full"
fi

log "Running icloudpd ($LABEL)..."
icloudpd --directory "$PHOTOS_DIR" \
  --username "$ICLOUD_USER" \
  --cookie-directory "$COOKIE_DIR" \
  --no-progress-bar --log-level info "${MODE[@]}" < /dev/null > "$RUN_LOG" 2>&1
CODE=$?
cat "$RUN_LOG" >> "$LOG"
ERRORS=$(grep -c " ERROR " "$RUN_LOG")
SAVED=$(grep -c "INFO *Downloaded " "$RUN_LOG")

if grep -qiE "two-factor|two-step|2fa|authentication required|re-?authenticat|invalid email/password|password is required|EOF when reading" "$RUN_LOG"; then
  finish_failed "iCloud login has expired. Sign in again: ~/icloud-login.sh (or the desktop shortcut on the PC)" \
    "iCloud sign-in needed" "iCloud photo sync needs you to sign in again. On the PC, double-click the kloud iCloud sign-in shortcut on the desktop."
fi
if [ "$CODE" -ne 0 ]; then
  finish_failed "icloudpd FAILED (exit code $CODE, $ERRORS errors). See the lines above." \
    "photo sync failed" "iCloud photo sync failed (exit code $CODE). Details in ~/icloudpd.log on kloud."
fi
if [ "$ERRORS" -gt 0 ]; then
  finish_failed "icloudpd finished but $ERRORS files could not be saved. See the lines above." \
    "photo sync incomplete" "iCloud photo sync finished, but $ERRORS files couldn't be saved. Details in ~/icloudpd.log on kloud."
fi

log "===== Sync finished: SUCCESS ($LABEL, $SAVED new files) ====="
echo "" >> "$LOG"
exit 0
