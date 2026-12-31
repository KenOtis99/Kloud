#!/usr/bin/env python3
"""Cycles kloud's status on the 16x2 LCD: last sync, errors, free storage, processor and memory, Pi-hole. Also says when
the Pi is starting, restarting or shutting down. Readings come from the dashboard.

The screen is mounted upside down, so text is turned 180 degrees (use --normal for a screen the right way up).
The screen can't rotate text itself. Letters that look the same upside down come from its built-in font; the rest are
drawn as custom characters, and it only holds 8 of those at once. So each page lists wordings, best first, and the
first one that fits is used.
"""
import json, subprocess, sys, time, urllib.request
from datetime import datetime, timedelta

URL = "http://127.0.0.1:8090/api/metrics"
SECONDS = 5                                   # time per page
PAGES = ["sync", "errors", "storage", "system", "pihole"]   # remove or reorder to choose what is shown
FLIP = "--normal" not in sys.argv

# Built-in characters that already read correctly when turned around ('\xff' is a solid block)
TURNED = {c: c for c in " HINOSXZ08-+=:%/\xff"} | {"6": "9", "9": "6"}
NEARLY = {"P": "d", "M": "W", "W": "M"}       # close enough if there is no custom character left; first gets priority
FONT = {k: [int(x, 2) for x in v.split()] for k, v in {
    "A": "01110 10001 10001 10001 11111 10001 10001", "B": "11110 10001 10001 11110 10001 10001 11110",
    "C": "01110 10001 10000 10000 10000 10001 01110", "D": "11100 10010 10001 10001 10001 10010 11100",
    "E": "11111 10000 10000 11110 10000 10000 11111", "F": "11111 10000 10000 11110 10000 10000 10000",
    "G": "01110 10001 10000 10111 10001 10001 01111", "J": "00111 00010 00010 00010 00010 10010 01100",
    "K": "10001 10010 10100 11000 10100 10010 10001", "L": "10000 10000 10000 10000 10000 10000 11111",
    "M": "10001 11011 10101 10101 10001 10001 10001", "P": "11110 10001 10001 11110 10000 10000 10000",
    "Q": "01110 10001 10001 10001 10101 10010 01101", "R": "11110 10001 10001 11110 10100 10010 10001",
    "T": "11111 00100 00100 00100 00100 00100 00100", "U": "10001 10001 10001 10001 10001 10001 01110",
    "V": "10001 10001 10001 10001 10001 01010 00100", "W": "10001 10001 10001 10101 10101 10101 01010",
    "Y": "10001 10001 10001 01010 00100 00100 00100", "1": "00100 01100 00100 00100 00100 00100 01110",
    "2": "01110 10001 00001 00010 00100 01000 11111", "3": "11111 00010 00100 00010 00001 10001 01110",
    "4": "00010 00110 01010 10010 11111 00010 00010", "5": "11111 10000 11110 00001 00001 10001 01110",
    "7": "11111 00001 00010 00100 01000 01000 01000", ".": "00000 00000 00000 00000 00000 01100 01100"}.items()}


def turn(rows):
    """A 5x7 glyph rotated 180 degrees, as the 8 rows of a custom character."""
    return [int(f"{r:05b}"[::-1], 2) for r in reversed(rows)] + [0]


def layout(top, bottom=""):
    """(custom glyphs, first row codes, second row codes) for a page, or None if it doesn't fit."""
    lines = [top.center(16), bottom.center(16)]
    if any(len(l) > 16 for l in lines):
        return None
    if not FLIP:
        return [], *([ord(c) for c in l] for l in lines)
    used = sorted(set("".join(lines)) - TURNED.keys())
    if any(c not in FONT for c in used):
        return None
    must = [c for c in used if c not in NEARLY]
    if len(must) > 8:
        return None
    custom = (must + [c for c in NEARLY if c in used])[:8]
    code = lambda c: custom.index(c) if c in custom else ord(TURNED.get(c) or NEARLY[c])
    return [turn(FONT[c]) for c in custom], *([code(c) for c in reversed(l)] for l in reversed(lines))


def first_fit(*pages):
    return next(p for p in pages if layout(*p))


def errors(m, now):
    """Same rules as issues() in the dashboard's index.html."""
    s, a, d, y, p = (m.get(k) or {} for k in ("system", "app", "drive", "sync", "power"))
    out = []
    if not d.get("online"):
        out.append("DRIVE OFFLINE")
    elif d["free"] / d["total"] < .15:
        out.append("DRIVE FULL")
    if a and not a.get("up"):
        out.append("APP DOWN")
    if (m.get("smart") or {}).get("bad_sectors"):
        out.append("DRIVE FAILING")
    last = y.get("last")
    if last:
        ok = y.get("last_ok")
        if last["ok"] is False:
            out.append("ICLOUD SIGN IN" if last["auth"] else "SYNC FAILED")
        elif not ok or now - datetime.fromisoformat(ok) > timedelta(hours=30):
            out.append("SYNC OVERDUE")
    if p.get("undervolt_now"):
        out.append("WEAK POWER")
    if p.get("throttled_now") or s.get("temp", 0) >= 75:
        out.append("PI TOO HOT")
    if s and s["sd_free"] / s["sd_total"] < .1:
        out.append("SD CARD FULL")
    if s and s["mem_used"] / s["mem_total"] > .9:
        out.append("MEMORY FULL")
    short = {"File sharing": "SAMBA DOWN", "Tailscale": "TAILSCALE DOWN", "Drive watchdog": "WATCHDOG DOWN", "Scheduler": "CRON DOWN",
             "Pi-hole": "PI-HOLE DOWN"}
    out += [short.get(v["name"], "SERVICE DOWN") for v in m.get("services") or [] if not v["up"]]
    if (m.get("internet") or {}).get("up") is False:
        out.append("NO INTERNET")
    if a.get("age", 0) > 6 * 3600 and a.get("cpu_avg", 0) > 50:
        out.append("PHOTO APP STUCK")
    return out


def sync_page(m, now):
    ok = (m.get("sync") or {}).get("last_ok")
    if not ok:
        return "LAST SYNC", "NONE"
    t = datetime.fromisoformat(ok)
    clock, date = f"{t.hour % 12 or 12}:{t:%M} {'AM' if t.hour < 12 else 'PM'}", f"{t.month}-{t.day}"
    if t.date() == now.date():
        return first_fit(("LAST SYNC", "TODAY " + clock), ("SYNC TODAY", clock), ("LAST SYNC", clock), ("SYNC", clock))
    return first_fit(("LAST SYNC", f"{t:%b}".upper() + f" {t.day} {clock}"), ("LAST SYNC", f"{date} {clock}"),
                     (f"SYNC {date}", clock), ("LAST SYNC", date), ("SYNC", date))


def storage_page(d):
    used = 1 - d["free"] / d["total"]
    n = min(16, max(0, round(used * 16)))
    bar = "\xff" * n + "-" * (16 - n)         # solid = used
    return first_fit((f"{d['free'] / 1e9:.0f} GB FREE", bar), (f"{d['free'] / 1e12:.1f} TB FREE", bar), (f"{d['free'] / 1e12:.0f} TB FREE", bar))


def system_page(s):
    """Processor and memory in use, each with a 7-character bar."""
    def line(name, share):
        if share is None:                     # the first reading after the dashboard starts has no processor figure
            return f"{name}  --%        "
        n = min(7, max(0, round(share * 7)))
        return f"{name} {min(100, max(0, share * 100)):>3.0f}% " + "\xff" * n + "-" * (7 - n)
    cpu = s.get("cpu")
    return line("CPU", None if cpu is None else cpu / 100), line("MEM", s["mem_used"] / s["mem_total"])


def pihole_page(p):
    if p["up"] and p["blocking"] and p.get("percent") is not None:      # needs the app password; last 24 hours
        return "PI-HOLE", f"BLOCKED {p['percent']:.0f}%"
    return "PI-HOLE", "DOWN" if not p["up"] else {True: "ADS BLOCKED", False: "PAUSED"}.get(p["blocking"], "RUNNING")


def pages(m):
    if not m:
        return [("ERROR", "NO DATA")]
    now = datetime.fromisoformat(m["now"])
    out = []
    for name in PAGES:
        if name == "sync":
            out.append(sync_page(m, now))
        elif name == "errors":
            out += [("ERROR", e) for e in errors(m, now)] or [("NO ERRORS", "ALL OK")]
        elif name == "storage" and (m.get("drive") or {}).get("online"):
            out.append(storage_page(m["drive"]))
        elif name == "system" and m.get("system"):
            out.append(system_page(m["system"]))
        elif name == "pihole" and m.get("pihole"):    # only if Pi-hole is installed
            out.append(pihole_page(m["pihole"]))
    return out or [("ERROR", "NO DATA")]


def fetch():
    try:
        with urllib.request.urlopen(URL, timeout=5) as r:
            return json.load(r)
    except (OSError, ValueError):
        return None


def draw(lcd, page):
    glyphs, one, two = layout(*page)
    lcd.send(0x08)                            # blank while the custom characters change
    lcd.send(0x40)
    for g in glyphs:
        for row in g:
            lcd.send(row, 1)
    for addr, row in ((0x80, one), (0xC0, two)):
        lcd.send(addr)
        for c in row:
            lcd.send(c, 1)
    lcd.send(0x0C)


STARTING = "STARTING UP"
READY = ("KLOUD IS READY", "")
RESTARTING = ("RESTARTING", "BACK SOON")
SHUTDOWN = ("SHUTTING DOWN", "WAIT TO UNPLUG")


def just_booted():
    with open("/proc/uptime") as f:
        return float(f.read().split()[0]) < 300


def waiting_for(m):
    """What the Pi is still starting, or None once everything is up."""
    if not m or (m.get("system") or {}).get("cpu") is None:
        return "STATS"
    if not (m.get("drive") or {}).get("online"):
        return "HARD DISK"
    if not (m.get("app") or {}).get("up"):
        return "PHOTO APP"


def boot_screen(lcd, limit=180):
    """Show start-up progress. Gives up after `limit` seconds so the normal pages can show what is wrong."""
    lcd.start()
    shown, end = None, time.monotonic() + limit
    while True:
        step = waiting_for(fetch())
        page = (STARTING, step) if step else READY
        if page != shown:
            draw(lcd, page)
            print(*page, flush=True)
            shown = page
        if not step or time.monotonic() > end:
            return time.sleep(3)
        time.sleep(2)


def goodbye():
    """The message to leave on the screen if the whole Pi is going down, or None if only this program is stopping."""
    def ask(*args):
        try:
            return subprocess.run(["systemctl", *args], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.TimeoutExpired):
            return ""
    if ask("is-system-running").strip() != "stopping":
        return None
    return RESTARTING if "reboot.target" in ask("list-jobs", "--no-legend", "--plain") else SHUTDOWN


def main():
    import signal
    import lcd_hello as lcd
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    wired = False
    try:
        if problems := lcd.check():
            sys.exit("Wiring check failed, nothing sent:\n  " + "\n  ".join(problems))
        wired = True
        if just_booted():
            boot_screen(lcd)
        while True:
            lcd.start()                       # once per cycle: recovers from a glitch or a loose wire
            shown = None
            for page in pages(fetch()):
                if page != shown:
                    draw(lcd, page)
                    shown = page
                time.sleep(SECONDS)
    except SystemExit:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        if wired and (page := goodbye()):       # the screen keeps this until the Pi restarts or is unplugged
            lcd.start()
            draw(lcd, page)
            print(*page, flush=True)
        raise
    finally:
        lcd.lgpio.gpiochip_close(lcd.h)
        for g in [lcd.E, lcd.RS] + lcd.DATA:
            lcd.rest(g)


if __name__ == "__main__":
    main()
