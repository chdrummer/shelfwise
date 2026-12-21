"""Glue between rules, the backend and the poster generator."""
from __future__ import annotations

import base64
import concurrent.futures
import hashlib
import io
import logging
import re
import uuid
from typing import Optional

import httpx
from PIL import Image

from . import config, db, posters
from .backend import Backend
from .sources import external

log = logging.getLogger("shelfwise.posters")

UPLOAD_DIR_NAME = "posters"
MAX_UPLOAD = 15 * 1024 * 1024


class PosterError(Exception):
    pass


def poster_opts(rule: dict) -> dict:
    p = rule.get("poster") or {}
    style = p.get("style") if p.get("style") in posters.STYLES else "none"
    return {**p, "style": style}


def upload_dir():
    d = config.CONFIG_DIR / UPLOAD_DIR_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_upload(data_url: str) -> str:
    m = re.match(r"data:image/[\w.+-]+;base64,(.+)$", data_url or "", re.S)
    if not m:
        raise PosterError("That doesn't look like an image.")
    raw = base64.b64decode(m.group(1))
    if len(raw) > MAX_UPLOAD:
        raise PosterError("That image is too big (15 MB max).")
    img = posters.open_image(raw)
    if img is None:
        raise PosterError("Couldn't read that image.")
    img = posters.cover(img, posters.W, posters.H)
    pid = uuid.uuid4().hex[:16]
    img.save(upload_dir() / f"{pid}.jpg", "JPEG", quality=92)
    return pid


def _load_upload(pid: str) -> Optional[Image.Image]:
    if not re.fullmatch(r"[0-9a-f]{16}", pid or ""):
        return None
    path = upload_dir() / f"{pid}.jpg"
    return Image.open(path).convert("RGB") if path.exists() else None


def _fetch_images(backend: Backend, items: list, n: int) -> list:
    thumbs = [i.thumb for i in items if i.thumb][:n]

    def get(t):
        try:
            data, _ = backend.image(t, 500)
            return posters.open_image(data)
        except Exception as e:
            log.debug("poster fetch failed: %s", e)
            return None

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        return [im for im in ex.map(get, thumbs) if im is not None]


def _tmdb_artwork(rule: dict, settings: dict) -> Optional[Image.Image]:
    src = next((s for s in rule.get("sources", []) if s.get("type") == "tmdb" and s.get("list") == "collection"), None)
    if not src:
        raise PosterError("Official artwork needs a TMDB collection as a source.")
    key = settings.get("tmdb_key")
    if not key:
        raise PosterError("Add a TMDB key in Settings to use official artwork.")
    cid = re.search(r"\d+", str(src.get("id")))
    if not cid:
        raise PosterError("The TMDB collection has no ID.")
    with external._tmdb_client(key) as c:
        r = c.get(f"/collection/{cid.group(0)}")
        r.raise_for_status()
        path = r.json().get("poster_path")
    if not path:
        raise PosterError("TMDB has no poster for that collection.")
    img = httpx.get(f"https://image.tmdb.org/t/p/w780{path}", timeout=20)
    img.raise_for_status()
    return posters.open_image(img.content)


def render(rule: dict, backend: Backend, settings: dict, items: Optional[list] = None) -> tuple[Optional[bytes], list]:
    """Return (jpeg bytes or None, warnings)."""
    from . import rules  # avoid import cycle
    opts = poster_opts(rule)
    style = opts["style"]
    if style == "none":
        return None, []
    warnings = []
    base = None
    if style == "upload":
        base = _load_upload(opts.get("upload_id"))
        if base is None:
            warnings.append("Choose an image to upload.")
            style = "title"
    elif style == "tmdb":
        if backend.demo:
            warnings.append("Demo mode can't fetch TMDB artwork, so this shows the spotlight style instead.")
            style = "spotlight"
        else:
            try:
                base = _tmdb_artwork(rule, settings)
            except Exception as e:
                warnings.append(f"{e} Showing the spotlight style instead.")
                style = "spotlight"
    imgs = []
    if style in ("mosaic", "spotlight") or (style == "title" and opts.get("color", "auto") == "auto"):
        if items is None:
            items = rules.resolve_cached(rule, backend, settings).items
        imgs = _fetch_images(backend, items, posters.images_needed(style))
        if not imgs and style != "title":
            warnings.append("No posters to work with yet, so this uses a title card.")
    data = posters.generate(style, rule.get("name", ""), imgs, opts, base_image=base)
    return data, warnings


def apply(cid: int, rule: dict, backend: Backend, settings: dict, items: Optional[list] = None,
          force: bool = False) -> Optional[str]:
    """Generate and upload the poster if it changed. Returns a short note for the run message."""
    if poster_opts(rule)["style"] == "none":
        return None
    data, warnings = render(rule, backend, settings, items)
    if data is None:
        return None
    digest = hashlib.sha1(data).hexdigest()
    key = f"poster_hash:{cid}"
    if not force and db.get_setting(key) == digest and cache_path(cid).exists():
        return None
    if backend.upload_poster(rule["library"], rule["name"], data):
        db.set_setting(key, digest)
        cache_path(cid).write_bytes(data)  # shown on the Collections page
        return "poster updated" + (f" ({'; '.join(warnings)})" if warnings else "")
    return None


def cache_path(cid: int):
    d = upload_dir() / "cache"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{int(cid)}.jpg"


def forget(cid: int):
    db.set_setting(f"poster_hash:{cid}", None)
    try:
        cache_path(cid).unlink()
    except FileNotFoundError:
        pass
