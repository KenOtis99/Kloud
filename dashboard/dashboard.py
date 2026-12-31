#!/usr/bin/env python3
"""kloud status display: collects metrics on the Pi and serves them with the screen (index.html).

Standard library only, read-only, no sudo.   python3 dashboard.py [--host 127.0.0.1] [--port 8090]
             python3 dashboard.py --once     print one reading as JSON and exit
             python3 dashboard.py --pihole-password     save a Pi-hole app password, to show the share of blocked ads
"""
import argparse, functools, getpass, glob, gzip, json, os, re, socket, subprocess, threading, time, urllib.error, urllib.request
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = "http://127.0.0.1:8080"
APP_UNIT = "photo-gallery.service"
MOUNT = "/mnt/backup"
PHOTOS = MOUNT + "/mobile/iphone-photos"
SYNC_LOG = Path.home() / "icloudpd.log"
NIGHTS = 14
SERVICES = [("smbd.service", "File sharing"), ("tailscaled.service", "Tailscale"),
            ("photo-drive-watchdog.timer", "Drive watchdog"), ("cron.service", "Scheduler")]
PIHOLE = os.path.exists("/usr/bin/pihole-FTL")   # optional
if PIHOLE:
    SERVICES.append(("pihole-FTL.service", "Pi-hole"))
PIHOLE_API = "http://127.0.0.1/api"
PIHOLE_PASSWORD = Path.home() / ".config/kloud/pihole-password"
AD_DOMAIN = "doubleclick.net"                    # on Pi-hole's default list

state = {}
lock = threading.Lock()


def run(*cmd, timeout=20):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout.strip()


def read(path):
    return Path(path).read_text()


# --- collectors: each returns one section of the JSON -----------------------------------------
_cpu = _net = None


def system():
    global _cpu, _net
    f = [int(x) for x in read("/proc/stat").split("\n", 1)[0].split()[1:9]]
    now = (sum(f), f[3] + f[4])
    cpu = None
    if _cpu and now[0] > _cpu[0]:
        cpu = round(100 * (1 - (now[1] - _cpu[1]) / (now[0] - _cpu[0])), 1)
    _cpu = now
    mem = {k: int(v.split()[0]) * 1024 for k, v in
           (l.split(":") for l in read("/proc/meminfo").splitlines())}
    d = read("/proc/net/dev").split("eth0:")[1].split()
    t, rx, tx = time.monotonic(), int(d[0]), int(d[8])
    rate = [round((rx - _net[1]) / (t - _net[0])), round((tx - _net[2]) / (t - _net[0]))] if _net else [None, None]
    _net = (t, rx, tx)
    sd = os.statvfs("/")
    return {"uptime": float(read("/proc/uptime").split()[0]), "cpu": cpu, "cores": os.cpu_count(),
            "load": os.getloadavg()[2], "temp": int(read("/sys/class/thermal/thermal_zone0/temp")) / 1000,
            "mem_total": mem["MemTotal"], "mem_used": mem["MemTotal"] - mem["MemAvailable"],
            "sd_total": sd.f_blocks * sd.f_frsize, "sd_free": sd.f_bavail * sd.f_frsize,
            "rx": rate[0], "tx": rate[1]}


def power():
    v = int(run("vcgencmd", "get_throttled").split("=")[1], 16)
    return {"undervolt_now": bool(v & 1), "throttled_now": bool(v & 4), "undervolt_seen": bool(v & 0x10000)}


def app():
    out = {"up": False}
    try:
        t = time.monotonic()
        with urllib.request.urlopen(APP + "/health", timeout=8) as r:
            out.update(up=r.status == 200, photos=json.load(r).get("photos"))
        out["ms"] = round((time.monotonic() - t) * 1000)
        with urllib.request.urlopen(APP + "/api/status", timeout=8) as r:
            s = json.load(r)
        th = s["thumbs"]
        out["thumbs_pending"] = th["total"] - th["done"] - th["failed"]
        out["scanning"] = s["scan"]["running"]
    except (OSError, ValueError, KeyError):
        pass
    # Average CPU since the app started: shows a worker that is stuck in a loop.
    pid = run("systemctl", "show", "-p", "MainPID", "--value", APP_UNIT)
    if pid not in ("", "0"):
        f = read(f"/proc/{pid}/stat").rsplit(")", 1)[1].split()
        hz = os.sysconf("SC_CLK_TCK")
        age = float(read("/proc/uptime").split()[0]) - int(f[19]) / hz
        out.update(age=age, cpu_avg=round(100 * (int(f[11]) + int(f[12])) / hz / max(age, 1)))
    return out


def services():
    st = run("systemctl", "is-active", *[u for u, _ in SERVICES]).split("\n")
    return [{"name": n, "up": s == "active"} for (_, n), s in zip(SERVICES, st)]


def parse_sync(lines, runs):
    for line in lines:
        if " =====" not in line and "login has expired" not in line and "Authentication required" not in line:
            continue
        m = re.match(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (.*)", line)
        if not m:
            continue
        when, msg = m.groups()
        if "Starting sync" in msg:
            runs.append({"start": when, "end": None, "ok": None, "new": 0, "auth": False})
        elif runs and "Sync finished" in msg:
            n = re.search(r"(\d+) new files", msg)
            runs[-1].update(end=when, ok="SUCCESS" in msg, new=int(n[1]) if n else 0)
        elif runs:
            runs[-1]["auth"] = True
    return runs


@functools.lru_cache(maxsize=1)
def old_runs(path, mtime):
    with gzip.open(path, "rt", errors="replace") as f:
        return parse_sync(f, [])


def sync():
    """Per-night results from the sync log, plus the latest run."""
    first = str(datetime.now().date() - timedelta(days=NIGHTS - 1))
    runs = []
    # Streamed line by line; the rotated log is huge, so it is only read while its nights still matter.
    if SYNC_LOG.exists():
        with open(SYNC_LOG, errors="replace") as f:
            parse_sync(f, runs)
    old = Path(f"{SYNC_LOG}.1.gz")
    if (not runs or runs[0]["start"][:10] > first) and old.exists():
        runs = old_runs(old, old.stat().st_mtime) + runs
    days, today = [], datetime.now().date()
    for i in range(NIGHTS - 1, -1, -1):
        d = str(today - timedelta(days=i))
        r = [x for x in runs if x["start"].startswith(d) and x["end"]]
        days.append({"date": d, "new": sum(x["new"] for x in r), "failed": sum(not x["ok"] for x in r),
                     "ok": r[-1]["ok"] if r else None})
    good = [x for x in runs if x["ok"]]
    return {"last": runs[-1] if runs else None, "last_ok": good[-1]["end"] if good else None, "days": days}


def drive():
    """Raises if the drive is unplugged or unreadable; may hang on a dying disk (see 'age' in the JSON)."""
    dev = next((l.split()[0] for l in read("/proc/mounts").splitlines() if l.split()[1] == MOUNT), None)
    if not dev or not os.path.exists(dev):
        return {"online": False}
    try:
        with os.scandir(PHOTOS) as it:
            next(it, None)
        s = os.statvfs(MOUNT)
    except OSError:
        return {"online": False}
    return {"online": True, "total": s.f_blocks * s.f_frsize, "free": s.f_bavail * s.f_frsize}


def smart():
    """Latest reading that smartd (already running) wrote to its attribute log."""
    logs = glob.glob("/var/lib/smartmontools/attrlog.*.csv")
    if not logs:
        return {}
    path = max(logs, key=os.path.getmtime)
    with open(path, "rb") as f:
        f.seek(max(0, os.path.getsize(path) - 4096))
        line = f.read().decode().strip().splitlines()[-1]
    raw = {}
    for part in line.split("\t")[1:]:
        a = part.strip(" ;").split(";")
        if len(a) == 3:
            raw[int(a[0])] = int(a[2])
    return {"temp": raw[194] & 0xFF if 194 in raw else None, "hours": raw[9] & 0xFFFFFFFF if 9 in raw else None,
            "bad_sectors": raw.get(5, 0) + raw.get(197, 0) + raw.get(198, 0)}


def internet():
    try:
        t = time.monotonic()
        socket.create_connection(("1.1.1.1", 443), 5).close()
        return {"up": True, "ms": round((time.monotonic() - t) * 1000)}
    except OSError:
        return {"up": False}


_blocking = (0, None)


def blocks_ads():
    """Asks Pi-hole for an ad address: True if it answers 0.0.0.0, False if it gives a real one, None if unclear."""
    q = b"\x4b\x4c\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00"
    q += b"".join(bytes([len(p)]) + p.encode() for p in AD_DOMAIN.split(".")) + b"\x00\x00\x01\x00\x01"
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(5)
        try:
            s.sendto(q, ("127.0.0.1", 53))
            r = s.recv(1024)
        except OSError:
            return None
    if r[:2] != q[:2] or r[3] & 15 or not int.from_bytes(r[6:8], "big"):
        return None
    return r.endswith(b"\0\0\0\0")


_sid = _rejected = None


def pihole_get(path, sid=None, data=None):
    req = urllib.request.Request(PIHOLE_API + path, data and json.dumps(data).encode(), {"X-FTL-SID": sid} if sid else {})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.load(r)


def pihole_login(password):
    return pihole_get("/auth", data={"password": password})["session"]["sid"]


def pihole_stats():
    """Blocking on or off and percent blocked (last 24 hours), or None without a working app password."""
    global _sid, _rejected
    try:
        saved = PIHOLE_PASSWORD.stat().st_mtime
    except OSError:
        return None
    if saved == _rejected:                      # don't keep trying a wrong password
        return None
    for attempt in (1, 2):
        try:
            _sid = _sid or pihole_login(PIHOLE_PASSWORD.read_text().strip())
            on = pihole_get("/dns/blocking", _sid)["blocking"]
            pct = pihole_get("/stats/summary", _sid)["queries"]["percent_blocked"]
            return {"up": True, "blocking": {"enabled": True, "disabled": False}.get(on), "percent": round(pct, 1)}
        except urllib.error.HTTPError as e:
            if e.code != 401:
                return None
            if not _sid:
                _rejected = saved
                print("pihole: the saved app password was refused", flush=True)
                return None
            _sid = None                         # signed out, for example after a Pi-hole restart: sign in again
        except (OSError, ValueError, KeyError, TypeError):
            return None


def save_pihole_password():
    pw = getpass.getpass("Paste the Pi-hole app password (nothing shows), then press Enter: ").strip()
    try:
        sid = pihole_login(pw)
        pct = pihole_get("/stats/summary", sid)["queries"]["percent_blocked"]
        urllib.request.urlopen(urllib.request.Request(PIHOLE_API + "/auth", headers={"X-FTL-SID": sid}, method="DELETE"), timeout=8).close()
    except urllib.error.HTTPError as e:
        raise SystemExit("Pi-hole refused that password. Nothing was saved." if e.code == 401 else f"Pi-hole answered {e.code}. Nothing was saved.")
    except OSError as e:
        raise SystemExit(f"Could not reach Pi-hole: {e}. Nothing was saved.")
    PIHOLE_PASSWORD.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    PIHOLE_PASSWORD.unlink(missing_ok=True)
    with open(os.open(PIHOLE_PASSWORD, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        f.write(pw + "\n")
    print(f"Saved. Blocked in the last 24 hours: {pct:.0f}%. The displays pick it up within about a minute.")


def pihole():
    """Uses Pi-hole's own figures if there is an app password. Otherwise it checks from outside; that ad test shows up in
    the query log, so it only runs every 5 minutes."""
    global _blocking
    if not PIHOLE:
        return None
    try:
        socket.create_connection(("127.0.0.1", 53), 5).close()
    except OSError:
        _blocking = (0, None)
        return {"up": False, "blocking": None}
    if stats := pihole_stats():
        return stats
    if _blocking[1] is None or time.monotonic() - _blocking[0] > 290:
        _blocking = (time.monotonic(), blocks_ads())
    return {"up": True, "blocking": _blocking[1]}


def updates():
    n = sum("/" in l for l in run("apt", "list", "--upgradable", timeout=120).splitlines())
    return {"count": n, "reboot": os.path.exists("/run/reboot-required")}


COLLECTORS = {system: 5, power: 30, app: 30, services: 30, sync: 60, drive: 60, smart: 600,
              internet: 60, pihole: 60, updates: 6 * 3600}


def loop(fn, every):
    while True:
        try:
            value = fn()
        except Exception as e:  # one broken reading must not take the display down
            print(f"{fn.__name__}: {e!r}", flush=True)
            value = None
        with lock:
            state[fn.__name__] = {"at": time.time(), "every": every, "data": value}
        time.sleep(every)


def snapshot():
    with lock:
        s = dict(state)
    out = {"now": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")}
    for k, v in s.items():
        # A reading that stopped refreshing (e.g. hung on a dead disk) is reported as missing.
        out[k] = v["data"] if time.time() - v["at"] < v["every"] * 2 + 60 else None
    return out


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/api/metrics":
            body, kind = json.dumps(snapshot()).encode(), "application/json"
        elif self.path in ("/", "/index.html"):
            body, kind = (HERE / "index.html").read_bytes(), "text/html; charset=utf-8"
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8090)
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--pihole-password", action="store_true")
    a = ap.parse_args()
    if a.pihole_password:
        save_pihole_password()
        raise SystemExit
    for fn, every in COLLECTORS.items():
        threading.Thread(target=loop, args=(fn, every), daemon=True).start()
    if a.once:
        time.sleep(12)
        print(json.dumps(snapshot(), indent=1))
    else:
        ThreadingHTTPServer((a.host, a.port), Handler).serve_forever()
