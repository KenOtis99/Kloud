#!/usr/bin/env python3
"""Cycles kloud's status on the 16x2 LCD: last sync, errors, free storage. Readings come from the dashboard.

The screen is mounted upside down, so text is turned 180 degrees (use --normal for a screen the right way up).
The screen can't rotate text itself. Letters that look the same upside down come from its built-in font; the rest are
drawn as custom characters, and it only holds 8 of those at once. So each page lists wordings, best first, and the
first one that fits is used.
"""
import json, sys, time, urllib.request
from datetime import datetime, timedelta

URL = "http://127.0.0.1:8090/api/metrics"
SECONDS = 5                                   # time per page
FLIP = "--normal" not in sys.argv

# Built-in characters that already read correctly when turned around ('\xff' is a solid block)
TURNED = {c: c for c in " HINOSXZ08-+=:%/\xff"} | {"6": "9", "9": "6"}
NEARLY = {"M": "W", "W": "M"}                 # close enough if there is no custom character left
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
    custom = (must + [c for c in used if c in NEARLY])[:8]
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
    short = {"File sharing": "SAMBA DOWN", "Tailscale": "TAILSCALE DOWN", "Drive watchdog": "WATCHDOG DOWN", "Scheduler": "CRON DOWN"}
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


def pages(m):
    if not m:
        return [("ERROR", "NO DATA")]
    now = datetime.fromisoformat(m["now"])
    out = [sync_page(m, now)]
    out += [("ERROR", e) for e in errors(m, now)] or [("NO ERRORS", "ALL OK")]
    if (m.get("drive") or {}).get("online"):
        out.append(storage_page(m["drive"]))
    return out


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


def main():
    import signal
    import lcd_hello as lcd
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        if problems := lcd.check():
            sys.exit("Wiring check failed, nothing sent:\n  " + "\n  ".join(problems))
        shown = None
        while True:
            lcd.start()                       # once per cycle: recovers from a glitch or a loose wire
            shown = None
            for page in pages(fetch()):
                if page != shown:
                    draw(lcd, page)
                    shown = page
                time.sleep(SECONDS)
    finally:
        lcd.lgpio.gpiochip_close(lcd.h)
        for g in [lcd.E, lcd.RS] + lcd.DATA:
            lcd.rest(g)


if __name__ == "__main__":
    main()
