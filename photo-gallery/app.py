#!/usr/bin/env python3
"""
kloud — a self-hosted, Apple Photos–style library for the iCloud photos that
icloudpd syncs onto the Pi.

What it does:
  * Indexes PHOTOS_ROOT into SQLite (EXIF date/time, GPS, camera, dimensions,
    Live Photo pairing, standalone videos, screenshots, selfies, panoramas).
  * Reverse-geocodes GPS offline with GeoNames data (downloaded once).
  * Pre-renders WebP thumbnails in the background (native HEIC via
    pillow-heif) and renders full-screen previews on demand with an LRU cap.
  * Stores favorites, hidden items and albums. Originals are never modified.
  * Rescans automatically so new icloudpd downloads show up on their own.

Run directly for testing:
    python3 app.py

In production it runs under waitress via photo-gallery.service:
    waitress-serve --host=0.0.0.0 --port=8080 --threads=4 app:app
"""

import calendar
import csv
import gzip
import hashlib
import io
import json
import math
import mimetypes
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import urllib.request
import zipfile
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from flask import Flask, Response, abort, jsonify, request, send_file
from PIL import Image, ImageOps

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
    HAVE_HEIF = True
except ImportError:  # fall back to the heif-convert CLI
    HAVE_HEIF = False

try:
    import imageio_ffmpeg

    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:
    FFMPEG = shutil.which("ffmpeg")

# ---------------------------------------------------------------------------
# Configuration — override any of these with environment variables
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
PHOTOS_ROOT = Path(os.environ.get("PHOTOS_ROOT", "/mnt/backup/mobile/iphone-photos")).resolve()
CACHE_DIR = Path(os.environ.get("CACHE_DIR", "/opt/photo-gallery/cache")).resolve()
STATIC_DIR = BASE_DIR / "static"
DB_PATH = CACHE_DIR / "kloud.db"
THUMB_DIR = CACHE_DIR / "thumbs-v2"
# Full-screen previews (~0.5 MB each) live on the photo drive, which has room for all of them, and are
# pre-rendered in the background so opening a photo never waits on a 1-2 s HEIC decode.
PREVIEW_DIR = Path(os.environ.get("PREVIEW_DIR", PHOTOS_ROOT.parent.parent / ".kloud-cache" / "previews"))
GEO_DIR = CACHE_DIR / "geo"

THUMB_EDGE = 480          # px, shortest edge — crisp square tiles on retina phones
THUMB_LONG_MAX = 1440     # px, cap for panoramas
THUMB_QUALITY = 72
PREVIEW_MAX = 2048        # px, longest edge, for the viewer
PREVIEW_QUALITY = 85
PREVIEW_CACHE_BYTES = int(os.environ.get("PREVIEW_CACHE_MB", "40000")) * 1024 * 1024
PREVIEW_PRERENDER = os.environ.get("PREVIEW_PRERENDER", "1") != "0"
THUMB_WORKERS = int(os.environ.get("THUMB_WORKERS", "2"))
SCAN_INTERVAL = int(os.environ.get("SCAN_INTERVAL", "1800"))  # seconds
SCAN_WORKERS = int(os.environ.get("SCAN_WORKERS", "4"))
GEO_ENABLED = os.environ.get("GEOCODE", "1") != "0"

IMAGE_EXTS = {".heic", ".heif", ".jpg", ".jpeg", ".png", ".webp", ".gif"}
HEIF_EXTS = {".heic", ".heif"}
VIDEO_EXTS = {".mov", ".mp4", ".m4v"}
LIVE_SUFFIX_RE = re.compile(r"_HEVC$", re.I)
PATH_DATE_RE = re.compile(r"(?:^|/)(\d{4})/(\d{2})/(\d{2})(?:/|$)")

# Bit flags shared with the frontend (src/store.js)
F_FAVORITE, F_LIVE, F_HIDDEN, F_SCREENSHOT, F_VIDEO, F_SELFIE, F_PANORAMA = 1, 2, 4, 8, 16, 32, 64

for d in (THUMB_DIR, GEO_DIR):
    d.mkdir(parents=True, exist_ok=True)


def _preview_dir_ready():
    """True if PREVIEW_DIR is usable. Created only on the photo drive itself, never on the SD card
    underneath an unmounted mount point."""
    if PREVIEW_DIR.is_dir():
        return True
    try:
        if PREVIEW_DIR.parent.parent.stat().st_dev != PHOTOS_ROOT.stat().st_dev:
            return False
        PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
        return True
    except OSError:
        return False

app = Flask(__name__, static_folder=None)
START = int(time.time())

# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id TEXT PRIMARY KEY,
    rel TEXT UNIQUE NOT NULL,
    kind TEXT NOT NULL,                -- photo | video
    size INTEGER, mtime REAL,
    taken TEXT, ts INTEGER, tz TEXT,   -- local wall-clock time; ts = that time as if UTC
    w INTEGER, h INTEGER, duration REAL,
    live_rel TEXT,
    screenshot INTEGER DEFAULT 0, selfie INTEGER DEFAULT 0, panorama INTEGER DEFAULT 0,
    lat REAL, lon REAL, place_id INTEGER,
    camera TEXT, lens TEXT, exif TEXT,
    favorite INTEGER DEFAULT 0, hidden INTEGER DEFAULT 0,
    thumb INTEGER DEFAULT 0,           -- 0 pending, 1 ready, -1 failed
    missing INTEGER DEFAULT 0,
    added REAL
);
CREATE INDEX IF NOT EXISTS items_ts ON items(ts, rel);
CREATE INDEX IF NOT EXISTS items_thumb ON items(thumb, missing);
CREATE TABLE IF NOT EXISTS places (
    id INTEGER PRIMARY KEY, name TEXT, region TEXT, country TEXT,
    UNIQUE(name, region, country)
);
CREATE TABLE IF NOT EXISTS albums (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, cover TEXT, created REAL, updated REAL
);
CREATE TABLE IF NOT EXISTS album_items (
    album_id INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
    item_id TEXT NOT NULL, added REAL,
    PRIMARY KEY (album_id, item_id)
);
"""

_local = threading.local()


def db():
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        _local.conn = conn
    return conn


def init_db():
    conn = db()
    conn.executescript(SCHEMA)
    conn.execute("UPDATE items SET thumb=0 WHERE thumb=-1")  # retry earlier failures once per start
    conn.commit()


# A version counter the frontend polls; anything that changes the library bumps it.
_version_lock = threading.Lock()
_version = 0


def bump_version():
    global _version
    with _version_lock:
        _version += 1


def library_version():
    return f"{START}-{_version}"


# ---------------------------------------------------------------------------
# Metadata extraction
# ---------------------------------------------------------------------------
def item_id(rel):
    return hashlib.sha1(rel.encode("utf-8")).hexdigest()[:16]


def _naive_ts(dt):
    return calendar.timegm(dt.timetuple())


def _parse_exif_dt(value):
    if not value:
        return None
    try:
        dt = datetime.strptime(str(value).strip()[:19], "%Y:%m:%d %H:%M:%S")
        return dt if dt.year >= 1990 else None
    except ValueError:
        return None


def _path_date(rel):
    m = PATH_DATE_RE.search(rel)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    return None


def _num(v):
    try:
        f = float(v)
        return None if math.isnan(f) or math.isinf(f) else f
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _gps(gps):
    try:
        def conv(v, ref):
            d, m, s = (float(x) for x in v)
            val = d + m / 60 + s / 3600
            return -val if str(ref).upper() in ("S", "W") else val

        lat = conv(gps[2], gps.get(1, "N"))
        lon = conv(gps[4], gps.get(3, "E"))
        if abs(lat) < 1e-6 and abs(lon) < 1e-6:
            return None, None
        return round(lat, 6), round(lon, 6)
    except Exception:
        return None, None


def photo_meta(path: Path, rel: str):
    ext = path.suffix.lower()
    m = {"kind": "photo"}
    with Image.open(path) as im:
        w, h = im.size
        exif = im.getexif()
    orient = exif.get(0x0112, 1)
    if orient in (5, 6, 7, 8):
        w, h = h, w
    m["w"], m["h"] = w, h

    sub = exif.get_ifd(0x8769)
    dt = _parse_exif_dt(sub.get(0x9003) or sub.get(0x9004) or exif.get(0x0132))
    m["tz"] = sub.get(0x9011) or sub.get(0x9010)
    m["dt"] = dt

    m["lat"], m["lon"] = _gps(exif.get_ifd(0x8825)) if 0x8825 in exif else (None, None)
    model = (exif.get(0x0110) or "").strip().strip("\x00")
    m["camera"] = model or None
    lens = (sub.get(0xA434) or "").strip().strip("\x00")
    m["lens"] = lens or None
    details = {
        "make": (exif.get(0x010F) or "").strip().strip("\x00") or None,
        "f": _num(sub.get(0x829D)),
        "exp": _num(sub.get(0x829A)),
        "iso": _num(sub.get(0x8827)),
        "fl": _num(sub.get(0x920A)),
        "fl35": _num(sub.get(0xA405)),
        "sw": (exif.get(0x0131) or "").strip().strip("\x00") or None,
    }
    m["exif"] = {k: v for k, v in details.items() if v is not None}

    comment = sub.get(0x9286) or b""
    if isinstance(comment, str):
        comment = comment.encode("utf-8", "ignore")
    m["screenshot"] = int(ext == ".png" or b"Screenshot" in comment)
    m["selfie"] = int("front" in (lens or "").lower())
    m["panorama"] = int(not m["screenshot"] and w and h and max(w, h) / max(1, min(w, h)) >= 2.2)
    return m


_FF_DUR = re.compile(r"Duration:\s*(\d+):(\d+):([\d.]+)")
_FF_DIM = re.compile(r"Video:.*?,\s*(\d{2,5})x(\d{2,5})[\s,\[]")
_FF_ROT = re.compile(r"rotation of (-?[\d.]+) degrees")
_FF_APPLE_DATE = re.compile(r"com\.apple\.quicktime\.creationdate\s*:\s*(\S+)")
_FF_CREATION = re.compile(r"creation_time\s*:\s*(\S+)")
_FF_LOC = re.compile(r"location(?:\.ISO6709)?\s*:\s*([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)")
_FF_MODEL = re.compile(r"com\.apple\.quicktime\.model\s*:\s*(.+)")


def _ffprobe_text(path: Path):
    if not FFMPEG:
        return ""
    try:
        r = subprocess.run([FFMPEG, "-hide_banner", "-i", str(path)], capture_output=True, timeout=60)
        return r.stderr.decode("utf-8", "ignore")
    except Exception:
        return ""


def video_meta(path: Path, rel: str):
    out = _ffprobe_text(path)
    m = {"kind": "video", "exif": {}, "screenshot": 0, "selfie": 0, "panorama": 0}
    d = _FF_DUR.search(out)
    if d:
        m["duration"] = round(int(d.group(1)) * 3600 + int(d.group(2)) * 60 + float(d.group(3)), 2)
    dim = _FF_DIM.search(out)
    if dim:
        w, h = int(dim.group(1)), int(dim.group(2))
        rot = _FF_ROT.search(out)
        if rot and round(abs(float(rot.group(1)))) % 180 == 90:
            w, h = h, w
        m["w"], m["h"] = w, h
    apple = _FF_APPLE_DATE.search(out)
    if apple:
        try:
            m["dt"] = datetime.strptime(apple.group(1)[:19], "%Y-%m-%dT%H:%M:%S")
            tz = apple.group(1)[19:]
            m["tz"] = f"{tz[:3]}:{tz[3:]}" if len(tz) == 5 else (tz or None)
        except ValueError:
            pass
    if not m.get("dt"):
        c = _FF_CREATION.search(out)
        if c:
            try:
                dt = datetime.fromisoformat(c.group(1).replace("Z", "+00:00")).astimezone().replace(tzinfo=None)
                if dt.year >= 1990:
                    m["dt"] = dt
            except ValueError:
                pass
    loc = _FF_LOC.search(out)
    if loc:
        m["lat"], m["lon"] = round(float(loc.group(1)), 6), round(float(loc.group(2)), 6)
    model = _FF_MODEL.search(out)
    if model:
        m["camera"] = model.group(1).strip()
    return m


def extract(path: Path, rel: str, kind: str):
    try:
        m = photo_meta(path, rel) if kind == "photo" else video_meta(path, rel)
    except Exception as e:
        app.logger.warning(f"metadata failed for {rel}: {e}")
        m = {"kind": kind, "exif": {}}
    dt = m.get("dt") or _path_date(rel) or datetime.fromtimestamp(path.stat().st_mtime)
    m["taken"] = dt.isoformat(timespec="seconds")
    m["ts"] = _naive_ts(dt)
    return m


# ---------------------------------------------------------------------------
# Offline reverse geocoding (GeoNames cities ≥ 5000 people)
# ---------------------------------------------------------------------------
GEONAMES = "https://download.geonames.org/export/dump/"
_geo_grid = None
_geo_lock = threading.Lock()


def _download(name):
    dest = GEO_DIR / name
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    tmp = dest.with_suffix(dest.suffix + ".part")
    with urllib.request.urlopen(GEONAMES + name, timeout=120) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f)
    os.replace(tmp, dest)
    return dest


def load_geocoder():
    global _geo_grid
    if not GEO_ENABLED:
        return
    try:
        cities_zip = _download("cities5000.zip")
        admin1_path = _download("admin1CodesASCII.txt")
        country_path = _download("countryInfo.txt")
    except Exception as e:
        app.logger.warning(f"geocoder download failed (Places disabled for now): {e}")
        return

    countries = {}
    with open(country_path, encoding="utf-8") as f:
        for line in f:
            if line.startswith("#"):
                continue
            parts = line.rstrip("\n").split("\t")
            if len(parts) > 4:
                countries[parts[0]] = parts[4]
    admin1 = {}
    with open(admin1_path, encoding="utf-8") as f:
        for line in f:
            parts = line.rstrip("\n").split("\t")
            if len(parts) > 1:
                admin1[parts[0]] = parts[1]

    grid = defaultdict(list)
    with zipfile.ZipFile(cities_zip) as z, z.open("cities5000.txt") as raw:
        reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8"), delimiter="\t", quoting=csv.QUOTE_NONE)
        for row in reader:
            try:
                lat, lon = float(row[4]), float(row[5])
            except (ValueError, IndexError):
                continue
            cc = row[8]
            grid[(math.floor(lat), math.floor(lon))].append(
                (lat, lon, row[1], admin1.get(f"{cc}.{row[10]}", ""), countries.get(cc, cc))
            )
    with _geo_lock:
        _geo_grid = dict(grid)
    app.logger.info(f"geocoder ready ({sum(len(v) for v in grid.values())} places)")


def reverse_geocode(lat, lon):
    grid = _geo_grid
    if grid is None:
        return None
    best, best_d = None, None
    coslat = math.cos(math.radians(lat))
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            for c in grid.get((math.floor(lat) + dy, math.floor(lon) + dx), ()):
                d = (c[0] - lat) ** 2 + ((c[1] - lon) * coslat) ** 2
                if best_d is None or d < best_d:
                    best, best_d = c, d
    if best is None or math.sqrt(best_d) * 111 > 75:  # farther than ~75 km: no good match
        return None
    return best[2], best[3], best[4]


def assign_places():
    if _geo_grid is None:
        return
    conn = db()
    rows = conn.execute(
        "SELECT id, lat, lon FROM items WHERE lat IS NOT NULL AND place_id IS NULL AND missing = 0"
    ).fetchall()
    if not rows:
        return
    cache = {}
    with conn:
        for r in rows:
            place = reverse_geocode(r["lat"], r["lon"])
            if not place:
                pid = 0  # geocoded, nowhere near a known town
            else:
                pid = cache.get(place)
                if pid is None:
                    conn.execute("INSERT OR IGNORE INTO places(name, region, country) VALUES (?,?,?)", place)
                    pid = conn.execute(
                        "SELECT id FROM places WHERE name=? AND region=? AND country=?", place
                    ).fetchone()[0]
                    cache[place] = pid
            conn.execute("UPDATE items SET place_id=? WHERE id=?", (pid, r["id"]))
    bump_version()


# ---------------------------------------------------------------------------
# Library scan
# ---------------------------------------------------------------------------
_scan_lock = threading.Lock()
_scan_wakeup = threading.Event()
status = {"scan": {"running": False, "done": 0, "total": 0, "last": None}}


def _walk(errors=None):
    """Yield (rel, kind, live_rel) for every photo/video under PHOTOS_ROOT.

    Folders that can't be read are appended to `errors` (os.walk would otherwise skip them silently)."""
    onerror = errors.append if errors is not None else None
    for dirpath, dirnames, filenames in os.walk(PHOTOS_ROOT, onerror=onerror):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        rel_dir = os.path.relpath(dirpath, PHOTOS_ROOT)
        join = (lambda n: n) if rel_dir == "." else (lambda n, p=rel_dir: f"{p}/{n}")
        images, videos, by_stem = [], [], {}
        for name in filenames:
            if name.startswith("."):
                continue
            stem, ext = os.path.splitext(name)
            ext = ext.lower()
            if ext in IMAGE_EXTS:
                images.append(name)
                by_stem.setdefault(stem.lower(), name)
            elif ext in VIDEO_EXTS:
                videos.append(name)
        companion = {}
        for v in videos:
            stem = LIVE_SUFFIX_RE.sub("", os.path.splitext(v)[0]).lower()
            owner = by_stem.get(stem)
            if owner and owner not in companion:
                companion[owner] = v
            else:
                yield join(v), "video", None
        for name in images:
            yield join(name), "photo", (join(companion[name]) if name in companion else None)


def scan_library():
    if not _scan_lock.acquire(blocking=False):
        return
    try:
        # If the USB drive dropped off (stale mount -> I/O errors) or isn't mounted, PHOTOS_ROOT looks empty.
        # Scanning then would mark the whole library as deleted, so skip this round instead.
        try:
            if not any(True for _ in os.scandir(PHOTOS_ROOT)):
                app.logger.warning(f"scan skipped: {PHOTOS_ROOT} is empty (photo drive not mounted?)")
                return
        except OSError as e:
            app.logger.warning(f"scan skipped: {PHOTOS_ROOT} is not readable ({e})")
            return
        st = status["scan"]
        st.update(running=True, done=0, total=0)
        conn = db()
        known = {
            r["rel"]: (r["size"], r["mtime"], r["live_rel"], r["missing"])
            for r in conn.execute("SELECT rel, size, mtime, live_rel, missing FROM items")
        }
        walk_errors = []
        found = sorted(_walk(walk_errors), reverse=True)  # newest folders first
        st["total"] = len(found)
        seen = set()
        todo = []
        for rel, kind, live_rel in found:
            seen.add(rel)
            try:
                s = (PHOTOS_ROOT / rel).stat()
            except OSError:
                continue
            prev = known.get(rel)
            if prev and prev[0] == s.st_size and prev[1] == s.st_mtime and prev[2] == live_rel and not prev[3]:
                st["done"] += 1
                continue
            todo.append((rel, kind, live_rel, s, prev))

        # Header reads are seek-bound on the USB disk; overlapping them roughly triples throughput.
        def work(job):
            rel, kind = job[0], job[1]
            return job, extract(PHOTOS_ROOT / rel, rel, kind)

        changed = 0
        now = time.time()
        with ThreadPoolExecutor(max_workers=SCAN_WORKERS) as pool:
            for start in range(0, len(todo), 100):
                results = list(pool.map(work, todo[start:start + 100]))
                with conn:
                    for job, m in results:
                        changed += _store(conn, job, m, now)
                st["done"] += len(results)
                bump_version()  # the UI fills in progressively during the first big scan
                _thumb_wakeup.set()

        gone = [rel for rel, k in known.items() if rel not in seen and not k[3]]
        if walk_errors:
            # Part of the tree couldn't be read: its files aren't deleted, just unreachable right now.
            app.logger.warning(f"scan: {len(walk_errors)} folders unreadable ({walk_errors[0]}); "
                               f"not marking {len(gone)} unseen files as missing")
            gone = []
        with conn:
            for rel in gone:
                conn.execute("UPDATE items SET missing=1 WHERE rel=?", (rel,))
        if changed or gone:
            bump_version()
        assign_places()
        _thumb_wakeup.set()
        app.logger.info(f"scan done: {len(found)} files, {changed} new/changed, {len(gone)} missing")
        try:  # fold the write-ahead log back into kloud.db so it doesn't keep growing
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            pass
    except Exception:
        app.logger.exception("scan failed")
    finally:
        status["scan"].update(running=False, last=time.time())
        _scan_lock.release()


def _store(conn, job, m, now):
    rel, _kind, live_rel, s, prev = job
    iid = item_id(rel)
    conn.execute(
        """INSERT INTO items (id, rel, kind, size, mtime, taken, ts, tz, w, h, duration, live_rel,
               screenshot, selfie, panorama, lat, lon, camera, lens, exif, added)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(id) DO UPDATE SET kind=excluded.kind, size=excluded.size, mtime=excluded.mtime,
               taken=excluded.taken, ts=excluded.ts, tz=excluded.tz, w=excluded.w, h=excluded.h,
               duration=excluded.duration, live_rel=excluded.live_rel, screenshot=excluded.screenshot,
               selfie=excluded.selfie, panorama=excluded.panorama, lat=excluded.lat, lon=excluded.lon,
               place_id=CASE WHEN items.lat IS excluded.lat AND items.lon IS excluded.lon
                             THEN items.place_id ELSE NULL END,
               camera=excluded.camera, lens=excluded.lens, exif=excluded.exif, missing=0""",
        (iid, rel, m["kind"], s.st_size, s.st_mtime, m["taken"], m["ts"], m.get("tz"),
         m.get("w"), m.get("h"), m.get("duration"), live_rel, m.get("screenshot", 0),
         m.get("selfie", 0), m.get("panorama", 0), m.get("lat"), m.get("lon"), m.get("camera"),
         m.get("lens"), json.dumps(m.get("exif") or {}), now),
    )
    if not prev or prev[0] != s.st_size or prev[1] != s.st_mtime:
        conn.execute("UPDATE items SET thumb=0 WHERE id=?", (iid,))
        _drop_cached(iid)
    return 1


def scheduler():
    load_geocoder()
    while True:
        scan_library()
        _scan_wakeup.wait(SCAN_INTERVAL)
        _scan_wakeup.clear()


# ---------------------------------------------------------------------------
# Rendering: thumbnails (pre-rendered) and previews (on demand, LRU-capped)
# ---------------------------------------------------------------------------
def _cache_path(base: Path, iid, ext):
    return base / iid[:2] / f"{iid}.{ext}"


def _drop_cached(iid):
    for p in (_cache_path(THUMB_DIR, iid, "webp"), _cache_path(PREVIEW_DIR, iid, "jpg")):
        p.unlink(missing_ok=True)


def _heif_convert(path: Path):
    fd, tmp = tempfile.mkstemp(suffix=".jpg")
    os.close(fd)
    try:
        r = subprocess.run(["heif-convert", "-q", "95", str(path), tmp], capture_output=True, timeout=60)
        if r.returncode != 0:
            raise RuntimeError(r.stderr.decode(errors="ignore"))
        with Image.open(tmp) as im:
            im.load()
            return im.copy()
    finally:
        os.unlink(tmp)


_ORIENT_OPS = {
    2: Image.Transpose.FLIP_LEFT_RIGHT, 3: Image.Transpose.ROTATE_180, 4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE, 6: Image.Transpose.ROTATE_270, 7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}


def load_image(path: Path, short=None, long=None):
    """Open an image upright, in RGB, decoding and handling no more pixels than needed."""
    if path.suffix.lower() in HEIF_EXTS and not HAVE_HEIF:
        im = _heif_convert(path)
    else:
        im = Image.open(path)
    w, h = im.size
    s = (short / min(w, h)) if short else (long / max(w, h))
    if im.format == "JPEG" and s < 1:
        im.draft("RGB", (math.ceil(w * s), math.ceil(h * s)))
    try:
        orient = im.getexif().get(0x0112, 1)
    except Exception:
        orient = 1
    # Halve (or more) with a cheap box filter before anything else touches the full-size pixels:
    # on the Pi this takes ~0.05 s where Lanczos on a 12 MP image takes ~0.5 s.
    w, h = im.size  # draft() may already have shrunk a JPEG
    s = (short / min(w, h)) if short else (long / max(w, h))
    factor = int(1 / s + 0.05) if s < 1 else 1
    factor = min(factor, max(1, min(w, h) // 16))
    if factor > 1 and im.mode in ("RGB", "L", "RGBA", "LA"):
        im = im.reduce(factor)
    op = _ORIENT_OPS.get(orient)
    if op is not None:
        im = im.transpose(op)
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.getchannel("A"))
        return bg
    return im.convert("RGB")


def video_frame(path: Path, duration):
    if not FFMPEG:
        raise RuntimeError("ffmpeg not available")
    at = "0.5" if (duration or 1) > 1 else "0"
    r = subprocess.run(
        [FFMPEG, "-v", "error", "-ss", at, "-i", str(path), "-frames:v", "1",
         "-vf", "scale='min(1280,iw)':-2", "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "3", "-"],
        capture_output=True, timeout=120,
    )
    if r.returncode != 0 or not r.stdout:
        raise RuntimeError(r.stderr.decode(errors="ignore")[:300])
    return Image.open(io.BytesIO(r.stdout)).convert("RGB")


def _save_atomic(img, dest: Path, fmt, **kw):
    dest.parent.mkdir(exist_ok=True)  # the cache root must already exist (see _preview_dir_ready)
    tmp = dest.with_name(dest.name + f".{threading.get_ident()}.tmp")
    img.save(tmp, fmt, **kw)
    os.replace(tmp, dest)


_render_guard = threading.Lock()
_render_locks = {}


def _lock_for(key):
    with _render_guard:
        lk = _render_locks.get(key)
        if lk is None:
            lk = _render_locks[key] = threading.Lock()
        return lk


def ensure_thumb(row):
    dest = _cache_path(THUMB_DIR, row["id"], "webp")
    if dest.exists():
        return dest
    with _lock_for(("t", row["id"])):
        if dest.exists():
            return dest
        path = PHOTOS_ROOT / row["rel"]
        try:
            img = video_frame(path, row["duration"]) if row["kind"] == "video" else load_image(path, short=THUMB_EDGE)
            w, h = img.size
            s = min(1.0, THUMB_EDGE / min(w, h))
            if max(w, h) * s > THUMB_LONG_MAX:
                s = THUMB_LONG_MAX / max(w, h)
            if s < 1:
                img = img.resize((max(1, round(w * s)), max(1, round(h * s))), Image.BICUBIC, reducing_gap=3.0)
            _save_atomic(img, dest, "WEBP", quality=THUMB_QUALITY, method=4)
        except Exception as e:
            app.logger.warning(f"thumb failed for {row['rel']}: {e}")
            _mark_thumb(row["id"], -1)
            return None
    _mark_thumb(row["id"], 1)
    return dest


def _mark_thumb(iid, value):
    for attempt in range(5):
        try:
            with db() as conn:
                conn.execute("UPDATE items SET thumb=? WHERE id=?", (value, iid))
            return
        except sqlite3.OperationalError:
            time.sleep(0.5 * (attempt + 1))


_preview_writes = 0


def ensure_preview(row):
    global _preview_writes
    dest = _cache_path(PREVIEW_DIR, row["id"], "jpg")
    if dest.exists():
        try:
            os.utime(dest)  # LRU bookkeeping
        except OSError:
            pass
        return dest
    if not _preview_dir_ready():
        raise RuntimeError(f"preview cache {PREVIEW_DIR} unavailable (photo drive not mounted?)")
    with _lock_for(("p", row["id"])):
        if dest.exists():
            return dest
        img = load_image(PHOTOS_ROOT / row["rel"], long=PREVIEW_MAX)
        img.thumbnail((PREVIEW_MAX, PREVIEW_MAX), Image.LANCZOS)
        _save_atomic(img, dest, "JPEG", quality=PREVIEW_QUALITY)
    _preview_writes += 1
    if _preview_writes % 500 == 0:
        threading.Thread(target=_prune_previews, daemon=True).start()
    return dest


_preview_wakeup = threading.Event()
prerender = {"done": 0, "total": 0, "running": False}


def preview_worker():
    """Render the full-screen preview of every photo ahead of time, newest first, when nothing else is busy."""
    try:
        os.nice(15)
    except (AttributeError, OSError):
        pass
    time.sleep(30)
    while True:
        try:
            _prerender_pass()
        except Exception:
            app.logger.exception("preview pre-render pass failed")
        prerender["running"] = False
        _preview_wakeup.wait(3600)
        _preview_wakeup.clear()


def _prerender_busy():
    if status["scan"]["running"]:
        return True
    with _thumb_qlock:
        return bool(_thumb_inflight or _thumb_queue)


def _prerender_pass():
    if not _preview_dir_ready():
        return
    rows = db().execute(
        "SELECT id, rel FROM items WHERE kind='photo' AND missing=0 AND thumb=1 ORDER BY ts DESC"
    ).fetchall()
    have = set()
    for sub in os.scandir(PREVIEW_DIR):
        if sub.is_dir():
            have.update(n[:-4] for n in os.listdir(sub.path) if n.endswith(".jpg"))
    todo = [r for r in rows if r["id"] not in have]
    budget = PREVIEW_CACHE_BYTES * 0.8  # stop well short of the LRU cap so pre-rendering never evicts
    used = sum(f.stat().st_size for sub in os.scandir(PREVIEW_DIR) if sub.is_dir() for f in os.scandir(sub.path))
    prerender.update(done=len(rows) - len(todo), total=len(rows), running=bool(todo))
    for r in todo:
        if used >= budget:
            app.logger.warning("preview pre-render stopped: cache budget reached")
            return
        while _prerender_busy():
            time.sleep(10)
        try:
            p = ensure_preview(r)
            used += p.stat().st_size
        except Exception as e:
            app.logger.warning(f"preview pre-render failed for {r['rel']}: {e}")
            if not _preview_dir_ready():
                return
        prerender["done"] += 1


def _prune_previews():
    files = []
    total = 0
    for p in PREVIEW_DIR.rglob("*.jpg"):
        try:
            s = p.stat()
        except OSError:
            continue
        files.append((s.st_mtime, s.st_size, p))
        total += s.st_size
    files.sort()
    for _mtime, size, p in files:
        if total <= PREVIEW_CACHE_BYTES * 0.9:
            break
        p.unlink(missing_ok=True)
        total -= size


_thumb_wakeup = threading.Event()
_thumb_queue = deque()
_thumb_inflight = set()
_thumb_qlock = threading.Lock()


def _next_thumb_job():
    with _thumb_qlock:
        if not _thumb_queue:
            rows = db().execute(
                "SELECT id, rel, kind, duration FROM items WHERE thumb=0 AND missing=0 ORDER BY ts DESC LIMIT 200"
            ).fetchall()
            _thumb_queue.extend(r for r in rows if r["id"] not in _thumb_inflight)
        while _thumb_queue:
            row = _thumb_queue.popleft()
            if row["id"] not in _thumb_inflight:
                _thumb_inflight.add(row["id"])
                return row
    return None


def thumb_worker():
    try:
        os.nice(10)  # per-thread on Linux: keeps the UI's on-demand renders snappy
    except (AttributeError, OSError):
        pass
    rendered = False
    while True:
        if status["scan"]["running"]:  # don't fight the scanner for the USB disk; on-demand renders still happen
            time.sleep(5)
            continue
        row = _next_thumb_job()
        if row is None:
            if rendered:  # new thumbnails are done: their previews can be pre-rendered now
                rendered = False
                _preview_wakeup.set()
            _thumb_wakeup.wait(60)
            _thumb_wakeup.clear()
            continue
        rendered = True
        try:
            ensure_thumb(row)
        finally:
            with _thumb_qlock:
                _thumb_inflight.discard(row["id"])


# ---------------------------------------------------------------------------
# Library payload (one compact, gzipped, columnar response)
# ---------------------------------------------------------------------------
_lib_cache = {"version": None, "body": None}
_lib_lock = threading.Lock()


def _build_library():
    conn = db()
    rows = conn.execute(
        """SELECT id, rel, kind, ts, w, h, duration, live_rel, screenshot, selfie, panorama,
                  place_id, camera, favorite, hidden
           FROM items WHERE missing=0 ORDER BY ts, rel"""
    ).fetchall()
    place_rows = {r["id"]: r for r in conn.execute("SELECT id, name, region, country FROM places")}
    place_idx, places, cam_idx, cameras = {}, [], {}, []
    cols = {k: [] for k in ("id", "t", "w", "h", "f", "p", "c", "d", "n")}
    for r in rows:
        f = 0
        if r["favorite"]:
            f |= F_FAVORITE
        if r["live_rel"]:
            f |= F_LIVE
        if r["hidden"]:
            f |= F_HIDDEN
        if r["screenshot"]:
            f |= F_SCREENSHOT
        if r["kind"] == "video":
            f |= F_VIDEO
        if r["selfie"]:
            f |= F_SELFIE
        if r["panorama"]:
            f |= F_PANORAMA
        p = -1
        if r["place_id"] and r["place_id"] in place_rows:
            p = place_idx.get(r["place_id"])
            if p is None:
                pr = place_rows[r["place_id"]]
                p = place_idx[r["place_id"]] = len(places)
                places.append({"id": pr["id"], "name": pr["name"], "region": pr["region"], "country": pr["country"]})
        c = -1
        if r["camera"]:
            c = cam_idx.get(r["camera"])
            if c is None:
                c = cam_idx[r["camera"]] = len(cameras)
                cameras.append(r["camera"])
        cols["id"].append(r["id"])
        cols["t"].append(r["ts"])
        cols["w"].append(r["w"] or 0)
        cols["h"].append(r["h"] or 0)
        cols["f"].append(f)
        cols["p"].append(p)
        cols["c"].append(c)
        cols["d"].append(round(r["duration"] or 0, 1))
        cols["n"].append(os.path.basename(r["rel"]))

    albums = []
    for a in conn.execute("SELECT id, name, cover, created, updated FROM albums ORDER BY created"):
        ids = [x[0] for x in conn.execute(
            """SELECT ai.item_id FROM album_items ai JOIN items i ON i.id = ai.item_id
               WHERE ai.album_id=? AND i.missing=0 ORDER BY i.ts, i.rel""", (a["id"],))]
        albums.append({"id": a["id"], "name": a["name"], "cover": a["cover"], "created": a["created"], "items": ids})

    payload = {"version": library_version(), "items": cols, "places": places, "cameras": cameras, "albums": albums}
    return gzip.compress(json.dumps(payload, separators=(",", ":")).encode("utf-8"), 6)


@app.route("/api/library")
def api_library():
    version = library_version()
    etag = f'"{version}"'
    if request.headers.get("If-None-Match") == etag:
        return Response(status=304, headers={"ETag": etag})
    with _lib_lock:
        if _lib_cache["version"] != version:
            _lib_cache["body"] = _build_library()
            _lib_cache["version"] = version
        body = _lib_cache["body"]
    return Response(body, mimetype="application/json", headers={
        "Content-Encoding": "gzip", "ETag": etag, "Cache-Control": "no-cache", "Vary": "Accept-Encoding",
    })


@app.route("/api/status")
def api_status():
    conn = db()
    counts = {r["thumb"]: r["n"] for r in conn.execute(
        "SELECT thumb, COUNT(*) AS n FROM items WHERE missing=0 GROUP BY thumb")}
    total = sum(counts.values())
    return jsonify({
        "version": library_version(),
        "count": total,
        "scan": status["scan"],
        "thumbs": {"done": counts.get(1, 0), "failed": counts.get(-1, 0), "total": total},
        "places": _geo_grid is not None,
        "previews": prerender,
    })


@app.route("/api/rescan", methods=["POST"])
def api_rescan():
    _scan_wakeup.set()
    return jsonify({"status": "started"})


# ---------------------------------------------------------------------------
# Items
# ---------------------------------------------------------------------------
def _row(iid):
    if not re.fullmatch(r"[0-9a-f]{16}", iid or ""):
        abort(404)
    row = db().execute("SELECT * FROM items WHERE id=? AND missing=0", (iid,)).fetchone()
    if not row:
        abort(404)
    return row


@app.route("/api/item/<iid>")
def api_item(iid):
    r = _row(iid)
    place = None
    if r["place_id"]:
        p = db().execute("SELECT name, region, country FROM places WHERE id=?", (r["place_id"],)).fetchone()
        if p:
            place = dict(p)
    albums = [x[0] for x in db().execute("SELECT album_id FROM album_items WHERE item_id=?", (iid,))]
    return jsonify({
        "id": r["id"], "name": os.path.basename(r["rel"]), "path": r["rel"], "kind": r["kind"],
        "size": r["size"], "taken": r["taken"], "tz": r["tz"], "w": r["w"], "h": r["h"],
        "duration": r["duration"], "live": bool(r["live_rel"]), "lat": r["lat"], "lon": r["lon"],
        "place": place, "camera": r["camera"], "lens": r["lens"], "exif": json.loads(r["exif"] or "{}"),
        "favorite": bool(r["favorite"]), "hidden": bool(r["hidden"]), "albums": albums,
    })


def _ids_from_body(data, key="ids", limit=50000):
    ids = data.get(key) or []
    if not isinstance(ids, list) or len(ids) > limit or not all(
            isinstance(i, str) and re.fullmatch(r"[0-9a-f]{16}", i) for i in ids):
        abort(400)
    return ids


@app.route("/api/items/flags", methods=["POST"])
def api_flags():
    data = request.get_json(silent=True) or {}
    ids = _ids_from_body(data)
    conn = db()
    with conn:
        for field in ("favorite", "hidden"):
            if field in data:
                conn.executemany(f"UPDATE items SET {field}=? WHERE id=?", [(int(bool(data[field])), i) for i in ids])
    bump_version()
    return jsonify({"ok": True, "version": library_version()})


@app.route("/t/<iid>.webp")
def thumb(iid):
    path = ensure_thumb(_row(iid))
    if not path:
        abort(404)
    resp = send_file(path, mimetype="image/webp", conditional=True)
    resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return resp


@app.route("/p/<iid>.jpg")
def preview(iid):
    r = _row(iid)
    if r["kind"] != "photo":
        return thumb(iid)
    try:
        path = ensure_preview(r)
    except Exception as e:
        app.logger.error(f"preview failed for {r['rel']}: {e}")
        abort(500)
    resp = send_file(path, mimetype="image/jpeg", conditional=True)
    resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    if request.args.get("download"):
        resp.headers["Content-Disposition"] = f'attachment; filename="{Path(r["rel"]).stem}.jpg"'
    return resp


def _video_response(rel):
    path = PHOTOS_ROOT / rel
    if not path.exists():
        abort(404)
    # Advertise QuickTime as MP4 so Chrome attempts playback (Safari is happy either way).
    resp = send_file(path, mimetype="video/mp4", conditional=True)
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


@app.route("/v/<iid>")
def video(iid):
    r = _row(iid)
    if r["kind"] != "video":
        abort(404)
    return _video_response(r["rel"])


@app.route("/live/<iid>")
def live(iid):
    r = _row(iid)
    if not r["live_rel"]:
        abort(404)
    return _video_response(r["live_rel"])


@app.route("/o/<iid>")
def original(iid):
    r = _row(iid)
    return send_file(PHOTOS_ROOT / r["rel"], as_attachment=True,
                     download_name=os.path.basename(r["rel"]), conditional=True)


class _ZipStream(io.RawIOBase):
    """Write-only sink so zipfile can stream to the client without a temp file."""

    def __init__(self):
        self.buf = bytearray()

    def writable(self):
        return True

    def write(self, b):
        self.buf += b
        return len(b)

    def pop(self):
        out = bytes(self.buf)
        self.buf.clear()
        return out


@app.route("/api/download", methods=["POST"])
def api_download():
    raw = request.form.get("ids", "")
    ids = [i for i in raw.split(",") if re.fullmatch(r"[0-9a-f]{16}", i)][:5000]
    if not ids:
        abort(400)
    rows = db().execute(
        f"SELECT rel FROM items WHERE missing=0 AND id IN ({','.join('?' * len(ids))}) ORDER BY ts", ids
    ).fetchall()

    def generate():
        sink = _ZipStream()
        names = set()
        with zipfile.ZipFile(sink, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
            for r in rows:
                name = os.path.basename(r["rel"])
                stem, ext = os.path.splitext(name)
                n = 1
                while name in names:
                    n += 1
                    name = f"{stem} ({n}){ext}"
                names.add(name)
                try:
                    with open(PHOTOS_ROOT / r["rel"], "rb") as src, z.open(name, "w", force_zip64=True) as dst:
                        while chunk := src.read(1 << 20):
                            dst.write(chunk)
                            yield sink.pop()
                except OSError:
                    continue
        yield sink.pop()

    return Response(generate(), mimetype="application/zip", headers={
        "Content-Disposition": f'attachment; filename="kloud-{len(rows)}-items.zip"'})


# ---------------------------------------------------------------------------
# Albums
# ---------------------------------------------------------------------------
def _album(aid):
    a = db().execute("SELECT * FROM albums WHERE id=?", (aid,)).fetchone()
    if not a:
        abort(404)
    return a


@app.route("/api/albums", methods=["POST"])
def api_album_create():
    data = request.get_json(silent=True) or {}
    name = str(data.get("name") or "").strip()[:120] or "Untitled Album"
    ids = _ids_from_body(data)
    now = time.time()
    conn = db()
    with conn:
        aid = conn.execute("INSERT INTO albums(name, created, updated) VALUES (?,?,?)", (name, now, now)).lastrowid
        conn.executemany("INSERT OR IGNORE INTO album_items(album_id, item_id, added) VALUES (?,?,?)",
                         [(aid, i, now) for i in ids])
    bump_version()
    return jsonify({"id": aid, "name": name, "version": library_version()})


@app.route("/api/albums/<int:aid>", methods=["PATCH"])
def api_album_update(aid):
    _album(aid)
    data = request.get_json(silent=True) or {}
    conn = db()
    with conn:
        if "name" in data:
            name = str(data["name"] or "").strip()[:120] or "Untitled Album"
            conn.execute("UPDATE albums SET name=?, updated=? WHERE id=?", (name, time.time(), aid))
        if "cover" in data:
            cover = data["cover"]
            if cover is not None and not re.fullmatch(r"[0-9a-f]{16}", str(cover)):
                abort(400)
            conn.execute("UPDATE albums SET cover=?, updated=? WHERE id=?", (cover, time.time(), aid))
    bump_version()
    return jsonify({"ok": True, "version": library_version()})


@app.route("/api/albums/<int:aid>", methods=["DELETE"])
def api_album_delete(aid):
    _album(aid)
    conn = db()
    with conn:
        conn.execute("DELETE FROM album_items WHERE album_id=?", (aid,))
        conn.execute("DELETE FROM albums WHERE id=?", (aid,))
    bump_version()
    return jsonify({"ok": True, "version": library_version()})


@app.route("/api/albums/<int:aid>/<action>", methods=["POST"])
def api_album_items(aid, action):
    _album(aid)
    ids = _ids_from_body(request.get_json(silent=True) or {})
    now = time.time()
    conn = db()
    with conn:
        if action == "add":
            conn.executemany("INSERT OR IGNORE INTO album_items(album_id, item_id, added) VALUES (?,?,?)",
                             [(aid, i, now) for i in ids])
        elif action == "remove":
            conn.executemany("DELETE FROM album_items WHERE album_id=? AND item_id=?", [(aid, i) for i in ids])
            conn.executemany("UPDATE albums SET cover=NULL WHERE id=? AND cover=?", [(aid, i) for i in ids])
        else:
            abort(404)
        conn.execute("UPDATE albums SET updated=? WHERE id=?", (now, aid))
    bump_version()
    return jsonify({"ok": True, "version": library_version()})


# ---------------------------------------------------------------------------
# Frontend (single-page app; hashed assets cached forever, pre-gzipped when available)
# ---------------------------------------------------------------------------
@app.route("/static/<path:filename>")
def static_files(filename):
    path = (STATIC_DIR / filename).resolve()
    if STATIC_DIR not in path.parents or not path.is_file():
        abort(404)
    mimetype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    if path.suffix == ".webmanifest":
        mimetype = "application/manifest+json"
    gz = path.with_name(path.name + ".gz")
    if "gzip" in request.headers.get("Accept-Encoding", "") and gz.is_file():
        resp = send_file(gz, mimetype=mimetype, conditional=True)
        resp.headers["Content-Encoding"] = "gzip"
    else:
        resp = send_file(path, mimetype=mimetype, conditional=True)
    resp.headers["Vary"] = "Accept-Encoding"
    resp.headers["Cache-Control"] = (
        "public, max-age=31536000, immutable" if filename.startswith("assets/") else "no-cache")
    return resp


@app.route("/health")
def health():
    return jsonify({"status": "ok", "photos": db().execute("SELECT COUNT(*) FROM items WHERE missing=0").fetchone()[0]})


@app.route("/", defaults={"path": ""})
@app.route("/<path:path>")
def spa(path):
    if path.startswith(("api/", "static/")):
        abort(404)
    resp = send_file(STATIC_DIR / "index.html", mimetype="text/html")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


# ---------------------------------------------------------------------------
init_db()
threading.Thread(target=scheduler, name="kloud-scan", daemon=True).start()
for _n in range(THUMB_WORKERS):
    threading.Thread(target=thumb_worker, name=f"kloud-thumb-{_n}", daemon=True).start()
if PREVIEW_PRERENDER:
    threading.Thread(target=preview_worker, name="kloud-preview", daemon=True).start()

if __name__ == "__main__":
    import logging

    logging.basicConfig(level=logging.INFO)
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8080)), debug=False, threaded=True)
