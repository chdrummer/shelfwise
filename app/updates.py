"""Whether this copy of Shelfwise is the newest one on GitHub.

Releases are compared with the latest release. Test builds (dev-<commit>) are compared with the
builds of the main branch. Only asked for when a page shows it, and remembered for a while."""
from __future__ import annotations

import logging
import re
import threading
import time

import httpx

from . import config

log = logging.getLogger("shelfwise.updates")

REPO = "chdrummer/shelfwise"
URL = f"https://github.com/{REPO}"
API = f"https://api.github.com/repos/{REPO}"
KEEP, KEEP_FAILED, KEEP_ASKED = 15 * 60, 5 * 60, 20  # seconds; the last is for "check again"

_lock = threading.Lock()
_last: dict = {}


def _get(path: str) -> dict:
    r = httpx.get(f"{API}{path}", timeout=8, follow_redirects=True, headers={
        "Accept": "application/vnd.github+json", "User-Agent": f"{config.APP_NAME}/{config.VERSION}"})
    r.raise_for_status()
    return r.json()


def _numbers(v: str) -> tuple:
    return tuple(int(x) for x in v.split("."))


def _look() -> dict:
    v = str(config.VERSION or "")
    if re.fullmatch(r"\d+\.\d+\.\d+", v):
        latest = str(_get("/releases/latest").get("tag_name") or "").lstrip("v")
        if not re.fullmatch(r"\d+\.\d+\.\d+", latest):
            return {"state": "unknown"}
        if _numbers(latest) > _numbers(v):
            return {"state": "behind", "latest": latest, "url": f"{URL}/releases/tag/v{latest}"}
        return {"state": "current"}
    m = re.fullmatch(r"dev-([0-9a-f]{7,40})", v)
    if not m:
        return {"state": "unknown"}
    # Newest first. Ours can still be listed as running if it was installed the moment it was ready.
    runs = _get("/actions/workflows/docker.yml/runs?branch=main&per_page=10").get("workflow_runs") or []
    ours = next((i for i, r in enumerate(runs) if str(r.get("head_sha")).startswith(m[1])), len(runs))
    if any(r.get("conclusion") == "success" for r in runs[:ours]):
        return {"state": "behind", "latest": "", "url": f"{URL}/commits/main"}
    return {"state": "current" if ours < len(runs) else "unknown"}


def check(again: bool = False) -> dict:
    """{"state": "current" | "behind" | "unknown", "latest", "url", "version", "repo"}"""
    with _lock:
        age = time.time() - _last.get("at", 0)
        keep = KEEP_ASKED if again else KEEP_FAILED if _last.get("failed") else KEEP
        if not _last or age > keep:
            try:
                found, failed = _look(), False
            except Exception as e:  # offline, or GitHub's hourly limit: not worth more than a note
                log.info("Couldn't check for updates: %s", e.__class__.__name__)
                found, failed = {"state": "unknown"}, True
            _last.clear()
            _last.update(found, failed=failed, at=time.time())
        return {"state": _last["state"], "latest": _last.get("latest", ""), "url": _last.get("url", URL),
                "version": config.VERSION, "repo": URL}
