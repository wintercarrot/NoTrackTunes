# Running NoTrackTunes with Docker

The Docker image runs the **server** (engine + web interface). Phones and computers then connect to it.
It works on any Linux box or NAS with Docker (amd64 and arm64, e.g. Raspberry Pi 4/5, Synology, Unraid, TrueNAS).

Image: `ghcr.io/wintercarrot/notracktunes` — tags `latest`, `0.2`, `0.2.0`, … (built from this repo by GitHub Actions).

## Quick start (Docker Compose)

```sh
mkdir notracktunes && cd notracktunes
curl -LO https://raw.githubusercontent.com/wintercarrot/NoTrackTunes/main/docker-compose.example.yml
mv docker-compose.example.yml docker-compose.yml
# edit the music path in docker-compose.yml, then:
echo "NTT_API_TOKEN=$(openssl rand -hex 32)" > .env
docker compose up -d
```

Open <http://localhost:8411> on the server and log in with the token from `.env`
(`cat .env`). The library is scanned on start and watched for changes.

## Plain `docker run`

```sh
docker run -d --name notracktunes --restart unless-stopped \
  -p 127.0.0.1:8411:8411 \
  -e NTT_API_TOKEN="$(openssl rand -hex 32)" \
  -v /path/to/music:/music:ro \
  -v notracktunes-data:/data \
  --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges:true \
  ghcr.io/wintercarrot/notracktunes:latest
```

## Volumes

| Path in the container | What | Notes |
|---|---|---|
| `/music` | your music | Read-only (`:ro`) is safest. Remove `:ro` if you use downloads, tagging, phone uploads, bulk rename or the duplicate trash. Several folders: mount each (e.g. `/music/a`, `/music/b`) and set `NTT_LIBRARY_PATHS=/music/a:/music/b`. |
| `/data` | database, `config.toml` (in-app settings), covers cache, pairing certificate, podcasts | Back this up. |

The container runs as user id **10001**. With a read-write music mount, that user needs write access
(`chown -R 10001 /path/to/music`, or run with `--user $(id -u):$(id -g)` and make `/data` writable for that user).

## Settings

Everything in the web UI under **⚙ Settings** works and is saved to `/data/config.toml`.
Environment variables override it (shown with 🔒 in the UI). The most useful ones:

| Variable | Default | Meaning |
|---|---|---|
| `NTT_API_TOKEN` | — (required) | Login token; at least 16 characters. The server refuses to listen on the network without it. |
| `NTT_DEVICE_NAME` | host name | Name shown to phones and other computers. |
| `NTT_LIBRARY_PATHS` | `/music` | Music folders, separated by `:`. |
| `NTT_DOWNLOAD_PATH` | first library folder | Where downloads go. |
| `NTT_HTTPS_PORT` | off | Built-in HTTPS listener (self-signed, pinned through the QR code) for phones. |
| `NTT_ADVERTISE_ADDRESSES` | auto | Addresses put into the pairing QR code, e.g. `192.168.1.20,nas.local`. **Needed in Docker** (the container only sees its internal IP). |
| `NTT_SONOS_PORT` | `8413` | Port Sonos speakers fetch songs from (feature `sonos`). |
| `NTT_FEATURE_<NAME>` | off | `true` turns a feature on: `DOWNLOADS`, `TAGGING`, `LYRICS_ONLINE`, `PODCASTS`, `SCROBBLING`, `RECOMMENDATIONS`, `COVERS_ONLINE`, `SYNC`, `UPLOADS`, `SONOS`, `MULTIROOM` (Snapcast) |
| `NTT_LISTENBRAINZ_TOKEN`, `NTT_LISTENBRAINZ_USER` | — | For scrobbling / recommendations. |

All options: [`config.example.toml`](../config.example.toml) (every key `foo` can be set as `NTT_FOO`).

## Connecting the phone

Two ways:

1. **Built-in HTTPS (recommended on a home network).** Add to the compose file:
   ```yaml
   ports: ["8411:8411", "8412:8412"]
   environment:
     NTT_HTTPS_PORT: "8412"
     NTT_ADVERTISE_ADDRESSES: "192.168.1.20"   # the server's LAN IP
   ```
   Then **⚙ Settings → Phones & computers → Pair a new device** shows a QR code (or click **Turn on encrypted access** there instead of setting `NTT_HTTPS_PORT`); scan it in the app. The phone pins the
   server's certificate, so nobody in between can listen in, and gets its own token you can revoke.
   Keep the mapping the same on both sides (`8412:8412`), because the QR code contains the container's port.
2. **Behind your reverse proxy** (Caddy, Traefik, nginx) with a real certificate: proxy to port 8411
   and enter `https://music.example.com` plus the token in the app. Forward WebSockets (`/api/live`) too.
   Example for Caddy:
   ```
   music.example.com {
       reverse_proxy notracktunes:8411
   }
   ```

Plain `http://` from the phone only works to private addresses (home network/VPN); the app refuses it otherwise.

## Speakers (Sonos, Snapcast)

Sonos discovery uses multicast (SSDP), which does not pass Docker's bridge network. Use host networking:

```yaml
    network_mode: host      # replaces "ports:"
    environment:
      NTT_HOST: "0.0.0.0"
      NTT_FEATURE_SONOS: "true"
```

## Updating

```sh
docker compose pull && docker compose up -d
```

The database migrates itself on start. Your data stays in the `/data` volume.

## Backups

Either copy the `/data` volume (stop the container first), or use **⚙ Settings → Advanced → Backup**
for a password-protected `.nttbackup` of playlists, play counts and history.

## Building the image yourself

```sh
git clone https://github.com/wintercarrot/NoTrackTunes && cd NoTrackTunes
docker build -t notracktunes .
```
In the compose file, replace `image:` with `build: .`.

## Troubleshooting

- **"Set NTT_API_TOKEN"** on start: the token is missing or shorter than 16 characters.
- **Empty library:** check the music mount (`docker exec notracktunes ls /music`) and file permissions (user 10001 must be able to read).
- **Phone can't connect via QR:** set `NTT_ADVERTISE_ADDRESSES` to the server's LAN IP and publish `8412:8412`.
- **Logs:** `docker compose logs -f notracktunes`.
