FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    CONFIG_DIR=/config \
    PORT=8765 \
    PUID=99 \
    PGID=100 \
    TZ=Etc/UTC

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY app ./app
COPY CHANGELOG.md ./CHANGELOG.md
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
# Make sure the script runs even if it lost its executable bit or got Windows line endings.
RUN sed -i 's/\r$//' /usr/local/bin/docker-entrypoint.sh && chmod 755 /usr/local/bin/docker-entrypoint.sh

ARG VERSION=dev
ENV SHELFWISE_VERSION=$VERSION
LABEL org.opencontainers.image.title="Shelfwise" \
      org.opencontainers.image.description="Easy Plex collections: starter packs, previews and Kometa import" \
      org.opencontainers.image.version=$VERSION

VOLUME /config
EXPOSE 8765
HEALTHCHECK --interval=60s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request,os;urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8765\")}/healthz',timeout=4)" || exit 1
ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
