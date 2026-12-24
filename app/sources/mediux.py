"""MediUX poster sets for franchise (TMDB collection) collections.

Uses MediUX's public API (https://docs.mediux.io): no account or key. Following their
"good client" guide, requests name the app, run a few at a time, reuse answers with ETags,
and remember titles MediUX doesn't have instead of asking again.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

import httpx

from .. import config

API = "https://api.mediux.io"
IMG = "https://img.mediux.io"
TIMEOUT = 20
FRESH_FOR = 600               # reuse an answer briefly; after that revalidate with If-None-Match (MediUX caching rules)
MISSING_FOR = 3 * 86400       # a title MediUX doesn't know is asked about again after this
WORKERS = 4

_lock = threading.Lock()
_memo: Optional[dict] = None


class MediuxError(Exception):
    pass


def _ua() -> dict:
    return {"User-Agent": f"{config.APP_NAME}/{config.VERSION} (+https://github.com/chdrummer/shelfwise)",
            "Accept": "application/json"}


def _path():
    return config.CONFIG_DIR / "cache" / "mediux.json"


def _load() -> dict:
    global _memo
    if _memo is None:
        try:
            _memo = json.loads(_path().read_text())
        except (OSError, ValueError):
            _memo = {}
    return _memo


def _save():
    with _lock:
        data = dict(_memo or {})
    try:
        p = _path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, separators=(",", ":")))
        os.replace(tmp, p)
    except OSError:
        pass


def _get(path: str, client: Optional[httpx.Client] = None, redirect: bool = False):
    """GET with ETag reuse. Returns (status, json or None, location). Remembers 404/410."""
    memo = _load()
    hit = memo.get(path)
    now = time.time()
    if hit:
        age = now - hit.get("at", 0)
        if hit.get("status") in (404, 410) and age < MISSING_FOR:
            return hit["status"], None, None
        if hit.get("status") == 200 and age < FRESH_FOR:
            return 200, hit.get("body"), hit.get("location")
        if hit.get("status") == 302 and age < FRESH_FOR:
            return 302, None, hit.get("location")
    headers = _ua()
    if hit and hit.get("etag"):
        headers["If-None-Match"] = hit["etag"]
    c = client or httpx
    try:
        r = c.get(API + path, headers=headers, timeout=TIMEOUT, follow_redirects=False)
    except httpx.HTTPError as e:
        raise MediuxError(f"Couldn't reach MediUX ({e.__class__.__name__}).")
    if r.status_code == 304 and hit:
        hit["at"] = now
        _save()
        return hit.get("status", 200), hit.get("body"), hit.get("location")
    if r.status_code in (429, 503):
        raise MediuxError("MediUX asked us to slow down. Try again in a few minutes.")
    entry = {"status": r.status_code, "at": now, "etag": r.headers.get("etag")}
    if r.status_code in (301, 302, 303, 307, 308):
        entry["location"] = r.headers.get("location")
    elif r.status_code == 200:
        try:
            entry["body"] = r.json()
        except ValueError:
            raise MediuxError("MediUX sent back something unexpected.")
    elif r.status_code in (404, 410, 422):
        entry["status"] = 404
    else:
        raise MediuxError(f"MediUX answered with an error ({r.status_code}).")
    with _lock:
        memo[path] = entry
    _save()
    return entry["status"], entry.get("body"), entry.get("location")


def _data(body):
    return body.get("data", body) if isinstance(body, dict) else body


def image_url(img: dict, size: str = "original") -> Optional[str]:
    if not isinstance(img, dict) or not img.get("id"):
        return None
    iid = str(img["id"])
    if not re.fullmatch(r"[0-9a-fA-F-]{8,64}", iid):
        return None
    if size == "original":
        ext = str(img.get("extension") or "jpg").lower()
        if not re.fullmatch(r"[a-z0-9]{2,5}", ext):
            ext = "jpg"
        return f"{IMG}/assets/original/{iid}.{ext}"
    return f"{IMG}/assets/{size}/{iid}.avif"


def collection_id(tmdb_collection_id: str, client=None) -> Optional[int]:
    """MediUX's own id for a TMDB collection, or None if MediUX has no artwork for it."""
    status, body, loc = _get(f"/collections/tmdb/{int(tmdb_collection_id)}", client)
    if status == 404:
        return None
    if loc:
        m = re.search(r"/collections/(\d+)", loc)
        if m:
            return int(m.group(1))
    d = _data(body) if body else None
    if isinstance(d, dict) and d.get("id"):
        return int(d["id"])
    return None


def collection_sets(tmdb_collection_id: str, client=None, limit: int = 24, most_downloaded: bool = False) -> list[dict]:
    """Poster sets for a franchise, each with its collection poster (newest first, or most downloaded)."""
    mid = collection_id(tmdb_collection_id, client)
    if mid is None:
        return []
    status, body, _ = _get(f"/collections/{mid}/sets", client)
    if status != 200:
        return []
    sets = [s for s in (_data(body) or []) if isinstance(s, dict) and s.get("id")]
    if most_downloaded:
        sets.sort(key=lambda s: -(s.get("downloadCount") or 0))
    sets = sets[:limit]

    def detail(s):
        try:
            st, b, _ = _get(f"/collection-set/{int(s['id'])}", client)
        except MediuxError:
            return None
        if st != 200:
            return None
        d = _data(b) or {}
        poster = ((d.get("collection") or {}).get("poster")) or None
        if not poster:
            return None
        movies = [m for m in d.get("movies") or [] if isinstance(m, dict)]
        return {"id": int(s["id"]), "title": s.get("title") or d.get("title") or f"Set {s['id']}",
                "creator": ((s.get("creator") or d.get("creator") or {}).get("username")) or "?",
                "downloads": s.get("downloadCount") or d.get("downloadCount") or 0,
                "updated": s.get("updatedAt"),
                "language": poster.get("language"),
                "thumb": image_url(poster, "w300"), "image": image_url(poster),
                "movie_posters": sum(1 for m in movies if m.get("poster")),
                "url": f"https://mediux.io/collection-set/{int(s['id'])}"}

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        out = [x for x in pool.map(detail, sets) if x]
    return out


def set_poster(set_id: int, client=None) -> dict:
    """The collection poster of one set: {image, creator, title}."""
    st, b, _ = _get(f"/collection-set/{int(set_id)}", client)
    if st != 200:
        raise MediuxError("MediUX doesn't have that set any more.")
    d = _data(b) or {}
    poster = (d.get("collection") or {}).get("poster")
    url = image_url(poster)
    if not url:
        raise MediuxError("That set has no collection poster.")
    return {"image": url, "creator": ((d.get("creator") or {}).get("username")) or "?",
            "title": d.get("title") or f"Set {set_id}"}
