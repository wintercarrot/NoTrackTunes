# NoTrackTunes server image. Prebuilt: ghcr.io/wintercarrot/notracktunes (see docs/docker.md).
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    NTT_HOST=0.0.0.0 NTT_PORT=8411 \
    NTT_LIBRARY_PATHS=/music NTT_DATA_DIR=/data NTT_CONFIG=/data/config.toml

LABEL org.opencontainers.image.title="NoTrackTunes" \
      org.opencontainers.image.description="Privacy-first, local-first music server" \
      org.opencontainers.image.source="https://github.com/wintercarrot/NoTrackTunes" \
      org.opencontainers.image.licenses="AGPL-3.0-only"

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
# Downloads (yt-dlp) and ffmpeg come with the package (imageio-ffmpeg).
RUN pip install --no-cache-dir . && useradd --system --uid 10001 --no-create-home ntt \
    && mkdir -p /data && chown ntt /data

USER ntt
# 8411 web UI / API · 8412 optional HTTPS listener for phone pairing (NTT_HTTPS_PORT) · 8413 optional Sonos streams
EXPOSE 8411
VOLUME ["/data"]
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8411/api/status', timeout=4)" || exit 1
# Non-loopback bind: the engine refuses to start unless NTT_API_TOKEN is set.
CMD ["notracktunes", "serve"]
