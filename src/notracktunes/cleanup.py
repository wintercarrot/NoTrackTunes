"""Library cleanup: one pass over the whole library, previewed first, applied in the background.

Steps (each can be switched off, every item can be skipped):
  junk        .DS_Store, Thumbs.db, desktop.ini, AppleDouble "._" files, unfinished downloads → trash
  broken      files that aren't readable audio → trash
  duplicates  the same song several times (also across formats): the best copy stays (lossless, then
              bitrate, then tags); playlists, queue, play counts and ratings move over to it → trash
  playlists   every playlist file in the library (m3u/m3u8/pls/wpl/zpl/asx/xspf, iTunes Library.xml) is
              read, matched to songs, and playlists that are the same (same name, or mostly the same songs)
              are merged into one NoTrackTunes playlist without repeats. Optionally written back as clean
              .m3u8 files into a "Playlists" folder, the old files → trash
  tags        local fixes only: album artist for albums that lack it, track numbers / artist + title from
              file names of untagged files, stray spaces
  music_app   (not a step) an iTunes / Music.app library is recognised; while the user still uses it,
              everything that moves or trashes songs is switched off (Music.app would lose them)
  itunes_covers  covers from Music.app's artwork cache (.itc) → cover.jpg (needs a Library.xml export)
  kinds       non-music to their own top folders: Ringtones, Videos, Books & comics, Apps, Protected (DRM)
  organize    files → <Album artist>/<Album>/<Disc-><Track> <Title>.ext (lyrics + folder covers move along);
              compilations → Compilations/<Album>, audiobooks → Audiobooks/<Author>/<Book>
  empty       empty folders (or ones with only junk in them) are removed
  covers      albums without a cover → the cover finder (only with the "covers online" feature)

Nothing is deleted: removed files go to the restorable trash (Duplicates page), renames and tag changes
can be undone (Bulk changes & undo). Everything is local; no network.
"""

from __future__ import annotations

import os
import re
import threading
import time
import uuid
from pathlib import Path

from . import itunes
from .db import Database
from .matching import guess_artist_title, norm, quality_key
from .playlist_io import (PLAYLIST_EXTENSIONS, ImportError_, Matcher, export_m3u, is_itunes, parse,
                          parse_itunes)

JUNK_NAMES = frozenset({".ds_store", "thumbs.db", "desktop.ini", "ehthumbs.db", ".directory", "albumart.ini"})
JUNK_SUFFIXES = (".tmp", ".part", ".crdownload", ".partial", ".!qb", ".download", ".ds_store")
PLAYLIST_MAX_BYTES = 5 * 1024 * 1024
TRASH_DIR = ".notracktunes-trash"
_SKIP_DIRS = {TRASH_DIR, ".stfolder", ".stversions", ".git", "@eadir", "#recycle", "$recycle.bin"}
_NUM_PREFIX = re.compile(r"^\s*(?:(\d)[-.])?(\d{1,3})(?:\s*[-._)]\s*|\s+)(.+)$")
_SPACES = re.compile(r"\s{2,}")
_COPY_SUFFIX = re.compile(r"\s*(\(\d+\)|-\s*copy|- kopie|copy|kopie|\[\d+\])\s*$", re.I)
DEFAULT_PATTERN = "{albumartist}/{album}/{track:02} {title}"
# Non-music: kind → (top folder, extensions)
KINDS = {
    "ringtones": ("Ringtones", {".m4r"}),
    "videos": ("Videos", {".mp4", ".m4v", ".mov", ".mkv", ".avi", ".wmv", ".webm"}),
    "books": ("Books & comics", {".cbz", ".cbr", ".cb7", ".epub", ".pdf", ".mobi", ".azw3", ".ibooks"}),
    "apps": ("Apps", {".ipa", ".apk", ".ipg"}),
    "drm": ("Protected (DRM)", {".m4p", ".m4v_drm", ".aax", ".aa"}),
}
# Folder names that only say what kind something is (iTunes Media's own layout): not kept below the new top folder.
_CONTAINERS = {"itunes", "itunes media", "music", "movies", "tv shows", "books", "mobile applications", "tones",
               "ringtones", "home videos", "music videos", "audiobooks", "podcasts", "media.localized", "music media",
               "downloads", "itunes music"}
_AUDIOBOOK_GENRES = {"audiobook", "audiobooks", "horbuch", "horbucher", "spokenword", "speech", "hoerbuch"}
_VARIOUS = {"variousartists", "various", "va", "compilations", "compilation", "diverse", "verschiedene",
            "verschiedeneinterpreten"}
# Steps that move or trash songs: off while Music.app still uses the folder.
MUSIC_APP_UNSAFE = ("broken", "duplicates", "kinds", "organize")


class Cleanup:
    def __init__(self, db: Database, roots: tuple[Path, ...], dedupe, renamer, tagging=None, covers=None,
                 save_playlist=None, playlists_changed=None):
        self.db = db
        self.roots = tuple(r.resolve() for r in roots)
        self.dedupe, self.renamer, self.tagging, self.covers = dedupe, renamer, tagging, covers
        self.save_playlist = save_playlist            # (name, track_ids, missing_items) -> playlist id
        self.playlists_changed = playlists_changed    # (playlist ids) -> None (sync hooks)
        self.status: dict = {"state": "idle"}
        self._plan: dict | None = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ public
    def start_scan(self, pattern: str | None = None) -> dict:
        with self._lock:
            if self.status.get("state") in ("scanning", "applying"):
                return self.public_status()
            self.status = {"state": "scanning", "progress": "Looking at all files…"}
        threading.Thread(target=self._guard, args=(self._scan, pattern or DEFAULT_PATTERN), name="cleanup-scan", daemon=True).start()
        return self.public_status()

    def start_apply(self, choices: dict) -> dict:
        with self._lock:
            if self.status.get("state") != "ready" or self._plan is None:
                raise ValueError("Scan the library first")
            self.status = {"state": "applying", "progress": "Starting…"}
        threading.Thread(target=self._guard, args=(self._apply, choices), name="cleanup-apply", daemon=True).start()
        return self.public_status()

    def public_status(self) -> dict:
        st = dict(self.status)
        if st.get("state") == "ready" and self._plan is not None:
            st["plan"] = {k: v for k, v in self._plan.items() if not k.startswith("_")}
        return st

    def _guard(self, fn, arg) -> None:
        try:
            fn(arg)
        except Exception as e:  # report, never kill the server
            self.status = {"state": "error", "error": str(e)[:300]}

    # ------------------------------------------------------------------ scan
    def _rel(self, p: Path | str) -> str:
        p = Path(p)
        for r in self.roots:
            if p.is_relative_to(r):
                return p.relative_to(r).as_posix()
        return p.name

    def _walk(self):
        for root in self.roots:
            for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
                dirnames[:] = [d for d in dirnames if d.lower() not in _SKIP_DIRS]
                yield root, Path(dirpath), dirnames, filenames

    def _scan(self, pattern: str) -> None:
        from .bulk import render
        render(pattern, {})  # validates the pattern before the long work
        plan: dict = {"pattern": pattern, "junk": [], "broken": [], "duplicates": [], "playlists": [], "tags": [],
                      "organize": [], "organize_skipped": 0, "covers": {}, "other_files": {}, "_pl": {},
                      "kinds": [], "empty": [], "itunes_covers": [], "unsafe_with_music_app": list(MUSIC_APP_UNSAFE)}
        n = 0
        playlist_files: list[Path] = []
        itc_files: list[Path] = []
        mp4s: list[Path] = []
        other: dict[str, int] = {}
        markers: dict[str, int] = {}
        music_dirs: set[str] = set()
        kind_of = {e: k for k, (_, exts) in KINDS.items() for e in exts}
        for root, d, dirnames, filenames in self._walk():
            rel_parts = d.relative_to(root).parts
            for f in filenames:
                p = d / f
                low = f.lower()
                if p.is_symlink():
                    continue
                why = itunes.is_music_app_marker(rel_parts, f)
                if why:
                    markers[why] = markers.get(why, 0) + 1
                    music_dirs.add(rel_parts[0] if rel_parts else ".")
                    if low.endswith((".itc", ".itc2")):
                        itc_files.append(p)
                    if low.endswith(".xml") and "library" in low:
                        playlist_files.append(p)
                    n += 1
                    continue      # Music.app's own files are never touched
                ext = p.suffix.lower()
                if ext == ".mp4" and not low.startswith("._"):
                    mp4s.append(p)          # audio or video: decided below, from the bitrate
                    n += 1
                    continue
                if ext in kind_of and not low.startswith("._"):
                    k = kind_of[ext]
                    top = root / KINDS[k][0]
                    if not p.is_relative_to(top):
                        parent = [x for x in rel_parts if x.lower() not in _CONTAINERS][-1:]
                        new = top.joinpath(*parent, f)
                        if not new.exists():
                            plan["kinds"].append({"id": f"k{len(plan['kinds'])}", "kind": k, "rel": self._rel(p),
                                                  "new_rel": self._rel(new), "_old": str(p), "_new": str(new), "size": _size(p)})
                    n += 1
                    continue
                if _is_junk(low):
                    plan["junk"].append({"id": f"j{len(plan['junk'])}", "rel": self._rel(p), "_path": str(p),
                                         "size": _size(p), "reason": _junk_reason(low)})
                elif p.suffix.lower() in PLAYLIST_EXTENSIONS or (low.endswith(".xml") and "library" in low):
                    playlist_files.append(p)
                elif ext == ".lrc":
                    stem = p.stem.lower()
                    has_song = any(x.lower() != low and Path(x).stem.lower() == stem for x in filenames)
                    key = ".lrc" if has_song else ".lrc (no song next to it)"
                    other[key] = other.get(key, 0) + 1
                else:
                    other[p.suffix.lower() or "(none)"] = other.get(p.suffix.lower() or "(none)", 0) + 1
                n += 1
                if n % 2000 == 0:
                    self.status["progress"] = f"Looked at {n} files…"
        from .scanner import AUDIO_EXTENSIONS
        plan["other_files"] = dict(sorted(((k, v) for k, v in other.items() if k not in AUDIO_EXTENSIONS),
                                          key=lambda kv: -kv[1])[:30])
        plan["music_app"] = {"found": bool(markers.get("library database") or markers.get("artwork cache")),
                             "markers": markers, "folders": sorted(music_dirs)[:10]}
        plan["empty"] = self._plan_empty()

        # unreadable files (from the last library scan)
        rows = self.db.execute("SELECT value FROM kv WHERE key = 'scan_errors'")
        import json
        for e in (json.loads(rows[0]["value"]) if rows else [])[:5000]:
            p = Path(e.get("path") or "")
            if p.is_file() and self._inside(p):
                plan["broken"].append({"id": f"b{len(plan['broken'])}", "rel": self._rel(p), "_path": str(p),
                                       "error": str(e.get("error") or "")[:200]})

        self.status["progress"] = "Finding duplicates…"
        loser_of: dict[int, int] = {}
        for g in self.dedupe.groups():
            keep = g["tracks"][0]
            rest = g["tracks"][1:]
            for t in rest:
                loser_of[t["id"]] = keep["id"]
            plan["duplicates"].append({"id": f"d{len(plan['duplicates'])}", "keep": _brief(keep),
                                       "remove": [_brief(t) for t in rest]})

        self.status["progress"] = f"Reading {len(playlist_files)} playlist files…"
        plan["playlists"] = self._plan_playlists(playlist_files, loser_of, plan["_pl"])

        self.status["progress"] = "Checking tags…"
        tracks = [dict(r) for r in self.db.execute(
            "SELECT id, path, title, artist, album, albumartist, genre, year, track_no, disc_no, format, duration, size "
            "FROM tracks")]
        gone = set(loser_of)
        # .mp4 is audio or video. Video (≥ 1.5 Mbit/s, or not readable as audio) → Videos, not into album folders.
        by_path = {t["path"]: t for t in tracks}
        for p in mp4s:
            t = by_path.get(str(p))
            video = t is None or (t["duration"] and (t["size"] or 0) * 8 / t["duration"] > 1_500_000)
            if not video:
                continue
            top = next(r for r in self.roots if p.is_relative_to(r)) / KINDS["videos"][0]
            if p.is_relative_to(top):
                continue
            rel_parts = p.parent.relative_to(top.parent).parts
            new = top.joinpath(*[x for x in rel_parts if x.lower() not in _CONTAINERS][-1:], p.name)
            if t is not None:
                gone.add(t["id"])
            if not new.exists():
                plan["kinds"].append({"id": f"k{len(plan['kinds'])}", "kind": "videos", "rel": self._rel(p),
                                      "new_rel": self._rel(new), "_old": str(p), "_new": str(new), "size": _size(p),
                                      "track_id": t["id"] if t else None})
        fixes = self._plan_tags([t for t in tracks if t["id"] not in gone]) if self.tagging is not None else []
        plan["tags"] = fixes
        plan["tags_available"] = self.tagging is not None

        self.status["progress"] = "Planning folders…"
        fixed = {f["track_id"]: f["changes"] for f in fixes}
        plan["organize"], plan["organize_skipped"] = self._plan_organize(
            [t for t in tracks if t["id"] not in gone], fixed, pattern)

        self.status["progress"] = "Reading Music.app's artwork cache…"
        plan["itunes_covers"], plan["itunes_covers_info"] = self._plan_itunes_covers(
            itc_files, [p for p in playlist_files if p.suffix.lower() == ".xml"], tracks)

        if self.covers is not None:
            try:
                plan["covers"] = {"available": True, "missing": len(self.covers.missing())}
            except Exception:
                plan["covers"] = {"available": True, "missing": 0}
        else:
            plan["covers"] = {"available": False, "missing": 0}
        plan["summary"] = {k: len(plan[k]) for k in ("junk", "broken", "duplicates", "playlists", "tags", "organize",
                                                      "kinds", "empty", "itunes_covers")}
        self._plan = plan
        self.status = {"state": "ready", "scanned_at": time.time()}

    def _inside(self, p: Path) -> bool:
        try:
            rp = p.resolve()
        except OSError:
            return False
        return any(rp.is_relative_to(r) for r in self.roots)

    # ---- empty folders (or only junk inside)
    def _plan_empty(self) -> list[dict]:
        out = []
        for root in self.roots:
            content: dict[Path, bool] = {}
            for dirpath, dirnames, filenames in os.walk(root, topdown=False, followlinks=False):
                d = Path(dirpath)
                if any(part.lower() in _SKIP_DIRS for part in d.relative_to(root).parts):
                    content[d] = True
                    continue
                has = any(not _is_junk(f.lower()) for f in filenames) or \
                    any(content.get(d / x, True) for x in dirnames)
                content[d] = has
                if not has and d != root:
                    out.append({"id": f"e{len(out)}", "rel": self._rel(d), "_path": str(d)})
        # Only the outermost folder of an empty tree is listed (removing it removes the rest).
        paths = {o["_path"] for o in out}
        return [o for o in out if str(Path(o["_path"]).parent) not in paths][:20000]

    # ---- covers from Music.app's artwork cache
    def _plan_itunes_covers(self, itc_files: list[Path], xml_files: list[Path], tracks: list[dict]):
        from . import artwork
        info = {"itc_files": len(itc_files), "library_xml": False}
        if not itc_files:
            return [], info
        pid_path: dict[str, str] = {}
        for x in xml_files:
            try:
                if x.stat().st_size <= 300 * 1024 * 1024:
                    pid_path.update(itunes.persistent_ids(x.read_bytes()))
            except OSError:
                continue
        info["library_xml"] = bool(pid_path)
        if not pid_path:
            return [], info
        m = Matcher(self.db, self.roots)
        path_of = {t["id"]: t["path"] for t in tracks}
        by_folder: dict[str, Path] = {}
        for itc in itc_files:
            ids = itunes.itc_ids(itc)
            loc = pid_path.get(ids[1]) if ids else None
            tid = m.match({"path": loc}) if loc else None
            if tid is None or tid not in path_of:
                continue
            folder = str(Path(path_of[tid]).parent)
            if folder in by_folder:
                continue
            fp = Path(folder)
            if any((fp / f"{n}{e}").exists() for n in artwork.FOLDER_NAMES for e in artwork.FOLDER_EXTS):
                continue
            if artwork.get(Path(path_of[tid])) is not None:   # the song has its own cover already
                continue
            by_folder[folder] = itc
        out = [{"id": f"c{i}", "rel": self._rel(f), "_folder": f, "_itc": str(itc)}
               for i, (f, itc) in enumerate(sorted(by_folder.items()))]
        info["matched"] = len(out)
        return out, info

    # ---- playlists
    def _plan_playlists(self, files: list[Path], loser_of: dict[int, int], store: dict) -> list[dict]:
        m = Matcher(self.db, self.roots)
        parsed: list[dict] = []
        for p in files[:2000]:
            try:
                data = p.read_bytes() if p.stat().st_size <= 200 * 1024 * 1024 else b""
                lists = parse_itunes(data) if is_itunes(p.name, data) else (
                    [] if len(data) > PLAYLIST_MAX_BYTES else [(_clean_name(p.stem), parse(p.name, data)[0])])
            except (ImportError_, OSError, ValueError):
                continue
            for name, items in lists:
                ids, missing, last = [], [], None
                for it in items:
                    tid = m.match(it, base=p.parent)
                    tid = loser_of.get(tid, tid) if tid is not None else None
                    if tid is not None:
                        ids.append(tid); last = tid
                    else:
                        missing.append({**it, "after_track": last})
                if ids or missing:
                    parsed.append({"name": name, "file": p, "ids": ids, "missing": missing})
        # Merge: same name (ignoring case/accents/"(1)"/"copy"), or nearly the same songs (≥ 90 % of both).
        # Not "the small one is inside the big one": a playlist with the whole library would swallow all others.
        groups: list[list[dict]] = []
        for pl in sorted(parsed, key=lambda x: -len(x["ids"])):
            key = norm(pl["name"])
            for g in groups:
                if norm(g[0]["name"]) == key or _overlap(g[0]["ids"], pl["ids"]) >= 0.9:
                    g.append(pl)
                    break
            else:
                groups.append([pl])
        existing = {norm(r["name"]): r["id"] for r in self.db.execute("SELECT id, name FROM playlists")}
        total = self.db.execute("SELECT COUNT(*) AS n FROM tracks")[0]["n"]
        out = []
        for g in groups:
            ids, seen = [], set()
            for pl in g:                      # the biggest first keeps its order; others add what's new
                for tid in pl["ids"]:
                    if tid not in seen:
                        seen.add(tid); ids.append(tid)
            miss, seen_m = [], set()
            for pl in g:
                for it in pl["missing"]:
                    k = (norm(it.get("artist")), norm(it.get("title")))
                    if k not in seen_m:
                        seen_m.add(k); miss.append(it)
            name = g[0]["name"]               # the biggest one's name (not the shortest: "m4a" beat "Party")
            pid = f"p{len(out)}"
            store[pid] = {"name": name, "ids": ids, "missing": miss, "files": sorted({str(pl["file"]) for pl in g}),
                          "existing": existing.get(norm(name))}
            out.append({"id": pid, "name": name, "songs": len(ids), "missing": len(miss),
                        "sources": sorted({self._rel(pl["file"]) for pl in g}),
                        "merged": len(g), "into_existing": norm(name) in existing,
                        "whole_library": total > 200 and len(ids) >= 0.5 * total})
        return out

    # ---- tags (local only)
    def _plan_tags(self, tracks: list[dict]) -> list[dict]:
        out = []
        by_album: dict[tuple, list[dict]] = {}
        for t in tracks:
            if t["album"]:
                by_album.setdefault((t["album"], str(Path(t["path"]).parent)), []).append(t)
        aa: dict[int, str] = {}
        for members in by_album.values():
            if any(m["albumartist"] for m in members):
                continue
            artists = {m["artist"] for m in members if m["artist"]}
            if len(artists) == 1:
                value = artists.pop()
            elif len(artists) >= 3 and len(members) >= 4:
                value = "Various Artists"
            else:
                continue
            for m in members:
                aa[m["id"]] = value
        for t in tracks:
            ch: dict[str, list] = {}
            p = Path(t["path"])
            untagged_title = t["title"] == p.stem[:512]   # the scanner used the file name: no title tag
            if t["id"] in aa:
                ch["albumartist"] = [None, aa[t["id"]]]
            if untagged_title:
                mm = _NUM_PREFIX.match(p.stem)
                rest = mm.group(3) if mm else p.stem
                if mm and not t["track_no"]:
                    ch["tracknumber"] = [None, str(int(mm.group(2)))]
                    if mm.group(1) and not t["disc_no"]:
                        ch["discnumber"] = [None, mm.group(1)]
                a, ti = guess_artist_title(rest, t["artist"])
                if not t["artist"] and a:
                    ch["artist"] = [None, a.strip()]
                if ti and ti.strip() and ti.strip() != t["title"]:
                    ch["title"] = [None, ti.strip()]
                elif rest.strip() != t["title"]:
                    ch["title"] = [None, rest.strip()]
            for f, col in (("title", "title"), ("artist", "artist"), ("album", "album"), ("albumartist", "albumartist")):
                v = t.get(col)
                if v and f not in ch and (v != v.strip() or _SPACES.search(v)):
                    ch[f] = [v, _SPACES.sub(" ", v).strip()]
            if ch:
                out.append({"id": f"t{len(out)}", "track_id": t["id"], "rel": self._rel(p),
                            "changes": ch})
        return out

    # ---- organize
    def _plan_organize(self, tracks: list[dict], fixes: dict[int, dict], pattern: str) -> tuple[list[dict], int]:
        from .bulk import render
        multi_disc = {}
        for t in tracks:
            if (t["disc_no"] or 1) > 1:
                multi_disc[(t["albumartist"] or t["artist"], t["album"])] = True
        # Compilations: tagged "Various Artists", or one album folder with songs by 3+ artists and no album artist.
        artists_in: dict[tuple, set] = {}
        for t in tracks:
            if t["album"] and not t["albumartist"]:
                artists_in.setdefault((t["album"], str(Path(t["path"]).parent)), set()).add(norm(t["artist"]))
        comp = {k for k, a in artists_in.items() if len(a) >= 3}
        default_like = pattern.startswith("{albumartist}/")
        out, skipped, taken = [], 0, set()
        existing = {t["path"].lower() for t in tracks}
        for t in tracks:
            t = dict(t)
            for f, (_, new) in fixes.get(t["id"], {}).items():
                col = {"tracknumber": "track_no", "discnumber": "disc_no"}.get(f, f)
                t[col] = int(new) if col in ("track_no", "disc_no") and str(new).isdigit() else new
            if default_like:
                if _key(t["albumartist"]) in _VARIOUS or (t["album"], str(Path(t["path"]).parent)) in comp:
                    t["albumartist"] = "Compilations"
            old = Path(t["path"])
            root = next((r for r in self.roots if old.is_relative_to(r)), None)
            if root is None or not t["artist"] and not t["albumartist"] or t["title"] == old.stem[:512] and not t["artist"]:
                skipped += 1   # not enough tags to know where it belongs
                continue
            pat = pattern
            book = Path(t["path"]).suffix.lower() == ".m4b" or _key(t.get("genre")) in _AUDIOBOOK_GENRES
            if book:
                pat = "Audiobooks/" + pattern
                if not t["album"]:
                    t["album"] = t["title"]
                if t["albumartist"] == "Compilations":
                    t["albumartist"] = None
            if multi_disc.get((t["albumartist"] or t["artist"], t["album"])) and "{disc" not in pattern:
                pat = pattern.replace("{track:02}", "{disc}-{track:02}")
            new = root / (render(pat, t) + old.suffix.lower())
            if new == old:
                continue
            k = str(new).lower()
            if k in taken or (k in existing and k != str(old).lower()) or new.exists() and new.resolve() != old.resolve():
                skipped += 1
                continue
            taken.add(k)
            out.append({"id": f"o{len(out)}", "track_id": t["id"], "old_rel": self._rel(old), "new_rel": self._rel(new),
                        "_old": str(old), "_new": str(new)})
            if len(out) >= 100000:
                break
        return out, skipped

    # ------------------------------------------------------------------ apply
    def _apply(self, choices: dict) -> None:
        plan = self._plan or {}
        skip = set(choices.get("skip") or [])
        on = {k: bool(v) for k, v in (choices.get("steps") or {}).items()}
        if choices.get("keep_music_app"):        # Music.app would lose these files: never, whatever the UI sent
            for k in MUSIC_APP_UNSAFE:
                on[k] = False
        res: dict = {"trashed": 0, "duplicates": 0, "playlists": 0, "tags": 0, "moved": 0, "empty_dirs": 0,
                     "kinds": 0, "itunes_covers": 0, "errors": [], "covers_started": False}
        err = res["errors"]

        def step(name):
            self.status["progress"] = name

        # 1. junk + broken → trash
        if on.get("junk", True) or on.get("broken", True):
            step("Moving junk and broken files to the trash…")
            paths = [i["_path"] for i in plan.get("junk", []) if on.get("junk", True) and i["id"] not in skip] + \
                    [i["_path"] for i in plan.get("broken", []) if on.get("broken", True) and i["id"] not in skip]
            res["trashed"] += self.dedupe.trash_files(paths, err)

        # 2. duplicates: move playlists/queue/plays/ratings to the copy that stays, then trash the others
        if on.get("duplicates", True):
            step("Removing duplicates…")
            changed_pl: set[int] = set()
            for g in plan.get("duplicates", []):
                if g["id"] in skip:
                    continue
                keep = g["keep"]["id"]
                losers = [t["id"] for t in g["remove"]]
                if not self.db.execute("SELECT 1 FROM tracks WHERE id = ?", (keep,)):
                    continue
                changed_pl |= self._repoint(losers, keep)
                res["duplicates"] += self.dedupe.trash(losers)
            if changed_pl and self.playlists_changed:
                self.playlists_changed(sorted(changed_pl))

        to_write: list[tuple[str, list[int]]] = []
        # 3. playlists → NoTrackTunes playlists (merged); optionally clean .m3u8 files + old files → trash
        if on.get("playlists", True) and self.save_playlist:
            step("Importing playlists…")
            known = {r["id"] for r in self.db.execute("SELECT id FROM tracks")}
            for p in plan.get("playlists", []):
                if p["id"] in skip:
                    continue
                data = plan["_pl"][p["id"]]
                ids = [i for i in data["ids"] if i in known]
                try:
                    self.save_playlist(data["name"], ids, data["missing"], data["existing"])
                    res["playlists"] += 1
                except Exception as e:
                    err.append(f"Playlist {data['name']}: {e}")
                    continue
                if choices.get("write_playlists"):
                    to_write.append((data["name"], ids))
                if choices.get("trash_playlist_files"):
                    res["trashed"] += self.dedupe.trash_files(data["files"], err)

        # 4. tags
        batch = uuid.uuid4().hex
        if on.get("tags", True) and self.tagging is not None:
            step("Fixing tags…")
            for i, f in enumerate(plan.get("tags", [])):
                if f["id"] in skip:
                    continue
                try:
                    self.tagging.apply(f["track_id"], {k: v[1] for k, v in f["changes"].items()}, source="cleanup", batch=batch)
                    res["tags"] += 1
                except Exception as e:
                    err.append(f"{f['rel']}: {e}")
                if i % 50 == 0:
                    step(f"Fixing tags… {i}/{len(plan['tags'])}")

        # 4b. covers from Music.app's artwork cache (before organize, so they move along with the songs)
        if on.get("itunes_covers", True) and plan.get("itunes_covers"):
            step("Saving covers from Music.app's artwork cache…")
            from .bulk import save_cover
            for c in plan["itunes_covers"]:
                if c["id"] in skip:
                    continue
                try:
                    img = itunes.itc_image(Path(c["_itc"]).read_bytes())
                    folder = Path(c["_folder"])
                    if img and folder.is_dir() and not any(
                            (folder / f"cover{e}").exists() for e in (".jpg", ".jpeg", ".png")):
                        save_cover(folder, img)
                        res["itunes_covers"] += 1
                except (OSError, ValueError) as e:
                    err.append(f"Cover for {c['rel']}: {e}")

        # 4c. non-music to their own folders
        if on.get("kinds", True) and plan.get("kinds"):
            step("Moving videos, books, apps and ringtones to their own folders…")
            moves = [{"id": k.get("track_id"), "old": k["_old"], "new": k["_new"]} for k in plan["kinds"]
                     if k["id"] not in skip and Path(k["_old"]).exists()]
            if moves:
                r = self.renamer.apply_moves(moves)
                res["kinds"] = r["moved"]
                res["kinds_batch"] = r["batch"]
                err += [f"{e.get('old', '')}: {e['error']}" for e in r["errors"]]

        # 5. organize (planned again now: tags and duplicates have changed)
        if on.get("organize", True):
            step("Organizing folders…")
            wanted = {o["track_id"] for o in plan.get("organize", []) if o["id"] not in skip}
            tracks = [dict(r) for r in self.db.execute(
                "SELECT id, path, title, artist, album, albumartist, genre, year, track_no, disc_no FROM tracks")]
            items, _ = self._plan_organize([t for t in tracks if t["id"] in wanted], {}, plan.get("pattern") or DEFAULT_PATTERN)
            moves = [{"id": o["track_id"], "old": o["_old"], "new": o["_new"]} for o in items]
            moves += self._cover_moves(moves, tracks)
            r = self.renamer.apply_moves(moves)
            res["moved"] = r["moved"]
            res["rename_batch"] = r["batch"]
            err += [f"{e.get('old', '')}: {e['error']}" for e in r["errors"]]

        # clean .m3u8 copies, written last so they have the final paths
        for name, ids in to_write:
            try:
                self._write_m3u(name, [i for i in ids if self.db.execute("SELECT 1 FROM tracks WHERE id = ?", (i,))])
            except OSError as e:
                err.append(f"Playlist file {name}: {e}")

        # 6. empty folders: the planned ones (junk inside already went to the trash), and ones organizing emptied
        if on.get("empty", True):
            step("Removing empty folders…")
            for e in plan.get("empty", []):
                if e["id"] not in skip:
                    res["empty_dirs"] += _rmtree_empty(Path(e["_path"]))
            if on.get("organize", True):
                res["empty_dirs"] += self._remove_empty_dirs()

        # 7. covers
        if on.get("covers", False) and self.covers is not None:
            self.covers.start(None)
            res["covers_started"] = True

        res["errors"] = err[:100]
        res["tag_batch"] = batch if res["tags"] else None
        self._plan = None
        self.status = {"state": "done", "result": res, "finished_at": time.time()}

    def _repoint(self, losers: list[int], keep: int) -> set[int]:
        """Playlists, queue, history, plays and ratings of the removed copies → the copy that stays."""
        q = ",".join("?" * len(losers))
        with self.db.transaction() as conn:
            pls = {r[0] for r in conn.execute(f"SELECT DISTINCT playlist_id FROM playlist_items WHERE track_id IN ({q})", losers)}
            conn.execute(f"UPDATE playlist_items SET track_id = ? WHERE track_id IN ({q})", (keep, *losers))
            for pid in pls:  # the same song twice in a playlist now: keep the first
                rows = conn.execute("SELECT position, track_id FROM playlist_items WHERE playlist_id = ? ORDER BY position",
                                    (pid,)).fetchall()
                seen, order = set(), []
                for _, tid in rows:
                    if tid not in seen:
                        seen.add(tid); order.append(tid)
                if len(order) != len(rows):
                    conn.execute("DELETE FROM playlist_items WHERE playlist_id = ?", (pid,))
                    conn.executemany("INSERT INTO playlist_items (playlist_id, position, track_id) VALUES (?, ?, ?)",
                                     [(pid, i, t) for i, t in enumerate(order)])
            conn.execute(f"UPDATE playlist_missing SET after_track = ? WHERE after_track IN ({q})", (keep, *losers))
            conn.execute(f"UPDATE queue SET track_id = ? WHERE track_id IN ({q})", (keep, *losers))
            conn.execute(f"UPDATE play_history SET track_id = ? WHERE track_id IN ({q})", (keep, *losers))
            agg = conn.execute(f"SELECT COALESCE(SUM(plays),0), MAX(rating), MAX(loved), MAX(rated_at) FROM tracks "
                               f"WHERE id IN ({q})", losers).fetchone()
            conn.execute("UPDATE tracks SET plays = plays + ?, rating = MAX(rating, COALESCE(?, 0)), "
                         "loved = MAX(loved, COALESCE(?, 0)), rated_at = MAX(COALESCE(rated_at, 0), COALESCE(?, 0)) "
                         "WHERE id = ?", (agg[0], agg[1], agg[2], agg[3], keep))
        return pls

    def _cover_moves(self, moves: list[dict], tracks: list[dict]) -> list[dict]:
        """Folder covers go along when all songs of a folder move to the same new folder."""
        from . import artwork
        by_old: dict[Path, set[Path]] = {}
        for m in moves:
            by_old.setdefault(Path(m["old"]).parent, set()).add(Path(m["new"]).parent)
        staying = {Path(t["path"]).parent for t in tracks} - {Path(m["old"]).parent for m in moves}
        out = []
        for old_dir, new_dirs in by_old.items():
            if len(new_dirs) != 1 or old_dir in staying:
                continue
            new_dir = next(iter(new_dirs))
            for n in artwork.FOLDER_NAMES:
                for e in artwork.FOLDER_EXTS:
                    for cand in (old_dir / f"{n}{e}", old_dir / f"{n.capitalize()}{e}"):
                        if cand.is_file() and not (new_dir / cand.name).exists():
                            out.append({"id": None, "old": str(cand), "new": str(new_dir / cand.name)})
        return out

    def _write_m3u(self, name: str, ids: list[int]) -> Path:
        root = self.roots[0]
        folder = root / "Playlists"
        folder.mkdir(exist_ok=True)
        rows = {r["id"]: dict(r) for r in self.db.execute(
            f"SELECT id, path, title, artist, duration FROM tracks WHERE id IN ({','.join('?' * len(ids))})", ids)} if ids else {}
        tracks = []
        for i in ids:
            if i in rows:
                t = rows[i]
                t["path"] = os.path.relpath(t["path"], folder)   # relative: works when the library moves
                tracks.append(t)
        from .bulk import _part
        dest = folder / f"{_part(name)}.m3u8"
        tmp = dest.with_suffix(".part")
        tmp.write_text(export_m3u(name, tracks), encoding="utf-8")
        os.replace(tmp, dest)
        return dest

    def _remove_empty_dirs(self) -> int:
        n = 0
        for root in self.roots:
            for dirpath, dirnames, filenames in os.walk(root, topdown=False, followlinks=False):
                d = Path(dirpath)
                if d == root or any(part.lower() in _SKIP_DIRS for part in d.relative_to(root).parts):
                    continue
                try:
                    if not any(d.iterdir()):
                        d.rmdir()
                        n += 1
                except OSError:
                    pass
        return n


def _key(s) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "", s)


def _rmtree_empty(d: Path) -> int:
    """Remove d and everything below it, if nothing is in there but folders (bottom up; stops at any file)."""
    n = 0
    if not d.is_dir() or d.is_symlink():
        return 0
    for dirpath, _dirs, _files in os.walk(d, topdown=False, followlinks=False):
        try:
            os.rmdir(dirpath)
            n += 1
        except OSError:
            pass
    return n


def _size(p: Path) -> int:
    try:
        return p.stat().st_size
    except OSError:
        return 0


def _is_junk(low: str) -> bool:
    return low in JUNK_NAMES or low.startswith("._") or low.endswith(JUNK_SUFFIXES)


def _junk_reason(low: str) -> str:
    if low.startswith("._"):
        return "macOS resource fork copy"
    if low.endswith(".ds_store"):
        return "system file (Finder)"
    if low.endswith(JUNK_SUFFIXES):
        return "unfinished download / temp file"
    return "system file (Finder / Windows Explorer)"


def _brief(t: dict) -> dict:
    dur = t.get("duration") or 0
    kbps = round((t.get("size") or 0) * 8 / dur / 1000) if dur else None
    return {"id": t["id"], "rel": t.get("relpath"), "format": t.get("format"), "kbps": kbps,
            "lossless": t.get("lossless", quality_key(t)[0] == 1), "title": t.get("title"), "artist": t.get("artist")}


def _overlap(a: list[int], b: list[int]) -> float:
    """Share of songs in common, measured against the bigger playlist (so a subset doesn't count)."""
    sa, sb = set(a), set(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / max(len(sa), len(sb))


def _clean_name(stem: str) -> str:
    return _COPY_SUFFIX.sub("", stem).strip() or stem
