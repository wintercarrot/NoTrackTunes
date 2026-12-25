// NoTrackTunes web UI. Vanilla JS, no external resources.
// Security: untrusted tag text is only ever inserted via textContent, never innerHTML.
"use strict";

const $ = (sel) => document.querySelector(sel);
const audio = $("#audio");
const state = { queue: [], current: 0, view: "tracks", viewArg: null, list: [], playlists: [], features: {}, selected: new Set() };
let dlPoll = null;

// ---------- API ----------
async function api(path, opts = {}) {
  const res = await fetch("/api" + path, {
    credentials: "same-origin",
    headers: opts.body ? { "Content-Type": "application/json" } : {},
    ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (res.status === 401) { showLogin(); throw new Error("auth"); }
  if (!res.ok) {
    const text = await res.text();
    let msg = text || res.statusText;
    try { const d = JSON.parse(text).detail; if (typeof d === "string") msg = d; else if (d) msg = "Invalid request"; } catch {}
    const err = new Error(msg); err.status = res.status;
    throw err;
  }
  return res.status === 204 ? null : res.json();
}

// Every matching song, page by page (the server sends at most 5000 per request).
async function allTracks(params) {
  const out = [];
  for (;;) {
    const p = new URLSearchParams(params); p.set("limit", "5000"); p.set("offset", String(out.length));
    const page = await api("/tracks?" + p);
    out.push(...page);
    if (page.length < 5000 || out.length >= 200000) return out;
  }
}

// ---------- which app shows this page ----------
// The Mac app adds "NoTrackTunesMac" to its user agent, the Android app "NoTrackTunesApp";
// the Windows/Linux window opens the page with ?shell=desktop.
const SHELL = (() => {
  const ua = navigator.userAgent;
  if (/\bNoTrackTunesMac\b/.test(ua)) return "mac";
  if (/\bNoTrackTunesApp\b/.test(ua)) return "android";
  const q = new URLSearchParams(location.search).get("shell");
  if (q === "desktop") sessionStorage.setItem("shell", "desktop");
  return sessionStorage.getItem("shell") === "desktop" ? "desktop" : "browser";
})();
const IN_APP = SHELL === "mac" || SHELL === "desktop";

// ---------- language (English source texts; German from i18n-de.js) ----------
const LANG = localStorage.getItem("lang") ?? "system";
const GERMAN = typeof I18N_DE !== "undefined" &&
  (LANG === "de" || (LANG === "system" && (navigator.language || "").toLowerCase().startsWith("de")));
const PATTERNS = GERMAN ? I18N_DE.patterns.map(([re, t]) => [new RegExp(re, "s"), t]) : [];
function T(s) {
  if (!GERMAN || typeof s !== "string" || !s) return s;
  const w = I18N_DE.words[s];
  if (w !== undefined) return w;
  for (const [re, t] of PATTERNS) if (re.test(s)) return s.replace(re, t);
  return s;
}
if (GERMAN) {
  document.documentElement.lang = "de";
  for (const f of ["alert", "confirm", "prompt"]) { const orig = window[f].bind(window); window[f] = (m, ...a) => orig(T(m), ...a); }
}
// The static page (index.html): translate its texts and tooltips once.
function translatePage(root) {
  if (!GERMAN) return;
  const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let n = walk.nextNode(); n; n = walk.nextNode()) {
    const t = n.nodeValue.trim();
    if (t) { const d = T(t); if (d !== t) n.nodeValue = n.nodeValue.replace(t, d); }
  }
  root.querySelectorAll("[title],[placeholder]").forEach((e) => {
    for (const a of ["title", "placeholder"]) if (e.hasAttribute(a)) e.setAttribute(a, T(e.getAttribute(a)));
  });
}
translatePage(document.body);
const HERE = T(IN_APP ? "this computer" : SHELL === "android" ? "this phone" : "this browser");
const Here = HERE[0].toUpperCase() + HERE.slice(1);
// "Music app" look (big covers, player on top): the default in the desktop apps, a setting in browsers.
// Layouts: "music" (covers, album pages, player on top), "clear" (music look, calmer: fewer columns, bigger rows),
// "classic" (compact lists, player at the bottom).
const LAYOUT = (() => { const l = localStorage.getItem("layout") ?? (IN_APP ? "music" : "classic"); return ["music", "clear", "classic"].includes(l) ? l : "classic"; })();
const MUSIC_LOOK = LAYOUT !== "classic";
if (MUSIC_LOOK) document.body.classList.add("ml");
if (LAYOUT === "clear") document.body.classList.add("clear");
// Theme + accent colour (per browser / app window).
const ACCENTS = [["", "Default"], ["#4fb38a", "Green"], ["#f0566e", "Red"], ["#3b82f6", "Blue"], ["#8b5cf6", "Purple"],
  ["#ec4899", "Pink"], ["#f59e0b", "Orange"], ["#14b8a6", "Teal"], ["#9ca3af", "Grey"]];
function applyTheme() {
  const mode = localStorage.getItem("theme") ?? "system", accent = localStorage.getItem("accent") ?? "";
  document.documentElement.classList.toggle("dark", mode === "dark");
  document.documentElement.classList.toggle("light", mode === "light");
  if (/^#[0-9a-f]{6}$/i.test(accent)) document.body.style.setProperty("--accent", accent); else document.body.style.removeProperty("--accent");
  appIcon();
}

// The icon (tab, and the Dock in the Mac app) in the accent colour: rounded square + note, drawn locally.
function appIcon() {
  const color = getComputedStyle(document.body).getPropertyValue("--accent").trim() || "#4fb38a";
  const c = document.createElement("canvas"); c.width = c.height = 256;
  const g = c.getContext("2d");
  g.fillStyle = color; g.beginPath(); g.roundRect(22, 22, 212, 212, 46); g.fill();
  g.fillStyle = "#fff";
  g.beginPath(); g.ellipse(124, 166, 25, 22, 0, 0, 2 * Math.PI); g.fill();   // note head
  g.fillRect(134, 70, 14, 98);                                               // stem
  g.fillRect(134, 70, 52, 30);                                               // flag
  const url = c.toDataURL("image/png");
  let link = document.querySelector("link[rel=icon]");
  if (link) link.href = url;
  try { window.webkit?.messageHandlers?.appIcon?.postMessage(url); } catch { /* not the Mac app */ }
}
applyTheme();
if (IN_APP) document.body.classList.add("desktop-app");
// ☰ (slim windows): the sidebar slides in; picking something or clicking beside it closes it again.
$("#menu-btn")?.addEventListener("click", (e) => { e.stopPropagation(); document.body.classList.toggle("side-open"); });
document.addEventListener("click", (e) => {
  if (!document.body.classList.contains("side-open")) return;
  const side = $("#sidebar");
  if (!side.contains(e.target) || e.target.closest("nav button")) document.body.classList.remove("side-open");
});
document.addEventListener("keydown", (e) => { if (e.key === "Escape") document.body.classList.remove("side-open"); });

// Menus from the player bar: above it (bar at the bottom) or below it (bar on top, music look).
function placeAbovePlayer(menu, r) {
  if (MUSIC_LOOK) menu.style.top = (r.bottom + 6) + "px";
  else menu.style.bottom = (innerHeight - r.top + 6) + "px";
}

// ---------- DOM helpers ----------
function el(tag, props = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, k === "title" || k === "placeholder" || k === "aria-label" ? T(v) : v);
  }
  // Song/artist/album names sit in table cells, tile labels and page headings: never translate those.
  const data = tag === "td" || tag === "h2" || /\btile-label\b/.test(props.class ?? "");
  for (const c of children) e.append(c instanceof Node ? c : document.createTextNode((data ? c : T(c)) ?? ""));
  return e;
}
const fmtTime = (s) => {
  if (!isFinite(s) || s == null) return "";
  s = Math.round(s);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
};

// ---------- auth ----------
function showLogin() { $("#login").hidden = false; $("#login-token").focus(); }
$("#login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/session", { method: "POST", body: { token: $("#login-token").value } });
    $("#login").hidden = true; $("#login-token").value = ""; $("#login-error").textContent = T("");
    boot();
  } catch { $("#login-error").textContent = T("Invalid token"); }
});

// ---------- views ----------
async function show(view, arg = null) {
  if (view !== state.view || JSON.stringify(arg) !== JSON.stringify(state.viewArg)) colSort = { key: null, dir: 1 };   // a new list starts in its own order
  state.view = view; state.viewArg = arg;
  $("#search").hidden = view === "settings";
  if ($(`#tools [data-view="${view}"]`)) $("#tools").open = true;  // search makes no sense on the settings page
  document.querySelectorAll("#sidebar nav button").forEach((b) => {
    b.classList.toggle("active", b.dataset.view === view && (b.dataset.arg ?? null) === (arg === null ? null : String(arg)));
  });
  const content = $("#content"), actions = $("#actions"), title = $("#view-title");
  actions.replaceChildren(); title.textContent = T("");
  clearInterval(dlPoll); dlPoll = null;
  clearInterval(linkPoll); linkPoll = null;
  if (view === "downloads") return showDownloads(arg);
  if (view === "recs") return showRecs(arg);
  if (view === "sync") return showSync();
  if (view === "duplicates") return showDuplicates();
  if (view === "trash") return showTrash();
  if (view === "settings") return showSettings();
  if (view === "taghistory") return showTagHistory();
  if (view === "smart") return showSmart(arg);
  if (view === "linked") return showLinked(arg);
  if (view === "search") return showSearch(arg);
  if (view === "insights") return showInsights(arg);
  if (view === "smartedit") return editSmart(arg);
  if (view === "podcasts") return showPodcasts(arg);
  if (view === "changes") return showChanges();
  if (view === "cleanup") return showCleanup();
  if (view === "favourites") {
    title.textContent = T("❤ Favourites");
    const favs = await api("/favourites");
    if (favs.length) actions.append(radioButton("Favourites mix", () => api(`/radio?track_id=${favs[Math.floor(Math.random() * favs.length)].id}`)));
    renderTracks(favs);
    if (!favs.length) content.replaceChildren(el("p", { class: "empty" }, "No favourites yet. Click ♡ next to a song (or in the player) to add it."));
    return;
  }
  if (view === "album") return showAlbum(arg);
  if (view === "artist") return showArtist(arg);
  if (view === "recent") {
    title.textContent = T("Recently added");
    const albums = await api("/albums?sort=recent&limit=60");
    return renderTiles(albums.map(albumTileData));
  }
  if (view === "continue") {
    title.textContent = T("Continue listening");
    const list = await api("/resume");
    renderTracks(list);
    document.querySelectorAll("tr.track").forEach((tr, i) => tr.children[2].append(el("small", { class: "hint" }, `  ⏯ ${fmtTime(list[i].position)}`)));
    return;
  }
  const q = $("#search").value.trim();

  if (q && ["artists", "albums", "genres"].includes(view)) view = "tracks";

  if (view === "tracks") {
    const params = new URLSearchParams();
    if (q) params.set("q", q);
    if (arg?.artist) params.set("artist", arg.artist);
    if (arg?.album) params.set("album", arg.album);
    if (arg?.genre) params.set("genre", arg.genre);
    const tracks = await allTracks(params);
    title.textContent = arg ? Object.values(arg).join(" — ") : (q ? `Results for “${q}”` : "All tracks");
    renderTracks(tracks);
    if (arg?.artist) actions.append(radioButton("Artist radio", () => api(`/radio?artist=${encodeURIComponent(arg.artist)}`)));
    if (arg?.genre) actions.append(radioButton("Genre radio", () => api(`/radio?genre=${encodeURIComponent(arg.genre)}`)));
  } else if (view === "artists") {
    const artists = await api("/artists");
    title.textContent = T(`${artists.length} artists`);
    renderTiles(artists.map((a) => ({ label: a, onclick: () => show("artist", a), round: true })));
  } else if (view === "albums") {
    const albums = await api("/albums");
    title.textContent = T(`${albums.length} albums`);
    actions.append(el("button", { title: "Look up covers for albums that have none (MusicBrainz / Cover Art Archive)", onclick: () => findCovers() }, "🖼 Find missing covers"));
    renderTiles(albums.map(albumTileData));
  } else if (view === "genres") {
    const genres = await api("/genres");
    title.textContent = T(`${genres.length} genres`);
    renderTiles(genres.map((g) => ({ label: g, onclick: () => show("tracks", { genre: g }) })));
  } else if (view === "queue") {
    title.textContent = T("Play queue");
    actions.append(el("button", { onclick: () => setQueue([], 0) }, "Clear queue"));
    renderTracks(state.queue, { queueView: true });
  } else if (view === "playlist") {
    const p = await api(`/playlists/${arg}`);
    title.textContent = p.name;
    actions.append(
      el("button", { onclick: async () => {
        const name = prompt("Rename playlist", p.name);
        if (name?.trim()) { await api(`/playlists/${arg}`, { method: "PATCH", body: { name } }); loadPlaylists(); show("playlist", arg); }
      } }, "Rename"),
      el("button", { onclick: async () => {
        if (confirm(`Delete playlist “${p.name}”? (Your music files are not affected.)`)) {
          await api(`/playlists/${arg}`, { method: "DELETE" }); loadPlaylists(); show("tracks");
        }
      } }, "Delete playlist"),
      el("a", { class: "button", href: `/api/playlists/${arg}/export?format=m3u8`, download: "" }, "Export M3U"),
      el("a", { class: "button", href: `/api/playlists/${arg}/export?format=csv`, download: "" }, "Export CSV"),
    );
    renderTracks(p.tracks, { playlistId: arg });
    if (p.missing?.length) $("#content").append(missingBox(p, arg));
  }
}

function renderTiles(items) {
  const content = $("#content");
  if (!items.length) return content.replaceChildren(el("p", { class: "empty" }, "Nothing here yet."));
  content.replaceChildren(tileGrid(items));
}
function tileGrid(items) {
  return el("div", { class: "grid" + (items[0]?.cover ? " covers" : "") },
    ...items.map((i) => el("button", { class: "tile" + (i.round ? " round" : ""), onclick: i.onclick },
      ...(i.cover ? [coverImg(i.cover)] : []), el("span", { class: "tile-label" }, i.label), el("small", {}, i.sub ?? ""))));
}
// COVER_V changes after covers were saved, so the browser doesn't keep showing its remembered "no cover".
let COVER_V = Number(sessionStorage.getItem("cover-v") || 0);
const bumpCovers = () => { COVER_V = Date.now(); sessionStorage.setItem("cover-v", String(COVER_V)); };
const albumCover = (album, artist) => `/api/albums/cover?album=${encodeURIComponent(album)}${artist ? `&artist=${encodeURIComponent(artist)}` : ""}${COVER_V ? `&v=${COVER_V}` : ""}`;
const albumTileData = (a) => ({
  label: a.album, sub: [a.artist, yearOf(a.year)].filter(Boolean).join(" · "), cover: albumCover(a.album, a.artist),
  onclick: () => show("album", { album: a.album, artist: a.artist }),
});
const yearOf = (y) => y ? String(y).slice(0, 4) : "";   // some tags hold a date (20210514)
const shuffled = (ids) => { ids = [...ids]; for (let i = ids.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [ids[i], ids[j]] = [ids[j], ids[i]]; } return ids; };
const fmtLong = (s) => { const m = Math.round((s || 0) / 60); return m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m} min`; };

// Album page: big cover, title, artist, Play / Shuffle, the songs in album order.
async function showAlbum(arg) {
  const params = new URLSearchParams({ album: arg.album });
  let tracks = await allTracks(params);
  if (arg.artist) {
    const mine = tracks.filter((t) => (t.albumartist || t.artist) === arg.artist);
    if (mine.length) tracks = mine;
  }
  $("#view-title").textContent = MUSIC_LOOK ? "" : arg.album;
  renderTracks(tracks, { noActions: true, albumView: true });
  const ids = tracks.map((t) => t.id);
  const years = [...new Set(tracks.map((t) => yearOf(t.year)).filter(Boolean))], genres = [...new Set(tracks.map((t) => t.genre).filter(Boolean))];
  const heroCover = coverImg(albumCover(arg.album, arg.artist));
  const findBtn = el("button", { hidden: "", title: "Look this album up on MusicBrainz and save its cover next to the songs",
    onclick: () => findCovers([{ album: arg.album, artist: arg.artist }]) }, "🖼 Find cover");
  heroCover.addEventListener("error", () => { findBtn.hidden = false; });
  const pick = el("input", { type: "file", accept: "image/jpeg,image/png", hidden: "" });
  pick.addEventListener("change", async () => {
    const f = pick.files[0]; if (!f) return;
    try {
      const q = new URLSearchParams({ album: arg.album, ...(arg.artist ? { artist: arg.artist } : {}) });
      const r = await fetch("/api/albums/cover?" + q, { method: "PUT", body: f, credentials: "same-origin", headers: { "Content-Type": f.type || "application/octet-stream" } });
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
      bumpCovers(); show("album", arg);
    } catch (err) { alert(T("Could not save the cover: ") + err.message); }
  });
  const chooseBtn = el("button", { title: "Use an image from this computer as the cover (saved as cover.jpg in the album folder)",
    onclick: () => pick.click() }, "🖼 Choose cover image…");
  const head = el("div", { class: "hero" }, heroCover,
    el("div", { class: "hero-text" },
      el("small", {}, "Album"),
      el("h2", {}, arg.album),
      ...(arg.artist ? [el("button", { class: "link", onclick: () => show("artist", arg.artist) }, arg.artist)] : []),
      el("p", { class: "hint" }, [genres.slice(0, 2).join(", "), years.join("–"), `${tracks.length} songs, ${fmtLong(tracks.reduce((a, t) => a + (t.duration || 0), 0))}`].filter(Boolean).join(" · ")),
      el("div", { class: "row" },
        el("button", { class: "primary", onclick: () => setQueue(ids, 0, true) }, "▶ Play"),
        el("button", { onclick: () => setQueue(shuffled(ids), 0, true) }, "🔀 Shuffle"),
        ...(ids.length ? [radioButton("Radio", () => api(`/radio?track_id=${ids[0]}`))] : []), findBtn, chooseBtn, pick)));
  $("#content").prepend(head);
}

// Artist page: Play / Shuffle / radio, the albums as covers, then all songs.
async function showArtist(name) {
  const [albums, tracks] = await Promise.all([api(`/albums?artist=${encodeURIComponent(name)}`), allTracks({ artist: name })]);
  $("#view-title").textContent = MUSIC_LOOK ? "" : name;
  renderTracks(tracks, { noActions: true });
  const ids = tracks.map((t) => t.id);
  $("#content").prepend(
    el("div", { class: "hero artist" },
      el("div", { class: "hero-text" }, el("small", {}, "Artist"), el("h2", {}, name),
        el("p", { class: "hint" }, `${albums.length} albums · ${tracks.length} songs`),
        el("div", { class: "row" },
          el("button", { class: "primary", onclick: () => setQueue(ids, 0, true) }, "▶ Play"),
          el("button", { onclick: () => setQueue(shuffled(ids), 0, true) }, "🔀 Shuffle"),
          radioButton("Artist radio", () => api(`/radio?artist=${encodeURIComponent(name)}`))))),
    ...(albums.length ? [el("h4", {}, "Albums"), tileGrid(albums.map(albumTileData))] : []),
    el("h4", {}, "Songs"));
}
// Cover image that quietly disappears when there is no art.
function coverImg(src) {
  const img = el("img", { class: "cover", alt: "", loading: "lazy", src });
  img.addEventListener("error", () => img.classList.add("none"));
  return img;
}

// Click a column header to sort (again: reverse, third time: original order). Not in the queue (its order is the queue).
const COL_SORT = { title: (t) => t.title, artist: (t) => t.artist, album: (t) => t.album, duration: (t) => t.duration,
  plays: (t) => t.plays ?? 0, rating: (t) => (t.loved ? 10 : 0) + (t.rating ?? 0), track_no: (t) => (t.disc_no ?? 0) * 1000 + (t.track_no ?? 0) };
let colSort = { key: null, dir: 1 };
function sortTracks(tracks) {
  const get = COL_SORT[colSort.key];
  if (!get) return tracks;
  const coll = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });
  return [...tracks].sort((a, b) => {
    const x = get(a), y = get(b);
    if (x == null || x === "") return 1; if (y == null || y === "") return -1;   // empty values last
    return colSort.dir * (typeof x === "number" ? x - y : coll.compare(String(x), String(y)));
  });
}
let renderToken = 0;
function renderTracks(tracks, opts = {}) {
  if (!opts.queueView) tracks = sortTracks(tracks);
  state.list = tracks;
  state.selected.clear();
  const content = $("#content");
  if (tracks.length && !opts.noActions) {
    $("#actions").prepend(
      el("button", { onclick: () => setQueue(tracks.map((t) => t.id), 0, true) }, "▶ Play all"),
      el("button", { onclick: () => {
        const ids = tracks.map((t) => t.id);
        for (let i = ids.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [ids[i], ids[j]] = [ids[j], ids[i]]; }
        setQueue(ids, 0, true);
      } }, "🔀 Shuffle"),
    );
  }
  if (!tracks.length) {
    const msg = state.view === "tracks" && !$("#search").value
      ? "Your library is empty. Configure a music folder and click “Rescan library”."
      : "No tracks.";
    return content.replaceChildren(el("p", { class: "empty" }, msg));
  }
  const playingId = state.queue[state.current]?.id;
  let lastClicked = -1;
  const boxes = [];
  const makeRow = (t, i) => {
    const box = el("input", { type: "checkbox", title: "Select (Shift-click: a range)", ...(state.selected.has(t.id) ? { checked: "" } : {}) });
    boxes[i] = box;
    box.addEventListener("click", (e) => {
      e.stopPropagation();
      const on = box.checked;
      const [a, b] = e.shiftKey && lastClicked >= 0 ? [Math.min(lastClicked, i), Math.max(lastClicked, i)] : [i, i];
      for (let k = a; k <= b; k++) { if (boxes[k]) boxes[k].checked = on; on ? state.selected.add(tracks[k].id) : state.selected.delete(tracks[k].id); }
      lastClicked = i; selectionBar(opts);
    });
    const tr = el("tr", { class: "track" + (t.id === playingId ? " playing" : "") },
      el("td", { class: "sel" }, box),
      el("td", { class: "num" }, String(t.track_no ?? "")),
      titleCell(t), el("td", {}, t.artist ?? ""), el("td", {}, t.album ?? ""),
      el("td", { class: "num" }, fmtTime(t.duration)),
      el("td", { class: "num" }, t.plays ? String(t.plays) : ""),
      el("td", { class: "rate" }, ...(t.src ? [] : [loveButton(t), stars(t)])),
      el("td", { class: "act" }, el("button", { title: "More", onclick: (e) => { e.stopPropagation(); trackMenu(e, t, i, opts); } }, "⋯")),
    );
    tr.addEventListener("dblclick", () => opts.queueView ? playIndex(i) : setQueue(tracks.map((x) => x.id), i, true));
    return tr;
  };
  // Long lists: the first rows right away, the rest in small batches, so the window (and the sidebar)
  // stays responsive while thousands of songs are added. A newer list stops an older one's batches.
  const FIRST = 150, BATCH = 400, token = ++renderToken;
  const rows = tracks.slice(0, FIRST).map((t, i) => makeRow(t, i));
  const all = el("input", { type: "checkbox", title: "Select all" });
  all.addEventListener("change", () => {
    tracks.forEach((t, k) => { if (boxes[k]) boxes[k].checked = all.checked; all.checked ? state.selected.add(t.id) : state.selected.delete(t.id); });
    selectionBar(opts);
  });
  const tbody = el("tbody", {}, ...rows);
  // More rows only when you scroll near the end: thousands of table rows at once made WebKit (the Mac app) sluggish.
  let shown = Math.min(FIRST, tracks.length);
  const sentinel = el("div", { class: "list-more" });
  const more = () => {
    if (token !== renderToken || shown >= tracks.length) return;
    const frag = document.createDocumentFragment();
    const end = Math.min(shown + BATCH, tracks.length);
    for (let i = shown; i < end; i++) frag.append(makeRow(tracks[i], i));
    tbody.append(frag);
    shown = end;
    // Still near the end (big screen, fast scroll)? The observer won't fire again by itself.
    requestAnimationFrame(() => { if (sentinel.isConnected && sentinel.getBoundingClientRect().top < innerHeight + 1500) more(); });
  };
  if (tracks.length > shown) {
    const io = new IntersectionObserver((entries) => {
      if (token !== renderToken || shown >= tracks.length) return io.disconnect();
      if (entries.some((e) => e.isIntersecting)) more();
    }, { rootMargin: "1500px 0px" });
    setTimeout(() => io.observe(sentinel), 0);
  }
  content.replaceChildren(el("div", { id: "selbar", hidden: "" }), el("table", { class: "songs" },
    el("thead", {}, el("tr", {}, el("th", { class: "sel" }, all), ...[["track_no", "#"], ["title", "Title"], ["artist", "Artist"],
      ["album", "Album"], ["duration", "Time"], ["plays", "Plays"], ["rating", "Rating"]].map(([key, label]) => {
      if (opts.queueView) return el("th", {}, label);
      const th = el("th", { class: "sortable" + (colSort.key === key ? " sorted" : ""), title: "Sort" }, label,
        colSort.key === key ? (colSort.dir > 0 ? " ▲" : " ▼") : "");
      th.addEventListener("click", () => {
        colSort = colSort.key !== key ? { key, dir: key === "plays" || key === "rating" ? -1 : 1 }
          : colSort.dir === (key === "plays" || key === "rating" ? -1 : 1) ? { key, dir: -colSort.dir } : { key: null, dir: 1 };
        show(state.view, state.viewArg);
      });
      return th;
    }), el("th", {}))),
    tbody), sentinel,
    el("div", { class: "list-foot" }, T(`${tracks.length} songs`) + " · " + fmtLong(tracks.reduce((a, t) => a + (t.duration || 0), 0))
      + (colSort.key && !opts.queueView ? " · " + T("sorted") : "")));
}

/** Title cell: click a song once to select it, click its title again to rename it (like iTunes). */
function titleCell(t) {
  const td = el("td", { class: "title-cell" }, t.title ?? "");
  if (t.src) return td;
  td.addEventListener("click", (e) => {
    const tr = td.closest("tr");
    if (!tr.classList.contains("focus")) {
      document.querySelectorAll("tr.track.focus").forEach((x) => x.classList.remove("focus"));
      tr.classList.add("focus");
      return;
    }
    if (td.querySelector("input") || e.detail !== 1) return;
    // Wait a moment: a double click plays the song instead.
    clearTimeout(td._edit);
    td._edit = setTimeout(() => { if (needTagging()) editTitle(td, t); }, 400);
  });
  td.addEventListener("dblclick", () => clearTimeout(td._edit));
  return td;
}
function editTitle(td, t) {
  const old = t.title ?? "";
  const input = el("input", { type: "text", class: "inline-edit", value: old });
  let done = false;
  const finish = async (save) => {
    if (done) return; done = true;
    const val = input.value.trim();
    td.replaceChildren(save && val ? val : old);
    if (!save || !val || val === old) return;
    try {
      await api(`/tagging/tracks/${t.id}/apply`, { method: "POST", body: { values: { title: val }, source: "manual" } });
      t.title = val;
      state.queue.forEach((q) => { if (q.id === t.id) q.title = val; });
      if (state.queue[state.current]?.id === t.id && !live.target) $("#np-title").textContent = val;
    } catch (err) { td.replaceChildren(old); alert(T("Could not write tags: ") + err.message); }
  };
  input.addEventListener("keydown", (e) => {
    e.stopPropagation();
    if (e.key === "Enter") finish(true);
    if (e.key === "Escape") finish(false);
  });
  input.addEventListener("blur", () => finish(true));
  ["click", "dblclick"].forEach((ev) => input.addEventListener(ev, (e) => e.stopPropagation()));
  td.replaceChildren(input);
  input.focus(); input.select();
}

function trackMenu(ev, track, index, opts) {
  document.querySelector(".menu")?.remove();
  const close = () => menu.remove();
  const item = (label, fn) => el("button", { onclick: async () => {
    close();
    try { await fn(); } catch (err) { alert(err.message); }
  } }, label);
  const menu = el("div", { class: "menu" },
    item("Play next", () => { const ids = state.queue.map((t) => t.id); ids.splice(state.current + 1, 0, track.id); setQueue(ids, state.current); }),
    item("Add to queue", () => setQueue([...state.queue.map((t) => t.id), track.id], state.current)),
    ...(track.src ? [] : [item("📻 Start radio from this song", () => playRadio(() => api(`/radio?track_id=${track.id}`)))]),
    ...(track.src ? [] : [item("ℹ Metadata…", () => openTagger(track))]),
    ...(track.src || !ON_THIS_COMPUTER ? [] : [item(REVEAL_LABEL, () => api(`/tracks/${track.id}/reveal`, { method: "POST" }).catch((e) => alert(e.message)))]),
    ...(state.playlists.length > 5
      ? [el("button", { onclick: (e) => { e.stopPropagation(); close(); playlistMenu(e, [track.id]); } }, "Add to playlist ▸")]
      : state.playlists.map((p) => item(`Add to “${p.name}”`, () => addToPlaylist(p.id, [track.id])))),
    ...(opts.playlistId ? [item("Remove from playlist", async () => {
      const ids = state.list.map((t) => t.id); ids.splice(index, 1);
      await api(`/playlists/${opts.playlistId}/tracks`, { method: "PUT", body: { track_ids: ids } }); loadPlaylists(); show("playlist", opts.playlistId);
    })] : []),
    ...(opts.queueView ? [item("Remove from queue", () => {
      const ids = state.queue.map((t) => t.id); ids.splice(index, 1);
      setQueue(ids, index < state.current ? state.current - 1 : state.current);
    })] : []),
  );
  menu.style.left = Math.min(ev.clientX, innerWidth - 200) + "px";
  menu.style.top = Math.min(ev.clientY, innerHeight - 40 * menu.childElementCount) + "px";
  document.body.append(menu);
  setTimeout(() => document.addEventListener("click", close, { once: true }));
}

const ON_THIS_COMPUTER = ["localhost", "127.0.0.1", "[::1]", "::1"].includes(location.hostname);
const REVEAL_LABEL = /Mac/.test(navigator.platform) ? "Show in Finder" : /Win/.test(navigator.platform) ? "Show in Explorer" : "Show in folder";
async function addToPlaylist(id, ids) { await api(`/playlists/${id}/tracks`, { method: "POST", body: { track_ids: ids } }); loadPlaylists(); }
/** Many playlists: a second menu with a filter instead of one long list. */
function playlistMenu(ev, ids) {
  document.querySelector(".menu")?.remove();
  const close = () => { menu.remove(); document.removeEventListener("click", outside); };
  const outside = (e) => { if (!menu.contains(e.target)) close(); };
  const filter = el("input", { type: "search", placeholder: "Find playlist…" });
  const list = el("div", { class: "pl-list" });
  const fill = () => {
    const q = filter.value.trim().toLowerCase();
    list.replaceChildren(...state.playlists.filter((p) => !q || p.name.toLowerCase().includes(q))
      .map((p) => el("button", { onclick: async () => { close(); await addToPlaylist(p.id, ids); } }, p.name)));
  };
  filter.addEventListener("input", fill);
  filter.addEventListener("keydown", (e) => { if (e.key === "Escape") close(); if (e.key === "Enter") list.querySelector("button")?.click(); });
  fill();
  const menu = el("div", { class: "menu" }, el("small", {}, "Add to playlist"), filter, list);
  menu.style.left = Math.min(ev.clientX, innerWidth - 240) + "px";
  menu.style.top = Math.max(8, Math.min(ev.clientY, innerHeight - 360)) + "px";
  document.body.append(menu);
  filter.focus();
  setTimeout(() => document.addEventListener("click", outside));
}

// ---------- downloads (only shown when the feature is enabled) ----------
// ---------- previews (download results): one clip at a time, outside the main player ----------
const previewAudio = new Audio();
let previewBtn = null, previewEnd = 0;
function stopPreview() { previewAudio.pause(); if (previewBtn) previewBtn.textContent = "▶"; previewBtn = null; }
previewAudio.addEventListener("ended", stopPreview);
previewAudio.addEventListener("timeupdate", () => { if (previewBtn && previewAudio.currentTime >= previewEnd) stopPreview(); });
/** ▶ for a search result: 30 seconds from about a third into the song, streamed through the engine. */
function previewButton(src, duration) {
  const b = el("button", { class: "show", title: "Listen to 30 seconds" }, "▶");
  b.addEventListener("click", () => {
    if (previewBtn === b) return stopPreview();
    stopPreview();
    if (!audio.paused) audio.pause();
    previewBtn = b; b.textContent = "…";
    const start = Math.min(Math.max((duration || 0) * 0.3, 0), 90);
    previewEnd = start + 30;
    previewAudio.src = src;
    if (start) previewAudio.addEventListener("loadedmetadata", () => { previewAudio.currentTime = start; }, { once: true });
    previewAudio.play().then(() => { if (previewBtn === b) b.textContent = "⏸"; })
      .catch(() => { if (previewBtn === b) { b.textContent = "⚠"; b.title = T("No preview for this one"); previewBtn = null; } });
  });
  return b;
}

const DL_FORMATS = {
  original: "Original (best quality, not converted)",
  apple: "For Apple Music / iTunes (M4A or MP3, converted only if needed)",
  m4a: "M4A (AAC)",
  mp3: "MP3",
};
const formatSelect = (formats, cur) => el("select", { title: "File format" },
  ...formats.map((f) => el("option", { value: f, ...(f === cur ? { selected: "" } : {}) }, DL_FORMATS[f] ?? f)));

async function showDownloads(arg) {
  $("#view-title").textContent = T("Downloads");
  const [providers, fmts] = await Promise.all([api("/downloads/providers"), api("/downloads/formats")]);
  const format = formatSelect(fmts.formats, fmts.default);
  const select = el("select", {}, ...providers.map((p) =>
    el("option", { value: p.name, ...(p.available ? {} : { disabled: "" }) }, p.label + (p.available ? "" : " (not installed)"))));
  const input = el("input", { type: "search", placeholder: "Search for a song to download…", autocomplete: "off" });
  const results = el("div"), jobs = el("div");
  const form = el("form", { class: "dl-form", onsubmit: async (e) => {
    e.preventDefault();
    if (!input.value.trim()) return;
    results.replaceChildren(el("p", { class: "empty" }, "Searching…"));
    try {
      const rs = await api(`/downloads/search?${new URLSearchParams({ provider: select.value, q: input.value })}`);
      if (!rs.length) return results.replaceChildren(el("p", { class: "empty" }, "No results."));
      const canPreview = providers.find((p) => p.name === select.value)?.preview;
      results.replaceChildren(el("table", {}, el("tbody", {}, ...rs.map((r) => el("tr", { class: "track" },
        el("td", { class: "act" }, canPreview ? previewButton(`/api/downloads/preview?${new URLSearchParams({ provider: r.provider, ref: r.ref })}`, r.duration) : ""),
        el("td", {}, r.title), el("td", {}, r.artist ?? ""), el("td", { class: "num" }, fmtTime(r.duration)),
        el("td", { class: "act" }, el("button", { class: "show", onclick: async (ev) => {
          ev.target.disabled = true;
          const body = { ...r, format: format.value };
          try {
            await api("/downloads", { method: "POST", body });
          } catch (err) {
            if (err.status !== 409 || !confirm(err.message + "\n\nDownload anyway?")) {
              ev.target.disabled = false; ev.target.textContent = err.status === 409 ? "Skipped" : "Failed"; return;
            }
            await api("/downloads", { method: "POST", body: { ...body, force: true } });
          }
          ev.target.textContent = T("Queued"); loadJobs();
        } }, "⬇ Download")))))));
    } catch (err) { results.replaceChildren(el("p", { class: "error" }, "Search failed: " + err.message)); }
  } }, select, input, format, el("button", { type: "submit" }, "Search"));

  async function loadJobs() {
    const list = await api("/downloads");
    if (!list.length) return jobs.replaceChildren();
    const anyNew = list.some((j) => j.status === "done" && !state.seenJobs?.has(j.id));
    state.seenJobs = new Set(list.filter((j) => j.status === "done").map((j) => j.id));
    if (anyNew) loadStats();
    jobs.replaceChildren(
      el("h4", {}, "Jobs ", el("button", { class: "small", onclick: async () => { await api("/downloads/clear", { method: "POST" }); loadJobs(); } }, "Clear finished")),
      el("table", {}, el("tbody", {}, ...list.map((j) => el("tr", {},
        el("td", {}, j.result.title), el("td", {}, j.result.artist ?? ""),
        el("td", { class: "status-" + j.status }, j.status),
        el("td", { class: "wrap" }, j.error ?? T(j.note ?? "")),
        el("td", { class: "act" },
          j.status === "queued" ? el("button", { class: "show", onclick: async () => { await api(`/downloads/${j.id}`, { method: "DELETE" }); loadJobs(); } }, "Cancel")
          : j.status === "done" && j.track_ids.length ? el("button", { class: "show", onclick: async () => {
              const ids = state.queue.map((t) => t.id); setQueue([...ids, ...j.track_ids], state.current); } }, "+ Queue")
          : ""))))));
  }
  $("#content").replaceChildren(form, results, jobs);
  input.focus();
  if (arg?.q) { input.value = arg.q; form.requestSubmit(); }
  await loadJobs();
  dlPoll = setInterval(() => loadJobs().catch(() => {}), 2000);
}

// ---------- tagging (only shown when the feature is enabled) ----------
const FIELD_LABELS = {
  title: "Title", artist: "Artist", album: "Album", albumartist: "Album artist", date: "Date",
  tracknumber: "Track #", discnumber: "Disc #", genre: "Genre", musicbrainz_trackid: "MB recording ID",
  musicbrainz_albumid: "MB release ID", musicbrainz_artistid: "MB artist ID",
};

// Tag editing is a feature switch (it writes to your files; searching asks musicbrainz.org). The menu
// items are always there; without the feature they explain where to turn it on.
function needTagging() {
  if (state.features.tagging) return true;
  if (confirm(T("Editing tags needs the feature “Tagging” (it writes to your music files; searching sends title, artist and album to musicbrainz.org, only when you click Search). Open Settings → Features to turn it on?")))
    { localStorage.setItem("settings-tab", "features"); show("settings"); }
  return false;
}

/** m:ss / h:mm:ss / seconds → seconds (null = empty). */
function parseTime(v) {
  v = String(v ?? "").trim();
  if (!v) return null;
  const parts = v.split(":").map(Number);
  if (parts.some((x) => !Number.isFinite(x) || x < 0)) return NaN;
  return parts.reduce((a, x) => a * 60 + x, 0);
}

async function openTagger(track) {
  const card = $("#tagger-card");
  const close = () => { card.querySelectorAll("audio").forEach((a) => a.pause()); $("#tagger").hidden = true; card.replaceChildren(); };
  const tagging = !!state.features.tagging;
  // A file that can't be read (moved, unsupported format…) still opens the dialog, with the reason.
  const cur = tagging ? await api(`/tagging/tracks/${track.id}`).catch((e) => ({ error: e.message })) : null;
  const tags = cur?.tags ?? {};
  const msg = el("p", { class: "hint" });

  // A table of fields: current value → new value, only ticked ones are written.
  function fieldTable(proposed, source, onDone) {
    const rows = cur.writable.map((f) => {
      const old = tags[f] ?? null, val = proposed[f] ?? old ?? "";
      const input = el("input", { type: "text", value: val });
      // Safe default: only pre-select fields that are empty now and would get a value.
      const box = el("input", { type: "checkbox", ...((old === null && proposed[f]) ? { checked: "" } : {}) });
      const tr = el("tr", { class: old !== null && proposed[f] != null && proposed[f] !== old ? "changed" : "" },
        el("td", {}, FIELD_LABELS[f] ?? f), ...(source === "manual" ? [] : [el("td", {}, old ?? "—")]), el("td", {}, input), el("td", {}, box));
      input.addEventListener("input", () => { box.checked = input.value !== (old ?? ""); });
      return { f, input, box, tr };
    });
    const apply = el("button", { class: "primary", onclick: async () => {
      const values = {};
      for (const r of rows) if (r.box.checked) values[r.f] = r.input.value.trim() === "" ? null : r.input.value.trim();
      if (!Object.keys(values).length) { msg.textContent = T(source === "manual" ? "Change a field first." : "Tick at least one field to write."); return; }
      const overwrites = Object.keys(values).filter((f) => tags[f] != null);
      if (source !== "manual" && overwrites.length && !confirm(`This replaces existing values for: ${overwrites.map((f) => FIELD_LABELS[f] ?? f).join(", ")}.\nYou can revert it from Tag history. Continue?`)) return;
      try {
        await api(`/tagging/tracks/${track.id}/apply`, { method: "POST", body: { values, source } });
        close(); onDone?.();
        show(state.view, state.viewArg);
      } catch (err) { msg.textContent = T("Could not write tags: ") + err.message; }
    } }, source === "manual" ? "Save changes" : "Write ticked MusicBrainz values");
    return el("div", {},
      el("table", { class: "diff" }, el("thead", {}, el("tr", {}, el("th", {}, "Field"),
        ...(source === "manual" ? [] : [el("th", {}, "Now")]), el("th", {}, source === "manual" ? "Value" : "MusicBrainz"), el("th", {}, "Write"))),
        el("tbody", {}, ...rows.map((r) => r.tr))),
      el("div", { class: "row" }, apply));
  }

  // --- 1. your own edits (written to the file)
  const edit = cur?.error
    ? el("section", { class: "meta-sec" }, el("h3", {}, "✎ Edit"), el("p", { class: "error" }, T("Can't read this file's tags: ") + cur.error))
    : tagging
    ? el("section", { class: "meta-sec" }, el("h3", {}, "✎ Edit"),
        el("p", { class: "hint" }, "Change any field; changed fields are ticked and written to the file. Every change can be reverted."),
        fieldTable({}, "manual"))
    : el("section", { class: "meta-sec" }, el("h3", {}, "✎ Edit"),
        el("p", { class: "hint" }, "Editing writes to your music files and needs the feature “Tagging”."),
        el("button", { onclick: () => { close(); needTagging(); } }, "Turn on Tagging…"));

  // --- 2. playback start/stop (library only, the file stays as it is)
  const fmtIn = (v) => { if (v == null) return ""; const m = Math.floor(v / 60), sec = v - m * 60; return `${m}:${sec < 10 ? "0" : ""}${Number.isInteger(sec) ? sec : sec.toFixed(1)}`; };
  const startIn = el("input", { type: "text", value: fmtIn(track.start_time), placeholder: "0:00", size: "7" });
  const stopIn = el("input", { type: "text", value: fmtIn(track.stop_time), placeholder: fmtTime(track.duration) || "end", size: "7" });
  const trimMsg = el("span", { class: "hint" });
  const saveTrim = el("button", { onclick: async () => {
    const start = parseTime(startIn.value), stop = parseTime(stopIn.value);
    if (Number.isNaN(start) || Number.isNaN(stop)) { trimMsg.textContent = T("Use m:ss, e.g. 1:05"); return; }
    try {
      const r = await api(`/tracks/${track.id}/trim`, { method: "PUT", body: { start_time: start, stop_time: stop } });
      for (const x of [track, ...state.queue, ...(state.list ?? [])]) if (x?.id === track.id) { x.start_time = r.start_time; x.stop_time = r.stop_time; }
      trimMsg.textContent = T("Saved");
    } catch (err) { trimMsg.textContent = err.message; }
  } }, "Save");
  // Listen and place start/stop exactly: its own little player (the main player pauses).
  const ear = el("audio", { controls: "", preload: "none", class: "trim-audio" });
  ear.src = `/api/tracks/${track.id}/stream`;
  ear.addEventListener("play", () => { if (!audio.paused) audio.pause(); });
  const precise = (v) => { const m = Math.floor(v / 60), sec = v - m * 60; return `${m}:${sec < 10 ? "0" : ""}${sec.toFixed(1)}`; };
  const valOf = (input, dflt) => { const v = parseTime(input.value); return v == null || Number.isNaN(v) ? dflt : v; };
  let stopAt = null;
  ear.addEventListener("timeupdate", () => { if (stopAt != null && ear.currentTime >= stopAt) { ear.pause(); stopAt = null; } });
  const hear = (from, until) => { stopAt = until; ear.currentTime = Math.max(0, from); ear.play().catch(() => {}); };
  const nudge = (input, d, dflt) => { input.value = precise(Math.max(0, valOf(input, dflt) + d)); };
  const end = track.duration || 0;
  const playback = el("section", { class: "meta-sec" }, el("h3", {}, "▶ Length"),
    el("p", { class: "hint" }, "Play only part of the song, e.g. skip a long intro or the silence at the end. Your file is not changed. Listen below and set the start and stop where you hear them."),
    ear,
    el("div", { class: "row" },
      el("button", { onclick: () => { startIn.value = precise(ear.currentTime); } }, "⇤ Start here"),
      el("button", { onclick: () => { stopIn.value = precise(ear.currentTime); } }, "Stop here ⇥"),
      el("button", { onclick: () => { const st = valOf(startIn, 0); hear(st, st + 8); } }, "▶ Hear the start"),
      el("button", { onclick: () => { const sp = valOf(stopIn, end); hear(sp - 8, sp); } }, "▶ Hear the end")),
    el("div", { class: "row" },
      el("label", {}, "Start ", startIn),
      el("button", { class: "small", onclick: () => nudge(startIn, -0.5, 0) }, "−0.5 s"),
      el("button", { class: "small", onclick: () => nudge(startIn, 0.5, 0) }, "+0.5 s"),
      el("label", {}, "Stop ", stopIn),
      el("button", { class: "small", onclick: () => nudge(stopIn, -0.5, end) }, "−0.5 s"),
      el("button", { class: "small", onclick: () => nudge(stopIn, 0.5, end) }, "+0.5 s")),
    el("div", { class: "row" }, saveTrim,
      el("button", { onclick: () => { startIn.value = ""; stopIn.value = ""; saveTrim.click(); } }, "Whole song"), trimMsg));

  // --- 3. MusicBrainz lookup (online, only on click)
  let lookup;
  if (tagging && !cur?.error) {
    const qTitle = el("input", { type: "text", value: tags.title ?? track.title ?? "", placeholder: "Title" });
    const qArtist = el("input", { type: "text", value: tags.artist ?? "", placeholder: "Artist" });
    const qAlbum = el("input", { type: "text", value: tags.album ?? "", placeholder: "Album (optional)" });
    const candBox = el("div"), diffBox = el("div");
    const search = async () => {
      candBox.replaceChildren(el("p", { class: "hint" }, "Searching MusicBrainz…"));
      diffBox.replaceChildren();
      try {
        const r = await api(`/tagging/tracks/${track.id}/lookup`, { method: "POST",
          body: { title: qTitle.value, artist: qArtist.value, album: qAlbum.value } });
        if (!r.candidates.length) return candBox.replaceChildren(el("p", { class: "hint" }, "No matches. Try editing the search fields."));
        const buttons = r.candidates.map((c) => {
          const b = el("button", { class: "cand", onclick: () => {
            buttons.forEach((x) => x.classList.remove("selected")); b.classList.add("selected");
            diffBox.replaceChildren(fieldTable(c.tags, "musicbrainz"));
          } }, `${c.tags.title ?? "?"} — ${c.tags.artist ?? "?"} `,
            el("small", {}, `${c.label ?? "no release"} · match ${c.score ?? "?"}% · ${Object.keys(c.changes).length} change(s)`));
          return b;
        });
        candBox.replaceChildren(...buttons);
      } catch (err) { candBox.replaceChildren(el("p", { class: "error" }, err.message)); }
    };
    lookup = el("section", { class: "meta-sec online" }, el("h3", {}, "🌐 Look up on MusicBrainz"),
      el("p", { class: "hint" }, "Online: sends only the title, artist and album below to musicbrainz.org, and only when you click Search. Pick a match to see its values next to yours."),
      el("div", { class: "row" }, qTitle, qArtist, qAlbum, el("button", { onclick: search }, "Search")),
      candBox, diffBox);
  }

  const history = tagging ? await api(`/tagging/history?track_id=${track.id}`).catch(() => []) : [];
  card.replaceChildren(
    el("div", { class: "row" }, el("h2", {}, "Metadata"), el("span", { class: "hint" }, track.title ?? ""),
      ...(ON_THIS_COMPUTER ? [el("button", { onclick: () => api(`/tracks/${track.id}/reveal`, { method: "POST" }).catch((e) => alert(e.message)) }, REVEAL_LABEL)] : []),
      el("button", { onclick: close }, "Close")),
    edit, playback, ...(lookup ? [lookup] : []), msg,
    ...(history.length ? [el("h4", {}, "History for this track"), historyTable(history, () => { close(); openTagger(track); })] : []));
  $("#tagger").hidden = false;
}

function historyTable(list, onChange) {
  return el("table", {}, el("tbody", {}, ...list.map((h) => el("tr", {},
    el("td", {}, new Date(h.applied_at * 1000).toLocaleString()),
    el("td", {}, `${h.track_title ?? ""}${h.track_artist ? " — " + h.track_artist : ""}`),
    el("td", { class: "wrap" }, Object.entries(h.new_values).map(([f, v]) => `${FIELD_LABELS[f] ?? f}: ${h.old_values[f] ?? "—"} → ${v ?? "—"}`).join("; ")),
    el("td", {}, h.source),
    el("td", { class: "act" }, h.reverted_at ? "reverted" : el("button", { class: "show", onclick: async () => {
      try { await api(`/tagging/history/${h.id}/revert`, { method: "POST", body: {} }); }
      catch (err) {
        if (!confirm(err.message + "\n\nRevert anyway?")) return;
        await api(`/tagging/history/${h.id}/revert`, { method: "POST", body: { force: true } });
      }
      onChange();
    } }, "Revert"))))));
}

async function showTagHistory() {
  $("#view-title").textContent = T("Tag history");
  const list = await api("/tagging/history");
  if (list.length) $("#actions").append(el("button", { onclick: async () => {
    if (!confirm(T("Clear the tag history? The tags in your files stay as they are, but these changes can no longer be undone."))) return;
    await api("/tagging/history/clear", { method: "POST" }); showTagHistory();
  } }, "Clear history"));
  $("#content").replaceChildren(list.length ? historyTable(list, () => showTagHistory())
    : el("p", { class: "empty" }, "No tag changes yet. Use “Metadata…” from a song’s ⋯ menu."));
}
const hideTagger = () => { $("#tagger-card").querySelectorAll("audio").forEach((a) => a.pause()); $("#tagger").hidden = true; };
$("#tagger").addEventListener("click", (e) => { if (e.target.id === "tagger") hideTagger(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") hideTagger(); });

// ---------- scrobbling (only active when the feature is enabled) ----------
// Counts real listening time (seeking doesn't count) and reports once the
// ListenBrainz threshold is reached: half the track or 4 minutes.
const listen = { track: null, played: 0, last: null, startedAt: 0, sent: false };
function startListen(t) {
  Object.assign(listen, { track: t, played: 0, last: null, startedAt: Date.now() / 1000, sent: false });
  if (state.features.scrobbling) api("/listens/now-playing", { method: "POST", body: { track_id: t.id } }).catch(() => {});
}
audio.addEventListener("timeupdate", () => {
  if (!listen.track || audio.paused) { listen.last = null; return; }
  const now = audio.currentTime;
  if (listen.last !== null) {
    const delta = now - listen.last;
    if (delta > 0 && delta < 2) listen.played += delta;  // ignore seeks
  }
  listen.last = now;
  const dur = listen.track.duration || audio.duration;
  const threshold = dur ? Math.min(240, dur / 2) : 240;
  if (!listen.sent && listen.played >= threshold) {
    listen.sent = true;
    const t = listen.track;
    t.plays = (t.plays ?? 0) + 1;  // local play count (stays on this device unless sync is on)
    api("/plays", { method: "POST", body: { track_id: t.id } }).catch(() => {});
    if (state.features.scrobbling) {
      api("/listens", { method: "POST", body: { track_id: t.id, played_seconds: listen.played, started_at: listen.startedAt } })
        .then(() => setTimeout(loadScrobbleStatus, 3000)).catch(() => {});
    }
  }
});
audio.addEventListener("seeking", () => { listen.last = null; });
async function loadScrobbleStatus() {
  try {
    const s = await api("/listens/status");
    const box = $("#lb-status");
    if (s.auth_failed || (s.last_error && s.pending)) {
      box.textContent = `⚠ ListenBrainz: ${s.last_error ?? "problem"}${s.pending ? ` (${s.pending} listens waiting)` : ""}`;
    } else {
      box.textContent = `🎧 Scrobbling${s.user ? " as " + s.user : ""}${s.pending ? ` · ${s.pending} waiting` : ""}`;
    }
  } catch {}
}

// ---------- recommendations (only shown when the feature is enabled) ----------
async function showRecs(arg) {
  const content = $("#content");
  content.replaceChildren(el("p", { class: "empty" }, "Loading from ListenBrainz…"));
  try {
    if (!arg) {
      const r = await api("/recommendations/playlists");
      $("#view-title").textContent = T(`Created for ${r.user}`);
      if (!r.playlists.length) return content.replaceChildren(el("p", { class: "empty" },
        "No playlists yet. ListenBrainz builds them weekly once you have enough listens."));
      return content.replaceChildren(el("div", { class: "grid" }, ...r.playlists.map((p) =>
        el("button", { class: "tile", onclick: () => show("recs", p.id) }, p.title, el("small", {}, p.date ? new Date(p.date).toLocaleDateString() : "")))));
    }
    const p = await api(`/recommendations/playlists/${encodeURIComponent(arg)}`);
    $("#view-title").textContent = p.title;
    const local = p.tracks.filter((t) => t.local).map((t) => t.local);
    $("#actions").replaceChildren(
      el("button", { onclick: () => show("recs") }, "← All playlists"),
      ...(local.length ? [el("button", { onclick: () => setQueue(local.map((t) => t.id), 0, true) }, `▶ Play ${local.length} in your library`)] : []),
      ...(local.length ? [el("button", { onclick: async () => {
        const name = p.title.slice(0, 200);
        const pl = await api("/playlists", { method: "POST", body: { name } });
        await api(`/playlists/${pl.id}/tracks`, { method: "PUT", body: { track_ids: local.map((t) => t.id) } });
        loadPlaylists(); loadStats();
      } }, "Save as playlist")] : []),
    );
    content.replaceChildren(
      el("p", { class: "hint" }, `${local.length} of ${p.tracks.length} tracks are in your library.`),
      el("table", {}, el("tbody", {}, ...p.tracks.map((t) => el("tr", { class: "track" },
        el("td", {}, t.title ?? ""), el("td", {}, t.artist ?? ""), el("td", {}, t.album ?? ""),
        el("td", { class: "act" }, t.local
          ? el("button", { class: "show", onclick: () => setQueue([t.local.id], 0, true) }, "▶ Play")
          : state.features.downloads
            ? el("button", { class: "show", onclick: () => show("downloads", { q: `${t.artist ?? ""} ${t.title ?? ""}`.trim() }) }, "⬇ Find")
            : el("span", { class: "hint" }, "not in library")))))));
  } catch (err) { content.replaceChildren(el("p", { class: "error" }, err.message)); }
}

// ---------- sync (only shown when the feature is enabled) ----------
const ago = (ts) => {
  if (!ts) return "never";
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 90) return "just now";
  if (s < 5400) return `${Math.round(s / 60)} min ago`;
  if (s < 129600) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} days ago`;
};
async function showSync() {
  $("#view-title").textContent = T("Sync");
  const s = await api("/sync/status");
  const st = s.syncthing;
  $("#actions").replaceChildren(el("button", { onclick: async (e) => {
    e.target.disabled = true; e.target.textContent = T("Syncing…");
    try { const r = await api("/sync/now", { method: "POST" }); if (r.merged) { await loadPlaylists(); } }
    finally { showSync(); }
  } }, "⟳ Sync now"));
  const devices = el("table", {}, el("tbody", {}, ...s.devices.map((d) => el("tr", {},
    el("td", {}, (d.this ? "💻 " : "") + (d.name ?? d.id.slice(0, 8)) + (d.this ? " (this device)" : "")),
    el("td", { class: "hint" }, d.this ? "" : "last seen " + ago(d.last_seen))))));
  let stBox;
  if (!st || !st.configured) {
    stBox = el("p", { class: "hint" }, "Syncthing API not configured. Files still sync if Syncthing runs; set NTT_SYNCTHING_API_KEY to see status here and get automatic rescans.");
  } else if (!st.reachable) {
    stBox = el("p", { class: "error" }, "Syncthing: " + (st.error ?? "not reachable"));
  } else {
    stBox = el("div", {},
      el("table", {}, el("tbody", {}, ...st.devices.map((d) => el("tr", {},
        el("td", {}, d.name), el("td", { class: d.connected ? "status-done" : "hint" }, d.connected ? "connected" : "offline"))))),
      el("h4", {}, "Folders"),
      el("table", {}, el("tbody", {}, ...st.folders.map((f) => el("tr", {},
        el("td", {}, f.path),
        f.shared
          ? el("td", { class: f.state === "idle" && !f.need_files ? "status-done" : "status-running" },
              f.state === "idle" && !f.need_files ? "up to date" : `${f.state}${f.need_files ? `, ${f.need_files} files to go` : ""}`)
          : el("td", { class: "error" }, "not shared in Syncthing"),
        el("td", { class: "hint" }, f.shared ? (f.devices.length ? "with " + f.devices.join(", ") : "not shared with any device") : ""))))));
  }
  $("#content").replaceChildren(
    el("p", { class: "hint" }, "Playlists, the play queue and play counts sync through a hidden folder in your library, carried by Syncthing over its encrypted connections. No NoTrackTunes server or account is involved."),
    el("h4", {}, "Devices sharing this library"), devices,
    el("p", { class: "hint" }, `State folder: ${s.sync_dir}${s.sync_dir_exists ? "" : " (not created yet)"} · last merge ${ago(s.last_merge)}`),
    ...(s.last_error ? [el("p", { class: "error" }, s.last_error)] : []),
    el("h4", {}, "Syncthing (file sync)"), stBox);
}

// ---------- duplicates & trash ----------
const fmtSize = (b) => b > 1e9 ? (b / 1e9).toFixed(1) + " GB" : (b / 1e6).toFixed(1) + " MB";
// ---------- library cleanup: scan → preview (everything can be unticked) → apply in the background ----------
const CLEAN_STEPS = [
  ["junk", "Junk files", "System and temp files (.DS_Store, Thumbs.db, desktop.ini, “._” copies, unfinished downloads)."],
  ["broken", "Unreadable files", "Files that aren't readable audio."],
  ["duplicates", "Duplicates", "The best copy stays (lossless, then bitrate, then tags). Playlists, queue, play counts and ratings move over to it."],
  ["playlists", "Playlists", "All playlist files (M3U, M3U8, PLS, WPL, ZPL, ASX, XSPF, iTunes Library.xml) become NoTrackTunes playlists. The same playlist in several files is merged into one, without repeats."],
  ["tags", "Tags", "Album artist where it's missing, track number / artist / title from the file name of untagged files, stray spaces. Local only."],
  ["itunes_covers", "Covers from Music.app", "Album covers that Music.app/iTunes kept in its own artwork cache (.itc files) are saved as cover.jpg next to the songs."],
  ["kinds", "Non-music to its own folders", "Videos, comics and books, iPhone apps (.ipa), ringtones and DRM-protected songs (.m4p, only Apple can play them) each go to their own top folder: Videos, Books & comics, Apps, Ringtones, Protected (DRM)."],
  ["organize", "Organize folders", "Moves songs into one folder per album (Album artist/Album). Compilations go to Compilations/Album, audiobooks to Audiobooks/Author/Book, songs without an album to Artist/Unknown album. Lyrics and folder covers move along."],
  ["empty", "Empty folders", "Folders with nothing in them (or only junk files) are removed."],
  ["covers", "Missing covers", "Afterwards, look up missing album covers online."],
];
// What the leftover file types are, so "left alone" doesn't look like something was missed.
const OTHER_INFO = {
  ".lrc": "lyrics; they move along with their songs",
  ".lrc (no song next to it)": "lyrics whose song isn't in the same folder (moved or deleted); harmless",
  ".strings": "text resources of an app or iTunes extra; harmless",
  ".plist": "settings files (macOS, iTunes extras); harmless",
  ".db": "a database (another app's; NoTrackTunes doesn't touch it)",
  ".db-wal": "part of a database (another app's)", ".db-shm": "part of a database (another app's)",
  ".dat": "data file of another app",
  ".nfo": "release notes", ".sfv": "checksums", ".cue": "CD track list (cue sheet)", ".txt": "text", ".log": "rip log",
  ".jpg": "image (other than cover.jpg)", ".jpeg": "image", ".png": "image", ".gif": "image",
  "(none)": "files without an extension",
};
let cleanPoll = null;
async function showCleanup() {
  $("#view-title").textContent = T("Library cleanup");
  clearInterval(cleanPoll);
  const st = await api("/library/cleanup");
  const box = el("div", { class: "insights" });
  $("#content").replaceChildren(box);
  const poll = () => { cleanPoll = setInterval(async () => {
    if (state.view !== "cleanup") return clearInterval(cleanPoll);
    const s = await api("/library/cleanup").catch(() => null);
    if (s && !["scanning", "applying"].includes(s.state)) { clearInterval(cleanPoll); showCleanup(); }
    else if (s) $("#clean-progress").textContent = T(s.progress || "");
  }, 1000); };
  const intro = el("p", { class: "hint" }, "Goes through the whole library and shows everything it would change. Nothing happens until you click Apply, and nothing is deleted: removed files go to the trash (Duplicates page), renames and tag changes can be undone (Bulk changes & undo).");
  const pattern = el("input", { type: "text", class: "wide-input", value: localStorage.getItem("cleanPattern") || "{albumartist}/{album}/{track:02} {title}" });
  const scanBtn = el("button", { class: "primary", onclick: async () => {
    localStorage.setItem("cleanPattern", pattern.value);
    try { await api("/library/cleanup/scan", { method: "POST", body: { pattern: pattern.value } }); showCleanup(); }
    catch (err) { alert(err.message); }
  } }, st.state === "ready" ? "Scan again" : "Scan library");
  const scanSec = el("section", { class: "card-sec" }, intro, el("label", {}, "Folder pattern"), pattern,
    el("p", { class: "hint" }, "Fields: {albumartist} {artist} {album} {title} {track:02} {disc} {year} {genre}. Albums with several discs get the disc number in front automatically."),
    el("div", { class: "row" }, scanBtn));
  if (st.state === "scanning" || st.state === "applying") {
    box.append(el("section", { class: "card-sec" }, el("h4", {}, st.state === "scanning" ? "Scanning…" : "Cleaning up…"),
      el("p", { id: "clean-progress" }, T(st.progress || "")), el("p", { class: "hint" }, "You can keep listening meanwhile.")));
    return poll();
  }
  if (st.state === "error") box.append(el("p", { class: "error" }, st.error));
  if (st.state === "done") {
    const r = st.result;
    box.append(el("section", { class: "card-sec" }, el("h4", {}, "Done"),
      el("ul", { class: "health" },
        el("li", {}, T(`${r.trashed} files moved to the trash`)), el("li", {}, T(`${r.duplicates} duplicates removed`)),
        el("li", {}, T(`${r.playlists} playlists imported or merged`)), el("li", {}, T(`${r.tags} songs with fixed tags`)),
        el("li", {}, T(`${r.moved} files moved into album folders`)), el("li", {}, T(`${r.empty_dirs} empty folders removed`)),
        el("li", {}, T(`${r.kinds ?? 0} videos, books, apps and ringtones moved to their own folders`)),
        el("li", {}, T(`${r.itunes_covers ?? 0} covers saved from Music.app's artwork cache`)),
        ...(r.covers_started ? [el("li", {}, "Cover search started in the background.")] : [])),
      ...(r.errors.length ? [el("details", {}, el("summary", {}, T(`${r.errors.length} problems`)), el("ul", { class: "health" }, ...r.errors.map((e) => el("li", {}, e))))] : []),
      el("div", { class: "row" }, el("button", { onclick: () => show("duplicates") }, "Open trash"),
        el("button", { onclick: () => show("changes") }, "Undo renames / tags"))));
    loadPlaylists(); loadStats();
  }
  box.append(scanSec);
  if (st.state !== "ready") return;
  const plan = st.plan, skip = new Set(), steps = {};
  const opts = { write_playlists: false, trash_playlist_files: false, keep_music_app: !!plan.music_app?.found };
  const unsafe = new Set(plan.unsafe_with_music_app || []), stepBoxes = {};
  const syncMusicApp = () => {
    for (const k of unsafe) {
      const b = stepBoxes[k]; if (!b) continue;
      b.box.disabled = opts.keep_music_app || !b.count;
      if (opts.keep_music_app) { b.box.checked = false; steps[k] = false; } else if (b.count) { b.box.checked = true; steps[k] = true; }
      b.sec.classList.toggle("greyed", opts.keep_music_app);
    }
  };
  if (plan.music_app?.found) {
    const keep = el("input", { type: "checkbox", checked: "" });
    keep.addEventListener("change", () => { opts.keep_music_app = keep.checked; syncMusicApp(); });
    box.append(el("section", { class: "card-sec warn-box" },
      el("h4", {}, "⚠️ This is (or was) an iTunes / Music.app library"),
      el("p", {}, "Music.app keeps its own list of where every song is. If songs are moved, renamed or put in the trash, Music.app shows them as missing (“!”) and loses their play counts and playlists there."),
      el("label", { class: "toggle-line big" }, keep, " ", "I still use Music.app / iTunes with this folder"),
      el("p", { class: "hint" }, "While this is ticked, everything that moves or trashes songs is greyed out. Music.app's own files (its library database, the artwork cache) are never touched either way."),
      el("p", { class: "hint" }, "Moving away from Music.app? First, in Music.app: File → Library → Export Library… and save the file into this folder, then scan again. That brings over all its playlists and lets the cleanup use its covers.")));
  }
  const itemList = (key, items, label) => {
    const LIMIT = 300;
    const rows = items.slice(0, LIMIT).map((it) => {
      const off = it.whole_library;   // a "playlist" with most of the library is usually an export, not a playlist
      if (off) skip.add(it.id);
      const c = el("input", { type: "checkbox", ...(off ? {} : { checked: "" }) });
      c.addEventListener("change", () => c.checked ? skip.delete(it.id) : skip.add(it.id));
      return el("li", {}, el("label", { class: "toggle-line" }, c, " ", label(it)));
    });
    return el("details", key === "playlists" ? { open: "" } : {}, el("summary", {}, T(`Show ${items.length}`)), el("ul", { class: "health clean-list" }, ...rows,
      ...(items.length > LIMIT ? [el("li", { class: "hint" }, T(`…and ${items.length - LIMIT} more (all included)`))] : [])));
  };
  const labels = {
    junk: (i) => `${i.rel} — ${i.reason}`,
    broken: (i) => `${i.rel} — ${i.error}`,
    duplicates: (g) => `${g.keep.rel} (${g.keep.format}${g.keep.kbps ? ", " + g.keep.kbps + " kbps" : ""}) stays · ` + g.remove.map((t) => `${t.rel} (${t.format}${t.kbps ? ", " + t.kbps + " kbps" : ""})`).join(", ") + " → trash",
    playlists: (p) => `${p.name}: ${p.songs} songs${p.missing ? `, ${p.missing} not in the library` : ""}${p.merged > 1 ? ` · merged from ${p.merged} files` : ""}${p.into_existing ? " · added to your playlist of that name" : ""}${p.whole_library ? " · contains most of your library (probably an export) — not ticked" : ""} (${p.sources.join(", ")})`,
    tags: (f) => `${f.rel}: ` + Object.entries(f.changes).map(([k, [a, b]]) => `${FIELD_LABELS[k] ?? k} ${a ?? "—"} → ${b}`).join("; "),
    organize: (o) => `${o.old_rel} → ${o.new_rel}`,
    kinds: (k) => `${k.rel} → ${k.new_rel}`,
    empty: (e) => e.rel,
    itunes_covers: (c) => c.rel,
  };
  for (const [key, name, desc] of CLEAN_STEPS) {
    const items = key === "covers" ? null : plan[key];
    if (key === "tags" && !plan.tags_available) continue;
    if (key === "covers" && !plan.covers.available) {
      box.append(el("section", { class: "card-sec" }, el("h4", {}, name), el("p", { class: "hint" }, "Turn on “Find missing covers online” in Settings → Features to look up covers too.")));
      continue;
    }
    if (key === "itunes_covers" && !items.length) {
      const inf = plan.itunes_covers_info || {};
      if (inf.itc_files && !inf.library_xml) box.append(el("section", { class: "card-sec" }, el("h4", {}, name),
        el("p", { class: "hint" }, T(`Music.app's artwork cache has ${inf.itc_files} covers, but they can only be matched to songs with a library export: in Music.app, File → Library → Export Library…, save it into this folder, then scan again.`))));
      continue;
    }
    const count = key === "covers" ? plan.covers.missing : items.length;
    steps[key] = key === "covers" ? false : count > 0;
    const on = el("input", { type: "checkbox", ...(steps[key] ? { checked: "" } : {}), ...(count ? {} : { disabled: "" }) });
    on.addEventListener("change", () => { steps[key] = on.checked; });
    const sec = el("section", { class: "card-sec" },
      el("h4", {}, el("label", { class: "toggle-line" }, on, " ", T(name), " ", el("span", { class: "hint" }, key === "covers" ? T(`${count} albums without a cover`) : String(count)))),
      el("p", { class: "hint" }, desc));
    if (unsafe.has(key)) stepBoxes[key] = { box: on, sec, count };
    if (key === "organize" && plan.organize_skipped) sec.append(el("p", { class: "hint" }, T(`${plan.organize_skipped} songs stay where they are (not enough tags, or the name is taken).`)));
    if (key === "playlists" && count) {
      for (const [k, txt] of [["write_playlists", "Also save them as clean .m3u8 files in a “Playlists” folder"], ["trash_playlist_files", "Move the old playlist files to the trash"]]) {
        const c = el("input", { type: "checkbox" }); c.addEventListener("change", () => { opts[k] = c.checked; });
        sec.append(el("label", { class: "toggle-line" }, c, " ", txt));
      }
    }
    if (items?.length) sec.append(itemList(key, items, labels[key]));
    box.append(sec);
  }
  syncMusicApp();
  const others = Object.entries(plan.other_files || {});
  if (others.length) box.append(el("section", { class: "card-sec" }, el("h4", {}, "Other files (left alone)"),
    el("ul", { class: "health" }, ...others.map(([e, n]) => el("li", {}, `${e} ×${n}`,
      ...(OTHER_INFO[e] ? [el("span", { class: "hint" }, " — " + T(OTHER_INFO[e]))] : []))))));
  box.append(el("div", { class: "row" }, el("button", { class: "primary", onclick: async () => {
    const chosen = CLEAN_STEPS.filter(([k]) => steps[k]).map(([, n]) => T(n));
    if (!chosen.length) return alert(T("Nothing selected."));
    if (!confirm(T("Apply these steps to your files?") + "\n\n" + chosen.join(", ") + "\n\n" + T("Removed files go to the trash; renames and tag changes can be undone."))) return;
    try { await api("/library/cleanup/apply", { method: "POST", body: { steps, skip: [...skip], ...opts } }); showCleanup(); }
    catch (err) { alert(err.message); }
  } }, "Apply")));
}

async function showDuplicates() {
  $("#view-title").textContent = T("Duplicates");
  $("#actions").replaceChildren(el("button", { onclick: () => show("trash") }, "🗑 Trash"));
  const groups = await api("/duplicates");
  if (!groups.length) return $("#content").replaceChildren(el("p", { class: "empty" }, "No duplicates found. 🎉"));
  const boxes = groups.map((g) => {
    const name = "keep-" + g.sig.slice(0, 12);
    const rows = g.tracks.map((t) => {
      const kbps = t.duration ? Math.round((t.size * 8) / t.duration / 1000) : null;
      return el("tr", {},
        el("td", {}, el("input", { type: "radio", name, value: String(t.id), ...(t.id === g.keep ? { checked: "" } : {}) })),
        el("td", { class: "wrap" }, t.relpath),
        el("td", {}, (t.format ?? "").toUpperCase() + (t.lossless ? " · lossless" : "")),
        el("td", { class: "num" }, kbps ? `${kbps} kbps` : ""),
        el("td", { class: "num" }, fmtTime(t.duration)),
        el("td", { class: "num" }, fmtSize(t.size ?? 0)),
        el("td", { class: "num", title: "Plays" }, t.plays ? `▶ ${t.plays}` : ""));
    });
    const box = el("div", { class: "card dupe" },
      el("strong", {}, `${g.tracks[0].title ?? "?"} — ${g.tracks[0].artist ?? "?"}`),
      el("table", { class: "diff" }, el("tbody", {}, ...rows)),
      el("div", { class: "row" },
        el("button", { class: "primary", onclick: async () => {
          const keep = Number(box.querySelector("input:checked").value);
          const others = g.tracks.filter((t) => t.id !== keep).map((t) => t.id);
          await api("/trash", { method: "POST", body: { ids: others } });
          box.remove(); loadStats();
        } }, "Keep selected, move others to trash"),
        el("button", { onclick: async () => {
          await api("/duplicates/ignore", { method: "POST", body: { ids: g.tracks.map((t) => t.id) } }); box.remove();
        } }, "Not duplicates")));
    return box;
  });
  $("#content").replaceChildren(
    el("p", { class: "hint" }, `${groups.length} possible duplicate groups. The suggested copy to keep is pre-selected (lossless first, then higher bitrate, then better tags). Trashed files can be restored. With Syncthing, they're removed from your other devices too.`),
    ...boxes);
}
async function showTrash() {
  $("#view-title").textContent = T("Trash");
  const items = await api("/trash");
  $("#actions").replaceChildren(
    el("button", { onclick: () => show("duplicates") }, "← Duplicates"),
    ...(items.length ? [el("button", { onclick: async () => {
      if (!confirm(`Permanently delete ${items.length} file(s)? This cannot be undone.`)) return;
      await api("/trash", { method: "DELETE" }); showTrash();
    } }, "Empty trash permanently")] : []));
  if (!items.length) return $("#content").replaceChildren(el("p", { class: "empty" }, "Trash is empty."));
  $("#content").replaceChildren(el("table", {}, el("tbody", {}, ...items.map((t) => el("tr", {},
    el("td", {}, t.title ?? ""), el("td", {}, t.artist ?? ""), el("td", { class: "wrap hint" }, t.relpath),
    el("td", { class: "hint" }, new Date(t.trashed_at * 1000).toLocaleString()),
    el("td", { class: "act" }, t.available ? el("button", { class: "show", onclick: async () => {
      await api(`/trash/${t.id}/restore`, { method: "POST" }); loadStats(); showTrash();
    } }, "Restore") : "missing"))))));
}

// ---------- live: remote control, transfer, handoff ----------
const live = { ws: null, me: null, players: [], target: null, retry: 1000 };
const defaultName = () => {
  const ua = navigator.userAgent;
  if (IN_APP) return `NoTrackTunes on ${/Mac/.test(ua) ? "Mac" : /Windows/.test(ua) ? "Windows" : "Linux"}`;
  const browser = /Firefox/.test(ua) ? "Firefox" : /Edg/.test(ua) ? "Edge" : /Chrome/.test(ua) ? "Chrome" : /Safari/.test(ua) ? "Safari" : "Browser";
  const os = /iPhone|iPad/.test(ua) ? "iOS" : /Android/.test(ua) ? "Android" : /Mac/.test(ua) ? "Mac" : /Windows/.test(ua) ? "Windows" : /Linux/.test(ua) ? "Linux" : "";
  return `${browser}${os ? " on " + os : ""}`;
};
const playerName = () => localStorage.getItem("playerName") || defaultName();

function connectLive() {
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/live?name=${encodeURIComponent(playerName())}`);
  live.ws = ws;
  ws.onopen = () => { live.retry = 1000; reportState(); };
  ws.onmessage = (ev) => {
    let m; try { m = JSON.parse(ev.data); } catch { return; }
    if (m.type === "welcome") live.me = m.player_id;
    else if (m.type === "players") { live.players = m.players; if (live.target && !live.players.some((p) => p.id === live.target)) live.target = null; renderOutput(); }
    else if (m.type === "command") handleCommand(m);
    else if (m.type === "library") { loadStats(); if (["tracks", "artists", "albums", "genres"].includes(state.view) && !state.selected.size) show(state.view, state.viewArg); }
  };
  ws.onclose = () => { live.ws = null; setTimeout(connectLive, live.retry); live.retry = Math.min(live.retry * 2, 30000); };
}
const send = (obj) => { if (live.ws?.readyState === 1) live.ws.send(JSON.stringify(obj)); };
const sendCmd = (action, extra = {}) => send({ type: "command", target: live.target, action, ...extra });
const remoteState = () => live.players.find((p) => p.id === live.target)?.state;

function localState() {
  const t = state.queue[state.current];
  return { track_id: t?.src ? undefined : t?.id, title: t?.title, artist: t?.artist, album: t?.album, position: audio.currentTime || 0,
           duration: audio.duration || t?.duration || 0, paused: audio.paused, volume: userVolume, queue_index: state.current };
}
let lastReport = 0, lastSave = 0;
function reportState(force = true) {
  const now = Date.now();
  if (!force && now - lastReport < 2000) return;
  lastReport = now;
  send({ type: "state", state: localState() });
  const t = state.queue[state.current];
  // Save the position for handoff (every 10 s while playing, and on pause).
  if (t && !t.src && (force || now - lastSave > 10000)) {
    lastSave = now;
    api("/queue/position", { method: "PUT", body: { queue_index: state.current, position: audio.currentTime || 0, track_id: t.id } }).catch(() => {});
  }
}
["play", "pause", "seeked", "volumechange", "loadedmetadata"].forEach((ev) => audio.addEventListener(ev, () => reportState(true)));
audio.addEventListener("timeupdate", () => reportState(false));

async function handleCommand(c) {
  switch (c.action) {
    case "play": audio.src ? audio.play().catch(() => {}) : playIndex(state.current); break;
    case "pause": audio.pause(); break;
    case "toggle": togglePlay(); break;
    case "next": next(); break;
    case "prev": prev(); break;
    case "seek": audio.currentTime = c.position ?? 0; break;
    case "volume": setUserVolume(c.volume ?? 1); $("#volume").value = userVolume; break;
    case "load": {
      const q = await api("/queue");  // the queue is shared on the server
      state.queue = q.tracks;
      // Playback was moved *to* this browser: stop showing/controlling the device it came from.
      if (live.target) { live.target = null; $("#output").classList.remove("remote"); $("#output").textContent = T(`🔊 ${Here}`); }
      playIndex(c.queue_index, c.position ?? 0, c.autoplay !== false);
      $("#volume").value = userVolume;
      break;
    }
  }
}

function renderOutput() {
  const btn = $("#output");
  const target = live.players.find((p) => p.id === live.target);
  btn.classList.toggle("remote", !!target);
  btn.textContent = target ? `📡 ${target.name}` : `🔊 ${Here}`;
  if (target) {
    const st = target.state ?? {};
    const pos = (st.position ?? 0) + (!st.paused && st.updated ? Date.now() / 1000 - st.updated : 0);
    $("#np-title").textContent = st.title ?? (st.error ? "⚠ " + st.error : "Nothing playing");
    if (st.track_id && !npCover.src.endsWith(`/api/tracks/${st.track_id}/cover`)) setCover(`/api/tracks/${st.track_id}/cover`);
    $("#np-artist").textContent = [st.artist, `on ${target.name}`].filter(Boolean).join(" — ");
    $("#play").textContent = st.paused ? "▶" : "⏸";
    $("#time-cur").textContent = fmtTime(pos) || "0:00";
    $("#time-total").textContent = fmtTime(st.duration) || "0:00";
    if (st.duration) $("#progress").value = (pos / st.duration) * 1000;
    if (st.volume != null) $("#volume").value = st.volume;
  }
}
setInterval(() => { if (live.target) renderOutput(); }, 1000);

$("#output").addEventListener("click", (ev) => {
  ev.stopPropagation();
  document.querySelector(".menu")?.remove();
  const close = () => menu.remove();
  const others = live.players.filter((p) => p.id !== live.me);
  const isSpeaker = (p) => p.kind === "multiroom" || p.kind === "sonos";
  const devices = others.filter((p) => !isSpeaker(p)), speakers = others.filter(isSpeaker);
  const describe = (p) => p.state?.error ? "⚠ " + p.state.error : p.state?.title ? `${p.state.paused ? "paused" : "playing"}: ${p.state.title}` : "idle";
  const item = (label, sub, fn, sel = false) => el("button", { class: sel ? "sel" : "", onclick: () => { close(); fn(); } }, label, el("small", {}, sub ?? ""));
  const backToMe = () => {
    live.target = null; renderOutput();
    const t = state.queue[state.current];
    $("#np-title").textContent = t?.title ?? "Nothing playing"; $("#np-artist").textContent = t?.artist ?? "";
    setCover(t ? `/api/tracks/${t.id}/cover` : null);
    $("#play").textContent = audio.paused ? "▶" : "⏸"; $("#volume").value = userVolume;
  };
  // One rule for every device: picking it makes it the place where music plays. Whatever is playing right now moves
  // there (same song, same position); songs you start afterwards play there too.
  const source = live.target ?? live.me;
  const srcPlayer = live.players.find((p) => p.id === source);
  const playing = source === live.me ? !audio.paused : !!(srcPlayer?.state && !srcPlayer.state.paused && srcPlayer.state.title);
  const pick = (id) => {
    if (id === source) return;
    if (playing) send({ type: "transfer", source, target: id });
    if (id === live.me) backToMe(); else { live.target = id; renderOutput(); }
  };
  const row = (id, icon, name, sub) => item(`${id === source ? "✓ " : ""}${icon} ${name}`, sub, () => pick(id), id === source);
  const menu = el("div", { class: "menu" },
    el("small", {}, playing ? "Play on — what's playing moves along" : "Play on — songs you start play there"),
    row(live.me, "🔊", Here, playerName()),
    ...devices.map((p) => row(p.id, p.kind === "phone" ? "📱" : "💻", p.name, describe(p))),
    ...(speakers.length ? [el("small", {}, "Speakers")] : []),
    ...speakers.map((p) => row(p.id, p.kind === "sonos" ? "🔈" : "🏠", p.name, p.kind === "multiroom" ? "all speakers in sync · " + describe(p) : describe(p))),
    ...devices.filter((p) => p.id !== source && p.state && !p.state.paused && p.state.title).map((p) => item(`🎛 Control ${p.name}`, `playing: ${p.state.title} — control it without moving anything`,
      () => { live.target = p.id; renderOutput(); })),
    el("hr"),
    item(`✎ Rename ${HERE}`, playerName(), () => {
      const n = prompt(`Name for ${HERE} (shown on your other devices)`, playerName());
      if (n?.trim()) { localStorage.setItem("playerName", n.trim().slice(0, 60)); send({ type: "rename", name: n.trim() }); }
    }),
  );
  if (!others.length) menu.insertBefore(el("small", {}, "Open NoTrackTunes on another device (browser or the Android app) to play there."), menu.children[2]);
  const r = ev.currentTarget.getBoundingClientRect();
  menu.style.right = Math.max(8, innerWidth - r.right) + "px";
  placeAbovePlayer(menu, r);
  document.body.append(menu);
  setTimeout(() => document.addEventListener("click", close, { once: true }));
});

function offerResume(pos) {
  if (!pos || !state.queue[pos.queue_index] || pos.position < 5) return;
  const t = state.queue[pos.queue_index];
  const b = $("#resume");
  b.textContent = T(`⏯ Resume “${t.title}” at ${fmtTime(pos.position)}`) + (pos.device ? T(` (from ${pos.device})`) : "");
  b.hidden = false;
  b.onclick = () => playIndex(pos.queue_index, pos.position);
}

// ---------- folder suggestions while typing a path (Settings) ----------
/** Tab completes like in a terminal, ↑/↓ + Enter or a click picks, a plain word searches for a folder.
 *  In a textarea it works on the line with the cursor. roots(): only suggest folders inside these.
 *  Returns the element to put in the page. */
function pathField(input, roots = () => []) {
  const box = el("div", { class: "path-list", role: "listbox" }); box.hidden = true;
  const multi = input.tagName === "TEXTAREA";
  let data = null, dataFor = null, active = -1, seq = 0, timer = null;
  input.setAttribute("autocomplete", "off"); input.setAttribute("spellcheck", "false");

  function span() {   // [start, end] of the line with the cursor
    if (!multi) return [0, input.value.length];
    const at = input.selectionStart, end = input.value.indexOf("\n", at);
    return [input.value.lastIndexOf("\n", at - 1) + 1, end < 0 ? input.value.length : end];
  }
  const line = () => input.value.slice(...span());
  function setLine(text) {
    const [a, b] = span();
    input.value = input.value.slice(0, a) + text + input.value.slice(b);
    input.selectionStart = input.selectionEnd = a + text.length;
    input.scrollLeft = input.scrollWidth;
  }
  function close() { clearTimeout(timer); seq++; box.hidden = true; active = -1; }
  function render() {
    active = -1;
    box.replaceChildren(...data.items.map((p) => {
      const b = el("button", { type: "button", role: "option", tabindex: "-1" });
      b.textContent = p;   // a folder name: never translated
      b.addEventListener("mousedown", (e) => { e.preventDefault(); choose(p); });   // before the input loses focus
      return b;
    }));
    if (!data.items.length && data.mode === "search" && data.text.length > 1) box.append(el("p", { class: "hint" }, "No folder with that name found."));
    box.hidden = !box.childElementCount;
  }
  async function load() {
    clearTimeout(timer);
    const my = ++seq, text = line();
    const q = new URLSearchParams({ q: text.trim() });
    for (const r of roots()) q.append("root", r);
    let d;
    try { d = await api("/settings/folders?" + q); } catch { return false; }
    if (my !== seq || line() !== text) return false;   // typed on meanwhile
    data = d; dataFor = text; render();
    return true;
  }
  function mark(i) {
    const rows = [...box.querySelectorAll("button")];
    if (!rows.length) return;
    active = (i + rows.length) % rows.length;
    rows.forEach((r, k) => { r.classList.toggle("active", k === active); r.setAttribute("aria-selected", String(k === active)); });
    rows[active].scrollIntoView({ block: "nearest" });
  }
  function choose(p) {   // take the folder and show what's inside it
    setLine(p.endsWith(data.sep) ? p : p + data.sep);
    load();
  }
  async function tab() {
    if (dataFor !== line() && !(await load())) return;
    if (active >= 0) return choose(data.items[active]);
    if (data.items.length === 1) return choose(data.items[0]);
    if (data.common.length > data.text.length) { setLine(data.common); return load(); }
    mark(0);
  }
  input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(load, 180); });
  input.addEventListener("focus", () => { if (!line().trim()) load(); });
  input.addEventListener("blur", close);
  input.addEventListener("keydown", (e) => {
    if (e.isComposing) return;
    if (e.key === "Tab" && !e.shiftKey && !e.ctrlKey && !e.altKey && !e.metaKey) {
      const text = line().trim();
      const known = dataFor === line();
      // Nothing (more) to complete: Tab goes to the next field, as everywhere else.
      if (active < 0 && (!text || /[\\/]$/.test(text) || (known && (box.hidden || !data.items.length)))) return;
      e.preventDefault(); tab();
    } else if (box.hidden) {
      if (e.key === "ArrowDown" && !multi) { e.preventDefault(); load(); }
    } else if (e.key === "ArrowDown") { e.preventDefault(); mark(active + 1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); mark(active < 0 ? -1 : active - 1); }
    else if (e.key === "Enter" && active >= 0) { e.preventDefault(); choose(data.items[active]); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); }
  });
  return el("div", { class: "path-field" }, input, box);
}

// ---------- settings ----------
const FEATURE_INFO = {
  downloads: ["Downloads", "Search and download music with yt-dlp.", "Sends your search queries (and your IP) to YouTube."],
  auto_tag: ["Tag downloads automatically", "Right after a download, look the song up on MusicBrainz and write title, artist, album, year, genre and the cover into the file. Only when title, artist and length clearly match; otherwise the file stays as it is. Needs Downloads; with Tagging on, you can undo it in the tag history.", "Sends the title and artist of each download to musicbrainz.org and fetches the cover from coverartarchive.org."],
  tagging: ["Tagging", "Look up and fix tags (including the genre) with MusicBrainz, with preview and undo.", "Sends the title/artist/album you search for to musicbrainz.org, only when you click Search."],
  recommendations: ["Recommendations", "Your ListenBrainz “Created for you” playlists.", "Sends only your public ListenBrainz username."],
  scrobbling: ["Scrobbling", "Send what you listen to to your ListenBrainz profile.", "Sends the tracks you play to listenbrainz.org."],
  sync: ["Sync between devices", "Sync playlists, queue, play counts and playback position via Syncthing.", "Stays between your own devices (Syncthing's encrypted connections). No server or account."],
  uploads: ["Uploads from your phone", "Lets the phone app copy songs that are only on the phone into your library (into “Uploads” in your download folder). Duplicates are skipped.", "Stays between your devices; nothing goes to the internet."],
  lyrics_online: ["Lyrics from LRCLIB", "When a song has no lyrics of its own, fetch them once from LRCLIB (free, open lyrics database) and save them as a .lrc file next to the song, so they work offline afterwards.", "Sends only the artist, title, album and length of the song you open lyrics for to lrclib.net."],
  watch_folders: ["Watch music folders", "New, changed or deleted songs show up by themselves within a few seconds — no need to click “Rescan library”.", "Local only: no network involved."],
  covers_online: ["Find missing covers online", "For albums without a cover: look the album up on MusicBrainz and save the front cover from the Cover Art Archive as cover.jpg next to the songs (only when you click “Find covers”).", "Sends the album and artist name to musicbrainz.org and coverartarchive.org."],
  podcasts: ["Podcasts", "Subscribe to podcasts by their feed (RSS) link or an OPML file from another app. Episodes are downloaded to the server and remember where you stopped.", "Contacts only the podcast feeds and episode hosts you add (they see your IP, like any podcast app)."],
  sonos: ["Sonos speakers", "Your Sonos speakers appear as places to play (🔊 menu), next to your devices. Sonos fetches the songs from NoTrackTunes over your home network.", "Local network only (no Sonos account or cloud). Opens a small stream port for the speakers; it only serves single songs through secret, expiring links."],
  multiroom: ["Multi-room speakers (Snapcast)", "Play perfectly in sync on several speakers at once. Needs a Snapcast server. Not needed for remote control or moving playback between your devices, which always work.", "Streams audio to your local Snapcast server only."],
};

async function showSettings(banner) {
  $("#view-title").textContent = T("Settings");
  const st = await api("/settings");
  const v = st.values, locked = st.locked;
  const inputs = {}, secretInputs = {}, featureBoxes = {};
  const lockNote = (k) => locked[k] ? el("span", { class: "locked" }, ` 🔒 set by ${locked[k]}`) : "";
  const text = (k, label, placeholder = "", type = "text") => {
    const i = el("input", { type, placeholder, value: v[k] ?? "", ...(locked[k] ? { disabled: "" } : {}) });
    inputs[k] = i;
    return el("div", {}, el("label", {}, label, lockNote(k)), i);
  };
  const folder = (k, label, placeholder, roots) => {
    const d = text(k, label, placeholder);
    d.append(pathField(inputs[k], roots));
    return d;
  };
  const secret = (k, label, hint) => {
    const i = el("input", { type: "password", autocomplete: "off",
      placeholder: st.secrets_set[k] ? "•••••• saved (leave empty to keep)" : hint, ...(locked[k] ? { disabled: "" } : {}) });
    secretInputs[k] = i;
    const clear = st.secrets_set[k] && !locked[k]
      ? el("button", { class: "small", onclick: (e) => { e.preventDefault(); i.dataset.clear = "1"; i.placeholder = "will be removed on save"; } }, "Remove") : "";
    return el("div", {}, el("label", {}, label, lockNote(k), " ", clear), i);
  };
  const libs = el("textarea", { placeholder: "/Users/you/Music", ...(locked.library_paths ? { disabled: "" } : {}) });
  libs.value = (v.library_paths ?? []).join("\n");
  const libPaths = () => libs.value.split("\n").map((x) => x.trim()).filter(Boolean);
  inputs.download_format = formatSelect(Object.keys(DL_FORMATS), v.download_format ?? "original");
  inputs.download_format.disabled = !!locked.download_format;

  const extras = {
    downloads: [folder("download_path", "Download folder (optional, must be inside a music folder; default: the first one)", "", libPaths),
      el("div", {}, el("label", {}, "File format of downloads", lockNote("download_format")), inputs.download_format),
      el("div", { class: "hint" }, "Apple Music can't open Opus, Ogg or FLAC. With “For Apple Music” you get files it accepts."),
      el("div", { class: "hint" }, "Optional: Soulseek through your own slskd. Soulseek is peer-to-peer — other users can see your Soulseek name, " +
        "your IP address (unless slskd runs behind a VPN), and what you search for and download."),
      text("slskd_url", "slskd address", "http://127.0.0.1:5030"),
      secret("slskd_api_key", "slskd API key", "from slskd's config (web.authentication.api_keys)"),
      folder("slskd_downloads_dir", "slskd download folder", "the folder slskd saves finished downloads to")],
    recommendations: [text("listenbrainz_user", "ListenBrainz username")],
    scrobbling: [secret("listenbrainz_token", "ListenBrainz token", "from listenbrainz.org/settings")],
    sync: [text("device_name", "Name of this device", "e.g. laptop"),
           secret("syncthing_api_key", "Syncthing API key (optional: status + automatic rescans)", "Syncthing → Actions → Settings → API Key"),
           text("syncthing_url", "Syncthing address", "http://127.0.0.1:8384")],
    multiroom: [text("snapcast_host", "Snapcast server host", "127.0.0.1"), text("snapcast_port", "Snapcast TCP source port", "4953", "number")],
    sonos: [text("sonos_port", "Stream port for the speakers", "8413", "number")],
  };
  const toggles = Object.entries(FEATURE_INFO).map(([f, [title, what, sends]]) => {
    const box = el("input", { type: "checkbox", id: "feat-" + f, ...(st.features[f] || st.effective_features[f] ? { checked: "" } : {}),
                              ...(locked["features." + f] ? { disabled: "" } : {}) });
    featureBoxes[f] = box;
    const more = el("div", {}, ...(extras[f] ?? []));
    const sync = () => { more.hidden = !box.checked; };
    box.addEventListener("change", sync); sync();
    return el("div", { class: "toggle" }, box,
      el("div", { class: "t-body" }, el("label", { for: "feat-" + f }, el("strong", {}, title)), lockNote("features." + f),
        el("div", { class: "hint" }, what), el("div", { class: "hint" }, "🌐 " + sends), more));
  });

  const msg = el("span", { class: "hint" });
  const save = el("button", { class: "primary", onclick: async () => {
    const values = {};
    if (!locked.library_paths) values.library_paths = libPaths();
    for (const [k, i] of Object.entries(inputs)) if (!locked[k]) values[k] = i.value.trim() || null;
    if (values.snapcast_port != null) values.snapcast_port = Number(values.snapcast_port);
    if (values.port != null) values.port = Number(values.port);
    for (const [k, i] of Object.entries(secretInputs)) {
      if (locked[k]) continue;
      if (i.dataset.clear) values[k] = null; else if (i.value.trim()) values[k] = i.value.trim();
    }
    const features = {};
    for (const [f, b] of Object.entries(featureBoxes)) if (!locked["features." + f]) features[f] = b.checked;
    save.disabled = true; msg.className = "hint"; msg.textContent = T("Saving…");
    try {
      const r = await api("/settings", { method: "PUT", body: { values, features } });
      if (!r.restarting) { msg.textContent = T("Saved. Restart NoTrackTunes to apply."); save.disabled = false; return; }
      msg.textContent = T("Saved. Restarting…");
      const newPort = values.port && String(values.port) !== location.port ? values.port : null;
      if (newPort) { setTimeout(() => { location.port = String(newPort); }, 2500); return; }
      await waitForRestart();
      if (values.api_token) await api("/session", { method: "POST", body: { token: values.api_token } }).catch(() => {});
      location.reload();
    } catch (err) { msg.className = "error"; msg.textContent = err.message; save.disabled = false; }
  } }, "Save & apply");

  const network = networkSection(st, v, locked, inputs, secretInputs, lockNote);
  // Tabs: the everyday things first, the rarely needed ones under "Advanced". All inputs stay in the page,
  // so "Save & apply" always saves everything.
  const pages = {
    general: ["General", [
      el("section", {}, el("h4", {}, "Music folders"),
        el("div", { class: "hint" }, "One folder per line. NoTrackTunes only reads these (except when you use tagging, downloads or the duplicate trash)."),
        el("label", {}, "Folders", lockNote("library_paths")), pathField(libs),
        el("div", { class: "hint" }, "Type a path and press Tab to complete it, or type a folder name to search for it.")),
      playbackSection(), lookSection(), sidebarSection()]],
    features: ["Features", [el("section", {}, el("h4", {}, "Features"),
      el("div", { class: "hint" }, "Everything is off by default. With all of these off, NoTrackTunes makes no internet connections at all."),
      ...toggles)]],
    devices: ["Phones & computers", [devicesSection(), linkedSection()]],
    advanced: ["Advanced", [network, backupSection(),
      el("section", {}, el("h4", {}, "Settings file"),
        el("p", { class: "hint" }, el("code", {}, st.config_path), " ",
          el("button", { class: "small", onclick: (e) => { e.preventDefault(); navigator.clipboard?.writeText(st.config_path); e.target.textContent = T("Copied"); } }, "Copy path"),
          " (on a Mac this folder is hidden: in Finder press ⇧⌘G and paste the path)"))]],
  };
  const cur = pages[localStorage.getItem("settings-tab")] ? localStorage.getItem("settings-tab") : "general";
  const bodies = {}, tabs = {};
  for (const [k, [label, parts]] of Object.entries(pages)) {
    bodies[k] = el("div", { class: "settings-page" }, ...parts);
    tabs[k] = el("button", { class: "settings-tab", onclick: () => pick(k) }, label);
  }
  function pick(k) {
    localStorage.setItem("settings-tab", k);
    for (const x of Object.keys(pages)) { bodies[x].hidden = x !== k; tabs[x].classList.toggle("active", x === k); }
  }
  $("#content").replaceChildren(el("div", { class: "settings" },
    ...(banner ? [el("div", { class: "banner" }, banner)] : []),
    el("div", { class: "settings-tabs" }, ...Object.values(tabs)),
    ...Object.values(bodies),
    el("div", { class: "savebar" }, save, msg)));
  pick(cur);
}

// Layout choice (stored per browser / app).
function lookSection() {
  const sel = el("select", {},
    ...[["music", "Music app — big covers, album pages, player on top"], ["clear", "Clear — like Music app, calmer: fewer columns, bigger rows"],
      ["classic", "Classic — compact lists, player at the bottom"]]
      .map(([v, l]) => el("option", { value: v, ...(LAYOUT === v ? { selected: "" } : {}) }, l)));
  sel.addEventListener("change", () => { localStorage.setItem("layout", sel.value); location.reload(); });
  const lang = el("select", {},
    ...[["system", "System"], ["en", "English"], ["de", "Deutsch"]]
      .map(([v, l]) => el("option", { value: v, ...(LANG === v ? { selected: "" } : {}) }, l)));
  lang.addEventListener("change", () => { localStorage.setItem("lang", lang.value); location.reload(); });
  const theme = el("select", {},
    ...[["system", "System"], ["dark", "Dark"], ["light", "Light"]]
      .map(([v, l]) => el("option", { value: v, ...((localStorage.getItem("theme") ?? "system") === v ? { selected: "" } : {}) }, l)));
  theme.addEventListener("change", () => { localStorage.setItem("theme", theme.value); applyTheme(); });
  const cur = localStorage.getItem("accent") ?? "";
  const swatches = el("div", { class: "swatches" }, ...ACCENTS.map(([c, name]) => {
    const b = el("button", { class: "swatch" + (c === cur ? " on" : ""), title: name, "aria-label": name }, c ? "" : "A");
    if (c) b.style.background = c;
    b.addEventListener("click", () => { localStorage.setItem("accent", c); applyTheme(); swatches.querySelectorAll(".swatch").forEach((x) => x.classList.toggle("on", x === b)); });
    return b;
  }));
  const pick = el("input", { type: "color", title: "Own colour", value: /^#[0-9a-f]{6}$/i.test(cur) ? cur : "#4fb38a" });
  pick.addEventListener("input", () => { localStorage.setItem("accent", pick.value); applyTheme(); swatches.querySelectorAll(".swatch").forEach((x) => x.classList.remove("on")); });
  swatches.append(pick);
  return el("section", {}, el("h4", {}, `Look (${HERE})`), el("label", {}, "Layout"), sel, el("label", {}, "Theme"), theme,
    el("label", {}, "Colour"), swatches, el("label", {}, "Language"), lang);
}

// ---------- customizable sidebar (stored per browser / app: localStorage "sidebar") ----------
// { items: [[key, group]] in order (group: "library" | "tools" | "hidden"), sections: [[key, shown]] in order }
const SIDE_SECTIONS = [["tools", "Tools"], ["playlists", "Playlists"], ["smart", "Smart playlists"], ["linked", "Linked devices"]];
const sideKey = (b) => b.dataset.view || b.dataset.item;
function sideButtons() {
  return [...document.querySelectorAll("#nav-library > button, #nav-tools > button")].filter(sideKey);
}
function sideLayout() {
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem("sidebar") || "{}"); } catch {}
  const now = sideButtons().map((b) => [sideKey(b), b.parentElement.id === "nav-tools" ? "tools" : "library"]);
  const known = new Map(now);
  // saved order first (only keys that still exist), then new items in their default place
  const items = (saved.items || []).filter(([k]) => known.has(k));
  for (const it of now) if (!items.some(([k]) => k === it[0])) items.push(it);
  const secs = (saved.sections || []).filter(([k]) => SIDE_SECTIONS.some(([x]) => x === k));
  for (const [k] of SIDE_SECTIONS) if (!secs.some(([x]) => x === k)) secs.push([k, true]);
  return { items, sections: secs };
}
const SIDE_DEFAULT = new Map();   // key → default group, remembered before anything moves
function applySidebar(layout = sideLayout()) {
  const by = new Map(sideButtons().map((b) => [sideKey(b), b]));
  if (!SIDE_DEFAULT.size) for (const b of by.values()) SIDE_DEFAULT.set(sideKey(b), b.parentElement.id);
  for (const [k, g] of layout.items) {
    const b = by.get(k); if (!b) continue;
    b.classList.toggle("user-hidden", g === "hidden");
    (g === "tools" ? $("#nav-tools") : g === "library" ? $("#nav-library") : $("#" + SIDE_DEFAULT.get(k))).append(b);
  }
  const footer = $("#sidebar .sidebar-footer");
  for (const [k, shown] of layout.sections) {
    const sec = document.querySelector(`#sidebar .side-sec[data-sec="${k}"]`); if (!sec) continue;
    sec.classList.toggle("user-hidden", !shown);
    footer.before(sec);
  }
}
function saveSidebar(layout) { localStorage.setItem("sidebar", JSON.stringify(layout)); applySidebar(layout); }

function sidebarSection() {
  const box = el("div");
  const render = () => {
    const L = sideLayout(), by = new Map(sideButtons().map((b) => [sideKey(b), b]));
    let dragFrom = null;
    const row = (list, i, label, control) => {
      const move = (d) => { const j = i + d; if (j < 0 || j >= list.length) return; [list[i], list[j]] = [list[j], list[i]]; saveSidebar(L); render(); };
      const r = el("li", { class: "side-row", draggable: "true" }, el("span", { class: "grip", "aria-hidden": "true" }, "⠿"), el("span", { class: "side-name" }, label), control,
        el("button", { class: "small", title: "Move up", onclick: () => move(-1) }, "↑"), el("button", { class: "small", title: "Move down", onclick: () => move(1) }, "↓"));
      r.addEventListener("dragstart", (e) => { dragFrom = [list, i]; e.dataTransfer.effectAllowed = "move"; r.classList.add("dragging"); });
      r.addEventListener("dragend", () => r.classList.remove("dragging"));
      r.addEventListener("dragover", (e) => { if (dragFrom?.[0] === list) { e.preventDefault(); r.classList.add("drop"); } });
      r.addEventListener("dragleave", () => r.classList.remove("drop"));
      r.addEventListener("drop", (e) => {
        e.preventDefault(); r.classList.remove("drop");
        if (!dragFrom || dragFrom[0] !== list) return;
        const [it] = list.splice(dragFrom[1], 1); list.splice(i, 0, it); saveSidebar(L); render();
      });
      return r;
    };
    const items = L.items.map(([k, g], i) => {
      const b = by.get(k);
      const sel = el("select", {}, ...[["library", "Library"], ["tools", "Tools"], ["hidden", "Hidden"]]
        .map(([v, l]) => el("option", { value: v, ...(g === v ? { selected: "" } : {}) }, l)));
      sel.addEventListener("change", () => { L.items[i][1] = sel.value; saveSidebar(L); render(); });
      const label = el("span", {}, (b?.textContent || k).trim(), ...(b?.hidden ? [el("small", {}, "(only shown when its feature is on)")] : []));
      return row(L.items, i, label, sel);
    });
    const secs = L.sections.map(([k, shown], i) => {
      const c = el("input", { type: "checkbox", ...(shown ? { checked: "" } : {}), title: "Show" });
      c.addEventListener("change", () => { L.sections[i][1] = c.checked; saveSidebar(L); });
      return row(L.sections, i, SIDE_SECTIONS.find(([x]) => x === k)[1], c);
    });
    box.replaceChildren(
      el("label", {}, "Items"), el("ul", { class: "side-edit" }, ...items),
      el("label", {}, "Sections"), el("ul", { class: "side-edit" }, ...secs),
      el("div", { class: "row" }, el("button", { onclick: () => { localStorage.removeItem("sidebar"); location.reload(); } }, "Reset sidebar")));
  };
  render();
  return el("section", { id: "sidebar-edit" }, el("h4", {}, `Sidebar (${HERE})`),
    el("div", { class: "hint" }, "Hide what you don't use, move items between Library and Tools, and change the order: drag the rows or use ↑ ↓. Right-click the sidebar to get here quickly."), box);
}

// Per-browser playback options (stored in this browser only).
function playbackSection() {
  const sel = el("select", {},
    ...[["off", "Off"], ["track", "Per song (best for shuffle)"], ["album", "Per album (keeps album dynamics)"]]
      .map(([v, l]) => el("option", { value: v, ...(rgMode() === v ? { selected: "" } : {}) }, l)));
  sel.addEventListener("change", () => {
    localStorage.setItem("replaygain", sel.value);
    rgFactor = gainFor(state.queue[state.current]); applyVolume();
  });
  return el("section", {}, el("h4", {}, `Playback (${HERE})`),
    el("label", {}, "Volume leveling (ReplayGain)"), sel,
    el("div", { class: "hint" }, "Uses the ReplayGain tags in your files so songs play at a similar loudness. Applies immediately; files without tags play unchanged."));
}

// "Access from other devices": host/port/token. Editable only in a browser on the server's own computer.
function networkSection(st, v, locked, inputs, secretInputs, lockNote) {
  const sec = el("section", {}, el("h4", {}, "Access from other devices (phone app, VPN, other computers)"));
  if (!st.network_editable) {
    sec.append(el("div", { class: "hint" }, "For safety this can only be changed in a browser on the computer NoTrackTunes runs on."));
    return sec;
  }
  const open = !["127.0.0.1", "localhost", "::1", null, undefined, ""].includes(v.host);
  const mode = el("select", locked.host ? { disabled: "" } : {},
    el("option", { value: "127.0.0.1", ...(open ? {} : { selected: "" }) }, "Only this computer (most private)"),
    el("option", { value: "0.0.0.0", ...(v.host === "0.0.0.0" ? { selected: "" } : {}) }, "This computer and other devices (home network, WireGuard, Tailscale)"),
    ...(open && v.host !== "0.0.0.0" ? [el("option", { value: v.host, selected: "" }, `Only on ${v.host}`)] : []));
  const port = el("input", { type: "number", placeholder: "8411", value: v.port ?? "", ...(locked.port ? { disabled: "" } : {}) });
  const token = el("input", { type: "text", autocomplete: "off", spellcheck: "false",
    placeholder: st.secrets_set.api_token ? "•••••• saved (leave empty to keep)" : "required for other devices", ...(locked.api_token ? { disabled: "" } : {}) });
  const gen = el("button", { class: "small", onclick: (e) => {
    e.preventDefault();
    token.value = [...crypto.getRandomValues(new Uint8Array(24))].map((b) => b.toString(16).padStart(2, "0")).join("");
  } }, "Generate");
  const extra = el("div", {},
    el("label", {}, "Access token (enter it in the phone app; keep it secret)", lockNote("api_token"), " ", gen), token,
    el("div", { class: "hint" }, "Other devices connect to http://<this computer's IP>:" + (v.port ?? 8411) +
      ". Plain http is fine inside WireGuard/Tailscale or your home Wi-Fi (the VPN encrypts it). Over the open internet use https."));
  const sync = () => { extra.hidden = mode.value === "127.0.0.1"; };
  mode.addEventListener("change", sync); sync();
  inputs.host = { get value() { return mode.value; } };
  inputs.port = port;
  secretInputs.api_token = token;
  sec.append(el("label", {}, "Who can connect", lockNote("host")), mode,
    el("label", {}, "Port", lockNote("port")), port, extra);
  return sec;
}

// Encrypted access (built-in HTTPS) + pairing phones by QR code + per-device access.
function devicesSection() {
  const sec = el("section", {}, el("h4", {}, "Encrypted access & paired devices"));
  const body = el("div", {}, el("div", { class: "hint" }, "Loading…"));
  sec.append(body);
  const fmtDate = (t) => t ? new Date(t * 1000).toLocaleDateString() : "never";
  async function render() {
    let st;
    try { st = await api("/pairing"); } catch (err) { body.replaceChildren(el("div", { class: "error" }, err.message)); return; }
    const parts = [];
    if (!st.enabled) {
      parts.push(el("div", { class: "hint" },
        "Lets your phone connect encrypted from anywhere your computer is reachable (home Wi-Fi, VPN), set up by scanning a QR code. " +
        "NoTrackTunes creates its own certificate on this computer; the app trusts exactly that certificate."));
      if (st.can_pair) {
        const msg = el("div", { class: "hint" });
        parts.push(el("button", { onclick: async (e) => {
          e.target.disabled = true; msg.textContent = T("Setting up…");
          try {
            const r = await api("/pairing/enable", { method: "POST", body: { name: "setup" } });
            if (r.restarting) { msg.textContent = T("Restarting…"); await waitForRestart(); render(); }
            else msg.textContent = T("Saved. Restart NoTrackTunes to turn it on.");
          } catch (err) { msg.className = "error"; msg.textContent = err.message; e.target.disabled = false; }
        } }, "Turn on encrypted access"), msg);
      } else parts.push(el("div", { class: "hint" }, "Set this up in a browser on the computer NoTrackTunes runs on."));
    } else {
      parts.push(el("div", { class: "hint" }, `On: port ${st.https_port}, reachable at ${st.addresses.join(", ") || "(no network address found)"}. ` +
        `Certificate fingerprint: ${st.fingerprint}`));
      if (st.can_pair) {
        const name = el("input", { type: "text", placeholder: "Device name, e.g. My phone", maxlength: "60" });
        const addr = el("select", {}, ...st.addresses.map((a) => el("option", { value: a }, a)));
        const out = el("div", { class: "pair-out" });
        parts.push(el("label", {}, "Pair a new device"), name,
          el("label", {}, "Address the device should use (pick your VPN address for use away from home)"), addr,
          el("button", { onclick: async (e) => {
            e.preventDefault();
            try {
              const r = await api("/pairing", { method: "POST", body: { name: name.value.trim() || "Phone", address: addr.value || null } });
              const img = el("img", { class: "qr", alt: "Pairing QR code" }); img.src = r.qr;
              const linkBox = el("input", { type: "text", readonly: "", value: r.link });
              out.replaceChildren(img,
                el("div", { class: "hint" }, "In the NoTrackTunes app: Connect → Scan QR code. The code contains a new access token for this device only — don't share it. " +
                  "Close this when you're done."),
                el("label", {}, "Linking another computer instead? Copy this link and paste it there under ⚙ Settings → Linked devices:"),
                linkBox,
                el("button", { class: "small", onclick: (ev) => { ev.preventDefault(); navigator.clipboard?.writeText(r.link).catch(() => {}); linkBox.select(); ev.target.textContent = T("Copied"); } }, "Copy link"), " ",
                el("button", { class: "small", onclick: () => { out.replaceChildren(); render(); } }, "Done"));
            } catch (err) { out.replaceChildren(el("div", { class: "error" }, err.message)); }
          } }, "Show pairing QR code"), out);
      }
    }
    if (st.devices.length) {
      parts.push(el("label", {}, "Paired devices (each has its own access; remove one to lock it out)"));
      for (const d of st.devices) {
        parts.push(el("div", { class: "device-row" },
          el("span", {}, `${d.name} — paired ${fmtDate(d.created)}, last used ${fmtDate(d.last_used)}`),
          el("button", { class: "small", onclick: async () => {
            if (!confirm(`Remove ${d.name}? It will need to be paired again.`)) return;
            try { await api(`/devices/${d.id}`, { method: "DELETE" }); render(); } catch (err) { alert(err.message); }
          } }, "Remove")));
      }
    }
    body.replaceChildren(...parts);
  }
  render();
  return sec;
}

// Encrypted backup: playlists, play counts, play history and the queue (your music files aren't included).
function backupSection() {
  const msg = el("div", { class: "hint" });
  const pass = el("input", { type: "password", autocomplete: "new-password", placeholder: "Passphrase (at least 8 characters)" });
  const exp = el("button", { onclick: async (e) => {
    e.preventDefault(); msg.className = "hint";
    if (pass.value.length < 8) { msg.className = "error"; msg.textContent = T("Use a passphrase of at least 8 characters."); return; }
    msg.textContent = T("Encrypting…");
    try {
      const res = await fetch("/api/backup", { method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ passphrase: pass.value }) });
      if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || res.statusText);
      const blob = await res.blob();
      const name = (res.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/)?.[1] || "notracktunes.nttbackup";
      const a = el("a", { href: URL.createObjectURL(blob), download: name }); document.body.append(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 10000);
      msg.textContent = T(`Saved ${name}. Keep the passphrase — without it the backup can't be opened.`);
    } catch (err) { msg.className = "error"; msg.textContent = err.message; }
  } }, "Download encrypted backup");
  const file = el("input", { type: "file", accept: ".nttbackup" });
  const restore = async (apply) => {
    const f = file.files?.[0];
    if (!f) throw new Error("Choose a backup file first.");
    const res = await fetch(`/api/backup/restore?apply=${apply}`, { method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/octet-stream", "X-Backup-Passphrase": pass.value }, body: f });
    const d = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof d.detail === "string" ? d.detail : res.statusText);
    return d;
  };
  const imp = el("button", { onclick: async (e) => {
    e.preventDefault(); msg.className = "hint"; msg.textContent = T("Checking…");
    try {
      const d = await restore(false);
      if (!confirm(`This backup has ${d.playlists} playlists and ${d.songs} songs; ${d.songs_found} of them are in this library.\n\n` +
        "Restore it? Playlists from the backup replace ones with the same origin; others are kept. Play counts and history are merged.")) { msg.textContent = T(""); return; }
      const r = await restore(true);
      msg.textContent = T(`Restored ${r.playlists} playlists, ${r.history} history entries (${r.songs_found}/${r.songs} songs found).`);
      loadPlaylists(); loadStats();
    } catch (err) { msg.className = "error"; msg.textContent = err.message; }
  } }, "Restore from backup…");
  return el("section", {}, el("h4", {}, "Backup"),
    el("div", { class: "hint" }, "Saves your playlists, play counts, listening history and queue in one encrypted file " +
      "(AES-256, key from your passphrase). Your music files aren't included. Restoring works on another computer too — songs are matched by file path, MusicBrainz id or artist + title."),
    el("label", {}, "Passphrase"), pass, el("div", {}, exp, " ", file, " ", imp), msg);
}

async function waitForRestart() {
  await new Promise((r) => setTimeout(r, 1500));
  for (let i = 0; i < 40; i++) {
    try { const r = await fetch("/api/status", { cache: "no-store" }); if (r.ok) return; } catch {}
    await new Promise((r) => setTimeout(r, 500));
  }
}

// ---------- playlists ----------
async function loadPlaylists() {
  state.playlists = await api("/playlists");
  $("#playlists").replaceChildren(...state.playlists.map((p) =>
    el("button", { "data-view": "playlist", "data-arg": String(p.id), onclick: () => show("playlist", p.id) }, `${p.name} (${p.tracks})`)));
}
$("#new-playlist").addEventListener("click", async () => {
  const name = prompt("Playlist name");
  if (name?.trim()) { const p = await api("/playlists", { method: "POST", body: { name } }); await loadPlaylists(); show("playlist", p.id); }
});

// ---------- insights (all computed on this computer) ----------
const fmtHours = (s) => s >= 3600 ? `${Math.round(s / 360) / 10} h` : `${Math.round(s / 60)} min`;
// Strict CSP forbids style="" attributes; CSSOM is fine.
const sized = (node, prop, pct) => { node.style[prop] = `${pct}%`; return node; };
function hbars(items, label, value, onclick) {
  const max = Math.max(1, ...items.map(value));
  return el("div", { class: "hbars" }, ...items.map((it) => el("div", { class: "hbar" + (onclick ? " link" : ""), ...(onclick ? { onclick: () => onclick(it) } : {}) },
    el("span", { class: "hbar-label" }, label(it)), el("span", { class: "hbar-track" }, sized(el("span", { class: "hbar-fill" }), "width", (100 * value(it)) / max)),
    el("span", { class: "hbar-n" }, String(value(it))))));
}
function cols(values, labels, title) {
  const max = Math.max(1, ...values);
  return el("div", { class: "cols", title: title ?? "" }, ...values.map((v, i) => el("div", { class: "col", title: `${labels[i]}: ${v}` },
    sized(el("span", { class: "col-fill" }), "height", (100 * v) / max), el("small", {}, labels.length <= 24 ? labels[i] : ""))));
}
async function showInsights(arg) {
  const tab = arg?.tab ?? "listening", period = arg?.period ?? "month";
  $("#view-title").textContent = T("Insights");
  const content = $("#content");
  const tabs = el("div", { class: "settings-tabs" }, ...[["listening", "Your listening"], ["library", "Your library"]].map(([k, l]) =>
    el("button", { class: "settings-tab" + (k === tab ? " active" : ""), onclick: () => show("insights", { tab: k, period }) }, l)));
  const card = (title, ...body) => el("section", { class: "card-sec" }, el("h4", {}, title), ...body);
  const stat = (n, l) => el("div", { class: "stat" }, el("strong", {}, n), el("small", {}, l));
  if (tab === "library") {
    const r = await api("/stats/library");
    const pct = (n) => r.tracks ? `${Math.round((100 * n) / r.tracks)}%` : "0%";
    content.replaceChildren(el("div", { class: "insights" }, tabs,
      el("div", { class: "stats-row" }, stat(r.tracks, "songs"), stat(r.artists, "artists"), stat(r.albums, "albums"), stat(r.genres, "genres"),
        stat(fmtHours(r.seconds), "of music"), stat(`${Math.round(r.bytes / 1e9 * 10) / 10} GB`, "on disk"), stat(r.never_played, "never played")),
      card("Quality", hbars(r.quality, (x) => x.name, (x) => x.tracks)),
      card("Formats", hbars(r.formats, (x) => x.name.toUpperCase(), (x) => x.tracks)),
      card("Genres", r.top_genres.length ? hbars(r.top_genres, (x) => x.name, (x) => x.tracks, (x) => show("tracks", { genre: x.name })) : el("p", { class: "hint" }, "No genre tags yet.")),
      card("Added per month", r.added_by_month.length ? cols(r.added_by_month.map((x) => x.tracks), r.added_by_month.map((x) => x.month.slice(2))) : el("p", { class: "hint" }, "—")),
      card("Library health",
        el("ul", { class: "health" },
          el("li", {}, `Missing artist: ${r.missing.artist} (${pct(r.missing.artist)})`), el("li", {}, `Missing album: ${r.missing.album} (${pct(r.missing.album)})`),
          el("li", {}, `Missing genre: ${r.missing.genre} (${pct(r.missing.genre)})`), el("li", {}, `Missing year: ${r.missing.year} (${pct(r.missing.year)})`),
          el("li", {}, `Albums without a cover: ${r.no_cover.length}${r.covers_checked < r.albums_total ? `+ (checked ${r.covers_checked} of ${r.albums_total})` : ""}`),
          el("li", {}, `Low-bitrate songs (<160 kbps): ${r.low_bitrate.length}`)),
        ...(r.spellings.length ? [el("p", { class: "hint" }, state.features.tagging
            ? "Same artist, different spelling — click the one to keep, the songs with the others are changed (undo in Bulk changes):"
            : "Same artist, different spelling (turn on Tagging to fix them with one click):"),
          el("ul", { class: "health" }, ...r.spellings.map((g) => el("li", {}, ...g.map((name) => state.features.tagging
            ? el("button", { class: "small", onclick: async () => {
                if (!confirm(`Use “${name}” for all of: ${g.join(", ")}?`)) return;
                const res = await api("/library/fix/spelling", { method: "POST", body: { names: g, use: name } });
                alert(`${res.changed} songs changed${res.failed ? `, ${res.failed} couldn't be written` : ""}.`); show("insights", { tab: "library" });
              } }, name)
            : el("span", {}, name + "  ")))))] : []),
        ...(r.no_cover.length && state.features.covers_online ? [el("button", { onclick: () => findCovers() }, "🖼 Find missing covers online")] : []),
        brokenBox(),
        ...(r.no_cover.length ? [el("details", {}, el("summary", {}, "Albums without a cover"), el("ul", { class: "health" }, ...r.no_cover.map((a) => el("li", {}, [a.artist, a.album].filter(Boolean).join(" – ")))))] : []),
        ...(r.low_bitrate.length ? [el("details", {}, el("summary", {}, "Low-bitrate songs"), el("ul", { class: "health" }, ...r.low_bitrate.map((t) => el("li", {}, `${t.artist ?? "?"} – ${t.title ?? "?"} (${t.kbps} kbps)`))))] : []),
        ...(r.untagged.length ? [el("details", {}, el("summary", {}, "Songs without artist or title"), el("ul", { class: "health" }, ...r.untagged.map((t) => el("li", {}, t.title ?? t.path))))] : []))));
    return;
  }
  const r = await api(`/stats?period=${period}`);
  const chips = el("div", { class: "row" }, ...[["week", "7 days"], ["month", "30 days"], ["year", "Year"], ["all", "All time"]].map(([k, l]) =>
    el("button", { class: k === period ? "primary" : "", onclick: () => show("insights", { tab, period: k }) }, l)));
  const trend = r.previous_plays == null ? "" : r.previous_plays === 0 ? "" :
    ` (${r.plays >= r.previous_plays ? "+" : ""}${Math.round((100 * (r.plays - r.previous_plays)) / r.previous_plays)}% vs. before)`;
  const days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  content.replaceChildren(el("div", { class: "insights" }, tabs, chips,
    r.plays === 0 ? el("p", { class: "empty" }, "No plays in this period yet. Statistics come from what you play here, on the phone and on synced devices — nothing is sent anywhere.") : "",
    el("div", { class: "stats-row" }, stat(r.plays, "plays" + trend), stat(fmtHours(r.seconds), "listened"), stat(r.songs, "different songs"),
      stat(r.artists, "artists"), stat(r.days_listened, "days with music"), stat(`${r.streak} 🔥`, `day streak (best ${r.longest_streak})`)),
    card("Top artists", hbars(r.top_artists, (x) => x.name, (x) => x.plays, (x) => show("artist", x.name))),
    card("Top songs", hbars(r.top_tracks, (x) => `${x.title ?? "?"} — ${x.artist ?? ""}`, (x) => x.plays)),
    card("Top albums", hbars(r.top_albums, (x) => `${x.album} — ${x.artist ?? ""}`, (x) => x.plays, (x) => show("album", { album: x.album, artist: x.artist }))),
    card("Top genres", r.top_genres.length ? hbars(r.top_genres, (x) => x.name, (x) => x.plays) : el("p", { class: "hint" }, "—")),
    card("Plays per day", cols(r.series.map((x) => x.plays), r.series.map((x) => x.date.slice(5)))),
    card("When you listen", el("div", { class: "two" },
      el("div", {}, el("small", { class: "hint" }, "by hour"), cols(r.by_hour, [...Array(24).keys()].map(String))),
      el("div", {}, el("small", { class: "hint" }, "by weekday"), cols(r.by_weekday, days)))),
    card("Rediscover", r.rediscover.length
      ? el("div", {}, el("p", { class: "hint" }, "Songs you used to play a lot, but not in the last 3 months."),
          el("button", { onclick: () => setQueue(r.rediscover.map((t) => t.id), 0, true) }, "▶ Play them"),
          el("ul", { class: "health" }, ...r.rediscover.map((t) => el("li", {}, `${t.title ?? "?"} — ${t.artist ?? ""} (${t.plays}×)`))))
      : el("p", { class: "hint" }, "Nothing forgotten yet."))));
}

// ---------- playlist import ----------
function missingBox(p, pid) {
  const note = el("span", { class: "hint" });
  return el("section", { class: "missing" },
    el("h4", { class: "search-h" }, `Not in your library (${p.missing.length})`),
    el("div", { class: "hint" }, "Songs from the imported playlist that weren't found. They're added automatically at the right spot once they're in your library and you look again."),
    el("ul", {}, ...p.missing.slice(0, 300).map((m) => el("li", {}, [m.artist, m.title].filter(Boolean).join(" – ")))),
    el("div", { class: "row" },
      el("button", { onclick: async () => { const r = await api(`/playlists/${pid}/rematch`, { method: "POST" }); note.textContent = T(`${r.found} found, ${r.missing} still missing.`); if (r.found) setTimeout(() => show("playlist", pid), 800); } }, "Look again"),
      ...(state.features.downloads ? [el("button", { onclick: async () => { await api(`/playlists/${pid}/download-missing`, { method: "POST" }); note.textContent = T("Searching and downloading… they'll be added when done (see Tools → Downloads)."); } }, "⬇ Download missing")] : []),
      el("button", { onclick: async () => { await api(`/playlists/${pid}/missing`, { method: "DELETE" }); show("playlist", pid); } }, "Forget them"),
      note));
}

function openImport() {
  const card = $("#tagger-card");
  const close = () => { $("#tagger").hidden = true; card.replaceChildren(); };
  const file = el("input", { type: "file", accept: ".csv,.tsv,.m3u,.m3u8,.xspf,.txt" });
  const url = el("input", { type: "url", placeholder: "https://music.youtube.com/playlist?list=…" });
  const msg = el("p", { class: "hint" });
  const result = el("div");
  const go = el("button", { class: "primary", onclick: async () => {
    msg.className = "hint"; msg.textContent = T("Reading…"); result.replaceChildren();
    try {
      const body = file.files[0] ? { filename: file.files[0].name, content: await file.files[0].text() }
                 : url.value.trim() ? { url: url.value.trim() } : null;
      if (!body) { msg.textContent = T("Choose a file or paste a link."); return; }
      if (body.content && body.content.length > 5_000_000) throw new Error("File too large (max 5 MB)");
      showPreview(await api("/playlists/import/preview", { method: "POST", body }));
      msg.textContent = T("");
    } catch (e) { msg.className = "error"; msg.textContent = e.message; }
  } }, "Read playlist");
  function showPreview(pv) {
    const name = el("input", { value: pv.name });
    const dl = el("input", { type: "checkbox", id: "imp-dl" });
    const create = el("button", { class: "primary", onclick: async () => {
      create.disabled = true;
      try {
        const r = await api("/playlists/import", { method: "POST", body: { name: name.value.trim() || "Imported", items: pv.items, download_missing: dl.checked } });
        close(); await loadPlaylists(); show("playlist", r.id);
      } catch (e) { msg.className = "error"; msg.textContent = e.message; create.disabled = false; }
    } }, "Create playlist");
    result.replaceChildren(
      el("p", {}, el("strong", {}, `${pv.found} of ${pv.items.length} songs found in your library`), pv.missing ? ` · ${pv.missing} missing` : ""),
      el("label", {}, "Playlist name"), name,
      ...(pv.missing && state.features.downloads ? [el("div", { class: "toggle" }, dl, el("label", { for: "imp-dl" }, `Download the ${pv.missing} missing songs (best match on ${"YouTube"}); they're added to the playlist when done`))] : []),
      el("div", { class: "import-list" }, ...pv.items.slice(0, 500).map((i) => el("div", { class: i.track_id ? "imp ok" : "imp no" },
        i.track_id ? "✓ " : "✗ ", [i.artist, i.title].filter(Boolean).join(" – ")))),
      el("div", { class: "row" }, create, el("button", { onclick: close }, "Cancel")));
  }
  card.replaceChildren(el("h3", {}, "Import playlist"),
    el("p", { class: "hint" }, "From a file: CSV (Spotify via exportify.net, TuneMyMusic, Soundiiz, Apple Music or Deezer exports), M3U/M3U8, XSPF or a text file with “Artist - Title” per line. Read only on this computer."),
    file,
    ...(state.features.downloads ? [el("p", { class: "hint" }, "Or a public YouTube / YouTube Music playlist link (read with yt-dlp; asks YouTube for the song list):"), url] : []),
    el("div", { class: "row" }, go, el("button", { onclick: close }, "Close")), msg, result);
  $("#tagger").hidden = false;
}
$("#import-playlist").addEventListener("click", openImport);

async function showSearch(q) {
  const r = await api(`/search?q=${encodeURIComponent(q)}`);
  if ($("#search").value.trim() !== q) return;  // typed on meanwhile
  $("#view-title").textContent = T(`Results for “${q}”`);
  const go = (view, arg) => { $("#search").value = ""; show(view, arg); };
  const sec = (title, items) => items.length ? [el("h4", { class: "search-h" }, title), el("div", { class: "grid" }, ...items)] : [];
  const tile = (label, sub, onclick, cover) => el("button", { class: "tile", onclick }, ...(cover ? [coverImg(cover)] : []), label, el("small", {}, sub ?? ""));
  const parts = [
    ...sec("Artists", r.artists.map((a) => tile(a.name, `${a.tracks} songs`, () => go("artist", a.name)))),
    ...sec("Albums", r.albums.map((a) => tile(a.album, [a.artist, a.year].filter(Boolean).join(" · "), () => go("album", { album: a.album, artist: a.artist }),
      `/api/albums/cover?album=${encodeURIComponent(a.album)}${a.artist ? `&artist=${encodeURIComponent(a.artist)}` : ""}`))),
    ...sec("Genres", r.genres.map((g) => tile(g.name, `${g.tracks} songs`, () => go("tracks", { genre: g.name })))),
    ...sec("Playlists", [...r.playlists.map((p) => tile(p.name, `${p.tracks} songs`, () => go("playlist", p.id))),
                         ...r.smart.map((p) => tile(`✨ ${p.name}`, "smart playlist", () => go("smart", p.id)))]),
  ];
  const content = $("#content");
  if (!parts.length && !r.tracks.length) return content.replaceChildren(el("p", { class: "empty" }, "Nothing found."));
  renderTracks(r.tracks);
  const songs = content.firstChild;
  content.replaceChildren(...parts, ...(r.tracks.length ? [el("h4", { class: "search-h" },
    `Songs${r.track_count > r.tracks.length ? ` (top ${r.tracks.length} of ${r.track_count})` : ""}`), songs] : []));
}

// ---------- linked devices: browse / stream / copy from your other NoTrackTunes ----------
async function loadLinked() {
  const d = await api("/links").catch(() => ({ devices: [] }));
  $("#linkedlist").replaceChildren(...d.devices.map((x) =>
    el("button", { "data-view": "linked", "data-arg": String(x.id), onclick: () => show("linked", x.id) }, `🔗 ${x.name}`)));
  $("#linked-head").hidden = !d.devices.length;
}

let linkPoll = null;
async function showLinked(id) {
  const devs = (await api("/links")).devices;
  const dev = devs.find((d) => d.id === id);
  if (!dev) return show("tracks");
  $("#view-title").textContent = T(`🔗 ${dev.name}`);
  const content = $("#content");
  const search = el("input", { type: "search", placeholder: `Search ${dev.name}…` });
  const status = el("div", { class: "hint" });
  const table = el("div");
  let tracks = [];
  const play = (i) => {
    state.queue = tracks.map((t) => ({ ...t, src: `/api/links/${id}/tracks/${t.id}/stream`, cover: `/api/links/${id}/tracks/${t.id}/cover` }));
    playIndex(i);
  };
  const copy = async (ids) => {
    try { await api(`/links/${id}/copy`, { method: "POST", body: { track_ids: ids } }); poll(); }
    catch (err) { status.className = "error"; status.textContent = err.message; }
  };
  async function load() {
    table.replaceChildren(el("p", { class: "empty" }, "Loading…"));
    try { tracks = await api(`/links/${id}/tracks` + (search.value.trim() ? `?q=${encodeURIComponent(search.value.trim())}` : "")); }
    catch (err) { table.replaceChildren(el("p", { class: "error" }, err.message)); return; }
    const missing = tracks.filter((t) => !t.have).length;
    status.className = "hint";
    status.textContent = T(`${tracks.length} songs, ${missing} of them not in this library. ▶ streams from ${dev.name}; ⬇ copies the file here (into “Linked/${dev.name}” in your download folder).`);
    if (!tracks.length) return table.replaceChildren(el("p", { class: "empty" }, "Nothing here."));
    table.replaceChildren(el("table", {}, el("tbody", {}, ...tracks.map((t, i) => el("tr", { class: "track" },
      el("td", { class: "act" }, el("button", { class: "show", title: "Play (stream)", onclick: () => play(i) }, "▶")),
      el("td", {}, t.title ?? "?"), el("td", {}, t.artist ?? ""), el("td", {}, t.album ?? ""),
      el("td", { class: "num" }, fmtTime(t.duration)),
      el("td", { class: "act" }, t.have ? el("span", { title: "Already in this library" }, "✓")
        : el("button", { class: "show", title: "Copy to this library", onclick: (e) => { e.target.disabled = true; copy([t.id]); } }, "⬇")))))));
  }
  async function poll() {
    clearInterval(linkPoll);
    const tick = async () => {
      const jobs = (await api("/links").catch(() => ({ jobs: [] }))).jobs.filter((j) => j.device === dev.name);
      const j = jobs[jobs.length - 1];
      if (!j) return;
      jobBox.replaceChildren(el("div", { class: "hint" },
        `${j.running ? "Copying" : "Copied"}: ${j.done} of ${j.total}` + (j.skipped ? `, ${j.skipped} already here` : "") +
        (j.failed ? `, ${j.failed} failed` : "") + (j.current ? ` — ${j.current}` : "")),
        ...(j.running ? [el("button", { class: "small", onclick: () => api(`/links/jobs/${j.id}/cancel`, { method: "POST" }) }, "Stop")] : []));
      if (!j.running) { clearInterval(linkPoll); linkPoll = null; loadStats(); load(); }
    };
    tick(); linkPoll = setInterval(tick, 1500);
  }
  const jobBox = el("div");
  $("#actions").append(
    el("button", { onclick: () => { if (confirm(`Copy every song from ${dev.name} that isn't in this library yet?`)) copy(null); } }, "⬇ Copy everything I don't have"));
  search.addEventListener("keydown", (e) => { if (e.key === "Enter") load(); });
  content.replaceChildren(el("div", { class: "dl-form" }, search), status, jobBox, table);
  load(); poll();
}

function linkedSection() {
  const sec = el("section", {}, el("h4", {}, "Linked devices (your other computers)"));
  const body = el("div");
  sec.append(el("div", { class: "hint" },
    "Link another computer running NoTrackTunes to stream its music here and copy songs over. On the other computer: " +
    "⚙ Settings → Encrypted access → Show pairing QR code → Copy link. Paste the link here. For both directions, link each to the other."), body);
  async function render(note = "") {
    const d = await api("/links").catch(() => ({ devices: [] }));
    const name = el("input", { type: "text", placeholder: "Name, e.g. Desktop PC", maxlength: "60" });
    const link = el("input", { type: "text", placeholder: "notracktunes://pair?…", autocomplete: "off", spellcheck: "false" });
    const msg = el("div", { class: "hint" }, note);
    body.replaceChildren(
      ...d.devices.map((x) => el("div", { class: "device-row" }, el("span", {}, `🔗 ${x.name} — ${x.url}${x.pinned ? " (encrypted, pinned)" : ""}`),
        el("button", { class: "small", onclick: async () => {
          if (!confirm(`Unlink ${x.name}? Songs already copied stay.`)) return;
          await api(`/links/${x.id}`, { method: "DELETE" }); render(); loadLinked();
        } }, "Unlink"))),
      el("label", {}, "Name"), name, el("label", {}, "Pairing link from the other computer"), link,
      el("button", { onclick: async (e) => {
        e.preventDefault(); msg.className = "hint"; msg.textContent = T("Connecting…");
        try {
          const r = await api("/links", { method: "POST", body: { name: name.value.trim() || "My other computer", link: link.value.trim() } });
          render(`Linked — ${r.tracks} songs there. Open it in the sidebar under Linked devices.`); loadLinked();
        } catch (err) { msg.className = "error"; msg.textContent = err.message; }
      } }, "Link"), msg);
  }
  render();
  return sec;
}

// ---------- smart playlists ----------
const SMART_FIELDS = {
  artist: ["Artist", "text"], album: ["Album", "text"], title: ["Title", "text"], genre: ["Genre", "text"],
  format: ["Format", "text"], year: ["Year", "number"], duration: ["Length (seconds)", "number"], plays: ["Play count", "number"],
  added_days: ["Added", "age"], played_days: ["Last played", "age"],
};
const SMART_OPS = {
  text: [["is", "is"], ["is_not", "is not"], ["contains", "contains"], ["not_contains", "doesn't contain"]],
  number: [["eq", "="], ["gte", "at least"], ["lte", "at most"], ["between", "between"]],
  age: [["within", "in the last … days"], ["older", "more than … days ago"], ["never", "never"]],
};
const SMART_SORTS = [["artist", "Artist / album"], ["random", "Random"], ["most_played", "Most played"], ["least_played", "Least played"],
  ["recently_added", "Recently added"], ["recently_played", "Recently played"], ["title", "Title"], ["year", "Newest first"]];

async function loadSmart() {
  const list = await api("/smart").catch(() => []);
  $("#smartlists").replaceChildren(...list.map((p) =>
    el("button", { "data-view": "smart", "data-arg": String(p.id), onclick: () => show("smart", p.id) }, `✨ ${p.name}`)));
}
$("#new-smart").addEventListener("click", () => show("smartedit", null));

async function showSmart(id) {
  const sp = await api(`/smart/${id}`);
  $("#view-title").textContent = T(`✨ ${sp.name}`);
  $("#actions").append(
    el("button", { onclick: () => show("smartedit", id) }, "Edit rules"),
    el("button", { onclick: async () => {
      const name = prompt("Save the current songs as a normal playlist named", sp.name);
      if (!name?.trim()) return;
      const p = await api("/playlists", { method: "POST", body: { name } });
      await api(`/playlists/${p.id}/tracks`, { method: "PUT", body: { track_ids: sp.tracks.map((t) => t.id) } });
      loadPlaylists(); show("playlist", p.id);
    } }, "Save as playlist"),
    el("button", { onclick: async () => {
      if (confirm(`Delete smart playlist “${sp.name}”? (Songs are not affected.)`)) {
        await api(`/smart/${id}`, { method: "DELETE" }); loadSmart(); show("tracks");
      }
    } }, "Delete"));
  renderTracks(sp.tracks);
}

async function editSmart(id) {
  const sp = id ? await api(`/smart/${id}`) : { name: "", rules: { match: "all", rules: [{ field: "genre", op: "is", value: "" }], sort: "artist", limit: null } };
  $("#view-title").textContent = id ? `Edit “${sp.name}”` : "New smart playlist";
  const rules = sp.rules.rules.map((r) => ({ ...r }));
  const name = el("input", { type: "text", value: sp.name, placeholder: "Name, e.g. Jazz I haven't heard in a while", maxlength: "200" });
  const match = el("select", {}, el("option", { value: "all" }, "all of these"), el("option", { value: "any" }, "any of these"));
  match.value = sp.rules.match;
  const sort = el("select", {}, ...SMART_SORTS.map(([v, l]) => el("option", { value: v }, l))); sort.value = sp.rules.sort;
  const limit = el("input", { type: "number", min: "1", max: "5000", placeholder: "no limit", value: sp.rules.limit ?? "" });
  const rows = el("div", { class: "smart-rules" });
  const preview = el("div", { class: "hint" });
  const body = () => ({ match: match.value, rules, sort: sort.value, limit: limit.value ? Number(limit.value) : null });
  let timer;
  const refresh = () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      try {
        const r = await api("/smart/preview", { method: "POST", body: body() });
        preview.className = "hint";
        preview.textContent = T(`${r.count} songs`) + (r.tracks.length ? ": " + r.tracks.slice(0, 5).map((t) => t.title ?? "?").join(", ") + (r.count > 5 ? ", …" : "") : "");
      } catch (err) { preview.className = "error"; preview.textContent = err.message; }
    }, 250);
  };
  function drawRows() {
    rows.replaceChildren(...rules.map((r, i) => {
      const kind = SMART_FIELDS[r.field][1];
      const field = el("select", {}, ...Object.entries(SMART_FIELDS).map(([v, [l]]) => el("option", { value: v }, l)));
      field.value = r.field;
      field.addEventListener("change", () => {
        r.field = field.value; const k = SMART_FIELDS[r.field][1];
        if (!SMART_OPS[k].some(([o]) => o === r.op)) r.op = SMART_OPS[k][0][0];
        r.value = k === "text" ? "" : null; r.value2 = null; drawRows(); refresh();
      });
      const op = el("select", {}, ...SMART_OPS[kind].map(([v, l]) => el("option", { value: v }, l)));
      op.value = r.op;
      op.addEventListener("change", () => { r.op = op.value; drawRows(); refresh(); });
      const parts = [field, op];
      if (r.op !== "never") {
        const v = el("input", { type: kind === "text" ? "text" : "number", value: r.value ?? "" });
        v.addEventListener("input", () => { r.value = kind === "text" ? v.value : (v.value === "" ? null : Number(v.value)); refresh(); });
        parts.push(v);
      }
      if (r.op === "between") {
        const v2 = el("input", { type: "number", value: r.value2 ?? "" });
        v2.addEventListener("input", () => { r.value2 = v2.value === "" ? null : Number(v2.value); refresh(); });
        parts.push("and", v2);
      }
      parts.push(el("button", { class: "small", title: "Remove rule", onclick: () => { rules.splice(i, 1); drawRows(); refresh(); } }, "✕"));
      return el("div", { class: "smart-rule" }, ...parts);
    }));
  }
  [match, sort].forEach((x) => x.addEventListener("change", refresh));
  limit.addEventListener("input", refresh);
  drawRows(); refresh();
  const msg = el("div", { class: "error" });
  $("#content").replaceChildren(el("div", { class: "settings" },
    el("section", {},
      el("label", {}, "Name"), name,
      el("label", {}, "Songs that match ", match),
      rows,
      el("button", { class: "small", onclick: () => { rules.push({ field: "artist", op: "is", value: "" }); drawRows(); refresh(); } }, "+ Add rule"),
      el("label", {}, "Order"), sort,
      el("label", {}, "At most (songs)"), limit,
      preview,
      el("div", {},
        el("button", { onclick: async () => {
          if (!name.value.trim()) { msg.textContent = T("Give it a name."); return; }
          try {
            const saved = await api(id ? `/smart/${id}` : "/smart", { method: id ? "PUT" : "POST", body: { name: name.value.trim(), rules: body() } });
            await loadSmart(); show("smart", saved.id);
          } catch (err) { msg.textContent = err.message; }
        } }, "Save"), " ",
        el("button", { onclick: () => (id ? show("smart", id) : show("tracks")) }, "Cancel")),
      msg)));
}

// ---------- queue & playback ----------
async function setQueue(ids, current, autoplay = false) {
  if (autoplay && shuffleOn && ids.length > 1) {
    // Shuffle is on: the song you picked first, the rest in random order (the original order is kept for "off").
    state.unshuffled = ids;
    const first = ids[current];
    ids = [first, ...shuffled(ids.filter((_, i) => i !== current))];
    current = 0;
  } else if (autoplay) state.unshuffled = null;
  const q = await api("/queue", { method: "PUT", body: { track_ids: ids, current } });
  state.queue = q.tracks; state.current = q.current;
  if (autoplay) playIndex(state.current); else if (state.view === "queue") show("queue");
}
// ---- volume + ReplayGain: audio.volume = your volume × the song's leveling factor ----
let userVolume = 1, rgFactor = 1;
const rgMode = () => localStorage.getItem("replaygain") ?? "track";   // off | track | album
function gainFor(t) {
  const mode = rgMode();
  if (!t || mode === "off") return 1;
  const gain = mode === "album" ? (t.rg_album_gain ?? t.rg_track_gain) : (t.rg_track_gain ?? t.rg_album_gain);
  const peak = mode === "album" ? (t.rg_album_peak ?? t.rg_track_peak) : (t.rg_track_peak ?? t.rg_album_peak);
  if (gain == null) return 1;
  let f = Math.pow(10, gain / 20);
  if (peak) f = Math.min(f, 1 / peak);  // never clip
  return Math.min(1, f);                // the browser can't amplify above 100 %
}
// ---------- equalizer & sound (Web Audio, settings stored in this browser only) ----------
const EQ_BANDS = [31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000];
const EQ_PRESETS = {
  "Flat": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "Bass boost": [6, 5, 4, 2, 0, 0, 0, 0, 0, 0], "Treble boost": [0, 0, 0, 0, 0, 1, 2, 4, 5, 6],
  "Vocal": [-2, -2, -1, 1, 3, 4, 3, 1, 0, -1], "Rock": [4, 3, 2, 0, -1, -1, 1, 2, 3, 4], "Pop": [-1, 0, 2, 3, 4, 3, 1, 0, -1, -1],
  "Jazz": [3, 2, 1, 2, -1, -1, 0, 1, 2, 3], "Classical": [4, 3, 2, 1, -1, -1, 0, 2, 3, 4], "Electronic": [5, 4, 1, 0, -2, 1, 0, 1, 4, 5],
  "Loudness": [5, 4, 2, 0, -1, 0, 0, 2, 4, 5], "Podcast / speech": [-4, -3, -1, 1, 3, 4, 4, 2, 0, -2],
};
const SOUND_DEFAULT = { eq: false, preset: "Flat", gains: EQ_PRESETS.Flat, bass: 0, boost: 0, speed: 1, mono: false };
let sound = { ...SOUND_DEFAULT, ...(JSON.parse(localStorage.getItem("sound") || "{}")) };
let graph = null;   // built only once some effect is used (Web Audio takes over the <audio> output for good)
const soundActive = () => sound.eq || sound.bass > 0 || sound.boost > 0 || sound.mono;
function buildGraph() {
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  const src = ctx.createMediaElementSource(audio);
  const filters = EQ_BANDS.map((f) => { const n = ctx.createBiquadFilter(); n.type = "peaking"; n.frequency.value = f; n.Q.value = 1.4; return n; });
  const bass = ctx.createBiquadFilter(); bass.type = "lowshelf"; bass.frequency.value = 110;
  const mono = ctx.createGain(); mono.channelCount = 1; mono.channelCountMode = "explicit"; mono.channelInterpretation = "speakers";
  const out = ctx.createGain(); const vol = ctx.createGain();
  let node = src; for (const f of filters) { node.connect(f); node = f; } node.connect(bass);
  graph = { ctx, filters, bass, mono, out, vol };
  routeMono(); out.connect(vol); vol.connect(ctx.destination); applyVolume();
  audio.addEventListener("play", () => ctx.resume().catch(() => {}));
}
function routeMono() {
  const { bass, mono, out } = graph;
  try { bass.disconnect(); mono.disconnect(); } catch {}
  if (sound.mono) { bass.connect(mono); mono.connect(out); } else bass.connect(out);
}
function applySound() {
  localStorage.setItem("sound", JSON.stringify(sound));
  audio.defaultPlaybackRate = audio.playbackRate = sound.speed;
  audio.preservesPitch = true;
  if (!graph && !soundActive()) return;
  if (!graph) buildGraph();
  graph.filters.forEach((f, i) => { f.gain.value = sound.eq ? (sound.gains[i] ?? 0) : 0; });
  graph.bass.gain.value = sound.bass;
  graph.out.gain.value = Math.pow(10, sound.boost / 20);
  routeMono();
  graph.ctx.resume().catch(() => {});
}
function openSound() {
  const card = $("#tagger-card");
  const close = () => { $("#tagger").hidden = true; card.replaceChildren(); };
  const render = () => {
    const range = (min, max, step, val, oninput) => { const r = el("input", { type: "range", min, max, step, value: val }); r.addEventListener("input", () => { oninput(Number(r.value)); applySound(); render2(); }); return r; };
    const chk = (val, onchange) => { const c = el("input", { type: "checkbox", ...(val ? { checked: "" } : {}) }); c.addEventListener("change", () => { onchange(c.checked); applySound(); render(); }); return c; };
    const labels = [];
    const render2 = () => { for (const [node, fn] of labels) node.textContent = fn(); };
    const lab = (fn) => { const s = el("span", { class: "hint" }, fn()); labels.push([s, fn]); return s; };
    const bands = el("div", { class: "eq-bands" }, ...EQ_BANDS.map((f, i) => {
      const r = range(-12, 12, 0.5, sound.gains[i] ?? 0, (v) => { sound.gains = [...sound.gains]; sound.gains[i] = v; sound.preset = "Custom"; });
      r.classList.add("vert");
      return el("div", { class: "eq-band" }, r, el("small", {}, f >= 1000 ? `${f / 1000}k` : String(f)));
    }));
    card.replaceChildren(el("h3", {}, "Equalizer & sound"),
      el("p", { class: "hint" }, "For this browser / this app window. The phone app has its own settings (per speaker, headphones and Bluetooth)."),
      el("label", { class: "toggle-line" }, chk(sound.eq, (v) => { sound.eq = v; }), " Equalizer"),
      ...(sound.eq ? [el("div", { class: "row" }, ...Object.keys(EQ_PRESETS).map((name) => el("button", { class: name === sound.preset ? "primary small" : "small",
        onclick: () => { sound.preset = name; sound.gains = [...EQ_PRESETS[name]]; applySound(); render(); } }, name))), bands] : []),
      el("label", {}, "Bass boost ", lab(() => `+${sound.bass} dB`)), range(0, 12, 1, sound.bass, (v) => { sound.bass = v; }),
      el("label", {}, "Volume boost ", lab(() => `+${sound.boost} dB`)), range(0, 10, 1, sound.boost, (v) => { sound.boost = v; }),
      el("label", {}, "Playback speed ", lab(() => `${sound.speed.toFixed(2)}×`)), range(0.5, 2, 0.05, sound.speed, (v) => { sound.speed = v; }),
      el("label", { class: "toggle-line" }, chk(sound.mono, (v) => { sound.mono = v; }), " Mono (both ears hear everything)"),
      el("div", { class: "row" }, el("button", { onclick: () => { sound = { ...SOUND_DEFAULT }; applySound(); render(); } }, "Reset"), el("button", { onclick: close }, "Close")));
  };
  render();
  $("#tagger").hidden = false;
}
$("#sound-btn").addEventListener("click", openSound);
applySound();

// Once Web Audio owns the output, WebKit ignores audio.volume, so the volume goes through a gain node then.
function setOutVolume(v) {
  v = Math.max(0, Math.min(1, v));
  if (graph) { audio.volume = 1; graph.vol.gain.value = v; } else audio.volume = v;
}
function applyVolume() { setOutVolume(userVolume * rgFactor); }
function setUserVolume(v) { userVolume = Math.max(0, Math.min(1, Number(v))); applyVolume(); localStorage.setItem("volume", userVolume); }

// Preload the next song shortly before the end so the change-over is quick.
let preloaded = null;
audio.addEventListener("timeupdate", () => {
  const nextT = state.queue[state.current + 1];
  if (!nextT || !audio.duration || audio.duration - audio.currentTime > 15 || preloaded === nextT.id) return;
  preloaded = nextT.id;
  fetch(`/api/tracks/${nextT.id}/stream`, { headers: { Range: "bytes=0-524287" } }).catch(() => {});
});

const npCover = $("#np-cover");
npCover.addEventListener("error", () => { npCover.hidden = true; });
npCover.addEventListener("load", () => { npCover.hidden = false; });
function setCover(src) { if (src) npCover.src = src; else npCover.hidden = true; }
// Inside the Android app's web view: the native player plays; this page only browses/edits.
const EMBEDDED = SHELL === "android";
if (EMBEDDED) document.body.classList.add("embedded");

function playIndex(i, startAt = 0, autoplay = true) {
  if (!state.queue[i]) return;
  if (EMBEDDED) {
    // Save the queue on the server, then hand over to the app (it intercepts this link).
    api("/queue", { method: "PUT", body: { track_ids: state.queue.map((x) => x.id), current: i } })
      .then(() => { location.href = `ntt-app://play?index=${i}&position=${Math.floor(startAt)}`; }).catch(() => {});
    return;
  }
  state.current = i;
  const t = state.queue[i];
  if (live.target && !t.src) {
    // Another device is picked: the song plays there (shared queue on the server), not in this browser.
    if (!audio.paused) audio.pause();
    api("/queue", { method: "PUT", body: { track_ids: state.queue.map((x) => x.id), current: i } })
      .then(() => sendCmd("load", { queue_index: i, position: startAt, autoplay })).catch((e) => console.error(e));
    return;
  }
  const linked = !!t.src;   // a song from a linked device or a podcast episode, streamed through this engine
  if (!linked) startListen(t); else listen.track = null;   // plays of linked songs count on their own device
  saveResume();
  if (t.episode && !startAt && t.position) startAt = t.position;
  if (!startAt && t.start_time) startAt = t.start_time;   // Metadata → Length: skip the intro
  rgFactor = gainFor(t); applyVolume();
  audio.src = t.src ?? `/api/tracks/${t.id}/stream`;
  if (startAt > 0) audio.addEventListener("loadedmetadata", () => { audio.currentTime = startAt; }, { once: true });
  else if (!linked && (t.duration ?? 0) >= LONG) api(`/tracks/${t.id}/resume`).then((r) => {
    if (r.position > 0 && state.queue[state.current] === t) audio.currentTime = r.position;   // audiobooks: continue where you stopped
  }).catch(() => {});
  loadChapters(t);
  updateLove();
  if (autoplay) audio.play().catch(() => {});
  $("#resume").hidden = true;
  $("#np-title").textContent = t.title ?? "";
  $("#np-artist").textContent = [t.artist, t.album].filter(Boolean).join(" — ");
  document.title = `${t.title} · NoTrackTunes`;
  setCover(t.cover ?? `/api/tracks/${t.id}/cover`);
  if (!t.episode) loadLyrics(lyricsUrl(t));
  if ("mediaSession" in navigator) navigator.mediaSession.metadata = new MediaMetadata({ title: t.title ?? "", artist: t.artist ?? "", album: t.album ?? "" });
  if (!linked) api("/queue", { method: "PUT", body: { track_ids: state.queue.map((x) => x.id), current: i } }).catch(() => {});
  if (["queue", "tracks", "playlist"].includes(state.view)) highlightPlaying();
}
// ---- lyrics (the song's own file / .lrc next to it; optionally LRCLIB) ----
const lyricsUrl = (t) => (t?.src ? t.src.replace(/\/stream$/, "/lyrics") : t ? `/api/tracks/${t.id}/lyrics` : null);
let lyrics = null, lyricsFor = null, lyricLine = -1;
async function loadLyrics(url, online = false) {
  lyricsFor = url; lyrics = null; lyricLine = -1;
  if ($("#lyrics").hidden || !url) return;
  const body = $("#lyrics-body");
  body.replaceChildren(el("p", { class: "hint" }, online ? "Searching LRCLIB…" : "Loading…"));
  try { lyrics = await fetch(url + (online ? "?online=true" : ""), { credentials: "same-origin" })
    .then((r) => (r.ok ? r.json() : null)); } catch { lyrics = null; }
  if (lyricsFor !== url) return;
  if (!lyrics) {
    const parts = [el("p", { class: "hint" }, online ? "LRCLIB doesn't have lyrics for this song either."
      : "No lyrics for this song. Add them to the file's tags, or put a .lrc file with the same name next to it.")];
    if (state.features.lyrics_online) parts.push(el("button", { onclick: () => loadLyrics(url, true) }, "🔎 Search LRCLIB again"));
    else parts.push(el("p", { class: "hint" }, "Or turn on “Lyrics from LRCLIB” in Settings to fetch them online."),
                    el("button", { onclick: () => { $("#search").value = ""; show("settings"); } }, "Open Settings"));
    return body.replaceChildren(...parts);
  }
  if (lyrics.synced) {
    body.replaceChildren(...lyrics.synced.map((l, i) => el("p", { class: "lyric", "data-i": String(i), onclick: () => { audio.currentTime = l.t; } }, l.line || "♪")));
  } else body.replaceChildren(...lyrics.plain.split("\n").map((l) => el("p", {}, l)));
}
audio.addEventListener("timeupdate", () => {
  if (!lyrics?.synced || $("#lyrics").hidden) return;
  const t = audio.currentTime + 0.2;
  let i = -1;
  for (let k = 0; k < lyrics.synced.length && lyrics.synced[k].t <= t; k++) i = k;
  if (i === lyricLine) return;
  lyricLine = i;
  $("#lyrics-body").querySelectorAll(".lyric.on").forEach((e) => e.classList.remove("on"));
  const cur = $("#lyrics-body").querySelector(`.lyric[data-i="${i}"]`);
  if (cur) { cur.classList.add("on"); cur.scrollIntoView({ block: "center", behavior: "smooth" }); }
});
$("#lyrics-btn").addEventListener("click", () => {
  const box = $("#lyrics"); box.hidden = !box.hidden;
  const id = state.queue[state.current]?.id;
  if (!box.hidden && id) loadLyrics(lyricsUrl(state.queue[state.current]));
  else if (!box.hidden) $("#lyrics-body").replaceChildren(el("p", { class: "hint" }, "Play a song to see its lyrics."));
});
$("#lyrics-close").addEventListener("click", () => { $("#lyrics").hidden = true; });

function highlightPlaying() {
  const id = state.queue[state.current]?.id;
  document.querySelectorAll("tr.track").forEach((tr, i) => tr.classList.toggle("playing", state.list[i]?.id === id));
}
// ---- shuffle & repeat (this browser; remembered) ----
let shuffleOn = localStorage.getItem("shuffle") === "1";
let repeatMode = localStorage.getItem("repeat") || "off";   // off | all (whole queue) | one (this song)
function renderModes() {
  const sh = $("#shuffle"), rp = $("#repeat");
  sh.classList.toggle("on", shuffleOn); sh.title = T(shuffleOn ? "Shuffle: on" : "Shuffle: off");
  rp.classList.toggle("on", repeatMode !== "off");
  rp.textContent = repeatMode === "one" ? "🔂" : "🔁";
  rp.title = T(repeatMode === "all" ? "Repeat: whole queue" : repeatMode === "one" ? "Repeat: this song" : "Repeat: off");
}
async function setShuffle(on) {
  shuffleOn = on; localStorage.setItem("shuffle", on ? "1" : "0"); renderModes();
  const ids = state.queue.map((t) => t.id);
  if (ids.length < 2) return;
  const cur = ids[state.current];
  let order, current;
  if (on) {
    state.unshuffled = ids;
    order = [cur, ...shuffled(ids.filter((_, i) => i !== state.current))]; current = 0;
  } else {
    // Back to the order you started with (songs added meanwhile stay, at the end).
    const orig = (state.unshuffled ?? ids).filter((id) => ids.includes(id));
    order = [...orig, ...ids.filter((id) => !orig.includes(id))];
    current = Math.max(0, order.indexOf(cur));
    state.unshuffled = null;
  }
  const q = await api("/queue", { method: "PUT", body: { track_ids: order, current } });
  state.queue = q.tracks; state.current = q.current;
  if (state.view === "queue") show("queue");
}
$("#shuffle").addEventListener("click", () => setShuffle(!shuffleOn).catch((e) => alert(e.message)));
$("#repeat").addEventListener("click", () => {
  repeatMode = repeatMode === "off" ? "all" : repeatMode === "all" ? "one" : "off";
  localStorage.setItem("repeat", repeatMode); renderModes();
});
renderModes();

const next = () => {
  if (state.current + 1 < state.queue.length) return playIndex(state.current + 1);
  if (repeatMode === "all" && state.queue.length) return playIndex(0);   // the whole queue again
};
const prev = () => audio.currentTime > 3 ? (audio.currentTime = 0) : playIndex(Math.max(0, state.current - 1));
function togglePlay() {
  if (!audio.src) return playIndex(state.current);
  audio.paused ? audio.play() : audio.pause();
}

$("#play").addEventListener("click", () => live.target ? sendCmd("toggle") : togglePlay());
$("#next").addEventListener("click", () => live.target ? sendCmd("next") : next());
$("#prev").addEventListener("click", () => live.target ? sendCmd("prev") : prev());
audio.addEventListener("ended", () => (repeatMode === "one" ? playIndex(state.current) : next()));
// Metadata → Length: a stop time ends the song early (same as reaching the end of the file).
audio.addEventListener("timeupdate", () => {
  const t = state.queue[state.current];
  if (t?.stop_time && !audio.paused && audio.currentTime >= t.stop_time && !t.src) {
    audio.pause(); audio.dispatchEvent(new Event("ended"));
  }
});
audio.addEventListener("play", () => ($("#play").textContent = T("⏸")));
audio.addEventListener("pause", () => ($("#play").textContent = T("▶")));
audio.addEventListener("timeupdate", () => {
  if (live.target) return;  // the progress bar shows the remote player instead
  $("#time-cur").textContent = fmtTime(audio.currentTime) || "0:00";
  $("#time-total").textContent = fmtTime(audio.duration) || "0:00";
  if (audio.duration) $("#progress").value = (audio.currentTime / audio.duration) * 1000;
});
$("#progress").addEventListener("input", (e) => {
  if (live.target) {
    const st = remoteState();
    if (st?.duration) sendCmd("seek", { position: (e.target.value / 1000) * st.duration });
    return;
  }
  if (audio.duration) audio.currentTime = (e.target.value / 1000) * audio.duration;
});
$("#volume").addEventListener("input", (e) => {
  if (live.target) return sendCmd("volume", { volume: Number(e.target.value) });
  setUserVolume(e.target.value);
});
if ("mediaSession" in navigator) {
  navigator.mediaSession.setActionHandler("nexttrack", next);
  navigator.mediaSession.setActionHandler("previoustrack", prev);
}
document.addEventListener("keydown", (e) => {
  if (e.target.matches("input, textarea")) return;
  if (e.code === "Space") { e.preventDefault(); live.target ? sendCmd("toggle") : togglePlay(); }
  if (e.key === "/" && !$("#search").hidden) { e.preventDefault(); $("#search").focus(); }
  // Volume: ⌘/Ctrl + ↑/↓ (like iTunes), or + / −. Works for the device you're controlling too.
  const up = (e.metaKey || e.ctrlKey) && e.key === "ArrowUp" || e.key === "+" || e.key === "=";
  const down = (e.metaKey || e.ctrlKey) && e.key === "ArrowDown" || e.key === "-";
  if (up || down) { e.preventDefault(); stepVolume(up ? 0.05 : -0.05); }
  if ((e.metaKey || e.ctrlKey) && e.key === "ArrowRight") { e.preventDefault(); live.target ? sendCmd("next") : next(); }
  if ((e.metaKey || e.ctrlKey) && e.key === "ArrowLeft") { e.preventDefault(); live.target ? sendCmd("prev") : prev(); }
});
let toastTimer;
function toast(text) {
  let t = $("#toast");
  if (!t) { t = el("div", { id: "toast", role: "status" }); document.body.append(t); }
  t.textContent = text; t.hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { t.hidden = true; }, 1200);
}
function stepVolume(d) {
  const v = Math.max(0, Math.min(1, Number($("#volume").value) + d));
  $("#volume").value = v;
  if (live.target) sendCmd("volume", { volume: v }); else setUserVolume(v);
  toast(T(`Volume ${Math.round(v * 100)} %`));
}

// ---------- misc ----------
// "Tools" group: remember open/closed; open it when one of its views is shown.
$("#tools").open = localStorage.getItem("tools-open") === "1";
$("#tools").addEventListener("toggle", () => localStorage.setItem("tools-open", $("#tools").open ? "1" : "0"));
$("#nav-settings").addEventListener("click", () => { $("#search").value = ""; show("settings"); });
document.querySelectorAll("#sidebar nav button[data-view]").forEach((b) =>
  b.addEventListener("click", () => { $("#search").value = ""; show(b.dataset.view); }));
let searchTimer;
// One search for everything: typing anywhere shows artists, albums, genres, playlists and songs together.
let lastView = { view: "tracks", arg: null };
$("#search").addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    const q = $("#search").value.trim();
    if (q) { if (state.view !== "search") lastView = { view: state.view, arg: state.viewArg }; show("search", q); }
    else if (state.view === "search") show(lastView.view, lastView.arg);
  }, 180);
});
$("#scan").addEventListener("click", async (e) => {
  e.target.disabled = true; e.target.textContent = T("Scanning…");
  try {
    const r = await api("/library/scan", { method: "POST" });
    e.target.textContent = T(`+${r.added} ~${r.updated} −${r.removed}`) + (r.errors ? ` (${r.errors} unreadable)` : "");
    await loadStats(); show(state.view, state.viewArg);
  } catch (err) { e.target.textContent = T("Scan failed"); console.error(err); }
  setTimeout(() => { e.target.disabled = false; e.target.textContent = T("Rescan library"); }, 3000);
});
async function loadStats() {
  const s = await api("/library/stats");
  $("#stats").textContent = T(`${s.tracks} tracks · ${s.artists} artists · ${s.albums} albums`);
  if (!s.library_paths.length) $("#stats").textContent = T("No music folder configured — see README.");
}

// ---------- ratings & favourites ----------
async function rate(t, body) {
  const r = await api(`/tracks/${t.id}/rating`, { method: "PUT", body });
  t.rating = r.rating; t.loved = r.loved;
  for (const q of state.queue) if (q.id === t.id) { q.rating = r.rating; q.loved = r.loved; }
  updateLove();
  return r;
}
function loveButton(t) {
  const b = el("button", { class: "love" + (t.loved ? " on" : ""), title: t.loved ? "Remove from favourites" : "Add to favourites" }, t.loved ? "❤" : "♡");
  b.addEventListener("click", async (e) => {
    e.stopPropagation();
    await rate(t, { loved: !t.loved });
    b.textContent = t.loved ? "❤" : "♡"; b.classList.toggle("on", !!t.loved);
  });
  return b;
}
function stars(t) {
  const wrap = el("span", { class: "stars", title: "Rating (click the same star again to clear)" });
  const paint = (n) => [...wrap.children].forEach((s, k) => { s.textContent = k < n ? "★" : "☆"; s.classList.toggle("on", k < n); });
  for (let k = 1; k <= 5; k++) {
    const st = el("button", {}, "☆");
    st.addEventListener("click", async (e) => { e.stopPropagation(); await rate(t, { rating: t.rating === k ? 0 : k }); paint(t.rating); });
    st.addEventListener("mouseenter", () => paint(k));
    wrap.append(st);
  }
  wrap.addEventListener("mouseleave", () => paint(t.rating ?? 0));
  paint(t.rating ?? 0);
  return wrap;
}
function updateLove() {
  const t = state.queue[state.current], b = $("#np-love");
  b.hidden = !t || !!t.src;
  if (t) { b.textContent = t.loved ? "❤" : "♡"; b.classList.toggle("on", !!t.loved); }
}
$("#np-love").addEventListener("click", async () => {
  const t = state.queue[state.current];
  if (t && !t.src) { await rate(t, { loved: !t.loved }); if (state.view === "favourites") show("favourites"); }
});

// ---------- offline radio ----------
async function playRadio(fetchMix) {
  const r = await fetchMix();
  if (!r.tracks.length) return alert("Nothing similar found in your library.");
  await setQueue(r.tracks.map((t) => t.id), 0, true);
  state.radio = { title: r.title, fetch: fetchMix };
}
function radioButton(label, fetchMix) {
  return el("button", { title: "A mix of similar songs from your own library (no internet)", onclick: () => playRadio(fetchMix) }, "📻 " + label);
}
// Endless radio: when the last songs of a radio queue are playing, add more similar ones.
audio.addEventListener("ended", async () => {
  if (!state.radio || state.current < state.queue.length - 2) return;
  const seed = state.queue[state.queue.length - 1];
  try {
    const more = await api(`/radio?track_id=${seed.id}&limit=25&exclude=${state.queue.slice(-200).map((t) => t.id).join(",")}`);
    const ids = more.tracks.map((t) => t.id).filter((id) => id !== seed.id);
    if (ids.length) {
      const q = await api("/queue", { method: "PUT", body: { track_ids: [...state.queue.map((t) => t.id), ...ids], current: state.current } });
      state.queue = q.tracks;
    }
  } catch {}
});

// ---------- selection: bulk actions ----------
function selectionBar(opts) {
  const bar = $("#selbar"), n = state.selected.size;
  if (!bar) return;
  bar.hidden = !n;
  if (!n) return bar.replaceChildren();
  const ids = () => [...state.selected];
  const rateAll = (body) => async () => { await api("/ratings", { method: "POST", body: { track_ids: ids(), ...body } }); show(state.view, state.viewArg); };
  bar.replaceChildren(el("strong", {}, `${n} selected`),
    el("button", { onclick: () => setQueue([...state.queue.map((t) => t.id), ...ids()], state.current) }, "Add to queue"),
    el("button", { onclick: rateAll({ loved: true }) }, "❤ Favourite"),
    el("select", { onchange: (e) => { if (e.target.value !== "") rateAll({ rating: Number(e.target.value) })(); } },
      el("option", { value: "" }, "Rate…"), ...[5, 4, 3, 2, 1].map((k) => el("option", { value: k }, "★".repeat(k))), el("option", { value: 0 }, "No rating")),
    ...(state.playlists.length ? [el("select", { onchange: async (e) => {
      if (!e.target.value) return;
      await api(`/playlists/${e.target.value}/tracks`, { method: "POST", body: { track_ids: ids() } }); loadPlaylists(); e.target.value = "";
    } }, el("option", { value: "" }, "Add to playlist…"), ...state.playlists.map((p) => el("option", { value: p.id }, p.name)))] : []),
    el("button", { onclick: () => needTagging() && openBulkEdit(ids()) }, "ℹ Metadata…"),
    el("button", { onclick: () => openRename(ids()) }, "Rename files…"),
    el("button", { class: "small", onclick: () => show(state.view, state.viewArg) }, "✕"));
  void opts;
}

function dialog(title, ...body) {
  const card = $("#tagger-card");
  card.replaceChildren(el("h3", {}, title), ...body);
  $("#tagger").hidden = false;
  return () => { $("#tagger").hidden = true; card.replaceChildren(); };
}

function openBulkEdit(ids) {
  const FIELDS = [["artist", "Artist"], ["albumartist", "Album artist"], ["album", "Album"], ["genre", "Genre"], ["date", "Year"]];
  const inputs = {};
  const msg = el("p", { class: "hint" }, "Only the fields you tick are changed. Everything can be undone in Tools → Bulk changes & undo.");
  const rows = FIELDS.map(([f, label]) => {
    const tick = el("input", { type: "checkbox" }), input = el("input", { placeholder: label });
    input.addEventListener("input", () => { tick.checked = true; });
    inputs[f] = [tick, input];
    return el("label", { class: "toggle-line" }, tick, el("span", {}, label), input);
  });
  const close = dialog(`Metadata of ${ids.length} songs`, msg, ...rows,
    el("div", { class: "row" },
      el("button", { class: "primary", onclick: async () => {
        const values = Object.fromEntries(Object.entries(inputs).filter(([, [t]]) => t.checked).map(([f, [, i]]) => [f, i.value.trim() || null]));
        if (!Object.keys(values).length) { msg.textContent = T("Tick at least one field."); return; }
        msg.textContent = T("Writing tags…");
        try {
          const r = await api("/tagging/bulk", { method: "POST", body: { track_ids: ids, values } });
          close(); alert(`${r.changed} songs changed${r.failed ? `, ${r.failed} failed (${r.errors[0]?.error ?? ""})` : ""}.`);
          show(state.view, state.viewArg);
        } catch (e) { msg.className = "error"; msg.textContent = e.message; }
      } }, "Apply"),
      el("button", { onclick: () => close() }, "Cancel")));
}

function openRename(ids) {
  const pattern = el("input", { value: localStorage.getItem("rename-pattern") ?? "{albumartist}/{album}/{track:02} {title}" });
  const list = el("div", { class: "import-list" }), msg = el("p", { class: "hint" });
  const apply = el("button", { class: "primary", disabled: "" }, "Rename");
  const preview = async () => {
    apply.disabled = true;
    try {
      const r = await api("/library/rename/preview", { method: "POST", body: { track_ids: ids, pattern: pattern.value } });
      msg.className = "hint"; msg.textContent = T(`${r.ok} of ${r.total} files will be renamed.`);
      list.replaceChildren(...r.items.slice(0, 200).map((i) => el("div", { class: "imp" + (i.status === "ok" ? "" : " miss") },
        el("small", {}, i.old_rel ?? i.old), el("span", {}, i.status === "ok" ? "→ " + i.new_rel : `(${i.status})`))));
      apply.disabled = !r.ok;
    } catch (e) { msg.className = "error"; msg.textContent = e.message; list.replaceChildren(); }
  };
  let timer; pattern.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(preview, 300); });
  apply.addEventListener("click", async () => {
    apply.disabled = true; localStorage.setItem("rename-pattern", pattern.value);
    const r = await api("/library/rename", { method: "POST", body: { track_ids: ids, pattern: pattern.value } });
    close(); alert(`${r.moved} files renamed${r.errors.length ? `, ${r.errors.length} failed` : ""}. Undo in Tools → Bulk changes & undo.`);
    show(state.view, state.viewArg);
  });
  const close = dialog(`Rename ${ids.length} files from their tags`,
    el("p", { class: "hint" }, "Fields: {albumartist} {artist} {album} {title} {track} {track:02} {disc} {year} {genre}. “/” makes folders. Files stay inside their music folder, nothing is overwritten, .lrc lyrics move along."),
    pattern, msg, list, el("div", { class: "row" }, apply, el("button", { onclick: () => close() }, "Cancel")));
  preview();
}

async function showChanges() {
  $("#view-title").textContent = T("Bulk changes & undo");
  const renames = await api("/library/renames");
  const tags = state.features.tagging ? await api("/tagging/batches") : [];
  const when = (ts) => new Date(ts * 1000).toLocaleString();
  if (renames.length || tags.length) $("#actions").append(el("button", { onclick: async () => {
    if (!confirm(T("Clear this list? Files and tags stay as they are, but these changes can no longer be undone."))) return;
    await api("/library/renames/clear", { method: "POST" });
    if (state.features.tagging) await api("/tagging/history/clear", { method: "POST", body: { batches_only: true } });
    showChanges();
  } }, "Clear list"));
  $("#content").replaceChildren(el("div", { class: "insights" },
    el("section", { class: "card-sec" }, el("h4", {}, "Tag changes on many songs"),
      !state.features.tagging ? el("p", { class: "hint" }, "Turn on Tagging in Settings → Features to edit tags.") :
      tags.length ? el("ul", { class: "health" }, ...tags.map((b) => el("li", {},
        `${when(b.at)} · ${b.songs} songs · ${Object.entries(b.sample).map(([k, v]) => `${k} → ${v ?? "(empty)"}`).join(", ")}  `,
        b.reverted >= b.songs ? el("small", { class: "hint" }, "undone") : el("button", { class: "small", onclick: async () => {
          const r = await api(`/tagging/batches/${b.batch}/revert`, { method: "POST", body: { force: false } });
          alert(`${r.reverted} songs restored${r.errors.length ? `; ${r.errors.length} changed since (use Tag history to force)` : ""}.`); showChanges();
        } }, "Undo")))) : el("p", { class: "hint" }, "None yet. Select songs (tick boxes) → Metadata…")),
    el("section", { class: "card-sec" }, el("h4", {}, "File renames"),
      renames.length ? el("ul", { class: "health" }, ...renames.map((b) => el("li", {}, `${when(b.at)} · ${b.files} files  `,
        b.undone >= b.files ? el("small", { class: "hint" }, "undone") : el("button", { class: "small", onclick: async () => {
          const r = await api(`/library/renames/${b.batch}/undo`, { method: "POST" });
          alert(`${r.restored} files moved back${r.errors.length ? `; ${r.errors.length} couldn't` : ""}.`); showChanges();
        } }, "Undo")))) : el("p", { class: "hint" }, "None yet. Select songs → Rename files…"))));
}

// ---------- library health extras ----------
function brokenBox() {
  const box = el("div");
  api("/library/broken").then((list) => {
    if (!list.length) return;
    box.append(el("details", {}, el("summary", {}, `Files that can't be read: ${list.length}`),
      el("p", { class: "hint" }, "Damaged or not really audio. They're skipped; repair or delete them yourself (NoTrackTunes never deletes files on its own)."),
      el("ul", { class: "health" }, ...list.map((f) => el("li", {}, f.path, el("small", { class: "hint" }, "  " + f.error))))));
  }).catch(() => {});
  return box;
}
async function findCovers(albums) {
  if (!state.features.covers_online) {
    if (confirm(T("Finding covers needs the feature “Find missing covers online” (it sends album and artist names to musicbrainz.org and coverartarchive.org). Open Settings → Features to turn it on?")))
      { localStorage.setItem("settings-tab", "features"); show("settings"); }
    return;
  }
  const close = dialog("Find missing covers", el("p", { class: "hint" }, "Looking up albums on MusicBrainz (about one per second). You can keep listening meanwhile."),
    el("p", { id: "cover-progress" }), el("ul", { id: "cover-results", class: "health clean-list" }));
  await api("/library/covers/find", { method: "POST", body: albums ? { albums } : {} });
  const icon = (st) => st === "saved" ? "✅" : st.startsWith("error") ? "⚠️" : st.startsWith("already") ? "•" : "✖";
  const poll = setInterval(async () => {
    const s = await api("/library/covers");
    const p = $("#cover-progress"), ul = $("#cover-results");
    if (!p) return clearInterval(poll);
    p.textContent = T(`${s.done} of ${s.total} albums checked · ${s.saved} covers saved`);
    ul.replaceChildren(...[...(s.results || [])].reverse().slice(0, 200).map((r) =>
      el("li", {}, `${icon(r.status)} ${r.album}${r.artist ? " — " + r.artist : ""}: `, el("span", { class: "hint" }, T(r.status)))));
    if (!s.running) {
      clearInterval(poll);
      if (s.saved) bumpCovers();
      if (!s.total) p.textContent = T(albums ? "This album already has a cover (in a song or as an image in its folder)." : "All albums already have a cover.");
      else if (s.saved < s.total) p.append(el("br"), el("span", { class: "hint" }, "Not found? Check the album and artist name (Metadata), or use “Choose cover image…” on the album page."));
      p.append(el("br"), el("button", { onclick: () => { close(); show(state.view, state.viewArg); } }, "Done"));
    }
  }, 1500);
}

// ---------- audiobooks: resume + chapters ----------
const LONG = 20 * 60;   // songs this long remember their position (audiobooks, mixes)
let resumeSaved = 0;
function saveResume() {
  const t = state.queue[state.current];
  if (!t || !audio.src || !audio.currentTime) return;
  if (t.episode) return api(`/podcasts/episodes/${t.episode}/position`, { method: "PUT", body: { position: audio.currentTime } }).catch(() => {});
  if (!t.src && (t.duration ?? 0) >= LONG) {
    api(`/tracks/${t.id}/resume`, { method: "PUT", body: { position: audio.currentTime } }).catch(() => {});
    $("#nav-continue").hidden = false;
  }
}
audio.addEventListener("timeupdate", () => { if (Date.now() - resumeSaved > 15000) { resumeSaved = Date.now(); saveResume(); } });
audio.addEventListener("pause", saveResume);
addEventListener("pagehide", saveResume);
let chapters = [];
async function loadChapters(t) {
  chapters = []; $("#chapters-btn").hidden = true;
  if (t.src || (t.duration ?? 0) < LONG) return;
  try { chapters = await api(`/tracks/${t.id}/chapters`); } catch { chapters = []; }
  $("#chapters-btn").hidden = chapters.length < 2;
}
$("#chapters-btn").addEventListener("click", (ev) => {
  ev.stopPropagation(); document.querySelector(".menu")?.remove();
  const cur = chapters.findLastIndex((c) => c.start <= audio.currentTime + 0.5);
  const menu = el("div", { class: "menu scroll" }, ...chapters.map((c, i) => el("button", { class: i === cur ? "sel" : "",
    onclick: () => { audio.currentTime = c.start; menu.remove(); } }, c.title, el("small", {}, fmtTime(c.start)))));
  menu.style.right = "12px"; if (MUSIC_LOOK) menu.style.top = "80px"; else menu.style.bottom = "80px";
  document.body.append(menu);
  setTimeout(() => document.addEventListener("click", () => menu.remove(), { once: true }));
});

// ---------- sleep timer ----------
const sleepT = { until: null, endOfSong: false, timer: null, fade: null };
function cancelSleep() {
  clearTimeout(sleepT.timer); clearInterval(sleepT.fade);
  Object.assign(sleepT, { until: null, endOfSong: false, timer: null, fade: null });
  applyVolume(); $("#sleep-btn").textContent = T("🌙"); $("#sleep-btn").classList.remove("on");
}
function setSleep(minutes) {
  cancelSleep();
  if (minutes === "song") { sleepT.endOfSong = true; $("#sleep-btn").textContent = T("🌙 song"); $("#sleep-btn").classList.add("on"); return; }
  sleepT.until = Date.now() + minutes * 60000;
  $("#sleep-btn").classList.add("on");
  const tick = () => {
    const left = sleepT.until - Date.now();
    if (left <= 0) { audio.pause(); cancelSleep(); return; }
    $("#sleep-btn").textContent = T(`🌙 ${Math.ceil(left / 60000)}′`);
    if (left < 30000) setOutVolume(userVolume * rgFactor * (left / 30000));   // fade out over the last 30 s
    sleepT.timer = setTimeout(tick, left < 30000 ? 250 : 5000);
  };
  tick();
}
audio.addEventListener("ended", () => { if (sleepT.endOfSong) { cancelSleep(); setTimeout(() => audio.pause(), 0); } }, true);
$("#sleep-btn").addEventListener("click", (ev) => {
  ev.stopPropagation(); document.querySelector(".menu")?.remove();
  const item = (label, fn) => el("button", { onclick: () => { menu.remove(); fn(); } }, label);
  const menu = el("div", { class: "menu" }, el("small", {}, "Stop playing…"),
    ...[15, 30, 45, 60, 90].map((m) => item(`in ${m} minutes`, () => setSleep(m))),
    item("at the end of this song", () => setSleep("song")),
    ...(sleepT.until || sleepT.endOfSong ? [item("Turn off the timer", cancelSleep)] : []));
  const r = ev.target.getBoundingClientRect();
  menu.style.left = Math.min(r.left, innerWidth - 220) + "px"; placeAbovePlayer(menu, r);
  document.body.append(menu);
  setTimeout(() => document.addEventListener("click", () => menu.remove(), { once: true }));
});

// ---------- podcasts ----------
async function showPodcasts(arg) {
  $("#view-title").textContent = T("Podcasts");
  const content = $("#content"), actions = $("#actions");
  const url = el("input", { type: "url", placeholder: "Feed link, e.g. https://example.com/podcast.rss" });
  const msg = el("span", { class: "hint" });
  const opml = el("input", { type: "file", accept: ".opml,.xml", hidden: "" });
  opml.addEventListener("change", async () => {
    if (!opml.files[0]) return;
    msg.textContent = T("Importing…");
    try { const r = await api("/podcasts", { method: "POST", body: { opml: await opml.files[0].text() } });
      msg.textContent = `${r.added} added${r.failed.length ? `, ${r.failed.length} failed` : ""}`; showPodcasts(); }
    catch (e) { msg.textContent = e.message; }
  });
  actions.append(url, el("button", { class: "primary", onclick: async () => {
    if (!url.value.trim()) return;
    msg.textContent = T("Fetching the feed…");
    try { const p = await api("/podcasts", { method: "POST", body: { url: url.value.trim() } }); showPodcasts({ podcast: p.id }); }
    catch (e) { msg.textContent = e.message; }
  } }, "Subscribe"), el("button", { onclick: () => opml.click() }, "Import OPML"), opml, msg);
  const pods = await api("/podcasts");
  const pid = arg?.podcast ?? null;
  const p = pods.find((x) => x.id === pid);
  const eps = await api(`/podcasts/episodes?limit=200${pid ? `&podcast_id=${pid}` : ""}`);
  const side = el("nav", { class: "pod-list" },
    el("button", { class: pid ? "" : "active", onclick: () => showPodcasts() }, "All new episodes"),
    ...pods.map((x) => el("button", { class: x.id === pid ? "active" : "", onclick: () => showPodcasts({ podcast: x.id }) },
      x.title ?? x.url, el("small", {}, x.error ? "⚠ " + x.error : `${x.unplayed} unplayed`))));
  const playEp = (e) => {
    state.queue = [{ id: -e.id, episode: e.id, title: e.title, artist: e.podcast, album: "", duration: e.duration, position: e.position,
                     src: `/api/podcasts/episodes/${e.id}/stream`, cover: null }];
    state.radio = null; playIndex(0);
  };
  const rows = eps.map((e) => el("div", { class: "episode" + (e.played ? " played" : "") },
    el("div", {}, el("strong", {}, e.title ?? "Episode"), el("small", {}, [!pid && e.podcast, e.published && new Date(e.published * 1000).toLocaleDateString(),
      e.duration && fmtTime(e.duration), e.position > 0 && !e.played && `⏯ ${fmtTime(e.position)}`, e.played && "✓ played"].filter(Boolean).join(" · ")),
      e.description ? el("details", {}, el("summary", {}, "About"), el("p", { class: "hint" }, e.description)) : ""),
    el("div", { class: "row" },
      e.downloaded ? el("button", { onclick: () => playEp(e) }, "▶ Play")
        : e.status === "downloading" ? el("small", { class: "hint" }, "downloading…")
        : el("button", { onclick: async () => { await api(`/podcasts/episodes/${e.id}/download`, { method: "POST" }); setTimeout(() => showPodcasts(arg), 1500); } }, "⬇ Download"),
      e.status?.startsWith("failed") ? el("small", { class: "error" }, e.status) : "",
      el("button", { class: "small", title: e.played ? "Mark as not played" : "Mark as played", onclick: async () => {
        await api(`/podcasts/episodes/${e.id}/position`, { method: "PUT", body: { position: 0, played: !e.played } }); showPodcasts(arg); } }, e.played ? "↺" : "✓"),
      e.downloaded ? el("button", { class: "small", title: "Delete the downloaded file", onclick: async () => {
        await api(`/podcasts/episodes/${e.id}/file`, { method: "DELETE" }); showPodcasts(arg); } }, "🗑") : "")));
  const head = p ? el("div", { class: "row" }, el("h3", {}, p.title ?? p.url),
    el("label", { class: "toggle-line" }, (() => { const b = el("input", { type: "checkbox", ...(p.auto_download ? { checked: "" } : {}) });
      b.addEventListener("change", () => api(`/podcasts/${p.id}/auto`, { method: "PUT", body: { auto_download: b.checked } })); return b; })(),
      el("span", {}, "Download new episodes automatically")),
    el("button", { onclick: async () => { msg.textContent = T("Checking…"); try { await api(`/podcasts/${p.id}/refresh`, { method: "POST" }); } catch (e) { msg.textContent = e.message; } showPodcasts(arg); } }, "↻ Check now"),
    el("button", { onclick: async () => { if (confirm(`Unsubscribe from “${p.title}”? Downloaded episodes are deleted.`)) { await api(`/podcasts/${p.id}`, { method: "DELETE" }); showPodcasts(); } } }, "Unsubscribe")) : "";
  content.replaceChildren(el("div", { class: "podcasts" }, side, el("div", {}, head,
    pods.length ? (rows.length ? el("div", {}, ...rows) : el("p", { class: "empty" }, "No episodes.")) :
      el("p", { class: "empty" }, "No podcasts yet. Paste a podcast's feed (RSS) link above, or import an OPML file exported from your current podcast app. Feeds are checked every 6 hours."))));
}

applySidebar();
$("#sidebar").addEventListener("contextmenu", (e) => {
  if (e.target.closest("#playlists, #smartlists, #linkedlist")) return;   // those have their own menus
  e.preventDefault(); document.querySelector(".menu")?.remove();
  const menu = el("div", { class: "menu" }, el("button", { onclick: async () => {
    menu.remove(); localStorage.setItem("settings-tab", "general"); await show("settings");
    $("#sidebar-edit")?.scrollIntoView({ behavior: "smooth" });
  } }, "Customize sidebar…"));
  menu.style.left = e.clientX + "px"; menu.style.top = e.clientY + "px";
  document.body.append(menu);
  setTimeout(() => document.addEventListener("click", () => menu.remove(), { once: true }));
});

async function boot() {
  const status = await fetch("/api/status").then((r) => r.json());
  setUserVolume(localStorage.getItem("volume") ?? 1);
  $("#volume").value = userVolume;
  try {
    await loadStats();
  } catch (e) { if (e.message === "auth") return; throw e; }
  // The sidebar's lists first (and in parallel): a long queue shouldn't hold them up.
  const sidebarLoaded = Promise.all([loadPlaylists(), loadSmart(), loadLinked()]).catch(() => {});
  const q = await api("/queue");
  state.queue = q.tracks; state.current = q.current;
  const t = state.queue[state.current];
  if (t) { $("#np-title").textContent = t.title ?? ""; $("#np-artist").textContent = t.artist ?? ""; }
  offerResume(q.position);
  if (!EMBEDDED) connectLive();
  state.features = await api("/features");
  $("#nav-downloads").hidden = !state.features.downloads;
  $("#nav-taghistory").hidden = !state.features.tagging;
  $("#nav-recs").hidden = !state.features.recommendations;
  $("#nav-sync").hidden = !state.features.sync;
  $("#nav-podcasts").hidden = !state.features.podcasts;
  api("/resume").then((r) => { $("#nav-continue").hidden = !r.length; }).catch(() => {});
  if (state.features.scrobbling) { loadScrobbleStatus(); setInterval(loadScrobbleStatus, 60000); }
  const LOCAL = ["watch_folders", "sonos", "multiroom", "uploads", "sync"];
  const external = Object.entries(state.features).filter(([k, on]) => on && !LOCAL.includes(k)).map(([k]) => k);
  $("#privacy").textContent = T(external.length
    ? `🌐 External features on: ${external.join(", ")}`
    : "🔒 Offline mode: no external connections");
  await sidebarLoaded;
  const stats = await api("/library/stats");
  if (!stats.library_paths.length) {
    try { await api("/settings"); return showSettings("👋 Welcome! Choose your music folder to get started, then click “Save & apply”."); } catch {}
  }
  // The phone app opens single pages directly: /?view=cleanup
  const first = new URLSearchParams(location.search).get("view");
  show(["settings", "cleanup", "changes", "recs", "sync", "trash"].includes(first) ? first : "tracks");
  void status;
}
boot();
