"""Letterboxd lists.

Letterboxd has no public API, so list pages are read like a browser would (the same way Kometa
does). Each film's TMDB id comes from its film page once and is then remembered in
/config/cache/letterboxd.json, so later runs only fetch the list pages.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urljoin, urlparse

from .. import config

BASE = "https://letterboxd.com"
TIMEOUT = 25
MAX_PAGES = 60
LIST_URL = re.compile(r"^https?://(?:www\.)?letterboxd\.com/([^/]+)/(list|watchlist)(?:/([^/?#]+))?", re.I)
BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


class LetterboxdError(Exception):
    pass


# ---- fetching -----------------------------------------------------------------

def _default_get(url: str) -> tuple[int, str, str]:
    """GET a page like a browser. Returns (status, final url, html)."""
    try:
        from curl_cffi import requests as cr  # impersonates Chrome, which gets past Cloudflare
        r = cr.get(url, impersonate="chrome", timeout=TIMEOUT, allow_redirects=True)
        return r.status_code, str(r.url), r.text
    except ImportError:
        import httpx
        r = httpx.get(url, headers=BROWSER_HEADERS, timeout=TIMEOUT, follow_redirects=True)
        return r.status_code, str(r.url), r.text
    except Exception as e:
        raise LetterboxdError(f"Couldn't reach Letterboxd from the container ({e.__class__.__name__}).")


_get: Callable[[str], tuple[int, str, str]] = _default_get


# Shared by every build running at once, so Letterboxd sees a polite, steady pace.
_gate = threading.BoundedSemaphore(3)
_pace_lock = threading.Lock()
_last = [0.0]
MIN_GAP = 0.25


def _polite_get(url: str):
    with _gate:
        with _pace_lock:
            wait = _last[0] + MIN_GAP - time.time()
            if wait > 0:
                time.sleep(wait)
            _last[0] = time.time()
        return _get(url)


def _page(url: str) -> tuple[str, str]:
    status, final, html = _polite_get(url)
    if status == 429:
        time.sleep(5)
        status, final, html = _polite_get(url)
    if status == 404:
        raise LetterboxdError("Letterboxd couldn't find that list. Check the link (and that the list is public).")
    blocked = status in (403, 429, 503) or "<title>Just a moment" in html[:3000]
    if blocked:
        raise LetterboxdError("Letterboxd turned the request away (it limits automated visits). "
                              "Try again in a few minutes.")
    if status >= 400:
        raise LetterboxdError(f"Letterboxd answered with an error ({status}).")
    return final, html


# ---- parsing ------------------------------------------------------------------

class _ListParser(HTMLParser):
    """Collects film posters (slug, name, year) and the 'next page' link."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.films: list[dict] = []
        self.seen: set = set()
        self.next: Optional[str] = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "a" and "next" in (a.get("class") or "").split() and a.get("href"):
            self.next = a["href"]
            return
        if not ("data-film-id" in a or "data-item-slug" in a or "data-film-slug" in a):
            return
        slug = None
        for k in ("data-target-link", "data-film-link", "data-item-link"):
            m = re.match(r"^/film/([^/]+)/", a.get(k) or "")
            if m:
                slug = m.group(1)
                break
        slug = slug or a.get("data-item-slug") or a.get("data-film-slug")
        if not slug or slug in self.seen:
            return
        self.seen.add(slug)
        name = a.get("data-item-name") or a.get("data-film-name") or a.get("data-item-full-display-name") or ""
        year = a.get("data-film-release-year") or a.get("data-release-year")
        m = re.match(r"^(.*?)\s*\((\d{4})\)\s*$", name)
        if m:
            name, year = m.group(1), year or m.group(2)
        self.films.append({"slug": slug, "title": name or slug.replace("-", " ").title(),
                           "year": int(year) if str(year or "").isdigit() else None})


def parse_list_page(html: str) -> tuple[list[dict], Optional[str]]:
    p = _ListParser()
    p.feed(html)
    return p.films, p.next


TMDB_ATTR = re.compile(r'data-tmdb-id="(\d+)"')
TMDB_TYPE = re.compile(r'data-tmdb-type="(\w+)"')
TMDB_LINK = re.compile(r"themoviedb\.org/(movie|tv)/(\d+)")
IMDB_LINK = re.compile(r"imdb\.com/title/(tt\d+)")


def parse_film_page(html: str) -> dict:
    out: dict = {}
    m = TMDB_ATTR.search(html)
    if m:
        out["tmdb"] = m.group(1)
        t = TMDB_TYPE.search(html)
        out["kind"] = t.group(1) if t else "movie"
    else:
        m = TMDB_LINK.search(html)
        if m:
            out["tmdb"], out["kind"] = m.group(2), m.group(1)
    m = IMDB_LINK.search(html)
    if m:
        out["imdb"] = m.group(1)
    return out


# ---- the slug -> ids memory ------------------------------------------------------

_ids_lock = threading.Lock()
_ids: Optional[dict] = None


def _ids_path() -> Path:
    return Path(config.CONFIG_DIR) / "cache" / "letterboxd.json"


def _load_ids() -> dict:
    global _ids
    with _ids_lock:
        if _ids is None:
            try:
                _ids = json.loads(_ids_path().read_text())
            except (OSError, ValueError):
                _ids = {}
        return _ids


def _save_ids():
    with _ids_lock:
        data = dict(_ids or {})
    try:
        path = _ids_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, separators=(",", ":")))
        os.replace(tmp, path)
    except OSError:
        pass


def _film_ids(slugs: list[str]) -> dict:
    known = _load_ids()
    todo = [s for s in slugs if s not in known]
    if todo:
        def one(slug):
            try:
                _, html = _page(f"{BASE}/film/{slug}/")
                return slug, parse_film_page(html)
            except LetterboxdError:
                return slug, None
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(one, todo))
        with _ids_lock:
            for slug, ids in results:
                if ids is not None:
                    _ids[slug] = ids
        _save_ids()
    return {s: known.get(s) or {} for s in slugs}


# ---- public ----------------------------------------------------------------------

def normalize_url(url: str) -> str:
    url = str(url or "").strip()
    if not url:
        raise LetterboxdError("Paste a Letterboxd list link like https://letterboxd.com/user/list/list-name/")
    if url.startswith("boxd.it/"):
        url = "https://" + url
    if not url.startswith("http"):
        url = "https://" + url.lstrip("/")
    host = urlparse(url).netloc.lower()
    if host == "boxd.it":
        final, _ = _page(url)
        url = final
    elif not host.endswith("letterboxd.com"):
        raise LetterboxdError("That isn't a Letterboxd link.")
    url = re.sub(r"/page/\d+/?$", "/", url.split("?")[0].split("#")[0])
    if not LIST_URL.match(url):
        raise LetterboxdError("Use a Letterboxd list or watchlist link, like https://letterboxd.com/user/list/list-name/")
    return url if url.endswith("/") else url + "/"


def list_films(url: str, limit: Optional[int] = None) -> list[dict]:
    url = normalize_url(url)
    films: list = []
    seen: set = set()
    page_url: Optional[str] = url
    for _ in range(MAX_PAGES):
        _, html = _page(page_url)
        found, nxt = parse_list_page(html)
        for f in found:
            if f["slug"] not in seen:
                seen.add(f["slug"])
                films.append(f)
        if (limit and len(films) >= limit) or not nxt or not found:
            break
        page_url = urljoin(BASE, nxt)
    if not films:
        raise LetterboxdError("No films found on that Letterboxd page (is the list public?).")
    return films[:limit] if limit else films


_cache: dict = {}
CACHE_SECONDS = 3600


def fetch(source: dict, media: str) -> list[dict]:
    if media == "show":
        raise LetterboxdError("Letterboxd lists are films, so they only fit a movie library.")
    limit = int(source["limit"]) if str(source.get("limit") or "").isdigit() else None
    key = (source.get("url"), limit)
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1]
    films = list_films(source.get("url"), limit)
    ids = _film_ids([f["slug"] for f in films])
    rows = []
    for f in films:
        i = ids.get(f["slug"]) or {}
        if i.get("kind") == "tv" or not (i.get("tmdb") or i.get("imdb")):
            continue
        rows.append({"tmdb": i.get("tmdb"), "imdb": i.get("imdb"), "tvdb": None,
                     "title": f["title"], "year": f["year"]})
    _cache[key] = (time.time(), rows)
    return rows


def describe(source: dict) -> str:
    m = LIST_URL.match(str(source.get("url") or ""))
    if m and m.group(2) == "watchlist":
        return f"Letterboxd · {m.group(1)}'s watchlist"
    if m and m.group(3):
        return f"Letterboxd · {m.group(3).replace('-', ' ')}"
    return "Letterboxd list"
