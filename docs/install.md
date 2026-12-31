# Build your own kloud

Follow the steps in order. Each ends with a **Check**; don't go on until it passes. Steps 1 to 3 are the core, and
the rest can be added in any order, except that the LCD needs the dashboard.

## What you need

| Part | This build uses | Notes |
|---|---|---|
| Computer | Raspberry Pi 4 Model B, 4 GB | |
| Power supply | USB-C | Get one rated 5V 3A, as Raspberry Pi recommends. A weak supply can make USB drives drop off. |
| SD card | 16 GB | About half is used |
| Photo drive | 2 TB USB hard drive, NTFS | Any size that holds your library |
| Network | Ethernet cable | Wi-Fi works, but the first sync is slower |
| Screen (optional) | GWT-C1627A-RGB V1.1 | Parts list in [`lcd/README.md`](../lcd/README.md) |

Software on this build: 64-bit Raspberry Pi OS based on Debian 13 (trixie), Python 3.13, icloudpd 1.37.1.

You also need an iCloud account with **Advanced Data Protection off** and, on the iPhone, *Settings > [your name] >
iCloud > Access iCloud Data on the Web* turned **on**. iCloud downloads don't work otherwise.

## 0. Prepare the Pi

1. Write **Raspberry Pi OS Lite (64-bit)** to the SD card with Raspberry Pi Imager. In its settings, set the hostname to
   `kloud`, create a user, turn on SSH and set your time zone. The sync and the dashboard use local time.
2. Start the Pi, connect with `ssh <user>@kloud.local`, then:

```bash
sudo apt update && sudo apt full-upgrade -y
sudo apt install -y git python3-venv pipx ntfs-3g samba smartmontools curl nftables cron
git clone https://github.com/KenOtis99/Kloud.git ~/Kloud && cd ~/Kloud
```

3. The files assume a user called `otisk`. If yours is different, change them all at once:

```bash
sed -i "s/otisk/$USER/g" photo-gallery/photo-gallery.service icloud-sync/* system/smb-backup-share.conf
```

**Check:** `timedatectl` shows your time zone, and `grep -rn otisk photo-gallery/*.service icloud-sync system` prints
nothing (unless that is your user name).

### Values to change

| Value | Where | How to find yours |
|---|---|---|
| User name `otisk` | the files in the command above | `whoami` |
| `YOUR-DRIVE-UUID` | `system/fstab.example`, `drive-watchdog/photo-drive-watchdog.sh` | `lsblk -f` |
| `uid=1000,gid=1000` | `system/fstab.example` | `id` |
| `10.0.0.0/24` | `dashboard/open-port.sh`, only if you use `ufw` | `ip route` |

## 1. Photo drive

> These steps don't format anything. If you need to format a drive, that erases it, so copy anything you want first.

```bash
lsblk -f                                   # find the drive's UUID (the big ntfs partition)
sudo mkdir -p /mnt/backup
sudo nano /etc/fstab                       # add the line from system/fstab.example, with your UUID
sudo systemctl daemon-reload && sudo mount /mnt/backup
mkdir -p /mnt/backup/mobile/iphone-photos
```

This build uses NTFS so the drive can also be read on Windows. For ext4, use `ext4 defaults,nofail 0 2` in place of
`ntfs-3g defaults,...`, make your user the owner of the folder, and remove the `ntfsfix` retry from the watchdog. That
variation hasn't been tested here.

**Check:** `findmnt /mnt/backup` shows the drive, and `touch /mnt/backup/test && rm /mnt/backup/test` gives no error.

## 2. iCloud sync

```bash
pipx install icloudpd
mkdir -p ~/.config/kloud && chmod 700 ~/.config/kloud
echo "you@example.com" > ~/.config/kloud/icloud-user          # your Apple ID
install -m 755 icloud-sync/*.sh ~/
~/icloud-login.sh                                             # Apple ID password, then the 6-digit code
```

For alerts on your phone (optional), install the [ntfy](https://ntfy.sh) app, make up a long random topic name, subscribe
to it in the app and save it on the Pi. Anyone who knows the name can read the alerts, so treat it like a password.

```bash
echo "some-long-random-name" > ~/.config/kloud/ntfy-topic
```

Run it nightly by adding this line with `crontab -e`, with your user name in both paths:

```
0 3 * * * /home/otisk/pi-icloud-sync.sh >> /home/otisk/icloudpd.log 2>&1
```

Download everything once, which can take many hours, by running `nohup ~/pi-icloud-sync.sh --full >/dev/null 2>&1 &`.

Nightly runs stop after 100 photos they already have. Sunday's run checks the whole library. The sync refuses to run if
the drive isn't mounted, so it can't fill the SD card.

**Check:** `tail ~/icloudpd.log` shows downloads, and files appear in `/mnt/backup/mobile/iphone-photos`.

## 3. Photo app

```bash
sudo mkdir -p /opt/photo-gallery && sudo chown $USER: /opt/photo-gallery
cp -r photo-gallery/. /opt/photo-gallery/
python3 -m venv /opt/photo-gallery/venv
/opt/photo-gallery/venv/bin/pip install -r /opt/photo-gallery/requirements.txt
sudo cp photo-gallery/photo-gallery.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now photo-gallery
```

**Check:** `curl localhost:8080/health` answers `{"photos":...,"status":"ok"}`. Then open `http://kloud.local:8080` on
your phone or PC. The first scan and thumbnails take a while on a large library.

The app never changes the original photos. Optional settings go in the service file as `Environment=` lines:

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

The interface is prebuilt in `static/`. To change it, see
[`react-source/README.md`](../photo-gallery/react-source/README.md).

## 4. Drive watchdog

Put your drive's UUID in `drive-watchdog/photo-drive-watchdog.sh`, then:

```bash
sudo install -m 755 drive-watchdog/photo-drive-watchdog.sh /usr/local/sbin/
sudo cp drive-watchdog/*.service drive-watchdog/*.timer /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now photo-drive-watchdog.timer
```

**Check:** `systemctl list-timers photo-drive-watchdog.timer` shows a next run within 2 minutes, and
`sudo /usr/local/sbin/photo-drive-watchdog.sh` prints nothing, which means the drive is healthy.

## 5. Dashboard

```bash
mkdir -p ~/kloud-dashboard ~/.config/systemd/user
cp dashboard/dashboard.py dashboard/index.html dashboard/open-port.sh ~/kloud-dashboard/
cp dashboard/kloud-dashboard.service ~/.config/systemd/user/
loginctl enable-linger                     # start at boot, without logging in
systemctl --user daemon-reload && systemctl --user enable --now kloud-dashboard
```

**Check:** open `http://kloud.local:8090`. If it loads on the Pi (`curl -I localhost:8090`) but not from your PC, a
firewall is blocking it; see step 7.

## 6. LCD screen (optional)

Wire and install it with [`lcd/README.md`](../lcd/README.md).

## 7. Firewall and file sharing

`system/nftables.conf` blocks every incoming connection it doesn't list. It allows SSH, plus both web pages and file
sharing from private network addresses, and everything over Tailscale. Read it first, and keep a second SSH window open
while you apply it, so you can undo it if you get locked out.

```bash
sudo nft -c -f system/nftables.conf                       # check only; no output means it's fine
sudo cp system/nftables.conf /etc/nftables.conf
sudo systemctl enable nftables && sudo nft -f /etc/nftables.conf
```

If you also use `ufw`, open the ports there too: `sudo ufw allow from <your network> to any port 8080 proto tcp`, and the
same for 8090. `dashboard/open-port.sh` is only for adding port 8090 to an older copy of these firewall rules.

To reach the drive from a PC, follow the notes in `system/smb-backup-share.conf`.

**Check:** both web pages still open from your PC, and a **new** SSH connection works.

## 8. Pi-hole (optional)

[Pi-hole](https://pi-hole.net) blocks ads and trackers for every device that uses it for DNS. Install it with its own
installer ([instructions](https://docs.pi-hole.net/main/basic-install/)) and note the admin password it shows at the end.

1. The firewall from step 7 blocks Pi-hole, so its admin page won't open from other devices until you allow it:

```bash
sudo bash system/open-pihole.sh            # DNS and admin page, home network and Tailscale only
```

2. In your router, reserve the Pi's current address so it never changes.
3. Set DNS to the Pi's address (`hostname -I`) on **one device** first. Don't add a second DNS server, or ads can get through
   it. Once that works, change it on the router for the whole house, if your router allows it.
4. To show the share of blocked ads on the LCD, open *Settings > Web interface / API* in the admin page, create an **app
   password**, then save it on the Pi. It is checked first and stored in a file only your user can read:

```bash
python3 ~/kloud-dashboard/dashboard.py --pihole-password
```

Devices that use Pi-hole can't load websites while the Pi is off. Its query log lists the sites each device looks up, for 91
days by default, so tell the people who share your network.

**Check:** `http://<pi-address>/admin` opens from your PC, and `nslookup doubleclick.net <pi-address>` answers `0.0.0.0`.

## 9. Restart test

```bash
sudo reboot
```

**Check:** within about two minutes, both pages load again without logging in to the Pi, and this lists no failures:

```bash
systemctl --failed; systemctl --user --failed
systemctl is-active photo-gallery photo-drive-watchdog.timer; systemctl --user is-active kloud-dashboard
```

## Updating later

`cd ~/Kloud && git pull`, then copy the part that changed and restart it:

| Part | Commands |
|---|---|
| Photo app | `cp -r photo-gallery/. /opt/photo-gallery/ && sudo systemctl restart photo-gallery` |
| iCloud sync | `install -m 755 icloud-sync/*.sh ~/` |
| Dashboard | `cp dashboard/{dashboard.py,index.html} ~/kloud-dashboard/ && systemctl --user restart kloud-dashboard` |
| LCD | `cp lcd/lcd_*.py ~/kloud-lcd/ && systemctl --user restart kloud-lcd` |

If `git pull` complains about your own edits, run `git stash`, `git pull`, then `git stash pop`.

## What has been tested

Tested on the Pi from a fresh clone: installing the photo app's Python packages, running it on sample pictures, taking a
dashboard reading, and checking the service files and scripts for errors. Starting after a restart was confirmed on the
working system. The whole guide has **not** been followed from start to finish on a blank SD card.
