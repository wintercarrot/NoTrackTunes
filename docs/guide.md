# NoTrackTunes — full guide

← [Back to the overview](../README.md)

A privacy-first, local-first, open-source music player. It works fully offline
with nothing but a folder of music. Downloading, tagging, recommendations and
sync are optional subsystems, and **all of them are off by default**.

> Status: early development, but feature-complete for daily use: library + playback (web, Android, macOS,
> Windows, Linux), smart search, playlists + smart playlists, lyrics (local or LRCLIB), downloads (yt-dlp, Soulseek),
> tagging incl. genres (MusicBrainz), ListenBrainz, sync, remote control/handoff/multi-room, pairing over HTTPS,
> encrypted backups and linked computers. See [Roadmap](#roadmap) for what's next.

## Quick start

Install once (puts a `notracktunes` command on your PATH):

```sh
uv tool install git+https://github.com/wintercarrot/NoTrackTunes   # or from a checkout: uv tool install .
```

Then just run:

```sh
notracktunes
```

Your browser opens. On first start it asks for your music folder. Everything else
(downloads, tagging, ListenBrainz, sync, multi-room) can be switched on and off under
**⚙ Settings**, with no command-line flags. Changes apply after a two-second automatic restart.

- `notracktunes serve` starts without opening a browser (for services/Docker).
- `notracktunes desktop` opens it in its own window instead (see [Desktop apps](#desktop-apps)).
- Settings are stored in `~/.config/notracktunes/config.toml` on Linux
  (`~/Library/Application Support/notracktunes/config.toml` on macOS), with owner-only
  permissions. Environment variables (`NTT_*`) still override it; such settings show as 🔒 in the app.
- Network access (host, port, access token, TLS) is only configurable in that file or by env,
  so the web page can never expose your server to the network.

### Docker (server mode)

```sh
echo "NTT_API_TOKEN=$(openssl rand -hex 32)" > .env
cp docker-compose.example.yml docker-compose.yml   # edit your music path
docker compose up -d
```

Prebuilt image `ghcr.io/wintercarrot/notracktunes` (amd64 + arm64). Volumes, settings, phone pairing, reverse proxy,
Sonos and updates: **[Docker guide](docker.md)**.

## Privacy

With default settings NoTrackTunes makes **no outbound network connections at all**:
no telemetry, no analytics, no accounts, no CDNs or web fonts. Every external
call is gated behind a feature toggle and listed here:

| Feature toggle    | External service          | What is sent                  | Status        |
|-------------------|---------------------------|-------------------------------|---------------|
| `downloads`       | YouTube (via yt-dlp)      | Your search queries; your IP  | ✅ yt-dlp     |
|                   | Soulseek (via slskd)      | Your search queries           | ✅ slskd      |
| `tagging`         | MusicBrainz               | Title/artist/album you search for, only when you click Search (+ the matched recording/artist ID, to get its genre) | ✅ |
| `lyrics_online`   | LRCLIB (lrclib.net)       | Artist, title, album and length of a song without lyrics, only when you open its lyrics (or download it to the phone) | ✅ |
| `scrobbling`      | ListenBrainz              | Tracks you listen to (title, artist, album, duration, MB ID) + your token | ✅ |
| `recommendations` | ListenBrainz              | Your public username only; no listening data | ✅ |
| `multiroom`       | Your local Snapcast server | Audio stream (local network only) | ✅ |
| `sonos`           | Your Sonos speakers (local network only) | Control commands + signed, expiring links to single songs; no Sonos account/cloud | ✅ |
| `podcasts`        | The podcast feeds / episode hosts you add | Feed and episode requests (your IP, like any podcast app) | ✅ |
| `auto_tag`        | MusicBrainz + Cover Art Archive | Title + artist of each new download | ✅ |
| `covers_online`   | MusicBrainz + Cover Art Archive | Album + artist name of albums without a cover, only when you click “Find covers” | ✅ |
| `sync`            | Your own devices, via Syncthing | Playlists, queue, play counts, device name. Over Syncthing's TLS; no NoTrackTunes server | ✅ |

Scrobbling and recommendations are deliberately separate toggles.

## Downloads (optional)

Works out of the box: yt-dlp and ffmpeg are included (also in the Mac/Windows/Linux apps), nothing else
to install. Turn on *Downloads* in ⚙ Settings → Features (or `NTT_FEATURE_DOWNLOADS=true`).

A **Downloads** tab appears in the UI (and *More → Tools → Download music* in the app). Files land in
`download_path` (default: your first library folder) as `Artist/Title.ext`, exactly like manually added music.
Audio is extracted without re-encoding and tags are embedded.

**File format** (default in ⚙ Settings → Features → Downloads, or per download next to the search box):
*Original* (never converted), *For Apple Music / iTunes* (keeps what Apple Music can open; YouTube delivers AAC, FLAC becomes
Apple Lossless, Opus/Ogg becomes AAC), *M4A (AAC)* or *MP3*. Converting happens locally with the bundled ffmpeg.

**Tag downloads automatically** (feature `auto_tag`, off by default) looks each new song up on MusicBrainz and writes its tags
and cover into the file. It only writes when title, artist, version (live, remix, …) and length clearly match, keeps the tags of
files that already name their album (it only fills gaps), and records the change in the tag history.

If YouTube refuses a download (HTTP 403),
NoTrackTunes retries with other YouTube clients automatically; keep yt-dlp current (`uv tool upgrade notracktunes`
or a new app version) if it keeps failing.

**On the phone** (*More → Tools → Download music*): choose where songs go. *Server library* uses the server's downloads as described
here (if they're off, you can turn them on right there). *This phone* works without any server: the app itself searches YouTube with
[NewPipeExtractor](https://github.com/TeamNewPipe/NewPipeExtractor) (GPL-3.0) and saves M4A files with title, artist, album and
cover in Music/NoTrackTunes. It's off until you turn it on, uses no account, and the phone then contacts YouTube directly.

How downloads are contained:
- yt-dlp runs as a subprocess with an argv list (no shell), `--ignore-config`, a minimal
  environment (no inherited secrets), no cookies, and user input only after `--`.
- Only validated video ids are downloaded, and the app builds the URL itself.
- Output goes to a private staging folder. Each file must be a real, parseable audio file
  with an allowed extension (no symlinks, size-capped) before it's moved into your library.
  Anything else is discarded.
- Existing files are never overwritten.

Only download content you have the right to download.

## Tagging (optional)

```sh
NTT_FEATURE_TAGGING=true uv run notracktunes serve
```

Open a track's **⋯** menu, then **Edit tags / MusicBrainz…**. Pick a match, review the
per-field diff, and write only the fields you tick. You can also edit tags manually.

- **Nothing is written without your explicit click** (except by *Tag downloads automatically*, if you turn it on). Empty fields are pre-selected;
  replacing an existing value must be ticked by hand and confirmed.
- **Every change is reversible.** The old values are read from the file and saved before
  each write. The **Tag history** view reverts any change. If you edited the tags again
  since, it warns you before overwriting.
- **Genre:** MusicBrainz search results have no genres, so for the best match one more request
  fetches the recording's genres (or the artist's, if the recording has none) and proposes the most
  voted one, e.g. "Alternative Rock". Like every other field you can untick it.
- Only these fields are ever touched: title, artist, album, album artist, date, track/disc
  number, genre, and MusicBrainz IDs (MB IDs aren't supported in WAV/AIFF). All other tags and
  embedded art are left exactly as they were.
- MusicBrainz requests use HTTPS, MusicBrainz's 1 request/second limit, automatic
  backoff when it's busy, and a generic User-Agent with no personal info.

## ListenBrainz (optional, two separate toggles)

```sh
# Recommendations only: nothing about your listening is sent
NTT_FEATURE_RECOMMENDATIONS=true NTT_LISTENBRAINZ_USER=yourname uv run notracktunes serve

# Scrobbling (token from https://listenbrainz.org/settings/)
NTT_FEATURE_SCROBBLING=true NTT_LISTENBRAINZ_TOKEN=... uv run notracktunes serve
```

- **For you** shows your ListenBrainz "Created for you" playlists (Weekly Jams,
  Weekly Exploration, ...). Tracks are matched to your library by MusicBrainz ID, then
  by title + artist. You can play the ones you have or save them as a playlist. Missing
  tracks get a **Find** button if downloads are enabled.
- **Scrobbling** follows ListenBrainz's rule: a listen counts after half the track or
  4 minutes. Seeking doesn't count. Listens are queued locally first, so offline
  listening is sent later. An invalid token stops sending and shows a warning.
- The token is never returned by the API, shown in the UI, or written to logs.
  Prefer the env var over the config file.

## Sync between devices (optional)

You need [Syncthing](https://syncthing.net/) on each device, sharing your music folder.

```sh
NTT_FEATURE_SYNC=true NTT_DEVICE_NAME=laptop uv run notracktunes serve
# optional, for status + automatic rescans (Syncthing → Actions → Settings → API Key):
NTT_SYNCTHING_API_KEY=...
```

- **Files** are synced by Syncthing. NoTrackTunes only reads Syncthing's local API to
  show status, and rescans your library when Syncthing delivers new files.
- **Playlists, the play queue and play counts** sync through a hidden folder,
  `<music>/.notracktunes/`, inside the folder Syncthing already shares. Each device writes
  only its own file there and merges the others'. The data is a CRDT (Yjs, via
  [pycrdt](https://github.com/jupyter-server/pycrdt)), so edits made offline on several
  devices merge without conflicts or lost changes:
  - Two devices adding to the same playlist → both additions are kept.
  - Plays on two devices → counts add up.
  - Deleting a playlist on one device deletes it everywhere.
  - A playlist entry whose file hasn't arrived yet is kept and appears once the file syncs.
- No central server, account, or custom network protocol. All transport security comes
  from Syncthing (TLS with device authentication), on your LAN or via its relays.
- Every device works fully on its own. Sync just happens whenever devices can reach each other.
- The shared queue means you can continue on another device where you left off.
  If two devices play at the same time, the most recent queue change wins.

Play counts are always kept locally (like any player). They only leave the device
when sync is on, and then only to your own devices.

## Duplicates

**Duplicates** (sidebar) groups likely copies of the same song: same MusicBrainz ID, or
same title + artist with nearly the same length (live versions and remixes of different
length are not grouped). The best copy is pre-selected: lossless, then higher bitrate,
then better tags. **Keep selected** moves the others to a trash folder
(`<music>/.notracktunes-trash/`); **Trash** can restore them. Only "Empty trash"
deletes for good. "Not duplicates" hides a group permanently.

Downloads also try to prevent duplicates. Before queueing, NoTrackTunes warns if you
already have that song, already downloaded it, or (with sync) another device already
queued or downloaded it. You can still choose "Download anyway". Syncthing conflict
copies (`*.sync-conflict-*`) are never added to the library.

## Live playback: remote control, handoff, multi-room

Every browser with NoTrackTunes open is a **player**. The **🔊** button in the player bar shows all of them:
- **Play on** another device: pick it in the menu (phone: the devices button). What's playing moves along (same song, same
  second), and songs you start afterwards play there. Same rule everywhere, whether something is playing or not.
- **Control only:** "🎛 Control …" (phone: the buttons on a device) drives a device without moving anything.
- **Handoff:** the playback position is saved every few seconds (and synced with sync on).
  Open NoTrackTunes elsewhere and click **⏯ Resume … (from laptop)**.
- **Multi-room** (`NTT_FEATURE_MULTIROOM=true`): adds a "Multi-room (Snapcast)" player that
  plays on the server and streams to [Snapcast](https://github.com/badaix/snapcast), which
  plays in sync on all your Snapcast speakers. Needs ffmpeg and this snapserver source:
  `source = tcp://127.0.0.1:4953?name=NoTrackTunes&mode=server`
  (`NTT_SNAPCAST_HOST`/`NTT_SNAPCAST_PORT` to change).

To control one device from another (e.g. phone → laptop), the phone must reach the
laptop's server. Bind to your network with a token and TLS, e.g. with a
[Tailscale](https://tailscale.com/kb/1153/enabling-https) or mkcert certificate:

```sh
NTT_HOST=0.0.0.0 NTT_API_TOKEN=$(openssl rand -hex 32) \
NTT_TLS_CERT=laptop.crt NTT_TLS_KEY=laptop.key uv run notracktunes serve
```

## Your music stays yours

- The core **never writes to your audio files**. It only reads tags (via [mutagen](https://mutagen.readthedocs.io/)).
  Only the optional tagging feature writes, and only on your explicit request.
- The database is just an index plus playlists/queue. Delete it and your music is untouched.
- If a library folder goes missing (e.g. an unmounted drive), its tracks are kept, not purged.

## Security

- Listens on `127.0.0.1` by default. It **refuses** to bind to other addresses without an `api_token` (16+ characters).
- Built-in HTTPS (`https_port`) with a self-signed certificate whose fingerprint is pinned by the phone and by linked
  computers via QR/pairing link; each paired device gets its own revocable token (stored hashed).
- Host-header allowlist (DNS-rebinding protection) and cross-site request blocking, so other websites can't drive your local instance.
- Strict Content-Security-Policy. The UI never injects tag text as HTML.
- Audio is served by track ID only, and paths are re-checked against the library roots.
- Tags are untrusted input: per-file error isolation and length-capped fields.
- Download providers must spawn subprocesses with argv lists, never shell strings (see `providers/base.py`).

## Configuration

| Env var                     | Config key        | Default                 |
|-----------------------------|-------------------|-------------------------|
| `NTT_CONFIG`                | –                 | platform config dir     |
| `NTT_LIBRARY_PATHS`         | `library_paths`   | none (`:`-separated)    |
| `NTT_DATA_DIR`              | `data_dir`        | platform data dir       |
| `NTT_HOST` / `NTT_PORT`     | `host` / `port`   | `127.0.0.1` / `8411`    |
| `NTT_DOWNLOAD_PATH`         | `download_path`   | first library path      |
| `NTT_DOWNLOAD_FORMAT`       | `download_format` | `original` (or `apple`, `m4a`, `mp3`) |
| `NTT_LISTENBRAINZ_USER`     | `listenbrainz_user` | none                  |
| `NTT_LISTENBRAINZ_TOKEN`    | `listenbrainz_token` | none (secret)        |
| `NTT_DEVICE_NAME`           | `device_name`     | hostname                |
| `NTT_SYNC_DIR`              | `sync_dir`        | `<first library>/.notracktunes` |
| `NTT_SYNCTHING_URL`         | `syncthing_url`   | `http://127.0.0.1:8384` |
| `NTT_SYNCTHING_API_KEY`     | `syncthing_api_key` | none (secret)         |
| `NTT_TLS_CERT` / `NTT_TLS_KEY` | `tls_cert` / `tls_key` | none (auto-generated when pairing is enabled) |
| `NTT_HTTPS_PORT` / `NTT_HTTPS_HOST` | `https_port` / `https_host` | off / `0.0.0.0` |
| `NTT_SLSKD_URL` / `NTT_SLSKD_API_KEY` | `slskd_url` / `slskd_api_key` | none (secret key) |
| `NTT_SLSKD_DOWNLOADS_DIR`   | `slskd_downloads_dir` | none                |
| `NTT_SNAPCAST_HOST` / `_PORT` | `snapcast_host` / `snapcast_port` | `127.0.0.1` / `4953` |
| `NTT_API_TOKEN`             | `api_token`       | none                    |
| `NTT_SONOS_PORT`            | `sonos_port`      | `8413` (stream port for Sonos speakers) |
| `NTT_FEATURE_<NAME>`        | `[features]`      | `false` (`downloads`, `auto_tag`, `tagging`, `scrobbling`, `recommendations`, `sync`, `multiroom`, `uploads`, `lyrics_online`, `covers_online`, `podcasts`, `sonos`); `watch_folders` is `true` (local only) |

## Architecture

```
src/notracktunes/
  config.py     file + env config, feature toggles
  db.py         SQLite index (cache of disk + app state)
  scanner.py    read-only incremental library scan
  api.py        HTTP API — the only way UIs touch data
  net.py        shared hardened HTTPS client (retries, size cap, generic UA)
  live.py       live hub (remote control/transfer) + Snapcast multi-room player
  dedupe.py     duplicate detection + restorable trash
  matching.py   fuzzy track identity
  sync.py       CRDT state sync via a Syncthing-shared folder + Syncthing status
  listenbrainz.py  scrobble queue + recommendations (independent)
  tagging.py    MusicBrainz lookup, previewable + reversible tag writes
  downloads.py  job queue: stage -> validate -> move into library -> index
  providers/    pluggable download providers (base.py, ytdlp.py, slskd.py)
  search.py     one search over artists/albums/genres/playlists/songs
  playlist_io.py  playlist import (CSV/M3U/XSPF/text/YouTube) + matching, M3U/CSV export
  stats.py      listening statistics + library health (local only)
  radio.py      offline radio: "more like this" from your own library
  watch.py      watch folders (polling, no extra dependency)
  bulk.py       rename files from tags (+ undo), cover finder
  chapters.py   audiobook chapters (MP4, ID3 CHAP, Vorbis)
  podcasts.py   RSS/Atom feeds, OPML import, episode downloads + positions
  sonos.py      Sonos discovery/control (UPnP) + signed-link stream server
  smart.py      smart-playlist rules -> parameterised SQL
  lyrics.py     .lrc / embedded lyrics, optional LRCLIB fetch
  artwork.py    embedded / folder covers
  pairing.py    self-signed cert, pin, per-device tokens, QR
  links.py      linked computers: pinned client, stream relay, copy jobs
  backup.py     encrypted .nttbackup export/restore
  uploads.py    songs uploaded from the phone
  desktop.py    `notracktunes desktop` window (pywebview)
  web/          dependency-free web UI (no build step)
android/        native Android app (Kotlin, Compose, Media3)
desktop/macos/  native macOS app (Swift, WKWebView)
packaging/      PyInstaller entry points, Linux .desktop file
```

## Development

```sh
uv run pytest
```

## Roadmap

Done: everything above, including the cleaner UI, playlist import/export, tools on the phone, insights and the
equalizer (sections below). Still open:

- **First release v0.2.0** — downloads for Android, macOS, Windows, Linux and a Docker image.
- **Crossfade** between songs (the equalizer/sound settings don't have it yet).
- **iPhone app:** postponed (needs Xcode and an Apple ID).

### Done from the auxiliary ideas

Sleep timer & alarm, home-screen widget, ratings & favourites, offline radio, podcasts & audiobooks, watch folders,
bulk editing, library health fixes, phone folders, Sonos (sections below).

### Auxiliary ideas (maybe later)

- **Transcoding for the phone:** download as smaller Opus/AAC to save space; originals stay lossless.
- **More playback targets:** Chromecast/Google Cast, DLNA/UPnP and AirPlay speakers in the device picker.
- **Guest/party mode:** friends scan a QR code and may only add songs to the queue; the link expires.
- **Multiple users per server:** separate history, stats and playlists per family member.
- **Automatic encrypted backups:** on a schedule, e.g. weekly to a USB drive.
- **Update notice:** opt-in, off by default; only asks GitHub/F-Droid.
- **Accessibility & more languages:** screen-reader labels, larger text, more translations (English and German are done).
- **Widget with recent playlists**, podcast downloads to the phone, crossfade, bulk editing on the phone.

## License

[AGPL-3.0-only](../LICENSE)

## Android app

A native player (`android/`) that streams from your NoTrackTunes server. It provides background playback, lock-screen and notification controls, and Bluetooth/headset buttons. The More tab opens the full web interface for tagging, downloads, settings and the rest.

**Build** (JDK 21 + Android SDK, e.g. `brew install openjdk@21 android-commandlinetools`):

```sh
cd android
JAVA_HOME=/opt/homebrew/opt/openjdk@21 ./gradlew assembleDebug
adb install app/build/outputs/apk/debug/app-debug.apk   # or copy the APK to the phone and open it
```

**Release builds** are minified (≈3 MB) and signed. Put your key in `android/keystore.properties`
(gitignored; `storeFile`, `storePassword`, `keyAlias`, `keyPassword`), then run `./gradlew assembleRelease`.
**Back up the keystore:** Android only installs updates signed with the same key.
Pushing a tag like `v0.2.0` runs `.github/workflows/android-release.yml`, which builds the signed APK
(the key comes from repository secrets) and attaches it with a SHA-256 checksum to a GitHub release.
The APK contains no Google dependency-metadata blob, so it is ready for F-Droid.

**No server?** Tap "Use without a server" to play the music stored on the phone, fully offline. You can connect a server later from the More tab.

**Connect the phone to your server:**

1. On the computer running NoTrackTunes, open ⚙ Settings → "Access from other devices". Choose "This computer and other devices", click Generate for the access token, and save. This section can only be changed from a browser on that computer itself.
2. In the app, enter the address and the token:
   - **WireGuard / home Wi-Fi:** `http://<computer's IP>:8411`, e.g. `http://10.0.0.2:8411`. Plain http is accepted only for private/VPN IP addresses (10.x, 172.16–31.x, 192.168.x, 100.64–127.x, fc00::/7), where the VPN or your own network protects it.
   - **Anything else:** https is required, e.g. `tailscale serve --bg 8411` gives you `https://<machine>.<tailnet>.ts.net`, or put any TLS reverse proxy in front.

The token is encrypted with the Android Keystore and only ever sent to the server you entered.

**Devices (in the full player):**
- **Remote control & play elsewhere:** the phone shows up as a player on your other devices (browser 🔊 menu) and can control them. "Play there" / "Play here" moves playback at the same position. This always works and needs nothing extra.
- **Control another device fully:** while something plays on another device, the big player shows and controls it (seek, skip, volume, its queue).
- **Pick a device, then play:** select a device under Devices and the songs you tap start there.
- **Stay reachable when the app is closed** (More tab, off by default): your computer can still start music on the phone. Shows a silent notification.
- **Multi-room speakers:** only if you enable the optional Snapcast feature; listed separately.

**Also in the app:**
- **Album art** from your files (embedded covers or `cover.jpg`/`folder.jpg` next to the music), also on the lock screen and in the notification. Nothing is looked up online.
- **Downloads** keep running in the background (with a notification), wait for a network and retry. Turn on **"Keep downloaded on this phone"** on a playlist and new songs are fetched automatically.
- **Playlists & queue:** long-press a song (or tap ⋮) for *Play next*, *Add to queue*, *Add to playlist* and *Download*. Playlists can be created, renamed, reordered and deleted; the queue can be reordered and cleared.
- **Browse** by songs, albums, artists and genres.
- **Volume:** the player has a volume slider (the phone's media volume), and **Devices** has a volume slider for each of your other devices.
- **Android Auto / system media browser:** browse playlists, albums, artists and downloaded songs from the car.
- **Volume leveling (ReplayGain):** off, per song or per album (More tab; in the web UI under ⚙ Settings → Playback). Uses the ReplayGain tags in your files, never amplifies, never clips. Playback is gapless where the files carry encoder delay info (MP3 LAME/AAC/FLAC/Opus).
- The web interface in the **More** tab hides its own player and hands playback to the app.

### Encrypted access & pairing (QR code)

In ⚙ **Settings → Encrypted access & paired devices** (on the computer itself) click **Turn on encrypted access**.
NoTrackTunes creates its own certificate on your computer and opens an extra HTTPS port (8412) next to the normal one.
Then **Show pairing QR code** and scan it in the app (**Connect → Scan pairing QR code**, or with the phone's camera app).

- The QR code holds the address, a **new token just for that device** and the certificate's fingerprint. The app trusts
  exactly that certificate (pinning), so no certificate authority or domain is needed — and nobody can impersonate your server.
- Every paired device is listed with when it was last used. **Remove** locks that one device out; the others keep working.
- A paired device can use the library but can't pair or remove other devices. Pairing is only possible from the computer.
- The main token (Settings → Access from other devices) still works, e.g. for the web interface on other computers.


### Backup

⚙ **Settings → Backup** saves playlists, play counts, listening history and the queue into one encrypted
`.nttbackup` file (AES-256-GCM, key derived from your passphrase with scrypt). Music files aren't included.
Restoring shows what it will do first, merges instead of overwriting, and also works on another computer:
songs are matched by path inside the music folder, MusicBrainz id, or artist + title.

### Phone ↔ server sync

- Plays and playlist edits made on the phone while the server is unreachable are kept and sent later.
  Playlist edits are **merged** (your additions/removals are applied to the server's current list), so changes made
  elsewhere in the meantime aren't lost.
- **More → Upload this phone's music to the server** copies songs that only exist on the phone into your library
  (`Uploads/Artist/Album` in the download folder). Songs the server already has are skipped. Needs
  **Uploads from your phone** turned on in ⚙ Settings (off by default).

### Smart playlists

Sidebar → **Smart playlists +**: combine rules (artist, album, genre, year, length, play count, *added in the last N days*,
*last played more than N days ago / never*, …), pick an order (random, most played, recently added, …) and an optional
limit. The live preview shows how many songs match. Smart playlists update themselves; they also appear in the app's
Playlists tab (play, shuffle, download). "Save as playlist" freezes the current songs into a normal playlist.

### Lyrics

🎤 in the web player, **Lyrics** in the app's big player. Lyrics come only from your files: a `.lrc` file with the same
name next to the song, or lyrics embedded in the tags (ID3 USLT/SYLT, Vorbis `LYRICS`, MP4 `©lyr`). Synced lyrics follow
the music (tap a line to jump there). Downloaded songs keep their lyrics on the phone.

Optional, off by default: turn on **Lyrics from LRCLIB** (`lyrics_online`) in Settings. When a song has no lyrics of its
own, NoTrackTunes asks [LRCLIB](https://lrclib.net) (free, open, no account) once, sending only artist, title, album and
length, and saves the answer as a `.lrc` next to the song (or in the data folder if the music folder isn't writable).
After that it works offline. Songs LRCLIB doesn't know are asked again after two weeks at the earliest, or right away
with **Search LRCLIB again** in the lyrics view.

Lyrics show in the web player (also in the Mac/Windows/Linux apps), in the app's big player, in the app's remote player
(for a song playing on another device; tapping a line seeks there), and for songs streamed from a linked computer.

### Soulseek (via slskd)

If you run [slskd](https://github.com/slskd/slskd), add it in ⚙ Settings → Downloads (address, API key, and the folder
slskd saves finished downloads to). "Soulseek" then appears next to yt-dlp in Downloads. Results prefer peers with a free
slot and lossless files; finished files are checked like every other download before entering your library.
**Privacy:** Soulseek is peer-to-peer — other users can see your Soulseek name, your IP address (unless slskd runs behind
a VPN), and what you search for and download. NoTrackTunes itself only talks to your slskd.

## Layout

The web sidebar shows the everyday views; *Duplicates, Downloads, Tag history, Sync* and *Rescan* sit under the
collapsible **Tools** group. Settings has tabs — **General** (music folders, playback), **Features**, **Phones & computers**
(pairing, linked computers) and **Advanced** (network access, backup, settings file). The app's *More* tab is grouped into
Server, Tools, Music on this phone, Sound and a folded **Advanced** section.

## Library cleanup

**Tools → 🧹 Library cleanup** goes through the whole library in one pass, shows everything it would change, and only
acts when you click **Apply** (every step can be switched off, every single item unticked). It runs in the background.

| Step | What it does |
|---|---|
| Junk files | `.DS_Store`, `Thumbs.db`, `desktop.ini`, macOS `._` copies, unfinished downloads (`.part`, `.crdownload`, …) → trash |
| Unreadable files | files that aren't readable audio → trash |
| Duplicates | the same song several times, also in different formats: the best copy stays (lossless, then bitrate, then tags); playlists, queue, play counts and ratings move over to it; the others → trash |
| Playlists | every playlist file in the library — **M3U, M3U8, PLS, WPL, ZPL, ASX, XSPF and iTunes/Music `Library.xml`** (all its playlists) — with absolute, relative, `file://` or Windows paths (`C:\Music\…`), even from another computer. The same playlist in several files or formats (same name, or ≥ 90 % the same songs) becomes **one** playlist without repeats; songs that aren't in the library are remembered. Optional: save them as clean `.m3u8` files in a `Playlists` folder (relative paths), old files → trash |
| Tags | local only: album artist where an album lacks it, track number / artist / title from the file name of untagged files (`03 - Artist - Title.mp3`), stray spaces |
| Covers from Music.app | covers iTunes/Music.app kept in its artwork cache (`.itc`) → `cover.jpg` next to the songs (needs a *Library.xml* export, see below) |
| Non-music | videos, comics/books (`.cbz`, `.cbr`, `.pdf`, `.epub`), iPhone apps (`.ipa`), ringtones (`.m4r`) and DRM songs (`.m4p`) → own top folders `Videos`, `Books & comics`, `Apps`, `Ringtones`, `Protected (DRM)` |
| Organize folders | `Album artist/Album/01 Title.ext` (pattern editable; several discs → `1-01 Title`); compilations → `Compilations/Album`, audiobooks (`.m4b`, genre Audiobook) → `Audiobooks/Author/Book`, no album → `Artist/Unknown album`; lyrics (`.lrc`) and folder covers move along. Files with too few tags stay where they are |
| Empty folders | folders with nothing (or only junk) in them are removed |
| Missing covers | with *Find missing covers online* on: afterwards, look up covers |

Nothing is deleted: removed files go to the restorable trash (**Duplicates** page, *Empty trash* deletes for real),
renames and tag changes can be undone under **Bulk changes & undo**. Everything happens on your computer.
**iTunes / Music.app folders** are recognised (library database, artwork cache). A warning asks whether you still
use Music.app with the folder; while that's ticked, everything that moves or trashes songs is greyed out (Music.app
would show them as missing). Music.app's own files are never touched. Moving away from Music.app: first
*File → Library → Export Library…* into the folder, then scan — that brings its playlists and covers over.
A playlist file that contains most of the library (an export, not a real playlist) is shown but not ticked.

**How messy is my library?** `uv run python scripts/library_report.py /path/to/Music` prints a read-only summary
(file types, structure, likely duplicates, playlist paths that work or not, covers, missing tags) with **no file names**,
so it's safe to share. `--examples` adds a few example paths for you, `--json` gives machine-readable output.

**Formats:** MP3, FLAC, Ogg/Opus, M4A/AAC/ALAC, WAV, AIFF, APE, WavPack, **WMA, Musepack, TTA, DSD (DSF/DFF), Speex**.
Formats browsers and phones can't play (WMA, APE, WavPack, Musepack, TTA, DSD, AIFF) are converted to FLAC on the fly
(lossless, cached up to 2 GB in the data folder, your files stay as they are), so they play everywhere and seeking works.

## Song lists

Click a column header (Title, Artist, Album, Time, Plays, Rating, #) to sort; click again to reverse, a third time for the
original order (the queue keeps its order). The bar under the list shows how many songs are shown and their total length.
*Tag history* and *Bulk changes & undo* have a **Clear** button (files and tags stay as they are; only the undo list goes).

## Album covers

Albums without a cover: **🖼 Find missing covers** on the Albums page, or **🖼 Find cover** on an album's page. It needs the
feature *Find missing covers online* (asks MusicBrainz + Cover Art Archive, saves `cover.jpg` next to the songs). It runs in
the background, so playback keeps going, and lists per album what happened (saved / not found / no image there).
It also tries the name without "(Deluxe Edition)", "[2010]", "CD1" and albums spread over several folders.
**🖼 Choose cover image…** on an album's page uses a JPEG/PNG from your computer instead (no internet needed).

Editing tags (song menu → *Edit tags / MusicBrainz…*, or select songs → *✎ Edit tags…*) needs the feature *Tagging*;
without it, these items tell you where to turn it on.

## Search

One search box finds everything at once — artists, albums, genres, playlists (also smart ones) and songs — in the web UI
(except on the Settings page) and on the Library, Albums and Playlists tabs in the app. Case and accents don't matter ("beyonce" finds "Beyoncé"), every word must match somewhere
("radiohead ok" finds the album *OK Computer*), and the best matches come first. In the app it also works offline.

## Playlist import & export

**⤓** next to *Playlists* in the web UI (or *Playlists → Import playlist* / *More → Tools* in the app):

- **Files:** CSV (Spotify via [exportify.net](https://exportify.net), TuneMyMusic, Soundiiz, Apple Music or Deezer
  exports — any CSV with a title and artist column), M3U/M3U8, XSPF, or a text file with “Artist - Title” per line.
  Files are read on your computer only.
- **Links:** public YouTube / YouTube Music playlists (needs the Downloads feature; yt-dlp asks YouTube for the song list).
  Spotify/Apple Music/Deezer links can't be read without their accounts/APIs — export them as CSV instead.
- You see which songs were found in your library (by path, artist + title, or a unique title with a similar length)
  before the playlist is created. Missing songs are remembered with the playlist: **Look again** later, or let
  NoTrackTunes **download the missing ones** (best match on YouTube / Soulseek); they're put in the right place when done.
- **Export** any playlist as M3U (works in most players) or CSV (for importing elsewhere).

## Insights

**Insights** in the sidebar (app: *More → Tools → Insights*). Everything is calculated locally from your play history:
top artists, songs, albums and genres for 7/30 days, a year or all time, listening time, day streaks, when you listen
(hour / weekday), plays per day, and **Rediscover** — songs you played a lot but not in the last 3 months.
*Your library* shows formats, quality (lossless / bitrate), genres, songs added per month and library health:
missing tags, albums without a cover, low-bitrate files and the same artist spelled differently.

## Equalizer & sound

🎚 in the web player bar, *More → Sound → Equalizer & sound* in the app: 10-band equalizer with presets (Rock, Pop,
Jazz, Classical, Vocal, Podcast…), bass boost, volume boost, playback speed and mono. The app keeps **separate settings
for the phone speaker, headphones and Bluetooth** and switches automatically; in the browser/desktop app they're per
browser. Mono applies from the next song in the app. All of it is local; volume leveling (ReplayGain) stays separate.

## Tools on the phone

*More → Tools* in the app: download music (YouTube / Soulseek, when Downloads is on), import playlists, new/edit smart
playlists (also *Edit* on a smart playlist), find duplicates (trash the extra copies, restorable), and **Edit tags**
from a song's long-press menu (MusicBrainz lookup incl. genre, or by hand; undo in the web UI's Tag history).

## Desktop apps

- **macOS:** a native app (Swift): its own window, a ♪ menu in the menu bar, media keys and Now Playing in Control Center.
  It starts the engine if it isn't running and stops it when you quit; closing the window keeps the music playing.
  Build: `desktop/macos/build.sh` (uses an installed `notracktunes`) or `desktop/macos/build.sh --with-engine`
  (self-contained, ~50 MB). Needs only the Xcode Command Line Tools. The app is ad-hoc signed, not notarized: if macOS says it
  is *damaged* or *can't be opened*, run `xattr -dr com.apple.quarantine /Applications/NoTrackTunes.app` once (or System Settings →
  Privacy & Security → Open Anyway). The download is for Apple Silicon Macs; on an Intel Mac build it yourself.
- **Windows / Linux:** `notracktunes desktop` opens NoTrackTunes in its own window (install with
  `uv tool install 'notracktunes[desktop]'`). Windows uses the built-in WebView2, Linux uses Qt WebEngine from pip.
  Ready-made downloads for all three systems are built by `.github/workflows/desktop-release.yml` when you push a version tag.

**Language:** English or German (Deutsch) in the web interface, the desktop apps and the phone app. It follows your system language; change it in ⚙ Settings → General → Look (phone: More → Appearance & language).

The desktop apps look like a music app: the player sits at the top (controls, a centred display with title and
progress), the sidebar has *Library → Recently added, Artists, Albums, Songs, Genres*, albums are big covers, and every
album and artist has its own page (cover, Play / Shuffle / Radio, the songs; an artist's albums). The device menu says
**This computer**. In a browser you get the compact classic layout.

**Look** (⚙ Settings → General → Look, saved per browser / app window):
- **Layout:** *Music app* (above), *Clear* (the music look with less on screen: no track-number and play-count columns,
  bigger rows, selection boxes, stars and ⋯ only on hover, bigger covers) or *Classic* (compact lists, player at the bottom).
- **Theme:** System, Dark or Light. **Colour:** the layout's default, 8 colours or any own colour.

The apps have the NoTrackTunes logo (green note) as their icon; the browser tab shows it too.

## Linked devices: stream and copy between your computers

Link two computers running NoTrackTunes (e.g. laptop and desktop) to play each other's music and copy files across:

1. On the computer **with** the music: ⚙ Settings → Encrypted access → turn it on → **Show pairing QR code** → **Copy link**.
2. On the other computer: ⚙ Settings → **Linked devices** → paste the link → **Link**.
3. The linked computer appears in the sidebar under **Linked devices**: ▶ streams a song from it, ⬇ copies one song,
   **Copy everything I don't have** copies all songs missing here (into `Linked/<name>` in your download folder).
   Copied files are checked like downloads; songs you already have are skipped.

The connection is encrypted and pinned to that computer's certificate (checked before the token is sent). For both
directions, link each computer to the other. Unlinking keeps the songs already copied; removing the pairing on the
other computer locks this link out. Your phone streams from your server as before (pair it by QR).

## Ratings & favourites

♡ and ☆☆☆☆☆ next to every song in the web UI, ♡ / ☆ Rate in the app's player and in a song's long-press menu.
**❤ Favourites** is in the web sidebar and the app's Playlists tab. Smart playlists can use *rating* and *loved*
(e.g. "rating at least 4"). With sync on, ratings follow you to your other devices (newest change wins).

## Offline radio

*📻 Start radio* on any song, *Artist radio* / *Genre radio* on an artist or genre, *Favourites mix*: a mix of similar
songs from **your own library** — same artist, genre and era, songs you usually play together, your favourites and
ratings — with some variety and no artist repeated too often. It keeps going: more songs are added as it plays.
Works without internet, and in the app even without a server (offline mode).

## Sleep timer & alarm

- **Sleep timer:** 🌙 in the web player bar or the app's big player: stop in 15–90 minutes (fading out over the last
  30 seconds) or at the end of the current song.
- **Wake up to music (app):** *More → Sleep & alarm*: a time, every day or once, and what to play (favourites,
  a playlist, a smart playlist or shuffle). It starts quietly and gets louder over a minute, with a screen over the lock
  screen (I'm awake / Snooze 10 minutes / Stop). If the server can't be reached it plays your downloaded songs or the
  phone's own music. Shown in the status bar like any alarm.

## Home-screen widget (Android)

Long-press your home screen → *Widgets* → NoTrackTunes: cover, title and previous / play-pause / next. Play also
works when the app isn't running (it continues your last queue, like the Play button on headphones).

## Podcasts & audiobooks

- **Podcasts** (feature `podcasts`, off by default): *🎙 Podcasts* in the sidebar / the app's Playlists tab. Paste a
  feed (RSS) link or import an OPML file from your old podcast app. Feeds are checked every 6 hours; episodes are
  downloaded to the server (optionally the newest one automatically) — not into your music folders — and remember
  where you stopped, on every device. Only public internet hosts are contacted.
- **Audiobooks and long mixes:** every file longer than 20 minutes remembers its position (on the phone and the
  server, so you can switch devices). *Continue listening* lists them. Chapters (M4B/MP4, MP3 CHAP, Vorbis) show up as
  📖 in the web player. Playback speed: 🎚 Equalizer & sound.

## Watch folders

On by default (no network involved): new, changed or removed songs in your music folders show up within seconds,
in the web UI and the app, without *Rescan library*. On the phone, music copied to any folder appears by itself too.

## Bulk editing & library health

- **Select songs** with the boxes in the web song list (Shift-click for a range, or the box in the header for all) →
  rate, favourite, add to queue / playlist, **Edit tags…** (artist, album artist, album, genre, year for all of them) or
  **Rename files…** from their tags with a pattern like `{albumartist}/{album}/{track:02} {title}` and a live preview.
  Renames stay inside your music folder, never overwrite anything and move `.lrc` lyrics along.
- **Undo:** *Tools → Bulk changes & undo* reverts a whole tag edit or rename batch.
- **Library health** (Insights → Your library): one click picks the right spelling of an artist ("Beatles" vs
  "The Beatles"), *Find missing covers online* (feature `covers_online`: MusicBrainz + Cover Art Archive, saved as
  `cover.jpg` next to the songs), files that can't be read, missing tags, low-bitrate songs.

## Phone app: like a local music player

Also without a server ("Use without a server"), the app works like a local player such as Fossify Music:
- **Sorting:** the ⇅ button on Songs (title, artist, album, year, length, recently added, most played, rating) and
  Albums (artist, title, year, recently added, number of songs), with *Reverse order*. Remembered.
- **Albums as a grid of covers** (or a list: ⇅ → Show as list); covers come from the server or from the phone's files.
  An artist's page shows their albums: tap one to see just its songs.
- **Shuffle and repeat** (all / this song) in the big player.
- **Songs on the phone:** long-press → *Share…*, *Properties* (file, size, bitrate, type, date added) or
  *Delete from phone…* (Android asks once more).
- Plus folders, sleep timer, equalizer, widget, lock-screen and headset controls, gapless playback (see the other sections).
- **No server needed, ever:** "Use without a server" works fully offline. With a server, when it can't be reached the app
  switches to the phone's own music by itself (downloaded songs included) and back again when the server returns.
  The notice about it can be closed (✕) or turned off ("Don't show again").
- **Tools to your liking:** More → Tools → *Choose tools…* shows or hides each tool.
- **Theme & language:** More → Appearance & language: System / Light / Dark / Black (OLED), 8 colours or the wallpaper's
  colours (Android 12+), and **English or German** (Deutsch; "System" follows the phone's language).

## Phone folders

The app shows the music from **every folder** on the phone (internal storage and SD card), like a local music player:
*Library → Folders* lists them (and your server's folders), with songs per folder. Long-press a folder to hide it;
*More → Music folders on this phone* has the hidden folders, "include all audio" (recordings, podcasts, audiobooks
that Android doesn't count as music), "skip short files" and a rescan.

## Sonos

Turn on *Sonos speakers* in ⚙ Settings → Features. Your Sonos rooms (and groups) then appear under **Speakers** in the
🔊 menu (web) and *Devices* (app): pick one and play, pause, skip, seek and change the volume from NoTrackTunes; what
you start in the Sonos app takes over as usual. It all stays on your home network: Sonos fetches each song from a
small stream server on port 8413 (`sonos_port`) that only serves single songs through secret, expiring links (formats
Sonos can't play are converted to FLAC on the fly). The computer running NoTrackTunes and the speakers must be on the
same network, and a firewall must allow port 8413.

