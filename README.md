<div align="center">

# NoTrackTunes

**Your music, your devices, no tracking.**

A free, open-source music player for your own music collection. It works fully offline,
on your computer and your phone, and nothing leaves your devices unless you switch it on.

[![Download for Android](https://img.shields.io/badge/Android-Download%20APK-3FA57A?logo=android&logoColor=white)](https://github.com/wintercarrot/NoTrackTunes/releases/latest/download/NoTrackTunes-Android.apk)
[![Download for macOS](https://img.shields.io/badge/macOS-Download-3FA57A?logo=apple&logoColor=white)](https://github.com/wintercarrot/NoTrackTunes/releases/latest/download/NoTrackTunes-macOS.zip)
[![Download for Windows](https://img.shields.io/badge/Windows-Download-3FA57A?logo=windows&logoColor=white)](https://github.com/wintercarrot/NoTrackTunes/releases/latest/download/NoTrackTunes-Windows.zip)
[![Download for Linux](https://img.shields.io/badge/Linux-Download-3FA57A?logo=linux&logoColor=white)](https://github.com/wintercarrot/NoTrackTunes/releases/latest/download/NoTrackTunes-Linux.tar.gz)

[![Support on Ko-fi](https://img.shields.io/badge/Support%20me%20on-Ko--fi-FF5E5B?logo=kofi&logoColor=white)](https://ko-fi.com/wintercarrot)
&nbsp;[![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue)](LICENSE)

</div>

---

## Why NoTrackTunes?

- 🔒 **Private by default.** No accounts, no ads, no telemetry. Every online feature is off until you turn it on.
- 📴 **Works offline.** A folder of music is all you need — on the phone even without any server.
- 📱💻 **All your devices.** Android, macOS, Windows, Linux and any browser. Start a song on one, continue on another.
- 🎵 **A real music player.** Albums with covers, artists, folders, playlists, smart playlists, lyrics, equalizer,
  sleep timer, alarm, widget, ratings, offline radio, podcasts and audiobooks.
- 🧹 **Library cleanup.** One pass over a messy library: junk, duplicates, playlists in every format merged, tags, tidy album folders — previewed, undoable.
- 🧰 **Tools for your library.** Fix tags with MusicBrainz, find duplicates and missing covers, rename files,
  import playlists from Spotify & co., download music (YouTube, Soulseek) — each optional.
- 🔊 **Speakers.** Sonos and Snapcast multi-room, controlled from any device.
- 🎨 **Your look.** Three desktop layouts (Music app, Clear, Classic), light/dark (and black on the phone), any accent colour.
- 🌍 **English and German.**

## Download

| Platform | Download | Notes |
|---|---|---|
| **Android** 8+ | [NoTrackTunes-Android.apk](https://github.com/wintercarrot/NoTrackTunes/releases/latest/download/NoTrackTunes-Android.apk) | Open the file on your phone and allow installing. Works on its own or with a server. |
| **macOS** 13+ | [NoTrackTunes-macOS.zip](https://github.com/wintercarrot/NoTrackTunes/releases/latest/download/NoTrackTunes-macOS.zip) | Apple Silicon (M1 or newer). Unzip, move to Applications. macOS says *“damaged”* or *“can't be opened”*? That's because it isn't notarized by Apple: run `xattr -dr com.apple.quarantine /Applications/NoTrackTunes.app` in Terminal once, or System Settings → Privacy & Security → **Open Anyway**. |
| **Windows** 10/11 | [NoTrackTunes-Windows.zip](https://github.com/wintercarrot/NoTrackTunes/releases/latest/download/NoTrackTunes-Windows.zip) | Unzip, run `notracktunes-desktop.exe`. |
| **Linux** | [NoTrackTunes-Linux.tar.gz](https://github.com/wintercarrot/NoTrackTunes/releases/latest/download/NoTrackTunes-Linux.tar.gz) | Unpack, run `notracktunes-desktop`. |
| **Server / NAS** | [Docker](docs/docker.md) · [Python](docs/guide.md#quick-start) | `docker pull ghcr.io/wintercarrot/notracktunes` or `uv tool install git+https://github.com/wintercarrot/NoTrackTunes`. |

All downloads: [Releases](https://github.com/wintercarrot/NoTrackTunes/releases) (each with a SHA-256 checksum).

## Getting started

1. **Computer:** open the app and pick your music folder. That's it.
2. **Phone:** open the app and either tap **Use without a server** (plays the phone's own music) or connect to your
   computer: in the computer app, **⚙ Settings → Phones & computers** shows a QR code to scan.
3. **More features:** ⚙ Settings → Features. Everything there is optional and explained before you turn it on.

## Privacy at a glance

With every feature off, NoTrackTunes makes **no internet connections at all**. When you turn one on, only that one
service is contacted, with as little data as possible:

| Feature | Talks to | Sends |
|---|---|---|
| Downloads | YouTube / your Soulseek client | your search |
| Tagging, covers | MusicBrainz, Cover Art Archive | the song/album you look up |
| Lyrics online | LRCLIB | artist + title of that song |
| Scrobbling / recommendations | ListenBrainz | what you play / your user name |
| Podcasts | the feeds you add | a normal feed request |
| Sync, Sonos, multi-room | only your own devices | — |

Details: [Privacy](docs/guide.md#privacy) · [Security](docs/guide.md#security)

## Documentation

- 📖 **[Full guide](docs/guide.md)** — every feature, settings, configuration
- 📱 [Android app](docs/guide.md#android-app) · 💻 [Desktop apps](docs/guide.md#desktop-apps) · 🐳 [Docker](docs/docker.md) · 🔗 [Linked devices](docs/guide.md#linked-devices-stream-and-copy-between-your-computers)
- 🛠 [Architecture](docs/guide.md#architecture) · [Development](docs/guide.md#development) · [Roadmap](docs/guide.md#roadmap)

## Support

NoTrackTunes is free and stays free. If you like it, you can buy me a coffee on
**[Ko-fi](https://ko-fi.com/wintercarrot)** ☕ — or simply report bugs and ideas in
[Issues](https://github.com/wintercarrot/NoTrackTunes/issues).

## License

[AGPL-3.0-only](LICENSE). Only use downloads for content you have the right to download.
