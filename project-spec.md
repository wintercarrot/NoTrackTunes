# Project Spec: FOSS Privacy-First Music Streamer/Downloader

## One-line summary
An all-in-one, privacy-respecting, open-source music application that can stream, download, tag, and recommend music, usable as a single local-first app (no mandatory server) with optional multi-device sync. Every major feature (downloading, tagging, recommendations) must be independently toggleable, so it works equally well for someone with an existing curated library who just wants a player as for someone who wants full automated acquisition.

## Core principles
- **Privacy-first**: no telemetry, no forced accounts, no third-party analytics. Any external calls (recommendation APIs, metadata lookups) must be explicit, optional, and documented.
- **Local-first**: the app must be fully functional offline, with just a local music folder and no server. Server/sync is additive, never required.
- **Modular, not monolithic**: downloading, tagging/metadata, and recommendations are separate, independently disable-able subsystems — not baked into the core playback/library path.
- **No lock-in**: library is just files + standard tags on disk. Uninstalling the app should never strand the user's music or metadata.

## Functional requirements

### 1. Library & playback (always on, no dependencies)
- Scan and index a local folder (or several) of existing audio files.
- Must work correctly with zero network access and zero downloading/tagging/recs features enabled — this is the baseline mode.
- Read existing tags/metadata as-is; never require re-tagging to use the library.
- Standard player: queue, playlists, search/filter by tag fields (artist/album/genre/etc.).

### 2. Downloading (optional subsystem, user-toggleable)
- Pluggable "provider" interface — don't hardcode one source. Initial providers: yt-dlp, Soulseek (via slskd API). Bandcamp etc. can be added later without touching core code.
- Can run on server and/or on-device (phone/desktop) depending on where the user enables it.
- Must be fully disable-able — app should hide/ignore all download UI and background jobs if off.
- Downloaded files land in the same local library structure as manually-added files (no special "managed" vs "manual" distinction the user has to think about).

### 3. Tagging/metadata (optional subsystem, user-toggleable)
- Uses MusicBrainz (or similar open metadata source) for lookups — only when enabled.
- Never silently overwrites existing tags; this is opt-in and should be previewable/reversible.
- Fully disable-able for users who already have a curated, correctly-tagged library and don't want the app touching it.

### 4. Recommendations (optional subsystem, user-toggleable)
- Based on ListenBrainz (open, privacy-respecting scrobbling/recommendation service) rather than closed platforms like Last.fm.
- Scrobbling itself must be opt-in and separate from "see recommendations" — a user might want recs without sending listening data anywhere, or vice versa.
- Fully disable-able — app should function with zero scrobbling/recommendation activity for users who "just want a player + downloader."

### 5. Sync (optional, only relevant with 2+ devices)
- Two distinct sync concerns, solved separately:
  - **File sync**: actual audio files between devices. Delegate to Syncthing (via its HTTP API) rather than reinventing file transfer.
  - **State sync**: play queues, "wanted"/wishlist items, download job state, play counts, per-device toggles — needs conflict-free merging since devices may be offline and both edit state independently. Use a CRDT library (e.g. Automerge or Yjs) rather than last-write-wins or a custom diff/merge scheme.
- No device should require a central server to function solo; sync activates opportunistically when devices are reachable (LAN or configured relay).

## Platform targets (priority order)
1. Desktop (Linux first, since primary dev target; Win/Mac as stretch)
2. Server mode (headless, same core engine, Dockerized, with a web UI)
3. Mobile (phone) — later phase; needs native handling for background audio playback and lock-screen controls regardless of chosen framework.

## Architecture guidance
- Single core "engine" (library index, playback logic, provider interfaces, sync logic) reused across all platforms rather than reimplemented per-platform.
- Web UI as the primary interface for desktop + server (also usable as the "browser interface for PCs" requirement) — avoids building a separate native UI for every OS.
- Engine exposes a local HTTP/API layer; all UIs (web, desktop wrapper, mobile) are clients of that API, never directly touching the library/database.
- Config via file/env vars from day one — no hardcoded paths, secrets, or user-specific assumptions, to keep public distribution viable without rework.

## Security requirements
- Treat all downloaded files and their embedded metadata as untrusted input (malformed tags, embedded images, etc. are a known attack surface for media apps) — use well-vetted parsing libraries rather than hand-rolled parsers.
- Run download-provider processes (yt-dlp, Soulseek client) sandboxed/unprivileged where possible; never construct shell commands via unsanitized string interpolation (filenames, search queries).
- TLS for any network traffic between devices (sync, remote server access).
- No custom-rolled crypto/auth for sync — use established libraries/protocols.
- No forced telemetry; any optional external call (metadata lookup, recommendations, scrobbling) must be clearly gated behind the relevant toggle and documented in the README.

## Distribution/project goals
- Primary use case: personal use by the author.
- Secondary goal: public FOSS release, so decisions below are made with that in mind even though initial development is solo:
  - Public repo from the start, license decided on day one (AGPL-3.0 is the typical choice for self-hosted FOSS to prevent closed SaaS forks; alternative: MIT/Apache if that's not a concern).
  - Dockerized server/engine early — this is the main adoption path for self-hosted FOSS audiences.
  - No hardcoded assumptions about the author's own setup/paths/accounts.

## Explicit non-goals (for now)
- Multi-user accounts/permissions — out of scope until there's a concrete need beyond the author's own use.
- Full mobile app polish, multi-OS desktop installers, elaborate onboarding/branding — not priorities until the core single-device experience (library + optional download/tag/recs, toggle-able) is solid.

## Suggested build order
1. Core engine: local library scan + playback, works fully offline with all optional subsystems off.
2. Provider interface + one working download provider (yt-dlp or Soulseek).
3. Tagging subsystem (MusicBrainz), toggleable, non-destructive.
4. Recommendations subsystem (ListenBrainz), toggleable, scrobbling separate from recs.
5. Web UI on top of the engine's API; Dockerize server mode.
6. Sync: Syncthing for files, CRDT-based state sync for queues/wishlists/etc.
7. Mobile client against the same API.
