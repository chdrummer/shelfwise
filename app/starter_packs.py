"""One-click starter packs built from what is actually in the library."""
from __future__ import annotations

import logging

from . import networks, studios
from .backend import Backend

log = logging.getLogger("shelfwise.packs")

MIN_ITEMS = 5


def _rule(lib, name, sources, **kw) -> dict:
    r = {"name": name, "library": lib.key, "sources": sources, "mode": "sync",
         "schedule": "daily", "enabled": True}
    r.update(kw)
    return r


def packs(backend: Backend, lib_key: str, settings: dict) -> list[dict]:
    lib = backend.library(lib_key)
    if lib is None:
        return []
    opts = backend.options(lib.key)
    is_movie = lib.type == "movie"
    noun = "Movies" if is_movie else "Shows"
    out = []

    out.append({
        "id": "essentials", "title": "Essentials",
        "description": "Recently added, unwatched gems, top rated and a daily random shuffle.",
        "rules": [
            _rule(lib, "Recently Added", [{"type": "plex", "filters": {"added_within_days": 30}}],
                  sort="added_desc", limit=50),
            _rule(lib, "Unwatched Gems", [{"type": "plex", "filters": {"unwatched": True, "min_rating": 7.5}}],
                  sort="rating_desc", limit=50),
            _rule(lib, f"Top Rated {noun}", [{"type": "plex", "filters": {"min_rating": 8}}],
                  sort="rating_desc", limit=50),
            _rule(lib, "Random Picks", [{"type": "plex", "filters": {"unwatched": True}}],
                  sort="random", limit=25),
        ],
    })

    decades = [d for d in opts["decades"] if d["count"] >= MIN_ITEMS]
    out.append({
        "id": "decades", "title": "Decades",
        "description": "One collection per decade, like “1980s” and “1990s”.",
        "rules": [_rule(lib, f"{d['name']}s", [{"type": "plex", "filters": {"decade": d["name"]}}],
                        sort="release_asc", sort_title=f"!decade {d['name']}")
                  for d in decades],
    })

    # Top rated of each year, from IMDb (no key needed): like Kometa's "year_top" setups
    from collections import Counter
    from datetime import date
    per_year = Counter(i.year for i in backend.all_items(lib.key) if i.year)
    this_year = date.today().year
    years = [y for y in range(this_year, 1999, -1) if per_year.get(y, 0) >= MIN_ITEMS]
    kind = "movie,tv_movie" if is_movie else "tv_series,tv_mini_series"
    out.append({
        "id": "years", "title": "Top rated by year",
        "description": f"IMDb's highest-rated {noun.lower()} of each year (1,000+ votes), "
                       "like “Top Rated of 2024”. No key needed.",
        "rules": [_rule(lib, f"Top Rated of {y}", [{"type": "imdb", "mode": "search", "search": {
                            "type": kind, "release.after": f"{y}-01-01", "release.before": f"{y}-12-31",
                            "votes.gte": 1000, "sort_by": "rating.desc", "limit": 500}}],
                        sort="source", limit=250, schedule="weekly" if y < this_year else "daily")
                  for y in years],
    })

    # Top rated of each decade, from IMDb
    out.append({
        "id": "decades_top", "title": "Top rated by decade",
        "description": f"IMDb's highest-rated {noun.lower()} of each decade, like “Top Rated of the 1980s”. "
                       "No key needed.",
        "rules": [_rule(lib, f"Top Rated of the {d['name']}s", [{"type": "imdb", "mode": "search", "search": {
                            "type": kind, "release.after": f"{d['name']}-01-01",
                            "release.before": f"{int(d['name']) + 9}-12-31",
                            # older decades have fewer voters on IMDb
                            "votes.gte": 1000 if int(d["name"]) >= 2000 else 100,
                            "sort_by": "rating.desc", "limit": 500}}],
                        sort="source", limit=250, schedule="weekly")
                  for d in sorted(decades, key=lambda d: d["name"], reverse=True)],
    })

    # Top rated in each IMDb genre
    imdb_genres = [("action", "Action"), ("adventure", "Adventure"), ("animation", "Animation"),
                   ("biography", "Biography"), ("comedy", "Comedy"), ("crime", "Crime"),
                   ("documentary", "Documentary"), ("drama", "Drama"), ("family", "Family"),
                   ("fantasy", "Fantasy"), ("history", "History"), ("horror", "Horror"), ("music", "Music"),
                   ("musical", "Musicals"), ("mystery", "Mystery"), ("romance", "Romance"),
                   ("sci-fi", "Sci-Fi"), ("sport", "Sport"), ("thriller", "Thriller"), ("war", "War"),
                   ("western", "Western")]
    have = {str(g["name"]).lower().replace("science fiction", "sci-fi") for g in opts["genres"]}

    def genre_rule(key, label):
        q = {"type": kind, "genre": key, "rating.gte": 5, "votes.gte": 10000, "sort_by": "rating.desc", "limit": 1000}
        if key != "documentary":
            q["genre.not"] = "documentary"
        return _rule(lib, f"Top Rated in {label}", [{"type": "imdb", "mode": "search", "search": q}],
                     sort="source", limit=500, schedule="weekly")
    out.append({
        "id": "genres_top", "title": "Top rated by genre",
        "description": f"IMDb's highest-rated {noun.lower()} in each genre (10,000+ votes, documentaries "
                       "kept to their own), like “Top Rated in Horror”. No key needed.",
        # genres your library has come first
        "rules": [genre_rule(k, l) for k, l in sorted(imdb_genres, key=lambda g: (g[0] not in have and g[1].lower() not in have, g[1]))],
    })

    # What's popular in each IMDb genre right now (IMDb's popularity ranking)
    big_genres = {"action", "comedy", "drama", "horror", "thriller"}

    def popular_rule(key, label):
        q = {"type": kind, "genre": key, "sort_by": "popularity.asc", "limit": 500}
        if key != "documentary":
            q["genre.not"] = "documentary"
        return _rule(lib, f"Popular in {label}", [{"type": "imdb", "mode": "search", "search": q}],
                     sort="source", limit=250, schedule="daily" if key in big_genres else "weekly")
    out.append({
        "id": "genres_popular", "title": "Popular by genre",
        "description": f"What's popular on IMDb right now in each genre, like “Popular in Horror”. "
                       "Changes week to week. No key needed.",
        "rules": [popular_rule(k, l) for k, l in sorted(imdb_genres, key=lambda g: (g[0] not in have and g[1].lower() not in have, g[1]))],
    })

    genres = [g for g in opts["genres"] if g["count"] >= MIN_ITEMS][:14]
    out.append({
        "id": "genres", "title": "Genres",
        "description": "Your most common genres, each as its own collection.",
        "rules": [_rule(lib, f"{g['name']} {noun}" if is_movie else g["name"],
                        [{"type": "plex", "filters": {"genres": [g["name"]]}}], sort="rating_desc")
                  for g in genres],
    })

    found = []
    if not is_movie:
        try:
            found = networks.pack(backend.network_counts(lib.key), MIN_ITEMS)
        except Exception as e:  # the other packs don't need it
            log.warning("Couldn't read the networks: %s", e)
        out.append({
            "id": "networks", "title": "Networks",
            "description": "Where shows first aired. “Netflix Originals” are Netflix's own shows, not all it streams.",
            "rules": [_rule(lib, name, [{"type": "plex", "filters": {"network": names}}], sort="release_desc")
                      for name, names in found],
        })

    has_tmdb = backend.demo or bool(settings.get("tmdb_key"))
    if is_movie:
        made = [(t, studios.sources(t, has_tmdb)) for t in studios.pack(opts["studios"], MIN_ITEMS, 12)]
    else:
        made = [(s["name"], [{"type": "plex", "filters": {"studio": s["name"]}}])
                for s in opts["studios"] if s["count"] >= MIN_ITEMS][:12]
    out.append({
        # older TV agents keep the network in the studio field
        "id": "studios", "title": "Studios" if is_movie or found else "Networks & studios",
        "description": "The companies that made the shows you have most of." if found else
                       "The studios that show up most in your library.",
        "rules": [_rule(lib, name, src, sort="release_desc") for name, src in made],
    })

    ratings = [c for c in opts["content_ratings"] if c["count"] >= MIN_ITEMS]
    out.append({
        "id": "content_ratings", "title": "Content ratings",
        "description": "Group by rating (G, PG, PG-13…), handy for family profiles.",
        "rules": [_rule(lib, f"Rated {c['name']}", [{"type": "plex", "filters": {"content_rating": [c["name"]]}}],
                        sort="title")
                  for c in ratings],
    })

    out.append({
        "id": "tmdb", "title": "What's hot (TMDB)",
        "description": "Trending, popular and all-time top rated, matched to what you own.",
        "needs": None if has_tmdb else "Add a TMDB API key in Settings to use this pack.",
        "rules": [
            _rule(lib, "Trending Now", [{"type": "tmdb", "list": "trending_week", "limit": 100}],
                  sort="source", schedule="daily"),
            _rule(lib, f"Popular {noun}", [{"type": "tmdb", "list": "popular", "limit": 100}],
                  sort="source"),
            _rule(lib, "All-Time Greats", [{"type": "tmdb", "list": "top_rated", "limit": 250}],
                  sort="source", schedule="weekly"),
        ],
    })

    streaming = _streaming_pack(backend, lib, settings, noun, has_tmdb)
    if streaming:
        out.append(streaming)
    out.append(_anime_pack(lib, opts, noun, has_tmdb))
    out.append({
        "id": "universes", "title": "Universes",
        "description": "Everything from one story world in one collection, like the Marvel Cinematic Universe, "
                       "in release order. Lists by MDBList.",
        "needs": None if backend.demo or settings.get("mdblist_key") else
                 "Add a free MDBList API key in Settings to use this pack.",
        "rules": [_rule(lib, name, [{"type": "mdblist", "url": f"https://mdblist.com/franchises/{slug}", "name": name}],
                        sort="release_asc")
                  for name, slug, kinds in UNIVERSES if lib.type in kinds],
    })

    from .seasons import PRESETS
    out.append({
        "id": "seasonal", "title": "Seasonal",
        "description": "Halloween, Christmas and more. Each shows up on Home only during its season.",
        "needs": None if has_tmdb else "Add a TMDB API key in Settings to use this pack.",
        "rules": [_rule(lib, f"{p['name']} {noun}" if is_movie else p["name"],
                        [{"type": "tmdb", "list": "keyword", "id": p["keyword"], "limit": 500}],
                        sort="rating_desc",
                        season={"enabled": True, "start": p["start"], "end": p["end"], "outside": "hide", "pin": True})
                  for p in PRESETS],
    })

    has_trakt = backend.demo or bool(settings.get("trakt_client_id"))
    out.append({
        "id": "trakt", "title": "Trakt charts",
        "description": "What Trakt users are watching right now.",
        "needs": None if has_trakt else "Add a Trakt Client ID in Settings to use this pack.",
        "rules": [
            _rule(lib, "Trakt Trending", [{"type": "trakt", "chart": "trending", "limit": 100}], sort="source"),
            _rule(lib, "Most Watched This Week", [{"type": "trakt", "chart": "watched/weekly", "limit": 100}],
                  sort="source"),
        ],
    })
    if is_movie:
        def award(name, key, winners=True):
            q = {("event.winning" if winners else "event"): key, "type": "movie,tv_movie", "limit": 1000}
            return _rule(lib, name, [{"type": "imdb", "mode": "search", "search": q}], sort="release_desc")
        out.append({
            "id": "awards", "title": "Awards & IMDb",
            "description": "Award winners and IMDb's charts. No key needed.",
            "needs": None,
            "rules": [
                award("Oscar Best Picture Winners", "oscar_picture"),
                award("Oscar Winners", "oscar_picture,oscar_director"),
                award("Oscar Nominees", "oscar_picture,oscar_director", winners=False),
                award("Golden Globe Winners", "golden"),
                award("BAFTA Winners", "bafta"),
                award("Cannes Winners", "cannes"),
                award("Sundance Winners", "sundance"),
                award("National Film Registry", "national_film_board_preserved", winners=False),
                _rule(lib, "IMDb Top 250", [{"type": "imdb", "mode": "chart", "chart": "top_movies"}], sort="source"),
                _rule(lib, "IMDb Most Popular", [{"type": "imdb", "mode": "chart", "chart": "popular_movies"}],
                      sort="source"),
            ],
        })
    else:
        out.append({
            "id": "awards", "title": "Awards & IMDb",
            "description": "Emmy winners and IMDb's charts. No key needed.",
            "needs": None,
            "rules": [
                _rule(lib, "Emmy Winners", [{"type": "imdb", "mode": "search", "search": {
                    "event.winning": "emmy", "type": "tv_series,tv_mini_series", "limit": 1000}}]),
                _rule(lib, "IMDb Top 250 Shows", [{"type": "imdb", "mode": "chart", "chart": "top_shows"}], sort="source"),
                _rule(lib, "IMDb Most Popular Shows", [{"type": "imdb", "mode": "chart", "chart": "popular_shows"}],
                      sort="source"),
            ],
        })
    return [p for p in out if p["rules"]]


# Kometa "default" collection files that map onto a starter pack.
KOMETA_DEFAULTS = {
    "genre": "genres", "decade": "decades", "studio": "studios", "network": "networks",
    "content_rating_us": "content_ratings", "content_rating_uk": "content_ratings",
    "content_rating_mal": "content_ratings", "basic": "essentials", "tmdb": "tmdb", "trakt": "trakt",
    "seasonal": "seasonal", "universe": "universes", "imdb": "awards", "oscars": "awards", "golden": "awards", "bafta": "awards",
    "cannes": "awards", "sundance": "awards", "emmy": "awards", "year": "years",
    "decades_top": "decades_top", "genre_top": "genres_top", "genre_popular": "genres_popular",
}


# MDBList's own franchise lists (mdblist.com/franchises, checked 2026-12-31): name, page, and for which
# libraries. Shows are only listed where the list surely has some: an empty list counts as a failed build.
# Single film series are left to the Franchises page.
_BOTH, _MOVIES, _SHOWS = ("movie", "show"), ("movie",), ("show",)
UNIVERSES = [
    ("Marvel Cinematic Universe", "marvel-cinematic-universe", _BOTH),
    ("Star Wars Universe", "star-wars-universe", _BOTH),
    ("X-Men Universe", "x-men-universe", _MOVIES),
    ("DC Extended Universe", "dc-extended-universe", _MOVIES),
    ("Middle-earth", "middle-earth", _MOVIES),
    ("Wizarding World", "wizarding-world", _MOVIES),
    ("Star Trek", "star-trek-all-films", _MOVIES),
    ("The Conjuring Universe", "the-conjuring-universe", _MOVIES),
    ("MonsterVerse", "monsterverse", _MOVIES),
    ("Alien Universe", "alien-universe", _MOVIES),
    ("Fast & Furious", "the-fast-and-the-furious", _MOVIES),
    ("Rocky & Creed", "rocky-and-creed", _MOVIES),
    ("Batman", "batman-all-films", _MOVIES),
    ("Superman", "superman-all-films", _MOVIES),
    ("Spider-Man", "spider-man-all-films", _MOVIES),
    ("Sony's Spider-Man Universe", "sonys-spider-man-universe", _MOVIES),
    ("Planet of the Apes", "planet-of-the-apes-all-films", _MOVIES),
    ("Godzilla", "godzilla-all-films", _MOVIES),
    ("The Mummy", "the-mummy-all-films", _MOVIES),
    ("Breaking Bad Universe", "breaking-bad-universe", _SHOWS),
    ("Game of Thrones Universe", "game-of-thrones-universe", _SHOWS),
    ("The Walking Dead Universe", "the-walking-dead-universe", _SHOWS),
]


# The big services: the names TMDB may use, the current one first. Services get renamed (Max is HBO Max
# again) and names differ a little by country.
STREAMERS = [("Netflix",), ("Amazon Prime Video",), ("Disney Plus",), ("HBO Max", "Max"), ("Hulu",),
             ("Apple TV Plus", "Apple TV"), ("Paramount Plus", "Paramount Plus Essential"), ("Peacock",), ("Starz",),
             ("Crunchyroll",), ("Shudder",), ("Criterion Channel",), ("Tubi",), ("Pluto TV",)]
APPLE_TV = 350  # the service; a store with nearly the same name only sells and rents
PRETTY = {"Disney Plus": "Disney+", "Apple TV Plus": "Apple TV+", "Paramount Plus": "Paramount+",
          "Paramount Plus Essential": "Paramount+", "Amazon Prime Video": "Prime Video", "Peacock Premium": "Peacock",
          "Paramount Plus Premium": "Paramount+"}


def _anime_pack(lib, opts: dict, noun: str, has_tmdb: bool) -> dict:
    """Plex files most anime under plain Animation, so TMDB decides: animated, tagged anime and made in Japanese."""
    def tmdb(**kw):
        return {"type": "tmdb", "list": "discover", "genres": ["animation"], "keywords": ["anime"], "language": "ja", **kw}
    # some Plex agents do have an Anime genre: those count too
    tagged = [{"type": "plex", "filters": {"genres": [g["name"]]}} for g in opts["genres"]
              if str(g["name"]).strip().lower() == "anime"]
    return {
        "id": "anime", "title": "Anime",
        "description": f"All the anime {noun.lower()} you own, plus the most popular and top rated ones.",
        "needs": None if has_tmdb else "Add a TMDB API key in Settings to use this pack.",
        "rules": [
            _rule(lib, f"Anime {noun}", tagged + [tmdb(sort="popularity", limit=2000)], sort="rating_desc"),
            _rule(lib, f"Popular Anime {noun}", [tmdb(sort="popularity", limit=500)], sort="source", limit=100),
            _rule(lib, f"Top Rated Anime {noun}", [tmdb(sort="rating", min_votes=100, limit=500)],
                  sort="source", limit=100, schedule="weekly"),
        ],
    }


def _plain(name: str) -> str:
    return "".join(ch for ch in name.lower().replace("+", " plus") if ch.isalnum())


def streamers(provs: list[dict]) -> list[tuple[str, list[int]]]:
    """(name, TMDB ids) for the big services in a country's list, which has the most popular first."""
    out, used = [], set()

    def add(name, found):
        ids = [p["id"] for p in found if p["id"] not in used]
        if ids:
            used.update(ids)
            out.append((PRETTY.get(name, name), ids))
    for names in STREAMERS:
        keys = [_plain(n) for n in names]
        exact = [p for k in keys for p in provs if _plain(p["name"]) == k]
        exact.sort(key=lambda p: p["id"] != APPLE_TV)
        # or a plan of it ("Peacock Premium"), but not one with ads or sold through another service
        plan = [p for p in provs for k in keys if len(k) > 3 and _plain(p["name"]).startswith(k)
                and not any(w in _plain(p["name"])[len(k):] for w in ("withads", "channel", "showtime", "store"))]
        plan.sort(key=lambda p: _plain(p["name"]).startswith("paramountpluspremium"))
        best = (exact or plan)[:1]
        if best:
            add(best[0]["name"], best)
        if names[0] == "Starz":
            # Showtime closed its own service: some countries' lists still have a plan or channel with its name
            add("Showtime", [p for p in provs if "showtime" in _plain(p["name"])])
    return out


def _streaming_pack(backend, lib, settings: dict, noun: str, has_tmdb: bool):
    region = (settings.get("watch_region") or "US").upper()
    pack = {"id": "streaming", "title": "Streaming services",
            "description": f"What you own that's also streaming on each service in {region}. "
                           "Streaming data by JustWatch.",
            "needs": None if has_tmdb else "Add a TMDB API key in Settings to use this pack.", "rules": []}
    if not has_tmdb:
        pack["rules"] = [_rule(lib, f"On {PRETTY.get(n[0], n[0])}", [{"type": "tmdb", "list": "discover"}])
                         for n in STREAMERS[:6]]
        return pack
    from .sources import external
    try:
        if backend.demo:
            provs = [{"id": i + 1, "name": n} for i, n in enumerate(["Netflix", "Amazon Prime Video", "Disney Plus",
                                                                     "HBO Max", "Hulu", "Apple TV Plus", "Starz",
                                                                     "Paramount+ with Showtime"])]
        else:
            provs = external.watch_providers(settings.get("tmdb_key", ""), lib.type, region)
    except Exception:
        return None
    for name, ids in streamers(provs):
        pack["rules"].append(_rule(lib, f"On {name}", [{
            "type": "tmdb", "list": "discover", "providers": ids, "provider_names": [name],
            "region": region, "monetization": ["flatrate", "free", "ads"], "sort": "popularity", "limit": 1000}],
            sort="source", schedule="daily"))
    return pack if pack["rules"] else None
