"""Runs on any PC: checks every possible page fits, then draws pages through the fake screen, as seen upside down.

Usage: python test_status.py [snapshot.json] [picture.png]   (needs Pillow)
"""
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__)); sys.path[:0] = [here, os.path.dirname(here)]
import copy, datetime as D
import lcd_status as S
args = sys.argv[1:] + [None, None]
snap = json.load(open(args[0] or os.path.join(here, "../../dashboard/sample-snapshot.json"), encoding="utf-8")); now = D.datetime.fromisoformat(snap["now"])
n = 0
for day in range(0, 366):
    for minute in range(0, 1440, 7 if day else 1):
        t = now.replace(hour=0, minute=0, second=0) - D.timedelta(days=day) + D.timedelta(minutes=minute)
        assert S.layout(*S.sync_page({"sync": {"last_ok": str(t)}}, now)); n += 1
for gb in range(0, 20000): assert S.layout(*S.storage_page({"free": gb * 1e9, "total": 20e12})); n += 1
for cpu in [None, *range(0, 101)]:
    for mem in range(0, 101):
        p = S.system_page({"cpu": cpu, "mem_used": mem, "mem_total": 100}); assert S.layout(*p) and len(p[0]) == len(p[1]) == 16, p; n += 1
bad = copy.deepcopy(snap); past = {"online": True, "free": 1, "total": 100}
bad.update(drive=past, smart={"bad_sectors": 3}, power={"undervolt_now": True, "throttled_now": True}, internet={"up": False},
           app={"up": False, "age": 1e6, "cpu_avg": 99}, services=[{"name": x["name"], "up": False} for x in snap["services"]])
bad["system"].update(sd_free=0, mem_used=99, mem_total=100); bad["sync"]["last"].update(ok=False, auth=True)
b2 = copy.deepcopy(bad); b2["drive"] = {"online": False}; b2["sync"]["last"]["auth"] = False
b3 = copy.deepcopy(snap); b3["sync"]["last_ok"] = "2026-12-20 03:00:00"
seen = {p for m in (bad, b2, b3, snap, None) for p in S.pages(m)}
for p in seen: assert S.layout(*p), p
print(f"{n} sync/storage pages fit; {len(seen)} others fit:", sorted(x[1] for x in seen if x[0] == "ERROR"))

holes = [S.pihole_page({"up": u, "blocking": b}) for u, b in ((True, True), (True, False), (True, None), (False, None))]
assert [p[1] for p in holes] == ["ADS BLOCKED", "PAUSED", "RUNNING", "DOWN"] and all(S.layout(*p) for p in holes)
for i in range(101): assert S.layout(*S.pihole_page({"up": True, "blocking": True, "percent": i})); n += 1
holes += [S.pihole_page({"up": True, "blocking": True, "percent": x}) for x in (23.4, 47, 8.2, 100)]
assert holes[-4][1] == "BLOCKED 23%"
assert not any(p[0] == "PI-HOLE" for p in S.pages({**snap, "pihole": None})) and holes[0] in S.pages({**snap, "pihole": {"up": True, "blocking": True}})
assert ("ERROR", "PI-HOLE DOWN") in S.pages({**snap, "services": [{"name": "Pi-hole", "up": False}]}) and S.layout("ERROR", "PI-HOLE DOWN")
messages = [(S.STARTING, x) for x in ("STATS", "HARD DISK", "PHOTO APP")] + [S.READY, S.RESTARTING, S.SHUTDOWN]
for p in messages: assert S.layout(*p), p
# start-up order: no dashboard, no processor figure yet, drive missing, app down, all up
a, b, c = (copy.deepcopy(snap) for _ in range(3))
a["system"]["cpu"] = None; b["drive"] = {"online": False}; c["app"] = {"up": False}
assert [S.waiting_for(m) for m in (None, a, b, c, snap)] == ["STATS", "STATS", "HARD DISK", "PHOTO APP", None]

import lcd_hello as lcd, lgpio
S.time.sleep = lambda s: None                 # the fake screen needs no waiting
assert not lcd.check()
from PIL import Image
shots = S.pages(snap) + holes + [("ERROR", "PI-HOLE DOWN")] + messages + [("ERROR", "DRIVE OFFLINE"), ("ERROR", "PHOTO APP STUCK"), ("LAST SYNC", "DEC 30 3:00 AM"),
    S.system_page({"cpu": 100, "mem_used": 57, "mem_total": 100}), S.system_page({"cpu": None, "mem_used": 9, "mem_total": 100})]
out = Image.new("L", (16 * 6 * 6 + 20, len(shots) * 130), 40)
for i, p in enumerate(shots):
    lcd.start(); S.draw(lcd, p)
    im = Image.new("L", (96, 18), 0)
    for r, a in enumerate((0, 64)):
        for c in range(16):
            for y, bits in enumerate(lgpio.glyph(lgpio.ram.get(a + c, 32), S)):
                for x in range(5):
                    if bits >> (4 - x) & 1: im.putpixel((c * 6 + x, r * 9 + y), 255)
    out.paste(im.rotate(180).resize((576, 108), 0), (10, i * 130 + 10))
out.save(args[1] or os.path.join(here, "pages.png"))
