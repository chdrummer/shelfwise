"""External list sources: TMDB, Trakt, MDBList, IMDb and Letterboxd.

Each fetcher returns a list of dicts: {tmdb, imdb, tvdb, title, year}, in list order.
"""
from __future__ import annotations

import re
import time
from typing import Optional

import httpx

from .. import config, studios

UA = {"User-Agent": f"{config.APP_NAME}/{config.VERSION}"}
TIMEOUT = 20


class SourceError(Exception):
    pass


def friendly_error(e: Exception) -> str:
    """An error as text to show: never the request address, which can hold an API key."""
    if isinstance(e, SourceError):
        return str(e)
    if isinstance(e, httpx.HTTPStatusError):
        code = e.response.status_code
        if code == 429:
            return "Too many requests right now (429). Try again later."
        return f"The site answered with an error ({code}). Try again later."
    if isinstance(e, httpx.HTTPError):
        return f"Couldn't be reached ({e.__class__.__name__})."
    from ..logs import clean
    return clean(f"{e.__class__.__name__}: {e}")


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


# TMDB genre ids. IMDb-only genres (Biography, Musical, Sport…) are matched as keywords instead.
TMDB_GENRES = {
    "movie": {"action": 28, "adventure": 12, "animation": 16, "comedy": 35, "crime": 80, "documentary": 99,
              "drama": 18, "family": 10751, "fantasy": 14, "history": 36, "horror": 27, "music": 10402,
              "mystery": 9648, "romance": 10749, "science fiction": 878, "sci-fi": 878, "tv movie": 10770,
              "thriller": 53, "war": 10752, "western": 37},
    "tv": {"action": 10759, "adventure": 10759, "action & adventure": 10759, "animation": 16, "comedy": 35,
           "crime": 80, "documentary": 99, "drama": 18, "family": 10751, "kids": 10762, "mystery": 9648,
           "news": 10763, "reality": 10764, "science fiction": 10765, "sci-fi": 10765, "fantasy": 10765,
           "sci-fi & fantasy": 10765, "soap": 10766, "talk": 10767, "war": 10768, "war & politics": 10768,
           "western": 37},
}
GENRE_AS_KEYWORD = {"biography": "biography", "musical": "musical", "sport": "sport", "sports": "sport",
                    "film-noir": "film noir", "film noir": "film noir", "history": None}
DISCOVER_SORTS = {"popularity": "popularity.desc", "rating": "vote_average.desc", "newest": "{date}.desc",
                  "oldest": "{date}.asc", "votes": "vote_count.desc", "revenue": "revenue.desc"}
_name_cache: dict = {}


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


TMDB_MAX_PAGES = 100  # 20 titles a page
# How many titles to check when the collection doesn't say (the editor starts with the same numbers).
TMDB_DEFAULT_LIMIT = {"keyword": 500, "discover": 250}


def _id_from(value) -> str:
    m = re.search(r"(\d+)", str(value))
    if not m:
        raise SourceError(f"Couldn't find an ID in '{value}'.")
    return m.group(1)


def tmdb(source: dict, media: str, key: str) -> list[dict]:
    m = "tv" if media == "show" else "movie"
    kind = source.get("list", "trending_week")
    limit = int(source.get("limit") or TMDB_DEFAULT_LIMIT.get(kind, 50))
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
            while len(out) < limit and page <= TMDB_MAX_PAGES:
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
        elif kind == "discover":
            out = _discover(get, source, m, limit)
        elif kind == "keyword":
            kid = str(source.get("id") or "").strip()
            if not re.search(r"\d", kid):  # a keyword name: look it up
                found = get("/search/keyword", query=kid).get("results", [])
                exact = [k for k in found if k.get("name", "").lower() == kid.lower()]
                if not (exact or found):
                    raise SourceError(f"TMDB has no keyword called “{kid}”.")
                kid = str((exact or found)[0]["id"])
            page = 1
            while len(out) < limit and page <= TMDB_MAX_PAGES:
                data = get(f"/discover/{m}", with_keywords=_id_from(kid),
                           sort_by="popularity.desc", page=page)
                out.extend(_tmdb_row(r) for r in data.get("results", []))
                if page >= data.get("total_pages", 1):
                    break
                page += 1
        else:
            raise SourceError(f"Unknown TMDB list type '{kind}'.")
    return out[:limit] if kind not in ("list", "collection") else out


def _lookup_ids(get, kind: str, names: list[str]) -> list[str]:
    """Keyword or company names → TMDB ids (exact name match first, cached)."""
    ids = []
    for raw in names:
        name = str(raw).strip()
        if not name:
            continue
        if name.isdigit():
            ids.append(name)
            continue
        known = studios.company_ids(name) if kind == "company" else None
        if known:
            ids.extend(known)
            continue
        q = name.replace("-", " ") if kind == "keyword" else name
        ck = (kind, q.lower())
        if ck not in _name_cache:
            found = get(f"/search/{kind}", query=q).get("results", [])
            exact = [r for r in found if r.get("name", "").lower() == q.lower()]
            pick = exact[:3] if kind == "company" else exact[:1]
            if not pick and found:
                pick = found[:1]
            _name_cache[ck] = [str(r["id"]) for r in pick]
        ids.extend(_name_cache[ck])
    return list(dict.fromkeys(ids))


WATCH_KINDS = {"flatrate": "Subscription", "free": "Free", "ads": "Free with ads", "rent": "Rent", "buy": "Buy"}
JUSTWATCH_CREDIT = "Streaming data by JustWatch"
_providers_memo: dict = {}


def watch_providers(key: str, media: str = "movie", region: str = "US") -> list[dict]:
    """Streaming services TMDB knows in a country, most popular first: [{id, name, logo}]."""
    m = "tv" if media == "show" else "movie"
    region = str(region or "US").upper()[:2]
    hit = _providers_memo.get((m, region))
    if hit and time.time() - hit[0] < 86400:
        return hit[1]
    with _tmdb_client(key) as c:
        r = c.get(f"/watch/providers/{m}", params={"watch_region": region})
        if r.status_code == 401:
            raise SourceError("TMDB rejected the API key. Check it in Settings.")
        r.raise_for_status()
        rows = r.json().get("results") or []
    rows.sort(key=lambda p: ((p.get("display_priorities") or {}).get(region, p.get("display_priority", 999)),
                             p.get("provider_name", "")))
    out = [{"id": p["provider_id"], "name": p.get("provider_name", "?"),
            "logo": f"https://image.tmdb.org/t/p/w92{p['logo_path']}" if p.get("logo_path") else None} for p in rows]
    _providers_memo[(m, region)] = (time.time(), out)
    return out


def watch_regions(key: str) -> list[dict]:
    hit = _providers_memo.get("regions")
    if hit and time.time() - hit[0] < 7 * 86400:
        return hit[1]
    with _tmdb_client(key) as c:
        r = c.get("/watch/providers/regions")
        r.raise_for_status()
        rows = sorted(({"code": x["iso_3166_1"], "name": x.get("english_name") or x["iso_3166_1"]}
                       for x in r.json().get("results") or []), key=lambda x: x["name"])
    _providers_memo["regions"] = (time.time(), rows)
    return rows


def _discover(get, s: dict, m: str, limit: int) -> list[dict]:
    """TMDB Discover from readable settings: genres, keywords, companies, dates, rating, votes, language."""
    gmap = TMDB_GENRES[m]
    date = "primary_release_date" if m == "movie" else "first_air_date"
    params: dict = {"include_adult": "false"}
    genre_ids, keyword_names = [], list(s.get("keywords") or [])
    for g in s.get("genres") or []:
        gl = str(g).lower()
        if gl in gmap:
            genre_ids.append(str(gmap[gl]))
        elif GENRE_AS_KEYWORD.get(gl):
            keyword_names.append(GENRE_AS_KEYWORD[gl])
    if genre_ids:
        params["with_genres"] = ("|" if s.get("genres_mode") == "any" else ",").join(dict.fromkeys(genre_ids))
    without = [str(gmap[str(g).lower()]) for g in s.get("without_genres") or [] if str(g).lower() in gmap]
    if without:
        params["without_genres"] = ",".join(without)
    if keyword_names:
        kids = _lookup_ids(get, "keyword", keyword_names)
        if not kids:
            raise SourceError(f"TMDB has no keywords matching {', '.join(keyword_names)}.")
        params["with_keywords"] = "|".join(kids)
    if s.get("companies"):
        cids = _lookup_ids(get, "company", s["companies"])
        if not cids:
            raise SourceError(f"TMDB has no company called {', '.join(s['companies'])}.")
        params["with_companies"] = "|".join(cids)
    if s.get("date_from"):
        params[f"{date}.gte"] = str(s["date_from"])
    if s.get("date_to"):
        params[f"{date}.lte"] = str(s["date_to"])
    if s.get("min_rating"):
        params["vote_average.gte"] = float(s["min_rating"])
    if s.get("min_votes"):
        params["vote_count.gte"] = int(s["min_votes"])
    if s.get("language"):
        params["with_original_language"] = str(s["language"])
    params["sort_by"] = DISCOVER_SORTS.get(s.get("sort") or "popularity", "popularity.desc").format(date=date)
    # Streaming services (TMDB's watch-provider data comes from JustWatch)
    providers = [str(int(p)) for p in (s.get("providers") or []) if str(p).isdigit()]
    if providers:
        params["with_watch_providers"] = "|".join(providers)
        params["watch_region"] = str(s.get("region") or "US").upper()[:2]
        kinds = [k for k in (s.get("monetization") or ["flatrate"]) if k in WATCH_KINDS]
        params["with_watch_monetization_types"] = "|".join(kinds or ["flatrate"])
    # Any other TMDB Discover options, as Kometa's tmdb_discover gives them
    for k, v in (s.get("params") or {}).items():
        if re.fullmatch(r"[a-z_]+(\.(gte|lte))?", str(k)) and k not in ("page", "api_key", "language"):
            params[k] = ",".join(map(str, v)) if isinstance(v, list) else str(v).lower() if isinstance(v, bool) else str(v)
    out, page = [], 1
    while len(out) < limit and page <= TMDB_MAX_PAGES:
        data = get(f"/discover/{m}", page=page, **params)
        out.extend(_tmdb_row(r) for r in data.get("results", []))
        if page >= min(data.get("total_pages", 1), 500):
            break
        page += 1
    return out[:limit]


# ---- MDBList --------------------------------------------------------------

MDB_API = "https://api.mdblist.com"
MDB_URL = re.compile(r"https?://(?:www\.)?mdblist\.com/lists/([^/?#]+)/([^/?#]+)")
# MDBList's own lists of a franchise, lists it copies from other sites, and its official charts
MDB_FRANCHISE = re.compile(r"https?://(?:www\.)?mdblist\.com/(?:franchises|lists/system)/([^/?#]+)", re.I)
MDB_EXTERNAL = re.compile(r"https?://(?:www\.)?mdblist\.com/lists/[^/?#]+/external/(\d+)", re.I)
MDB_OFFICIAL = re.compile(r"https?://(?:www\.)?mdblist\.com/lists/official/(movies|shows)/([^/?#]+)", re.I)


MDB_PAGE = 1000      # MDBList returns at most 1,000 items per request
MDB_CEILING = 20000  # safety stop for enormous lists


def _mdb_check(r):
    if r.status_code in (401, 403):
        raise SourceError("MDBList says this API key isn't valid. Copy it from mdblist.com/preferences (API Access).")
    if r.status_code == 429:
        raise SourceError("MDBList's daily request limit is used up. It resets tomorrow.")
    if r.status_code == 404:
        raise SourceError("MDBList couldn't find that list (is it public?).")
    r.raise_for_status()


def _mdb_get(path: str, key: str, **params):
    r = httpx.get(f"{MDB_API}{path}", params={"apikey": key, **params}, headers=UA, timeout=TIMEOUT)
    _mdb_check(r)
    return r.json()


def _mdb_raw_count(data) -> int:
    if isinstance(data, dict):
        if isinstance(data.get("items"), list):
            return len(data["items"])
        return len(data.get("movies") or []) + len(data.get("shows") or [])
    return len(data or [])


def _mdb_pages(fetch, media: str, want: int) -> list[dict]:
    """Read a list page by page until MDBList says there's no more (or we have enough).

    fetch(offset, cursor) returns (json, headers)."""
    out, offset, seen = [], 0, set()
    while True:
        data, headers = fetch(offset, None)
        n = _mdb_raw_count(data)
        rows = _mdb_rows(data, media)
        keys = {(r["tmdb"], r["imdb"], r["tvdb"], r["title"]) for r in rows}
        if offset and keys and keys <= seen:
            return out  # MDBList sent the same page again: stop rather than loop
        seen |= keys
        out.extend(rows)
        offset += n
        pag = data.get("pagination") if isinstance(data, dict) and isinstance(data.get("pagination"), dict) else {}
        more = pag.get("has_more")
        if more is None and headers.get("x-has-more") is not None:
            more = str(headers.get("x-has-more")).lower() == "true"
        if more is None:
            more = n >= MDB_PAGE  # no signal: a full page means there may be more
        if not n or not more or len(out) >= want or offset >= MDB_CEILING:
            return out


def _mdb_rows(data, media: str) -> list[dict]:
    """Normalise MDBList item payloads (API or public JSON) into source rows."""
    if isinstance(data, dict):
        if "items" in data and isinstance(data["items"], list):
            rows = data["items"]
        else:
            rows = (data.get("movies") or []) + (data.get("shows") or [])
    else:
        rows = data or []
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        mt = row.get("mediatype") or row.get("media_type")
        if mt and ((media == "show") != (mt in ("show", "tv"))):
            continue
        ids = row.get("ids") or {}
        tmdb = ids.get("tmdb") or row.get("tmdb_id") or row.get("id")
        tvdb = ids.get("tvdb") or row.get("tvdb_id")
        out.append({"tmdb": str(tmdb) if tmdb else None,
                    "imdb": ids.get("imdb") or row.get("imdb_id"),
                    "tvdb": str(tvdb) if tvdb else None,
                    "title": row.get("title", "?"), "year": row.get("release_year") or row.get("year")})
    return out


def _mdb_list_path(url: str, key: str) -> Optional[str]:
    """Where the API keeps the titles of a list that doesn't go by user and name. None: an ordinary list."""
    m = MDB_FRANCHISE.match(url)
    if m:  # asking by name gives an empty list, so look up its number first
        found = _mdb_get(f"/lists/system/{m.group(1).lower()}", key)
        found = found[0] if isinstance(found, list) and found else found
        if not isinstance(found, dict) or not str(found.get("id") or "").isdigit():
            raise SourceError("MDBList couldn't find that franchise.")
        return f"/lists/{found['id']}/items"
    m = MDB_EXTERNAL.match(url)
    if m:
        return f"/external/lists/{m.group(1)}/items"
    m = MDB_OFFICIAL.match(url)
    return f"/lists/official/{m.group(2)}/items" if m else None


def mdblist(source: dict, media: str, key: str = "") -> list[dict]:
    url = str(source.get("url") or "").strip().rstrip("/")
    m = MDB_OFFICIAL.match(url) or MDB_URL.match(url) or MDB_FRANCHISE.match(url)
    if not key and (MDB_FRANCHISE.match(url) or MDB_EXTERNAL.match(url)):
        raise SourceError("This MDBList list needs an API key. Add one in Settings (it's free).")
    list_id = str(source.get("list_id") or "").strip()
    if not m and not list_id:
        raise SourceError("Paste an MDBList list link like https://mdblist.com/lists/user/list-name")
    limit = source.get("limit")
    want = min(int(limit), MDB_CEILING) if limit else MDB_CEILING
    if key:
        path = (url and _mdb_list_path(url, key)) or (
            f"/lists/{m.group(1)}/{m.group(2)}/items" if m else f"/lists/{int(list_id)}/items")
        extra = {"mediatype": "show" if media == "show" else "movie"} if MDB_OFFICIAL.match(url) else {}

        def fetch(offset, cursor):
            params = {"apikey": key, "unified": "true", "limit": MDB_PAGE, "offset": offset, **extra}
            r = httpx.get(f"{MDB_API}{path}", params=params, headers=UA, timeout=TIMEOUT)
            _mdb_check(r)
            return r.json(), r.headers
    else:
        def fetch(offset, cursor):
            r = httpx.get(m.group(0) + "/json", params={"limit": MDB_PAGE, "offset": offset}, headers=UA,
                          timeout=TIMEOUT, follow_redirects=True)
            if r.status_code == 404:
                raise SourceError("MDBList couldn't find that list (is it public?).")
            if r.status_code in (401, 403):
                raise SourceError("MDBList wants an API key for this. Add one in Settings.")
            r.raise_for_status()
            return r.json(), {}  # the public feed gives no paging signal: a short page means the end
    out = _mdb_pages(fetch, media, want)
    return out[: int(limit)] if limit else out


def _mdb_list_card(row: dict) -> dict:
    owner = row.get("user") if isinstance(row.get("user"), dict) else {}
    user = row.get("user_name") or row.get("username") or owner.get("username") or owner.get("name")
    slug = row.get("slug")
    url = f"https://mdblist.com/lists/{user}/{slug}" if user and slug else None
    mt = row.get("mediatype") or ""
    return {"id": row.get("id"), "name": row.get("name") or slug or "List", "user": user, "slug": slug,
            "url": url, "items": row.get("items") or row.get("items_count"),
            "mediatype": "show" if mt in ("show", "tv") else "movie" if mt == "movie" else "mixed",
            "dynamic": bool(row.get("dynamic")), "likes": row.get("likes")}


def mdblist_lists(key: str, query: str = "") -> list[dict]:
    """Your own lists (no query) or a search of public lists."""
    if not key:
        raise SourceError("Add an MDBList API key in Settings first.")
    data = _mdb_get("/lists/search", key, query=query) if query else _mdb_get("/lists/user", key)
    if isinstance(data, dict):
        data = data.get("lists") or data.get("results") or []
    return [_mdb_list_card(r) for r in data if isinstance(r, dict)]


# ---- Trakt ----------------------------------------------------------------

TRAKT_CHARTS = {
    "trending": "Trending", "popular": "Popular", "anticipated": "Most anticipated",
    "boxoffice": "Box office (movies)",
    "watched/weekly": "Most watched this week", "watched/monthly": "Most watched this month",
    "watched/yearly": "Most watched this year", "watched/all": "Most watched ever",
    "recommended/weekly": "Most recommended this week", "recommended/monthly": "Most recommended this month",
    "recommended/yearly": "Most recommended this year", "recommended/all": "Most recommended ever",
    "played/weekly": "Most played this week", "collected/weekly": "Most collected this week",
}
TRAKT_PERIODS = ("daily", "weekly", "monthly", "yearly", "all")
TRAKT_PERIOD_CHART = re.compile(r"^(watched|played|collected|recommended)/(daily|weekly|monthly|yearly|all)$")
_PERIOD_WORDS = {"daily": "today", "weekly": "this week", "monthly": "this month", "yearly": "this year", "all": "ever"}


def trakt_chart_label(chart: str) -> str:
    if chart in TRAKT_CHARTS:
        return TRAKT_CHARTS[chart]
    m = TRAKT_PERIOD_CHART.match(chart or "")
    if m:
        return f"Most {m.group(1)} {_PERIOD_WORDS[m.group(2)]}"
    return chart or "?"


TRAKT_PERSONAL = {"recommendations": "Recommended for you", "watchlist": "Your watchlist",
                  "collection": "Your Trakt collection"}
TRAKT_FILTERS = ("genres", "languages", "countries", "years", "certifications", "ratings", "runtimes")
TRAKT_LIST_URL = re.compile(r"trakt\.tv/users/([^/]+)/(?:lists/([^/?#]+)|(watchlist))")


def _trakt_headers(client_id: str, auth: bool = False) -> dict:
    h = {**UA, "trakt-api-version": "2", "trakt-api-key": client_id, "Content-Type": "application/json"}
    if auth:
        from . import trakt_auth
        try:
            tok = trakt_auth.token()
        except trakt_auth.TraktAuthError as e:
            raise SourceError(str(e))
        if not tok:
            raise SourceError("This needs you to sign in to Trakt (Settings → Trakt).")
        h["Authorization"] = f"Bearer {tok}"
    return h


TRAKT_PAGE = 250       # the most Trakt sends per request
TRAKT_CEILING = 20000  # safety stop


def _trakt_get(path: str, headers: dict, params: dict) -> list:
    return _trakt_page(path, headers, params)[0]


def _trakt_all(path: str, headers: dict, params: dict, want: Optional[int]) -> list:
    """Every page of a Trakt list, or as many as `want` needs. Without asking, Trakt sends only the first 100."""
    want = min(want or TRAKT_CEILING, TRAKT_CEILING)
    size = min(want, TRAKT_PAGE)
    out, page, last = [], 1, None
    while True:
        rows, pages = _trakt_page(path, headers, {**params, "limit": size, **({"page": page} if page > 1 else {})})
        if rows and rows == last:
            return out[:want]  # the same page again: stop rather than loop
        out.extend(rows)
        last = rows
        # no page count sent: a page of 100 or more (or a full one) may have more after it
        more = page < pages if pages is not None else len(rows) >= min(size, 100)
        if not rows or not more or len(out) >= want:
            return out[:want]
        page += 1


def _trakt_page(path: str, headers: dict, params: dict) -> tuple[list, Optional[int]]:
    """One request: (rows, how many pages there are, if Trakt says)."""
    r = httpx.get(f"https://api.trakt.tv{path}", headers=headers, params=params, timeout=TIMEOUT)
    if r.status_code == 401:
        raise SourceError("Trakt wants you signed in for this (Settings → Trakt), or the Client ID is wrong.")
    if r.status_code == 403:
        raise SourceError("Trakt rejected the Client ID, or the list is private. If it worked before, check at "
                          "developer.trakt.tv/apps that your GitHub account is linked: Trakt needs that for every app.")
    if r.status_code == 404:
        raise SourceError("Trakt couldn't find that list.")
    if r.status_code == 420:
        raise SourceError("Trakt says this account has hit its list limit.")
    r.raise_for_status()
    data = r.json()
    pages = r.headers.get("x-pagination-page-count", "")
    return (data if isinstance(data, list) else []), (int(pages) if pages.isdigit() else None)


def _trakt_rows(data: list, one: str) -> list[dict]:
    out = []
    for row in data:
        obj = row.get(one) or (row if "ids" in row else None)
        if not obj:
            continue
        ids = obj.get("ids", {})
        out.append({"tmdb": str(ids["tmdb"]) if ids.get("tmdb") else None, "imdb": ids.get("imdb"),
                    "tvdb": str(ids["tvdb"]) if ids.get("tvdb") else None,
                    "title": obj.get("title", "?"), "year": obj.get("year")})
    return out


def _signed_in() -> bool:
    from .. import db
    return bool((db.get_setting("trakt_auth") or {}).get("access_token"))


def trakt(source: dict, media: str, client_id: str) -> list[dict]:
    if not client_id:
        raise SourceError("Add a Trakt Client ID in Settings to use Trakt lists.")
    kind = "shows" if media == "show" else "movies"
    one = "show" if media == "show" else "movie"
    limit = int(source["limit"]) if source.get("limit") else None  # lists: all of it unless told otherwise
    personal = source.get("personal")
    if personal:
        if personal not in TRAKT_PERSONAL:
            raise SourceError(f"Unknown Trakt option '{personal}'.")
        h = _trakt_headers(client_id, auth=True)
        if personal == "recommendations":
            data = _trakt_get(f"/recommendations/{kind}", h, {"limit": min(limit or 100, 100), "ignore_collected": "false"})
        elif personal == "watchlist":
            data = _trakt_all(f"/sync/watchlist/{kind}/rank", h, {}, limit)
        else:
            data = _trakt_all(f"/sync/collection/{kind}", h, {}, limit)
        return _trakt_rows(data, one)[:limit]
    if source.get("url") or source.get("list_slug"):
        if source.get("list_slug"):
            user, slug, watch = "me", source["list_slug"], None
        else:
            m = TRAKT_LIST_URL.search(source["url"])
            if not m:
                raise SourceError("Paste a Trakt list link like https://trakt.tv/users/name/lists/list-name")
            user, slug, watch = m.group(1), m.group(2), m.group(3)
        # Signed in, your own private lists work too.
        h = _trakt_headers(client_id, auth=_signed_in())
        path = f"/users/{user}/watchlist/{kind}/rank" if watch else f"/users/{user}/lists/{slug}/items/{one}"
        return _trakt_rows(_trakt_all(path, h, {}, limit), one)[:limit]
    chart = source.get("chart", "trending")
    if chart not in TRAKT_CHARTS and not TRAKT_PERIOD_CHART.match(chart):
        raise SourceError(f"Unknown Trakt chart '{chart}'.")
    if chart == "boxoffice" and media == "show":
        raise SourceError("Trakt's box office chart is movies only.")
    params = {}
    for k, v in (source.get("filters") or {}).items():
        if k in TRAKT_FILTERS and v not in (None, "", []):
            params[k] = ",".join(str(x).strip() for x in v) if isinstance(v, list) else str(v).replace(" ", "")
    return _trakt_rows(_trakt_all(f"/{kind}/{chart}", _trakt_headers(client_id), params, limit or 50), one)


def trakt_my_lists(client_id: str) -> list[dict]:
    """Your own Trakt lists (signed in), for the editor's picker."""
    if not client_id:
        raise SourceError("Add a Trakt Client ID in Settings first.")
    data = _trakt_get("/users/me/lists", _trakt_headers(client_id, auth=True), {})
    out = []
    for l in data:
        ids = l.get("ids") or {}
        out.append({"name": l.get("name") or ids.get("slug"), "slug": ids.get("slug") or str(ids.get("trakt")),
                    "items": l.get("item_count"), "privacy": l.get("privacy")})
    return out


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
        if service == "mdblist":
            user = _mdb_get("/user", key)
            name = user.get("username") or user.get("name") if isinstance(user, dict) else None
            try:
                count = len(mdblist_lists(key))
                lists = f"{count} of your lists found" if count != 1 else "1 of your lists found"
            except SourceError:
                lists = "connected"
            return f"MDBList is working{f' for {name}' if name else ''}: {lists}."
        if service == "trakt":
            r = httpx.get("https://api.trakt.tv/movies/trending", params={"limit": 1}, timeout=TIMEOUT,
                          headers={**UA, "trakt-api-version": "2", "trakt-api-key": key})
            if r.status_code in (401, 403):
                raise SourceError("Trakt says this Client ID isn't valid. Use the Client ID (not the Client Secret) from your Trakt "
                                  "app, and check at developer.trakt.tv/apps that your GitHub account is linked.")
            r.raise_for_status()
            row = (r.json() or [{}])[0]
            title = (row.get("movie") or {}).get("title", "something")
            return f"Trakt is working. Trending now: {title} ({row.get('watchers', 0)} watching)."
    except SourceError:
        raise
    except httpx.HTTPStatusError as e:
        name = {"tmdb": "TMDB", "trakt": "Trakt", "mdblist": "MDBList"}.get(service, service)
        raise SourceError(f"{name} answered with an error ({e.response.status_code}). Try again in a minute.")
    except httpx.HTTPError as e:
        name = {"tmdb": "TMDB", "trakt": "Trakt", "mdblist": "MDBList"}.get(service, service)
        raise SourceError(f"Couldn't reach {name} from the container ({e.__class__.__name__}). Check the server's internet/DNS.")
    raise SourceError("Unknown service.")


_fetch_memo: dict = {}
FETCH_TTL = 600          # list results are reused for 10 minutes
STUDIO_TTL = 20 * 3600   # what a studio has made hardly changes, and is up to 100 requests
FETCH_MEMO_MAX = 500


def fetch(source: dict, media: str, settings: dict) -> list[dict]:
    """A source's titles. Results are kept briefly, so many builds in a row don't refetch the same list."""
    import json as _json
    key = _json.dumps([source, media], sort_keys=True, default=str)
    hit = _fetch_memo.get(key)
    studio = source.get("companies") and source.get("sort") == "votes" and not source.get("providers")
    if hit and time.time() - hit[0] < (STUDIO_TTL if studio else FETCH_TTL):
        return [dict(r) for r in hit[1]]
    rows = _fetch(source, media, settings)
    if len(_fetch_memo) >= FETCH_MEMO_MAX:
        for k in sorted(_fetch_memo, key=lambda k: _fetch_memo[k][0])[: FETCH_MEMO_MAX // 5]:
            _fetch_memo.pop(k, None)
    _fetch_memo[key] = (time.time(), [dict(r) for r in rows])
    return rows


def _fetch(source: dict, media: str, settings: dict) -> list[dict]:
    t = source.get("type")
    if t == "tmdb":
        return tmdb(source, media, settings.get("tmdb_key", ""))
    if t == "mdblist":
        return mdblist(source, media, settings.get("mdblist_key", ""))
    if t == "trakt":
        return trakt(source, media, settings.get("trakt_client_id", ""))
    if t == "imdb":
        from . import imdb
        try:
            return imdb.fetch(source, media)
        except imdb.ImdbError as e:
            raise SourceError(str(e))
    if t == "letterboxd":
        from . import letterboxd
        try:
            return letterboxd.fetch(source, media)
        except letterboxd.LetterboxdError as e:
            raise SourceError(str(e))
    raise SourceError(f"Unknown source type '{t}'.")


def describe(source: dict) -> str:
    t = source.get("type")
    if t == "plex":
        return "Your library"
    if t == "tmdb":
        k = source.get("list")
        if k in TMDB_LISTS:
            return f"TMDB · {TMDB_LISTS[k][0]}"
        if k == "discover":
            bits = [", ".join(source.get("genres") or [])]
            if source.get("keywords"):
                bits.append("keywords: " + ", ".join(source["keywords"][:3]) + ("…" if len(source["keywords"]) > 3 else ""))
            if source.get("companies"):
                co = source["companies"]
                bits.append(", ".join(co[:2]) + (f" and {len(co) - 2} more" if len(co) > 2 else ""))
            if source.get("date_from") or source.get("date_to"):
                bits.append(f"{str(source.get('date_from') or '')[:4]}–{str(source.get('date_to') or '')[:4]}")
            if source.get("providers"):
                names = source.get("provider_names") or [f"service {p}" for p in source["providers"]]
                bits.insert(0, "on " + " or ".join(names[:3]) + ("…" if len(names) > 3 else ""))
                return "Streaming · " + " · ".join(b for b in bits if b) + f" ({JUSTWATCH_CREDIT})"
            return "TMDB search · " + (" · ".join(b for b in bits if b) or "everything")
        return f"TMDB {k} {source.get('id', '')}".strip()
    if t == "mdblist":
        return f"MDBList · {source['name']}" if source.get("name") else "MDBList list"
    if t == "trakt":
        if source.get("personal"):
            return f"Trakt · {TRAKT_PERSONAL.get(source['personal'], source['personal'])}"
        if source.get("list_slug"):
            return f"Trakt · {source.get('name') or source['list_slug']}"
        return "Trakt list" if source.get("url") else f"Trakt · {trakt_chart_label(source.get('chart'))}"
    if t == "imdb":
        from . import imdb
        return imdb.describe(source)
    if t == "letterboxd":
        from . import letterboxd
        return letterboxd.describe(source)
    if t == "items":
        return "Hand-picked items"
    return t or "?"
