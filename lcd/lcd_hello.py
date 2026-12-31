#!/usr/bin/env python3
"""Checks the GWT-C1627A-RGB wiring, then writes a hello message. Stops before driving any pin if it looks wrong.

Wiring:  LCD 4 RS->Pi 40   6 E->37   11 DB4->35   12 DB5->33   13 DB6->31   14 DB7->29   ground rail->Pi 14
Also: LCD 1, 5, 16 -> GND    LCD 2, 15 -> 5V    LCD 3 -> middle leg of the contrast knob
"""
import json, subprocess, sys, time, urllib.request
import lgpio

RS, E, DATA = 21, 26, [19, 13, 6, 5]          # GPIO numbers; DATA is DB4..DB7
PIN = {21: 40, 26: 37, 19: 35, 13: 33, 6: 31, 5: 29, 23: 16}
NAME = {21: "RS (LCD 4)", 26: "E (LCD 6)", 19: "DB4 (LCD 11)", 13: "DB5 (LCD 12)", 6: "DB6 (LCD 13)", 5: "DB7 (LCD 14)"}
h = lgpio.gpiochip_open(0)


def pull(g, how):
    """Make g an input with its internal pull 'pu', 'pd' or 'pn'. (lgpio doesn't reliably change pulls here.)"""
    subprocess.run(["pinctrl", "set", str(g), "ip", how], check=True)


def level(g):
    return int(subprocess.run(["pinctrl", "lev", str(g)], check=True, capture_output=True, text=True).stdout)


def rest(g):
    """Back to the pin's power-on setting."""
    pull(g, "pu" if g <= 8 else "pd")


def held(g):
    """Passive test: is something outside holding this pin 'high' or 'low'? None = nothing is."""
    pull(g, "pu"); time.sleep(.02); up = level(g)
    pull(g, "pd"); time.sleep(.02); down = level(g)
    rest(g)
    return "high" if up and down else "low" if not up and not down else None


def check():
    bad = []
    for g in DATA:
        if (s := held(g)) != "high":
            bad.append(f"Pi pin {PIN[g]} should be {NAME[g]}, but " + ("it is stuck low" if s else "no powered screen is detected there"))
    if held(RS) == "low":                      # high is fine: the screen pulls RS up weakly by itself
        bad.append(f"Pi pin {PIN[RS]} should be {NAME[RS]}, but something is holding it low")
    if s := held(E):
        bad.append(f"Pi pin {PIN[E]} should be {NAME[E]}, but something is holding it {s} (normal if the screen has no ground yet)")
    if s := held(23):
        bad.append(f"Pi pin 16 should be empty, but something is holding it {s} (the ground wire belongs on pin 14)")
    if bad:
        return bad
    # R/W test: raise E while the data pins are still inputs. If R/W isn't grounded the screen answers by
    # pulling data lines low; if it is grounded they just stay high.
    for g in DATA:
        pull(g, "pn")
    lgpio.gpio_claim_output(h, RS, 0); lgpio.gpio_claim_output(h, E, 0); time.sleep(.001)
    lgpio.gpio_write(h, E, 1); time.sleep(.001)
    talking = any(level(g) == 0 for g in DATA)
    lgpio.gpio_write(h, E, 0)
    return ["LCD pin 5 (R/W) doesn't look connected to GND"] if talking else []


def nibble(v):
    for i, g in enumerate(DATA):
        lgpio.gpio_write(h, g, v >> i & 1)
    lgpio.gpio_write(h, E, 1); time.sleep(5e-6)
    lgpio.gpio_write(h, E, 0); time.sleep(5e-5)


def send(v, rs=0):
    lgpio.gpio_write(h, RS, rs)
    nibble(v >> 4); nibble(v & 15)


def start():
    """Take over the data pins and run the screen's start-up sequence."""
    for g in DATA:
        lgpio.gpio_claim_output(h, g, 0)
    lgpio.gpio_write(h, RS, 0); time.sleep(.05)
    for wait in (.005, .001, .001):            # start-up sequence from the spec sheet
        nibble(3); time.sleep(wait)
    nibble(2)
    for c in (0x28, 0x08, 0x01):               # 4-bit, 2 lines; off; clear
        send(c); time.sleep(.003)
    send(0x06); send(0x0C)                     # left to right; on, no cursor


def show(*lines):
    start()
    for row, text in zip((0x80, 0xC0), lines):
        send(row)
        for ch in text[:16].center(16):
            send(ord(ch) if 32 <= ord(ch) < 126 else 63, 1)


def storage():
    try:
        with urllib.request.urlopen("http://127.0.0.1:8090/api/metrics", timeout=5) as r:
            return f"{json.load(r)['drive']['free'] / 1e9:.0f} GB free"
    except (OSError, ValueError, KeyError, TypeError):
        return "It works!"


if __name__ == "__main__":
    try:
        if problems := check():
            print("Not sending anything to the screen yet:")
            print("\n".join("  - " + p for p in problems))
            sys.exit(1)
        show("Hello kloud!", storage())
        print("Sent. If you only see blocks or a blank screen, turn the contrast knob slowly.\n"
              "Still nothing? Check that the red wire from LCD 4 is on Pi pin 40, not 39.")
    finally:
        lgpio.gpiochip_close(h)
        for g in [E, RS] + DATA:               # the screen keeps its text without us
            rest(g)
