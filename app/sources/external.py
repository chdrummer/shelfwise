"""External list sources: TMDB, Trakt and MDBList.

Each fetcher returns a list of dicts: {tmdb, imdb, tvdb, title, year}, in list order.
"""
from __future__ import annotations

import re
from typing import Optional

import httpx

from .. import config

UA = {"User-Agent": f"{config.APP_NAME}/{config.VERSION}"}
TIMEOUT = 20


class SourceError(Exception):
    pass


# ---- TMDB -----------------------------------------------------------------

TMDB_LISTS = {
    "trending_week": ("Trending this week", "/trending/{m}/week"),
    "trending_day": ("Trending today", "/trending/{m}/day"),
    "popular": ("Popular", "/{m}/popular"),
    "top_rated": ("Top rated", "/{m}/top_rated"),
    "now_playing": ("In theaters now (movies)", "/movie/now_playing"),
    "upcoming": ("Upcoming (movies)", "/movie/upcoming"),
    "on_the_air": ("On the air (TV)", "/tv/on_the_air"),
    "airing_today": ("Airing today (TV)", "/tv/airing_today"),
}


def _tmdb_client(key: str) -> httpx.Client:
    if not key:
        raise SourceError("Add a TMDB API key in Settings to use TMDB lists.")
    headers = dict(UA)
    params = {}
    if len(key) > 40:  # v4 read access token
        headers["Authorization"] = f"Bearer {key}"
    else:
        params["api_key"] = key
    return httpx.Client(base_url="https://api.themoviedb.org/3", headers=headers,
                        params=params, timeout=TIMEOUT)


def _tmdb_row(r: dict) -> dict:
    date = r.get("release_date") or r.get("first_air_date") or ""
    return {"tmdb": str(r["id"]), "imdb": None, "tvdb": None,
            "title": r.get("title") or r.get("name") or "?",
            "year": int(date[:4]) if date[:4].isdigit() else None}


def _id_from(value) -> str:
    m = re.search(r"(\d+)", str(value))
    if not m:
        raise SourceError(f"Couldn't find an ID in '{value}'.")
    return m.group(1)


def tmdb(source: dict, media: str, key: str) -> list[dict]:
    m = "tv" if media == "show" else "movie"
    kind = source.get("list", "trending_week")
    limit = int(source.get("limit") or 50)
    out: list[dict] = []
    with _tmdb_client(key) as c:
        def get(path, **params):
            r = c.get(path, params=params)
            if r.status_code == 401:
                raise SourceError("TMDB rejected the API key. Check it in Settings.")
            if r.status_code == 404:
                raise SourceError("TMDB couldn't find that list or ID.")
            r.raise_for_status()
            return r.json()

        if kind in TMDB_LISTS:
            path = TMDB_LISTS[kind][1].format(m=m)
            page = 1
            while len(out) < limit and page <= 20:
                data = get(path, page=page)
                out.extend(_tmdb_row(r) for r in data.get("results", []))
                if page >= data.get("total_pages", 1):
                    break
                page += 1
        elif kind == "list":
            data = get(f"/list/{_id_from(source.get('id'))}")
            out = [_tmdb_row(r) for r in data.get("items", [])
                   if r.get("media_type", m) == m]
        elif kind == "collection":
            data = get(f"/collection/{_id_from(source.get('id'))}")
            parts = sorted(data.get("parts", []), key=lambda r: r.get("release_date") or "9999")
            out = [_tmdb_row(r) for r in parts]
        elif kind == "keyword":
            page = 1
            while len(out) < limit and page <= 20:
                data = get(f"/discover/{m}", with_keywords=_id_from(source.get("id")),
                           sort_by="popularity.desc", page=page)
                out.extend(_tmdb_row(r) for r in data.get("results", []))
                if page >= data.get("total_pages", 1):
                    break
                page += 1
        else:
            raise SourceError(f"Unknown TMDB list type '{kind}'.")
    return out[:limit] if kind not in ("list", "collection") else out


# ---- MDBList --------------------------------------------------------------

def mdblist(source: dict, media: str) -> list[dict]:
    url = str(source.get("url") or "").strip().rstrip("/")
    m = re.match(r"https?://(www\.)?mdblist\.com/lists/[^/]+/[^/?#]+", url)
    if not m:
        raise SourceError("Paste an MDBList list link like https://mdblist.com/lists/user/list-name")
    r = httpx.get(m.group(0) + "/json", headers=UA, timeout=TIMEOUT, follow_redirects=True)
    if r.status_code == 404:
        raise SourceError("MDBList couldn't find that list (is it public?).")
    r.raise_for_status()
    data = r.json()
    if isinstance(data, dict):
        data = data.get("movies", []) + data.get("shows", []) if "movies" in data else data.get("items", [])
    out = []
    for row in data:
        mt = row.get("mediatype") or row.get("media_type")
        if mt and ((media == "show") != (mt in ("show", "tv"))):
            continue
        out.append({"tmdb": str(row["id"]) if row.get("id") else None,
                    "imdb": row.get("imdb_id"), "tvdb": str(row["tvdb_id"]) if row.get("tvdb_id") else None,
                    "title": row.get("title", "?"), "year": row.get("release_year")})
    limit = source.get("limit")
    return out[: int(limit)] if limit else out


# ---- Trakt ----------------------------------------------------------------

TRAKT_CHARTS = {"trending": "Trending", "popular": "Popular", "watched/weekly": "Most watched this week",
                "anticipated": "Most anticipated"}


def trakt(source: dict, media: str, client_id: str) -> list[dict]:
    if not client_id:
        raise SourceError("Add a Trakt Client ID in Settings to use Trakt lists.")
    kind = "shows" if media == "show" else "movies"
    one = "show" if media == "show" else "movie"
    headers = {**UA, "trakt-api-version": "2", "trakt-api-key": client_id,
               "Content-Type": "application/json"}
    limit = int(source.get("limit") or 50)
    if source.get("url"):
        m = re.search(r"trakt\.tv/users/([^/]+)/lists/([^/?#]+)", source["url"])
        if not m:
            raise SourceError("Paste a Trakt list link like https://trakt.tv/users/name/lists/list-name")
        path = f"/users/{m.group(1)}/lists/{m.group(2)}/items/{one}"
        params = {}
    else:
        chart = source.get("chart", "trending")
        if chart not in TRAKT_CHARTS:
            raise SourceError(f"Unknown Trakt chart '{chart}'.")
        path = f"/{kind}/{chart}"
        params = {"limit": limit}
    r = httpx.get(f"https://api.trakt.tv{path}", headers=headers, params=params, timeout=TIMEOUT)
    if r.status_code in (401, 403):
        raise SourceError("Trakt rejected the Client ID, or the list is private.")
    if r.status_code == 404:
        raise SourceError("Trakt couldn't find that list.")
    r.raise_for_status()
    out = []
    for row in r.json():
        obj = row.get(one) or (row if "ids" in row else None)
        if not obj:
            continue
        ids = obj.get("ids", {})
        out.append({"tmdb": str(ids["tmdb"]) if ids.get("tmdb") else None, "imdb": ids.get("imdb"),
                    "tvdb": str(ids["tvdb"]) if ids.get("tvdb") else None,
                    "title": obj.get("title", "?"), "year": obj.get("year")})
    return out[:limit]


# ---- connection tests -------------------------------------------------------

def test_service(service: str, key: str) -> str:
    """Make one small real request. Returns a friendly success message or raises SourceError."""
    key = (key or "").strip()
    if not key:
        raise SourceError("Paste a key first.")
    try:
        if service == "tmdb":
            with _tmdb_client(key) as c:
                r = c.get("/trending/movie/day")
            if r.status_code == 401:
                raise SourceError("TMDB says this key isn't valid. Copy the “API Key” or “API Read Access Token” from your TMDB settings.")
            r.raise_for_status()
            top = (r.json().get("results") or [{}])[0]
            return f"TMDB is working. Trending today: {top.get('title', 'something')}."
        if service == "trakt":
            r = httpx.get("https://api.trakt.tv/movies/trending", params={"limit": 1}, timeout=TIMEOUT,
                          headers={**UA, "trakt-api-version": "2", "trakt-api-key": key})
            if r.status_code in (401, 403):
                raise SourceError("Trakt says this Client ID isn't valid. Use the Client ID (not the Client Secret) from your Trakt app.")
            r.raise_for_status()
            row = (r.json() or [{}])[0]
            title = (row.get("movie") or {}).get("title", "something")
            return f"Trakt is working. Trending now: {title} ({row.get('watchers', 0)} watching)."
    except SourceError:
        raise
    except httpx.HTTPStatusError as e:
        raise SourceError(f"{service.upper() if service == 'tmdb' else 'Trakt'} answered with an error ({e.response.status_code}). Try again in a minute.")
    except httpx.HTTPError as e:
        name = "TMDB" if service == "tmdb" else "Trakt"
        raise SourceError(f"Couldn't reach {name} from the container ({e.__class__.__name__}). Check the server's internet/DNS.")
    raise SourceError("Unknown service.")


def fetch(source: dict, media: str, settings: dict) -> list[dict]:
    t = source.get("type")
    if t == "tmdb":
        return tmdb(source, media, settings.get("tmdb_key", ""))
    if t == "mdblist":
        return mdblist(source, media)
    if t == "trakt":
        return trakt(source, media, settings.get("trakt_client_id", ""))
    raise SourceError(f"Unknown source type '{t}'.")


def describe(source: dict) -> str:
    t = source.get("type")
    if t == "plex":
        return "Your library"
    if t == "tmdb":
        k = source.get("list")
        if k in TMDB_LISTS:
            return f"TMDB · {TMDB_LISTS[k][0]}"
        return f"TMDB {k} {source.get('id', '')}".strip()
    if t == "mdblist":
        return "MDBList list"
    if t == "trakt":
        return "Trakt list" if source.get("url") else f"Trakt · {TRAKT_CHARTS.get(source.get('chart'), '')}"
    if t == "items":
        return "Hand-picked items"
    return t or "?"
