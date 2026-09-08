# ForgeBoard — single-user workout board
FROM python:3.14-slim-bookworm

# yt-dlp: parse YouTube titles / durations
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl ffmpeg \
    && curl -L https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp \
         -o /usr/local/bin/yt-dlp \
    && chmod a+rx /usr/local/bin/yt-dlp \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# App code (data is mounted at runtime)
COPY app/ ./app/
COPY scripts/ ./scripts/

# Inside container listen on all interfaces; host only binds 127.0.0.1
ENV FORGEBOARD_HOST=0.0.0.0 \
    FORGEBOARD_PORT=8765 \
    FORGEBOARD_RELOAD=0 \
    TZ=Asia/Shanghai \
    PYTHONUNBUFFERED=1

EXPOSE 8765

# Production: no hot-reload
CMD ["python3", "-m", "app.server", "--no-reload"]
