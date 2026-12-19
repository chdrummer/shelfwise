#!/bin/sh
# Run as PUID:PGID (Unraid default 99:100) so files in /config belong to you.
set -e
PUID="${PUID:-99}"
PGID="${PGID:-100}"
mkdir -p "${CONFIG_DIR:-/config}"
if [ "$(id -u)" = "0" ]; then
  chown -R "$PUID:$PGID" "${CONFIG_DIR:-/config}" 2>/dev/null || true
  exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups \
    uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8765}" --proxy-headers --no-access-log
fi
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8765}" --proxy-headers --no-access-log
