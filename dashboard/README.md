# Kloud status display

One screen of health information, sized for an 800×480 LCD. It scales to larger screens and rearranges for phones.
It uses only Python's standard library, needs no `sudo`, and only reads.

## Install on the Pi

Follow step 5 of [the install guide](../docs/install.md#5-dashboard), then open `http://<pi-address>:8090`.

The firewall rules in `system/nftables.conf` already allow port 8090. `open-port.sh` adds it to an older copy of those rules
and to `ufw`; it assumes a `10.0.0.0/24` home network, so change that line for yours.

After changing `dashboard.py`, run `systemctl --user restart kloud-dashboard`. Changes to `index.html` only need a page
reload.

## What it shows

| Reading | Source | Refreshed |
|---|---|---|
| Processor, temperature, memory, SD card, uptime | `/proc`, `/sys` | 5 s |
| Photo app status and item count | its `/health` and `/api/status` | 30 s |
| Pi-hole running, blocking, percent blocked (LCD only) | its API with an app password; otherwise a test lookup of an ad address | 60 s; test lookup every 5 min |
| Services, power supply | `systemctl`, `vcgencmd` | 30 s |
| Storage used, sync history (14 days), internet | drive, `~/icloudpd.log`, a connection to 1.1.1.1 | 60 s |
| Drive temperature and bad sectors | the log `smartd` keeps | 10 min |
| Waiting software updates | `apt` | 6 h |

- **Yellow** marks something to look at: a failed sync, sign-in needed, over 75°C, a stopped service, a drive under 15% free.
- **Red** fills the screen for something serious: drive offline, under 5% free or with bad sectors, or the photo app down.
- A double yellow ring in the sync history means a try failed that day, even if a later one worked.
- The screen dims from 10 PM to 7 AM.

The rules are in `issues()` in `index.html`. Paths, services and timings are at the top and bottom of `dashboard.py`.

## Preview without a Pi

`python build_preview.py` writes `preview.html`, with buttons for each state. It uses `sample-snapshot.json`, or a real
reading if you save one with `python3 dashboard.py --once > snapshot.json` on the Pi. Git ignores `snapshot.json` and
`preview.html`, since a real reading describes your own server.

## Screens

The small text screen in [`lcd/`](../lcd) shows a few of these readings. To show this full page on an 800×480 screen,
the Pi would need a small full-screen browser setup, such as `cage` with Chromium, pointed at `http://localhost:8090`.
That isn't set up here.
