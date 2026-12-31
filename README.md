# Kloud

A home photo server on a Raspberry Pi 4. It copies new iCloud photos to a USB drive every night, shows them in an
Apple Photos-style web app, and reports its own health on a status display.

![Status display with sample readings](docs/dashboard.png)

| Folder | What it does | Runs as |
|---|---|---|
| [`photo-gallery/`](photo-gallery) | Web app to browse, search and organise the photos (port 8080) | systemd service `photo-gallery` |
| [`icloud-sync/`](icloud-sync) | Nightly download of new iCloud photos, with phone alerts when it fails | cron, 3:00 AM |
| [`drive-watchdog/`](drive-watchdog) | Remounts the USB drive if it drops off, then restarts the app | systemd timer, every 2 minutes |
| [`dashboard/`](dashboard) | Status display: storage, sync history, uptime and Pi health (port 8090) | systemd user service `kloud-dashboard` |
| [`lcd/`](lcd) | Small screen on the Pi: last sync, errors and free storage | systemd user service `kloud-lcd` |
| [`system/`](system) | Firewall, file sharing and drive mount settings | |

```
iCloud ──3 AM──> icloud-sync ──> USB drive (/mnt/backup) ──> photo-gallery :8080 ──> phone, PC
                                   ^ drive-watchdog                 │
                                                       dashboard :8090 (reads all of the above) ──> lcd
```

> The iCloud sync is a one-way copy to a single drive. It protects against losing the phone or the iCloud account, but
> not against that drive failing. Keep a second copy of anything you can't lose.

## Security

Neither web page has a password. Anyone who can reach ports 8080 or 8090 can use them, so keep both on the home
network or a VPN such as Tailscale, and never forward them on your router.

Personal settings stay on the Pi, not in this repo:

| File on the Pi | Contents |
|---|---|
| `~/.config/kloud/icloud-user` | Apple ID email, one line |
| `~/.config/kloud/ntfy-topic` | Private [ntfy](https://ntfy.sh) topic for phone alerts (optional) |
| `~/.icloudpd/` | iCloud login session. Treat it like a password. |

## Install

Written for Raspberry Pi OS / Debian 13 and a user named `otisk`. For another user, change that name in
`photo-gallery.service`, the two iCloud scripts, the crontab line and the Samba share.

```bash
sudo apt install git python3-venv pipx ntfs-3g samba smartmontools curl nftables
git clone https://github.com/KenOtis99/Kloud.git ~/Kloud && cd ~/Kloud
```

### 1. Photo drive

Find the drive's UUID with `lsblk -f`, put it in the line from `system/fstab.example`, add that line to `/etc/fstab`, then:

```bash
sudo mkdir -p /mnt/backup && sudo systemctl daemon-reload && sudo mount /mnt/backup
mkdir -p /mnt/backup/mobile/iphone-photos
```

### 2. iCloud sync

```bash
pipx install icloudpd
mkdir -p ~/.config/kloud && chmod 700 ~/.config/kloud
echo "you@example.com" > ~/.config/kloud/icloud-user
echo "some-long-random-name" > ~/.config/kloud/ntfy-topic     # optional; subscribe to it in the ntfy app
install -m 755 icloud-sync/*.sh ~/
~/icloud-login.sh                                             # Apple ID password, then the 6-digit code
```

Add this line with `crontab -e`:

```
0 3 * * * /home/otisk/pi-icloud-sync.sh >> /home/otisk/icloudpd.log 2>&1
```

Weeknight runs stop after 100 photos they already have. Sunday's run checks the whole library, and
`~/pi-icloud-sync.sh --full` does that on demand. The sync refuses to run if the drive isn't mounted, so it can't fill
the SD card.

### 3. Photo app

```bash
sudo mkdir -p /opt/photo-gallery && sudo chown $USER: /opt/photo-gallery
cp -r photo-gallery/. /opt/photo-gallery/
python3 -m venv /opt/photo-gallery/venv
/opt/photo-gallery/venv/bin/pip install -r /opt/photo-gallery/requirements.txt
sudo cp photo-gallery/photo-gallery.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now photo-gallery
```

Open `http://<pi-address>:8080`. The first scan and thumbnails take a while on a large library. The app never changes
the original photos. Optional settings go in the service file as `Environment=` lines:

| Setting | Default | Meaning |
|---|---|---|
| `PHOTOS_ROOT` | `/mnt/backup/mobile/iphone-photos` | Photos to show |
| `CACHE_DIR` | `/opt/photo-gallery/cache` | Database and thumbnails |
| `PREVIEW_DIR` | `.kloud-cache/previews` on the photo drive | Full-screen previews |
| `PREVIEW_CACHE_MB` | `40000` | Space limit for previews |
| `PREVIEW_PRERENDER` | `1` | `0` makes previews only when opened |
| `SCAN_INTERVAL` | `1800` | Seconds between checks for new photos |
| `SCAN_WORKERS`, `THUMB_WORKERS` | `4`, `2` | Parallel jobs |
| `GEOCODE` | `1` | `0` turns off place names |

The interface is prebuilt in `static/`. To change it, see [`react-source/README.md`](photo-gallery/react-source/README.md).

### 4. Drive watchdog

Put your drive's UUID in `drive-watchdog/photo-drive-watchdog.sh` first.

```bash
sudo install -m 755 drive-watchdog/photo-drive-watchdog.sh /usr/local/sbin/
sudo cp drive-watchdog/*.service drive-watchdog/*.timer /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now photo-drive-watchdog.timer
```

### 5. Status display

See [`dashboard/README.md`](dashboard/README.md).

### 6. LCD screen (optional)

See [`lcd/README.md`](lcd/README.md) for the wiring and setup.

### 7. Firewall and file sharing

Read `system/nftables.conf` before using it: it blocks every incoming connection it doesn't list. It allows SSH, plus
both web pages and file sharing from private network addresses and Tailscale.

```bash
sudo cp system/nftables.conf /etc/nftables.conf && sudo nft -c -f /etc/nftables.conf   # check only
sudo systemctl enable nftables && sudo nft -f /etc/nftables.conf                       # apply
```

If `ufw` is also on, ports must be opened there too. For the Samba share, follow `system/smb-backup-share.conf`.

## When something goes wrong

| Problem | Try |
|---|---|
| "iCloud needs you to sign in again" (normal every couple of months) | `ssh -t otisk@kloud ~/icloud-login.sh`, or copy `icloud-sync/icloud-sign-in.cmd` to a Windows desktop and double-click it |
| Sync failed | `tail -50 ~/icloudpd.log` |
| Photo app is down | `systemctl status photo-gallery` and `journalctl -u photo-gallery -n 50` |
| Drive is offline | Check the USB cable, then `journalctl -t photo-drive-watchdog` |
| Dashboard is down | `systemctl --user status kloud-dashboard` |
| LCD is blank or garbled | Check for a loose wire, then `systemctl --user status kloud-lcd` |
| LCD says `NO DATA` | The dashboard isn't answering: `systemctl --user status kloud-dashboard` |

## Known issue

If a thumbnail file exists but the database doesn't list it as done, `ensure_thumb()` in `photo-gallery/app.py` returns
early without recording it. The thumbnail workers then retry it forever, which uses about one processor core and stops
previews from being prepared in advance. The dashboard reports this as "Photo app is stuck on N thumbnails".
