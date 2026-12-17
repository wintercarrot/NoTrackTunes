FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    NTT_HOST=0.0.0.0 NTT_PORT=8411 \
    NTT_LIBRARY_PATHS=/music NTT_DATA_DIR=/data

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
# ffmpeg lets yt-dlp extract audio losslessly and embed tags.
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir ".[downloads]" && useradd --system --uid 10001 --no-create-home ntt \
    && mkdir -p /data && chown ntt /data

USER ntt
EXPOSE 8411
VOLUME ["/data"]
# Non-loopback bind: the engine refuses to start unless NTT_API_TOKEN is set.
CMD ["notracktunes", "serve"]
