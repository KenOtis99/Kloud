#!/bin/bash
# icloud-login.sh — signs kloud back in to iCloud so the nightly photo sync keeps working.
# Apple makes this necessary every couple of months. You need your Apple ID password and your iPhone
# (for the 6-digit code). Run it from the "kloud iCloud sign-in" shortcut on the PC's desktop, or:
#   ssh -t otisk@kloud ~/icloud-login.sh
set -u
export PATH="/home/otisk/.local/bin:/usr/local/bin:/usr/bin:/bin"
ICLOUD_USER=$(head -n1 "$HOME/.config/kloud/icloud-user" 2>/dev/null)
if [ -z "$ICLOUD_USER" ]; then
  echo "Put your Apple ID email in ~/.config/kloud/icloud-user first."; exit 1
fi
COOKIE_DIR="/home/otisk/.icloudpd"
TOPIC_FILE="/home/otisk/.config/kloud/ntfy-topic"

pause() { echo; read -r -p "Press Enter to close this window..." _; }
notify() {
  [ -s "$TOPIC_FILE" ] && curl -fsS -m 20 -H "Title: kloud: $1" -H "Tags: $2" -d "$3" \
    "https://ntfy.sh/$(cat "$TOPIC_FILE")" >/dev/null 2>&1
}

clear
echo "=============================================="
echo "  kloud: sign in to iCloud for photo syncing"
echo "=============================================="
echo
echo "Apple ID: $ICLOUD_USER"
echo
echo "1. Type your Apple ID password when asked (nothing shows while you type)."
echo "2. Apple sends a 6-digit code to your iPhone. Tap Allow, then type the code here."
echo

if icloudpd --username "$ICLOUD_USER" --cookie-directory "$COOKIE_DIR" --auth-only; then
  echo
  echo "Signed in. The nightly photo sync will work again."
  notify "signed in to iCloud" "white_check_mark" "kloud is signed in to iCloud again. Nightly photo sync is back on."
  echo
  read -r -p "Download any new photos right now? [Y/n] " ans
  if [[ ! "$ans" =~ ^[Nn] ]]; then
    nohup /home/otisk/pi-icloud-sync.sh >/dev/null 2>&1 &
    echo "Started. It runs in the background; you'll get a phone alert only if something goes wrong."
  fi
else
  echo
  echo "Sign-in didn't work. Check the password and code, then run this again."
  echo "(If it keeps failing, Apple may have locked sign-ins for a few minutes: wait and retry.)"
fi
pause
