const json = (r) => {
  if (!r.ok) throw new Error(`Request failed (${r.status})`);
  return r.json();
};
const post = (url, body, method = "POST") =>
  fetch(url, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).then(json);

// Flag bits — keep in sync with app.py
export const F = { FAV: 1, LIVE: 2, HIDDEN: 4, SHOT: 8, VIDEO: 16, SELFIE: 32, PANO: 64 };

export async function fetchLibrary() {
  const d = await fetch("/api/library").then(json);
  const c = d.items;
  const items = c.id.map((id, i) => {
    const place = c.p[i] >= 0 ? d.places[c.p[i]] : null;
    const camera = c.c[i] >= 0 ? d.cameras[c.c[i]] : null;
    const date = new Date(c.t[i] * 1000); // wall-clock time; always format in UTC
    return {
      id, t: c.t[i], w: c.w[i], h: c.h[i], f: c.f[i], d: c.d[i], name: c.n[i], place, camera, date,
      year: date.getUTCFullYear(),
    };
  });
  for (const it of items) it.search = searchText(it);
  return { version: d.version, items, albums: d.albums };
}

const MONTHS = ["january","february","march","april","may","june","july","august","september","october","november","december"];

function searchText(it) {
  const p = it.place;
  return [
    " ", it.name, p?.name, p?.region, p?.country, it.camera, MONTHS[it.date.getUTCMonth()], it.year,
    it.f & F.VIDEO ? "video" : "photo", it.f & F.LIVE ? "live" : "", it.f & F.SHOT ? "screenshot" : "",
    it.f & F.SELFIE ? "selfie" : "", it.f & F.PANO ? "panorama" : "", it.f & F.FAV ? "favorite" : "",
  ].filter(Boolean).join(" ").toLowerCase();
}

export const fetchStatus = () => fetch("/api/status").then(json);
export const fetchItem = (id) => fetch(`/api/item/${id}`).then(json);
export const setFlags = (ids, flags) => post("/api/items/flags", { ids, ...flags });
export const createAlbum = (name, ids) => post("/api/albums", { name, ids });
export const addToAlbum = (aid, ids) => post(`/api/albums/${aid}/add`, { ids });
export const removeFromAlbum = (aid, ids) => post(`/api/albums/${aid}/remove`, { ids });
export const renameAlbum = (aid, name) => post(`/api/albums/${aid}`, { name }, "PATCH");
export const deleteAlbum = (aid) => fetch(`/api/albums/${aid}`, { method: "DELETE" }).then(json);
export const rescan = () => fetch("/api/rescan", { method: "POST" }).then(json);

export const thumbUrl = (id) => `/t/${id}.webp`;
export const previewUrl = (id) => `/p/${id}.jpg`;
export const videoUrl = (id) => `/v/${id}`;
export const liveUrl = (id) => `/live/${id}`;
export const originalUrl = (id) => `/o/${id}`;

export function downloadZip(ids) {
  const form = document.createElement("form");
  form.method = "POST";
  form.action = "/api/download";
  const input = Object.assign(document.createElement("input"), { type: "hidden", name: "ids", value: ids.join(",") });
  form.appendChild(input);
  document.body.appendChild(form);
  form.submit();
  form.remove();
}
