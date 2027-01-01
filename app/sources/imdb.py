"""IMDb lists, charts and searches (awards included) through IMDb's GraphQL API.

The same public endpoint Kometa uses. No account or key is needed. Each fetcher returns
rows of {imdb, title, year, kind}, in IMDb's order.
"""
from __future__ import annotations

import re
import time
from typing import Optional

import httpx

from .. import config

GRAPHQL = "https://api.graphql.imdb.com/"
HEADERS = {
    "content-type": "application/json",
    "x-imdb-client-name": "imdb-web-next",
    "User-Agent": f"Mozilla/5.0 (compatible; {config.APP_NAME}/{config.VERSION})",
}
# Fallback: the persisted-query hashes Kometa keeps up to date, used if a plain query is refused.
HASH_URLS = {
    "search": "https://raw.githubusercontent.com/Kometa-Team/IMDb-Hash/master/HASH",
    "list": "https://raw.githubusercontent.com/Kometa-Team/IMDb-Hash/master/LIST_HASH",
}
TIMEOUT = 30
MAX_ITEMS = 2000


class ImdbError(Exception):
    pass


# ---- what people can pick ---------------------------------------------------

CHARTS = {
    "top_movies": ("Top 250 movies", "TOP_RATED_MOVIES", 250),
    "popular_movies": ("Most popular movies", "MOST_POPULAR_MOVIES", 100),
    "top_english": ("Top rated English movies", "TOP_RATED_ENGLISH_MOVIES", 250),
    "lowest_rated": ("Lowest rated movies", "LOWEST_RATED_MOVIES", 100),
    "top_shows": ("Top 250 TV shows", "TOP_RATED_TV_SHOWS", 250),
    "popular_shows": ("Most popular TV shows", "MOST_POPULAR_TV_SHOWS", 100),
    "box_office": ("Box office this weekend", None, 50),
}

# Award shows, keyed like Kometa's imdb_search events.
EVENTS = {
    "oscar": ("Oscars (any category)", {"eventId": "ev0000003"}),
    "oscar_picture,oscar_director": ("Oscars: Best Picture or Director", None),
    "oscar_picture": ("Oscars: Best Picture", {"eventId": "ev0000003", "searchAwardCategoryId": "bestPicture"}),
    "oscar_director": ("Oscars: Best Director", {"eventId": "ev0000003", "searchAwardCategoryId": "bestDirector"}),
    "golden": ("Golden Globes", {"eventId": "ev0000292"}),
    "bafta": ("BAFTA", {"eventId": "ev0000123"}),
    "cannes": ("Cannes", {"eventId": "ev0000147"}),
    "sundance": ("Sundance", {"eventId": "ev0000631"}),
    "spirit": ("Independent Spirit", {"eventId": "ev0000349"}),
    "choice": ("Critics' Choice", {"eventId": "ev0000133"}),
    "emmy": ("Emmys", {"eventId": "ev0000223"}),
    "razzie": ("Razzies", {"eventId": "ev0000558"}),
    "national_film_board_preserved": ("National Film Registry", {"eventId": "ev0000468"}),
}

TITLE_TYPES = {
    "movie": "movie", "tv_series": "tvSeries", "short": "short", "tv_episode": "tvEpisode",
    "tv_mini_series": "tvMiniSeries", "tv_movie": "tvMovie", "tv_special": "tvSpecial",
    "tv_short": "tvShort", "video": "video", "documentary": "documentary",
}
SORTS = {"popularity": "POPULARITY", "title": "TITLE_REGIONAL", "rating": "USER_RATING",
         "votes": "USER_RATING_COUNT", "box_office": "BOX_OFFICE_GROSS_DOMESTIC",
         "runtime": "RUNTIME", "year": "YEAR", "release": "RELEASE_DATE"}
GENRE_FIX = {"sci-fi": "Sci-Fi", "film-noir": "Film-Noir", "game-show": "Game-Show",
             "reality-tv": "Reality-TV", "talk-show": "Talk-Show"}
COMPANIES = {
    "fox": ["co0000756", "co0176225", "co0201557", "co0017497"],
    "dreamworks": ["co0067641", "co0040938", "co0252576", "co0003158"],
    "mgm": ["co0007143", "co0026841"], "paramount": ["co0023400"],
    "sony": ["co0050868", "co0026545", "co0121181"],
    "universal": ["co0005073", "co0055277", "co0042399"],
    "disney": ["co0008970", "co0017902", "co0098836", "co0059516", "co0092035", "co0049348"],
    "warner": ["co0002663", "co0005035", "co0863266", "co0072876", "co0080422", "co0046718"],
}
MOVIE_KINDS = {"movie", "tvMovie", "video", "short", "documentary", "tvSpecial", "tvShort"}
SHOW_KINDS = {"tvSeries", "tvMiniSeries"}

# Search options Shelfwise can pass to IMDb (the same names Kometa uses).
SEARCH_KEYS = {
    "limit", "sort_by", "type", "type.not", "release.after", "release.before", "rating.gte",
    "rating.lte", "votes.gte", "votes.lte", "genre", "genre.any", "genre.not", "keyword",
    "keyword.any", "keyword.not", "language", "language.any", "language.not", "language.primary",
    "country", "country.any", "country.not", "country.origin", "event", "event.winning", "company",
    "imdb_top", "imdb_bottom", "popularity.gte", "popularity.lte", "title", "content_rating",
    "runtime.gte", "runtime.lte", "series", "series.not", "list", "list.any", "list.not", "adult",
}


def _split(v) -> list:
    if v is None or v == "":
        return []
    if isinstance(v, (list, tuple)):
        out = []
        for x in v:
            out.extend(_split(x))
        return out
    return [p.strip() for p in str(v).split(",") if p.strip()]


def list_id(value) -> str:
    m = re.search(r"(ls\d+)", str(value or ""))
    if not m:
        raise ImdbError("Paste an IMDb list link like https://www.imdb.com/list/ls055592025/")
    return m.group(1)


# ---- requests ---------------------------------------------------------------

_hashes: dict = {}


def _post(body: dict, client: Optional[httpx.Client] = None) -> dict:
    c = client or httpx
    try:
        r = c.post(GRAPHQL, json=body, headers=HEADERS, timeout=TIMEOUT)
    except httpx.HTTPError as e:
        raise ImdbError(f"Couldn't reach IMDb from the container ({e.__class__.__name__}).")
    if r.status_code == 429:
        raise ImdbError("IMDb is rate limiting requests. Try again in a few minutes.")
    if r.status_code >= 400 and r.status_code != 400:
        raise ImdbError(f"IMDb answered with an error ({r.status_code}).")
    try:
        return r.json()
    except ValueError:
        raise ImdbError("IMDb sent back something unexpected.")


def _errors(data: dict) -> Optional[str]:
    errs = data.get("errors") or []
    if not errs:
        return None
    e = errs[0]
    code = (e.get("extensions") or {}).get("code", "")
    if code == "RESOURCE_NOT_FOUND":
        return "IMDb couldn't find that list."
    if code == "FORBIDDEN":
        return "That IMDb list is private. Make it public on IMDb and try again."
    return e.get("message") or "IMDb returned an error."


def _hash(kind: str, client=None) -> str:
    if kind not in _hashes:
        c = client or httpx
        try:
            _hashes[kind] = c.get(HASH_URLS[kind], timeout=TIMEOUT).text.strip()
        except httpx.HTTPError as e:
            raise ImdbError(f"Couldn't load IMDb's query id ({e.__class__.__name__}).")
    return _hashes[kind]


def _row(title: dict) -> Optional[dict]:
    if not isinstance(title, dict) or not str(title.get("id", "")).startswith("tt"):
        return None
    return {"imdb": title["id"],
            "title": ((title.get("titleText") or {}).get("text")) or title["id"],
            "year": (title.get("releaseYear") or {}).get("year"),
            "kind": (title.get("titleType") or {}).get("id")}


TITLE_FIELDS = "id titleText { text } releaseYear { year } titleType { id }"


def _paged(make_plain, make_persisted, pick, limit: int, page: int, client=None) -> list[dict]:
    """Walk IMDb's cursor pages. Tries a plain query, then the persisted one if IMDb refuses it."""
    for attempt, make in enumerate((make_plain, make_persisted)):
        rows: list = []
        after = None
        try:
            while True:
                data = _post(make(min(page, limit - len(rows)), after), client)
                err = _errors(data)
                if err:
                    raise ImdbError(err)
                block = pick(data.get("data") or {})
                if block is None:
                    raise ImdbError("IMDb's answer didn't have the expected shape.")
                for edge in block.get("edges") or []:
                    r = _row(edge.get("node", {}).get("title") if "node" in edge
                             else edge.get("listItem"))
                    if r:
                        rows.append(r)
                info = block.get("pageInfo") or {}
                after = info.get("endCursor")
                if len(rows) >= limit or not info.get("hasNextPage") or not after:
                    return rows[:limit]
        except ImdbError as e:
            msg = str(e)
            # list errors that a different query won't fix
            if attempt == 1 or msg.startswith(("IMDb couldn't find", "That IMDb list is private",
                                               "Couldn't reach", "IMDb is rate limiting")):
                raise
    return []


# ---- lists ----------------------------------------------------------------------

def imdb_list(value, limit: int = 1000, client=None) -> list[dict]:
    lid = list_id(value)
    limit = max(1, min(int(limit or 1000), MAX_ITEMS))

    def plain(first, after):
        q = ("query L($id: ID!, $first: Int!, $after: String) { list(id: $id) { "
             "titleListItemSearch(first: $first, after: $after) { total pageInfo { hasNextPage endCursor } "
             f"edges {{ listItem {{ ... on Title {{ {TITLE_FIELDS} }} }} }} }} }} }}")
        return {"query": q, "variables": {"id": lid, "first": first, "after": after}}

    def persisted(first, after):
        v = {"locale": "en-US", "first": min(first, 100), "lsConst": lid, "isInPace": False,
             "sort": {"by": "LIST_ORDER", "order": "ASC"}}
        if after:
            v["after"] = after
        return {"operationName": "TitleListMainPage", "variables": v,
                "extensions": {"persistedQuery": {"version": 1, "sha256Hash": _hash("list", client)}}}

    return _paged(plain, persisted, lambda d: (d.get("list") or {}).get("titleListItemSearch"),
                  limit, 250, client)


# ---- charts ----------------------------------------------------------------------

def chart(name: str, limit: Optional[int] = None, client=None) -> list[dict]:
    if name not in CHARTS:
        raise ImdbError(f"Unknown IMDb chart '{name}'.")
    _, kind, size = CHARTS[name]
    if kind is None:
        q = f"{{ boxOfficeWeekendChart(limit: 50) {{ entries {{ title {{ {TITLE_FIELDS} }} }} }} }}"
        data = _post({"query": q}, client)
        err = _errors(data)
        if err:
            raise ImdbError(err)
        entries = ((data.get("data") or {}).get("boxOfficeWeekendChart") or {}).get("entries") or []
        rows = [r for r in (_row(e.get("title")) for e in entries) if r]
    else:
        q = f"{{ chartTitles(chart: {{ chartType: {kind} }}, first: {size}) {{ edges {{ node {{ {TITLE_FIELDS} }} }} }} }}"
        data = _post({"query": q}, client)
        err = _errors(data)
        if err:
            raise ImdbError(err)
        edges = ((data.get("data") or {}).get("chartTitles") or {}).get("edges") or []
        rows = [r for r in (_row(e.get("node")) for e in edges) if r]
    return rows[: int(limit)] if limit else rows


# ---- search (awards and everything else IMDb can filter on) ----------------------------

def _award_entries(names: list, winning: bool) -> list:
    out = []
    for name in names:
        name = str(name).strip()
        parts = [name] if name in EVENTS and EVENTS[name][1] else name.split(",")
        for p in parts:
            p = p.strip()
            spec = EVENTS.get(p, (None, None))[1] or ({"eventId": p} if p.startswith("ev") else None)
            if spec is None:
                raise ImdbError(f"Unknown award '{p}'.")
            spec = dict(spec)
            if winning:
                spec["winnerFilter"] = "WINNER_ONLY"
            out.append(spec)
    return out


def search_constraints(s: dict) -> tuple[dict, dict]:
    """Turn Kometa-style imdb_search options into IMDb's constraints and sort."""
    c: dict = {}

    def mods(base, table, key, transform=lambda x: x, obj=None):
        for suffix, imdb_key in table:
            k = f"{base}.{suffix}" if suffix else base
            vals = _split(s.get(k))
            if vals:
                vals = [transform(v) for v in vals]
                if obj:
                    vals = [{obj: v} for v in vals]
                c.setdefault(key[0], {})[f"{imdb_key}{key[1]}"] = vals

    if s.get("type"):
        c["titleTypeConstraint"] = {"anyTitleTypeIds": [TITLE_TYPES.get(t, t) for t in _split(s["type"])]}
    if s.get("type.not"):
        c.setdefault("titleTypeConstraint", {})["excludeTitleTypeIds"] = [TITLE_TYPES.get(t, t) for t in _split(s["type.not"])]
    rel = {k2: str(s[k1]) for k1, k2 in (("release.after", "start"), ("release.before", "end")) if s.get(k1)}
    if rel:
        c["releaseDateConstraint"] = {"releaseDateRange": rel}
    rating = {k2: float(s[k1]) for k1, k2 in (("rating.gte", "min"), ("rating.lte", "max")) if s.get(k1) not in (None, "")}
    votes = {k2: int(s[k1]) for k1, k2 in (("votes.gte", "min"), ("votes.lte", "max")) if s.get(k1) not in (None, "")}
    if rating or votes:
        c["userRatingsConstraint"] = {**({"aggregateRatingRange": rating} if rating else {}),
                                      **({"ratingsCountRange": votes} if votes else {})}
    if s.get("title"):
        c["titleTextConstraint"] = {"searchTerm": str(s["title"])}
    genre = lambda g: GENRE_FIX.get(g.lower(), g.title() if g.islower() else g)  # noqa: E731
    mods("genre", [("", "all"), ("any", "any"), ("not", "exclude")], ("genreConstraint", "GenreIds"), genre)
    mods("keyword", [("", "all"), ("any", "any"), ("not", "exclude")], ("keywordConstraint", "Keywords"),
         lambda k: k.replace(" ", "-"))
    mods("language", [("", "all"), ("any", "any"), ("not", "exclude"), ("primary", "anyPrimary")],
         ("languageConstraint", "Languages"))
    mods("country", [("", "all"), ("any", "any"), ("not", "exclude"), ("origin", "anyPrimary")],
         ("originCountryConstraint", "Countries"))
    mods("series", [("", "any"), ("not", "exclude")], ("episodicConstraint", "SeriesIds"))
    mods("content_rating", [("", "anyRegionCertificateRatings")], ("certificateConstraint", ""))
    for suffix, k in (("", "inAllLists"), ("any", "inAnyList"), ("not", "notInAnyList")):
        vals = _split(s.get(f"list.{suffix}" if suffix else "list"))
        if vals:
            c.setdefault("listConstraint", {})[k] = [list_id(v) for v in vals]
    runtime = {k2: int(s[k1]) for k1, k2 in (("runtime.gte", "min"), ("runtime.lte", "max")) if s.get(k1)}
    if runtime:
        c["runtimeConstraint"] = {"runtimeRangeMinutes": runtime}
    awards = _award_entries(_split(s.get("event")), False) + _award_entries(_split(s.get("event.winning")), True)
    if awards:
        c["awardConstraint"] = {"allEventNominations": awards}
    ranks = []
    if s.get("imdb_top"):
        ranks.append({"rankRange": {"max": int(s["imdb_top"])}, "rankedTitleListType": "TOP_RATED_MOVIES"})
    if s.get("imdb_bottom"):
        ranks.append({"rankRange": {"max": int(s["imdb_bottom"])}, "rankedTitleListType": "LOWEST_RATED_MOVIES"})
    pop = {k2: int(s[k1]) for k1, k2 in (("popularity.gte", "min"), ("popularity.lte", "max")) if s.get(k1)}
    if pop:
        ranks.append({"rankRange": pop, "rankedTitleListType": "TITLE_METER"})
    if ranks:
        c["rankedTitleListConstraint"] = {"allRankedTitleLists": ranks}
    if s.get("company"):
        ids = []
        for co in _split(s["company"]):
            ids.extend(COMPANIES.get(co.lower(), [co]))
        c["creditedCompanyConstraint"] = {"anyCompanyIds": ids}
    if s.get("adult") in (True, "true", "True"):
        c["explicitContentConstraint"] = {"explicitContentFilter": "INCLUDE_ADULT"}
    by, _, order = str(s.get("sort_by") or "popularity.asc").partition(".")
    sort = {"sortBy": SORTS.get(by, "POPULARITY"), "sortOrder": (order or "asc").upper()}
    return c, sort


def search(s: dict, client=None) -> list[dict]:
    constraints, sort = search_constraints(s)
    if not constraints:
        raise ImdbError("Pick at least one thing to search IMDb for (an award, genre, keyword…).")
    limit = max(1, min(int(s.get("limit") or 250), MAX_ITEMS))
    if "titleTypeConstraint" not in constraints:
        constraints["titleTypeConstraint"] = {"anyTitleTypeIds": []}

    def plain(first, after):
        q = ("query S($first: Int!, $after: String, $constraints: AdvancedTitleSearchConstraints, "
             "$sort: AdvancedTitleSearchSort) { advancedTitleSearch(first: $first, after: $after, "
             "constraints: $constraints, sort: $sort) { total pageInfo { hasNextPage endCursor } "
             f"edges {{ node {{ title {{ {TITLE_FIELDS} }} }} }} }} }}")
        return {"query": q, "variables": {"first": first, "after": after, "constraints": constraints, "sort": sort}}

    def persisted(first, after):
        v = {"locale": "en-US", "first": first, **sort, **constraints}
        if after:
            v["after"] = after
        return {"operationName": "AdvancedTitleSearch", "variables": v,
                "extensions": {"persistedQuery": {"version": 1, "sha256Hash": _hash("search", client)}}}

    return _paged(plain, persisted, lambda d: d.get("advancedTitleSearch"), limit, 250, client)


# ---- entry point used by external.fetch ------------------------------------------------

_cache: dict = {}
CACHE_SECONDS = 3600


def fetch(source: dict, media: str) -> list[dict]:
    mode = source.get("mode") or ("list" if source.get("url") else "chart" if source.get("chart") else "search")
    key = repr((mode, source.get("url"), source.get("chart"), sorted((source.get("search") or {}).items()),
                source.get("limit")))
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_SECONDS:
        rows = hit[1]
    else:
        if mode == "list":
            rows = imdb_list(source.get("url"), source.get("limit") or MAX_ITEMS)
        elif mode == "chart":
            rows = chart(source.get("chart"), source.get("limit"))
        else:
            rows = search(source.get("search") or {})
        _cache[key] = (time.time(), rows)
    want = SHOW_KINDS if media == "show" else MOVIE_KINDS
    out = [{"imdb": r["imdb"], "tmdb": None, "tvdb": None, "title": r["title"], "year": r["year"]}
           for r in rows if not r.get("kind") or r["kind"] in want]
    limit = source.get("limit")
    return out[: int(limit)] if limit and mode != "search" else out


def describe(source: dict) -> str:
    mode = source.get("mode") or ("list" if source.get("url") else "chart" if source.get("chart") else "search")
    if mode == "list":
        return "IMDb list"
    if mode == "chart":
        return "IMDb · " + CHARTS.get(source.get("chart"), (source.get("chart") or "chart",))[0]
    s = source.get("search") or {}
    ev = _split(s.get("event.winning")) or _split(s.get("event"))
    if ev:
        name = ",".join(ev)
        label = EVENTS.get(name, (None,))[0] or ", ".join(EVENTS.get(e, (e,))[0] for e in ev)
        return f"IMDb · {label} {'winners' if s.get('event.winning') else 'nominees'}"
    return "IMDb search"
