@echo off
title kloud - sign in to iCloud
rem Signs the kloud server back in to iCloud for the nightly photo sync (needed every couple of months).
C:\Windows\System32\OpenSSH\ssh.exe -t otisk@kloud "~/icloud-login.sh"
if errorlevel 255 (
  echo.
  echo Could not reach kloud. Is the PC on the home network or Tailscale?
  pause
)
