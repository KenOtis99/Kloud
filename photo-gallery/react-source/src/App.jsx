import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import {
  Images, Heart, Film, FolderHeart, Search, X, ChevronLeft, ChevronRight, Info, Download, EyeOff, Eye,
  Plus, Minus, SlidersHorizontal, Check, CheckCircle2, Circle, Play, RotateCw, MapPin, Trash2, Pencil, ImageOff,
} from "lucide-react";
import * as api from "./api";
import { F } from "./api";

const fmt = (opts) => new Intl.DateTimeFormat(undefined, { timeZone: "UTC", ...opts });
const fmtMonth = fmt({ month: "long", year: "numeric" });
const fmtDay = fmt({ weekday: "long", month: "long", day: "numeric", year: "numeric" });
const fmtDayShort = fmt({ month: "short", day: "numeric", year: "numeric" });
const fmtTime = fmt({ hour: "numeric", minute: "2-digit" });
const ZOOMS = [220, 150, 100, 64, 40];
const FILTERS = { all: "All Items", photos: "Photos", videos: "Videos", live: "Live Photos", screenshots: "Screenshots" };

function load(key, fallback) {
  try { const v = localStorage.getItem(`kloud.${key}`); return v == null ? fallback : JSON.parse(v); } catch { return fallback; }
}
function save(key, value) {
  try { localStorage.setItem(`kloud.${key}`, JSON.stringify(value)); } catch { /* private mode */ }
}
const durationLabel = (s) => `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}`;
const countLabel = (items) => {
  const v = items.filter((i) => i.f & F.VIDEO).length;
  const p = items.length - v;
  return [p && `${p.toLocaleString()} Photo${p === 1 ? "" : "s"}`, v && `${v.toLocaleString()} Video${v === 1 ? "" : "s"}`]
    .filter(Boolean).join(", ") || "No Items";
};
const coverOf = (items) => items.find((i) => i.f & F.FAV) || items[Math.floor(items.length / 2)];

// ---------------------------------------------------------------------------
export default function App() {
  const [lib, setLib] = useState(null);
  const [error, setError] = useState(false);
  const [status, setStatus] = useState(null);
  const [view, setView] = useState({ tab: "library" }); // tab: library|favorites|videos|albums|album|hidden|search
  const [mode, setMode] = useState(load("mode", "all")); // years|months|all
  const [filter, setFilter] = useState("all");
  const [sortDesc, setSortDesc] = useState(load("sortDesc", false));
  const [zoom, setZoom] = useState(load("zoom", 1));
  const [query, setQuery] = useState("");
  const [viewer, setViewer] = useState(null); // {list, index}
  const [selecting, setSelecting] = useState(false);
  const [selected, setSelected] = useState(() => new Set());
  const [albumPicker, setAlbumPicker] = useState(null); // ids[]
  const [toast, setToast] = useState(null);
  const [jumpTo, setJumpTo] = useState(null);
  const knownVersion = useRef(null);

  useEffect(() => save("mode", mode), [mode]);
  useEffect(() => save("sortDesc", sortDesc), [sortDesc]);
  useEffect(() => save("zoom", zoom), [zoom]);

  const reload = useCallback(async () => {
    try {
      const l = await api.fetchLibrary();
      knownVersion.current = l.version;
      setLib(l);
      setError(false);
    } catch { setError(true); }
  }, []);
  useEffect(() => { reload(); }, [reload]);

  // Poll indexing status; refresh the library when the server reports changes.
  useEffect(() => {
    let timer;
    const tick = async () => {
      try {
        const s = await api.fetchStatus();
        setStatus(s);
        if (knownVersion.current && s.version !== knownVersion.current && !viewer) reload();
        const busy = s.scan.running || s.thumbs.done + s.thumbs.failed < s.thumbs.total;
        timer = setTimeout(tick, busy ? 5000 : 60000);
      } catch { timer = setTimeout(tick, 15000); }
    };
    tick();
    return () => clearTimeout(timer);
  }, [reload, viewer]);

  const flash = (msg) => { setToast(msg); setTimeout(() => setToast(null), 2200); };

  // Local mutation helpers (optimistic) ------------------------------------
  const patchItems = (ids, fn) => setLib((l) => {
    const set = new Set(ids);
    const items = l.items.map((it) => (set.has(it.id) ? fn({ ...it }) : it));
    return { ...l, items };
  });
  const track = (p) => p.then((r) => { if (r?.version) knownVersion.current = r.version; return r; })
    .catch(() => { flash("Couldn't save — reloading"); reload(); });

  const toggleFlag = (ids, bit, value) => {
    patchItems(ids, (it) => { it.f = value ? it.f | bit : it.f & ~bit; return it; });
    track(api.setFlags(ids, bit === F.FAV ? { favorite: value } : { hidden: value }));
  };
  const addIdsToAlbum = async (album, ids) => {
    if (album === "new") {
      const name = window.prompt("New album name", "New Album");
      if (name == null) return;
      const r = await track(api.createAlbum(name, ids));
      await reload();
      flash(`Added to “${r?.name ?? name}”`);
    } else {
      setLib((l) => ({ ...l, albums: l.albums.map((a) => (a.id === album.id
        ? { ...a, items: [...new Set([...a.items, ...ids])] } : a)) }));
      track(api.addToAlbum(album.id, ids));
      flash(`Added to “${album.name}”`);
    }
  };

  // Current collection -----------------------------------------------------
  const byId = useMemo(() => new Map((lib?.items ?? []).map((i) => [i.id, i])), [lib]);
  const album = view.tab === "album" ? lib?.albums.find((a) => a.id === view.id) : null;
  const collection = useMemo(() => {
    if (!lib) return [];
    let list;
    const visible = (i) => !(i.f & F.HIDDEN);
    switch (view.tab) {
      case "favorites": list = lib.items.filter((i) => visible(i) && i.f & F.FAV); break;
      case "videos": list = lib.items.filter((i) => visible(i) && i.f & F.VIDEO); break;
      case "hidden": list = lib.items.filter((i) => i.f & F.HIDDEN); break;
      case "album": list = (album?.items ?? []).map((id) => byId.get(id)).filter(Boolean); break;
      case "place": list = lib.items.filter((i) => visible(i) && i.place?.id === view.id); break;
      default: list = lib.items.filter(visible);
    }
    const q = query.trim().toLowerCase();
    if (q) {
      const tokens = q.split(/\s+/);
      list = list.filter((i) => tokens.every((t) => (/^(19|20)\d\d$/.test(t) ? String(i.year) === t : i.search.includes(` ${t}`) || i.search.includes(t))));
    }
    const pred = {
      photos: (i) => !(i.f & F.VIDEO), videos: (i) => i.f & F.VIDEO, live: (i) => i.f & F.LIVE,
      screenshots: (i) => i.f & F.SHOT,
    }[filter];
    if (pred) list = list.filter(pred);
    return sortDesc ? [...list].reverse() : list;
  }, [lib, view, album, byId, query, filter, sortDesc]);

  const go = (v) => { setView(v); setSelecting(false); setSelected(new Set()); window.scrollTo(0, 0); };
  const title = query ? "Search" : { library: "Library", favorites: "Favorites", videos: "Videos", hidden: "Hidden",
    albums: "Albums", album: album?.name, place: lib?.items.find((i) => i.place?.id === view.id)?.place?.name }[view.tab];

  const openItem = (list, index) => setViewer({ list, index });
  const showGrid = view.tab !== "albums" && !(view.tab === "library" && !query && mode !== "all");

  // Selection actions --------------------------------------------------------
  const selIds = [...selected];
  const endSelect = () => { setSelecting(false); setSelected(new Set()); };
  const selAllFav = selIds.length > 0 && selIds.every((id) => byId.get(id)?.f & F.FAV);

  if (error && !lib) {
    return <div className="empty"><ImageOff size={44} strokeWidth={1.4} /><p>Couldn't reach kloud. Check that the server is running.</p>
      <button className="pill" onClick={reload}>Try Again</button></div>;
  }

  const busy = status && (status.scan.running || status.thumbs.done + status.thumbs.failed < status.thumbs.total);

  return (
    <div className="app">
      <Sidebar view={view} go={go} lib={lib} status={status} busy={busy} />

      <main className="main">
        <header className="toolbar">
          <div className="toolbar-row">
            <div className="titles">
              <h1>{title}</h1>
              {lib && showGrid && <span className="subtitle">{countLabel(collection)}</span>}
            </div>
            <div className="search">
              <Search size={15} />
              <input value={query} placeholder="Places, months, cameras, files…" onChange={(e) => setQuery(e.target.value)} />
              {query && <button aria-label="Clear search" onClick={() => setQuery("")}><X size={14} /></button>}
            </div>
            {showGrid && (
              <div className="actions">
                <button className="icon zoom-btn" aria-label="Zoom out" disabled={zoom >= ZOOMS.length - 1} onClick={() => setZoom(zoom + 1)}><Minus size={16} /></button>
                <button className="icon zoom-btn" aria-label="Zoom in" disabled={zoom <= 0} onClick={() => setZoom(zoom - 1)}><Plus size={16} /></button>
                <FilterMenu filter={filter} setFilter={setFilter} sortDesc={sortDesc} setSortDesc={setSortDesc} />
                <button className={`pill${selecting ? " on" : ""}`} onClick={() => (selecting ? endSelect() : setSelecting(true))}>
                  {selecting ? "Cancel" : "Select"}
                </button>
              </div>
            )}
          </div>
          {view.tab === "library" && !query && (
            <div className="segmented" role="tablist">
              {[["years", "Years"], ["months", "Months"], ["all", "All Photos"]].map(([k, label]) => (
                <button key={k} role="tab" aria-selected={mode === k} className={mode === k ? "on" : ""} onClick={() => setMode(k)}>{label}</button>
              ))}
            </div>
          )}
          {(album || view.tab === "place") && (
            <div className="crumbs">
              <button className="link" onClick={() => go({ tab: "albums" })}><ChevronLeft size={16} /> Albums</button>
              {album && <>
                <button className="link" onClick={async () => { const n = window.prompt("Rename album", album.name); if (n) { await track(api.renameAlbum(album.id, n)); reload(); } }}><Pencil size={14} /> Rename</button>
                <button className="link danger" onClick={async () => { if (window.confirm(`Delete “${album.name}”? Photos stay in your library.`)) { await track(api.deleteAlbum(album.id)); go({ tab: "albums" }); reload(); } }}><Trash2 size={14} /> Delete Album</button>
              </>}
            </div>
          )}
        </header>

        {!lib ? <div className="loading"><RotateCw className="spin" size={20} /> Loading library…</div>
          : view.tab === "albums" ? <AlbumsView lib={lib} byId={byId} go={go} onNew={() => addIdsToAlbum("new", [])} />
          : !showGrid ? <Cards items={collection} mode={mode} onPick={(it) => { setMode(mode === "years" ? "months" : "all"); setJumpTo(it.id); }} />
          : collection.length === 0 ? <div className="empty small"><Images size={40} strokeWidth={1.3} /><p>{query ? `No results for “${query}”` : "Nothing here yet."}</p></div>
          : <Grid items={collection} zoom={zoom} setZoom={setZoom} selecting={selecting} selected={selected}
              setSelected={setSelected} onOpen={(i) => openItem(collection, i)}
              startAtEnd={view.tab === "library" && !sortDesc && !query} jumpTo={jumpTo} clearJump={() => setJumpTo(null)}
              key={`${view.tab}-${view.id ?? ""}-${mode}`} />}
      </main>

      <TabBar view={view} go={go} />

      {selecting && (
        <div className="selbar">
          <span>{selected.size ? `${selected.size.toLocaleString()} Selected` : "Select Items"}</span>
          <div className="selbar-actions">
            <button disabled={!selected.size} title="Favorite" onClick={() => { toggleFlag(selIds, F.FAV, !selAllFav); }}>
              <Heart size={20} fill={selAllFav ? "currentColor" : "none"} /></button>
            <button disabled={!selected.size} title="Add to Album" onClick={() => setAlbumPicker(selIds)}><FolderHeart size={20} /></button>
            <button disabled={!selected.size} title="Download" onClick={() => api.downloadZip(selIds)}><Download size={20} /></button>
            {album ? (
              <button disabled={!selected.size} title="Remove from Album" onClick={() => {
                setLib((l) => ({ ...l, albums: l.albums.map((a) => (a.id === album.id ? { ...a, items: a.items.filter((x) => !selected.has(x)) } : a)) }));
                track(api.removeFromAlbum(album.id, selIds)); endSelect(); }}><Trash2 size={20} /></button>
            ) : (
              <button disabled={!selected.size} title={view.tab === "hidden" ? "Unhide" : "Hide"} onClick={() => {
                toggleFlag(selIds, F.HIDDEN, view.tab !== "hidden");
                flash(`${selIds.length} item${selIds.length === 1 ? "" : "s"} ${view.tab === "hidden" ? "unhidden" : "hidden"}`); endSelect(); }}>
                {view.tab === "hidden" ? <Eye size={20} /> : <EyeOff size={20} />}</button>
            )}
          </div>
        </div>
      )}

      {viewer && (
        <Viewer list={viewer.list} index={viewer.index} byId={byId} album={album}
          onIndex={(index) => setViewer((v) => ({ ...v, index }))} onClose={() => setViewer(null)}
          onFav={(it) => toggleFlag([it.id], F.FAV, !(byId.get(it.id).f & F.FAV))}
          onHide={(it) => { const hide = !(byId.get(it.id).f & F.HIDDEN); toggleFlag([it.id], F.HIDDEN, hide); flash(hide ? "Hidden" : "Unhidden"); }}
          onAlbum={(it) => setAlbumPicker([it.id])} />
      )}

      {albumPicker && (
        <Sheet title="Add to Album" onClose={() => setAlbumPicker(null)}>
          <button className="album-row new" onClick={() => { addIdsToAlbum("new", albumPicker); setAlbumPicker(null); endSelect(); }}>
            <span className="album-thumb"><Plus size={22} /></span> New Album…</button>
          {lib.albums.map((a) => (
            <button key={a.id} className="album-row" onClick={() => { addIdsToAlbum(a, albumPicker); setAlbumPicker(null); endSelect(); }}>
              <span className="album-thumb">{a.items.length > 0 && <img src={api.thumbUrl(a.cover || a.items[a.items.length - 1])} alt="" />}</span>
              <span><b>{a.name}</b><small>{a.items.length.toLocaleString()}</small></span>
            </button>
          ))}
        </Sheet>
      )}

      {toast && <div className="toast">{toast}</div>}
    </div>
  );
}

// ---------------------------------------------------------------------------
function Sidebar({ view, go, lib, status, busy }) {
  const counts = useMemo(() => {
    const c = { fav: 0, video: 0, hidden: 0 };
    for (const i of lib?.items ?? []) {
      if (i.f & F.HIDDEN) { c.hidden++; continue; }
      if (i.f & F.FAV) c.fav++;
      if (i.f & F.VIDEO) c.video++;
    }
    return c;
  }, [lib]);
  const item = (tab, Icon, label, n) => (
    <button className={view.tab === tab ? "on" : ""} onClick={() => go({ tab })}>
      <Icon size={17} /><span>{label}</span>{n > 0 && <small>{n.toLocaleString()}</small>}</button>
  );
  return (
    <nav className="sidebar">
      <div className="brand"><span className="logo" />kloud</div>
      <div className="side-group">
        <h6>Photos</h6>
        {item("library", Images, "Library")}
        {item("favorites", Heart, "Favorites", counts.fav)}
        {item("videos", Film, "Videos", counts.video)}
        {item("hidden", EyeOff, "Hidden", counts.hidden)}
      </div>
      <div className="side-group">
        <h6>Albums</h6>
        {item("albums", FolderHeart, "All Albums")}
        {(lib?.albums ?? []).map((a) => (
          <button key={a.id} className={view.tab === "album" && view.id === a.id ? "on" : ""} onClick={() => go({ tab: "album", id: a.id })}>
            <span className="dot" /><span>{a.name}</span><small>{a.items.length}</small></button>
        ))}
      </div>
      {status && (
        <div className="side-status">
          {busy ? (status.scan.running
            ? <><RotateCw size={12} className="spin" /> Indexing {status.scan.done.toLocaleString()} / {status.scan.total.toLocaleString()}</>
            : <><RotateCw size={12} className="spin" /> Preparing thumbnails {Math.floor(100 * status.thumbs.done / Math.max(1, status.thumbs.total))}%</>)
            : <><Check size={12} /> {status.count.toLocaleString()} items · up to date
              <button className="link" onClick={() => api.rescan()}>Rescan</button></>}
        </div>
      )}
    </nav>
  );
}

function TabBar({ view, go }) {
  const tab = (t, Icon, label) => (
    <button className={view.tab === t || (t === "albums" && ["album", "hidden", "place"].includes(view.tab)) ? "on" : ""} onClick={() => go({ tab: t })}>
      <Icon size={22} /><span>{label}</span></button>
  );
  return (
    <nav className="tabbar">
      {tab("library", Images, "Library")}
      {tab("favorites", Heart, "Favorites")}
      {tab("videos", Film, "Videos")}
      {tab("albums", FolderHeart, "Albums")}
    </nav>
  );
}

function FilterMenu({ filter, setFilter, sortDesc, setSortDesc }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="menu-wrap">
      <button className={`icon${filter !== "all" ? " active" : ""}`} aria-label="Filter and sort" onClick={() => setOpen(!open)}><SlidersHorizontal size={16} /></button>
      {open && <>
        <div className="scrim clear" onClick={() => setOpen(false)} />
        <div className="menu">
          <h6>Show</h6>
          {Object.entries(FILTERS).map(([k, label]) => (
            <button key={k} onClick={() => { setFilter(k); setOpen(false); }}>{filter === k ? <Check size={15} /> : <i />}{label}</button>
          ))}
          <h6>Sort</h6>
          <button onClick={() => { setSortDesc(false); setOpen(false); }}>{!sortDesc ? <Check size={15} /> : <i />}Oldest First</button>
          <button onClick={() => { setSortDesc(true); setOpen(false); }}>{sortDesc ? <Check size={15} /> : <i />}Newest First</button>
        </div>
      </>}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Years / Months cards
function Cards({ items, mode, onPick }) {
  const groups = useMemo(() => {
    const m = new Map();
    for (const it of items) {
      const k = mode === "years" ? it.year : `${it.year}-${it.date.getUTCMonth()}`;
      if (!m.has(k)) m.set(k, []);
      m.get(k).push(it);
    }
    return [...m.values()].reverse();
  }, [items, mode]);
  return (
    <div className={`cards ${mode}`}>
      {groups.map((g) => {
        const cover = coverOf(g.filter((i) => !(i.f & F.SHOT)).length ? g.filter((i) => !(i.f & F.SHOT)) : g);
        const places = [...new Set(g.map((i) => i.place?.name).filter(Boolean))].slice(0, 3);
        return (
          <button key={g[0].id} className="card" onClick={() => onPick(g[0])}>
            <img src={api.thumbUrl(cover.id)} alt="" loading="lazy" />
            <div className="card-text">
              <b>{mode === "years" ? g[0].year : fmtMonth.format(g[0].date)}</b>
              <small>{places.length ? places.join(", ") : countLabel(g)}</small>
            </div>
          </button>
        );
      })}
    </div>
  );
}

function AlbumsView({ lib, byId, go, onNew }) {
  const places = useMemo(() => {
    const m = new Map();
    for (const it of lib.items) if (it.place && !(it.f & F.HIDDEN)) {
      const e = m.get(it.place.id) ?? { place: it.place, items: [] };
      e.items.push(it);
      m.set(it.place.id, e);
    }
    return [...m.values()].sort((a, b) => b.items.length - a.items.length);
  }, [lib]);
  const media = [
    ["favorites", "Favorites", (i) => i.f & F.FAV], ["videos", "Videos", (i) => i.f & F.VIDEO],
  ];
  return (
    <div className="albums-page">
      <section>
        <div className="section-head"><h2>My Albums</h2><button className="link" onClick={onNew}><Plus size={16} /> New Album</button></div>
        <div className="album-grid">
          {media.map(([tab, name, pred]) => {
            const list = lib.items.filter((i) => !(i.f & F.HIDDEN) && pred(i));
            return <AlbumCard key={tab} name={name} count={list.length} cover={list[list.length - 1]?.id} onClick={() => go({ tab })} />;
          })}
          {lib.albums.map((a) => (
            <AlbumCard key={a.id} name={a.name} count={a.items.length} cover={a.cover || a.items[a.items.length - 1]} onClick={() => go({ tab: "album", id: a.id })} />
          ))}
        </div>
      </section>
      {places.length > 0 && (
        <section>
          <div className="section-head"><h2>Places</h2><small>{places.length}</small></div>
          <div className="album-grid">
            {places.slice(0, 60).map((p) => (
              <AlbumCard key={p.place.id} name={p.place.name} sub={p.place.region || p.place.country} count={p.items.length}
                cover={coverOf(p.items).id} icon={<MapPin size={12} />} onClick={() => go({ tab: "place", id: p.place.id })} />
            ))}
          </div>
        </section>
      )}
      <section>
        <div className="section-head"><h2>Utilities</h2></div>
        <div className="util-list">
          <button onClick={() => go({ tab: "hidden" })}><EyeOff size={18} /> Hidden <small>{lib.items.filter((i) => i.f & F.HIDDEN).length}</small><ChevronRight size={16} /></button>
        </div>
      </section>
    </div>
  );
}

function AlbumCard({ name, sub, count, cover, onClick, icon }) {
  return (
    <button className="album-card" onClick={onClick}>
      <span className="album-cover">{cover ? <img src={api.thumbUrl(cover)} alt="" loading="lazy" /> : <Images size={30} strokeWidth={1.2} />}</span>
      <b>{icon}{name}</b>
      <small>{sub ? `${sub} · ` : ""}{count.toLocaleString()}</small>
    </button>
  );
}

// ---------------------------------------------------------------------------
// Virtualized grid (window scroll) with pinch / ctrl+wheel zoom and a floating date label.
function Grid({ items, zoom, setZoom, selecting, selected, setSelected, onOpen, startAtEnd, jumpTo, clearJump }) {
  const ref = useRef(null);
  const [width, setWidth] = useState(0);
  const [range, setRange] = useState([0, 40]);
  const [label, setLabel] = useState("");
  const anchor = useRef(null);
  const lastClick = useRef(null);
  const gap = 2;

  useLayoutEffect(() => {
    const el = ref.current;
    const ro = new ResizeObserver(() => setWidth(el.clientWidth));
    ro.observe(el);
    setWidth(el.clientWidth);
    return () => ro.disconnect();
  }, []);

  const cols = Math.max(1, Math.ceil(width / ZOOMS[zoom]));
  const size = width ? (width - gap * (cols - 1)) / cols : 0;
  const rowH = size + gap;
  const rows = Math.ceil(items.length / cols);

  const top = () => (ref.current ? ref.current.getBoundingClientRect().top + window.scrollY : 0);
  const scrollToIndex = useCallback((idx, center = true) => {
    const row = Math.floor(idx / cols);
    window.scrollTo(0, top() + row * rowH - (center ? window.innerHeight / 2 - rowH / 2 : 80));
  }, [cols, rowH]);

  const update = useCallback(() => {
    if (!rowH) return;
    const y = window.scrollY - top();
    const first = Math.max(0, Math.floor(y / rowH) - 4);
    const last = Math.min(rows, Math.ceil((y + window.innerHeight) / rowH) + 4);
    setRange((r) => (r[0] === first && r[1] === last ? r : [first, last]));
    const it = items[Math.min(items.length - 1, Math.max(0, Math.floor(Math.max(0, y + 120) / rowH) * cols))];
    if (it) setLabel(fmtMonth.format(it.date));
  }, [rowH, rows, cols, items]);

  useEffect(() => {
    let raf = 0;
    const onScroll = () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(update); };
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", onScroll);
    update();
    return () => { window.removeEventListener("scroll", onScroll); window.removeEventListener("resize", onScroll); cancelAnimationFrame(raf); };
  }, [update]);

  // Initial position: newest at the bottom, like Photos. Or jump to a picked month/year.
  const positioned = useRef(false);
  useLayoutEffect(() => {
    if (!rowH) return;
    if (jumpTo) {
      const idx = items.findIndex((i) => i.id === jumpTo);
      if (idx >= 0) scrollToIndex(idx, false);
      clearJump();
      positioned.current = true;
    } else if (!positioned.current) {
      positioned.current = true;
      if (startAtEnd) window.scrollTo(0, document.documentElement.scrollHeight);
    }
  }, [rowH, jumpTo]); // eslint-disable-line react-hooks/exhaustive-deps

  // Keep the item at the centre of the screen in place when the zoom changes.
  const changeZoom = useCallback((dz) => {
    const nz = Math.min(ZOOMS.length - 1, Math.max(0, zoom + dz));
    if (nz === zoom || !rowH) return;
    const y = window.scrollY - top() + window.innerHeight / 2;
    anchor.current = Math.min(items.length - 1, Math.floor(y / rowH) * cols);
    setZoom(nz);
  }, [zoom, rowH, cols, items.length, setZoom]);
  useLayoutEffect(() => {
    if (anchor.current != null && rowH) { scrollToIndex(anchor.current); anchor.current = null; }
  }, [cols]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    let pinch = null;
    let wheelAcc = 0;
    const dist = (t) => Math.hypot(t[0].clientX - t[1].clientX, t[0].clientY - t[1].clientY);
    const ts = (e) => { if (e.touches.length === 2) pinch = dist(e.touches); };
    const tm = (e) => {
      if (pinch == null || e.touches.length !== 2) return;
      e.preventDefault();
      const r = dist(e.touches) / pinch;
      if (r > 1.3) { changeZoom(-1); pinch = dist(e.touches); } else if (r < 0.77) { changeZoom(1); pinch = dist(e.touches); }
    };
    const te = () => { pinch = null; };
    const wheel = (e) => {
      if (!e.ctrlKey) return;
      e.preventDefault();
      wheelAcc += e.deltaY;
      if (Math.abs(wheelAcc) > 40) { changeZoom(wheelAcc > 0 ? 1 : -1); wheelAcc = 0; }
    };
    const key = (e) => {
      if (e.target.tagName === "INPUT") return;
      if (e.key === "+" || e.key === "=") changeZoom(-1);
      if (e.key === "-") changeZoom(1);
    };
    const gesture = (e) => e.preventDefault();
    window.addEventListener("touchstart", ts, { passive: true });
    window.addEventListener("touchmove", tm, { passive: false });
    window.addEventListener("touchend", te);
    window.addEventListener("wheel", wheel, { passive: false });
    window.addEventListener("keydown", key);
    document.addEventListener("gesturestart", gesture);
    return () => {
      window.removeEventListener("touchstart", ts); window.removeEventListener("touchmove", tm);
      window.removeEventListener("touchend", te); window.removeEventListener("wheel", wheel);
      window.removeEventListener("keydown", key); document.removeEventListener("gesturestart", gesture);
    };
  }, [changeZoom]);

  const click = (e, idx) => {
    const id = items[idx].id;
    if (!selecting && !(e.metaKey || e.ctrlKey)) { onOpen(idx); return; }
    setSelected((prev) => {
      const next = new Set(prev);
      if (e.shiftKey && lastClick.current != null) {
        const [a, b] = [Math.min(lastClick.current, idx), Math.max(lastClick.current, idx)];
        for (let i = a; i <= b; i++) next.add(items[i].id);
      } else if (next.has(id)) next.delete(id); else next.add(id);
      return next;
    });
    lastClick.current = idx;
  };

  const tiles = [];
  for (let r = range[0]; r < Math.min(range[1], rows); r++) {
    for (let c = 0; c < cols; c++) {
      const idx = r * cols + c;
      if (idx >= items.length) break;
      const it = items[idx];
      tiles.push(
        <Tile key={it.id} item={it} small={size < 70} sel={selecting ? selected.has(it.id) : null}
          style={{ transform: `translate(${c * (size + gap)}px, ${r * rowH}px)`, width: size, height: size }}
          onClick={(e) => click(e, idx)} />,
      );
    }
  }

  return (
    <>
      {label && <div className="date-float">{label}</div>}
      <div ref={ref} className="grid" style={{ height: rows * rowH }}>{tiles}</div>
    </>
  );
}

function Tile({ item, style, onClick, sel, small }) {
  const [state, setState] = useState("loading");
  return (
    <button className={`tile ${state}${sel ? " selected" : ""}`} style={style} onClick={onClick}>
      {state !== "error" ? <img src={api.thumbUrl(item.id)} alt="" decoding="async" draggable={false}
        onLoad={() => setState("loaded")} onError={() => setState("error")} /> : <ImageOff size={18} />}
      {!small && item.f & F.VIDEO ? <span className="badge br">{durationLabel(item.d)}</span> : null}
      {!small && item.f & F.FAV ? <Heart className="badge bl" size={13} fill="white" /> : null}
      {sel !== null && (sel ? <CheckCircle2 className="check on" size={22} /> : <Circle className="check" size={22} />)}
    </button>
  );
}

// ---------------------------------------------------------------------------
function Sheet({ title, onClose, children }) {
  return (
    <>
      <div className="scrim" onClick={onClose} />
      <div className="sheet" role="dialog" aria-label={title}>
        <div className="sheet-head"><b>{title}</b><button className="icon" onClick={onClose} aria-label="Close"><X size={18} /></button></div>
        <div className="sheet-body">{children}</div>
      </div>
    </>
  );
}

// ---------------------------------------------------------------------------
function Viewer({ list, index, byId, onIndex, onClose, onFav, onHide, onAlbum }) {
  const item = byId.get(list[index]?.id) ?? list[index];
  const [chrome, setChrome] = useState(true);
  const [info, setInfo] = useState(false);
  const [detail, setDetail] = useState(null);
  const [drag, setDrag] = useState(null); // {dx, dy}
  const [zoomed, setZoomed] = useState(false);
  const [playLive, setPlayLive] = useState(false);
  const start = useRef(null);

  const prev = useCallback(() => index > 0 && onIndex(index - 1), [index, onIndex]);
  const next = useCallback(() => index < list.length - 1 && onIndex(index + 1), [index, list.length, onIndex]);

  useEffect(() => { setZoomed(false); setPlayLive(false); }, [index]);
  useEffect(() => {
    if (!info || !item) return;
    setDetail(null);
    api.fetchItem(item.id).then(setDetail).catch(() => {});
  }, [info, item?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  // Preload neighbours so swiping feels instant.
  useEffect(() => {
    for (const d of [1, -1, 2]) {
      const n = list[index + d];
      if (n && !(n.f & F.VIDEO)) new Image().src = api.previewUrl(n.id);
    }
  }, [index, list]);

  useEffect(() => {
    const key = (e) => {
      if (e.key === "Escape") onClose();
      else if (e.key === "ArrowLeft") prev();
      else if (e.key === "ArrowRight") next();
      else if (e.key === "." || e.key === "f") onFav(item);
      else if (e.key === "i") setInfo((v) => !v);
    };
    window.addEventListener("keydown", key);
    const ov = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => { window.removeEventListener("keydown", key); document.body.style.overflow = ov; };
  }, [prev, next, onClose, onFav, item]);

  if (!item) return null;
  const isVideo = item.f & F.VIDEO;

  const onTouchStart = (e) => {
    if (e.touches.length !== 1 || zoomed) return;
    start.current = { x: e.touches[0].clientX, y: e.touches[0].clientY, axis: null };
  };
  const onTouchMove = (e) => {
    const s = start.current;
    if (!s) return;
    const dx = e.touches[0].clientX - s.x;
    const dy = e.touches[0].clientY - s.y;
    if (!s.axis && Math.hypot(dx, dy) > 8) s.axis = Math.abs(dx) > Math.abs(dy) ? "x" : "y";
    if (s.axis) setDrag(s.axis === "x" ? { dx, dy: 0 } : { dx: 0, dy });
  };
  const onTouchEnd = () => {
    const d = drag;
    start.current = null;
    setDrag(null);
    if (!d) return;
    if (d.dx > 70) prev();
    else if (d.dx < -70) next();
    else if (d.dy > 110) onClose();
    else if (d.dy < -80) setInfo(true);
  };

  const fav = item.f & F.FAV;
  const offset = drag ? `translate(${drag.dx}px, ${Math.max(0, drag.dy)}px) scale(${drag.dy > 0 ? 1 - Math.min(drag.dy, 300) / 1200 : 1})` : undefined;

  return (
    <div className={`viewer${chrome ? "" : " immersive"}${info ? " with-info" : ""}`}
      style={drag?.dy > 0 ? { background: `rgba(var(--viewer-rgb), ${1 - Math.min(drag.dy, 300) / 400})` } : undefined}>
      <header className="viewer-top">
        <button className="icon" onClick={onClose} aria-label="Back"><ChevronLeft size={22} /></button>
        <div className="viewer-title">
          <b>{fmtDayShort.format(item.date)}</b>
          <small>{[item.place?.name, fmtTime.format(item.date)].filter(Boolean).join(" · ")}</small>
        </div>
        <span className="viewer-count">{index + 1} / {list.length}</span>
      </header>

      <div className="stage" onTouchStart={onTouchStart} onTouchMove={onTouchMove} onTouchEnd={onTouchEnd}
        onClick={(e) => { if (e.target === e.currentTarget || e.target.tagName === "IMG") setChrome((c) => !c); }}>
        {index > 0 && <button className="nav prev" onClick={prev} aria-label="Previous"><ChevronLeft size={26} /></button>}
        <div className={`slide${drag ? " dragging" : ""}`} style={{ transform: offset }} key={item.id}>
          {isVideo ? (
            <video src={api.videoUrl(item.id)} poster={api.thumbUrl(item.id)} controls autoPlay playsInline />
          ) : (
            <Photo item={item} zoomed={zoomed} setZoomed={setZoomed} playLive={playLive} />
          )}
        </div>
        {index < list.length - 1 && <button className="nav next" onClick={next} aria-label="Next"><ChevronRight size={26} /></button>}
        {item.f & F.LIVE && !isVideo ? (
          <button className={`live-btn${playLive ? " on" : ""}`}
            onMouseEnter={() => setPlayLive(true)} onMouseLeave={() => setPlayLive(false)}
            onTouchStart={(e) => { e.stopPropagation(); setPlayLive(true); }} onTouchEnd={(e) => { e.stopPropagation(); setPlayLive(false); }}
            onClick={(e) => { e.stopPropagation(); setPlayLive((v) => !v); }}>
            <Play size={11} fill="currentColor" /> LIVE</button>
        ) : null}
      </div>

      <Filmstrip list={list} index={index} onIndex={onIndex} />

      <footer className="viewer-bar">
        <a className="icon" href={api.originalUrl(item.id)} aria-label="Download original" title="Download original"><Download size={21} /></a>
        <button className={`icon${fav ? " fav" : ""}`} onClick={() => onFav(item)} aria-label="Favorite" title="Favorite (.)">
          <Heart size={22} fill={fav ? "currentColor" : "none"} /></button>
        <button className={`icon${info ? " active" : ""}`} onClick={() => setInfo(!info)} aria-label="Info" title="Info (i)"><Info size={22} /></button>
        <button className="icon" onClick={() => onAlbum(item)} aria-label="Add to album" title="Add to Album"><FolderHeart size={21} /></button>
        <button className="icon" onClick={() => onHide(item)} aria-label="Hide" title={item.f & F.HIDDEN ? "Unhide" : "Hide"}>
          {item.f & F.HIDDEN ? <Eye size={21} /> : <EyeOff size={21} />}</button>
      </footer>

      {info && <InfoPanel item={item} detail={detail} onClose={() => setInfo(false)} />}
    </div>
  );
}

function Photo({ item, zoomed, setZoomed, playLive }) {
  const [hi, setHi] = useState(false);
  const [origin, setOrigin] = useState("50% 50%");
  const liveRef = useRef(null);
  useEffect(() => {
    const v = liveRef.current;
    if (!v) return;
    if (playLive) { v.currentTime = 0; v.play().catch(() => {}); } else v.pause();
  }, [playLive]);
  return (
    <div className={`photo${zoomed ? " zoomed" : ""}`} style={{ transformOrigin: origin }}
      onDoubleClick={(e) => {
        const r = e.currentTarget.getBoundingClientRect();
        setOrigin(`${((e.clientX - r.left) / r.width) * 100}% ${((e.clientY - r.top) / r.height) * 100}%`);
        setZoomed(!zoomed);
      }}>
      <img className="lo" src={api.thumbUrl(item.id)} alt="" draggable={false} />
      <img className={`hi${hi ? " ready" : ""}`} src={api.previewUrl(item.id)} alt="" draggable={false} onLoad={() => setHi(true)} />
      {item.f & F.LIVE ? <video ref={liveRef} className={`live${playLive ? " on" : ""}`} src={playLive ? api.liveUrl(item.id) : undefined} playsInline preload="none" /> : null}
    </div>
  );
}

function Filmstrip({ list, index, onIndex }) {
  const from = Math.max(0, index - 12);
  const to = Math.min(list.length, index + 13);
  return (
    <div className="filmstrip">
      {list.slice(from, to).map((it, k) => (
        <button key={it.id} className={from + k === index ? "on" : ""} onClick={() => onIndex(from + k)}>
          <img src={api.thumbUrl(it.id)} alt="" loading="lazy" /></button>
      ))}
    </div>
  );
}

function InfoPanel({ item, detail, onClose }) {
  const e = detail?.exif ?? {};
  const mp = item.w && item.h ? `${((item.w * item.h) / 1e6).toFixed(1)} MP · ` : "";
  const mb = detail?.size ? `${(detail.size / 1048576).toFixed(1)} MB` : "";
  const specs = [e.iso && `ISO ${Math.round(e.iso)}`, e.fl35 && `${Math.round(e.fl35)} mm`, e.f && `ƒ${e.f}`,
    e.exp && (e.exp < 1 ? `1/${Math.round(1 / e.exp)} s` : `${e.exp} s`)].filter(Boolean);
  return (
    <aside className="info">
      <div className="info-head"><b>{fmtDay.format(item.date)}</b><button className="icon" onClick={onClose} aria-label="Close info"><X size={18} /></button></div>
      <p className="muted">{fmtTime.format(item.date)}{detail?.tz ? ` (UTC${detail.tz})` : ""}</p>
      <div className="info-card">
        <b>{item.camera || (item.f & F.SHOT ? "Screenshot" : "Unknown camera")}</b>
        {detail?.lens && <p className="muted">{detail.lens}</p>}
        <p className="muted">{item.name}</p>
        <p className="muted">{item.w ? `${mp}${item.w} × ${item.h}` : ""}{mb ? ` · ${mb}` : ""}{item.d ? ` · ${durationLabel(item.d)}` : ""}</p>
        {specs.length > 0 && <div className="specs">{specs.map((s) => <span key={s}>{s}</span>)}</div>}
      </div>
      {detail?.lat != null && (
        <a className="info-card place" target="_blank" rel="noreferrer"
          href={`https://maps.apple.com/?ll=${detail.lat},${detail.lon}&q=${encodeURIComponent(detail.place?.name || "Photo")}`}>
          <MapPin size={16} />
          <span><b>{detail.place?.name || "Location"}</b><small>{[detail.place?.region, detail.place?.country].filter(Boolean).join(", ") || `${detail.lat.toFixed(4)}, ${detail.lon.toFixed(4)}`}</small></span>
        </a>
      )}
      <div className="info-actions">
        {!(item.f & F.VIDEO) && <a className="pill" href={`${api.previewUrl(item.id)}?download=1`}>Download JPEG</a>}
        <a className="pill" href={api.originalUrl(item.id)}>Download Original</a>
      </div>
    </aside>
  );
}
