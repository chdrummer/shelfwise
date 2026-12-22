"""Runtime configuration, read from environment variables."""
import os
from pathlib import Path

APP_NAME = "Shelfwise"
VERSION = os.environ.get("SHELFWISE_VERSION", "0.1.0")

CONFIG_DIR = Path(os.environ.get("CONFIG_DIR", "/config"))
DB_PATH = CONFIG_DIR / "shelfwise.db"

# Optional password for the web UI (HTTP basic auth, any username).
AUTH_PASSWORD = os.environ.get("AUTH_PASSWORD", "").strip()

# Start in demo mode with a fake library (handy for trying the UI).
DEMO = os.environ.get("DEMO", "").lower() in ("1", "true", "yes")

PORT = int(os.environ.get("PORT", "8765"))
# How many collections are built at the same time. Plex handles a few at once well.
BUILD_WORKERS = max(1, min(8, int(os.environ.get("BUILD_WORKERS", "3") or 3)))

# Label added to every collection Shelfwise manages in Plex.
MANAGED_LABEL = "Shelfwise"


def ensure_dirs() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
