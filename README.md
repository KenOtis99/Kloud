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
| [`lcd/`](lcd) | Small screen on the Pi: last sync, errors, storage, processor and memory, Pi-hole, start-up and shutdown | systemd user service `kloud-lcd` |
| [Pi-hole](docs/install.md#8-pi-hole-optional) | Blocks ads for the devices that use it (optional, not part of this repo) | systemd service `pihole-FTL` |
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

## Build your own

**[docs/install.md](docs/install.md)** covers the whole build: parts, the values to change, and each step with a check that
it worked. The optional screen has its own guide with a wiring diagram in [lcd/README.md](lcd/README.md).

![LCD pages: last sync, errors, storage, processor and memory, Pi-hole, start-up and shutdown](docs/lcd-pages.png)

## When something goes wrong

| Problem | Try |
|---|---|
| "iCloud needs you to sign in again" (normal every couple of months) | `ssh -t otisk@kloud ~/icloud-login.sh`, or copy `icloud-sync/icloud-sign-in.cmd` to a Windows desktop and double-click it |
| Sync failed | `tail -50 ~/icloudpd.log` |
| Photo app is down | `systemctl status photo-gallery` and `journalctl -u photo-gallery -n 50` |
| Drive is offline | Check the USB cable, then `journalctl -t photo-drive-watchdog` |
| Dashboard is down | `systemctl --user status kloud-dashboard` |
| LCD is blank or garbled | Check for a loose wire, then `systemctl --user status kloud-lcd` |
| Websites stop loading on a device that uses Pi-hole | Is the Pi on? `systemctl status pihole-FTL`. Until it's fixed, set that device's DNS back to automatic. |
| LCD says `NO DATA` | The dashboard isn't answering: `systemctl --user status kloud-dashboard` |

## Known issue

If a thumbnail file exists but the database doesn't list it as done, `ensure_thumb()` in `photo-gallery/app.py` returns
early without recording it. The thumbnail workers then retry it forever, which uses about one processor core and stops
previews from being prepared in advance. The dashboard reports this as "Photo app is stuck on N thumbnails".
