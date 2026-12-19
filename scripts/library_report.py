#!/usr/bin/env python3
"""How messy is a music library? A read-only summary you can share.

    python3 scripts/library_report.py /path/to/Music            # counts only, no names: safe to paste
    python3 scripts/library_report.py /path/to/Music --examples # also a few example paths (stays on your screen)
    python3 scripts/library_report.py /path/to/Music --json     # machine-readable

Nothing is changed, nothing is sent anywhere. Uses only the standard library; if `mutagen` is installed
(it is in the NoTrackTunes environment: `uv run python scripts/library_report.py …`), tags are checked too.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

AUDIO = {".mp3", ".flac", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wav", ".wma", ".asf", ".aiff", ".aif",
         ".alac", ".ape", ".wv", ".mpc", ".tta", ".dsf", ".dff", ".m4b", ".spx", ".mp4", ".mka", ".webm"}
PLAYLIST = {".m3u", ".m3u8", ".pls", ".wpl", ".zpl", ".asx", ".wax", ".wvx", ".xspf", ".cue"}
IMAGE = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tif", ".tiff"}
JUNK_NAMES = {".ds_store", "thumbs.db", "desktop.ini", "ehthumbs.db", ".directory", "albumartsmall.jpg"}
JUNK_EXT = {".tmp", ".part", ".crdownload", ".partial", ".lnk", ".url", ".db", ".ini", ".sfv", ".nfo", ".log", ".md5", ".accurip"}
COPY = re.compile(r"(\s*\(\d+\)|\s*-\s*(copy|kopie)(\s*\(\d+\))?|\s+copy\s*\d*|\s*\[\d+\])$", re.I)
TRACKNO = re.compile(r"^\s*(\d{1,3}|[a-d]\d{1,2})\s*[-._ )]+\s*", re.I)
DISC_DIR = re.compile(r"^(cd|disc|disk)\s*\d+$", re.I)
FOLDER_COVER = {"cover", "folder", "front", "album", "albumart"}


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "", s)


def song_key(stem: str) -> str:
    return norm(TRACKNO.sub("", COPY.sub("", stem)))


def pct(a: int, b: int) -> str:
    return f"{a} ({100 * a / b:.0f} %)" if b else str(a)


def human(n: float) -> str:
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return f"{n:.1f} {u}" if u != "B" else f"{int(n)} B"
        n /= 1024
    return str(n)


def walk(root: Path):
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        yield Path(dirpath), dirnames, filenames


def playlist_entries(p: Path) -> list[str]:
    try:
        data = p.read_bytes()[:20 * 1024 * 1024]
    except OSError:
        return []
    for enc in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        return []
    ext = p.suffix.lower()
    if ext == ".pls":
        return [m.strip() for m in re.findall(r"(?im)^\s*file\d+\s*=\s*(.+)$", text)]
    if ext in (".wpl", ".zpl", ".asx", ".wax", ".wvx"):
        return [m for m in re.findall(r'(?i)(?:src|href)\s*=\s*"([^"]+)"', text)]
    if ext == ".xspf":
        return [m.strip() for m in re.findall(r"(?is)<location>(.*?)</location>", text)]
    if ext == ".cue":
        return [m for m in re.findall(r'(?im)^\s*FILE\s+"([^"]+)"', text)]
    return [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]


def entry_kind(e: str) -> str:
    low = e.lower()
    if low.startswith(("http://", "https://")):
        return "web link"
    if low.startswith("file:"):
        return "file:// link"
    if re.match(r"^[a-z]:[\\/]", e, re.I) or e.startswith("\\\\"):
        return "Windows path"
    if e.startswith("/"):
        return "absolute path"
    return "relative path"


def resolve_entry(e: str, base: Path, root: Path, by_name: dict[str, list[Path]]) -> str:
    """'found' (path works), 'found by name' (file exists elsewhere), 'missing'."""
    from urllib.parse import unquote, urlparse
    k = entry_kind(e)
    if k == "web link":
        return "web link"
    raw = unquote(urlparse(e).path) if k == "file:// link" else e
    raw = raw.replace("\\", "/")
    cand = Path(raw) if k in ("absolute path", "file:// link") else base / raw
    try:
        if k != "Windows path" and cand.is_file():
            return "found"
    except OSError:
        pass
    name = raw.rsplit("/", 1)[-1].lower()
    return "found by name" if name in by_name else "missing"


def tag_info(path: Path):
    try:
        import mutagen
    except ImportError:
        return None
    try:
        f = mutagen.File(path, easy=True)
    except Exception:
        return "unreadable"
    if f is None:
        return "unreadable"
    tags = f.tags or {}

    def first(k):
        try:
            v = tags.get(k)
        except Exception:
            return None
        return (v[0] if isinstance(v, list) and v else v) or None
    pic = False
    try:
        full = mutagen.File(path)
        t = getattr(full, "tags", None)
        if getattr(full, "pictures", None):
            pic = True
        elif t is not None:
            keys = list(t.keys()) if hasattr(t, "keys") else []
            pic = any(str(k).startswith(("APIC", "covr", "METADATA_BLOCK_PICTURE", "WM/Picture")) for k in keys)
    except Exception:
        pass
    return {"title": first("title"), "artist": first("artist"), "album": first("album"),
            "albumartist": first("albumartist"), "tracknumber": first("tracknumber"), "date": first("date"),
            "genre": first("genre"), "picture": pic,
            "bitrate": getattr(getattr(f, "info", None), "bitrate", 0) or 0}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root", type=Path)
    ap.add_argument("--examples", action="store_true", help="show a few example paths per finding (don't share these)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-tags", action="store_true", help="skip reading tags (faster)")
    a = ap.parse_args()
    root = a.root.expanduser().resolve()
    if not root.is_dir():
        print(f"Not a folder: {root}", file=sys.stderr)
        return 2

    ext_n, ext_size = Counter(), Counter()
    kinds = Counter()
    ex: dict[str, list[str]] = defaultdict(list)
    def example(key, p):
        if len(ex[key]) < 5:
            ex[key].append(str(Path(p).relative_to(root)) if str(p).startswith(str(root)) else str(p))
    audio: list[Path] = []
    playlists: list[Path] = []
    by_name: dict[str, list[Path]] = defaultdict(list)
    folders = 0
    empty_dirs = 0
    depth = Counter()
    dir_formats: dict[Path, Counter] = {}
    dir_images: dict[Path, set] = {}
    symlinks = 0
    hidden = 0
    long_paths = 0
    non_ascii = 0
    odd_chars = 0
    disc_dirs = 0
    loose_in_root = 0
    unreadable_dirs = 0

    def onerr(_e):
        nonlocal unreadable_dirs
        unreadable_dirs += 1

    for d, dirnames, filenames in os.walk(root, followlinks=False, onerror=onerr):
        d = Path(d)
        folders += 1
        for x in list(dirnames):
            if (d / x).is_symlink():
                symlinks += 1
        if not dirnames and not filenames:
            empty_dirs += 1
            example("empty folders", d)
        if DISC_DIR.match(d.name):
            disc_dirs += 1
        rel_depth = len(d.relative_to(root).parts)
        fmts = Counter()
        for fn in filenames:
            p = d / fn
            low = fn.lower()
            ext = Path(low).suffix
            try:
                st = p.lstat()
            except OSError:
                continue
            if os.path.islink(p):
                symlinks += 1
                continue
            ext_n[ext or "(none)"] += 1
            ext_size[ext or "(none)"] += st.st_size
            if fn.startswith(".") or fn.startswith("._"):
                hidden += 1
            if len(str(p)) > 240:
                long_paths += 1; example("very long paths (>240 chars)", p)
            if any(ord(c) > 127 for c in fn):
                non_ascii += 1
            if re.search(r'[<>:"|?*\x00-\x1f]', fn) or fn != fn.strip() or fn.endswith("."):
                odd_chars += 1; example("names Windows can't use", p)
            if ext in {".itl", ".musicdb", ".itdb", ".itc", ".itc2"} or "album artwork" in str(d).lower():
                kinds["Music.app / iTunes own files"] += 1
                continue
            if ext in AUDIO:
                kinds["audio"] += 1
                audio.append(p)
                by_name[low].append(p)
                fmts[ext] += 1
                depth[rel_depth] += 1
                if rel_depth == 0:
                    loose_in_root += 1
                if st.st_size < 50 * 1024:
                    kinds["tiny audio (<50 KB)"] += 1; example("tiny audio files (<50 KB)", p)
            elif ext in PLAYLIST or (ext == ".xml" and "library" in low):
                kinds["playlist"] += 1
                playlists.append(p)
            elif ext in IMAGE:
                kinds["image"] += 1
                dir_images.setdefault(d, set()).add(Path(low).stem)
            elif low in JUNK_NAMES or low.startswith("._") or low.endswith(".ds_store") or ext in JUNK_EXT:
                kinds["junk"] += 1; example("junk files", p)
            elif ext in {".lrc", ".txt", ".pdf", ".log", ".cue"}:
                kinds["extras (lyrics, notes, booklets)"] += 1
            elif ext in {".mp4", ".mkv", ".avi", ".mov", ".m4v"}:
                kinds["video"] += 1
            elif ext in {".zip", ".rar", ".7z", ".tar", ".gz"}:
                kinds["archive"] += 1; example("archives", p)
            else:
                kinds["other"] += 1; example("other files", p)
        if fmts:
            dir_formats[d] = fmts

    n_audio = len(audio)
    mixed_dirs = [d for d, c in dir_formats.items() if len(c) > 1]
    for d in mixed_dirs[:5]:
        example("folders mixing formats", d)
    big_dirs = [d for d, c in dir_formats.items() if sum(c.values()) > 60]
    for d in big_dirs[:5]:
        example("folders with >60 songs (dumping grounds?)", d)

    # duplicates by name / size
    keyed = defaultdict(list)
    for p in audio:
        keyed[(p.parent, song_key(p.stem))].append(p)
    same_folder_dupes = [g for g in keyed.values() if len(g) > 1]
    for g in same_folder_dupes[:5]:
        example("same song twice in one folder", g[0])
    global_names = defaultdict(set)
    for p in audio:
        k = song_key(p.stem)
        if len(k) >= 6:
            global_names[k].add(p.parent)
    across = [k for k, dirs in global_names.items() if len(dirs) > 1]
    copies = sum(1 for p in audio if COPY.search(p.stem))
    for p in [p for p in audio if COPY.search(p.stem)][:5]:
        example('files named like copies ("(1)", "- Copy")', p)
    size_name = Counter((p.name.lower(), p.stat().st_size) for p in audio)
    exact = sum(n - 1 for n in size_name.values() if n > 1)

    # playlists
    pl_ext = Counter(p.suffix.lower() for p in playlists)
    entry_kinds, resolved = Counter(), Counter()
    pl_sizes = []
    pl_names = Counter()
    huge = 0
    pl_in_root = sum(1 for p in playlists if p.parent == root)
    for p in playlists:
        pl_names[norm(COPY.sub("", p.stem))] += 1
        if p.suffix.lower() == ".xml":
            continue
        ents = playlist_entries(p)
        pl_sizes.append(len(ents))
        if n_audio and len(ents) > max(200, 0.5 * n_audio):
            huge += 1; example("playlists with most of the library", p)
        for e in ents:
            entry_kinds[entry_kind(e)] += 1
            resolved[resolve_entry(e, p.parent, root, by_name)] += 1
        if ents and all(entry_kind(e) == "Windows path" for e in ents[:20]):
            example("playlists with Windows paths", p)
    same_name_pl = sum(n for n in pl_names.values() if n > 1)

    # folder covers
    album_dirs = list(dir_formats)
    with_cover_file = sum(1 for d in album_dirs if dir_images.get(d, set()) & FOLDER_COVER)
    with_other_img = sum(1 for d in album_dirs if dir_images.get(d) and not (dir_images[d] & FOLDER_COVER))

    # tags
    tags = None
    if not a.no_tags and n_audio:
        try:
            import mutagen  # noqa: F401
            have = True
        except ImportError:
            have = False
        if have:
            t = Counter()
            album_folders = defaultdict(set)
            album_artists = defaultdict(set)
            low_br = 0
            for i, p in enumerate(audio):
                if not a.json and i % 500 == 0:
                    print(f"\rreading tags {i}/{n_audio}…", end="", file=sys.stderr, flush=True)
                info = tag_info(p)
                if info == "unreadable":
                    t["unreadable"] += 1; example("unreadable audio files", p); continue
                for f in ("title", "artist", "album", "albumartist", "tracknumber", "date", "genre"):
                    if not info[f]:
                        t[f"no {f}"] += 1
                if not info["title"] and not info["artist"]:
                    example("songs without title and artist", p)
                if info["picture"]:
                    t["embedded cover"] += 1
                if info["album"]:
                    aa = info["albumartist"] or info["artist"] or ""
                    album_folders[(norm(info["album"]), norm(aa))].add(p.parent)
                    album_artists[(norm(info["album"]), p.parent)].add(norm(info["artist"] or ""))
                br = info["bitrate"]
                if br and br < 160000 and p.suffix.lower() in (".mp3", ".m4a", ".aac", ".ogg", ".wma", ".opus"):
                    low_br += 1
            print("\r" + " " * 40 + "\r", end="", file=sys.stderr)
            split = [k for k, ds in album_folders.items() if len(ds) > 1]
            compil_no_aa = sum(1 for k, arts in album_artists.items() if len(arts) > 3)
            folders_many_albums = Counter()
            for (alb, _), ds in album_folders.items():
                for d in ds:
                    folders_many_albums[d] += 1
            dumping = sum(1 for d, n in folders_many_albums.items() if n > 3)
            tags = {**t, "albums": len(album_folders), "albums split over folders": len(split),
                    "albums with many artists (compilations?)": compil_no_aa,
                    "folders holding >3 albums": dumping, "lossy songs < 160 kbps": low_br}

    report = {
        "files": sum(ext_n.values()), "size": human(sum(ext_size.values())), "folders": folders,
        "kinds": dict(kinds.most_common()),
        "extensions": {e: {"files": n, "size": human(ext_size[e])} for e, n in ext_n.most_common(40)},
        "structure": {
            "audio files": n_audio, "audio directly in the top folder": loose_in_root,
            "audio by folder depth": {str(k): v for k, v in sorted(depth.items())},
            "folders with audio": len(dir_formats), "folders mixing audio formats": len(mixed_dirs),
            "folders with >60 songs": len(big_dirs), "CD1/Disc 2 folders": disc_dirs,
            "empty folders": empty_dirs, "symlinks (skipped)": symlinks, "hidden files": hidden,
            "non-ASCII file names": non_ascii, "names Windows can't use": odd_chars,
            "very long paths": long_paths, "unreadable folders": unreadable_dirs,
        },
        "duplicates (guess from names)": {
            "same song twice in one folder": len(same_folder_dupes),
            "song names in more than one folder": len(across),
            "files named like copies": copies, "same name + same size": exact,
        },
        "playlists": {
            "files": len(playlists), "by type": dict(pl_ext.most_common()), "in the top folder": pl_in_root,
            "same name in several places": same_name_pl, "with most of the library": huge,
            "entries": sum(pl_sizes), "biggest": max(pl_sizes, default=0),
            "entry kinds": dict(entry_kinds.most_common()), "entries resolve": dict(resolved.most_common()),
        },
        "covers": {"album folders": len(album_dirs), "with cover.jpg/folder.jpg": with_cover_file,
                   "with other images only": with_other_img},
        "tags": tags if tags is not None else "skipped (run with `uv run` so mutagen is available)",
    }
    if a.examples:
        report["examples (don't share)"] = ex

    if a.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0
    print(f"Library report — {report['files']} files, {report['size']}, {folders} folders\n")
    def section(title, d, total=None):
        print(title)
        for k, v in d.items():
            if isinstance(v, dict):
                print(f"  {k}: " + ", ".join(f"{kk} {vv}" for kk, vv in v.items()))
            elif isinstance(v, int) and total and k not in ("albums",):
                print(f"  {k}: {pct(v, total)}")
            else:
                print(f"  {k}: {v}")
        print()
    section("What's in it", report["kinds"], report["files"])
    print("File types")
    for e, v in report["extensions"].items():
        print(f"  {e:10} {v['files']:>7}  {v['size']:>10}")
    print()
    section("Structure", report["structure"])
    section("Possible duplicates", report["duplicates (guess from names)"], n_audio)
    section("Playlists", report["playlists"])
    section("Covers", report["covers"])
    if isinstance(tags, dict):
        section("Tags", tags, n_audio)
    else:
        print("Tags:", tags, "\n")
    if a.examples:
        print("Examples (these contain your file names — don't share)")
        for k, v in ex.items():
            print(f"  {k}:")
            for x in v:
                print(f"    {x}")
    else:
        print("No file or folder names are in this report; it's safe to share. (--examples shows some, for you.)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
